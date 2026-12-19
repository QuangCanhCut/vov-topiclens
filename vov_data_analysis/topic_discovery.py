"""Khám phá chủ đề không giám sát ở cấp đại diện cụm (Step 08 — `topic_discovery.py`).

Nhiệm vụ của module (phục vụ RQ1 và cung cấp bằng chứng định lượng/định tính cho Decision Gate 4):
- Chọn đúng **1 đại diện cho mỗi cụm trùng lặp (`duplicate_cluster_id`)** từ `LoadedCorpus` đã xác minh,
  tuân thủ tuyệt đối thứ tự usability và ngưỡng độ dài `min_char_length` của Step 04
  (`eligible_step04 == clusters_used + empty_after_template_removal`), không dùng `existing_category`
  và không tự động nạp ứng viên template chưa được con người phê duyệt từ Step 07.
- Làm sạch tiếng Việt nhất quán (Unicode `NFC`, tùy chọn tách từ `PyVi` nạp lười không tự fallback,
  lowercase giữ nguyên dấu tiếng Việt, cắt template bám chặt đầu/cuối theo ranh giới token ưu tiên cụm dài,
  loại stopword thử nghiệm tối thiểu + tài nguyên tùy chọn đã duyệt dưới `configs/*.txt` kèm băm SHA-256
  trên chính bytes đọc một lần).
- Xây dựng **một ma trận TF-IDF thưa (sparse CSR) duy nhất** dùng chung cho mọi giá trị `K`, cả hai thuật
  toán (`KMeans`, `NMF`) và mọi `stability_seeds`; tách bạch `zero_vector_count` sau lọc `min_df`/`max_df`
  để `n_fit = clusters_used - zero_vector_count`.
- Đánh giá K-Means (`n_init="auto"`, Euclidean Silhouette, từ khóa từ centroid dương, đại diện gần tâm nhất)
  và NMF (`init="nndsvda"`, `solver="cd"`, `beta_loss="frobenius"`, `shuffle=True`, `max_iter=500`,
  chuẩn Frobenius `reconstruction_err_`, từ khóa từ hàng `H`, thống kê kích thước và đại diện theo `W` argmax,
  tách riêng `unassigned_count` cho hàng `W` toàn `0` và bắt `ConvergenceWarning` thành mã cảnh báo an toàn).
- Tính độ ổn định chủ đề giữa mọi cặp seed không thứ tự `i < j` bằng ghép cặp tối ưu một-một Hungarian
  (`scipy.optimize.linear_sum_assignment`) trên ma trận Jaccard tập từ khóa; tuyệt đối không tự chốt số lớp
  hay đặt tên chủ đề (`taxonomy_frozen=False`).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import stat
import unicodedata
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
import pandas as pd

from vov_data_analysis.config import REPO_ROOT, AnalysisConfig
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.schemas import (
    TopicDiscoveryResult,
    TopicKMetrics,
    _is_within_directory,
    _same_resolved_path,
)
from vov_data_analysis.transcript_stats import is_variant_usable
from vov_data_preprocessing.schemas import (
    FileStateSummary,
    ProcessedRecord,
    SummaryReport,
    make_record_id,
)

if TYPE_CHECKING:
    import scipy.sparse

DEFAULT_TOPIC_STOPWORDS_VERSION = "vi_minimal_experimental_v1"

# Danh sách hư từ tiếng Việt tối thiểu mang tính thử nghiệm [EXPERIMENTAL / PRELIMINARY],
# chỉ gồm từ nối/giới từ/trợ từ chức năng thuần ngữ pháp, tuyệt đối không chứa từ mang nghĩa chủ đề.
DEFAULT_VIETNAMESE_STOPWORDS_V1: tuple[str, ...] = (
    "bởi",
    "các",
    "cho",
    "có",
    "còn",
    "của",
    "cũng",
    "đã",
    "đang",
    "để",
    "đến",
    "đó",
    "do",
    "được",
    "hay",
    "hoặc",
    "khi",
    "là",
    "lại",
    "mà",
    "một",
    "này",
    "nếu",
    "như",
    "nhưng",
    "những",
    "ra",
    "rất",
    "sẽ",
    "tại",
    "theo",
    "thì",
    "trên",
    "trong",
    "từ",
    "và",
    "vào",
    "về",
    "vì",
    "với",
)

DEFAULT_TOPIC_TEMPLATES_VERSION = "empty_default_v1"
DEFAULT_BROADCAST_TEMPLATES_V1: tuple[tuple[Literal["prefix", "suffix"], str], ...] = ()

# Trần cứng ký tự cho trích đoạn đại diện chủ đề trong manual_review/ để không xuất toàn văn transcript.
TOPIC_EXCERPT_MAX_CHARS_CAP = 400
TOPIC_EXCERPT_TOO_SHORT_INDICATOR = "[SHORT_TEXT_REDACTED]"
TOPIC_EXCERPT_MIN_SOURCE_CHARS = 4

TOPIC_MANUAL_REVIEW_TABLE_NAME = "topic_representatives"

CLUSTER_REPRESENTATIVES_INTERNAL_COLUMNS: tuple[str, ...] = (
    "duplicate_cluster_id",
    "record_id",
    "row_no",
    "selected_variant",
    "is_preferred_variant",
    "stripped_char_length",
    "raw_text",
    "cleaned_text",
)

TOPIC_MODEL_SELECTION_COLUMNS: tuple[str, ...] = (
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
)

TOPIC_TOP_KEYWORDS_COLUMNS: tuple[str, ...] = (
    "model",
    "k",
    "topic_no",
    "rank",
    "term_no",
    "weight",
)

TOPIC_REPRESENTATIVES_COLUMNS: tuple[str, ...] = (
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

TOPIC_EXCLUSION_REASON_KEYS: tuple[
    Literal[
        "no_usable_text",
        "below_min_char_length",
        "empty_after_template_removal",
    ],
    ...,
] = (
    "no_usable_text",
    "below_min_char_length",
    "empty_after_template_removal",
)

TOPIC_SELECTION_STATUSES: frozenset[str] = frozenset(
    {
        "completed",
        "completed_with_caution",
        "degenerate",
        "skipped",
    }
)

TOPIC_SELECTION_DIAGNOSTIC_CODES: frozenset[str] = frozenset(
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

ALLOWED_TOPIC_DISCOVERY_ERROR_CODES: frozenset[str] = frozenset(
    {
        "cluster_size_mismatch",
        "duplicate_record_identity",
        "empty_tfidf_matrix",
        "empty_tfidf_vocabulary",
        "hungarian_assignment_invalid",
        "infeasible_tfidf_df_bounds",
        "invalid_analysis_config",
        "invalid_audio_extraction_state",
        "invalid_collector_status",
        "invalid_corpus_container",
        "invalid_min_char_length",
        "invalid_model_output_state",
        "invalid_processed_record",
        "invalid_sampling_config",
        "invalid_text_preference",
        "invalid_topic_count_for_stability",
        "invalid_topic_discovery_config",
        "invalid_topic_resource_encoding",
        "invalid_topic_resource_file_type",
        "invalid_topic_resource_path",
        "invalid_topic_stopwords_format",
        "invalid_topic_templates_format",
        "mismatched_seed_topic_counts",
        "missing_pyvi_backend",
        "missing_topic_resource_file",
        "modality_presence_state_mismatch",
        "paired_transcripts_mismatch",
        "record_id_mismatch",
        "summary_dedup_mismatch",
        "summary_record_count_mismatch",
        "topic_internal_verification_failed",
        "unsafe_topic_resource_path",
    }
)

_COLLECTOR_STATUS_ALLOWED: frozenset[str] = frozenset(
    {"ok", "unavailable", "error", "missing"}
)
_DRIVE_LETTER_RE = re.compile(r"\A[A-Za-z]:")
_RAW_WORD_TOKEN_RE = re.compile(r"(?u)\b\w+\b")
_TFIDF_WORD_TOKEN_PAT = r"(?u)\b\w\w+\b"
_TFIDF_TOKEN_FULLMATCH_RE = re.compile(r"(?u)\w\w+")
_FORMULA_PREFIX_CHARS: frozenset[str] = frozenset({"=", "+", "-", "@"})
_WEIGHT_TIE_TOL = 1e-15
_ORDER_TOL = 1e-12
_FIT_VERIFY_REL_TOL = 1e-9
_FIT_VERIFY_ABS_TOL = 1e-12


class TopicDiscoveryError(ValueError):
    """Lỗi vi phạm hợp đồng dữ liệu, tài nguyên hoặc bất biến mô hình của Step 08."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(f"[{error_code}] {message}")


class TopicDiscoveryConfigError(TopicDiscoveryError):
    """Lỗi cấu hình, tài nguyên tùy chọn hoặc tham số TF-IDF/mô hình bất khả thi."""


@dataclass(frozen=True)
class ClusterSelectionStats:
    """Thống kê chọn đúng 1 văn bản đại diện cho mỗi `duplicate_cluster_id`."""

    representatives_df: pd.DataFrame = field(repr=False)
    total_clusters_input: int
    clusters_used: int
    clusters_excluded: int
    exclusion_reasons: dict[
        Literal[
            "no_usable_text",
            "below_min_char_length",
            "empty_after_template_removal",
        ],
        int,
    ]

    def __repr__(self) -> str:
        return (
            "ClusterSelectionStats("
            f"total_clusters_input={self.total_clusters_input}, "
            f"clusters_used={self.clusters_used}, "
            f"clusters_excluded={self.clusters_excluded}, "
            f"exclusion_reasons={dict(self.exclusion_reasons)})"
        )


@dataclass(frozen=True)
class TopicDiscoveryOutput:
    """Hợp đồng đầu ra hoàn chỉnh của `run_topic_discovery`."""

    result: TopicDiscoveryResult
    model_selection_df: pd.DataFrame = field(repr=False)
    top_keywords_df: pd.DataFrame = field(repr=False)
    manual_review_tables: dict[str, pd.DataFrame] = field(repr=False)
    resource_fingerprints: dict[str, str]
    warnings: tuple[str, ...] = ()
    _fit_evidence_digests: tuple[str, str, str] | None = field(
        default=None, repr=False, compare=False
    )

    def __repr__(self) -> str:
        manual_sizes = {
            name: len(df) for name, df in sorted(self.manual_review_tables.items())
        }
        return (
            "TopicDiscoveryOutput("
            f"total_clusters_input={self.result.total_clusters_input}, "
            f"clusters_used={self.result.clusters_used}, "
            f"k_values_evaluated={list(self.result.k_values_evaluated)}, "
            f"k_values_skipped={list(self.result.k_values_skipped)}, "
            f"selection_rows={len(self.model_selection_df)}, "
            f"top_keyword_rows={len(self.top_keywords_df)}, "
            f"manual_review_table_rows={manual_sizes}, "
            f"warnings={list(self.warnings)})"
        )


@dataclass(frozen=True)
class _KeywordEntry:
    """Một mục từ khóa dương hữu hạn gắn mã `term_no` nội bộ của lượt chạy."""

    rank: int
    term_no: int
    term: str = field(repr=False)
    weight: float


@dataclass(frozen=True)
class _RepresentativeEntry:
    """Một mẫu đại diện cụm được gán vào chủ đề ở lượt chạy chính (`config.seed`)."""

    sample_rank: int
    row_no: int
    variant: Literal["original", "edited"]
    distance_or_score: float
    excerpt: str = field(repr=False)


@dataclass(frozen=True)
class _PrimaryModelFitSummary:
    """Tóm tắt nghiệm lượt chính (`config.seed`) cho một cặp `(model, k)`."""

    status: Literal["completed", "completed_with_caution", "degenerate"]
    diagnostic_code: str | None
    metric_value: float | None
    topic_sizes: tuple[int, ...]
    unassigned_count: int
    keywords_by_topic: tuple[tuple[_KeywordEntry, ...], ...] = field(repr=False)
    representatives_by_topic: tuple[tuple[_RepresentativeEntry, ...], ...] = field(
        repr=False
    )
    valid_for_stability: bool


@dataclass(frozen=True)
class TopicResourceSnapshot:
    """Ảnh chụp bất biến tài nguyên làm sạch tiếng Việt, parse một lần từ chính bytes đã băm SHA-256."""

    use_vietnamese_word_segmentation: bool
    stopwords_by_first: Mapping[str, tuple[tuple[str, ...], ...]] = field(repr=False)
    prefix_templates: tuple[tuple[str, ...], ...] = field(repr=False)
    suffix_templates: tuple[tuple[str, ...], ...] = field(repr=False)
    tokenize_fn: Callable[[str], str] | None = field(repr=False)
    resource_fingerprints: Mapping[str, str]

    def __repr__(self) -> str:
        return (
            "TopicResourceSnapshot("
            f"use_vietnamese_word_segmentation={self.use_vietnamese_word_segmentation}, "
            f"fingerprint_keys={sorted(self.resource_fingerprints)})"
        )


_LoadedTopicResources = TopicResourceSnapshot


@dataclass(frozen=True)
class _TopicFitExpectedSelection:
    """Kỳ vọng độc lập cho một nhóm `(model, k)` suy trực tiếp từ nghiệm đã fit (không qua formatter)."""

    status: Literal["completed", "completed_with_caution", "degenerate", "skipped"]
    diagnostic_code: str | None
    metric_name: Literal["kmeans_silhouette", "nmf_frobenius_error"]
    metric_value: float | None
    stability_hungarian: float | None
    topic_sizes: tuple[int, ...] | None
    unassigned_count: int | None
    n_fit: int | None
    zero_vector_count: int | None


@dataclass(frozen=True)
class _ClusterRecordCandidate:
    """Ứng viên văn bản đã kiểm tra usability trên từng bản ghi trong một cụm."""

    record_id: str = field(repr=False)
    row_no: int
    selected_variant: Literal["original", "edited"]
    is_preferred: bool
    stripped_char_length: int
    raw_text: str = field(repr=False)


