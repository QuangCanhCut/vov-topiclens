"""Bộ kiểm thử dự kiến cho `vov_data_preprocessing.exporter` (Giai đoạn 02 — Bước 7).

Các kịch bản kiểm thử sẽ triển khai:
- Ghi nguyên tử JSONL (`.tmp` -> `replace`) cho `InterimRecord` và `ProcessedRecord`.
- Xuất `SummaryReport` JSON sạch không chứa transcript, `title` hay đường dẫn máy.
- Báo lỗi tường minh khi yêu cầu xuất Parquet lúc chưa cài `pandas`/`pyarrow`.
"""
