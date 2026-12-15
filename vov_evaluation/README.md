# VOV Evaluation & Benchmarking (`vov_evaluation`)

**Trạng thái:** Đã lên kế hoạch — Giai đoạn 08 của [VOV-TopicLens](../README.md)

## Tổng quan

`vov_evaluation` cung cấp quy trình đánh giá chuẩn hóa và có thể tái lập trên bốn phương diện: chất lượng phân loại, mức duy trì hiệu năng Teacher–Student, độ bền trước nhiễu ASR và hiệu suất vận hành trên CPU.

> **Trạng thái hiện tại:** Chưa có thực nghiệm đánh giá nào được chạy. Kho lưu trữ không chứa bất kỳ kết quả hay số liệu benchmark bịa đặt nào.

## Các Thư mục Con

- `metrics/`: Tính toán chỉ số phân loại, báo cáo từng lớp, ma trận nhầm lẫn và đối chiếu Teacher–Student.
- `robustness/`: Đánh giá độ ổn định trên transcript ASR nhiễu (`original`) so với bản đã biên tập (`edited`), kiểm thử nhiễu ASR mô phỏng, phân tích lỗi và ablation studies.
- `benchmarks/`: Đo độ trễ suy luận CPU (P50/P95), thông lượng (bản ghi/giây), RAM đỉnh và dung lượng mô hình lưu trữ.

## Các Chiều Đánh giá Dự kiến

1. **Chất lượng Phân loại**: Accuracy, Macro F1 (chỉ số chính khi mất cân bằng lớp), Weighted F1, Precision, Recall, hiệu năng từng lớp và Ma trận nhầm lẫn.
2. **Khoảng cách Teacher–Student**: So sánh trực tiếp các Student Model với Teacher LLM trên tập **Gold Test** giữ kín.
3. **Hiệu suất Suy luận CPU**: Độ trễ mẫu đơn và theo batch trên CPU, thông lượng, mức RAM tiêu thụ đỉnh (RSS) và dung lượng mô hình PyTorch so với ONNX/lượng tử hóa.
4. **Độ bền trước Transcript ASR Nhiễu**: Đánh giá theo cặp cùng bản ghi giữa `original` (ASR) và `edited`, đường cong suy giảm theo mức độ lỗi ASR ước lượng, và khả năng chống chịu nhiễu chồng lấn giọng nói.
5. **Phân tích Lỗi và Ablation Studies**: Phân tích nhóm lỗi điển hình, so sánh Gold-only vs. Silver-only vs. Gold+Silver và độ nhạy theo ngưỡng lọc chất lượng.

## Hướng Mở rộng Tương lai (Ngoài Phạm vi Hiện tại)

- **Tăng cường chất lượng giọng nói (Speech Enhancement)** và **Cải thiện hệ thống ASR** (lọc nhiễu âm thanh, tiền xử lý tín hiệu hoặc tinh chỉnh ASR) được ghi nhận là hướng nghiên cứu bổ trợ tiềm năng, **không** triển khai trong phạm vi phân loại chủ đề hiện tại.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
