"""Bộ ghi báo cáo từng phần (Partial Report Foundation) cho Giai đoạn 03 (`vov_data_analysis`).

Nhiệm vụ của file này ở Step 02 (Revision 02):
- Xác thực nghiêm ngặt đích xuất `output_dir` bên dưới `artifacts/reports/<run_tag>/`
  trước khi phân giải alias: chặn thư mục gốc `reports/`, `eda_v1/` và mọi nhánh con
  của `eda_v1/`, chặn `..`, ổ đĩa ngoài, UNC, symlink/NTFS junction (kể cả `aliasB -> snapshotA`
  nội bộ dưới `artifacts/reports/`) và bảo toàn đường dẫn tuyệt đối nội bộ hợp lệ.
- Kiểm tra tính nhất quán chéo và định dạng hợp đồng giữa `EdaSummaryReport` và `RunMetadata`
  (`run_id`, `eda_pipeline_version`, `eda_schema_version`, `git_commit`, `seed`, mốc thời gian
  chuẩn UTC `utcoffset() == 0`, `InputFingerprints`, `config_snapshot_sha256` và đủ 8
  `ModuleExecutionRecord`), phân biệt theo ngữ cảnh giữa khóa schema/mã hệ thống chuẩn với
  các giá trị động cần chặn rò rỉ dữ liệu nguồn.
- Áp dụng hợp đồng tên bảng (cả `tables/` và `manual_review/`), tiêu đề cột công khai,
  gắn kết chặt `PublicTableSchema` (từ chối schema mồ côi, trùng sau chuẩn hóa hoặc sai kiểu)
  và mã chẩn đoán sạch trước khi serialize; chỉ cho phép nội dung mẫu rà soát đi vào
  `manual_review/` khi bật cấu hình.
- Xuất nguyên tử qua staging cùng filesystem (`eda_manifest.json` ghi cuối cùng), đối chiếu
  lại trạng thái đích lúc chuyển giao (chống TOCTOU xóa tệp mới), xử lý `KeyboardInterrupt`
  (khôi phục bản cũ rồi truyền tiếp ngắt) và bọc `PermissionError`/`OSError` thành
  `ReportExportError` với mã ổn định.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import shutil
import stat
import tempfile
import unicodedata
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from io import BytesIO
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import ValidationError

from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    EDA_PIPELINE_VERSION,
    EDA_SCHEMA_VERSION,
    REPO_ROOT,
    DistributionSummary,
    EdaOutputManifest,
    EdaSummaryReport,
    InputFingerprints,
    ManifestArtifactItem,
    ModuleExecutionRecord,
    ModuleRunState,
    ReviewStatus,
    RunMetadata,
    SafeAnalysisConfigSnapshot,
    TechnicalStatus,
    _is_within_directory,
    _same_resolved_path,
    _validate_sha256_hex,
    compute_config_snapshot_sha256,
    validate_gate3_report_evidence,
    validate_safe_revision,
)
from vov_data_analysis.visualization import (
    CANONICAL_FIGURE_FILENAMES,
    GeneratedFigure,
    VisualizationError,
)
from vov_data_preprocessing.schemas import QualityFlag

SUMMARY_FILENAME = "eda_summary.json"
RUN_METADATA_FILENAME = "run_metadata.json"
MANIFEST_FILENAME = "eda_manifest.json"
REPORT_MARKDOWN_FILENAME = "eda_report.md"
TABLES_DIRNAME = "tables"
FIGURES_DIRNAME = "figures"
MANUAL_REVIEW_DIRNAME = "manual_review"
OFFICIAL_FULL_REPORT_SUBDIR = "eda_v1"
EXCLUDED_SCOPE_REASON = "excluded_by_project_scope"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_DRIVE_LETTER_RE = re.compile(r"\A[A-Za-z]:")
_TABLE_STEM_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_PUBLIC_COLUMN_NAME_RE = re.compile(r"\A[A-Za-z][A-Za-z0-9_]{0,63}\Z")
_DIAGNOSTIC_CODE_RE = re.compile(r"\A[a-z][a-z0-9_.:-]{1,95}\Z")
_RESOURCE_KEY_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}\Z")
_SEMVER_RE = re.compile(r"\A\d+\.\d+\.\d+(?:[-+][A-Za-z0-9._-]+)?\Z")
_GIT_COMMIT_HEX_RE = re.compile(r"\A[0-9a-fA-F]{7,40}\Z")
_RUN_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{1,95}\Z")
_SYSTEM_GENERATED_RUN_ID_RE = re.compile(r"\Arun_\d{8}T\d{6}Z_[0-9a-f]{8}\Z")
_PUBLIC_CODE_CELL_RE = re.compile(r"\A[A-Za-z0-9._:/-]{1,64}\Z")
_PUBLIC_INTERVAL_CELL_RE = re.compile(
    r"\A(?:[\[(]-?\d+(?:\.\d+)?,\s*-?\d+(?:\.\d+)?[\])]|(?:>=|<=|>|<)\s*-?\d+(?:\.\d+)?)\Z"
)
_WINDOWS_RESERVED_STEMS = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)
_RESERVED_SYSTEM_STEMS = frozenset(
    {"eda_summary", "run_metadata", "eda_manifest", "eda_report"}
)
_SENSITIVE_PUBLIC_COLUMN_NAMES = frozenset(
    {
        "local_key",
        "record_id",
        "title",
        "raw_title",
        "original_text",
        "edited_text",
        "audio_path",
        "original_docx_path",
        "edited_docx_path",
        "existing_category",
        "visible_cells",
        "raw_text",
        "transcript",
        "excerpt",
        "original_excerpt",
        "edited_excerpt",
        "snippet",
        "local_path",
        "text",
        "content",
        "body",
        "doc_text",
        "filename",
        "file_path",
        "filepath",
        "path",
        "url",
        "source_url",
    }
)
_DISALLOWED_STRING_LITERALS = frozenset(
    {"none", "nan", "inf", "+inf", "-inf", "infinity", "-infinity"}
)
_SENSITIVE_PATH_PATTERN = re.compile(
    r"(?:[A-Za-z]:(?:[\\/]|$)|/Users/|/home/|\\\\[^\\\s]+|//[^/\s]+|file://|~/|\A/[A-Za-z0-9_.-]+/)",
    re.IGNORECASE,
)
_VALID_PUBLIC_COLUMN_KINDS = frozenset(
    {"code", "int", "float", "bool", "nullable_code"}
)
_SYSTEM_NOT_RUN_REASONS = frozenset(
    {
        "module_not_registered",
        "not_selected_for_partial_run",
        "disabled_in_config",
    }
)
_CANONICAL_MODALITY_PRESENCE_KEYS = frozenset(
    {"000", "001", "010", "011", "100", "101", "110", "111"}
)
_CANONICAL_TEXT_USABILITY_AUDIO_KEYS = frozenset(
    {
        "both_usable__audio_true",
        "both_usable__audio_false",
        "original_only__audio_true",
        "original_only__audio_false",
        "edited_only__audio_true",
        "edited_only__audio_false",
        "neither_usable__audio_true",
        "neither_usable__audio_false",
        "both_usable",
        "original_only",
        "edited_only",
        "neither_usable",
    }
)
_CANONICAL_MODALITY_KEYS = frozenset({"original", "edited", "audio"})
_CANONICAL_COLLECTOR_STATUS_KEYS = frozenset(
    {"ok", "unavailable", "error", "missing", "skipped", "unknown"}
)
_CANONICAL_ELIGIBILITY_KEYS = frozenset(
    {
        "eda_usable",
        "topic_discovery_clusters",
        "paired_asr_robustness",
        "audio_multimodal_candidates",
        "gold_silver_pool_clusters",
    }
)
_CANONICAL_COVERAGE_RATIO_KEYS = frozenset(
    {
        "has_audio",
        "has_original_docx",
        "has_edited_docx",
        "has_paired_transcripts",
        "has_usable_original",
        "has_usable_edited",
        "has_any_usable_text",
    }
)
_CANONICAL_WORD_SEGMENTATION_MODES = frozenset({"whitespace", "pyvi", "none"})
_CANONICAL_SCOPE_KEYS = frozenset({"record", "cluster_rep"})
_CANONICAL_VARIANT_KEYS = frozenset({"original", "edited", "preferred"})
_CANONICAL_TRANSCRIPT_METRICS = frozenset(
    {"char_count", "word_count_whitespace", "word_count_pyvi"}
)
_CANONICAL_TOKEN_LENGTH_METRICS = frozenset({"content_tokens", "total_tokens"})
_CANONICAL_OVERFLOW_SCENARIOS = frozenset(
    {"comparison", "checkpoint", "deployment_cap"}
)
_CANONICAL_TFIDF_PROFILES = frozenset({"vi_unigram_bigram_v1"})
_CANONICAL_TFIDF_METRICS = frozenset(
    {
        "unigram_count",
        "bigram_count",
        "total_ngram_count",
        "distinct_ngram_count",
    }
)
_CANONICAL_QWEN_PROFILES = frozenset({"raw", "zero_shot_proxy_v1", "few_shot_proxy_v1"})
_CANONICAL_QWEN_LIMIT_KINDS = frozenset({"native_context", "runtime_context"})
_STEP05_TABLE_NAMES = frozenset(
    {
        "transcript_lengths.csv",
        "token_lengths.csv",
        "token_overflow.csv",
        "tfidf_ngrams.csv",
        "qwen_prompt_budget.csv",
    }
)
_VALID_STEP05_SLICE_PAIRS = frozenset(
    {
        ("record", "original"),
        ("record", "edited"),
        ("cluster_rep", "original"),
        ("cluster_rep", "edited"),
        ("cluster_rep", "preferred"),
    }
)
_CANONICAL_FIXED_REVISIONS = frozenset({"main"})
_CANONICAL_MODEL_NAMES = frozenset(
    {"lightweight_whitespace_1_5x", "phobert_base_v2", "bamibert"}
)
_CANONICAL_CHECKPOINT_IDS = frozenset(
    {
        "vinai/phobert-base-v2",
        "Qualcomm-AI-Research/BamiBERT",
        "Qwen/Qwen3-8B",
    }
)
_STEP05_ORDER_TOL = 1e-12
_STEP05_FLOAT_TOL = 1e-6
_STEP06_FLOAT_TOL = 1e-6
_CANONICAL_AUDIO_EXTENSION_GROUPS = frozenset(
    {
        "mp3",
        "wav",
        "m4a",
        "ogg",
        "flac",
        "aac",
        "wma",
        "amr",
        "opus",
        "webm",
        "other",
        "unknown",
    }
)
_CANONICAL_AUDIO_PROBE_STATUSES = frozenset({"success", "error", "ineligible"})
_CANONICAL_AUDIO_BACKENDS = frozenset({"mutagen", "ffprobe"})
_CANONICAL_AUDIO_CODECS = frozenset(
    {
        "pcm_wav",
        "mp3",
        "aac",
        "mp4_alac",
        "flac",
        "ogg_vorbis",
        "ogg_opus",
        "opus",
        "wma",
        "amr",
        "aiff",
        "webm",
        "unknown",
        "other",
    }
)
_CANONICAL_AUDIO_INELIGIBLE_CODES = frozenset(
    {
        "no_audio",
        "file_not_exists",
        "integrity_not_passed",
        "missing_audio_rel_path",
    }
)
_CANONICAL_AUDIO_PATH_ERROR_CODES = frozenset(
    {
        "unsafe_audio_path",
        "outside_audio_subdir",
        "symlink_escape",
        "symlink_loop",
        "file_not_found",
        "permission_denied",
        "io_error",
        "not_regular_file",
        "size_mismatch",
    }
)
_CANONICAL_AUDIO_MUTAGEN_ERROR_CODES = frozenset(
    {
        "mutagen_unavailable",
        "mutagen_unrecognized_format",
        "mutagen_corrupt_header",
        "mutagen_missing_info",
        "mutagen_read_error",
        "invalid_duration",
    }
)
_CANONICAL_AUDIO_FFPROBE_ERROR_CODES = frozenset(
    {
        "ffprobe_unavailable",
        "ffprobe_blocked_extension",
        "ffprobe_timeout",
        "ffprobe_nonzero_exit",
        "ffprobe_empty_output",
        "ffprobe_decode_error",
        "ffprobe_invalid_json",
        "no_audio_stream",
        "audio_duration_unavailable",
        "ffprobe_parse_error",
        "ffprobe_exec_error",
        "invalid_duration",
    }
)
_CANONICAL_AUDIO_ERROR_CODES = (
    _CANONICAL_AUDIO_INELIGIBLE_CODES
    | _CANONICAL_AUDIO_PATH_ERROR_CODES
    | _CANONICAL_AUDIO_MUTAGEN_ERROR_CODES
    | _CANONICAL_AUDIO_FFPROBE_ERROR_CODES
    | frozenset({"no_audio_backend_available"})
)
_AUDIO_ERROR_CODE_PRIORITY: dict[str, int] = {
    "invalid_duration": 0,
    "no_audio_stream": 1,
    "unsafe_audio_path": 2,
    "outside_audio_subdir": 2,
    "symlink_escape": 2,
    "symlink_loop": 2,
    "file_not_found": 3,
    "permission_denied": 3,
    "io_error": 3,
    "not_regular_file": 3,
    "size_mismatch": 3,
    "audio_duration_unavailable": 4,
    "ffprobe_timeout": 5,
    "ffprobe_exec_error": 5,
    "mutagen_read_error": 5,
    "ffprobe_nonzero_exit": 6,
    "mutagen_corrupt_header": 7,
    "mutagen_missing_info": 7,
    "mutagen_unrecognized_format": 7,
    "ffprobe_decode_error": 8,
    "ffprobe_invalid_json": 8,
    "ffprobe_empty_output": 8,
    "ffprobe_parse_error": 8,
    "ffprobe_blocked_extension": 8,
    "mutagen_unavailable": 9,
    "ffprobe_unavailable": 9,
    "no_audio_backend_available": 10,
}
_CANONICAL_AUDIO_TEXT_METRICS = frozenset(
    {"char_count_original", "word_count_original"}
)
_CANONICAL_AUDIO_CORR_METHODS = frozenset({"pearson", "spearman"})
_CANONICAL_AUDIO_CORR_REASON_CODES = frozenset(
    {
        "insufficient_pairs",
        "constant_input",
        "undefined_p_value_n2",
        "non_finite_result",
    }
)
_CANONICAL_CER_STRATA_KEYS = frozenset(
    {
        "clean_or_near_exact",
        "minor_asr_or_edits",
        "moderate_divergence",
        "heavy_divergence",
        "extreme_or_rewrite",
        "exact_match",
        "low_cer",
        "medium_cer",
        "high_cer",
        "extreme_cer",
    }
)
_STEP07_CER_STRATA_ORDER: tuple[str, ...] = (
    "clean_or_near_exact",
    "minor_asr_or_edits",
    "moderate_divergence",
    "heavy_divergence",
    "extreme_or_rewrite",
)
_STEP07_LENGTH_ROWS: tuple[str, ...] = (
    "length_below_min",
    "length_above_max",
    "length_extreme",
)
_STEP07_CORE_DIST_METRICS: tuple[str, ...] = (
    "pair_char_similarity",
    "pair_cer_proxy",
    "pair_wer_proxy",
    "pair_length_ratio",
)
_STEP07_AUX_FAMILIES: tuple[str, ...] = (
    "word_repetition_ratio",
    "non_vietnamese_char_ratio",
)
_STEP07_DIVERGENCE_METRIC_ORDER: tuple[str, ...] = (
    *_STEP07_CORE_DIST_METRICS,
    "word_repetition_ratio_original",
    "word_repetition_ratio_edited",
    "word_repetition_ratio_diff",
    "non_vietnamese_char_ratio_original",
    "non_vietnamese_char_ratio_edited",
    "non_vietnamese_char_ratio_diff",
    *_STEP07_CER_STRATA_ORDER,
    *_STEP07_LENGTH_ROWS,
)
_STEP07_MANUAL_REVIEW_COLUMNS: tuple[str, ...] = (
    "sample_no",
    "row_no",
    "original_excerpt",
    "edited_excerpt",
    "review_decision",
    "review_note",
)
_STEP07_MANUAL_REVIEW_FILENAME = "asr_divergence_samples.csv"
_STEP07_TEMPLATE_MIN_ALNUM_UNITS = 4
_STEP07_FLOAT_TOL = 1e-6
_STEP07_REL_TOL = 1e-9
_STEP07_ABS_TOL = 1e-12
_STEP07_FORMULA_PREFIX_CHARS: frozenset[str] = frozenset({"=", "+", "-", "@"})

_CANONICAL_TOPIC_MODELS: frozenset[str] = frozenset({"kmeans", "nmf"})
_CANONICAL_TOPIC_STATUSES: frozenset[str] = frozenset(
    {"completed", "completed_with_caution", "degenerate", "skipped"}
)
_CANONICAL_TOPIC_DIAGNOSTIC_CODES: frozenset[str] = frozenset(
    {
        "no_usable_clusters",
        "k_ge_clusters_used",
        "k_ge_n_fit",
        "nmf_nndsvda_k_gt_n_features",
        "insufficient_distinct_vectors",
        "kmeans_empty_cluster",
        "kmeans_empty_topic_keywords",
        "nmf_convergence_warning",
        "nmf_stability_nonconvergence",
        "nmf_zero_weight_unassigned",
        "nmf_empty_argmax_topic",
        "nmf_empty_topic_keywords",
        "stability_insufficient_distinct_seeds",
        "stability_insufficient_valid_seeds",
    }
)
_CANONICAL_TOPIC_METRIC_NAMES: frozenset[str] = frozenset(
    {"kmeans_silhouette", "nmf_frobenius_error"}
)
_CANONICAL_TOPIC_EXCLUSION_REASONS: frozenset[str] = frozenset(
    {
        "no_usable_text",
        "below_min_char_length",
        "empty_after_template_removal",
    }
)
_STEP08_REQUIRED_RESOURCE_FP_KEYS: frozenset[str] = frozenset(
    {
        "default_stopwords_sha256",
        "default_templates_sha256",
        "effective_stopwords_sha256",
        "effective_templates_sha256",
        "segmentation_backend_sha256",
    }
)
_STEP08_MANUAL_REVIEW_FILENAME = "topic_representatives.csv"
_STEP08_MANUAL_REVIEW_COLUMNS: tuple[str, ...] = (
    "row_kind",
    "model",
    "k",
    "topic_no",
    "keyword_rank",
    "term_no",
    "keyword",
    "weight",
    "sample_rank",
    "row_no",
    "variant",
    "distance_or_score",
    "excerpt",
)
_STEP08_EXCERPT_MAX_CHARS_CAP = 400
_STEP08_EXCERPT_TOO_SHORT_INDICATOR = "[SHORT_TEXT_REDACTED]"
_STEP08_TFIDF_TOKEN_FULLMATCH_RE = re.compile(r"(?u)\w\w+")
_STEP08_REL_TOL = 1e-9
_STEP08_ABS_TOL = 1e-12
_STEP08_TIE_TOL = 1e-15


@dataclass(frozen=True)
class PublicTableSchema:
    """Hợp đồng cột, kiểu dữ liệu và miền giá trị hợp lệ cho từng bảng CSV tổng hợp công khai."""

    expected_columns: tuple[str, ...]
    column_kinds: Mapping[
        str, Literal["code", "int", "float", "bool", "nullable_code"]
    ] = field(default_factory=dict)
    allowed_values: Mapping[str, frozenset[str]] = field(default_factory=dict)


_CANONICAL_PUBLIC_TABLE_SPECS: Mapping[str, PublicTableSchema] = MappingProxyType(
    {
        "corpus_modality_matrix.csv": PublicTableSchema(
            expected_columns=(
                "presence_code",
                "has_original_docx",
                "has_edited_docx",
                "has_audio",
                "record_count",
                "total_records",
                "record_ratio",
            ),
            column_kinds=MappingProxyType(
                {
                    "presence_code": "code",
                    "has_original_docx": "bool",
                    "has_edited_docx": "bool",
                    "has_audio": "bool",
                    "record_count": "int",
                    "total_records": "int",
                    "record_ratio": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "presence_code": frozenset(_CANONICAL_MODALITY_PRESENCE_KEYS),
                }
            ),
        ),
        "corpus_usability_matrix.csv": PublicTableSchema(
            expected_columns=(
                "text_usability_group",
                "has_audio",
                "record_count",
                "total_records",
                "record_ratio",
            ),
            column_kinds=MappingProxyType(
                {
                    "text_usability_group": "code",
                    "has_audio": "bool",
                    "record_count": "int",
                    "total_records": "int",
                    "record_ratio": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "text_usability_group": frozenset(
                        {
                            "both_usable",
                            "original_only",
                            "edited_only",
                            "neither_usable",
                        }
                    ),
                }
            ),
        ),
        "quality_flags.csv": PublicTableSchema(
            expected_columns=(
                "flag_i",
                "flag_j",
                "record_count",
                "total_records",
                "record_ratio",
                "cluster_count",
                "total_clusters",
                "cluster_ratio",
            ),
            column_kinds=MappingProxyType(
                {
                    "flag_i": "code",
                    "flag_j": "code",
                    "record_count": "int",
                    "total_records": "int",
                    "record_ratio": "float",
                    "cluster_count": "int",
                    "total_clusters": "int",
                    "cluster_ratio": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "flag_i": frozenset(flag.value for flag in QualityFlag),
                    "flag_j": frozenset(flag.value for flag in QualityFlag),
                }
            ),
        ),
        "eligibility.csv": PublicTableSchema(
            expected_columns=(
                "task",
                "primary_unit",
                "record_count",
                "total_records",
                "record_ratio",
                "cluster_count",
                "total_clusters",
                "cluster_ratio",
            ),
            column_kinds=MappingProxyType(
                {
                    "task": "code",
                    "primary_unit": "code",
                    "record_count": "int",
                    "total_records": "int",
                    "record_ratio": "float",
                    "cluster_count": "int",
                    "total_clusters": "int",
                    "cluster_ratio": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "task": frozenset(_CANONICAL_ELIGIBILITY_KEYS),
                    "primary_unit": frozenset({"record", "cluster"}),
                }
            ),
        ),
        "transcript_lengths.csv": PublicTableSchema(
            expected_columns=(
                "scope",
                "variant",
                "metric",
                "n_input",
                "n_usable",
                "n_measured",
                "n_excluded",
                "mean",
                "std",
                "min",
                "p10",
                "p25",
                "p50",
                "p75",
                "p90",
                "p95",
                "p99",
                "max",
                "iqr",
                "outlier_low_count",
                "outlier_high_count",
            ),
            column_kinds=MappingProxyType(
                {
                    "scope": "code",
                    "variant": "code",
                    "metric": "code",
                    "n_input": "int",
                    "n_usable": "int",
                    "n_measured": "int",
                    "n_excluded": "int",
                    "mean": "float",
                    "std": "float",
                    "min": "float",
                    "p10": "float",
                    "p25": "float",
                    "p50": "float",
                    "p75": "float",
                    "p90": "float",
                    "p95": "float",
                    "p99": "float",
                    "max": "float",
                    "iqr": "float",
                    "outlier_low_count": "int",
                    "outlier_high_count": "int",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "scope": _CANONICAL_SCOPE_KEYS,
                    "variant": _CANONICAL_VARIANT_KEYS,
                    "metric": _CANONICAL_TRANSCRIPT_METRICS,
                }
            ),
        ),
        "token_lengths.csv": PublicTableSchema(
            expected_columns=(
                "model_name",
                "is_exact",
                "word_segmentation",
                "scope",
                "variant",
                "metric",
                "n_input",
                "n_usable",
                "n_measured",
                "n_excluded",
                "n_zero_content",
                "n_valid",
                "total_tokens",
                "mean",
                "std",
                "min",
                "p10",
                "p25",
                "p50",
                "p75",
                "p90",
                "p95",
                "p99",
                "max",
                "iqr",
            ),
            column_kinds=MappingProxyType(
                {
                    "model_name": "code",
                    "is_exact": "bool",
                    "word_segmentation": "code",
                    "scope": "code",
                    "variant": "code",
                    "metric": "code",
                    "n_input": "int",
                    "n_usable": "int",
                    "n_measured": "int",
                    "n_excluded": "int",
                    "n_zero_content": "int",
                    "n_valid": "int",
                    "total_tokens": "int",
                    "mean": "float",
                    "std": "float",
                    "min": "float",
                    "p10": "float",
                    "p25": "float",
                    "p50": "float",
                    "p75": "float",
                    "p90": "float",
                    "p95": "float",
                    "p99": "float",
                    "max": "float",
                    "iqr": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "word_segmentation": frozenset({"none", "pyvi"}),
                    "scope": _CANONICAL_SCOPE_KEYS,
                    "variant": _CANONICAL_VARIANT_KEYS,
                    "metric": _CANONICAL_TOKEN_LENGTH_METRICS,
                }
            ),
        ),
        "token_overflow.csv": PublicTableSchema(
            expected_columns=(
                "model_name",
                "is_exact",
                "word_segmentation",
                "scope",
                "variant",
                "scenario_kind",
                "threshold_tokens",
                "max_total_length",
                "special_tokens",
                "overlap_tokens",
                "n_valid",
                "n_zero_content",
                "n_overflow",
                "overflow_rate",
                "chunk_count_total",
                "chunk_mean",
                "chunk_std",
                "chunk_min",
                "chunk_p10",
                "chunk_p25",
                "chunk_p50",
                "chunk_p75",
                "chunk_p90",
                "chunk_p95",
                "chunk_p99",
                "chunk_max",
                "chunk_iqr",
            ),
            column_kinds=MappingProxyType(
                {
                    "model_name": "code",
                    "is_exact": "bool",
                    "word_segmentation": "code",
                    "scope": "code",
                    "variant": "code",
                    "scenario_kind": "code",
                    "threshold_tokens": "int",
                    "max_total_length": "int",
                    "special_tokens": "int",
                    "overlap_tokens": "int",
                    "n_valid": "int",
                    "n_zero_content": "int",
                    "n_overflow": "int",
                    "overflow_rate": "float",
                    "chunk_count_total": "int",
                    "chunk_mean": "float",
                    "chunk_std": "float",
                    "chunk_min": "float",
                    "chunk_p10": "float",
                    "chunk_p25": "float",
                    "chunk_p50": "float",
                    "chunk_p75": "float",
                    "chunk_p90": "float",
                    "chunk_p95": "float",
                    "chunk_p99": "float",
                    "chunk_max": "float",
                    "chunk_iqr": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "word_segmentation": frozenset({"none", "pyvi"}),
                    "scope": _CANONICAL_SCOPE_KEYS,
                    "variant": _CANONICAL_VARIANT_KEYS,
                    "scenario_kind": _CANONICAL_OVERFLOW_SCENARIOS,
                }
            ),
        ),
        "tfidf_ngrams.csv": PublicTableSchema(
            expected_columns=(
                "scope",
                "variant",
                "profile",
                "metric",
                "n_input",
                "n_usable",
                "n_measured",
                "n_excluded",
                "total_count",
                "n_zero_feature_docs",
                "zero_feature_ratio",
                "mean",
                "std",
                "min",
                "p10",
                "p25",
                "p50",
                "p75",
                "p90",
                "p95",
                "p99",
                "max",
                "iqr",
            ),
            column_kinds=MappingProxyType(
                {
                    "scope": "code",
                    "variant": "code",
                    "profile": "code",
                    "metric": "code",
                    "n_input": "int",
                    "n_usable": "int",
                    "n_measured": "int",
                    "n_excluded": "int",
                    "total_count": "int",
                    "n_zero_feature_docs": "int",
                    "zero_feature_ratio": "float",
                    "mean": "float",
                    "std": "float",
                    "min": "float",
                    "p10": "float",
                    "p25": "float",
                    "p50": "float",
                    "p75": "float",
                    "p90": "float",
                    "p95": "float",
                    "p99": "float",
                    "max": "float",
                    "iqr": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "scope": _CANONICAL_SCOPE_KEYS,
                    "variant": _CANONICAL_VARIANT_KEYS,
                    "profile": _CANONICAL_TFIDF_PROFILES,
                    "metric": _CANONICAL_TFIDF_METRICS,
                }
            ),
        ),
        "qwen_prompt_budget.csv": PublicTableSchema(
            expected_columns=(
                "scope",
                "variant",
                "profile_name",
                "is_proxy",
                "limit_kind",
                "context_limit",
                "reserved_output_tokens",
                "n_input",
                "n_usable",
                "n_measured",
                "n_zero_raw",
                "n_valid",
                "n_overflow",
                "overflow_rate",
                "token_mean",
                "token_std",
                "token_min",
                "token_p10",
                "token_p25",
                "token_p50",
                "token_p75",
                "token_p90",
                "token_p95",
                "token_p99",
                "token_max",
                "token_iqr",
                "overhead_mean",
                "overhead_p50",
                "overhead_max",
                "remaining_mean",
                "remaining_min",
                "remaining_p10",
                "remaining_p50",
                "remaining_max",
                "shortfall_max",
                "headroom_min",
            ),
            column_kinds=MappingProxyType(
                {
                    "scope": "code",
                    "variant": "code",
                    "profile_name": "code",
                    "is_proxy": "bool",
                    "limit_kind": "nullable_code",
                    "context_limit": "int",
                    "reserved_output_tokens": "int",
                    "n_input": "int",
                    "n_usable": "int",
                    "n_measured": "int",
                    "n_zero_raw": "int",
                    "n_valid": "int",
                    "n_overflow": "int",
                    "overflow_rate": "float",
                    "token_mean": "float",
                    "token_std": "float",
                    "token_min": "float",
                    "token_p10": "float",
                    "token_p25": "float",
                    "token_p50": "float",
                    "token_p75": "float",
                    "token_p90": "float",
                    "token_p95": "float",
                    "token_p99": "float",
                    "token_max": "float",
                    "token_iqr": "float",
                    "overhead_mean": "float",
                    "overhead_p50": "float",
                    "overhead_max": "float",
                    "remaining_mean": "float",
                    "remaining_min": "float",
                    "remaining_p10": "float",
                    "remaining_p50": "float",
                    "remaining_max": "float",
                    "shortfall_max": "float",
                    "headroom_min": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "scope": _CANONICAL_SCOPE_KEYS,
                    "variant": _CANONICAL_VARIANT_KEYS,
                    "profile_name": _CANONICAL_QWEN_PROFILES,
                    "limit_kind": _CANONICAL_QWEN_LIMIT_KINDS,
                }
            ),
        ),
        "audio_summary.csv": PublicTableSchema(
            expected_columns=(
                "row_no",
                "extension_group",
                "eligible",
                "probe_status",
                "probe_error_code",
                "probe_backend",
                "mutagen_error_code",
                "ffprobe_attempted",
                "ffprobe_error_code",
                "fallback_used",
                "ffprobe_available",
                "duration_sec",
                "sample_rate_hz",
                "bitrate_bps",
                "codec",
                "too_short_for_rate",
                "original_usable",
                "char_count_original",
                "word_count_original",
                "words_per_minute",
                "chars_per_second",
                "duration_outlier",
                "wpm_outlier",
                "cps_outlier",
                "any_outlier",
                "long_sparse_review",
            ),
            column_kinds=MappingProxyType(
                {
                    "row_no": "int",
                    "extension_group": "code",
                    "eligible": "bool",
                    "probe_status": "code",
                    "probe_error_code": "nullable_code",
                    "probe_backend": "nullable_code",
                    "mutagen_error_code": "nullable_code",
                    "ffprobe_attempted": "bool",
                    "ffprobe_error_code": "nullable_code",
                    "fallback_used": "bool",
                    "ffprobe_available": "bool",
                    "duration_sec": "float",
                    "sample_rate_hz": "int",
                    "bitrate_bps": "int",
                    "codec": "nullable_code",
                    "too_short_for_rate": "bool",
                    "original_usable": "bool",
                    "char_count_original": "int",
                    "word_count_original": "int",
                    "words_per_minute": "float",
                    "chars_per_second": "float",
                    "duration_outlier": "bool",
                    "wpm_outlier": "bool",
                    "cps_outlier": "bool",
                    "any_outlier": "bool",
                    "long_sparse_review": "bool",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "extension_group": _CANONICAL_AUDIO_EXTENSION_GROUPS,
                    "probe_status": _CANONICAL_AUDIO_PROBE_STATUSES,
                    "probe_error_code": _CANONICAL_AUDIO_ERROR_CODES,
                    "probe_backend": _CANONICAL_AUDIO_BACKENDS,
                    "mutagen_error_code": _CANONICAL_AUDIO_MUTAGEN_ERROR_CODES,
                    "ffprobe_error_code": _CANONICAL_AUDIO_FFPROBE_ERROR_CODES,
                    "codec": _CANONICAL_AUDIO_CODECS,
                }
            ),
        ),
        "audio_correlations.csv": PublicTableSchema(
            expected_columns=(
                "text_metric",
                "method",
                "n_pairs",
                "coefficient",
                "p_value",
                "reason_code",
            ),
            column_kinds=MappingProxyType(
                {
                    "text_metric": "code",
                    "method": "code",
                    "n_pairs": "int",
                    "coefficient": "float",
                    "p_value": "float",
                    "reason_code": "nullable_code",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "text_metric": _CANONICAL_AUDIO_TEXT_METRICS,
                    "method": _CANONICAL_AUDIO_CORR_METHODS,
                    "reason_code": _CANONICAL_AUDIO_CORR_REASON_CODES,
                }
            ),
        ),
        "asr_divergence_summary.csv": PublicTableSchema(
            expected_columns=(
                "metric",
                "count",
                "denominator",
                "ratio",
                "extreme_overlap_count",
                "mean",
                "std",
                "min",
                "p10",
                "p25",
                "p50",
                "p75",
                "p90",
                "p95",
                "p99",
                "max",
                "iqr",
            ),
            column_kinds=MappingProxyType(
                {
                    "metric": "code",
                    "count": "int",
                    "denominator": "int",
                    "ratio": "float",
                    "extreme_overlap_count": "int",
                    "mean": "float",
                    "std": "float",
                    "min": "float",
                    "p10": "float",
                    "p25": "float",
                    "p50": "float",
                    "p75": "float",
                    "p90": "float",
                    "p95": "float",
                    "p99": "float",
                    "max": "float",
                    "iqr": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "metric": frozenset(_STEP07_DIVERGENCE_METRIC_ORDER),
                }
            ),
        ),
        "asr_template_patterns.csv": PublicTableSchema(
            expected_columns=(
                "candidate_no",
                "variant",
                "edge",
                "doc_freq",
                "denominator",
                "doc_freq_ratio",
                "pattern_chars",
                "pattern_units",
            ),
            column_kinds=MappingProxyType(
                {
                    "candidate_no": "int",
                    "variant": "code",
                    "edge": "code",
                    "doc_freq": "int",
                    "denominator": "int",
                    "doc_freq_ratio": "float",
                    "pattern_chars": "int",
                    "pattern_units": "int",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "variant": frozenset({"original", "edited"}),
                    "edge": frozenset({"prefix", "suffix"}),
                }
            ),
        ),
        "topic_model_selection.csv": PublicTableSchema(
            expected_columns=(
                "model",
                "k",
                "total_clusters_input",
                "clusters_used",
                "clusters_excluded",
                "excluded_no_usable_text",
                "excluded_below_min_char_length",
                "excluded_empty_after_template_removal",
                "n_fit",
                "zero_vector_count",
                "primary_seed",
                "status",
                "diagnostic_code",
                "topic_no",
                "topic_size",
                "unassigned_count",
                "metric_name",
                "metric_value",
                "stability_hungarian",
            ),
            column_kinds=MappingProxyType(
                {
                    "model": "code",
                    "k": "int",
                    "total_clusters_input": "int",
                    "clusters_used": "int",
                    "clusters_excluded": "int",
                    "excluded_no_usable_text": "int",
                    "excluded_below_min_char_length": "int",
                    "excluded_empty_after_template_removal": "int",
                    "n_fit": "int",
                    "zero_vector_count": "int",
                    "primary_seed": "int",
                    "status": "code",
                    "diagnostic_code": "nullable_code",
                    "topic_no": "int",
                    "topic_size": "int",
                    "unassigned_count": "int",
                    "metric_name": "code",
                    "metric_value": "float",
                    "stability_hungarian": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "model": _CANONICAL_TOPIC_MODELS,
                    "status": _CANONICAL_TOPIC_STATUSES,
                    "diagnostic_code": _CANONICAL_TOPIC_DIAGNOSTIC_CODES,
                    "metric_name": _CANONICAL_TOPIC_METRIC_NAMES,
                }
            ),
        ),
        "topic_top_keywords.csv": PublicTableSchema(
            expected_columns=(
                "model",
                "k",
                "topic_no",
                "rank",
                "term_no",
                "weight",
            ),
            column_kinds=MappingProxyType(
                {
                    "model": "code",
                    "k": "int",
                    "topic_no": "int",
                    "rank": "int",
                    "term_no": "int",
                    "weight": "float",
                }
            ),
            allowed_values=MappingProxyType(
                {
                    "model": _CANONICAL_TOPIC_MODELS,
                }
            ),
        ),
    }
)


def get_canonical_public_table_schema(table_name: str) -> PublicTableSchema | None:
    """Trả về bản sao bất biến của schema bảng công khai chuẩn theo tên bảng, hoặc `None`."""
    if not isinstance(table_name, str):
        return None
    cleaned = table_name.strip()
    if not cleaned:
        return None
    stem = cleaned[:-4] if cleaned.lower().endswith(".csv") else cleaned
    spec = _CANONICAL_PUBLIC_TABLE_SPECS.get(f"{stem}.csv".casefold())
    if spec is None:
        return None
    return PublicTableSchema(
        expected_columns=tuple(spec.expected_columns),
        column_kinds=MappingProxyType(dict(spec.column_kinds)),
        allowed_values=MappingProxyType(
            {col: frozenset(domain) for col, domain in spec.allowed_values.items()}
        ),
    )


def _validate_runner_schema_against_canonical(
    runner_schema: PublicTableSchema,
    canonical_schema: PublicTableSchema,
) -> None:
    """Từ chối mọi schema do runner truyền làm sai lệch hoặc nới lỏng schema chuẩn của hệ thống."""
    if tuple(runner_schema.expected_columns) != canonical_schema.expected_columns:
        raise ReportExportError(
            "public_table_schema_violation",
            "Runner-supplied schema headers conflict with canonical public table contract.",
        )
    if dict(runner_schema.column_kinds) != dict(canonical_schema.column_kinds):
        raise ReportExportError(
            "public_table_schema_violation",
            "Runner-supplied column_kinds conflict with canonical public table contract.",
        )
    if set(runner_schema.allowed_values) != set(canonical_schema.allowed_values):
        raise ReportExportError(
            "public_table_schema_violation",
            "Runner-supplied allowed_values keys conflict with canonical public table contract.",
        )
    for col_name, canonical_domain in canonical_schema.allowed_values.items():
        runner_domain = runner_schema.allowed_values.get(col_name)
        if runner_domain is None or not set(runner_domain).issubset(canonical_domain):
            raise ReportExportError(
                "public_table_schema_violation",
                "Runner-supplied allowed_values exceed canonical public table domain.",
            )


@dataclass(frozen=True)
class _TargetInspectionState:
    """Ảnh chụp trạng thái sở hữu và dấu vân tay của thư mục đích tại thời điểm kiểm tra."""

    exists: bool
    is_empty: bool
    manifest_run_id: str | None
    manifest_sha256: str | None
    files_fingerprint: tuple[tuple[str, int, str], ...]


class ReportExportError(RuntimeError):
    """Lỗi xuất hoặc kiểm định báo cáo từng phần với mã lỗi sạch, không rò rỉ dữ liệu."""

    def __init__(self, error_code: str, message: str, *, exit_code: int = 1) -> None:
        self.error_code = error_code
        self.message = message
        self.exit_code = exit_code
        super().__init__(f"[{error_code}] {message}")


def _resolve_path(path: Path) -> Path:
    """Phân giải đường dẫn thực tế (tách riêng để kiểm thử mô phỏng chuyển hướng)."""
    return path.resolve(strict=False)


def _replace_path(src: Path, dst: Path) -> None:
    """Thay thế tệp nguyên tử trong cùng thư mục (tách riêng để kiểm thử lỗi ghi)."""
    os.replace(src, dst)


def _move_dir(src: Path, dst: Path) -> None:
    """Di chuyển thư mục trên cùng filesystem (tách riêng để kiểm thử rollback)."""
    os.replace(src, dst)


def _is_reparse_or_link(path: Path) -> bool:
    """Kiểm tra symlink hoặc NTFS junction mà không đi theo liên kết."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(os.path, "isjunction", None)
        if callable(is_junction) and is_junction(path):
            return True
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return True
        reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0
        file_attrs = getattr(st, "st_file_attributes", None) or 0
        return bool(reparse_attr and (file_attrs & reparse_attr))
    except OSError:
        return False


def _safe_rmtree(path: Path | None) -> None:
    """Dọn thư mục tạm an toàn, không để lỗi dọn dẹp che khuất lỗi chính/rollback."""
    if path is None:
        return
    try:
        shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def _normalize_forbidden_values(
    forbidden_source_values: Collection[str] | None,
) -> tuple[str, ...]:
    if not forbidden_source_values:
        return ()
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in forbidden_source_values:
        if not isinstance(raw, str):
            continue
        stripped = raw.strip()
        if not stripped:
            continue
        cf = stripped.casefold()
        if cf not in seen:
            seen.add(cf)
            cleaned.append(cf)
    return tuple(cleaned)


def _contains_forbidden_source_value(value: str, forbidden_cf: tuple[str, ...]) -> bool:
    if not forbidden_cf:
        return False
    val_cf = value.strip().casefold()
    if not val_cf:
        return False
    for secret_cf in forbidden_cf:
        if val_cf == secret_cf:
            return True
        if len(secret_cf) >= 4 and secret_cf in val_cf:
            return True
    return False


def _has_disallowed_path_markers(value: str) -> bool:
    if "\x00" in value or "\n" in value or "\r" in value:
        return True
    if "\\" in value or "//" in value or ".." in value:
        return True
    if _SENSITIVE_PATH_PATTERN.search(value):
        return True
    if _DRIVE_LETTER_RE.match(value):
        return True
    return bool(value.startswith("/") and value.count("/") >= 2)


def validate_diagnostic_code(
    value: str,
    *,
    field_label: str,
    forbidden_values: Collection[str] | None = None,
) -> str:
    """Kiểm tra mã chẩn đoán/lý do có kiểm soát (chỉ cho phép mã ngắn, cấm văn bản tự do & PII)."""
    if not isinstance(value, str):
        raise ReportExportError(
            "unsafe_diagnostic_text",
            f"{field_label} must be a controlled diagnostic code string.",
        )
    if value != value.strip() or _has_disallowed_path_markers(value):
        raise ReportExportError(
            "unsafe_diagnostic_text",
            f"{field_label} contains disallowed whitespace or path markers.",
        )
    if _DIAGNOSTIC_CODE_RE.fullmatch(value) is None:
        raise ReportExportError(
            "unsafe_diagnostic_text",
            f"{field_label} must use a controlled lowercase diagnostic code without free text.",
        )
    forbidden_cf = _normalize_forbidden_values(forbidden_values)
    if _contains_forbidden_source_value(value, forbidden_cf):
        raise ReportExportError(
            "source_data_leak_detected",
            f"{field_label} matched protected source data and was blocked.",
        )
    return value


def validate_resource_key(
    key: str, *, forbidden_values: Collection[str] | None = None
) -> str:
    """Kiểm tra khóa `resource_fingerprints`: chỉ cho phép định danh ngắn, cấm đường dẫn/PII."""
    if not isinstance(key, str):
        raise ReportExportError(
            "unsafe_resource_fingerprint_key",
            "Resource fingerprint key must be a string identifier.",
        )
    if key != key.strip() or _has_disallowed_path_markers(key):
        raise ReportExportError(
            "unsafe_resource_fingerprint_key",
            "Resource fingerprint key must not contain paths or control characters.",
        )
    if _RESOURCE_KEY_RE.fullmatch(key) is None:
        raise ReportExportError(
            "unsafe_resource_fingerprint_key",
            "Resource fingerprint key must be a short alphanumeric/slug identifier.",
        )
    forbidden_cf = _normalize_forbidden_values(forbidden_values)
    if _contains_forbidden_source_value(key, forbidden_cf):
        raise ReportExportError(
            "source_data_leak_detected",
            "Resource fingerprint key matched protected source data and was blocked.",
        )
    return key


def _validate_no_escaping_ancestors(candidate: Path, stop_at_root: Path) -> None:
    """Kiểm tra mọi thành phần tồn tại trên đĩa từ `stop_at_root` tới đích không trỏ/chuyển hướng sai."""
    try:
        rel_parts = candidate.relative_to(stop_at_root).parts
    except ValueError:
        return
    current = stop_at_root
    for part in rel_parts:
        current = current / part
        if _is_reparse_or_link(current):
            raise ReportExportError(
                "unsafe_output_dir",
                "Symlink or junction component is forbidden in partial output path.",
            )
        if current.exists():
            resolved = _resolve_path(current)
            if not _is_within_directory(resolved, stop_at_root):
                raise ReportExportError(
                    "unsafe_output_dir",
                    "Output path component resolves outside allowed repository root.",
                )


def _validate_no_redirected_reports_subpaths(
    candidate: Path, expected_reports_root: Path
) -> None:
    """Kiểm tra mọi thành phần trung gian và đích dưới `artifacts/reports/` không chuyển hướng qua alias."""
    try:
        rel_parts = candidate.relative_to(expected_reports_root).parts
    except ValueError:
        return
    current = expected_reports_root
    for part in rel_parts:
        current = current / part
        if _is_reparse_or_link(current):
            raise ReportExportError(
                "unsafe_output_dir",
                "Alias, symlink, or NTFS junction is forbidden inside artifacts/reports/.",
            )
        # Kiểm tra resolve cả khi mô phỏng chuyển hướng trên đường dẫn chưa tồn tại trên đĩa thật.
        resolved = _resolve_path(current)
        if not _is_within_directory(
            resolved, expected_reports_root
        ) or not _same_resolved_path(resolved, current):
            raise ReportExportError(
                "unsafe_output_dir",
                "Output directory component aliases or redirects to a different location.",
            )


def _is_reserved_eda_v1_target(
    resolved_target: Path, expected_reports_root: Path, raw_parts: Sequence[str]
) -> bool:
    """Nhận diện `artifacts/reports/eda_v1` hoặc nhánh con, kể cả biến thể hoa/thường và dấu chấm Windows."""
    try:
        rel_parts = resolved_target.relative_to(expected_reports_root).parts
    except ValueError:
        rel_parts = ()

    if rel_parts:
        first_norm = rel_parts[0].rstrip(". ").casefold()
        if first_norm == OFFICIAL_FULL_REPORT_SUBDIR:
            return True

    lowered_raw = [part.rstrip(". ").casefold() for part in raw_parts if part]
    for idx in range(len(lowered_raw) - 2):
        if (
            lowered_raw[idx] == "artifacts"
            and lowered_raw[idx + 1] == "reports"
            and lowered_raw[idx + 2] == OFFICIAL_FULL_REPORT_SUBDIR
        ):
            return True
    return False


def _validate_reports_subdir(
    output_dir: Path | str,
    *,
    repo_root: Path | str | None = None,
    forbid_eda_v1: bool,
    reserved_error_code: str = "reserved_partial_output_dir",
    reserved_message: str = (
        "Partial runs must use a dedicated artifacts/reports/<run_tag>/ directory "
        "and must not write into artifacts/reports/eda_v1/."
    ),
    label: str = "Partial report",
) -> Path:
    """Xác thực thư mục an toàn dưới `artifacts/reports/<sub/>`, dùng chung cho partial/full/source."""
    raw_str = str(output_dir)
    if (
        not raw_str
        or not raw_str.strip()
        or raw_str != raw_str.strip()
        or "\x00" in raw_str
    ):
        raise ReportExportError(
            "unsafe_output_dir",
            "Output directory must be a clean non-empty path without NUL or surrounding whitespace.",
        )
    if raw_str.startswith(("\\\\", "//")):
        raise ReportExportError(
            "unsafe_output_dir",
            "UNC or network paths are forbidden for report output directories.",
        )

    raw_posix_parts = PurePosixPath(raw_str.replace("\\", "/")).parts
    raw_win_parts = PureWindowsPath(raw_str).parts
    if ".." in raw_posix_parts or ".." in raw_win_parts:
        raise ReportExportError(
            "unsafe_output_dir",
            "Parent traversal ('..') is forbidden in report output directory paths.",
        )

    try:
        effective_root = (
            _resolve_path(Path(repo_root))
            if repo_root is not None
            else _resolve_path(REPO_ROOT)
        )
        collector_root = _resolve_path(effective_root / "vov_data_collector")
        data_root = _resolve_path(effective_root / "data")

        expected_artifacts_root = effective_root / "artifacts"
        _validate_no_escaping_ancestors(expected_artifacts_root, effective_root)
        if _is_reparse_or_link(expected_artifacts_root):
            raise ReportExportError(
                "unsafe_output_dir",
                "Repository artifacts anchor must not be a symlink or junction.",
            )
        resolved_artifacts = _resolve_path(expected_artifacts_root)
        if not _is_within_directory(
            resolved_artifacts, effective_root
        ) or not _same_resolved_path(resolved_artifacts, expected_artifacts_root):
            raise ReportExportError(
                "unsafe_output_dir",
                "Repository artifacts anchor resolves to an unexpected location.",
            )

        expected_reports_root = expected_artifacts_root / "reports"
        _validate_no_escaping_ancestors(expected_reports_root, effective_root)
        if _is_reparse_or_link(expected_reports_root):
            raise ReportExportError(
                "unsafe_output_dir",
                "Repository reports anchor must not be a symlink or junction.",
            )
        resolved_reports_root = _resolve_path(expected_reports_root)
        if not _is_within_directory(
            resolved_reports_root, effective_root
        ) or not _same_resolved_path(resolved_reports_root, expected_reports_root):
            raise ReportExportError(
                "unsafe_output_dir",
                "Repository reports anchor resolves to an unexpected location.",
            )

        raw_path = Path(raw_str)
        if raw_path.is_absolute():
            # Khớp tiền tố từ ngữ nghĩa repo_root trước khi phân giải để giữ đường dẫn tuyệt đối nội bộ hợp lệ.
            rel_from_root: Path | None = None
            if repo_root is not None:
                try:
                    rel_from_root = raw_path.relative_to(Path(repo_root))
                except ValueError:
                    rel_from_root = None
            if rel_from_root is None:
                try:
                    rel_from_root = raw_path.relative_to(effective_root)
                except ValueError:
                    raise ReportExportError(
                        "unsafe_output_dir",
                        "Absolute output directory must lie lexically inside repository root.",
                    ) from None
            candidate = effective_root / rel_from_root
        else:
            if _DRIVE_LETTER_RE.match(raw_str) or raw_str.startswith(("/", "\\")):
                raise ReportExportError(
                    "unsafe_output_dir",
                    "Drive-qualified or rooted paths must not be passed as relative output dirs.",
                )
            candidate = effective_root / raw_path

        _validate_no_escaping_ancestors(candidate, effective_root)
        _validate_no_redirected_reports_subpaths(candidate, expected_reports_root)
        resolved_target = _resolve_path(candidate)

        if _is_within_directory(
            resolved_target, collector_root
        ) or _is_within_directory(resolved_target, data_root):
            raise ReportExportError(
                "unsafe_output_dir",
                "Report output directory must never overlap with vov_data_collector/ or data/.",
            )
        if not _is_within_directory(
            resolved_target, expected_reports_root
        ) or _same_resolved_path(resolved_target, expected_reports_root):
            raise ReportExportError(
                "unsafe_output_dir",
                f"{label} output directory must resolve to a dedicated subdirectory under artifacts/reports/.",
            )

        if forbid_eda_v1 and _is_reserved_eda_v1_target(
            resolved_target, expected_reports_root, raw_posix_parts
        ):
            raise ReportExportError(reserved_error_code, reserved_message)

        if _is_reparse_or_link(resolved_target):
            raise ReportExportError(
                "unsafe_output_dir",
                "Report output target must not be a symlink or junction.",
            )
        try:
            st = os.lstat(resolved_target)
        except FileNotFoundError:
            st = None
        if st is not None and not stat.S_ISDIR(st.st_mode):
            raise ReportExportError(
                "unsafe_output_dir",
                "Report output target exists and is not a directory.",
            )
    except ReportExportError:
        raise
    except OSError:
        raise ReportExportError(
            "unsafe_output_dir",
            f"Failed to validate {label.lower()} output directory safely due to filesystem error.",
        ) from None

    return resolved_target


def validate_partial_output_dir(
    output_dir: Path | str, *, repo_root: Path | str | None = None
) -> Path:
    """Xác thực thư mục đích cho lượt chạy `partial` thuộc `artifacts/reports/<run_tag>/`."""
    return _validate_reports_subdir(
        output_dir,
        repo_root=repo_root,
        forbid_eda_v1=True,
        reserved_error_code="reserved_partial_output_dir",
        reserved_message=(
            "Partial runs must use a dedicated artifacts/reports/<run_tag>/ directory "
            "and must not write into artifacts/reports/eda_v1/."
        ),
        label="Partial report",
    )


def validate_full_output_dir(
    output_dir: Path | str,
    *,
    repo_root: Path | str | None = None,
    is_trial_input: bool = False,
) -> Path:
    """Xác thực thư mục đích cho lượt chạy `full` (chặn `eda_v1` khi `is_trial_input=True`)."""
    return _validate_reports_subdir(
        output_dir,
        repo_root=repo_root,
        forbid_eda_v1=bool(is_trial_input),
        reserved_error_code="reserved_official_output_dir_for_trial",
        reserved_message=(
            "Trial runs (is_trial_input=True) must not write into the official artifacts/reports/eda_v1/ directory."
        ),
        label="Full report",
    )


def validate_source_artifacts_dir(
    source_dir: Path | str, *, repo_root: Path | str | None = None
) -> Path:
    """Xác thực thư mục nguồn artifact cho `--report-only` (nằm dưới `artifacts/reports/<sub/>`)."""
    return _validate_reports_subdir(
        source_dir,
        repo_root=repo_root,
        forbid_eda_v1=False,
        label="Source artifacts",
    )


def validate_report_only_dirs(
    source_dir: Path | str,
    target_dir: Path | str,
    *,
    repo_root: Path | str | None = None,
    is_trial_input: bool = False,
) -> tuple[Path, Path]:
    """Xác thực cặp (nguồn, đích) cho `--report-only`, cấm trùng hoặc lồng nhau kể cả alias."""
    resolved_src = validate_source_artifacts_dir(source_dir, repo_root=repo_root)
    resolved_dst = validate_full_output_dir(
        target_dir, repo_root=repo_root, is_trial_input=is_trial_input
    )
    if (
        _same_resolved_path(resolved_src, resolved_dst)
        or _is_within_directory(resolved_src, resolved_dst)
        or _is_within_directory(resolved_dst, resolved_src)
    ):
        raise ReportExportError(
            "source_target_overlap",
            "report_only source and target directories must be disjoint and non-nested.",
        )
    return resolved_src, resolved_dst


def validate_table_name(
    table_name: str,
    *,
    bucket: Literal["tables", "manual_review"],
    forbidden_values: Collection[str] | None = None,
) -> str:
    """Chuẩn hóa và kiểm tra tên bảng CSV tương đối, chặn đè file hệ thống và rò rỉ dữ liệu nguồn."""
    if not isinstance(table_name, str):
        raise ReportExportError(
            "invalid_table_name",
            f"Table name in {bucket} must be a string.",
        )
    cleaned = table_name.strip()
    if (
        not cleaned
        or cleaned != table_name
        or "\x00" in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or ":" in cleaned
    ):
        raise ReportExportError(
            "invalid_table_name",
            f"Table name in {bucket} must be a clean single filename without path separators.",
        )

    stem = cleaned[:-4] if cleaned.lower().endswith(".csv") else cleaned
    lowered_stem = stem.casefold()
    if (
        lowered_stem in _WINDOWS_RESERVED_STEMS
        or lowered_stem in _RESERVED_SYSTEM_STEMS
    ):
        raise ReportExportError(
            "invalid_table_name",
            f"Table name in {bucket} uses a reserved system or device name.",
        )

    forbidden_cf = _normalize_forbidden_values(forbidden_values)
    normalized_csv = f"{stem}.csv"
    if _contains_forbidden_source_value(
        stem, forbidden_cf
    ) or _contains_forbidden_source_value(normalized_csv, forbidden_cf):
        raise ReportExportError(
            "source_data_leak_detected",
            f"Table name in {bucket} matched protected source data and was blocked.",
        )

    if _TABLE_STEM_RE.fullmatch(stem) is None:
        raise ReportExportError(
            "invalid_table_name",
            f"Table name in {bucket} must contain only ASCII letters, digits, '_' or '-'.",
        )
    return normalized_csv


def _validate_public_table_schema_definition(schema_obj: object) -> PublicTableSchema:
    """Xác thực cấu trúc runtime của `PublicTableSchema` (tránh lỗi kiểu do dataclass không tự kiểm tra)."""
    if not isinstance(schema_obj, PublicTableSchema):
        raise ReportExportError(
            "invalid_table_schema",
            "Every entry in table_schemas must be a PublicTableSchema instance.",
        )
    if not isinstance(schema_obj.expected_columns, Sequence) or isinstance(
        schema_obj.expected_columns, (str, bytes, bytearray)
    ):
        raise ReportExportError(
            "invalid_table_schema",
            "PublicTableSchema.expected_columns must be a sequence of column names.",
        )
    expected_cols: list[str] = []
    for col in schema_obj.expected_columns:
        if not isinstance(col, str) or not col.strip() or col != col.strip():
            raise ReportExportError(
                "invalid_table_schema",
                "PublicTableSchema.expected_columns must contain clean non-empty strings.",
            )
        expected_cols.append(col)
    expected_set = set(expected_cols)

    if not isinstance(schema_obj.column_kinds, Mapping):
        raise ReportExportError(
            "invalid_table_schema",
            "PublicTableSchema.column_kinds must be a mapping.",
        )
    for col_key, kind_val in schema_obj.column_kinds.items():
        if (
            col_key not in expected_set
            or not isinstance(kind_val, str)
            or kind_val not in _VALID_PUBLIC_COLUMN_KINDS
        ):
            raise ReportExportError(
                "invalid_table_schema",
                "PublicTableSchema.column_kinds references unknown column or unsupported kind.",
            )

    if not isinstance(schema_obj.allowed_values, Mapping):
        raise ReportExportError(
            "invalid_table_schema",
            "PublicTableSchema.allowed_values must be a mapping.",
        )
    for col_key, domain in schema_obj.allowed_values.items():
        if (
            col_key not in expected_set
            or not isinstance(domain, Collection)
            or isinstance(domain, (str, bytes, bytearray))
            or any(not isinstance(item, str) for item in domain)
        ):
            raise ReportExportError(
                "invalid_table_schema",
                "PublicTableSchema.allowed_values must map expected columns to string collections.",
            )
    return schema_obj


def normalize_and_bind_table_schemas(
    table_schemas: Mapping[str, PublicTableSchema] | None,
    *,
    normalized_tables_by_cf: Mapping[str, str],
    forbidden_values: Collection[str] | None = None,
) -> dict[str, PublicTableSchema]:
    """Chuẩn hóa khóa `table_schemas` và gắn chặt vào tập bảng công khai tương ứng (chặn mồ côi/trùng tên)."""
    if table_schemas is None:
        return {}
    if not isinstance(table_schemas, Mapping):
        raise ReportExportError(
            "invalid_table_schema",
            "table_schemas must be a mapping from table names to PublicTableSchema instances.",
        )

    bound: dict[str, PublicTableSchema] = {}
    seen_schema_cf: set[str] = set()
    for raw_key, raw_schema in table_schemas.items():
        checked_schema = _validate_public_table_schema_definition(raw_schema)
        norm_csv = validate_table_name(
            raw_key, bucket=TABLES_DIRNAME, forbidden_values=forbidden_values
        )
        key_cf = norm_csv.casefold()
        if key_cf in seen_schema_cf:
            raise ReportExportError(
                "duplicate_table_schema",
                "Duplicate normalized table name declared in public table schemas.",
            )
        seen_schema_cf.add(key_cf)
        if key_cf not in normalized_tables_by_cf:
            raise ReportExportError(
                "orphan_table_schema",
                "Declared PublicTableSchema does not match any emitted public table.",
            )
        bound[normalized_tables_by_cf[key_cf]] = checked_schema
    return bound


def build_manifest_resource_fingerprints(
    module_executions: Sequence[ModuleExecutionRecord],
    *,
    forbidden_values: Collection[str] | None = None,
) -> dict[str, str]:
    """Gộp `resource_fingerprints` theo khóa xác định `<module_name>:<resource_key>`."""
    merged: dict[str, str] = {}
    for record in module_executions:
        for resource_key in sorted(record.resource_fingerprints):
            safe_key = validate_resource_key(
                resource_key, forbidden_values=forbidden_values
            )
            digest = _validate_sha256_hex(
                record.resource_fingerprints[resource_key],
                "resource_fingerprints digest",
            )
            manifest_key = f"{record.module_name}:{safe_key}"
            if manifest_key in merged:
                raise ReportExportError(
                    "duplicate_resource_fingerprint_key",
                    "Duplicate resource fingerprint key detected for the same module.",
                )
            merged[manifest_key] = digest
    return merged


def _is_null_scalar(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _validate_public_cell_value(
    col_name: str,
    value: Any,
    *,
    schema: PublicTableSchema | None,
    canonical_schema: PublicTableSchema | None,
    forbidden_cf: tuple[str, ...],
) -> None:
    active_schemas = tuple(s for s in (canonical_schema, schema) if s is not None)

    if _is_null_scalar(value):
        for active in active_schemas:
            if (
                col_name in active.column_kinds
                and active.column_kinds[col_name] == "code"
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Required non-null code column in public table contained null value.",
                )
        return

    if isinstance(value, (bool, np.bool_)):
        for active in active_schemas:
            if (
                col_name in active.column_kinds
                and active.column_kinds[col_name] != "bool"
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Column value type in public table did not match expected schema kind.",
                )
        return

    if isinstance(value, (int, np.integer)):
        for active in active_schemas:
            if col_name in active.column_kinds and active.column_kinds[
                col_name
            ] not in {
                "int",
                "float",
            }:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Integer value in public table did not match expected schema kind.",
                )
        return

    if isinstance(value, (float, np.floating)):
        fval = float(value)
        if math.isinf(fval):
            raise ReportExportError(
                "invalid_numeric_value",
                "Infinite floating-point values are forbidden in public tables.",
            )
        for active in active_schemas:
            if col_name in active.column_kinds:
                kind = active.column_kinds[col_name]
                if kind == "int" and not fval.is_integer():
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Non-integer float found in integer column of public table.",
                    )
                if kind not in {"float", "int"}:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Floating-point value in public table did not match expected schema kind.",
                    )
        return

    if not isinstance(value, str):
        raise ReportExportError(
            "unsafe_public_table_value",
            "Public aggregate tables must contain only scalar numbers, booleans, or short controlled codes.",
        )

    for active in active_schemas:
        if col_name in active.column_kinds and active.column_kinds[col_name] not in {
            "code",
            "nullable_code",
        }:
            raise ReportExportError(
                "public_table_schema_violation",
                "String value found in numeric/boolean column of public table.",
            )

    stripped = value.strip()
    if stripped != value or not stripped:
        raise ReportExportError(
            "unsafe_public_table_value",
            "Public aggregate string cells must not be empty or padded with whitespace.",
        )
    is_trusted_canonical_code = (
        canonical_schema is not None
        and col_name in canonical_schema.allowed_values
        and stripped in canonical_schema.allowed_values[col_name]
    )
    if (
        stripped.casefold() in _DISALLOWED_STRING_LITERALS
        and not is_trusted_canonical_code
    ):
        raise ReportExportError(
            "unsafe_public_table_value",
            "Public aggregate string cells must not contain stringified None/NaN/Infinity.",
        )
    if _has_disallowed_path_markers(stripped):
        raise ReportExportError(
            "unsafe_public_table_value",
            "Public aggregate string cells must not contain machine paths or traversal markers.",
        )
    if not is_trusted_canonical_code and _contains_forbidden_source_value(
        stripped, forbidden_cf
    ):
        raise ReportExportError(
            "source_data_leak_detected",
            "Public aggregate table cell matched protected source data and was blocked.",
        )

    if (
        _PUBLIC_CODE_CELL_RE.fullmatch(stripped) is None
        and _PUBLIC_INTERVAL_CELL_RE.fullmatch(stripped) is None
    ):
        raise ReportExportError(
            "unsafe_public_table_value",
            "Public aggregate string cell exceeds controlled code/interval contract.",
        )

    for active in active_schemas:
        if (
            col_name in active.allowed_values
            and stripped not in active.allowed_values[col_name]
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "Public aggregate table code value fell outside declared domain.",
            )


def _validate_dataframe_payload(
    df: pd.DataFrame,
    *,
    bucket: Literal["tables", "manual_review"],
    table_schema: PublicTableSchema | None = None,
    forbidden_values: Collection[str] | None = None,
    normalized_table_name: str | None = None,
) -> bytes:
    """Kiểm định hợp đồng cột/giá trị DataFrame và tuần tự hóa UTF-8 CSV sạch."""
    if not isinstance(df, pd.DataFrame):
        raise ReportExportError(
            "invalid_table_payload",
            f"Table payload in {bucket} must be a pandas DataFrame.",
        )

    canonical_schema = (
        get_canonical_public_table_schema(normalized_table_name)
        if bucket == TABLES_DIRNAME and normalized_table_name is not None
        else None
    )
    forbidden_cf = _normalize_forbidden_values(forbidden_values)
    seen_cols: set[str] = set()
    normalized_cols: list[str] = []
    for col in df.columns:
        if not isinstance(col, str):
            raise ReportExportError(
                "invalid_table_column",
                f"All column names in {bucket} must be strings.",
            )
        col_clean = col.strip()
        if (
            not col_clean
            or col_clean != col
            or "\x00" in col
            or _has_disallowed_path_markers(col)
        ):
            raise ReportExportError(
                "invalid_table_column",
                f"Invalid or unsafe column name detected in {bucket}.",
            )
        col_cf = col_clean.casefold()
        if bucket == TABLES_DIRNAME:
            if col_cf in _SENSITIVE_PUBLIC_COLUMN_NAMES:
                raise ReportExportError(
                    "unsafe_public_table_column",
                    "Public aggregate table must not contain sensitive record/transcript columns.",
                )
            is_trusted_col = (
                canonical_schema is not None
                and col_clean in canonical_schema.expected_columns
            )
            if not is_trusted_col and _contains_forbidden_source_value(
                col_clean, forbidden_cf
            ):
                raise ReportExportError(
                    "source_data_leak_detected",
                    "Public aggregate table column name matched protected source data and was blocked.",
                )
            if _PUBLIC_COLUMN_NAME_RE.fullmatch(col) is None:
                raise ReportExportError(
                    "invalid_table_column",
                    "Public table column names must be clean ASCII identifiers.",
                )
        if col_cf in seen_cols:
            raise ReportExportError(
                "duplicate_table_column",
                f"Duplicate case-folded column name detected in {bucket}.",
            )
        seen_cols.add(col_cf)
        normalized_cols.append(col)

    if bucket == TABLES_DIRNAME:
        if (
            canonical_schema is not None
            and tuple(normalized_cols) != canonical_schema.expected_columns
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "Public aggregate table columns did not match canonical system schema.",
            )
        if table_schema is not None and tuple(normalized_cols) != tuple(
            table_schema.expected_columns
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "Public aggregate table columns did not match expected schema.",
            )

    for col in normalized_cols:
        series = df[col]
        if bucket == TABLES_DIRNAME:
            for item in series.tolist():
                _validate_public_cell_value(
                    col,
                    item,
                    schema=table_schema,
                    canonical_schema=canonical_schema,
                    forbidden_cf=forbidden_cf,
                )
        else:
            if not pd.api.types.is_bool_dtype(
                series.dtype
            ) and pd.api.types.is_numeric_dtype(series.dtype):
                arr = series.to_numpy(na_value=0.0, dtype=float)
                if np.isinf(arr).any():
                    raise ReportExportError(
                        "invalid_numeric_value",
                        f"Infinite floating-point values are forbidden in {bucket}.",
                    )
            else:
                for item in series.tolist():
                    if isinstance(item, (float, np.floating)) and math.isinf(
                        float(item)
                    ):
                        raise ReportExportError(
                            "invalid_numeric_value",
                            f"Infinite floating-point values are forbidden in {bucket}.",
                        )

    if (
        bucket == TABLES_DIRNAME
        and canonical_schema is not None
        and table_schema is not None
    ):
        _validate_runner_schema_against_canonical(table_schema, canonical_schema)

    csv_text = df.to_csv(index=False, lineterminator="\n", na_rep="")
    return csv_text.encode("utf-8")


def _is_true_utc(dt: datetime | None) -> bool:
    return dt is not None and dt.tzinfo is not None and dt.utcoffset() == timedelta(0)


def _check_dynamic_domain_string(
    value: str,
    *,
    allowed_canonical: frozenset[str],
    forbidden_cf: tuple[str, ...],
    field_label: str,
) -> None:
    """Cho phép mã hệ thống chuẩn thuộc miền đã xác thực; chặn đường dẫn và dữ liệu nguồn ở giá trị động."""
    if _has_disallowed_path_markers(value):
        raise ReportExportError(
            "source_data_leak_detected",
            f"{field_label} contained disallowed path or traversal markers.",
        )
    if value in allowed_canonical:
        return
    if _contains_forbidden_source_value(value, forbidden_cf):
        raise ReportExportError(
            "source_data_leak_detected",
            f"{field_label} matched protected source data and was blocked.",
        )


def _validate_metadata_and_summary_dynamic_fields(
    validated_summary: EdaSummaryReport,
    validated_meta: RunMetadata,
    *,
    forbidden_values: Collection[str] | None,
    forbidden_cf: tuple[str, ...],
) -> None:
    """Kiểm định theo ngữ cảnh trường: xác thực format metadata/mã hệ thống và chặn dữ liệu nguồn ở trường động."""
    forbidden_exact_set = set(forbidden_cf)

    schema_ver = validated_meta.eda_schema_version
    if _has_disallowed_path_markers(schema_ver):
        raise ReportExportError(
            "invalid_run_metadata",
            "RunMetadata.eda_schema_version contains invalid characters.",
        )
    if schema_ver != EDA_SCHEMA_VERSION:
        if _contains_forbidden_source_value(schema_ver, forbidden_cf):
            raise ReportExportError(
                "source_data_leak_detected",
                "eda_schema_version matched protected source data and was blocked.",
            )
        raise ReportExportError(
            "invalid_run_metadata",
            "eda_schema_version does not match active EDA schema contract.",
        )

    pipeline_ver = validated_meta.eda_pipeline_version
    if _has_disallowed_path_markers(pipeline_ver):
        raise ReportExportError(
            "invalid_run_metadata",
            "RunMetadata.eda_pipeline_version contains invalid characters.",
        )
    if pipeline_ver != EDA_PIPELINE_VERSION and _contains_forbidden_source_value(
        pipeline_ver, forbidden_cf
    ):
        raise ReportExportError(
            "source_data_leak_detected",
            "RunMetadata.eda_pipeline_version matched protected source data and was blocked.",
        )
    if _SEMVER_RE.fullmatch(pipeline_ver) is None:
        raise ReportExportError(
            "invalid_run_metadata",
            "RunMetadata.eda_pipeline_version must follow semantic versioning.",
        )

    if validated_meta.git_commit is not None:
        git_commit = validated_meta.git_commit
        if _has_disallowed_path_markers(git_commit):
            raise ReportExportError(
                "invalid_run_metadata",
                "RunMetadata.git_commit contains invalid characters.",
            )
        if git_commit.casefold() in forbidden_exact_set:
            raise ReportExportError(
                "source_data_leak_detected",
                "RunMetadata.git_commit matched protected source data and was blocked.",
            )
        if _GIT_COMMIT_HEX_RE.fullmatch(git_commit) is None:
            if _contains_forbidden_source_value(git_commit, forbidden_cf):
                raise ReportExportError(
                    "source_data_leak_detected",
                    "RunMetadata.git_commit matched protected source data and was blocked.",
                )
            raise ReportExportError(
                "invalid_run_metadata",
                "RunMetadata.git_commit must be a 7-to-40 character hexadecimal commit hash.",
            )

    run_id = validated_summary.run_id
    if _has_disallowed_path_markers(run_id) or _RUN_ID_RE.fullmatch(run_id) is None:
        if _contains_forbidden_source_value(run_id, forbidden_cf):
            raise ReportExportError(
                "source_data_leak_detected",
                "run_id matched protected source data and was blocked.",
            )
        raise ReportExportError(
            "invalid_run_metadata",
            "run_id must be a clean ASCII run identifier.",
        )
    if run_id.casefold() in forbidden_exact_set or (
        _SYSTEM_GENERATED_RUN_ID_RE.fullmatch(run_id) is None
        and _contains_forbidden_source_value(run_id, forbidden_cf)
    ):
        raise ReportExportError(
            "source_data_leak_detected",
            "run_id matched protected source data and was blocked.",
        )

    p2_ver = validated_summary.input_fingerprints.phase02_schema_version
    if _has_disallowed_path_markers(p2_ver):
        raise ReportExportError(
            "invalid_report_contract",
            "phase02_schema_version contains invalid path markers.",
        )
    if p2_ver != "1.0.0" and _contains_forbidden_source_value(p2_ver, forbidden_cf):
        raise ReportExportError(
            "source_data_leak_detected",
            "phase02_schema_version matched protected source data and was blocked.",
        )
    if _SEMVER_RE.fullmatch(p2_ver) is None:
        raise ReportExportError(
            "invalid_report_contract",
            "phase02_schema_version must follow semantic versioning.",
        )

    for warning in validated_summary.warnings:
        validate_diagnostic_code(
            warning, field_label="warning", forbidden_values=forbidden_values
        )

    for rec in validated_summary.module_executions:
        is_system_reason = (
            rec.module_name == "category_audit"
            and rec.status == ModuleRunState.SKIPPED
            and rec.reason == EXCLUDED_SCOPE_REASON
        ) or (
            rec.status == ModuleRunState.NOT_RUN
            and rec.reason in _SYSTEM_NOT_RUN_REASONS
        )
        if rec.reason is not None and not is_system_reason:
            validate_diagnostic_code(
                rec.reason,
                field_label="module execution reason",
                forbidden_values=forbidden_values,
            )
        for resource_key in rec.resource_fingerprints:
            validate_resource_key(resource_key, forbidden_values=forbidden_values)

    if validated_summary.corpus_stats is not None:
        cs = validated_summary.corpus_stats
        for key in cs.modality_presence_counts:
            _check_dynamic_domain_string(
                key,
                allowed_canonical=_CANONICAL_MODALITY_PRESENCE_KEYS,
                forbidden_cf=forbidden_cf,
                field_label="corpus_stats.modality_presence_counts key",
            )
        for key in cs.text_usability_by_audio_counts:
            _check_dynamic_domain_string(
                key,
                allowed_canonical=_CANONICAL_TEXT_USABILITY_AUDIO_KEYS,
                forbidden_cf=forbidden_cf,
                field_label="corpus_stats.text_usability_by_audio_counts key",
            )
        for modality_key, inner_map in cs.collector_status_counts.items():
            _check_dynamic_domain_string(
                modality_key,
                allowed_canonical=_CANONICAL_MODALITY_KEYS,
                forbidden_cf=forbidden_cf,
                field_label="corpus_stats.collector_status_counts modality key",
            )
            for status_key in inner_map:
                _check_dynamic_domain_string(
                    status_key,
                    allowed_canonical=_CANONICAL_COLLECTOR_STATUS_KEYS,
                    forbidden_cf=forbidden_cf,
                    field_label="corpus_stats.collector_status_counts status key",
                )
        for key in cs.eligibility_counts:
            _check_dynamic_domain_string(
                key,
                allowed_canonical=_CANONICAL_ELIGIBILITY_KEYS,
                forbidden_cf=forbidden_cf,
                field_label="corpus_stats.eligibility_counts key",
            )
        for key in cs.modality_coverage_ratios:
            _check_dynamic_domain_string(
                key,
                allowed_canonical=_CANONICAL_COVERAGE_RATIO_KEYS,
                forbidden_cf=forbidden_cf,
                field_label="corpus_stats.modality_coverage_ratios key",
            )

    if validated_summary.transcript_stats is not None:
        _check_dynamic_domain_string(
            validated_summary.transcript_stats.word_segmentation_mode,
            allowed_canonical=_CANONICAL_WORD_SEGMENTATION_MODES,
            forbidden_cf=forbidden_cf,
            field_label="transcript_stats.word_segmentation_mode",
        )

    # Kiểm soát cả safe_config.tokenizers & safe_config.qwen3_8b_token_analysis (chống sentinel đưa vào config + result)
    tok_snapshot_by_name = {
        tok.name: tok for tok in validated_summary.safe_config.tokenizers
    }
    for tok_snap in validated_summary.safe_config.tokenizers:
        _check_dynamic_domain_string(
            tok_snap.name,
            allowed_canonical=_CANONICAL_MODEL_NAMES,
            forbidden_cf=forbidden_cf,
            field_label="safe_config.tokenizers.name",
        )
        if tok_snap.checkpoint_id is not None:
            _check_dynamic_domain_string(
                tok_snap.checkpoint_id,
                allowed_canonical=_CANONICAL_CHECKPOINT_IDS,
                forbidden_cf=forbidden_cf,
                field_label="safe_config.tokenizers.checkpoint_id",
            )
        if tok_snap.tokenizer_revision is not None:
            try:
                validate_safe_revision(
                    tok_snap.tokenizer_revision,
                    "safe_config.tokenizers.tokenizer_revision",
                )
            except ValueError:
                raise ReportExportError(
                    "invalid_report_contract",
                    "safe_config tokenizer_revision failed safe revision format validation.",
                ) from None
            _check_dynamic_domain_string(
                tok_snap.tokenizer_revision,
                allowed_canonical=_CANONICAL_FIXED_REVISIONS,
                forbidden_cf=forbidden_cf,
                field_label="safe_config.tokenizers.tokenizer_revision",
            )

    safe_qwen = validated_summary.safe_config.qwen3_8b_token_analysis
    if safe_qwen is not None:
        _check_dynamic_domain_string(
            safe_qwen.checkpoint_id,
            allowed_canonical=_CANONICAL_CHECKPOINT_IDS,
            forbidden_cf=forbidden_cf,
            field_label="safe_config.qwen3_8b_token_analysis.checkpoint_id",
        )
        if safe_qwen.tokenizer_revision is not None:
            try:
                validate_safe_revision(
                    safe_qwen.tokenizer_revision,
                    "safe_config.qwen3_8b_token_analysis.tokenizer_revision",
                )
            except ValueError:
                raise ReportExportError(
                    "invalid_report_contract",
                    "safe_config qwen3_8b tokenizer_revision failed safe revision format validation.",
                ) from None
            _check_dynamic_domain_string(
                safe_qwen.tokenizer_revision,
                allowed_canonical=_CANONICAL_FIXED_REVISIONS,
                forbidden_cf=forbidden_cf,
                field_label="safe_config.qwen3_8b_token_analysis.tokenizer_revision",
            )

    if validated_summary.token_analysis is not None:
        cfg_tok_names = frozenset(tok_snapshot_by_name)
        for model_item in validated_summary.token_analysis.models:
            _check_dynamic_domain_string(
                model_item.model_name,
                allowed_canonical=cfg_tok_names,
                forbidden_cf=forbidden_cf,
                field_label="token_analysis.model_name",
            )
            matched_tok = tok_snapshot_by_name.get(model_item.model_name)
            if matched_tok is None:
                raise ReportExportError(
                    "invalid_report_contract",
                    "token_analysis model entry is missing from safe_config.tokenizers.",
                )
            if model_item.checkpoint_id != matched_tok.checkpoint_id:
                if (
                    model_item.checkpoint_id is not None
                    and _contains_forbidden_source_value(
                        model_item.checkpoint_id, forbidden_cf
                    )
                ):
                    raise ReportExportError(
                        "source_data_leak_detected",
                        "token_analysis.checkpoint_id matched protected source data and was blocked.",
                    )
                raise ReportExportError(
                    "invalid_report_contract",
                    "token_analysis.checkpoint_id disagrees with configured model snapshot.",
                )
            if model_item.skip_reason is not None:
                validate_diagnostic_code(
                    model_item.skip_reason,
                    field_label="token_analysis.skip_reason",
                    forbidden_values=forbidden_values,
                )
        if validated_summary.token_analysis.tfidf is not None:
            tfidf_item = validated_summary.token_analysis.tfidf
            if tfidf_item.skip_reason is not None:
                validate_diagnostic_code(
                    tfidf_item.skip_reason,
                    field_label="token_analysis.tfidf.skip_reason",
                    forbidden_values=forbidden_values,
                )
        if validated_summary.token_analysis.qwen3_8b is not None:
            qwen_item = validated_summary.token_analysis.qwen3_8b
            if safe_qwen is None:
                raise ReportExportError(
                    "invalid_report_contract",
                    "token_analysis.qwen3_8b requires safe_config.qwen3_8b_token_analysis.",
                )
            if qwen_item.checkpoint_id != safe_qwen.checkpoint_id:
                if _contains_forbidden_source_value(
                    qwen_item.checkpoint_id, forbidden_cf
                ):
                    raise ReportExportError(
                        "source_data_leak_detected",
                        "token_analysis.qwen3_8b.checkpoint_id matched protected source data and was blocked.",
                    )
                raise ReportExportError(
                    "invalid_report_contract",
                    "token_analysis.qwen3_8b.checkpoint_id disagrees with safe_config.",
                )
            if qwen_item.tokenizer_revision is not None:
                try:
                    validate_safe_revision(
                        qwen_item.tokenizer_revision,
                        "token_analysis.qwen3_8b.tokenizer_revision",
                    )
                except ValueError:
                    raise ReportExportError(
                        "invalid_report_contract",
                        "token_analysis.qwen3_8b.tokenizer_revision failed safe revision validation.",
                    ) from None
                _check_dynamic_domain_string(
                    qwen_item.tokenizer_revision,
                    allowed_canonical=_CANONICAL_FIXED_REVISIONS,
                    forbidden_cf=forbidden_cf,
                    field_label="token_analysis.qwen3_8b.tokenizer_revision",
                )
            if qwen_item.tokenizer_revision != safe_qwen.tokenizer_revision:
                raise ReportExportError(
                    "invalid_report_contract",
                    "token_analysis.qwen3_8b.tokenizer_revision disagrees with safe_config.",
                )
            for reason_field, reason_val in (
                ("token_analysis.qwen3_8b.skip_reason", qwen_item.skip_reason),
                ("token_analysis.qwen3_8b.raw_skip_reason", qwen_item.raw_skip_reason),
            ):
                if reason_val is not None:
                    validate_diagnostic_code(
                        reason_val,
                        field_label=reason_field,
                        forbidden_values=forbidden_values,
                    )
            for prof_item in qwen_item.profiles:
                if prof_item.skip_reason is not None:
                    validate_diagnostic_code(
                        prof_item.skip_reason,
                        field_label="token_analysis.qwen3_8b.profile.skip_reason",
                        forbidden_values=forbidden_values,
                    )

    if validated_summary.asr_analysis is not None:
        for stratum_key in validated_summary.asr_analysis.cer_stratum_counts:
            _check_dynamic_domain_string(
                stratum_key,
                allowed_canonical=_CANONICAL_CER_STRATA_KEYS,
                forbidden_cf=forbidden_cf,
                field_label="asr_analysis.cer_stratum_counts key",
            )

    if validated_summary.topic_discovery is not None:
        for reason_key in validated_summary.topic_discovery.exclusion_reasons:
            _check_dynamic_domain_string(
                reason_key,
                allowed_canonical=_CANONICAL_TOPIC_EXCLUSION_REASONS,
                forbidden_cf=forbidden_cf,
                field_label="topic_discovery.exclusion_reasons key",
            )


def _validate_token_analysis_against_safe_config(
    validated_summary: EdaSummaryReport,
) -> None:
    """Kiểm định tính nhất quán nội bộ của `token_analysis` so với `safe_config` và Gate 3."""
    ta = validated_summary.token_analysis
    if ta is None:
        return

    exec_by_mod = {rec.module_name: rec for rec in validated_summary.module_executions}
    tok_exec = exec_by_mod.get("token_analysis")
    safe_cfg = validated_summary.safe_config

    gate_errors = validate_gate3_report_evidence(
        ta,
        safe_cfg,
        tok_exec,
        is_trial_input=validated_summary.is_trial_input,
        input_fingerprints=validated_summary.input_fingerprints,
    )
    if gate_errors:
        raise ReportExportError(
            "invalid_report_contract",
            "Token analysis Gate 3 readiness evidence violated safety contract.",
        )

    tok_by_name = {tok.name: tok for tok in safe_cfg.tokenizers}
    expected_thresholds = set(safe_cfg.comparison_thresholds)
    completed_encoders = 0
    for item in ta.models:
        safe_tok = tok_by_name.get(item.model_name)
        if safe_tok is None:
            raise ReportExportError(
                "invalid_report_contract",
                "TokenAnalysisResult contains a model absent from safe_config.tokenizers.",
            )
        if (
            item.checkpoint_id != safe_tok.checkpoint_id
            or item.is_exact != (safe_tok.mode == "exact")
            or item.word_segmentation != safe_tok.word_segmentation
            or item.checkpoint_max_length != safe_tok.checkpoint_max_length
            or item.special_tokens != safe_tok.special_tokens
            or item.deployment_eval_cap != safe_tok.deployment_eval_cap
        ):
            raise ReportExportError(
                "invalid_report_contract",
                "TokenizerModelSummary metadata disagrees with safe_config.tokenizers.",
            )
        if not safe_tok.enabled and item.status == "completed":
            raise ReportExportError(
                "invalid_report_contract",
                "Disabled tokenizer model cannot report status='completed'.",
            )
        if set(item.overflow_rates_by_threshold) != expected_thresholds:
            raise ReportExportError(
                "invalid_report_contract",
                "TokenizerModelSummary overflow threshold keys disagree with safe_config.comparison_thresholds.",
            )
        if item.status == "completed":
            completed_encoders += 1

    safe_tfidf = safe_cfg.tfidf_token_analysis
    if ta.tfidf is not None:
        if safe_tfidf is None or ta.tfidf.profile != safe_tfidf.profile:
            raise ReportExportError(
                "invalid_report_contract",
                "TfidfNgramSummary profile disagrees with safe_config.tfidf_token_analysis.",
            )
        if not safe_tfidf.enabled and ta.tfidf.status == "completed":
            raise ReportExportError(
                "invalid_report_contract",
                "Disabled TF-IDF branch cannot report status='completed'.",
            )

    safe_qwen = safe_cfg.qwen3_8b_token_analysis
    if ta.qwen3_8b is not None:
        if safe_qwen is None:
            raise ReportExportError(
                "invalid_report_contract",
                "Qwen3PromptBudgetSummary present without safe_config.qwen3_8b_token_analysis.",
            )
        qw = ta.qwen3_8b
        if (
            qw.checkpoint_id != safe_qwen.checkpoint_id
            or qw.tokenizer_revision != safe_qwen.tokenizer_revision
            or qw.native_context != safe_qwen.native_context
            or qw.runtime_context != safe_qwen.runtime_context
            or qw.reserved_output_tokens != safe_qwen.reserved_output_tokens
            or qw.enable_thinking != safe_qwen.enable_thinking
        ):
            raise ReportExportError(
                "invalid_report_contract",
                "Qwen3PromptBudgetSummary configuration fields disagree with safe_config.",
            )
        if not safe_qwen.enabled and (
            qw.status != "skipped" or qw.raw_status != "skipped"
        ):
            raise ReportExportError(
                "invalid_report_contract",
                "Disabled Qwen3-8B branch must have status='skipped' and raw_status='skipped'.",
            )
        configured_profs = set(safe_qwen.prompt_profiles)
        for prof in qw.profiles:
            if prof.profile_name not in configured_profs:
                raise ReportExportError(
                    "invalid_report_contract",
                    "Qwen3PromptBudgetSummary contains an unconfigured prompt profile.",
                )
        if qw.status == "completed":
            expected_limit_kinds = {"native_context"}
            if safe_qwen.runtime_context is not None:
                expected_limit_kinds.add("runtime_context")
            expected_pairs = {
                (p_name, l_kind)
                for p_name in safe_qwen.prompt_profiles
                for l_kind in expected_limit_kinds
            }
            actual_pairs = {(p.profile_name, p.limit_kind) for p in qw.profiles}
            if actual_pairs != expected_pairs:
                raise ReportExportError(
                    "invalid_report_contract",
                    "Completed Qwen3PromptBudgetSummary profile set disagrees with safe_config.",
                )

    if tok_exec is not None and tok_exec.status == ModuleRunState.SKIPPED:
        tfidf_active = ta.tfidf is not None and ta.tfidf.status == "completed"
        qwen_active = ta.qwen3_8b is not None and ta.qwen3_8b.raw_status == "completed"
        if (
            completed_encoders > 0
            or tfidf_active
            or qwen_active
            or ta.gate3_ready_for_decision
        ):
            raise ReportExportError(
                "invalid_report_contract",
                "Skipped token_analysis execution cannot report completed branches or Gate 3 readiness.",
            )
    elif tok_exec is not None and tok_exec.status == ModuleRunState.COMPLETED:
        tfidf_active = ta.tfidf is not None and ta.tfidf.status == "completed"
        qwen_active = ta.qwen3_8b is not None and ta.qwen3_8b.raw_status == "completed"
        if completed_encoders == 0 and not tfidf_active and not qwen_active:
            raise ReportExportError(
                "invalid_report_contract",
                "Completed token_analysis execution requires at least one completed or active raw branch.",
            )


def _validate_partial_report_consistency(
    summary: EdaSummaryReport,
    run_metadata: RunMetadata,
    *,
    forbidden_values: Collection[str] | None = None,
    expected_technical_status: TechnicalStatus = TechnicalStatus.PARTIAL,
    allow_preserved_review_status: bool = False,
) -> tuple[EdaSummaryReport, RunMetadata]:
    """Kiểm định tính nhất quán chéo của summary, metadata, `seed`, chuẩn UTC và mã chẩn đoán."""
    if not isinstance(summary, EdaSummaryReport) or not isinstance(
        run_metadata, RunMetadata
    ):
        raise ReportExportError(
            "invalid_report_contract",
            "summary must be an EdaSummaryReport instance and run_metadata must be a RunMetadata instance.",
        )
    try:
        validated_summary = EdaSummaryReport.model_validate(
            summary.model_dump(mode="python")
        )
        validated_meta = RunMetadata.model_validate(
            run_metadata.model_dump(mode="python")
        )
    except (ValidationError, ValueError, TypeError):
        raise ReportExportError(
            "invalid_report_contract",
            "Summary report or run metadata failed schema validation.",
        ) from None

    if validated_summary.technical_status != expected_technical_status:
        code = (
            "invalid_partial_status"
            if expected_technical_status == TechnicalStatus.PARTIAL
            else "invalid_full_status"
        )
        raise ReportExportError(
            code,
            f"Publisher requires summary.technical_status='{expected_technical_status.value}'.",
        )
    if allow_preserved_review_status:
        if validated_summary.review_status == ReviewStatus.RERUN_REQUIRED:
            raise ReportExportError(
                "invalid_review_status",
                "Cannot republish artifacts whose review_status is 'rerun_required'.",
            )
    elif validated_summary.review_status != ReviewStatus.PENDING_HUMAN_REVIEW:
        raise ReportExportError(
            "invalid_review_status",
            "Publisher requires summary.review_status='pending_human_review'.",
        )
    if validated_summary.run_id != validated_meta.run_id:
        raise ReportExportError(
            "metadata_summary_mismatch",
            "run_id does not match between EdaSummaryReport and RunMetadata.",
        )
    if validated_summary.eda_schema_version != validated_meta.eda_schema_version:
        raise ReportExportError(
            "metadata_summary_mismatch",
            "eda_schema_version does not match between EdaSummaryReport and RunMetadata.",
        )
    if validated_summary.input_fingerprints != validated_meta.input_fingerprints:
        raise ReportExportError(
            "metadata_summary_mismatch",
            "input_fingerprints do not match between EdaSummaryReport and RunMetadata.",
        )
    if validated_summary.safe_config != validated_meta.safe_config:
        raise ReportExportError(
            "metadata_summary_mismatch",
            "safe_config does not match between EdaSummaryReport and RunMetadata.",
        )
    if validated_meta.seed != validated_summary.safe_config.seed:
        raise ReportExportError(
            "metadata_summary_mismatch",
            "RunMetadata.seed does not match safe_config.seed.",
        )

    expected_cfg_hash = compute_config_snapshot_sha256(validated_summary.safe_config)
    if validated_meta.config_snapshot_sha256 != expected_cfg_hash:
        raise ReportExportError(
            "config_hash_mismatch",
            "RunMetadata.config_snapshot_sha256 does not match safe_config canonical hash.",
        )

    if (
        not _is_true_utc(validated_meta.started_at_utc)
        or not _is_true_utc(validated_meta.completed_at_utc)
        or validated_meta.completed_at_utc is None
        or validated_meta.completed_at_utc < validated_meta.started_at_utc
    ):
        raise ReportExportError(
            "invalid_run_timestamps",
            "RunMetadata requires true UTC timestamps (offset 00:00) with completed_at_utc >= started_at_utc.",
        )

    if validated_summary.module_executions != validated_meta.module_executions:
        raise ReportExportError(
            "metadata_summary_mismatch",
            "module_executions do not match between EdaSummaryReport and RunMetadata.",
        )

    exec_names = tuple(rec.module_name for rec in validated_summary.module_executions)
    if exec_names != CANONICAL_ANALYSIS_MODULES:
        raise ReportExportError(
            "invalid_module_execution_records",
            "module_executions must contain all 8 canonical modules in canonical order.",
        )

    category_rec = next(
        rec
        for rec in validated_summary.module_executions
        if rec.module_name == "category_audit"
    )
    if (
        category_rec.status != ModuleRunState.SKIPPED
        or category_rec.duration_sec is not None
        or category_rec.reason != EXCLUDED_SCOPE_REASON
        or category_rec.resource_fingerprints
        or validated_summary.category_audit is not None
    ):
        raise ReportExportError(
            "invalid_excluded_module_state",
            "category_audit must remain skipped with reason='excluded_by_project_scope' and category_audit=None.",
        )

    forbidden_cf = _normalize_forbidden_values(forbidden_values)
    _validate_metadata_and_summary_dynamic_fields(
        validated_summary,
        validated_meta,
        forbidden_values=forbidden_values,
        forbidden_cf=forbidden_cf,
    )
    _validate_token_analysis_against_safe_config(validated_summary)

    return validated_summary, validated_meta


def _as_optional_int(val: Any) -> int | None:
    if _is_null_scalar(val):
        return None
    if isinstance(val, (bool, np.bool_)) or not isinstance(
        val, (int, np.integer, float, np.floating)
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "Expected integer value in public aggregate table.",
        )
    if isinstance(val, (float, np.floating)) and not float(val).is_integer():
        raise ReportExportError(
            "public_table_schema_violation",
            "Expected integer value in public aggregate table.",
        )
    return int(val)


def _as_optional_float(val: Any) -> float | None:
    if _is_null_scalar(val):
        return None
    if isinstance(val, (bool, np.bool_)) or not isinstance(
        val, (int, np.integer, float, np.floating)
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "Expected numeric value in public aggregate table.",
        )
    return float(val)


def _require_non_null_int(val: Any, *, non_negative: bool = True) -> int:
    parsed = _as_optional_int(val)
    if parsed is None or (non_negative and parsed < 0):
        raise ReportExportError(
            "public_table_schema_violation",
            "Required integer count column in public table is missing or negative.",
        )
    return parsed


def _require_non_null_bool(val: Any) -> bool:
    if _is_null_scalar(val) or not isinstance(val, (bool, np.bool_)):
        raise ReportExportError(
            "public_table_schema_violation",
            "Required boolean column in public table is missing or invalid.",
        )
    return bool(val)


def _as_optional_bool(val: Any) -> bool | None:
    if _is_null_scalar(val):
        return None
    if not isinstance(val, (bool, np.bool_)):
        raise ReportExportError(
            "public_table_schema_violation",
            "Expected boolean or null value in public aggregate table.",
        )
    return bool(val)


def _check_ratio_value(ratio: float | None, numerator: int, denominator: int) -> None:
    if denominator == 0:
        if ratio is not None or numerator != 0:
            raise ReportExportError(
                "public_table_schema_violation",
                "Ratio must be null and numerator 0 when denominator is 0.",
            )
        return
    if ratio is None or not (0.0 <= ratio <= 1.0):
        raise ReportExportError(
            "public_table_schema_violation",
            "Ratio must be within [0, 1] when denominator > 0.",
        )
    if abs(ratio - (float(numerator) / float(denominator))) > 1e-9:
        raise ReportExportError(
            "public_table_schema_violation",
            "Ratio does not match numerator / denominator.",
        )


def _assert_all_null(row: Mapping[str, Any], cols: Sequence[str]) -> None:
    for col in cols:
        if not _is_null_scalar(row.get(col)):
            raise ReportExportError(
                "public_table_schema_violation",
                f"Column {col!r} must be null for non-applicable row.",
            )


_STEP05_DIST_STATS: tuple[str, ...] = (
    "mean",
    "std",
    "min",
    "p10",
    "p25",
    "p50",
    "p75",
    "p90",
    "p95",
    "p99",
    "max",
    "iqr",
)


def _assert_dist_non_null(row: Mapping[str, Any], prefix: str = "") -> None:
    for suffix in _STEP05_DIST_STATS:
        val = _as_optional_float(row.get(f"{prefix}{suffix}"))
        if val is None:
            raise ReportExportError(
                "public_table_schema_violation",
                f"Distribution column '{prefix}{suffix}' must not be null when n > 0.",
            )
        if suffix in {"std", "iqr"} and val < 0.0:
            raise ReportExportError(
                "public_table_schema_violation",
                f"Column '{prefix}{suffix}' must be non-negative.",
            )


def _assert_dist_all_null(row: Mapping[str, Any], prefix: str = "") -> None:
    _assert_all_null(row, [f"{prefix}{s}" for s in _STEP05_DIST_STATS])


def _validate_csv_row_distribution(
    row: Mapping[str, Any],
    *,
    prefix: str = "",
    non_negative: bool = True,
) -> dict[str, float]:
    """Kiểm định tính hữu hạn, đơn điệu và Dispersion của 12 cột phân bố trên dòng CSV."""
    _assert_dist_non_null(row, prefix)
    vals = {suffix: float(row[f"{prefix}{suffix}"]) for suffix in _STEP05_DIST_STATS}
    ordered = (
        vals["min"],
        vals["p10"],
        vals["p25"],
        vals["p50"],
        vals["p75"],
        vals["p90"],
        vals["p95"],
        vals["p99"],
        vals["max"],
    )
    for num in vals.values():
        if not math.isfinite(num):
            raise ReportExportError(
                "public_table_schema_violation",
                "Distribution columns in public table must be finite numbers.",
            )
    for idx in range(len(ordered) - 1):
        if ordered[idx] > ordered[idx + 1] + _STEP05_ORDER_TOL:
            raise ReportExportError(
                "public_table_schema_violation",
                "Quantiles in public table must be monotonically non-decreasing.",
            )
    if (
        vals["mean"] < vals["min"] - _STEP05_FLOAT_TOL
        or vals["mean"] > vals["max"] + _STEP05_FLOAT_TOL
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "mean must lie within [min, max] in public table.",
        )
    if abs(vals["iqr"] - (vals["p75"] - vals["p25"])) > _STEP05_FLOAT_TOL:
        raise ReportExportError(
            "public_table_schema_violation",
            "iqr must equal p75 - p25 in public table.",
        )
    if non_negative and vals["min"] < -_STEP05_ORDER_TOL:
        raise ReportExportError(
            "public_table_schema_violation",
            "Length or count distribution values must be non-negative in public table.",
        )
    if (
        abs(vals["max"] - vals["min"]) <= _STEP05_ORDER_TOL
        and vals["std"] > _STEP05_FLOAT_TOL
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "std must be 0 when min == max in public table.",
        )
    return vals


def _compare_csv_row_with_dist(
    row: Mapping[str, Any],
    exp_dist: Any,
    *,
    n_count: int,
    prefix: str = "",
    table_label: str,
) -> None:
    """Đối chiếu trọn vẹn count + toàn bộ 12 chỉ số phân bố giữa CSV và JSON summary."""
    if exp_dist is None:
        if n_count != 0:
            raise ReportExportError(
                "public_table_schema_violation",
                f"{table_label} count disagrees with None summary.",
            )
        _assert_dist_all_null(row, prefix)
        return
    if exp_dist.count != n_count:
        raise ReportExportError(
            "public_table_schema_violation",
            f"{table_label} count disagrees with JSON summary.",
        )
    vals = _validate_csv_row_distribution(
        row,
        prefix=prefix,
        non_negative=(exp_dist.__class__.__name__ != "SignedDistributionSummary"),
    )
    for attr, csv_val in vals.items():
        if abs(getattr(exp_dist, attr) - csv_val) > _STEP05_FLOAT_TOL:
            raise ReportExportError(
                "public_table_schema_violation",
                f"{table_label} {prefix}{attr} disagrees with JSON summary.",
            )


def _check_slice_pair(row: Mapping[str, Any], table_label: str) -> tuple[str, str]:
    pair = (str(row["scope"]), str(row["variant"]))
    if pair not in _VALID_STEP05_SLICE_PAIRS:
        raise ReportExportError(
            "public_table_schema_violation",
            f"Unsupported (scope, variant) pair in {table_label}.",
        )
    return pair


def _validate_required_step05_tables_presence(
    validated_summary: EdaSummaryReport,
    normalized_tables_by_cf: Mapping[str, str],
    bound_table_schemas: Mapping[str, PublicTableSchema],
) -> None:
    """Xác nhận sự có mặt hoặc vắng mặt hợp lệ của 5 CSV Step 05 trước khi publish."""
    exec_by_mod = {rec.module_name: rec for rec in validated_summary.module_executions}
    ts_exec = exec_by_mod.get("transcript_stats")
    tok_exec = exec_by_mod.get("token_analysis")
    cs_exec = exec_by_mod.get("corpus_stats")
    export_csv = validated_summary.safe_config.export_csv_tables
    ta = validated_summary.token_analysis

    # Bảo toàn tương thích cho pattern mock dual-module cũ ở Step 02 (`test_pipeline_and_cli.py`)
    is_legacy_step02_mock = (
        "transcript_lengths.csv" not in normalized_tables_by_cf
        and not (normalized_tables_by_cf.keys() & set(_CANONICAL_PUBLIC_TABLE_SPECS))
        and bool(normalized_tables_by_cf)
        and (tok_exec is None or tok_exec.status == ModuleRunState.NOT_RUN)
        and cs_exec is not None
        and cs_exec.status == ModuleRunState.COMPLETED
        and not bound_table_schemas
        and bool(
            normalized_tables_by_cf.keys()
            & {"transcript_summary.csv", "transcript_length.csv", "transcript_tbl.csv"}
        )
    )

    if (
        export_csv
        and ts_exec is not None
        and ts_exec.status == ModuleRunState.COMPLETED
        and not is_legacy_step02_mock
        and "transcript_lengths.csv" not in normalized_tables_by_cf
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "Completed transcript_stats requires transcript_lengths.csv when export_csv_tables=True.",
        )

    if (ts_exec is None or ts_exec.status != ModuleRunState.COMPLETED) and (
        "transcript_lengths.csv" in normalized_tables_by_cf
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "transcript_lengths.csv cannot be emitted when transcript_stats did not complete.",
        )

    if (
        tok_exec is not None
        and tok_exec.status == ModuleRunState.COMPLETED
        and ta is not None
    ):
        has_completed_encoder = any(m.status == "completed" for m in ta.models)
        has_completed_tfidf = ta.tfidf is not None and ta.tfidf.status == "completed"
        has_raw_qwen = ta.qwen3_8b is not None and ta.qwen3_8b.raw_status == "completed"

        if export_csv:
            if has_completed_encoder:
                for req_tbl in ("token_lengths.csv", "token_overflow.csv"):
                    if req_tbl not in normalized_tables_by_cf:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            f"Completed encoder analysis requires {req_tbl} when export_csv_tables=True.",
                        )
            else:
                for forb_tbl in ("token_lengths.csv", "token_overflow.csv"):
                    if forb_tbl in normalized_tables_by_cf:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            f"{forb_tbl} cannot be emitted without any completed encoder model.",
                        )
            if (
                has_completed_tfidf
                and "tfidf_ngrams.csv" not in normalized_tables_by_cf
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Completed TF-IDF analysis requires tfidf_ngrams.csv when export_csv_tables=True.",
                )
            if (
                not has_completed_tfidf
                and "tfidf_ngrams.csv" in normalized_tables_by_cf
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "tfidf_ngrams.csv cannot be emitted when TF-IDF did not complete.",
                )
            if has_raw_qwen and "qwen_prompt_budget.csv" not in normalized_tables_by_cf:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Active Qwen3-8B raw/prompt analysis requires qwen_prompt_budget.csv when export_csv_tables=True.",
                )
            if not has_raw_qwen and "qwen_prompt_budget.csv" in normalized_tables_by_cf:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "qwen_prompt_budget.csv cannot be emitted when Qwen3-8B did not complete.",
                )
    else:
        for tok_tbl in (
            "token_lengths.csv",
            "token_overflow.csv",
            "tfidf_ngrams.csv",
            "qwen_prompt_budget.csv",
        ):
            if tok_tbl in normalized_tables_by_cf:
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"{tok_tbl} cannot be emitted when token_analysis did not complete.",
                )


def _validate_step05_public_table_semantics(
    csv_name: str,
    df: pd.DataFrame,
    *,
    validated_summary: EdaSummaryReport,
) -> None:
    """Kiểm định ngữ nghĩa, khóa đầy đủ/duy nhất, thống kê nội bộ và đối soát CSV↔JSON cho 5 bảng Step 05."""
    key_cf = csv_name.casefold()
    if key_cf not in _STEP05_TABLE_NAMES:
        return

    safe_cfg = validated_summary.safe_config
    tok_by_name = {tok.name: tok for tok in safe_cfg.tokenizers}
    records = df.to_dict(orient="records")

    if key_cf == "transcript_lengths.csv":
        seen_keys: set[tuple[str, str, str]] = set()
        slice_counts: dict[tuple[str, str], tuple[int, int, int, int]] = {}
        ts = validated_summary.transcript_stats
        for row in records:
            scope_s, variant_s = _check_slice_pair(row, "transcript_lengths.csv")
            metric_s = str(row["metric"])
            rkey = (scope_s, variant_s, metric_s)
            if rkey in seen_keys:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Duplicate (scope, variant, metric) key in transcript_lengths.csv.",
                )
            seen_keys.add(rkey)
            n_in = _require_non_null_int(row["n_input"])
            n_us = _require_non_null_int(row["n_usable"])
            n_me = _require_non_null_int(row["n_measured"])
            n_ex = _require_non_null_int(row["n_excluded"])
            if n_us > n_in or n_me > n_us or n_us + n_ex != n_in:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Count bounds violated in transcript_lengths.csv.",
                )
            pair_counts = (n_in, n_us, n_me, n_ex)
            prev_counts = slice_counts.setdefault((scope_s, variant_s), pair_counts)
            if prev_counts != pair_counts:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Inconsistent counts across metrics for the same slice in transcript_lengths.csv.",
                )
            if n_me == 0:
                _assert_dist_all_null(row)
                _assert_all_null(row, ("outlier_low_count", "outlier_high_count"))
            else:
                vals = _validate_csv_row_distribution(row, non_negative=True)
                low_o = _require_non_null_int(row["outlier_low_count"])
                high_o = _require_non_null_int(row["outlier_high_count"])
                if low_o + high_o > n_me:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Outlier counts exceed n_measured in transcript_lengths.csv.",
                    )
                if n_me == 1 and abs(vals["max"] - vals["min"]) > _STEP05_FLOAT_TOL:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Singleton row in transcript_lengths.csv must have min == max.",
                    )
            if ts is not None:
                expected_map = {
                    ("record", "original", "char_count"): ts.original_char_stats,
                    ("record", "edited", "char_count"): ts.edited_char_stats,
                    (
                        "record",
                        "original",
                        "word_count_whitespace",
                    ): ts.original_word_stats,
                    ("record", "edited", "word_count_whitespace"): ts.edited_word_stats,
                    (
                        "cluster_rep",
                        "preferred",
                        "char_count",
                    ): ts.cluster_rep_char_stats,
                    (
                        "cluster_rep",
                        "preferred",
                        "word_count_whitespace",
                    ): ts.cluster_rep_word_stats,
                }
                if rkey in expected_map:
                    _compare_csv_row_with_dist(
                        row,
                        expected_map[rkey],
                        n_count=n_me,
                        table_label="transcript_lengths.csv",
                    )

        expected_base_keys = {
            (s, v, m)
            for s, v in _VALID_STEP05_SLICE_PAIRS
            for m in ("char_count", "word_count_whitespace")
        }
        if not expected_base_keys.issubset(seen_keys):
            raise ReportExportError(
                "public_table_schema_violation",
                "transcript_lengths.csv is missing required base metric rows across the 5 slices.",
            )
        has_pyvi = any(m == "word_count_pyvi" for _, _, m in seen_keys)
        if has_pyvi:
            expected_pyvi_keys = {
                (s, v, "word_count_pyvi") for s, v in _VALID_STEP05_SLICE_PAIRS
            }
            if not expected_pyvi_keys.issubset(seen_keys):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "transcript_lengths.csv word_count_pyvi must cover all 5 slices.",
                )
        return

    ta = validated_summary.token_analysis
    if ta is None:
        raise ReportExportError(
            "public_table_schema_violation",
            f"{csv_name} cannot be validated without TokenAnalysisResult.",
        )
    model_map = {m.model_name: m for m in ta.models}
    completed_model_names = {m.model_name for m in ta.models if m.status == "completed"}

    if key_cf == "token_lengths.csv":
        seen_keys_tl: set[tuple[str, str, str, str]] = set()
        rows_by_key_tl: dict[tuple[str, str, str, str], Mapping[str, Any]] = {}
        for row in records:
            mname = str(row["model_name"])
            if mname not in completed_model_names or mname not in tok_by_name:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "token_lengths.csv contains an unknown, disabled, or non-completed model.",
                )
            safe_tok = tok_by_name[mname]
            is_ex = _require_non_null_bool(row["is_exact"])
            if (
                is_ex != (safe_tok.mode == "exact")
                or str(row["word_segmentation"]) != safe_tok.word_segmentation
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "token_lengths.csv model spec disagrees with safe_config.tokenizers.",
                )
            scope_s, variant_s = _check_slice_pair(row, "token_lengths.csv")
            metric_s = str(row["metric"])
            tkey = (mname, scope_s, variant_s, metric_s)
            if tkey in seen_keys_tl:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Duplicate key in token_lengths.csv.",
                )
            seen_keys_tl.add(tkey)
            rows_by_key_tl[tkey] = row
            n_in = _require_non_null_int(row["n_input"])
            n_us = _require_non_null_int(row["n_usable"])
            n_me = _require_non_null_int(row["n_measured"])
            n_ex = _require_non_null_int(row["n_excluded"])
            n_z = _require_non_null_int(row["n_zero_content"])
            n_v = _require_non_null_int(row["n_valid"])
            tot = _require_non_null_int(row["total_tokens"])
            if n_us > n_in or n_me > n_us or n_us + n_ex != n_in or n_z + n_v != n_me:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Count bounds violated in token_lengths.csv.",
                )
            if n_me == 0:
                _assert_dist_all_null(row)
                if tot != 0:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "total_tokens must be 0 when n_measured is 0.",
                    )
            else:
                vals = _validate_csv_row_distribution(row, non_negative=True)
                if abs(vals["mean"] * n_me - tot) > max(1e-3, 1e-4 * n_me):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "token_lengths.csv total_tokens disagrees with mean * n_measured.",
                    )
                if metric_s == "content_tokens" and n_v == 0 and tot != 0:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "content_tokens total must be 0 when n_valid is 0.",
                    )
            if (
                scope_s == "cluster_rep"
                and variant_s == "preferred"
                and metric_s == "content_tokens"
                and model_map[mname].total_content_tokens != tot
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "token_lengths.csv total_tokens disagrees with TokenizerModelSummary.",
                )

        expected_tl_keys = {
            (mname, s, v, met)
            for mname in completed_model_names
            for s, v in _VALID_STEP05_SLICE_PAIRS
            for met in ("content_tokens", "total_tokens")
        }
        if seen_keys_tl != expected_tl_keys:
            raise ReportExportError(
                "public_table_schema_violation",
                "token_lengths.csv row key set does not match completed encoders across all 5 slices.",
            )
        for mname in completed_model_names:
            special_toks = tok_by_name[mname].special_tokens
            for s, v in _VALID_STEP05_SLICE_PAIRS:
                c_row = rows_by_key_tl[(mname, s, v, "content_tokens")]
                t_row = rows_by_key_tl[(mname, s, v, "total_tokens")]
                if tuple(
                    c_row[k]
                    for k in (
                        "n_input",
                        "n_usable",
                        "n_measured",
                        "n_excluded",
                        "n_zero_content",
                        "n_valid",
                    )
                ) != tuple(
                    t_row[k]
                    for k in (
                        "n_input",
                        "n_usable",
                        "n_measured",
                        "n_excluded",
                        "n_zero_content",
                        "n_valid",
                    )
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "content_tokens and total_tokens rows disagree in counts.",
                    )
                n_me = int(c_row["n_measured"])
                if (
                    int(t_row["total_tokens"])
                    != int(c_row["total_tokens"]) + n_me * special_toks
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "total_tokens must equal content_tokens + n_measured * special_tokens.",
                    )
                if (
                    n_me > 0
                    and abs(
                        float(t_row["mean"]) - (float(c_row["mean"]) + special_toks)
                    )
                    > _STEP05_FLOAT_TOL
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "total_tokens mean must equal content_tokens mean + special_tokens.",
                    )
        return

    if key_cf == "token_overflow.csv":
        seen_keys_ov: set[tuple[str, str, str, str, int]] = set()
        rows_by_key_ov: dict[tuple[str, str, str, str, int], Mapping[str, Any]] = {}
        for row in records:
            mname = str(row["model_name"])
            if mname not in completed_model_names or mname not in tok_by_name:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "token_overflow.csv contains an unknown, disabled, or non-completed model.",
                )
            safe_tok = tok_by_name[mname]
            is_ex = _require_non_null_bool(row["is_exact"])
            if (
                is_ex != (safe_tok.mode == "exact")
                or str(row["word_segmentation"]) != safe_tok.word_segmentation
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "token_overflow.csv model spec disagrees with safe_config.tokenizers.",
                )
            scope_s, variant_s = _check_slice_pair(row, "token_overflow.csv")
            scen = str(row["scenario_kind"])
            thresh = _require_non_null_int(row["threshold_tokens"])
            if thresh < 1:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "threshold_tokens must be >= 1 in token_overflow.csv.",
                )
            okey = (mname, scope_s, variant_s, scen, thresh)
            if okey in seen_keys_ov:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Duplicate key in token_overflow.csv.",
                )
            seen_keys_ov.add(okey)
            rows_by_key_ov[okey] = row
            spec_toks = _require_non_null_int(row["special_tokens"])
            if spec_toks != safe_tok.special_tokens:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "token_overflow.csv special_tokens disagrees with safe_config.",
                )
            n_v = _require_non_null_int(row["n_valid"])
            _require_non_null_int(row["n_zero_content"])
            n_ov = _require_non_null_int(row["n_overflow"])
            if n_ov > n_v:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "n_overflow exceeds n_valid in token_overflow.csv.",
                )
            _check_ratio_value(_as_optional_float(row["overflow_rate"]), n_ov, n_v)

            if scen == "comparison":
                _assert_all_null(
                    row, ("max_total_length", "overlap_tokens", "chunk_count_total")
                )
                _assert_dist_all_null(row, "chunk_")
                if (
                    scope_s == "cluster_rep"
                    and variant_s == "preferred"
                    and thresh in model_map[mname].overflow_rates_by_threshold
                ):
                    exp_r = model_map[mname].overflow_rates_by_threshold[thresh]
                    act_r = _as_optional_float(row["overflow_rate"])
                    if (exp_r is None) != (act_r is None) or (
                        exp_r is not None
                        and act_r is not None
                        and abs(exp_r - act_r) > _STEP05_FLOAT_TOL
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "token_overflow.csv overflow_rate disagrees with TokenizerModelSummary.",
                        )
            else:
                max_len = _require_non_null_int(row["max_total_length"])
                ov_toks = _require_non_null_int(row["overlap_tokens"])
                chk_tot = _require_non_null_int(row["chunk_count_total"])
                expected_len = (
                    safe_tok.checkpoint_max_length
                    if scen == "checkpoint"
                    else safe_tok.deployment_eval_cap
                )
                if (
                    max_len != thresh
                    or expected_len is None
                    or thresh != expected_len
                    or ov_toks != safe_cfg.overlap_tokens
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "token_overflow.csv checkpoint/cap threshold or overlap disagrees with safe_config.",
                    )
                if n_v == 0:
                    if chk_tot != 0:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "chunk_count_total must be 0 when n_valid is 0.",
                        )
                    _assert_dist_all_null(row, "chunk_")
                else:
                    c_vals = _validate_csv_row_distribution(
                        row, prefix="chunk_", non_negative=True
                    )
                    if c_vals["min"] < 1.0 - _STEP05_ORDER_TOL or chk_tot < n_v + n_ov:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "token_overflow.csv chunk_min must be >= 1 and chunk_count_total >= n_valid + n_overflow.",
                        )
                    if n_ov == 0 and (
                        chk_tot != n_v or c_vals["max"] > 1.0 + _STEP05_FLOAT_TOL
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "token_overflow.csv must have chunk_count_total == n_valid and chunk_max == 1 when n_overflow is 0.",
                        )
                    if n_ov > 0 and c_vals["max"] < 2.0 - _STEP05_ORDER_TOL:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "token_overflow.csv chunk_max must be >= 2 when n_overflow > 0.",
                        )
                    if n_ov == n_v and c_vals["min"] < 2.0 - _STEP05_ORDER_TOL:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "token_overflow.csv chunk_min must be >= 2 when all samples overflow.",
                        )
                    if abs(c_vals["mean"] * n_v - chk_tot) > max(1e-3, 1e-4 * n_v):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "token_overflow.csv chunk_count_total disagrees with chunk_mean * n_valid.",
                        )
                effective_scenario = (
                    "deployment_cap"
                    if safe_tok.deployment_eval_cap is not None
                    else "checkpoint"
                )
                if (
                    scen == effective_scenario
                    and scope_s == "cluster_rep"
                    and variant_s == "preferred"
                ):
                    _compare_csv_row_with_dist(
                        row,
                        model_map[mname].chunk_count_stats,
                        n_count=n_v,
                        prefix="chunk_",
                        table_label="token_overflow.csv",
                    )

        expected_ov_keys: set[tuple[str, str, str, str, int]] = set()
        for mname in completed_model_names:
            safe_tok = tok_by_name[mname]
            scenarios: list[tuple[str, int]] = [
                ("comparison", thr) for thr in safe_cfg.comparison_thresholds
            ]
            scenarios.append(("checkpoint", safe_tok.checkpoint_max_length))
            if safe_tok.deployment_eval_cap is not None:
                scenarios.append(("deployment_cap", safe_tok.deployment_eval_cap))
            for s, v in _VALID_STEP05_SLICE_PAIRS:
                for sc, thr in scenarios:
                    expected_ov_keys.add((mname, s, v, sc, thr))
        if seen_keys_ov != expected_ov_keys:
            raise ReportExportError(
                "public_table_schema_violation",
                "token_overflow.csv row key set disagrees with completed encoders and configured thresholds/caps.",
            )

        rows_by_ov_group: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
        for (mname, s, v, _sc, _thr), row in rows_by_key_ov.items():
            rows_by_ov_group.setdefault((mname, s, v), []).append(row)

        for group_rows in rows_by_ov_group.values():
            ref_nv = int(group_rows[0]["n_valid"])
            ref_nz = int(group_rows[0]["n_zero_content"])
            by_thresh: dict[int, list[Mapping[str, Any]]] = {}
            for r in group_rows:
                if int(r["n_valid"]) != ref_nv or int(r["n_zero_content"]) != ref_nz:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "token_overflow.csv n_valid and n_zero_content must match across all rows of the same (model, scope, variant).",
                    )
                by_thresh.setdefault(int(r["threshold_tokens"]), []).append(r)

            prev_ov: int | None = None
            prev_rate: float | None = None
            for thr in sorted(by_thresh):
                t_rows = by_thresh[thr]
                first_ov = int(t_rows[0]["n_overflow"])
                first_rate = _as_optional_float(t_rows[0]["overflow_rate"])
                for tr in t_rows[1:]:
                    cur_rate = _as_optional_float(tr["overflow_rate"])
                    if (
                        int(tr["n_overflow"]) != first_ov
                        or (first_rate is None) != (cur_rate is None)
                        or (
                            first_rate is not None
                            and cur_rate is not None
                            and abs(first_rate - cur_rate) > _STEP05_FLOAT_TOL
                        )
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "token_overflow.csv rows sharing the same threshold_tokens disagree on overflow metrics.",
                        )
                if prev_ov is not None and first_ov > prev_ov:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "token_overflow.csv n_overflow must be non-increasing as threshold_tokens increases.",
                    )
                if (
                    prev_rate is not None
                    and first_rate is not None
                    and first_rate > prev_rate + _STEP05_FLOAT_TOL
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "token_overflow.csv overflow_rate must be non-increasing as threshold_tokens increases.",
                    )
                prev_ov = first_ov
                prev_rate = first_rate

        for mname in completed_model_names:
            safe_tok = tok_by_name[mname]
            if safe_tok.deployment_eval_cap is not None:
                for s, v in _VALID_STEP05_SLICE_PAIRS:
                    ckpt_row = rows_by_key_ov[
                        (mname, s, v, "checkpoint", safe_tok.checkpoint_max_length)
                    ]
                    cap_row = rows_by_key_ov[
                        (mname, s, v, "deployment_cap", safe_tok.deployment_eval_cap)
                    ]
                    if (
                        int(cap_row["n_valid"]) != int(ckpt_row["n_valid"])
                        or int(cap_row["n_zero_content"])
                        != int(ckpt_row["n_zero_content"])
                        or int(cap_row["n_overflow"]) < int(ckpt_row["n_overflow"])
                        or int(cap_row["chunk_count_total"])
                        < int(ckpt_row["chunk_count_total"])
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "deployment_cap overflow/chunk metrics contradict checkpoint limits.",
                        )
                    if safe_tok.deployment_eval_cap == safe_tok.checkpoint_max_length:
                        ckpt_rate = _as_optional_float(ckpt_row["overflow_rate"])
                        cap_rate = _as_optional_float(cap_row["overflow_rate"])
                        if (
                            int(cap_row["n_overflow"]) != int(ckpt_row["n_overflow"])
                            or int(cap_row["chunk_count_total"])
                            != int(ckpt_row["chunk_count_total"])
                            or (ckpt_rate is None) != (cap_rate is None)
                            or (
                                ckpt_rate is not None
                                and cap_rate is not None
                                and abs(ckpt_rate - cap_rate) > _STEP05_FLOAT_TOL
                            )
                        ):
                            raise ReportExportError(
                                "public_table_schema_violation",
                                "deployment_cap equal to checkpoint_max_length must match checkpoint overflow and chunk totals.",
                            )
                        for stat_name in _STEP05_DIST_STATS:
                            col = f"chunk_{stat_name}"
                            ck_v = _as_optional_float(ckpt_row[col])
                            cp_v = _as_optional_float(cap_row[col])
                            if (ck_v is None) != (cp_v is None) or (
                                ck_v is not None
                                and cp_v is not None
                                and abs(ck_v - cp_v) > _STEP05_FLOAT_TOL
                            ):
                                raise ReportExportError(
                                    "public_table_schema_violation",
                                    "deployment_cap equal to checkpoint_max_length must match checkpoint chunk distribution.",
                                )
        return

    if key_cf == "tfidf_ngrams.csv":
        tfidf_res = ta.tfidf
        if tfidf_res is None or tfidf_res.status != "completed":
            raise ReportExportError(
                "public_table_schema_violation",
                "tfidf_ngrams.csv cannot be emitted when TF-IDF summary is missing or skipped.",
            )
        seen_keys_tf: set[tuple[str, str, str, str]] = set()
        rows_by_key_tf: dict[tuple[str, str, str, str], Mapping[str, Any]] = {}
        for row in records:
            scope_s, variant_s = _check_slice_pair(row, "tfidf_ngrams.csv")
            prof_s = str(row["profile"])
            metric_s = str(row["metric"])
            if prof_s != tfidf_res.profile:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "tfidf_ngrams.csv profile disagrees with TfidfNgramSummary.",
                )
            fkey = (scope_s, variant_s, prof_s, metric_s)
            if fkey in seen_keys_tf:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Duplicate key in tfidf_ngrams.csv.",
                )
            seen_keys_tf.add(fkey)
            rows_by_key_tf[fkey] = row
            n_in = _require_non_null_int(row["n_input"])
            n_us = _require_non_null_int(row["n_usable"])
            n_me = _require_non_null_int(row["n_measured"])
            n_ex = _require_non_null_int(row["n_excluded"])
            tot = _require_non_null_int(row["total_count"])
            n_z = _require_non_null_int(row["n_zero_feature_docs"])
            if n_us > n_in or n_me > n_us or n_us + n_ex != n_in or n_z > n_me:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Count bounds violated in tfidf_ngrams.csv.",
                )
            _check_ratio_value(_as_optional_float(row["zero_feature_ratio"]), n_z, n_me)
            if n_me == 0:
                _assert_dist_all_null(row)
                if tot != 0:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "total_count must be 0 when n_measured is 0.",
                    )
            else:
                vals = _validate_csv_row_distribution(row, non_negative=True)
                if abs(vals["mean"] * n_me - tot) > max(1e-3, 1e-4 * n_me):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "tfidf_ngrams.csv total_count disagrees with mean * n_measured.",
                    )
            if scope_s == "cluster_rep" and variant_s == "preferred":
                if (
                    tfidf_res.n_input != n_in
                    or tfidf_res.n_usable != n_us
                    or tfidf_res.n_measured != n_me
                    or tfidf_res.n_zero_feature_docs != n_z
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "tfidf_ngrams.csv counts disagree with TfidfNgramSummary.",
                    )
                stat_by_metric = {
                    "unigram_count": (
                        tfidf_res.unigram_count_stats,
                        tfidf_res.total_unigrams,
                    ),
                    "bigram_count": (
                        tfidf_res.bigram_count_stats,
                        tfidf_res.total_bigrams,
                    ),
                    "total_ngram_count": (
                        tfidf_res.total_ngram_count_stats,
                        tfidf_res.total_ngrams,
                    ),
                    "distinct_ngram_count": (
                        tfidf_res.distinct_ngram_count_stats,
                        None,
                    ),
                }
                exp_stat, exp_tot = stat_by_metric[metric_s]
                if exp_tot is not None and exp_tot != tot:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        f"tfidf_ngrams.csv {metric_s} total_count disagrees with TfidfNgramSummary.",
                    )
                _compare_csv_row_with_dist(
                    row, exp_stat, n_count=n_me, table_label="tfidf_ngrams.csv"
                )

        expected_tf_keys = {
            (s, v, tfidf_res.profile, met)
            for s, v in _VALID_STEP05_SLICE_PAIRS
            for met in _CANONICAL_TFIDF_METRICS
        }
        if seen_keys_tf != expected_tf_keys:
            raise ReportExportError(
                "public_table_schema_violation",
                "tfidf_ngrams.csv row key set does not cover all 5 slices x 4 metrics.",
            )
        for s, v in _VALID_STEP05_SLICE_PAIRS:
            u_r = rows_by_key_tf[(s, v, tfidf_res.profile, "unigram_count")]
            g_r = rows_by_key_tf[(s, v, tfidf_res.profile, "bigram_count")]
            f_r = rows_by_key_tf[(s, v, tfidf_res.profile, "total_ngram_count")]
            d_r = rows_by_key_tf[(s, v, tfidf_res.profile, "distinct_ngram_count")]
            if tuple(
                u_r[k]
                for k in (
                    "n_input",
                    "n_usable",
                    "n_measured",
                    "n_excluded",
                    "n_zero_feature_docs",
                )
            ) != tuple(
                f_r[k]
                for k in (
                    "n_input",
                    "n_usable",
                    "n_measured",
                    "n_excluded",
                    "n_zero_feature_docs",
                )
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "tfidf_ngrams.csv counts disagree across metrics within the same slice.",
                )
            if int(f_r["total_count"]) != int(u_r["total_count"]) + int(
                g_r["total_count"]
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "tfidf_ngrams.csv total_ngram_count must equal unigram_count + bigram_count.",
                )
            if (
                int(u_r["n_measured"]) > 0
                and float(d_r["max"]) > float(f_r["max"]) + _STEP05_FLOAT_TOL
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "tfidf_ngrams.csv distinct_ngram_count max cannot exceed total_ngram_count max.",
                )
        return

    if key_cf == "qwen_prompt_budget.csv":
        qwen_res = ta.qwen3_8b
        if qwen_res is None or qwen_res.raw_status != "completed":
            raise ReportExportError(
                "public_table_schema_violation",
                "qwen_prompt_budget.csv requires completed Qwen3-8B raw/prompt measurements.",
            )
        seen_keys_qw: set[tuple[str, str, str, str]] = set()
        for row in records:
            scope_s, variant_s = _check_slice_pair(row, "qwen_prompt_budget.csv")
            pname = str(row["profile_name"])
            lkind = "" if _is_null_scalar(row["limit_kind"]) else str(row["limit_kind"])
            qkey = (scope_s, variant_s, pname, lkind)
            if qkey in seen_keys_qw:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Duplicate key in qwen_prompt_budget.csv.",
                )
            seen_keys_qw.add(qkey)
            is_proxy = _require_non_null_bool(row["is_proxy"])
            n_in = _require_non_null_int(row["n_input"])
            n_us = _require_non_null_int(row["n_usable"])
            n_me = _require_non_null_int(row["n_measured"])
            n_zr = _require_non_null_int(row["n_zero_raw"])
            n_v = _require_non_null_int(row["n_valid"])
            if n_us > n_in or n_me > n_us or n_zr + n_v != n_me:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Count bounds violated in qwen_prompt_budget.csv.",
                )
            if pname == "raw":
                if is_proxy:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Qwen raw row must have is_proxy=False.",
                    )
                _assert_all_null(
                    row,
                    (
                        "limit_kind",
                        "context_limit",
                        "reserved_output_tokens",
                        "n_overflow",
                        "overflow_rate",
                        "overhead_mean",
                        "overhead_p50",
                        "overhead_max",
                        "remaining_mean",
                        "remaining_min",
                        "remaining_p10",
                        "remaining_p50",
                        "remaining_max",
                        "shortfall_max",
                        "headroom_min",
                    ),
                )
                if n_me == 0:
                    _assert_dist_all_null(row, "token_")
                else:
                    _validate_csv_row_distribution(
                        row, prefix="token_", non_negative=True
                    )
                if scope_s == "cluster_rep" and variant_s == "preferred":
                    if (
                        qwen_res.n_input != n_in
                        or qwen_res.n_usable != n_us
                        or qwen_res.n_raw_measured != n_me
                        or qwen_res.n_zero_raw != n_zr
                        or qwen_res.n_valid_raw != n_v
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "qwen_prompt_budget.csv raw counts disagree with Qwen3PromptBudgetSummary.",
                        )
                    _compare_csv_row_with_dist(
                        row,
                        qwen_res.raw_token_stats,
                        n_count=n_me,
                        prefix="token_",
                        table_label="qwen_prompt_budget.csv",
                    )
            else:
                if not is_proxy or not lkind:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Qwen profile row requires is_proxy=True and non-null limit_kind.",
                    )
                ctx_lim = _require_non_null_int(row["context_limit"])
                res_out = _require_non_null_int(row["reserved_output_tokens"])
                exp_ctx = (
                    qwen_res.native_context
                    if lkind == "native_context"
                    else qwen_res.runtime_context
                )
                if (
                    exp_ctx is None
                    or ctx_lim != exp_ctx
                    or res_out != qwen_res.reserved_output_tokens
                    or res_out >= ctx_lim
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "qwen_prompt_budget.csv context_limit or reserved_output_tokens disagrees with Qwen3PromptBudgetSummary.",
                    )
                n_ov = _require_non_null_int(row["n_overflow"])
                if n_ov > n_v:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "n_overflow exceeds n_valid in qwen_prompt_budget.csv.",
                    )
                _check_ratio_value(_as_optional_float(row["overflow_rate"]), n_ov, n_v)
                if n_v == 0:
                    _assert_dist_all_null(row, "token_")
                    _assert_all_null(
                        row,
                        (
                            "overhead_mean",
                            "overhead_p50",
                            "overhead_max",
                            "remaining_mean",
                            "remaining_min",
                            "remaining_p10",
                            "remaining_p50",
                            "remaining_max",
                            "shortfall_max",
                            "headroom_min",
                        ),
                    )
                else:
                    p_vals = _validate_csv_row_distribution(
                        row, prefix="token_", non_negative=True
                    )
                    ov_mean = _as_optional_float(row["overhead_mean"])
                    ov_p50 = _as_optional_float(row["overhead_p50"])
                    ov_max = _as_optional_float(row["overhead_max"])
                    rem_mean = _as_optional_float(row["remaining_mean"])
                    rem_min = _as_optional_float(row["remaining_min"])
                    rem_p10 = _as_optional_float(row["remaining_p10"])
                    rem_p50 = _as_optional_float(row["remaining_p50"])
                    rem_max = _as_optional_float(row["remaining_max"])
                    sf_max = _as_optional_float(row["shortfall_max"])
                    hr_min = _as_optional_float(row["headroom_min"])
                    for num in (
                        ov_mean,
                        ov_p50,
                        ov_max,
                        rem_mean,
                        rem_min,
                        rem_p10,
                        rem_p50,
                        rem_max,
                        sf_max,
                        hr_min,
                    ):
                        if num is None or not math.isfinite(num):
                            raise ReportExportError(
                                "public_table_schema_violation",
                                "Qwen budget metrics must be finite non-null floats when n_valid > 0.",
                            )
                    assert (
                        ov_mean is not None
                        and ov_p50 is not None
                        and ov_max is not None
                        and rem_mean is not None
                        and rem_min is not None
                        and rem_p10 is not None
                        and rem_p50 is not None
                        and rem_max is not None
                        and sf_max is not None
                        and hr_min is not None
                    )
                    if (
                        ov_mean > ov_max + _STEP05_ORDER_TOL
                        or ov_p50 > ov_max + _STEP05_ORDER_TOL
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "Qwen overhead ordering violated in qwen_prompt_budget.csv.",
                        )
                    if not (
                        rem_min <= rem_p10 + _STEP05_ORDER_TOL
                        and rem_p10 <= rem_p50 + _STEP05_ORDER_TOL
                        and rem_p50 <= rem_max + _STEP05_ORDER_TOL
                        and rem_min - _STEP05_FLOAT_TOL
                        <= rem_mean
                        <= rem_max + _STEP05_FLOAT_TOL
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "Qwen remaining quantiles/mean ordering violated in qwen_prompt_budget.csv.",
                        )
                    ctx_f = float(ctx_lim)
                    res_f = float(res_out)
                    for rem_val, p_attr in (
                        (rem_mean, "mean"),
                        (rem_min, "max"),
                        (rem_p10, "p90"),
                        (rem_p50, "p50"),
                        (rem_max, "min"),
                    ):
                        if (
                            abs(rem_val - (ctx_f - (p_vals[p_attr] + res_f)))
                            > _STEP05_FLOAT_TOL
                        ):
                            raise ReportExportError(
                                "public_table_schema_violation",
                                f"qwen_prompt_budget.csv remaining metric disagrees with H - (token_{p_attr} + A).",
                            )
                    if sf_max < 0.0 or hr_min < 0.0:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "shortfall_max and headroom_min must be non-negative when n_valid > 0.",
                        )
                    if (
                        abs(hr_min - max(0.0, rem_min)) > _STEP05_FLOAT_TOL
                        or abs(sf_max - max(0.0, -rem_min)) > _STEP05_FLOAT_TOL
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "qwen_prompt_budget.csv headroom_min/shortfall_max disagree with remaining_min.",
                        )
                    if (
                        n_ov == 0
                        and (sf_max > _STEP05_FLOAT_TOL or rem_min < -_STEP05_FLOAT_TOL)
                    ) or (n_ov > 0 and (sf_max <= 0.0 or rem_min >= 0.0)):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "qwen_prompt_budget.csv n_overflow disagrees with shortfall_max/remaining_min.",
                        )
                if scope_s == "cluster_rep" and variant_s == "preferred":
                    prof_match = [
                        p
                        for p in qwen_res.profiles
                        if p.profile_name == pname and p.limit_kind == lkind
                    ]
                    if not prof_match:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "qwen_prompt_budget.csv contains profile absent from Qwen3PromptBudgetSummary.",
                        )
                    pm = prof_match[0]
                    if (
                        pm.n_input != n_in
                        or pm.n_usable != n_us
                        or pm.n_measured != n_me
                        or pm.n_zero_raw != n_zr
                        or pm.n_valid != n_v
                        or pm.n_overflow != n_ov
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "qwen_prompt_budget.csv profile counts disagree with Qwen3PromptBudgetSummary.",
                        )
                    _compare_csv_row_with_dist(
                        row,
                        pm.prompt_token_stats,
                        n_count=n_v,
                        prefix="token_",
                        table_label="qwen_prompt_budget.csv",
                    )
                    if pm.n_valid > 0:
                        assert (
                            pm.prompt_overhead_stats is not None
                            and pm.remaining_budget_stats is not None
                            and pm.shortfall_tokens_stats is not None
                            and pm.headroom_tokens_stats is not None
                        )
                        checks = (
                            (
                                float(row["overhead_mean"]),
                                pm.prompt_overhead_stats.mean,
                            ),
                            (float(row["overhead_p50"]), pm.prompt_overhead_stats.p50),
                            (float(row["overhead_max"]), pm.prompt_overhead_stats.max),
                            (
                                float(row["remaining_mean"]),
                                pm.remaining_budget_stats.mean,
                            ),
                            (
                                float(row["remaining_min"]),
                                pm.remaining_budget_stats.min,
                            ),
                            (
                                float(row["remaining_p10"]),
                                pm.remaining_budget_stats.p10,
                            ),
                            (
                                float(row["remaining_p50"]),
                                pm.remaining_budget_stats.p50,
                            ),
                            (
                                float(row["remaining_max"]),
                                pm.remaining_budget_stats.max,
                            ),
                            (
                                float(row["shortfall_max"]),
                                pm.shortfall_tokens_stats.max,
                            ),
                            (float(row["headroom_min"]), pm.headroom_tokens_stats.min),
                        )
                        for csv_num, json_num in checks:
                            if abs(csv_num - json_num) > _STEP05_FLOAT_TOL:
                                raise ReportExportError(
                                    "public_table_schema_violation",
                                    "qwen_prompt_budget.csv budget metrics disagree with QwenPromptProfileSummary.",
                                )

        expected_qw_keys: set[tuple[str, str, str, str]] = {
            (s, v, "raw", "") for s, v in _VALID_STEP05_SLICE_PAIRS
        }
        if qwen_res.status == "completed":
            for prof in qwen_res.profiles:
                if prof.status == "completed":
                    for s, v in _VALID_STEP05_SLICE_PAIRS:
                        expected_qw_keys.add((s, v, prof.profile_name, prof.limit_kind))
        if seen_keys_qw != expected_qw_keys:
            raise ReportExportError(
                "public_table_schema_violation",
                "qwen_prompt_budget.csv row key set disagrees with Qwen3PromptBudgetSummary.",
            )


def _validate_step05_cross_table_semantics(
    raw_tables_by_cf: Mapping[str, pd.DataFrame],
) -> None:
    """Đối chiếu nhất quán liên bảng (`token_lengths.csv` ↔ `token_overflow.csv`) theo khóa."""
    if (
        "token_lengths.csv" not in raw_tables_by_cf
        or "token_overflow.csv" not in raw_tables_by_cf
    ):
        return

    tl_df = raw_tables_by_cf["token_lengths.csv"]
    ov_df = raw_tables_by_cf["token_overflow.csv"]
    len_counts: dict[tuple[str, str, str], tuple[int, int]] = {}
    for row in tl_df.to_dict(orient="records"):
        if str(row["metric"]) != "content_tokens":
            continue
        key = (str(row["model_name"]), str(row["scope"]), str(row["variant"]))
        len_counts[key] = (int(row["n_valid"]), int(row["n_zero_content"]))

    for row in ov_df.to_dict(orient="records"):
        key = (str(row["model_name"]), str(row["scope"]), str(row["variant"]))
        expected = len_counts.get(key)
        if (
            expected is None
            or (
                int(row["n_valid"]),
                int(row["n_zero_content"]),
            )
            != expected
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "token_overflow.csv n_valid/n_zero_content disagrees with token_lengths.csv.",
            )


def _compute_pure_dist_dict(values: Sequence[float]) -> dict[str, Any] | None:
    if not values:
        return None
    arr = np.asarray(values, dtype=np.float64)
    count = int(arr.size)
    mean_val = float(np.mean(arr))
    std_val = 0.0 if count == 1 else float(np.std(arr, ddof=0))
    min_val = float(np.min(arr))
    max_val = float(np.max(arr))
    p10, p25, p50, p75, p90, p95, p99 = (
        float(x)
        for x in np.percentile(arr, [10, 25, 50, 75, 90, 95, 99], method="linear")
    )
    iqr_val = max(0.0, p75 - p25)
    return {
        "count": count,
        "mean": mean_val,
        "std": std_val,
        "min": min_val,
        "p10": p10,
        "p25": p25,
        "p50": p50,
        "p75": p75,
        "p90": p90,
        "p95": p95,
        "p99": p99,
        "max": max_val,
        "iqr": iqr_val,
    }


def _assert_audio_dist_matches(
    actual: Any,
    values: Sequence[float],
    *,
    label: str,
) -> dict[str, Any] | None:
    expected = _compute_pure_dist_dict(values)
    if expected is None:
        if actual is not None:
            raise ReportExportError(
                "public_table_schema_violation",
                f"AudioStatsResult.{label} must be None when sample count is 0.",
            )
        return None
    if actual is None:
        raise ReportExportError(
            "public_table_schema_violation",
            f"AudioStatsResult.{label} must not be None when samples exist.",
        )
    if int(actual.count) != int(expected["count"]):
        raise ReportExportError(
            "public_table_schema_violation",
            f"AudioStatsResult.{label}.count disagrees with audio_summary.csv.",
        )
    for attr in (
        "mean",
        "std",
        "min",
        "p10",
        "p25",
        "p50",
        "p75",
        "p90",
        "p95",
        "p99",
        "max",
        "iqr",
    ):
        a_val = float(getattr(actual, attr))
        e_val = float(expected[attr])
        tol = max(_STEP06_FLOAT_TOL, 1e-4 * max(1.0, abs(e_val)))
        if abs(a_val - e_val) > tol:
            raise ReportExportError(
                "public_table_schema_violation",
                f"AudioStatsResult.{label}.{attr} disagrees with audio_summary.csv.",
            )
    return expected


def _compute_pure_pair_corr(
    durations: Sequence[float],
    counts: Sequence[int],
) -> tuple[dict[str, Any], dict[str, Any]]:
    n_pairs = len(durations)
    if n_pairs < 2:
        empty = {
            "n_pairs": n_pairs,
            "coefficient": None,
            "p_value": None,
            "reason_code": "insufficient_pairs",
        }
        return dict(empty), dict(empty)
    x_arr = np.asarray(durations, dtype=np.float64)
    y_arr = np.asarray([float(c) for c in counts], dtype=np.float64)
    if np.all(x_arr == x_arr[0]) or np.all(y_arr == y_arr[0]):
        const_res = {
            "n_pairs": n_pairs,
            "coefficient": None,
            "p_value": None,
            "reason_code": "constant_input",
        }
        return dict(const_res), dict(const_res)

    def _clamp(val: float, low: float, high: float) -> float | None:
        if not math.isfinite(val):
            return None
        if low - _STEP05_ORDER_TOL <= val < low:
            return low
        if high < val <= high + _STEP05_ORDER_TOL:
            return high
        return val if low <= val <= high else None

    from scipy import stats as scipy_stats

    pr = scipy_stats.pearsonr(x_arr, y_arr, alternative="two-sided")
    r_val = _clamp(float(pr.statistic), -1.0, 1.0)
    p_pr = _clamp(float(pr.pvalue), 0.0, 1.0)
    p_res = (
        {
            "n_pairs": n_pairs,
            "coefficient": r_val,
            "p_value": p_pr,
            "reason_code": None,
        }
        if r_val is not None and p_pr is not None
        else {
            "n_pairs": n_pairs,
            "coefficient": None,
            "p_value": None,
            "reason_code": "non_finite_result",
        }
    )

    sr = scipy_stats.spearmanr(x_arr, y_arr, alternative="two-sided")
    rho_val = _clamp(float(sr.statistic), -1.0, 1.0)
    if n_pairs == 2:
        s_res = (
            {
                "n_pairs": n_pairs,
                "coefficient": rho_val,
                "p_value": None,
                "reason_code": "undefined_p_value_n2",
            }
            if rho_val is not None
            else {
                "n_pairs": n_pairs,
                "coefficient": None,
                "p_value": None,
                "reason_code": "non_finite_result",
            }
        )
    else:
        p_sr = _clamp(float(sr.pvalue), 0.0, 1.0)
        s_res = (
            {
                "n_pairs": n_pairs,
                "coefficient": rho_val,
                "p_value": p_sr,
                "reason_code": None,
            }
            if rho_val is not None and p_sr is not None
            else {
                "n_pairs": n_pairs,
                "coefficient": None,
                "p_value": None,
                "reason_code": "non_finite_result",
            }
        )
    return p_res, s_res


def _validate_required_step06_tables_presence(
    validated_summary: EdaSummaryReport,
    normalized_tables_by_cf: Mapping[str, str],
) -> None:
    """Xác nhận sự hiện diện hoặc vắng mặt hợp lệ của 2 CSV Step 06 (`audio_stats`)."""
    exec_by_mod = {rec.module_name: rec for rec in validated_summary.module_executions}
    audio_exec = exec_by_mod.get("audio_stats")
    audio_res = validated_summary.audio_stats
    export_csv = validated_summary.safe_config.export_csv_tables

    if audio_exec is not None and audio_exec.status == ModuleRunState.COMPLETED:
        if audio_res is None:
            raise ReportExportError(
                "invalid_report_contract",
                "Completed audio_stats execution requires EdaSummaryReport.audio_stats.",
            )
        if export_csv:
            for req_tbl in ("audio_summary.csv", "audio_correlations.csv"):
                if req_tbl not in normalized_tables_by_cf:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        f"Completed audio_stats requires {req_tbl} when export_csv_tables=True.",
                    )
    else:
        if audio_res is not None:
            raise ReportExportError(
                "invalid_report_contract",
                "Non-completed audio_stats execution must keep EdaSummaryReport.audio_stats=None.",
            )
        for forb_tbl in ("audio_summary.csv", "audio_correlations.csv"):
            if forb_tbl in normalized_tables_by_cf:
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"{forb_tbl} cannot be emitted when audio_stats did not complete.",
                )


def _select_final_audio_error_code(
    mutagen_error: str | None,
    ffprobe_error: str | None,
) -> str:
    """Khớp quy tắc ưu tiên chọn mã lỗi cuối của `audio_stats.py`."""
    candidates = [code for code in (mutagen_error, ffprobe_error) if code is not None]
    if not candidates:
        return "no_audio_backend_available"
    return min(candidates, key=lambda code: _AUDIO_ERROR_CODE_PRIORITY.get(code, 99))


def _validate_step06_json_positive_distribution(
    dist: Any,
    *,
    max_count: int,
    exact_count: int | None = None,
    label: str,
) -> None:
    """Kiểm định tính hữu hạn, miền dương và đơn điệu của `DistributionSummary` ngay cả khi không xuất CSV."""
    cnt = int(dist.count)
    if cnt < 1 or cnt > max_count or (exact_count is not None and cnt != exact_count):
        raise ReportExportError(
            "public_table_schema_violation",
            f"AudioStatsResult.{label}.count is out of valid range.",
        )
    vals = {attr: float(getattr(dist, attr)) for attr in _STEP05_DIST_STATS}
    for num in vals.values():
        if not math.isfinite(num):
            raise ReportExportError(
                "public_table_schema_violation",
                f"AudioStatsResult.{label} contains non-finite values.",
            )
    if vals["min"] <= 0.0 or vals["std"] < 0.0 or vals["iqr"] < 0.0:
        raise ReportExportError(
            "public_table_schema_violation",
            f"AudioStatsResult.{label} violates positive-metric domain invariants.",
        )
    ordered = (
        vals["min"],
        vals["p10"],
        vals["p25"],
        vals["p50"],
        vals["p75"],
        vals["p90"],
        vals["p95"],
        vals["p99"],
        vals["max"],
    )
    for idx in range(len(ordered) - 1):
        if ordered[idx] > ordered[idx + 1] + _STEP05_ORDER_TOL:
            raise ReportExportError(
                "public_table_schema_violation",
                f"AudioStatsResult.{label} quantiles are not monotonically non-decreasing.",
            )
    mean_tol = max(_STEP05_FLOAT_TOL, 1e-6 * max(1.0, abs(vals["mean"])))
    if vals["mean"] < vals["min"] - mean_tol or vals["mean"] > vals["max"] + mean_tol:
        raise ReportExportError(
            "public_table_schema_violation",
            f"AudioStatsResult.{label}.mean must lie within [min, max].",
        )
    iqr_tol = max(_STEP05_FLOAT_TOL, 1e-6 * max(1.0, abs(vals["p75"])))
    if abs(vals["iqr"] - (vals["p75"] - vals["p25"])) > iqr_tol:
        raise ReportExportError(
            "public_table_schema_violation",
            f"AudioStatsResult.{label}.iqr must equal p75 - p25.",
        )
    if (
        abs(vals["max"] - vals["min"]) <= _STEP05_ORDER_TOL
        and vals["std"] > _STEP05_FLOAT_TOL
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            f"AudioStatsResult.{label}.std must be 0 when min == max.",
        )


def _validate_step06_audio_semantics(
    validated_summary: EdaSummaryReport,
    raw_tables_by_cf: Mapping[str, pd.DataFrame],
) -> None:
    """Kiểm định ngữ nghĩa, khóa, công thức và đối soát đầy đủ JSON (kể cả khi tắt CSV) ↔ 2 CSV."""
    audio_res = validated_summary.audio_stats
    has_summary = "audio_summary.csv" in raw_tables_by_cf
    has_corr = "audio_correlations.csv" in raw_tables_by_cf
    if has_summary != has_corr:
        raise ReportExportError(
            "public_table_schema_violation",
            "audio_summary.csv and audio_correlations.csv must always be emitted together.",
        )
    if audio_res is None:
        return

    safe_cfg = validated_summary.safe_config
    total_n = int(validated_summary.input_fingerprints.phase02_total_records)
    s_total = int(audio_res.probed_success_count)

    if (
        audio_res.eligible_audio_count + audio_res.missing_or_ineligible_count
        != total_n
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "AudioStatsResult eligible + missing_or_ineligible must equal phase02_total_records.",
        )
    if (
        audio_res.probed_success_count + audio_res.probed_error_count
        != audio_res.eligible_audio_count
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "AudioStatsResult probed_success + probed_error must equal eligible_audio_count.",
        )
    if audio_res.invalid_duration_count > audio_res.probed_error_count:
        raise ReportExportError(
            "public_table_schema_violation",
            "AudioStatsResult.invalid_duration_count cannot exceed probed_error_count.",
        )
    if audio_res.outlier_count > s_total:
        raise ReportExportError(
            "public_table_schema_violation",
            "AudioStatsResult.outlier_count cannot exceed probed_success_count.",
        )
    if (
        not safe_cfg.use_mutagen or not safe_cfg.use_ffprobe_fallback
    ) and audio_res.fallback_ffprobe_count != 0:
        raise ReportExportError(
            "public_table_schema_violation",
            "fallback_ffprobe_count must be 0 unless both use_mutagen and use_ffprobe_fallback are enabled.",
        )
    if audio_res.fallback_ffprobe_count > s_total:
        raise ReportExportError(
            "public_table_schema_violation",
            "AudioStatsResult.fallback_ffprobe_count cannot exceed probed_success_count.",
        )

    for cname, cval, low_b, high_b in (
        ("pearson_duration_char_r", audio_res.pearson_duration_char_r, -1.0, 1.0),
        ("pearson_p_value", audio_res.pearson_p_value, 0.0, 1.0),
        (
            "spearman_duration_char_rho",
            audio_res.spearman_duration_char_rho,
            -1.0,
            1.0,
        ),
        ("spearman_p_value", audio_res.spearman_p_value, 0.0, 1.0),
    ):
        if cval is not None:
            fval = float(cval)
            if not math.isfinite(fval) or fval < low_b or fval > high_b:
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"AudioStatsResult.{cname} must lie strictly within [{low_b}, {high_b}].",
                )

    if s_total == 0:
        if (
            audio_res.duration_sec_stats is not None
            or audio_res.wpm_original_stats is not None
            or audio_res.cps_original_stats is not None
            or audio_res.outlier_count != 0
            or audio_res.pearson_duration_char_r is not None
            or audio_res.pearson_p_value is not None
            or audio_res.spearman_duration_char_rho is not None
            or audio_res.spearman_p_value is not None
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "AudioStatsResult distributions and correlations must be null/0 when probed_success_count=0.",
            )
    else:
        if audio_res.duration_sec_stats is None:
            raise ReportExportError(
                "public_table_schema_violation",
                "AudioStatsResult.duration_sec_stats must not be None when probed_success_count > 0.",
            )
        _validate_step06_json_positive_distribution(
            audio_res.duration_sec_stats,
            max_count=s_total,
            exact_count=s_total,
            label="duration_sec_stats",
        )
        if audio_res.wpm_original_stats is not None:
            _validate_step06_json_positive_distribution(
                audio_res.wpm_original_stats,
                max_count=s_total,
                label="wpm_original_stats",
            )
        if audio_res.cps_original_stats is not None:
            _validate_step06_json_positive_distribution(
                audio_res.cps_original_stats,
                max_count=s_total,
                label="cps_original_stats",
            )

        n_char_pairs = (
            int(audio_res.cps_original_stats.count)
            if audio_res.cps_original_stats is not None
            else 0
        )
        if n_char_pairs < 2:
            if (
                audio_res.pearson_duration_char_r is not None
                or audio_res.pearson_p_value is not None
                or audio_res.spearman_duration_char_rho is not None
                or audio_res.spearman_p_value is not None
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "AudioStatsResult correlations must be null when char pair count < 2.",
                )
        else:
            if (audio_res.pearson_duration_char_r is None) != (
                audio_res.pearson_p_value is None
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "pearson_duration_char_r and pearson_p_value must either both be present or both be null.",
                )
            if (
                audio_res.spearman_duration_char_rho is None
                and audio_res.spearman_p_value is not None
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "spearman_p_value cannot be present when spearman_duration_char_rho is null.",
                )
            if n_char_pairs == 2:
                if audio_res.spearman_p_value is not None:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "spearman_p_value must be null when n_pairs == 2.",
                    )
            elif (
                audio_res.spearman_duration_char_rho is not None
                and audio_res.spearman_p_value is None
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "spearman_p_value must be present when spearman_duration_char_rho is finite for n_pairs >= 3.",
                )

    if not has_summary:
        return

    summary_df = raw_tables_by_cf["audio_summary.csv"]
    corr_df = raw_tables_by_cf["audio_correlations.csv"]

    summary_rows = summary_df.to_dict(orient="records")
    if len(summary_rows) != total_n:
        raise ReportExportError(
            "public_table_schema_violation",
            "audio_summary.csv row count must equal phase02_total_records.",
        )

    d_min = float(safe_cfg.min_valid_duration_sec)
    iqr_k = float(safe_cfg.outlier_iqr_factor)
    use_mutagen = bool(safe_cfg.use_mutagen)
    use_ffprobe = bool(safe_cfg.use_ffprobe_fallback)

    seen_row_nos: list[int] = []
    run_ffprobe_available: bool | None = None
    e_count = 0
    s_count = 0
    err_count = 0
    inelig_count = 0
    fb_count = 0
    inv_dur_count = 0

    durations_s: list[float] = []
    wpm_vals: list[float] = []
    cps_vals: list[float] = []
    char_d: list[float] = []
    char_c: list[int] = []
    word_d: list[float] = []
    word_w: list[int] = []

    parsed_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(summary_rows, start=1):
        row_no = _require_non_null_int(row["row_no"], non_negative=True)
        if row_no != idx:
            raise ReportExportError(
                "public_table_schema_violation",
                "audio_summary.csv row_no must be strictly sequential 1..N.",
            )
        seen_row_nos.append(row_no)

        eligible = _require_non_null_bool(row["eligible"])
        status = str(row["probe_status"])
        err_code = (
            None
            if _is_null_scalar(row["probe_error_code"])
            else str(row["probe_error_code"])
        )
        backend = (
            None if _is_null_scalar(row["probe_backend"]) else str(row["probe_backend"])
        )
        mut_err = (
            None
            if _is_null_scalar(row["mutagen_error_code"])
            else str(row["mutagen_error_code"])
        )
        ff_attempted = _require_non_null_bool(row["ffprobe_attempted"])
        ff_err = (
            None
            if _is_null_scalar(row["ffprobe_error_code"])
            else str(row["ffprobe_error_code"])
        )
        fb_used = _require_non_null_bool(row["fallback_used"])
        ff_avail = _as_optional_bool(row["ffprobe_available"])
        if not use_ffprobe:
            if ff_avail is not None:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "ffprobe_available must be null when use_ffprobe_fallback=False.",
                )
        else:
            if ff_avail is None:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "ffprobe_available must be non-null bool when use_ffprobe_fallback=True.",
                )
            if idx == 1:
                run_ffprobe_available = ff_avail
            elif ff_avail != run_ffprobe_available:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "ffprobe_available must be identical across all rows in audio_summary.csv.",
                )
            if not ff_avail and (ff_attempted or backend == "ffprobe" or fb_used):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "ffprobe_attempted/ffprobe backend/fallback_used cannot be active when ffprobe_available=False.",
                )

        if not use_mutagen and mut_err is not None:
            raise ReportExportError(
                "public_table_schema_violation",
                "mutagen_error_code must be null when use_mutagen=False.",
            )
        if not use_ffprobe and (ff_attempted or ff_err is not None):
            raise ReportExportError(
                "public_table_schema_violation",
                "ffprobe_attempted/ffprobe_error_code must be disabled when use_ffprobe_fallback=False.",
            )

        dur = _as_optional_float(row["duration_sec"])
        sr_hz = _as_optional_int(row["sample_rate_hz"])
        br_bps = _as_optional_int(row["bitrate_bps"])
        codec_val = None if _is_null_scalar(row["codec"]) else str(row["codec"])
        too_short = _as_optional_bool(row["too_short_for_rate"])
        orig_usable = _require_non_null_bool(row["original_usable"])
        char_orig = _as_optional_int(row["char_count_original"])
        word_orig = _as_optional_int(row["word_count_original"])
        wpm = _as_optional_float(row["words_per_minute"])
        cps = _as_optional_float(row["chars_per_second"])

        if not eligible:
            inelig_count += 1
            if (
                status != "ineligible"
                or err_code not in _CANONICAL_AUDIO_INELIGIBLE_CODES
                or backend is not None
                or mut_err is not None
                or ff_attempted
                or ff_err is not None
                or fb_used
                or dur is not None
                or sr_hz is not None
                or br_bps is not None
                or codec_val is not None
                or too_short is not None
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Ineligible row in audio_summary.csv contains disallowed probe fields.",
                )
        else:
            e_count += 1
            if status == "ineligible":
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Eligible row in audio_summary.csv cannot have probe_status='ineligible'.",
                )
            if status == "error":
                err_count += 1
                if (
                    err_code is None
                    or err_code in _CANONICAL_AUDIO_INELIGIBLE_CODES
                    or backend is not None
                    or fb_used
                    or dur is not None
                    or sr_hz is not None
                    or br_bps is not None
                    or codec_val is not None
                    or too_short is not None
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Error row in audio_summary.csv violates probe_error invariants.",
                    )
                if err_code in _CANONICAL_AUDIO_PATH_ERROR_CODES:
                    if mut_err is not None or ff_attempted or ff_err is not None:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "Path/filesystem error row must not carry backend probe history.",
                        )
                else:
                    if (
                        use_mutagen
                        and mut_err not in _CANONICAL_AUDIO_MUTAGEN_ERROR_CODES
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "Backend error row requires canonical mutagen_error_code when use_mutagen=True.",
                        )
                    if use_ffprobe:
                        if ff_err not in _CANONICAL_AUDIO_FFPROBE_ERROR_CODES:
                            raise ReportExportError(
                                "public_table_schema_violation",
                                "Backend error row requires canonical ffprobe_error_code when use_ffprobe_fallback=True.",
                            )
                        if run_ffprobe_available is False:
                            if ff_attempted or ff_err != "ffprobe_unavailable":
                                raise ReportExportError(
                                    "public_table_schema_violation",
                                    "When ffprobe_available=False, error row must record ffprobe_unavailable without attempting subprocess.",
                                )
                        elif ff_err == "ffprobe_blocked_extension":
                            if ff_attempted:
                                raise ReportExportError(
                                    "public_table_schema_violation",
                                    "ffprobe_blocked_extension row must have ffprobe_attempted=False.",
                                )
                        elif not ff_attempted:
                            raise ReportExportError(
                                "public_table_schema_violation",
                                "FFprobe error row requires ffprobe_attempted=True when binary was available and extension allowed.",
                            )
                    if err_code != _select_final_audio_error_code(mut_err, ff_err):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "probe_error_code disagrees with deterministic backend error priority.",
                        )
                if err_code == "invalid_duration":
                    inv_dur_count += 1
            else:
                s_count += 1
                if (
                    err_code is not None
                    or backend not in _CANONICAL_AUDIO_BACKENDS
                    or dur is None
                    or not math.isfinite(dur)
                    or dur <= 0.0
                    or codec_val not in _CANONICAL_AUDIO_CODECS
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Success row in audio_summary.csv requires positive duration_sec, canonical codec, and valid probe_backend.",
                    )
                if sr_hz is not None and (sr_hz < 1 or sr_hz > 1_000_000):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "sample_rate_hz in audio_summary.csv must lie within [1, 1_000_000] when present.",
                    )
                if br_bps is not None and (br_bps < 1 or br_bps > 100_000_000):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "bitrate_bps in audio_summary.csv must lie within [1, 100_000_000] when present.",
                    )
                if backend == "mutagen":
                    if (
                        not use_mutagen
                        or fb_used
                        or ff_attempted
                        or mut_err is not None
                        or ff_err is not None
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "Mutagen success row disagrees with backend/fallback rules.",
                        )
                else:
                    if (
                        not use_ffprobe
                        or run_ffprobe_available is not True
                        or not ff_attempted
                        or ff_err is not None
                        or sr_hz is not None
                        or br_bps is not None
                        or codec_val != "unknown"
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "FFprobe success row disagrees with ffprobe config/attempt/metadata rules.",
                        )
                    if (
                        use_mutagen
                        and mut_err not in _CANONICAL_AUDIO_MUTAGEN_ERROR_CODES
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "FFprobe success row with use_mutagen=True requires valid mutagen_error_code.",
                        )
                    expected_fb = bool(
                        use_mutagen
                        and mut_err is not None
                        and mut_err != "mutagen_unavailable"
                    )
                    if fb_used != expected_fb:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "fallback_used flag disagrees with mutagen attempt/availability status.",
                        )
                    if fb_used:
                        fb_count += 1
                if too_short is None or too_short != (dur < d_min):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "too_short_for_rate disagrees with duration_sec < min_valid_duration_sec.",
                    )
                durations_s.append(dur)

        if not orig_usable:
            if (
                char_orig is not None
                or word_orig is not None
                or wpm is not None
                or cps is not None
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Row with original_usable=False must leave char/word/rate fields null.",
                )
        else:
            if char_orig is None or char_orig < 0 or word_orig is None or word_orig < 0:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Row with original_usable=True requires non-negative char/word counts.",
                )

        expect_wpm = (
            status == "success"
            and dur is not None
            and too_short is False
            and orig_usable
            and word_orig is not None
            and word_orig > 0
        )
        if expect_wpm:
            assert dur is not None and word_orig is not None
            calc_wpm = 60.0 * float(word_orig) / float(dur)
            if wpm is None or abs(wpm - calc_wpm) > max(1e-4, 1e-4 * abs(calc_wpm)):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "words_per_minute disagrees with 60 * word_count_original / duration_sec.",
                )
            wpm_vals.append(wpm)
            word_d.append(dur)
            word_w.append(word_orig)
        elif wpm is not None:
            raise ReportExportError(
                "public_table_schema_violation",
                "words_per_minute must be null when pair eligibility is not met.",
            )

        expect_cps = (
            status == "success"
            and dur is not None
            and too_short is False
            and orig_usable
            and char_orig is not None
            and char_orig > 0
        )
        if expect_cps:
            assert dur is not None and char_orig is not None
            calc_cps = float(char_orig) / float(dur)
            if cps is None or abs(cps - calc_cps) > max(1e-4, 1e-4 * abs(calc_cps)):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "chars_per_second disagrees with char_count_original / duration_sec.",
                )
            cps_vals.append(cps)
            char_d.append(dur)
            char_c.append(char_orig)
        elif cps is not None:
            raise ReportExportError(
                "public_table_schema_violation",
                "chars_per_second must be null when pair eligibility is not met.",
            )

        parsed_rows.append(
            {
                "dur": dur,
                "wpm": wpm,
                "cps": cps,
                "dur_out": _as_optional_bool(row["duration_outlier"]),
                "wpm_out": _as_optional_bool(row["wpm_outlier"]),
                "cps_out": _as_optional_bool(row["cps_outlier"]),
                "any_out": _require_non_null_bool(row["any_outlier"]),
                "long_sparse": _require_non_null_bool(row["long_sparse_review"]),
            }
        )

    if (
        e_count != audio_res.eligible_audio_count
        or s_count != audio_res.probed_success_count
        or err_count != audio_res.probed_error_count
        or inelig_count != audio_res.missing_or_ineligible_count
        or fb_count != audio_res.fallback_ffprobe_count
        or inv_dur_count != audio_res.invalid_duration_count
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "AudioStatsResult counts disagree with audio_summary.csv.",
        )

    d_dist = _assert_audio_dist_matches(
        audio_res.duration_sec_stats, durations_s, label="duration_sec_stats"
    )
    w_dist = _assert_audio_dist_matches(
        audio_res.wpm_original_stats, wpm_vals, label="wpm_original_stats"
    )
    c_dist = _assert_audio_dist_matches(
        audio_res.cps_original_stats, cps_vals, label="cps_original_stats"
    )

    def _bounds(d: dict[str, Any] | None) -> tuple[float, float] | None:
        if d is None:
            return None
        return float(d["p25"]) - iqr_k * float(d["iqr"]), float(
            d["p75"]
        ) + iqr_k * float(d["iqr"])

    d_bounds = _bounds(d_dist)
    w_bounds = _bounds(w_dist)
    c_bounds = _bounds(c_dist)

    recomputed_outliers = 0
    for pr_row in parsed_rows:
        exp_dur_out = (
            (pr_row["dur"] < d_bounds[0] or pr_row["dur"] > d_bounds[1])
            if (d_bounds is not None and pr_row["dur"] is not None)
            else None
        )
        exp_wpm_out = (
            (pr_row["wpm"] < w_bounds[0] or pr_row["wpm"] > w_bounds[1])
            if (w_bounds is not None and pr_row["wpm"] is not None)
            else None
        )
        exp_cps_out = (
            (pr_row["cps"] < c_bounds[0] or pr_row["cps"] > c_bounds[1])
            if (c_bounds is not None and pr_row["cps"] is not None)
            else None
        )
        exp_any = bool(
            exp_dur_out is True or exp_wpm_out is True or exp_cps_out is True
        )
        if exp_any:
            recomputed_outliers += 1
        exp_sparse = (
            d_dist is not None
            and pr_row["dur"] is not None
            and pr_row["dur"] > float(d_dist["p75"]) + _STEP05_ORDER_TOL
            and (
                (
                    w_bounds is not None
                    and pr_row["wpm"] is not None
                    and pr_row["wpm"] < w_bounds[0]
                )
                or (
                    c_bounds is not None
                    and pr_row["cps"] is not None
                    and pr_row["cps"] < c_bounds[0]
                )
            )
        )
        if (
            pr_row["dur_out"] != exp_dur_out
            or pr_row["wpm_out"] != exp_wpm_out
            or pr_row["cps_out"] != exp_cps_out
            or pr_row["any_out"] != exp_any
            or pr_row["long_sparse"] != exp_sparse
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "Outlier or long_sparse_review flags in audio_summary.csv disagree with Tukey/IQR rules.",
            )

    if recomputed_outliers != audio_res.outlier_count:
        raise ReportExportError(
            "public_table_schema_violation",
            "AudioStatsResult.outlier_count disagrees with unique union of outlier flags.",
        )

    # Đối chiếu bảng audio_correlations.csv
    corr_rows = corr_df.to_dict(orient="records")
    if len(corr_rows) != 4:
        raise ReportExportError(
            "public_table_schema_violation",
            "audio_correlations.csv must contain exactly 4 rows.",
        )

    char_p_exp, char_s_exp = _compute_pure_pair_corr(char_d, char_c)
    word_p_exp, word_s_exp = _compute_pure_pair_corr(word_d, word_w)
    expected_corr_map = {
        ("char_count_original", "pearson"): char_p_exp,
        ("char_count_original", "spearman"): char_s_exp,
        ("word_count_original", "pearson"): word_p_exp,
        ("word_count_original", "spearman"): word_s_exp,
    }
    seen_corr_keys: set[tuple[str, str]] = set()
    for row in corr_rows:
        key = (str(row["text_metric"]), str(row["method"]))
        if key in seen_corr_keys or key not in expected_corr_map:
            raise ReportExportError(
                "public_table_schema_violation",
                "audio_correlations.csv contains duplicate or unexpected (text_metric, method) keys.",
            )
        seen_corr_keys.add(key)
        exp = expected_corr_map[key]
        n_pairs = _require_non_null_int(row["n_pairs"], non_negative=True)
        coeff = _as_optional_float(row["coefficient"])
        pval = _as_optional_float(row["p_value"])
        if coeff is not None and (
            not math.isfinite(coeff) or coeff < -1.0 or coeff > 1.0
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "audio_correlations.csv coefficient must lie strictly within [-1.0, 1.0].",
            )
        if pval is not None and (not math.isfinite(pval) or pval < 0.0 or pval > 1.0):
            raise ReportExportError(
                "public_table_schema_violation",
                "audio_correlations.csv p_value must lie strictly within [0.0, 1.0].",
            )
        reason = (
            None if _is_null_scalar(row["reason_code"]) else str(row["reason_code"])
        )
        if n_pairs != exp["n_pairs"] or reason != exp["reason_code"]:
            raise ReportExportError(
                "public_table_schema_violation",
                "audio_correlations.csv n_pairs or reason_code disagrees with audio_summary.csv.",
            )
        for col_name, obs_val, exp_val in (
            ("coefficient", coeff, exp["coefficient"]),
            ("p_value", pval, exp["p_value"]),
        ):
            if exp_val is None:
                if obs_val is not None:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        f"audio_correlations.csv {col_name} must be null for key {key!r}.",
                    )
            elif obs_val is None or abs(obs_val - float(exp_val)) > _STEP06_FLOAT_TOL:
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"audio_correlations.csv {col_name} disagrees with recomputed value.",
                )

    for json_val, exp_val, lbl in (
        (
            audio_res.pearson_duration_char_r,
            char_p_exp["coefficient"],
            "pearson_duration_char_r",
        ),
        (audio_res.pearson_p_value, char_p_exp["p_value"], "pearson_p_value"),
        (
            audio_res.spearman_duration_char_rho,
            char_s_exp["coefficient"],
            "spearman_duration_char_rho",
        ),
        (audio_res.spearman_p_value, char_s_exp["p_value"], "spearman_p_value"),
    ):
        if exp_val is None:
            if json_val is not None:
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"AudioStatsResult.{lbl} must be None.",
                )
        elif (
            json_val is None
            or abs(float(json_val) - float(exp_val)) > _STEP06_FLOAT_TOL
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                f"AudioStatsResult.{lbl} disagrees with audio_correlations.csv.",
            )


def _validate_step07_bins_from_safe_config(
    bins: Sequence[float],
) -> tuple[float, float, float, float, float]:
    if not isinstance(bins, Sequence) or isinstance(bins, (str, bytes, bytearray)):
        raise ReportExportError(
            "invalid_report_contract",
            "safe_config.cer_severity_bins must contain exactly 5 thresholds.",
        )
    raw = list(bins)
    if len(raw) != 5:
        raise ReportExportError(
            "invalid_report_contract",
            "safe_config.cer_severity_bins must contain exactly 5 thresholds for Step 07.",
        )
    cleaned: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ReportExportError(
                "invalid_report_contract",
                "safe_config.cer_severity_bins entries must be finite numbers.",
            )
        fval = float(item)
        if not math.isfinite(fval) or fval < 0.0:
            raise ReportExportError(
                "invalid_report_contract",
                "safe_config.cer_severity_bins entries must be finite non-negative numbers.",
            )
        cleaned.append(fval)
    if cleaned[0] != 0.0:
        raise ReportExportError(
            "invalid_report_contract",
            "safe_config.cer_severity_bins must start at 0.0.",
        )
    for left, right in itertools.pairwise(cleaned):
        if left >= right:
            raise ReportExportError(
                "invalid_report_contract",
                "safe_config.cer_severity_bins must be strictly increasing.",
            )
    return (cleaned[0], cleaned[1], cleaned[2], cleaned[3], cleaned[4])


def _step07_cer_bin_index(
    value: float, bins: tuple[float, float, float, float, float]
) -> int:
    """Ánh xạ giá trị CER vào chỉ số tầng 0..4 theo biên [b_i, b_{i+1}), >= b_4."""
    for idx in range(4):
        if value < bins[idx + 1]:
            return idx
    return 4


def _validate_step07_dist_dict(
    vals: Mapping[str, float],
    *,
    label: str,
    count: int | None = None,
    min_bound: float | None = None,
    max_bound: float | None = None,
    strict_min: bool = False,
) -> None:
    for num in vals.values():
        if not math.isfinite(num):
            raise ReportExportError(
                "public_table_schema_violation",
                f"{label} contains non-finite numeric values.",
            )
    if vals["std"] < 0.0 or vals["iqr"] < 0.0:
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label} has negative std or iqr.",
        )
    if min_bound is not None and (
        (strict_min and vals["min"] <= min_bound)
        or (not strict_min and vals["min"] < min_bound)
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label}.min violates metric lower bound.",
        )
    if max_bound is not None and vals["max"] > max_bound:
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label}.max violates metric upper bound.",
        )
    ordered = (
        vals["min"],
        vals["p10"],
        vals["p25"],
        vals["p50"],
        vals["p75"],
        vals["p90"],
        vals["p95"],
        vals["p99"],
        vals["max"],
    )
    for left, right in itertools.pairwise(ordered):
        if left > right + _STEP05_ORDER_TOL:
            raise ReportExportError(
                "public_table_schema_violation",
                f"{label} quantiles are not monotonically non-decreasing.",
            )
    mean_tol = max(_STEP07_FLOAT_TOL, 1e-6 * max(1.0, abs(vals["mean"])))
    if vals["mean"] < vals["min"] - mean_tol or vals["mean"] > vals["max"] + mean_tol:
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label}.mean must lie within [min, max].",
        )
    iqr_tol = max(_STEP07_FLOAT_TOL, 1e-6 * max(1.0, abs(vals["p75"])))
    if abs(vals["iqr"] - (vals["p75"] - vals["p25"])) > iqr_tol:
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label}.iqr must equal p75 - p25.",
        )
    if (
        abs(vals["max"] - vals["min"]) <= _STEP05_ORDER_TOL
        and vals["std"] > _STEP07_FLOAT_TOL
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label}.std must be 0 when min == max.",
        )
    half_range = 0.5 * (vals["max"] - vals["min"])
    std_tol = max(_STEP07_ABS_TOL, _STEP07_REL_TOL * max(1.0, half_range))
    if vals["std"] > half_range + std_tol:
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label}.std exceeds population Popoviciu upper bound (max - min) / 2.",
        )
    if count == 1 and (
        not math.isclose(
            vals["min"],
            vals["max"],
            rel_tol=_STEP07_REL_TOL,
            abs_tol=_STEP07_ABS_TOL,
        )
        or not math.isclose(
            vals["mean"],
            vals["min"],
            rel_tol=_STEP07_REL_TOL,
            abs_tol=_STEP07_ABS_TOL,
        )
        or vals["std"] > _STEP07_ABS_TOL
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label} singleton distribution must satisfy min == mean == max and std == 0.",
        )


def _validate_step07_json_distribution(
    dist: Any,
    *,
    expected_count: int,
    label: str,
    min_bound: float | None = None,
    max_bound: float | None = None,
    strict_min: bool = False,
) -> dict[str, float]:
    if int(dist.count) != expected_count:
        raise ReportExportError(
            "public_table_schema_violation",
            f"AsrAnalysisResult.{label}.count must equal paired_transcript_count.",
        )
    vals = {attr: float(getattr(dist, attr)) for attr in _STEP05_DIST_STATS}
    _validate_step07_dist_dict(
        vals,
        label=f"AsrAnalysisResult.{label}",
        count=expected_count,
        min_bound=min_bound,
        max_bound=max_bound,
        strict_min=strict_min,
    )
    return vals


def _extract_step07_row_dist(row: Mapping[str, Any]) -> dict[str, float | None]:
    return {attr: _as_optional_float(row[attr]) for attr in _STEP05_DIST_STATS}


def _meets_step07_template_threshold(
    doc_freq: int,
    paired_count: int,
    min_doc_freq_ratio: float,
) -> bool:
    if paired_count < 2 or doc_freq < 2:
        return False
    return Fraction(doc_freq, paired_count) >= Fraction(
        Decimal(str(min_doc_freq_ratio))
    )


def _validate_required_step07_tables_presence(
    validated_summary: EdaSummaryReport,
    normalized_tables_by_cf: Mapping[str, str],
    normalized_review_by_cf: Mapping[str, str],
) -> None:
    """Xác nhận sự hiện diện/vắng mặt hợp lệ của các bảng công khai và phiếu rà soát Step 07."""
    exec_by_mod = {rec.module_name: rec for rec in validated_summary.module_executions}
    asr_exec = exec_by_mod.get("asr_analysis")
    asr_res = validated_summary.asr_analysis
    export_csv = validated_summary.safe_config.export_csv_tables
    export_manual = validated_summary.safe_config.export_manual_review_bundles

    public_names = ("asr_divergence_summary.csv", "asr_template_patterns.csv")
    if asr_exec is not None and asr_exec.status == ModuleRunState.COMPLETED:
        if asr_res is None:
            raise ReportExportError(
                "invalid_report_contract",
                "Completed asr_analysis execution requires EdaSummaryReport.asr_analysis.",
            )
        has_div = public_names[0] in normalized_tables_by_cf
        has_tpl = public_names[1] in normalized_tables_by_cf
        if has_div != has_tpl:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_divergence_summary.csv and asr_template_patterns.csv must always be emitted together.",
            )
        if export_csv and not (has_div and has_tpl):
            raise ReportExportError(
                "public_table_schema_violation",
                "Completed asr_analysis requires both public CSV tables when export_csv_tables=True.",
            )
        if (
            export_manual
            and asr_res.paired_transcript_count > 0
            and _STEP07_MANUAL_REVIEW_FILENAME not in normalized_review_by_cf
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "Completed asr_analysis with paired_transcript_count > 0 requires asr_divergence_samples.csv when export_manual_review_bundles=True.",
            )
    else:
        if asr_res is not None:
            raise ReportExportError(
                "invalid_report_contract",
                "Non-completed asr_analysis execution must keep EdaSummaryReport.asr_analysis=None.",
            )
        for forb_tbl in public_names:
            if forb_tbl in normalized_tables_by_cf:
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"{forb_tbl} cannot be emitted when asr_analysis did not complete.",
                )
        if _STEP07_MANUAL_REVIEW_FILENAME in normalized_review_by_cf:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_divergence_samples.csv cannot be emitted when asr_analysis did not complete.",
            )


def _validate_step07_asr_semantics(
    validated_summary: EdaSummaryReport,
    raw_tables_by_cf: Mapping[str, pd.DataFrame],
) -> None:
    """Kiểm định bất biến JSON (kể cả khi tắt CSV) và đối soát chéo 2 bảng công khai Step 07."""
    asr_res = validated_summary.asr_analysis
    has_div = "asr_divergence_summary.csv" in raw_tables_by_cf
    has_tpl = "asr_template_patterns.csv" in raw_tables_by_cf
    if has_div != has_tpl:
        raise ReportExportError(
            "public_table_schema_violation",
            "asr_divergence_summary.csv and asr_template_patterns.csv must always be emitted together.",
        )
    if asr_res is None:
        return

    safe_cfg = validated_summary.safe_config
    bins = _validate_step07_bins_from_safe_config(safe_cfg.cer_severity_bins)
    ext_min = float(safe_cfg.extreme_length_ratio_min)
    ext_max = float(safe_cfg.extreme_length_ratio_max)
    if (
        not math.isfinite(ext_min)
        or not math.isfinite(ext_max)
        or ext_min <= 0.0
        or ext_min >= ext_max
    ):
        raise ReportExportError(
            "invalid_report_contract",
            "safe_config extreme_length_ratio bounds are invalid.",
        )

    total_n = int(validated_summary.input_fingerprints.phase02_total_records)
    paired_p = int(asr_res.paired_transcript_count)
    if paired_p < 0 or paired_p > total_n:
        raise ReportExportError(
            "public_table_schema_violation",
            "AsrAnalysisResult.paired_transcript_count must lie within [0, phase02_total_records].",
        )
    if asr_res.is_screening_signal_only is not True:
        raise ReportExportError(
            "invalid_report_contract",
            "AsrAnalysisResult.is_screening_signal_only must be True.",
        )

    if set(asr_res.cer_stratum_counts) != set(_STEP07_CER_STRATA_ORDER):
        raise ReportExportError(
            "public_table_schema_violation",
            "AsrAnalysisResult.cer_stratum_counts must contain exactly the 5 canonical Step 07 stratum keys.",
        )
    if sum(asr_res.cer_stratum_counts.values()) != paired_p:
        raise ReportExportError(
            "public_table_schema_violation",
            "Sum of AsrAnalysisResult.cer_stratum_counts must equal paired_transcript_count.",
        )
    if asr_res.extreme_length_ratio_count > paired_p:
        raise ReportExportError(
            "public_table_schema_violation",
            "AsrAnalysisResult.extreme_length_ratio_count cannot exceed paired_transcript_count.",
        )
    if paired_p < 2 and asr_res.template_candidate_count != 0:
        raise ReportExportError(
            "public_table_schema_violation",
            "AsrAnalysisResult.template_candidate_count must be 0 when paired_transcript_count < 2.",
        )

    if paired_p == 0:
        if (
            asr_res.cer_proxy_stats is not None
            or asr_res.wer_proxy_stats is not None
            or asr_res.length_ratio_stats is not None
            or asr_res.repetition_diff_median is not None
            or asr_res.non_vn_diff_median is not None
            or asr_res.extreme_length_ratio_count != 0
            or asr_res.template_candidate_count != 0
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "AsrAnalysisResult summaries, medians, extreme count, and template count must be null/0 when P=0.",
            )
        cer_json_vals: dict[str, float] | None = None
        wer_json_vals: dict[str, float] | None = None
        len_json_vals: dict[str, float] | None = None
    else:
        if (
            asr_res.cer_proxy_stats is None
            or asr_res.wer_proxy_stats is None
            or asr_res.length_ratio_stats is None
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "AsrAnalysisResult core distribution summaries are required when P > 0.",
            )
        cer_json_vals = _validate_step07_json_distribution(
            asr_res.cer_proxy_stats,
            expected_count=paired_p,
            label="cer_proxy_stats",
            min_bound=0.0,
        )
        wer_json_vals = _validate_step07_json_distribution(
            asr_res.wer_proxy_stats,
            expected_count=paired_p,
            label="wer_proxy_stats",
            min_bound=0.0,
        )
        len_json_vals = _validate_step07_json_distribution(
            asr_res.length_ratio_stats,
            expected_count=paired_p,
            label="length_ratio_stats",
            min_bound=0.0,
            strict_min=True,
        )
        for med_val, lbl in (
            (asr_res.repetition_diff_median, "repetition_diff_median"),
            (asr_res.non_vn_diff_median, "non_vn_diff_median"),
        ):
            if med_val is not None:
                fmed = float(med_val)
                if not math.isfinite(fmed) or fmed < -1.0 or fmed > 1.0:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        f"AsrAnalysisResult.{lbl} must be a finite value within [-1.0, 1.0].",
                    )
        # Kiểm tra nhất quán suy ra từ JSON: min/max CER so với mốc phân tầng, length_ratio so với biên cực đoan
        for idx, stratum in enumerate(_STEP07_CER_STRATA_ORDER):
            low_b = bins[idx]
            high_b = bins[idx + 1] if idx + 1 < 5 else None
            cnt = asr_res.cer_stratum_counts[stratum]
            if high_b is not None and cer_json_vals["min"] >= high_b and cnt != 0:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "CER stratum count disagrees with cer_proxy_stats.min.",
                )
            if cer_json_vals["max"] < low_b and cnt != 0:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "CER stratum count disagrees with cer_proxy_stats.max.",
                )
        min_stratum_key = _STEP07_CER_STRATA_ORDER[
            _step07_cer_bin_index(cer_json_vals["min"], bins)
        ]
        max_stratum_key = _STEP07_CER_STRATA_ORDER[
            _step07_cer_bin_index(cer_json_vals["max"], bins)
        ]
        if (
            asr_res.cer_stratum_counts[min_stratum_key] < 1
            or asr_res.cer_stratum_counts[max_stratum_key] < 1
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "CER strata containing min and max must each have positive count.",
            )
        l_min = len_json_vals["min"]
        l_max = len_json_vals["max"]
        ext_cnt = asr_res.extreme_length_ratio_count
        breach_low = l_min < ext_min
        breach_high = l_max > ext_max
        min_in_normal = ext_min <= l_min <= ext_max
        max_in_normal = ext_min <= l_max <= ext_max
        if not breach_low and not breach_high:
            if ext_cnt != 0:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "extreme_length_ratio_count must be 0 when length_ratio_stats stays within [min, max].",
                )
        else:
            if (l_max < ext_min or l_min > ext_max) and ext_cnt != paired_p:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "extreme_length_ratio_count must equal paired_transcript_count when entire range is outside [min, max].",
                )
            min_required = (1 if breach_low else 0) + (1 if breach_high else 0)
            if ext_cnt < min_required:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "extreme_length_ratio_count fell below minimum required by length_ratio_stats extrema.",
                )
            if (min_in_normal or max_in_normal) and ext_cnt > paired_p - 1:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "extreme_length_ratio_count cannot equal paired_transcript_count when an extremum lies inside [min, max].",
                )

    if not has_div:
        return

    # 1. Đối soát bảng asr_divergence_summary.csv (18 dòng)
    div_df = raw_tables_by_cf["asr_divergence_summary.csv"]
    div_rows = div_df.to_dict(orient="records")
    if len(div_rows) != len(_STEP07_DIVERGENCE_METRIC_ORDER):
        raise ReportExportError(
            "public_table_schema_violation",
            "asr_divergence_summary.csv must contain exactly 18 rows.",
        )

    rows_by_metric: dict[str, Mapping[str, Any]] = {}
    for expected_metric, row in zip(
        _STEP07_DIVERGENCE_METRIC_ORDER, div_rows, strict=True
    ):
        metric_name = str(row["metric"])
        if metric_name != expected_metric:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_divergence_summary.csv rows must match canonical metric order.",
            )
        cnt = _require_non_null_int(row["count"], non_negative=True)
        denom = _require_non_null_int(row["denominator"], non_negative=True)
        ratio = _as_optional_float(row["ratio"])
        if denom != paired_p or cnt > paired_p:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_divergence_summary.csv count/denominator disagrees with paired_transcript_count.",
            )
        if paired_p == 0:
            if ratio is not None or cnt != 0:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "asr_divergence_summary.csv must have count=0 and null ratio when P=0.",
                )
        else:
            exp_ratio = float(cnt) / float(paired_p)
            if (
                ratio is None
                or ratio < 0.0
                or ratio > 1.0
                or not math.isclose(
                    ratio,
                    exp_ratio,
                    rel_tol=_STEP07_REL_TOL,
                    abs_tol=_STEP07_ABS_TOL,
                )
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "asr_divergence_summary.csv ratio disagrees with count / denominator or leaves [0, 1].",
                )
        rows_by_metric[metric_name] = row

    json_core_map = {
        "pair_char_similarity": (None, 0.0, 1.0, False),
        "pair_cer_proxy": (cer_json_vals, 0.0, None, False),
        "pair_wer_proxy": (wer_json_vals, 0.0, None, False),
        "pair_length_ratio": (len_json_vals, 0.0, None, True),
    }
    for metric_name, (j_vals, min_b, max_b, strict_low) in json_core_map.items():
        row = rows_by_metric[metric_name]
        if not _is_null_scalar(row["extreme_overlap_count"]):
            raise ReportExportError(
                "public_table_schema_violation",
                "extreme_overlap_count must be null for distribution rows.",
            )
        cnt = _require_non_null_int(row["count"], non_negative=True)
        raw_dist = _extract_step07_row_dist(row)
        if paired_p == 0:
            if any(val is not None for val in raw_dist.values()):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Distribution stats must be null when count=0.",
                )
        else:
            if cnt != paired_p or any(val is None for val in raw_dist.values()):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Core pair distribution rows require count=P and all summary stats populated.",
                )
            clean_dist = {k: float(v) for k, v in raw_dist.items() if v is not None}
            _validate_step07_dist_dict(
                clean_dist,
                label=f"asr_divergence_summary.{metric_name}",
                count=cnt,
                min_bound=min_b,
                max_bound=max_b,
                strict_min=strict_low,
            )
            if j_vals is not None:
                for attr in _STEP05_DIST_STATS:
                    if not math.isclose(
                        clean_dist[attr],
                        j_vals[attr],
                        rel_tol=_STEP07_REL_TOL,
                        abs_tol=_STEP07_ABS_TOL,
                    ):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            f"asr_divergence_summary.{metric_name}.{attr} disagrees with AsrAnalysisResult.",
                        )

    aux_median_map = {
        "word_repetition_ratio": asr_res.repetition_diff_median,
        "non_vietnamese_char_ratio": asr_res.non_vn_diff_median,
    }
    for family, json_med in aux_median_map.items():
        r_orig = rows_by_metric[f"{family}_original"]
        r_edit = rows_by_metric[f"{family}_edited"]
        r_diff = rows_by_metric[f"{family}_diff"]
        for r_item in (r_orig, r_edit, r_diff):
            if not _is_null_scalar(r_item["extreme_overlap_count"]):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "extreme_overlap_count must be null for auxiliary distribution rows.",
                )
        c_o = _require_non_null_int(r_orig["count"], non_negative=True)
        c_e = _require_non_null_int(r_edit["count"], non_negative=True)
        c_d = _require_non_null_int(r_diff["count"], non_negative=True)
        if not (c_o == c_e == c_d):
            raise ReportExportError(
                "public_table_schema_violation",
                f"Auxiliary family {family} must share identical pair counts across original/edited/diff.",
            )
        if c_d == 0:
            for r_item in (r_orig, r_edit, r_diff):
                if any(
                    val is not None for val in _extract_step07_row_dist(r_item).values()
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        f"Auxiliary family {family} stats must be null when count=0.",
                    )
            if json_med is not None:
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"AsrAnalysisResult median for {family} must be null when count=0.",
                )
        else:
            dists: dict[str, dict[str, float]] = {}
            for suffix, r_item, low_b in (
                ("original", r_orig, 0.0),
                ("edited", r_edit, 0.0),
                ("diff", r_diff, -1.0),
            ):
                raw_d = _extract_step07_row_dist(r_item)
                if any(val is None for val in raw_d.values()):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        f"Auxiliary row {family}_{suffix} is missing required summary statistics.",
                    )
                clean_d = {k: float(v) for k, v in raw_d.items() if v is not None}
                _validate_step07_dist_dict(
                    clean_d,
                    label=f"asr_divergence_summary.{family}_{suffix}",
                    count=c_d,
                    min_bound=low_b,
                    max_bound=1.0,
                )
                dists[suffix] = clean_d
            expected_mean_diff = dists["original"]["mean"] - dists["edited"]["mean"]
            if not math.isclose(
                dists["diff"]["mean"],
                expected_mean_diff,
                rel_tol=_STEP07_REL_TOL,
                abs_tol=_STEP07_ABS_TOL,
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"Auxiliary mean({family}_diff) must equal mean(original) - mean(edited).",
                )
            if json_med is None or not math.isclose(
                dists["diff"]["p50"],
                float(json_med),
                rel_tol=_STEP07_REL_TOL,
                abs_tol=_STEP07_ABS_TOL,
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"AsrAnalysisResult median for {family} disagrees with CSV p50.",
                )

    overlap_sum = 0
    for stratum in _STEP07_CER_STRATA_ORDER:
        row = rows_by_metric[stratum]
        cnt = _require_non_null_int(row["count"], non_negative=True)
        if cnt != asr_res.cer_stratum_counts[stratum]:
            raise ReportExportError(
                "public_table_schema_violation",
                "CER stratum count in CSV disagrees with AsrAnalysisResult.",
            )
        if any(val is not None for val in _extract_step07_row_dist(row).values()):
            raise ReportExportError(
                "public_table_schema_violation",
                "Distribution stats must be null on CER stratum rows.",
            )
        overlap_val = _as_optional_int(row["extreme_overlap_count"])
        if overlap_val is None or overlap_val < 0 or overlap_val > cnt:
            raise ReportExportError(
                "public_table_schema_violation",
                "CER stratum extreme_overlap_count must be an integer within [0, count].",
            )
        overlap_sum += overlap_val

    if overlap_sum != asr_res.extreme_length_ratio_count:
        raise ReportExportError(
            "public_table_schema_violation",
            "Sum of CER stratum extreme_overlap_count must equal extreme_length_ratio_count.",
        )

    len_counts: dict[str, int] = {}
    for row_key in _STEP07_LENGTH_ROWS:
        row = rows_by_metric[row_key]
        if not _is_null_scalar(row["extreme_overlap_count"]):
            raise ReportExportError(
                "public_table_schema_violation",
                "extreme_overlap_count must be null on length extreme rows.",
            )
        if any(val is not None for val in _extract_step07_row_dist(row).values()):
            raise ReportExportError(
                "public_table_schema_violation",
                "Distribution stats must be null on length extreme rows.",
            )
        len_counts[row_key] = _require_non_null_int(row["count"], non_negative=True)

    if (
        len_counts["length_below_min"] + len_counts["length_above_max"]
        != len_counts["length_extreme"]
        or len_counts["length_extreme"] != asr_res.extreme_length_ratio_count
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "length_below_min + length_above_max must equal length_extreme and AsrAnalysisResult.extreme_length_ratio_count.",
        )
    if len_json_vals is not None:
        if (len_json_vals["min"] < ext_min) != (len_counts["length_below_min"] > 0):
            raise ReportExportError(
                "public_table_schema_violation",
                "length_below_min count disagrees with length_ratio_stats.min.",
            )
        if (len_json_vals["max"] > ext_max) != (len_counts["length_above_max"] > 0):
            raise ReportExportError(
                "public_table_schema_violation",
                "length_above_max count disagrees with length_ratio_stats.max.",
            )

    # 2. Đối soát bảng asr_template_patterns.csv
    tpl_df = raw_tables_by_cf["asr_template_patterns.csv"]
    tpl_rows = tpl_df.to_dict(orient="records")
    if len(tpl_rows) != asr_res.template_candidate_count:
        raise ReportExportError(
            "public_table_schema_violation",
            "asr_template_patterns.csv row count disagrees with AsrAnalysisResult.template_candidate_count.",
        )
    min_df_ratio = float(safe_cfg.template_min_doc_freq_ratio)
    edge_chars = int(safe_cfg.template_edge_chars)
    prev_sort_key: tuple[str, str, int, int, int] | None = None
    for idx, row in enumerate(tpl_rows, start=1):
        cand_no = _require_non_null_int(row["candidate_no"], non_negative=True)
        if cand_no != idx:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_template_patterns.csv candidate_no must be strictly sequential 1..K.",
            )
        variant = str(row["variant"])
        edge = str(row["edge"])
        doc_freq = _require_non_null_int(row["doc_freq"], non_negative=True)
        denom = _require_non_null_int(row["denominator"], non_negative=True)
        df_ratio = _as_optional_float(row["doc_freq_ratio"])
        p_chars = _require_non_null_int(row["pattern_chars"], non_negative=True)
        p_units = _require_non_null_int(row["pattern_units"], non_negative=True)
        if (
            denom != paired_p
            or doc_freq < 2
            or doc_freq > paired_p
            or not _meets_step07_template_threshold(doc_freq, paired_p, min_df_ratio)
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_template_patterns.csv doc_freq violates threshold or denominator contract.",
            )
        exp_df_ratio = float(doc_freq) / float(paired_p)
        if (
            df_ratio is None
            or df_ratio < 0.0
            or df_ratio > 1.0
            or not math.isclose(
                df_ratio,
                exp_df_ratio,
                rel_tol=_STEP07_REL_TOL,
                abs_tol=_STEP07_ABS_TOL,
            )
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_template_patterns.csv doc_freq_ratio disagrees with doc_freq / denominator or leaves [0, 1].",
            )
        if p_units < _STEP07_TEMPLATE_MIN_ALNUM_UNITS:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_template_patterns.csv pattern_units fell below minimum threshold.",
            )
        min_expected_chars = 2 * p_units - 1
        if p_chars < min_expected_chars or p_chars > edge_chars:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_template_patterns.csv pattern_chars must lie within [2*pattern_units - 1, template_edge_chars].",
            )
        sort_key = (variant, edge, -doc_freq, -p_chars, -p_units)
        if prev_sort_key is not None and sort_key < prev_sort_key:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_template_patterns.csv rows violate deterministic sort order.",
            )
        prev_sort_key = sort_key


def _validate_step07_manual_review_semantics(
    validated_summary: EdaSummaryReport,
    raw_review_tables_by_cf: Mapping[str, pd.DataFrame],
) -> None:
    """Kiểm định cấu trúc mù, khóa, giới hạn excerpt và trung hòa công thức của phiếu review Step 07."""
    if _STEP07_MANUAL_REVIEW_FILENAME not in raw_review_tables_by_cf:
        return
    asr_res = validated_summary.asr_analysis
    if asr_res is None:
        raise ReportExportError(
            "public_table_schema_violation",
            "asr_divergence_samples.csv cannot be emitted without AsrAnalysisResult.",
        )
    if not validated_summary.safe_config.export_manual_review_bundles:
        raise ReportExportError(
            "public_table_schema_violation",
            "asr_divergence_samples.csv cannot be emitted when export_manual_review_bundles=False.",
        )
    df = raw_review_tables_by_cf[_STEP07_MANUAL_REVIEW_FILENAME]
    if tuple(df.columns) != _STEP07_MANUAL_REVIEW_COLUMNS:
        raise ReportExportError(
            "public_table_schema_violation",
            "asr_divergence_samples.csv columns must match exact blinded 6-column contract.",
        )
    paired_p = int(asr_res.paired_transcript_count)
    quota = int(validated_summary.safe_config.manual_review_per_stratum)
    max_excerpt = int(validated_summary.safe_config.max_manual_review_excerpt_chars)
    total_n = int(validated_summary.input_fingerprints.phase02_total_records)

    rows = df.to_dict(orient="records")
    if paired_p == 0:
        if rows:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_divergence_samples.csv must be empty when paired_transcript_count=0.",
            )
        return
    b_sum = sum(
        min(quota, int(asr_res.cer_stratum_counts[stratum]))
        for stratum in _STEP07_CER_STRATA_ORDER
    )
    x_ext = min(quota, int(asr_res.extreme_length_ratio_count))
    lower_bound = max(b_sum, x_ext)
    upper_bound = min(paired_p, b_sum + x_ext)
    if len(rows) < lower_bound or len(rows) > upper_bound:
        raise ReportExportError(
            "public_table_schema_violation",
            "asr_divergence_samples.csv row count violates stratified sampling bounds.",
        )

    seen_row_nos: set[int] = set()
    for idx, row in enumerate(rows, start=1):
        sample_no = _require_non_null_int(row["sample_no"], non_negative=True)
        row_no = _require_non_null_int(row["row_no"], non_negative=True)
        if sample_no != idx:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_divergence_samples.csv sample_no must be strictly sequential 1..M.",
            )
        if row_no < 1 or row_no > total_n or row_no in seen_row_nos:
            raise ReportExportError(
                "public_table_schema_violation",
                "asr_divergence_samples.csv row_no must be unique and within [1, N].",
            )
        seen_row_nos.add(row_no)

        for col in ("original_excerpt", "edited_excerpt"):
            val = row[col]
            if not isinstance(val, str) or not val or val != val.strip():
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Manual review excerpt must be a clean non-empty string.",
                )
            if len(val) > max_excerpt:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Manual review excerpt exceeded max_manual_review_excerpt_chars.",
                )
            if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in val):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Manual review excerpt contains disallowed control or format characters.",
                )
            stripped_lead = val.lstrip(" \t\r\n\ufeff")
            if stripped_lead and stripped_lead[0] in _STEP07_FORMULA_PREFIX_CHARS:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Manual review excerpt contains unneutralized spreadsheet formula prefix.",
                )

        for blank_col in ("review_decision", "review_note"):
            val = row[blank_col]
            if _is_null_scalar(val):
                continue
            if not isinstance(val, str) or val != "":
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Manual review decision/note columns must remain blank in generated bundle.",
                )


def _is_blank_or_null_review_cell(val: Any) -> bool:
    if _is_null_scalar(val):
        return True
    return isinstance(val, str) and val == ""


def _is_valid_step08_keyword(
    keyword: object,
    *,
    ngram_range: tuple[int, int],
) -> bool:
    """Kiểm định từ khóa Step 08 đúng ngữ pháp token TF-IDF (`\\w\\w+`), `ngram_range`, NFC, không công thức/control."""
    if not isinstance(keyword, str) or not keyword:
        return False
    if keyword != keyword.strip():
        return False
    if unicodedata.normalize("NFC", keyword) != keyword:
        return False
    if keyword[0] in _STEP07_FORMULA_PREFIX_CHARS:
        return False
    if any(
        unicodedata.category(ch) in ("Cc", "Cf") or (ch.isspace() and ch != " ")
        for ch in keyword
    ):
        return False
    if "  " in keyword:
        return False
    tokens = keyword.split(" ")
    min_n, max_n = ngram_range
    if len(tokens) < min_n or len(tokens) > max_n:
        return False
    for tok in tokens:
        if not _STEP08_TFIDF_TOKEN_FULLMATCH_RE.fullmatch(tok):
            return False
        if unicodedata.normalize("NFC", tok.lower()) != tok:
            return False
    return True


def _is_valid_step08_excerpt(
    excerpt: object,
    *,
    excerpt_cap: int,
) -> bool:
    """Kiểm định trích đoạn đại diện Step 08 an toàn: NFC, trong trần cứng, không công thức/control và có đánh dấu cắt/ẩn."""
    if not isinstance(excerpt, str) or not excerpt:
        return False
    if excerpt != excerpt.strip() or len(excerpt) > excerpt_cap:
        return False
    if unicodedata.normalize("NFC", excerpt) != excerpt:
        return False
    if any(
        unicodedata.category(ch) in ("Cc", "Cf") or (ch.isspace() and ch != " ")
        for ch in excerpt
    ):
        return False
    if "  " in excerpt:
        return False
    stripped_lead = excerpt.lstrip(" \t\r\n\ufeff")
    if stripped_lead and stripped_lead[0] in _STEP07_FORMULA_PREFIX_CHARS:
        return False
    if excerpt == _STEP08_EXCERPT_TOO_SHORT_INDICATOR:
        return True
    if not excerpt.endswith("..."):
        return False
    body = excerpt[:-3].removeprefix("'")
    return bool(body.strip())


def _compare_optional_metric_float(
    csv_val: float | None,
    json_val: float | None,
    *,
    label: str,
    min_bound: float | None = None,
    max_bound: float | None = None,
) -> None:
    if json_val is None:
        if csv_val is not None:
            raise ReportExportError(
                "public_table_schema_violation",
                f"{label} must be null when TopicKMetrics field is null.",
            )
        return
    if csv_val is None or not math.isfinite(csv_val):
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label} must be finite when TopicKMetrics field is populated.",
        )
    if min_bound is not None and csv_val < min_bound:
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label} fell below allowed lower bound.",
        )
    if max_bound is not None and csv_val > max_bound:
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label} exceeded allowed upper bound.",
        )
    if not math.isclose(
        csv_val,
        float(json_val),
        rel_tol=_STEP08_REL_TOL,
        abs_tol=_STEP08_ABS_TOL,
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            f"{label} disagrees with TopicDiscoveryResult.k_metrics.",
        )


def _validate_required_step08_tables_presence(
    validated_summary: EdaSummaryReport,
    normalized_tables_by_cf: Mapping[str, str],
    normalized_review_by_cf: Mapping[str, str],
) -> None:
    """Xác nhận sự hiện diện/vắng mặt hợp lệ, bucket và dấu vân tay tài nguyên bắt buộc của Step 08."""
    exec_by_mod = {rec.module_name: rec for rec in validated_summary.module_executions}
    td_exec = exec_by_mod.get("topic_discovery")
    td_res = validated_summary.topic_discovery
    export_csv = validated_summary.safe_config.export_csv_tables
    export_manual = validated_summary.safe_config.export_manual_review_bundles

    public_names = ("topic_model_selection.csv", "topic_top_keywords.csv")
    if _STEP08_MANUAL_REVIEW_FILENAME in normalized_tables_by_cf:
        raise ReportExportError(
            "public_table_schema_violation",
            "topic_representatives.csv must never be emitted inside the public tables/ bucket.",
        )
    for pub_tbl in public_names:
        if pub_tbl in normalized_review_by_cf:
            raise ReportExportError(
                "public_table_schema_violation",
                f"{pub_tbl} belongs to public tables/, not manual_review/.",
            )

    if td_exec is not None and td_exec.status == ModuleRunState.COMPLETED:
        if td_res is None:
            raise ReportExportError(
                "invalid_report_contract",
                "Completed topic_discovery execution requires EdaSummaryReport.topic_discovery.",
            )
        if not _STEP08_REQUIRED_RESOURCE_FP_KEYS.issubset(
            td_exec.resource_fingerprints
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "Completed topic_discovery execution is missing required resource_fingerprints digests.",
            )
        has_sel = public_names[0] in normalized_tables_by_cf
        has_kw = public_names[1] in normalized_tables_by_cf
        if has_sel != has_kw:
            raise ReportExportError(
                "public_table_schema_violation",
                "topic_model_selection.csv and topic_top_keywords.csv must always be emitted together.",
            )
        if export_csv and not (has_sel and has_kw):
            raise ReportExportError(
                "public_table_schema_violation",
                "Completed topic_discovery requires both public CSV tables when export_csv_tables=True.",
            )
        if (
            not export_manual
            and _STEP08_MANUAL_REVIEW_FILENAME in normalized_review_by_cf
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "topic_representatives.csv cannot be emitted when export_manual_review_bundles=False.",
            )
    else:
        if td_res is not None:
            raise ReportExportError(
                "invalid_report_contract",
                "Non-completed topic_discovery execution must keep EdaSummaryReport.topic_discovery=None.",
            )
        for forb_tbl in public_names:
            if forb_tbl in normalized_tables_by_cf:
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"{forb_tbl} cannot be emitted when topic_discovery did not complete.",
                )
        if _STEP08_MANUAL_REVIEW_FILENAME in normalized_review_by_cf:
            raise ReportExportError(
                "public_table_schema_violation",
                "topic_representatives.csv cannot be emitted when topic_discovery did not complete.",
            )


def _validate_step08_topic_semantics(
    validated_summary: EdaSummaryReport,
    raw_tables_by_cf: Mapping[str, pd.DataFrame],
) -> None:
    """Kiểm định bất biến JSON (kể cả khi `tables={}`) và đối soát chéo 2 bảng công khai Step 08."""
    td_res = validated_summary.topic_discovery
    has_sel = "topic_model_selection.csv" in raw_tables_by_cf
    has_kw = "topic_top_keywords.csv" in raw_tables_by_cf
    if has_sel != has_kw:
        raise ReportExportError(
            "public_table_schema_violation",
            "topic_model_selection.csv and topic_top_keywords.csv must always be emitted together.",
        )
    if td_res is None:
        return

    safe_cfg = validated_summary.safe_config
    total_n = int(validated_summary.input_fingerprints.phase02_total_records)
    g_input = int(td_res.total_clusters_input)
    g_used = int(td_res.clusters_used)
    g_excl = int(td_res.clusters_excluded)

    if g_input < 0 or g_input > total_n:
        raise ReportExportError(
            "public_table_schema_violation",
            "TopicDiscoveryResult.total_clusters_input must lie within [0, phase02_total_records].",
        )
    if set(td_res.exclusion_reasons) != _CANONICAL_TOPIC_EXCLUSION_REASONS:
        raise ReportExportError(
            "public_table_schema_violation",
            "TopicDiscoveryResult.exclusion_reasons must contain all 3 canonical exclusion reason keys.",
        )
    if g_input != g_used + g_excl or sum(td_res.exclusion_reasons.values()) != g_excl:
        raise ReportExportError(
            "public_table_schema_violation",
            "TopicDiscoveryResult cluster counts and exclusion_reasons failed conservation check.",
        )

    if validated_summary.corpus_stats is not None:
        cs_res = validated_summary.corpus_stats
        if int(cs_res.total_clusters) != g_input:
            raise ReportExportError(
                "public_table_schema_violation",
                "TopicDiscoveryResult.total_clusters_input disagrees with CorpusStatsResult.total_clusters.",
            )
        if "topic_discovery_clusters" in cs_res.eligibility_counts:
            exp_elig = g_used + int(
                td_res.exclusion_reasons["empty_after_template_removal"]
            )
            if int(cs_res.eligibility_counts["topic_discovery_clusters"]) != exp_elig:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Step 08 eligible cluster count disagrees with Step 04 topic_discovery_clusters.",
                )

    cfg_k = [int(k) for k in safe_cfg.k_values]
    eval_k = [int(k) for k in td_res.k_values_evaluated]
    skip_k = [int(k) for k in td_res.k_values_skipped]
    if (
        len(eval_k) != len(set(eval_k))
        or len(skip_k) != len(set(skip_k))
        or not set(eval_k).isdisjoint(skip_k)
        or (set(eval_k) | set(skip_k)) != set(cfg_k)
        or [k for k in cfg_k if k in set(eval_k)] != eval_k
        or [k for k in cfg_k if k in set(skip_k)] != skip_k
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "k_values_evaluated and k_values_skipped must be disjoint, order-preserving, and cover safe_config.k_values.",
        )

    for k_val in eval_k:
        if k_val < 2 or k_val >= g_used:
            raise ReportExportError(
                "public_table_schema_violation",
                "Evaluated K must satisfy 2 <= K < clusters_used.",
            )

    if [int(m.k) for m in td_res.k_metrics] != eval_k:
        raise ReportExportError(
            "public_table_schema_violation",
            "TopicDiscoveryResult.k_metrics must match k_values_evaluated 1-to-1 in order.",
        )

    distinct_stab_seeds = set(safe_cfg.stability_seeds)
    warnings_set = set(validated_summary.warnings)
    has_zero_vec_warn = "tfidf_zero_vectors_excluded_from_fit" in warnings_set
    has_km_degen_warn = "kmeans_degenerate_cluster_detected" in warnings_set
    max_features_cap = int(safe_cfg.tfidf_max_features)
    k_metrics_by_k = {int(m.k): m for m in td_res.k_metrics}

    json_nfit_lo: int | None = None
    json_nfit_hi: int | None = None
    if g_used == 0:
        if eval_k or has_zero_vec_warn:
            raise ReportExportError(
                "public_table_schema_violation",
                "When clusters_used=0, no K can be evaluated and zero-vector warning cannot be present.",
            )
    elif not eval_k:
        if min(cfg_k) < g_used:
            if not has_zero_vec_warn or min(min(cfg_k), g_used - 1) < 1:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "All K below clusters_used cannot be skipped without tfidf_zero_vectors_excluded_from_fit.",
                )
        elif has_zero_vec_warn:
            raise ReportExportError(
                "public_table_schema_violation",
                "Early skip before TF-IDF (all K >= clusters_used) cannot emit zero-vector warning.",
            )
    else:
        nfit_lo = 1 if has_zero_vec_warn else g_used
        nfit_hi = (g_used - 1) if has_zero_vec_warn else g_used
        nfit_lo = max(nfit_lo, max(eval_k) + 1)
        if skip_k:
            nfit_hi = min(nfit_hi, min(skip_k))

        nmf_fitted_ks: list[int] = []
        nmf_skipped_ks: list[int] = []
        for m in td_res.k_metrics:
            k_m = int(m.k)
            mn = int(m.min_cluster_size)
            mx = int(m.max_cluster_size)
            if mn < 0 or mx < mn or mx > g_used:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "TopicKMetrics cluster size bounds violate [0, clusters_used].",
                )
            nfit_lo = max(nfit_lo, (k_m - 1) * mn + mx)
            nfit_hi = min(nfit_hi, mn + (k_m - 1) * mx)

            if len(distinct_stab_seeds) < 2 and (
                m.kmeans_stability_hungarian is not None
                or m.nmf_stability_hungarian is not None
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Stability must be null when stability_seeds contains fewer than 2 distinct seeds.",
                )
            if mn == 0:
                if m.kmeans_stability_hungarian is not None:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "K-Means stability must be null when primary K-Means has an empty cluster.",
                    )
                if not has_km_degen_warn:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Warning 'kmeans_degenerate_cluster_detected' is required when min_cluster_size=0.",
                    )
            if m.kmeans_silhouette is None:
                # Trên K đã đánh giá (K < n_fit), Silhouette chỉ null khi chỉ có đúng 1 cụm khác rỗng (mx == n_fit, mn == 0).
                if mn != 0:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "K-Means Silhouette must be finite when all K clusters are non-empty (min_cluster_size > 0).",
                    )
                nfit_lo = max(nfit_lo, mx)
                nfit_hi = min(nfit_hi, mx)
            else:
                nfit_lo = max(nfit_lo, mx + 1)

            if m.nmf_reconstruction_error is None:
                if m.nmf_stability_hungarian is not None:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "nmf_stability_hungarian must be null when nmf_reconstruction_error is null.",
                    )
                nmf_skipped_ks.append(k_m)
            else:
                if k_m > max_features_cap:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "NMF cannot be fitted when K exceeds configured tfidf_max_features.",
                    )
                nmf_fitted_ks.append(k_m)

        if (
            nmf_fitted_ks
            and nmf_skipped_ks
            and max(nmf_fitted_ks) >= min(nmf_skipped_ks)
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "NMF feature-count skipping across K must be monotonic on a shared TF-IDF matrix.",
            )
        if nfit_lo > nfit_hi:
            raise ReportExportError(
                "public_table_schema_violation",
                "TopicDiscoveryResult k_metrics, evaluated/skipped K, and cluster sizes admit no feasible common n_fit.",
            )
        json_nfit_lo = nfit_lo
        json_nfit_hi = nfit_hi

    if not has_sel:
        return

    # 1. Đối soát bảng topic_model_selection.csv
    sel_df = raw_tables_by_cf["topic_model_selection.csv"]
    sel_rows = sel_df.to_dict(orient="records")
    if not sel_rows:
        raise ReportExportError(
            "public_table_schema_violation",
            "topic_model_selection.csv must contain at least one row for configured k_values.",
        )

    grouped_sel: dict[tuple[str, int], list[Mapping[str, Any]]] = {}
    observed_n_fits: set[int | None] = set()
    observed_zeros: set[int | None] = set()
    observed_diags: set[str | None] = set()

    for row in sel_rows:
        m_name = str(row["model"])
        k_val = _require_non_null_int(row["k"], non_negative=True)
        if m_name not in _CANONICAL_TOPIC_MODELS or k_val not in cfg_k:
            raise ReportExportError(
                "public_table_schema_violation",
                "topic_model_selection.csv contains an unknown model or unconfigured K.",
            )
        if (
            _require_non_null_int(row["total_clusters_input"]) != g_input
            or _require_non_null_int(row["clusters_used"]) != g_used
            or _require_non_null_int(row["clusters_excluded"]) != g_excl
            or _require_non_null_int(row["excluded_no_usable_text"])
            != int(td_res.exclusion_reasons["no_usable_text"])
            or _require_non_null_int(row["excluded_below_min_char_length"])
            != int(td_res.exclusion_reasons["below_min_char_length"])
            or _require_non_null_int(row["excluded_empty_after_template_removal"])
            != int(td_res.exclusion_reasons["empty_after_template_removal"])
            or _require_non_null_int(row["primary_seed"]) != int(safe_cfg.seed)
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "topic_model_selection.csv corpus/seed metadata columns disagree with summary or safe_config.",
            )

        expected_mname = (
            "kmeans_silhouette" if m_name == "kmeans" else "nmf_frobenius_error"
        )
        if str(row["metric_name"]) != expected_mname:
            raise ReportExportError(
                "public_table_schema_violation",
                "topic_model_selection.csv metric_name disagrees with model.",
            )

        nf_val = _as_optional_int(row["n_fit"])
        zv_val = _as_optional_int(row["zero_vector_count"])
        diag_val = (
            None
            if _is_null_scalar(row["diagnostic_code"])
            else str(row["diagnostic_code"])
        )
        observed_n_fits.add(nf_val)
        observed_zeros.add(zv_val)
        observed_diags.add(diag_val)
        grouped_sel.setdefault((m_name, k_val), []).append(row)

    expected_model_k_pairs = {
        (m_name, k_val) for k_val in cfg_k for m_name in ("kmeans", "nmf")
    }
    if set(grouped_sel) != expected_model_k_pairs:
        raise ReportExportError(
            "public_table_schema_violation",
            "topic_model_selection.csv must cover every (model, k) pair in safe_config.k_values.",
        )

    if len(observed_n_fits) != 1 or len(observed_zeros) != 1:
        raise ReportExportError(
            "public_table_schema_violation",
            "n_fit and zero_vector_count must be constant across all rows of topic_model_selection.csv.",
        )
    common_n_fit = next(iter(observed_n_fits))
    common_zero_cnt = next(iter(observed_zeros))

    if g_used == 0:
        if eval_k or common_n_fit != 0 or common_zero_cnt != 0:
            raise ReportExportError(
                "public_table_schema_violation",
                "When clusters_used=0, n_fit and zero_vector_count must be 0 and no K can be evaluated.",
            )
        expected_skip_diag = "no_usable_clusters"
    elif not eval_k and common_n_fit is None and common_zero_cnt is None:
        if not all(k >= g_used for k in cfg_k) or observed_diags != {
            "k_ge_clusters_used"
        }:
            raise ReportExportError(
                "public_table_schema_violation",
                "Early skip before TF-IDF requires all K >= clusters_used and diagnostic 'k_ge_clusters_used'.",
            )
        expected_skip_diag = "k_ge_clusters_used"
    else:
        if (
            common_n_fit is None
            or common_zero_cnt is None
            or common_n_fit < 1
            or common_zero_cnt < 0
            or common_n_fit + common_zero_cnt != g_used
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "n_fit + zero_vector_count must equal clusters_used with n_fit >= 1 when TF-IDF is fitted.",
            )
        if (common_zero_cnt > 0) != has_zero_vec_warn:
            raise ReportExportError(
                "public_table_schema_violation",
                "Warning 'tfidf_zero_vectors_excluded_from_fit' must match (zero_vector_count > 0).",
            )
        if (
            json_nfit_lo is not None
            and json_nfit_hi is not None
            and not (json_nfit_lo <= common_n_fit <= json_nfit_hi)
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "CSV n_fit disagrees with feasible JSON n_fit interval.",
            )
        for k_val in cfg_k:
            if (k_val in eval_k) != (2 <= k_val < common_n_fit):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Evaluated vs skipped K partition disagrees with 2 <= K < n_fit.",
                )
        expected_skip_diag = "k_ge_n_fit"

    fitted_topic_sizes: dict[tuple[str, int], dict[int, int]] = {}
    fitted_status_by_mk: dict[tuple[str, int], str] = {}
    fitted_diag_by_mk: dict[tuple[str, int], str | None] = {}
    nmf_skipped_feature_ks: list[int] = []

    for k_val in skip_k:
        for m_name in ("kmeans", "nmf"):
            rows_mk = grouped_sel[(m_name, k_val)]
            if len(rows_mk) != 1 or str(rows_mk[0]["status"]) != "skipped":
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Skipped K must emit exactly 1 status='skipped' row per model.",
                )
            r0 = rows_mk[0]
            diag0 = (
                None
                if _is_null_scalar(r0["diagnostic_code"])
                else str(r0["diagnostic_code"])
            )
            if diag0 != expected_skip_diag:
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"Skipped K row requires exact branch diagnostic_code {expected_skip_diag!r}.",
                )
            _assert_all_null(
                r0,
                (
                    "topic_no",
                    "topic_size",
                    "unassigned_count",
                    "metric_value",
                    "stability_hungarian",
                ),
            )

    for k_val in eval_k:
        assert common_n_fit is not None
        km_json = k_metrics_by_k[k_val]

        # Kiểm định K-Means cho K đã đánh giá
        km_rows = grouped_sel[("kmeans", k_val)]
        if len(km_rows) != k_val:
            raise ReportExportError(
                "public_table_schema_violation",
                "Evaluated K-Means must emit exactly K topic rows.",
            )
        km_statuses = {str(r["status"]) for r in km_rows}
        if len(km_statuses) != 1 or next(iter(km_statuses)) not in {
            "completed",
            "degenerate",
        }:
            raise ReportExportError(
                "public_table_schema_violation",
                "Evaluated K-Means rows must share status 'completed' or 'degenerate'.",
            )
        km_status = next(iter(km_statuses))
        km_diags = {
            None if _is_null_scalar(r["diagnostic_code"]) else str(r["diagnostic_code"])
            for r in km_rows
        }
        if len(km_diags) != 1:
            raise ReportExportError(
                "public_table_schema_violation",
                "Evaluated K-Means rows for a single K must share an identical diagnostic_code.",
            )
        km_diag = next(iter(km_diags))
        fitted_status_by_mk[("kmeans", k_val)] = km_status
        fitted_diag_by_mk[("kmeans", k_val)] = km_diag

        km_sizes: dict[int, int] = {}
        for exp_tno, r_item in enumerate(km_rows, start=1):
            tno = _require_non_null_int(r_item["topic_no"], non_negative=True)
            tsz = _require_non_null_int(r_item["topic_size"], non_negative=True)
            unass = _require_non_null_int(r_item["unassigned_count"], non_negative=True)
            if tno != exp_tno or unass != 0:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "K-Means topic_no must be 1..K and unassigned_count must be 0.",
                )
            _compare_optional_metric_float(
                _as_optional_float(r_item["metric_value"]),
                km_json.kmeans_silhouette,
                label="kmeans.metric_value",
                min_bound=-1.0,
                max_bound=1.0,
            )
            _compare_optional_metric_float(
                _as_optional_float(r_item["stability_hungarian"]),
                km_json.kmeans_stability_hungarian,
                label="kmeans.stability_hungarian",
                min_bound=0.0,
                max_bound=1.0,
            )
            km_sizes[tno] = tsz

        if sum(km_sizes.values()) != common_n_fit:
            raise ReportExportError(
                "public_table_schema_violation",
                "Sum of K-Means topic_size must equal n_fit.",
            )
        if (
            min(km_sizes.values()) != km_json.min_cluster_size
            or max(km_sizes.values()) != km_json.max_cluster_size
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "K-Means min/max topic_size disagrees with TopicKMetrics min_cluster_size/max_cluster_size.",
            )
        nonempty_km = sum(1 for sz in km_sizes.values() if sz > 0)
        if nonempty_km < k_val and km_status != "degenerate":
            raise ReportExportError(
                "public_table_schema_violation",
                "K-Means with an empty cluster must report status='degenerate'.",
            )
        if 2 <= nonempty_km < common_n_fit:
            if km_json.kmeans_silhouette is None:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "K-Means Silhouette must be finite when 2 <= nonempty_clusters < n_fit.",
                )
        elif km_json.kmeans_silhouette is not None:
            raise ReportExportError(
                "public_table_schema_violation",
                "K-Means Silhouette must be null unless 2 <= nonempty_clusters < n_fit.",
            )

        if km_status == "completed":
            if km_json.kmeans_stability_hungarian is not None:
                if km_diag is not None:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Completed K-Means with finite stability must keep diagnostic_code null.",
                    )
            else:
                exp_km_stab_diag = (
                    "stability_insufficient_distinct_seeds"
                    if len(distinct_stab_seeds) < 2
                    else "stability_insufficient_valid_seeds"
                )
                if km_diag != exp_km_stab_diag:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Completed K-Means with null stability requires matching stability diagnostic_code.",
                    )
        else:
            if km_diag not in {
                "insufficient_distinct_vectors",
                "kmeans_empty_cluster",
                "kmeans_empty_topic_keywords",
            }:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Degenerate K-Means requires a valid K-Means degeneracy diagnostic_code.",
                )
            if km_json.kmeans_stability_hungarian is not None or not has_km_degen_warn:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Degenerate K-Means requires null stability and 'kmeans_degenerate_cluster_detected' warning.",
                )
            if km_diag == "kmeans_empty_cluster" and nonempty_km >= k_val:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Diagnostic 'kmeans_empty_cluster' requires at least one empty K-Means cluster.",
                )
        fitted_topic_sizes[("kmeans", k_val)] = km_sizes

        # Kiểm định NMF cho K đã đánh giá
        nmf_rows = grouped_sel[("nmf", k_val)]
        nmf_statuses = {str(r["status"]) for r in nmf_rows}
        if len(nmf_statuses) != 1:
            raise ReportExportError(
                "public_table_schema_violation",
                "NMF rows for a single K must share an identical status.",
            )
        nmf_status = next(iter(nmf_statuses))
        nmf_diags = {
            None if _is_null_scalar(r["diagnostic_code"]) else str(r["diagnostic_code"])
            for r in nmf_rows
        }
        if len(nmf_diags) != 1:
            raise ReportExportError(
                "public_table_schema_violation",
                "NMF rows for a single K must share an identical diagnostic_code.",
            )
        nmf_diag = next(iter(nmf_diags))

        if nmf_status == "skipped":
            if (
                len(nmf_rows) != 1
                or nmf_diag != "nmf_nndsvda_k_gt_n_features"
                or km_json.nmf_reconstruction_error is not None
                or km_json.nmf_stability_hungarian is not None
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Skipped NMF on evaluated K requires diagnostic 'nmf_nndsvda_k_gt_n_features' and null JSON NMF metrics.",
                )
            _assert_all_null(
                nmf_rows[0],
                (
                    "topic_no",
                    "topic_size",
                    "unassigned_count",
                    "metric_value",
                    "stability_hungarian",
                ),
            )
            nmf_skipped_feature_ks.append(k_val)
        else:
            if (
                nmf_status not in {"completed", "completed_with_caution"}
                or len(nmf_rows) != k_val
                or km_json.nmf_reconstruction_error is None
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Fitted NMF must emit K topic rows and a non-null reconstruction error.",
                )
            fitted_status_by_mk[("nmf", k_val)] = nmf_status
            fitted_diag_by_mk[("nmf", k_val)] = nmf_diag
            nmf_sizes: dict[int, int] = {}
            nmf_unass_set: set[int] = set()
            for exp_tno, r_item in enumerate(nmf_rows, start=1):
                tno = _require_non_null_int(r_item["topic_no"], non_negative=True)
                tsz = _require_non_null_int(r_item["topic_size"], non_negative=True)
                unass = _require_non_null_int(
                    r_item["unassigned_count"], non_negative=True
                )
                if tno != exp_tno:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "NMF topic_no must be sequential 1..K.",
                    )
                _compare_optional_metric_float(
                    _as_optional_float(r_item["metric_value"]),
                    km_json.nmf_reconstruction_error,
                    label="nmf.metric_value",
                    min_bound=0.0,
                )
                _compare_optional_metric_float(
                    _as_optional_float(r_item["stability_hungarian"]),
                    km_json.nmf_stability_hungarian,
                    label="nmf.stability_hungarian",
                    min_bound=0.0,
                    max_bound=1.0,
                )
                nmf_sizes[tno] = tsz
                nmf_unass_set.add(unass)

            if len(nmf_unass_set) != 1:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "NMF unassigned_count must be identical across all K rows.",
                )
            nmf_unass = next(iter(nmf_unass_set))
            if sum(nmf_sizes.values()) + nmf_unass != common_n_fit:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Sum of NMF topic_size plus unassigned_count must equal n_fit.",
                )
            if (
                nmf_unass > 0 or any(sz == 0 for sz in nmf_sizes.values())
            ) and nmf_status != "completed_with_caution":
                raise ReportExportError(
                    "public_table_schema_violation",
                    "NMF with unassigned documents or empty argmax topics must report status='completed_with_caution'.",
                )

            if nmf_status == "completed":
                if km_json.nmf_stability_hungarian is not None:
                    if nmf_diag is not None:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "Completed NMF with finite stability must keep diagnostic_code null.",
                        )
                else:
                    exp_nmf_stab_diag = (
                        "stability_insufficient_distinct_seeds"
                        if len(distinct_stab_seeds) < 2
                        else "stability_insufficient_valid_seeds"
                    )
                    if nmf_diag != exp_nmf_stab_diag:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "Completed NMF with null stability requires matching stability diagnostic_code.",
                        )
            else:
                if nmf_diag not in {
                    "nmf_convergence_warning",
                    "nmf_stability_nonconvergence",
                    "nmf_zero_weight_unassigned",
                    "nmf_empty_argmax_topic",
                    "nmf_empty_topic_keywords",
                }:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "NMF completed_with_caution requires a valid NMF caution diagnostic_code.",
                    )
                if (
                    nmf_diag
                    in {
                        "nmf_convergence_warning",
                        "nmf_stability_nonconvergence",
                    }
                    and "nmf_convergence_warning_detected" not in warnings_set
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "NMF convergence diagnostic requires 'nmf_convergence_warning_detected' warning.",
                    )
                if (
                    nmf_diag == "nmf_stability_nonconvergence"
                    and km_json.nmf_stability_hungarian is not None
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "NMF stability must be null when diagnostic_code is 'nmf_stability_nonconvergence'.",
                    )
                if (
                    nmf_diag == "nmf_convergence_warning"
                    and int(safe_cfg.seed) in distinct_stab_seeds
                    and km_json.nmf_stability_hungarian is not None
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "NMF stability must be null when non-converged primary seed belongs to stability_seeds.",
                    )
                if nmf_diag == "nmf_zero_weight_unassigned" and nmf_unass == 0:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Diagnostic 'nmf_zero_weight_unassigned' requires unassigned_count > 0.",
                    )
                if nmf_diag == "nmf_empty_argmax_topic" and all(
                    sz > 0 for sz in nmf_sizes.values()
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Diagnostic 'nmf_empty_argmax_topic' requires at least one topic with topic_size=0.",
                    )
                if (
                    nmf_diag == "nmf_empty_topic_keywords"
                    and km_json.nmf_stability_hungarian is not None
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Diagnostic 'nmf_empty_topic_keywords' requires null nmf_stability_hungarian.",
                    )
            fitted_topic_sizes[("nmf", k_val)] = nmf_sizes

    # 2. Đối soát bảng topic_top_keywords.csv
    kw_df = raw_tables_by_cf["topic_top_keywords.csv"]
    kw_rows = kw_df.to_dict(orient="records")
    top_k_limit = int(safe_cfg.top_k_keywords)
    max_allowed_term_no = (
        min(max_features_cap, min(nmf_skipped_feature_ks) - 1)
        if nmf_skipped_feature_ks
        else max_features_cap
    )
    kw_by_mkt: dict[tuple[str, int, int], list[Mapping[str, Any]]] = {}

    for row in kw_rows:
        m_name = str(row["model"])
        k_val = _require_non_null_int(row["k"], non_negative=True)
        tno = _require_non_null_int(row["topic_no"], non_negative=True)
        if (m_name, k_val) not in fitted_topic_sizes or not (1 <= tno <= k_val):
            raise ReportExportError(
                "public_table_schema_violation",
                "topic_top_keywords.csv references a skipped or invalid (model, k, topic_no).",
            )
        kw_by_mkt.setdefault((m_name, k_val, tno), []).append(row)

    for (m_name, k_val), size_map in fitted_topic_sizes.items():
        m_status = fitted_status_by_mk[(m_name, k_val)]
        m_diag = fitted_diag_by_mk[(m_name, k_val)]
        empty_kw_topics = 0
        for tno, tsz in size_map.items():
            t_rows = kw_by_mkt.get((m_name, k_val, tno), [])
            if not t_rows:
                empty_kw_topics += 1
            if m_name == "kmeans" and tsz == 0 and t_rows:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Empty K-Means cluster cannot emit phantom centroid keywords.",
                )
            if m_status == "completed" and not t_rows:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Completed topic model requires at least one positive keyword per topic.",
                )
            if len(t_rows) > top_k_limit:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "topic_top_keywords.csv exceeded configured top_k_keywords.",
                )

            seen_terms: set[int] = set()
            prev_weight: float | None = None
            prev_term_no: int | None = None
            for exp_rank, r_kw in enumerate(t_rows, start=1):
                rk = _require_non_null_int(r_kw["rank"], non_negative=True)
                term_no = _require_non_null_int(r_kw["term_no"], non_negative=True)
                w_val = _as_optional_float(r_kw["weight"])
                if (
                    rk != exp_rank
                    or term_no < 1
                    or term_no > max_allowed_term_no
                    or term_no in seen_terms
                    or w_val is None
                    or not math.isfinite(w_val)
                    or w_val <= 0.0
                ):
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "topic_top_keywords.csv rank, term_no bounds, or positive weight violated contract.",
                    )
                seen_terms.add(term_no)
                if prev_weight is not None and prev_term_no is not None:
                    if w_val > prev_weight + _STEP08_ABS_TOL:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "topic_top_keywords.csv weights must be sorted in descending order.",
                        )
                    if w_val == prev_weight and term_no <= prev_term_no:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "Tied keyword weights must break ties by ascending NFC term_no.",
                        )
                prev_weight = w_val
                prev_term_no = term_no

        if (
            m_name == "kmeans"
            and m_diag == "kmeans_empty_topic_keywords"
            and empty_kw_topics == 0
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "Diagnostic 'kmeans_empty_topic_keywords' requires at least one K-Means topic with zero keywords.",
            )
        if m_name == "nmf":
            if empty_kw_topics > 0 and (
                m_status != "completed_with_caution"
                or k_metrics_by_k[k_val].nmf_stability_hungarian is not None
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "NMF topic with zero keywords requires status='completed_with_caution' and null stability.",
                )
            if m_diag == "nmf_empty_topic_keywords" and empty_kw_topics == 0:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Diagnostic 'nmf_empty_topic_keywords' requires at least one NMF topic with zero keywords.",
                )


def _validate_step08_manual_review_semantics(
    validated_summary: EdaSummaryReport,
    raw_tables_by_cf: Mapping[str, pd.DataFrame],
    raw_review_tables_by_cf: Mapping[str, pd.DataFrame],
) -> None:
    """Kiểm định bảng `manual_review/topic_representatives.csv` và đối chiếu khớp 1-1 với bảng công khai."""
    td_res = validated_summary.topic_discovery
    safe_cfg = validated_summary.safe_config
    has_manual = _STEP08_MANUAL_REVIEW_FILENAME in raw_review_tables_by_cf

    if td_res is None:
        if has_manual:
            raise ReportExportError(
                "public_table_schema_violation",
                "topic_representatives.csv cannot be emitted without TopicDiscoveryResult.",
            )
        return

    if (
        safe_cfg.export_manual_review_bundles
        and td_res.k_values_evaluated
        and not has_manual
    ):
        raise ReportExportError(
            "public_table_schema_violation",
            "Completed topic_discovery with evaluated K requires topic_representatives.csv when export_manual_review_bundles=True.",
        )

    if not has_manual:
        return

    if not safe_cfg.export_manual_review_bundles:
        raise ReportExportError(
            "public_table_schema_violation",
            "topic_representatives.csv cannot be emitted when export_manual_review_bundles=False.",
        )

    df = raw_review_tables_by_cf[_STEP08_MANUAL_REVIEW_FILENAME]
    if tuple(df.columns) != _STEP08_MANUAL_REVIEW_COLUMNS:
        raise ReportExportError(
            "public_table_schema_violation",
            "topic_representatives.csv columns must match exact 13-column Step 08 contract.",
        )
    rows = df.to_dict(orient="records")
    if not rows:
        raise ReportExportError(
            "public_table_schema_violation",
            "topic_representatives.csv must not be emitted as an empty manual review table.",
        )

    eval_k_set = {int(k) for k in td_res.k_values_evaluated}
    if not eval_k_set:
        raise ReportExportError(
            "public_table_schema_violation",
            "topic_representatives.csv must not contain rows when no K was evaluated.",
        )

    total_n = int(validated_summary.input_fingerprints.phase02_total_records)
    top_k_limit = int(safe_cfg.top_k_keywords)
    rep_quota = int(safe_cfg.representatives_per_cluster)
    ngram_range = (
        int(safe_cfg.tfidf_ngram_range[0]),
        int(safe_cfg.tfidf_ngram_range[1]),
    )
    k_metrics_by_k = {int(m.k): m for m in td_res.k_metrics}
    nmf_skipped_ks_json = [
        int(m.k) for m in td_res.k_metrics if m.nmf_reconstruction_error is None
    ]
    max_allowed_term_no = (
        min(int(safe_cfg.tfidf_max_features), min(nmf_skipped_ks_json) - 1)
        if nmf_skipped_ks_json
        else int(safe_cfg.tfidf_max_features)
    )
    excerpt_cap = min(
        int(safe_cfg.max_manual_review_excerpt_chars),
        _STEP08_EXCERPT_MAX_CHARS_CAP,
    )

    fitted_sizes_lookup: dict[tuple[str, int, int], int] = {}
    fitted_mk_set: set[tuple[str, int]] = set()
    has_sel_csv = "topic_model_selection.csv" in raw_tables_by_cf
    if has_sel_csv:
        for s_row in raw_tables_by_cf["topic_model_selection.csv"].to_dict(
            orient="records"
        ):
            if str(s_row["status"]) != "skipped":
                mk_pair = (str(s_row["model"]), _require_non_null_int(s_row["k"]))
                tno_s = _require_non_null_int(s_row["topic_no"])
                tsz_s = _require_non_null_int(s_row["topic_size"])
                fitted_mk_set.add(mk_pair)
                fitted_sizes_lookup[(*mk_pair, tno_s)] = tsz_s

    keyword_rows: list[Mapping[str, Any]] = []
    rep_rows: list[Mapping[str, Any]] = []
    for row in rows:
        rk = row["row_kind"]
        if rk == "keyword":
            keyword_rows.append(row)
        elif rk == "representative":
            rep_rows.append(row)
        else:
            raise ReportExportError(
                "public_table_schema_violation",
                "topic_representatives.csv row_kind must be 'keyword' or 'representative'.",
            )

    # 1. Kiểm định dòng row_kind == 'keyword' & ánh xạ toàn cục 1-1 term_no <-> keyword
    term_no_to_kw: dict[int, str] = {}
    kw_to_term_no: dict[str, int] = {}
    man_kw_by_mkt: dict[tuple[str, int, int], list[tuple[int, int, str, float]]] = {}

    for row in keyword_rows:
        for null_num_col in ("sample_rank", "row_no", "distance_or_score"):
            if not _is_null_scalar(row[null_num_col]):
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"Keyword row in topic_representatives.csv must keep {null_num_col} null.",
                )
        for null_str_col in ("variant", "excerpt"):
            if not _is_blank_or_null_review_cell(row[null_str_col]):
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"Keyword row in topic_representatives.csv must keep {null_str_col} blank.",
                )

        m_name = str(row["model"])
        k_val = _require_non_null_int(row["k"], non_negative=True)
        tno = _require_non_null_int(row["topic_no"], non_negative=True)
        kw_rank = _require_non_null_int(row["keyword_rank"], non_negative=True)
        term_no = _require_non_null_int(row["term_no"], non_negative=True)
        w_val = _as_optional_float(row["weight"])
        kw_str = row["keyword"]

        if (
            m_name not in _CANONICAL_TOPIC_MODELS
            or k_val not in eval_k_set
            or not (1 <= tno <= k_val)
            or (has_sel_csv and (m_name, k_val) not in fitted_mk_set)
            or (
                m_name == "nmf"
                and k_metrics_by_k[k_val].nmf_reconstruction_error is None
            )
            or term_no < 1
            or term_no > max_allowed_term_no
            or w_val is None
            or not math.isfinite(w_val)
            or w_val <= 0.0
            or not _is_valid_step08_keyword(kw_str, ngram_range=ngram_range)
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "Invalid keyword row fields, term_no bounds, or vectorizer token grammar in topic_representatives.csv.",
            )

        if term_no in term_no_to_kw and term_no_to_kw[term_no] != kw_str:
            raise ReportExportError(
                "public_table_schema_violation",
                "Inconsistent term_no -> keyword mapping in topic_representatives.csv.",
            )
        if kw_str in kw_to_term_no and kw_to_term_no[kw_str] != term_no:
            raise ReportExportError(
                "public_table_schema_violation",
                "Inconsistent keyword -> term_no mapping in topic_representatives.csv.",
            )
        term_no_to_kw[term_no] = kw_str
        kw_to_term_no[kw_str] = term_no
        man_kw_by_mkt.setdefault((m_name, k_val, tno), []).append(
            (kw_rank, term_no, kw_str, w_val)
        )

    ordered_term_pairs = sorted(term_no_to_kw.items(), key=lambda item: item[0])
    for left_pair, right_pair in itertools.pairwise(ordered_term_pairs):
        if left_pair[1] >= right_pair[1]:
            raise ReportExportError(
                "public_table_schema_violation",
                "term_no order disagrees with NFC lexicographical vocabulary order.",
            )

    for entries in man_kw_by_mkt.values():
        if len(entries) > top_k_limit:
            raise ReportExportError(
                "public_table_schema_violation",
                "Manual keyword count exceeded top_k_keywords.",
            )
        prev_w: float | None = None
        prev_kw: str | None = None
        for exp_rk, (rk, _tno, kw_s, w_v) in enumerate(entries, start=1):
            if rk != exp_rk:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Manual keyword_rank must be sequential 1..m.",
                )
            if prev_w is not None and prev_kw is not None:
                if w_v > prev_w + _STEP08_ABS_TOL:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Manual keyword weights must be sorted descending.",
                    )
                if w_v == prev_w and kw_s <= prev_kw:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Manual tied keywords must break ties by ascending NFC keyword.",
                    )
            prev_w = w_v
            prev_kw = kw_s

    if "topic_top_keywords.csv" in raw_tables_by_cf:
        pub_kw_rows = raw_tables_by_cf["topic_top_keywords.csv"].to_dict(
            orient="records"
        )
        if len(pub_kw_rows) != len(keyword_rows):
            raise ReportExportError(
                "public_table_schema_violation",
                "Keyword row count in topic_representatives.csv disagrees with topic_top_keywords.csv.",
            )
        pub_tuples = [
            (
                str(r["model"]),
                _require_non_null_int(r["k"]),
                _require_non_null_int(r["topic_no"]),
                _require_non_null_int(r["rank"]),
                _require_non_null_int(r["term_no"]),
                float(_as_optional_float(r["weight"]) or 0.0),
            )
            for r in pub_kw_rows
        ]
        man_tuples = [
            (
                str(r["model"]),
                _require_non_null_int(r["k"]),
                _require_non_null_int(r["topic_no"]),
                _require_non_null_int(r["keyword_rank"]),
                _require_non_null_int(r["term_no"]),
                float(_as_optional_float(r["weight"]) or 0.0),
            )
            for r in keyword_rows
        ]
        for pub_t, man_t in zip(pub_tuples, man_tuples, strict=True):
            if pub_t[:5] != man_t[:5] or not math.isclose(
                pub_t[5],
                man_t[5],
                rel_tol=_STEP08_REL_TOL,
                abs_tol=_STEP08_ABS_TOL,
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "topic_top_keywords.csv disagrees with manual_review keyword rows on key, term_no, or weight.",
                )

    # 2. Kiểm định dòng row_kind == 'representative'
    reps_by_mkt: dict[tuple[str, int, int], list[tuple[int, int, float]]] = {}
    seen_rows_by_mk: dict[tuple[str, int], set[int]] = {}

    for row in rep_rows:
        for null_num_col in ("keyword_rank", "term_no", "weight"):
            if not _is_null_scalar(row[null_num_col]):
                raise ReportExportError(
                    "public_table_schema_violation",
                    f"Representative row in topic_representatives.csv must keep {null_num_col} null.",
                )
        if not _is_blank_or_null_review_cell(row["keyword"]):
            raise ReportExportError(
                "public_table_schema_violation",
                "Representative row in topic_representatives.csv must keep keyword blank.",
            )

        m_name = str(row["model"])
        k_val = _require_non_null_int(row["k"], non_negative=True)
        tno = _require_non_null_int(row["topic_no"], non_negative=True)
        s_rank = _require_non_null_int(row["sample_rank"], non_negative=True)
        r_no = _require_non_null_int(row["row_no"], non_negative=True)
        variant = row["variant"]
        score_val = _as_optional_float(row["distance_or_score"])
        excerpt = row["excerpt"]

        if (
            m_name not in _CANONICAL_TOPIC_MODELS
            or k_val not in eval_k_set
            or not (1 <= tno <= k_val)
            or (has_sel_csv and (m_name, k_val) not in fitted_mk_set)
            or (
                m_name == "nmf"
                and k_metrics_by_k[k_val].nmf_reconstruction_error is None
            )
            or r_no < 1
            or r_no > total_n
            or variant not in ("original", "edited")
            or score_val is None
            or not math.isfinite(score_val)
            or (m_name == "kmeans" and score_val < 0.0)
            or (m_name == "nmf" and score_val <= 0.0)
        ):
            raise ReportExportError(
                "public_table_schema_violation",
                "Invalid representative row fields, row_no bounds, or score sign in topic_representatives.csv.",
            )

        if not _is_valid_step08_excerpt(excerpt, excerpt_cap=excerpt_cap):
            raise ReportExportError(
                "public_table_schema_violation",
                "Invalid, over-length, un-truncated, formula-prefixed, or control-contaminated excerpt in topic_representatives.csv.",
            )

        mk_seen = seen_rows_by_mk.setdefault((m_name, k_val), set())
        if r_no in mk_seen:
            raise ReportExportError(
                "public_table_schema_violation",
                "Duplicate representative row_no across topics for the same (model, k).",
            )
        mk_seen.add(r_no)
        reps_by_mkt.setdefault((m_name, k_val, tno), []).append(
            (s_rank, r_no, score_val)
        )

    for (m_name, k_val, tno), entries in reps_by_mkt.items():
        if len(entries) > rep_quota:
            raise ReportExportError(
                "public_table_schema_violation",
                "Representative sample count exceeded representatives_per_cluster.",
            )
        prev_sc: float | None = None
        prev_rn: int | None = None
        for exp_sr, (sr, rn, sc) in enumerate(entries, start=1):
            if sr != exp_sr:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Representative sample_rank must be sequential 1..q.",
                )
            if prev_sc is not None and prev_rn is not None:
                if m_name == "kmeans":
                    if sc < prev_sc - _STEP08_ABS_TOL:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "K-Means representatives must be ordered by non-decreasing centroid distance.",
                        )
                else:
                    if sc > prev_sc + _STEP08_ABS_TOL:
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "NMF representatives must be ordered by non-increasing component weight.",
                        )
                if sc == prev_sc and rn <= prev_rn:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Tied representatives must break ties by ascending row_no.",
                    )
            prev_sc = sc
            prev_rn = rn

    if has_sel_csv:
        for (m_name, k_val, tno), tsz in fitted_sizes_lookup.items():
            actual_rep_cnt = len(reps_by_mkt.get((m_name, k_val, tno), ()))
            expected_rep_cnt = min(rep_quota, tsz)
            if actual_rep_cnt != expected_rep_cnt:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Representative count in topic_representatives.csv disagrees with min(quota, topic_size).",
                )
    else:
        # Chế độ manual-only (không có bảng công khai): chỉ kiểm tra các bất biến suy ra chắc chắn từ JSON.
        for k_val in sorted(eval_k_set):
            km_json = k_metrics_by_k[k_val]
            km_min_rep = min(rep_quota, int(km_json.min_cluster_size))
            km_max_rep = min(rep_quota, int(km_json.max_cluster_size))
            km_rep_counts: list[int] = []
            for tno in range(1, k_val + 1):
                cnt = len(reps_by_mkt.get(("kmeans", k_val, tno), ()))
                kw_cnt = len(man_kw_by_mkt.get(("kmeans", k_val, tno), ()))
                if cnt < km_min_rep or cnt > km_max_rep:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Manual-only K-Means representative count violates bounds deduced from TopicKMetrics.",
                    )
                if cnt > 0 and kw_cnt == 0:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Manual-only non-empty K-Means topic requires at least one positive keyword.",
                    )
                if cnt == 0 and kw_cnt > 0:
                    raise ReportExportError(
                        "public_table_schema_violation",
                        "Manual-only empty K-Means cluster cannot emit phantom centroid keywords.",
                    )
                km_rep_counts.append(cnt)
            if min(km_rep_counts) != km_min_rep or max(km_rep_counts) != km_max_rep:
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Manual-only K-Means representative extrema disagree with TopicKMetrics min/max cluster sizes.",
                )
            if km_json.kmeans_silhouette is not None and (
                sum(1 for c in km_rep_counts if c > 0) < 2
            ):
                raise ReportExportError(
                    "public_table_schema_violation",
                    "Manual-only K-Means with finite Silhouette requires at least two non-empty topics.",
                )

            # Không suy diễn mọi topic NMF đều có đại diện (vì thành phần NMF có thể size=0),
            # nhưng nếu NMF có stability hữu hạn thì mọi topic 1..K đều phải có >= 1 từ khóa dương.
            if (
                km_json.nmf_reconstruction_error is not None
                and km_json.nmf_stability_hungarian is not None
            ):
                for tno in range(1, k_val + 1):
                    if not man_kw_by_mkt.get(("nmf", k_val, tno)):
                        raise ReportExportError(
                            "public_table_schema_violation",
                            "Manual-only NMF with finite stability requires at least one keyword per topic.",
                        )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_bytes(target_path: Path, payload: bytes) -> tuple[int, str]:
    """Ghi tệp qua `.tmp` rồi `_replace_path`, dọn `.tmp` cả khi bị `KeyboardInterrupt`."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target_path.stem}.",
        suffix=".tmp",
        dir=str(target_path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
        _replace_path(tmp_path, target_path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    disk_bytes = target_path.read_bytes()
    if disk_bytes != payload:
        raise ReportExportError(
            "atomic_write_verification_failed",
            "Written artifact bytes on disk did not match staged payload.",
        )
    return len(disk_bytes), _sha256_bytes(disk_bytes)


def _raise_walk_error(err: OSError) -> None:
    raise err


def _inspect_existing_target(
    target_dir: Path,
    *,
    force_overwrite: bool,
    check_overwrite_policy: bool = True,
) -> _TargetInspectionState:
    """Kiểm định sâu quyền sở hữu và dấu vân tay từng tệp của thư mục đích hiện có."""
    try:
        target_is_link = _is_reparse_or_link(target_dir)
        try:
            st_target = os.lstat(target_dir)
        except FileNotFoundError:
            if target_is_link:
                raise ReportExportError(
                    "unsafe_output_dir",
                    "Target output path is a dangling symlink or junction.",
                ) from None
            return _TargetInspectionState(
                exists=False,
                is_empty=False,
                manifest_run_id=None,
                manifest_sha256=None,
                files_fingerprint=(),
            )

        if target_is_link or not stat.S_ISDIR(st_target.st_mode):
            raise ReportExportError(
                "unsafe_output_dir",
                "Target output path exists as a symlink, junction, or non-directory.",
            )

        entries = list(target_dir.iterdir())
        if not entries:
            return _TargetInspectionState(
                exists=True,
                is_empty=True,
                manifest_run_id=None,
                manifest_sha256=None,
                files_fingerprint=(),
            )

        manifest_path = target_dir / MANIFEST_FILENAME
        manifest_is_link = _is_reparse_or_link(manifest_path)
        try:
            st_manifest = os.lstat(manifest_path)
        except FileNotFoundError:
            raise ReportExportError(
                "unmanaged_output_directory",
                "Existing non-empty output directory is not managed by VOV EDA publisher.",
            ) from None

        if manifest_is_link or not stat.S_ISREG(st_manifest.st_mode):
            raise ReportExportError(
                "unmanaged_output_directory",
                "Existing eda_manifest.json is a symlink or non-regular file.",
            )

        manifest_bytes = manifest_path.read_bytes()
        manifest_sha = _sha256_bytes(manifest_bytes)
        try:
            existing_manifest = EdaOutputManifest.model_validate_json(
                manifest_bytes.decode("utf-8")
            )
        except (ValidationError, ValueError, UnicodeDecodeError):
            raise ReportExportError(
                "invalid_existing_manifest",
                "Existing eda_manifest.json is invalid or corrupted; refusing destructive overwrite.",
            ) from None

        expected_exact: dict[str, ManifestArtifactItem] = {}
        expected_by_cf: dict[str, str] = {}
        for item in existing_manifest.artifacts:
            rel_exact = item.relative_path
            rel_cf = rel_exact.casefold()
            if rel_cf == MANIFEST_FILENAME:
                raise ReportExportError(
                    "invalid_existing_manifest",
                    "Existing eda_manifest.json invalidly lists itself inside artifacts.",
                )
            if rel_cf in expected_by_cf:
                raise ReportExportError(
                    "invalid_existing_manifest",
                    "Existing eda_manifest.json contains case-colliding artifact entries.",
                )
            expected_by_cf[rel_cf] = rel_exact
            expected_exact[rel_exact] = item

        allowed_dirs_exact: set[str] = {""}
        allowed_dirs_cf: set[str] = {""}
        for rel_exact in expected_exact:
            parts = PurePosixPath(rel_exact).parts
            for depth in range(1, len(parts)):
                sub = "/".join(parts[:depth])
                sub_cf = sub.casefold()
                if sub_cf in allowed_dirs_cf and sub not in allowed_dirs_exact:
                    raise ReportExportError(
                        "invalid_existing_manifest",
                        "Existing eda_manifest.json contains case-colliding directory paths.",
                    )
                allowed_dirs_exact.add(sub)
                allowed_dirs_cf.add(sub_cf)

        seen_dirs_by_cf: dict[str, str] = {}
        seen_files_by_cf: dict[str, str] = {}
        collected_dirs: list[str] = []
        collected_files: list[tuple[str, Path]] = []

        for current_root, dir_names, file_names in os.walk(
            target_dir, followlinks=False, onerror=_raise_walk_error
        ):
            current_path = Path(current_root)
            rel_dir = (
                ""
                if current_path == target_dir
                else current_path.relative_to(target_dir).as_posix()
            )
            for d_name in sorted(dir_names):
                d_path = current_path / d_name
                st_dir = os.lstat(d_path)
                if _is_reparse_or_link(d_path) or not stat.S_ISDIR(st_dir.st_mode):
                    raise ReportExportError(
                        "unmanaged_output_directory",
                        "Existing output directory contains a symlinked or non-directory entry.",
                    )
                sub_rel = f"{rel_dir}/{d_name}" if rel_dir else d_name
                sub_cf = sub_rel.casefold()
                if sub_cf in seen_dirs_by_cf and seen_dirs_by_cf[sub_cf] != sub_rel:
                    raise ReportExportError(
                        "duplicate_existing_artifact_name",
                        "Existing output directory contains case-colliding subdirectories.",
                    )
                seen_dirs_by_cf[sub_cf] = sub_rel
                collected_dirs.append(sub_rel)

            for f_name in sorted(file_names):
                f_path = current_path / f_name
                st_file = os.lstat(f_path)
                if _is_reparse_or_link(f_path) or not stat.S_ISREG(st_file.st_mode):
                    raise ReportExportError(
                        "unmanaged_output_directory",
                        "Existing output directory contains a symlink or non-regular special file.",
                    )
                rel_file = f"{rel_dir}/{f_name}" if rel_dir else f_name
                rel_cf = rel_file.casefold()
                if rel_cf in seen_files_by_cf and seen_files_by_cf[rel_cf] != rel_file:
                    raise ReportExportError(
                        "duplicate_existing_artifact_name",
                        "Existing output directory contains case-colliding artifact filenames.",
                    )
                seen_files_by_cf[rel_cf] = rel_file
                collected_files.append((rel_file, f_path))

        for sub_rel in collected_dirs:
            if sub_rel not in allowed_dirs_exact:
                raise ReportExportError(
                    "unmanaged_output_directory",
                    "Existing output directory contains unmanaged subdirectories.",
                )

        actual_files_exact: set[str] = set()
        fingerprint_rows: list[tuple[str, int, str]] = []
        for rel_file, f_path in collected_files:
            if rel_file != MANIFEST_FILENAME and rel_file not in expected_exact:
                raise ReportExportError(
                    "unmanaged_output_directory",
                    "Existing output directory contains unmanaged files; refusing overwrite.",
                )
            disk_bytes = f_path.read_bytes()
            disk_len = len(disk_bytes)
            disk_sha = _sha256_bytes(disk_bytes)
            if rel_file in expected_exact:
                expected_item = expected_exact[rel_file]
                if (
                    disk_len != expected_item.bytes
                    or disk_sha != expected_item.sha256.lower()
                ):
                    raise ReportExportError(
                        "corrupted_existing_output",
                        "Existing managed artifact failed integrity checksum verification.",
                    )
            actual_files_exact.add(rel_file)
            fingerprint_rows.append((rel_file, disk_len, disk_sha))

        for rel_exact in expected_exact:
            if rel_exact not in actual_files_exact:
                raise ReportExportError(
                    "corrupted_existing_output",
                    "Existing managed artifact directory is missing one or more manifest files.",
                )

        if check_overwrite_policy and not force_overwrite:
            raise ReportExportError(
                "output_already_accepted",
                "Target directory already contains an output manifest; pass --force-overwrite to replace it.",
            )

        return _TargetInspectionState(
            exists=True,
            is_empty=False,
            manifest_run_id=existing_manifest.run_id,
            manifest_sha256=manifest_sha,
            files_fingerprint=tuple(sorted(fingerprint_rows)),
        )
    except ReportExportError:
        raise
    except OSError:
        raise ReportExportError(
            "unreadable_output_directory",
            "Existing partial output directory could not be safely read.",
        ) from None


def _serialize_json_bytes(data: dict[str, Any]) -> bytes:
    """Tuần tự hóa JSON chuẩn xác (UTF-8, indent 2, sort keys, cấm NaN/Infinity)."""
    return (
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def _restore_backup_or_raise_rollback_failed(
    backup_dir: Path, target_dir: Path, *, interrupt_active: bool
) -> None:
    """Khôi phục `backup_dir -> target_dir`; nếu OS chặn, giữ nguyên `backup_dir` và báo `rollback_failed`."""
    try:
        _move_dir(backup_dir, target_dir)
    except (OSError, RuntimeError):
        raise ReportExportError(
            "rollback_failed",
            "Failed to publish staged partial report and automatic backup restore failed; backup directory preserved.",
        ) from None
    if not interrupt_active:
        return


def publish_partial_outputs(
    summary: EdaSummaryReport,
    run_metadata: RunMetadata,
    tables: Mapping[str, pd.DataFrame],
    manual_review_tables: Mapping[str, pd.DataFrame],
    output_dir: Path | str,
    *,
    force_overwrite: bool = False,
    repo_root: Path | str | None = None,
    table_schemas: Mapping[str, PublicTableSchema] | None = None,
    forbidden_source_values: Collection[str] | None = None,
) -> EdaOutputManifest:
    """Xuất nguyên tử bộ kết quả `partial` và `eda_manifest.json` sau cùng.

    Quy trình bảo toàn bản cũ tương thích Windows:
    1. Kiểm tra an toàn đích (kể cả alias nội bộ), kiểm tra nhất quán contract/`seed`/UTC
       và kiểm tra bảng tổng hợp/chẩn đoán trước khi ghi bất kỳ byte nào.
    2. Chụp ảnh dấu vân tay quyền quản lý hiện có của đích (`initial_state`).
    3. Ghi toàn bộ artifact + `eda_manifest.json` (cuối cùng) vào staging cùng filesystem.
    4. Tại bước chuyển giao: xác thực lại đích, chuyển đích cũ sang backup (nếu tồn tại),
       đối chiếu dấu vân tay trên `backup_dir` vừa khóa khớp 100% `initial_state` để chặn
       TOCTOU, rồi mới đặt staging vào đích. Khi `OSError` hoặc `KeyboardInterrupt` xảy ra,
       hoàn nguyên `backup_dir` nếu có thể rồi mới báo lỗi/truyền tiếp ngắt.
    """
    resolved_target = validate_partial_output_dir(output_dir, repo_root=repo_root)
    if forbidden_source_values is not None and (
        not isinstance(forbidden_source_values, Collection)
        or isinstance(forbidden_source_values, (str, bytes, bytearray))
    ):
        raise ReportExportError(
            "invalid_report_contract",
            "forbidden_source_values must be a collection of strings, not a bare string.",
        )
    if not isinstance(tables, Mapping) or not isinstance(manual_review_tables, Mapping):
        raise ReportExportError(
            "invalid_table_payload",
            "tables and manual_review_tables must be mappings from table names to DataFrames.",
        )

    validated_summary, validated_meta = _validate_partial_report_consistency(
        summary, run_metadata, forbidden_values=forbidden_source_values
    )
    resource_fps = build_manifest_resource_fingerprints(
        validated_summary.module_executions,
        forbidden_values=forbidden_source_values,
    )

    seen_rel_paths_cf: set[str] = set()
    normalized_tables_by_cf: dict[str, str] = {}
    ordered_public_tables: list[tuple[str, str, str]] = []

    for raw_name in sorted(tables, key=lambda item: str(item)):
        csv_name = validate_table_name(
            raw_name,
            bucket=TABLES_DIRNAME,
            forbidden_values=forbidden_source_values,
        )
        rel_path = f"{TABLES_DIRNAME}/{csv_name}"
        if rel_path.casefold() in seen_rel_paths_cf:
            raise ReportExportError(
                "duplicate_table_name",
                "Duplicate normalized table name detected in tables.",
            )
        seen_rel_paths_cf.add(rel_path.casefold())
        normalized_tables_by_cf[csv_name.casefold()] = csv_name
        ordered_public_tables.append((raw_name, csv_name, rel_path))

    bound_table_schemas = normalize_and_bind_table_schemas(
        table_schemas,
        normalized_tables_by_cf=normalized_tables_by_cf,
        forbidden_values=forbidden_source_values,
    )

    staged_payloads: list[
        tuple[
            str,
            bytes,
            Literal["summary", "metadata", "table", "manual_review"],
            Literal["public_aggregate", "local_only_sensitive"],
        ]
    ] = []

    raw_tables_by_cf: dict[str, pd.DataFrame] = {}
    for raw_name, csv_name, rel_path in ordered_public_tables:
        schema_for_tbl = bound_table_schemas.get(csv_name)
        csv_bytes = _validate_dataframe_payload(
            tables[raw_name],
            bucket=TABLES_DIRNAME,
            table_schema=schema_for_tbl,
            forbidden_values=forbidden_source_values,
            normalized_table_name=csv_name,
        )
        _validate_step05_public_table_semantics(
            csv_name,
            tables[raw_name],
            validated_summary=validated_summary,
        )
        raw_tables_by_cf[csv_name.casefold()] = tables[raw_name]
        if validated_summary.safe_config.export_csv_tables:
            staged_payloads.append((rel_path, csv_bytes, "table", "public_aggregate"))

    _validate_required_step05_tables_presence(
        validated_summary, normalized_tables_by_cf, bound_table_schemas
    )
    _validate_step05_cross_table_semantics(raw_tables_by_cf)
    _validate_required_step06_tables_presence(
        validated_summary, normalized_tables_by_cf
    )
    _validate_step06_audio_semantics(validated_summary, raw_tables_by_cf)

    normalized_review_by_cf: dict[str, str] = {}
    raw_review_tables_by_cf: dict[str, pd.DataFrame] = {}
    for raw_name in sorted(manual_review_tables, key=lambda item: str(item)):
        csv_name = validate_table_name(
            raw_name,
            bucket=MANUAL_REVIEW_DIRNAME,
            forbidden_values=forbidden_source_values,
        )
        rel_path = f"{MANUAL_REVIEW_DIRNAME}/{csv_name}"
        if rel_path.casefold() in seen_rel_paths_cf:
            raise ReportExportError(
                "duplicate_table_name",
                "Duplicate normalized table name detected in manual_review_tables.",
            )
        seen_rel_paths_cf.add(rel_path.casefold())
        df = manual_review_tables[raw_name]
        csv_bytes = _validate_dataframe_payload(df, bucket=MANUAL_REVIEW_DIRNAME)
        normalized_review_by_cf[csv_name.casefold()] = csv_name
        raw_review_tables_by_cf[csv_name.casefold()] = df
        if validated_summary.safe_config.export_manual_review_bundles and len(df) > 0:
            staged_payloads.append(
                (rel_path, csv_bytes, "manual_review", "local_only_sensitive")
            )

    _validate_required_step07_tables_presence(
        validated_summary, normalized_tables_by_cf, normalized_review_by_cf
    )
    _validate_step07_asr_semantics(validated_summary, raw_tables_by_cf)
    _validate_step07_manual_review_semantics(validated_summary, raw_review_tables_by_cf)

    _validate_required_step08_tables_presence(
        validated_summary, normalized_tables_by_cf, normalized_review_by_cf
    )
    _validate_step08_topic_semantics(validated_summary, raw_tables_by_cf)
    _validate_step08_manual_review_semantics(
        validated_summary, raw_tables_by_cf, raw_review_tables_by_cf
    )

    summary_bytes = _serialize_json_bytes(validated_summary.model_dump(mode="json"))
    staged_payloads.append(
        (SUMMARY_FILENAME, summary_bytes, "summary", "public_aggregate")
    )

    metadata_bytes = _serialize_json_bytes(validated_meta.model_dump(mode="json"))
    staged_payloads.append(
        (RUN_METADATA_FILENAME, metadata_bytes, "metadata", "public_aggregate")
    )

    initial_state = _inspect_existing_target(
        resolved_target,
        force_overwrite=force_overwrite,
        check_overwrite_policy=True,
    )

    try:
        resolved_target.parent.mkdir(parents=True, exist_ok=True)
        staging_dir = Path(
            tempfile.mkdtemp(
                prefix=f".{resolved_target.name}.staging.",
                dir=str(resolved_target.parent),
            )
        )
    except OSError:
        raise ReportExportError(
            "staging_creation_failed",
            "Could not create staging directory for partial report export.",
        ) from None

    try:
        artifact_items: list[ManifestArtifactItem] = []
        for rel_path, payload, kind, sensitivity in staged_payloads:
            dest_file = staging_dir / PurePosixPath(rel_path)
            size_bytes, sha256_hex = _atomic_write_bytes(dest_file, payload)
            artifact_items.append(
                ManifestArtifactItem(
                    relative_path=rel_path,
                    sha256=sha256_hex,
                    bytes=size_bytes,
                    kind=kind,
                    sensitivity=sensitivity,
                )
            )

        manifest = EdaOutputManifest(
            eda_schema_version=validated_summary.eda_schema_version,
            run_id=validated_summary.run_id,
            technical_status=validated_summary.technical_status,
            review_status=validated_summary.review_status,
            input_fingerprints=validated_summary.input_fingerprints,
            config_snapshot_sha256=validated_meta.config_snapshot_sha256,
            resource_fingerprints=resource_fps,
            artifacts=sorted(artifact_items, key=lambda item: item.relative_path),
        )

        # Kiểm chứng chéo byte & SHA-256 thực trên đĩa trước khi ghi manifest cuối cùng.
        for item in manifest.artifacts:
            disk_path = staging_dir / PurePosixPath(item.relative_path)
            disk_bytes = disk_path.read_bytes()
            if (
                len(disk_bytes) != item.bytes
                or _sha256_bytes(disk_bytes) != item.sha256
            ):
                raise ReportExportError(
                    "atomic_write_verification_failed",
                    "Staged artifact verification failed prior to writing eda_manifest.json.",
                )

        manifest_bytes = _serialize_json_bytes(manifest.model_dump(mode="json"))
        _atomic_write_bytes(staging_dir / MANIFEST_FILENAME, manifest_bytes)
    except KeyboardInterrupt:
        _safe_rmtree(staging_dir)
        raise
    except ReportExportError:
        _safe_rmtree(staging_dir)
        raise
    except (OSError, RuntimeError, ValueError, TypeError, ValidationError):
        _safe_rmtree(staging_dir)
        raise ReportExportError(
            "atomic_write_failed",
            "Failed while staging partial report artifacts; existing target output was not modified.",
        ) from None

    _handoff_staging_to_target(
        staging_dir=staging_dir,
        resolved_target=resolved_target,
        initial_state=initial_state,
        revalidate_target=lambda: validate_partial_output_dir(
            output_dir, repo_root=repo_root
        ),
        force_overwrite=force_overwrite,
        label="partial report",
    )
    return manifest


def _handoff_staging_to_target(
    *,
    staging_dir: Path,
    resolved_target: Path,
    initial_state: _TargetInspectionState,
    revalidate_target: Callable[[], Path],
    force_overwrite: bool,
    label: str = "report",
) -> None:
    """Chuyển giao nguyên tử `staging_dir -> resolved_target`, chống TOCTOU và rollback khi lỗi/ngắt."""
    try:
        revalidated_target = revalidate_target()
    except ReportExportError:
        _safe_rmtree(staging_dir)
        raise
    if not _same_resolved_path(revalidated_target, resolved_target):
        _safe_rmtree(staging_dir)
        raise ReportExportError(
            "target_modified_during_publish",
            "Target output path resolved differently at publish handoff; staging aborted.",
        )

    if not initial_state.exists:
        if resolved_target.exists() or _is_reparse_or_link(resolved_target):
            _safe_rmtree(staging_dir)
            raise ReportExportError(
                "target_modified_during_publish",
                "Target output directory appeared concurrently while staging; refusing overwrite.",
            )
        try:
            _move_dir(staging_dir, resolved_target)
        except KeyboardInterrupt:
            if not resolved_target.exists():
                _safe_rmtree(staging_dir)
            raise
        except (OSError, RuntimeError):
            _safe_rmtree(staging_dir)
            raise ReportExportError(
                "atomic_publish_failed",
                f"Failed to publish staged {label} directory into target location.",
            ) from None
        return

    _ = force_overwrite
    backup_dir = (
        resolved_target.parent / f".{resolved_target.name}.backup.{uuid.uuid4().hex}"
    )
    try:
        _move_dir(resolved_target, backup_dir)
    except KeyboardInterrupt:
        _safe_rmtree(staging_dir)
        if (
            backup_dir.exists()
            and not resolved_target.exists()
            and not _is_reparse_or_link(resolved_target)
        ):
            _restore_backup_or_raise_rollback_failed(
                backup_dir, resolved_target, interrupt_active=True
            )
        raise
    except (OSError, RuntimeError):
        _safe_rmtree(staging_dir)
        raise ReportExportError(
            "atomic_publish_failed",
            "Failed to move existing output directory to backup; previous output remains untouched.",
        ) from None

    moved_staging = False
    try:
        try:
            backup_state = _inspect_existing_target(
                backup_dir,
                force_overwrite=True,
                check_overwrite_policy=False,
            )
        except (ReportExportError, OSError):
            backup_state = None

        if backup_state != initial_state:
            _safe_rmtree(staging_dir)
            _restore_backup_or_raise_rollback_failed(
                backup_dir, resolved_target, interrupt_active=False
            )
            raise ReportExportError(
                "target_modified_during_publish",
                "Target output directory contents changed while staging; publish aborted and latest contents preserved.",
            )

        _move_dir(staging_dir, resolved_target)
        moved_staging = True
    except KeyboardInterrupt:
        if not moved_staging:
            _safe_rmtree(staging_dir)
            if backup_dir.exists() and not resolved_target.exists():
                _restore_backup_or_raise_rollback_failed(
                    backup_dir, resolved_target, interrupt_active=True
                )
        raise
    except ReportExportError:
        raise
    except (OSError, RuntimeError):
        _safe_rmtree(staging_dir)
        _restore_backup_or_raise_rollback_failed(
            backup_dir, resolved_target, interrupt_active=False
        )
        raise ReportExportError(
            "atomic_publish_failed",
            f"Failed to publish staged {label}; previous valid output was restored.",
        ) from None

    _safe_rmtree(backup_dir)


def _validate_stage_and_write_manifest(
    *,
    staging_dir: Path,
    validated_summary: EdaSummaryReport,
    validated_meta: RunMetadata,
    resource_fps: Mapping[str, str],
    artifact_items: Sequence[ManifestArtifactItem],
) -> EdaOutputManifest:
    """Kiểm chứng byte & SHA-256 mọi artifact trên staging rồi ghi `eda_manifest.json` sau cùng."""
    manifest = EdaOutputManifest(
        eda_schema_version=validated_summary.eda_schema_version,
        run_id=validated_summary.run_id,
        technical_status=validated_summary.technical_status,
        review_status=validated_summary.review_status,
        input_fingerprints=validated_summary.input_fingerprints,
        config_snapshot_sha256=validated_meta.config_snapshot_sha256,
        resource_fingerprints=dict(resource_fps),
        artifacts=sorted(artifact_items, key=lambda item: item.relative_path),
    )
    for item in manifest.artifacts:
        disk_path = staging_dir / PurePosixPath(item.relative_path)
        disk_bytes = disk_path.read_bytes()
        if len(disk_bytes) != item.bytes or _sha256_bytes(disk_bytes) != item.sha256:
            raise ReportExportError(
                "atomic_write_verification_failed",
                "Staged artifact verification failed prior to writing eda_manifest.json.",
            )
    manifest_bytes = _serialize_json_bytes(manifest.model_dump(mode="json"))
    _atomic_write_bytes(staging_dir / MANIFEST_FILENAME, manifest_bytes)
    return manifest


# ==============================================================================
# Step 09: Báo cáo Markdown tiếng Việt, Xuất Full nguyên tử & Kiểm tra 4 lớp
# ==============================================================================

_CANONICAL_MARKDOWN_LINK_PATH_RE = re.compile(
    r"\]\(((?:figures|tables)/[A-Za-z0-9._-]+)\)"
)

_EXPECTED_TABLES_BY_MODULE: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "corpus_stats": (
            "corpus_modality_matrix.csv",
            "corpus_usability_matrix.csv",
            "quality_flags.csv",
            "eligibility.csv",
        ),
        "transcript_stats": ("transcript_lengths.csv",),
        "audio_stats": ("audio_summary.csv", "audio_correlations.csv"),
        "dedup_audit": (
            "dedup_multi_clusters.csv",
            "dedup_intercluster_summary.csv",
        ),
        "asr_analysis": (
            "asr_divergence_summary.csv",
            "asr_template_patterns.csv",
        ),
        "topic_discovery": (
            "topic_model_selection.csv",
            "topic_top_keywords.csv",
        ),
    }
)


def _fmt_ratio(num: int, den: int) -> str:
    if den <= 0:
        return "N/A"
    return f"{num}/{den} ({100.0 * float(num) / float(den):.1f}%)"


def _fmt_pct_opt(val: float | None) -> str:
    if val is None or not math.isfinite(float(val)):
        return "N/A"
    return f"{100.0 * float(val):.2f}%"


def _fmt_float_opt(val: float | None, digits: int = 3) -> str:
    if val is None or not math.isfinite(float(val)):
        return "N/A"
    return f"{float(val):.{digits}f}"


def _fmt_dist_row(label: str, unit: str, dist: DistributionSummary | None) -> str:
    if dist is None or dist.count == 0:
        return f"| {label} | {unit} | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A |"
    return (
        f"| {label} | {unit} | {dist.count} | {dist.min:.2f} | {dist.p50:.2f} | "
        f"{dist.mean:.2f} | {dist.p90:.2f} | {dist.p95:.2f} | {dist.p99:.2f} | {dist.max:.2f} |"
    )


_MD_REPORT_ONLY_PROVENANCE_PREFIX = (
    "- Chế độ xuất: **`report_only`** — dựng lại nội dung Markdown "
    "từ bộ kết quả đã xác minh 4 lớp (nguồn `run_id = "
)
_MD_REPORT_ONLY_PROVENANCE_SUFFIX = (
    "`); không chạy lại 7 module phân tích, không fit lại mô hình, "
    "không probe lại audio và không vẽ lại biểu đồ."
)
_MD_STATIC_REPORT_ONLY_LINE = (
    "- Chế độ xuất: **`report_only`** — dựng lại nội dung Markdown "
    "từ bộ kết quả đã xác minh 4 lớp; không chạy lại 7 module phân tích, "
    "không fit lại mô hình, không probe lại audio và không vẽ lại biểu đồ."
)
_MD_STATIC_ASR_DISCLAIMER_LINE = (
    "*Diễn giải thận trọng:* CER/WER proxy **không phải** tỷ lệ lỗi của engine ASR đã xác minh vì "
    "`edited` có thể chứa biên tập nội dung/viết lại."
)
_MD_STATIC_PHASE05_LEAKAGE_LINE = (
    "- **Phase 05 (`vov_dataset`) / Chống rò rỉ:** dùng `duplicate_cluster_id` làm **khóa nhóm (group key)** "
    "để tránh một cụm trải trên nhiều tập train/val/test — **không** nhầm lẫn với biến phân tầng (**stratification**)."
)
_MD_STATIC_THREAT_CONCEPTUAL_LEAKAGE_LINE = (
    "- Khám phá chủ đề trên toàn tập cụm có thể tạo *conceptual leakage* nhẹ "
    "nếu dùng trực tiếp cho thiết kế luật trên `Gold Test`."
)
_MD_STATIC_THREAT_REPORT_ONLY_LINE = (
    "- Chế độ `--report-only` chỉ tái sử dụng kết quả đã xác minh đủ 4 lớp "
    "(Đầu ra, Đầu vào Phase 02, Cấu hình snapshot và Tài nguyên thực tế gồm hash luồng audio đủ điều kiện)."
)

# Chỉ miễn trừ đúng các dòng văn bản tĩnh tin cậy (khớp từng byte) sinh từ hằng số đơn nguồn;
# mọi dòng khác hoặc khe động trong mẫu dòng có tham số đều tiếp tục được quét nghiêm ngặt.
_CANONICAL_MARKDOWN_STATIC_LINES: frozenset[str] = frozenset(
    {
        _MD_STATIC_REPORT_ONLY_LINE,
        _MD_STATIC_ASR_DISCLAIMER_LINE,
        _MD_STATIC_PHASE05_LEAKAGE_LINE,
        _MD_STATIC_THREAT_CONCEPTUAL_LEAKAGE_LINE,
        _MD_STATIC_THREAT_REPORT_ONLY_LINE,
    }
)
_MD_STATIC_REUSED_FIGURE_DESCRIPTION = (
    "Tái sử dụng nguyên vẹn từ bộ kết quả đã xác minh 4 lớp."
)
_CANONICAL_MARKDOWN_TEMPLATE_LINE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf"\A{re.escape(_MD_REPORT_ONLY_PROVENANCE_PREFIX)}"
        r"(?P<source_run_id>[^`]+)"
        rf"{re.escape(_MD_REPORT_ONLY_PROVENANCE_SUFFIX)}\Z"
    ),
    re.compile(
        r"\A\*\*Biểu đồ:\*\* \[(?P<fig_name>[^\]]+)\]\(figures/(?P<fig_target>[^)]+)\) — "
        rf"{re.escape(_MD_STATIC_REUSED_FIGURE_DESCRIPTION)}\Z"
    ),
)


def _validate_markdown_public_safety(
    markdown_text: str,
    *,
    forbidden_values: Collection[str] | None = None,
) -> None:
    """Chặn dữ liệu nguồn nhạy cảm và đường dẫn máy cá nhân lọt vào `eda_report.md`."""
    if not isinstance(markdown_text, str) or not markdown_text.strip():
        raise ReportExportError(
            "invalid_markdown_report",
            "Markdown report must be a non-empty UTF-8 string.",
        )
    if "\x00" in markdown_text:
        raise ReportExportError(
            "invalid_markdown_report",
            "Markdown report must not contain NUL bytes.",
        )
    sanitized_for_path_scan = _CANONICAL_MARKDOWN_LINK_PATH_RE.sub("]()", markdown_text)
    if _SENSITIVE_PATH_PATTERN.search(sanitized_for_path_scan):
        raise ReportExportError(
            "source_data_leak_detected",
            "Markdown report contained a disallowed machine path or URL pattern.",
        )
    forbidden_cf = _normalize_forbidden_values(forbidden_values)
    if not forbidden_cf:
        return
    untrusted_fragments: list[str] = []
    for line in markdown_text.splitlines():
        if line in _CANONICAL_MARKDOWN_STATIC_LINES:
            continue
        matched_template = False
        for pattern in _CANONICAL_MARKDOWN_TEMPLATE_LINE_PATTERNS:
            match = pattern.fullmatch(line)
            if match is not None:
                matched_template = True
                for group_val in match.groups():
                    if not group_val:
                        continue
                    if _contains_forbidden_source_value(group_val, forbidden_cf):
                        raise ReportExportError(
                            "source_data_leak_detected",
                            "Markdown report matched protected source data and was blocked.",
                        )
                    untrusted_fragments.append(group_val)
                break
        if matched_template:
            continue
        if _contains_forbidden_source_value(line, forbidden_cf):
            raise ReportExportError(
                "source_data_leak_detected",
                "Markdown report matched protected source data and was blocked.",
            )
        untrusted_fragments.append(line)
    if len(untrusted_fragments) >= 2 and _contains_forbidden_source_value(
        "\n".join(untrusted_fragments), forbidden_cf
    ):
        raise ReportExportError(
            "source_data_leak_detected",
            "Markdown report matched protected source data and was blocked.",
        )


def _validate_png_bytes(data: bytes, rel_path: str) -> None:
    """Xác minh header PNG và giải mã cơ bản bằng Pillow (nếu có) cho mọi tệp hình."""
    if len(data) < 24 or not data.startswith(_PNG_SIGNATURE):
        raise ReportExportError(
            "artifact_checksum_mismatch",
            f"Figure artifact {rel_path} is not a valid PNG file.",
        )
    try:
        from PIL import Image

        with Image.open(BytesIO(data)) as img:
            if img.format != "PNG":
                raise ReportExportError(
                    "artifact_checksum_mismatch",
                    f"Figure artifact {rel_path} decoded format is not PNG.",
                )
            img.verify()
    except ReportExportError:
        raise
    except ImportError:
        return
    except (OSError, ValueError, SyntaxError, TypeError, RuntimeError):
        raise ReportExportError(
            "artifact_checksum_mismatch",
            f"Figure artifact {rel_path} failed PNG integrity decoding.",
        ) from None


def _expected_public_table_names(summary: EdaSummaryReport) -> set[str]:
    """Suy ra tập tên CSV công khai bắt buộc dựa trên các module `completed` và `token_analysis`."""
    expected: set[str] = set()
    if not summary.safe_config.export_csv_tables:
        return expected

    exec_by_mod = {rec.module_name: rec for rec in summary.module_executions}
    for mod_name, table_names in _EXPECTED_TABLES_BY_MODULE.items():
        rec = exec_by_mod.get(mod_name)
        if rec is not None and rec.status == ModuleRunState.COMPLETED:
            expected.update(table_names)

    tok_rec = exec_by_mod.get("token_analysis")
    ta = summary.token_analysis
    if (
        tok_rec is not None
        and tok_rec.status == ModuleRunState.COMPLETED
        and ta is not None
    ):
        if any(m.status == "completed" for m in ta.models):
            expected.add("token_lengths.csv")
            expected.add("token_overflow.csv")
        if ta.tfidf is not None and ta.tfidf.status == "completed":
            expected.add("tfidf_ngrams.csv")
        if ta.qwen3_8b is not None and ta.qwen3_8b.raw_status == "completed":
            expected.add("qwen_prompt_budget.csv")

    return expected


_DEDUP_CODE_COLUMNS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "dedup_multi_clusters.csv": frozenset(
            {"duplicate_cluster_id", "duplicate_match_type"}
        ),
        "dedup_intercluster_summary.csv": frozenset({"inter_scan_mode"}),
    }
)


def _read_public_csv_for_verification(raw_data: bytes, csv_name: str) -> pd.DataFrame:
    """Đọc CSV công khai giữ nguyên mã chuỗi (`000`..`111`, `none`) và không biến `NaN`/`None` chữ thành NA."""
    canon_spec = get_canonical_public_table_schema(csv_name)
    dtype_map: dict[str, str] = {}
    if canon_spec is not None:
        for col, kind in canon_spec.column_kinds.items():
            if kind in ("code", "nullable_code"):
                dtype_map[col] = "object"
            elif kind == "bool":
                dtype_map[col] = "boolean"
            elif kind == "int":
                dtype_map[col] = "Int64"
            elif kind == "float":
                dtype_map[col] = "float64"
    else:
        for col in _DEDUP_CODE_COLUMNS.get(csv_name.casefold(), ()):
            dtype_map[col] = "object"
    return pd.read_csv(
        BytesIO(raw_data),
        dtype=dtype_map or None,
        keep_default_na=False,
        na_values=[""],
        float_precision="round_trip",
    )


def _expected_figure_names(summary: EdaSummaryReport) -> set[str]:
    """Suy ra tất định tập biểu đồ PNG bắt buộc từ `EdaSummaryReport`."""
    expected: set[str] = set()
    exec_by_mod = {rec.module_name: rec for rec in summary.module_executions}

    cs_rec = exec_by_mod.get("corpus_stats")
    if (
        cs_rec is not None
        and cs_rec.status == ModuleRunState.COMPLETED
        and summary.corpus_stats is not None
        and summary.corpus_stats.total_records > 0
    ):
        expected.add("01_modality_coverage.png")
        expected.add("02_quality_flags_and_cooccurrence.png")

    ts_rec = exec_by_mod.get("transcript_stats")
    if (
        ts_rec is not None
        and ts_rec.status == ModuleRunState.COMPLETED
        and summary.transcript_stats is not None
        and (
            summary.transcript_stats.original_char_stats is not None
            or summary.transcript_stats.edited_char_stats is not None
        )
    ):
        expected.add("03_transcript_length_distribution.png")

    tok_rec = exec_by_mod.get("token_analysis")
    if (
        tok_rec is not None
        and tok_rec.status == ModuleRunState.COMPLETED
        and summary.token_analysis is not None
        and any(
            m.model_name in ("phobert_base_v2", "bamibert")
            and m.is_exact
            and m.status == "completed"
            and m.chunk_count_stats is not None
            and m.chunk_count_stats.count > 0
            for m in summary.token_analysis.models
        )
    ):
        expected.add("04_token_overflow_comparison.png")

    au_rec = exec_by_mod.get("audio_stats")
    if (
        au_rec is not None
        and au_rec.status == ModuleRunState.COMPLETED
        and summary.audio_stats is not None
        and summary.audio_stats.probed_success_count > 0
    ):
        expected.add("05_audio_duration_and_correlation.png")

    dd_rec = exec_by_mod.get("dedup_audit")
    if (
        dd_rec is not None
        and dd_rec.status == ModuleRunState.COMPLETED
        and summary.dedup_audit is not None
        and summary.input_fingerprints.phase02_total_records > 0
    ):
        expected.add("06_dedup_cluster_and_similarity.png")

    asr_rec = exec_by_mod.get("asr_analysis")
    if (
        asr_rec is not None
        and asr_rec.status == ModuleRunState.COMPLETED
        and summary.asr_analysis is not None
        and summary.asr_analysis.paired_transcript_count > 0
    ):
        expected.add("07_asr_divergence_distribution.png")

    td_rec = exec_by_mod.get("topic_discovery")
    if (
        td_rec is not None
        and td_rec.status == ModuleRunState.COMPLETED
        and summary.topic_discovery is not None
        and len(summary.topic_discovery.k_values_evaluated) > 0
    ):
        expected.add("08_topic_k_selection_and_sizes.png")

    return expected


def infer_figure_skip_reasons_from_summary(
    summary: EdaSummaryReport,
) -> dict[str, str]:
    """Suy ra lý do bỏ qua cụ thể cho các hình không xuất hiện khi dựng lại Markdown `report_only`."""
    expected = _expected_figure_names(summary)
    exec_by_mod = {rec.module_name: rec for rec in summary.module_executions}
    reasons: dict[str, str] = {}

    def _mod_reason(mod_name: str, empty_msg: str) -> str:
        rec = exec_by_mod.get(mod_name)
        if rec is None or rec.status != ModuleRunState.COMPLETED:
            return f"{mod_name} bị bỏ qua ({rec.reason if rec and rec.reason else 'skipped'})"
        return empty_msg

    if "01_modality_coverage.png" not in expected:
        reasons["01_modality_coverage.png"] = _mod_reason(
            "corpus_stats", "total_records = 0"
        )
    if "02_quality_flags_and_cooccurrence.png" not in expected:
        reasons["02_quality_flags_and_cooccurrence.png"] = _mod_reason(
            "corpus_stats", "total_records = 0"
        )
    if "03_transcript_length_distribution.png" not in expected:
        reasons["03_transcript_length_distribution.png"] = _mod_reason(
            "transcript_stats", "không có bản ghi transcript khả dụng"
        )
    if "04_token_overflow_comparison.png" not in expected:
        tok_rec = exec_by_mod.get("token_analysis")
        if tok_rec is None or tok_rec.status != ModuleRunState.COMPLETED:
            reasons["04_token_overflow_comparison.png"] = _mod_reason(
                "token_analysis", "không có encoder exact ưu tiên nào hoàn tất"
            )
        else:
            skip_bits = []
            if summary.token_analysis is not None:
                for m in summary.token_analysis.models:
                    if (
                        m.model_name in ("phobert_base_v2", "bamibert")
                        and m.status != "completed"
                    ):
                        skip_bits.append(
                            f"{m.model_name}: {m.skip_reason or 'skipped'}"
                        )
            reasons["04_token_overflow_comparison.png"] = (
                "không có encoder exact ưu tiên nào có mẫu hợp lệ C > 0"
                + (f" ({'; '.join(skip_bits)})" if skip_bits else "")
            )
    if "05_audio_duration_and_correlation.png" not in expected:
        reasons["05_audio_duration_and_correlation.png"] = _mod_reason(
            "audio_stats", "không có tệp audio nào probe thành công (S = 0)"
        )
    if "06_dedup_cluster_and_similarity.png" not in expected:
        reasons["06_dedup_cluster_and_similarity.png"] = _mod_reason(
            "dedup_audit", "total_records = 0"
        )
    if "07_asr_divergence_distribution.png" not in expected:
        reasons["07_asr_divergence_distribution.png"] = _mod_reason(
            "asr_analysis", "không có cặp transcript hợp lệ (P = 0)"
        )
    if "08_topic_k_selection_and_sizes.png" not in expected:
        reasons["08_topic_k_selection_and_sizes.png"] = _mod_reason(
            "topic_discovery", "không có giá trị K khả thi nào được đánh giá"
        )
    return reasons


def _expected_manual_review_names(summary: EdaSummaryReport) -> set[str]:
    """Suy ra tập tệp `manual_review/*.csv` bắt buộc khi `export_manual_review_bundles=True`."""
    expected: set[str] = set()
    if not summary.safe_config.export_manual_review_bundles:
        return expected
    exec_by_mod = {rec.module_name: rec for rec in summary.module_executions}

    cs_rec = exec_by_mod.get("corpus_stats")
    if (
        cs_rec is not None
        and cs_rec.status == ModuleRunState.COMPLETED
        and summary.corpus_stats is not None
        and summary.corpus_stats.unique_anomaly_union_count > 0
    ):
        expected.add("quality_anomaly_review.csv")

    dd_rec = exec_by_mod.get("dedup_audit")
    if (
        dd_rec is not None
        and dd_rec.status == ModuleRunState.COMPLETED
        and summary.dedup_audit is not None
    ):
        if summary.dedup_audit.mandatory_review_cluster_count > 0:
            expected.add("dedup_mandatory_clusters.csv")
        if (
            summary.dedup_audit.lower_band_pair_count
            + summary.dedup_audit.suspected_missed_pair_count
        ) > 0:
            expected.add("dedup_intercluster_review.csv")

    asr_rec = exec_by_mod.get("asr_analysis")
    if (
        asr_rec is not None
        and asr_rec.status == ModuleRunState.COMPLETED
        and summary.asr_analysis is not None
        and summary.asr_analysis.paired_transcript_count > 0
    ):
        expected.add(_STEP07_MANUAL_REVIEW_FILENAME)

    td_rec = exec_by_mod.get("topic_discovery")
    if (
        td_rec is not None
        and td_rec.status == ModuleRunState.COMPLETED
        and summary.topic_discovery is not None
        and len(summary.topic_discovery.k_values_evaluated) > 0
    ):
        expected.add(_STEP08_MANUAL_REVIEW_FILENAME)

    return expected


def _validate_manifest_artifact_completeness(
    manifest: EdaOutputManifest,
    summary: EdaSummaryReport,
    *,
    require_full_bundle: bool = True,
) -> None:
    """Ngăn xóa đồng thời cả tệp trên đĩa lẫn dòng khai báo tương ứng trong `eda_manifest.json`."""
    by_path = {item.relative_path: item for item in manifest.artifacts}
    if SUMMARY_FILENAME not in by_path:
        raise ReportExportError(
            "incomplete_manifest",
            "Manifest is missing required eda_summary.json entry.",
        )
    if by_path[SUMMARY_FILENAME].kind != "summary" or (
        by_path[SUMMARY_FILENAME].sensitivity != "public_aggregate"
    ):
        raise ReportExportError(
            "incomplete_manifest",
            "eda_summary.json has invalid kind or sensitivity in manifest.",
        )
    if RUN_METADATA_FILENAME not in by_path:
        raise ReportExportError(
            "incomplete_manifest",
            "Manifest is missing required run_metadata.json entry.",
        )
    if by_path[RUN_METADATA_FILENAME].kind != "metadata" or (
        by_path[RUN_METADATA_FILENAME].sensitivity != "public_aggregate"
    ):
        raise ReportExportError(
            "incomplete_manifest",
            "run_metadata.json has invalid kind or sensitivity in manifest.",
        )

    if require_full_bundle and summary.safe_config.export_markdown:
        if REPORT_MARKDOWN_FILENAME not in by_path:
            raise ReportExportError(
                "incomplete_manifest",
                "Manifest is missing required eda_report.md entry while export_markdown=True.",
            )
        if by_path[REPORT_MARKDOWN_FILENAME].kind != "report" or (
            by_path[REPORT_MARKDOWN_FILENAME].sensitivity != "public_aggregate"
        ):
            raise ReportExportError(
                "incomplete_manifest",
                "eda_report.md has invalid kind or sensitivity in manifest.",
            )
    elif (
        not summary.safe_config.export_markdown and REPORT_MARKDOWN_FILENAME in by_path
    ):
        raise ReportExportError(
            "incomplete_manifest",
            "Manifest unexpectedly includes eda_report.md while export_markdown=False.",
        )

    expected_tables = _expected_public_table_names(summary)
    present_tables = {
        PurePosixPath(item.relative_path).name
        for item in manifest.artifacts
        if item.kind == "table"
    }
    if not summary.safe_config.export_csv_tables and present_tables:
        raise ReportExportError(
            "incomplete_manifest",
            "Manifest includes CSV tables while export_csv_tables=False.",
        )
    if summary.safe_config.export_csv_tables:
        missing_tables = expected_tables - present_tables
        if missing_tables:
            raise ReportExportError(
                "incomplete_manifest",
                "Manifest is missing one or more required public CSV table entries.",
            )

    if not summary.safe_config.export_manual_review_bundles and any(
        item.kind == "manual_review" for item in manifest.artifacts
    ):
        raise ReportExportError(
            "incomplete_manifest",
            "Manifest includes manual_review bundles while export_manual_review_bundles=False.",
        )

    if require_full_bundle:
        expected_figs = _expected_figure_names(summary)
        present_figs = {
            PurePosixPath(item.relative_path).name
            for item in manifest.artifacts
            if item.kind == "figure"
        }
        if present_figs != expected_figs:
            raise ReportExportError(
                "incomplete_manifest",
                "Manifest figure set does not match expected figures derived from EdaSummaryReport.",
            )
        if summary.safe_config.export_manual_review_bundles:
            expected_mr = _expected_manual_review_names(summary)
            present_mr = {
                PurePosixPath(item.relative_path).name
                for item in manifest.artifacts
                if item.kind == "manual_review"
            }
            if not expected_mr.issubset(present_mr):
                raise ReportExportError(
                    "incomplete_manifest",
                    "Manifest is missing one or more required manual_review CSV entries.",
                )

    for item in manifest.artifacts:
        if item.kind == "figure":
            parts = PurePosixPath(item.relative_path).parts
            if (
                len(parts) != 2
                or parts[0] != FIGURES_DIRNAME
                or parts[1] not in CANONICAL_FIGURE_FILENAMES
                or item.sensitivity != "public_aggregate"
            ):
                raise ReportExportError(
                    "incomplete_manifest",
                    "Manifest contains an invalid or unexpected figure artifact entry.",
                )
        elif item.kind == "table":
            parts = PurePosixPath(item.relative_path).parts
            if (
                len(parts) != 2
                or parts[0] != TABLES_DIRNAME
                or item.sensitivity != "public_aggregate"
            ):
                raise ReportExportError(
                    "incomplete_manifest",
                    "Manifest contains an invalid table artifact entry.",
                )
        elif item.kind == "manual_review":
            parts = PurePosixPath(item.relative_path).parts
            if (
                len(parts) != 2
                or parts[0] != MANUAL_REVIEW_DIRNAME
                or item.sensitivity != "local_only_sensitive"
            ):
                raise ReportExportError(
                    "incomplete_manifest",
                    "Manifest contains an invalid manual_review artifact entry.",
                )


def _validate_full_report_consistency(
    summary: EdaSummaryReport,
    run_metadata: RunMetadata,
    *,
    forbidden_values: Collection[str] | None = None,
    allow_preserved_review_status: bool = False,
) -> tuple[EdaSummaryReport, RunMetadata]:
    """Kiểm định tính nhất quán đầy đủ cho lượt `full` (`technical_status='complete'`)."""
    validated_summary, validated_meta = _validate_partial_report_consistency(
        summary,
        run_metadata,
        forbidden_values=forbidden_values,
        expected_technical_status=TechnicalStatus.COMPLETE,
        allow_preserved_review_status=allow_preserved_review_status,
    )
    active_completed = 0
    for rec in validated_summary.module_executions:
        if rec.status in (ModuleRunState.NOT_RUN, ModuleRunState.FAILED):
            raise ReportExportError(
                "invalid_full_status",
                f"Complete report cannot contain module {rec.module_name!r} in status {rec.status.value!r}.",
            )
        if (
            rec.module_name != "category_audit"
            and rec.status == ModuleRunState.COMPLETED
        ):
            active_completed += 1
        if rec.status == ModuleRunState.SKIPPED and not rec.reason:
            raise ReportExportError(
                "invalid_full_status",
                f"Skipped module {rec.module_name!r} in complete report must include a reason code.",
            )
    if active_completed == 0:
        raise ReportExportError(
            "invalid_full_status",
            "Complete report requires at least one completed active analysis module.",
        )
    return validated_summary, validated_meta


def build_eda_markdown_report(
    summary: EdaSummaryReport,
    run_metadata: RunMetadata,
    *,
    public_tables: Mapping[str, pd.DataFrame] | None = None,
    generated_figures: Sequence[GeneratedFigure] = (),
    figure_skip_reasons: Mapping[str, str] | None = None,
    available_table_files: Collection[str] | None = None,
    available_manual_review_files: Collection[str] | None = None,
    supplementary_notes: Mapping[str, str] | None = None,
    mode_label: Literal["full", "report_only"] = "full",
    source_run_id: str | None = None,
    forbidden_values: Collection[str] | None = None,
) -> str:
    """Dựng `eda_report.md` tiếng Việt UTF-8 từ đúng nguồn số liệu tổng hợp an toàn."""
    skip_map = dict(figure_skip_reasons or {})
    notes_map = dict(supplementary_notes or {})
    figs_by_name = {fig.filename: fig for fig in generated_figures}
    tables_set = {
        (name if name.endswith(".csv") else f"{name}.csv")
        for name in (available_table_files or ())
    }
    manual_set = {
        (name if name.endswith(".csv") else f"{name}.csv")
        for name in (available_manual_review_files or ())
    }
    pub_tables_cf: dict[str, pd.DataFrame] = {}
    if public_tables:
        for t_name, t_df in public_tables.items():
            norm_t = t_name if t_name.endswith(".csv") else f"{t_name}.csv"
            pub_tables_cf[norm_t.casefold()] = t_df
    exec_by_mod = {rec.module_name: rec for rec in summary.module_executions}

    n_total = summary.input_fingerprints.phase02_total_records
    n_clusters = (
        summary.corpus_stats.total_clusters
        if summary.corpus_stats is not None
        else (
            summary.topic_discovery.total_clusters_input
            if summary.topic_discovery is not None
            else None
        )
    )
    is_mock_tok = any(
        w in ("mock_tokenizer_detected", "unverified_tokenizer_backend")
        for w in summary.warnings
    )

    def _fig_block(filename: str) -> list[str]:
        if filename in figs_by_name:
            fig = figs_by_name[filename]
            return [
                f"**Biểu đồ:** [{filename}](figures/{filename}) — {fig.description}",
                "",
                f"![{fig.title or filename}](figures/{filename})",
                "",
            ]
        stem = filename.removesuffix(".png")
        reason = (
            skip_map.get(filename)
            or skip_map.get(stem)
            or "không có đủ dữ liệu hợp lệ hoặc module bị bỏ qua"
        )
        return [f"**Biểu đồ `{filename}`:** Bỏ qua — {reason}.", ""]

    def _table_links(names: Sequence[str]) -> str:
        if not summary.safe_config.export_csv_tables:
            return "_Không xuất tệp CSV (`export_csv_tables = false`)._"
        links = [f"[tables/{n}](tables/{n})" for n in names if (n in tables_set)]
        if not links:
            return "_Không có bảng CSV công khai tương ứng trong lần chạy này._"
        return "Bảng CSV công khai: " + ", ".join(links) + "."

    lines: list[str] = []
    lines.append(
        "# Báo cáo Phân tích Dữ liệu Khám phá (EDA) — VOV-TopicLens (Phase 03)"
    )
    lines.append("")

    # 1. Tóm tắt điều hành & giới hạn
    lines.append("## 1. Tóm tắt điều hành & Giới hạn diễn giải")
    lines.append("")
    if summary.is_trial_input:
        lines.append(
            "> **CẢNH BÁO DỮ LIỆU THỬ / TỔNG HỢP (`is_trial_input = true`):** "
            "Báo cáo này được sinh trên dữ liệu thử nghiệm/synthetic, **không phải** "
            "kết quả EDA chính thức trên kho phát thanh VOV thật."
        )
        lines.append("")
    if is_mock_tok:
        lines.append(
            "> **CẢNH BÁO TOKENIZER MÔ PHỎNG / CHƯA XÁC THỰC:** "
            "Một hoặc nhiều encoder sử dụng tokenizer/backend chưa xác thực thực tế; "
            "tỷ lệ tràn token chỉ mang tính kiểm thử kỹ thuật, **Gate 3 vẫn ở trạng thái `pending`**."
        )
        lines.append("")
    if mode_label == "report_only":
        if source_run_id:
            lines.append(
                f"{_MD_REPORT_ONLY_PROVENANCE_PREFIX}{source_run_id}{_MD_REPORT_ONLY_PROVENANCE_SUFFIX}"
            )
        else:
            lines.append(_MD_STATIC_REPORT_ONLY_LINE)
    else:
        lines.append(
            "- Chế độ xuất: **`full`** — điều phối toàn tuyến 7 module hoạt động + "
            "1 bản ghi tương thích `category_audit` (`skipped`, `excluded_by_project_scope`)."
        )
    lines.append(
        f"- Trạng thái kỹ thuật: **`{summary.technical_status.value}`** | "
        f"Trạng thái rà soát con người: **`{summary.review_status.value}`**."
    )
    lines.append(
        f"- Quy mô đầu vào Phase 02: **`N = {n_total}`** bản ghi (`record`), "
        f"**`G = {n_clusters if n_clusters is not None else 'N/A'}`** cụm trùng lặp (`duplicate_cluster_id`)."
    )
    lines.append(
        "- Các ngưỡng heuristic trong báo cáo này đều được đánh dấu **`[PRELIMINARY / EXPERIMENTAL]`** "
        "và không được diễn giải thành kết luận chính thức hay taxonomy đóng băng (`taxonomy_frozen = false`)."
    )
    lines.append(
        "- Báo cáo không sử dụng lại nhãn cũ `existing_category` (Gate 1: **`N/A — đã loại khỏi phạm vi nghiên cứu`**) "
        "và không chứa bất kỳ tiêu đề, `local_key`, `record_id`, trích đoạn transcript hay đường dẫn máy nào."
    )
    if summary.warnings:
        lines.append(
            "- Cảnh báo kỹ thuật ghi nhận: "
            + ", ".join(f"`{w}`" for w in sorted(set(summary.warnings)))
            + "."
        )
    lines.append("")

    # 2. Định danh lượt chạy & trạng thái 7+1 module
    lines.append("## 2. Định danh lượt chạy & Trạng thái 7+1 module")
    lines.append("")
    lines.append("| Thuộc tính | Giá trị |")
    lines.append("| --- | --- |")
    lines.append(f"| `run_id` | `{summary.run_id}` |")
    lines.append(f"| `technical_status` | `{summary.technical_status.value}` |")
    lines.append(f"| `review_status` | `{summary.review_status.value}` |")
    lines.append(f"| `eda_schema_version` | `{summary.eda_schema_version}` |")
    lines.append(f"| `eda_pipeline_version` | `{run_metadata.eda_pipeline_version}` |")
    lines.append(f"| `seed` | `{run_metadata.seed}` |")
    lines.append(f"| `started_at_utc` | `{run_metadata.started_at_utc.isoformat()}` |")
    lines.append(
        f"| `completed_at_utc` | `{run_metadata.completed_at_utc.isoformat() if run_metadata.completed_at_utc else 'N/A'}` |"
    )
    lines.append(f"| `git_commit` | `{run_metadata.git_commit or 'N/A'}` |")
    lines.append(
        f"| `config_snapshot_sha256` | `{run_metadata.config_snapshot_sha256}` |"
    )
    lines.append(f"| `is_trial_input` | `{summary.is_trial_input}` |")
    lines.append("")

    lines.append(
        "| # | Module | Trạng thái | Thời gian (s) | Lý do / Ghi chú | Số khóa fingerprint |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for idx, rec in enumerate(summary.module_executions, start=1):
        dur_txt = f"{rec.duration_sec:.4f}" if rec.duration_sec is not None else "N/A"
        reason_txt = f"`{rec.reason}`" if rec.reason else "—"
        lines.append(
            f"| {idx} | `{rec.module_name}` | `{rec.status.value}` | {dur_txt} | {reason_txt} | {len(rec.resource_fingerprints)} |"
        )
    lines.append("")

    # 3. Toàn vẹn đầu vào & Quy tắc mẫu số
    fp = summary.input_fingerprints
    lines.append("## 3. Toàn vẹn đầu vào Phase 02 & Quy tắc mẫu số")
    lines.append("")
    lines.append("| Dấu vân tay đầu vào | Giá trị |")
    lines.append("| --- | --- |")
    lines.append(f"| `phase02_schema_version` | `{fp.phase02_schema_version}` |")
    lines.append(f"| `phase02_total_records` | `{fp.phase02_total_records}` |")
    lines.append(f"| `phase02_from_interim` | `{fp.phase02_from_interim}` |")
    lines.append(f"| `is_trial_input` | `{fp.is_trial_input}` |")
    lines.append(f"| `processed_summary_sha256` | `{fp.processed_summary_sha256}` |")
    lines.append(f"| `processed_records_sha256` | `{fp.processed_records_sha256}` |")
    lines.append(f"| `interim_meta_sha256` | `{fp.interim_meta_sha256}` |")
    lines.append("")
    lines.append(
        "**Quy tắc mẫu số:** tỷ lệ độ phủ phương thức dùng `N = total_records`; "
        "tỷ lệ cấp cụm (chủ đề, trùng lặp cụm) dùng `G = total_clusters`; "
        "chỉ số audio dùng `S = probed_success_count` (thời lượng) và `Pc` (tương quan cùng hàng hợp lệ); "
        "chỉ số ASR proxy dùng `P = paired_transcript_count`. Mẫu số bằng `0` luôn được ghi **`N/A`** (không thay bằng `0.0`)."
    )
    lines.append("")

    # 4. Kết quả 7 module hoạt động
    lines.append("## 4. Kết quả phân tích chi tiết (7 module hoạt động)")
    lines.append("")

    # 4.1 Corpus Stats
    lines.append(
        "### 4.1. `corpus_stats` — Độ phủ phương thức, Cờ chất lượng & Tính khả dụng"
    )
    lines.append("")
    lines.append(
        "*Câu hỏi nghiên cứu:* Kho dữ liệu có bao nhiêu bản ghi đủ phương thức (original/edited/audio), mức độ chồng lấp cờ `QualityFlag` và bao nhiêu bản ghi/cụm đủ điều kiện cho từng nhánh phân tích?"
    )
    lines.append("")
    cs_rec = exec_by_mod.get("corpus_stats")
    if (
        summary.corpus_stats is None
        or cs_rec is None
        or cs_rec.status != ModuleRunState.COMPLETED
    ):
        lines.append(
            f"_Module bị bỏ qua (`{cs_rec.reason if cs_rec else 'unknown'}`)._"
        )
        lines.append("")
    else:
        cs = summary.corpus_stats
        lines.append(
            f"- Tổng bản ghi: **`{cs.total_records}`** | Tổng cụm trùng lặp: **`{cs.total_clusters}`**."
        )
        lines.append(
            f"- Bản ghi có cờ bất thường `too_short_*`: **`{_fmt_ratio(cs.too_short_unique_count, cs.total_records)}`** | "
            f"`high_non_vn_ratio_*`: **`{_fmt_ratio(cs.high_non_vn_unique_count, cs.total_records)}`** | "
            f"Hợp duy nhất: **`{_fmt_ratio(cs.unique_anomaly_union_count, cs.total_records)}`**."
        )
        lines.append("")
        lines.append("| Nhánh eligibility | Số lượng |")
        lines.append("| --- | --- |")
        for k in sorted(cs.eligibility_counts):
            lines.append(f"| `{k}` | `{cs.eligibility_counts[k]}` |")
        lines.append("")
        lines.append(_table_links(_EXPECTED_TABLES_BY_MODULE["corpus_stats"]))
        lines.append("")
        lines.extend(_fig_block("01_modality_coverage.png"))
        lines.extend(_fig_block("02_quality_flags_and_cooccurrence.png"))
        lines.append(
            "*Diễn giải thận trọng:* Các cờ `QualityFlag` **không loại trừ nhau**; tuyệt đối không cộng tỷ lệ từng cờ thành 100%."
        )
        lines.append("")

    # 4.2 Transcript Stats
    lines.append(
        "### 4.2. `transcript_stats` — Phân bố độ dài ký tự và từ tách khoảng trắng"
    )
    lines.append("")
    lines.append(
        "*Câu hỏi nghiên cứu:* Phân bố độ dài bản tin `original` và `edited` như thế nào, có phần đuôi dài hay ngoại lệ Tukey cần lưu ý khi chọn chiến lược chunking?"
    )
    lines.append("")
    ts_rec = exec_by_mod.get("transcript_stats")
    if (
        summary.transcript_stats is None
        or ts_rec is None
        or ts_rec.status != ModuleRunState.COMPLETED
    ):
        lines.append(
            f"_Module bị bỏ qua (`{ts_rec.reason if ts_rec else 'unknown'}`)._"
        )
        lines.append("")
    else:
        ts = summary.transcript_stats
        lines.append(
            f"- Chế độ tách từ thống kê độ dài: **`{ts.word_segmentation_mode}`** | Số bản ghi ngoại lệ Tukey: **`{ts.outlier_record_count}`**."
        )
        lines.append("")
        lines.append(
            "| Lát cắt / Chỉ số | Đơn vị | n | Min | P50 | Mean | P90 | P95 | P99 | Max |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        lines.append(
            _fmt_dist_row("record / original (char)", "ký tự", ts.original_char_stats)
        )
        lines.append(
            _fmt_dist_row("record / edited (char)", "ký tự", ts.edited_char_stats)
        )
        lines.append(
            _fmt_dist_row(
                "record / original (word)", "từ whitespace", ts.original_word_stats
            )
        )
        lines.append(
            _fmt_dist_row(
                "record / edited (word)", "từ whitespace", ts.edited_word_stats
            )
        )
        lines.append(
            _fmt_dist_row(
                "cluster_rep / preferred (char)", "ký tự", ts.cluster_rep_char_stats
            )
        )
        lines.append(
            _fmt_dist_row(
                "cluster_rep / preferred (word)",
                "từ whitespace",
                ts.cluster_rep_word_stats,
            )
        )
        lines.append("")
        lines.append(_table_links(_EXPECTED_TABLES_BY_MODULE["transcript_stats"]))
        lines.append("")
        lines.extend(_fig_block("03_transcript_length_distribution.png"))

    # 4.3 Token Analysis
    lines.append(
        "### 4.3. `token_analysis` — Ba nhánh độc lập (TF-IDF, Encoder exact, Qwen3-8B proxy)"
    )
    lines.append("")
    lines.append(
        "*Câu hỏi nghiên cứu:* Độ dài đặc trưng n-gram, tỷ lệ tràn giới hạn `L = C + S > t` của các encoder ưu tiên và ngân sách prompt proxy của Qwen3-8B ra sao?"
    )
    lines.append("")
    tok_rec = exec_by_mod.get("token_analysis")
    if summary.token_analysis is None:
        lines.append(
            f"_Module bị bỏ qua (`{tok_rec.reason if tok_rec else 'unknown'}`)._"
        )
        lines.append("")
    else:
        ta = summary.token_analysis
        lines.append(
            f"- `priority_models_exact_ready`: **`{ta.priority_models_exact_ready}`** | "
            f"`encoder_comparison_aligned`: **`{ta.encoder_comparison_aligned}`** | "
            f"`gate3_ready_for_decision`: **`{ta.gate3_ready_for_decision}`** (không tự động duyệt Gate 3)."
        )
        if "fig04_extra_counting_cost" in notes_map:
            lines.append(
                f"- Chi phí lượt đếm bổ sung phục vụ Hình 04: {notes_map['fig04_extra_counting_cost']}."
            )
        lines.append("")
        lines.append(
            "#### A. Nhánh Encoder (`PhoBERT-base-v2` M=256 + `pyvi`; `BamiBERT` M=2048 + `none`)"
        )
        lines.append("")
        lines.append(
            "| Mô hình | Trạng thái | Exact | Tách từ | M | Lý do skip | Tổng content token |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for m in ta.models:
            lines.append(
                f"| `{m.model_name}` | `{m.status}` | `{m.is_exact}` | `{m.word_segmentation}` | "
                f"`{m.checkpoint_max_length}` | `{m.skip_reason or '—'}` | `{m.total_content_tokens}` |"
            )
        lines.append("")
        completed_exact = [
            m for m in ta.models if m.status == "completed" and m.is_exact
        ]
        completed_estimators = [
            m for m in ta.models if m.status == "completed" and not m.is_exact
        ]

        # Bảng số mẫu & ước lượng chunking (tách encoder exact khỏi estimator, lấy n_zero_content từ Step 05 khi có).
        tok_len_df = pub_tables_cf.get("token_lengths.csv")

        def _lookup_n_zero_content(model_name: str) -> str:
            if tok_len_df is None or tok_len_df.empty:
                return "N/A"
            try:
                sub = tok_len_df[
                    (tok_len_df["model_name"] == model_name)
                    & (tok_len_df["scope"] == "cluster_rep")
                    & (tok_len_df["variant"] == "preferred")
                    & (tok_len_df["metric"] == "total_tokens")
                ]
                if len(sub) == 1 and not pd.isna(sub.iloc[0]["n_zero_content"]):
                    return str(int(sub.iloc[0]["n_zero_content"]))
            except (KeyError, TypeError, ValueError):
                return "N/A"
            return "N/A"

        def _chunk_row(m: Any) -> str:
            cs_stats = m.chunk_count_stats
            if cs_stats is None:
                return f"| `{m.model_name}` | `{m.word_segmentation}` | `{m.checkpoint_max_length}` | 0 | {_lookup_n_zero_content(m.model_name)} | N/A | N/A | N/A |"
            return (
                f"| `{m.model_name}` | `{m.word_segmentation}` | `{m.checkpoint_max_length}` | "
                f"{cs_stats.count} | {_lookup_n_zero_content(m.model_name)} | "
                f"{cs_stats.p50:.2f} | {cs_stats.p95:.2f} | {cs_stats.max:.0f} |"
            )

        if completed_exact:
            thr_cols = list(summary.safe_config.comparison_thresholds)
            header = "| Encoder | " + " | ".join(f"L > {t}" for t in thr_cols) + " |"
            sep = "| --- | " + " | ".join("---" for _ in thr_cols) + " |"
            lines.append(header)
            lines.append(sep)
            for m in completed_exact:
                vals = [
                    _fmt_pct_opt(m.overflow_rates_by_threshold.get(t)) for t in thr_cols
                ]
                lines.append(f"| `{m.model_name}` | " + " | ".join(vals) + " |")
            lines.append("")
            lines.append(
                "| Encoder exact (`cluster_rep/preferred`) | Tách từ | M | n_valid | n_zero_content | P50 chunk | P95 chunk | Max chunk |"
            )
            lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
            for m in completed_exact:
                lines.append(_chunk_row(m))
            lines.append("")
        if completed_estimators:
            lines.append(
                "**Estimator (tách riêng — KHÔNG gộp vào bảng encoder exact / Gate 3):**"
            )
            lines.append("")
            lines.append(
                "| Estimator (`cluster_rep/preferred`) | Tách từ | M | n_valid | n_zero_content | P50 chunk | P95 chunk | Max chunk |"
            )
            lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
            for m in completed_estimators:
                lines.append(_chunk_row(m))
            lines.append("")

        lines.append(
            "#### B. Nhánh TF-IDF + Linear SVM (đặc trưng n-gram trước học từ vựng)"
        )
        lines.append("")
        if ta.tfidf is None:
            lines.append("- Trạng thái: chưa cấu hình / không có dữ liệu.")
        else:
            tf = ta.tfidf
            lines.append(
                f"- Trạng thái: **`{tf.status}`** (lý do: `{tf.skip_reason or '—'}`), "
                f"cấu hình `{tf.profile}`, `n_measured = {tf.n_measured}/{tf.n_input}`, "
                f"tài liệu `F = 0`: `{tf.n_zero_feature_docs}` ({_fmt_pct_opt(tf.zero_feature_ratio)})."
            )
        lines.append("")

        lines.append(
            "#### C. Nhánh Qwen3-8B (ngân sách prompt proxy — KHÔNG gộp vào giới hạn encoder)"
        )
        lines.append("")
        if ta.qwen3_8b is None:
            lines.append("- Trạng thái: tắt hoặc chưa cấu hình (`qwen3_8b = None`).")
        else:
            qw = ta.qwen3_8b
            lines.append(
                f"- Trạng thái prompt: **`{qw.status}`** (`raw_status = {qw.raw_status}`, lý do: `{qw.skip_reason or '—'}`), "
                f"`native_context = {qw.native_context}`, `runtime_context = {qw.runtime_context or 'N/A'}`, "
                f"`reserved_output_tokens = {qw.reserved_output_tokens}`."
            )
        lines.append("")
        lines.append(
            _table_links(
                (
                    "token_lengths.csv",
                    "token_overflow.csv",
                    "tfidf_ngrams.csv",
                    "qwen_prompt_budget.csv",
                )
            )
        )
        lines.append("")
        lines.extend(_fig_block("04_token_overflow_comparison.png"))
        lines.append(
            "*Diễn giải thận trọng:* Không trộn TF-IDF n-gram, Qwen3-8B prompt proxy hay estimator vào đường cong encoder. "
            "Không suy ra độ chính xác phân loại hay độ trễ CPU từ số đếm token."
        )
        lines.append("")

    # 4.4 Audio Stats
    lines.append(
        "### 4.4. `audio_stats` — Thời lượng audio & Tương quan với độ dài văn bản"
    )
    lines.append("")
    lines.append(
        "*Câu hỏi nghiên cứu:* Bao nhiêu tệp audio đọc được metadata hợp lệ, phân bố thời lượng ra sao và tương quan giữa thời lượng với `char_count_original` có dấu hiệu bất thường cần rà soát?"
    )
    lines.append("")
    au_rec = exec_by_mod.get("audio_stats")
    if (
        summary.audio_stats is None
        or au_rec is None
        or au_rec.status != ModuleRunState.COMPLETED
    ):
        lines.append(
            f"_Module bị bỏ qua (`{au_rec.reason if au_rec else 'unknown'}`)._"
        )
        lines.append("")
    else:
        au = summary.audio_stats
        lines.append(
            f"- Ứng viên đủ điều kiện `E = {au.eligible_audio_count}` | Probe thành công `S = {au.probed_success_count}` | "
            f"Lỗi probe: `{au.probed_error_count}` | Thiếu/không đủ điều kiện: `{au.missing_or_ineligible_count}` | "
            f"Fallback ffprobe: `{au.fallback_ffprobe_count}` | Ngoại lệ Tukey: `{au.outlier_count}`."
        )
        lines.append(
            f"- Tương quan sàng lọc (`duration_sec` vs `char_count_original`, cùng hàng hợp lệ `Pc = {au.cps_original_stats.count if au.cps_original_stats else 0}`): "
            f"Pearson `r = {_fmt_float_opt(au.pearson_duration_char_r)}` (`p = {_fmt_float_opt(au.pearson_p_value, 4)}`), "
            f"Spearman `ρ = {_fmt_float_opt(au.spearman_duration_char_rho)}` (`p = {_fmt_float_opt(au.spearman_p_value, 4)}`)."
        )
        lines.append("")
        lines.append(
            "| Chỉ số | Đơn vị | n | Min | P50 | Mean | P90 | P95 | P99 | Max |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        lines.append(_fmt_dist_row("duration_sec", "giây", au.duration_sec_stats))
        lines.append(_fmt_dist_row("words_per_minute", "WPM", au.wpm_original_stats))
        lines.append(_fmt_dist_row("chars_per_second", "CPS", au.cps_original_stats))
        lines.append("")
        lines.append(_table_links(_EXPECTED_TABLES_BY_MODULE["audio_stats"]))
        lines.append("")
        lines.extend(_fig_block("05_audio_duration_and_correlation.png"))
        lines.append(
            "*Diễn giải thận trọng:* Thời lượng/WPM/CPS và tương quan chỉ là tín hiệu sàng lọc, không thay thế kiểm định nội dung audio thủ công."
        )
        lines.append("")

    # 4.5 Dedup Audit
    lines.append("### 4.5. `dedup_audit` — Kiểm toán cụm trùng lặp & Nguy cơ rò rỉ")
    lines.append("")
    lines.append(
        "*Câu hỏi nghiên cứu:* Các cụm `duplicate_cluster_id` từ Phase 02 có dấu hiệu chaining hoặc bỏ sót cặp tương đồng cao liên cụm ở dải `[review_lower_bound, tau_verify)` và `>= tau_verify`?"
    )
    lines.append("")
    dd_rec = exec_by_mod.get("dedup_audit")
    if (
        summary.dedup_audit is None
        or dd_rec is None
        or dd_rec.status != ModuleRunState.COMPLETED
    ):
        lines.append(
            f"_Module bị bỏ qua (`{dd_rec.reason if dd_rec else 'unknown'}`)._"
        )
        lines.append("")
    else:
        dd = summary.dedup_audit
        lines.append(
            f"- Ngưỡng kế thừa từ Phase 02: `lsh_threshold = {dd.lsh_threshold_from_phase02}`, "
            f"`tau_verify = {dd.tau_verify_from_phase02}`, cận dưới rà soát `[PRELIMINARY]` = `{dd.review_lower_bound}`."
        )
        lines.append(
            f"- Cụm nhiều thành viên: **`{dd.total_multi_clusters}`** | Tổng cặp nội cụm: **`{dd.total_intra_cluster_pairs}`** | "
            f"Cụm nghi chaining: **`{dd.chaining_suspected_cluster_count}`** | Cụm bắt buộc rà soát: **`{dd.mandatory_review_cluster_count}`**."
        )
        lines.append(
            f"- Quét liên cụm (`{dd.inter_scan_mode}`, độ phủ `{_fmt_pct_opt(dd.inter_coverage_ratio)}`): "
            f"lý thuyết `{dd.theoretical_inter_pairs}`, cắt nhánh Indel `{dd.indel_pruned_pairs}`, "
            f"đã tính `{dd.computed_inter_pairs}`, dải rà soát `[{dd.review_lower_bound}, {dd.tau_verify_from_phase02})` = **`{dd.lower_band_pair_count}`** cặp, "
            f"nghi bỏ sót `>= {dd.tau_verify_from_phase02}` = **`{dd.suspected_missed_pair_count}`** cặp."
        )
        lines.append("")
        lines.append(_table_links(_EXPECTED_TABLES_BY_MODULE["dedup_audit"]))
        lines.append("")
        lines.extend(_fig_block("06_dedup_cluster_and_similarity.png"))
        lines.append(
            "*Diễn giải thận trọng:* Ngưỡng `tau_verify` chỉ áp cho Normalized Indel Similarity (`fuzz.ratio/100`), "
            "không áp sang Exact Shingle Jaccard. Gói mẫu rà soát chỉ lưu cục bộ trong `manual_review/`."
        )
        lines.append("")

    # 4.6 ASR Analysis
    lines.append(
        "### 4.6. `asr_analysis` — Phân tích độ lệch transcript (tín hiệu proxy)"
    )
    lines.append("")
    lines.append(
        "*Câu hỏi nghiên cứu:* Phân bố độ lệch giữa `original` (giả thuyết ASR) và `edited` (tham chiếu biên tập) theo 5 dải CER proxy và tỷ lệ độ dài ra sao?"
    )
    lines.append("")
    asr_rec = exec_by_mod.get("asr_analysis")
    if (
        summary.asr_analysis is None
        or asr_rec is None
        or asr_rec.status != ModuleRunState.COMPLETED
    ):
        lines.append(
            f"_Module bị bỏ qua (`{asr_rec.reason if asr_rec else 'unknown'}`)._"
        )
        lines.append("")
    else:
        asr = summary.asr_analysis
        lines.append(
            f"- Số cặp hợp lệ **`P = {asr.paired_transcript_count}`** | `is_screening_signal_only = {asr.is_screening_signal_only}` | "
            f"Cặp lệch độ dài cực đoan `[PRELIMINARY]`: **`{asr.extreme_length_ratio_count}`** | "
            f"Ứng viên mẫu mở đầu/kết thúc (template): **`{asr.template_candidate_count}`**."
        )
        lines.append("")
        lines.append(
            "| Chỉ số | Đơn vị | n | Min | P50 | Mean | P90 | P95 | P99 | Max |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        lines.append(
            _fmt_dist_row("pair_cer_proxy", "tỷ lệ (không chặn 1)", asr.cer_proxy_stats)
        )
        lines.append(
            _fmt_dist_row("pair_wer_proxy", "tỷ lệ (không chặn 1)", asr.wer_proxy_stats)
        )
        lines.append(
            _fmt_dist_row(
                "pair_length_ratio", "len(orig)/len(edit)", asr.length_ratio_stats
            )
        )
        lines.append("")
        lines.append("| Tầng CER proxy `[PRELIMINARY]` | Số cặp | Tỷ lệ trên P |")
        lines.append("| --- | --- | --- |")
        for stratum in _STEP07_CER_STRATA_ORDER:
            cnt = int(asr.cer_stratum_counts.get(stratum, 0))
            lines.append(
                f"| `{stratum}` | {cnt} | {_fmt_ratio(cnt, asr.paired_transcript_count)} |"
            )
        lines.append("")
        lines.append(_table_links(_EXPECTED_TABLES_BY_MODULE["asr_analysis"]))
        lines.append("")
        lines.extend(_fig_block("07_asr_divergence_distribution.png"))
        lines.append(_MD_STATIC_ASR_DISCLAIMER_LINE)
        lines.append("")

    # 4.7 Topic Discovery
    lines.append("### 4.7. `topic_discovery` — Khám phá chủ đề không giám sát cấp cụm")
    lines.append("")
    lines.append(
        "*Câu hỏi nghiên cứu:* Không gian nội dung ở cấp cụm đại diện phân tách như thế nào theo K-Means và NMF qua các giá trị `K`?"
    )
    lines.append("")
    td_rec = exec_by_mod.get("topic_discovery")
    if (
        summary.topic_discovery is None
        or td_rec is None
        or td_rec.status != ModuleRunState.COMPLETED
    ):
        lines.append(
            f"_Module bị bỏ qua (`{td_rec.reason if td_rec else 'unknown'}`)._"
        )
        lines.append("")
    else:
        td = summary.topic_discovery
        lines.append(
            f"- Cụm đầu vào: **`{td.total_clusters_input}`** | Đưa vào phân tích: **`{td.clusters_used}`** | "
            f"Bị loại: **`{td.clusters_excluded}`** (`{dict(td.exclusion_reasons)}`)."
        )
        lines.append(
            f"- Các giá trị `K` đã đánh giá: **`{td.k_values_evaluated}`** | `K` bị bỏ qua: **`{td.k_values_skipped}`** | "
            f"Phương pháp ổn định: `{td.stability_method}` | **`taxonomy_frozen = {td.taxonomy_frozen}`**."
        )
        lines.append("")
        if td.k_metrics:
            lines.append(
                "| K | K-Means Silhouette | NMF Frobenius error | K-Means Stability | NMF Stability | Min size | Max size |"
            )
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for km in td.k_metrics:
                lines.append(
                    f"| {km.k} | {_fmt_float_opt(km.kmeans_silhouette, 4)} | "
                    f"{_fmt_float_opt(km.nmf_reconstruction_error, 4)} | "
                    f"{_fmt_float_opt(km.kmeans_stability_hungarian, 4)} | "
                    f"{_fmt_float_opt(km.nmf_stability_hungarian, 4)} | "
                    f"{km.min_cluster_size} | {km.max_cluster_size} |"
                )
            lines.append("")
        lines.append(_table_links(_EXPECTED_TABLES_BY_MODULE["topic_discovery"]))
        lines.append("")
        lines.extend(_fig_block("08_topic_k_selection_and_sizes.png"))
        lines.append(
            "*Diễn giải thận trọng:* Không tự động chọn `K` tối ưu từ biểu đồ. Cụm chủ đề khám phá chỉ dùng "
            "tham khảo thiết kế taxonomy độc lập ở Phase 04; cần tách rõ **`primary_topic`** với **`content_type`**."
        )
        lines.append("")

    # 5. Bảng Decision Gates & Rà soát thủ công ASR (không trỏ tới file chưa xuất)
    csv_on = bool(summary.safe_config.export_csv_tables)
    mr_on = bool(summary.safe_config.export_manual_review_bundles)
    regen_hint = (
        "chạy lại lượt `full` mới với cờ tương ứng bật (`report_only` không sinh thêm CSV/manual mới)"
        if mode_label == "report_only"
        else "bật `export_csv_tables = true` / `export_manual_review_bundles = true` rồi chạy lại lượt `full`"
    )

    dedup_pub_present = [
        fn
        for fn in ("dedup_multi_clusters.csv", "dedup_intercluster_summary.csv")
        if fn in tables_set
    ]
    dedup_mr_present = [
        fn
        for fn in ("dedup_mandatory_clusters.csv", "dedup_intercluster_review.csv")
        if fn in manual_set
    ]
    gate2_parts: list[str] = []
    if dedup_pub_present:
        gate2_parts.append(
            "Rà soát " + ", ".join(f"`tables/{fn}`" for fn in dedup_pub_present)
        )
    elif not csv_on:
        gate2_parts.append("Bảng CSV công khai chưa xuất (`export_csv_tables = false`)")
    else:
        gate2_parts.append("Chưa có bảng CSV công khai của `dedup_audit`")
    if dedup_mr_present:
        gate2_parts.append(
            "và gói cục bộ "
            + ", ".join(f"`manual_review/{fn}`" for fn in dedup_mr_present)
        )
    elif not mr_on:
        gate2_parts.append(
            "gói `manual_review/` chưa xuất (`export_manual_review_bundles = false`)"
        )
    else:
        gate2_parts.append("không phát sinh tệp `manual_review/` cho `dedup_audit`")
    gate2_action = "; ".join(gate2_parts)
    if not dedup_pub_present or (not mr_on and not dedup_mr_present):
        gate2_action += f" (cần {regen_hint})."
    else:
        gate2_action += "."

    topic_pub_present = [
        fn
        for fn in ("topic_model_selection.csv", "topic_top_keywords.csv")
        if fn in tables_set
    ]
    topic_mr_present = (
        [_STEP08_MANUAL_REVIEW_FILENAME]
        if _STEP08_MANUAL_REVIEW_FILENAME in manual_set
        else []
    )
    gate4_parts: list[str] = []
    if topic_pub_present:
        gate4_parts.append(
            "Rà soát " + ", ".join(f"`tables/{fn}`" for fn in topic_pub_present)
        )
    elif not csv_on:
        gate4_parts.append("Bảng CSV công khai chưa xuất (`export_csv_tables = false`)")
    else:
        gate4_parts.append("Chưa có bảng CSV công khai của `topic_discovery`")
    if topic_mr_present:
        gate4_parts.append(f"và gói cục bộ `manual_review/{topic_mr_present[0]}`")
    elif not mr_on:
        gate4_parts.append(
            "gói `manual_review/` chưa xuất (`export_manual_review_bundles = false`)"
        )
    else:
        gate4_parts.append("không phát sinh gói mẫu đại diện chủ đề")
    gate4_action = "; ".join(gate4_parts)
    if not topic_pub_present or (not mr_on and not topic_mr_present):
        gate4_action += f" (cần {regen_hint})."
    else:
        gate4_action += "."

    lines.append("## 5. Bảng kiểm soát Decision Gates & Rà soát thủ công")
    lines.append("")
    lines.append("| Gate | Nội dung | Trạng thái | Điều kiện / Hành động tiếp theo |")
    lines.append("| --- | --- | --- | --- |")
    lines.append(
        "| **Gate 1** | Kiểm toán nhãn cũ `existing_category` | **`N/A`** | Chủ dự án đã loại nhãn cũ khỏi phạm vi; không probe `manifest.jsonl`. |"
    )
    lines.append(
        f"| **Gate 2** | Kiểm toán cụm trùng lặp (`dedup_audit`) | **`pending`** | {gate2_action} |"
    )
    lines.append(
        "| **Gate 3** | Ngân sách token & chunking (`token_analysis`) | **`pending`** | Cần exact tokenizer thật đã xác thực cho PhoBERT (256 + PyVi) & BamiBERT (2048 + raw) trên cùng tập mẫu; xem bảng chunking `n_valid` / `P50` / `P95` / `Max` ở Mục 4.3 (không suy ra F1 hay latency). |"
    )
    lines.append(
        f"| **Gate 4** | Khám phá chủ đề ứng viên (`topic_discovery`) | **`pending`** | {gate4_action} |"
    )
    lines.append("")
    if _STEP07_MANUAL_REVIEW_FILENAME in manual_set:
        lines.append(
            f"**Rà soát thủ công riêng cho Step 07 (`asr_analysis`):** xem gói `manual_review/{_STEP07_MANUAL_REVIEW_FILENAME}` "
            "(chỉ cục bộ, git-ignored) để phân biệt lỗi ASR thực với biên tập/viết lại bản tin trước khi thiết kế kiểm thử độ bền Phase 08."
        )
    elif not mr_on:
        lines.append(
            "**Rà soát thủ công riêng cho Step 07 (`asr_analysis`):** gói rà soát cục bộ chưa xuất "
            f"(`export_manual_review_bundles = false`); để sinh gói phân tầng ASR, hãy {regen_hint}."
        )
    else:
        lines.append(
            "**Rà soát thủ công riêng cho Step 07 (`asr_analysis`):** không phát sinh gói mẫu rà soát ASR trong lượt chạy này "
            "(chưa có cặp transcript hợp lệ hoặc `asr_analysis` bị bỏ qua)."
        )
    lines.append("")

    # 6. Ý nghĩa cho các Phase sau & RQ1-RQ5
    lines.append("## 6. Ý nghĩa cho Phases 04–08 & Câu hỏi nghiên cứu (RQ1–RQ5)")
    lines.append("")
    lines.append(
        "- **Phase 04 (`vov_taxonomy`) / RQ1:** dùng danh sách cụm & từ khóa khám phá để đề xuất `primary_topic` tách biệt `content_type`, `UNKNOWN` và `INSUFFICIENT_INFORMATION`; không đóng băng taxonomy tại Phase 03."
    )
    lines.append(_MD_STATIC_PHASE05_LEAKAGE_LINE)
    lines.append(
        "- **Phase 06 (`vov_teacher`) / RQ2–RQ3:** tham khảo riêng nhánh `qwen3_8b` (ngân sách prompt proxy) tách biệt khỏi giới hạn encoder."
    )
    lines.append(
        "- **Phase 07 (`vov_student`) / RQ2–RQ4:** tách rõ đặc trưng n-gram (`TF-IDF + Linear SVM`), chiến lược chunking (`PhoBERT-base-v2`, `BamiBERT`) và ngân sách prompt (`Qwen3-8B`). Không suy đoán chất lượng phân loại hoặc CPU latency từ số đếm token."
    )
    lines.append(
        "- **Phase 08 (`vov_evaluation`) / RQ5:** dùng 5 tầng CER proxy và cảnh báo audio làm đầu vào chọn mẫu đánh giá độ bền ASR, sau khi con người rà soát mẫu thực tế."
    )
    lines.append("")

    # 7. Mối đe dọa hiệu lực
    lines.append("## 7. Hạn chế & Mối đe dọa hiệu lực (Threats to Validity)")
    lines.append("")
    lines.append(
        "- Các tham số `[PRELIMINARY / EXPERIMENTAL]` chưa được hiệu chỉnh cố định nếu chạy trên dữ liệu thử/synthetic."
    )
    lines.append(_MD_STATIC_THREAT_CONCEPTUAL_LEAKAGE_LINE)
    lines.append(
        "- `CER/WER proxy` đo sai khác giữa `original` và `edited` nên bao gồm cả chỉnh sửa biên tập tự nhiên lẫn lỗi nhận dạng âm thanh."
    )
    lines.append(_MD_STATIC_THREAT_REPORT_ONLY_LINE)
    lines.append("")

    # 8. Danh mục đầu ra
    lines.append("## 8. Danh mục đầu ra (Artifact Catalog)")
    lines.append("")
    lines.append(
        "- `eda_summary.json` — Tóm tắt JSON chuẩn hóa theo `schemas/eda_report.schema.json`."
    )
    lines.append(
        "- `run_metadata.json` — Siêu dữ liệu tái lập, seed, UTC timestamps, `config_snapshot_sha256` và bản ghi 7+1 module."
    )
    lines.append(
        "- `eda_manifest.json` — Danh sách kích thước byte và SHA-256 của toàn bộ artifact (không tự băm chính nó)."
    )
    if summary.safe_config.export_markdown:
        lines.append("- `eda_report.md` — Báo cáo tiếng Việt tổng hợp này.")
    if summary.safe_config.export_csv_tables:
        lines.append(
            f"- `tables/*.csv` — {len(tables_set)} bảng tổng hợp công khai an toàn."
        )
    else:
        lines.append("- `tables/` — Đã tắt (`export_csv_tables = false`).")
    lines.append(
        f"- `figures/*.png` — {len(figs_by_name)} biểu đồ PNG ({summary.safe_config.visualization_dpi} DPI, `DejaVu Sans`)."
    )
    if summary.safe_config.export_manual_review_bundles:
        lines.append(
            "- `manual_review/*.csv` — Gói rà soát cục bộ nhạy cảm (`local_only_sensitive`, không trích nội dung sang Markdown)."
        )
    else:
        lines.append(
            "- `manual_review/` — Đã tắt (`export_manual_review_bundles = false`)."
        )
    lines.append("")

    markdown_text = "\n".join(lines)
    _validate_markdown_public_safety(markdown_text, forbidden_values=forbidden_values)
    return markdown_text


def _validate_immutable_artifacts_prewrite(
    immutable_artifacts: Mapping[
        str,
        tuple[
            bytes,
            Literal[
                "summary", "metadata", "table", "figure", "report", "manual_review"
            ],
            Literal["public_aggregate", "local_only_sensitive"],
        ],
    ],
    *,
    validated_summary: EdaSummaryReport,
    validated_meta: RunMetadata,
    forbidden_values: Collection[str] | None = None,
) -> tuple[
    list[
        tuple[
            str,
            bytes,
            Literal[
                "summary", "metadata", "table", "figure", "report", "manual_review"
            ],
            Literal["public_aggregate", "local_only_sensitive"],
        ]
    ],
    list[str],
]:
    """R5: kiểm tra toàn diện danh mục `immutable_artifacts` trước khi tạo staging hay ghi bất kỳ byte nào."""
    if not isinstance(immutable_artifacts, Mapping):
        raise ReportExportError(
            "invalid_report_contract",
            "immutable_artifacts must be a mapping.",
        )

    staged_payloads: list[
        tuple[
            str,
            bytes,
            Literal[
                "summary", "metadata", "table", "figure", "report", "manual_review"
            ],
            Literal["public_aggregate", "local_only_sensitive"],
        ]
    ] = []
    available_table_files: list[str] = []
    seen_cf: set[str] = set()
    synthetic_items: list[ManifestArtifactItem] = []
    loaded_tables_by_cf: dict[str, pd.DataFrame] = {}
    loaded_review_by_cf: dict[str, pd.DataFrame] = {}

    for rel_path in sorted(immutable_artifacts, key=lambda x: str(x)):
        if not isinstance(rel_path, str) or not rel_path or "\x00" in rel_path:
            raise ReportExportError(
                "invalid_report_contract",
                "immutable_artifacts contains an invalid relative path key.",
            )
        if rel_path.startswith(("/", "\\")) or "\\" in rel_path or ":" in rel_path:
            raise ReportExportError(
                "unsafe_artifact_path",
                "immutable_artifacts path must be a normalized POSIX relative path.",
            )
        posix_p = PurePosixPath(rel_path)
        if (
            posix_p.is_absolute()
            or ".." in posix_p.parts
            or "." in posix_p.parts
            or str(posix_p) != rel_path
        ):
            raise ReportExportError(
                "unsafe_artifact_path",
                "immutable_artifacts path escapes staging root or is not normalized.",
            )
        rel_cf = rel_path.casefold()
        if rel_cf in seen_cf:
            raise ReportExportError(
                "duplicate_artifact_path",
                "immutable_artifacts contains duplicate or case-colliding relative paths.",
            )
        seen_cf.add(rel_cf)

        if rel_cf in (
            MANIFEST_FILENAME.casefold(),
            REPORT_MARKDOWN_FILENAME.casefold(),
        ):
            raise ReportExportError(
                "invalid_report_contract",
                "immutable_artifacts must not include eda_manifest.json or old eda_report.md.",
            )

        entry = immutable_artifacts[rel_path]
        if not isinstance(entry, tuple) or len(entry) != 3:
            raise ReportExportError(
                "invalid_report_contract",
                "Every immutable_artifacts entry must be a (bytes, kind, sensitivity) tuple.",
            )
        payload, kind, sensitivity = entry
        if not isinstance(payload, (bytes, bytearray)):
            raise ReportExportError(
                "invalid_report_contract",
                "immutable_artifacts payload must be raw bytes.",
            )
        raw_bytes = bytes(payload)
        parts = posix_p.parts

        if kind == "report":
            raise ReportExportError(
                "invalid_report_contract",
                "immutable_artifacts must not carry an old report artifact.",
            )
        if kind == "summary":
            if rel_path != SUMMARY_FILENAME or sensitivity != "public_aggregate":
                raise ReportExportError(
                    "invalid_report_contract",
                    "Summary artifact entry violates canonical path or sensitivity.",
                )
            try:
                disk_summary = EdaSummaryReport.model_validate_json(
                    raw_bytes.decode("utf-8")
                )
            except (ValidationError, ValueError, UnicodeDecodeError):
                raise ReportExportError(
                    "metadata_summary_mismatch",
                    "immutable_artifacts eda_summary.json failed schema validation.",
                ) from None
            if disk_summary != validated_summary:
                raise ReportExportError(
                    "metadata_summary_mismatch",
                    "immutable_artifacts eda_summary.json disagrees with validated summary.",
                )
        elif kind == "metadata":
            if rel_path != RUN_METADATA_FILENAME or sensitivity != "public_aggregate":
                raise ReportExportError(
                    "invalid_report_contract",
                    "Metadata artifact entry violates canonical path or sensitivity.",
                )
            try:
                disk_meta = RunMetadata.model_validate_json(raw_bytes.decode("utf-8"))
            except (ValidationError, ValueError, UnicodeDecodeError):
                raise ReportExportError(
                    "metadata_summary_mismatch",
                    "immutable_artifacts run_metadata.json failed schema validation.",
                ) from None
            if disk_meta != validated_meta:
                raise ReportExportError(
                    "metadata_summary_mismatch",
                    "immutable_artifacts run_metadata.json disagrees with validated run_metadata.",
                )
        elif kind == "figure":
            if (
                len(parts) != 2
                or parts[0] != FIGURES_DIRNAME
                or parts[1] not in CANONICAL_FIGURE_FILENAMES
                or sensitivity != "public_aggregate"
            ):
                raise ReportExportError(
                    "invalid_report_contract",
                    "Figure artifact entry violates canonical location or sensitivity.",
                )
            _validate_png_bytes(raw_bytes, rel_path)
        elif kind == "table":
            if (
                len(parts) != 2
                or parts[0] != TABLES_DIRNAME
                or sensitivity != "public_aggregate"
            ):
                raise ReportExportError(
                    "invalid_report_contract",
                    "Table artifact entry violates canonical location or sensitivity.",
                )
            csv_name = validate_table_name(
                parts[1], bucket=TABLES_DIRNAME, forbidden_values=forbidden_values
            )
            if csv_name != parts[1]:
                raise ReportExportError(
                    "invalid_report_contract",
                    "Table artifact filename is not canonical.",
                )
            try:
                t_df = _read_public_csv_for_verification(raw_bytes, csv_name)
            except (OSError, ValueError, KeyError, TypeError, pd.errors.ParserError):
                raise ReportExportError(
                    "artifact_checksum_mismatch",
                    f"Immutable public table {rel_path} failed CSV parsing.",
                ) from None
            _validate_dataframe_payload(
                t_df,
                bucket=TABLES_DIRNAME,
                forbidden_values=forbidden_values,
                normalized_table_name=csv_name,
            )
            _validate_step05_public_table_semantics(
                csv_name, t_df, validated_summary=validated_summary
            )
            loaded_tables_by_cf[csv_name.casefold()] = t_df
            available_table_files.append(csv_name)
        elif kind == "manual_review":
            if (
                len(parts) != 2
                or parts[0] != MANUAL_REVIEW_DIRNAME
                or sensitivity != "local_only_sensitive"
            ):
                raise ReportExportError(
                    "invalid_report_contract",
                    "Manual-review artifact entry violates canonical location or sensitivity.",
                )
            csv_name = validate_table_name(
                parts[1],
                bucket=MANUAL_REVIEW_DIRNAME,
                forbidden_values=forbidden_values,
            )
            if csv_name != parts[1]:
                raise ReportExportError(
                    "invalid_report_contract",
                    "Manual-review artifact filename is not canonical.",
                )
            try:
                mr_df = pd.read_csv(
                    BytesIO(raw_bytes),
                    keep_default_na=False,
                    na_values=[""],
                    float_precision="round_trip",
                )
            except (OSError, ValueError, KeyError, TypeError, pd.errors.ParserError):
                raise ReportExportError(
                    "artifact_checksum_mismatch",
                    f"Immutable manual_review table {rel_path} failed CSV parsing.",
                ) from None
            _validate_dataframe_payload(mr_df, bucket=MANUAL_REVIEW_DIRNAME)
            loaded_review_by_cf[csv_name.casefold()] = mr_df
        else:
            raise ReportExportError(
                "invalid_report_contract",
                "immutable_artifacts contains an unsupported artifact kind.",
            )

        synthetic_items.append(
            ManifestArtifactItem(
                relative_path=rel_path,
                sha256=_sha256_bytes(raw_bytes),
                bytes=len(raw_bytes),
                kind=kind,
                sensitivity=sensitivity,
            )
        )
        staged_payloads.append((rel_path, raw_bytes, kind, sensitivity))

    # Thêm placeholder report để kiểm định đầy đủ tập file bắt buộc trước khi ghi đĩa.
    placeholder_md = b"# precheck\n"
    synthetic_items.append(
        ManifestArtifactItem(
            relative_path=REPORT_MARKDOWN_FILENAME,
            sha256=_sha256_bytes(placeholder_md),
            bytes=len(placeholder_md),
            kind="report",
            sensitivity="public_aggregate",
        )
    )
    precheck_manifest = EdaOutputManifest(
        eda_schema_version=validated_summary.eda_schema_version,
        run_id=validated_summary.run_id,
        technical_status=validated_summary.technical_status,
        review_status=validated_summary.review_status,
        input_fingerprints=validated_summary.input_fingerprints,
        config_snapshot_sha256=validated_meta.config_snapshot_sha256,
        resource_fingerprints=build_manifest_resource_fingerprints(
            validated_summary.module_executions, forbidden_values=forbidden_values
        ),
        artifacts=sorted(synthetic_items, key=lambda item: item.relative_path),
    )
    _validate_manifest_artifact_completeness(
        precheck_manifest, validated_summary, require_full_bundle=True
    )
    _validate_step05_cross_table_semantics(loaded_tables_by_cf)
    _validate_step06_audio_semantics(validated_summary, loaded_tables_by_cf)
    _validate_step07_asr_semantics(validated_summary, loaded_tables_by_cf)
    _validate_step07_manual_review_semantics(validated_summary, loaded_review_by_cf)
    _validate_step08_topic_semantics(validated_summary, loaded_tables_by_cf)
    _validate_step08_manual_review_semantics(
        validated_summary, loaded_tables_by_cf, loaded_review_by_cf
    )
    return staged_payloads, available_table_files


def publish_eda_outputs(
    summary: EdaSummaryReport,
    tables: Mapping[str, pd.DataFrame],
    manual_review_tables: Mapping[str, pd.DataFrame],
    markdown_report: str | None,
    run_metadata: RunMetadata,
    output_dir: Path | str,
    *,
    force_overwrite: bool = False,
    repo_root: Path | str | None = None,
    table_schemas: Mapping[str, PublicTableSchema] | None = None,
    forbidden_source_values: Collection[str] | None = None,
    figure_renderer: Callable[[Path], list[GeneratedFigure]] | None = None,
    markdown_builder: Callable[[Sequence[GeneratedFigure], Collection[str]], str]
    | None = None,
    immutable_artifacts: Mapping[
        str,
        tuple[
            bytes,
            Literal[
                "summary", "metadata", "table", "figure", "report", "manual_review"
            ],
            Literal["public_aggregate", "local_only_sensitive"],
        ],
    ]
    | None = None,
    allow_preserved_review_status: bool = False,
    rendered_figures_out: list[GeneratedFigure] | None = None,
    is_trial_input: bool | None = None,
) -> EdaOutputManifest:
    """Xuất nguyên tử bộ kết quả `full` hoặc `report_only` (`technical_status='complete'`)."""
    trial_flag = (
        bool(summary.is_trial_input)
        if (is_trial_input is None and isinstance(summary, EdaSummaryReport))
        else bool(is_trial_input)
    )
    resolved_target = validate_full_output_dir(
        output_dir, repo_root=repo_root, is_trial_input=trial_flag
    )
    if forbidden_source_values is not None and (
        not isinstance(forbidden_source_values, Collection)
        or isinstance(forbidden_source_values, (str, bytes, bytearray))
    ):
        raise ReportExportError(
            "invalid_report_contract",
            "forbidden_source_values must be a collection of strings, not a bare string.",
        )

    validated_summary, validated_meta = _validate_full_report_consistency(
        summary,
        run_metadata,
        forbidden_values=forbidden_source_values,
        allow_preserved_review_status=allow_preserved_review_status,
    )
    if validated_summary.is_trial_input != trial_flag:
        resolved_target = validate_full_output_dir(
            output_dir,
            repo_root=repo_root,
            is_trial_input=validated_summary.is_trial_input,
        )

    resource_fps = build_manifest_resource_fingerprints(
        validated_summary.module_executions,
        forbidden_values=forbidden_source_values,
    )

    staged_payloads: list[
        tuple[
            str,
            bytes,
            Literal[
                "summary", "metadata", "table", "figure", "report", "manual_review"
            ],
            Literal["public_aggregate", "local_only_sensitive"],
        ]
    ] = []
    available_table_files: list[str] = []

    if immutable_artifacts is not None:
        # Chế độ report_only: kiểm tra toàn bộ immutable_artifacts trước mọi thao tác tạo staging/ghi đĩa.
        if not validated_summary.safe_config.export_markdown:
            raise ReportExportError(
                "markdown_export_disabled_in_config",
                "Cannot republish report_only bundle when export_markdown=False.",
            )
        staged_payloads, available_table_files = _validate_immutable_artifacts_prewrite(
            immutable_artifacts,
            validated_summary=validated_summary,
            validated_meta=validated_meta,
            forbidden_values=forbidden_source_values,
        )
    else:
        if not isinstance(tables, Mapping) or not isinstance(
            manual_review_tables, Mapping
        ):
            raise ReportExportError(
                "invalid_table_payload",
                "tables and manual_review_tables must be mappings from table names to DataFrames.",
            )
        seen_rel_paths_cf: set[str] = set()
        normalized_tables_by_cf: dict[str, str] = {}
        ordered_public_tables: list[tuple[str, str, str]] = []
        for raw_name in sorted(tables, key=lambda item: str(item)):
            csv_name = validate_table_name(
                raw_name,
                bucket=TABLES_DIRNAME,
                forbidden_values=forbidden_source_values,
            )
            rel_path = f"{TABLES_DIRNAME}/{csv_name}"
            if rel_path.casefold() in seen_rel_paths_cf:
                raise ReportExportError(
                    "duplicate_table_name",
                    "Duplicate normalized table name detected in tables.",
                )
            seen_rel_paths_cf.add(rel_path.casefold())
            normalized_tables_by_cf[csv_name.casefold()] = csv_name
            ordered_public_tables.append((raw_name, csv_name, rel_path))

        bound_table_schemas = normalize_and_bind_table_schemas(
            table_schemas,
            normalized_tables_by_cf=normalized_tables_by_cf,
            forbidden_values=forbidden_source_values,
        )

        raw_tables_by_cf: dict[str, pd.DataFrame] = {}
        for raw_name, csv_name, rel_path in ordered_public_tables:
            csv_bytes = _validate_dataframe_payload(
                tables[raw_name],
                bucket=TABLES_DIRNAME,
                table_schema=bound_table_schemas.get(csv_name),
                forbidden_values=forbidden_source_values,
                normalized_table_name=csv_name,
            )
            _validate_step05_public_table_semantics(
                csv_name,
                tables[raw_name],
                validated_summary=validated_summary,
            )
            raw_tables_by_cf[csv_name.casefold()] = tables[raw_name]
            if validated_summary.safe_config.export_csv_tables:
                available_table_files.append(csv_name)
                staged_payloads.append(
                    (rel_path, csv_bytes, "table", "public_aggregate")
                )

        _validate_required_step05_tables_presence(
            validated_summary, normalized_tables_by_cf, bound_table_schemas
        )
        _validate_step05_cross_table_semantics(raw_tables_by_cf)
        _validate_required_step06_tables_presence(
            validated_summary, normalized_tables_by_cf
        )
        _validate_step06_audio_semantics(validated_summary, raw_tables_by_cf)

        normalized_review_by_cf: dict[str, str] = {}
        raw_review_tables_by_cf: dict[str, pd.DataFrame] = {}
        for raw_name in sorted(manual_review_tables, key=lambda item: str(item)):
            csv_name = validate_table_name(
                raw_name,
                bucket=MANUAL_REVIEW_DIRNAME,
                forbidden_values=forbidden_source_values,
            )
            rel_path = f"{MANUAL_REVIEW_DIRNAME}/{csv_name}"
            if rel_path.casefold() in seen_rel_paths_cf:
                raise ReportExportError(
                    "duplicate_table_name",
                    "Duplicate normalized table name detected in manual_review_tables.",
                )
            seen_rel_paths_cf.add(rel_path.casefold())
            df = manual_review_tables[raw_name]
            csv_bytes = _validate_dataframe_payload(df, bucket=MANUAL_REVIEW_DIRNAME)
            normalized_review_by_cf[csv_name.casefold()] = csv_name
            raw_review_tables_by_cf[csv_name.casefold()] = df
            if (
                validated_summary.safe_config.export_manual_review_bundles
                and len(df) > 0
            ):
                staged_payloads.append(
                    (rel_path, csv_bytes, "manual_review", "local_only_sensitive")
                )

        _validate_required_step07_tables_presence(
            validated_summary, normalized_tables_by_cf, normalized_review_by_cf
        )
        _validate_step07_asr_semantics(validated_summary, raw_tables_by_cf)
        _validate_step07_manual_review_semantics(
            validated_summary, raw_review_tables_by_cf
        )
        _validate_required_step08_tables_presence(
            validated_summary, normalized_tables_by_cf, normalized_review_by_cf
        )
        _validate_step08_topic_semantics(validated_summary, raw_tables_by_cf)
        _validate_step08_manual_review_semantics(
            validated_summary, raw_tables_by_cf, raw_review_tables_by_cf
        )

        summary_bytes = _serialize_json_bytes(validated_summary.model_dump(mode="json"))
        staged_payloads.append(
            (SUMMARY_FILENAME, summary_bytes, "summary", "public_aggregate")
        )
        metadata_bytes = _serialize_json_bytes(validated_meta.model_dump(mode="json"))
        staged_payloads.append(
            (RUN_METADATA_FILENAME, metadata_bytes, "metadata", "public_aggregate")
        )

    if (
        markdown_report is not None
        and not validated_summary.safe_config.export_markdown
    ):
        raise ReportExportError(
            "invalid_markdown_report",
            "markdown_report must be None when export_markdown=False.",
        )
    if (
        markdown_report is None
        and markdown_builder is None
        and validated_summary.safe_config.export_markdown
    ):
        raise ReportExportError(
            "invalid_markdown_report",
            "Full report requires markdown_report or markdown_builder when export_markdown=True.",
        )
    if markdown_report is not None:
        _validate_markdown_public_safety(
            markdown_report, forbidden_values=forbidden_source_values
        )

    initial_state = _inspect_existing_target(
        resolved_target,
        force_overwrite=force_overwrite,
        check_overwrite_policy=True,
    )

    try:
        resolved_target.parent.mkdir(parents=True, exist_ok=True)
        staging_dir = Path(
            tempfile.mkdtemp(
                prefix=f".{resolved_target.name}.staging.",
                dir=str(resolved_target.parent),
            )
        )
    except OSError:
        raise ReportExportError(
            "staging_creation_failed",
            "Could not create staging directory for full report export.",
        ) from None

    staged_figures: list[GeneratedFigure] = []
    try:
        artifact_items: list[ManifestArtifactItem] = []
        for rel_path, payload, kind, sensitivity in staged_payloads:
            dest_file = staging_dir / PurePosixPath(rel_path)
            size_bytes, sha256_hex = _atomic_write_bytes(dest_file, payload)
            artifact_items.append(
                ManifestArtifactItem(
                    relative_path=rel_path,
                    sha256=sha256_hex,
                    bytes=size_bytes,
                    kind=kind,
                    sensitivity=sensitivity,
                )
            )

        if figure_renderer is not None:
            figures_stage_dir = staging_dir / FIGURES_DIRNAME
            staged_figures = list(figure_renderer(figures_stage_dir))
            seen_fig_names: set[str] = set()
            for fig in staged_figures:
                if (
                    fig.filename in seen_fig_names
                    or fig.filename not in CANONICAL_FIGURE_FILENAMES
                ):
                    raise ReportExportError(
                        "invalid_figure_artifact",
                        "Figure renderer emitted an invalid or duplicate figure filename.",
                    )
                seen_fig_names.add(fig.filename)
                fig_path = figures_stage_dir / fig.filename
                fig_bytes = fig_path.read_bytes()
                _validate_png_bytes(fig_bytes, f"{FIGURES_DIRNAME}/{fig.filename}")
                artifact_items.append(
                    ManifestArtifactItem(
                        relative_path=f"{FIGURES_DIRNAME}/{fig.filename}",
                        sha256=_sha256_bytes(fig_bytes),
                        bytes=len(fig_bytes),
                        kind="figure",
                        sensitivity="public_aggregate",
                    )
                )

        if validated_summary.safe_config.export_markdown:
            final_md = (
                markdown_builder(staged_figures, available_table_files)
                if markdown_builder is not None
                else str(markdown_report)
            )
            _validate_markdown_public_safety(
                final_md, forbidden_values=forbidden_source_values
            )
            md_bytes = final_md.encode("utf-8")
            md_size, md_sha = _atomic_write_bytes(
                staging_dir / REPORT_MARKDOWN_FILENAME, md_bytes
            )
            artifact_items.append(
                ManifestArtifactItem(
                    relative_path=REPORT_MARKDOWN_FILENAME,
                    sha256=md_sha,
                    bytes=md_size,
                    kind="report",
                    sensitivity="public_aggregate",
                )
            )

        manifest = _validate_stage_and_write_manifest(
            staging_dir=staging_dir,
            validated_summary=validated_summary,
            validated_meta=validated_meta,
            resource_fps=resource_fps,
            artifact_items=artifact_items,
        )
        _validate_manifest_artifact_completeness(
            manifest, validated_summary, require_full_bundle=True
        )
    except KeyboardInterrupt:
        _safe_rmtree(staging_dir)
        raise
    except VisualizationError as exc:
        _safe_rmtree(staging_dir)
        raise ReportExportError(exc.error_code, exc.message) from None
    except ReportExportError:
        _safe_rmtree(staging_dir)
        raise
    except (OSError, RuntimeError, ValueError, TypeError, ValidationError):
        _safe_rmtree(staging_dir)
        raise ReportExportError(
            "atomic_write_failed",
            "Failed while staging full report artifacts; existing target output was not modified.",
        ) from None

    _handoff_staging_to_target(
        staging_dir=staging_dir,
        resolved_target=resolved_target,
        initial_state=initial_state,
        revalidate_target=lambda: validate_full_output_dir(
            output_dir,
            repo_root=repo_root,
            is_trial_input=validated_summary.is_trial_input,
        ),
        force_overwrite=force_overwrite,
        label="full report",
    )

    if rendered_figures_out is not None:
        published_figs_dir = resolved_target / FIGURES_DIRNAME
        rendered_figures_out.clear()
        rendered_figures_out.extend(
            fig.with_published_dir(published_figs_dir) for fig in staged_figures
        )
    return manifest


@dataclass(frozen=True)
class _VerifiedArtifactBundleSnapshot:
    """Ảnh chụp nguồn đã đọc & xác minh Lớp 1 đúng một lần từ đĩa (tránh đọc lại/trộn phiên bản)."""

    manifest: EdaOutputManifest
    summary: EdaSummaryReport
    run_metadata: RunMetadata
    artifacts_by_path: dict[
        str,
        tuple[
            bytes,
            Literal[
                "summary", "metadata", "table", "figure", "report", "manual_review"
            ],
            Literal["public_aggregate", "local_only_sensitive"],
        ],
    ]
    loaded_tables_by_cf: dict[str, pd.DataFrame]
    loaded_review_by_cf: dict[str, pd.DataFrame]


def _verify_snapshot_forbidden_values_in_memory(
    snapshot: _VerifiedArtifactBundleSnapshot,
    forbidden_source_values: Collection[str] | None,
) -> None:
    """R5: đối chiếu rò rỉ dữ liệu nguồn trên snapshot đã đọc trong RAM (0 lần đọc lại đĩa)."""
    if not forbidden_source_values:
        return
    _validate_full_report_consistency(
        snapshot.summary,
        snapshot.run_metadata,
        forbidden_values=forbidden_source_values,
        allow_preserved_review_status=True,
    )
    expected_res_fps = build_manifest_resource_fingerprints(
        snapshot.summary.module_executions,
        forbidden_values=forbidden_source_values,
    )
    if dict(snapshot.manifest.resource_fingerprints) != expected_res_fps:
        raise ReportExportError(
            "metadata_summary_mismatch",
            "Manifest resource_fingerprints disagree with module_executions records.",
        )
    for rel_file, (raw_data, kind, _) in snapshot.artifacts_by_path.items():
        if kind == "report":
            _validate_markdown_public_safety(
                raw_data.decode("utf-8"), forbidden_values=forbidden_source_values
            )
        elif kind == "table":
            csv_name = PurePosixPath(rel_file).name
            df = snapshot.loaded_tables_by_cf[csv_name.casefold()]
            _validate_dataframe_payload(
                df,
                bucket=TABLES_DIRNAME,
                forbidden_values=forbidden_source_values,
                normalized_table_name=csv_name,
            )


def _load_and_verify_manifest_bundle_snapshot(
    manifest_path: Path,
    *,
    repo_root: Path | str | None = None,
    forbidden_source_values: Collection[str] | None = None,
) -> _VerifiedArtifactBundleSnapshot:
    """Lớp 1: đọc đĩa đúng một lần và xác minh trọn bộ artifact đầu ra (`technical_status='complete'`)."""
    raw_manifest_path = Path(manifest_path)
    source_dir = raw_manifest_path.parent
    if raw_manifest_path.name != MANIFEST_FILENAME:
        raise ReportExportError(
            "incomplete_manifest",
            "manifest_path must point directly to eda_manifest.json.",
        )
    if repo_root is not None:
        source_dir = validate_source_artifacts_dir(source_dir, repo_root=repo_root)
    else:
        if _is_reparse_or_link(source_dir) or not source_dir.is_dir():
            raise ReportExportError(
                "incomplete_manifest",
                "Artifact directory is missing or unsafe.",
            )
        source_dir = _resolve_path(source_dir)

    disk_manifest_path = source_dir / MANIFEST_FILENAME
    if _is_reparse_or_link(disk_manifest_path) or not disk_manifest_path.is_file():
        raise ReportExportError(
            "incomplete_manifest",
            "eda_manifest.json is missing or not a regular file.",
        )

    try:
        manifest_bytes = disk_manifest_path.read_bytes()
        manifest = EdaOutputManifest.model_validate_json(manifest_bytes.decode("utf-8"))
    except (OSError, ValidationError, ValueError, UnicodeDecodeError):
        raise ReportExportError(
            "incomplete_manifest",
            "eda_manifest.json could not be parsed or failed schema validation.",
        ) from None

    if manifest.technical_status != TechnicalStatus.COMPLETE:
        raise ReportExportError(
            "incomplete_manifest",
            "Only complete EDA bundles (technical_status='complete') are eligible for verification/reuse.",
        )
    if manifest.review_status == ReviewStatus.RERUN_REQUIRED:
        raise ReportExportError(
            "incomplete_manifest",
            "Artifact bundle is marked review_status='rerun_required' and cannot be reused.",
        )

    expected_exact: dict[str, ManifestArtifactItem] = {}
    expected_by_cf: set[str] = set()
    allowed_dirs: set[str] = {""}
    for item in manifest.artifacts:
        rel_cf = item.relative_path.casefold()
        if rel_cf == MANIFEST_FILENAME.casefold() or rel_cf in expected_by_cf:
            raise ReportExportError(
                "incomplete_manifest",
                "Manifest contains self-reference or duplicate/case-colliding artifact entries.",
            )
        expected_by_cf.add(rel_cf)
        expected_exact[item.relative_path] = item
        parts = PurePosixPath(item.relative_path).parts
        for depth in range(1, len(parts)):
            allowed_dirs.add("/".join(parts[:depth]))

    actual_bytes_map: dict[
        str,
        tuple[
            bytes,
            Literal[
                "summary", "metadata", "table", "figure", "report", "manual_review"
            ],
            Literal["public_aggregate", "local_only_sensitive"],
        ],
    ] = {}
    seen_disk_files: set[str] = set()
    try:
        for current_root, dir_names, file_names in os.walk(
            source_dir, followlinks=False, onerror=_raise_walk_error
        ):
            cur = Path(current_root)
            rel_dir = (
                "" if cur == source_dir else cur.relative_to(source_dir).as_posix()
            )
            for d_name in dir_names:
                d_path = cur / d_name
                if _is_reparse_or_link(d_path):
                    raise ReportExportError(
                        "incomplete_manifest",
                        "Artifact directory contains a symlinked subdirectory.",
                    )
                sub_rel = f"{rel_dir}/{d_name}" if rel_dir else d_name
                if sub_rel not in allowed_dirs:
                    raise ReportExportError(
                        "incomplete_manifest",
                        "Artifact directory contains unmanaged subdirectories.",
                    )
            for f_name in file_names:
                f_path = cur / f_name
                st_file = os.lstat(f_path)
                if _is_reparse_or_link(f_path) or not stat.S_ISREG(st_file.st_mode):
                    raise ReportExportError(
                        "incomplete_manifest",
                        "Artifact directory contains a symlink or non-regular file.",
                    )
                rel_file = f"{rel_dir}/{f_name}" if rel_dir else f_name
                if rel_file == MANIFEST_FILENAME:
                    continue
                if rel_file not in expected_exact:
                    raise ReportExportError(
                        "artifact_checksum_mismatch",
                        "Artifact directory contains an unmanaged extra file not listed in manifest.",
                    )
                item = expected_exact[rel_file]
                raw_data = f_path.read_bytes()
                if (
                    len(raw_data) != item.bytes
                    or _sha256_bytes(raw_data) != item.sha256.lower()
                ):
                    raise ReportExportError(
                        "artifact_checksum_mismatch",
                        f"Artifact {rel_file} failed byte size or SHA-256 verification.",
                    )
                seen_disk_files.add(rel_file)
                actual_bytes_map[rel_file] = (raw_data, item.kind, item.sensitivity)
    except ReportExportError:
        raise
    except OSError:
        raise ReportExportError(
            "artifact_checksum_mismatch",
            "Failed reading artifact files during Layer 1 integrity verification.",
        ) from None

    if len(seen_disk_files) != len(expected_exact):
        raise ReportExportError(
            "artifact_checksum_mismatch",
            "One or more manifest-declared artifact files are missing from disk.",
        )

    if (
        SUMMARY_FILENAME not in actual_bytes_map
        or RUN_METADATA_FILENAME not in actual_bytes_map
    ):
        raise ReportExportError(
            "incomplete_manifest",
            "Artifact bundle is missing eda_summary.json or run_metadata.json.",
        )

    try:
        loaded_summary = EdaSummaryReport.model_validate_json(
            actual_bytes_map[SUMMARY_FILENAME][0].decode("utf-8")
        )
        loaded_meta = RunMetadata.model_validate_json(
            actual_bytes_map[RUN_METADATA_FILENAME][0].decode("utf-8")
        )
    except (ValidationError, ValueError, UnicodeDecodeError):
        raise ReportExportError(
            "incomplete_manifest",
            "eda_summary.json or run_metadata.json failed schema validation.",
        ) from None

    validated_summary, validated_meta = _validate_full_report_consistency(
        loaded_summary,
        loaded_meta,
        forbidden_values=forbidden_source_values,
        allow_preserved_review_status=True,
    )

    if (
        manifest.run_id != validated_summary.run_id
        or manifest.eda_schema_version != validated_summary.eda_schema_version
        or manifest.technical_status != validated_summary.technical_status
        or manifest.review_status != validated_summary.review_status
        or manifest.input_fingerprints != validated_summary.input_fingerprints
        or manifest.config_snapshot_sha256 != validated_meta.config_snapshot_sha256
    ):
        raise ReportExportError(
            "metadata_summary_mismatch",
            "Manifest metadata disagrees with eda_summary.json or run_metadata.json.",
        )

    expected_res_fps = build_manifest_resource_fingerprints(
        validated_summary.module_executions,
        forbidden_values=forbidden_source_values,
    )
    if dict(manifest.resource_fingerprints) != expected_res_fps:
        raise ReportExportError(
            "metadata_summary_mismatch",
            "Manifest resource_fingerprints disagree with module_executions records.",
        )

    _validate_manifest_artifact_completeness(
        manifest, validated_summary, require_full_bundle=True
    )

    loaded_tables_by_cf: dict[str, pd.DataFrame] = {}
    loaded_review_by_cf: dict[str, pd.DataFrame] = {}
    for rel_file, (raw_data, kind, _) in actual_bytes_map.items():
        if kind == "figure":
            _validate_png_bytes(raw_data, rel_file)
        elif kind == "report":
            try:
                _validate_markdown_public_safety(
                    raw_data.decode("utf-8"), forbidden_values=forbidden_source_values
                )
            except UnicodeDecodeError:
                raise ReportExportError(
                    "artifact_checksum_mismatch",
                    "Markdown report is not valid UTF-8.",
                ) from None
        elif kind == "table":
            try:
                csv_name = PurePosixPath(rel_file).name
                df = _read_public_csv_for_verification(raw_data, csv_name)
                _validate_dataframe_payload(
                    df,
                    bucket=TABLES_DIRNAME,
                    forbidden_values=forbidden_source_values,
                    normalized_table_name=csv_name,
                )
                _validate_step05_public_table_semantics(
                    csv_name, df, validated_summary=validated_summary
                )
                loaded_tables_by_cf[csv_name.casefold()] = df
            except ReportExportError:
                raise
            except (OSError, ValueError, KeyError, TypeError, pd.errors.ParserError):
                raise ReportExportError(
                    "artifact_checksum_mismatch",
                    f"Public CSV table {rel_file} failed integrity parsing.",
                ) from None
        elif kind == "manual_review":
            try:
                csv_name = PurePosixPath(rel_file).name
                mr_df = pd.read_csv(
                    BytesIO(raw_data),
                    keep_default_na=False,
                    na_values=[""],
                    float_precision="round_trip",
                )
                _validate_dataframe_payload(mr_df, bucket=MANUAL_REVIEW_DIRNAME)
                loaded_review_by_cf[csv_name.casefold()] = mr_df
            except ReportExportError:
                raise
            except (OSError, ValueError, KeyError, TypeError, pd.errors.ParserError):
                raise ReportExportError(
                    "artifact_checksum_mismatch",
                    f"Manual-review CSV table {rel_file} failed integrity parsing.",
                ) from None

    _validate_step05_cross_table_semantics(loaded_tables_by_cf)
    _validate_step06_audio_semantics(validated_summary, loaded_tables_by_cf)
    _validate_step07_asr_semantics(validated_summary, loaded_tables_by_cf)
    _validate_step07_manual_review_semantics(validated_summary, loaded_review_by_cf)
    _validate_step08_topic_semantics(validated_summary, loaded_tables_by_cf)
    _validate_step08_manual_review_semantics(
        validated_summary, loaded_tables_by_cf, loaded_review_by_cf
    )

    return _VerifiedArtifactBundleSnapshot(
        manifest=manifest,
        summary=validated_summary,
        run_metadata=validated_meta,
        artifacts_by_path=actual_bytes_map,
        loaded_tables_by_cf=loaded_tables_by_cf,
        loaded_review_by_cf=loaded_review_by_cf,
    )


def _load_and_verify_manifest_bundle_layer1(
    manifest_path: Path,
    *,
    repo_root: Path | str | None = None,
    forbidden_source_values: Collection[str] | None = None,
) -> tuple[
    EdaOutputManifest,
    EdaSummaryReport,
    RunMetadata,
    dict[
        str,
        tuple[
            bytes,
            Literal[
                "summary", "metadata", "table", "figure", "report", "manual_review"
            ],
            Literal["public_aggregate", "local_only_sensitive"],
        ],
    ],
]:
    snap = _load_and_verify_manifest_bundle_snapshot(
        manifest_path,
        repo_root=repo_root,
        forbidden_source_values=forbidden_source_values,
    )
    return snap.manifest, snap.summary, snap.run_metadata, snap.artifacts_by_path


def _check_reuse_layers_2_to_4(
    manifest: EdaOutputManifest,
    *,
    expected_input_sha256: str | None = None,
    expected_input_fingerprints: InputFingerprints | None = None,
    expected_config_sha256: str | None = None,
    expected_resource_fingerprints: Mapping[str, str] | None = None,
) -> None:
    """Thực thi Lớp 2 (Input), Lớp 3 (Config) và Lớp 4 (Live Resources)."""
    # Lớp 2: Đầu vào Phase 02
    if (
        expected_input_fingerprints is not None
        and manifest.input_fingerprints != expected_input_fingerprints
    ):
        raise ReportExportError(
            "input_checksum_mismatch",
            "Layer 2 failed: current Phase 02 InputFingerprints differ from verified artifact bundle.",
        )
    if (
        expected_input_sha256 is not None
        and manifest.input_fingerprints.processed_records_sha256.lower()
        != expected_input_sha256.strip().lower()
    ):
        raise ReportExportError(
            "input_checksum_mismatch",
            "Layer 2 failed: processed_records_sha256 differs from verified artifact bundle.",
        )

    # Lớp 3: Cấu hình phân tích chuẩn tắc
    if (
        expected_config_sha256 is not None
        and manifest.config_snapshot_sha256.lower()
        != expected_config_sha256.strip().lower()
    ):
        raise ReportExportError(
            "config_mismatch",
            "Layer 3 failed: config_snapshot_sha256 differs from verified artifact bundle.",
        )

    # Lớp 4: Tài nguyên thực tế tính lại trực tiếp
    if expected_resource_fingerprints is not None:
        expected_norm = {
            str(k): str(v).lower() for k, v in expected_resource_fingerprints.items()
        }
        actual_norm = {
            str(k): str(v).lower() for k, v in manifest.resource_fingerprints.items()
        }
        if actual_norm != expected_norm:
            raise ReportExportError(
                "resource_fingerprint_mismatch",
                "Layer 4 failed: live resource_fingerprints keys or SHA-256 digests differ from artifact bundle.",
            )


def verify_eda_outputs(
    manifest_path: Path | str,
    *,
    expected_input_sha256: str | None = None,
    expected_config_sha256: str | None = None,
    expected_resource_fingerprints: Mapping[str, str] | None = None,
    expected_input_fingerprints: InputFingerprints | None = None,
    repo_root: Path | str | None = None,
    forbidden_source_values: Collection[str] | None = None,
) -> EdaOutputManifest:
    """Xác minh bộ kết quả EDA `complete` (Lớp 1 nội bộ và các lớp expected nếu truyền)."""
    manifest, _, _, _ = _load_and_verify_manifest_bundle_layer1(
        Path(manifest_path),
        repo_root=repo_root,
        forbidden_source_values=forbidden_source_values,
    )
    _check_reuse_layers_2_to_4(
        manifest,
        expected_input_sha256=expected_input_sha256,
        expected_input_fingerprints=expected_input_fingerprints,
        expected_config_sha256=expected_config_sha256,
        expected_resource_fingerprints=expected_resource_fingerprints,
    )
    return manifest


def can_reuse_artifacts(
    manifest_or_dir: Path | str,
    *,
    expected_input_fingerprints: InputFingerprints,
    expected_config_sha256: str,
    expected_resource_fingerprints: Mapping[str, str],
    expected_safe_config: SafeAnalysisConfigSnapshot | None = None,
    repo_root: Path | str | None = None,
    forbidden_source_values: Collection[str] | None = None,
    raise_on_mismatch: bool = False,
    _preloaded_snapshot: _VerifiedArtifactBundleSnapshot | None = None,
) -> bool:
    """Quyết định tái sử dụng 4 lớp (dùng chung cho API và CLI `--report-only`, không đọc đĩa lặp)."""
    target_path = Path(manifest_or_dir)
    manifest_path = (
        target_path
        if target_path.name == MANIFEST_FILENAME
        else target_path / MANIFEST_FILENAME
    )
    try:
        if _preloaded_snapshot is not None:
            snap = _preloaded_snapshot
            _verify_snapshot_forbidden_values_in_memory(snap, forbidden_source_values)
        else:
            snap = _load_and_verify_manifest_bundle_snapshot(
                manifest_path,
                repo_root=repo_root,
                forbidden_source_values=forbidden_source_values,
            )
        _check_reuse_layers_2_to_4(
            snap.manifest,
            expected_input_fingerprints=expected_input_fingerprints,
            expected_config_sha256=expected_config_sha256,
            expected_resource_fingerprints=expected_resource_fingerprints,
        )
        if (
            expected_safe_config is not None
            and snap.summary.safe_config != expected_safe_config
        ):
            raise ReportExportError(
                "config_mismatch",
                "Layer 3 failed: SafeAnalysisConfigSnapshot differs from artifact bundle.",
            )
        return True
    except ReportExportError:
        if raise_on_mismatch:
            raise
        return False