def _sha256_canonical_json(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _is_reparse_or_link(path: Path) -> bool:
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


def _get_sklearn_kmeans_class() -> Any:
    """Nạp lười `sklearn.cluster.KMeans` để tránh import nặng khi chỉ kiểm định cấu hình/CLI."""
    from sklearn.cluster import KMeans

    return KMeans


def _get_sklearn_nmf_class() -> Any:
    """Nạp lười `sklearn.decomposition.NMF` để tránh import nặng khi chỉ kiểm định cấu hình/CLI."""
    from sklearn.decomposition import NMF

    return NMF


def _load_pyvi_backend(
    pyvi_tokenizer: Callable[[str], str] | None = None,
) -> tuple[Callable[[str], str], str]:
    """Nạp lười `pyvi.ViTokenizer.tokenize` khi bật tách từ; cấm tự động fallback nếu thiếu."""
    if pyvi_tokenizer is not None:
        if not callable(pyvi_tokenizer):
            raise TopicDiscoveryConfigError(
                "invalid_topic_discovery_config",
                "Provided pyvi_tokenizer hook must be callable.",
            )
        return pyvi_tokenizer, "custom_callable"

    try:
        import pyvi
        from pyvi import ViTokenizer
    except ImportError:
        raise TopicDiscoveryConfigError(
            "missing_pyvi_backend",
            "Vietnamese word segmentation was enabled for topic_discovery, "
            "but optional package 'pyvi' is not installed.",
        ) from None

    tok_fn = getattr(ViTokenizer, "tokenize", None)
    if not callable(tok_fn):
        raise TopicDiscoveryConfigError(
            "missing_pyvi_backend",
            "Installed 'pyvi' module does not expose a callable ViTokenizer.tokenize.",
        )
    raw_ver = getattr(pyvi, "__version__", None)
    clean_ver = (
        str(raw_ver).strip()
        if isinstance(raw_ver, str) and raw_ver.strip()
        else "installed_unversioned"
    )
    return tok_fn, clean_ver


def effective_topic_excerpt_max_chars(max_manual_review_excerpt_chars: int) -> int:
    """Áp trần cứng `min(max_manual_review_excerpt_chars, 400)` cho trích đoạn đại diện chủ đề."""
    if (
        isinstance(max_manual_review_excerpt_chars, bool)
        or not isinstance(max_manual_review_excerpt_chars, int)
        or max_manual_review_excerpt_chars < 1
    ):
        raise TopicDiscoveryConfigError(
            "invalid_sampling_config",
            "max_manual_review_excerpt_chars must be a positive integer.",
        )
    return min(max_manual_review_excerpt_chars, TOPIC_EXCERPT_MAX_CHARS_CAP)


def _normalize_excerpt_source(text: str) -> str:
    """Chuẩn hóa NFC, loại bỏ ký tự điều khiển/định dạng (gồm BOM) và thu gọn khoảng trắng."""
    nfc = unicodedata.normalize("NFC", text)
    buf: list[str] = []
    for ch in nfc:
        if ch in ("\n", "\r", "\t"):
            buf.append(" ")
            continue
        if unicodedata.category(ch) in ("Cc", "Cf"):
            continue
        buf.append(ch)
    return " ".join("".join(buf).split())


def _short_excerpt_indicator(cap: int) -> str:
    """Trả về chỉ báo cố định không chứa nội dung khi văn bản quá ngắn để trích an toàn."""
    if cap >= len(TOPIC_EXCERPT_TOO_SHORT_INDICATOR):
        return TOPIC_EXCERPT_TOO_SHORT_INDICATOR
    if cap >= 5:
        return "[...]"
    return "..."[:cap]


def build_topic_representative_excerpt(
    text: str,
    *,
    max_manual_review_excerpt_chars: int = TOPIC_EXCERPT_MAX_CHARS_CAP,
) -> str:
    """Tạo trích đoạn bán phần an toàn cho Step 08: không xuất toàn văn kể cả bản tin ngắn, tôn trọng trần cứng 400."""
    cap = effective_topic_excerpt_max_chars(max_manual_review_excerpt_chars)
    if not isinstance(text, str):
        return _short_excerpt_indicator(cap)

    norm = _normalize_excerpt_source(text)
    if len(norm) < TOPIC_EXCERPT_MIN_SOURCE_CHARS:
        return _short_excerpt_indicator(cap)

    needs_guard = norm[0] in _FORMULA_PREFIX_CHARS
    guard = "'" if needs_guard else ""
    max_prefix_by_cap = cap - 3 - len(guard)
    max_prefix_by_ratio = (len(norm) * 3) // 4
    max_prefix = min(max_prefix_by_cap, max_prefix_by_ratio)
    if max_prefix < 1 or max_prefix >= len(norm):
        return _short_excerpt_indicator(cap)

    if norm[max_prefix] == " ":
        cut = max_prefix
    else:
        space_idx = norm.rfind(" ", 0, max_prefix)
        if space_idx >= max(1, max_prefix // 2):
            cut = space_idx
        else:
            cut = max_prefix

    prefix = norm[:cut].rstrip()
    if not prefix or len(prefix) >= len(norm) or len(prefix) > max_prefix:
        return _short_excerpt_indicator(cap)
    return f"{guard}{prefix}..."


def is_valid_tfidf_keyword(
    keyword: object,
    *,
    ngram_range: tuple[int, int],
) -> bool:
    """Kiểm tra từ khóa tuân thủ ngữ pháp token TF-IDF (`\\w\\w+`), `ngram_range`, NFC, không control hay công thức."""
    if not isinstance(keyword, str) or not keyword:
        return False
    if keyword != keyword.strip():
        return False
    if unicodedata.normalize("NFC", keyword) != keyword:
        return False
    if keyword[0] in _FORMULA_PREFIX_CHARS:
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
        if not _TFIDF_TOKEN_FULLMATCH_RE.fullmatch(tok):
            return False
        if unicodedata.normalize("NFC", tok.lower()) != tok:
            return False
    return True


def resolve_safe_topic_resource_file(
    resource_path: str | Path,
    *,
    repo_root: Path | str | None = None,
) -> Path:
    """Xác thực đường dẫn tệp tài nguyên `.txt` tương đối nằm gọn dưới `configs/` của `repo_root`."""
    if not isinstance(resource_path, (str, Path)):
        raise TopicDiscoveryConfigError(
            "unsafe_topic_resource_path",
            "Topic discovery resource path must be a relative path string under configs/.",
        )
    raw_str = str(resource_path)
    if (
        not raw_str
        or raw_str != raw_str.strip()
        or "\x00" in raw_str
        or "\r" in raw_str
        or "\n" in raw_str
    ):
        raise TopicDiscoveryConfigError(
            "unsafe_topic_resource_path",
            "Topic discovery resource path must be a clean relative path under configs/.",
        )

    raw_path = Path(raw_str)
    if (
        raw_path.is_absolute()
        or raw_str.startswith(("/", "\\", "//", "\\\\"))
        or _DRIVE_LETTER_RE.match(raw_str)
    ):
        raise TopicDiscoveryConfigError(
            "unsafe_topic_resource_path",
            "Topic discovery resource path must be relative to repository root under configs/.",
        )

    norm_posix = raw_str.replace("\\", "/")
    posix_parts = PurePosixPath(norm_posix).parts
    win_parts = PureWindowsPath(raw_str).parts
    if ".." in posix_parts or ".." in win_parts or "." in posix_parts:
        raise TopicDiscoveryConfigError(
            "unsafe_topic_resource_path",
            "Parent or dot traversal is forbidden in topic discovery resource paths.",
        )
    if len(posix_parts) < 2 or posix_parts[0] != "configs":
        raise TopicDiscoveryConfigError(
            "unsafe_topic_resource_path",
            "Topic discovery resource files must reside inside the repository configs/ directory.",
        )

    effective_root = (
        Path(repo_root).resolve(strict=False)
        if repo_root is not None
        else REPO_ROOT.resolve(strict=False)
    )
    expected_configs_root = effective_root / "configs"
    if _is_reparse_or_link(expected_configs_root):
        raise TopicDiscoveryConfigError(
            "unsafe_topic_resource_path",
            "Repository configs/ anchor must not be a symlink or junction.",
        )
    resolved_configs_root = expected_configs_root.resolve(strict=False)
    if not _is_within_directory(
        resolved_configs_root, effective_root
    ) or not _same_resolved_path(resolved_configs_root, expected_configs_root):
        raise TopicDiscoveryConfigError(
            "unsafe_topic_resource_path",
            "Repository configs/ anchor resolves outside expected repository root.",
        )

    current = effective_root
    for part in posix_parts[:-1]:
        current = current / part
        if _is_reparse_or_link(current):
            raise TopicDiscoveryConfigError(
                "unsafe_topic_resource_path",
                "Symlink or junction directory is forbidden in topic resource path.",
            )
        if current.exists():
            resolved_curr = current.resolve(strict=False)
            if not _is_within_directory(resolved_curr, effective_root):
                raise TopicDiscoveryConfigError(
                    "unsafe_topic_resource_path",
                    "Intermediate directory in topic resource path escapes repository root.",
                )

    candidate = effective_root.joinpath(*posix_parts)
    if _is_reparse_or_link(candidate):
        raise TopicDiscoveryConfigError(
            "unsafe_topic_resource_path",
            "Topic resource file must not be a symlink or junction.",
        )

    resolved_target = candidate.resolve(strict=False)
    if not _is_within_directory(
        resolved_target, expected_configs_root
    ) or _same_resolved_path(resolved_target, expected_configs_root):
        raise TopicDiscoveryConfigError(
            "unsafe_topic_resource_path",
            "Topic resource file resolves outside configs/ directory.",
        )

    if candidate.suffix.lower() != ".txt":
        raise TopicDiscoveryConfigError(
            "invalid_topic_resource_path",
            "Topic discovery resource files must use the '.txt' file extension.",
        )

    try:
        st_file = os.lstat(candidate)
    except FileNotFoundError:
        raise TopicDiscoveryConfigError(
            "missing_topic_resource_file",
            "Specified topic discovery resource file does not exist under configs/.",
        ) from None
    except OSError:
        raise TopicDiscoveryConfigError(
            "unsafe_topic_resource_path",
            "Specified topic discovery resource file could not be safely inspected.",
        ) from None

    if stat.S_ISLNK(st_file.st_mode) or not stat.S_ISREG(st_file.st_mode):
        raise TopicDiscoveryConfigError(
            "invalid_topic_resource_file_type",
            "Topic discovery resource path must point to a regular UTF-8 '.txt' file.",
        )

    return resolved_target


def _read_single_pass_utf8_resource(
    resource_path: str | Path,
    *,
    repo_root: Path | str | None = None,
) -> tuple[str, str]:
    """Đọc tệp tài nguyên đúng 1 lần, tính SHA-256 trên bytes gốc rồi giải mã UTF-8 nghiêm ngặt."""
    safe_path = resolve_safe_topic_resource_file(resource_path, repo_root=repo_root)
    try:
        raw_bytes = safe_path.read_bytes()
    except OSError:
        raise TopicDiscoveryConfigError(
            "missing_topic_resource_file",
            "Topic discovery resource file could not be read.",
        ) from None

    bytes_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    try:
        decoded = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise TopicDiscoveryConfigError(
            "invalid_topic_resource_encoding",
            "Topic discovery resource file must be encoded in valid UTF-8.",
        ) from None
    if "\x00" in decoded:
        raise TopicDiscoveryConfigError(
            "invalid_topic_resource_encoding",
            "Topic discovery resource file must not contain NUL bytes.",
        )
    return decoded, bytes_sha256


def _normalize_surface_text(
    text: str,
    *,
    tokenize_fn: Callable[[str], str] | None,
) -> str:
    """Chuẩn hóa NFC, loại ký tự điều khiển/định dạng, tùy chọn tách từ PyVi và lowercase giữ dấu."""
    nfc = unicodedata.normalize("NFC", text)
    buf: list[str] = []
    for ch in nfc:
        if ch in ("\n", "\r", "\t"):
            buf.append(" ")
            continue
        if unicodedata.category(ch) in ("Cc", "Cf"):
            continue
        buf.append(ch)
    collapsed = " ".join("".join(buf).split())
    if not collapsed:
        return ""
    if tokenize_fn is not None:
        collapsed = unicodedata.normalize("NFC", tokenize_fn(collapsed))
    return unicodedata.normalize("NFC", collapsed.lower())


def _tokenize_word_units(
    text: str,
    *,
    tokenize_fn: Callable[[str], str] | None,
) -> tuple[str, ...]:
    """Tách chuỗi thành dãy đơn vị từ NFC nhất quán cho cả văn bản, stopword và template."""
    norm = _normalize_surface_text(text, tokenize_fn=tokenize_fn)
    if not norm:
        return ()
    return tuple(_RAW_WORD_TOKEN_RE.findall(norm))


def load_topic_resources(
    *,
    use_vietnamese_word_segmentation: bool,
    stopwords_file: str | Path | None = None,
    templates_file: str | Path | None = None,
    repo_root: Path | str | None = None,
    pyvi_tokenizer: Callable[[str], str] | None = None,
) -> TopicResourceSnapshot:
    """Nạp stopword/template mặc định + tùy chọn và băm SHA-256 đơn nguồn trong một lượt đọc."""
    tokenize_fn: Callable[[str], str] | None = None
    backend_version: str | None = None
    if use_vietnamese_word_segmentation:
        tokenize_fn, backend_version = _load_pyvi_backend(pyvi_tokenizer)

    default_sw_sha = _sha256_canonical_json(
        {
            "version": DEFAULT_TOPIC_STOPWORDS_VERSION,
            "items": list(DEFAULT_VIETNAMESE_STOPWORDS_V1),
        }
    )
    default_tpl_sha = _sha256_canonical_json(
        {
            "version": DEFAULT_TOPIC_TEMPLATES_VERSION,
            "items": [list(item) for item in DEFAULT_BROADCAST_TEMPLATES_V1],
        }
    )

    stopword_tuples_set: set[tuple[str, ...]] = set()
    for item in DEFAULT_VIETNAMESE_STOPWORDS_V1:
        seq = _tokenize_word_units(item, tokenize_fn=tokenize_fn)
        if seq:
            stopword_tuples_set.add(seq)

    custom_sw_sha: str | None = None
    if stopwords_file is not None:
        sw_text, custom_sw_sha = _read_single_pass_utf8_resource(
            stopwords_file, repo_root=repo_root
        )
        sw_text = sw_text.removeprefix("\ufeff")
        for raw_line in sw_text.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if "\t" in raw_line:
                raise TopicDiscoveryConfigError(
                    "invalid_topic_stopwords_format",
                    "Stopwords file entries must contain one word or phrase per line without tabs.",
                )
            seq = _tokenize_word_units(stripped, tokenize_fn=tokenize_fn)
            if not seq:
                raise TopicDiscoveryConfigError(
                    "invalid_topic_stopwords_format",
                    "Stopwords file contains an entry without valid word tokens.",
                )
            stopword_tuples_set.add(seq)

    prefix_set: set[tuple[str, ...]] = set()
    suffix_set: set[tuple[str, ...]] = set()
    for edge, phrase in DEFAULT_BROADCAST_TEMPLATES_V1:
        seq = _tokenize_word_units(phrase, tokenize_fn=tokenize_fn)
        if seq:
            if edge == "prefix":
                prefix_set.add(seq)
            else:
                suffix_set.add(seq)

    custom_tpl_sha: str | None = None
    if templates_file is not None:
        tpl_text, custom_tpl_sha = _read_single_pass_utf8_resource(
            templates_file, repo_root=repo_root
        )
        tpl_text = tpl_text.removeprefix("\ufeff")
        for raw_line in tpl_text.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            parts = raw_line.split("\t")
            if len(parts) != 2:
                raise TopicDiscoveryConfigError(
                    "invalid_topic_templates_format",
                    "Templates file entries must be tab-separated 'prefix\\t<phrase>' or 'suffix\\t<phrase>'.",
                )
            edge_raw = parts[0].strip().lower()
            phrase_raw = parts[1].strip()
            if edge_raw not in ("prefix", "suffix") or not phrase_raw:
                raise TopicDiscoveryConfigError(
                    "invalid_topic_templates_format",
                    "Template edge must be 'prefix' or 'suffix' followed by a non-empty phrase.",
                )
            seq = _tokenize_word_units(phrase_raw, tokenize_fn=tokenize_fn)
            if not seq:
                raise TopicDiscoveryConfigError(
                    "invalid_topic_templates_format",
                    "Template phrase must contain at least one valid word token.",
                )
            if edge_raw == "prefix":
                prefix_set.add(seq)
            else:
                suffix_set.add(seq)

    sorted_sw = sorted(stopword_tuples_set)
    sw_by_first_lists: dict[str, list[tuple[str, ...]]] = {}
    for seq in sorted_sw:
        sw_by_first_lists.setdefault(seq[0], []).append(seq)
    sw_by_first: dict[str, tuple[tuple[str, ...], ...]] = {
        first_tok: tuple(sorted(seqs, key=lambda s: (-len(s), s)))
        for first_tok, seqs in sw_by_first_lists.items()
    }

    sorted_prefixes = tuple(sorted(prefix_set, key=lambda s: (-len(s), s)))
    sorted_suffixes = tuple(sorted(suffix_set, key=lambda s: (-len(s), s)))

    effective_sw_sha = _sha256_canonical_json(
        {
            "default_version": DEFAULT_TOPIC_STOPWORDS_VERSION,
            "segmentation_enabled": bool(use_vietnamese_word_segmentation),
            "custom_file_sha256": custom_sw_sha,
            "token_sequences": [list(seq) for seq in sorted_sw],
        }
    )
    effective_tpl_sha = _sha256_canonical_json(
        {
            "default_version": DEFAULT_TOPIC_TEMPLATES_VERSION,
            "segmentation_enabled": bool(use_vietnamese_word_segmentation),
            "custom_file_sha256": custom_tpl_sha,
            "prefix_sequences": [list(seq) for seq in sorted(prefix_set)],
            "suffix_sequences": [list(seq) for seq in sorted(suffix_set)],
        }
    )
    seg_backend_sha = _sha256_canonical_json(
        {
            "mode": "pyvi" if use_vietnamese_word_segmentation else "whitespace",
            "backend_version": backend_version,
        }
    )

    fps: dict[str, str] = {
        "default_stopwords_sha256": default_sw_sha,
        "default_templates_sha256": default_tpl_sha,
        "effective_stopwords_sha256": effective_sw_sha,
        "effective_templates_sha256": effective_tpl_sha,
        "segmentation_backend_sha256": seg_backend_sha,
    }
    if custom_sw_sha is not None:
        fps["custom_stopwords_file_sha256"] = custom_sw_sha
    if custom_tpl_sha is not None:
        fps["custom_templates_file_sha256"] = custom_tpl_sha

    return TopicResourceSnapshot(
        use_vietnamese_word_segmentation=bool(use_vietnamese_word_segmentation),
        stopwords_by_first=MappingProxyType(sw_by_first),
        prefix_templates=sorted_prefixes,
        suffix_templates=sorted_suffixes,
        tokenize_fn=tokenize_fn,
        resource_fingerprints=MappingProxyType(fps),
    )


_load_topic_resources = load_topic_resources


def _resolve_or_load_resources(
    *,
    use_vietnamese_word_segmentation: bool,
    stopwords_file: str | Path | None = None,
    templates_file: str | Path | None = None,
    repo_root: Path | str | None = None,
    pyvi_tokenizer: Callable[[str], str] | None = None,
    resources: TopicResourceSnapshot | None = None,
) -> TopicResourceSnapshot:
    """Dùng lại snapshot tài nguyên bất biến trong cùng 1 lượt chạy hoặc đọc mới từ đĩa khi không truyền."""
    if resources is not None:
        if not isinstance(resources, TopicResourceSnapshot):
            raise TopicDiscoveryConfigError(
                "invalid_topic_discovery_config",
                "resources must be a TopicResourceSnapshot produced by load_topic_resources.",
            )
        if resources.use_vietnamese_word_segmentation != bool(
            use_vietnamese_word_segmentation
        ):
            raise TopicDiscoveryConfigError(
                "invalid_topic_discovery_config",
                "Provided TopicResourceSnapshot disagrees with use_vietnamese_word_segmentation.",
            )
        return resources
    return load_topic_resources(
        use_vietnamese_word_segmentation=use_vietnamese_word_segmentation,
        stopwords_file=stopwords_file,
        templates_file=templates_file,
        repo_root=repo_root,
        pyvi_tokenizer=pyvi_tokenizer,
    )


def compute_topic_resource_fingerprints(
    config: AnalysisConfig,
    *,
    stopwords_file: str | Path | None = None,
    templates_file: str | Path | None = None,
    repo_root: Path | str | None = None,
    pyvi_tokenizer: Callable[[str], str] | None = None,
    resources: TopicResourceSnapshot | None = None,
) -> dict[str, str]:
    """Tính bộ dấu vân tay SHA-256 chuẩn tắc cho tài nguyên Step 08 (hỗ trợ tái sử dụng ở Step 09)."""
    if not isinstance(config, AnalysisConfig):
        raise TopicDiscoveryConfigError(
            "invalid_analysis_config",
            "config must be a validated AnalysisConfig instance.",
        )
    loaded = _resolve_or_load_resources(
        use_vietnamese_word_segmentation=config.topic_discovery.use_vietnamese_word_segmentation,
        stopwords_file=stopwords_file,
        templates_file=templates_file,
        repo_root=repo_root,
        pyvi_tokenizer=pyvi_tokenizer,
        resources=resources,
    )
    return dict(loaded.resource_fingerprints)


def _clean_text_with_resources(
    text: str,
    *,
    resources: _LoadedTopicResources,
) -> str:
    """Làm sạch một văn bản theo đúng ranh giới token: cắt template đầu/cuối, loại stopword cụm dài, lọc độ dài >= 2."""
    tokens = _tokenize_word_units(text, tokenize_fn=resources.tokenize_fn)
    if not tokens:
        return ""

    start_idx = 0
    end_idx = len(tokens)

    for pref in resources.prefix_templates:
        plen = len(pref)
        if (
            plen <= (end_idx - start_idx)
            and tokens[start_idx : start_idx + plen] == pref
        ):
            start_idx += plen
            break

    for suff in resources.suffix_templates:
        slen = len(suff)
        if slen <= (end_idx - start_idx) and tokens[end_idx - slen : end_idx] == suff:
            end_idx -= slen
            break

    if start_idx >= end_idx:
        return ""

    kept: list[str] = []
    pos = start_idx
    sw_map = resources.stopwords_by_first
    while pos < end_idx:
        tok = tokens[pos]
        candidates = sw_map.get(tok)
        matched_len = 0
        if candidates is not None:
            rem = end_idx - pos
            for seq in candidates:
                slen = len(seq)
                if slen <= rem and tokens[pos : pos + slen] == seq:
                    matched_len = slen
                    break
        if matched_len > 0:
            pos += matched_len
        else:
            if len(tok) >= 2:
                kept.append(tok)
            pos += 1

    return " ".join(kept)


def _validate_corpus_records(
    corpus: LoadedCorpus,
) -> tuple[tuple[ProcessedRecord, ...], SummaryReport]:
    """Kiểm định container `corpus`, tính toàn vẹn bản ghi và thống kê cụm Phase 02."""
    if isinstance(corpus, LoadedCorpus):
        raw_records: Any = corpus.records
        summary_report: Any = corpus.summary_report
    elif hasattr(corpus, "records") and hasattr(corpus, "summary_report"):
        raw_records = corpus.records
        summary_report = corpus.summary_report
    else:
        raise TopicDiscoveryError(
            "invalid_corpus_container",
            "corpus must provide records and summary_report.",
        )

    if not isinstance(summary_report, SummaryReport):
        raise TopicDiscoveryError(
            "invalid_corpus_container",
            "corpus.summary_report must be a validated SummaryReport instance.",
        )
    if not isinstance(raw_records, Sequence) or isinstance(
        raw_records, (str, bytes, bytearray)
    ):
        raise TopicDiscoveryError(
            "invalid_corpus_container",
            "corpus.records must be a sequence of ProcessedRecord instances.",
        )

    records_list: list[ProcessedRecord] = []
    for item in raw_records:
        if not isinstance(item, ProcessedRecord):
            raise TopicDiscoveryError(
                "invalid_processed_record",
                "Every element in corpus.records must be a ProcessedRecord instance.",
            )
        records_list.append(item)

    if len(records_list) != summary_report.total_records:
        raise TopicDiscoveryError(
            "summary_record_count_mismatch",
            "Record count in corpus.records disagrees with SummaryReport.total_records.",
        )

    skip_sha256_allowed = bool(
        summary_report.is_trial_run and summary_report.safe_config.skip_sha256
    )
    seen_record_ids: set[str] = set()
    seen_local_keys: set[str] = set()
    cluster_members: dict[str, list[ProcessedRecord]] = {}

    for rec in records_list:
        if rec.record_id in seen_record_ids or rec.local_key in seen_local_keys:
            raise TopicDiscoveryError(
                "duplicate_record_identity",
                "Duplicate record_id or local_key detected in corpus.",
            )
        seen_record_ids.add(rec.record_id)
        seen_local_keys.add(rec.local_key)

        if rec.record_id != make_record_id(rec.local_key):
            raise TopicDiscoveryError(
                "record_id_mismatch",
                "Record ID does not match expected 'rec_<local_key>' format.",
            )
        if (
            rec.has_original_docx != rec.original_state.file_exists
            or rec.has_edited_docx != rec.edited_state.file_exists
            or rec.has_audio != rec.audio_state.file_exists
        ):
            raise TopicDiscoveryError(
                "modality_presence_state_mismatch",
                "has_* flags must match corresponding *.file_exists states.",
            )
        if rec.audio_state.extraction_succeeded is not None:
            raise TopicDiscoveryError(
                "invalid_audio_extraction_state",
                "audio_state.extraction_succeeded must be None.",
            )
        for st in (
            rec.original_state,
            rec.edited_state,
            rec.audio_state,
        ):
            if not isinstance(st, FileStateSummary) or (
                st.collector_status not in _COLLECTOR_STATUS_ALLOWED
            ):
                raise TopicDiscoveryError(
                    "invalid_collector_status",
                    "Unsupported collector_status encountered in file state summary.",
                )

        orig_ok = is_variant_usable(
            rec.has_original_docx,
            rec.original_state,
            rec.original_text,
            skip_sha256_allowed=skip_sha256_allowed,
        )
        edit_ok = is_variant_usable(
            rec.has_edited_docx,
            rec.edited_state,
            rec.edited_text,
            skip_sha256_allowed=skip_sha256_allowed,
        )
        if rec.has_paired_transcripts != (orig_ok and edit_ok):
            raise TopicDiscoveryError(
                "paired_transcripts_mismatch",
                "has_paired_transcripts disagrees with record-level both_usable state.",
            )
        cluster_members.setdefault(rec.duplicate_cluster_id, []).append(rec)

    if len(cluster_members) != summary_report.deduplication.total_clusters:
        raise TopicDiscoveryError(
            "summary_dedup_mismatch",
            "Distinct duplicate_cluster_id count disagrees with SummaryReport.deduplication.total_clusters.",
        )

    for members in cluster_members.values():
        actual_sz = len(members)
        for member in members:
            if member.duplicate_cluster_size != actual_sz:
                raise TopicDiscoveryError(
                    "cluster_size_mismatch",
                    "ProcessedRecord.duplicate_cluster_size disagrees with observed cluster membership.",
                )

    return tuple(records_list), summary_report


def _select_cluster_representatives_with_resources(
    records: Sequence[ProcessedRecord],
    summary_report: SummaryReport,
    *,
    text_preference: Literal["edited_first", "original_first"],
    min_char_length: int,
    resources: _LoadedTopicResources,
) -> ClusterSelectionStats:
    """Thực thi chọn đúng 1 đại diện cho mỗi cụm khớp quy ước usability và ngưỡng độ dài Step 04."""
    if text_preference not in ("edited_first", "original_first"):
        raise TopicDiscoveryConfigError(
            "invalid_text_preference",
            "text_preference must be 'edited_first' or 'original_first'.",
        )
    if (
        isinstance(min_char_length, bool)
        or not isinstance(min_char_length, int)
        or min_char_length < 1
    ):
        raise TopicDiscoveryConfigError(
            "invalid_min_char_length",
            "min_char_length must be a positive integer.",
        )

    skip_sha256_allowed = bool(
        summary_report.is_trial_run and summary_report.safe_config.skip_sha256
    )
    sorted_records = sorted(records, key=lambda rec: rec.record_id)

    clusters_all_records: dict[str, list[tuple[int, ProcessedRecord]]] = {}
    for row_no, rec in enumerate(sorted_records, start=1):
        clusters_all_records.setdefault(rec.duplicate_cluster_id, []).append(
            (row_no, rec)
        )

    reasons: dict[
        Literal[
            "no_usable_text",
            "below_min_char_length",
            "empty_after_template_removal",
        ],
        int,
    ] = {
        "no_usable_text": 0,
        "below_min_char_length": 0,
        "empty_after_template_removal": 0,
    }
    selected_rows: list[dict[str, Any]] = []

    for cluster_id in sorted(clusters_all_records):
        usable_candidates: list[_ClusterRecordCandidate] = []
        for row_no, rec in clusters_all_records[cluster_id]:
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

            chosen_variant: Literal["original", "edited"] | None = None
            chosen_text: str | None = None
            is_preferred = False

            if text_preference == "edited_first":
                if edited_usable and rec.edited_text is not None:
                    chosen_variant = "edited"
                    chosen_text = rec.edited_text
                    is_preferred = True
                elif orig_usable and rec.original_text is not None:
                    chosen_variant = "original"
                    chosen_text = rec.original_text
                    is_preferred = False
            else:
                if orig_usable and rec.original_text is not None:
                    chosen_variant = "original"
                    chosen_text = rec.original_text
                    is_preferred = True
                elif edited_usable and rec.edited_text is not None:
                    chosen_variant = "edited"
                    chosen_text = rec.edited_text
                    is_preferred = False

            if chosen_variant is not None and chosen_text is not None:
                usable_candidates.append(
                    _ClusterRecordCandidate(
                        record_id=rec.record_id,
                        row_no=row_no,
                        selected_variant=chosen_variant,
                        is_preferred=is_preferred,
                        stripped_char_length=len(chosen_text.strip()),
                        raw_text=chosen_text,
                    )
                )

        if not usable_candidates:
            reasons["no_usable_text"] += 1
            continue

        long_candidates = [
            cand
            for cand in usable_candidates
            if cand.stripped_char_length >= min_char_length
        ]
        if not long_candidates:
            reasons["below_min_char_length"] += 1
            continue

        non_empty_cleaned: list[tuple[_ClusterRecordCandidate, str]] = []
        for cand in long_candidates:
            cleaned = _clean_text_with_resources(cand.raw_text, resources=resources)
            if cleaned:
                non_empty_cleaned.append((cand, cleaned))

        if not non_empty_cleaned:
            reasons["empty_after_template_removal"] += 1
            continue

        non_empty_cleaned.sort(
            key=lambda pair: (
                0 if pair[0].is_preferred else 1,
                -pair[0].stripped_char_length,
                pair[0].record_id,
            )
        )
        winner_cand, winner_cleaned = non_empty_cleaned[0]
        selected_rows.append(
            {
                "duplicate_cluster_id": cluster_id,
                "record_id": winner_cand.record_id,
                "row_no": winner_cand.row_no,
                "selected_variant": winner_cand.selected_variant,
                "is_preferred_variant": winner_cand.is_preferred,
                "stripped_char_length": winner_cand.stripped_char_length,
                "raw_text": winner_cand.raw_text,
                "cleaned_text": winner_cleaned,
            }
        )

    total_clusters_input = len(clusters_all_records)
    clusters_used = len(selected_rows)
    clusters_excluded = sum(reasons.values())
    if total_clusters_input != clusters_used + clusters_excluded:
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "Cluster representative partition counts failed conservation check.",
        )

    reps_df = pd.DataFrame(
        selected_rows,
        columns=list(CLUSTER_REPRESENTATIVES_INTERNAL_COLUMNS),
    )
    return ClusterSelectionStats(
        representatives_df=reps_df,
        total_clusters_input=total_clusters_input,
        clusters_used=clusters_used,
        clusters_excluded=clusters_excluded,
        exclusion_reasons=reasons,
    )


def select_cluster_representatives(
    corpus: LoadedCorpus,
    *,
    text_preference: Literal["edited_first", "original_first"] = "edited_first",
    min_char_length: int = 50,
    use_vietnamese_word_segmentation: bool = False,
    stopwords_file: str | Path | None = None,
    templates_file: str | Path | None = None,
    repo_root: Path | str | None = None,
    pyvi_tokenizer: Callable[[str], str] | None = None,
    resources: TopicResourceSnapshot | None = None,
) -> ClusterSelectionStats:
    """Chọn tập 1 văn bản đại diện trên mỗi cụm trùng lặp theo giao diện chuẩn `architecture.md` §4.12."""
    records, summary_report = _validate_corpus_records(corpus)
    resolved_resources = _resolve_or_load_resources(
        use_vietnamese_word_segmentation=use_vietnamese_word_segmentation,
        stopwords_file=stopwords_file,
        templates_file=templates_file,
        repo_root=repo_root,
        pyvi_tokenizer=pyvi_tokenizer,
        resources=resources,
    )
    return _select_cluster_representatives_with_resources(
        records,
        summary_report,
        text_preference=text_preference,
        min_char_length=min_char_length,
        resources=resolved_resources,
    )


def compute_hungarian_topic_stability(
    seed_topics: Sequence[Sequence[set[str]]],
) -> float | None:
    """Tính độ ổn định chủ đề trung bình qua mọi cặp seed `i < j` bằng Hungarian `linear_sum_assignment`."""
    if not isinstance(seed_topics, Sequence) or isinstance(
        seed_topics, (str, bytes, bytearray)
    ):
        raise TopicDiscoveryError(
            "invalid_topic_discovery_config",
            "seed_topics must be a sequence of per-seed topic keyword sets.",
        )

    n_seeds = len(seed_topics)
    if n_seeds < 2:
        return None

    normalized_seeds: list[list[set[str]]] = []
    expected_k: int | None = None

    for seed_entry in seed_topics:
        if not isinstance(seed_entry, Sequence) or isinstance(
            seed_entry, (str, bytes, bytearray)
        ):
            raise TopicDiscoveryError(
                "invalid_topic_discovery_config",
                "Each seed entry in seed_topics must be a sequence of keyword sets.",
            )
        curr_k = len(seed_entry)
        if expected_k is None:
            expected_k = curr_k
            if expected_k < 2:
                raise TopicDiscoveryError(
                    "invalid_topic_count_for_stability",
                    "Hungarian topic stability requires at least K >= 2 topics per seed.",
                )
        elif curr_k != expected_k:
            raise TopicDiscoveryError(
                "mismatched_seed_topic_counts",
                "All seeds in seed_topics must have the exact same topic count K.",
            )

        topic_sets: list[set[str]] = []
        for kw_collection in seed_entry:
            if not isinstance(kw_collection, (set, frozenset)):
                raise TopicDiscoveryError(
                    "invalid_topic_discovery_config",
                    "Each topic entry in seed_topics must be a set of keyword strings.",
                )
            clean_set = {
                unicodedata.normalize("NFC", str(tok))
                for tok in kw_collection
                if isinstance(tok, str) and tok.strip()
            }
            if not clean_set:
                # Không coi hai tập từ khóa rỗng là giống nhau 1.0; nghiệm thiếu từ dương không đủ điều kiện.
                return None
            topic_sets.append(clean_set)
        normalized_seeds.append(topic_sets)

    assert expected_k is not None and expected_k >= 2
    from scipy.optimize import linear_sum_assignment

    pair_scores: list[float] = []
    for i, j in itertools.combinations(range(n_seeds), 2):
        topics_a = normalized_seeds[i]
        topics_b = normalized_seeds[j]
        j_matrix = np.zeros((expected_k, expected_k), dtype=np.float64)
        for a_idx, set_a in enumerate(topics_a):
            for b_idx, set_b in enumerate(topics_b):
                union_len = len(set_a | set_b)
                j_matrix[a_idx, b_idx] = (
                    float(len(set_a & set_b)) / float(union_len)
                    if union_len > 0
                    else 0.0
                )

        row_ind, col_ind = linear_sum_assignment(-j_matrix)
        rows_tuple = tuple(int(r) for r in row_ind)
        cols_tuple = tuple(int(c) for c in col_ind)
        if (
            len(rows_tuple) != expected_k
            or len(cols_tuple) != expected_k
            or set(rows_tuple) != set(range(expected_k))
            or set(cols_tuple) != set(range(expected_k))
        ):
            raise TopicDiscoveryError(
                "hungarian_assignment_invalid",
                "Hungarian linear_sum_assignment did not return a valid K-to-K bijection.",
            )

        matched_sum = float(np.sum(j_matrix[row_ind, col_ind]))
        pair_score = matched_sum / float(expected_k)
        if (
            not math.isfinite(pair_score)
            or pair_score < -1e-12
            or pair_score > 1.0 + 1e-12
        ):
            raise TopicDiscoveryError(
                "hungarian_assignment_invalid",
                "Computed Hungarian stability score fell outside [0.0, 1.0].",
            )
        pair_scores.append(min(1.0, max(0.0, pair_score)))

    if not pair_scores:
        return None
    mean_stability = float(sum(pair_scores)) / float(len(pair_scores))
    return min(1.0, max(0.0, mean_stability))


def _build_shared_tfidf_matrix(
    cleaned_texts: Sequence[str],
    config: AnalysisConfig,
) -> tuple[scipy.sparse.csr_matrix, tuple[str, ...]]:
    """Học một ma trận TF-IDF thưa (CSR) duy nhất cho toàn bộ thí nghiệm Step 08."""
    import scipy.sparse
    from sklearn.feature_extraction.text import TfidfVectorizer

    td_cfg = config.topic_discovery
    n_docs = len(cleaned_texts)
    max_doc_count = math.floor(float(td_cfg.tfidf_max_df) * float(n_docs))
    if max_doc_count < int(td_cfg.tfidf_min_df):
        raise TopicDiscoveryConfigError(
            "infeasible_tfidf_df_bounds",
            "Configured tfidf_min_df exceeds maximum document count allowed by tfidf_max_df.",
        )

    vectorizer = TfidfVectorizer(
        analyzer="word",
        lowercase=False,
        strip_accents=None,
        stop_words=None,
        token_pattern=_TFIDF_WORD_TOKEN_PAT,
        ngram_range=tuple(td_cfg.tfidf_ngram_range),
        min_df=int(td_cfg.tfidf_min_df),
        max_df=float(td_cfg.tfidf_max_df),
        max_features=int(td_cfg.tfidf_max_features),
        dtype=np.float64,
    )
    try:
        raw_matrix = vectorizer.fit_transform(cleaned_texts)
    except ValueError as exc:
        msg_cf = str(exc).casefold()
        if "max_df corresponds to < documents than min_df" in msg_cf:
            raise TopicDiscoveryConfigError(
                "infeasible_tfidf_df_bounds",
                "Configured tfidf_min_df and tfidf_max_df leave no feasible document frequency range.",
            ) from None
        if "empty vocabulary" in msg_cf or "after pruning, no terms remain" in msg_cf:
            raise TopicDiscoveryConfigError(
                "empty_tfidf_vocabulary",
                "No TF-IDF vocabulary terms survived configured preprocessing and document-frequency thresholds.",
            ) from None
        raise TopicDiscoveryConfigError(
            "invalid_topic_discovery_config",
            "TF-IDF vectorization failed due to infeasible topic_discovery configuration.",
        ) from None

    csr = scipy.sparse.csr_matrix(raw_matrix, dtype=np.float64)
    csr.sort_indices()
    feature_names = tuple(
        unicodedata.normalize("NFC", str(term))
        for term in vectorizer.get_feature_names_out().tolist()
    )
    if len(feature_names) == 0 or csr.shape[1] == 0:
        raise TopicDiscoveryConfigError(
            "empty_tfidf_vocabulary",
            "TF-IDF vectorizer produced an empty feature vocabulary.",
        )
    if not np.all(np.isfinite(csr.data)):
        raise TopicDiscoveryError(
            "invalid_model_output_state",
            "TF-IDF matrix contains non-finite numeric values.",
        )
    return csr, feature_names


def _extract_top_keywords_from_weights(
    weights: np.ndarray,
    *,
    vocab_terms: Sequence[str],
    term_to_no: Mapping[str, int],
    top_k: int,
) -> tuple[_KeywordEntry, ...]:
    """Rút tối đa `top_k` từ khóa có trọng số dương hữu hạn giảm dần, hòa theo từ NFC tăng dần."""
    arr = np.asarray(weights, dtype=np.float64)
    if arr.ndim != 1 or len(arr) != len(vocab_terms):
        raise TopicDiscoveryError(
            "invalid_model_output_state",
            "Topic keyword weight vector shape disagrees with TF-IDF vocabulary length.",
        )
    if not np.all(np.isfinite(arr)):
        raise TopicDiscoveryError(
            "invalid_model_output_state",
            "Topic keyword weight vector contains non-finite values.",
        )

    pos_indices = np.flatnonzero(arr > 0.0)
    if len(pos_indices) == 0:
        return ()

    candidates: list[tuple[str, float]] = [
        (vocab_terms[int(idx)], float(arr[int(idx)])) for idx in pos_indices
    ]
    # Sắp theo từ NFC tăng dần trước, sau đó sắp ổn định theo trọng số giảm dần (với làm tròn chịu nhiễu 0)
    candidates.sort(key=lambda item: item[0])
    candidates.sort(key=lambda item: -item[1])

    limit = min(int(top_k), len(candidates))
    entries: list[_KeywordEntry] = []
    for rank_idx, (term, w_val) in enumerate(candidates[:limit], start=1):
        entries.append(
            _KeywordEntry(
                rank=rank_idx,
                term_no=int(term_to_no[term]),
                term=term,
                weight=w_val,
            )
        )
    return tuple(entries)


def _count_distinct_csr_rows(x_fit: scipy.sparse.csr_matrix) -> int:
    """Đếm số vector hàng phân biệt trong ma trận thưa CSR mà không densify ma trận."""
    seen: set[tuple[bytes, bytes]] = set()
    indptr = x_fit.indptr
    indices = x_fit.indices
    data = x_fit.data
    for row_idx in range(x_fit.shape[0]):
        start = int(indptr[row_idx])
        end = int(indptr[row_idx + 1])
        row_idx_bytes = indices[start:end].tobytes()
        row_vals = np.where(data[start:end] == 0.0, 0.0, data[start:end])
        seen.add((row_idx_bytes, row_vals.tobytes()))
    return len(seen)


def _summarize_kmeans_primary_fit(
    *,
    x_fit: scipy.sparse.csr_matrix,
    labels: np.ndarray,
    centers: np.ndarray,
    n_distinct_vectors: int,
    vocab_terms: Sequence[str],
    fit_row_nos: Sequence[int],
    fit_variants: Sequence[Literal["original", "edited"]],
    fit_excerpts: Sequence[str],
    top_k_keywords: int,
    representatives_per_cluster: int,
) -> _PrimaryModelFitSummary:
    """Tổng hợp kích thước, Silhouette, từ khóa centroid và mẫu gần tâm nhất cho lượt K-Means chính."""
    n_fit, n_features = x_fit.shape
    lbl_arr = np.asarray(labels, dtype=np.int64)
    ctr_arr = np.asarray(centers, dtype=np.float64)
    k = ctr_arr.shape[0]

    if lbl_arr.shape != (n_fit,) or ctr_arr.shape != (k, n_features):
        raise TopicDiscoveryError(
            "invalid_model_output_state",
            "K-Means labels or cluster_centers_ dimensions disagree with X_fit.",
        )
    if not np.all(np.isfinite(ctr_arr)) or np.any((lbl_arr < 0) | (lbl_arr >= k)):
        raise TopicDiscoveryError(
            "invalid_model_output_state",
            "K-Means returned non-finite centroids or out-of-range cluster labels.",
        )

    term_to_no = {term: idx for idx, term in enumerate(vocab_terms, start=1)}
    topic_sizes_list: list[int] = []
    keywords_by_topic: list[tuple[_KeywordEntry, ...]] = []
    reps_by_topic: list[tuple[_RepresentativeEntry, ...]] = []

    indptr = x_fit.indptr
    indices = x_fit.indices
    data = x_fit.data

    for topic_idx in range(k):
        member_positions = np.flatnonzero(lbl_arr == topic_idx)
        t_size = len(member_positions)
        topic_sizes_list.append(t_size)

        if t_size == 0:
            # Cụm rỗng trong sklearn KMeans có thể giữ tọa độ tâm thừa; cấm trích từ khóa hay đại diện giả.
            keywords_by_topic.append(())
            reps_by_topic.append(())
            continue

        centroid = ctr_arr[topic_idx]
        kws = _extract_top_keywords_from_weights(
            centroid,
            vocab_terms=vocab_terms,
            term_to_no=term_to_no,
            top_k=top_k_keywords,
        )
        keywords_by_topic.append(kws)

        scored_members: list[tuple[float, int, Literal["original", "edited"], str]] = []
        for pos_raw in member_positions:
            pos = int(pos_raw)
            start = int(indptr[pos])
            end = int(indptr[pos + 1])
            diff = centroid.copy()
            diff[indices[start:end]] -= data[start:end]
            dist = float(np.linalg.norm(diff))
            if not math.isfinite(dist) or dist < 0.0:
                raise TopicDiscoveryError(
                    "invalid_model_output_state",
                    "Computed K-Means Euclidean distance to centroid is non-finite or negative.",
                )
            scored_members.append(
                (
                    dist,
                    int(fit_row_nos[pos]),
                    fit_variants[pos],
                    fit_excerpts[pos],
                )
            )

        scored_members.sort(key=lambda item: (item[0], item[1]))
        quota = min(int(representatives_per_cluster), t_size)
        reps_by_topic.append(
            tuple(
                _RepresentativeEntry(
                    sample_rank=r_idx,
                    row_no=r_no,
                    variant=var,
                    distance_or_score=dist_val,
                    excerpt=exc_txt,
                )
                for r_idx, (dist_val, r_no, var, exc_txt) in enumerate(
                    scored_members[:quota], start=1
                )
            )
        )

    actual_nonempty = sum(1 for sz in topic_sizes_list if sz > 0)
    silhouette_val: float | None = None
    if 2 <= actual_nonempty < n_fit:
        from sklearn.metrics import silhouette_score

        raw_sil = float(silhouette_score(x_fit, lbl_arr, metric="euclidean"))
        if not math.isfinite(raw_sil) or raw_sil < -1.0 - 1e-9 or raw_sil > 1.0 + 1e-9:
            raise TopicDiscoveryError(
                "invalid_model_output_state",
                "K-Means Silhouette score is non-finite or outside [-1.0, 1.0].",
            )
        silhouette_val = min(1.0, max(-1.0, raw_sil))

    has_empty_cluster = actual_nonempty < k
    has_empty_keywords = any(len(kws) == 0 for kws in keywords_by_topic)
    if n_distinct_vectors < k or has_empty_cluster or has_empty_keywords:
        status: Literal["completed", "completed_with_caution", "degenerate"] = (
            "degenerate"
        )
        if n_distinct_vectors < k:
            diag_code: str | None = "insufficient_distinct_vectors"
        elif has_empty_cluster:
            diag_code = "kmeans_empty_cluster"
        else:
            diag_code = "kmeans_empty_topic_keywords"
        valid_for_stability = False
    else:
        status = "completed"
        diag_code = None
        valid_for_stability = True

    return _PrimaryModelFitSummary(
        status=status,
        diagnostic_code=diag_code,
        metric_value=silhouette_val,
        topic_sizes=tuple(topic_sizes_list),
        unassigned_count=0,
        keywords_by_topic=tuple(keywords_by_topic),
        representatives_by_topic=tuple(reps_by_topic),
        valid_for_stability=valid_for_stability,
    )


def _summarize_nmf_primary_fit(
    *,
    w_matrix: np.ndarray,
    h_matrix: np.ndarray,
    reconstruction_error: float,
    converged: bool,
    vocab_terms: Sequence[str],
    fit_row_nos: Sequence[int],
    fit_variants: Sequence[Literal["original", "edited"]],
    fit_excerpts: Sequence[str],
    top_k_keywords: int,
    representatives_per_cluster: int,
) -> _PrimaryModelFitSummary:
    """Tổng hợp sai số Frobenius, từ khóa `H`, phân bố `W` argmax, `unassigned` và mẫu đại diện NMF."""
    w_arr = np.asarray(w_matrix, dtype=np.float64)
    h_arr = np.asarray(h_matrix, dtype=np.float64)
    if w_arr.ndim != 2 or h_arr.ndim != 2:
        raise TopicDiscoveryError(
            "invalid_model_output_state",
            "NMF factor matrices W and H must be 2D arrays.",
        )
    n_fit, k = w_arr.shape
    if h_arr.shape != (k, len(vocab_terms)):
        raise TopicDiscoveryError(
            "invalid_model_output_state",
            "NMF H matrix shape disagrees with (K, V).",
        )
    if (
        not np.all(np.isfinite(w_arr))
        or not np.all(np.isfinite(h_arr))
        or not math.isfinite(reconstruction_error)
        or reconstruction_error < 0.0
    ):
        raise TopicDiscoveryError(
            "invalid_model_output_state",
            "NMF produced non-finite factor weights or negative reconstruction error.",
        )

    term_to_no = {term: idx for idx, term in enumerate(vocab_terms, start=1)}
    keywords_by_topic: list[tuple[_KeywordEntry, ...]] = [
        _extract_top_keywords_from_weights(
            h_arr[t_idx],
            vocab_terms=vocab_terms,
            term_to_no=term_to_no,
            top_k=top_k_keywords,
        )
        for t_idx in range(k)
    ]

    members_by_topic: list[
        list[tuple[float, int, Literal["original", "edited"], str]]
    ] = [[] for _ in range(k)]
    unassigned_count = 0

    for doc_idx in range(n_fit):
        row_w = w_arr[doc_idx]
        max_w = float(np.max(row_w))
        if max_w <= 0.0:
            unassigned_count += 1
            continue
        # np.argmax luôn chọn chỉ số topic nhỏ nhất khi hòa điểm dương.
        best_topic = int(np.argmax(row_w))
        members_by_topic[best_topic].append(
            (
                float(row_w[best_topic]),
                int(fit_row_nos[doc_idx]),
                fit_variants[doc_idx],
                fit_excerpts[doc_idx],
            )
        )

    topic_sizes: list[int] = []
    reps_by_topic: list[tuple[_RepresentativeEntry, ...]] = []
    for t_idx in range(k):
        members = members_by_topic[t_idx]
        t_size = len(members)
        topic_sizes.append(t_size)
        if t_size == 0:
            reps_by_topic.append(())
            continue
        members.sort(key=lambda item: (-item[0], item[1]))
        quota = min(int(representatives_per_cluster), t_size)
        reps_by_topic.append(
            tuple(
                _RepresentativeEntry(
                    sample_rank=r_idx,
                    row_no=r_no,
                    variant=var,
                    distance_or_score=score_val,
                    excerpt=exc_txt,
                )
                for r_idx, (score_val, r_no, var, exc_txt) in enumerate(
                    members[:quota], start=1
                )
            )
        )

    has_empty_keywords = any(len(kws) == 0 for kws in keywords_by_topic)
    has_empty_topic = any(sz == 0 for sz in topic_sizes)

    if not converged:
        status: Literal["completed", "completed_with_caution", "degenerate"] = (
            "completed_with_caution"
        )
        diag_code: str | None = "nmf_convergence_warning"
    elif unassigned_count > 0:
        status = "completed_with_caution"
        diag_code = "nmf_zero_weight_unassigned"
    elif has_empty_topic:
        status = "completed_with_caution"
        diag_code = "nmf_empty_argmax_topic"
    elif has_empty_keywords:
        status = "completed_with_caution"
        diag_code = "nmf_empty_topic_keywords"
    else:
        status = "completed"
        diag_code = None

    return _PrimaryModelFitSummary(
        status=status,
        diagnostic_code=diag_code,
        metric_value=float(reconstruction_error),
        topic_sizes=tuple(topic_sizes),
        unassigned_count=unassigned_count,
        keywords_by_topic=tuple(keywords_by_topic),
        representatives_by_topic=tuple(reps_by_topic),
        valid_for_stability=not has_empty_keywords,
    )


def _fit_kmeans_once(
    x_fit: scipy.sparse.csr_matrix,
    *,
    k: int,
    seed: int,
) -> tuple[np.ndarray, np.ndarray]:
    km_cls = _get_sklearn_kmeans_class()
    estimator = km_cls(n_clusters=int(k), random_state=int(seed), n_init="auto")
    estimator.fit(x_fit)
    return (
        np.asarray(estimator.labels_, dtype=np.int64),
        np.asarray(estimator.cluster_centers_, dtype=np.float64),
    )


def _fit_nmf_once(
    x_fit: scipy.sparse.csr_matrix,
    *,
    k: int,
    seed: int,
) -> tuple[np.ndarray, np.ndarray, float, bool]:
    from sklearn.exceptions import ConvergenceWarning

    nmf_cls = _get_sklearn_nmf_class()
    estimator = nmf_cls(
        n_components=int(k),
        init="nndsvda",
        random_state=int(seed),
        solver="cd",
        beta_loss="frobenius",
        shuffle=True,
        max_iter=500,
    )
    converged = True
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ConvergenceWarning)
        w_mat = estimator.fit_transform(x_fit)

    for item in caught:
        if issubclass(item.category, ConvergenceWarning):
            converged = False
        else:
            warnings.warn_explicit(
                message=item.message,
                category=item.category,
                filename=item.filename,
                lineno=item.lineno,
            )

    w_arr = np.asarray(w_mat, dtype=np.float64)
    h_arr = np.asarray(estimator.components_, dtype=np.float64)
    raw_err = float(estimator.reconstruction_err_)
    if (
        math.isnan(raw_err)
        and np.all(np.isfinite(w_arr))
        and np.all(np.isfinite(h_arr))
    ):
        # Khi X == W @ H chính xác trên ma trận hạng K, công thức hiệu bình phương của sklearn có thể âm nhẹ (-1e-16) trước sqrt.
        x_norm_sq = float(np.dot(x_fit.data, x_fit.data))
        xh_t = x_fit.dot(h_arr.T)
        cross_term = float(np.sum(w_arr * xh_t))
        wh_norm_sq = float(np.sum((w_arr.T @ w_arr) * (h_arr @ h_arr.T)))
        sq_err = x_norm_sq - 2.0 * cross_term + wh_norm_sq
        if sq_err >= -1e-9:
            raw_err = math.sqrt(max(0.0, sq_err))

    return (
        w_arr,
        h_arr,
        raw_err,
        converged,
    )


