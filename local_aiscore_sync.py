"""Công cụ thu thập CHỈ CÁC TRẬN ĐANG DIỄN RA (Live) & diễn biến chi tiết soi Tài/Xỉu Góc từ aiscore.com.

Bỏ qua toàn bộ trận chuẩn bị diễn ra (Scheduled) và trận đã kết thúc (FT).
Đồng bộ chung vào 1 sheet duy nhất: Fair_Odds_Python (mục AISCORE_LIVE ở bên dưới),
không tạo thêm sheet mới.
"""

import argparse
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlsplit
import requests
import ldplayer_aiscore_sync as ldp

DEFAULT_LIVE_SHEET = "Fair_Odds_Python"
AISCORE_SECTION_ID = "AISCORE_LIVE"
AISCORE_SECTION_TITLE = "TRẬN ĐANG DIỄN RA & DIỄN BIẾN GÓC (AISCORE LIVE)"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEBAPP_FILE = os.path.join(BASE_DIR, "webapp_url.txt")
LIVE_CACHE_FILE = os.path.join(BASE_DIR, "live_cache.json")
PIN_FILE = os.path.join(BASE_DIR, "aiscore_pin.txt")
SESSION_SECRET_FILE = os.path.join(BASE_DIR, ".session_secret")
SESSION_COOKIE_NAME = "aiscore_sess"
SESSION_TTL_SECONDS = 30 * 24 * 3600


def _norm_base_path(raw):
    bp = str(raw or "").strip()
    if not bp or bp == "/":
        return ""
    if not bp.startswith("/"):
        bp = "/" + bp
    return bp.rstrip("/")


def _load_or_create_session_secret():
    env_sec = os.environ.get("AISCORE_SESSION_SECRET", "").strip()
    if env_sec:
        return env_sec
    if os.path.exists(SESSION_SECRET_FILE):
        try:
            with open(SESSION_SECRET_FILE, "r", encoding="utf-8") as f:
                val = f.read().strip()
                if len(val) >= 32:
                    return val
        except OSError:
            pass
    sec = secrets.token_hex(32)
    try:
        with open(SESSION_SECRET_FILE, "w", encoding="utf-8") as f:
            f.write(sec + "\n")
        if os.name != "nt":
            os.chmod(SESSION_SECRET_FILE, 0o600)
    except OSError:
        pass
    return sec


SESSION_SECRET = _load_or_create_session_secret()
SERVER_CONFIG = {
    "base_path": _norm_base_path(os.environ.get("AISCORE_BASE_PATH", "")),
    "trading_url": os.environ.get("AISCORE_TRADING_URL", "").strip(),
    "screen_url": os.environ.get("AISCORE_SCREEN_URL", "").strip(),
}


def resolve_access_pin():
    env_pin = os.environ.get("AISCORE_ACCESS_PIN", "").strip()
    if env_pin:
        return env_pin
    if os.path.exists(PIN_FILE):
        try:
            with open(PIN_FILE, "r", encoding="utf-8") as f:
                val = f.read().strip()
                if val:
                    return val
        except OSError:
            pass
    return ""


def trust_proxy_auth_enabled():
    return os.environ.get("AISCORE_TRUST_PROXY_AUTH", "").strip().lower() in ("1", "true", "yes", "on")


