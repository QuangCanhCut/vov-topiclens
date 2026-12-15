# Thư mục Cấu hình (`configs`)

Thư mục này lưu giữ các tệp cấu hình mẫu sạch, được theo dõi phiên bản trên Git cho dự án VOV-TopicLens.

## Quy ước Sử dụng

- **Tệp mẫu được theo dõi (Tracked templates)**: Đặt tên theo mẫu `*.example.yaml` (ví dụ: [`project.example.yaml`](project.example.yaml)).
- **Cấu hình cục bộ (Ignored)**: Lưu các thiết lập riêng của máy hoặc thông số nhạy cảm vào `configs/local.yaml`, `configs/*.local.yaml` hoặc tệp `.env` ở thư mục gốc. Tất cả các tệp cục bộ đều được loại trừ trong [`.gitignore`](../.gitignore).
- **Bảo mật**: Tuyệt đối không commit URL nội bộ, token xác thực, API key, đường dẫn cá nhân trên máy cục bộ hay dữ liệu mẫu thật vào các tệp cấu hình mẫu.

[Quay lại README gốc của VOV-TopicLens](../README.md)
