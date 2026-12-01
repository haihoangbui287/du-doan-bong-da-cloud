# Hướng dẫn đồng bộ dữ liệu miễn phí & AiScore lên Google Sheet

## 1. Tự động trên GitHub Actions (`auto_sync_cloud.py` - 100% miễn phí)
`auto_sync_cloud.py` chạy tự động theo lịch trên GitHub Actions và đẩy lên tab **`Fair_Odds_Python`** (không tốn phí API):
- **Kèo thị trường chi tiết từ ESPN** (Chuyển sang hệ thập phân Decimal):
  - `Nha_Cai_Tham_Chieu`, `Mkt_1X2_Odds`, `Mkt_Keo_Chap`, `Mkt_Tai_Xiu`, `Edge_Value_%`
- **Thống kê phong độ & góc/sút miễn phí** từ lịch sử ESPN + Football-Data.co.uk:
  - `Phong_Do_5T`, `TB_Goc_5T`, `TB_SOT_5T`

---

## 2. Lấy dữ liệu trực tiếp từ `https://www.aiscore.com/` (`Dong_Bo_AiScore.bat`)

### Cách dùng nhanh nhất
1. Nhấp đúp file **`Dong_Bo_AiScore.bat`** trong thư mục dự án. Trình duyệt sẽ tự mở giao diện công cụ tại `http://127.0.0.1:8765`.
2. **Bước 1 (chỉ làm 1 lần):** Nếu chưa có `WEBAPP_URL`, dán link Google Apps Script rồi bấm **Lưu WEBAPP_URL**.
3. **Bước 2:** Kéo nút **📌 Kéo lên Bookmark: Lấy AiScore** lên thanh Dấu trang (Bookmark Bar).
4. Mở **`https://www.aiscore.com/`** (chọn tab **All** hoặc cuộn xuống các trận cần lấy) → bấm nút Bookmark vừa kéo.
5. Quay lại giao diện công cụ bấm **1. Đọc từ Clipboard (Bảng mới)** → kiểm tra bảng đầy đủ cột (`Giải đấu`, `Giờ`, `Trạng thái`, `Trận đấu`, `FT`, `HT`, `Góc`, `1X2`, `Châu Á`, `Tài/Xỉu`, `Kèo Góc`) → bấm **2. Đẩy lên Google Sheet**.

### Mẹo gộp nhiều loại kèo cho cùng trận đấu
1. Trên `https://www.aiscore.com/`, để **Odds markets = `1 X 2`** → bấm Bookmark → ở công cụ bấm **1. Đọc từ Clipboard (Bảng mới)**.
2. Đổi **Odds markets** trên `aiscore.com` sang **`Asian Handicap`** (hoặc **`Total Goals`**, **`Total Corners`**) → bấm Bookmark lại → ở công cụ bấm nút vàng **`+ Gộp thêm kèo từ Clipboard`**.
3. Cuối cùng bấm **2. Đẩy lên Google Sheet** để đẩy bảng tổng hợp đầy đủ các loại kèo sang tab `AiScore_Mobile_Sync`.
