import difflib
import io
import os
from datetime import datetime, timedelta
import pandas as pd
import requests
import penaltyblog as pb

WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
TEN_TAB_SHEET = "Fair_Odds_Python"
SO_NGAY_QUET = 7  # Quét trọn 7 ngày tới (gồm cả trận giữa tuần và cuối tuần)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

# ==============================================================================
# 1. DANH MỤC 20 GIẢI CHÂU ÂU (HUẤN LUYỆN DỮ LIỆU + LỊCH THI ĐẤU TRỰC TIẾP)
# ==============================================================================
GIAI_CHAU_AU = [
    ("E0", "eng.1", "ENG-Premier League", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("E1", "eng.2", "ENG-Championship", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("E2", "eng.3", "ENG-League 1", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("E3", "eng.4", "ENG-League 2", "1. Cửa Dưới & Xỉu"),
    ("EC", "eng.5", "ENG-National League", "4. Tài Bàn Thắng & Tài Live"),
    ("SC0", "sco.1", "SCO-Premiership", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("SC1", "sco.2", "SCO-Championship", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("D1", "ger.1", "GER-Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    ("D2", "ger.2", "GER-2. Bundesliga", "4. Tài Bàn Thắng & Tài Live"),
    ("I1", "ita.1", "ITA-Serie A", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("I2", "ita.2", "ITA-Serie B", "3. Chủ -0.5 & Xỉu 2.25"),
    ("SP1", "esp.1", "ESP-La Liga", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("SP2", "esp.2", "ESP-La Liga 2", "1. Cửa Dưới & Xỉu"),
    ("F1", "fra.1", "FRA-Ligue 1", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("F2", "fra.2", "FRA-Ligue 2", "1. Cửa Dưới & Xỉu"),
    ("N1", "ned.1", "NED-Eredivisie", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("B1", "bel.1", "BEL-Pro League", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("P1", "por.1", "POR-Primeira Liga", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("T1", "tur.1", "TUR-Super Lig", "2. Chủ Nhà & Cửa Trên (-0.5/-0.75)"),
    ("G1", "gre.1", "GRE-Super League", "3. Chủ -0.5 & Xỉu 2.25"),
]

# ==============================================================================
# 2. DANH MỤC 15 GIẢI QUỐC TẾ MỞ RỘNG (ÚC, NHẬT, BRAZIL, ARGENTINA, MỸ, THỤY SĨ...)
# ==============================================================================
GIAI_QUOC_TE = [
    ("AUS", "aus.1", "AUS-A-League", "4. Tài Bàn Thắng & Tài Live"),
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

TU_DIEN_TEN_DOI = {
    "Internazionale": "Inter",
    "AC Milan": "Milan",
    "Manchester United": "Man United",
    "Man United": "Man United",
    "Manchester City": "Man City",
    "Man City": "Man City",
    "Wolverhampton Wanderers": "Wolves",
    "Nottingham Forest": "Nott'm Forest",
    "Nottm Forest": "Nott'm Forest",
    "Newcastle United": "Newcastle",
    "West Ham United": "West Ham",
    "Tottenham Hotspur": "Tottenham",
    "Brighton & Hove Albion": "Brighton",
    "AFC Bournemouth": "Bournemouth",
    "Leicester City": "Leicester",
    "Ipswich Town": "Ipswich",
    "Leeds United": "Leeds",
    "Sheffield Wednesday": "Sheffield Weds",
    "Sheffield United": "Sheffield United",
    "West Bromwich Albion": "West Brom",
    "Blackburn Rovers": "Blackburn",
    "Preston North End": "Preston",
    "Queens Park Rangers": "QPR",
    "Paris Saint-Germain": "Paris SG",
    "PSG": "Paris SG",
    "AS Monaco": "Monaco",
    "Olympique Lyonnais": "Lyon",
    "Olympique de Marseille": "Marseille",
    "Atletico Madrid": "Ath Madrid",
    "Athletic Bilbao": "Ath Bilbao",
    "Real Betis": "Betis",
    "Real Sociedad": "Sociedad",
    "Celta Vigo": "Celta",
    "Deportivo Alaves": "Alaves",
    "Bayer Leverkusen": "Leverkusen",
    "Borussia Dortmund": "Dortmund",
    "Borussia Monchengladbach": "M'gladbach",
    "Eintracht Frankfurt": "Ein Frankfurt",
    "RB Leipzig": "RB Leipzig",
    "VfB Stuttgart": "Stuttgart",
    "Sporting CP": "Sp Lisbon",
    "Sporting Lisbon": "Sp Lisbon",
    "AZ Alkmaar": "AZ Alkmaar",
    "PSV Eindhoven": "PSV Eindhoven",
}

def tai_csv_an_toan(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        if r.status_code == 200 and len(r.text) > 100:
            return pd.read_csv(io.StringIO(r.text), on_bad_lines="skip")
    except Exception:
        pass
    return pd.DataFrame()

def lay_lich_thi_dau_espn(slug, khung_ngay_api):
    try:
        url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={khung_ngay_api}"
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            return r.json().get("events", [])
    except Exception:
        pass
    return []

def khop_ten_doi(ten_day_du, ten_ngan, danh_sach_chuan):
    for ten in [ten_day_du, ten_ngan]:
        if not ten:
            continue
        if ten in danh_sach_chuan:
            return ten
        if ten in TU_DIEN_TEN_DOI and TU_DIEN_TEN_DOI[ten] in danh_sach_chuan:
            return TU_DIEN_TEN_DOI[ten]
    for ten in [ten_day_du, ten_ngan]:
        if not ten:
            continue
        ket_qua = difflib.get_close_matches(ten, danh_sach_chuan, n=1, cutoff=0.55)
        if ket_qua:
            return ket_qua[0]
    return None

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

print(f">>> Kiểm tra WEBAPP_URL: {'Đã nhận (' + str(len(WEBAPP_URL)) + ' ký tự)' if WEBAPP_URL else 'TRỐNG - CHƯA CÓ SECRET'}")

hom_nay = pd.Timestamp.now().normalize()
han_quet = hom_nay + timedelta(days=SO_NGAY_QUET)
khung_ngay_api = f"{hom_nay.strftime('%Y%m%d')}-{han_quet.strftime('%Y%m%d')}"
thoi_gian_chay = datetime.now().strftime("%Y-%m-%d %H:%M")
ket_qua_tong = []

# Tải thêm bảng kèo tham chiếu châu Âu (nếu có sẵn)
keo_tham_chieu = {}
df_fix = tai_csv_an_toan("https://www.football-data.co.uk/fixtures.csv")
if not df_fix.empty and "HomeTeam" in df_fix.columns:
    for _, r in df_fix.iterrows():
        keo_tham_chieu[(str(r.get("HomeTeam")), str(r.get("AwayTeam")))] = (
            r.get("AHh", ""),
            pd.to_numeric(r.get("B365H"), errors="coerce"),
        )

# ==============================================================================
# PHẦN A: QUÉT 20 GIẢI CHÂU ÂU (LỊCH TRỰC TIẾP 7 NGÀY TỚI)
# ==============================================================================
print(">>> [1/2] Đang quét 20 giải châu Âu...")
for div_code, slug_espn, ten_giai, nhom_dna in GIAI_CHAU_AU:
    events = lay_lich_thi_dau_espn(slug_espn, khung_ngay_api)
    tran_chua_da = [e for e in events if e.get("status", {}).get("type", {}).get("state") == "pre"]
    if not tran_chua_da:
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
    ds_doi = sorted(df_train["HomeTeam"].unique().tolist())

    for ev in tran_chua_da:
        comps = ev.get("competitions", [{}])[0].get("competitors", [])
        if len(comps) < 2:
            continue
        c_home = next((c["team"] for c in comps if c.get("homeAway") == "home"), {})
        c_away = next((c["team"] for c in comps if c.get("homeAway") == "away"), {})

        h = khop_ten_doi(c_home.get("displayName", ""), c_home.get("shortDisplayName", ""), ds_doi)
        a = khop_ten_doi(c_away.get("displayName", ""), c_away.get("shortDisplayName", ""), ds_doi)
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

        keo_chap_san, odds_h = keo_tham_chieu.get((h, a), ("", float("nan")))
        edge_home = round(p_home - (100.0 / odds_h), 1) if pd.notna(odds_h) and odds_h > 1 else 0.0

        ket_qua_tong.append({
            "Thoi_Gian_Quet": thoi_gian_chay,
            "Ngay_Da": ev.get("date", "")[:10],
            "Gio_Da_UTC": ev.get("date", "")[11:16],
            "Nhom_League_DNA": nhom_dna,
            "Giai_Dau": ten_giai,
            "Tran_Dau": f"{h} vs {a}",
            "Keo_Chap_Thi_Truong": keo_chap_san if pd.notna(keo_chap_san) else "",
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

# ==============================================================================
# PHẦN B: QUÉT 15 GIẢI QUỐC TẾ MỞ RỘNG
# ==============================================================================
print(">>> [2/2] Đang quét 15 giải quốc tế...")
for ma_csv, slug_espn, ten_giai, nhom_dna in GIAI_QUOC_TE:
    events = lay_lich_thi_dau_espn(slug_espn, khung_ngay_api)
    tran_chua_da = [e for e in events if e.get("status", {}).get("type", {}).get("state") == "pre"]
    if not tran_chua_da:
        continue

    df_world = tai_csv_an_toan(f"https://www.football-data.co.uk/new/{ma_csv}.csv")
    if df_world.empty or "Home" not in df_world.columns:
        continue

    df_train = df_world.dropna(subset=["Home", "Away", "HG", "AG"]).tail(450)
    if len(df_train) < 30:
        continue

    model = pb.models.DixonColesGoalModel(
        df_train["HG"].astype(int),
        df_train["AG"].astype(int),
        df_train["Home"],
        df_train["Away"],
    )
    model.fit()
    ds_doi = sorted(df_train["Home"].unique().tolist())

    for ev in tran_chua_da:
        comps = ev.get("competitions", [{}])[0].get("competitors", [])
        if len(comps) < 2:
            continue
        c_home = next((c["team"] for c in comps if c.get("homeAway") == "home"), {})
        c_away = next((c["team"] for c in comps if c.get("homeAway") == "away"), {})

        h = khop_ten_doi(c_home.get("displayName", ""), c_home.get("shortDisplayName", ""), ds_doi)
        a = khop_ten_doi(c_away.get("displayName", ""), c_away.get("shortDisplayName", ""), ds_doi)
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

print(f">>> Tổng cộng thu thập được {len(ket_qua_tong)} trận từ 35 giải đấu.")

if not ket_qua_tong:
    ket_qua_tong.append({
        "Thoi_Gian_Quet": thoi_gian_chay,
        "Ngay_Da": "",
        "Gio_Da_UTC": "",
        "Nhom_League_DNA": "",
        "Giai_Dau": "THÔNG BÁO HỆ THỐNG",
        "Tran_Dau": "Kết nối thành công - Chưa có trận mới trong 7 ngày tới",
        "Keo_Chap_Thi_Truong": "",
        "Fair_Home_%": 0,
        "Fair_Draw_%": 0,
        "Fair_Away_%": 0,
        "Fair_Chap_-0.5_%": 0,
        "Fair_Chap_-0.75_%": 0,
        "Fair_Duoi_+0.5_%": 0,
        "Fair_Tai_2.5_%": 0,
        "Fair_Xiu_2.5_%": 0,
        "Lech_Gia_Home_%": 0,
        "Goi_Y_Loc_So_Bo": "Hệ thống hoạt động bình thường",
    })

if WEBAPP_URL:
    res = requests.post(
        WEBAPP_URL,
        json={"sheet_name": TEN_TAB_SHEET, "mode": "replace", "rows": ket_qua_tong},
        timeout=60,
    )
    print("Phản hồi Google Sheet:", res.text[:300])
else:
    print("LỖI: Chưa tìm thấy biến WEBAPP_URL trong GitHub Secrets.")
