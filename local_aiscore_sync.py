"""Công cụ đồng bộ dữ liệu trực tiếp từ aiscore.com (desktop & mobile) lên Google Sheet.

Chạy hoàn toàn trên máy cá nhân (không chạy cào tự động trên server GitHub Actions)
và tái sử dụng đúng WEBAPP_URL (Google Apps Script) hiện có của dự án.
Hỗ trợ:
  1. Giao diện web cục bộ + API nhận trực tiếp từ Bookmarklet 1-bấm: python local_aiscore_sync.py --ui
  2. Dòng lệnh CLI: --from-clipboard / --from-file / --print-snippet
"""

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote
import requests

DEFAULT_SHEET_NAME = "AiScore_Mobile_Sync"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEBAPP_FILE = os.path.join(BASE_DIR, "webapp_url.txt")

# Đoạn JS tự động cuộn toàn bộ trang aiscore.com, tự chuyển qua 4 mục kèo và đẩy thẳng về localhost:8765
AISCORE_CONSOLE_SNIPPET = r"""(async () => {
  if (window.__aiScoreSyncRunning) { alert('Đang chạy thu thập AiScore, vui lòng đợi vài giây...'); return; }
  window.__aiScoreSyncRunning = true;

  const cl = s => (s || '').replace(/[ \t]+/g, ' ').trim();
  const nm = s => (s || '').split(/\r?\n/).map(cl).filter(Boolean).join('\n');
  const sleep = ms => new Promise(r => setTimeout(r, ms));

  // Tạo thanh thông báo nổi trên aiscore.com
  let box = document.getElementById('__aiscore_sync_hud');
  if (box) box.remove();
  box = document.createElement('div');
  box.id = '__aiscore_sync_hud';
  box.style.cssText = 'position:fixed;top:14px;right:14px;z-index:2147483647;background:#0f172a;color:#e2e8f0;border:2px solid #38bdf8;border-radius:10px;padding:12px 16px;font:600 13px/1.45 system-ui,sans-serif;box-shadow:0 10px 28px rgba(0,0,0,.45);max-width:360px;';
  document.body.appendChild(box);
  const setHud = (msg, color = '#38bdf8', extraBtn = null) => {
    box.style.borderColor = color;
    box.innerHTML = '';
    const span = document.createElement('div');
    span.textContent = msg;
    box.appendChild(span);
    if (extraBtn) box.appendChild(extraBtn);
  };

  const extractVtt = (vtt) => {
    if (!vtt) return { home: '', away: '', score: '' };
    const w = document.createTreeWalker(vtt, NodeFilter.SHOW_TEXT, null);
    const parts = [];
    let n;
    while ((n = w.nextNode())) {
      const t = cl(n.nodeValue);
      if (t && t !== '-' && t !== 'V') parts.push(t);
    }
    const nums = [], teams = [];
    for (const p of parts) {
      if (/^\d{1,2}$/.test(p)) nums.push(p);
      else teams.push(p);
    }
    return { home: teams[0] || '', away: teams[1] || '', score: nums.length >= 2 ? (nums[0] + '-' + nums[1]) : '' };
  };

  const matchMap = new Map();
  const collectVisible = (marketName) => {
    const comps = document.querySelectorAll('.comp-container');
    if (comps.length) {
      for (const comp of comps) {
        const cName = cl(comp.querySelector('.title .country-name')?.innerText || '').replace(/:$/, '');
        const lName = cl(comp.querySelector('.title .compe-name')?.innerText || '');
        const league = [cName, lName].filter(Boolean).join(' - ');
        for (const m of comp.querySelectorAll('a.match-container, a[href*="/match-"]')) {
          const hrefRaw = m.getAttribute('href') || '';
          const href = hrefRaw ? (hrefRaw.startsWith('http') ? hrefRaw : ('https://www.aiscore.com' + hrefRaw)) : '';
          const stRaw = nm(m.querySelector('.v-st-box')?.innerText || '');
          const tt = extractVtt(m.querySelector('.v-tt-box'));
          const ftRaw = cl(m.querySelector('.v-ft-box')?.innerText || '');
          const oddCells = Array.from(m.querySelectorAll('ul.newOddsBox li, ul.odds li')).map(li => cl(li.innerText)).filter(Boolean);
          const key = href ? href.replace(/\/h2h$/, '') : (stRaw + '|' + tt.home + '|' + tt.away);
          if (!key) continue;

          let rec = matchMap.get(key);
          if (!rec) {
            rec = {
              source_type: 'aiscore_desktop',
              league,
              href,
              st_text: stRaw,
              home: tt.home,
              away: tt.away,
              score: tt.score,
              ft_text: ftRaw,
              markets: {},
              raw_text: nm(m.innerText)
            };
            matchMap.set(key, rec);
          } else {
            if (league && !rec.league) rec.league = league;
            if (tt.score) rec.score = tt.score;
            if (ftRaw) rec.ft_text = ftRaw;
            if (stRaw) rec.st_text = stRaw;
          }
          if (marketName && oddCells.some(c => c && c !== '-')) {
            rec.markets[marketName] = oddCells;
          }
        }
      }
    } else {
      for (const el of document.querySelectorAll('a[href*="/match-"], [class*="match"], tr')) {
        const txt = nm(el.innerText);
        if (!txt || txt.length < 8 || txt.length > 500 || !/\b\d{1,2}:\d{2}\b/.test(txt)) continue;
        if (!matchMap.has(txt)) matchMap.set(txt, { league: '', raw_text: txt });
      }
    }
  };

  const scrollAndCollect = async (label) => {
    const se = document.scrollingElement || document.documentElement;
    const step = Math.max(550, Math.floor(window.innerHeight * 0.8));
    let y = 0;
    let maxY = Math.max(se.scrollHeight, document.body.scrollHeight);
    while (y <= maxY) {
      window.scrollTo(0, y);
      await sleep(110);
      collectVisible(label);
      setHud(`⏳ [${label}] Đang cuộn gom trận... (${matchMap.size} trận)`);
      maxY = Math.max(se.scrollHeight, document.body.scrollHeight);
      if (y + window.innerHeight >= maxY) break;
      y += step;
    }
    window.scrollTo(0, maxY);
    await sleep(120);
    collectVisible(label);
  };

  const switchMarket = async (targetName) => {
    const trigger = document.querySelector('.oddListBox');
    if (!trigger) return false;
    const curActive = cl(trigger.querySelector('.oddList p.activeOddList')?.innerText || '');
    if (curActive === targetName) return true;
    trigger.click();
    await sleep(140);
    const opts = Array.from(document.querySelectorAll('.oddListBox .oddList p'));
    const target = opts.find(p => cl(p.innerText) === targetName);
    if (!target) {
      if (document.querySelector('.oddListBox .oddList')) trigger.click();
      return false;
    }
    if (!target.classList.contains('activeOddList')) {
      target.click();
      await sleep(520);
    } else {
      trigger.click();
      await sleep(100);
    }
    return true;
  };

  try {
    const hasDropdown = !!document.querySelector('.oddListBox');
    if (hasDropdown) {
      const markets = ['1 X 2', 'Asian Handicap', 'Total Goals', 'Total Corners'];
      for (let i = 0; i < markets.length; i++) {
        const mk = markets[i];
        setHud(`⏳ [${i + 1}/4] Đang chuyển sang ${mk}... (${matchMap.size} trận)`);
        const ok = await switchMarket(mk);
        if (ok) await scrollAndCollect(mk);
      }
      await switchMarket('1 X 2');
    } else {
      await scrollAndCollect('AiScore');
    }
    window.scrollTo(0, 0);

    const items = Array.from(matchMap.values());
    const payloadObj = { source: location.href, captured_at: new Date().toISOString(), items };
    const payloadStr = JSON.stringify(payloadObj);

    setHud(`⏳ Đang đẩy ${items.length} trận lên Google Sheet...`, '#f59e0b');
    let pushed = false;
    try {
      const resp = await fetch('http://127.0.0.1:8765/api/ingest', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: location.href, auto_push: true, items })
      });
      const resJson = await resp.json();
      if (resp.ok && resJson.ok) {
        pushed = true;
        const msg = resJson.pushed
          ? `✅ Xong! Đã gom ${resJson.count} trận (đủ 4 kèo) & đẩy lên tab ${resJson.sheet_name}!`
          : `✅ Đã gửi ${resJson.count} trận sang công cụ 127.0.0.1:8765!`;
        setHud(msg, '#22c55e');
        setTimeout(() => { if (box) box.remove(); }, 7000);
      }
    } catch (e) {}

    if (!pushed) {
      const btn = document.createElement('button');
      btn.textContent = `📋 Bấm để Copy ${items.length} trận (rồi dán sang công cụ)`;
      btn.style.cssText = 'margin-top:8px;width:100%;padding:8px 10px;border:none;border-radius:6px;background:#22c55e;color:#052e16;font-weight:700;cursor:pointer;';
      btn.onclick = () => {
        navigator.clipboard.writeText(payloadStr).then(() => {
          setHud(`✅ Đã copy ${items.length} trận vào Clipboard! Sang tab 127.0.0.1:8765 bấm "1. Đọc từ Clipboard".`, '#22c55e');
          setTimeout(() => { if (box) box.remove(); }, 6000);
        });
      };
      setHud(`⚠️ Không nối được 127.0.0.1:8765 (chưa bật Dong_Bo_AiScore.bat). Đã gom ${items.length} trận:`, '#f59e0b', btn);
    }
  } finally {
    window.__aiScoreSyncRunning = false;
  }
})();"""

