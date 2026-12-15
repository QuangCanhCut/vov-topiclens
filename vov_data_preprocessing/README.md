# VOV Data Preprocessing (`vov_data_preprocessing`)

**Trạng thái:** Đã lên kế hoạch — Giai đoạn 02 của [VOV-TopicLens](../README.md)

## Tổng quan

`vov_data_preprocessing` sẽ chuyển đổi dữ liệu thô đã tải trong `vov_data_collector/data/` (truy cập chỉ đọc) thành các bản ghi JSONL đã kiểm định, chuẩn hóa, khử trùng lặp và đúng schema tại `data/interim/` và `data/processed/`.

## Trách nhiệm Dự kiến

1. **Trích xuất văn bản DOCX**: Đọc sạch nội dung đoạn văn và bảng từ các tệp DOCX `original` (ASR) và `edited` mà không làm thay đổi tệp gốc.
2. **Chuẩn hóa Unicode**: Chuẩn hóa toàn bộ văn bản về chuẩn Unicode NFC nhằm loại bỏ tình trạng lẫn lộn dấu tiếng Việt tổ hợp (NFD) và dựng sẵn (NFC).
3. **Chuẩn hóa văn bản tiếng Việt**: Làm sạch khoảng trắng thừa, ký tự điều khiển, dấu câu và đoạn văn bản mẫu không mang nội dung chủ đề, đồng thời giữ nguyên tín hiệu ngữ nghĩa phát thanh.
4. **Phát hiện tài liệu rỗng và hỏng**: Đánh dấu các transcript rỗng, lỗi cấu trúc XML/ZIP, lỗi mã hóa ký tự hoặc tài liệu quá ngắn.
5. **Phát hiện trùng lặp chính xác và gần đúng**: Tính mã băm nội dung (trùng lặp chính xác) và phân cụm độ tương đồng mờ / MinHash (trùng lặp gần đúng) để gán `duplicate_cluster_id` trước mọi bước chia tập dữ liệu.
6. **Căn chỉnh bản gốc và bản đã sửa**: Ghép cặp transcript ASR `original` với transcript `edited` có cùng `local_key` và tính chỉ số sai khác văn bản.
7. **Đánh giá chất lượng transcript**: Tính các chỉ số chất lượng heuristic (số ký tự, số từ, tỷ lệ lặp từ, tỷ lệ token không thuộc tiếng Việt, khoảng cách chỉnh sửa khi có bản đã sửa).
8. **Kiểm tra hợp lệ metadata**: Đối chiếu trường metadata từ manifest, kiểm tra SHA-256 và sự tồn tại của các tệp theo cặp.
9. **Sinh tập dữ liệu JSONL**: Xuất tập dữ liệu JSONL có phiên bản và an toàn bảo mật ra `data/interim/` và `data/processed/`.

## Minh họa Schema Đầu ra (Dữ liệu Tổng hợp)

```json
{
  "record_id": "rec_0001_synthetic",
  "local_key": "000000000000000000000000",
  "duplicate_cluster_id": "dup_0001",
  "has_original_docx": true,
  "has_edited_docx": true,
  "has_audio": true,
  "original_text": "Bản tin thời sự tổng hợp về tình hình sản xuất nông nghiệp tại đồng bằng sông Cửu Long.",
  "edited_text": "Bản tin thời sự tổng hợp về tình hình sản xuất nông nghiệp tại Đồng bằng sông Cửu Long.",
  "quality_flags": [],
  "char_count_original": 87
}
```

> **Lưu ý:** Chưa có mã nguồn tiền xử lý nào được triển khai ở giai đoạn khởi tạo. Mọi tệp dữ liệu đầu ra phải giữ cục bộ và bị loại trừ khỏi Git.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
