"""Bộ điều phối DAG thực thi cho Giai đoạn 03 (`vov_data_analysis`).

Nhiệm vụ của file này (Step 02 Foundation + Steps 03–08: đủ 7/7 module hoạt động `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis`, `topic_discovery`):
- Phân tách rõ 7 module phân tích thuộc phạm vi (`ACTIVE_ANALYSIS_MODULES`) với
  1 module đã loại khỏi phạm vi nghiên cứu (`EXCLUDED_SCOPE_MODULES = ("category_audit",)`),
  trong khi vẫn phát hành đủ 8 `ModuleExecutionRecord` chuẩn hóa theo Step 01.
- Đăng ký đầy đủ 7/7 module phân tích thực đã triển khai (`corpus_stats`, `transcript_stats`,
  `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis`, `topic_discovery`) vào
  `_build_module_registry()` theo đúng thứ tự `ACTIVE_ANALYSIS_MODULES`.
- Xác thực lựa chọn `--modules` và đường dẫn đích `partial` hoàn toàn **trước I/O**,
  chặn triệt để `category_audit`, tên lạ, trùng tên, danh sách rỗng hoặc module chưa nối.
- Khóa bất biến cấu hình hiệu lực (`effective_config`), `SafeAnalysisConfigSnapshot`,
  `config_snapshot_sha256`, `seed` và `output_dir` trước khi gọi runner; cấp bản sao sâu
  độc lập (`model_copy(deep=True)`) cho từng runner để ngăn đột biến chéo sang caller,
  runner sau hay metadata công bố.
- Áp dụng hợp đồng kiểm soát kiểu container ở biên runner, gắn kết `PublicTableSchema`
  tại từng runner trước khi gộp, và chặn giá trị nguồn bị cấm (`local_key`, `record_id`,
  `title`, `original_text`, `edited_text`) trước khi chuyển sang `report.py`; không nuốt
  `KeyboardInterrupt` và không phản hồi nguyên văn dữ liệu nhạy cảm vào thông báo lỗi.
"""

from __future__ import annotations

import functools
import hashlib
import importlib
import json
import math
import shutil
import subprocess
import time
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal, Protocol

import numpy as np
import pandas as pd
from pydantic import ValidationError
from rapidfuzz import fuzz

from vov_data_analysis.asr_analysis import (
    ALLOWED_ASR_ANALYSIS_ERROR_CODES,
    ASR_MANUAL_REVIEW_COLUMNS,
    ASR_MANUAL_REVIEW_TABLE_NAME,
    AsrAnalysisError,
    analyze_asr_and_transcript_quality,
    build_aligned_excerpts,
    classify_cer_stratum,
    extract_paired_metric_vectors,
    select_manual_review_samples,
    validate_cer_severity_bins,
)
from vov_data_analysis.audio_stats import (
    ALLOWED_AUDIO_STATS_ERROR_CODES,
    AudioStatsError,
    _check_audio_eligibility,
    _compute_mutagen_runtime_version,
    _resolve_safe_raw_data_dir,
    _validate_and_resolve_audio_path,
    analyze_audio_stats,
)
from vov_data_analysis.config import REPO_ROOT, AnalysisConfig
from vov_data_analysis.corpus_stats import (
    ALL_QUALITY_FLAGS,
    ALLOWED_CORPUS_STATS_ERROR_CODES,
    CorpusStatsError,
    analyze_corpus_stats,
)
from vov_data_analysis.dedup_audit import (
    CLUSTER_AUDIT_COLUMNS,
    INTERCLUSTER_SUMMARY_COLUMNS,
    DedupAuditError,
    _jaccard_from_sets,
    audit_deduplication,
    build_dedup_intercluster_summary_df,
)
from vov_data_analysis.loader import LoadedCorpus, load_verified_corpus
from vov_data_analysis.report import (
    EXCLUDED_SCOPE_REASON,
    FIGURES_DIRNAME,
    MANIFEST_FILENAME,
    MANUAL_REVIEW_DIRNAME,
    REPORT_MARKDOWN_FILENAME,
    TABLES_DIRNAME,
    PublicTableSchema,
    ReportExportError,
    _check_reuse_layers_2_to_4,
    _load_and_verify_manifest_bundle_snapshot,
    _read_public_csv_for_verification,
    _verify_snapshot_forbidden_values_in_memory,
    build_eda_markdown_report,
    can_reuse_artifacts,
    get_canonical_public_table_schema,
    infer_figure_skip_reasons_from_summary,
    normalize_and_bind_table_schemas,
    publish_eda_outputs,
    publish_partial_outputs,
    validate_diagnostic_code,
    validate_full_output_dir,
    validate_partial_output_dir,
    validate_report_only_dirs,
    validate_resource_key,
    validate_source_artifacts_dir,
    validate_table_name,
)
from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    EDA_PIPELINE_VERSION,
    EDA_SCHEMA_VERSION,
    AnalysisModuleName,
    AsrAnalysisResult,
    AudioStatsResult,
    CorpusStatsResult,
    DedupAuditResult,
    EdaOutputManifest,
    EdaSummaryReport,
    ModuleExecutionRecord,
    ModuleRunState,
    ReviewStatus,
    RunMetadata,
    TechnicalStatus,
    TokenAnalysisResult,
    TopicDiscoveryResult,
    TranscriptStatsResult,
    _is_within_directory,
    _validate_clean_non_empty_text,
    _validate_sha256_hex,
    compute_config_snapshot_sha256,
)
from vov_data_analysis.token_analysis import (
    ALLOWED_TOKEN_ANALYSIS_ERROR_CODES,
    PRIORITY_ENCODER_CONTRACTS,
    HuggingFaceExactTokenCounter,
    TokenAnalysisContractError,
    TokenizerUnavailableError,
    _ensure_no_escaping_relative_ancestors,
    _get_installed_pkg_version,
    _load_qwen_offline_tokenizer,
    analyze_token_lengths,
    compute_core_tokenizer_resource_digest,
    compute_local_tokenizer_fingerprint,
    compute_qwen_resource_fingerprint,
    compute_tfidf_resource_fingerprint,
    resolve_safe_local_tokenizer_dir,
)
from vov_data_analysis.topic_discovery import (
    ALLOWED_TOPIC_DISCOVERY_ERROR_CODES,
    TOPIC_MANUAL_REVIEW_TABLE_NAME,
    TOPIC_REPRESENTATIVES_COLUMNS,
    TopicDiscoveryError,
    TopicResourceSnapshot,
    _compute_topic_output_evidence_digests,
    build_topic_representative_excerpt,
    compute_topic_resource_fingerprints,
    is_valid_tfidf_keyword,
    load_topic_resources,
    run_topic_discovery,
    select_cluster_representatives,
)
from vov_data_analysis.transcript_stats import (
    ALLOWED_TRANSCRIPT_STATS_ERROR_CODES,
    TranscriptStatsError,
    analyze_transcript_lengths,
    build_transcript_slices,
    is_variant_usable,
)
from vov_data_analysis.visualization import (
    CANONICAL_FIGURE_SPECS,
    GeneratedFigure,
    render_all_figures,
)
from vov_data_preprocessing.deduplicator import make_shingles
from vov_data_preprocessing.normalizer import (
    normalize_for_exact_match,
    normalize_for_near_match,
)

ACTIVE_ANALYSIS_MODULES: tuple[AnalysisModuleName, ...] = (
    "corpus_stats",
    "transcript_stats",
    "token_analysis",
    "audio_stats",
    "dedup_audit",
    "asr_analysis",
    "topic_discovery",
)
EXCLUDED_SCOPE_MODULES: tuple[AnalysisModuleName, ...] = ("category_audit",)

ActiveModuleResultModel = (
    CorpusStatsResult
    | TranscriptStatsResult
    | TokenAnalysisResult
    | AudioStatsResult
    | DedupAuditResult
    | AsrAnalysisResult
    | TopicDiscoveryResult
)

MODULE_RESULT_MODEL_MAP: dict[str, type[ActiveModuleResultModel]] = {
    "corpus_stats": CorpusStatsResult,
    "transcript_stats": TranscriptStatsResult,
    "token_analysis": TokenAnalysisResult,
    "audio_stats": AudioStatsResult,
    "dedup_audit": DedupAuditResult,
    "asr_analysis": AsrAnalysisResult,
    "topic_discovery": TopicDiscoveryResult,
}


class PipelineSelectionError(ValueError):
    """Lỗi lựa chọn module, chế độ chạy hoặc cấu hình đích trước khi I/O (CLI mã 2)."""

    def __init__(self, error_code: str, message: str, *, exit_code: int = 2) -> None:
        self.error_code = error_code
        self.message = message
        self.exit_code = exit_code
        super().__init__(f"[{error_code}] {message}")


class PipelineExecutionError(RuntimeError):
    """Lỗi thực thi hoặc vi phạm hợp đồng đầu ra của runner phân tích (CLI mã 1)."""

    def __init__(self, error_code: str, message: str, *, exit_code: int = 1) -> None:
        self.error_code = error_code
        self.message = message
        self.exit_code = exit_code
        super().__init__(f"[{error_code}] {message}")