def _extract_kmeans_seed_keyword_sets(
    labels: np.ndarray,
    centers: np.ndarray,
    *,
    n_distinct_vectors: int,
    vocab_terms: Sequence[str],
    term_to_no: Mapping[str, int],
    top_k_keywords: int,
) -> tuple[list[set[str]], bool]:
    k = centers.shape[0]
    if n_distinct_vectors < k:
        return [set() for _ in range(k)], False
    kw_sets: list[set[str]] = []
    for t_idx in range(k):
        if int(np.sum(labels == t_idx)) == 0:
            return [set() for _ in range(k)], False
        kws = _extract_top_keywords_from_weights(
            centers[t_idx],
            vocab_terms=vocab_terms,
            term_to_no=term_to_no,
            top_k=top_k_keywords,
        )
        if not kws:
            return [set() for _ in range(k)], False
        kw_sets.append({entry.term for entry in kws})
    return kw_sets, True


def _extract_nmf_seed_keyword_sets(
    h_matrix: np.ndarray,
    *,
    vocab_terms: Sequence[str],
    term_to_no: Mapping[str, int],
    top_k_keywords: int,
) -> tuple[list[set[str]], bool]:
    k = h_matrix.shape[0]
    kw_sets: list[set[str]] = []
    for t_idx in range(k):
        kws = _extract_top_keywords_from_weights(
            h_matrix[t_idx],
            vocab_terms=vocab_terms,
            term_to_no=term_to_no,
            top_k=top_k_keywords,
        )
        if not kws:
            return [set() for _ in range(k)], False
        kw_sets.append({entry.term for entry in kws})
    return kw_sets, True


