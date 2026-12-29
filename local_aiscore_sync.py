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
from datetime import datetime, timedelta, timezone

VN_TZ = timezone(timedelta(hours=7))


def _now_vn(fmt="%Y-%m-%d %H:%M:%S"):
    return datetime.now(VN_TZ).strftime(fmt)
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlsplit
import requests
import ldplayer_aiscore_sync as ldp
import football_predictor_bot as fbot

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
    pin_active = bool(resolve_access_pin()) and not trust_proxy_auth_enabled()

    header_links = []
    if trading_url:
        safe_tu = trading_url.replace('"', "&quot;")
        header_links.append(f'<a class="nav-btn nav-trading" href="{safe_tu}">← Trading Desk</a>')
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
  <title>AiScore Live &amp; Bot Dự Đoán League-DNA (VPS Local)</title>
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
    th {{ color:var(--blue); position:sticky; top:0; background:#0b1220; z-index:2; }}
    .table-box {{ max-height:420px; max-width:100%; overflow:auto; -webkit-overflow-scrolling:touch; border:1px solid var(--border); border-radius:8px; scrollbar-width:thin; scrollbar-color:#475569 #0b1220; }}
    .table-box table {{ margin-top:0; }}
    .table-box::-webkit-scrollbar {{ width:8px; height:8px; }}
    .table-box::-webkit-scrollbar-track {{ background:#0b1220; border-radius:8px; }}
    .table-box::-webkit-scrollbar-thumb {{ background:#475569; border-radius:8px; }}
    .table-box::-webkit-scrollbar-thumb:hover {{ background:#64748b; }}
    code {{ background:#0b1220; padding:2px 6px; border-radius:4px; color:#cbd5e1; }}
    .calc-grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(160px,1fr)); gap:10px; margin-top:10px; }}
    .field label {{ display:block; font-size:11.5px; color:var(--muted); margin-bottom:4px; font-weight:600; }}
    .field input, .field select {{
      width:100%; background:#0b1220; color:var(--text); border:1px solid var(--border);
      border-radius:7px; padding:7px 9px; font-size:13px;
    }}
    .badge {{ display:inline-block; padding:3px 8px; border-radius:999px; font-size:11.5px; font-weight:700; }}
    .ai-chip {{ display:inline-flex; align-items:center; gap:2px; padding:1px 6px; border-radius:999px; font-size:11px; font-weight:700; font-family:ui-monospace,Consolas,monospace; white-space:nowrap; border:1px solid transparent; cursor:help; line-height:1.45; }}
    .ai-chip sup {{ font-size:9px; line-height:1; opacity:0.95; margin-left:1px; }}
    .ai-he {{ background:rgba(245,158,11,0.16); color:#fcd34d; border-color:rgba(245,158,11,0.45); }}
    .ai-h4 {{ background:rgba(139,92,246,0.18); color:#c4b5fd; border-color:rgba(139,92,246,0.45); }}
    .ai-38 {{ background:rgba(56,189,248,0.15); color:#38bdf8; border-color:rgba(56,189,248,0.42); }}
    .ai-36 {{ background:rgba(34,211,238,0.14); color:#22d3ee; border-color:rgba(34,211,238,0.40); }}
    .ai-35 {{ background:rgba(16,185,129,0.15); color:#34d399; border-color:rgba(16,185,129,0.42); }}
    .ai-lite {{ background:rgba(148,163,184,0.14); color:#cbd5e1; border-color:rgba(148,163,184,0.35); }}
    .ai-static {{ background:rgba(100,116,139,0.14); color:#94a3b8; border-color:rgba(100,116,139,0.32); }}
    .ai-legend {{ display:flex; flex-wrap:wrap; gap:6px 10px; align-items:center; margin-top:6px; font-size:11px; color:#94a3b8; }}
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
    .stepper {{ display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:10px; }}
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
    .pick-grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(320px,1fr)); gap:12px; margin-top:12px; }}
    .pick-card {{ background:#0b1220; border:1px solid var(--border); border-radius:10px; padding:13px; display:flex; flex-direction:column; gap:6px; }}
    .pick-card.bet {{ border-color:#16a34a; }}
    .pick-card.watch {{ border-color:#f59e0b; }}
    .pick-title {{ font-size:14.5px; font-weight:800; color:#f8fafc; }}
    .pick-meta {{ font-size:12px; color:var(--muted); }}
    .pick-line {{ font-size:13px; color:#cbd5e1; line-height:1.45; }}
    .pick-actions {{ margin-top:6px; padding-top:8px; border-top:1px dashed #1e293b; display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; }}
    .pick-actions .watch-hint {{ font-size:11.5px; color:var(--muted); }}
    .mobile-watch-action {{ display:none; }}
    #ldPreviewBox th {{ position:relative; user-select:none; padding-right:14px; }}
    .col-resizer {{ position:absolute; top:0; right:0; width:7px; height:100%; cursor:col-resize; z-index:3; }}
    .col-resizer:hover, .col-resizer.resizing {{ background:rgba(56,189,248,0.55); }}
    #ldPreviewBox td.ld-cell {{ max-width:280px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; cursor:pointer; vertical-align:top; transition:background .12s ease; }}
    #ldPreviewBox td.ld-cell:hover {{ background:rgba(56,189,248,0.08); }}
    #ldPreviewBox td.ld-cell.ld-expanded {{ white-space:normal !important; word-break:break-word; overflow:visible !important; text-overflow:clip !important; max-width:560px !important; min-width:260px; background:rgba(56,189,248,0.12); box-shadow:inset 0 0 0 1px rgba(56,189,248,0.45); }}
    @media (max-width:720px) {{
      body {{ padding:10px 10px 26px; }}
      .wrap {{ gap:10px; }}
      .card {{ padding:13px; border-radius:10px; }}
      h1 {{ font-size:17px; }}
      h2 {{ font-size:14.5px; }}
      .stepper {{ grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; }}
      .step-tab:last-child {{ grid-column:1 / -1; }}
      .step-tab {{ padding:9px 10px; }}
      .step-name {{ font-size:13px; }}
      input[type=text], input[type=number], textarea, select, .field input, .field select, .ctrl-select {{ font-size:16px !important; }}
      button, .bm-btn, .nav-btn {{ min-height:40px; padding:9px 12px; font-size:13.5px; }}
      .ctrl-select {{ width:100%; }}
      .pick-grid {{ grid-template-columns:1fr; }}
      .mobile-watch-action {{ display:block; margin-top:6px; }}
      .pick-actions {{ flex-direction:column; align-items:stretch; }}
      .pick-actions button {{ width:100%; }}
    }}
  </style>
</head>
<body>
<div class="wrap">
  <div class="card" style="padding:14px 18px;">
    <div class="row" style="justify-content:space-between;align-items:center;">
      <div style="min-width:220px;flex:1;">
        <h1 style="margin-bottom:3px;">⚽ AiScore &amp; Bot Dự Đoán League-DNA ({device_name})</h1>
        <p style="margin:0;">Thu thập App AiScore → Kho ADN Đội Bóng → Bot Dự Đoán &amp; Gửi Telegram</p>
      </div>
      <div class="row" style="gap:8px;">
        {header_links_html}
        <span class="badge b-gold" id="hdrSheetBadge">Lưu trữ: VPS Local (SQLite + XML)</span>
      </div>
    </div>
  </div>

  <div class="stepper" role="tablist" aria-label="Các mục chức năng">
    <button type="button" class="step-tab" id="stepBtn2" onclick="switchStep(2)">
      <div class="step-top"><span class="step-num">{tab5_kicker}</span><span class="step-pill" id="stepPill5">ADB</span></div>
      <div class="step-name">{tab5_title}</div>
    </button>
    <button type="button" class="step-tab" id="stepBtn3" onclick="switchStep(3)">
      <div class="step-top"><span class="step-num">Bot Dự Đoán</span><span class="step-pill" id="stepPillBot">ADN + TG</span></div>
      <div class="step-name">🤖 Bot League-DNA &amp; Telegram</div>
    </button>
    <button type="button" class="step-tab" id="stepBtn4" onclick="switchStep(4)">
      <div class="step-top"><span class="step-num">Hiệu suất</span><span class="step-pill" id="stepPillPerf">Winrate</span></div>
      <div class="step-name">📊 Tổng hợp Hiệu suất Bot</div>
    </button>
    <button type="button" class="step-tab" id="stepBtn5" onclick="switchStep(5)">
      <div class="step-top"><span class="step-num">Kho ADN</span><span class="step-pill" id="stepPillDna">SQLite</span></div>
      <div class="step-name">🧬 Tổng hợp &amp; Sửa ADN</div>
    </button>
  </div>

  <div id="globalJobBanner" class="global-job"></div>

  <div class="card step-panel" id="stepPanel2">
    <h2>Thu thập Trận Sắp Đá (35p), Đang Diễn Ra &amp; Yêu Thích từ {device_name}</h2>
    <p>Mở app AiScore trên {device_name} → chọn quét <b>Trận sắp đá trong 35 phút tới</b> (tự động lấy đội hình, kèo mở/live, H2H, lưu cục bộ trên VPS (JSON + XML) &amp; đẩy thẳng sang Bot dự đoán), <b>Trực tiếp (Đang diễn ra)</b> hoặc <b>Yêu thích</b>.</p>
    <div class="row" style="margin-bottom:10px;">
      <button id="ldCollectBtn" onclick="startLdplayerCollect(false)">📱 Thu thập từ đầu</button>
      <button class="blue" id="ldResumeBtn" onclick="startLdplayerCollect(true)" disabled>▶️ Tiếp tục quét</button>
      <button class="danger" id="ldStopBtn" onclick="stopLdplayerCollect()" disabled>⏹️ Dừng quét</button>
      <button class="sec" onclick="copyLdplayerPrompt()">📋 Copy Dữ Kiện Hỏi AI</button>
      <label style="display:inline-flex;align-items:center;gap:6px;font-size:12.5px;color:#cbd5e1;cursor:pointer;padding:6px 10px;border:1px solid var(--border);border-radius:8px;background:#0f172a;" title="Bật: auto 35p sẽ bỏ qua ngay từ bước mở/quét XML trên App Android với các trận bạn đã quét tay &amp; Bot đã chốt (tiết kiệm ~35-45s/trận + token AI). Tắt: auto 35p sẽ quét lại XML các trận bạn từng quét sớm.">
        <input type="checkbox" id="botSkipScannedPrematch" checked onchange="saveBotConfig(true)" style="width:15px;height:15px;accent-color:#22c55e;cursor:pointer;" />
        ⏭️ Bỏ qua quét XML trận đã quét/chốt (auto 35p)
      </label>
    </div>
    <div id="ldStatus" class="status">Đang kiểm tra trạng thái {device_name}...</div>
    <div style="margin-top:12px;padding:12px;background:#0b1220;border:1px solid var(--border);border-radius:10px;">
      <div class="row" style="justify-content:space-between;margin-bottom:8px;">
        <div style="font-size:13.5px;font-weight:700;color:var(--blue);">📋 Danh sách trận trên AiScore — Tích chọn trận cần quét &amp; đưa cho Bot phân tích</div>
        <div class="row" style="gap:6px;">
          <button class="blue" id="mpRefreshBtn" onclick="refreshMatchPicker()">🔄 Tải DS trận từ AiScore</button>
          <select id="mpFilter" class="ctrl-select" style="width:auto;" onchange="renderMatchPicker()">
            <option value="live" selected>🔴 Đang diễn ra (Live)</option>
            <option value="2h">⏰ Sắp diễn ra (2 giờ tới)</option>
            <option value="4h">⏰ Sắp diễn ra (4 giờ tới)</option>
            <option value="6h">⏰ Sắp diễn ra (6 giờ tới)</option>
            <option value="12h">⏰ Sắp diễn ra (12 giờ tới)</option>
          </select>
          <button class="sec" onclick="mpSelectAll(true)">☑️ Chọn hết</button>
          <button class="sec" onclick="mpSelectAll(false)">☐ Bỏ chọn</button>
          <button id="mpScanBtn" onclick="scanSelectedMatches()" disabled>🚀 Quét (0) trận đã tích</button>
        </div>
      </div>
      <div id="mpStatus" class="status" style="margin-top:0;margin-bottom:8px;">Bấm "🔄 Tải DS trận từ AiScore" để lấy danh sách theo giờ Việt Nam (UTC+7), sau đó tích chọn các trận bạn muốn quét &amp; chuyển Bot phân tích.</div>
      <div id="mpTableBox" class="table-box" style="display:none;max-height:300px;">
        <table>
          <thead>
            <tr>
              <th style="width:36px;">Chọn</th><th>Trạng thái / Giờ VN</th><th>Trận đấu</th><th>Giải đấu</th><th>Tỷ số / Kèo</th>
            </tr>
          </thead>
          <tbody id="mpBody"></tbody>
        </table>
      </div>
    </div>
    <div id="ldPreviewBar" class="row" style="display:none;justify-content:space-between;align-items:center;margin-top:10px;gap:8px;flex-wrap:wrap;">
      <div style="font-size:12px;color:var(--muted);">💡 Kích vào ô để mở/thu gọn · Kéo mép phải tên cột để giãn rộng (double-click mép để mở hết cột)</div>
      <button type="button" class="sec" id="ldExpandAllBtn" style="padding:4px 9px;font-size:11.5px;" onclick="toggleExpandAllLdCells()">⤢ Mở rộng tất cả ô</button>
    </div>
    <div id="ldPreviewBox" class="table-box" style="display:none;margin-top:6px;">
      <table>
        <thead id="ldPreviewHead"></thead>
        <tbody id="ldPreviewBody"></tbody>
      </table>
    </div>
  </div>

  <div class="card step-panel" id="stepPanel3">
    <h2>🤖 Bot Dự Đoán Bóng Đá League-DNA &amp; Tích Lũy ADN Tự Động</h2>
    <p>Lưu trữ bền vững <b>Kho ADN Đội Bóng</b> (SQLite cục bộ trên VPS), tự động quét toàn bộ trận trước 35 phút trên AiScore, chấm kèo tối ưu gửi <b>Telegram riêng (@bongdalocal_bot) 24/7</b>, và tự đối soát kết quả trận đã kết thúc để <b>tích lũy ADN 4 chiều</b> sau mỗi trận.</p>
    <div class="row" style="margin-bottom:10px;">
      <button id="botPrematchBtn" onclick="runPrematch45mNow()">⏰ Quét Trận Trước 35p &amp; Chốt Kèo Ngay</button>
      <button class="blue" id="botAnalyzeCollectedBtn" onclick="analyzeCollectedMatches(false)" disabled>🤖 Chốt Kèo Trận Đã Thu Thập</button>
      <button class="warn" id="botTgBtn" onclick="sendBotTelegram()" disabled>✈️ Gửi Lại TG</button>
      <button class="sec" onclick="copyBotReport()">📋 Copy Báo Cáo</button>
    </div>
    <div class="row" style="margin-bottom:8px;padding:10px;background:#0b1220;border:1px solid var(--border);border-radius:9px;">
      <select id="botMinScore" class="ctrl-select" style="width:auto;" onchange="saveBotConfig(true)" title="Ngưỡng gửi Telegram cho kèo Tài/Xỉu bàn thắng (O/U)">
        <option value="7.0">⚽ TG O/U ≥ 7.0</option>
        <option value="7.6">⚽ TG O/U ≥ 7.6</option>
        <option value="8.0" selected>⚽ TG O/U ≥ 8.0</option>
        <option value="8.5">⚽ TG O/U ≥ 8.5</option>
        <option value="99.0">⚽ TG O/U: Tắt</option>
      </select>
      <select id="botMinScoreAh" class="ctrl-select" style="width:auto;" onchange="saveBotConfig(true)" title="Ngưỡng gửi Telegram cho kèo Handicap (Châu Á) &amp; 1X2 / Khác">
        <option value="7.0">🎯 TG AH / 1X2 ≥ 7.0</option>
        <option value="7.6">🎯 TG AH / 1X2 ≥ 7.6</option>
        <option value="8.0">🎯 TG AH / 1X2 ≥ 8.0</option>
        <option value="8.5" selected>🎯 TG AH / 1X2 ≥ 8.5</option>
        <option value="99.0">🎯 TG AH / 1X2: Tắt</option>
      </select>
      <select id="botMinScoreLive" class="ctrl-select" style="width:auto;" onchange="saveBotConfig(true)" title="Ngưỡng điểm gửi Telegram &amp; tính vốn khi bấm nút 🔍 Quét lại trận WATCH_LIVE">
        <option value="7.0">🔴 TG Live ≥ 7.0</option>
        <option value="7.6" selected>🔴 TG Live ≥ 7.6</option>
        <option value="8.0">🔴 TG Live ≥ 8.0</option>
        <option value="8.5">🔴 TG Live ≥ 8.5</option>
        <option value="99.0">🔴 TG Live: Tắt</option>
      </select>
      <select id="botKeyTier" class="ctrl-select" style="width:auto;" onchange="onKeyTierChange(true)" title="Chọn dùng Key Free ($0) hoặc Key Paid (ổn định giờ cao điểm, có khóa cứng $9.50 hoặc 24/7 không giới hạn)">
        <option value="free">🆓 Key: Free ($0)</option>
        <option value="paid" selected>💳 Key: Paid (giới hạn $9.50)</option>
        <option value="paid_unlimited">🚀 Key: Paid 24/7 (không giới hạn)</option>
      </select>
      <select id="botPrimaryModel" class="ctrl-select" style="width:auto;" onchange="saveBotConfig(true)" title="Chọn model Gemini từ 3.5 Flash trở lên (kèm ước tính chi phí theo loại Key đã chọn)">
        <option value="gemini-3.5-flash">⚡ Gemini 3.5 Flash ($1.5/$9 · ~$0.04-0.11/lượt)</option>
        <option value="gemini-3.6-flash">⚡ Gemini 3.6 Flash ($1.5/$7.5 · ~$0.03-0.09/lượt)</option>
        <option value="gemini-3.8-flash">⚡ Gemini 3.8 Flash ($1.5/$7.5 · ~$0.03-0.09/lượt)</option>
        <option value="gemini-4-hydrogen">◈ Gemini 4 Hydrogen ($1.5/$7.5 · ~$0.03-0.09/lượt)</option>
        <option value="gemini-helium" selected>✦ Gemini Helium ($1.5/$7.5 · ~$0.04-0.10/lượt)</option>
      </select>
      <select id="botFallbackModel" class="ctrl-select" style="width:auto;" onchange="saveBotConfig(true)" title="Chuỗi model Free dự phòng khi Paid chạm trần / khung 00h-06h / lỗi tạm thời, hoặc khi model Free gặp lỗi">
        <option value="auto">🔄 Dự phòng Free: Tự động (3.5 → 3.8 → 3.6 → Hydrogen → Lite)</option>
        <option value="free_then_paid">🛡️ Free hết → Paid (chuyển sang Paid đúng model đang chọn)</option>
        <option value="gemini-3.5-flash">🔄 Ưu tiên Free: 3.5 Flash (lỗi → 3.8 / 3.6 / Hydrogen / Lite)</option>
        <option value="gemini-3.8-flash">🔄 Ưu tiên Free: 3.8 Flash (lỗi → 3.5 / 3.6 / Hydrogen / Lite)</option>
        <option value="gemini-3.6-flash">🔄 Ưu tiên Free: 3.6 Flash (lỗi → 3.5 / 3.8 / Hydrogen / Lite)</option>
        <option value="gemini-4-hydrogen">🔄 Ưu tiên Free: 4 Hydrogen (lỗi → 3.5 / 3.8 / 3.6 / Lite)</option>
        <option value="gemini-3.5-flash-lite">🔄 Ưu tiên Free: 3.5 Flash-Lite (lỗi → 3.1 Lite)</option>
        <option value="gemini-3.1-flash-lite">🔄 Ưu tiên Free: 3.1 Flash-Lite (ổn định nhất)</option>
      </select>
      <button class="sec" onclick="saveBotConfig()">💾 Lưu Cấu Hình Bot</button>
    </div>
    <div id="botMetaStatus" class="status">Đang kiểm tra kho ADN &amp; kết nối Telegram...</div>
    <div id="botBudgetStatus" class="status" style="display:none;margin-top:6px;"></div>
    <div id="botGradeStatus" class="status" style="display:none;"></div>
    <div style="margin-top:10px;padding:12px;background:#0b1220;border:1px solid var(--border);border-radius:10px;">
      <div class="row" style="justify-content:space-between;margin-bottom:8px;">
        <div style="font-size:13.5px;font-weight:700;color:var(--blue);">👥 Phân quyền tài khoản nhận Telegram (Bóng Đá vs Trading Desk)</div>
        <div class="row" style="gap:6px;">
          <a class="nav-btn nav-trading" href="https://t.me/bongdalocal_bot" target="_blank" rel="noopener" style="font-size:12px;padding:5px 10px;">✈️ Bot Bóng Đá: @bongdalocal_bot</a>
          <a class="nav-btn nav-trading" href="/" style="font-size:12px;padding:5px 10px;">⚙️ Chỉnh mảng Trading Desk</a>
        </div>
      </div>
      <div style="font-size:12px;color:var(--muted);margin-bottom:8px;">Mỗi tài khoản muốn nhận tin bóng đá qua <b>@bongdalocal_bot</b> cần mở link bot bấm <b>Start</b> 1 lần. Tích chọn bên dưới để bật/tắt riêng mảng Bóng Đá (độc lập hoàn toàn với Trading Desk).</div>
      <div class="table-box" style="max-height:220px;">
        <table>
          <thead>
            <tr>
              <th>Tài khoản</th><th>Ghi chú</th><th>Chat ID</th><th>Mảng Trading Desk</th><th>Mảng Bóng Đá (@bongdalocal_bot)</th><th></th>
            </tr>
          </thead>
          <tbody id="tgRecipBody"></tbody>
        </table>
      </div>
      <div class="row" style="margin-top:8px;gap:8px;">
        <input id="tgAddLabel" type="text" style="width:180px;max-width:100%;" placeholder="Tên gợi nhớ (VD: Anh Minh)" />
        <input id="tgAddChatId" type="text" style="width:180px;max-width:100%;" placeholder="Chat ID Telegram..." />
        <button class="sec" onclick="addFootballTgUser()">➕ Thêm người chỉ nhận Bóng Đá</button>
      </div>
    </div>
    <div id="botSummaryBox" class="status ok" style="display:none;"></div>
    <div id="liveWatchStatus" class="status" style="display:none;margin:8px 0;"></div>
    <div id="botPicksGrid" class="pick-grid"></div>
    <details id="botHistoryDetails" style="display:none;margin-top:12px;" open>
      <summary id="botHistorySummary" style="cursor:pointer;color:var(--blue);font-size:13px;font-weight:700;">📊 Lịch sử kèo Bot đã chốt &amp; ADN tích lũy sau trận (SQLite)</summary>
      <div class="ai-legend">
        <span>Ký hiệu AI:</span>
        <span class="ai-chip ai-he" title="gemini-helium · Paid">✦ He</span>
        <span class="ai-chip ai-h4" title="gemini-4-hydrogen · Free">◈ H4</span>
        <span class="ai-chip ai-38" title="gemini-3.8-flash · Free">⚡3.8</span>
        <span class="ai-chip ai-36" title="gemini-3.6-flash · Free">⚡3.6</span>
        <span class="ai-chip ai-35" title="gemini-3.5-flash · Free">⚡3.5</span>
        <span class="ai-chip ai-lite" title="gemini-flash-lite · Free">◦ L</span>
        <span class="ai-chip ai-static" title="Fallback tĩnh">⚙ Tĩnh</span>
        <span>· <code>⁺</code> Dynamic (di chuột vào nhãn để xem chi tiết)</span>
      </div>
      <div class="table-box" style="margin-top:6px;max-height:760px;">
        <table>
          <thead>
            <tr>
              <th>Ngày/Giờ</th><th>Trận đấu</th><th>Kèo chính</th><th>Odds</th><th>Điểm</th><th style="text-align:center;">AI</th><th>Tỷ số</th><th>Kết quả</th><th>PnL</th><th>ADN tích lũy sau trận</th>
            </tr>
          </thead>
          <tbody id="botPredBody"></tbody>
        </table>
      </div>
    </details>
    <details id="botRawDetails" style="display:none;margin-top:12px;">
      <summary style="cursor:pointer;color:var(--blue);font-size:13px;font-weight:700;">📄 Xem toàn văn báo cáo Bot Dự Đoán</summary>
      <pre id="botReportPre" class="report"></pre>
    </details>
  </div>

  <div class="card step-panel" id="stepPanel4">
    <div class="row" style="justify-content:space-between;margin-bottom:6px;">
      <h2 style="margin:0;">📊 Tổng hợp Hiệu suất Dự đoán Bot (SQLite)</h2>
      <div class="row" style="gap:8px;flex-wrap:wrap;">
        <button class="blue" onclick="pollBotStatus()">🔄 Làm mới thống kê</button>
        <button class="warn" onclick="toggleAiscoreWebPanel()">🌐 Đối chiếu từ aiscore.com</button>
        <button class="sec" id="botGradeBtn" title="Tự động chạy hằng ngày lúc 06:00 &amp; 18:00 (giờ VN), không gửi Telegram" onclick="runBotGrade()">📊 Chấm điểm trận FT ngay</button>
      </div>
    </div>
    <p>Phân tích chi tiết các kèo đã có kết quả thực tế (<code>WIN / HALF_WIN / LOSS / HALF_LOSS / PUSH</code>) theo <b>thang điểm tin cậy</b>, <b>loại kèo (Handicap / Tài Xỉu bàn thắng)</b> và <b>giải đấu</b> · ⏰ Tự động chấm điểm hằng ngày lúc <b>06:00</b> &amp; <b>18:00</b> (giờ VN, không gửi Telegram).</p>

    <div id="aiscoreWebPanel" style="display:none;margin:10px 0 14px;padding:12px;background:#0b1220;border:1px solid #f59e0b66;border-radius:10px;">
      <div class="row" style="justify-content:space-between;margin-bottom:6px;flex-wrap:wrap;gap:6px;">
        <div style="font-size:13.5px;font-weight:700;color:#fbbf24;">🌐 Đối chiếu &amp; Chấm kết quả từ aiscore.com (Ảnh chụp / Văn bản / Chấm tay)</div>
        <a href="https://www.aiscore.com/" target="_blank" style="color:#60a5fa;font-size:12px;text-decoration:none;">↗ Mở aiscore.com</a>
      </div>

      <div id="aiscoreImgDropZone" tabindex="0" style="margin-bottom:10px;padding:10px 12px;border:1.5px dashed #38bdf899;border-radius:8px;background:#0f172a;text-align:center;cursor:pointer;" onclick="document.getElementById('aiscoreWebImgInput').click()">
        <div style="font-size:12.5px;color:#7dd3fc;font-weight:600;">📸 Cách chuẩn nhất: Bấm chọn nhiều ảnh, kéo thả, hoặc bấm vào đây rồi <code>Ctrl+V</code> dán ảnh tab Finished</div>
        <div style="font-size:11.5px;color:var(--muted);margin-top:2px;">Gemini Vision tự đọc chính xác <b>FT + HT + Góc</b> (tự nén nhẹ ảnh dưới 250KB). <b>Không lưu ảnh lên ổ đĩa VPS</b> — xử lý trực tiếp trên RAM &amp; tự giải phóng ngay sau khi đọc.</div>
        <input type="file" id="aiscoreWebImgInput" accept="image/*" multiple style="display:none;" onchange="handleAiscoreImages(this.files)" />
      </div>
      <div id="aiscoreOcrStatus" class="status" style="display:none;margin-bottom:8px;"></div>

      <p style="margin:0 0 6px;font-size:12px;color:var(--muted);"><b>Hoặc dán text:</b> gõ gọn từng dòng kiểu <code>Bengaluru U21 3-1 FC Madras U21 HT 2-1 3-2</code> (hoặc dán khối text từ tab Finished).</p>
      <textarea id="aiscoreWebText" rows="4" style="width:100%;box-sizing:border-box;background:#0f172a;color:#e2e8f0;border:1px solid #334155;border-radius:8px;padding:8px;font-size:12px;font-family:monospace;" placeholder="Kết quả đọc từ ảnh chụp hoặc nội dung dán từ aiscore.com sẽ hiện tại đây..."></textarea>
      <div class="row" style="gap:8px;margin-top:8px;flex-wrap:wrap;">
        <button class="blue" onclick="previewAiscoreWeb()">🔎 Xem trước khớp kèo</button>
        <button onclick="applyAiscoreWeb()">✅ Chốt kết quả &amp; Cập nhật DNA</button>
        <button class="sec" onclick="document.getElementById('aiscoreWebText').value='';document.getElementById('aiscoreWebStatus').style.display='none';document.getElementById('aiscoreOcrStatus').style.display='none';">Xóa ô dán</button>
      </div>
      <div id="aiscoreWebStatus" class="status" style="display:none;margin-top:8px;"></div>

      <div id="openPredsBox" style="margin-top:12px;border-top:1px solid #1e293b;padding-top:10px;">
        <div class="row" style="justify-content:space-between;margin-bottom:6px;flex-wrap:wrap;gap:6px;">
          <div style="font-size:12.5px;font-weight:700;color:#93c5fd;">📋 Danh sách trận đang mở (PENDING / WATCH_LIVE) — Chấm nhanh hoặc Bỏ qua</div>
          <button class="sec" style="padding:4px 9px;font-size:11.5px;" onclick="loadOpenPredictions()">↻ Tải lại DS</button>
        </div>
        <div class="table-box" style="max-height:290px;">
          <table>
            <thead>
              <tr><th>ID</th><th>Ngày</th><th>Trận đấu</th><th>Giải đấu</th><th>Kèo</th><th>Điểm</th><th style="text-align:center;">AI</th><th>TT</th><th>FT</th><th>HT</th><th>Góc</th><th>Thao tác</th></tr>
            </thead>
            <tbody id="openPredsBody">
              <tr><td colspan="12" style="text-align:center;color:var(--muted);padding:10px;">Bấm "↻ Tải lại DS" để xem các trận chưa chấm.</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
    <div class="kpi-grid">
      <div class="kpi"><div class="kl">Tổng kèo đã chấm</div><div class="kv" id="pfOverallGraded">0</div></div>
      <div class="kpi"><div class="kl">Thắng / Thua / Hòa</div><div class="kv" id="pfOverallWl">0W - 0L - 0P</div></div>
      <div class="kpi"><div class="kl">Winrate thực tế</div><div class="kv" id="pfOverallWr">0%</div></div>
      <div class="kpi"><div class="kl">Tổng PnL (units)</div><div class="kv" id="pfOverallPnl">+0.00u</div></div>
      <div class="kpi"><div class="kl">Đang chờ kết quả</div><div class="kv" id="pfOverallPending">0</div></div>
    </div>

    <div class="row" style="justify-content:space-between;align-items:center;margin-top:12px;flex-wrap:wrap;gap:8px;">
      <div style="font-size:12px;color:var(--muted);" id="pfScopeHint">Đang xem: <b>Chỉ kèo BET ≥ 8.0</b> (khớp 100% KPI tổng quan ở trên).</div>
      <select id="pfScopeSelect" style="width:310px;max-width:100%;" onchange="renderPerfBreakdown(lastBreakdown)">
        <option value="bet" selected>🎯 Chỉ kèo BET ≥ 8.0 (Khớp KPI chuẩn)</option>
        <option value="tg">✈️ Chỉ kèo đã gửi Telegram</option>
        <option value="all">📊 Tất cả trận đã chấm (gồm theo dõi / &lt; 8.0)</option>
      </select>
    </div>

    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:14px;margin-top:14px;">
      <div>
        <h3 style="margin:0 0 6px;font-size:14px;color:var(--blue);">🎯 Theo thang điểm tin cậy</h3>
        <div class="table-box">
          <table>
            <thead>
              <tr><th>Thang điểm</th><th>Đã chấm</th><th>Thắng</th><th>Thua</th><th>Hòa</th><th>Winrate</th><th>PnL (u)</th></tr>
            </thead>
            <tbody id="pfScoreBody"></tbody>
          </table>
        </div>
      </div>
      <div>
        <h3 style="margin:0 0 6px;font-size:14px;color:var(--blue);">📈 Theo loại kèo (Handicap / Tài Xỉu)</h3>
        <div class="table-box">
          <table>
            <thead>
              <tr><th>Loại kèo</th><th>Đã chấm</th><th>Thắng</th><th>Thua</th><th>Hòa</th><th>Winrate</th><th>PnL (u)</th></tr>
            </thead>
            <tbody id="pfMarketBody"></tbody>
          </table>
        </div>
      </div>
    </div>

    <div style="margin-top:14px;">
      <h3 style="margin:0 0 6px;font-size:14px;color:#34d399;">⚖️ So sánh Tài Xỉu (O/U) vs Handicap (AH) theo từng mốc điểm</h3>
      <div class="table-box">
        <table>
          <thead>
            <tr>
              <th>Mốc điểm</th>
              <th>AH (W-L-P)</th>
              <th>AH Winrate</th>
              <th>AH PnL</th>
              <th>O/U (W-L-P)</th>
              <th>O/U Winrate</th>
              <th>O/U PnL</th>
            </tr>
          </thead>
          <tbody id="pfScoreMarketBody"></tbody>
        </table>
      </div>
    </div>

    <div style="margin-top:16px;">
      <div class="row" style="justify-content:space-between;margin-bottom:6px;flex-wrap:wrap;gap:8px;">
        <h3 style="margin:0;font-size:14px;color:#38bdf8;">📅 Hiệu suất theo Ngày × Thang điểm</h3>
        <select id="pfDateBand" style="width:170px;" onchange="renderPerfBreakdown(lastBreakdown)">
          <option value="">Tất cả thang điểm</option>
          <option value="9,0 trở lên">9,0 trở lên</option>
          <option value="8,5 – 8,9">8,5 – 8,9</option>
          <option value="8,0 – 8,4">8,0 – 8,4</option>
          <option value="7,5 – 7,9">7,5 – 7,9</option>
          <option value="7,0 – 7,4">7,0 – 7,4</option>
          <option value="6,5 – 6,9">6,5 – 6,9</option>
          <option value="Dưới 6,5">Dưới 6,5</option>
        </select>
      </div>
      <div class="table-box" style="max-height:245px;overflow-y:auto;">
        <table>
          <thead>
            <tr><th>Ngày</th><th>Thang điểm</th><th>Đã chấm</th><th>Thắng</th><th>Thua</th><th>Hòa</th><th>AH (W-L)</th><th>T/X (W-L)</th><th>Winrate</th><th>PnL (u)</th></tr>
          </thead>
          <tbody id="pfDateBody"></tbody>
        </table>
      </div>
    </div>

    <div style="margin-top:16px;">
      <div class="row" style="justify-content:space-between;margin-bottom:6px;flex-wrap:wrap;gap:8px;">
        <h3 style="margin:0;font-size:14px;color:#c084fc;">🤖 Hiệu suất theo Mô hình AI × Thang điểm</h3>
        <select id="pfModelBand" style="width:170px;" onchange="renderPerfBreakdown(lastBreakdown)">
          <option value="">Tất cả thang điểm</option>
          <option value="9,0 trở lên">9,0 trở lên</option>
          <option value="8,5 – 8,9">8,5 – 8,9</option>
          <option value="8,0 – 8,4">8,0 – 8,4</option>
          <option value="7,5 – 7,9">7,5 – 7,9</option>
          <option value="7,0 – 7,4">7,0 – 7,4</option>
          <option value="6,5 – 6,9">6,5 – 6,9</option>
          <option value="Dưới 6,5">Dưới 6,5</option>
        </select>
      </div>
      <div class="table-box" style="max-height:280px;overflow-y:auto;">
        <table>
          <thead>
            <tr><th>Mô hình AI</th><th>Thang điểm</th><th>Đã chấm</th><th>Thắng</th><th>Thua</th><th>Hòa</th><th>AH (W-L)</th><th>T/X (W-L)</th><th>Winrate</th><th>PnL (u)</th></tr>
          </thead>
          <tbody id="pfModelBody"></tbody>
        </table>
      </div>
    </div>

    <div style="margin-top:16px;">
      <div class="row" style="justify-content:space-between;margin-bottom:6px;flex-wrap:wrap;gap:8px;">
        <h3 style="margin:0;font-size:14px;color:#fbbf24;">🏆 Hiệu suất theo Giải đấu × Thang điểm (Gộp gọn theo giải)</h3>
        <div class="row" style="gap:8px;flex-wrap:wrap;">
          <input id="pfLgScSearch" type="text" style="width:220px;max-width:100%;" placeholder="Lọc tên giải đấu (không dấu ok)..." oninput="renderPerfBreakdown(lastBreakdown)" />
          <select id="pfLgScBand" style="width:170px;" onchange="renderPerfBreakdown(lastBreakdown)">
            <option value="">Tất cả thang điểm</option>
            <option value="9,0 trở lên">9,0 trở lên</option>
            <option value="8,5 – 8,9">8,5 – 8,9</option>
            <option value="8,0 – 8,4">8,0 – 8,4</option>
            <option value="7,5 – 7,9">7,5 – 7,9</option>
            <option value="7,0 – 7,4">7,0 – 7,4</option>
            <option value="6,5 – 6,9">6,5 – 6,9</option>
            <option value="Dưới 6,5">Dưới 6,5</option>
          </select>
        </div>
      </div>
      <div class="row" style="gap:6px;margin-bottom:8px;flex-wrap:wrap;align-items:center;">
        <span style="font-size:12px;color:var(--muted);">Xếp hạng giải đấu:</span>
        <button id="pfSortGradedBtn" class="blue" style="padding:5px 10px;font-size:12px;" onclick="setPfLgSort('graded_desc')">📊 Nhiều trận</button>
        <button id="pfSortAhBtn" class="sec" style="padding:5px 10px;font-size:12px;" onclick="setPfLgSort('ah_wins_desc')" title="Xếp hạng giải đấu đoán đúng kèo Handicap (Châu Á) nhiều nhất">🏆 Top Handicap (AH)</button>
        <button id="pfSortOuBtn" class="sec" style="padding:5px 10px;font-size:12px;" onclick="setPfLgSort('ou_wins_desc')" title="Xếp hạng giải đấu đoán đúng kèo Tài/Xỉu bàn thắng (O/U) nhiều nhất">⚽ Top Tài/Xỉu (O/U)</button>
        <button id="pfSortPnlBtn" class="sec" style="padding:5px 10px;font-size:12px;" onclick="setPfLgSort('pnl_desc')" title="Xếp hạng giải đấu lãi PnL cao nhất">💰 Lãi PnL cao nhất</button>
      </div>
      <div class="table-box" style="max-height:520px;">
        <table>
          <thead>
            <tr>
              <th>Giải đấu</th><th>Thang điểm</th>
              <th style="cursor:pointer;white-space:nowrap;" onclick="setPfLgSort('graded_desc')" title="Xếp theo số trận đã chấm">Đã chấm ▾</th>
              <th>Thắng</th><th>Thua</th><th>Hòa</th>
              <th style="cursor:pointer;white-space:nowrap;" onclick="setPfLgSort('ah_wins_desc')" title="Xếp theo giải đoán đúng Handicap nhiều nhất">AH (W-L) ▾</th>
              <th style="cursor:pointer;white-space:nowrap;" onclick="setPfLgSort('ou_wins_desc')" title="Xếp theo giải đoán đúng Tài/Xỉu bàn thắng nhiều nhất">T/X (W-L) ▾</th>
              <th>Winrate</th>
              <th style="cursor:pointer;white-space:nowrap;" onclick="setPfLgSort('pnl_desc')" title="Xếp theo lãi PnL cao nhất">PnL (u) ▾</th>
            </tr>
          </thead>
          <tbody id="pfLeagueScoreBody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <div class="card step-panel" id="stepPanel5">
    <div class="row" style="justify-content:space-between;margin-bottom:6px;">
      <h2 style="margin:0;">🧬 Kho Tổng Hợp ADN Đội Bóng (SQLite cục bộ VPS)</h2>
      <div class="row" style="gap:8px;">
        <button onclick="openDnaEditor(null)">➕ Thêm đội mới</button>
      </div>
    </div>
    <p>Theo dõi trực quan toàn bộ hồ sơ ADN 4 chiều đang lưu <b>cục bộ trong SQLite trên VPS</b> (không còn đồng bộ Google Sheet) và <b>chỉnh sửa trực tiếp từng đội</b> ngay trên giao diện này.</p>
    <div class="kpi-grid">
      <div class="kpi"><div class="kl">Tổng bản ghi ADN</div><div class="kv" id="dnaCntAll">0</div></div>
      <div class="kpi"><div class="kl">Tuyển chọn (curated)</div><div class="kv" id="dnaCntCurated">0</div></div>
      <div class="kpi"><div class="kl">Tự động (auto)</div><div class="kv" id="dnaCntAuto">0</div></div>
      <div class="kpi"><div class="kl">Bot tích lũy sau trận</div><div class="kv" id="dnaCntBot">0</div></div>
    </div>
    <div id="dnaActionStatus" class="status" style="display:none;"></div>

    <div id="dnaEditorBox" style="display:none;margin-top:12px;padding:12px;background:#0b1220;border:1px solid var(--blue);border-radius:10px;">
      <div class="row" style="justify-content:space-between;margin-bottom:8px;">
        <div style="font-size:13.5px;font-weight:700;color:var(--blue);" id="dnaEditorTitle">✏️ Chỉnh sửa hồ sơ ADN</div>
        <button class="sec" onclick="closeDnaEditor()" style="padding:5px 10px;font-size:12px;">Đóng</button>
      </div>
      <input type="hidden" id="dnaEdNorm" />
      <div class="calc-grid">
        <div class="field"><label>Tên đội bóng *</label><input id="dnaEdName" type="text" placeholder="VD: Arsenal" /></div>
        <div class="field"><label>Giải đấu</label><input id="dnaEdLeague" type="text" placeholder="VD: Premier League" /></div>
        <div class="field"><label>Nguồn</label>
          <select id="dnaEdSource">
            <option value="curated">curated (Tuyển chọn)</option>
            <option value="bot_accumulated">bot_accumulated (Bot tích lũy)</option>
            <option value="auto">auto (Tự động)</option>
          </select>
        </div>
        <div class="field"><label>Số trận theo dõi</label><input id="dnaEdMatches" type="number" min="1" value="1" /></div>
      </div>
      <div class="calc-grid" style="grid-template-columns:repeat(auto-fit,minmax(260px,1fr));margin-top:10px;">
        <div class="field"><label>ADN Kèo Chấp (Handicap DNA)</label><textarea id="dnaEdHdp" style="min-height:64px;"></textarea></div>
        <div class="field"><label>ADN Bàn Thắng &amp; Nhịp Độ</label><textarea id="dnaEdGoal" style="min-height:64px;"></textarea></div>
        <div class="field"><label>ADN Phạt Góc (Corner DNA)</label><textarea id="dnaEdCorner" style="min-height:64px;"></textarea></div>
        <div class="field"><label>Kim Chỉ Nam Lần Tới (Rule)</label><textarea id="dnaEdRule" style="min-height:64px;"></textarea></div>
      </div>
      <div class="field" style="margin-top:8px;"><label>Ghi chú / Bằng chứng các trận đã kiểm chứng</label><textarea id="dnaEdEvidence" style="min-height:54px;"></textarea></div>
      <div class="row" style="margin-top:10px;">
        <button onclick="saveDnaRecord(false)">💾 Lưu vào SQLite</button>
        <button class="sec" onclick="closeDnaEditor()">Hủy</button>
      </div>
    </div>

    <div class="row" style="margin-top:12px;gap:8px;flex-wrap:wrap;">
      <input id="dnaSearch" type="text" style="flex:1;min-width:200px;" placeholder="Tìm tên đội, giải đấu, ADN..." oninput="debouncedLoadDna()" />
      <select id="dnaSourceFilter" class="ctrl-select" style="width:auto;" onchange="loadDnaList()">
        <option value="all">Tất cả nguồn</option>
        <option value="curated">Tuyển chọn (curated)</option>
        <option value="bot_accumulated">Bot tích lũy</option>
        <option value="auto">Tự động (auto)</option>
      </select>
      <button class="sec" onclick="loadDnaList()">🔍 Lọc</button>
      <button id="dnaSortMatchesBtn" class="sec" onclick="setDnaSort('matches_desc')" title="Xếp hạng đội tích lũy nhiều trận nhất">🏆 Nhiều trận nhất</button>
      <button id="dnaSortStableBtn" class="sec" onclick="setDnaSort('stable_desc')" title="Xếp hạng đội có hồ sơ DNA 4 chiều đầy đủ &amp; ổn định nhất">🛡️ DNA ổn định nhất</button>
      <button id="dnaSortUpdatedBtn" class="blue" onclick="setDnaSort('updated')" title="Mặc định mới cập nhật">🕒 Mới nhất</button>
    </div>
    <div class="table-box" style="max-height:460px;margin-top:8px;">
      <table>
        <thead>
          <tr>
            <th>Đội bóng</th><th>Nguồn</th><th>Giải đấu</th>
            <th style="cursor:pointer;white-space:nowrap;" onclick="setDnaSort('matches_desc')" title="Bấm để xếp hạng nhiều trận nhất">Số T ▾</th>
            <th style="cursor:pointer;white-space:nowrap;" onclick="setDnaSort('stable_desc')" title="Bấm để xếp hạng DNA ổn định nhất">Ổn định ▾</th>
            <th>ADN Kèo Chấp</th><th>ADN Bàn/Nhịp</th><th>ADN Góc</th><th>Kim Chỉ Nam</th><th>Cập nhật</th><th>Thao tác</th>
          </tr>
        </thead>
        <tbody id="dnaTableBody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
const DEVICE_NAME = {json.dumps(device_name)};
let currentStep = 2;
let lastBotReportText = '';
let botConfigLoaded = false;
let lastBreakdown = null;
let mpMatches = [];
let mpSelectedKeys = new Set();
let mpLoading = false;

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
  const parsed = parseInt(n, 10);
  const stepNum = (parsed >= 2 && parsed <= 5) ? parsed : 2;
  currentStep = stepNum;
  for (let i = 2; i <= 5; i++) {{
    const btn = document.getElementById('stepBtn' + i);
    const panel = document.getElementById('stepPanel' + i);
    if (btn) btn.classList.toggle('active', i === stepNum);
    if (panel) panel.classList.toggle('active', i === stepNum);
  }}
  if (stepNum === 5) loadDnaList();
  try {{ localStorage.setItem('aiscore_active_step_v3', String(stepNum)); }} catch (e) {{}}
}}

async function init() {{
  let initStep = 2;
  try {{
    const saved = parseInt(localStorage.getItem('aiscore_active_step_v3') || '0', 10);
    if (saved >= 2 && saved <= 5) initStep = saved;
  }} catch (e) {{}}
  const r = await apiFetch('api/status');
  const d = await r.json();
  const el = document.getElementById('urlStatus');
  const p1 = document.getElementById('stepPill1');
  if (d.has_webapp_url) {{
    if (el) {{ el.className = 'status ok'; el.textContent = 'Đã sẵn sàng WEBAPP_URL: ' + d.masked_url; }}
    if (p1) {{ p1.className = 'step-pill ok'; p1.textContent = 'Đã lưu ✓'; }}
  }} else {{
    if (el) {{ el.className = 'status err'; el.textContent = 'Chưa lưu WEBAPP_URL.'; }}
    if (p1) {{ p1.className = 'step-pill warn'; p1.textContent = 'Chưa lưu'; }}
  }}
  switchStep(initStep);
  await checkLdplayerStatus();
  await pollBotStatus();
  await pollMatchPicker();
  setInterval(() => pollLdplayerJob(), 2500);
  setInterval(() => pollBotStatus(), 3500);
  setInterval(() => {{ if (mpLoading) pollMatchPicker(); }}, 2000);
}}

function renderBotUi(d) {{
  const st = document.getElementById('botMetaStatus');
  const sumBox = document.getElementById('botSummaryBox');
  const grid = document.getElementById('botPicksGrid');
  const rawDet = document.getElementById('botRawDetails');
  const rawPre = document.getElementById('botReportPre');
  const runBtn = document.getElementById('botRunBtn');
  const tgBtn = document.getElementById('botTgBtn');
  const gradeBtn = document.getElementById('botGradeBtn');
  const prematchBtn = document.getElementById('botPrematchBtn');
  const gradeSt = document.getElementById('botGradeStatus');
  const pill = document.getElementById('stepPillBot');
  const job = d.job || {{}};
  const gradeJob = d.grade_job || {{}};
  const perf = d.performance || {{}};
  const stats = d.dna_stats || {{}};
  const tg = d.telegram || {{}};
  const state = d.state || {{}};
  const cfg = d.config || {{}};

  if (!botConfigLoaded && cfg) {{
    botConfigLoaded = true;
    const elM = document.getElementById('botMinScore');
    const elMah = document.getElementById('botMinScoreAh');
    const elTier = document.getElementById('botKeyTier');
    const elMod = document.getElementById('botPrimaryModel');
    if (elM && cfg.min_score_telegram !== undefined && cfg.min_score_telegram !== null) {{
      elM.value = Number(cfg.min_score_telegram).toFixed(1);
    }}
    if (elMah) {{
      elMah.value = Number(cfg.min_score_ah_telegram ?? 8.5).toFixed(1);
    }}
    const elMlive = document.getElementById('botMinScoreLive');
    if (elMlive) {{
      elMlive.value = Number(cfg.min_score_live_telegram ?? 7.6).toFixed(1);
    }}
    const initTier = resolveConfigKeyTier(cfg);
    if (elTier) elTier.value = initTier;
    if (elMod) populatePrimaryModelOptions(initTier, cfg.primary_model || 'gemini-helium');
    const elFb = document.getElementById('botFallbackModel');
    if (elFb) {{
      elFb.value = (cfg.fallback_model === 'free_then_helium' ? 'free_then_paid' : (cfg.fallback_model || 'auto'));
    }}
    const elSkip = document.getElementById('botSkipScannedPrematch');
    if (elSkip) {{
      elSkip.checked = (cfg.skip_scanned_in_prematch !== false);
    }}
  }}

  if (runBtn) runBtn.disabled = !!job.running;
  if (gradeBtn) gradeBtn.disabled = !!gradeJob.running;
  if (prematchBtn) prematchBtn.disabled = !!d.ldplayer_running || !!job.running;
  const ldCnt = Number(d.ldplayer_count ?? ((typeof ldRows !== 'undefined' && Array.isArray(ldRows)) ? ldRows.length : 0));
  const ldAnLabel = ldCnt > 0 ? `🤖 Chốt Kèo (${{ldCnt}}) Trận Đã Thu Thập` : '🤖 Chốt Kèo Trận Đã Thu Thập';
  for (const btnId of ['botAnalyzeCollectedBtn']) {{
    const elAn = document.getElementById(btnId);
    if (elAn) {{
      elAn.textContent = ldAnLabel;
      elAn.disabled = !!job.running || ldCnt === 0;
    }}
  }}
  const picks = state.picks || [];
  if (tgBtn) tgBtn.disabled = !!job.running || !state.telegram_html;
  lastBotReportText = state.report_text || '';

  const dbCur = perf.db_dna_curated || 0;
  const dbAuto = perf.db_dna_auto || 0;
  const dbBot = perf.db_dna_bot_accumulated || 0;
  const dbTotal = dbCur + dbAuto + dbBot;
  const dnaTotal = dbTotal > 0 ? dbTotal : ((stats.curated_teams || 0) + (stats.auto_teams || 0));
  const tgStr = tg.configured ? `Telegram: Bot riêng @bongdalocal_bot ✓` : 'Telegram: Chưa cấu hình';
  if (pill) {{
    if (job.running || gradeJob.running) {{ pill.className = 'step-pill warn'; pill.textContent = 'Đang chạy...'; }}
    else if (picks.length) {{ pill.className = 'step-pill ok'; pill.textContent = `${{picks.length}} kèo`; }}
    else {{ pill.className = 'step-pill'; pill.textContent = dnaTotal ? `${{dnaTotal}} ADN` : 'ADN + TG'; }}
  }}

  if (job.running) {{
    st.className = 'status';
    st.textContent = `⏳ Bot đang phân tích: ${{job.progress || 'Đang xử lý...'}} | ${{tgStr}}`;
  }} else if (job.error) {{
    st.className = 'status err';
    st.textContent = `⚠️ ${{job.error}} | ${{tgStr}}`;
  }} else {{
    st.className = dnaTotal ? 'status ok' : 'status';
    const dnaLine = dnaTotal
      ? `🧬 Kho ADN (SQLite VPS): ${{dnaTotal}} đội (${{dbTotal > 0 ? dbCur : (stats.curated_teams || 0)}} tuyển chọn + ${{dbTotal > 0 ? dbAuto : (stats.auto_teams || 0)}} tự động + ${{dbBot}} Bot tích lũy) | ${{perf.db_golden_rules || stats.golden_rules || 0}} Quy Tắc Vàng`
      : '🧬 Kho ADN SQLite VPS chưa có dữ liệu';
    const tgLast = state.last_telegram_status ? ` | ✈️ ${{state.last_telegram_status}} (${{state.last_telegram_at || ''}})` : '';
    const skipTxt = cfg.skip_scanned_in_prematch !== false ? ' | ⏭️ Bỏ qua trận đã quét/chốt' : '';
    const pmTxt = cfg.auto_prematch_45m !== false ? ` | ⏰ Auto quét trước ${{cfg.prematch_window_min || 35}}p mỗi ${{cfg.prematch_interval_min || 10}}p${{skipTxt}}` : '';
    st.textContent = `${{dnaLine}}\n✈️ ${{tgStr}}${{tgLast}}${{pmTxt}}`;
  }}

  const gbEl = document.getElementById('botBudgetStatus');
  const gb = d.gemini_budget || null;
  if (gbEl && gb) {{
    gbEl.style.display = 'block';
    const mode = gb.mode || 'normal';
    const cfgTier = resolveConfigKeyTier(cfg);
    const cfgMod = String((cfg && cfg.primary_model) || 'gemini-helium').toLowerCase();
    const isPaidUnlimited = (cfgTier === 'paid_unlimited');
    const isFreeOnly = (cfgTier === 'free');
    gbEl.className = (mode === 'hard_stop' && !isPaidUnlimited)
      ? 'status err'
      : ((mode === 'downgrade_lite' || (mode === 'hard_stop' && isPaidUnlimited)) ? 'status warn' : 'status ok');
    const badge = mode === 'hard_stop'
      ? (isPaidUnlimited ? ' | 🚀 Đang vượt trần $9.50 (Paid 24/7 không giới hạn)' : ' | 🛑 ĐÃ KHÓA CỨNG (≥$9.50)')
      : (mode === 'downgrade_lite' ? (isPaidUnlimited ? ' | ⚠️ Vượt $8.00 (Paid 24/7 vẫn chạy)' : ' | ⚡ Tự hạ Flash-Lite (≥$8.00)') : '');
    const isNightAutoLite = !isFreeOnly && !isPaidUnlimited && (gb.helium_hours_active === false) && (cfg.night_helium_override_date !== gb.vn_today);
    const isNightManualPaid = !isFreeOnly && !isPaidUnlimited && (gb.helium_hours_active === false) && (cfg.night_helium_override_date === gb.vn_today);
    const capHit = !isFreeOnly && !isPaidUnlimited && (Number(gb.today_flash_calls || 0) >= Number(gb.daily_flash_cap || 20));
    const modShortMap = {{
      'gemini-3.5-flash': '3.5 Flash',
      'gemini-3.6-flash': '3.6 Flash',
      'gemini-3.8-flash': '3.8 Flash',
      'gemini-4-hydrogen': '4 Hydrogen',
      'gemini-helium': 'Helium',
      'gemini-helium-unlimited': 'Helium',
      'gemini-3.5-flash-lite': '3.5 Flash-Lite',
    }};
    const pmShort = modShortMap[cfgMod] || cfgMod;
    const fbMap = {{
      'free_then_paid': 'Free → Paid (cùng model)',
      'free_then_helium': 'Free → Paid (cùng model)',
      'gemini-3.5-flash': '3.5 Flash Free',
      'gemini-3.8-flash': '3.8 Flash Free',
      'gemini-3.6-flash': '3.6 Flash Free',
      'gemini-4-hydrogen': '4 Hydrogen Free',
      'gemini-3.5-flash-lite': '3.5 Lite Free',
      'gemini-3.1-flash-lite': '3.1 Lite Free',
    }};
    const fbLbl = fbMap[cfg.fallback_model] || '3.5 Flash Free';
    const modLabel = isFreeOnly
      ? `🆓 ${{pmShort}} (Free - $0)`
      : (isPaidUnlimited
        ? `🚀 ${{pmShort}} Paid 24/7 (Không giới hạn)`
        : (isNightAutoLite
          ? `🌙 ${{fbLbl}} (auto 00h-06h)`
          : (capHit
            ? `⚡ ${{fbLbl}} (hết trần Paid)`
            : (isNightManualPaid ? `💳 ${{pmShort}} Paid (thao tác đêm nay)` : `💳 ${{pmShort}} Paid (06h-24h)`))));
    const freeInfo = ` | Free: ${{gb.free_calls || 0}}`;
    gbEl.textContent = `💳 Tín dụng Gemini ${{gb.month || ''}}: $${{Number(gb.est_usd || 0).toFixed(2)}} / $${{Number(gb.limit_usd || 10).toFixed(2)}} (${{Number(gb.pct || 0).toFixed(1)}}%) | Đang chọn: ${{modLabel}} | Bóng đá: ${{gb.football_calls || 0}} | OCR: ${{gb.ocr_calls || 0}} | Trading: ${{gb.trading_calls || 0}} | Paid hôm nay: ${{gb.today_flash_calls || 0}}/${{gb.daily_flash_cap || 30}}${{freeInfo}}${{badge}}`;
  }}

  if (gradeSt) {{
    if (gradeJob.running) {{
      gradeSt.style.display = 'block';
      gradeSt.className = 'status';
      gradeSt.textContent = `⏳ ${{gradeJob.progress || 'Đang đối soát kết quả trận đã kết thúc & tích lũy ADN...'}}`;
    }} else if (gradeJob.error) {{
      gradeSt.style.display = 'block';
      gradeSt.className = 'status err';
      gradeSt.textContent = `⚠️ Lỗi chấm điểm: ${{gradeJob.error}}`;
    }} else if (gradeJob.result) {{
      const gr = gradeJob.result;
      gradeSt.style.display = 'block';
      gradeSt.className = 'status ok';
      gradeSt.textContent = `📊 Đối soát gần nhất: chấm ${{gr.graded_count || 0}}/${{gr.checked_pending || 0}} kèo chờ (quét ${{gr.espn_finished_scanned || 0}} trận FT ESPN). ${{gr.sheet_note || gr.message || ''}} ${{gr.telegram_note || ''}}`;
    }} else {{
      gradeSt.style.display = 'none';
    }}
  }}

  const tgRecipBody = document.getElementById('tgRecipBody');
  const recips = (tg && tg.recipients) || [];
  if (tgRecipBody) {{
    tgRecipBody.innerHTML = '';
    for (const u of recips) {{
      const tr = document.createElement('tr');
      const tdName = document.createElement('td');
      tdName.style.fontWeight = '700';
      tdName.textContent = u.username || u.chat_id;

      const tdNote = document.createElement('td');
      tdNote.style.color = '#94a3b8';
      tdNote.textContent = u.note || '';

      const tdCid = document.createElement('td');
      tdCid.textContent = u.chat_id || '';

      const tdTr = document.createElement('td');
      const bTr = document.createElement('span');
      bTr.className = 'badge ' + (u.trading_enabled ? 'b-over' : 'b-nobet');
      bTr.textContent = u.trading_enabled ? 'Bật Trading' : 'Không nhận';
      tdTr.appendChild(bTr);

      const tdFb = document.createElement('td');
      const lbl = document.createElement('label');
      lbl.style.cssText = 'display:inline-flex;align-items:center;gap:6px;cursor:pointer;font-size:12.5px;';
      const chk = document.createElement('input');
      chk.type = 'checkbox';
      chk.checked = !!u.football_enabled;
      chk.onchange = () => toggleFootballTgUser(u.chat_id, chk.checked);
      const span = document.createElement('span');
      span.textContent = chk.checked ? 'Bật Bóng Đá' : 'Tắt';
      lbl.appendChild(chk);
      lbl.appendChild(span);
      tdFb.appendChild(lbl);

      const tdAct = document.createElement('td');
      if (u.source === 'football_only') {{
        const rmBtn = document.createElement('button');
        rmBtn.className = 'danger';
        rmBtn.style.cssText = 'padding:4px 8px;font-size:11.5px;min-height:auto;';
        rmBtn.textContent = 'Xóa';
        rmBtn.onclick = () => removeFootballTgUser(u.chat_id);
        tdAct.appendChild(rmBtn);
      }}

      tr.appendChild(tdName);
      tr.appendChild(tdNote);
      tr.appendChild(tdCid);
      tr.appendChild(tdTr);
      tr.appendChild(tdFb);
      tr.appendChild(tdAct);
      tgRecipBody.appendChild(tr);
    }}
  }}

  const elT = document.getElementById('kpiPredTotal');
  const elW = document.getElementById('kpiPredWl');
  const elR = document.getElementById('kpiPredWr');
  const elP = document.getElementById('kpiPredPnl');
  const elD = document.getElementById('kpiDnaDb');
  const elAcc = document.getElementById('kpiDnaAcc');
  if (elT) elT.textContent = `${{perf.total_predictions || 0}} (${{perf.pending || 0}} chờ)`;
  if (elW) elW.textContent = `${{perf.wins || 0}}W - ${{perf.losses || 0}}L - ${{perf.pushes || 0}}P`;
  if (elR) elR.textContent = `${{perf.win_rate_pct || 0}}%`;
  if (elP) {{
    const pnl = Number(perf.total_pnl_units || 0);
    elP.textContent = `${{pnl >= 0 ? '+' : ''}}${{pnl.toFixed(2)}}u`;
    elP.style.color = pnl > 0 ? '#86efac' : (pnl < 0 ? '#fca5a5' : '#f8fafc');
  }}
  if (elD) elD.textContent = `${{(perf.db_dna_curated || 0) + (perf.db_dna_auto || 0) + (perf.db_dna_bot_accumulated || 0)}} đội`;
  if (elAcc) elAcc.textContent = `${{perf.db_dna_bot_accumulated || 0}} đội`;

  const lwJob = d.live_watch_job || {{}};
  const lwBox = document.getElementById('liveWatchStatus');
  if (lwBox) {{
    if (lwJob.running) {{
      lwBox.style.display = 'block';
      lwBox.className = 'status warn';
      const elSec = lwJob.started_at ? Math.max(0, Math.floor((Date.now() / 1000) - Number(lwJob.started_at))) : 0;
      const elTag = elSec > 0 ? ` (${{elSec}}s)` : '';
      lwBox.textContent = `⏳ ${{lwJob.progress || ('Đang quét Live ' + (lwJob.tran_dau || '') + '...')}}${{elTag}}`;
    }} else if (lwJob.error) {{
      lwBox.style.display = 'block';
      lwBox.className = 'status err';
      lwBox.textContent = `⚠️ ${{lwJob.error}}`;
    }} else if (lwJob.result && lwJob.result.message) {{
      lwBox.style.display = 'block';
      lwBox.className = lwJob.result.promoted ? 'status ok' : 'status';
      lwBox.textContent = lwJob.result.message;
    }} else if (d.ldplayer_running || job.running) {{
      lwBox.style.display = 'block';
      lwBox.className = 'status warn';
      lwBox.textContent = '⏳ Hệ thống đang bận quét/phân tích trận khác — nút 🔍 Quét sẽ tự sáng lại khi xong.';
    }} else {{
      lwBox.style.display = 'none';
    }}
  }}
  const liveMinVal = Number((cfg && cfg.min_score_live_telegram) ?? 7.6);
  const liveMinTip = liveMinVal >= 99 ? 'TG Live đang Tắt (chỉ cập nhật dữ liệu mới)' : `gửi Telegram & tính vốn nếu điểm ≥ ${{liveMinVal.toFixed(1)}}`;
  const histDet = document.getElementById('botHistoryDetails');
  const histSum = document.getElementById('botHistorySummary');
  const predBody = document.getElementById('botPredBody');
  const recentPreds = perf.recent_predictions || [];
  const _normMatchKey = (s) => String(s || '').toLowerCase().replace(/\\s+/g, ' ').trim();
  const _makeWatchLiveBtn = (rp, fullLabel) => {{
    const btn = document.createElement('button');
    if (rp.is_ended) {{
      btn.className = 'sec';
      btn.style.cssText = fullLabel
        ? 'padding:7px 12px;font-size:12.5px;border-radius:8px;white-space:nowrap;background:#1e293b;color:#cbd5e1;border:1px solid #475569;'
        : 'padding:4px 9px;font-size:11.5px;min-height:auto;border-radius:6px;white-space:nowrap;background:#1e293b;color:#cbd5e1;border:1px solid #475569;';
      btn.textContent = '⏱ Chờ chấm ADN';
      btn.title = `${{rp.ended_reason || 'Trận đã kết thúc'}} — Bấm để sang mục Chấm điểm & đánh giá ADN`;
      btn.onclick = () => openGradePanelForMatch(rp.pred_id);
      return btn;
    }}
    if (rp.is_upcoming) {{
      btn.className = 'sec';
      btn.disabled = true;
      btn.style.cssText = fullLabel
        ? 'padding:7px 12px;font-size:12.5px;border-radius:8px;white-space:nowrap;background:#1e1b4b;color:#c4b5fd;border:1px solid #6d28d966;opacity:0.8;cursor:not-allowed;'
        : 'padding:4px 9px;font-size:11.5px;min-height:auto;border-radius:6px;white-space:nowrap;background:#1e1b4b;color:#c4b5fd;border:1px solid #6d28d966;opacity:0.8;cursor:not-allowed;';
      const stTag = rp.est_start_at ? ` ${{rp.est_start_at}}` : '';
      btn.textContent = `⏳ Chưa đá${{stTag}}`;
      btn.title = rp.upcoming_reason || 'Trận chưa diễn ra — nút tự mở khi bóng lăn';
      return btn;
    }}
    const isThisBusy = !!lwJob.running && Number(lwJob.pred_id) === Number(rp.pred_id);
    const anyBusy = !!lwJob.running || !!d.ldplayer_running || !!job.running;
    btn.className = 'blue';
    btn.style.cssText = fullLabel
      ? 'padding:7px 13px;font-size:13px;font-weight:700;border-radius:8px;white-space:nowrap;'
      : 'padding:4px 10px;font-size:11.5px;min-height:auto;border-radius:6px;white-space:nowrap;';
    btn.textContent = isThisBusy ? '⏳ Đang quét Live...' : (fullLabel ? '🔍 Quét Live ngay' : '🔍 Quét Live');
    const estTip = rp.est_end_at ? ` · Dự kiến KT ~${{rp.est_end_at}}` : '';
    btn.title = anyBusy
      ? 'Đang bận quét tự động / phân tích AI — đợi vài chục giây rồi bấm lại'
      : `Quét lại trực tiếp trận này trên AiScore (${{liveMinTip}}${{estTip}})`;
    btn.disabled = anyBusy;
    btn.onclick = () => rescanWatchLive(rp.pred_id, rp.tran_dau || '');
    return btn;
  }};
  const watchLiveByMatch = new Map();
  const recentByMatch = new Map();
  for (const rp of recentPreds) {{
    const mk = _normMatchKey(rp.tran_dau);
    if (!mk) continue;
    if (!recentByMatch.has(mk)) recentByMatch.set(mk, rp);
    if (String(rp.status || '').toUpperCase() === 'WATCH_LIVE' && !watchLiveByMatch.has(mk)) {{
      watchLiveByMatch.set(mk, rp);
    }}
  }}
  if (histDet && predBody) {{
    if (recentPreds.length) {{
      histDet.style.display = 'block';
      if (histSum) {{
        const openLiveCnt = recentPreds.filter(x => String(x.status || '').toUpperCase() === 'WATCH_LIVE' && !x.is_ended && !x.is_upcoming).length;
        const upcomingCnt = recentPreds.filter(x => String(x.status || '').toUpperCase() === 'WATCH_LIVE' && !!x.is_upcoming).length;
        const waitGradeCnt = recentPreds.filter(x => String(x.status || '').toUpperCase() === 'WATCH_LIVE' && !!x.is_ended).length;
        const extra = [
          openLiveCnt ? `${{openLiveCnt}} đang mở` : '',
          upcomingCnt ? `${{upcomingCnt}} chưa đá` : '',
          waitGradeCnt ? `${{waitGradeCnt}} chờ chấm ADN` : '',
        ].filter(Boolean).join(' · ');
        histSum.textContent = `📊 Lịch sử kèo Bot đã chốt & ADN tích lũy sau trận (SQLite — ${{recentPreds.length}} trận${{extra ? ' · ' + extra : ''}})`;
      }}
      predBody.innerHTML = '';
      for (const rp of recentPreds) {{
        const tr = document.createElement('tr');
        const stCode = String(rp.status || 'PENDING').toUpperCase();
        const stColor = (stCode === 'WIN' || stCode === 'HALF_WIN') ? '#86efac'
          : ((stCode === 'LOSS' || stCode === 'HALF_LOSS') ? '#fca5a5' : (stCode === 'PUSH' ? '#fde68a' : '#94a3b8'));
        const pnlNum = Number(rp.pnl_units || 0);
        const pnlTxt = stCode === 'PENDING' ? '—' : `${{pnlNum >= 0 ? '+' : ''}}${{pnlNum.toFixed(2)}}u`;
        const scoreTxt = rp.score_ft ? `${{rp.score_ft}}${{rp.score_ht ? ' (' + rp.score_ht + ')' : ''}}` : 'Chờ KQ';
        const _escAi = (s) => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
        const _aiBadgeHtml = (mRaw, tRaw) => {{
          const m = String(mRaw || '').trim();
          const tl = String(tRaw || '').trim();
          const ml = m.toLowerCase();
          const isDyn = tl.toLowerCase().includes('dynamic');
          const paidMark = (ml.includes('paid') && !ml.includes('helium')) ? '$' : '';
          let cls = 'ai-static', lbl = '—';
          if (ml.includes('helium')) {{ cls = 'ai-he'; lbl = '✦ He'; }}
          else if (ml.includes('hydrogen') || ml.includes('4-h')) {{ cls = 'ai-h4'; lbl = `◈ H4${{paidMark}}`; }}
          else if (ml.includes('3.8')) {{ cls = 'ai-38'; lbl = `⚡3.8${{paidMark}}`; }}
          else if (ml.includes('3.6')) {{ cls = 'ai-36'; lbl = `⚡3.6${{paidMark}}`; }}
          else if (ml.includes('3.5') && ml.includes('lite')) {{ cls = 'ai-lite'; lbl = '◦ L3.5'; }}
          else if (ml.includes('3.1') && ml.includes('lite')) {{ cls = 'ai-lite'; lbl = '◦ L3.1'; }}
          else if (ml.includes('lite')) {{ cls = 'ai-lite'; lbl = '◦ L'; }}
          else if (ml.includes('3.5')) {{ cls = 'ai-35'; lbl = `⚡3.5${{paidMark}}`; }}
          else if (ml.includes('fallback') || ml.includes('tĩnh')) {{ cls = 'ai-static'; lbl = '⚙ Tĩnh'; }}
          else if (m) {{ cls = 'ai-lite'; lbl = _escAi(m.slice(0, 8)); }}
          const dynSup = isDyn ? '<sup>⁺</sup>' : '';
          const tip = m ? `${{m}}${{tl ? ' · Suy nghĩ: ' + tl : ''}}` : (tl || 'Không rõ model');
          return `<span class="ai-chip ${{cls}}" title="${{_escAi(tip)}}">${{lbl}}${{dynSup}}</span>`;
        }};
        const cells = [
          (rp.created_at || '').slice(5, 16),
          rp.tran_dau || '',
          rp.keo_chinh || '',
          rp.ty_le_odds ?? '',
          `${{rp.diem_tin_cay ?? '-'}}/10`,
          '__AI_BADGE__',
          scoreTxt,
          stCode,
          pnlTxt,
          rp.dna_extracted || '—',
        ];
        cells.forEach((val, idx) => {{
          const td = document.createElement('td');
          if (idx === 1 && stCode === 'WATCH_LIVE') {{
            const nameDiv = document.createElement('div');
            nameDiv.textContent = String(val);
            td.appendChild(nameDiv);
            const mobWrap = document.createElement('div');
            mobWrap.className = 'mobile-watch-action';
            mobWrap.appendChild(_makeWatchLiveBtn(rp, false));
            td.appendChild(mobWrap);
          }} else if (idx === 5) {{
            td.innerHTML = _aiBadgeHtml(rp.model_used, rp.thinking_level);
            td.style.textAlign = 'center';
          }} else if (idx === 7 && stCode === 'WATCH_LIVE') {{
            if (rp.is_ended || rp.is_upcoming) tr.style.opacity = '0.72';
            const btn = _makeWatchLiveBtn(rp, false);
            if (!rp.is_ended && !rp.is_upcoming) btn.textContent = (!!lwJob.running && Number(lwJob.pred_id) === Number(rp.pred_id)) ? '⏳ Đang quét...' : '🔍 Quét';
            td.appendChild(btn);
          }} else {{
            const isLiveLocked = String(rp.source || '').toLowerCase().includes('live_scan_locked');
            const stakeNum = Number(rp.stake_units || 0);
            if (idx === 7 && isLiveLocked) {{
              td.innerHTML = `<span style="color:${{stColor}};font-weight:700;">${{_escAi(stCode)}}</span> <span style="display:inline-block;padding:1px 5px;border-radius:999px;font-size:9.5px;font-weight:700;background:#0284c733;color:#7dd3fc;border:1px solid #38bdf866;vertical-align:middle;" title="Kèo thay thế từ quét Live &amp; tính vốn theo quy tắc TG Live">⚡LIVE</span>`;
            }} else if (idx === 8 && stCode === 'PENDING' && stakeNum > 0) {{
              td.textContent = `Vốn ${{stakeNum.toFixed(2)}}u`;
              td.style.color = '#7dd3fc';
              td.style.fontWeight = '600';
              td.title = rp.von_kelly_pct || `Đã vào vốn ${{stakeNum.toFixed(2)}}u`;
            }} else {{
              td.textContent = String(val);
              if (idx === 7) {{ td.style.color = stColor; td.style.fontWeight = '700'; }}
              if (idx === 9) {{ td.style.maxWidth = '340px'; td.style.overflow = 'hidden'; td.style.textOverflow = 'ellipsis'; td.title = String(val); }}
            }}
          }}
          tr.appendChild(td);
        }});
        predBody.appendChild(tr);
      }}
    }} else {{
      histDet.style.display = 'none';
    }}
  }}

  if (state.summary) {{
    sumBox.style.display = 'block';
    sumBox.textContent = `📌 [${{state.updated_at || ''}} • ${{state.engine || ''}}] ${{state.summary}}\n💰 ${{state.drawdown_note || ''}}`;
  }} else {{
    sumBox.style.display = 'none';
  }}

  const _escCardAi = (s) => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  const _cardAiSigHtml = (mRaw, tRaw) => {{
    const m = String(mRaw || '').trim();
    const tl = String(tRaw || '').trim();
    const ml = m.toLowerCase();
    const isDyn = tl.toLowerCase().includes('dynamic');
    const paidMark = (ml.includes('paid') && !ml.includes('helium')) ? '$' : '';
    let cls = 'ai-static', lbl = '—';
    if (ml.includes('helium')) {{ cls = 'ai-he'; lbl = '✦ He'; }}
    else if (ml.includes('hydrogen') || ml.includes('4-h')) {{ cls = 'ai-h4'; lbl = `◈ H4${{paidMark}}`; }}
    else if (ml.includes('3.8')) {{ cls = 'ai-38'; lbl = `⚡3.8${{paidMark}}`; }}
    else if (ml.includes('3.6')) {{ cls = 'ai-36'; lbl = `⚡3.6${{paidMark}}`; }}
    else if (ml.includes('3.5') && ml.includes('lite')) {{ cls = 'ai-lite'; lbl = '◦ L3.5'; }}
    else if (ml.includes('3.1') && ml.includes('lite')) {{ cls = 'ai-lite'; lbl = '◦ L3.1'; }}
    else if (ml.includes('lite')) {{ cls = 'ai-lite'; lbl = '◦ L'; }}
    else if (ml.includes('3.5')) {{ cls = 'ai-35'; lbl = `⚡3.5${{paidMark}}`; }}
    else if (ml.includes('fallback') || ml.includes('tĩnh')) {{ cls = 'ai-static'; lbl = '⚙ Tĩnh'; }}
    else if (m) {{ cls = 'ai-lite'; lbl = _escCardAi(m.slice(0, 8)); }}
    const dynSup = isDyn ? '<sup>⁺</sup>' : '';
    const tip = m ? `${{m}}${{tl && tl !== '—' ? ' · Suy nghĩ: ' + tl : ''}}` : (tl || 'Không rõ model');
    return `<span class="ai-chip ${{cls}}" title="${{_escCardAi(tip)}}">${{lbl}}${{dynSup}}</span>`;
  }};
  grid.innerHTML = '';
  for (const p of picks) {{
    const isBet = String(p.action || '').toUpperCase() === 'BET';
    const sc = Number(p.diem_tin_cay || 0);
    const tier = p.tier_label || ((isBet && sc >= 8.0) ? 'BET CHÍNH' : (isBet ? 'CANH LIVE / VỐN NHỎ' : 'THEO DÕI LIVE'));
    const card = document.createElement('div');
    card.className = 'pick-card ' + (tier === 'BET CHÍNH' ? 'bet' : 'watch');
    const bCls = tier === 'BET CHÍNH' ? 'b-over' : 'b-under';
    const bTxt = tier === 'BET CHÍNH' ? '🔥 BET CHÍNH' : (tier === 'CANH LIVE / VỐN NHỎ' ? '🟡 CANH LIVE / VỐN NHỎ' : '👀 THEO DÕI LIVE');
    card.innerHTML = `
      <div class="row" style="justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
        <div class="pick-title"></div>
        <div style="display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <span class="badge ${{bCls}}">${{bTxt}} • ${{p.diem_tin_cay ?? '-'}}/10</span>
          <span data-k="model"></span>
        </div>
      </div>
      <div class="pick-meta"></div>
      <div class="pick-line" data-k="pick"></div>
      <div class="pick-line" data-k="dna"></div>
      <div class="pick-line" data-k="reason"></div>
      <div class="pick-line" data-k="inplay"></div>
      <div class="pick-meta" data-k="warn"></div>
    `;
    card.querySelector('.pick-title').textContent = p.tran_dau || '';
    card.querySelector('.pick-meta').textContent = `🏆 ${{p.giai_dau || ''}} | ⏰ ${{p.gio_da || ''}} | ${{p.nhom_dna || ''}}`;
    card.querySelector('[data-k=pick]').textContent = `🎯 Kèo: ${{p.keo_chinh || ''}} (Odds: ${{p.ty_le_odds || '-'}}) | Edge: +${{p.value_edge_pct ?? '-'}}% | Vốn: ${{p.von_kelly_pct || '-'}}`;
    card.querySelector('[data-k=dna]').textContent = `🧬 ADN: ${{p.adn_hai_doi || ''}}`;
    card.querySelector('[data-k=reason]').textContent = `💡 Lý do: ${{p.ly_do_chot || ''}}`;
    card.querySelector('[data-k=inplay]').textContent = `⚡ In-Play: ${{p.keo_vang_inplay || ''}}`;
    card.querySelector('[data-k=warn]').textContent = p.canh_bao_bay ? `⚠️ ${{p.canh_bao_bay}}` : '';
    const mEl = card.querySelector('[data-k=model]');
    const mUsed = String(p.model_used || state.engine || '').trim();
    if (mEl) {{
      if (mUsed) {{
        mEl.innerHTML = _cardAiSigHtml(mUsed, p.thinking_level || state.thinking_level || '');
      }} else {{
        mEl.style.display = 'none';
      }}
    }}
    const mk = _normMatchKey(p.tran_dau);
    const rpLive = watchLiveByMatch.get(mk) || null;
    const rpAny = recentByMatch.get(mk) || null;
    if (rpLive) {{
      const actBar = document.createElement('div');
      actBar.className = 'pick-actions';
      actBar.appendChild(_makeWatchLiveBtn(rpLive, true));
      const hint = document.createElement('span');
      hint.className = 'watch-hint';
      hint.textContent = rpLive.is_ended
        ? 'Trận đã kết thúc — bấm để chấm điểm & cập nhật ADN'
        : (rpLive.is_upcoming ? 'Nút quét sẽ tự mở khi bóng lăn' : `Quét lại trực tiếp trên AiScore (${{liveMinTip}})`);
      actBar.appendChild(hint);
      card.appendChild(actBar);
    }} else if (tier === 'THEO DÕI LIVE' && rpAny && String(rpAny.source || '').toLowerCase().includes('live_scan_locked')) {{
      const actBar = document.createElement('div');
      actBar.className = 'pick-actions';
      const lockedPill = document.createElement('span');
      lockedPill.className = 'badge b-over';
      lockedPill.textContent = `⚡ Đã chốt kèo từ Quét Live (${{rpAny.diem_tin_cay ?? '-'}}/10)`;
      actBar.appendChild(lockedPill);
      card.appendChild(actBar);
    }}
    grid.appendChild(card);
  }}

  if (lastBotReportText) {{
    rawDet.style.display = 'block';
    rawPre.textContent = lastBotReportText;
  }} else {{
    rawDet.style.display = 'none';
  }}
}}

function _renderAggRows(tbodyId, items) {{
  const tb = document.getElementById(tbodyId);
  if (!tb) return;
  tb.innerHTML = '';
  if (!items || !items.length) {{
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 7;
    td.style.color = '#94a3b8';
    td.textContent = 'Chưa có kèo đã chấm điểm trong nhóm này.';
    tr.appendChild(td);
    tb.appendChild(tr);
    return;
  }}
  for (const r of items) {{
    const tr = document.createElement('tr');
    const pnl = Number(r.pnl_units || 0);
    const pnlColor = pnl > 0 ? '#86efac' : (pnl < 0 ? '#fca5a5' : '#cbd5e1');
    const wr = Number(r.win_rate_pct || 0);
    const wrColor = wr >= 55 ? '#86efac' : (wr > 0 && wr < 45 ? '#fca5a5' : '#f8fafc');
    const vals = [
      r.label || '',
      r.graded || 0,
      r.wins || 0,
      r.losses || 0,
      r.pushes || 0,
      r.graded ? `${{wr.toFixed(1)}}%` : '—',
      `${{pnl >= 0 ? '+' : ''}}${{pnl.toFixed(2)}}u`,
    ];
    vals.forEach((v, idx) => {{
      const td = document.createElement('td');
      td.textContent = String(v);
      if (idx === 0) td.style.fontWeight = '700';
      if (idx === 5) {{ td.style.color = wrColor; td.style.fontWeight = '700'; }}
      if (idx === 6) {{ td.style.color = pnlColor; td.style.fontWeight = '700'; }}
      tr.appendChild(td);
    }});
    tb.appendChild(tr);
  }}
}}

function renderPerfBreakdown(bd) {{
  if (!bd) return;
  lastBreakdown = bd;
  const ov = bd.overall || {{}};
  const setTxt = (id, t, color) => {{
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = t;
    if (color) el.style.color = color;
  }};
  const pnl = Number(ov.pnl_units || 0);
  setTxt('pfOverallGraded', String(ov.graded || 0));
  setTxt('pfOverallWl', `${{ov.wins || 0}}W - ${{ov.losses || 0}}L - ${{ov.pushes || 0}}P`);
  setTxt('pfOverallWr', `${{Number(ov.win_rate_pct || 0).toFixed(1)}}%`);
  setTxt('pfOverallPnl', `${{pnl >= 0 ? '+' : ''}}${{pnl.toFixed(2)}}u`, pnl > 0 ? '#86efac' : (pnl < 0 ? '#fca5a5' : '#f8fafc'));
  setTxt('pfOverallPending', String(ov.pending || 0));
  const pillP = document.getElementById('stepPillPerf');
  if (pillP && ov.graded) {{
    pillP.className = 'step-pill ' + (pnl >= 0 ? 'ok' : 'warn');
    pillP.textContent = `${{Number(ov.win_rate_pct || 0).toFixed(1)}}%`;
  }}

  const scopeVal = ((document.getElementById('pfScopeSelect') || {{}}).value || 'bet');
  const sc = (bd.scopes && bd.scopes[scopeVal]) ? bd.scopes[scopeVal] : bd;
  const hintEl = document.getElementById('pfScopeHint');
  if (hintEl) {{
    hintEl.innerHTML = scopeVal === 'bet'
      ? `Đang xem: <b>Chỉ kèo BET ≥ 8.0</b> (khớp 100% KPI tổng quan: <b>${{ov.graded || 0}}</b> kèo).`
      : (scopeVal === 'tg'
        ? `Đang xem: <b>Chỉ kèo đã gửi Telegram</b> (<b>${{ov.tg_graded || 0}}</b> trận đã chấm).`
        : `Đang xem: <b>Tất cả trận đã chấm</b> (gồm cả <b>${{ov.tracked_under8 || 0}}</b> kèo theo dõi / &lt; 8.0).`);
  }}

  const betOnlyBands = new Set(['9,0 trở lên', '8,5 – 8,9', '8,0 – 8,4']);
  const scoreRows = (sc.by_score || []).filter(r => scopeVal !== 'bet' || betOnlyBands.has(r.label));
  _renderAggRows('pfScoreBody', scoreRows);
  _renderAggRows('pfMarketBody', sc.by_market || []);

  const tbSM = document.getElementById('pfScoreMarketBody');
  if (tbSM) {{
    tbSM.innerHTML = '';
    const _fmtWr = (b) => (b && (b.wins + b.losses) > 0) ? `${{Number(b.win_rate_pct || 0).toFixed(1)}}%` : '—';
    const _wrCol = (b) => {{
      if (!b || (b.wins + b.losses) === 0) return '#64748b';
      const wr = Number(b.win_rate_pct || 0);
      return wr >= 58 ? '#86efac' : (wr >= 52 ? '#fde68a' : '#fca5a5');
    }};
    const _fmtPnl = (b) => {{
      if (!b || !b.graded) return '—';
      const p = Number(b.pnl_units || 0);
      return `${{p >= 0 ? '+' : ''}}${{p.toFixed(2)}}u`;
    }};
    const _pnlCol = (b) => {{
      if (!b || !b.graded) return '#64748b';
      const p = Number(b.pnl_units || 0);
      return p > 0 ? '#86efac' : (p < 0 ? '#fca5a5' : '#cbd5e1');
    }};
    for (const row of (sc.by_score_market || []).filter(r => scopeVal !== 'bet' || betOnlyBands.has(r.label))) {{
      const ah = row.ah || {{}}, ou = row.ou || {{}};
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td style="font-weight:700;color:#fbbf24;white-space:nowrap;">${{String(row.label || '')}}</td>
        <td style="white-space:nowrap;">${{ah.graded ? `${{ah.wins}}W-${{ah.losses}}L-${{ah.pushes}}P` : '—'}}</td>
        <td style="color:${{_wrCol(ah)}};font-weight:600;">${{_fmtWr(ah)}}</td>
        <td style="color:${{_pnlCol(ah)}};font-weight:600;">${{_fmtPnl(ah)}}</td>
        <td style="white-space:nowrap;">${{ou.graded ? `${{ou.wins}}W-${{ou.losses}}L-${{ou.pushes}}P` : '—'}}</td>
        <td style="color:${{_wrCol(ou)}};font-weight:600;">${{_fmtWr(ou)}}</td>
        <td style="color:${{_pnlCol(ou)}};font-weight:600;">${{_fmtPnl(ou)}}</td>
      `;
      tbSM.appendChild(tr);
    }}
  }}

  const _normTxt = s => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd').replace(/Đ/g, 'D').toLowerCase();
  const q2 = _normTxt(((document.getElementById('pfLgScSearch') || {{}}).value || '').trim());
  const b2 = ((document.getElementById('pfLgScBand') || {{}}).value || '').trim();
  const _esc = s => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const _mkLSRow = (firstCellHtml, bandLabel, bandStyle, r, isGroupHead) => {{
    const p = Number(r.pnl_units || 0);
    const wr = Number(r.win_rate_pct || 0);
    const ahW = Number(r.ah_wins || 0), ahL = Number(r.ah_losses || 0), ahG = Number(r.ah_graded || 0);
    const ahP = Math.max(0, ahG - ahW - ahL);
    const ahPnl = Number(r.ah_pnl || 0);
    const ahWr = (ahW + ahL) > 0 ? (ahW * 100 / (ahW + ahL)).toFixed(1) + '%' : '—';
    const ouW = Number(r.ou_wins || 0), ouL = Number(r.ou_losses || 0), ouG = Number(r.ou_graded || 0);
    const ouP = Math.max(0, ouG - ouW - ouL);
    const ouPnl = Number(r.ou_pnl || 0);
    const ouWr = (ouW + ouL) > 0 ? (ouW * 100 / (ouW + ouL)).toFixed(1) + '%' : '—';
    const ahTxt = ahG ? (`${{ahW}}W-${{ahL}}L` + (ahP > 0 ? `-${{ahP}}P` : '')) : '—';
    const ouTxt = ouG ? (`${{ouW}}W-${{ouL}}L` + (ouP > 0 ? `-${{ouP}}P` : '')) : '—';
    const ahTip = ahG ? `AH WR: ${{ahWr}} | AH PnL: ${{ahPnl >= 0 ? '+' : ''}}${{ahPnl.toFixed(2)}}u` : '';
    const ouTip = ouG ? `O/U WR: ${{ouWr}} | O/U PnL: ${{ouPnl >= 0 ? '+' : ''}}${{ouPnl.toFixed(2)}}u` : '';
    const ahBg = (pfLgSort === 'ah_wins_desc' && ahG) ? 'background:rgba(59,130,246,0.16);' : '';
    const ouBg = (pfLgSort === 'ou_wins_desc' && ouG) ? 'background:rgba(34,197,94,0.16);' : '';
    const tr = document.createElement('tr');
    if (isGroupHead) tr.style.background = 'rgba(30,41,59,0.55)';
    tr.innerHTML = `
      <td>${{firstCellHtml}}</td>
      <td style="white-space:nowrap;${{bandStyle}}">${{_esc(bandLabel)}}</td>
      <td>${{r.graded || 0}}</td>
      <td style="color:#86efac;font-weight:700;">${{r.wins || 0}}</td>
      <td style="color:#fca5a5;">${{r.losses || 0}}</td>
      <td>${{r.pushes || 0}}</td>
      <td title="${{_esc(ahTip)}}" style="white-space:nowrap;${{ahBg}}color:${{ahG ? (ahW >= ahL ? '#93c5fd' : '#fca5a5') : '#64748b'}};font-weight:600;">${{ahTxt}}</td>
      <td title="${{_esc(ouTip)}}" style="white-space:nowrap;${{ouBg}}color:${{ouG ? (ouW >= ouL ? '#86efac' : '#fca5a5') : '#64748b'}};font-weight:600;">${{ouTxt}}</td>
      <td style="color:${{wr >= 55 ? '#86efac' : (wr >= 48 ? '#fde68a' : '#fca5a5')}};font-weight:600;">${{wr.toFixed(1)}}%</td>
      <td style="color:${{p > 0 ? '#86efac' : (p < 0 ? '#fca5a5' : '#cbd5e1')}};font-weight:600;">${{p >= 0 ? '+' : ''}}${{p.toFixed(2)}}u</td>
    `;
    return tr;
  }};

  const _renderDimBody = (bodyId, rows, labelColor) => {{
    const tb = document.getElementById(bodyId);
    if (!tb) return;
    tb.innerHTML = '';
    if (!rows || !rows.length) {{
      tb.innerHTML = '<tr><td colspan="9" style="text-align:center;color:var(--muted);padding:10px;">Chưa có dữ liệu đã chấm.</td></tr>';
      return;
    }}
    for (const r of rows) {{
      const p = Number(r.pnl_units || 0);
      const wr = Number(r.win_rate_pct || 0);
      const ahW = Number(r.ah_wins || 0), ahL = Number(r.ah_losses || 0), ahG = Number(r.ah_graded || 0);
      const ahP = Math.max(0, ahG - ahW - ahL);
      const ouW = Number(r.ou_wins || 0), ouL = Number(r.ou_losses || 0), ouG = Number(r.ou_graded || 0);
      const ouP = Math.max(0, ouG - ouW - ouL);
      const ahTxt = ahG ? (`${{ahW}}W-${{ahL}}L` + (ahP > 0 ? `-${{ahP}}P` : '')) : '—';
      const ouTxt = ouG ? (`${{ouW}}W-${{ouL}}L` + (ouP > 0 ? `-${{ouP}}P` : '')) : '—';
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td style="font-weight:700;color:${{labelColor}};white-space:nowrap;">${{_esc(r.label || '')}}</td>
        <td>${{r.graded || 0}}</td>
        <td style="color:#86efac;font-weight:700;">${{r.wins || 0}}</td>
        <td style="color:#fca5a5;">${{r.losses || 0}}</td>
        <td>${{r.pushes || 0}}</td>
        <td style="white-space:nowrap;color:${{ahG ? (ahW >= ahL ? '#93c5fd' : '#fca5a5') : '#64748b'}};">${{ahTxt}}</td>
        <td style="white-space:nowrap;color:${{ouG ? (ouW >= ouL ? '#86efac' : '#fca5a5') : '#64748b'}};">${{ouTxt}}</td>
        <td style="color:${{wr >= 55 ? '#86efac' : (wr >= 48 ? '#fde68a' : '#fca5a5')}};font-weight:600;">${{wr.toFixed(1)}}%</td>
        <td style="color:${{p > 0 ? '#86efac' : (p < 0 ? '#fca5a5' : '#cbd5e1')}};font-weight:600;">${{p >= 0 ? '+' : ''}}${{p.toFixed(2)}}u</td>
      `;
      tb.appendChild(tr);
    }}
  }};
  const _renderGroupedBandTable = (bodyId, groups, nameKey, nameColor, selectedBand) => {{
    const tb = document.getElementById(bodyId);
    if (!tb) return;
    tb.innerHTML = '';
    const _mkRow = (nameTxt, bandLabel, bandStyle, r) => {{
      const p = Number(r.pnl_units || 0);
      const wr = Number(r.win_rate_pct || 0);
      const ahW = Number(r.ah_wins || 0), ahL = Number(r.ah_losses || 0), ahG = Number(r.ah_graded || 0);
      const ahP = Math.max(0, ahG - ahW - ahL);
      const ahPnl = Number(r.ah_pnl || 0);
      const ahWr = (ahW + ahL) > 0 ? (ahW * 100 / (ahW + ahL)).toFixed(1) + '%' : '—';
      const ouW = Number(r.ou_wins || 0), ouL = Number(r.ou_losses || 0), ouG = Number(r.ou_graded || 0);
      const ouP = Math.max(0, ouG - ouW - ouL);
      const ouPnl = Number(r.ou_pnl || 0);
      const ouWr = (ouW + ouL) > 0 ? (ouW * 100 / (ouW + ouL)).toFixed(1) + '%' : '—';
      const ahTxt = ahG ? (`${{ahW}}W-${{ahL}}L` + (ahP > 0 ? `-${{ahP}}P` : '')) : '—';
      const ouTxt = ouG ? (`${{ouW}}W-${{ouL}}L` + (ouP > 0 ? `-${{ouP}}P` : '')) : '—';
      const ahTip = ahG ? `AH WR: ${{ahWr}} | AH PnL: ${{ahPnl >= 0 ? '+' : ''}}${{ahPnl.toFixed(2)}}u` : '';
      const ouTip = ouG ? `O/U WR: ${{ouWr}} | O/U PnL: ${{ouPnl >= 0 ? '+' : ''}}${{ouPnl.toFixed(2)}}u` : '';
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td style="white-space:nowrap;"><b style="color:${{nameColor}};">${{_esc(nameTxt || '')}}</b></td>
        <td style="white-space:nowrap;${{bandStyle}}">${{_esc(bandLabel)}}</td>
        <td>${{r.graded || 0}}</td>
        <td style="color:#86efac;font-weight:700;">${{r.wins || 0}}</td>
        <td style="color:#fca5a5;">${{r.losses || 0}}</td>
        <td>${{r.pushes || 0}}</td>
        <td title="${{_esc(ahTip)}}" style="white-space:nowrap;color:${{ahG ? (ahW >= ahL ? '#93c5fd' : '#fca5a5') : '#64748b'}};font-weight:600;">${{ahTxt}}</td>
        <td title="${{_esc(ouTip)}}" style="white-space:nowrap;color:${{ouG ? (ouW >= ouL ? '#86efac' : '#fca5a5') : '#64748b'}};font-weight:600;">${{ouTxt}}</td>
        <td style="color:${{wr >= 55 ? '#86efac' : (wr >= 48 ? '#fde68a' : '#fca5a5')}};font-weight:600;">${{wr.toFixed(1)}}%</td>
        <td style="color:${{p > 0 ? '#86efac' : (p < 0 ? '#fca5a5' : '#cbd5e1')}};font-weight:600;">${{p >= 0 ? '+' : ''}}${{p.toFixed(2)}}u</td>
      `;
      return tr;
    }};
    let rendered = 0;
    for (const g of (groups || [])) {{
      const allBands = g.bands || [];
      if (selectedBand) {{
        const hit = allBands.find(b => b.score_band === selectedBand);
        if (!hit) continue;
        tb.appendChild(_mkRow(g[nameKey], hit.score_band, 'color:#fbbf24;font-weight:600;', hit));
        rendered++;
      }} else {{
        if (!allBands.length) continue;
        const lbl = allBands.length > 1 ? `Tổng (${{allBands.length}} mốc)` : allBands[0].score_band;
        const sty = allBands.length > 1 ? 'color:#93c5fd;font-weight:700;' : 'color:#fbbf24;font-weight:600;';
        tb.appendChild(_mkRow(g[nameKey], lbl, sty, g.total || {{}}));
        rendered++;
      }}
    }}
    if (!rendered) {{
      tb.innerHTML = '<tr><td colspan="10" style="text-align:center;color:var(--muted);padding:12px;">Chưa có dữ liệu phù hợp bộ lọc.</td></tr>';
    }}
  }};

  const dBand = ((document.getElementById('pfDateBand') || {{}}).value || '').trim();
  const mBand = ((document.getElementById('pfModelBand') || {{}}).value || '').trim();
  _renderGroupedBandTable('pfDateBody', sc.by_date_grouped || [], 'date', '#7dd3fc', dBand);
  _renderGroupedBandTable('pfModelBody', sc.by_model_grouped || [], 'model', '#d8b4fe', mBand);

  const tbLS = document.getElementById('pfLeagueScoreBody');
  if (tbLS) {{
    tbLS.innerHTML = '';
    const entries = [];
    for (const g of (sc.by_league_grouped || [])) {{
      if (q2 && !_normTxt(g.league).includes(q2)) continue;
      const bands = (g.bands || []).filter(b => !b2 || b.score_band === b2);
      if (!bands.length) continue;
      const m = b2 ? bands[0] : (g.total || {{}});
      if (pfLgSort === 'ah_wins_desc' && Number(m.ah_graded || 0) <= 0) continue;
      if (pfLgSort === 'ou_wins_desc' && Number(m.ou_graded || 0) <= 0) continue;
      entries.push({{ g, bands, m }});
    }}
    const _rate = (w, l) => (w + l) > 0 ? (w / (w + l)) : -1;
    entries.sort((a, b) => {{
      const ma = a.m, mb = b.m;
      if (pfLgSort === 'ah_wins_desc') {{
        return (Number(mb.ah_wins || 0) - Number(ma.ah_wins || 0))
          || (_rate(Number(mb.ah_wins || 0), Number(mb.ah_losses || 0)) - _rate(Number(ma.ah_wins || 0), Number(ma.ah_losses || 0)))
          || (Number(mb.ah_pnl || 0) - Number(ma.ah_pnl || 0))
          || (Number(mb.ah_graded || 0) - Number(ma.ah_graded || 0));
      }}
      if (pfLgSort === 'ou_wins_desc') {{
        return (Number(mb.ou_wins || 0) - Number(ma.ou_wins || 0))
          || (_rate(Number(mb.ou_wins || 0), Number(mb.ou_losses || 0)) - _rate(Number(ma.ou_wins || 0), Number(ma.ou_losses || 0)))
          || (Number(mb.ou_pnl || 0) - Number(ma.ou_pnl || 0))
          || (Number(mb.ou_graded || 0) - Number(ma.ou_graded || 0));
      }}
      if (pfLgSort === 'pnl_desc') {{
        return (Number(mb.pnl_units || 0) - Number(ma.pnl_units || 0))
          || (Number(mb.wins || 0) - Number(ma.wins || 0))
          || (Number(mb.graded || 0) - Number(ma.graded || 0));
      }}
      return (Number(mb.graded || 0) - Number(ma.graded || 0))
        || (Number(mb.pnl_units || 0) - Number(ma.pnl_units || 0));
    }});

    let rendered = 0;
    for (const {{ g, bands }} of entries) {{
      if (b2) {{
        const b = bands[0];
        tbLS.appendChild(_mkLSRow(`<b>${{_esc(g.league)}}</b>`, b.score_band, 'color:#fbbf24;font-weight:600;', b, false));
        rendered++;
      }} else {{
        const lbl = bands.length > 1 ? `Tổng (${{bands.length}} mốc)` : bands[0].score_band;
        const sty = bands.length > 1 ? 'color:#93c5fd;font-weight:700;' : 'color:#fbbf24;font-weight:600;';
        tbLS.appendChild(_mkLSRow(`<b>${{_esc(g.league)}}</b>`, lbl, sty, g.total || {{}}, false));
        rendered++;
      }}
    }}
    if (!rendered) {{
      tbLS.innerHTML = '<tr><td colspan="10" style="text-align:center;color:var(--muted);padding:12px;">Chưa có dữ liệu phù hợp bộ lọc.</td></tr>';
    }}
  }}
}}

let pfLgSort = 'graded_desc';
function setPfLgSort(mode) {{
  pfLgSort = mode || 'graded_desc';
  const map = {{
    graded_desc: 'pfSortGradedBtn',
    ah_wins_desc: 'pfSortAhBtn',
    ou_wins_desc: 'pfSortOuBtn',
    pnl_desc: 'pfSortPnlBtn',
  }};
  Object.entries(map).forEach(([k, id]) => {{
    const el = document.getElementById(id);
    if (el) el.className = (k === pfLgSort) ? 'blue' : 'sec';
  }});
  if (lastBreakdown) renderPerfBreakdown(lastBreakdown);
}}

async function rescanWatchLive(predId, tranDau) {{
  const lwBox = document.getElementById('liveWatchStatus');
  if (lwBox) {{
    lwBox.style.display = 'block';
    lwBox.className = 'status warn';
    lwBox.textContent = `⏳ Đang gửi lệnh quét Live trận ${{tranDau || ('#' + predId)}}...`;
  }}
  try {{
    const r = await apiFetch('api/bot/rescan-watch-live', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ pred_id: predId }})
    }});
    const d = await r.json();
    if (!d.ok && lwBox) {{
      lwBox.style.display = 'block';
      lwBox.className = 'status err';
      lwBox.textContent = `⚠️ ${{d.error || 'Không thể khởi chạy quét lại trận Live.'}}`;
    }}
  }} catch (e) {{
    if (lwBox) {{
      lwBox.style.display = 'block';
      lwBox.className = 'status err';
      lwBox.textContent = `⚠️ Lỗi kết nối: ${{e}}`;
    }}
  }}
  await pollBotStatus();
}}

async function pollBotStatus() {{
  try {{
    const r = await apiFetch('api/bot/status');
    const d = await r.json();
    if (d.ok) {{
      renderBotUi(d);
      if (d.breakdown) renderPerfBreakdown(d.breakdown);
    }}
  }} catch (e) {{}}
}}

function toggleAiscoreWebPanel() {{
  const el = document.getElementById('aiscoreWebPanel');
  if (!el) return;
  const open = (el.style.display === 'none' || !el.style.display);
  el.style.display = open ? 'block' : 'none';
  if (open) loadOpenPredictions();
}}

async function openGradePanelForMatch(predId) {{
  switchStep(4);
  const el = document.getElementById('aiscoreWebPanel');
  if (el) el.style.display = 'block';
  await loadOpenPredictions();
  const targetRow = document.querySelector(`#openPredsBody tr[data-pred-id="${{predId}}"]`);
  if (targetRow) {{
    targetRow.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
    targetRow.style.outline = '2px solid #f59e0b';
    targetRow.style.background = 'rgba(245,158,11,0.12)';
    setTimeout(() => {{
      targetRow.style.outline = '';
      targetRow.style.background = '';
    }}, 3500);
  }} else {{
    const box = document.getElementById('openPredsBox');
    if (box) box.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
  }}
}}

function _compressImageToJpegB64(file, maxWidth = 1400, quality = 0.82) {{
  return new Promise((resolve, reject) => {{
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('Không đọc được file ảnh.'));
    reader.onload = () => {{
      const img = new Image();
      img.onerror = () => reject(new Error('File không phải ảnh hợp lệ.'));
      img.onload = () => {{
        let w = img.width, h = img.height;
        if (w > maxWidth) {{
          h = Math.round(h * maxWidth / w);
          w = maxWidth;
        }}
        const cv = document.createElement('canvas');
        cv.width = w;
        cv.height = h;
        const ctx = cv.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, w, h);
        ctx.drawImage(img, 0, 0, w, h);
        resolve(cv.toDataURL('image/jpeg', quality));
      }};
      img.src = reader.result;
    }};
    reader.readAsDataURL(file);
  }});
}}

async function handleAiscoreImages(fileList) {{
  const files = Array.from(fileList || []).filter(f => f && String(f.type || '').startsWith('image/'));
  if (!files.length) return;
  const st = document.getElementById('aiscoreOcrStatus');
  const ta = document.getElementById('aiscoreWebText');
  if (st) {{
    st.style.display = 'block';
    st.className = 'status';
    st.style.whiteSpace = 'pre-wrap';
  }}
  const collected = [];
  let errs = [];
  for (let i = 0; i < files.length; i++) {{
    if (st) st.textContent = `⏳ Đang đọc ảnh ${{i + 1}}/${{files.length}} bằng Gemini Vision...`;
    try {{
      const dataUrl = await _compressImageToJpegB64(files[i], 1400, 0.82);
      const r = await apiFetch('api/bot/aiscore-web-ocr', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ image_b64: dataUrl, mime_type: 'image/jpeg' }}),
      }});
      const d = await r.json();
      if (!d.ok) {{
        errs.push(`Ảnh ${{i + 1}}: ${{d.error || 'Lỗi OCR'}}`);
      }} else {{
        for (const ln of (d.lines || [])) collected.push(ln);
      }}
    }} catch (e) {{
      errs.push(`Ảnh ${{i + 1}}: ${{e.message || e}}`);
    }}
  }}
  const inp = document.getElementById('aiscoreWebImgInput');
  if (inp) inp.value = '';
  if (collected.length && ta) {{
    const prev = (ta.value || '').trim();
    const uniq = Array.from(new Set([...(prev ? prev.split('\\n').map(x => x.trim()).filter(Boolean) : []), ...collected]));
    ta.value = uniq.join('\\n');
  }}
  if (st) {{
    if (collected.length) {{
      st.className = errs.length ? 'status warn' : 'status ok';
      st.textContent = `✅ Đã đọc ${{collected.length}} trận từ ${{files.length}} ảnh.` + (errs.length ? ('\\nCảnh báo: ' + errs.join(' | ')) : '');
      await previewAiscoreWeb();
    }} else {{
      st.className = 'status err';
      st.textContent = errs.length ? errs.join('\\n') : 'Không nhận diện được trận FT nào trong ảnh.';
    }}
  }}
}}

document.addEventListener('paste', (ev) => {{
  const panel = document.getElementById('aiscoreWebPanel');
  if (!panel || panel.style.display === 'none') return;
  const items = Array.from((ev.clipboardData && ev.clipboardData.items) || []);
  const imgFiles = items.filter(it => it.type && it.type.startsWith('image/')).map(it => it.getAsFile()).filter(Boolean);
  if (imgFiles.length) {{
    ev.preventDefault();
    handleAiscoreImages(imgFiles);
  }}
}});

function _renderOpenPredictions(rows) {{
  const tb = document.getElementById('openPredsBody');
  if (!tb) return;
  tb.innerHTML = '';
  if (!rows || !rows.length) {{
    tb.innerHTML = '<tr><td colspan="12" style="text-align:center;color:#86efac;padding:10px;">✅ Không còn trận nào đang mở!</td></tr>';
    return;
  }}
  const _esc = s => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const _tlStyle = tl => {{
    const k = String(tl || '').trim().toLowerCase();
    if (k === 'dynamic') return 'color:#34d399;border-color:rgba(52,211,153,.45);background:rgba(52,211,153,.12);';
    if (k === 'medium') return 'color:#38bdf8;border-color:rgba(56,189,248,.45);background:rgba(56,189,248,.12);';
    if (k === 'low') return 'color:#fbbf24;border-color:rgba(251,191,36,.45);background:rgba(251,191,36,.12);';
    if (k.includes('mặc định') || k.includes('default')) return 'color:#a5b4fc;border-color:rgba(165,180,252,.45);background:rgba(165,180,252,.12);';
    return 'color:#94a3b8;border-color:rgba(148,163,184,.35);background:rgba(148,163,184,.10);';
  }};
  const _openAiBadge = (mRaw, tRaw) => {{
    const m = String(mRaw || '').trim();
    const tl = String(tRaw || '').trim();
    const ml = m.toLowerCase();
    const isDyn = tl.toLowerCase().includes('dynamic');
    let cls = 'ai-static', lbl = '—';
    if (ml.includes('helium')) {{ cls = 'ai-he'; lbl = '✦ He'; }}
    else if (ml.includes('hydrogen') || ml.includes('4-h')) {{ cls = 'ai-h4'; lbl = '◈ H4'; }}
    else if (ml.includes('3.8')) {{ cls = 'ai-38'; lbl = '⚡3.8'; }}
    else if (ml.includes('3.6')) {{ cls = 'ai-36'; lbl = '⚡3.6'; }}
    else if (ml.includes('3.5') && ml.includes('lite')) {{ cls = 'ai-lite'; lbl = '◦ L3.5'; }}
    else if (ml.includes('3.1') && ml.includes('lite')) {{ cls = 'ai-lite'; lbl = '◦ L3.1'; }}
    else if (ml.includes('lite')) {{ cls = 'ai-lite'; lbl = '◦ L'; }}
    else if (ml.includes('3.5')) {{ cls = 'ai-35'; lbl = '⚡3.5'; }}
    else if (ml.includes('fallback') || ml.includes('tĩnh')) {{ cls = 'ai-static'; lbl = '⚙ Tĩnh'; }}
    else if (m) {{ cls = 'ai-lite'; lbl = _esc(m.slice(0, 8)); }}
    const dynSup = isDyn ? '<sup>⁺</sup>' : '';
    const tip = m ? `${{m}}${{tl && tl !== '—' ? ' · Suy nghĩ: ' + tl : ''}}` : (tl || 'Không rõ model');
    return `<span class="ai-chip ${{cls}}" title="${{_esc(tip)}}">${{lbl}}${{dynSup}}</span>`;
  }};
  for (const r of rows) {{
    const isPend = r.status === 'PENDING';
    const mdl = r.model_used || '—';
    const tl = r.thinking_level || '—';
    const sc = Number(r.diem_tin_cay);
    const scTxt = (Number.isFinite(sc) && sc > 0) ? `${{sc.toFixed(1)}}/10` : '—';
    const scStyle = (Number.isFinite(sc) && sc >= 8.5)
      ? 'color:#4ade80;border-color:rgba(74,222,128,.45);background:rgba(74,222,128,.12);'
      : (Number.isFinite(sc) && sc >= 8.0)
        ? 'color:#38bdf8;border-color:rgba(56,189,248,.45);background:rgba(56,189,248,.12);'
        : (Number.isFinite(sc) && sc >= 7.5)
          ? 'color:#fbbf24;border-color:rgba(251,191,36,.45);background:rgba(251,191,36,.12);'
          : 'color:#94a3b8;border-color:rgba(148,163,184,.35);background:rgba(148,163,184,.10);';
    const tr = document.createElement('tr');
    tr.setAttribute('data-pred-id', String(r.pred_id));
    tr.innerHTML = `
      <td style="font-weight:700;color:${{isPend ? '#fbbf24' : '#94a3b8'}};">#${{r.pred_id}}</td>
      <td style="white-space:nowrap;font-size:11.5px;">${{_esc((r.match_date || '').slice(5))}}</td>
      <td style="font-size:12px;"><b>${{_esc(r.tran_dau)}}</b></td>
      <td style="font-size:11.5px;color:#cbd5e1;">${{_esc(r.giai_dau || '—')}}</td>
      <td style="font-size:11.5px;color:#93c5fd;">${{_esc(r.keo_chinh)}}</td>
      <td style="white-space:nowrap;"><span style="display:inline-block;padding:2px 7px;border-radius:999px;border:1px solid;font-size:11px;font-weight:700;${{scStyle}}">${{scTxt}}</span></td>
      <td style="white-space:nowrap;text-align:center;">${{_openAiBadge(mdl, tl)}}</td>
      <td style="font-size:11px;font-weight:700;color:${{isPend ? '#fde68a' : '#64748b'}};">${{isPend ? 'PENDING' : 'WATCH'}}</td>
      <td><input id="mgFt_${{r.pred_id}}" type="text" placeholder="2-1" style="width:46px;padding:3px 5px;font-size:11.5px;" /></td>
      <td><input id="mgHt_${{r.pred_id}}" type="text" placeholder="1-0" style="width:46px;padding:3px 5px;font-size:11.5px;" /></td>
      <td><input id="mgCo_${{r.pred_id}}" type="text" placeholder="6-4" style="width:46px;padding:3px 5px;font-size:11.5px;" /></td>
      <td style="white-space:nowrap;">
        <button style="padding:3px 7px;font-size:11px;" onclick="submitManualGrade(${{r.pred_id}}, false)">✅ Chấm</button>
        <button class="sec" style="padding:3px 7px;font-size:11px;margin-left:3px;" onclick="submitManualGrade(${{r.pred_id}}, true)">✖ Bỏ</button>
      </td>
    `;
    tb.appendChild(tr);
  }}
}}

async function loadOpenPredictions() {{
  try {{
    const r = await apiFetch('api/bot/open-predictions');
    const d = await r.json();
    if (d.ok) _renderOpenPredictions(d.rows || []);
  }} catch (e) {{}}
}}

async function submitManualGrade(pid, dismiss) {{
  const ft = ((document.getElementById('mgFt_' + pid) || {{}}).value || '').trim();
  const ht = ((document.getElementById('mgHt_' + pid) || {{}}).value || '').trim();
  const co = ((document.getElementById('mgCo_' + pid) || {{}}).value || '').trim();
  if (!dismiss && !ft) {{
    alert('Hãy nhập tỷ số FT trước khi bấm Chấm (ví dụ: 2-1).');
    return;
  }}
  if (dismiss && !confirm(`Bỏ qua kèo #${{pid}} (đánh dấu VOID, không tính Winrate/PnL/DNA)?`)) return;
  const r = await apiFetch('api/bot/manual-grade', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ pred_id: pid, score_ft: ft, score_ht: ht, corners_ft: co, dismiss: !!dismiss, push_to_sheet: false }}),
  }});
  const d = await r.json();
  const box = document.getElementById('aiscoreWebStatus');
  if (box) {{
    box.style.display = 'block';
    box.className = d.ok ? 'status ok' : 'status err';
    if (!d.ok) {{
      box.textContent = d.error || 'Lỗi chấm thủ công.';
    }} else if (d.dismissed) {{
      box.textContent = `✅ Đã bỏ qua kèo #${{pid}} (VOID).`;
    }} else {{
      const g = d.graded || {{}};
      box.textContent = `✅ Đã chấm [#${{pid}}] ${{g.tran_dau}} | FT ${{g.score_ft}} → ${{g.outcome}}${{g.tracked_only ? ' (DNA only)' : ` (${{Number(g.pnl_units || 0) >= 0 ? '+' : ''}}${{Number(g.pnl_units || 0).toFixed(2)}}u)`}}. ${{d.sheet_note || ''}}`;
    }}
  }}
  if (d.ok) {{
    if (d.open_predictions) _renderOpenPredictions(d.open_predictions);
    if (d.breakdown) renderPerfBreakdown(d.breakdown);
    await pollBotStatus();
  }}
}}

function _renderAiscoreWebMsg(d) {{
  const box = document.getElementById('aiscoreWebStatus');
  if (!box) return;
  box.style.display = 'block';
  if (!d.ok) {{
    box.className = 'status err';
    box.textContent = d.error || 'Lỗi đối chiếu kết quả.';
    return;
  }}
  const rows = d.matched || [];
  if (!rows.length) {{
    box.className = 'status warn';
    box.style.whiteSpace = 'pre-wrap';
    const smp = (d.parsed_sample || []).length ? ('\\nCác trận đã đọc: ' + d.parsed_sample.join(' | ')) : '';
    const tip = '\\n💡 Mẹo: Web aiscore.com chỉ tải ~20 trận đang hiển thị quanh vị trí cuộn khi Ctrl+A/C. Hãy cuộn đúng tới nhóm trận cần chốt rồi copy, hoặc chụp ảnh màn hình dán (Ctrl+V) để OCR đọc đủ FT + HT + Góc.';
    box.textContent = `Đã đọc ${{d.parsed_count || 0}} trận từ văn bản nhưng chưa khớp với kèo PENDING/WATCH_LIVE nào đang mở.` + smp + tip;
    return;
  }}
  const lines = rows.map(r => `[#${{r.pred_id}}] ${{r.tran_dau}} | FT ${{r.score_ft}}${{r.score_ht ? ` (HT ${{r.score_ht}})` : ''}}${{r.corners_ft ? ` | Góc ${{r.corners_ft}}` : ''}} → ${{r.outcome}}${{r.tracked_only ? ' (DNA only)' : ` (${{Number(r.pnl_units || 0) >= 0 ? '+' : ''}}${{Number(r.pnl_units || 0).toFixed(2)}}u)`}}`).join('\\n');
  box.className = 'status ok';
  box.style.whiteSpace = 'pre-wrap';
  box.textContent = (d.applied ? `✅ Đã chốt ${{rows.length}} trận & cập nhật DNA! ${{d.sheet_note || ''}}` : `🔎 Xem trước khớp ${{rows.length}}/${{d.parsed_count || 0}} trận (bấm "✅ Chốt kết quả & Cập nhật DNA" để lưu):`) + '\\n' + lines;
}}

async function previewAiscoreWeb() {{
  const txt = (document.getElementById('aiscoreWebText') || {{}}).value || '';
  if (!txt.trim()) {{ alert('Hãy dán nội dung từ tab Finished trên aiscore.com trước.'); return; }}
  const r = await apiFetch('api/bot/aiscore-web-preview', {{
    method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: JSON.stringify({{ text: txt }})
  }});
  const d = await r.json();
  _renderAiscoreWebMsg(d);
}}

async function applyAiscoreWeb() {{
  const txt = (document.getElementById('aiscoreWebText') || {{}}).value || '';
  if (!txt.trim()) {{ alert('Hãy dán nội dung từ tab Finished trên aiscore.com trước.'); return; }}
  const r = await apiFetch('api/bot/aiscore-web-apply', {{
    method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: JSON.stringify({{ text: txt, push_to_sheet: false }})
  }});
  const d = await r.json();
  _renderAiscoreWebMsg(d);
  if (d.ok && d.applied) {{
    if ((d.matched || []).length > 0) {{
      const ta = document.getElementById('aiscoreWebText');
      if (ta) ta.value = '';
      const ocrSt = document.getElementById('aiscoreOcrStatus');
      if (ocrSt) ocrSt.style.display = 'none';
    }}
    if (d.breakdown) renderPerfBreakdown(d.breakdown);
    await loadOpenPredictions();
    await pollBotStatus();
  }}
}}

async function syncBotDna() {{
  const btn = document.getElementById('dnaPullBtn');
  const st = document.getElementById('dnaActionStatus');
  if (btn) btn.disabled = true;
  if (st) {{
    st.style.display = 'block';
    st.className = 'status';
    st.textContent = '⏳ Đang kéo toàn bộ Kho ADN từ Google Sheet về SQLite...';
  }}
  try {{
    const r = await apiFetch('api/bot/sync-dna', {{ method: 'POST' }});
    const d = await r.json();
    if (!d.ok) {{
      if (st) {{ st.className = 'status err'; st.textContent = '⚠️ ' + (d.error || 'Lỗi đồng bộ kho ADN'); }}
      else alert(d.error || 'Lỗi đồng bộ kho ADN');
    }} else if (st) {{
      st.className = 'status ok';
      st.textContent = `✅ Đã kéo xong từ Google Sheet (${{d.updated_at || ''}}) — lưu bền vững vào SQLite.`;
    }}
    await pollBotStatus();
    await loadDnaList();
  }} finally {{
    if (btn) btn.disabled = false;
  }}
}}

let dnaItemsCache = [];
let dnaSearchTimer = null;
let dnaSortBy = 'updated';

function setDnaSort(mode) {{
  dnaSortBy = mode || 'updated';
  const btnMap = {{
    matches_desc: 'dnaSortMatchesBtn',
    stable_desc: 'dnaSortStableBtn',
    updated: 'dnaSortUpdatedBtn',
  }};
  Object.entries(btnMap).forEach(([k, id]) => {{
    const el = document.getElementById(id);
    if (el) el.className = (k === dnaSortBy) ? 'blue' : 'sec';
  }});
  loadDnaList();
}}

function debouncedLoadDna() {{
  if (dnaSearchTimer) clearTimeout(dnaSearchTimer);
  dnaSearchTimer = setTimeout(() => loadDnaList(), 250);
}}

async function loadDnaList() {{
  const q = encodeURIComponent(((document.getElementById('dnaSearch') || {{}}).value || '').trim());
  const src = encodeURIComponent(((document.getElementById('dnaSourceFilter') || {{}}).value || 'all').trim());
  const srt = encodeURIComponent(dnaSortBy || 'updated');
  try {{
    const r = await apiFetch(`api/dna/list?q=${{q}}&source=${{src}}&sort=${{srt}}&limit=250`);
    const d = await r.json();
    if (!d.ok) return;
    const c = d.counts || {{}};
    const setT = (id, v) => {{ const el = document.getElementById(id); if (el) el.textContent = String(v); }};
    setT('dnaCntAll', c.all || 0);
    setT('dnaCntCurated', c.curated || 0);
    setT('dnaCntAuto', c.auto || 0);
    setT('dnaCntBot', c.bot_accumulated || 0);
    const pillD = document.getElementById('stepPillDna');
    if (pillD) {{ pillD.className = 'step-pill ok'; pillD.textContent = `${{c.all || 0}} đội`; }}

    dnaItemsCache = d.items || [];
    const tb = document.getElementById('dnaTableBody');
    if (!tb) return;
    tb.innerHTML = '';
    for (const item of dnaItemsCache) {{
      const tr = document.createElement('tr');
      const shortCell = (txt, maxW) => {{
        const td = document.createElement('td');
        const s = String(txt || '—');
        td.textContent = s;
        if (maxW) {{ td.style.maxWidth = maxW; td.style.overflow = 'hidden'; td.style.textOverflow = 'ellipsis'; td.title = s; }}
        return td;
      }};
      const tdName = shortCell(item.team_name, '190px'); tdName.style.fontWeight = '700';
      const tdSrc = document.createElement('td');
      const b = document.createElement('span');
      b.className = 'badge ' + (item.source === 'curated' ? 'b-gold' : (item.source === 'bot_accumulated' ? 'b-over' : 'b-under'));
      b.textContent = item.source === 'curated' ? 'Tuyển chọn' : (item.source === 'bot_accumulated' ? 'Bot' : 'Tự động');
      tdSrc.appendChild(b);

      const tdAct = document.createElement('td');
      const eBtn = document.createElement('button');
      eBtn.className = 'sec';
      eBtn.style.cssText = 'padding:4px 8px;font-size:11.5px;min-height:auto;margin-right:4px;';
      eBtn.textContent = '✏️ Sửa';
      eBtn.onclick = () => openDnaEditor(item);
      const dBtn = document.createElement('button');
      dBtn.className = 'danger';
      dBtn.style.cssText = 'padding:4px 8px;font-size:11.5px;min-height:auto;';
      dBtn.textContent = '🗑️';
      dBtn.title = 'Xóa khỏi SQLite';
      dBtn.onclick = () => deleteDnaRecord(item);
      tdAct.appendChild(eBtn);
      tdAct.appendChild(dBtn);

      tr.appendChild(tdName);
      tr.appendChild(tdSrc);
      tr.appendChild(shortCell(item.league, '160px'));
      const tdMatches = shortCell(item.matches_tracked);
      if (Number(item.matches_tracked || 0) >= 3) {{
        tdMatches.style.fontWeight = '700';
        tdMatches.style.color = '#86efac';
      }}
      tr.appendChild(tdMatches);
      const tdStab = document.createElement('td');
      tdStab.style.whiteSpace = 'nowrap';
      const scVal = Number(item.stability_score || 0);
      const scLbl = String(item.stability_label || 'Mới');
      const sb = document.createElement('span');
      sb.className = 'badge ' + (scLbl === 'Rất ổn định' ? 'b-gold' : (scLbl === 'Ổn định' ? 'b-over' : (scLbl === 'Trung bình' ? 'b-under' : '')));
      if (scLbl === 'Mới') sb.style.cssText = 'background:#1e293b;color:#94a3b8;';
      sb.textContent = `${{scVal}} · ${{scLbl}}`;
      const pw = Number(item.pred_wins || 0), pl = Number(item.pred_losses || 0);
      sb.title = `Số trận: ${{item.matches_tracked || 0}} | Điểm ổn định: ${{scVal}}/100` + ((pw + pl) > 0 ? ` | Kèo Bot: ${{pw}}W-${{pl}}L` : '');
      tdStab.appendChild(sb);
      tr.appendChild(tdStab);
      tr.appendChild(shortCell(item.handicap_dna, '220px'));
      tr.appendChild(shortCell(item.goal_tempo_dna, '220px'));
      tr.appendChild(shortCell(item.corner_dna, '190px'));
      tr.appendChild(shortCell(item.next_match_rule, '220px'));
      tr.appendChild(shortCell(String(item.updated_at || '').slice(5, 16)));
      tr.appendChild(tdAct);
      tb.appendChild(tr);
    }}
  }} catch (e) {{}}
}}

function openDnaEditor(item) {{
  const box = document.getElementById('dnaEditorBox');
  if (!box) return;
  box.style.display = 'block';
  const title = document.getElementById('dnaEditorTitle');
  if (item) {{
    if (title) title.textContent = `✏️ Sửa ADN: ${{item.team_name}} (${{item.source}})`;
    document.getElementById('dnaEdNorm').value = item.norm_name || '';
    document.getElementById('dnaEdName').value = item.team_name || '';
    document.getElementById('dnaEdLeague').value = item.league || '';
    document.getElementById('dnaEdSource').value = item.source || 'curated';
    document.getElementById('dnaEdMatches').value = String(item.matches_tracked || 1);
    document.getElementById('dnaEdHdp').value = item.handicap_dna || '';
    document.getElementById('dnaEdGoal').value = item.goal_tempo_dna || '';
    document.getElementById('dnaEdCorner').value = item.corner_dna || '';
    document.getElementById('dnaEdRule').value = item.next_match_rule || '';
    document.getElementById('dnaEdEvidence').value = item.evidence_log || '';
  }} else {{
    if (title) title.textContent = '➕ Thêm hồ sơ ADN đội bóng mới';
    ['dnaEdNorm','dnaEdName','dnaEdLeague','dnaEdHdp','dnaEdGoal','dnaEdCorner','dnaEdRule','dnaEdEvidence'].forEach(id => {{ document.getElementById(id).value = ''; }});
    document.getElementById('dnaEdSource').value = 'curated';
    document.getElementById('dnaEdMatches').value = '1';
  }}
  box.scrollIntoView({{ behavior: 'smooth', block: 'nearest' }});
}}

function closeDnaEditor() {{
  const box = document.getElementById('dnaEditorBox');
  if (box) box.style.display = 'none';
}}

async function saveDnaRecord(andPush) {{
  const payload = {{
    norm_name: document.getElementById('dnaEdNorm').value.trim(),
    team_name: document.getElementById('dnaEdName').value.trim(),
    league: document.getElementById('dnaEdLeague').value.trim(),
    source: document.getElementById('dnaEdSource').value || 'curated',
    matches_tracked: parseInt(document.getElementById('dnaEdMatches').value || '1', 10),
    handicap_dna: document.getElementById('dnaEdHdp').value.trim(),
    goal_tempo_dna: document.getElementById('dnaEdGoal').value.trim(),
    corner_dna: document.getElementById('dnaEdCorner').value.trim(),
    next_match_rule: document.getElementById('dnaEdRule').value.trim(),
    evidence_log: document.getElementById('dnaEdEvidence').value.trim(),
    push_to_sheet: !!andPush,
  }};
  const st = document.getElementById('dnaActionStatus');
  if (!payload.team_name) {{ alert('Vui lòng nhập tên đội bóng.'); return; }}
  const r = await apiFetch('api/dna/save', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify(payload)
  }});
  const d = await r.json();
  if (!d.ok) {{
    if (st) {{ st.style.display = 'block'; st.className = 'status err'; st.textContent = '⚠️ ' + (d.error || 'Lỗi lưu ADN'); }}
    return;
  }}
  if (st) {{
    st.style.display = 'block';
    st.className = 'status ok';
    st.textContent = `✅ Đã lưu ADN đội "${{payload.team_name}}" vào SQLite` + (d.sheet_pushed ? ` & đẩy ${{d.sheet_pushed}} đội lên Ho_So_ADN_Tu_Dong!` : '!');
  }}
  closeDnaEditor();
  await loadDnaList();
}}

async function deleteDnaRecord(item) {{
  if (!confirm(`Xóa hồ sơ ADN "${{item.team_name}}" (${{item.source}}) khỏi SQLite?`)) return;
  const r = await apiFetch('api/dna/delete', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ norm_name: item.norm_name, source: item.source }})
  }});
  const d = await r.json();
  if (!d.ok) alert(d.error || 'Không thể xóa');
  await loadDnaList();
}}

async function pushDnaSheet() {{
  const btn = document.getElementById('dnaPushBtn');
  const st = document.getElementById('dnaActionStatus');
  if (btn) btn.disabled = true;
  if (st) {{ st.style.display = 'block'; st.className = 'status'; st.textContent = '⏳ Đang đẩy toàn bộ Kho ADN lên Google Sheet (Ho_So_ADN_Tu_Dong)...'; }}
  try {{
    const r = await apiFetch('api/dna/push-sheet', {{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: '{{}}' }});
    const d = await r.json();
    if (d.ok && st) {{
      st.className = 'status ok';
      st.textContent = `✅ Đã đồng bộ ${{d.pushed || 0}} hồ sơ ADN lên Google Sheet (Ho_So_ADN_Tu_Dong).`;
    }} else if (st) {{
      st.className = 'status err';
      st.textContent = '⚠️ ' + (d.error || 'Lỗi đẩy Google Sheet');
    }}
  }} finally {{
    if (btn) btn.disabled = false;
  }}
}}

async function analyzeCollectedMatches(switchToBot) {{
  for (const btnId of ['botAnalyzeCollectedBtn']) {{
    const el = document.getElementById(btnId);
    if (el) el.disabled = true;
  }}
  try {{
    const r = await apiFetch('api/bot/predict', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ source: 'aiscore', sync_sheet_first: false, send_telegram: true, use_cfg_tg: true }})
    }});
    const d = await r.json();
    if (!d.ok) {{
      alert(d.error || 'Không thể phân tích các trận đã thu thập');
    }} else if (switchToBot) {{
      switchStep(3);
    }}
    await pollBotStatus();
  }} finally {{
    await pollBotStatus();
  }}
}}

async function runBotPredict() {{
  const source = (document.getElementById('botSource') || {{}}).value || 'combined';
  const sendTg = document.getElementById('botSendTg') ? document.getElementById('botSendTg').checked : true;
  const r = await apiFetch('api/bot/predict', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ source, sync_sheet_first: false, send_telegram: sendTg }})
  }});
  const d = await r.json();
  if (!d.ok) alert(d.error || 'Không thể chạy Bot Dự Đoán');
  await pollBotStatus();
}}

async function sendBotTelegram() {{
  const btn = document.getElementById('botTgBtn');
  if (btn) btn.disabled = true;
  try {{
    const r = await apiFetch('api/bot/send-telegram', {{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: '{{}}' }});
    const d = await r.json();
    if (d.ok) alert('Đã gửi kết quả dự đoán bóng đá lên Telegram thành công!');
    else alert(d.error || 'Lỗi gửi Telegram');
    await pollBotStatus();
  }} finally {{
    if (btn) btn.disabled = false;
  }}
}}

async function toggleFootballTgUser(chatId, enabled) {{
  const r = await apiFetch('api/bot/tg-recipients', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ action: 'toggle', chat_id: chatId, enabled: !!enabled }})
  }});
  const d = await r.json();
  if (!d.ok) alert(d.error || 'Lỗi cập nhật phân quyền Telegram');
  await pollBotStatus();
}}

async function addFootballTgUser() {{
  const label = (document.getElementById('tgAddLabel') || {{}}).value.trim();
  const chatId = (document.getElementById('tgAddChatId') || {{}}).value.trim();
  if (!chatId) {{ alert('Vui lòng nhập Chat ID Telegram.'); return; }}
  const r = await apiFetch('api/bot/tg-recipients', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ action: 'add', label, chat_id: chatId }})
  }});
  const d = await r.json();
  if (d.ok) {{
    document.getElementById('tgAddLabel').value = '';
    document.getElementById('tgAddChatId').value = '';
  }} else {{
    alert(d.error || 'Không thể thêm tài khoản');
  }}
  await pollBotStatus();
}}

