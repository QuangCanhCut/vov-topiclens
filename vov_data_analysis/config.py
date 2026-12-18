"""Nạp, trộn nhiều tầng và kiểm định cấu hình cho Giai đoạn 03 (`vov_data_analysis`).

Nhiệm vụ của file này:
- Đọc cấu hình YAML mẫu (`configs/analysis.example.yaml`) và cấu hình cục bộ tùy chọn
  (`configs/analysis.local.yaml`).
- Áp dụng đúng thứ tự ưu tiên ghi đè: `Cờ CLI > local YAML > example YAML`, trong đó
  riêng `token_analysis.models` được trộn theo khóa `name` để ghi đè `local_path`/`enabled`
  của một tokenizer mà không làm mất các mô hình khác (cấm trùng `name` trong cùng tầng).
- Kiểm định toàn bộ siêu tham số, ràng buộc tokenizer (`M > S`, `0 <= O < M - S`, gồm cả
  `deployment_eval_cap`), phân tầng CER, `k_values >= 2`, `stability_matching == "hungarian"`,
  và khóa tải mạng (`allow_network_download == False`).
- Bảo vệ đường dẫn an toàn không tạo thư mục khi kiểm định:
  - Phân biệt đường dẫn cấu hình/đầu vào với đích ghi `output_dir`.
  - Đích ghi `output_dir` bắt buộc phân giải vào thư mục con hợp lệ bên trong
    `artifacts/reports/`, kiểm tra cả anchor `artifacts` và `artifacts/reports`, chặn `..`,
    tiền tố giả (`artifacts/reports_fake`), ổ đĩa Windows, UNC và symlink/junction thoát gốc.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from copy import deepcopy
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    PRIORITY_ENCODER_CONTRACTS,
    QWEN3_NATIVE_CONTEXT,
    QWEN3_PRODUCTION_CHECKPOINT_ID,
    AnalysisModuleName,
    SafeAnalysisConfigSnapshot,
    SafeQwen3ConfigSnapshot,
    SafeTfidfConfigSnapshot,
    SafeTokenizerSnapshot,
    _is_within_directory,
    _reject_bool_for_int,
    _same_resolved_path,
    _validate_sha256_hex,
    compute_config_snapshot_sha256,
    validate_safe_revision,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ANALYSIS_CONFIG_PATH = Path("configs/analysis.example.yaml")
DEFAULT_LOCAL_ANALYSIS_CONFIG_FILENAME = "analysis.local.yaml"

_DRIVE_LETTER_RE = re.compile(r"\A[A-Za-z]:")
RETIRED_TOKENIZER_NAMES = frozenset({"xlm_roberta_base"})
RETIRED_CHECKPOINT_IDS = frozenset({"xlm-roberta-base"})


def _is_retired_xlmr_identifier(value: str | None) -> bool:
    if not isinstance(value, str):
        return False
    norm = value.strip().casefold()
    return (
        norm in RETIRED_TOKENIZER_NAMES
        or norm in RETIRED_CHECKPOINT_IDS
        or "xlm-roberta" in norm
        or "xlm_roberta" in norm
    )


TFIDF_ANALYZER_SPEC_VERSION = "vi_unigram_bigram_v1"
QWEN3_PROMPT_SPEC_VERSION = "qwen3_proxy_prompts_v1"
QWEN3_SYSTEM_PROMPT_V1 = (
    "Chọn một chủ đề chính. A = Giáo dục. B = Thể thao. C = Kinh tế. "
    "Chỉ trả về JSON với khóa topic_id."
)
QWEN3_USER_PREFIX_V1 = "Transcript:\n"
QWEN3_FEW_SHOT_EXAMPLES_V1: tuple[tuple[str, str], ...] = (
    ("Các trường công bố lịch tuyển sinh.", '{"topic_id":"A"}'),
    ("Đội tuyển chuẩn bị trận chung kết.", '{"topic_id":"B"}'),
)


class ConfigMigrationError(ValueError):
    """Lỗi cấu hình kế thừa từ bản cũ (ví dụ còn XLM-R đã loại khỏi phạm vi)."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(f"[{error_code}] {message}")


