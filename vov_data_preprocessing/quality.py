"""Căn chỉnh cặp `original` ↔ `edited` theo `local_key` và tính chỉ số chất lượng (Giai đoạn 02 — Bước 5).

Nhiệm vụ của file này:
- Căn chỉnh hai bản transcript đã chuẩn hóa của cùng một bản tin theo `local_key` từ `NormalizedRecord`
  (không ghép theo vị trí hay tiêu đề, không mở lại DOCX/audio, không làm mất bản ghi thiếu).
- Phân biệt rõ văn bản hiển thị `B_i = *_basic_text` (dùng cho `char_count_*` và `word_count_*`) với
  văn bản thực `X_i = *_effective_basic_text` nếu khác `None`, ngược lại `B_i` (dùng cho tỷ lệ lặp,
  tỷ lệ ký tự bất thường và cả 4 chỉ số so sánh cặp nhằm tránh sai lệch do `table_cell_separator`).
- Tính đối xứng cho `original` và `edited`: `char_count_*`, `word_count_*`,
  `word_repetition_ratio_*` (lặp khối 1..3 token liền kề), `non_vietnamese_char_ratio_*`.
- Khi cả hai bản đều dùng được (`has_paired_transcripts=True`), tính 4 chỉ số cặp với `edited` làm
  reference và `original` làm hypothesis: `pair_char_similarity`, `pair_cer_proxy`, `pair_wer_proxy`,
  `pair_length_ratio` (trả `None` khi thiếu hoặc rỗng một phía; không gán 0 thay cho `None`).
- Cập nhật đúng 4 cờ Bước 5 (`HIGH_REPETITION_*`, `HIGH_NON_VN_RATIO_*`) theo ngưỡng cấu hình
  (`ratio > threshold`), giữ nguyên toàn bộ cờ Bước 2–4 và trạng thái lượt chạy.
"""

from __future__ import annotations

import logging
import math
import string
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from vov_data_preprocessing.config import PreprocessingConfig
from vov_data_preprocessing.docx_extractor import DocxKind, DocxOutcome, DocxSkipReason
from vov_data_preprocessing.io_manifest import CompletionStatus, ExistingCategoryReason
from vov_data_preprocessing.normalizer import NormalizationResult, NormalizedRecord
from vov_data_preprocessing.schemas import (
    FileVerificationState,
    QualityFlag,
    _validate_local_key,
    make_record_id,
)

LOGGER = logging.getLogger(__name__)

PairAlignmentCategory = Literal[
    "both_usable",
    "original_only",
    "edited_only",
    "neither_usable",
]

_STEP5_RECOMPUTED_FLAGS = frozenset(
    {
        QualityFlag.HIGH_REPETITION_ORIGINAL,
        QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL,
        QualityFlag.HIGH_REPETITION_EDITED,
        QualityFlag.HIGH_NON_VN_RATIO_EDITED,
    }
)

_REPETITION_FLAG_BY_KIND: dict[DocxKind, QualityFlag] = {
    "original": QualityFlag.HIGH_REPETITION_ORIGINAL,
    "edited": QualityFlag.HIGH_REPETITION_EDITED,
}
_NON_VN_FLAG_BY_KIND: dict[DocxKind, QualityFlag] = {
    "original": QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL,
    "edited": QualityFlag.HIGH_NON_VN_RATIO_EDITED,
}

# Tập ký tự chữ cái tiếng Việt + ASCII hợp lệ, dựng một lần tại thời điểm import.
_VIETNAMESE_BASE_VOWELS = "aăâeêioôơuưy"
_VIETNAMESE_TONES = ("", "\u0300", "\u0301", "\u0309", "\u0303", "\u0323")
_ALLOWED_LETTERS: frozenset[str] = frozenset(
    set(string.ascii_letters)
    | {"Đ", "đ"}
    | {
        unicodedata.normalize("NFC", vowel + tone)
        for vowel in (_VIETNAMESE_BASE_VOWELS + _VIETNAMESE_BASE_VOWELS.upper())
        for tone in _VIETNAMESE_TONES
    }
)
ALLOWED_EXTRA_SYMBOLS: frozenset[str] = frozenset({"°", "²", "³"})
_ALLOWED_UNICODE_CATEGORIES = frozenset({"Nd", "Sc", "Sm"})


