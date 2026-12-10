"""Thu thập toàn diện các trận Yêu thích (Favorites) trên app AiScore trong LDPlayer9.

Tự động đi qua đủ 7 chặng như video mẫu:
  1) Tỷ lệ cá cược (1X2 / Kèo châu Á / Tổng bàn thắng)
  2) Tổng quan (Thành tích 5T, BXH mini, Chấn thương & treo giò, Sân/Thời tiết)
  3) Đội hình (Chấn thương / Ra sân)
  4) H2H -> H2H (Giai đoạn ghi điểm, Xu hướng 10 trận, Lịch sử đối kháng 1x2 & %)
  5) H2H -> Đội nhà (Lịch Trận trước/kế tiếp, tick Sân nhà + Giải đấu này + %)
  6) H2H -> Đội khách (Lịch Trận trước/kế tiếp, tick Sân khách + Giải đấu này + %)
  7) Bảng xếp hạng (Tất cả)

Kết hợp đọc cây XML Android (uiautomator2) + chụp ảnh màn hình + tùy chọn Gemini Vision
(google.genai), rồi đồng bộ vào khối [SECTION:AISCORE_LDPLAYER] trong sheet Fair_Odds_Python.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CAPTURES_DIR = os.path.join(BASE_DIR, "ldplayer_captures")
GEMINI_KEY_FILE = os.path.join(BASE_DIR, "gemini_api_key.txt")
LDPLAYER_CACHE_FILE = os.path.join(BASE_DIR, "ldplayer_cache.json")
WEBAPP_FILE = os.path.join(BASE_DIR, "webapp_url.txt")

DEFAULT_SHEET_NAME = "Fair_Odds_Python"
LDPLAYER_SECTION_ID = "AISCORE_LDPLAYER"
LDPLAYER_SECTION_TITLE = "TRẬN YÊU THÍCH CHUYÊN SÂU (AISCORE LDPLAYER)"
DEFAULT_SHARED_PICTURES = r"C:\Users\Asus\Documents\XuanZhi9\Pictures"

LDPLAYER_CANDIDATE_DIRS = [
    r"E:\LDPlayer\LDPlayer9",
    r"C:\LDPlayer\LDPlayer9",
    r"D:\LDPlayer\LDPlayer9",
]

LDPLAYER_COLUMNS = [
    "Thoi_Gian_Quet_VN",
    "Giai_Dau",
    "Tran_Dau",
    "Gio_Da",
    "Ty_Le_1X2",
    "Keo_Chau_A",
    "Keo_Tai_Xiu",
    "Thanh_Tich_5T",
    "BXH_Mini",
    "Chan_Thuong_Treo_Gio",
    "San_Thoi_Tiet",
    "Giai_Doan_Ghi_Ban",
    "Xu_Huong_10T_Tong_Hop",
    "Xu_Huong_Goc_10T",
    "Xu_Huong_The_10T",
    "H2H_Doi_Khang",
    "Thang_Thua_Keo_H2H",
    "Thang_Thua_Tai_Xiu_H2H",
    "Mat_Do_Nghi_Nha_Khach",
    "Phong_Do_San_Nha_Giai",
    "Thang_Thua_Keo_Nha",
    "Thang_Thua_Tai_Xiu_Nha",
    "Phong_Do_San_Khach_Giai",
    "Thang_Thua_Keo_Khach",
    "Thang_Thua_Tai_Xiu_Khach",
    "Du_Lieu_BXH",
    "Tom_Tat_Nhan_Dinh_AI",
    "Nguon_Trich_Xuat",
    "So_Anh_Da_Chup",
    "Thu_Muc_Anh",
]


def resolve_gemini_api_key(explicit_key=""):
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key
    if os.path.exists(GEMINI_KEY_FILE):
        try:
            with open(GEMINI_KEY_FILE, "r", encoding="utf-8") as f:
                val = f.read().strip()
                if val:
                    return val
        except OSError:
            pass
    return ""


def resolve_webapp_url(cli_url=""):
    if cli_url and cli_url.strip():
        return cli_url.strip()
    env_url = os.environ.get("WEBAPP_URL", "").strip()
    if env_url:
        return env_url
    if os.path.exists(WEBAPP_FILE):
        try:
            with open(WEBAPP_FILE, "r", encoding="utf-8") as f:
                val = f.read().strip()
                if val:
                    return val
        except OSError:
            pass
    return ""


def save_gemini_api_key(key):
    with open(GEMINI_KEY_FILE, "w", encoding="utf-8") as f:
        f.write(str(key or "").strip() + "\n")


def mask_secret(val):
    s = str(val or "").strip()
    if not s:
        return ""
    return s if len(s) <= 12 else (s[:6] + "..." + s[-4:])


def load_ldplayer_cache():
    if os.path.exists(LDPLAYER_CACHE_FILE):
        try:
            with open(LDPLAYER_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("rows"), list):
                    return data
        except Exception:
            pass
    return {"rows": [], "updated_at": "", "last_push": "", "sheet_name": DEFAULT_SHEET_NAME}


def save_ldplayer_cache(state):
    with open(LDPLAYER_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def find_ldplayer_tools():
    adb_path = shutil.which("adb") or ""
    ldconsole_path = shutil.which("ldconsole") or ""
    for d in LDPLAYER_CANDIDATE_DIRS:
        if not adb_path and os.path.exists(os.path.join(d, "adb.exe")):
            adb_path = os.path.join(d, "adb.exe")
        if not ldconsole_path and os.path.exists(os.path.join(d, "ldconsole.exe")):
            ldconsole_path = os.path.join(d, "ldconsole.exe")
    return adb_path, ldconsole_path


def _run_quiet(cmd, timeout=12):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")


def check_ldplayer_status():
    """Kiểm tra trạng thái LDPlayer9 và kết nối ADB."""
    adb_path, ldconsole_path = find_ldplayer_tools()
    instances = []
    if ldconsole_path:
        try:
            res = _run_quiet([ldconsole_path, "list2"])
            for line in res.stdout.splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 5 and parts[0].isdigit():
                    instances.append({
                        "index": int(parts[0]),
                        "name": parts[1],
                        "running": parts[4] == "1",
                    })
        except Exception:
            pass

    devices = []
    adb_error = ""
    if adb_path:
        try:
            for endpoint in ("127.0.0.1:5555", "127.0.0.1:5557"):
                _run_quiet([adb_path, "connect", endpoint], timeout=4)
            res = _run_quiet([adb_path, "devices"], timeout=6)
            for line in res.stdout.splitlines()[1:]:
                cols = line.strip().split()
                if len(cols) >= 2 and cols[1] == "device":
                    devices.append(cols[0])
        except Exception as ex:
            adb_error = str(ex)
    else:
        adb_error = "Không tìm thấy adb.exe."

    u2_installed = False
    try:
        import uiautomator2  # noqa: F401
        u2_installed = True
    except ImportError:
        pass

    hint = ""
    if not devices:
        hint = (
            "Chưa thấy thiết bị ADB. Nếu LDPlayer9 đang mở, hãy bật 1 lần duy nhất: "
            "Cài đặt (⚙) → Khác → Gỡ lỗi ADB → Mở kết nối cục bộ → Khởi động lại LDPlayer."
        )

    return {
        "adb_path": adb_path,
        "ldconsole_path": ldconsole_path,
        "instances": instances,
        "devices": devices,
        "connected": len(devices) > 0,
        "uiautomator2_ready": u2_installed,
        "has_gemini_key": bool(resolve_gemini_api_key()),
        "masked_gemini_key": mask_secret(resolve_gemini_api_key()),
        "error": adb_error,
        "hint": hint,
    }


def parse_xml_texts(xml_str):
    """Bóc tách danh sách text/content-desc có thứ tự từ trên xuống dưới từ XML Android."""
    if not xml_str:
        return []
    try:
        root = ET.fromstring(xml_str)
    except ET.ParseError:
        return []

    seen = []
    for node in root.iter():
        txt = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        val = txt or desc
        if val:
            cleaned = re.sub(r"\s+", " ", val).strip()
            if cleaned:
                seen.append(cleaned)
    # Khử trùng lặp liền kề nhưng giữ thứ tự đọc tự nhiên
    out = []
    for item in seen:
        if not out or out[-1] != item:
            out.append(item)
    return out


def parse_favorites_from_xml(xml_str):
    """Tìm các cặp trận đấu đang hiển thị trong danh sách Yêu thích từ XML."""
    if not xml_str:
        return []
    try:
        root = ET.fromstring(xml_str)
    except ET.ParseError:
        return []

    nodes = []
    for node in root.iter():
        txt = re.sub(r"\s+", " ", (node.attrib.get("text") or node.attrib.get("content-desc") or "")).strip()
        b_str = node.attrib.get("bounds") or ""
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b_str)
        if not txt or not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        nodes.append({"text": txt, "x1": x1, "y1": y1, "x2": x2, "y2": y2, "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2})

    # Lọc vùng nội dung chính (tránh thanh status bar trên cùng & navigation bar dưới cùng)
    if not nodes:
        return []
    max_y = max(max(n["y2"] for n in nodes), 1280)
    body_nodes = [n for n in nodes if int(max_y * 0.10) <= n["cy"] <= int(max_y * 0.90)]

    ignore_words = {
        "Yêu thích", "Favorites", "Theo dõi", "Trực tiếp", "Tất cả", "Live", "Tỷ lệ",
        "Kết thúc", "Hủy", "Hoãn", "Hiệp 1", "Hiệp 2", "HT", "FT", "VS", "vs",
    }
    time_re = re.compile(r"^(?:\d{1,2}:\d{2}|\d{1,3}\s*['+]?|HT|FT|Chưa đá)$", re.I)

    # Gom các dòng theo hàng dọc gần nhau (mỗi trận thường có giờ/trạng thái ở cột trái & 2 tên đội ở giữa)
    matches = []
    used_idx = set()
    for i, n in enumerate(body_nodes):
        if i in used_idx:
            continue
        if not time_re.match(n["text"]):
            continue
        # Tìm các text thuộc cùng thẻ trận đấu (cách nhau <= 150px theo chiều dọc, nằm bên phải hoặc ngay dưới)
        group = [
            (j, m)
            for j, m in enumerate(body_nodes)
            if j != i
            and j not in used_idx
            and -40 <= (m["cy"] - n["cy"]) <= 135
            and m["text"] not in ignore_words
            and not time_re.match(m["text"])
            and not re.match(r"^\d{1,2}$", m["text"])
            and len(m["text"]) >= 2
        ]
        # Loại trùng text trong nhóm theo tọa độ Y tăng dần
        group.sort(key=lambda pair: (pair[1]["y1"], pair[1]["x1"]))
        teams = []
        for j, m in group:
            if not re.search(r"[A-Za-zÀ-ỹ]", m["text"]):
                continue
            if any(k in m["text"] for k in ("Trận đấu", "Giải đấu", "Tất cả")):
                continue
            teams.append((j, m))

        if len(teams) >= 2:
            # Ưu tiên lấy 2 chuỗi tên đội nằm gần cùng X hoặc cạnh nhau
            home_j, home_n = teams[0]
            away_j, away_n = teams[1]
            used_idx.update([i, home_j, away_j])
            matches.append({
                "time_status": n["text"],
                "home": home_n["text"],
                "away": away_n["text"],
                "tran_dau": f"{home_n['text']} vs {away_n['text']}",
                "tap_x": (home_n["cx"] + away_n["cx"]) // 2,
                "tap_y": (home_n["cy"] + away_n["cy"]) // 2,
            })
    return matches


def _join_unique(chunks, limit=500):
    seen = set()
    out = []
    for c in chunks:
        s = re.sub(r"\s+", " ", str(c or "")).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    joined = " | ".join(out)
    return joined[:limit]


def parse_split_line(token):
    """Chuyển chuỗi kèo ('+0/0.5', '-0.5/1', '2.5/3', '3') thành danh sách 1 hoặc 2 mốc số."""
    s = str(token or "").strip()
    m = re.match(r"^([+-]?\d+(?:\.\d+)?)(?:/(\d+(?:\.\d+)?))?$", s)
    if not m:
        return []
    v1 = float(m.group(1))
    if not m.group(2):
        return [v1]
    v2 = float(m.group(2))
    if v1 < 0:
        v2 = -abs(v2)
    elif v1 == 0 and s.startswith("-"):
        v1 = 0.0
        v2 = -abs(v2)
    return [v1, v2]


def _grade_single_diff(diff):
    if abs(diff) < 1e-9:
        return 0
    return 1 if diff > 0 else -1


def grade_asian_handicap(team_goals, opp_goals, line_token):
    """Chấm thắng/thua Kèo Châu Á cho đội được xét: W, W1/2, P, L1/2, L."""
    lines = parse_split_line(line_token)
    if not lines:
        return ""
    scores = [_grade_single_diff((team_goals - opp_goals) + l) for l in lines]
    total = sum(scores)
    if len(scores) == 1:
        return "W" if total > 0 else ("P" if total == 0 else "L")
    if total == 2:
        return "W"
    if total == 1:
        return "W1/2"
    if total == 0:
        return "P"
    if total == -1:
        return "L1/2"
    return "L"


def grade_over_under(tot_goals, ou_token):
    """Chấm Tài/Xỉu bàn thắng: O, O1/2, P, U1/2, U."""
    s = re.sub(r"^[OUou]\s*", "", str(ou_token or "").strip())
    lines = parse_split_line(s)
    if not lines:
        return ""
    scores = [_grade_single_diff(tot_goals - l) for l in lines]
    total = sum(scores)
    if len(scores) == 1:
        return "O" if total > 0 else ("P" if total == 0 else "U")
    if total == 2:
        return "O"
    if total == 1:
        return "O1/2"
    if total == 0:
        return "P"
    if total == -1:
        return "U1/2"
    return "U"


def _is_odds_view_active(xml_str):
    texts = parse_xml_texts(xml_str)
    joined = " | ".join(texts)
    has_ou = bool(re.search(r"\b[OU]\s+\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?\b", joined))
    has_hdp = bool(re.search(r"(?:^|\|\s*)[+-]\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?(?:\s*\||$)", joined))
    return has_ou or has_hdp


def summarize_odds_outcomes_from_xml(xml_str, target_team=""):
    """Bóc tách kèo Châu Á & Tài Xỉu từ màn hình 1x2|% và chấm Thắng/Thua kèo từng trận."""
    if not xml_str:
        return "", ""
    try:
        root = ET.fromstring(xml_str)
    except ET.ParseError:
        return "", ""

    nodes = []
    for node in root.iter():
        txt = re.sub(r"\s+", " ", (node.attrib.get("text") or node.attrib.get("content-desc") or "")).strip()
        b_str = node.attrib.get("bounds") or ""
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b_str)
        if not txt or not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        nodes.append({"text": txt, "x1": x1, "y1": y1, "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2})

    if not nodes:
        return "", ""

    # Tìm các cặp (O <line>, U <line>) làm mốc neo cho từng dòng trận đấu đã có kết quả
    ou_re = re.compile(r"^([OU])\s+(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)$")
    hdp_re = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?$")
    score_re = re.compile(r"^\d{1,2}$")
    tgt_low = (target_team or "").strip().lower()

    ah_details = []
    ou_details = []
    ah_points = 0.0
    ah_total = 0
    ou_over_points = 0.0
    ou_total = 0
    seen_y = []

    for n in nodes:
        m_ou = ou_re.match(n["text"])
        if not m_ou or m_ou.group(1) != "O":
            continue
        cy = n["cy"]
        if any(abs(cy - py) < 55 for py in seen_y):
            continue
        seen_y.append(cy)

        row_nodes = [x for x in nodes if -25 <= (x["cy"] - cy) <= 95]
        # Chia 2 hàng con: hàng trên (gần cy) và hàng dưới (gần cy+45)
        mid_y = cy + 28
        top_nodes = sorted([x for x in row_nodes if x["cy"] <= mid_y], key=lambda x: x["x1"])
        bot_nodes = sorted([x for x in row_nodes if x["cy"] > mid_y], key=lambda x: x["x1"])

        top_teams = [x["text"] for x in top_nodes if re.search(r"[A-Za-zÀ-ỹ]", x["text"]) and not ou_re.match(x["text"])]
        bot_teams = [x["text"] for x in bot_nodes if re.search(r"[A-Za-zÀ-ỹ]", x["text"]) and not ou_re.match(x["text"])]
        top_score_nodes = [x for x in top_nodes if score_re.match(x["text"]) and x["cx"] < n["cx"] * 0.65]
        bot_score_nodes = [x for x in bot_nodes if score_re.match(x["text"]) and x["cx"] < n["cx"] * 0.65]

        if not top_score_nodes or not bot_score_nodes:
            continue
        hs, as_ = int(top_score_nodes[-1]["text"]), int(bot_score_nodes[-1]["text"])
        score_max_cx = max(top_score_nodes[-1]["cx"], bot_score_nodes[-1]["cx"])
        h_name = top_teams[0] if top_teams else "Home"
        a_name = bot_teams[0] if bot_teams else "Away"

        # Kèo Châu Á nằm giữa cột tỷ số và cột O/U (strictly right of score column)
        hdp_cands_top = [
            x["text"] for x in top_nodes
            if ("+" in x["text"] or "-" in x["text"] or x["text"] == "0")
            and hdp_re.match(x["text"])
            and score_max_cx + 25 < x["cx"] < n["x1"]
        ]
        hdp_cands_bot = [
            x["text"] for x in bot_nodes
            if ("+" in x["text"] or "-" in x["text"] or x["text"] == "0")
            and hdp_re.match(x["text"])
            and score_max_cx + 25 < x["cx"] < n["x1"]
        ]

        ou_line = m_ou.group(2)
        ou_res = grade_over_under(hs + as_, ou_line)
        if ou_res:
            ou_total += 1
            if ou_res == "O":
                ou_over_points += 1.0
            elif ou_res == "O1/2":
                ou_over_points += 0.5
            elif ou_res == "P":
                ou_over_points += 0.5
            ou_details.append(f"{ou_res} {ou_line} ({hs}-{as_})")

        if hdp_cands_top or hdp_cands_bot:
            line_h = hdp_cands_top[0] if hdp_cands_top else ""
            line_a = hdp_cands_bot[0] if hdp_cands_bot else ""
            is_target_away = bool(tgt_low and (tgt_low in a_name.lower() or a_name.lower() in tgt_low) and tgt_low not in h_name.lower())
            if is_target_away and line_a:
                res_ah = grade_asian_handicap(as_, hs, line_a)
                disp_line = line_a
            elif line_h:
                res_ah = grade_asian_handicap(hs, as_, line_h)
                disp_line = line_h
            else:
                res_ah = ""
                disp_line = ""
            if res_ah:
                ah_total += 1
                if res_ah == "W":
                    ah_points += 1.0
                elif res_ah == "W1/2":
                    ah_points += 0.5
                elif res_ah == "P":
                    ah_points += 0.5
                ah_details.append(f"{res_ah} {disp_line} ({hs}-{as_})")

    ah_summary = ""
    if ah_total:
        ah_pct = round(ah_points * 100.0 / ah_total)
        ah_summary = f"Thắng kèo {ah_points:g}/{ah_total} ({ah_pct}%) | {', '.join(ah_details[:6])}"
    ou_summary = ""
    if ou_total:
        ou_pct = round(ou_over_points * 100.0 / ou_total)
        ou_summary = f"Tài {ou_over_points:g}/{ou_total} ({ou_pct}%) | {', '.join(ou_details[:6])}"
    return ah_summary, ou_summary


def extract_from_xml_dumps(match_meta, xml_by_stage, screenshot_paths):
    """Trích xuất dự phòng hoàn toàn miễn phí từ XML hierarchy (không cần Gemini API key)."""
    now_vn = datetime.now().strftime("%Y-%m-%d %H:%M")

    def stage_txt(prefix, limit=450):
        texts = []
        for k, xml_s in xml_by_stage.items():
            if k.startswith(prefix):
                texts.extend(parse_xml_texts(xml_s))
        return _join_unique(texts, limit=limit)

    all_top = parse_xml_texts(xml_by_stage.get("01_ty_le_1x2", "") or xml_by_stage.get("04_tong_quan_top", ""))
    league = ""
    for t in all_top[:6]:
        if len(t) > 6 and not re.match(r"^\d{2}:\d{2}", t) and t not in (match_meta.get("home"), match_meta.get("away")):
            league = t
            break

    injuries_raw = stage_txt("05_tong_quan_chan_thuong", 500) or stage_txt("06_doi_hinh", 500)
    xu_huong_full = stage_txt("07_h2h_xu_huong", 650)
    goc_match = re.findall(r"(?:Dưới|Trên)\s*[\d.]+\s*phạt góc[^|]*", xu_huong_full, re.I)
    the_match = re.findall(r"(?:Dưới|Trên)\s*[\d.]+\s*thẻ[^|]*", xu_huong_full, re.I)

    h2h_xml = xml_by_stage.get("09_h2h_lich_su_keo", "") or xml_by_stage.get("08_h2h_lich_su_1x2", "")
    home_keo_xml = xml_by_stage.get("11_doi_nha_gan_day_keo", "") or xml_by_stage.get("12_doi_nha_san_nha_giai_keo", "")
    away_keo_xml = xml_by_stage.get("14_doi_khach_gan_day_keo", "") or xml_by_stage.get("15_doi_khach_san_khach_giai_keo", "")
    h2h_ah, h2h_ou = summarize_odds_outcomes_from_xml(h2h_xml, match_meta.get("home", ""))
    home_ah, home_ou = summarize_odds_outcomes_from_xml(home_keo_xml, match_meta.get("home", ""))
    away_ah, away_ou = summarize_odds_outcomes_from_xml(away_keo_xml, match_meta.get("away", ""))

    row = {k: "" for k in LDPLAYER_COLUMNS}
    row.update({
        "Thoi_Gian_Quet_VN": now_vn,
        "Giai_Dau": league,
        "Tran_Dau": match_meta.get("tran_dau", ""),
        "Gio_Da": match_meta.get("time_status", ""),
        "Ty_Le_1X2": stage_txt("01_ty_le_1x2", 380),
        "Keo_Chau_A": stage_txt("02_keo_chau_a", 380),
        "Keo_Tai_Xiu": stage_txt("03_tong_ban_thang", 380),
        "Thanh_Tich_5T": stage_txt("04_tong_quan_top", 380),
        "BXH_Mini": stage_txt("04_tong_quan_top", 250),
        "Chan_Thuong_Treo_Gio": injuries_raw,
        "San_Thoi_Tiet": stage_txt("05_tong_quan_chan_thuong", 220),
        "Giai_Doan_Ghi_Ban": stage_txt("07_h2h_xu_huong", 300),
        "Xu_Huong_10T_Tong_Hop": xu_huong_full,
        "Xu_Huong_Goc_10T": " | ".join(goc_match) if goc_match else "",
        "Xu_Huong_The_10T": " | ".join(the_match) if the_match else "",
        "H2H_Doi_Khang": stage_txt("09_h2h_lich_su_keo", 450) or stage_txt("08_h2h_lich_su_1x2", 450),
        "Thang_Thua_Keo_H2H": h2h_ah,
        "Thang_Thua_Tai_Xiu_H2H": h2h_ou,
        "Mat_Do_Nghi_Nha_Khach": _join_unique(
            parse_xml_texts(xml_by_stage.get("10_doi_nha_lich_ngay", ""))[:18]
            + parse_xml_texts(xml_by_stage.get("13_doi_khach_lich_ngay", ""))[:18],
            380,
        ),
        "Phong_Do_San_Nha_Giai": stage_txt("12_doi_nha_san_nha_giai_keo", 450) or stage_txt("11_doi_nha_gan_day_keo", 450),
        "Thang_Thua_Keo_Nha": home_ah,
        "Thang_Thua_Tai_Xiu_Nha": home_ou,
        "Phong_Do_San_Khach_Giai": stage_txt("15_doi_khach_san_khach_giai_keo", 450) or stage_txt("14_doi_khach_gan_day_keo", 450),
        "Thang_Thua_Keo_Khach": away_ah,
        "Thang_Thua_Tai_Xiu_Khach": away_ou,
        "Du_Lieu_BXH": stage_txt("16_bang_xep_hang", 480) or stage_txt("14_bang_xep_hang", 480),
        "Tom_Tat_Nhan_Dinh_AI": "Chưa bật GEMINI_API_KEY — đã lưu đầy đủ XML + bộ ảnh để AI phân tích.",
        "Nguon_Trich_Xuat": "Android XML (uiautomator2)",
        "So_Anh_Da_Chup": len(screenshot_paths),
        "Thu_Muc_Anh": os.path.dirname(screenshot_paths[0]) if screenshot_paths else "",
    })
    return row


def extract_with_gemini_vision(screenshot_paths, match_meta=None, api_key=""):
    """Dùng Gemini Vision (google.genai) đọc toàn bộ bộ ảnh AiScore thành JSON chuẩn."""
    key = resolve_gemini_api_key(api_key)
    if not key:
        raise RuntimeError("Chưa cấu hình GEMINI_API_KEY.")
    if not screenshot_paths:
        raise RuntimeError("Không có ảnh chụp nào để phân tích.")

    from google import genai
    from google.genai import types
    from PIL import Image

    client = genai.Client(api_key=key)
    prompt = (
        "Bạn là chuyên gia phân tích dữ liệu bóng đá từ ảnh chụp app AiScore (tiếng Việt). "
        "Hãy đọc TẤT CẢ các ảnh của trận đấu này và trả về DUY NHẤT 1 JSON object có đúng các key sau "
        "(nếu ảnh không có thông tin nào thì để chuỗi rỗng \"\", viết súc tích, giữ nguyên số liệu chính xác):\n"
        "- Giai_Dau: tên giải đấu\n"
        "- Tran_Dau: Tên Đội Nhà vs Tên Đội Khách\n"
        "- Gio_Da: ngày/giờ đá hoặc phút Live hiện tại\n"
        "- Ty_Le_1X2: tóm tắt tỷ lệ 1X2 mở và live từ các nhà cái\n"
        "- Keo_Chau_A: kèo châu Á (HDP) mở và live kèm odds\n"
        "- Keo_Tai_Xiu: kèo Tài Xỉu bàn thắng kèm odds\n"
        "- Thanh_Tich_5T: phong độ W/D/L và tổng BT-SBT 5 trận của 2 đội\n"
        "- BXH_Mini: thứ hạng & điểm của 2 đội\n"
        "- Chan_Thuong_Treo_Gio: danh sách cầu thủ chấn thương/treo giò & lý do\n"
        "- San_Thoi_Tiet: tên sân, thành phố, nhiệt độ/thời tiết\n"
        "- Giai_Doan_Ghi_Ban: giai đoạn ghi bàn & thủng lưới (0-15..75-90) đáng chú ý\n"
        "- Xu_Huong_10T_Tong_Hop: T-H-B, BT, SBT, Kiểm soát bóng %, Sút/trận, Chuỗi, Tài 2.5, BTTS\n"
        "- Xu_Huong_Goc_10T: thống kê phạt góc 10 trận (ví dụ Dưới 10.5 phạt góc 10/10 vs 9/10)\n"
        "- Xu_Huong_The_10T: thống kê thẻ phạt 10 trận (ví dụ Dưới 4.5 thẻ)\n"
        "- H2H_Doi_Khang: tỷ số & kèo các lần đối đầu gần nhất\n"
        "- Thang_Thua_Keo_H2H: thống kê thắng/thua kèo Châu Á trong H2H (đọc ô tô màu vàng khi bật 1x2|% và tính tỷ lệ Thắng/Hòa/Thua từng trận)\n"
        "- Thang_Thua_Tai_Xiu_H2H: thống kê Tài/Xỉu trong H2H (đọc ô O/U tô màu vàng từng trận)\n"
        "- Mat_Do_Nghi_Nha_Khach: số ngày nghỉ từ trận trước & tới trận kế tiếp của Đội nhà vs Đội khách\n"
        "- Phong_Do_San_Nha_Giai: các trận gần đây của Đội nhà (toàn bộ & khi tick Sân nhà + Giải đấu này, kèm kèo 1x2|%)\n"
        "- Thang_Thua_Keo_Nha: tỷ lệ thắng/thua kèo Châu Á các trận gần đây của Đội nhà (W/W1/2/P/L1/2/L theo ô tô vàng & tỷ số vs kèo)\n"
        "- Thang_Thua_Tai_Xiu_Nha: tỷ lệ nổ Tài/Xỉu các trận gần đây của Đội nhà (O/O1/2/P/U1/2/U theo ô tô vàng O/U)\n"
        "- Phong_Do_San_Khach_Giai: các trận gần đây của Đội khách (toàn bộ & khi tick Sân khách + Giải đấu này, kèm kèo 1x2|%)\n"
        "- Thang_Thua_Keo_Khach: tỷ lệ thắng/thua kèo Châu Á các trận gần đây của Đội khách (W/W1/2/P/L1/2/L)\n"
        "- Thang_Thua_Tai_Xiu_Khach: tỷ lệ nổ Tài/Xỉu các trận gần đây của Đội khách (O/O1/2/P/U1/2/U)\n"
        "- Du_Lieu_BXH: vị trí các đội liên quan trên BXH\n"
        "- Tom_Tat_Nhan_Dinh_AI: nhận định nhanh 2-3 câu về ưu thế kèo, Tài/Xỉu, tỷ lệ thắng kèo gần đây, Góc & rủi ro chấn thương/xoay tua."
    )
    if match_meta and match_meta.get("tran_dau"):
        prompt += f"\nGợi ý tên trận từ danh sách Yêu thích: {match_meta['tran_dau']}."

    contents = [prompt]
    for p in screenshot_paths[:20]:
        if os.path.exists(p):
            img = Image.open(p)
            img.thumbnail((1280, 1280))
            contents.append(img)

    resp = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=contents,
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    raw = (resp.text or "").strip()
    parsed = json.loads(raw)
    if isinstance(parsed, list) and parsed:
        parsed = parsed[0]
    if not isinstance(parsed, dict):
        raise ValueError("Gemini không trả về JSON object hợp lệ.")

    row = {k: "" for k in LDPLAYER_COLUMNS}
    row["Thoi_Gian_Quet_VN"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    for k in LDPLAYER_COLUMNS:
        if k in parsed and parsed[k] is not None:
            row[k] = str(parsed[k]).strip()
    if not row["Tran_Dau"] and match_meta:
        row["Tran_Dau"] = match_meta.get("tran_dau", "")
    row["Nguon_Trich_Xuat"] = "Gemini Vision (2.5 Flash) + LDPlayer"
    row["So_Anh_Da_Chup"] = len(screenshot_paths)
    row["Thu_Muc_Anh"] = os.path.dirname(screenshot_paths[0]) if screenshot_paths else ""
    return row


class LDPlayerAiScoreCollector:
    """Điều khiển tự động LDPlayer9 + AiScore đi qua mục Yêu thích & 7 chặng dữ liệu."""

    def __init__(self, device_serial="", log_cb=None, stop_check=None):
        self.device_serial = device_serial
        self.log_cb = log_cb or (lambda msg: None)
        self.stop_check = stop_check or (lambda: False)
        self.d = None

    def connect(self):
        import uiautomator2 as u2

        st = check_ldplayer_status()
        if not st["connected"]:
            raise RuntimeError(st["hint"] or st["error"] or "Không kết nối được LDPlayer ADB.")
        serial = self.device_serial or st["devices"][0]
        self.d = u2.connect(serial)
        info = self.d.info
        self.width = int(info.get("displayWidth") or 720)
        self.height = int(info.get("displayHeight") or 1280)
        return serial

    def _tap_text(self, labels, timeout=1.0, wait_after=0.35):
        if isinstance(labels, str):
            labels = [labels]
        for lbl in labels:
            for selector in (
                {"text": lbl},
                {"textContains": lbl},
                {"descriptionContains": lbl},
            ):
                el = self.d(**selector)
                if el.exists(timeout=timeout):
                    el.click()
                    time.sleep(wait_after)
                    return True
        return False

    def _check_checkbox_if_needed(self, label):
        el = self.d(textContains=label)
        if not el.exists(timeout=0.7):
            return False
        info = el.info
        if not info.get("checked", False):
            el.click()
            time.sleep(0.45)
        return True

    def _ensure_odds_toggle(self, want_on=True, cached_xml=None):
        """Đảm bảo nút '1x2 | %' đang ở đúng trạng thái BẬT (hiện kèo Châu Á + Tài Xỉu) hoặc TẮT."""
        cur_xml = cached_xml if cached_xml is not None else self.d.dump_hierarchy(compressed=True)
        if _is_odds_view_active(cur_xml) == want_on:
            return True
        if self._tap_text(["1x2 | %", "1x2", "%"], timeout=0.7, wait_after=0.35):
            after_xml = self.d.dump_hierarchy(compressed=True)
            if _is_odds_view_active(after_xml) == want_on:
                return True
        if self._tap_text(["%"], timeout=0.6, wait_after=0.35):
            return _is_odds_view_active(self.d.dump_hierarchy(compressed=True)) == want_on
        return False

    def _capture(self, out_dir, stage_name, xml_map, img_paths):
        xml_str = self.d.dump_hierarchy(compressed=True)
        xml_map[stage_name] = xml_str
        img_path = os.path.join(out_dir, f"{stage_name}.png")
        self.d.screenshot(img_path)
        img_paths.append(img_path)
        time.sleep(0.10)
        return xml_str

    def _swipe_down(self, ratio=0.52):
        cx = int(self.width * 0.5)
        y1 = int(self.height * 0.78)
        y2 = int(self.height * (0.78 - ratio))
        self.d.swipe(cx, y1, cx, max(120, y2), duration=0.22)
        time.sleep(0.35)

    def _swipe_tabs_left(self):
        y = int(self.height * 0.255)
        self.d.swipe(int(self.width * 0.85), y, int(self.width * 0.20), y, duration=0.22)
        time.sleep(0.35)

    def _ensure_aiscore_favorites(self):
        cur = self.d.app_current() or {}
        pkg = cur.get("package", "")
        if "score" not in pkg.lower():
            adb_path, _ = find_ldplayer_tools()
            if adb_path:
                res = _run_quiet([adb_path, "shell", "pm", "list", "packages"])
                for line in res.stdout.splitlines():
                    if "aiscore" in line.lower():
                        pkg_name = line.split(":", 1)[-1].strip()
                        self.d.app_start(pkg_name)
                        time.sleep(2.5)
                        break

        self._tap_text(["Theo dõi", "Yêu thích", "Favorites", "Following"], timeout=1.5, wait_after=0.5)

    def collect_favorites(
        self,
        max_matches=10,
        gemini_api_key="",
        fast_mode=True,
        on_match_done=None,
    ):
        self.connect()
        self._ensure_aiscore_favorites()

        seen_keys = set()
        rows_out = []
        state_lock = threading.Lock()
        os.makedirs(CAPTURES_DIR, exist_ok=True)
        scroll_attempts = 0
        captured_count = 0
        has_gemini = bool(resolve_gemini_api_key(gemini_api_key))

        def _process_match(m, xml_map, img_paths):
            if has_gemini:
                try:
                    self.log_cb(f"Đang đọc {len(img_paths)} ảnh (Gemini Vision): {m['tran_dau']}")
                    row = extract_with_gemini_vision(img_paths, match_meta=m, api_key=gemini_api_key)
                except Exception as ex:
                    self.log_cb(f"Gemini Vision lỗi ({ex}), dùng XML cho {m['tran_dau']}")
                    row = extract_from_xml_dumps(m, xml_map, img_paths)
                    row["Tom_Tat_Nhan_Dinh_AI"] = f"Lỗi Gemini Vision: {ex}"
            else:
                row = extract_from_xml_dumps(m, xml_map, img_paths)

            with state_lock:
                rows_out.append(row)
                snapshot = list(rows_out)
            if on_match_done:
                try:
                    on_match_done(row, snapshot)
                except Exception as cb_ex:
                    self.log_cb(f"Cảnh báo đồng bộ sau trận {m['tran_dau']}: {cb_ex}")
            return row

        futures = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            while captured_count < max_matches and scroll_attempts < 6:
                if self.stop_check():
                    break
                fav_xml = self.d.dump_hierarchy(compressed=True)
                visible_matches = parse_favorites_from_xml(fav_xml)
                progressed = False

                for m in visible_matches:
                    if self.stop_check() or captured_count >= max_matches:
                        break
                    key = m["tran_dau"].lower()
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    progressed = True
                    captured_count += 1

                    mode_lbl = "Nhanh" if fast_mode else "Đầy đủ"
                    self.log_cb(f"[{mode_lbl}] Đang chụp trận ({captured_count}/{max_matches}): {m['tran_dau']}")
                    self.d.click(m["tap_x"], m["tap_y"])
                    time.sleep(1.1)

                    safe_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", m["tran_dau"])[:50].strip("_")
                    folder_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_slug}"
                    match_dir = os.path.join(CAPTURES_DIR, folder_name)
                    os.makedirs(match_dir, exist_ok=True)

                    xml_map, img_paths = self._walk_match_7_stages(m, match_dir, fast_mode=fast_mode)
                    self.d.press("back")
                    time.sleep(0.6)

                    # Xử lý AI/XML & tự đẩy Google Sheet song song ngay khi LDPlayer chuyển sang trận tiếp theo
                    futures.append(pool.submit(_process_match, m, xml_map, img_paths))

                if not progressed:
                    scroll_attempts += 1
                else:
                    scroll_attempts = 0
                if captured_count < max_matches and not self.stop_check():
                    self._swipe_down(0.55)

            for fut in futures:
                fut.result()

        return rows_out

    def _walk_match_7_stages(self, match_meta, match_dir, fast_mode=True):
        xml_map = {}
        img_paths = []
        home = match_meta.get("home", "")
        away = match_meta.get("away", "")

        # Chặng 1: Tỷ lệ cá cược (1X2 / Kèo châu Á / Tổng bàn thắng)
        if self._tap_text(["Tỷ lệ cá cược", "Tỷ lệ", "Odds"], timeout=1.0):
            self._tap_text(["1 X 2", "1X2"], timeout=0.6)
            self._capture(match_dir, "01_ty_le_1x2", xml_map, img_paths)
            if self._tap_text(["Kèo châu Á", "Châu Á", "Asian Handicap"], timeout=0.8):
                self._capture(match_dir, "02_keo_chau_a", xml_map, img_paths)
            if self._tap_text(["Tổng bàn thắng", "Tài/Xỉu", "Over/Under"], timeout=0.8):
                self._capture(match_dir, "03_tong_ban_thang", xml_map, img_paths)

        # Chặng 2: Tổng quan (Chấn thương & Sân/Thời tiết; chế độ Đầy đủ chụp thêm top)
        if self._tap_text(["Tổng quan", "Overview"], timeout=1.0):
            if not fast_mode:
                self._capture(match_dir, "04_tong_quan_top", xml_map, img_paths)
            self._swipe_down(0.58)
            self._capture(match_dir, "05_tong_quan_chan_thuong", xml_map, img_paths)

        # Chặng 3: Đội hình (chế độ Đầy đủ hoặc nếu cần kiểm tra ra sân)
        if not fast_mode and self._tap_text(["Đội hình", "Lineups"], timeout=1.0):
            self._capture(match_dir, "06_doi_hinh", xml_map, img_paths)

        # Chặng 4: H2H -> H2H (Xu hướng 10T + Lịch sử đối kháng kèo 1x2|%)
        if self._tap_text(["H2H"], timeout=1.0):
            self._capture(match_dir, "07_h2h_xu_huong", xml_map, img_paths)
            self._swipe_down(0.60)
            if not fast_mode:
                x8 = self._capture(match_dir, "08_h2h_lich_su_1x2", xml_map, img_paths)
                self._ensure_odds_toggle(want_on=True, cached_xml=x8)
            else:
                self._ensure_odds_toggle(want_on=True)
            self._capture(match_dir, "09_h2h_lich_su_keo", xml_map, img_paths)

            # Chặng 5: H2H -> Đội nhà (Kèo 1x2|% toàn bộ 6 trận + Sân nhà + Giải đấu này)
            if home and self._tap_text([home, home[:8]], timeout=0.9):
                if not fast_mode:
                    x10 = self._capture(match_dir, "10_doi_nha_lich_ngay", xml_map, img_paths)
                    self._swipe_down(0.28)
                    self._ensure_odds_toggle(want_on=True, cached_xml=x10)
                else:
                    self._swipe_down(0.26)
                    self._ensure_odds_toggle(want_on=True)
                self._capture(match_dir, "11_doi_nha_gan_day_keo", xml_map, img_paths)
                self._check_checkbox_if_needed("Sân nhà")
                self._check_checkbox_if_needed("Giải đấu này")
                self._ensure_odds_toggle(want_on=True)
                self._capture(match_dir, "12_doi_nha_san_nha_giai_keo", xml_map, img_paths)

            # Chặng 6: H2H -> Đội khách (Kèo 1x2|% toàn bộ 6 trận + Sân khách + Giải đấu này)
            if away and self._tap_text([away, away[:8]], timeout=0.9):
                if not fast_mode:
                    x13 = self._capture(match_dir, "13_doi_khach_lich_ngay", xml_map, img_paths)
                    self._swipe_down(0.28)
                    self._ensure_odds_toggle(want_on=True, cached_xml=x13)
                else:
                    self._swipe_down(0.26)
                    self._ensure_odds_toggle(want_on=True)
                self._capture(match_dir, "14_doi_khach_gan_day_keo", xml_map, img_paths)
                self._check_checkbox_if_needed("Sân khách")
                self._check_checkbox_if_needed("Giải đấu này")
                self._ensure_odds_toggle(want_on=True)
                self._capture(match_dir, "15_doi_khach_san_khach_giai_keo", xml_map, img_paths)

        # Chặng 7: Bảng xếp hạng
        if not self._tap_text(["Bảng xếp hạng", "BXH", "Standings"], timeout=0.8):
            self._swipe_tabs_left()
            self._tap_text(["Bảng xếp hạng", "BXH", "Standings"], timeout=0.9)
        self._capture(match_dir, "16_bang_xep_hang", xml_map, img_paths)

        with open(os.path.join(match_dir, "raw_xml_texts.json"), "w", encoding="utf-8") as f:
            json.dump(
                {k: parse_xml_texts(v) for k, v in xml_map.items()},
                f,
                ensure_ascii=False,
                indent=2,
            )
        return xml_map, img_paths


def analyze_screenshot_folder(folder_path, match_name="", api_key=""):
    """Phân tích trực tiếp một thư mục ảnh chụp AiScore có sẵn trên máy."""
    target = os.path.abspath(folder_path)
    if not os.path.isdir(target):
        raise RuntimeError(f"Không tìm thấy thư mục ảnh: {target}")
    imgs = [
        os.path.join(target, fn)
        for fn in sorted(os.listdir(target))
        if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
    ]
    if not imgs:
        raise RuntimeError(f"Thư mục không có file ảnh (.png/.jpg): {target}")
    meta = {"tran_dau": match_name or os.path.basename(target)}
    return extract_with_gemini_vision(imgs, match_meta=meta, api_key=api_key)


def push_ldplayer_rows_to_sheet(webapp_url, sheet_name, rows):
    if not webapp_url:
        raise RuntimeError("Chưa lưu WEBAPP_URL ở Bước 1.")
    payload = {
        "sheet_name": sheet_name or DEFAULT_SHEET_NAME,
        "mode": "replace_section",
        "section": LDPLAYER_SECTION_ID,
        "section_title": LDPLAYER_SECTION_TITLE,
        "rows": rows,
    }
    res = requests.post(webapp_url, json=payload, timeout=60)
    res.raise_for_status()
    return res.text


def format_ldplayer_ai_prompt(rows):
    """Tạo văn bản tổng hợp đầy đủ các trận Yêu thích để dán cho AI phân tích sâu."""
    if not rows:
        return "Chưa có trận Yêu thích nào được thu thập từ LDPlayer."
    blocks = [
        "Hãy phân tích chuyên sâu các trận đấu từ app AiScore (LDPlayer) dưới đây theo dữ liệu tỷ lệ kèo, chấn thương, mật độ nghỉ, phong độ Sân nhà/Sân khách cùng giải và xu hướng Góc/Thẻ 10 trận:\n"
    ]
    for idx, r in enumerate(rows, 1):
        blocks.append(
            f"=== TRẬN {idx}: {r.get('Tran_Dau','')} ({r.get('Giai_Dau','')}) | Giờ: {r.get('Gio_Da','')} ===\n"
            f"- 1X2: {r.get('Ty_Le_1X2','')}\n"
            f"- Kèo Châu Á: {r.get('Keo_Chau_A','')} | Tài Xỉu: {r.get('Keo_Tai_Xiu','')}\n"
            f"- Thành tích 5T: {r.get('Thanh_Tich_5T','')} | BXH: {r.get('BXH_Mini','')}\n"
            f"- Chấn thương/Treo giò: {r.get('Chan_Thuong_Treo_Gio','')}\n"
            f"- Sân & Thời tiết: {r.get('San_Thoi_Tiet','')}\n"
            f"- Giai đoạn ghi bàn: {r.get('Giai_Doan_Ghi_Ban','')}\n"
            f"- Xu hướng 10T: {r.get('Xu_Huong_10T_Tong_Hop','')}\n"
            f"- Góc 10T: {r.get('Xu_Huong_Goc_10T','')} | Thẻ 10T: {r.get('Xu_Huong_The_10T','')}\n"
            f"- Đối đầu H2H: {r.get('H2H_Doi_Khang','')}\n"
            f"- Thắng/Thua kèo H2H: {r.get('Thang_Thua_Keo_H2H','')} | Tài/Xỉu H2H: {r.get('Thang_Thua_Tai_Xiu_H2H','')}\n"
            f"- Mật độ ngày nghỉ: {r.get('Mat_Do_Nghi_Nha_Khach','')}\n"
            f"- Phong độ Sân nhà: {r.get('Phong_Do_San_Nha_Giai','')}\n"
            f"- Thắng/Thua kèo Nhà: {r.get('Thang_Thua_Keo_Nha','')} | Tài/Xỉu Nhà: {r.get('Thang_Thua_Tai_Xiu_Nha','')}\n"
            f"- Phong độ Sân khách: {r.get('Phong_Do_San_Khach_Giai','')}\n"
            f"- Thắng/Thua kèo Khách: {r.get('Thang_Thua_Keo_Khach','')} | Tài/Xỉu Khách: {r.get('Thang_Thua_Tai_Xiu_Khach','')}\n"
            f"- Dữ liệu BXH đầy đủ: {r.get('Du_Lieu_BXH','')}\n"
            f"- AI Vision tóm tắt: {r.get('Tom_Tat_Nhan_Dinh_AI','')}\n"
        )
    return "\n".join(blocks)


def main():
    parser = argparse.ArgumentParser(description="Thu thập tự động mục Yêu thích AiScore trên LDPlayer9 và đẩy thẳng lên Google Sheet.")
    parser.add_argument("--auto", action="store_true", help="Tự quét toàn bộ trận Yêu thích, bóc tách và đẩy thẳng lên Google Sheet.")
    parser.add_argument("--full", action="store_true", help="Chế độ Đầy đủ 16 ảnh/trận (mặc định là Nhanh ~6-9s/trận).")
    parser.add_argument("--max", type=int, default=12, help="Số trận Yêu thích tối đa (mặc định: 12).")
    parser.add_argument("--sheet", type=str, default=DEFAULT_SHEET_NAME, help="Tên tab Google Sheet đích.")
    parser.add_argument("--webapp-url", type=str, default="", help="Google Apps Script WEBAPP_URL.")
    args = parser.parse_args()

    if not args.auto:
        print(json.dumps(check_ldplayer_status(), ensure_ascii=False, indent=2))
        return

    webapp_url = resolve_webapp_url(args.webapp_url)
    push_lock = threading.Lock()
    state = load_ldplayer_cache()

    def _on_match(row, rows_so_far):
        print(f">>> Đã xong trận: {row.get('Tran_Dau')} ({len(rows_so_far)} trận)")
        with push_lock:
            state["rows"] = rows_so_far
            state["sheet_name"] = args.sheet
            state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if webapp_url:
                try:
                    resp = push_ldplayer_rows_to_sheet(webapp_url, args.sheet, rows_so_far)
                    state["last_push"] = resp
                    print(f">>> Tự động đẩy Google Sheet ({args.sheet}): {resp}")
                except Exception as ex:
                    print(f">>> Cảnh báo đẩy Google Sheet: {ex}")
            save_ldplayer_cache(state)

    collector = LDPlayerAiScoreCollector(log_cb=lambda m: print(f"[LDPlayer] {m}"))
    rows = collector.collect_favorites(
        max_matches=args.max,
        fast_mode=not args.full,
        on_match_done=_on_match,
    )
    print(f"\n>>> HOÀN TẤT! Đã thu thập {len(rows)} trận Yêu thích và đồng bộ vào {args.sheet}.")


if __name__ == "__main__":
    main()
