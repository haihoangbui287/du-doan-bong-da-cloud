import io
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import duckdb
import numpy as np
import pandas as pd
import requests
import penaltyblog as pb

WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
DB_PATH = "quant_sports.duckdb"
SO_NGAY_QUET = 3

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.espn.com/",
}

# (espn_slug, ten_giai_chuan, nhom_dna, football_data_csv_path_optional)
DANH_SACH_GIAI = [
    # Nhóm 1: Sở trường Cửa Dưới & Xỉu -> Zero-Inflated Poisson
    ("jpn.1", "JPN-J1 League", "1. Cửa Dưới & Xỉu", "new/JPN.csv"),
    ("kor.1", "KOR-K League 1", "1. Cửa Dưới & Xỉu", ""),
    ("esp.2", "ESP-La Liga 2", "1. Cửa Dưới & Xỉu", "mmz4281/2627/SP2.csv"),
    ("fra.2", "FRA-Ligue 2", "1. Cửa Dưới & Xỉu", "mmz4281/2627/F2.csv"),
    ("arg.1", "ARG-Primera Division", "1. Cửa Dưới & Xỉu", "new/ARG.csv"),
    ("eng.4", "ENG-League 2", "1. Cửa Dưới & Xỉu", "mmz4281/2627/E3.csv"),

    # Nhóm 2: Sở trường Chủ Nhà & Cửa Trên Uy Tín -> Dixon-Coles Time-Decay
    ("eng.1", "ENG-Premier League", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/E0.csv"),
    ("eng.2", "ENG-Championship", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/E1.csv"),
    ("eng.3", "ENG-League 1", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/E2.csv"),
    ("ita.1", "ITA-Serie A", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/I1.csv"),
    ("esp.1", "ESP-La Liga", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/SP1.csv"),
    ("fra.1", "FRA-Ligue 1", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/F1.csv"),
    ("ned.1", "NED-Eredivisie", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/N1.csv"),
    ("por.1", "POR-Primeira Liga", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/P1.csv"),
    ("tur.1", "TUR-Super Lig", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/T1.csv"),
    ("bel.1", "BEL-Pro League", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/B1.csv"),
    ("sco.1", "SCO-Premiership", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "mmz4281/2627/SC0.csv"),
    ("bra.1", "BRA-Serie A", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "new/BRA.csv"),
    ("mex.1", "MEX-Liga MX", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)", "new/MEX.csv"),

    # Nhóm 3: Sở trường Chủ -0.5 & Xỉu 2.25 -> Zero-Inflated Poisson
    ("ita.2", "ITA-Serie B", "3. Chủ -0.5 & Xỉu 2.25", "mmz4281/2627/I2.csv"),
    ("bra.2", "BRA-Serie B", "3. Chủ -0.5 & Xỉu 2.25", ""),
    ("gre.1", "GRE-Super League", "3. Chủ -0.5 & Xỉu 2.25", "mmz4281/2627/G1.csv"),
    ("rou.1", "ROU-Liga I", "3. Chủ -0.5 & Xỉu 2.25", "new/ROU.csv"),
    ("pol.1", "POL-Ekstraklasa", "3. Chủ -0.5 & Xỉu 2.25", "new/POL.csv"),

    # Nhóm 4: Sở trường Tài Bàn Thắng & Tài Live -> Negative Binomial
    ("ger.1", "GER-Bundesliga", "4. Tài Bàn Thắng & Tài Live", "mmz4281/2627/D1.csv"),
    ("ger.2", "GER-2. Bundesliga", "4. Tài Bàn Thắng & Tài Live", "mmz4281/2627/D2.csv"),
    ("ned.2", "NED-Eerste Divisie", "4. Tài Bàn Thắng & Tài Live", ""),
    ("aus.1", "AUS-A-League", "4. Tài Bàn Thắng & Tài Live", ""),
    ("usa.1", "USA-MLS", "4. Tài Bàn Thắng & Tài Live", "new/USA.csv"),
    ("sui.1", "SUI-Super League", "4. Tài Bàn Thắng & Tài Live", "new/SWZ.csv"),
    ("aut.1", "AUT-Bundesliga", "4. Tài Bàn Thắng & Tài Live", "new/AUT.csv"),
    ("den.1", "DEN-Superliga", "4. Tài Bàn Thắng & Tài Live", "new/DNK.csv"),
    ("nor.1", "NOR-Eliteserien", "4. Tài Bàn Thắng & Tài Live", "new/NOR.csv"),
    ("swe.1", "SWE-Allsvenskan", "4. Tài Bàn Thắng & Tài Live", "new/SWE.csv"),
    ("chn.1", "CHN-Super League", "4. Tài Bàn Thắng & Tài Live", "new/CHN.csv"),
    ("eng.5", "ENG-National League", "4. Tài Bàn Thắng & Tài Live", "mmz4281/2627/EC.csv"),
]

# Các giải Cúp Quốc Gia trên ESPN (quét đầy đủ BXH/H2H/Đội hình/Biến động kèo sang tab riêng)
DANH_SACH_CUP = [
    ("ger.dfb_pokal", "GER-DFB Pokal", "Cúp Quốc Gia"),
    ("ita.coppa_italia", "ITA-Coppa Italia", "Cúp Quốc Gia"),
    ("esp.copa_del_rey", "ESP-Copa del Rey", "Cúp Quốc Gia"),
    ("eng.fa", "ENG-FA Cup", "Cúp Quốc Gia"),
    ("eng.league_cup", "ENG-EFL Cup", "Cúp Quốc Gia"),
]

_SUMMARY_CACHE = {}


def tai_espn_don_le(slug, date_token):
    """Gọi ESPN theo ngày đơn lẻ (YYYYMMDD) hoặc tháng (YYYYMM) — tránh dùng range YYYYMMDD-YYYYMMDD đã bị ESPN chặn."""
    for host in ("site.web.api.espn.com", "site.api.espn.com"):
        url = f"https://{host}/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={date_token}&limit=300"
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code == 200:
                return r.json().get("events", [])
        except Exception:
            continue
    return []


def tai_espn_summary(slug, match_id):
    """Lấy ESPN Summary API (kèm cache theo trận để tránh gọi trùng lặp)."""
    key = (slug, str(match_id))
    if key in _SUMMARY_CACHE:
        return _SUMMARY_CACHE[key]
    for host in ("site.web.api.espn.com", "site.api.espn.com"):
        url = f"https://{host}/apis/site/v2/sports/soccer/{slug}/summary?event={match_id}"
        try:
            r = requests.get(url, headers=HEADERS, timeout=12)
            if r.status_code == 200:
                data = r.json()
                _SUMMARY_CACHE[key] = data
                return data
        except Exception:
            continue
    _SUMMARY_CACHE[key] = {}
    return {}


def tai_lich_su_football_data(csv_path, ten_giai):
    """Nguồn dự phòng miễn phí từ football-data.co.uk cho mùa 2026/2026-27 (kèm thống kê sút/góc nếu có)."""
    if not csv_path:
        return [], []
    url = f"https://www.football-data.co.uk/{csv_path}"
    rows = []
    stats_rows = []
    try:
        r = requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=20)
        if r.status_code != 200 or not r.text.strip():
            return [], []
        df = pd.read_csv(io.StringIO(r.text), on_bad_lines="skip")
        h_col = "HomeTeam" if "HomeTeam" in df.columns else ("Home" if "Home" in df.columns else None)
        a_col = "AwayTeam" if "AwayTeam" in df.columns else ("Away" if "Away" in df.columns else None)
        hg_col = "FTHG" if "FTHG" in df.columns else ("HG" if "HG" in df.columns else None)
        ag_col = "FTAG" if "FTAG" in df.columns else ("AG" if "AG" in df.columns else None)
        if not all([h_col, a_col, hg_col, ag_col, "Date" in df.columns]):
            return [], []
        df = df.dropna(subset=[h_col, a_col, hg_col, ag_col, "Date"])

        def _opt_int(val):
            try:
                if pd.isna(val):
                    return None
                return int(float(val))
            except (ValueError, TypeError):
                return None

        for _, row in df.iterrows():
            dt = pd.to_datetime(str(row["Date"]), dayfirst=True, errors="coerce")
            if pd.isna(dt) or dt.year < 2025:
                continue
            dt_iso = dt.strftime("%Y-%m-%dT12:00:00Z")
            h_name = str(row[h_col]).strip()
            a_name = str(row[a_col]).strip()
            mid = f"fd_{ten_giai}_{dt.strftime('%Y%m%d')}_{h_name}_{a_name}"
            rows.append((
                mid, ten_giai, dt_iso, h_name, a_name,
                int(float(row[hg_col])), int(float(row[ag_col]))
            ))

            hc = _opt_int(row.get("HC"))
            ac = _opt_int(row.get("AC"))
            hs = _opt_int(row.get("HS"))
            as_ = _opt_int(row.get("AS"))
            hst = _opt_int(row.get("HST"))
            ast = _opt_int(row.get("AST"))
            if any(v is not None for v in (hc, ac, hs, as_, hst, ast)):
                stats_rows.append((
                    mid, ten_giai, dt_iso, h_name, a_name,
                    hc, ac, hs, as_, hst, ast, None, None
                ))
    except Exception as ex:
        print(f"[Fallback CSV {csv_path}] {ex}")
    return rows, stats_rows


def khoi_tao_duckdb(con):
    con.execute("""
        CREATE TABLE IF NOT EXISTS espn_history_cache (
            match_id VARCHAR PRIMARY KEY,
            league VARCHAR,
            match_date VARCHAR,
            home_team VARCHAR,
            away_team VARCHAR,
            hg INTEGER,
            ag INTEGER
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS espn_match_stats_cache (
            match_id VARCHAR PRIMARY KEY,
            league VARCHAR,
            match_date VARCHAR,
            home_team VARCHAR,
            away_team VARCHAR,
            home_corners INTEGER,
            away_corners INTEGER,
            home_shots INTEGER,
            away_shots INTEGER,
            home_sot INTEGER,
            away_sot INTEGER,
            home_poss DOUBLE,
            away_poss DOUBLE
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS espn_sync_meta (
            league VARCHAR PRIMARY KEY,
            last_synced_date VARCHAR
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS odds_snapshots (
            match_id VARCHAR,
            snapshot_time VARCHAR,
            league VARCHAR,
            home_team VARCHAR,
            away_team VARCHAR,
            kickoff_utc VARCHAR,
            market_details VARCHAR,
            fair_home DOUBLE,
            fair_draw DOUBLE,
            fair_away DOUBLE,
            fair_ah_m05 DOUBLE,
            fair_ah_p05 DOUBLE,
            fair_o25 DOUBLE,
            fair_u25 DOUBLE
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS predictions_log (
            match_id VARCHAR PRIMARY KEY,
            created_at_vn VARCHAR,
            kickoff_utc VARCHAR,
            kickoff_vn VARCHAR,
            league VARCHAR,
            nhom_dna VARCHAR,
            home_team VARCHAR,
            away_team VARCHAR,
            pick_label VARCHAR,
            model_prob DOUBLE,
            entry_odds DOUBLE,
            closing_odds DOUBLE,
            clv_pct DOUBLE,
            kelly_stake_pct DOUBLE,
            congestion_flag VARCHAR,
            status VARCHAR DEFAULT 'PENDING',
            ft_score VARCHAR,
            ht_score VARCHAR,
            corners_total INTEGER,
            rps_score DOUBLE,
            pnl_units DOUBLE
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS league_thresholds (
            league VARCHAR PRIMARY KEY,
            min_prob_threshold DOUBLE,
            xi_decay DOUBLE,
            updated_at VARCHAR
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS team_dna (
            team_name VARCHAR PRIMARY KEY,
            league VARCHAR,
            matches_tracked INTEGER,
            handicap_dna VARCHAR,
            goal_tempo_dna VARCHAR,
            corner_dna VARCHAR,
            next_match_rule VARCHAR,
            updated_at VARCHAR
        )
    """)


def _trich_stat_espn(comp_obj):
    """Đọc các chỉ số thống kê sau trận từ object competitor của ESPN."""
    stats_map = {}
    for st in comp_obj.get("statistics", []) or []:
        name = st.get("name")
        val = st.get("displayValue")
        if name and val is not None:
            stats_map[name] = val

    def _to_int(key):
        try:
            return int(float(stats_map[key])) if key in stats_map else None
        except (ValueError, TypeError):
            return None

    def _to_float(key):
        try:
            return round(float(stats_map[key]), 1) if key in stats_map else None
        except (ValueError, TypeError):
            return None

    return (
        _to_int("wonCorners"),
        _to_int("totalShots"),
        _to_int("shotsOnTarget"),
        _to_float("possessionPct"),
    )


def luu_lich_su_espn_vao_cache(con, ten_giai, events):
    for ev in events:
        if ev.get("status", {}).get("type", {}).get("state") != "post":
            continue
        comps = ev.get("competitions", [{}])[0].get("competitors", [])
        if len(comps) < 2:
            continue
        h_obj = next((c for c in comps if c.get("homeAway") == "home"), None)
        a_obj = next((c for c in comps if c.get("homeAway") == "away"), None)
        if not h_obj or not a_obj:
            continue
        try:
            hg = int(float(h_obj.get("score", "")))
            ag = int(float(a_obj.get("score", "")))
            dt_str = ev.get("date", "")
            h_name = h_obj["team"]["displayName"]
            a_name = a_obj["team"]["displayName"]
            mid = f"espn_{ev.get('id')}"
            con.execute("""
                INSERT INTO espn_history_cache VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    hg = excluded.hg, ag = excluded.ag, match_date = excluded.match_date
            """, [mid, ten_giai, dt_str, h_name, a_name, hg, ag])

            hc, hs, hst, hposs = _trich_stat_espn(h_obj)
            ac, as_, ast, aposs = _trich_stat_espn(a_obj)
            if any(v is not None for v in (hc, ac, hs, as_, hst, ast, hposs, aposs)):
                con.execute("""
                    INSERT INTO espn_match_stats_cache VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(match_id) DO UPDATE SET
                        home_corners = excluded.home_corners,
                        away_corners = excluded.away_corners,
                        home_shots = excluded.home_shots,
                        away_shots = excluded.away_shots,
                        home_sot = excluded.home_sot,
                        away_sot = excluded.away_sot,
                        home_poss = excluded.home_poss,
                        away_poss = excluded.away_poss
                """, [mid, ten_giai, dt_str, h_name, a_name, hc, ac, hs, as_, hst, ast, hposs, aposs])
        except (ValueError, TypeError):
            continue


def dong_bo_lich_su_giai(con, slug, ten_giai, csv_path, hom_nay_utc):
    today_str = hom_nay_utc.strftime("%Y-%m-%d")
    meta = con.execute("SELECT last_synced_date FROM espn_sync_meta WHERE league = ?", [ten_giai]).fetchone()
    count_cached = con.execute("SELECT COUNT(*) FROM espn_history_cache WHERE league = ?", [ten_giai]).fetchone()[0]
    count_stats = con.execute("SELECT COUNT(*) FROM espn_match_stats_cache WHERE league = ?", [ten_giai]).fetchone()[0]

    if count_cached < 25:
        # Lần đầu chạy: quét 4 tháng gần nhất theo YYYYMM trên ESPN
        thang_da_quet = set()
        for d_off in (0, 31, 62, 93, 124):
            ym = (hom_nay_utc - timedelta(days=d_off)).strftime("%Y%m")
            if ym not in thang_da_quet:
                thang_da_quet.add(ym)
                luu_lich_su_espn_vao_cache(con, ten_giai, tai_espn_don_le(slug, ym))
                time.sleep(0.15)
    elif count_stats == 0:
        # Nâng cấp mới từ cache cũ: quét lại 1 tháng gần nhất để nạp thống kê góc/sút miễn phí
        thang_da_quet = set()
        for d_off in (0, 31):
            ym = (hom_nay_utc - timedelta(days=d_off)).strftime("%Y%m")
            if ym not in thang_da_quet:
                thang_da_quet.add(ym)
                luu_lich_su_espn_vao_cache(con, ten_giai, tai_espn_don_le(slug, ym))
                time.sleep(0.12)
    elif not meta or meta[0] != today_str:
        # Các ngày sau: chỉ quét 3 ngày gần nhất để cập nhật trận mới đá xong
        for d_off in range(1, 4):
            ymd = (hom_nay_utc - timedelta(days=d_off)).strftime("%Y%m%d")
            luu_lich_su_espn_vao_cache(con, ten_giai, tai_espn_don_le(slug, ymd))
            time.sleep(0.1)

    # Nếu vẫn ít dữ liệu thì nạp thêm từ football-data.co.uk CSV
    count_after = con.execute("SELECT COUNT(*) FROM espn_history_cache WHERE league = ?", [ten_giai]).fetchone()[0]
    if count_after < 20 and csv_path:
        hist_rows, stats_rows = tai_lich_su_football_data(csv_path, ten_giai)
        for row in hist_rows:
            con.execute("""
                INSERT INTO espn_history_cache VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO NOTHING
            """, list(row))
        for srow in stats_rows:
            con.execute("""
                INSERT INTO espn_match_stats_cache VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO NOTHING
            """, list(srow))

    con.execute("""
        INSERT INTO espn_sync_meta VALUES (?, ?)
        ON CONFLICT(league) DO UPDATE SET last_synced_date = excluded.last_synced_date
    """, [ten_giai, today_str])


def american_to_decimal(odds_val):
    """Chuyển đổi kèo Mỹ (+135, -150, EVEN) sang kèo thập phân (Decimal Odds)."""
    if odds_val is None:
        return None
    s = str(odds_val).strip().upper()
    if not s:
        return None
    if s in ("EVEN", "EV", "PK", "PICK"):
        return 2.00
    try:
        val = float(s.replace("+", ""))
    except ValueError:
        return None
    if val == 0:
        return None
    if val > 0:
        return round(1.0 + val / 100.0, 2)
    return round(1.0 + 100.0 / abs(val), 2)


def _chuan_hoa_line(line_val):
    """Chuẩn hóa chuỗi line kèo từ ESPN (vd 'o2.5' -> 2.5, '-0.5' -> -0.5)."""
    if line_val is None:
        return None
    s = str(line_val).strip().lower().lstrip("ou+")
    try:
        return float(s)
    except ValueError:
        return None


def phan_tich_keo_espn(comp, slug, match_id):
    """Trích xuất đầy đủ 1X2, Kèo Chấp, Tài/Xỉu (Decimal) từ ESPN Scoreboard hoặc Summary fallback."""
    odds_list = comp.get("odds", [])
    first_odds = odds_list[0] if isinstance(odds_list, list) and odds_list and isinstance(odds_list[0], dict) else {}

    if not first_odds:
        summary = tai_espn_summary(slug, match_id)
        pc = summary.get("pickcenter", [])
        if isinstance(pc, list) and pc and isinstance(pc[0], dict):
            first_odds = pc[0]

    provider = str((first_odds.get("provider") or {}).get("displayName") or (first_odds.get("provider") or {}).get("name") or "")
    details = str(first_odds.get("details", "") or "")

    ml = first_odds.get("moneyline") or {}
    ml_home_close = american_to_decimal(((ml.get("home") or {}).get("close") or {}).get("odds"))
    ml_home_open = american_to_decimal(((ml.get("home") or {}).get("open") or {}).get("odds"))
    ml_draw_close = american_to_decimal(
        ((ml.get("draw") or {}).get("close") or {}).get("odds")
        or (first_odds.get("drawOdds") or {}).get("moneyLine")
    )
    ml_draw_open = american_to_decimal(((ml.get("draw") or {}).get("open") or {}).get("odds"))
    ml_away_close = american_to_decimal(((ml.get("away") or {}).get("close") or {}).get("odds"))
    ml_away_open = american_to_decimal(((ml.get("away") or {}).get("open") or {}).get("odds"))

    if ml_home_close is None:
        ml_home_close = american_to_decimal((first_odds.get("homeTeamOdds") or {}).get("moneyLine"))
    if ml_away_close is None:
        ml_away_close = american_to_decimal((first_odds.get("awayTeamOdds") or {}).get("moneyLine"))

    mkt_1x2 = ""
    if ml_home_close and ml_draw_close and ml_away_close:
        mkt_1x2 = f"{ml_home_close:.2f} / {ml_draw_close:.2f} / {ml_away_close:.2f}"
        if ml_home_open and abs(ml_home_open - ml_home_close) >= 0.03:
            mkt_1x2 += f" (H:{ml_home_open:.2f}->{ml_home_close:.2f})"

    ps = first_odds.get("pointSpread") or {}
    sp_home_close = (ps.get("home") or {}).get("close") or {}
    sp_home_open = (ps.get("home") or {}).get("open") or {}
    sp_away_close = (ps.get("away") or {}).get("close") or {}
    sp_line_raw = sp_home_close.get("line")
    sp_line_open = sp_home_open.get("line")
    if sp_line_raw is None and first_odds.get("spread") is not None:
        sp_line_raw = str(first_odds.get("spread"))
    sp_line_num = _chuan_hoa_line(sp_line_raw)
    sp_home_dec = american_to_decimal(sp_home_close.get("odds"))
    sp_home_open_dec = american_to_decimal(sp_home_open.get("odds"))
    sp_away_dec = american_to_decimal(sp_away_close.get("odds"))

    mkt_keo_chap = ""
    if sp_line_raw is not None and str(sp_line_raw).strip():
        h_str = f"{sp_home_dec:.2f}" if sp_home_dec else "-"
        a_str = f"{sp_away_dec:.2f}" if sp_away_dec else "-"
        mkt_keo_chap = f"{sp_line_raw} (H:{h_str} / A:{a_str})"

    tot = first_odds.get("total") or {}
    ov_close = (tot.get("over") or {}).get("close") or {}
    ov_open = (tot.get("over") or {}).get("open") or {}
    un_close = (tot.get("under") or {}).get("close") or {}
    ou_line_num = first_odds.get("overUnder")
    if ou_line_num is None:
        ou_line_num = _chuan_hoa_line(ov_close.get("line"))
    else:
        try:
            ou_line_num = float(ou_line_num)
        except (ValueError, TypeError):
            ou_line_num = None
    ov_dec = american_to_decimal(ov_close.get("odds"))
    ov_open_dec = american_to_decimal(ov_open.get("odds"))
    un_dec = american_to_decimal(un_close.get("odds"))

    mkt_tai_xiu = ""
    if ou_line_num is not None:
        o_str = f"{ov_dec:.2f}" if ov_dec else "-"
        u_str = f"{un_dec:.2f}" if un_dec else "-"
        mkt_tai_xiu = f"{ou_line_num:g} (O:{o_str} / U:{u_str})"

    moves = []
    if ml_home_open and ml_home_close and abs(ml_home_open - ml_home_close) >= 0.03:
        moves.append(f"1X2 H:{ml_home_open:.2f}->{ml_home_close:.2f}")
    if ml_away_open and ml_away_close and abs(ml_away_open - ml_away_close) >= 0.03:
        moves.append(f"1X2 A:{ml_away_open:.2f}->{ml_away_close:.2f}")
    if sp_line_open and sp_line_raw and str(sp_line_open).strip() != str(sp_line_raw).strip():
        moves.append(f"Line:{sp_line_open}->{sp_line_raw}")
    elif sp_home_open_dec and sp_home_dec and abs(sp_home_open_dec - sp_home_dec) >= 0.03:
        moves.append(f"Chap H:{sp_home_open_dec:.2f}->{sp_home_dec:.2f}")
    if ov_open_dec and ov_dec and abs(ov_open_dec - ov_dec) >= 0.03:
        moves.append(f"Tai:{ov_open_dec:.2f}->{ov_dec:.2f}")
    has_any_odds = any([mkt_1x2, mkt_keo_chap, mkt_tai_xiu])
    bien_dong_keo = " | ".join(moves) if moves else ("Ổn định" if has_any_odds else "")

    return {
        "provider": provider,
        "details": details or mkt_keo_chap or mkt_1x2,
        "mkt_1x2": mkt_1x2,
        "ml_home": ml_home_close,
        "ml_draw": ml_draw_close,
        "ml_away": ml_away_close,
        "mkt_keo_chap": mkt_keo_chap,
        "sp_line": sp_line_num,
        "sp_home_dec": sp_home_dec,
        "sp_away_dec": sp_away_dec,
        "mkt_tai_xiu": mkt_tai_xiu,
        "ou_line": ou_line_num,
        "ov_dec": ov_dec,
        "un_dec": un_dec,
        "bien_dong_keo": bien_dong_keo,
    }


def lay_odds_cho_keo(goi_y, mkt):
    """Ánh xạ odds thị trường phù hợp với gợi ý của mô hình để tính Edge% & Kelly thực tế."""
    if not goi_y or goi_y == "Theo dõi biến động kèo":
        return None
    if "Cửa Dưới +0.5" in goi_y:
        if mkt["sp_line"] is not None and abs(mkt["sp_line"] - (-0.5)) < 1e-6 and mkt["sp_away_dec"]:
            return mkt["sp_away_dec"]
        return None
    if "Chủ Nhà -0.5" in goi_y or "Chủ -0.5" in goi_y:
        if mkt["sp_line"] is not None and abs(mkt["sp_line"] - (-0.5)) < 1e-6 and mkt["sp_home_dec"]:
            return mkt["sp_home_dec"]
        return mkt["ml_home"]
    if "Tài 2.5" in goi_y:
        if mkt["ou_line"] is not None and abs(mkt["ou_line"] - 2.5) < 1e-6 and mkt["ov_dec"]:
            return mkt["ov_dec"]
        return None
    if "Xỉu 2.5" in goi_y or "Xỉu 2.25/2.5" in goi_y:
        if mkt["ou_line"] is not None and abs(mkt["ou_line"] - 2.5) < 1e-6 and mkt["un_dec"]:
            return mkt["un_dec"]
        return None
    return None


def tinh_phong_do_va_stats_doi(df_hist, df_stats, team_h, team_a, limit_n=5):
    """Tính chuỗi phong độ W/D/L và trung bình góc/sút trúng đích 5 trận gần nhất từ cache miễn phí."""
    def _form_team(team):
        sub = df_hist[(df_hist["home_team"] == team) | (df_hist["away_team"] == team)].sort_values("dt_utc").tail(limit_n)
        if sub.empty:
            return "-"
        kq = []
        for _, r in sub.iterrows():
            if r["home_team"] == team:
                gf, ga = r["hg"], r["ag"]
            else:
                gf, ga = r["ag"], r["hg"]
            kq.append("W" if gf > ga else ("D" if gf == ga else "L"))
        return "".join(kq)

    def _avg_stats_team(team):
        if df_stats.empty:
            return None, None
        sub = df_stats[(df_stats["home_team"] == team) | (df_stats["away_team"] == team)].sort_values("match_date").tail(limit_n)
        if sub.empty:
            return None, None
        corners_vals = []
        sot_vals = []
        for _, r in sub.iterrows():
            is_home = r["home_team"] == team
            c_val = r["home_corners"] if is_home else r["away_corners"]
            s_val = r["home_sot"] if is_home else r["away_sot"]
            if pd.notna(c_val):
                corners_vals.append(float(c_val))
            if pd.notna(s_val):
                sot_vals.append(float(s_val))
        avg_c = round(sum(corners_vals) / len(corners_vals), 1) if corners_vals else None
        avg_s = round(sum(sot_vals) / len(sot_vals), 1) if sot_vals else None
        return avg_c, avg_s

    form_str = f"H:{_form_team(team_h)} | A:{_form_team(team_a)}"
    ch, sh = _avg_stats_team(team_h)
    ca, sa = _avg_stats_team(team_a)

    goc_str = f"H:{ch:.1f} | A:{ca:.1f}" if (ch is not None and ca is not None) else ""
    sot_str = f"H:{sh:.1f} | A:{sa:.1f}" if (sh is not None and sa is not None) else ""
    return form_str, goc_str, sot_str


def tinh_phong_do_san_nha_khach(df_hist, team_h, team_a, summary=None, limit_n=5):
    """Tính phong độ sân nhà riêng của đội nhà và phong độ sân khách riêng của đội khách."""
    def _from_hist(team, col_name):
        if df_hist is None or df_hist.empty:
            return ""
        sub = df_hist[df_hist[col_name] == team].sort_values("dt_utc").tail(limit_n)
        if sub.empty:
            return ""
        kq = []
        for _, r in sub.iterrows():
            gf, ga = (r["hg"], r["ag"]) if col_name == "home_team" else (r["ag"], r["hg"])
            kq.append("W" if gf > ga else ("D" if gf == ga else "L"))
        return "".join(kq)

    h_home = _from_hist(team_h, "home_team")
    a_away = _from_hist(team_a, "away_team")

    if (not h_home or not a_away) and isinstance(summary, dict):
        for g in summary.get("lastFiveGames", []) or []:
            t_name = str((g.get("team") or {}).get("displayName") or "").strip().lower()
            evs = g.get("events", []) or []
            if not h_home and t_name == team_h.lower():
                h_home = "".join(str(x.get("gameResult") or "") for x in evs if str(x.get("atVs") or "").strip() == "vs")
            if not a_away and t_name == team_a.lower():
                a_away = "".join(str(x.get("gameResult") or "") for x in evs if str(x.get("atVs") or "").strip() == "@")

    if not h_home and not a_away:
        return ""
    return f"H(Nhà):{h_home or '-'} | A(Khách):{a_away or '-'}"


def trich_chi_tiet_espn_summary(summary, h_name, a_name, h_id="", a_id=""):
    """Trích xuất BXH, H2H, Phong độ 5T (khi thiếu df_hist), và Đội hình ra sân từ ESPN Summary API."""
    if not isinstance(summary, dict) or not summary:
        return {"bxh": "", "h2h": "", "form_l5g": "", "lineup": "Chưa công bố"}

    # 1. BXH (standings)
    bxh_map = {}
    for grp in (summary.get("standings") or {}).get("groups", []) or []:
        for ent in ((grp.get("standings") or {}).get("entries") or []):
            t_name = str(ent.get("team") or "").strip().lower()
            t_id = str(ent.get("id") or "").strip()
            stats = {s.get("name"): s.get("displayValue") for s in (ent.get("stats") or []) if s.get("name")}
            rank = stats.get("rank", "")
            pts = stats.get("points", "")
            overall = stats.get("overall", "")
            gd = stats.get("pointDifferential", "")
            txt = f"#{rank} ({pts}đ, {overall}, HS:{gd})" if rank else ""
            if txt:
                if t_id:
                    bxh_map[f"id:{t_id}"] = txt
                if t_name:
                    bxh_map[f"name:{t_name}"] = txt

    bxh_h = bxh_map.get(f"id:{h_id}") or bxh_map.get(f"name:{h_name.lower()}") or ""
    bxh_a = bxh_map.get(f"id:{a_id}") or bxh_map.get(f"name:{a_name.lower()}") or ""
    bxh_str = f"H:{bxh_h or '-'} | A:{bxh_a or '-'}" if (bxh_h or bxh_a) else ""

    # 2. H2H (seasonseries)
    h2h_parts = []
    for ss in summary.get("seasonseries", []) or []:
        summ = str(ss.get("summary") or "").strip()
        if summ:
            h2h_parts.append(summ)
        break
    h2h_str = " | ".join(h2h_parts)

    # 3. Last 5 Games (dùng cho giải Cúp hoặc bổ sung)
    l5_h, l5_a = "", ""
    for g in summary.get("lastFiveGames", []) or []:
        t_obj = g.get("team") or {}
        t_id = str(t_obj.get("id") or "").strip()
        t_nm = str(t_obj.get("displayName") or "").strip().lower()
        res_str = "".join(str(x.get("gameResult") or "") for x in (g.get("events") or []))
        if (h_id and t_id == str(h_id)) or t_nm == h_name.lower():
            l5_h = res_str
        elif (a_id and t_id == str(a_id)) or t_nm == a_name.lower():
            l5_a = res_str
    form_l5g = f"H:{l5_h or '-'} | A:{l5_a or '-'}" if (l5_h or l5_a) else ""

    # 4. Đội hình ra sân (rosters - xuất hiện ~45-60 phút trước giờ bóng lăn)
    lineup_parts = []
    for ros in summary.get("rosters", []) or []:
        side = "H" if ros.get("homeAway") == "home" else "A"
        formation = str(ros.get("formation") or "").strip()
        starters = [p for p in (ros.get("roster") or []) if p.get("starter")]
        if starters:
            names = [str((p.get("athlete") or {}).get("shortName") or (p.get("athlete") or {}).get("displayName") or "") for p in starters]
            names = [n for n in names if n]
            tag = f"{side}({formation})" if formation else side
            lineup_parts.append(f"{tag}: {', '.join(names[:11])}")
    lineup_str = " | ".join(lineup_parts) if lineup_parts else "Chưa công bố"

    return {
        "bxh": bxh_str,
        "h2h": h2h_str,
        "form_l5g": form_l5g,
        "lineup": lineup_str,
    }


def kiem_tra_drawdown_14_ngay(con):
    df_pnl = con.execute("""
        SELECT pnl_units FROM predictions_log
        WHERE status IN ('WIN', 'LOSS', 'HALF_WIN', 'HALF_LOSS')
        ORDER BY kickoff_utc DESC LIMIT 40
    """).fetchdf()
    if df_pnl.empty:
        return 0.50
    return 0.25 if df_pnl["pnl_units"].sum() <= -5.0 else 0.50


def huan_luyen_mo_hinh_theo_dna(df_train, nhom_dna, xi=0.0025):
    try:
        weights = pb.models.dixon_coles_weights(df_train["date"], xi=xi)
        if nhom_dna.startswith("1.") or nhom_dna.startswith("3."):
            model = pb.models.ZeroInflatedPoissonGoalsModel(
                df_train["hg"], df_train["ag"], df_train["home"], df_train["away"], weights=weights
            )
        elif nhom_dna.startswith("4."):
            model = pb.models.NegativeBinomialGoalModel(
                df_train["hg"], df_train["ag"], df_train["home"], df_train["away"], weights=weights
            )
        else:
            model = pb.models.DixonColesGoalModel(
                df_train["hg"], df_train["ag"], df_train["home"], df_train["away"], weights=weights
            )
        model.fit()
        return model
    except Exception:
        model = pb.models.DixonColesGoalModel(
            df_train["hg"], df_train["ag"], df_train["home"], df_train["away"]
        )
        model.fit()
        return model


def du_doan_tran_an_toan(model, df_train, h, a, fallback_holder):
    """Dự đoán an toàn: fallback sang PoissonGoalsModel nếu Dixon-Coles gặp xác suất âm."""
    try:
        return model.predict(h, a)
    except Exception as ex:
        print(f"[Fallback Poisson {h} vs {a}] {ex}")
        if fallback_holder[0] is None:
            weights = pb.models.dixon_coles_weights(df_train["date"], xi=0.0025)
            fb = pb.models.PoissonGoalsModel(
                df_train["hg"], df_train["ag"], df_train["home"], df_train["away"], weights=weights
            )
            fb.fit()
            fallback_holder[0] = fb
        try:
            return fallback_holder[0].predict(h, a)
        except Exception as ex2:
            print(f"[Bỏ qua {h} vs {a}] {ex2}")
            return None


def gui_du_lieu_google_sheet(webapp_url, sheet_name, mode, rows, section="", section_title=""):
    payload = {"sheet_name": sheet_name, "mode": mode, "rows": rows}
    if section:
        payload["section"] = section
    if section_title:
        payload["section_title"] = section_title
    res = requests.post(
        webapp_url,
        json=payload,
        timeout=60,
    )
    res.raise_for_status()
    print("Đồng bộ Google Sheet:", res.text)
    return res.text


def main():
    con = duckdb.connect(DB_PATH)
    khoi_tao_duckdb(con)
    he_so_kelly_hien_tai = kiem_tra_drawdown_14_ngay(con)
    nguong_giai = dict(con.execute("SELECT league, min_prob_threshold FROM league_thresholds").fetchall())

    hom_nay_utc = datetime.utcnow().date()
    now_utc = pd.Timestamp.now("UTC")
    gio_vn_hien_tai = (datetime.utcnow() + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M")
    cutoff_180d = (datetime.utcnow() - timedelta(days=180)).isoformat()

    ket_qua_tong = []
    chi_tiet_sat_gio = []
    tong_giai_co_lich = 0

    for slug, ten_giai, nhom_dna, csv_path in DANH_SACH_GIAI:
        tran_chua_da_dict = {}
        for offset in range(SO_NGAY_QUET):
            ymd = (hom_nay_utc + timedelta(days=offset)).strftime("%Y%m%d")
            for ev in tai_espn_don_le(slug, ymd):
                if ev.get("status", {}).get("type", {}).get("state") == "pre":
                    tran_chua_da_dict[str(ev.get("id"))] = ev
            time.sleep(0.1)

        tran_chua_da = list(tran_chua_da_dict.values())
        if not tran_chua_da:
            continue

        tong_giai_co_lich += 1
        dong_bo_lich_su_giai(con, slug, ten_giai, csv_path, hom_nay_utc)

        df_hist = con.execute("""
            SELECT match_date, home_team, away_team, hg, ag
            FROM espn_history_cache
            WHERE league = ? AND match_date >= ?
            ORDER BY match_date ASC
        """, [ten_giai, cutoff_180d]).fetchdf()

        if len(df_hist) < 20:
            df_hist = con.execute("""
                SELECT match_date, home_team, away_team, hg, ag
                FROM espn_history_cache
                WHERE league = ?
                ORDER BY match_date DESC LIMIT 120
            """, [ten_giai]).fetchdf()

        print(f"[{ten_giai}] Lịch sắp đá: {len(tran_chua_da)} trận | Dữ liệu mẫu: {len(df_hist)} trận")
        if len(df_hist) < 20:
            continue

        # Prefetch song song ESPN Summary cho các trận sắp đá trong giải
        match_ids = [str(ev.get("id")) for ev in tran_chua_da if ev.get("id")]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda mid: tai_espn_summary(slug, mid), match_ids))

        df_stats = con.execute("""
            SELECT match_date, home_team, away_team, home_corners, away_corners, home_sot, away_sot
            FROM espn_match_stats_cache
            WHERE league = ?
            ORDER BY match_date ASC
        """, [ten_giai]).fetchdf()

        df_hist["dt_utc"] = pd.to_datetime(df_hist["match_date"], utc=True, errors="coerce")
        df_hist = df_hist.dropna(subset=["dt_utc"]).copy()
        df_hist["date"] = df_hist["dt_utc"].dt.tz_localize(None)

        lan_da_gan_nhat = {}
        for _, r in df_hist.iterrows():
            for t in [r["home_team"], r["away_team"]]:
                if t not in lan_da_gan_nhat or r["dt_utc"] > lan_da_gan_nhat[t]:
                    lan_da_gan_nhat[t] = r["dt_utc"]

        df_train = df_hist[["date", "home_team", "away_team", "hg", "ag"]].rename(
            columns={"home_team": "home", "away_team": "away"}
        )
        model = huan_luyen_mo_hinh_theo_dna(df_train, nhom_dna)
        fallback_holder = [None]
        ds_doi_hop_le = set(df_train["home"].unique()) | set(df_train["away"].unique())
        min_thresh = nguong_giai.get(ten_giai, 56.0)

        for ev in tran_chua_da:
            match_id = str(ev.get("id"))
            comp = ev.get("competitions", [{}])[0]
            comps = comp.get("competitors", [])
            if len(comps) < 2:
                continue
            h_obj = next((c for c in comps if c.get("homeAway") == "home"), None)
            a_obj = next((c for c in comps if c.get("homeAway") == "away"), None)
            if not h_obj or not a_obj:
                continue

            h = h_obj["team"]["displayName"]
            a = a_obj["team"]["displayName"]
            h_id = str(h_obj["team"].get("id") or "")
            a_id = str(a_obj["team"].get("id") or "")
            if h not in ds_doi_hop_le or a not in ds_doi_hop_le:
                continue

            dt_utc = pd.to_datetime(ev.get("date", ""), utc=True, errors="coerce")
            if pd.isna(dt_utc):
                continue

            co_mat_do = []
            he_so_met_moi_h = 1.0
            he_so_met_moi_a = 1.0
            if h in lan_da_gan_nhat and (dt_utc - lan_da_gan_nhat[h]).total_seconds() < 72 * 3600:
                co_mat_do.append(f"{h} (<72h)")
                he_so_met_moi_h = 0.90
            if a in lan_da_gan_nhat and (dt_utc - lan_da_gan_nhat[a]).total_seconds() < 72 * 3600:
                co_mat_do.append(f"{a} (<72h)")
                he_so_met_moi_a = 0.90

            probs = du_doan_tran_an_toan(model, df_train, h, a, fallback_holder)
            if probs is None:
                continue
            p_home = round(float(probs.home_win * 100 * he_so_met_moi_h), 1)
            p_draw = round(float(probs.draw * 100), 1)
            p_away = round(float(probs.away_win * 100 * he_so_met_moi_a), 1)
            p_chap_05 = round(float(probs.asian_handicap("home", -0.5) * 100 * he_so_met_moi_h), 1)
            p_duoi_05 = round(float(probs.asian_handicap("away", 0.5) * 100 * (2.0 - he_so_met_moi_h)), 1)
            p_tai_25 = round(float(probs.totals(2.5)[0] * 100 * ((he_so_met_moi_h + he_so_met_moi_a) / 2.0)), 1)
            p_xiu_25 = round(float(min(92.0, probs.totals(2.5)[2] * 100 / ((he_so_met_moi_h + he_so_met_moi_a) / 2.0))), 1)

            mkt = phan_tich_keo_espn(comp, slug, match_id)
            keo_thi_truong = mkt["details"]
            summary = tai_espn_summary(slug, match_id)
            sum_info = trich_chi_tiet_espn_summary(summary, h, a, h_id=h_id, a_id=a_id)

            con.execute("""
                INSERT INTO odds_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, [
                match_id, gio_vn_hien_tai, ten_giai, h, a, dt_utc.isoformat(),
                keo_thi_truong, p_home, p_draw, p_away, p_chap_05, p_duoi_05, p_tai_25, p_xiu_25
            ])

            goi_y = "Theo dõi biến động kèo"
            xac_suat_chon = 0.0
            if nhom_dna.startswith("1."):
                if p_duoi_05 >= min_thresh and p_xiu_25 >= 54.0:
                    goi_y, xac_suat_chon = "ƯU TIÊN CAO: Cửa Dưới +0.5 & Xỉu 2.5", max(p_duoi_05, p_xiu_25)
                elif p_duoi_05 >= min_thresh:
                    goi_y, xac_suat_chon = "Lọc Đạt: Cửa Dưới +0.5", p_duoi_05
                elif p_xiu_25 >= min_thresh:
                    goi_y, xac_suat_chon = "Lọc Đạt: Xỉu 2.5", p_xiu_25
            elif nhom_dna.startswith("2."):
                if p_chap_05 >= max(min_thresh, 57.5):
                    goi_y, xac_suat_chon = "ƯU TIÊN CAO: Chủ Nhà -0.5 / -0.75", p_chap_05
            elif nhom_dna.startswith("3."):
                if p_chap_05 >= 54.0 and p_xiu_25 >= 54.0:
                    goi_y, xac_suat_chon = "ƯU TIÊN CAO: Chủ -0.5 & Xỉu 2.25/2.5", max(p_chap_05, p_xiu_25)
                elif p_xiu_25 >= min_thresh:
                    goi_y, xac_suat_chon = "Lọc Đạt: Xỉu 2.25/2.5", p_xiu_25
            elif nhom_dna.startswith("4."):
                if p_tai_25 >= min_thresh:
                    goi_y, xac_suat_chon = "ƯU TIÊN CAO: Tài 2.5 / Nhồi Tài Live", p_tai_25

            dt_vn = dt_utc + timedelta(hours=7)
            ngay_da = dt_vn.strftime("%Y-%m-%d")
            gio_da_vn = dt_vn.strftime("%H:%M")
            khung_gio_cum = f"{ngay_da} {dt_vn.strftime('%H')}:00"

            entry_odds_mkt = lay_odds_cho_keo(goi_y, mkt)
            edge_pct = ""
            if entry_odds_mkt and entry_odds_mkt > 1.01 and xac_suat_chon > 0:
                implied_pct = (1.0 / entry_odds_mkt) * 100.0
                edge_pct = round(xac_suat_chon - implied_pct, 1)

            kelly_raw = 0.0
            if xac_suat_chon > 53.0:
                p_dec = xac_suat_chon / 100.0
                b = (entry_odds_mkt - 1.0) if (entry_odds_mkt and entry_odds_mkt > 1.05) else 0.92
                f_star = max(0.0, (b * p_dec - (1.0 - p_dec)) / b)
                kelly_raw = round(float(f_star * he_so_kelly_hien_tai * 100), 2)

            form_str, goc_str, sot_str = tinh_phong_do_va_stats_doi(df_hist, df_stats, h, a)
            form_ha_str = tinh_phong_do_san_nha_khach(df_hist, h, a, summary=summary)

            row_dict = {
                "Match_ID": match_id,
                "Thoi_Gian_Quet_VN": gio_vn_hien_tai,
                "Ngay_Da_VN": ngay_da,
                "Gio_Da_VN": gio_da_vn,
                "Cum_Gio": khung_gio_cum,
                "Nhom_League_DNA": nhom_dna,
                "Giai_Dau": ten_giai,
                "Tran_Dau": f"{h} vs {a}",
                "Home_Team": h,
                "Away_Team": a,
                "Kickoff_UTC": dt_utc.isoformat(),
                "Canh_Bao_Mat_Do": ", ".join(co_mat_do) if co_mat_do else "Ổn định",
                "Keo_Tham_Chieu": keo_thi_truong,
                "Nha_Cai_Tham_Chieu": mkt["provider"],
                "Mkt_1X2_Odds": mkt["mkt_1x2"],
                "Mkt_Keo_Chap": mkt["mkt_keo_chap"],
                "Mkt_Tai_Xiu": mkt["mkt_tai_xiu"],
                "Bien_Dong_Keo": mkt["bien_dong_keo"],
                "Fair_Home_%": p_home,
                "Fair_Draw_%": p_draw,
                "Fair_Away_%": p_away,
                "Fair_Chap_-0.5_%": p_chap_05,
                "Fair_Duoi_+0.5_%": p_duoi_05,
                "Fair_Tai_2.5_%": p_tai_25,
                "Fair_Xiu_2.5_%": p_xiu_25,
                "Edge_Value_%": edge_pct,
                "Entry_Odds_Thuc_Te": entry_odds_mkt if entry_odds_mkt else 1.92,
                "BXH_Nha_Khach": sum_info["bxh"],
                "Phong_Do_5T": form_str,
                "Phong_Do_San_Nha_Khach": form_ha_str,
                "H2H_Doi_Dau": sum_info["h2h"],
                "TB_Goc_5T": goc_str,
                "TB_SOT_5T": sot_str,
                "Doi_Hinh_Ra_San": sum_info["lineup"],
                "Xac_Suat_Chon_%": xac_suat_chon,
                "Kelly_Raw_%": kelly_raw,
                "Goi_Y_Loc_So_Bo": goi_y,
            }
            ket_qua_tong.append(row_dict)

            hours_to_ko = (dt_utc - now_utc).total_seconds() / 3600.0
            if hours_to_ko <= 24.0 or "ƯU TIÊN CAO" in goi_y or "Lọc Đạt" in goi_y:
                chi_tiet_sat_gio.append({
                    "Thoi_Gian_Quet_VN": gio_vn_hien_tai,
                    "Ngay_Da_VN": ngay_da,
                    "Gio_Da_VN": gio_da_vn,
                    "Giai_Dau": ten_giai,
                    "Tran_Dau": f"{h} vs {a}",
                    "Trang_Thai_Goi_Y": goi_y,
                    "BXH_Nha_Khach": sum_info["bxh"],
                    "Phong_Do_5T": form_str,
                    "Phong_Do_San_Nha_Khach": form_ha_str,
                    "H2H_Doi_Dau": sum_info["h2h"],
                    "Mkt_1X2_Odds": mkt["mkt_1x2"],
                    "Mkt_Keo_Chap": mkt["mkt_keo_chap"],
                    "Mkt_Tai_Xiu": mkt["mkt_tai_xiu"],
                    "Bien_Dong_Keo": mkt["bien_dong_keo"],
                    "Doi_Hinh_Ra_San": sum_info["lineup"],
                    "Link_ESPN": f"https://www.espn.com/soccer/match/_/gameId/{match_id}",
                })

    # Quét thêm các giải Cúp Quốc Gia trên ESPN (sử dụng Summary API: BXH, H2H, 5 trận gần nhất, Đội hình, Biến động kèo)
    for c_slug, c_name, c_group in DANH_SACH_CUP:
        cup_dict = {}
        for offset in range(SO_NGAY_QUET):
            ymd = (hom_nay_utc + timedelta(days=offset)).strftime("%Y%m%d")
            for ev in tai_espn_don_le(c_slug, ymd):
                if ev.get("status", {}).get("type", {}).get("state") == "pre":
                    cup_dict[str(ev.get("id"))] = ev
            time.sleep(0.1)
        cup_evs = list(cup_dict.values())
        if not cup_evs:
            continue
        print(f"[{c_name}] Lịch Cúp sắp đá: {len(cup_evs)} trận")
        cup_ids = [str(ev.get("id")) for ev in cup_evs if ev.get("id")]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda mid: tai_espn_summary(c_slug, mid), cup_ids))

        for ev in cup_evs:
            match_id = str(ev.get("id"))
            comp = ev.get("competitions", [{}])[0]
            comps = comp.get("competitors", [])
            if len(comps) < 2:
                continue
            h_obj = next((c for c in comps if c.get("homeAway") == "home"), None)
            a_obj = next((c for c in comps if c.get("homeAway") == "away"), None)
            if not h_obj or not a_obj:
                continue
            h = h_obj["team"]["displayName"]
            a = a_obj["team"]["displayName"]
            h_id = str(h_obj["team"].get("id") or "")
            a_id = str(a_obj["team"].get("id") or "")
            dt_utc = pd.to_datetime(ev.get("date", ""), utc=True, errors="coerce")
            if pd.isna(dt_utc):
                continue

            dt_vn = dt_utc + timedelta(hours=7)
            ngay_da = dt_vn.strftime("%Y-%m-%d")
            gio_da_vn = dt_vn.strftime("%H:%M")

            mkt = phan_tich_keo_espn(comp, c_slug, match_id)
            summary = tai_espn_summary(c_slug, match_id)
            sum_info = trich_chi_tiet_espn_summary(summary, h, a, h_id=h_id, a_id=a_id)
            form_ha_str = tinh_phong_do_san_nha_khach(None, h, a, summary=summary)

            chi_tiet_sat_gio.append({
                "Thoi_Gian_Quet_VN": gio_vn_hien_tai,
                "Ngay_Da_VN": ngay_da,
                "Gio_Da_VN": gio_da_vn,
                "Giai_Dau": c_name,
                "Tran_Dau": f"{h} vs {a}",
                "Trang_Thai_Goi_Y": c_group,
                "BXH_Nha_Khach": sum_info["bxh"],
                "Phong_Do_5T": sum_info["form_l5g"],
                "Phong_Do_San_Nha_Khach": form_ha_str,
                "H2H_Doi_Dau": sum_info["h2h"],
                "Mkt_1X2_Odds": mkt["mkt_1x2"],
                "Mkt_Keo_Chap": mkt["mkt_keo_chap"],
                "Mkt_Tai_Xiu": mkt["mkt_tai_xiu"],
                "Bien_Dong_Keo": mkt["bien_dong_keo"],
                "Doi_Hinh_Ra_San": sum_info["lineup"],
                "Link_ESPN": f"https://www.espn.com/soccer/match/_/gameId/{match_id}",
            })

    df_res = pd.DataFrame(ket_qua_tong)
    if not df_res.empty:
        TRAN_RUI_RO_CUM_GIO = 12.0
        for cum, group in df_res.groupby("Cum_Gio"):
            tong_kelly_cum = group["Kelly_Raw_%"].sum()
            if tong_kelly_cum > TRAN_RUI_RO_CUM_GIO:
                he_so_nen = TRAN_RUI_RO_CUM_GIO / tong_kelly_cum
                df_res.loc[group.index, "Kelly_Raw_%"] = (group["Kelly_Raw_%"] * he_so_nen).round(2)

        for _, r in df_res[df_res["Goi_Y_Loc_So_Bo"].str.contains("ƯU TIÊN CAO")].iterrows():
            odds_luu = float(r["Entry_Odds_Thuc_Te"]) if pd.notna(r["Entry_Odds_Thuc_Te"]) else 1.92
            con.execute("""
                INSERT INTO predictions_log (
                    match_id, created_at_vn, kickoff_utc, kickoff_vn, league, nhom_dna,
                    home_team, away_team, pick_label, model_prob, entry_odds, closing_odds,
                    clv_pct, kelly_stake_pct, congestion_flag, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING')
                ON CONFLICT(match_id) DO UPDATE SET
                    closing_odds = excluded.closing_odds,
                    kelly_stake_pct = excluded.kelly_stake_pct
            """, [
                r["Match_ID"], gio_vn_hien_tai, r["Kickoff_UTC"], f"{r['Ngay_Da_VN']} {r['Gio_Da_VN']}",
                r["Giai_Dau"], r["Nhom_League_DNA"], r["Home_Team"], r["Away_Team"],
                r["Goi_Y_Loc_So_Bo"], r["Xac_Suat_Chon_%"], odds_luu, odds_luu, 0.0,
                r["Kelly_Raw_%"], r["Canh_Bao_Mat_Do"]
            ])

        df_res["Uu_Tien_Sort"] = df_res["Goi_Y_Loc_So_Bo"].apply(
            lambda s: 0 if "ƯU TIÊN CAO" in s else (1 if "Lọc Đạt" in s else 2)
        )
        df_res = df_res.sort_values(["Uu_Tien_Sort", "Ngay_Da_VN", "Gio_Da_VN"])
        cot_xuat = [
            "Thoi_Gian_Quet_VN", "Ngay_Da_VN", "Gio_Da_VN", "Nhom_League_DNA", "Giai_Dau",
            "Tran_Dau", "Canh_Bao_Mat_Do", "Keo_Tham_Chieu",
            "Nha_Cai_Tham_Chieu", "Mkt_1X2_Odds", "Mkt_Keo_Chap", "Mkt_Tai_Xiu", "Bien_Dong_Keo",
            "Fair_Home_%", "Fair_Draw_%", "Fair_Away_%", "Fair_Chap_-0.5_%",
            "Fair_Duoi_+0.5_%", "Fair_Tai_2.5_%", "Fair_Xiu_2.5_%",
            "Edge_Value_%", "BXH_Nha_Khach", "Phong_Do_5T", "Phong_Do_San_Nha_Khach",
            "H2H_Doi_Dau", "TB_Goc_5T", "TB_SOT_5T", "Doi_Hinh_Ra_San",
            "Kelly_Raw_%", "Goi_Y_Loc_So_Bo"
        ]
        rows_export = df_res[cot_xuat].fillna("").to_dict(orient="records")
    else:
        rows_export = [{
            "Thoi_Gian_Quet_VN": gio_vn_hien_tai,
            "Ngay_Da_VN": "",
            "Gio_Da_VN": "",
            "Nhom_League_DNA": "",
            "Giai_Dau": "TRẠNG THÁI QUÉT MIỄN PHÍ",
            "Tran_Dau": f"Tìm thấy {tong_giai_co_lich} giải có lịch trong {SO_NGAY_QUET} ngày tới - Chờ đủ mẫu 20 trận/giải",
            "Canh_Bao_Mat_Do": "",
            "Keo_Tham_Chieu": "",
            "Nha_Cai_Tham_Chieu": "",
            "Mkt_1X2_Odds": "",
            "Mkt_Keo_Chap": "",
            "Mkt_Tai_Xiu": "",
            "Bien_Dong_Keo": "",
            "Fair_Home_%": 0,
            "Fair_Draw_%": 0,
            "Fair_Away_%": 0,
            "Fair_Chap_-0.5_%": 0,
            "Fair_Duoi_+0.5_%": 0,
            "Fair_Tai_2.5_%": 0,
            "Fair_Xiu_2.5_%": 0,
            "Edge_Value_%": "",
            "BXH_Nha_Khach": "",
            "Phong_Do_5T": "",
            "Phong_Do_San_Nha_Khach": "",
            "H2H_Doi_Dau": "",
            "TB_Goc_5T": "",
            "TB_SOT_5T": "",
            "Doi_Hinh_Ra_San": "",
            "Kelly_Raw_%": 0,
            "Goi_Y_Loc_So_Bo": "Nguồn miễn phí: ESPN (Scoreboard + Summary + Stats) + Football-Data.co.uk",
        }]

    if chi_tiet_sat_gio:
        chi_tiet_sat_gio.sort(key=lambda r: (r["Ngay_Da_VN"], r["Gio_Da_VN"], r["Giai_Dau"]))
    else:
        chi_tiet_sat_gio = [{
            "Thoi_Gian_Quet_VN": gio_vn_hien_tai,
            "Ngay_Da_VN": "",
            "Gio_Da_VN": "",
            "Giai_Dau": "TRẠNG THÁI QUÉT CÚP & SÁT GIỜ",
            "Tran_Dau": "Hiện chưa có trận Cúp hoặc trận trong 24h tới",
            "Trang_Thai_Goi_Y": "",
            "BXH_Nha_Khach": "",
            "Phong_Do_5T": "",
            "Phong_Do_San_Nha_Khach": "",
            "H2H_Doi_Dau": "",
            "Mkt_1X2_Odds": "",
            "Mkt_Keo_Chap": "",
            "Mkt_Tai_Xiu": "",
            "Bien_Dong_Keo": "",
            "Doi_Hinh_Ra_San": "",
            "Link_ESPN": "",
        }]

    con.close()
    print(f">>> Hoàn tất quét {len(rows_export)} dòng | Giải có lịch: {tong_giai_co_lich} | Chi tiết Cúp/24h: {len(chi_tiet_sat_gio)} | Kelly: {he_so_kelly_hien_tai}x")

    if WEBAPP_URL:
        gui_du_lieu_google_sheet(
            WEBAPP_URL,
            "Fair_Odds_Python",
            "replace_section",
            rows_export,
            section="FAIR_ODDS",
            section_title="FAIR ODDS & EDGE TRƯỚC TRẬN (ESPN + FOOTBALL-DATA)",
        )
        gui_du_lieu_google_sheet(
            WEBAPP_URL,
            "Fair_Odds_Python",
            "replace_section",
            chi_tiet_sat_gio,
            section="ESPN_CUP",
            section_title="CÚP & TRẬN SÁT GIỜ 24H (ESPN)",
        )


if __name__ == "__main__":
    main()
