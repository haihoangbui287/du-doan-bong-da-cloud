import os
import time
from datetime import datetime, timedelta
import pandas as pd
import requests
import penaltyblog as pb

WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
TEN_TAB_SHEET = "Fair_Odds_Python"
SO_NGAY_QUET = 7  # Quét toàn bộ trận sắp đá trong 7 ngày tới

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

# ==============================================================================
# DANH MỤC 36 GIẢI ĐẤU PHỦ KÍN 4 NHÓM SỞ TRƯỜNG LEAGUE-DNA (@bong-da)
# ==============================================================================
DANH_SACH_GIAI = [
    # Nhóm 1: Sở trường Cửa Dưới & Xỉu
    ("jpn.1", "JPN-J1 League", "1. Cửa Dưới & Xỉu"),
    ("kor.1", "KOR-K League 1", "1. Cửa Dưới & Xỉu"),
    ("esp.2", "ESP-La Liga 2", "1. Cửa Dưới & Xỉu"),
    ("fra.2", "FRA-Ligue 2", "1. Cửa Dưới & Xỉu"),
    ("arg.1", "ARG-Primera Division", "1. Cửa Dưới & Xỉu"),
    ("eng.4", "ENG-League 2", "1. Cửa Dưới & Xỉu"),

    # Nhóm 2: Sở trường Chủ Nhà & Cửa Trên Uy Tín (-0.5 / -0.75)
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

    # Nhóm 3: Sở trường Chủ -0.5 & Xỉu 2.25
    ("ita.2", "ITA-Serie B", "3. Chủ -0.5 & Xỉu 2.25"),
    ("bra.2", "BRA-Serie B", "3. Chủ -0.5 & Xỉu 2.25"),
    ("gre.1", "GRE-Super League", "3. Chủ -0.5 & Xỉu 2.25"),
    ("rou.1", "ROU-Liga I", "3. Chủ -0.5 & Xỉu 2.25"),
    ("pol.1", "POL-Ekstraklasa", "3. Chủ -0.5 & Xỉu 2.25"),

    # Nhóm 4: Sở trường Tài Bàn Thắng & Tài Live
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

def tai_su_kien_espn(slug, ngay_bat_dau, ngay_ket_thuc):
    khung = f"{ngay_bat_dau.strftime('%Y%m%d')}-{ngay_ket_thuc.strftime('%Y%m%d')}"
    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={khung}&limit=300"
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            return r.json().get("events", [])
    except Exception:
        pass
    return []

def danh_gia_keo_so_bo(nhom_dna, p_chap_05, p_duoi_05, p_tai_25, p_xiu_25):
    if nhom_dna.startswith("1."):
        if p_duoi_05 >= 55.0 and p_xiu_25 >= 54.0:
            return "ƯU TIÊN CAO: Cửa Dưới +0.5 & Xỉu 2.5"
        if p_duoi_05 >= 56.5:
            return "Lọc Đạt: Cửa Dưới +0.5"
        if p_xiu_25 >= 56.5:
            return "Lọc Đạt: Xỉu 2.5"
    elif nhom_dna.startswith("2."):
        if p_chap_05 >= 57.5:
            return "ƯU TIÊN CAO: Chủ Nhà -0.5 / -0.75"
    elif nhom_dna.startswith("3."):
        if p_chap_05 >= 54.0 and p_xiu_25 >= 54.0:
            return "ƯU TIÊN CAO: Chủ -0.5 & Xỉu 2.25/2.5"
        if p_xiu_25 >= 56.5:
            return "Lọc Đạt: Xỉu 2.25/2.5"
    elif nhom_dna.startswith("4."):
        if p_tai_25 >= 56.0:
            return "ƯU TIÊN CAO: Tài 2.5 / Nhồi Tài Live"
    return "Theo dõi biến động kèo"

hom_nay_utc = datetime.utcnow().date()
gio_vn_hien_tai = (datetime.utcnow() + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M")

# Chia 3 chặng lịch sử 6 tháng gần nhất để lấy đủ dữ liệu huấn luyện mọi giải
cac_chang_lich_su = [
    (hom_nay_utc - timedelta(days=180), hom_nay_utc - timedelta(days=121)),
    (hom_nay_utc - timedelta(days=120), hom_nay_utc - timedelta(days=61)),
    (hom_nay_utc - timedelta(days=60), hom_nay_utc - timedelta(days=1)),
]
han_quet_tuong_lai = hom_nay_utc + timedelta(days=SO_NGAY_QUET)

ket_qua_tong = []

for slug, ten_giai, nhom_dna in DANH_SACH_GIAI:
    # 1. Lấy lịch thi đấu sắp tới trước; giải nào không có lịch đá thì bỏ qua cho nhanh
    su_kien_sap_da = tai_su_kien_espn(slug, hom_nay_utc, han_quet_tuong_lai)
    tran_chua_da = [
        e for e in su_kien_sap_da
        if e.get("status", {}).get("type", {}).get("state") == "pre"
    ]
    if not tran_chua_da:
        continue

    # 2. Tải dữ liệu kết quả 6 tháng gần nhất để huấn luyện mô hình Dixon-Coles
    su_kien_da_da = {}
    for d1, d2 in cac_chang_lich_su:
        for ev in tai_su_kien_espn(slug, d1, d2):
            if ev.get("status", {}).get("type", {}).get("state") == "post":
                su_kien_da_da[ev.get("id")] = ev

    du_lieu_huan_luyen = []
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
            du_lieu_huan_luyen.append((
                h_obj["team"]["displayName"],
                a_obj["team"]["displayName"],
                hg,
                ag,
            ))
        except (ValueError, TypeError):
            continue

    if len(du_lieu_huan_luyen) < 20:
        print(f"Bỏ qua {ten_giai}: mới có {len(du_lieu_huan_luyen)} trận mẫu.")
        continue

    df_train = pd.DataFrame(du_lieu_huan_luyen, columns=["home", "away", "hg", "ag"])
    model = pb.models.DixonColesGoalModel(
        df_train["hg"],
        df_train["ag"],
        df_train["home"],
        df_train["away"],
    )
    model.fit()
    ds_doi_hop_le = set(df_train["home"].unique())
    print(f"Đã xử lý {ten_giai}: {len(df_train)} trận mẫu | {len(tran_chua_da)} trận sắp đá.")

    for ev in tran_chua_da:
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

        probs = model.predict(h, a)
        p_home = round(probs.home_win * 100, 1)
        p_draw = round(probs.draw * 100, 1)
        p_away = round(probs.away_win * 100, 1)
        p_chap_05 = round(probs.asian_handicap("home", -0.5) * 100, 1)
        p_chap_075 = round(probs.asian_handicap("home", -0.75) * 100, 1)
        p_duoi_05 = round(probs.asian_handicap("away", 0.5) * 100, 1)
        p_tai_25 = round(probs.totals(2.5)[0] * 100, 1)
        p_xiu_25 = round(probs.totals(2.5)[2] * 100, 1)

        # Lấy kèo tham chiếu thị trường (nếu nguồn dữ liệu có gắn kèm)
        odds_list = comp.get("odds", [])
        keo_thi_truong = odds_list[0].get("details", "") if odds_list else ""

        # Quy đổi giờ thi đấu sang giờ Việt Nam (GMT+7)
        dt_utc = pd.to_datetime(ev.get("date", ""), utc=True, errors="coerce")
        if pd.notna(dt_utc):
            dt_vn = dt_utc + timedelta(hours=7)
            ngay_da = dt_vn.strftime("%Y-%m-%d")
            gio_da_vn = dt_vn.strftime("%H:%M")
        else:
            ngay_da = ev.get("date", "")[:10]
            gio_da_vn = ev.get("date", "")[11:16]

        ket_qua_tong.append({
            "Thoi_Gian_Quet_VN": gio_vn_hien_tai,
            "Ngay_Da_VN": ngay_da,
            "Gio_Da_VN": gio_da_vn,
            "Nhom_League_DNA": nhom_dna,
            "Giai_Dau": ten_giai,
            "Tran_Dau": f"{h} vs {a}",
            "So_Tran_Mau": len(df_train),
            "Keo_Tham_Chieu": keo_thi_truong,
            "Fair_Home_%": p_home,
            "Fair_Draw_%": p_draw,
            "Fair_Away_%": p_away,
            "Fair_Chap_-0.5_%": p_chap_05,
            "Fair_Chap_-0.75_%": p_chap_075,
            "Fair_Duoi_+0.5_%": p_duoi_05,
            "Fair_Tai_2.5_%": p_tai_25,
            "Fair_Xiu_2.5_%": p_xiu_25,
            "Goi_Y_Loc_So_Bo": danh_gia_keo_so_bo(nhom_dna, p_chap_05, p_duoi_05, p_tai_25, p_xiu_25),
        })

    time.sleep(0.3)

# Sắp xếp đẩy các trận đạt chuẩn "ƯU TIÊN CAO" lên đầu bảng
ket_qua_tong.sort(
    key=lambda x: (
        0 if "ƯU TIÊN CAO" in x["Goi_Y_Loc_So_Bo"] else (1 if "Lọc Đạt" in x["Goi_Y_Loc_So_Bo"] else 2),
        x["Ngay_Da_VN"],
        x["Gio_Da_VN"],
    )
)

print(f">>> Tổng cộng thu thập được {len(ket_qua_tong)} trận sắp diễn ra từ 36 giải đấu.")

if ket_qua_tong and WEBAPP_URL:
    res = requests.post(
        WEBAPP_URL,
        json={"sheet_name": TEN_TAB_SHEET, "mode": "replace", "rows": ket_qua_tong},
        timeout=60,
    )
    print("Đồng bộ Google Sheet:", res.text)
