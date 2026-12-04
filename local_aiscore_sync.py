"""Công cụ thu thập CHỈ CÁC TRẬN ĐANG DIỄN RA (Live) & diễn biến chi tiết soi Tài/Xỉu Góc từ aiscore.com.

Bỏ qua toàn bộ trận chuẩn bị diễn ra (Scheduled) và trận đã kết thúc (FT).
Gộp chung danh sách trận Live + diễn biến chi tiết trong trận (Góc H1/H2, Attacks,
Dangerous Attacks, Sút trúng/trượt/bị chặn, Kiểm soát bóng, Thẻ phạt, Kèo Mở/Live,
Sự kiện chính, Dự phóng & Gợi ý Tài/Xỉu Góc) vào 1 tab duy nhất: AiScore_Live_Goc.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote
import requests

DEFAULT_LIVE_SHEET = "AiScore_Live_Goc"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEBAPP_FILE = os.path.join(BASE_DIR, "webapp_url.txt")
LIVE_CACHE_FILE = os.path.join(BASE_DIR, "live_cache.json")

# JS chạy trực tiếp trên tab https://www.aiscore.com/ (lọc chỉ trận Live) hoặc /match-... (đọc diễn biến chi tiết)
AISCORE_CONSOLE_SNIPPET = r"""(async () => {
  if (window.__aiScoreSyncRunning) { alert('Đang chạy thu thập AiScore Live, vui lòng đợi vài giây...'); return; }
  window.__aiScoreSyncRunning = true;

  const cl = s => (s || '').replace(/[ \t]+/g, ' ').trim();
  const nm = s => (s || '').split(/\r?\n/).map(cl).filter(Boolean).join('\n');
  const sleep = ms => new Promise(r => setTimeout(r, ms));

  let box = document.getElementById('__aiscore_sync_hud');
  if (box) box.remove();
  box = document.createElement('div');
  box.id = '__aiscore_sync_hud';
  box.style.cssText = 'position:fixed;top:14px;right:14px;z-index:2147483647;background:#0f172a;color:#e2e8f0;border:2px solid #38bdf8;border-radius:10px;padding:12px 16px;font:600 13px/1.45 system-ui,sans-serif;box-shadow:0 10px 28px rgba(0,0,0,.45);max-width:400px;';
  document.body.appendChild(box);
  const setHud = (msg, color = '#38bdf8', extraBtn = null) => {
    box.style.borderColor = color;
    box.innerHTML = '';
    const span = document.createElement('div');
    span.textContent = msg;
    box.appendChild(span);
    if (extraBtn) box.appendChild(extraBtn);
  };

  const isDetailPage = location.pathname.includes('/match-') && !document.querySelector('.comp-container');

  try {
    if (isDetailPage) {
      // === ĐỌC DIỄN BIẾN CHI TIẾT TRẬN ĐANG DIỄN RA (/match-...) ===
      setHud('⏳ Đang đọc diễn biến & kèo Live của trận đấu...');
      const league = cl(document.querySelector('.comp-name a, .comp-name')?.innerText || '');
      const home = cl(document.querySelector('.home-box .teamName a, a[itemprop="homeTeam"], .home-box .teamName')?.innerText || '');
      const away = cl(document.querySelector('.away-box .teamName a, a[itemprop="awayTeam"], .away-box .teamName')?.innerText || '');
      const homeScore = cl(document.querySelector('.matchStatus2 .home-score')?.innerText || '');
      const awayScore = cl(document.querySelector('.matchStatus2 .away-score')?.innerText || '');
      const statusText = cl(document.querySelector('.scoreBox .h-16 .color-red, .matchStatus2 .color-red')?.innerText || '');
      const htText = cl(document.querySelector('.scoreBox .smallStatus')?.innerText || '');

      // Chỉ nhận trận đang diễn ra (nếu là trận chưa đá chưa có color-red/HT/phút thì vẫn đọc nếu có stats, nhưng gắn cờ rõ)
      const cornersHome = cl(document.querySelector('.stats .home .corners')?.innerText || '');
      const cornersAway = cl(document.querySelector('.stats .away .corners')?.innerText || '');
      const ycHome = cl(document.querySelector('.stats .home .yellow-card')?.innerText || '');
      const ycAway = cl(document.querySelector('.stats .away .yellow-card')?.innerText || '');
      const rcHome = cl(document.querySelector('.stats .home .red-card')?.innerText || '');
      const rcAway = cl(document.querySelector('.stats .away .red-card')?.innerText || '');
      const possBars = Array.from(document.querySelectorAll('.stats .el-progress[aria-valuenow]')).map(el => el.getAttribute('aria-valuenow') || '');

      const trackerStats = {};
      for (const row of document.querySelectorAll('.stats2 > div.flex.border-box')) {
        const lbl = cl(row.querySelector('.text-center')?.innerText || '');
        const hv = cl(row.querySelector('.mr-xs')?.innerText || '');
        const av = cl(row.querySelector('.ml-xs')?.innerText || '');
        if (lbl) trackerStats[lbl] = [hv, av];
      }

      const readStatsInfo = () => {
        const info = {};
        const boxInfo = document.querySelector('.statsInfo');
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
      const periodBtns = Array.from(document.querySelectorAll('.statsInfo .btnBox span'));
      const btnH1 = periodBtns.find(b => /1st\s*Half/i.test(cl(b.innerText)));
      const btnMatch = periodBtns.find(b => /Match/i.test(cl(b.innerText)));
      if (btnH1 && !btnH1.classList.contains('activeBtn')) {
        btnH1.click();
        await sleep(220);
        h1StatsInfo = readStatsInfo();
        if (btnMatch) {
          btnMatch.click();
          await sleep(120);
        }
      }

      const readOddsCol = (sel) => {
        const rows = [];
        for (const r of document.querySelectorAll(`.flex.odds ${sel} .row.box`)) {
          const vals = Array.from(r.children).map(c => cl(c.innerText)).filter(Boolean);
          rows.push(vals.join(' | '));
        }
        return rows;
      };

      const events = [];
      const comm = document.querySelector('#Commentary');
      if (comm) {
        for (const cb of comm.querySelectorAll('.list .child-box')) {
          const t = cl(cb.innerText);
          if (t && t.length <= 120) events.push(t);
          if (events.length >= 8) break;
        }
      }

      const detailItem = {
        source_type: 'aiscore_live_detail',
        href: location.href,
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

      const payloadStr = JSON.stringify({ source: location.href, captured_at: new Date().toISOString(), items: [detailItem] });
      let pushed = false;
      try {
        const resp = await fetch('http://127.0.0.1:8765/api/ingest', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ source: location.href, auto_push: true, items: [detailItem] })
        });
        const j = await resp.json();
        if (resp.ok && j.ok) {
          pushed = true;
          setHud(`✅ Đã gộp diễn biến ${home} vs ${away} vào tab ${j.sheet_name} (${j.count} trận Live)!`, '#22c55e');
          setTimeout(() => box && box.remove(), 6000);
        }
      } catch (e) {}

      if (!pushed) {
        const btn = document.createElement('button');
        btn.textContent = '📋 Copy diễn biến trận Live';
        btn.style.cssText = 'margin-top:8px;width:100%;padding:8px 10px;border:none;border-radius:6px;background:#22c55e;color:#052e16;font-weight:700;cursor:pointer;';
        btn.onclick = () => navigator.clipboard.writeText(payloadStr).then(() => {
          setHud('✅ Đã copy diễn biến trận! Dán vào tab 127.0.0.1:8765.', '#22c55e');
          setTimeout(() => box && box.remove(), 5000);
        });
        setHud('⚠️ Chưa bật Dong_Bo_AiScore.bat. Bấm Copy:', '#f59e0b', btn);
      }
      return;
    }

    // === TRANG DANH SÁCH https://www.aiscore.com/ — CHỈ LỌC TRẬN ĐANG LIVE (.status.minitext.on) ===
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
        await sleep(480);
      } else {
        trigger.click();
        await sleep(100);
      }
      return true;
    };

    const markets = ['Total Corners', '1 X 2', 'Asian Handicap', 'Total Goals'];
    if (document.querySelector('.oddListBox')) {
      for (let i = 0; i < markets.length; i++) {
        setHud(`⏳ [${i + 1}/4] Đang chuyển sang ${markets[i]}... (${matchMap.size} trận Live)`);
        if (await switchMarket(markets[i])) await scrollLiveOnly(markets[i]);
      }
      await switchMarket('Total Corners');
    } else {
      await scrollLiveOnly('AiScore Live');
    }
    window.scrollTo(0, 0);

    const items = Array.from(matchMap.values());
    if (!items.length) {
      setHud('ℹ️ Hiện không có trận nào đang diễn ra (Live) trên aiscore.com.', '#f59e0b');
      return;
    }

    const payloadStr = JSON.stringify({ source: location.href, captured_at: new Date().toISOString(), items });
    setHud(`⏳ Đang đồng bộ ${items.length} trận Live lên Google Sheet...`, '#f59e0b');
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
        setHud(`✅ Đã đẩy ${resJson.count} trận Live vào ${resJson.sheet_name}! Mở chi tiết từng trận để lấy thêm thống kê tấn công/góc.`, '#22c55e');
        setTimeout(() => box && box.remove(), 7500);
      }
    } catch (e) {}

    if (!pushed) {
      const btn = document.createElement('button');
      btn.textContent = `📋 Bấm Copy ${items.length} trận Live`;
      btn.style.cssText = 'margin-top:8px;width:100%;padding:8px 10px;border:none;border-radius:6px;background:#22c55e;color:#052e16;font-weight:700;cursor:pointer;';
      btn.onclick = () => navigator.clipboard.writeText(payloadStr).then(() => {
        setHud(`✅ Đã copy ${items.length} trận Live! Sang tab 127.0.0.1:8765 bấm "Đọc từ Clipboard".`, '#22c55e');
        setTimeout(() => box && box.remove(), 6000);
      });
      setHud(`⚠️ Chưa bật Dong_Bo_AiScore.bat. Đã gom ${items.length} trận Live:`, '#f59e0b', btn);
    }
  } finally {
    window.__aiScoreSyncRunning = false;
  }
})();"""

BOOKMARKLET_JS = "javascript:" + quote(
    "(async()=>{if(window.__aiScoreSyncRunning){alert('Đang chạy, vui lòng đợi...');return;}window.__aiScoreSyncRunning=true;"
    "const cl=s=>(s||'').replace(/[ \\t]+/g,' ').trim(),nm=s=>(s||'').split(/\\r?\\n/).map(cl).filter(Boolean).join('\\n'),sl=ms=>new Promise(r=>setTimeout(r,ms));"
    "let bx=document.getElementById('__aiscore_sync_hud');if(bx)bx.remove();"
    "bx=document.createElement('div');bx.id='__aiscore_sync_hud';"
    "bx.style.cssText='position:fixed;top:14px;right:14px;z-index:2147483647;background:#0f172a;color:#e2e8f0;border:2px solid #38bdf8;border-radius:10px;padding:12px 16px;font:600 13px/1.45 system-ui,sans-serif;box-shadow:0 10px 28px rgba(0,0,0,.45);max-width:400px;';"
    "document.body.appendChild(bx);"
    "const hud=(m,c='#38bdf8',b=null)=>{bx.style.borderColor=c;bx.innerHTML='';const d=document.createElement('div');d.textContent=m;bx.appendChild(d);if(b)bx.appendChild(b);};"
    "const isD=location.pathname.includes('/match-')&&!document.querySelector('.comp-container');"
    "try{if(isD){hud('⏳ Đang đọc diễn biến & kèo Live của trận...');"
    "const lg=cl(document.querySelector('.comp-name a,.comp-name')?.innerText||''),hm=cl(document.querySelector('.home-box .teamName a,a[itemprop=\"homeTeam\"],.home-box .teamName')?.innerText||''),aw=cl(document.querySelector('.away-box .teamName a,a[itemprop=\"awayTeam\"],.away-box .teamName')?.innerText||'');"
    "const hs=cl(document.querySelector('.matchStatus2 .home-score')?.innerText||''),as=cl(document.querySelector('.matchStatus2 .away-score')?.innerText||'');"
    "const st=cl(document.querySelector('.scoreBox .h-16 .color-red,.matchStatus2 .color-red')?.innerText||''),ht=cl(document.querySelector('.scoreBox .smallStatus')?.innerText||'');"
    "const ch=cl(document.querySelector('.stats .home .corners')?.innerText||''),ca=cl(document.querySelector('.stats .away .corners')?.innerText||'');"
    "const yh=cl(document.querySelector('.stats .home .yellow-card')?.innerText||''),ya=cl(document.querySelector('.stats .away .yellow-card')?.innerText||'');"
    "const rh=cl(document.querySelector('.stats .home .red-card')?.innerText||''),ra=cl(document.querySelector('.stats .away .red-card')?.innerText||'');"
    "const pb=Array.from(document.querySelectorAll('.stats .el-progress[aria-valuenow]')).map(e=>e.getAttribute('aria-valuenow')||'');"
    "const ts={};for(const r of document.querySelectorAll('.stats2 > div.flex.border-box')){const l=cl(r.querySelector('.text-center')?.innerText||'');if(l)ts[l]=[cl(r.querySelector('.mr-xs')?.innerText||''),cl(r.querySelector('.ml-xs')?.innerText||'')];}"
    "const rSI=()=>{const o={},b=document.querySelector('.statsInfo');if(!b)return o;"
    "const pn=Array.from(b.querySelectorAll('.ballPossession .num')).map(x=>cl(x.innerText));if(pn.length>=2)o['Possession']=[pn[0],pn[1]];"
    "const sn=Array.from(b.querySelectorAll('.totalShots .num')).map(x=>cl(x.innerText));if(sn.length>=2)o['Total Shots']=[sn[0],sn[1]];"
    "for(const li of b.querySelectorAll('ul.statsData > li')){const h1=cl(li.querySelector('.homeNum')?.innerText||''),a1=cl(li.querySelector('.awayNum')?.innerText||'');const c=li.cloneNode(true);c.querySelectorAll('.num').forEach(n=>n.remove());const l=cl(c.innerText);if(l)o[l]=[h1,a1];}return o;};"
    "const fSI=rSI();let h1SI={};const bs=Array.from(document.querySelectorAll('.statsInfo .btnBox span')),b1=bs.find(x=>/1st\\s*Half/i.test(cl(x.innerText))),bm=bs.find(x=>/Match/i.test(cl(x.innerText)));"
    "if(b1&&!b1.classList.contains('activeBtn')){b1.click();await sl(220);h1SI=rSI();if(bm){bm.click();await sl(120);}}"
    "const rO=s=>Array.from(document.querySelectorAll(`.flex.odds ${s} .row.box`)).map(r=>Array.from(r.children).map(c=>cl(c.innerText)).filter(Boolean).join(' | '));"
    "const evs=[];const cm=document.querySelector('#Commentary');if(cm){for(const cb of cm.querySelectorAll('.list .child-box')){const t=cl(cb.innerText);if(t&&t.length<=120)evs.push(t);if(evs.length>=8)break;}}"
    "const di={source_type:'aiscore_live_detail',href:location.href,league:lg,home:hm,away:aw,score:(hs!==''&&as!=='')?`${hs}-${as}`:'',status_text:st,ht_text:ht,corners_tracker:[ch,ca],yellow_cards:[yh,ya],red_cards:[rh,ra],possession_tracker:pb.slice(0,2),tracker_stats:ts,full_stats_info:fSI,h1_stats_info:h1SI,odds_eu:rO('.table.eu'),odds_asia:rO('.table.asia'),odds_bs:rO('.table.bs'),odds_corner:rO('.table.corner'),events:evs};"
    "const ps=JSON.stringify({source:location.href,captured_at:new Date().toISOString(),items:[di]});let ok=false;"
    "try{const r=await fetch('http://127.0.0.1:8765/api/ingest',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({source:location.href,auto_push:true,items:[di]})});const j=await r.json();if(r.ok&&j.ok){ok=true;hud(`✅ Đã gộp diễn biến ${hm} vs ${aw} vào ${j.sheet_name} (${j.count} trận Live)!`,'#22c55e');setTimeout(()=>bx&&bx.remove(),6000);}}catch(e){}"
    "if(!ok){const b=document.createElement('button');b.textContent='📋 Copy diễn biến trận Live';b.style.cssText='margin-top:8px;width:100%;padding:8px 10px;border:none;border-radius:6px;background:#22c55e;color:#052e16;font-weight:700;cursor:pointer;';b.onclick=()=>navigator.clipboard.writeText(ps).then(()=>{hud('✅ Đã copy diễn biến! Sang 127.0.0.1:8765 dán vào.','#22c55e');setTimeout(()=>bx&&bx.remove(),5000);});hud('⚠️ Chưa bật Dong_Bo_AiScore.bat. Bấm Copy:','#f59e0b',b);}return;}"
    "const ex=v=>{if(!v)return{home:'',away:'',score:''};const w=document.createTreeWalker(v,NodeFilter.SHOW_TEXT,null),ps=[];let n;while((n=w.nextNode())){const t=cl(n.nodeValue);if(t&&t!=='-'&&t!=='V')ps.push(t);}const ns=[],ts=[];for(const p of ps){if(/^\\d{1,2}$/.test(p))ns.push(p);else ts.push(p);}return{home:ts[0]||'',away:ts[1]||'',score:ns.length>=2?(ns[0]+'-'+ns[1]):''};};"
    "const lt=Array.from(document.querySelectorAll('.changTabBox .changeItem')).find(e=>/\\bLive\\b/i.test(cl(e.innerText)));if(lt&&!lt.classList.contains('activeLiveTab')){lt.click();await sl(450);}"
    "const mp=new Map();"
    "const col=mk=>{for(const cp of document.querySelectorAll('.comp-container')){const cn=cl(cp.querySelector('.title .country-name')?.innerText||'').replace(/:$/,''),ln=cl(cp.querySelector('.title .compe-name')?.innerText||''),lg=[cn,ln].filter(Boolean).join(' - ');"
    "for(const m of cp.querySelectorAll('a.match-container,a[href*=\"/match-\"]')){if(!m.querySelector('.v-st-box .status.minitext.on'))continue;const hr=m.getAttribute('href')||'',hf=hr?(hr.startsWith('http')?hr:('https://www.aiscore.com'+hr)):'';"
    "const st=nm(m.querySelector('.v-st-box')?.innerText||''),tt=ex(m.querySelector('.v-tt-box')),ft=cl(m.querySelector('.v-ft-box')?.innerText||'');"
    "const oc=Array.from(m.querySelectorAll('ul.newOddsBox li,ul.odds li')).map(li=>cl(li.innerText)).filter(Boolean);"
    "const k=hf?hf.replace(/\\/h2h$/,''):(st+'|'+tt.home+'|'+tt.away);if(!k)continue;"
    "let r=mp.get(k);if(!r){r={source_type:'aiscore_live_list',league:lg,href:hf,st_text:st,home:tt.home,away:tt.away,score:tt.score,ft_text:ft,markets:{}};mp.set(k,r);}"
    "else{if(lg&&!r.league)r.league=lg;if(tt.score)r.score=tt.score;if(ft)r.ft_text=ft;if(st)r.st_text=st;}"
    "if(mk&&oc.some(c=>c&&c!=='-'))r.markets[mk]=oc;}}};"
    "const sc=async lb=>{const se=document.scrollingElement||document.documentElement,step=Math.max(550,Math.floor(window.innerHeight*0.8));let y=0,ns=0;while(y<=Math.max(se.scrollHeight,document.body.scrollHeight)){window.scrollTo(0,y);await sl(110);col(lb);const vl=document.querySelectorAll('a.match-container .status.minitext.on').length;hud(`⏳ [${lb}] Đang lọc trận Live... (${mp.size} trận)`);if(vl===0&&mp.size>0){ns++;if(ns>=2)break;}else ns=0;const mx=Math.max(se.scrollHeight,document.body.scrollHeight);if(y+window.innerHeight>=mx)break;y+=step;}};"
    "const sw=async tn=>{const tr=document.querySelector('.oddListBox');if(!tr)return false;tr.click();await sl(140);const p=Array.from(document.querySelectorAll('.oddListBox .oddList p')).find(x=>cl(x.innerText)===tn);if(!p){if(document.querySelector('.oddListBox .oddList'))tr.click();return false;}if(!p.classList.contains('activeOddList')){p.click();await sl(480);}else{tr.click();await sl(100);}return true;};"
    "const mks=['Total Corners','1 X 2','Asian Handicap','Total Goals'];if(document.querySelector('.oddListBox')){for(let i=0;i<mks.length;i++){hud(`⏳ [${i+1}/4] Đổi sang ${mks[i]}... (${mp.size} trận Live)`);if(await sw(mks[i]))await sc(mks[i]);}await sw('Total Corners');}else{await sc('AiScore Live');}window.scrollTo(0,0);"
    "const items=Array.from(mp.values());if(!items.length){hud('ℹ️ Hiện không có trận nào đang diễn ra (Live).','#f59e0b');return;}"
    "const ps=JSON.stringify({source:location.href,captured_at:new Date().toISOString(),items});hud(`⏳ Đang đồng bộ ${items.length} trận Live lên Google Sheet...`,'#f59e0b');let ok=false;"
    "try{const r=await fetch('http://127.0.0.1:8765/api/ingest',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({source:location.href,auto_push:true,items})});const j=await r.json();if(r.ok&&j.ok){ok=true;hud(`✅ Đã đẩy ${j.count} trận Live vào ${j.sheet_name}! Mở trang chi tiết trận để gộp thêm diễn biến.`,'#22c55e');setTimeout(()=>bx&&bx.remove(),7500);}}catch(e){}"
    "if(!ok){const b=document.createElement('button');b.textContent=`📋 Bấm Copy ${items.length} trận Live`;b.style.cssText='margin-top:8px;width:100%;padding:8px 10px;border:none;border-radius:6px;background:#22c55e;color:#052e16;font-weight:700;cursor:pointer;';b.onclick=()=>navigator.clipboard.writeText(ps).then(()=>{hud(`✅ Đã copy ${items.length} trận Live! Sang 127.0.0.1:8765 bấm Đọc từ Clipboard.`,'#22c55e');setTimeout(()=>bx&&bx.remove(),6000);});hud(`⚠️ Chưa bật Dong_Bo_AiScore.bat. Đã gom ${items.length} trận Live:`,'#f59e0b',b);}"
    "}finally{window.__aiScoreSyncRunning=false;}})();"
)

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
    "Keo_Goc_Mo",
    "Keo_Goc_Truoc_Tran",
    "Keo_Goc_Live",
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
    "Su_Kien_Chinh",
]


def _load_live_cache():
    if os.path.exists(LIVE_CACHE_FILE):
        try:
            with open(LIVE_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("rows"), list):
                    return data
        except Exception:
            pass
    return {"rows": [], "updated_at": "", "last_push": "", "sheet_name": DEFAULT_LIVE_SHEET}


def _save_live_cache(state):
    with open(LIVE_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


LATEST_STATE = _load_live_cache()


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


def _extract_corner_line_from_text(corner_str):
    s = str(corner_str or "").strip()
    m = re.match(r"(\d+(?:\.\d+)?)(?:/(\d+(?:\.\d+)?))?", s)
    if not m:
        return None
    v1 = float(m.group(1))
    return (v1 + float(m.group(2))) / 2.0 if m.group(2) else v1


def _tinh_goi_y_tai_xiu_goc(minute, total_corners, da_per_min, shots_per_min, score_str, corner_line):
    proj_90 = round(total_corners * 90.0 / minute, 1) if (minute and minute >= 8 and total_corners is not None) else None
    score_diff = 0
    m_sc = re.match(r"(\d+)\s*-\s*(\d+)", str(score_str or ""))
    if m_sc:
        score_diff = abs(int(m_sc.group(1)) - int(m_sc.group(2)))

    if minute is None or total_corners is None:
        return proj_90, "Chưa đủ dữ kiện phút/góc"
    if minute >= 88:
        return proj_90, "Cuối trận (>88') - Hạn chế vào mới"

    if corner_line is not None and proj_90 is not None:
        if da_per_min is not None and shots_per_min is not None:
            if da_per_min >= 1.05 and shots_per_min >= 0.22 and proj_90 >= corner_line + 1.2 and score_diff <= 1:
                return proj_90, f"ƯU TIÊN TÀI GÓC (Dự phóng {proj_90} > {corner_line:g}, DA/p={da_per_min})"
            if da_per_min <= 0.72 and shots_per_min <= 0.16 and proj_90 <= corner_line - 1.2:
                return proj_90, f"NGHIÊNG XỈU GÓC (Dự phóng {proj_90} < {corner_line:g}, nhịp chậm)"
        if proj_90 >= corner_line + 1.5:
            return proj_90, f"Nghiêng Tài Góc (Dự phóng {proj_90} vs mốc {corner_line:g})"
        if proj_90 <= corner_line - 1.5:
            return proj_90, f"Nghiêng Xỉu Góc (Dự phóng {proj_90} vs mốc {corner_line:g})"
        return proj_90, f"Cân bằng (Dự phóng {proj_90} ~ mốc {corner_line:g})"

    if da_per_min is not None and shots_per_min is not None:
        if da_per_min >= 1.15 and shots_per_min >= 0.24:
            return proj_90, f"Nhịp ép TÀI GÓC mạnh (DA/p={da_per_min}, Sút/p={shots_per_min})"
        if da_per_min <= 0.70 and shots_per_min <= 0.15:
            return proj_90, f"Nhịp chậm nghiêng XỈU GÓC (DA/p={da_per_min})"
    return proj_90, f"Nhịp góc sơ bộ (Dự phóng ~{proj_90 if proj_90 is not None else '-'} góc)"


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

    corner_line = _extract_corner_line_from_text(keo_goc)
    proj_90, goi_y_goc = _tinh_goi_y_tai_xiu_goc(minute, tong_goc, None, None, ty_so_ft, corner_line)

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
        "Du_Phong_Goc_90": proj_90 if proj_90 is not None else "",
        "Keo_Goc_Live": keo_goc,
        "Keo_Chau_A_Live": keo_ca,
        "Keo_Tai_Xiu_Live": keo_tx,
        "Keo_1X2_Live": keo_1x2,
        "Goi_Y_Tai_Xiu_Goc": goi_y_goc,
        "Link_Tran": str(item.get("href") or "").strip(),
    })
    return row


def parse_live_detail_item(item, scan_time=""):
    """Chuẩn hóa diễn biến chi tiết từ trang trận Live (/match-...) — bỏ qua trận chưa đá."""
    status_text = str(item.get("status_text") or "").strip()
    if _is_scheduled_status(status_text):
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

    goc_str, tong_goc = _parse_pair_sum(fsi.get("Corner Kicks") or item.get("corners_tracker"))
    _, goc_h1_sum = _parse_pair_sum(h1si.get("Corner Kicks"))
    if goc_h1_sum is None and minute == 45 and tong_goc is not None:
        goc_h1_sum = tong_goc

    goc_h2_val = ""
    if tong_goc is not None and goc_h1_sum is not None and minute and minute > 45:
        goc_h2_val = max(0, tong_goc - goc_h1_sum)

    att_str, _ = _parse_pair_sum(ts.get("Attacks"))
    da_str, da_sum = _parse_pair_sum(ts.get("Dangerous Attacks"))
    sot_str, sot_sum = _parse_pair_sum(ts.get("Shots on target") or fsi.get("Shots on target"))
    soff_str, soff_sum = _parse_pair_sum(ts.get("Shots off target") or fsi.get("Shots off target"))
    blk_str, blk_sum = _parse_pair_sum(fsi.get("Blocked Shots"))
    _, tot_shots_sum = _parse_pair_sum(fsi.get("Total Shots"))

    if tot_shots_sum is None:
        parts = [v for v in (sot_sum, soff_sum, blk_sum) if v is not None]
        if parts:
            tot_shots_sum = sum(parts)

    poss_pair = fsi.get("Possession") or item.get("possession_tracker") or []
    poss_str = ""
    if isinstance(poss_pair, (list, tuple)) and len(poss_pair) >= 2:
        p0 = str(poss_pair[0]).replace("%", "").strip()
        p1 = str(poss_pair[1]).replace("%", "").strip()
        if p0 and p1:
            poss_str = f"{p0}%-{p1}%"

    yc_str, _ = _parse_pair_sum(fsi.get("Yellow Cards") or item.get("yellow_cards"))
    rc_str, _ = _parse_pair_sum(fsi.get("Red Cards") or item.get("red_cards"))
    off_str, _ = _parse_pair_sum(fsi.get("Offsides"))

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
    keo_ca_live = _get_row(odds_asia, 2) or _get_row(odds_asia, 1)
    keo_tx_live = _get_row(odds_bs, 2) or _get_row(odds_bs, 1)
    keo_1x2_live = _get_row(odds_eu, 2) or _get_row(odds_eu, 1)

    corner_line = _extract_corner_line_from_text(keo_goc_live)
    proj_90, goi_y_goc = _tinh_goi_y_tai_xiu_goc(
        minute, tong_goc, da_per_min, shots_per_min, ty_so_ft, corner_line
    )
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
        "Du_Phong_Goc_90": proj_90 if proj_90 is not None else "",
        "Keo_Goc_Mo": keo_goc_mo,
        "Keo_Goc_Truoc_Tran": keo_goc_pre,
        "Keo_Goc_Live": keo_goc_live,
        "Keo_Chau_A_Live": keo_ca_live,
        "Keo_Tai_Xiu_Live": keo_tx_live,
        "Keo_1X2_Live": keo_1x2_live,
        "Goi_Y_Tai_Xiu_Goc": goi_y_goc,
        "Su_Kien_Chinh": events_txt[:250],
        "Link_Tran": str(item.get("href") or "").strip(),
    })
    return row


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
        # Cập nhật danh sách các trận đang Live hiện tại, giữ lại diễn biến chi tiết đã thu thập của trận đó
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
                if old.get("Goi_Y_Tai_Xiu_Goc") and "DA/p=" in str(old.get("Goi_Y_Tai_Xiu_Goc")):
                    combined["Goi_Y_Tai_Xiu_Goc"] = old["Goi_Y_Tai_Xiu_Goc"]
                merged.append(combined)
            else:
                merged.append(nr)
        return merged

    # kind == "live_detail": cập nhật/thêm vào đúng trận trong bảng hiện tại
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
  <title>AiScore Live &amp; Diễn biến Tài/Xỉu Góc → Google Sheet</title>
  <style>
    :root {{ --bg:#0f172a; --card:#1e293b; --border:#334155; --text:#e2e8f0; --muted:#94a3b8; --accent:#22c55e; --blue:#38bdf8; --warn:#f59e0b; --danger:#ef4444; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); padding:20px; }}
    .wrap {{ max-width:1400px; margin:0 auto; display:grid; gap:16px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:18px; }}
    h1 {{ margin:0 0 6px; font-size:20px; }}
    h2 {{ margin:0 0 10px; font-size:15px; color:var(--blue); }}
    p, li {{ color:var(--muted); font-size:13.5px; line-height:1.5; }}
    .row {{ display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
    input[type=text], textarea {{
      width:100%; background:#0b1220; color:var(--text); border:1px solid var(--border);
      border-radius:8px; padding:10px 12px; font-size:13.5px;
    }}
    textarea {{ min-height:85px; font-family:ui-monospace,Consolas,monospace; font-size:12.5px; }}
    button, .bm-btn {{
      background:var(--accent); color:#052e16; border:none; border-radius:8px; padding:9px 14px;
      font-weight:700; font-size:13.5px; cursor:pointer; text-decoration:none; display:inline-block;
    }}
    button.sec {{ background:#334155; color:var(--text); font-weight:600; }}
    button.blue, .bm-btn {{ background:var(--blue); color:#082f49; }}
    button.warn {{ background:var(--warn); color:#451a03; }}
    button.danger {{ background:#7f1d1d; color:#fecaca; }}
    button:disabled {{ opacity:0.5; cursor:not-allowed; }}
    .status {{ padding:10px 12px; border-radius:8px; background:#0b1220; border:1px solid var(--border); font-size:13px; margin-top:10px; white-space:pre-wrap; }}
    .ok {{ border-color:#16a34a; color:#86efac; }}
    .err {{ border-color:#dc2626; color:#fca5a5; }}
    table {{ width:100%; border-collapse:collapse; font-size:12px; margin-top:10px; }}
    th, td {{ border-bottom:1px solid var(--border); padding:6px 8px; text-align:left; white-space:nowrap; }}
    th {{ color:var(--blue); position:sticky; top:0; background:#0b1220; }}
    .table-box {{ max-height:420px; overflow:auto; border:1px solid var(--border); border-radius:8px; }}
    code {{ background:#0b1220; padding:2px 6px; border-radius:4px; color:#cbd5e1; }}
  </style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>AiScore Live &amp; Diễn biến Tài/Xỉu Góc (Chỉ lấy trận đang diễn ra)</h1>
    <p>Bỏ qua toàn bộ trận chuẩn bị diễn ra. Gộp chung danh sách trận Live + diễn biến chi tiết trong trận (Góc H1/H2, Attacks, Dangerous Attacks, Sút, Bóng, Thẻ, Kèo Góc Mở/Live) vào <b>1 tab duy nhất</b>: <code>{DEFAULT_LIVE_SHEET}</code>.</p>
  </div>

  <div class="card">
    <h2>Bước 1: Cấu hình WEBAPP_URL</h2>
    <div class="row">
      <div style="flex:1;min-width:260px;"><input id="webappUrl" type="text" placeholder="Dán https://script.google.com/macros/s/.../exec" /></div>
      <button class="sec" onclick="saveUrl()">Lưu WEBAPP_URL</button>
    </div>
    <div id="urlStatus" class="status">Đang kiểm tra cấu hình...</div>
  </div>

  <div class="card">
    <h2>Bước 2: Kéo nút Bookmark (Chỉ lấy trận ĐANG DIỄN RA)</h2>
    <div class="row" style="margin-bottom:8px;">
      <a class="bm-btn" href="{bookmarklet_href}" title="Kéo nút này lên thanh Dấu trang">📌 Kéo lên Bookmark: AiScore Live Góc</a>
      <button class="sec" onclick="copySnippet()">Copy đoạn JS (F12 Console)</button>
    </div>
    <p style="margin:0;">
      1) Mở <code>https://www.aiscore.com/</code> → bấm Bookmark để lọc <b>chỉ các trận đang đá</b> lên bảng.<br/>
      2) Bấm <b>Mở các trận chưa có diễn biến</b> (hoặc click <i>Mở trận ↗</i> ở bảng dưới), sang tab từng trận bấm chính nút Bookmark đó 1 cái → toàn bộ <i>Attacks, Dangerous Attacks, Sút, Góc H1/H2, Bóng, Thẻ</i> sẽ <b>tự gộp vào đúng dòng trận đó</b> và đẩy lên Google Sheet!
    </p>
  </div>

  <div class="card">
    <h2>Bước 3: Bảng Live hợp nhất &amp; Diễn biến soi Góc</h2>
    <div class="row" style="margin-bottom:10px;">
      <button class="blue" onclick="refreshLatest(true)">Làm mới bảng</button>
      <button class="warn" id="openMissingBtn" onclick="openMissingMatches()" disabled>Mở trận chưa có diễn biến (tối đa 4)</button>
      <button class="sec" onclick="copySummary()">Copy tóm tắt phân tích Góc</button>
      <button class="sec" onclick="loadClipboard()">Đọc từ Clipboard</button>
      <div style="width:190px;"><input id="sheetName" type="text" value="{DEFAULT_LIVE_SHEET}" /></div>
      <button id="pushBtn" onclick="pushSheet()" disabled>Đẩy lại lên Google Sheet</button>
      <button class="danger" onclick="clearCache()">Xóa bảng cũ</button>
    </div>
    <textarea id="rawInput" placeholder="Hoặc dán (Ctrl+V) JSON vào đây rồi bấm Phân tích..."></textarea>
    <div style="margin-top:8px;"><button class="sec" onclick="parseTextarea()">Phân tích ô bên trên</button></div>
    <div id="syncStatus" class="status">Sẵn sàng nhận dữ liệu các trận đang diễn ra từ aiscore.com...</div>
    <div id="previewBox" class="table-box" style="display:none;margin-top:10px;">
      <table>
        <thead id="previewHead"></thead>
        <tbody id="previewBody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
const SNIPPET = {snippet_json};
let parsedRows = [];
let lastSeenUpdate = '';

const COLS = [
  'Trang_Thai_Du_Lieu','Giai_Dau','Tran_Dau','Phut_Live','Ty_So_FT','Ty_So_HT',
  'Phat_Goc_H_A','Tong_Goc','Goc_H1','Goc_H2',
  'Tan_Cong_H_A','Tan_Cong_Nguy_Hiem_H_A','DA_Moi_Phut',
  'Sut_Trung_Dich_H_A','Sut_Truot_H_A','Sut_Bi_Chan_H_A','Tong_Sut','Sut_Moi_Phut',
  'Kiem_Soat_Bong_%','The_Vang_H_A','The_Do_H_A','Du_Phong_Goc_90',
  'Keo_Goc_Mo','Keo_Goc_Live','Keo_Chau_A_Live','Keo_Tai_Xiu_Live','Goi_Y_Tai_Xiu_Goc','Link_Tran'
];

async function init() {{
  const r = await fetch('/api/status');
  const d = await r.json();
  const el = document.getElementById('urlStatus');
  if (d.has_webapp_url) {{
    el.className = 'status ok';
    el.textContent = 'Đã sẵn sàng WEBAPP_URL: ' + d.masked_url;
  }} else {{
    el.className = 'status err';
    el.textContent = 'Chưa lưu WEBAPP_URL.';
  }}
  await refreshLatest(false);
  setInterval(() => refreshLatest(false), 2000);
}}

async function refreshLatest(force) {{
  try {{
    const r = await fetch('/api/latest');
    const d = await r.json();
    if (d.rows && (force || d.updated_at !== lastSeenUpdate)) {{
      lastSeenUpdate = d.updated_at || '';
      if (d.sheet_name) document.getElementById('sheetName').value = d.sheet_name;
      renderRows(d.rows);
      const st = document.getElementById('syncStatus');
      if (d.rows.length) {{
        const fullCnt = d.rows.filter(x => x.Trang_Thai_Du_Lieu === 'Đã có diễn biến đầy đủ').length;
        st.className = 'status ok';
        st.textContent = `Đang theo dõi ${{d.rows.length}} trận Live (${{fullCnt}} trận đã có diễn biến đầy đủ) lúc ${{d.updated_at}}` + (d.last_push ? ` | Google Sheet: ${{d.last_push}}` : '');
      }} else {{
        st.className = 'status';
        st.textContent = 'Bảng trống. Hãy bấm Bookmark trên https://www.aiscore.com/ để lấy các trận đang diễn ra.';
      }}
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
  navigator.clipboard.writeText(SNIPPET).then(() => alert('Đã copy đoạn JS! Vào aiscore.com -> F12 -> Console -> Ctrl+V -> Enter.'));
}}

function openMissingMatches() {{
  const missing = parsedRows.filter(r => r.Link_Tran && r.Trang_Thai_Du_Lieu !== 'Đã có diễn biến đầy đủ').slice(0, 4);
  if (!missing.length) {{ alert('Tất cả trận Live trong bảng đã có diễn biến đầy đủ!'); return; }}
  for (const r of missing) window.open(r.Link_Tran, '_blank');
}}

async function copySummary() {{
  if (!parsedRows.length) {{ alert('Chưa có dữ liệu trận đấu.'); return; }}
  const r = await fetch('/api/summary-text', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{rows:parsedRows}}) }});
  const d = await r.json();
  if (d.text) {{
    await navigator.clipboard.writeText(d.text);
    alert('Đã copy bản tóm tắt diễn biến & góc vào Clipboard!');
  }}
}}

function renderRows(rows) {{
  parsedRows = rows || [];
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
    th.textContent = c;
    htr.appendChild(th);
  }}
  head.appendChild(htr);

  for (const row of parsedRows) {{
    const tr = document.createElement('tr');
    for (const k of COLS) {{
      const td = document.createElement('td');
      if (k === 'Link_Tran' && row[k]) {{
        const a = document.createElement('a');
        a.href = row[k];
        a.target = '_blank';
        a.textContent = 'Mở trận ↗';
        a.style.color = '#38bdf8';
        td.appendChild(a);
      }} else {{
        td.textContent = row[k] ?? '';
        if (k === 'Trang_Thai_Du_Lieu') {{
          td.style.color = row[k] === 'Đã có diễn biến đầy đủ' ? '#4ade80' : '#fbbf24';
        }}
      }}
      tr.appendChild(td);
    }}
    body.appendChild(tr);
  }}
  box.style.display = 'block';
  btn.disabled = false;
  ob.disabled = !parsedRows.some(r => r.Link_Tran && r.Trang_Thai_Du_Lieu !== 'Đã có diễn biến đầy đủ');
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
  const r = await fetch('/api/parse', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{raw_content:raw}}) }});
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
  const r = await fetch('/api/push', {{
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
  await fetch('/api/clear', {{ method:'POST' }});
  lastSeenUpdate = '';
  await refreshLatest(true);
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

    def _merge_and_save(self, kind, new_rows, sheet_name, auto_push=False):
        merged = merge_unified_live_rows(LATEST_STATE.get("rows"), new_rows, kind)
        resp_text = ""
        pushed = False
        url = resolve_webapp_url()
        if auto_push and url and merged:
            resp_text = push_to_google_sheet(url, sheet_name, "replace", merged)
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

            if self.path == "/api/parse-clipboard":
                raw = read_clipboard_text()
                kind, rows = normalize_aiscore_payload(raw)
                if not rows:
                    self._send_json(200, {"ok": False, "rows": [], "raw_preview": raw[:8000]})
                    return
                merged, _, _ = self._merge_and_save(kind, rows, LATEST_STATE.get("sheet_name") or DEFAULT_LIVE_SHEET, auto_push=False)
                self._send_json(200, {"ok": True, "kind": kind, "rows": merged, "raw_preview": raw[:8000]})
                return

            if self.path == "/api/parse":
                data = self._read_json()
                kind, rows = normalize_aiscore_payload(data.get("raw_content", ""))
                if not rows:
                    self._send_json(200, {"ok": False, "rows": []})
                    return
                merged, _, _ = self._merge_and_save(kind, rows, LATEST_STATE.get("sheet_name") or DEFAULT_LIVE_SHEET, auto_push=False)
                self._send_json(200, {"ok": True, "kind": kind, "rows": merged})
                return

            if self.path == "/api/summary-text":
                data = self._read_json()
                rows = data.get("rows") or LATEST_STATE.get("rows") or []
                self._send_json(200, {"ok": True, "text": format_live_summary_text(rows)})
                return

            if self.path == "/api/push":
                data = self._read_json()
                url = resolve_webapp_url()
                if not url:
                    self._send_json(400, {"ok": False, "error": "Chưa lưu WEBAPP_URL ở Bước 1."})
                    return
                rows = data.get("rows") or LATEST_STATE.get("rows") or []
                sheet_name = str(data.get("sheet_name") or DEFAULT_LIVE_SHEET).strip()
                resp_text = push_to_google_sheet(url, sheet_name, "replace", rows)
                LATEST_STATE["rows"] = rows
                LATEST_STATE["sheet_name"] = sheet_name
                LATEST_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                LATEST_STATE["last_push"] = resp_text
                _save_live_cache(LATEST_STATE)
                self._send_json(200, {"ok": True, "sheet_name": sheet_name, "response": resp_text})
                return

            if self.path == "/api/clear":
                LATEST_STATE["rows"] = []
                LATEST_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                LATEST_STATE["last_push"] = ""
                _save_live_cache(LATEST_STATE)
                self._send_json(200, {"ok": True})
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
    parser.add_argument("--ui", action="store_true", help="Mở giao diện web cục bộ trên trình duyệt.")
    parser.add_argument("--port", type=int, default=8765, help="Cổng chạy giao diện --ui (mặc định: 8765).")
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
        start_ui_server(port=args.port, open_browser=not args.no_browser)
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

    resp_text = push_to_google_sheet(webapp_url, args.sheet, "replace", merged)
    LATEST_STATE["rows"] = merged
    LATEST_STATE["sheet_name"] = args.sheet
    LATEST_STATE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    LATEST_STATE["last_push"] = resp_text
    _save_live_cache(LATEST_STATE)
    print(f"Đồng bộ Google Sheet ({args.sheet}): {resp_text}")


if __name__ == "__main__":
    main()
