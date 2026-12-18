"""Phân tích chất lượng transcript, mức độ biên tập và độ lệch ASR (Step 07 — `asr_analysis.py`).

Nhiệm vụ của module:
- Sử dụng trực tiếp 4 chỉ số cặp đã tính ở Phase 02 (`vov_data_preprocessing/quality.py`):
  `pair_char_similarity`, `pair_cer_proxy`, `pair_wer_proxy`, `pair_length_ratio`
  (`edited` làm tham chiếu, `original` làm giả thuyết; `pair_length_ratio = len(original) / len(edited)`).
- Phân tầng đúng 5 nhóm CER proxy cố định từ `config.asr_analysis.cer_severity_bins` (đúng 5 mốc
  tăng nghiêm ngặt bắt đầu từ `0.0`), tách riêng cờ độ lệch chiều dài cực đoan (`below_min`,
  `above_max`, hợp hai phía) và báo phần giao với từng tầng CER.
- So sánh ghép cặp `word_repetition_ratio_*` và `non_vietnamese_char_ratio_*` trên tập cặp hợp lệ
  riêng của từng chỉ số (`original - edited`, lấy median của các hiệu từng cặp).
- Khai phá ứng viên mẫu mở đầu/kết thúc (template) bằng chuẩn hóa NFC + casefold + thu gọn khoảng
  trắng trong RAM, giữ đơn vị nguyên vẹn trong `template_edge_chars`, lọc `df >= 2` và
  `df / P >= template_min_doc_freq_ratio` bằng số học chính xác `Fraction`/`Decimal`, loại cụm con
  dư thừa cùng tập hỗ trợ bằng cây trie, và tuyệt đối không xuất chuỗi mẫu ra bảng công khai.
- Rút mẫu phân tầng có làm mù (`random_seed`, 5 tầng CER + 1 lượt cực đoan cân bằng 2 phía,
  hợp duy nhất theo `record_id`, trộn thứ tự cuối) kèm làm sạch trích đoạn và trung hòa công thức
  bảng tính.
- Toàn bộ chỉ số CER/WER proxy chỉ là **tín hiệu sàng lọc** cho `RQ5`, không phải độ chính xác
  của engine ASR, không tự gán nhãn lỗi ASR, không lọc bản ghi và không sinh stopword tự động.
"""

from __future__ import annotations

import itertools
import math
import random
import unicodedata
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Any, Literal

import pandas as pd

from vov_data_analysis.config import AnalysisConfig
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.schemas import (
    AsrAnalysisResult,
    DistributionSummary,
    SignedDistributionSummary,
    compute_config_snapshot_sha256,
)
from vov_data_analysis.transcript_stats import (
    TranscriptStatsError,
    compute_distribution_summary,
    compute_signed_distribution_summary,
    is_variant_usable,
    validate_corpus_and_config,
)

CANONICAL_CER_STRATA: tuple[str, ...] = (
    "clean_or_near_exact",
    "minor_asr_or_edits",
    "moderate_divergence",
    "heavy_divergence",
    "extreme_or_rewrite",
)

LENGTH_EXTREME_ROWS: tuple[str, ...] = (
    "length_below_min",
    "length_above_max",
    "length_extreme",
)

ASR_DIVERGENCE_METRIC_ORDER: tuple[str, ...] = (
    "pair_char_similarity",
    "pair_cer_proxy",
    "pair_wer_proxy",
    "pair_length_ratio",
    "word_repetition_ratio_original",
    "word_repetition_ratio_edited",
    "word_repetition_ratio_diff",
    "non_vietnamese_char_ratio_original",
    "non_vietnamese_char_ratio_edited",
    "non_vietnamese_char_ratio_diff",
    *CANONICAL_CER_STRATA,
    *LENGTH_EXTREME_ROWS,
)

ASR_DIVERGENCE_SUMMARY_COLUMNS: tuple[str, ...] = (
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
)

ASR_TEMPLATE_PATTERNS_COLUMNS: tuple[str, ...] = (
    "candidate_no",
    "variant",
    "edge",
    "doc_freq",
    "denominator",
    "doc_freq_ratio",
    "pattern_chars",
    "pattern_units",
)

ASR_MANUAL_REVIEW_COLUMNS: tuple[str, ...] = (
    "sample_no",
    "row_no",
    "original_excerpt",
    "edited_excerpt",
    "review_decision",
    "review_note",
)

ASR_MANUAL_REVIEW_TABLE_NAME = "asr_divergence_samples"

# Mốc sơ bộ [PRELIMINARY]: tối thiểu 4 đơn vị có chữ/số để loại mẫu quá ngắn ở đầu/cuối.
TEMPLATE_MIN_ALNUM_UNITS = 4

_FORMULA_PREFIX_CHARS: frozenset[str] = frozenset({"=", "+", "-", "@"})
_TEMPLATE_VARIANTS: tuple[Literal["original", "edited"], ...] = ("original", "edited")
_TEMPLATE_EDGES: tuple[Literal["prefix", "suffix"], ...] = ("prefix", "suffix")

ALLOWED_ASR_ANALYSIS_ERROR_CODES: frozenset[str] = frozenset(
    {
        "duplicate_record_identity",
        "invalid_analysis_config",
        "invalid_cer_severity_bins",
        "invalid_corpus_container",
        "invalid_length_ratio_bounds",
        "invalid_numeric_value",
        "invalid_processed_record",
        "invalid_sampling_config",
        "invalid_template_config",
        "missing_required_pair_metric",
        "paired_flag_state_mismatch",
        "record_id_mismatch",
    }
)