class QualityContractError(ValueError):
    """Lỗi vi phạm hợp đồng dữ liệu Bước 4 -> Bước 5 đã làm sạch (không lộ nội dung/đường dẫn)."""


class TranscriptQualityMetrics(BaseModel):
    """Bốn chỉ số chất lượng đơn bản ghi cho một transcript (`original` hoặc `edited`)."""

    model_config = ConfigDict(extra="forbid")

    char_count: int = Field(..., ge=0)
    word_count: int = Field(..., ge=0)
    word_repetition_ratio: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )
    non_vietnamese_char_ratio: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )


class PairQualityMetrics(BaseModel):
    """Bốn chỉ số so sánh theo cặp `original` ↔ `edited` (tất cả có số hoặc tất cả `None`)."""

    model_config = ConfigDict(extra="forbid")

    pair_char_similarity: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )
    pair_cer_proxy: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    pair_wer_proxy: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    pair_length_ratio: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _validate_all_or_none(self) -> PairQualityMetrics:
        values = (
            self.pair_char_similarity,
            self.pair_cer_proxy,
            self.pair_wer_proxy,
            self.pair_length_ratio,
        )
        present_count = sum(value is not None for value in values)
        if present_count not in (0, 4):
            raise ValueError(
                "All four pair_* metrics must either all be finite numbers or all be None."
            )
        return self


class QualityAssessedRecord(BaseModel):
    """Kết quả Bước 5 mang đầy đủ dữ liệu Bước 4, 13 trường chỉ số chất lượng và cờ cập nhật."""

    model_config = ConfigDict(extra="forbid")

    line_number: int = Field(..., ge=1)
    local_key: str
    record_id: str
    title_raw: str
    title_normalized: str
    existing_category: str | None = None
    existing_category_reason: ExistingCategoryReason

    original_file: FileVerificationState
    edited_file: FileVerificationState
    audio_file: FileVerificationState

    original_raw_text: str | None = None
    original_basic_text: str | None = None
    original_effective_basic_text: str | None = None

    edited_raw_text: str | None = None
    edited_basic_text: str | None = None
    edited_effective_basic_text: str | None = None

    original_outcome: DocxOutcome
    edited_outcome: DocxOutcome
    original_skip_reason: DocxSkipReason | None = None
    edited_skip_reason: DocxSkipReason | None = None

    # 13 trường chất lượng khớp tên ProcessedRecord + phân nhóm căn chỉnh
    char_count_original: int = Field(default=0, ge=0)
    word_count_original: int = Field(default=0, ge=0)
    char_count_edited: int = Field(default=0, ge=0)
    word_count_edited: int = Field(default=0, ge=0)

    word_repetition_ratio_original: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )
    word_repetition_ratio_edited: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )
    non_vietnamese_char_ratio_original: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )
    non_vietnamese_char_ratio_edited: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )

    pair_alignment_category: PairAlignmentCategory
    has_paired_transcripts: bool
    pair_char_similarity: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )
    pair_cer_proxy: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    pair_wer_proxy: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    pair_length_ratio: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)

    quality_flags: list[QualityFlag] = Field(default_factory=list)

    @field_validator("local_key")
    @classmethod
    def _check_local_key(cls, value: str) -> str:
        return _validate_local_key(value)

    @field_validator("quality_flags")
    @classmethod
    def _check_unique_flags(cls, value: list[QualityFlag]) -> list[QualityFlag]:
        if len(value) != len(set(value)):
            raise ValueError("quality_flags must not contain duplicate entries.")
        return value

    @model_validator(mode="after")
    def _validate_record_invariants(self) -> QualityAssessedRecord:
        expected_id = make_record_id(self.local_key)
        if self.record_id != expected_id:
            raise ValueError("record_id does not match make_record_id(local_key).")
        if self.audio_file.extraction_succeeded is not None:
            raise ValueError("audio_file.extraction_succeeded must remain None.")

        pair_values = (
            self.pair_char_similarity,
            self.pair_cer_proxy,
            self.pair_wer_proxy,
            self.pair_length_ratio,
        )
        if self.has_paired_transcripts:
            if self.pair_alignment_category != "both_usable":
                raise ValueError(
                    "pair_alignment_category must be 'both_usable' when has_paired_transcripts is True."
                )
            if any(value is None for value in pair_values):
                raise ValueError(
                    "All four pair_* metrics must be populated when has_paired_transcripts is True."
                )
        else:
            if self.pair_alignment_category == "both_usable":
                raise ValueError(
                    "pair_alignment_category cannot be 'both_usable' when has_paired_transcripts is False."
                )
            if any(value is not None for value in pair_values):
                raise ValueError(
                    "All four pair_* metrics must be None when has_paired_transcripts is False."
                )

        return self