async function removeFootballTgUser(chatId) {{
  const r = await apiFetch('api/bot/tg-recipients', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ action: 'remove', chat_id: chatId }})
  }});
  const d = await r.json();
  if (!d.ok) alert(d.error || 'Không thể xóa tài khoản');
  await pollBotStatus();
}}

const PRIMARY_MODEL_OPTIONS = {{
  free: [
    {{ value: 'gemini-3.5-flash', label: '⚡ Gemini 3.5 Flash ($0 · Free)' }},
    {{ value: 'gemini-3.6-flash', label: '⚡ Gemini 3.6 Flash ($0 · Free)' }},
    {{ value: 'gemini-3.8-flash', label: '⚡ Gemini 3.8 Flash ($0 · Free)' }},
    {{ value: 'gemini-4-hydrogen', label: '◈ Gemini 4 Hydrogen ($0 · Free)' }},
    {{ value: 'gemini-3.5-flash-lite', label: '◦ Gemini 3.5 Flash-Lite ($0 · Free)' }},
  ],
  paid: [
    {{ value: 'gemini-3.5-flash', label: '⚡ Gemini 3.5 Flash ($1.5/$9 · ~$0.04-0.11/lượt)' }},
    {{ value: 'gemini-3.6-flash', label: '⚡ Gemini 3.6 Flash ($1.5/$7.5 · ~$0.03-0.09/lượt)' }},
    {{ value: 'gemini-3.8-flash', label: '⚡ Gemini 3.8 Flash ($1.5/$7.5 · ~$0.03-0.09/lượt)' }},
    {{ value: 'gemini-4-hydrogen', label: '◈ Gemini 4 Hydrogen ($1.5/$7.5 · ~$0.03-0.09/lượt)' }},
    {{ value: 'gemini-helium', label: '✦ Gemini Helium ($1.5/$7.5 · ~$0.04-0.10/lượt)' }},
  ],
}};

