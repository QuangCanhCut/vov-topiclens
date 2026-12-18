"""Thống kê độ dài văn bản và chọn mẫu 5 lát cắt dùng chung cho Step 05 (`transcript_stats.py`).

Nhiệm vụ của file này:
- Cung cấp bộ chọn mẫu thuần dùng chung từ `LoadedCorpus.records` (không đọc lại JSONL,
  không dùng `corpus.df`, không làm biến đổi đầu vào) theo đúng quy tắc `usable` của Step 04.
- Tạo đủ 5 lát cắt chuẩn: `record/original`, `record/edited`, `cluster_rep/original`,
  `cluster_rep/edited` và `cluster_rep/preferred` (ưu tiên `edited` usable rồi đến `original`
  usable trong từng `duplicate_cluster_id`, hòa chọn `record_id` nhỏ nhất theo thứ tự từ điển).
- Tính `DistributionSummary` (`ddof=0`, phân vị nội suy tuyến tính, `IQR = p75 - p25`) và đếm
  ngoại lệ Tukey (`< Q1 - 1.5*IQR`, `> Q3 + 1.5*IQR`) cho `char_count_*` và `word_count_*`
  (đơn vị tách bởi khoảng trắng do Phase 02 xuất).
- Bổ sung dòng CSV `word_count_pyvi` khi có spec đang bật yêu cầu `word_segmentation == "pyvi"`,
  nhập lười `pyvi` (tuyệt đối không nhập `transformers`) và phát cảnh báo sạch nếu thiếu `pyvi`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import pandas as pd

from vov_data_analysis.config import AnalysisConfig
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.schemas import (
    DistributionSummary,
    SignedDistributionSummary,
    TranscriptStatsResult,
)
from vov_data_preprocessing.schemas import (
    FileStateSummary,
    ProcessedRecord,
    SummaryReport,
    make_record_id,
)

SLICE_ORDER: tuple[
    tuple[Literal["record", "cluster_rep"], Literal["original", "edited", "preferred"]],
    ...,
] = (
    ("record", "original"),
    ("record", "edited"),
    ("cluster_rep", "original"),
    ("cluster_rep", "edited"),
    ("cluster_rep", "preferred"),
)

TRANSCRIPT_LENGTHS_COLUMNS: tuple[str, ...] = (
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
)

ALLOWED_TRANSCRIPT_STATS_ERROR_CODES: frozenset[str] = frozenset(
    {
        "duplicate_record_identity",
        "invalid_analysis_config",
        "invalid_corpus_container",
        "invalid_numeric_value",
        "invalid_processed_record",
        "record_id_mismatch",
    }
)


class TranscriptStatsError(ValueError):
    """Lỗi vi phạm hợp đồng dữ liệu đầu vào của `transcript_stats.py` (không rò rỉ dữ liệu)."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(f"[{error_code}] {message}")


@dataclass(frozen=True)
class TranscriptSample:
    """Một bản ghi/biến thể usable đã chuẩn hóa cho các module Step 05."""

    record_id: str
    duplicate_cluster_id: str
    variant: Literal["original", "edited"]
    text: str
    char_count: int
    word_count: int


@dataclass(frozen=True)
class TranscriptSlice:
    """Một lát cắt phân tích gồm mẫu đầu vào, số dùng được, số loại và danh sách mẫu."""

    scope: Literal["record", "cluster_rep"]
    variant: Literal["original", "edited", "preferred"]
    n_input: int
    n_usable: int
    n_excluded: int
    samples: tuple[TranscriptSample, ...]


@dataclass(frozen=True)
class TranscriptStatsOutput:
    """Đầu ra chuẩn hóa của `analyze_transcript_lengths` (không ghi đĩa trong module)."""

    result: TranscriptStatsResult
    transcript_lengths_df: pd.DataFrame
    warnings: tuple[str, ...] = ()