def _format_selection_dataframe(rows: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    df = pd.DataFrame(list(rows), columns=list(TOPIC_MODEL_SELECTION_COLUMNS))
    int_cols = (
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
        "topic_no",
        "topic_size",
        "unassigned_count",
    )
    for col in int_cols:
        df[col] = pd.Series(df[col], dtype="Int64")
    for fcol in ("metric_value", "stability_hungarian"):
        df[fcol] = pd.Series(df[fcol], dtype="float64")
    return df


def _format_top_keywords_dataframe(rows: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    df = pd.DataFrame(list(rows), columns=list(TOPIC_TOP_KEYWORDS_COLUMNS))
    for col in ("k", "topic_no", "rank", "term_no"):
        df[col] = pd.Series(df[col], dtype="Int64")
    df["weight"] = pd.Series(df["weight"], dtype="float64")
    return df


def _format_representatives_dataframe(
    rows: Sequence[Mapping[str, Any]],
) -> pd.DataFrame:
    df = pd.DataFrame(list(rows), columns=list(TOPIC_REPRESENTATIVES_COLUMNS))
    for col in ("k", "topic_no", "keyword_rank", "term_no", "sample_rank", "row_no"):
        df[col] = pd.Series(df[col], dtype="Int64")
    for fcol in ("weight", "distance_or_score"):
        df[fcol] = pd.Series(df[fcol], dtype="float64")
    return df


def _df_cell_is_null(val: Any) -> bool:
    if val is None:
        return True
    try:
        return bool(pd.isna(val))
    except (TypeError, ValueError):
        return False


def _df_cell_is_blank_or_null(val: Any) -> bool:
    if _df_cell_is_null(val):
        return True
    return isinstance(val, str) and val == ""


def _df_cell_strict_int(val: Any) -> int:
    if _df_cell_is_null(val) or isinstance(val, bool):
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "Expected non-null integer cell in formatted topic discovery DataFrame.",
        )
    if isinstance(val, (int, np.integer)):
        return int(val)
    raise TopicDiscoveryError(
        "topic_internal_verification_failed",
        "Non-integer value encountered in integer column of topic discovery DataFrame.",
    )


def _df_cell_optional_int(val: Any) -> int | None:
    if _df_cell_is_null(val):
        return None
    return _df_cell_strict_int(val)


def _df_cell_optional_float(val: Any) -> float | None:
    if _df_cell_is_null(val):
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float, np.number)):
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "Non-numeric value encountered in float column of topic discovery DataFrame.",
        )
    fval = float(val)
    if not math.isfinite(fval):
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "Non-finite float encountered in topic discovery DataFrame.",
        )
    return fval