def _make_session_token(pin):
    exp = str(int(time.time()) + SESSION_TTL_SECONDS)
    key = hashlib.sha256(f"{SESSION_SECRET}:{pin}".encode("utf-8")).digest()
    sig = hmac.new(key, exp.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def _verify_session_token(token, pin):
    if not token or not pin or "." not in token:
        return False
    exp_str, sig = token.split(".", 1)
    if not exp_str.isdigit():
        return False
    if int(exp_str) < int(time.time()):
        return False
    key = hashlib.sha256(f"{SESSION_SECRET}:{pin}".encode("utf-8")).digest()
    expected = hmac.new(key, exp_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)

# JS chạy trực tiếp trên tab https://www.aiscore.com/ (lọc trận Live + tự động mở từng trận lấy diễn biến) hoặc /match-...
AISCORE_CONSOLE_SNIPPET = r"""(async () => {
  if (window.__aiScoreSyncRunning) { alert('Đang chạy thu thập AiScore Live, vui lòng đợi...'); return; }
  window.__aiScoreSyncRunning = true;

  const cl = s => (s || '').replace(/[ \t]+/g, ' ').trim();
  const nm = s => (s || '').split(/\r?\n/).map(cl).filter(Boolean).join('\n');
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const cleanMatchHref = h => (h || '').split('#')[0].split('?')[0].replace(/\/(h2h|odds|lineups|stats)\/?$/, '');

  let box = document.getElementById('__aiscore_sync_hud');
  if (box) box.remove();
  box = document.createElement('div');
  box.id = '__aiscore_sync_hud';
  box.style.cssText = 'position:fixed;top:14px;right:14px;z-index:2147483647;background:#0f172a;color:#e2e8f0;border:2px solid #38bdf8;border-radius:10px;padding:12px 16px;font:600 13px/1.45 system-ui,sans-serif;box-shadow:0 10px 28px rgba(0,0,0,.45);max-width:420px;';
  document.body.appendChild(box);
  const setHud = (msg, color = '#38bdf8', extraBtn = null) => {
    box.style.borderColor = color;
    box.innerHTML = '';
    const span = document.createElement('div');
    span.textContent = msg;
    box.appendChild(span);
    if (extraBtn) box.appendChild(extraBtn);
  };

  const postIngest = async (items, sourceUrl, autoPush = true) => {
    try {
      const resp = await fetch('http://127.0.0.1:8765/api/ingest', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: sourceUrl, auto_push: autoPush, items })
      });
      const data = await resp.json();
      return { ok: !!(resp.ok && data.ok), data };
    } catch (e) {
      return { ok: false, data: null };
    }
  };

  const extractDetailFromDoc = async (doc, pageUrl, fallbackStatus = '') => {
    const q = sel => doc.querySelector(sel);
    const qAll = sel => doc.querySelectorAll(sel);
    const league = cl(q('.comp-name a, .comp-name')?.innerText || '');
    const home = cl(q('.home-box .teamName a, a[itemprop="homeTeam"], .home-box .teamName')?.innerText || '');
    const away = cl(q('.away-box .teamName a, a[itemprop="awayTeam"], .away-box .teamName')?.innerText || '');
    const homeScore = cl(q('.matchStatus2 .home-score')?.innerText || '');
    const awayScore = cl(q('.matchStatus2 .away-score')?.innerText || '');
    const domStatus = cl(q('.scoreBox .h-16 .color-red, .matchStatus2 .color-red')?.innerText || '');
    const statusText = domStatus || fallbackStatus || '';
    const htText = cl(q('.scoreBox .smallStatus')?.innerText || '');

    const cornersHome = cl(q('.stats .home .corners')?.innerText || '');
    const cornersAway = cl(q('.stats .away .corners')?.innerText || '');
    const ycHome = cl(q('.stats .home .yellow-card')?.innerText || '');
    const ycAway = cl(q('.stats .away .yellow-card')?.innerText || '');
    const rcHome = cl(q('.stats .home .red-card')?.innerText || '');
    const rcAway = cl(q('.stats .away .red-card')?.innerText || '');
    const possBars = Array.from(qAll('.stats .el-progress[aria-valuenow]')).map(el => el.getAttribute('aria-valuenow') || '');

    const trackerStats = {};
    for (const row of qAll('.stats2 > div.flex.border-box')) {
      const lbl = cl(row.querySelector('.text-center')?.innerText || '');
      const hv = cl(row.querySelector('.mr-xs')?.innerText || '');
      const av = cl(row.querySelector('.ml-xs')?.innerText || '');
      if (lbl) trackerStats[lbl] = [hv, av];
    }

    const readStatsInfo = () => {
      const info = {};
      const boxInfo = q('.statsInfo');
      if (!boxInfo) return info;
      const possNums = Array.from(boxInfo.querySelectorAll('.ballPossession .num')).map(x => cl(x.innerText));
      if (possNums.length >= 2) info['Possession'] = [possNums[0], possNums[1]];
      const shotNums = Array.from(boxInfo.querySelectorAll('.totalShots .num')).map(x => cl(x.innerText));
      if (shotNums.length >= 2) info['Total Shots'] = [shotNums[0], shotNums[1]];
      for (const li of boxInfo.querySelectorAll('ul.statsData > li')) {
        const hn = cl(li.querySelector('.homeNum')?.innerText || '');
        const an = cl(li.querySelector('.awayNum')?.innerText || '');
        const clone = li.cloneNode(true);
        clone.querySelectorAll('.num').forEach(n => n.remove());
        const lbl = cl(clone.innerText);
        if (lbl) info[lbl] = [hn, an];
      }
      return info;
    };

    const fullStatsInfo = readStatsInfo();
    let h1StatsInfo = {};
    const periodBtns = Array.from(qAll('.statsInfo .btnBox span'));
    const btnH1 = periodBtns.find(b => /1st\s*Half/i.test(cl(b.innerText)));
    const btnMatch = periodBtns.find(b => /Match/i.test(cl(b.innerText)));
    if (btnH1 && !btnH1.classList.contains('activeBtn')) {
      btnH1.click();
      await sleep(260);
      h1StatsInfo = readStatsInfo();
      if (btnMatch) {
        btnMatch.click();
        await sleep(120);
      }
    }

    const readOddsCol = (sel) => {
      const rows = [];
      for (const r of qAll(`.flex.odds ${sel} .row.box`)) {
        const vals = Array.from(r.children).map(c => cl(c.innerText)).filter(Boolean);
        rows.push(vals.join(' | '));
      }
      return rows;
    };

    const events = [];
    const comm = q('#Commentary');
    if (comm) {
      for (const cb of comm.querySelectorAll('.list .child-box')) {
        const t = cl(cb.innerText);
        if (t && t.length <= 120) events.push(t);
        if (events.length >= 8) break;
      }
    }

    return {
      source_type: 'aiscore_live_detail',
      href: cleanMatchHref(pageUrl),
      league,
      home,
      away,
      score: (homeScore !== '' && awayScore !== '') ? `${homeScore}-${awayScore}` : '',
      status_text: statusText,
      ht_text: htText,
      corners_tracker: [cornersHome, cornersAway],
      yellow_cards: [ycHome, ycAway],
      red_cards: [rcHome, rcAway],
      possession_tracker: possBars.slice(0, 2),
      tracker_stats: trackerStats,
      full_stats_info: fullStatsInfo,
      h1_stats_info: h1StatsInfo,
      odds_eu: readOddsCol('.table.eu'),
      odds_asia: readOddsCol('.table.asia'),
      odds_bs: readOddsCol('.table.bs'),
      odds_corner: readOddsCol('.table.corner'),
      events
    };
  };

  const isDetailPage = location.pathname.includes('/match-') && !document.querySelector('.comp-container');

  // Mở sẵn 1 tab phụ dùng lại (cùng domain aiscore.com) ngay lúc click để trình duyệt không chặn popup
  let workerWin = null;
  if (!isDetailPage && document.querySelector('a.match-container .status.minitext.on')) {
    try {
      workerWin = window.open('about:blank', 'aiscore_detail_worker');
      if (workerWin && workerWin.document && workerWin.document.body) {
        workerWin.document.body.innerHTML = '<div style="font:600 15px system-ui;padding:28px;background:#0f172a;color:#e2e8f0;min-height:100vh;">⏳ Đang gom danh sách trận Live, chuẩn bị tự động vào từng trận...</div>';
      }
    } catch (e) { workerWin = null; }
  }

  try {
    if (isDetailPage) {
      setHud('⏳ Đang đọc diễn biến & kèo Live của trận đấu...');
      const detailItem = await extractDetailFromDoc(document, location.href);
      const res = await postIngest([detailItem], location.href, true);
      if (res.ok) {
        setHud(`✅ Đã gộp diễn biến ${detailItem.home} vs ${detailItem.away} vào tab ${res.data.sheet_name} (${res.data.count} trận Live)!`, '#22c55e');
        setTimeout(() => box && box.remove(), 6000);
        return;
      }
      const payloadStr = JSON.stringify({ source: location.href, captured_at: new Date().toISOString(), items: [detailItem] });
      const btn = document.createElement('button');
      btn.textContent = '📋 Copy diễn biến trận Live';
      btn.style.cssText = 'margin-top:8px;width:100%;padding:8px 10px;border:none;border-radius:6px;background:#22c55e;color:#052e16;font-weight:700;cursor:pointer;';
      btn.onclick = () => navigator.clipboard.writeText(payloadStr).then(() => {
        setHud('✅ Đã copy diễn biến trận! Dán vào tab 127.0.0.1:8765.', '#22c55e');
        setTimeout(() => box && box.remove(), 5000);
      });
      setHud('⚠️ Chưa bật Dong_Bo_AiScore.bat. Bấm Copy:', '#f59e0b', btn);
      return;
    }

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

    const liveTab = Array.from(document.querySelectorAll('.changTabBox .changeItem')).find(el => /\bLive\b/i.test(cl(el.innerText)));
    if (liveTab && !liveTab.classList.contains('activeLiveTab')) {
      liveTab.click();
      await sleep(450);
    }

    const matchMap = new Map();
    const collectLiveVisible = (marketName) => {
      for (const comp of document.querySelectorAll('.comp-container')) {
        const cName = cl(comp.querySelector('.title .country-name')?.innerText || '').replace(/:$/, '');
        const lName = cl(comp.querySelector('.title .compe-name')?.innerText || '');
        const league = [cName, lName].filter(Boolean).join(' - ');

        for (const m of comp.querySelectorAll('a.match-container, a[href*="/match-"]')) {
          if (!m.querySelector('.v-st-box .status.minitext.on')) continue;

          const hrefRaw = m.getAttribute('href') || '';
          const fullHref = hrefRaw ? (hrefRaw.startsWith('http') ? hrefRaw : ('https://www.aiscore.com' + hrefRaw)) : '';
          const href = cleanMatchHref(fullHref);
          const stRaw = nm(m.querySelector('.v-st-box')?.innerText || '');
          const tt = extractVtt(m.querySelector('.v-tt-box'));
          const ftRaw = cl(m.querySelector('.v-ft-box')?.innerText || '');
          const oddCells = Array.from(m.querySelectorAll('ul.newOddsBox li, ul.odds li')).map(li => cl(li.innerText)).filter(Boolean);
          const key = href || (stRaw + '|' + tt.home + '|' + tt.away);
          if (!key) continue;

          let rec = matchMap.get(key);
          if (!rec) {
            rec = {
              source_type: 'aiscore_live_list',
              league,
              href,
              st_text: stRaw,
              home: tt.home,
              away: tt.away,
              score: tt.score,
              ft_text: ftRaw,
              markets: {}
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
    };

    const scrollLiveOnly = async (label) => {
      const se = document.scrollingElement || document.documentElement;
      const step = Math.max(550, Math.floor(window.innerHeight * 0.8));
      let y = 0;
      let noLiveStreak = 0;
      while (y <= Math.max(se.scrollHeight, document.body.scrollHeight)) {
        window.scrollTo(0, y);
        await sleep(110);
        collectLiveVisible(label);
        const visibleLiveCount = document.querySelectorAll('a.match-container .status.minitext.on').length;
        setHud(`⏳ [${label}] Đang lọc trận Live... (${matchMap.size} trận)`);
        if (visibleLiveCount === 0 && matchMap.size > 0) {
          noLiveStreak++;
          if (noLiveStreak >= 2) break;
        } else {
          noLiveStreak = 0;
        }
        const maxY = Math.max(se.scrollHeight, document.body.scrollHeight);
        if (y + window.innerHeight >= maxY) break;
        y += step;
      }
    };

    const switchMarket = async (targetName) => {
      const trigger = document.querySelector('.oddListBox');
      if (!trigger) return false;
      trigger.click();
      await sleep(140);
      const target = Array.from(document.querySelectorAll('.oddListBox .oddList p')).find(p => cl(p.innerText) === targetName);
      if (!target) {
        if (document.querySelector('.oddListBox .oddList')) trigger.click();
        return false;
      }
      if (!target.classList.contains('activeOddList')) {
        target.click();
        await sleep(460);
      } else {
        trigger.click();
        await sleep(100);
      }
      return true;
    };

    const markets = ['Total Corners', '1 X 2', 'Asian Handicap', 'Total Goals'];
    if (document.querySelector('.oddListBox')) {
      for (let i = 0; i < markets.length; i++) {
        setHud(`⏳ [${i + 1}/4] Đang lấy kèo ${markets[i]}... (${matchMap.size} trận Live)`);
        if (await switchMarket(markets[i])) await scrollLiveOnly(markets[i]);
      }
      await switchMarket('Total Corners');
    } else {
      await scrollLiveOnly('AiScore Live');
    }
    window.scrollTo(0, 0);

    const items = Array.from(matchMap.values());
    if (!items.length) {
      if (workerWin && !workerWin.closed) workerWin.close();
      setHud('ℹ️ Hiện không có trận nào đang diễn ra (Live) trên aiscore.com.', '#f59e0b');
      return;
    }

    const payloadStr = JSON.stringify({ source: location.href, captured_at: new Date().toISOString(), items });
    setHud(`⏳ Đang lưu ${items.length} trận Live và chuẩn bị vào từng trận...`, '#f59e0b');
    const listRes = await postIngest(items, location.href, false);
    if (!listRes.ok) {
      if (workerWin && !workerWin.closed) workerWin.close();
      const btn = document.createElement('button');
      btn.textContent = `📋 Bấm Copy ${items.length} trận Live`;
      btn.style.cssText = 'margin-top:8px;width:100%;padding:8px 10px;border:none;border-radius:6px;background:#22c55e;color:#052e16;font-weight:700;cursor:pointer;';
      btn.onclick = () => navigator.clipboard.writeText(payloadStr).then(() => {
        setHud(`✅ Đã copy ${items.length} trận Live! Sang tab 127.0.0.1:8765 bấm "Đọc từ Clipboard".`, '#22c55e');
        setTimeout(() => box && box.remove(), 6000);
      });
      setHud(`⚠️ Chưa bật Dong_Bo_AiScore.bat (127.0.0.1:8765). Đã gom ${items.length} trận Live:`, '#f59e0b', btn);
      return;
    }

    const crawlAllMatches = async (w) => {
      window.__aiScoreSyncRunning = true;
      let stopped = false;
      let okCount = 0;
      let cfCount = 0;
      const stopBtn = document.createElement('button');
      stopBtn.textContent = '⏹️ Dừng quét & Đẩy Google Sheet ngay';
      stopBtn.style.cssText = 'margin-top:8px;width:100%;padding:7px 10px;border:none;border-radius:6px;background:#ef4444;color:#fff;font-weight:700;cursor:pointer;';
      stopBtn.onclick = () => { stopped = true; stopBtn.disabled = true; stopBtn.textContent = 'Đang dừng...'; };

      const liveLinks = items.filter(it => it.href && it.href.includes('/match-'));
      try {
        for (let idx = 0; idx < liveLinks.length; idx++) {
          if (stopped || !w || w.closed) break;
          const it = liveLinks[idx];
          const targetUrl = cleanMatchHref(it.href);
          const slugPart = (targetUrl.split('/').filter(Boolean).pop() || '').slice(0, 12);
          setHud(`⏳ [${idx + 1}/${liveLinks.length}] Đang vào: ${it.home} vs ${it.away} (Đã xong: ${okCount})`, '#38bdf8', stopBtn);

          try { w.location.href = targetUrl; } catch (e) { continue; }
          await sleep(800);

          let hydratedDoc = null;
          let cfHit = false;
          const tStart = Date.now();
          let readySince = 0;
          while (Date.now() - tStart < 13500) {
            if (stopped || !w || w.closed) break;
            try {
              const d = w.document;
              const curHref = w.location && w.location.href ? w.location.href : '';
              if (d && (d.title || '').includes('Just a moment')) {
                if (!readySince) readySince = Date.now();
                if (Date.now() - readySince > 4500) { cfHit = true; break; }
              } else if (d && d.readyState === 'complete' && (!slugPart || curHref.includes(slugPart))) {
                if (!readySince) readySince = Date.now();
                const hasTeams = !!d.querySelector('.home-box .teamName, a[itemprop="homeTeam"]');
                const hasRich = !!d.querySelector('.stats2 .mr-xs, .statsInfo .ballPossession .num, .statsInfo ul.statsData li');
                const hasBasic = hasTeams && !!d.querySelector('.stats .home .corners, .flex.odds .table.corner .row.box, .matchStatus2');
                if ((hasTeams && hasRich) || (hasBasic && Date.now() - readySince >= 2800) || (Date.now() - readySince >= 5500)) {
                  await sleep(900);
                  hydratedDoc = d;
                  break;
                }
              }
            } catch (e) {}
            await sleep(350);
          }

          if (cfHit) { cfCount++; continue; }
          if (stopped || !w || w.closed) break;
          if (hydratedDoc) {
            const detail = await extractDetailFromDoc(hydratedDoc, w.location.href, it.st_text);
            const pushNow = (idx === liveLinks.length - 1 || (idx + 1) % 3 === 0);
            const rDet = await postIngest([detail], targetUrl, pushNow);
            if (rDet.ok) okCount++;
          }
        }

        if (w && !w.closed) w.close();
        try {
          await fetch('http://127.0.0.1:8765/api/push', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({})
          });
        } catch (e) {}

        const extraNote = cfCount > 0 ? ` (${cfCount} trận bị Cloudflare chặn)` : '';
        setHud(`✅ Đã vào chi tiết ${okCount}/${liveLinks.length} trận Live (Cầm bóng, Nguy hiểm, Sút, Góc H1/H2) -> Tab ${listRes.data.sheet_name}!${extraNote}`, '#22c55e');
        setTimeout(() => box && box.remove(), 9000);
      } finally {
        window.__aiScoreSyncRunning = false;
      }
    };

    if (workerWin && !workerWin.closed) {
      await crawlAllMatches(workerWin);
      return;
    }

    const startBtn = document.createElement('button');
    startBtn.textContent = `🚀 Tự động vào từng trận (${items.length} trận Live)`;
    startBtn.style.cssText = 'margin-top:8px;width:100%;padding:9px 10px;border:none;border-radius:6px;background:#22c55e;color:#052e16;font-weight:700;cursor:pointer;';
    startBtn.onclick = async () => {
      const w = window.open('about:blank', 'aiscore_detail_worker');
      if (!w) {
        alert('Trình duyệt đang chặn cửa sổ bật lên (Popup). Hãy bấm Cho phép Popup cho aiscore.com hoặc dùng nút "Mở trận chưa có diễn biến" trên tab 127.0.0.1:8765.');
        return;
      }
      await crawlAllMatches(w);
    };
    setHud(`✅ Đã lưu danh sách ${items.length} trận Live. Bấm nút dưới để tự vào từng trận lấy cầm bóng/nguy hiểm:`, '#22c55e', startBtn);
  } finally {
    window.__aiScoreSyncRunning = false;
  }
})();"""


def _build_bookmarklet(js_code):
    lines = [
        ln.strip()
        for ln in js_code.splitlines()
        if ln.strip() and not ln.strip().startswith("//")
    ]
    return "javascript:" + quote("\n".join(lines))


BOOKMARKLET_JS = _build_bookmarklet(AISCORE_CONSOLE_SNIPPET)

UNIFIED_LIVE_COLUMNS = [
    "Thoi_Gian_Quet_VN",
    "Trang_Thai_Du_Lieu",
    "Giai_Dau",
    "Tran_Dau",
    "Phut_Live",
    "Ty_So_FT",
    "Ty_So_HT",
    "Phat_Goc_H_A",
    "Tong_Goc",
    "Goc_H1",
    "Goc_H2",
    "Tan_Cong_H_A",
    "Tan_Cong_Nguy_Hiem_H_A",
    "DA_Moi_Phut",
    "Sut_Trung_Dich_H_A",
    "Sut_Truot_H_A",
    "Sut_Bi_Chan_H_A",
    "Tong_Sut",
    "Sut_Moi_Phut",
    "Kiem_Soat_Bong_%",
    "The_Vang_H_A",
    "The_Do_H_A",
    "Viet_Vi_H_A",
    "Du_Phong_Goc_90",
    "Cua_So_Goc_V2",
    "Khoang_Cach_Dline",
    "Du_Phong_Goc_Them",
    "Xac_Suat_Poisson_%",
    "Diem_Tin_Cay_V2",
    "Khuyen_Nghi_Goc_V2",
    "Trang_Thai_Bo_Loc",
    "Keo_Goc_Mo",
    "Keo_Goc_Truoc_Tran",
    "Keo_Goc_Live",
    "Keo_Chau_A_Truoc_Tran",
    "Keo_Chau_A_Live",
    "Keo_Tai_Xiu_Live",
    "Keo_1X2_Live",
    "Goi_Y_Tai_Xiu_Goc",
    "Su_Kien_Chinh",
    "Link_Tran",
]

DETAIL_ONLY_COLS = [
    "Goc_H1",
    "Goc_H2",
    "Tan_Cong_H_A",
    "Tan_Cong_Nguy_Hiem_H_A",
    "DA_Moi_Phut",
    "Sut_Trung_Dich_H_A",
    "Sut_Truot_H_A",
    "Sut_Bi_Chan_H_A",
    "Tong_Sut",
    "Sut_Moi_Phut",
    "Kiem_Soat_Bong_%",
    "The_Vang_H_A",
    "The_Do_H_A",
    "Viet_Vi_H_A",
    "Keo_Goc_Mo",
    "Keo_Goc_Truoc_Tran",
    "Keo_Chau_A_Truoc_Tran",
    "Su_Kien_Chinh",
]


def _load_live_cache():
    if os.path.exists(LIVE_CACHE_FILE):
        try:
            with open(LIVE_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("rows"), list):
                    if data.get("sheet_name") in ("", "AiScore_Live_Goc", None):
                        data["sheet_name"] = DEFAULT_LIVE_SHEET
                    enriched = []
                    for r in data["rows"]:
                        if isinstance(r, dict):
                            try:
                                enriched.append(analyze_row_with_v2(r))
                            except Exception:
                                enriched.append(r)
                    data["rows"] = enriched
                    return data
        except Exception:
            pass
    return {"rows": [], "updated_at": "", "last_push": "", "sheet_name": DEFAULT_LIVE_SHEET}


def _save_live_cache(state):
    with open(LIVE_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def read_clipboard_text():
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
    return url if len(url) <= 42 else (url[:28] + "..." + url[-12:])


def _clean_aiscore_team(name):
    s = str(name or "").strip()
    if re.match(r"^V(?=[A-ZÀ-Ýİ])(?!VV)", s):
        s = s[1:].strip()
    return s


def _to_int(val):
    try:
        s = re.sub(r"[^\d-]", "", str(val or ""))
        return int(s) if s != "" else None
    except ValueError:
        return None


def _parse_minute_num(status_str):
    s = str(status_str or "").strip()
    if re.search(r"(Half\s*Time|\bHT\b)", s, re.I):
        return 45
    if re.search(r"(Finished|\bFT\b)", s, re.I):
        return 90
    m = re.search(r"(\d{1,3})", s)
    if m:
        return min(95, max(1, int(m.group(1))))
    return None


def _is_scheduled_status(status_str):
    s = str(status_str or "").strip()
    if not s:
        return True
    return s in ("-", "Chưa đá", "Scheduled", "NS")


def _parse_pair_sum(pair_val):
    if isinstance(pair_val, (list, tuple)) and len(pair_val) >= 2:
        h = _to_int(pair_val[0])
        a = _to_int(pair_val[1])
        if h is not None and a is not None:
            return f"{h}-{a}", h + a
        return "", None
    m = re.search(r"(\d{1,3})\s*-\s*(\d{1,3})", str(pair_val or ""))
    if m:
        h, a = int(m.group(1)), int(m.group(2))
        return f"{h}-{a}", h + a
    return "", None


def _parse_st_text(st_text):
    flat = re.sub(r"\s+", " ", str(st_text or "")).strip()
    time_m = re.search(r"\b(\d{1,2}:\d{2}(?:\s*[AP]M)?)\b", flat, re.I)
    rest = (flat[:time_m.start()] + " " + flat[time_m.end():]).strip() if time_m else flat
    rest = rest.strip(" -|")

    status = "-"
    if re.search(r"\b(FT|Finished)\b", rest, re.I):
        status = "FT"
    elif re.search(r"\b(HT|Half)\b", rest, re.I):
        status = "HT"
    elif re.search(r"(\d{1,3}(?:\+)?)\s*'?$", rest):
        m_min = re.search(r"(\d{1,3}(?:\+)?)", rest)
        if m_min:
            status = f"{m_min.group(1)}'"
    return status


def _parse_ft_text(ft_text):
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
    clean = [re.sub(r"\s+", " ", str(c)).strip() for c in cells if str(c).strip() and str(c).strip() != "-"]
    if not clean:
        return ""
    if len(clean) == 3:
        return f"{clean[0]} (O:{clean[1]} / U:{clean[2]})"
    return " | ".join(clean)


def _to_decimal_odds(val):
    try:
        v = float(str(val or "").strip())
    except ValueError:
        return None
    if v <= 0:
        return None
    return round(v + 1.0, 3) if v < 1.35 else round(v, 3)


def _extract_corner_line_from_text(corner_str):
    line, _, _ = _parse_corner_market_values(corner_str)
    return line


def _parse_corner_market_values(corner_str):
    """Trả về (line_float, odds_over_decimal, odds_under_decimal) từ chuỗi kèo góc AiScore."""
    s = str(corner_str or "").strip()
    if not s:
        return None, None, None

    m_ou = re.match(
        r"(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)\s*\(O:\s*([\d.]+)\s*/\s*U:\s*([\d.]+)\)",
        s,
        re.I,
    )
    if m_ou:
        return (
            _parse_line_token(m_ou.group(1)),
            _to_decimal_odds(m_ou.group(2)),
            _to_decimal_odds(m_ou.group(3)),
        )

    parts = [p.strip() for p in s.split("|") if p.strip() and p.strip() != "-"]
    if len(parts) >= 3:
        # AiScore bảng chi tiết thường theo thứ tự Over | Line | Under hoặc Line | Over | Under
        p0, p1, p2 = parts[0], parts[1], parts[2]
        if "/" in p1 or (_is_likely_corner_line(p1) and not _is_likely_corner_line(p0)):
            return _parse_line_token(p1), _to_decimal_odds(p0), _to_decimal_odds(p2)
        if "/" in p0 or _is_likely_corner_line(p0):
            return _parse_line_token(p0), _to_decimal_odds(p1), _to_decimal_odds(p2)
        return _parse_line_token(p1), _to_decimal_odds(p0), _to_decimal_odds(p2)

    if len(parts) == 1:
        return _parse_line_token(parts[0]), None, None

    m = re.match(r"(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)", s)
    if m:
        return _parse_line_token(m.group(1)), None, None
    return None, None, None


def _parse_line_token(tok):
    m = re.match(r"(\d+(?:\.\d+)?)(?:/(\d+(?:\.\d+)?))?", str(tok or "").strip())
    if not m:
        return None
    v1 = float(m.group(1))
    return (v1 + float(m.group(2))) / 2.0 if m.group(2) else v1


def _is_likely_corner_line(tok):
    if "/" in str(tok or ""):
        return True
    try:
        v = float(str(tok or "").strip())
        # Odds HK thường < 1.35; Odds Dec thường < 2.4 và không kết thúc .5 nếu là kèo góc phổ biến >= 2.5
        return v >= 2.5 or (v >= 2.0 and round(v * 2) == v * 2)
    except ValueError:
        return False


def _infer_favorite_from_odds(keo_ca_pre="", keo_ca_live="", keo_1x2_live=""):
    """Suy ra đội cửa trên ('home'/'away'/'even') và cờ chấp sâu (>= 0.75)."""
    for txt in (keo_ca_pre, keo_ca_live):
        s = str(txt or "").strip()
        if not s:
            continue
        # Bắt mốc handicap đầu tiên (đại diện cho Home trên bảng AiScore)
        m = re.search(r"([+-]?\d+(?:\.\d+)?)(?:/(\d+(?:\.\d+)?))?", s)
        if m:
            v1 = float(m.group(1))
            if m.group(2):
                v2 = float(m.group(2))
                sign = -1.0 if v1 < 0 else 1.0
                hcap = sign * (abs(v1) + abs(v2)) / 2.0
            else:
                hcap = v1
            if abs(hcap) >= 0.25:
                fav = "home" if hcap < 0 else "away"
                return fav, abs(hcap) >= 0.75
            return "even", False

    m1x2 = re.findall(r"\d+(?:\.\d+)?", str(keo_1x2_live or ""))
    if len(m1x2) >= 3:
        try:
            oh, oa = float(m1x2[0]), float(m1x2[2])
            if oh <= 1.85 and oa >= oh + 0.8:
                return "home", oh <= 1.55
            if oa <= 1.85 and oh >= oa + 0.8:
                return "away", oa <= 1.55
        except ValueError:
            pass
    return "even", False


def _poisson_pmf_list(lam, max_k=50):
    if lam <= 0:
        return [1.0] + [0.0] * max_k
    probs = []
    p = math.exp(-lam)
    probs.append(p)
    for k in range(1, max_k + 1):
        p = p * lam / k
        probs.append(p)
    return probs


def _poisson_side_probs(probs, d_single):
    """Tính (p_over, p_under, p_push) cho 1 mốc d_single = Line - C_current."""
    if d_single < 0:
        return 1.0, 0.0, 0.0
    is_int = abs(d_single - round(d_single)) < 1e-6
    p_over = 0.0
    p_under = 0.0
    p_push = 0.0
    for k, pk in enumerate(probs):
        if is_int and k == int(round(d_single)):
            p_push += pk
        elif k > d_single:
            p_over += pk
        else:
            p_under += pk
    return p_over, p_under, p_push


def _poisson_probabilities(lam, d_line):
    """Tính P(Over), P(Under), P(Push) và WinRate ex-Push (%) theo phân phối Poisson."""
    if d_line is None:
        return None, None, None, None, None
    probs = _poisson_pmf_list(max(0.01, float(lam)))
    frac = round((d_line * 4) % 4)
    if frac in (1, 3):
        # Kèo 1/4 hoặc 3/4: chia đều 2 nửa kèo kề cạnh
        o1, u1, push1 = _poisson_side_probs(probs, d_line - 0.25)
        o2, u2, push2 = _poisson_side_probs(probs, d_line + 0.25)
        p_over = 0.5 * (o1 + o2)
        p_under = 0.5 * (u1 + u2)
        p_push = 0.5 * (push1 + push2)
    else:
        p_over, p_under, p_push = _poisson_side_probs(probs, d_line)

    denom = p_over + p_under
    wr_over = round((p_over / denom) * 100.0, 1) if denom > 1e-9 else 50.0
    wr_under = round((p_under / denom) * 100.0, 1) if denom > 1e-9 else 50.0
    return (
        round(p_over * 100.0, 1),
        round(p_under * 100.0, 1),
        round(p_push * 100.0, 1),
        wr_over,
        wr_under,
    )


def _clamp(val, lo, hi):
    return max(lo, min(hi, val))


def _safe_float(val, default=None):
    if val is None or str(val).strip() == "":
        return default
    try:
        return float(str(val).strip())
    except ValueError:
        return default


def _safe_int(val, default=None):
    f = _safe_float(val, None)
    return int(round(f)) if f is not None else default


def phan_tich_goc_v2(params):
    """Động cơ định lượng Tài/Xỉu Góc In-play v2.0 (H1 25'-30' & H2 75'-80' + Poisson)."""
    match_name = str(params.get("tran_dau") or "Trận đấu Live").strip()
    status_text = str(params.get("status_text") or "").strip()
    minute = _safe_int(params.get("minute"))
    if minute is None and status_text:
        minute = _parse_minute_num(status_text)

    c_curr = _safe_int(params.get("total_corners"))
    c_h1 = _safe_int(params.get("goc_h1"))
    h_sc = _safe_int(params.get("home_score"), 0)
    a_sc = _safe_int(params.get("away_score"), 0)
    score_str = f"{h_sc}-{a_sc}"

    tot_shots = _safe_int(params.get("total_shots"))
    sot = _safe_int(params.get("shots_on_target"))
    blocked = _safe_int(params.get("blocked_shots"))
    da_sum = _safe_int(params.get("da_sum"))
    da_per_min = _safe_float(params.get("da_per_min"))
    if da_per_min is None and da_sum is not None and minute and minute > 0:
        da_per_min = round(da_sum / minute, 2)
    shots_per_min = _safe_float(params.get("shots_per_min"))
    if shots_per_min is None and tot_shots is not None and minute and minute > 0:
        shots_per_min = round(tot_shots / minute, 2)

    red_h = _safe_int(params.get("red_home"), 0)
    red_a = _safe_int(params.get("red_away"), 0)
    line_live = _safe_float(params.get("line_live"))
    line_open = _safe_float(params.get("line_open"))
    odds_over = _to_decimal_odds(params.get("odds_over")) if params.get("odds_over") not in (None, "") else None
    odds_under = _to_decimal_odds(params.get("odds_under")) if params.get("odds_under") not in (None, "") else None
    favorite = str(params.get("favorite") or "even").lower()
    if favorite not in ("home", "away", "even"):
        favorite = "even"
    deep_hcap = bool(params.get("deep_handicap", False))
    k_moti = _safe_float(params.get("k_moti"), 1.00) or 1.00
    extra_stoppage = bool(params.get("extra_stoppage", (h_sc + a_sc) >= 4))
    h2_manual_inte = str(params.get("h2_manual_inte") or "auto").strip()
    b2_override = str(params.get("b2_state_override") or "auto").strip()

    is_ht = bool(re.search(r"^(HT|Half\s*Time)$", status_text, re.I))
    if minute is None or c_curr is None:
        return {
            "ok": False,
            "window_label": "Thiếu phút hoặc số góc",
            "is_golden_window": False,
            "half_mode": "UNKNOWN",
            "recommendation": "NO-BET (Thiếu dữ kiện)",
            "confidence_score": "",
            "win_rate_pct": "",
            "d_line": "",
            "lambda_rem": "",
            "exp_corners": "",
            "delta_edge": "",
            "hard_filters": [{"name": "Dữ kiện đầu vào", "status": "VETO", "detail": "Chưa đủ Phút thi đấu hoặc Tổng góc hiện tại."}],
            "short_summary": "Chưa đủ dữ kiện phút/góc",
            "report_text": "Chưa đủ dữ kiện Phút thi đấu hoặc Tổng góc hiện tại để chạy mô hình phan-tich-goc v2.0.",
        }

    if is_ht:
        return {
            "ok": True,
            "window_label": "Nghỉ giữa hiệp (HT) — Chờ sang H2",
            "is_golden_window": False,
            "half_mode": "HT",
            "minute": 45,
            "total_corners": c_curr,
            "goc_h1": c_curr if c_h1 is None else c_h1,
            "goc_h2": 0,
            "score": score_str,
            "line_live": line_live,
            "d_line": round(line_live - c_curr, 2) if line_live is not None else "",
            "lambda_rem": "",
            "exp_corners": "",
            "delta_edge": "",
            "win_rate_pct": "",
            "confidence_score": 5.0,
            "recommendation": "NO-BET (Đang nghỉ giữa hiệp HT)",
            "hard_filters": [{"name": "Thời điểm trận", "status": "WARN", "detail": f"Trận đang nghỉ HT (Góc H1 = {c_curr}). Cửa sổ vàng H2 mở tại phút 75'-80'."}],
            "short_summary": f"HT (Góc H1={c_curr}) - Chờ cửa sổ H2 (75'-80')",
            "report_text": f"Trận {match_name} đang nghỉ giữa hiệp (HT), tổng góc H1 = {c_curr}. Hãy đợi sang Hiệp 2 (cửa sổ vàng 75'-80') để đánh giá nhịp độ H2 chính xác.",
        }

    d_line = round(line_live - c_curr, 2) if line_live is not None else None
    hard_filters = []
    half_mode = "H1" if minute <= 45 else "H2"

    if half_mode == "H1":
        is_golden = 25 <= minute <= 30
        window_label = "🟢 Cửa sổ vàng H1 (25'-30')" if is_golden else f"H1 ({minute}') — Ngoài cửa sổ 25'-30'"
        if not is_golden:
            hard_filters.append({"name": "Cửa sổ thời gian H1", "status": "WARN", "detail": f"Đang ở phút {minute}' (Cửa sổ chuẩn là 25'-30'). Chỉ dùng để tham khảo."})

        r_raw = c_curr / max(1, minute)
        r_base = round(0.55 * r_raw + 0.45 * 0.105, 4)

        # Alpha_shot
        if tot_shots is not None:
            if tot_shots >= 7 and (blocked is not None and blocked >= 2):
                a_shot = 1.16 if tot_shots >= 10 else 1.13
            elif tot_shots >= 7:
                a_shot = 1.08
            elif tot_shots >= 4:
                a_shot = 1.00
            elif (blocked or 0) == 0:
                a_shot = 0.85
            else:
                a_shot = 0.88
        else:
            a_shot = 1.00

        # Alpha_tempo
        if da_per_min is not None:
            if da_per_min >= 1.0:
                a_tempo = 1.14 if da_per_min >= 1.25 else 1.10
            elif da_per_min > 0.5:
                a_tempo = 1.00
            else:
                a_tempo = 0.85
        else:
            a_tempo = 1.00

        # Alpha_score_H1
        fav_diff = (h_sc - a_sc) if favorite == "home" else ((a_sc - h_sc) if favorite == "away" else 0)
        if favorite in ("home", "away") and fav_diff >= 2:
            a_score = 0.82
        elif (favorite in ("home", "away") and fav_diff < 0) or (h_sc == 0 and a_sc == 0 and (da_per_min or 0) >= 0.95):
            a_score = 1.05
        else:
            a_score = 1.00

        mult = round(_clamp(a_shot * a_tempo * a_score, 0.72, 1.25), 3)
        delta_t = max(1, 47 - minute)
        lam_rem = round(r_base * mult * delta_t, 2)
        exp_corners = round(c_curr + lam_rem, 2)
        factor_breakdown = {
            "loai": "H1",
            "R_raw_H1": round(r_raw, 4),
            "R_adj_H1": r_base,
            "alpha_shot": a_shot,
            "alpha_tempo": a_tempo,
            "alpha_score_H1": a_score,
            "alpha_H1": mult,
            "delta_T": delta_t,
        }

        delta_edge = round(lam_rem - d_line, 2) if d_line is not None else None
        p_over, p_under, p_push, wr_over, wr_under = _poisson_probabilities(lam_rem, d_line)

        early_burst_veto = False
        if minute <= 35 and c_curr >= 5 and line_live is not None and (line_live >= 7.0 or (d_line is not None and d_line >= 2.5)):
            early_burst_veto = True
            hard_filters.append({"name": "Anti-Early-Burst Veto", "status": "VETO", "detail": f"Đã nổ {c_curr} góc sớm & kèo {line_live:g} (>=7.0 hoặc D_line>=2.5) → CẤM TÀI H1."})
        else:
            hard_filters.append({"name": "Anti-Early-Burst Veto", "status": "PASS", "detail": "Không dính bẫy bùng nổ góc sớm H1."})

        allow_under_h1 = False
        if d_line is not None:
            if d_line >= 2.0 or (minute >= 28 and c_curr == 0 and (tot_shots is not None and tot_shots <= 2) and abs(d_line - 1.5) < 1e-6):
                allow_under_h1 = True
                hard_filters.append({"name": "Đệm tối thiểu Xỉu H1", "status": "PASS", "detail": f"D_line = {d_line:g} đạt điều kiện đệm Xỉu H1."})
            else:
                hard_filters.append({"name": "Đệm tối thiểu Xỉu H1", "status": "VETO", "detail": f"D_line = {d_line:g} < 2.0 → Cấm Xỉu H1."})

        if d_line is not None and d_line >= 4.0:
            hard_filters.append({"name": "Kiểm tra mốc H1 vs FT", "status": "WARN", "detail": f"Mốc {line_live:g} khá lớn cho H1 (D_line={d_line:g}). Nếu AiScore đang hiện kèo Cả Trận, hãy nhập tay Mốc Góc H1."})

        rec = "NO-BET"
        best_wr = max(wr_over or 0.0, wr_under or 0.0)
        veto_reasons = []
        if d_line is None or delta_edge is None:
            veto_reasons.append("Chưa có Mốc Kèo Góc H1 Live")
        else:
            can_over = (
                not early_burst_veto
                and line_live <= 6.5
                and d_line <= 2.0
                and delta_edge >= 0.60
                and (odds_over is None or odds_over >= 1.78)
            )
            can_under = (
                allow_under_h1
                and delta_edge <= -0.60
                and (odds_under is None or odds_under >= 1.75)
            )
            if can_over:
                rec = f"TÀI GÓC H1 {line_live:g}"
                best_wr = wr_over
                if odds_over is None:
                    hard_filters.append({"name": "Odds Tài H1 (>=1.78)", "status": "WARN", "detail": "Chưa có Odds H1 trực tiếp — chỉ vào nếu Odds >= 1.78."})
            elif can_under:
                rec = f"XỈU GÓC H1 {line_live:g}"
                best_wr = wr_under
                if odds_under is None:
                    hard_filters.append({"name": "Odds Xỉu H1 (>=1.75)", "status": "WARN", "detail": "Chưa có Odds H1 trực tiếp — chỉ vào nếu Odds >= 1.75."})
            else:
                if delta_edge > 0:
                    if early_burst_veto:
                        veto_reasons.append("Dính Anti-Early-Burst Veto")
                    if line_live > 6.5:
                        veto_reasons.append(f"Mốc H1 {line_live:g} > 6.5")
                    if d_line > 2.0:
                        veto_reasons.append(f"D_line {d_line:g} > 2.0")
                    if delta_edge < 0.60:
                        veto_reasons.append(f"Biên +Edge {delta_edge} < +0.60")
                    if odds_over is not None and odds_over < 1.78:
                        veto_reasons.append(f"Odds Tài {odds_over} < 1.78")
                else:
                    if not allow_under_h1:
                        veto_reasons.append(f"Đệm Xỉu H1 D_line {d_line:g} < 2.0")
                    if delta_edge > -0.60:
                        veto_reasons.append(f"Biên -Edge {delta_edge} > -0.60")
                    if odds_under is not None and odds_under < 1.75:
                        veto_reasons.append(f"Odds Xỉu {odds_under} < 1.75")

        if rec == "NO-BET" and veto_reasons:
            rec = f"NO-BET ({'; '.join(veto_reasons[:2])})"

    else:
        # === MÔ HÌNH HIỆP 2 (H2) ===
        is_golden = 75 <= minute <= 80
        window_label = "🟢 Cửa sổ vàng H2 (75'-80')" if is_golden else f"H2 ({minute}') — Ngoài cửa sổ 75'-80'"
        if not is_golden:
            hard_filters.append({"name": "Cửa sổ thời gian H2", "status": "WARN", "detail": f"Đang ở phút {minute}' (Cửa sổ chuẩn là 75'-80'). Chỉ dùng để tham khảo."})

        c_h2 = max(0, c_curr - c_h1) if c_h1 is not None else None
        if c_h1 is not None and minute > 45:
            r_h2_only = c_h2 / max(1, minute - 45)
            r_base = round(max(0.068, 0.55 * r_h2_only + 0.25 * (c_curr / minute) + 0.20 * 0.105), 4)
        else:
            r_h2_only = None
            r_base = round(max(0.068, 0.50 * (c_curr / max(1, minute)) + 0.50 * 0.105), 4)

        # Yếu tố 1: Ma trận tỷ số 4 cấp độ (K_score)
        abs_diff = abs(h_sc - a_sc)
        tot_goals = h_sc + a_sc
        leader = "home" if h_sc > a_sc else ("away" if a_sc > h_sc else "draw")
        forbid_over = False
        forbid_under = False

        if abs_diff >= 3:
            k_score = 0.60
            forbid_over = True
            score_state_desc = f"Cấp A (Cách biệt {abs_diff} bàn — Đã an bài)"
            hard_filters.append({"name": "Ma trận Tỷ số (Cấp A)", "status": "VETO", "detail": f"Cách biệt >= 3 bàn ({score_str}) → CẤM ĐÁNH TÀI GÓC."})
        elif abs_diff == 2:
            auto_unsettled = (
                (leader != "home")
                or (favorite in ("home", "away") and leader != favorite)
                or (tot_goals >= 4)
            )
            if b2_override == "unsettled":
                is_unsettled = True
            elif b2_override == "settled":
                is_unsettled = False
            else:
                is_unsettled = auto_unsettled

            if is_unsettled:
                k_score = 1.20
                forbid_under = True
                score_state_desc = f"Cấp B1 (Cách biệt 2 bàn {score_str} — Chưa an bài)"
                hard_filters.append({"name": "Ma trận Tỷ số (Cấp B1)", "status": "VETO", "detail": f"Chủ nhà/cửa trên bị dẫn 2 bàn hoặc >=4 bàn ({score_str}) → CẤM ĐÁNH XỈU GÓC."})
            else:
                k_score = 0.72
                score_state_desc = f"Cấp B2 (Cách biệt 2 bàn {score_str} — Đã kiểm soát)"
                hard_filters.append({"name": "Ma trận Tỷ số (Cấp B2)", "status": "PASS", "detail": "Cửa trên dẫn 2 bàn kiểm soát bóng tốt → ưu tiên thế trận Xỉu."})
        elif abs_diff == 1:
            trailing_key_team = (leader != "home") or (favorite in ("home", "away") and leader != favorite)
            k_score = 1.35 if trailing_key_team else 1.22
            score_state_desc = f"Cấp C (Cách biệt 1 bàn {score_str} — Dồn ép cuối trận)"
            hard_filters.append({"name": "Ma trận Tỷ số (Cấp C)", "status": "PASS", "detail": f"Cách biệt 1 bàn ({score_str}) tạo áp lực góc cuối trận (K_score={k_score})."})
        else:
            if deep_hcap or (da_per_min is not None and da_per_min >= 0.95):
                k_score = 1.20
                score_state_desc = f"Cấp D1 (Hòa {score_str} — Cửa trên chấp sâu/ép sân)"
                hard_filters.append({"name": "Ma trận Tỷ số (Cấp D)", "status": "PASS", "detail": f"Hòa {score_str} kèm áp lực tấn công/cửa trên buộc thắng (K_score=1.20)."})
            elif da_per_min is not None and da_per_min < 0.70:
                k_score = 0.85
                forbid_over = True
                score_state_desc = f"Cấp D2 (Hòa {score_str} — Nhịp chậm hài lòng 1 điểm)"
                hard_filters.append({"name": "Ma trận Tỷ số (Cấp D)", "status": "VETO", "detail": f"Hòa nhịp chậm (DA/p={da_per_min} < 0.70) → CẤM ĐÁNH TÀI GÓC."})
            else:
                k_score = 1.00
                score_state_desc = f"Cấp D (Hòa {score_str} — Trung tính)"

        # Yếu tố 3: Cường độ ép sân H2 (K_inte)
        if h2_manual_inte in ("1.15", "1.0", "1.00", "0.78"):
            k_inte = float(h2_manual_inte)
        elif (c_h2 is not None and minute >= 65 and c_h2 <= 1) or (da_per_min is not None and da_per_min <= 0.65):
            k_inte = 0.78
        elif (da_per_min is not None and da_per_min >= 1.05) or (shots_per_min is not None and shots_per_min >= 0.24) or (blocked is not None and blocked >= 4):
            k_inte = 1.15
        else:
            k_inte = 1.00

        # Yếu tố 4: Thẻ đỏ (K_red)
        if (red_h + red_a) > 0:
            if (leader == "home" and red_h > red_a) or (leader == "away" and red_a > red_h):
                k_red = 1.25
                hard_filters.append({"name": "Thẻ đỏ", "status": "PASS", "detail": "Đội đang dẫn bàn bị thẻ đỏ → co cụm chịu trận (K_red=1.25)."})
            elif (leader == "home" and red_a > red_h) or (leader == "away" and red_h > red_a):
                k_red = 0.72
                forbid_over = True
                hard_filters.append({"name": "Thẻ đỏ", "status": "VETO", "detail": "Đội đang bị dẫn bị thẻ đỏ → vỡ trận mất sức tấn công (Cấm Tài)."})
            else:
                k_red = 1.00
        else:
            k_red = 1.00

        mult = round(_clamp(k_score * k_moti * k_inte * k_red, 0.58, 1.40), 3)
        delta_t = max(1, (96 if extra_stoppage else 95) - minute)
        lam_rem = round(r_base * mult * delta_t, 2)
        exp_corners = round(c_curr + lam_rem, 2)
        factor_breakdown = {
            "loai": "H2",
            "R_H2_only": round(r_h2_only, 4) if r_h2_only is not None else "Không có C_H1",
            "R_base_H2": r_base,
            "K_score": k_score,
            "score_state_desc": score_state_desc,
            "K_moti": k_moti,
            "K_inte": k_inte,
            "K_red": k_red,
            "beta_H2": mult,
            "delta_T": delta_t,
        }

        delta_edge = round(lam_rem - d_line, 2) if d_line is not None else None
        p_over, p_under, p_push, wr_over, wr_under = _poisson_probabilities(lam_rem, d_line)

        cheap_trap = False
        if d_line is not None:
            if d_line >= 2.5:
                forbid_over = True
                hard_filters.append({"name": "Trần D_line Tài H2 (<=2.0)", "status": "VETO", "detail": f"D_line = {d_line:g} >= 2.5 → CẤM ĐÁNH TÀI."})
            else:
                hard_filters.append({"name": "Trần D_line Tài H2 (<=2.0)", "status": "PASS", "detail": f"D_line = {d_line:g} <= 2.0 hợp lệ cho Tài."})

            if d_line <= 1.5:
                forbid_under = True
                hard_filters.append({"name": "Sàn đệm Xỉu H2 (>=2.0)", "status": "VETO", "detail": f"D_line = {d_line:g} <= 1.5 quá mỏng → CẤM ĐÁNH XỈU."})
            else:
                hard_filters.append({"name": "Sàn đệm Xỉu H2 (>=2.0)", "status": "PASS", "detail": f"D_line = {d_line:g} >= 2.0 đạt đệm an toàn Xỉu."})

            if 74 <= minute <= 78 and abs(d_line - 1.0) < 1e-6 and odds_over is not None and odds_over >= 1.95:
                cheap_trap = True
                forbid_over = True
                hard_filters.append({"name": "Bẫy kèo rẻ giả tạo", "status": "VETO", "detail": f"D_line = 1.0 nhưng Odds Tài {odds_over} >= 1.95 → dấu hiệu H2 chết góc (Cấm Tài)."})

        rec = "NO-BET"
        best_wr = max(wr_over or 0.0, wr_under or 0.0)
        veto_reasons = []
        if d_line is None or delta_edge is None:
            veto_reasons.append("Chưa có Mốc Kèo Góc Live")
        else:
            can_over = (
                not forbid_over
                and not cheap_trap
                and 1.0 <= d_line <= 2.0
                and delta_edge >= 0.65
                and (wr_over or 0.0) >= 62.0
                and (odds_over is None or odds_over >= 1.75)
            )
            can_under = (
                not forbid_under
                and d_line >= 2.0
                and delta_edge <= -0.65
                and (wr_under or 0.0) >= 62.0
                and (odds_under is None or odds_under >= 1.75)
            )
            if can_over:
                rec = f"TÀI GÓC {line_live:g}"
                best_wr = wr_over
                if odds_over is None:
                    hard_filters.append({"name": "Odds Tài (>=1.75)", "status": "WARN", "detail": "Chưa đọc được Odds Tài — kiểm tra >= 1.75 trước khi vào lệnh."})
            elif can_under:
                rec = f"XỈU GÓC {line_live:g}"
                best_wr = wr_under
                if odds_under is None:
                    hard_filters.append({"name": "Odds Xỉu (>=1.75)", "status": "WARN", "detail": "Chưa đọc được Odds Xỉu — kiểm tra >= 1.75 trước khi vào lệnh."})
            else:
                if delta_edge >= 0:
                    if forbid_over or cheap_trap:
                        veto_reasons.append("Bị Bộ lọc Sắt Cấm Tài")
                    if delta_edge < 0.65:
                        veto_reasons.append(f"+Edge {delta_edge} < +0.65")
                    if (wr_over or 0.0) < 62.0:
                        veto_reasons.append(f"Poisson Tài {wr_over}% < 62%")
                    if odds_over is not None and odds_over < 1.75:
                        veto_reasons.append(f"Odds Tài {odds_over} < 1.75")
                else:
                    if forbid_under:
                        veto_reasons.append("Bị Bộ lọc Sắt Cấm Xỉu")
                    if delta_edge > -0.65:
                        veto_reasons.append(f"-Edge {delta_edge} > -0.65")
                    if (wr_under or 0.0) < 62.0:
                        veto_reasons.append(f"Poisson Xỉu {wr_under}% < 62%")
                    if odds_under is not None and odds_under < 1.75:
                        veto_reasons.append(f"Odds Xỉu {odds_under} < 1.75")

        if rec == "NO-BET" and veto_reasons:
            rec = f"NO-BET ({'; '.join(veto_reasons[:2])})"

    # Chấm điểm tin cậy thực tế (Mục 4.4.5)
    abs_e = abs(delta_edge) if delta_edge is not None else 0.0
    if rec.startswith("NO-BET") or best_wr < 62.0:
        confidence = round(_clamp(best_wr / 10.0, 3.0, 6.9), 1) if d_line is not None else 5.0
    elif best_wr >= 72.0 and abs_e >= 1.10:
        confidence = round(_clamp(9.0 + (best_wr - 72.0) * 0.025, 9.0, 9.5), 1)
    elif best_wr >= 65.0 and abs_e >= 0.75:
        confidence = round(_clamp(8.0 + (best_wr - 65.0) * 0.12, 8.0, 8.9), 1)
    else:
        confidence = round(_clamp(7.0 + max(0.0, best_wr - 62.0) * 0.25, 7.0, 7.9), 1)

    filter_status = "Đạt hết bộ lọc" if all(f["status"] != "VETO" for f in hard_filters) else " | ".join(
        f["name"] for f in hard_filters if f["status"] == "VETO"
    )
    if rec.startswith("TÀI GÓC") or rec.startswith("XỈU GÓC"):
        short_summary = f"{rec} | WR={best_wr}% | Edge={delta_edge:+} | {confidence}/10"
    elif d_line is not None:
        short_summary = f"{rec} | Dự phóng {exp_corners} vs {line_live:g} (WR={best_wr}%)"
    else:
        short_summary = f"Dự phóng {exp_corners} góc (Thiếu kèo Live)"

    filter_lines = "\n".join(f"  - [{f['status']}] {f['name']}: {f['detail']}" for f in hard_filters)
    if half_mode == "H1":
        quant_lines = (
            f"- Tần suất góc hồi quy (R_adj,H1): {r_base} góc/phút (R_raw={factor_breakdown['R_raw_H1']})\n"
            f"- Hệ số quán tính H1 (alpha_H1): {mult} = alpha_shot({factor_breakdown['alpha_shot']}) x alpha_tempo({factor_breakdown['alpha_tempo']}) x alpha_score({factor_breakdown['alpha_score_H1']})\n"
            f"- Thời gian còn lại (Delta T = 47 - {minute}): {delta_t} phút"
        )
    else:
        quant_lines = (
            f"- Tần suất góc H2 (R_base,H2): {r_base} góc/phút (Nhịp riêng H2: {factor_breakdown['R_H2_only']})\n"
            f"- Hệ số cuối trận (beta_H2): {mult} = K_score({factor_breakdown['K_score']}) x K_moti({factor_breakdown['K_moti']}) x K_inte({factor_breakdown['K_inte']}) x K_red({factor_breakdown['K_red']}) [{factor_breakdown['score_state_desc']}]\n"
            f"- Thời gian còn lại (Delta T): {delta_t} phút"
        )

    poisson_line = (
        f"- Dự phóng nổ thêm (lambda_rem): {lam_rem} góc → Tổng dự phóng: {exp_corners} góc\n"
        f"- Mốc Live: {line_live:g} | D_line: {d_line:g} | Edge: {delta_edge:+}\n"
        f"- Poisson ex-Push: P(Tài)={p_over}% | P(Xỉu)={p_under}% | P(Hòa)={p_push}% → WinRate chọn={best_wr}%"
        if d_line is not None
        else f"- Dự phóng nổ thêm (lambda_rem): {lam_rem} góc → Tổng dự phóng: {exp_corners} góc (Chưa nhập Mốc Kèo Live)"
    )

    timing_plan = (
        f"Vào {rec} khi Odds >= {1.78 if half_mode == 'H1' else 1.75} (ưu tiên trong cửa sổ vàng)."
        if not rec.startswith("NO-BET")
        else "Đứng ngoài quan sát; chỉ vào khi thỏa biên Edge, khoảng cách kèo D_line và WinRate Poisson >= 62%."
    )

    report_text = (
        f"1. TÓM TẮT DỮ LIỆU LIVE & BỘ LỌC SẮT ({window_label})\n"
        f"- Trận: {match_name} | Phút: {minute}' | Tỷ số: {score_str} | Góc hiện tại: {c_curr}"
        + (f" (H1={c_h1}, H2={c_curr - c_h1})" if c_h1 is not None and half_mode == "H2" else "")
        + f"\n- Sút: Tổng={tot_shots if tot_shots is not None else '-'}, Trúng={sot if sot is not None else '-'}, Bị chặn={blocked if blocked is not None else '-'} | DA/p={da_per_min if da_per_min is not None else '-'}\n"
        f"- Kiểm tra Bộ lọc Sắt:\n{filter_lines}\n\n"
        f"2. BÓC TÁCH ĐỊNH LƯỢNG & MÔ HÌNH POISSON\n"
        f"{quant_lines}\n"
        f"{poisson_line}\n\n"
        f"3. KẾT LUẬN & KHUYẾN NGHỊ\n"
        f"- Lựa chọn: {rec}\n"
        f"- Xác suất thắng Poisson (ex-Push): {best_wr if d_line is not None else '-'}%\n"
        f"- Điểm tin cậy: {confidence} / 10\n"
        f"- Kế hoạch vào lệnh: {timing_plan}"
    )

    return {
        "ok": True,
        "window_label": window_label,
        "is_golden_window": is_golden,
        "half_mode": half_mode,
        "minute": minute,
        "total_corners": c_curr,
        "goc_h1": c_h1 if c_h1 is not None else "",
        "goc_h2": (max(0, c_curr - c_h1) if (c_h1 is not None and half_mode == "H2") else ""),
        "score": score_str,
        "line_live": line_live,
        "d_line": d_line if d_line is not None else "",
        "odds_over": odds_over,
        "odds_under": odds_under,
        "r_base": r_base,
        "multiplier": mult,
        "factor_breakdown": factor_breakdown,
        "delta_t": delta_t,
        "lambda_rem": lam_rem,
        "exp_corners": exp_corners,
        "delta_edge": delta_edge if delta_edge is not None else "",
        "prob_over_pct": p_over,
        "prob_under_pct": p_under,
        "prob_push_pct": p_push,
        "win_rate_pct": best_wr if d_line is not None else "",
        "hard_filters": hard_filters,
        "filter_status": filter_status,
        "recommendation": rec,
        "confidence_score": confidence,
        "short_summary": short_summary,
        "report_text": report_text,
    }


def _row_to_v2_params(row):
    """Chuyển 1 dòng bảng hợp nhất sang dict tham số cho phan_tich_goc_v2."""
    status_text = str(row.get("Phut_Live") or "").strip()
    minute = _parse_minute_num(status_text)
    _, tong_goc = _parse_pair_sum(row.get("Phat_Goc_H_A"))
    if tong_goc is None:
        tong_goc = _safe_int(row.get("Tong_Goc"))

    sc_m = re.match(r"(\d+)\s*-\s*(\d+)", str(row.get("Ty_So_FT") or ""))
    h_sc, a_sc = (int(sc_m.group(1)), int(sc_m.group(2))) if sc_m else (0, 0)

    _, sot_sum = _parse_pair_sum(row.get("Sut_Trung_Dich_H_A"))
    _, blk_sum = _parse_pair_sum(row.get("Sut_Bi_Chan_H_A"))
    _, da_sum = _parse_pair_sum(row.get("Tan_Cong_Nguy_Hiem_H_A"))
    red_m = re.match(r"(\d+)\s*-\s*(\d+)", str(row.get("The_Do_H_A") or ""))
    red_h, red_a = (int(red_m.group(1)), int(red_m.group(2))) if red_m else (0, 0)

    line_live, odds_o, odds_u = _parse_corner_market_values(row.get("Keo_Goc_Live"))
    line_open, _, _ = _parse_corner_market_values(row.get("Keo_Goc_Mo"))
    fav, deep = _infer_favorite_from_odds(
        row.get("Keo_Chau_A_Truoc_Tran"),
        row.get("Keo_Chau_A_Live"),
        row.get("Keo_1X2_Live"),
    )

    return {
        "tran_dau": row.get("Tran_Dau") or "",
        "status_text": status_text,
        "minute": minute,
        "total_corners": tong_goc,
        "goc_h1": _safe_int(row.get("Goc_H1")),
        "home_score": h_sc,
        "away_score": a_sc,
        "total_shots": _safe_int(row.get("Tong_Sut")),
        "shots_on_target": sot_sum,
        "blocked_shots": blk_sum,
        "da_sum": da_sum,
        "da_per_min": _safe_float(row.get("DA_Moi_Phut")),
        "shots_per_min": _safe_float(row.get("Sut_Moi_Phut")),
        "red_home": red_h,
        "red_away": red_a,
        "line_live": line_live,
        "line_open": line_open,
        "odds_over": odds_o,
        "odds_under": odds_u,
        "favorite": fav,
        "deep_handicap": deep,
    }


def analyze_row_with_v2(row):
    """Chạy mô hình phan_tich_goc_v2 lên dòng dữ liệu và điền đủ các cột v2.0."""
    res = phan_tich_goc_v2(_row_to_v2_params(row))
    out = dict(row)
    out["Cua_So_Goc_V2"] = res.get("window_label", "")
    out["Khoang_Cach_Dline"] = res.get("d_line", "")
    out["Du_Phong_Goc_Them"] = res.get("lambda_rem", "")
    out["Du_Phong_Goc_90"] = res.get("exp_corners", "")
    out["Xac_Suat_Poisson_%"] = res.get("win_rate_pct", "")
    out["Diem_Tin_Cay_V2"] = res.get("confidence_score", "")
    out["Khuyen_Nghi_Goc_V2"] = res.get("recommendation", "")
    out["Trang_Thai_Bo_Loc"] = res.get("filter_status", "")
    out["Goi_Y_Tai_Xiu_Goc"] = res.get("short_summary", "")
    return out


def _tinh_goi_y_tai_xiu_goc(minute, total_corners, da_per_min, shots_per_min, score_str, corner_line):
    sc_m = re.match(r"(\d+)\s*-\s*(\d+)", str(score_str or ""))
    h_sc, a_sc = (int(sc_m.group(1)), int(sc_m.group(2))) if sc_m else (0, 0)
    res = phan_tich_goc_v2({
        "minute": minute,
        "total_corners": total_corners,
        "da_per_min": da_per_min,
        "shots_per_min": shots_per_min,
        "home_score": h_sc,
        "away_score": a_sc,
        "line_live": corner_line,
    })
    return res.get("exp_corners") or None, res.get("short_summary", "")


def _make_empty_unified_row(scan_time):
    return {k: "" for k in UNIFIED_LIVE_COLUMNS} | {"Thoi_Gian_Quet_VN": scan_time}


def parse_live_list_item(item, scan_time=""):
    """Chuẩn hóa 1 trận đang Live từ danh sách trang chủ (bỏ qua nếu chưa đá/kết thúc)."""
    phut_live = _parse_st_text(item.get("st_text", ""))
    if _is_scheduled_status(phut_live) or phut_live == "FT":
        return None

    home = _clean_aiscore_team(item.get("home"))
    away = _clean_aiscore_team(item.get("away"))
    ty_so_ft = str(item.get("score") or "").strip()
    ty_so_ht, phat_goc = _parse_ft_text(item.get("ft_text", ""))
    goc_str, tong_goc = _parse_pair_sum(phat_goc)
    minute = _parse_minute_num(phut_live)

    markets = item.get("markets") or {}
    keo_1x2 = " | ".join(markets.get("1 X 2") or [])
    keo_ca = " | ".join(markets.get("Asian Handicap") or [])
    keo_tx = _format_ou_cells(markets.get("Total Goals") or [])
    keo_goc = _format_ou_cells(markets.get("Total Corners") or [])

    row = _make_empty_unified_row(scan_time)
    row.update({
        "Trang_Thai_Du_Lieu": "Chưa lấy diễn biến (Bấm Mở trận)",
        "Giai_Dau": str(item.get("league") or "").strip(),
        "Tran_Dau": f"{home} vs {away}".strip(),
        "Phut_Live": phut_live,
        "Ty_So_FT": ty_so_ft,
        "Ty_So_HT": ty_so_ht,
        "Phat_Goc_H_A": goc_str,
        "Tong_Goc": tong_goc if tong_goc is not None else "",
        "Keo_Goc_Live": keo_goc,
        "Keo_Chau_A_Live": keo_ca,
        "Keo_Tai_Xiu_Live": keo_tx,
        "Keo_1X2_Live": keo_1x2,
        "Link_Tran": str(item.get("href") or "").strip(),
    })
    return analyze_row_with_v2(row)


def _stat_lookup(stats_dict, *candidates):
    if not isinstance(stats_dict, dict):
        return None
    lower_map = {str(k).strip().lower(): v for k, v in stats_dict.items()}
    for c in candidates:
        v = lower_map.get(c.lower())
        if v is not None:
            return v
    return None


def parse_live_detail_item(item, scan_time=""):
    """Chuẩn hóa diễn biến chi tiết từ trang trận Live (/match-...) — bỏ qua trận chưa đá."""
    raw_status = str(item.get("status_text") or "").strip()
    status_text = _parse_st_text(raw_status) if ("\n" in raw_status or ":" in raw_status) else raw_status
    if _is_scheduled_status(status_text) or status_text == "FT":
        return None

    home = _clean_aiscore_team(item.get("home"))
    away = _clean_aiscore_team(item.get("away"))
    minute = _parse_minute_num(status_text)
    ty_so_ft = str(item.get("score") or "").strip()
    ht_raw = str(item.get("ht_text") or "").strip()
    ty_so_ht = ht_raw.replace("HT", "").strip() if ht_raw else ""

    ts = item.get("tracker_stats") or {}
    fsi = item.get("full_stats_info") or {}
    h1si = item.get("h1_stats_info") or {}

    goc_str, tong_goc = _parse_pair_sum(_stat_lookup(fsi, "Corner Kicks", "Corners") or item.get("corners_tracker"))
    _, goc_h1_sum = _parse_pair_sum(_stat_lookup(h1si, "Corner Kicks", "Corners"))
    if goc_h1_sum is None and minute == 45 and tong_goc is not None:
        goc_h1_sum = tong_goc

    goc_h2_val = ""
    if tong_goc is not None and goc_h1_sum is not None and minute and minute > 45:
        goc_h2_val = max(0, tong_goc - goc_h1_sum)

    att_str, _ = _parse_pair_sum(_stat_lookup(ts, "Attacks", "Attack") or _stat_lookup(fsi, "Attacks", "Attack"))
    da_str, da_sum = _parse_pair_sum(_stat_lookup(ts, "Dangerous Attacks", "Dangerous Attack") or _stat_lookup(fsi, "Dangerous Attacks", "Dangerous Attack"))
    sot_str, sot_sum = _parse_pair_sum(_stat_lookup(ts, "Shots on target", "Shots On Goal") or _stat_lookup(fsi, "Shots on target", "Shots On Goal"))
    soff_str, soff_sum = _parse_pair_sum(_stat_lookup(ts, "Shots off target") or _stat_lookup(fsi, "Shots off target"))
    blk_str, blk_sum = _parse_pair_sum(_stat_lookup(fsi, "Blocked Shots", "Blocked shots"))
    _, tot_shots_sum = _parse_pair_sum(_stat_lookup(fsi, "Total Shots", "Total shots"))

    if tot_shots_sum is None:
        parts = [v for v in (sot_sum, soff_sum, blk_sum) if v is not None]
        if parts:
            tot_shots_sum = sum(parts)

    poss_pair = _stat_lookup(fsi, "Possession", "Ball Possession") or item.get("possession_tracker") or []
    poss_str = ""
    if isinstance(poss_pair, (list, tuple)) and len(poss_pair) >= 2:
        p0 = str(poss_pair[0]).replace("%", "").strip()
        p1 = str(poss_pair[1]).replace("%", "").strip()
        if p0 and p1:
            poss_str = f"{p0}%-{p1}%"

    yc_str, _ = _parse_pair_sum(_stat_lookup(fsi, "Yellow Cards", "Yellow cards") or item.get("yellow_cards"))
    rc_str, _ = _parse_pair_sum(_stat_lookup(fsi, "Red Cards", "Red cards") or item.get("red_cards"))
    off_str, _ = _parse_pair_sum(_stat_lookup(fsi, "Offsides", "Offside"))

    da_per_min = round(da_sum / minute, 2) if (da_sum is not None and minute and minute > 0) else None
    shots_per_min = round(tot_shots_sum / minute, 2) if (tot_shots_sum is not None and minute and minute > 0) else None

    odds_corner = item.get("odds_corner") or []
    odds_asia = item.get("odds_asia") or []
    odds_bs = item.get("odds_bs") or []
    odds_eu = item.get("odds_eu") or []

    def _get_row(arr, idx):
        val = str(arr[idx]).strip() if len(arr) > idx else ""
        return "" if val in ("", "- | - | -", "- | -") else val

    keo_goc_mo = _get_row(odds_corner, 0)
    keo_goc_pre = _get_row(odds_corner, 1)
    keo_goc_live = _get_row(odds_corner, 2)
    keo_ca_pre = _get_row(odds_asia, 1) or _get_row(odds_asia, 0)
    keo_ca_live = _get_row(odds_asia, 2) or keo_ca_pre
    keo_tx_live = _get_row(odds_bs, 2) or _get_row(odds_bs, 1)
    keo_1x2_live = _get_row(odds_eu, 2) or _get_row(odds_eu, 1)

    events_txt = " | ".join(str(e) for e in (item.get("events") or [])[:6])

    row = _make_empty_unified_row(scan_time)
    row.update({
        "Trang_Thai_Du_Lieu": "Đã có diễn biến đầy đủ",
        "Giai_Dau": str(item.get("league") or "").strip(),
        "Tran_Dau": f"{home} vs {away}".strip(),
        "Phut_Live": status_text,
        "Ty_So_FT": ty_so_ft,
        "Ty_So_HT": ty_so_ht,
        "Phat_Goc_H_A": goc_str,
        "Tong_Goc": tong_goc if tong_goc is not None else "",
        "Goc_H1": goc_h1_sum if goc_h1_sum is not None else "",
        "Goc_H2": goc_h2_val,
        "Tan_Cong_H_A": att_str,
        "Tan_Cong_Nguy_Hiem_H_A": da_str,
        "DA_Moi_Phut": da_per_min if da_per_min is not None else "",
        "Sut_Trung_Dich_H_A": sot_str,
        "Sut_Truot_H_A": soff_str,
        "Sut_Bi_Chan_H_A": blk_str,
        "Tong_Sut": tot_shots_sum if tot_shots_sum is not None else "",
        "Sut_Moi_Phut": shots_per_min if shots_per_min is not None else "",
        "Kiem_Soat_Bong_%": poss_str,
        "The_Vang_H_A": yc_str,
        "The_Do_H_A": rc_str,
        "Viet_Vi_H_A": off_str,
        "Keo_Goc_Mo": keo_goc_mo,
        "Keo_Goc_Truoc_Tran": keo_goc_pre,
        "Keo_Goc_Live": keo_goc_live,
        "Keo_Chau_A_Truoc_Tran": keo_ca_pre,
        "Keo_Chau_A_Live": keo_ca_live,
        "Keo_Tai_Xiu_Live": keo_tx_live,
        "Keo_1X2_Live": keo_1x2_live,
        "Su_Kien_Chinh": events_txt[:250],
        "Link_Tran": str(item.get("href") or "").strip(),
    })
    return analyze_row_with_v2(row)


def _match_key(row):
    link = (row.get("Link_Tran") or "").strip()
    if link:
        link = link.split("#", 1)[0].split("?", 1)[0].rstrip("/")
        return re.sub(r"/(h2h|odds|lineups|stats)$", "", link)
    return (row.get("Tran_Dau") or "").strip().lower()


def merge_unified_live_rows(existing_rows, new_rows, kind):
    """Hợp nhất danh sách trận Live + diễn biến chi tiết vào cùng 1 bảng duy nhất."""
    existing_by_key = {_match_key(r): dict(r) for r in (existing_rows or []) if _match_key(r)}

    if kind == "live_list":
        merged = []
        for nr in new_rows:
            k = _match_key(nr)
            old = existing_by_key.get(k)
            if old and old.get("Trang_Thai_Du_Lieu") == "Đã có diễn biến đầy đủ":
                combined = dict(nr)
                for col in DETAIL_ONLY_COLS:
                    if str(old.get(col) or "").strip() != "":
                        combined[col] = old[col]
                combined["Trang_Thai_Du_Lieu"] = "Đã có diễn biến đầy đủ"
                merged.append(analyze_row_with_v2(combined))
            else:
                merged.append(nr)
        return merged

    out = [dict(r) for r in (existing_rows or [])]
    idx_by_key = {_match_key(r): i for i, r in enumerate(out) if _match_key(r)}
    for nr in new_rows:
        k = _match_key(nr)
        if k in idx_by_key:
            cur = out[idx_by_key[k]]
            for col in UNIFIED_LIVE_COLUMNS:
                val = nr.get(col)
                if str(val if val is not None else "").strip() != "":
                    cur[col] = val
            out[idx_by_key[k]] = analyze_row_with_v2(cur)
        else:
            out.append(nr)
    return out


def normalize_aiscore_payload(raw_content):
    """Phân loại & chuẩn hóa dữ liệu AiScore Live (chỉ nhận trận đang diễn ra)."""
    scan_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    if isinstance(raw_content, (dict, list)):
        data = raw_content
    else:
        content = (raw_content or "").strip()
        if not content:
            return "live_list", []
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            return "live_list", []

    items = data.get("items", data) if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        return "live_list", []

    first_type = items[0].get("source_type") if isinstance(items[0], dict) else ""
    if first_type == "aiscore_live_detail":
        rows = []
        for it in items:
            if isinstance(it, dict):
                r = parse_live_detail_item(it, scan_time=scan_time)
                if r:
                    rows.append(r)
        return "live_detail", rows

    rows = []
    seen = set()
    for it in items:
        if not isinstance(it, dict):
            continue
        row = parse_live_list_item(it, scan_time=scan_time)
        if not row:
            continue
        k = _match_key(row)
        if k and k not in seen:
            seen.add(k)
            rows.append(row)
    return "live_list", rows


def format_live_summary_text(rows):
    lines = []
    for r in rows:
        lines.append(
            f"[{r.get('Giai_Dau','')}] {r.get('Tran_Dau','')} | Phút: {r.get('Phut_Live','')} | FT: {r.get('Ty_So_FT','')} (HT {r.get('Ty_So_HT') or '-'}) | "
            f"Góc: {r.get('Phat_Goc_H_A','')} (Tổng {r.get('Tong_Goc','')}, H1={r.get('Goc_H1','')}, H2={r.get('Goc_H2','')}) | "
            f"Tấn công: {r.get('Tan_Cong_H_A','')} | Nguy hiểm: {r.get('Tan_Cong_Nguy_Hiem_H_A','')} (DA/p={r.get('DA_Moi_Phut','')}) | "
            f"Sút T/Tr/C: {r.get('Sut_Trung_Dich_H_A','')}/{r.get('Sut_Truot_H_A','')}/{r.get('Sut_Bi_Chan_H_A','')} (Tổng {r.get('Tong_Sut','')}) | "
            f"Bóng: {r.get('Kiem_Soat_Bong_%','')} | Thẻ V/Đ: {r.get('The_Vang_H_A','')}/{r.get('The_Do_H_A','')} | "
            f"Kèo Góc Live: {r.get('Keo_Goc_Live') or '-'} | Dự phóng: {r.get('Du_Phong_Goc_90','')} -> {r.get('Goi_Y_Tai_Xiu_Goc','')}"
        )
    return "\n".join(lines)


def push_to_google_sheet(
    webapp_url,
    sheet_name,
    mode,
    rows,
    section=AISCORE_SECTION_ID,
    section_title=AISCORE_SECTION_TITLE,
):
    payload = {"sheet_name": sheet_name, "mode": mode, "rows": rows}
    if mode == "replace_section" and section:
        payload["section"] = section
        payload["section_title"] = section_title
    res = requests.post(webapp_url, json=payload, timeout=60)
    res.raise_for_status()
    return res.text


def build_login_html(trading_url=""):
    back_btn = ""
    if trading_url:
        safe_tu = trading_url.replace('"', "&quot;")
        back_btn = f'<a class="back-link" href="{safe_tu}">← Quay lại Trading Desk</a>'
    return f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover" />
  <meta name="theme-color" content="#0f172a" />
  <title>Đăng nhập — AiScore Bóng Đá</title>
  <style>
    :root {{ --bg:#0f172a; --card:#1e293b; --border:#334155; --text:#e2e8f0; --muted:#94a3b8; --accent:#22c55e; --blue:#38bdf8; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center; padding:18px;
            font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); }}
    .box {{ width:100%; max-width:390px; background:var(--card); border:1px solid var(--border); border-radius:14px; padding:22px; }}
    h1 {{ margin:0 0 6px; font-size:19px; }}
    p {{ margin:0 0 16px; color:var(--muted); font-size:13.5px; line-height:1.45; }}
    input {{ width:100%; background:#0b1220; color:var(--text); border:1px solid var(--border); border-radius:9px;
             padding:12px 14px; font-size:16px; margin-bottom:12px; }}
    button {{ width:100%; background:var(--accent); color:#052e16; border:none; border-radius:9px; padding:12px 14px;
              font-weight:800; font-size:15px; cursor:pointer; }}
    .err {{ color:#fca5a5; font-size:13px; margin-top:10px; min-height:18px; }}
    .back-link {{ display:inline-block; margin-top:14px; color:var(--blue); font-size:13.5px; text-decoration:none; font-weight:600; }}
  </style>
</head>
<body>
  <div class="box">
    <h1>⚽ AiScore Bóng Đá &amp; Góc v2.0</h1>
    <p>Nhập mã PIN truy cập khu vực AiScore trên VPS (đăng nhập 1 lần giữ phiên 30 ngày trên điện thoại).</p>
    <form onsubmit="submitPin(event)">
      <input id="pinInput" type="password" inputmode="text" autocomplete="current-password" placeholder="Nhập mã PIN / Mật khẩu..." autofocus />
      <button type="submit">Mở khóa AiScore</button>
    </form>
    <div id="errBox" class="err"></div>
    {back_btn}
  </div>
  <script>
    async function submitPin(e) {{
      e.preventDefault();
      const pin = document.getElementById('pinInput').value.trim();
      const err = document.getElementById('errBox');
      err.textContent = '';
      if (!pin) {{ err.textContent = 'Vui lòng nhập mã PIN.'; return; }}
      try {{
        const r = await fetch('api/auth/login', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ pin }})
        }});
        const d = await r.json();
        if (r.ok && d.ok) {{
          location.reload();
        }} else {{
          err.textContent = d.error || 'Mã PIN không đúng.';
        }}
      }} catch (ex) {{
        err.textContent = 'Lỗi kết nối máy chủ.';
      }}
    }}
  </script>