BOOKMARKLET_JS = "javascript:" + quote(
    "(async()=>{if(window.__aiScoreSyncRunning){alert('Đang thu thập, vui lòng đợi...');return;}window.__aiScoreSyncRunning=true;"
    "const cl=s=>(s||'').replace(/[ \\t]+/g,' ').trim(),nm=s=>(s||'').split(/\\r?\\n/).map(cl).filter(Boolean).join('\\n'),sl=ms=>new Promise(r=>setTimeout(r,ms));"
    "let bx=document.getElementById('__aiscore_sync_hud');if(bx)bx.remove();"
    "bx=document.createElement('div');bx.id='__aiscore_sync_hud';"
    "bx.style.cssText='position:fixed;top:14px;right:14px;z-index:2147483647;background:#0f172a;color:#e2e8f0;border:2px solid #38bdf8;border-radius:10px;padding:12px 16px;font:600 13px/1.45 system-ui,sans-serif;box-shadow:0 10px 28px rgba(0,0,0,.45);max-width:360px;';"
    "document.body.appendChild(bx);"
    "const hud=(m,c='#38bdf8',b=null)=>{bx.style.borderColor=c;bx.innerHTML='';const d=document.createElement('div');d.textContent=m;bx.appendChild(d);if(b)bx.appendChild(b);};"
    "const ex=v=>{if(!v)return{home:'',away:'',score:''};const w=document.createTreeWalker(v,NodeFilter.SHOW_TEXT,null),ps=[];let n;"
    "while((n=w.nextNode())){const t=cl(n.nodeValue);if(t&&t!=='-'&&t!=='V')ps.push(t);}"
    "const ns=[],ts=[];for(const p of ps){if(/^\\d{1,2}$/.test(p))ns.push(p);else ts.push(p);}"
    "return{home:ts[0]||'',away:ts[1]||'',score:ns.length>=2?(ns[0]+'-'+ns[1]):''};};"
    "const mp=new Map();"
    "const col=mk=>{const cs=document.querySelectorAll('.comp-container');if(cs.length){for(const cp of cs){"
    "const cn=cl(cp.querySelector('.title .country-name')?.innerText||'').replace(/:$/,''),ln=cl(cp.querySelector('.title .compe-name')?.innerText||'');"
    "const lg=[cn,ln].filter(Boolean).join(' - ');"
    "for(const m of cp.querySelectorAll('a.match-container,a[href*=\"/match-\"]')){"
    "const hr=m.getAttribute('href')||'',hf=hr?(hr.startsWith('http')?hr:('https://www.aiscore.com'+hr)):'';"
    "const st=nm(m.querySelector('.v-st-box')?.innerText||''),tt=ex(m.querySelector('.v-tt-box')),ft=cl(m.querySelector('.v-ft-box')?.innerText||'');"
    "const oc=Array.from(m.querySelectorAll('ul.newOddsBox li,ul.odds li')).map(li=>cl(li.innerText)).filter(Boolean);"
    "const k=hf?hf.replace(/\\/h2h$/,''):(st+'|'+tt.home+'|'+tt.away);if(!k)continue;"
    "let r=mp.get(k);if(!r){r={source_type:'aiscore_desktop',league:lg,href:hf,st_text:st,home:tt.home,away:tt.away,score:tt.score,ft_text:ft,markets:{},raw_text:nm(m.innerText)};mp.set(k,r);}"
    "else{if(lg&&!r.league)r.league=lg;if(tt.score)r.score=tt.score;if(ft)r.ft_text=ft;if(st)r.st_text=st;}"
    "if(mk&&oc.some(c=>c&&c!=='-'))r.markets[mk]=oc;}}}"
    "else{for(const el of document.querySelectorAll('a[href*=\"/match-\"],[class*=\"match\"],tr')){const txt=nm(el.innerText);if(!txt||txt.length<8||txt.length>500||!/\\b\\d{1,2}:\\d{2}\\b/.test(txt))continue;if(!mp.has(txt))mp.set(txt,{league:'',raw_text:txt});}}};"
    "const sc=async lb=>{const se=document.scrollingElement||document.documentElement,step=Math.max(550,Math.floor(window.innerHeight*0.8));let y=0,mx=Math.max(se.scrollHeight,document.body.scrollHeight);"
    "while(y<=mx){window.scrollTo(0,y);await sl(110);col(lb);hud(`⏳ [${lb}] Đang cuộn... (${mp.size} trận)`);mx=Math.max(se.scrollHeight,document.body.scrollHeight);if(y+window.innerHeight>=mx)break;y+=step;}"
    "window.scrollTo(0,mx);await sl(120);col(lb);};"
    "const sw=async tn=>{const tr=document.querySelector('.oddListBox');if(!tr)return false;tr.click();await sl(140);"
    "const p=Array.from(document.querySelectorAll('.oddListBox .oddList p')).find(x=>cl(x.innerText)===tn);"
    "if(!p){if(document.querySelector('.oddListBox .oddList'))tr.click();return false;}"
    "if(!p.classList.contains('activeOddList')){p.click();await sl(520);}else{tr.click();await sl(100);}return true;};"
    "try{if(document.querySelector('.oddListBox')){const mks=['1 X 2','Asian Handicap','Total Goals','Total Corners'];"
    "for(let i=0;i<mks.length;i++){hud(`⏳ [${i+1}/4] Đổi sang ${mks[i]}... (${mp.size} trận)`);if(await sw(mks[i]))await sc(mks[i]);}await sw('1 X 2');}"
    "else{await sc('AiScore');}window.scrollTo(0,0);"
    "const items=Array.from(mp.values()),ps=JSON.stringify({source:location.href,captured_at:new Date().toISOString(),items});"
    "hud(`⏳ Đang đẩy ${items.length} trận lên Google Sheet...`,'#f59e0b');let ok=false;"
    "try{const r=await fetch('http://127.0.0.1:8765/api/ingest',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({source:location.href,auto_push:true,items})});"
    "const j=await r.json();if(r.ok&&j.ok){ok=true;hud(j.pushed?`✅ Xong! Đã gom ${j.count} trận (đủ 4 kèo) & đẩy lên ${j.sheet_name}!`:`✅ Đã gửi ${j.count} trận sang 127.0.0.1:8765!`,'#22c55e');setTimeout(()=>bx&&bx.remove(),7000);}}catch(e){}"
    "if(!ok){const b=document.createElement('button');b.textContent=`📋 Bấm Copy ${items.length} trận`;"
    "b.style.cssText='margin-top:8px;width:100%;padding:8px 10px;border:none;border-radius:6px;background:#22c55e;color:#052e16;font-weight:700;cursor:pointer;';"
    "b.onclick=()=>navigator.clipboard.writeText(ps).then(()=>{hud(`✅ Đã copy ${items.length} trận! Sang tab 127.0.0.1:8765 bấm \"1. Đọc từ Clipboard\".`,'#22c55e');setTimeout(()=>bx&&bx.remove(),6000);});"
    "hud(`⚠️ Chưa bật Dong_Bo_AiScore.bat. Đã gom ${items.length} trận:`,'#f59e0b',b);}"
    "}finally{window.__aiScoreSyncRunning=false;}})();"
)