def _sha256_canonical_json(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class _StrictConfigModel(BaseModel):
    """Lớp nền cấu hình: cấm trường lạ (`extra='forbid'`) và cấm `NaN`/`Inf`."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def _validate_relative_repo_path(value: str, field_name: str) -> str:
    """Chặn đường dẫn tuyệt đối, ổ đĩa Windows, UNC, NUL và nhảy thư mục cha (`..`)."""
    cleaned = value.strip()
    if not cleaned or "\x00" in value:
        raise ValueError(f"{field_name} must not be empty or contain NUL bytes.")
    if cleaned.startswith(("/", "\\")) or _DRIVE_LETTER_RE.match(cleaned):
        raise ValueError(
            f"{field_name} must be a relative path inside the repository, got: {value!r}"
        )
    normalized = cleaned.replace("\\", "/")
    if (
        ".." in PurePosixPath(normalized).parts
        or ".." in PureWindowsPath(cleaned).parts
    ):
        raise ValueError(
            f"{field_name} must not contain parent directory traversal ('..'): {value!r}"
        )
    return normalized


def _validate_plain_filename(value: str, field_name: str) -> str:
    """Kiểm tra tên tệp thuần, không chứa dấu phân tách đường dẫn hoặc ổ đĩa."""
    cleaned = value.strip()
    if not cleaned or cleaned != value or "\x00" in cleaned:
        raise ValueError(
            f"{field_name} must be a non-empty filename without surrounding whitespace."
        )
    if (
        "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or _DRIVE_LETTER_RE.match(cleaned)
        or ":" in cleaned
    ):
        raise ValueError(
            f"{field_name} must be a plain filename without path separators: {value!r}"
        )
    return cleaned


def _resolve_path(path: Path) -> Path:
    """Phân giải đường dẫn thực tế (tách hàm riêng để kiểm thử mô phỏng an toàn)."""
    return path.resolve(strict=False)


def _validate_no_escaping_ancestors(candidate: Path, stop_at_root: Path) -> None:
    """Kiểm tra mọi thành phần tồn tại trên đĩa từ root đến đích không trỏ ra ngoài root."""
    try:
        rel_parts = candidate.relative_to(stop_at_root).parts
    except ValueError:
        return
    current = stop_at_root
    for part in rel_parts:
        current = current / part
        if current.exists() or current.is_symlink():
            resolved = _resolve_path(current)
            if not _is_within_directory(resolved, stop_at_root):
                raise ValueError(
                    f"Path component {current} resolves outside repository root: {resolved}"
                )


class AnalysisPathsConfig(_StrictConfigModel):
    """Đường dẫn đầu vào từ Giai đoạn 01/02 và thư mục xuất báo cáo Giai đoạn 03."""

    processed_summary_path: str = "data/processed/preprocessing_summary.json"
    processed_records_path: str = "data/processed/records_v1.jsonl"
    interim_meta_path: str = "data/interim/records_interim.meta.json"
    raw_data_dir: str = "vov_data_collector/data"
    manifest_filename: str = "manifest.jsonl"
    output_dir: str = "artifacts/reports/eda_v1"

    @field_validator(
        "processed_summary_path",
        "processed_records_path",
        "interim_meta_path",
        "raw_data_dir",
        "output_dir",
    )
    @classmethod
    def _check_relative_paths(cls, value: str, info: Any) -> str:
        return _validate_relative_repo_path(value, info.field_name)

    @field_validator("manifest_filename")
    @classmethod
    def _check_manifest_name(cls, value: str) -> str:
        return _validate_plain_filename(value, "manifest_filename")


class EnabledModulesConfig(_StrictConfigModel):
    """Cờ bật/tắt 8 module phân tích độc lập trong pipeline."""

    corpus_stats: bool = True
    transcript_stats: bool = True
    token_analysis: bool = True
    audio_stats: bool = True
    dedup_audit: bool = True
    category_audit: bool = True
    asr_analysis: bool = True
    topic_discovery: bool = True

    def enabled_names(self) -> list[AnalysisModuleName]:
        """Trả về danh sách tên module đang bật theo thứ tự chuẩn."""
        return [
            name  # type: ignore[misc]
            for name in CANONICAL_ANALYSIS_MODULES
            if getattr(self, name)
        ]


class SamplingConfig(_StrictConfigModel):
    """Cấu hình rút mẫu phân tầng phục vụ rà soát thủ công cục bộ."""

    random_seed: int = Field(default=42, ge=0)
    manual_review_per_stratum: int = Field(default=15, ge=1)
    max_manual_review_excerpt_chars: int = Field(default=400, ge=50, le=5000)


class TokenizerSpecConfig(_StrictConfigModel):
    """Đặc tả một mô hình tokenizer hoặc bộ ước lượng độ dài token."""

    name: str
    mode: Literal["estimator", "exact"]
    checkpoint_id: str | None = None
    tokenizer_revision: str | None = None
    local_path: str | None = None
    multiplier: float | None = Field(default=None, gt=0.0)
    word_segmentation: Literal["none", "pyvi"] = "none"
    checkpoint_max_length: int = Field(..., ge=2)
    special_tokens: int = Field(default=2, ge=0)
    deployment_eval_cap: int | None = Field(default=None, ge=2)
    is_priority_model: bool = False
    enabled: bool = False
    expected_core_resource_sha256: str | None = None

    @field_validator("expected_core_resource_sha256")
    @classmethod
    def _check_expected_core_sha256(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_sha256_hex(value, "expected_core_resource_sha256")

    @field_validator(
        "checkpoint_max_length", "special_tokens", "deployment_eval_cap", mode="before"
    )
    @classmethod
    def _reject_bool_ints(cls, value: Any, info: Any) -> Any:
        if value is None:
            return None
        return _reject_bool_for_int(value, info.field_name)

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or "\x00" in value:
            raise ValueError("tokenizer name must be non-empty.")
        if _is_retired_xlmr_identifier(cleaned):
            raise ConfigMigrationError(
                "retired_model_xlm_roberta_base",
                "Tokenizer 'xlm_roberta_base' was retired in Step 05 v2; remove it from local/override config.",
            )
        return cleaned

    @field_validator("checkpoint_id", "tokenizer_revision", "local_path")
    @classmethod
    def _check_optional_strings(cls, value: str | None, info: Any) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned or "\x00" in value:
            raise ValueError(
                f"{info.field_name} must be non-empty when set and must not contain NUL bytes."
            )
        if info.field_name == "checkpoint_id" and _is_retired_xlmr_identifier(cleaned):
            raise ConfigMigrationError(
                "retired_model_xlm_roberta_base",
                "Checkpoint 'xlm-roberta-base' was retired in Step 05 v2; remove it from local/override config.",
            )
        if info.field_name == "tokenizer_revision":
            return validate_safe_revision(value, "tokenizer_revision")
        return cleaned

    @model_validator(mode="after")
    def _check_spec_bounds(self) -> Self:
        if self.mode == "estimator" and self.multiplier is None:
            raise ValueError(
                "multiplier is required when tokenizer mode is 'estimator'."
            )
        if self.checkpoint_max_length <= self.special_tokens:
            raise ValueError(
                f"Tokenizer {self.name!r}: checkpoint_max_length ({self.checkpoint_max_length}) "
                f"must be > special_tokens ({self.special_tokens})."
            )
        if self.deployment_eval_cap is not None:
            if self.deployment_eval_cap <= self.special_tokens:
                raise ValueError(
                    f"Tokenizer {self.name!r}: deployment_eval_cap ({self.deployment_eval_cap}) "
                    f"must be > special_tokens ({self.special_tokens})."
                )
            if self.deployment_eval_cap > self.checkpoint_max_length:
                raise ValueError(
                    f"Tokenizer {self.name!r}: deployment_eval_cap ({self.deployment_eval_cap}) "
                    f"cannot exceed checkpoint_max_length ({self.checkpoint_max_length})."
                )
        return self

    @property
    def effective_max_length(self) -> int:
        """Giới hạn tổng token thực tế dùng để chia chunk (`cap` nếu bật, ngược lại `checkpoint`)."""
        return (
            self.deployment_eval_cap
            if self.deployment_eval_cap is not None
            else self.checkpoint_max_length
        )


class TfidfTokenAnalysisConfig(_StrictConfigModel):
    """Cấu hình nhánh đếm unigram/bigram trước khi học từ vựng cho TF-IDF + Linear SVM."""

    enabled: bool = True
    profile: Literal["vi_unigram_bigram_v1"] = "vi_unigram_bigram_v1"


class Qwen3TokenAnalysisConfig(_StrictConfigModel):
    """Cấu hình nhánh đo ngân sách prompt đối chứng cho Qwen3-8B (tắt thinking)."""

    enabled: bool = False
    checkpoint_id: Literal["Qwen/Qwen3-8B"] = QWEN3_PRODUCTION_CHECKPOINT_ID
    tokenizer_revision: str | None = "main"
    local_path: str | None = None
    native_context: Literal[32768] = QWEN3_NATIVE_CONTEXT
    runtime_context: int | None = Field(default=None, ge=2, le=QWEN3_NATIVE_CONTEXT)
    reserved_output_tokens: int = Field(default=64, ge=1)
    prompt_profiles: list[Literal["zero_shot_proxy_v1", "few_shot_proxy_v1"]] = Field(
        default_factory=lambda: ["zero_shot_proxy_v1", "few_shot_proxy_v1"]
    )
    enable_thinking: Literal[False] = False

    @field_validator(
        "native_context",
        "runtime_context",
        "reserved_output_tokens",
        mode="before",
    )
    @classmethod
    def _reject_bool_ints(cls, value: Any, info: Any) -> Any:
        if value is None:
            return None
        return _reject_bool_for_int(value, info.field_name)

    @field_validator("tokenizer_revision", "local_path")
    @classmethod
    def _check_optional_strings(cls, value: str | None, info: Any) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned or "\x00" in value:
            raise ValueError(
                f"qwen3_8b.{info.field_name} must be non-empty when set and must not contain NUL bytes."
            )
        if info.field_name == "tokenizer_revision":
            return validate_safe_revision(value, "qwen3_8b.tokenizer_revision")
        return cleaned

    @field_validator("prompt_profiles")
    @classmethod
    def _check_prompt_profiles(
        cls, value: list[Literal["zero_shot_proxy_v1", "few_shot_proxy_v1"]]
    ) -> list[Literal["zero_shot_proxy_v1", "few_shot_proxy_v1"]]:
        if not value:
            raise ValueError(
                "token_analysis.qwen3_8b.prompt_profiles must not be empty."
            )
        if len(value) != len(set(value)):
            raise ValueError(
                "token_analysis.qwen3_8b.prompt_profiles must not contain duplicates."
            )
        return value

    @model_validator(mode="after")
    def _check_qwen_bounds(self) -> Self:
        if (
            self.runtime_context is not None
            and self.runtime_context > self.native_context
        ):
            raise ValueError(
                f"token_analysis.qwen3_8b.runtime_context ({self.runtime_context}) "
                f"cannot exceed native_context ({self.native_context})."
            )
        if self.reserved_output_tokens >= self.effective_context:
            raise ValueError(
                f"token_analysis.qwen3_8b.reserved_output_tokens ({self.reserved_output_tokens}) "
                f"must be strictly less than effective context ({self.effective_context})."
            )
        return self

    @property
    def effective_context(self) -> int:
        """Giới hạn ngữ cảnh hiệu lực của Qwen3-8B (`runtime_context` nếu đặt, ngược lại `native_context`)."""
        return (
            self.runtime_context
            if self.runtime_context is not None
            else self.native_context
        )


class TokenAnalysisConfig(_StrictConfigModel):
    """Cấu hình phân tích đầu vào 4 phương pháp (TF-IDF, encoders + estimator, Qwen3-8B)."""

    comparison_thresholds: list[int] = Field(
        default_factory=lambda: [256, 512, 1024, 2048, 4096]
    )
    overlap_tokens: int = Field(default=64, ge=0)
    allow_network_download: Literal[False] = False
    missing_tokenizer_policy: Literal["warn_and_skip_exact", "fail"] = (
        "warn_and_skip_exact"
    )
    expected_processed_records_sha256: str | None = None
    tfidf: TfidfTokenAnalysisConfig = Field(default_factory=TfidfTokenAnalysisConfig)
    qwen3_8b: Qwen3TokenAnalysisConfig = Field(default_factory=Qwen3TokenAnalysisConfig)
    models: list[TokenizerSpecConfig]

    @field_validator("expected_processed_records_sha256")
    @classmethod
    def _check_expected_records_sha256(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_sha256_hex(value, "expected_processed_records_sha256")

    @field_validator("overlap_tokens", mode="before")
    @classmethod
    def _reject_bool_overlap(cls, value: Any) -> Any:
        return _reject_bool_for_int(value, "overlap_tokens")

    @field_validator("comparison_thresholds", mode="before")
    @classmethod
    def _reject_bool_thresholds(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [
                _reject_bool_for_int(item, "comparison_thresholds") for item in value
            ]
        return value

    @field_validator("comparison_thresholds")
    @classmethod
    def _check_thresholds(cls, value: list[int]) -> list[int]:
        if not value:
            raise ValueError("comparison_thresholds must not be empty.")
        if any(item <= 0 for item in value):
            raise ValueError("comparison_thresholds values must all be > 0.")
        if len(value) != len(set(value)):
            raise ValueError("comparison_thresholds must not contain duplicate values.")
        return value

    @model_validator(mode="after")
    def _check_models_and_overlap(self) -> Self:
        if not self.models:
            raise ValueError("token_analysis.models must contain at least one model.")
        seen: set[str] = set()
        seen_priority_digests: dict[str, str] = {}
        for spec in self.models:
            if spec.name in seen:
                raise ValueError(
                    f"Duplicate tokenizer model name in token_analysis.models: {spec.name!r}"
                )
            seen.add(spec.name)
            budget = spec.effective_max_length - spec.special_tokens
            if self.overlap_tokens >= budget:
                raise ValueError(
                    f"token_analysis.overlap_tokens ({self.overlap_tokens}) must be < "
                    f"M - S ({budget}) for tokenizer {spec.name!r}."
                )
            if (
                spec.is_priority_model or spec.name in PRIORITY_ENCODER_CONTRACTS
            ) and spec.expected_core_resource_sha256 is not None:
                prev = seen_priority_digests.get(spec.expected_core_resource_sha256)
                if prev is not None:
                    raise ValueError(
                        f"Priority encoders {prev!r} and {spec.name!r} cannot share the same "
                        "expected_core_resource_sha256."
                    )
                seen_priority_digests[spec.expected_core_resource_sha256] = spec.name
        return self


class AudioAnalysisConfig(_StrictConfigModel):
    """Cấu hình đọc thời lượng âm thanh (`mutagen` chính + `ffprobe` dự phòng)."""

    use_mutagen: bool = True
    use_ffprobe_fallback: bool = True
    ffprobe_timeout_sec: float = Field(default=10.0, gt=0.0)
    min_valid_duration_sec: float = Field(default=1.0, gt=0.0)
    outlier_iqr_factor: float = Field(default=1.5, gt=0.0)


class DedupAuditConfig(_StrictConfigModel):
    """Cấu hình kiểm toán khử trùng lặp (Gate 2; ngưỡng gốc đọc từ Phase 02 summary)."""

    audit_all_multi_clusters: bool = True
    mandatory_cluster_min_size: int = Field(default=3, ge=2)
    review_lower_ratio: float = Field(default=0.75, gt=0.0, lt=1.0)
    inter_scan_mode: Literal["exact_full", "sampled"] = "exact_full"
    enable_indel_length_upper_bound: bool = True


class CategoryAuditConfig(_StrictConfigModel):
    """Cấu hình khảo sát `visible_cells` và kiểm toán danh mục cũ (Gate 1)."""

    probe_manifest_visible_cells: bool = True
    probe_sample_limit: int | None = Field(default=None, ge=1)
    imbalance_warn_ratio: float = Field(default=10.0, gt=1.0)


class AsrAnalysisConfig(_StrictConfigModel):
    """Cấu hình phân tích sai lệch cặp ASR vs. biên tập và template phát thanh."""

    cer_severity_bins: list[float] = Field(
        default_factory=lambda: [0.0, 0.02, 0.10, 0.25, 0.50]
    )
    extreme_length_ratio_min: float = Field(default=0.5, gt=0.0)
    extreme_length_ratio_max: float = Field(default=2.0, gt=0.0)
    template_min_doc_freq_ratio: float = Field(default=0.03, gt=0.0, le=1.0)
    template_edge_chars: int = Field(default=160, ge=20)

    @field_validator("cer_severity_bins")
    @classmethod
    def _check_cer_bins(cls, value: list[float]) -> list[float]:
        if len(value) < 2:
            raise ValueError(
                "asr_analysis.cer_severity_bins must contain at least 2 thresholds."
            )
        if value[0] != 0.0:
            raise ValueError("asr_analysis.cer_severity_bins must start at 0.0.")
        for left, right in itertools.pairwise(value):
            if left >= right:
                raise ValueError(
                    "asr_analysis.cer_severity_bins must be strictly increasing."
                )
        return value

    @model_validator(mode="after")
    def _check_length_ratio_bounds(self) -> Self:
        if self.extreme_length_ratio_min >= self.extreme_length_ratio_max:
            raise ValueError(
                "asr_analysis.extreme_length_ratio_min must be < extreme_length_ratio_max."
            )
        return self


class TopicDiscoveryConfig(_StrictConfigModel):
    """Cấu hình khám phá chủ đề không giám sát ở cấp đại diện cụm (Gate 4)."""

    text_preference: Literal["edited_first", "original_first"] = "edited_first"
    min_char_length: int = Field(default=50, ge=1)
    use_vietnamese_word_segmentation: bool = False
    tfidf_min_df: int = Field(default=5, ge=1)
    tfidf_max_df: float = Field(default=0.85, gt=0.0, le=1.0)
    tfidf_ngram_range: tuple[int, int] = (1, 2)
    tfidf_max_features: int = Field(default=10000, ge=10)
    k_values: list[int] = Field(default_factory=lambda: [6, 8, 10, 12, 14, 16])
    stability_seeds: list[int] = Field(default_factory=lambda: [42, 43, 44])
    stability_matching: Literal["hungarian"] = "hungarian"
    top_k_keywords: int = Field(default=15, ge=1)
    representatives_per_cluster: int = Field(default=5, ge=1)

    @field_validator("tfidf_ngram_range")
    @classmethod
    def _check_ngram_range(cls, value: tuple[int, int]) -> tuple[int, int]:
        low, high = value
        if low < 1 or high < low:
            raise ValueError("tfidf_ngram_range must satisfy 1 <= min_n <= max_n.")
        return value

    @field_validator("k_values")
    @classmethod
    def _check_k_values(cls, value: list[int]) -> list[int]:
        if not value:
            raise ValueError("topic_discovery.k_values must not be empty.")
        if any(k < 2 for k in value):
            raise ValueError("All topic_discovery.k_values must be >= 2.")
        if len(value) != len(set(value)):
            raise ValueError("topic_discovery.k_values must not contain duplicates.")
        return value

    @field_validator("stability_seeds")
    @classmethod
    def _check_stability_seeds(cls, value: list[int]) -> list[int]:
        if not value:
            raise ValueError("topic_discovery.stability_seeds must not be empty.")
        if any(seed < 0 for seed in value):
            raise ValueError("topic_discovery.stability_seeds must be non-negative.")
        return value


class VisualizationConfig(_StrictConfigModel):
    """Cấu hình xuất biểu đồ Matplotlib/Seaborn."""

    dpi: int = Field(default=300, ge=72, le=1200)
    figure_format: Literal["png"] = "png"
    font_family: str = "DejaVu Sans"

    @field_validator("font_family")
    @classmethod
    def _check_font(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or "\x00" in value:
            raise ValueError("visualization.font_family must not be empty.")
        return cleaned


class ReportingConfig(_StrictConfigModel):
    """Cấu hình xuất bảng CSV, JSON, Markdown và gói rà soát thủ công cục bộ."""

    export_csv_tables: bool = True
    export_markdown: bool = True
    export_json: bool = True
    export_manual_review_bundles: bool = True


class LoggingConfig(_StrictConfigModel):
    """Mức độ ghi log vận hành."""

    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class AnalysisConfig(_StrictConfigModel):
    """Mô hình cấu hình tổng thể đã kiểm định của Giai đoạn 03."""

    seed: int = Field(default=42, ge=0)
    paths: AnalysisPathsConfig = Field(default_factory=AnalysisPathsConfig)
    enabled_modules: EnabledModulesConfig = Field(default_factory=EnabledModulesConfig)
    sampling: SamplingConfig = Field(default_factory=SamplingConfig)
    token_analysis: TokenAnalysisConfig
    audio_analysis: AudioAnalysisConfig = Field(default_factory=AudioAnalysisConfig)
    dedup_audit: DedupAuditConfig = Field(default_factory=DedupAuditConfig)
    category_audit: CategoryAuditConfig = Field(default_factory=CategoryAuditConfig)
    asr_analysis: AsrAnalysisConfig = Field(default_factory=AsrAnalysisConfig)
    topic_discovery: TopicDiscoveryConfig = Field(default_factory=TopicDiscoveryConfig)
    visualization: VisualizationConfig = Field(default_factory=VisualizationConfig)
    reporting: ReportingConfig = Field(default_factory=ReportingConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)

    @model_validator(mode="after")
    def _validate_repo_path_safety(self, info: Any) -> Self:
        context = info.context or {}
        raw_root = context.get("repo_root", REPO_ROOT)
        resolved_root = _resolve_path(Path(raw_root))

        collector_root = _resolve_path(resolved_root / "vov_data_collector")
        data_root = _resolve_path(resolved_root / "data")
        raw_data_resolved = _resolve_path(resolved_root / self.paths.raw_data_dir)
        manifest_resolved = _resolve_path(
            raw_data_resolved / self.paths.manifest_filename
        )

        # Kiểm tra chặt cả anchor `artifacts` và `artifacts/reports` không bị chuyển hướng kể cả bên trong repo.
        expected_artifacts_root = resolved_root / "artifacts"
        resolved_artifacts = _resolve_path(expected_artifacts_root)
        if not _is_within_directory(
            resolved_artifacts, resolved_root
        ) or not _same_resolved_path(resolved_artifacts, expected_artifacts_root):
            raise ValueError(
                f"Artifacts anchor resolves to unexpected location: {resolved_artifacts}"
            )

        expected_reports_root = expected_artifacts_root / "reports"
        _validate_no_escaping_ancestors(expected_reports_root, resolved_root)
        resolved_reports_root = _resolve_path(expected_reports_root)
        if not _is_within_directory(resolved_reports_root, resolved_root):
            raise ValueError(
                f"Reports root escapes repository root: {resolved_reports_root}"
            )
        if not _same_resolved_path(resolved_reports_root, expected_reports_root):
            raise ValueError(
                f"Reports anchor redirects to unexpected location: {resolved_reports_root}"
            )

        output_candidate = resolved_root / self.paths.output_dir
        _validate_no_escaping_ancestors(output_candidate, resolved_root)
        output_resolved = _resolve_path(output_candidate)

        if _is_within_directory(output_resolved, collector_root):
            raise ValueError(
                f"paths.output_dir must never point inside vov_data_collector: {output_resolved}"
            )
        if _is_within_directory(output_resolved, data_root):
            raise ValueError(
                f"paths.output_dir must never point inside data/: {output_resolved}"
            )
        if _is_within_directory(
            output_resolved, raw_data_resolved
        ) or _same_resolved_path(output_resolved, manifest_resolved):
            raise ValueError(
                f"paths.output_dir must not overlap with raw_data_dir or manifest: {output_resolved}"
            )
        if not _is_within_directory(
            output_resolved, expected_reports_root
        ) or _same_resolved_path(output_resolved, expected_reports_root):
            raise ValueError(
                f"paths.output_dir must resolve to a subdirectory inside {expected_reports_root}, "
                f"got: {output_resolved}"
            )

        return self

    def resolve_repo_path(
        self, rel_path: str | Path, *, repo_root: Path | str | None = None
    ) -> Path:
        """Phân giải đường dẫn tương đối theo `repo_root` hiệu lực."""
        effective_root = (
            _resolve_path(Path(repo_root))
            if repo_root is not None
            else _resolve_path(REPO_ROOT)
        )
        return effective_root / rel_path

    def to_safe_snapshot(self) -> SafeAnalysisConfigSnapshot:
        """Tạo ảnh chụp cấu hình an toàn đầy đủ tham số phân tích/xuất bản.

        Loại bỏ khỏi snapshot: `paths.*`, `local_path` (giữ `has_local_path_configured`),
        và `logging.level`. Danh sách tokenizer được sắp xếp theo `name` để hash bất biến thứ tự khai báo.
        """
        sorted_models = sorted(self.token_analysis.models, key=lambda spec: spec.name)
        tfidf_cfg = self.token_analysis.tfidf
        tfidf_content_sha = _sha256_canonical_json(
            {
                "enabled": tfidf_cfg.enabled,
                "profile": tfidf_cfg.profile,
                "unicode_normalization": "NFC",
                "analyzer": "word",
                "lowercase": True,
                "strip_accents": None,
                "stop_words": None,
                "token_pattern": r"(?u)\b\w+\b",
                "ngram_range": [1, 2],
                "analyzer_spec_version": TFIDF_ANALYZER_SPEC_VERSION,
            }
        )
        qwen_cfg = self.token_analysis.qwen3_8b
        qwen_content_sha = _sha256_canonical_json(
            {
                "enabled": qwen_cfg.enabled,
                "checkpoint_id": qwen_cfg.checkpoint_id,
                "tokenizer_revision": qwen_cfg.tokenizer_revision,
                "has_local_path_configured": qwen_cfg.local_path is not None,
                "native_context": qwen_cfg.native_context,
                "runtime_context": qwen_cfg.runtime_context,
                "reserved_output_tokens": qwen_cfg.reserved_output_tokens,
                "prompt_profiles": list(qwen_cfg.prompt_profiles),
                "enable_thinking": qwen_cfg.enable_thinking,
                "prompt_spec_version": QWEN3_PROMPT_SPEC_VERSION,
                "system_prompt": QWEN3_SYSTEM_PROMPT_V1,
                "user_prefix": QWEN3_USER_PREFIX_V1,
                "few_shot_examples": [
                    list(pair) for pair in QWEN3_FEW_SHOT_EXAMPLES_V1
                ],
            }
        )
        return SafeAnalysisConfigSnapshot(
            seed=self.seed,
            random_seed=self.sampling.random_seed,
            manual_review_per_stratum=self.sampling.manual_review_per_stratum,
            max_manual_review_excerpt_chars=self.sampling.max_manual_review_excerpt_chars,
            enabled_modules=self.enabled_modules.enabled_names(),
            comparison_thresholds=list(self.token_analysis.comparison_thresholds),
            overlap_tokens=self.token_analysis.overlap_tokens,
            allow_network_download=self.token_analysis.allow_network_download,
            missing_tokenizer_policy=self.token_analysis.missing_tokenizer_policy,
            expected_processed_records_sha256=self.token_analysis.expected_processed_records_sha256,
            tfidf_token_analysis=SafeTfidfConfigSnapshot(
                enabled=tfidf_cfg.enabled,
                profile=tfidf_cfg.profile,
                unicode_normalization="NFC",
                analyzer_spec_version=TFIDF_ANALYZER_SPEC_VERSION,
                config_content_sha256=tfidf_content_sha,
            ),
            qwen3_8b_token_analysis=SafeQwen3ConfigSnapshot(
                enabled=qwen_cfg.enabled,
                checkpoint_id=qwen_cfg.checkpoint_id,
                tokenizer_revision=qwen_cfg.tokenizer_revision,
                has_local_path_configured=qwen_cfg.local_path is not None,
                native_context=qwen_cfg.native_context,
                runtime_context=qwen_cfg.runtime_context,
                reserved_output_tokens=qwen_cfg.reserved_output_tokens,
                prompt_profiles=list(qwen_cfg.prompt_profiles),
                enable_thinking=qwen_cfg.enable_thinking,
                prompt_spec_version=QWEN3_PROMPT_SPEC_VERSION,
                config_content_sha256=qwen_content_sha,
            ),
            tokenizers=[
                SafeTokenizerSnapshot(
                    name=spec.name,
                    mode=spec.mode,
                    checkpoint_id=spec.checkpoint_id,
                    tokenizer_revision=spec.tokenizer_revision,
                    multiplier=spec.multiplier,
                    word_segmentation=spec.word_segmentation,
                    checkpoint_max_length=spec.checkpoint_max_length,
                    special_tokens=spec.special_tokens,
                    deployment_eval_cap=spec.deployment_eval_cap,
                    is_priority_model=spec.is_priority_model,
                    enabled=spec.enabled,
                    has_local_path_configured=spec.local_path is not None,
                    expected_core_resource_sha256=spec.expected_core_resource_sha256,
                )
                for spec in sorted_models
            ],
            use_mutagen=self.audio_analysis.use_mutagen,
            use_ffprobe_fallback=self.audio_analysis.use_ffprobe_fallback,
            ffprobe_timeout_sec=self.audio_analysis.ffprobe_timeout_sec,
            min_valid_duration_sec=self.audio_analysis.min_valid_duration_sec,
            outlier_iqr_factor=self.audio_analysis.outlier_iqr_factor,
            audit_all_multi_clusters=self.dedup_audit.audit_all_multi_clusters,
            mandatory_cluster_min_size=self.dedup_audit.mandatory_cluster_min_size,
            review_lower_ratio=self.dedup_audit.review_lower_ratio,
            inter_scan_mode=self.dedup_audit.inter_scan_mode,
            enable_indel_length_upper_bound=self.dedup_audit.enable_indel_length_upper_bound,
            probe_manifest_visible_cells=self.category_audit.probe_manifest_visible_cells,
            probe_sample_limit=self.category_audit.probe_sample_limit,
            imbalance_warn_ratio=self.category_audit.imbalance_warn_ratio,
            cer_severity_bins=list(self.asr_analysis.cer_severity_bins),
            extreme_length_ratio_min=self.asr_analysis.extreme_length_ratio_min,
            extreme_length_ratio_max=self.asr_analysis.extreme_length_ratio_max,
            template_min_doc_freq_ratio=self.asr_analysis.template_min_doc_freq_ratio,
            template_edge_chars=self.asr_analysis.template_edge_chars,
            text_preference=self.topic_discovery.text_preference,
            min_char_length=self.topic_discovery.min_char_length,
            use_vietnamese_word_segmentation=self.topic_discovery.use_vietnamese_word_segmentation,
            tfidf_min_df=self.topic_discovery.tfidf_min_df,
            tfidf_max_df=self.topic_discovery.tfidf_max_df,
            tfidf_ngram_range=self.topic_discovery.tfidf_ngram_range,
            tfidf_max_features=self.topic_discovery.tfidf_max_features,
            k_values=list(self.topic_discovery.k_values),
            stability_seeds=list(self.topic_discovery.stability_seeds),
            stability_matching=self.topic_discovery.stability_matching,
            top_k_keywords=self.topic_discovery.top_k_keywords,
            representatives_per_cluster=self.topic_discovery.representatives_per_cluster,
            visualization_dpi=self.visualization.dpi,
            visualization_figure_format=self.visualization.figure_format,
            visualization_font_family=self.visualization.font_family,
            export_csv_tables=self.reporting.export_csv_tables,
            export_markdown=self.reporting.export_markdown,
            export_json=self.reporting.export_json,
            export_manual_review_bundles=self.reporting.export_manual_review_bundles,
        )

    def config_snapshot_sha256(self) -> str:
        """Tính SHA-256 tất định cho `SafeAnalysisConfigSnapshot` qua hàm chuẩn hóa duy nhất."""
        return compute_config_snapshot_sha256(self.to_safe_snapshot())


def _read_yaml_mapping(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Configuration file not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise TypeError(
            f"Configuration file must define a YAML mapping at root: {path}"
        )
    return raw


def _index_tokenizer_models(
    items: list[Any], *, layer_label: str
) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for entry in items:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise TypeError(
                f"Each entry in token_analysis.models ({layer_label}) must be a mapping with string 'name'."
            )
        model_name = entry["name"].strip()
        if not model_name:
            raise ValueError(
                f"Tokenizer entry in token_analysis.models ({layer_label}) must have a non-empty 'name'."
            )
        if _is_retired_xlmr_identifier(model_name):
            raise ConfigMigrationError(
                "retired_model_xlm_roberta_base",
                f"Tokenizer 'xlm_roberta_base' in token_analysis.models ({layer_label}) "
                "was retired in Step 05 v2; remove it from your configuration.",
            )
        raw_ckpt = entry.get("checkpoint_id")
        if isinstance(raw_ckpt, str) and _is_retired_xlmr_identifier(raw_ckpt):
            raise ConfigMigrationError(
                "retired_model_xlm_roberta_base",
                f"Checkpoint 'xlm-roberta-base' in token_analysis.models ({layer_label}) "
                "was retired in Step 05 v2; remove it from your configuration.",
            )
        if model_name in indexed:
            raise ValueError(
                f"Duplicate tokenizer model name {model_name!r} within token_analysis.models ({layer_label})."
            )
        indexed[model_name] = deepcopy(entry)
    return indexed


def _merge_tokenizer_models(base_list: Any, override_list: Any) -> list[dict[str, Any]]:
    if not isinstance(base_list, list) or not isinstance(override_list, list):
        raise TypeError("token_analysis.models must be a list of model mappings.")
    base_indexed = _index_tokenizer_models(base_list, layer_label="base")
    override_indexed = _index_tokenizer_models(override_list, layer_label="override")

    merged_list: list[dict[str, Any]] = []
    for model_name, base_entry in base_indexed.items():
        if model_name in override_indexed:
            merged_list.append(
                deep_merge_analysis_dicts(base_entry, override_indexed[model_name])
            )
        else:
            merged_list.append(base_entry)

    for model_name, extra_entry in override_indexed.items():
        if model_name not in base_indexed:
            merged_list.append(extra_entry)
    return merged_list


def deep_merge_analysis_dicts(
    base: dict[str, Any],
    override: dict[str, Any],
    *,
    _path_prefix: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Trộn đệ quy cấu hình theo quy tắc `override` thắng; trộn `token_analysis.models` theo `name`."""
    merged = deepcopy(base)
    for key, value in override.items():
        current_path = (*_path_prefix, key)
        if (
            current_path == ("token_analysis", "models")
            and key in merged
            and isinstance(merged.get(key), list)
            and isinstance(value, list)
        ):
            merged[key] = _merge_tokenizer_models(merged[key], value)
        elif isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge_analysis_dicts(
                merged[key], value, _path_prefix=current_path
            )
        else:
            merged[key] = deepcopy(value)
    return merged


def _resolve_config_input_path(path: Path | str, effective_root: Path) -> Path:
    candidate = Path(path)
    if candidate.is_absolute():
        return candidate
    return effective_root / candidate


def load_analysis_config(
    config_path: Path | str = DEFAULT_ANALYSIS_CONFIG_PATH,
    local_config_path: Path | str | None = None,
    cli_overrides: dict[str, Any] | None = None,
    *,
    auto_discover_local: bool = False,
    repo_root: Path | str | None = None,
) -> AnalysisConfig:
    """Nạp và kiểm định cấu hình Giai đoạn 03 theo ưu tiên `CLI > local YAML > example YAML`."""
    effective_root = (
        Path(repo_root).resolve(strict=False)
        if repo_root is not None
        else REPO_ROOT.resolve(strict=False)
    )
    base_path = _resolve_config_input_path(config_path, effective_root)
    merged = _read_yaml_mapping(base_path)

    # Kiểm tra trùng `name` ngay tại tầng YAML gốc nếu có `token_analysis.models`.
    if isinstance(merged.get("token_analysis"), dict) and isinstance(
        merged["token_analysis"].get("models"), list
    ):
        _index_tokenizer_models(merged["token_analysis"]["models"], layer_label="base")

    resolved_local: Path | None = None
    if local_config_path is not None:
        resolved_local = _resolve_config_input_path(local_config_path, effective_root)
        if not resolved_local.is_file():
            raise FileNotFoundError(
                f"Local configuration file not found: {resolved_local}"
            )
    elif auto_discover_local:
        candidate = base_path.parent / DEFAULT_LOCAL_ANALYSIS_CONFIG_FILENAME
        if candidate.is_file():
            resolved_local = candidate

    if resolved_local is not None:
        local_mapping = _read_yaml_mapping(resolved_local)
        merged = deep_merge_analysis_dicts(merged, local_mapping)

    if cli_overrides:
        merged = deep_merge_analysis_dicts(merged, cli_overrides)

    raw_ta = merged.get("token_analysis")
    if isinstance(raw_ta, dict):
        raw_models = raw_ta.get("models")
        if isinstance(raw_models, list):
            _index_tokenizer_models(raw_models, layer_label="merged")
        raw_qwen = raw_ta.get("qwen3_8b")
        if isinstance(raw_qwen, dict) and _is_retired_xlmr_identifier(
            raw_qwen.get("checkpoint_id")
        ):
            raise ConfigMigrationError(
                "retired_model_xlm_roberta_base",
                "Checkpoint 'xlm-roberta-base' in token_analysis.qwen3_8b "
                "was retired in Step 05 v2; remove it from your configuration.",
            )

    return AnalysisConfig.model_validate(merged, context={"repo_root": effective_root})