def _compare_optional_fit_float(
    actual: float | None,
    expected: float | None,
) -> bool:
    if expected is None:
        return actual is None
    if actual is None or not math.isfinite(actual):
        return False
    return math.isclose(
        actual,
        expected,
        rel_tol=_FIT_VERIFY_REL_TOL,
        abs_tol=_FIT_VERIFY_ABS_TOL,
    )


def _compute_topic_dataframe_digest(df: pd.DataFrame | None) -> str:
    """Tính dấu vân tay SHA-256 nội bộ cho DataFrame Step 08 để đối soát qua biên runner không fit lại."""
    if df is None:
        return hashlib.sha256(b"<NONE>").hexdigest()
    csv_bytes = df.to_csv(index=False, lineterminator="\n").encode("utf-8")
    return hashlib.sha256(csv_bytes).hexdigest()


def _compute_topic_output_evidence_digests(
    model_selection_df: pd.DataFrame,
    top_keywords_df: pd.DataFrame,
    manual_review_tables: Mapping[str, pd.DataFrame],
) -> tuple[str, str, str]:
    manual_df = manual_review_tables.get(TOPIC_MANUAL_REVIEW_TABLE_NAME)
    if manual_df is None:
        manual_df = manual_review_tables.get(f"{TOPIC_MANUAL_REVIEW_TABLE_NAME}.csv")
    return (
        _compute_topic_dataframe_digest(model_selection_df),
        _compute_topic_dataframe_digest(top_keywords_df),
        _compute_topic_dataframe_digest(manual_df),
    )