def validate_corpus_and_config(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
) -> tuple[tuple[ProcessedRecord, ...], SummaryReport]:
    """Kiểm định container `corpus` và `config` mà không đọc lại JSONL hay sửa dữ liệu."""
    if not isinstance(config, AnalysisConfig):
        raise TranscriptStatsError(
            "invalid_analysis_config",
            "config must be a validated AnalysisConfig instance.",
        )

    if isinstance(corpus, LoadedCorpus):
        raw_records: Any = corpus.records
        summary_report: Any = corpus.summary_report
    elif hasattr(corpus, "records") and hasattr(corpus, "summary_report"):
        raw_records = corpus.records
        summary_report = corpus.summary_report
    else:
        raise TranscriptStatsError(
            "invalid_corpus_container",
            "corpus must provide records and summary_report.",
        )

    if not isinstance(summary_report, SummaryReport):
        raise TranscriptStatsError(
            "invalid_corpus_container",
            "corpus.summary_report must be a SummaryReport instance.",
        )
    if not isinstance(raw_records, Sequence) or isinstance(
        raw_records, (str, bytes, bytearray)
    ):
        raise TranscriptStatsError(
            "invalid_corpus_container",
            "corpus.records must be a sequence of ProcessedRecord instances.",
        )

    validated: list[ProcessedRecord] = []
    seen_record_ids: set[str] = set()
    seen_local_keys: set[str] = set()
    for rec in raw_records:
        if not isinstance(rec, ProcessedRecord):
            raise TranscriptStatsError(
                "invalid_processed_record",
                "Every element in corpus.records must be a ProcessedRecord instance.",
            )
        if rec.record_id != make_record_id(rec.local_key):
            raise TranscriptStatsError(
                "record_id_mismatch",
                "Record ID does not match expected 'rec_<local_key>' format.",
            )
        if rec.record_id in seen_record_ids or rec.local_key in seen_local_keys:
            raise TranscriptStatsError(
                "duplicate_record_identity",
                "Duplicate record_id or local_key detected in corpus.",
            )
        seen_record_ids.add(rec.record_id)
        seen_local_keys.add(rec.local_key)
        validated.append(rec)

    return tuple(validated), summary_report


def is_variant_usable(
    has_file: bool,
    state: FileStateSummary,
    text: str | None,
    *,
    skip_sha256_allowed: bool,
) -> bool:
    """Xác định một biến thể transcript (`original`/`edited`) có sử dụng được hay không (quy tắc Step 04)."""
    if not has_file or not state.file_exists:
        return False
    if not skip_sha256_allowed and not state.integrity_passed:
        return False
    if state.extraction_succeeded is not True:
        return False
    return isinstance(text, str) and bool(text.strip())