function resolveConfigKeyTier(cfg) {{
  const t = String((cfg && cfg.primary_key_tier) || '').trim().toLowerCase();
  if (t === 'free' || t === 'paid' || t === 'paid_unlimited') return t;
  const pm = String((cfg && cfg.primary_model) || '').trim().toLowerCase();
  if (pm === 'gemini-helium-unlimited') return 'paid_unlimited';
  if (pm === 'gemini-helium') return 'paid';
  if (pm === 'gemini-3.5-flash' || pm === 'gemini-3.6-flash' || pm === 'gemini-3.8-flash' || pm === 'gemini-4-hydrogen' || pm === 'gemini-3.5-flash-lite') return 'free';
  return 'paid';
}}

function populatePrimaryModelOptions(tier, preferredModel) {{
  const elMod = document.getElementById('botPrimaryModel');
  if (!elMod) return;
  const isFree = (tier === 'free');
  const opts = isFree ? PRIMARY_MODEL_OPTIONS.free : PRIMARY_MODEL_OPTIONS.paid;
  let want = String(preferredModel || '').trim().toLowerCase();
  if (want === 'gemini-helium-unlimited') want = 'gemini-helium';
  elMod.innerHTML = '';
  for (const o of opts) {{
    const opt = document.createElement('option');
    opt.value = o.value;
    opt.textContent = o.label;
    elMod.appendChild(opt);
  }}
  if (opts.some(o => o.value === want)) {{
    elMod.value = want;
  }} else {{
    elMod.value = isFree ? 'gemini-3.5-flash' : (want ? 'gemini-3.5-flash' : 'gemini-helium');
  }}
}}