def _verify_in_memory_topic_outputs(
    *,
    result: TopicDiscoveryResult,
    config: AnalysisConfig,
    vocab_terms: Sequence[str],
    fit_row_no_set: set[int],
    n_fit: int | None,
    primary_fits: Mapping[tuple[str, int], _PrimaryModelFitSummary],
    expected_selection_by_mk: Mapping[tuple[str, int], _TopicFitExpectedSelection],
    model_selection_df: pd.DataFrame,
    top_keywords_df: pd.DataFrame,
    manual_review_tables: Mapping[str, pd.DataFrame],
) -> None:
    """Tự kiểm chứng độc lập các DataFrame cuối cùng với chính nghiệm đã fit trong RAM (không fit lại)."""
    td_cfg = config.topic_discovery
    ngram_range = (
        int(td_cfg.tfidf_ngram_range[0]),
        int(td_cfg.tfidf_ngram_range[1]),
    )
    if set(result.k_values_evaluated) & set(result.k_values_skipped):
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "k_values_evaluated and k_values_skipped must be strictly disjoint.",
        )
    if set(result.k_values_evaluated) | set(result.k_values_skipped) != set(
        td_cfg.k_values
    ):
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "k_values_evaluated and k_values_skipped must cover configured k_values.",
        )
    if [m.k for m in result.k_metrics] != result.k_values_evaluated:
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "k_metrics keys disagree with k_values_evaluated.",
        )

    # 1. Xác minh các bất biến cấu trúc của nghiệm fit gốc trong RAM
    for (model_name, k_val), summary in primary_fits.items():
        if n_fit is None or len(summary.topic_sizes) != k_val:
            raise TopicDiscoveryError(
                "topic_internal_verification_failed",
                "Fitted topic_sizes length disagrees with K.",
            )
        if sum(summary.topic_sizes) + summary.unassigned_count != n_fit:
            raise TopicDiscoveryError(
                "topic_internal_verification_failed",
                "Fitted topic_sizes plus unassigned_count disagrees with n_fit.",
            )

        seen_model_k_rows: set[int] = set()
        for t_idx in range(k_val):
            kws = summary.keywords_by_topic[t_idx]
            reps = summary.representatives_by_topic[t_idx]
            t_size = summary.topic_sizes[t_idx]

            if len(kws) > td_cfg.top_k_keywords:
                raise TopicDiscoveryError(
                    "topic_internal_verification_failed",
                    "Topic keyword count exceeded top_k_keywords.",
                )
            prev_w: float | None = None
            prev_term: str | None = None
            for exp_rank, kw in enumerate(kws, start=1):
                if (
                    kw.rank != exp_rank
                    or kw.weight <= 0.0
                    or not math.isfinite(kw.weight)
                    or kw.term_no < 1
                    or kw.term_no > len(vocab_terms)
                    or vocab_terms[kw.term_no - 1] != kw.term
                    or not is_valid_tfidf_keyword(kw.term, ngram_range=ngram_range)
                ):
                    raise TopicDiscoveryError(
                        "topic_internal_verification_failed",
                        "Keyword rank, grammar, positive weight, or term_no mapping violated contract.",
                    )
                if prev_w is not None and prev_term is not None:
                    if kw.weight > prev_w:
                        raise TopicDiscoveryError(
                            "topic_internal_verification_failed",
                            "Keywords are not sorted by descending weight.",
                        )
                    if kw.weight == prev_w and kw.term <= prev_term:
                        raise TopicDiscoveryError(
                            "topic_internal_verification_failed",
                            "Equal-weight keywords violated NFC ascending tie-break.",
                        )
                prev_w = kw.weight
                prev_term = kw.term

            exp_rep_count = min(td_cfg.representatives_per_cluster, t_size)
            if len(reps) != exp_rep_count:
                raise TopicDiscoveryError(
                    "topic_internal_verification_failed",
                    "Representative sample count disagrees with min(quota, topic_size).",
                )
            prev_score: float | None = None
            prev_rno: int | None = None
            for exp_srank, rep in enumerate(reps, start=1):
                if (
                    rep.sample_rank != exp_srank
                    or rep.row_no not in fit_row_no_set
                    or rep.row_no in seen_model_k_rows
                ):
                    raise TopicDiscoveryError(
                        "topic_internal_verification_failed",
                        "Representative row_no is invalid, excluded as zero-vector, or duplicated across topics.",
                    )
                seen_model_k_rows.add(rep.row_no)
                if prev_score is not None and prev_rno is not None:
                    if model_name == "kmeans":
                        if rep.distance_or_score < prev_score:
                            raise TopicDiscoveryError(
                                "topic_internal_verification_failed",
                                "K-Means representatives are not ordered by ascending centroid distance.",
                            )
                    else:
                        if rep.distance_or_score > prev_score:
                            raise TopicDiscoveryError(
                                "topic_internal_verification_failed",
                                "NMF representatives are not ordered by descending component weight.",
                            )
                    if rep.distance_or_score == prev_score and rep.row_no <= prev_rno:
                        raise TopicDiscoveryError(
                            "topic_internal_verification_failed",
                            "Tied representatives violated ascending row_no tie-break.",
                        )
                prev_score = rep.distance_or_score
                prev_rno = rep.row_no

    # 2. Dựng bảng kỳ vọng độc lập trực tiếp từ nghiệm đã fit (không gọi lại formatter)
    requested_k = [int(k) for k in td_cfg.k_values]
    expected_sel_records: list[tuple[Any, ...]] = []
    for k_val in requested_k:
        for model_name in ("kmeans", "nmf"):
            exp_sel = expected_selection_by_mk.get((model_name, k_val))
            if exp_sel is None:
                raise TopicDiscoveryError(
                    "topic_internal_verification_failed",
                    "Missing independent selection expectation for configured (model, k).",
                )
            if exp_sel.status == "skipped":
                expected_sel_records.append(
                    (
                        model_name,
                        k_val,
                        exp_sel.n_fit,
                        exp_sel.zero_vector_count,
                        "skipped",
                        exp_sel.diagnostic_code,
                        None,
                        None,
                        None,
                        exp_sel.metric_name,
                        None,
                        None,
                    )
                )
            else:
                assert exp_sel.topic_sizes is not None
                for t_idx in range(k_val):
                    expected_sel_records.append(
                        (
                            model_name,
                            k_val,
                            exp_sel.n_fit,
                            exp_sel.zero_vector_count,
                            exp_sel.status,
                            exp_sel.diagnostic_code,
                            t_idx + 1,
                            exp_sel.topic_sizes[t_idx],
                            exp_sel.unassigned_count,
                            exp_sel.metric_name,
                            exp_sel.metric_value,
                            exp_sel.stability_hungarian,
                        )
                    )

    if (
        not isinstance(model_selection_df, pd.DataFrame)
        or tuple(model_selection_df.columns) != TOPIC_MODEL_SELECTION_COLUMNS
        or len(model_selection_df) != len(expected_sel_records)
    ):
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "Formatted model_selection_df disagrees with fitted selection shape or columns.",
        )

    for actual_row, exp_tup in zip(
        model_selection_df.to_dict(orient="records"),
        expected_sel_records,
        strict=True,
    ):
        (
            exp_m,
            exp_k,
            exp_nfit,
            exp_zv,
            exp_status,
            exp_diag,
            exp_tno,
            exp_tsz,
            exp_unass,
            exp_mname,
            exp_mval,
            exp_stab,
        ) = exp_tup
        act_diag = (
            None
            if _df_cell_is_null(actual_row["diagnostic_code"])
            else str(actual_row["diagnostic_code"])
        )
        if (
            actual_row["model"] != exp_m
            or _df_cell_strict_int(actual_row["k"]) != exp_k
            or _df_cell_strict_int(actual_row["total_clusters_input"])
            != result.total_clusters_input
            or _df_cell_strict_int(actual_row["clusters_used"]) != result.clusters_used
            or _df_cell_strict_int(actual_row["clusters_excluded"])
            != result.clusters_excluded
            or _df_cell_strict_int(actual_row["excluded_no_usable_text"])
            != result.exclusion_reasons["no_usable_text"]
            or _df_cell_strict_int(actual_row["excluded_below_min_char_length"])
            != result.exclusion_reasons["below_min_char_length"]
            or _df_cell_strict_int(actual_row["excluded_empty_after_template_removal"])
            != result.exclusion_reasons["empty_after_template_removal"]
            or _df_cell_strict_int(actual_row["primary_seed"]) != int(config.seed)
            or _df_cell_optional_int(actual_row["n_fit"]) != exp_nfit
            or _df_cell_optional_int(actual_row["zero_vector_count"]) != exp_zv
            or actual_row["status"] != exp_status
            or act_diag != exp_diag
            or _df_cell_optional_int(actual_row["topic_no"]) != exp_tno
            or _df_cell_optional_int(actual_row["topic_size"]) != exp_tsz
            or _df_cell_optional_int(actual_row["unassigned_count"]) != exp_unass
            or actual_row["metric_name"] != exp_mname
            or not _compare_optional_fit_float(
                _df_cell_optional_float(actual_row["metric_value"]), exp_mval
            )
            or not _compare_optional_fit_float(
                _df_cell_optional_float(actual_row["stability_hungarian"]), exp_stab
            )
        ):
            raise TopicDiscoveryError(
                "topic_internal_verification_failed",
                "Formatted model_selection_df row disagrees with fitted model solution.",
            )

    # 3. Đối chiếu độc lập bảng công khai top_keywords_df (kể cả khi tắt manual)
    expected_kw_full: list[tuple[str, int, int, int, int, str, float]] = []
    expected_rep_full: list[tuple[str, int, int, int, int, str, float, str]] = []
    for k_val in result.k_values_evaluated:
        for model_name in ("kmeans", "nmf"):
            fit_summary = primary_fits.get((model_name, k_val))
            if fit_summary is None:
                continue
            for t_idx in range(k_val):
                t_no = t_idx + 1
                for kw in fit_summary.keywords_by_topic[t_idx]:
                    expected_kw_full.append(
                        (
                            model_name,
                            k_val,
                            t_no,
                            kw.rank,
                            kw.term_no,
                            kw.term,
                            kw.weight,
                        )
                    )
                for rep in fit_summary.representatives_by_topic[t_idx]:
                    expected_rep_full.append(
                        (
                            model_name,
                            k_val,
                            t_no,
                            rep.sample_rank,
                            rep.row_no,
                            rep.variant,
                            rep.distance_or_score,
                            rep.excerpt,
                        )
                    )

    if (
        not isinstance(top_keywords_df, pd.DataFrame)
        or tuple(top_keywords_df.columns) != TOPIC_TOP_KEYWORDS_COLUMNS
        or len(top_keywords_df) != len(expected_kw_full)
    ):
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "Formatted top_keywords_df disagrees with fitted positive keyword count or columns.",
        )

    for actual_kw_row, exp_kw in zip(
        top_keywords_df.to_dict(orient="records"),
        expected_kw_full,
        strict=True,
    ):
        exp_m, exp_k, exp_tno, exp_rk, exp_tterm, _exp_word, exp_w = exp_kw
        act_w = _df_cell_optional_float(actual_kw_row["weight"])
        if (
            actual_kw_row["model"] != exp_m
            or _df_cell_strict_int(actual_kw_row["k"]) != exp_k
            or _df_cell_strict_int(actual_kw_row["topic_no"]) != exp_tno
            or _df_cell_strict_int(actual_kw_row["rank"]) != exp_rk
            or _df_cell_strict_int(actual_kw_row["term_no"]) != exp_tterm
            or not _compare_optional_fit_float(act_w, exp_w)
        ):
            raise TopicDiscoveryError(
                "topic_internal_verification_failed",
                "Formatted top_keywords_df row disagrees with fitted model keyword entry.",
            )

    # 4. Đối chiếu độc lập bảng manual_review/topic_representatives.csv với đúng nghiệm đã fit
    export_manual = bool(config.reporting.export_manual_review_bundles)
    expect_manual_table = export_manual and bool(expected_kw_full or expected_rep_full)
    if not expect_manual_table:
        if manual_review_tables:
            raise TopicDiscoveryError(
                "topic_internal_verification_failed",
                "Unexpected manual_review_tables emitted when manual export is disabled or no K fitted.",
            )
        return

    if set(manual_review_tables) != {TOPIC_MANUAL_REVIEW_TABLE_NAME}:
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "Manual review tables must contain only 'topic_representatives'.",
        )
    man_df = manual_review_tables[TOPIC_MANUAL_REVIEW_TABLE_NAME]
    if (
        not isinstance(man_df, pd.DataFrame)
        or tuple(man_df.columns) != TOPIC_REPRESENTATIVES_COLUMNS
        or len(man_df) != len(expected_kw_full) + len(expected_rep_full)
    ):
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "Formatted topic_representatives DataFrame shape or columns disagree with fitted solution.",
        )

    actual_man_kw: list[Mapping[str, Any]] = []
    actual_man_rep: list[Mapping[str, Any]] = []
    for row in man_df.to_dict(orient="records"):
        rk_kind = row["row_kind"]
        if rk_kind == "keyword":
            actual_man_kw.append(row)
        elif rk_kind == "representative":
            actual_man_rep.append(row)
        else:
            raise TopicDiscoveryError(
                "topic_internal_verification_failed",
                "Unexpected row_kind encountered in formatted topic_representatives DataFrame.",
            )

    if len(actual_man_kw) != len(expected_kw_full) or len(actual_man_rep) != len(
        expected_rep_full
    ):
        raise TopicDiscoveryError(
            "topic_internal_verification_failed",
            "Keyword or representative row counts in topic_representatives disagree with fitted solution.",
        )

    for act_kw, exp_kw in zip(actual_man_kw, expected_kw_full, strict=True):
        exp_m, exp_k, exp_tno, exp_rk, exp_tterm, exp_word, exp_w = exp_kw
        if (
            not _df_cell_is_null(act_kw["sample_rank"])
            or not _df_cell_is_null(act_kw["row_no"])
            or not _df_cell_is_null(act_kw["distance_or_score"])
            or not _df_cell_is_blank_or_null(act_kw["variant"])
            or not _df_cell_is_blank_or_null(act_kw["excerpt"])
        ):
            raise TopicDiscoveryError(
                "topic_internal_verification_failed",
                "Keyword row in formatted topic_representatives populated representative columns.",
            )
        act_word = act_kw["keyword"]
        act_w = _df_cell_optional_float(act_kw["weight"])
        if (
            act_kw["model"] != exp_m
            or _df_cell_strict_int(act_kw["k"]) != exp_k
            or _df_cell_strict_int(act_kw["topic_no"]) != exp_tno
            or _df_cell_strict_int(act_kw["keyword_rank"]) != exp_rk
            or _df_cell_strict_int(act_kw["term_no"]) != exp_tterm
            or not is_valid_tfidf_keyword(act_word, ngram_range=ngram_range)
            or act_word != exp_word
            or not _compare_optional_fit_float(act_w, exp_w)
        ):
            raise TopicDiscoveryError(
                "topic_internal_verification_failed",
                "Formatted manual_review keyword row disagrees with fitted model keywords or grammar.",
            )

    for act_rep, exp_rep in zip(actual_man_rep, expected_rep_full, strict=True):
        exp_m, exp_k, exp_tno, exp_sr, exp_rno, exp_var, exp_sc, exp_exc = exp_rep
        if (
            not _df_cell_is_null(act_rep["keyword_rank"])
            or not _df_cell_is_null(act_rep["term_no"])
            or not _df_cell_is_null(act_rep["weight"])
            or not _df_cell_is_blank_or_null(act_rep["keyword"])
        ):
            raise TopicDiscoveryError(
                "topic_internal_verification_failed",
                "Representative row in formatted topic_representatives populated keyword columns.",
            )
        act_rno = _df_cell_strict_int(act_rep["row_no"])
        act_sc = _df_cell_optional_float(act_rep["distance_or_score"])
        if (
            act_rep["model"] != exp_m
            or _df_cell_strict_int(act_rep["k"]) != exp_k
            or _df_cell_strict_int(act_rep["topic_no"]) != exp_tno
            or _df_cell_strict_int(act_rep["sample_rank"]) != exp_sr
            or act_rno != exp_rno
            or act_rno not in fit_row_no_set
            or act_rep["variant"] != exp_var
            or act_rep["excerpt"] != exp_exc
            or not _compare_optional_fit_float(act_sc, exp_sc)
        ):
            raise TopicDiscoveryError(
                "topic_internal_verification_failed",
                "Formatted manual_review representative row disagrees with fitted topic assignment.",
            )


