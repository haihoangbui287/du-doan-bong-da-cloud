# Hướng dẫn đồng bộ thống nhất vào sheet `Fair_Odds_Python`

## Nguyên tắc
- **Không tạo thêm sheet mới:** toàn bộ dữ liệu từ GitHub Actions (ESPN + Football-Data) và AiScore Live được xếp nối tiếp từ trên xuống dưới trong **1 sheet duy nhất: `Fair_Odds_Python`**:
  1. `[SECTION:FAIR_ODDS]`: Fair Odds & Edge trước trận (`auto_sync_cloud.py`)
  2. `[SECTION:ESPN_CUP]`: Các trận Cúp & trận sát giờ 24h (`auto_sync_cloud.py`)
  3. `[SECTION:AISCORE_LIVE]`: Chỉ các trận đang diễn ra (Live) & diễn biến soi Tài/Xỉu Góc (`local_aiscore_sync.py`)
- Mỗi nguồn chỉ cập nhật đúng khối `[SECTION:...]` của mình, không ghi đè làm mất khối kia.

---

## Cách dùng nhanh AiScore Live (1 click tự vào từng trận)
1. Chạy giao diện cục bộ (`Dong_Bo_AiScore.bat` hoặc `http://127.0.0.1:8765`), kéo nút Bookmark **`📌 Kéo lên Bookmark: AiScore Live Góc`** mới nhất lên thanh dấu trang.
2. Mở `https://www.aiscore.com/` (chuyển sang tab `Live` nếu cần) → bấm nút Bookmark **`AiScore Live Góc`** **1 lần duy nhất**:
   - Công cụ lọc toàn bộ các trận đang Live ở danh sách ngoài (bỏ qua trận chưa đá & FT), sau đó **tự động mở lần lượt từng trận Live** trong 1 tab phụ dùng lại (`aiscore_detail_worker`) để vào đọc sâu **tỷ lệ cầm bóng (`%`), tấn công, tấn công nguy hiểm (`DA/phút`), sút trúng/trượt/bị chặn, góc H1/H2, kèo góc Mở/Live** rồi tự đóng tab phụ khi xong.
   - Nếu trình duyệt chặn Popup ở lần đầu, bấm nút xanh **`🚀 Tự động vào từng trận`** hiện ở góc trên phải màn hình AiScore (hoặc chọn **Cho phép cửa sổ bật lên** cho `aiscore.com`).
3. Bạn có thể bấm **`⏹️ Dừng quét & Đẩy Google Sheet ngay`** bất cứ lúc nào trên HUD nếu muốn dừng sớm mà vẫn lưu các trận đã quét.