function onKeyTierChange(autoSave) {{
  const elTier = document.getElementById('botKeyTier');
  const elMod = document.getElementById('botPrimaryModel');
  const tier = (elTier && elTier.value) || 'paid';
  const curMod = (elMod && elMod.value) || '';
  populatePrimaryModelOptions(tier, curMod);
  if (autoSave) saveBotConfig(true);
}}

async function saveBotConfig(silent) {{
  const payload = {{
    auto_prematch_45m: true,
    auto_after_scan: true,
    auto_enabled: false,
    interval_min: 60,
    min_score_telegram: parseFloat((document.getElementById('botMinScore') || {{}}).value || '8.0'),
    min_score_ah_telegram: parseFloat((document.getElementById('botMinScoreAh') || {{}}).value || '8.5'),
    min_score_live_telegram: parseFloat((document.getElementById('botMinScoreLive') || {{}}).value || '7.6'),
    default_source: 'combined',
    primary_key_tier: (document.getElementById('botKeyTier') || {{}}).value || 'paid',
    primary_model: (document.getElementById('botPrimaryModel') || {{}}).value || 'gemini-helium',
    fallback_model: (document.getElementById('botFallbackModel') || {{}}).value || 'auto',
    skip_scanned_in_prematch: (document.getElementById('botSkipScannedPrematch') ? !!document.getElementById('botSkipScannedPrematch').checked : true),
  }};
  const r = await apiFetch('api/bot/config', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify(payload)
  }});
  const d = await r.json();
  if (d.ok && !silent) alert('Đã lưu cấu hình chạy tự động của Bot Dự Đoán!');
  await pollBotStatus();
}}

