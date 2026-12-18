# Thư mục Schema Dữ liệu (`schemas`)

**Trạng thái:** Đang hoạt động — Lưu trữ JSON Schema cho Giai đoạn 02 (đã hoàn tất, `1.0.0`) và Giai đoạn 03 (cập nhật Step 05 v2, `EDA_SCHEMA_VERSION = "1.1.0"`); dự phòng cho Giai đoạn 05, 06, 08

## Tổng quan

`schemas/` lưu trữ các định nghĩa JSON Schema sinh tự động từ Pydantic v2 làm hợp đồng dữ liệu chuẩn giữa các giai đoạn trong pipeline:

- **`preprocessed_record.schema.json`** *(Giai đoạn 02 — đã khóa)*: Schema của `ProcessedRecord` (văn bản chuẩn hóa, cờ hiện diện tệp, `local_key`, `duplicate_cluster_id`, chỉ số chất lượng).
- **`eda_report.schema.json`** *(Giai đoạn 03 — Step 01 & cập nhật bổ sung Step 05 (Rev 01) `1.1.0`, sinh tự động)*: JSON Schema **Draft 2020-12** sinh trực tiếp từ `EdaSummaryReport` (`vov_data_analysis/schemas.py`), quy định cấu trúc báo cáo tổng hợp `eda_summary.json` và các mô hình kết quả phân tích (bao gồm `SignedDistributionSummary`, `TfidfNgramSummary`, `Qwen3PromptBudgetSummary`, `SafeTfidfConfigSnapshot`, `SafeQwen3ConfigSnapshot`, khóa `Qwen/Qwen3-8B` / `native_context=32768`, bất biến Gate 3 và tương thích đọc báo cáo `1.0.0` trước đây).
- **Schema Gán nhãn Thủ công / Teacher / Chia tập** *(Giai đoạn 05–08 — dự kiến)*.

## Sinh lại & Kiểm tra Đồng bộ `eda_report.schema.json`

Không sửa tay tệp `schemas/eda_report.schema.json`. Sinh lại từ gốc repository bằng:

```powershell
.\.venv\Scripts\python.exe -W error::RuntimeWarning -m vov_data_analysis.schemas --output schemas/eda_report.schema.json
```

Kiểm tra schema hợp lệ chuẩn Draft 2020-12 và đồng bộ với mô hình Pydantic:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_schemas.py -v
```

> Lưu ý: JSON Schema kiểm tra cấu trúc, kiểu, enum và giới hạn số học; các ràng buộc liên trường nâng cao (ví dụ cân bằng `total_clusters_input == clusters_used + clusters_excluded`, trạng thái module khớp kết quả) được thực thi bởi Pydantic `model_validator` trong `vov_data_analysis/schemas.py`.

Tài liệu schema và fixture kiểm thử chỉ được phép dùng ví dụ tổng hợp (synthetic).

[Quay lại README gốc của VOV-TopicLens](../README.md)
