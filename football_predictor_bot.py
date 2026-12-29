"""Bot Dự Đoán Bóng Đá Định Lượng theo kỹ năng `bong-da` (League-DNA + Team-DNA + Kelly + Telegram).

Chức năng chính:
1. Đồng bộ kho dữ liệu sống từ Google Sheet `Bảng Tổng Hợp & Đánh Giá Hiệu Quả Tư Vấn Bóng Đá (League-DNA Tracker)`:
   - `Hồ Sơ ADN Từng Đội (250 Đội)` (ADN tuyển chọn thực chiến)
   - `Ho_So_ADN_Tu_Dong` (ADN tự động theo dõi)
   - `Đúc Kết Kinh Nghiệm & Quy Luật (38 Quy Tắc Vàng)`
   - `Fair_Odds_Python` (`FAIR_ODDS`, `ESPN_CUP`, `AISCORE_LIVE`, `AISCORE_LDPLAYER`)
   - `Nhật Ký Đã Chấm Điểm (354 Lựa Chọn)` (kiểm tra Drawdown Scaling Kelly 0.50x -> 0.25x)
2. Phân loại giải theo 4 Nhóm Sở Trường League-DNA, tách vig, đối chiếu ADN 2 đội, lọc bẫy
   (mật độ <72h, hàng công khủng hoảng, bỏ qua bẫy góc đơn lẻ AiScore), tính Simultaneous Fractional Kelly.
3. Tổng hợp dự đoán chuyên sâu (Gemini xoay vòng 7 model Flash/Lite + dự phòng định lượng thuần túy)
   kèm kịch bản Kèo Vàng In-Play (12-15', HT, 60-65').
4. Gửi thẳng kết quả dự đoán về đúng Telegram Bot/Chat đang dùng chung với web Trading Desk 24/7.
"""

import difflib
import html as html_lib
import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import requests
import ldplayer_aiscore_sync as ldp

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DNA_DB_FILE = os.path.join(BASE_DIR, "football_dna.db")
DNA_CACHE_FILE = os.path.join(BASE_DIR, "dna_warehouse_cache.json")
BOT_STATE_FILE = os.path.join(BASE_DIR, "football_bot_state.json")
BOT_CONFIG_FILE = os.path.join(BASE_DIR, "football_bot_config.json")
MODEL_AB_HISTORY_FILE = os.path.join(BASE_DIR, "model_ab_history.jsonl")
_DB_LOCK = threading.Lock()
_AB_LOG_LOCK = threading.Lock()

ESPN_LEAGUE_SLUGS = [
    "eng.1", "eng.2", "eng.3", "eng.4", "eng.5", "eng.fa", "eng.league_cup",
    "esp.1", "esp.2", "esp.copa_del_rey",
    "ita.1", "ita.2", "ita.coppa_italia",
    "ger.1", "ger.2", "ger.dfb_pokal",
    "fra.1", "fra.2", "fra.coupe_de_france", "fra.w.1",
    "ger.w.1", "eng.w.1", "esp.w.1", "ita.w.1", "mex.w.1",
    "ned.1", "ned.2", "por.1", "por.taca_de_portugal", "tur.1", "tur.2", "tur.cup", "bel.1", "sco.1",
    "gre.1", "rou.1", "pol.1", "sui.1", "aut.1", "den.1", "nor.1", "swe.1",
    "isr.1", "uae.1", "irq.1", "ksa.1",
    "jpn.1", "kor.1", "aus.1", "chn.1", "usa.1", "mex.1", "bra.1", "bra.2", "arg.1",
    "idn.1", "tha.1", "vnm.1", "uefa.champions", "uefa.europa", "uefa.europa.conf",
]
TRADING_ENV_CANDIDATES = [
    os.environ.get("TRADING_DESK_ENV_FILE", "").strip(),
    "/home/ubuntu/trading-chart-collector/.env",
]
TRADING_AUTH_CONFIG_CANDIDATES = [
    os.environ.get("TRADING_DESK_AUTH_FILE", "").strip(),
    "/home/ubuntu/trading-chart-collector/data/auth_config.json",
]
LEAGUE_DNA_SHEET_URL = "https://docs.google.com/spreadsheets/d/1Fr20w2X4xOJikNhHLT5ei9avtHzxk8ORXsOrJR_niMs/edit"

# 4 Nhóm Sở Trường League-DNA (36+ giải nội địa theo SKILL.md)
LEAGUE_DNA_GROUPS = [
    (
        "1. Sở trường Cửa Dưới & Xỉu",
        "Ưu tiên Cửa Dưới (+0.25/+0.5/+0.75) & Xỉu 2.25/2.5; chỉ đánh cửa trên khi có Siêu Kèo Lạ (Hòa >= 3.90). Mô hình: Zero-Inflated Poisson.",
        [
            "j1", "j2", "j3", "j-league", "j.league", "nhật bản", "nhat ban", "jpn-",
            "k-league", "k league", "hàn quốc", "han quoc", "kor-",
            "la liga 2", "segunda", "hạng nhì tây ban nha", "esp-la liga 2", "esp.2",
            "ligue 2", "hạng nhì pháp", "fra-ligue 2", "fra.2",
            "argentina", "liga profesional", "primera division arg", "arg-",
            "league two", "eng-league 2", "hạng tư anh",
        ],
    ),
    (
        "3. Sở trường Chủ -0.5 & Xỉu 2.25",
        "Chỉ chọn Chủ nhà -0.5 hoặc Xỉu 2.25; tuyệt đối loại bỏ kèo chấp sâu -1.0 trở lên. Mô hình: Zero-Inflated Poisson.",
        [
            "v.league", "v-league", "việt nam", "viet nam", "vđqg việt nam",
            "serie b", "bra-serie b", "ita-serie b", "hạng nhì ý", "hạng nhì brazil",
            "hy lạp", "hy lap", "greece", "gre-",
            "romania", "liga i", "rou-",
            "ba lan", "ekstraklasa", "poland", "pol-",
        ],
    ),
    (
        "4. Sở trường Tài Bàn Thắng & Tài Live",
        "Ưu tiên tuyệt đối Tài 2.5/2.75 & Tài In-Play phút 60'-90'; chờ phút 10-15' hạ kèo để nhồi Tài. Mô hình: Negative Binomial.",
        [
            "a-league", "a league", "úc", "australia", "aus-",
            "mls", "nhà nghề mỹ", "usa-",
            "bundesliga", "2. bundesliga", "đức", "duc", "ger-",
            "eerste divisie", "hạng nhì hà lan", "ned-eerste",
            "thụy sĩ", "thuy si", "switzerland", "sui-",
            "áo", "austria", "aut-",
            "đan mạch", "dan mach", "superliga", "den-",
            "na uy", "eliteserien", "nor-",
            "thụy điển", "thuy dien", "allsvenskan", "swe-",
            "national league", "eng-national",
        ],
    ),
    (
        "2. Sở trường Chủ Nhà & Cửa Trên (-0.5/-0.75)",
        "Ưu tiên Chủ nhà & Cửa trên uy tín mốc -0.5/-0.75 có PiRatings Home vượt trội & Value Edge >= +4%. Mô hình: Dixon-Coles + PiRatings.",
        [
            "premier league", "ngoại hạng anh", "ngoai hang anh", "eng-premier",
            "championship", "hạng nhất anh", "hang nhat anh", "eng-championship",
            "league one", "eng-league 1",
            "serie a", "vđqg ý", "ita-serie a", "bra-serie a", "vđqg brazil",
            "la liga", "tây ban nha", "tay ban nha", "esp-la liga",
            "eredivisie", "vđqg hà lan", "ha lan", "ned-eredivisie",
            "primeira liga", "bồ đào nha", "bo dao nha", "por-",
            "süper lig", "super lig", "thổ nhĩ kỳ", "tho nhi ky", "tur-",
            "pro league", "vđqg bỉ", "bel-",
            "ligue 1", "vđqg pháp", "fra-ligue 1",
            "premiership", "scotland", "sco-", "liga mx", "mex-",
        ],
    ),
]


_LATIN_TRANSLIT = str.maketrans({
    "đ": "d", "Đ": "D",
    "ø": "o", "Ø": "O",
    "ł": "l", "Ł": "L",
    "ı": "i", "İ": "I",
    "ß": "ss",
    "æ": "ae", "Æ": "AE",
    "œ": "oe", "Œ": "OE",
})


def _strip_accents(text):
    s = str(text or "").translate(_LATIN_TRANSLIT)
    nf = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in nf if unicodedata.category(ch) != "Mn")


def _collapse_dotted_abbr(s):
    """Gộp chữ viết tắt có dấu chấm (F.C. -> fc, S.S. -> ss, U.S. -> us, St.- -> saint )."""
    out = str(s or "")
    out = re.sub(r"\b([a-z])\.([a-z])\.(?:([a-z])\.)?", lambda m: "".join(g for g in m.groups() if g), out)
    out = re.sub(r"\bst\.[\s\-]*", "saint ", out)
    return out


# Bảng chuẩn hóa tên đội bị dịch máy từ AiScore tiếng Việt → tên gốc tiếng Anh (ESPN/Flashscore/Sofascore)
_TEAM_ALIAS_MAP = {
    "ong kinh phu nu": "RC Lens Women",
    "cau lac bo dua xe phap": "Racing Club de France",
    "lien minh phu nu berlin": "Union Berlin Women",
    "thi tran cho moi": "Newmarket Town",
    "son vuong": "Shan United",
    "uong": "Sohar SC",
    "fc canh sat kenya": "Kenya Police FC",
    "ban be thong nhat": "Friends United",
    "olympiakos": "Olympiacos",
    "cau lac bo bong da olympiakos": "Olympiacos",
    "el gaish": "El Geish",
    "el zamalek": "Zamalek",
    "ael larissa": "AE Larissa",
    "niki volou": "Niki Volos",
    "kuching fa": "Kuching City FC",
    "rasisalai": "Rasi Salai United",
    "johor darul tazim": "Johor Darul Takzim",
    "hoc vien viseu u23": "Academico Viseu U23",
    "bao hiem ethiopia": "Ethiopian Insurance",
    "the thao tuong lai": "Future Sport",
    "mustaqbal sport": "Future Sport",
    "luoi dieu khien": "Konkola Blades",
    "clb armee patriotique rwandaise": "APR FC",
    "armee patriotique rwandaise": "APR FC",
    "riyadi abbasiya": "Al-Abbassieh FC",
    "phu nu kayseri kadin": "Kayseri Kadin Women",
    "phu nu giresun sanayispor": "Giresun Sanayispor Women",
    "phu nu alajuelense": "Alajuelense Women",
    "levante las planas phu nu": "Levante Las Planas Women",
    "nu sampaio correa": "Sampaio Correa Women",
    "khu bao ton linfield": "Linfield Reserves",
    "khu bao ton dungannon swifts": "Dungannon Swifts Reserves",
    "kifisias": "Kifisia",
    "clermont foot 63": "Clermont Foot",
    "union st gilloise": "Union Saint-Gilloise",
    "hamburg sv": "Hamburger SV",
    "real sociedad ii": "Real Sociedad B",
    "sporting": "Sporting CP",
    "java united": "Malut United",
    "java united fc": "Malut United",
    "cao dang bac bangkok": "North Bangkok University FC",
    "bong da thi tran huddersfield": "Huddersfield Town",
    "cong an ho chi minh city": "Ho Chi Minh City Police",
    "thanh pho kowloon": "Kowloon City",
    "tro treu beit shemesh": "Ironi Beit Shemesh",
    "trang chu ngoi sao": "Home Stars",
    "nguoi thuy dien tat ca nguoi da den": "Swedru All Blacks",
    "the thao tre omrane": "JS Omrane",
    "giao huu": "",
}

# Bảng chuẩn hóa tên giải đấu về mã ESPN/PitchQuant thống nhất (quy tắc cụ thể đặt TRƯỚC quy tắc chung)
_LEAGUE_CANON_RULES = [
    (("championship", "hang nhat anh"), "ENG-Championship"),
    (("eng-premier league", "english premier league", "ngoai hang anh"), "ENG-Premier League"),
    (("league one", "hang nhi anh"), "ENG-League One"),
    (("league two", "hang tu anh"), "ENG-League Two"),
    (("giai bong da sieu cap u21 anh 2", "u21 anh"), "Anh - U21 Premier League 2"),
    (("giai bong da hang nhat mien nam nuoc anh", "hang nhat nam anh"), "Anh - Hạng Nhất Nam"),
    (("2. bundesliga", "ger-2. bundesliga", "hang hai duc"), "GER-2. Bundesliga"),
    (("frauen bundesliga", "nu duc"), "GER-Frauen Bundesliga"),
    (("bundesliga",), "GER-Bundesliga"),
    (("serie b", "hang nhi y"), "ITA-Serie B"),
    (("serie a", "vdqg y"), "ITA-Serie A"),
    (("rfef tay ban nha", "la liga royal spanish", "segunda rfef"), "ESP-Segunda RFEF"),
    (("spain td", "hang tu tay ban nha", "hang 4 tay ban nha"), "ESP-Tercera Division"),
    (("la liga 2", "segunda", "hang nhi tay ban nha"), "ESP-La Liga 2"),
    (("la liga",), "ESP-La Liga"),
    (("division 1 feminine", "nu phap"), "FRA-Division 1 Feminine"),
    (("coupe de france", "cup bong da phap"), "FRA-Coupe de France"),
    (("national 2 phap", "championnat national 2"), "FRA-National 2"),
    (("algeria", "alg-"), "ALG-Ligue 1"),
    (("ligue 2", "hang nhi phap"), "FRA-Ligue 2"),
    (("ligue 1", "vdqg phap"), "FRA-Ligue 1"),
    (("thuy si", "swiss super league", "sui-"), "SUI-Super League"),
    (("j-league", "j.league", "j1", "vdqg nhat ban", "quoc gia nhat ban"), "JPN-J1 League"),
    (("k-league", "k league", "han quoc"), "KOR-K League 1"),
    (("hang nhat quoc gia viet nam", "hang nhat qg viet nam", "giai hang nhat viet nam"), "VNM-V.League 2"),
    (("v.league", "v-league", "quoc gia viet nam", "vdqg viet nam"), "VNM-V.League 1"),
    (("tho nhi ky", "super lig", "süper lig", "tur-"), "TUR-Super Lig"),
    (("scotland", "scottish", "sco-"), "SCO-Premiership"),
    (("a-league", "quoc gia uc", "aus-"), "AUS-A-League"),
    (("sieu giai dau hy lap 2", "hy lap 2", "super league 2"), "GRE-Super League 2"),
    (("hy lap", "greece", "gre-"), "GRE-Super League"),
    (("liga 2 indonesia", "idn-liga 2"), "IDN-Liga 2"),
    (("liga 1 indonesia", "idn-"), "IDN-Liga 1"),
    (("romania", "rou-"), "ROU-Liga 1"),
    (("na uy", "eliteserien", "nor-"), "NOR-Eliteserien"),
    (("hang nhat a rap xe ut", "ksa-division 1"), "KSA-Division 1"),
    (("a rap xe ut", "a-rap xe-ut", "ksa-"), "KSA-Pro League"),
    (("hang nhi israel",), "ISR-Liga Leumit"),
    (("hang ba israel", "liga alef"), "ISR-Liga Alef"),
    (("hang c israel",), "ISR-Liga Bet"),
    (("hang hai uae",), "UAE-Division 1"),
    (("giai bong da vo dich wales", "cao cap wales"), "WAL-Cymru Premier"),
    (("du bi bac ireland",), "NIR-Reserve League"),
    (("campionato primavera 2",), "ITA-Primavera 2"),
    (("giai hang 2 ai cap",), "Ai Cập - Hạng 2"),
    (("giai ngoai hang ai cap",), "Ai Cập - Ngoại hạng"),
    (("giai bong da vo dich quoc gia bo dao nha", "giai vdqg bo dao nha", "primeira liga"), "Bồ Đào Nha - Primeira Liga"),
    (("giai hang hai bo dao nha", "hang hai bo dao nha", "hang nhi bo dao nha"), "Bồ Đào Nha - Hạng 2"),
    (("u23 bo dao nha",), "Bồ Đào Nha - U23"),
    (("giai bong da nu cao cap mexico",), "Mexico - Liga MX Nữ"),
    (("sieu giai dau bong da nu bi", "bong da nu bi"), "Bỉ - VĐQG Nữ"),
    (("giai vdqg kuwait", "vdqg kuwait"), "Kuwait - VĐQG"),
    (("giai bong da hang nhat angola", "giai hang nhat angola"), "Angola - Hạng Nhất"),
    (("giai vo dich malaysia",), "Malaysia - Super League"),
]

_CANON_LEAGUE_TARGETS = {canon for _, canon in _LEAGUE_CANON_RULES}

SYNCED_JOURNAL_LEDGER_FILE = os.path.join(BASE_DIR, "synced_journal_keys.json")


def canonicalize_team_name(raw_name):
    s = str(raw_name or "").strip()
    if not s:
        return ""
    low = _strip_accents(s).lower().strip()
    low_clean = re.sub(r"[^a-z0-9\s]", " ", low)
    low_clean = " ".join(low_clean.split())
    if low_clean in _TEAM_ALIAS_MAP and _TEAM_ALIAS_MAP[low_clean]:
        return _TEAM_ALIAS_MAP[low_clean]
    # Bỏ tiền tố "Câu lạc bộ bóng đá X" -> "X"
    m_clb = re.match(r"^(?:cau lac bo bong da|cau lac bo)\s+(.+)$", low_clean)
    if m_clb:
        orig_tail = re.sub(r"^(?:[Cc]âu lạc bộ bóng đá|[Cc]âu lạc bộ|CLB)\s+", "", s).strip()
        if orig_tail:
            s = orig_tail
            low_clean = " ".join(re.sub(r"[^a-z0-9\s]", " ", _strip_accents(s).lower()).split())
            if low_clean in _TEAM_ALIAS_MAP and _TEAM_ALIAS_MAP[low_clean]:
                return _TEAM_ALIAS_MAP[low_clean]
    # Sửa các cụm dịch máy phổ biến: "Đội dự bị X", "Khu bảo tồn X" -> "X Reserves"
    m_res = re.match(r"^(?:doi du bi|khu bao ton)\s+(.+)$", low_clean)
    if m_res:
        orig_tail = re.sub(r"^(?:Đội dự bị|đội dự bị|Khu bảo tồn|khu bảo tồn)\s+", "", s).strip()
        if orig_tail:
            return f"{orig_tail} Reserves"
    # Sửa "phụ nữ X" / "nữ X" -> "X Women"
    m_w_pre = re.match(r"^(?:phụ nữ|phu nu|nữ|nu)\s+(.+)$", s, flags=re.I)
    if m_w_pre and len(m_w_pre.group(1).strip()) >= 3:
        return f"{m_w_pre.group(1).strip()} Women"
    # Sửa "X phụ nữ" / "X nữ" -> "X Women"
    m_w = re.match(r"^(.+?)\s+(?:phụ nữ|phu nu|nữ|nu)$", s, flags=re.I)
    if m_w and len(m_w.group(1).strip()) >= 3:
        return f"{m_w.group(1).strip()} Women"
    return s


def canonicalize_league_name(raw_league):
    s = str(raw_league or "").strip()
    if not s:
        return "UNKNOWN"
    # Cắt hậu tố vòng đấu / giai đoạn (VD: " - Vòng 17", " - Round 12", " - League", " - Apertura Semifinals")
    s_clean = re.sub(
        r"\s*[-–]\s*(?:vòng\s*\d+|round\s*\d+|league|apertura\b.*|clausura\b.*)$",
        "",
        s,
        flags=re.I,
    ).strip() or s
    if s_clean in _CANON_LEAGUE_TARGETS:
        return s_clean
    low = s_clean.lower()
    low_ascii = _strip_accents(low)
    for kws, canon in _LEAGUE_CANON_RULES:
        for kw in kws:
            kw_ascii = _strip_accents(kw.lower())
            if kw in low or kw_ascii in low_ascii:
                return canon
    return s_clean


def build_match_key(match_date, home_team, away_team, market_type=""):
    dt = str(match_date or "")[:10]
    nh = normalize_team_name(canonicalize_team_name(home_team))
    na = normalize_team_name(canonicalize_team_name(away_team))
    mt = re.sub(r"[^a-z0-9]+", "", str(market_type or "").lower())
    return f"{dt}|{nh}|{na}|{mt}" if mt else f"{dt}|{nh}|{na}"


def _parse_corner_parts(corners_str):
    s = str(corners_str or "").strip()
    m = re.match(r"^(\d{1,2})\s*[-:]\s*(\d{1,2})$", s)
    if m:
        ch, ca = int(m.group(1)), int(m.group(2))
        return ch, ca, ch + ca
    if s.isdigit():
        return "", "", int(s)
    return "", "", ""


def build_journal_row(pred, res_obj, outcome, pnl_u, now_str):
    """Tạo dòng chuẩn hóa tách riêng schema (Diem_Tin_Cay, Edge_%, RPS_Brier, Tong_Goc_H, Tong_Goc_A, Pred_ID, Match_Key)."""
    lg_canon = canonicalize_league_name(pred.get("giai_dau") or "")
    h_canon = canonicalize_team_name(pred.get("home_team") or "")
    a_canon = canonicalize_team_name(pred.get("away_team") or "")
    tran_canon = f"{h_canon} vs {a_canon}" if (h_canon and a_canon) else str(pred.get("tran_dau") or "")
    mkt = _classify_market_type(pred.get("keo_chinh"))
    ch, ca, ctot = _parse_corner_parts(res_obj.get("corners_ft", ""))
    pid = pred.get("pred_id") or ""
    mkey = build_match_key(pred.get("match_date", ""), h_canon, a_canon, mkt)
    return {
        "Pred_ID": pid,
        "Match_Key": mkey,
        "Thoi_Gian_Cham_VN": now_str,
        "Ngay_Da_VN": pred.get("match_date", ""),
        "Giai_Dau": lg_canon,
        "Tran_Dau": tran_canon,
        "Keo_Khuyen_Nghi": pred.get("keo_chinh", ""),
        "Loai_Keo": mkt,
        "Diem_Tin_Cay": round(float(pred.get("diem_tin_cay") or 0.0), 1),
        "Edge_%": round(float(pred.get("value_edge_pct") or 0.0), 2),
        "Xac_Suat_%": "",
        "RPS_Brier": "",
        "Ty_So_HT": res_obj.get("score_ht", ""),
        "Ty_So_FT": res_obj.get("score_ft", ""),
        "Tong_Goc_H": ch,
        "Tong_Goc_A": ca,
        "Tong_Goc": ctot,
        "Ket_Qua": outcome,
        "PnL_Units": round(float(pnl_u or 0.0), 2),
        "Nguon_Du_Lieu": "AiScore+Bot",
    }


def _load_synced_journal_keys():
    try:
        if os.path.exists(SYNCED_JOURNAL_LEDGER_FILE):
            d = json.load(open(SYNCED_JOURNAL_LEDGER_FILE, "r", encoding="utf-8"))
            if isinstance(d, dict):
                return set(d.get("keys") or [])
    except Exception:
        pass
    return set()


