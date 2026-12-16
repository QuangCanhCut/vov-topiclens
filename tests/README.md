# Bộ Kiểm thử (`tests`)

**Trạng thái:** Đang triển khai — Đã hoàn tất bộ kiểm thử Giai đoạn 02 (`tests/preprocessing/`) 100% trên dữ liệu tổng hợp; các giai đoạn sau ở trạng thái kế hoạch

## Quy tắc Kiểm thử và Bảo mật

1. **Chỉ Dùng Dữ liệu Tổng hợp (Synthetic Fixtures)**: Toàn bộ dữ liệu kiểm thử đưa lên Git phải là dữ liệu giả lập nhỏ, được rà soát kỹ (ví dụ đặt trong `tests/fixtures/synthetic/`).
2. **Cấm Truy cập Dữ liệu Thật**: Kiểm thử tự động tuyệt đối **không** được đọc `vov_data_collector/data/`, `data/`, `selectors.json`, `state.sqlite3` hoặc `manifest.jsonl`.
3. **Bảo toàn Collector**: Mọi test tương lai cho `vov_data_collector` chỉ được phép chạy trên trang HTML giả lập / mock Playwright và thư mục tạm, không làm ảnh hưởng đến crawler đang hoạt động.
4. **Công cụ chạy test**: Sử dụng `pytest` trong `.venv/` tại gốc dự án (khai báo tại [`../requirements-dev.txt`](../requirements-dev.txt)). Xem ma trận kiểm định chi tiết Bước 01–07 tại [`../vov_data_preprocessing/README.md`](../vov_data_preprocessing/README.md#4-ma-tr%E1%BA%ADn-ki%E1%BB%83m-%C4%91%E1%BB%8Bnh-b%C6%B0%E1%BB%9Bc-0107-d%E1%BB%AF-li%E1%BB%87u-t%E1%BB%95ng-h%E1%BB%A3p).

[Quay lại README gốc của VOV-TopicLens](../README.md)
