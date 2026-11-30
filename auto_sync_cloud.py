import difflib
import io
import os
from datetime import datetime, timedelta
import pandas as pd
import requests
import penaltyblog as pb

WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
TEN_TAB_SHEET = "Fair_Odds_Python"
SO_NGAY_QUET = 7  # Tự động lấy toàn bộ trận sắp đá trong 7 ngày tới

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

GIAI_CHAU_AU = {
    "E0": ("ENG-Premier League", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "E1": ("ENG-Championship", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "E2": ("ENG-League 1", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "E3": ("ENG-League 2", "1. Cửa Dưới & Xỉu"),
    "EC": ("ENG-National League", "4. Tài Bàn Thắng & Tài Live"),
    "SC0": ("SCO-Premiership", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "SC1": ("SCO-Championship", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "D1": ("GER-Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    "D2": ("GER-2. Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    "I1": ("ITA-Serie A", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "I2": ("ITA-Serie B", "3. Chủ -0.5 & Xỉu 2.25"),
    "SP1": ("ESP-La Liga", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "SP2": ("ESP-La Liga 2", "1. Cửa Dưới & Xỉu"),
    "F1": ("FRA-Ligue 1", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "F2": ("FRA-Ligue 2", "1. Cửa Dưới & Xỉu"),
    "N1": ("NED-Eredivisie", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "B1": ("BEL-Pro League", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "P1": ("POR-Primeira Liga", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "T1": ("TUR-Super Lig", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    "G1": ("GRE-Super League", "3. Chủ -0.5 & Xỉu 2.25"),
}

GIAI_QUOC_TE = [
    ("JPN", "jpn.1", "JPN-J1 League", "1. Cửa Dưới & Xỉu"),
    ("ARG", "arg.1", "ARG-Primera Division", "1. Cửa Dưới & Xỉu"),
    ("BRA", "bra.1", "BRA-Serie A", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("USA", "usa.1", "USA-MLS", "4. Tài Bàn Thắng & Tài Live"),
    ("SWZ", "sui.1", "SUI-Super League", "4. Tài Bàn Thắng & Tài Live"),
    ("AUT", "aut.1", "AUT-Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    ("DNK", "den.1", "DEN-Superliga", "4. Tài Bàn Thắng & Tài Live"),
    ("ROU", "rou.1", "ROU-Liga I", "3. Chủ -0.5 & Xỉu 2.25"),
    ("NOR", "nor.1", "NOR-Eliteserien", "4. Tài Bàn Thắng & Tài Live"),
    ("SWE", "swe.1", "SWE-Allsvenskan", "4. Tài Bàn Thắng & Tài Live"),
    ("POL", "pol.1", "POL-Ekstraklasa", "3. Chủ -0.5 & Xỉu 2.25"),
    ("FIN", "fin.1", "FIN-Veikkausliiga", "4. Tài Bàn Thắng & Tài Live"),
    ("MEX", "mex.1", "MEX-Liga MX", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("CHN", "chn.1", "CHN-Super League", "4. Tài Bàn Thắng & Tài Live"),
]

def tai_csv_an_toan(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        if r.status_code == 200 and len(r.text) > 100:
            return pd.read_csv(io.StringIO(r.text), on_bad_lines="skip")
    except Exception:
        pass
    return pd.DataFrame()

def khop_ten_doi(ten_can_tim, danh_sach_chuan):
    if ten_can_tim in danh_sach_chuan:
        return ten_can_tim
    tu_dien = {
        "Internazionale": "Inter",
        "AC Milan": "Milan",
        "Manchester United": "Man United",
        "Manchester City": "Man City",
        "Paris Saint-Germain": "Paris SG",
        "Atletico Madrid": "Ath Madrid",
        "Athletic Bilbao": "Ath Bilbao",
        "Bayer Leverkusen": "Leverkusen",
        "Borussia Dortmund": "Dortmund",
        "Sporting CP": "Sp Lisbon",
        "Sporting Lisbon": "Sp Lisbon",
    }
    if ten_can_tim in tu_dien and tu_dien[ten_can_tim] in danh_sach_chuan:
        return tu_dien[ten_can_tim]
    ket_qua = difflib.get_close_matches(ten_can_tim, danh_sach_chuan, n=1, cutoff=0.58)
    return ket_qua[0] if ket_qua else None

def danh_gia_keo_so_bo(nhom_dna, p_chap_05, p_duoi_05, p_tai_25, p_xiu_25, edge_home):
    ghi_chu_edge = f" | Lệch giá +{edge_home}%" if edge_home >= 4.0 else ""
    if nhom_dna.startswith("1."):
        if p_duoi_05 >= 55.0 and p_xiu_25 >= 54.0:
            return "ƯU TIÊN CAO: Cửa Dưới +0.5 & Xỉu 2.5"
        if p_duoi_05 >= 56.5:
            return "Lọc Đạt: Cửa Dưới +0.5"
        if p_xiu_25 >= 56.5:
            return "Lọc Đạt: Xỉu 2.5"
    elif nhom_dna.startswith("2."):
        if p_chap_05 >= 57.5:
            return f"ƯU TIÊN CAO: Chủ Nhà -0.5/-0.75{ghi_chu_edge}"
    elif nhom_dna.startswith("3."):
        if p_chap_05 >= 54.0 and p_xiu_25 >= 54.0:
            return "ƯU TIÊN CAO: Chủ -0.5 & Xỉu 2.25/2.5"
        if p_xiu_25 >= 56.5:
            return "Lọc Đạt: Xỉu 2.25/2.5"
    elif nhom_dna.startswith("4."):
        if p_tai_25 >= 56.0:
            return "ƯU TIÊN CAO: Tài 2.5 / Nhồi Tài Live"
    return "Theo dõi biến động kèo"

hom_nay = pd.Timestamp.now().normalize()
han_quet = hom_nay + timedelta(days=SO_NGAY_QUET)
thoi_gian_chay = datetime.now().strftime("%Y-%m-%d %H:%M")
ket_qua_tong = []

print(">>> [1/2] Đang tải lịch thi đấu tổng hợp 20 giải châu Âu...")
df_fixtures = tai_csv_an_toan("https://www.football-data.co.uk/fixtures.csv")

if not df_fixtures.empty and "Div" in df_fixtures.columns:
    df_fixtures["Date_dt"] = pd.to_datetime(df_fixtures["Date"], dayfirst=True, errors="coerce")
    df_fixtures = df_fixtures[
        (df_fixtures["Date_dt"] >= hom_nay) & (df_fixtures["Date_dt"] <= han_quet)
    ]

    for div_code, (ten_giai, nhom_dna) in GIAI_CHAU_AU.items():
        tran_giai = df_fixtures[df_fixtures["Div"] == div_code]
        if tran_giai.empty:
            continue

        df_mua_nay = tai_csv_an_toan(f"https://www.football-data.co.uk/mmz4281/2627/{div_code}.csv")
        df_mua_truoc = tai_csv_an_toan(f"https://www.football-data.co.uk/mmz4281/2526/{div_code}.csv")
        df_train = pd.concat([df_mua_truoc, df_mua_nay], ignore_index=True)
        df_train = df_train.dropna(subset=["HomeTeam", "AwayTeam", "FTHG", "FTAG"])

        if len(df_train) < 30:
            continue

        model = pb.models.DixonColesGoalModel(
            df_train["FTHG"].astype(int),
            df_train["FTAG"].astype(int),
            df_train["HomeTeam"],
            df_train["AwayTeam"],
        )
        model.fit()
        ds_doi = set(df_train["HomeTeam"].unique())

        for _, row in tran_giai.iterrows():
            h, a = row["HomeTeam"], row["AwayTeam"]
            if h not in ds_doi or a not in ds_doi:
                continue

            probs = model.predict(h, a)
            p_home = round(probs.home_win * 100, 1)
            p_draw = round(probs.draw * 100, 1)
            p_away = round(probs.away_win * 100, 1)
            p_chap_05 = round(probs.asian_handicap("home", -0.5) * 100, 1)
            p_chap_075 = round(probs.asian_handicap("home", -0.75) * 100, 1)
            p_duoi_05 = round(probs.asian_handicap("away", 0.5) * 100, 1)
            p_tai_25 = round(probs.totals(2.5)[0] * 100, 1)
            p_xiu_25 = round(probs.totals(2.5)[2] * 100, 1)

            odds_h = pd.to_numeric(row.get("B365H"), errors="coerce")
            edge_home = round(p_home - (100.0 / odds_h), 1) if pd.notna(odds_h) and odds_h > 1 else 0.0
            keo_chap_san = row.get("AHh", "")

            ket_qua_tong.append({
                "Thoi_Gian_Quet": thoi_gian_chay,
                "Ngay_Da": row["Date_dt"].strftime("%Y-%m-%d"),
                "Gio_Da_UTC": str(row.get("Time", "")),
                "Nhom_League_DNA": nhom_dna,
                "Giai_Dau": ten_giai,
                "Tran_Dau": f"{h} vs {a}",
                "Keo_Chap_Thi_Truong": keo_chap_san,
                "Fair_Home_%": p_home,
                "Fair_Draw_%": p_draw,
                "Fair_Away_%": p_away,
                "Fair_Chap_-0.5_%": p_chap_05,
                "Fair_Chap_-0.75_%": p_chap_075,
                "Fair_Duoi_+0.5_%": p_duoi_05,
                "Fair_Tai_2.5_%": p_tai_25,
                "Fair_Xiu_2.5_%": p_xiu_25,
                "Lech_Gia_Home_%": edge_home,
                "Goi_Y_Loc_So_Bo": danh_gia_keo_so_bo(nhom_dna, p_chap_05, p_duoi_05, p_tai_25, p_xiu_25, edge_home),
            })

print(">>> [2/2] Đang quét mở rộng 14 giải quốc tế (Nhật, Brazil, Argentina, MLS...)...")
khung_ngay_api = f"{hom_nay.strftime('%Y%m%d')}-{han_quet.strftime('%Y%m%d')}"

for ma_csv, slug_lich, ten_giai, nhom_dna in GIAI_QUOC_TE:
    df_world = tai_csv_an_toan(f"https://www.football-data.co.uk/new/{ma_csv}.csv")
    if df_world.empty or "Home" not in df_world.columns:
        continue

    df_train = df_world.dropna(subset=["Home", "Away", "HG", "AG"]).tail(450)
    if len(df_train) < 30:
        continue

    try:
        url_lich = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug_lich}/scoreboard?dates={khung_ngay_api}"
        data_lich = requests.get(url_lich, headers=HEADERS, timeout=15).json()
        events = data_lich.get("events", [])
    except Exception:
        events = []

    if not events:
        continue

    model = pb.models.DixonColesGoalModel(
        df_train["HG"].astype(int),
        df_train["AG"].astype(int),
        df_train["Home"],
        df_train["Away"],
    )
    model.fit()
    ds_doi = sorted(df_train["Home"].unique().tolist())

    for ev in events:
        if ev.get("status", {}).get("type", {}).get("state", "") != "pre":
            continue
        comps = ev.get("competitions", [{}])[0].get("competitors", [])
        if len(comps) < 2:
            continue

        h_raw = next((c["team"]["displayName"] for c in comps if c.get("homeAway") == "home"), "")
        a_raw = next((c["team"]["displayName"] for c in comps if c.get("homeAway") == "away"), "")
        h = khop_ten_doi(h_raw, ds_doi)
        a = khop_ten_doi(a_raw, ds_doi)
        if not h or not a:
            continue

        probs = model.predict(h, a)
        p_home = round(probs.home_win * 100, 1)
        p_draw = round(probs.draw * 100, 1)
        p_away = round(probs.away_win * 100, 1)
        p_chap_05 = round(probs.asian_handicap("home", -0.5) * 100, 1)
        p_chap_075 = round(probs.asian_handicap("home", -0.75) * 100, 1)
        p_duoi_05 = round(probs.asian_handicap("away", 0.5) * 100, 1)
        p_tai_25 = round(probs.totals(2.5)[0] * 100, 1)
        p_xiu_25 = round(probs.totals(2.5)[2] * 100, 1)

        ket_qua_tong.append({
            "Thoi_Gian_Quet": thoi_gian_chay,
            "Ngay_Da": ev.get("date", "")[:10],
            "Gio_Da_UTC": ev.get("date", "")[11:16],
            "Nhom_League_DNA": nhom_dna,
            "Giai_Dau": ten_giai,
            "Tran_Dau": f"{h} vs {a}",
            "Keo_Chap_Thi_Truong": "",
            "Fair_Home_%": p_home,
            "Fair_Draw_%": p_draw,
            "Fair_Away_%": p_away,
            "Fair_Chap_-0.5_%": p_chap_05,
            "Fair_Chap_-0.75_%": p_chap_075,
            "Fair_Duoi_+0.5_%": p_duoi_05,
            "Fair_Tai_2.5_%": p_tai_25,
            "Fair_Xiu_2.5_%": p_xiu_25,
            "Lech_Gia_Home_%": 0.0,
            "Goi_Y_Loc_So_Bo": danh_gia_keo_so_bo(nhom_dna, p_chap_05, p_duoi_05, p_tai_25, p_xiu_25, 0.0),
        })

ket_qua_tong.sort(
    key=lambda x: (
        0 if "ƯU TIÊN CAO" in x["Goi_Y_Loc_So_Bo"] else (1 if "Lọc Đạt" in x["Goi_Y_Loc_So_Bo"] else 2),
        x["Ngay_Da"],
        x["Giai_Dau"],
    )
)

print(f">>> Tổng cộng thu thập được {len(ket_qua_tong)} trận sắp diễn ra từ 34 giải đấu.")

if ket_qua_tong and WEBAPP_URL:
    res = requests.post(
        WEBAPP_URL,
        json={"sheet_name": TEN_TAB_SHEET, "mode": "replace", "rows": ket_qua_tong},
        timeout=60,
    )
    print("Đồng bộ Google Sheet:", res.text)
else:
    print("Không có trận đấu mới trong khung ngày quét hoặc thiếu WEBAPP_URL.")