def run_topic_discovery(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    *,
    stopwords_file: str | Path | None = None,
    templates_file: str | Path | None = None,
    repo_root: Path | str | None = None,
    pyvi_tokenizer: Callable[[str], str] | None = None,
    resources: TopicResourceSnapshot | None = None,
) -> TopicDiscoveryOutput:
    """Thực thi khám phá chủ đề không giám sát Step 08 trên tập đại diện cụm đã khử trùng lặp."""
    if not isinstance(config, AnalysisConfig):
        raise TopicDiscoveryConfigError(
            "invalid_analysis_config",
            "config must be a validated AnalysisConfig instance.",
        )

    records, summary_report = _validate_corpus_records(corpus)
    td_cfg = config.topic_discovery
    resolved_resources = _resolve_or_load_resources(
        use_vietnamese_word_segmentation=td_cfg.use_vietnamese_word_segmentation,
        stopwords_file=stopwords_file,
        templates_file=templates_file,
        repo_root=repo_root,
        pyvi_tokenizer=pyvi_tokenizer,
        resources=resources,
    )
    selection = _select_cluster_representatives_with_resources(
        records,
        summary_report,
        text_preference=td_cfg.text_preference,
        min_char_length=td_cfg.min_char_length,
        resources=resolved_resources,
    )

    total_clusters_input = selection.total_clusters_input
    clusters_used = selection.clusters_used
    clusters_excluded = selection.clusters_excluded
    reasons = selection.exclusion_reasons
    primary_seed = int(config.seed)
    requested_k_values = [int(k) for k in td_cfg.k_values]

    common_meta = {
        "total_clusters_input": total_clusters_input,
        "clusters_used": clusters_used,
        "clusters_excluded": clusters_excluded,
        "excluded_no_usable_text": reasons["no_usable_text"],
        "excluded_below_min_char_length": reasons["below_min_char_length"],
        "excluded_empty_after_template_removal": reasons[
            "empty_after_template_removal"
        ],
        "primary_seed": primary_seed,
    }

    # Nhánh dừng sớm hợp lệ: không có đại diện nào hoặc mọi K yêu cầu đều >= clusters_used (không ép fit TF-IDF).
    if clusters_used == 0 or all(k >= clusters_used for k in requested_k_values):
        skip_diag = "no_usable_clusters" if clusters_used == 0 else "k_ge_clusters_used"
        early_n_fit: int | None = 0 if clusters_used == 0 else None
        early_zero_cnt: int | None = 0 if clusters_used == 0 else None

        early_rows: list[dict[str, Any]] = []
        early_expected_sel: dict[tuple[str, int], _TopicFitExpectedSelection] = {}
        for k_val in requested_k_values:
            for model_name, metric_name in (
                ("kmeans", "kmeans_silhouette"),
                ("nmf", "nmf_frobenius_error"),
            ):
                early_expected_sel[(model_name, k_val)] = _TopicFitExpectedSelection(
                    status="skipped",
                    diagnostic_code=skip_diag,
                    metric_name=metric_name,  # type: ignore[arg-type]
                    metric_value=None,
                    stability_hungarian=None,
                    topic_sizes=None,
                    unassigned_count=None,
                    n_fit=early_n_fit,
                    zero_vector_count=early_zero_cnt,
                )
                early_rows.append(
                    {
                        "model": model_name,
                        "k": k_val,
                        **common_meta,
                        "n_fit": early_n_fit,
                        "zero_vector_count": early_zero_cnt,
                        "status": "skipped",
                        "diagnostic_code": skip_diag,
                        "topic_no": None,
                        "topic_size": None,
                        "unassigned_count": None,
                        "metric_name": metric_name,
                        "metric_value": None,
                        "stability_hungarian": None,
                    }
                )

        early_result = TopicDiscoveryResult(
            total_clusters_input=total_clusters_input,
            clusters_used=clusters_used,
            clusters_excluded=clusters_excluded,
            exclusion_reasons=dict(reasons),
            k_values_evaluated=[],
            k_values_skipped=list(requested_k_values),
            stability_method="hungarian_linear_sum_assignment",
            k_metrics=[],
            taxonomy_frozen=False,
        )
        early_sel_df = _format_selection_dataframe(early_rows)
        early_kw_df = _format_top_keywords_dataframe(())
        _verify_in_memory_topic_outputs(
            result=early_result,
            config=config,
            vocab_terms=(),
            fit_row_no_set=set(),
            n_fit=early_n_fit,
            primary_fits={},
            expected_selection_by_mk=early_expected_sel,
            model_selection_df=early_sel_df,
            top_keywords_df=early_kw_df,
            manual_review_tables={},
        )
        return TopicDiscoveryOutput(
            result=early_result,
            model_selection_df=early_sel_df,
            top_keywords_df=early_kw_df,
            manual_review_tables={},
            resource_fingerprints=dict(resolved_resources.resource_fingerprints),
            warnings=(),
            _fit_evidence_digests=_compute_topic_output_evidence_digests(
                early_sel_df, early_kw_df, {}
            ),
        )

    reps_df = selection.representatives_df
    cleaned_texts = reps_df["cleaned_text"].astype(str).tolist()
    raw_texts = reps_df["raw_text"].astype(str).tolist()
    rep_row_nos = [int(x) for x in reps_df["row_no"].tolist()]
    rep_variants: list[Literal["original", "edited"]] = [
        "edited" if str(v) == "edited" else "original"
        for v in reps_df["selected_variant"].tolist()
    ]

    x_full, vocab_terms = _build_shared_tfidf_matrix(cleaned_texts, config)
    row_nnz = np.diff(x_full.indptr)
    nonzero_mask = row_nnz > 0
    zero_vector_count = int(np.sum(~nonzero_mask))
    n_fit = int(np.sum(nonzero_mask))

    if n_fit == 0 or x_full.nnz == 0:
        raise TopicDiscoveryConfigError(
            "empty_tfidf_matrix",
            "All cluster representative documents became zero vectors after TF-IDF pruning.",
        )

    warnings_list: list[str] = []
    if zero_vector_count > 0:
        warnings_list.append("tfidf_zero_vectors_excluded_from_fit")

    nonzero_positions = np.flatnonzero(nonzero_mask)
    x_fit = x_full[nonzero_positions].tocsr()
    x_fit.sort_indices()
    n_features = int(x_fit.shape[1])
    n_distinct_vectors = _count_distinct_csr_rows(x_fit)

    fit_row_nos = tuple(rep_row_nos[int(pos)] for pos in nonzero_positions)
    fit_variants: tuple[Literal["original", "edited"], ...] = tuple(
        rep_variants[int(pos)] for pos in nonzero_positions
    )
    export_manual = bool(config.reporting.export_manual_review_bundles)
    max_exc_chars = int(config.sampling.max_manual_review_excerpt_chars)
    fit_excerpts = tuple(
        build_topic_representative_excerpt(
            raw_texts[int(pos)],
            max_manual_review_excerpt_chars=max_exc_chars,
        )
        if export_manual
        else ""
        for pos in nonzero_positions
    )

    unique_stability_seeds: list[int] = []
    seen_seeds: set[int] = set()
    for raw_seed in td_cfg.stability_seeds:
        s_int = int(raw_seed)
        if s_int not in seen_seeds:
            seen_seeds.add(s_int)
            unique_stability_seeds.append(s_int)

    term_to_no = {term: idx for idx, term in enumerate(vocab_terms, start=1)}

    k_values_evaluated: list[int] = []
    k_values_skipped: list[int] = []
    k_metrics_list: list[TopicKMetrics] = []
    selection_rows: list[dict[str, Any]] = []
    top_keyword_rows: list[dict[str, Any]] = []
    manual_keyword_rows: list[dict[str, Any]] = []
    manual_rep_rows: list[dict[str, Any]] = []
    primary_fits_record: dict[tuple[str, int], _PrimaryModelFitSummary] = {}
    expected_selection_by_mk: dict[tuple[str, int], _TopicFitExpectedSelection] = {}

    saw_kmeans_degenerate = False
    saw_nmf_nonconvergence = False

    for k_val in requested_k_values:
        if k_val >= n_fit:
            k_values_skipped.append(k_val)
            for model_name, metric_name in (
                ("kmeans", "kmeans_silhouette"),
                ("nmf", "nmf_frobenius_error"),
            ):
                expected_selection_by_mk[(model_name, k_val)] = (
                    _TopicFitExpectedSelection(
                        status="skipped",
                        diagnostic_code="k_ge_n_fit",
                        metric_name=metric_name,  # type: ignore[arg-type]
                        metric_value=None,
                        stability_hungarian=None,
                        topic_sizes=None,
                        unassigned_count=None,
                        n_fit=n_fit,
                        zero_vector_count=zero_vector_count,
                    )
                )
                selection_rows.append(
                    {
                        "model": model_name,
                        "k": k_val,
                        **common_meta,
                        "n_fit": n_fit,
                        "zero_vector_count": zero_vector_count,
                        "status": "skipped",
                        "diagnostic_code": "k_ge_n_fit",
                        "topic_no": None,
                        "topic_size": None,
                        "unassigned_count": None,
                        "metric_name": metric_name,
                        "metric_value": None,
                        "stability_hungarian": None,
                    }
                )
            continue

        k_values_evaluated.append(k_val)

        # 1. K-Means: lượt chính config.seed + các stability_seeds phân biệt (tái dùng nếu trùng).
        km_labels_primary, km_centers_primary = _fit_kmeans_once(
            x_fit, k=k_val, seed=primary_seed
        )
        km_primary = _summarize_kmeans_primary_fit(
            x_fit=x_fit,
            labels=km_labels_primary,
            centers=km_centers_primary,
            n_distinct_vectors=n_distinct_vectors,
            vocab_terms=vocab_terms,
            fit_row_nos=fit_row_nos,
            fit_variants=fit_variants,
            fit_excerpts=fit_excerpts,
            top_k_keywords=td_cfg.top_k_keywords,
            representatives_per_cluster=td_cfg.representatives_per_cluster,
        )
        primary_fits_record[("kmeans", k_val)] = km_primary
        if km_primary.status == "degenerate":
            saw_kmeans_degenerate = True

        km_seed_cache: dict[int, tuple[list[set[str]], bool]] = {
            primary_seed: (
                [{entry.term for entry in kws} for kws in km_primary.keywords_by_topic],
                km_primary.valid_for_stability,
            )
        }
        for s_int in unique_stability_seeds:
            if s_int not in km_seed_cache:
                s_labels, s_centers = _fit_kmeans_once(x_fit, k=k_val, seed=s_int)
                s_kw_sets, s_valid = _extract_kmeans_seed_keyword_sets(
                    s_labels,
                    s_centers,
                    n_distinct_vectors=n_distinct_vectors,
                    vocab_terms=vocab_terms,
                    term_to_no=term_to_no,
                    top_k_keywords=td_cfg.top_k_keywords,
                )
                if not s_valid:
                    saw_kmeans_degenerate = True
                km_seed_cache[s_int] = (s_kw_sets, s_valid)

        km_stability: float | None = None
        km_stab_diag: str | None = None
        if len(unique_stability_seeds) < 2:
            km_stab_diag = "stability_insufficient_distinct_seeds"
        elif all(km_seed_cache[s_int][1] for s_int in unique_stability_seeds):
            km_stability = compute_hungarian_topic_stability(
                [km_seed_cache[s_int][0] for s_int in unique_stability_seeds]
            )
            if km_stability is None:
                km_stab_diag = "stability_insufficient_valid_seeds"
        else:
            km_stab_diag = "stability_insufficient_valid_seeds"

        km_effective_diag = (
            km_primary.diagnostic_code
            if km_primary.diagnostic_code is not None
            else km_stab_diag
        )
        expected_selection_by_mk[("kmeans", k_val)] = _TopicFitExpectedSelection(
            status=km_primary.status,
            diagnostic_code=km_effective_diag,
            metric_name="kmeans_silhouette",
            metric_value=km_primary.metric_value,
            stability_hungarian=km_stability,
            topic_sizes=km_primary.topic_sizes,
            unassigned_count=0,
            n_fit=n_fit,
            zero_vector_count=zero_vector_count,
        )
        for topic_idx in range(k_val):
            topic_no = topic_idx + 1
            selection_rows.append(
                {
                    "model": "kmeans",
                    "k": k_val,
                    **common_meta,
                    "n_fit": n_fit,
                    "zero_vector_count": zero_vector_count,
                    "status": km_primary.status,
                    "diagnostic_code": km_effective_diag,
                    "topic_no": topic_no,
                    "topic_size": km_primary.topic_sizes[topic_idx],
                    "unassigned_count": 0,
                    "metric_name": "kmeans_silhouette",
                    "metric_value": km_primary.metric_value,
                    "stability_hungarian": km_stability,
                }
            )
            for kw in km_primary.keywords_by_topic[topic_idx]:
                top_keyword_rows.append(
                    {
                        "model": "kmeans",
                        "k": k_val,
                        "topic_no": topic_no,
                        "rank": kw.rank,
                        "term_no": kw.term_no,
                        "weight": kw.weight,
                    }
                )
                if export_manual:
                    manual_keyword_rows.append(
                        {
                            "row_kind": "keyword",
                            "model": "kmeans",
                            "k": k_val,
                            "topic_no": topic_no,
                            "keyword_rank": kw.rank,
                            "term_no": kw.term_no,
                            "keyword": kw.term,
                            "weight": kw.weight,
                            "sample_rank": None,
                            "row_no": None,
                            "variant": None,
                            "distance_or_score": None,
                            "excerpt": None,
                        }
                    )
            if export_manual:
                for rep in km_primary.representatives_by_topic[topic_idx]:
                    manual_rep_rows.append(
                        {
                            "row_kind": "representative",
                            "model": "kmeans",
                            "k": k_val,
                            "topic_no": topic_no,
                            "keyword_rank": None,
                            "term_no": None,
                            "keyword": None,
                            "weight": None,
                            "sample_rank": rep.sample_rank,
                            "row_no": rep.row_no,
                            "variant": rep.variant,
                            "distance_or_score": rep.distance_or_score,
                            "excerpt": rep.excerpt,
                        }
                    )

        # 2. NMF (`init="nndsvda"` yêu cầu `k <= min(n_fit, n_features)`; không tự đổi `init`).
        nmf_error_val: float | None = None
        nmf_stability: float | None = None
        if n_features < k_val:
            expected_selection_by_mk[("nmf", k_val)] = _TopicFitExpectedSelection(
                status="skipped",
                diagnostic_code="nmf_nndsvda_k_gt_n_features",
                metric_name="nmf_frobenius_error",
                metric_value=None,
                stability_hungarian=None,
                topic_sizes=None,
                unassigned_count=None,
                n_fit=n_fit,
                zero_vector_count=zero_vector_count,
            )
            selection_rows.append(
                {
                    "model": "nmf",
                    "k": k_val,
                    **common_meta,
                    "n_fit": n_fit,
                    "zero_vector_count": zero_vector_count,
                    "status": "skipped",
                    "diagnostic_code": "nmf_nndsvda_k_gt_n_features",
                    "topic_no": None,
                    "topic_size": None,
                    "unassigned_count": None,
                    "metric_name": "nmf_frobenius_error",
                    "metric_value": None,
                    "stability_hungarian": None,
                }
            )
        else:
            w_prim, h_prim, err_prim, conv_prim = _fit_nmf_once(
                x_fit, k=k_val, seed=primary_seed
            )
            if not conv_prim:
                saw_nmf_nonconvergence = True

            nmf_primary = _summarize_nmf_primary_fit(
                w_matrix=w_prim,
                h_matrix=h_prim,
                reconstruction_error=err_prim,
                converged=conv_prim,
                vocab_terms=vocab_terms,
                fit_row_nos=fit_row_nos,
                fit_variants=fit_variants,
                fit_excerpts=fit_excerpts,
                top_k_keywords=td_cfg.top_k_keywords,
                representatives_per_cluster=td_cfg.representatives_per_cluster,
            )
            primary_fits_record[("nmf", k_val)] = nmf_primary
            nmf_error_val = nmf_primary.metric_value

            # Lưu `(kw_sets, has_all_positive_keywords, converged)` theo từng seed (không fit lặp).
            nmf_seed_cache: dict[int, tuple[list[set[str]], bool, bool]] = {
                primary_seed: (
                    [
                        {entry.term for entry in kws}
                        for kws in nmf_primary.keywords_by_topic
                    ],
                    nmf_primary.valid_for_stability,
                    conv_prim,
                )
            }
            for s_int in unique_stability_seeds:
                if s_int not in nmf_seed_cache:
                    _, h_s, _, conv_s = _fit_nmf_once(x_fit, k=k_val, seed=s_int)
                    if not conv_s:
                        saw_nmf_nonconvergence = True
                    s_kw_sets, s_has_kws = _extract_nmf_seed_keyword_sets(
                        h_s,
                        vocab_terms=vocab_terms,
                        term_to_no=term_to_no,
                        top_k_keywords=td_cfg.top_k_keywords,
                    )
                    nmf_seed_cache[s_int] = (s_kw_sets, s_has_kws, conv_s)

            any_nmf_stab_nonconv = any(
                not nmf_seed_cache[s_int][2] for s_int in unique_stability_seeds
            )
            all_nmf_stab_have_kws = all(
                nmf_seed_cache[s_int][1] for s_int in unique_stability_seeds
            )
            nmf_row_status = nmf_primary.status
            nmf_stab_diag: str | None = None
            if len(unique_stability_seeds) < 2:
                nmf_stability = None
                if any_nmf_stab_nonconv:
                    nmf_row_status = "completed_with_caution"
                    nmf_stab_diag = "nmf_stability_nonconvergence"
                else:
                    nmf_stab_diag = "stability_insufficient_distinct_seeds"
            elif any_nmf_stab_nonconv:
                # Một seed trong tập stability chưa hội tụ: stability = None, cảnh báo caution, không bỏ riêng seed xấu.
                nmf_stability = None
                nmf_row_status = "completed_with_caution"
                nmf_stab_diag = "nmf_stability_nonconvergence"
            elif all_nmf_stab_have_kws:
                nmf_stability = compute_hungarian_topic_stability(
                    [nmf_seed_cache[s_int][0] for s_int in unique_stability_seeds]
                )
                if nmf_stability is None:
                    nmf_stab_diag = "stability_insufficient_valid_seeds"
            else:
                nmf_stability = None
                nmf_stab_diag = "stability_insufficient_valid_seeds"

            if not conv_prim:
                nmf_effective_diag: str | None = "nmf_convergence_warning"
            elif any_nmf_stab_nonconv:
                nmf_effective_diag = "nmf_stability_nonconvergence"
            elif nmf_primary.diagnostic_code is not None:
                nmf_effective_diag = nmf_primary.diagnostic_code
            else:
                nmf_effective_diag = nmf_stab_diag

            expected_selection_by_mk[("nmf", k_val)] = _TopicFitExpectedSelection(
                status=nmf_row_status,
                diagnostic_code=nmf_effective_diag,
                metric_name="nmf_frobenius_error",
                metric_value=nmf_error_val,
                stability_hungarian=nmf_stability,
                topic_sizes=nmf_primary.topic_sizes,
                unassigned_count=nmf_primary.unassigned_count,
                n_fit=n_fit,
                zero_vector_count=zero_vector_count,
            )
            for topic_idx in range(k_val):
                topic_no = topic_idx + 1
                selection_rows.append(
                    {
                        "model": "nmf",
                        "k": k_val,
                        **common_meta,
                        "n_fit": n_fit,
                        "zero_vector_count": zero_vector_count,
                        "status": nmf_row_status,
                        "diagnostic_code": nmf_effective_diag,
                        "topic_no": topic_no,
                        "topic_size": nmf_primary.topic_sizes[topic_idx],
                        "unassigned_count": nmf_primary.unassigned_count,
                        "metric_name": "nmf_frobenius_error",
                        "metric_value": nmf_error_val,
                        "stability_hungarian": nmf_stability,
                    }
                )
                for kw in nmf_primary.keywords_by_topic[topic_idx]:
                    top_keyword_rows.append(
                        {
                            "model": "nmf",
                            "k": k_val,
                            "topic_no": topic_no,
                            "rank": kw.rank,
                            "term_no": kw.term_no,
                            "weight": kw.weight,
                        }
                    )
                    if export_manual:
                        manual_keyword_rows.append(
                            {
                                "row_kind": "keyword",
                                "model": "nmf",
                                "k": k_val,
                                "topic_no": topic_no,
                                "keyword_rank": kw.rank,
                                "term_no": kw.term_no,
                                "keyword": kw.term,
                                "weight": kw.weight,
                                "sample_rank": None,
                                "row_no": None,
                                "variant": None,
                                "distance_or_score": None,
                                "excerpt": None,
                            }
                        )
                if export_manual:
                    for rep in nmf_primary.representatives_by_topic[topic_idx]:
                        manual_rep_rows.append(
                            {
                                "row_kind": "representative",
                                "model": "nmf",
                                "k": k_val,
                                "topic_no": topic_no,
                                "keyword_rank": None,
                                "term_no": None,
                                "keyword": None,
                                "weight": None,
                                "sample_rank": rep.sample_rank,
                                "row_no": rep.row_no,
                                "variant": rep.variant,
                                "distance_or_score": rep.distance_or_score,
                                "excerpt": rep.excerpt,
                            }
                        )

        k_metrics_list.append(
            TopicKMetrics(
                k=k_val,
                kmeans_silhouette=km_primary.metric_value,
                nmf_reconstruction_error=nmf_error_val,
                kmeans_stability_hungarian=km_stability,
                nmf_stability_hungarian=nmf_stability,
                min_cluster_size=min(km_primary.topic_sizes),
                max_cluster_size=max(km_primary.topic_sizes),
            )
        )

    if saw_kmeans_degenerate:
        warnings_list.append("kmeans_degenerate_cluster_detected")
    if saw_nmf_nonconvergence:
        warnings_list.append("nmf_convergence_warning_detected")

    model_selection_df = _format_selection_dataframe(selection_rows)
    top_keywords_df = _format_top_keywords_dataframe(top_keyword_rows)

    manual_review_tables: dict[str, pd.DataFrame] = {}
    combined_manual_rows = manual_keyword_rows + manual_rep_rows
    if export_manual and combined_manual_rows:
        manual_review_tables[TOPIC_MANUAL_REVIEW_TABLE_NAME] = (
            _format_representatives_dataframe(combined_manual_rows)
        )

    result = TopicDiscoveryResult(
        total_clusters_input=total_clusters_input,
        clusters_used=clusters_used,
        clusters_excluded=clusters_excluded,
        exclusion_reasons=dict(reasons),
        k_values_evaluated=k_values_evaluated,
        k_values_skipped=k_values_skipped,
        stability_method="hungarian_linear_sum_assignment",
        k_metrics=k_metrics_list,
        taxonomy_frozen=False,
    )

    _verify_in_memory_topic_outputs(
        result=result,
        config=config,
        vocab_terms=vocab_terms,
        fit_row_no_set=set(fit_row_nos),
        n_fit=n_fit,
        primary_fits=primary_fits_record,
        expected_selection_by_mk=expected_selection_by_mk,
        model_selection_df=model_selection_df,
        top_keywords_df=top_keywords_df,
        manual_review_tables=manual_review_tables,
    )

    return TopicDiscoveryOutput(
        result=result,
        model_selection_df=model_selection_df,
        top_keywords_df=top_keywords_df,
        manual_review_tables=manual_review_tables,
        resource_fingerprints=dict(resolved_resources.resource_fingerprints),
        warnings=tuple(warnings_list),
        _fit_evidence_digests=_compute_topic_output_evidence_digests(
            model_selection_df, top_keywords_df, manual_review_tables
        ),
    )
