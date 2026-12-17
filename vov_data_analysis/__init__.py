"""Gói Phân tích Dữ liệu Khám phá (EDA) Giai đoạn 03 — VOV-TopicLens.

Nhiệm vụ của file này:
- Cung cấp điểm vào công khai gọn nhẹ cho package `vov_data_analysis` theo cơ chế
  tải lười PEP 562 (`__getattr__`, `__dir__`).
- Tránh nạp sớm `pandas`, `scipy`, `matplotlib`, `scikit-learn` hay các module con
  (`schemas`, `config`, `loader`) khi khởi chạy `python -m vov_data_analysis.<module>`
  nhằm ngăn `RuntimeWarning` và giữ thời gian khởi động CLI `--help` nhanh.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

__version__ = "0.1.0"

# Ánh xạ công khai các ký hiệu thực sự tồn tại ở Step 01 (chưa đưa `run_eda_pipeline`).
_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "DEFAULT_ANALYSIS_CONFIG_PATH": (
        "vov_data_analysis.config",
        "DEFAULT_ANALYSIS_CONFIG_PATH",
    ),
    "AnalysisConfig": ("vov_data_analysis.config", "AnalysisConfig"),
    "load_analysis_config": ("vov_data_analysis.config", "load_analysis_config"),
    "EDA_PIPELINE_VERSION": ("vov_data_analysis.schemas", "EDA_PIPELINE_VERSION"),
    "EDA_SCHEMA_VERSION": ("vov_data_analysis.schemas", "EDA_SCHEMA_VERSION"),
    "TechnicalStatus": ("vov_data_analysis.schemas", "TechnicalStatus"),
    "ReviewStatus": ("vov_data_analysis.schemas", "ReviewStatus"),
    "ModuleRunState": ("vov_data_analysis.schemas", "ModuleRunState"),
    "CategoryAuditStatus": ("vov_data_analysis.schemas", "CategoryAuditStatus"),
    "InputFingerprints": ("vov_data_analysis.schemas", "InputFingerprints"),
    "ModuleExecutionRecord": ("vov_data_analysis.schemas", "ModuleExecutionRecord"),
    "SafeAnalysisConfigSnapshot": (
        "vov_data_analysis.schemas",
        "SafeAnalysisConfigSnapshot",
    ),
    "RunMetadata": ("vov_data_analysis.schemas", "RunMetadata"),
    "ManifestArtifactItem": ("vov_data_analysis.schemas", "ManifestArtifactItem"),
    "EdaOutputManifest": ("vov_data_analysis.schemas", "EdaOutputManifest"),
    "EdaSummaryReport": ("vov_data_analysis.schemas", "EdaSummaryReport"),
    "export_eda_report_json_schema": (
        "vov_data_analysis.schemas",
        "export_eda_report_json_schema",
    ),
    "InputIntegrityError": ("vov_data_analysis.loader", "InputIntegrityError"),
    "LoadedCorpus": ("vov_data_analysis.loader", "LoadedCorpus"),
    "load_verified_corpus": ("vov_data_analysis.loader", "load_verified_corpus"),
}

__all__ = [
    "DEFAULT_ANALYSIS_CONFIG_PATH",
    "EDA_PIPELINE_VERSION",
    "EDA_SCHEMA_VERSION",
    "AnalysisConfig",
    "CategoryAuditStatus",
    "EdaOutputManifest",
    "EdaSummaryReport",
    "InputFingerprints",
    "InputIntegrityError",
    "LoadedCorpus",
    "ManifestArtifactItem",
    "ModuleExecutionRecord",
    "ModuleRunState",
    "ReviewStatus",
    "RunMetadata",
    "SafeAnalysisConfigSnapshot",
    "TechnicalStatus",
    "__version__",
    "export_eda_report_json_schema",
    "load_analysis_config",
    "load_verified_corpus",
]


def __getattr__(name: str) -> Any:
    """Nạp lười đối tượng công khai theo tên trong `_LAZY_EXPORTS` (PEP 562)."""
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = import_module(module_name)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """Liệt kê đầy đủ danh sách thuộc tính công khai của package."""
    return sorted(set(globals()) | set(__all__))
