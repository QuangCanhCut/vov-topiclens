# Thư mục Schema Dữ liệu (`schemas`)

**Trạng thái:** Đã lên kế hoạch — Hợp đồng Dữ liệu cho các Giai đoạn 02, 05, 06 và 08

## Tổng quan

`schemas/` sẽ lưu trữ các định nghĩa JSON Schema (và/hoặc đặc tả Pydantic) quy định cấu trúc dữ liệu chuẩn giữa các bước trong pipeline:

- **Schema Bản ghi Tiền xử lý**: Văn bản transcript đã chuẩn hóa, cờ hiện diện tệp, `local_key`, `duplicate_cluster_id` và chỉ số chất lượng.
- **Schema Gán nhãn Thủ công**: Mã người gán nhãn (ẩn danh), `primary_topic`, `secondary_topics`, `content_type`, cờ không chắc chắn và trạng thái phân xử.
- **Schema Đầu ra Teacher**: Phản hồi JSON có cấu trúc gồm `primary_topic`, `secondary_topics`, độ tin cậy/giải thích, tên mô hình và `prompt_version`.
- **Schema Manifest Chia tập**: Phiên bản tập dữ liệu, số lượng mẫu từng phân vùng, phân bố lớp và checksum xác minh không rò rỉ.

Tài liệu schema và fixture kiểm thử chỉ được phép dùng ví dụ tổng hợp (synthetic).

[Quay lại README gốc của VOV-TopicLens](../README.md)
