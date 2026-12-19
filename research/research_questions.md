# Câu hỏi Nghiên cứu — VOV-TopicLens

**Trạng thái:** Đã khởi tạo (Chưa có kết quả thực nghiệm)

## Các Câu hỏi Nghiên cứu Trọng tâm

### RQ1: Thiết kế Taxonomy và Độ tin cậy của Nhãn Hệ thống Hiện có
**Các nhãn danh mục hiện có trên hệ thống đáng tin cậy đến mức nào, và cấu trúc taxonomy nào phản ánh tốt nhất kho dữ liệu phát thanh tiếng Việt dưới điều kiện transcript ASR nhiễu?**
> *Ghi chú cập nhật phạm vi (Phase 03):* Chủ dự án đã **loại hoàn toàn việc khảo sát, trích xuất, kiểm toán và sử dụng nhãn chuyên mục cũ (`existing_category`)** khỏi phạm vi dự án hiện tại (**Decision Gate 1 đóng: `N/A — chưa khảo sát nguồn, chưa đo coverage/noise/accuracy`**). Phần `RQ1` hiện tập trung vào khám phá chủ đề nội dung (Step 08 / Notebook 04) và xây dựng độc lập hệ taxonomy ở Phase 04 kèm kiểm chứng IAA.
- *Câu hỏi phụ*:
  - *(Đã loại khỏi phạm vi thực thi hiện tại — Gate 1 `N/A`)* Tỷ lệ bản ghi thiếu nhãn hoặc gán nhãn chưa nhất quán so với đánh giá của con người là bao nhiêu?
  - Có thể tách bạch rõ ràng `primary_topic`, `secondary_topics`, `content_type`, `unknown` và `insufficient_information` với độ đồng thuận IAA chấp nhận được hay không?

### RQ2: Chất lượng Gán nhãn giả của Teacher LLM
**Một Teacher LLM (chạy cục bộ hoặc qua nhà cung cấp được tổ chức phê duyệt) có thể sinh nhãn giả cho transcript phát thanh tiếng Việt theo đúng schema ở mức độ chính xác nào trong hai chế độ zero-shot và few-shot?**
- *Câu hỏi phụ*:
  - Việc bổ sung ví dụ few-shot (lấy từ Gold Train) giúp cải thiện Macro F1 của Teacher trên Gold Validation bao nhiêu so với zero-shot?
  - Tiêu chí lọc chất lượng nào (ví dụ: độ tự nhất quán, độ tin cậy suy diễn, đồng thuận giữa các prompt) giúp tối đa hóa độ chính xác của Silver Train mà không làm hụt độ phủ quá mức?

### RQ3: Hiệu quả Chưng cất Teacher–Student giữa Các Chế độ Dữ liệu
**Các mô hình Student gọn nhẹ khi huấn luyện trên Gold-only, Silver-only và Gold+Silver đạt kết quả như thế nào khi so sánh với nhau và với Teacher LLM trên tập Gold Test giữ kín?**
- *Câu hỏi phụ*:
  - Student chưng cất trên Gold+Silver có vượt trội cùng Student đó khi chỉ huấn luyện trên lượng dữ liệu Gold Train hạn chế hay không?
  - Trong điều kiện nào thì rationale-based distillation (Distilling Step-by-Step) hoặc soft-label distillation mang lại lợi thế rõ rệt so với hard-label distillation?

### RQ4: Đánh đổi Giữa Độ chính xác và Hiệu suất CPU của Các Họ Mô hình Student
**Họ mô hình Student nào (ML truyền thống, Encoder tiếng Việt/đa ngôn ngữ có chunking, hoặc SLM tinh chỉnh bằng LoRA/QLoRA) đạt cân bằng tốt nhất giữa Macro F1 và độ trễ, bộ nhớ, kích thước mô hình trên CPU?**
- *Câu hỏi phụ*:
  - Các baseline TF-IDF + Linear SVM / Logistic Regression mạnh đến mức nào trên transcript phát thanh dài so với PhoBERT tinh chỉnh?
  - Việc tối ưu bằng ONNX Runtime / lượng tử hóa giúp giảm độ trễ và RAM bao nhiêu mà vẫn bảo toàn Macro F1?

### RQ5: Độ bền vững Trước Lỗi ASR và Nhiễu Transcript
**Các lỗi ASR thực tế (tạp âm, tiếng vang, giọng chồng lấn, sai lệch tên riêng) làm suy giảm hiệu năng phân loại chủ đề ở mức độ nào, và cách nào giúp Student bền vững hơn?**
- *Câu hỏi phụ*:
  - Chênh lệch hiệu năng khi đánh giá cùng tập bản ghi bằng transcript `original` (ASR) so với `edited` là bao nhiêu?
  - Việc huấn luyện trên biến thể ASR `original`, dùng character n-gram hoặc nhãn Silver sinh từ transcript nhiễu có cải thiện độ bền khi dự đoán đầu vào ASR chưa chỉnh sửa hay không?

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