class QualityDiagnostics(BaseModel):
    """Thống kê tổng hợp sạch của lượt đo chất lượng Bước 5."""

    model_config = ConfigDict(extra="forbid")

    total_records: int = Field(default=0, ge=0)
    both_usable_count: int = Field(default=0, ge=0)
    original_only_count: int = Field(default=0, ge=0)
    edited_only_count: int = Field(default=0, ge=0)
    neither_usable_count: int = Field(default=0, ge=0)
    paired_metrics_count: int = Field(default=0, ge=0)
    records_with_flags_count: int = Field(default=0, ge=0)
    quality_flag_counts: dict[QualityFlag, int] = Field(default_factory=dict)
    is_trial_run: bool = False
    skip_sha256_used: bool = False

    @model_validator(mode="after")
    def _validate_counts(self) -> QualityDiagnostics:
        group_sum = (
            self.both_usable_count
            + self.original_only_count
            + self.edited_only_count
            + self.neither_usable_count
        )
        if group_sum != self.total_records:
            raise ValueError(
                "Sum of the four alignment category counts must equal total_records."
            )
        if self.paired_metrics_count != self.both_usable_count:
            raise ValueError("paired_metrics_count must equal both_usable_count.")
        return self


class QualityAssessmentResult(BaseModel):
    """Kết quả đầy đủ của Bước 5 cho toàn bộ một lượt chuẩn hóa từ Bước 4."""

    model_config = ConfigDict(extra="forbid")

    manifest_status: Literal["ok", "incomplete"]
    manifest_completion_status: CompletionStatus
    is_trial_run: bool
    skip_sha256_used: bool
    is_official_eligible: bool
    requires_reverification: bool
    source_manifest_sha256: str | None = None
    records: list[QualityAssessedRecord] = Field(default_factory=list)
    diagnostics: QualityDiagnostics


