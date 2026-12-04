# Hướng dẫn thu thập AiScore Live & Diễn biến Tài/Xỉu Góc

## 1. Tự động trên GitHub Actions (`auto_sync_cloud.py` - 100% miễn phí)
Chạy theo lịch (kèm `23:15` & `02:00` giờ VN) để đẩy sang `Fair_Odds_Python` và `ESPN_Giai_Cup_Va_Chi_Tiet`.

---

## 2. Thu thập các trận ĐANG DIỄN RA (Live) & Soi Tài/Xỉu Góc (`Dong_Bo_AiScore.bat`)

### Cài đặt 1 lần
1. Nhấp đúp **`Dong_Bo_AiScore.bat`** để mở giao diện `http://127.0.0.1:8765`.
2. Kéo nút **`📌 Kéo lên Bookmark: AiScore Live Góc`** lên thanh Dấu trang của trình duyệt.

### Cách dùng khi có trận đang đá (Live)
- **Bước A — Lọc toàn bộ các trận đang diễn ra:**
  1. Mở `https://www.aiscore.com/` → bấm nút Bookmark **`AiScore Live Góc`**.
  2. Bookmark chỉ lấy các trận **đang đá (`Live`)**, bỏ qua trận chưa đá & đã kết thúc, gom đủ 4 kèo (kèm `Keo_Goc_Live`, `Phat_Goc_H_A`, `Du_Phong_Goc_90`, `Link_Tran`) và đẩy vào tab **`AiScore_Live_Goc`**.
- **Bước B — Lấy chi tiết diễn biến trận đấu để dự đoán Tài/Xỉu Góc:**
  1. Bấm mở `Link_Tran` của trận đang đá bạn quan tâm (`https://www.aiscore.com/match-...`).
  2. Bấm chính nút Bookmark **`AiScore Live Góc`** đó ngay trên trang chi tiết trận.
  3. Tool tự đọc: **Góc H1 / H2 / Tổng**, **Attacks**, **Dangerous Attacks (`DA/phút`)**, **Sút trúng/trượt/bị chặn**, **Kiểm soát bóng**, **Thẻ vàng/đỏ**, **Kèo Góc Mở → Trước trận → Live**, **Sự kiện chính**, và tính sẵn **`Du_Phong_Goc_90`** + **`Goi_Y_Tai_Xiu_Goc`** → đẩy nối tiếp vào tab **`AiScore_Live_Chi_Tiet`**!