</body>
</html>"""


def build_ui_html():
    snippet_json = json.dumps(AISCORE_CONSOLE_SNIPPET)
    bookmarklet_href = BOOKMARKLET_JS.replace('"', "&quot;")
    is_linux = ldp.IS_LINUX
    device_name = "Android VPS (Redroid)" if is_linux else "LDPlayer9"
    tab5_kicker = "App Android" if is_linux else "App LDPlayer9"
    tab5_title = "Thu thập App AiScore" if is_linux else "Thu thập LDPlayer9"
    trading_url = SERVER_CONFIG.get("trading_url") or ""
    screen_url = SERVER_CONFIG.get("screen_url") or ""
    pin_active = bool(resolve_access_pin()) and not trust_proxy_auth_enabled()

    header_links = []
    if trading_url:
        safe_tu = trading_url.replace('"', "&quot;")
        header_links.append(f'<a class="nav-btn nav-trading" href="{safe_tu}">← Trading Desk</a>')
    if screen_url:
        safe_su = screen_url.replace('"', "&quot;")
        header_links.append(f'<a class="nav-btn nav-screen" href="{safe_su}" target="_blank" rel="noopener">📱 Màn hình Android</a>')
    if pin_active:
        header_links.append('<button type="button" class="nav-btn nav-lock" onclick="logoutPin()">🔒 Khóa</button>')
    header_links_html = "\n        ".join(header_links)

    return f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="theme-color" content="#0f172a" />
  <title>AiScore Live &amp; Diễn biến Tài/Xỉu Góc → Google Sheet</title>
  <style>
    :root {{ --bg:#0f172a; --card:#1e293b; --border:#334155; --text:#e2e8f0; --muted:#94a3b8; --accent:#22c55e; --blue:#38bdf8; --warn:#f59e0b; --danger:#ef4444; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); padding:20px; }}
    .wrap {{ max-width:1400px; width:100%; margin:0 auto; display:grid; grid-template-columns:minmax(0,1fr); gap:16px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:18px; min-width:0; max-width:100%; }}
    h1 {{ margin:0 0 6px; font-size:20px; }}
    h2 {{ margin:0 0 10px; font-size:15px; color:var(--blue); }}
    p, li {{ color:var(--muted); font-size:13.5px; line-height:1.5; }}
    .row {{ display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
    input[type=text], input[type=number], textarea {{
      width:100%; background:#0b1220; color:var(--text); border:1px solid var(--border);
      border-radius:8px; padding:10px 12px; font-size:13.5px;
    }}
    textarea {{ min-height:85px; font-family:ui-monospace,Consolas,monospace; font-size:12.5px; }}
    button, .bm-btn, .nav-btn {{
      background:var(--accent); color:#052e16; border:none; border-radius:8px; padding:9px 14px;
      font-weight:700; font-size:13.5px; cursor:pointer; text-decoration:none; display:inline-flex;
      align-items:center; justify-content:center; gap:6px; line-height:1.2;
    }}
    .nav-btn.nav-trading {{ background:#0f172a; color:#e2e8f0; border:1px solid #475569; }}
    .nav-btn.nav-trading:hover {{ border-color:var(--blue); color:var(--blue); }}
    .nav-btn.nav-screen {{ background:#0369a1; color:#e0f2fe; }}
    .nav-btn.nav-lock {{ background:#334155; color:#f8fafc; }}
    button.sec {{ background:#334155; color:var(--text); font-weight:600; }}
    button.blue, .bm-btn {{ background:var(--blue); color:#082f49; }}
    button.warn {{ background:var(--warn); color:#451a03; }}
    button.danger {{ background:#7f1d1d; color:#fecaca; }}
    button:disabled {{ opacity:0.5; cursor:not-allowed; }}
    .status {{ padding:10px 12px; border-radius:8px; background:#0b1220; border:1px solid var(--border); font-size:13px; margin-top:10px; white-space:pre-wrap; word-break:break-word; }}
    .ok {{ border-color:#16a34a; color:#86efac; }}
    .err {{ border-color:#dc2626; color:#fca5a5; }}
    table {{ width:100%; border-collapse:collapse; font-size:12px; margin-top:10px; }}
    th, td {{ border-bottom:1px solid var(--border); padding:6px 8px; text-align:left; white-space:nowrap; }}
    th {{ color:var(--blue); position:sticky; top:0; background:#0b1220; }}
    .table-box {{ max-height:420px; max-width:100%; overflow:auto; -webkit-overflow-scrolling:touch; border:1px solid var(--border); border-radius:8px; }}
    code {{ background:#0b1220; padding:2px 6px; border-radius:4px; color:#cbd5e1; }}
    .calc-grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(160px,1fr)); gap:10px; margin-top:10px; }}
    .field label {{ display:block; font-size:11.5px; color:var(--muted); margin-bottom:4px; font-weight:600; }}
    .field input, .field select {{
      width:100%; background:#0b1220; color:var(--text); border:1px solid var(--border);
      border-radius:7px; padding:7px 9px; font-size:13px;
    }}
    .badge {{ display:inline-block; padding:3px 8px; border-radius:999px; font-size:11.5px; font-weight:700; }}
    .b-over {{ background:#14532d; color:#86efac; }}
    .b-under {{ background:#78350f; color:#fcd34d; }}
    .b-nobet {{ background:#450a0a; color:#fca5a5; }}
    .b-gold {{ background:#0c4a6e; color:#7dd3fc; }}
    .kpi-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(165px,1fr)); gap:10px; margin-top:12px; }}
    .kpi {{ background:#0b1220; border:1px solid var(--border); border-radius:9px; padding:10px 12px; }}
    .kpi .kl {{ font-size:11.5px; color:var(--muted); }}
    .kpi .kv {{ font-size:17px; font-weight:800; margin-top:3px; color:#f8fafc; }}
    .filters-list {{ display:grid; gap:6px; margin-top:10px; }}
    .f-item {{ padding:7px 10px; border-radius:7px; font-size:12.5px; background:#0b1220; border-left:4px solid var(--blue); }}
    .f-PASS {{ border-left-color:#22c55e; }}
    .f-VETO {{ border-left-color:#ef4444; color:#fecaca; }}
    .f-WARN {{ border-left-color:#f59e0b; color:#fde68a; }}
    pre.report {{ background:#0b1220; border:1px solid var(--border); border-radius:8px; padding:12px; font:12.5px/1.5 ui-monospace,Consolas,monospace; white-space:pre-wrap; color:#cbd5e1; margin-top:10px; }}
    .stepper {{ display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:10px; }}
    @media (max-width:980px) {{ .stepper {{ grid-template-columns:repeat(auto-fit,minmax(175px,1fr)); }} }}
    .step-tab {{
      display:flex; flex-direction:column; align-items:flex-start; gap:4px; text-align:left;
      background:#0b1220; color:var(--text); border:1px solid var(--border); border-radius:10px;
      padding:11px 13px; cursor:pointer; transition:all .15s ease; width:100%; font-weight:600;
    }}
    .step-tab:hover {{ border-color:var(--blue); background:#111c33; }}
    .step-tab.active {{
      background:linear-gradient(135deg,#0f2942,#122b26);
      border-color:var(--blue); box-shadow:0 0 0 1px var(--blue) inset;
    }}
    .step-top {{ display:flex; align-items:center; justify-content:space-between; width:100%; gap:6px; }}
    .step-num {{ font-size:11px; font-weight:800; color:var(--blue); text-transform:uppercase; letter-spacing:.4px; }}
    .step-tab.active .step-num {{ color:var(--accent); }}
    .step-pill {{ font-size:10.5px; padding:2px 7px; border-radius:999px; background:#1e293b; color:var(--muted); font-weight:700; white-space:nowrap; }}
    .step-pill.ok {{ background:#14532d; color:#86efac; }}
    .step-pill.warn {{ background:#451a03; color:#fcd34d; }}
    .step-name {{ font-size:13.5px; font-weight:700; color:#f8fafc; line-height:1.25; }}
    .step-panel {{ display:none; }}
    .step-panel.active {{ display:block; }}
    .global-job {{ display:none; padding:9px 13px; border-radius:9px; background:#0c4a6e; border:1px solid var(--blue); color:#e0f2fe; font-size:13px; font-weight:600; }}
    .ctrl-select {{ background:#0b1220; color:var(--text); border:1px solid var(--border); border-radius:8px; padding:9px 10px; font-size:13px; max-width:100%; }}
    @media (max-width:720px) {{
      body {{ padding:10px 10px 26px; }}
      .wrap {{ gap:10px; }}
      .card {{ padding:13px; border-radius:10px; }}
      h1 {{ font-size:17px; }}
      h2 {{ font-size:14.5px; }}
      .stepper {{ grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; }}
      .step-tab {{ padding:9px 10px; }}
      .step-tab:last-child {{ grid-column:1 / -1; }}
      .step-name {{ font-size:13px; }}
      input[type=text], input[type=number], textarea, select, .field input, .field select, .ctrl-select {{ font-size:16px !important; }}
      button, .bm-btn, .nav-btn {{ min-height:40px; padding:9px 12px; font-size:13.5px; }}
      .calc-grid {{ grid-template-columns:repeat(2,minmax(0,1fr)); }}
      .ctrl-select {{ width:100%; }}
    }}
  </style>
</head>
<body>
<div class="wrap">
  <div class="card" style="padding:14px 18px;">
    <div class="row" style="justify-content:space-between;align-items:center;">
      <div style="min-width:220px;flex:1;">
        <h1 style="margin-bottom:3px;">⚽ AiScore Live &amp; Máy Tính Phân Tích Tài/Xỉu Góc v2.0</h1>
        <p style="margin:0;">H1 (25'-30'), H2 (75'-80'), Poisson ex-Push % &amp; {device_name} → Đồng bộ 1 sheet duy nhất: <code>{DEFAULT_LIVE_SHEET}</code></p>
      </div>
      <div class="row" style="gap:8px;">
        {header_links_html}
        <span class="badge b-gold" id="hdrSheetBadge">Sheet: {DEFAULT_LIVE_SHEET}</span>
      </div>
    </div>
  </div>

  <div class="stepper" role="tablist" aria-label="Các mục chức năng">
    <button type="button" class="step-tab" id="stepBtn1" onclick="switchStep(1)">
      <div class="step-top"><span class="step-num">Google Sheet</span><span class="step-pill" id="stepPill1">...</span></div>
      <div class="step-name">Cấu hình WEBAPP_URL</div>
    </button>
    <button type="button" class="step-tab" id="stepBtn2" onclick="switchStep(2)">
      <div class="step-top"><span class="step-num">Trình duyệt</span><span class="step-pill">Web Chrome</span></div>
      <div class="step-name">Bookmark aiscore.com</div>
    </button>
    <button type="button" class="step-tab" id="stepBtn3" onclick="switchStep(3)">
      <div class="step-top"><span class="step-num">Live &amp; Góc</span><span class="step-pill" id="stepPill3">0 trận</span></div>
      <div class="step-name">Bảng Live &amp; Góc v2.0</div>
    </button>
    <button type="button" class="step-tab" id="stepBtn4" onclick="switchStep(4)">
      <div class="step-top"><span class="step-num">Định lượng</span><span class="step-pill">Poisson</span></div>
      <div class="step-name">Máy Tính Góc In-Play</div>
    </button>
    <button type="button" class="step-tab" id="stepBtn5" onclick="switchStep(5)">
      <div class="step-top"><span class="step-num">{tab5_kicker}</span><span class="step-pill" id="stepPill5">ADB</span></div>
      <div class="step-name">{tab5_title}</div>
    </button>
  </div>

  <div id="globalJobBanner" class="global-job"></div>

  <div class="card step-panel" id="stepPanel1">
    <h2>Cấu hình WEBAPP_URL</h2>
    <div class="row">
      <div style="flex:1;min-width:220px;"><input id="webappUrl" type="text" placeholder="Dán https://script.google.com/macros/s/.../exec" /></div>
      <button class="sec" onclick="saveUrl()">Lưu WEBAPP_URL</button>
    </div>
    <div id="urlStatus" class="status">Đang kiểm tra cấu hình...</div>
  </div>

  <div class="card step-panel" id="stepPanel2">
    <h2>Kéo nút Bookmark (Chỉ lấy trận ĐANG DIỄN RA trên trình duyệt máy tính)</h2>
    <div class="row" style="margin-bottom:8px;">
      <a class="bm-btn" href="{bookmarklet_href}" title="Kéo nút này lên thanh Dấu trang">📌 Kéo lên Bookmark: AiScore Live Góc</a>
      <button class="sec" onclick="copySnippet()">Copy đoạn JS (F12 Console)</button>
    </div>
    <p style="margin:0;">
      1) Mở <code>https://www.aiscore.com/</code> → bấm Bookmark <b>1 lần duy nhất</b>: tự lọc trận đang đá, rồi <b>tự động vào từng trận Live</b> lấy tỷ lệ cầm bóng, tấn công nguy hiểm, sút, sút bị chặn, góc H1/H2, kèo góc và đẩy vào <code>{DEFAULT_LIVE_SHEET}</code>.<br/>
      2) Nếu trình duyệt chặn Popup ở lần đầu, bấm nút <b>🚀 Tự động vào từng trận</b> ở góc trên phải AiScore (hoặc dùng nút <i>Mở trận chưa có diễn biến</i> ở mục Bảng Live &amp; Góc v2.0).
    </p>
  </div>

  <div class="card step-panel" id="stepPanel3">
    <h2>Bảng Live hợp nhất &amp; Tính sẵn Phân tích Góc v2.0</h2>
    <div class="row" style="margin-bottom:10px;">
      <button class="blue" onclick="refreshLatest(true)">Làm mới bảng</button>
      <button onclick="startLdplayerCollect(false, 'live')">📱 Quét Trực Tiếp trên {device_name}</button>
      <button class="warn" id="openMissingBtn" onclick="openMissingMatches()" disabled>Mở trận chưa có diễn biến (tối đa 4)</button>
      <button class="sec" onclick="copySummary()">Copy tóm tắt phân tích Góc</button>
      <button class="sec" onclick="loadClipboard()">Đọc từ Clipboard</button>
      <div style="width:190px;max-width:100%;"><input id="sheetName" type="text" value="{DEFAULT_LIVE_SHEET}" /></div>
      <button id="pushBtn" onclick="pushSheet()" disabled>Đẩy lại lên Google Sheet</button>
      <button class="danger" onclick="clearCache()">Xóa bảng cũ</button>
    </div>
    <textarea id="rawInput" placeholder="Hoặc dán (Ctrl+V) JSON vào đây rồi bấm Phân tích..."></textarea>
    <div style="margin-top:8px;"><button class="sec" onclick="parseTextarea()">Phân tích ô bên trên</button></div>
    <div id="syncStatus" class="status">Sẵn sàng nhận dữ liệu các trận đang diễn ra...</div>
    <div id="previewBox" class="table-box" style="display:none;margin-top:10px;">
      <table>
        <thead id="previewHead"></thead>
        <tbody id="previewBody"></tbody>
      </table>
    </div>
  </div>

  <div class="card step-panel" id="stepPanel4">
    <div id="calcCard">
    <h2>Máy Tính Định Lượng Góc In-Play v2.0 (Bấm &quot;🧮 Tính góc&quot; ở Bảng Live hoặc nhập tay)</h2>
    <div class="calc-grid">
      <div class="field"><label>Tên trận đấu</label><input id="c_match" type="text" placeholder="VD: Arsenal vs Chelsea" /></div>
      <div class="field"><label>Phút (T)</label><input id="c_min" type="number" min="1" max="100" placeholder="28 hoặc 77" /></div>
      <div class="field"><label>Tổng góc hiện tại (C)</label><input id="c_curr" type="number" min="0" placeholder="VD: 6" /></div>
      <div class="field"><label>Góc Hiệp 1 (C_H1, nếu ở H2)</label><input id="c_h1" type="number" min="0" placeholder="Để trống nếu chưa có" /></div>
      <div class="field"><label>Bàn thắng Chủ nhà</label><input id="c_hs" type="number" min="0" value="0" /></div>
      <div class="field"><label>Bàn thắng Đội khách</label><input id="c_as" type="number" min="0" value="0" /></div>
      <div class="field"><label>Mốc Kèo Góc Live</label><input id="c_line" type="number" step="0.25" placeholder="VD: 4.5 (H1) / 8.5 (H2)" /></div>
      <div class="field"><label>Odds Tài (Dec hoặc HK)</label><input id="c_oo" type="number" step="0.01" placeholder="VD: 1.88 hoặc 0.88" /></div>
      <div class="field"><label>Odds Xỉu (Dec hoặc HK)</label><input id="c_ou" type="number" step="0.01" placeholder="VD: 1.92 hoặc 0.92" /></div>
      <div class="field"><label>Tổng cú sút</label><input id="c_shots" type="number" min="0" placeholder="VD: 14" /></div>
      <div class="field"><label>Sút bị chặn (Blocked)</label><input id="c_blk" type="number" min="0" placeholder="VD: 3" /></div>
      <div class="field"><label>DA / phút (Nguy hiểm/p)</label><input id="c_dapm" type="number" step="0.01" placeholder="VD: 1.15" /></div>
      <div class="field"><label>Thẻ đỏ (Chủ / Khách)</label>
        <div style="display:flex;gap:6px;"><input id="c_rh" type="number" min="0" value="0" /><input id="c_ra" type="number" min="0" value="0" /></div>
      </div>
      <div class="field"><label>Đội cửa trên</label>
        <select id="c_fav">
          <option value="even">Cân kèo / Không rõ</option>
          <option value="home">Chủ nhà cửa trên</option>
          <option value="away">Đội khách cửa trên</option>
        </select>
      </div>
      <div class="field"><label>Chấp sâu (&gt;= 0.75)?</label>
        <select id="c_deep">
          <option value="0">Không (&lt; 0.75)</option>
          <option value="1">Có (&gt;= 0.75)</option>
        </select>
      </div>
      <div class="field"><label>Động lực (K_moti)</label>
        <select id="c_moti">
          <option value="1.00">1.00 — Bình thường</option>
          <option value="1.12">1.12 — Sống còn (Cúp/Trụ hạng/Đua VĐ)</option>
          <option value="0.85">0.85 — Thủ tục / Giao hữu</option>
        </select>
      </div>
      <div class="field"><label>Cường độ 15p cuối (K_inte)</label>
        <select id="c_inte">
          <option value="auto">Tự động từ Sút &amp; DA/p</option>
          <option value="1.15">1.15 — Dồn bóng tạt cánh / sút liên tục</option>
          <option value="1.00">1.00 — Trung bình</option>
          <option value="0.78">0.78 — Đứng hình / câu giờ / phạm lỗi</option>
        </select>
      </div>
      <div class="field"><label>Cách biệt 2 bàn (Cấp B)</label>
        <select id="c_b2">
          <option value="auto">Tự động phân nhánh B1/B2</option>
          <option value="unsettled">Nhánh B1 — Chưa an bài (Cấm Xỉu)</option>
          <option value="settled">Nhánh B2 — Đã kiểm soát (Ưu tiên Xỉu)</option>
        </select>
      </div>
      <div class="field"><label>Bù giờ H2</label>
        <select id="c_var">
          <option value="0">Chuẩn (tính đến 95')</option>
          <option value="1">Nhiều bàn / VAR (tính đến 96')</option>
        </select>
      </div>
    </div>
    <div class="row" style="margin-top:12px;">
      <button onclick="runManualAnalyze()">⚡ Tính Toán Mô Hình Góc v2.0</button>
      <button class="sec" onclick="copyReport()">📋 Copy Báo Cáo Chuẩn (Mục 5)</button>
    </div>
    <div id="calcOutput" style="display:none;margin-top:14px;">
      <div id="calcVerdict" class="status"></div>
      <div id="calcKpis" class="kpi-grid"></div>
      <div id="calcFilters" class="filters-list"></div>
      <pre id="calcReport" class="report"></pre>
    </div>
    </div>
  </div>

  <div class="card step-panel" id="stepPanel5">
    <h2>Thu thập Trận Đang Diễn Ra &amp; Yêu Thích từ {device_name} → {DEFAULT_LIVE_SHEET}</h2>
    <p>Mở app AiScore trên {device_name} → chọn quét <b>Trực tiếp (Đang diễn ra)</b> để lấy <i>Phút, Tỷ số, Tấn công, Tấn công nguy hiểm, Cầm bóng, Phạt góc H1/H2, Sút, Thẻ, Sự kiện, Kèo góc</i> đẩy vào khối <code>AISCORE_LIVE</code> &amp; Máy tính Góc v2.0; hoặc chọn <b>Yêu thích</b> để quét trọn 7 tab chuyên sâu (tự động kẹp diễn biến Live nếu trận đang đá) vào <code>{DEFAULT_LIVE_SHEET}</code>.</p>
    <div class="row" style="margin-bottom:10px;">
      <button class="blue" onclick="checkLdplayerStatus()">🔍 Kiểm tra ADB</button>
      <select id="ldSourceMode" class="ctrl-select">
        <option value="live">🔴 Các trận Đang Diễn Ra (Trực tiếp → Bảng Live &amp; Góc v2.0)</option>
        <option value="favorites">★ Mục Yêu Thích (7 tab + diễn biến Live nếu đang đá)</option>
        <option value="favorites_live">★🔴 Chỉ trận Đang Diễn Ra trong Yêu Thích</option>
      </select>
      <div style="width:92px;"><input id="ldMaxMatches" type="number" min="1" max="50" value="8" title="Số trận tối đa mỗi lượt" /></div>
      <select id="ldSpeedMode" class="ctrl-select">
        <option value="fast">⚡ Chế độ Nhanh (~4-9s/trận — Diễn biến Live / Kèo, Góc/Thẻ)</option>
        <option value="full">📸 Đầy đủ 16+ ảnh (Full 7 tab + Diễn biến Live)</option>
      </select>
      <label style="display:flex;align-items:center;gap:6px;font-size:13px;color:var(--text);cursor:pointer;">
        <input id="ldAutoPush" type="checkbox" checked /> Tự đẩy Google Sheet ngay sau mỗi trận
      </label>
      <label style="display:flex;align-items:center;gap:6px;font-size:13px;color:var(--text);cursor:pointer;">
        <input id="ldUseGemini" type="checkbox" checked /> Dùng Gemini Vision đọc biểu đồ
      </label>
      <button id="ldCollectBtn" onclick="startLdplayerCollect(false)">📱 Thu thập từ đầu</button>
      <button class="blue" id="ldResumeBtn" onclick="startLdplayerCollect(true)" disabled>▶️ Tiếp tục quét</button>
      <button class="danger" id="ldStopBtn" onclick="stopLdplayerCollect()" disabled>⏹️ Dừng quét</button>
      <button id="ldPushBtn" class="warn" onclick="pushLdplayerSheet()" disabled>Đẩy Yêu thích lên {DEFAULT_LIVE_SHEET}</button>
      <button class="sec" onclick="copyLdplayerPrompt()">📋 Copy Dữ Kiện Hỏi AI</button>
    </div>
    <div class="row" style="margin-bottom:8px;">
      <div style="flex:1;min-width:220px;"><input id="geminiKey" type="text" placeholder="Tùy chọn: Dán GEMINI_API_KEY để đọc trực tiếp toàn bộ ảnh chụp bằng AI Vision..." /></div>
      <button class="sec" onclick="saveGeminiKey()">Lưu Gemini Key</button>
    </div>
    <div class="row" style="margin-bottom:8px;">
      <div style="flex:1;min-width:220px;"><input id="ldFolder" type="text" value="{ldp.DEFAULT_SHARED_PICTURES}" placeholder="Hoặc đường dẫn thư mục ảnh AiScore đã chụp sẵn..." /></div>
      <input id="ldFolderMatch" type="text" style="width:220px;max-width:100%;" placeholder="Tên trận (tùy chọn)" />
      <button class="sec" onclick="analyzeLdplayerFolder()">🖼️ Đọc Ảnh Thư Mục Này</button>
    </div>
    <div id="ldStatus" class="status">Đang kiểm tra trạng thái {device_name}...</div>
    <div id="ldPreviewBox" class="table-box" style="display:none;margin-top:10px;">
      <table>
        <thead id="ldPreviewHead"></thead>
        <tbody id="ldPreviewBody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
const SNIPPET = {snippet_json};
const DEVICE_NAME = {json.dumps(device_name)};
let parsedRows = [];
let lastSeenUpdate = '';
let lastCalcReport = '';
let hasAutoLoadedCalc = false;
let currentStep = 3;

function apiUrl(p) {{
  return String(p || '').replace(/^\\/+/, '');
}}

async function apiFetch(path, opts) {{
  const r = await fetch(apiUrl(path), opts);
  if (r.status === 401) {{
    location.reload();
    throw new Error('Phiên đăng nhập đã hết hạn.');
  }}
  return r;
}}

async function copyTextSafe(text, okMsg) {{
  const str = String(text || '');
  if (!str) return false;
  try {{
    if (window.isSecureContext && navigator.clipboard && navigator.clipboard.writeText) {{
      await navigator.clipboard.writeText(str);
      if (okMsg) alert(okMsg);
      return true;
    }}
  }} catch (e) {{}}
  try {{
    const ta = document.createElement('textarea');
    ta.value = str;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;top:-9999px;left:-9999px;opacity:0;';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, str.length);
    const copied = document.execCommand('copy');
    document.body.removeChild(ta);
    if (copied) {{
      if (okMsg) alert(okMsg);
      return true;
    }}
  }} catch (e) {{}}
  window.prompt('Nhấn giữ để copy nội dung:', str.slice(0, 4000));
  return false;
}}

async function logoutPin() {{
  try {{ await fetch(apiUrl('api/auth/logout'), {{ method: 'POST' }}); }} catch (e) {{}}
  location.reload();
}}

function switchStep(n) {{
  const stepNum = Math.max(1, Math.min(5, parseInt(n, 10) || 3));
  currentStep = stepNum;
  for (let i = 1; i <= 5; i++) {{
    const btn = document.getElementById('stepBtn' + i);
    const panel = document.getElementById('stepPanel' + i);
    if (btn) btn.classList.toggle('active', i === stepNum);
    if (panel) panel.classList.toggle('active', i === stepNum);
  }}
  try {{ localStorage.setItem('aiscore_active_step', String(stepNum)); }} catch (e) {{}}
}}

const COLS = [
  'CALC_BTN','Cua_So_Goc_V2','Khuyen_Nghi_Goc_V2','Xac_Suat_Poisson_%','Diem_Tin_Cay_V2',
  'Tran_Dau','Phut_Live','Ty_So_FT','Phat_Goc_H_A','Tong_Goc','Goc_H1','Goc_H2',
  'Keo_Goc_Live','Khoang_Cach_Dline','Du_Phong_Goc_Them','Du_Phong_Goc_90',
  'Tan_Cong_Nguy_Hiem_H_A','DA_Moi_Phut','Sut_Bi_Chan_H_A','Tong_Sut','Kiem_Soat_Bong_%',
  'The_Do_H_A','Trang_Thai_Du_Lieu','Giai_Dau','Link_Tran'
];

async function init() {{
  let initStep = 3;
  try {{
    const saved = parseInt(localStorage.getItem('aiscore_active_step') || '0', 10);
    if (saved >= 1 && saved <= 5) initStep = saved;
  }} catch (e) {{}}
  const r = await apiFetch('api/status');
  const d = await r.json();
  const el = document.getElementById('urlStatus');
  const p1 = document.getElementById('stepPill1');
  if (d.has_webapp_url) {{
    el.className = 'status ok';
    el.textContent = 'Đã sẵn sàng WEBAPP_URL: ' + d.masked_url;
    if (p1) {{ p1.className = 'step-pill ok'; p1.textContent = 'Đã lưu ✓'; }}
  }} else {{
    el.className = 'status err';
    el.textContent = 'Chưa lưu WEBAPP_URL.';
    if (p1) {{ p1.className = 'step-pill warn'; p1.textContent = 'Chưa lưu'; }}
    initStep = 1;
  }}
  switchStep(initStep);
  await refreshLatest(false);
  await checkLdplayerStatus();
  setInterval(() => refreshLatest(false), 2500);
  setInterval(() => pollLdplayerJob(), 2500);
}}

async function refreshLatest(force) {{
  try {{
    const r = await apiFetch('api/latest');
    const d = await r.json();
    if (d.rows && (force || d.updated_at !== lastSeenUpdate)) {{
      lastSeenUpdate = d.updated_at || '';
      if (d.sheet_name) {{
        document.getElementById('sheetName').value = d.sheet_name;
        const hb = document.getElementById('hdrSheetBadge');
        if (hb) hb.textContent = 'Sheet: ' + d.sheet_name;
      }}
      renderRows(d.rows);
      const st = document.getElementById('syncStatus');
      if (d.rows.length) {{
        const fullCnt = d.rows.filter(x => x.Trang_Thai_Du_Lieu === 'Đã có diễn biến đầy đủ').length;
        st.className = 'status ok';
        st.textContent = `Đang theo dõi ${{d.rows.length}} trận Live (${{fullCnt}} trận đã có diễn biến đầy đủ) lúc ${{d.updated_at}}` + (d.last_push ? ` | Google Sheet: ${{d.last_push}}` : '');
        if (!hasAutoLoadedCalc) {{
          hasAutoLoadedCalc = true;
          let pick = d.rows.findIndex(x => String(x.Cua_So_Goc_V2 || '').includes('Cửa sổ vàng'));
          if (pick < 0) pick = 0;
          await loadRowToCalc(pick, false);
        }}
      }} else {{
        st.className = 'status';
        st.textContent = `Bảng trống. Hãy bấm Quét Trực Tiếp trên ${{DEVICE_NAME}} hoặc bấm Bookmark trên aiscore.com.`;
      }}
    }}
  }} catch (e) {{}}
}}

async function saveUrl() {{
  const url = document.getElementById('webappUrl').value.trim();
  const r = await apiFetch('api/save-url', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{webapp_url:url}}) }});
  const d = await r.json();
  const el = document.getElementById('urlStatus');
  const p1 = document.getElementById('stepPill1');
  if (d.ok) {{
    el.className = 'status ok';
    el.textContent = 'Đã lưu WEBAPP_URL: ' + d.masked_url;
    document.getElementById('webappUrl').value = '';
    if (p1) {{ p1.className = 'step-pill ok'; p1.textContent = 'Đã lưu ✓'; }}
  }} else {{
    el.className = 'status err';
    el.textContent = d.error || 'Lỗi lưu URL';
  }}
}}

function copySnippet() {{
  copyTextSafe(SNIPPET, 'Đã copy đoạn JS! Vào aiscore.com -> F12 -> Console -> Ctrl+V -> Enter.');
}}

function openMissingMatches() {{
  const missing = parsedRows.filter(r => r.Link_Tran && r.Trang_Thai_Du_Lieu !== 'Đã có diễn biến đầy đủ').slice(0, 4);
  if (!missing.length) {{ alert('Tất cả trận Live trong bảng đã có diễn biến đầy đủ!'); return; }}
  for (const r of missing) window.open(r.Link_Tran, '_blank');
}}

async function copySummary() {{
  if (!parsedRows.length) {{ alert('Chưa có dữ liệu trận đấu.'); return; }}
  const r = await apiFetch('api/summary-text', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{rows:parsedRows}}) }});
  const d = await r.json();
  if (d.text) {{
    await copyTextSafe(d.text, 'Đã copy bản tóm tắt diễn biến & góc vào Clipboard!');
  }}
}}

function renderRows(rows) {{
  parsedRows = rows || [];
  const p3 = document.getElementById('stepPill3');
  if (p3) {{
    p3.className = 'step-pill ' + (parsedRows.length ? 'ok' : '');
    p3.textContent = parsedRows.length + ' trận';
  }}
  const box = document.getElementById('previewBox');
  const head = document.getElementById('previewHead');
  const body = document.getElementById('previewBody');
  const btn = document.getElementById('pushBtn');
  const ob = document.getElementById('openMissingBtn');
  head.innerHTML = '';
  body.innerHTML = '';
  if (!parsedRows.length) {{
    box.style.display = 'none';
    btn.disabled = true;
    ob.disabled = true;
    return;
  }}
  const htr = document.createElement('tr');
  for (const c of COLS) {{
    const th = document.createElement('th');
    th.textContent = c === 'CALC_BTN' ? 'Phân tích v2.0' : c;
    htr.appendChild(th);
  }}
  head.appendChild(htr);

  parsedRows.forEach((row, idx) => {{
    const tr = document.createElement('tr');
    for (const k of COLS) {{
      const td = document.createElement('td');
      if (k === 'CALC_BTN') {{
        const cb = document.createElement('button');
        cb.textContent = '🧮 Tính góc';
        cb.style.cssText = 'padding:4px 9px;font-size:12px;min-height:30px;';
        cb.onclick = () => loadRowToCalc(idx, true);
        td.appendChild(cb);
      }} else if (k === 'Link_Tran' && row[k]) {{
        const a = document.createElement('a');
        a.href = row[k];
        a.target = '_blank';
        a.textContent = 'Mở trận ↗';
        a.style.color = '#38bdf8';
        td.appendChild(a);
      }} else if (k === 'Khuyen_Nghi_Goc_V2') {{
        const v = String(row[k] || '');
        const sp = document.createElement('span');
        sp.className = 'badge ' + (v.startsWith('TÀI GÓC') ? 'b-over' : (v.startsWith('XỈU GÓC') ? 'b-under' : 'b-nobet'));
        sp.textContent = v || '-';
        td.appendChild(sp);
      }} else if (k === 'Cua_So_Goc_V2') {{
        const v = String(row[k] || '');
        if (v.includes('Cửa sổ vàng')) {{
          const sp = document.createElement('span');
          sp.className = 'badge b-gold';
          sp.textContent = v;
          td.appendChild(sp);
        }} else {{
          td.textContent = v;
        }}
      }} else {{
        td.textContent = row[k] ?? '';
        if (k === 'Trang_Thai_Du_Lieu') {{
          td.style.color = row[k] === 'Đã có diễn biến đầy đủ' ? '#4ade80' : '#fbbf24';
        }}
      }}
      tr.appendChild(td);
    }}
    body.appendChild(tr);
  }});
  box.style.display = 'block';
  btn.disabled = false;
  ob.disabled = !parsedRows.some(r => r.Link_Tran && r.Trang_Thai_Du_Lieu !== 'Đã có diễn biến đầy đủ');
}}

function fillCalcForm(p) {{
  const setV = (id, v) => {{ document.getElementById(id).value = (v === null || v === undefined) ? '' : v; }};
  setV('c_match', p.tran_dau || '');
  setV('c_min', p.minute ?? '');
  setV('c_curr', p.total_corners ?? '');
  setV('c_h1', p.goc_h1 ?? '');
  setV('c_hs', p.home_score ?? 0);
  setV('c_as', p.away_score ?? 0);
  setV('c_line', p.line_live ?? '');
  setV('c_oo', p.odds_over ?? '');
  setV('c_ou', p.odds_under ?? '');
  setV('c_shots', p.total_shots ?? '');
  setV('c_blk', p.blocked_shots ?? '');
  setV('c_dapm', p.da_per_min ?? '');
  setV('c_rh', p.red_home ?? 0);
  setV('c_ra', p.red_away ?? 0);
  document.getElementById('c_fav').value = p.favorite || 'even';
  document.getElementById('c_deep').value = p.deep_handicap ? '1' : '0';
  document.getElementById('c_moti').value = String(p.k_moti || '1.00');
  document.getElementById('c_inte').value = p.h2_manual_inte || 'auto';
  document.getElementById('c_b2').value = p.b2_state_override || 'auto';
  document.getElementById('c_var').value = p.extra_stoppage ? '1' : '0';
}}

function renderCalcResult(a) {{
  const out = document.getElementById('calcOutput');
  out.style.display = 'block';
  const vd = document.getElementById('calcVerdict');
  const rec = String(a.recommendation || 'NO-BET');
  vd.className = 'status ' + ((rec.startsWith('TÀI GÓC') || rec.startsWith('XỈU GÓC')) ? 'ok' : 'err');
  vd.textContent = `[${{a.window_label || ''}}] → KHUYẾN NGHỊ: ${{rec}} | Xác suất Poisson: ${{a.win_rate_pct !== '' ? a.win_rate_pct + '%' : '-'}} | Tin cậy: ${{a.confidence_score || '-'}}/10`;

  const fb = a.factor_breakdown || {{}};
  const kpis = [
    ['Dự phóng nổ thêm (λ_rem)', a.lambda_rem !== '' ? a.lambda_rem + ' góc' : '-'],
    ['Tổng góc dự phóng', a.exp_corners !== '' ? a.exp_corners : '-'],
    ['Khoảng cách kèo (D_line)', a.d_line !== '' ? a.d_line : '-'],
    ['Biên lợi thế (Δ_edge)', a.delta_edge !== '' ? (a.delta_edge > 0 ? '+' + a.delta_edge : a.delta_edge) : '-'],
    ['Poisson Tài / Xỉu (ex-Push)', a.prob_over_pct != null ? `${{a.win_rate_pct}}% (O:${{a.prob_over_pct}}% / U:${{a.prob_under_pct}}% / P:${{a.prob_push_pct}}%)` : '-'],
    ['Tần suất R & Hệ số', a.r_base != null ? `R=${{a.r_base}} | ${{fb.loai === 'H1' ? 'α' : 'β'}}=${{a.multiplier}}` : '-'],
  ];
  const kbox = document.getElementById('calcKpis');
  kbox.innerHTML = '';
  for (const [kl, kv] of kpis) {{
    const div = document.createElement('div');
    div.className = 'kpi';
    div.innerHTML = `<div class="kl"></div><div class="kv"></div>`;
    div.querySelector('.kl').textContent = kl;
    div.querySelector('.kv').textContent = kv;
    kbox.appendChild(div);
  }}

  const fl = document.getElementById('calcFilters');
  fl.innerHTML = '';
  for (const f of (a.hard_filters || [])) {{
    const div = document.createElement('div');
    div.className = 'f-item f-' + (f.status || 'WARN');
    div.textContent = `[${{f.status}}] ${{f.name}}: ${{f.detail}}`;
    fl.appendChild(div);
  }}
  lastCalcReport = a.report_text || '';
  document.getElementById('calcReport').textContent = lastCalcReport;
}}

async function loadRowToCalc(idx, scroll) {{
  const row = parsedRows[idx];
  if (!row) return;
  const r = await apiFetch('api/analyze-corner', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ row }})
  }});
  const d = await r.json();
  if (d.ok) {{
    fillCalcForm(d.params);
    renderCalcResult(d.analysis);
    if (scroll) {{
      switchStep(4);
      document.getElementById('calcCard').scrollIntoView({{ behavior: 'smooth', block: 'start' }});
    }}
  }}
}}

async function runManualAnalyze() {{
  const payload = {{
    tran_dau: document.getElementById('c_match').value.trim() || 'Phân tích thủ công',
    minute: document.getElementById('c_min').value,
    total_corners: document.getElementById('c_curr').value,
    goc_h1: document.getElementById('c_h1').value,
    home_score: document.getElementById('c_hs').value,
    away_score: document.getElementById('c_as').value,
    line_live: document.getElementById('c_line').value,
    odds_over: document.getElementById('c_oo').value,
    odds_under: document.getElementById('c_ou').value,
    total_shots: document.getElementById('c_shots').value,
    blocked_shots: document.getElementById('c_blk').value,
    da_per_min: document.getElementById('c_dapm').value,
    red_home: document.getElementById('c_rh').value,
    red_away: document.getElementById('c_ra').value,
    favorite: document.getElementById('c_fav').value,
    deep_handicap: document.getElementById('c_deep').value === '1',
    k_moti: document.getElementById('c_moti').value,
    h2_manual_inte: document.getElementById('c_inte').value,
    b2_state_override: document.getElementById('c_b2').value,
    extra_stoppage: document.getElementById('c_var').value === '1',
  }};
  const r = await apiFetch('api/analyze-corner', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ params: payload }})
  }});
  const d = await r.json();
  if (d.ok) renderCalcResult(d.analysis);
}}

function copyReport() {{
  if (!lastCalcReport) {{ alert('Hãy bấm Tính góc hoặc Tính Toán Mô Hình trước.'); return; }}
  copyTextSafe(lastCalcReport, 'Đã copy báo cáo Phân Tích Góc v2.0!');
}}

async function loadClipboard() {{
  const st = document.getElementById('syncStatus');
  st.className = 'status';
  st.textContent = 'Đang đọc Clipboard...';
  const r = await apiFetch('api/parse-clipboard', {{ method:'POST' }});
  const d = await r.json();
  if (d.raw_preview) document.getElementById('rawInput').value = d.raw_preview;
  if (d.ok && d.rows.length) {{
    st.className = 'status ok';
    st.textContent = `Đã gộp ${{d.rows.length}} trận Live từ Clipboard.`;
    renderRows(d.rows);
  }} else {{
    st.className = 'status err';
    st.textContent = d.error || 'Không tìm thấy trận đang diễn ra trong Clipboard.';
  }}
}}

async function parseTextarea() {{
  const raw = document.getElementById('rawInput').value;
  const st = document.getElementById('syncStatus');
  const r = await apiFetch('api/parse', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{raw_content:raw}}) }});
  const d = await r.json();
  if (d.ok && d.rows.length) {{
    st.className = 'status ok';
    st.textContent = `Đã gộp ${{d.rows.length}} trận Live.`;
    renderRows(d.rows);
  }} else {{
    st.className = 'status err';
    st.textContent = d.error || 'Không tìm thấy trận đang diễn ra hợp lệ.';
  }}
}}

async function pushSheet() {{
  if (!parsedRows.length) return;
  const st = document.getElementById('syncStatus');
  st.className = 'status';
  st.textContent = 'Đang đẩy lên Google Sheet...';
  const r = await apiFetch('api/push', {{
    method:'POST',
    headers:{{'Content-Type':'application/json'}},
    body:JSON.stringify({{
      sheet_name: document.getElementById('sheetName').value.trim() || '{DEFAULT_LIVE_SHEET}',
      rows: parsedRows
    }})
  }});
  const d = await r.json();
  if (d.ok) {{
    st.className = 'status ok';
    st.textContent = 'Đồng bộ thành công (' + d.sheet_name + '): ' + d.response;
  }} else {{
    st.className = 'status err';
    st.textContent = 'Lỗi đồng bộ: ' + (d.error || 'Không rõ lỗi');
  }}
}}

async function clearCache() {{
  await apiFetch('api/clear', {{ method:'POST' }});
  lastSeenUpdate = '';
  await refreshLatest(true);
}}

let ldRows = [];
const LD_COLS = [
  'Tran_Dau','Trang_Thai_Tran','Phut_Live','Ty_So_Live','Keo_Goc_Live','Goi_Y_Goc_V2','Dien_Bien_Live',
  'Giai_Dau','Gio_Da','Ty_Le_1X2','Keo_Chau_A','Keo_Tai_Xiu',
  'Thanh_Tich_5T','Chan_Thuong_Treo_Gio','Xu_Huong_Goc_10T','Xu_Huong_The_10T',
  'Thang_Thua_Keo_Nha','Thang_Thua_Tai_Xiu_Nha',
  'Thang_Thua_Keo_Khach','Thang_Thua_Tai_Xiu_Khach',
  'Thang_Thua_Keo_H2H','Thang_Thua_Tai_Xiu_H2H',
  'Mat_Do_Nghi_Nha_Khach','Phong_Do_San_Nha_Giai','Phong_Do_San_Khach_Giai',
  'Tom_Tat_Nhan_Dinh_AI','Nguon_Trich_Xuat','So_Anh_Da_Chup','Thu_Muc_Anh'
];

function renderLdRows(rows) {{
  ldRows = rows || [];
  const box = document.getElementById('ldPreviewBox');
  const head = document.getElementById('ldPreviewHead');
  const body = document.getElementById('ldPreviewBody');
  const pushB = document.getElementById('ldPushBtn');
  head.innerHTML = '';
  body.innerHTML = '';
  if (!ldRows.length) {{
    box.style.display = 'none';
    pushB.disabled = true;
    return;
  }}
  const htr = document.createElement('tr');
  for (const c of LD_COLS) {{
    const th = document.createElement('th');
    th.textContent = c;
    htr.appendChild(th);
  }}
  head.appendChild(htr);
  for (const row of ldRows) {{
    const tr = document.createElement('tr');
    for (const k of LD_COLS) {{
      const td = document.createElement('td');
      td.textContent = row[k] ?? '';
      td.style.maxWidth = '320px';
      td.style.overflow = 'hidden';
      td.style.textOverflow = 'ellipsis';
      td.title = String(row[k] ?? '');
      tr.appendChild(td);
    }}
    body.appendChild(tr);
  }}
  box.style.display = 'block';
  pushB.disabled = false;
}}

async function checkLdplayerStatus() {{
  try {{
    const r = await apiFetch('api/ldplayer/status');
    const d = await r.json();
    updateLdplayerUi(d);
  }} catch (e) {{}}
}}

async function pollLdplayerJob() {{
  try {{
    const r = await apiFetch('api/ldplayer/status?fast=1');
    const d = await r.json();
    updateLdplayerUi(d);
  }} catch (e) {{}}
}}

function updateLdplayerUi(d) {{
  const st = document.getElementById('ldStatus');
  const p5 = document.getElementById('stepPill5');
  const gBanner = document.getElementById('globalJobBanner');
  const cBtn = document.getElementById('ldCollectBtn');
  const rBtn = document.getElementById('ldResumeBtn');
  const sBtn = document.getElementById('ldStopBtn');
  const job = d.job || {{}};
  const devLabel = d.platform_label || DEVICE_NAME;
  if (d.rows) renderLdRows(d.rows);

  const savedCnt = (d.rows && d.rows.length) ? d.rows.length : 0;
  cBtn.disabled = !!job.running;
  if (rBtn) {{
    rBtn.disabled = !!job.running || savedCnt === 0;
    rBtn.textContent = savedCnt > 0 ? `▶️ Tiếp tục quét (bỏ qua ${{savedCnt}} trận đã gom)` : '▶️ Tiếp tục quét';
  }}
  sBtn.disabled = !job.running;

  if (p5) {{
    if (job.running) {{
      p5.className = 'step-pill warn';
      p5.textContent = 'Đang quét...';
    }} else if (d.connected === false) {{
      p5.className = 'step-pill warn';
      p5.textContent = 'Chưa ADB';
    }} else {{
      p5.className = 'step-pill ok';
      p5.textContent = savedCnt > 0 ? `${{savedCnt}} trận` : 'ADB OK';
    }}
  }}
  if (gBanner) {{
    if (job.running) {{
      gBanner.style.display = 'block';
      gBanner.textContent = `⏳ ${{devLabel}} đang quét: ${{job.progress || 'Đang xử lý...'}}`;
    }} else {{
      gBanner.style.display = 'none';
    }}
  }}

  const gemText = d.has_gemini_key ? `Gemini Key: Đã lưu (${{d.masked_gemini_key}})` : 'Gemini Key: Chưa nhập (chạy chế độ XML miễn phí)';
  if (job.running) {{
    st.className = 'status';
    st.textContent = `⏳ Đang thu thập ${{devLabel}}... ${{job.progress || ''}} | ${{gemText}}`;
  }} else if (job.error) {{
    st.className = 'status err';
    st.textContent = `⚠️ ${{job.error}} | ${{gemText}}`;
  }} else if (d.connected === false && d.hint) {{
    st.className = 'status err';
    st.textContent = `⚠️ ${{d.hint}} | ${{gemText}}`;
  }} else if (d.connected && d.aiscore_installed === false && d.hint) {{
    st.className = 'status err';
    st.textContent = `⚠️ ${{d.hint}} | ${{gemText}}`;
  }} else {{
    st.className = 'status ok';
    const devStr = (d.devices || []).join(', ') || 'Sẵn sàng';
    const cntStr = (d.rows && d.rows.length) ? ` | Đã gom ${{d.rows.length}} trận lúc ${{d.updated_at || ''}}` : '';
    const pushStr = d.last_push ? ` | Sheet: ${{d.last_push}}` : '';
    st.textContent = `✅ ${{devLabel}} ADB: ${{devStr}} | ${{gemText}}${{cntStr}}${{pushStr}}`;
  }}
}}

async function saveGeminiKey() {{
  const key = document.getElementById('geminiKey').value.trim();
  const r = await apiFetch('api/ldplayer/save-gemini-key', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ gemini_api_key: key }})
  }});
  const d = await r.json();
  if (d.ok) {{
    document.getElementById('geminiKey').value = '';
    await checkLdplayerStatus();
  }} else {{
    alert(d.error || 'Lỗi lưu Gemini Key');
  }}
}}

async function startLdplayerCollect(resume = false, overrideSource = '') {{
  const maxM = parseInt(document.getElementById('ldMaxMatches').value || '8', 10);
  const sheet = document.getElementById('sheetName').value.trim() || '{DEFAULT_LIVE_SHEET}';
  const fastMode = document.getElementById('ldSpeedMode').value !== 'full';
  const sourceMode = overrideSource || document.getElementById('ldSourceMode').value || 'favorites';
  if (overrideSource && document.getElementById('ldSourceMode')) {{
    document.getElementById('ldSourceMode').value = overrideSource;
  }}
  const autoPush = document.getElementById('ldAutoPush').checked;
  const useGemini = document.getElementById('ldUseGemini') ? document.getElementById('ldUseGemini').checked : true;
  const r = await apiFetch('api/ldplayer/collect', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ max_matches: maxM, sheet_name: sheet, auto_push: autoPush, fast_mode: fastMode, resume: !!resume, source_mode: sourceMode, use_gemini: useGemini }})
  }});
  const d = await r.json();
  if (!d.ok) {{
    alert(d.error || `Không thể bắt đầu thu thập trên ${{DEVICE_NAME}}`);
  }}
  await pollLdplayerJob();
}}

async function stopLdplayerCollect() {{
  await apiFetch('api/ldplayer/stop', {{ method: 'POST' }});
  await pollLdplayerJob();
}}

async function analyzeLdplayerFolder() {{
  const folder = document.getElementById('ldFolder').value.trim();
  const matchName = document.getElementById('ldFolderMatch').value.trim();
  const sheet = document.getElementById('sheetName').value.trim() || '{DEFAULT_LIVE_SHEET}';
  const st = document.getElementById('ldStatus');
  st.className = 'status';
  st.textContent = '⏳ Đang phân tích ảnh trong thư mục bằng Gemini Vision...';
  const r = await apiFetch('api/ldplayer/analyze-folder', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ folder_path: folder, match_name: matchName, sheet_name: sheet, auto_push: true }})
  }});
  const d = await r.json();
  if (d.ok) {{
    renderLdRows(d.rows || []);
    st.className = 'status ok';
    st.textContent = `✅ Đã đọc xong thư mục ảnh (${{(d.rows || []).length}} trận)!` + (d.response ? ` | Sheet: ${{d.response}}` : '');
  }} else {{
    st.className = 'status err';
    st.textContent = '⚠️ ' + (d.error || 'Không đọc được thư mục ảnh');
  }}
}}

async function pushLdplayerSheet() {{
  if (!ldRows.length) return;
  const sheet = document.getElementById('sheetName').value.trim() || '{DEFAULT_LIVE_SHEET}';
  const r = await apiFetch('api/ldplayer/push', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ sheet_name: sheet, rows: ldRows }})
  }});
  const d = await r.json();
  if (d.ok) {{
    await checkLdplayerStatus();
  }} else {{
    alert(d.error || 'Lỗi đẩy Google Sheet');
  }}
}}

async function copyLdplayerPrompt() {{
  if (!ldRows.length) {{ alert(`Chưa có dữ liệu trận Yêu thích từ ${{DEVICE_NAME}}.`); return; }}
  const r = await apiFetch('api/ldplayer/prompt-text', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ rows: ldRows }})
  }});
  const d = await r.json();
  if (d.text) {{
    await copyTextSafe(d.text, `Đã copy toàn bộ dữ kiện 7 tab từ ${{DEVICE_NAME}} để dán hỏi AI phân tích!`);
  }}
}}

init();
</script>
</body>
</html>"""


