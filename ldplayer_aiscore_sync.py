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

import json
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import datetime
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CAPTURES_DIR = os.path.join(BASE_DIR, "ldplayer_captures")
GEMINI_KEY_FILE = os.path.join(BASE_DIR, "gemini_api_key.txt")
LDPLAYER_CACHE_FILE = os.path.join(BASE_DIR, "ldplayer_cache.json")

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
    "Mat_Do_Nghi_Nha_Khach",
    "Phong_Do_San_Nha_Giai",
    "Phong_Do_San_Khach_Giai",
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
        "Mat_Do_Nghi_Nha_Khach": _join_unique(
            parse_xml_texts(xml_by_stage.get("10_doi_nha_lich_gan_day", ""))[:18]
            + parse_xml_texts(xml_by_stage.get("12_doi_khach_lich_gan_day", ""))[:18],
            380,
        ),
        "Phong_Do_San_Nha_Giai": stage_txt("11_doi_nha_san_nha_giai_keo", 450),
        "Phong_Do_San_Khach_Giai": stage_txt("13_doi_khach_san_khach_giai_keo", 450),
        "Du_Lieu_BXH": stage_txt("14_bang_xep_hang", 480),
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
        "- Mat_Do_Nghi_Nha_Khach: số ngày nghỉ từ trận trước & tới trận kế tiếp của Đội nhà vs Đội khách\n"
        "- Phong_Do_San_Nha_Giai: các trận gần đây của Đội nhà khi tick Sân nhà + Giải đấu này (kèm kèo %)\n"
        "- Phong_Do_San_Khach_Giai: các trận gần đây của Đội khách khi tick Sân khách + Giải đấu này (kèm kèo %)\n"
        "- Du_Lieu_BXH: vị trí các đội liên quan trên BXH\n"
        "- Tom_Tat_Nhan_Dinh_AI: nhận định nhanh 2-3 câu về ưu thế kèo, Tài/Xỉu, Góc & rủi ro chấn thương/xoay tua."
    )
    if match_meta and match_meta.get("tran_dau"):
        prompt += f"\nGợi ý tên trận từ danh sách Yêu thích: {match_meta['tran_dau']}."

    contents = [prompt]
    for p in screenshot_paths[:16]:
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

    def _tap_text(self, labels, timeout=1.5):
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
                    time.sleep(0.8)
                    return True
        return False

    def _check_checkbox_if_needed(self, label):
        el = self.d(textContains=label)
        if not el.exists(timeout=1.0):
            return False
        info = el.info
        if not info.get("checked", False):
            el.click()
            time.sleep(0.9)
        return True

    def _capture(self, out_dir, stage_name, xml_map, img_paths):
        xml_str = self.d.dump_hierarchy(compressed=False)
        xml_map[stage_name] = xml_str
        img_path = os.path.join(out_dir, f"{stage_name}.png")
        self.d.screenshot(img_path)
        img_paths.append(img_path)
        time.sleep(0.35)

    def _swipe_down(self, ratio=0.52):
        cx = int(self.width * 0.5)
        y1 = int(self.height * 0.78)
        y2 = int(self.height * (0.78 - ratio))
        self.d.swipe(cx, y1, cx, max(120, y2), duration=0.35)
        time.sleep(0.8)

    def _swipe_tabs_left(self):
        y = int(self.height * 0.255)
        self.d.swipe(int(self.width * 0.85), y, int(self.width * 0.20), y, duration=0.3)
        time.sleep(0.6)

    def _ensure_aiscore_favorites(self):
        cur = self.d.app_current() or {}
        pkg = cur.get("package", "")
        if "score" not in pkg.lower():
            # Tìm package AiScore đã cài
            adb_path, _ = find_ldplayer_tools()
            if adb_path:
                res = _run_quiet([adb_path, "shell", "pm", "list", "packages"])
                for line in res.stdout.splitlines():
                    if "aiscore" in line.lower():
                        pkg_name = line.split(":", 1)[-1].strip()
                        self.d.app_start(pkg_name)
                        time.sleep(3.5)
                        break

        self._tap_text(["Theo dõi", "Yêu thích", "Favorites", "Following"], timeout=2.0)
        time.sleep(1.0)

    def collect_favorites(self, max_matches=10, gemini_api_key=""):
        self.connect()
        self._ensure_aiscore_favorites()

        seen_keys = set()
        rows_out = []
        os.makedirs(CAPTURES_DIR, exist_ok=True)
        scroll_attempts = 0

        while len(rows_out) < max_matches and scroll_attempts < 6:
            if self.stop_check():
                break
            fav_xml = self.d.dump_hierarchy(compressed=False)
            visible_matches = parse_favorites_from_xml(fav_xml)
            progressed = False

            for m in visible_matches:
                if self.stop_check() or len(rows_out) >= max_matches:
                    break
                key = m["tran_dau"].lower()
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                progressed = True

                self.log_cb(f"Đang mở trận Yêu thích ({len(rows_out) + 1}/{max_matches}): {m['tran_dau']}")
                self.d.click(m["tap_x"], m["tap_y"])
                time.sleep(1.8)

                safe_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", m["tran_dau"])[:50].strip("_")
                folder_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_slug}"
                match_dir = os.path.join(CAPTURES_DIR, folder_name)
                os.makedirs(match_dir, exist_ok=True)

                xml_map, img_paths = self._walk_match_7_stages(m, match_dir)
                self.d.press("back")
                time.sleep(1.2)

                if resolve_gemini_api_key(gemini_api_key):
                    try:
                        self.log_cb(f"Đang đọc {len(img_paths)} ảnh bằng Gemini Vision: {m['tran_dau']}")
                        row = extract_with_gemini_vision(img_paths, match_meta=m, api_key=gemini_api_key)
                    except Exception as ex:
                        self.log_cb(f"Gemini Vision lỗi ({ex}), chuyển sang đọc XML cho {m['tran_dau']}")
                        row = extract_from_xml_dumps(m, xml_map, img_paths)
                        row["Tom_Tat_Nhan_Dinh_AI"] = f"Lỗi Gemini Vision: {ex}"
                else:
                    row = extract_from_xml_dumps(m, xml_map, img_paths)

                rows_out.append(row)

            if not progressed:
                scroll_attempts += 1
            else:
                scroll_attempts = 0
            self._swipe_down(0.55)

        return rows_out

    def _walk_match_7_stages(self, match_meta, match_dir):
        xml_map = {}
        img_paths = []
        home = match_meta.get("home", "")
        away = match_meta.get("away", "")

        # Chặng 1: Tỷ lệ cá cược (1X2 / Kèo châu Á / Tổng bàn thắng)
        if self._tap_text(["Tỷ lệ cá cược", "Tỷ lệ", "Odds"], timeout=1.5):
            self._tap_text(["1 X 2", "1X2"], timeout=0.8)
            self._capture(match_dir, "01_ty_le_1x2", xml_map, img_paths)
            if self._tap_text(["Kèo châu Á", "Châu Á", "Asian Handicap"], timeout=1.0):
                self._capture(match_dir, "02_keo_chau_a", xml_map, img_paths)
            if self._tap_text(["Tổng bàn thắng", "Tài/Xỉu", "Over/Under"], timeout=1.0):
                self._capture(match_dir, "03_tong_ban_thang", xml_map, img_paths)

        # Chặng 2: Tổng quan (Thành tích + BXH mini + Chấn thương & treo giò + Sân/Thời tiết)
        if self._tap_text(["Tổng quan", "Overview"], timeout=1.5):
            self._capture(match_dir, "04_tong_quan_top", xml_map, img_paths)
            self._swipe_down(0.58)
            self._capture(match_dir, "05_tong_quan_chan_thuong", xml_map, img_paths)

        # Chặng 3: Đội hình
        if self._tap_text(["Đội hình", "Lineups"], timeout=1.5):
            self._capture(match_dir, "06_doi_hinh", xml_map, img_paths)

        # Chặng 4: H2H -> H2H (Xu hướng 10T + Lịch sử đối kháng 1x2 & %)
        if self._tap_text(["H2H"], timeout=1.5):
            self._capture(match_dir, "07_h2h_xu_huong", xml_map, img_paths)
            self._swipe_down(0.60)
            self._capture(match_dir, "08_h2h_lich_su_1x2", xml_map, img_paths)
            if self._tap_text(["1x2", "%"], timeout=0.8):
                self._capture(match_dir, "09_h2h_lich_su_keo", xml_map, img_paths)

            # Chặng 5: H2H -> Đội nhà (Sân nhà + Giải đấu này + %)
            if home and self._tap_text([home, home[:8]], timeout=1.2):
                self._capture(match_dir, "10_doi_nha_lich_gan_day", xml_map, img_paths)
                self._swipe_down(0.32)
                self._check_checkbox_if_needed("Sân nhà")
                self._check_checkbox_if_needed("Giải đấu này")
                self._tap_text(["1x2"], timeout=0.6)
                self._capture(match_dir, "11_doi_nha_san_nha_giai_keo", xml_map, img_paths)

            # Chặng 6: H2H -> Đội khách (Sân khách + Giải đấu này + %)
            if away and self._tap_text([away, away[:8]], timeout=1.2):
                self._capture(match_dir, "12_doi_khach_lich_gan_day", xml_map, img_paths)
                self._swipe_down(0.32)
                self._check_checkbox_if_needed("Sân khách")
                self._check_checkbox_if_needed("Giải đấu này")
                self._tap_text(["1x2"], timeout=0.6)
                self._capture(match_dir, "13_doi_khach_san_khach_giai_keo", xml_map, img_paths)

        # Chặng 7: Bảng xếp hạng
        if not self._tap_text(["Bảng xếp hạng", "BXH", "Standings"], timeout=1.0):
            self._swipe_tabs_left()
            self._tap_text(["Bảng xếp hạng", "BXH", "Standings"], timeout=1.2)
        self._capture(match_dir, "14_bang_xep_hang", xml_map, img_paths)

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
            f"- Mật độ ngày nghỉ: {r.get('Mat_Do_Nghi_Nha_Khach','')}\n"
            f"- Phong độ Sân nhà cùng giải: {r.get('Phong_Do_San_Nha_Giai','')}\n"
            f"- Phong độ Sân khách cùng giải: {r.get('Phong_Do_San_Khach_Giai','')}\n"
            f"- Dữ liệu BXH đầy đủ: {r.get('Du_Lieu_BXH','')}\n"
            f"- AI Vision tóm tắt: {r.get('Tom_Tat_Nhan_Dinh_AI','')}\n"
        )
    return "\n".join(blocks)
