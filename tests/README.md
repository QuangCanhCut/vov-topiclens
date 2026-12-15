# Bộ Kiểm thử (`tests`)

**Trạng thái:** Đã khởi tạo — Sẵn sàng cho unit test và integration test khi triển khai các module

## Quy tắc Kiểm thử và Bảo mật

1. **Chỉ Dùng Dữ liệu Tổng hợp (Synthetic Fixtures)**: Toàn bộ dữ liệu kiểm thử đưa lên Git phải là dữ liệu giả lập nhỏ, được rà soát kỹ (ví dụ đặt trong `tests/fixtures/synthetic/`).
2. **Cấm Truy cập Dữ liệu Thật**: Kiểm thử tự động tuyệt đối **không** được đọc `vov_data_collector/data/`, `data/`, `selectors.json`, `state.sqlite3` hoặc `manifest.jsonl`.
3. **Bảo toàn Collector**: Mọi test tương lai cho `vov_data_collector` chỉ được phép chạy trên trang HTML giả lập / mock Playwright và thư mục tạm, không làm ảnh hưởng đến crawler đang hoạt động.
4. **Công cụ chạy test**: Sử dụng `pytest` (khai báo tại [`../requirements-dev.txt`](../requirements-dev.txt)).

[Quay lại README gốc của VOV-TopicLens](../README.md)