def _save_synced_journal_keys(keys_set):
    try:
        with open(SYNCED_JOURNAL_LEDGER_FILE, "w", encoding="utf-8") as f:
            json.dump({"updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "keys": sorted(keys_set)[-2000:]}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


_TEAM_STOPWORDS = {
    "clb", "fc", "cf", "ac", "sc", "fk", "sk", "nk", "bk", "cd", "ud", "sd",
    "rc", "us", "as", "ss", "afc", "cfc", "rfc", "sfc", "club", "de", "la",
    "the", "ksv", "vfb", "vfl", "tsv", "fsv", "tsg", "bsc", "sv",
    "jk", "bc", "osc", "spvgg", "sg", "cp", "ogc", "rcd", "kv", "krc", "rsc",
    "gnk", "hnk", "pfk", "pfc", "el", "al",
}


def normalize_team_name(name):
    s = _collapse_dotted_abbr(_strip_accents(name).lower().strip())
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    # Chuẩn hóa hậu tố "nu" / "phu nu" -> "women" để Arsenal Nữ === Arsenal Women
    s = re.sub(r"\bphu\s+nu\b", "women", s)
    tokens = []
    for t in s.split():
        if t in _TEAM_STOPWORDS:
            continue
        if t in ("nu", "woman"):
            t = "women"
        tokens.append(t)
    return " ".join(tokens).strip()


def classify_league_dna(league_name):
    low = str(league_name or "").lower().strip()
    low_ascii = _strip_accents(low)
    if any(k in low or k in low_ascii for k in ("giao hữu", "giao huu", "friendly", "friendlies")):
        return {
            "group": "0. Giao Hữu (CẤM Pre-Match)",
            "group_id": 0,
            "rule": "Loại bỏ kèo chấp/Tài Xỉu Pre-match ở giao hữu; chỉ quan sát hoặc bỏ qua (NO-BET).",
        }
    if any(k in low or k in low_ascii for k in ("cúp", "cup", "pokal", "coppa", "copa", "trophy", "fa cup", "efl")):
        return {
            "group": "5. Giải Cúp (Cấp 3 — Chú ý xoay tua)",
            "group_id": 5,
            "rule": "Giải Cúp dễ xoay tua đội hình & bẫy lượt về. Cần kiểm tra đội hình chính thức 45-60' trước trận hoặc chờ In-Play.",
        }
    for idx_g, (g_name, g_rule, keywords) in enumerate(LEAGUE_DNA_GROUPS):
        for kw in keywords:
            if kw in low or kw in low_ascii:
                gid = int(g_name.split(".", 1)[0])
                return {"group": g_name, "group_id": gid, "rule": g_rule}
    return {
        "group": "6. Giải khác (Lọc kỹ Value Edge & ADN)",
        "group_id": 6,
        "rule": "Áp dụng đối chiếu 3 lớp, Đồng Thuận Hai Chiều & ưu tiên kèo có Value Edge dương rõ ràng.",
    }


def _parse_env_file(path):
    out = {}
    if not path or not os.path.exists(path):
        return out
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k:
                    out[k] = v
    except OSError:
        pass
    return out


def _load_trading_desk_users_raw():
    """Đọc toàn bộ user đã duyệt từ auth_config.json của Trading Desk để quản lý phân quyền nhận tin Bóng Đá."""
    out = []
    seen = set()
    for path in TRADING_AUTH_CONFIG_CANDIDATES:
        if not path or not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                data = json.load(f)
        except Exception:
            continue
        raw_users = data.get("users") or []
        items = raw_users.values() if isinstance(raw_users, dict) else raw_users
        for u in items:
            if not isinstance(u, dict):
                continue
            if u.get("is_primary"):
                continue
            if str(u.get("status", "approved")).strip().lower() != "approved":
                continue
            if not u.get("active", True):
                continue
            cid = str(u.get("telegram_chat_id") or "").strip()
            if not cid or cid in seen or not re.match(r"^-?\d{5,20}$", cid):
                continue
            seen.add(cid)
            out.append({
                "username": str(u.get("username") or cid).strip(),
                "note": str(u.get("note") or "").strip(),
                "chat_id": cid,
                "trading_enabled": bool(u.get("telegram_enabled", False)),
            })
        if out:
            break
    return out


def _load_trading_desk_subscriber_chat_ids(exclude_chat_id=""):
    """Đọc danh sách Telegram Chat ID đã duyệt & bật thông báo từ data/auth_config.json của Trading Desk."""
    ex = str(exclude_chat_id or "").strip()
    return [
        u["chat_id"]
        for u in _load_trading_desk_users_raw()
        if u["trading_enabled"] and u["chat_id"] != ex
    ]


def get_telegram_recipients_overview():
    """Trả về danh sách đầy đủ tài khoản (Admin + Trading Desk + ID bóng đá riêng) kèm trạng thái nhận mảng Bóng Đá / Trading."""
    cfg_raw = resolve_telegram_config()
    bot_cfg = load_bot_config()
    perm_map = bot_cfg.get("telegram_recipients") or {}
    custom_ids = bot_cfg.get("football_extra_chat_ids") or []
    admin_cid = str(cfg_raw.get("chat_id") or "").strip()

    rows = []
    seen = set()
    if admin_cid:
        seen.add(admin_cid)
        rows.append({
            "username": "Admin chính",
            "note": "Chủ sở hữu",
            "chat_id": admin_cid,
            "trading_enabled": True,
            "football_enabled": bool(perm_map.get(admin_cid, True)),
            "source": "admin",
        })
    for u in _load_trading_desk_users_raw():
        cid = u["chat_id"]
        if cid in seen:
            continue
        seen.add(cid)
        rows.append({
            "username": u["username"],
            "note": u["note"],
            "chat_id": cid,
            "trading_enabled": u["trading_enabled"],
            "football_enabled": bool(perm_map.get(cid, True)),
            "source": "trading_desk",
        })
    for entry in custom_ids:
        if isinstance(entry, dict):
            cid = str(entry.get("chat_id") or "").strip()
            lbl = str(entry.get("label") or f"Khách {cid[-4:]}").strip()
        else:
            cid = str(entry or "").strip()
            lbl = f"Khách {cid[-4:]}"
        if not cid or cid in seen or not re.match(r"^-?\d{5,20}$", cid):
            continue
        seen.add(cid)
        rows.append({
            "username": lbl,
            "note": "Chỉ nhận Bóng Đá",
            "chat_id": cid,
            "trading_enabled": False,
            "football_enabled": bool(perm_map.get(cid, True)),
            "source": "football_only",
        })
    return rows


def resolve_telegram_config():
    """Tự động lấy TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID và danh sách subscriber được phân quyền nhận tin Bóng Đá."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    allowed = os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "").strip()
    source = "env"

    if not token or not chat_id:
        for cand in TRADING_ENV_CANDIDATES:
            if cand and os.path.exists(cand):
                parsed = _parse_env_file(cand)
                if not token and parsed.get("TELEGRAM_BOT_TOKEN"):
                    token = parsed["TELEGRAM_BOT_TOKEN"]
                    source = f"trading-desk ({os.path.basename(cand)})"
                if not chat_id and parsed.get("TELEGRAM_CHAT_ID"):
                    chat_id = parsed["TELEGRAM_CHAT_ID"]
                if not allowed and parsed.get("TELEGRAM_ALLOWED_CHAT_IDS"):
                    allowed = parsed["TELEGRAM_ALLOWED_CHAT_IDS"]
                if token and chat_id:
                    break

    bot_cfg = load_bot_config()
    perm_map = bot_cfg.get("telegram_recipients") or {}
    custom_ids = bot_cfg.get("football_extra_chat_ids") or []

    extra_ids = []
    if allowed:
        for cid in re.split(r"[,;\s]+", allowed):
            cid = cid.strip()
            if cid and cid != chat_id and cid not in extra_ids and perm_map.get(cid, True):
                extra_ids.append(cid)
    for u in _load_trading_desk_users_raw():
        cid = u["chat_id"]
        if cid != chat_id and cid not in extra_ids and perm_map.get(cid, True):
            extra_ids.append(cid)
    for entry in custom_ids:
        cid = str((entry.get("chat_id") if isinstance(entry, dict) else entry) or "").strip()
        if cid and re.match(r"^-?\d{5,20}$", cid) and cid != chat_id and cid not in extra_ids and perm_map.get(cid, True):
            extra_ids.append(cid)

    admin_enabled = bool(perm_map.get(chat_id, True)) if chat_id else False
    return {
        "configured": bool(token and chat_id),
        "bot_token": token,
        "chat_id": chat_id,
        "admin_enabled": admin_enabled,
        "extra_chat_ids": extra_ids,
        "masked_token": ldp.mask_secret(token),
        "source": source if (token and chat_id) else "chưa cấu hình",
    }


def _send_telegram_single(token, chat_id, html_text, timeout=20):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": html_text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    resp = requests.post(url, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API error: {data}")
    return data


def _split_telegram_chunks(text, limit=3850):
    if len(text) <= limit:
        return [text]
    chunks = []
    cur = []
    cur_len = 0
    for block in text.split("\n\n"):
        add_len = len(block) + (2 if cur else 0)
        if cur and cur_len + add_len > limit:
            chunks.append("\n\n".join(cur))
            cur = [block]
            cur_len = len(block)
        else:
            cur.append(block)
            cur_len += add_len
    if cur:
        chunks.append("\n\n".join(cur))
    return chunks


def send_telegram_html(html_text, broadcast=True):
    """Gửi tin nhắn HTML lên Admin + toàn bộ tài khoản đã duyệt & bật Telegram trên Trading Desk 24/7 (không chạy poller)."""
    cfg = resolve_telegram_config()
    if not cfg["configured"]:
        raise RuntimeError("Chưa tìm thấy TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (kiểm tra .env của trading-desk).")
    chunks = _split_telegram_chunks(html_text)
    sent_targets = []
    if cfg.get("admin_enabled", True) and cfg.get("chat_id"):
        sent_targets.append(cfg["chat_id"])
    if broadcast:
        sent_targets.extend(cfg.get("extra_chat_ids") or [])
    if not sent_targets:
        return {"ok": True, "targets": 0, "total_targets": 0, "messages_sent": 0}
    sent_count = 0
    ok_targets = 0
    failed = {}
    for cid in sent_targets:
        cid_ok = True
        for ch in chunks:
            try:
                _send_telegram_single(cfg["bot_token"], cid, ch)
                sent_count += 1
            except Exception as ex:
                cid_ok = False
                failed[str(cid)] = str(ex)[:120]
                break
            if len(chunks) > 1:
                time.sleep(0.35)
        if cid_ok:
            ok_targets += 1
    if ok_targets == 0:
        raise RuntimeError(f"Gửi Telegram thất bại tới toàn bộ {len(sent_targets)} chat: {failed}")
    res = {"ok": True, "targets": ok_targets, "total_targets": len(sent_targets), "messages_sent": sent_count}
    if failed:
        res["failed"] = failed
    return res


def load_dna_cache():
    if os.path.exists(DNA_CACHE_FILE):
        try:
            with open(DNA_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {
        "updated_at": "",
        "dna_curated": [],
        "dna_auto": [],
        "golden_rules": [],
        "fair_odds_sections": {},
        "recent_journal": [],
        "stats": {},
    }


def save_dna_cache(data):
    with open(DNA_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_bot_state():
    if os.path.exists(BOT_STATE_FILE):
        try:
            with open(BOT_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {
        "updated_at": "",
        "source": "",
        "summary": "",
        "picks": [],
        "skipped": [],
        "report_text": "",
        "telegram_html": "",
        "last_telegram_at": "",
        "last_telegram_status": "",
        "sent_keys": {},
        "kelly_scale": 0.50,
        "drawdown_note": "",
        "engine": "",
    }


def save_bot_state(state):
    with open(BOT_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def append_model_ab_snapshot(state, res=None):
    """Ghi nối tiếp lịch sử dự đoán từng mô hình vào model_ab_history.jsonl (không bao giờ ghi đè)."""
    try:
        st = state or {}
        rs = res or {}
        picks_compact = [
            {
                "tran_dau": p.get("tran_dau", ""),
                "giai_dau": p.get("giai_dau", ""),
                "keo_chinh": p.get("keo_chinh", ""),
                "ty_le_odds": p.get("ty_le_odds", ""),
                "diem_tin_cay": p.get("diem_tin_cay", 0),
                "value_edge_pct": p.get("value_edge_pct", 0),
                "action": p.get("action", ""),
                "model_used": p.get("model_used", ""),
                "thinking_level": p.get("thinking_level", ""),
                "canh_bao_bay": str(p.get("canh_bao_bay") or "")[:300],
            }
            for p in (st.get("picks") or [])
        ]
        skipped_compact = [
            {
                "tran_dau": s.get("tran_dau", ""),
                "ly_do": str(s.get("ly_do") or "")[:400],
            }
            for s in (st.get("skipped") or [])
        ]
        rec = {
            "ts_vn": st.get("updated_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": st.get("source") or "",
            "engine": st.get("engine") or rs.get("engine") or "",
            "model_used": rs.get("model_used") or (picks_compact[0]["model_used"] if picks_compact else ""),
            "thinking_level": rs.get("thinking_level") or (picks_compact[0]["thinking_level"] if picks_compact else ""),
            "candidates_count": int(st.get("candidates_count") or 0),
            "summary": str(st.get("summary") or "")[:500],
            "picks": picks_compact,
            "skipped": skipped_compact,
        }
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with _AB_LOG_LOCK:
            if os.path.exists(MODEL_AB_HISTORY_FILE) and os.path.getsize(MODEL_AB_HISTORY_FILE) > 5 * 1024 * 1024:
                with open(MODEL_AB_HISTORY_FILE, "r", encoding="utf-8", errors="ignore") as rf:
                    tail_lines = rf.readlines()[-1000:]
                with open(MODEL_AB_HISTORY_FILE, "w", encoding="utf-8") as wf:
                    wf.writelines(tail_lines)
            with open(MODEL_AB_HISTORY_FILE, "a", encoding="utf-8") as af:
                af.write(line)
    except Exception:
        pass


def prune_finished_bot_picks(state, finished_after_kickoff_min=125, now_vn=None):
    """Tự động ẩn/xóa các trận đã kết thúc khỏi danh sách thẻ kèo hiển thị (không đụng sent_keys hay SQLite)."""
    from datetime import timedelta, timezone

    out = dict(state or {})
    orig_picks = list(out.get("picks") or [])
    if not orig_picks:
        return out

    if now_vn is None:
        now_dt = datetime.now(timezone(timedelta(hours=7))).replace(tzinfo=None)
    elif isinstance(now_vn, datetime):
        now_dt = now_vn.replace(tzinfo=None)
    else:
        now_dt = datetime.strptime(str(now_vn)[:19], "%Y-%m-%d %H:%M:%S")

    ref_dt = now_dt
    upd_raw = str(out.get("updated_at") or "").strip()
    if upd_raw:
        try:
            ref_dt = datetime.strptime(upd_raw[:19], "%Y-%m-%d %H:%M:%S")
        except Exception:
            ref_dt = now_dt

    graded_pairs = set()
    try:
        min_date = (now_dt - timedelta(days=2)).strftime("%Y-%m-%d")
        conn = _get_db_conn()
        try:
            rows = conn.execute(
                "SELECT home_team, away_team FROM bot_predictions "
                "WHERE match_date >= ? AND status IN ('WIN','HALF_WIN','LOSS','HALF_LOSS','PUSH','VOID')",
                (min_date,),
            ).fetchall()
        finally:
            conn.close()
        for h, a in rows:
            nh = normalize_team_name(h or "")
            na = normalize_team_name(a or "")
            if nh and na:
                graded_pairs.add((nh, na))
                graded_pairs.add((na, nh))
    except Exception:
        pass

    kept = []
    for p in orig_picks:
        td = str(p.get("tran_dau") or "").strip()
        if " vs " in td.lower():
            parts = re.split(r"\s+vs\s+", td, maxsplit=1, flags=re.I)
            if len(parts) == 2:
                nh = normalize_team_name(parts[0])
                na = normalize_team_name(parts[1])
                if nh and na and (nh, na) in graded_pairs:
                    continue

        gd = str(p.get("gio_da") or "").strip()
        is_finished = False
        m_full = re.search(r"(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})", gd)
        m_hhmm = re.search(r"(\d{1,2}):(\d{2})", gd)
        m_live = re.search(r"(\d{1,3})\s*(?:\+\d+)?\s*'", gd)
        if m_full:
            try:
                ko_dt = datetime.strptime(
                    f"{m_full.group(1)} {int(m_full.group(2)):02d}:{int(m_full.group(3)):02d}",
                    "%Y-%m-%d %H:%M",
                )
                if now_dt >= ko_dt + timedelta(minutes=finished_after_kickoff_min):
                    is_finished = True
            except Exception:
                pass
        elif m_hhmm:
            ko_dt = ref_dt.replace(
                hour=int(m_hhmm.group(1)) % 24,
                minute=int(m_hhmm.group(2)) % 60,
                second=0,
                microsecond=0,
            )
            if ko_dt < ref_dt - timedelta(hours=6):
                ko_dt += timedelta(days=1)
            elif ko_dt > ref_dt + timedelta(hours=18):
                ko_dt -= timedelta(days=1)
            if now_dt >= ko_dt + timedelta(minutes=finished_after_kickoff_min):
                is_finished = True
        elif gd.upper() == "HT" or m_live:
            live_min = 45 if gd.upper() == "HT" else int(m_live.group(1))
            elapsed_min = max(0.0, (now_dt - ref_dt).total_seconds() / 60.0)
            if live_min + elapsed_min >= 120.0:
                is_finished = True
        else:
            if (now_dt - ref_dt) >= timedelta(hours=4):
                is_finished = True

        if not is_finished:
            kept.append(p)

    out["picks"] = kept
    if not kept:
        out["summary"] = ""
        out["skipped"] = []
    return out


ALLOWED_KEY_TIERS = ("free", "paid", "paid_unlimited")
ALLOWED_PAID_MODELS = (
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-helium",
)
ALLOWED_FREE_MODELS = (
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
)


def _normalize_model_selection(raw_tier, raw_model):
    """Chuẩn hóa cặp (primary_key_tier, primary_model) với tương thích ngược cho config cũ."""
    t = str(raw_tier or "").strip().lower()
    m = str(raw_model or "").strip().lower()

    if not t:
        if m == "gemini-helium-unlimited":
            return "paid_unlimited", "gemini-helium"
        if m == "gemini-helium":
            return "paid", "gemini-helium"
        if m in ALLOWED_FREE_MODELS:
            return "free", m
        return "paid", "gemini-helium"

    if m == "gemini-helium-unlimited":
        m = "gemini-helium"
        if t != "free":
            t = "paid_unlimited"

    if t not in ALLOWED_KEY_TIERS:
        t = "paid"

    if t == "free":
        if m in ALLOWED_FREE_MODELS:
            return "free", m
        return "free", "gemini-3.5-flash"

    # t in ("paid", "paid_unlimited")
    if m in ALLOWED_PAID_MODELS:
        return t, m
    if "3.5" in m:
        return t, "gemini-3.5-flash"
    return t, "gemini-helium"


def load_bot_config():
    default = {
        "auto_enabled": False,
        "interval_min": 60,
        "auto_after_scan": True,
        "auto_send_telegram": True,
        "min_score_telegram": 8.0,
        "min_score_ah_telegram": 8.5,
        "min_score_live_telegram": 7.6,
        "default_source": "combined",
        "auto_prematch_45m": True,
        "prematch_window_min": 35,
        "prematch_interval_min": 10,
        "auto_grade_hours": 3,
        "primary_key_tier": "",
        "primary_model": "gemini-helium",
        "fallback_model": "auto",
        "night_helium_override_date": "",
        "skip_scanned_in_prematch": True,
    }
    if os.path.exists(BOT_CONFIG_FILE):
        try:
            with open(BOT_CONFIG_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
                if isinstance(d, dict):
                    default.update(d)
        except Exception:
            pass
    tier, pm = _normalize_model_selection(default.get("primary_key_tier"), default.get("primary_model"))
    default["primary_key_tier"] = tier
    default["primary_model"] = pm
    fb = str(default.get("fallback_model") or "auto").strip().lower()
    if fb == "free_then_helium":
        fb = "free_then_paid"
    allowed_fb = ("auto", "free_then_paid", "gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
    default["fallback_model"] = fb if fb in allowed_fb else "auto"
    default["skip_scanned_in_prematch"] = bool(default.get("skip_scanned_in_prematch", True))
    return default


def list_recent_predicted_match_names(days_back=1):
    """Trả về danh sách tên các trận đã được Bot chốt/dự đoán trong N ngày gần đây (loại trừ VOID) để tùy chọn bỏ qua khi auto quét 45p."""
    init_dna_db()
    vn_now = datetime.now(timezone(timedelta(hours=7))).replace(tzinfo=None)
    min_date = (vn_now - timedelta(days=max(0, int(days_back)))).strftime("%Y-%m-%d")
    out = set()
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            rows = conn.execute(
                "SELECT DISTINCT tran_dau, home_team, away_team FROM bot_predictions WHERE match_date >= ? AND COALESCE(status,'') != 'VOID'",
                (min_date,),
            ).fetchall()
            for r in rows:
                td = str(r["tran_dau"] or "").strip()
                if td:
                    out.add(td)
                h = str(r["home_team"] or "").strip()
                a = str(r["away_team"] or "").strip()
                if h and a:
                    out.add(f"{h} vs {a}")
        finally:
            conn.close()
    return sorted(out)


def save_bot_config(cfg):
    cur = load_bot_config()
    cur.update(cfg or {})
    with open(BOT_CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=2)
    return cur


def _parse_fair_odds_sections(raw_2d):
    """Tách các khối [SECTION:...] trong tab Fair_Odds_Python thành dict {section_id: [row_dicts]}."""
    sections = {}
    cur_sec = "FAIR_ODDS"
    headers = None
    for row in (raw_2d or []):
        if not isinstance(row, list):
            continue
        vals = [str(c if c is not None else "").strip() for c in row]
        if not any(vals):
            continue
        first = vals[0]
        m = re.match(r"\[SECTION:([A-Z0-9_]+)\]", first)
        if m:
            cur_sec = m.group(1)
            headers = None
            sections.setdefault(cur_sec, [])
            continue
        if headers is None:
            headers = [h if h else f"Col_{i}" for i, h in enumerate(vals)]
            sections.setdefault(cur_sec, [])
            continue
        obj = {}
        for i, h in enumerate(headers):
            obj[h] = vals[i] if i < len(vals) else ""
        if any(obj.values()):
            sections[cur_sec].append(obj)
    return sections


def _compute_drawdown_kelly(recent_journal):
    """Kiểm tra chuỗi lợi nhuận gần nhất trong Nhật Ký Đã Chấm Điểm để áp dụng Drawdown Scaling (0.50x -> 0.25x)."""
    cum_vals = []
    pending_matches = set()
    for r in (recent_journal or []):
        res_col = str(r.get("Kết Quả Kèo") or "").strip().upper()
        match_col = str(r.get("Trận Đấu") or "").strip()
        if "CHỜ" in res_col and match_col:
            pending_matches.add(match_col.lower())
        raw_cum = str(r.get("Lợi Nhuận Lũy Kế (u)") or "").replace("u", "").replace("+", "").replace(",", ".").strip()
        m = re.search(r"-?\d+(?:\.\d+)?", raw_cum)
        if m:
            cum_vals.append(float(m.group(0)))
    if len(cum_vals) >= 3:
        peak = max(cum_vals)
        latest = cum_vals[-1]
        dd = peak - latest
        if dd >= 5.0:
            return 0.25, f"Drawdown Scaling KÍCH HOẠT (-{dd:.2f}u từ đỉnh {peak:.2f}u → hạ Kelly còn 0.25x)", pending_matches
        return 0.50, f"Đường vốn ổn định (hiện tại {latest:+.2f}u, đỉnh gần nhất {peak:+.2f}u → Kelly 0.50x)", pending_matches
    return 0.50, "Chưa đủ chuỗi lũy kế gần đây → dùng chuẩn Kelly 0.50x (an toàn 0.25x-0.50x)", pending_matches


def _load_db_golden_rules():
    """Đọc toàn bộ Quy Tắc Vàng trực tiếp từ bảng SQLite `golden_rules` cục bộ trên VPS."""
    if not os.path.exists(DNA_DB_FILE):
        return []
    init_dna_db()
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            rows = conn.execute(
                "SELECT stt, topic, sample_match, phenomenon, root_cause FROM golden_rules ORDER BY CAST(stt AS INTEGER) ASC, stt ASC"
            ).fetchall()
            return [
                {
                    "STT": str(r["stt"] or "").strip(),
                    "Chủ Đề Chiến Thuật": str(r["topic"] or "").strip(),
                    "Trận Mẫu": str(r["sample_match"] or "").strip(),
                    "Hiện Tượng": str(r["phenomenon"] or "").strip(),
                    "Nguyên Nhân Cốt Lõi": str(r["root_cause"] or "").strip(),
                }
                for r in rows
            ]
        finally:
            conn.close()


def _compute_drawdown_kelly_from_db(fallback_journal=None):
    """Tính Drawdown Scaling (0.50x -> 0.25x) trực tiếp từ lịch sử `bot_predictions` trong SQLite cục bộ."""
    try:
        if os.path.exists(DNA_DB_FILE):
            init_dna_db()
            with _DB_LOCK:
                conn = _get_db_conn()
                try:
                    rows = conn.execute(
                        """SELECT tran_dau, status, COALESCE(pnl_units, 0.0) AS pnl
                           FROM bot_predictions
                           WHERE UPPER(COALESCE(action, 'BET')) = 'BET'
                             AND status IN ('WIN', 'HALF_WIN', 'LOSS', 'HALF_LOSS', 'PUSH')
                           ORDER BY COALESCE(NULLIF(graded_at, ''), created_at) ASC, pred_id ASC"""
                    ).fetchall()
                    pend_rows = conn.execute(
                        "SELECT tran_dau FROM bot_predictions WHERE status IN ('PENDING', 'WATCH_LIVE')"
                    ).fetchall()
                finally:
                    conn.close()
            if len(rows) >= 3:
                cum = 0.0
                cum_vals = []
                for r in rows:
                    cum += float(r["pnl"] or 0.0)
                    cum_vals.append(cum)
                pending_matches = {str(pr["tran_dau"] or "").strip().lower() for pr in pend_rows if pr["tran_dau"]}
                peak = max(cum_vals)
                latest = cum_vals[-1]
                dd = peak - latest
                if dd >= 5.0:
                    return 0.25, f"Drawdown Scaling KÍCH HOẠT (-{dd:.2f}u từ đỉnh {peak:+.2f}u → hạ Kelly còn 0.25x) [SQLite]", pending_matches
                return 0.50, f"Đường vốn ổn định (hiện tại {latest:+.2f}u, đỉnh gần nhất {peak:+.2f}u → Kelly 0.50x) [SQLite]", pending_matches
    except Exception:
        pass
    return _compute_drawdown_kelly(fallback_journal or [])


def sync_dna_warehouse(webapp_url=""):
    """Gọi Apps Script `mode=read_bundle` để lấy toàn bộ kho ADN đội bóng, 38 Quy Tắc Vàng & Fair_Odds_Python."""
    url = ldp.resolve_webapp_url(webapp_url)
    if not url:
        raise RuntimeError("Chưa lưu WEBAPP_URL để đọc Google Sheet League-DNA Tracker.")

    data = None
    try:
        r = requests.post(url, json={"mode": "read_bundle"}, timeout=60)
        r.raise_for_status()
        data = r.json()
    except Exception:
        r2 = requests.get(url, params={"mode": "read_bundle"}, timeout=60)
        r2.raise_for_status()
        data = r2.json()

    if not isinstance(data, dict) or not data.get("ok"):
        raise RuntimeError(
            "Apps Script chưa hỗ trợ mode=read_bundle hoặc trả về lỗi: "
            + str(data)[:220]
        )

    sheets = data.get("sheets") or {}
    dna_curated = sheets.get("dna_curated") or []
    dna_auto = sheets.get("dna_auto") or []
    golden_rules = sheets.get("golden_rules") or []
    fair_odds_sections = _parse_fair_odds_sections(sheets.get("fair_odds_raw") or [])
    recent_journal = sheets.get("recent_journal") or []
    kelly_scale, dd_note, _ = _compute_drawdown_kelly(recent_journal)

    warehouse = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dna_curated": dna_curated,
        "dna_auto": dna_auto,
        "golden_rules": golden_rules,
        "fair_odds_sections": fair_odds_sections,
        "recent_journal": recent_journal,
        "stats": {
            "curated_teams": len(dna_curated),
            "auto_teams": len(dna_auto),
            "golden_rules": len(golden_rules),
            "fair_odds_rows": len(fair_odds_sections.get("FAIR_ODDS") or []),
            "espn_cup_rows": len(fair_odds_sections.get("ESPN_CUP") or []),
            "aiscore_live_rows": len(fair_odds_sections.get("AISCORE_LIVE") or []),
            "aiscore_ldplayer_rows": len(fair_odds_sections.get("AISCORE_LDPLAYER") or []),
            "recent_journal_rows": len(recent_journal),
            "kelly_scale": kelly_scale,
            "drawdown_note": dd_note,
        },
    }
    save_dna_cache(warehouse)
    try:
        persist_warehouse_to_db(warehouse)
    except Exception:
        pass
    return warehouse


def _compute_dna_stability(rec, pred_wl=(0, 0)):
    """Tính điểm độ ổn định hồ sơ ADN (0..100) dùng chung cho cả UI Kho ADN lẫn luồng dự đoán của Bot."""
    if not isinstance(rec, dict):
        return 0, "Mới"
    try:
        mt = max(1, int(rec.get("matches_tracked") or 1))
    except Exception:
        mt = 1
    pts_sample = min(45, mt * 9)

    hdp_s = str(rec.get("handicap_dna") or "").strip()
    goal_s = str(rec.get("goal_tempo_dna") or rec.get("goal_dna") or "").strip()
    cor_s = str(rec.get("corner_dna") or "").strip()
    rule_s = str(rec.get("next_match_rule") or rec.get("rule") or "").strip()
    pts_4d = 0
    if hdp_s:
        pts_4d += 8 + (2 if len(hdp_s) >= 40 else 0)
    if goal_s:
        pts_4d += 8 + (2 if len(goal_s) >= 40 else 0)
    if cor_s and "chưa có dữ liệu góc" not in cor_s.lower():
        pts_4d += 6
    if rule_s:
        pts_4d += 4

    src = str(rec.get("source") or rec.get("kind") or "").lower()
    pts_ver = 10 if src == "curated" else 0
    ev_txt = str(rec.get("evidence_log") or rec.get("evidence") or "")
    ev_cnt = len([ln for ln in ev_txt.splitlines() if ln.strip()])
    pts_ver += min(10, ev_cnt * 3)
    pw, pl = (pred_wl or (0, 0))[0], (pred_wl or (0, 0))[1]
    if pw + pl >= 2:
        wr = pw / (pw + pl)
        if wr >= 0.60:
            pts_ver += 5
        elif wr < 0.40:
            pts_ver -= 5

    stab = max(0, min(100, pts_sample + pts_4d + pts_ver))
    if stab >= 75 and mt >= 3:
        stab_lbl = "Rất ổn định"
    elif stab >= 55 and mt >= 2:
        stab_lbl = "Ổn định"
    elif stab >= 35:
        stab_lbl = "Trung bình"
    else:
        stab_lbl = "Mới"
    return stab, stab_lbl


def _build_dna_index(warehouse):
    """Tạo chỉ mục tra cứu nhanh ADN từng đội (gộp cả bảng 250 đội tuyển chọn, tự động & điểm ổn định từ SQLite)."""
    idx = {}
    pred_stats = {}
    try:
        if os.path.exists(DNA_DB_FILE):
            with _DB_LOCK:
                conn = _get_db_conn()
                try:
                    for pr in conn.execute(
                        "SELECT home_team, away_team, status FROM bot_predictions WHERE status IN ('WIN','HALF_WIN','LOSS','HALF_LOSS')"
                    ).fetchall():
                        is_win = pr["status"] in ("WIN", "HALF_WIN")
                        for t_raw in (pr["home_team"], pr["away_team"]):
                            tn = normalize_team_name(canonicalize_team_name(t_raw))
                            if not tn:
                                continue
                            wl = pred_stats.setdefault(tn, [0, 0])
                            if is_win:
                                wl[0] += 1
                            else:
                                wl[1] += 1
                finally:
                    conn.close()
    except Exception:
        pred_stats = {}

    def _upsert(team_raw, rec):
        canon = canonicalize_team_name(team_raw)
        norm = normalize_team_name(canon)
        if not norm:
            return
        pw, pl = pred_stats.get(norm, [0, 0])
        stab_sc, stab_lbl = _compute_dna_stability(rec, (pw, pl))
        rec["stability_score"] = stab_sc
        rec["stability_label"] = stab_lbl
        rec["pred_wins"] = pw
        rec["pred_losses"] = pl
        cur = idx.setdefault(norm, {"team_name": canon or team_raw, "curated": None, "auto": None})
        if rec["kind"] == "curated":
            cur["curated"] = rec
            cur["team_name"] = canon or team_raw
        else:
            cur["auto"] = rec

    for r in (warehouse.get("dna_curated") or []):
        name = str(r.get("Tên Đội Bóng") or "").strip()
        if not name:
            continue
        _upsert(name, {
            "kind": "curated",
            "league": str(r.get("Giải Đấu") or "").strip(),
            "matches_tracked": "1",
            "evidence": str(r.get("Trận Đấu Đã Kiểm Chứng & Kết Quả Chi Tiết (FT, HT, Góc, Thẻ/Diễn biến)") or "").strip(),
            "handicap_dna": str(r.get("ADN Kèo Chấp (Handicap DNA)") or "").strip(),
            "goal_dna": str(r.get("ADN Bàn Thắng & Nhịp Độ Hiệp Đấu (Goal & Tempo DNA)") or "").strip(),
            "corner_dna": str(r.get("ADN Phạt Góc (Corner DNA)") or "").strip(),
            "rule": str(r.get("Kim Chỉ Nam Lần Tới (Kèo Nên Đánh & Kèo Cần Tránh)") or "").strip(),
        })

    for r in (warehouse.get("dna_auto") or []):
        name = str(r.get("team_name") or "").strip()
        if not name:
            continue
        _upsert(name, {
            "kind": "auto",
            "league": str(r.get("league") or "").strip(),
            "matches_tracked": str(r.get("matches_tracked") or "1").strip(),
            "handicap_dna": str(r.get("handicap_dna") or "").strip(),
            "goal_dna": str(r.get("goal_tempo_dna") or "").strip(),
            "corner_dna": str(r.get("corner_dna") or "").strip(),
            "rule": str(r.get("next_match_rule") or "").strip(),
        })

    # Kẹp thêm hồ sơ ADN tích lũy thực chiến sau các trận đã chấm từ SQLite cục bộ (ưu tiên số trận & bằng chứng mới nhất)
    for r in load_db_team_dna():
        name = str(r.get("team_name") or "").strip()
        if not name:
            continue
        src = str(r.get("source") or "")
        rec_db = {
            "kind": "curated" if src == "curated" else "auto",
            "league": str(r.get("league") or "").strip(),
            "matches_tracked": str(r.get("matches_tracked") or "1"),
            "evidence": str(r.get("evidence_log") or "").strip(),
            "handicap_dna": str(r.get("handicap_dna") or "").strip(),
            "goal_dna": str(r.get("goal_tempo_dna") or "").strip(),
            "corner_dna": str(r.get("corner_dna") or "").strip(),
            "rule": str(r.get("next_match_rule") or "").strip(),
        }
        if src == "bot_accumulated" or src == "curated" or normalize_team_name(canonicalize_team_name(name)) not in idx:
            _upsert(name, rec_db)
    return idx


def lookup_team_dna(team_name, dna_index):
    canon = canonicalize_team_name(team_name)
    norm = normalize_team_name(canon)
    if not norm:
        return None
    target_tag = _team_tag(canon)

    def _entry_name(val):
        if isinstance(val, dict):
            return val.get("team_name") or ""
        return ""

    if norm in dna_index:
        ent = dna_index[norm]
        ent_name = _entry_name(ent)
        if not ent_name or _team_tag(ent_name) == target_tag:
            return ent

    norm_compact = norm.replace(" ", "")
    norm_tokens = set(norm.split())
    best = None
    best_score = 0.0
    for k, val in dna_index.items():
        ent_name = _entry_name(val)
        if ent_name and _team_tag(ent_name) != target_tag:
            continue
        k_canon = canonicalize_team_name(ent_name) if ent_name else k
        k_norm = normalize_team_name(k_canon) or k
        k_compact = k_norm.replace(" ", "")

        if k_norm == norm:
            return val
        if len(norm_compact) >= 4 and k_compact == norm_compact:
            if 0.98 > best_score:
                best_score = 0.98
                best = val
            continue
        if len(k_norm) >= 4 and len(norm) >= 4 and (k_norm in norm or norm in k_norm):
            score = min(len(k_norm), len(norm)) / max(len(k_norm), len(norm))
            if score > best_score and score >= 0.65:
                best_score = score
                best = val
                continue
        kt = set(k_norm.split())
        if norm_tokens and kt:
            inter = len(norm_tokens & kt)
            if inter >= 1:
                jacc = inter / len(norm_tokens | kt)
                if jacc > best_score and jacc >= 0.65:
                    best_score = jacc
                    best = val
                    continue
        if len(norm_compact) >= 5 and len(k_compact) >= 5:
            # Tránh gộp nhầm SC Internacional (Brazil) vs Internazionale (Ý)
            if {norm_compact, k_compact} == {"internacional", "internazionale"}:
                continue
            seq = difflib.SequenceMatcher(None, norm_compact, k_compact).ratio()
            if seq >= 0.88 and seq > best_score:
                best_score = seq
                best = val
    return best


def _format_team_dna_brief(dna_entry):
    if not dna_entry:
        return "Chưa có hồ sơ ADN trong kho (MẪU MỎNG — chỉ bám số liệu thị trường & phong độ 10T)."
    c = dna_entry.get("curated")
    a = dna_entry.get("auto")
    # Lấy mức độ ổn định cao nhất giữa bản curated và auto
    best_rec = None
    best_score = -1
    best_lbl = "Mới"
    best_mt = 1
    for rec in (c, a):
        if not isinstance(rec, dict):
            continue
        if "stability_score" in rec:
            sc, lbl = int(rec.get("stability_score") or 0), str(rec.get("stability_label") or "Mới")
        else:
            sc, lbl = _compute_dna_stability(rec, (int(rec.get("pred_wins") or 0), int(rec.get("pred_losses") or 0)))
        try:
            mt = max(1, int(rec.get("matches_tracked") or 1))
        except Exception:
            mt = 1
        if sc > best_score:
            best_score, best_lbl, best_mt, best_rec = sc, lbl, mt, rec

    parts = []
    if best_score >= 75 and best_mt >= 3:
        parts.append(f"[Độ tin cậy ADN: Rất ổn định {best_score}/100 ({best_mt}T) — Ưu tiên bám ADN]")
    elif best_score >= 55 and best_mt >= 2:
        parts.append(f"[Độ tin cậy ADN: Ổn định {best_score}/100 ({best_mt}T)]")
    else:
        parts.append(f"[Độ tin cậy ADN: {best_lbl} {best_score}/100 ({best_mt}T) — MẪU MỎNG, CHỈ THAM KHẢO, KHÔNG DÙNG ĐỂ CÃI THỊ TRƯỜNG]")

    if c:
        parts.append(
            f"[ADN Tuyển Chọn - {dna_entry['team_name']}] "
            f"Chấp: {c['handicap_dna']} | Bàn/Nhịp: {c['goal_dna']} | "
            f"Góc: {c['corner_dna']} | Kim chỉ nam: {c['rule']}"
        )
    if a:
        parts.append(
            f"[ADN Tự Động ({a.get('matches_tracked', '?')}T)] "
            f"Chấp: {a['handicap_dna']} | Bàn/Nhịp: {a['goal_dna']} | "
            f"Góc: {a['corner_dna']} | Quy tắc: {a['rule']}"
        )
    return " || ".join(parts)


def _split_home_away(tran_dau):
    s = str(tran_dau or "").strip()
    for sep in (" vs ", " - ", " v ", " VS "):
        if sep in s:
            a, b = s.split(sep, 1)
            return a.strip(), b.strip()
    return s, ""


def _parse_1x2_devig(text):
    """Tách biên lợi nhuận (Multiplicative Devig) từ chuỗi 1X2 (ưu tiên tỷ lệ Live mới nhất)."""
    s = str(text or "")
    # Lấy nhóm 3 số kiểu a/b/c cuối cùng (Live) hoặc đầu tiên
    groups = re.findall(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", s)
    if not groups:
        return {}
    try:
        o_h, o_d, o_a = map(float, groups[-1])
        if min(o_h, o_d, o_a) <= 1.01:
            return {}
        ih, idr, ia = 1.0 / o_h, 1.0 / o_d, 1.0 / o_a
        overround = ih + idr + ia
        ph, pd, pa = ih / overround, idr / overround, ia / overround
        return {
            "odds_1x2": f"{o_h:.2f}/{o_d:.2f}/{o_a:.2f}",
            "draw_odds": o_d,
            "overround_pct": round((overround - 1.0) * 100.0, 2),
            "devig_home_pct": round(ph * 100.0, 1),
            "devig_draw_pct": round(pd * 100.0, 1),
            "devig_away_pct": round(pa * 100.0, 1),
            "golden_rule_1_high_draw": o_d >= 3.90,
        }
    except Exception:
        return {}


def _detect_rest_under_72h(rest_text):
    """Phát hiện mật độ thi đấu < 72h (3 ngày) để chiết khấu sức mạnh tấn công 8%-15%."""
    s = str(rest_text or "")
    alerts = []
    for m in re.finditer(r"(\d+)\s*ngày(?:\s*(\d+)\s*giờ)?", s, re.I):
        days = int(m.group(1))
        hours = int(m.group(2) or 0)
        total_h = days * 24 + hours
        if total_h < 72:
            alerts.append(f"Nghỉ chỉ {days} ngày {hours}h (<72h → chiết khấu tấn công 8-12%)")
    return " | ".join(alerts)


def _is_finished_or_void_row(r):
    """Phát hiện trận đã kết thúc (Hết giờ / FT), hủy/hoãn, trận Live cũ quá 2.5h, hoặc trận Sắp đá đã qua giờ bóng lăn."""
    fields = (
        str(r.get("Phut_Live") or ""),
        str(r.get("Trang_Thai_Tran") or ""),
        str(r.get("Trang_Thai_Du_Lieu") or ""),
        str(r.get("Gio_Da") or ""),
        str(r.get("Trạng Thái") or ""),
    )
    txt = " ".join(fields).lower()
    if any(k in txt for k in ("hết giờ", "kết thúc", "đã đá", "hủy", "hoãn", "canceled", "cancelled", "postponed", "ended", "aet", "abandoned")):
        return True
    if re.search(r"\bft\b", txt):
        return True

    scanned_at = str(r.get("Thoi_Gian_Quet_VN") or r.get("Thoi_Gian_Quet") or "").strip()
    m_dt = re.match(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", scanned_at)
    sc_dt = None
    if m_dt:
        try:
            sc_dt = datetime.strptime(f"{m_dt.group(1)} {m_dt.group(2)}", "%Y-%m-%d %H:%M")
        except Exception:
            sc_dt = None

    if sc_dt is not None:
        age_min = (datetime.now() - sc_dt).total_seconds() / 60.0
        is_live_tag = bool(
            re.search(r"\d{1,3}\s*'", str(r.get("Phut_Live") or ""))
            or "đang diễn ra" in str(r.get("Trang_Thai_Tran") or "").lower()
        )
        # Trận Live nhưng dữ liệu đã cũ >= 150 phút -> đã kết thúc
        if is_live_tag and age_min >= 150:
            return True
        # Trận Sắp diễn ra có ghi "(còn Xp)" -> tính đúng giờ bóng lăn; nếu đã tới/qua giờ đá thì loại bỏ
        gio_da = str(r.get("Gio_Da") or "")
        m_rem = re.search(r"còn\s*(\d{1,3})\s*p", gio_da, re.I)
        if m_rem and not is_live_tag:
            kickoff_dt = sc_dt + timedelta(minutes=int(m_rem.group(1)))
            if datetime.now() >= kickoff_dt:
                return True
        # Trận Sắp diễn ra nhưng dữ liệu quét từ AiScore đã cũ >= 90 phút -> không tự gửi lại Telegram cũ
        if not is_live_tag and age_min >= 90:
            return True
    return False


def _dedupe_picks_one_per_match(picks):
    """Đảm bảo mỗi trận đấu chỉ có DUY NHẤT 1 lựa chọn (giữ kèo điểm tin cậy cao nhất), tránh xung đột 2 cửa đối nghịch."""
    out = []
    seen = set()
    for p in sorted(picks or [], key=lambda x: float(x.get("diem_tin_cay") or 0), reverse=True):
        h, a = _split_home_away(p.get("tran_dau", ""))
        key = f"{normalize_team_name(h)}|{normalize_team_name(a)}"
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def collect_candidate_matches(source="combined", warehouse=None, live_rows=None, ldplayer_rows=None, max_matches=15):
    """Gom danh sách trận ứng viên từ App AiScore (LDPlayer/Redroid), Live, hoặc Fair_Odds_Python."""
    wh = warehouse or load_dna_cache()
    sections = wh.get("fair_odds_sections") or {}
    dna_index = _build_dna_index(wh)

    # Lấy dữ liệu mới nhất từ local cache nếu chưa truyền vào
    if ldplayer_rows is None:
        ldplayer_rows = (ldp.load_ldplayer_cache() or {}).get("rows") or []
    if not ldplayer_rows:
        ldplayer_rows = sections.get("AISCORE_LDPLAYER") or []

    if live_rows is None:
        live_cache_path = os.path.join(BASE_DIR, "live_cache.json")
        if os.path.exists(live_cache_path):
            try:
                live_rows = (json.load(open(live_cache_path, "r", encoding="utf-8")) or {}).get("rows") or []
            except Exception:
                live_rows = []
    if not live_rows:
        live_rows = sections.get("AISCORE_LIVE") or []

    fair_rows = sections.get("FAIR_ODDS") or []

    raw_items = []
    if source in ("favorites", "aiscore", "combined", "prematch_45m_final", "selected_manual"):
        for r in ldplayer_rows:
            raw_items.append(("AISCORE_7TAB", r))
    if source in ("live", "combined"):
        for r in live_rows:
            raw_items.append(("AISCORE_LIVE", r))
    if source in ("fair_odds", "combined"):
        # Ưu tiên các trận Fair_Odds_Python có tín hiệu / Edge dương hoặc chưa đá
        scored_fo = []
        for r in fair_rows:
            txt_sig = " ".join(str(v) for v in r.values())
            prio = 2 if ("ƯU TIÊN" in txt_sig or "CHỌN" in txt_sig or "VALUE" in txt_sig.upper()) else 1
            scored_fo.append((prio, r))
        scored_fo.sort(key=lambda x: x[0], reverse=True)
        for _, r in scored_fo[:max_matches]:
            raw_items.append(("FAIR_ODDS_MODEL", r))

    # Gộp trùng trận (ưu tiên AISCORE_7TAB giàu dữ kiện nhất, kẹp thêm Fair_Odds nếu khớp)
    fair_by_match = {}
    for r in fair_rows:
        td = str(r.get("Tran_Dau") or r.get("Trận Đấu") or r.get("Match") or "").strip()
        if td:
            h, a = _split_home_away(td)
            key = f"{normalize_team_name(h)}|{normalize_team_name(a)}"
            fair_by_match[key] = r

    merged = []
    seen = set()
    for src_tag, r in raw_items:
        tran_dau = str(r.get("Tran_Dau") or r.get("Trận Đấu") or r.get("Match") or "").strip()
        if not tran_dau:
            continue
        if _is_finished_or_void_row(r):
            continue
        home, away = _split_home_away(tran_dau)
        key = f"{normalize_team_name(home)}|{normalize_team_name(away)}"
        if key in seen:
            continue
        seen.add(key)

        giai = str(r.get("Giai_Dau") or r.get("Giải Đấu") or r.get("League") or "").strip()
        league_dna = classify_league_dna(giai)
        home_dna = lookup_team_dna(home, dna_index)
        away_dna = lookup_team_dna(away, dna_index)
        devig = _parse_1x2_devig(r.get("Ty_Le_1X2") or r.get("Keo_1X2_Live") or "")
        rest_alert = _detect_rest_under_72h(r.get("Mat_Do_Nghi_Nha_Khach") or "")

        # Kẹp thêm dữ liệu Fair_Odds_Python nếu trận này có trong bảng định lượng
        fo_match = fair_by_match.get(key) or (r if src_tag == "FAIR_ODDS_MODEL" else None)
        fo_clean = {}
        if fo_match:
            for fk, fv in fo_match.items():
                if str(fv or "").strip():
                    fo_clean[fk] = str(fv).strip()[:160]

        scanned_at = str(r.get("Thoi_Gian_Quet_VN") or r.get("Thoi_Gian_Quet") or "").strip()
        stale_warn = ""
        m_dt = re.match(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", scanned_at)
        if m_dt:
            try:
                sc_dt = datetime.strptime(f"{m_dt.group(1)} {m_dt.group(2)}", "%Y-%m-%d %H:%M")
                age_min = (datetime.now() - sc_dt).total_seconds() / 60.0
                if age_min >= 90:
                    stale_warn = f"Odds quét từ {scanned_at[11:16]} ({age_min/60.0:.1f}h trước) — nên quét lại trước khi vào lệnh!"
            except Exception:
                pass

        chan_thuong_raw = str(r.get("Chan_Thuong_Treo_Gio") or "").strip()
        if chan_thuong_raw.lower() == "không có thông tin chấn thương":
            chan_thuong_raw = ""
        doi_hinh_raw = str(r.get("Doi_Hinh") or "").strip()
        if not doi_hinh_raw:
            tom_tat_raw = str(r.get("Tom_Tat_Nhan_Dinh_AI") or "")
            if "Đội hình:" in tom_tat_raw:
                doi_hinh_raw = tom_tat_raw.split("Đội hình:", 1)[1].strip()
        quant_precalc = _compute_match_quant_precalc(r, devig)
        # Gắn nhãn rõ [riêng từng đội, KHÔNG phải tổng 2 đội] cho các thống kê 1 bên đội bóng trong bảng Xu hướng 10T AiScore
        # (Trên/Dưới 2.5 bàn, Dưới 4.5 thẻ, Dưới 10.5 phạt góc) để AI hiểu đúng bản chất dữ liệu.
        item = {
            "source": src_tag,
            "tran_dau": tran_dau,
            "home": home,
            "away": away,
            "giai_dau": giai,
            "gio_da": str(r.get("Gio_Da") or r.get("Giờ Đá (VN)") or r.get("Ngay_Da_VN") or "").strip(),
            "trang_thai": str(r.get("Trang_Thai_Tran") or r.get("Phut_Live") or "Sắp diễn ra").strip(),
            "scanned_at": scanned_at,
            "odds_stale_warning": stale_warn,
            "league_dna": league_dna,
            "home_dna_text": _format_team_dna_brief(home_dna),
            "away_dna_text": _format_team_dna_brief(away_dna),
            "has_team_dna": bool(home_dna or away_dna),
            "devig_1x2": devig,
            "keo_chau_a": str(r.get("Keo_Chau_A") or r.get("Keo_Chau_A_Live") or "").strip(),
            "keo_tai_xiu": str(r.get("Keo_Tai_Xiu") or r.get("Keo_Tai_Xiu_Live") or "").strip(),
            "ty_le_1x2": str(r.get("Ty_Le_1X2") or r.get("Keo_1X2_Live") or "").strip(),
            "thanh_tich_5t": str(r.get("Thanh_Tich_5T") or "").strip(),
            "bxh_mini": str(r.get("BXH_Mini") or r.get("Du_Lieu_BXH") or "").strip()[:360],
            "chan_thuong": chan_thuong_raw[:360],
            "doi_hinh": doi_hinh_raw[:600],
            "mat_do_nghi": str(r.get("Mat_Do_Nghi_Nha_Khach") or "").strip(),
            "rest_under_72h_alert": rest_alert,
            "xu_huong_10t": _sanitize_xu_huong_10t(r.get("Xu_Huong_10T_Tong_Hop") or ""),
            "goc_the_10t_rieng_1doi": " | ".join(
                x for x in (
                    _sanitize_xu_huong_10t(r.get("Xu_Huong_Goc_10T") or ""),
                    _sanitize_xu_huong_10t(r.get("Xu_Huong_The_10T") or ""),
                ) if x
            ),
            "h2h": str(r.get("H2H_Doi_Khang") or "").strip()[:600],
            "keo_h2h": f"AH: {r.get('Thang_Thua_Keo_H2H','')} | TX: {r.get('Thang_Thua_Tai_Xiu_H2H','')}".strip()[:320],
            "keo_nha": f"AH: {r.get('Thang_Thua_Keo_Nha','')} | TX: {r.get('Thang_Thua_Tai_Xiu_Nha','')} | Phong độ: {_compact_recent_form(r.get('Phong_Do_San_Nha_Giai',''), home)}".strip()[:850],
            "keo_khach": f"AH: {r.get('Thang_Thua_Keo_Khach','')} | TX: {r.get('Thang_Thua_Tai_Xiu_Khach','')} | Phong độ: {_compact_recent_form(r.get('Phong_Do_San_Khach_Giai',''), away)}".strip()[:850],
            "dien_bien_live": str(r.get("Dien_Bien_Live") or "").strip(),
            "ty_so_live": str(r.get("Ty_So_Live") or r.get("Ty_So_FT") or "").strip(),
            "phut_live": str(r.get("Phut_Live") or "").strip(),
            "fair_odds_model": fo_clean,
            "quant_precalc": quant_precalc,
        }
        merged.append(item)

    if hasattr(ldp, "score_league_priority") and len(merged) > 1:
        merged = [
            it for _, it in sorted(
                enumerate(merged),
                key=lambda pair: (ldp.score_league_priority(pair[1].get("giai_dau", ""), pair[1].get("tran_dau", ""))[0], pair[0]),
            )
        ]
    return merged[:max_matches]


def _compact_recent_form(raw_str, team_name=""):
    """Rút gọn tên đội lặp lại trong chuỗi 6 trận gần nhất để giữ đủ 6/6 trận mà không bị cắt cụt hay tốn token."""
    s = str(raw_str or "").strip()
    tn = str(team_name or "").strip()
    if s and len(tn) >= 8:
        s = re.sub(re.escape(tn), "[Đội]", s, flags=re.I)
    return s


def _compute_two_way_vig_pct(odds_str):
    """Tính biên nhà cái (overround/vig %) của cặp kèo 2 chiều Live (sau '→', hoặc Mở nếu chưa có Live)."""
    s = str(odds_str or "").strip()
    if not s:
        return None
    seg = s.split("→")[-1] if "→" in s else s
    m = re.search(r"\(\s*(?:[TX]\s*:\s*)?(\d+(?:[.,]\d+)?)\s*/\s*(?:[TX]\s*:\s*)?(\d+(?:[.,]\d+)?)\s*\)", seg, re.I)
    if not m:
        return None
    try:
        o1 = float(m.group(1).replace(",", "."))
        o2 = float(m.group(2).replace(",", "."))
    except Exception:
        return None
    if o1 <= 1.01 or o2 <= 1.01:
        return None
    return round(((1.0 / o1) + (1.0 / o2) - 1.0) * 100.0, 2)


def _compute_match_quant_precalc(r, devig=None):
    """Tính sẵn bằng Python các chỉ số định lượng (biến động kèo, vig, TB bàn & tỷ lệ vượt mốc Live, cờ chất lượng đầu vào)."""
    ou_s = str(r.get("Keo_Tai_Xiu") or r.get("Keo_Tai_Xiu_Live") or "").strip()
    ah_s = str(r.get("Keo_Chau_A") or r.get("Keo_Chau_A_Live") or "").strip()
    x2_s = str(r.get("Ty_Le_1X2") or r.get("Keo_1X2_Live") or "").strip()
    is_live = bool(
        r.get("Phut_Live")
        or "đang diễn ra" in str(r.get("Trang_Thai_Tran") or "").lower()
        or "live" in str(r.get("Trang_Thai_Tran") or "").lower()
    )

    out = {}
    # 1. O/U movement & vig
    ou_open, ou_live, _ = _parse_ou_movement(ou_s)
    if ou_open is not None:
        out["ou_open"] = round(ou_open, 2)
    if ou_live is not None:
        out["ou_live"] = round(ou_live, 2)
    if ou_open is not None and ou_live is not None:
        out["ou_delta"] = round(ou_live - ou_open, 2)
    ou_has_live = ("→" in ou_s)
    if ou_s:
        out["ou_has_live"] = ou_has_live
    ou_vig = _compute_two_way_vig_pct(ou_s)
    if ou_vig is not None:
        out["ou_vig_pct"] = ou_vig

    # 2. AH movement & vig
    m_ao = re.search(r"Mở\s*:\s*([+\-]?\d+(?:[.,]\d+)?(?:/[+\-]?\d+(?:[.,]\d+)?)?)", ah_s, re.I)
    m_al = re.search(r"Live\s*:\s*([+\-]?\d+(?:[.,]\d+)?(?:/[+\-]?\d+(?:[.,]\d+)?)?)", ah_s, re.I)
    ah_open = _parse_signed_ah_val(m_ao.group(1)) if m_ao else None
    ah_live = _parse_signed_ah_val(m_al.group(1)) if m_al else None
    if ah_open is not None:
        out["ah_open"] = round(ah_open, 2)
    if ah_live is not None:
        out["ah_live"] = round(ah_live, 2)
    if ah_open is not None and ah_live is not None:
        out["ah_delta"] = round(ah_live - ah_open, 2)
    ah_has_live = ("→" in ah_s)
    if ah_s:
        out["ah_has_live"] = ah_has_live
    ah_vig = _compute_two_way_vig_pct(ah_s)
    if ah_vig is not None:
        out["ah_vig_pct"] = ah_vig

    # 3. 1X2 live & vig + AH↔1X2 divergence
    if x2_s:
        out["x2_has_live"] = ("→" in x2_s)
    if isinstance(devig, dict) and devig.get("overround_pct") is not None:
        out["x2_vig_pct"] = devig["overround_pct"]
    div_msg = _detect_ah_1x2_divergence(ah_s, x2_s)
    if div_msg:
        out["ah_1x2_divergence"] = div_msg

    # 4. Goal totals from recent home/away matches (ignore bracketed [AH:...] and decimal averages)
    score_totals = []
    for raw_form in (r.get("Phong_Do_San_Nha_Giai") or "", r.get("Phong_Do_San_Khach_Giai") or ""):
        cleaned = re.sub(r"\[[^\]]*\]", " ", str(raw_form))
        for seg in cleaned.split("|"):
            seg_s = seg.strip()
            if not seg_s or "/trận" in seg_s.lower() or seg_s.startswith("T:x"):
                continue
            m_sc = re.search(r"(?<![\d.])(\d{1,2})\s*-\s*(\d{1,2})(?![\d.])", seg_s)
            if m_sc:
                score_totals.append(int(m_sc.group(1)) + int(m_sc.group(2)))
    if score_totals:
        n_g = len(score_totals)
        out["recent_goals_sample_n"] = n_g
        out["recent_avg_total_goals"] = round(sum(score_totals) / float(n_g), 2)
        if ou_live is not None:
            over_cnt = sum(1 for g in score_totals if g > ou_live)
            push_cnt = sum(1 for g in score_totals if abs(g - ou_live) < 1e-6)
            push_txt = f" ({push_cnt} hòa)" if push_cnt else ""
            out["recent_over_at_live_ou"] = f"{over_cnt}/{n_g} trận > {ou_live:g} bàn{push_txt}"

    # 5. Standings games played check (early season detector)
    bxh_txt = str(r.get("BXH_Mini") or r.get("Du_Lieu_BXH") or "")
    played_vals = [int(x) for x in re.findall(r"\((\d{1,2})T\b", bxh_txt)]
    bxh_min = min(played_vals) if played_vals else None
    if bxh_min is not None:
        out["bxh_min_played"] = bxh_min

    # 6. Input data-quality flags (for pre-match filtering)
    flags = []
    if bxh_min is not None and bxh_min < 3:
        flags.append("EARLY_SEASON(<3T)")
    if ou_vig is not None and ou_vig > 7.5:
        flags.append("HIGH_VIG_OU(>7.5%)")
    if ah_vig is not None and ah_vig > 7.5:
        flags.append("HIGH_VIG_AH(>7.5%)")
    if (not is_live) and (not ou_has_live) and (not ah_has_live) and (ou_s or ah_s):
        flags.append("MISSING_LIVE_ODDS")
    if flags:
        out["data_quality_flags"] = flags
    return out


def _sanitize_xu_huong_10t(raw_text):
    """Gắn nhãn rõ '[riêng từng đội, KHÔNG phải tổng 2 đội]' (idempotent) cho các thống kê 1 bên đội bóng trong Xu hướng 10T AiScore."""
    fn = getattr(ldp, "_tag_single_team_trend_text", None)
    if callable(fn):
        return fn(raw_text)
    tag = "[riêng từng đội, KHÔNG phải tổng 2 đội]"
    parts = []
    for raw_p in str(raw_text or "").split("|"):
        p = raw_p.strip()
        if not p:
            continue
        if "riêng từng đội" not in p.lower() and re.search(
            r"\b(?:trên|dưới|tài|xỉu|over|under)\s*\d+(?:[.,]\d+)?\s*(?:bàn|thẻ|phạt\s*góc|góc)",
            p,
            re.I,
        ):
            if ":" in p:
                left, right = p.split(":", 1)
                p = f"{left.strip()} {tag}: {right.strip()}"
            else:
                p = f"{p} {tag}"
        parts.append(p)
    return " | ".join(parts)


def _parse_ou_line_val(raw_str):
    """Chuyển chuỗi mốc T/X ('3.5', '2/2.5', '3') sang số thực."""
    s = str(raw_str or "").replace(",", ".").strip()
    if not s:
        return None
    if "/" in s:
        parts = s.split("/", 1)
        try:
            return (float(parts[0]) + float(parts[1])) / 2.0
        except Exception:
            return None
    try:
        return float(s)
    except Exception:
        return None


def _parse_ou_movement(keo_tx_str):
    """Tách (open_line, live_line, drop = open - live) từ chuỗi Keo_Tai_Xiu."""
    s = str(keo_tx_str or "")
    m_open = re.search(r"Mở\s*:\s*(\d+(?:[.,]\d+)?(?:/\d+(?:[.,]\d+)?)?)", s, re.I)
    m_live = re.search(r"Live\s*:\s*(\d+(?:[.,]\d+)?(?:/\d+(?:[.,]\d+)?)?)", s, re.I)
    if not m_open or not m_live:
        return None, None, 0.0
    o_val = _parse_ou_line_val(m_open.group(1))
    l_val = _parse_ou_line_val(m_live.group(1))
    if o_val is None or l_val is None:
        return None, None, 0.0
    return o_val, l_val, round(o_val - l_val, 2)


def shin_devig_two_way(o1, o2):
    """Tách biên lợi nhuận nhà cái (vig) theo phương pháp Shin's Method cho kèo 2 cửa (AH / O/U)."""
    try:
        o1, o2 = float(o1), float(o2)
        if o1 <= 1.01 or o2 <= 1.01:
            return 0.5, 0.5, 0.0
    except Exception:
        return 0.5, 0.5, 0.0
    inv1, inv2 = 1.0 / o1, 1.0 / o2
    s = inv1 + inv2
    if s <= 1.0:
        return inv1 / s, inv2 / s, 0.0
    lo, hi = 0.0, 0.49
    for _ in range(36):
        z = (lo + hi) / 2.0
        p1 = (math.sqrt(z * z + 4.0 * (1.0 - z) * (inv1 ** 2) / s) - z) / (2.0 * (1.0 - z))
        p2 = (math.sqrt(z * z + 4.0 * (1.0 - z) * (inv2 ** 2) / s) - z) / (2.0 * (1.0 - z))
        if p1 + p2 > 1.0:
            lo = z
        else:
            hi = z
    z = (lo + hi) / 2.0
    p1 = (math.sqrt(z * z + 4.0 * (1.0 - z) * (inv1 ** 2) / s) - z) / (2.0 * (1.0 - z))
    p2 = (math.sqrt(z * z + 4.0 * (1.0 - z) * (inv2 ** 2) / s) - z) / (2.0 * (1.0 - z))
    return round(p1, 4), round(p2, 4), round(z, 4)


def _parse_signed_ah_val(token):
    s = str(token or "").strip().replace(",", ".")
    if not s:
        return None
    if "/" in s:
        parts = s.split("/", 1)
        try:
            a, b = float(parts[0]), float(parts[1])
            # Giữ đúng dấu âm cho cả 2 phần (VD "-0.5/1" -> -0.75)
            if a < 0 and b > 0:
                b = -b
            elif a == 0 and parts[0].startswith("-") and b > 0:
                b = -b
            return (a + b) / 2.0
        except Exception:
            return None
    try:
        return float(s)
    except Exception:
        return None


def _detect_ah_1x2_divergence(keo_chap_str, keo_1x2_str):
    """Phát hiện bẫy chấp sâu khi kèo chấp (AH) ép sâu hơn nhưng odds 1X2 cùng cửa lại TĂNG ngược."""
    ah_s = str(keo_chap_str or "")
    x2_s = str(keo_1x2_str or "")
    if not ah_s or not x2_s:
        return ""
    m_ao = re.search(r"Mở\s*:\s*([+\-]?\d+(?:[.,]\d+)?(?:/[+\-]?\d+(?:[.,]\d+)?)?)", ah_s, re.I)
    m_al = re.search(r"Live\s*:\s*([+\-]?\d+(?:[.,]\d+)?(?:/[+\-]?\d+(?:[.,]\d+)?)?)", ah_s, re.I)
    if not m_ao or not m_al:
        return ""
    ah_o = _parse_signed_ah_val(m_ao.group(1))
    ah_l = _parse_signed_ah_val(m_al.group(1))
    if ah_o is None or ah_l is None:
        return ""
    # Parse 1X2 Opening & Live triples: "(1.57 / 3.80 / 5.20)" or "1.57-3.80-5.20"
    def _pair_1x2(txt):
        m = re.search(r"(\d+\.\d{2})\s*[/\-|\s]\s*(\d+\.\d{2})\s*[/\-|\s]\s*(\d+\.\d{2})", txt)
        if not m:
            return None
        return float(m.group(1)), float(m.group(2)), float(m.group(3))

    m_xo = re.search(r"Mở\s*:\s*([^\n→|]+)", x2_s, re.I)
    m_xl = re.search(r"Live\s*:\s*([^\n|]+)", x2_s, re.I)
    if not m_xo or not m_xl:
        return ""
    t_o = _pair_1x2(m_xo.group(1))
    t_l = _pair_1x2(m_xl.group(1))
    if not t_o or not t_l:
        return ""
    ah_delta = round(ah_l - ah_o, 2)  # âm => chủ chấp sâu hơn; dương => khách chấp sâu hơn
    h_1x2_delta = round(t_l[0] - t_o[0], 2)
    a_1x2_delta = round(t_l[2] - t_o[2], 2)
    if ah_delta <= -0.25 and h_1x2_delta >= 0.04:
        return f"Chủ chấp sâu hơn ({ah_o:g}→{ah_l:g}) nhưng 1X2 chủ tăng ngược ({t_o[0]:.2f}→{t_l[0]:.2f})"
    if ah_delta >= 0.25 and a_1x2_delta >= 0.04:
        return f"Khách chấp sâu hơn ({ah_o:g}→{ah_l:g}) nhưng 1X2 khách tăng ngược ({t_o[2]:.2f}→{t_l[2]:.2f})"
    return ""


def _apply_rlm_guardrails(picks, candidates):
    """Áp dụng quy tắc định lượng (không mute cứng giải đấu khi mẫu chưa đủ ≥15 trận):
    - Chặn Tài ngược dòng tiền RLM (-1.0đ / -0.5đ)
    - Tách Vig theo Shin's Method để ghi nhận fair_prob & breakeven_p
    - Cắt vùng nhiễu < 8.0 (đặc biệt hố đen 7.5–7.9) -> hạ sang THEO DÕI LIVE
    - Tách ngưỡng theo loại kèo: O/U >= 8.0 (lãi tốt) | Handicap (AH) >= 8.5 + Two-Way Alignment
    """
    cand_map = {}
    for c in (candidates or []):
        h, a = _split_home_away(c.get("tran_dau", ""))
        cand_map[f"{normalize_team_name(canonicalize_team_name(h))}|{normalize_team_name(canonicalize_team_name(a))}"] = c

    for p in (picks or []):
        # Chuẩn hóa tên giải đấu & đội bóng ngay tại nguồn
        lg_canon = canonicalize_league_name(p.get("giai_dau") or "")
        p["giai_dau"] = lg_canon
        h_raw, a_raw = _split_home_away(p.get("tran_dau", ""))
        h_c, a_c = canonicalize_team_name(h_raw), canonicalize_team_name(a_raw)
        if h_c and a_c:
            p["tran_dau"] = f"{h_c} vs {a_c}"

        c = cand_map.get(f"{normalize_team_name(h_c)}|{normalize_team_name(a_c)}")
        keo = str(p.get("keo_chinh") or "").lower()
        mkt_type = _classify_market_type(p.get("keo_chinh"))
        is_over_pick = bool(re.search(r"\btài\b|\btai\b|\bover\b", keo)) and "góc" not in keo and "goc" not in keo
        is_ou_pick = (mkt_type == "Tài Xỉu bàn thắng (O/U)")
        is_ah_pick = (mkt_type == "Handicap (Châu Á)")
        warns = []
        existing_warn = str(p.get("canh_bao_bay") or "").strip()
        cur_sc = float(p.get("diem_tin_cay") or 7.5)

        # Gắn xác suất hòa vốn & xác suất công bằng Shin (giả định biên châu Á ~5.5%)
        odds_num = float(p.get("ty_le_odds_num") or p.get("ty_le_odds") or 1.90)
        opp_odds = 1.0 / max(0.05, (1.0 / 0.945) - (1.0 / max(1.15, odds_num)))
        p_fair, _, z_shin = shin_devig_two_way(odds_num, opp_odds)
        p["p_shin_fair"] = p_fair
        p["breakeven_p"] = round(1.0 / max(1.01, odds_num), 4)
        p["shin_z"] = z_shin

        if c:
            o_line, l_line, ou_drop = _parse_ou_movement(c.get("keo_tai_xiu") or "")
            if is_over_pick and ou_drop >= 0.50:
                cur_sc = round(max(5.5, cur_sc - 1.0), 1)
                p["diem_tin_cay"] = cur_sc
                p["action"] = "WATCH_LIVE"
                warns.append(f"[RLM -1.0đ] O/U tụt mạnh {o_line:g}→{l_line:g} (dòng tiền đè Xỉu) — hạ khỏi BET chính, chuyển CANH LIVE.")
            elif is_over_pick and ou_drop >= 0.25:
                cur_sc = round(max(5.5, cur_sc - 0.5), 1)
                p["diem_tin_cay"] = cur_sc
                warns.append(f"[RLM -0.5đ] O/U giảm {o_line:g}→{l_line:g} (cẩn trọng tiền vào Xỉu).")
            if c.get("odds_stale_warning"):
                warns.append(c["odds_stale_warning"])

            # Phát hiện nghịch lý 1X2 biến động ngược chiều AH (bẫy chấp sâu kiểu Dewa / Rayong)
            div_msg = _detect_ah_1x2_divergence(
                c.get("keo_chau_a") or c.get("keo_chap") or c.get("keo_chap_live") or "",
                c.get("ty_le_1x2") or c.get("keo_1x2") or c.get("keo_1x2_live") or "",
            )
            if div_msg and is_ah_pick:
                cur_sc = round(max(5.5, cur_sc - 0.8), 1)
                p["diem_tin_cay"] = cur_sc
                p["action"] = "WATCH_LIVE"
                warns.append(f"[BẪY 1X2↔AH -0.8đ] {div_msg} — né kèo chấp, ưu tiên xem xét O/U hoặc chờ Live.")

            # Bộ lọc chất lượng đầu vào (chặn kèo BET ở giải đầu mùa <3T, biên nhà cái quá cao >7.5%, hoặc thiếu kèo Live)
            qp = c.get("quant_precalc") or {}
            q_flags = qp.get("data_quality_flags") or []
            matched_q_flags = []
            if "EARLY_SEASON(<3T)" in q_flags:
                matched_q_flags.append("EARLY_SEASON(<3T)")
            if "MISSING_LIVE_ODDS" in q_flags:
                matched_q_flags.append("MISSING_LIVE_ODDS")
            if is_ou_pick and "HIGH_VIG_OU(>7.5%)" in q_flags:
                matched_q_flags.append("HIGH_VIG_OU(>7.5%)")
            if is_ah_pick and "HIGH_VIG_AH(>7.5%)" in q_flags:
                matched_q_flags.append("HIGH_VIG_AH(>7.5%)")
            if matched_q_flags and str(p.get("action") or "").upper() == "BET":
                cur_sc = round(min(cur_sc, 7.8), 1)
                p["diem_tin_cay"] = cur_sc
                p["action"] = "WATCH_LIVE"
                warns.append(f"[LỌC ĐẦU VÀO: {', '.join(matched_q_flags)}] — chuyển THEO DÕI LIVE (tránh trận biên cao / đầu mùa thiếu mẫu / thiếu kèo Live).")

        # Cắt vùng nhiễu theo cấu hình TG O/U & TG AH/1X2 (mặc định O/U < 8.0, AH < 8.5)
        b_cfg = load_bot_config() or {}
        ou_cfg_min = min(8.0, float(b_cfg.get("min_score_telegram") or 8.0))
        ah_cfg_min = min(8.5, float(b_cfg.get("min_score_ah_telegram") or 8.5))
        noise_floor = ou_cfg_min if is_ou_pick else min(8.0, ah_cfg_min)
        if str(p.get("action") or "").upper() == "BET" and cur_sc < noise_floor:
            p["action"] = "WATCH_LIVE"
            warns.append(f"[CẮT NHIỄU <{noise_floor:.1f}] Điểm {cur_sc}/10 dưới ngưỡng {noise_floor:.1f} — chuyển THEO DÕI LIVE.")

        # Siết Handicap đơn theo cấu hình TG AH/1X2 (mặc định >= 8.5 + Two-Way Alignment; riêng Nhóm 1 & 2 nâng lên >= 8.8)
        if is_ah_pick and str(p.get("action") or "").upper() == "BET":
            group_id = None
            if c and isinstance(c.get("league_dna"), dict) and c["league_dna"].get("group_id") is not None:
                try:
                    group_id = int(c["league_dna"]["group_id"])
                except Exception:
                    group_id = None
            if group_id is None:
                m_grp = re.match(r"^(?:Nhóm|Group)?\s*([0-6])\b", str(p.get("nhom_dna") or "").strip(), re.I)
                if m_grp:
                    group_id = int(m_grp.group(1))
                else:
                    group_id = classify_league_dna(p.get("giai_dau") or "").get("group_id")
            eff_ah_min = max(ah_cfg_min, 8.8) if group_id in (1, 2) else ah_cfg_min
            if cur_sc < eff_ah_min:
                p["action"] = "WATCH_LIVE"
                if group_id in (1, 2) and eff_ah_min > ah_cfg_min:
                    warns.append(f"[SIẾT AH NHÓM {group_id} <{eff_ah_min:.1f}] Handicap Nhóm {group_id} ({cur_sc}/10 < {eff_ah_min:.1f}) — ưu tiên O/U hoặc chờ Live.")
                else:
                    warns.append(f"[SIẾT AH] Handicap đơn {cur_sc}/10 < {eff_ah_min:.1f} — chuyển THEO DÕI LIVE.")
            elif "rlm" in existing_warn.lower() or "ngược" in existing_warn.lower():
                p["action"] = "WATCH_LIVE"
                warns.append("[SIẾT AH] Handicap đơn dính cảnh báo RLM — không đạt Two-Way Alignment, chuyển THEO DÕI LIVE.")

        if warns:
            joined = " | ".join(warns)
            p["canh_bao_bay"] = f"{joined} | {existing_warn}" if existing_warn else joined

    return picks


def _apply_simultaneous_kelly(picks, kelly_scale=0.25, max_total_bankroll_pct=2.50):
    """Phân bổ vốn Simultaneous Multi-Match Fractional Kelly (phân tầng rõ: O/U >= 8.0 hoặc AH >= 8.5 là BET CHÍNH)."""
    # Gắn nhãn phân tầng rõ ràng trước khi tính vốn
    for p in picks:
        act = str(p.get("action") or "").upper()
        sc = float(p.get("diem_tin_cay") or 0.0)
        is_ou = (_classify_market_type(p.get("keo_chinh")) == "Tài Xỉu bàn thắng (O/U)")
        if act == "BET" and ((is_ou and sc >= 8.0) or (not is_ou and sc >= 8.5)):
            p["tier_label"] = "BET CHÍNH"
        elif act == "BET":
            p["tier_label"] = "CANH LIVE / VỐN NHỎ"
        else:
            p["tier_label"] = "THEO DÕI LIVE"

    bet_picks = [p for p in picks if str(p.get("action") or "").upper() == "BET"]
    if not bet_picks:
        return picks
    # An toàn: dùng trần Kelly thực chiến 0.25x (nếu drawdown càng hạ thấp thêm)
    eff_scale = min(0.25, max(0.10, float(kelly_scale or 0.25)))
    raw_stakes = []
    for p in bet_picks:
        edge = max(1.0, float(p.get("value_edge_pct") or 4.0))
        odds = float(p.get("ty_le_odds_num") or 1.90)
        score = float(p.get("diem_tin_cay") or 7.5)
        b = max(0.35, odds - 1.0)
        # Xác suất hợp lý dựa trên xác suất ngầm định + phần trăm Edge (trừ nhẹ khi odds thấp < 1.80)
        odds_penalty = 0.85 if odds < 1.80 else 1.0
        implied_p = 1.0 / max(1.15, odds)
        true_p = min(0.75, max(0.40, implied_p + (edge / 100.0) * odds_penalty))
        full_k = max(0.0, (b * true_p - (1.0 - true_p)) / b)
        # Phân tầng trần vốn chặt theo điểm tin cậy & Edge (tránh mọi kèo đều đụng trần phẳng 2.00%)
        if score >= 8.5:
            tier_cap = 0.65
            score_w = 1.00
        elif score >= 8.2:
            tier_cap = 0.50
            score_w = 0.80
        elif score >= 7.8:
            tier_cap = 0.38
            score_w = 0.62
        else:
            tier_cap = 0.28
            score_w = 0.45
        stake_pct = round(min(tier_cap, max(0.20, full_k * eff_scale * 20.0 * score_w)), 2)
        if p.get("restricted_cap_pct"):
            stake_pct = round(min(stake_pct, float(p["restricted_cap_pct"])), 2)
        raw_stakes.append(stake_pct)

    total = sum(raw_stakes)
    factor = (max_total_bankroll_pct / total) if total > max_total_bankroll_pct and total > 0 else 1.0
    for p, st in zip(bet_picks, raw_stakes):
        adj = round(max(0.15, st * factor), 2)
        p["von_kelly_pct"] = f"{adj:.2f}% (Kelly {eff_scale:.2f}x)"
    for p in picks:
        if str(p.get("action") or "").upper() != "BET" and not p.get("von_kelly_pct"):
            p["von_kelly_pct"] = "0% (Chờ In-Play / Bỏ qua)"
    return picks


def _deterministic_fallback_predict(candidates, kelly_scale):
    """Dự phòng định lượng thuần túy theo đúng League-DNA khi Gemini tạm hết quota."""
    picks = []
    skipped = []
    for c in candidates:
        gid = c["league_dna"]["group_id"]
        if gid == 0:
            skipped.append({"tran_dau": c["tran_dau"], "ly_do": "Trận giao hữu — áp dụng quy tắc cấm cược Pre-match."})
            continue
        score = 6.5
        if c["has_team_dna"]:
            score += 0.8
        if c["rest_under_72h_alert"]:
            score += 0.3
        if c["devig_1x2"].get("golden_rule_1_high_draw"):
            score += 0.4

        if gid == 1:
            keo = "Ưu tiên Cửa Dưới (+0.25/+0.5) hoặc Xỉu 2.5"
            inplay = "Chờ phút 12-15' nếu chưa có bàn; nếu cửa trên bế tắc giữ Xỉu 2.25/2.5."
            score += 0.5
        elif gid == 2:
            keo = "Ưu tiên Chủ Nhà / Cửa Trên (-0.5 / -0.75)"
            inplay = "Chờ phút 12-15' hạ độ -0.25/-0.5 hoặc HT nếu cửa trên ép sân tốt."
            score += 0.5
        elif gid == 3:
            keo = "Chủ Nhà -0.5 hoặc Xỉu 2.25 (tránh chấp sâu -1.0+)"
            inplay = "Nếu H1 0-0 -> giữ Xỉu 2.25 hoặc Chủ -0.25 H2."
            score += 0.4
        elif gid == 4:
            keo = "Ưu tiên Tài Bàn Thắng 2.5 / 2.75"
            inplay = "Chờ phút 12-15' hạ mốc 2.5 nhồi Tài; kích hoạt Cầu nổ bàn phút 60'-90'."
            score += 0.5
        else:
            keo = "Theo dõi In-Play (chưa thuộc 4 nhóm sở trường chính)"
            inplay = "Chờ đội hình chính thức & nhịp 15' đầu mới vào lệnh."

        # Khóa Fallback tĩnh ở WATCH_LIVE để không phát kèo BET giả
        action = "WATCH_LIVE"
        warn_parts = [p for p in (c["rest_under_72h_alert"] or "Kiểm tra đội hình ra sân 45' trước trận.", "Chế độ Fallback tĩnh — chỉ theo dõi (không chốt BET).") if p]
        picks.append({
            "tran_dau": c["tran_dau"],
            "giai_dau": c["giai_dau"],
            "gio_da": c["gio_da"] or c["phut_live"],
            "nhom_dna": c["league_dna"]["group"],
            "keo_chinh": keo,
            "ty_le_odds": c["keo_chau_a"] or c["keo_tai_xiu"] or c["ty_le_1x2"] or "Theo kèo Live",
            "ty_le_odds_num": 1.90,
            "value_edge_pct": 2.0,
            "diem_tin_cay": round(min(7.8, score), 1),
            "von_kelly_pct": "0% (WATCH_LIVE)",
            "action": action,
            "thinking_level": "Tĩnh",
            "adn_hai_doi": f"Nhà: {c['home_dna_text'][:120]} | Khách: {c['away_dna_text'][:120]}",
            "ly_do_chot": f"Đúng sở trường {c['league_dna']['group']}. {c['league_dna']['rule']}",
            "keo_vang_inplay": inplay,
            "canh_bao_bay": " | ".join(warn_parts),
        })
    picks.sort(key=lambda x: float(x.get("diem_tin_cay") or 0), reverse=True)
    picks = _apply_simultaneous_kelly(picks, kelly_scale=kelly_scale)
    return {
        "summary": f"Đã lọc định lượng {len(candidates)} trận theo Bộ Lọc Ưu Điểm Giải Đấu & Kho ADN đội bóng (chế độ định lượng dự phòng).",
        "picks": picks[:8],
        "skipped": skipped[:8],
        "engine": "Quantitative Fallback (League-DNA + Team-DNA)",
        "model_used": "Fallback tĩnh",
        "thinking_level": "Tĩnh",
    }


def _send_gemini_budget_telegram_alert(threshold_pct, summary):
    """Gửi cảnh báo Telegram khi chi phí Gemini tháng chạm mốc 50% / 80% / 95% của $10."""
    try:
        month = summary.get("month", "")
        est = float(summary.get("est_usd") or 0.0)
        lim = float(summary.get("limit_usd") or 10.0)
        pct = float(summary.get("pct") or 0.0)
        fc = int(summary.get("football_calls") or 0)
        oc = int(summary.get("ocr_calls") or 0)
        tc = int(summary.get("trading_calls") or 0)
        if threshold_pct >= 100:
            head = f"🚀 <b>CẢNH BÁO VƯỢT TÍN DỤNG GEMINI (≥${threshold_pct / 10:.0f}.00 / $10.00)</b>"
            action = "Chế độ <b>Helium 24/7 (Không giới hạn)</b> đang chạy vượt mức tín dụng miễn phí $10/tháng. Chuyển lại <code>🧠 Helium</code> hoặc <code>⚡ 3.8 Flash Free</code> trên Web khi muốn dừng phát sinh thêm."
        elif threshold_pct >= 95:
            head = "🛑 <b>KHÓA CỨNG TÍN DỤNG GEMINI (≥95% — $9.50/$10)</b>"
            action = "Đã tạm KHÓA mọi lệnh gọi Gemini API (Bóng đá + OCR + Trading Desk) đến ngày 01 tháng sau để bảo vệ thẻ thanh toán. Bot bóng đá tự lùi về chấm định lượng miễn phí."
        elif threshold_pct >= 80:
            head = "⚠️ <b>CẢNH BÁO TÍN DỤNG GEMINI (≥80% — $8.00/$10)</b>"
            action = "Đã TỰ ĐỘNG HẠ toàn bộ lệnh gọi (kể cả chốt 45p &amp; Trading Desk) sang <code>gemini-3.1-flash-lite</code> để kéo dài thời gian dùng đến cuối tháng."
        else:
            head = "💳 <b>CẢNH BÁO TÍN DỤNG GEMINI (≥50% — $5.00/$10)</b>"
            action = "Bạn đã dùng nửa tín dụng tháng. Hệ thống vẫn chạy bình thường theo Phương án B."
        msg = (
            f"{head}\n"
            f"📅 Tháng: <b>{month}</b>\n"
            f"💰 Ước tính: <b>${est:.2f} / ${lim:.2f}</b> ({pct:.1f}%)\n"
            f"📊 Lượt gọi: Bóng đá <b>{fc}</b> | OCR <b>{oc}</b> | Trading Desk <b>{tc}</b>\n"
            f"➡️ {action}"
        )
        send_telegram_html(msg, broadcast=True)
    except Exception:
        pass


def _is_empty_prompt_val(v):
    return v is None or v == "" or v == [] or v == {}


def _strip_empty_fields(obj):
    """Nén JSON không mất dữ liệu: chỉ bỏ key/phần tử rỗng ('', None, [], {}), giữ nguyên 0, 0.0, False."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if _is_empty_prompt_val(v):
                continue
            cleaned = _strip_empty_fields(v)
            if _is_empty_prompt_val(cleaned):
                continue
            out[k] = cleaned
        return out
    if isinstance(obj, list):
        out = []
        for x in obj:
            if _is_empty_prompt_val(x):
                continue
            cleaned = _strip_empty_fields(x)
            if _is_empty_prompt_val(cleaned):
                continue
            out.append(cleaned)
        return out
    return obj


def _build_prediction_attempts(
    paid_key,
    free_key,
    source="combined",
    pref_model="gemini-helium",
    fallback_model="auto",
    guard_mode="normal",
    cap_reached=False,
    in_helium_hours=True,
    manual_trigger=False,
    night_override=False,
    lite_models=("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
    analysis_free_models=("gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
    key_tier="",
):
    """Xác định thứ tự (api_key, is_free, model_name) và cờ night_auto_downgrade.

    - Tier 'paid': chạy model người dùng chọn (3.5/3.6/3.8/4-hydrogen/helium) trên Paid Key ở luồng chốt kèo / quét tay / live_watch_rescan (tôn trọng khóa cứng $9.50, trần ngày, khung 06h-24h hoặc override đêm nay).
    - Tier 'paid_unlimited': chạy model người dùng chọn trên Paid Key 24/7, vượt khóa cứng $9.50 (vẫn ghi chi phí và bắn cảnh báo Telegram $10/$15/$20/$30).
    - Tier 'free': chạy model người dùng chọn trước trên Free Key ($0), lỗi/hết quota mới rơi sang fallback_model / chuỗi Free còn lại (hoặc Paid cùng model đang chọn nếu chọn free_then_paid).
    - Xem trước tự động (non-45m, không phải chạy tay) -> dùng flash-lite Free Key để giữ trọn quota model phân tích cho chốt kèo.
    """
    is_final_45m = (
        str(source or "").strip().lower()
        in ("prematch_45m_final", "selected_manual", "aiscore", "live_watch_rescan")
        or bool(manual_trigger)
    )
    tier, pref = _normalize_model_selection(key_tier, pref_model)
    fb = str(fallback_model or "auto").strip().lower()
    paid_hours_allowed = bool(in_helium_hours) or bool(manual_trigger) or bool(night_override)
    night_auto_downgrade = False
    attempts = []

    def _add(uk, is_fr, mod_name):
        if not uk or not mod_name:
            return
        entry = (uk, bool(is_fr), str(mod_name))
        if entry not in attempts:
            attempts.append(entry)

    lite_list = tuple(lite_models or ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"))
    base_analysis = list(analysis_free_models or ("gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"))
    allowed_fb_non_auto = ("gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
    if fb != "auto" and fb in allowed_fb_non_auto:
        free_fallback_list = [fb] + [m for m in base_analysis if m != fb]
    else:
        free_fallback_list = list(base_analysis)

    if is_final_45m:
        if tier == "paid_unlimited" and paid_key:
            _add(paid_key, False, pref)
            if free_key:
                for m in free_fallback_list:
                    _add(free_key, True, m)
        elif tier == "paid":
            if paid_hours_allowed and guard_mode == "normal" and not cap_reached and paid_key:
                _add(paid_key, False, pref)
                if free_key:
                    for m in free_fallback_list:
                        _add(free_key, True, m)
            else:
                if not paid_hours_allowed:
                    night_auto_downgrade = True
                if fb in ("free_then_paid", "free_then_helium"):
                    main_free_only = [m for m in base_analysis if "lite" not in m.lower()]
                    lite_tail = [m for m in base_analysis if "lite" in m.lower()]
                    if pref in main_free_only:
                        main_ordered = [pref] + [m for m in main_free_only if m != pref]
                    else:
                        main_ordered = main_free_only
                    if free_key:
                        for m in main_ordered:
                            _add(free_key, True, m)
                    if paid_key and guard_mode != "hard_stop":
                        _add(paid_key, False, pref)
                    if free_key:
                        for m in lite_tail:
                            _add(free_key, True, m)
                elif free_key:
                    for m in free_fallback_list:
                        _add(free_key, True, m)
                elif paid_key and guard_mode != "hard_stop":
                    _add(paid_key, False, free_fallback_list[0])
        else:
            # tier == "free"
            if fb in ("free_then_paid", "free_then_helium"):
                main_free_only = [m for m in base_analysis if "lite" not in m.lower()]
                lite_tail = [m for m in base_analysis if "lite" in m.lower()]
                if "lite" not in pref.lower():
                    main_ordered = [pref] + [m for m in main_free_only if m != pref]
                    lite_ordered = lite_tail
                else:
                    main_ordered = main_free_only
                    lite_ordered = [pref] + [m for m in lite_tail if m != pref]
                if free_key:
                    for m in main_ordered:
                        _add(free_key, True, m)
                if paid_key and guard_mode != "hard_stop":
                    _add(paid_key, False, pref)
                if free_key:
                    for m in lite_ordered:
                        _add(free_key, True, m)
            elif free_key:
                ordered = [pref]
                if fb != "auto" and fb in allowed_fb_non_auto and fb != pref:
                    ordered.append(fb)
                for m in base_analysis:
                    if m not in ordered:
                        ordered.append(m)
                for m in ordered:
                    _add(free_key, True, m)
            elif paid_key and guard_mode != "hard_stop":
                _add(paid_key, False, pref)
    else:
        if free_key:
            for m in lite_list:
                _add(free_key, True, m)
        elif paid_key and guard_mode != "hard_stop":
            for m in lite_list:
                _add(paid_key, False, m)
    return attempts, night_auto_downgrade


def _call_gemini_prediction(candidates, golden_rules, kelly_scale, drawdown_note, api_key="", source="combined", manual_trigger=False):
    paid_key = ldp.resolve_gemini_api_key(api_key)
    free_key = getattr(ldp, "resolve_gemini_free_api_key", lambda: "")()
    if not paid_key and not free_key:
        raise RuntimeError("Chưa cấu hình GEMINI_API_KEY")
    from google import genai
    from google.genai import types

    rules_brief = [
        f"#{r.get('STT','')}: {r.get('Chủ Đề Chiến Thuật','')} -> {r.get('Nguyên Nhân Cốt Lõi','')}"
        for r in (golden_rules or [])[:15]
        if r.get("Chủ Đề Chiến Thuật")
    ]

    sys_instruction = f"""Bạn là chuyên gia phân tích định lượng bóng đá thực chiến vận hành theo đúng kỹ năng `bong-da` (League-DNA Selective Filtering + Raw Data & Odds Reading + Team-DNA + Simultaneous Fractional Kelly).

NGUYÊN TẮC BẮT BUỘC:
1. Chỉ dùng dữ liệu thô, tỷ lệ kèo (Opening/Live), Fair Odds và Hồ Sơ ADN 2 đội được cung cấp bên dưới. KHÔNG bịa số liệu, KHÔNG dùng dự đoán của website tipster.
2. Áp dụng triệt để 4 Nhóm Sở Trường League-DNA:
   - Nhóm 1 (J-League, K-League, La Liga 2, Ligue 2, Argentina, League Two): Ưu tiên Xỉu 2.25/2.5 (O/U); kèo Chấp (AH) ở Nhóm 1 có tỷ lệ thắng thấp nên CHỈ chốt BET khi điểm >= 8.8/10 + ADN dày (>= 2T) + đồng thuận 2 chiều rõ ràng (còn lại chuyển WATCH_LIVE).
   - Nhóm 2 (Premier League, Championship, Serie A, La Liga, Eredivisie, Primeira Liga, Süper Lig, Brazil Serie A, Pro League): Thị trường châu Á rất sắc -> ưu tiên đánh giá Tài/Xỉu (O/U) trước; kèo Chấp (AH) ở Nhóm 2 CHỈ chốt BET khi đạt >= 8.8/10 + ADN ổn định + dòng tiền thuận chiều (dưới 8.8 chuyển WATCH_LIVE chờ nhịp 15' đầu).
   - Nhóm 3 (V.League 1, Serie B Ý/Brazil, Hy Lạp, Romania, Ba Lan): Chỉ chọn Chủ -0.5 hoặc Xỉu 2.25, loại bỏ chấp sâu -1.0+.
   - Nhóm 4 (A-League, MLS, Bundesliga 1/2, Eerste Divisie, Thụy Sĩ, Áo, Đan Mạch, Na Uy, Thụy Điển): Ưu tiên Tài 2.5/2.75 & Tài In-Play 60'-90'.
3. HIỂU ĐÚNG NHÓM THỐNG KÊ 1 BÊN ĐỘI BÓNG TRONG BẢNG XU HƯỚNG 10T AISCORE ("Trên/Dưới 2.5 bàn", "Dưới 4.5 thẻ", "Dưới 10.5 phạt góc" có nhãn [riêng từng đội, KHÔNG phải tổng 2 đội], và trường goc_the_10t_rieng_1doi):
   - Các chỉ số này CHỈ đo riêng 1 đội bóng, KHÔNG phải tổng 2 đội trong trận -> KHÔNG ĐƯỢC dùng làm căn cứ chính, và TUYỆT ĐỐI KHÔNG suy luận ngược kiểu "Trên 2.5 bàn: 0/10 => đội này đá Xỉu 2.5" hay "Dưới 10.5 góc: 10/10 => trận Xỉu góc" (vì 1 đội thua 1-3 hay hòa 2-2 vẫn có Trên 2.5 bàn riêng = 0/10).
   - CHỈ ĐƯỢC dùng làm tín hiệu tham khảo phụ trong trường hợp cực hiếm khi CẢ 2 ĐỘI CÙNG VƯỢT MỐC RẤT CAO RIÊNG LẺ (VD: cả 2 đội đều đạt Trên 2.5 bàn riêng rất cao >= 6/10 mỗi bên, hoặc góc riêng cả 2 bên đều rất cao -> củng cố thêm chiều Tài bàn/Tài góc).
   - Căn cứ CHÍNH để đánh giá Tài/Xỉu bàn thắng vẫn phải là: tỷ số thực tế & tổng BT+SBT (5T/10T/Sân nhà/Sân khách), thống kê Tài/Xỉu từng trận (Thang_Thua_Tai_Xiu_Nha/Khach/H2H), biến động kèo O/U (Mở->Live) và Hồ sơ ADN thực chiến; phạt góc chủ yếu theo ADN Phạt Góc & kịch bản Hawkes In-Play.
4. Chiết khấu 8-15% nếu có cờ nghỉ < 72h hoặc vắng trụ cột. Cấm kèo Pre-match cho trận Giao Hữu. Sẵn sàng đặt action="NO_BET" hoặc "WATCH_LIVE" nếu không đạt Value Edge >= +4% hoặc thiếu Đồng Thuận Hai Chiều.
5. Quản trị vốn hiện tại: xem dòng `TRẠNG THÁI QUẢN TRỊ VỐN HIỆN TẠI` trong dữ liệu đầu vào (áp dụng Kelly phân tầng an toàn 0.25x, trần 0.30%-0.65%/kèo theo điểm tin cậy).
6. BỘ LỌC DÒNG TIỀN & RLM (CỰC KỲ QUAN TRỌNG — KHÔNG HIỂU NGƯỢC):
   - Khi kèo Tài/Xỉu (O/U) TỤT mốc từ Mở -> Live (VD: 3.5 -> 3.0 hoặc 2.75 -> 2.25) và odds Xỉu giảm mạnh: DÒNG TIỀN LỚN ĐANG ĐÈ XỈU. TUYỆT ĐỐI KHÔNG gọi đó là "giá đẹp để vào Tài"! Phải hạ bậc xuống WATCH_LIVE hoặc bỏ qua Tài pre-match nếu không có dữ kiện ngược chiều áp đảo.
   - Khi kèo chấp (AH) lùi mốc (VD: -1.25 -> -1.0): bắt buộc đối chiếu tỷ lệ ghi bàn & thắng/thua kèo H2H của cửa dưới. Nếu cửa dưới có tỷ lệ ghi bàn 0% hoặc thua kèo H2H rất nặng (<30%), không tự tin chốt mạnh cửa dưới pre-match.
7. TÁCH BẠCH TUYỆT ĐỐI MỐC THỐNG KÊ (KHÔNG GHÉP CHÉO SỐ LIỆU):
   - Khi trích dẫn số bàn thắng/bàn thua, PHẢI ghi rõ thuộc cửa sổ nào: "5T gần nhất", "10T xu hướng", "4-6T sân nhà/khách gần nhất", hay "H2H". Tuyệt đối không lấy SBT của 5T gán thành 4T sân khách hoặc ngược lại.
8. KỶ LUẬT ODDS THẤP & IN-PLAY:
   - Nếu odds < 1.80, biên lợi nhuận mỏng → siết chặt Value Edge (không thổi phồng Edge > +5%) và ưu tiên giảm vốn hoặc chờ In-Play.
   - KHÔNG khuyên "nhồi Xỉu ở phút 30' nếu vẫn 0-0" khi mốc dễ sập xuống 1.5/1.75 (dễ gãy cả 2 nhịp nếu nổ 2 bàn hiệp 2). Ưu tiên kịch bản bất đối xứng (VD: Tài góc Hawkes khi cửa dưới dẫn bàn hoặc đội mạnh bị ép).
9. ƯU TIÊN TÀI/XỈU (O/U) TRƯỚC HANDICAP (AH):
   - Dữ liệu thực tế cho thấy O/U (WR 56.9%, +7.07u) vượt trội Handicap (WR 51.1%, -3.10u). Khi cùng một trận có cả kèo Chấp lẫn kèo O/U đạt Edge hợp lệ, PHẢI ưu tiên chốt O/U thay vì cố chọn Handicap. Chỉ chọn Handicap khi có Two-Way Alignment rõ ràng & điểm >= 8.5/10 (riêng Nhóm 1 & Nhóm 2 yêu cầu AH >= 8.8/10).
10. PHÁT HIỆN NGHỊCH LÝ 1X2 NGƯỢC CHIỀU AH (BẪY CHẤP SÂU):
   - Nếu kèo chấp (AH) ép sâu hơn (VD: 0 -> -0/0.5 hoặc -0.5/1 -> -1/1.5) nhưng odds 1X2 của cùng cửa đó lại TĂNG ngược (VD: 1.57 -> 1.62 hoặc 1.97 -> 2.20): đây là bẫy dòng tiền. TUYỆT ĐỐI KHÔNG tự tin vào kèo chấp pre-match — phải hạ xuống WATCH_LIVE hoặc chuyển sang đánh giá O/U.
11. PHONG ĐỘ HIỆN TẠI & ODDS THỜI GIAN THỰC CAO HƠN ADN CŨ:
   - Không bám máy móc rule cứng trong kho ADN cũ nếu phong độ sân nhà/khách hiện tại đang trái ngược mạnh (VD: đối thủ thắng kèo sân nhà >= 70% hoặc chuỗi bất bại >= 5 trận). Phong độ gần đây + biến động dòng tiền thực tế luôn được ưu tiên kiểm định lại trước khi chốt kèo.
12. TRỌNG SỐ THEO ĐỘ ỔN ĐỊNH ADN (CHỐNG BẪY MẪU MỎNG):
   - Nếu đội bóng gắn nhãn "MẪU MỎNG, CHỈ THAM KHẢO" (< 55/100 hoặc 1T): KHÔNG dùng ADN 1 trận để cãi kèo thị trường/dòng tiền hay đẩy điểm lên >= 8.0; bám chủ yếu vào Shin Fair %, biến động odds và phong độ 10T AiScore.
   - Chỉ đặt trọng số cao cho ADN Kèo Chấp / Bàn / Góc / Kim Chỉ Nam khi hồ sơ đạt "Ổn định" (>= 55/100, >= 2T) hoặc "Rất ổn định" (>= 75/100, >= 3T).
13. TẬN DỤNG CHỈ SỐ TÍNH SẴN (quant_precalc) & ĐỘI HÌNH (doi_hinh):
   - Trường `quant_precalc` đã tính sẵn bằng Python độ dịch chuyển kèo (`ou_delta`, `ah_delta`), biên nhà cái (`ou_vig_pct`, `ah_vig_pct`), tổng bàn trung bình & tỷ lệ vượt mốc O/U Live từ 6T gần nhất (`recent_avg_total_goals`, `recent_over_at_live_ou`) và cờ chất lượng (`data_quality_flags`).
   - Ưu tiên bám số liệu đã tính sẵn này (không tự nhẩm sai) kết hợp `doi_hinh` (nếu có); nếu gặp cờ `EARLY_SEASON(<3T)`, `HIGH_VIG(>7.5%)` hoặc `MISSING_LIVE_ODDS` thì hạ sang `WATCH_LIVE`.

MỘT SỐ QUY TẮC VÀNG ĐÚC KẾT TỪ KHO LỊCH SỬ:
{json.dumps(rules_brief, ensure_ascii=False, separators=(",", ":"))}

Hãy trả về DUY NHẤT 1 JSON object hợp lệ (tiếng Việt súc tích, dễ đọc trên điện thoại & Telegram) theo đúng cấu trúc sau:
{{
  "summary": "Tóm tắt ngắn gọn 2-3 câu về bức tranh kèo hôm nay, số trận đạt chuẩn League-DNA và chiến lược vốn.",
  "picks": [
    {{
      "tran_dau": "Đội A vs Đội B",
      "giai_dau": "Tên giải",
      "gio_da": "Giờ đá hoặc Phút Live",
      "nhom_dna": "Nhóm sở trường League-DNA",
      "keo_chinh": "Kèo cụ thể (VD: Cửa Dưới +0.5 FT / Xỉu 2.5 FT / Chủ -0.5 FT / Tài 2.75 FT)",
      "ty_le_odds": "VD: 1.92",
      "ty_le_odds_num": 1.92,
      "value_edge_pct": 5.2,
      "diem_tin_cay": 8.2,
      "action": "BET hoặc WATCH_LIVE",
      "adn_hai_doi": "Tóm tắt ngắn gọn ADN 2 đội từ kho (nếu có) & đối chiếu đồng thuận 2 chiều",
      "ly_do_chot": "Lý do định lượng + biến động kèo + dòng tiền ngắn gọn, sắc bén",
      "keo_vang_inplay": "Kịch bản vào lệnh In-Play (phút 12-15', HT, 60-65' hoặc góc Hawkes)",
      "canh_bao_bay": "Cảnh báo bẫy kèo / mật độ <72h / đội hình cần kiểm tra"
    }}
  ],
  "skipped": [
    {{
      "tran_dau": "Đội X vs Đội Y",
      "ly_do": "Lý do bỏ qua (NO-BET)"
    }}
  ]
}}
Chỉ xếp vào `picks` những trận thực sự đáng chú ý (tối đa 8 trận, sắp theo `diem_tin_cay` giảm dần). Các trận không đủ lợi thế đưa vào `skipped`."""

    compact_cands = _strip_empty_fields(candidates)
    prompt = (
        f"TRẠNG THÁI QUẢN TRỊ VỐN HIỆN TẠI: {drawdown_note}\n"
        f"DỮ LIỆU CÁC TRẬN CẦN PHÂN TÍCH (ĐÃ GẮN SẴN HỒ SƠ ADN TỪ GOOGLE SHEET):\n"
        f"{json.dumps(compact_cands, ensure_ascii=False, separators=(',', ':'))}"
    )

    now_ts = time.time()
    guard_mode = getattr(ldp, "get_monthly_gemini_guard_mode", lambda: "normal")()
    cap_reached = bool(getattr(ldp, "is_daily_flash_cap_reached", lambda: False)())
    cfg = load_bot_config()
    pref_tier = str(cfg.get("primary_key_tier") or "").strip().lower()
    pref_model = str(cfg.get("primary_model") or "gemini-helium").strip().lower()
    fallback_model = str(cfg.get("fallback_model") or "auto").strip().lower()
    in_helium_hours = bool(getattr(ldp, "is_helium_active_hours_vn", lambda: True)())
    today_vn = getattr(ldp, "today_vn_date_str", lambda: datetime.now().strftime("%Y-%m-%d"))()
    night_override = (str(cfg.get("night_helium_override_date") or "").strip() == today_vn)
    lite_models = getattr(ldp, "GEMINI_PREVIEW_MODELS", ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"))
    analysis_free_models = getattr(ldp, "GEMINI_ANALYSIS_FREE_MODELS", ("gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"))
    attempts, night_auto_downgrade = _build_prediction_attempts(
        paid_key=paid_key,
        free_key=free_key,
        source=source,
        pref_model=pref_model,
        fallback_model=fallback_model,
        guard_mode=guard_mode,
        cap_reached=cap_reached,
        in_helium_hours=in_helium_hours,
        manual_trigger=manual_trigger,
        night_override=night_override,
        lite_models=lite_models,
        analysis_free_models=analysis_free_models,
        key_tier=pref_tier,
    )
    if not attempts:
        raise RuntimeError("Đã chạm trần tín dụng Gemini $9.50/$10.00 tháng này — tự chuyển sang chấm định lượng miễn phí đến ngày 01 tháng sau.")
    with ldp._GEMINI_LOCK:
        active_attempts = [
            (uk, is_fr, m) for uk, is_fr, m in attempts
            if ldp._GEMINI_MODEL_COOLDOWN.get((ldp.mask_secret(uk), m), 0.0) <= now_ts
        ]
    if not active_attempts:
        raise RuntimeError("Các model Gemini đang hết hạn mức tạm thời.")
    clients_by_key = {}
    resp = None
    used_model = ""
    used_free = False
    used_thinking_level = ""
    last_err = None
    _req_timeout_ms = 35000 if str(source or "").lower() == "live_watch_rescan" else 90000
    for use_key, is_free, cand_model in active_attempts:
        try:
            client = clients_by_key.get(use_key)
            if client is None:
                client = genai.Client(
                    api_key=use_key,
                    http_options=types.HttpOptions(
                        timeout=_req_timeout_ms,
                        retry_options=types.HttpRetryOptions(attempts=1),
                    ),
                )
                clients_by_key[use_key] = client
            cfg_kwargs = {
                "system_instruction": sys_instruction,
                "response_mime_type": "application/json",
                "temperature": 0.0,
                "max_output_tokens": getattr(ldp, "GEMINI_PREDICT_MAX_OUTPUT_TOKENS", 65536),
            }
            cand_tl_label = "Tắt (Lite)"
            if "lite" not in cand_model.lower():
                t_level = (
                    getattr(ldp, "GEMINI_HELIUM_THINKING_LEVEL", "")
                    if "helium" in cand_model.lower()
                    else getattr(ldp, "GEMINI_THINKING_LEVEL", "")
                )
                if t_level:
                    cfg_kwargs["thinking_config"] = types.ThinkingConfig(
                        thinking_level=t_level
                    )
                    cand_tl_label = str(t_level).strip().upper()
                else:
                    cand_tl_label = "Dynamic"
            resp = client.models.generate_content(
                model=cand_model,
                contents=prompt,
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
            used_model = cand_model
            used_free = is_free
            used_thinking_level = cand_tl_label
            if hasattr(ldp, "record_gemini_usage"):
                ldp.record_gemini_usage(
                    used_model,
                    getattr(resp, "usage_metadata", None),
                    task="predict",
                    service="football",
                    alert_fn=_send_gemini_budget_telegram_alert,
                    is_free_tier=used_free,
                )
            if not (getattr(resp, "text", None) or "").strip():
                last_err = RuntimeError(f"Model {cand_model} trả về rỗng (hết output tokens)")
                resp = None
                continue
            break
        except Exception as ex:
            last_err = ex
            err_s = str(ex)
            if ldp._is_retryable_model_error(err_s):
                cd = ldp._cooldown_seconds_for_error(err_s)
                with ldp._GEMINI_LOCK:
                    ldp._GEMINI_MODEL_COOLDOWN[(ldp.mask_secret(use_key), cand_model)] = time.time() + cd
                continue
            raise
    if resp is None:
        raise RuntimeError(ldp._short_gemini_err(last_err))

    parsed = json.loads((resp.text or "").strip())
    if not isinstance(parsed, dict):
        raise ValueError("Gemini không trả về JSON hợp lệ.")
    picks = parsed.get("picks") or []
    picks = _apply_rlm_guardrails(picks, candidates)
    picks = _dedupe_picks_one_per_match(picks)
    if "3.1-flash-lite" in str(used_model or "").lower():
        for pk in picks:
            if not isinstance(pk, dict):
                continue
            pk["action"] = "WATCH_LIVE"
            if float(pk.get("diem_tin_cay") or 0) >= 8.0:
                pk["diem_tin_cay"] = 7.8
            note_31 = "Fallback 3.1-flash-lite — khóa ở WATCH_LIVE (không phát kèo BET)."
            old_warn = str(pk.get("canh_bao_bay") or "").strip()
            if note_31 not in old_warn:
                pk["canh_bao_bay"] = f"{old_warn} | {note_31}" if old_warn else note_31
    picks = _apply_simultaneous_kelly(picks, kelly_scale=kelly_scale)
    model_label = f"{used_model} • Free" if used_free else f"{used_model} • Paid"
    for pk in picks:
        if isinstance(pk, dict):
            pk["model_used"] = model_label
            pk["thinking_level"] = used_thinking_level
    parsed["picks"] = picks
    parsed["skipped"] = parsed.get("skipped") or []
    parsed["model_used"] = model_label
    parsed["thinking_level"] = used_thinking_level
    parsed["engine"] = (
        f"Gemini Quant ({used_model} • Free 00h-06h) + League-DNA Tracker"
        if (used_free and night_auto_downgrade)
        else (
            f"Gemini Quant ({used_model} • Free) + League-DNA Tracker"
            if used_free
            else f"Gemini Quant ({used_model} • Paid) + League-DNA Tracker"
        )
    )
    return parsed


def _get_sqlite_dna_counts():
    """Đọc số đội ADN duy nhất thực tế từ SQLite team_dna theo nguồn (curated, auto, bot_accumulated)."""
    try:
        conn = _get_db_conn()
        try:
            rows = conn.execute("SELECT source, COUNT(*) FROM team_dna GROUP BY source").fetchall()
        finally:
            conn.close()
        counts = {str(src or ""): int(cnt or 0) for src, cnt in rows}
        return (
            counts.get("curated", 0),
            counts.get("auto", 0),
            counts.get("bot_accumulated", 0),
        )
    except Exception:
        return (0, 0, 0)


def format_report_and_telegram(result, warehouse_stats, drawdown_note):
    """Tạo bản báo cáo Text (hiển thị Web/Copy) và bản HTML đẹp mắt gửi Telegram chung với Trading Desk."""
    now_vn = datetime.now().strftime("%d/%m/%Y %H:%M")
    picks = result.get("picks") or []
    skipped = result.get("skipped") or []
    summary = str(result.get("summary") or "").strip()
    engine = str(result.get("engine") or "").strip()
    db_cur, db_auto, db_bot = _get_sqlite_dna_counts()
    db_total = db_cur + db_auto + db_bot
    if db_total > 0:
        dna_cnt = db_total
        dna_breakdown = f"{db_cur} tuyển chọn + {db_auto} tự động + {db_bot} Bot tích lũy"
    else:
        dna_cnt = int(warehouse_stats.get("curated_teams") or 0) + int(warehouse_stats.get("auto_teams") or 0)
        dna_breakdown = f"{warehouse_stats.get('curated_teams',0)} tuyển chọn + {warehouse_stats.get('auto_teams',0)} tự động"

    e = html_lib.escape
    tg_lines = [
        f"⚽ <b>BOT DỰ ĐOÁN BÓNG ĐÁ — LEAGUE-DNA</b>",
        f"🕒 <i>{e(now_vn)}</i> | 🧬 Kho ADN: <b>{dna_cnt} đội</b>",
        f"💰 Vốn: <i>{e(drawdown_note)}</i>",
    ]
    if summary:
        tg_lines.append(f"\n📌 {e(summary)}")

    if not picks:
        tg_lines.append("\n🛡️ <b>NO-BET:</b> Chưa có trận nào đạt chuẩn Value Edge & League-DNA. Bảo toàn vốn chờ kèo In-Play.")
    else:
        for i, p in enumerate(picks, 1):
            act = str(p.get("action") or "WATCH_LIVE").upper()
            sc = float(p.get("diem_tin_cay") or 0.0)
            tier = str(p.get("tier_label") or ("BET CHÍNH" if (act == "BET" and sc >= 8.0) else ("CANH LIVE / VỐN NHỎ" if act == "BET" else "THEO DÕI LIVE")))
            if tier == "BET CHÍNH":
                icon = "🔥"
            elif tier == "CANH LIVE / VỐN NHỎ":
                icon = "🟡"
            else:
                icon = "👀"
            tag = tier
            shin_note = ""
            if p.get("p_shin_fair") and p.get("breakeven_p"):
                shin_note = f" | Shin Fair: <b>{float(p['p_shin_fair'])*100:.1f}%</b> (BE {float(p['breakeven_p'])*100:.1f}%)"
            tg_lines.append(
                f"\n{icon} <b>#{i} [{tag}] {e(p.get('tran_dau',''))}</b>\n"
                f"🏆 {e(p.get('giai_dau',''))} | ⏰ {e(p.get('gio_da',''))}\n"
                f"🎯 <b>Kèo:</b> <code>{e(p.get('keo_chinh',''))}</code> (Odds: {e(str(p.get('ty_le_odds','')))})\n"
                f"📊 Điểm: <b>{e(str(p.get('diem_tin_cay','')))}/10</b> | Edge: <b>+{e(str(p.get('value_edge_pct','')))}%</b> | Vốn: <b>{e(str(p.get('von_kelly_pct','')))}</b>{shin_note}\n"
                f"🧬 <b>ADN:</b> {e(p.get('adn_hai_doi',''))}\n"
                f"💡 <b>Lý do:</b> {e(p.get('ly_do_chot',''))}\n"
                f"⚡ <b>In-Play:</b> {e(p.get('keo_vang_inplay',''))}"
            )
            if p.get("canh_bao_bay"):
                tg_lines.append(f"⚠️ <i>Lưu ý: {e(p.get('canh_bao_bay',''))}</i>")

    if skipped:
        skip_names = ", ".join(str(s.get("tran_dau") or "") for s in skipped[:6] if s.get("tran_dau"))
        if skip_names:
            tg_lines.append(f"\n🚫 <b>Bỏ qua (NO-BET):</b> {e(skip_names)}")

    tg_lines.append(f"\n🤖 <i>{e(engine)}</i> | <a href=\"{LEAGUE_DNA_SHEET_URL}\">Mở League-DNA Sheet</a>")
    tg_html = "\n".join(tg_lines)

    # Plain-text report for Web UI / Copy
    txt_lines = [
        f"=== BOT DỰ ĐOÁN BÓNG ĐÁ (LEAGUE-DNA) — {now_vn} ===",
        f"Kho ADN: {dna_cnt} đội ({dna_breakdown}) | {warehouse_stats.get('golden_rules',0)} Quy Tắc Vàng",
        f"Quản trị vốn: {drawdown_note}",
        f"Engine: {engine}",
        "",
        summary,
        "",
    ]
    for i, p in enumerate(picks, 1):
        txt_lines.append(
            f"#{i} [{p.get('action','')}] {p.get('tran_dau','')} ({p.get('giai_dau','')} | {p.get('gio_da','')})\n"
            f"   - Nhóm DNA: {p.get('nhom_dna','')}\n"
            f"   - Kèo chính: {p.get('keo_chinh','')} | Odds: {p.get('ty_le_odds','')} | Edge: +{p.get('value_edge_pct','')}% | Điểm: {p.get('diem_tin_cay','')}/10 | Vốn: {p.get('von_kelly_pct','')}\n"
            f"   - ADN 2 đội: {p.get('adn_hai_doi','')}\n"
            f"   - Lý do: {p.get('ly_do_chot','')}\n"
            f"   - Kèo Vàng In-Play: {p.get('keo_vang_inplay','')}\n"
            f"   - Cảnh báo: {p.get('canh_bao_bay','')}"
        )
    if skipped:
        txt_lines.append("\n--- BỎ QUA (NO-BET) ---")
        for s in skipped:
            txt_lines.append(f"- {s.get('tran_dau','')}: {s.get('ly_do','')}")

    return "\n".join(txt_lines), tg_html


def run_football_prediction(
    source="combined",
    sync_sheet_first=False,
    send_telegram=False,
    max_matches=12,
    live_rows=None,
    ldplayer_rows=None,
    min_score_telegram=0.0,
    dedup_telegram=False,
    manual_trigger=False,
):
    """Chạy trọn quy trình dự đoán bóng đá: Nạp ADN cục bộ (SQLite) -> Lọc League-DNA -> Gemini/Quant -> Lưu state -> Gửi Telegram."""
    warehouse = load_dna_cache()
    sync_err = ""
    if sync_sheet_first:
        try:
            warehouse = sync_dna_warehouse()
        except Exception as ex:
            sync_err = str(ex)

    golden_rules = _load_db_golden_rules() or (warehouse.get("golden_rules") or [])
    warehouse.setdefault("stats", {})["golden_rules"] = len(golden_rules)
    stats = warehouse.get("stats") or {}
    kelly_scale, dd_note, _ = _compute_drawdown_kelly_from_db(warehouse.get("recent_journal") or [])
    effective_max = max(int(max_matches or 12), len(ldplayer_rows) if ldplayer_rows is not None else 0)
    candidates = collect_candidate_matches(
        source=source,
        warehouse=warehouse,
        live_rows=live_rows,
        ldplayer_rows=ldplayer_rows,
        max_matches=effective_max,
    )
    if not candidates:
        raise RuntimeError(
            "Chưa có dữ liệu trận đấu nào để dự đoán (hãy quét App AiScore trước)."
            + (f" [Lỗi sync Sheet: {sync_err}]" if sync_err else "")
        )

    batch_size = 10
    if len(candidates) <= batch_size:
        try:
            res = _call_gemini_prediction(
                candidates=candidates,
                golden_rules=golden_rules,
                kelly_scale=kelly_scale,
                drawdown_note=dd_note,
                source=source,
                manual_trigger=manual_trigger,
            )
        except Exception as gem_ex:
            res = _deterministic_fallback_predict(candidates, kelly_scale=kelly_scale)
            res["summary"] = f"{res['summary']} (Gemini tạm bận: {ldp._short_gemini_err(gem_ex)})"
    else:
        chunks = [candidates[i:i + batch_size] for i in range(0, len(candidates), batch_size)]
        merged_picks = []
        merged_skipped = []
        summaries = []
        engines = []
        models = []
        thinking_levels = []
        for idx, chunk in enumerate(chunks, 1):
            try:
                cres = _call_gemini_prediction(
                    candidates=chunk,
                    golden_rules=golden_rules,
                    kelly_scale=kelly_scale,
                    drawdown_note=dd_note,
                    source=source,
                    manual_trigger=manual_trigger,
                )
            except Exception as gem_ex:
                cres = _deterministic_fallback_predict(chunk, kelly_scale=kelly_scale)
                cres["summary"] = f"Lô {idx}: {cres['summary']} (Gemini tạm bận: {ldp._short_gemini_err(gem_ex)})"
            merged_picks.extend(cres.get("picks") or [])
            merged_skipped.extend(cres.get("skipped") or [])
            if cres.get("summary"):
                summaries.append(str(cres["summary"]).strip())
            if cres.get("engine") and cres["engine"] not in engines:
                engines.append(str(cres["engine"]))
            if cres.get("model_used") and cres["model_used"] not in models:
                models.append(str(cres["model_used"]))
            if cres.get("thinking_level") and cres["thinking_level"] not in thinking_levels:
                thinking_levels.append(str(cres["thinking_level"]))
        merged_picks = _dedupe_picks_one_per_match(merged_picks)
        merged_picks = _apply_simultaneous_kelly(merged_picks, kelly_scale=kelly_scale)
        merged_picks.sort(key=lambda x: float(x.get("diem_tin_cay") or 0), reverse=True)
        res = {
            "summary": f"[Phân tích đủ {len(candidates)} trận / {len(chunks)} lô] " + " | ".join(summaries),
            "picks": merged_picks,
            "skipped": merged_skipped,
            "engine": " + ".join(engines) if engines else "",
            "model_used": ", ".join(models) if models else "",
            "thinking_level": ", ".join(thinking_levels) if thinking_levels else "",
        }

    report_text, tg_html = format_report_and_telegram(res, stats, dd_note)

    state = load_bot_state()
    state.update({
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": source,
        "summary": res.get("summary", ""),
        "picks": res.get("picks") or [],
        "skipped": res.get("skipped") or [],
        "report_text": report_text,
        "telegram_html": tg_html,
        "kelly_scale": kelly_scale,
        "drawdown_note": dd_note,
        "engine": res.get("engine", ""),
        "sync_warning": sync_err,
        "candidates_count": len(candidates),
    })

    # Đánh dấu các kèo vừa quét từ trận Đang diễn ra (Live) để thay thế kết quả chờ Live & tính vốn theo quy tắc TG Live
    _live_cand_keys = set()
    for _c in (candidates or []):
        _pm = str(_c.get("phut_live") or "").strip()
        _st_c = str(_c.get("trang_thai") or "").strip().lower()
        if (
            re.search(r"\d", _pm)
            or any(k in _pm.upper() for k in ("HT", "LIVE", "NGHỈ"))
            or any(k in _st_c for k in ("đang diễn ra", "live", "in-play", "nghỉ giữa", "hiệp 1", "hiệp 2"))
        ):
            _hc = normalize_team_name(canonicalize_team_name(_c.get("home") or ""))
            _ac = normalize_team_name(canonicalize_team_name(_c.get("away") or ""))
            if _hc and _ac:
                _live_cand_keys.add((_hc, _ac))
    if _live_cand_keys:
        for _pk in (state.get("picks") or []):
            _hp, _ap = _split_home_away(_pk.get("tran_dau") or "")
            if (normalize_team_name(canonicalize_team_name(_hp)), normalize_team_name(canonicalize_team_name(_ap))) in _live_cand_keys:
                _pk["is_live"] = True

    tg_result = None
    if send_telegram:
        today = datetime.now().strftime("%Y-%m-%d")
        sent_keys = state.get("sent_keys") or {}
        cfg_tg = load_bot_config()
        ou_min = float(min_score_telegram) if (min_score_telegram and float(min_score_telegram) > 0) else float(cfg_tg.get("min_score_telegram") or 8.0)
        ah_min = float(cfg_tg.get("min_score_ah_telegram") or 8.5)
        live_min = float(cfg_tg.get("min_score_live_telegram") or 7.6)
        ou_lbl = "Tắt" if ou_min >= 99.0 else f"≥{ou_min:.1f}"
        ah_lbl = "Tắt" if ah_min >= 99.0 else (">8.5" if abs(ah_min - 8.6) < 0.01 else f"≥{ah_min:.1f}")
        live_lbl = "Tắt" if live_min >= 99.0 else f"≥{live_min:.1f}"
        tg_rule_lbl = f"O/U {ou_lbl} | AH/1X2 {ah_lbl} | Live {live_lbl}"
        eligible = []
        for p in state["picks"]:
            act = str(p.get("action") or "").upper()
            sc = float(p.get("diem_tin_cay") or 0)
            keo_low = str(p.get("keo_chinh") or "").strip().lower()
            is_live_p = bool(p.get("is_live"))
            mkt = _classify_market_type(p.get("keo_chinh"))
            is_ou = (mkt == "Tài Xỉu bàn thắng (O/U)")
            warn_s = str(p.get("canh_bao_bay") or "")
            if is_live_p:
                if live_min >= 99.0 or sc < live_min or act == "NO_BET":
                    continue
                if keo_low.startswith("chưa vào") or keo_low.startswith("theo dõi"):
                    continue
            elif is_ou:
                if ou_min >= 99.0 or sc < ou_min:
                    continue
                if ou_min < 8.0:
                    if act == "NO_BET" or "[RLM -1.0đ]" in warn_s:
                        continue
                elif act != "BET":
                    continue
            else:
                if ah_min >= 99.0 or sc < ah_min:
                    continue
                if ah_min < 8.0:
                    if act == "NO_BET" or "[RLM -1.0đ]" in warn_s or "[BẪY 1X2↔AH" in warn_s:
                        continue
                elif act != "BET":
                    continue
            h_p, a_p = _split_home_away(p.get("tran_dau", ""))
            base_pkey = f"{today}|{normalize_team_name(canonicalize_team_name(h_p))}|{normalize_team_name(canonicalize_team_name(a_p))}"
            # Kèo Live dùng khóa riêng `|live` để không bị chặn bởi tin pre-match đã gửi trước đó
            pkey = f"{base_pkey}|live" if is_live_p else base_pkey
            if dedup_telegram and pkey in sent_keys:
                continue
            p_send = dict(p)
            if is_live_p:
                p_send["action"] = "BET"
                p_send["tier_label"] = "LIVE QUÉT LẠI"
                _v_raw = str(p_send.get("von_kelly_pct") or "").strip()
                if (not _v_raw) or ("WATCH_LIVE" in _v_raw.upper()) or bool(re.match(r"^\s*0+(?:\.0+)?\s*%", _v_raw)):
                    try:
                        p_send = _apply_simultaneous_kelly([p_send], kelly_scale=kelly_scale)[0]
                    except Exception:
                        pass
            # Ưu tiên xếp hạng: O/U lên trước (WR 65.4% trong backtest), sau đó điểm tin cậy & Edge %
            rank_key = (1 if is_ou else 0, sc, float(p_send.get("value_edge_pct") or 0.0))
            eligible.append((rank_key, pkey, p_send))

        # Sắp xếp tốt nhất lên đầu & chỉ gửi tối đa Top 5 kèo chọn lọc nhất mỗi lượt
        eligible.sort(key=lambda x: x[0], reverse=True)
        picks_to_send = [(pkey, p) for _, pkey, p in eligible[:5]]

        if picks_to_send:
            sub_res = dict(res)
            sub_res["picks"] = [p for _, p in picks_to_send]
            _, html_to_send = format_report_and_telegram(sub_res, stats, dd_note)
            tg_result = send_telegram_html(html_to_send)
            # Khóa cứng đúng bản đã gửi Telegram vào SQLite để Telegram === SQLite 100% (không bị lượt quét sau ghi đè lệch điểm!)
            try:
                record_bot_predictions([p for _, p in picks_to_send], source="telegram_sent_locked", model_used=res.get("model_used", ""), thinking_level=res.get("thinking_level", ""))
            except Exception:
                pass
            for pkey, _ in picks_to_send:
                sent_keys[pkey] = datetime.now().strftime("%H:%M:%S")
            if len(sent_keys) > 200:
                for old_k in list(sent_keys.keys())[:-200]:
                    sent_keys.pop(old_k, None)
            state["sent_keys"] = sent_keys
            state["last_telegram_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            state["last_telegram_status"] = f"Đã gửi {len(picks_to_send)} kèo chọn lọc ({tg_rule_lbl}) tới {tg_result['targets']} chat Telegram"
        else:
            state["last_telegram_status"] = f"Chưa có kèo đạt chuẩn Telegram ({tg_rule_lbl}, đã lưu DB theo dõi)"

    save_bot_state(state)
    append_model_ab_snapshot(state, res)
    # Lưu bền vững mọi lựa chọn của Bot vào SQLite `bot_predictions` để tự chấm điểm & tích lũy ADN sau trận
    try:
        record_bot_predictions(state.get("picks") or [], source=source, model_used=res.get("model_used", ""), thinking_level=res.get("thinking_level", ""))
    except Exception:
        pass
    return state


# ==============================================================================
# KHO SQLITE BỀN VỮNG (LƯU ADN TỪ GOOGLE SHEET + NHẬT KÝ BOT + TỰ CHẤM ĐIỂM & TÍCH LŨY ADN)
# ==============================================================================

def _get_db_conn():
    conn = sqlite3.connect(DNA_DB_FILE, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_dna_db():
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS team_dna (
                    norm_name TEXT NOT NULL,
                    source TEXT NOT NULL,
                    team_name TEXT NOT NULL,
                    league TEXT DEFAULT '',
                    matches_tracked INTEGER DEFAULT 1,
                    handicap_dna TEXT DEFAULT '',
                    goal_tempo_dna TEXT DEFAULT '',
                    corner_dna TEXT DEFAULT '',
                    next_match_rule TEXT DEFAULT '',
                    evidence_log TEXT DEFAULT '',
                    updated_at TEXT DEFAULT '',
                    PRIMARY KEY (norm_name, source)
                );
                CREATE TABLE IF NOT EXISTS golden_rules (
                    stt TEXT PRIMARY KEY,
                    topic TEXT DEFAULT '',
                    sample_match TEXT DEFAULT '',
                    phenomenon TEXT DEFAULT '',
                    root_cause TEXT DEFAULT '',
                    updated_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS bot_predictions (
                    pred_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup_key TEXT UNIQUE,
                    created_at TEXT NOT NULL,
                    match_date TEXT NOT NULL,
                    source TEXT DEFAULT '',
                    tran_dau TEXT NOT NULL,
                    home_team TEXT DEFAULT '',
                    away_team TEXT DEFAULT '',
                    giai_dau TEXT DEFAULT '',
                    nhom_dna TEXT DEFAULT '',
                    keo_chinh TEXT NOT NULL,
                    ty_le_odds REAL DEFAULT 1.90,
                    value_edge_pct REAL DEFAULT 0.0,
                    diem_tin_cay REAL DEFAULT 0.0,
                    von_kelly_pct TEXT DEFAULT '',
                    stake_units REAL DEFAULT 1.0,
                    action TEXT DEFAULT 'BET',
                    status TEXT DEFAULT 'PENDING',
                    score_ht TEXT DEFAULT '',
                    score_ft TEXT DEFAULT '',
                    corners_ft TEXT DEFAULT '',
                    pnl_units REAL DEFAULT 0.0,
                    dna_extracted TEXT DEFAULT '',
                    graded_at TEXT DEFAULT '',
                    source_verified TEXT DEFAULT '',
                    model_used TEXT DEFAULT '',
                    thinking_level TEXT DEFAULT ''
                );
            """)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(bot_predictions)").fetchall()}
            if "model_used" not in cols:
                conn.execute("ALTER TABLE bot_predictions ADD COLUMN model_used TEXT DEFAULT ''")
            if "thinking_level" not in cols:
                conn.execute("ALTER TABLE bot_predictions ADD COLUMN thinking_level TEXT DEFAULT ''")
            conn.commit()
        finally:
            conn.close()


_NON_TEAM_TACTIC_PREFIXES = (
    "tên chiến thuật",
    "động lực đua top",
    "chống chấp sâu khi",
    "kèo phạt góc định lượng",
    "lọc xỉu bàn thắng tại",
    "tránh bẫy tài bàn",
)


def _is_non_team_tactic_row(name, goal_dna="", corner_dna=""):
    nm = str(name or "").strip().lower()
    if not nm:
        return True
    if any(nm.startswith(p) for p in _NON_TEAM_TACTIC_PREFIXES):
        return True
    if not str(goal_dna or "").strip() and not str(corner_dna or "").strip() and len(nm) > 28:
        return True
    return False


def persist_warehouse_to_db(warehouse):
    """Lưu toàn bộ dữ kiện ADN đội bóng & 43 Quy Tắc Vàng từ Google Sheet xuống SQLite cục bộ (không ghi đè ADN bot tự tích lũy)."""
    init_dna_db()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            for r in (warehouse.get("dna_curated") or []):
                name_raw = str(r.get("Tên Đội Bóng") or "").strip()
                g_dna = str(r.get("ADN Bàn Thắng & Nhịp Độ Hiệp Đấu (Goal & Tempo DNA)") or "").strip()
                c_dna = str(r.get("ADN Phạt Góc (Corner DNA)") or "").strip()
                if _is_non_team_tactic_row(name_raw, g_dna, c_dna):
                    continue
                name = canonicalize_team_name(name_raw)
                norm = normalize_team_name(name)
                if not norm:
                    continue
                lg_canon = canonicalize_league_name(str(r.get("Giải Đấu") or "").strip())
                h_dna = str(r.get("ADN Kèo Chấp (Handicap DNA)") or "").strip()
                rule_dna = str(r.get("Kim Chỉ Nam Lần Tới (Kèo Nên Đánh & Kèo Cần Tránh)") or "").strip()
                ev_dna = str(r.get("Trận Đấu Đã Kiểm Chứng & Kết Quả Chi Tiết (FT, HT, Góc, Thẻ/Diễn biến)") or "").strip()[:500]
                # Giữ đúng 1 bản ghi duy nhất theo norm_name (nếu đã có curated hoặc bot_accumulated thì gộp tại chỗ, KHÔNG tạo dòng trùng)
                ex_any = conn.execute(
                    "SELECT source, team_name, matches_tracked, handicap_dna, goal_tempo_dna, corner_dna, next_match_rule, evidence_log FROM team_dna WHERE norm_name=? ORDER BY CASE source WHEN 'curated' THEN 1 WHEN 'bot_accumulated' THEN 2 ELSE 3 END LIMIT 1",
                    (norm,),
                ).fetchone()
                if ex_any is not None:
                    ex_src = ex_any[0]
                    if ex_src == "bot_accumulated":
                        continue
                    old_h, old_g, old_c, old_r, old_ev = ex_any[3] or "", ex_any[4] or "", ex_any[5] or "", ex_any[6] or "", ex_any[7] or ""
                    pick_h = h_dna if len(h_dna) >= len(old_h) else old_h
                    pick_g = g_dna if len(g_dna) >= len(old_g) else old_g
                    pick_c = c_dna if (c_dna and "chưa có dữ liệu góc" not in c_dna.lower() and (len(c_dna) >= len(old_c) or "chưa có dữ liệu góc" in old_c.lower())) else old_c
                    pick_r = rule_dna if len(rule_dna) >= len(old_r) else old_r
                    merged_ev = old_ev
                    if ev_dna and ev_dna[:40] not in old_ev:
                        merged_ev = (ev_dna + ("\n" + old_ev if old_ev else ""))[:1200]
                    conn.execute(
                        """UPDATE team_dna
                           SET league=COALESCE(NULLIF(?, ''), league),
                               handicap_dna=?, goal_tempo_dna=?, corner_dna=?, next_match_rule=?, evidence_log=?, updated_at=?
                           WHERE norm_name=? AND source=?""",
                        (lg_canon, pick_h, pick_g, pick_c, pick_r, merged_ev, now_str, norm, ex_src),
                    )
                    continue
                conn.execute(
                    """INSERT INTO team_dna (norm_name, source, team_name, league, matches_tracked, handicap_dna, goal_tempo_dna, corner_dna, next_match_rule, evidence_log, updated_at)
                       VALUES (?, 'curated', ?, ?, 1, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(norm_name, source) DO UPDATE SET
                         team_name=excluded.team_name, league=excluded.league,
                         handicap_dna=excluded.handicap_dna, goal_tempo_dna=excluded.goal_tempo_dna,
                         corner_dna=excluded.corner_dna, next_match_rule=excluded.next_match_rule,
                         evidence_log=excluded.evidence_log, updated_at=excluded.updated_at""",
                    (norm, name, lg_canon, h_dna, g_dna, c_dna, rule_dna, ev_dna, now_str),
                )

            for r in (warehouse.get("dna_auto") or []):
                name_raw = str(r.get("team_name") or "").strip()
                name = canonicalize_team_name(name_raw)
                norm = normalize_team_name(name)
                if not norm:
                    continue
                try:
                    mt = int(float(r.get("matches_tracked") or 1))
                except Exception:
                    mt = 1
                new_cor = str(r.get("corner_dna") or "").strip()
                safe_cor = "" if "chưa có dữ liệu góc" in new_cor.lower() else new_cor
                # Đảm bảo MỖI ĐỘI CHỈ CÓ 1 BẢN GHI DNA duy nhất:
                # Nếu đội đã tồn tại dưới nguồn bất kỳ (bot_accumulated / curated / auto), so sánh & cập nhật tại chỗ thay vì nhân đôi
                existing_any = conn.execute(
                    "SELECT source, matches_tracked, updated_at FROM team_dna WHERE norm_name=? ORDER BY CASE source WHEN 'curated' THEN 3 WHEN 'bot_accumulated' THEN 2 ELSE 1 END DESC LIMIT 1",
                    (norm,),
                ).fetchone()
                if existing_any is not None:
                    ex_src, ex_mt, ex_upd = existing_any[0], int(existing_any[1] or 0), str(existing_any[2] or "").replace("T", " ")[:19]
                    new_upd = str(r.get("updated_at") or "").replace("T", " ")[:19]
                    if mt > ex_mt or (new_upd and new_upd > ex_upd):
                        conn.execute(
                            """UPDATE team_dna
                               SET matches_tracked=MAX(matches_tracked, ?),
                                   league=COALESCE(NULLIF(?, ''), league),
                                   handicap_dna=COALESCE(NULLIF(?, ''), handicap_dna),
                                   goal_tempo_dna=COALESCE(NULLIF(?, ''), goal_tempo_dna),
                                   corner_dna=COALESCE(NULLIF(?, ''), corner_dna),
                                   next_match_rule=COALESCE(NULLIF(?, ''), next_match_rule),
                                   updated_at=CASE WHEN ? > COALESCE(updated_at,'') THEN ? ELSE updated_at END
                               WHERE norm_name=? AND source=?""",
                            (
                                mt,
                                canonicalize_league_name(str(r.get("league") or "").strip()) if str(r.get("league") or "").strip() else "",
                                str(r.get("handicap_dna") or "").strip(),
                                str(r.get("goal_tempo_dna") or "").strip(),
                                safe_cor,
                                str(r.get("next_match_rule") or "").strip(),
                                new_upd or now_str, new_upd or now_str,
                                norm, ex_src,
                            ),
                        )
                    continue
                conn.execute(
                    """INSERT INTO team_dna (norm_name, source, team_name, league, matches_tracked, handicap_dna, goal_tempo_dna, corner_dna, next_match_rule, updated_at)
                       VALUES (?, 'auto', ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(norm_name, source) DO UPDATE SET
                         team_name=excluded.team_name, league=excluded.league,
                         matches_tracked=MAX(team_dna.matches_tracked, excluded.matches_tracked),
                         handicap_dna=excluded.handicap_dna, goal_tempo_dna=excluded.goal_tempo_dna,
                         corner_dna=excluded.corner_dna, next_match_rule=excluded.next_match_rule,
                         updated_at=excluded.updated_at""",
                    (
                        norm,
                        name,
                        canonicalize_league_name(str(r.get("league") or "").strip()),
                        mt,
                        str(r.get("handicap_dna") or "").strip(),
                        str(r.get("goal_tempo_dna") or "").strip(),
                        str(r.get("corner_dna") or "").strip(),
                        str(r.get("next_match_rule") or "").strip(),
                        str(r.get("updated_at") or now_str).strip(),
                    ),
                )

            for r in (warehouse.get("golden_rules") or []):
                stt = str(r.get("STT") or "").strip()
                if not stt:
                    continue
                conn.execute(
                    """INSERT INTO golden_rules (stt, topic, sample_match, phenomenon, root_cause, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(stt) DO UPDATE SET
                         topic=excluded.topic, sample_match=excluded.sample_match,
                         phenomenon=excluded.phenomenon, root_cause=excluded.root_cause, updated_at=excluded.updated_at""",
                    (
                        stt,
                        str(r.get("Chủ Đề Chiến Thuật") or "").strip(),
                        str(r.get("Trận Đấu Thực Tế Điển Hình") or "").strip(),
                        str(r.get("Hiện Tượng Diễn Biến") or "").strip(),
                        str(r.get("Nguyên Nhân Cốt Lõi") or "").strip(),
                        now_str,
                    ),
                )
            conn.commit()
        finally:
            conn.close()


def load_db_team_dna():
    if not os.path.exists(DNA_DB_FILE):
        return []
    init_dna_db()
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            rows = conn.execute("SELECT * FROM team_dna").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def list_team_dna_records(search="", source="all", limit=250, sort_by="updated"):
    """Lấy danh sách hồ sơ ADN đội bóng từ SQLite để hiển thị/lọc/sửa/xếp hạng trên tab Kho ADN."""
    init_dna_db()
    q = str(search or "").strip().lower()
    src = str(source or "all").strip().lower()
    sort_mode = str(sort_by or "updated").strip().lower()
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            counts = {
                r["source"]: r["cnt"]
                for r in conn.execute("SELECT source, COUNT(*) AS cnt FROM team_dna GROUP BY source").fetchall()
            }
            pred_stats = {}
            for pr in conn.execute(
                "SELECT home_team, away_team, status FROM bot_predictions WHERE status IN ('WIN','HALF_WIN','LOSS','HALF_LOSS')"
            ).fetchall():
                is_win = pr["status"] in ("WIN", "HALF_WIN")
                for t_raw in (pr["home_team"], pr["away_team"]):
                    tn = normalize_team_name(canonicalize_team_name(t_raw))
                    if not tn:
                        continue
                    wl = pred_stats.setdefault(tn, [0, 0])
                    if is_win:
                        wl[0] += 1
                    else:
                        wl[1] += 1

            where = []
            params = []
            if src in ("curated", "auto", "bot_accumulated"):
                where.append("source = ?")
                params.append(src)
            sql_where = (" WHERE " + " AND ".join(where)) if where else ""
            rows_all = conn.execute(
                f"SELECT * FROM team_dna{sql_where} ORDER BY updated_at DESC, team_name ASC",
                params,
            ).fetchall()
            items_all = [dict(r) for r in rows_all]

            # Tính điểm độ ổn định hồ sơ ADN (0..100) dùng chung helper _compute_dna_stability()
            for it in items_all:
                wl = pred_stats.get(it.get("norm_name") or "", [0, 0])
                stab, stab_lbl = _compute_dna_stability(it, (wl[0], wl[1]))
                it["stability_score"] = stab
                it["stability_label"] = stab_lbl
                it["pred_wins"] = wl[0]
                it["pred_losses"] = wl[1]

            if q:
                q_ascii = _strip_accents(q)
                def _match(it):
                    blob = " ".join(str(it.get(k) or "") for k in ("team_name", "league", "handicap_dna", "goal_tempo_dna", "corner_dna", "next_match_rule")).lower()
                    return (q in blob) or (q_ascii in _strip_accents(blob))
                items_all = [it for it in items_all if _match(it)]

            if sort_mode == "matches_desc":
                items_all.sort(key=lambda x: (-int(x.get("matches_tracked") or 0), -int(x.get("stability_score") or 0), str(x.get("team_name") or "").lower()))
            elif sort_mode == "stable_desc":
                items_all.sort(key=lambda x: (-int(x.get("stability_score") or 0), -int(x.get("matches_tracked") or 0), str(x.get("team_name") or "").lower()))
            elif sort_mode == "name_asc":
                items_all.sort(key=lambda x: str(x.get("team_name") or "").lower())

            total_matched = len(items_all)
            lim = max(1, min(600, int(limit or 250)))
            return {
                "total": total_matched,
                "sort": sort_mode,
                "counts": {
                    "curated": counts.get("curated", 0),
                    "auto": counts.get("auto", 0),
                    "bot_accumulated": counts.get("bot_accumulated", 0),
                    "all": sum(counts.values()),
                },
                "items": items_all[:lim],
            }
        finally:
            conn.close()


def upsert_team_dna_record(payload):
    """Thêm mới hoặc cập nhật trực tiếp 1 hồ sơ ADN đội bóng trong SQLite."""
    init_dna_db()
    team_name = str((payload or {}).get("team_name") or "").strip()
    if not team_name:
        raise ValueError("Vui lòng nhập Tên Đội Bóng.")
    norm = str((payload or {}).get("norm_name") or "").strip() or normalize_team_name(team_name)
    if not norm:
        raise ValueError("Tên đội bóng không hợp lệ.")
    source = str((payload or {}).get("source") or "curated").strip().lower()
    if source not in ("curated", "auto", "bot_accumulated"):
        source = "curated"
    try:
        mt = max(1, int(float((payload or {}).get("matches_tracked") or 1)))
    except Exception:
        mt = 1
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rec = (
        norm,
        source,
        team_name,
        str((payload or {}).get("league") or "").strip(),
        mt,
        str((payload or {}).get("handicap_dna") or "").strip(),
        str((payload or {}).get("goal_tempo_dna") or "").strip(),
        str((payload or {}).get("corner_dna") or "").strip(),
        str((payload or {}).get("next_match_rule") or "").strip(),
        str((payload or {}).get("evidence_log") or "").strip()[:1200],
        now_str,
    )
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            conn.execute(
                """INSERT INTO team_dna (norm_name, source, team_name, league, matches_tracked, handicap_dna, goal_tempo_dna, corner_dna, next_match_rule, evidence_log, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(norm_name, source) DO UPDATE SET
                     team_name=excluded.team_name, league=excluded.league,
                     matches_tracked=excluded.matches_tracked,
                     handicap_dna=excluded.handicap_dna, goal_tempo_dna=excluded.goal_tempo_dna,
                     corner_dna=excluded.corner_dna, next_match_rule=excluded.next_match_rule,
                     evidence_log=excluded.evidence_log, updated_at=excluded.updated_at""",
                rec,
            )
            conn.commit()
        finally:
            conn.close()
    return {"ok": True, "norm_name": norm, "source": source, "updated_at": now_str}


def delete_team_dna_record(norm_name, source):
    """Xóa 1 bản ghi ADN khỏi SQLite theo (norm_name, source)."""
    init_dna_db()
    norm = str(norm_name or "").strip()
    src = str(source or "").strip().lower()
    if not norm or not src:
        raise ValueError("Thiếu norm_name hoặc source.")
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            cur = conn.execute("DELETE FROM team_dna WHERE norm_name=? AND source=?", (norm, src))
            conn.commit()
            return {"ok": True, "deleted": cur.rowcount}
        finally:
            conn.close()


def push_dna_to_google_sheet(webapp_url=""):
    """Đẩy toàn bộ hồ sơ ADN (gộp curated / auto / bot_accumulated) lên tab Ho_So_ADN_Tu_Dong trên Google Sheet."""
    url = ldp.resolve_webapp_url(webapp_url)
    if not url:
        raise RuntimeError("Chưa lưu WEBAPP_URL để đẩy lên Google Sheet.")
    all_db = load_db_team_dna()
    # Ưu tiên giữ bản bot_accumulated hoặc curated mới nhất nếu trùng đội
    prio = {"auto": 1, "bot_accumulated": 2, "curated": 3}
    merged = {}
    for r in all_db:
        key = r["norm_name"]
        cur = merged.get(key)
        if not cur or (prio.get(r["source"], 0), r.get("updated_at", "")) >= (prio.get(cur["source"], 0), cur.get("updated_at", "")):
            merged[key] = r
    rows_out = [
        {
            "team_name": r["team_name"],
            "league": r["league"],
            "matches_tracked": r["matches_tracked"],
            "handicap_dna": r["handicap_dna"],
            "goal_tempo_dna": r["goal_tempo_dna"],
            "corner_dna": r["corner_dna"],
            "next_match_rule": r["next_match_rule"],
            "updated_at": r["updated_at"],
        }
        for r in sorted(merged.values(), key=lambda x: (x.get("updated_at") or "", x.get("team_name") or ""), reverse=True)
    ]
    if not rows_out:
        return {"ok": True, "pushed": 0, "response": "Không có dữ liệu ADN để đẩy."}
    resp = requests.post(url, json={"sheet_name": "Ho_So_ADN_Tu_Dong", "mode": "replace", "rows": rows_out}, timeout=60)
    resp.raise_for_status()
    return {"ok": True, "pushed": len(rows_out), "response": resp.text[:200]}


def _parse_stake_units(von_str):
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", str(von_str or ""))
    if m:
        return round(max(0.20, float(m.group(1))), 2)
    return 1.0


def _resolve_row_model_label(r):
    mu = str(r.get("model_used") or "").strip()
    if mu:
        mu_clean = re.sub(r"\s*\(cũ\)\s*$", "", mu, flags=re.I).strip()
        if mu_clean.lower() == "gemini-helium":
            return "gemini-helium • Paid"
        if mu_clean.lower() == "gemini-3.5-flash / flash-lite":
            return "gemini-3.5-flash / flash-lite • Free"
        return mu_clean
    keo_l = str(r.get("keo_chinh") or "").strip().lower()
    if keo_l.startswith("ưu tiên chủ nhà"):
        return "Fallback tĩnh"
    ca = str(r.get("created_at") or "").strip()
    if ca >= "2026-12-24 20:25:12":
        return "gemini-3.8-flash • Free"
    if ca >= "2026-12-24 14:51:00":
        return "gemini-helium • Paid"
    return "gemini-3.5-flash / flash-lite • Free"


def _resolve_row_thinking_level(r):
    tl = str(r.get("thinking_level") or "").strip()
    if tl:
        return tl
    m_low = _resolve_row_model_label(r).lower()
    ca = str(r.get("created_at") or "").strip()
    if "fallback" in m_low or "tĩnh" in m_low:
        return "Tĩnh"
    if "lite" in m_low and "3.5-flash /" not in m_low:
        return "Tắt (Lite)"
    if "helium" in m_low:
        if ca >= "2026-12-27 09:19:10":
            return "Dynamic"
        if ca >= "2026-12-27 09:00:24":
            return "MEDIUM"
        return "LOW"
    if ca >= "2026-12-27 09:07:39":
        return "Dynamic"
    if ca >= "2026-12-24 15:54:00":
        return "LOW"
    return "Mặc định"


def _is_bet_counted_for_bankroll(r):
    """Kèo được tính vào vốn / Winrate / PnL:
    - Kèo BET thường: diem_tin_cay >= 8.0
    - Kèo quét lại Live thủ công (source='live_scan_locked'): diem_tin_cay >= 7.0 (đã qua ngưỡng TG Live lúc chốt)
    """
    if str((r or {}).get("action") or "BET").upper() != "BET":
        return False
    try:
        sc = float((r or {}).get("diem_tin_cay") or 0.0)
    except Exception:
        sc = 0.0
    src = str((r or {}).get("source") or "").lower()
    if "live_scan_locked" in src:
        return sc >= 7.0
    return sc >= 8.0


def parse_upcoming_kickoff_vn(raw_row, now_vn=None):
    """Phát hiện dòng quét từ AiScore vẫn ở trạng thái Sắp diễn ra / chưa bóng lăn -> trả về datetime dự kiến đá (VN naive) hoặc None."""
    if not isinstance(raw_row, dict):
        return None
    if now_vn is None:
        now_vn = datetime.now(timezone(timedelta(hours=7))).replace(tzinfo=None)
    st_txt = str(raw_row.get("Trang_Thai_Tran") or "").strip().lower()
    min_txt = str(raw_row.get("Phut_Live") or "").strip()
    gio_txt = str(raw_row.get("Gio_Da") or "").strip()
    # Nếu đã có phút live hoặc ghi rõ đang diễn ra -> không phải chưa đá
    if re.search(r"\d", min_txt) or any(k in min_txt.upper() for k in ("HT", "LIVE", "NGHỈ")):
        return None
    if any(k in st_txt for k in ("đang diễn ra", "live", "in-play", "hiệp 1", "hiệp 2", "nghỉ giữa")):
        return None
    is_pre = any(k in st_txt for k in ("sắp diễn ra", "chưa đá", "upcoming", "not started", "scheduled"))
    m_rem = re.search(r"còn\s*(\d{1,3})\s*p", gio_txt.lower())
    if m_rem:
        mins = max(1, min(720, int(m_rem.group(1))))
        return now_vn + timedelta(minutes=mins)
    if is_pre:
        m_hm = re.search(r"\b(\d{1,2}):(\d{2})\b", gio_txt)
        if m_hm:
            hh, mm = int(m_hm.group(1)), int(m_hm.group(2))
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                cand = now_vn.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if cand < now_vn - timedelta(minutes=10):
                    cand += timedelta(days=1)
                if cand > now_vn + timedelta(minutes=2):
                    return cand
        return now_vn + timedelta(minutes=25)
    return None


def rescan_and_promote_live_watch(pred_id, raw_row):
    """Phân tích lại 1 trận WATCH_LIVE vừa quét tươi từ AiScore theo ngưỡng cấu hình min_score_live_telegram:
    - Nếu bật ngưỡng (< 99) và điểm >= min_score_live_telegram: chốt BET (PENDING), tính vốn Kelly thực, lưu source='live_scan_locked', gửi Telegram ngay.
    - Nếu tắt ngưỡng hoặc điểm < min_score_live_telegram (hoặc NO-BET): giữ nguyên WATCH_LIVE, 0% vốn, không gửi Telegram.
    """
    init_dna_db()
    try:
        pid = int(pred_id)
    except Exception:
        return {"ok": False, "error": "Mã pred_id không hợp lệ."}

    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            row = conn.execute("SELECT * FROM bot_predictions WHERE pred_id=?", (pid,)).fetchone()
        finally:
            conn.close()
    if not row:
        return {"ok": False, "error": f"Không tìm thấy kèo #{pid}."}
    pred = dict(row)
    if str(pred.get("status") or "").upper() != "WATCH_LIVE":
        return {"ok": False, "error": f"Kèo #{pid} không còn ở trạng thái WATCH_LIVE ({pred.get('status')})."}

    wh = load_dna_cache()
    wh_clean = dict(wh)
    secs = dict(wh.get("fair_odds_sections") or {})
    secs["AISCORE_LIVE"] = []
    wh_clean["fair_odds_sections"] = secs
    kelly_scale, dd_note, _ = _compute_drawdown_kelly(wh.get("recent_journal") or [])

    cands = collect_candidate_matches(
        source="aiscore",
        warehouse=wh_clean,
        live_rows=[],
        ldplayer_rows=[raw_row],
        max_matches=5,
    )
    if not cands:
        mark_prediction_ended_waiting_grade(pid, "MATCH_ENDED")
        return {"ok": False, "ended": True, "error": "Trận đã kết thúc hoặc thiếu dữ liệu sau khi quét AiScore — đã chuyển sang chờ chấm & đánh giá ADN."}

    _raw_st = str(raw_row.get("Trang_Thai_Tran") or "").strip().lower()
    _raw_min = str(raw_row.get("Phut_Live") or "").strip().upper()
    if _raw_min in ("FT", "AET", "PEN", "FINISHED", "ENDED") or any(k in _raw_st for k in ("kết thúc", "hết giờ", "finished", "ended", "full time")):
        mark_prediction_ended_waiting_grade(pid, "MATCH_ENDED")
        return {"ok": False, "ended": True, "error": f"Trận đã kết thúc trên AiScore ({_raw_min or _raw_st}) — đã chuyển sang chờ chấm & đánh giá ADN."}

    _up_dt = parse_upcoming_kickoff_vn(raw_row)
    if _up_dt is not None:
        mark_prediction_ended_waiting_grade(pid, f"UPCOMING:{_up_dt.strftime('%Y-%m-%d %H:%M')}")
        return {"ok": False, "upcoming": True, "error": f"Trận chưa diễn ra (dự kiến đá ~{_up_dt.strftime('%H:%M')}) — đã khóa nút Quét tới giờ bóng lăn, không tốn lượt AI."}

    try:
        res = _call_gemini_prediction(
            candidates=cands,
            golden_rules=wh.get("golden_rules") or [],
            kelly_scale=kelly_scale,
            drawdown_note=dd_note,
            source="live_watch_rescan",
            manual_trigger=True,
        )
    except Exception as ex:
        return {"ok": False, "error": f"Lỗi gọi Gemini AI: {ldp._short_gemini_err(ex)}"}

    picks = res.get("picks") or []
    skipped = res.get("skipped") or []
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today = datetime.now().strftime("%Y-%m-%d")
    live_min = str(raw_row.get("Phut_Live") or "").strip()
    live_score = str(raw_row.get("Ty_So_Live") or "").strip()
    live_info = f"{live_score} ({live_min})".strip() if (live_score or live_min) else str(raw_row.get("Trang_Thai_Tran") or "LIVE")

    if not picks:
        skip_reason = str((skipped[0] or {}).get("ly_do") or "Không đạt lợi thế Value Edge.") if skipped else "Không có kèo phù hợp."
        return {
            "ok": True,
            "promoted": False,
            "sent_telegram": False,
            "pred_id": pid,
            "tran_dau": pred.get("tran_dau") or "",
            "score": 0.0,
            "live_info": live_info,
            "model_used": str(res.get("model_used") or ""),
            "thinking_level": str(res.get("thinking_level") or ""),
            "message": f"Quét Live [{pred.get('tran_dau')}] ({live_info}): AI xếp NO-BET — giữ WATCH_LIVE. {skip_reason[:140]}",
        }

    pk = dict(picks[0])
    keo = str(pk.get("keo_chinh") or "").strip()
    try:
        score = float(pk.get("diem_tin_cay") or 0.0)
    except Exception:
        score = 0.0
    try:
        odds_val = float(pk.get("ty_le_odds_num") or 1.90)
    except Exception:
        m_od = re.search(r"(\d+\.\d{2})", str(pk.get("ty_le_odds") or ""))
        odds_val = float(m_od.group(1)) if m_od else 1.90
    try:
        edge_val = float(pk.get("value_edge_pct") or 0.0)
    except Exception:
        edge_val = 0.0
    m_used = str(pk.get("model_used") or res.get("model_used") or "").strip()
    tl_used = str(pk.get("thinking_level") or res.get("thinking_level") or "").strip()
    row_match_date = _resolve_pick_match_date(pk, today)
    cfg_live = load_bot_config() or {}
    try:
        live_min = float(cfg_live.get("min_score_live_telegram") or 7.6)
    except Exception:
        live_min = 7.6
    live_tg_enabled = live_min < 99.0

    if live_tg_enabled and score >= live_min and keo and not keo.lower().startswith("theo dõi"):
        pk["action"] = "BET"
        pk["tier_label"] = "LIVE QUÉT LẠI"
        pk = _apply_simultaneous_kelly([pk], kelly_scale=kelly_scale)[0]
        von_str = str(pk.get("von_kelly_pct") or "0.25% (Kelly 0.25x)")
        stake_u = _parse_stake_units(von_str)
        if stake_u <= 0:
            stake_u = 0.25
            von_str = "0.25% (Kelly 0.25x)"
        with _DB_LOCK:
            conn = _get_db_conn()
            try:
                conn.execute(
                    """UPDATE bot_predictions
                       SET match_date=?, created_at=?, source='live_scan_locked', source_verified='',
                           keo_chinh=?, ty_le_odds=?, value_edge_pct=?, diem_tin_cay=?,
                           von_kelly_pct=?, stake_units=?, action='BET', status='PENDING',
                           model_used=?, thinking_level=?
                       WHERE pred_id=?""",
                    (row_match_date, now_str, keo, odds_val, edge_val, score, von_str, stake_u, m_used, tl_used, pid),
                )
                conn.commit()
            finally:
                conn.close()

        e = html_lib.escape
        tg_lines = [
            f"🔴⚡ <b>LIVE QUÉT LẠI — CHỐT KÈO TÍNH VỐN (≥ {live_min:.1f}đ)</b>",
            f"🕒 <i>{e(datetime.now(timezone(timedelta(hours=7))).strftime('%d/%m %H:%M VN'))}</i> | 🏟️ Trạng thái: <b>{e(live_info)}</b>",
            f"\n🔥 <b>#{pid} {e(pred.get('tran_dau') or pk.get('tran_dau') or '')}</b>",
            f"🏆 {e(pk.get('giai_dau') or pred.get('giai_dau') or '')}",
            f"🎯 <b>Kèo:</b> <code>{e(keo)}</code> (Odds: <b>{e(str(pk.get('ty_le_odds') or odds_val))}</b>)",
            f"📊 Điểm: <b>{score:.1f}/10</b> | Edge: <b>+{edge_val:.1f}%</b> | Vốn: <b>{e(von_str)}</b>",
        ]
        if pk.get("adn_hai_doi"):
            tg_lines.append(f"🧬 <b>ADN:</b> {e(str(pk.get('adn_hai_doi')))}")
        if pk.get("ly_do_chot"):
            tg_lines.append(f"💡 <b>Lý do:</b> {e(str(pk.get('ly_do_chot')))}")
        if pk.get("keo_vang_inplay"):
            tg_lines.append(f"⚡ <b>In-Play:</b> {e(str(pk.get('keo_vang_inplay')))}")
        if pk.get("canh_bao_bay"):
            tg_lines.append(f"⚠️ <i>Lưu ý: {e(str(pk.get('canh_bao_bay')))}</i>")
        tg_lines.append(f"\n🤖 <i>{e(m_used)}{(' [' + e(tl_used) + ']') if tl_used else ''}</i> | <a href=\"{LEAGUE_DNA_SHEET_URL}\">Mở League-DNA Sheet</a>")
        tg_html = "\n".join(tg_lines)

        tg_ok = False
        tg_note = ""
        try:
            tg_res = send_telegram_html(tg_html, broadcast=True)
            tg_ok = True
            tg_note = f"Đã gửi Telegram tới {tg_res.get('targets', 0)} chat."
            try:
                st = load_bot_state()
                sent_keys = dict(st.get("sent_keys") or {})
                nh = normalize_team_name(canonicalize_team_name(pred.get("home_team") or ""))
                na = normalize_team_name(canonicalize_team_name(pred.get("away_team") or ""))
                sent_keys[f"{row_match_date}|{nh}|{na}|live"] = now_str[11:19]
                st["sent_keys"] = sent_keys
                st["last_telegram_status"] = f"[LIVE QUÉT LẠI] #{pid} {pred.get('tran_dau')} ({score:.1f}đ) — {tg_note}"
                save_bot_state(st)
            except Exception:
                pass
        except Exception as tex:
            tg_note = f"Lỗi gửi Telegram: {tex}"

        return {
            "ok": True,
            "promoted": True,
            "sent_telegram": tg_ok,
            "tg_note": tg_note,
            "pred_id": pid,
            "tran_dau": pred.get("tran_dau") or "",
            "keo_chinh": keo,
            "odds": odds_val,
            "edge": edge_val,
            "score": score,
            "von_kelly_pct": von_str,
            "stake_units": stake_u,
            "live_info": live_info,
            "model_used": m_used,
            "thinking_level": tl_used,
            "message": f"✅ ĐÃ CHỐT BET [#{pid}] {pred.get('tran_dau')} ({live_info}): {keo} @ {odds_val} | {score:.1f}/10 | Vốn {von_str} | {tg_note}",
        }

    # Không đạt ngưỡng TG Live hoặc đang tắt TG Live: cập nhật thông tin mới nhất nhưng vẫn giữ WATCH_LIVE, 0% vốn, không gửi Telegram
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            conn.execute(
                """UPDATE bot_predictions
                   SET match_date=?, created_at=?, source_verified='', keo_chinh=?, ty_le_odds=?, value_edge_pct=?,
                       diem_tin_cay=?, von_kelly_pct='0% (WATCH_LIVE)', stake_units=0.0,
                       action='WATCH_LIVE', status='WATCH_LIVE', model_used=?, thinking_level=?
                   WHERE pred_id=?""",
                (row_match_date, now_str, keo or pred.get("keo_chinh"), odds_val, edge_val, score, m_used, tl_used, pid),
            )
            conn.commit()
        finally:
            conn.close()
    hold_note = (
        "TG Live đang Tắt — không gửi TG, không tính vốn"
        if not live_tg_enabled
        else f"&lt; {live_min:.1f} — chưa gửi TG, chưa tính vốn"
    ).replace("&lt;", "<")
    return {
        "ok": True,
        "promoted": False,
        "sent_telegram": False,
        "pred_id": pid,
        "tran_dau": pred.get("tran_dau") or "",
        "keo_chinh": keo,
        "score": score,
        "live_info": live_info,
        "model_used": m_used,
        "thinking_level": tl_used,
        "message": f"👀 Giữ WATCH_LIVE [#{pid}] {pred.get('tran_dau')} ({live_info}): {keo} | {score:.1f}/10 ({hold_note}).",
    }


def _resolve_pick_match_date(pick, fallback_date):
    """Lấy ngày đá thực tế (giờ VN, YYYY-MM-DD) từ trường gio_da của kèo nếu có; ngược lại dùng fallback_date."""
    fb = str(fallback_date or datetime.now().strftime("%Y-%m-%d")).strip()[:10]
    gd = str((pick or {}).get("gio_da") or "").strip()
    if not gd:
        return fb
    m_iso = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", gd)
    if m_iso:
        try:
            dt = datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return dt.strftime("%Y-%m-%d")
        except Exception:
            pass
    m_dmy = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(20\d{2}))?\b", gd)
    if m_dmy:
        try:
            day = int(m_dmy.group(1))
            mon = int(m_dmy.group(2))
            yr = int(m_dmy.group(3)) if m_dmy.group(3) else int(fb[:4])
            dt = datetime(yr, mon, day)
            # Xử lý giao thừa (VD: hôm nay 30/12, trận đá 02/01 -> sang năm sau)
            if not m_dmy.group(3):
                fb_dt = datetime.strptime(fb, "%Y-%m-%d")
                if (fb_dt - dt).days > 180:
                    dt = datetime(yr + 1, mon, day)
                elif (dt - fb_dt).days > 180:
                    dt = datetime(yr - 1, mon, day)
            return dt.strftime("%Y-%m-%d")
        except Exception:
            pass
    return fb


def record_bot_predictions(picks, source="", model_used="", thinking_level=""):
    """Lưu vĩnh viễn các kèo Bot đã dự đoán vào SQLite (chống trùng theo ngày + cặp đấu + kèo)."""
    if not picks:
        return 0
    init_dna_db()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        _cfg_rec = load_bot_config() or {}
        _live_min_rec = float(_cfg_rec.get("min_score_live_telegram") or 7.6)
    except Exception:
        _live_min_rec = 7.6
    _live_tg_on_rec = _live_min_rec < 99.0
    _kelly_scale_rec = 0.5
    try:
        _wh_rec = load_dna_cache()
        _kelly_scale_rec, _, _ = _compute_drawdown_kelly(_wh_rec.get("recent_journal") or [])
    except Exception:
        _kelly_scale_rec = 0.5
    inserted = 0
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            for p in picks:
                td = str(p.get("tran_dau") or "").strip()
                keo = str(p.get("keo_chinh") or "").strip()
                act = str(p.get("action") or "BET").upper()
                if not td or not keo:
                    continue
                # Bỏ qua placeholder rỗng 'Theo dõi In-Play'; lưu cả kèo BET (PENDING) & kèo WATCH_LIVE (không tính Winrate/PnL)
                if keo.lower().startswith("theo dõi in-play") or keo.lower().startswith("theo dõi"):
                    continue
                if act not in ("BET", "WATCH_LIVE"):
                    continue
                home_raw, away_raw = _split_home_away(td)
                home, away = canonicalize_team_name(home_raw), canonicalize_team_name(away_raw)
                td_canon = f"{home} vs {away}" if (home and away) else td
                lg_canon = canonicalize_league_name(p.get("giai_dau") or "")
                nh, na = normalize_team_name(home), normalize_team_name(away)
                row_match_date = _resolve_pick_match_date(p, today)
                # Nếu trận đã có trong hôm qua/hôm nay/ngày mai:
                # - Nếu chưa đá (PENDING / WATCH_LIVE): đồng bộ lại ngày đá, điểm, Edge, Odds, Kelly mới nhất để thẻ trên & bảng dưới luôn khớp 100%
                # - Nếu đã chấm xong (WIN/LOSS/...): bỏ qua không ghi đè lịch sử
                yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
                tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
                existing_rows = conn.execute(
                    "SELECT pred_id, home_team, away_team, status, keo_chinh, source FROM bot_predictions WHERE match_date IN (?, ?, ?) ORDER BY pred_id DESC",
                    (yesterday, today, tomorrow),
                ).fetchall()
                matched_ex = next(
                    (
                        er for er in existing_rows
                        if normalize_team_name(canonicalize_team_name(er["home_team"])) == nh
                        and normalize_team_name(canonicalize_team_name(er["away_team"])) == na
                    ),
                    None,
                )
                try:
                    odds_val = float(p.get("ty_le_odds_num") or 1.90)
                except Exception:
                    m_od = re.search(r"(\d+\.\d{2})", str(p.get("ty_le_odds") or ""))
                    odds_val = float(m_od.group(1)) if m_od else 1.90
                try:
                    edge_val = float(p.get("value_edge_pct") or 0.0)
                except Exception:
                    edge_val = 0.0
                try:
                    score_val = float(p.get("diem_tin_cay") or 0.0)
                except Exception:
                    score_val = 0.0
                src_low = str(source or "").lower()
                is_tg_lock = ("telegram_sent_locked" in src_low)
                is_final_45m = ("prematch_45m" in src_low)
                is_live_pick = bool(p.get("is_live")) or src_low in ("live_watch_rescan", "live_scan_locked", "aiscore_live")

                # Quy tắc vào vốn:
                # - Kèo thường (pre-match): bắt buộc BET & Score >= 8.0 mới vào PENDING + tính vốn.
                # - Kèo quét Live: theo đúng ngưỡng min_score_live_telegram (ví dụ >= 7.6) -> thay thế vào trận WATCH_LIVE, source='live_scan_locked' & tính vốn Kelly thực.
                if is_live_pick and _live_tg_on_rec and score_val >= _live_min_rec and not keo.lower().startswith("chưa vào"):
                    is_watch = False
                    act = "BET"
                    _pk_k = dict(p)
                    _pk_k["action"] = "BET"
                    _pk_k["tier_label"] = "LIVE QUÉT LẠI"
                    von_str = str(p.get("von_kelly_pct") or "").strip()
                    _is_zero_von = (
                        (not von_str)
                        or ("WATCH_LIVE" in von_str.upper())
                        or bool(re.match(r"^\s*0+(?:\.0+)?\s*%", von_str))
                    )
                    stake_u = 0.0 if _is_zero_von else _parse_stake_units(von_str)
                    if stake_u <= 0:
                        try:
                            _pk_k = _apply_simultaneous_kelly([_pk_k], kelly_scale=_kelly_scale_rec)[0]
                            von_str = str(_pk_k.get("von_kelly_pct") or "").strip()
                            stake_u = 0.0 if (not von_str or "WATCH_LIVE" in von_str.upper()) else _parse_stake_units(von_str)
                        except Exception:
                            stake_u = 0.0
                    if stake_u <= 0:
                        stake_u = 0.25
                        von_str = "0.25% (Kelly 0.25x)"
                    row_status = "PENDING"
                else:
                    # Khóa cứng Score >= 8.0: mọi trận < 8.0 (đặc biệt vùng 7.5-7.9) bắt buộc lưu WATCH_LIVE, KHÔNG vào PENDING
                    is_watch = (act == "WATCH_LIVE") or (score_val < 8.0)
                    if is_watch:
                        act = "WATCH_LIVE"
                    von_str = "0% (WATCH_LIVE)" if is_watch else str(p.get("von_kelly_pct") or "")
                    stake_u = 0.0 if is_watch else _parse_stake_units(von_str)
                    row_status = "WATCH_LIVE" if is_watch else "PENDING"

                if matched_ex is not None:
                    ex_status = str(matched_ex["status"] or "").upper()
                    ex_source = str(matched_ex["source"] or "").lower()
                    ex_tg_locked = ("telegram_sent_locked" in ex_source)
                    ex_live_locked = ("live_scan_locked" in ex_source)
                    ex_45m_locked = ("prematch_45m_final" in ex_source)
                    # Cho phép kết quả quét Live THAY THẾ trực tiếp dòng đang chờ quét Live (WATCH_LIVE) kể cả khi trước đó là prematch_45m_final hoặc telegram_sent_locked!
                    live_replaces_watch = is_live_pick and (ex_status == "WATCH_LIVE")
                    # Thứ tự khóa: Đã chấm xong > Live đã khóa (live_scan_locked) / Live thay thế WATCH_LIVE > Đã gửi Telegram (telegram_sent_locked) > Chốt 45p (prematch_45m_final) > Xem trước
                    can_update = live_replaces_watch or (
                        ex_status in ("PENDING", "WATCH_LIVE")
                        and not ex_tg_locked
                        and not ex_live_locked
                        and (is_tg_lock or is_final_45m or not ex_45m_locked)
                    )
                    if can_update:
                        if is_live_pick and not is_watch:
                            new_src = "live_scan_locked"
                        elif is_tg_lock:
                            new_src = "telegram_sent_locked"
                        elif is_final_45m:
                            new_src = "prematch_45m_final"
                        else:
                            new_src = str(source or "")
                        m_used = str(p.get("model_used") or model_used or "").strip()
                        tl_used = str(p.get("thinking_level") or thinking_level or "").strip()
                        conn.execute(
                            """UPDATE bot_predictions
                               SET match_date=?, keo_chinh=?, ty_le_odds=?, value_edge_pct=?, diem_tin_cay=?, von_kelly_pct=?, stake_units=?, action=?, status=?, source=?, source_verified='', created_at=?, model_used=?, thinking_level=?
                               WHERE pred_id=?""",
                            (row_match_date, keo, odds_val, edge_val, score_val, von_str, stake_u, act, row_status, new_src, now_str, m_used, tl_used, matched_ex["pred_id"]),
                        )
                    continue
                dedup = f"{row_match_date}|{nh}|{na}|{keo.lower()[:80]}"
                m_used = str(p.get("model_used") or model_used or "").strip()
                tl_used = str(p.get("thinking_level") or thinking_level or "").strip()
                _ins_src = "live_scan_locked" if (is_live_pick and not is_watch) else ("prematch_45m_final" if is_final_45m else source)
                cur = conn.execute(
                    """INSERT OR IGNORE INTO bot_predictions
                       (dedup_key, created_at, match_date, source, tran_dau, home_team, away_team, giai_dau,
                        nhom_dna, keo_chinh, ty_le_odds, value_edge_pct, diem_tin_cay, von_kelly_pct, stake_units, action, status, model_used, thinking_level)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        dedup, now_str, row_match_date,
                        _ins_src,
                        td_canon, home, away, lg_canon,
                        str(p.get("nhom_dna") or "").strip(),
                        keo, odds_val, edge_val, score_val, von_str, stake_u,
                        act, row_status, m_used, tl_used,
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
            conn.commit()
        finally:
            conn.close()
    return inserted


def _grade_quarter_diff(diff):
    """Chấm điểm chênh lệch kèo Châu Á / Tài Xỉu (hỗ trợ chuẩn kèo 0.25 & 0.75)."""
    if diff >= 0.5 - 1e-6:
        return "WIN", 1.0
    if diff >= 0.25 - 1e-6:
        return "HALF_WIN", 0.5
    if abs(diff) < 1e-6:
        return "PUSH", 0.0
    if diff <= -0.5 + 1e-6:
        return "LOSS", -1.0
    return "HALF_LOSS", -0.5


def grade_pick_outcome(keo_chinh, home_team, away_team, home_goals, away_goals, odds=1.90, stake_units=1.0, score_ht=""):
    """Chấm tự động kết quả kèo (Tài/Xỉu, Chấp Châu Á kể cả 0.25/0.75, H1/Hiệp 1 dùng score_ht, 1X2, BTTS) -> (status, pnl_units)."""
    k = str(keo_chinh or "").strip()
    k_low = k.lower()
    k_ascii = _strip_accents(k_low)

    # Kèo Hiệp 1 (H1 / HT / 1H / Hiệp 1): BẮT BUỘC chấm theo tỷ số Hiệp 1 (score_ht), KHÔNG chấm bằng FT!
    is_h1 = bool(re.search(r"\b(?:h1|ht|1h|hiep\s*1|1st\s*half)\b", k_ascii))
    if is_h1:
        ht_s = str(score_ht or "").strip()
        m_ht_sc = re.match(r"^(\d{1,2})\s*[-:]\s*(\d{1,2})$", ht_s)
        if not m_ht_sc:
            return "PENDING", 0.0
        home_goals = int(m_ht_sc.group(1))
        away_goals = int(m_ht_sc.group(2))

    total_goals = int(home_goals) + int(away_goals)
    profit_mult = max(0.2, float(odds or 1.90) - 1.0)

    def _to_pnl(st, frac):
        if st == "WIN":
            return st, round(stake_units * profit_mult, 2)
        if st == "HALF_WIN":
            return st, round(stake_units * profit_mult * 0.5, 2)
        if st == "PUSH":
            return st, 0.0
        if st == "HALF_LOSS":
            return st, round(-stake_units * 0.5, 2)
        return "LOSS", round(-stake_units, 2)

    # 1. Tài / Xỉu bàn thắng (Over/Under)
    m_ou = re.search(r"(?:tài|tai|over|xỉu|xiu|under)\s*(\d+(?:[.,]\d+)?(?:/\d+(?:[.,]\d+)?)?)", k_low)
    if m_ou and "góc" not in k_low and "goc" not in k_ascii:
        raw_line = m_ou.group(1).replace(",", ".")
        if "/" in raw_line:
            p1, p2 = raw_line.split("/", 1)
            line = (float(p1) + float(p2)) / 2.0
        else:
            line = float(raw_line)
        is_over = bool(re.search(r"tài|tai|over", k_low))
        diff = (total_goals - line) if is_over else (line - total_goals)
        st, frac = _grade_quarter_diff(diff)
        return _to_pnl(st, frac)

    # 2. BTTS (Hai đội ghi bàn)
    if "btts" in k_low or "hai đội ghi bàn" in k_low or "cả hai đội" in k_low:
        both = (home_goals > 0 and away_goals > 0)
        want_no = any(w in k_low for w in ("không", "khong", "no"))
        win = (not both) if want_no else both
        return _to_pnl("WIN" if win else "LOSS", 1.0 if win else -1.0)

    # 3. Kèo Châu Á (Handicap: +0.5, -0.75, -0.5/-0.75, -1.5, 0:0, 0, DNB, đồng banh...)
    m_ah = re.search(r"([+-]\s*\d+(?:[.,]\d+)?(?:/[+-]?\d+(?:[.,]\d+)?)?|0\s*:\s*0|\b0(?:\.0)?\b|\bdnb\b|đồng banh|dong banh)", k_low)
    if m_ah:
        raw_h = m_ah.group(1).replace(" ", "").replace(",", ".")
        if raw_h in ("0:0", "0", "0.0", "dnb", "đồngbanh", "dongbanh"):
            hdp = 0.0
        elif "/" in raw_h:
            sign = -1.0 if raw_h.startswith("-") else 1.0
            nums = [abs(float(x)) for x in raw_h.lstrip("+-").split("/", 1)]
            hdp = sign * (sum(nums) / 2.0)
        else:
            hdp = float(raw_h)

        nh = normalize_team_name(home_team)
        na = normalize_team_name(away_team)
        k_norm = normalize_team_name(k_ascii)
        # Xác định chọn Đội Nhà hay Đội Khách
        pick_away = False
        if any(w in k_low for w in ("khách", "khach", "away")):
            pick_away = True
        elif any(w in k_low for w in ("chủ", "chu", "home")):
            pick_away = False
        elif na and (na in k_ascii or na in k_norm) and (not nh or (nh not in k_ascii and nh not in k_norm)):
            pick_away = True
        elif nh and (nh in k_ascii or nh in k_norm) and (not na or (na not in k_ascii and na not in k_norm)):
            pick_away = False
        elif any(w in k_low for w in ("cửa dưới", "cua duoi")) and hdp > 0:
            # Nếu không ghi tên đội mà ghi "Cửa Dưới +0.5" -> mặc định xét theo đội được cộng (thường là đội khách nếu không nêu Chủ)
            pick_away = ("chủ" not in k_low and "chu" not in k_ascii)
        else:
            # So khớp token fallback khi tên đội có chèn FC/SK/SC ở giữa
            th = set(nh.split()) if nh else set()
            ta = set(na.split()) if na else set()
            tk = set(k_norm.split()) if k_norm else set()
            sh = len(th & tk) / len(th) if th else 0.0
            sa = len(ta & tk) / len(ta) if ta else 0.0
            if sa > sh and sa >= 0.6:
                pick_away = True

        diff = ((away_goals - home_goals) if pick_away else (home_goals - away_goals)) + hdp
        st, frac = _grade_quarter_diff(diff)
        return _to_pnl(st, frac)

    # 4. 1X2 (Thắng / Hòa)
    if any(w in k_low for w in ("hòa", "hoa", "draw")):
        win = (home_goals == away_goals)
        return _to_pnl("WIN" if win else "LOSS", 1.0 if win else -1.0)
    if any(w in k_low for w in ("chủ", "chu", "home")) or (home_team and normalize_team_name(home_team) in k_ascii):
        win = (home_goals > away_goals)
        return _to_pnl("WIN" if win else "LOSS", 1.0 if win else -1.0)
    if any(w in k_low for w in ("khách", "khach", "away")) or (away_team and normalize_team_name(away_team) in k_ascii):
        win = (away_goals > home_goals)
        return _to_pnl("WIN" if win else "LOSS", 1.0 if win else -1.0)

    return "VOID", 0.0


def fetch_espn_finished_results(days_back=4):
    """Lấy kết quả thực tế (FT, HT, Góc) từ ESPN API công khai trên 36+ giải đấu trong N ngày gần nhất."""
    dates = [(datetime.now() - timedelta(days=d)).strftime("%Y%m%d") for d in range(days_back + 1)]
    headers = {"User-Agent": "Mozilla/5.0"}
    results = []

    def _fetch_one(slug_date):
        slug, dt = slug_date
        url = f"https://site.web.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={dt}&limit=100"
        out = []
        try:
            r = requests.get(url, headers=headers, timeout=10)
            if r.status_code != 200:
                return out
            for ev in (r.json().get("events") or []):
                comp = (ev.get("competitions") or [{}])[0]
                status = (comp.get("status") or {}).get("type") or {}
                if not status.get("completed"):
                    continue
                comps = comp.get("competitors") or []
                home = next((c for c in comps if c.get("homeAway") == "home"), None)
                away = next((c for c in comps if c.get("homeAway") == "away"), None)
                if not home or not away:
                    continue
                h_name = (home.get("team") or {}).get("displayName") or ""
                a_name = (away.get("team") or {}).get("displayName") or ""
                try:
                    hg = int(home.get("score"))
                    ag = int(away.get("score"))
                except Exception:
                    continue
                # Extract HT score from details/linescores if available
                h_ht, a_ht = None, None
                ls_h = home.get("linescores") or []
                ls_a = away.get("linescores") or []
                if ls_h and ls_a:
                    try:
                        h_ht = int(float(ls_h[0].get("value")))
                        a_ht = int(float(ls_a[0].get("value")))
                    except Exception:
                        pass
                # Corners if present in statistics
                def _stat(c_obj, key_name):
                    for st in (c_obj.get("statistics") or []):
                        if str(st.get("name") or "").lower() == key_name.lower():
                            return st.get("displayValue")
                    return None
                hc = _stat(home, "wonCorners")
                ac = _stat(away, "wonCorners")
                corners_str = f"{hc}-{ac}" if (hc is not None and ac is not None) else ""
                out.append({
                    "slug": slug,
                    "date": dt,
                    "home": h_name,
                    "away": a_name,
                    "norm_home": normalize_team_name(h_name),
                    "norm_away": normalize_team_name(a_name),
                    "hg": hg,
                    "ag": ag,
                    "score_ft": f"{hg}-{ag}",
                    "score_ht": f"{h_ht}-{a_ht}" if (h_ht is not None and a_ht is not None) else "",
                    "corners_ft": corners_str,
                    "source": f"ESPN ({slug})",
                })
        except Exception:
            pass
        return out

    def _fetch_livescore_day(dt):
        url = f"https://prod-public-api.livescore.com/v1/api/app/date/soccer/{dt}/7"
        out = []
        try:
            r = requests.get(url, headers=headers, timeout=10)
            if r.status_code != 200:
                return out
            for st in (r.json().get("Stages") or []):
                lg_name = " - ".join(x for x in (st.get("Cnm"), st.get("Snm")) if x)
                for ev in (st.get("Events") or []):
                    eps = str(ev.get("Eps") or "").upper()
                    if eps not in ("FT", "AET", "AP"):
                        continue
                    t1 = (ev.get("T1") or [{}])[0]
                    t2 = (ev.get("T2") or [{}])[0]
                    h_name = str(t1.get("Nm") or "").strip()
                    a_name = str(t2.get("Nm") or "").strip()
                    # Kèo Châu Á / Tài Xỉu tính theo 90 phút chính thức (Tr1OR/Tr2OR nếu có)
                    raw_hg = ev.get("Tr1OR") if ev.get("Tr1OR") is not None else ev.get("Tr1")
                    raw_ag = ev.get("Tr2OR") if ev.get("Tr2OR") is not None else ev.get("Tr2")
                    try:
                        hg = int(str(raw_hg).strip())
                        ag = int(str(raw_ag).strip())
                    except Exception:
                        continue
                    ht1, ht2 = ev.get("Trh1"), ev.get("Trh2")
                    score_ht = f"{ht1}-{ht2}" if (ht1 is not None and ht2 is not None and str(ht1).isdigit() and str(ht2).isdigit()) else ""
                    out.append({
                        "slug": lg_name or "livescore",
                        "date": dt,
                        "home": h_name,
                        "away": a_name,
                        "norm_home": normalize_team_name(h_name),
                        "norm_away": normalize_team_name(a_name),
                        "hg": hg,
                        "ag": ag,
                        "score_ft": f"{hg}-{ag}",
                        "score_ht": score_ht,
                        "corners_ft": "",
                        "source": f"LiveScore ({lg_name})" if lg_name else "LiveScore",
                    })
        except Exception:
            pass
        return out

    seen_pairs = set()

    # Nguồn ưu tiên #1: Cache tỷ số FT quét trực tiếp từ app AiScore (aiscore_finished_cache.json) — khớp chính xác 100% tên đội tiếng Việt!
    ft_cache_path = os.path.join(BASE_DIR, "aiscore_finished_cache.json")
    if os.path.exists(ft_cache_path):
        try:
            ft_rows = (json.load(open(ft_cache_path, "r", encoding="utf-8")) or {}).get("rows") or []
        except Exception:
            ft_rows = []
        for fr in ft_rows:
            try:
                hg, ag = int(fr.get("hg")), int(fr.get("ag"))
            except Exception:
                continue
            h_name = str(fr.get("home") or "").strip()
            a_name = str(fr.get("away") or "").strip()
            if not h_name or not a_name:
                continue
            nh, na = normalize_team_name(h_name), normalize_team_name(a_name)
            dt_tag = str(fr.get("date") or dates[0])[:8].replace("-", "")
            pk = (nh, na, dt_tag)
            if pk in seen_pairs:
                continue
            seen_pairs.add(pk)
            results.append({
                "slug": str(fr.get("league") or "aiscore").strip(),
                "date": dt_tag,
                "home": h_name,
                "away": a_name,
                "norm_home": nh,
                "norm_away": na,
                "hg": hg,
                "ag": ag,
                "score_ft": f"{hg}-{ag}",
                "score_ht": str(fr.get("score_ht") or "").strip(),
                "corners_ft": str(fr.get("corners_ft") or "").strip(),
                "source": "AiScore (FT)",
            })

    tasks = [(s, d) for s in ESPN_LEAGUE_SLUGS for d in dates]
    with ThreadPoolExecutor(max_workers=10) as pool:
        for batch in pool.map(_fetch_one, tasks):
            for item in batch:
                pk = (item["norm_home"], item["norm_away"], item["date"])
                if pk not in seen_pairs:
                    seen_pairs.add(pk)
                    results.append(item)
        for batch in pool.map(_fetch_livescore_day, dates):
            for item in batch:
                pk = (item["norm_home"], item["norm_away"], item["date"])
                if pk not in seen_pairs:
                    seen_pairs.add(pk)
                    results.append(item)

    return results


_WEB_NOISE_WORDS = {
    "ft", "ht", "aet", "ap", "live", "finished", "scheduled", "all", "odds",
    "vs", "v", "match", "here", "cookie", "allow", "customize", "settings",
    "notice", "privacy", "policy", "accept", "reject", "https", "http", "www",
    "corner", "corners", "goc", "red", "yellow", "score", "aiscore", "sort",
    "time", "markets", "upcoming", "matches", "today", "yesterday", "tomorrow",
    "hết giờ", "kết thúc", "trực tiếp", "tất cả", "lịch đấu",
}


def _clean_web_team_name(raw):
    s = str(raw or "").strip()
    # Bỏ giờ + FT/AET/AP ở đầu dòng (VD: "3:30 PM FT Khonkaen United U21")
    s = re.sub(r"^\d{1,2}:\d{2}\s*(?:AM|PM)?\s*", "", s, flags=re.I)
    s = re.sub(r"^(?:FT|AET|AP|HẾT GIỜ|KẾT THÚC)\s+", "", s, flags=re.I)
    # Bỏ ký tự icon/control ở đầu/cuối
    s = re.sub(r"^[\s•·\|,;:!?\*\-\+_]+|[\s•·\|,;:!?\*\-\+_]+$", "", s)
    # Bỏ số thẻ đỏ dính sát trước tên (VD: "1Tre Phu Dong U19", "1Sultanbeyli-Gucu W" -> không cắt năm như 1899/1207)
    s = re.sub(r"^[1-4](?=[A-ZÀ-Ỹ])", "", s)
    # Bỏ số thẻ đỏ dính sát sau tên (VD: "Al-Adalah1", "Kayseri Kadin Women1", "Goztepe U191" -> "Goztepe U19")
    if re.search(r"U\s*(?:1[6-9]|2[0-3])[1-4]$", s, flags=re.I):
        s = s[:-1]
    elif re.search(r"[A-Za-zÀ-ỹ][1-4]$", s):
        s = s[:-1]
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _is_valid_team_name(raw):
    s = _clean_web_team_name(raw)
    if len(s) < 3 or len(s) > 65:
        return False
    low = s.lower()
    if any(bad in low for bad in (
        "http://", "https://", "www.", ".com", ".png", ".jpg", ".svg", ".webp",
        "cookie", "allow all", "match live", "customize", "sports data", "aiscore",
        "://", "?", "=", "round ", "over", "under", "odds markets", "sort by",
    )):
        return False
    # Chặn mã kích thước ảnh CDN kiểu w80, h40, 80x80 hoặc số odds dạng 1.85 / 2.5/3
    if re.match(r"^[wh]\d{1,4}$", low) or re.match(r"^\d+x\d+$", low):
        return False
    if re.match(r"^[+-]?\d+(?:[.,]\d+)?(?:/\d+(?:[.,]\d+)?)?$", s):
        return False
    # Phải có ít nhất 2 chữ cái liền nhau
    if not re.search(r"[A-Za-zÀ-ỹ]{2,}", s):
        return False
    # Không chấp nhận toàn từ nhiễu UI
    words = [w.lower() for w in re.findall(r"[A-Za-zÀ-ỹ0-9]+", s)]
    if not words or all(w in _WEB_NOISE_WORDS or w.isdigit() for w in words):
        return False
    # Chặn chuỗi dính tỷ số dạng "5-2 Match Live Here"
    if re.search(r"\b\d{1,2}\s*-\s*\d{1,2}\b", s):
        return False
    return True


def parse_aiscore_web_finished_text(raw_text):
    """Phân tích dữ liệu copy/paste trực tiếp từ tab Finished trên aiscore.com (chặn rác cookie/URL/w80, hỗ trợ cả tab/nhiều dòng lẫn dòng gọn)."""
    text = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
    # Tách theo dòng, chuẩn hóa tab thành " | " để giữ ranh giới cột của Chrome/Edge
    raw_lines = [re.sub(r"\t+", " | ", ln).strip() for ln in text.split("\n") if ln.strip()]
    # Loại bỏ sớm các dòng cookie/URL/banner/odds
    lines = []
    for ln in raw_lines:
        low = ln.lower()
        if any(skip in low for skip in (
            "cookie notice", "allow all", "customize settings", "by clicking",
            "aiscore's sports data", "http://", "https://", "match live here",
            "all rights reserved", "privacy policy", "terms of service",
            "sort by time", "odds markets", "today's upcoming",
        )):
            continue
        lines.append(ln)

    results = []
    seen = set()

    def _add(home, away, hg, ag, ht="", corners=""):
        h = _clean_web_team_name(home)
        a = _clean_web_team_name(away)
        if not _is_valid_team_name(h) or not _is_valid_team_name(a):
            return
        if h.lower() == a.lower():
            return
        if int(hg) > 25 or int(ag) > 25:
            return
        k = (normalize_team_name(canonicalize_team_name(h)), normalize_team_name(canonicalize_team_name(a)), f"{int(hg)}-{int(ag)}")
        if k in seen:
            return
        seen.add(k)
        results.append({
            "home": h,
            "away": a,
            "norm_home": normalize_team_name(canonicalize_team_name(h)),
            "norm_away": normalize_team_name(canonicalize_team_name(a)),
            "hg": int(hg),
            "ag": int(ag),
            "score_ft": f"{int(hg)}-{int(ag)}",
            "score_ht": str(ht or "").strip(),
            "corners_ft": str(corners or "").strip(),
            "source": "aiscore.com (Finished)",
            "slug": "aiscore.com",
            "date": datetime.now().strftime("%Y%m%d"),
        })

    def _collapse_score_triplets(toks):
        """Gộp bộ 3 token ['0', '-', '0'] thành ['0-0'] để không rớt tỷ số/HT/góc khi tách cột."""
        out = []
        idx = 0
        n = len(toks)
        while idx < n:
            if (
                idx + 2 < n
                and re.match(r"^\d{1,2}$", toks[idx])
                and toks[idx + 1] in ("-", ":")
                and re.match(r"^\d{1,2}$", toks[idx + 2])
            ):
                out.append(f"{toks[idx]}-{toks[idx + 2]}")
                idx += 3
            else:
                m_pair = re.match(r"^(\d{1,2})\s*[-:]\s*(\d{1,2})$", toks[idx])
                if m_pair:
                    out.append(f"{m_pair.group(1)}-{m_pair.group(2)}")
                else:
                    out.append(toks[idx])
                idx += 1
        return out

    def _extract_ht_and_corners(tail_str):
        ht_v = ""
        co_v = ""
        m_ht = re.search(r"HT\s*(?:\|\s*)?(\d{1,2})\s*(?:\|\s*)?[-:]\s*(?:\|\s*)?(\d{1,2})", tail_str, re.I)
        if m_ht:
            h1, h2 = int(m_ht.group(1)), int(m_ht.group(2))
            if 0 <= h1 <= 25 and 0 <= h2 <= 25:
                ht_v = f"{h1}-{h2}"
        after_ht = tail_str[m_ht.end():] if m_ht else tail_str
        for m_co in re.finditer(r"(?<![\d.,/])(\d{1,2})\s*(?:\|\s*)?-\s*(?:\|\s*)?(\d{1,2})(?![\d.,/])", after_ht):
            c1, c2 = int(m_co.group(1)), int(m_co.group(2))
            if 0 <= c1 <= 25 and 0 <= c2 <= 25:
                co_v = f"{c1}-{c2}"
                break
        return ht_v, co_v

    _TEAM_CHAR = r"A-Za-zÀ-ỹ\u0100-\u024F0-9\.\'\’\&\/\,\(\)\-\s"
    _AWAY_CONT_RE = re.compile(
        r"^(?:FC|SC|CF|AC|AFC|F\.C\.|S\.C\.|U\s*-?\s*(?:1[6-9]|2[0-3])|W|Women|II|III|B|C|City|United|Utd|Town|Club|Reserves)$",
        re.I,
    )

    # Dạng 1: Từng dòng gọn có dấu "|" (hoặc tab từ Chrome/Edge) hoặc "vs" kèm tỷ số
    for ln in lines:
        # Chặn dòng đang đá (LIVE / số phút / HT đầu dòng / nghỉ giữa hiệp) nếu KHÔNG có nhãn kết thúc rõ ràng
        if not re.search(r"\b(?:FT|AET|AP|HẾT GIỜ|HET GIO|KẾT THÚC|KET THUC)\b", ln, re.I):
            if re.match(
                r"^(?:\d{1,2}:\d{2}\s*(?:AM|PM)?\s+)?(?:LIVE|ĐANG DIỄN RA|DANG DIEN RA|NGHỈ GIỮA HIỆP|NGHI GIUA HIEP|HT\b|\d{1,3}(?:\+\d+)?'\s)",
                ln,
                re.I,
            ) or re.match(r"^\d{1,2}:\d{2}\s+\d{1,3}(?:\+\d+)?\s+", ln):
                continue
        if "|" in ln:
            parts = _collapse_score_triplets([p.strip() for p in ln.split("|") if p.strip()])
            # Bỏ thẻ đỏ đứng riêng (1..4) không phải tỷ số
            parts_clean = [p for p in parts if not re.match(r"^[1-4]$", p)]
            m_sc_idx = next((i for i, p in enumerate(parts_clean) if re.match(r"^\d{1,2}\s*[-:]\s*\d{1,2}$", p)), None)
            if m_sc_idx is not None:
                sc_ft = re.sub(r"\s+", "", parts_clean[m_sc_idx]).replace(":", "-")
                hg, ag = map(int, sc_ft.split("-"))
                if m_sc_idx >= 1 and " vs " in parts_clean[m_sc_idx - 1].lower():
                    h, a = _split_home_away(parts_clean[m_sc_idx - 1])
                    tail_join = " | ".join(parts_clean[m_sc_idx + 1:])
                    ht, co = _extract_ht_and_corners(tail_join)
                    if not ht and len(parts_clean) > m_sc_idx + 1 and re.match(r"^\d{1,2}\s*-\s*\d{1,2}$", parts_clean[m_sc_idx + 1]):
                        ht = re.sub(r"\s+", "", parts_clean[m_sc_idx + 1])
                    if not co and len(parts_clean) > m_sc_idx + 2 and re.match(r"^\d{1,2}\s*-\s*\d{1,2}$", parts_clean[m_sc_idx + 2]):
                        co = re.sub(r"\s+", "", parts_clean[m_sc_idx + 2])
                    _add(h, a, hg, ag, ht, co)
                    continue
                if m_sc_idx >= 1 and m_sc_idx + 1 < len(parts_clean):
                    h_cand = parts_clean[m_sc_idx - 1]
                    a_cand = parts_clean[m_sc_idx + 1]
                    if _is_valid_team_name(h_cand) and _is_valid_team_name(a_cand):
                        tail_join = " | ".join(parts_clean[m_sc_idx + 2:])
                        ht, co = _extract_ht_and_corners(tail_join)
                        _add(h_cand, a_cand, hg, ag, ht, co)
                        continue
                    if m_sc_idx == 1 and len(parts_clean) >= 5 and re.match(r"^\d{1,2}\s*-\s*\d{1,2}$", parts_clean[2]):
                        ht_v = re.sub(r"\s+", "", parts_clean[2])
                        co_v = re.sub(r"\s+", "", parts_clean[3]) if re.match(r"^\d{1,2}\s*-\s*\d{1,2}$", parts_clean[3]) else ""
                        _add(parts_clean[0], parts_clean[4], hg, ag, ht_v, co_v)
                        continue

        # Bỏ tiền tố giờ & FT ở dòng đơn trước khi match
        ln_clean = re.sub(r"^\d{1,2}:\d{2}\s*(?:AM|PM)?\s*", "", ln, flags=re.I)
        ln_clean = re.sub(r"^(?:FT|AET|AP|HẾT GIỜ|KẾT THÚC)\s+", "", ln_clean, flags=re.I).strip()

        m_vs = re.match(r"^(.+?)\s+(?:vs\.?|v\.?)\s+(.+?)\s+(\d{1,2})\s*[-:]\s*(\d{1,2})(.*)$", ln_clean, re.I)
        if m_vs:
            tail = m_vs.group(5) or ""
            ht, co = _extract_ht_and_corners(tail)
            if not co:
                m_co = re.search(r"(?:Góc|Corner[s]?)\s*(\d{1,2}\s*[-:]\s*\d{1,2})", tail, re.I)
                co = re.sub(r"\s+", "", m_co.group(1)).replace(":", "-") if m_co else ""
            _add(m_vs.group(1), m_vs.group(2), int(m_vs.group(3)), int(m_vs.group(4)), ht, co)
            continue

        # Dạng 1b: "Bengaluru U21 3-1 FC Madras U21 HT 2-1 3-2" hoặc "Fulham 1 - 2 Brighton & Hove Albion HT 0-1 4 - 6"
        m_mid = re.match(
            rf"^([{_TEAM_CHAR}]{{3,65}}?)\s+(\d{{1,2}})\s*[-:]\s*(\d{{1,2}})\s+([{_TEAM_CHAR}]{{3,65}}?)(?:\s+[1-4])?(?:\s+HT\s*(\d{{1,2}}\s*-\s*\d{{1,2}}))?(?:\s+(?:Góc|Corner[s]?)?\s*(\d{{1,2}}\s*-\s*\d{{1,2}}))?(?:\s+[+-]?\d+(?:[.,/]\d+)*)*\s*$",
            ln_clean, re.I,
        )
        if m_mid:
            ht_v = re.sub(r"\s+", "", m_mid.group(5) or "")
            co_v = re.sub(r"\s+", "", m_mid.group(6) or "")
            _add(m_mid.group(1), m_mid.group(4), int(m_mid.group(2)), int(m_mid.group(3)), ht_v, co_v)

    # Dạng 2: Raw copy-paste nhiều dòng từ giao diện tab Finished của aiscore.com
    # Hỗ trợ mốc "FT" riêng dòng hoặc "3:30 PM | FT | ...", tên đội xuống 2 dòng, tỷ số/góc tách 3 ô "0 | - | 0"
    _ft_hdr_re = re.compile(r"^(?:\d{1,2}:\d{2}\s*(?:AM|PM)?\s*(?:\|\s*)?)?(?:FT|AET|AP|HẾT GIỜ|KẾT THÚC)(?:\s*\|\s*(.*))?$", re.I)
    _next_match_re = re.compile(r"^(?:\d{1,2}:\d{2}\s*(?:AM|PM)?(?:\s*\|.*)?$|(?:FT|AET|AP|HẾT GIỜ|KẾT THÚC)(?:\s*\|.*)?$)", re.I)
    _league_hdr_re = re.compile(r"^[A-Za-z][A-Za-z\s\.\-]{2,28}:\s+.+")

    for i, ln in enumerate(lines):
        m_hdr = _ft_hdr_re.match(ln.strip())
        if not m_hdr:
            continue
        seed = (m_hdr.group(1) or "").strip()
        win_slice = [seed] if seed else []
        for nxt in lines[i + 1: min(len(lines), i + 21)]:
            ns = nxt.strip()
            if win_slice and (_next_match_re.match(ns) or _league_hdr_re.match(ns)):
                break
            win_slice.append(ns)
        if not win_slice:
            continue
        raw_toks = []
        for w in win_slice:
            for p in w.split("|"):
                ps = p.strip()
                if ps:
                    raw_toks.append(ps)
        toks = _collapse_score_triplets(raw_toks)
        toks = [t for t in toks if not re.match(r"^[1-4]$", t)]
        # Tìm vị trí tỷ số đầu tiên (không đứng ngay sau HT)
        sc_idx = None
        for k, t in enumerate(toks):
            if re.match(r"^\d{1,2}-\d{1,2}$", t):
                prev_t = toks[k - 1].upper() if k > 0 else ""
                if prev_t == "HT":
                    continue
                if k >= 1:
                    sc_idx = k
                    break
        if sc_idx is None:
            continue
        hg, ag = map(int, toks[sc_idx].split("-"))
        home_toks = []
        for ht_tok in toks[:sc_idx]:
            if re.match(r"^(?:\d{1,2}:\d{2}\s*(?:AM|PM)?|FT|AET|AP|HẾT GIỜ|KẾT THÚC)$", ht_tok, re.I):
                continue
            home_toks.append(ht_tok)
        home_cand = " ".join(home_toks).strip()

        away_toks = []
        tail_start = sc_idx + 1
        for k in range(sc_idx + 1, len(toks)):
            tk = toks[k]
            if re.match(r"^HT\b", tk, re.I) or re.match(r"^\d{1,2}-\d{1,2}$", tk) or re.match(r"^[+-]?\d+(?:[.,/]\d+)*$", tk):
                tail_start = k
                break
            if not away_toks:
                if _is_valid_team_name(tk):
                    away_toks.append(tk)
                    tail_start = k + 1
                else:
                    tail_start = k
                    break
            elif len(away_toks) < 3 and (_AWAY_CONT_RE.match(tk) or (len(" ".join(away_toks)) <= 12 and _is_valid_team_name(tk))):
                away_toks.append(tk)
                tail_start = k + 1
            else:
                tail_start = k
                break
        away_cand = " ".join(away_toks).strip()
        if home_cand and away_cand:
            tail_joined = " | ".join(toks[tail_start:])
            ht_v, co_v = _extract_ht_and_corners(tail_joined)
            _add(home_cand, away_cand, hg, ag, ht_v, co_v)

    return results


def _is_finished_match_status(status_str):
    """Chỉ chấp nhận nhãn trạng thái đã kết thúc rõ ràng; chặn mọi trận LIVE (số phút, HT, nghỉ giữa hiệp) hoặc chưa đá."""
    s = str(status_str or "").strip()
    if not s:
        return False
    # Chặn số phút đang đá ("16", "26", "45+1", "78'") hoặc giờ đá ("15:30")
    if re.match(r"^\d{1,3}(?:\+\d+)?'?$", s) or re.match(r"^\d{1,2}:\d{2}$", s):
        return False
    s_norm = re.sub(r"\s+", " ", s.upper()).strip(" .:-|,;")
    # Chặn từ khóa không phải kết thúc (ưu tiên chặn trước; "AET" được phép, chỉ "ET" đơn lẻ bị chặn)
    bad_tokens = (
        "HT", "HALF", "NGHỈ", "NGHI", "H1", "H2", "LIVE",
        "ĐANG", "DANG", "CHƯA", "CHUA", "HOÃN", "HOAN",
        "HỦY", "HUY", "POSTP", "CANC", "ABAN", "SUSP",
        "DELAY", "INT",
    )
    if s_norm == "ET" or any(tok in s_norm for tok in bad_tokens):
        return False
    exact_ft = {
        "FT", "AET", "AP", "PEN",
        "HẾT GIỜ", "HET GIO", "KẾT THÚC", "KET THUC",
        "SAU HIỆP PHỤ", "SAU HIEP PHU",
        "ENDED", "FINISHED", "FULL TIME", "FULL-TIME",
        "AFTER ET", "AFTER PEN",
    }
    if s_norm in exact_ft:
        return True
    prefix_ft = ("FT ", "FT/", "AET ", "AP ", "HẾT GIỜ", "HET GIO", "KẾT THÚC", "KET THUC", "SAU HIỆP PHỤ", "SAU HIEP PHU")
    return s_norm.startswith(prefix_ft)


def extract_aiscore_finished_from_image_b64(image_b64, mime_type="image/jpeg", api_key=""):
    """Đọc ảnh chụp tab Finished của aiscore.com bằng Gemini Vision -> trả về danh sách trận FT + HT + Góc sạch."""
    import base64 as _b64
    from io import BytesIO
    guard_mode = getattr(ldp, "get_monthly_gemini_guard_mode", lambda: "normal")()
    free_key = getattr(ldp, "resolve_gemini_free_api_key", lambda: "")()
    paid_key = ldp.resolve_gemini_api_key(api_key)
    ocr_models = getattr(ldp, "GEMINI_OCR_MODELS", ldp.GEMINI_VISION_MODELS)
    attempts = []
    if free_key:
        for m in ocr_models:
            attempts.append((free_key, True, m))
    elif paid_key and guard_mode != "hard_stop":
        for m in ocr_models:
            attempts.append((paid_key, False, m))
    if not attempts:
        if guard_mode == "hard_stop":
            return {"ok": False, "error": "Đã chạm trần tín dụng Gemini $9.50/$10.00 tháng này — tạm khóa OCR đến ngày 01 tháng sau."}
        return {"ok": False, "error": "Chưa cấu hình GEMINI_API_KEY để đọc ảnh chụp."}
    raw = str(image_b64 or "").strip()
    if "," in raw and raw.lower().startswith("data:"):
        hdr, raw = raw.split(",", 1)
        m_mt = re.search(r"data:([^;]+);base64", hdr, re.I)
        if m_mt:
            mime_type = m_mt.group(1).strip()
    try:
        img_bytes = _b64.b64decode(raw)
    except Exception as ex:
        return {"ok": False, "error": f"Dữ liệu ảnh base64 không hợp lệ: {ex}"}
    if not img_bytes or len(img_bytes) < 500:
        return {"ok": False, "error": "Ảnh rỗng hoặc quá nhỏ."}

    from google import genai
    from google.genai import types
    from PIL import Image

    try:
        pil_img = Image.open(BytesIO(img_bytes)).convert("RGB")
        if pil_img.width > 1600 or pil_img.height > 1600:
            pil_img.thumbnail((1600, 1600))
    except Exception as ex:
        return {"ok": False, "error": f"Không mở được ảnh: {ex}"}

    prompt = (
        "Bạn là bộ trích xuất dữ liệu bóng đá chính xác từ ảnh chụp AiScore (tab Finished trên web HOẶC tab THÍCH / Tất cả trận trên app điện thoại).\n"
        "CHỈ liệt kê các trận bóng đá ĐÃ KẾT THÚC thực sự (FT / AET / AP / Hết giờ) nhìn thấy trong ảnh.\n"
        "Trả về DUY NHẤT 1 JSON array, mỗi phần tử có đúng cấu trúc:\n"
        "{\"home\":\"Tên đội nhà\",\"away\":\"Tên đội khách\",\"hg\":0,\"ag\":1,\"ht\":\"\",\"corners\":\"\",\"status\":\"Hết giờ\"}\n"
        "QUY TẮC LỌC NGHIÊM NGẶT (BẮT BUỘC):\n"
        "- 'status': ghi đúng nhãn trạng thái ở cột trái của trận đó (ví dụ 'Hết giờ', 'FT', 'AET', 'AP', 'Sau hiệp phụ', 'Pen', 'Kết thúc').\n"
        "- CHỈ lấy trận có chữ trạng thái ĐÃ KẾT THÚC rõ ràng ở cột trái ('Hết giờ', 'FT', 'AET', 'AP', 'Sau hiệp phụ', 'Pen', 'Kết thúc') VÀ tỷ số hiển thị màu đen/trắng/xám (KHÔNG phải màu đỏ).\n"
        "- TUYỆT ĐỐI BỎ QUA mọi trận ĐANG DIỄN RA (Live) hoặc CHƯA ĐÁ:\n"
        "  * Cột trái hiện số phút màu đỏ (vd '16', '26', '45+1', \"78'\"), hoặc 'HT', 'Nghỉ giữa hiệp', 'Live', 'Đang diễn ra', 'Hoãn', 'Hủy', 'Postp', 'Canc'.\n"
        "  * Tỷ số hiển thị màu ĐỎ hoặc có biểu tượng nút Play / Video trực tiếp màu xanh dương bên cạnh tỷ số.\n"
        "  * Trận chưa đá (chỉ hiện giờ đá như '15:30', '19:00' mà KHÔNG có chữ 'Hết giờ'/'FT', hoặc tỷ số '-').\n"
        "- Nếu ảnh không có trận nào đã kết thúc thực sự, trả về [].\n"
        "- Chỉ lấy số bàn thắng FT (tỷ số chính to, đậm), KHÔNG lấy odds hay số lượt xem.\n"
        "- Bỏ số thứ hạng trong ngoặc vuông [10], [2], [3], [11] hoặc số thẻ đỏ nhỏ dính cạnh tên đội (ví dụ 'Malut United[10]' -> 'Malut United', '[1] Al-Adalah' -> 'Al-Adalah').\n"
        "- Giữ nguyên ký hiệu đội trẻ/nữ/dự bị (U19, U21, U22, U23, Women, W, B, II, C, Reserves).\n"
        "- 'ht': đọc từ mục 'HT x-y' (để '' nếu không thấy).\n"
        "- 'corners': đọc từ biểu tượng cờ phạt góc 'x-y' (để '' nếu không thấy hoặc hiển thị '-')."
    )

    now_ts = time.time()
    with ldp._GEMINI_LOCK:
        active_cands = [
            (uk, is_fr, m) for uk, is_fr, m in attempts
            if ldp._GEMINI_MODEL_COOLDOWN.get((ldp.mask_secret(uk), m), 0.0) <= now_ts
        ]
    if not active_cands:
        active_cands = list(attempts)

    clients_by_key = {}
    resp = None
    used_model = ""
    used_free = False
    last_err = None
    try:
        for use_key, is_free, cand_model in active_cands:
            try:
                client = clients_by_key.get(use_key)
                if client is None:
                    client = genai.Client(
                        api_key=use_key,
                        http_options=types.HttpOptions(
                            timeout=45000,
                            retry_options=types.HttpRetryOptions(attempts=1),
                        ),
                    )
                    clients_by_key[use_key] = client
                resp = client.models.generate_content(
                    model=cand_model,
                    contents=[prompt, pil_img],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.0,
                        max_output_tokens=getattr(ldp, "GEMINI_PREDICT_MAX_OUTPUT_TOKENS", 2048),
                    ),
                )
                used_model = cand_model
                used_free = is_free
                if hasattr(ldp, "record_gemini_usage"):
                    ldp.record_gemini_usage(
                        used_model,
                        getattr(resp, "usage_metadata", None),
                        task="ocr",
                        service="football",
                        alert_fn=_send_gemini_budget_telegram_alert,
                        is_free_tier=used_free,
                    )
                break
            except Exception as ex:
                last_err = ex
                err_s = str(ex)
                if ldp._is_retryable_model_error(err_s):
                    cd = ldp._cooldown_seconds_for_error(err_s)
                    with ldp._GEMINI_LOCK:
                        ldp._GEMINI_MODEL_COOLDOWN[(ldp.mask_secret(use_key), cand_model)] = time.time() + cd
                    continue
                return {"ok": False, "error": f"Lỗi Gemini Vision ({cand_model}): {ex}"}
    finally:
        try:
            pil_img.close()
        except Exception:
            pass
        del pil_img, img_bytes
    if resp is None:
        return {"ok": False, "error": ldp._short_gemini_err(last_err)}

    raw_json = str(getattr(resp, "text", "") or "").strip()
    raw_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json, flags=re.I | re.S).strip()
    try:
        items = json.loads(raw_json)
    except Exception:
        m_arr = re.search(r"\[.*\]", raw_json, flags=re.S)
        if not m_arr:
            return {"ok": False, "error": "Gemini không trả về danh sách JSON hợp lệ."}
        try:
            items = json.loads(m_arr.group(0))
        except Exception as ex:
            return {"ok": False, "error": f"Lỗi đọc JSON từ Gemini: {ex}"}

    if not isinstance(items, list):
        return {"ok": False, "error": "Dữ liệu Gemini trả về không phải danh sách trận."}

    matches = []
    lines_out = []
    skipped_live = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        st_val = str(it.get("status") or "").strip()
        if not _is_finished_match_status(st_val):
            skipped_live += 1
            continue
        raw_h = re.sub(r"\s*\[\d+\]\s*", " ", str(it.get("home") or "")).strip()
        raw_a = re.sub(r"\s*\[\d+\]\s*", " ", str(it.get("away") or "")).strip()
        h = _clean_web_team_name(raw_h)
        a = _clean_web_team_name(raw_a)
        if not _is_valid_team_name(h) or not _is_valid_team_name(a) or h.lower() == a.lower():
            continue
        try:
            hg = int(it.get("hg"))
            ag = int(it.get("ag"))
        except Exception:
            continue
        if hg < 0 or ag < 0 or hg > 25 or ag > 25:
            continue
        ht_s = str(it.get("ht") or "").strip().replace(" ", "").replace(":", "-")
        if ht_s and not re.match(r"^\d{1,2}-\d{1,2}$", ht_s):
            ht_s = ""
        co_s = str(it.get("corners") or "").strip().replace(" ", "").replace(":", "-")
        if co_s and not re.match(r"^\d{1,2}-\d{1,2}$", co_s):
            co_s = ""
        matches.append({"home": h, "away": a, "hg": hg, "ag": ag, "ht": ht_s, "corners": co_s})
        ln = f"{h} {hg}-{ag} {a}"
        if ht_s:
            ln += f" HT {ht_s}"
        if co_s:
            ln += f" {co_s}"
        lines_out.append(ln)

    return {"ok": True, "model": used_model, "tier": "free" if used_free else "paid", "count": len(matches), "skipped_live": skipped_live, "matches": matches, "lines": lines_out}


def list_open_predictions(limit=80):
    """Liệt kê toàn bộ kèo đang mở (PENDING ưu tiên trước, sau đó WATCH_LIVE) để chấm tay hoặc bỏ qua."""
    init_dna_db()
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            rows = conn.execute(
                """SELECT pred_id, match_date, created_at, giai_dau, tran_dau, home_team, away_team,
                          keo_chinh, ty_le_odds, diem_tin_cay, stake_units, action, status,
                          model_used, thinking_level
                   FROM bot_predictions
                   WHERE status IN ('PENDING', 'WATCH_LIVE')
                   ORDER BY CASE status WHEN 'PENDING' THEN 0 ELSE 1 END, match_date DESC, pred_id DESC
                   LIMIT ?""",
                (int(limit),),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["model_used"] = _resolve_row_model_label(d)
                d["thinking_level"] = _resolve_row_thinking_level(d)
                out.append(d)
            return out
        finally:
            conn.close()


def manual_grade_or_dismiss_prediction(pred_id, score_ft="", score_ht="", corners_ft="", dismiss=False, push_to_sheet=False):
    """Chấm điểm thủ công 1 trận đang mở (đủ FT/HT/Góc) hoặc bỏ qua (VOID) không tính Winrate/PnL/DNA."""
    init_dna_db()
    try:
        pid = int(pred_id)
    except Exception:
        return {"ok": False, "error": "Mã pred_id không hợp lệ."}

    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            row = conn.execute("SELECT * FROM bot_predictions WHERE pred_id=?", (pid,)).fetchone()
        finally:
            conn.close()
    if not row:
        return {"ok": False, "error": f"Không tìm thấy kèo #{pid}."}
    pred = dict(row)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if dismiss:
        with _DB_LOCK:
            conn = _get_db_conn()
            try:
                conn.execute(
                    """UPDATE bot_predictions
                       SET status='VOID', pnl_units=0.0, graded_at=?, source_verified=?
                       WHERE pred_id=?""",
                    (now_str, "Thủ công (Bỏ qua không tra được)", pid),
                )
                conn.commit()
            finally:
                conn.close()
        return {
            "ok": True,
            "dismissed": True,
            "pred_id": pid,
            "breakdown": get_bot_performance_breakdown(),
            "open_predictions": list_open_predictions(),
        }

    ft_clean = str(score_ft or "").strip().replace(" ", "").replace(":", "-")
    m_ft = re.match(r"^(\d{1,2})-(\d{1,2})$", ft_clean)
    if not m_ft:
        return {"ok": False, "error": "Hãy nhập tỷ số FT đúng định dạng, ví dụ: 2-1."}
    hg, ag = int(m_ft.group(1)), int(m_ft.group(2))

    ht_clean = str(score_ht or "").strip().replace(" ", "").replace(":", "-")
    if ht_clean and not re.match(r"^\d{1,2}-\d{1,2}$", ht_clean):
        return {"ok": False, "error": "Tỷ số HT không hợp lệ (ví dụ: 1-0)."}
    co_clean = str(corners_ft or "").strip().replace(" ", "").replace(":", "-")
    if co_clean and not re.match(r"^\d{1,2}-\d{1,2}$", co_clean):
        return {"ok": False, "error": "Tỷ số Góc không hợp lệ (ví dụ: 6-4)."}

    outcome, pnl_u = grade_pick_outcome(
        pred["keo_chinh"], pred["home_team"], pred["away_team"],
        hg, ag,
        odds=pred.get("ty_le_odds") or 1.90,
        stake_units=pred.get("stake_units") or 1.0,
        score_ht=ht_clean,
    )
    if outcome == "PENDING":
        return {"ok": False, "error": "Kèo Hiệp 1 (H1) bắt buộc nhập thêm tỷ số HT (ví dụ: 1-0)."}
    is_tracked_only = not _is_bet_counted_for_bankroll(pred)
    if is_tracked_only:
        pnl_u = 0.0

    res_obj = {
        "slug": pred.get("giai_dau") or "aiscore.com",
        "date": str(pred.get("match_date") or "").replace("-", ""),
        "home": pred["home_team"], "away": pred["away_team"],
        "hg": hg, "ag": ag, "score_ft": ft_clean, "score_ht": ht_clean,
        "corners_ft": co_clean, "source": "aiscore.com (Thủ công)",
    }
    dna_summary = accumulate_team_dna_from_result(pred, res_obj, outcome)
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            conn.execute(
                """UPDATE bot_predictions
                   SET status=?, score_ht=?, score_ft=?, corners_ft=?, pnl_units=?, dna_extracted=?, graded_at=?, source_verified=?
                   WHERE pred_id=?""",
                (outcome, ht_clean, ft_clean, co_clean, pnl_u, dna_summary, now_str, "aiscore.com (Thủ công)", pid),
            )
            conn.commit()
        finally:
            conn.close()

    ldp.save_finished_cache([{
        "date": res_obj["date"], "kickoff_vn": "", "status_raw": "FT",
        "league": pred.get("giai_dau") or "",
        "home": pred["home_team"], "away": pred["away_team"],
        "hg": hg, "ag": ag, "score_ft": ft_clean, "score_ht": ht_clean, "corners_ft": co_clean,
        "scanned_at": now_str, "source": "aiscore.com (Thủ công)",
    }])

    sheet_note = ""
    if push_to_sheet:
        url = ldp.resolve_webapp_url()
        if url:
            try:
                if not is_tracked_only:
                    jr = build_journal_row(pred, res_obj, outcome, pnl_u, now_str)
                    synced_keys = _load_synced_journal_keys()
                    jk = f"{jr.get('Pred_ID')}|{jr.get('Match_Key')}"
                    if jk not in synced_keys:
                        requests.post(url, json={"sheet_name": "Nhat_Ky_Tu_Dong", "mode": "append", "upsert_key": "Pred_ID", "rows": [jr]}, timeout=45)
                        synced_keys.add(jk)
                        _save_synced_journal_keys(synced_keys)
                pr = push_dna_to_google_sheet(url)
                sheet_note = f"Đã đẩy {pr.get('pushed', 0)} ADN lên Ho_So_ADN_Tu_Dong."
            except Exception as ex:
                sheet_note = f"Cảnh báo Sheet: {ex}"

    return {
        "ok": True,
        "pred_id": pid,
        "graded": {
            "pred_id": pid, "tran_dau": pred["tran_dau"], "keo_chinh": pred["keo_chinh"],
            "score_ft": ft_clean, "score_ht": ht_clean, "corners_ft": co_clean,
            "outcome": outcome, "pnl_units": pnl_u, "tracked_only": is_tracked_only,
        },
        "sheet_note": sheet_note,
        "breakdown": get_bot_performance_breakdown(),
        "open_predictions": list_open_predictions(),
    }


def match_and_grade_aiscore_web_text(raw_text, apply_changes=False, push_to_sheet=False):
    """Đối chiếu danh sách copy từ tab Finished của aiscore.com với các kèo PENDING/WATCH_LIVE trong SQLite."""
    init_dna_db()
    parsed = parse_aiscore_web_finished_text(raw_text)
    if not parsed:
        return {
            "ok": False,
            "error": "Chưa nhận diện được trận nào. Hãy copy từ tab Finished trên aiscore.com (hoặc dán dạng: Home 3-1 Away HT 2-1 3-2).",
            "parsed_count": 0,
            "matched": [],
        }

    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            open_rows = [
                dict(r) for r in conn.execute(
                    "SELECT * FROM bot_predictions WHERE status IN ('PENDING', 'WATCH_LIVE') ORDER BY match_date DESC, pred_id DESC"
                ).fetchall()
            ]
        finally:
            conn.close()

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    matched = []
    journal_rows = []
    ft_cache_add = []

    for pred in open_rows:
        hit = _match_finished_result(pred["home_team"], pred["away_team"], parsed)
        if not hit:
            continue
        outcome, pnl_u = grade_pick_outcome(
            pred["keo_chinh"], pred["home_team"], pred["away_team"],
            hit["hg"], hit["ag"],
            odds=pred.get("ty_le_odds") or 1.90,
            stake_units=pred.get("stake_units") or 1.0,
            score_ht=hit.get("score_ht", ""),
        )
        if outcome == "PENDING":
            continue
        is_tracked_only = not _is_bet_counted_for_bankroll(pred)
        if is_tracked_only:
            pnl_u = 0.0
        item = {
            "pred_id": pred["pred_id"],
            "match_date": pred["match_date"],
            "tran_dau": pred["tran_dau"],
            "keo_chinh": pred["keo_chinh"],
            "score_ht": hit.get("score_ht", ""),
            "score_ft": hit["score_ft"],
            "corners_ft": hit.get("corners_ft", ""),
            "outcome": outcome,
            "pnl_units": pnl_u,
            "tracked_only": is_tracked_only,
        }
        matched.append(item)

        if apply_changes:
            dna_summary = accumulate_team_dna_from_result(pred, hit, outcome)
            with _DB_LOCK:
                conn = _get_db_conn()
                try:
                    conn.execute(
                        """UPDATE bot_predictions
                           SET status=?, score_ht=?, score_ft=?, corners_ft=?, pnl_units=?, dna_extracted=?, graded_at=?, source_verified=?
                           WHERE pred_id=?""",
                        (outcome, hit.get("score_ht", ""), hit["score_ft"], hit.get("corners_ft", ""), pnl_u, dna_summary, now_str, "aiscore.com (Finished)", pred["pred_id"]),
                    )
                    conn.commit()
                finally:
                    conn.close()
            ft_cache_add.append({
                "date": str(pred.get("match_date") or "").replace("-", ""),
                "kickoff_vn": "", "status_raw": "FT",
                "league": pred.get("giai_dau") or "",
                "home": pred["home_team"], "away": pred["away_team"],
                "hg": hit["hg"], "ag": hit["ag"],
                "score_ft": hit["score_ft"], "score_ht": hit.get("score_ht", ""),
                "corners_ft": hit.get("corners_ft", ""),
                "scanned_at": now_str, "source": "aiscore.com (Finished)",
            })
            if not is_tracked_only:
                journal_rows.append(build_journal_row(pred, hit, outcome, pnl_u, now_str))

    sheet_note = ""
    if apply_changes and matched:
        if ft_cache_add:
            ldp.save_finished_cache(ft_cache_add)
        if push_to_sheet:
            url = ldp.resolve_webapp_url()
            if url:
                try:
                    if journal_rows:
                        synced_keys = _load_synced_journal_keys()
                        dedup = [jr for jr in journal_rows if f"{jr.get('Pred_ID')}|{jr.get('Match_Key')}" not in synced_keys]
                        if dedup:
                            requests.post(url, json={"sheet_name": "Nhat_Ky_Tu_Dong", "mode": "append", "upsert_key": "Pred_ID", "rows": dedup}, timeout=45)
                            for jr in dedup:
                                synced_keys.add(f"{jr.get('Pred_ID')}|{jr.get('Match_Key')}")
                            _save_synced_journal_keys(synced_keys)
                    pr = push_dna_to_google_sheet(url)
                    sheet_note = f"Đã đồng bộ {len(journal_rows)} kèo BET vào Nhat_Ky_Tu_Dong & đẩy {pr.get('pushed', 0)} ADN lên Ho_So_ADN_Tu_Dong."
                except Exception as ex:
                    sheet_note = f"Cảnh báo Sheet: {ex}"

    return {
        "ok": True,
        "applied": bool(apply_changes),
        "parsed_count": len(parsed),
        "parsed_sample": [f"{p['home']} {p['score_ft']} {p['away']}" for p in parsed[:15]],
        "matched_count": len(matched),
        "matched": matched,
        "sheet_note": sheet_note,
        "breakdown": get_bot_performance_breakdown() if apply_changes else None,
    }


def _team_tag(name):
    s = _collapse_dotted_abbr(_strip_accents(name).lower())
    s_clean = re.sub(r"[^a-z0-9\s]", " ", s)
    s_clean = " ".join(s_clean.split())
    is_w = bool(re.search(r"\b(women|woman|nu|femenino|feminin|frauen|femminile|w)\b", s_clean))
    is_r = bool(re.search(r"\b(reserves|reserve|doi du bi|khu bao ton)\b", s_clean))
    is_u = ""
    mu = re.search(r"\bu\s*(1[6-9]|2[0-3])\b", s_clean)
    if mu:
        is_u = f"u{mu.group(1)}"
    # Tách đội hình B / II / C / III (VD: Benfica B, Real Sociedad II, SD Eibar C) khỏi đội 1
    squad_tier = ""
    if not is_u and not is_r:
        if re.search(r"\b(b|ii)$", s_clean):
            squad_tier = "b"
        elif re.search(r"\b(c|iii)$", s_clean):
            squad_tier = "c"
    return (is_w, is_r, is_u, squad_tier)


_MATCH_GENERIC_TOKENS = {
    "city", "town", "united", "sport", "athletic", "wanderers", "rovers",
    "warriors", "county", "albion", "university", "college", "police",
    "team", "youth", "academy", "js", "real", "inter", "saint",
}


def _core_tokens(norm_s):
    return {t for t in str(norm_s or "").split() if t and t not in _MATCH_GENERIC_TOKENS}


def _parse_ymd_date(val):
    s = str(val or "").strip()[:10].replace("-", "")
    if re.match(r"^\d{8}$", s):
        try:
            return datetime.strptime(s, "%Y%m%d").date()
        except Exception:
            return None
    return None


def _dates_within_days(d1, d2, max_days=1):
    dt1 = _parse_ymd_date(d1)
    dt2 = _parse_ymd_date(d2)
    if not dt1 or not dt2:
        return True
    return abs((dt1 - dt2).days) <= max_days


def _norm_for_match(name):
    s = normalize_team_name(canonicalize_team_name(name))
    if not s:
        return ""
    s = s.replace("viet nam", "vietnam").replace("'", "").replace("’", "")
    s = re.sub(r"\b(doi du bi|khu bao ton|bao hiem|reserves|reserve|women|woman|nu|w|femenino|feminin|frauen|femminile|u\s*-?\s*(?:1[6-9]|2[0-3]))\b", " ", s)
    # Chuẩn hóa từ dịch máy Việt <-> Anh phổ biến (thứ tự dài trước ngắn)
    for pat, rep in (
        (r"\bthanh pho\b", "city"),
        (r"\bthi tran\b", "town"),
        (r"\bbong da\b", " "),
        (r"\btro treu\b", "ironi"),
        (r"\bcong an\b", "police"),
        (r"\bcao dang\b", "university"),
        (r"\bdai hoc\b", "university"),
        (r"\bthe thao tre\b", "js"),
        (r"\bthe thao\b", "sport"),
        (r"\bdoan ket\b", "united"),
        (r"\bthong nhat\b", "united"),
        (r"\butd\b", "united"),
        (r"\bwand\b", "wanderers"),
        (r"\bath\b", "athletic"),
        (r"\bsporting\b", "sport"),
    ):
        s = re.sub(pat, rep, s)
    return " ".join(s.split()).strip()


def _match_finished_result(home_team, away_team, finished_list, expected_date=""):
    nh = _norm_for_match(home_team)
    na = _norm_for_match(away_team)
    if not nh or not na:
        return None
    th = _team_tag(home_team)
    ta = _team_tag(away_team)

    def _sim(a, b):
        if not a or not b:
            return 0.0
        if a == b:
            return 1.0
        ac, bc = a.replace(" ", ""), b.replace(" ", "")
        if ac == bc:
            return 0.98
        base = 0.0
        if len(a) >= 4 and len(b) >= 4 and (a in b or b in a):
            base = 0.88
        elif len(ac) >= 4 and len(bc) >= 4 and (ac in bc or bc in ac):
            base = 0.86
        else:
            tok_a, tok_b = set(a.split()), set(b.split())
            jac = (len(tok_a & tok_b) / len(tok_a | tok_b)) if (tok_a and tok_b) else 0.0
            seq = difflib.SequenceMatcher(None, ac, bc).ratio()
            # Giữ an toàn: chỉ tin SequenceMatcher cao khi >= 0.78
            base = max(jac, seq) if seq >= 0.78 else jac
        core_a, core_b = _core_tokens(a), _core_tokens(b)
        if core_a and core_b:
            ca, cb = " ".join(sorted(core_a)), " ".join(sorted(core_b))
            if core_a == core_b and len(ca) >= 4:
                base = max(base, 0.90)
            elif len(ca) >= 5 and len(cb) >= 5 and (core_a.issubset(core_b) or core_b.issubset(core_a)):
                base = max(base, 0.80)
        return base

    best = None
    best_sc = 0.0
    best_swapped = False
    norm_items = []
    for item in finished_list:
        raw_h = item.get("home") or item.get("norm_home") or ""
        raw_a = item.get("away") or item.get("norm_away") or ""
        ih = _norm_for_match(raw_h)
        ia = _norm_for_match(raw_a)
        ith = _team_tag(raw_h)
        ita = _team_tag(raw_a)
        norm_items.append((item, ih, ia, ith, ita))

        # Khớp thuận chiều Home-Away
        if ith == th and ita == ta:
            s1 = _sim(nh, ih)
            s2 = _sim(na, ia)
            if s1 >= 0.65 and s2 >= 0.65:
                sc = (s1 + s2) / 2.0
                if sc > best_sc:
                    best_sc = sc
                    best = item
                    best_swapped = False

        # Khớp đảo chiều (sân trung lập / Siêu cúp như Al Ahli vs Al Nassr) — đòi hỏi độ giống rất cao >= 0.85
        if ith == ta and ita == th:
            r1 = _sim(nh, ia)
            r2 = _sim(na, ih)
            if r1 >= 0.85 and r2 >= 0.85:
                sc = (r1 + r2) / 2.0 - 0.02
                if sc > best_sc:
                    best_sc = sc
                    best = item
                    best_swapped = True

    # Single-Side Unique Anchor Fallback: chỉ chạy khi khớp 2 đội chưa ra kết quả
    if not best:
        date_items = [
            row for row in norm_items
            if (not expected_date or _dates_within_days(expected_date, row[0].get("date", ""), max_days=1))
        ]
        core_nh = " ".join(sorted(_core_tokens(nh)))
        core_na = " ".join(sorted(_core_tokens(na)))
        home_ok = len(core_nh) >= 6 or len(nh.split()) >= 2
        away_ok = len(core_na) >= 6 or len(na.split()) >= 2

        home_hits = []
        away_hits = []
        for item, ih, ia, ith, ita in date_items:
            if ith == th and ita == ta:
                if home_ok and _sim(nh, ih) >= 0.90:
                    home_hits.append(item)
                if away_ok and _sim(na, ia) >= 0.90:
                    away_hits.append(item)

        anchor_cands = []
        if len(home_hits) == 1:
            # Đảm bảo không có trận nào khác (cùng hạng đội nhà & khoảng ngày) trùng đội nhà
            all_h_cnt = sum(1 for _, ih, _, ith, _ in date_items if ith == th and _sim(nh, ih) >= 0.90)
            if all_h_cnt == 1:
                anchor_cands.append(home_hits[0])
        if len(away_hits) == 1:
            all_a_cnt = sum(1 for _, _, ia, _, ita in date_items if ita == ta and _sim(na, ia) >= 0.90)
            if all_a_cnt == 1:
                cand_a = away_hits[0]
                if not any(c is cand_a for c in anchor_cands):
                    anchor_cands.append(cand_a)
        if len(anchor_cands) == 1:
            best = anchor_cands[0]
            best_swapped = False

    if not best:
        return None
    if best_swapped:
        flipped = dict(best)
        flipped["home"], flipped["away"] = best.get("away"), best.get("home")
        flipped["hg"], flipped["ag"] = best.get("ag"), best.get("hg")
        flipped["score_ft"] = f"{flipped['hg']}-{flipped['ag']}"
        ht_s = str(best.get("score_ht") or "")
        if "-" in ht_s:
            p = ht_s.split("-", 1)
            flipped["score_ht"] = f"{p[1]}-{p[0]}"
        co_s = str(best.get("corners_ft") or "")
        if "-" in co_s:
            p = co_s.split("-", 1)
            flipped["corners_ft"] = f"{p[1]}-{p[0]}"
        return flipped
    return best


def accumulate_team_dna_from_result(pred_row, res_obj, outcome_status):
    """Đúc kết & tích lũy Hồ Sơ ADN 4 chiều cho CẢ 2 ĐỘI sau khi trận kết thúc vào SQLite."""
    init_dna_db()
    hg, ag = int(res_obj["hg"]), int(res_obj["ag"])
    tot_g = hg + ag
    ht_str = res_obj.get("score_ht") or ""
    cor_str = res_obj.get("corners_ft") or ""
    giai = str(pred_row.get("giai_dau") or res_obj.get("slug") or "").strip()
    keo = str(pred_row.get("keo_chinh") or "").strip()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Phân tích góc nếu có
    tot_cor = None
    if "-" in cor_str:
        try:
            c1, c2 = map(int, cor_str.split("-", 1))
            tot_cor = c1 + c2
        except Exception:
            pass

    # Phân tích nhịp độ H1 vs H2 (chỉ gắn "Bùng nổ H2" khi tổng bàn >= 3 & H2 >= 2, hoặc H2 >= 3)
    ht_note = ""
    if "-" in ht_str:
        try:
            hh, ah = map(int, ht_str.split("-", 1))
            h1_g = hh + ah
            h2_g = max(0, tot_g - h1_g)
            if h2_g >= 3 or (tot_g >= 3 and h2_g >= 2):
                ht_note = f"Bùng nổ H2 ({h2_g} bàn H2, tổng {tot_g} bàn FT)"
            elif h1_g == 0 and h2_g == 2 and tot_g == 2:
                ht_note = "H1 chặt chẽ (0-0 HT), định đoạt H2 (tổng 2 bàn)"
            elif h1_g >= 2 and h2_g == 0:
                ht_note = "Đánh phủ đầu H1, khóa chặt H2 (0-0)"
            elif tot_g <= 1:
                ht_note = "Thực dụng chặt chẽ cả trận"
        except Exception:
            pass

    def _summarize_ev_tag(merged_ev_text):
        """Tổng hợp chỉ số lũy kế ngắn gọn từ evidence_log (không phá hủy nhận định gốc)."""
        ev_lines = [ln.strip() for ln in str(merged_ev_text or "").splitlines() if ln.strip()]
        goals_list = []
        cor_list = []
        for ln in ev_lines:
            m_g = re.search(r"FT\s*(\d{1,2})-(\d{1,2})", ln)
            if m_g:
                goals_list.append(int(m_g.group(1)) + int(m_g.group(2)))
            m_c = re.search(r"Góc\s*(?:FT\s*)?(\d{1,2})-(\d{1,2})", ln, re.I)
            if m_c:
                cor_list.append(int(m_c.group(1)) + int(m_c.group(2)))
        if len(goals_list) < 2:
            return ""
        n = len(goals_list)
        avg_g = sum(goals_list) / n
        over25 = sum(1 for g in goals_list if g >= 3)
        tag = f"[Lũy kế {n}T: TB {avg_g:.1f} bàn, Tài2.5 {over25}/{n}"
        if cor_list:
            tag += f", TB {sum(cor_list)/len(cor_list):.1f} góc"
        tag += "]"
        return tag

    def _strip_luy_ke_tag(txt):
        return re.sub(r"\s*\[Lũy kế[^\]]*\]\s*", " ", str(txt or "")).strip()

    def _is_missing_corner_text(txt):
        s = str(txt or "").strip().lower()
        return (not s) or ("chưa có dữ liệu góc" in s)

    def _build_side_dna(team_name, opp_name, is_home):
        gf, ga = (hg, ag) if is_home else (ag, hg)
        venue = "sân nhà" if is_home else "sân khách"
        if gf - ga >= 2:
            hdp_dna = f"Uy tín cửa trên {venue} (thắng cách biệt {gf}-{ga} trước {opp_name})"
        elif gf > ga:
            hdp_dna = f"Thắng tối thiểu {venue} ({gf}-{ga})"
        elif gf == ga:
            hdp_dna = f"Lì lợm giữ điểm {venue} (hòa {gf}-{ga})"
        else:
            hdp_dna = f"Cần thận trọng kèo chấp {venue} (thua {gf}-{ga} trước {opp_name})"

        if ht_note:
            goal_dna = ht_note
        elif tot_g >= 3:
            goal_dna = f"Nhịp độ cởi mở, dễ nổ Tài ({tot_g} bàn FT)"
        elif tot_g <= 1:
            goal_dna = f"Thực dụng chặt chẽ, thiên Xỉu ({tot_g} bàn FT)"
        else:
            goal_dna = f"Nhịp độ trung bình ({tot_g} bàn FT)"

        if tot_cor is not None:
            cor_dna = f"Máy cày góc ({cor_str}, tổng {tot_cor} góc)" if tot_cor >= 10 else f"Ít phạt góc ({cor_str}, tổng {tot_cor} góc)"
        else:
            cor_dna = ""

        if outcome_status in ("WIN", "HALF_WIN"):
            rule = f"Kèo '{keo}' đã kiểm chứng {outcome_status} ({res_obj['score_ft']}) -> tiếp tục ưu tiên mẫu hình tương tự."
        elif outcome_status in ("LOSS", "HALF_LOSS"):
            rule = f"Cảnh báo: Kèo '{keo}' bị {outcome_status} ({res_obj['score_ft']}) -> siết chặt bộ lọc khi gặp lại {team_name}."
        else:
            rule = f"Kèo '{keo}' hòa tiền ({res_obj['score_ft']}) -> chờ tín hiệu In-Play."
        evidence = f"[{now_str[:10]}] {pred_row['tran_dau']} FT {res_obj['score_ft']}" + (f" (HT {ht_str})" if ht_str else "") + (f" Góc {cor_str}" if cor_str else "") + f" | {keo} => {outcome_status}"
        return hdp_dna, goal_dna, cor_dna, rule, evidence

    summary_parts = []
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            for t_name, opp_name, is_h in [
                (pred_row["home_team"], pred_row["away_team"], True),
                (pred_row["away_team"], pred_row["home_team"], False),
            ]:
                canon_t = canonicalize_team_name(t_name)
                norm = normalize_team_name(canon_t)
                if not norm:
                    continue
                giai_canon = canonicalize_league_name(giai)
                hdp_dna, goal_dna, cor_dna, rule, ev_line = _build_side_dna(canon_t, canonicalize_team_name(opp_name), is_h)
                # Giữ đúng 1 hồ sơ ADN duy nhất theo norm_name (ưu tiên giữ nội dung curated nếu đã có)
                cur_row = conn.execute(
                    """SELECT source, team_name, league, matches_tracked, handicap_dna, goal_tempo_dna,
                              corner_dna, next_match_rule, evidence_log
                       FROM team_dna WHERE norm_name=?
                       ORDER BY CASE source WHEN 'curated' THEN 1 WHEN 'bot_accumulated' THEN 2 ELSE 3 END LIMIT 1""",
                    (norm,),
                ).fetchone()
                old_ev = (cur_row["evidence_log"] or "") if cur_row else ""
                # Chống cộng trùng matches_tracked / evidence_log kể cả khi lệch ngày hoặc khác nội dung kèo
                new_nh = normalize_team_name(canonicalize_team_name(pred_row["home_team"]))
                new_na = normalize_team_name(canonicalize_team_name(pred_row["away_team"]))
                new_ft = str(res_obj["score_ft"]).strip()
                already_logged = False
                for ex_ln in old_ev.splitlines():
                    m_ex = re.search(r"\]\s*(.+?)\s+FT\s+(\d{1,2}-\d{1,2})", ex_ln)
                    if not m_ex:
                        continue
                    ex_h, ex_a = _split_home_away(m_ex.group(1))
                    if (
                        normalize_team_name(canonicalize_team_name(ex_h)) == new_nh
                        and normalize_team_name(canonicalize_team_name(ex_a)) == new_na
                        and m_ex.group(2) == new_ft
                    ):
                        already_logged = True
                        break
                merged_ev = old_ev if already_logged else (ev_line + ("\n" + old_ev if old_ev else ""))[:1500]
                old_cnt = int(cur_row["matches_tracked"] or 0) if cur_row else 0
                new_cnt = old_cnt if (cur_row and already_logged) else (old_cnt + 1)

                if cur_row and cur_row["source"] == "curated":
                    old_cor = str(cur_row["corner_dna"] or "").strip()
                    new_cor = cor_dna if (_is_missing_corner_text(old_cor) and cor_dna) else old_cor
                    conn.execute(
                        "UPDATE team_dna SET matches_tracked=?, corner_dna=?, evidence_log=?, updated_at=? WHERE norm_name=? AND source='curated'",
                        (new_cnt, new_cor, merged_ev, now_str, norm),
                    )
                    conn.execute("DELETE FROM team_dna WHERE norm_name=? AND source!='curated'", (norm,))
                else:
                    old_hdp = str(cur_row["handicap_dna"] or "").strip() if cur_row else ""
                    old_goal = str(cur_row["goal_tempo_dna"] or "").strip() if cur_row else ""
                    old_cor = str(cur_row["corner_dna"] or "").strip() if cur_row else ""
                    old_rule = str(cur_row["next_match_rule"] or "").strip() if cur_row else ""

                    # Bảo toàn góc cũ nếu trận mới không có dữ liệu góc (VD LiveScore)
                    final_cor = cor_dna if cor_dna else (old_cor if not _is_missing_corner_text(old_cor) else "")

                    # Bảo toàn nhận định lịch sử nhiều trận thay vì ghi đè trắng bằng 1 câu mới nhất
                    luy_ke_tag = _summarize_ev_tag(merged_ev)
                    if old_hdp and (old_cnt >= 2 or len(old_hdp) >= 65):
                        final_hdp = _strip_luy_ke_tag(old_hdp)
                    else:
                        final_hdp = hdp_dna
                    if old_goal and (old_cnt >= 2 or len(old_goal) >= 55):
                        base_goal = _strip_luy_ke_tag(old_goal)
                        final_goal = f"{base_goal} {luy_ke_tag}".strip() if luy_ke_tag else base_goal
                    else:
                        final_goal = f"{goal_dna} {luy_ke_tag}".strip() if luy_ke_tag else goal_dna
                    final_rule = old_rule if (old_rule and old_cnt >= 2 and len(old_rule) >= 70) else rule

                    conn.execute("DELETE FROM team_dna WHERE norm_name=? AND source!='bot_accumulated'", (norm,))
                    conn.execute(
                        """INSERT INTO team_dna (norm_name, source, team_name, league, matches_tracked, handicap_dna, goal_tempo_dna, corner_dna, next_match_rule, evidence_log, updated_at)
                           VALUES (?, 'bot_accumulated', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                           ON CONFLICT(norm_name, source) DO UPDATE SET
                             team_name=excluded.team_name, league=excluded.league,
                             matches_tracked=excluded.matches_tracked,
                             handicap_dna=excluded.handicap_dna, goal_tempo_dna=excluded.goal_tempo_dna,
                             corner_dna=excluded.corner_dna, next_match_rule=excluded.next_match_rule,
                             evidence_log=excluded.evidence_log, updated_at=excluded.updated_at""",
                        (norm, canon_t, giai_canon, new_cnt, final_hdp, final_goal, final_cor, final_rule, merged_ev, now_str),
                    )
                summary_parts.append(f"{canon_t}: {hdp_dna}; {goal_dna}")
            conn.commit()
        finally:
            conn.close()
    return " | ".join(summary_parts)


def _classify_market_type(keo_chinh):
    """Phân loại kèo chính để thống kê hiệu suất: Handicap (Châu Á) / Tài Xỉu bàn thắng (O/U) / BTTS / Khác."""
    k = str(keo_chinh or "").strip().lower()
    k_ascii = _strip_accents(k)
    if ("tài" in k or "tai" in k_ascii or "over" in k or "xỉu" in k or "xiu" in k_ascii or "under" in k) and "góc" not in k and "goc" not in k_ascii:
        return "Tài Xỉu bàn thắng (O/U)"
    if "btts" in k or "hai đội ghi bàn" in k or "cả hai đội" in k:
        return "BTTS (Hai đội ghi bàn)"
    if re.search(r"([+-]\s*\d+(?:[.,]\d+)?(?:/\d+(?:[.,]\d+)?)?|0\s*:\s*0|\bdnb\b|đồng banh|dong banh|cửa dưới|cua duoi|cửa trên|cua tren|chấp|chap)", k):
        return "Handicap (Châu Á)"
    if "góc" in k or "goc" in k_ascii:
        return "Phạt góc"
    return "1X2 / Khác"


def _agg_bucket(rows):
    wins = sum(1 for r in rows if r["status"] in ("WIN", "HALF_WIN"))
    losses = sum(1 for r in rows if r["status"] in ("LOSS", "HALF_LOSS"))
    pushes = sum(1 for r in rows if r["status"] == "PUSH")
    graded = wins + losses + pushes
    wr = round((wins * 100.0 / (wins + losses)), 1) if (wins + losses) > 0 else 0.0
    pnl = round(sum(float(r["pnl_units"] or 0.0) for r in rows), 2)
    return {
        "graded": graded,
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "win_rate_pct": wr,
        "pnl_units": pnl,
    }


def get_bot_performance_breakdown():
    """Tổng hợp kết quả dự đoán đã chấm theo: Thang điểm, Loại kèo (Handicap / Tài Xỉu), và Giải đấu."""
    init_dna_db()
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            graded_rows = [
                dict(r) for r in conn.execute(
                    "SELECT created_at, match_date, source, tran_dau, home_team, away_team, giai_dau, keo_chinh, diem_tin_cay, status, pnl_units, action, model_used "
                    "FROM bot_predictions WHERE status IN ('WIN','HALF_WIN','LOSS','HALF_LOSS','PUSH')"
                ).fetchall()
            ]
            pending_cnt = conn.execute("SELECT COUNT(*) FROM bot_predictions WHERE status='PENDING'").fetchone()[0]
        finally:
            conn.close()

    # Tập kèo đã gửi Telegram (telegram_sent_locked HOẶC khớp sent_keys trong state)
    sent_keys = (load_bot_state() or {}).get("sent_keys") or {}
    sk_old, sk_new = set(), set()
    for k in sent_keys.keys():
        parts = [p.strip().lower() for p in str(k).split("|")]
        if len(parts) == 3:
            if " vs " in parts[1]:
                sk_old.add((parts[0], parts[1]))
            else:
                sk_new.add((parts[0], parts[1], parts[2]))

    def _is_tg_sent_row(r):
        if str(r.get("source") or "") in ("telegram_sent_locked", "live_scan_locked"):
            return True
        md = str(r.get("match_date") or "").strip().lower()
        td = str(r.get("tran_dau") or "").strip().lower()
        if (md, td) in sk_old:
            return True
        nh = normalize_team_name(r.get("home_team") or "")
        na = normalize_team_name(r.get("away_team") or "")
        if (md, nh, na) in sk_new:
            return True
        return False

    tg_rows = [r for r in graded_rows if _is_tg_sent_row(r)]

    # Winrate & PnL tổng quan tính các kèo thực tế (BET thường >= 8.0; kèo quét lại Live thủ công > 7.0)
    eligible_overall_rows = [
        r for r in graded_rows
        if _is_bet_counted_for_bankroll(r)
    ]
    overall = _agg_bucket(eligible_overall_rows)
    overall["pending"] = pending_cnt
    overall["tracked_under8"] = len(graded_rows) - len(eligible_overall_rows)
    overall["tg_graded"] = len(tg_rows)

    def _score_band_label(sc_val):
        try:
            sc = float(sc_val or 0)
        except Exception:
            sc = 0.0
        if sc >= 9.0:
            return "9,0 trở lên"
        if sc >= 8.5:
            return "8,5 – 8,9"
        if sc >= 8.0:
            return "8,0 – 8,4"
        if sc >= 7.5:
            return "7,5 – 7,9"
        if sc >= 7.0:
            return "7,0 – 7,4"
        if sc >= 6.5:
            return "6,5 – 6,9"
        return "Dưới 6,5"

    band_order = ["9,0 trở lên", "8,5 – 8,9", "8,0 – 8,4", "7,5 – 7,9", "7,0 – 7,4", "6,5 – 6,9", "Dưới 6,5"]
    band_rank = {lbl: i for i, lbl in enumerate(band_order)}
    market_order = ["Handicap (Châu Á)", "Tài Xỉu bàn thắng (O/U)", "BTTS (Hai đội ghi bàn)", "Phạt góc", "1X2 / Khác"]

    def _agg_ls_bucket(rs):
        base = _agg_bucket(rs)
        ah_rs = [x for x in rs if _classify_market_type(x.get("keo_chinh")) == "Handicap (Châu Á)"]
        ou_rs = [x for x in rs if _classify_market_type(x.get("keo_chinh")) == "Tài Xỉu bàn thắng (O/U)"]
        ah_agg = _agg_bucket(ah_rs) if ah_rs else {"wins": 0, "losses": 0, "pushes": 0, "graded": 0, "pnl_units": 0.0}
        ou_agg = _agg_bucket(ou_rs) if ou_rs else {"wins": 0, "losses": 0, "pushes": 0, "graded": 0, "pnl_units": 0.0}
        base.update({
            "ah_wins": ah_agg["wins"],
            "ah_losses": ah_agg["losses"],
            "ah_graded": ah_agg["graded"],
            "ah_pnl": ah_agg["pnl_units"],
            "ou_wins": ou_agg["wins"],
            "ou_losses": ou_agg["losses"],
            "ou_graded": ou_agg["graded"],
            "ou_pnl": ou_agg["pnl_units"],
        })
        return base

    def _build_scope_breakdown(src_rows):
        score_tiers = [
            ("9,0 trở lên", [r for r in src_rows if float(r.get("diem_tin_cay") or 0) >= 9.0]),
            ("8,5 – 8,9", [r for r in src_rows if 8.5 <= float(r.get("diem_tin_cay") or 0) < 9.0]),
            ("8,0 – 8,4", [r for r in src_rows if 8.0 <= float(r.get("diem_tin_cay") or 0) < 8.5]),
            ("7,5 – 7,9", [r for r in src_rows if 7.5 <= float(r.get("diem_tin_cay") or 0) < 8.0]),
            ("7,0 – 7,4", [r for r in src_rows if 7.0 <= float(r.get("diem_tin_cay") or 0) < 7.5]),
            ("6,5 – 6,9", [r for r in src_rows if 6.5 <= float(r.get("diem_tin_cay") or 0) < 7.0]),
            ("Dưới 6,5", [r for r in src_rows if float(r.get("diem_tin_cay") or 0) < 6.5]),
        ]
        s_by_score = [{"label": lbl, **_agg_bucket(rs)} for lbl, rs in score_tiers]

        market_buckets = {}
        for r in src_rows:
            mt = _classify_market_type(r.get("keo_chinh"))
            market_buckets.setdefault(mt, []).append(r)
        s_by_market = [{"label": mt, **_agg_bucket(market_buckets[mt])} for mt in market_order if mt in market_buckets]

        s_by_score_market = []
        for lbl, rs in score_tiers:
            ah_rs = [x for x in rs if _classify_market_type(x.get("keo_chinh")) == "Handicap (Châu Á)"]
            ou_rs = [x for x in rs if _classify_market_type(x.get("keo_chinh")) == "Tài Xỉu bàn thắng (O/U)"]
            s_by_score_market.append({"label": lbl, "ah": _agg_bucket(ah_rs), "ou": _agg_bucket(ou_rs)})

        league_buckets = {}
        lg_sc_buckets = {}
        for r in src_rows:
            lg = canonicalize_league_name(r.get("giai_dau") or "Chưa rõ giải")
            sb = _score_band_label(r.get("diem_tin_cay"))
            league_buckets.setdefault(lg, []).append(r)
            lg_sc_buckets.setdefault((lg, sb), []).append(r)

        s_by_league = [{"label": lg, **_agg_bucket(rs)} for lg, rs in league_buckets.items()]
        s_by_league.sort(key=lambda x: (-x["graded"], -x["pnl_units"], x["label"]))

        s_by_league_score = [
            {"league": lg, "score_band": sb, **_agg_ls_bucket(rs)}
            for (lg, sb), rs in lg_sc_buckets.items()
        ]
        s_by_league_score.sort(
            key=lambda x: (
                -league_buckets.get(x["league"], []).__len__(),
                x["league"].lower(),
                band_rank.get(x["score_band"], 99),
            )
        )

        grouped_map = {}
        for item in s_by_league_score:
            grouped_map.setdefault(item["league"], []).append({k: v for k, v in item.items() if k != "league"})
        s_by_league_grouped = [
            {
                "league": lg,
                "total": _agg_ls_bucket(league_buckets[lg]),
                "bands": sorted(grouped_map.get(lg, []), key=lambda b: band_rank.get(b["score_band"], 99)),
            }
            for lg in [x["label"] for x in s_by_league]
        ]

        date_buckets = {}
        date_sc_buckets = {}
        model_buckets = {}
        model_sc_buckets = {}
        for r in src_rows:
            d_key = str(r.get("match_date") or r.get("created_at") or "").strip()[:10] or "Chưa rõ"
            sb = _score_band_label(r.get("diem_tin_cay"))
            date_buckets.setdefault(d_key, []).append(r)
            date_sc_buckets.setdefault((d_key, sb), []).append(r)
            m_lbl = _resolve_row_model_label(r)
            tl_lbl = _resolve_row_thinking_level(r)
            if m_lbl == "Fallback tĩnh":
                m_key = m_lbl
            elif tl_lbl == "Tắt (Lite)":
                m_key = f"{m_lbl} [Lite]"
            elif tl_lbl:
                m_key = f"{m_lbl} [{tl_lbl}]"
            else:
                m_key = m_lbl
            model_buckets.setdefault(m_key, []).append(r)
            model_sc_buckets.setdefault((m_key, sb), []).append(r)

        s_by_date = [{"label": d, **_agg_ls_bucket(date_buckets[d])} for d in sorted(date_buckets.keys(), reverse=True)]
        s_by_date_grouped = [
            {
                "date": d,
                "total": _agg_ls_bucket(date_buckets[d]),
                "bands": [
                    {"score_band": sb, **_agg_ls_bucket(date_sc_buckets[(d, sb)])}
                    for sb in band_order
                    if (d, sb) in date_sc_buckets
                ],
            }
            for d in sorted(date_buckets.keys(), reverse=True)
        ]
        s_by_model = [{"label": m, **_agg_ls_bucket(rs)} for m, rs in model_buckets.items()]
        s_by_model.sort(key=lambda x: (-x["graded"], -x["pnl_units"], x["label"]))
        s_by_model_grouped = [
            {
                "model": m["label"],
                "total": _agg_ls_bucket(model_buckets[m["label"]]),
                "bands": [
                    {"score_band": sb, **_agg_ls_bucket(model_sc_buckets[(m["label"], sb)])}
                    for sb in band_order
                    if (m["label"], sb) in model_sc_buckets
                ],
            }
            for m in s_by_model
        ]

        return {
            "by_score": s_by_score,
            "by_market": s_by_market,
            "by_score_market": s_by_score_market,
            "by_date": s_by_date,
            "by_date_grouped": s_by_date_grouped,
            "by_model": s_by_model,
            "by_model_grouped": s_by_model_grouped,
            "by_league": s_by_league,
            "by_league_score": s_by_league_score,
            "by_league_grouped": s_by_league_grouped,
        }

    bet_scope = _build_scope_breakdown(eligible_overall_rows)
    tg_scope = _build_scope_breakdown(tg_rows)
    all_scope = _build_scope_breakdown(graded_rows)

    return {
        "overall": overall,
        **all_scope,
        "scopes": {
            "bet": bet_scope,
            "tg": tg_scope,
            "all": all_scope,
        },
    }


_FINISHED_CACHE_MEM = {"mtime": -1.0, "rows": []}


def _load_finished_cache_for_ui():
    """Đọc nhanh cache tỷ số FT từ AiScore (có cache theo mtime) để đánh dấu trận WATCH_LIVE đã kết thúc."""
    ft_cache_path = os.path.join(BASE_DIR, "aiscore_finished_cache.json")
    if not os.path.exists(ft_cache_path):
        return []
    try:
        mt = os.path.getmtime(ft_cache_path)
        if mt == _FINISHED_CACHE_MEM["mtime"] and _FINISHED_CACHE_MEM["rows"]:
            return _FINISHED_CACHE_MEM["rows"]
        raw_rows = (json.load(open(ft_cache_path, "r", encoding="utf-8")) or {}).get("rows") or []
        norm_rows = []
        for fr in raw_rows:
            h_name = str(fr.get("home") or "").strip()
            a_name = str(fr.get("away") or "").strip()
            if not h_name or not a_name:
                continue
            try:
                hg, ag = int(fr.get("hg")), int(fr.get("ag"))
            except Exception:
                continue
            norm_rows.append({
                "date": str(fr.get("date") or "")[:8].replace("-", ""),
                "home": h_name,
                "away": a_name,
                "norm_home": normalize_team_name(h_name),
                "norm_away": normalize_team_name(a_name),
                "hg": hg,
                "ag": ag,
                "score_ft": f"{hg}-{ag}",
                "score_ht": str(fr.get("score_ht") or "").strip(),
                "corners_ft": str(fr.get("corners_ft") or "").strip(),
            })
        _FINISHED_CACHE_MEM["mtime"] = mt
        _FINISHED_CACHE_MEM["rows"] = norm_rows
        return norm_rows
    except Exception:
        return []


def mark_prediction_ended_waiting_grade(pred_id, reason="MATCH_ENDED"):
    """Đánh dấu source_verified='MATCH_ENDED' cho kèo WATCH_LIVE (GIỮ NGUYÊN status='WATCH_LIVE' để chấm điểm & ADN hoạt động bình thường)."""
    init_dna_db()
    try:
        pid = int(pred_id)
    except Exception:
        return False
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            cur = conn.execute(
                "UPDATE bot_predictions SET source_verified=? WHERE pred_id=? AND status='WATCH_LIVE'",
                (str(reason or "MATCH_ENDED")[:64], pid),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def _annotate_watch_live_end_state(pred, finished_rows=None, now_vn=None):
    """Bổ sung cờ is_ended / ended_reason / est_end_at / is_upcoming / upcoming_reason / est_start_at cho dòng WATCH_LIVE mà không sửa status trong DB."""
    p = dict(pred or {})
    st = str(p.get("status") or "").upper()
    p["is_ended"] = False
    p["ended_reason"] = ""
    p["est_end_at"] = ""
    p["is_upcoming"] = False
    p["upcoming_reason"] = ""
    p["est_start_at"] = ""
    if st != "WATCH_LIVE":
        return p

    if now_vn is None:
        now_vn = datetime.now(timezone(timedelta(hours=7))).replace(tzinfo=None)
    today_vn = now_vn.strftime("%Y-%m-%d")

    sv_raw = str(p.get("source_verified") or "").strip()
    sv_up = sv_raw.upper()

    # 1. Đã được xác nhận kết thúc qua lần bấm Quét lại
    if sv_up == "MATCH_ENDED":
        p["is_ended"] = True
        p["ended_reason"] = "AiScore báo trận đã kết thúc / không còn trong DS Live — chờ chấm điểm & đánh giá ADN"
        return p

    # 1b. Đã xác nhận chưa đá qua lần bấm Quét trước đó (tự mở khóa khi đến giờ)
    if sv_up.startswith("UPCOMING:"):
        ts_str = sv_raw.split(":", 1)[1].strip()[:16]
        try:
            until_dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M")
            if now_vn < until_dt:
                p["is_upcoming"] = True
                p["est_start_at"] = until_dt.strftime("%H:%M")
                p["upcoming_reason"] = f"Trận chưa diễn ra — dự kiến đá lúc {p['est_start_at']} (nút tự mở khi bóng lăn)"
                return p
        except Exception:
            pass

    # 2. Đã có tỷ số FT trong cache AiScore
    md = str(p.get("match_date") or "").strip()[:10]
    if finished_rows:
        try:
            hit = _match_finished_result(p.get("home_team") or "", p.get("away_team") or "", finished_rows, expected_date=md)
            if isinstance(hit, dict) and hit.get("score_ft"):
                p["is_ended"] = True
                p["ended_reason"] = f"Đã có KQ FT {hit['score_ft']} trên cache AiScore — chờ chấm điểm & đánh giá ADN"
                return p
        except Exception:
            pass

    # 3. Ước tính theo thời gian (giờ VN UTC+7)
    created_raw = str(p.get("created_at") or "").strip()[:19]
    created_dt = None
    if created_raw:
        try:
            created_dt = datetime.strptime(created_raw, "%Y-%m-%d %H:%M:%S")
        except Exception:
            created_dt = None

    # Không cho quét trận ngày mai / tương lai
    if md and md > today_vn:
        p["is_upcoming"] = True
        p["est_start_at"] = f"{md[8:10]}/{md[5:7]}" if len(md) == 10 else md
        p["upcoming_reason"] = f"Trận ngày {p['est_start_at']} chưa diễn ra — nút tự mở khi tới ngày thi đấu"
        return p

    if created_dt is None:
        return p

    age_min = (now_vn - created_dt).total_seconds() / 60.0

    # Trận đã qua ngày và đủ cũ (>3h)
    if md and md < today_vn and age_min >= 180:
        p["is_ended"] = True
        p["ended_reason"] = f"Trận ngày {md} đã qua giờ thi đấu (~{int(age_min)}p trước) — chờ chấm điểm & đánh giá ADN"
        return p

    src = str(p.get("source") or "").strip().lower()
    if src == "combined":
        # Nguồn tổng hợp từ Sheet không có giờ đá cụ thể -> không suy đoán theo created_at
        return p

    # Trận prematch vừa quét xong (< 20p) thường chưa bóng lăn
    if src == "prematch_45m_final" and age_min < 20:
        p["is_upcoming"] = True
        p["est_start_at"] = (created_dt + timedelta(minutes=20)).strftime("%H:%M")
        p["upcoming_reason"] = f"Vừa quét trước giờ đá — dự kiến tự mở quét Live lúc ~{p['est_start_at']}"
        return p

    dur_min = 120 if src in ("live_watch_rescan", "live_scan_locked") else 140
    est_dt = created_dt + timedelta(minutes=dur_min)
    p["est_end_at"] = est_dt.strftime("%H:%M")
    if age_min >= dur_min:
        p["is_ended"] = True
        p["ended_reason"] = f"Đã qua giờ kết thúc dự kiến (~{p['est_end_at']} · {int(age_min)}p từ lúc quét) — chờ chấm điểm & đánh giá ADN"
    return p


def get_bot_performance_summary(limit=100):
    """Tổng hợp hiệu suất dự đoán lũy kế của Bot & số lượng hồ sơ ADN đã lưu cục bộ.
    Luôn giữ lại TOÀN BỘ các trận đang mở (WATCH_LIVE / PENDING) cộng với `limit` kèo mới nhất để không bao giờ bị đẩy mất trận thu thập sớm."""
    init_dna_db()
    lim = max(25, min(200, int(limit or 100)))
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            preds = [
                dict(r) for r in conn.execute(
                    """
                    SELECT * FROM bot_predictions
                    WHERE status IN ('WATCH_LIVE', 'PENDING')
                       OR pred_id IN (SELECT pred_id FROM bot_predictions ORDER BY pred_id DESC LIMIT ?)
                    ORDER BY pred_id DESC
                    LIMIT 250
                    """,
                    (lim,),
                ).fetchall()
            ]
            all_p = conn.execute("SELECT status, pnl_units, diem_tin_cay, action, source FROM bot_predictions").fetchall()
            dna_counts = {
                r["source"]: r["cnt"]
                for r in conn.execute("SELECT source, COUNT(*) AS cnt FROM team_dna GROUP BY source").fetchall()
            }
            rules_cnt = conn.execute("SELECT COUNT(*) FROM golden_rules").fetchone()[0]
        finally:
            conn.close()

    if any(str(r.get("status") or "").upper() == "WATCH_LIVE" for r in preds):
        from datetime import timedelta as _td, timezone as _tz
        _fc_rows = _load_finished_cache_for_ui()
        _now_vn = datetime.now(_tz(_td(hours=7))).replace(tzinfo=None)
        preds = [_annotate_watch_live_end_state(r, finished_rows=_fc_rows, now_vn=_now_vn) for r in preds]

    total = len(all_p)
    pending = sum(1 for r in all_p if r["status"] == "PENDING")
    elig_p = [r for r in all_p if _is_bet_counted_for_bankroll(dict(r))]
    wins = sum(1 for r in elig_p if r["status"] in ("WIN", "HALF_WIN"))
    losses = sum(1 for r in elig_p if r["status"] in ("LOSS", "HALF_LOSS"))
    pushes = sum(1 for r in elig_p if r["status"] == "PUSH")
    # Ghi đè tổng PnL chỉ tính nhóm >= 8.0 BET
    all_p_for_pnl = elig_p
    graded = wins + losses + pushes
    win_rate = round((wins * 100.0 / (wins + losses)), 1) if (wins + losses) > 0 else 0.0
    total_pnl = round(sum(float(r["pnl_units"] or 0.0) for r in all_p_for_pnl if r["status"] in ("WIN", "HALF_WIN", "LOSS", "HALF_LOSS", "PUSH")), 2)

    return {
        "total_predictions": total,
        "pending": pending,
        "graded": graded,
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "win_rate_pct": win_rate,
        "total_pnl_units": total_pnl,
        "db_dna_curated": dna_counts.get("curated", 0),
        "db_dna_auto": dna_counts.get("auto", 0),
        "db_dna_bot_accumulated": dna_counts.get("bot_accumulated", 0),
        "db_golden_rules": rules_cnt,
        "recent_predictions": preds,
    }


def grade_finished_predictions_and_accumulate_dna(push_to_sheet=False, send_telegram=True):
    """Tự động đối soát kết quả thực tế các trận Bot đã dự đoán -> chấm WIN/LOSS/PnL -> tích lũy ADN -> cập nhật Google Sheet & Telegram."""
    init_dna_db()
    with _DB_LOCK:
        conn = _get_db_conn()
        try:
            pending_rows = [
                dict(r) for r in conn.execute("SELECT * FROM bot_predictions WHERE status IN ('PENDING', 'WATCH_LIVE') ORDER BY pred_id ASC").fetchall()
            ]
        finally:
            conn.close()

    if not pending_rows:
        return {"ok": True, "graded_count": 0, "message": "Không có kèo PENDING nào cần chấm điểm.", "performance": get_bot_performance_summary()}

    finished_list = fetch_espn_finished_results(days_back=7)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    newly_graded = []
    sheet_journal_rows = []

    for pred in pending_rows:
        res_obj = _match_finished_result(pred["home_team"], pred["away_team"], finished_list, expected_date=pred.get("match_date", ""))
        if not res_obj:
            continue
        outcome, pnl_u = grade_pick_outcome(
            pred["keo_chinh"],
            pred["home_team"],
            pred["away_team"],
            res_obj["hg"],
            res_obj["ag"],
            odds=pred.get("ty_le_odds") or 1.90,
            stake_units=pred.get("stake_units") or 1.0,
            score_ht=res_obj.get("score_ht", ""),
        )
        if outcome == "PENDING":
            continue
        is_tracked_only = not _is_bet_counted_for_bankroll(pred)
        if is_tracked_only:
            pnl_u = 0.0  # Không tính PnL cho trận < 8.0 / WATCH_LIVE (vẫn lưu kết quả & tích lũy DNA!)
        dna_summary = accumulate_team_dna_from_result(pred, res_obj, outcome)
        with _DB_LOCK:
            conn = _get_db_conn()
            try:
                conn.execute(
                    """UPDATE bot_predictions
                       SET status=?, score_ht=?, score_ft=?, corners_ft=?, pnl_units=?, dna_extracted=?, graded_at=?, source_verified=?
                       WHERE pred_id=?""",
                    (
                        outcome, res_obj.get("score_ht", ""), res_obj["score_ft"],
                        res_obj.get("corners_ft", ""), pnl_u, dna_summary, now_str, res_obj["source"], pred["pred_id"],
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        graded_item = dict(pred)
        graded_item.update({
            "status": outcome,
            "score_ht": res_obj.get("score_ht", ""),
            "score_ft": res_obj["score_ft"],
            "corners_ft": res_obj.get("corners_ft", ""),
            "pnl_units": pnl_u,
            "dna_extracted": dna_summary,
        })
        newly_graded.append(graded_item)
        if not is_tracked_only:
            sheet_journal_rows.append(build_journal_row(pred, res_obj, outcome, pnl_u, now_str))

    sheet_push_note = ""
    if newly_graded and push_to_sheet:
        url = ldp.resolve_webapp_url()
        if url:
            try:
                # 1. Chặn ghi trùng lặp (UPSERT idempotent theo Pred_ID / Match_Key) trước khi đẩy vào Nhat_Ky_Tu_Dong
                synced_keys = _load_synced_journal_keys()
                dedup_rows = []
                for jr in sheet_journal_rows:
                    jk = f"{jr.get('Pred_ID')}|{jr.get('Match_Key')}"
                    mk_only = str(jr.get("Match_Key") or "")
                    if jk in synced_keys or (mk_only and mk_only in synced_keys):
                        continue
                    dedup_rows.append(jr)
                    synced_keys.add(jk)
                    if mk_only:
                        synced_keys.add(mk_only)
                if dedup_rows:
                    requests.post(
                        url,
                        json={"sheet_name": "Nhat_Ky_Tu_Dong", "mode": "append", "upsert_key": "Pred_ID", "rows": dedup_rows},
                        timeout=45,
                    )
                    _save_synced_journal_keys(synced_keys)
                # 2. Đồng bộ lại toàn bộ Ho_So_ADN_Tu_Dong (gộp auto + bot_accumulated)
                all_db = load_db_team_dna()
                merged_auto = {}
                for r in all_db:
                    if r["source"] in ("auto", "bot_accumulated"):
                        cur = merged_auto.get(r["norm_name"])
                        if not cur or r["source"] == "bot_accumulated":
                            merged_auto[r["norm_name"]] = {
                                "team_name": r["team_name"],
                                "league": r["league"],
                                "matches_tracked": r["matches_tracked"],
                                "handicap_dna": r["handicap_dna"],
                                "goal_tempo_dna": r["goal_tempo_dna"],
                                "corner_dna": r["corner_dna"],
                                "next_match_rule": r["next_match_rule"],
                                "updated_at": r["updated_at"],
                            }
                if merged_auto:
                    requests.post(url, json={"sheet_name": "Ho_So_ADN_Tu_Dong", "mode": "replace", "rows": list(merged_auto.values())}, timeout=60)
                sheet_push_note = f"Đã đồng bộ {len(newly_graded)} kèo vào Nhat_Ky_Tu_Dong & cập nhật {len(merged_auto)} ADN vào Ho_So_ADN_Tu_Dong."
            except Exception as ex:
                sheet_push_note = f"Cảnh báo đẩy Google Sheet: {ex}"

    perf = get_bot_performance_summary()
    tg_note = ""
    if newly_graded and send_telegram:
        e = html_lib.escape
        lines = [
            "📊 <b>ĐỐI SOÁT KẾT QUẢ &amp; TÍCH LŨY ADN ĐỘI BÓNG</b>",
            f"🏆 Hiệu suất Bot: <b>{perf['wins']}W-{perf['losses']}L-{perf['pushes']}P ({perf['win_rate_pct']}%)</b> | PnL: <b>{perf['total_pnl_units']:+.2f}u</b>",
            f"🧬 Kho ADN cục bộ: <b>{perf['db_dna_curated']} tuyển chọn + {perf['db_dna_auto']} tự động + {perf['db_dna_bot_accumulated']} Bot tích lũy</b>",
        ]
        for g in newly_graded:
            ic = "✅" if g["status"] in ("WIN", "HALF_WIN") else ("➖" if g["status"] == "PUSH" else "❌")
            lines.append(
                f"\n{ic} <b>{e(g['tran_dau'])}</b> — FT <b>{e(g['score_ft'])}</b>"
                + (f" (HT {e(g['score_ht'])})" if g.get("score_ht") else "")
                + f"\n🎯 {e(g['keo_chinh'])} → <b>{e(g['status'])} ({g['pnl_units']:+.2f}u)</b>"
                + f"\n🧬 <i>ADN tích lũy:</i> {e(g['dna_extracted'])}"
            )
        if sheet_push_note:
            lines.append(f"\n📑 <i>{e(sheet_push_note)}</i>")
        try:
            tg_res = send_telegram_html("\n".join(lines))
            tg_note = f"Đã gửi báo cáo chấm điểm lên {tg_res['targets']} chat Telegram."
        except Exception as ex:
            tg_note = f"Lỗi gửi Telegram: {ex}"

    return {
        "ok": True,
        "graded_count": len(newly_graded),
        "checked_pending": len(pending_rows),
        "espn_finished_scanned": len(finished_list),
        "sheet_note": sheet_push_note,
        "telegram_note": tg_note,
        "newly_graded": newly_graded,
        "performance": perf,
    }