async function runPrematch45mNow() {{
  const btn = document.getElementById('botPrematchBtn');
  if (btn) btn.disabled = true;
  try {{
    const r = await apiFetch('api/bot/run-prematch-45m', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ window_minutes: 35, max_matches: 8 }})
    }});
    const d = await r.json();
    if (!d.ok) alert(d.error || 'Không thể chạy quét trước 35 phút');
    await pollLdplayerJob();
    await pollBotStatus();
  }} finally {{
    if (btn) btn.disabled = false;
  }}
}}

async function runBotGrade() {{
  const btn = document.getElementById('botGradeBtn');
  if (btn) btn.disabled = true;
  try {{
    const r = await apiFetch('api/bot/grade', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ push_to_sheet: false, send_telegram: false }})
    }});
    const d = await r.json();
    if (!d.ok) alert(d.error || 'Không thể chạy đối soát kết quả');
    await pollBotStatus();
  }} finally {{
    if (btn) btn.disabled = false;
  }}
}}

const MP_MODE_CFG = {{
  live: {{ include_live: true,  include_upcoming: false, max_swipes: 28,  window_hours: 0,  max_seconds: 55,  label: 'Đang diễn ra (Live)' }},
  '2h': {{ include_live: false, include_upcoming: true,  max_swipes: 35,  window_hours: 2,  max_seconds: 95,  label: 'Sắp diễn ra (2 giờ tới)' }},
  '4h': {{ include_live: false, include_upcoming: true,  max_swipes: 55,  window_hours: 4,  max_seconds: 125, label: 'Sắp diễn ra (4 giờ tới)' }},
  '6h': {{ include_live: false, include_upcoming: true,  max_swipes: 75,  window_hours: 6,  max_seconds: 165, label: 'Sắp diễn ra (6 giờ tới)' }},
  '12h': {{ include_live: false, include_upcoming: true, max_swipes: 115, window_hours: 12, max_seconds: 230, label: 'Sắp diễn ra (12 giờ tới)' }},
}};

