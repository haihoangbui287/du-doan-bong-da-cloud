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
from datetime import datetime, timedelta, timezone
import requests

VN_TZ = timezone(timedelta(hours=7))


def _now_vn(fmt="%Y-%m-%d %H:%M"):
    return datetime.now(VN_TZ).strftime(fmt)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CAPTURES_DIR = os.path.join(BASE_DIR, "ldplayer_captures")
GEMINI_KEY_FILE = os.path.join(BASE_DIR, "gemini_api_key.txt")
GEMINI_FREE_KEY_FILE = os.path.join(BASE_DIR, "gemini_free_api_key.txt")
LDPLAYER_CACHE_FILE = os.path.join(BASE_DIR, "ldplayer_cache.json")
WEBAPP_FILE = os.path.join(BASE_DIR, "webapp_url.txt")

IS_LINUX = os.name != "nt"
_RESET_COUNTER_LOCK = threading.Lock()
_GLOBAL_MATCHES_SINCE_RESET = 0
RESET_APP_EVERY_N_MATCHES = 6

DEFAULT_SHEET_NAME = "Fair_Odds_Python"
LDPLAYER_SECTION_ID = "AISCORE_LDPLAYER"
LDPLAYER_SECTION_TITLE = "TRẬN YÊU THÍCH CHUYÊN SÂU (AISCORE LDPLAYER)"
DEFAULT_SHARED_PICTURES = (
    os.environ.get("AISCORE_PICTURES_DIR", "").strip()
    or (CAPTURES_DIR if IS_LINUX else r"C:\Users\Asus\Documents\XuanZhi9\Pictures")
)

LDPLAYER_CANDIDATE_DIRS = [
    r"E:\LDPlayer\LDPlayer9",
    r"C:\LDPlayer\LDPlayer9",
    r"D:\LDPlayer\LDPlayer9",
]

LDPLAYER_COLUMNS = [
    "Thoi_Gian_Quet_VN",
    "Trang_Thai_Tran",
    "Giai_Dau",
    "Tran_Dau",
    "Gio_Da",
    "Phut_Live",
    "Ty_So_Live",
    "Dien_Bien_Live",
    "Keo_Goc_Live",
    "Ty_Le_1X2",
    "Keo_Chau_A",
    "Keo_Tai_Xiu",
    "Thanh_Tich_5T",
    "BXH_Mini",
    "Chan_Thuong_Treo_Gio",
    "Doi_Hinh",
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


def resolve_gemini_free_api_key(explicit_key=""):
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    env_key = os.environ.get("GEMINI_FREE_API_KEY", "").strip()
    if env_key:
        return env_key
    if os.path.exists(GEMINI_FREE_KEY_FILE):
        try:
            with open(GEMINI_FREE_KEY_FILE, "r", encoding="utf-8") as f:
                val = f.read().strip()
                if val:
                    return val
        except OSError:
            pass
    return ""


def save_gemini_free_api_key(key):
    with open(GEMINI_FREE_KEY_FILE, "w", encoding="utf-8") as f:
        f.write(str(key or "").strip() + "\n")
    try:
        os.chmod(GEMINI_FREE_KEY_FILE, 0o600)
    except Exception:
        pass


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


def get_adb_endpoints():
    """Đọc danh sách endpoint ADB từ biến môi trường ADB_ENDPOINTS (hoặc mặc định theo hệ điều hành)."""
    raw = os.environ.get("ADB_ENDPOINTS", "").strip()
    if raw:
        eps = [x.strip() for x in re.split(r"[,;\s]+", raw) if x.strip()]
        if eps:
            return eps
    return ["127.0.0.1:5555"] if IS_LINUX else ["127.0.0.1:5555", "127.0.0.1:5557"]


def find_ldplayer_tools():
    adb_path = shutil.which("adb") or ""
    ldconsole_path = shutil.which("ldconsole") or ""
    if IS_LINUX:
        if not adb_path:
            for cand in ("/usr/bin/adb", "/usr/local/bin/adb"):
                if os.path.exists(cand):
                    adb_path = cand
                    break
    else:
        for d in LDPLAYER_CANDIDATE_DIRS:
            if not adb_path and os.path.exists(os.path.join(d, "adb.exe")):
                adb_path = os.path.join(d, "adb.exe")
            if not ldconsole_path and os.path.exists(os.path.join(d, "ldconsole.exe")):
                ldconsole_path = os.path.join(d, "ldconsole.exe")
    return adb_path, ldconsole_path


def _run_quiet(cmd, timeout=12):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")


def check_ldplayer_status():
    """Kiểm tra trạng thái Android (LDPlayer9 trên Windows hoặc Redroid Docker trên Linux VPS) và kết nối ADB."""
    adb_path, ldconsole_path = find_ldplayer_tools()
    instances = []
    if ldconsole_path and not IS_LINUX:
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
    aiscore_installed = False
    endpoints = get_adb_endpoints()
    if adb_path:
        try:
            for endpoint in endpoints:
                _run_quiet([adb_path, "connect", endpoint], timeout=4)
            res = _run_quiet([adb_path, "devices"], timeout=6)
            for line in res.stdout.splitlines()[1:]:
                cols = line.strip().split()
                if len(cols) >= 2 and cols[1] == "device":
                    devices.append(cols[0])
            if devices:
                try:
                    pkg_res = _run_quiet([adb_path, "-s", devices[0], "shell", "pm", "list", "packages", AISCORE_PKG], timeout=5)
                    aiscore_installed = AISCORE_PKG in (pkg_res.stdout or "")
                except Exception:
                    pass
        except Exception as ex:
            adb_error = str(ex)
    else:
        adb_error = "Không tìm thấy lệnh adb (hãy cài android-tools-adb)." if IS_LINUX else "Không tìm thấy adb.exe."

    u2_installed = False
    try:
        import uiautomator2  # noqa: F401
        u2_installed = True
    except ImportError:
        pass

    hint = ""
    if not devices:
        if IS_LINUX:
            hint = (
                "Chưa thấy thiết bị Android (Redroid). Hãy kiểm tra trên VPS: "
                "sudo docker ps | grep redroid và thử adb connect 127.0.0.1:5555."
            )
        else:
            hint = (
                "Chưa thấy thiết bị ADB. Nếu LDPlayer9 đang mở, hãy bật 1 lần duy nhất: "
                "Cài đặt (⚙) → Khác → Gỡ lỗi ADB → Mở kết nối cục bộ → Khởi động lại LDPlayer."
            )
    elif not aiscore_installed:
        if IS_LINUX:
            hint = (
                "Đã kết nối Redroid nhưng chưa cài app AiScore (com.onesports.score). "
                "Hãy cài APK trên VPS: sudo /opt/aiscore/install_aiscore_apk.sh <duong_dan_hoac_link_apk>"
            )
        else:
            hint = "Đã kết nối LDPlayer9 nhưng chưa phát hiện app AiScore (com.onesports.score)."

    return {
        "platform": "linux_redroid" if IS_LINUX else "windows_ldplayer",
        "platform_label": "Android VPS (Redroid)" if IS_LINUX else "LDPlayer9 (Windows)",
        "adb_path": adb_path,
        "adb_endpoints": endpoints,
        "ldconsole_path": ldconsole_path,
        "instances": instances,
        "devices": devices,
        "connected": len(devices) > 0,
        "aiscore_installed": aiscore_installed,
        "uiautomator2_ready": u2_installed,
        "has_gemini_key": bool(resolve_gemini_api_key()),
        "masked_gemini_key": mask_secret(resolve_gemini_api_key()),
        "has_gemini_free_key": bool(resolve_gemini_free_api_key()),
        "masked_gemini_free_key": mask_secret(resolve_gemini_free_api_key()),
        "error": adb_error,
        "hint": hint,
    }


SYSTEM_UI_NOISE_PATTERNS = (
    "thông báo của hệ thống android",
    "định cấu hình bàn phím",
    "tín hiệu wi-fi",
    "tín hiệu điện thoại",
    "đang sạc pin",
    "đèn flash không khả dụng",
)

AISCORE_PKG = "com.onesports.score"


def _norm_num(s):
    """Chuẩn hóa số thập phân dấu phẩy kiểu tiếng Việt ('+0,5/1' -> '+0.5/1', '5,50' -> '5.50')."""
    return re.sub(r"(?<=\d),(?=\d)", ".", str(s or "").strip())


def _is_system_noise_text(txt):
    low = str(txt or "").strip().lower()
    if not low:
        return True
    return any(p in low for p in SYSTEM_UI_NOISE_PATTERNS)


def parse_xml_nodes(xml_str, include_system=False):
    """Phân tích XML Android thành danh sách node có resource-id, text, bounds (loại sạch thanh trạng thái)."""
    if not xml_str:
        return []
    try:
        root = ET.fromstring(xml_str)
    except ET.ParseError:
        return []

    nodes = []
    for node in root.iter():
        pkg = (node.attrib.get("package") or "").strip()
        if not include_system and pkg == "com.android.systemui":
            continue
        b_str = node.attrib.get("bounds") or ""
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b_str)
        x1 = y1 = x2 = y2 = 0
        if m:
            x1, y1, x2, y2 = map(int, m.groups())
            if not include_system and y2 <= 55 and pkg != AISCORE_PKG:
                continue
        txt = re.sub(r"\s+", " ", (node.attrib.get("text") or "")).strip()
        desc = re.sub(r"\s+", " ", (node.attrib.get("content-desc") or "")).strip()
        val = txt or desc
        if not include_system and val and _is_system_noise_text(val):
            continue
        nodes.append({
            "pkg": pkg,
            "rid": (node.attrib.get("resource-id") or "").strip(),
            "cls": (node.attrib.get("class") or "").split(".")[-1],
            "text": txt,
            "desc": desc,
            "val": val,
            "selected": (node.attrib.get("selected") or "").lower() == "true",
            "checked": (node.attrib.get("checked") or "").lower() == "true",
            "clickable": (node.attrib.get("clickable") or "").lower() == "true",
            "x1": x1, "y1": y1, "x2": x2, "y2": y2,
            "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2,
        })
    return nodes


def parse_xml_texts(xml_str):
    """Bóc tách danh sách text từ XML Android, loại sạch System UI và chỉ khử trùng cha-con (giữ nguyên giá trị lặp anh em)."""
    if not xml_str:
        return []
    try:
        root = ET.fromstring(xml_str)
    except ET.ParseError:
        return []

    def _node_val(el):
        txt = re.sub(r"\s+", " ", (el.attrib.get("text") or "")).strip()
        desc = re.sub(r"\s+", " ", (el.attrib.get("content-desc") or "")).strip()
        return txt or desc

    def _walk(el, out):
        pkg = (el.attrib.get("package") or "").strip()
        if pkg == "com.android.systemui":
            return
        b_str = el.attrib.get("bounds") or ""
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b_str)
        if m:
            y2 = int(m.group(4))
            if y2 <= 55 and pkg != AISCORE_PKG:
                return
        val = _node_val(el)
        children = list(el)
        if val and not _is_system_noise_text(val):
            # Nếu một node con cháu đã mang đúng cùng giá trị text/desc (container accessibility), bỏ qua node cha
            has_same_descendant = any(_node_val(c) == val for c in el.iter() if c is not el)
            if not has_same_descendant:
                out.append(val)
        for ch in children:
            _walk(ch, out)

    result = []
    _walk(root, result)
    return result