def build_transcript_slices(
    corpus: LoadedCorpus,
) -> dict[
    tuple[Literal["record", "cluster_rep"], Literal["original", "edited", "preferred"]],
    TranscriptSlice,
]:
    """Tạo 5 lát cắt chuẩn (`record/*`, `cluster_rep/*`) với thứ tự tất định độc lập thứ tự đầu vào."""
    if isinstance(corpus, LoadedCorpus):
        raw_records = corpus.records
        summary_report = corpus.summary_report
    else:
        raw_records = corpus.records
        summary_report = corpus.summary_report

    skip_sha256_allowed = bool(
        summary_report.is_trial_run and summary_report.safe_config.skip_sha256
    )

    sorted_records = sorted(raw_records, key=lambda rec: rec.record_id)
    n_records = len(sorted_records)

    rec_orig_samples: list[TranscriptSample] = []
    rec_edit_samples: list[TranscriptSample] = []
    by_cluster: dict[str, list[tuple[ProcessedRecord, bool, bool]]] = {}

    for rec in sorted_records:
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
        if orig_ok and rec.original_text is not None:
            rec_orig_samples.append(
                TranscriptSample(
                    record_id=rec.record_id,
                    duplicate_cluster_id=rec.duplicate_cluster_id,
                    variant="original",
                    text=rec.original_text,
                    char_count=int(rec.char_count_original),
                    word_count=int(rec.word_count_original),
                )
            )
        if edit_ok and rec.edited_text is not None:
            rec_edit_samples.append(
                TranscriptSample(
                    record_id=rec.record_id,
                    duplicate_cluster_id=rec.duplicate_cluster_id,
                    variant="edited",
                    text=rec.edited_text,
                    char_count=int(rec.char_count_edited),
                    word_count=int(rec.word_count_edited),
                )
            )
        by_cluster.setdefault(rec.duplicate_cluster_id, []).append(
            (rec, orig_ok, edit_ok)
        )

    sorted_cluster_ids = sorted(by_cluster)
    n_clusters = len(sorted_cluster_ids)
    clu_orig_samples: list[TranscriptSample] = []
    clu_edit_samples: list[TranscriptSample] = []
    clu_pref_samples: list[TranscriptSample] = []

    for cluster_id in sorted_cluster_ids:
        members = by_cluster[cluster_id]  # Đã sắp xếp sẵn theo record_id tăng dần
        chosen_orig: TranscriptSample | None = None
        chosen_edit: TranscriptSample | None = None

        for rec, orig_ok, edit_ok in members:
            if chosen_orig is None and orig_ok and rec.original_text is not None:
                chosen_orig = TranscriptSample(
                    record_id=rec.record_id,
                    duplicate_cluster_id=rec.duplicate_cluster_id,
                    variant="original",
                    text=rec.original_text,
                    char_count=int(rec.char_count_original),
                    word_count=int(rec.word_count_original),
                )
            if chosen_edit is None and edit_ok and rec.edited_text is not None:
                chosen_edit = TranscriptSample(
                    record_id=rec.record_id,
                    duplicate_cluster_id=rec.duplicate_cluster_id,
                    variant="edited",
                    text=rec.edited_text,
                    char_count=int(rec.char_count_edited),
                    word_count=int(rec.word_count_edited),
                )
            if chosen_orig is not None and chosen_edit is not None:
                break

        if chosen_orig is not None:
            clu_orig_samples.append(chosen_orig)
        if chosen_edit is not None:
            clu_edit_samples.append(chosen_edit)
        if chosen_edit is not None:
            clu_pref_samples.append(chosen_edit)
        elif chosen_orig is not None:
            clu_pref_samples.append(chosen_orig)

    return {
        ("record", "original"): TranscriptSlice(
            scope="record",
            variant="original",
            n_input=n_records,
            n_usable=len(rec_orig_samples),
            n_excluded=n_records - len(rec_orig_samples),
            samples=tuple(rec_orig_samples),
        ),
        ("record", "edited"): TranscriptSlice(
            scope="record",
            variant="edited",
            n_input=n_records,
            n_usable=len(rec_edit_samples),
            n_excluded=n_records - len(rec_edit_samples),
            samples=tuple(rec_edit_samples),
        ),
        ("cluster_rep", "original"): TranscriptSlice(
            scope="cluster_rep",
            variant="original",
            n_input=n_clusters,
            n_usable=len(clu_orig_samples),
            n_excluded=n_clusters - len(clu_orig_samples),
            samples=tuple(clu_orig_samples),
        ),
        ("cluster_rep", "edited"): TranscriptSlice(
            scope="cluster_rep",
            variant="edited",
            n_input=n_clusters,
            n_usable=len(clu_edit_samples),
            n_excluded=n_clusters - len(clu_edit_samples),
            samples=tuple(clu_edit_samples),
        ),
        ("cluster_rep", "preferred"): TranscriptSlice(
            scope="cluster_rep",
            variant="preferred",
            n_input=n_clusters,
            n_usable=len(clu_pref_samples),
            n_excluded=n_clusters - len(clu_pref_samples),
            samples=tuple(clu_pref_samples),
        ),
    }