EXPORT_COLUMNS = [
    "Thoi_Gian_Quet_VN",
    "Nguon",
    "Giai_Dau",
    "Gio_Da",
    "Trang_Thai",
    "Tran_Dau",
    "Doi_Nha",
    "Doi_Khach",
    "Ty_So_FT",
    "Ty_So_HT",
    "Phat_Goc",
    "Keo_1X2",
    "Keo_Chau_A",
    "Keo_Tai_Xiu",
    "Keo_Goc",
    "Link_Tran",
    "Noi_Dung_Goc",
]

LATEST_STATE = {"rows": [], "updated_at": "", "last_push": ""}


def read_clipboard_text():
    """Đọc nội dung Clipboard trên Windows/macOS/Linux bằng thư viện chuẩn."""
    if sys.platform.startswith("win"):
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                capture_output=True, text=True, encoding="utf-8", timeout=10
            )
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
        except Exception:
            pass
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        text = root.clipboard_get()
        root.destroy()
        return text
    except Exception as ex:
        raise RuntimeError(f"Không đọc được Clipboard: {ex}")


def resolve_webapp_url(cli_url=""):
    if cli_url and cli_url.strip():
        return cli_url.strip()
    env_url = os.environ.get("WEBAPP_URL", "").strip()
    if env_url:
        return env_url
    if os.path.exists(WEBAPP_FILE):
        with open(WEBAPP_FILE, "r", encoding="utf-8") as f:
            saved = f.read().strip()
            if saved:
                return saved
    return ""


def save_webapp_url(url):
    with open(WEBAPP_FILE, "w", encoding="utf-8") as f:
        f.write(url.strip() + "\n")


def mask_url(url):
    if not url:
        return ""
    if len(url) <= 42:
        return url
    return url[:28] + "..." + url[-12:]


def _is_num_or_odds_token(s):
    return bool(re.match(r"^[+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?$", s))


def _extract_odds_tokens(text):
    """Tách các nhóm số giống tỷ lệ kèo (Châu Á / Tài Xỉu / 1X2)."""
    return re.findall(r"(?<![:\d])([+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)(?![:\d])", text)


def _clean_aiscore_team(name):
    s = str(name or "").strip()
    if re.match(r"^V(?=[A-ZÀ-Ýİ])(?!VV)", s):
        s = s[1:].strip()
    return s


def _parse_st_text(st_text):
    """Phân tích .v-st-box trên aiscore.com (vd '12:30 PM\\nHT', '12:00 PM\\n70', '8:00 PM\\n-')."""
    flat = re.sub(r"\s+", " ", str(st_text or "")).strip()
    time_m = re.search(r"\b(\d{1,2}:\d{2}(?:\s*[AP]M)?)\b", flat, re.I)
    gio_da = re.sub(r"\s+", " ", time_m.group(1)).upper() if time_m else ""
    rest = (flat[:time_m.start()] + " " + flat[time_m.end():]).strip() if time_m else flat
    rest = rest.strip(" -|")

    status = "Chưa đá"
    if re.search(r"\b(FT|Finished|Kết thúc)\b", rest, re.I):
        status = "FT"
    elif re.search(r"\b(HT|Half)\b", rest, re.I):
        status = "HT"
    elif re.search(r"(\d{1,3}(?:\+\d+)?)\s*'?$", rest):
        m_min = re.search(r"(\d{1,3}(?:\+\d+)?)", rest)
        if m_min:
            status = f"Live {m_min.group(1)}'"
    return gio_da, status


def _parse_ft_text(ft_text):
    """Phân tích .v-ft-box trên aiscore.com (vd 'HT 1-0 0-0' -> HT='1-0', Corners='0-0')."""
    txt = re.sub(r"\s+", " ", str(ft_text or "")).strip()
    ty_so_ht = ""
    phat_goc = ""
    m_ht = re.search(r"\bHT\s*(\d{1,2}\s*-\s*\d{1,2})\b", txt, re.I)
    if m_ht:
        ty_so_ht = m_ht.group(1).replace(" ", "")
        rest = (txt[:m_ht.start()] + " " + txt[m_ht.end():]).strip()
    else:
        rest = txt
    m_cor = re.search(r"\b(\d{1,2}\s*-\s*\d{1,2})\b", rest)
    if m_cor:
        phat_goc = m_cor.group(1).replace(" ", "")
    return ty_so_ht, phat_goc


def _format_ou_cells(cells):
    """Format kèo 3 cột [line, Over, Under] trên desktop aiscore.com (vd ['1.5/2', '1.75', '2.05'] -> '1.5/2 (O:1.75 / U:2.05)')."""
    clean = [re.sub(r"\s+", " ", str(c)).strip() for c in cells if str(c).strip() and str(c).strip() != "-"]
    if not clean:
        return ""
    if len(clean) == 3:
        return f"{clean[0]} (O:{clean[1]} / U:{clean[2]})"
    return " | ".join(clean)


def _classify_market_odds(item):
    """Phân loại mảng odds_cells hoặc dict markets (đã gộp đủ 4 kèo) từ aiscore.com."""
    res = {"Keo_1X2": "", "Keo_Chau_A": "", "Keo_Tai_Xiu": "", "Keo_Goc": ""}

    markets_dict = item.get("markets")
    if isinstance(markets_dict, dict) and markets_dict:
        for mk_name, cells in markets_dict.items():
            clean = [re.sub(r"\s+", " ", str(c)).strip() for c in (cells or []) if str(c).strip() and str(c).strip() != "-"]
            if not clean:
                continue
            mk_low = str(mk_name).lower()
            if "1 x 2" in mk_low or "1x2" in mk_low:
                res["Keo_1X2"] = " | ".join(clean)
            elif "handicap" in mk_low or "châu á" in mk_low:
                res["Keo_Chau_A"] = " | ".join(clean)
            elif "goal" in mk_low or "tài" in mk_low:
                res["Keo_Tai_Xiu"] = _format_ou_cells(clean)
            elif "corner" in mk_low or "góc" in mk_low:
                res["Keo_Goc"] = _format_ou_cells(clean)
        return res

    cells = [re.sub(r"\s+", " ", str(c)).strip() for c in (item.get("odds_cells") or []) if str(c).strip() and str(c).strip() != "-"]
    if not cells:
        return res

    market_hint = str(item.get("market") or "").lower()
    joined = " | ".join(cells)

    if "corner" in market_hint or "góc" in market_hint:
        res["Keo_Goc"] = _format_ou_cells(cells)
        return res
    if "total" in market_hint or "goal" in market_hint or "tài" in market_hint or "o/u" in market_hint:
        res["Keo_Tai_Xiu"] = _format_ou_cells(cells)
        return res
    if "handicap" in market_hint or "châu á" in market_hint or "ah" in market_hint:
        res["Keo_Chau_A"] = joined
        return res

    if len(cells) == 3 and "/" not in cells[0] and all(re.fullmatch(r"\d+(?:\.\d+)?", c) for c in cells):
        res["Keo_1X2"] = joined
        return res
    if len(cells) == 2:
        if any(re.search(r"(^|\s)[+-]\d", c) or re.match(r"^0\s+\d", c) for c in cells):
            res["Keo_Chau_A"] = joined
        else:
            res["Keo_Tai_Xiu"] = joined
        return res

    res["Keo_1X2"] = joined
    return res


