"""Hợp đồng dữ liệu Pydantic v2 và bộ sinh JSON Schema cho Giai đoạn 03 (`vov_data_analysis`).

Nhiệm vụ của file này:
- Định nghĩa toàn bộ Enum trạng thái (`TechnicalStatus`, `ReviewStatus`, `ModuleRunState`,
  `CategoryAuditStatus` với đúng 6 giá trị chuẩn hóa), mô hình metadata (`InputFingerprints`,
  `ModuleExecutionRecord`, `SafeAnalysisConfigSnapshot`, `RunMetadata`, `EdaOutputManifest`),
  báo cáo tổng hợp (`EdaSummaryReport`) và 8 mô hình kết quả phân tích (`*Result`).
- Giữ hướng phụ thuộc một chiều: `schemas.py` chỉ tái sử dụng `QualityFlag` từ Giai đoạn 02
  và KHÔNG import `vov_data_analysis.config` hay `vov_data_analysis.loader`.
- Cung cấp hàm `export_eda_report_json_schema()` và CLI `python -m vov_data_analysis.schemas`
  để sinh `schemas/eda_report.schema.json` (Draft 2020-12) bằng ghi nguyên tử an toàn.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from enum import Enum
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vov_data_preprocessing.schemas import QualityFlag

REPO_ROOT = Path(__file__).resolve().parent.parent
EDA_PIPELINE_VERSION = "0.1.0"
EDA_SCHEMA_VERSION = "1.0.0"
DEFAULT_EDA_SCHEMA_PATH = Path("schemas/eda_report.schema.json")
PROTECTED_PREPROCESSING_SCHEMA_NAME = "preprocessed_record.schema.json"

CANONICAL_ANALYSIS_MODULES: tuple[str, ...] = (
    "corpus_stats",
    "transcript_stats",
    "token_analysis",
    "audio_stats",
    "dedup_audit",
    "category_audit",
    "asr_analysis",
    "topic_discovery",
)

AnalysisModuleName = Literal[
    "corpus_stats",
    "transcript_stats",
    "token_analysis",
    "audio_stats",
    "dedup_audit",
    "category_audit",
    "asr_analysis",
    "topic_discovery",
]

_HEX_SHA256_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_DRIVE_LETTER_RE = re.compile(r"\A[A-Za-z]:")
_SENSITIVE_PATH_PATTERN = re.compile(
    r"(?:[A-Za-z]:[\\/]|/Users/|/home/|\\\\[^\\\s]+)", re.IGNORECASE
)
_FLOAT_ORDER_TOLERANCE = 1e-12


class _StrictEdaModel(BaseModel):
    """Lớp nền chung: cấm trường lạ (`extra='forbid'`) và cấm `NaN`/`Inf`."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class TechnicalStatus(str, Enum):
    """Trạng thái hoàn tất kỹ thuật của một lượt chạy phân tích."""

    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class ReviewStatus(str, Enum):
    """Trạng thái rà soát và phê duyệt nghiên cứu bởi con người."""

    PENDING_HUMAN_REVIEW = "pending_human_review"
    APPROVED = "approved"
    RERUN_REQUIRED = "rerun_required"


class ModuleRunState(str, Enum):
    """Trạng thái thực thi của từng module phân tích trong một lần chạy."""

    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"
    NOT_RUN = "not_run"


class CategoryAuditStatus(str, Enum):
    """6 trạng thái chuẩn hóa của bước khảo sát & kiểm toán danh mục hiện có (Gate 1)."""

    NOT_PROBED = "not_probed"
    MANIFEST_MISSING = "manifest_missing"
    CANDIDATE_FOUND = "candidate_found"
    CONFIRMED_UNAVAILABLE_IN_SOURCE = "confirmed_unavailable_in_source"
    AVAILABLE_LOW_QUALITY = "available_low_quality"
    AVAILABLE_USABLE = "available_usable"


def _validate_sha256_hex(value: str, field_name: str = "sha256") -> str:
    if len(value) != 64 or _HEX_SHA256_RE.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a 64-character hexadecimal string.")
    return value.lower()