def _compute_numeric_stats_dict(values: Sequence[int | float]) -> dict[str, Any] | None:
    if not values:
        return None
    cleaned: list[float] = []
    for item in values:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise TranscriptStatsError(
                "invalid_numeric_value",
                "Distribution values must be finite numbers, not booleans.",
            )
        fval = float(item)
        if not math.isfinite(fval):
            raise TranscriptStatsError(
                "invalid_numeric_value",
                "Distribution values must not contain NaN or Inf.",
            )
        cleaned.append(fval)

    arr = np.asarray(cleaned, dtype=np.float64)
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


def compute_distribution_summary(
    values: Sequence[int | float],
) -> DistributionSummary | None:
    """Tính tóm tắt phân bố chuẩn (`ddof=0`, phân vị tuyến tính); dãy rỗng trả `None`."""
    payload = _compute_numeric_stats_dict(values)
    if payload is None:
        return None
    return DistributionSummary(**payload)


def compute_signed_distribution_summary(
    values: Sequence[int | float],
) -> SignedDistributionSummary | None:
    """Tính tóm tắt phân bố cho đại lượng có dấu (`ddof=0`, phân vị tuyến tính)."""
    payload = _compute_numeric_stats_dict(values)
    if payload is None:
        return None
    return SignedDistributionSummary(**payload)


def count_tukey_outliers(
    values: Sequence[int | float],
    dist: DistributionSummary | None = None,
) -> tuple[int, int, tuple[int, ...]]:
    """Đếm ngoại lệ Tukey nghiêm ngặt (`< Q1 - 1.5*IQR`, `> Q3 + 1.5*IQR`) không chia cho `IQR`."""
    if not values:
        return 0, 0, ()
    summary = dist if dist is not None else compute_distribution_summary(values)
    if summary is None:
        return 0, 0, ()
    lower = summary.p25 - 1.5 * summary.iqr
    upper = summary.p75 + 1.5 * summary.iqr
    low_count = 0
    high_count = 0
    outlier_indices: list[int] = []
    for idx, val in enumerate(values):
        fval = float(val)
        if fval < lower:
            low_count += 1
            outlier_indices.append(idx)
        elif fval > upper:
            high_count += 1
            outlier_indices.append(idx)
    return low_count, high_count, tuple(outlier_indices)


def _needs_pyvi_for_transcript_stats(config: AnalysisConfig) -> bool:
    return any(
        spec.enabled and spec.word_segmentation == "pyvi"
        for spec in config.token_analysis.models
    )


def _load_pyvi_tokenizer() -> Any:
    """Nhập lười `pyvi.ViTokenizer` phục vụ đếm từ tiếng Việt tùy chọn."""
    from pyvi import ViTokenizer as vi_tokenizer

    if vi_tokenizer is None or not callable(getattr(vi_tokenizer, "tokenize", None)):
        raise ImportError("pyvi.ViTokenizer.tokenize is unavailable.")
    return vi_tokenizer


def _build_transcript_lengths_row(
    slice_obj: TranscriptSlice,
    *,
    metric: Literal["char_count", "word_count_whitespace", "word_count_pyvi"],
    values: Sequence[int],
) -> tuple[dict[str, Any], DistributionSummary | None, tuple[int, ...]]:
    dist = compute_distribution_summary(values)
    if dist is None:
        return (
            {
                "scope": slice_obj.scope,
                "variant": slice_obj.variant,
                "metric": metric,
                "n_input": slice_obj.n_input,
                "n_usable": slice_obj.n_usable,
                "n_measured": 0,
                "n_excluded": slice_obj.n_excluded,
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
                "outlier_low_count": None,
                "outlier_high_count": None,
            },
            None,
            (),
        )

    low_cnt, high_cnt, outlier_indices = count_tukey_outliers(values, dist)
    return (
        {
            "scope": slice_obj.scope,
            "variant": slice_obj.variant,
            "metric": metric,
            "n_input": slice_obj.n_input,
            "n_usable": slice_obj.n_usable,
            "n_measured": dist.count,
            "n_excluded": slice_obj.n_excluded,
            "mean": dist.mean,
            "std": dist.std,
            "min": dist.min,
            "p10": dist.p10,
            "p25": dist.p25,
            "p50": dist.p50,
            "p75": dist.p75,
            "p90": dist.p90,
            "p95": dist.p95,
            "p99": dist.p99,
            "max": dist.max,
            "iqr": dist.iqr,
            "outlier_low_count": low_cnt,
            "outlier_high_count": high_cnt,
        },
        dist,
        outlier_indices,
    )


