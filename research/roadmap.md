# Lộ trình Dự án (Đến Tháng 03/2027) — VOV-TopicLens

**Mục tiêu hoàn thành:** Khoảng tháng 03/2027 (Dự án Nghiên cứu AI Ứng dụng trong kỳ Thực tập)

> **Lưu ý:** Các mốc thời gian dưới đây mang tính kế hoạch và có thể điều chỉnh tùy tiến độ hoàn tất thu thập dữ liệu Giai đoạn 01 và nguồn lực gán nhãn thủ công.

| Giai đoạn | Module / Hạng mục | Trạng thái | Khung thời gian Dự kiến | Sản phẩm Bàn giao & Tiêu chí Hoàn thành |
| --- | --- | --- | --- | --- |
| **Giai đoạn 01** | `vov_data_collector` | **Hoàn tất** | Quý 4/2026 | Hoàn tất thu thập cục bộ 2.611 bản ghi (2.605 `original` DOCX, 2.569 `edited` DOCX, 2.151 `audio`), đã xác minh `state.sqlite3` và `manifest.jsonl`. |
| **Giai đoạn 02** | `vov_data_preprocessing` | **Hoàn tất** | Quý 4/2026 – Quý 1/2027 | Đã hoàn thiện Bước 01–08 (kèm trích xuất `<w:altChunk>` `v1.1.0`, `259 passed, 6 skipped`) và **nghiệm thu chính thức `2.611` bản ghi cục bộ** (`2.605/2.605` `original`, `2.569/2.569` `edited`, `2.521` cụm, `0` bản ghi không có chữ, khớp từng byte `fresh` ↔ `--from-interim`). |
| **Giai đoạn 03** | `vov_data_analysis` & `notebooks` | **Sẵn sàng triển khai** | Quý 1/2027 | Thống kê kho dữ liệu (`2.611` bản ghi đầu vào), phân tích độ dài transcript & thời lượng audio, kiểm toán cụm trùng (`size=4, 8`), khám phá chủ đề và chất lượng ASR. |
| **Giai đoạn 04** | `vov_taxonomy` | **Bản nháp / Kế hoạch** | Quý 1/2027 | Chốt Taxonomy v1.0 dựa trên EDA (`taxonomy.yaml`), hoàn thiện `annotation_guideline.md`, kiểm chứng độ đồng thuận IAA thí điểm. |
| **Giai đoạn 05** | `vov_dataset` & `schemas` | Đã lên kế hoạch | Quý 1/2027 | Gán nhãn thủ công Gold Train / Gold Val / Gold Test và đóng gói Unlabeled Pool có phiên bản kèm kiểm tra chống rò rỉ tự động. |
| **Giai đoạn 06** | `vov_teacher` | Đã lên kế hoạch | Quý 1 – Quý 2/2027 | Benchmark Teacher LLM trên Gold Val, chuẩn hóa prompt JSON có phiên bản, sinh pseudo-label cho Unlabeled Pool và lọc ra Silver Train. |
| **Giai đoạn 07** | `vov_student` | Đã lên kế hoạch | Quý 2/2027 | Baseline ML truyền thống, PhoBERT/encoder với chunking, thử nghiệm SLM LoRA/QLoRA, so sánh distillation Gold-only vs. Silver-only vs. Gold+Silver. |
| **Giai đoạn 08** | `vov_evaluation` | Đã lên kế hoạch | Quý 2 – Quý 3/2027 (trước 03/2027) | Đánh giá cuối trên Gold Test giữ kín, đối chiếu Teacher–Student, đo độ bền nhiễu ASR, benchmark độ trễ/RAM CPU và phân tích lỗi. |
| **Giai đoạn 09** | `vov_deployment` | Đã lên kế hoạch | Trước 03/2027 | Nguyên mẫu API suy luận nhẹ trên CPU (`api/`) và giao diện demo nội bộ (`demo/`) kèm benchmark ONNX/runtime. |
| **Giai đoạn 10** | `research` | **Đã khởi tạo / Liên tục** | Liên tục đến 03/2027 | Cập nhật thường xuyên tổng quan tài liệu, nhật ký thực nghiệm và báo cáo/khóa luận nghiên cứu thực tập. |

## Các Phụ thuộc Chính & Quản lý Rủi ro

- **Tốc độ Thu thập Dữ liệu (GĐ 01 → GĐ 02)**: Phân tích EDA và thiết kế taxonomy phụ thuộc vào việc ổn định kho dữ liệu thô mà không gây quá tải hệ thống nội bộ.
- **Độ nhập nhằng của Taxonomy (GĐ 04)**: Giảm thiểu bằng cách không chốt danh mục trước khi có EDA Giai đoạn 03 và bắt buộc đo IAA thí điểm trước khi gán nhãn Gold diện rộng.
- **Bảo mật Teacher & Quyền dùng Nhà cung cấp (GĐ 06)**: Giảm thiểu bằng cách ưu tiên suy luận LLM cục bộ và yêu cầu phê duyệt chính thức trước khi dùng bất kỳ API đám mây nào.
- **Transcript Dài & Nhiễu ASR (GĐ 07–08)**: Giảm thiểu bằng cách đối chiếu baseline TF-IDF với encoder có chunking và đánh giá theo cặp `original` vs. `edited`.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