def _make_empty_row(scan_time):
    return {k: "" for k in EXPORT_COLUMNS} | {"Thoi_Gian_Quet_VN": scan_time, "Nguon": "AiScore (Local)"}


def parse_desktop_item_to_row(item, scan_time=""):
    """Chuẩn hóa 1 item cấu trúc từ https://www.aiscore.com/."""
    gio_da, status = _parse_st_text(item.get("st_text", ""))
    home = _clean_aiscore_team(item.get("home"))
    away = _clean_aiscore_team(item.get("away"))
    ty_so_ft = str(item.get("score") or "").strip()
    ty_so_ht, phat_goc = _parse_ft_text(item.get("ft_text", ""))
    odds_map = _classify_market_odds(item)

    tran_dau = f"{home} vs {away}".strip() if (home and away) else (home or away)
    raw_flat = re.sub(r"\s+", " ", str(item.get("raw_text") or "")).strip()

    row = _make_empty_row(scan_time)
    row.update({
        "Nguon": "AiScore Desktop (Local)",
        "Giai_Dau": str(item.get("league") or "").strip(),
        "Gio_Da": gio_da,
        "Trang_Thai": status,
        "Tran_Dau": tran_dau,
        "Doi_Nha": home,
        "Doi_Khach": away,
        "Ty_So_FT": ty_so_ft,
        "Ty_So_HT": ty_so_ht,
        "Phat_Goc": phat_goc,
        "Keo_1X2": odds_map["Keo_1X2"],
        "Keo_Chau_A": odds_map["Keo_Chau_A"],
        "Keo_Tai_Xiu": odds_map["Keo_Tai_Xiu"],
        "Keo_Goc": odds_map["Keo_Goc"],
        "Link_Tran": str(item.get("href") or "").strip(),
        "Noi_Dung_Goc": raw_flat[:250],
    })
    return row


def parse_raw_line_to_row(raw_text, current_league="", scan_time=""):
    """Phân tích 1 khối/dòng văn bản thô copy từ aiscore.com hoặc m.aiscore.com."""
    raw_str = str(raw_text or "").replace("\r\n", "\n").strip()
    if not raw_str:
        return None

    sub_lines = [re.sub(r"[ \t]+", " ", x).strip() for x in raw_str.split("\n") if x.strip()]
    flat_line = " ".join(sub_lines)

    time_match = re.search(r"\b(\d{1,2}:\d{2}(?:\s*[AP]M)?)\b", flat_line, re.I)
    if not time_match:
        return None

    gio_da = re.sub(r"\s+", " ", time_match.group(1)).upper()

    if len(sub_lines) >= 3:
        status = "Chưa đá"
        team_lines = []
        trailing_nums = []
        ty_so_ht = ""
        phat_goc = ""
        idx = 0
        while idx < len(sub_lines):
            cur = sub_lines[idx]
            if re.fullmatch(r"\d{1,2}:\d{2}(?:\s*[AP]M)?", cur, re.I):
                idx += 1
                continue
            if re.fullmatch(r"(FT|Finished|Kết thúc)", cur, re.I):
                status = "FT"
                idx += 1
                continue
            if re.fullmatch(r"(HT|Half)", cur, re.I):
                status = "HT"
                idx += 1
                continue
            m_ht_line = re.fullmatch(r"HT\s*(\d{1,2}\s*-\s*\d{1,2})", cur, re.I)
            if m_ht_line:
                ty_so_ht = m_ht_line.group(1).replace(" ", "")
                idx += 1
                continue
            m_cor_line = re.fullmatch(r"(\d{1,2})\s*-\s*(\d{1,2})", cur)
            if m_cor_line and len(team_lines) >= 2:
                if not phat_goc and status != "Chưa đá":
                    phat_goc = f"{m_cor_line.group(1)}-{m_cor_line.group(2)}"
                idx += 1
                continue
            if re.fullmatch(r"\d{1,3}(?:\+\d+)?'", cur):
                status = f"Live {cur}"
                idx += 1
                continue
            if (
                re.fullmatch(r"\d{1,3}(?:\+\d+)?", cur)
                and idx + 1 < len(sub_lines)
                and sub_lines[idx + 1] == "'"
            ):
                status = f"Live {cur}'"
                idx += 2
                continue
            if len(team_lines) == 0 and re.fullmatch(r"\d{1,3}", cur):
                status = f"Live {cur}'"
                idx += 1
                continue
            if cur in ("'", "-", "|", "V"):
                idx += 1
                continue
            if _is_num_or_odds_token(cur):
                trailing_nums.append(cur)
                idx += 1
                continue
            cleaned_team = re.sub(r"\b\d{1,2}:\d{2}(?:\s*[AP]M)?\b", "", cur, flags=re.I)
            cleaned_team = re.sub(r"\b(FT|HT|Live)\b", "", cleaned_team, flags=re.I).strip(" -|")
            cleaned_team = _clean_aiscore_team(cleaned_team)
            if cleaned_team and not _is_num_or_odds_token(cleaned_team):
                team_lines.append(cleaned_team)
            idx += 1

        doi_nha = team_lines[0] if len(team_lines) >= 1 else ""
        doi_khach = team_lines[1] if len(team_lines) >= 2 else ""
        ty_so_ft = ""
        odds_vals = trailing_nums
        if status != "Chưa đá" and len(trailing_nums) >= 2 and all(re.fullmatch(r"\d{1,2}", x) for x in trailing_nums[:2]):
            ty_so_ft = f"{trailing_nums[0]}-{trailing_nums[1]}"
            odds_vals = trailing_nums[2:]
        odds_str = " | ".join(odds_vals[-6:]) if odds_vals else ""
        tran_dau = f"{doi_nha} vs {doi_khach}".strip() if (doi_nha and doi_khach) else " ".join(team_lines)[:120]

        row = _make_empty_row(scan_time)
        row.update({
            "Giai_Dau": current_league,
            "Gio_Da": gio_da,
            "Trang_Thai": status,
            "Tran_Dau": tran_dau,
            "Doi_Nha": doi_nha,
            "Doi_Khach": doi_khach,
            "Ty_So_FT": ty_so_ft,
            "Ty_So_HT": ty_so_ht,
            "Phat_Goc": phat_goc,
            "Keo_1X2": odds_str if len(odds_vals) == 3 else "",
            "Keo_Chau_A": odds_str if (len(odds_vals) != 3 and any(x.startswith(("+", "-")) for x in odds_vals)) else "",
            "Keo_Tai_Xiu": odds_str if (len(odds_vals) != 3 and not any(x.startswith(("+", "-")) for x in odds_vals) and odds_str) else "",
            "Noi_Dung_Goc": flat_line[:250],
        })
        return row

    after_time = flat_line[time_match.end():].strip()
    score_match = re.search(r"\b(\d{1,2}\s*[-:]\s*\d{1,2})\b", after_time)
    ty_so_ft = score_match.group(1).replace(" ", "") if score_match else ""

    status = "Chưa đá"
    if re.search(r"\b(FT|Finished|Kết thúc)\b", flat_line, re.I):
        status = "FT"
    elif re.search(r"\b(HT|Half)\b", flat_line, re.I):
        status = "HT"
    elif re.search(r"\b\d{1,3}(?:\+\d+)?\s*'", flat_line):
        m_min = re.search(r"\b(\d{1,3}(?:\+\d+)?)\s*'", flat_line)
        status = f"Live {m_min.group(1)}'"

    text_clean = after_time
    if score_match:
        text_clean = after_time[:score_match.start()] + " " + after_time[score_match.end():]
    for pat in (r"\b(FT|HT|Live)\b", r"\b\d{1,3}(?:\+\d+)?\s*'"):
        text_clean = re.sub(pat, " ", text_clean, flags=re.I)

    odds_tokens = _extract_odds_tokens(text_clean)
    odds_str = " | ".join(odds_tokens[-6:]) if odds_tokens else ""

    doi_nha, doi_khach = "", ""
    if " vs " in text_clean.lower():
        parts = re.split(r"\s+vs\s+", text_clean, maxsplit=1, flags=re.I)
        doi_nha = re.sub(r"\s+[-+]?\d.*$", "", parts[0]).strip(" -|")
        doi_khach = re.sub(r"\s+[-+]?\d.*$", "", parts[1]).strip(" -|")
    elif score_match:
        before_score = after_time[:score_match.start()].strip(" -|")
        after_score = after_time[score_match.end():].strip(" -|")
        after_score = re.sub(r"\s+[-+]?\d+(?:\.\d+)?(?:\s+[-+]?\d+(?:\.\d+)?)*$", "", after_score).strip(" -|")
        doi_nha = before_score
        doi_khach = after_score

    tran_dau = f"{doi_nha} vs {doi_khach}".strip() if (doi_nha and doi_khach) else text_clean[:120].strip()

    row = _make_empty_row(scan_time)
    row.update({
        "Giai_Dau": current_league,
        "Gio_Da": gio_da,
        "Trang_Thai": status,
        "Tran_Dau": tran_dau,
        "Doi_Nha": doi_nha,
        "Doi_Khach": doi_khach,
        "Ty_So_FT": ty_so_ft,
        "Keo_1X2": odds_str if len(odds_tokens) == 3 else "",
        "Keo_Chau_A": odds_str if (len(odds_tokens) != 3 and odds_str) else "",
        "Noi_Dung_Goc": flat_line[:250],
    })
    return row