LATEST_STATE = _load_live_cache()
LDPLAYER_STATE = ldp.load_ldplayer_cache()
LDPLAYER_JOB = {"running": False, "stop": False, "progress": "", "error": ""}
LDPLAYER_LAST_ADB = ldp.check_ldplayer_status()


def _set_windows_keep_awake(active):
    """Prevent Windows from auto-sleeping while LDPlayer collection is running."""
    if os.name != "nt":
        return
    try:
        import ctypes
        # ES_CONTINUOUS (0x80000000) | ES_SYSTEM_REQUIRED (0x00000001) | ES_DISPLAY_REQUIRED (0x00000002)
        flags = 0x80000003 if active else 0x80000000
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def _run_ldplayer_collect_job(max_matches, sheet_name, auto_push, fast_mode=True, resume=False, source_mode="favorites", use_gemini=True):
    push_lock = threading.Lock()
    target_sheet = sheet_name or DEFAULT_LIVE_SHEET
    url = resolve_webapp_url()
    is_live_tab = source_mode == "live"
    existing_rows = list(LDPLAYER_STATE.get("rows") or []) if (resume and not is_live_tab) else []
    prior_count = len(existing_rows)
    live_quick = bool(is_live_tab and fast_mode)
    live_batch_rows = list(LATEST_STATE.get("rows") or []) if (resume or not is_live_tab) else []
    dev_lbl = "Android VPS (Redroid)" if ldp.IS_LINUX else "LDPlayer9"

    collector = ldp.LDPlayerAiScoreCollector(
        log_cb=lambda msg: LDPLAYER_JOB.__setitem__("progress", msg),
        stop_check=lambda: bool(LDPLAYER_JOB.get("stop")),
    )

    def _on_match_done(row, rows_so_far):
        nonlocal live_batch_rows
        with push_lock:
            if not is_live_tab:
                LDPLAYER_STATE["rows"] = rows_so_far
                LDPLAYER_STATE["sheet_name"] = target_sheet
                LDPLAYER_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if auto_push and url and rows_so_far:
                    try:
                        LDPLAYER_STATE["last_push"] = ldp.push_ldplayer_rows_to_sheet(url, target_sheet, rows_so_far)
                    except Exception as push_ex:
                        LDPLAYER_JOB["progress"] = f"Đã gom {len(rows_so_far)} trận (lỗi đẩy Sheet: {push_ex})"
                ldp.save_ldplayer_cache(LDPLAYER_STATE)

            ld_det = collector.live_details_by_match.get(row.get("Tran_Dau"))
            if ld_det:
                try:
                    _, parsed_live = normalize_aiscore_payload({"items": [ld_det]})
                    if parsed_live:
                        live_batch_rows = merge_unified_live_rows(live_batch_rows, parsed_live, "live_detail")
                        LATEST_STATE["rows"] = live_batch_rows
                        LATEST_STATE["sheet_name"] = target_sheet
                        LATEST_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        if auto_push and url and live_batch_rows:
                            LATEST_STATE["last_push"] = push_to_google_sheet(url, target_sheet, "replace_section", live_batch_rows)
                        _save_live_cache(LATEST_STATE)
                except Exception as live_ex:
                    LDPLAYER_JOB["progress"] = f"Đã gom trận Live {row.get('Tran_Dau')} (lỗi đẩy AISCORE_LIVE: {live_ex})"

    _set_windows_keep_awake(True)
    try:
        LDPLAYER_JOB["error"] = ""
        if is_live_tab:
            LDPLAYER_JOB["progress"] = f"Đang kết nối {dev_lbl} ADB để quét các trận Đang diễn ra (Trực tiếp)..."
        elif resume:
            LDPLAYER_JOB["progress"] = f"Đang kết nối {dev_lbl} ADB để tiếp tục quét (giữ nguyên {prior_count} trận đã gom)..."
        else:
            LDPLAYER_JOB["progress"] = f"Đang kết nối {dev_lbl} ADB..."

        rows = collector.collect_favorites(
            max_matches=max_matches,
            fast_mode=fast_mode,
            on_match_done=_on_match_done,
            existing_rows=existing_rows,
            source_mode=source_mode,
            live_quick=live_quick,
            use_gemini=use_gemini,
        )
        if not rows:
            LDPLAYER_JOB["error"] = (
                f"Hiện không có trận bóng đá nào Đang diễn ra (Live) trên {dev_lbl}."
                if is_live_tab
                else f"Không tìm thấy trận nào trong mục Yêu thích trên màn hình AiScore "
                f"(hãy chắc chắn bạn đã mở app AiScore trên {dev_lbl} và đánh sao ★ các trận cần thu thập)."
            )
            return

        added_count = max(0, len(rows) - prior_count)
        with push_lock:
            if not is_live_tab:
                LDPLAYER_STATE["rows"] = rows
                LDPLAYER_STATE["sheet_name"] = target_sheet
                LDPLAYER_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if auto_push and url and (added_count > 0 or not resume):
                    LDPLAYER_JOB["progress"] = f"Đang chốt đẩy {len(rows)} trận Yêu thích vào {target_sheet}..."
                    LDPLAYER_STATE["last_push"] = ldp.push_ldplayer_rows_to_sheet(url, target_sheet, rows)
                ldp.save_ldplayer_cache(LDPLAYER_STATE)
        if is_live_tab:
            LDPLAYER_JOB["progress"] = f"Hoàn tất {len(rows)} trận Đang diễn ra → Đã đồng bộ Bảng Live & {target_sheet} (AISCORE_LIVE)."
        elif resume and added_count == 0:
            LDPLAYER_JOB["progress"] = f"Không có trận mới nào thêm — giữ nguyên {len(rows)} trận đã gom trước đó."
        elif resume:
            LDPLAYER_JOB["progress"] = f"Tiếp tục hoàn tất: +{added_count} trận mới (tổng {len(rows)} trận, đã đồng bộ {target_sheet})."
        else:
            LDPLAYER_JOB["progress"] = f"Hoàn tất {len(rows)} trận (đã đồng bộ {target_sheet})."
    except Exception as ex:
        LDPLAYER_JOB["error"] = str(ex)
    finally:
        _set_windows_keep_awake(False)
        LDPLAYER_JOB["running"] = False
        LDPLAYER_JOB["stop"] = False


