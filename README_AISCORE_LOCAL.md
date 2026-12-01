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

## 2. Bổ sung dữ liệu từ AiScore bản điện thoại (`Dong_Bo_AiScore.bat`)

### Cách dùng nhanh nhất (không cần gõ lệnh)
1. Nhấp đúp file **`Dong_Bo_AiScore.bat`** trong thư mục dự án. Trình duyệt sẽ tự mở giao diện công cụ tại `http://127.0.0.1:8765`.
2. **Bước 1 (làm 1 lần):** Dán link Google Apps Script `WEBAPP_URL` (giống với Secret `WEBAPP_URL` trên GitHub) vào ô cấu hình rồi bấm **Lưu WEBAPP_URL**.
3. **Bước 2:** Kéo nút **Lấy AiScore** lên thanh Dấu trang (Bookmark Bar) của trình duyệt.
4. Mở `https://m.aiscore.com/`, bấm nút Bookmark vừa kéo (hoặc `Ctrl+A` -> `Ctrl+C` danh sách trận), rồi quay lại giao diện công cụ bấm **1. Đọc từ Clipboard & Phân tích** -> **2. Đẩy lên Google Sheet**.

### Các chế độ dòng lệnh (tùy chọn)
- Theo dõi Clipboard tự động (copy ở `m.aiscore.com` là tự đẩy):
  ```powershell
  python local_aiscore_sync.py --watch
  ```
- Đẩy nhanh 1 lần từ Clipboard:
  ```powershell
  python local_aiscore_sync.py --from-clipboard
  ```
- Xem trước không gửi lên Sheet:
  ```powershell
  python local_aiscore_sync.py --from-clipboard --dry-run
  ```