def merge_match_rows(existing_rows, new_rows):
    """Gộp nhiều lượt lấy kèo theo Link_Tran hoặc Tran_Dau."""
    by_key = {}
    order = []

    def _row_key(r):
        link = (r.get("Link_Tran") or "").strip()
        if link:
            return re.sub(r"/h2h$", "", link)
        return f"{r.get('Gio_Da', '')}|{r.get('Tran_Dau', '')}".lower()

    for r in existing_rows:
        k = _row_key(r)
        if k not in by_key:
            by_key[k] = dict(r)
            order.append(k)

    for nr in new_rows:
        k = _row_key(nr)
        if k not in by_key:
            by_key[k] = dict(nr)
            order.append(k)
        else:
            cur = by_key[k]
            for col in EXPORT_COLUMNS:
                val = str(nr.get(col) or "").strip()
                if val and (not str(cur.get(col) or "").strip() or col in ("Thoi_Gian_Quet_VN", "Trang_Thai", "Ty_So_FT", "Ty_So_HT", "Phat_Goc", "Keo_1X2", "Keo_Chau_A", "Keo_Tai_Xiu", "Keo_Goc")):
                    cur[col] = val

    return [by_key[k] for k in order]


def normalize_aiscore_payload(raw_content):
    """Hỗ trợ JSON từ aiscore.com (desktop/mobile) lẫn văn bản copy trực tiếp từ trang web."""
    scan_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    if isinstance(raw_content, (dict, list)):
        data = raw_content
    else:
        content = (raw_content or "").strip()
        if not content:
            return []
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            data = None

    if data is not None:
        items = data.get("items", data) if isinstance(data, dict) else data
        if isinstance(items, list):
            rows = []
            seen = set()
            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get("source_type") == "aiscore_desktop":
                    parsed = parse_desktop_item_to_row(item, scan_time=scan_time)
                elif "raw_text" in item:
                    parsed = parse_raw_line_to_row(
                        item["raw_text"],
                        current_league=str(item.get("league", "")),
                        scan_time=scan_time,
                    )
                else:
                    parsed = _make_empty_row(scan_time)
                    home = _clean_aiscore_team(item.get("home") or item.get("Doi_Nha"))
                    away = _clean_aiscore_team(item.get("away") or item.get("Doi_Khach"))
                    parsed.update({
                        "Giai_Dau": str(item.get("league") or item.get("Giai_Dau") or ""),
                        "Gio_Da": str(item.get("time") or item.get("Gio_Da") or ""),
                        "Trang_Thai": str(item.get("status") or item.get("Trang_Thai") or ""),
                        "Tran_Dau": str(item.get("Tran_Dau") or (f"{home} vs {away}".strip() if (home or away) else "")),
                        "Doi_Nha": home,
                        "Doi_Khach": away,
                        "Ty_So_FT": str(item.get("score") or item.get("Ty_So_FT") or item.get("Ty_So") or ""),
                        "Ty_So_HT": str(item.get("Ty_So_HT") or ""),
                        "Phat_Goc": str(item.get("Phat_Goc") or ""),
                        "Keo_1X2": str(item.get("Keo_1X2") or item.get("odds") or ""),
                        "Keo_Chau_A": str(item.get("Keo_Chau_A") or ""),
                        "Keo_Tai_Xiu": str(item.get("Keo_Tai_Xiu") or ""),
                        "Keo_Goc": str(item.get("Keo_Goc") or ""),
                        "Link_Tran": str(item.get("href") or item.get("Link_Tran") or ""),
                        "Noi_Dung_Goc": json.dumps(item, ensure_ascii=False)[:250],
                    })
                if parsed:
                    dedup_key = parsed.get("Link_Tran") or f"{parsed.get('Gio_Da')}|{parsed.get('Tran_Dau')}|{parsed.get('Noi_Dung_Goc')}"
                    if dedup_key not in seen:
                        seen.add(dedup_key)
                        rows.append(parsed)
            return rows

    lines = [re.sub(r"[ \t]+", " ", x).strip() for x in content.splitlines() if x.strip()]
    rows = []
    seen = set()
    current_league = ""
    nav_skip = re.compile(
        r"^(Live|All|Favorites|Football|Odds|Menu|Upcoming matches|Today's Upcoming Matches|Finished|Scheduled|Sort by time|Odds markets|More|Login|1|X|2)$",
        re.I,
    )

    has_standalone_time = any(re.fullmatch(r"\d{1,2}:\d{2}(?:\s*[AP]M)?", ln, re.I) for ln in lines)
    if has_standalone_time:
        i = 0
        country_prefix = ""
        while i < len(lines):
            ln = lines[i]
            if re.fullmatch(r"\d{1,2}:\d{2}(?:\s*[AP]M)?", ln, re.I):
                block = [ln]
                j = i + 1
                while j < len(lines):
                    nxt = lines[j]
                    if re.fullmatch(r"\d{1,2}:\d{2}(?:\s*[AP]M)?", nxt, re.I) or nav_skip.match(nxt) or nxt.endswith(":"):
                        break
                    text_in_block = sum(
                        1 for b in block[1:]
                        if not _is_num_or_odds_token(b)
                        and not re.fullmatch(r"(FT|HT|'|[-|V]|\d{1,3}(?:\+\d+)?'?|HT\s*\d{1,2}\s*-\s*\d{1,2}|\d{1,2}\s*-\s*\d{1,2})", b, re.I)
                    )
                    if text_in_block >= 2 and not _is_num_or_odds_token(nxt) and not re.fullmatch(r"(-|'|V|\||HT\s*\d{1,2}\s*-\s*\d{1,2}|\d{1,2}\s*-\s*\d{1,2})", nxt, re.I):
                        break
                    block.append(nxt)
                    j += 1
                parsed = parse_raw_line_to_row("\n".join(block), current_league=current_league, scan_time=scan_time)
                if parsed and parsed["Noi_Dung_Goc"] not in seen:
                    seen.add(parsed["Noi_Dung_Goc"])
                    rows.append(parsed)
                i = j
                continue
            if nav_skip.match(ln) or _is_num_or_odds_token(ln):
                i += 1
                continue
            if ln.endswith(":"):
                country_prefix = ln.rstrip(":").strip()
            elif ln.startswith("- ") and current_league:
                pass
            elif 3 <= len(ln) <= 80:
                current_league = f"{country_prefix} - {ln}" if country_prefix else ln
                country_prefix = ""
            i += 1
        return rows

    for clean_line in lines:
        if not re.search(r"\b\d{1,2}:\d{2}\b", clean_line):
            if 4 <= len(clean_line) <= 70 and not nav_skip.match(clean_line):
                current_league = clean_line
            continue
        parsed = parse_raw_line_to_row(clean_line, current_league=current_league, scan_time=scan_time)
        if parsed and parsed["Noi_Dung_Goc"] not in seen:
            seen.add(parsed["Noi_Dung_Goc"])
            rows.append(parsed)
    return rows