def _parse_list_matches_from_xml(xml_str, live_only=False):
    """Tìm các cặp trận đấu đang hiển thị trong danh sách Yêu thích hoặc Đang diễn ra từ XML."""
    nodes = [n for n in parse_xml_nodes(xml_str, include_system=False) if n["val"] and (n["x2"] > 0 or n["y2"] > 0)]
    if not nodes:
        return []

    upcoming_y = None
    if live_only:
        for n in nodes:
            if n["rid"].endswith(":id/tv_match_list_group") or "sắp diễn ra" in n["val"].lower():
                upcoming_y = n["y1"] if upcoming_y is None else min(upcoming_y, n["y1"])

    live_status_re = re.compile(r"^(?:\d{1,3}\s*(?:\+\s*\d{1,2})?\s*'?|HT|H1|H2|Hiệp\s*[12]|Nghỉ giữa hiệp)$", re.I)

    # Đường chính xác nhất: đọc trực tiếp qua resource-id của app AiScore
    home_nodes = [n for n in nodes if n["rid"].endswith(":id/home_name")]
    away_nodes = [n for n in nodes if n["rid"].endswith(":id/away_name")]
    if home_nodes and away_nodes:
        time_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_time")]
        status_nodes = [n for n in nodes if n["rid"].endswith(":id/view_match_status")]
        league_nodes = [n for n in nodes if n["rid"].endswith(":id/tournament_name")]
        odd_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_odd")]
        h_score_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_home_score")]
        a_score_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_away_score")]
        home_nodes.sort(key=lambda x: x["y1"])
        away_nodes.sort(key=lambda x: x["y1"])
        matches = []
        used_away = set()
        for h in home_nodes:
            if upcoming_y is not None and h["cy"] >= upcoming_y:
                continue
            best_ai = None
            best_dy = 9999
            for idx, a in enumerate(away_nodes):
                if idx in used_away:
                    continue
                dy = a["cy"] - h["cy"]
                if 10 <= dy <= 115 and dy < best_dy:
                    best_dy = dy
                    best_ai = idx
            if best_ai is None:
                continue
            used_away.add(best_ai)
            a = away_nodes[best_ai]
            t_cand = [t["val"] for t in time_nodes if abs(t["cy"] - h["cy"]) <= 45]
            s_cand = [s["val"] for s in status_nodes if abs(s["cy"] - a["cy"]) <= 45]
            hs_cand = [x["val"] for x in h_score_nodes if abs(x["cy"] - h["cy"]) <= 45]
            as_cand = [x["val"] for x in a_score_nodes if abs(x["cy"] - a["cy"]) <= 45]
            raw_status = s_cand[0] if s_cand else ""
            has_live_score = bool(hs_cand and as_cand)
            is_live = bool(has_live_score or (raw_status and live_status_re.match(raw_status)))
            if live_only and not is_live:
                continue

            time_str = t_cand[0] if t_cand else raw_status
            if t_cand and raw_status and raw_status not in t_cand[0]:
                time_str = f"{t_cand[0]} ({raw_status})"
            live_min_str = ""
            if is_live and raw_status:
                live_min_str = f"{raw_status}'" if raw_status.isdigit() else raw_status
            live_score_str = f"{hs_cand[0]}-{as_cand[0]}" if has_live_score else ""

            lg_above = [lg for lg in league_nodes if lg["cy"] < h["cy"]]
            league_str = max(lg_above, key=lambda x: x["cy"])["val"] if lg_above else ""
            odd_cand = [o["val"] for o in odd_nodes if abs(o["cy"] - (h["cy"] + a["cy"]) // 2) <= 65]
            matches.append({
                "time_status": time_str,
                "league": league_str,
                "home": h["val"],
                "away": a["val"],
                "tran_dau": f"{h['val']} vs {a['val']}",
                "preview_odd": odd_cand[0] if odd_cand else "",
                "is_live": is_live,
                "live_status": live_min_str,
                "live_score": live_score_str,
                "tap_x": (h["cx"] + a["cx"]) // 2,
                "tap_y": (h["cy"] + a["cy"]) // 2,
            })
        if matches or live_only:
            return matches

    # Dự phòng heuristic theo tọa độ (nếu XML không có resource-id)
    max_y = max(max(n["y2"] for n in nodes), 1280)
    body_nodes = [n for n in nodes if int(max_y * 0.10) <= n["cy"] <= int(max_y * 0.90)]

    ignore_words = {
        "Yêu thích", "Thích", "THÍCH", "Favorites", "Following", "Theo dõi", "Trực tiếp", "TRỰC TIẾP",
        "Tất cả", "Tất cả trận", "Đang diễn ra", "Gợi ý", "Giải đấu", "Live", "Tỷ lệ",
        "Bóng đá", "Bóng rổ", "Bóng chuyền", "Quần vợt", "Cầu lông", "Bóng bàn", "Bóng chày",
        "Kết thúc", "Hủy", "Hoãn", "Hiệp 1", "Hiệp 2", "HT", "FT", "VS", "vs",
    }
    time_re = re.compile(r"^(?:\d{1,2}:\d{2}|\d{1,3}\s*['+]?|HT|FT|Chưa đá)$", re.I)

    matches = []
    used_idx = set()
    for i, n in enumerate(body_nodes):
        if i in used_idx:
            continue
        if upcoming_y is not None and n["cy"] >= upcoming_y:
            continue
        if not time_re.match(n["val"]):
            continue
        is_live = bool(re.match(r"^(?:\d{1,3}\s*(?:\+\d{1,2})?\s*'?|HT)$", n["val"], re.I) and ":" not in n["val"])
        if live_only and not is_live:
            continue
        group = [
            (j, m)
            for j, m in enumerate(body_nodes)
            if j != i
            and j not in used_idx
            and -40 <= (m["cy"] - n["cy"]) <= 135
            and m["val"] not in ignore_words
            and not time_re.match(m["val"])
            and not re.match(r"^\d{1,2}$", m["val"])
            and len(m["val"]) >= 2
        ]
        group.sort(key=lambda pair: (pair[1]["y1"], pair[1]["x1"]))
        teams = []
        for j, m in group:
            if not re.search(r"[A-Za-zÀ-ỹ]", m["val"]):
                continue
            if any(k in m["val"] for k in ("Trận đấu", "Giải đấu", "Tất cả")):
                continue
            teams.append((j, m))

        if len(teams) >= 2:
            home_j, home_n = teams[0]
            away_j, away_n = teams[1]
            used_idx.update([i, home_j, away_j])
            matches.append({
                "time_status": n["val"],
                "league": "",
                "home": home_n["val"],
                "away": away_n["val"],
                "tran_dau": f"{home_n['val']} vs {away_n['val']}",
                "is_live": is_live,
                "live_status": n["val"] if is_live else "",
                "live_score": "",
                "tap_x": (home_n["cx"] + away_n["cx"]) // 2,
                "tap_y": (home_n["cy"] + away_n["cy"]) // 2,
            })
    return matches


FINISHED_CACHE_FILE = os.path.join(BASE_DIR, "aiscore_finished_cache.json")
_FINISHED_STATUS_RE = re.compile(
    r"^(?:hết\s*giờ|kết\s*thúc|ft|aet|ap|pen\.?|sau\s*hiệp\s*phụ|sau\s*pen|finished|ended)$",
    re.I,
)


def parse_finished_matches_from_xml(xml_str, date_str=""):
    """Trích xuất các trận đã kết thúc (Hết giờ / FT / AET / AP) kèm tỷ số FT từ XML tab TRỰC TIẾP của AiScore."""
    nodes = [n for n in parse_xml_nodes(xml_str, include_system=False) if n["val"] and (n["x2"] > 0 or n["y2"] > 0)]
    if not nodes:
        return []
    home_nodes = sorted([n for n in nodes if n["rid"].endswith(":id/home_name")], key=lambda x: x["y1"])
    away_nodes = sorted([n for n in nodes if n["rid"].endswith(":id/away_name")], key=lambda x: x["y1"])
    if not home_nodes or not away_nodes:
        return []

    time_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_time")]
    status_nodes = [n for n in nodes if n["rid"].endswith(":id/view_match_status")]
    league_nodes = [n for n in nodes if n["rid"].endswith(":id/tournament_name")]
    h_score_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_home_score")]
    a_score_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_away_score")]
    dt_tag = (date_str or _now_vn("%Y%m%d")).replace("-", "")[:8]

    results = []
    used_away = set()
    for h in home_nodes:
        best_ai = None
        best_dy = 9999
        for idx, a in enumerate(away_nodes):
            if idx in used_away:
                continue
            dy = a["cy"] - h["cy"]
            if 10 <= dy <= 115 and dy < best_dy:
                best_dy = dy
                best_ai = idx
        if best_ai is None:
            continue
        used_away.add(best_ai)
        a = away_nodes[best_ai]

        s_cand = [s["val"].strip() for s in status_nodes if abs(s["cy"] - a["cy"]) <= 55 or abs(s["cy"] - h["cy"]) <= 55]
        t_cand = [t["val"].strip() for t in time_nodes if abs(t["cy"] - h["cy"]) <= 55]
        status_txt = s_cand[0] if s_cand else ""
        if not status_txt or not _FINISHED_STATUS_RE.match(status_txt):
            # Fallback: đôi khi "Hết giờ" nằm ở tv_time hoặc node gần đó
            alt_hit = [x for x in t_cand if _FINISHED_STATUS_RE.match(x)]
            if not alt_hit:
                continue
            status_txt = alt_hit[0]

        hs_cand = [x["val"].strip() for x in h_score_nodes if abs(x["cy"] - h["cy"]) <= 48]
        as_cand = [x["val"].strip() for x in a_score_nodes if abs(x["cy"] - a["cy"]) <= 48]
        if not hs_cand or not as_cand:
            continue
        try:
            hg = int(hs_cand[0])
            ag = int(as_cand[0])
        except Exception:
            continue

        lg_above = [lg for lg in league_nodes if lg["cy"] < h["cy"]]
        league_str = max(lg_above, key=lambda x: x["cy"])["val"] if lg_above else ""
        kickoff = next((t for t in t_cand if re.match(r"^\d{1,2}:\d{2}$", t)), "")
        results.append({
            "date": dt_tag,
            "kickoff_vn": kickoff,
            "status_raw": status_txt,
            "league": league_str,
            "home": h["val"].strip(),
            "away": a["val"].strip(),
            "hg": hg,
            "ag": ag,
            "score_ft": f"{hg}-{ag}",
            "scanned_at": _now_vn("%Y-%m-%d %H:%M:%S"),
            "source": "AiScore (FT)",
        })
    return results


def load_finished_cache():
    if not os.path.exists(FINISHED_CACHE_FILE):
        return []
    try:
        data = json.load(open(FINISHED_CACHE_FILE, "r", encoding="utf-8"))
        if isinstance(data, dict):
            return list(data.get("rows") or [])
        if isinstance(data, list):
            return data
    except Exception:
        pass
    return []


def save_finished_cache(new_rows, keep_days=10, max_rows=800):
    existing = load_finished_cache()
    merged = {}
    cutoff = (datetime.now() - timedelta(days=keep_days)).strftime("%Y%m%d")

    def _row_key(r):
        h = re.sub(r"[^a-z0-9]+", "", str(r.get("home") or "").lower())
        a = re.sub(r"[^a-z0-9]+", "", str(r.get("away") or "").lower())
        return (str(r.get("date") or "")[:8], h, a)

    for r in existing:
        if not isinstance(r, dict):
            continue
        dt = str(r.get("date") or "")[:8]
        if dt and dt < cutoff:
            continue
        merged[_row_key(r)] = r

    added = 0
    for r in (new_rows or []):
        if not isinstance(r, dict) or r.get("hg") is None or r.get("ag") is None:
            continue
        k = _row_key(r)
        if k not in merged:
            added += 1
        merged[k] = r

    out_rows = sorted(merged.values(), key=lambda x: (str(x.get("date") or ""), str(x.get("scanned_at") or "")), reverse=True)[:max_rows]
    try:
        with open(FINISHED_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump({"updated_at": _now_vn("%Y-%m-%d %H:%M:%S"), "count": len(out_rows), "rows": out_rows}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return added, len(out_rows), out_rows


def _extract_device_hhmm_from_xml(xml_str, fallback_hhmm=""):
    """Đọc đồng hồ hiện tại trên thanh trạng thái Android (VD: '9:00') để tính chính xác phút còn lại tới giờ đá."""
    nodes = parse_xml_nodes(xml_str, include_system=True)
    for n in nodes:
        if n["rid"].endswith(":id/clock") and re.match(r"^\d{1,2}:\d{2}$", n["val"]):
            return n["val"]
    if fallback_hhmm and re.match(r"^\d{1,2}:\d{2}$", fallback_hhmm):
        return fallback_hhmm
    return datetime.now().strftime("%H:%M")


def _minutes_until_kickoff(kickoff_hhmm, now_hhmm):
    """Tính số phút từ giờ hiện tại (now_hhmm) tới giờ đá (kickoff_hhmm), xử lý chuẩn qua mốc 00:00."""
    m1 = re.search(r"(\d{1,2}):(\d{2})", str(kickoff_hhmm or ""))
    m2 = re.search(r"(\d{1,2}):(\d{2})", str(now_hhmm or ""))
    if not m1 or not m2:
        return None
    k_min = int(m1.group(1)) * 60 + int(m1.group(2))
    n_min = int(m2.group(1)) * 60 + int(m2.group(2))
    diff = k_min - n_min
    if diff < -720:
        diff += 1440
    elif diff > 720:
        diff -= 1440
    return diff


def _has_valid_preview_odd(match_dict):
    """Kiểm tra trận có tỷ lệ kèo (odds) thực tế hiển thị trên danh sách AiScore hay không."""
    raw = str((match_dict or {}).get("preview_odd") or "").strip()
    if not raw or raw in ("-", "--", "N/A"):
        return False
    return bool(re.search(r"\d+[.,]\d+", raw))


def _strip_vn_accents_prio(s):
    import unicodedata
    txt = str(s or "").replace("đ", "d").replace("Đ", "D")
    return "".join(ch for ch in unicodedata.normalize("NFKD", txt) if not unicodedata.combining(ch)).lower()


def score_league_priority(league_name, tran_dau=""):
    """Phan tang uu tien quet tran khung gio cao diem (1 = cao nhat Top5/Cup Chau Au -> 5 = Tre/Nu/Giao huu)."""
    lg_raw = str(league_name or "").strip().lower()
    td_raw = str(tran_dau or "").strip().lower()
    lg = _strip_vn_accents_prio(lg_raw)
    td = _strip_vn_accents_prio(td_raw)
    both = f"{lg} {td}"

    # Tier 5 CHECK FIRST: tranh nang nham U21 Premier League, Women's Super League, Giao huu...
    t5_pats = (
        r"\bu\s?(?:16|17|18|19|20|21|22|23)\b",
        r"\b(?:youth|reserve|reserves|amateur|esports|e-soccer|simulated|ladies|women|femenil|femminile|frauen|feminine|friendly|friendlies)\b",
        r"\b(?:tre|du bi|giao huu|nu)\b",
    )
    if any(re.search(pat, both, re.I) for pat in t5_pats):
        return (5, "Tre/Nu/Giao huu")

    # Tier 2 exceptions that contain Tier 1 substrings (vd: 2. Bundesliga, BRA-Serie A, La Liga 2, Austrian Bundesliga)
    t2_override_kw = (
        "la liga 2", "segunda", "2. bundesliga", "bundesliga 2", "hang nhi",
        "bra-serie a", "brazil", "brasileirao", "ecu-serie a", "ecuador",
        "aut-bundesliga", "austria", "ao-", "giai ao",
        "championship", "hang nhat anh", "eng-championship",
        "eredivisie", "ha lan", "ned-",
        "primeira liga", "liga portugal", "bo dao nha", "por-",
        "super lig", "tho nhi ky", "tur-",
        "pro league", "jupiler", "bel-",
        "premiership", "scotland", "sco-",
        "serie b", "ligue 2",
        "fa cup", "efl cup", "carabao", "dfb-pokal", "dfb pokal", "coppa italia", "copa del rey", "coupe de france",
        "afc champions", "libertadores", "sudamericana",
        "v.league", "v-league", "vdqg viet nam", "viet nam",
        "j1", "j-league", "j.league", "jpn-",
        "k-league", "k league", "kor-",
        "a-league", "a league", "aus-",
        "mls", "nha nghe my", "usa-",
        "saudi", "a rap xe ut", "sau-",
        "argentina", "liga profesional", "arg-",
        "liga mx", "mexico", "mex-",
        "super league", "thuy si", "sui-", "dan mach", "superliga", "den-",
        "na uy", "eliteserien", "nor-", "allsvenskan", "thuy dien", "swe-",
        "hy lap", "greece", "gre-", "ekstraklasa", "ba lan", "pol-",
    )

    # Tier 1: Top 5 Chau Au & Cup Chau Au / Giai quoc te lon
    t1_kw = (
        "champions league", "europa league", "conference league",
        "cup c1", "cup c2", "cup c3", "uefa cl", "nations league",
        "world cup", "euro ", "copa america", "asian cup", "afcon",
        "premier league", "ngoai hang anh", "eng-premier", "epl",
        "la liga", "laliga", "esp-la liga", "vdqg tay ban nha",
        "ita-serie a", "vdqg y",
        "ger-bundesliga", "vdqg duc",
        "ligue 1", "fra-ligue 1", "vdqg phap",
    )
    is_t2_override = any(k in lg for k in t2_override_kw)
    if not is_t2_override:
        if any(k in lg for k in t1_kw):
            return (1, "Top5/Cup Chau Au")
        if re.search(r"\bserie a\b", lg) and not any(x in lg for x in ("bra", "ecu", "col", "chi", "mex")):
            return (1, "Top5/Cup Chau Au")
        if re.search(r"\bbundesliga\b", lg) and not any(x in lg for x in ("2.", "aut", "austria", "ao")):
            return (1, "Top5/Cup Chau Au")

    if is_t2_override:
        return (2, "Giai chinh/Hang nhat")

    # Tier 3: Chuyen nghiep hang 2 / khu vuc
    t3_kw = (
        "league one", "league two", "eng-league", "eerste divisie",
        "j2", "j3", "k league 2", "thai league", "indonesia", "idn-",
        "china", "chn-", "malaysia", "romania", "rou-", "czech", "cze-",
        "croatia", "cro-", "serbia", "srb-", "ukraine", "ukr-", "russia", "rus-",
        "chile", "chi-", "colombia", "col-", "uruguay", "uru-", "egypt", "egy-",
        "morocco", "botola", "mar-", "liga 1", "liga i",
    )
    if any(k in lg for k in t3_kw):
        return (3, "Hang 2/Khu vuc")

    return (4, "Giai nho/Khac")


def parse_upcoming_window_matches_from_xml(xml_str, window_minutes=45, device_hhmm="", require_odds=True):
    """Lọc các trận SẮP DIỄN RA trong khoảng 0..window_minutes phút tới từ màn hình AiScore (theo giờ VN UTC+7)."""
    # AiScore hiển thị tv_time theo giờ Việt Nam (UTC+7), nên luôn so với giờ VN thực tế (tránh lệch múi giờ UTC trên Redroid)
    now_hhmm = device_hhmm if (device_hhmm and re.match(r"^\d{1,2}:\d{2}$", device_hhmm)) else _now_vn("%H:%M")
    all_matches = _parse_list_matches_from_xml(xml_str, live_only=False)
    in_window = []
    passed_window = False
    for m in all_matches:
        if m.get("is_live"):
            continue
        ts = str(m.get("time_status") or "").strip()
        if any(k in ts.lower() for k in ("hết giờ", "ft", "hủy", "hoãn", "kết thúc")):
            continue
        mins = _minutes_until_kickoff(ts, now_hhmm)
        if mins is None:
            continue
        if -5 <= mins <= window_minutes:
            if require_odds and not _has_valid_preview_odd(m):
                continue
            m_copy = dict(m)
            m_copy["mins_until_kickoff"] = max(0, mins)
            m_copy["time_status"] = f"{ts} (còn {max(0, mins)}p)"
            in_window.append(m_copy)
        elif mins > window_minutes + 10:
            passed_window = True
    return in_window, passed_window, now_hhmm


def parse_favorites_from_xml(xml_str):
    return _parse_list_matches_from_xml(xml_str, live_only=False)


def parse_live_matches_from_xml(xml_str):
    return _parse_list_matches_from_xml(xml_str, live_only=True)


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
    """Chuyển chuỗi kèo ('+0/0,5', '-0.5/1', '2,5/3', '3') thành danh sách 1 hoặc 2 mốc số."""
    s = _norm_num(token)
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
    """Kiểm tra nút '1x2 | %' đang BẬT (selected=True hoặc XML đã hiển thị các cột kèo H2H)."""
    nodes = parse_xml_nodes(xml_str, include_system=False)
    for n in nodes:
        if n["rid"].endswith(":id/view_odds"):
            return n["selected"]
        if ":id/tv_h2h_odds_" in n["rid"] and n["val"]:
            return True
    texts = [_norm_num(n["val"]) for n in nodes if n["val"]]
    joined = " | ".join(texts)
    has_ou = bool(re.search(r"\b[OU]\s+\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?\b", joined))
    has_hdp = bool(re.search(r"(?:^|\|\s*)[+-]\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?(?:\s*\||$)", joined))
    return has_ou or has_hdp


def _extract_h2h_match_rows_from_xml(xml_str):
    """Bóc tách danh sách trận lịch sử kèm tỷ số + kèo (nếu bật 1x2|%) từ XML H2H/Đội nhà/Đội khách."""
    nodes = [n for n in parse_xml_nodes(xml_str, include_system=False) if n["val"] and (n["x2"] > 0 or n["y2"] > 0)]
    if not nodes:
        return []

    # Đường chính xác nhất: dùng resource-id của AiScore (tv_home_name, tv_home_score, tv_h2h_odds_*)
    h_name_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_home_name")]
    if h_name_nodes:
        rows = []
        a_name_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_away_name")]
        h_score_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_home_score")]
        a_score_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_away_score")]
        ah_h_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_h2h_odds_asia_handicap_home")]
        ah_a_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_h2h_odds_asia_handicap_away")]
        ou_h_nodes = [n for n in nodes if n["rid"].endswith(":id/tv_h2h_odds_bs_handicap_home")]

        def _nearest(pool, target_cy, dy_min=-25, dy_max=25):
            cands = [x for x in pool if dy_min <= (x["cy"] - target_cy) <= dy_max]
            if not cands:
                return None
            return min(cands, key=lambda x: abs(x["cy"] - target_cy))

        for hn in sorted(h_name_nodes, key=lambda x: x["y1"]):
            an = _nearest(a_name_nodes, hn["cy"], dy_min=15, dy_max=95)
            if not an:
                continue
            hs_n = _nearest(h_score_nodes, hn["cy"], dy_min=-25, dy_max=25)
            as_n = _nearest(a_score_nodes, an["cy"], dy_min=-25, dy_max=25)
            hs = int(hs_n["val"]) if (hs_n and hs_n["val"].isdigit()) else None
            as_ = int(as_n["val"]) if (as_n and as_n["val"].isdigit()) else None
            ah_h = _nearest(ah_h_nodes, hn["cy"], dy_min=-25, dy_max=25)
            ah_a = _nearest(ah_a_nodes, an["cy"], dy_min=-25, dy_max=25)
            ou_h = _nearest(ou_h_nodes, hn["cy"], dy_min=-25, dy_max=25)
            rows.append({
                "home": hn["val"],
                "away": an["val"],
                "hs": hs,
                "as": as_,
                "line_h": _norm_num(ah_h["val"]) if ah_h else "",
                "line_a": _norm_num(ah_a["val"]) if ah_a else "",
                "ou_line": re.sub(r"^[OUou]\s*", "", _norm_num(ou_h["val"])) if ou_h else "",
            })
        return rows

    # Dự phòng theo tọa độ (cho XML không có resource-id, hỗ trợ cả dấu phẩy & dấu chấm)
    ou_re = re.compile(r"^([OU])\s+(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)$")
    hdp_re = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?$")
    score_re = re.compile(r"^\d{1,2}$")
    rows = []
    seen_y = []
    for n in nodes:
        norm_txt = _norm_num(n["val"])
        m_ou = ou_re.match(norm_txt)
        if not m_ou or m_ou.group(1) != "O":
            continue
        cy = n["cy"]
        if any(abs(cy - py) < 55 for py in seen_y):
            continue
        seen_y.append(cy)

        row_nodes = [x for x in nodes if -25 <= (x["cy"] - cy) <= 95]
        mid_y = cy + 28
        top_nodes = sorted([x for x in row_nodes if x["cy"] <= mid_y], key=lambda x: x["x1"])
        bot_nodes = sorted([x for x in row_nodes if x["cy"] > mid_y], key=lambda x: x["x1"])

        top_teams = [x["val"] for x in top_nodes if re.search(r"[A-Za-zÀ-ỹ]", x["val"]) and not ou_re.match(_norm_num(x["val"]))]
        bot_teams = [x["val"] for x in bot_nodes if re.search(r"[A-Za-zÀ-ỹ]", x["val"]) and not ou_re.match(_norm_num(x["val"]))]
        top_score_nodes = [x for x in top_nodes if score_re.match(x["val"]) and x["cx"] < n["cx"] * 0.65]
        bot_score_nodes = [x for x in bot_nodes if score_re.match(x["val"]) and x["cx"] < n["cx"] * 0.65]
        if not top_score_nodes or not bot_score_nodes:
            continue
        hs, as_ = int(top_score_nodes[-1]["val"]), int(bot_score_nodes[-1]["val"])
        score_max_cx = max(top_score_nodes[-1]["cx"], bot_score_nodes[-1]["cx"])
        hdp_cands_top = [
            _norm_num(x["val"]) for x in top_nodes
            if ("+" in x["val"] or "-" in x["val"] or x["val"] == "0")
            and hdp_re.match(_norm_num(x["val"]))
            and score_max_cx + 25 < x["cx"] < n["x1"]
        ]
        hdp_cands_bot = [
            _norm_num(x["val"]) for x in bot_nodes
            if ("+" in x["val"] or "-" in x["val"] or x["val"] == "0")
            and hdp_re.match(_norm_num(x["val"]))
            and score_max_cx + 25 < x["cx"] < n["x1"]
        ]
        rows.append({
            "home": top_teams[0] if top_teams else "Home",
            "away": bot_teams[0] if bot_teams else "Away",
            "hs": hs,
            "as": as_,
            "line_h": hdp_cands_top[0] if hdp_cands_top else "",
            "line_a": hdp_cands_bot[0] if hdp_cands_bot else "",
            "ou_line": m_ou.group(2),
        })
    return rows


def summarize_odds_outcomes_from_xml(xml_str, target_team=""):
    """Bóc tách kèo Châu Á & Tài Xỉu từ màn hình 1x2|% và chấm Thắng/Thua kèo từng trận."""
    match_rows = _extract_h2h_match_rows_from_xml(xml_str)
    if not match_rows:
        return "", ""

    tgt_low = (target_team or "").strip().lower()
    ah_details = []
    ou_details = []
    ah_points = 0.0
    ah_total = 0
    ou_over_points = 0.0
    ou_total = 0

    for mr in match_rows:
        hs, as_ = mr["hs"], mr["as"]
        if hs is None or as_ is None:
            continue
        h_name, a_name = mr["home"], mr["away"]
        ou_line = mr["ou_line"]
        if ou_line:
            ou_res = grade_over_under(hs + as_, ou_line)
            if ou_res:
                ou_total += 1
                if ou_res == "O":
                    ou_over_points += 1.0
                elif ou_res in ("O1/2", "P"):
                    ou_over_points += 0.5
                ou_details.append(f"{ou_res} {ou_line} ({hs}-{as_})")

        line_h, line_a = mr["line_h"], mr["line_a"]
        if line_h or line_a:
            is_target_away = bool(
                tgt_low
                and (tgt_low in a_name.lower() or a_name.lower() in tgt_low)
                and tgt_low not in h_name.lower()
            )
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
                elif res_ah in ("W1/2", "P"):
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


# ---------------------------------------------------------------------------
# Structured per-section XML parsers (clean, noise-free football extraction)
# ---------------------------------------------------------------------------

def _split_bookmaker_blocks(tokens):
    blocks = []
    cur = None
    for t in tokens:
        if t == "Not selected":
            if cur:
                blocks.append(cur)
            cur = []
        elif t == "Odds details":
            if cur is not None:
                blocks.append(cur)
                cur = None
        elif cur is not None:
            if t != "Tham gia ngay":
                cur.append(t)
    if cur:
        blocks.append(cur)
    return blocks


def _parse_league_from_texts(texts, match_meta=None):
    if match_meta and match_meta.get("league"):
        return str(match_meta["league"]).strip()
    for i, t in enumerate(texts):
        if t == "Diễn biến trận đấu" and i + 1 < len(texts):
            cand = texts[i + 1]
            if cand not in ("Tổng quan", "Trò chuyện", "Tỷ lệ cá cược", "Đội hình", "H2H"):
                return cand
    # Fallback: tìm chuỗi giải đấu có dấu '-' hoặc từ khóa Giải/League/Cup trước tab 'Tổng quan'
    stop_idx = texts.index("Tổng quan") if "Tổng quan" in texts else min(len(texts), 20)
    for t in texts[:stop_idx]:
        if len(t) >= 8 and any(k in t.lower() for k in ("giải", "league", "cup", "championship", "liga", "serie", "bundesliga", "vòng", "bảng")):
            if not _is_system_noise_text(t):
                return t
    return ""


def _dedupe_odds_entries(entries, limit=3):
    full = [e for e in entries if "→ Live:" in e]
    if full:
        return " | ".join(full[:limit])
    return " | ".join(entries[:limit])


def _parse_odds_triples_from_texts(texts):
    blocks = _split_bookmaker_blocks(texts)
    odd_re = re.compile(r"^\d+[.,]\d{2}$")
    line_re = re.compile(r"^\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?$")
    rows = []
    for blk in blocks:
        triples = []
        i = 0
        while i + 2 < len(blk):
            ln = _norm_num(blk[i])
            o1, o2 = blk[i + 1], blk[i + 2]
            if line_re.match(ln) and not odd_re.match(blk[i]) and odd_re.match(o1) and odd_re.match(o2):
                triples.append((ln, _norm_num(o1), _norm_num(o2)))
                i += 3
            else:
                i += 1
        if triples:
            rows.append(triples)
    return rows


def _parse_1x2_from_texts(texts, is_live=False):
    blocks = _split_bookmaker_blocks(texts)
    odd_re = re.compile(r"^\d+[.,]\d{2}$")
    seen = []
    for blk in blocks:
        odds = [_norm_num(x) for x in blk if odd_re.match(x)]
        if len(odds) >= 6:
            entry = f"Mở: {odds[0]}/{odds[1]}/{odds[2]} → Live: {odds[3]}/{odds[4]}/{odds[5]}"
        elif len(odds) >= 3:
            lbl = "Live" if is_live else "Mở"
            entry = f"{lbl}: {odds[0]}/{odds[1]}/{odds[2]}"
        else:
            continue
        if entry not in seen:
            seen.append(entry)
    return _dedupe_odds_entries(seen, limit=3)


def _parse_ah_from_texts(texts, is_live=False):
    blocks = _split_bookmaker_blocks(texts)
    odd_re = re.compile(r"^\d+[.,]\d{2}$")
    hdp_re = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?$")
    seen = []
    for blk in blocks:
        pairs = []
        for i, raw in enumerate(blk):
            norm = _norm_num(raw)
            is_hdp = (
                not odd_re.match(raw)
                and hdp_re.match(norm)
                and ("+" in norm or "-" in norm or "/" in norm or norm == "0")
            )
            if not is_hdp:
                continue
            odd_val = ""
            if i + 1 < len(blk) and odd_re.match(blk[i + 1]):
                odd_val = _norm_num(blk[i + 1])
            elif i - 1 >= 0 and odd_re.match(blk[i - 1]):
                odd_val = _norm_num(blk[i - 1])
            pairs.append((norm, odd_val))
        if len(pairs) >= 4:
            oh, oa, lh, la = pairs[0], pairs[1], pairs[2], pairs[3]
            entry = f"Mở: {oh[0]} ({oh[1]}/{oa[1]}) → Live: {lh[0]} ({lh[1]}/{la[1]})"
        elif len(pairs) >= 2:
            oh, oa = pairs[0], pairs[1]
            lbl = "Live" if is_live else "Mở"
            entry = f"{lbl}: {oh[0]} ({oh[1]}/{oa[1]})"
        else:
            continue
        if entry not in seen:
            seen.append(entry)
    return _dedupe_odds_entries(seen, limit=3)


def _parse_ou_from_texts(texts, is_live=False):
    seen = []
    for triples in _parse_odds_triples_from_texts(texts):
        if len(triples) >= 2:
            op, lv = triples[0], triples[1]
            entry = f"Mở: {op[0]} (T:{op[1]}/X:{op[2]}) → Live: {lv[0]} (T:{lv[1]}/X:{lv[2]})"
        elif len(triples) == 1:
            op = triples[0]
            lbl = "Live" if is_live else "Mở"
            entry = f"{lbl}: {op[0]} (T:{op[1]}/X:{op[2]})"
        else:
            continue
        if entry not in seen:
            seen.append(entry)
    return _dedupe_odds_entries(seen, limit=3)


def _extract_corner_odds_for_live_detail(texts):
    """Trả về mảng [open_or_empty, pre_or_empty, live_str] dạng 'Over | Line | Under' để khớp parse_corner_market_values."""
    rows = _parse_odds_triples_from_texts(texts)
    if not rows:
        return []
    first = rows[0]
    if len(first) >= 2:
        op, lv = first[0], first[-1]
        return [f"{op[1]} | {op[0]} | {op[2]}", f"{op[1]} | {op[0]} | {op[2]}", f"{lv[1]} | {lv[0]} | {lv[2]}"]
    lv = first[0]
    return ["", "", f"{lv[1]} | {lv[0]} | {lv[2]}"]


def _detail_xml_matches_target(detail_xml, expected_tran_dau):
    """Kiểm tra màn hình chi tiết vừa mở có đúng trận expected_tran_dau hay bấm trượt sang trận khác."""
    if not detail_xml or not str(expected_tran_dau or "").strip():
        return True
    parts = re.split(r"\s+vs\s+", str(expected_tran_dau).strip(), maxsplit=1, flags=re.I)
    if len(parts) != 2:
        return True
    import unicodedata

    def _norm(s):
        s = str(s or "").replace("đ", "d").replace("Đ", "D")
        s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
        return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()

    noise = {
        "clb", "fc", "sc", "ac", "fk", "cf", "cd", "as", "ss", "sv",
        "bk", "if", "nk", "sk", "u19", "u20", "u21", "u22", "u23", "women", "reserves",
    }

    def _tokens(s):
        return [t for t in _norm(s).split() if len(t) >= 3 and t not in noise]

    nodes = parse_xml_nodes(detail_xml, include_system=False)
    if not nodes:
        return True
    hdr = parse_live_header_from_xml(detail_xml)
    hdr_parts = []
    if hdr.get("home") or hdr.get("away"):
        hdr_parts.extend([str(hdr.get("home") or ""), str(hdr.get("away") or "")])
    hdr_parts.extend(str(n.get("val") or "") for n in nodes if n.get("val"))
    haystack = _norm(" ".join(hdr_parts[:45]))
    if not haystack:
        return True

    h_norm, a_norm = _norm(parts[0]), _norm(parts[1])
    h_toks, a_toks = _tokens(parts[0]), _tokens(parts[1])

    def _side_matches(side_norm, side_toks):
        if side_toks:
            return any(t in haystack for t in side_toks)
        return bool(side_norm and side_norm in haystack)

    if h_toks and a_toks:
        return _side_matches(h_norm, h_toks) and _side_matches(a_norm, a_toks)
    if h_toks:
        return _side_matches(h_norm, h_toks)
    if a_toks:
        return _side_matches(a_norm, a_toks)
    return _side_matches(h_norm, h_toks) and _side_matches(a_norm, a_toks)


def parse_live_header_from_xml(xml_str):
    """Đọc trạng thái Live, Phút, Tỷ số, Giải đấu và tên 2 đội từ màn hình chi tiết trận."""
    nodes = parse_xml_nodes(xml_str, include_system=False)
    if not nodes:
        return {}
    status_node = next((n for n in nodes if n["rid"].endswith(":id/tv_match_status") and n["val"]), None)
    spot_node = next((n for n in nodes if n["rid"].endswith(":id/tv_time_spot") and n["val"]), None)
    score_node = next((n for n in nodes if n["rid"].endswith(":id/tv_match_total_score") and n["val"]), None)
    title_node = next((n for n in nodes if n["rid"].endswith(":id/tv_match_toolbar_title") and n["val"]), None)
    home_node = next((n for n in nodes if n["rid"].endswith(":id/tv_match_home_team_name") and n["val"]), None)
    away_node = next((n for n in nodes if n["rid"].endswith(":id/tv_match_away_team_name") and n["val"]), None)
    has_stats_tab = any(n["rid"].endswith(":id/tv_tab_fixed_title") and n["val"] == "Thống kê" for n in nodes)

    raw_status = status_node["val"] if status_node else ""
    if raw_status and spot_node and spot_node["val"] == "'" and not raw_status.endswith("'"):
        raw_status = f"{raw_status}'"
    elif raw_status.isdigit():
        raw_status = f"{raw_status}'"

    score_raw = score_node["val"] if score_node else ""
    score_clean = re.sub(r"\s+", "", score_raw) if re.match(r"^\d{1,2}\s*-\s*\d{1,2}$", score_raw) else ""
    is_live = bool(
        score_clean
        or (raw_status and re.match(r"^(?:\d{1,3}(?:\+\d{1,2})?'?|HT|H1|H2|Hiệp\s*[12]|Nghỉ giữa hiệp)$", raw_status, re.I))
        or has_stats_tab
    )
    return {
        "is_live": is_live,
        "status_text": raw_status,
        "score": score_clean,
        "league": title_node["val"] if title_node else "",
        "home": home_node["val"] if home_node else "",
        "away": away_node["val"] if away_node else "",
    }


def _parse_live_pair_below_label(nodes, label_text, x_tol=180, dy_max=140):
    lbl = next((n for n in nodes if n["val"] == label_text), None)
    if not lbl:
        return None
    x_min = lbl["x1"] - 30
    x_max = lbl["x2"] + 30
    if x_max - x_min < 120:
        x_min = lbl["cx"] - x_tol
        x_max = lbl["cx"] + x_tol
    cands = [
        n for n in nodes
        if n["val"].isdigit()
        and x_min <= n["cx"] <= x_max
        and 10 <= (n["cy"] - lbl["cy"]) <= dy_max
    ]
    cands.sort(key=lambda x: x["x1"])
    if len(cands) >= 2:
        return [cands[0]["val"], cands[-1]["val"]]
    return None


def parse_live_overview_stats_from_xml(xml_str):
    """Đọc các chỉ số Live trực tiếp từ màn hình Tổng quan (Tấn công, Nguy hiểm, Cầm bóng, Sút, Góc, Thẻ, Sự kiện)."""
    nodes = [n for n in parse_xml_nodes(xml_str, include_system=False) if n["val"] and (n["x2"] > 0 or n["y2"] > 0)]
    if not nodes:
        return {}

    out = {"tracker_stats": {}, "full_stats_info": {}, "events": []}
    att = _parse_live_pair_below_label(nodes, "Tấn công")
    da = _parse_live_pair_below_label(nodes, "Tấn công nguy hiểm")
    poss = _parse_live_pair_below_label(nodes, "Tỷ lệ kiểm soát bóng")
    if att:
        out["tracker_stats"]["Attacks"] = att
    if da:
        out["tracker_stats"]["Dangerous Attacks"] = da
    if poss:
        out["possession_tracker"] = poss

    # Sút trúng khung thành & Sút trượt / Cú sút bị cản phá (số nằm bên trái và bên phải nhãn trung tâm)
    sot_lbl = next((n for n in nodes if n["val"] == "Sút trúng khung thành"), None)
    if sot_lbl:
        same_y = [
            n for n in nodes
            if n["val"].isdigit()
            and abs(n["cy"] - sot_lbl["cy"]) <= 48
            and (n["x2"] <= sot_lbl["x1"] + 20 or n["x1"] >= sot_lbl["x2"] - 20)
        ]
        left_n = [n for n in same_y if n["cx"] < sot_lbl["cx"]]
        right_n = [n for n in same_y if n["cx"] > sot_lbl["cx"]]
        if left_n and right_n:
            h_sot = max(left_n, key=lambda x: x["x1"])["val"]
            a_sot = min(right_n, key=lambda x: x["x1"])["val"]
            out["tracker_stats"]["Shots on target"] = [h_sot, a_sot]

    soff_lbl = next((n for n in nodes if "Sút trượt" in n["val"]), None)
    if soff_lbl:
        # Trên hàng dưới gồm 9 số: Góc(H), Vàng(H), Đỏ(H), Sút trượt(H) | nhãn | Sút trượt(A), Đỏ(A), Vàng(A), Góc(A)
        left_row = sorted(
            [
                n for n in nodes
                if n["val"].isdigit() and abs(n["cy"] - (soff_lbl["cy"] + 25)) <= 50 and n["cx"] < soff_lbl["x1"] + 15
            ],
            key=lambda x: x["x1"],
        )
        right_row = sorted(
            [
                n for n in nodes
                if n["val"].isdigit() and abs(n["cy"] - (soff_lbl["cy"] + 25)) <= 50 and n["cx"] > soff_lbl["x2"] - 15
            ],
            key=lambda x: x["x1"],
        )
        if left_row and right_row:
            out["tracker_stats"]["Shots off target"] = [left_row[-1]["val"], right_row[0]["val"]]
        if len(left_row) >= 4 and len(right_row) >= 4:
            out["corners_tracker"] = [left_row[0]["val"], right_row[-1]["val"]]
            out["yellow_cards"] = [left_row[1]["val"], right_row[-2]["val"]]
            out["red_cards"] = [left_row[2]["val"], right_row[-3]["val"]]

    # Sự kiện chính (nằm dưới chữ 'Sự kiện')
    texts = parse_xml_texts(xml_str)
    ev_slice = _slice_between(texts, ["Sự kiện"], ["Thành tích", "Bảng xếp hạng", "Chấn thương"])
    ev_clean = [t for t in ev_slice if t not in ("BT", "Thêm", "Odds details", "-")]
    events = []
    cur = []
    for tok in ev_clean:
        if re.match(r"^\d{1,3}(?:\+\d{1,2})?[’']$", tok):
            if cur:
                events.append(" ".join(cur))
            cur = [tok]
        elif cur:
            cur.append(tok)
            if len(cur) >= 3:
                events.append(" ".join(cur))
                cur = []
    if cur:
        events.append(" ".join(cur))
    out["events"] = events[:8]
    return out


def parse_live_thong_ke_from_xml(xml_str):
    """Đọc bảng Thống kê chi tiết (Trận đấu hoặc Hiệp 1) trong tab Thống kê của app AiScore."""
    nodes = [n for n in parse_xml_nodes(xml_str, include_system=False) if n["val"] and (n["x2"] > 0 or n["y2"] > 0)]
    if not nodes:
        return {}

    label_map = {
        "Tỷ lệ kiểm soát bóng": "Possession",
        "Tổng số cú sút": "Total Shots",
        "Sút trượt khung thành": "Shots off target",
        "Sút trúng khung thành": "Shots on target",
        "Tổng số cú sút bị cản phá": "Blocked Shots",
        "Phạt góc": "Corner Kicks",
        "Việt vị": "Offsides",
        "Thẻ vàng": "Yellow Cards",
        "Thẻ đỏ": "Red Cards",
    }

    stats = {}
    val_re = re.compile(r"^\d{1,3}%?$")
    for vi_lbl, en_key in label_map.items():
        lbl_node = next((n for n in nodes if n["val"] == vi_lbl), None)
        if not lbl_node:
            continue
        if en_key == "Possession":
            cands = sorted(
                [
                    n for n in nodes
                    if val_re.match(n["val"]) and 20 <= (n["cy"] - lbl_node["cy"]) <= 125
                ],
                key=lambda x: x["x1"],
            )
            if len(cands) >= 2:
                stats[en_key] = [cands[0]["val"], cands[-1]["val"]]
        else:
            # Nhãn Sút trúng/trượt đôi khi nằm hơi cao hơn số ~35px
            cands = sorted(
                [
                    n for n in nodes
                    if val_re.match(n["val"])
                    and -70 <= (n["cy"] - lbl_node["cy"]) <= 50
                    and (n["cx"] < lbl_node["cx"] - 100 or n["cx"] > lbl_node["cx"] + 100)
                ],
                key=lambda x: x["x1"],
            )
            if len(cands) >= 2:
                stats[en_key] = [cands[0]["val"], cands[-1]["val"]]
    return stats


def _extract_live_detail_from_xml(match_meta, xml_by_stage, texts_by_stage=None):
    """Tổng hợp dict chuẩn `aiscore_live_detail` từ XML LDPlayer (nếu trận đang Live)."""
    xml04 = xml_by_stage.get("04_tong_quan_top", "")
    xml06b = xml_by_stage.get("06b_thong_ke", "")
    xml06c = xml_by_stage.get("06c_thong_ke_h1", "")

    header = {}
    for x in (xml04, xml06b, xml_by_stage.get("01_ty_le_1x2", "")):
        h = parse_live_header_from_xml(x)
        if h.get("is_live") or h.get("score") or h.get("status_text"):
            header = h
            break

    is_live = bool(
        match_meta.get("is_live")
        or header.get("is_live")
        or xml06b
        or ("Tấn công nguy hiểm" in (texts_by_stage or {}).get("04_tong_quan_top", []))
    )
    if not is_live:
        return None

    ov_stats = parse_live_overview_stats_from_xml(xml04) if xml04 else {"tracker_stats": {}, "full_stats_info": {}, "events": []}
    full_stats = parse_live_thong_ke_from_xml(xml06b) if xml06b else {}
    h1_stats = parse_live_thong_ke_from_xml(xml06c) if xml06c else {}

    def get_t(k):
        if texts_by_stage and k in texts_by_stage:
            return [t for t in texts_by_stage[k] if not _is_system_noise_text(t)]
        return parse_xml_texts(xml_by_stage.get(k, ""))

    t01 = get_t("01_ty_le_1x2")
    t02 = get_t("02_keo_chau_a")
    t03 = get_t("03_tong_ban_thang")
    t03b = get_t("03b_tong_keo_phat_goc")

    # Điền các kèo theo dạng [mo, pre, live] khớp _get_row(arr, idx) trong parse_live_detail_item
    def _wrap_market_rows(text_str):
        return ["", text_str, text_str] if text_str else []

    status_text = header.get("status_text") or match_meta.get("live_status") or match_meta.get("time_status") or ""
    score = header.get("score") or match_meta.get("live_score") or ""
    league = header.get("league") or match_meta.get("league") or _parse_league_from_texts(t01 or get_t("04_tong_quan_top"), match_meta)
    home = match_meta.get("home") or header.get("home") or ""
    away = match_meta.get("away") or header.get("away") or ""

    # Nếu chưa có tổng góc từ Thống kê nhưng đã có trên Tổng quan -> gán vào corners_tracker & full_stats
    corners_tr = ov_stats.get("corners_tracker") or full_stats.get("Corner Kicks") or []
    poss_tr = full_stats.get("Possession") or ov_stats.get("possession_tracker") or []
    yc = full_stats.get("Yellow Cards") or ov_stats.get("yellow_cards") or []
    rc = full_stats.get("Red Cards") or ov_stats.get("red_cards") or []

    odds_corner = _extract_corner_odds_for_live_detail(t03b)
    odds_asia_str = _parse_ah_from_texts(t02, is_live=True)
    odds_bs_str = _parse_ou_from_texts(t03, is_live=True)
    odds_eu_str = _parse_1x2_from_texts(t01, is_live=True)

    return {
        "source_type": "aiscore_live_detail",
        "href": f"ldplayer://{home}_vs_{away}".replace(" ", "_"),
        "league": league,
        "home": home,
        "away": away,
        "score": score,
        "status_text": status_text,
        "ht_text": "",
        "corners_tracker": corners_tr,
        "yellow_cards": yc,
        "red_cards": rc,
        "possession_tracker": poss_tr,
        "tracker_stats": ov_stats.get("tracker_stats") or {},
        "full_stats_info": full_stats,
        "h1_stats_info": h1_stats,
        "odds_eu": _wrap_market_rows(odds_eu_str),
        "odds_asia": _wrap_market_rows(odds_asia_str),
        "odds_bs": _wrap_market_rows(odds_bs_str),
        "odds_corner": odds_corner,
        "events": ov_stats.get("events") or [],
    }


def _slice_between(texts, start_markers, end_markers):
    start_idx = -1
    for i, t in enumerate(texts):
        if any(m.lower() in t.lower() for m in start_markers):
            start_idx = i + 1
            break
    if start_idx < 0:
        return []
    end_idx = len(texts)
    for j in range(start_idx, len(texts)):
        if any(m.lower() == texts[j].lower() or (len(m) >= 6 and m.lower() in texts[j].lower()) for m in end_markers):
            end_idx = j
            break
    return texts[start_idx:end_idx]


def _parse_overview_sections(texts_top, texts_bot):
    """Bóc tách Thành tích 5T, BXH Mini, Chấn thương & treo giò, Sân & Thời tiết từ tab Tổng quan."""
    combined = texts_top if len(texts_top) >= len(texts_bot) else texts_bot
    # 1. Thành tích 5T
    tt_src = texts_top if "Thành tích" in texts_top else texts_bot
    tt_slice = _slice_between(tt_src, ["Thành tích"], ["Bảng xếp hạng", "Chấn thương", "Thông tin trận đấu"])
    if not tt_slice and texts_bot:
        # Chế độ nhanh chỉ chụp 05_tong_quan_chan_thuong (không chụp 04_tong_quan_top)
        if "BT" in texts_bot and "Số điểm thua" in texts_bot:
            idx_bt = texts_bot.index("BT")
            tt_slice = texts_bot[max(0, idx_bt - 10):]
            if "Bảng xếp hạng" in tt_slice:
                tt_slice = tt_slice[:tt_slice.index("Bảng xếp hạng")]
    tt_parts = []
    form_letters = [x for x in tt_slice if x in ("W", "D", "L")]
    if len(form_letters) >= 6:
        mid = len(form_letters) // 2
        tt_parts.append(f"Form: {''.join(form_letters[:mid])} vs {''.join(form_letters[mid:])}")
    i = 0
    while i < len(tt_slice):
        tok = tt_slice[i]
        if tok == "BT" and i + 2 < len(tt_slice):
            v1, v2 = tt_slice[i + 1], tt_slice[i + 2]
            if v1.isdigit() and v2.isdigit():
                tt_parts.append(f"BT 5T: {v1} vs {v2}")
                i += 3
                continue
            if "%" in v1 and "%" in v2:
                tt_parts.append(f"Tỷ lệ ghi bàn: {v1} vs {v2}")
                i += 3
                continue
        elif tok == "Số điểm thua" and i + 2 < len(tt_slice):
            tt_parts.append(f"SBT 5T: {tt_slice[i+1]} vs {tt_slice[i+2]}")
            i += 3
            continue
        elif tok == "VS":
            vs_vals = [x for x in tt_slice[i + 1:i + 4] if "%" in x]
            if vs_vals:
                tt_parts.append(f"H2H 5T: {' / '.join(vs_vals)}")
            break
        i += 1
    thanh_tich = " | ".join(tt_parts)

    # 2. BXH Mini
    bxh_src = texts_bot if "Bảng xếp hạng" in texts_bot else combined
    bxh_slice = _slice_between(bxh_src, ["PTS"], ["Chấn thương", "Thông tin trận đấu", "BT", "Phạt đền"])
    bxh_mini = _format_standings_tokens(bxh_slice, max_teams=4)

    # 3. Chấn thương & treo giò
    inj_slice = _slice_between(
        texts_bot,
        ["Chấn thương & treo giò", "Chấn thương hoặc treo giò"],
        ["Thông tin trận đấu", "BT", "Phạt đền"],
    )
    chan_thuong = _format_injuries_tokens(inj_slice)

    # 4. Thông tin trận đấu: Trọng tài (vàng/đỏ), Sân vận động, Thành phố, Nhiệt độ & Thời tiết
    venue_slice = _slice_between(
        texts_bot,
        ["Thông tin trận đấu", "Match info"],
        ["BT", "Phạt đền", "Đá hỏng phạt đền", "Tỷ lệ"],
    )
    venue_skip = {"-", "Thêm", "Odds details", "Đoán ai sẽ thắng?", "Tổng phiếu"}
    venue_clean = [
        x for x in venue_slice
        if x not in venue_skip and not x.startswith("Tổng phiếu") and x != ">"
    ]
    if not venue_clean:
        venue_clean = [
            x for x in texts_bot
            if any(k in x.lower() for k in ("stadium", "stadion", "arena", "sân vận động", "°c", "nắng", "mưa", "mây", "gió", "ẩm"))
        ]
    san_thoi_tiet = " | ".join(venue_clean[:10])
    return thanh_tich, bxh_mini, chan_thuong, san_thoi_tiet


def _format_injuries_tokens(tokens):
    skip = {"Cầu thủ", "Lý do", "Ngày trở lại", "-", "Thêm", "Odds details", "1/01/1970", "01/01/1970"}
    cleaned = [
        t for t in tokens
        if t not in skip
        and not re.match(r"^#\d+$", t)
        and not re.match(r"^\d{1,2}/\d{2}/\d{4}$", t)
    ]
    if not cleaned:
        return ""
    pairs = []
    i = 0
    while i < len(cleaned):
        name = cleaned[i]
        reason = cleaned[i + 1] if i + 1 < len(cleaned) else ""
        if reason:
            pairs.append(f"{name} ({reason})")
            i += 2
        else:
            if name not in ("Off the roster", "Chấn thương", "Treo giò", "Vết thương"):
                pairs.append(name)
            i += 1
    return " | ".join(pairs[:16])


def _parse_injuries_by_team_from_xml(xml_strings, home_name="", away_name=""):
    """Tách chính xác danh sách chấn thương/treo giò theo cột trái (Đội nhà) và cột phải (Đội khách) dựa vào tọa độ XML."""
    header_markers = {
        "chấn thương & treo giò",
        "chấn thương hoặc treo giò",
        "injuries & suspensions",
        "injuries and suspensions",
        "injuries",
        "suspensions",
    }
    stop_markers = {
        "BT", "Phạt đền", "Thông tin trận đấu", "Match info", "Đá hỏng phạt đền",
        "Bảng xếp hạng", "Dự bị", "Substitutes", "Huấn luyện viên", "HLV", "Coach",
    }
    home_list = []
    away_list = []
    seen_home = set()
    seen_away = set()

    for x_str in (xml_strings or []):
        if not x_str:
            continue
        nodes = parse_xml_nodes(x_str, include_system=False)
        if not nodes:
            continue
        max_x = max((n["x2"] for n in nodes), default=540)
        mid_x = max_x / 2.0
        hdr = next((n for n in nodes if n["val"].strip().lower() in header_markers), None)
        if not hdr:
            continue
        y_start = hdr["y2"]
        y_end = min(
            (n["y1"] for n in nodes if n["cy"] > y_start and n["val"].strip() in stop_markers),
            default=999999,
        )
        left_nodes = sorted(
            [n for n in nodes if y_start <= n["cy"] < y_end and n["cx"] < mid_x and n["val"].strip()],
            key=lambda n: (n["cy"], n["x1"]),
        )
        right_nodes = sorted(
            [n for n in nodes if y_start <= n["cy"] < y_end and n["cx"] >= mid_x and n["val"].strip()],
            key=lambda n: (n["cy"], n["x1"]),
        )
        for tgt_list, tgt_seen, col_nodes in (
            (home_list, seen_home, left_nodes),
            (away_list, seen_away, right_nodes),
        ):
            formatted = _format_injuries_tokens([n["val"].strip() for n in col_nodes])
            if not formatted:
                continue
            for item in [s.strip() for s in formatted.split(" | ") if s.strip()]:
                k = item.lower()
                if k not in tgt_seen:
                    tgt_seen.add(k)
                    tgt_list.append(item)

    if not home_list and not away_list:
        return ""
    h_lbl = (home_name or "").strip() or "Đội nhà"
    a_lbl = (away_name or "").strip() or "Đội khách"
    h_txt = ", ".join(home_list) if home_list else "Không"
    a_txt = ", ".join(away_list) if away_list else "Không"
    return f"{h_lbl} ({len(home_list)}): {h_txt} || {a_lbl} ({len(away_list)}): {a_txt}"


def _parse_lineups_summary(texts_list):
    """Bóc tách đội hình ra sân, sơ đồ & điểm cầu thủ nổi bật từ tab Đội hình (06_doi_hinh + 06b_doi_hinh_duoi)."""
    skip_words = {
        "Đội hình", "Lineups", "Chấn thương & treo giò", "Chấn thương hoặc treo giò",
        "Dự bị", "Substitutes", "Huấn luyện viên", "HLV", "Coach", "Cầu thủ", "Lý do",
        "Ngày trở lại", "Thêm", "-", "VS", "vs", "Thông tin trận đấu",
    }
    players = []
    seen = set()
    formations = []
    for texts in (texts_list or []):
        for tok in texts:
            s = str(tok or "").strip()
            if not s or s in skip_words:
                continue
            if re.match(r"^\d-\d(?:-\d){1,2}$", s) and s not in formations:
                formations.append(s)
                continue
            if re.match(r"^(?:#\d+|\d{1,2}|\d[.,]\d|1/01/1970|01/01/1970)$", s):
                continue
            if any(k in s.lower() for k in ("tỷ lệ", "odds", "đoán", "tổng quan", "thống kê", "h2h", "trò chuyện", "feeds")):
                continue
            if len(s) >= 3 and re.search(r"[A-Za-zÀ-ỹ]", s) and not s.isdigit():
                key = s.lower()
                if key not in seen:
                    seen.add(key)
                    players.append(s)
    parts = []
    if formations:
        parts.append("Sơ đồ: " + " vs ".join(formations[:2]))
    if players:
        parts.append("Cầu thủ: " + ", ".join(players[:22]))
    return " | ".join(parts)


_SINGLE_TEAM_TAG = "[riêng từng đội, KHÔNG phải tổng 2 đội]"


def _tag_single_team_trend_text(raw_text):
    """Gắn nhãn rõ '[riêng từng đội, KHÔNG phải tổng 2 đội]' (idempotent) cho các dòng Trên/Dưới bàn, thẻ, phạt góc trong Xu hướng 10T AiScore."""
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
                p = f"{left.strip()} {_SINGLE_TEAM_TAG}: {right.strip()}"
            else:
                p = f"{p} {_SINGLE_TEAM_TAG}"
        parts.append(p)
    return " | ".join(parts)


def _parse_trends_from_texts(texts_list):
    """Bóc tách Xu hướng 10 trận (T-H-B, BT, SBT, Cầm bóng, Sút/trận, Chuỗi, BTTS, Trên/Dưới bàn, Góc, Thẻ).
    Giữ lại các dòng 'Trên/Dưới X bàn / phạt góc / thẻ' nhưng gắn nhãn '[riêng từng đội, KHÔNG phải tổng 2 đội]' để AI hiểu đúng bản chất dữ liệu.
    """
    best_slice = []
    for texts in texts_list:
        sl = _slice_between(
            texts,
            ["Xu hướng"],
            ["Dấu chấm hiển thị", "Lịch sử đối kháng"],
        )
        if len(sl) > len(best_slice):
            best_slice = sl
    if not best_slice:
        # Dự phòng khi danh sách text ngắn (hoặc đã cuộn qua tiêu đề 'Xu hướng')
        joined_all = " | ".join(_norm_num(t) for texts in texts_list for t in texts)
        goc_fb = re.findall(r"(?:Dưới|Trên)\s*[\d.]+\s*phạt góc[^|]*", joined_all, re.I)
        the_fb = re.findall(r"(?:Dưới|Trên)\s*[\d.]+\s*thẻ[^|]*", joined_all, re.I)
        return "", _tag_single_team_trend_text(" | ".join(goc_fb[:2])), _tag_single_team_trend_text(" | ".join(the_fb[:2]))

    metric_prefixes = (
        "T-H-B", "Bàn thắng ghi", "Bàn thua", "Kiểm soát bóng", "Sút (trận)", "Số cú sút",
        "Chuỗi thắng", "Chuỗi bất bại", "Trên ", "Dưới ", "Cả hai đội ghi bàn",
    )

    def _is_metric_label(tok):
        return any(tok.startswith(p) for p in metric_prefixes)

    skip = {"10 trận gần nhất", "Unchecked", "Checked", "Giải đấu này"}
    filtered = [t for t in best_slice if t not in skip]

    summary_parts = []
    goc_parts = []
    the_parts = []
    i = 0
    while i < len(filtered):
        tok = filtered[i]
        if _is_metric_label(tok):
            vals = []
            j = i + 1
            while j < len(filtered) and not _is_metric_label(filtered[j]) and len(vals) < 2:
                vals.append(_norm_num(filtered[j]))
                j += 1
            val_str = " vs ".join(vals) if vals else "-"
            norm_lbl = _norm_num(tok)
            if "phạt góc" in norm_lbl.lower():
                goc_parts.append(f"{norm_lbl} {_SINGLE_TEAM_TAG}: {val_str}")
            elif "thẻ" in norm_lbl.lower():
                the_parts.append(f"{norm_lbl} {_SINGLE_TEAM_TAG}: {val_str}")
            elif re.search(r"^(?:trên|dưới)\s*\d+(?:[.,]\d+)?\s*bàn", norm_lbl, re.I):
                summary_parts.append(f"{norm_lbl} {_SINGLE_TEAM_TAG}: {val_str}")
            else:
                short_lbl = (
                    norm_lbl
                    .replace("Kiểm soát bóng (mỗi trận)", "Cầm bóng")
                    .replace("Kiểm soát bóng (trận)", "Cầm bóng")
                    .replace("Số cú sút (mỗi trận)", "Sút/trận")
                    .replace("Sút (trận)", "Sút/trận")
                    .replace("Bàn thắng ghi được", "BT")
                    .replace("Bàn thắng ghi", "BT")
                    .replace("Bàn thua", "SBT")
                    .replace("Cả hai đội ghi bàn", "BTTS")
                )
                summary_parts.append(f"{short_lbl}: {val_str}")
            i = j
        else:
            i += 1
    return " | ".join(summary_parts), " | ".join(goc_parts), " | ".join(the_parts)


def _parse_rest_days_from_xml(xml_str, fallback_texts, team_label):
    nodes = parse_xml_nodes(xml_str, include_system=False) if xml_str else []
    left_t = next((n["val"] for n in nodes if n["rid"].endswith(":id/tv_left_time") and n["val"]), "")
    right_t = next((n["val"] for n in nodes if n["rid"].endswith(":id/tv_right_time") and n["val"]), "")
    left_d = next((n["val"] for n in nodes if n["rid"].endswith(":id/tv_left_title_bottom") and n["val"]), "")
    right_d = next((n["val"] for n in nodes if n["rid"].endswith(":id/tv_right_title_bottom") and n["val"]), "")
    if left_t or right_t:
        p1 = f"trước {left_t}" + (f" ({left_d})" if left_d else "") if left_t else ""
        p2 = f"kế tiếp {right_t}" + (f" ({right_d})" if right_d else "") if right_t else ""
        joined = " / ".join([p for p in (p1, p2) if p])
        return f"{team_label}: {joined}" if team_label else joined

    # Fallback theo text slice
    sl = _slice_between(fallback_texts, ["Trận trước"], ["Gần đây"])
    day_matches = [t for t in sl if re.search(r"\d+\s*(?:ngày|giờ)", t)]
    if day_matches:
        if len(day_matches) >= 2:
            return f"{team_label}: trước {day_matches[0]} / kế tiếp {day_matches[1]}"
        return f"{team_label}: {day_matches[0]}"
    return ""


def _parse_recent_section_summary(xml_str, fallback_texts, header_markers):
    """Tóm tắt khối 'Lịch sử đối kháng' hoặc 'Gần đây' (W/D/L, TB bàn/trận và tỷ số các trận)."""
    nodes = parse_xml_nodes(xml_str, include_system=False) if xml_str else []
    parts = []
    w_v = next((n["val"] for n in nodes if n["rid"].endswith(":id/tv_item_h2h_title_home_value") and n["val"]), "")
    d_v = next((n["val"] for n in nodes if n["rid"].endswith(":id/tv_item_h2h_title_draw_value") and n["val"]), "")
    l_v = next((n["val"] for n in nodes if n["rid"].endswith(":id/tv_item_h2h_title_away_value") and n["val"]), "")
    pg_v = next((n["val"] for n in nodes if n["rid"].endswith(":id/tv_item_h2h_title_per_goal") and n["val"]), "")
    if w_v or d_v or l_v:
        parts.append(f"T:{w_v or 'x0'} H:{d_v or 'x0'} B:{l_v or 'x0'}")
    if pg_v:
        parts.append(_norm_num(pg_v))

    match_rows = _extract_h2h_match_rows_from_xml(xml_str) if xml_str else []
    for mr in match_rows[:5]:
        if mr["hs"] is not None and mr["as"] is not None:
            extra = []
            if mr["line_h"]:
                extra.append(f"AH:{mr['line_h']}")
            if mr["ou_line"]:
                extra.append(f"OU:{mr['ou_line']}")
            suf = f" [{', '.join(extra)}]" if extra else ""
            parts.append(f"{mr['home']} {mr['hs']}-{mr['as']} {mr['away']}{suf}")

    if parts:
        return " | ".join(parts)

    # Fallback từ text list (khi parse offline raw_xml_texts.json)
    sl = _slice_between(fallback_texts, header_markers, ["Knockout Phase"])
    if not sl:
        return ""
    x_counts = [t for t in sl[:10] if re.match(r"^x\d+$", t)]
    per_goal = [t for t in sl[:12] if "/trận" in t]
    out = []
    if x_counts:
        out.append("T-H-B: " + "/".join(x_counts[:3]))
    if per_goal:
        out.append(_norm_num(per_goal[0]))
    # Đọc các dòng trận đã kết thúc (có chữ 'Hết giờ')
    for idx, t in enumerate(sl):
        if t == "Hết giờ" and idx >= 2 and idx + 2 < len(sl):
            chunk = " ".join(sl[max(0, idx - 3):min(len(sl), idx + 4)])
            out.append(chunk)
    return " | ".join(out[:6])


def _format_standings_tokens(tokens, focus_teams=None, max_teams=8):
    """Định dạng danh sách token sau dòng header '# Đội P T H B BT ± PTS' thành chuỗi BXH gọn đẹp."""
    if not tokens:
        return ""
    rows = []
    i = 0
    n = len(tokens)
    while i < n:
        if tokens[i].isdigit() and 1 <= int(tokens[i]) <= 40 and i + 1 < n and re.search(r"[A-Za-zÀ-ỹ]", tokens[i + 1]):
            rank = tokens[i]
            team = tokens[i + 1]
            j = i + 2
            stats = []
            while j < n and len(stats) < 7:
                tok = tokens[j]
                is_next_team = (
                    tok.isdigit()
                    and 1 <= int(tok) <= 40
                    and j + 1 < n
                    and re.search(r"[A-Za-zÀ-ỹ]", tokens[j + 1])
                    and "points deducted" not in tokens[j + 1].lower()
                    and len(stats) >= 4
                    and (int(tok) == int(rank) + 1 or len(stats) >= 6)
                )
                if is_next_team:
                    break
                if re.match(r"^[+-]?\d+(?:-\d+)?$", tok):
                    stats.append(tok)
                    j += 1
                else:
                    break
            if len(stats) >= 4:
                rows.append((rank, team, stats))
                i = j
                continue
        i += 1

    if not rows:
        return ""

    focus_low = [t.lower() for t in (focus_teams or []) if t]
    selected = []
    used = set()
    # Ưu tiên đưa 2 đội đang thi đấu lên đầu
    for idx, r in enumerate(rows):
        t_low = r[1].lower()
        if any(f in t_low or t_low in f for f in focus_low):
            selected.append(r)
            used.add(idx)
    for idx, r in enumerate(rows):
        if len(selected) >= max_teams:
            break
        if idx not in used:
            selected.append(r)
            used.add(idx)

    formatted = []
    for rank, team, st in selected:
        if len(st) >= 7:
            formatted.append(f"#{rank} {team} ({st[0]}T {st[1]}-{st[2]}-{st[3]} BT:{st[4]} HS:{st[5]} {st[6]}đ)")
        else:
            formatted.append(f"#{rank} {team} ({' '.join(st[:-1])} {st[-1]}đ)")
    return " | ".join(formatted)


def extract_from_xml_dumps(match_meta, xml_by_stage, screenshot_paths, texts_by_stage=None):
    """Trích xuất có cấu trúc, hoàn toàn sạch nhiễu từ XML Android (không cần Gemini API key)."""
    now_vn = _now_vn("%Y-%m-%d %H:%M")
    home = match_meta.get("home", "")
    away = match_meta.get("away", "")

    def get_texts(stage_key):
        if texts_by_stage and stage_key in texts_by_stage:
            return [t for t in texts_by_stage[stage_key] if not _is_system_noise_text(t)]
        return parse_xml_texts(xml_by_stage.get(stage_key, ""))

    t01 = get_texts("01_ty_le_1x2")
    t02 = get_texts("02_keo_chau_a")
    t03 = get_texts("03_tong_ban_thang")
    t03b = get_texts("03b_tong_keo_phat_goc")
    t04 = get_texts("04_tong_quan_top")
    t05 = get_texts("05_tong_quan_chan_thuong")
    t05b = get_texts("05b_tong_quan_thoi_tiet")
    t06 = get_texts("06_doi_hinh")
    t06b = get_texts("06b_doi_hinh_duoi")
    t07 = get_texts("07_h2h_xu_huong")
    t07b = get_texts("07b_h2h_xu_huong_duoi")
    t07c = get_texts("07c_h2h_xu_huong_them")
    t08 = get_texts("08_h2h_lich_su_1x2")
    t09 = get_texts("09_h2h_lich_su_keo")
    t10 = get_texts("10_doi_nha_lich_ngay")
    t11 = get_texts("11_doi_nha_gan_day_keo")
    t12 = get_texts("12_doi_nha_san_nha_giai_keo")
    t13 = get_texts("13_doi_khach_lich_ngay")
    t14 = get_texts("14_doi_khach_gan_day_keo")
    t15 = get_texts("15_doi_khach_san_khach_giai_keo")
    t16 = get_texts("16_bang_xep_hang") or get_texts("14_bang_xep_hang")

    live_detail = _extract_live_detail_from_xml(match_meta, xml_by_stage, texts_by_stage=texts_by_stage)
    is_live = bool(live_detail)

    league = _parse_league_from_texts(t01 or t02 or t04, match_meta=match_meta)
    if live_detail and live_detail.get("league") and not league:
        league = live_detail["league"]
    ty_le_1x2 = _parse_1x2_from_texts(t01, is_live=is_live)
    keo_chau_a = _parse_ah_from_texts(t02, is_live=is_live)
    keo_tai_xiu = _parse_ou_from_texts(t03, is_live=is_live)
    keo_goc_live = _parse_ou_from_texts(t03b, is_live=is_live)

    phut_live = ""
    ty_so_live = ""
    dien_bien_live = ""
    if live_detail:
        phut_live = str(live_detail.get("status_text") or "")
        ty_so_live = str(live_detail.get("score") or "")
        fsi = live_detail.get("full_stats_info") or {}
        ts = live_detail.get("tracker_stats") or {}
        h1s = live_detail.get("h1_stats_info") or {}
        parts_live = []
        cor = fsi.get("Corner Kicks") or live_detail.get("corners_tracker")
        if cor:
            h1_cor = h1s.get("Corner Kicks")
            h1_txt = f" (H1:{h1_cor[0]}-{h1_cor[1]})" if h1_cor else ""
            parts_live.append(f"Góc: {cor[0]}-{cor[1]}{h1_txt}")
        if ts.get("Attacks"):
            parts_live.append(f"TC: {ts['Attacks'][0]}-{ts['Attacks'][1]}")
        if ts.get("Dangerous Attacks"):
            parts_live.append(f"NH: {ts['Dangerous Attacks'][0]}-{ts['Dangerous Attacks'][1]}")
        poss = fsi.get("Possession") or live_detail.get("possession_tracker")
        if poss:
            parts_live.append(f"Bóng: {str(poss[0]).rstrip('%')}%-{str(poss[1]).rstrip('%')}%")
        tot_sh = fsi.get("Total Shots")
        sot = fsi.get("Shots on target") or ts.get("Shots on target")
        soff = fsi.get("Shots off target") or ts.get("Shots off target")
        blk = fsi.get("Blocked Shots")
        if tot_sh and len(tot_sh) >= 2:
            sot_s = f" (Trúng {sot[0]}-{sot[1]})" if (sot and len(sot) >= 2) else ""
            blk_s = f" (Chặn {blk[0]}-{blk[1]})" if (blk and len(blk) >= 2) else ""
            parts_live.append(f"Sút: {tot_sh[0]}-{tot_sh[1]}{sot_s}{blk_s}")
        elif (sot and len(sot) >= 2) or (soff and len(soff) >= 2):
            sot_t = f"{sot[0]}-{sot[1]}" if (sot and len(sot) >= 2) else "?"
            soff_t = f"{soff[0]}-{soff[1]}" if (soff and len(soff) >= 2) else "?"
            parts_live.append(f"Sút trúng: {sot_t} | Trượt: {soff_t}")
        yc = fsi.get("Yellow Cards") or live_detail.get("yellow_cards")
        rc = fsi.get("Red Cards") or live_detail.get("red_cards")
        if (yc and len(yc) >= 2) or (rc and len(rc) >= 2):
            yc_t = f"{yc[0]}-{yc[1]}" if (yc and len(yc) >= 2) else "0-0"
            rc_t = f"{rc[0]}-{rc[1]}" if (rc and len(rc) >= 2) else "0-0"
            parts_live.append(f"Thẻ V/Đ: {yc_t}/{rc_t}")
        if live_detail.get("events"):
            parts_live.append("Sự kiện: " + "; ".join(live_detail["events"][:3]))
        dien_bien_live = " | ".join(parts_live)

    t05_merged = list(t05) + [x for x in t05b if x not in t05]
    thanh_tich_5t, bxh_mini, chan_thuong, san_thoi_tiet = _parse_overview_sections(t04, t05_merged)
    inj_by_team = _parse_injuries_by_team_from_xml(
        [xml_by_stage.get(k, "") for k in ("05_tong_quan_chan_thuong", "05b_tong_quan_thoi_tiet", "06_doi_hinh", "06b_doi_hinh_duoi")],
        home_name=match_meta.get("home", ""),
        away_name=match_meta.get("away", ""),
    )
    if inj_by_team:
        chan_thuong = inj_by_team
    elif not chan_thuong and t06:
        inj_06 = _slice_between(t06, ["Chấn thương & treo giò", "Chấn thương hoặc treo giò"], ["BT", "Phạt đền", "Thông tin trận đấu"])
        chan_thuong = _format_injuries_tokens(inj_06)
    if not chan_thuong:
        chan_thuong = "Không có thông tin chấn thương"
    lineup_summary = _parse_lineups_summary([t06, t06b])

    # Lọc bỏ đồng hồ đếm ngược (VD: 00:40:14) lẫn vào San_Thoi_Tiet
    if san_thoi_tiet:
        san_parts = [
            sp.strip() for sp in str(san_thoi_tiet).split("|")
            if sp.strip() and not re.match(r"^\d{2}:\d{2}:\d{2}$", sp.strip())
        ]
        san_thoi_tiet = " | ".join(san_parts)

    # Giai đoạn ghi bàn (bỏ chuỗi placeholder vô nghĩa để không tốn token nhiễu cho AI)
    gd_slice = _slice_between(t07 or t07b, ["Giai đoạn ghi điểm"], ["Xu hướng"])
    season_str = next((x.strip("()") for x in gd_slice if re.search(r"20\d{2}", x)), "")
    giai_doan_ghi_ban = f"Biểu đồ giai đoạn ghi bàn ({season_str})" if season_str else ""

    # Xu hướng 10 trận + Góc + Thẻ (lấy từ chặng có đầy đủ dữ liệu nhất: 07c/07b/08/09/07)
    xu_huong_10t, xu_huong_goc, xu_huong_the = _parse_trends_from_texts([t07c, t07b, t08, t09, t07])

    # H2H & Thắng/Thua kèo Châu Á + Tài Xỉu
    h2h_xml = xml_by_stage.get("09_h2h_lich_su_keo", "") or xml_by_stage.get("08_h2h_lich_su_1x2", "")
    home_keo_xml = xml_by_stage.get("11_doi_nha_gan_day_keo", "") or xml_by_stage.get("12_doi_nha_san_nha_giai_keo", "")
    home_filter_xml = xml_by_stage.get("12_doi_nha_san_nha_giai_keo", "") or home_keo_xml
    away_keo_xml = xml_by_stage.get("14_doi_khach_gan_day_keo", "") or xml_by_stage.get("15_doi_khach_san_khach_giai_keo", "")
    away_filter_xml = xml_by_stage.get("15_doi_khach_san_khach_giai_keo", "") or away_keo_xml

    h2h_ah, h2h_ou = summarize_odds_outcomes_from_xml(h2h_xml, home)
    home_ah, home_ou = summarize_odds_outcomes_from_xml(home_keo_xml, home)
    if not home_ah and home_filter_xml != home_keo_xml:
        home_ah, home_ou = summarize_odds_outcomes_from_xml(home_filter_xml, home)
    away_ah, away_ou = summarize_odds_outcomes_from_xml(away_keo_xml, away)
    if not away_ah and away_filter_xml != away_keo_xml:
        away_ah, away_ou = summarize_odds_outcomes_from_xml(away_filter_xml, away)

    h2h_summary = _parse_recent_section_summary(h2h_xml, t09 or t08, ["Lịch sử đối kháng"])
    home_recent_summary = _parse_recent_section_summary(home_filter_xml, t12 or t11 or t10, ["Gần đây"])
    away_recent_summary = _parse_recent_section_summary(away_filter_xml, t15 or t14 or t13, ["Gần đây"])

    # Mật độ ngày nghỉ (hoạt động cả chế độ Nhanh lẫn Đầy đủ)
    rest_home = _parse_rest_days_from_xml(
        xml_by_stage.get("10_doi_nha_lich_ngay", "") or xml_by_stage.get("11_doi_nha_gan_day_keo", ""),
        t10 or t11,
        home or "Đội nhà",
    )
    rest_away = _parse_rest_days_from_xml(
        xml_by_stage.get("13_doi_khach_lich_ngay", "") or xml_by_stage.get("14_doi_khach_gan_day_keo", ""),
        t13 or t14,
        away or "Đội khách",
    )
    mat_do_nghi = " | ".join([x for x in (rest_home, rest_away) if x])

    # Bảng xếp hạng đầy đủ
    bxh_slice = _slice_between(t16, ["PTS"], ["Knockout Phase"])
    du_lieu_bxh = _format_standings_tokens(bxh_slice, focus_teams=[home, away], max_teams=8)

    row = {k: "" for k in LDPLAYER_COLUMNS}
    row.update({
        "Thoi_Gian_Quet_VN": now_vn,
        "Trang_Thai_Tran": "Đang diễn ra (LIVE)" if is_live else "Sắp diễn ra",
        "Giai_Dau": league,
        "Tran_Dau": match_meta.get("tran_dau", ""),
        "Gio_Da": match_meta.get("time_status", ""),
        "Phut_Live": phut_live,
        "Ty_So_Live": ty_so_live,
        "Dien_Bien_Live": dien_bien_live,
        "Keo_Goc_Live": keo_goc_live,
        "Ty_Le_1X2": ty_le_1x2,
        "Keo_Chau_A": keo_chau_a,
        "Keo_Tai_Xiu": keo_tai_xiu,
        "Thanh_Tich_5T": thanh_tich_5t,
        "BXH_Mini": bxh_mini,
        "Chan_Thuong_Treo_Gio": chan_thuong,
        "Doi_Hinh": lineup_summary,
        "San_Thoi_Tiet": san_thoi_tiet,
        "Giai_Doan_Ghi_Ban": giai_doan_ghi_ban,
        "Xu_Huong_10T_Tong_Hop": xu_huong_10t,
        "Xu_Huong_Goc_10T": xu_huong_goc,
        "Xu_Huong_The_10T": xu_huong_the,
        "H2H_Doi_Khang": h2h_summary,
        "Thang_Thua_Keo_H2H": h2h_ah,
        "Thang_Thua_Tai_Xiu_H2H": h2h_ou,
        "Mat_Do_Nghi_Nha_Khach": mat_do_nghi,
        "Phong_Do_San_Nha_Giai": home_recent_summary,
        "Thang_Thua_Keo_Nha": home_ah,
        "Thang_Thua_Tai_Xiu_Nha": home_ou,
        "Phong_Do_San_Khach_Giai": away_recent_summary,
        "Thang_Thua_Keo_Khach": away_ah,
        "Thang_Thua_Tai_Xiu_Khach": away_ou,
        "Du_Lieu_BXH": du_lieu_bxh,
        "Tom_Tat_Nhan_Dinh_AI": (
            f"Đội hình: {lineup_summary}" if lineup_summary else "Đã bóc tách chuẩn từ XML AiScore."
        ),
    })
    return row


GEMINI_VISION_MODELS = (
    "gemini-helium",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)
GEMINI_OCR_MODELS = (
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
)
GEMINI_ANALYSIS_FREE_MODELS = (
    "gemini-3.5-flash",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)
GEMINI_PREVIEW_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)
GEMINI_THINKING_LEVEL = ""  # Rỗng = Dynamic Thinking tự động của Google cho các model Free non-lite
GEMINI_HELIUM_THINKING_LEVEL = ""  # Rỗng = Dynamic Thinking tự động của Google cho gemini-helium
GEMINI_FLASH_THINKING_BUDGET = 512
GEMINI_PREDICT_MAX_OUTPUT_TOKENS = 65536
GEMINI_DAILY_FLASH_CALL_CAP = 30
# Trần lượt gemini-3.5-flash theo thứ trong tuần (UTC+7): T2=30, T3-T5=20, T6=30, T7-CN=50
GEMINI_WEEKDAY_FLASH_CAPS = {
    0: 30,  # T2
    1: 20,  # T3
    2: 20,  # T4
    3: 20,  # T5
    4: 30,  # T6
    5: 50,  # T7
    6: 50,  # CN
}
GEMINI_DAILY_BUDGET_FILE = os.path.join(BASE_DIR, "gemini_daily_budget.json")
GEMINI_HELIUM_START_HOUR_VN = 6
GEMINI_HELIUM_END_HOUR_VN = 24


def today_vn_date_str(now_dt=None):
    try:
        dt = now_dt if now_dt is not None else datetime.now(VN_TZ)
        if dt.tzinfo is not None:
            dt = dt.astimezone(VN_TZ)
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d")


def is_helium_active_hours_vn(now_dt=None):
    """Helium chỉ tự động hoạt động từ 06:00 đến 23:59 giờ VN (UTC+7)."""
    try:
        dt = now_dt if now_dt is not None else datetime.now(VN_TZ)
        if dt.tzinfo is not None:
            dt = dt.astimezone(VN_TZ)
        return GEMINI_HELIUM_START_HOUR_VN <= int(dt.hour) < GEMINI_HELIUM_END_HOUR_VN
    except Exception:
        return True


def get_today_flash_call_cap(now_dt=None):
    try:
        from datetime import timezone, timedelta
        dt = now_dt if now_dt is not None else datetime.now(timezone(timedelta(hours=7)))
        return int(GEMINI_WEEKDAY_FLASH_CAPS.get(dt.weekday(), GEMINI_DAILY_FLASH_CALL_CAP))
    except Exception:
        return int(GEMINI_DAILY_FLASH_CALL_CAP)
GEMINI_MONTHLY_LIMIT_USD = 10.0
GEMINI_MONTHLY_DOWNGRADE_USD = 8.0
GEMINI_MONTHLY_HARD_STOP_USD = 9.50
GEMINI_COST_SAFETY_MULTIPLIER = 1.10
GEMINI_SHARED_DIR = "/opt/aiscore/shared"
_GEMINI_MODEL_COOLDOWN = {}
_GEMINI_LOCK = threading.Lock()


def _monthly_budget_file_path():
    if os.path.isdir(GEMINI_SHARED_DIR):
        return os.path.join(GEMINI_SHARED_DIR, "gemini_monthly_budget.json")
    return os.path.join(BASE_DIR, "gemini_monthly_budget.json")


def _current_month_vn_str():
    try:
        from datetime import timezone, timedelta
        return datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m")
    except Exception:
        return datetime.now().strftime("%Y-%m")


def _default_monthly_budget(month_str):
    return {
        "month": month_str,
        "est_usd": 0.0,
        "raw_usd": 0.0,
        "football_calls": 0,
        "ocr_calls": 0,
        "free_calls": 0,
        "trading_calls": 0,
        "prompt_tokens": 0,
        "cached_tokens": 0,
        "output_tokens": 0,
        "thoughts_tokens": 0,
        "alerted_thresholds": [],
        "updated_at": "",
    }


def _open_monthly_lock(path):
    lock_fd = None
    try:
        import fcntl
        lock_path = path + ".lock"
        lock_fd = open(lock_path, "a+")
        try:
            os.chmod(lock_path, 0o666)
        except Exception:
            pass
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX)
    except Exception:
        if lock_fd is not None:
            try:
                lock_fd.close()
            except Exception:
                pass
            lock_fd = None
    return lock_fd


def _close_monthly_lock(lock_fd):
    if lock_fd is None:
        return
    try:
        import fcntl
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        lock_fd.close()
    except Exception:
        pass


def _read_monthly_budget_unlocked(path):
    month = _current_month_vn_str()
    default = _default_monthly_budget(month)
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("month") == month:
                for k, v in default.items():
                    if k not in data:
                        data[k] = v
                return data
    except Exception:
        pass
    return default


def _write_monthly_budget_unlocked(path, data):
    tmp_path = path + f".tmp.{os.getpid()}"
    try:
        parent = os.path.dirname(path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp_path, 0o666)
        except Exception:
            pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


def _compute_guard_mode(est_usd):
    if est_usd >= GEMINI_MONTHLY_HARD_STOP_USD:
        return "hard_stop"
    if est_usd >= GEMINI_MONTHLY_DOWNGRADE_USD:
        return "downgrade_lite"
    return "normal"


def get_monthly_gemini_budget_summary():
    path = _monthly_budget_file_path()
    with _GEMINI_LOCK:
        daily = _load_daily_gemini_budget_locked()
        lock_fd = _open_monthly_lock(path)
        try:
            m = _read_monthly_budget_unlocked(path)
        finally:
            _close_monthly_lock(lock_fd)
    est_usd = float(m.get("est_usd") or 0.0)
    pct = round((est_usd / GEMINI_MONTHLY_LIMIT_USD) * 100.0, 1) if GEMINI_MONTHLY_LIMIT_USD > 0 else 0.0
    fc = int(m.get("football_calls") or 0)
    oc = int(m.get("ocr_calls") or 0)
    tc = int(m.get("trading_calls") or 0)
    return {
        "month": m.get("month") or _current_month_vn_str(),
        "est_usd": round(est_usd, 4),
        "raw_usd": round(float(m.get("raw_usd") or 0.0), 4),
        "limit_usd": GEMINI_MONTHLY_LIMIT_USD,
        "downgrade_usd": GEMINI_MONTHLY_DOWNGRADE_USD,
        "hard_stop_usd": GEMINI_MONTHLY_HARD_STOP_USD,
        "pct": pct,
        "mode": _compute_guard_mode(est_usd),
        "football_calls": fc,
        "ocr_calls": oc,
        "free_calls": int(m.get("free_calls") or 0),
        "trading_calls": tc,
        "total_calls": fc + oc + tc,
        "alerted_thresholds": list(m.get("alerted_thresholds") or []),
        "today_flash_calls": int(daily.get("flash_calls") or 0),
        "today_free_calls": int(daily.get("free_calls") or 0),
        "daily_flash_cap": get_today_flash_call_cap(),
        "has_free_key": bool(resolve_gemini_free_api_key()),
        "masked_free_key": mask_secret(resolve_gemini_free_api_key()),
        "helium_hours_active": bool(is_helium_active_hours_vn()),
        "vn_hour": int(datetime.now(VN_TZ).hour),
        "vn_today": today_vn_date_str(),
        "updated_at": m.get("updated_at") or "",
    }


def get_monthly_gemini_guard_mode():
    return get_monthly_gemini_budget_summary()["mode"]


def _today_vn_str():
    try:
        from datetime import timezone, timedelta
        return datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d")


def _load_daily_gemini_budget_locked():
    today = _today_vn_str()
    default = {
        "date": today,
        "flash_calls": 0,
        "lite_calls": 0,
        "ocr_calls": 0,
        "free_calls": 0,
        "prompt_tokens": 0,
        "cached_tokens": 0,
        "output_tokens": 0,
        "thoughts_tokens": 0,
        "est_usd": 0.0,
    }
    try:
        if os.path.exists(GEMINI_DAILY_BUDGET_FILE):
            with open(GEMINI_DAILY_BUDGET_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("date") == today:
                for k, v in default.items():
                    if k not in data:
                        data[k] = v
                return data
    except Exception:
        pass
    return default


def is_daily_flash_cap_reached():
    with _GEMINI_LOCK:
        b = _load_daily_gemini_budget_locked()
        return int(b.get("flash_calls") or 0) >= get_today_flash_call_cap()


def record_gemini_usage(model_name, usage_metadata=None, task="predict", service="football", alert_fn=None, is_free_tier=False):
    m = str(model_name or "").lower()
    p_tok = int(getattr(usage_metadata, "prompt_token_count", 0) or 0) if usage_metadata is not None else 0
    cached_tok = int(getattr(usage_metadata, "cached_content_token_count", 0) or 0) if usage_metadata is not None else 0
    uncached_p_tok = max(0, p_tok - cached_tok)
    c_tok = int(getattr(usage_metadata, "candidates_token_count", 0) or 0) if usage_metadata is not None else 0
    t_tok = int(getattr(usage_metadata, "thoughts_token_count", 0) or 0) if usage_metadata is not None else 0

    if is_free_tier:
        raw_cost = 0.0
        safe_cost = 0.0
    else:
        if "3.1-flash-lite" in m:
            in_rate, cache_rate, out_rate = 0.25, 0.025, 1.50
        elif "lite" in m:
            in_rate, cache_rate, out_rate = 0.30, 0.03, 2.50
        elif "helium" in m or "hydrogen" in m or "3.8-flash" in m or "3.6-flash" in m:
            in_rate, cache_rate, out_rate = 1.50, 0.075, 7.50
        else:
            in_rate, cache_rate, out_rate = 1.50, 0.15, 9.00
        raw_cost = (uncached_p_tok * in_rate + cached_tok * cache_rate + (c_tok + t_tok) * out_rate) / 1_000_000.0
        safe_cost = raw_cost * GEMINI_COST_SAFETY_MULTIPLIER

    with _GEMINI_LOCK:
        b = _load_daily_gemini_budget_locked()
        if is_free_tier:
            b["free_calls"] = int(b.get("free_calls") or 0) + 1
            if str(task or "").lower() == "ocr":
                b["ocr_calls"] = int(b.get("ocr_calls") or 0) + 1
        elif str(task or "").lower() == "ocr":
            b["ocr_calls"] = int(b.get("ocr_calls") or 0) + 1
        elif "lite" not in m:
            b["flash_calls"] = int(b.get("flash_calls") or 0) + 1
        else:
            b["lite_calls"] = int(b.get("lite_calls") or 0) + 1
        if not is_free_tier:
            b["prompt_tokens"] = int(b.get("prompt_tokens") or 0) + p_tok
            b["output_tokens"] = int(b.get("output_tokens") or 0) + c_tok
            b["thoughts_tokens"] = int(b.get("thoughts_tokens") or 0) + t_tok
            b["est_usd"] = round(float(b.get("est_usd") or 0.0) + raw_cost, 6)
        try:
            tmp_path = GEMINI_DAILY_BUDGET_FILE + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(b, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, GEMINI_DAILY_BUDGET_FILE)
        except Exception:
            pass

    # Shared monthly budget across Football + Trading Desk
    newly_crossed = []
    m_path = _monthly_budget_file_path()
    lock_fd = _open_monthly_lock(m_path)
    try:
        mb = _read_monthly_budget_unlocked(m_path)
        if is_free_tier:
            mb["free_calls"] = int(mb.get("free_calls") or 0) + 1
            if str(task or "").lower() == "ocr":
                mb["ocr_calls"] = int(mb.get("ocr_calls") or 0) + 1
        else:
            if str(service or "").lower() == "trading":
                mb["trading_calls"] = int(mb.get("trading_calls") or 0) + 1
            elif str(task or "").lower() == "ocr":
                mb["ocr_calls"] = int(mb.get("ocr_calls") or 0) + 1
            else:
                mb["football_calls"] = int(mb.get("football_calls") or 0) + 1
            mb["prompt_tokens"] = int(mb.get("prompt_tokens") or 0) + p_tok
            mb["cached_tokens"] = int(mb.get("cached_tokens") or 0) + cached_tok
            mb["output_tokens"] = int(mb.get("output_tokens") or 0) + c_tok
            mb["thoughts_tokens"] = int(mb.get("thoughts_tokens") or 0) + t_tok
            mb["raw_usd"] = round(float(mb.get("raw_usd") or 0.0) + raw_cost, 6)
            mb["est_usd"] = round(float(mb.get("est_usd") or 0.0) + safe_cost, 6)
            alerted = [int(x) for x in (mb.get("alerted_thresholds") or [])]
            est_now = float(mb["est_usd"])
            for thr_pct, thr_usd in (
                (50, 5.0),
                (80, GEMINI_MONTHLY_DOWNGRADE_USD),
                (95, GEMINI_MONTHLY_HARD_STOP_USD),
                (100, 10.0),
                (150, 15.0),
                (200, 20.0),
                (300, 30.0),
            ):
                if est_now >= thr_usd and thr_pct not in alerted:
                    alerted.append(thr_pct)
                    newly_crossed.append(thr_pct)
            mb["alerted_thresholds"] = sorted(set(alerted))
        mb["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _write_monthly_budget_unlocked(m_path, mb)
    finally:
        _close_monthly_lock(lock_fd)

    if newly_crossed and callable(alert_fn):
        summary = get_monthly_gemini_budget_summary()
        for thr in newly_crossed:
            try:
                alert_fn(thr, summary)
            except Exception:
                pass
    return dict(b)


def get_daily_gemini_budget_summary():
    with _GEMINI_LOCK:
        return dict(_load_daily_gemini_budget_locked())


def _is_retryable_model_error(err_str):
    low = str(err_str or "").lower()
    return any(tok in low for tok in (
        "404", "not_found", "no longer available",
        "403", "permission_denied", "free tier", "billing", "not supported",
        "400", "invalid_argument",
        "429", "resource_exhausted", "quota", "rate-limit", "rate limit",
        "500", "502", "503", "504", "internal", "deadline_exceeded",
        "timeout", "timed out", "unavailable", "high demand", "overloaded",
    ))


def _cooldown_seconds_for_error(err_str):
    low = str(err_str or "").lower()
    if "404" in low or "not_found" in low or "no longer available" in low:
        return 86400
    if "403" in low or "permission_denied" in low or "free tier" in low or "billing" in low:
        return 3600
    if "429" in low or "resource_exhausted" in low or "quota" in low or "rate-limit" in low or "rate limit" in low:
        m = re.search(r"retryDelay['\"]?\s*:\s*['\"]?(\d+)", str(err_str))
        if m:
            return max(120, min(3600, int(m.group(1))))
        return 900
    if "400" in low or "invalid_argument" in low:
        return 300
    return 60


def _short_gemini_err(err_str):
    s = str(err_str or "")
    if "429" in s or "RESOURCE_EXHAUSTED" in s:
        return "Hết hạn mức miễn phí tạm thời (429 Free Tier)"
    if "503" in s or "UNAVAILABLE" in s:
        return "Máy chủ Gemini đang quá tải tạm thời (503)"
    if "404" in s or "NOT_FOUND" in s:
        return "Model không khả dụng (404)"
    return s.splitlines()[0][:120]


def extract_with_gemini_vision(screenshot_paths, match_meta=None, api_key=""):
    """Dùng Gemini Vision (google.genai) đọc bộ ảnh AiScore; ưu tiên Free Tier key, fallback Paid Lite khi lỗi tạm thời."""
    guard_mode = get_monthly_gemini_guard_mode()
    free_key = resolve_gemini_free_api_key()
    paid_key = resolve_gemini_api_key(api_key)
    attempts = []
    if free_key:
        for m in GEMINI_OCR_MODELS:
            attempts.append((free_key, True, m))
    elif paid_key and guard_mode != "hard_stop":
        for m in GEMINI_OCR_MODELS:
            attempts.append((paid_key, False, m))
    if not attempts:
        if guard_mode == "hard_stop":
            raise RuntimeError("Đã chạm trần tín dụng Gemini $9.50/$10.00 tháng này — tạm khóa OCR đến ngày 01 tháng sau.")
        raise RuntimeError("Chưa cấu hình Gemini API Key cho OCR.")
    if not screenshot_paths:
        raise RuntimeError("Không có ảnh chụp nào để phân tích.")

    from google import genai
    from google.genai import types
    from PIL import Image

    clients_by_key = {}
    prompt = (
        "Bạn là chuyên gia phân tích dữ liệu bóng đá từ ảnh chụp app AiScore (tiếng Việt). "
        "Hãy đọc TẤT CẢ các ảnh của trận đấu này và trả về DUY NHẤT 1 JSON object có đúng các key sau "
        "(nếu ảnh không có thông tin nào thì để chuỗi rỗng \"\", viết súc tích, giữ nguyên số liệu chính xác):\n"
        "- Trang_Thai_Tran: Đang diễn ra (LIVE) hoặc Sắp diễn ra\n"
        "- Giai_Dau: tên giải đấu\n"
        "- Tran_Dau: Tên Đội Nhà vs Tên Đội Khách\n"
        "- Gio_Da: ngày/giờ đá\n"
        "- Phut_Live: phút đang đá nếu Live (ví dụ 43', HT)\n"
        "- Ty_So_Live: tỷ số hiện tại nếu Live (ví dụ 1-0)\n"
        "- Dien_Bien_Live: Tấn công, Tấn công nguy hiểm, Kiểm soát bóng %, Góc, Sút, Thẻ, Sự kiện nếu đang Live\n"
        "- Keo_Goc_Live: tổng kèo phạt góc & odds trên ảnh Tổng kèo phạt góc\n"
        "- Goi_Y_Goc_V2: nhận định nhanh kèo góc nếu đang Live\n"
        "- Ty_Le_1X2: tóm tắt tỷ lệ 1X2 mở và live từ các nhà cái\n"
        "- Keo_Chau_A: kèo châu Á (HDP) mở và live kèm odds\n"
        "- Keo_Tai_Xiu: kèo Tài Xỉu bàn thắng kèm odds\n"
        "- Thanh_Tich_5T: phong độ W/D/L và tổng BT-SBT 5 trận của 2 đội\n"
        "- BXH_Mini: thứ hạng & điểm của 2 đội\n"
        "- Chan_Thuong_Treo_Gio: danh sách cầu thủ chấn thương/treo giò & lý do\n"
        "- San_Thoi_Tiet: tên sân, thành phố, nhiệt độ/thời tiết\n"
        "- Giai_Doan_Ghi_Ban: giai đoạn ghi bàn & thủng lưới (0-15..75-90) đáng chú ý từ biểu đồ\n"
        "- Xu_Huong_10T_Tong_Hop: T-H-B, BT, SBT, Kiểm soát bóng %, Sút/trận, Chuỗi, BTTS, và nếu có Trên/Dưới 2.5 bàn thì BẮT BUỘC gắn nhãn '[riêng từng đội, KHÔNG phải tổng 2 đội]'\n"
        "- Xu_Huong_Goc_10T: thống kê phạt góc 10 trận, BẮT BUỘC gắn nhãn '[riêng từng đội, KHÔNG phải tổng 2 đội]' (ví dụ Dưới 10.5 phạt góc [riêng từng đội, KHÔNG phải tổng 2 đội]: 10/10 vs 9/10)\n"
        "- Xu_Huong_The_10T: thống kê thẻ phạt 10 trận, BẮT BUỘC gắn nhãn '[riêng từng đội, KHÔNG phải tổng 2 đội]' (ví dụ Dưới 4.5 thẻ [riêng từng đội, KHÔNG phải tổng 2 đội]: 9/10 vs 9/10)\n"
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
        "- Tom_Tat_Nhan_Dinh_AI: nhận định nhanh 2-3 câu về ưu thế kèo, Tài/Xỉu, tỷ lệ thắng kèo gần đây, Góc & rủi ro chấn thương/xoay tua (KHÔNG dùng Trên 2.5 bàn / Dưới 4.5 thẻ / Dưới 10.5 góc trong Xu hướng 10T làm căn cứ chính hoặc suy luận Xỉu; chỉ tham khảo phụ khi cực hiếm cả 2 đội đều vượt mốc riêng rất cao)."
    )
    if match_meta and match_meta.get("tran_dau"):
        prompt += f"\nGợi ý tên trận từ danh sách Yêu thích: {match_meta['tran_dau']}."

    contents = [prompt]
    for p in screenshot_paths[:16]:
        if os.path.exists(p):
            img = Image.open(p)
            img.thumbnail((1280, 1280))
            contents.append(img)

    now_ts = time.time()
    with _GEMINI_LOCK:
        active_cands = [
            (uk, is_fr, m) for uk, is_fr, m in attempts
            if _GEMINI_MODEL_COOLDOWN.get((mask_secret(uk), m), 0.0) <= now_ts
        ]
    if not active_cands:
        active_cands = list(attempts)

    resp = None
    used_model = active_cands[0][2]
    last_err = None
    for use_key, is_free, cand_model in active_cands:
        try:
            client = clients_by_key.get(use_key)
            if client is None:
                client = genai.Client(api_key=use_key)
                clients_by_key[use_key] = client
            resp = client.models.generate_content(
                model=cand_model,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    max_output_tokens=GEMINI_PREDICT_MAX_OUTPUT_TOKENS,
                ),
            )
            used_model = cand_model
            record_gemini_usage(used_model, getattr(resp, "usage_metadata", None), task="ocr", is_free_tier=is_free)
            break
        except Exception as ex:
            last_err = ex
            err_s = str(ex)
            if _is_retryable_model_error(err_s):
                cd = _cooldown_seconds_for_error(err_s)
                with _GEMINI_LOCK:
                    _GEMINI_MODEL_COOLDOWN[(mask_secret(use_key), cand_model)] = time.time() + cd
                continue
            raise
    if resp is None:
        raise RuntimeError(_short_gemini_err(last_err))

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
    row["Nguon_Trich_Xuat"] = f"Gemini Vision ({used_model}) + LDPlayer"
    row["So_Anh_Da_Chup"] = len(screenshot_paths)
    row["Thu_Muc_Anh"] = os.path.dirname(screenshot_paths[0]) if screenshot_paths else ""
    return row


def cleanup_old_captures(max_age_hours=2):
    """Dọn các thư mục ảnh chụp cũ quá max_age_hours để tránh đầy ổ đĩa & giật lag I/O trên VPS."""
    if not os.path.isdir(CAPTURES_DIR):
        return 0
    cutoff = time.time() - max(0.5, float(max_age_hours)) * 3600
    removed = 0
    for name in os.listdir(CAPTURES_DIR):
        full = os.path.join(CAPTURES_DIR, name)
        if not os.path.isdir(full):
            continue
        try:
            if os.path.getmtime(full) < cutoff:
                shutil.rmtree(full, ignore_errors=True)
                removed += 1
        except Exception:
            pass
    return removed


def purge_all_png_captures():
    """Xóa toàn bộ file ảnh .png đã thu thập xong, chỉ giữ dữ liệu cấu trúc (.json) cho AI đọc."""
    if not os.path.isdir(CAPTURES_DIR):
        return 0
    removed = 0
    for root, _, files in os.walk(CAPTURES_DIR):
        for fn in files:
            if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                try:
                    os.remove(os.path.join(root, fn))
                    removed += 1
                except Exception:
                    pass
    return removed


def _collect_match_row_from_xml(xml_str, now_hhmm, include_live=True, include_upcoming=True, require_odds=True):
    """Trích xuất danh sách trận sạch để hiển thị lên Match Picker (tự loại bỏ trận không có odds)."""
    matches = _parse_list_matches_from_xml(xml_str, live_only=False)
    out = []
    for m in matches:
        is_live = bool(m.get("is_live"))
        if is_live and not include_live:
            continue
        if (not is_live) and not include_upcoming:
            continue
        ts = str(m.get("time_status") or "").strip()
        ls = str(m.get("live_status") or "").strip()
        status_check = f"{ts} {ls}".lower()
        if any(k in status_check for k in ("hết giờ", "ft", "hủy", "hoãn", "kết thúc")):
            continue
        if require_odds and (not is_live) and (not _has_valid_preview_odd(m)):
            continue
        mins = None if is_live else _minutes_until_kickoff(ts, now_hhmm)
        out.append({
            "key": m["tran_dau"].strip().lower(),
            "tran_dau": m["tran_dau"],
            "home": m.get("home", ""),
            "away": m.get("away", ""),
            "league": m.get("league", ""),
            "time_status": ts,
            "is_live": is_live,
            "live_status": m.get("live_status", ""),
            "live_score": m.get("live_score", ""),
            "preview_odd": m.get("preview_odd", ""),
            "mins_until_kickoff": mins,
        })
    return out


def _norm_match_skip_key(tran_dau):
    """Chuẩn hóa cặp đấu thành khóa 'home|away' (bỏ dấu, bỏ tiền tố CLB/FC/SC/...) để đối chiếu chống quét lại chính xác."""
    parts = re.split(r"\s+vs\s+", str(tran_dau or "").strip(), maxsplit=1, flags=re.I)
    if len(parts) != 2:
        return ""
    import unicodedata
    noise = {"clb", "fc", "sc", "ac", "cf", "fk", "cd", "as", "ss", "sv", "bk", "if", "nk", "sk"}

    def _clean(side):
        s = str(side or "").replace("đ", "d").replace("Đ", "D")
        s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
        s = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
        toks = [t for t in s.split() if t not in noise]
        return " ".join(toks).strip() or s

    hn, an = _clean(parts[0]), _clean(parts[1])
    return f"{hn}|{an}" if (hn and an) else ""


_HEADLESS_TUNED_SERIALS = set()


def _parse_xml_bounds_center(bounds_str):
    m = re.match(r"^\[(\d+),(\d+)\]\[(\d+),(\d+)\]$", str(bounds_str or "").strip())
    if not m:
        return 0, 0
    x1, y1, x2, y2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    return (x1 + x2) // 2, (y1 + y2) // 2


def _inspect_h2h_control_states(xml_str):
    """Đọc trạng thái & tọa độ của view_odds, cb_item_h2h_team, cb_item_h2h_comp trong 1 lần phân tích XML."""
    out = {}
    if not xml_str:
        return out
    import xml.etree.ElementTree as _ET
    try:
        root = _ET.fromstring(xml_str)
    except Exception:
        return out
    targets = {
        "view_odds": ":id/view_odds",
        "team_cb": ":id/cb_item_h2h_team",
        "comp_cb": ":id/cb_item_h2h_comp",
    }
    for el in root.iter():
        rid = str(el.attrib.get("resource-id") or "")
        for key, suf in targets.items():
            if rid.endswith(suf) and key not in out:
                cx, cy = _parse_xml_bounds_center(el.attrib.get("bounds"))
                if cx > 0 and cy > 0:
                    out[key] = {
                        "cx": cx,
                        "cy": cy,
                        "checked": str(el.attrib.get("checked") or "").lower() == "true",
                        "selected": str(el.attrib.get("selected") or "").lower() == "true",
                    }
    return out


class LDPlayerAiScoreCollector:
    """Điều khiển tự động LDPlayer9 + AiScore đi qua mục Yêu thích & 7 chặng dữ liệu."""

    def __init__(self, device_serial="", log_cb=None, stop_check=None):
        self.device_serial = device_serial
        self.connected_serial = ""
        self.log_cb = log_cb or (lambda msg: None)
        self.stop_check = stop_check or (lambda: False)
        self.d = None

    def _dump_xml(self, timeout_sec=14.0):
        """Dump XML với compressed=True + timeout & tự hồi phục UiAutomator nếu màn hình Live làm treo app_process."""
        from concurrent.futures import TimeoutError as FuturesTimeout

        def _do_dump():
            return self.d.dump_hierarchy(compressed=True)

        ex = ThreadPoolExecutor(max_workers=1)
        fut = ex.submit(_do_dump)
        try:
            res = fut.result(timeout=timeout_sec)
            ex.shutdown(wait=False)
            return res
        except (FuturesTimeout, Exception) as err:
            ex.shutdown(wait=False)
            self.log_cb(f"⚠️ UiAutomator phản hồi chậm/treo ({type(err).__name__}) → tự reset nhanh & thử lại...")
            try:
                self.d.reset_uiautomator()
            except Exception:
                try:
                    self.d.shell("pkill -f app_process || true")
                    time.sleep(0.8)
                except Exception:
                    pass
            try:
                self._configure_u2_fast()
            except Exception:
                pass
            return self.d.dump_hierarchy(compressed=True)

    def _configure_u2_fast(self):
        """Tắt waitForIdleTimeout (mặc định 10s gây kẹt/treo trên màn hình Live có animation liên tục)."""
        if not getattr(self, "d", None):
            return
        try:
            self.d.wait_timeout = 8.0
        except Exception:
            pass
        try:
            self.d.settings["operation_delay"] = (0, 0)
            self.d.settings["wait_timeout"] = 8.0
        except Exception:
            pass
        try:
            self.d.jsonrpc.setConfigurator({
                "waitForIdleTimeout": 0,
                "waitForSelectorTimeout": 1500,
                "actionAcknowledgmentTimeout": 500,
                "scrollAcknowledgmentTimeout": 200,
            })
        except Exception:
            pass

    def _apply_fast_headless_tuning(self):
        """Tối ưu Redroid ultra-headless trên Oracle 1 OCPU: tắt animation + hạ 540x960@210dpi (giảm ~75% pixel render CPU) + tắt app nền."""
        if not IS_LINUX or not self.connected_serial:
            return
        if self.connected_serial in _HEADLESS_TUNED_SERIALS:
            return
        try:
            self.d.shell("settings put global window_animation_scale 0")
            self.d.shell("settings put global transition_animation_scale 0")
            self.d.shell("settings put global animator_duration_scale 0")
            self.d.shell("settings put global bluetooth_on 0")
            self.d.shell("settings put global wifi_scan_always_enabled 0")
            self.d.shell("settings put system screen_brightness 0")
            for bloat_pkg in (
                "org.chromium.webview_shell",
                "com.aurora.store",
                "com.android.quicksearchbox",
            ):
                try:
                    self.d.shell(f"am force-stop {bloat_pkg}")
                except Exception:
                    pass
            if self.width > 540:
                self.d.shell("wm size 540x960")
                self.d.shell("wm density 210")
                time.sleep(0.5)
                self.width = 540
                self.height = 960
            _HEADLESS_TUNED_SERIALS.add(self.connected_serial)
        except Exception:
            pass

    def connect(self):
        import uiautomator2 as u2

        st = check_ldplayer_status()
        if not st["connected"]:
            raise RuntimeError(st["hint"] or st["error"] or "Không kết nối được thiết bị Android ADB.")
        serial = self.device_serial or st["devices"][0]
        self.connected_serial = serial
        self.d = u2.connect(serial)
        self._configure_u2_fast()
        try:
            self.d.screen_on()
        except Exception:
            pass
        info = self.d.info
        self.width = int(info.get("displayWidth") or 720)
        self.height = int(info.get("displayHeight") or 1280)
        self._apply_fast_headless_tuning()
        return serial

    def _tap_text(self, labels, timeout=1.0, wait_after=0.35):
        if isinstance(labels, str):
            labels = [labels]
        for lbl in labels:
            for selector in (
                {"packageName": AISCORE_PKG, "text": lbl},
                {"packageName": AISCORE_PKG, "textContains": lbl},
                {"packageName": AISCORE_PKG, "descriptionContains": lbl},
            ):
                el = self.d(**selector)
                if el.exists(timeout=timeout):
                    el.click()
                    time.sleep(wait_after)
                    return True
        return False

    def _tap_h2h_subtab(self, label, wait_after=0.30, cached_xml=None):
        """Chuyển sub-tab bên trong H2H (Bình chọn / H2H / Đội nhà / Đội khách) ưu tiên XML-first (siêu nhanh)."""
        if not label:
            return False
        lbl_low = label.strip().lower()
        lbl_short = lbl_low[:10]
        try:
            x = cached_xml or self._dump_xml()
            nodes = parse_xml_nodes(x, include_system=False)
            y_min = int(self.height * 0.12)
            y_max = int(self.height * 0.42)
            for want in (lbl_low, lbl_short):
                if not want:
                    continue
                for n in nodes:
                    if y_min <= n["cy"] <= y_max and n["val"]:
                        nv = n["val"].strip().lower()
                        if nv == want or (want == lbl_short and len(lbl_short) >= 4 and want in nv):
                            self.d.click(n["cx"], n["cy"])
                            time.sleep(wait_after)
                            return True
        except Exception:
            pass
        tab_bar = self.d(resourceId=f"{AISCORE_PKG}:id/tab_layout")
        if tab_bar.exists(timeout=0.5):
            for sel in ({"text": label}, {"textContains": label[:10]}):
                child = tab_bar.child(**sel)
                if child.exists(timeout=0.35):
                    child.click()
                    time.sleep(wait_after)
                    return True
        return self._tap_text([label, label[:10]], timeout=0.45, wait_after=wait_after)

    def _ensure_h2h_filters(self, team_cb_label="", want_odds=True, cached_xml=None):
        """Gộp kiểm tra & bấm cb_item_h2h_team + cb_item_h2h_comp + view_odds từ 1 lần dump XML duy nhất."""
        x = cached_xml or self._dump_xml()
        states = _inspect_h2h_control_states(x)
        clicked = False
        if team_cb_label and "team_cb" in states and not states["team_cb"]["checked"]:
            self.d.click(states["team_cb"]["cx"], states["team_cb"]["cy"])
            time.sleep(0.25)
            clicked = True
        if "comp_cb" in states and not states["comp_cb"]["checked"]:
            self.d.click(states["comp_cb"]["cx"], states["comp_cb"]["cy"])
            time.sleep(0.25)
            clicked = True
        if want_odds and "view_odds" in states:
            if not states["view_odds"]["selected"]:
                self.d.click(states["view_odds"]["cx"], states["view_odds"]["cy"])
                time.sleep(0.30)
                clicked = True
        elif want_odds and "view_odds" not in states:
            self._ensure_odds_toggle(want_on=True, cached_xml=x)
        elif clicked:
            time.sleep(0.10)
        return True

    def _ensure_odds_toggle_ex(self, want_on=True, cached_xml=None):
        """Đảm bảo nút '1x2 | %' (com.onesports.score:id/view_odds) ở đúng trạng thái BẬT/TẮT. Trả về (ok, changed)."""
        x = cached_xml or self._dump_xml()
        states = _inspect_h2h_control_states(x)
        vo = states.get("view_odds")
        swiped = False
        if vo is None:
            self._swipe_down(0.30)
            swiped = True
            x = self._dump_xml()
            vo = _inspect_h2h_control_states(x).get("view_odds")
        if vo is None:
            return False, swiped
        if bool(vo["selected"]) == bool(want_on):
            return True, swiped
        self.d.click(vo["cx"], vo["cy"])
        time.sleep(0.35)
        return True, True

    def _ensure_odds_toggle(self, want_on=True, cached_xml=None):
        """Đảm bảo nút '1x2 | %' (com.onesports.score:id/view_odds) ở đúng trạng thái BẬT/TẮT (XML-first, 0 click nếu đã đúng)."""
        ok, _ = self._ensure_odds_toggle_ex(want_on=want_on, cached_xml=cached_xml)
        return ok

    def restart_aiscore_app(self, wait_after=4.5):
        """Khởi động lại app AiScore trên Redroid/LDPlayer để giải phóng RAM và chống đơ lag."""
        self.connect()
        try:
            self.d.app_stop(AISCORE_PKG)
        except Exception:
            pass
        time.sleep(1.0)
        self.d.app_start(AISCORE_PKG)
        time.sleep(wait_after)
        return True

    def _capture(self, out_dir, stage_name, xml_map, img_paths, save_image=None):
        xml_str = self._dump_xml()
        xml_map[stage_name] = xml_str
        do_save = getattr(self, "_save_images", True) if save_image is None else bool(save_image)
        if do_save:
            img_path = os.path.join(out_dir, f"{stage_name}.png")
            self.d.screenshot(img_path)
            img_paths.append(img_path)
        time.sleep(0.03)
        return xml_str

    def _swipe_down(self, ratio=0.52, fast=False):
        cx = int(self.width * 0.5)
        if fast:
            y1 = int(self.height * 0.84)
            y2 = max(160, int(self.height * 0.12))
            dur_ms = 150
            wait_s = 0.15
        else:
            y1 = int(self.height * 0.78)
            y2 = max(160, int(self.height * (0.78 - ratio)))
            dur_ms = 180
            wait_s = 0.20
        try:
            self.d.shell(f"input swipe {cx} {y1} {cx} {y2} {dur_ms}")
        except Exception:
            self.d.swipe(cx, y1, cx, y2, duration=dur_ms / 1000.0)
        time.sleep(wait_s)

    def _swipe_tabs_horizontal(self, direction="left"):
        """Vuốt chính xác dọc theo thanh tab trên cùng (dù header đang mở rộng hay thu gọn)."""
        tab_y = int(self.height * 0.255)
        tab_el = self.d(resourceId=f"{AISCORE_PKG}:id/tv_tab_fixed_title")
        if tab_el.exists(timeout=0.35):
            try:
                b = tab_el.info.get("bounds") or {}
                top, bot = int(b.get("top", 0)), int(b.get("bottom", 0))
                if bot > top:
                    tab_y = (top + bot) // 2
            except Exception:
                pass
        if direction == "left":
            self.d.swipe(int(self.width * 0.88), tab_y, int(self.width * 0.14), tab_y, duration=0.18)
        else:
            self.d.swipe(int(self.width * 0.14), tab_y, int(self.width * 0.88), tab_y, duration=0.18)
        time.sleep(0.22)

    def _swipe_tabs_left(self):
        self._swipe_tabs_horizontal("left")

    def _tap_top_tab(self, labels, wait_after=0.30, cached_xml=None, max_swipes=1, swipe_dir="left"):
        """Bấm chính xác vào tab trên thanh tv_tab_fixed_title (XML-first & fast-fail khi không có tab Đội hình)."""
        if isinstance(labels, str):
            labels = [labels]
        want_low = {lbl.strip().lower() for lbl in labels if lbl}
        x = cached_xml
        for attempt in range(max_swipes + 1):
            try:
                cur_x = x if (attempt == 0 and x) else self._dump_xml()
                for n in parse_xml_nodes(cur_x, include_system=False):
                    if n["rid"].endswith(":id/tv_tab_fixed_title") and n["val"].strip().lower() in want_low:
                        self.d.click(n["cx"], n["cy"])
                        time.sleep(wait_after)
                        return True
            except Exception:
                pass
            if attempt < max_swipes:
                self._swipe_tabs_horizontal(swipe_dir)
        return False

    def _tap_text_fast_xml(self, labels, xml_str=None, wait_after=0.28):
        """Tìm & bấm text trực tiếp từ XML (nhanh gấp ~10x so với uiautomator2 selector)."""
        if isinstance(labels, str):
            labels = [labels]
        try:
            x = xml_str or self._dump_xml()
            nodes = parse_xml_nodes(x, include_system=False)
        except Exception:
            return False
        for lbl in labels:
            for n in nodes:
                if n["val"] == lbl:
                    self.d.click(n["cx"], n["cy"])
                    time.sleep(wait_after)
                    return True
        for lbl in labels:
            for n in nodes:
                if lbl.lower() in n["val"].lower():
                    self.d.click(n["cx"], n["cy"])
                    time.sleep(wait_after)
                    return True
        return False

    def _tap_bottom_tab(self, labels, xml_str=None, wait_after=0.6):
        """Bấm CHÍNH XÁC vào thanh điều hướng đáy (resource-id tv_tab_main_name), tuyệt đối không bấm nhầm text nội dung."""
        if isinstance(labels, str):
            labels = [labels]
        try:
            x = xml_str or self._dump_xml()
            nodes = parse_xml_nodes(x, include_system=False)
        except Exception:
            return False
        for lbl in labels:
            for n in nodes:
                if n["rid"].endswith(":id/tv_tab_main_name") and n["val"] == lbl:
                    self.d.click(n["cx"], n["cy"])
                    time.sleep(wait_after)
                    return True
        return self._tap_text_fast_xml(labels, xml_str=xml_str, wait_after=wait_after)

    def _reset_live_tab_to_top(self):
        """Chuyển chính xác về tab Đang diễn ra (bottom nav) -> môn Bóng đá."""
        try:
            xml0 = self._dump_xml()
        except Exception:
            xml0 = ""
        self._tap_bottom_tab(["Đang diễn ra", "Trực tiếp", "Live"], xml_str=xml0, wait_after=0.65)
        try:
            xml1 = self._dump_xml()
            for n in parse_xml_nodes(xml1, include_system=False):
                if n["rid"].endswith(":id/tv_sport_name") and n["val"] == "Bóng đá":
                    self.d.click(n["cx"], n["cy"])
                    time.sleep(0.35)
                    break
        except Exception:
            pass

    def _expand_upcoming_group_if_needed(self, cur_xml=None):
        """Tìm đúng nút 'Hiển thị các trận đấu sắp diễn ra' (lấy tọa độ mới nhất từ XML để tránh lệch khi header đang trượt).
        CHỈ bấm mở rộng khi chưa có trận sắp diễn ra hợp lệ nào hiển thị phía dưới nút (tránh bấm nhầm làm THU GỌN danh sách!).
        """
        def _find_btn(xml_text):
            for n in parse_xml_nodes(xml_text, include_system=False):
                txt_low = n["val"].lower()
                if ("hiển thị" in txt_low and ("sắp" in txt_low or "trận" in txt_low) and "đã kết thúc" not in txt_low) or ("show" in txt_low and "upcoming" in txt_low):
                    return n
            return None

        def _has_open_upcoming_below(xml_text, y_lim):
            vis_matches = _parse_list_matches_from_xml(xml_text, live_only=False)
            for m in vis_matches:
                if m.get("is_live") or int(m.get("tap_y") or 0) <= int(y_lim):
                    continue
                ts = str(m.get("time_status") or "").strip()
                if "(" in ts or any(k in ts.lower() for k in ("hết giờ", "ft", "hoãn", "hủy", "kết thúc")):
                    continue
                if re.match(r"^\d{1,2}:\d{2}$", ts):
                    return True
            return False

        try:
            xml_s = self._dump_xml()
        except Exception:
            xml_s = cur_xml or ""
        btn_node = _find_btn(xml_s)
        if btn_node is None:
            return False
        if int(btn_node["cy"]) > int(self.height * 0.85):
            self._swipe_down(0.25)
            try:
                xml_s = self._dump_xml()
            except Exception:
                return False
            btn_node = _find_btn(xml_s)
            if btn_node is None:
                return False
        # Nếu bên dưới nút đã có ít nhất 1 trận sắp diễn ra hợp lệ -> danh sách ĐANG MỞ sẵn, TUYỆT ĐỐI không bấm (sẽ bị thu gọn!)
        if _has_open_upcoming_below(xml_s, btn_node["cy"]):
            return False
        try:
            self.d.shell(f"input tap {btn_node['cx']} {btn_node['cy']}")
        except Exception:
            try:
                self.d.click(btn_node["cx"], btn_node["cy"])
            except Exception:
                return False
        time.sleep(0.90)
        return True

    def list_current_matches(self, max_swipes=25, include_live=True, include_upcoming=True, reset_app=True, window_hours=2, max_seconds=None):
        """Đọc danh sách trận Đang diễn ra hoặc Sắp diễn ra trong khung window_hours giờ tới (tối ưu RAM & dừng sớm)."""
        import gc
        self.connect()
        if reset_app:
            # Restart nhanh app AiScore để đảm bảo vị trí cuộn LUÔN về 0 & xả RAM trước khi tải danh sách mới
            self.restart_aiscore_app(wait_after=4.0)
            for _ in range(12):
                try:
                    wxml = self._dump_xml()
                    if "tv_match_list_group" in wxml or "home_name" in wxml:
                        time.sleep(1.5)
                        break
                except Exception:
                    pass
                time.sleep(0.8)
        self._ensure_aiscore_favorites(source_mode="live_reset")
        time.sleep(0.6)
        seen = {}
        ordered = []
        now_vn_hhmm = _now_vn("%H:%M")
        only_live = bool(include_live and not include_upcoming)
        only_upcoming = bool(include_upcoming and not include_live)
        max_window_mins = (
            max(60, int(float(window_hours) * 60))
            if (include_upcoming and window_hours and float(window_hours) > 0)
            else None
        )
        t_start = time.time()
        time_limit = float(max_seconds) if max_seconds else None
        steps_done = 0
        live_skip_steps = 0
        upcoming_steps = 0
        expanded_once = False
        expand_attempts = 0
        has_upcoming = False
        last_sig = None
        same_sig_count = 0
        def _is_clean_upcoming_ts(ts_val):
            s = str(ts_val or "").strip()
            if not s or "(" in s:
                return False
            low = s.lower()
            if any(k in low for k in ("hết giờ", "ft", "hoãn", "hủy", "kết thúc")):
                return False
            return bool(re.match(r"^\d{1,2}:\d{2}$", s))

        while True:
            if only_upcoming and not has_upcoming:
                if live_skip_steps >= 40:
                    break
            elif upcoming_steps > max_swipes:
                break
            if time_limit is not None and steps_done > 0 and (time.time() - t_start) >= time_limit:
                self.log_cb(f"Đạt giới hạn thời gian ({int(time_limit)}s) — trả về {len(ordered)} trận đã đọc để tránh đơ giả lập.")
                break
            steps_done += 1
            cur_xml = self._dump_xml()
            raw_vis = _parse_list_matches_from_xml(cur_xml, live_only=False)
            raw_sig = tuple(vm["tran_dau"].strip().lower() for vm in raw_vis)
            last_t = raw_vis[-1].get("time_status", "") if raw_vis else ""

            if only_upcoming and not has_upcoming:
                saw_up_marker = (
                    "sắp diễn ra" in cur_xml.lower()
                    or any((not vm.get("is_live")) and _is_clean_upcoming_ts(vm.get("time_status")) for vm in raw_vis)
                )
                if not saw_up_marker:
                    self.log_cb(f"Đang lướt qua nhóm trận Live để tới nhóm Sắp diễn ra (bước {live_skip_steps + 1})...")
                    if raw_sig and raw_sig == last_sig:
                        same_sig_count += 1
                        if same_sig_count >= 2:
                            cur_xml = None
                            break
                    else:
                        same_sig_count = 0
                    last_sig = raw_sig
                    cur_xml = None
                    if steps_done % 15 == 0:
                        gc.collect()
                    self._swipe_down(0.72, fast=True)
                    live_skip_steps += 1
                    continue

            hit_upcoming_section = False
            if only_live:
                hit_upcoming_section = (
                    "sắp diễn ra" in cur_xml.lower()
                    or any(not vm.get("is_live") for vm in raw_vis)
                )
            rows = _collect_match_row_from_xml(
                cur_xml,
                now_vn_hhmm,
                include_live=include_live,
                include_upcoming=include_upcoming,
            )
            for r in rows:
                if not r.get("is_live") and r.get("mins_until_kickoff") is not None:
                    raw_m = int(r["mins_until_kickoff"])
                    if raw_m < -15:
                        continue
                    r["mins_until_kickoff"] = raw_m
                    has_upcoming = True
                    if max_window_mins is not None and raw_m > max_window_mins:
                        continue
                elif (not r.get("is_live")) and _is_clean_upcoming_ts(r.get("time_status")):
                    has_upcoming = True
                k = r["key"]
                if k and k not in seen:
                    seen[k] = True
                    ordered.append(r)

            if only_live:
                self.log_cb(f"Đang đọc trận Live: {len(ordered)} trận (bước {upcoming_steps + 1}/{max_swipes + 1})...")
                if hit_upcoming_section:
                    cur_xml = None
                    break
            else:
                self.log_cb(f"Đã đọc {len(ordered)} trận (tới {last_t or '...'}, bước {upcoming_steps + 1}/{max_swipes + 1})...")
                if max_window_mins is not None:
                    screen_up_fwds = []
                    for vm in raw_vis:
                        if vm.get("is_live") or not _is_clean_upcoming_ts(vm.get("time_status")):
                            continue
                        mm = _minutes_until_kickoff(vm.get("time_status"), now_vn_hhmm)
                        if mm is not None and mm >= -15:
                            screen_up_fwds.append(mm)
                    if screen_up_fwds and (
                        min(screen_up_fwds) > max_window_mins
                        or sum(1 for x in screen_up_fwds if x > max_window_mins) >= 3
                    ):
                        cur_xml = None
                        break

            cur_xml_low = cur_xml.lower()
            need_expand = (
                include_upcoming
                and expand_attempts < 3
                and ("hiển thị các trận đấu sắp diễn ra" in cur_xml_low or "show upcoming" in cur_xml_low)
            )
            did_expand = False
            if upcoming_steps < max_swipes and need_expand:
                did_expand = self._expand_upcoming_group_if_needed(cur_xml)
                if did_expand:
                    expand_attempts += 1
            cur_xml = None
            if steps_done % 15 == 0:
                gc.collect()
            if steps_done % 35 == 0:
                time.sleep(0.35)

            if upcoming_steps < max_swipes:
                if did_expand:
                    expanded_once = True
                    last_sig = None
                    same_sig_count = 0
                    self._swipe_down(0.72)
                    continue
                if raw_sig and raw_sig == last_sig and (only_live or has_upcoming):
                    same_sig_count += 1
                    if same_sig_count >= 2:
                        break
                else:
                    same_sig_count = 0
                last_sig = raw_sig
                self._swipe_down(0.72)
            upcoming_steps += 1

        if steps_done >= 25:
            try:
                self.d.shell(f"am send-trim-memory {AISCORE_PKG} MODERATE")
            except Exception:
                pass
        # Sắp xếp 24/7 theo ưu tiên giải chính (T1->T5), sau đó mới tới giờ đá gần nhất
        for r in ordered:
            pt, pl = score_league_priority(r.get("league", ""), r.get("tran_dau", ""))
            r["priority_tier"] = pt
            r["priority_label"] = pl
        ordered.sort(key=lambda r: (
            0 if r.get("is_live") else 1,
            int(r.get("priority_tier") or 4),
            99999 if (r.get("mins_until_kickoff") is None) else int(r["mins_until_kickoff"]),
        ))
        return ordered, now_vn_hhmm

    def scan_finished_matches(self, max_swipes=14, reset_app=True):
        """Quét XML-only các trận ĐÃ KẾT THÚC (Hết giờ / FT) trên tab TRỰC TIẾP của AiScore & lưu vào aiscore_finished_cache.json."""
        self.connect()
        if reset_app:
            self.restart_aiscore_app(wait_after=4.0)
            for _ in range(12):
                try:
                    wxml = self._dump_xml()
                    if "tv_match_list_group" in wxml or "home_name" in wxml:
                        time.sleep(1.5)
                        break
                except Exception:
                    pass
                time.sleep(0.8)
        self._ensure_aiscore_favorites(source_mode="live_reset")
        time.sleep(0.6)

        dt_tag = _now_vn("%Y%m%d")
        collected = []
        seen_keys = set()
        tapped_finished_group = False
        stale_swipes = 0

        for step in range(max_swipes + 1):
            cur_xml = self._dump_xml()
            if not tapped_finished_group:
                for n in parse_xml_nodes(cur_xml, include_system=False):
                    low = (n.get("val") or "").lower()
                    if ("hiển thị" in low and ("kết thúc" in low or "hết giờ" in low)) or ("show" in low and "finished" in low):
                        try:
                            self.d.click(n["cx"], n["cy"])
                            time.sleep(0.9)
                            cur_xml = self._dump_xml()
                            tapped_finished_group = True
                            break
                        except Exception:
                            pass

            rows = parse_finished_matches_from_xml(cur_xml, date_str=dt_tag)
            new_this_step = 0
            for r in rows:
                k = (r["home"].lower(), r["away"].lower(), r["score_ft"])
                if k not in seen_keys:
                    seen_keys.add(k)
                    collected.append(r)
                    new_this_step += 1

            if step < max_swipes:
                if new_this_step == 0:
                    stale_swipes += 1
                    if stale_swipes >= 3 and len(collected) > 0:
                        break
                else:
                    stale_swipes = 0
                self._swipe_down(0.65)
                time.sleep(0.35)

        added, total_cached, _ = save_finished_cache(collected)
        return added, total_cached, collected

    def _ensure_aiscore_favorites(self, source_mode="favorites", skip_live_first=False):
        cur = self.d.app_current() or {}
        pkg = cur.get("package", "")
        if "score" not in pkg.lower():
            adb_path, _ = find_ldplayer_tools()
            started = False
            if adb_path:
                cmd = [adb_path]
                if self.connected_serial:
                    cmd.extend(["-s", self.connected_serial])
                cmd.extend(["shell", "pm", "list", "packages"])
                res = _run_quiet(cmd)
                for line in res.stdout.splitlines():
                    if "aiscore" in line.lower() or "onesports.score" in line.lower():
                        pkg_name = line.split(":", 1)[-1].strip()
                        self.d.app_start(pkg_name)
                        time.sleep(3.0 if IS_LINUX else 2.5)
                        started = True
                        break
            if not started:
                try:
                    self.d.app_start(AISCORE_PKG)
                    time.sleep(3.0 if IS_LINUX else 2.5)
                except Exception:
                    pass

        # Đảm bảo đang ở màn hình chính có thanh điều hướng đáy (thoát khỏi trang chi tiết giải/trận nếu đang bị kẹt)
        for _ in range(5):
            if (
                self.d(packageName=AISCORE_PKG, text="Đang diễn ra").exists(timeout=0.4)
                or self.d(packageName=AISCORE_PKG, text="Thích").exists(timeout=0.2)
                or self.d(packageName=AISCORE_PKG, text="Live").exists(timeout=0.2)
                or self.d(packageName=AISCORE_PKG, text="Favorites").exists(timeout=0.2)
            ):
                break
            self.d.press("back")
            time.sleep(0.6)
            cur_after = self.d.app_current() or {}
            if "score" not in str(cur_after.get("package", "")).lower():
                try:
                    self.d.app_start(AISCORE_PKG)
                    time.sleep(2.5)
                except Exception:
                    pass

        if source_mode in ("live", "prematch_45m", "live_reset", "selected"):
            self._reset_live_tab_to_top()
            if source_mode == "prematch_45m" or (source_mode == "selected" and skip_live_first):
                # Cuộn nhanh vượt qua toàn bộ nhóm Live (có thể 50-120 trận giờ cao điểm) để tới mục "Hiển thị các trận đấu sắp diễn ra"
                prev_sig = None
                same_sig = 0
                lbl = "Trước 45p" if source_mode == "prematch_45m" else "Tích chọn"
                for sk in range(45):
                    cur_xml = self._dump_xml()
                    if source_mode == "prematch_45m":
                        up_m, passed_w, _ = parse_upcoming_window_matches_from_xml(cur_xml, window_minutes=60)
                        if up_m or passed_w:
                            break
                    else:
                        vis_cur = _parse_list_matches_from_xml(cur_xml, live_only=False)
                        has_clean_up = any(
                            (not vm.get("is_live"))
                            and "(" not in str(vm.get("time_status") or "")
                            and bool(re.match(r"^\d{1,2}:\d{2}$", str(vm.get("time_status") or "").strip()))
                            for vm in vis_cur
                        )
                        if has_clean_up:
                            break
                    if self._expand_upcoming_group_if_needed(cur_xml):
                        self._swipe_down(0.60)
                        prev_sig = None
                        same_sig = 0
                        if source_mode == "selected":
                            break
                        continue
                    cur_raw = _parse_list_matches_from_xml(cur_xml, live_only=False)
                    cur_sig = tuple(vm["tran_dau"].strip().lower() for vm in cur_raw)
                    if cur_sig and cur_sig == prev_sig:
                        same_sig += 1
                        if same_sig >= 2:
                            break
                    else:
                        same_sig = 0
                    prev_sig = cur_sig
                    self.log_cb(f"[{lbl}] Đang lướt qua nhóm Live tới nhóm Sắp diễn ra (bước {sk + 1})...")
                    self._swipe_down(0.72, fast=True)
        else:
            self._tap_text(["Thích", "Theo dõi", "Yêu thích", "Favorites", "Following"], timeout=1.5, wait_after=0.5)

    def collect_favorites(
        self,
        max_matches=10,
        gemini_api_key="",
        fast_mode=True,
        on_match_done=None,
        existing_rows=None,
        source_mode="favorites",
        live_quick=False,
        use_gemini=True,
        prematch_window_min=45,
        skip_keys=None,
        only_keys=None,
        max_swipes_override=None,
        skip_live_first=False,
    ):
        cleanup_old_captures(max_age_hours=2)
        purge_all_png_captures()
        self.connect()
        target_keys = {
            re.sub(r"\s+", " ", str(k).strip().lower())
            for k in (only_keys or [])
            if str(k).strip()
        } or None
        target_norm_keys = {
            nk for k in (target_keys or ()) for nk in (_norm_match_skip_key(k),) if nk
        } or None
        if source_mode in ("selected", "prematch_45m"):
            # Restart nhanh app AiScore để LUÔN bắt đầu từ đầu danh sách (Live -> sắp diễn ra gần nhất)
            self.restart_aiscore_app(wait_after=4.0)
            for _ in range(12):
                try:
                    wxml = self._dump_xml()
                    if "tv_match_list_group" in wxml or "home_name" in wxml:
                        time.sleep(1.5)
                        break
                except Exception:
                    pass
                time.sleep(0.8)
        self._ensure_aiscore_favorites(source_mode=source_mode, skip_live_first=skip_live_first)
        self.live_details_by_match = {}

        if target_keys:
            max_matches = len(target_keys)

        prior_rows = list(existing_rows or [])
        seen_keys = {
            re.sub(r"\s+", " ", str(r.get("Tran_Dau") or "").strip().lower())
            for r in prior_rows
            if str(r.get("Tran_Dau") or "").strip()
        }
        if skip_keys and not target_keys:
            seen_keys.update(
                re.sub(r"\s+", " ", str(k).strip().lower())
                for k in skip_keys
                if str(k).strip()
            )
        seen_norm_keys = {
            nk for k in seen_keys for nk in (_norm_match_skip_key(k),) if nk
        }
        rows_out = list(prior_rows)
        state_lock = threading.Lock()
        os.makedirs(CAPTURES_DIR, exist_ok=True)
        no_move_swipes = 0
        max_swipes = (
            max(10, min(180, int(max_swipes_override)))
            if max_swipes_override
            else (160 if (source_mode == "selected") else (45 if source_mode == "prematch_45m" else (20 if seen_keys else 10)))
        )
        total_swipes = 0
        last_screen_sig = None
        last_raw_sig = None
        captured_count = 0
        has_gemini = False  # Chế độ thuần XML siêu nhẹ: chỉ lưu số liệu XML đọc được, không chụp/lưu ảnh PNG
        only_live = source_mode in ("live", "favorites_live")
        is_prematch_45m = source_mode == "prematch_45m"

        if seen_keys:
            self.log_cb(f"Tiếp tục quét: giữ nguyên {len(prior_rows)} trận đã gom, đang cuộn tìm tối đa {max_matches} trận mới...")

        def _process_match(m, xml_map, img_paths):
            live_detail = _extract_live_detail_from_xml(m, xml_map)
            row = extract_from_xml_dumps(m, xml_map, img_paths)
            if has_gemini:
                try:
                    self.log_cb(f"Đang đọc {len(img_paths)} ảnh (Gemini Vision): {m['tran_dau']}")
                    v_row = extract_with_gemini_vision(img_paths, match_meta=m, api_key=gemini_api_key)
                    for k in LDPLAYER_COLUMNS:
                        if k in ("Giai_Doan_Ghi_Ban", "Tom_Tat_Nhan_Dinh_AI", "Nguon_Trich_Xuat"):
                            if v_row.get(k):
                                row[k] = v_row[k]
                        elif not str(row.get(k) or "").strip() and str(v_row.get(k) or "").strip():
                            row[k] = v_row[k]
                    row["Nguon_Trich_Xuat"] = f"XML + {v_row.get('Nguon_Trich_Xuat', 'Gemini Vision')}"
                except Exception as ex:
                    short_msg = _short_gemini_err(ex)
                    self.log_cb(f"Gemini tạm bận ({short_msg}), vẫn giữ đủ dữ liệu XML cho {m['tran_dau']}")
                    row["Tom_Tat_Nhan_Dinh_AI"] = f"Đã bóc tách chuẩn từ XML (Gemini: {short_msg})."

            # Thu thập xong → xóa ngay toàn bộ ảnh chụp tạm để nhẹ ổ đĩa, chỉ giữ JSON/XML có cấu trúc cho AI
            for p in (img_paths or []):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except Exception:
                    pass

            with state_lock:
                if live_detail:
                    self.live_details_by_match[m["tran_dau"]] = live_detail
                rows_out.append(row)
                snapshot = list(rows_out)
            if on_match_done:
                try:
                    on_match_done(row, snapshot)
                except Exception as cb_ex:
                    self.log_cb(f"Cảnh báo đồng bộ sau trận {m['tran_dau']}: {cb_ex}")
            return row

        futures = []
        expand_attempts = 0
        has_upcoming_seen = False
        reset_cycles = 0
        # Pass 1: Quet nhanh XML (khong mo tran) de chon dung top giai chinh trong khung gio cao diem (T7/CN 18h, 22h)
        recon_prioritized = False
        if is_prematch_45m and target_keys is None:
            discovered = {}
            recon_swipes = 0
            recon_no_move = 0
            recon_last_sig = None
            recon_idx = 0
            self.log_cb(f"[Uu tien {prematch_window_min}p] Dang do nhanh danh sach XML de xep hang giai chinh truoc...")
            while recon_swipes < 18 and recon_no_move < 3 and not self.stop_check():
                rxml = self._dump_xml()
                rxml_low = str(rxml or "").lower()
                if (
                    "tv_tab_main_name" not in rxml_low
                    and "home_name" not in rxml_low
                    and "tv_match_list_group" not in rxml_low
                    and "hien thi cac tran dau sap dien ra" not in _strip_vn_accents_prio(rxml_low)
                ):
                    break
                r_vis, r_passed, _ = parse_upcoming_window_matches_from_xml(
                    rxml,
                    window_minutes=prematch_window_min,
                )
                r_raw = _parse_list_matches_from_xml(rxml, live_only=False)
                r_sig = tuple(m["tran_dau"].strip().lower() for m in r_raw)
                for rm in r_vis:
                    rk = re.sub(r"\s+", " ", rm["tran_dau"].strip().lower())
                    rnk = _norm_match_skip_key(rk)
                    if rk in seen_keys or (rnk and rnk in seen_norm_keys) or rk in discovered:
                        continue
                    prio_tier, prio_lbl = score_league_priority(rm.get("league", ""), rm.get("tran_dau", ""))
                    discovered[rk] = {
                        "key": rk,
                        "norm_key": rnk,
                        "tran_dau": rm["tran_dau"],
                        "league": rm.get("league", ""),
                        "mins": int(rm.get("mins_until_kickoff") or 0),
                        "tier": prio_tier,
                        "tier_lbl": prio_lbl,
                        "idx": recon_idx,
                    }
                    recon_idx += 1
                if r_passed:
                    break
                if r_sig and r_sig == recon_last_sig:
                    recon_no_move += 1
                else:
                    recon_no_move = 0
                    recon_last_sig = r_sig
                if recon_swipes < 17 and recon_no_move < 3:
                    self._swipe_down(ratio=0.68, fast=True)
                    recon_swipes += 1
                else:
                    break

            if not discovered:
                self.log_cb(f"[Uu tien {prematch_window_min}p] Khong thay tran moi nao trong {prematch_window_min}p toi.")
                return rows_out

            ranked = sorted(discovered.values(), key=lambda x: (x["tier"], x["mins"], x["idx"]))
            chosen = ranked[:max_matches]
            t1_cnt = sum(1 for x in chosen if x["tier"] == 1)
            t2_cnt = sum(1 for x in chosen if x["tier"] == 2)
            preview = ", ".join(f"{x['tran_dau']} [T{x['tier']}]" for x in chosen[:4])
            self.log_cb(
                f"Uu tien giai chinh: thay {len(discovered)} tran trong {prematch_window_min}p "
                f"-> chon top {len(chosen)} tran (T1:{t1_cnt}, T2:{t2_cnt}): {preview}"
            )
            target_keys = {x["key"] for x in chosen}
            target_norm_keys = {x["norm_key"] for x in chosen if x["norm_key"]}
            max_matches = len(chosen)
            max_swipes = max(max_swipes, 65)
            recon_prioritized = True

            if recon_swipes > 0 and not self.stop_check():
                self.restart_aiscore_app(wait_after=3.5)
                for _ in range(10):
                    try:
                        wxml = self._dump_xml()
                        if "tv_match_list_group" in wxml or "home_name" in wxml:
                            time.sleep(1.0)
                            break
                    except Exception:
                        pass
                    time.sleep(0.7)
                self._ensure_aiscore_favorites(source_mode="prematch_45m", skip_live_first=False)

        escape_backs = 0
        mismatch_retries = {}
        with ThreadPoolExecutor(max_workers=2) as pool:
            while captured_count < max_matches and no_move_swipes < 4 and total_swipes < max_swipes:
                if self.stop_check():
                    break
                list_xml = self._dump_xml()
                list_xml_chk = str(list_xml or "")
                list_xml_chk_low = list_xml_chk.lower()
                if (
                    "tv_tab_main_name" not in list_xml_chk
                    and "home_name" not in list_xml_chk
                    and "tv_match_list_group" not in list_xml_chk
                    and "hiển thị các trận đấu sắp diễn ra" not in list_xml_chk_low
                    and escape_backs < 3
                ):
                    escape_backs += 1
                    self.log_cb(f"⚠️ Chưa về danh sách trận (còn kẹt màn hình con) → bấm Back lần {escape_backs}...")
                    self.d.press("back")
                    time.sleep(0.45)
                    continue
                escape_backs = 0
                passed_prematch_window = False
                if is_prematch_45m:
                    visible_matches, passed_prematch_window, dev_clock = parse_upcoming_window_matches_from_xml(
                        list_xml,
                        window_minutes=prematch_window_min,
                    )
                    hit_upcoming_divider = False
                else:
                    visible_matches = _parse_list_matches_from_xml(list_xml, live_only=only_live)
                    hit_upcoming_divider = only_live and (
                        "Hiển thị các trận đấu sắp diễn ra" in list_xml
                        or "tv_match_list_group" in list_xml
                    )
                if any(not m.get("is_live") for m in visible_matches):
                    has_upcoming_seen = True
                raw_vis_all = _parse_list_matches_from_xml(list_xml, live_only=False)
                raw_screen_sig = tuple(m["tran_dau"].strip().lower() for m in raw_vis_all)
                screen_sig = tuple(m["tran_dau"].strip().lower() for m in visible_matches)
                progressed = False
                retry_fresh_screen = False
                skipped_here = 0

                for m in visible_matches:
                    if self.stop_check() or captured_count >= max_matches:
                        break
                    key = re.sub(r"\s+", " ", m["tran_dau"].strip().lower())
                    norm_key = _norm_match_skip_key(key)
                    if target_keys is not None and key not in target_keys and (not (norm_key and target_norm_keys and norm_key in target_norm_keys)):
                        continue
                    if target_keys is None and (not m.get("is_live")) and (not _has_valid_preview_odd(m)):
                        continue
                    if key in seen_keys or (norm_key and norm_key in seen_norm_keys):
                        skipped_here += 1
                        continue

                    mode_lbl = (
                        f"Ưu tiên {prematch_window_min}p"
                        if recon_prioritized
                        else "Tích chọn"
                        if target_keys is not None
                        else (
                            f"Trước {prematch_window_min}p"
                            if is_prematch_45m
                            else ("Live nhanh" if live_quick else ("Nhanh" if fast_mode else "Đầy đủ"))
                        )
                    )
                    if m.get("is_live") and not live_quick:
                        mode_lbl = f"{mode_lbl}+LIVE"
                    resume_prefix = f"Tiếp tục · Tổng {len(prior_rows) + captured_count + 1} | " if prior_rows else ""
                    self.log_cb(f"[{mode_lbl}] {resume_prefix}Đang mở trận ({captured_count + 1}/{max_matches}): {m['tran_dau']}")
                    self.d.click(m["tap_x"], m["tap_y"])
                    time.sleep(0.75)

                    check_xml = self._dump_xml()
                    if not _detail_xml_matches_target(check_xml, m["tran_dau"]):
                        self.log_cb(f"⚠️ Mở nhầm màn hình khác khi bấm {m['tran_dau']} → quay lại làm mới danh sách (không khóa trận).")
                        self.d.press("back")
                        time.sleep(0.6)
                        mismatch_retries[key] = mismatch_retries.get(key, 0) + 1
                        if mismatch_retries[key] >= 2:
                            seen_keys.add(key)
                            if norm_key:
                                seen_norm_keys.add(norm_key)
                        retry_fresh_screen = True
                        break

                    seen_keys.add(key)
                    if norm_key:
                        seen_norm_keys.add(norm_key)
                    progressed = True
                    captured_count += 1
                    self.log_cb(f"[{mode_lbl}] {resume_prefix}Đang chụp trận ({captured_count}/{max_matches}): {m['tran_dau']}")

                    safe_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", m["tran_dau"])[:50].strip("_")
                    folder_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_slug}"
                    match_dir = os.path.join(CAPTURES_DIR, folder_name)
                    os.makedirs(match_dir, exist_ok=True)

                    xml_map, img_paths = self._walk_match_7_stages(
                        m,
                        match_dir,
                        fast_mode=fast_mode,
                        live_quick=live_quick,
                        force_lineups=(is_prematch_45m or target_keys is not None),
                        save_images=False,
                    )
                    self.d.press("back")
                    time.sleep(0.35)

                    # Xử lý XML & tự đẩy Google Sheet song song
                    futures.append(pool.submit(_process_match, m, xml_map, img_paths))

                    # Tự động reset app AiScore sau mỗi đủ 8 trận thu thập (cộng dồn xuyên suốt các lượt quét)
                    need_reset = False
                    with _RESET_COUNTER_LOCK:
                        global _GLOBAL_MATCHES_SINCE_RESET
                        _GLOBAL_MATCHES_SINCE_RESET += 1
                        if _GLOBAL_MATCHES_SINCE_RESET >= RESET_APP_EVERY_N_MATCHES:
                            _GLOBAL_MATCHES_SINCE_RESET = 0
                            need_reset = True
                    if need_reset and not (captured_count >= max_matches and target_keys is not None):
                        self.log_cb(f"Đã thu thập đủ {RESET_APP_EVERY_N_MATCHES} trận → đang reset app AiScore giải phóng RAM...")
                        self.restart_aiscore_app(wait_after=4.0)
                        purge_all_png_captures()
                        if captured_count < max_matches and not self.stop_check():
                            self._ensure_aiscore_favorites(source_mode=source_mode, skip_live_first=skip_live_first)
                            reset_cycles += 1
                            if reset_cycles <= 5:
                                total_swipes = 0
                            expand_attempts = 0
                            has_upcoming_seen = False
                            last_screen_sig = None
                            last_raw_sig = None
                            no_move_swipes = 0
                            if is_prematch_45m or source_mode == "selected":
                                if self._expand_upcoming_group_if_needed():
                                    expand_attempts += 1
                                    self._swipe_down(0.60)
                    # Luôn đọc lại danh sách tươi với tọa độ mới nhất trước khi bấm trận kế tiếp
                    break

                if progressed or retry_fresh_screen:
                    no_move_swipes = 0
                    last_screen_sig = screen_sig
                    last_raw_sig = raw_screen_sig
                    continue

                if source_mode == "live" and hit_upcoming_divider:
                    self.log_cb("Đã hết danh sách trận Đang diễn ra (đụng nhóm trận sắp diễn ra).")
                    break

                if is_prematch_45m and passed_prematch_window:
                    self.log_cb(f"Đã quét hết toàn bộ trận bắt đầu trong {prematch_window_min} phút tới.")
                    break

                if skipped_here > 0:
                    self.log_cb(f"Đã bỏ qua {skipped_here} trận cũ trên màn hình, đang cuộn xuống tìm trận mới...")
                if is_prematch_45m or source_mode == "selected":
                    if (raw_screen_sig and raw_screen_sig == last_raw_sig) or (not raw_screen_sig and not visible_matches):
                        no_move_swipes += 1
                    else:
                        no_move_swipes = 0
                else:
                    if screen_sig == last_screen_sig or not visible_matches:
                        no_move_swipes += 1
                    else:
                        no_move_swipes = 0
                last_screen_sig = screen_sig
                last_raw_sig = raw_screen_sig

                if captured_count < max_matches and not self.stop_check() and no_move_swipes < 4:
                    list_xml_low = list_xml.lower()
                    if source_mode in ("selected", "prematch_45m") and expand_attempts < 3 and (
                        "hiển thị các trận đấu sắp diễn ra" in list_xml_low
                        or "show upcoming" in list_xml_low
                    ):
                        if self._expand_upcoming_group_if_needed(list_xml):
                            expand_attempts += 1
                            last_screen_sig = None
                            last_raw_sig = None
                            no_move_swipes = 0
                            self._swipe_down(0.60)
                            continue
                    if (is_prematch_45m or (source_mode == "selected" and skip_live_first)) and not has_upcoming_seen:
                        self._swipe_down(0.72, fast=True)
                    else:
                        self._swipe_down(0.58)
                    total_swipes += 1

            for fut in futures:
                fut.result()

        return rows_out

    def _walk_match_7_stages(self, match_meta, match_dir, fast_mode=True, live_quick=False, force_lineups=False, save_images=True):
        self._save_images = bool(save_images)
        xml_map = {}
        img_paths = []
        home = match_meta.get("home", "")
        away = match_meta.get("away", "")

        # Kiểm tra trận có đang Live hay không ngay khi vừa mở màn hình chi tiết
        entry_xml = self._dump_xml()
        hdr = parse_live_header_from_xml(entry_xml)
        is_live = bool(match_meta.get("is_live") or hdr.get("is_live"))

        # Chặng Live chuyên sâu (nếu trận đang diễn ra): Tổng quan Live + Thống kê (Trận đấu & Hiệp 1)
        x_last = entry_xml
        if is_live:
            if self._tap_top_tab(["Tổng quan", "Overview"], wait_after=0.30, cached_xml=x_last, max_swipes=1, swipe_dir="right"):
                x_tq = self._capture(match_dir, "04_tong_quan_top", xml_map, img_paths)
                if "Tấn công nguy hiểm" not in x_tq:
                    time.sleep(0.35)
                    x_tq = self._capture(match_dir, "04_tong_quan_top", xml_map, img_paths)
                x_last = x_tq

            if self._tap_top_tab(["Thống kê", "Stats"], wait_after=0.30, cached_xml=x_last, max_swipes=1):
                x_stat = self._capture(match_dir, "06b_thong_ke", xml_map, img_paths)
                if "kiểm soát bóng" not in x_stat.lower() and "Phạt góc" not in x_stat:
                    time.sleep(0.35)
                    x_stat = self._capture(match_dir, "06b_thong_ke", xml_map, img_paths)
                if "Phạt góc" not in x_stat:
                    self._swipe_down(0.28)
                    x_stat = self._capture(match_dir, "06b_thong_ke", xml_map, img_paths)
                x_last = x_stat
                # Nếu đang ở Hiệp 2 hoặc nghỉ HT, bấm thêm tab Hiệp 1 để lấy Góc H1 & Góc H2
                st_str = hdr.get("status_text") or match_meta.get("live_status") or ""
                m_min = re.search(r"(\d{1,3})", st_str)
                cur_min = int(m_min.group(1)) if m_min else 0
                if cur_min >= 45 or "HT" in st_str.upper():
                    tapped_h1 = self._tap_text_fast_xml(["Hiệp 1"], xml_str=x_stat, wait_after=0.45)
                    if not tapped_h1:
                        h1_btn = self.d(packageName=AISCORE_PKG, text="Hiệp 1")
                        if h1_btn.exists(timeout=0.5):
                            h1_btn.click()
                            time.sleep(0.45)
                            tapped_h1 = True
                    if tapped_h1:
                        x_h1 = self._capture(match_dir, "06c_thong_ke_h1", xml_map, img_paths)
                        if "Phạt góc" not in x_h1:
                            self._swipe_down(0.28)
                            x_h1 = self._capture(match_dir, "06c_thong_ke_h1", xml_map, img_paths)
                        x_last = x_h1

        def _capture_odds_with_retry(stage_key, parser_fn):
            x_cap = self._capture(match_dir, stage_key, xml_map, img_paths)
            try:
                parsed_val = parser_fn(parse_xml_texts(x_cap), is_live=is_live)
            except Exception:
                parsed_val = ""
            if "→" not in str(parsed_val or ""):
                time.sleep(0.6)
                x_cap = self._capture(match_dir, stage_key, xml_map, img_paths)
            return x_cap

        # Chặng 1: Tỷ lệ cá cược (1X2 / Kèo châu Á / Tổng bàn thắng / Tổng kèo phạt góc)
        if self._tap_top_tab(["Tỷ lệ cá cược", "Tỷ lệ", "Odds"], wait_after=0.30, cached_xml=x_last, max_swipes=1):
            x01 = _capture_odds_with_retry("01_ty_le_1x2", _parse_1x2_from_texts)
            if not _parse_1x2_from_texts(parse_xml_texts(x01), is_live=is_live):
                if self._tap_text_fast_xml(["1 X 2", "1X2"], xml_str=x01, wait_after=0.22) or self._tap_text(["1 X 2", "1X2"], timeout=0.4, wait_after=0.22):
                    x01 = _capture_odds_with_retry("01_ty_le_1x2", _parse_1x2_from_texts)
            x_last = x01
            x02 = x01
            if self._tap_text_fast_xml(["Kèo châu Á", "Châu Á", "Asian Handicap"], xml_str=x01, wait_after=0.26) or self._tap_text(["Kèo châu Á", "Châu Á", "Asian Handicap"], timeout=0.4, wait_after=0.26):
                x02 = _capture_odds_with_retry("02_keo_chau_a", _parse_ah_from_texts)
                x_last = x02
            x03 = x02
            if self._tap_text_fast_xml(["Tổng bàn thắng", "Tài/Xỉu", "Over/Under"], xml_str=x02, wait_after=0.26) or self._tap_text(["Tổng bàn thắng", "Tài/Xỉu", "Over/Under"], timeout=0.4, wait_after=0.26):
                x03 = _capture_odds_with_retry("03_tong_ban_thang", _parse_ou_from_texts)
                x_last = x03
            if is_live or not fast_mode:
                if self._tap_text_fast_xml(["Tổng kèo phạt góc", "Phạt góc", "Total Corners"], xml_str=x03, wait_after=0.26) or self._tap_text(["Tổng kèo phạt góc", "Phạt góc", "Total Corners"], timeout=0.4, wait_after=0.26):
                    x_last = self._capture(match_dir, "03b_tong_keo_phat_goc", xml_map, img_paths)

        # Nếu chọn Quét Live Nhanh (chỉ lấy diễn biến + thống kê + kèo để vào lệnh Góc v2.0 tức thì)
        if live_quick:
            with open(os.path.join(match_dir, "raw_xml_texts.json"), "w", encoding="utf-8") as f:
                json.dump(
                    {k: parse_xml_texts(v) for k, v in xml_map.items()},
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
            return xml_map, img_paths

        # Chặng 2: Tổng quan (lấy Thanh_Tich_5T + BXH_Mini + Chấn thương & treo giò; bỏ 3 vòng cuộn thừa tìm thời tiết °C)
        if self._tap_top_tab(["Tổng quan", "Overview"], wait_after=0.28, cached_xml=x_last, max_swipes=1, swipe_dir="right"):
            if not fast_mode and "04_tong_quan_top" not in xml_map:
                self._capture(match_dir, "04_tong_quan_top", xml_map, img_paths)
            self._swipe_down(0.58)
            if is_live:
                # Trận Live có khối đồ thị + thống kê khá cao nên cần cuộn thêm để xuống Chấn thương/BXH
                self._swipe_down(0.55)
            x_inj = self._capture(match_dir, "05_tong_quan_chan_thuong", xml_map, img_paths)
            if "Chấn thương" not in x_inj and "Bảng xếp hạng" not in x_inj:
                self._swipe_down(0.55)
                x_inj = self._capture(match_dir, "05b_tong_quan_thoi_tiet", xml_map, img_paths)
            x_last = x_inj

        # Chặng 3: Đội hình (chế độ Đầy đủ, Trước 35p, hoặc Tích chọn — fail-fast nếu chưa có tab Đội hình)
        if (not fast_mode or force_lineups) and self._tap_top_tab(["Đội hình", "Lineups"], wait_after=0.28, cached_xml=x_last, max_swipes=1):
            x_last = self._capture(match_dir, "06_doi_hinh", xml_map, img_paths)
            self._swipe_down(0.58)
            x_last = self._capture(match_dir, "06b_doi_hinh_duoi", xml_map, img_paths)

        # Chặng 4: H2H -> H2H (Xu hướng 10T + Góc/Thẻ + Lịch sử đối kháng kèo 1x2|%)
        if self._tap_top_tab(["H2H"], wait_after=0.30, cached_xml=x_last, max_swipes=1):
            # Chờ dữ liệu H2H tải xong bằng kiểm tra XML 2 bước (nhanh hơn exists(timeout=1.1))
            x_h2h_top = self._dump_xml()
            if "Giá trị thị trường" in x_h2h_top or ("tv_tab_fixed_title" not in x_h2h_top and "Sự nghiệp" in x_h2h_top):
                self.d.press("back")
                time.sleep(0.45)
                if self._tap_top_tab(["H2H"], wait_after=0.30, cached_xml=None, max_swipes=1):
                    x_h2h_top = self._dump_xml()
            if "Xu hướng" not in str(x_h2h_top or ""):
                time.sleep(0.25)
                x_h2h_top = self._dump_xml()
            if not fast_mode:
                xml_map["07_h2h_xu_huong"] = x_h2h_top
            # Vuốt vừa đủ để lộ trọn khối Xu hướng 10T (Trên 2.5, BTTS, Thẻ, Phạt góc)
            self._swipe_down(0.52)
            x_tr = self._capture(match_dir, "07b_h2h_xu_huong_duoi", xml_map, img_paths)
            tr_low = str(x_tr or "").lower()
            if "phạt góc" not in tr_low and "thẻ" not in tr_low and "dấu chấm hiển thị" not in tr_low:
                self._swipe_down(0.20)
                self._capture(match_dir, "07c_h2h_xu_huong_them", xml_map, img_paths)
            self._swipe_down(0.45)
            x8 = self._capture(match_dir, "08_h2h_lich_su_1x2", xml_map, img_paths) if not fast_mode else self._dump_xml()
            _, changed8 = self._ensure_odds_toggle_ex(want_on=True, cached_xml=x8)
            if not changed8:
                xml_map["09_h2h_lich_su_keo"] = x8
                x_h2h_k = x8
            else:
                x_h2h_k = self._capture(match_dir, "09_h2h_lich_su_keo", xml_map, img_paths)
            x_last = x_h2h_k

            # Chặng 5: H2H -> Đội nhà (Mật độ ngày nghỉ + Kèo 1x2|% 6 trận + Sân nhà + Giải đấu này)
            if home and self._tap_h2h_subtab(home, wait_after=0.30, cached_xml=x_h2h_k):
                if not fast_mode:
                    self._capture(match_dir, "10_doi_nha_lich_ngay", xml_map, img_paths)
                self._swipe_down(0.32)
                x11_pre = self._dump_xml()
                _, changed11 = self._ensure_odds_toggle_ex(want_on=True, cached_xml=x11_pre)
                if not changed11:
                    xml_map["11_doi_nha_gan_day_keo"] = x11_pre
                    x11 = x11_pre
                else:
                    x11 = self._capture(match_dir, "11_doi_nha_gan_day_keo", xml_map, img_paths)
                self._ensure_h2h_filters("Sân nhà", want_odds=True, cached_xml=x11)
                x_h2h_k = self._capture(match_dir, "12_doi_nha_san_nha_giai_keo", xml_map, img_paths)

            # Chặng 6: H2H -> Đội khách (Mật độ ngày nghỉ + Kèo 1x2|% 6 trận + Sân khách + Giải đấu này)
            if away and self._tap_h2h_subtab(away, wait_after=0.30, cached_xml=x_h2h_k):
                if not fast_mode:
                    self._capture(match_dir, "13_doi_khach_lich_ngay", xml_map, img_paths)
                self._swipe_down(0.32)
                x14_pre = self._dump_xml()
                _, changed14 = self._ensure_odds_toggle_ex(want_on=True, cached_xml=x14_pre)
                if not changed14:
                    xml_map["14_doi_khach_gan_day_keo"] = x14_pre
                    x14 = x14_pre
                else:
                    x14 = self._capture(match_dir, "14_doi_khach_gan_day_keo", xml_map, img_paths)
                self._ensure_h2h_filters("Sân khách", want_odds=True, cached_xml=x14)
                x_last = self._capture(match_dir, "15_doi_khach_san_khach_giai_keo", xml_map, img_paths)

        # Chặng 7: Bảng xếp hạng
        if self._tap_top_tab(["Bảng xếp hạng", "BXH", "Standings"], wait_after=0.30, cached_xml=x_last, max_swipes=1):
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
        raise RuntimeError("Chưa lưu WEBAPP_URL ở mục Cấu hình WEBAPP_URL.")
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
        "Hãy phân tích chuyên sâu các trận đấu từ app AiScore (LDPlayer) dưới đây theo dữ liệu tỷ lệ kèo, chấn thương, mật độ nghỉ và phong độ Sân nhà/Sân khách cùng giải. Lưu ý: các dòng Trên/Dưới 2.5 bàn, Dưới 4.5 thẻ, Dưới 10.5 phạt góc trong Xu hướng 10T đã được gắn nhãn [riêng từng đội, KHÔNG phải tổng 2 đội] — KHÔNG dùng số thấp để suy luận Xỉu hoặc làm căn cứ chính; chỉ tham khảo phụ khi cực hiếm cả 2 đội đều vượt mốc riêng rất cao:\n"
    ]
    for idx, r in enumerate(rows, 1):
        live_line = ""
        if r.get("Phut_Live") or r.get("Dien_Bien_Live"):
            live_line = (
                f"- ĐANG DIỄN RA: {r.get('Phut_Live','')} | Tỷ số: {r.get('Ty_So_Live','')} | "
                f"Kèo góc: {r.get('Keo_Goc_Live','')}\n"
                f"- Diễn biến Live: {r.get('Dien_Bien_Live','')}\n"
            )
        xh_tagged = _tag_single_team_trend_text(r.get("Xu_Huong_10T_Tong_Hop") or "")
        goc_tagged = _tag_single_team_trend_text(r.get("Xu_Huong_Goc_10T") or "")
        the_tagged = _tag_single_team_trend_text(r.get("Xu_Huong_The_10T") or "")
        goc_the_line = (
            f"- Góc/Thẻ 10T (tham khảo phụ, riêng từng đội): {' | '.join(x for x in (goc_tagged, the_tagged) if x)}\n"
            if (goc_tagged or the_tagged)
            else ""
        )
        blocks.append(
            f"=== TRẬN {idx}: {r.get('Tran_Dau','')} ({r.get('Giai_Dau','')}) | Giờ: {r.get('Gio_Da','')} | {r.get('Trang_Thai_Tran','')} ===\n"
            + live_line
            + f"- 1X2: {r.get('Ty_Le_1X2','')}\n"
            f"- Kèo Châu Á: {r.get('Keo_Chau_A','')} | Tài Xỉu: {r.get('Keo_Tai_Xiu','')}\n"
            f"- Thành tích 5T: {r.get('Thanh_Tich_5T','')} | BXH: {r.get('BXH_Mini','')}\n"
            f"- Chấn thương/Treo giò: {r.get('Chan_Thuong_Treo_Gio','')}\n"
            f"- Sân & Thời tiết: {r.get('San_Thoi_Tiet','')}\n"
            f"- Giai đoạn ghi bàn: {r.get('Giai_Doan_Ghi_Ban','')}\n"
            f"- Xu hướng 10T: {xh_tagged}\n"
            + goc_the_line
            + f"- Đối đầu H2H: {r.get('H2H_Doi_Khang','')}\n"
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
    parser = argparse.ArgumentParser(description="Thu thập tự động mục Yêu thích hoặc Trận Đang Diễn Ra AiScore trên LDPlayer9 và đẩy thẳng lên Google Sheet.")
    parser.add_argument("--auto", action="store_true", help="Tự quét và đẩy thẳng lên Google Sheet.")
    parser.add_argument("--live", action="store_true", help="Quét tab Đang diễn ra (Trực tiếp) trên LDPlayer9 và đẩy vào AISCORE_LIVE.")
    parser.add_argument("--full", action="store_true", help="Chế độ Đầy đủ 16+ ảnh/trận (mặc định là Nhanh).")
    parser.add_argument("--max", type=int, default=12, help="Số trận tối đa (mặc định: 12).")
    parser.add_argument("--sheet", type=str, default=DEFAULT_SHEET_NAME, help="Tên tab Google Sheet đích.")
    parser.add_argument("--webapp-url", type=str, default="", help="Google Apps Script WEBAPP_URL.")
    args = parser.parse_args()

    if not args.auto:
        print(json.dumps(check_ldplayer_status(), ensure_ascii=False, indent=2))
        return

    webapp_url = resolve_webapp_url(args.webapp_url)
    push_lock = threading.Lock()
    state = load_ldplayer_cache()
    source_mode = "live" if args.live else "favorites"
    live_quick = bool(args.live and not args.full)
    collector = LDPlayerAiScoreCollector(log_cb=lambda m: print(f"[LDPlayer] {m}"))

    live_cache_base = {"rows": []}
    if not args.live:
        import local_aiscore_sync as las
        live_cache_base = las._load_live_cache()

    def _on_match(row, rows_so_far):
        print(f">>> Đã xong trận: {row.get('Tran_Dau')} ({len(rows_so_far)} trận)")
        with push_lock:
            if source_mode != "live":
                state["rows"] = rows_so_far
                state["sheet_name"] = args.sheet
                state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if webapp_url:
                    try:
                        resp = push_ldplayer_rows_to_sheet(webapp_url, args.sheet, rows_so_far)
                        state["last_push"] = resp
                        print(f">>> Tự động đẩy Google Sheet ({args.sheet} / AISCORE_LDPLAYER): {resp}")
                    except Exception as ex:
                        print(f">>> Cảnh báo đẩy AISCORE_LDPLAYER: {ex}")
                save_ldplayer_cache(state)

            ld_det = collector.live_details_by_match.get(row.get("Tran_Dau"))
            if ld_det:
                try:
                    import local_aiscore_sync as las
                    _, parsed_live = las.normalize_aiscore_payload({"items": [ld_det]})
                    if parsed_live:
                        merged_live = las.merge_unified_live_rows(live_cache_base.get("rows"), parsed_live, "live_detail")
                        live_cache_base["rows"] = merged_live
                        live_cache = {
                            "rows": merged_live,
                            "sheet_name": args.sheet,
                            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "last_push": live_cache_base.get("last_push", ""),
                        }
                        if webapp_url:
                            resp_live = las.push_to_google_sheet(webapp_url, args.sheet, "replace_section", merged_live)
                            live_cache["last_push"] = resp_live
                            live_cache_base["last_push"] = resp_live
                            print(f">>> Tự động đẩy Diễn Biến Live ({args.sheet} / AISCORE_LIVE): {resp_live}")
                        las._save_live_cache(live_cache)
                except Exception as ex:
                    print(f">>> Cảnh báo đẩy AISCORE_LIVE: {ex}")

    rows = collector.collect_favorites(
        max_matches=args.max,
        fast_mode=not args.full,
        on_match_done=_on_match,
        source_mode=source_mode,
        live_quick=live_quick,
    )
    print(f"\n>>> HOÀN TẤT! Đã thu thập {len(rows)} trận ({'Đang diễn ra' if args.live else 'Yêu thích'}) và đồng bộ vào {args.sheet}.")


if __name__ == "__main__":
    main()