class AiScoreUIHandler(BaseHTTPRequestHandler):
    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def _send_json(self, code, payload, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, code, html_text):
        body = html_text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        return json.loads(raw or "{}")

    def _effective_base_path(self):
        hdr_bp = self.headers.get("X-Forwarded-Prefix", "")
        return _norm_base_path(hdr_bp or SERVER_CONFIG.get("base_path") or "")

    def _route_parts(self):
        parsed = urlsplit(self.path)
        raw_path = parsed.path or "/"
        query = parsed.query or ""
        bp = self._effective_base_path()
        if bp:
            if raw_path == bp:
                return None, query, bp + "/"
            if raw_path.startswith(bp + "/"):
                raw_path = raw_path[len(bp):]
        return raw_path, query, ""

    def _is_authenticated(self):
        if trust_proxy_auth_enabled():
            return True
        pin = resolve_access_pin()
        if not pin:
            return True
        cookie_hdr = self.headers.get("Cookie", "")
        if not cookie_hdr:
            return False
        c = SimpleCookie()
        try:
            c.load(cookie_hdr)
        except Exception:
            return False
        morsel = c.get(SESSION_COOKIE_NAME)
        return bool(morsel and _verify_session_token(morsel.value, pin))

    def _cookie_path(self):
        bp = self._effective_base_path()
        return (bp + "/") if bp else "/"

    def log_message(self, format, *args):
        return

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        global LDPLAYER_LAST_ADB
        route_path, query, redirect_to = self._route_parts()
        if redirect_to:
            self.send_response(302)
            self.send_header("Location", redirect_to)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if route_path == "/api/auth/status":
            pin_enabled = bool(resolve_access_pin()) and not trust_proxy_auth_enabled()
            self._send_json(200, {
                "ok": True,
                "authenticated": self._is_authenticated(),
                "pin_enabled": pin_enabled,
                "trust_proxy_auth": trust_proxy_auth_enabled(),
            })
            return

        if route_path in ("/", "/index.html"):
            if not self._is_authenticated():
                self._send_html(200, build_login_html(trading_url=SERVER_CONFIG.get("trading_url") or ""))
                return
            self._send_html(200, build_ui_html())
            return

        if not self._is_authenticated():
            self._send_json(401, {"ok": False, "auth_required": True, "error": "Cần đăng nhập mã PIN để truy cập."})
            return

        if route_path == "/api/status":
            url = resolve_webapp_url()
            self._send_json(200, {
                "has_webapp_url": bool(url),
                "masked_url": mask_url(url),
                "platform": "linux_redroid" if ldp.IS_LINUX else "windows_ldplayer",
                "base_path": self._effective_base_path(),
                "trading_url": SERVER_CONFIG.get("trading_url") or "",
                "screen_url": SERVER_CONFIG.get("screen_url") or "",
            })
            return
        if route_path == "/api/latest":
            self._send_json(200, LATEST_STATE)
            return
        if route_path == "/api/ldplayer/status":
            if "fast=1" not in query:
                LDPLAYER_LAST_ADB = ldp.check_ldplayer_status()
            else:
                LDPLAYER_LAST_ADB["has_gemini_key"] = bool(ldp.resolve_gemini_api_key())
                LDPLAYER_LAST_ADB["masked_gemini_key"] = ldp.mask_secret(ldp.resolve_gemini_api_key())
            payload = dict(LDPLAYER_LAST_ADB)
            payload.update({
                "job": dict(LDPLAYER_JOB),
                "rows": LDPLAYER_STATE.get("rows", []),
                "updated_at": LDPLAYER_STATE.get("updated_at", ""),
                "last_push": LDPLAYER_STATE.get("last_push", ""),
                "sheet_name": LDPLAYER_STATE.get("sheet_name", DEFAULT_LIVE_SHEET),
            })
            self._send_json(200, payload)
            return
        self.send_error(404)

    def _merge_and_save(self, kind, new_rows, sheet_name, auto_push=False):
        merged = merge_unified_live_rows(LATEST_STATE.get("rows"), new_rows, kind)
        resp_text = ""
        pushed = False
        url = resolve_webapp_url()
        if auto_push and url and merged:
            resp_text = push_to_google_sheet(url, sheet_name, "replace_section", merged)
            pushed = True
        LATEST_STATE["rows"] = merged
        LATEST_STATE["sheet_name"] = sheet_name
        LATEST_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if resp_text:
            LATEST_STATE["last_push"] = resp_text
        _save_live_cache(LATEST_STATE)
        return merged, pushed, resp_text

    def do_POST(self):
        try:
            route_path, _, redirect_to = self._route_parts()
            if redirect_to:
                self._send_json(404, {"ok": False, "error": "Invalid endpoint"})
                return

            if route_path == "/api/auth/login":
                data = self._read_json()
                given = str(data.get("pin", "")).strip()
                pin = resolve_access_pin()
                if not pin or trust_proxy_auth_enabled():
                    self._send_json(200, {"ok": True})
                    return
                if not hmac.compare_digest(given, pin):
                    self._send_json(401, {"ok": False, "error": "Mã PIN không đúng."})
                    return
                tok = _make_session_token(pin)
                cookie_val = f"{SESSION_COOKIE_NAME}={tok}; Path={self._cookie_path()}; Max-Age={SESSION_TTL_SECONDS}; HttpOnly; SameSite=Lax"
                self._send_json(200, {"ok": True}, extra_headers=[("Set-Cookie", cookie_val)])
                return

            if route_path == "/api/auth/logout":
                cookie_val = f"{SESSION_COOKIE_NAME}=; Path={self._cookie_path()}; Max-Age=0; HttpOnly; SameSite=Lax"
                self._send_json(200, {"ok": True}, extra_headers=[("Set-Cookie", cookie_val)])
                return

            if not self._is_authenticated():
                self._send_json(401, {"ok": False, "auth_required": True, "error": "Cần đăng nhập mã PIN để truy cập."})
                return

            if route_path == "/api/save-url":
                data = self._read_json()
                url = str(data.get("webapp_url", "")).strip()
                if not url.startswith("https://"):
                    self._send_json(400, {"ok": False, "error": "WEBAPP_URL phải bắt đầu bằng https://"})
                    return
                save_webapp_url(url)
                self._send_json(200, {"ok": True, "masked_url": mask_url(url)})
                return

            if route_path == "/api/ingest":
                data = self._read_json()
                kind, rows = normalize_aiscore_payload(data)
                if not rows:
                    self._send_json(400, {"ok": False, "error": "Không tìm thấy trận đang diễn ra hợp lệ."})
                    return
                sheet_name = str(data.get("sheet_name") or DEFAULT_LIVE_SHEET).strip()
                auto_push = bool(data.get("auto_push", True))
                merged, pushed, resp_text = self._merge_and_save(kind, rows, sheet_name, auto_push=auto_push)
                self._send_json(200, {
                    "ok": True,
                    "kind": kind,
                    "count": len(merged),
                    "pushed": pushed,
                    "sheet_name": sheet_name,
                    "response": resp_text,
                })
                return

            if route_path == "/api/parse-clipboard":
                raw = read_clipboard_text()
                kind, rows = normalize_aiscore_payload(raw)
                if not rows:
                    self._send_json(200, {"ok": False, "rows": [], "raw_preview": raw[:8000]})
                    return
                merged, _, _ = self._merge_and_save(kind, rows, LATEST_STATE.get("sheet_name") or DEFAULT_LIVE_SHEET, auto_push=False)
                self._send_json(200, {"ok": True, "kind": kind, "rows": merged, "raw_preview": raw[:8000]})
                return

            if route_path == "/api/parse":
                data = self._read_json()
                kind, rows = normalize_aiscore_payload(data.get("raw_content", ""))
                if not rows:
                    self._send_json(200, {"ok": False, "rows": []})
                    return
                merged, _, _ = self._merge_and_save(kind, rows, LATEST_STATE.get("sheet_name") or DEFAULT_LIVE_SHEET, auto_push=False)
                self._send_json(200, {"ok": True, "kind": kind, "rows": merged})
                return

            if route_path == "/api/summary-text":
                data = self._read_json()
                rows = data.get("rows") or LATEST_STATE.get("rows") or []
                self._send_json(200, {"ok": True, "text": format_live_summary_text(rows)})
                return

            if route_path == "/api/analyze-corner":
                data = self._read_json()
                if isinstance(data.get("row"), dict):
                    params = _row_to_v2_params(data["row"])
                else:
                    params = dict(data.get("params") or data)
                analysis = phan_tich_goc_v2(params)
                self._send_json(200, {"ok": True, "params": params, "analysis": analysis})
                return

            if route_path == "/api/push":
                data = self._read_json()
                url = resolve_webapp_url()
                if not url:
                    self._send_json(400, {"ok": False, "error": "Chưa lưu WEBAPP_URL ở mục Cấu hình WEBAPP_URL."})
                    return
                rows = data.get("rows") or LATEST_STATE.get("rows") or []
                sheet_name = str(data.get("sheet_name") or DEFAULT_LIVE_SHEET).strip()
                resp_text = push_to_google_sheet(url, sheet_name, "replace_section", rows)
                LATEST_STATE["rows"] = rows
                LATEST_STATE["sheet_name"] = sheet_name
                LATEST_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                LATEST_STATE["last_push"] = resp_text
                _save_live_cache(LATEST_STATE)
                self._send_json(200, {"ok": True, "sheet_name": sheet_name, "response": resp_text})
                return

            if route_path == "/api/clear":
                LATEST_STATE["rows"] = []
                LATEST_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                LATEST_STATE["last_push"] = ""
                _save_live_cache(LATEST_STATE)
                self._send_json(200, {"ok": True})
                return

            if route_path == "/api/ldplayer/save-gemini-key":
                data = self._read_json()
                key = str(data.get("gemini_api_key", "")).strip()
                if not key:
                    self._send_json(400, {"ok": False, "error": "Vui lòng nhập GEMINI_API_KEY."})
                    return
                ldp.save_gemini_api_key(key)
                self._send_json(200, {"ok": True, "masked_gemini_key": ldp.mask_secret(key)})
                return

            if route_path == "/api/ldplayer/collect":
                if LDPLAYER_JOB.get("running"):
                    self._send_json(400, {"ok": False, "error": "Đang chạy thu thập trên thiết bị Android."})
                    return
                data = self._read_json()
                max_m = max(1, min(50, int(data.get("max_matches") or 8)))
                sheet_name = str(data.get("sheet_name") or DEFAULT_LIVE_SHEET).strip()
                auto_push = bool(data.get("auto_push", True))
                fast_mode = bool(data.get("fast_mode", True))
                resume = bool(data.get("resume", False))
                source_mode = str(data.get("source_mode") or "favorites").strip()
                use_gemini = bool(data.get("use_gemini", True))
                LDPLAYER_JOB["running"] = True
                LDPLAYER_JOB["stop"] = False
                LDPLAYER_JOB["error"] = ""
                LDPLAYER_JOB["progress"] = "Đang khởi tạo tiếp tục quét..." if resume else "Đang khởi tạo..."
                threading.Thread(
                    target=_run_ldplayer_collect_job,
                    args=(max_m, sheet_name, auto_push, fast_mode, resume, source_mode, use_gemini),
                    daemon=True,
                ).start()
                self._send_json(200, {"ok": True})
                return

            if route_path == "/api/ldplayer/stop":
                LDPLAYER_JOB["stop"] = True
                self._send_json(200, {"ok": True})
                return

            if route_path == "/api/ldplayer/analyze-folder":
                data = self._read_json()
                folder_path = str(data.get("folder_path") or "").strip()
                match_name = str(data.get("match_name") or "").strip()
                sheet_name = str(data.get("sheet_name") or DEFAULT_LIVE_SHEET).strip()
                auto_push = bool(data.get("auto_push", True))
                row = ldp.analyze_screenshot_folder(folder_path, match_name=match_name)
                rows = list(LDPLAYER_STATE.get("rows") or [])
                rows = [r for r in rows if r.get("Tran_Dau") != row.get("Tran_Dau")] + [row]
                LDPLAYER_STATE["rows"] = rows
                LDPLAYER_STATE["sheet_name"] = sheet_name
                LDPLAYER_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                resp_text = ""
                url = resolve_webapp_url()
                if auto_push and url:
                    resp_text = ldp.push_ldplayer_rows_to_sheet(url, sheet_name, rows)
                    LDPLAYER_STATE["last_push"] = resp_text
                ldp.save_ldplayer_cache(LDPLAYER_STATE)
                self._send_json(200, {"ok": True, "rows": rows, "response": resp_text})
                return

            if route_path == "/api/ldplayer/push":
                data = self._read_json()
                url = resolve_webapp_url()
                if not url:
                    self._send_json(400, {"ok": False, "error": "Chưa lưu WEBAPP_URL ở mục Cấu hình WEBAPP_URL."})
                    return
                rows = data.get("rows") or LDPLAYER_STATE.get("rows") or []
                sheet_name = str(data.get("sheet_name") or DEFAULT_LIVE_SHEET).strip()
                resp_text = ldp.push_ldplayer_rows_to_sheet(url, sheet_name, rows)
                LDPLAYER_STATE["rows"] = rows
                LDPLAYER_STATE["sheet_name"] = sheet_name
                LDPLAYER_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                LDPLAYER_STATE["last_push"] = resp_text
                ldp.save_ldplayer_cache(LDPLAYER_STATE)
                self._send_json(200, {"ok": True, "sheet_name": sheet_name, "response": resp_text})
                return

            if route_path == "/api/ldplayer/prompt-text":
                data = self._read_json()
                rows = data.get("rows") or LDPLAYER_STATE.get("rows") or []
                self._send_json(200, {"ok": True, "text": ldp.format_ldplayer_ai_prompt(rows)})
                return

            self.send_error(404)
        except Exception as ex:
            self._send_json(500, {"ok": False, "error": str(ex)})


class AiScoreHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"


def start_ui_server(port=8765, open_browser=True, host="127.0.0.1", base_path="", trading_url="", screen_url=""):
    if base_path:
        SERVER_CONFIG["base_path"] = _norm_base_path(base_path)
    if trading_url:
        SERVER_CONFIG["trading_url"] = trading_url.strip()
    if screen_url:
        SERVER_CONFIG["screen_url"] = screen_url.strip()
    bp = SERVER_CONFIG.get("base_path") or ""
    url = f"http://{host}:{port}{bp}/" if bp else f"http://{host}:{port}"
    try:
        server = AiScoreHTTPServer((host, port), AiScoreUIHandler)
    except OSError:
        print(f">>> Công cụ đã đang chạy sẵn tại: {url}")
        if open_browser:
            webbrowser.open(url)
        return
    print(f">>> Giao diện AiScore Live & Góc đang chạy tại: {url}")
    print(">>> Nhấn Ctrl+C trong cửa sổ này để tắt khi dùng xong.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n>>> Đã tắt công cụ.")
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(
        description="Thu thập CHỈ CÁC TRẬN ĐANG DIỄN RA (Live) & diễn biến soi Tài/Xỉu Góc lên Google Sheet."
    )
    parser.add_argument("--ui", action="store_true", help="Mở giao diện web cục bộ hoặc VPS.")
    parser.add_argument("--host", type=str, default=os.environ.get("AISCORE_HOST", "127.0.0.1"), help="Địa chỉ bind server --ui (mặc định: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=int(os.environ.get("AISCORE_PORT", "8765")), help="Cổng chạy giao diện --ui (mặc định: 8765).")
    parser.add_argument("--base-path", type=str, default=os.environ.get("AISCORE_BASE_PATH", ""), help="Tiền tố URL khi chạy sau Nginx (VD: /aiscore).")
    parser.add_argument("--trading-url", type=str, default=os.environ.get("AISCORE_TRADING_URL", ""), help="Link nút quay về Trading Desk (VD: /).")
    parser.add_argument("--screen-url", type=str, default=os.environ.get("AISCORE_SCREEN_URL", ""), help="Link mở màn hình Android Redroid trên web (VD: /aiscore/screen/).")
    parser.add_argument("--no-browser", action="store_true", help="Không tự mở trình duyệt khi chạy --ui.")
    parser.add_argument("--from-clipboard", action="store_true", help="Đọc dữ liệu JSON từ Clipboard.")
    parser.add_argument("--from-file", type=str, default="", help="Đọc dữ liệu JSON từ file.")
    parser.add_argument("--print-snippet", action="store_true", help="In đoạn JS snippet.")
    parser.add_argument("--webapp-url", type=str, default="", help="Google Apps Script WEBAPP_URL.")
    parser.add_argument("--save-url", action="store_true", help="Lưu --webapp-url vào webapp_url.txt.")
    parser.add_argument("--sheet", type=str, default=DEFAULT_LIVE_SHEET, help="Tên tab Google Sheet đích.")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ hiển thị kết quả phân tích.")
    args = parser.parse_args()

    if args.save_url and args.webapp_url.strip():
        save_webapp_url(args.webapp_url)
        print(f"Đã lưu WEBAPP_URL vào {WEBAPP_FILE}")

    if args.ui:
        start_ui_server(
            port=args.port,
            open_browser=not args.no_browser,
            host=args.host,
            base_path=args.base_path,
            trading_url=args.trading_url,
            screen_url=args.screen_url,
        )
        return

    if args.print_snippet or (not args.from_clipboard and not args.from_file):
        print(AISCORE_CONSOLE_SNIPPET)
        return

    if args.from_file:
        with open(args.from_file, "r", encoding="utf-8") as f:
            raw_content = f.read()
    else:
        raw_content = read_clipboard_text()

    kind, rows = normalize_aiscore_payload(raw_content)
    if not rows:
        print("Không tìm thấy trận đang diễn ra hợp lệ.")
        sys.exit(1)

    merged = merge_unified_live_rows(LATEST_STATE.get("rows"), rows, kind)
    print(f">>> Đã gộp {len(merged)} trận Live ({kind}).")
    if args.dry_run:
        print(json.dumps(merged[:5], ensure_ascii=False, indent=2))
        return

    webapp_url = resolve_webapp_url(args.webapp_url)
    if not webapp_url:
        print("Chưa có WEBAPP_URL.")
        sys.exit(1)

    resp_text = push_to_google_sheet(webapp_url, args.sheet, "replace_section", merged)
    LATEST_STATE["rows"] = merged
    LATEST_STATE["sheet_name"] = args.sheet
    LATEST_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    LATEST_STATE["last_push"] = resp_text
    _save_live_cache(LATEST_STATE)
    print(f"Đồng bộ Google Sheet ({args.sheet}): {resp_text}")


if __name__ == "__main__":
    main()
