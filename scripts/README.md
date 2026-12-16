# Thư mục Scripts Điều phối (`scripts`)

**Trạng thái:** Đã triển khai CLI Giai đoạn 02 ([`run_preprocessing.py`](run_preprocessing.py)); các CLI cho Giai đoạn 03–09 đang ở trạng thái kế hoạch

## Quy ước

- Lưu các script chạy dòng lệnh mỏng (CLI entrypoints) điều phối từng bước pipeline (hiện có [`run_preprocessing.py`](run_preprocessing.py) với 7 cờ CLI: `--config`, `--local-config`, `--from-interim`, `--skip-sha256`, `--limit`, `--export-parquet`, `--no-parquet`; xem ví dụ và mã thoát tại [`../vov_data_preprocessing/README.md`](../vov_data_preprocessing/README.md)).
- Giữ phần logic xử lý cốt lõi bên trong các module `vov_*` tương ứng (`vov_data_preprocessing`, `vov_dataset`, `vov_teacher`, `vov_student`, `vov_evaluation`), không viết logic nặng trong `scripts/`.
- Tuyệt đối không hardcode URL nội bộ, thông tin xác thực hay đường dẫn máy cá nhân vào script; luôn truyền qua tham số CLI, biến môi trường hoặc tệp cấu hình cục bộ.

[Quay lại README gốc của VOV-TopicLens](../README.md)
