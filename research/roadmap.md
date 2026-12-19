# Lộ trình Dự án (Đến Tháng 03/2027) — VOV-TopicLens

**Mục tiêu hoàn thành:** Khoảng tháng 03/2027 (Dự án Nghiên cứu AI Ứng dụng trong kỳ Thực tập)

> **Lưu ý:** Giai đoạn 01 và Giai đoạn 02 đã hoàn tất và nghiệm thu trên toàn bộ kho dữ liệu cục bộ (`2.611` bản ghi, `2.521` cụm). Các mốc thời gian từ Giai đoạn 03 trở đi mang tính kế hoạch, phụ thuộc tiến độ chốt 3 Decision Gates của Giai đoạn 03 (`Gates 2–4`), mức sẵn sàng của local tokenizers và nguồn lực gán nhãn thủ công.

| Giai đoạn | Module / Hạng mục | Trạng thái | Khung thời gian Dự kiến | Sản phẩm Bàn giao & Tiêu chí Hoàn thành |
| --- | --- | --- | --- | --- |
| **Giai đoạn 01** | `vov_data_collector` | **Hoàn tất** | Quý 4/2026 | Hoàn tất thu thập cục bộ 2.611 bản ghi (2.605 `original` DOCX, 2.569 `edited` DOCX, 2.151 `audio`), đã xác minh `state.sqlite3` và `manifest.jsonl`. |
| **Giai đoạn 02** | `vov_data_preprocessing` | **Hoàn tất** | Quý 4/2026 | Đã hoàn thiện Bước 01–08 (kèm trích xuất `<w:altChunk>` `v1.1.0`, `259 passed, 6 skipped`) và **nghiệm thu chính thức `2.611` bản ghi cục bộ** (`2.605/2.605` `original`, `2.569/2.569` `edited`, `2.521` cụm, `0` bản ghi không có chữ, khớp từng byte `fresh` ↔ `--from-interim`). |
| **Giai đoạn 03** | `vov_data_analysis` & `notebooks` | **Đang triển khai (Steps 01–09 Rev 01 & Step 10A đã kiểm chứng kỹ thuật trên synthetic offline)** | Cuối Quý 4/2026 – 01/2027 | Đã triển khai 7/7 module phân tích hoạt động (đóng Gate 1 `N/A` do loại bỏ nhãn hệ thống cũ), kiểm toán cụm trùng (`Gate 2`), phân tích đầu vào 4 phương pháp (`Gate 3`), thời lượng audio & tương quan, chất lượng/nhiễu ASR, khám phá chủ đề (`Gate 4`), `visualization.py`, `report.py`, CLI `run_eda.py` và 4 notebooks sạch kèm `test_notebook_hygiene.py`. Chờ chạy EDA thật **Step 10B** và duyệt **Gates 2–4** ở **Step 10C**. |
| **Giai đoạn 04** | `vov_taxonomy` | **Bản nháp / Kế hoạch** | 01/2027 | Thiết kế độc lập Taxonomy v1.0 dựa trên bằng chứng EDA và Gate 4 (không dùng nhãn cũ), hoàn thiện `annotation_guideline.md` và kiểm chứng độ đồng thuận IAA thí điểm. |
| **Giai đoạn 05** | `vov_dataset` & `schemas` | Đã lên kế hoạch | 01/2027 – 02/2027 | Gán nhãn thủ công Gold Train / Gold Val / Gold Test (khóa kín `Gold Test`) và đóng gói Unlabeled Pool có phiên bản kèm kiểm tra chống rò rỉ tự động theo `duplicate_cluster_id` (sau Gate 2) và giữ nguyên cặp `original`/`edited`. |
| **Giai đoạn 06** | `vov_teacher` | Đã lên kế hoạch | 02/2027 | Benchmark Teacher LLM trên Gold Val, chuẩn hóa prompt JSON có phiên bản, sinh pseudo-label cho Unlabeled Pool và lọc chất lượng thành Silver Train. |
| **Giai đoạn 07** | `vov_student` | Đã lên kế hoạch | 02/2027 – 03/2027 | Đối chiếu 4 nhánh theo phương án đã chốt từ Step 05 v2: TF-IDF + Linear SVM (cùng baseline ML truyền thống), PhoBERT-base-v2 (`256` + `pyvi`, chunking) vs. BamiBERT (`2048` văn bản thô + tùy chọn CPU cap) *(đã loại XLM-R)*, đối chứng LLM Qwen3-8B / thử nghiệm SLM LoRA-QLoRA khi khả dụng tài nguyên, và so sánh distillation `Gold-only` vs. `Silver-only` vs. `Gold+Silver`. |
| **Giai đoạn 08** | `vov_evaluation` | Đã lên kế hoạch | 03/2027 | Đánh giá cuối trên `Gold Test` khóa kín, đối chiếu khoảng cách Teacher–Student, đo độ bền nhiễu ASR theo cặp `original` vs. `edited`, benchmark độ trễ/RAM CPU và phân tích lỗi. |
| **Giai đoạn 09** | `vov_deployment` | Đã lên kế hoạch | 03/2027 | Nguyên mẫu API suy luận nhẹ trên CPU (`api/`) và giao diện demo nội bộ (`demo/`) kèm benchmark ONNX/runtime. |
| **Giai đoạn 10** | `research` | **Đã khởi tạo / Liên tục** | Liên tục đến 03/2027 | Cập nhật thường xuyên tổng quan tài liệu, `experiment_log.md`, đồng bộ tài liệu nghiên cứu và báo cáo/khóa luận nghiên cứu thực tập. |

## Các Phụ thuộc Chính & Quản lý Rủi ro

- **3 Decision Gates của GĐ 03 (`Gates 2, 3, 4`)**: Giảm thiểu rủi ro rò rỉ dữ liệu ở GĐ 05 bằng kiểm toán cụm/chaining tại Gate 2 trước khi khóa `duplicate_cluster_id`; bảo đảm Gate 3 chỉ ra quyết định khi có đủ exact local tokenizers cho PhoBERT (`256` + `pyvi`) và BamiBERT (`2048`); và kiểm soát *conceptual leakage* ở Gate 4 bằng diễn giải mức vĩ mô.
- **Độ nhập nhằng của Taxonomy (GĐ 04)**: Giảm thiểu bằng việc loại bỏ nhãn hệ thống cũ (`Gate 1: N/A`), không chốt danh mục trước khi có EDA Giai đoạn 03 và bắt buộc đo IAA thí điểm trước khi gán nhãn Gold diện rộng.
- **Bảo mật Teacher & Quyền dùng Nhà cung cấp (GĐ 06)**: Giảm thiểu bằng cách ưu tiên suy luận LLM cục bộ và yêu cầu phê duyệt chính thức trước khi dùng bất kỳ API đám mây nào.
- **Transcript Dài & Nhiễu ASR (GĐ 07–08)**: Giảm thiểu bằng cách đối chiếu TF-IDF + Linear SVM, PhoBERT-base-v2 có chunking, BamiBERT (`2048`) ngữ cảnh dài và đối chứng Qwen3-8B, kết hợp đánh giá theo cặp `original` vs. `edited`.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
