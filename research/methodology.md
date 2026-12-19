# Phương pháp Nghiên cứu — VOV-TopicLens

**Trạng thái:** Giai đoạn 01 và Giai đoạn 02 đã hoàn tất nghiệm thu trên toàn bộ kho dữ liệu cục bộ (`2.611` bản ghi, `2.521` cụm); Giai đoạn 03 đã hoàn thiện kỹ thuật Steps 01–09 (Rev 01) và Step 10A trên dữ liệu synthetic offline (**chưa chạy EDA chính thức trên dữ liệu VOV thật**; Gate 1 `N/A`, Gates 2–4 `pending`); các giai đoạn 04–09 ở trạng thái bản thiết kế phương pháp dự kiến.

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

1. Đọc tệp DOCX/audio và `manifest.jsonl` theo chế độ chỉ đọc tuyệt đối từ `vov_data_collector/data/` kèm kiểm định tồn tại, dung lượng `bytes` và SHA-256 (chế độ `--skip-sha256` chỉ dùng cho `trial/`).
2. Trích xuất thân tài liệu DOCX (`w:body`) giữ thứ tự đoạn văn & bảng (`table_cell_separator = " | "`), chuẩn hóa Unicode NFC về văn bản hiển thị `*_basic_text` (giữ nguyên hoa/thường, dấu tiếng Việt và toàn bộ lỗi ASR) và lưu tách riêng `*_effective_text` / `*_effective_basic_text` cho tài liệu có bảng để không tính ký tự phân tách ô vào ngưỡng rỗng/ngắn (`min_char_length = 50`) và các chỉ số chất lượng.
3. Căn chỉnh cặp `original` ↔ `edited` theo `local_key`, lấy **`edited` làm reference** khi tính chỉ số proxy `pair_cer_proxy` và `pair_wer_proxy` (không cắt/clamp giá trị `> 1.0`), và áp dụng phép so sánh nghiêm ngặt (`>`) đối với ngưỡng cờ `high_repetition_threshold` (`0.30`) và `high_non_vn_char_ratio_threshold` (`0.15`).
4. Khử trùng lặp theo thứ tự ưu tiên văn bản đại diện `original` → fallback `edited` → `"none"` (cô lập thành singleton), băm SHA-256 trên chuỗi exact NFC chữ thường giữ dấu câu, và lập chỉ mục gần đúng bằng **character 5-gram Unicode**, MinHash LSH (`datasketch`, `num_perm=128`, `seed=42`, `threshold=0.75`), xác minh ứng viên bằng `rapidfuzz.fuzz.ratio / 100.0 >= 0.85` trên chuỗi exact giữ dấu câu, rồi gom cụm bắc cầu bằng Union-Find trước mọi bước chia tập. *(Lưu ý giới hạn phương pháp: gom cụm bắc cầu LSH có thể bỏ sót một phần cặp gần ngưỡng và cần rà soát các cụm kích thước lớn ở EDA; các kết quả recall/đo lường trên bộ tổng hợp không đại diện cho chất lượng trên dữ liệu VOV thật).*
5. Thực hiện EDA Giai đoạn 03 với **7 module hoạt động** (phân bố độ dài, phương thức bị thiếu, đầu vào 4 phương pháp, audio, kiểm toán khử trùng lặp, sai khác giữa bản ASR và bản đã sửa, khám phá chủ đề cấp cụm; **không** khảo sát/kiểm toán nhãn chuyên mục cũ do đã loại khỏi phạm vi — Gate 1: `N/A`) sau khi nghiệm thu đầu ra Giai đoạn 02 trên dữ liệu thật, trước khi xây dựng Taxonomy v1.0.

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