def push_to_google_sheet(webapp_url, sheet_name, mode, rows):
    res = requests.post(
        webapp_url,
        json={"sheet_name": sheet_name, "mode": mode, "rows": rows},
        timeout=60,
    )
    res.raise_for_status()
    return res.text


def build_ui_html():
    snippet_json = json.dumps(AISCORE_CONSOLE_SNIPPET)
    bookmarklet_href = BOOKMARKLET_JS.replace('"', "&quot;")
    return f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Đồng bộ AiScore (1-Click Auto) → Google Sheet</title>
  <style>
    :root {{ --bg:#0f172a; --card:#1e293b; --border:#334155; --text:#e2e8f0; --muted:#94a3b8; --accent:#22c55e; --blue:#38bdf8; --warn:#f59e0b; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); padding:20px; }}
    .wrap {{ max-width:1280px; margin:0 auto; display:grid; gap:16px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:18px; }}
    h1 {{ margin:0 0 6px; font-size:20px; }}
    h2 {{ margin:0 0 10px; font-size:15px; color:var(--blue); }}
    p, li {{ color:var(--muted); font-size:13.5px; line-height:1.5; }}
    .row {{ display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
    input[type=text], select, textarea {{
      width:100%; background:#0b1220; color:var(--text); border:1px solid var(--border);
      border-radius:8px; padding:10px 12px; font-size:13.5px;
    }}
    textarea {{ min-height:110px; font-family:ui-monospace,Consolas,monospace; font-size:12.5px; }}
    button, .bm-btn {{
      background:var(--accent); color:#052e16; border:none; border-radius:8px; padding:9px 14px;
      font-weight:700; font-size:13.5px; cursor:pointer; text-decoration:none; display:inline-block;
    }}
    button.sec {{ background:#334155; color:var(--text); font-weight:600; }}
    button.blue, .bm-btn {{ background:var(--blue); color:#082f49; }}
    button.warn {{ background:var(--warn); color:#451a03; }}
    button:disabled {{ opacity:0.5; cursor:not-allowed; }}
    .status {{ padding:10px 12px; border-radius:8px; background:#0b1220; border:1px solid var(--border); font-size:13px; margin-top:10px; white-space:pre-wrap; }}
    .ok {{ border-color:#16a34a; color:#86efac; }}
    .err {{ border-color:#dc2626; color:#fca5a5; }}
    table {{ width:100%; border-collapse:collapse; font-size:12px; margin-top:10px; }}
    th, td {{ border-bottom:1px solid var(--border); padding:6px 8px; text-align:left; white-space:nowrap; }}
    th {{ color:var(--blue); position:sticky; top:0; background:#0b1220; }}
    .table-box {{ max-height:360px; overflow:auto; border:1px solid var(--border); border-radius:8px; }}
    code {{ background:#0b1220; padding:2px 6px; border-radius:4px; color:#cbd5e1; }}
  </style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>Công cụ đồng bộ AiScore (1-Click Tự động cuộn &amp; gom 4 kèo) → Google Sheet</h1>
    <p>Chỉ cần bấm nút Bookmark <b>1 lần duy nhất</b> trên tab <a href="https://www.aiscore.com/" target="_blank" style="color:var(--blue)">https://www.aiscore.com/</a> — Bookmark sẽ tự cuộn từ đầu đến cuối trang, tự chuyển qua <code>1 X 2</code>, <code>Asian Handicap</code>, <code>Total Goals</code>, <code>Total Corners</code> và đẩy thẳng về Google Sheet!</p>
  </div>

  <div class="card">
    <h2>Bước 1: Cấu hình WEBAPP_URL (chỉ cần lưu 1 lần)</h2>
    <div class="row">
      <div style="flex:1;min-width:260px;"><input id="webappUrl" type="text" placeholder="Dán https://script.google.com/macros/s/.../exec" /></div>
      <button class="sec" onclick="saveUrl()">Lưu WEBAPP_URL</button>
    </div>
    <div id="urlStatus" class="status">Đang kiểm tra cấu hình...</div>
  </div>

  <div class="card">
    <h2>Bước 2: Kéo nút Bookmark 1-Click (làm 1 lần duy nhất)</h2>
    <div class="row" style="margin-bottom:8px;">
      <a class="bm-btn" href="{bookmarklet_href}" title="Kéo nút này lên thanh Dấu trang (Bookmark Bar)">📌 Kéo lên Bookmark: Lấy AiScore 1-Click</a>
      <button class="sec" onclick="copySnippet()">Copy đoạn JS (nếu dùng ở F12 Console)</button>
    </div>
    <p style="margin:0;">• Nhấn giữ chuột trái vào nút xanh <b>📌 Kéo lên Bookmark: Lấy AiScore 1-Click</b> rồi kéo lên thanh Dấu trang ngay dưới ô địa chỉ.<br/>• Khi đang mở <a href="https://www.aiscore.com/" target="_blank" style="color:var(--blue)">https://www.aiscore.com/</a> (tab <b>All</b> hoặc <b>Live</b>), chỉ cần bấm nút Bookmark đó <b>1 cái</b> và đợi ~6–10 giây để tự cuộn gom đủ 4 loại kèo + đẩy lên Google Sheet.</p>
  </div>

  <div class="card">
    <h2>Bước 3: Xem kết quả đã nhận (hoặc nhập thủ công từ Clipboard)</h2>
    <div class="row" style="margin-bottom:10px;">
      <button class="blue" onclick="refreshLatest()">Làm mới bảng vừa nhận</button>
      <button class="sec" onclick="loadClipboard(false)">Đọc từ Clipboard</button>
      <button class="warn" id="mergeBtn" onclick="loadClipboard(true)" disabled>+ Gộp thêm từ Clipboard</button>
      <button class="sec" onclick="parseTextarea()">Phân tích ô bên dưới</button>
      <div style="width:180px;"><input id="sheetName" type="text" value="AiScore_Mobile_Sync" placeholder="Tên tab Sheet" /></div>
      <div style="width:145px;">
        <select id="sheetMode">
          <option value="replace">Ghi đè (replace)</option>
          <option value="append">Ghi nối tiếp (append)</option>
        </select>
      </div>
      <button id="pushBtn" onclick="pushSheet()" disabled>Đẩy lại lên Google Sheet</button>
    </div>
    <textarea id="rawInput" placeholder="Hoặc dán (Ctrl+V) dữ liệu JSON / text từ aiscore.com vào đây nếu dùng chế độ thủ công..."></textarea>
    <div id="syncStatus" class="status">Sẵn sàng nhận dữ liệu trực tiếp từ nút Bookmark 1-Click trên aiscore.com...</div>
    <div id="previewBox" class="table-box" style="display:none;margin-top:10px;">
      <table>
        <thead><tr><th>Giải đấu</th><th>Giờ</th><th>Trạng thái</th><th>Trận đấu</th><th>FT</th><th>HT</th><th>Góc</th><th>1X2</th><th>Châu Á</th><th>Tài/Xỉu</th><th>Kèo Góc</th></tr></thead>
        <tbody id="previewBody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
const SNIPPET = {snippet_json};
let parsedRows = [];
let lastSeenUpdate = '';

async function init() {{
  const r = await fetch('/api/status');
  const d = await r.json();
  const el = document.getElementById('urlStatus');
  if (d.has_webapp_url) {{
    el.className = 'status ok';
    el.textContent = 'Đã sẵn sàng WEBAPP_URL: ' + d.masked_url;
  }} else {{
    el.className = 'status err';
    el.textContent = 'Chưa lưu WEBAPP_URL. Hãy dán link Google Apps Script ở trên và bấm "Lưu WEBAPP_URL".';
  }}
  await refreshLatest();
  setInterval(refreshLatest, 2500);
}}

async function refreshLatest() {{
  try {{
    const r = await fetch('/api/latest');
    const d = await r.json();
    if (d.updated_at && d.updated_at !== lastSeenUpdate && d.rows && d.rows.length) {{
      lastSeenUpdate = d.updated_at;
      renderRows(d.rows);
      const st = document.getElementById('syncStatus');
      st.className = 'status ok';
      st.textContent = `Đã nhận ${{d.rows.length}} trận lúc ${{d.updated_at}}` + (d.last_push ? ` | Google Sheet: ${{d.last_push}}` : '');
    }}
  }} catch (e) {{}}
}}

async function saveUrl() {{
  const url = document.getElementById('webappUrl').value.trim();
  const r = await fetch('/api/save-url', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{webapp_url:url}}) }});
  const d = await r.json();
  const el = document.getElementById('urlStatus');
  if (d.ok) {{
    el.className = 'status ok';
    el.textContent = 'Đã lưu WEBAPP_URL: ' + d.masked_url;
    document.getElementById('webappUrl').value = '';
  }} else {{
    el.className = 'status err';
    el.textContent = d.error || 'Lỗi lưu URL';
  }}
}}

function copySnippet() {{
  navigator.clipboard.writeText(SNIPPET).then(() => {{
    alert('Đã copy đoạn JS! Vào aiscore.com -> F12 -> Console -> Ctrl+V -> Enter.');
  }});
}}

function renderRows(rows) {{
  parsedRows = rows || [];
  const box = document.getElementById('previewBox');
  const body = document.getElementById('previewBody');
  const btn = document.getElementById('pushBtn');
  const mBtn = document.getElementById('mergeBtn');
  body.innerHTML = '';
  if (!parsedRows.length) {{
    box.style.display = 'none';
    btn.disabled = true;
    mBtn.disabled = true;
    return;
  }}
  const cols = ['Giai_Dau','Gio_Da','Trang_Thai','Tran_Dau','Ty_So_FT','Ty_So_HT','Phat_Goc','Keo_1X2','Keo_Chau_A','Keo_Tai_Xiu','Keo_Goc'];
  for (const row of parsedRows) {{
    const tr = document.createElement('tr');
    for (const k of cols) {{
      const td = document.createElement('td');
      td.textContent = row[k] || '';
      tr.appendChild(td);
    }}
    body.appendChild(tr);
  }}
  box.style.display = 'block';
  btn.disabled = false;
  mBtn.disabled = false;
}}

async function loadClipboard(mergeMode) {{
  const st = document.getElementById('syncStatus');
  st.className = 'status';
  st.textContent = mergeMode ? 'Đang đọc & gộp thêm kèo từ Clipboard...' : 'Đang đọc Clipboard...';
  const r = await fetch('/api/parse-clipboard', {{
    method:'POST',
    headers:{{'Content-Type':'application/json'}},
    body:JSON.stringify({{ existing_rows: mergeMode ? parsedRows : [] }})
  }});
  const d = await r.json();
  if (d.raw_preview) document.getElementById('rawInput').value = d.raw_preview;
  if (d.ok && d.rows.length) {{
    st.className = 'status ok';
    st.textContent = (mergeMode ? 'Đã gộp thành ' : 'Đã phân tích ') + d.rows.length + ' trận từ AiScore.';
    renderRows(d.rows);
  }} else {{
    st.className = 'status err';
    st.textContent = d.error || 'Không tìm thấy dòng trận đấu hợp lệ trong Clipboard.';
    if (!mergeMode) renderRows([]);
  }}
}}

async function parseTextarea() {{
  const raw = document.getElementById('rawInput').value;
  const st = document.getElementById('syncStatus');
  const r = await fetch('/api/parse', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{raw_content:raw}}) }});
  const d = await r.json();
  if (d.ok && d.rows.length) {{
    st.className = 'status ok';
    st.textContent = 'Đã phân tích ' + d.rows.length + ' trận.';
    renderRows(d.rows);
  }} else {{
    st.className = 'status err';
    st.textContent = d.error || 'Không tìm thấy dòng trận đấu hợp lệ.';
    renderRows([]);
  }}
}}

async function pushSheet() {{
  if (!parsedRows.length) return;
  const st = document.getElementById('syncStatus');
  st.className = 'status';
  st.textContent = 'Đang đẩy ' + parsedRows.length + ' trận lên Google Sheet...';
  const r = await fetch('/api/push', {{
    method:'POST',
    headers:{{'Content-Type':'application/json'}},
    body:JSON.stringify({{
      sheet_name: document.getElementById('sheetName').value.trim() || 'AiScore_Mobile_Sync',
      mode: document.getElementById('sheetMode').value,
      rows: parsedRows
    }})
  }});
  const d = await r.json();
  if (d.ok) {{
    st.className = 'status ok';
    st.textContent = 'Đồng bộ thành công lên Google Sheet (' + d.sheet_name + '): ' + d.response;
  }} else {{
    st.className = 'status err';
    st.textContent = 'Lỗi đồng bộ: ' + (d.error || 'Không rõ lỗi');
  }}
}}

init();
</script>
</body>
</html>"""


class AiScoreUIHandler(BaseHTTPRequestHandler):
    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def _send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        return json.loads(raw or "{}")

    def log_message(self, format, *args):
        return

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path == "/api/status":
            url = resolve_webapp_url()
            self._send_json(200, {"has_webapp_url": bool(url), "masked_url": mask_url(url)})
            return
        if self.path == "/api/latest":
            self._send_json(200, LATEST_STATE)
            return
        if self.path in ("/", "/index.html"):
            html = build_ui_html().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return
        self.send_error(404)

    def do_POST(self):
        try:
            if self.path == "/api/save-url":
                data = self._read_json()
                url = str(data.get("webapp_url", "")).strip()
                if not url.startswith("https://"):
                    self._send_json(400, {"ok": False, "error": "WEBAPP_URL phải bắt đầu bằng https://"})
                    return
                save_webapp_url(url)
                self._send_json(200, {"ok": True, "masked_url": mask_url(url)})
                return

            if self.path == "/api/ingest":
                data = self._read_json()
                rows = normalize_aiscore_payload(data)
                if not rows:
                    self._send_json(400, {"ok": False, "error": "Không tìm thấy trận đấu hợp lệ trong dữ liệu gửi lên."})
                    return
                sheet_name = str(data.get("sheet_name") or DEFAULT_SHEET_NAME).strip()
                mode = "append" if data.get("mode") == "append" else "replace"
                auto_push = bool(data.get("auto_push", True))
                url = resolve_webapp_url()
                pushed = False
                resp_text = ""
                if auto_push and url:
                    resp_text = push_to_google_sheet(url, sheet_name, mode, rows)
                    pushed = True
                LATEST_STATE["rows"] = rows
                LATEST_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                LATEST_STATE["last_push"] = resp_text
                self._send_json(200, {
                    "ok": True,
                    "count": len(rows),
                    "pushed": pushed,
                    "sheet_name": sheet_name,
                    "response": resp_text,
                })
                return

            if self.path == "/api/parse-clipboard":
                data = self._read_json()
                existing_rows = data.get("existing_rows") or []
                raw = read_clipboard_text()
                rows = normalize_aiscore_payload(raw)
                if existing_rows and rows:
                    rows = merge_match_rows(existing_rows, rows)
                self._send_json(200, {"ok": bool(rows), "rows": rows, "raw_preview": raw[:8000]})
                return

            if self.path == "/api/parse":
                data = self._read_json()
                existing_rows = data.get("existing_rows") or []
                rows = normalize_aiscore_payload(data.get("raw_content", ""))
                if existing_rows and rows:
                    rows = merge_match_rows(existing_rows, rows)
                self._send_json(200, {"ok": bool(rows), "rows": rows})
                return

            if self.path == "/api/push":
                data = self._read_json()
                url = resolve_webapp_url()
                if not url:
                    self._send_json(400, {"ok": False, "error": "Chưa lưu WEBAPP_URL ở Bước 1."})
                    return
                rows = data.get("rows") or []
                sheet_name = str(data.get("sheet_name") or DEFAULT_SHEET_NAME).strip()
                mode = "append" if data.get("mode") == "append" else "replace"
                resp_text = push_to_google_sheet(url, sheet_name, mode, rows)
                LATEST_STATE["rows"] = rows
                LATEST_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                LATEST_STATE["last_push"] = resp_text
                self._send_json(200, {"ok": True, "sheet_name": sheet_name, "response": resp_text})
                return

            self.send_error(404)
        except Exception as ex:
            self._send_json(500, {"ok": False, "error": str(ex)})


def start_ui_server(port=8765, open_browser=True):
    url = f"http://127.0.0.1:{port}"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), AiScoreUIHandler)
    except OSError:
        print(f">>> Công cụ đã đang chạy sẵn tại: {url}")
        if open_browser:
            webbrowser.open(url)
        return
    print(f">>> Giao diện đồng bộ AiScore đang chạy tại: {url}")
    print(">>> Nhấn Ctrl+C trong cửa sổ này để tắt khi dùng xong.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n>>> Đã tắt công cụ đồng bộ AiScore.")
    finally:
        server.server_close()


def watch_clipboard_loop(webapp_url, sheet_name, mode):
    print(f">>> Đang theo dõi Clipboard (tab đích: {sheet_name}). Copy ở aiscore.com để tự động đẩy...")
    last_raw = ""
    while True:
        try:
            raw = read_clipboard_text()
            if raw and raw != last_raw:
                last_raw = raw
                rows = normalize_aiscore_payload(raw)
                if rows:
                    resp = push_to_google_sheet(webapp_url, sheet_name, mode, rows)
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] Đã đẩy {len(rows)} trận -> {resp}")
        except KeyboardInterrupt:
            print("\n>>> Đã dừng theo dõi Clipboard.")
            break
        except Exception as ex:
            print(f"[Cảnh báo] {ex}")
        time.sleep(2.0)


def main():
    parser = argparse.ArgumentParser(
        description="Đồng bộ dữ liệu từ aiscore.com (desktop & mobile) lên Google Sheet qua WEBAPP_URL."
    )
    parser.add_argument("--ui", action="store_true", help="Mở giao diện web cục bộ (1-click) trên trình duyệt.")
    parser.add_argument("--port", type=int, default=8765, help="Cổng chạy giao diện --ui (mặc định: 8765).")
    parser.add_argument("--no-browser", action="store_true", help="Không tự mở trình duyệt khi chạy --ui.")
    parser.add_argument("--watch", action="store_true", help="Tự động theo dõi Clipboard và đẩy ngay khi copy từ aiscore.com.")
    parser.add_argument("--from-clipboard", action="store_true", help="Đọc dữ liệu đã copy từ aiscore.com trong Clipboard.")
    parser.add_argument("--from-file", type=str, default="", help="Đọc dữ liệu từ file .json hoặc .txt đã lưu.")
    parser.add_argument("--print-snippet", action="store_true", help="In đoạn JS snippet để dán vào Console trên aiscore.com.")
    parser.add_argument("--webapp-url", type=str, default="", help="Google Apps Script WEBAPP_URL.")
    parser.add_argument("--save-url", action="store_true", help="Lưu --webapp-url vào webapp_url.txt để dùng cho các lần sau.")
    parser.add_argument("--sheet", type=str, default=DEFAULT_SHEET_NAME, help=f"Tên tab Google Sheet đích (mặc định: {DEFAULT_SHEET_NAME}).")
    parser.add_argument("--mode", choices=["replace", "append"], default="replace", help="Chế độ ghi Google Sheet.")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ hiển thị kết quả phân tích, không gửi lên Google Sheet.")
    args = parser.parse_args()

    if args.save_url and args.webapp_url.strip():
        save_webapp_url(args.webapp_url)
        print(f"Đã lưu WEBAPP_URL vào {WEBAPP_FILE}")

    if args.ui:
        start_ui_server(port=args.port, open_browser=not args.no_browser)
        return

    if args.watch:
        webapp_url = resolve_webapp_url(args.webapp_url)
        if not webapp_url:
            print("Chưa có WEBAPP_URL. Chạy --webapp-url \"...\" --save-url hoặc mở Dong_Bo_AiScore.bat để lưu.")
            sys.exit(1)
        watch_clipboard_loop(webapp_url, args.sheet, args.mode)
        return

    if args.print_snippet or (not args.from_clipboard and not args.from_file):
        print("=== ĐOẠN JS COPY DỮ LIỆU TỪ https://www.aiscore.com/ ===")
        print("1) Mở https://www.aiscore.com/ trên Chrome/Edge.")
        print("2) Vào tab Console (F12), dán đoạn mã dưới đây và nhấn Enter:")
        print()
        print(AISCORE_CONSOLE_SNIPPET)
        print()
        print("3) Hoặc mở giao diện bấm nút trực quan: python local_aiscore_sync.py --ui")
        if not args.from_clipboard and not args.from_file:
            return

    if args.from_file:
        with open(args.from_file, "r", encoding="utf-8") as f:
            raw_content = f.read()
    else:
        raw_content = read_clipboard_text()

    rows = normalize_aiscore_payload(raw_content)
    if not rows:
        print("Không tìm thấy dòng trận đấu hợp lệ nào từ dữ liệu đầu vào.")
        sys.exit(1)

    print(f">>> Đã phân tích {len(rows)} trận từ AiScore.")
    if args.dry_run:
        print(json.dumps(rows[:5], ensure_ascii=False, indent=2))
        return

    webapp_url = resolve_webapp_url(args.webapp_url)
    if not webapp_url:
        print("Chưa có WEBAPP_URL. Truyền qua --webapp-url \"https://script.google.com/...\" --save-url hoặc đặt biến môi trường WEBAPP_URL.")
        sys.exit(1)

    resp_text = push_to_google_sheet(webapp_url, args.sheet, args.mode, rows)
    print(f"Đồng bộ Google Sheet ({args.sheet}): {resp_text}")


if __name__ == "__main__":
    main()
