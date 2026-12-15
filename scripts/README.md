# Thư mục Scripts Điều phối (`scripts`)

**Trạng thái:** Đã lên kế hoạch — Điểm vào CLI cho Các Giai đoạn Tiếp theo

## Quy ước

- Lưu các script chạy dòng lệnh mỏng (CLI entrypoints) điều phối từng bước pipeline (ví dụ: chạy tiền xử lý hàng loạt, tạo bộ chia dữ liệu, chạy benchmark đánh giá).
- Giữ phần logic xử lý cốt lõi bên trong các module `vov_*` tương ứng (`vov_data_preprocessing`, `vov_dataset`, `vov_teacher`, `vov_student`, `vov_evaluation`), không viết logic nặng trong `scripts/`.
- Tuyệt đối không hardcode URL nội bộ, thông tin xác thực hay đường dẫn máy cá nhân vào script; luôn truyền qua tham số CLI, biến môi trường hoặc tệp cấu hình cục bộ.

[Quay lại README gốc của VOV-TopicLens](../README.md)
