"""Công cụ đồng bộ dữ liệu AiScore Mobile (m.aiscore.com) từ máy cá nhân lên Google Sheet.

Chạy hoàn toàn trên máy cá nhân (không chạy cào tự động trên server GitHub Actions)
và tái sử dụng đúng WEBAPP_URL (Google Apps Script) hiện có của dự án.
Hỗ trợ 2 chế độ:
  1. Giao diện web cục bộ 1-click: python local_aiscore_sync.py --ui  (hoặc mở Dong_Bo_AiScore.bat)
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

# Đoạn JS chạy trong DevTools Console hoặc Bookmarklet khi đang mở https://m.aiscore.com/
AISCORE_CONSOLE_SNIPPET = r"""(() => {
  const cleanLine = s => (s || '').replace(/[ \t]+/g, ' ').trim();
  const normalizeMulti = s => (s || '').split(/\r?\n/).map(cleanLine).filter(Boolean).join('\n');
  const findLeague = (el) => {
    let cur = el;
    for (let i = 0; i < 4 && cur; i++) {
      cur = cur.parentElement;
      if (!cur) break;
      const prev = cur.previousElementSibling;
      if (prev) {
        const ptxt = cleanLine(prev.innerText).replace(/\b\d+\b$/, '').trim();
        if (ptxt && ptxt.length >= 3 && ptxt.length <= 80 && !/\b\d{1,2}:\d{2}\b/.test(ptxt)) {
          return ptxt;
        }
      }
      const hdr = cur.querySelector('[class*="title"], [class*="name"], [class*="league"], [class*="comp"], h2, h3, h4');
      if (hdr && !hdr.closest('a[href*="/match-"]')) {
        const htxt = cleanLine(hdr.innerText).replace(/\b\d+\b$/, '').trim();
        if (htxt && htxt.length >= 3 && htxt.length <= 80 && !/\b\d{1,2}:\d{2}\b/.test(htxt)) {
          return htxt;
        }
      }
    }
    return '';
  };

  let nodes = Array.from(document.querySelectorAll('a[href*="/match-"]'));
  if (!nodes.length) {
    nodes = Array.from(document.querySelectorAll('[class*="match"], [class*="item"], tr, li'));
  }

  const rows = [];
  const seen = new Set();
  for (const el of nodes) {
    const txt = normalizeMulti(el.innerText);
    if (!txt || txt.length < 8 || txt.length > 500) continue;
    if (!/\b\d{1,2}:\d{2}\b/.test(txt)) continue;
    if (seen.has(txt)) continue;
    seen.add(txt);
    rows.push({ league: findLeague(el), raw_text: txt });
  }
  const payload = JSON.stringify({ source: location.href, captured_at: new Date().toISOString(), items: rows }, null, 2);
  if (typeof copy === 'function') {
    copy(payload);
    console.log('Da copy ' + rows.length + ' tran tu ' + location.href + ' vao Clipboard!');
  } else if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(payload).then(() => {
      alert('Đã copy ' + rows.length + ' trận từ AiScore vào Clipboard!');
    }).catch(() => {
      prompt('Copy đoạn JSON dưới đây (Ctrl+C):', payload);
    });
  } else {
    prompt('Copy đoạn JSON dưới đây (Ctrl+C):', payload);
  }
})();"""

BOOKMARKLET_JS = "javascript:" + quote(
    "(() => { const cl=s=>(s||'').replace(/[ \\t]+/g,' ').trim();"
    "const nm=s=>(s||'').split(/\\r?\\n/).map(cl).filter(Boolean).join('\\n');"
    "const fl=el=>{let c=el;for(let i=0;i<4&&c;i++){c=c.parentElement;if(!c)break;"
    "const p=c.previousElementSibling;if(p){const t=cl(p.innerText).replace(/\\b\\d+\\b$/,'').trim();"
    "if(t&&t.length>=3&&t.length<=80&&!/\\b\\d{1,2}:\\d{2}\\b/.test(t))return t;}"
    "const h=c.querySelector('[class*=\"title\"],[class*=\"name\"],[class*=\"league\"],[class*=\"comp\"],h2,h3,h4');"
    "if(h&&!h.closest('a[href*=\"/match-\"]')){const t=cl(h.innerText).replace(/\\b\\d+\\b$/,'').trim();"
    "if(t&&t.length>=3&&t.length<=80&&!/\\b\\d{1,2}:\\d{2}\\b/.test(t))return t;}}return '';};"
    "let nodes=Array.from(document.querySelectorAll('a[href*=\"/match-\"]'));"
    "if(!nodes.length)nodes=Array.from(document.querySelectorAll('[class*=\"match\"],[class*=\"item\"],tr,li'));"
    "const rows=[],seen=new Set();for(const el of nodes){const txt=nm(el.innerText);"
    "if(!txt||txt.length<8||txt.length>500||!/\\b\\d{1,2}:\\d{2}\\b/.test(txt)||seen.has(txt))continue;"
    "seen.add(txt);rows.push({league:fl(el),raw_text:txt});}"
    "const p=JSON.stringify({source:location.href,captured_at:new Date().toISOString(),items:rows});"
    "navigator.clipboard.writeText(p).then(()=>alert('Đã copy '+rows.length+' trận AiScore vào Clipboard!'))"
    ".catch(()=>prompt('Copy dữ liệu (Ctrl+C):',p));})();"
)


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


def _extract_odds_tokens(text):
    """Tách các nhóm số giống tỷ lệ kèo (Châu Á / Tài Xỉu / 1X2) từ dòng copy AiScore."""
    return re.findall(r"(?<![:\d])([+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)(?![:\d])", text)


def _is_num_or_odds_token(s):
    return bool(re.match(r"^[+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?$", s))


def parse_raw_line_to_row(raw_text, current_league="", scan_time=""):
    """Phân tích 1 khối/dòng văn bản thô từ m.aiscore.com thành bản ghi chuẩn."""
    raw_str = str(raw_text or "").replace("\r\n", "\n").strip()
    if not raw_str:
        return None

    sub_lines = [re.sub(r"[ \t]+", " ", x).strip() for x in raw_str.split("\n") if x.strip()]
    flat_line = " ".join(sub_lines)

    time_match = re.search(r"\b(\d{1,2}:\d{2}(?:\s*[AP]M)?)\b", flat_line, re.I)
    if not time_match:
        return None

    gio_da = re.sub(r"\s+", " ", time_match.group(1)).upper()

    # Nhánh 1: Dữ liệu nhiều dòng từ a[href*="/match-"] hoặc Ctrl+A trên m.aiscore.com
    if len(sub_lines) >= 3:
        status = "Chưa đá"
        team_lines = []
        trailing_nums = []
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
            if cur in ("'", "-", "|"):
                idx += 1
                continue
            if _is_num_or_odds_token(cur):
                trailing_nums.append(cur)
                idx += 1
                continue
            # Dòng có chữ -> tên đội (hoặc cụm "12:30 PM HT" dính cùng 1 dòng)
            cleaned_team = re.sub(r"\b\d{1,2}:\d{2}(?:\s*[AP]M)?\b", "", cur, flags=re.I)
            cleaned_team = re.sub(r"\b(FT|HT|Live)\b", "", cleaned_team, flags=re.I).strip(" -|")
            if cleaned_team and not _is_num_or_odds_token(cleaned_team):
                team_lines.append(cleaned_team)
            idx += 1

        doi_nha = team_lines[0] if len(team_lines) >= 1 else ""
        doi_khach = team_lines[1] if len(team_lines) >= 2 else ""
        ty_so = ""
        odds_vals = trailing_nums
        if status != "Chưa đá" and len(trailing_nums) >= 2 and all(re.fullmatch(r"\d{1,2}", x) for x in trailing_nums[:2]):
            ty_so = f"{trailing_nums[0]}-{trailing_nums[1]}"
            odds_vals = trailing_nums[2:]
        keo_tham_chieu = " | ".join(odds_vals[-6:]) if odds_vals else ""
        tran_dau = f"{doi_nha} vs {doi_khach}".strip() if (doi_nha and doi_khach) else " ".join(team_lines)[:120]

        return {
            "Thoi_Gian_Quet_VN": scan_time,
            "Nguon": "AiScore Mobile (Local)",
            "Giai_Dau": current_league,
            "Gio_Da": gio_da,
            "Trang_Thai": status,
            "Tran_Dau": tran_dau,
            "Doi_Nha": doi_nha,
            "Doi_Khach": doi_khach,
            "Ty_So": ty_so,
            "Keo_Trich_Xuat": keo_tham_chieu,
            "Noi_Dung_Goc": flat_line[:250],
        }

    # Nhánh 2: Dữ liệu gom 1 dòng
    after_time = flat_line[time_match.end():].strip()
    score_match = re.search(r"\b(\d{1,2}\s*[-:]\s*\d{1,2})\b", after_time)
    ty_so = score_match.group(1).replace(" ", "") if score_match else ""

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
    keo_tham_chieu = " | ".join(odds_tokens[-6:]) if odds_tokens else ""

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

    return {
        "Thoi_Gian_Quet_VN": scan_time,
        "Nguon": "AiScore Mobile (Local)",
        "Giai_Dau": current_league,
        "Gio_Da": gio_da,
        "Trang_Thai": status,
        "Tran_Dau": tran_dau,
        "Doi_Nha": doi_nha,
        "Doi_Khach": doi_khach,
        "Ty_So": ty_so,
        "Keo_Trich_Xuat": keo_tham_chieu,
        "Noi_Dung_Goc": flat_line[:250],
    }


def normalize_aiscore_payload(raw_content):
    """Hỗ trợ cả JSON (từ snippet Console/Bookmarklet) lẫn văn bản copy trực tiếp từ m.aiscore.com."""
    scan_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    content = (raw_content or "").strip()
    if not content:
        return []

    try:
        data = json.loads(content)
        items = data.get("items", data) if isinstance(data, dict) else data
        if isinstance(items, list):
            rows = []
            seen = set()
            for item in items:
                if isinstance(item, dict):
                    if "raw_text" in item:
                        parsed = parse_raw_line_to_row(
                            item["raw_text"],
                            current_league=str(item.get("league", "")),
                            scan_time=scan_time,
                        )
                        if parsed and parsed["Noi_Dung_Goc"] not in seen:
                            seen.add(parsed["Noi_Dung_Goc"])
                            rows.append(parsed)
                    else:
                        home = str(item.get("home") or item.get("Doi_Nha") or "").strip()
                        away = str(item.get("away") or item.get("Doi_Khach") or "").strip()
                        tran = str(item.get("Tran_Dau") or (f"{home} vs {away}".strip() if (home or away) else "")).strip()
                        rows.append({
                            "Thoi_Gian_Quet_VN": scan_time,
                            "Nguon": "AiScore Mobile (Local)",
                            "Giai_Dau": str(item.get("league") or item.get("Giai_Dau") or ""),
                            "Gio_Da": str(item.get("time") or item.get("Gio_Da") or ""),
                            "Trang_Thai": str(item.get("status") or item.get("Trang_Thai") or ""),
                            "Tran_Dau": tran,
                            "Doi_Nha": home,
                            "Doi_Khach": away,
                            "Ty_So": str(item.get("score") or item.get("Ty_So") or ""),
                            "Keo_Trich_Xuat": str(item.get("odds") or item.get("Keo_Trich_Xuat") or ""),
                            "Noi_Dung_Goc": json.dumps(item, ensure_ascii=False)[:250],
                        })
            return rows
    except json.JSONDecodeError:
        pass

    # Văn bản thô copy trực tiếp từ m.aiscore.com (hỗ trợ cả dạng nhiều dòng và dạng 1 dòng/trận)
    lines = [re.sub(r"[ \t]+", " ", x).strip() for x in content.splitlines() if x.strip()]
    rows = []
    seen = set()
    current_league = ""
    nav_skip = re.compile(r"^(Live|All|Favorites|Football|Odds|Menu|Upcoming matches|Finished|Results|More|Login)$", re.I)

    # Kiểm tra xem có phải dạng nhiều dòng từ m.aiscore.com (dòng chỉ chứa HH:MM [AM/PM])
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
                    if re.fullmatch(r"\d{1,2}:\d{2}(?:\s*[AP]M)?", nxt, re.I) or nav_skip.match(nxt):
                        break
                    # Nếu gặp dòng tên nước kết thúc bằng ":" (vd "Algeria :") -> hết trận này
                    if nxt.endswith(":"):
                        break
                    # Nếu sau 2 đội bóng + số mà gặp dòng chữ dài mới (tên giải kế tiếp) -> hết trận này
                    text_in_block = sum(1 for b in block[1:] if not _is_num_or_odds_token(b) and not re.fullmatch(r"(FT|HT|'|[-|]|\d{1,3}(?:\+\d+)?'?)", b, re.I))
                    if text_in_block >= 2 and not _is_num_or_odds_token(nxt) and nxt not in ("-", "'", "|"):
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
  <title>Đồng bộ AiScore Mobile → Google Sheet</title>
  <style>
    :root {{ --bg:#0f172a; --card:#1e293b; --border:#334155; --text:#e2e8f0; --muted:#94a3b8; --accent:#22c55e; --blue:#38bdf8; --warn:#f59e0b; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); padding:20px; }}
    .wrap {{ max-width:1100px; margin:0 auto; display:grid; gap:16px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:18px; }}
    h1 {{ margin:0 0 6px; font-size:20px; }}
    h2 {{ margin:0 0 10px; font-size:15px; color:var(--blue); }}
    p, li {{ color:var(--muted); font-size:13.5px; line-height:1.5; }}
    .row {{ display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
    input[type=text], select, textarea {{
      width:100%; background:#0b1220; color:var(--text); border:1px solid var(--border);
      border-radius:8px; padding:10px 12px; font-size:13.5px;
    }}
    textarea {{ min-height:130px; font-family:ui-monospace,Consolas,monospace; font-size:12.5px; }}
    button, .bm-btn {{
      background:var(--accent); color:#052e16; border:none; border-radius:8px; padding:9px 14px;
      font-weight:700; font-size:13.5px; cursor:pointer; text-decoration:none; display:inline-block;
    }}
    button.sec {{ background:#334155; color:var(--text); font-weight:600; }}
    button.blue, .bm-btn {{ background:var(--blue); color:#082f49; }}
    button:disabled {{ opacity:0.5; cursor:not-allowed; }}
    .status {{ padding:10px 12px; border-radius:8px; background:#0b1220; border:1px solid var(--border); font-size:13px; margin-top:10px; white-space:pre-wrap; }}
    .ok {{ border-color:#16a34a; color:#86efac; }}
    .err {{ border-color:#dc2626; color:#fca5a5; }}
    table {{ width:100%; border-collapse:collapse; font-size:12.5px; margin-top:10px; }}
    th, td {{ border-bottom:1px solid var(--border); padding:7px 8px; text-align:left; }}
    th {{ color:var(--blue); position:sticky; top:0; background:#0b1220; }}
    .table-box {{ max-height:320px; overflow:auto; border:1px solid var(--border); border-radius:8px; }}
    code {{ background:#0b1220; padding:2px 6px; border-radius:4px; color:#cbd5e1; }}
  </style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>Công cụ đồng bộ AiScore Mobile → Google Sheet</h1>
    <p>Chạy trực tiếp trên máy cá nhân để không bị Cloudflare chặn IP cloud, đẩy vào tab <code>AiScore_Mobile_Sync</code> qua đúng <code>WEBAPP_URL</code> của bạn.</p>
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
    <h2>Bước 2: Lấy dữ liệu trên https://m.aiscore.com/</h2>
    <p>Mở <a href="https://m.aiscore.com/" target="_blank" style="color:var(--blue)">https://m.aiscore.com/</a> trên trình duyệt (nên bật chế độ điện thoại nếu muốn xem bản mobile), chọn 1 trong 2 cách:</p>
    <div class="row" style="margin-bottom:8px;">
      <a class="bm-btn" href="{bookmarklet_href}" title="Kéo nút này lên thanh Dấu trang (Bookmark Bar)">📌 Kéo lên Bookmark: Lấy AiScore</a>
      <button class="sec" onclick="copySnippet()">Copy đoạn JS (dùng ở F12 Console)</button>
    </div>
    <p style="margin:0;">• Kéo nút xanh <b>Lấy AiScore</b> lên thanh Dấu trang → khi xem trang <code>m.aiscore.com</code> chỉ cần bấm nút đó 1 cái.<br/>• Hoặc bôi đen / <code>Ctrl+A</code> → <code>Ctrl+C</code> trực tiếp danh sách trận trên trang <code>m.aiscore.com</code>.</p>
  </div>

  <div class="card">
    <h2>Bước 3: Xem trước & Đẩy lên Google Sheet</h2>
    <div class="row" style="margin-bottom:10px;">
      <button class="blue" onclick="loadClipboard()">1. Đọc từ Clipboard & Phân tích</button>
      <button class="sec" onclick="parseTextarea()">Phân tích nội dung bên dưới</button>
      <div style="width:190px;"><input id="sheetName" type="text" value="AiScore_Mobile_Sync" placeholder="Tên tab Sheet" /></div>
      <div style="width:150px;">
        <select id="sheetMode">
          <option value="replace">Ghi đè (replace)</option>
          <option value="append">Ghi nối tiếp (append)</option>
        </select>
      </div>
      <button id="pushBtn" onclick="pushSheet()" disabled>2. Đẩy lên Google Sheet</button>
    </div>
    <textarea id="rawInput" placeholder="Hoặc dán (Ctrl+V) dữ liệu JSON / text đã copy từ m.aiscore.com vào đây..."></textarea>
    <div id="syncStatus" class="status">Chưa có dữ liệu. Hãy copy từ m.aiscore.com rồi bấm "Đọc từ Clipboard & Phân tích".</div>
    <div id="previewBox" class="table-box" style="display:none;margin-top:10px;">
      <table>
        <thead><tr><th>Giải đấu</th><th>Giờ</th><th>Trạng thái</th><th>Trận đấu</th><th>Tỷ số</th><th>Kèo trích xuất</th></tr></thead>
        <tbody id="previewBody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
const SNIPPET = {snippet_json};
let parsedRows = [];

async function init() {{
  const r = await fetch('/api/status');
  const d = await r.json();
  const el = document.getElementById('urlStatus');
  if (d.has_webapp_url) {{
    el.className = 'status ok';
    el.textContent = 'Đã sẵn sàng WEBAPP_URL: ' + d.masked_url;
  }} else {{
    el.className = 'status err';
    el.textContent = 'Chưa lưu WEBAPP_URL. Hãy dán link Google Apps Script của bạn ở trên và bấm "Lưu WEBAPP_URL".';
  }}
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
    alert('Đã copy đoạn JS! Vào m.aiscore.com -> F12 -> Console -> Ctrl+V -> Enter.');
  }});
}}

function renderRows(rows) {{
  parsedRows = rows || [];
  const box = document.getElementById('previewBox');
  const body = document.getElementById('previewBody');
  const btn = document.getElementById('pushBtn');
  body.innerHTML = '';
  if (!parsedRows.length) {{
    box.style.display = 'none';
    btn.disabled = true;
    return;
  }}
  for (const row of parsedRows) {{
    const tr = document.createElement('tr');
    for (const k of ['Giai_Dau','Gio_Da','Trang_Thai','Tran_Dau','Ty_So','Keo_Trich_Xuat']) {{
      const td = document.createElement('td');
      td.textContent = row[k] || '';
      tr.appendChild(td);
    }}
    body.appendChild(tr);
  }}
  box.style.display = 'block';
  btn.disabled = false;
}}

async function loadClipboard() {{
  const st = document.getElementById('syncStatus');
  st.className = 'status';
  st.textContent = 'Đang đọc Clipboard...';
  const r = await fetch('/api/parse-clipboard', {{ method:'POST' }});
  const d = await r.json();
  if (d.raw_preview) document.getElementById('rawInput').value = d.raw_preview;
  if (d.ok && d.rows.length) {{
    st.className = 'status ok';
    st.textContent = 'Đã phân tích ' + d.rows.length + ' trận từ Clipboard. Kiểm tra bảng bên dưới rồi bấm "Đẩy lên Google Sheet".';
    renderRows(d.rows);
  }} else {{
    st.className = 'status err';
    st.textContent = d.error || 'Không tìm thấy dòng trận đấu hợp lệ trong Clipboard.';
    renderRows([]);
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
    def _send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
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

    def do_GET(self):
        if self.path == "/api/status":
            url = resolve_webapp_url()
            self._send_json(200, {"has_webapp_url": bool(url), "masked_url": mask_url(url)})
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

            if self.path == "/api/parse-clipboard":
                raw = read_clipboard_text()
                rows = normalize_aiscore_payload(raw)
                self._send_json(200, {"ok": bool(rows), "rows": rows, "raw_preview": raw[:8000]})
                return

            if self.path == "/api/parse":
                data = self._read_json()
                rows = normalize_aiscore_payload(data.get("raw_content", ""))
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
                self._send_json(200, {"ok": True, "sheet_name": sheet_name, "response": resp_text})
                return

            self.send_error(404)
        except Exception as ex:
            self._send_json(500, {"ok": False, "error": str(ex)})


def start_ui_server(port=8765, open_browser=True):
    server = ThreadingHTTPServer(("127.0.0.1", port), AiScoreUIHandler)
    url = f"http://127.0.0.1:{port}"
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
    print(f">>> Đang theo dõi Clipboard (tab đích: {sheet_name}). Copy ở m.aiscore.com để tự động đẩy...")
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
        description="Đồng bộ dữ liệu AiScore Mobile từ máy cá nhân lên Google Sheet qua WEBAPP_URL."
    )
    parser.add_argument("--ui", action="store_true", help="Mở giao diện web cục bộ (1-click) trên trình duyệt.")
    parser.add_argument("--port", type=int, default=8765, help="Cổng chạy giao diện --ui (mặc định: 8765).")
    parser.add_argument("--no-browser", action="store_true", help="Không tự mở trình duyệt khi chạy --ui.")
    parser.add_argument("--watch", action="store_true", help="Tự động theo dõi Clipboard và đẩy ngay khi copy từ m.aiscore.com.")
    parser.add_argument("--from-clipboard", action="store_true", help="Đọc dữ liệu đã copy từ m.aiscore.com trong Clipboard.")
    parser.add_argument("--from-file", type=str, default="", help="Đọc dữ liệu từ file .json hoặc .txt đã lưu.")
    parser.add_argument("--print-snippet", action="store_true", help="In đoạn JS snippet để dán vào Console trên m.aiscore.com.")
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
        print("=== ĐOẠN JS COPY DỮ LIỆU TỪ m.aiscore.com ===")
        print("1) Mở https://m.aiscore.com/ trên Chrome/Edge (hoặc F12 -> bật chế độ điện thoại).")
        print("2) Vào tab Console, dán đoạn mã dưới đây và nhấn Enter (dữ liệu sẽ tự copy vào Clipboard):")
        print()
        print(AISCORE_CONSOLE_SNIPPET)
        print()
        print("3) Quay lại terminal và chạy:")
        print("   python local_aiscore_sync.py --from-clipboard")
        print("Hoặc mở giao diện bấm nút trực quan: python local_aiscore_sync.py --ui")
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

    print(f">>> Đã phân tích {len(rows)} trận từ AiScore Mobile.")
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
