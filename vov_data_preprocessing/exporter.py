"""Xuất dữ liệu JSONL nguyên tử, báo cáo `SummaryReport` sạch và mở rộng Parquet (Dự kiến: Bước 7).

Nhiệm vụ của file này:
- Ghi JSONL cho `InterimRecord` và `ProcessedRecord` bằng cơ chế ghi nguyên tử
  (ghi ra tệp `.tmp` trước rồi `Path.replace` để tránh hỏng file nếu bị ngắt giữa chừng).
- Tính kích thước byte và SHA-256 của từng tệp đầu ra (`OutputFileChecksum`).
- Xuất `SummaryReport` JSON chỉ chứa số đếm tổng hợp, histogram và `SafeConfigSnapshot`
  (tuyệt đối không ghi transcript, tiêu đề `title`, `visible_cells` hay đường dẫn máy).
- Giữ giao diện xuất Parquet ở dạng tùy chọn mở rộng (báo lỗi rõ ràng khi chưa cài `pandas`/`pyarrow`).
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from pydantic import BaseModel

from vov_data_preprocessing.schemas import OutputFileChecksum, SummaryReport


def write_jsonl_atomic(
    records: Iterable[BaseModel],
    output_path: Path,
) -> OutputFileChecksum:
    """Ghi danh sách bản ghi Pydantic ra JSONL theo cơ chế nguyên tử và trả về checksum."""
    raise NotImplementedError("Planned for Phase 02 Step 7.")


def write_summary_report(
    report: SummaryReport,
    output_path: Path,
) -> OutputFileChecksum:
    """Ghi nguyên tử báo cáo `SummaryReport` (không chứa dữ liệu nhạy cảm) ra JSON."""
    raise NotImplementedError("Planned for Phase 02 Step 7.")


def export_parquet(
    records: Iterable[BaseModel],
    output_path: Path,
) -> OutputFileChecksum:
    """Xuất bản ghi ra Parquet (tính năng mở rộng tùy chọn; cần cài thêm `pandas` và `pyarrow`)."""
    raise NotImplementedError(
        "Parquet export is not implemented yet (pandas and pyarrow are optional in Phase 02)."
    )