class AsrAnalysisError(ValueError):
    """Lỗi vi phạm hợp đồng dữ liệu hoặc cấu hình Step 07 (chỉ chứa mã và thông báo tĩnh)."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(f"[{error_code}] {message}")


@dataclass(frozen=True)
class AsrAnalysisOutput:
    """Hợp đồng đầu ra chuẩn hóa của `analyze_asr_and_transcript_quality`."""

    result: AsrAnalysisResult
    divergence_summary_df: pd.DataFrame = field(repr=False)
    template_patterns_df: pd.DataFrame = field(repr=False)
    manual_review_tables: dict[str, pd.DataFrame] = field(repr=False)

    def __repr__(self) -> str:
        manual_sizes = {
            name: len(df) for name, df in sorted(self.manual_review_tables.items())
        }
        return (
            "AsrAnalysisOutput("
            f"paired_transcript_count={self.result.paired_transcript_count}, "
            f"template_candidate_count={self.result.template_candidate_count}, "
            f"divergence_rows={len(self.divergence_summary_df)}, "
            f"template_rows={len(self.template_patterns_df)}, "
            f"manual_review_table_rows={manual_sizes})"
        )


@dataclass(frozen=True)
class PairedMetricVectors:
    """Vector số học hợp lệ trong RAM cho Step 07 và trực quan hóa Step 09 (histogram/ECDF)."""

    total_records: int
    paired_count: int
    record_ids: tuple[str, ...] = field(repr=False)
    row_nos: tuple[int, ...] = field(repr=False)
    original_texts: tuple[str, ...] = field(repr=False)
    edited_texts: tuple[str, ...] = field(repr=False)
    similarities: tuple[float, ...] = field(repr=False)
    cer_values: tuple[float, ...] = field(repr=False)
    wer_values: tuple[float, ...] = field(repr=False)
    length_ratios: tuple[float, ...] = field(repr=False)
    rep_orig_paired: tuple[float, ...] = field(repr=False)
    rep_edit_paired: tuple[float, ...] = field(repr=False)
    non_vn_orig_paired: tuple[float, ...] = field(repr=False)
    non_vn_edit_paired: tuple[float, ...] = field(repr=False)

    def __repr__(self) -> str:
        return (
            "PairedMetricVectors("
            f"total_records={self.total_records}, "
            f"paired_count={self.paired_count}, "
            f"rep_paired_count={len(self.rep_orig_paired)}, "
            f"non_vn_paired_count={len(self.non_vn_orig_paired)})"
        )


@dataclass(frozen=True)
class AsrVectorMetricsSummary:
    """Kết quả tổng hợp phân bố, phân tầng CER và độ lệch chiều dài trên các vector."""

    paired_count: int
    similarity_stats: DistributionSummary | None
    cer_stats: DistributionSummary | None
    wer_stats: DistributionSummary | None
    length_ratio_stats: DistributionSummary | None
    repetition_original_stats: DistributionSummary | None
    repetition_edited_stats: DistributionSummary | None
    repetition_diff_stats: SignedDistributionSummary | None
    non_vn_original_stats: DistributionSummary | None
    non_vn_edited_stats: DistributionSummary | None
    non_vn_diff_stats: SignedDistributionSummary | None
    repetition_diff_median: float | None
    non_vn_diff_median: float | None
    cer_stratum_counts: dict[str, int]
    cer_extreme_overlap_counts: dict[str, int]
    below_min_count: int
    above_max_count: int
    extreme_count: int
    divergence_summary_df: pd.DataFrame


@dataclass(frozen=True)
class TemplateCandidateMatch:
    """Thông tin chi tiết một ứng viên template chỉ dùng nội bộ trong RAM."""

    candidate_no: int
    variant: Literal["original", "edited"]
    edge: Literal["prefix", "suffix"]
    doc_freq: int
    denominator: int
    doc_freq_ratio: float
    pattern_chars: int
    pattern_units: int
    normalized_pattern: str = field(repr=False)
    matched_row_nos: tuple[int, ...]


@dataclass(frozen=True)
class LocalTemplateCandidateLookup:
    """Kết quả tra cứu nội bộ `candidate_no` gắn chặt với dấu vân tay dữ liệu và cấu hình."""

    processed_records_sha256: str
    config_snapshot_sha256: str
    paired_count: int
    matches: tuple[TemplateCandidateMatch, ...]


@dataclass(frozen=True)
class ManualReviewSelection:
    """Thông tin nội bộ lượt chọn mẫu phân tầng phục vụ kiểm thử quota, phần giao và độ phủ."""

    selected_record_ids: tuple[str, ...] = field(repr=False)
    selected_row_nos: tuple[int, ...]
    cer_draw_ids_by_stratum: dict[str, tuple[str, ...]] = field(repr=False)
    extreme_below_selected: tuple[str, ...] = field(repr=False)
    extreme_above_selected: tuple[str, ...] = field(repr=False)
    extreme_draw_ids: tuple[str, ...] = field(repr=False)

    def __repr__(self) -> str:
        return (
            "ManualReviewSelection("
            f"selected_count={len(self.selected_record_ids)}, "
            f"extreme_below_count={len(self.extreme_below_selected)}, "
            f"extreme_above_count={len(self.extreme_above_selected)})"
        )


def _validate_finite_float(
    value: Any,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    error_code: str = "invalid_numeric_value",
    label: str = "metric",
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AsrAnalysisError(
            error_code,
            f"Expected a finite numeric value for {label}.",
        )
    try:
        fval = float(value)
    except (OverflowError, ValueError):
        raise AsrAnalysisError(
            error_code,
            f"Numeric overflow or conversion failure for {label}.",
        ) from None
    if not math.isfinite(fval):
        raise AsrAnalysisError(
            error_code,
            f"Non-finite numeric value is forbidden for {label}.",
        )
    if min_value is not None and (
        (strict_min and fval <= min_value) or (not strict_min and fval < min_value)
    ):
        raise AsrAnalysisError(
            error_code,
            f"Numeric value for {label} fell below allowed lower bound.",
        )
    if max_value is not None and fval > max_value:
        raise AsrAnalysisError(
            error_code,
            f"Numeric value for {label} exceeded allowed upper bound.",
        )
    return fval


def validate_cer_severity_bins(
    bins: Sequence[float],
) -> tuple[float, float, float, float, float]:
    """Kiểm định `cer_severity_bins`: đúng 5 mốc hữu hạn, tăng nghiêm ngặt, bắt đầu từ `0.0`."""
    if not isinstance(bins, Sequence) or isinstance(bins, (str, bytes, bytearray)):
        raise AsrAnalysisError(
            "invalid_cer_severity_bins",
            "cer_severity_bins must be a sequence of exactly 5 numeric thresholds.",
        )
    raw_list = list(bins)
    if len(raw_list) != 5:
        raise AsrAnalysisError(
            "invalid_cer_severity_bins",
            "cer_severity_bins must contain exactly 5 thresholds for Step 07.",
        )
    cleaned: list[float] = [
        _validate_finite_float(
            val,
            min_value=0.0,
            error_code="invalid_cer_severity_bins",
            label="cer_severity_bins entry",
        )
        for val in raw_list
    ]
    if cleaned[0] != 0.0:
        raise AsrAnalysisError(
            "invalid_cer_severity_bins",
            "cer_severity_bins must start at 0.0.",
        )
    for left, right in itertools.pairwise(cleaned):
        if left >= right:
            raise AsrAnalysisError(
                "invalid_cer_severity_bins",
                "cer_severity_bins must be strictly increasing.",
            )
    return (cleaned[0], cleaned[1], cleaned[2], cleaned[3], cleaned[4])


def _validate_length_ratio_bounds(
    extreme_min: float, extreme_max: float
) -> tuple[float, float]:
    low = _validate_finite_float(
        extreme_min,
        min_value=0.0,
        strict_min=True,
        error_code="invalid_length_ratio_bounds",
        label="extreme_length_ratio_min",
    )
    high = _validate_finite_float(
        extreme_max,
        min_value=0.0,
        strict_min=True,
        error_code="invalid_length_ratio_bounds",
        label="extreme_length_ratio_max",
    )
    if low >= high:
        raise AsrAnalysisError(
            "invalid_length_ratio_bounds",
            "extreme_length_ratio_min must be strictly less than extreme_length_ratio_max.",
        )
    return low, high


def _validate_template_config(
    edge_chars: int, min_doc_freq_ratio: float
) -> tuple[int, float]:
    if (
        isinstance(edge_chars, bool)
        or not isinstance(edge_chars, int)
        or edge_chars < 1
    ):
        raise AsrAnalysisError(
            "invalid_template_config",
            "template_edge_chars must be a positive integer.",
        )
    min_ratio = _validate_finite_float(
        min_doc_freq_ratio,
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        error_code="invalid_template_config",
        label="template_min_doc_freq_ratio",
    )
    return edge_chars, min_ratio


def classify_cer_stratum(cer_value: float, bins: Sequence[float]) -> str:
    """Phân tầng không làm tròn một giá trị `pair_cer_proxy` vào đúng một trong 5 tầng cố định."""
    b0, b1, b2, b3, b4 = validate_cer_severity_bins(bins)
    cer = _validate_finite_float(
        cer_value,
        min_value=b0,
        error_code="invalid_numeric_value",
        label="pair_cer_proxy",
    )
    if cer < b1:
        return CANONICAL_CER_STRATA[0]
    if cer < b2:
        return CANONICAL_CER_STRATA[1]
    if cer < b3:
        return CANONICAL_CER_STRATA[2]
    if cer < b4:
        return CANONICAL_CER_STRATA[3]
    return CANONICAL_CER_STRATA[4]


def extract_paired_metric_vectors(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
) -> PairedMetricVectors:
    """Kiểm định hợp đồng đầu vào và rút vector số học hợp lệ trong RAM theo thứ tự `record_id`."""
    try:
        records, summary_report = validate_corpus_and_config(corpus, config)
    except TranscriptStatsError as exc:
        code = (
            exc.error_code
            if exc.error_code in ALLOWED_ASR_ANALYSIS_ERROR_CODES
            else "invalid_corpus_container"
        )
        raise AsrAnalysisError(
            code,
            "Input corpus or analysis configuration failed Step 07 contract validation.",
        ) from None

    skip_sha256_allowed = bool(
        summary_report.is_trial_run and summary_report.safe_config.skip_sha256
    )
    sorted_records = sorted(records, key=lambda rec: rec.record_id)

    record_ids: list[str] = []
    row_nos: list[int] = []
    original_texts: list[str] = []
    edited_texts: list[str] = []
    similarities: list[float] = []
    cer_values: list[float] = []
    wer_values: list[float] = []
    length_ratios: list[float] = []
    rep_orig_paired: list[float] = []
    rep_edit_paired: list[float] = []
    non_vn_orig_paired: list[float] = []
    non_vn_edit_paired: list[float] = []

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
            raise AsrAnalysisError(
                "paired_flag_state_mismatch",
                "has_paired_transcripts disagrees with record-level both_usable state.",
            )
        if not rec.has_paired_transcripts:
            continue

        assert rec.original_text is not None and rec.edited_text is not None

        for field_name, raw_val, low_b, high_b, strict_low in (
            ("pair_char_similarity", rec.pair_char_similarity, 0.0, 1.0, False),
            ("pair_cer_proxy", rec.pair_cer_proxy, 0.0, None, False),
            ("pair_wer_proxy", rec.pair_wer_proxy, 0.0, None, False),
            ("pair_length_ratio", rec.pair_length_ratio, 0.0, None, True),
        ):
            if raw_val is None:
                raise AsrAnalysisError(
                    "missing_required_pair_metric",
                    f"Required paired metric {field_name} is missing on a paired record.",
                )
            _validate_finite_float(
                raw_val,
                min_value=low_b,
                max_value=high_b,
                strict_min=strict_low,
                error_code="invalid_numeric_value",
                label=field_name,
            )

        sim_val = float(rec.pair_char_similarity)  # type: ignore[arg-type]
        cer_val = float(rec.pair_cer_proxy)  # type: ignore[arg-type]
        wer_val = float(rec.pair_wer_proxy)  # type: ignore[arg-type]
        len_val = float(rec.pair_length_ratio)  # type: ignore[arg-type]

        # Kiểm định miền cho mọi chỉ số phụ hiện diện trên bản ghi có cặp (None hợp lệ).
        rep_o_raw = rec.word_repetition_ratio_original
        rep_e_raw = rec.word_repetition_ratio_edited
        nvn_o_raw = rec.non_vietnamese_char_ratio_original
        nvn_e_raw = rec.non_vietnamese_char_ratio_edited

        rep_o = (
            None
            if rep_o_raw is None
            else _validate_finite_float(
                rep_o_raw,
                min_value=0.0,
                max_value=1.0,
                label="word_repetition_ratio_original",
            )
        )
        rep_e = (
            None
            if rep_e_raw is None
            else _validate_finite_float(
                rep_e_raw,
                min_value=0.0,
                max_value=1.0,
                label="word_repetition_ratio_edited",
            )
        )
        nvn_o = (
            None
            if nvn_o_raw is None
            else _validate_finite_float(
                nvn_o_raw,
                min_value=0.0,
                max_value=1.0,
                label="non_vietnamese_char_ratio_original",
            )
        )
        nvn_e = (
            None
            if nvn_e_raw is None
            else _validate_finite_float(
                nvn_e_raw,
                min_value=0.0,
                max_value=1.0,
                label="non_vietnamese_char_ratio_edited",
            )
        )

        record_ids.append(rec.record_id)
        row_nos.append(row_no)
        original_texts.append(rec.original_text)
        edited_texts.append(rec.edited_text)
        similarities.append(sim_val)
        cer_values.append(cer_val)
        wer_values.append(wer_val)
        length_ratios.append(len_val)

        if rep_o is not None and rep_e is not None:
            rep_orig_paired.append(rep_o)
            rep_edit_paired.append(rep_e)
        if nvn_o is not None and nvn_e is not None:
            non_vn_orig_paired.append(nvn_o)
            non_vn_edit_paired.append(nvn_e)

    return PairedMetricVectors(
        total_records=len(sorted_records),
        paired_count=len(record_ids),
        record_ids=tuple(record_ids),
        row_nos=tuple(row_nos),
        original_texts=tuple(original_texts),
        edited_texts=tuple(edited_texts),
        similarities=tuple(similarities),
        cer_values=tuple(cer_values),
        wer_values=tuple(wer_values),
        length_ratios=tuple(length_ratios),
        rep_orig_paired=tuple(rep_orig_paired),
        rep_edit_paired=tuple(rep_edit_paired),
        non_vn_orig_paired=tuple(non_vn_orig_paired),
        non_vn_edit_paired=tuple(non_vn_edit_paired),
    )


def _dist_row_fields(
    dist: DistributionSummary | SignedDistributionSummary | None,
) -> dict[str, float | None]:
    if dist is None:
        return {
            "mean": None,
            "std": None,
            "min": None,
            "p10": None,
            "p25": None,
            "p50": None,
            "p75": None,
            "p90": None,
            "p95": None,
            "p99": None,
            "max": None,
            "iqr": None,
        }
    return {
        "mean": float(dist.mean),
        "std": float(dist.std),
        "min": float(dist.min),
        "p10": float(dist.p10),
        "p25": float(dist.p25),
        "p50": float(dist.p50),
        "p75": float(dist.p75),
        "p90": float(dist.p90),
        "p95": float(dist.p95),
        "p99": float(dist.p99),
        "max": float(dist.max),
        "iqr": float(dist.iqr),
    }


def _safe_ratio(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return float(numerator) / float(denominator)


def _validate_float_sequence(
    values: Sequence[float],
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    label: str,
) -> list[float]:
    return [
        _validate_finite_float(
            item,
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
            label=label,
        )
        for item in values
    ]


def compute_asr_vector_metrics(
    *,
    similarities: Sequence[float],
    cer_values: Sequence[float],
    wer_values: Sequence[float],
    length_ratios: Sequence[float],
    rep_orig: Sequence[float],
    rep_edit: Sequence[float],
    non_vn_orig: Sequence[float],
    non_vn_edit: Sequence[float],
    cer_bins: Sequence[float],
    extreme_min: float,
    extreme_max: float,
) -> AsrVectorMetricsSummary:
    """Tính toàn bộ thống kê mô tả, 5 tầng CER, phần giao cực đoan và bảng 18 dòng từ vector."""
    validated_bins = validate_cer_severity_bins(cer_bins)
    low_bound, high_bound = _validate_length_ratio_bounds(extreme_min, extreme_max)

    sim_vec = _validate_float_sequence(
        similarities, min_value=0.0, max_value=1.0, label="pair_char_similarity"
    )
    cer_vec = _validate_float_sequence(
        cer_values, min_value=0.0, label="pair_cer_proxy"
    )
    wer_vec = _validate_float_sequence(
        wer_values, min_value=0.0, label="pair_wer_proxy"
    )
    len_vec = _validate_float_sequence(
        length_ratios, min_value=0.0, strict_min=True, label="pair_length_ratio"
    )
    paired_count = len(cer_vec)
    if (
        len(sim_vec) != paired_count
        or len(wer_vec) != paired_count
        or len(len_vec) != paired_count
    ):
        raise AsrAnalysisError(
            "invalid_numeric_value",
            "Core paired metric vectors must have identical lengths.",
        )

    rep_o_vec = _validate_float_sequence(
        rep_orig, min_value=0.0, max_value=1.0, label="word_repetition_ratio_original"
    )
    rep_e_vec = _validate_float_sequence(
        rep_edit, min_value=0.0, max_value=1.0, label="word_repetition_ratio_edited"
    )
    if len(rep_o_vec) != len(rep_e_vec):
        raise AsrAnalysisError(
            "invalid_numeric_value",
            "Paired repetition ratio vectors must have identical lengths.",
        )

    nvn_o_vec = _validate_float_sequence(
        non_vn_orig,
        min_value=0.0,
        max_value=1.0,
        label="non_vietnamese_char_ratio_original",
    )
    nvn_e_vec = _validate_float_sequence(
        non_vn_edit,
        min_value=0.0,
        max_value=1.0,
        label="non_vietnamese_char_ratio_edited",
    )
    if len(nvn_o_vec) != len(nvn_e_vec):
        raise AsrAnalysisError(
            "invalid_numeric_value",
            "Paired non-Vietnamese ratio vectors must have identical lengths.",
        )

    sim_stats = compute_distribution_summary(sim_vec)
    cer_stats = compute_distribution_summary(cer_vec)
    wer_stats = compute_distribution_summary(wer_vec)
    len_stats = compute_distribution_summary(len_vec)

    rep_diff_vec = [o - e for o, e in zip(rep_o_vec, rep_e_vec, strict=True)]
    rep_o_stats = compute_distribution_summary(rep_o_vec)
    rep_e_stats = compute_distribution_summary(rep_e_vec)
    rep_diff_stats = compute_signed_distribution_summary(rep_diff_vec)

    nvn_diff_vec = [o - e for o, e in zip(nvn_o_vec, nvn_e_vec, strict=True)]
    nvn_o_stats = compute_distribution_summary(nvn_o_vec)
    nvn_e_stats = compute_distribution_summary(nvn_e_vec)
    nvn_diff_stats = compute_signed_distribution_summary(nvn_diff_vec)

    stratum_counts = {key: 0 for key in CANONICAL_CER_STRATA}
    overlap_counts = {key: 0 for key in CANONICAL_CER_STRATA}
    below_min = 0
    above_max = 0

    for cer_val, len_val in zip(cer_vec, len_vec, strict=True):
        stratum = classify_cer_stratum(cer_val, validated_bins)
        stratum_counts[stratum] += 1
        is_below = len_val < low_bound
        is_above = len_val > high_bound
        if is_below:
            below_min += 1
        if is_above:
            above_max += 1
        if is_below or is_above:
            overlap_counts[stratum] += 1

    extreme_total = below_min + above_max
    rows: list[dict[str, Any]] = []

    for metric_name, dist_obj in (
        ("pair_char_similarity", sim_stats),
        ("pair_cer_proxy", cer_stats),
        ("pair_wer_proxy", wer_stats),
        ("pair_length_ratio", len_stats),
        ("word_repetition_ratio_original", rep_o_stats),
        ("word_repetition_ratio_edited", rep_e_stats),
        ("word_repetition_ratio_diff", rep_diff_stats),
        ("non_vietnamese_char_ratio_original", nvn_o_stats),
        ("non_vietnamese_char_ratio_edited", nvn_e_stats),
        ("non_vietnamese_char_ratio_diff", nvn_diff_stats),
    ):
        cnt = int(dist_obj.count) if dist_obj is not None else 0
        rows.append(
            {
                "metric": metric_name,
                "count": cnt,
                "denominator": paired_count,
                "ratio": _safe_ratio(cnt, paired_count),
                "extreme_overlap_count": pd.NA,
                **_dist_row_fields(dist_obj),
            }
        )

    for stratum in CANONICAL_CER_STRATA:
        cnt = stratum_counts[stratum]
        rows.append(
            {
                "metric": stratum,
                "count": cnt,
                "denominator": paired_count,
                "ratio": _safe_ratio(cnt, paired_count),
                "extreme_overlap_count": overlap_counts[stratum],
                **_dist_row_fields(None),
            }
        )

    for metric_name, cnt in (
        ("length_below_min", below_min),
        ("length_above_max", above_max),
        ("length_extreme", extreme_total),
    ):
        rows.append(
            {
                "metric": metric_name,
                "count": cnt,
                "denominator": paired_count,
                "ratio": _safe_ratio(cnt, paired_count),
                "extreme_overlap_count": pd.NA,
                **_dist_row_fields(None),
            }
        )

    df = pd.DataFrame(rows, columns=list(ASR_DIVERGENCE_SUMMARY_COLUMNS))
    df["extreme_overlap_count"] = df["extreme_overlap_count"].astype("Int64")

    return AsrVectorMetricsSummary(
        paired_count=paired_count,
        similarity_stats=sim_stats,
        cer_stats=cer_stats,
        wer_stats=wer_stats,
        length_ratio_stats=len_stats,
        repetition_original_stats=rep_o_stats,
        repetition_edited_stats=rep_e_stats,
        repetition_diff_stats=rep_diff_stats,
        non_vn_original_stats=nvn_o_stats,
        non_vn_edited_stats=nvn_e_stats,
        non_vn_diff_stats=nvn_diff_stats,
        repetition_diff_median=(
            float(rep_diff_stats.p50) if rep_diff_stats is not None else None
        ),
        non_vn_diff_median=(
            float(nvn_diff_stats.p50) if nvn_diff_stats is not None else None
        ),
        cer_stratum_counts=stratum_counts,
        cer_extreme_overlap_counts=overlap_counts,
        below_min_count=below_min,
        above_max_count=above_max,
        extreme_count=extreme_total,
        divergence_summary_df=df,
    )


def _normalize_text_for_templates(text: str) -> tuple[str, ...]:
    """Chuẩn hóa NFC + casefold + thu gọn khoảng trắng trong RAM (giữ nguyên dấu tiếng Việt)."""
    nfc = unicodedata.normalize("NFC", text).casefold()
    return tuple(nfc.split())


def _has_alnum(token: str) -> bool:
    return any(ch.isalnum() for ch in token)


def meets_template_df_threshold(
    doc_freq: int,
    paired_count: int,
    min_doc_freq_ratio: float,
) -> bool:
    """Kiểm tra chính xác `df >= 2` và `df / P >= min_doc_freq_ratio` tránh sai số ceil float."""
    if paired_count < 2 or doc_freq < 2:
        return False
    min_ratio = _validate_finite_float(
        min_doc_freq_ratio,
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        error_code="invalid_template_config",
        label="template_min_doc_freq_ratio",
    )
    threshold_frac = Fraction(Decimal(str(min_ratio)))
    return Fraction(doc_freq, paired_count) >= threshold_frac


class _TrieNode:
    __slots__ = ("alnum_count", "children", "depth", "doc_indices")

    def __init__(self, depth: int = 0, alnum_count: int = 0) -> None:
        self.children: dict[str, _TrieNode] = {}
        self.doc_indices: list[int] = []
        self.depth: int = depth
        self.alnum_count: int = alnum_count


def _extract_edge_candidates_for_bucket(
    *,
    texts: Sequence[str],
    row_nos: Sequence[int],
    variant: Literal["original", "edited"],
    edge: Literal["prefix", "suffix"],
    edge_chars: int,
    min_doc_freq_ratio: float,
) -> list[dict[str, Any]]:
    paired_count = len(texts)
    if paired_count < 2:
        return []

    root = _TrieNode()
    for doc_idx, raw_text in enumerate(texts):
        tokens = _normalize_text_for_templates(raw_text)
        if not tokens:
            continue
        oriented = tokens if edge == "prefix" else tuple(reversed(tokens))
        node = root
        current_len = 0
        alnum_count = 0
        for step, tok in enumerate(oriented, start=1):
            added_len = len(tok) if step == 1 else len(tok) + 1
            if current_len + added_len > edge_chars:
                break
            current_len += added_len
            if _has_alnum(tok):
                alnum_count += 1
            child = node.children.get(tok)
            if child is None:
                child = _TrieNode(depth=step, alnum_count=alnum_count)
                node.children[tok] = child
            child.doc_indices.append(doc_idx)
            node = child

    # Duyệt trie giữ mẫu đạt ngưỡng df và không bị phần mở rộng trực tiếp cùng tập hỗ trợ bao trùm.
    kept: list[dict[str, Any]] = []
    stack: list[tuple[_TrieNode, tuple[str, ...]]] = [
        (child, (tok,)) for tok, child in root.children.items()
    ]
    while stack:
        node, path_tokens = stack.pop()
        df = len(node.doc_indices)
        if not meets_template_df_threshold(df, paired_count, min_doc_freq_ratio):
            continue
        for tok, child in node.children.items():
            if meets_template_df_threshold(
                len(child.doc_indices), paired_count, min_doc_freq_ratio
            ):
                stack.append((child, (*path_tokens, tok)))
        if node.alnum_count < TEMPLATE_MIN_ALNUM_UNITS:
            continue
        has_equal_support_extension = any(
            len(child.doc_indices) == df for child in node.children.values()
        )
        if has_equal_support_extension:
            continue
        ordered_tokens = (
            path_tokens if edge == "prefix" else tuple(reversed(path_tokens))
        )
        pattern_str = " ".join(ordered_tokens)
        matched_rows = tuple(sorted(row_nos[i] for i in node.doc_indices))
        kept.append(
            {
                "variant": variant,
                "edge": edge,
                "doc_freq": df,
                "denominator": paired_count,
                "doc_freq_ratio": float(df) / float(paired_count),
                "pattern_chars": len(pattern_str),
                "pattern_units": len(ordered_tokens),
                "normalized_pattern": pattern_str,
                "matched_row_nos": matched_rows,
            }
        )
    return kept


def detect_template_candidates(
    *,
    original_texts: Sequence[str],
    edited_texts: Sequence[str],
    row_nos: Sequence[int],
    edge_chars: int,
    min_doc_freq_ratio: float,
) -> tuple[pd.DataFrame, tuple[TemplateCandidateMatch, ...]]:
    """Phát hiện mẫu mở đầu/kết thúc lặp theo 4 nhóm `(variant, edge)` không lộ chuỗi ra CSV."""
    safe_edge_chars, safe_min_ratio = _validate_template_config(
        edge_chars, min_doc_freq_ratio
    )
    if not (len(original_texts) == len(edited_texts) == len(row_nos)):
        raise AsrAnalysisError(
            "invalid_template_config",
            "Template input sequences must have identical lengths.",
        )

    raw_candidates: list[dict[str, Any]] = []
    for variant, texts in (
        ("original", original_texts),
        ("edited", edited_texts),
    ):
        for edge in _TEMPLATE_EDGES:
            raw_candidates.extend(
                _extract_edge_candidates_for_bucket(
                    texts=texts,
                    row_nos=row_nos,
                    variant=variant,  # type: ignore[arg-type]
                    edge=edge,
                    edge_chars=safe_edge_chars,
                    min_doc_freq_ratio=safe_min_ratio,
                )
            )

    raw_candidates.sort(
        key=lambda item: (
            item["variant"],
            item["edge"],
            -item["doc_freq"],
            -item["pattern_chars"],
            -item["pattern_units"],
            item["normalized_pattern"],
        )
    )

    public_rows: list[dict[str, Any]] = []
    matches: list[TemplateCandidateMatch] = []
    for cand_no, item in enumerate(raw_candidates, start=1):
        public_rows.append(
            {
                "candidate_no": cand_no,
                "variant": item["variant"],
                "edge": item["edge"],
                "doc_freq": item["doc_freq"],
                "denominator": item["denominator"],
                "doc_freq_ratio": item["doc_freq_ratio"],
                "pattern_chars": item["pattern_chars"],
                "pattern_units": item["pattern_units"],
            }
        )
        matches.append(
            TemplateCandidateMatch(
                candidate_no=cand_no,
                variant=item["variant"],
                edge=item["edge"],
                doc_freq=item["doc_freq"],
                denominator=item["denominator"],
                doc_freq_ratio=item["doc_freq_ratio"],
                pattern_chars=item["pattern_chars"],
                pattern_units=item["pattern_units"],
                normalized_pattern=item["normalized_pattern"],
                matched_row_nos=item["matched_row_nos"],
            )
        )

    df = pd.DataFrame(public_rows, columns=list(ASR_TEMPLATE_PATTERNS_COLUMNS))
    return df, tuple(matches)


def lookup_template_candidates_local(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    *,
    candidate_nos: Collection[int] | None = None,
) -> LocalTemplateCandidateLookup:
    """Tra cứu nội bộ `candidate_no` hoàn toàn trong RAM (không log/stdout/ghi file)."""
    vectors = extract_paired_metric_vectors(corpus, config)
    _, matches = detect_template_candidates(
        original_texts=vectors.original_texts,
        edited_texts=vectors.edited_texts,
        row_nos=vectors.row_nos,
        edge_chars=config.asr_analysis.template_edge_chars,
        min_doc_freq_ratio=config.asr_analysis.template_min_doc_freq_ratio,
    )
    if candidate_nos is not None:
        wanted = set(candidate_nos)
        matches = tuple(m for m in matches if m.candidate_no in wanted)

    cfg_sha = compute_config_snapshot_sha256(config.to_safe_snapshot())
    return LocalTemplateCandidateLookup(
        processed_records_sha256=corpus.input_fingerprints.processed_records_sha256,
        config_snapshot_sha256=cfg_sha,
        paired_count=vectors.paired_count,
        matches=matches,
    )


def select_manual_review_samples(
    *,
    record_ids: Sequence[str],
    row_nos: Sequence[int],
    cer_strata: Sequence[str],
    length_ratios: Sequence[float],
    extreme_min: float,
    extreme_max: float,
    per_stratum: int,
    random_seed: int,
) -> ManualReviewSelection:
    """Lấy mẫu không hoàn lại phân tầng (5 tầng CER + 1 lượt cực đoan cân bằng 2 phía) và trộn mù."""
    if not (len(record_ids) == len(row_nos) == len(cer_strata) == len(length_ratios)):
        raise AsrAnalysisError(
            "invalid_sampling_config",
            "Sampling input sequences must have identical lengths.",
        )
    if (
        isinstance(per_stratum, bool)
        or not isinstance(per_stratum, int)
        or per_stratum < 1
    ):
        raise AsrAnalysisError(
            "invalid_sampling_config",
            "manual_review_per_stratum must be a positive integer.",
        )
    if (
        isinstance(random_seed, bool)
        or not isinstance(random_seed, int)
        or random_seed < 0
    ):
        raise AsrAnalysisError(
            "invalid_sampling_config",
            "random_seed must be a non-negative integer.",
        )
    low_bound, high_bound = _validate_length_ratio_bounds(extreme_min, extreme_max)

    rng = random.Random(random_seed)
    items = sorted(
        zip(record_ids, row_nos, cer_strata, length_ratios, strict=True),
        key=lambda row: row[0],
    )
    row_by_rec_id = {rec_id: r_no for rec_id, r_no, _, _ in items}

    cer_draws: dict[str, tuple[str, ...]] = {}
    selected_set: set[str] = set()
    for stratum in CANONICAL_CER_STRATA:
        candidates = [rec_id for rec_id, _, st, _ in items if st == stratum]
        chosen = (
            rng.sample(candidates, k=min(per_stratum, len(candidates)))
            if candidates
            else []
        )
        cer_draws[stratum] = tuple(chosen)
        selected_set.update(chosen)

    below_pool = [rec_id for rec_id, _, _, lr in items if lr < low_bound]
    above_pool = [rec_id for rec_id, _, _, lr in items if lr > high_bound]
    extreme_below_chosen: list[str] = []
    extreme_above_chosen: list[str] = []

    if per_stratum == 1:
        combined = sorted(below_pool + above_pool)
        if combined:
            picked = rng.sample(combined, k=1)[0]
            if picked in below_pool:
                extreme_below_chosen.append(picked)
            else:
                extreme_above_chosen.append(picked)
    else:
        n_below_avail = len(below_pool)
        n_above_avail = len(above_pool)
        if n_below_avail > 0 and n_above_avail > 0:
            half = per_stratum // 2
            take_below = min(n_below_avail, half)
            take_above = min(n_above_avail, half)
            remaining = per_stratum - take_below - take_above
            # Phân bổ phần còn lại nếu một phía ít hơn nửa quota hoặc quota lẻ.
            extra_below = min(n_below_avail - take_below, remaining)
            take_below += extra_below
            remaining -= extra_below
            extra_above = min(n_above_avail - take_above, remaining)
            take_above += extra_above
            extreme_below_chosen = rng.sample(below_pool, k=take_below)
            extreme_above_chosen = rng.sample(above_pool, k=take_above)
        elif n_below_avail > 0:
            extreme_below_chosen = rng.sample(
                below_pool, k=min(per_stratum, n_below_avail)
            )
        elif n_above_avail > 0:
            extreme_above_chosen = rng.sample(
                above_pool, k=min(per_stratum, n_above_avail)
            )

    extreme_draw = extreme_below_chosen + extreme_above_chosen
    selected_set.update(extreme_draw)

    ordered_union = sorted(selected_set)
    rng.shuffle(ordered_union)

    return ManualReviewSelection(
        selected_record_ids=tuple(ordered_union),
        selected_row_nos=tuple(row_by_rec_id[rid] for rid in ordered_union),
        cer_draw_ids_by_stratum=cer_draws,
        extreme_below_selected=tuple(extreme_below_chosen),
        extreme_above_selected=tuple(extreme_above_chosen),
        extreme_draw_ids=tuple(extreme_draw),
    )


def _collapse_and_strip_controls(text: str | None) -> str:
    if not isinstance(text, str):
        return ""
    cleaned_chars: list[str] = []
    for ch in text:
        if ch in ("\n", "\r", "\t"):
            cleaned_chars.append(" ")
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf"):
            continue
        cleaned_chars.append(ch)
    return " ".join("".join(cleaned_chars).split())


def sanitize_review_cell(text: str | None, *, max_chars: int) -> str:
    """Thu gọn điều khiển/BOM, trung hòa tiền tố công thức bảng tính và giới hạn độ dài sau cùng."""
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 1:
        raise AsrAnalysisError(
            "invalid_sampling_config",
            "max_manual_review_excerpt_chars must be a positive integer.",
        )
    collapsed = _collapse_and_strip_controls(text)
    if not collapsed:
        return ""
    if collapsed[0] in _FORMULA_PREFIX_CHARS:
        collapsed = f"'{collapsed}"
    if len(collapsed) <= max_chars:
        return collapsed
    if max_chars <= 3:
        return collapsed[:max_chars]
    return collapsed[: max_chars - 3] + "..."


def _visible_end_for_start(text: str, start: int, max_chars: int) -> int:
    """Tính chỉ số kết thúc (exclusive) trong `text` còn hiển thị sau `sanitize_review_cell`."""
    n = len(text)
    if start >= n:
        return n
    guard = 1 if text[start] in _FORMULA_PREFIX_CHARS else 0
    rem = n - start
    if rem + guard <= max_chars:
        return n
    if max_chars <= 3:
        return start + max(0, max_chars - guard)
    return start + max(0, max_chars - 3 - guard)


def _slice_window_around(text: str, *, anchor: int, max_chars: int) -> str:
    """Chọn điểm bắt đầu giữ nguyên ký tự sai khác sau chống công thức, strip và dấu rút gọn."""
    if not text:
        return ""
    n = len(text)
    target_idx = min(max(anchor, 0), n - 1)
    # Không để thao tác strip khoảng trắng đầu chuỗi nuốt mất điểm sai khác nếu nó là dấu cách.
    max_start = (
        target_idx - 1 if (target_idx > 0 and text[target_idx] == " ") else target_idx
    )
    eff_width = max(1, max_chars - 4)  # Dự phòng 1 ký tự ' và 3 ký tự "..."

    if anchor >= n:
        # Bản ngắn trong cặp tiền tố: ưu tiên giữ phần cuối (vùng tiếp giáp).
        start = max(0, n - eff_width)
    else:
        lead = eff_width // 4
        start = max(0, target_idx - lead)
        start = min(start, max(0, n - eff_width))

    start = min(start, max_start)
    if text[start] == " ":
        if start + 1 <= max_start:
            start += 1
        else:
            start = max(0, start - 1)

    # Chỉ căn biên từ nếu khoảng trắng nằm chặt trước max_start và không làm mất target_idx.
    if start > 0:
        next_space = text.find(" ", start, min(max_start, start + 24))
        if next_space != -1:
            cand = next_space + 1
            while cand < max_start and text[cand] == " ":
                cand += 1
            if (
                cand <= max_start
                and text[cand] != " "
                and target_idx < _visible_end_for_start(text, cand, max_chars)
            ):
                start = cand

    # Bảo đảm cuối cùng: target_idx luôn nằm trong miền hiển thị sau sanitize_review_cell.
    while start < max_start and target_idx >= _visible_end_for_start(
        text, start, max_chars
    ):
        start += 1
    if text[start] == " ":
        if start + 1 <= max_start:
            start += 1
        elif start > 0:
            start -= 1

    return text[start:]


def build_aligned_excerpts(
    original_text: str,
    edited_text: str,
    *,
    max_chars: int,
) -> tuple[str, str]:
    """Lấy trích đoạn ưu tiên vùng sai khác đầu tiên (nếu có) và bảo đảm an toàn bảng tính."""
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 1:
        raise AsrAnalysisError(
            "invalid_sampling_config",
            "max_manual_review_excerpt_chars must be a positive integer.",
        )
    orig_clean = _collapse_and_strip_controls(original_text)
    edit_clean = _collapse_and_strip_controls(edited_text)

    # Hai chuỗi sau làm sạch giống hệt nhau: luôn lấy đoạn đầu, không thêm dấu giả.
    if orig_clean == edit_clean:
        return (
            sanitize_review_cell(orig_clean, max_chars=max_chars),
            sanitize_review_cell(edit_clean, max_chars=max_chars),
        )

    orig_fits = len(orig_clean) <= _visible_end_for_start(orig_clean, 0, max_chars)
    edit_fits = len(edit_clean) <= _visible_end_for_start(edit_clean, 0, max_chars)
    if orig_fits and edit_fits:
        return (
            sanitize_review_cell(orig_clean, max_chars=max_chars),
            sanitize_review_cell(edit_clean, max_chars=max_chars),
        )

    common_limit = min(len(orig_clean), len(edit_clean))
    first_diff = common_limit
    for idx in range(common_limit):
        if orig_clean[idx] != edit_clean[idx]:
            first_diff = idx
            break

    orig_target = min(first_diff, len(orig_clean) - 1) if orig_clean else 0
    edit_target = min(first_diff, len(edit_clean) - 1) if edit_clean else 0
    eff_half = max(0, (max_chars - 4) // 2)
    orig_vis_0 = _visible_end_for_start(orig_clean, 0, max_chars)
    edit_vis_0 = _visible_end_for_start(edit_clean, 0, max_chars)

    if (
        first_diff <= eff_half
        and (not orig_clean or orig_target < orig_vis_0)
        and (not edit_clean or edit_target < edit_vis_0)
    ):
        orig_slice = orig_clean
        edit_slice = edit_clean
    else:
        orig_slice = _slice_window_around(
            orig_clean, anchor=first_diff, max_chars=max_chars
        )
        edit_slice = _slice_window_around(
            edit_clean, anchor=first_diff, max_chars=max_chars
        )

    return (
        sanitize_review_cell(orig_slice, max_chars=max_chars),
        sanitize_review_cell(edit_slice, max_chars=max_chars),
    )


def analyze_asr_and_transcript_quality(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
) -> AsrAnalysisOutput:
    """Thực thi phân tích Step 07 (`asr_analysis`) thuần túy trong RAM trên `LoadedCorpus`."""
    cer_bins = validate_cer_severity_bins(config.asr_analysis.cer_severity_bins)
    low_bound, high_bound = _validate_length_ratio_bounds(
        config.asr_analysis.extreme_length_ratio_min,
        config.asr_analysis.extreme_length_ratio_max,
    )
    edge_chars, min_df_ratio = _validate_template_config(
        config.asr_analysis.template_edge_chars,
        config.asr_analysis.template_min_doc_freq_ratio,
    )

    vectors = extract_paired_metric_vectors(corpus, config)
    vec_summary = compute_asr_vector_metrics(
        similarities=vectors.similarities,
        cer_values=vectors.cer_values,
        wer_values=vectors.wer_values,
        length_ratios=vectors.length_ratios,
        rep_orig=vectors.rep_orig_paired,
        rep_edit=vectors.rep_edit_paired,
        non_vn_orig=vectors.non_vn_orig_paired,
        non_vn_edit=vectors.non_vn_edit_paired,
        cer_bins=cer_bins,
        extreme_min=low_bound,
        extreme_max=high_bound,
    )

    template_df, _ = detect_template_candidates(
        original_texts=vectors.original_texts,
        edited_texts=vectors.edited_texts,
        row_nos=vectors.row_nos,
        edge_chars=edge_chars,
        min_doc_freq_ratio=min_df_ratio,
    )

    manual_review_tables: dict[str, pd.DataFrame] = {}
    if vectors.paired_count > 0 and config.reporting.export_manual_review_bundles:
        cer_strata = [
            classify_cer_stratum(cer_val, cer_bins) for cer_val in vectors.cer_values
        ]
        selection = select_manual_review_samples(
            record_ids=vectors.record_ids,
            row_nos=vectors.row_nos,
            cer_strata=cer_strata,
            length_ratios=vectors.length_ratios,
            extreme_min=low_bound,
            extreme_max=high_bound,
            per_stratum=config.sampling.manual_review_per_stratum,
            random_seed=config.sampling.random_seed,
        )
        index_by_id = {rid: idx for idx, rid in enumerate(vectors.record_ids)}
        max_excerpt = config.sampling.max_manual_review_excerpt_chars
        review_rows: list[dict[str, Any]] = []
        for sample_no, rid in enumerate(selection.selected_record_ids, start=1):
            pos = index_by_id[rid]
            orig_ex, edit_ex = build_aligned_excerpts(
                vectors.original_texts[pos],
                vectors.edited_texts[pos],
                max_chars=max_excerpt,
            )
            review_rows.append(
                {
                    "sample_no": sample_no,
                    "row_no": vectors.row_nos[pos],
                    "original_excerpt": orig_ex,
                    "edited_excerpt": edit_ex,
                    "review_decision": "",
                    "review_note": "",
                }
            )
        manual_review_tables[ASR_MANUAL_REVIEW_TABLE_NAME] = pd.DataFrame(
            review_rows, columns=list(ASR_MANUAL_REVIEW_COLUMNS)
        )

    result = AsrAnalysisResult(
        paired_transcript_count=vectors.paired_count,
        cer_proxy_stats=vec_summary.cer_stats,
        wer_proxy_stats=vec_summary.wer_stats,
        length_ratio_stats=vec_summary.length_ratio_stats,
        cer_stratum_counts=vec_summary.cer_stratum_counts,
        extreme_length_ratio_count=vec_summary.extreme_count,
        repetition_diff_median=vec_summary.repetition_diff_median,
        non_vn_diff_median=vec_summary.non_vn_diff_median,
        template_candidate_count=len(template_df),
        is_screening_signal_only=True,
    )

    return AsrAnalysisOutput(
        result=result,
        divergence_summary_df=vec_summary.divergence_summary_df,
        template_patterns_df=template_df,
        manual_review_tables=manual_review_tables,
    )
