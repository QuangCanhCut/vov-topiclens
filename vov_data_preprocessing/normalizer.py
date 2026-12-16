"""Chuẩn hóa Unicode NFC và văn bản tiếng Việt cho Giai đoạn 02 — Bước 4.

Nhiệm vụ của file này:
- Cung cấp các hàm chuẩn hóa thuần, tất định, bất biến theo locale/CWD và không phụ thuộc I/O:
  1. `normalize_basic_text` (và alias `normalize_display_text`): Chuẩn hóa xuống dòng về LF (`\\n`),
     xóa BOM (`U+FEFF`) và soft hyphen (`U+00AD`), chuyển `\\t`, `U+200B`, `U+00A0`, `U+202F`,
     khoảng trắng ngang Unicode (`Zs`) và ký tự điều khiển (`Cc`) còn lại thành một khoảng trắng
     thường, chuẩn hóa Unicode **NFC**, thu gọn khoảng trắng ngang trên từng dòng và giữ tối đa một
     dòng trắng giữa các đoạn. Bảo toàn nguyên vẹn chữ hoa/thường, dấu tiếng Việt, ZWJ (`U+200D`),
     ZWNJ (`U+200C`), emoji, dấu câu, URL, số liệu và lỗi ASR thực tế.
  2. `normalize_title`: Áp dụng quy tắc cơ bản rồi dồn tiêu đề về một dòng duy nhất.
  3. `normalize_for_exact_match` (và alias `normalize_for_exact_dedup`): Từ văn bản cơ bản, gộp
     toàn bộ xuống dòng/khoảng trắng về một space, viết thường bằng `.lower()` và bảo đảm NFC
     (giữ nguyên dấu câu) để phục vụ Bước 6.
  4. `normalize_for_near_match` (và alias `normalize_for_near_dedup`): Từ chuỗi exact, tùy chọn
     thay thế ký tự dấu câu Unicode (`category.startswith("P")`) bằng khoảng trắng rồi gộp lại
     (không xóa nhóm ký hiệu `S*`, không làm dính từ).
- Chuẩn hóa cấp bản ghi (`normalize_record`, `iter_normalized_records`,
  `normalize_extraction_result`) từ `ExtractedDocxRecord` của Bước 3, tính lại đúng 4 cờ phụ
  thuộc văn bản (`empty_*`, `too_short_*`), xử lý an toàn trường hợp bảng DOCX toàn ô trống qua
  `effective_text` mà không tự sửa lỗi chính tả hay làm mất bản ghi, và cung cấp adapter trong bộ
  nhớ sang `InterimRecord` (`to_interim_record`, `build_interim_records`).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vov_data_preprocessing.config import PreprocessingConfig
from vov_data_preprocessing.docx_extractor import (
    DocxExtractionResult,
    DocxKind,
    DocxOutcome,
    DocxSkipReason,
    ExtractedDocxRecord,
)
from vov_data_preprocessing.io_manifest import (
    CompletionStatus,
    ExistingCategoryReason,
)
from vov_data_preprocessing.schemas import (
    FileVerificationState,
    InterimRecord,
    QualityFlag,
    _validate_local_key,
    make_record_id,
)

LOGGER = logging.getLogger(__name__)

_SPACE_COLLAPSE_RE = re.compile(r" {2,}")
_DELETED_CHARS = frozenset({"\ufeff", "\u00ad"})
_LINE_BREAK_CHARS = ("\r", "\u0085", "\u2028", "\u2029")

_STEP4_RECOMPUTED_FLAGS = frozenset(
    {
        QualityFlag.EMPTY_ORIGINAL,
        QualityFlag.EMPTY_EDITED,
        QualityFlag.TOO_SHORT_ORIGINAL,
        QualityFlag.TOO_SHORT_EDITED,
    }
)
_EMPTY_FLAG_BY_KIND: dict[DocxKind, QualityFlag] = {
    "original": QualityFlag.EMPTY_ORIGINAL,
    "edited": QualityFlag.EMPTY_EDITED,
}
_TOO_SHORT_FLAG_BY_KIND: dict[DocxKind, QualityFlag] = {
    "original": QualityFlag.TOO_SHORT_ORIGINAL,
    "edited": QualityFlag.TOO_SHORT_EDITED,
}


class NormalizationContractError(ValueError):
    """Lỗi vi phạm hợp đồng dữ liệu Bước 3 -> Bước 4 đã làm sạch (không lộ nội dung/đường dẫn)."""


class NormalizedRecord(BaseModel):
    """Kết quả chuẩn hóa cấp bản ghi ở Bước 4, giữ nguyên dữ liệu gốc và trạng thái Bước 2–3."""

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
    def _validate_record_invariants(self) -> NormalizedRecord:
        expected_id = make_record_id(self.local_key)
        if self.record_id != expected_id:
            raise ValueError("record_id does not match make_record_id(local_key).")
        if self.audio_file.extraction_succeeded is not None:
            raise ValueError("audio_file.extraction_succeeded must remain None.")

        flag_set = set(self.quality_flags)
        for kind, file_state, raw_text, basic_text, effective_basic in (
            (
                "original",
                self.original_file,
                self.original_raw_text,
                self.original_basic_text,
                self.original_effective_basic_text,
            ),
            (
                "edited",
                self.edited_file,
                self.edited_raw_text,
                self.edited_basic_text,
                self.edited_effective_basic_text,
            ),
        ):
            if file_state.extraction_succeeded is True:
                if raw_text is None or basic_text is None:
                    raise ValueError(
                        f"{kind} raw_text and basic_text must not be None when extraction_succeeded is True."
                    )
            elif (
                raw_text is not None
                or basic_text is not None
                or effective_basic is not None
            ):
                raise ValueError(
                    f"{kind} text fields must be None when extraction_succeeded is not True."
                )

            if (
                _EMPTY_FLAG_BY_KIND[kind] in flag_set
                and _TOO_SHORT_FLAG_BY_KIND[kind] in flag_set
            ):
                raise ValueError(
                    f"{kind} cannot carry both empty and too_short quality flags."
                )
        return self


class NormalizationDiagnostics(BaseModel):
    """Thống kê tổng hợp sạch cho lượt chuẩn hóa Bước 4."""

    model_config = ConfigDict(extra="forbid")

    total_records: int = Field(default=0, ge=0)
    normalized_original_count: int = Field(default=0, ge=0)
    normalized_edited_count: int = Field(default=0, ge=0)
    empty_original_count: int = Field(default=0, ge=0)
    empty_edited_count: int = Field(default=0, ge=0)
    too_short_original_count: int = Field(default=0, ge=0)
    too_short_edited_count: int = Field(default=0, ge=0)
    quality_flag_counts: dict[QualityFlag, int] = Field(default_factory=dict)
    is_trial_run: bool = False
    skip_sha256_used: bool = False


class NormalizationResult(BaseModel):
    """Kết quả đầy đủ của Bước 4 cho toàn bộ một lượt trích xuất Bước 3."""

    model_config = ConfigDict(extra="forbid")

    manifest_status: Literal["ok", "incomplete"]
    manifest_completion_status: CompletionStatus
    is_trial_run: bool
    skip_sha256_used: bool
    is_official_eligible: bool
    requires_reverification: bool
    source_manifest_sha256: str | None = None
    records: list[NormalizedRecord] = Field(default_factory=list)
    diagnostics: NormalizationDiagnostics


def _require_optional_str(value: Any, *, name: str) -> None:
    if value is not None and not isinstance(value, str):
        raise TypeError(f"{name} must be a str or None.")


def _copy_file_state(file_state: FileVerificationState) -> FileVerificationState:
    return FileVerificationState(**file_state.model_dump())


def _collapse_inline_spaces(line: str) -> str:
    return _SPACE_COLLAPSE_RE.sub(" ", line).strip(" ")


def normalize_basic_text(text: str | None) -> str | None:
    """Chuẩn hóa cơ bản: xuống dòng LF, ký tự ẩn/điều khiển, Unicode NFC và khoảng trắng dòng.

    Chính sách kỹ thuật cho ký tự ẩn/điều khiển:
    - Chuyển CRLF (`\\r\\n`) -> LF (`\\n`) trước khi chuẩn hóa CR (`\\r`), NEL (`U+0085`),
      LINE SEPARATOR (`U+2028`) và PARAGRAPH SEPARATOR (`U+2029`) về `\\n`.
    - Xóa BOM (`U+FEFF`) và soft hyphen (`U+00AD`).
    - Đổi `\\t`, `U+200B`, `U+00A0`, `U+202F`, các khoảng trắng ngang Unicode (`Zs`) và ký tự
      điều khiển (`Cc`) còn lại thành một khoảng trắng thường (`" "`) để tránh dính từ.
    - Chuẩn hóa `unicodedata.normalize("NFC", ...)` và giữ nguyên chữ hoa/thường, dấu tiếng Việt,
      ZWJ (`U+200D`), ZWNJ (`U+200C`), emoji, dấu câu, URL, số liệu và lỗi ASR thực tế.
    """
    if text is None:
        return None
    _require_optional_str(text, name="text")

    unified = text.replace("\r\n", "\n")
    for brk in _LINE_BREAK_CHARS:
        if brk in unified:
            unified = unified.replace(brk, "\n")

    cleaned_chars: list[str] = []
    for ch in unified:
        if ch == "\n":
            cleaned_chars.append("\n")
        elif ch in _DELETED_CHARS:
            continue
        elif ch == "\u200b" or ch == "\t":
            cleaned_chars.append(" ")
        else:
            cat = unicodedata.category(ch)
            if cat in ("Cc", "Zs"):
                cleaned_chars.append(" ")
            else:
                cleaned_chars.append(ch)

    nfc_text = unicodedata.normalize("NFC", "".join(cleaned_chars))

    raw_lines = nfc_text.split("\n")
    collapsed_lines = [_collapse_inline_spaces(line) for line in raw_lines]

    first_non_empty = 0
    while (
        first_non_empty < len(collapsed_lines)
        and collapsed_lines[first_non_empty] == ""
    ):
        first_non_empty += 1
    if first_non_empty == len(collapsed_lines):
        return ""

    last_non_empty = len(collapsed_lines) - 1
    while last_non_empty >= first_non_empty and collapsed_lines[last_non_empty] == "":
        last_non_empty -= 1

    final_lines: list[str] = []
    prev_blank = False
    for line in collapsed_lines[first_non_empty : last_non_empty + 1]:
        if line == "":
            if not prev_blank:
                final_lines.append("")
                prev_blank = True
        else:
            final_lines.append(line)
            prev_blank = False

    return "\n".join(final_lines)


def normalize_title(title: str) -> str:
    """Chuẩn hóa tiêu đề theo quy tắc cơ bản và dồn về một dòng duy nhất."""
    if not isinstance(title, str):
        raise TypeError("title must be a str.")
    basic = normalize_basic_text(title)
    assert basic is not None
    return _collapse_inline_spaces(basic.replace("\n", " "))


def normalize_for_exact_match(text: str | None) -> str | None:
    """Chuẩn hóa phục vụ đối chiếu trùng lặp chính xác (NFC, viết thường `.lower()`, giữ dấu câu)."""
    if text is None:
        return None
    _require_optional_str(text, name="text")
    basic = normalize_basic_text(text)
    assert basic is not None
    flattened = _collapse_inline_spaces(basic.replace("\n", " ")).lower()
    return unicodedata.normalize("NFC", flattened)


def normalize_for_near_match(
    text: str | None,
    *,
    strip_punctuation: bool = True,
) -> str | None:
    """Chuẩn hóa phục vụ đối chiếu trùng lặp gần đúng (tùy chọn thay dấu câu `P*` bằng space)."""
    if text is None:
        return None
    _require_optional_str(text, name="text")
    if not isinstance(strip_punctuation, bool):
        raise TypeError("strip_punctuation must be a bool.")

    exact = normalize_for_exact_match(text)
    assert exact is not None
    if not strip_punctuation:
        return exact

    replaced = "".join(
        " " if unicodedata.category(ch).startswith("P") else ch for ch in exact
    )
    return unicodedata.normalize("NFC", _collapse_inline_spaces(replaced))


def normalize_display_text(text: str | None) -> str | None:
    """Alias tương thích ngược của `normalize_basic_text` (Bước 1 skeleton)."""
    return normalize_basic_text(text)


def normalize_for_exact_dedup(text: str | None) -> str | None:
    """Alias tương thích ngược của `normalize_for_exact_match` (Bước 1 skeleton)."""
    return normalize_for_exact_match(text)


def normalize_for_near_dedup(
    text: str | None,
    *,
    strip_punctuation: bool = True,
) -> str | None:
    """Alias tương thích ngược của `normalize_for_near_match` (Bước 1 skeleton)."""
    return normalize_for_near_match(text, strip_punctuation=strip_punctuation)


def _validate_side_contract(
    *,
    kind: DocxKind,
    file_state: FileVerificationState,
    raw_text: str | None,
    effective_text: str | None,
    line_number: int,
) -> None:
    if file_state.extraction_succeeded is True:
        if raw_text is None:
            LOGGER.warning(
                "Step 4 contract violation at line %d (%s): missing raw_text when extraction_succeeded=True.",
                line_number,
                kind,
            )
            raise NormalizationContractError(
                f"Line {line_number} ({kind}): extraction_succeeded=True requires non-None raw_text."
            )
    elif raw_text is not None or effective_text is not None:
        LOGGER.warning(
            "Step 4 contract violation at line %d (%s): non-None text when extraction_succeeded is not True.",
            line_number,
            kind,
        )
        raise NormalizationContractError(
            f"Line {line_number} ({kind}): text fields must be None when extraction_succeeded is not True."
        )


def _normalize_side(
    *,
    kind: DocxKind,
    file_state: FileVerificationState,
    raw_text: str | None,
    effective_text: str | None,
    step3_outcome: DocxOutcome,
    min_char_length: int,
    line_number: int,
) -> tuple[str | None, str | None, list[QualityFlag]]:
    _validate_side_contract(
        kind=kind,
        file_state=file_state,
        raw_text=raw_text,
        effective_text=effective_text,
        line_number=line_number,
    )
    if file_state.extraction_succeeded is not True:
        return None, None, []

    assert raw_text is not None
    basic_from_raw = normalize_basic_text(raw_text)
    assert basic_from_raw is not None

    if effective_text is not None:
        effective_basic = normalize_basic_text(effective_text)
        assert effective_basic is not None
        basic_text = "" if effective_basic == "" else basic_from_raw
        measured_text = effective_basic
        stored_effective_basic: str | None = effective_basic
    elif step3_outcome == "empty":
        # Dữ liệu cũ chưa chuyển tiếp effective_text cho bảng toàn ô trống: không phục hồi chữ từ dấu phân cách.
        basic_text = ""
        measured_text = ""
        stored_effective_basic = None
    else:
        basic_text = basic_from_raw
        measured_text = basic_from_raw
        stored_effective_basic = None

    if len(measured_text) == 0:
        flags = [_EMPTY_FLAG_BY_KIND[kind]]
    elif len(measured_text) < min_char_length:
        flags = [_TOO_SHORT_FLAG_BY_KIND[kind]]
    else:
        flags = []

    return basic_text, stored_effective_basic, flags


def _recompute_quality_flags(
    existing_flags: Sequence[QualityFlag],
    original_flags: Sequence[QualityFlag],
    edited_flags: Sequence[QualityFlag],
) -> list[QualityFlag]:
    rebuilt: list[QualityFlag] = []
    seen: set[QualityFlag] = set()

    for flag in existing_flags:
        if flag in _STEP4_RECOMPUTED_FLAGS or flag in seen:
            continue
        seen.add(flag)
        rebuilt.append(flag)

    for group in (original_flags, edited_flags):
        for flag in group:
            if flag not in seen:
                seen.add(flag)
                rebuilt.append(flag)

    return rebuilt


def normalize_record(
    record: ExtractedDocxRecord,
    config: PreprocessingConfig,
) -> NormalizedRecord:
    """Chuẩn hóa một `ExtractedDocxRecord` từ `raw` và tính lại 4 cờ `empty_*`/`too_short_*`."""
    min_char_length = config.quality.min_char_length

    orig_basic, orig_eff_basic, orig_flags = _normalize_side(
        kind="original",
        file_state=record.original_file,
        raw_text=record.original_raw_text,
        effective_text=record.original_effective_text,
        step3_outcome=record.original_outcome,
        min_char_length=min_char_length,
        line_number=record.line_number,
    )
    edited_basic, edited_eff_basic, edited_flags = _normalize_side(
        kind="edited",
        file_state=record.edited_file,
        raw_text=record.edited_raw_text,
        effective_text=record.edited_effective_text,
        step3_outcome=record.edited_outcome,
        min_char_length=min_char_length,
        line_number=record.line_number,
    )

    merged_flags = _recompute_quality_flags(
        record.quality_flags, orig_flags, edited_flags
    )

    return NormalizedRecord(
        line_number=record.line_number,
        local_key=record.local_key,
        record_id=record.record_id,
        title_raw=record.title_raw,
        title_normalized=normalize_title(record.title_raw),
        existing_category=record.existing_category,
        existing_category_reason=record.existing_category_reason,
        original_file=_copy_file_state(record.original_file),
        edited_file=_copy_file_state(record.edited_file),
        audio_file=_copy_file_state(record.audio_file),
        original_raw_text=record.original_raw_text,
        original_basic_text=orig_basic,
        original_effective_basic_text=orig_eff_basic,
        edited_raw_text=record.edited_raw_text,
        edited_basic_text=edited_basic,
        edited_effective_basic_text=edited_eff_basic,
        original_outcome=record.original_outcome,
        edited_outcome=record.edited_outcome,
        original_skip_reason=record.original_skip_reason,
        edited_skip_reason=record.edited_skip_reason,
        quality_flags=merged_flags,
    )


def _reset_diagnostics(
    diagnostics: NormalizationDiagnostics,
    *,
    is_trial_run: bool,
    skip_sha256_used: bool,
) -> None:
    diagnostics.total_records = 0
    diagnostics.normalized_original_count = 0
    diagnostics.normalized_edited_count = 0
    diagnostics.empty_original_count = 0
    diagnostics.empty_edited_count = 0
    diagnostics.too_short_original_count = 0
    diagnostics.too_short_edited_count = 0
    diagnostics.quality_flag_counts.clear()
    diagnostics.is_trial_run = is_trial_run
    diagnostics.skip_sha256_used = skip_sha256_used


def _update_diagnostics(
    diagnostics: NormalizationDiagnostics,
    normalized: NormalizedRecord,
) -> None:
    diagnostics.total_records += 1
    if normalized.original_basic_text is not None:
        diagnostics.normalized_original_count += 1
    if normalized.edited_basic_text is not None:
        diagnostics.normalized_edited_count += 1

    for flag in normalized.quality_flags:
        diagnostics.quality_flag_counts[flag] = (
            diagnostics.quality_flag_counts.get(flag, 0) + 1
        )
        if flag == QualityFlag.EMPTY_ORIGINAL:
            diagnostics.empty_original_count += 1
        elif flag == QualityFlag.EMPTY_EDITED:
            diagnostics.empty_edited_count += 1
        elif flag == QualityFlag.TOO_SHORT_ORIGINAL:
            diagnostics.too_short_original_count += 1
        elif flag == QualityFlag.TOO_SHORT_EDITED:
            diagnostics.too_short_edited_count += 1


def iter_normalized_records(
    records: Iterable[ExtractedDocxRecord],
    config: PreprocessingConfig,
    *,
    diagnostics: NormalizationDiagnostics | None = None,
    is_trial_run: bool | None = None,
    skip_sha256_used: bool | None = None,
) -> Iterator[NormalizedRecord]:
    """Duyệt từng `ExtractedDocxRecord` kiểu lazy streaming và trả `NormalizedRecord`."""
    effective_trial = config.is_trial_run if is_trial_run is None else is_trial_run
    effective_skip_sha = (
        config.runtime.skip_sha256 if skip_sha256_used is None else skip_sha256_used
    )
    effective_diagnostics = (
        diagnostics if diagnostics is not None else NormalizationDiagnostics()
    )
    _reset_diagnostics(
        effective_diagnostics,
        is_trial_run=effective_trial,
        skip_sha256_used=effective_skip_sha,
    )

    for record in records:
        normalized = normalize_record(record, config)
        _update_diagnostics(effective_diagnostics, normalized)
        yield normalized


def normalize_extraction_result(
    extraction_result: DocxExtractionResult,
    config: PreprocessingConfig,
) -> NormalizationResult:
    """Adapter mỏng chuẩn hóa toàn bộ `DocxExtractionResult` dùng chung logic streaming."""
    diagnostics = NormalizationDiagnostics()
    normalized_records = list(
        iter_normalized_records(
            extraction_result.records,
            config,
            diagnostics=diagnostics,
            is_trial_run=extraction_result.is_trial_run,
            skip_sha256_used=extraction_result.skip_sha256_used,
        )
    )

    official_eligible = (
        extraction_result.is_official_eligible
        and extraction_result.manifest_status == "ok"
        and extraction_result.manifest_completion_status == "official_complete"
        and not extraction_result.is_trial_run
        and not extraction_result.skip_sha256_used
        and not extraction_result.requires_reverification
        and extraction_result.source_manifest_sha256 is not None
    )

    return NormalizationResult(
        manifest_status=extraction_result.manifest_status,
        manifest_completion_status=extraction_result.manifest_completion_status,
        is_trial_run=extraction_result.is_trial_run,
        skip_sha256_used=extraction_result.skip_sha256_used,
        is_official_eligible=official_eligible,
        requires_reverification=extraction_result.requires_reverification,
        source_manifest_sha256=extraction_result.source_manifest_sha256,
        records=normalized_records,
        diagnostics=diagnostics,
    )


class InterimRunContext(BaseModel):
    """Ngữ cảnh cấp lượt chạy bắt buộc (không mặc định ngầm) khi chuyển sang `InterimRecord`."""

    model_config = ConfigDict(extra="forbid")

    manifest_status: Literal["ok", "incomplete"]
    manifest_completion_status: CompletionStatus
    is_trial_run: bool
    skip_sha256_used: bool
    is_official_eligible: bool
    requires_reverification: bool
    source_manifest_sha256: str | None


def _validate_interim_run_context(
    context: InterimRunContext | NormalizationResult,
    *,
    line_number: int | None = None,
) -> tuple[str, bool, bool]:
    prefix = f"Line {line_number}: " if line_number is not None else ""

    if context.requires_reverification:
        raise NormalizationContractError(
            f"{prefix}cannot build InterimRecord when source requires re-verification."
        )
    if (
        context.manifest_status != "ok"
        or context.manifest_completion_status == "incomplete"
    ):
        raise NormalizationContractError(
            f"{prefix}cannot build InterimRecord from an incomplete manifest run."
        )
    if context.source_manifest_sha256 is None:
        raise NormalizationContractError(
            f"{prefix}source_manifest_sha256 is required to build InterimRecord."
        )
    if context.skip_sha256_used and not context.is_trial_run:
        raise NormalizationContractError(
            f"{prefix}cannot build non-trial InterimRecord when skip_sha256_used is True."
        )

    if context.is_trial_run:
        if (
            context.manifest_completion_status != "trial_scope_ok"
            or context.is_official_eligible
        ):
            raise NormalizationContractError(
                f"{prefix}trial InterimRecord requires manifest_completion_status='trial_scope_ok' and is_official_eligible=False."
            )
    else:
        if (
            not context.is_official_eligible
            or context.manifest_completion_status != "official_complete"
        ):
            raise NormalizationContractError(
                f"{prefix}official InterimRecord requires is_official_eligible=True and manifest_completion_status='official_complete'."
            )

    return (
        context.source_manifest_sha256,
        context.is_trial_run,
        context.skip_sha256_used,
    )


def to_interim_record(
    record: NormalizedRecord,
    *,
    run_context: InterimRunContext | NormalizationResult | None = None,
) -> InterimRecord:
    """Đóng gói `NormalizedRecord` thành `InterimRecord` với ngữ cảnh lượt chạy tường minh."""
    if run_context is None:
        raise NormalizationContractError(
            f"Line {record.line_number}: run_context is required to build InterimRecord."
        )
    if not isinstance(run_context, (InterimRunContext, NormalizationResult)):
        raise TypeError(
            "run_context must be an InterimRunContext or NormalizationResult."
        )

    source_sha256, is_trial_run, skip_sha256_used = _validate_interim_run_context(
        run_context,
        line_number=record.line_number,
    )

    return InterimRecord(
        source_manifest_sha256=source_sha256,
        is_trial_run=is_trial_run,
        skip_sha256_used=skip_sha256_used,
        record_id=record.record_id,
        local_key=record.local_key,
        title_raw=record.title_raw,
        title_normalized=record.title_normalized,
        existing_category=record.existing_category,
        original_file=_copy_file_state(record.original_file),
        edited_file=_copy_file_state(record.edited_file),
        audio_file=_copy_file_state(record.audio_file),
        original_raw_text=record.original_raw_text,
        original_basic_text=record.original_basic_text,
        edited_raw_text=record.edited_raw_text,
        edited_basic_text=record.edited_basic_text,
        quality_flags=list(record.quality_flags),
    )


def build_interim_records(result: NormalizationResult) -> list[InterimRecord]:
    """Chuyển `NormalizationResult` sang danh sách `InterimRecord` khi đủ điều kiện nguồn/trial."""
    _validate_interim_run_context(result)
    return [to_interim_record(record, run_context=result) for record in result.records]