def _require_str(value: Any, *, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str.")
    return value


def _require_optional_str(value: Any, *, name: str) -> str | None:
    if value is not None and not isinstance(value, str):
        raise TypeError(f"{name} must be a str or None.")
    return value


def _copy_file_state(file_state: FileVerificationState) -> FileVerificationState:
    return FileVerificationState(**file_state.model_dump())


def _is_acceptable_non_ws_char(ch: str) -> bool:
    if ch == "\ufffd":
        return False
    if ch in _ALLOWED_LETTERS or ch in ALLOWED_EXTRA_SYMBOLS:
        return True
    cat = unicodedata.category(ch)
    return cat in _ALLOWED_UNICODE_CATEGORIES or cat.startswith("P")


def _strip_edge_punctuation(token: str) -> str:
    start = 0
    end = len(token)
    while start < end and unicodedata.category(token[start]).startswith("P"):
        start += 1
    while end > start and unicodedata.category(token[end - 1]).startswith("P"):
        end -= 1
    return token[start:end]


def tokenize_words(text: str) -> list[str]:
    """Tách văn bản hiển thị thành danh sách từ theo khoảng trắng (không phải subword token)."""
    _require_str(text, name="text")
    return text.split()


def compute_repetition_ratio(text: str | None) -> float | None:
    """Tính tỷ lệ vị trí token lặp liền kề cho cụm độ dài k thuộc {1, 2, 3}."""
    if text is None:
        return None
    _require_str(text, name="text")

    tokens: list[str] = []
    for raw_tok in text.split():
        cleaned = _strip_edge_punctuation(unicodedata.normalize("NFC", raw_tok.lower()))
        if cleaned:
            tokens.append(cleaned)

    n = len(tokens)
    if n < 2:
        return None

    repeated = [False] * n
    for k in (1, 2, 3):
        if 2 * k > n:
            continue
        for j in range(k, n - k + 1):
            if tokens[j - k : j] == tokens[j : j + k]:
                for pos in range(j, j + k):
                    repeated[pos] = True

    return sum(repeated) / (n - 1)


def compute_non_vietnamese_char_ratio(text: str | None) -> float | None:
    """Tính tỷ lệ ký tự không thuộc tập tiếng Việt/ASCII/số/dấu câu/ký hiệu quy ước trên tổng non-whitespace."""
    if text is None:
        return None
    _require_str(text, name="text")

    nfc = unicodedata.normalize("NFC", text)
    total_non_ws = 0
    abnormal_count = 0
    for ch in nfc:
        if ch.isspace():
            continue
        total_non_ws += 1
        if not _is_acceptable_non_ws_char(ch):
            abnormal_count += 1

    if total_non_ws == 0:
        return None
    return abnormal_count / total_non_ws


def compute_transcript_metrics(
    basic_text: str | None,
    *,
    effective_text: str | None = None,
) -> TranscriptQualityMetrics:
    """Tính 4 chỉ số đơn bản ghi: count đo trên `B_i`, hai ratio đo trên `X_i`."""
    _require_optional_str(basic_text, name="basic_text")
    _require_optional_str(effective_text, name="effective_text")

    if basic_text is None or not basic_text.strip():
        return TranscriptQualityMetrics(
            char_count=0,
            word_count=0,
            word_repetition_ratio=None,
            non_vietnamese_char_ratio=None,
        )

    display_text = basic_text
    measured_text = effective_text if effective_text is not None else display_text
    char_count = len(display_text)
    word_count = len(tokenize_words(display_text))

    if not measured_text.strip():
        return TranscriptQualityMetrics(
            char_count=char_count,
            word_count=word_count,
            word_repetition_ratio=None,
            non_vietnamese_char_ratio=None,
        )

    return TranscriptQualityMetrics(
        char_count=char_count,
        word_count=word_count,
        word_repetition_ratio=compute_repetition_ratio(measured_text),
        non_vietnamese_char_ratio=compute_non_vietnamese_char_ratio(measured_text),
    )


def compute_single_transcript_metrics(
    text: str | None,
    *,
    effective_text: str | None = None,
) -> dict[str, Any]:
    """Tính số ký tự, số từ, tỷ lệ lặp từ và tỷ lệ ký tự ngoài tiếng Việt cho một transcript."""
    return compute_transcript_metrics(text, effective_text=effective_text).model_dump()


def compute_pair_metrics(
    original_text: str | None,
    edited_text: str | None,
) -> dict[str, float | None]:
    """Tính độ tương đồng, xấp xỉ CER/WER (`edited` làm reference) và tỷ lệ độ dài theo cặp."""
    _require_optional_str(original_text, name="original_text")
    _require_optional_str(edited_text, name="edited_text")

    if (
        original_text is None
        or edited_text is None
        or not original_text.strip()
        or not edited_text.strip()
    ):
        return PairQualityMetrics().model_dump()

    # edited là reference (E), original là hypothesis (O)
    ref_chars = edited_text
    hyp_chars = original_text
    ref_tokens = ref_chars.split()
    hyp_tokens = hyp_chars.split()
    if not ref_chars or not ref_tokens:
        return PairQualityMetrics().model_dump()

    similarity = float(fuzz.ratio(ref_chars, hyp_chars, processor=None)) / 100.0
    cer_proxy = float(Levenshtein.distance(ref_chars, hyp_chars)) / len(ref_chars)
    wer_proxy = float(Levenshtein.distance(ref_tokens, hyp_tokens)) / len(ref_tokens)
    length_ratio = float(len(hyp_chars)) / len(ref_chars)

    return PairQualityMetrics(
        pair_char_similarity=similarity,
        pair_cer_proxy=cer_proxy,
        pair_wer_proxy=wer_proxy,
        pair_length_ratio=length_ratio,
    ).model_dump()


def _resolve_side_texts(
    *,
    kind: DocxKind,
    file_state: FileVerificationState,
    raw_text: str | None,
    basic_text: str | None,
    effective_basic_text: str | None,
    line_number: int,
) -> tuple[bool, str | None, str | None]:
    if file_state.extraction_succeeded is True:
        if not file_state.file_exists or raw_text is None or basic_text is None:
            LOGGER.warning(
                "Step 5 contract violation at line %d (%s): inconsistent extracted state.",
                line_number,
                kind,
            )
            raise QualityContractError(
                f"Line {line_number} ({kind}): extraction_succeeded=True requires file_exists=True and non-None raw/basic texts."
            )
        display_text = basic_text
        measured_text = (
            effective_basic_text if effective_basic_text is not None else display_text
        )
        usable = bool(display_text.strip()) and bool(measured_text.strip())
        return usable, display_text, measured_text

    if (
        raw_text is not None
        or basic_text is not None
        or effective_basic_text is not None
    ):
        LOGGER.warning(
            "Step 5 contract violation at line %d (%s): non-None text when extraction_succeeded is not True.",
            line_number,
            kind,
        )
        raise QualityContractError(
            f"Line {line_number} ({kind}): text fields must be None when extraction_succeeded is not True."
        )
    return False, None, None


def _compute_side_flags(
    *,
    kind: DocxKind,
    metrics: TranscriptQualityMetrics,
    high_repetition_threshold: float,
    high_non_vn_threshold: float,
) -> list[QualityFlag]:
    flags: list[QualityFlag] = []
    if (
        metrics.word_repetition_ratio is not None
        and math.isfinite(metrics.word_repetition_ratio)
        and metrics.word_repetition_ratio > high_repetition_threshold
    ):
        flags.append(_REPETITION_FLAG_BY_KIND[kind])
    if (
        metrics.non_vietnamese_char_ratio is not None
        and math.isfinite(metrics.non_vietnamese_char_ratio)
        and metrics.non_vietnamese_char_ratio > high_non_vn_threshold
    ):
        flags.append(_NON_VN_FLAG_BY_KIND[kind])
    return flags


def _merge_step5_flags(
    existing_flags: Sequence[QualityFlag],
    original_flags: Sequence[QualityFlag],
    edited_flags: Sequence[QualityFlag],
) -> list[QualityFlag]:
    merged: list[QualityFlag] = []
    seen: set[QualityFlag] = set()

    for flag in existing_flags:
        if flag in _STEP5_RECOMPUTED_FLAGS or flag in seen:
            continue
        seen.add(flag)
        merged.append(flag)

    for group in (original_flags, edited_flags):
        for flag in group:
            if flag not in seen:
                seen.add(flag)
                merged.append(flag)

    return merged


def assess_record_quality(
    record: NormalizedRecord,
    config: PreprocessingConfig,
) -> QualityAssessedRecord:
    """Căn chỉnh cặp `original` ↔ `edited` trong `NormalizedRecord`, đo 13 chỉ số và cập nhật 4 cờ Bước 5."""
    orig_usable, orig_b, orig_x = _resolve_side_texts(
        kind="original",
        file_state=record.original_file,
        raw_text=record.original_raw_text,
        basic_text=record.original_basic_text,
        effective_basic_text=record.original_effective_basic_text,
        line_number=record.line_number,
    )
    edited_usable, edited_b, edited_x = _resolve_side_texts(
        kind="edited",
        file_state=record.edited_file,
        raw_text=record.edited_raw_text,
        basic_text=record.edited_basic_text,
        effective_basic_text=record.edited_effective_basic_text,
        line_number=record.line_number,
    )

    orig_metrics = (
        compute_transcript_metrics(orig_b, effective_text=orig_x)
        if orig_usable
        else TranscriptQualityMetrics(char_count=0, word_count=0)
    )
    edited_metrics = (
        compute_transcript_metrics(edited_b, effective_text=edited_x)
        if edited_usable
        else TranscriptQualityMetrics(char_count=0, word_count=0)
    )

    if orig_usable and edited_usable:
        category: PairAlignmentCategory = "both_usable"
        has_paired = True
        pair_metrics = compute_pair_metrics(original_text=orig_x, edited_text=edited_x)
    elif orig_usable:
        category = "original_only"
        has_paired = False
        pair_metrics = PairQualityMetrics().model_dump()
    elif edited_usable:
        category = "edited_only"
        has_paired = False
        pair_metrics = PairQualityMetrics().model_dump()
    else:
        category = "neither_usable"
        has_paired = False
        pair_metrics = PairQualityMetrics().model_dump()

    orig_step5_flags = (
        _compute_side_flags(
            kind="original",
            metrics=orig_metrics,
            high_repetition_threshold=config.quality.high_repetition_threshold,
            high_non_vn_threshold=config.quality.high_non_vn_char_ratio_threshold,
        )
        if orig_usable
        else []
    )
    edited_step5_flags = (
        _compute_side_flags(
            kind="edited",
            metrics=edited_metrics,
            high_repetition_threshold=config.quality.high_repetition_threshold,
            high_non_vn_threshold=config.quality.high_non_vn_char_ratio_threshold,
        )
        if edited_usable
        else []
    )

    updated_flags = _merge_step5_flags(
        record.quality_flags, orig_step5_flags, edited_step5_flags
    )

    return QualityAssessedRecord(
        line_number=record.line_number,
        local_key=record.local_key,
        record_id=record.record_id,
        title_raw=record.title_raw,
        title_normalized=record.title_normalized,
        existing_category=record.existing_category,
        existing_category_reason=record.existing_category_reason,
        original_file=_copy_file_state(record.original_file),
        edited_file=_copy_file_state(record.edited_file),
        audio_file=_copy_file_state(record.audio_file),
        original_raw_text=record.original_raw_text,
        original_basic_text=record.original_basic_text,
        original_effective_basic_text=record.original_effective_basic_text,
        edited_raw_text=record.edited_raw_text,
        edited_basic_text=record.edited_basic_text,
        edited_effective_basic_text=record.edited_effective_basic_text,
        original_outcome=record.original_outcome,
        edited_outcome=record.edited_outcome,
        original_skip_reason=record.original_skip_reason,
        edited_skip_reason=record.edited_skip_reason,
        char_count_original=orig_metrics.char_count,
        word_count_original=orig_metrics.word_count,
        char_count_edited=edited_metrics.char_count,
        word_count_edited=edited_metrics.word_count,
        word_repetition_ratio_original=orig_metrics.word_repetition_ratio,
        word_repetition_ratio_edited=edited_metrics.word_repetition_ratio,
        non_vietnamese_char_ratio_original=orig_metrics.non_vietnamese_char_ratio,
        non_vietnamese_char_ratio_edited=edited_metrics.non_vietnamese_char_ratio,
        pair_alignment_category=category,
        has_paired_transcripts=has_paired,
        pair_char_similarity=pair_metrics["pair_char_similarity"],
        pair_cer_proxy=pair_metrics["pair_cer_proxy"],
        pair_wer_proxy=pair_metrics["pair_wer_proxy"],
        pair_length_ratio=pair_metrics["pair_length_ratio"],
        quality_flags=updated_flags,
    )


def _reset_diagnostics(
    diagnostics: QualityDiagnostics,
    *,
    is_trial_run: bool,
    skip_sha256_used: bool,
) -> None:
    diagnostics.total_records = 0
    diagnostics.both_usable_count = 0
    diagnostics.original_only_count = 0
    diagnostics.edited_only_count = 0
    diagnostics.neither_usable_count = 0
    diagnostics.paired_metrics_count = 0
    diagnostics.records_with_flags_count = 0
    diagnostics.quality_flag_counts.clear()
    diagnostics.is_trial_run = is_trial_run
    diagnostics.skip_sha256_used = skip_sha256_used


def _update_diagnostics(
    diagnostics: QualityDiagnostics,
    assessed: QualityAssessedRecord,
) -> None:
    diagnostics.total_records += 1
    if assessed.pair_alignment_category == "both_usable":
        diagnostics.both_usable_count += 1
        diagnostics.paired_metrics_count += 1
    elif assessed.pair_alignment_category == "original_only":
        diagnostics.original_only_count += 1
    elif assessed.pair_alignment_category == "edited_only":
        diagnostics.edited_only_count += 1
    else:
        diagnostics.neither_usable_count += 1

    if assessed.quality_flags:
        diagnostics.records_with_flags_count += 1
        for flag in assessed.quality_flags:
            diagnostics.quality_flag_counts[flag] = (
                diagnostics.quality_flag_counts.get(flag, 0) + 1
            )


def iter_quality_records(
    records: Iterable[NormalizedRecord],
    config: PreprocessingConfig,
    *,
    diagnostics: QualityDiagnostics | None = None,
    is_trial_run: bool | None = None,
    skip_sha256_used: bool | None = None,
    check_duplicate_keys: bool = True,
) -> Iterator[QualityAssessedRecord]:
    """Duyệt từng `NormalizedRecord` kiểu lazy streaming và tính chất lượng từng bản ghi."""
    effective_trial = config.is_trial_run if is_trial_run is None else is_trial_run
    effective_skip_sha = (
        config.runtime.skip_sha256 if skip_sha256_used is None else skip_sha256_used
    )
    effective_diagnostics = (
        diagnostics if diagnostics is not None else QualityDiagnostics()
    )
    _reset_diagnostics(
        effective_diagnostics,
        is_trial_run=effective_trial,
        skip_sha256_used=effective_skip_sha,
    )

    seen_keys: dict[str, int] = {}
    for record in records:
        if check_duplicate_keys:
            first_line = seen_keys.get(record.local_key)
            if first_line is not None:
                LOGGER.warning(
                    "Duplicate local_key encountered at line %d (first seen at line %d).",
                    record.line_number,
                    first_line,
                )
                raise QualityContractError(
                    f"Duplicate local_key at line {record.line_number} (first seen at line {first_line})."
                )
            seen_keys[record.local_key] = record.line_number

        assessed = assess_record_quality(record, config)
        _update_diagnostics(effective_diagnostics, assessed)
        yield assessed


def assess_normalization_result(
    norm_result: NormalizationResult,
    config: PreprocessingConfig,
) -> QualityAssessmentResult:
    """Adapter cấp lượt cho `NormalizationResult` dùng chung logic streaming Bước 5."""
    diagnostics = QualityDiagnostics()
    assessed_records = list(
        iter_quality_records(
            norm_result.records,
            config,
            diagnostics=diagnostics,
            is_trial_run=norm_result.is_trial_run,
            skip_sha256_used=norm_result.skip_sha256_used,
            check_duplicate_keys=True,
        )
    )

    official_eligible = (
        norm_result.is_official_eligible
        and norm_result.manifest_status == "ok"
        and norm_result.manifest_completion_status == "official_complete"
        and not norm_result.is_trial_run
        and not norm_result.skip_sha256_used
        and not norm_result.requires_reverification
        and norm_result.source_manifest_sha256 is not None
    )

    return QualityAssessmentResult(
        manifest_status=norm_result.manifest_status,
        manifest_completion_status=norm_result.manifest_completion_status,
        is_trial_run=norm_result.is_trial_run,
        skip_sha256_used=norm_result.skip_sha256_used,
        is_official_eligible=official_eligible,
        requires_reverification=norm_result.requires_reverification,
        source_manifest_sha256=norm_result.source_manifest_sha256,
        records=assessed_records,
        diagnostics=diagnostics,
    )