function _mpFilteredRows() {{
  const f = (document.getElementById('mpFilter') || {{}}).value || 'live';
  if (f === 'live') return mpMatches.filter(m => m.is_live);
  const maxMins = f === '2h' ? 120 : (f === '4h' ? 240 : (f === '6h' ? 360 : 720));
  return mpMatches.filter(m => !m.is_live && m.mins_until_kickoff !== null && m.mins_until_kickoff !== undefined && m.mins_until_kickoff >= -5 && m.mins_until_kickoff <= maxMins);
}}

function updateMpScanBtn() {{
  const btn = document.getElementById('mpScanBtn');
  const cnt = mpSelectedKeys.size;
  if (btn) {{
    btn.textContent = `🚀 Quét (${{cnt}}) trận đã tích`;
    btn.disabled = cnt === 0 || mpLoading;
  }}
}}

function _mpModeNeedsReload(fCur) {{
  if (!mpMatches.length) return false;
  if (fCur === 'live') return window.__mpLoadedHasLive === false;
  const needH = Number((MP_MODE_CFG[fCur] || {{}}).window_hours || 2);
  return Number(window.__mpWindowHours || 0) < needH;
}}

function renderMatchPicker() {{
  const box = document.getElementById('mpTableBox');
  const body = document.getElementById('mpBody');
  if (!box || !body) return;
  const fCur = (document.getElementById('mpFilter') || {{}}).value || 'live';
  const stEl = document.getElementById('mpStatus');
  if (stEl && !mpLoading && mpMatches.length && _mpModeNeedsReload(fCur)) {{
    const lbl = (MP_MODE_CFG[fCur] || {{}}).label || fCur;
    const curDesc = window.__mpLoadedMode === 'live' ? 'Đang diễn ra (Live)' : `khung ${{window.__mpWindowHours || 0}}h`;
    stEl.className = 'status warn';
    stEl.textContent = `ℹ️ Đang có dữ liệu ${{curDesc}} — bấm "🔄 Tải DS trận từ AiScore" để tải ${{lbl}}.`;
  }}
  const rows = _mpFilteredRows();
  if (!rows.length) {{
    box.style.display = 'none';
    body.innerHTML = '';
    updateMpScanBtn();
    return;
  }}
  box.style.display = 'block';
  body.innerHTML = '';
  for (const m of rows) {{
    const tr = document.createElement('tr');
    tr.style.cursor = 'pointer';
    const tdChk = document.createElement('td');
    const chk = document.createElement('input');
    chk.type = 'checkbox';
    chk.checked = mpSelectedKeys.has(m.key);
    chk.onchange = () => {{
      if (chk.checked) mpSelectedKeys.add(m.key);
      else mpSelectedKeys.delete(m.key);
      updateMpScanBtn();
    }};
    tdChk.appendChild(chk);

    const tdTime = document.createElement('td');
    const badge = document.createElement('span');
    if (m.is_live) {{
      badge.className = 'badge b-nobet';
      badge.textContent = `🔴 ${{m.live_status || m.time_status || 'LIVE'}}`;
    }} else {{
      badge.className = 'badge b-gold';
      const minsVal = m.mins_until_kickoff;
      let minsTxt = '';
      if (minsVal !== null && minsVal !== undefined) {{
        if (minsVal >= 0 && minsVal <= 120) minsTxt = ` (còn ${{minsVal}}p)`;
        else if (minsVal > 120) minsTxt = ` (còn ${{Math.floor(minsVal/60)}}g${{String(minsVal%60).padStart(2,'0')}}p)`;
      }}
      badge.textContent = `⏰ ${{m.time_status || ''}}${{minsTxt}}`;
    }}
    tdTime.appendChild(badge);

    const tdName = document.createElement('td');
    tdName.style.fontWeight = '700';
    tdName.textContent = m.tran_dau || '';

    const tdLg = document.createElement('td');
    tdLg.style.color = '#94a3b8';
    tdLg.textContent = m.league || '—';

    const tdExtra = document.createElement('td');
    tdExtra.textContent = m.is_live ? (m.live_score || '—') : (m.preview_odd || '—');

    tr.onclick = (ev) => {{
      if (ev.target === chk) return;
      chk.checked = !chk.checked;
      chk.onchange();
    }};
    tr.appendChild(tdChk);
    tr.appendChild(tdTime);
    tr.appendChild(tdName);
    tr.appendChild(tdLg);
    tr.appendChild(tdExtra);
    body.appendChild(tr);
  }}
  updateMpScanBtn();
}}

function mpSelectAll(flag) {{
  for (const m of _mpFilteredRows()) {{
    if (flag) mpSelectedKeys.add(m.key);
    else mpSelectedKeys.delete(m.key);
  }}
  renderMatchPicker();
}}

async function pollMatchPicker() {{
  try {{
    const r = await apiFetch('api/bot/matches');
    const d = await r.json();
    if (!d.ok) return;
    mpLoading = !!d.loading;
    mpMatches = d.matches || [];
    window.__mpWindowHours = Number(d.window_hours || 0);
    window.__mpLoadedMode = String(d.mode || '');
    window.__mpLoadedHasLive = d.has_live !== false;
    const st = document.getElementById('mpStatus');
    const refBtn = document.getElementById('mpRefreshBtn');
    if (refBtn) refBtn.disabled = mpLoading;
    if (st) {{
      const fCur = (document.getElementById('mpFilter') || {{}}).value || 'live';
      const lbl = (MP_MODE_CFG[fCur] || {{}}).label || fCur;
      if (mpLoading) {{
        st.className = 'status';
        st.textContent = d.progress
          ? `⏳ Đang tải DS trận: ${{d.progress}}`
          : `⏳ Đang tải ${{lbl}} từ AiScore...`;
      }} else if (d.error) {{
        st.className = 'status err';
        st.textContent = `⚠️ ${{d.error}}`;
      }} else if (mpMatches.length) {{
        const validKeys = new Set(mpMatches.map(m => m.key));
        for (const k of Array.from(mpSelectedKeys)) {{
          if (!validKeys.has(k)) mpSelectedKeys.delete(k);
        }}
        if (_mpModeNeedsReload(fCur)) {{
          const curDesc = window.__mpLoadedMode === 'live' ? 'Đang diễn ra (Live)' : `khung ${{window.__mpWindowHours || 0}}h`;
          st.className = 'status warn';
          st.textContent = `ℹ️ Đang có dữ liệu ${{curDesc}} — bấm "🔄 Tải DS trận từ AiScore" để tải ${{lbl}}.`;
        }} else {{
          const shown = _mpFilteredRows().length;
          st.className = 'status ok';
          st.textContent = `✅ ${{lbl}}: ${{shown}} trận (tải lúc ${{d.updated_at || ''}} | Giờ VN: ${{d.dev_clock || '-'}}) — Tích chọn các trận cần quét rồi bấm "Quét (N) trận đã tích".`;
        }}
      }} else {{
        mpSelectedKeys.clear();
        st.className = 'status';
        st.textContent = 'Chọn chế độ (Đang diễn ra / 2h / 4h / 6h / 12h) rồi bấm "🔄 Tải DS trận từ AiScore".';
      }}
    }}
    renderMatchPicker();
  }} catch (e) {{}}
}}

async function refreshMatchPicker() {{
  const refBtn = document.getElementById('mpRefreshBtn');
  if (refBtn) refBtn.disabled = true;
  const fCur = (document.getElementById('mpFilter') || {{}}).value || 'live';
  const cfg = MP_MODE_CFG[fCur] || MP_MODE_CFG.live;
  const reqBody = {{
    mode: fCur,
    include_live: cfg.include_live,
    include_upcoming: cfg.include_upcoming,
    max_swipes: cfg.max_swipes,
    window_hours: cfg.window_hours,
    max_seconds: cfg.max_seconds,
  }};
  try {{
    const r = await apiFetch('api/bot/refresh-matches', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify(reqBody)
    }});
    const d = await r.json();
    if (!d.ok) alert(d.error || 'Không thể tải danh sách trận từ AiScore');
    else mpLoading = true;
    await pollMatchPicker();
  }} finally {{
    if (refBtn && !mpLoading) refBtn.disabled = false;
  }}
}}

async function scanSelectedMatches() {{
  const keys = Array.from(mpSelectedKeys);
  if (!keys.length) {{ alert('Vui lòng tích chọn ít nhất 1 trận để quét.'); return; }}
  const selRows = mpMatches.filter(m => mpSelectedKeys.has(m.key));
  const maxMins = selRows.reduce((mx, m) => m.is_live ? mx : Math.max(mx, Number(m.mins_until_kickoff || 0)), 0);
  const allLive = selRows.length > 0 && selRows.every(m => m.is_live);
  const allUpcoming = selRows.length > 0 && selRows.every(m => !m.is_live);
  const scanMaxSwipes = allLive ? 35 : (maxMins <= 120 ? 55 : (maxMins <= 240 ? 80 : (maxMins <= 360 ? 105 : 160)));
  const btn = document.getElementById('mpScanBtn');
  if (btn) btn.disabled = true;
  try {{
    const r = await apiFetch('api/bot/scan-selected', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ selected_keys: keys, fast_mode: true, auto_push: false, max_swipes: scanMaxSwipes, skip_live_first: allUpcoming }})
    }});
    const d = await r.json();
    if (!d.ok) alert(d.error || 'Không thể bắt đầu quét các trận đã chọn');
    else {{
      const st = document.getElementById('mpStatus');
      if (st) {{
        st.className = 'status';
        st.textContent = `🚀 Đang quét đúng ${{keys.length}} trận bạn đã tích (lưu cục bộ VPS & chuyển thẳng Bot chốt kèo)...`;
      }}
    }}
    await pollLdplayerJob();
    await pollBotStatus();
  }} finally {{
    updateMpScanBtn();
  }}
}}

function copyBotReport() {{
  if (!lastBotReportText) {{ alert('Chưa có báo cáo dự đoán nào.'); return; }}
  copyTextSafe(lastBotReportText, 'Đã copy toàn bộ báo cáo Bot Dự Đoán League-DNA!');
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

let ldRows = [];
const LD_COLS = [
  'Tran_Dau','Trang_Thai_Tran','Phut_Live','Ty_So_Live','Keo_Goc_Live','Dien_Bien_Live',
  'Giai_Dau','Gio_Da','Ty_Le_1X2','Keo_Chau_A','Keo_Tai_Xiu',
  'Thanh_Tich_5T','Chan_Thuong_Treo_Gio','Xu_Huong_Goc_10T','Xu_Huong_The_10T',
  'Thang_Thua_Keo_Nha','Thang_Thua_Tai_Xiu_Nha',
  'Thang_Thua_Keo_Khach','Thang_Thua_Tai_Xiu_Khach',
  'Thang_Thua_Keo_H2H','Thang_Thua_Tai_Xiu_H2H',
  'Mat_Do_Nghi_Nha_Khach','Phong_Do_San_Nha_Giai','Phong_Do_San_Khach_Giai',
  'Tom_Tat_Nhan_Dinh_AI'
];

const ldColWidths = {{}};
let ldExpandAll = false;

function _applyLdColWidth(colIdx, widthVal) {{
  const th = document.querySelector(`#ldPreviewHead th[data-col="${{colIdx}}"]`);
  const tds = document.querySelectorAll(`#ldPreviewBody td[data-col="${{colIdx}}"]`);
  if (widthVal === 'auto-wide') {{
    if (th) {{ th.style.minWidth = '320px'; th.style.width = ''; }}
    tds.forEach(td => {{
      td.style.minWidth = '320px';
      td.style.maxWidth = '640px';
      td.style.width = '';
      td.style.whiteSpace = 'normal';
      td.style.wordBreak = 'break-word';
    }});
    return;
  }}
  if (typeof widthVal === 'number' && widthVal > 0) {{
    const px = `${{Math.round(widthVal)}}px`;
    if (th) {{ th.style.width = px; th.style.minWidth = px; }}
    tds.forEach(td => {{
      td.style.width = px;
      td.style.minWidth = px;
      td.style.maxWidth = px;
      if (widthVal >= 300) {{
        td.style.whiteSpace = 'normal';
        td.style.wordBreak = 'break-word';
      }} else if (!td.classList.contains('ld-expanded')) {{
        td.style.whiteSpace = '';
      }}
    }});
    return;
  }}
  if (th) {{ th.style.minWidth = ''; th.style.width = ''; }}
  tds.forEach(td => {{
    td.style.minWidth = '';
    td.style.maxWidth = '';
    td.style.width = '';
    if (!td.classList.contains('ld-expanded')) td.style.whiteSpace = '';
  }});
}}

function toggleExpandAllLdCells() {{
  ldExpandAll = !ldExpandAll;
  const btn = document.getElementById('ldExpandAllBtn');
  if (btn) btn.textContent = ldExpandAll ? '⤡ Thu gọn tất cả ô' : '⤢ Mở rộng tất cả ô';
  document.querySelectorAll('#ldPreviewBody td.ld-cell').forEach(td => {{
    td.classList.toggle('ld-expanded', ldExpandAll);
  }});
}}

function renderLdRows(rows) {{
  ldRows = rows || [];
  const bar = document.getElementById('ldPreviewBar');
  const box = document.getElementById('ldPreviewBox');
  const head = document.getElementById('ldPreviewHead');
  const body = document.getElementById('ldPreviewBody');
  const pushB = document.getElementById('ldPushBtn');
  head.innerHTML = '';
  body.innerHTML = '';
  if (!ldRows.length) {{
    if (bar) bar.style.display = 'none';
    box.style.display = 'none';
    if (pushB) pushB.disabled = true;
    return;
  }}
  const htr = document.createElement('tr');
  LD_COLS.forEach((c, colIdx) => {{
    const th = document.createElement('th');
    th.textContent = c;
    th.dataset.col = String(colIdx);
    const resizer = document.createElement('span');
    resizer.className = 'col-resizer';
    resizer.title = 'Kéo để chỉnh độ rộng cột (double-click để mở hết)';
    resizer.addEventListener('mousedown', (e) => {{
      e.preventDefault();
      e.stopPropagation();
      const startX = e.clientX;
      const startW = th.getBoundingClientRect().width;
      resizer.classList.add('resizing');
      const onMove = (ev) => {{
        const newW = Math.max(90, Math.min(900, startW + (ev.clientX - startX)));
        ldColWidths[c] = newW;
        _applyLdColWidth(colIdx, newW);
      }};
      const onUp = () => {{
        resizer.classList.remove('resizing');
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
      }};
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    }});
    resizer.addEventListener('dblclick', (e) => {{
      e.preventDefault();
      e.stopPropagation();
      if (ldColWidths[c] === 'auto-wide') {{
        delete ldColWidths[c];
        _applyLdColWidth(colIdx, null);
      }} else {{
        ldColWidths[c] = 'auto-wide';
        _applyLdColWidth(colIdx, 'auto-wide');
      }}
    }});
    th.appendChild(resizer);
    htr.appendChild(th);
  }});
  head.appendChild(htr);
  for (const row of ldRows) {{
    const tr = document.createElement('tr');
    LD_COLS.forEach((k, colIdx) => {{
      const td = document.createElement('td');
      td.className = ldExpandAll ? 'ld-cell ld-expanded' : 'ld-cell';
      td.dataset.col = String(colIdx);
      const val = String(row[k] ?? '');
      td.textContent = val;
      td.title = val ? `${{val}}\n(Kích để mở rộng / thu gọn ô)` : '';
      td.addEventListener('click', () => {{
        const sel = window.getSelection ? window.getSelection().toString() : '';
        if (sel) return;
        td.classList.toggle('ld-expanded');
      }});
      tr.appendChild(td);
    }});
    body.appendChild(tr);
  }}
  LD_COLS.forEach((c, colIdx) => {{
    if (ldColWidths[c]) _applyLdColWidth(colIdx, ldColWidths[c]);
  }});
  if (bar) bar.style.display = 'flex';
  box.style.display = 'block';
  if (pushB) pushB.disabled = false;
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

  const paidPart = d.has_gemini_key ? `Paid (${{d.masked_gemini_key}})` : 'Paid (Chưa lưu)';
  const freePart = d.has_gemini_free_key ? `Free (${{d.masked_gemini_free_key}})` : 'Free (Chưa lưu)';
  const gemText = `Gemini Key: ${{paidPart}} / ${{freePart}}`;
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
    const pushStr = d.last_push ? ` | 💾 ${{d.last_push}}` : ' | 💾 Lưu cục bộ VPS';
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
  const maxM = parseInt((document.getElementById('ldMaxMatches') || {{}}).value || '8', 10);
  const sheet = ((document.getElementById('sheetName') || {{}}).value || '').trim() || '{DEFAULT_LIVE_SHEET}';
  const fastMode = (document.getElementById('ldSpeedMode') || {{}}).value !== 'full';
  const sourceMode = overrideSource || (document.getElementById('ldSourceMode') || {{}}).value || 'prematch_45m';
  if (overrideSource && document.getElementById('ldSourceMode')) {{
    document.getElementById('ldSourceMode').value = overrideSource;
  }}
  const autoPush = false; // Lưu cục bộ VPS, không đẩy Google Sheet
  const useGemini = false; // Mặc định thuần XML (không lưu PNG, reset app sau mỗi 4 trận)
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
  const sheet = ((document.getElementById('sheetName') || {{}}).value || '').trim() || '{DEFAULT_LIVE_SHEET}';
  const st = document.getElementById('ldStatus');
  st.className = 'status';
  st.textContent = '⏳ Đang phân tích ảnh trong thư mục bằng Gemini Vision...';
  const r = await apiFetch('api/ldplayer/analyze-folder', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ folder_path: folder, match_name: matchName, sheet_name: sheet, auto_push: false }})
  }});
  const d = await r.json();
  if (d.ok) {{
    renderLdRows(d.rows || []);
    st.className = 'status ok';
    st.textContent = `✅ Đã đọc xong thư mục ảnh (${{(d.rows || []).length}} trận)!` + (d.response ? ` | 💾 ${{d.response}}` : ' | 💾 Lưu cục bộ VPS');
  }} else {{
    st.className = 'status err';
    st.textContent = '⚠️ ' + (d.error || 'Không đọc được thư mục ảnh');
  }}
}}