def analyze_transcript_lengths(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
) -> TranscriptStatsOutput:
    """Phân tích độ dài ký tự, đơn vị khoảng trắng và tùy chọn PyVi trên 5 lát cắt chuẩn."""
    validate_corpus_and_config(corpus, config)
    slices = build_transcript_slices(corpus)

    rows: list[dict[str, Any]] = []
    summaries: dict[tuple[str, str, str], DistributionSummary | None] = {}
    outlier_record_ids: set[str] = set()
    warnings: list[str] = []

    for scope, variant in SLICE_ORDER:
        slice_obj = slices[(scope, variant)]
        char_values = [sample.char_count for sample in slice_obj.samples]
        word_values = [sample.word_count for sample in slice_obj.samples]

        for metric_name, metric_values in (
            ("char_count", char_values),
            ("word_count_whitespace", word_values),
        ):
            row, dist, outlier_indices = _build_transcript_lengths_row(
                slice_obj,
                metric=metric_name,  # type: ignore[arg-type]
                values=metric_values,
            )
            rows.append(row)
            summaries[(scope, variant, metric_name)] = dist
            if scope == "record":
                for idx in outlier_indices:
                    outlier_record_ids.add(slice_obj.samples[idx].record_id)

    if _needs_pyvi_for_transcript_stats(config):
        try:
            vi_tokenizer = _load_pyvi_tokenizer()
        except (ImportError, OSError, RuntimeError):
            warnings.append("pyvi_unavailable_for_transcript_stats")
        else:
            pyvi_cache: dict[tuple[str, str], int] = {}
            for scope, variant in SLICE_ORDER:
                slice_obj = slices[(scope, variant)]
                pyvi_values: list[int] = []
                for sample in slice_obj.samples:
                    cache_key = (sample.record_id, sample.variant)
                    if cache_key not in pyvi_cache:
                        segmented = vi_tokenizer.tokenize(sample.text)
                        if not isinstance(segmented, str):
                            raise TranscriptStatsError(
                                "invalid_numeric_value",
                                "PyVi tokenizer must return a string.",
                            )
                        pyvi_cache[cache_key] = len(segmented.split())
                    pyvi_values.append(pyvi_cache[cache_key])
                row, _, _ = _build_transcript_lengths_row(
                    slice_obj,
                    metric="word_count_pyvi",
                    values=pyvi_values,
                )
                rows.append(row)

    df = pd.DataFrame(rows, columns=list(TRANSCRIPT_LENGTHS_COLUMNS))
    result = TranscriptStatsResult(
        original_char_stats=summaries[("record", "original", "char_count")],
        edited_char_stats=summaries[("record", "edited", "char_count")],
        original_word_stats=summaries[("record", "original", "word_count_whitespace")],
        edited_word_stats=summaries[("record", "edited", "word_count_whitespace")],
        cluster_rep_char_stats=summaries[("cluster_rep", "preferred", "char_count")],
        cluster_rep_word_stats=summaries[
            ("cluster_rep", "preferred", "word_count_whitespace")
        ],
        word_segmentation_mode="whitespace",
        outlier_record_count=len(outlier_record_ids),
    )

    return TranscriptStatsOutput(
        result=result,
        transcript_lengths_df=df,
        warnings=tuple(warnings),
    )
