# Phương pháp Nghiên cứu — VOV-TopicLens

**Trạng thái:** Bản thiết kế Phương pháp Dự kiến (Các giai đoạn 02–09 chưa triển khai)

## 1. Quy trình Thực nghiệm Tổng thể

```text
GĐ 01: Thu thập ──▶ GĐ 02: Tiền xử lý & Khử trùng lặp ──▶ GĐ 03: EDA
                                                              │
                                                              ▼
GĐ 05: Chia tập chống rò rỉ ◀── GĐ 04: Taxonomy v1.0 & Hướng dẫn
        │
        ├──▶ Gold Train / Gold Val / Gold Test (Con người kiểm chứng; Gold Test khóa kín)
        │
        └──▶ Unlabeled Pool ──▶ GĐ 06: Teacher LLM ──▶ Silver Train đã lọc
                                                              │
                                                              ▼
GĐ 09: CPU API Demo ◀── GĐ 08: Đánh giá & Độ bền ASR ◀── GĐ 07: Huấn luyện Student
```

## 2. Chuẩn bị Dữ liệu và Khử trùng lặp (Giai đoạn 02–03)

1. Đọc tệp DOCX/audio và `manifest.jsonl` theo chế độ chỉ đọc tuyệt đối từ `vov_data_collector/data/`.
2. Chuẩn hóa văn bản DOCX (Unicode NFC, xử lý khoảng trắng, phát hiện tài liệu hỏng) và ghép cặp transcript `original` với `edited` theo `local_key`.
3. Phân cụm bản ghi trùng lặp chính xác và gần đúng (`duplicate_cluster_id`) trước mọi bước lấy mẫu hay chia tập.
4. Thực hiện EDA Giai đoạn 03 (phân bố độ dài, phương thức bị thiếu, kiểm toán nhãn cũ, khám phá chủ đề, sai khác giữa bản ASR và bản đã sửa) trước khi xây dựng Taxonomy v1.0.

## 3. Xây dựng Taxonomy và Tập Chuẩn Vàng Gold Standard (Giai đoạn 04–05)

1. Nâng cấp `vov_taxonomy/taxonomy.yaml` và `annotation_guideline.md` từ bản nháp lên v1.0 dựa trên bằng chứng EDA và đo IAA thí điểm.
2. Xây dựng **Gold Train**, **Gold Validation** và **Gold Test** qua gán nhãn thủ công với chia tập phân tầng theo nhóm (`duplicate_cluster_id`).
3. Thực thi nghiêm ngặt ba quy tắc chống rò rỉ dữ liệu:
   - Không chia cắt một cụm trùng lặp sang nhiều phân vùng.
   - Không tách cặp transcript `original` và `edited` của cùng một bản ghi sang hai phía tập huấn luyện và tập kiểm thử.
   - Không để **Gold Test** tham gia vào tinh chỉnh prompt, chọn mẫu few-shot, sinh nhãn giả, huấn luyện Student hay chọn siêu tham số.

## 4. Sinh Nhãn giả bằng Teacher và Kiểm soát Chất lượng (Giai đoạn 06)

1. Đánh giá các Teacher LLM ứng viên (ưu tiên mô hình chạy cục bộ; chỉ dùng API đám mây khi được tổ chức phê duyệt) và các phiên bản prompt trên **Gold Validation**.
2. Ép đầu ra dạng JSON có cấu trúc khớp với schema của taxonomy đã chốt.
3. Suy luận theo lô chỉ trên tập **Unlabeled Training Pool**.
4. Lọc nhãn giả để tạo **Silver Train** dựa trên tiêu chí độ đồng thuận/tự tin và kiểm tra mẫu thủ công; lưu đầy đủ truy vết nguồn gốc (`teacher_model`, `prompt_version`, `transcript_variant`).

## 5. Mô hình hóa Student và Đối chiếu Distillation (Giai đoạn 07)

Đánh giá ba nhánh mô hình Student ứng viên dưới các chế độ dữ liệu có kiểm soát (**Gold-only**, **Silver-only**, **Gold+Silver**) với seed cố định:

- **Machine Learning Truyền thống**: TF-IDF (word/char n-gram) + Linear SVM / Logistic Regression.
- **Mô hình Encoder**: PhoBERT và các encoder tiếng Việt/đa ngôn ngữ thay thế kết hợp chia đoạn/pooling cho transcript dài.
- **Mô hình Sinh Gọn nhẹ (SLM)**: Các SLM mở tinh chỉnh bằng SFT / LoRA / QLoRA.
- **Chế độ Chưng cất**: Hard-label distillation (cơ sở), tùy chọn soft-label distillation (khi có logits) và tùy chọn rationale-based distillation.

## 6. Đánh giá Hiệu năng, Độ bền ASR và Hiệu suất CPU (Giai đoạn 08)

- **Chỉ số Chất lượng**: Accuracy, Macro F1, Weighted F1, Precision/Recall từng lớp, Ma trận nhầm lẫn và đối chiếu khoảng cách Student vs. Teacher trên **Gold Test**.
- **Độ bền Nhiễu ASR**: Đánh giá theo cặp `original` vs. `edited` trên các bản ghi có đủ cả hai phiên bản, kết hợp phân tầng lỗi theo chỉ số chất lượng transcript.
- **Hiệu suất CPU**: Độ trễ suy luận đơn lẻ và theo batch (P50/P95), thông lượng, RAM đỉnh (RSS) và dung lượng mô hình trên phần cứng CPU.

## 7. Khả năng Tái lập và Quản trị Dữ liệu

- Ghi chép mọi thực nghiệm vào [`experiment_log.md`](experiment_log.md) đầy đủ phiên bản dữ liệu, cấu hình mô hình, random seed và chỉ số đã xác minh.
- Giữ toàn bộ transcript nội bộ, âm thanh, manifest và đầu ra mô hình nhạy cảm hoàn toàn cục bộ, không đưa lên Git.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
