"""Bộ kiểm thử tích hợp đầu-cuối dự kiến cho `vov_data_preprocessing.pipeline` (Giai đoạn 02 — Bước 7–8).

Các kịch bản kiểm thử sẽ triển khai (trên dữ liệu tổng hợp trong `tmp_path`):
- Chạy trọn vẹn quy trình `manifest -> interim -> processed -> summary`.
- Tái sử dụng cache `--from-interim` và phát hiện cache không tương thích.
- Cô lập đầu ra chạy thử (`--limit` và `--skip-sha256`) không ghi đè thư mục chính thức.
"""
