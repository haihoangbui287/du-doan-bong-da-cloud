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
SO_NGAY_QUET = 7

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

DANH_SACH_GIAI = [
    # Nhóm 1: Sở trường Cửa Dưới & Xỉu -> Zero-Inflated Poisson
    ("jpn.1", "JPN-J1 League", "1. Cửa Dưới & Xỉu"),
    ("kor.1", "KOR-K League 1", "1. Cửa Dưới & Xỉu"),
    ("esp.2", "ESP-La Liga 2", "1. Cửa Dưới & Xỉu"),
    ("fra.2", "FRA-Ligue 2", "1. Cửa Dưới & Xỉu"),
    ("arg.1", "ARG-Primera Division", "1. Cửa Dưới & Xỉu"),
    ("eng.4", "ENG-League 2", "1. Cửa Dưới & Xỉu"),

    # Nhóm 2: Sở trường Chủ Nhà & Cửa Trên Uy Tín -> Dixon-Coles Time-Decay
    ("eng.1", "ENG-Premier League", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("eng.2", "ENG-Championship", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("eng.3", "ENG-League 1", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("ita.1", "ITA-Serie A", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("esp.1", "ESP-La Liga", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("fra.1", "FRA-Ligue 1", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("ned.1", "NED-Eredivisie", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("por.1", "POR-Primeira Liga", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("tur.1", "TUR-Super Lig", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("bel.1", "BEL-Pro League", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("sco.1", "SCO-Premiership", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("bra.1", "BRA-Serie A", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("mex.1", "MEX-Liga MX", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),

    # Nhóm 3: Sở trường Chủ -0.5 & Xỉu 2.25 -> Zero-Inflated Poisson
    ("ita.2", "ITA-Serie B", "3. Chủ -0.5 & Xỉu 2.25"),
    ("bra.2", "BRA-Serie B", "3. Chủ -0.5 & Xỉu 2.25"),
    ("gre.1", "GRE-Super League", "3. Chủ -0.5 & Xỉu 2.25"),
    ("rou.1", "ROU-Liga I", "3. Chủ -0.5 & Xỉu 2.25"),
    ("pol.1", "POL-Ekstraklasa", "3. Chủ -0.5 & Xỉu 2.25"),

    # Nhóm 4: Sở trường Tài Bàn Thắng & Tài Live -> Negative Binomial
    ("ger.1", "GER-Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    ("ger.2", "GER-2. Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    ("ned.2", "NED-Eerste Divisie", "4. Tài Bàn Thắng & Tài Live"),
    ("aus.1", "AUS-A-League", "4. Tài Bàn Thắng & Tài Live"),
    ("usa.1", "USA-MLS", "4. Tài Bàn Thắng & Tài Live"),
    ("sui.1", "SUI-Super League", "4. Tài Bàn Thắng & Tài Live"),
    ("aut.1", "AUT-Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    ("den.1", "DEN-Superliga", "4. Tài Bàn Thắng & Tài Live"),
    ("nor.1", "NOR-Eliteserien", "4. Tài Bàn Thắng & Tài Live"),
    ("swe.1", "SWE-Allsvenskan", "4. Tài Bàn Thắng & Tài Live"),
    ("chn.1", "CHN-Super League", "4. Tài Bàn Thắng & Tài Live"),
    ("eng.5", "ENG-National League", "4. Tài Bàn Thắng & Tài Live"),
]

def khoi_tao_duckdb(con):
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

def tai_su_kien_espn(slug, ngay_bat_dau, ngay_ket_thuc):
    khung = f"{ngay_bat_dau.strftime('%Y%m%d')}-{ngay_ket_thuc.strftime('%Y%m%d')}"
    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={khung}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            return r.json().get("events", [])
        print(f"[Cảnh báo API {slug}] HTTP {r.status_code}")
    except Exception as ex:
        print(f"[Lỗi kết nối {slug}] {ex}")
    return []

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

cac_chang_lich_su = [
    (hom_nay_utc - timedelta(days=180), hom_nay_utc - timedelta(days=121)),
    (hom_nay_utc - timedelta(days=120), hom_nay_utc - timedelta(days=61)),
    (hom_nay_utc - timedelta(days=60), hom_nay_utc - timedelta(days=1)),
]
han_quet_tuong_lai = hom_nay_utc + timedelta(days=SO_NGAY_QUET)

ket_qua_tong = []
tong_giai_co_lich = 0

for slug, ten_giai, nhom_dna in DANH_SACH_GIAI:
    su_kien_sap_da = tai_su_kien_espn(slug, hom_nay_utc, han_quet_tuong_lai)
    tran_chua_da = [
        e for e in su_kien_sap_da
        if e.get("status", {}).get("type", {}).get("state") == "pre"
    ]
    if not tran_chua_da:
        continue

    tong_giai_co_lich += 1
    su_kien_da_da = {}
    for d1, d2 in cac_chang_lich_su:
        for ev in tai_su_kien_espn(slug, d1, d2):
            if ev.get("status", {}).get("type", {}).get("state") == "post":
                su_kien_da_da[ev.get("id")] = ev

    du_lieu_huan_luyen = []
    lan_da_gan_nhat = {}

    for ev in su_kien_da_da.values():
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
            dt_match = pd.to_datetime(ev.get("date", ""), utc=True, errors="coerce")
            if pd.isna(dt_match):
                continue
            dt_naive = dt_match.tz_localize(None)
            h_name = h_obj["team"]["displayName"]
            a_name = a_obj["team"]["displayName"]
            du_lieu_huan_luyen.append((dt_naive, h_name, a_name, hg, ag))
            for t in [h_name, a_name]:
                if t not in lan_da_gan_nhat or dt_match > lan_da_gan_nhat[t]:
                    lan_da_gan_nhat[t] = dt_match
        except (ValueError, TypeError):
            continue

    print(f"[{ten_giai}] Lịch sắp đá: {len(tran_chua_da)} trận | Dữ liệu mẫu: {len(du_lieu_huan_luyen)} trận")
    if len(du_lieu_huan_luyen) < 20:
        continue

    df_train = pd.DataFrame(du_lieu_huan_luyen, columns=["date", "home", "away", "hg", "ag"])
    model = huan_luyen_mo_hinh_theo_dna(df_train, nhom_dna)
    ds_doi_hop_le = set(df_train["home"].unique())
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
        keo_thi_truong = str(odds_list[0].get("details", "")) if odds_list else ""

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

    time.sleep(0.2)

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
        "Giai_Dau": "TRẠNG THÁI QUÉT",
        "Tran_Dau": f"Tìm thấy {tong_giai_co_lich} giải có lịch - Đang chờ dữ liệu trận mới",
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
        "Goi_Y_Loc_So_Bo": "Kiểm tra log GitHub Actions nếu số giải = 0",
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
