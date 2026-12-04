# Hướng dẫn thu thập CHỈ TRẬN ĐANG DIỄN RA (Live) & Diễn biến Tài/Xỉu Góc

## Nguyên tắc
- Bỏ qua toàn bộ trận chuẩn bị diễn ra (`Scheduled`) và trận đã kết thúc (`FT`).
- Tự động nhấn/mở **từng trận đang diễn ra** để lấy **Tỷ lệ cầm bóng (`%`)**, **Tấn công**, **Tấn công nguy hiểm (`DA/phút`)**, **Sút trúng/trượt/bị chặn**, **Góc H1/H2**, **Thẻ vàng/đỏ**, **Kèo Góc Mở/Live**, **Sự kiện chính**, và **Gợi ý Tài/Xỉu Góc**, rồi gộp vào **1 tab duy nhất: `AiScore_Live_Goc`** trên Google Sheet.

---

## Cách dùng nhanh (1 click tự vào từng trận)
1. Chạy giao diện cục bộ (`Dong_Bo_AiScore.bat` hoặc `http://127.0.0.1:8765`), kéo nút Bookmark **`📌 Kéo lên Bookmark: AiScore Live Góc`** mới nhất lên thanh dấu trang.
2. Mở `https://www.aiscore.com/` (chuyển sang tab `Live` nếu cần) → bấm nút Bookmark **`AiScore Live Góc`** **1 lần duy nhất**:
   - Công cụ lọc toàn bộ các trận đang Live ở danh sách ngoài, sau đó **tự động mở lần lượt từng trận Live** trong 1 tab phụ dùng lại (`aiscore_detail_worker`) để vào đọc sâu diễn biến bên trong rồi tự đóng tab phụ khi xong.
   - Nếu trình duyệt chặn Popup ở lần đầu, bấm nút xanh **`🚀 Tự động vào từng trận`** hiện ở góc trên phải màn hình AiScore (hoặc chọn **Cho phép cửa sổ bật lên** cho `aiscore.com`).
3. Bạn có thể bấm **`⏹️ Dừng quét & Đẩy Google Sheet ngay`** bất cứ lúc nào trên HUD nếu muốn dừng sớm mà vẫn lưu các trận đã quét.
