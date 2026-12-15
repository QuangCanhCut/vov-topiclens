"""Bộ kiểm thử dự kiến cho `vov_data_preprocessing.io_manifest` (Giai đoạn 02 — Bước 2).

Các kịch bản kiểm thử sẽ triển khai (chỉ dùng dữ liệu tổng hợp):
- Đọc `manifest.jsonl` chỉ đọc, cắt theo `--limit` và tính SHA-256 tệp manifest.
- Phát hiện và từ chối trùng lặp `local_key` / `record_id` (không âm thầm ghi đè).
- Ánh xạ đủ 4 trạng thái `FileVerificationState` cho `ok`, `unavailable`, `error`, `missing`,
  thiếu tệp trên đĩa, sai dung lượng `bytes`, sai `sha256` và chế độ `--skip-sha256`.
- Trích xuất an toàn `existing_category` từ `visible_cells` theo chỉ số cấu hình.
"""
