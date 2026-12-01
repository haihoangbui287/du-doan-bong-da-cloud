# Hướng dẫn đồng bộ dữ liệu miễn phí & AiScore lên Google Sheet

## 1. Tự động trên GitHub Actions (`auto_sync_cloud.py` - 100% miễn phí)
`auto_sync_cloud.py` chạy tự động theo lịch trên GitHub Actions và đẩy lên tab **`Fair_Odds_Python`** (không tốn phí API):
- **Kèo thị trường chi tiết từ ESPN** (Chuyển sang hệ thập phân Decimal):
  - `Nha_Cai_Tham_Chieu`, `Mkt_1X2_Odds`, `Mkt_Keo_Chap`, `Mkt_Tai_Xiu`, `Edge_Value_%`
- **Thống kê phong độ & góc/sút miễn phí** từ lịch sử ESPN + Football-Data.co.uk:
  - `Phong_Do_5T`, `TB_Goc_5T`, `TB_SOT_5T`

---

## 2. Đồng bộ 1-Click từ `https://www.aiscore.com/` (`Dong_Bo_AiScore.bat`)

### Cài đặt 1 lần duy nhất
1. Nhấp đúp file **`Dong_Bo_AiScore.bat`** trong thư mục dự án để mở giao diện `http://127.0.0.1:8765`.
2. Dán `WEBAPP_URL` ở Bước 1 rồi bấm **Lưu WEBAPP_URL** (nếu đã báo xanh sẵn thì bỏ qua).
3. Kéo nút **`📌 Kéo lên Bookmark: Lấy AiScore 1-Click`** lên thanh Dấu trang của trình duyệt.

### Sử dụng hằng ngày (chỉ 1 lần bấm)
1. Đảm bảo **`Dong_Bo_AiScore.bat`** đang mở.
2. Mở **`https://www.aiscore.com/`** (có thể bấm tab **All** nếu muốn lấy cả ngày, hoặc để mặc định).
3. Bấm **1 cái** vào nút Bookmark **`📌 Kéo lên Bookmark: Lấy AiScore 1-Click`** trên thanh Dấu trang.
4. Chờ ~6–10 giây: nút Bookmark sẽ **tự cuộn từ đầu đến cuối trang**, **tự chuyển qua cả 4 mục (`1 X 2`, `Asian Handicap`, `Total Goals`, `Total Corners`)** rồi **tự động đẩy toàn bộ lên tab `AiScore_Mobile_Sync`** trên Google Sheet!