@dataclass(frozen=True)
class ModuleRunOutput:
    """Hợp đồng đầu ra chuẩn cho mỗi module phân tích khi được nối vào `pipeline.py`."""

    result: ActiveModuleResultModel | None
    status: Literal[ModuleRunState.COMPLETED, ModuleRunState.SKIPPED] = (
        ModuleRunState.COMPLETED
    )
    reason: str | None = None
    tables: Mapping[str, pd.DataFrame] = field(default_factory=dict)
    manual_review_tables: Mapping[str, pd.DataFrame] = field(default_factory=dict)
    resource_fingerprints: Mapping[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    public_table_schemas: Mapping[str, PublicTableSchema] = field(default_factory=dict)
    _internal_evidence: tuple[str, str, str] | None = field(
        default=None, repr=False, compare=False
    )


class ModuleRunner(Protocol):
    """Giao diện gọi chuẩn cho mọi module phân tích trong `ACTIVE_ANALYSIS_MODULES`."""

    def __call__(
        self, corpus: LoadedCorpus, config: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput: ...


@dataclass(frozen=True)
class DryRunPlan:
    """Kế hoạch kiểm định cho chế độ `--dry-run` (không chạy runner, không ghi đĩa)."""

    record_count: int
    cluster_count: int
    phase02_schema_version: str
    is_trial_input: bool
    registered_modules: tuple[str, ...]
    planned_modules: tuple[str, ...]
    excluded_modules: tuple[str, ...]
    output_dir: str


@dataclass(frozen=True)
class EdaPipelineRunResult:
    """Kết quả trả về từ `run_eda_pipeline` cho 4 chế độ `dry_run`, `partial`, `full`, `report_only`."""

    mode: Literal["dry_run", "partial", "full", "report_only"]
    technical_status: TechnicalStatus | None
    review_status: ReviewStatus | None
    run_id: str | None
    executed_modules: tuple[str, ...]
    skipped_modules: tuple[str, ...]
    not_run_modules: tuple[str, ...]
    output_dir: Path | None = None
    summary: EdaSummaryReport | None = None
    run_metadata: RunMetadata | None = None
    manifest: EdaOutputManifest | None = None
    dry_run_plan: DryRunPlan | None = None
    figures: tuple[GeneratedFigure, ...] = ()


_DEDUP_MULTI_CLUSTERS_SCHEMA = PublicTableSchema(
    expected_columns=CLUSTER_AUDIT_COLUMNS,
    column_kinds={
        "duplicate_cluster_id": "code",
        "duplicate_match_type": "code",
        "cluster_size": "int",
        "distinct_variant_count": "int",
        "pair_count": "int",
        "min_indel_ratio": "float",
        "mean_indel_ratio": "float",
        "max_indel_ratio": "float",
        "direct_edge_count": "int",
        "direct_edge_density": "float",
        "valid_jaccard_pair_count": "int",
        "min_exact_shingle_jaccard": "float",
        "mean_exact_shingle_jaccard": "float",
        "chaining_suspected": "bool",
        "is_mandatory_review": "bool",
    },
    allowed_values={
        "duplicate_match_type": frozenset({"exact", "near"}),
    },
)

_DEDUP_INTERCLUSTER_SUMMARY_SCHEMA = PublicTableSchema(
    expected_columns=INTERCLUSTER_SUMMARY_COLUMNS,
    column_kinds={
        "tau_verify_from_phase02": "float",
        "lsh_threshold_from_phase02": "float",
        "review_lower_bound": "float",
        "shingle_size": "int",
        "strip_punctuation_for_near_dedup": "bool",
        "inter_scan_mode": "code",
        "indel_length_upper_bound_enabled": "bool",
        "total_records_input": "int",
        "source_original_count": "int",
        "source_edited_count": "int",
        "source_none_count": "int",
        "excluded_empty_exact_count": "int",
        "empty_near_text_variant_count": "int",
        "empty_shingle_variant_count": "int",
        "total_multi_clusters": "int",
        "total_intra_cluster_pairs": "int",
        "chaining_suspected_cluster_count": "int",
        "mandatory_review_cluster_count": "int",
        "intercluster_variant_count": "int",
        "intercluster_cluster_count": "int",
        "theoretical_inter_pairs": "int",
        "scanned_inter_pairs": "int",
        "unscanned_inter_pairs": "int",
        "indel_pruned_pairs": "int",
        "computed_inter_pairs": "int",
        "inter_coverage_ratio": "float",
        "computed_inter_ratio": "float",
        "lower_band_pair_count": "int",
        "suspected_missed_pair_count": "int",
        "jaccard_measured_inter_pairs": "int",
        "sampled_pair_budget": "int",
        "sampling_seed": "int",
        "eligible_missed_review_count": "int",
        "selected_missed_review_count": "int",
        "unreviewed_missed_count": "int",
        "eligible_lower_band_review_count": "int",
        "selected_lower_band_review_count": "int",
        "unreviewed_lower_band_count": "int",
    },
    allowed_values={
        "inter_scan_mode": frozenset({"exact_full", "sampled"}),
    },
)

_ALLOWED_DEDUP_AUDIT_ERROR_CODES: frozenset[str] = frozenset(
    {
        "audit_all_multi_clusters_required",
        "cluster_match_type_inconsistent",
        "cluster_size_mismatch",
        "duplicate_record_identity",
        "empty_processed_corpus",
        "exact_text_hash_mismatch",
        "invalid_analysis_config",
        "invalid_corpus_container",
        "invalid_dedup_source_variant",
        "invalid_dedup_thresholds",
        "invalid_mandatory_cluster_min_size",
        "invalid_multi_cluster_member",
        "invalid_none_variant_contract",
        "invalid_processed_record",
        "missing_dedup_source_text",
        "missing_exact_text_hash",
        "record_id_mismatch",
        "summary_dedup_mismatch",
        "summary_record_count_mismatch",
    }
)


def _require_canonical_public_schema(table_name: str) -> PublicTableSchema:
    schema = get_canonical_public_table_schema(table_name)
    if schema is None:
        raise PipelineExecutionError(
            "invalid_table_schema",
            f"Canonical public table schema is missing for {table_name!r}.",
        )
    return schema


def _resolve_runner_relative_tokenizer_paths(
    runner_config: AnalysisConfig, effective_root: Path
) -> None:
    """Phân giải đường dẫn tương đối `local_path` theo `effective_root` trên bản sao config runner."""

    def _resolve_rel(raw: str | None) -> str | None:
        if raw is None:
            return None
        cleaned = raw.strip()
        if not cleaned or "\x00" in cleaned:
            return raw
        p = Path(cleaned)
        if p.is_absolute():
            return cleaned
        norm = cleaned.replace("\\", "/")
        if ".." in PurePosixPath(norm).parts or ".." in PureWindowsPath(cleaned).parts:
            return raw
        candidate = effective_root / p
        _ensure_no_escaping_relative_ancestors(candidate, effective_root)
        resolved = candidate.resolve(strict=False)
        if not _is_within_directory(resolved, effective_root):
            return raw
        return str(candidate)

    for spec in runner_config.token_analysis.models:
        if spec.local_path is not None:
            spec.local_path = _resolve_rel(spec.local_path)
    if runner_config.token_analysis.qwen3_8b.local_path is not None:
        runner_config.token_analysis.qwen3_8b.local_path = _resolve_rel(
            runner_config.token_analysis.qwen3_8b.local_path
        )


def _run_corpus_stats_module(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    df: pd.DataFrame,
) -> ModuleRunOutput:
    """Adapter nối `corpus_stats.analyze_corpus_stats()` vào `pipeline.py` (gọi 1 lần)."""
    _ = df
    stats_output = analyze_corpus_stats(corpus, config)
    return ModuleRunOutput(
        result=stats_output.result,
        status=ModuleRunState.COMPLETED,
        tables={
            "corpus_modality_matrix": stats_output.modality_matrix_df,
            "corpus_usability_matrix": stats_output.usability_matrix_df,
            "quality_flags": stats_output.quality_flag_cooccurrence_df,
            "eligibility": stats_output.eligibility_df,
        },
        manual_review_tables=stats_output.manual_review_tables,
        public_table_schemas={
            "corpus_modality_matrix": _require_canonical_public_schema(
                "corpus_modality_matrix"
            ),
            "corpus_usability_matrix": _require_canonical_public_schema(
                "corpus_usability_matrix"
            ),
            "quality_flags": _require_canonical_public_schema("quality_flags"),
            "eligibility": _require_canonical_public_schema("eligibility"),
        },
    )


def _run_transcript_stats_module(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    df: pd.DataFrame,
) -> ModuleRunOutput:
    """Adapter nối `transcript_stats.analyze_transcript_lengths()` vào `pipeline.py`."""
    _ = df
    ts_output = analyze_transcript_lengths(corpus, config)
    return ModuleRunOutput(
        result=ts_output.result,
        status=ModuleRunState.COMPLETED,
        tables={"transcript_lengths": ts_output.transcript_lengths_df},
        warnings=ts_output.warnings,
        public_table_schemas={
            "transcript_lengths": _require_canonical_public_schema("transcript_lengths")
        },
    )


def _run_token_analysis_module(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    df: pd.DataFrame,
) -> ModuleRunOutput:
    """Adapter nối `token_analysis.analyze_token_lengths()` vào `pipeline.py`."""
    _ = df
    tok_output = analyze_token_lengths(corpus, config)
    tables: dict[str, pd.DataFrame] = {}
    schemas_map: dict[str, PublicTableSchema] = {}
    for table_name, table_df in (
        ("token_lengths", tok_output.token_lengths_df),
        ("token_overflow", tok_output.token_overflow_df),
        ("tfidf_ngrams", tok_output.tfidf_ngrams_df),
        ("qwen_prompt_budget", tok_output.qwen_prompt_budget_df),
    ):
        if len(table_df) > 0:
            tables[table_name] = table_df
            schemas_map[table_name] = _require_canonical_public_schema(table_name)

    if not tok_output.has_any_valid_measurement:
        return ModuleRunOutput(
            result=tok_output.result,
            status=ModuleRunState.SKIPPED,
            reason=tok_output.module_skip_reason
            or "no_token_analysis_branch_completed",
            tables={},
            resource_fingerprints={},
            warnings=tok_output.warnings,
            public_table_schemas={},
        )

    return ModuleRunOutput(
        result=tok_output.result,
        status=ModuleRunState.COMPLETED,
        tables=tables,
        resource_fingerprints=tok_output.resource_fingerprints,
        warnings=tok_output.warnings,
        public_table_schemas=schemas_map,
    )


def _run_audio_stats_module(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    df: pd.DataFrame,
    *,
    repo_root: Path | str | None = None,
) -> ModuleRunOutput:
    """Adapter nối `audio_stats.analyze_audio_stats()` vào `pipeline.py`."""
    _ = df
    audio_output = analyze_audio_stats(corpus, config, repo_root=repo_root)
    if not audio_output.has_any_usable_backend:
        return ModuleRunOutput(
            result=None,
            status=ModuleRunState.SKIPPED,
            reason=audio_output.module_skip_reason or "no_audio_backend_available",
            tables={},
            resource_fingerprints={},
            warnings=audio_output.warnings,
            public_table_schemas={},
        )
    return ModuleRunOutput(
        result=audio_output.result,
        status=ModuleRunState.COMPLETED,
        tables={
            "audio_summary": audio_output.audio_summary_df,
            "audio_correlations": audio_output.audio_correlations_df,
        },
        resource_fingerprints=audio_output.resource_fingerprints,
        warnings=audio_output.warnings,
        public_table_schemas={
            "audio_summary": _require_canonical_public_schema("audio_summary"),
            "audio_correlations": _require_canonical_public_schema(
                "audio_correlations"
            ),
        },
    )


def _run_dedup_audit_module(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    df: pd.DataFrame,
) -> ModuleRunOutput:
    """Adapter nối `dedup_audit.audit_deduplication()` vào `pipeline.py` (gọi 1 lần)."""
    _ = df
    audit_output = audit_deduplication(corpus, config)

    summary_df = build_dedup_intercluster_summary_df(audit_output, corpus, config)
    warnings: tuple[str, ...] = (
        ("inter_scan_sampled_do_not_extrapolate",)
        if audit_output.result.inter_scan_mode == "sampled"
        else ()
    )
    return ModuleRunOutput(
        result=audit_output.result,
        status=ModuleRunState.COMPLETED,
        tables={
            "dedup_multi_clusters": audit_output.cluster_audit_df,
            "dedup_intercluster_summary": summary_df,
        },
        manual_review_tables=audit_output.manual_review_tables,
        warnings=warnings,
        public_table_schemas={
            "dedup_multi_clusters": _DEDUP_MULTI_CLUSTERS_SCHEMA,
            "dedup_intercluster_summary": _DEDUP_INTERCLUSTER_SUMMARY_SCHEMA,
        },
    )


def _run_asr_analysis_module(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    df: pd.DataFrame,
) -> ModuleRunOutput:
    """Adapter nối `asr_analysis.analyze_asr_and_transcript_quality()` vào `pipeline.py` (gọi 1 lần)."""
    _ = df
    asr_output = analyze_asr_and_transcript_quality(corpus, config)
    return ModuleRunOutput(
        result=asr_output.result,
        status=ModuleRunState.COMPLETED,
        tables={
            "asr_divergence_summary": asr_output.divergence_summary_df,
            "asr_template_patterns": asr_output.template_patterns_df,
        },
        manual_review_tables=asr_output.manual_review_tables,
        public_table_schemas={
            "asr_divergence_summary": _require_canonical_public_schema(
                "asr_divergence_summary"
            ),
            "asr_template_patterns": _require_canonical_public_schema(
                "asr_template_patterns"
            ),
        },
    )


def _run_topic_discovery_module(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    df: pd.DataFrame,
    *,
    repo_root: Path | str | None = None,
    stopwords_file: Path | str | None = None,
    templates_file: Path | str | None = None,
    resources: TopicResourceSnapshot | None = None,
) -> ModuleRunOutput:
    """Adapter nối `topic_discovery.run_topic_discovery()` vào `pipeline.py` (gọi 1 lần)."""
    _ = df
    topic_output = run_topic_discovery(
        corpus,
        config,
        stopwords_file=stopwords_file,
        templates_file=templates_file,
        repo_root=repo_root,
        resources=resources,
    )
    return ModuleRunOutput(
        result=topic_output.result,
        status=ModuleRunState.COMPLETED,
        tables={
            "topic_model_selection": topic_output.model_selection_df,
            "topic_top_keywords": topic_output.top_keywords_df,
        },
        manual_review_tables=topic_output.manual_review_tables,
        resource_fingerprints=topic_output.resource_fingerprints,
        warnings=topic_output.warnings,
        public_table_schemas={
            "topic_model_selection": _require_canonical_public_schema(
                "topic_model_selection"
            ),
            "topic_top_keywords": _require_canonical_public_schema(
                "topic_top_keywords"
            ),
        },
        _internal_evidence=topic_output._fit_evidence_digests,
    )


def _build_module_registry() -> dict[str, ModuleRunner]:
    """Trả về ánh xạ đủ 7/7 module phân tích đã triển khai theo thứ tự `ACTIVE_ANALYSIS_MODULES`."""
    return {
        "corpus_stats": _run_corpus_stats_module,
        "transcript_stats": _run_transcript_stats_module,
        "token_analysis": _run_token_analysis_module,
        "audio_stats": _run_audio_stats_module,
        "dedup_audit": _run_dedup_audit_module,
        "asr_analysis": _run_asr_analysis_module,
        "topic_discovery": _run_topic_discovery_module,
    }


def _get_active_module_registry() -> dict[str, ModuleRunner]:
    """Lọc registry về đúng tập 7 module thuộc phạm vi, chặn tuyệt đối `category_audit`."""
    raw_registry = _build_module_registry()
    active_set = set(ACTIVE_ANALYSIS_MODULES)
    return {name: runner for name, runner in raw_registry.items() if name in active_set}


def _resolve_git_commit(effective_root: Path) -> str | None:
    """Đọc ngắn mã commit hiện tại nếu `effective_root` có thư mục `.git`; trả `None` nếu không."""
    if not (effective_root / ".git").exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(effective_root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    commit_text = proc.stdout.strip()
    if not commit_text:
        return None
    try:
        return _validate_clean_non_empty_text(commit_text, "git_commit")
    except ValueError:
        return None


def _extract_forbidden_source_values(corpus: LoadedCorpus) -> tuple[str, ...]:
    """Rút tập giá trị nguồn cần bảo vệ (`local_key`, `record_id`, `title`, `transcript`) từ corpus."""
    values: list[str] = []
    seen_cf: set[str] = set()
    for rec in corpus.records:
        for candidate in (
            rec.local_key,
            rec.record_id,
            rec.title,
            rec.original_text,
            rec.edited_text,
        ):
            if not isinstance(candidate, str):
                continue
            stripped = candidate.strip()
            if not stripped:
                continue
            cf = stripped.casefold()
            if cf not in seen_cf:
                seen_cf.add(cf)
                values.append(stripped)
    return tuple(values)


def _resolve_module_selection(
    config: AnalysisConfig,
    modules: Sequence[str] | None,
    active_registry: Mapping[str, ModuleRunner],
    *,
    dry_run: bool,
) -> tuple[str, ...]:
    """Xác thực và chốt danh sách module thực thi theo thứ tự chuẩn trước mọi I/O dữ liệu."""
    if modules is None:
        enabled_in_scope = [
            name
            for name in config.enabled_modules.enabled_names()
            if name in ACTIVE_ANALYSIS_MODULES
        ]
        selected = tuple(name for name in enabled_in_scope if name in active_registry)
        if not dry_run and not selected:
            raise PipelineSelectionError(
                "no_runnable_modules",
                "No implemented active analysis modules are currently available to run.",
            )
        return selected

    if isinstance(modules, (str, bytes)):
        raise PipelineSelectionError(
            "invalid_module_selection",
            "modules must be a sequence of module names, not a bare string.",
        )

    raw_modules = list(modules)
    if not raw_modules:
        raise PipelineSelectionError(
            "empty_module_selection",
            "Explicit module selection must contain at least one valid active module name.",
        )

    seen_names: set[str] = set()
    active_set = set(ACTIVE_ANALYSIS_MODULES)
    excluded_set = set(EXCLUDED_SCOPE_MODULES)

    for raw_item in raw_modules:
        if not isinstance(raw_item, str):
            raise PipelineSelectionError(
                "invalid_module_name",
                "Every item in modules must be a string module name.",
            )
        name = raw_item.strip()
        if not name or name != raw_item or "\x00" in name:
            raise PipelineSelectionError(
                "invalid_module_name",
                "Module names must not be empty or contain whitespace or NUL bytes.",
            )
        if name in seen_names:
            raise PipelineSelectionError(
                "duplicate_module_requested",
                "Duplicate module name requested in --modules selection.",
            )
        seen_names.add(name)

        if name in excluded_set:
            raise PipelineSelectionError(
                "excluded_module_requested",
                "Module 'category_audit' has been excluded from project scope (Gate 1 N/A) and cannot be run.",
            )
        if name not in active_set:
            # Không phản hồi lại chuỗi raw từ caller để tránh lộ dữ liệu đưa nhầm qua CLI.
            raise PipelineSelectionError(
                "unknown_module_requested",
                "Unknown analysis module name requested; choose from active scope modules.",
            )
        if name not in active_registry:
            raise PipelineSelectionError(
                "unimplemented_module_requested",
                f"Active module {name!r} is not implemented or registered yet.",
            )

    return tuple(name for name in ACTIVE_ANALYSIS_MODULES if name in seen_names)


def _coerce_strict_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if hasattr(value, "item"):
        try:
            scalar = value.item()
        except (ValueError, TypeError):
            return None
        if isinstance(scalar, bool):
            return None
        if isinstance(scalar, int):
            return scalar
        if isinstance(scalar, float) and scalar.is_integer():
            return int(scalar)
    return None


def _validate_asr_output_against_corpus(
    *,
    corpus: LoadedCorpus,
    effective_config: AnalysisConfig,
    validated_output: ModuleRunOutput,
) -> None:
    """Đối soát kết quả ASR với corpus đã xác minh trước khi giao publisher (không rò rỉ dữ liệu nguồn)."""
    asr_res = validated_output.result
    if not isinstance(asr_res, AsrAnalysisResult):
        raise PipelineExecutionError(
            "asr_corpus_verification_failed",
            "Completed asr_analysis output is missing AsrAnalysisResult.",
            exit_code=1,
        )

    skip_sha256_allowed = bool(
        corpus.summary_report.is_trial_run
        and corpus.summary_report.safe_config.skip_sha256
    )
    sorted_records = sorted(corpus.records, key=lambda rec: rec.record_id)
    paired_by_row_no: dict[int, object] = {}
    paired_record_ids: list[str] = []
    paired_row_nos: list[int] = []
    paired_cer_values: list[float] = []
    paired_length_ratios: list[float] = []

    for row_no, rec in enumerate(sorted_records, start=1):
        orig_usable = is_variant_usable(
            rec.has_original_docx,
            rec.original_state,
            rec.original_text,
            skip_sha256_allowed=skip_sha256_allowed,
        )
        edited_usable = is_variant_usable(
            rec.has_edited_docx,
            rec.edited_state,
            rec.edited_text,
            skip_sha256_allowed=skip_sha256_allowed,
        )
        both_usable = orig_usable and edited_usable
        if rec.has_paired_transcripts != both_usable:
            raise PipelineExecutionError(
                "asr_corpus_verification_failed",
                "Corpus paired transcript state disagrees with usability flags.",
                exit_code=1,
            )
        if not both_usable:
            continue
        if (
            rec.pair_cer_proxy is None
            or rec.pair_length_ratio is None
            or rec.original_text is None
            or rec.edited_text is None
        ):
            raise PipelineExecutionError(
                "asr_corpus_verification_failed",
                "Paired corpus record is missing required alignment metrics or texts.",
                exit_code=1,
            )
        paired_by_row_no[row_no] = rec
        paired_record_ids.append(rec.record_id)
        paired_row_nos.append(row_no)
        paired_cer_values.append(float(rec.pair_cer_proxy))
        paired_length_ratios.append(float(rec.pair_length_ratio))

    if int(asr_res.paired_transcript_count) != len(paired_by_row_no):
        raise PipelineExecutionError(
            "asr_corpus_verification_failed",
            "ASR paired_transcript_count disagrees with verified corpus.",
            exit_code=1,
        )

    expected_review_cf = f"{ASR_MANUAL_REVIEW_TABLE_NAME}.csv".casefold()
    review_df: pd.DataFrame | None = None
    for raw_name, df in validated_output.manual_review_tables.items():
        norm_name = (
            raw_name if raw_name.casefold().endswith(".csv") else f"{raw_name}.csv"
        )
        if norm_name.casefold() == expected_review_cf:
            review_df = df
            break

    if not effective_config.reporting.export_manual_review_bundles:
        if review_df is not None:
            raise PipelineExecutionError(
                "asr_corpus_verification_failed",
                "ASR manual review table cannot be emitted when export_manual_review_bundles=False.",
                exit_code=1,
            )
        return

    if not paired_by_row_no:
        if review_df is not None and not review_df.empty:
            raise PipelineExecutionError(
                "asr_corpus_verification_failed",
                "ASR manual review table must be empty when paired_transcript_count=0.",
                exit_code=1,
            )
        return

    if review_df is None:
        raise PipelineExecutionError(
            "asr_corpus_verification_failed",
            "ASR manual review table is required when paired_transcript_count > 0.",
            exit_code=1,
        )
    if tuple(review_df.columns) != ASR_MANUAL_REVIEW_COLUMNS:
        raise PipelineExecutionError(
            "asr_corpus_verification_failed",
            "ASR manual review table columns violate blinded contract.",
            exit_code=1,
        )

    try:
        cer_bins = validate_cer_severity_bins(
            effective_config.asr_analysis.cer_severity_bins
        )
        cer_strata = [classify_cer_stratum(val, cer_bins) for val in paired_cer_values]
        selection = select_manual_review_samples(
            record_ids=paired_record_ids,
            row_nos=paired_row_nos,
            cer_strata=cer_strata,
            length_ratios=paired_length_ratios,
            extreme_min=effective_config.asr_analysis.extreme_length_ratio_min,
            extreme_max=effective_config.asr_analysis.extreme_length_ratio_max,
            per_stratum=effective_config.sampling.manual_review_per_stratum,
            random_seed=effective_config.sampling.random_seed,
        )
    except AsrAnalysisError:
        raise PipelineExecutionError(
            "asr_corpus_verification_failed",
            "ASR stratified sampling verification failed.",
            exit_code=1,
        ) from None

    rows = review_df.to_dict(orient="records")
    if len(rows) != len(selection.selected_row_nos):
        raise PipelineExecutionError(
            "asr_corpus_verification_failed",
            "ASR manual review row count disagrees with deterministic selection.",
            exit_code=1,
        )

    seen_row_nos: set[int] = set()
    actual_row_nos: list[int] = []
    max_excerpt = effective_config.sampling.max_manual_review_excerpt_chars
    for idx, row in enumerate(rows, start=1):
        sample_no = _coerce_strict_int(row["sample_no"])
        row_no = _coerce_strict_int(row["row_no"])
        if sample_no != idx or row_no is None or row_no not in paired_by_row_no:
            raise PipelineExecutionError(
                "asr_corpus_verification_failed",
                "ASR manual review sample_no or row_no disagrees with paired corpus records.",
                exit_code=1,
            )
        if row_no in seen_row_nos:
            raise PipelineExecutionError(
                "asr_corpus_verification_failed",
                "ASR manual review contains duplicate row_no entries.",
                exit_code=1,
            )
        seen_row_nos.add(row_no)
        actual_row_nos.append(row_no)

        rec_obj = paired_by_row_no[row_no]
        exp_orig, exp_edit = build_aligned_excerpts(
            rec_obj.original_text,  # type: ignore[attr-defined]
            rec_obj.edited_text,  # type: ignore[attr-defined]
            max_chars=max_excerpt,
        )
        if row["original_excerpt"] != exp_orig or row["edited_excerpt"] != exp_edit:
            raise PipelineExecutionError(
                "asr_corpus_verification_failed",
                "ASR manual review excerpts disagree with the referenced corpus record.",
                exit_code=1,
            )

    if tuple(actual_row_nos) != selection.selected_row_nos:
        raise PipelineExecutionError(
            "asr_corpus_verification_failed",
            "ASR manual review row ordering disagrees with deterministic selection.",
            exit_code=1,
        )


def _validate_topic_output_against_corpus(
    *,
    corpus: LoadedCorpus,
    effective_config: AnalysisConfig,
    validated_output: ModuleRunOutput,
    effective_root: Path,
    topic_stopwords_file: Path | str | None,
    topic_templates_file: Path | str | None,
    executed_outputs: Mapping[str, ModuleRunOutput],
    topic_resources: TopicResourceSnapshot | None = None,
) -> None:
    """Đối soát kết quả Step 08 với corpus đã xác minh mà không fit lại mô hình hay đọc lại tệp tài nguyên."""
    td_res = validated_output.result
    if not isinstance(td_res, TopicDiscoveryResult):
        raise PipelineExecutionError(
            "topic_corpus_verification_failed",
            "Completed topic_discovery output is missing TopicDiscoveryResult.",
            exit_code=1,
        )

    try:
        resolved_resources = (
            topic_resources
            if topic_resources is not None
            else load_topic_resources(
                use_vietnamese_word_segmentation=effective_config.topic_discovery.use_vietnamese_word_segmentation,
                stopwords_file=topic_stopwords_file,
                templates_file=topic_templates_file,
                repo_root=effective_root,
            )
        )
        expected_sel = select_cluster_representatives(
            corpus,
            text_preference=effective_config.topic_discovery.text_preference,
            min_char_length=effective_config.topic_discovery.min_char_length,
            use_vietnamese_word_segmentation=effective_config.topic_discovery.use_vietnamese_word_segmentation,
            stopwords_file=topic_stopwords_file,
            templates_file=topic_templates_file,
            repo_root=effective_root,
            resources=resolved_resources,
        )
        expected_fps = compute_topic_resource_fingerprints(
            effective_config,
            stopwords_file=topic_stopwords_file,
            templates_file=topic_templates_file,
            repo_root=effective_root,
            resources=resolved_resources,
        )
    except TopicDiscoveryError:
        raise PipelineExecutionError(
            "topic_corpus_verification_failed",
            "Topic discovery corpus/resource verification failed.",
            exit_code=1,
        ) from None

    expected_g = int(corpus.summary_report.deduplication.total_clusters)
    if (
        int(td_res.total_clusters_input) != expected_g
        or int(td_res.total_clusters_input) != expected_sel.total_clusters_input
        or int(td_res.clusters_used) != expected_sel.clusters_used
        or int(td_res.clusters_excluded) != expected_sel.clusters_excluded
        or dict(td_res.exclusion_reasons) != dict(expected_sel.exclusion_reasons)
    ):
        raise PipelineExecutionError(
            "topic_corpus_verification_failed",
            "Topic discovery cluster counts or exclusion_reasons disagree with verified corpus.",
            exit_code=1,
        )

    if dict(validated_output.resource_fingerprints) != expected_fps:
        raise PipelineExecutionError(
            "topic_corpus_verification_failed",
            "Topic discovery resource_fingerprints disagree with verified resource digests.",
            exit_code=1,
        )

    cs_out = executed_outputs.get("corpus_stats")
    if (
        cs_out is not None
        and cs_out.status == ModuleRunState.COMPLETED
        and isinstance(cs_out.result, CorpusStatsResult)
    ):
        exp_elig = int(td_res.clusters_used) + int(
            td_res.exclusion_reasons["empty_after_template_removal"]
        )
        if cs_out.result.eligibility_counts.get("topic_discovery_clusters") != exp_elig:
            raise PipelineExecutionError(
                "topic_corpus_verification_failed",
                "Step 08 eligible clusters disagree with executed Step 04 corpus_stats output.",
                exit_code=1,
            )

    if validated_output._internal_evidence is not None:
        sel_tbl = validated_output.tables.get("topic_model_selection.csv")
        kw_tbl = validated_output.tables.get("topic_top_keywords.csv")
        if sel_tbl is None or kw_tbl is None:
            raise PipelineExecutionError(
                "topic_corpus_verification_failed",
                "Completed topic_discovery output is missing required public tables for fit-evidence check.",
                exit_code=1,
            )
        actual_evidence = _compute_topic_output_evidence_digests(
            sel_tbl, kw_tbl, validated_output.manual_review_tables
        )
        if actual_evidence != validated_output._internal_evidence:
            raise PipelineExecutionError(
                "topic_corpus_verification_failed",
                "Topic discovery tables were mutated after in-memory fit verification.",
                exit_code=1,
            )

    expected_review_cf = f"{TOPIC_MANUAL_REVIEW_TABLE_NAME}.csv".casefold()
    review_df: pd.DataFrame | None = None
    for raw_name, tbl_df in validated_output.manual_review_tables.items():
        norm_name = (
            raw_name if raw_name.casefold().endswith(".csv") else f"{raw_name}.csv"
        )
        if norm_name.casefold() == expected_review_cf:
            review_df = tbl_df
            break

    if not effective_config.reporting.export_manual_review_bundles:
        if review_df is not None:
            raise PipelineExecutionError(
                "topic_corpus_verification_failed",
                "Topic manual review table cannot be emitted when export_manual_review_bundles=False.",
                exit_code=1,
            )
        return

    if not td_res.k_values_evaluated:
        if review_df is not None and not review_df.empty:
            raise PipelineExecutionError(
                "topic_corpus_verification_failed",
                "Topic manual review table must not be emitted when no K was evaluated.",
                exit_code=1,
            )
        return

    if review_df is None or tuple(review_df.columns) != TOPIC_REPRESENTATIVES_COLUMNS:
        raise PipelineExecutionError(
            "topic_corpus_verification_failed",
            "Topic manual review table is missing or violates column contract.",
            exit_code=1,
        )

    rep_by_row_no: dict[int, tuple[str, str]] = {}
    for rep_rec in expected_sel.representatives_df.to_dict(orient="records"):
        rep_by_row_no[int(rep_rec["row_no"])] = (
            str(rep_rec["selected_variant"]),
            str(rep_rec["raw_text"]),
        )

    max_exc = int(effective_config.sampling.max_manual_review_excerpt_chars)
    ngram_range = (
        int(effective_config.topic_discovery.tfidf_ngram_range[0]),
        int(effective_config.topic_discovery.tfidf_ngram_range[1]),
    )
    for row in review_df.to_dict(orient="records"):
        if row["row_kind"] == "keyword":
            if not is_valid_tfidf_keyword(row["keyword"], ngram_range=ngram_range):
                raise PipelineExecutionError(
                    "topic_corpus_verification_failed",
                    "Topic manual review keyword violates TF-IDF token grammar or formula guard.",
                    exit_code=1,
                )
            continue
        if row["row_kind"] != "representative":
            continue
        r_no = _coerce_strict_int(row["row_no"])
        if r_no is None or r_no not in rep_by_row_no:
            raise PipelineExecutionError(
                "topic_corpus_verification_failed",
                "Topic manual review representative row_no does not belong to selected cluster representatives.",
                exit_code=1,
            )
        exp_variant, exp_raw_text = rep_by_row_no[r_no]
        exp_excerpt = build_topic_representative_excerpt(
            exp_raw_text,
            max_manual_review_excerpt_chars=max_exc,
        )
        if row["variant"] != exp_variant or row["excerpt"] != exp_excerpt:
            raise PipelineExecutionError(
                "topic_corpus_verification_failed",
                "Topic manual review representative variant or excerpt disagrees with verified corpus record.",
                exit_code=1,
            )


def _validate_module_run_output(
    module_name: str,
    raw_output: object,
    *,
    forbidden_values: Collection[str],
) -> ModuleRunOutput:
    """Kiểm tra kiểu container ở biên runner, kết quả Pydantic, bảng, schema bảng và mã chẩn đoán sạch."""
    if not isinstance(raw_output, ModuleRunOutput):
        raise PipelineExecutionError(
            "invalid_module_output",
            f"Runner for {module_name!r} must return a ModuleRunOutput instance.",
        )
    if not isinstance(
        raw_output.status, (ModuleRunState, str)
    ) or raw_output.status not in (
        ModuleRunState.COMPLETED,
        ModuleRunState.SKIPPED,
    ):
        raise PipelineExecutionError(
            "invalid_module_output",
            f"Runner for {module_name!r} returned an unsupported execution status.",
        )
    clean_status: Literal[ModuleRunState.COMPLETED, ModuleRunState.SKIPPED] = (
        ModuleRunState.COMPLETED
        if raw_output.status == ModuleRunState.COMPLETED
        else ModuleRunState.SKIPPED
    )

    if not isinstance(raw_output.tables, Mapping):
        raise PipelineExecutionError(
            "invalid_module_output",
            f"Runner for {module_name!r} must provide tables as a mapping.",
        )
    if not isinstance(raw_output.manual_review_tables, Mapping):
        raise PipelineExecutionError(
            "invalid_module_output",
            f"Runner for {module_name!r} must provide manual_review_tables as a mapping.",
        )
    if not isinstance(raw_output.resource_fingerprints, Mapping):
        raise PipelineExecutionError(
            "invalid_resource_fingerprint",
            f"Runner for {module_name!r} must provide resource_fingerprints as a mapping.",
        )
    if not isinstance(raw_output.warnings, Sequence) or isinstance(
        raw_output.warnings, (str, bytes, bytearray)
    ):
        raise PipelineExecutionError(
            "invalid_module_output",
            f"Runner for {module_name!r} must provide warnings as a sequence of codes, not a bare string.",
        )
    if not isinstance(raw_output.public_table_schemas, Mapping):
        raise PipelineExecutionError(
            "invalid_table_schema",
            f"Runner for {module_name!r} must provide public_table_schemas as a mapping.",
        )

    expected_model = MODULE_RESULT_MODEL_MAP[module_name]
    validated_result: ActiveModuleResultModel | None
    if clean_status == ModuleRunState.COMPLETED:
        if not isinstance(raw_output.result, expected_model):
            raise PipelineExecutionError(
                "invalid_module_result_type",
                f"Runner for {module_name!r} returned an incompatible result model type.",
            )
        try:
            validated_result = expected_model.model_validate(
                raw_output.result.model_dump(mode="python")
            )
        except (ValidationError, ValueError, TypeError):
            raise PipelineExecutionError(
                "invalid_module_result_schema",
                f"Runner result for {module_name!r} failed schema validation.",
            ) from None
        clean_reason: str | None = None
        if raw_output.reason is not None:
            try:
                clean_reason = validate_diagnostic_code(
                    raw_output.reason,
                    field_label=f"reason ({module_name})",
                    forbidden_values=forbidden_values,
                )
            except ReportExportError as exc:
                raise PipelineExecutionError(
                    exc.error_code, exc.message, exit_code=1
                ) from None
    else:
        if raw_output.reason is None:
            raise PipelineExecutionError(
                "missing_skip_reason",
                f"Skipped runner output for {module_name!r} must include a diagnostic reason code.",
            )
        try:
            clean_reason = validate_diagnostic_code(
                raw_output.reason,
                field_label=f"reason ({module_name})",
                forbidden_values=forbidden_values,
            )
        except ReportExportError as exc:
            raise PipelineExecutionError(
                exc.error_code, exc.message, exit_code=1
            ) from None
        if raw_output.result is None:
            validated_result = None
        elif module_name == "token_analysis" and isinstance(
            raw_output.result, TokenAnalysisResult
        ):
            try:
                validated_result = TokenAnalysisResult.model_validate(
                    raw_output.result.model_dump(mode="python")
                )
            except (ValidationError, ValueError, TypeError):
                raise PipelineExecutionError(
                    "invalid_module_result_schema",
                    f"Runner result for {module_name!r} failed schema validation.",
                ) from None
        else:
            raise PipelineExecutionError(
                "invalid_module_result_type",
                f"Skipped runner for {module_name!r} returned a disallowed result payload.",
            )

    clean_tables: dict[str, pd.DataFrame] = {}
    runner_tables_by_cf: dict[str, str] = {}
    for raw_tbl_name, df in raw_output.tables.items():
        try:
            norm_csv = validate_table_name(
                raw_tbl_name,
                bucket=TABLES_DIRNAME,
                forbidden_values=forbidden_values,
            )
        except ReportExportError as exc:
            raise PipelineExecutionError(
                exc.error_code, exc.message, exit_code=1
            ) from None
        if not isinstance(df, pd.DataFrame):
            raise PipelineExecutionError(
                "invalid_table_payload",
                f"Public table payload for {module_name!r} must be a pandas DataFrame.",
            )
        key_cf = norm_csv.casefold()
        if key_cf in runner_tables_by_cf:
            raise PipelineExecutionError(
                "duplicate_table_name",
                f"Runner for {module_name!r} emitted duplicate normalized public table names.",
            )
        runner_tables_by_cf[key_cf] = norm_csv
        clean_tables[norm_csv] = df

    clean_review_tables: dict[str, pd.DataFrame] = {}
    runner_review_by_cf: dict[str, str] = {}
    for raw_rev_name, df in raw_output.manual_review_tables.items():
        try:
            norm_csv = validate_table_name(
                raw_rev_name,
                bucket=MANUAL_REVIEW_DIRNAME,
                forbidden_values=forbidden_values,
            )
        except ReportExportError as exc:
            raise PipelineExecutionError(
                exc.error_code, exc.message, exit_code=1
            ) from None
        if not isinstance(df, pd.DataFrame):
            raise PipelineExecutionError(
                "invalid_table_payload",
                f"Manual-review table payload for {module_name!r} must be a pandas DataFrame.",
            )
        key_cf = norm_csv.casefold()
        if key_cf in runner_review_by_cf:
            raise PipelineExecutionError(
                "duplicate_table_name",
                f"Runner for {module_name!r} emitted duplicate normalized manual_review table names.",
            )
        runner_review_by_cf[key_cf] = norm_csv
        clean_review_tables[norm_csv] = df

    clean_fps: dict[str, str] = {}
    for key, digest in raw_output.resource_fingerprints.items():
        if not isinstance(key, str) or not isinstance(digest, str):
            raise PipelineExecutionError(
                "invalid_resource_fingerprint",
                f"Resource fingerprint entries for {module_name!r} must be string pairs.",
            )
        try:
            safe_key = validate_resource_key(key, forbidden_values=forbidden_values)
            safe_digest = _validate_sha256_hex(digest, "resource_fingerprints digest")
        except (ReportExportError, ValueError) as exc:
            err_code = (
                exc.error_code
                if isinstance(exc, ReportExportError)
                else "invalid_resource_fingerprint"
            )
            raise PipelineExecutionError(
                err_code,
                f"Runner for {module_name!r} returned an invalid or unsafe resource fingerprint.",
                exit_code=1,
            ) from None
        clean_fps[safe_key] = safe_digest

    clean_warnings: list[str] = []
    for item in raw_output.warnings:
        try:
            clean_warnings.append(
                validate_diagnostic_code(
                    item,
                    field_label=f"warning ({module_name})",
                    forbidden_values=forbidden_values,
                )
            )
        except ReportExportError as exc:
            raise PipelineExecutionError(
                exc.error_code, exc.message, exit_code=1
            ) from None

    try:
        clean_schemas = normalize_and_bind_table_schemas(
            raw_output.public_table_schemas,
            normalized_tables_by_cf=runner_tables_by_cf,
            forbidden_values=forbidden_values,
        )
    except ReportExportError as exc:
        raise PipelineExecutionError(exc.error_code, exc.message, exit_code=1) from None

    return ModuleRunOutput(
        result=validated_result,
        status=clean_status,
        reason=clean_reason,
        tables=clean_tables,
        manual_review_tables=clean_review_tables,
        resource_fingerprints=clean_fps,
        warnings=tuple(clean_warnings),
        public_table_schemas=clean_schemas,
        _internal_evidence=raw_output._internal_evidence,
    )


def _compute_eligible_audio_content_sha256(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    *,
    effective_root: Path,
) -> str:
    """Băm luồng SHA-256 nội dung tệp audio đủ điều kiện (không lưu đường dẫn, không probe metadata)."""
    raw_root = _resolve_safe_raw_data_dir(config, effective_root)
    sorted_records = sorted(corpus.records, key=lambda rec: rec.record_id)
    entries: list[dict[str, Any]] = []
    chunk_size = 1024 * 1024
    for row_no, rec in enumerate(sorted_records, start=1):
        eligible, inelig_reason = _check_audio_eligibility(rec)
        if not eligible:
            entries.append(
                {
                    "row_no": row_no,
                    "eligible": False,
                    "reason": inelig_reason,
                    "bytes": None,
                    "sha256": None,
                }
            )
            continue
        assert rec.audio_rel_path is not None
        resolved_audio, path_err = _validate_and_resolve_audio_path(
            rec.audio_rel_path,
            raw_root,
            expected_bytes=rec.audio_bytes,
        )
        if path_err is not None or resolved_audio is None:
            entries.append(
                {
                    "row_no": row_no,
                    "eligible": True,
                    "reason": path_err or "path_invalid",
                    "bytes": None,
                    "sha256": None,
                }
            )
            continue
        digest = hashlib.sha256()
        total_read = 0
        try:
            with resolved_audio.open("rb") as fh:
                while True:
                    chunk = fh.read(chunk_size)
                    if not chunk:
                        break
                    total_read += len(chunk)
                    digest.update(chunk)
        except OSError:
            entries.append(
                {
                    "row_no": row_no,
                    "eligible": True,
                    "reason": "io_error",
                    "bytes": None,
                    "sha256": None,
                }
            )
            continue
        entries.append(
            {
                "row_no": row_no,
                "eligible": True,
                "reason": "ok",
                "bytes": total_read,
                "sha256": digest.hexdigest(),
            }
        )
    return hashlib.sha256(
        json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _recompute_probe_metadata_digest_from_csv(audio_summary_bytes: bytes) -> str:
    """Tính lại `probe_metadata_digest` từ `audio_summary.csv` qua parser `round_trip` chuẩn của `report.py`."""
    df = _read_public_csv_for_verification(audio_summary_bytes, "audio_summary.csv")
    metadata_entries: list[dict[str, Any]] = []
    for row in df.to_dict(orient="records"):

        def _clean_opt_int(val: Any) -> int | None:
            return None if pd.isna(val) else int(val)

        def _clean_opt_float(val: Any) -> float | None:
            return None if pd.isna(val) else float(val)

        def _clean_opt_str(val: Any) -> str | None:
            return None if pd.isna(val) else str(val)

        metadata_entries.append(
            {
                "row_no": int(row["row_no"]),
                "extension_group": str(row["extension_group"]),
                "eligible": bool(row["eligible"]),
                "probe_status": str(row["probe_status"]),
                "probe_error_code": _clean_opt_str(row["probe_error_code"]),
                "probe_backend": _clean_opt_str(row["probe_backend"]),
                "duration_sec": _clean_opt_float(row["duration_sec"]),
                "sample_rate_hz": _clean_opt_int(row["sample_rate_hz"]),
                "bitrate_bps": _clean_opt_int(row["bitrate_bps"]),
                "codec": _clean_opt_str(row["codec"]),
            }
        )
    return hashlib.sha256(
        json.dumps(metadata_entries, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


def _probe_live_pyvi_backend() -> tuple[bool, str | None]:
    """Nhập lười `from pyvi import ViTokenizer` khớp quy tắc Step 05 Rev 03 (không gọi `tokenize`)."""
    try:
        from pyvi import ViTokenizer as vi_tok

        if vi_tok is None or not callable(getattr(vi_tok, "tokenize", None)):
            return False, None
        pyvi_mod = importlib.import_module("pyvi")
        pyvi_ver = str(
            getattr(pyvi_mod, "__version__", None)
            or getattr(vi_tok, "__version__", None)
            or "unknown"
        )
        return True, pyvi_ver
    except (ImportError, OSError):
        return False, None


def _compute_pyvi_runtime_digest() -> tuple[bool, str | None, str]:
    """Tạo SHA-256 trạng thái khả dụng + phiên bản PyVi (không gọi `tokenize`)."""
    avail, ver = _probe_live_pyvi_backend()
    payload = {"pyvi_available": avail, "pyvi_version": ver if avail else None}
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return avail, ver, digest


def _recompute_live_token_fingerprints(
    config: AnalysisConfig,
    *,
    effective_root: Path,
    has_usable_transcripts: bool = True,
) -> dict[str, str]:
    """Tính lại trực tiếp các dấu vân tay tài nguyên `token_analysis` (không đếm lại corpus)."""
    cfg_copy = config.model_copy(deep=True)
    _resolve_runner_relative_tokenizer_paths(cfg_copy, effective_root)
    tok_cfg = cfg_copy.token_analysis
    fps: dict[str, str] = {}

    if not has_usable_transcripts:
        return fps

    if tok_cfg.tfidf.enabled:
        fps["tfidf"] = compute_tfidf_resource_fingerprint(tok_cfg.tfidf)

    policy = tok_cfg.missing_tokenizer_policy
    for spec in tok_cfg.models:
        if not spec.enabled or spec.mode != "exact":
            continue
        try:
            local_dir = resolve_safe_local_tokenizer_dir(
                spec.local_path, repo_root=effective_root
            )
            pyvi_ver: str | None = None
            if spec.word_segmentation == "pyvi":
                pyvi_avail, pyvi_ver = _probe_live_pyvi_backend()
                if not pyvi_avail:
                    raise ImportError("pyvi.ViTokenizer.tokenize missing")
            tf_mod = importlib.import_module("transformers")
            auto_tok_cls = getattr(tf_mod, "AutoTokenizer", None)
            if auto_tok_cls is None or not callable(
                getattr(auto_tok_cls, "from_pretrained", None)
            ):
                raise ImportError("transformers.AutoTokenizer missing")
            # Xác thực thư mục cục bộ nạp được offline khớp HuggingFaceExactTokenCounter (không gọi encode).
            auto_tok_cls.from_pretrained(
                str(local_dir),
                local_files_only=True,
                trust_remote_code=False,
            )
            tf_ver = str(getattr(tf_mod, "__version__", "unknown"))
            tok_ver = _get_installed_pkg_version("tokenizers")
        except (
            TokenizerUnavailableError,
            ImportError,
            OSError,
            ValueError,
            RuntimeError,
        ):
            if policy == "fail":
                raise ReportExportError(
                    "resource_fingerprint_mismatch",
                    f"Layer 4 failed: exact tokenizer resource for {spec.name!r} is unavailable.",
                ) from None
            continue

        fps[spec.name] = compute_local_tokenizer_fingerprint(
            local_dir,
            spec=spec,
            transformers_version=tf_ver,
            tokenizers_version=tok_ver,
            pyvi_version=pyvi_ver,
        )
        fps[f"{spec.name}.core_resource_sha256"] = (
            compute_core_tokenizer_resource_digest(local_dir)
        )

    if tok_cfg.qwen3_8b.enabled:
        try:
            tokenizer, local_dir, tf_ver, tok_ver = _load_qwen_offline_tokenizer(
                tok_cfg.qwen3_8b, repo_root=effective_root
            )
            fps["qwen3_8b"] = compute_qwen_resource_fingerprint(
                tok_cfg.qwen3_8b,
                local_dir=local_dir,
                chat_template=getattr(tokenizer, "chat_template", None),
                transformers_version=tf_ver,
                tokenizers_version=tok_ver,
            )
        except (
            TokenizerUnavailableError,
            TokenAnalysisContractError,
            ImportError,
            OSError,
            ValueError,
            RuntimeError,
        ):
            if policy == "fail":
                raise ReportExportError(
                    "resource_fingerprint_mismatch",
                    "Layer 4 failed: Qwen3-8B offline tokenizer resource is unavailable.",
                ) from None

    return fps


def _recompute_live_resource_fingerprints_for_reuse(
    *,
    source_summary: EdaSummaryReport,
    source_artifacts: Mapping[
        str,
        tuple[
            bytes,
            Literal[
                "summary", "metadata", "table", "figure", "report", "manual_review"
            ],
            Literal["public_aggregate", "local_only_sensitive"],
        ],
    ],
    corpus: LoadedCorpus,
    effective_config: AnalysisConfig,
    effective_root: Path,
    topic_stopwords_file: Path | str | None,
    topic_templates_file: Path | str | None,
) -> dict[str, str]:
    """Lớp 4: tính lại trực tiếp `resource_fingerprints` và kiểm tra lại khả dụng tài nguyên cho module/nhánh `skipped`."""
    exec_by_mod = {rec.module_name: rec for rec in source_summary.module_executions}
    live_fps: dict[str, str] = {}

    slices = build_transcript_slices(corpus)
    has_usable_samples = any(len(s.samples) > 0 for s in slices.values())
    eligible_audio_count = sum(
        1 for rec in corpus.records if _check_audio_eligibility(rec)[0]
    )

    # 1. transcript_stats (kiểm tra PyVi nếu có model yêu cầu tách từ PyVi)
    ts_rec = exec_by_mod.get("transcript_stats")
    needs_pyvi_ts = any(
        sp.enabled and sp.word_segmentation == "pyvi"
        for sp in effective_config.token_analysis.models
    )
    if ts_rec is not None:
        if ts_rec.status == ModuleRunState.COMPLETED and needs_pyvi_ts:
            pyvi_avail, _, pyvi_digest = _compute_pyvi_runtime_digest()
            if "pyvi_runtime" in ts_rec.resource_fingerprints:
                live_fps["transcript_stats:pyvi_runtime"] = pyvi_digest
            else:
                had_pyvi_warn = (
                    "pyvi_unavailable_for_transcript_stats" in source_summary.warnings
                )
                if had_pyvi_warn and pyvi_avail:
                    raise ReportExportError(
                        "resource_fingerprint_mismatch",
                        "Layer 4 failed: PyVi is now available for transcript_stats (previously unavailable).",
                    )
                if not had_pyvi_warn and not pyvi_avail:
                    raise ReportExportError(
                        "resource_fingerprint_mismatch",
                        "Layer 4 failed: PyVi is no longer available for transcript_stats.",
                    )
                if not had_pyvi_warn and pyvi_avail:
                    raise ReportExportError(
                        "insufficient_reuse_evidence",
                        "Cannot verify prior transcript_stats PyVi runtime version without recorded pyvi_runtime fingerprint.",
                    )
        elif (
            ts_rec.status == ModuleRunState.SKIPPED
            and ts_rec.reason != "disabled_in_config"
        ):
            raise ReportExportError(
                "insufficient_reuse_evidence",
                "Cannot re-verify skipped transcript_stats reason for reuse.",
            )

    # 2. token_analysis (kiểm tra cả COMPLETED lẫn SKIPPED do thiếu tài nguyên)
    tok_rec = exec_by_mod.get("token_analysis")
    if tok_rec is not None:
        if tok_rec.status == ModuleRunState.COMPLETED:
            try:
                tok_fps = _recompute_live_token_fingerprints(
                    effective_config,
                    effective_root=effective_root,
                    has_usable_transcripts=has_usable_samples,
                )
            except ReportExportError:
                raise
            except (
                TokenizerUnavailableError,
                TokenAnalysisContractError,
                ImportError,
                OSError,
                ValueError,
                TypeError,
            ):
                raise ReportExportError(
                    "resource_fingerprint_mismatch",
                    "Layer 4 failed while recomputing live token_analysis resource fingerprints.",
                ) from None
            for k, v in tok_fps.items():
                live_fps[f"token_analysis:{k}"] = v
        elif tok_rec.status == ModuleRunState.SKIPPED:
            if tok_rec.reason in ("disabled_in_config", "all_branches_disabled"):
                pass
            elif tok_rec.reason == "no_usable_transcripts":
                if has_usable_samples:
                    raise ReportExportError(
                        "resource_fingerprint_mismatch",
                        "Layer 4 failed: usable transcripts are now available for token_analysis.",
                    )
            elif tok_rec.reason == "no_token_analysis_branch_completed":
                live_tok_fps = _recompute_live_token_fingerprints(
                    effective_config,
                    effective_root=effective_root,
                    has_usable_transcripts=has_usable_samples,
                )
                has_enabled_estimator = has_usable_samples and any(
                    sp.enabled and sp.mode == "estimator"
                    for sp in effective_config.token_analysis.models
                )
                if live_tok_fps or has_enabled_estimator:
                    raise ReportExportError(
                        "resource_fingerprint_mismatch",
                        "Layer 4 failed: token_analysis resource/backend is now available; re-run full mode.",
                    )
            else:
                raise ReportExportError(
                    "insufficient_reuse_evidence",
                    "Cannot re-verify skipped token_analysis reason for reuse.",
                )

    # 3. audio_stats (kiểm tra cả COMPLETED lẫn SKIPPED do thiếu backend; phân biệt tắt CSV)
    au_rec = exec_by_mod.get("audio_stats")
    if au_rec is not None:
        audio_cfg = effective_config.audio_analysis
        use_mutagen = bool(audio_cfg.use_mutagen)
        use_ffprobe = bool(audio_cfg.use_ffprobe_fallback)
        if au_rec.status == ModuleRunState.COMPLETED:
            mutagen_avail, mutagen_ver = _compute_mutagen_runtime_version(use_mutagen)
            ffprobe_avail: bool | None = (
                (shutil.which("ffprobe") is not None) if use_ffprobe else None
            )
            runtime_payload = {
                "use_mutagen": use_mutagen,
                "mutagen_available": mutagen_avail,
                "mutagen_version": mutagen_ver,
                "use_ffprobe_fallback": use_ffprobe,
                "ffprobe_available": ffprobe_avail,
                "ffprobe_timeout_sec": float(audio_cfg.ffprobe_timeout_sec),
                "min_valid_duration_sec": float(audio_cfg.min_valid_duration_sec),
                "outlier_iqr_factor": float(audio_cfg.outlier_iqr_factor),
            }
            live_fps["audio_stats:probe_runtime"] = hashlib.sha256(
                json.dumps(
                    runtime_payload, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
            ).hexdigest()

            audio_csv_entry = source_artifacts.get(
                f"{TABLES_DIRNAME}/audio_summary.csv"
            )
            if audio_csv_entry is None:
                if not source_summary.safe_config.export_csv_tables:
                    raise ReportExportError(
                        "insufficient_reuse_evidence",
                        "Cannot verify audio_stats:probe_metadata_digest when export_csv_tables=False "
                        "(tables/audio_summary.csv was not exported); re-run full mode with export_csv_tables=True.",
                    )
                raise ReportExportError(
                    "resource_fingerprint_mismatch",
                    "Layer 4 failed: audio_stats evidence table audio_summary.csv is missing; cannot verify probe_metadata_digest.",
                )
            live_fps["audio_stats:probe_metadata_digest"] = (
                _recompute_probe_metadata_digest_from_csv(audio_csv_entry[0])
            )
            try:
                live_fps["audio_stats:eligible_audio_content_sha256"] = (
                    _compute_eligible_audio_content_sha256(
                        corpus, effective_config, effective_root=effective_root
                    )
                )
            except AudioStatsError:
                raise ReportExportError(
                    "resource_fingerprint_mismatch",
                    "Layer 4 failed: eligible audio directory failed path safety checks.",
                ) from None
        elif au_rec.status == ModuleRunState.SKIPPED:
            if au_rec.reason in ("disabled_in_config", "all_audio_backends_disabled"):
                pass
            elif au_rec.reason in (
                "no_audio_backend_available",
                "ffprobe_unavailable_and_mutagen_disabled",
                "mutagen_unavailable_and_ffprobe_disabled",
            ):
                mutagen_avail, _ = _compute_mutagen_runtime_version(use_mutagen)
                ffprobe_avail = (
                    (shutil.which("ffprobe") is not None) if use_ffprobe else None
                )
                has_usable_backend = bool(
                    (use_mutagen and mutagen_avail) or (use_ffprobe and ffprobe_avail)
                )
                if eligible_audio_count > 0 and has_usable_backend:
                    raise ReportExportError(
                        "resource_fingerprint_mismatch",
                        "Layer 4 failed: an audio probing backend is now available for previously skipped audio_stats; re-run full mode.",
                    )
                if not use_mutagen and not use_ffprobe:
                    live_reason = "all_audio_backends_disabled"
                elif not use_mutagen and use_ffprobe and ffprobe_avail is False:
                    live_reason = "ffprobe_unavailable_and_mutagen_disabled"
                elif use_mutagen and not mutagen_avail and not use_ffprobe:
                    live_reason = "mutagen_unavailable_and_ffprobe_disabled"
                else:
                    live_reason = "no_audio_backend_available"
                if eligible_audio_count > 0 and live_reason != au_rec.reason:
                    raise ReportExportError(
                        "resource_fingerprint_mismatch",
                        "Layer 4 failed: audio backend availability changed since skipped run; re-run full mode.",
                    )
            else:
                raise ReportExportError(
                    "insufficient_reuse_evidence",
                    "Cannot re-verify skipped audio_stats reason for reuse.",
                )

    # 4. topic_discovery
    td_rec = exec_by_mod.get("topic_discovery")
    if td_rec is not None:
        if td_rec.status == ModuleRunState.COMPLETED:
            try:
                topic_res = load_topic_resources(
                    use_vietnamese_word_segmentation=effective_config.topic_discovery.use_vietnamese_word_segmentation,
                    stopwords_file=topic_stopwords_file,
                    templates_file=topic_templates_file,
                    repo_root=effective_root,
                )
                td_fps = compute_topic_resource_fingerprints(
                    effective_config,
                    stopwords_file=topic_stopwords_file,
                    templates_file=topic_templates_file,
                    repo_root=effective_root,
                    resources=topic_res,
                )
            except TopicDiscoveryError:
                raise ReportExportError(
                    "resource_fingerprint_mismatch",
                    "Layer 4 failed: topic_discovery stopwords/templates/segmentation resources changed or are missing.",
                ) from None
            for k, v in td_fps.items():
                live_fps[f"topic_discovery:{k}"] = v
        elif (
            td_rec.status == ModuleRunState.SKIPPED
            and td_rec.reason != "disabled_in_config"
        ):
            raise ReportExportError(
                "insufficient_reuse_evidence",
                "Cannot re-verify skipped topic_discovery reason for reuse.",
            )

    return live_fps


def _prepare_figure_payloads(
    *,
    corpus: LoadedCorpus,
    effective_config: AnalysisConfig,
    effective_root: Path,
    executed_outputs: Mapping[str, ModuleRunOutput],
) -> tuple[dict[str, dict[str, Any]], dict[str, str], dict[str, str]]:
    """Chuẩn bị dữ liệu số học trong RAM cho 8 biểu đồ (không chạy lại 7 runner hay đọc manual_review)."""
    payloads: dict[str, dict[str, Any]] = {}
    skip_reasons: dict[str, str] = {}
    supplementary_notes: dict[str, str] = {}

    total_records = len(corpus.records)

    # Hình 01 & Hình 02 (corpus_stats)
    cs_out = executed_outputs.get("corpus_stats")
    if (
        cs_out is not None
        and cs_out.status == ModuleRunState.COMPLETED
        and isinstance(cs_out.result, CorpusStatsResult)
        and total_records > 0
    ):
        cs = cs_out.result
        payloads["01_modality_coverage"] = {
            "total_records": int(cs.total_records),
            "modality_presence_counts": dict(cs.modality_presence_counts),
            "text_usability_by_audio_counts": dict(cs.text_usability_by_audio_counts),
        }

        flag_names = [f.value for f in ALL_QUALITY_FLAGS]
        flag_index = {f: i for i, f in enumerate(ALL_QUALITY_FLAGS)}
        n_flags = len(ALL_QUALITY_FLAGS)
        indicator = np.zeros((total_records, n_flags), dtype=np.int64)
        for row_idx, rec in enumerate(corpus.records):
            for fl in rec.quality_flags:
                col_idx = flag_index.get(fl)
                if col_idx is not None:
                    indicator[row_idx, col_idx] = 1
        co_mat = indicator.T @ indicator
        counts_vec = np.asarray(
            [int(cs.quality_flag_counts.get(f, 0)) for f in ALL_QUALITY_FLAGS],
            dtype=np.int64,
        )
        if not np.array_equal(np.diag(co_mat), counts_vec):
            raise PipelineExecutionError(
                "figure_data_consistency_error",
                "QualityFlag co-occurrence diagonal disagrees with CorpusStatsResult.",
            )
        payloads["02_quality_flags_and_cooccurrence"] = {
            "total_records": int(cs.total_records),
            "flag_names": flag_names,
            "flag_counts": counts_vec.tolist(),
            "cooccurrence_matrix": co_mat.tolist(),
        }
    else:
        reason = (
            cs_out.reason
            if (cs_out is not None and cs_out.reason)
            else "corpus_stats bị bỏ qua"
        )
        skip_reasons["01_modality_coverage.png"] = reason
        skip_reasons["02_quality_flags_and_cooccurrence.png"] = reason

    # Hình 03 (transcript_stats)
    ts_out = executed_outputs.get("transcript_stats")
    if (
        ts_out is not None
        and ts_out.status == ModuleRunState.COMPLETED
        and isinstance(ts_out.result, TranscriptStatsResult)
    ):
        slices = build_transcript_slices(corpus)
        orig_slice = slices[("record", "original")]
        edit_slice = slices[("record", "edited")]
        ts_res = ts_out.result
        if (
            ts_res.original_char_stats is not None
            and ts_res.original_char_stats.count != len(orig_slice.samples)
        ) or (
            ts_res.edited_char_stats is not None
            and ts_res.edited_char_stats.count != len(edit_slice.samples)
        ):
            raise PipelineExecutionError(
                "figure_data_consistency_error",
                "Transcript slice sample counts disagree with TranscriptStatsResult.",
            )
        if not orig_slice.samples and not edit_slice.samples:
            skip_reasons["03_transcript_length_distribution.png"] = (
                "không có bản ghi transcript khả dụng"
            )
        else:
            payloads["03_transcript_length_distribution"] = {
                "n_records": total_records,
                "original_chars": [s.char_count for s in orig_slice.samples],
                "edited_chars": [s.char_count for s in edit_slice.samples],
                "original_words": [s.word_count for s in orig_slice.samples],
                "edited_words": [s.word_count for s in edit_slice.samples],
            }
    else:
        reason = (
            ts_out.reason
            if (ts_out is not None and ts_out.reason)
            else "transcript_stats bị bỏ qua"
        )
        skip_reasons["03_transcript_length_distribution.png"] = reason

    # Hình 04 (token_analysis — lượt đếm bổ sung giới hạn đúng encoder exact ưu tiên đã completed)
    tok_out = executed_outputs.get("token_analysis")
    if (
        tok_out is not None
        and tok_out.status == ModuleRunState.COMPLETED
        and isinstance(tok_out.result, TokenAnalysisResult)
    ):
        tok_cfg = effective_config.model_copy(deep=True)
        _resolve_runner_relative_tokenizer_paths(tok_cfg, effective_root)
        spec_by_name = {sp.name: sp for sp in tok_cfg.token_analysis.models}
        priority_completed = [
            m
            for m in tok_out.result.models
            if m.model_name in PRIORITY_ENCODER_CONTRACTS
            and m.status == "completed"
            and m.is_exact is True
        ]
        if not priority_completed:
            skipped_reasons_txt = "; ".join(
                f"{m.model_name}: {m.skip_reason or 'skipped'}"
                for m in tok_out.result.models
                if m.model_name in PRIORITY_ENCODER_CONTRACTS
            )
            skip_reasons["04_token_overflow_comparison.png"] = (
                "không có encoder exact ưu tiên nào hoàn tất"
                + (f" ({skipped_reasons_txt})" if skipped_reasons_txt else "")
            )
        else:
            pref_slice = build_transcript_slices(corpus)[("cluster_rep", "preferred")]
            thresholds = list(tok_cfg.token_analysis.comparison_thresholds)
            tok_lengths_df = tok_out.tables.get("token_lengths.csv")
            tok_overflow_df = tok_out.tables.get("token_overflow.csv")
            encoder_payloads: list[dict[str, Any]] = []
            extra_counts = 0
            t0_extra = time.monotonic()

            for m_sum in priority_completed:
                spec = spec_by_name.get(m_sum.model_name)
                if spec is None:
                    raise PipelineExecutionError(
                        "figure_data_consistency_error",
                        f"Missing tokenizer spec for completed encoder {m_sum.model_name!r}.",
                    )
                counter = HuggingFaceExactTokenCounter(spec, repo_root=effective_root)
                expected_fp = tok_out.resource_fingerprints.get(m_sum.model_name)
                expected_core = tok_out.resource_fingerprints.get(
                    f"{m_sum.model_name}.core_resource_sha256"
                )
                if (
                    counter.resource_fingerprint() != expected_fp
                    or counter.core_resource_digest() != expected_core
                ):
                    raise PipelineExecutionError(
                        "resource_fingerprint_mismatch",
                        f"Supplementary figure-04 counter fingerprint disagrees with token_analysis output for {m_sum.model_name!r}.",
                    )
                valid_totals: list[int] = []
                total_content = 0
                n_zero = 0
                seen_keys: set[tuple[str, str, str]] = set()
                for sample in pref_slice.samples:
                    dedup_key = (m_sum.model_name, sample.record_id, sample.variant)
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)
                    meas = counter.count_tokens(sample.text)
                    extra_counts += 1
                    if meas.content_tokens == 0:
                        n_zero += 1
                        continue
                    valid_totals.append(int(meas.total_tokens))
                    total_content += int(meas.content_tokens)

                if not valid_totals:
                    continue
                if total_content != int(m_sum.total_content_tokens):
                    raise PipelineExecutionError(
                        "figure_data_consistency_error",
                        f"Supplementary count sum(C) disagrees with TokenizerModelSummary for {m_sum.model_name!r}.",
                    )
                if tok_lengths_df is not None:
                    sub_len = tok_lengths_df[
                        (tok_lengths_df["model_name"] == m_sum.model_name)
                        & (tok_lengths_df["scope"] == "cluster_rep")
                        & (tok_lengths_df["variant"] == "preferred")
                        & (tok_lengths_df["metric"] == "total_tokens")
                    ]
                    if len(sub_len) == 1:
                        row0 = sub_len.iloc[0]
                        if (
                            int(row0["n_valid"]) != len(valid_totals)
                            or int(row0["n_zero_content"]) != n_zero
                        ):
                            raise PipelineExecutionError(
                                "figure_data_consistency_error",
                                f"Supplementary n_valid/n_zero disagrees with token_lengths.csv for {m_sum.model_name!r}.",
                            )
                ov_map: dict[int, float] = {}
                for t in thresholds:
                    n_ov = sum(1 for val in valid_totals if val > t)
                    rate = float(n_ov) / float(len(valid_totals))
                    reported = m_sum.overflow_rates_by_threshold.get(t)
                    if reported is None or not math.isclose(
                        rate, float(reported), rel_tol=0.0, abs_tol=1e-6
                    ):
                        raise PipelineExecutionError(
                            "figure_data_consistency_error",
                            f"Supplementary overflow_rate disagrees with summary at t={t} for {m_sum.model_name!r}.",
                        )
                    if tok_overflow_df is not None:
                        sub_ov = tok_overflow_df[
                            (tok_overflow_df["model_name"] == m_sum.model_name)
                            & (tok_overflow_df["scope"] == "cluster_rep")
                            & (tok_overflow_df["variant"] == "preferred")
                            & (tok_overflow_df["scenario_kind"] == "comparison")
                            & (tok_overflow_df["threshold_tokens"] == t)
                        ]
                        if (
                            len(sub_ov) == 1
                            and int(sub_ov.iloc[0]["n_overflow"]) != n_ov
                        ):
                            raise PipelineExecutionError(
                                "figure_data_consistency_error",
                                f"Supplementary n_overflow disagrees with token_overflow.csv at t={t} for {m_sum.model_name!r}.",
                            )
                    ov_map[int(t)] = rate

                display_label = (
                    "PhoBERT-base-v2"
                    if m_sum.model_name == "phobert_base_v2"
                    else "BamiBERT"
                )
                encoder_payloads.append(
                    {
                        "model_name": m_sum.model_name,
                        "display_label": display_label,
                        "is_exact": True,
                        "word_segmentation": m_sum.word_segmentation,
                        "checkpoint_max_length": int(m_sum.checkpoint_max_length),
                        "n_valid": len(valid_totals),
                        "n_zero_content": n_zero,
                        "total_tokens": valid_totals,
                        "overflow_rates_by_threshold": ov_map,
                        "is_verified_real_tokenizer": bool(
                            counter.is_verified_real_tokenizer
                        ),
                    }
                )

            extra_elapsed = max(0.0, time.monotonic() - t0_extra)
            supplementary_notes["fig04_extra_counting_cost"] = (
                f"{extra_counts} lượt đếm bổ sung (chỉ encoder exact đã completed trên cluster_rep/preferred, "
                f"{extra_elapsed:.4f}s)"
            )
            if not encoder_payloads:
                skip_reasons["04_token_overflow_comparison.png"] = (
                    "không có mẫu hợp lệ C > 0 trên cluster_rep/preferred"
                )
            else:
                skipped_names = [
                    f"{m.model_name} skipped ({m.skip_reason or 'unavailable'})"
                    for m in tok_out.result.models
                    if m.model_name in PRIORITY_ENCODER_CONTRACTS
                    and m.status != "completed"
                ]
                has_unverified = any(
                    not e["is_verified_real_tokenizer"] for e in encoder_payloads
                )
                payloads["04_token_overflow_comparison"] = {
                    "encoders": encoder_payloads,
                    "comparison_thresholds": thresholds,
                    "encoder_comparison_aligned": tok_out.result.encoder_comparison_aligned,
                    "skipped_encoder_note": "; ".join(skipped_names) or None,
                    "contains_unverified_tokenizer": has_unverified,
                }
    else:
        reason = (
            tok_out.reason
            if (tok_out is not None and tok_out.reason)
            else "token_analysis bị bỏ qua"
        )
        skip_reasons["04_token_overflow_comparison.png"] = reason

    # Hình 05 (audio_stats — trực tiếp từ audio_summary_df, không probe lại)
    au_out = executed_outputs.get("audio_stats")
    if (
        au_out is not None
        and au_out.status == ModuleRunState.COMPLETED
        and isinstance(au_out.result, AudioStatsResult)
    ):
        au_df = au_out.tables.get("audio_summary.csv")
        if au_df is None:
            raise PipelineExecutionError(
                "figure_data_consistency_error",
                "Completed audio_stats is missing audio_summary.csv for fig 05.",
            )
        succ_df = au_df[au_df["probe_status"] == "success"]
        if len(succ_df) != int(au_out.result.probed_success_count):
            raise PipelineExecutionError(
                "figure_data_consistency_error",
                "audio_summary.csv success count disagrees with AudioStatsResult.",
            )
        if len(succ_df) == 0:
            skip_reasons["05_audio_duration_and_correlation.png"] = (
                "không có tệp audio nào probe thành công (S = 0)"
            )
        else:
            dur_vals = [float(v) for v in succ_df["duration_sec"].tolist()]
            corr_mask = (
                (succ_df["too_short_for_rate"] == False)
                & (succ_df["original_usable"] == True)
                & (succ_df["char_count_original"].fillna(0) > 0)
            )
            corr_df = succ_df[corr_mask]
            payloads["05_audio_duration_and_correlation"] = {
                "total_records": total_records,
                "durations_sec": dur_vals,
                "corr_durations_sec": [
                    float(v) for v in corr_df["duration_sec"].tolist()
                ],
                "corr_chars": [
                    float(v) for v in corr_df["char_count_original"].tolist()
                ],
                "min_valid_duration_sec": float(
                    effective_config.audio_analysis.min_valid_duration_sec
                ),
                "pearson_r": au_out.result.pearson_duration_char_r,
                "spearman_rho": au_out.result.spearman_duration_char_rho,
            }
    else:
        reason = (
            au_out.reason
            if (au_out is not None and au_out.reason)
            else "audio_stats bị bỏ qua"
        )
        skip_reasons["05_audio_duration_and_correlation.png"] = reason

    # Hình 06 (dedup_audit — không chạy lại quét liên cụm)
    dd_out = executed_outputs.get("dedup_audit")
    if (
        dd_out is not None
        and dd_out.status == ModuleRunState.COMPLETED
        and isinstance(dd_out.result, DedupAuditResult)
    ):
        dd_res = dd_out.result
        safe_p2 = corpus.summary_report.safe_config
        shingle_size = int(safe_p2.shingle_size)
        strip_punct = bool(safe_p2.strip_punctuation_for_near_dedup)
        clusters_map: dict[str, list[Any]] = {}
        for rec in corpus.records:
            clusters_map.setdefault(rec.duplicate_cluster_id, []).append(rec)
        hist_counts: dict[str, int] = {}
        intra_indel: list[float] = []
        intra_jaccard: list[float] = []
        for cid in sorted(clusters_map):
            members = sorted(
                clusters_map[cid], key=lambda r: (r.record_id, r.local_key)
            )
            sz = len(members)
            hist_counts[str(sz)] = hist_counts.get(str(sz), 0) + 1
            if sz < 2:
                continue
            prepared: list[tuple[str, frozenset[str]]] = []
            for m in members:
                raw_txt = (
                    m.original_text
                    if m.dedup_source_variant == "original"
                    else (m.edited_text if m.dedup_source_variant == "edited" else "")
                ) or ""
                e_txt = normalize_for_exact_match(raw_txt) or ""
                n_txt = (
                    normalize_for_near_match(raw_txt, strip_punctuation=strip_punct)
                    or ""
                )
                sh_set = (
                    frozenset(make_shingles(n_txt, shingle_size))
                    if n_txt
                    else frozenset()
                )
                prepared.append((e_txt, sh_set))
            for i in range(sz):
                ea, sa = prepared[i]
                for j in range(i + 1, sz):
                    eb, sb = prepared[j]
                    ir = (
                        0.0
                        if (not ea or not eb)
                        else float(fuzz.ratio(ea, eb, processor=None)) / 100.0
                    )
                    intra_indel.append(ir)
                    jv = _jaccard_from_sets(sa, sb)
                    if jv is not None:
                        intra_jaccard.append(jv)

        if len(intra_indel) != int(dd_res.total_intra_cluster_pairs):
            raise PipelineExecutionError(
                "figure_data_consistency_error",
                "Intra-cluster pair count disagrees with DedupAuditResult.",
            )
        p2_hist = {
            str(k): int(v)
            for k, v in corpus.summary_report.deduplication.cluster_size_histogram.items()
        }
        if p2_hist and p2_hist != hist_counts:
            raise PipelineExecutionError(
                "figure_data_consistency_error",
                "Cluster size histogram disagrees with Phase 02 deduplication summary.",
            )
        payloads["06_dedup_cluster_and_similarity"] = {
            "cluster_size_histogram": hist_counts,
            "intra_indel_ratios": intra_indel,
            "intra_jaccard_ratios": intra_jaccard,
            "total_intra_cluster_pairs": int(dd_res.total_intra_cluster_pairs),
            "tau_verify_from_phase02": float(dd_res.tau_verify_from_phase02),
            "review_lower_bound": float(dd_res.review_lower_bound),
            "chaining_suspected_cluster_count": int(
                dd_res.chaining_suspected_cluster_count
            ),
            "lower_band_pair_count": int(dd_res.lower_band_pair_count),
            "suspected_missed_pair_count": int(dd_res.suspected_missed_pair_count),
            "inter_scan_mode": str(dd_res.inter_scan_mode),
        }
    else:
        reason = (
            dd_out.reason
            if (dd_out is not None and dd_out.reason)
            else "dedup_audit bị bỏ qua"
        )
        skip_reasons["06_dedup_cluster_and_similarity.png"] = reason

    # Hình 07 (asr_analysis — dùng lại extract_paired_metric_vectors)
    asr_out = executed_outputs.get("asr_analysis")
    if (
        asr_out is not None
        and asr_out.status == ModuleRunState.COMPLETED
        and isinstance(asr_out.result, AsrAnalysisResult)
    ):
        vectors = extract_paired_metric_vectors(corpus, effective_config)
        if vectors.paired_count != int(asr_out.result.paired_transcript_count):
            raise PipelineExecutionError(
                "figure_data_consistency_error",
                "ASR paired_count disagrees with AsrAnalysisResult.",
            )
        if vectors.paired_count == 0:
            skip_reasons["07_asr_divergence_distribution.png"] = (
                "không có cặp transcript hợp lệ (P = 0)"
            )
        else:
            payloads["07_asr_divergence_distribution"] = {
                "cer_values": list(vectors.cer_values),
                "wer_values": list(vectors.wer_values),
                "length_ratios": list(vectors.length_ratios),
                "cer_severity_bins": list(
                    effective_config.asr_analysis.cer_severity_bins
                ),
                "extreme_length_ratio_min": float(
                    effective_config.asr_analysis.extreme_length_ratio_min
                ),
                "extreme_length_ratio_max": float(
                    effective_config.asr_analysis.extreme_length_ratio_max
                ),
            }
    else:
        reason = (
            asr_out.reason
            if (asr_out is not None and asr_out.reason)
            else "asr_analysis bị bỏ qua"
        )
        skip_reasons["07_asr_divergence_distribution.png"] = reason

    # Hình 08 (topic_discovery — khử lặp metric cấp (model, K) từ bảng dài)
    td_out = executed_outputs.get("topic_discovery")
    if (
        td_out is not None
        and td_out.status == ModuleRunState.COMPLETED
        and isinstance(td_out.result, TopicDiscoveryResult)
    ):
        td_res = td_out.result
        if not td_res.k_values_evaluated:
            skip_reasons["08_topic_k_selection_and_sizes.png"] = (
                "không có giá trị K khả thi nào được đánh giá"
            )
        else:
            sel_df = td_out.tables.get("topic_model_selection.csv")
            if sel_df is None:
                raise PipelineExecutionError(
                    "figure_data_consistency_error",
                    "Completed topic_discovery is missing topic_model_selection.csv for fig 08.",
                )
            model_level_metrics: dict[tuple[str, int], dict[str, float | None]] = {}
            topic_sizes: dict[tuple[str, int], dict[int, int]] = {}
            unassigned_counts: dict[tuple[str, int], int] = {}
            model_statuses: dict[tuple[str, int], str] = {}
            n_fit_val = 0
            for (model_name, k_raw), grp in sel_df.groupby(["model", "k"], sort=True):
                key = (str(model_name), int(k_raw))
                statuses = {str(x) for x in grp["status"].tolist()}
                if len(statuses) != 1:
                    raise PipelineExecutionError(
                        "figure_data_consistency_error",
                        f"Inconsistent status values across rows for {key}.",
                    )
                st = next(iter(statuses))
                model_statuses[key] = st

                metric_vals = [
                    None if pd.isna(v) else float(v)
                    for v in grp["metric_value"].tolist()
                ]
                if (
                    len({round(v, 12) if v is not None else None for v in metric_vals})
                    > 1
                ):
                    raise PipelineExecutionError(
                        "figure_data_consistency_error",
                        f"Inconsistent model-level metric_value across topic rows for {key}.",
                    )
                stab_vals = [
                    None if pd.isna(v) else float(v)
                    for v in grp["stability_hungarian"].tolist()
                ]
                if (
                    len({round(v, 12) if v is not None else None for v in stab_vals})
                    > 1
                ):
                    raise PipelineExecutionError(
                        "figure_data_consistency_error",
                        f"Inconsistent stability_hungarian across topic rows for {key}.",
                    )
                model_level_metrics[key] = {
                    "metric_value": metric_vals[0] if metric_vals else None,
                    "stability_hungarian": stab_vals[0] if stab_vals else None,
                }
                if st != "skipped":
                    n_fit_vals = {
                        int(v) for v in grp["n_fit"].tolist() if not pd.isna(v)
                    }
                    if len(n_fit_vals) == 1:
                        n_fit_val = next(iter(n_fit_vals))
                    un_vals = {
                        0 if pd.isna(v) else int(v)
                        for v in grp["unassigned_count"].tolist()
                    }
                    unassigned_counts[key] = next(iter(un_vals)) if un_vals else 0
                    topic_sizes[key] = {
                        int(r["topic_no"]): int(r["topic_size"])
                        for r in grp.to_dict(orient="records")
                        if not pd.isna(r["topic_no"]) and not pd.isna(r["topic_size"])
                    }
            payloads["08_topic_k_selection_and_sizes"] = {
                "k_values_evaluated": list(td_res.k_values_evaluated),
                "k_values_skipped": list(td_res.k_values_skipped),
                "model_level_metrics": model_level_metrics,
                "topic_sizes": topic_sizes,
                "unassigned_counts": unassigned_counts,
                "model_statuses": model_statuses,
                "n_fit": n_fit_val,
                "clusters_used": int(td_res.clusters_used),
            }
    else:
        reason = (
            td_out.reason
            if (td_out is not None and td_out.reason)
            else "topic_discovery bị bỏ qua"
        )
        skip_reasons["08_topic_k_selection_and_sizes.png"] = reason

    return payloads, skip_reasons, supplementary_notes


def _default_report_only_target_rel(
    source_dir_resolved: Path, effective_root: Path
) -> str:
    """Quy ước mặc định đích `--report-only`: thư mục anh em `<tên_nguồn>_report` dưới `artifacts/reports/`."""
    reports_root = (effective_root / "artifacts" / "reports").resolve(strict=False)
    rel_src = source_dir_resolved.relative_to(reports_root)
    sibling_name = f"{rel_src.name}_report"
    if len(rel_src.parts) > 1:
        return f"artifacts/reports/{'/'.join(rel_src.parts[:-1])}/{sibling_name}"
    return f"artifacts/reports/{sibling_name}"


def run_eda_pipeline(
    config: AnalysisConfig,
    *,
    modules: Sequence[str] | None = None,
    dry_run: bool = False,
    report_only: bool = False,
    from_artifacts: Path | str | None = None,
    output_dir: Path | str | None = None,
    allow_trial_input: bool = False,
    force_overwrite: bool = False,
    repo_root: Path | str | None = None,
    topic_stopwords_file: Path | str | None = None,
    topic_templates_file: Path | str | None = None,
) -> EdaPipelineRunResult:
    """Điều phối chạy phân tích EDA Giai đoạn 03 cho 4 chế độ `dry_run`, `partial`, `full`, `report_only`."""
    if not isinstance(config, AnalysisConfig):
        raise PipelineSelectionError(
            "invalid_config",
            "config must be a validated AnalysisConfig instance.",
        )

    if report_only and dry_run:
        raise PipelineSelectionError(
            "conflicting_modes",
            "Cannot combine report_only with dry_run.",
            exit_code=2,
        )
    if report_only and modules is not None:
        raise PipelineSelectionError(
            "conflicting_modes",
            "Cannot combine report_only with explicit --modules selection.",
            exit_code=2,
        )
    if report_only and from_artifacts is None:
        raise PipelineSelectionError(
            "missing_from_artifacts",
            "report_only mode requires --from-artifacts pointing to a complete artifact directory.",
            exit_code=2,
        )
    if not report_only and from_artifacts is not None:
        raise PipelineSelectionError(
            "unexpected_from_artifacts",
            "--from-artifacts is only valid together with --report-only.",
            exit_code=2,
        )

    # Khóa bản sao bất biến của cấu hình trước mọi I/O và trước khi gọi bất kỳ runner nào.
    effective_config = config.model_copy(deep=True)
    if output_dir is not None:
        effective_config.paths.output_dir = str(output_dir)
    effective_output_dir_rel = effective_config.paths.output_dir
    effective_seed = effective_config.seed
    safe_config = effective_config.to_safe_snapshot()
    config_snapshot_sha256 = compute_config_snapshot_sha256(safe_config)

    effective_root = (
        Path(repo_root).resolve(strict=False)
        if repo_root is not None
        else REPO_ROOT.resolve(strict=False)
    )

    # ------------------------------------------------------------------
    # Chế độ REPORT-ONLY (Kiểm tra 4 lớp, dựng lại Markdown, sao chép byte bất biến)
    # ------------------------------------------------------------------
    if report_only:
        if not effective_config.reporting.export_json:
            raise PipelineSelectionError(
                "json_export_required",
                "reporting.export_json must be true for report_only mode.",
                exit_code=2,
            )
        if not effective_config.reporting.export_markdown:
            raise PipelineSelectionError(
                "markdown_export_disabled_in_config",
                "reporting.export_markdown must be true to regenerate Markdown in report_only mode.",
                exit_code=2,
            )
        assert from_artifacts is not None
        try:
            resolved_src = validate_source_artifacts_dir(
                from_artifacts, repo_root=effective_root
            )
            target_arg: str | Path = (
                output_dir
                if output_dir is not None
                else _default_report_only_target_rel(resolved_src, effective_root)
            )
            resolved_src, resolved_dst = validate_report_only_dirs(
                from_artifacts,
                target_arg,
                repo_root=effective_root,
                is_trial_input=False,
            )
        except ReportExportError as exc:
            raise PipelineSelectionError(
                exc.error_code, exc.message, exit_code=2
            ) from None

        # Lớp 1: đọc đĩa đúng một lần và xác minh trọn bộ nguồn thành một snapshot bất biến.
        snapshot = _load_and_verify_manifest_bundle_snapshot(
            resolved_src / MANIFEST_FILENAME,
            repo_root=effective_root,
        )
        source_manifest = snapshot.manifest
        source_summary = snapshot.summary
        source_meta = snapshot.run_metadata
        source_artifacts = snapshot.artifacts_by_path
        if not source_summary.safe_config.export_markdown:
            raise ReportExportError(
                "markdown_export_disabled_in_source",
                "Source artifact bundle was produced with export_markdown=False and cannot be republished as Markdown.",
            )
        # Re-check trial target guard once source trial flag is verified.
        if source_summary.is_trial_input:
            try:
                resolved_src, resolved_dst = validate_report_only_dirs(
                    from_artifacts,
                    target_arg,
                    repo_root=effective_root,
                    is_trial_input=True,
                )
            except ReportExportError as exc:
                raise PipelineSelectionError(
                    exc.error_code, exc.message, exit_code=2
                ) from None

        # Lớp 2: nạp và kiểm chứng Phase 02 đúng một lần.
        corpus = load_verified_corpus(
            effective_config,
            repo_root=effective_root,
            allow_trial_input=allow_trial_input,
        )
        forbidden_source_values = _extract_forbidden_source_values(corpus)

        # Kiểm định lại rò rỉ dữ liệu nguồn trong RAM trên đúng snapshot (0 lần đọc lại đĩa).
        _verify_snapshot_forbidden_values_in_memory(snapshot, forbidden_source_values)

        # So sánh Lớp 2 (Input) & Lớp 3 (Config) TRƯỚC khi băm luồng audio ở Lớp 4 để tránh I/O vô ích.
        _check_reuse_layers_2_to_4(
            source_manifest,
            expected_input_fingerprints=corpus.input_fingerprints,
            expected_config_sha256=config_snapshot_sha256,
        )
        if source_summary.safe_config != safe_config:
            raise ReportExportError(
                "config_mismatch",
                "Layer 3 failed: SafeAnalysisConfigSnapshot differs from artifact bundle.",
            )

        # Lớp 4: tính lại trực tiếp toàn bộ resource_fingerprints từ đĩa/môi trường.
        live_resource_fps = _recompute_live_resource_fingerprints_for_reuse(
            source_summary=source_summary,
            source_artifacts=source_artifacts,
            corpus=corpus,
            effective_config=effective_config,
            effective_root=effective_root,
            topic_stopwords_file=topic_stopwords_file,
            topic_templates_file=topic_templates_file,
        )

        # Cổng quyết định tái sử dụng 4 lớp duy nhất (dùng chung với API, tái dùng snapshot đã xác minh).
        can_reuse_artifacts(
            resolved_src / MANIFEST_FILENAME,
            expected_input_fingerprints=corpus.input_fingerprints,
            expected_config_sha256=config_snapshot_sha256,
            expected_resource_fingerprints=live_resource_fps,
            expected_safe_config=safe_config,
            repo_root=effective_root,
            forbidden_source_values=forbidden_source_values,
            raise_on_mismatch=True,
            _preloaded_snapshot=snapshot,
        )

        # Chuẩn bị artifact bất biến (trừ manifest và markdown cũ).
        immutable_payloads = {
            rel_path: entry
            for rel_path, entry in source_artifacts.items()
            if rel_path not in (MANIFEST_FILENAME, REPORT_MARKDOWN_FILENAME)
        }
        verified_figures: list[GeneratedFigure] = []
        spec_by_fname = {
            fn: (mod, title) for _, fn, mod, title in CANONICAL_FIGURE_SPECS
        }
        for rel_path in sorted(immutable_payloads):
            if immutable_payloads[rel_path][1] == "figure":
                fname = PurePosixPath(rel_path).name
                src_mod, f_title = spec_by_fname.get(fname, ("", fname))
                verified_figures.append(
                    GeneratedFigure(
                        filename=fname,
                        path=resolved_dst / FIGURES_DIRNAME / fname,
                        description="Tái sử dụng nguyên vẹn từ bộ kết quả đã xác minh 4 lớp.",
                        source_module=src_mod,
                        title=f_title,
                    )
                )
        available_tables = sorted(
            PurePosixPath(rel_path).name
            for rel_path, entry in immutable_payloads.items()
            if entry[1] == "table"
        )
        available_manual_files = sorted(
            PurePosixPath(rel_path).name
            for rel_path, entry in immutable_payloads.items()
            if entry[1] == "manual_review"
        )
        rebuilt_md = build_eda_markdown_report(
            source_summary,
            source_meta,
            public_tables=snapshot.loaded_tables_by_cf,
            generated_figures=verified_figures,
            figure_skip_reasons=infer_figure_skip_reasons_from_summary(source_summary),
            available_table_files=available_tables,
            available_manual_review_files=available_manual_files,
            mode_label="report_only",
            source_run_id=source_manifest.run_id,
            forbidden_values=forbidden_source_values,
        )

        new_manifest = publish_eda_outputs(
            summary=source_summary,
            tables={},
            manual_review_tables={},
            markdown_report=rebuilt_md,
            run_metadata=source_meta,
            output_dir=target_arg,
            force_overwrite=force_overwrite,
            repo_root=effective_root,
            forbidden_source_values=forbidden_source_values,
            immutable_artifacts=immutable_payloads,
            allow_preserved_review_status=True,
            is_trial_input=source_summary.is_trial_input,
        )
        executed_names = tuple(
            rec.module_name
            for rec in source_summary.module_executions
            if rec.status == ModuleRunState.COMPLETED
        )
        skipped_names = tuple(
            rec.module_name
            for rec in source_summary.module_executions
            if rec.status == ModuleRunState.SKIPPED
        )
        return EdaPipelineRunResult(
            mode="report_only",
            technical_status=source_summary.technical_status,
            review_status=source_summary.review_status,
            run_id=source_summary.run_id,
            executed_modules=executed_names,
            skipped_modules=skipped_names,
            not_run_modules=(),
            output_dir=resolved_dst,
            summary=source_summary,
            run_metadata=source_meta,
            manifest=new_manifest,
            dry_run_plan=None,
            figures=tuple(verified_figures),
        )

    is_partial_mode = modules is not None
    active_registry = _get_active_module_registry()
    selected_modules = _resolve_module_selection(
        effective_config,
        modules,
        active_registry,
        dry_run=dry_run,
    )

    if not dry_run and not effective_config.reporting.export_json:
        raise PipelineSelectionError(
            "json_export_required",
            "reporting.export_json must be true to publish verified EDA artifacts.",
            exit_code=2,
        )

    if (topic_stopwords_file is not None or topic_templates_file is not None) and (
        dry_run or "topic_discovery" not in selected_modules
    ):
        raise PipelineSelectionError(
            "topic_resources_without_topic_discovery",
            "Optional topic discovery resource flags require running 'topic_discovery' in execution mode.",
            exit_code=2,
        )

    run_registry = dict(active_registry)
    if run_registry.get("audio_stats") is _run_audio_stats_module:
        run_registry["audio_stats"] = functools.partial(
            _run_audio_stats_module, repo_root=effective_root
        )

    # Xác thực đích xuất trước mọi I/O dữ liệu nặng.
    if dry_run:
        resolved_output_dir: Path | None = None
    elif is_partial_mode:
        try:
            resolved_output_dir = validate_partial_output_dir(
                effective_output_dir_rel, repo_root=effective_root
            )
        except ReportExportError as exc:
            raise PipelineSelectionError(
                exc.error_code, exc.message, exit_code=2
            ) from None
    else:
        missing_active = [
            name for name in ACTIVE_ANALYSIS_MODULES if name not in active_registry
        ]
        if missing_active:
            raise PipelineSelectionError(
                "incomplete_module_registry",
                "Full mode requires all 7 active analysis modules to be registered.",
                exit_code=2,
            )
        try:
            resolved_output_dir = validate_full_output_dir(
                effective_output_dir_rel,
                repo_root=effective_root,
                is_trial_input=False,
            )
        except ReportExportError as exc:
            raise PipelineSelectionError(
                exc.error_code, exc.message, exit_code=2
            ) from None

    # Nạp corpus đã kiểm định checksum đúng một lần duy nhất cho lượt chạy.
    corpus = load_verified_corpus(
        effective_config,
        repo_root=effective_root,
        allow_trial_input=allow_trial_input,
    )

    # Chặn lượt chạy trial ghi vào thư mục chính thức `artifacts/reports/eda_v1/`.
    if not dry_run and not is_partial_mode and corpus.input_fingerprints.is_trial_input:
        try:
            resolved_output_dir = validate_full_output_dir(
                effective_output_dir_rel,
                repo_root=effective_root,
                is_trial_input=True,
            )
        except ReportExportError as exc:
            raise PipelineSelectionError(
                exc.error_code, exc.message, exit_code=2
            ) from None

    if dry_run:
        dry_plan = DryRunPlan(
            record_count=len(corpus.records),
            cluster_count=corpus.summary_report.deduplication.total_clusters,
            phase02_schema_version=corpus.input_fingerprints.phase02_schema_version,
            is_trial_input=corpus.input_fingerprints.is_trial_input,
            registered_modules=tuple(
                name for name in ACTIVE_ANALYSIS_MODULES if name in active_registry
            ),
            planned_modules=selected_modules,
            excluded_modules=EXCLUDED_SCOPE_MODULES,
            output_dir=effective_output_dir_rel,
        )
        not_run = tuple(
            name for name in ACTIVE_ANALYSIS_MODULES if name not in selected_modules
        )
        return EdaPipelineRunResult(
            mode="dry_run",
            technical_status=None,
            review_status=None,
            run_id=None,
            executed_modules=(),
            skipped_modules=EXCLUDED_SCOPE_MODULES,
            not_run_modules=not_run,
            output_dir=None,
            dry_run_plan=dry_plan,
        )

    forbidden_source_values = _extract_forbidden_source_values(corpus)
    started_at_utc = datetime.now(UTC)
    run_id = f"run_{started_at_utc.strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"

    executed_outputs: dict[str, ModuleRunOutput] = {}
    executed_durations: dict[str, float] = {}
    merged_tables: dict[str, pd.DataFrame] = {}
    merged_table_schemas: dict[str, PublicTableSchema] = {}
    merged_manual_review_tables: dict[str, pd.DataFrame] = {}
    seen_public_table_names_cf: set[str] = set()
    seen_review_table_names_cf: set[str] = set()
    collected_warnings: list[str] = []

    for module_name in selected_modules:
        runner = run_registry[module_name]
        isolated_df = corpus.dataframe_copy()
        runner_config = effective_config.model_copy(deep=True)
        topic_resources_snapshot: TopicResourceSnapshot | None = None
        t_start = time.monotonic()
        try:
            if module_name == "token_analysis":
                _resolve_runner_relative_tokenizer_paths(runner_config, effective_root)
            if module_name == "topic_discovery":
                topic_resources_snapshot = load_topic_resources(
                    use_vietnamese_word_segmentation=runner_config.topic_discovery.use_vietnamese_word_segmentation,
                    stopwords_file=topic_stopwords_file,
                    templates_file=topic_templates_file,
                    repo_root=effective_root,
                )
                if runner is _run_topic_discovery_module:
                    raw_output = _run_topic_discovery_module(
                        corpus,
                        runner_config,
                        isolated_df,
                        repo_root=effective_root,
                        stopwords_file=topic_stopwords_file,
                        templates_file=topic_templates_file,
                        resources=topic_resources_snapshot,
                    )
                else:
                    raw_output = runner(corpus, runner_config, isolated_df)
            else:
                raw_output = runner(corpus, runner_config, isolated_df)
        except CorpusStatsError as exc:
            if (
                module_name == "corpus_stats"
                and isinstance(exc.error_code, str)
                and exc.error_code in ALLOWED_CORPUS_STATS_ERROR_CODES
            ):
                raise PipelineExecutionError(
                    exc.error_code,
                    "Corpus statistics failed input contract or summary validation.",
                    exit_code=1,
                ) from None
            raise PipelineExecutionError(
                "module_execution_failed",
                f"Analysis module {module_name!r} raised an unexpected error during execution.",
                exit_code=1,
            ) from None
        except TranscriptStatsError as exc:
            if (
                module_name == "transcript_stats"
                and isinstance(exc.error_code, str)
                and exc.error_code in ALLOWED_TRANSCRIPT_STATS_ERROR_CODES
            ):
                raise PipelineExecutionError(
                    exc.error_code,
                    "Transcript statistics failed input contract or distribution validation.",
                    exit_code=1,
                ) from None
            raise PipelineExecutionError(
                "module_execution_failed",
                f"Analysis module {module_name!r} raised an unexpected error during execution.",
                exit_code=1,
            ) from None
        except (TokenizerUnavailableError, TokenAnalysisContractError) as exc:
            if (
                module_name == "token_analysis"
                and isinstance(exc.error_code, str)
                and exc.error_code in ALLOWED_TOKEN_ANALYSIS_ERROR_CODES
            ):
                raise PipelineExecutionError(
                    exc.error_code,
                    "Token analysis failed offline tokenizer resource or contract validation.",
                    exit_code=1,
                ) from None
            raise PipelineExecutionError(
                "module_execution_failed",
                f"Analysis module {module_name!r} raised an unexpected error during execution.",
                exit_code=1,
            ) from None
        except DedupAuditError as exc:
            if (
                module_name == "dedup_audit"
                and isinstance(exc.error_code, str)
                and exc.error_code in _ALLOWED_DEDUP_AUDIT_ERROR_CODES
            ):
                raise PipelineExecutionError(
                    exc.error_code,
                    "Deduplication audit failed input contract or configuration validation.",
                    exit_code=1,
                ) from None
            raise PipelineExecutionError(
                "module_execution_failed",
                f"Analysis module {module_name!r} raised an unexpected error during execution.",
                exit_code=1,
            ) from None
        except AudioStatsError as exc:
            if (
                module_name == "audio_stats"
                and isinstance(exc.error_code, str)
                and exc.error_code in ALLOWED_AUDIO_STATS_ERROR_CODES
            ):
                raise PipelineExecutionError(
                    exc.error_code,
                    "Audio statistics failed input contract, path safety, or configuration validation.",
                    exit_code=1,
                ) from None
            raise PipelineExecutionError(
                "module_execution_failed",
                f"Analysis module {module_name!r} raised an unexpected error during execution.",
                exit_code=1,
            ) from None
        except AsrAnalysisError as exc:
            if (
                module_name == "asr_analysis"
                and isinstance(exc.error_code, str)
                and exc.error_code in ALLOWED_ASR_ANALYSIS_ERROR_CODES
            ):
                raise PipelineExecutionError(
                    exc.error_code,
                    "ASR analysis failed input contract or configuration validation.",
                    exit_code=1,
                ) from None
            raise PipelineExecutionError(
                "module_execution_failed",
                f"Analysis module {module_name!r} raised an unexpected error during execution.",
                exit_code=1,
            ) from None
        except TopicDiscoveryError as exc:
            if (
                module_name == "topic_discovery"
                and isinstance(exc.error_code, str)
                and exc.error_code in ALLOWED_TOPIC_DISCOVERY_ERROR_CODES
            ):
                raise PipelineExecutionError(
                    exc.error_code,
                    "Topic discovery failed input contract, resource validation, or configuration check.",
                    exit_code=1,
                ) from None
            raise PipelineExecutionError(
                "module_execution_failed",
                f"Analysis module {module_name!r} raised an unexpected error during execution.",
                exit_code=1,
            ) from None
        except Exception:  # noqa: BLE001 — Chặn mọi ngoại lệ từ runner (kể cả PipelineExecutionError tùy ý) để không rò rỉ dữ liệu/mã/exit_code; giữ nguyên KeyboardInterrupt
            raise PipelineExecutionError(
                "module_execution_failed",
                f"Analysis module {module_name!r} raised an unexpected error during execution.",
                exit_code=1,
            ) from None
        elapsed_sec = max(0.0, time.monotonic() - t_start)

        validated_output = _validate_module_run_output(
            module_name, raw_output, forbidden_values=forbidden_source_values
        )
        # Bổ sung fingerprint trạng thái PyVi cho `transcript_stats` trong full mode (R4).
        if (
            not is_partial_mode
            and module_name == "transcript_stats"
            and validated_output.status == ModuleRunState.COMPLETED
            and active_registry.get("transcript_stats") is _run_transcript_stats_module
            and any(
                sp.enabled and sp.word_segmentation == "pyvi"
                for sp in effective_config.token_analysis.models
            )
        ):
            _, _, pyvi_rt_sha = _compute_pyvi_runtime_digest()
            updated_ts_fps = dict(validated_output.resource_fingerprints)
            updated_ts_fps["pyvi_runtime"] = pyvi_rt_sha
            validated_output = ModuleRunOutput(
                result=validated_output.result,
                status=validated_output.status,
                reason=validated_output.reason,
                tables=validated_output.tables,
                manual_review_tables=validated_output.manual_review_tables,
                resource_fingerprints=updated_ts_fps,
                warnings=validated_output.warnings,
                public_table_schemas=validated_output.public_table_schemas,
                _internal_evidence=validated_output._internal_evidence,
            )
        # Bổ sung fingerprint nội dung nguồn audio (đọc theo luồng, không probe lại) cho full mode.
        if (
            not is_partial_mode
            and module_name == "audio_stats"
            and validated_output.status == ModuleRunState.COMPLETED
            and active_registry.get("audio_stats") is _run_audio_stats_module
        ):
            try:
                audio_content_sha = _compute_eligible_audio_content_sha256(
                    corpus, effective_config, effective_root=effective_root
                )
            except AudioStatsError:
                raise PipelineExecutionError(
                    "unsafe_raw_data_dir",
                    "Audio content fingerprinting failed path safety verification.",
                    exit_code=1,
                ) from None
            updated_fps = dict(validated_output.resource_fingerprints)
            updated_fps["eligible_audio_content_sha256"] = audio_content_sha
            validated_output = ModuleRunOutput(
                result=validated_output.result,
                status=validated_output.status,
                reason=validated_output.reason,
                tables=validated_output.tables,
                manual_review_tables=validated_output.manual_review_tables,
                resource_fingerprints=updated_fps,
                warnings=validated_output.warnings,
                public_table_schemas=validated_output.public_table_schemas,
                _internal_evidence=validated_output._internal_evidence,
            )
        if (
            module_name == "asr_analysis"
            and validated_output.status == ModuleRunState.COMPLETED
        ):
            _validate_asr_output_against_corpus(
                corpus=corpus,
                effective_config=effective_config,
                validated_output=validated_output,
            )
        if (
            module_name == "topic_discovery"
            and validated_output.status == ModuleRunState.COMPLETED
        ):
            _validate_topic_output_against_corpus(
                corpus=corpus,
                effective_config=effective_config,
                validated_output=validated_output,
                effective_root=effective_root,
                topic_stopwords_file=topic_stopwords_file,
                topic_templates_file=topic_templates_file,
                executed_outputs=executed_outputs,
                topic_resources=topic_resources_snapshot,
            )
        for raw_tbl_name, df in validated_output.tables.items():
            try:
                norm_csv = validate_table_name(
                    raw_tbl_name,
                    bucket=TABLES_DIRNAME,
                    forbidden_values=forbidden_source_values,
                )
            except ReportExportError as exc:
                raise PipelineExecutionError(
                    exc.error_code, exc.message, exit_code=1
                ) from None
            key_cf = norm_csv.casefold()
            if key_cf in seen_public_table_names_cf:
                raise PipelineExecutionError(
                    "table_name_collision",
                    "Duplicate public table name emitted across modules.",
                )
            seen_public_table_names_cf.add(key_cf)
            merged_tables[norm_csv] = df
            if norm_csv in validated_output.public_table_schemas:
                merged_table_schemas[norm_csv] = validated_output.public_table_schemas[
                    norm_csv
                ]

        for raw_rev_name, df in validated_output.manual_review_tables.items():
            try:
                norm_csv = validate_table_name(
                    raw_rev_name,
                    bucket=MANUAL_REVIEW_DIRNAME,
                    forbidden_values=forbidden_source_values,
                )
            except ReportExportError as exc:
                raise PipelineExecutionError(
                    exc.error_code, exc.message, exit_code=1
                ) from None
            key_cf = norm_csv.casefold()
            if key_cf in seen_review_table_names_cf:
                raise PipelineExecutionError(
                    "table_name_collision",
                    "Duplicate manual_review table name emitted across modules.",
                )
            seen_review_table_names_cf.add(key_cf)
            merged_manual_review_tables[norm_csv] = df

        executed_outputs[module_name] = validated_output
        executed_durations[module_name] = elapsed_sec
        collected_warnings.extend(validated_output.warnings)

    module_executions: list[ModuleExecutionRecord] = []
    executed_names: list[str] = []
    skipped_names: list[str] = []
    not_run_names: list[str] = []
    result_kwargs: dict[str, ActiveModuleResultModel | None] = {
        name: None for name in CANONICAL_ANALYSIS_MODULES
    }

    for module_name in CANONICAL_ANALYSIS_MODULES:
        if module_name in EXCLUDED_SCOPE_MODULES:
            skipped_names.append(module_name)
            module_executions.append(
                ModuleExecutionRecord(
                    module_name=module_name,
                    status=ModuleRunState.SKIPPED,
                    duration_sec=None,
                    reason=EXCLUDED_SCOPE_REASON,
                    resource_fingerprints={},
                )
            )
            continue

        if module_name in executed_outputs:
            out = executed_outputs[module_name]
            result_kwargs[module_name] = out.result
            module_executions.append(
                ModuleExecutionRecord(
                    module_name=module_name,
                    status=out.status,
                    duration_sec=executed_durations[module_name],
                    reason=out.reason,
                    resource_fingerprints=dict(out.resource_fingerprints),
                )
            )
            if out.status == ModuleRunState.COMPLETED:
                executed_names.append(module_name)
            else:
                skipped_names.append(module_name)
            continue

        # Trong full mode, module bị tắt trong YAML được ghi SKIPPED có lý do (không để NOT_RUN).
        if not is_partial_mode and not getattr(
            effective_config.enabled_modules, module_name
        ):
            skipped_names.append(module_name)
            module_executions.append(
                ModuleExecutionRecord(
                    module_name=module_name,
                    status=ModuleRunState.SKIPPED,
                    duration_sec=None,
                    reason="disabled_in_config",
                    resource_fingerprints={},
                )
            )
            continue

        not_run_names.append(module_name)
        if module_name not in active_registry:
            not_run_reason = "module_not_registered"
        elif modules is not None:
            not_run_reason = "not_selected_for_partial_run"
        else:
            not_run_reason = "disabled_in_config"

        module_executions.append(
            ModuleExecutionRecord(
                module_name=module_name,
                status=ModuleRunState.NOT_RUN,
                duration_sec=None,
                reason=not_run_reason,
                resource_fingerprints={},
            )
        )

    if not is_partial_mode and not executed_names:
        raise PipelineExecutionError(
            "no_completed_modules",
            "Full EDA run did not complete any active analysis module; refusing to publish an empty complete report.",
            exit_code=1,
        )

    completed_at_utc = max(datetime.now(UTC), started_at_utc)
    tech_status = (
        TechnicalStatus.PARTIAL if is_partial_mode else TechnicalStatus.COMPLETE
    )

    summary = EdaSummaryReport(
        eda_schema_version=EDA_SCHEMA_VERSION,
        run_id=run_id,
        technical_status=tech_status,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=corpus.input_fingerprints.is_trial_input,
        input_fingerprints=corpus.input_fingerprints,
        safe_config=safe_config,
        module_executions=module_executions,
        corpus_stats=result_kwargs["corpus_stats"],  # type: ignore[arg-type]
        transcript_stats=result_kwargs["transcript_stats"],  # type: ignore[arg-type]
        token_analysis=result_kwargs["token_analysis"],  # type: ignore[arg-type]
        audio_stats=result_kwargs["audio_stats"],  # type: ignore[arg-type]
        dedup_audit=result_kwargs["dedup_audit"],  # type: ignore[arg-type]
        category_audit=None,
        asr_analysis=result_kwargs["asr_analysis"],  # type: ignore[arg-type]
        topic_discovery=result_kwargs["topic_discovery"],  # type: ignore[arg-type]
        warnings=collected_warnings,
    )

    run_metadata = RunMetadata(
        run_id=run_id,
        started_at_utc=started_at_utc,
        completed_at_utc=completed_at_utc,
        eda_pipeline_version=EDA_PIPELINE_VERSION,
        eda_schema_version=EDA_SCHEMA_VERSION,
        seed=effective_seed,
        git_commit=_resolve_git_commit(effective_root),
        input_fingerprints=corpus.input_fingerprints,
        safe_config=safe_config,
        config_snapshot_sha256=config_snapshot_sha256,
        module_executions=module_executions,
    )

    if is_partial_mode:
        manifest = publish_partial_outputs(
            summary=summary,
            run_metadata=run_metadata,
            tables=merged_tables,
            manual_review_tables=merged_manual_review_tables,
            output_dir=effective_output_dir_rel,
            force_overwrite=force_overwrite,
            repo_root=effective_root,
            table_schemas=merged_table_schemas or None,
            forbidden_source_values=forbidden_source_values,
        )
        return EdaPipelineRunResult(
            mode="partial",
            technical_status=summary.technical_status,
            review_status=summary.review_status,
            run_id=summary.run_id,
            executed_modules=tuple(executed_names),
            skipped_modules=tuple(skipped_names),
            not_run_modules=tuple(not_run_names),
            output_dir=resolved_output_dir,
            summary=summary,
            run_metadata=run_metadata,
            manifest=manifest,
            dry_run_plan=None,
        )

    # Full mode: chuẩn bị dữ liệu hình trong RAM, vẽ PNG trong staging, dựng Markdown & công bố nguyên tử.
    figure_payloads, figure_skip_reasons, supplementary_notes = (
        _prepare_figure_payloads(
            corpus=corpus,
            effective_config=effective_config,
            effective_root=effective_root,
            executed_outputs=executed_outputs,
        )
    )
    published_figures: list[GeneratedFigure] = []

    def _render_into_stage(figures_stage_dir: Path) -> list[GeneratedFigure]:
        return render_all_figures(
            figure_payloads,
            figures_stage_dir,
            effective_config.visualization,
        )

    def _build_md(
        staged_figs: Sequence[GeneratedFigure], avail_tables: Collection[str]
    ) -> str:
        avail_manual = sorted(
            name
            for name, df in merged_manual_review_tables.items()
            if effective_config.reporting.export_manual_review_bundles and len(df) > 0
        )
        return build_eda_markdown_report(
            summary,
            run_metadata,
            public_tables=merged_tables,
            generated_figures=staged_figs,
            figure_skip_reasons=figure_skip_reasons,
            available_table_files=avail_tables,
            available_manual_review_files=avail_manual,
            supplementary_notes=supplementary_notes,
            mode_label="full",
            forbidden_values=forbidden_source_values,
        )

    manifest = publish_eda_outputs(
        summary=summary,
        tables=merged_tables,
        manual_review_tables=merged_manual_review_tables,
        markdown_report=None,
        run_metadata=run_metadata,
        output_dir=effective_output_dir_rel,
        force_overwrite=force_overwrite,
        repo_root=effective_root,
        table_schemas=merged_table_schemas or None,
        forbidden_source_values=forbidden_source_values,
        figure_renderer=_render_into_stage,
        markdown_builder=_build_md
        if effective_config.reporting.export_markdown
        else None,
        rendered_figures_out=published_figures,
        is_trial_input=summary.is_trial_input,
    )

    return EdaPipelineRunResult(
        mode="full",
        technical_status=summary.technical_status,
        review_status=summary.review_status,
        run_id=summary.run_id,
        executed_modules=tuple(executed_names),
        skipped_modules=tuple(skipped_names),
        not_run_modules=tuple(not_run_names),
        output_dir=resolved_output_dir,
        summary=summary,
        run_metadata=run_metadata,
        manifest=manifest,
        dry_run_plan=None,
        figures=tuple(published_figures),
    )
