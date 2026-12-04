# Hướng dẫn thu thập CHỈ TRẬN ĐANG DIỄN RA (Live) & Diễn biến Tài/Xỉu Góc

## Nguyên tắc
- Bỏ qua toàn bộ trận chuẩn bị diễn ra (`Scheduled`) và trận đã kết thúc (`FT`).
- Gộp cả danh sách trận Live lẫn diễn biến chi tiết trong trận vào **1 tab duy nhất: `AiScore_Live_Goc`** trên Google Sheet.

---

## Cách dùng nhanh (2 bước)
1. **Lọc danh sách trận đang diễn ra:**
   - Mở `https://www.aiscore.com/` → bấm nút Bookmark **`📌 Kéo lên Bookmark: AiScore Live Góc`**.
   - Bảng **`AiScore_Live_Goc`** sẽ chỉ ghi các trận đang đá (kèm Phút, Tỷ số FT/HT, Góc hiện tại, Kèo Góc/Châu Á/Tài Xỉu/1X2, `Link_Tran`).
2. **Bổ sung diễn biến chi tiết vào đúng từng trận Live:**
   - Trên giao diện `http://127.0.0.1:8765`, bấm nút vàng **`Mở trận chưa có diễn biến (tối đa 4)`** (hoặc bấm `Mở trận ↗` ở dòng trận bạn chọn).
   - Ở mỗi tab trận vừa mở, bấm chính nút Bookmark **`AiScore Live Góc`** 1 cái → toàn bộ **Góc H1/H2**, **Attacks**, **Dangerous Attacks (`DA/phút`)**, **Sút trúng/trượt/bị chặn**, **Kiểm soát bóng**, **Thẻ vàng/đỏ**, **Kèo Góc Mở/Live**, **Sự kiện chính**, và **Gợi ý Tài/Xỉu Góc** sẽ tự gộp thẳng vào đúng dòng trận đó trên Google Sheet **`AiScore_Live_Goc`**.
