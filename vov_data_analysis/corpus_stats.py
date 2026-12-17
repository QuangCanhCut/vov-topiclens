"""Thống kê kho dữ liệu, ma trận hiện diện/khả dụng, cờ chất lượng và eligibility (Step 04).

Nhiệm vụ của file này:
- Tách bạch rõ ba lớp: (1) trạng thái collector từ Giai đoạn 01, (2) sự hiện diện file
  trên đĩa (`has_original_docx`, `has_edited_docx`, `has_audio`) trong ma trận 8 tổ hợp `000`–`111`,
  và (3) khả năng sử dụng transcript (`both_usable`, `original_only`, `edited_only`,
  `neither_usable`) chéo với `has_audio` trong cùng `record_id`.
- Đối chiếu nhất quán giữa dữ liệu bản ghi và `SummaryReport` từ Giai đoạn 02 (số lượng
  bản ghi, số cụm, thống kê từng phương thức, `quality_flag_counts`, `has_paired_transcripts`).
- Tính tần suất và ma trận đồng xuất hiện 28 `QualityFlag` ở hai cấp (bản ghi và cụm) bằng
  số nguyên `int64` để tránh tràn số.
- Lập danh sách rà soát 100% hợp duy nhất các bản ghi mang cờ `too_short_*` và
  `high_non_vn_ratio_*` (`quality_anomaly_review`) có giới hạn trích đoạn và chống công thức
  bảng tính, tách riêng trong `manual_review_tables`.
- Tính eligibility cho 5 nhánh nghiên cứu (`eda_usable`, `topic_discovery_clusters`,
  `paired_asr_robustness`, `audio_multimodal_candidates`, `gold_silver_pool_clusters`) ở cả
  hai đơn vị `record` và `cluster`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import pandas as pd

from vov_data_analysis.config import AnalysisConfig
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.schemas import CorpusStatsResult
from vov_data_preprocessing.schemas import (
    FileStateSummary,
    ProcessedRecord,
    QualityFlag,
    SummaryReport,
    make_record_id,
)

MODALITY_PRESENCE_CODES: tuple[str, ...] = (
    "000",
    "001",
    "010",
    "011",
    "100",
    "101",
    "110",
    "111",
)

TEXT_USABILITY_GROUPS: tuple[str, ...] = (
    "both_usable",
    "original_only",
    "edited_only",
    "neither_usable",
)

TEXT_USABILITY_BY_AUDIO_KEYS: tuple[str, ...] = tuple(
    f"{group}__audio_{'true' if has_audio else 'false'}"
    for group in TEXT_USABILITY_GROUPS
    for has_audio in (True, False)
)

COLLECTOR_MODALITIES: tuple[str, ...] = ("original", "edited", "audio")
COLLECTOR_STATUS_ORDER: tuple[str, ...] = ("ok", "unavailable", "error", "missing")

ALL_QUALITY_FLAGS: tuple[QualityFlag, ...] = tuple(QualityFlag)

COVERAGE_RATIO_KEYS: tuple[str, ...] = (
    "has_original_docx",
    "has_edited_docx",
    "has_audio",
    "has_paired_transcripts",
    "has_usable_original",
    "has_usable_edited",
    "has_any_usable_text",
)

ELIGIBILITY_TASK_SPECS: tuple[tuple[str, Literal["record", "cluster"]], ...] = (
    ("eda_usable", "record"),
    ("topic_discovery_clusters", "cluster"),
    ("paired_asr_robustness", "record"),
    ("audio_multimodal_candidates", "record"),
    ("gold_silver_pool_clusters", "cluster"),
)

MODALITY_MATRIX_COLUMNS: tuple[str, ...] = (
    "presence_code",
    "has_original_docx",
    "has_edited_docx",
    "has_audio",
    "record_count",
    "total_records",
    "record_ratio",
)

USABILITY_MATRIX_COLUMNS: tuple[str, ...] = (
    "text_usability_group",
    "has_audio",
    "record_count",
    "total_records",
    "record_ratio",
)

QUALITY_FLAGS_COLUMNS: tuple[str, ...] = (
    "flag_i",
    "flag_j",
    "record_count",
    "total_records",
    "record_ratio",
    "cluster_count",
    "total_clusters",
    "cluster_ratio",
)

ELIGIBILITY_COLUMNS: tuple[str, ...] = (
    "task",
    "primary_unit",
    "record_count",
    "total_records",
    "record_ratio",
    "cluster_count",
    "total_clusters",
    "cluster_ratio",
)

QUALITY_ANOMALY_REVIEW_COLUMNS: tuple[str, ...] = (
    "record_id",
    "duplicate_cluster_id",
    "too_short_original",
    "too_short_edited",
    "high_non_vn_ratio_original",
    "high_non_vn_ratio_edited",
    "char_count_original",
    "char_count_edited",
    "original_excerpt",
    "edited_excerpt",
    "reviewer_decision",
    "reviewer_notes",
)

QUALITY_ANOMALY_REVIEW_TABLE_KEY = "quality_anomaly_review"

_TOO_SHORT_FLAGS = frozenset(
    {QualityFlag.TOO_SHORT_ORIGINAL, QualityFlag.TOO_SHORT_EDITED}
)
_HIGH_NON_VN_FLAGS = frozenset(
    {QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL, QualityFlag.HIGH_NON_VN_RATIO_EDITED}
)
_FORMULA_PREFIX_CHARS = frozenset({"=", "+", "-", "@"})

ALLOWED_CORPUS_STATS_ERROR_CODES: frozenset[str] = frozenset(
    {
        "duplicate_record_identity",
        "invalid_analysis_config",
        "invalid_audio_extraction_state",
        "invalid_collector_status",
        "invalid_corpus_container",
        "invalid_processed_record",
        "modality_presence_state_mismatch",
        "paired_transcripts_mismatch",
        "record_id_mismatch",
        "summary_cluster_count_mismatch",
        "summary_marginal_mismatch",
        "summary_modality_mismatch",
        "summary_modality_missing",
        "summary_quality_flag_mismatch",
        "summary_record_count_mismatch",
    }
)


class CorpusStatsError(ValueError):
    """Lỗi vi phạm hợp đồng dữ liệu hoặc đối chiếu summary của Step 04 (không lộ dữ liệu nguồn)."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(f"[{error_code}] {message}")


