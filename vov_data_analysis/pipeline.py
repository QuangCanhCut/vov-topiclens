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
import subprocess
import time
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal, Protocol

import pandas as pd
from pydantic import ValidationError

from vov_data_analysis.asr_analysis import (
    ALLOWED_ASR_ANALYSIS_ERROR_CODES,
    ASR_MANUAL_REVIEW_COLUMNS,
    ASR_MANUAL_REVIEW_TABLE_NAME,
    AsrAnalysisError,
    analyze_asr_and_transcript_quality,
    build_aligned_excerpts,
    classify_cer_stratum,
    select_manual_review_samples,
    validate_cer_severity_bins,
)
from vov_data_analysis.audio_stats import (
    ALLOWED_AUDIO_STATS_ERROR_CODES,
    AudioStatsError,
    analyze_audio_stats,
)
from vov_data_analysis.config import REPO_ROOT, AnalysisConfig
from vov_data_analysis.corpus_stats import (
    ALLOWED_CORPUS_STATS_ERROR_CODES,
    CorpusStatsError,
    analyze_corpus_stats,
)
from vov_data_analysis.dedup_audit import (
    CLUSTER_AUDIT_COLUMNS,
    INTERCLUSTER_SUMMARY_COLUMNS,
    DedupAuditError,
    audit_deduplication,
    build_dedup_intercluster_summary_df,
)
from vov_data_analysis.loader import LoadedCorpus, load_verified_corpus
from vov_data_analysis.report import (
    EXCLUDED_SCOPE_REASON,
    MANUAL_REVIEW_DIRNAME,
    TABLES_DIRNAME,
    PublicTableSchema,
    ReportExportError,
    get_canonical_public_table_schema,
    normalize_and_bind_table_schemas,
    publish_partial_outputs,
    validate_diagnostic_code,
    validate_partial_output_dir,
    validate_resource_key,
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
    TokenAnalysisContractError,
    TokenizerUnavailableError,
    _ensure_no_escaping_relative_ancestors,
    analyze_token_lengths,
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
    is_variant_usable,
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
    """Kết quả trả về từ `run_eda_pipeline`, tách rõ `dry_run` và lượt `partial` đã ghi."""

    mode: Literal["dry_run", "partial"]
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


def run_eda_pipeline(
    config: AnalysisConfig,
    *,
    modules: Sequence[str] | None = None,
    dry_run: bool = False,
    report_only: bool = False,
    allow_trial_input: bool = False,
    force_overwrite: bool = False,
    repo_root: Path | str | None = None,
    topic_stopwords_file: Path | str | None = None,
    topic_templates_file: Path | str | None = None,
) -> EdaPipelineRunResult:
    """Điều phối chạy phân tích EDA Giai đoạn 03 từ xác thực lựa chọn tới xuất `partial`."""
    if not isinstance(config, AnalysisConfig):
        raise PipelineSelectionError(
            "invalid_config",
            "config must be a validated AnalysisConfig instance.",
        )

    if report_only:
        raise PipelineSelectionError(
            "report_only_not_implemented",
            "The report_only mode is not implemented in Step 02 (scheduled for Step 09).",
        )

    # Khóa bản sao bất biến của cấu hình trước mọi I/O và trước khi gọi bất kỳ runner nào.
    effective_config = config.model_copy(deep=True)
    effective_output_dir_rel = effective_config.paths.output_dir
    effective_seed = effective_config.seed
    safe_config = effective_config.to_safe_snapshot()
    config_snapshot_sha256 = compute_config_snapshot_sha256(safe_config)

    active_registry = _get_active_module_registry()
    selected_modules = _resolve_module_selection(
        effective_config,
        modules,
        active_registry,
        dry_run=dry_run,
    )

    if (topic_stopwords_file is not None or topic_templates_file is not None) and (
        dry_run or "topic_discovery" not in selected_modules
    ):
        raise PipelineSelectionError(
            "topic_resources_without_topic_discovery",
            "Optional topic discovery resource flags require running 'topic_discovery' in execution mode.",
            exit_code=2,
        )

    effective_root = (
        Path(repo_root).resolve(strict=False)
        if repo_root is not None
        else REPO_ROOT.resolve(strict=False)
    )
    run_registry = dict(active_registry)
    if run_registry.get("audio_stats") is _run_audio_stats_module:
        run_registry["audio_stats"] = functools.partial(
            _run_audio_stats_module, repo_root=effective_root
        )

    # Với lượt chạy thực thi partial, xác thực đích xuất (gồm cấm eda_v1 và alias) trước I/O dữ liệu.
    if not dry_run:
        try:
            resolved_output_dir = validate_partial_output_dir(
                effective_output_dir_rel, repo_root=effective_root
            )
        except ReportExportError as exc:
            raise PipelineSelectionError(
                exc.error_code, exc.message, exit_code=2
            ) from None
    else:
        resolved_output_dir = None

    # Nạp corpus đã kiểm định checksum đúng một lần duy nhất cho lượt chạy.
    corpus = load_verified_corpus(
        effective_config,
        repo_root=effective_root,
        allow_trial_input=allow_trial_input,
    )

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

    completed_at_utc = max(datetime.now(UTC), started_at_utc)

    summary = EdaSummaryReport(
        eda_schema_version=EDA_SCHEMA_VERSION,
        run_id=run_id,
        technical_status=TechnicalStatus.PARTIAL,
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
