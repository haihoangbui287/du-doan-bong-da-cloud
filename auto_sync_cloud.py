import os
import time
from datetime import datetime, timedelta
import duckdb
import numpy as np
import pandas as pd
import requests
import penaltyblog as pb

WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
API_FOOTBALL_KEY = os.environ.get("eea1346dfdc9488e7025c61d6ca614dc", "").strip()
API_BASE = "https://v3.football.api-sports.io"
DB_PATH = "quant_sports.duckdb"
SO_NGAY_QUET = 3

# Map API-Football v3 League ID -> (Tên Giải Chuẩn, Nhóm League-DNA)
LEAGUE_ID_MAP = {
    # Nhóm 1: Sở trường Cửa Dưới & Xỉu -> Zero-Inflated Poisson
    98:  ("JPN-J1 League", "1. Cửa Dưới & Xỉu"),
    292: ("KOR-K League 1", "1. Cửa Dưới & Xỉu"),
    141: ("ESP-La Liga 2", "1. Cửa Dưới & Xỉu"),
    62:  ("FRA-Ligue 2", "1. Cửa Dưới & Xỉu"),
    128: ("ARG-Primera Division", "1. Cửa Dưới & Xỉu"),
    42:  ("ENG-League 2", "1. Cửa Dưới & Xỉu"),

    # Nhóm 2: Sở trường Chủ Nhà & Cửa Trên Uy Tín -> Dixon-Coles Time-Decay
    39:  ("ENG-Premier League", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    40:  ("ENG-Championship", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    41:  ("ENG-League 1", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    135: ("ITA-Serie A", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    140: ("ESP-La Liga", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    61:  ("FRA-Ligue 1", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    88:  ("NED-Eredivisie", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    94:  ("POR-Primeira Liga", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    203: ("TUR-Super Lig", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    144: ("BEL-Pro League", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    179: ("SCO-Premiership", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    71:  ("BRA-Serie A", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    262: ("MEX-Liga MX", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),

    # Nhóm 3: Sở trường Chủ -0.5 & Xỉu 2.25 -> Zero-Inflated Poisson
    136: ("ITA-Serie B", "3. Chủ -0.5 & Xỉu 2.25"),
    72:  ("BRA-Serie B", "3. Chủ -0.5 & Xỉu 2.25"),
    197: ("GRE-Super League", "3. Chủ -0.5 & Xỉu 2.25"),
    283: ("ROU-Liga I", "3. Chủ -0.5 & Xỉu 2.25"),
    106: ("POL-Ekstraklasa", "3. Chủ -0.5 & Xỉu 2.25"),

    # Nhóm 4: Sở trường Tài Bàn Thắng & Tài Live -> Negative Binomial
    78:  ("GER-Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    79:  ("GER-2. Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    89:  ("NED-Eerste Divisie", "4. Tài Bàn Thắng & Tài Live"),
    188: ("AUS-A-League", "4. Tài Bàn Thắng & Tài Live"),
    253: ("USA-MLS", "4. Tài Bàn Thắng & Tài Live"),
    207: ("SUI-Super League", "4. Tài Bàn Thắng & Tài Live"),
    218: ("AUT-Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    119: ("DEN-Superliga", "4. Tài Bàn Thắng & Tài Live"),
    103: ("NOR-Eliteserien", "4. Tài Bàn Thắng & Tài Live"),
    113: ("SWE-Allsvenskan", "4. Tài Bàn Thắng & Tài Live"),
    169: ("CHN-Super League", "4. Tài Bàn Thắng & Tài Live"),
    43:  ("ENG-National League", "4. Tài Bàn Thắng & Tài Live"),
}

api_quota_remaining = None
api_last_error = ""


def goi_api_football(endpoint, params=None):
    global api_quota_remaining, api_last_error
    if not API_FOOTBALL_KEY:
        api_last_error = "Thiếu biến môi trường API_FOOTBALL_KEY"
        return []

    headers = {"x-apisports-key": API_FOOTBALL_KEY}
    url = f"{API_BASE}/{endpoint.lstrip('/')}"
    try:
        time.sleep(0.6)
        r = requests.get(url, headers=headers, params=params, timeout=20)
        rem = r.headers.get("x-ratelimit-requests-remaining")
        if rem is not None and rem.isdigit():
            api_quota_remaining = int(rem)

        if r.status_code == 429:
            print("[API-Football] Chạm rate limit phút, chờ 62s...")
            time.sleep(62)
            r = requests.get(url, headers=headers, params=params, timeout=20)

        if r.status_code != 200:
            api_last_error = f"HTTP {r.status_code}: {r.text[:150]}"
            print(f"[Lỗi API {endpoint}] {api_last_error}")
            return []

        payload = r.json()
        errors = payload.get("errors")
        if errors:
            api_last_error = str(errors)
            print(f"[API-Football Errors {endpoint}] {api_last_error}")
            return []

        return payload.get("response", [])
    except Exception as ex:
        api_last_error = str(ex)
        print(f"[Lỗi kết nối {endpoint}] {ex}")
        return []


def khoi_tao_duckdb(con):
    con.execute("""
        CREATE TABLE IF NOT EXISTS historical_matches (
            match_id VARCHAR PRIMARY KEY,
            league_id INTEGER,
            league VARCHAR,
            season INTEGER,
            match_date VARCHAR,
            home_team VARCHAR,
            away_team VARCHAR,
            hg INTEGER,
            ag INTEGER
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS league_sync_meta (
            league_id INTEGER PRIMARY KEY,
            season INTEGER,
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


def dong_bo_lich_su_giai(con, league_id, ten_giai, season, today_str):
    row_meta = con.execute(
        "SELECT season, last_synced_date FROM league_sync_meta WHERE league_id = ?",
        [league_id],
    ).fetchone()

    count_existing = con.execute(
        "SELECT COUNT(*) FROM historical_matches WHERE league_id = ?",
        [league_id],
    ).fetchone()[0]

    # Chỉ gọi API lấy toàn bộ mùa nếu hôm nay chưa đồng bộ hoặc dữ liệu quá ít
    if row_meta and row_meta[1] == today_str and row_meta[0] == season and count_existing >= 20:
        return

    seasons_to_fetch = [season]
    if count_existing < 20:
        seasons_to_fetch.append(season - 1)

    for ss in seasons_to_fetch:
        if api_quota_remaining is not None and api_quota_remaining <= 5:
            break
        fixtures = goi_api_football("fixtures", {"league": league_id, "season": ss, "status": "FT"})
        for fx in fixtures:
            fid = str(fx.get("fixture", {}).get("id", ""))
            dt_str = fx.get("fixture", {}).get("date", "")
            home = fx.get("teams", {}).get("home", {}).get("name", "")
            away = fx.get("teams", {}).get("away", {}).get("name", "")
            hg = fx.get("score", {}).get("fulltime", {}).get("home")
            ag = fx.get("score", {}).get("fulltime", {}).get("away")
            if hg is None or ag is None:
                hg = fx.get("goals", {}).get("home")
                ag = fx.get("goals", {}).get("away")
            if not fid or hg is None or ag is None or not home or not away:
                continue
            con.execute("""
                INSERT INTO historical_matches VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    hg = excluded.hg,
                    ag = excluded.ag,
                    match_date = excluded.match_date
            """, [fid, league_id, ten_giai, ss, dt_str, home, away, int(hg), int(ag)])

    con.execute("""
        INSERT INTO league_sync_meta VALUES (?, ?, ?)
        ON CONFLICT(league_id) DO UPDATE SET
            season = excluded.season,
            last_synced_date = excluded.last_synced_date
    """, [league_id, season, today_str])


def lay_keo_nha_cai(fixture_id):
    if api_quota_remaining is not None and api_quota_remaining <= 10:
        return "", 1.92
    resp = goi_api_football("odds", {"fixture": fixture_id})
    if not resp:
        return "", 1.92

    bookmakers = resp[0].get("bookmakers", [])
    if not bookmakers:
        return "", 1.92

    # Ưu tiên Pinnacle (id=4) hoặc Bet365 (id=8)
    bm = next((b for b in bookmakers if b.get("id") == 4), None)
    if not bm:
        bm = next((b for b in bookmakers if b.get("id") == 8), bookmakers[0])

    parts = []
    best_odd = 1.92
    for bet in bm.get("bets", []):
        bname = bet.get("name", "")
        vals = bet.get("values", [])
        if bname == "Match Winner":
            odd_map = {v.get("value"): v.get("odd") for v in vals}
            parts.append(f"1X2({bm.get('name')}): {odd_map.get('Home','-')}/{odd_map.get('Draw','-')}/{odd_map.get('Away','-')}")
        elif bname == "Goals Over/Under":
            o25 = next((v.get("odd") for v in vals if v.get("value") == "Over 2.5"), None)
            u25 = next((v.get("odd") for v in vals if v.get("value") == "Under 2.5"), None)
            if o25 and u25:
                parts.append(f"O/U 2.5: {o25}/{u25}")
                try:
                    best_odd = float(o25)
                except ValueError:
                    pass
    return " | ".join(parts), best_odd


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


con = duckdb.connect(DB_PATH)
khoi_tao_duckdb(con)
he_so_kelly_hien_tai = kiem_tra_drawdown_14_ngay(con)
nguong_giai = dict(con.execute("SELECT league, min_prob_threshold FROM league_thresholds").fetchall())

hom_nay_utc = datetime.utcnow().date()
today_str = hom_nay_utc.strftime("%Y-%m-%d")
gio_vn_hien_tai = (datetime.utcnow() + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M")

# Quét lịch sắp đá theo từng ngày (chỉ tốn 1 API call / ngày cho tất cả 36 giải)
lich_theo_giai = {}
for offset in range(SO_NGAY_QUET):
    ngay_str = (hom_nay_utc + timedelta(days=offset)).strftime("%Y-%m-%d")
    fixtures_day = goi_api_football("fixtures", {"date": ngay_str})
    for fx in fixtures_day:
        lid = fx.get("league", {}).get("id")
        st_short = fx.get("fixture", {}).get("status", {}).get("short", "")
        if lid in LEAGUE_ID_MAP and st_short in ("NS", "TBD"):
            lich_theo_giai.setdefault(lid, []).append(fx)

ket_qua_tong = []
tong_giai_co_lich = len(lich_theo_giai)
cutoff_180d = (datetime.utcnow() - timedelta(days=180)).isoformat()

for lid, tran_chua_da in lich_theo_giai.items():
    ten_giai, nhom_dna = LEAGUE_ID_MAP[lid]
    season = tran_chua_da[0].get("league", {}).get("season", hom_nay_utc.year)

    dong_bo_lich_su_giai(con, lid, ten_giai, season, today_str)

    df_hist = con.execute("""
        SELECT match_date, home_team, away_team, hg, ag
        FROM historical_matches
        WHERE league_id = ? AND match_date >= ?
        ORDER BY match_date ASC
    """, [lid, cutoff_180d]).fetchdf()

    if len(df_hist) < 20:
        df_hist = con.execute("""
            SELECT match_date, home_team, away_team, hg, ag
            FROM historical_matches
            WHERE league_id = ?
            ORDER BY match_date DESC LIMIT 120
        """, [lid]).fetchdf()

    print(f"[{ten_giai}] Lịch sắp đá: {len(tran_chua_da)} trận | Dữ liệu mẫu: {len(df_hist)} trận")
    if len(df_hist) < 20:
        continue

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
    ds_doi_hop_le = set(df_train["home"].unique()) | set(df_train["away"].unique())
    min_thresh = nguong_giai.get(ten_giai, 56.0)

    for fx in tran_chua_da:
        match_id = str(fx.get("fixture", {}).get("id"))
        h = fx.get("teams", {}).get("home", {}).get("name", "")
        a = fx.get("teams", {}).get("away", {}).get("name", "")
        if h not in ds_doi_hop_le or a not in ds_doi_hop_le:
            continue

        dt_utc = pd.to_datetime(fx.get("fixture", {}).get("date", ""), utc=True, errors="coerce")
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

        probs = model.predict(h, a)
        p_home = round(float(probs.home_win * 100 * he_so_met_moi_h), 1)
        p_draw = round(float(probs.draw * 100), 1)
        p_away = round(float(probs.away_win * 100 * he_so_met_moi_a), 1)
        p_chap_05 = round(float(probs.asian_handicap("home", -0.5) * 100 * he_so_met_moi_h), 1)
        p_duoi_05 = round(float(probs.asian_handicap("away", 0.5) * 100 * (2.0 - he_so_met_moi_h)), 1)
        p_tai_25 = round(float(probs.totals(2.5)[0] * 100 * ((he_so_met_moi_h + he_so_met_moi_a) / 2.0)), 1)
        p_xiu_25 = round(float(min(92.0, probs.totals(2.5)[2] * 100 / ((he_so_met_moi_h + he_so_met_moi_a) / 2.0))), 1)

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

        keo_thi_truong = ""
        entry_odd = 1.92
        if "ƯU TIÊN CAO" in goi_y or "Lọc Đạt" in goi_y:
            keo_thi_truong, entry_odd = lay_keo_nha_cai(match_id)

        con.execute("""
            INSERT INTO odds_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            match_id, gio_vn_hien_tai, ten_giai, h, a, dt_utc.isoformat(),
            keo_thi_truong, p_home, p_draw, p_away, p_chap_05, p_duoi_05, p_tai_25, p_xiu_25
        ])

        dt_vn = dt_utc + timedelta(hours=7)
        ngay_da = dt_vn.strftime("%Y-%m-%d")
        gio_da_vn = dt_vn.strftime("%H:%M")
        khung_gio_cum = f"{ngay_da} {dt_vn.strftime('%H')}:00"

        kelly_raw = 0.0
        if xac_suat_chon > 53.0:
            p_dec = xac_suat_chon / 100.0
            b = max(0.5, entry_odd - 1.0)
            f_star = max(0.0, (b * p_dec - (1.0 - p_dec)) / b)
            kelly_raw = round(float(f_star * he_so_kelly_hien_tai * 100), 2)

        ket_qua_tong.append({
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
            "Entry_Odd": entry_odd,
            "Fair_Home_%": p_home,
            "Fair_Draw_%": p_draw,
            "Fair_Away_%": p_away,
            "Fair_Chap_-0.5_%": p_chap_05,
            "Fair_Duoi_+0.5_%": p_duoi_05,
            "Fair_Tai_2.5_%": p_tai_25,
            "Fair_Xiu_2.5_%": p_xiu_25,
            "Xac_Suat_Chon_%": xac_suat_chon,
            "Kelly_Raw_%": kelly_raw,
            "Goi_Y_Loc_So_Bo": goi_y,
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
            r["Goi_Y_Loc_So_Bo"], r["Xac_Suat_Chon_%"], r["Entry_Odd"], r["Entry_Odd"], 0.0,
            r["Kelly_Raw_%"], r["Canh_Bao_Mat_Do"]
        ])

    df_res["Uu_Tien_Sort"] = df_res["Goi_Y_Loc_So_Bo"].apply(
        lambda s: 0 if "ƯU TIÊN CAO" in s else (1 if "Lọc Đạt" in s else 2)
    )
    df_res = df_res.sort_values(["Uu_Tien_Sort", "Ngay_Da_VN", "Gio_Da_VN"])
    cot_xuat = [
        "Thoi_Gian_Quet_VN", "Ngay_Da_VN", "Gio_Da_VN", "Nhom_League_DNA", "Giai_Dau",
        "Tran_Dau", "Canh_Bao_Mat_Do", "Keo_Tham_Chieu", "Fair_Home_%", "Fair_Draw_%",
        "Fair_Away_%", "Fair_Chap_-0.5_%", "Fair_Duoi_+0.5_%", "Fair_Tai_2.5_%",
        "Fair_Xiu_2.5_%", "Kelly_Raw_%", "Goi_Y_Loc_So_Bo"
    ]
    rows_export = df_res[cot_xuat].fillna("").to_dict(orient="records")
else:
    thong_bao = api_last_error if api_last_error else f"Tìm thấy {tong_giai_co_lich} giải có lịch - Đang chờ đủ mẫu dữ liệu"
    rows_export = [{
        "Thoi_Gian_Quet_VN": gio_vn_hien_tai,
        "Ngay_Da_VN": "",
        "Gio_Da_VN": "",
        "Nhom_League_DNA": "",
        "Giai_Dau": "TRẠNG THÁI API-FOOTBALL",
        "Tran_Dau": thong_bao,
        "Canh_Bao_Mat_Do": f"Quota còn: {api_quota_remaining}" if api_quota_remaining is not None else "",
        "Keo_Tham_Chieu": "",
        "Fair_Home_%": 0,
        "Fair_Draw_%": 0,
        "Fair_Away_%": 0,
        "Fair_Chap_-0.5_%": 0,
        "Fair_Duoi_+0.5_%": 0,
        "Fair_Tai_2.5_%": 0,
        "Fair_Xiu_2.5_%": 0,
        "Kelly_Raw_%": 0,
        "Goi_Y_Loc_So_Bo": "Kiểm tra Secret API_FOOTBALL_KEY nếu báo lỗi token/quota",
    }]

con.close()
print(f">>> Hoàn tất quét {len(rows_export)} dòng | Giải có lịch: {tong_giai_co_lich} | Quota API còn: {api_quota_remaining} | Kelly: {he_so_kelly_hien_tai}x")

if WEBAPP_URL:
    res = requests.post(
        WEBAPP_URL,
        json={"sheet_name": "Fair_Odds_Python", "mode": "replace", "rows": rows_export},
        timeout=60,
    )
    print("Đồng bộ Google Sheet:", res.text)
