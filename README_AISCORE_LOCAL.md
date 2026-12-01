# Hướng dẫn đồng bộ dữ liệu miễn phí & AiScore Mobile lên Google Sheet

## 1. Tự động trên GitHub Actions (`auto_sync_cloud.py` - 100% miễn phí)
`auto_sync_cloud.py` chạy tự động theo lịch trên GitHub Actions và đẩy lên tab **`Fair_Odds_Python`** (không tốn phí API):
- **Kèo thị trường chi tiết từ ESPN** (Chuyển sang hệ thập phân Decimal):
  - `Nha_Cai_Tham_Chieu`
  - `Mkt_1X2_Odds` (kèm biến động Open -> Close nếu thay đổi)
  - `Mkt_Keo_Chap` (kèo chấp châu Á + odds 2 đầu)
  - `Mkt_Tai_Xiu` (mốc Tài/Xỉu + odds Over/Under)
  - `Edge_Value_%` (chênh lệch xác suất Fair của mô hình trừ Implied Prob của nhà cái)
- **Thống kê phong độ & góc/sút miễn phí** từ lịch sử ESPN + Football-Data.co.uk:
  - `Phong_Do_5T`: 5 trận gần nhất (W/D/L) của Đội Nhà & Đội Khách
  - `TB_Goc_5T`: trung bình phạt góc 5 trận gần nhất
  - `TB_SOT_5T`: trung bình sút trúng đích 5 trận gần nhất

---

## 2. Bổ sung dữ liệu từ AiScore bản điện thoại (`local_aiscore_sync.py`)
Chạy trực tiếp trên máy Windows cá nhân (không bị chặn IP datacenter như GitHub Actions) và đẩy vào tab **`AiScore_Mobile_Sync`** trên cùng Google Sheet qua `WEBAPP_URL`.

### Bước 1: Lưu `WEBAPP_URL` 1 lần trên máy cá nhân
Lấy đúng đường dẫn Google Apps Script `WEBAPP_URL` bạn đã cấu hình trong GitHub Secrets và lưu lại:
```powershell
python local_aiscore_sync.py --webapp-url "https://script.google.com/macros/s/YOUR_ID/exec" --save-url
```
*(File `webapp_url.txt` chỉ lưu cục bộ trên máy bạn, không nên commit lên GitHub.)*

### Bước 2: Lấy dữ liệu từ `m.aiscore.com`
Mở `https://m.aiscore.com/` trên trình duyệt Chrome/Edge của bạn (có thể bấm `F12` -> bật chế độ điện thoại để hiện đầy đủ cột).

- **Cách nhanh nhất (Console Snippet)**:
  1. Chạy `python local_aiscore_sync.py --print-snippet` để xem đoạn JS.
  2. Dán đoạn JS đó vào tab **Console** (`F12`) trên trang `m.aiscore.com` và nhấn `Enter` (trình duyệt tự copy toàn bộ trận đang hiển thị vào Clipboard).
  3. Chạy lệnh đẩy sang Google Sheet:
     ```powershell
     python local_aiscore_sync.py --from-clipboard
     ```

- **Cách không cần F12**: Bôi đen/Ctrl+A rồi Ctrl+C trực tiếp danh sách trận trên trang `m.aiscore.com`, sau đó chạy:
  ```powershell
  python local_aiscore_sync.py --from-clipboard
  ```

### Tùy chọn thêm
- Xem trước dữ liệu trước khi gửi: `python local_aiscore_sync.py --from-clipboard --dry-run`
- Đọc từ file `.txt` hoặc `.json`: `python local_aiscore_sync.py --from-file aiscore.json`
- Ghi nối tiếp thay vì ghi đè: `python local_aiscore_sync.py --from-clipboard --mode append`