def _validate_clean_non_empty_text(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned or "\x00" in value:
        raise ValueError(f"{field_name} must be a non-empty string without NUL bytes.")
    if _SENSITIVE_PATH_PATTERN.search(value):
        raise ValueError(
            f"{field_name} must not contain local machine or network paths."
        )
    return value


def _validate_relative_artifact_path(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned or cleaned != value or "\x00" in cleaned:
        raise ValueError(
            f"{field_name} must be a clean non-empty relative path without surrounding whitespace."
        )
    if cleaned.startswith(("/", "\\")) or _DRIVE_LETTER_RE.match(cleaned):
        raise ValueError(f"{field_name} must be a relative path, got: {value!r}")
    normalized = cleaned.replace("\\", "/")
    if (
        ".." in PurePosixPath(normalized).parts
        or ".." in PureWindowsPath(cleaned).parts
    ):
        raise ValueError(
            f"{field_name} must not contain parent traversal ('..'): {value!r}"
        )
    return normalized


def _is_within_directory(candidate: Path, base_dir: Path) -> bool:
    """Kiểm tra quan hệ thư mục con bằng `Path.relative_to`, không dùng string `startswith`."""
    try:
        candidate.relative_to(base_dir)
        return True
    except ValueError:
        return False


def _same_resolved_path(path_a: Path, path_b: Path) -> bool:
    return os.path.normcase(str(path_a)) == os.path.normcase(str(path_b))


def _resolve_path(path: Path) -> Path:
    """Phân giải đường dẫn thực tế (hỗ trợ kiểm thử cô lập khi cần)."""
    return path.resolve(strict=False)


def _validate_no_redirected_subpaths(
    candidate: Path, expected_base: Path, *, repo_root: Path
) -> None:
    """Kiểm tra mọi thư mục trung gian trong phạm vi `expected_base` không chuyển hướng ra ngoài."""
    try:
        rel_parts = candidate.relative_to(expected_base).parts
    except ValueError:
        return
    current = expected_base
    # Kiểm tra các thư mục cha trung gian trước tên tệp cuối cùng.
    for part in rel_parts[:-1]:
        current = current / part
        resolved = _resolve_path(current)
        if not _is_within_directory(
            resolved, expected_base
        ) or not _is_within_directory(resolved, repo_root):
            raise ValueError(
                f"Schema directory component redirects outside allowed schemas/ root: {resolved}"
            )


def _resolve_safe_schema_output_path(
    output_path: Path | str,
    repo_root: Path | str | None = None,
) -> Path:
    """Xác thực đích xuất JSON Schema phải nằm trong `schemas/` hợp lệ và không bị chuyển hướng."""
    raw_str = str(output_path)
    if not raw_str or not raw_str.strip() or "\x00" in raw_str:
        raise ValueError("Schema output path must not be empty or contain NUL bytes.")
    if raw_str.startswith(("\\\\", "//")):
        raise ValueError(
            f"UNC or network schema output paths are forbidden: {raw_str!r}"
        )

    resolved_root = (
        _resolve_path(Path(repo_root))
        if repo_root is not None
        else _resolve_path(REPO_ROOT)
    )
    expected_schemas_root = resolved_root / "schemas"
    # Kiểm tra chính anchor `schemas/` trước để chặn chuyển hướng ra ngoài repo HOẶC sang thư mục khác trong repo (vd: scripts/).
    resolved_schemas_base = _resolve_path(expected_schemas_root)
    if not _is_within_directory(resolved_schemas_base, resolved_root):
        raise ValueError(
            f"Repository 'schemas' anchor resolves outside repository root: {resolved_schemas_base}"
        )
    if not _same_resolved_path(resolved_schemas_base, expected_schemas_root):
        raise ValueError(
            f"Repository 'schemas' anchor redirects to unexpected location: {resolved_schemas_base}"
        )

    collector_root = _resolve_path(resolved_root / "vov_data_collector")
    data_root = _resolve_path(resolved_root / "data")

    raw_path = Path(raw_str)
    if raw_path.is_absolute():
        candidate = raw_path
    else:
        normalized = raw_str.replace("\\", "/")
        if (
            _DRIVE_LETTER_RE.match(raw_str)
            or ".." in PurePosixPath(normalized).parts
            or ".." in PureWindowsPath(raw_str).parts
        ):
            raise ValueError(
                f"Relative schema output path must not escape repository: {raw_str!r}"
            )
        candidate = resolved_root / raw_path

    _validate_no_redirected_subpaths(
        candidate, expected_schemas_root, repo_root=resolved_root
    )
    resolved_target = _resolve_path(candidate)
    if _is_within_directory(resolved_target, collector_root) or _is_within_directory(
        resolved_target, data_root
    ):
        raise ValueError(
            f"Schema output path must never target collector or data directories: {resolved_target}"
        )

    if not _is_within_directory(
        resolved_target, expected_schemas_root
    ) or _same_resolved_path(resolved_target, expected_schemas_root):
        raise ValueError(
            f"Schema output path must resolve to a JSON file inside {expected_schemas_root}, "
            f"got: {resolved_target}"
        )

    if resolved_target.suffix.lower() != ".json":
        raise ValueError(
            f"Schema output path must use the '.json' extension, got: {resolved_target.name!r}"
        )

    if (
        resolved_target.name.casefold()
        == PROTECTED_PREPROCESSING_SCHEMA_NAME.casefold()
    ):
        raise ValueError(
            f"Refusing to overwrite protected Phase 02 schema file: {PROTECTED_PREPROCESSING_SCHEMA_NAME}"
        )

    if resolved_target.exists() and resolved_target.is_dir():
        raise ValueError(
            f"Schema output path points to an existing directory: {resolved_target}"
        )

    return resolved_target


class DistributionSummary(_StrictEdaModel):
    """Tóm tắt thống kê mô tả và phân vị chuẩn hóa cho một biến số học."""

    count: int = Field(..., ge=1)
    mean: float
    std: float = Field(..., ge=0.0)
    min: float
    p10: float
    p25: float
    p50: float
    p75: float
    p90: float
    p95: float
    p99: float
    max: float
    iqr: float = Field(..., ge=0.0)

    @model_validator(mode="after")
    def _check_quantile_monotonicity(self) -> Self:
        ordered = (
            self.min,
            self.p10,
            self.p25,
            self.p50,
            self.p75,
            self.p90,
            self.p95,
            self.p99,
            self.max,
        )
        for left, right in itertools.pairwise(ordered):
            if left > right + _FLOAT_ORDER_TOLERANCE:
                raise ValueError(
                    "DistributionSummary quantiles must be monotonically non-decreasing."
                )
        return self


class TokenizerModelSummary(_StrictEdaModel):
    """Kết quả thống kê độ dài token và tràn ngữ cảnh cho từng cấu hình tokenizer."""

    model_name: str
    checkpoint_id: str | None = None
    status: Literal["completed", "skipped"]
    skip_reason: str | None = None
    is_exact: bool
    word_segmentation: Literal["none", "pyvi"]
    checkpoint_max_length: int = Field(..., ge=2)
    special_tokens: int = Field(..., ge=0)
    deployment_eval_cap: int | None = Field(default=None, ge=2)
    overflow_rates_by_threshold: dict[int, float | None] = Field(default_factory=dict)
    chunk_count_stats: DistributionSummary | None = None
    total_content_tokens: int = Field(..., ge=0)

    @field_validator("model_name")
    @classmethod
    def _check_model_name(cls, value: str) -> str:
        return _validate_clean_non_empty_text(value, "model_name")

    @field_validator("checkpoint_id", "skip_reason")
    @classmethod
    def _check_optional_clean_text(cls, value: str | None, info: Any) -> str | None:
        if value is None:
            return None
        return _validate_clean_non_empty_text(value, info.field_name)

    @field_validator("overflow_rates_by_threshold")
    @classmethod
    def _check_overflow_rates(
        cls, value: dict[int, float | None]
    ) -> dict[int, float | None]:
        for threshold, rate in value.items():
            if threshold <= 0:
                raise ValueError("Overflow threshold keys must be positive integers.")
            if rate is not None and not (0.0 <= rate <= 1.0):
                raise ValueError(
                    f"Overflow rate for threshold {threshold} must be within [0, 1], got {rate}."
                )
        return value

    @model_validator(mode="after")
    def _check_tokenizer_invariants(self) -> Self:
        if self.checkpoint_max_length <= self.special_tokens:
            raise ValueError(
                "checkpoint_max_length must be strictly greater than special_tokens."
            )
        if self.deployment_eval_cap is not None:
            if self.deployment_eval_cap <= self.special_tokens:
                raise ValueError(
                    "deployment_eval_cap must be strictly greater than special_tokens."
                )
            if self.deployment_eval_cap > self.checkpoint_max_length:
                raise ValueError(
                    "deployment_eval_cap must not exceed checkpoint_max_length."
                )
        if self.status == "skipped":
            if self.skip_reason is None:
                raise ValueError(
                    "skip_reason must be provided when tokenizer status is 'skipped'."
                )
            if self.chunk_count_stats is not None:
                raise ValueError(
                    "chunk_count_stats must be None when tokenizer status is 'skipped'."
                )
        return self


class TopicKMetrics(_StrictEdaModel):
    """Chỉ số đánh giá chất lượng và độ ổn định cụm chủ đề tại một giá trị `K`."""

    k: int = Field(..., ge=2)
    kmeans_silhouette: float | None = Field(default=None, ge=-1.0, le=1.0)
    nmf_reconstruction_error: float | None = Field(default=None, ge=0.0)
    kmeans_stability_hungarian: float | None = Field(default=None, ge=0.0, le=1.0)
    nmf_stability_hungarian: float | None = Field(default=None, ge=0.0, le=1.0)
    min_cluster_size: int = Field(..., ge=0)
    max_cluster_size: int = Field(..., ge=0)

    @model_validator(mode="after")
    def _check_cluster_bounds(self) -> Self:
        if self.max_cluster_size < self.min_cluster_size:
            raise ValueError(
                "max_cluster_size must be greater than or equal to min_cluster_size."
            )
        return self


class InputFingerprints(_StrictEdaModel):
    """Dấu vân tay toàn vẹn SHA-256 và siêu dữ liệu nguồn Giai đoạn 02."""

    processed_summary_sha256: str
    processed_records_sha256: str
    interim_meta_sha256: str
    phase02_schema_version: str
    phase02_total_records: int = Field(..., ge=1)
    phase02_from_interim: bool
    is_trial_input: bool

    @field_validator(
        "processed_summary_sha256",
        "processed_records_sha256",
        "interim_meta_sha256",
    )
    @classmethod
    def _check_hashes(cls, value: str, info: Any) -> str:
        return _validate_sha256_hex(value, info.field_name)

    @field_validator("phase02_schema_version")
    @classmethod
    def _check_schema_ver(cls, value: str) -> str:
        return _validate_clean_non_empty_text(value, "phase02_schema_version")


class ModuleExecutionRecord(_StrictEdaModel):
    """Nhật ký thực thi của từng module phân tích."""

    module_name: AnalysisModuleName
    status: ModuleRunState
    duration_sec: float | None = Field(default=None, ge=0.0)
    reason: str | None = None
    resource_fingerprints: dict[str, str] = Field(default_factory=dict)

    @field_validator("reason")
    @classmethod
    def _check_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_clean_non_empty_text(value, "reason")

    @field_validator("resource_fingerprints")
    @classmethod
    def _check_resource_fingerprints(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for resource_key, digest in value.items():
            safe_key = _validate_clean_non_empty_text(
                resource_key, "resource_fingerprints key"
            )
            cleaned[safe_key] = _validate_sha256_hex(
                digest, f"resource_fingerprints[{safe_key!r}]"
            )
        return cleaned

    @model_validator(mode="after")
    def _check_execution_state(self) -> Self:
        if self.status == ModuleRunState.NOT_RUN and self.duration_sec is not None:
            raise ValueError(
                "duration_sec must be None when module status is 'not_run'."
            )
        if (
            self.status
            in {ModuleRunState.SKIPPED, ModuleRunState.FAILED, ModuleRunState.NOT_RUN}
            and self.reason is None
        ):
            raise ValueError(
                f"reason must be provided when module status is {self.status.value!r}."
            )
        return self


class SafeTokenizerSnapshot(_StrictEdaModel):
    """Ảnh chụp an toàn của cấu hình tokenizer (tuyệt đối không chứa `local_path`)."""

    name: str
    mode: Literal["estimator", "exact"]
    checkpoint_id: str | None = None
    tokenizer_revision: str | None = None
    multiplier: float | None = Field(default=None, gt=0.0)
    word_segmentation: Literal["none", "pyvi"]
    checkpoint_max_length: int = Field(..., ge=2)
    special_tokens: int = Field(..., ge=0)
    deployment_eval_cap: int | None = Field(default=None, ge=2)
    is_priority_model: bool
    enabled: bool
    has_local_path_configured: bool

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return _validate_clean_non_empty_text(value, "name")

    @field_validator("checkpoint_id", "tokenizer_revision")
    @classmethod
    def _check_optional_meta(cls, value: str | None, info: Any) -> str | None:
        if value is None:
            return None
        return _validate_clean_non_empty_text(value, info.field_name)


class SafeAnalysisConfigSnapshot(_StrictEdaModel):
    """Ảnh chụp tường minh mọi siêu tham số phân tích an toàn để định danh phiên bản chạy.

    Loại bỏ có chủ đích (không đưa vào snapshot):
    - `paths.*`: đường dẫn thư mục/tệp đầu vào và thư mục xuất báo cáo có thể chứa bố cục máy/run tag.
    - `token_analysis.models[*].local_path`: đường dẫn cục bộ trên máy cá nhân (chỉ giữ cờ `has_local_path_configured`).
    - `logging.level`: mức độ chi tiết log vận hành, không làm thay đổi kết quả phân tích hay nội dung artifact.
    """

    seed: int = Field(..., ge=0)
    random_seed: int = Field(..., ge=0)
    manual_review_per_stratum: int = Field(..., ge=1)
    max_manual_review_excerpt_chars: int = Field(..., ge=50, le=5000)
    enabled_modules: list[AnalysisModuleName]
    comparison_thresholds: list[int]
    overlap_tokens: int = Field(..., ge=0)
    allow_network_download: Literal[False] = False
    missing_tokenizer_policy: Literal["warn_and_skip_exact", "fail"]
    tokenizers: list[SafeTokenizerSnapshot]
    use_mutagen: bool
    use_ffprobe_fallback: bool
    ffprobe_timeout_sec: float = Field(..., gt=0.0)
    min_valid_duration_sec: float = Field(..., gt=0.0)
    outlier_iqr_factor: float = Field(..., gt=0.0)
    audit_all_multi_clusters: bool
    mandatory_cluster_min_size: int = Field(..., ge=2)
    review_lower_ratio: float = Field(..., gt=0.0, lt=1.0)
    inter_scan_mode: Literal["exact_full", "sampled"]
    enable_indel_length_upper_bound: bool
    probe_manifest_visible_cells: bool
    probe_sample_limit: int | None = Field(default=None, ge=1)
    imbalance_warn_ratio: float = Field(..., gt=1.0)
    cer_severity_bins: list[float]
    extreme_length_ratio_min: float = Field(..., gt=0.0)
    extreme_length_ratio_max: float = Field(..., gt=0.0)
    template_min_doc_freq_ratio: float = Field(..., gt=0.0, le=1.0)
    template_edge_chars: int = Field(..., ge=20)
    text_preference: Literal["edited_first", "original_first"]
    min_char_length: int = Field(..., ge=1)
    use_vietnamese_word_segmentation: bool
    tfidf_min_df: int = Field(..., ge=1)
    tfidf_max_df: float = Field(..., gt=0.0, le=1.0)
    tfidf_ngram_range: tuple[int, int]
    tfidf_max_features: int = Field(..., ge=10)
    k_values: list[int]
    stability_seeds: list[int]
    stability_matching: Literal["hungarian"] = "hungarian"
    top_k_keywords: int = Field(..., ge=1)
    representatives_per_cluster: int = Field(..., ge=1)
    visualization_dpi: int = Field(..., ge=72, le=1200)
    visualization_figure_format: Literal["png"] = "png"
    visualization_font_family: str
    export_csv_tables: bool
    export_markdown: bool
    export_json: bool
    export_manual_review_bundles: bool

    @field_validator("tfidf_ngram_range")
    @classmethod
    def _check_snapshot_ngram_range(cls, value: tuple[int, int]) -> tuple[int, int]:
        low, high = value
        if low < 1 or high < low:
            raise ValueError("tfidf_ngram_range must satisfy 1 <= min_n <= max_n.")
        return value

    @field_validator("visualization_font_family")
    @classmethod
    def _check_snapshot_font_family(cls, value: str) -> str:
        return _validate_clean_non_empty_text(value, "visualization_font_family")


def canonical_config_snapshot_json(snapshot: SafeAnalysisConfigSnapshot) -> str:
    """Tuần tự hóa chuẩn hóa và tất định cho `SafeAnalysisConfigSnapshot` (độc lập thứ tự khóa)."""
    return json.dumps(
        snapshot.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def compute_config_snapshot_sha256(snapshot: SafeAnalysisConfigSnapshot) -> str:
    """Tính SHA-256 chuẩn tắc từ JSON đã sắp xếp khóa của `SafeAnalysisConfigSnapshot`."""
    return hashlib.sha256(
        canonical_config_snapshot_json(snapshot).encode("utf-8")
    ).hexdigest()


class RunMetadata(_StrictEdaModel):
    """Siêu dữ liệu tái lập cho một lần thực thi Giai đoạn 03."""

    run_id: str
    started_at_utc: datetime
    completed_at_utc: datetime | None = None
    eda_pipeline_version: str = EDA_PIPELINE_VERSION
    eda_schema_version: str = EDA_SCHEMA_VERSION
    seed: int = Field(..., ge=0)
    git_commit: str | None = None
    input_fingerprints: InputFingerprints
    safe_config: SafeAnalysisConfigSnapshot
    config_snapshot_sha256: str
    module_executions: list[ModuleExecutionRecord] = Field(default_factory=list)

    @field_validator("run_id", "eda_pipeline_version", "eda_schema_version")
    @classmethod
    def _check_non_empty(cls, value: str, info: Any) -> str:
        return _validate_clean_non_empty_text(value, info.field_name)

    @field_validator("git_commit")
    @classmethod
    def _check_git_commit(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_clean_non_empty_text(value, "git_commit")

    @field_validator("config_snapshot_sha256")
    @classmethod
    def _check_cfg_hash(cls, value: str) -> str:
        return _validate_sha256_hex(value, "config_snapshot_sha256")

    @model_validator(mode="after")
    def _check_unique_modules(self) -> Self:
        seen: set[str] = set()
        for item in self.module_executions:
            if item.module_name in seen:
                raise ValueError(
                    f"Duplicate module_name in RunMetadata.module_executions: {item.module_name!r}"
                )
            seen.add(item.module_name)
        return self


class ManifestArtifactItem(_StrictEdaModel):
    """Thông tin kiểm định cho từng tệp đầu ra nằm trong `eda_manifest.json`."""

    relative_path: str
    sha256: str
    bytes: int = Field(..., ge=0)
    kind: Literal["summary", "metadata", "table", "figure", "report", "manual_review"]
    sensitivity: Literal["public_aggregate", "local_only_sensitive"]

    @field_validator("relative_path")
    @classmethod
    def _check_rel_path(cls, value: str) -> str:
        return _validate_relative_artifact_path(value, "relative_path")

    @field_validator("sha256")
    @classmethod
    def _check_hash(cls, value: str) -> str:
        return _validate_sha256_hex(value, "sha256")

    @model_validator(mode="after")
    def _check_manual_review_sensitivity(self) -> Self:
        parts = PurePosixPath(self.relative_path).parts
        dir_parts_cf = tuple(part.casefold() for part in parts[:-1])
        is_in_manual_review_dir = "manual_review" in dir_parts_cf
        is_under_top_manual_review = (
            len(parts) >= 2 and parts[0].casefold() == "manual_review"
        )

        if self.kind == "manual_review":
            if not is_under_top_manual_review:
                raise ValueError(
                    "Artifacts with kind='manual_review' must reside inside the 'manual_review/' directory."
                )
            if self.sensitivity != "local_only_sensitive":
                raise ValueError(
                    "Artifacts with kind='manual_review' must have sensitivity='local_only_sensitive'."
                )
        if is_in_manual_review_dir and self.sensitivity != "local_only_sensitive":
            raise ValueError(
                "Artifacts inside 'manual_review/' must have sensitivity='local_only_sensitive'."
            )
        return self


class EdaOutputManifest(_StrictEdaModel):
    """Manifest khóa toàn vẹn toàn bộ đầu ra của một lần chạy Phase 03."""

    eda_schema_version: str = EDA_SCHEMA_VERSION
    run_id: str
    technical_status: TechnicalStatus
    review_status: ReviewStatus
    input_fingerprints: InputFingerprints
    config_snapshot_sha256: str
    resource_fingerprints: dict[str, str] = Field(default_factory=dict)
    artifacts: list[ManifestArtifactItem] = Field(default_factory=list)

    @field_validator("eda_schema_version", "run_id")
    @classmethod
    def _check_non_empty(cls, value: str, info: Any) -> str:
        return _validate_clean_non_empty_text(value, info.field_name)

    @field_validator("config_snapshot_sha256")
    @classmethod
    def _check_cfg_hash(cls, value: str) -> str:
        return _validate_sha256_hex(value, "config_snapshot_sha256")

    @field_validator("resource_fingerprints")
    @classmethod
    def _check_res_fps(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for key, digest in value.items():
            safe_key = _validate_clean_non_empty_text(key, "resource_fingerprints key")
            cleaned[safe_key] = _validate_sha256_hex(
                digest, f"resource_fingerprints[{safe_key!r}]"
            )
        return cleaned

    @model_validator(mode="after")
    def _check_manifest_invariants(self) -> Self:
        seen_paths: set[str] = set()
        for item in self.artifacts:
            alias = item.relative_path.casefold()
            if alias in seen_paths:
                raise ValueError(
                    f"Duplicate artifact path in EdaOutputManifest: {item.relative_path!r}"
                )
            seen_paths.add(alias)
        if (
            self.technical_status
            in {TechnicalStatus.FAILED, TechnicalStatus.INTERRUPTED}
            and self.review_status == ReviewStatus.APPROVED
        ):
            raise ValueError(
                "review_status cannot be 'approved' when technical_status is 'failed' or 'interrupted'."
            )
        return self


class CorpusStatsResult(_StrictEdaModel):
    """Hợp đồng kết quả của `corpus_stats.py` (phương thức, cờ chất lượng, eligibility)."""

    total_records: int = Field(..., ge=0)
    total_clusters: int = Field(..., ge=0)
    modality_presence_counts: dict[str, int] = Field(default_factory=dict)
    text_usability_by_audio_counts: dict[str, int] = Field(default_factory=dict)
    collector_status_counts: dict[str, dict[str, int]] = Field(default_factory=dict)
    quality_flag_counts: dict[QualityFlag, int] = Field(default_factory=dict)
    quality_flag_cluster_counts: dict[QualityFlag, int] = Field(default_factory=dict)
    too_short_unique_count: int = Field(..., ge=0)
    high_non_vn_unique_count: int = Field(..., ge=0)
    unique_anomaly_union_count: int = Field(..., ge=0)
    eligibility_counts: dict[str, int] = Field(default_factory=dict)
    modality_coverage_ratios: dict[str, float | None] = Field(default_factory=dict)

    @field_validator(
        "modality_presence_counts",
        "text_usability_by_audio_counts",
        "eligibility_counts",
    )
    @classmethod
    def _check_non_negative_counts(cls, value: dict[str, int]) -> dict[str, int]:
        for key, count in value.items():
            _validate_clean_non_empty_text(key, "count key")
            if count < 0:
                raise ValueError(
                    f"Count for {key!r} must be non-negative, got {count}."
                )
        return value

    @field_validator("collector_status_counts")
    @classmethod
    def _check_nested_counts(
        cls, value: dict[str, dict[str, int]]
    ) -> dict[str, dict[str, int]]:
        for modality, statuses in value.items():
            _validate_clean_non_empty_text(modality, "modality key")
            for status_name, count in statuses.items():
                _validate_clean_non_empty_text(status_name, "collector_status key")
                if count < 0:
                    raise ValueError(
                        f"Count for {modality}.{status_name} must be non-negative."
                    )
        return value

    @field_validator("quality_flag_counts", "quality_flag_cluster_counts")
    @classmethod
    def _check_flag_counts(
        cls, value: dict[QualityFlag, int]
    ) -> dict[QualityFlag, int]:
        for flag, count in value.items():
            if count < 0:
                raise ValueError(
                    f"QualityFlag count for {flag.value!r} must be non-negative."
                )
        return value

    @field_validator("modality_coverage_ratios")
    @classmethod
    def _check_ratios(cls, value: dict[str, float | None]) -> dict[str, float | None]:
        for key, ratio in value.items():
            _validate_clean_non_empty_text(key, "ratio key")
            if ratio is not None and not (0.0 <= ratio <= 1.0):
                raise ValueError(
                    f"Coverage ratio for {key!r} must be in [0, 1], got {ratio}."
                )
        return value

    @model_validator(mode="after")
    def _check_corpus_invariants(self) -> Self:
        if self.total_clusters > self.total_records:
            raise ValueError("total_clusters cannot exceed total_records.")
        max_single = max(self.too_short_unique_count, self.high_non_vn_unique_count)
        if self.unique_anomaly_union_count < max_single:
            raise ValueError(
                "unique_anomaly_union_count must be >= max(too_short_unique_count, high_non_vn_unique_count)."
            )
        if (
            self.unique_anomaly_union_count
            > self.too_short_unique_count + self.high_non_vn_unique_count
        ):
            raise ValueError(
                "unique_anomaly_union_count cannot exceed the sum of individual anomaly counts."
            )
        if self.unique_anomaly_union_count > self.total_records:
            raise ValueError("unique_anomaly_union_count cannot exceed total_records.")
        if self.total_records == 0:
            for key, ratio in self.modality_coverage_ratios.items():
                if ratio is not None:
                    raise ValueError(
                        f"Coverage ratio {key!r} must be None when total_records is 0."
                    )
        return self


class TranscriptStatsResult(_StrictEdaModel):
    """Hợp đồng kết quả của `transcript_stats.py`."""

    original_char_stats: DistributionSummary | None = None
    edited_char_stats: DistributionSummary | None = None
    original_word_stats: DistributionSummary | None = None
    edited_word_stats: DistributionSummary | None = None
    cluster_rep_char_stats: DistributionSummary | None = None
    cluster_rep_word_stats: DistributionSummary | None = None
    word_segmentation_mode: str
    outlier_record_count: int = Field(..., ge=0)

    @field_validator("word_segmentation_mode")
    @classmethod
    def _check_seg_mode(cls, value: str) -> str:
        return _validate_clean_non_empty_text(value, "word_segmentation_mode")


class TokenAnalysisResult(_StrictEdaModel):
    """Hợp đồng kết quả của `token_analysis.py`."""

    models: list[TokenizerModelSummary] = Field(default_factory=list)
    priority_models_exact_ready: bool
    gate3_ready_for_decision: bool

    @model_validator(mode="after")
    def _check_token_result_invariants(self) -> Self:
        seen_names: set[str] = set()
        for item in self.models:
            if item.model_name in seen_names:
                raise ValueError(
                    f"Duplicate model_name in TokenAnalysisResult: {item.model_name!r}"
                )
            seen_names.add(item.model_name)
        if self.gate3_ready_for_decision and not self.priority_models_exact_ready:
            raise ValueError(
                "gate3_ready_for_decision cannot be True when priority_models_exact_ready is False."
            )
        return self


class AudioStatsResult(_StrictEdaModel):
    """Hợp đồng kết quả của `audio_stats.py`."""

    eligible_audio_count: int = Field(..., ge=0)
    probed_success_count: int = Field(..., ge=0)
    probed_error_count: int = Field(..., ge=0)
    missing_or_ineligible_count: int = Field(..., ge=0)
    fallback_ffprobe_count: int = Field(..., ge=0)
    invalid_duration_count: int = Field(..., ge=0)
    duration_sec_stats: DistributionSummary | None = None
    wpm_original_stats: DistributionSummary | None = None
    cps_original_stats: DistributionSummary | None = None
    pearson_duration_char_r: float | None = Field(default=None, ge=-1.0, le=1.0)
    pearson_p_value: float | None = Field(default=None, ge=0.0, le=1.0)
    spearman_duration_char_rho: float | None = Field(default=None, ge=-1.0, le=1.0)
    spearman_p_value: float | None = Field(default=None, ge=0.0, le=1.0)
    outlier_count: int = Field(..., ge=0)

    @model_validator(mode="after")
    def _check_audio_counts(self) -> Self:
        if (
            self.probed_success_count + self.probed_error_count
            > self.eligible_audio_count
        ):
            raise ValueError(
                "probed_success_count + probed_error_count cannot exceed eligible_audio_count."
            )
        if self.fallback_ffprobe_count > self.probed_success_count:
            raise ValueError(
                "fallback_ffprobe_count cannot exceed probed_success_count."
            )
        return self


class DedupAuditResult(_StrictEdaModel):
    """Hợp đồng kết quả của `dedup_audit.py` (Decision Gate 2)."""

    tau_verify_from_phase02: float = Field(..., gt=0.0, le=1.0)
    lsh_threshold_from_phase02: float = Field(..., gt=0.0, le=1.0)
    review_lower_bound: float = Field(..., gt=0.0, lt=1.0)
    total_multi_clusters: int = Field(..., ge=0)
    total_intra_cluster_pairs: int = Field(..., ge=0)
    chaining_suspected_cluster_count: int = Field(..., ge=0)
    mandatory_review_cluster_count: int = Field(..., ge=0)
    intercluster_variant_count: int = Field(..., ge=0)
    intercluster_cluster_count: int = Field(..., ge=0)
    theoretical_inter_pairs: int = Field(..., ge=0)
    indel_pruned_pairs: int = Field(..., ge=0)
    computed_inter_pairs: int = Field(..., ge=0)
    inter_scan_mode: Literal["exact_full", "sampled"]
    inter_coverage_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    lower_band_pair_count: int = Field(..., ge=0)
    suspected_missed_pair_count: int = Field(..., ge=0)

    @model_validator(mode="after")
    def _check_dedup_invariants(self) -> Self:
        if self.chaining_suspected_cluster_count > self.total_multi_clusters:
            raise ValueError(
                "chaining_suspected_cluster_count cannot exceed total_multi_clusters."
            )
        if self.mandatory_review_cluster_count > self.total_multi_clusters:
            raise ValueError(
                "mandatory_review_cluster_count cannot exceed total_multi_clusters."
            )
        if (
            self.indel_pruned_pairs + self.computed_inter_pairs
            > self.theoretical_inter_pairs
        ):
            raise ValueError(
                "indel_pruned_pairs + computed_inter_pairs cannot exceed theoretical_inter_pairs."
            )
        if self.intercluster_cluster_count > self.intercluster_variant_count:
            raise ValueError(
                "intercluster_cluster_count cannot exceed intercluster_variant_count."
            )
        return self


class CategoryAuditResult(_StrictEdaModel):
    """Hợp đồng kết quả của `category_audit.py` (Decision Gate 1)."""

    category_audit_status: CategoryAuditStatus
    existing_category_enabled_phase02: bool
    manifest_probed: bool
    probe_record_count: int = Field(..., ge=0)
    candidate_column_count: int = Field(..., ge=0)
    coverage_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    distinct_category_count: int | None = Field(default=None, ge=0)
    imbalance_ratio: float | None = Field(default=None, ge=1.0)
    gini_coefficient: float | None = Field(default=None, ge=0.0, le=1.0)
    eligible_labeled_multi_cluster_count: int = Field(..., ge=0)
    intra_cluster_consistency: float | None = Field(default=None, ge=0.0, le=1.0)
    recommended_rq1_action: str

    @field_validator("recommended_rq1_action")
    @classmethod
    def _check_action(cls, value: str) -> str:
        return _validate_clean_non_empty_text(value, "recommended_rq1_action")

    @model_validator(mode="after")
    def _check_category_invariants(self) -> Self:
        # Thống nhất ý nghĩa manifest_probed: False buộc count=0, True buộc probe_record_count > 0.
        if not self.manifest_probed:
            if self.probe_record_count != 0 or self.candidate_column_count != 0:
                raise ValueError(
                    "probe_record_count and candidate_column_count must be 0 when manifest_probed is False."
                )
        elif self.probe_record_count <= 0:
            raise ValueError(
                "probe_record_count must be > 0 when manifest_probed is True."
            )

        pre_extract_states = {
            CategoryAuditStatus.NOT_PROBED,
            CategoryAuditStatus.MANIFEST_MISSING,
            CategoryAuditStatus.CANDIDATE_FOUND,
            CategoryAuditStatus.CONFIRMED_UNAVAILABLE_IN_SOURCE,
        }
        if self.category_audit_status in pre_extract_states:
            nullable_metrics = (
                self.coverage_ratio,
                self.distinct_category_count,
                self.imbalance_ratio,
                self.gini_coefficient,
                self.intra_cluster_consistency,
            )
            if any(metric is not None for metric in nullable_metrics):
                raise ValueError(
                    "Distribution and consistency metrics must be None before category labels are available."
                )
            if self.eligible_labeled_multi_cluster_count != 0:
                raise ValueError(
                    "eligible_labeled_multi_cluster_count must be 0 before category labels are available."
                )

        if self.category_audit_status in {
            CategoryAuditStatus.NOT_PROBED,
            CategoryAuditStatus.MANIFEST_MISSING,
        }:
            if (
                self.manifest_probed
                or self.probe_record_count != 0
                or self.candidate_column_count != 0
            ):
                raise ValueError(
                    f"Status {self.category_audit_status.value!r} requires manifest_probed=False, "
                    "probe_record_count=0 and candidate_column_count=0."
                )
        elif self.category_audit_status == CategoryAuditStatus.CANDIDATE_FOUND:
            if (
                not self.manifest_probed
                or self.probe_record_count <= 0
                or self.candidate_column_count <= 0
            ):
                raise ValueError(
                    "Status 'candidate_found' requires manifest_probed=True, probe_record_count > 0, "
                    "and candidate_column_count > 0."
                )
        elif (
            self.category_audit_status
            == CategoryAuditStatus.CONFIRMED_UNAVAILABLE_IN_SOURCE
        ):
            # Lưu ý giới hạn hợp đồng: xác nhận bao phủ toàn nguồn (full-source coverage) thuộc logic Step 02.
            if (
                not self.manifest_probed
                or self.probe_record_count <= 0
                or self.candidate_column_count != 0
            ):
                raise ValueError(
                    "Status 'confirmed_unavailable_in_source' requires manifest_probed=True, "
                    "probe_record_count > 0, and candidate_column_count == 0."
                )
        else:
            # available_low_quality / available_usable: cần Phase 02 đã bật; không bắt buộc probe lại manifest.
            if not self.existing_category_enabled_phase02:
                raise ValueError(
                    "existing_category_enabled_phase02 must be True when category_audit_status indicates available labels."
                )

        if (
            self.eligible_labeled_multi_cluster_count == 0
            and self.intra_cluster_consistency is not None
        ):
            raise ValueError(
                "intra_cluster_consistency must be None when eligible_labeled_multi_cluster_count is 0."
            )
        return self


class AsrAnalysisResult(_StrictEdaModel):
    """Hợp đồng kết quả của `asr_analysis.py` (tín hiệu rà soát nhiễu ASR vs biên tập)."""

    paired_transcript_count: int = Field(..., ge=0)
    cer_proxy_stats: DistributionSummary | None = None
    wer_proxy_stats: DistributionSummary | None = None
    length_ratio_stats: DistributionSummary | None = None
    cer_stratum_counts: dict[str, int] = Field(default_factory=dict)
    extreme_length_ratio_count: int = Field(..., ge=0)
    repetition_diff_median: float | None = None
    non_vn_diff_median: float | None = None
    template_candidate_count: int = Field(..., ge=0)
    is_screening_signal_only: Literal[True] = True

    @field_validator("cer_stratum_counts")
    @classmethod
    def _check_strata_counts(cls, value: dict[str, int]) -> dict[str, int]:
        for stratum, count in value.items():
            _validate_clean_non_empty_text(stratum, "cer_stratum key")
            if count < 0:
                raise ValueError(
                    f"Stratum count for {stratum!r} must be non-negative, got {count}."
                )
        return value

    @model_validator(mode="after")
    def _check_paired_zero(self) -> Self:
        if self.paired_transcript_count == 0 and any(
            item is not None
            for item in (
                self.cer_proxy_stats,
                self.wer_proxy_stats,
                self.length_ratio_stats,
                self.repetition_diff_median,
                self.non_vn_diff_median,
            )
        ):
            raise ValueError(
                "Paired summary statistics must be None when paired_transcript_count is 0."
            )
        return self


class TopicDiscoveryResult(_StrictEdaModel):
    """Hợp đồng kết quả của `topic_discovery.py` (Decision Gate 4, không chốt taxonomy)."""

    total_clusters_input: int = Field(..., ge=0)
    clusters_used: int = Field(..., ge=0)
    clusters_excluded: int = Field(..., ge=0)
    exclusion_reasons: dict[
        Literal[
            "no_usable_text",
            "below_min_char_length",
            "empty_after_template_removal",
        ],
        int,
    ] = Field(default_factory=dict)
    k_values_evaluated: list[int] = Field(default_factory=list)
    k_values_skipped: list[int] = Field(default_factory=list)
    stability_method: Literal["hungarian_linear_sum_assignment"] = (
        "hungarian_linear_sum_assignment"
    )
    k_metrics: list[TopicKMetrics] = Field(default_factory=list)
    taxonomy_frozen: Literal[False] = False

    @field_validator("k_values_evaluated", "k_values_skipped")
    @classmethod
    def _check_k_lists(cls, value: list[int]) -> list[int]:
        for k in value:
            if k < 2:
                raise ValueError(f"Topic count k must be >= 2, got {k}.")
        return value

    @model_validator(mode="after")
    def _check_topic_counts(self) -> Self:
        if self.total_clusters_input != self.clusters_used + self.clusters_excluded:
            raise ValueError(
                "total_clusters_input must equal clusters_used + clusters_excluded."
            )
        for reason, count in self.exclusion_reasons.items():
            if count < 0:
                raise ValueError(
                    f"Exclusion count for {reason!r} must be non-negative."
                )
        if (
            self.exclusion_reasons
            and sum(self.exclusion_reasons.values()) != self.clusters_excluded
        ):
            raise ValueError("Sum of exclusion_reasons must equal clusters_excluded.")
        if (
            len(self.k_metrics) > len(self.k_values_evaluated)
            and self.k_values_evaluated
        ):
            raise ValueError("k_metrics length cannot exceed k_values_evaluated.")
        return self


class EdaSummaryReport(_StrictEdaModel):
    """Báo cáo tổng hợp cấp cao nhất cho Giai đoạn 03 (`eda_summary.json`)."""

    eda_schema_version: str = EDA_SCHEMA_VERSION
    run_id: str
    technical_status: TechnicalStatus
    review_status: ReviewStatus
    is_trial_input: bool
    input_fingerprints: InputFingerprints
    safe_config: SafeAnalysisConfigSnapshot
    module_executions: list[ModuleExecutionRecord] = Field(default_factory=list)
    corpus_stats: CorpusStatsResult | None = None
    transcript_stats: TranscriptStatsResult | None = None
    token_analysis: TokenAnalysisResult | None = None
    audio_stats: AudioStatsResult | None = None
    dedup_audit: DedupAuditResult | None = None
    category_audit: CategoryAuditResult | None = None
    asr_analysis: AsrAnalysisResult | None = None
    topic_discovery: TopicDiscoveryResult | None = None
    warnings: list[str] = Field(default_factory=list)

    @field_validator("eda_schema_version", "run_id")
    @classmethod
    def _check_non_empty(cls, value: str, info: Any) -> str:
        return _validate_clean_non_empty_text(value, info.field_name)

    @field_validator("warnings")
    @classmethod
    def _check_warnings(cls, value: list[str]) -> list[str]:
        return [_validate_clean_non_empty_text(item, "warnings item") for item in value]

    @model_validator(mode="after")
    def _check_report_consistency(self) -> Self:
        if self.is_trial_input != self.input_fingerprints.is_trial_input:
            raise ValueError(
                "EdaSummaryReport.is_trial_input must match input_fingerprints.is_trial_input."
            )

        by_module: dict[str, ModuleExecutionRecord] = {}
        for rec in self.module_executions:
            if rec.module_name in by_module:
                raise ValueError(
                    f"Duplicate module_name in module_executions: {rec.module_name!r}"
                )
            by_module[rec.module_name] = rec

        for module_name in CANONICAL_ANALYSIS_MODULES:
            result_obj = getattr(self, module_name)
            exec_rec = by_module.get(module_name)
            if exec_rec is None:
                if result_obj is not None:
                    raise ValueError(
                        f"Result for {module_name!r} is populated without a matching ModuleExecutionRecord."
                    )
                continue
            if exec_rec.status in {ModuleRunState.NOT_RUN, ModuleRunState.FAILED}:
                if result_obj is not None:
                    raise ValueError(
                        f"Result for {module_name!r} must be None when status is {exec_rec.status.value!r}."
                    )
            elif exec_rec.status == ModuleRunState.COMPLETED:
                if result_obj is None:
                    raise ValueError(
                        f"Result for {module_name!r} must not be None when status is 'completed'."
                    )
            elif (
                exec_rec.status == ModuleRunState.SKIPPED
                and module_name not in {"token_analysis", "category_audit"}
                and result_obj is not None
            ):
                # token_analysis/category_audit có thể trả Result có trạng thái skipped/not_probed hoặc None.
                raise ValueError(
                    f"Result for {module_name!r} must be None when status is 'skipped'."
                )

        if self.technical_status == TechnicalStatus.COMPLETE:
            for module_name in CANONICAL_ANALYSIS_MODULES:
                exec_rec = by_module.get(module_name)
                if exec_rec is None or exec_rec.status in {
                    ModuleRunState.NOT_RUN,
                    ModuleRunState.FAILED,
                }:
                    raise ValueError(
                        "technical_status='complete' requires all 8 modules in module_executions "
                        "to have status 'completed' or 'skipped'."
                    )
        if (
            self.technical_status
            in {TechnicalStatus.FAILED, TechnicalStatus.INTERRUPTED}
            and self.review_status == ReviewStatus.APPROVED
        ):
            raise ValueError(
                "review_status cannot be 'approved' when technical_status is 'failed' or 'interrupted'."
            )
        return self


def export_eda_report_json_schema(
    output_path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Sinh JSON Schema Draft 2020-12 từ `EdaSummaryReport` và ghi nguyên tử vào `schemas/`."""
    schema = EdaSummaryReport.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"

    if output_path is not None:
        resolved_target = _resolve_safe_schema_output_path(
            output_path, repo_root=repo_root
        )
        payload = (
            json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        )
        resolved_target.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_name = tempfile.mkstemp(
            prefix=f".{resolved_target.stem}.",
            suffix=".tmp",
            dir=str(resolved_target.parent),
        )
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
                handle.flush()
            os.replace(tmp_name, resolved_target)
        except Exception:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    return schema


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sinh tệp JSON Schema Draft 2020-12 từ Pydantic model EdaSummaryReport."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_EDA_SCHEMA_PATH,
        help="Đường dẫn tệp JSON Schema đầu ra trong phạm vi thư mục schemas/.",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args()
    try:
        export_eda_report_json_schema(args.output)
    except ValueError as exc:
        print(f"Schema export rejected: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    print(f"Wrote EdaSummaryReport JSON Schema to {args.output}")
