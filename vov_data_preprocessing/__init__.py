"""Gói tiền xử lý dữ liệu Giai đoạn 02 (`vov_data_preprocessing`) của VOV-TopicLens.

File này đóng vai trò điểm vào chính của package, cung cấp cơ chế tái xuất lười
(lazy re-export theo PEP 562) cho các hằng số, hàm nạp cấu hình (`config.py`) và
hợp đồng dữ liệu (`schemas.py`). Việc lazy import giúp tránh cảnh báo `RuntimeWarning`
khi chạy trực tiếp `python -m vov_data_preprocessing.schemas`.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from vov_data_preprocessing.config import (
        DEFAULT_CONFIG_PATH,
        PreprocessingConfig,
        load_config,
    )
    from vov_data_preprocessing.schemas import (
        INTERIM_SCHEMA_VERSION,
        PIPELINE_VERSION,
        SCHEMA_VERSION,
        DedupSummary,
        FileStateSummary,
        FileVerificationState,
        InterimRecord,
        ManifestFileEntry,
        ManifestRecord,
        ModalitySummary,
        OutputFileChecksum,
        ProcessedRecord,
        QualityFlag,
        SafeConfigSnapshot,
        SummaryReport,
        export_processed_record_json_schema,
        make_record_id,
    )

__version__ = "0.1.0"

_CONFIG_EXPORTS = frozenset(
    {
        "DEFAULT_CONFIG_PATH",
        "PreprocessingConfig",
        "load_config",
    }
)

_SCHEMA_EXPORTS = frozenset(
    {
        "INTERIM_SCHEMA_VERSION",
        "PIPELINE_VERSION",
        "SCHEMA_VERSION",
        "DedupSummary",
        "FileStateSummary",
        "FileVerificationState",
        "InterimRecord",
        "ManifestFileEntry",
        "ManifestRecord",
        "ModalitySummary",
        "OutputFileChecksum",
        "ProcessedRecord",
        "QualityFlag",
        "SafeConfigSnapshot",
        "SummaryReport",
        "export_processed_record_json_schema",
        "make_record_id",
    }
)

__all__ = [
    "DEFAULT_CONFIG_PATH",
    "INTERIM_SCHEMA_VERSION",
    "PIPELINE_VERSION",
    "SCHEMA_VERSION",
    "DedupSummary",
    "FileStateSummary",
    "FileVerificationState",
    "InterimRecord",
    "ManifestFileEntry",
    "ManifestRecord",
    "ModalitySummary",
    "OutputFileChecksum",
    "PreprocessingConfig",
    "ProcessedRecord",
    "QualityFlag",
    "SafeConfigSnapshot",
    "SummaryReport",
    "__version__",
    "export_processed_record_json_schema",
    "load_config",
    "make_record_id",
]


def __getattr__(name: str) -> Any:
    """Tải lười các symbol công khai từ `config` hoặc `schemas` khi được truy cập."""
    if name in _CONFIG_EXPORTS:
        module = import_module("vov_data_preprocessing.config")
        return getattr(module, name)
    if name in _SCHEMA_EXPORTS:
        module = import_module("vov_data_preprocessing.schemas")
        return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """Giữ nguyên danh sách thuộc tính công khai khi gọi `dir(vov_data_preprocessing)`."""
    return sorted(set(globals()) | set(__all__))