async function pushLdplayerSheet() {{
  if (!ldRows.length) return;
  const sheet = ((document.getElementById('sheetName') || {{}}).value || '').trim() || '{DEFAULT_LIVE_SHEET}';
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
    const msg = (d.dropped_past > 0)
      ? `Đã copy ${{d.kept_count}} trận sắp đá/đang đá (đã tự cắt bỏ ${{d.dropped_past}} trận đã diễn ra)!`
      : `Đã copy ${{d.kept_count || ldRows.length}} trận từ ${{DEVICE_NAME}} để dán hỏi AI phân tích!`;
    await copyTextSafe(d.text, msg);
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
BOT_JOB = {"running": False, "progress": "", "error": ""}
BOT_GRADE_JOB = {"running": False, "progress": "", "result": None, "error": ""}
LIVE_WATCH_JOB = {"running": False, "pred_id": None, "tran_dau": "", "progress": "", "started_at": 0.0, "result": None, "error": ""}


def _run_live_watch_rescan_job(pred_id, tran_dau):
    try:
        LIVE_WATCH_JOB["progress"] = f"Đang kết nối Android VPS để quét Live trận {tran_dau}..."
        LDPLAYER_JOB["progress"] = f"[Quét tay WATCH_LIVE] {tran_dau}"
        def _lw_log(msg):
            txt = str(msg or "").strip()
            if txt:
                LIVE_WATCH_JOB["progress"] = f"{tran_dau}: {txt[:140]}"
                LDPLAYER_JOB["progress"] = f"[LIVE #{pred_id}] {txt[:120]}"
        collector = ldp.LDPlayerAiScoreCollector(
            log_cb=_lw_log,
            stop_check=lambda: bool(LDPLAYER_JOB.get("stop")),
        )
        rows = collector.collect_favorites(
            max_matches=1,
            fast_mode=True,
            source_mode="selected",
            live_quick=False,
            use_gemini=False,
            only_keys=[tran_dau],
            max_swipes_override=20,
            skip_live_first=False,
        )
        if not rows:
            fbot.mark_prediction_ended_waiting_grade(pred_id, "MATCH_ENDED")
            LIVE_WATCH_JOB["error"] = f"Trận '{tran_dau}' không còn trên AiScore Live/Sắp đá — đã chuyển nút sang '⏱ Chờ chấm ADN'."
            return
        _up_dt = fbot.parse_upcoming_kickoff_vn(rows[0])
        if _up_dt is not None:
            fbot.mark_prediction_ended_waiting_grade(pred_id, f"UPCOMING:{_up_dt.strftime('%Y-%m-%d %H:%M')}")
            LIVE_WATCH_JOB["error"] = f"Trận '{tran_dau}' chưa diễn ra (dự kiến ~{_up_dt.strftime('%H:%M')}) — đã khóa nút Quét, không tốn lượt AI."
            return
        _cfg_live = fbot.load_bot_config() or {}
        _live_min = float(_cfg_live.get("min_score_live_telegram") or 7.6)
        _live_lbl = "TG Live: Tắt" if _live_min >= 99.0 else f"chốt & gửi TG nếu ≥ {_live_min:.1f}đ"
        LIVE_WATCH_JOB["progress"] = f"Đã quét XML xong {tran_dau} → đang phân tích AI ({_live_lbl})..."
        LDPLAYER_JOB["progress"] = f"[LIVE #{pred_id}] Đã quét XML xong → đang phân tích AI ({_live_lbl})..."
        res = fbot.rescan_and_promote_live_watch(pred_id, rows[0])
        if not res.get("ok"):
            LIVE_WATCH_JOB["error"] = res.get("error") or "Lỗi phân tích lại trận Live."
        else:
            LIVE_WATCH_JOB["result"] = res
            LIVE_WATCH_JOB["error"] = ""
    except Exception as ex:
        LIVE_WATCH_JOB["error"] = f"Lỗi quét Live #{pred_id}: {ex}"
    finally:
        LIVE_WATCH_JOB["running"] = False
        LIVE_WATCH_JOB["progress"] = ""
        LIVE_WATCH_JOB["started_at"] = 0.0
        LDPLAYER_JOB["running"] = False
        LDPLAYER_JOB["progress"] = ""
MATCH_LIST_STATE = {"matches": [], "updated_at": "", "dev_clock": "", "mode": "live", "has_live": True, "window_hours": 0, "loading": False, "progress": "", "error": ""}
PREMATCH_LEDGER_FILE = os.path.join(BASE_DIR, "prematch_scanned.json")
PREMATCH_LEDGER_TTL_SEC = 24 * 3600   # nhớ 24 giờ (qua cả mốc 00:00), mỗi trận chỉ quét đúng 1 lần
_PREMATCH_LEDGER_LOCK = threading.Lock()
_PREMATCH_RECENT_SCANS = {}
MANUAL_LEDGER_FILE = os.path.join(BASE_DIR, "manual_scanned.json")
_MANUAL_LEDGER_LOCK = threading.Lock()
_MANUAL_RECENT_SCANS = {}
PREMATCH_BACKLOG = {"pending": False}


def _load_prematch_ledger():
    """Sổ ghi nhớ bền vững các trận đã quét trước 45p (lưu file, không mất khi restart VPS)."""
    with _PREMATCH_LEDGER_LOCK:
        if not _PREMATCH_RECENT_SCANS and os.path.exists(PREMATCH_LEDGER_FILE):
            try:
                data = json.load(open(PREMATCH_LEDGER_FILE, "r", encoding="utf-8"))
                if isinstance(data, dict):
                    for k, v in data.items():
                        _PREMATCH_RECENT_SCANS[re.sub(r"\s+", " ", str(k).strip().lower())] = float(v)
            except Exception:
                pass
        now = time.time()
        for k in list(_PREMATCH_RECENT_SCANS.keys()):
            if now - _PREMATCH_RECENT_SCANS.get(k, 0.0) > PREMATCH_LEDGER_TTL_SEC:
                _PREMATCH_RECENT_SCANS.pop(k, None)
        return dict(_PREMATCH_RECENT_SCANS)


def _mark_prematch_scanned(tran_dau):
    mk = re.sub(r"\s+", " ", str(tran_dau or "").strip().lower())
    if not mk:
        return
    _load_prematch_ledger()
    with _PREMATCH_LEDGER_LOCK:
        _PREMATCH_RECENT_SCANS[mk] = time.time()
        try:
            with open(PREMATCH_LEDGER_FILE, "w", encoding="utf-8") as f:
                json.dump(_PREMATCH_RECENT_SCANS, f, ensure_ascii=False)
        except Exception:
            pass


def _load_manual_scanned_ledger():
    """Sổ ghi nhớ bền vững (24h) các trận người dùng đã chủ động tích chọn quét tay."""
    with _MANUAL_LEDGER_LOCK:
        if not _MANUAL_RECENT_SCANS and os.path.exists(MANUAL_LEDGER_FILE):
            try:
                data = json.load(open(MANUAL_LEDGER_FILE, "r", encoding="utf-8"))
                if isinstance(data, dict):
                    for k, v in data.items():
                        _MANUAL_RECENT_SCANS[re.sub(r"\s+", " ", str(k).strip().lower())] = float(v)
            except Exception:
                pass
        now = time.time()
        for k in list(_MANUAL_RECENT_SCANS.keys()):
            if now - _MANUAL_RECENT_SCANS.get(k, 0.0) > PREMATCH_LEDGER_TTL_SEC:
                _MANUAL_RECENT_SCANS.pop(k, None)
        return dict(_MANUAL_RECENT_SCANS)


def _mark_manual_scanned(tran_dau):
    mk = re.sub(r"\s+", " ", str(tran_dau or "").strip().lower())
    if not mk:
        return
    _load_manual_scanned_ledger()
    with _MANUAL_LEDGER_LOCK:
        _MANUAL_RECENT_SCANS[mk] = time.time()
        try:
            with open(MANUAL_LEDGER_FILE, "w", encoding="utf-8") as f:
                json.dump(_MANUAL_RECENT_SCANS, f, ensure_ascii=False)
        except Exception:
            pass


def _build_prematch_skip_keys(cfg=None):
    """Tạo tập khóa bỏ qua cho auto 45p. Khi skip_scanned_in_prematch=True sẽ bỏ qua cả trận quét tay & trận đã có trong SQLite."""
    keys = set(_load_prematch_ledger().keys())
    eff_cfg = cfg if isinstance(cfg, dict) else fbot.load_bot_config()
    if bool(eff_cfg.get("skip_scanned_in_prematch", True)):
        keys.update(_load_manual_scanned_ledger().keys())
        try:
            for name in fbot.list_recent_predicted_match_names(days_back=1):
                nk = re.sub(r"\s+", " ", str(name or "").strip().lower())
                if nk:
                    keys.add(nk)
        except Exception:
            pass
    return keys


def _run_refresh_matches_job(max_swipes=12, window_hours=0, include_live=True, include_upcoming=False, mode="live", max_seconds=35):
    try:
        MATCH_LIST_STATE["error"] = ""
        MATCH_LIST_STATE["progress"] = "Đang khởi động lại AiScore về đầu danh sách..."
        collector = ldp.LDPlayerAiScoreCollector(
            log_cb=lambda msg: MATCH_LIST_STATE.__setitem__("progress", msg)
        )
        matches, dev_clock = collector.list_current_matches(
            max_swipes=max_swipes,
            include_live=include_live,
            include_upcoming=include_upcoming,
            window_hours=window_hours,
            max_seconds=max_seconds,
        )
        MATCH_LIST_STATE["matches"] = matches
        MATCH_LIST_STATE["dev_clock"] = dev_clock
        MATCH_LIST_STATE["mode"] = mode
        MATCH_LIST_STATE["has_live"] = bool(include_live)
        MATCH_LIST_STATE["window_hours"] = window_hours
        MATCH_LIST_STATE["updated_at"] = _now_vn("%H:%M:%S")
    except Exception as ex:
        MATCH_LIST_STATE["error"] = str(ex)
    finally:
        MATCH_LIST_STATE["progress"] = ""
        MATCH_LIST_STATE["loading"] = False


def _prune_prematch_recent(ttl_sec=None):
    _load_prematch_ledger()


DAILY_FT_STATE_FILE = os.path.join(BASE_DIR, "daily_ft_scan_state.json")


AUTO_GRADE_SCHEDULE_HOURS_VN = (6, 18)


def _load_daily_ft_slots():
    try:
        if os.path.exists(DAILY_FT_STATE_FILE):
            data = json.load(open(DAILY_FT_STATE_FILE, "r", encoding="utf-8")) or {}
            slots = data.get("ran_slots")
            if isinstance(slots, list):
                return [str(s) for s in slots if s]
    except Exception:
        pass
    return []


def _save_daily_ft_slot(slot_key, note=""):
    try:
        slots = _load_daily_ft_slots()
        if slot_key not in slots:
            slots.append(slot_key)
        slots = slots[-20:]
        with open(DAILY_FT_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "ran_slots": slots,
                    "last_slot": slot_key,
                    "last_date": str(slot_key)[:10],
                    "ran_at": _now_vn("%Y-%m-%d %H:%M:%S"),
                    "note": note,
                },
                f,
                ensure_ascii=False,
                indent=2,
            )
    except Exception:
        pass


def _get_due_auto_grade_slot(now_vn, ran_slots):
    """Trả về slot_key ('YYYY-MM-DD_HH') nếu đang ở khung giờ chấm điểm 06:00 hoặc 18:00 VN và chưa chạy slot đó."""
    if now_vn.hour not in AUTO_GRADE_SCHEDULE_HOURS_VN:
        return ""
    slot_key = f"{now_vn.strftime('%Y-%m-%d')}_{now_vn.hour:02d}"
    return "" if slot_key in set(ran_slots or []) else slot_key


def _run_bot_grade_job(push_to_sheet=False, send_telegram=False, scan_aiscore_ft=False):
    try:
        BOT_GRADE_JOB["error"] = ""
        aiscore_ft_note = ""
        if scan_aiscore_ft:
            BOT_GRADE_JOB["progress"] = "Đang quét ngược các trận ĐÃ KẾT THÚC (Hết giờ) trên AiScore (XML-only)..."
            try:
                dev = ldp.LDPlayerAiScoreCollector()
                added, total_cached, scanned_rows = dev.scan_finished_matches(max_swipes=14, reset_app=True)
                aiscore_ft_note = f"AiScore FT: quét {len(scanned_rows)} trận, thêm mới {added}, cache {total_cached} trận."
            except Exception as ex:
                aiscore_ft_note = f"Cảnh báo quét AiScore FT: {ex}"
        BOT_GRADE_JOB["progress"] = (aiscore_ft_note + " | " if aiscore_ft_note else "") + "Đang đối soát kết quả thực tế (AiScore FT + ESPN + LiveScore) & tích lũy ADN 4 chiều..."
        res = fbot.grade_finished_predictions_and_accumulate_dna(
            push_to_sheet=push_to_sheet,
            send_telegram=send_telegram,
        )
        if aiscore_ft_note:
            res["aiscore_ft_note"] = aiscore_ft_note
        BOT_GRADE_JOB["result"] = res
        BOT_GRADE_JOB["progress"] = f"Hoàn tất đối soát! {aiscore_ft_note}".strip()
    except Exception as ex:
        BOT_GRADE_JOB["error"] = str(ex)
    finally:
        BOT_GRADE_JOB["running"] = False


def _run_bot_predict_job(source="combined", sync_sheet_first=False, send_telegram=True, min_score_telegram=0.0, dedup_telegram=False, manual_trigger=False, override_ldplayer_rows=None):
    try:
        BOT_JOB["error"] = ""
        BOT_JOB["progress"] = "Đang nạp Kho ADN cục bộ (SQLite VPS) & chấm điểm định lượng..."
        ld_rows = override_ldplayer_rows if override_ldplayer_rows is not None else (LDPLAYER_STATE.get("rows") or [])
        fbot.run_football_prediction(
            source=source,
            sync_sheet_first=sync_sheet_first,
            send_telegram=send_telegram,
            max_matches=max(12, len(ld_rows)),
            live_rows=LATEST_STATE.get("rows") or [],
            ldplayer_rows=ld_rows,
            min_score_telegram=min_score_telegram,
            dedup_telegram=dedup_telegram,
            manual_trigger=manual_trigger,
        )
        BOT_JOB["progress"] = "Hoàn tất dự đoán!"
    except Exception as ex:
        BOT_JOB["error"] = str(ex)
    finally:
        BOT_JOB["running"] = False


def _bot_scheduler_loop():
    boot_ts = time.time()
    last_sheet_run_ts = boot_ts
    last_prematch_ts = boot_ts - 600.0   # đợi ~5 phút sau khi khởi động rồi mới tự quét 45p đầu tiên
    last_grade_ts = boot_ts - 10500.0    # đợi ~5 phút sau khi khởi động rồi mới tự đối soát đầu tiên
    while True:
        time.sleep(30)
        try:
            now = time.time()
            cfg = fbot.load_bot_config()

            # 1) Tự động quét toàn bộ trận sắp đá trong <= 45 phút trên AiScore Android (mặc định mỗi 15 phút)
            if cfg.get("auto_prematch_45m", True) and not LDPLAYER_JOB.get("running") and not BOT_JOB.get("running"):
                pm_interval_sec = max(5, int(cfg.get("prematch_interval_min") or 10)) * 60
                # Nếu lượt trước còn tồn trận chưa quét (ngày nhiều trận) → quét lượt kế tiếp sớm sau 30 giây
                if PREMATCH_BACKLOG.get("pending"):
                    pm_interval_sec = min(pm_interval_sec, 30)
                if (now - last_prematch_ts) >= pm_interval_sec:
                    last_prematch_ts = now
                    win_min = max(15, min(120, int(cfg.get("prematch_window_min") or 35)))
                    LDPLAYER_JOB["running"] = True
                    LDPLAYER_JOB["stop"] = False
                    LDPLAYER_JOB["error"] = ""
                    LDPLAYER_JOB["progress"] = f"[Auto 24/7] Đang quét các trận sắp đá trong {win_min} phút tới..."
                    _run_ldplayer_collect_job(
                        max_matches=6,
                        sheet_name=DEFAULT_LIVE_SHEET,
                        auto_push=False,
                        fast_mode=True,
                        resume=False,
                        source_mode="prematch_45m",
                        use_gemini=False,
                        prematch_window_min=win_min,
                        dedup_prematch=True,
                        manual_trigger=False,
                    )
                    last_prematch_ts = time.time()

            # 2) Tự động chấm điểm trận FT cố định lúc 06:00 sáng & 18:00 chiều (giờ VN) hằng ngày, KHÔNG gửi Telegram.
            # Trận chưa có kết quả FT trên nguồn tự động sẽ giữ nguyên PENDING/WATCH_LIVE để người dùng chủ động cập nhật.
            now_vn_dt = datetime.now(VN_TZ)
            due_slot = _get_due_auto_grade_slot(now_vn_dt, _load_daily_ft_slots())
            if due_slot and not BOT_GRADE_JOB.get("running"):
                _save_daily_ft_slot(due_slot, note=f"Auto grade {due_slot} VN (no Telegram)")
                BOT_GRADE_JOB["running"] = True
                BOT_GRADE_JOB["error"] = ""
                BOT_GRADE_JOB["progress"] = f"[Auto {now_vn_dt.strftime('%H:%M')} VN] Đang tự động chấm điểm trận FT..."
                threading.Thread(
                    target=_run_bot_grade_job,
                    kwargs={"push_to_sheet": False, "send_telegram": False, "scan_aiscore_ft": False},
                    daemon=True,
                ).start()

            # 3) Tùy chọn: tự chạy Bot định kỳ tổng hợp từ dữ liệu cục bộ VPS
            if cfg.get("auto_enabled") and not BOT_JOB.get("running"):
                interval_sec = max(15, int(cfg.get("interval_min") or 60)) * 60
                if (now - last_sheet_run_ts) >= interval_sec:
                    last_sheet_run_ts = now
                    BOT_JOB["running"] = True
                    BOT_JOB["error"] = ""
                    BOT_JOB["progress"] = "Đang tự chạy Bot Dự Đoán định kỳ..."
                    _run_bot_predict_job(
                        source=cfg.get("default_source") or "combined",
                        sync_sheet_first=False,
                        send_telegram=bool(cfg.get("auto_send_telegram", True)),
                        min_score_telegram=float(cfg.get("min_score_telegram") or 7.2),
                        dedup_telegram=True,
                    )
        except Exception:
            pass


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


def _prune_past_ldplayer_rows(rows, max_age_min=150, grace_kickoff_min=15):
    """Tự động loại bỏ các trận đã kết thúc / đã diễn ra quá giờ để bảng & prompt hỏi Gemini luôn gọn nhẹ."""
    now_vn = datetime.now(timezone(timedelta(hours=7)))
    out = []
    for r in (rows or []):
        if not isinstance(r, dict):
            continue
        st_low = str(r.get("Trang_Thai_Tran") or "").lower()
        if any(k in st_low for k in ("hết giờ", "kết thúc", "hoãn", "hủy", "ft", "aet", "ap", "finished", "ended", "postpon", "cancel")):
            continue
        scanned_str = str(r.get("Thoi_Gian_Quet_VN") or "").strip()[:16]
        gio_raw = str(r.get("Gio_Da") or r.get("Gio_Da_VN") or r.get("Trang_Thai_Tran") or "").strip()
        is_live = bool(r.get("Phut_Live") or "đang diễn ra" in st_low or "live" in st_low)
        parsed_ko = False
        if scanned_str:
            try:
                sc_dt = datetime.strptime(scanned_str, "%Y-%m-%d %H:%M").replace(tzinfo=timezone(timedelta(hours=7)))
                age_min = (now_vn - sc_dt).total_seconds() / 60.0
                if is_live:
                    ph_raw = str(r.get("Phut_Live") or "").strip().lower()
                    cur_min = None
                    if "ht" in ph_raw or "nghỉ" in ph_raw:
                        cur_min = 45.0
                    else:
                        m_ph = re.search(r"(\d{1,3})", ph_raw)
                        if m_ph:
                            cur_min = float(m_ph.group(1))
                    if cur_min is not None:
                        if (cur_min + age_min) >= 115.0 or age_min > 125.0:
                            continue
                    elif age_min > 120.0:
                        continue
                else:
                    # 1) Ưu tiên "(còn Xp)" trong Gio_Da hoặc Trang_Thai_Tran
                    m_rem = re.search(r"còn\s*(\d+)\s*p", f"{gio_raw} {st_low}".lower())
                    if m_rem:
                        ko_dt = sc_dt + timedelta(minutes=int(m_rem.group(1)))
                        parsed_ko = True
                        if (now_vn - ko_dt).total_seconds() / 60.0 > grace_kickoff_min:
                            continue
                    else:
                        # 2) Đọc giờ đá HH:MM từ Gio_Da (không bị xóa nhầm sau 2.5h nếu trận chưa đá)
                        m_hm = re.search(r"\b(\d{1,2}):(\d{2})\b", gio_raw)
                        if m_hm:
                            ko_dt = sc_dt.replace(hour=int(m_hm.group(1)) % 24, minute=int(m_hm.group(2)) % 60, second=0, microsecond=0)
                            if ko_dt < sc_dt - timedelta(hours=6):
                                ko_dt += timedelta(days=1)
                            parsed_ko = True
                            if (now_vn - ko_dt).total_seconds() / 60.0 > grace_kickoff_min:
                                continue
                    if parsed_ko:
                        if age_min > 18 * 60:
                            continue
                    elif age_min > max_age_min:
                        continue
            except Exception:
                pass
        out.append(r)
    return out


def _merge_ldplayer_rows(base_rows, new_rows, max_rows=30):
    """Gộp trận mới quét lên đầu bảng AISCORE_LDPLAYER, tự cắt bỏ các trận đã diễn ra/kết thúc."""
    merged = []
    seen = set()
    for r in (new_rows or []):
        k = str(r.get("Tran_Dau") or "").strip().lower()
        if not k or k in seen:
            continue
        seen.add(k)
        merged.append(r)
    for r in _prune_past_ldplayer_rows(base_rows or []):
        k = str(r.get("Tran_Dau") or "").strip().lower()
        if not k or k in seen:
            continue
        seen.add(k)
        merged.append(r)
        if len(merged) >= max_rows:
            break
    return _prune_past_ldplayer_rows(merged)[:max_rows]


def _run_ldplayer_collect_job(max_matches, sheet_name, auto_push, fast_mode=True, resume=False, source_mode="favorites", use_gemini=False, prematch_window_min=45, dedup_prematch=False, only_keys=None, manual_trigger=False, max_swipes_override=None, skip_live_first=False):
    push_lock = threading.Lock()
    target_sheet = sheet_name or DEFAULT_LIVE_SHEET
    url = resolve_webapp_url()
    is_live_tab = source_mode == "live"
    is_prematch_45m = source_mode == "prematch_45m"
    is_selected = source_mode == "selected"
    merge_preserve = False
    raw_base_rows = list(LDPLAYER_STATE.get("rows") or []) if (merge_preserve and not is_live_tab) else []
    if is_prematch_45m:
        # Không giữ lẫn các trận Đang diễn ra (LIVE) cũ vào bảng quét trước 45 phút
        preserved_base_rows = [
            r for r in _prune_past_ldplayer_rows(raw_base_rows)
            if not (r.get("Phut_Live") or "đang diễn ra" in str(r.get("Trang_Thai_Tran") or "").lower() or "live" in str(r.get("Trang_Thai_Tran") or "").lower())
        ]
    else:
        preserved_base_rows = _prune_past_ldplayer_rows(raw_base_rows)
    existing_rows = list(LDPLAYER_STATE.get("rows") or []) if (resume and not is_live_tab) else []
    prior_count = len(existing_rows)
    live_quick = bool(is_live_tab and fast_mode)
    live_batch_rows = list(LATEST_STATE.get("rows") or []) if (resume or not is_live_tab) else []
    dev_lbl = "Android VPS (Redroid)" if ldp.IS_LINUX else "LDPlayer9"

    skip_keys = None
    if is_prematch_45m and dedup_prematch:
        skip_keys = _build_prematch_skip_keys()

    collector = ldp.LDPlayerAiScoreCollector(
        log_cb=lambda msg: LDPLAYER_JOB.__setitem__("progress", msg),
        stop_check=lambda: bool(LDPLAYER_JOB.get("stop")),
    )

    def _on_match_done(row, rows_so_far):
        nonlocal live_batch_rows
        row_is_live = bool(
            row.get("Phut_Live")
            or "đang diễn ra" in str(row.get("Trang_Thai_Tran") or "").lower()
            or "live" in str(row.get("Trang_Thai_Tran") or "").lower()
        )
        if is_prematch_45m and not row_is_live:
            _mark_prematch_scanned(row.get("Tran_Dau"))
        if is_selected and not row_is_live:
            _mark_manual_scanned(row.get("Tran_Dau"))
        with push_lock:
            if not is_live_tab:
                out_rows = _merge_ldplayer_rows(preserved_base_rows, rows_so_far) if merge_preserve else rows_so_far
                LDPLAYER_STATE["rows"] = out_rows
                LDPLAYER_STATE["sheet_name"] = target_sheet
                LDPLAYER_STATE["updated_at"] = _now_vn("%Y-%m-%d %H:%M:%S")
                LDPLAYER_STATE["last_push"] = f"Lưu cục bộ VPS ({len(out_rows)} trận)"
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
                        LATEST_STATE["last_push"] = f"Lưu cục bộ VPS ({len(live_batch_rows)} trận Live)"
                        _save_live_cache(LATEST_STATE)
                except Exception as live_ex:
                    LDPLAYER_JOB["progress"] = f"Đã gom trận Live {row.get('Tran_Dau')} (lỗi lưu cache Live: {live_ex})"

    _set_windows_keep_awake(True)
    try:
        LDPLAYER_JOB["error"] = ""
        if is_prematch_45m:
            LDPLAYER_JOB["progress"] = f"Đang kết nối {dev_lbl} ADB để quét toàn bộ trận sắp đá trong {prematch_window_min} phút tới..."
        elif is_live_tab:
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
            prematch_window_min=prematch_window_min,
            skip_keys=skip_keys,
            only_keys=only_keys,
            max_swipes_override=max_swipes_override,
            skip_live_first=skip_live_first,
        )
        if not rows:
            if is_prematch_45m and dedup_prematch:
                PREMATCH_BACKLOG["pending"] = False
                LDPLAYER_JOB["progress"] = f"Không còn trận mới nào trong {prematch_window_min} phút tới (các trận khác đã quét 1 lần, không quét lại — chờ chu kỳ tiếp theo)."
            elif is_selected:
                LDPLAYER_JOB["error"] = (
                    "Không tìm thấy trận đã tích chọn trên màn hình AiScore "
                    "(có thể trận đã kết thúc hoặc vừa đổi tên/giờ đá — hãy bấm 'Tải DS trận từ AiScore' để làm mới rồi chọn lại)."
                )
            elif is_prematch_45m:
                LDPLAYER_JOB["progress"] = f"Hiện tại chưa có trận bóng đá nào bắt đầu trong {prematch_window_min} phút tới trên AiScore."
            else:
                LDPLAYER_JOB["error"] = (
                    f"Hiện không có trận bóng đá nào Đang diễn ra (Live) trên {dev_lbl}."
                    if is_live_tab
                    else f"Không tìm thấy trận nào trong mục Yêu thích trên màn hình AiScore "
                    f"(hãy chắc chắn bạn đã mở app AiScore trên {dev_lbl} và đánh sao ★ các trận cần thu thập)."
                )
            return

        if is_prematch_45m:
            # Nếu trong lúc mở xem trận đã kịp đá (LIVE), không giữ lẫn vào bảng Sắp diễn ra 45p
            rows = [
                r for r in rows
                if not (r.get("Phut_Live") or "đang diễn ra" in str(r.get("Trang_Thai_Tran") or "").lower() or "live" in str(r.get("Trang_Thai_Tran") or "").lower())
            ]
            if not rows:
                PREMATCH_BACKLOG["pending"] = False
                LDPLAYER_JOB["progress"] = f"Các trận trong {prematch_window_min}p vừa kịp chuyển sang Đang diễn ra (LIVE) — bỏ qua, không gọi Bot."
                return
            PREMATCH_BACKLOG["pending"] = bool(len(rows) >= max_matches)
            for r in rows:
                _mark_prematch_scanned(r.get("Tran_Dau"))

        if is_selected:
            for r in rows:
                r_live = bool(
                    r.get("Phut_Live")
                    or "đang diễn ra" in str(r.get("Trang_Thai_Tran") or "").lower()
                    or "live" in str(r.get("Trang_Thai_Tran") or "").lower()
                )
                if not r_live:
                    _mark_manual_scanned(r.get("Tran_Dau"))
        added_count = max(0, len(rows) - prior_count)
        final_rows = _merge_ldplayer_rows(preserved_base_rows, rows) if merge_preserve else rows
        with push_lock:
            if not is_live_tab:
                LDPLAYER_STATE["rows"] = final_rows
                LDPLAYER_STATE["sheet_name"] = target_sheet
                LDPLAYER_STATE["updated_at"] = _now_vn("%Y-%m-%d %H:%M:%S")
                LDPLAYER_STATE["last_push"] = f"Lưu cục bộ VPS ({len(final_rows)} trận)"
                ldp.save_ldplayer_cache(LDPLAYER_STATE)
        if is_prematch_45m:
            LDPLAYER_JOB["progress"] = f"Hoàn tất {len(rows)} trận sắp đá trước {prematch_window_min}p (đã lấy đội hình & lưu cục bộ VPS) → đang chuyển sang Bot chốt kèo..."
        elif is_selected and only_keys:
            got_keys = {re.sub(r"\s+", " ", str(r.get("Tran_Dau") or "").strip().lower()) for r in rows}
            miss_keys = [k for k in only_keys if re.sub(r"\s+", " ", str(k).strip().lower()) not in got_keys]
            if miss_keys:
                LDPLAYER_JOB["progress"] = f"Đã gom {len(rows)}/{len(only_keys)} trận đã tích (thiếu: {', '.join(miss_keys[:3])}) → đang chạy Bot theo model chính..."
            else:
                LDPLAYER_JOB["progress"] = f"Hoàn tất đủ {len(rows)}/{len(only_keys)} trận đã tích (đã lưu cục bộ VPS) → đang chạy Bot theo model chính..."
        elif is_live_tab:
            LDPLAYER_JOB["progress"] = f"Hoàn tất {len(rows)} trận Đang diễn ra → Đã lưu cục bộ Bảng Live trên VPS."
        elif resume and added_count == 0:
            LDPLAYER_JOB["progress"] = f"Không có trận mới nào thêm — giữ nguyên {len(rows)} trận đã gom trước đó."
        elif resume:
            LDPLAYER_JOB["progress"] = f"Tiếp tục hoàn tất: +{added_count} trận mới (tổng {len(rows)} trận, đã lưu cục bộ VPS)."
        else:
            LDPLAYER_JOB["progress"] = f"Hoàn tất {len(rows)} trận (đã lưu cục bộ VPS)."
        # Tự động kích hoạt Bot Dự Đoán & gửi Telegram sau khi thu thập App AiScore xong (luôn chạy với prematch_45m hoặc khi auto_after_scan bật)
        try:
            bcfg = fbot.load_bot_config()
            if (is_prematch_45m or is_selected or bcfg.get("auto_after_scan")) and not BOT_JOB.get("running"):
                BOT_JOB["running"] = True
                BOT_JOB["error"] = ""
                BOT_JOB["progress"] = f"Đang chạy Bot Dự Đoán trên {len(rows)} trận vừa quét..."
                threading.Thread(
                    target=_run_bot_predict_job,
                    kwargs={
                        "source": "prematch_45m_final" if is_prematch_45m else ("selected_manual" if is_selected else ("live" if is_live_tab else "favorites")),
                        "sync_sheet_first": False,
                        "send_telegram": bool(bcfg.get("auto_send_telegram", True)),
                        "min_score_telegram": float(bcfg.get("min_score_telegram") or 8.0),
                        "dedup_telegram": bool(dedup_prematch),
                        "manual_trigger": bool(manual_trigger),
                        "override_ldplayer_rows": list(rows) if (is_prematch_45m or is_selected) else None,
                    },
                    daemon=True,
                ).start()
        except Exception:
            pass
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
        if route_path == "/api/bot/matches":
            self._send_json(200, {
                "ok": True,
                "matches": list(MATCH_LIST_STATE.get("matches") or []),
                "updated_at": MATCH_LIST_STATE.get("updated_at", ""),
                "dev_clock": MATCH_LIST_STATE.get("dev_clock", ""),
                "mode": MATCH_LIST_STATE.get("mode", "live"),
                "has_live": bool(MATCH_LIST_STATE.get("has_live", True)),
                "window_hours": int(MATCH_LIST_STATE.get("window_hours") or 0),
                "loading": bool(MATCH_LIST_STATE.get("loading")),
                "progress": MATCH_LIST_STATE.get("progress", ""),
                "error": MATCH_LIST_STATE.get("error", ""),
            })
            return
        if route_path == "/api/bot/open-predictions":
            self._send_json(200, {"ok": True, "rows": fbot.list_open_predictions()})
            return
        if route_path == "/api/dna/list":
            from urllib.parse import parse_qs
            qs = parse_qs(query or "")
            q = (qs.get("q") or [""])[0]
            src = (qs.get("source") or ["all"])[0]
            try:
                lim = int((qs.get("limit") or ["250"])[0])
            except Exception:
                lim = 250
            sort_by = (qs.get("sort") or ["updated"])[0]
            res = fbot.list_team_dna_records(search=q, source=src, limit=lim, sort_by=sort_by)
            self._send_json(200, {"ok": True, **res})
            return
        if route_path == "/api/bot/status":
            wh = fbot.load_dna_cache()
            tg_cfg = fbot.resolve_telegram_config()
            self._send_json(200, {
                "ok": True,
                "job": dict(BOT_JOB),
                "grade_job": dict(BOT_GRADE_JOB),
                "live_watch_job": dict(LIVE_WATCH_JOB),
                "ldplayer_running": bool(LDPLAYER_JOB.get("running")),
                "ldplayer_count": len(LDPLAYER_STATE.get("rows") or []),
                "dna_updated_at": wh.get("updated_at", ""),
                "dna_stats": wh.get("stats") or {},
                "telegram": {
                    "configured": tg_cfg["configured"],
                    "source": tg_cfg["source"],
                    "chat_id": tg_cfg["chat_id"],
                    "extra_count": len(tg_cfg["extra_chat_ids"]),
                    "recipients": fbot.get_telegram_recipients_overview(),
                },
                "config": fbot.load_bot_config(),
                "state": fbot.prune_finished_bot_picks(fbot.load_bot_state()),
                "performance": fbot.get_bot_performance_summary(limit=100),
                "breakdown": fbot.get_bot_performance_breakdown(),
                "gemini_budget": ldp.get_monthly_gemini_budget_summary(),
            })
            return
        if route_path == "/api/ldplayer/status":
            if "fast=1" not in query:
                LDPLAYER_LAST_ADB = ldp.check_ldplayer_status()
            LDPLAYER_LAST_ADB["has_gemini_key"] = bool(ldp.resolve_gemini_api_key())
            LDPLAYER_LAST_ADB["masked_gemini_key"] = ldp.mask_secret(ldp.resolve_gemini_api_key())
            LDPLAYER_LAST_ADB["has_gemini_free_key"] = bool(ldp.resolve_gemini_free_api_key())
            LDPLAYER_LAST_ADB["masked_gemini_free_key"] = ldp.mask_secret(ldp.resolve_gemini_free_api_key())
            payload = dict(LDPLAYER_LAST_ADB)
            payload.update({
                "job": dict(LDPLAYER_JOB),
                "rows": _prune_past_ldplayer_rows(LDPLAYER_STATE.get("rows", [])),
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
                auto_push = False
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

            if route_path == "/api/ldplayer/save-gemini-free-key":
                data = self._read_json()
                key = str(data.get("gemini_free_api_key", "")).strip()
                if not key:
                    self._send_json(400, {"ok": False, "error": "Vui lòng nhập GEMINI_FREE_API_KEY."})
                    return
                ldp.save_gemini_free_api_key(key)
                self._send_json(200, {"ok": True, "masked_gemini_free_key": ldp.mask_secret(key)})
                return

            if route_path == "/api/ldplayer/collect":
                if LDPLAYER_JOB.get("running"):
                    self._send_json(400, {"ok": False, "error": "Đang chạy thu thập trên thiết bị Android."})
                    return
                data = self._read_json()
                max_m = max(1, min(50, int(data.get("max_matches") or 8)))
                sheet_name = str(data.get("sheet_name") or DEFAULT_LIVE_SHEET).strip()
                auto_push = False
                fast_mode = bool(data.get("fast_mode", True))
                resume = bool(data.get("resume", False))
                source_mode = str(data.get("source_mode") or "favorites").strip()
                use_gemini = False
                LDPLAYER_JOB["running"] = True
                LDPLAYER_JOB["stop"] = False
                LDPLAYER_JOB["error"] = ""
                LDPLAYER_JOB["progress"] = "Đang khởi tạo tiếp tục quét..." if resume else "Đang khởi tạo..."
                threading.Thread(
                    target=_run_ldplayer_collect_job,
                    args=(max_m, sheet_name, auto_push, fast_mode, resume, source_mode, use_gemini),
                    kwargs={"manual_trigger": True},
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
                auto_push = False
                row = ldp.analyze_screenshot_folder(folder_path, match_name=match_name)
                rows = list(LDPLAYER_STATE.get("rows") or [])
                rows = [r for r in rows if r.get("Tran_Dau") != row.get("Tran_Dau")] + [row]
                LDPLAYER_STATE["rows"] = rows
                LDPLAYER_STATE["sheet_name"] = sheet_name
                LDPLAYER_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                LDPLAYER_STATE["last_push"] = f"Lưu cục bộ VPS ({len(rows)} trận)"
                resp_text = LDPLAYER_STATE["last_push"]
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
                raw_rows = data.get("rows") or LDPLAYER_STATE.get("rows") or []
                clean_rows = _prune_past_ldplayer_rows(raw_rows)
                dropped = max(0, len(raw_rows) - len(clean_rows))
                self._send_json(200, {
                    "ok": True,
                    "text": ldp.format_ldplayer_ai_prompt(clean_rows),
                    "kept_count": len(clean_rows),
                    "dropped_past": dropped,
                })
                return

            if route_path == "/api/dna/save":
                data = self._read_json()
                saved = fbot.upsert_team_dna_record(data)
                sheet_pushed = 0
                if data.get("push_to_sheet"):
                    pr = fbot.push_dna_to_google_sheet()
                    sheet_pushed = int(pr.get("pushed") or 0)
                self._send_json(200, {"ok": True, "saved": saved, "sheet_pushed": sheet_pushed})
                return

            if route_path == "/api/dna/delete":
                data = self._read_json()
                res = fbot.delete_team_dna_record(data.get("norm_name"), data.get("source"))
                self._send_json(200, res)
                return

            if route_path == "/api/dna/push-sheet":
                res = fbot.push_dna_to_google_sheet()
                self._send_json(200, res)
                return

            if route_path == "/api/bot/sync-dna":
                wh = fbot.sync_dna_warehouse()
                self._send_json(200, {"ok": True, "updated_at": wh.get("updated_at", ""), "stats": wh.get("stats") or {}})
                return

            if route_path == "/api/bot/predict":
                if BOT_JOB.get("running"):
                    self._send_json(400, {"ok": False, "error": "Bot Dự Đoán đang chạy, vui lòng đợi vài giây."})
                    return
                data = self._read_json()
                src = str(data.get("source") or "combined").strip()
                sync_first = False
                send_tg = bool(data.get("send_telegram", True))
                use_cfg_tg = bool(data.get("use_cfg_tg", False))
                cur_ld = None
                min_score_tg = 0.0
                dedup_tg = False
                if src == "aiscore":
                    cur_ld = list(LDPLAYER_STATE.get("rows") or [])
                    if not cur_ld:
                        self._send_json(400, {"ok": False, "error": "Chưa có trận nào được thu thập ở tab App AiScore (0 trận)."})
                        return
                if use_cfg_tg or src == "aiscore":
                    cfg_tg = fbot.load_bot_config()
                    min_score_tg = float(cfg_tg.get("min_score_telegram") or 8.0)
                    dedup_tg = True
                BOT_JOB["running"] = True
                BOT_JOB["error"] = ""
                BOT_JOB["progress"] = (
                    f"Đang phân tích & chốt kèo {len(cur_ld)} trận đã thu thập từ App AiScore..."
                    if src == "aiscore"
                    else "Đang khởi tạo Bot Dự Đoán League-DNA..."
                )
                threading.Thread(
                    target=_run_bot_predict_job,
                    args=(src, sync_first, send_tg, min_score_tg, dedup_tg),
                    kwargs={"manual_trigger": True, "override_ldplayer_rows": cur_ld},
                    daemon=True,
                ).start()
                self._send_json(200, {"ok": True})
                return

            if route_path == "/api/bot/send-telegram":
                st = fbot.load_bot_state()
                tg_html = st.get("telegram_html") or ""
                if not tg_html:
                    self._send_json(400, {"ok": False, "error": "Chưa có kết quả dự đoán nào để gửi Telegram."})
                    return
                res = fbot.send_telegram_html(tg_html)
                st["last_telegram_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                st["last_telegram_status"] = f"Đã gửi {res['messages_sent']} tin tới {res['targets']} chat Telegram"
                fbot.save_bot_state(st)
                self._send_json(200, {"ok": True, "result": res})
                return

            if route_path == "/api/bot/tg-recipients":
                data = self._read_json()
                act = str(data.get("action") or "").strip().lower()
                cid = str(data.get("chat_id") or "").strip()
                if not re.match(r"^-?\d{5,20}$", cid):
                    self._send_json(400, {"ok": False, "error": "Chat ID Telegram không hợp lệ (chỉ gồm số)."})
                    return
                cur_cfg = fbot.load_bot_config()
                perm = dict(cur_cfg.get("telegram_recipients") or {})
                extras = list(cur_cfg.get("football_extra_chat_ids") or [])
                if act == "toggle":
                    perm[cid] = bool(data.get("enabled", True))
                elif act == "add":
                    lbl = str(data.get("label") or f"Khách {cid[-4:]}").strip()[:40]
                    extras = [e for e in extras if str((e.get("chat_id") if isinstance(e, dict) else e) or "") != cid]
                    extras.append({"chat_id": cid, "label": lbl})
                    perm[cid] = True
                elif act == "remove":
                    extras = [e for e in extras if str((e.get("chat_id") if isinstance(e, dict) else e) or "") != cid]
                    perm.pop(cid, None)
                else:
                    self._send_json(400, {"ok": False, "error": "Hành động không hợp lệ."})
                    return
                fbot.save_bot_config({"telegram_recipients": perm, "football_extra_chat_ids": extras})
                self._send_json(200, {"ok": True, "recipients": fbot.get_telegram_recipients_overview()})
                return

            if route_path == "/api/bot/config":
                data = self._read_json()
                raw_tier = str(data.get("primary_key_tier") or "").strip().lower()
                raw_pm = str(data.get("primary_model") or "").strip().lower()
                key_tier, pm = fbot._normalize_model_selection(raw_tier, raw_pm)
                raw_fb = str(data.get("fallback_model") or "auto").strip().lower()
                if raw_fb == "free_then_helium":
                    raw_fb = "free_then_paid"
                allowed_fb = ("auto", "free_then_paid", "gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
                fb = raw_fb if raw_fb in allowed_fb else "auto"
                night_override_date = ldp.today_vn_date_str() if (key_tier == "paid" and not ldp.is_helium_active_hours_vn()) else ""
                saved = fbot.save_bot_config({
                    "auto_prematch_45m": True,
                    "auto_after_scan": True,
                    "auto_enabled": False,
                    "interval_min": max(15, min(360, int(data.get("interval_min") or 60))),
                    "min_score_telegram": max(7.0, min(99.0, float(data.get("min_score_telegram") or 8.0))),
                    "min_score_ah_telegram": max(7.0, min(99.0, float(data.get("min_score_ah_telegram") or 8.5))),
                    "min_score_live_telegram": max(7.0, min(99.0, float(data.get("min_score_live_telegram") or 7.6))),
                    "default_source": str(data.get("default_source") or "combined").strip(),
                    "primary_key_tier": key_tier,
                    "primary_model": pm,
                    "fallback_model": fb,
                    "night_helium_override_date": night_override_date,
                    "skip_scanned_in_prematch": bool(data.get("skip_scanned_in_prematch", True)),
                })
                self._send_json(200, {"ok": True, "config": saved})
                return

            if route_path == "/api/bot/aiscore-web-ocr":
                data = self._read_json()
                res = fbot.extract_aiscore_finished_from_image_b64(
                    data.get("image_b64") or "",
                    mime_type=data.get("mime_type") or "image/jpeg",
                )
                self._send_json(200, res)
                return

            if route_path == "/api/bot/rescan-watch-live":
                if LDPLAYER_JOB.get("running") or BOT_JOB.get("running") or LIVE_WATCH_JOB.get("running"):
                    self._send_json(400, {"ok": False, "error": "Hệ thống đang bận quét hoặc phân tích AI, đợi xong rồi bấm lại."})
                    return
                data = self._read_json()
                try:
                    pid = int(data.get("pred_id"))
                except Exception:
                    self._send_json(400, {"ok": False, "error": "Thiếu hoặc sai mã pred_id."})
                    return
                open_rows = fbot.list_open_predictions(limit=200)
                target = next((r for r in open_rows if int(r.get("pred_id") or 0) == pid), None)
                if not target or str(target.get("status") or "").upper() != "WATCH_LIVE":
                    self._send_json(400, {"ok": False, "error": f"Kèo #{pid} không ở trạng thái WATCH_LIVE."})
                    return
                _ann = fbot._annotate_watch_live_end_state(target, finished_rows=fbot._load_finished_cache_for_ui())
                if _ann.get("is_ended"):
                    self._send_json(400, {"ok": False, "error": _ann.get("ended_reason") or f"Trận #{pid} đã kết thúc — hãy chuyển sang chấm điểm & đánh giá ADN."})
                    return
                if _ann.get("is_upcoming"):
                    self._send_json(400, {"ok": False, "error": _ann.get("upcoming_reason") or f"Trận #{pid} chưa diễn ra — nút Quét sẽ tự mở khi bóng lăn."})
                    return
                tran_dau = str(target.get("tran_dau") or "").strip()
                LDPLAYER_JOB["running"] = True
                LDPLAYER_JOB["stop"] = False
                LDPLAYER_JOB["error"] = ""
                LIVE_WATCH_JOB.update({
                    "running": True,
                    "pred_id": pid,
                    "tran_dau": tran_dau,
                    "progress": f"Đang khởi tạo quét Live trận {tran_dau}...",
                    "started_at": time.time(),
                    "result": None,
                    "error": "",
                })
                threading.Thread(
                    target=_run_live_watch_rescan_job,
                    kwargs={"pred_id": pid, "tran_dau": tran_dau},
                    daemon=True,
                ).start()
                self._send_json(200, {"ok": True, "pred_id": pid, "tran_dau": tran_dau})
                return

            if route_path == "/api/bot/manual-grade":
                data = self._read_json()
                res = fbot.manual_grade_or_dismiss_prediction(
                    data.get("pred_id"),
                    score_ft=data.get("score_ft") or "",
                    score_ht=data.get("score_ht") or "",
                    corners_ft=data.get("corners_ft") or "",
                    dismiss=bool(data.get("dismiss", False)),
                    push_to_sheet=False,
                )
                self._send_json(200, res)
                return

            if route_path == "/api/bot/aiscore-web-preview":
                data = self._read_json()
                res = fbot.match_and_grade_aiscore_web_text(data.get("text") or "", apply_changes=False, push_to_sheet=False)
                self._send_json(200, res)
                return

            if route_path == "/api/bot/aiscore-web-apply":
                data = self._read_json()
                res = fbot.match_and_grade_aiscore_web_text(
                    data.get("text") or "",
                    apply_changes=True,
                    push_to_sheet=False,
                )
                self._send_json(200, res)
                return

            if route_path == "/api/bot/grade":
                if BOT_GRADE_JOB.get("running"):
                    self._send_json(400, {"ok": False, "error": "Đang chạy đối soát kết quả trận đã kết thúc."})
                    return
                data = self._read_json()
                push_sh = False
                send_tg = bool(data.get("send_telegram", False))
                scan_ft = bool(data.get("scan_aiscore_ft", False))
                BOT_GRADE_JOB["running"] = True
                BOT_GRADE_JOB["error"] = ""
                BOT_GRADE_JOB["progress"] = "Đang khởi tạo đối soát kết quả & tích lũy ADN..."
                threading.Thread(
                    target=_run_bot_grade_job,
                    kwargs={"push_to_sheet": push_sh, "send_telegram": send_tg, "scan_aiscore_ft": scan_ft},
                    daemon=True,
                ).start()
                self._send_json(200, {"ok": True})
                return

            if route_path == "/api/bot/refresh-matches":
                if LDPLAYER_JOB.get("running"):
                    self._send_json(400, {"ok": False, "error": "App AiScore đang bận quét trận, vui lòng đợi xong rồi tải lại DS."})
                    return
                if MATCH_LIST_STATE.get("loading"):
                    self._send_json(200, {"ok": True, "already_loading": True})
                    return
                data = self._read_json()
                mode = str(data.get("mode") or "live").strip().lower()
                inc_live = bool(data.get("include_live", mode == "live"))
                inc_up = bool(data.get("include_upcoming", mode != "live"))
                max_sw = max(1, min(180, int(data.get("max_swipes") or (28 if mode == "live" else 35))))
                win_h = max(0, min(24, int(data.get("window_hours") if data.get("window_hours") is not None else (0 if mode == "live" else 2))))
                max_sec = max(20, min(260, int(data.get("max_seconds") or (55 if mode == "live" else 125))))
                MATCH_LIST_STATE["loading"] = True
                MATCH_LIST_STATE["progress"] = "Đang khởi tạo tải danh sách..."
                MATCH_LIST_STATE["error"] = ""
                threading.Thread(
                    target=_run_refresh_matches_job,
                    kwargs={
                        "max_swipes": max_sw,
                        "window_hours": win_h,
                        "include_live": inc_live,
                        "include_upcoming": inc_up,
                        "mode": mode,
                        "max_seconds": max_sec,
                    },
                    daemon=True,
                ).start()
                self._send_json(200, {"ok": True})
                return

            if route_path == "/api/bot/scan-selected":
                if LDPLAYER_JOB.get("running"):
                    self._send_json(400, {"ok": False, "error": "Đang chạy thu thập trên thiết bị Android."})
                    return
                if MATCH_LIST_STATE.get("loading"):
                    self._send_json(400, {"ok": False, "error": "Đang tải danh sách trận từ AiScore, đợi vài giây rồi thử lại."})
                    return
                data = self._read_json()
                sel = [str(k).strip().lower() for k in (data.get("selected_keys") or []) if str(k).strip()]
                if not sel:
                    self._send_json(400, {"ok": False, "error": "Vui lòng tích chọn ít nhất 1 trận để quét."})
                    return
                fast_mode = bool(data.get("fast_mode", True))
                auto_push = False
                scan_max_sw = max(10, min(180, int(data.get("max_swipes") or 60)))
                skip_live_first = bool(data.get("skip_live_first", False))
                LDPLAYER_JOB["running"] = True
                LDPLAYER_JOB["stop"] = False
                LDPLAYER_JOB["error"] = ""
                LDPLAYER_JOB["progress"] = f"Đang quét đúng {len(sel)} trận bạn đã tích..."
                threading.Thread(
                    target=_run_ldplayer_collect_job,
                    kwargs={
                        "max_matches": len(sel),
                        "sheet_name": DEFAULT_LIVE_SHEET,
                        "auto_push": auto_push,
                        "fast_mode": fast_mode,
                        "resume": False,
                        "source_mode": "selected",
                        "use_gemini": False,
                        "prematch_window_min": 45,
                        "dedup_prematch": False,
                        "only_keys": sel,
                        "manual_trigger": True,
                        "max_swipes_override": scan_max_sw,
                        "skip_live_first": skip_live_first,
                    },
                    daemon=True,
                ).start()
                self._send_json(200, {"ok": True, "count": len(sel)})
                return

            if route_path == "/api/bot/run-prematch-45m":
                if LDPLAYER_JOB.get("running"):
                    self._send_json(400, {"ok": False, "error": "Đang chạy thu thập trên thiết bị Android."})
                    return
                data = self._read_json()
                win_min = max(15, min(120, int(data.get("window_minutes") or 35)))
                max_m = max(1, min(30, int(data.get("max_matches") or 8)))
                force_rescan = bool(data.get("force", False))
                LDPLAYER_JOB["running"] = True
                LDPLAYER_JOB["stop"] = False
                LDPLAYER_JOB["error"] = ""
                LDPLAYER_JOB["progress"] = f"Đang quét các trận sắp đá trong {win_min} phút tới (bỏ qua trận đã quét 1 lần)..."
                threading.Thread(
                    target=_run_ldplayer_collect_job,
                    kwargs={
                        "max_matches": max_m,
                        "sheet_name": DEFAULT_LIVE_SHEET,
                        "auto_push": False,
                        "fast_mode": True,
                        "resume": False,
                        "source_mode": "prematch_45m",
                        "use_gemini": False,
                        "prematch_window_min": win_min,
                        "dedup_prematch": not force_rescan,
                        "manual_trigger": True,
                    },
                    daemon=True,
                ).start()
                self._send_json(200, {"ok": True})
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
    threading.Thread(target=_bot_scheduler_loop, daemon=True).start()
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