@dataclass(frozen=True)
class CorpusAnalysisOutput:
    """Đầu ra chuẩn hóa của module `corpus_stats.py` theo `architecture.md` mục 4.5."""

    result: CorpusStatsResult
    modality_matrix_df: pd.DataFrame
    usability_matrix_df: pd.DataFrame
    quality_flag_cooccurrence_df: pd.DataFrame
    eligibility_df: pd.DataFrame
    manual_review_tables: dict[str, pd.DataFrame]


@dataclass(frozen=True)
class _ClassifiedRecord:
    """Thông tin phân loại chuẩn hóa một lần cho mỗi `ProcessedRecord`."""

    record: ProcessedRecord
    presence_code: str
    usability_group: str
    usability_audio_key: str
    orig_usable: bool
    edited_usable: bool
    both_usable: bool
    any_usable: bool
    flag_set: frozenset[QualityFlag]


@dataclass(frozen=True)
class _ModalityAccumulator:
    """Bộ đếm tổng hợp cho một phương thức để đối chiếu với `ModalitySummary`."""

    collector_counts: dict[str, int]
    file_exists_count: int
    integrity_passed_count: int
    extraction_succeeded_count: int


def _safe_ratio(numerator: int, denominator: int) -> float | None:
    """Tính tỷ lệ không làm tròn trong `[0, 1]`; trả về `None` khi mẫu số bằng `0`."""
    if denominator <= 0:
        return None
    return float(numerator) / float(denominator)


