# VOV Teacher LLM (`vov_teacher`)

**Trạng thái:** Đã lên kế hoạch — Giai đoạn 06 của [VOV-TopicLens](../README.md)

## Tổng quan

`vov_teacher` sẽ quản lý suy luận Teacher LLM, thiết kế và quản lý phiên bản prompt, đánh giá chuẩn Teacher và tạo nhãn giả (pseudo-labeling) có lọc chất lượng trên Unlabeled Training Pool để xây dựng tập **Silver Train**.

> **Trạng thái hiện tại:** Chưa chọn mô hình Teacher LLM nào. Trong giai đoạn khởi tạo tuyệt đối **không** gọi API LLM bên ngoài và **không** xử lý transcript thật của VOV.

## Cấu trúc Thư mục

- `prompts/`: Các mẫu prompt được đánh phiên bản (`v1`, `v2`, ...) và schema ép đầu ra JSON có cấu trúc.
- `providers/`: Bộ chuyển đổi suy luận dạng module cho runtime cục bộ hoặc các nhà cung cấp đám mây được tổ chức phê duyệt.

## Năng lực Dự kiến

1. **Suy luận LLM Cục bộ**: Hỗ trợ backend chạy tại chỗ (ví dụ OpenAI-compatible local server, Ollama hoặc vLLM) để giữ dữ liệu nhạy cảm hoàn toàn nội bộ.
2. **Nhà cung cấp Đám mây Được Phê duyệt**: Chỉ kích hoạt khi có văn bản phê duyệt và đánh giá tuân thủ bảo mật dữ liệu của tổ chức.
3. **Phân loại Zero-Shot**: Thiết lập đường cơ sở (baseline) dựa trên định nghĩa Taxonomy v1.0.
4. **Phân loại Few-Shot**: Bổ sung ví dụ minh họa lấy hoàn toàn từ Gold Train (tuyệt đối không lấy từ Gold Test).
5. **Đầu ra JSON Có Cấu trúc**: Ràng buộc đầu ra theo schema và kiểm tra tự động đối chiếu với `vov_taxonomy/taxonomy.yaml`.
6. **Quản lý Phiên bản Prompt**: Gắn mã định danh prompt bất biến cho mọi dự đoán sinh ra.
7. **Sinh Nhãn giả Hàng loạt (Pseudo-Labeling)**: Suy luận theo lô trên Unlabeled Training Pool kèm hỗ trợ retry, giới hạn tốc độ và resume.
8. **Đánh giá Chuẩn Teacher**: So sánh các Teacher và prompt ứng viên trên **Gold Validation** (không dùng Gold Test khi tinh chỉnh prompt).
9. **Kiểm tra Độ đồng thuận Nhãn**: Đo tính nhất quán qua nhiều lần chạy, biến thể prompt hoặc nhiều mô hình Teacher.
10. **Rà soát Thủ công**: Lấy mẫu có chủ đích các ca độ tin cậy thấp hoặc bất đồng cao để chuyên gia kiểm tra.
11. **Truy vết Nguồn gốc Nhãn (Provenance)**: Ghi đầy đủ `teacher_model`, `prompt_version`, thời gian chạy, loại transcript đầu vào và trạng thái phản hồi.
12. **Lọc Chất lượng Nhãn giả**: Lọc theo độ tin cậy, độ nhất quán và hợp lệ schema trước khi đưa vào tập Silver Train.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
