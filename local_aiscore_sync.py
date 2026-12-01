"""Công cụ đồng bộ dữ liệu AiScore Mobile (m.aiscore.com) từ máy cá nhân lên Google Sheet.

Chạy hoàn toàn trên máy cá nhân (không chạy cào tự động trên server GitHub Actions)
và tái sử dụng đúng WEBAPP_URL (Google Apps Script) hiện có của dự án.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
import requests

DEFAULT_SHEET_NAME = "AiScore_Mobile_Sync"
WEBAPP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webapp_url.txt")

# Đoạn JS chạy trong DevTools Console khi đang mở https://m.aiscore.com/
AISCORE_CONSOLE_SNIPPET = r"""(() => {
  const rows = [];
  const candidates = document.querySelectorAll('[class*="match"], [class*="item"], tr, li');
  const seen = new Set();
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  for (const el of candidates) {
    const txt = clean(el.innerText);
    if (!txt || txt.length < 12 || txt.length > 350) continue;
    if (!/\b\d{1,2}:\d{2}\b/.test(txt)) continue;
    if (seen.has(txt)) continue;
    seen.add(txt);
    rows.push({ raw_text: txt });
  }
  const payload = JSON.stringify({ source: location.href, captured_at: new Date().toISOString(), items: rows }, null, 2);
  copy(payload);
  console.log('Da copy ' + rows.length + ' dong tu ' + location.href + ' vao Clipboard!');
})();"""


def read_clipboard_text():
    """Đọc nội dung Clipboard trên Windows/macOS/Linux bằng thư viện chuẩn."""
    if sys.platform.startswith("win"):
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                capture_output=True, text=True, encoding="utf-8", timeout=10
            )
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
        except Exception:
            pass
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        text = root.clipboard_get()
        root.destroy()
        return text
    except Exception as ex:
        raise RuntimeError(f"Không đọc được Clipboard: {ex}")


def resolve_webapp_url(cli_url=""):
    if cli_url.strip():
        return cli_url.strip()
    env_url = os.environ.get("WEBAPP_URL", "").strip()
    if env_url:
        return env_url
    if os.path.exists(WEBAPP_FILE):
        with open(WEBAPP_FILE, "r", encoding="utf-8") as f:
            saved = f.read().strip()
            if saved:
                return saved
    return ""


def save_webapp_url(url):
    with open(WEBAPP_FILE, "w", encoding="utf-8") as f:
        f.write(url.strip() + "\n")


def _extract_odds_tokens(text):
    """Tách các nhóm số giống tỷ lệ kèo (Châu Á / Tài Xỉu / 1X2) từ dòng copy AiScore."""
    tokens = re.findall(r"(?<![:\d])([+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)(?![:\d])", text)
    return tokens


def parse_raw_line_to_row(raw_text, current_league="", scan_time=""):
    """Phân tích 1 dòng văn bản thô copy từ giao diện m.aiscore.com thành bản ghi chuẩn."""
    line = re.sub(r"\s+", " ", str(raw_text or "")).strip()
    if not line:
        return None

    time_match = re.search(r"\b(\d{1,2}:\d{2})\b", line)
    if not time_match:
        return None

    gio_da = time_match.group(1)
    after_time = line[time_match.end():].strip()

    # Nhận diện trạng thái / tỷ số phổ biến trên mobile (vd: "1 - 0", "FT", "HT", "Live 65'")
    score_match = re.search(r"\b(\d{1,2}\s*[-:]\s*\d{1,2})\b", after_time)
    ty_so = score_match.group(1).replace(" ", "") if score_match else ""

    status = "Chưa đá"
    if re.search(r"\b(FT|Finished|Kết thúc)\b", line, re.I):
        status = "FT"
    elif re.search(r"\b(HT|Half)\b", line, re.I):
        status = "HT"
    elif re.search(r"\b\d{1,3}'\b", line):
        m_min = re.search(r"\b(\d{1,3}')\b", line)
        status = f"Live {m_min.group(1)}"

    # Thử tách tên 2 đội từ phần chữ trước các chỉ số kèo
    # Hỗ trợ dạng "Team A vs Team B" hoặc phân tách theo tỷ số / từ khóa
    text_clean = after_time
    if score_match:
        text_clean = after_time[:score_match.start()] + " " + after_time[score_match.end():]
    for pat in (r"\b(FT|HT|Live)\b", r"\b\d{1,3}'\b"):
        text_clean = re.sub(pat, " ", text_clean, flags=re.I)

    odds_tokens = _extract_odds_tokens(text_clean)
    keo_tham_chieu = " | ".join(odds_tokens[-6:]) if odds_tokens else ""

    doi_nha, doi_khach = "", ""
    if " vs " in text_clean.lower():
        parts = re.split(r"\s+vs\s+", text_clean, maxsplit=1, flags=re.I)
        doi_nha = re.sub(r"\s+[-+]?\d.*$", "", parts[0]).strip(" -|")
        doi_khach = re.sub(r"\s+[-+]?\d.*$", "", parts[1]).strip(" -|")
    elif score_match:
        before_score = after_time[:score_match.start()].strip(" -|")
        after_score = after_time[score_match.end():].strip(" -|")
        after_score = re.sub(r"\s+[-+]?\d+(?:\.\d+)?(?:\s+[-+]?\d+(?:\.\d+)?)*$", "", after_score).strip(" -|")
        doi_nha = before_score
        doi_khach = after_score

    tran_dau = f"{doi_nha} vs {doi_khach}".strip() if (doi_nha and doi_khach) else text_clean[:120]

    return {
        "Thoi_Gian_Quet_VN": scan_time,
        "Nguon": "AiScore Mobile (Local)",
        "Giai_Dau": current_league,
        "Gio_Da": gio_da,
        "Trang_Thai": status,
        "Tran_Dau": tran_dau,
        "Doi_Nha": doi_nha,
        "Doi_Khach": doi_khach,
        "Ty_So": ty_so,
        "Keo_Trich_Xuat": keo_tham_chieu,
        "Noi_Dung_Goc": line[:250],
    }


def normalize_aiscore_payload(raw_content):
    """Hỗ trợ cả JSON (từ snippet Console hoặc API JSON) lẫn văn bản copy trực tiếp từ m.aiscore.com."""
    scan_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    content = (raw_content or "").strip()
    if not content:
        return []

    # 1. Thử parse JSON
    try:
        data = json.loads(content)
        items = data.get("items", data) if isinstance(data, dict) else data
        if isinstance(items, list):
            rows = []
            seen = set()
            for item in items:
                if isinstance(item, dict):
                    if "raw_text" in item:
                        parsed = parse_raw_line_to_row(
                            item["raw_text"],
                            current_league=str(item.get("league", "")),
                            scan_time=scan_time,
                        )
                        if parsed and parsed["Noi_Dung_Goc"] not in seen:
                            seen.add(parsed["Noi_Dung_Goc"])
                            rows.append(parsed)
                    else:
                        # Đã là dict có sẵn các trường
                        home = str(item.get("home") or item.get("Doi_Nha") or "").strip()
                        away = str(item.get("away") or item.get("Doi_Khach") or "").strip()
                        tran = str(item.get("Tran_Dau") or (f"{home} vs {away}".strip() if (home or away) else "")).strip()
                        rows.append({
                            "Thoi_Gian_Quet_VN": scan_time,
                            "Nguon": "AiScore Mobile (Local)",
                            "Giai_Dau": str(item.get("league") or item.get("Giai_Dau") or ""),
                            "Gio_Da": str(item.get("time") or item.get("Gio_Da") or ""),
                            "Trang_Thai": str(item.get("status") or item.get("Trang_Thai") or ""),
                            "Tran_Dau": tran,
                            "Doi_Nha": home,
                            "Doi_Khach": away,
                            "Ty_So": str(item.get("score") or item.get("Ty_So") or ""),
                            "Keo_Trich_Xuat": str(item.get("odds") or item.get("Keo_Trich_Xuat") or ""),
                            "Noi_Dung_Goc": json.dumps(item, ensure_ascii=False)[:250],
                        })
            return rows
    except json.JSONDecodeError:
        pass

    # 2. Fallback: văn bản thô copy bằng Ctrl+A / Ctrl+C trên m.aiscore.com
    rows = []
    seen = set()
    current_league = ""
    for raw_line in content.splitlines():
        clean_line = re.sub(r"\s+", " ", raw_line).strip()
        if not clean_line:
            continue
        if not re.search(r"\b\d{1,2}:\d{2}\b", clean_line):
            # Có thể là tên giải đấu nếu độ dài vừa phải và không phải menu điều hướng
            if 4 <= len(clean_line) <= 70 and not re.match(r"^(Live|All|Favorites|Football|Odds|Menu)\b", clean_line, re.I):
                current_league = clean_line
            continue
        parsed = parse_raw_line_to_row(clean_line, current_league=current_league, scan_time=scan_time)
        if parsed and parsed["Noi_Dung_Goc"] not in seen:
            seen.add(parsed["Noi_Dung_Goc"])
            rows.append(parsed)
    return rows


def push_to_google_sheet(webapp_url, sheet_name, mode, rows):
    res = requests.post(
        webapp_url,
        json={"sheet_name": sheet_name, "mode": mode, "rows": rows},
        timeout=60,
    )
    res.raise_for_status()
    return res.text


def main():
    parser = argparse.ArgumentParser(
        description="Đồng bộ dữ liệu AiScore Mobile từ máy cá nhân lên Google Sheet qua WEBAPP_URL."
    )
    parser.add_argument("--from-clipboard", action="store_true", help="Đọc dữ liệu đã copy từ m.aiscore.com trong Clipboard.")
    parser.add_argument("--from-file", type=str, default="", help="Đọc dữ liệu từ file .json hoặc .txt đã lưu.")
    parser.add_argument("--print-snippet", action="store_true", help="In đoạn JS snippet để dán vào Console trên m.aiscore.com.")
    parser.add_argument("--webapp-url", type=str, default="", help="Google Apps Script WEBAPP_URL.")
    parser.add_argument("--save-url", action="store_true", help="Lưu --webapp-url vào webapp_url.txt để dùng cho các lần sau.")
    parser.add_argument("--sheet", type=str, default=DEFAULT_SHEET_NAME, help=f"Tên tab Google Sheet đích (mặc định: {DEFAULT_SHEET_NAME}).")
    parser.add_argument("--mode", choices=["replace", "append"], default="replace", help="Chế độ ghi Google Sheet.")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ hiển thị kết quả phân tích, không gửi lên Google Sheet.")
    args = parser.parse_args()

    if args.save_url and args.webapp_url.strip():
        save_webapp_url(args.webapp_url)
        print(f"Đã lưu WEBAPP_URL vào {WEBAPP_FILE}")

    if args.print_snippet or (not args.from_clipboard and not args.from_file):
        print("=== ĐOẠN JS COPY DỮ LIỆU TỪ m.aiscore.com ===")
        print("1) Mở https://m.aiscore.com/ trên Chrome/Edge (hoặc F12 -> bật chế độ điện thoại).")
        print("2) Vào tab Console, dán đoạn mã dưới đây và nhấn Enter (dữ liệu sẽ tự copy vào Clipboard):")
        print()
        print(AISCORE_CONSOLE_SNIPPET)
        print()
        print("3) Quay lại terminal và chạy:")
        print("   python local_aiscore_sync.py --from-clipboard")
        if not args.from_clipboard and not args.from_file:
            return

    if args.from_file:
        with open(args.from_file, "r", encoding="utf-8") as f:
            raw_content = f.read()
    else:
        raw_content = read_clipboard_text()

    rows = normalize_aiscore_payload(raw_content)
    if not rows:
        print("Không tìm thấy dòng trận đấu hợp lệ nào từ dữ liệu đầu vào.")
        sys.exit(1)

    print(f">>> Đã phân tích {len(rows)} trận từ AiScore Mobile.")
    if args.dry_run:
        print(json.dumps(rows[:5], ensure_ascii=False, indent=2))
        return

    webapp_url = resolve_webapp_url(args.webapp_url)
    if not webapp_url:
        print("Chưa có WEBAPP_URL. Truyền qua --webapp-url \"https://script.google.com/...\" --save-url hoặc đặt biến môi trường WEBAPP_URL.")
        sys.exit(1)

    resp_text = push_to_google_sheet(webapp_url, args.sheet, args.mode, rows)
    print(f"Đồng bộ Google Sheet ({args.sheet}): {resp_text}")


if __name__ == "__main__":
    main()
