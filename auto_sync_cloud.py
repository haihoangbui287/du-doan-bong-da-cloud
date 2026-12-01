import io
import os
import time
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


def tai_lich_su_football_data(csv_path, ten_giai):
    """Nguồn dự phòng miễn phí từ football-data.co.uk cho mùa 2026/2026-27."""
    if not csv_path:
        return []
    url = f"https://www.football-data.co.uk/{csv_path}"
    rows = []
    try:
        r = requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=20)
        if r.status_code != 200 or not r.text.strip():
            return []
        df = pd.read_csv(io.StringIO(r.text), on_bad_lines="skip")
        h_col = "HomeTeam" if "HomeTeam" in df.columns else ("Home" if "Home" in df.columns else None)
        a_col = "AwayTeam" if "AwayTeam" in df.columns else ("Away" if "Away" in df.columns else None)
        hg_col = "FTHG" if "FTHG" in df.columns else ("HG" if "HG" in df.columns else None)
        ag_col = "FTAG" if "FTAG" in df.columns else ("AG" if "AG" in df.columns else None)
        if not all([h_col, a_col, hg_col, ag_col, "Date" in df.columns]):
            return []
        df = df.dropna(subset=[h_col, a_col, hg_col, ag_col, "Date"])
        for _, row in df.iterrows():
            dt = pd.to_datetime(str(row["Date"]), dayfirst=True, errors="coerce")
            if pd.isna(dt) or dt.year < 2025:
                continue
            mid = f"fd_{ten_giai}_{dt.strftime('%Y%m%d')}_{row[h_col]}_{row[a_col]}"
            rows.append((
                mid, ten_giai, dt.strftime("%Y-%m-%dT12:00:00Z"),
                str(row[h_col]).strip(), str(row[a_col]).strip(),
                int(float(row[hg_col])), int(float(row[ag_col]))
            ))
    except Exception as ex:
        print(f"[Fallback CSV {csv_path}] {ex}")
    return rows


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
        except (ValueError, TypeError):
            continue


def dong_bo_lich_su_giai(con, slug, ten_giai, csv_path, hom_nay_utc):
    today_str = hom_nay_utc.strftime("%Y-%m-%d")
    meta = con.execute("SELECT last_synced_date FROM espn_sync_meta WHERE league = ?", [ten_giai]).fetchone()
    count_cached = con.execute("SELECT COUNT(*) FROM espn_history_cache WHERE league = ?", [ten_giai]).fetchone()[0]

    if count_cached < 25:
        # Lần đầu chạy: quét 4 tháng gần nhất theo YYYYMM trên ESPN
        thang_da_quet = set()
        for d_off in (0, 31, 62, 93, 124):
            ym = (hom_nay_utc - timedelta(days=d_off)).strftime("%Y%m")
            if ym not in thang_da_quet:
                thang_da_quet.add(ym)
                luu_lich_su_espn_vao_cache(con, ten_giai, tai_espn_don_le(slug, ym))
                time.sleep(0.15)
    elif not meta or meta[0] != today_str:
        # Các ngày sau: chỉ quét 3 ngày gần nhất để cập nhật trận mới đá xong
        for d_off in range(1, 4):
            ymd = (hom_nay_utc - timedelta(days=d_off)).strftime("%Y%m%d")
            luu_lich_su_espn_vao_cache(con, ten_giai, tai_espn_don_le(slug, ymd))
            time.sleep(0.1)

    # Nếu vẫn ít dữ liệu thì nạp thêm từ football-data.co.uk CSV
    count_after = con.execute("SELECT COUNT(*) FROM espn_history_cache WHERE league = ?", [ten_giai]).fetchone()[0]
    if count_after < 20 and csv_path:
        for row in tai_lich_su_football_data(csv_path, ten_giai):
            con.execute("""
                INSERT INTO espn_history_cache VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO NOTHING
            """, list(row))

    con.execute("""
        INSERT INTO espn_sync_meta VALUES (?, ?)
        ON CONFLICT(league) DO UPDATE SET last_synced_date = excluded.last_synced_date
    """, [ten_giai, today_str])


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
gio_vn_hien_tai = (datetime.utcnow() + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M")
cutoff_180d = (datetime.utcnow() - timedelta(days=180)).isoformat()

ket_qua_tong = []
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

        probs = model.predict(h, a)
        p_home = round(float(probs.home_win * 100 * he_so_met_moi_h), 1)
        p_draw = round(float(probs.draw * 100), 1)
        p_away = round(float(probs.away_win * 100 * he_so_met_moi_a), 1)
        p_chap_05 = round(float(probs.asian_handicap("home", -0.5) * 100 * he_so_met_moi_h), 1)
        p_duoi_05 = round(float(probs.asian_handicap("away", 0.5) * 100 * (2.0 - he_so_met_moi_h)), 1)
        p_tai_25 = round(float(probs.totals(2.5)[0] * 100 * ((he_so_met_moi_h + he_so_met_moi_a) / 2.0)), 1)
        p_xiu_25 = round(float(min(92.0, probs.totals(2.5)[2] * 100 / ((he_so_met_moi_h + he_so_met_moi_a) / 2.0))), 1)

        odds_list = comp.get("odds", [])
        first_odds = odds_list[0] if isinstance(odds_list, list) and odds_list and isinstance(odds_list[0], dict) else {}
        keo_thi_truong = str(first_odds.get("details", "") or "")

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

        kelly_raw = 0.0
        if xac_suat_chon > 53.0:
            p_dec = xac_suat_chon / 100.0
            b = 0.92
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
            r["Goi_Y_Loc_So_Bo"], r["Xac_Suat_Chon_%"], 1.92, 1.92, 0.0,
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
    rows_export = [{
        "Thoi_Gian_Quet_VN": gio_vn_hien_tai,
        "Ngay_Da_VN": "",
        "Gio_Da_VN": "",
        "Nhom_League_DNA": "",
        "Giai_Dau": "TRẠNG THÁI QUÉT MIỄN PHÍ",
        "Tran_Dau": f"Tìm thấy {tong_giai_co_lich} giải có lịch trong {SO_NGAY_QUET} ngày tới - Chờ đủ mẫu 20 trận/giải",
        "Canh_Bao_Mat_Do": "",
        "Keo_Tham_Chieu": "",
        "Fair_Home_%": 0,
        "Fair_Draw_%": 0,
        "Fair_Away_%": 0,
        "Fair_Chap_-0.5_%": 0,
        "Fair_Duoi_+0.5_%": 0,
        "Fair_Tai_2.5_%": 0,
        "Fair_Xiu_2.5_%": 0,
        "Kelly_Raw_%": 0,
        "Goi_Y_Loc_So_Bo": "Nguồn miễn phí: ESPN (ngày đơn) + Football-Data.co.uk",
    }]

con.close()
print(f">>> Hoàn tất quét {len(rows_export)} dòng | Giải có lịch: {tong_giai_co_lich} | Kelly: {he_so_kelly_hien_tai}x")

if WEBAPP_URL:
    res = requests.post(
        WEBAPP_URL,
        json={"sheet_name": "Fair_Odds_Python", "mode": "replace", "rows": rows_export},
        timeout=60,
    )
    print("Đồng bộ Google Sheet:", res.text)