def _validate_inputs(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
) -> tuple[tuple[ProcessedRecord, ...], SummaryReport]:
    """Kiểm định container `corpus` và `config` mà không sửa đổi dữ liệu đầu vào."""
    if not isinstance(config, AnalysisConfig):
        raise CorpusStatsError(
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
        raise CorpusStatsError(
            "invalid_corpus_container",
            "corpus must provide records and summary_report.",
        )

    if not isinstance(summary_report, SummaryReport):
        raise CorpusStatsError(
            "invalid_corpus_container",
            "corpus.summary_report must be a SummaryReport instance.",
        )
    if not isinstance(raw_records, Sequence) or isinstance(
        raw_records, (str, bytes, bytearray)
    ):
        raise CorpusStatsError(
            "invalid_corpus_container",
            "corpus.records must be a sequence of ProcessedRecord instances.",
        )

    validated: list[ProcessedRecord] = []
    for rec in raw_records:
        if not isinstance(rec, ProcessedRecord):
            raise CorpusStatsError(
                "invalid_processed_record",
                "Every element in corpus.records must be a ProcessedRecord instance.",
            )
        validated.append(rec)

    return tuple(validated), summary_report


def _is_variant_usable(
    has_file: bool,
    state: FileStateSummary,
    text: str | None,
    *,
    skip_sha256_allowed: bool,
) -> bool:
    """Xác định một biến thể transcript (`original`/`edited`) có sử dụng được hay không."""
    if not has_file or not state.file_exists:
        return False
    if not skip_sha256_allowed and not state.integrity_passed:
        return False
    if state.extraction_succeeded is not True:
        return False
    return isinstance(text, str) and bool(text.strip())


def _classify_single_record(
    rec: ProcessedRecord,
    *,
    skip_sha256_allowed: bool,
) -> _ClassifiedRecord:
    """Phân loại đơn nhất một `ProcessedRecord` và kiểm tra bất biến trường nguồn."""
    if rec.record_id != make_record_id(rec.local_key):
        raise CorpusStatsError(
            "record_id_mismatch",
            "Record ID does not match expected 'rec_<local_key>' format.",
        )
    if (
        rec.has_original_docx != rec.original_state.file_exists
        or rec.has_edited_docx != rec.edited_state.file_exists
        or rec.has_audio != rec.audio_state.file_exists
    ):
        raise CorpusStatsError(
            "modality_presence_state_mismatch",
            "has_* flags must match corresponding *.file_exists states.",
        )
    if rec.audio_state.extraction_succeeded is not None:
        raise CorpusStatsError(
            "invalid_audio_extraction_state",
            "audio_state.extraction_succeeded must be None.",
        )

    for state in (rec.original_state, rec.edited_state, rec.audio_state):
        if state.collector_status not in COLLECTOR_STATUS_ORDER:
            raise CorpusStatsError(
                "invalid_collector_status",
                "Unsupported collector_status encountered in file state summary.",
            )

    orig_usable = _is_variant_usable(
        rec.has_original_docx,
        rec.original_state,
        rec.original_text,
        skip_sha256_allowed=skip_sha256_allowed,
    )
    edited_usable = _is_variant_usable(
        rec.has_edited_docx,
        rec.edited_state,
        rec.edited_text,
        skip_sha256_allowed=skip_sha256_allowed,
    )
    both_usable = orig_usable and edited_usable
    any_usable = orig_usable or edited_usable

    if rec.has_paired_transcripts != both_usable:
        raise CorpusStatsError(
            "paired_transcripts_mismatch",
            "has_paired_transcripts disagrees with record-level both_usable state.",
        )

    if both_usable:
        usability_group = "both_usable"
    elif orig_usable:
        usability_group = "original_only"
    elif edited_usable:
        usability_group = "edited_only"
    else:
        usability_group = "neither_usable"

    presence_code = (
        f"{int(rec.has_original_docx)}{int(rec.has_edited_docx)}{int(rec.has_audio)}"
    )
    usability_audio_key = (
        f"{usability_group}__audio_{'true' if rec.has_audio else 'false'}"
    )

    return _ClassifiedRecord(
        record=rec,
        presence_code=presence_code,
        usability_group=usability_group,
        usability_audio_key=usability_audio_key,
        orig_usable=orig_usable,
        edited_usable=edited_usable,
        both_usable=both_usable,
        any_usable=any_usable,
        flag_set=frozenset(rec.quality_flags),
    )


def _classify_corpus_records(
    records: Sequence[ProcessedRecord],
    summary_report: SummaryReport,
) -> tuple[list[_ClassifiedRecord], dict[str, int]]:
    """Phân loại toàn bộ bản ghi và kiểm tra trùng khóa định danh."""
    skip_sha256_allowed = bool(
        summary_report.is_trial_run and summary_report.safe_config.skip_sha256
    )
    seen_record_ids: set[str] = set()
    seen_local_keys: set[str] = set()
    classified: list[_ClassifiedRecord] = []
    cluster_ids: dict[str, int] = {}

    for rec in records:
        if rec.record_id in seen_record_ids or rec.local_key in seen_local_keys:
            raise CorpusStatsError(
                "duplicate_record_identity",
                "Duplicate record_id or local_key detected in corpus.",
            )
        seen_record_ids.add(rec.record_id)
        seen_local_keys.add(rec.local_key)

        item = _classify_single_record(rec, skip_sha256_allowed=skip_sha256_allowed)
        classified.append(item)
        cluster_ids[rec.duplicate_cluster_id] = (
            cluster_ids.get(rec.duplicate_cluster_id, 0) + 1
        )

    return classified, cluster_ids


def _aggregate_modalities_and_matrices(
    classified: Sequence[_ClassifiedRecord],
) -> tuple[
    dict[str, int],
    dict[str, int],
    dict[str, dict[str, int]],
    dict[str, _ModalityAccumulator],
    dict[str, int],
]:
    """Tổng hợp 2 ma trận, trạng thái collector 3x4 và số đếm phục vụ tỷ lệ bao phủ."""
    presence_counts: dict[str, int] = {code: 0 for code in MODALITY_PRESENCE_CODES}
    usability_counts: dict[str, int] = {key: 0 for key in TEXT_USABILITY_BY_AUDIO_KEYS}

    accumulators: dict[str, _ModalityAccumulator] = {}
    collector_status_counts: dict[str, dict[str, int]] = {}
    for modality in COLLECTOR_MODALITIES:
        status_map = {status: 0 for status in COLLECTOR_STATUS_ORDER}
        collector_status_counts[modality] = status_map
        accumulators[modality] = _ModalityAccumulator(
            collector_counts=status_map,
            file_exists_count=0,
            integrity_passed_count=0,
            extraction_succeeded_count=0,
        )

    orig_exists = 0
    edited_exists = 0
    audio_exists = 0
    orig_integrity = 0
    edited_integrity = 0
    audio_integrity = 0
    orig_extracted = 0
    edited_extracted = 0

    paired_count = 0
    usable_orig_count = 0
    usable_edited_count = 0
    any_usable_count = 0

    for item in classified:
        rec = item.record
        presence_counts[item.presence_code] += 1
        usability_counts[item.usability_audio_key] += 1

        collector_status_counts["original"][rec.original_state.collector_status] += 1
        collector_status_counts["edited"][rec.edited_state.collector_status] += 1
        collector_status_counts["audio"][rec.audio_state.collector_status] += 1

        if rec.original_state.file_exists:
            orig_exists += 1
        if rec.edited_state.file_exists:
            edited_exists += 1
        if rec.audio_state.file_exists:
            audio_exists += 1

        if rec.original_state.integrity_passed:
            orig_integrity += 1
        if rec.edited_state.integrity_passed:
            edited_integrity += 1
        if rec.audio_state.integrity_passed:
            audio_integrity += 1

        if rec.original_state.extraction_succeeded is True:
            orig_extracted += 1
        if rec.edited_state.extraction_succeeded is True:
            edited_extracted += 1

        if rec.has_paired_transcripts:
            paired_count += 1
        if item.orig_usable:
            usable_orig_count += 1
        if item.edited_usable:
            usable_edited_count += 1
        if item.any_usable:
            any_usable_count += 1

    accumulators["original"] = _ModalityAccumulator(
        collector_counts=collector_status_counts["original"],
        file_exists_count=orig_exists,
        integrity_passed_count=orig_integrity,
        extraction_succeeded_count=orig_extracted,
    )
    accumulators["edited"] = _ModalityAccumulator(
        collector_counts=collector_status_counts["edited"],
        file_exists_count=edited_exists,
        integrity_passed_count=edited_integrity,
        extraction_succeeded_count=edited_extracted,
    )
    accumulators["audio"] = _ModalityAccumulator(
        collector_counts=collector_status_counts["audio"],
        file_exists_count=audio_exists,
        integrity_passed_count=audio_integrity,
        extraction_succeeded_count=0,
    )

    coverage_numerators = {
        "has_original_docx": orig_exists,
        "has_edited_docx": edited_exists,
        "has_audio": audio_exists,
        "has_paired_transcripts": paired_count,
        "has_usable_original": usable_orig_count,
        "has_usable_edited": usable_edited_count,
        "has_any_usable_text": any_usable_count,
    }
    return (
        presence_counts,
        usability_counts,
        collector_status_counts,
        accumulators,
        coverage_numerators,
    )


def _compute_quality_flag_cooccurrence(
    classified: Sequence[_ClassifiedRecord],
    cluster_ids: Sequence[str],
) -> tuple[dict[QualityFlag, int], dict[QualityFlag, int], pd.DataFrame]:
    """Tính tần suất và ma trận đồng xuất hiện 28x28 bằng số nguyên `int64` ở 2 cấp."""
    num_records = len(classified)
    num_clusters = len(cluster_ids)
    num_flags = len(ALL_QUALITY_FLAGS)
    flag_to_col = {flag: idx for idx, flag in enumerate(ALL_QUALITY_FLAGS)}
    cluster_to_row = {cid: idx for idx, cid in enumerate(cluster_ids)}

    record_matrix = np.zeros((num_records, num_flags), dtype=np.int64)
    cluster_matrix = np.zeros((num_clusters, num_flags), dtype=np.int64)

    for rec_idx, item in enumerate(classified):
        if not item.flag_set:
            continue
        c_row = cluster_to_row[item.record.duplicate_cluster_id]
        for flag in item.flag_set:
            col = flag_to_col[flag]
            record_matrix[rec_idx, col] = 1
            cluster_matrix[c_row, col] = 1

    if num_records > 0:
        c_record = (record_matrix.T @ record_matrix).astype(np.int64, copy=False)
    else:
        c_record = np.zeros((num_flags, num_flags), dtype=np.int64)

    if num_clusters > 0:
        c_cluster = (cluster_matrix.T @ cluster_matrix).astype(np.int64, copy=False)
    else:
        c_cluster = np.zeros((num_flags, num_flags), dtype=np.int64)

    flag_counts: dict[QualityFlag, int] = {
        flag: int(c_record[idx, idx]) for idx, flag in enumerate(ALL_QUALITY_FLAGS)
    }
    flag_cluster_counts: dict[QualityFlag, int] = {
        flag: int(c_cluster[idx, idx]) for idx, flag in enumerate(ALL_QUALITY_FLAGS)
    }

    rows: list[dict[str, Any]] = []
    for i, flag_i in enumerate(ALL_QUALITY_FLAGS):
        for j, flag_j in enumerate(ALL_QUALITY_FLAGS):
            rec_cnt = int(c_record[i, j])
            clu_cnt = int(c_cluster[i, j])
            rows.append(
                {
                    "flag_i": flag_i.value,
                    "flag_j": flag_j.value,
                    "record_count": rec_cnt,
                    "total_records": num_records,
                    "record_ratio": _safe_ratio(rec_cnt, num_records),
                    "cluster_count": clu_cnt,
                    "total_clusters": num_clusters,
                    "cluster_ratio": _safe_ratio(clu_cnt, num_clusters),
                }
            )

    cooccurrence_df = pd.DataFrame(rows, columns=list(QUALITY_FLAGS_COLUMNS))
    return flag_counts, flag_cluster_counts, cooccurrence_df


def _validate_summary_consistency(
    *,
    summary_report: SummaryReport,
    total_records: int,
    total_clusters: int,
    presence_counts: dict[str, int],
    usability_counts: dict[str, int],
    accumulators: dict[str, _ModalityAccumulator],
    flag_counts: dict[QualityFlag, int],
) -> None:
    """Đối chiếu nghiêm ngặt kết quả tính từ records với `SummaryReport` của Phase 02."""
    if total_records != summary_report.total_records:
        raise CorpusStatsError(
            "summary_record_count_mismatch",
            "Record count computed from corpus does not match SummaryReport.total_records.",
        )
    if total_clusters != summary_report.deduplication.total_clusters:
        raise CorpusStatsError(
            "summary_cluster_count_mismatch",
            "Distinct duplicate_cluster_id count does not match SummaryReport.deduplication.total_clusters.",
        )

    if sum(presence_counts.values()) != total_records:
        raise CorpusStatsError(
            "summary_marginal_mismatch",
            "Modality presence matrix counts do not sum to total_records.",
        )
    if sum(usability_counts.values()) != total_records:
        raise CorpusStatsError(
            "summary_marginal_mismatch",
            "Text usability matrix counts do not sum to total_records.",
        )

    # Đối chiếu tổng biên của ma trận hiện diện với từng phương thức và tổng có audio giữa 2 ma trận.
    presence_orig_sum = sum(
        cnt for code, cnt in presence_counts.items() if code[0] == "1"
    )
    presence_edited_sum = sum(
        cnt for code, cnt in presence_counts.items() if code[1] == "1"
    )
    presence_audio_sum = sum(
        cnt for code, cnt in presence_counts.items() if code[2] == "1"
    )
    usability_audio_sum = sum(
        cnt for key, cnt in usability_counts.items() if key.endswith("__audio_true")
    )
    if (
        presence_orig_sum != accumulators["original"].file_exists_count
        or presence_edited_sum != accumulators["edited"].file_exists_count
        or presence_audio_sum != accumulators["audio"].file_exists_count
        or presence_audio_sum != usability_audio_sum
    ):
        raise CorpusStatsError(
            "summary_marginal_mismatch",
            "Marginal sums across presence and usability matrices do not match.",
        )

    for modality in COLLECTOR_MODALITIES:
        if modality not in summary_report.modalities:
            raise CorpusStatsError(
                "summary_modality_missing",
                f"SummaryReport.modalities is missing required modality {modality!r}.",
            )
        expected = summary_report.modalities[modality]  # type: ignore[index]
        acc = accumulators[modality]
        if (
            sum(acc.collector_counts.values()) != total_records
            or acc.collector_counts["ok"] != expected.manifest_ok
            or acc.collector_counts["unavailable"] != expected.manifest_unavailable
            or acc.collector_counts["error"] != expected.manifest_error
            or acc.collector_counts["missing"] != expected.manifest_missing
            or acc.file_exists_count != expected.file_exists_count
            or acc.integrity_passed_count != expected.integrity_passed_count
        ):
            raise CorpusStatsError(
                "summary_modality_mismatch",
                f"Modality counts for {modality!r} do not match SummaryReport.modalities.",
            )
        if modality == "audio":
            if expected.extraction_succeeded_count is not None:
                raise CorpusStatsError(
                    "summary_modality_mismatch",
                    "SummaryReport.modalities['audio'].extraction_succeeded_count must be None.",
                )
        elif acc.extraction_succeeded_count != expected.extraction_succeeded_count:
            raise CorpusStatsError(
                "summary_modality_mismatch",
                f"Extraction count for {modality!r} does not match SummaryReport.modalities.",
            )

    summary_flags = summary_report.quality_flag_counts
    for key in summary_flags:
        if key not in flag_counts:
            raise CorpusStatsError(
                "summary_quality_flag_mismatch",
                "SummaryReport.quality_flag_counts contains an unknown QualityFlag.",
            )
    for flag, computed_cnt in flag_counts.items():
        if summary_flags.get(flag, 0) != computed_cnt:
            raise CorpusStatsError(
                "summary_quality_flag_mismatch",
                "Computed quality_flag_counts do not match SummaryReport.quality_flag_counts.",
            )


def _sanitize_and_truncate_excerpt(text: str | None, max_chars: int) -> str:
    """Rút gọn trích đoạn trong giới hạn ký tự và trung hòa tiền tố công thức bảng tính."""
    if not isinstance(text, str):
        return ""
    collapsed = " ".join(text.split())
    if not collapsed:
        return ""
    if collapsed[0] in _FORMULA_PREFIX_CHARS:
        collapsed = f"'{collapsed}"
    if len(collapsed) <= max_chars:
        return collapsed
    if max_chars <= 3:
        return collapsed[:max_chars]
    return collapsed[: max_chars - 3] + "..."


def _build_anomaly_review_table(
    classified: Sequence[_ClassifiedRecord],
    *,
    max_excerpt_chars: int,
) -> tuple[int, int, int, pd.DataFrame]:
    """Lập danh sách 100% hợp duy nhất bản ghi có cờ `too_short_*` hoặc `high_non_vn_ratio_*`."""
    too_short_count = 0
    high_non_vn_count = 0
    union_items: list[_ClassifiedRecord] = []

    for item in classified:
        is_too_short = bool(item.flag_set & _TOO_SHORT_FLAGS)
        is_high_non_vn = bool(item.flag_set & _HIGH_NON_VN_FLAGS)
        if is_too_short:
            too_short_count += 1
        if is_high_non_vn:
            high_non_vn_count += 1
        if is_too_short or is_high_non_vn:
            union_items.append(item)

    union_items.sort(key=lambda item: item.record.record_id)
    rows: list[dict[str, Any]] = []
    for item in union_items:
        rec = item.record
        rows.append(
            {
                "record_id": rec.record_id,
                "duplicate_cluster_id": rec.duplicate_cluster_id,
                "too_short_original": QualityFlag.TOO_SHORT_ORIGINAL in item.flag_set,
                "too_short_edited": QualityFlag.TOO_SHORT_EDITED in item.flag_set,
                "high_non_vn_ratio_original": (
                    QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL in item.flag_set
                ),
                "high_non_vn_ratio_edited": (
                    QualityFlag.HIGH_NON_VN_RATIO_EDITED in item.flag_set
                ),
                "char_count_original": rec.char_count_original,
                "char_count_edited": rec.char_count_edited,
                "original_excerpt": _sanitize_and_truncate_excerpt(
                    rec.original_text, max_excerpt_chars
                ),
                "edited_excerpt": _sanitize_and_truncate_excerpt(
                    rec.edited_text, max_excerpt_chars
                ),
                "reviewer_decision": "",
                "reviewer_notes": "",
            }
        )

    review_df = pd.DataFrame(rows, columns=list(QUALITY_ANOMALY_REVIEW_COLUMNS))
    return too_short_count, high_non_vn_count, len(union_items), review_df


def _select_topic_preferred_text(
    item: _ClassifiedRecord,
    *,
    text_preference: Literal["edited_first", "original_first"],
) -> str | None:
    """Chọn văn bản khả dụng theo cấu hình `topic_discovery.text_preference`."""
    rec = item.record
    if text_preference == "edited_first":
        if item.edited_usable and rec.edited_text is not None:
            return rec.edited_text
        if item.orig_usable and rec.original_text is not None:
            return rec.original_text
        return None
    if item.orig_usable and rec.original_text is not None:
        return rec.original_text
    if item.edited_usable and rec.edited_text is not None:
        return rec.edited_text
    return None


def _is_record_eligible_for_task(
    item: _ClassifiedRecord,
    *,
    task: str,
    text_preference: Literal["edited_first", "original_first"],
    min_char_length: int,
) -> bool:
    """Đánh giá một bản ghi có đạt điều kiện của từng nhánh nghiên cứu ở Step 04 hay không."""
    rec = item.record
    if task == "eda_usable":
        return item.any_usable
    if task == "topic_discovery_clusters":
        chosen = _select_topic_preferred_text(item, text_preference=text_preference)
        return chosen is not None and len(chosen.strip()) >= min_char_length
    if task == "paired_asr_robustness":
        return rec.has_paired_transcripts and item.both_usable
    if task == "audio_multimodal_candidates":
        return (
            item.any_usable
            and rec.has_audio
            and rec.audio_state.file_exists
            and rec.audio_state.integrity_passed
        )
    if task == "gold_silver_pool_clusters":
        return item.any_usable
    raise ValueError(f"Unsupported eligibility task: {task!r}")


def _compute_eligibility(
    classified: Sequence[_ClassifiedRecord],
    *,
    config: AnalysisConfig,
    total_records: int,
    total_clusters: int,
) -> tuple[dict[str, int], pd.DataFrame]:
    """Tính bảng eligibility theo 5 nhánh, giữ đủ cả đơn vị `record` lẫn `cluster`."""
    text_pref = config.topic_discovery.text_preference
    min_chars = config.topic_discovery.min_char_length

    eligibility_counts: dict[str, int] = {}
    rows: list[dict[str, Any]] = []

    for task, primary_unit in ELIGIBILITY_TASK_SPECS:
        qualifying_records = 0
        qualifying_clusters: set[str] = set()
        for item in classified:
            if _is_record_eligible_for_task(
                item,
                task=task,
                text_preference=text_pref,
                min_char_length=min_chars,
            ):
                qualifying_records += 1
                qualifying_clusters.add(item.record.duplicate_cluster_id)

        cluster_cnt = len(qualifying_clusters)
        eligibility_counts[task] = (
            qualifying_records if primary_unit == "record" else cluster_cnt
        )
        rows.append(
            {
                "task": task,
                "primary_unit": primary_unit,
                "record_count": qualifying_records,
                "total_records": total_records,
                "record_ratio": _safe_ratio(qualifying_records, total_records),
                "cluster_count": cluster_cnt,
                "total_clusters": total_clusters,
                "cluster_ratio": _safe_ratio(cluster_cnt, total_clusters),
            }
        )

    eligibility_df = pd.DataFrame(rows, columns=list(ELIGIBILITY_COLUMNS))
    return eligibility_counts, eligibility_df


def _build_modality_matrix_df(
    presence_counts: dict[str, int],
    *,
    total_records: int,
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for code in MODALITY_PRESENCE_CODES:
        cnt = presence_counts[code]
        rows.append(
            {
                "presence_code": code,
                "has_original_docx": code[0] == "1",
                "has_edited_docx": code[1] == "1",
                "has_audio": code[2] == "1",
                "record_count": cnt,
                "total_records": total_records,
                "record_ratio": _safe_ratio(cnt, total_records),
            }
        )
    return pd.DataFrame(rows, columns=list(MODALITY_MATRIX_COLUMNS))


def _build_usability_matrix_df(
    usability_counts: dict[str, int],
    *,
    total_records: int,
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for group in TEXT_USABILITY_GROUPS:
        for has_audio in (True, False):
            key = f"{group}__audio_{'true' if has_audio else 'false'}"
            cnt = usability_counts[key]
            rows.append(
                {
                    "text_usability_group": group,
                    "has_audio": has_audio,
                    "record_count": cnt,
                    "total_records": total_records,
                    "record_ratio": _safe_ratio(cnt, total_records),
                }
            )
    return pd.DataFrame(rows, columns=list(USABILITY_MATRIX_COLUMNS))


def analyze_corpus_stats(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
) -> CorpusAnalysisOutput:
    """Thực thi phân tích thống kê kho dữ liệu, thiếu dữ liệu và eligibility (Step 04)."""
    records, summary_report = _validate_inputs(corpus, config)
    classified, cluster_counts_by_id = _classify_corpus_records(records, summary_report)

    total_records = len(classified)
    sorted_cluster_ids = sorted(cluster_counts_by_id)
    total_clusters = len(sorted_cluster_ids)

    (
        presence_counts,
        usability_counts,
        collector_status_counts,
        accumulators,
        coverage_numerators,
    ) = _aggregate_modalities_and_matrices(classified)

    flag_counts, flag_cluster_counts, quality_flag_cooccurrence_df = (
        _compute_quality_flag_cooccurrence(classified, sorted_cluster_ids)
    )

    _validate_summary_consistency(
        summary_report=summary_report,
        total_records=total_records,
        total_clusters=total_clusters,
        presence_counts=presence_counts,
        usability_counts=usability_counts,
        accumulators=accumulators,
        flag_counts=flag_counts,
    )

    too_short_unique, high_non_vn_unique, anomaly_union_count, anomaly_review_df = (
        _build_anomaly_review_table(
            classified,
            max_excerpt_chars=config.sampling.max_manual_review_excerpt_chars,
        )
    )

    eligibility_counts, eligibility_df = _compute_eligibility(
        classified,
        config=config,
        total_records=total_records,
        total_clusters=total_clusters,
    )

    modality_coverage_ratios: dict[str, float | None] = {
        key: _safe_ratio(coverage_numerators[key], total_records)
        for key in COVERAGE_RATIO_KEYS
    }

    result = CorpusStatsResult(
        total_records=total_records,
        total_clusters=total_clusters,
        modality_presence_counts=presence_counts,
        text_usability_by_audio_counts=usability_counts,
        collector_status_counts=collector_status_counts,
        quality_flag_counts=flag_counts,
        quality_flag_cluster_counts=flag_cluster_counts,
        too_short_unique_count=too_short_unique,
        high_non_vn_unique_count=high_non_vn_unique,
        unique_anomaly_union_count=anomaly_union_count,
        eligibility_counts=eligibility_counts,
        modality_coverage_ratios=modality_coverage_ratios,
    )

    modality_matrix_df = _build_modality_matrix_df(
        presence_counts, total_records=total_records
    )
    usability_matrix_df = _build_usability_matrix_df(
        usability_counts, total_records=total_records
    )

    return CorpusAnalysisOutput(
        result=result,
        modality_matrix_df=modality_matrix_df,
        usability_matrix_df=usability_matrix_df,
        quality_flag_cooccurrence_df=quality_flag_cooccurrence_df,
        eligibility_df=eligibility_df,
        manual_review_tables={QUALITY_ANOMALY_REVIEW_TABLE_KEY: anomaly_review_df},
    )
