"""Trích xuất văn bản từ tệp DOCX và phát hiện tệp rỗng/hỏng (Giai đoạn 02 — Bước 3).

Nhiệm vụ của file này:
- Chuyển từng `VerifiedManifestRecord` từ Bước 2 sang kết quả trích xuất `ExtractedDocxRecord`
  với kiểm tra điều kiện tách bạch cho `original` và `edited` (`should_extract_docx`), giữ nguyên
  `audio_file` với `extraction_succeeded=None` và không đọc lại audio trên đĩa.
- Kiểm tra lại an toàn đường dẫn, metadata và nội dung bytes/SHA-256 trước khi parse để tránh
  trích xuất nhầm tệp bị thay đổi sau Bước 2 (`source_modified_after_verification`).
- Dùng `python-docx` đọc phần thân chính (`w:body`) gồm đoạn văn (`paragraphs`) và bảng (`tables`)
  theo đúng thứ tự xuất hiện, hỗ trợ bảng lồng và khử trùng lặp ô gộp (merged cells) bằng
  identity phần tử XML `<w:tc>`.
- Bảo toàn nguyên trạng dấu tiếng Việt (kể cả dấu tổ hợp NFD), chữ hoa/thường, dấu câu, khoảng trắng,
  tab, xuống dòng và lỗi ASR ban đầu (chưa chuẩn hóa ở Bước 3).
- Bắt tường minh các lỗi ZIP/XML/cấu trúc DOCX hỏng hoặc lỗi I/O trong phạm vi hẹp, phân loại
  `empty_*` / `too_short_*` theo ngưỡng `quality.min_char_length` và gắn `QualityFlag` chuẩn hóa
  không trùng lặp, không rò rỉ dữ liệu nhạy cảm ra log hoặc ngoại lệ.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import email.parser
import email.policy
import hashlib
import io
import logging
import os
import quopri
import re
import stat
import struct
import zipfile
import zlib
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from typing import Any, BinaryIO, Literal

import docx
from docx.document import Document as DocumentObject
from docx.opc.exceptions import OpcError, PackageNotFoundError
from docx.oxml.exceptions import InvalidXmlError, XmlchemyError
from docx.oxml.ns import qn
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph
from lxml import etree
from lxml import html as lxml_html
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vov_data_preprocessing.config import PreprocessingConfig
from vov_data_preprocessing.io_manifest import (
    CompletionStatus,
    ExistingCategoryReason,
    ManifestVerificationResult,
    VerifiedManifestRecord,
    _resolve_safe_resource_path,
    resolve_manifest_paths,
)
from vov_data_preprocessing.schemas import (
    FileVerificationState,
    QualityFlag,
    _validate_local_key,
    make_record_id,
)

LOGGER = logging.getLogger(__name__)

DOCX_KINDS: tuple[DocxKind, ...] = ("original", "edited")
DEFAULT_MAX_DOCX_BYTES: int = 50 * 1024 * 1024  # 50 MiB
_MAX_ALTCHUNK_PARTS: int = 64
_MAX_ALTCHUNK_PART_BYTES: int = 20 * 1024 * 1024  # 20 MiB mỗi phần nhúng
_MAX_ALTCHUNK_TOTAL_BYTES: int = 50 * 1024 * 1024  # 50 MiB tổng phần nhúng mỗi DOCX
_MAX_MIME_PARTS: int = 128
_MAX_HTML_DEPTH: int = 256
_READ_CHUNK_SIZE: int = 1024 * 1024  # 1 MiB
_CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_RELATIONSHIPS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE_DOCUMENT_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
_AFCHUNK_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/aFChunk"
)

_MHTML_CONTENT_TYPES = frozenset({"message/rfc822", "multipart/related"})
_HTML_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_MIME_CONTAINER_TYPES = frozenset(
    {"multipart/related", "multipart/alternative", "multipart/mixed"}
)
_SAFE_PASSTHROUGH_CTES = frozenset({"", "7bit", "8bit", "binary"})

_HTML_SKIP_TAGS = frozenset(
    {
        "head",
        "title",
        "style",
        "script",
        "noscript",
        "template",
        "meta",
        "link",
        "iframe",
        "object",
        "embed",
        "svg",
        "math",
        "canvas",
        "audio",
        "video",
    }
)
_HTML_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "dd",
        "details",
        "dialog",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hgroup",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "summary",
        "ul",
    }
)

_INVALID_QP_RE = re.compile(rb"=(?![0-9A-Fa-f]{2}|\r?\n)")
_META_CHARSET_RE = re.compile(
    r"""<meta\b[^>]*\bcharset\s*=\s*["']?\s*([A-Za-z0-9._-]+)""",
    re.IGNORECASE,
)
_XML_ENCODING_RE = re.compile(
    r"""<\?xml\b[^>]*\bencoding\s*=\s*["']([A-Za-z0-9._-]+)["']""",
    re.IGNORECASE,
)
_DISPLAY_NONE_RE = re.compile(r"(?:^|;)\s*display\s*:\s*none\b", re.IGNORECASE)
_STYLE_INLINE_WHITESPACE = " \t\r\n"

DocxKind = Literal["original", "edited"]
SourceChangeReason = Literal[
    "file_deleted",
    "not_regular_file",
    "size_changed",
    "sha256_changed",
]
DocxSkipReason = Literal[
    "missing_in_manifest",
    "collector_status_unavailable",
    "collector_status_error",
    "file_not_exists",
    "missing_relative_path",
    "unsafe_path",
    "step2_error_present",
    "incomplete_ok_metadata",
    "size_mismatch",
    "sha256_mismatch",
    "sha256_not_checked",
    "integrity_not_passed",
]
DocxErrorCode = Literal[
    "unsafe_path",
    "file_not_found",
    "not_regular_file",
    "permission_denied",
    "read_error",
    "file_too_large",
    "source_modified_after_verification",
    "corrupt_zip",
    "missing_docx_part",
    "invalid_docx_content_type",
    "corrupt_xml",
    "invalid_docx_structure",
    "encoding_error",
]
DocxOutcome = Literal[
    "skipped",
    "extracted",
    "empty",
    "too_short",
    "corrupt",
    "io_error",
    "source_changed",
]

_CORRUPT_FLAG_BY_KIND: dict[DocxKind, QualityFlag] = {
    "original": QualityFlag.CORRUPT_ORIGINAL_DOCX,
    "edited": QualityFlag.CORRUPT_EDITED_DOCX,
}
_EMPTY_FLAG_BY_KIND: dict[DocxKind, QualityFlag] = {
    "original": QualityFlag.EMPTY_ORIGINAL,
    "edited": QualityFlag.EMPTY_EDITED,
}
_TOO_SHORT_FLAG_BY_KIND: dict[DocxKind, QualityFlag] = {
    "original": QualityFlag.TOO_SHORT_ORIGINAL,
    "edited": QualityFlag.TOO_SHORT_EDITED,
}
_SIZE_MISMATCH_FLAG_BY_KIND: dict[DocxKind, QualityFlag] = {
    "original": QualityFlag.SIZE_MISMATCH_ORIGINAL,
    "edited": QualityFlag.SIZE_MISMATCH_EDITED,
}
_SHA256_MISMATCH_FLAG_BY_KIND: dict[DocxKind, QualityFlag] = {
    "original": QualityFlag.SHA256_MISMATCH_ORIGINAL,
    "edited": QualityFlag.SHA256_MISMATCH_EDITED,
}


class DocxExtractionError(RuntimeError):
    """Lỗi trích xuất DOCX đã được phân loại sạch (không lộ đường dẫn, nội dung hay XML)."""

    def __init__(
        self,
        error_code: DocxErrorCode,
        message: str,
        *,
        is_corrupt: bool = True,
    ) -> None:
        self.error_code: DocxErrorCode = error_code
        self.is_corrupt: bool = is_corrupt
        super().__init__(f"[{error_code}] {message}")


class DocxEligibilityDecision(BaseModel):
    """Quyết định có được phép mở và trích xuất một tệp DOCX từ Bước 2 hay không."""

    model_config = ConfigDict(extra="forbid")

    eligible: bool
    mode: Literal["official", "trial_skip_sha256", "ineligible"]
    skip_reason: DocxSkipReason | None = None

    @model_validator(mode="after")
    def _validate_decision(self) -> DocxEligibilityDecision:
        if self.eligible:
            if self.mode == "ineligible":
                raise ValueError("eligible decision cannot use mode='ineligible'.")
            if self.skip_reason is not None:
                raise ValueError("eligible decision must not set skip_reason.")
        else:
            if self.mode != "ineligible":
                raise ValueError("ineligible decision must use mode='ineligible'.")
            if self.skip_reason is None:
                raise ValueError("ineligible decision must specify skip_reason.")
        return self


class DocxFileExtractionResult(BaseModel):
    """Kết quả trích xuất cho một tệp DOCX (`original` hoặc `edited`)."""

    model_config = ConfigDict(extra="forbid")

    kind: DocxKind
    file_state: FileVerificationState
    raw_text: str | None = None
    effective_text: str | None = None
    outcome: DocxOutcome
    added_flags: list[QualityFlag] = Field(default_factory=list)
    skip_reason: DocxSkipReason | None = None
    error_code: DocxErrorCode | None = None
    used_skip_sha256_trial: bool = False

    @field_validator("added_flags")
    @classmethod
    def _check_unique_added_flags(cls, value: list[QualityFlag]) -> list[QualityFlag]:
        if len(value) != len(set(value)):
            raise ValueError("added_flags must not contain duplicate entries.")
        return value

    @model_validator(mode="after")
    def _validate_result_invariants(self) -> DocxFileExtractionResult:
        if self.outcome == "skipped":
            if self.raw_text is not None or self.effective_text is not None:
                raise ValueError(
                    "raw_text and effective_text must be None when outcome is 'skipped'."
                )
            if self.file_state.extraction_succeeded is not None:
                raise ValueError(
                    "file_state.extraction_succeeded must be None when outcome is 'skipped'."
                )
            if self.skip_reason is None:
                raise ValueError("skip_reason is required when outcome is 'skipped'.")
        elif self.outcome in ("extracted", "empty", "too_short"):
            if self.raw_text is None:
                raise ValueError(
                    f"raw_text must not be None when outcome is {self.outcome!r}."
                )
            if self.file_state.extraction_succeeded is not True:
                raise ValueError(
                    f"file_state.extraction_succeeded must be True when outcome is {self.outcome!r}."
                )
        else:
            if self.raw_text is not None or self.effective_text is not None:
                raise ValueError(
                    f"raw_text and effective_text must be None when outcome is {self.outcome!r}."
                )
            if self.file_state.extraction_succeeded is not False:
                raise ValueError(
                    f"file_state.extraction_succeeded must be False when outcome is {self.outcome!r}."
                )
            if self.error_code is None:
                raise ValueError(
                    f"error_code is required when outcome is {self.outcome!r}."
                )

        if self.used_skip_sha256_trial and (
            self.file_state.sha256_checked or self.file_state.integrity_passed
        ):
            raise ValueError(
                "used_skip_sha256_trial must preserve sha256_checked=False and integrity_passed=False."
            )
        return self


class ExtractedDocxRecord(BaseModel):
    """Kết quả trích xuất cấp bản ghi ở Bước 3, bàn giao sạch sang Bước 4."""

    model_config = ConfigDict(extra="forbid")

    line_number: int = Field(..., ge=1)
    local_key: str
    record_id: str
    title_raw: str
    existing_category: str | None = None
    existing_category_reason: ExistingCategoryReason

    original_file: FileVerificationState
    edited_file: FileVerificationState
    audio_file: FileVerificationState

    original_raw_text: str | None = None
    edited_raw_text: str | None = None
    original_effective_text: str | None = None
    edited_effective_text: str | None = None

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
    def _validate_record_invariants(self) -> ExtractedDocxRecord:
        expected_id = make_record_id(self.local_key)
        if self.record_id != expected_id:
            raise ValueError("record_id does not match make_record_id(local_key).")
        if self.audio_file.extraction_succeeded is not None:
            raise ValueError("audio_file.extraction_succeeded must remain None.")
        return self


class DocxExtractionDiagnostics(BaseModel):
    """Thống kê tổng hợp sạch của lượt trích xuất DOCX Bước 3."""

    model_config = ConfigDict(extra="forbid")

    total_records: int = Field(default=0, ge=0)
    outcome_counts: dict[DocxKind, dict[str, int]] = Field(
        default_factory=lambda: {"original": {}, "edited": {}}
    )
    skip_reason_counts: dict[DocxKind, dict[str, int]] = Field(
        default_factory=lambda: {"original": {}, "edited": {}}
    )
    error_code_counts: dict[DocxKind, dict[str, int]] = Field(
        default_factory=lambda: {"original": {}, "edited": {}}
    )
    added_flag_counts: dict[QualityFlag, int] = Field(default_factory=dict)
    source_modified_count: int = Field(default=0, ge=0)
    is_trial_run: bool = False
    skip_sha256_used: bool = False


class DocxExtractionResult(BaseModel):
    """Kết quả đầy đủ của Bước 3 cho toàn bộ một lượt kiểm định manifest từ Bước 2."""

    model_config = ConfigDict(extra="forbid")

    manifest_status: Literal["ok", "incomplete"]
    manifest_completion_status: CompletionStatus
    is_trial_run: bool
    skip_sha256_used: bool
    is_official_eligible: bool
    source_manifest_sha256: str | None = None
    records: list[ExtractedDocxRecord] = Field(default_factory=list)
    diagnostics: DocxExtractionDiagnostics

    @property
    def requires_reverification(self) -> bool:
        """Trả về `True` nếu phát hiện tệp nguồn bị thay đổi sau bước kiểm định Bước 2."""
        return self.diagnostics.source_modified_count > 0


def _validate_docx_kind(kind: DocxKind) -> None:
    if kind not in DOCX_KINDS:
        raise ValueError(f"Unsupported DOCX kind: {kind!r}")


def _validate_max_docx_bytes(max_docx_bytes: int) -> int:
    if (
        isinstance(max_docx_bytes, bool)
        or not isinstance(max_docx_bytes, int)
        or max_docx_bytes < 1
    ):
        raise ValueError("max_docx_bytes must be a positive integer.")
    return max_docx_bytes


def _validate_min_char_length(min_char_length: int) -> int:
    if (
        isinstance(min_char_length, bool)
        or not isinstance(min_char_length, int)
        or min_char_length < 1
    ):
        raise ValueError("min_char_length must be a positive integer.")
    return min_char_length


def _copy_file_state(
    file_state: FileVerificationState,
    **overrides: Any,
) -> FileVerificationState:
    data = file_state.model_dump()
    data.update(overrides)
    return FileVerificationState(**data)


def _merge_quality_flags(
    base_flags: Sequence[QualityFlag],
    *extra_groups: Sequence[QualityFlag],
) -> list[QualityFlag]:
    merged: list[QualityFlag] = []
    seen: set[QualityFlag] = set()
    for group in (base_flags, *extra_groups):
        for flag in group:
            if flag not in seen:
                seen.add(flag)
                merged.append(flag)
    return merged


def should_extract_docx(
    file_state: FileVerificationState,
    kind: DocxKind,
    *,
    record_flags: Sequence[QualityFlag] = (),
    is_trial_run: bool = False,
    skip_sha256_used: bool = False,
) -> DocxEligibilityDecision:
    """Quyết định một tệp DOCX (`original`/`edited`) có đủ điều kiện mở và trích xuất hay không."""
    _validate_docx_kind(kind)

    if file_state.collector_status == "missing":
        return DocxEligibilityDecision(
            eligible=False,
            mode="ineligible",
            skip_reason="missing_in_manifest",
        )
    if file_state.collector_status == "unavailable":
        return DocxEligibilityDecision(
            eligible=False,
            mode="ineligible",
            skip_reason="collector_status_unavailable",
        )
    if file_state.collector_status == "error":
        return DocxEligibilityDecision(
            eligible=False,
            mode="ineligible",
            skip_reason="collector_status_error",
        )

    if file_state.error_code == "unsafe_path":
        return DocxEligibilityDecision(
            eligible=False, mode="ineligible", skip_reason="unsafe_path"
        )
    if file_state.error_code == "incomplete_ok_metadata":
        return DocxEligibilityDecision(
            eligible=False,
            mode="ineligible",
            skip_reason="incomplete_ok_metadata",
        )
    if file_state.error_code is not None:
        return DocxEligibilityDecision(
            eligible=False,
            mode="ineligible",
            skip_reason="step2_error_present",
        )

    if not file_state.file_exists:
        return DocxEligibilityDecision(
            eligible=False, mode="ineligible", skip_reason="file_not_exists"
        )
    if not file_state.relative_path or not file_state.relative_path.strip():
        return DocxEligibilityDecision(
            eligible=False, mode="ineligible", skip_reason="missing_relative_path"
        )

    if (
        file_state.manifest_bytes is None
        or file_state.manifest_sha256 is None
        or file_state.actual_bytes is None
    ):
        return DocxEligibilityDecision(
            eligible=False,
            mode="ineligible",
            skip_reason="incomplete_ok_metadata",
        )

    if (
        _SIZE_MISMATCH_FLAG_BY_KIND[kind] in record_flags
        or file_state.actual_bytes != file_state.manifest_bytes
    ):
        return DocxEligibilityDecision(
            eligible=False, mode="ineligible", skip_reason="size_mismatch"
        )

    if _SHA256_MISMATCH_FLAG_BY_KIND[kind] in record_flags:
        return DocxEligibilityDecision(
            eligible=False, mode="ineligible", skip_reason="sha256_mismatch"
        )

    if file_state.sha256_checked:
        if file_state.integrity_passed:
            return DocxEligibilityDecision(eligible=True, mode="official")
        return DocxEligibilityDecision(
            eligible=False,
            mode="ineligible",
            skip_reason="integrity_not_passed",
        )

    if is_trial_run and skip_sha256_used and not file_state.integrity_passed:
        return DocxEligibilityDecision(eligible=True, mode="trial_skip_sha256")

    return DocxEligibilityDecision(
        eligible=False,
        mode="ineligible",
        skip_reason="sha256_not_checked",
    )


def _read_bounded_binary_stream(
    stream: BinaryIO,
    *,
    max_docx_bytes: int,
) -> bytes:
    """Đọc luồng nhị phân với giới hạn kích thước, không giữ dữ liệu vượt ngưỡng."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(_READ_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_docx_bytes:
            raise DocxExtractionError(
                "file_too_large",
                "DOCX stream exceeds the configured maximum size limit.",
                is_corrupt=False,
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _read_unverified_docx_bytes(
    docx_path: Path,
    *,
    max_docx_bytes: int,
) -> bytes:
    """Đọc tệp DOCX trực tiếp theo đường dẫn (phục vụ API `extract_docx_text`)."""
    try:
        st = docx_path.stat()
    except FileNotFoundError:
        raise DocxExtractionError(
            "file_not_found",
            "DOCX file does not exist.",
            is_corrupt=False,
        ) from None
    except PermissionError:
        raise DocxExtractionError(
            "permission_denied",
            "Permission denied when accessing DOCX file.",
            is_corrupt=False,
        ) from None
    except OSError:
        raise DocxExtractionError(
            "read_error",
            "OS error while accessing DOCX file metadata.",
            is_corrupt=False,
        ) from None

    if not stat.S_ISREG(st.st_mode):
        raise DocxExtractionError(
            "not_regular_file",
            "DOCX path does not point to a regular file.",
            is_corrupt=False,
        )
    if st.st_size > max_docx_bytes:
        raise DocxExtractionError(
            "file_too_large",
            "DOCX file exceeds the configured maximum size limit.",
            is_corrupt=False,
        )

    try:
        with docx_path.open("rb") as handle:
            f_st = os.fstat(handle.fileno())
            if not stat.S_ISREG(f_st.st_mode):
                raise DocxExtractionError(
                    "not_regular_file",
                    "DOCX handle does not point to a regular file.",
                    is_corrupt=False,
                )
            return _read_bounded_binary_stream(handle, max_docx_bytes=max_docx_bytes)
    except DocxExtractionError:
        raise
    except PermissionError:
        raise DocxExtractionError(
            "permission_denied",
            "Permission denied while reading DOCX file.",
            is_corrupt=False,
        ) from None
    except OSError:
        raise DocxExtractionError(
            "read_error",
            "OS error while reading DOCX file.",
            is_corrupt=False,
        ) from None


@dataclass(frozen=True)
class _VerifiedDocxReadResult:
    """Kết quả đọc và tái kiểm định tệp DOCX có cấu trúc trước khi parse."""

    payload: bytes | None
    file_state: FileVerificationState
    outcome: Literal["ok", "io_error", "source_changed"]
    error_code: DocxErrorCode | None = None
    source_change_reason: SourceChangeReason | None = None


def _read_verified_docx_bytes(
    file_state: FileVerificationState,
    *,
    raw_data_dir: Path,
    mode: Literal["official", "trial_skip_sha256"],
    max_docx_bytes: int,
) -> _VerifiedDocxReadResult:
    """Đọc chỉ đọc và kiểm định lại bytes/SHA-256 trước khi đưa vào parser DOCX."""
    assert file_state.relative_path is not None
    resolved = _resolve_safe_resource_path(file_state.relative_path, raw_data_dir)
    if resolved is None:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                file_exists=False,
                actual_bytes=None,
                sha256_checked=False,
                integrity_passed=False,
                extraction_succeeded=False,
                error_code="unsafe_path",
            ),
            outcome="io_error",
            error_code="unsafe_path",
        )
    _, target_resolved = resolved

    try:
        st = target_resolved.stat()
    except FileNotFoundError:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                file_exists=False,
                actual_bytes=None,
                sha256_checked=False,
                integrity_passed=False,
                extraction_succeeded=False,
                error_code="source_modified_after_verification",
            ),
            outcome="source_changed",
            error_code="source_modified_after_verification",
            source_change_reason="file_deleted",
        )
    except PermissionError:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                extraction_succeeded=False,
                error_code="permission_denied",
            ),
            outcome="io_error",
            error_code="permission_denied",
        )
    except OSError:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                extraction_succeeded=False,
                error_code="read_error",
            ),
            outcome="io_error",
            error_code="read_error",
        )

    if not stat.S_ISREG(st.st_mode):
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                file_exists=False,
                actual_bytes=None,
                sha256_checked=False,
                integrity_passed=False,
                extraction_succeeded=False,
                error_code="source_modified_after_verification",
            ),
            outcome="source_changed",
            error_code="source_modified_after_verification",
            source_change_reason="not_regular_file",
        )

    if st.st_size != file_state.manifest_bytes or st.st_size != file_state.actual_bytes:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                file_exists=True,
                actual_bytes=st.st_size,
                sha256_checked=False,
                integrity_passed=False,
                extraction_succeeded=False,
                error_code="source_modified_after_verification",
            ),
            outcome="source_changed",
            error_code="source_modified_after_verification",
            source_change_reason="size_changed",
        )

    if st.st_size > max_docx_bytes:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                extraction_succeeded=False,
                error_code="file_too_large",
            ),
            outcome="io_error",
            error_code="file_too_large",
        )

    try:
        with target_resolved.open("rb") as handle:
            f_st = os.fstat(handle.fileno())
            if not stat.S_ISREG(f_st.st_mode):
                return _VerifiedDocxReadResult(
                    payload=None,
                    file_state=_copy_file_state(
                        file_state,
                        file_exists=False,
                        actual_bytes=None,
                        sha256_checked=False,
                        integrity_passed=False,
                        extraction_succeeded=False,
                        error_code="source_modified_after_verification",
                    ),
                    outcome="source_changed",
                    error_code="source_modified_after_verification",
                    source_change_reason="not_regular_file",
                )
            payload = _read_bounded_binary_stream(handle, max_docx_bytes=max_docx_bytes)
    except DocxExtractionError as exc:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                extraction_succeeded=False,
                error_code=exc.error_code,
            ),
            outcome="io_error",
            error_code=exc.error_code,
        )
    except FileNotFoundError:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                file_exists=False,
                actual_bytes=None,
                sha256_checked=False,
                integrity_passed=False,
                extraction_succeeded=False,
                error_code="source_modified_after_verification",
            ),
            outcome="source_changed",
            error_code="source_modified_after_verification",
            source_change_reason="file_deleted",
        )
    except PermissionError:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                extraction_succeeded=False,
                error_code="permission_denied",
            ),
            outcome="io_error",
            error_code="permission_denied",
        )
    except OSError:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                extraction_succeeded=False,
                error_code="read_error",
            ),
            outcome="io_error",
            error_code="read_error",
        )

    actual_len = len(payload)
    if actual_len != file_state.manifest_bytes or actual_len != file_state.actual_bytes:
        return _VerifiedDocxReadResult(
            payload=None,
            file_state=_copy_file_state(
                file_state,
                file_exists=True,
                actual_bytes=actual_len,
                sha256_checked=False,
                integrity_passed=False,
                extraction_succeeded=False,
                error_code="source_modified_after_verification",
            ),
            outcome="source_changed",
            error_code="source_modified_after_verification",
            source_change_reason="size_changed",
        )

    if mode == "official":
        actual_digest = hashlib.sha256(payload).hexdigest().lower()
        if actual_digest != file_state.manifest_sha256:
            return _VerifiedDocxReadResult(
                payload=None,
                file_state=_copy_file_state(
                    file_state,
                    file_exists=True,
                    actual_bytes=actual_len,
                    sha256_checked=True,
                    integrity_passed=False,
                    extraction_succeeded=False,
                    error_code="source_modified_after_verification",
                ),
                outcome="source_changed",
                error_code="source_modified_after_verification",
                source_change_reason="sha256_changed",
            )

    return _VerifiedDocxReadResult(
        payload=payload,
        file_state=_copy_file_state(file_state),
        outcome="ok",
    )


def _parse_opc_xml(raw_xml: bytes) -> etree._Element:
    """Parse phần tử XML trong gói OPC với xử lý lỗi cú pháp/encoding trong phạm vi hẹp."""
    try:
        return etree.fromstring(raw_xml)
    except etree.XMLSyntaxError:
        raise DocxExtractionError(
            "corrupt_xml",
            "DOCX OPC XML payload is malformed.",
            is_corrupt=True,
        ) from None
    except UnicodeDecodeError:
        raise DocxExtractionError(
            "encoding_error",
            "DOCX OPC XML contains invalid byte encoding.",
            is_corrupt=True,
        ) from None


def _validate_opc_package_xml(payload: bytes) -> None:
    """Kiểm tra trước `[Content_Types].xml` và các tệp `*.rels` trước khi gọi `docx.Document`."""
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as zf:
            names = set(zf.namelist())
            if "[Content_Types].xml" not in names or "_rels/.rels" not in names:
                raise DocxExtractionError(
                    "missing_docx_part",
                    "DOCX package is missing required OPC metadata parts.",
                    is_corrupt=True,
                )

            try:
                content_types_bytes = zf.read("[Content_Types].xml")
            except (
                zipfile.BadZipFile,
                zipfile.LargeZipFile,
                zlib.error,
                EOFError,
                struct.error,
            ):
                raise DocxExtractionError(
                    "corrupt_zip",
                    "Failed to read [Content_Types].xml from DOCX ZIP archive.",
                    is_corrupt=True,
                ) from None

            ct_root = _parse_opc_xml(content_types_bytes)
            if ct_root.tag != f"{{{_CONTENT_TYPES_NS}}}Types":
                raise DocxExtractionError(
                    "invalid_docx_structure",
                    "DOCX [Content_Types].xml has an invalid root element.",
                    is_corrupt=True,
                )
            override_tag = f"{{{_CONTENT_TYPES_NS}}}Override"
            default_tag = f"{{{_CONTENT_TYPES_NS}}}Default"
            for child in ct_root:
                if child.tag == override_tag:
                    part_name = child.get("PartName")
                    content_type = child.get("ContentType")
                    if not part_name or not content_type:
                        raise DocxExtractionError(
                            "invalid_docx_structure",
                            "DOCX [Content_Types].xml Override entry is missing required attributes.",
                            is_corrupt=True,
                        )
                elif child.tag == default_tag:
                    extension = child.get("Extension")
                    content_type = child.get("ContentType")
                    if not extension or not content_type:
                        raise DocxExtractionError(
                            "invalid_docx_structure",
                            "DOCX [Content_Types].xml Default entry is missing required attributes.",
                            is_corrupt=True,
                        )

            rel_names = sorted(
                name
                for name in names
                if name == "_rels/.rels" or name.endswith(".rels")
            )
            rel_root_tag = f"{{{_RELATIONSHIPS_NS}}}Relationships"
            rel_item_tag = f"{{{_RELATIONSHIPS_NS}}}Relationship"
            for rel_name in rel_names:
                try:
                    rel_bytes = zf.read(rel_name)
                except (
                    zipfile.BadZipFile,
                    zipfile.LargeZipFile,
                    zlib.error,
                    EOFError,
                    struct.error,
                ):
                    raise DocxExtractionError(
                        "corrupt_zip",
                        "Failed to read relationships part from DOCX ZIP archive.",
                        is_corrupt=True,
                    ) from None

                rel_root = _parse_opc_xml(rel_bytes)
                if rel_root.tag != rel_root_tag:
                    raise DocxExtractionError(
                        "invalid_docx_structure",
                        "DOCX relationships XML has an invalid root element.",
                        is_corrupt=True,
                    )
                rel_prefix, rel_sep, rel_tail = rel_name.rpartition("/_rels/")
                base_part = (
                    f"{rel_prefix}/{rel_tail.removesuffix('.rels')}" if rel_sep else ""
                )
                for child in rel_root:
                    if child.tag == rel_item_tag:
                        rel_id = child.get("Id")
                        rel_type = child.get("Type")
                        rel_target = child.get("Target")
                        if not rel_id or not rel_type or not rel_target:
                            raise DocxExtractionError(
                                "invalid_docx_structure",
                                "DOCX relationship entry is missing required attributes.",
                                is_corrupt=True,
                            )
                        if rel_type == _AFCHUNK_REL_TYPE:
                            if (
                                child.get("TargetMode") or "Internal"
                            ).casefold() == "external":
                                raise DocxExtractionError(
                                    "invalid_docx_structure",
                                    "External w:altChunk relationship targets are forbidden.",
                                    is_corrupt=True,
                                )
                            _resolve_opc_target(base_part, rel_target)
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
        EOFError,
        struct.error,
    ):
        raise DocxExtractionError(
            "corrupt_zip",
            "File is not a valid ZIP/OPC archive.",
            is_corrupt=True,
        ) from None


def _open_docx_document(stream: BinaryIO) -> DocumentObject:
    """Mở nguồn nhị phân qua `python-docx` và ánh xạ lỗi gói ZIP/XML hỏng trong phạm vi hẹp."""
    try:
        return docx.Document(stream)
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
        EOFError,
        struct.error,
        PackageNotFoundError,
    ):
        raise DocxExtractionError(
            "corrupt_zip",
            "File is not a valid ZIP/OPC archive.",
            is_corrupt=True,
        ) from None
    except KeyError:
        raise DocxExtractionError(
            "missing_docx_part",
            "DOCX package is missing a required part or relationship.",
            is_corrupt=True,
        ) from None
    except ValueError:
        raise DocxExtractionError(
            "invalid_docx_content_type",
            "Package content type is not a valid WordprocessingML document.",
            is_corrupt=True,
        ) from None
    except (etree.XMLSyntaxError, InvalidXmlError, XmlchemyError):
        raise DocxExtractionError(
            "corrupt_xml",
            "DOCX XML payload is malformed.",
            is_corrupt=True,
        ) from None
    except UnicodeDecodeError:
        raise DocxExtractionError(
            "encoding_error",
            "DOCX XML contains invalid byte encoding.",
            is_corrupt=True,
        ) from None
    except OpcError:
        raise DocxExtractionError(
            "invalid_docx_structure",
            "DOCX OPC package structure is invalid.",
            is_corrupt=True,
        ) from None


@dataclass(frozen=True)
class _AltChunkBlock:
    """Đại diện khối `<w:altChunk r:id="..."/>` theo đúng thứ tự trong XML Word."""

    rel_id: str | None


@dataclass(frozen=True)
class _OpcRelationship:
    """Thông tin một quan hệ OPC đã phân giải từ tệp `.rels`."""

    rel_type: str
    target: str
    target_mode: str | None


def _iter_block_items(
    container: DocumentObject | _Cell,
) -> Iterator[Paragraph | Table | _AltChunkBlock]:
    """Duyệt các block trực tiếp (`Paragraph`, `Table`, `_AltChunkBlock`) đúng thứ tự XML."""
    alt_chunk_tag = qn("w:altChunk")
    p_tag = qn("w:p")
    tbl_tag = qn("w:tbl")
    rel_attr = qn("r:id")

    if hasattr(container, "_tc"):
        parent_elm = container._tc
    else:
        body = getattr(container.element, "body", None)
        if body is None:
            inner_content = getattr(container, "iter_inner_content", None)
            if callable(inner_content):
                yield from inner_content()
            return
        parent_elm = body

    for child in parent_elm.iterchildren():
        tag = child.tag
        if tag == p_tag:
            yield Paragraph(child, container)
        elif tag == tbl_tag:
            yield Table(child, container)
        elif tag == alt_chunk_tag:
            yield _AltChunkBlock(rel_id=child.get(rel_attr))


def _resolve_opc_target(base_part_path: str, target: str) -> str:
    """Giải quyết `Target` nội bộ theo quy tắc OPC, chặn URL ngoài và thoát khỏi gói ZIP."""
    if not target or "\x00" in target or "\\" in target or ":" in target:
        raise DocxExtractionError(
            "invalid_docx_structure",
            "DOCX altChunk relationship target is empty or uses an invalid URI/path.",
            is_corrupt=True,
        )

    if target.startswith("/"):
        raw_segments = target.lstrip("/").split("/")
    else:
        base_dir = base_part_path.rpartition("/")[0]
        base_segments = [seg for seg in base_dir.split("/") if seg]
        raw_segments = base_segments + target.split("/")

    stack: list[str] = []
    for seg in raw_segments:
        if not seg or seg == ".":
            continue
        if seg == "..":
            if not stack:
                raise DocxExtractionError(
                    "invalid_docx_structure",
                    "DOCX altChunk relationship target escapes package root.",
                    is_corrupt=True,
                )
            stack.pop()
        else:
            stack.append(seg)

    if not stack or target.endswith("/"):
        raise DocxExtractionError(
            "invalid_docx_structure",
            "DOCX altChunk relationship target does not resolve to a package file.",
            is_corrupt=True,
        )
    return "/".join(stack)


def _split_media_type(raw_content_type: str) -> tuple[str, str | None]:
    """Tách media type và tham số `charset` (nếu có) từ header `[Content_Types].xml`."""
    parts = [segment.strip() for segment in raw_content_type.split(";")]
    media_type = parts[0].casefold()
    charset: str | None = None
    for param in parts[1:]:
        if "=" in param:
            key, _, val = param.partition("=")
            if key.strip().casefold() == "charset":
                cleaned = val.strip().strip('"').strip("'")
                if cleaned:
                    charset = cleaned
    return media_type, charset


class _AltChunkContext:
    """Bộ giải mã `w:altChunk` khép kín từ `payload` bytes đã kiểm định, không đọc lại đĩa."""

    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self._zip: zipfile.ZipFile | None = None
        self._info_by_name: dict[str, zipfile.ZipInfo] = {}
        self._main_part_path = "word/document.xml"
        self._rels: dict[str, _OpcRelationship] = {}
        self._duplicate_rids: set[str] = set()
        self._override_types: dict[str, tuple[str, str | None]] = {}
        self._default_types: dict[str, tuple[str, str | None]] = {}
        self._parts_seen = 0
        self._total_bytes_read = 0
        self._initialized = False

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()
            self._zip = None

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        try:
            zf = zipfile.ZipFile(io.BytesIO(self._payload), "r")
        except (
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
            zlib.error,
            EOFError,
            struct.error,
        ):
            raise DocxExtractionError(
                "corrupt_zip",
                "File is not a valid ZIP/OPC archive.",
                is_corrupt=True,
            ) from None

        self._zip = zf
        self._info_by_name = {info.filename: info for info in zf.infolist()}

        # Đọc bảng Content-Types
        ct_bytes = self._read_zip_member_bytes(
            "[Content_Types].xml", max_bytes=DEFAULT_MAX_DOCX_BYTES
        )
        ct_root = _parse_opc_xml(ct_bytes)
        override_tag = f"{{{_CONTENT_TYPES_NS}}}Override"
        default_tag = f"{{{_CONTENT_TYPES_NS}}}Default"
        for child in ct_root:
            if child.tag == override_tag:
                part_name = child.get("PartName")
                raw_ct = child.get("ContentType")
                if part_name and raw_ct:
                    self._override_types[part_name.lstrip("/").casefold()] = (
                        _split_media_type(raw_ct)
                    )
            elif child.tag == default_tag:
                ext = child.get("Extension")
                raw_ct = child.get("ContentType")
                if ext and raw_ct:
                    self._default_types[ext.lstrip(".").casefold()] = _split_media_type(
                        raw_ct
                    )

        # Xác định part tài liệu chính từ `_rels/.rels`
        if "_rels/.rels" in self._info_by_name:
            pkg_rels_bytes = self._read_zip_member_bytes(
                "_rels/.rels", max_bytes=DEFAULT_MAX_DOCX_BYTES
            )
            pkg_rels_root = _parse_opc_xml(pkg_rels_bytes)
            for child in pkg_rels_root:
                if (
                    child.tag == f"{{{_RELATIONSHIPS_NS}}}Relationship"
                    and child.get("Type") == _OFFICE_DOCUMENT_REL_TYPE
                    and child.get("TargetMode", "Internal").casefold() != "external"
                ):
                    target = child.get("Target")
                    if target:
                        candidate = _resolve_opc_target("", target)
                        if candidate in self._info_by_name:
                            self._main_part_path = candidate
                            break

        # Đọc tệp `.rels` tương ứng của tài liệu chính
        parent_dir, _, doc_name = self._main_part_path.rpartition("/")
        doc_rels_path = (
            f"{parent_dir}/_rels/{doc_name}.rels"
            if parent_dir
            else f"_rels/{doc_name}.rels"
        )
        if doc_rels_path in self._info_by_name:
            doc_rels_bytes = self._read_zip_member_bytes(
                doc_rels_path, max_bytes=DEFAULT_MAX_DOCX_BYTES
            )
            doc_rels_root = _parse_opc_xml(doc_rels_bytes)
            rel_tag = f"{{{_RELATIONSHIPS_NS}}}Relationship"
            for child in doc_rels_root:
                if child.tag != rel_tag:
                    continue
                rid = child.get("Id")
                rel_type = child.get("Type")
                target = child.get("Target")
                target_mode = child.get("TargetMode")
                if not rid or not rel_type or not target:
                    continue
                if rid in self._rels:
                    self._duplicate_rids.add(rid)
                else:
                    self._rels[rid] = _OpcRelationship(
                        rel_type=rel_type,
                        target=target,
                        target_mode=target_mode,
                    )

        self._initialized = True

    def _read_zip_member_bytes(self, part_name: str, *, max_bytes: int) -> bytes:
        assert self._zip is not None
        info = self._info_by_name.get(part_name)
        if info is None:
            raise DocxExtractionError(
                "missing_docx_part",
                "DOCX package is missing a referenced internal part.",
                is_corrupt=True,
            )
        if info.file_size > max_bytes:
            raise DocxExtractionError(
                "file_too_large",
                "DOCX internal part exceeds the configured maximum size limit.",
                is_corrupt=False,
            )
        try:
            with self._zip.open(info, "r") as stream:
                return _read_bounded_binary_stream(stream, max_docx_bytes=max_bytes)
        except DocxExtractionError:
            raise
        except (
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
            zlib.error,
            EOFError,
            struct.error,
            RuntimeError,
        ):
            raise DocxExtractionError(
                "corrupt_zip",
                "Failed to decompress embedded part from DOCX ZIP archive.",
                is_corrupt=True,
            ) from None

    def _lookup_content_type(self, part_name: str) -> tuple[str | None, str | None]:
        override = self._override_types.get(part_name.casefold())
        if override is not None:
            return override
        leaf = part_name.rsplit("/", 1)[-1]
        if "." in leaf:
            ext = leaf.rsplit(".", 1)[-1].casefold()
            default_ct = self._default_types.get(ext)
            if default_ct is not None:
                return default_ct
        return None, None

    def extract_altchunk(
        self,
        block: _AltChunkBlock,
        *,
        table_cell_separator: str,
    ) -> tuple[str, str, bool]:
        self._ensure_initialized()
        if self._parts_seen >= _MAX_ALTCHUNK_PARTS:
            raise DocxExtractionError(
                "invalid_docx_structure",
                "DOCX contains too many altChunk elements.",
                is_corrupt=True,
            )

        rel_id = block.rel_id
        if not rel_id or not rel_id.strip():
            raise DocxExtractionError(
                "invalid_docx_structure",
                "DOCX w:altChunk element is missing r:id attribute.",
                is_corrupt=True,
            )
        if rel_id in self._duplicate_rids:
            raise DocxExtractionError(
                "invalid_docx_structure",
                "DOCX altChunk references a duplicated relationship Id.",
                is_corrupt=True,
            )
        rel = self._rels.get(rel_id)
        if rel is None:
            raise DocxExtractionError(
                "missing_docx_part",
                "DOCX altChunk references a missing relationship.",
                is_corrupt=True,
            )
        if rel.rel_type != _AFCHUNK_REL_TYPE:
            raise DocxExtractionError(
                "invalid_docx_structure",
                "DOCX altChunk references a non-aFChunk relationship type.",
                is_corrupt=True,
            )
        if rel.target_mode is not None and rel.target_mode.casefold() == "external":
            raise DocxExtractionError(
                "invalid_docx_structure",
                "External w:altChunk relationship targets are forbidden.",
                is_corrupt=True,
            )

        part_name = _resolve_opc_target(self._main_part_path, rel.target)
        remaining_total = _MAX_ALTCHUNK_TOTAL_BYTES - self._total_bytes_read
        if remaining_total <= 0:
            raise DocxExtractionError(
                "file_too_large",
                "Total DOCX altChunk payload exceeds the configured size limit.",
                is_corrupt=False,
            )
        part_limit = min(_MAX_ALTCHUNK_PART_BYTES, remaining_total)

        media_type, ct_charset = self._lookup_content_type(part_name)
        if media_type is None or (
            media_type not in _MHTML_CONTENT_TYPES
            and media_type not in _HTML_CONTENT_TYPES
        ):
            raise DocxExtractionError(
                "invalid_docx_content_type",
                "DOCX altChunk uses an unsupported embedded content type.",
                is_corrupt=True,
            )

        raw_part_bytes = self._read_zip_member_bytes(part_name, max_bytes=part_limit)
        self._parts_seen += 1
        self._total_bytes_read += len(raw_part_bytes)

        if media_type in _MHTML_CONTENT_TYPES:
            html_bytes, mime_charset = _extract_html_bytes_from_mhtml(raw_part_bytes)
            effective_charset = mime_charset or ct_charset
        else:
            html_bytes = raw_part_bytes
            effective_charset = ct_charset

        html_text = _decode_html_bytes(html_bytes, declared_charset=effective_charset)
        return _extract_html_text(html_text, table_cell_separator=table_cell_separator)


def _extract_raw_mime_body_bytes(part: Message) -> bytes:
    """Lấy nguyên văn byte phần thân của một leaf MIME part trước bước chuyển đổi `decode=False`."""
    raw_msg = part.as_bytes(policy=email.policy.default.clone(linesep="\n"))
    if b"\n\n" not in raw_msg:
        raise DocxExtractionError(
            "invalid_docx_structure",
            "MHTML leaf part is missing MIME header/body separator.",
            is_corrupt=True,
        )
    return raw_msg.split(b"\n\n", 1)[1]


def _decode_mime_part_bytes(part: Message) -> bytes:
    """Giải mã nghiêm ngặt `Content-Transfer-Encoding` của một MIME part chứa HTML."""
    cte = (part.get("Content-Transfer-Encoding") or "").strip().casefold()
    if cte not in _SAFE_PASSTHROUGH_CTES and cte not in ("quoted-printable", "base64"):
        raise DocxExtractionError(
            "encoding_error",
            "MHTML HTML part specifies an unsupported Content-Transfer-Encoding.",
            is_corrupt=True,
        )

    if cte == "base64":
        raw_b64 = _extract_raw_mime_body_bytes(part)
        compact = b"".join(raw_b64.split())
        try:
            decoded = base64.b64decode(compact, validate=True)
        except (binascii.Error, ValueError):
            raise DocxExtractionError(
                "encoding_error",
                "MHTML base64 HTML part contains malformed base64 data.",
                is_corrupt=True,
            ) from None
    elif cte == "quoted-printable":
        raw_qp = _extract_raw_mime_body_bytes(part)
        if _INVALID_QP_RE.search(raw_qp) is not None:
            raise DocxExtractionError(
                "encoding_error",
                "MHTML quoted-printable HTML part contains malformed escape sequences.",
                is_corrupt=True,
            )
        decoded = quopri.decodestring(raw_qp)
    else:
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            raise DocxExtractionError(
                "invalid_docx_structure",
                "MHTML HTML part could not be decoded to bytes.",
                is_corrupt=True,
            )
        decoded = payload

    if len(decoded) > _MAX_ALTCHUNK_PART_BYTES:
        raise DocxExtractionError(
            "file_too_large",
            "Decoded MHTML HTML payload exceeds the maximum size limit.",
            is_corrupt=False,
        )
    return decoded


def _collect_bounded_mime_parts(root: Message) -> list[Message]:
    """Duyệt cây MIME với giới hạn số lượng part và bắt mọi `defects` từ `email.parser`."""
    parts: list[Message] = []
    for part in root.walk():
        if len(parts) >= _MAX_MIME_PARTS:
            raise DocxExtractionError(
                "invalid_docx_structure",
                "MHTML container exceeds maximum MIME part count.",
                is_corrupt=True,
            )
        if part.defects:
            raise DocxExtractionError(
                "invalid_docx_structure",
                "MHTML container contains MIME syntax or structure defects.",
                is_corrupt=True,
            )
        parts.append(part)
    return parts


def _is_attachment_disposition(part: Message) -> bool:
    disposition = part.get_content_disposition()
    return disposition == "attachment"


def _normalize_cid(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if cleaned.startswith("<") and cleaned.endswith(">"):
        cleaned = cleaned[1:-1].strip()
    return cleaned or None


def _select_html_part_from_mime(part: Message) -> Message | None:
    """Chọn đúng một part HTML chính từ cấu trúc MIME, bỏ qua `text/plain` và đính kèm."""
    if _is_attachment_disposition(part):
        return None

    content_type = part.get_content_type().casefold()
    if content_type in _HTML_CONTENT_TYPES:
        return part

    if content_type == "multipart/related":
        subparts = part.get_payload()
        if not isinstance(subparts, list) or not subparts:
            return None
        start_cid = _normalize_cid(part.get_param("start"))
        if isinstance(start_cid, str):
            for child in subparts:
                if (
                    isinstance(child, Message)
                    and _normalize_cid(child.get("Content-ID")) == start_cid
                ):
                    return _select_html_part_from_mime(child)
            raise DocxExtractionError(
                "missing_docx_part",
                "MHTML multipart/related start Content-ID target is missing.",
                is_corrupt=True,
            )
        for child in subparts:
            if isinstance(child, Message) and not _is_attachment_disposition(child):
                return _select_html_part_from_mime(child)
        return None

    if content_type in ("multipart/alternative", "multipart/mixed"):
        subparts = part.get_payload()
        if not isinstance(subparts, list):
            return None
        for child in subparts:
            if isinstance(child, Message):
                candidate = _select_html_part_from_mime(child)
                if candidate is not None:
                    return candidate
        return None

    return None


def _extract_html_bytes_from_mhtml(raw_bytes: bytes) -> tuple[bytes, str | None]:
    """Parse MHTML bằng `email.parser.BytesParser` và trích xuất HTML chính + charset."""
    parser = email.parser.BytesParser(policy=email.policy.default)
    msg = parser.parsebytes(raw_bytes)
    if msg.get("Content-Type") is None:
        raise DocxExtractionError(
            "invalid_docx_content_type",
            "MHTML container is missing a top-level Content-Type header.",
            is_corrupt=True,
        )

    all_parts = _collect_bounded_mime_parts(msg)
    top_ct = msg.get_content_type().casefold()

    target_root: Message = msg
    if top_ct == "message/rfc822":
        inner = next((p for p in all_parts[1:] if not p.is_multipart()), None)
        multipart_inner = next((p for p in all_parts[1:] if p.is_multipart()), None)
        if multipart_inner is not None:
            target_root = multipart_inner
        elif inner is not None:
            target_root = inner
    elif top_ct not in _MIME_CONTAINER_TYPES and top_ct not in _HTML_CONTENT_TYPES:
        raise DocxExtractionError(
            "invalid_docx_content_type",
            "MHTML container does not declare a supported HTML or multipart content type.",
            is_corrupt=True,
        )

    html_part = _select_html_part_from_mime(target_root)
    if html_part is None:
        raise DocxExtractionError(
            "missing_docx_part",
            "MHTML container does not contain an extractable HTML body part.",
            is_corrupt=True,
        )

    html_bytes = _decode_mime_part_bytes(html_part)
    declared_charset = html_part.get_content_charset()
    return html_bytes, declared_charset


def _detect_html_charset(raw_bytes: bytes, declared_charset: str | None) -> str:
    """Xác định charset theo thứ tự: BOM -> MIME/CT header -> `<meta>`/`<?xml?>` -> `utf-8`."""
    if raw_bytes.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if raw_bytes.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"

    candidate = declared_charset.strip() if declared_charset else None
    if not candidate:
        head_ascii = raw_bytes[:4096].decode("ascii", errors="ignore")
        meta_match = _META_CHARSET_RE.search(head_ascii)
        if meta_match is not None:
            candidate = meta_match.group(1).strip()
        else:
            xml_match = _XML_ENCODING_RE.search(head_ascii)
            if xml_match is not None:
                candidate = xml_match.group(1).strip()

    return candidate or "utf-8"


def _decode_html_bytes(raw_bytes: bytes, *, declared_charset: str | None) -> str:
    """Giải mã nghiêm ngặt HTML bytes sang `str`, từ chối byte hỏng hoặc charset lạ."""
    encoding = _detect_html_charset(raw_bytes, declared_charset)
    try:
        codecs.lookup(encoding)
    except LookupError:
        raise DocxExtractionError(
            "encoding_error",
            "HTML/MHTML specifies an unknown character encoding.",
            is_corrupt=True,
        ) from None

    try:
        text = raw_bytes.decode(encoding, errors="strict")
    except UnicodeDecodeError:
        raise DocxExtractionError(
            "encoding_error",
            "HTML/MHTML contains invalid byte sequences for its character encoding.",
            is_corrupt=True,
        ) from None

    if encoding == "utf-16" and text.startswith("\ufeff"):
        text = text[1:]
    return text


def _is_hidden_html_element(element: etree._Element) -> bool:
    if element.get("hidden") is not None:
        return True
    style = element.get("style")
    return bool(style and _DISPLAY_NONE_RE.search(style) is not None)


def _collapse_html_source_newlines(text: str, *, preserve_pre: bool) -> str:
    if preserve_pre:
        return text.replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


class _HtmlTextExtractor:
    """Trình trích xuất DOM HTML bảo toàn thứ tự khối, thẻ inline, `tail`, thực thể và bảng."""

    def __init__(self, *, table_cell_separator: str) -> None:
        self._table_cell_separator = table_cell_separator
        self._raw_blocks: list[str] = []
        self._effective_blocks: list[str] = []
        self._inline_parts: list[str] = []
        self._has_tables = False

    def _flush_inline(self, *, force_line: bool = False) -> None:
        if not self._inline_parts:
            if force_line:
                self._raw_blocks.append("")
                self._effective_blocks.append("")
            return
        combined = "".join(self._inline_parts)
        self._inline_parts.clear()
        stripped = combined.strip(_STYLE_INLINE_WHITESPACE)
        if stripped or force_line:
            self._raw_blocks.append(stripped)
            self._effective_blocks.append(stripped)

    def _append_inline_text(self, text: str | None, *, preserve_pre: bool) -> None:
        if text:
            self._inline_parts.append(
                _collapse_html_source_newlines(text, preserve_pre=preserve_pre)
            )

    def _collect_table_rows(
        self, table_el: etree._Element, *, depth: int
    ) -> list[etree._Element]:
        if depth > _MAX_HTML_DEPTH:
            raise DocxExtractionError(
                "invalid_docx_structure",
                "HTML nesting depth exceeds the supported limit.",
                is_corrupt=True,
            )
        rows: list[etree._Element] = []
        for child in table_el:
            tag = child.tag.casefold() if isinstance(child.tag, str) else ""
            if tag == "tr":
                rows.append(child)
            elif tag in ("thead", "tbody", "tfoot"):
                rows.extend(self._collect_table_rows(child, depth=depth + 1))
        return rows

    def _extract_html_table(
        self, table_el: etree._Element, *, depth: int
    ) -> tuple[str, str]:
        if depth > _MAX_HTML_DEPTH:
            raise DocxExtractionError(
                "invalid_docx_structure",
                "HTML table nesting depth exceeds the supported limit.",
                is_corrupt=True,
            )
        self._has_tables = True
        raw_rows: list[str] = []
        effective_rows: list[str] = []

        for row_el in self._collect_table_rows(table_el, depth=depth + 1):
            cell_raw_values: list[str] = []
            cell_effective_values: list[str] = []
            for cell_el in row_el:
                cell_tag = (
                    cell_el.tag.casefold() if isinstance(cell_el.tag, str) else ""
                )
                if cell_tag not in ("td", "th"):
                    continue
                sub_extractor = _HtmlTextExtractor(
                    table_cell_separator=self._table_cell_separator
                )
                sub_extractor.visit_children(
                    cell_el, depth=depth + 2, preserve_pre=False
                )
                cell_raw, cell_effective, _ = sub_extractor.finalize()
                cell_raw_values.append(cell_raw)
                if cell_effective.strip():
                    cell_effective_values.append(cell_effective)

            if cell_raw_values:
                raw_rows.append(self._table_cell_separator.join(cell_raw_values))
            if cell_effective_values:
                effective_rows.append(" ".join(cell_effective_values))

        return "\n".join(raw_rows), "\n".join(effective_rows)

    def visit_children(
        self, element: etree._Element, *, depth: int, preserve_pre: bool
    ) -> None:
        if depth > _MAX_HTML_DEPTH:
            raise DocxExtractionError(
                "invalid_docx_structure",
                "HTML DOM depth exceeds the supported limit.",
                is_corrupt=True,
            )
        self._append_inline_text(element.text, preserve_pre=preserve_pre)
        for child in element:
            self.visit_node(child, depth=depth + 1, preserve_pre=preserve_pre)

    def visit_node(self, node: Any, *, depth: int, preserve_pre: bool = False) -> None:
        if depth > _MAX_HTML_DEPTH:
            raise DocxExtractionError(
                "invalid_docx_structure",
                "HTML DOM depth exceeds the supported limit.",
                is_corrupt=True,
            )
        if not isinstance(node.tag, str):
            # Comment hoặc ProcessingInstruction: bỏ nội dung thẻ, giữ nguyên `.tail`.
            self._append_inline_text(node.tail, preserve_pre=preserve_pre)
            return

        tag = node.tag.casefold()
        if tag in _HTML_SKIP_TAGS or _is_hidden_html_element(node):
            self._append_inline_text(node.tail, preserve_pre=preserve_pre)
            return

        if tag == "br":
            self._flush_inline(force_line=True)
            self._append_inline_text(node.tail, preserve_pre=preserve_pre)
            return

        if tag == "table":
            self._flush_inline()
            tbl_raw, tbl_effective = self._extract_html_table(node, depth=depth)
            self._raw_blocks.append(tbl_raw)
            if tbl_effective:
                self._effective_blocks.append(tbl_effective)
            self._append_inline_text(node.tail, preserve_pre=preserve_pre)
            return

        if tag in _HTML_BLOCK_TAGS or tag in ("html", "body"):
            self._flush_inline()
            child_preserve_pre = preserve_pre or tag == "pre"
            self.visit_children(node, depth=depth, preserve_pre=child_preserve_pre)
            self._flush_inline()
            self._append_inline_text(node.tail, preserve_pre=preserve_pre)
            return

        # Thẻ inline (`span`, `b`, `i`, `a`, `strong`, ...): nối liên tiếp không tạo dòng/khoảng trắng giả
        self._append_inline_text(node.text, preserve_pre=preserve_pre)
        for child in node:
            self.visit_node(child, depth=depth + 1, preserve_pre=preserve_pre)
        self._append_inline_text(node.tail, preserve_pre=preserve_pre)

    def finalize(self) -> tuple[str, str, bool]:
        self._flush_inline()
        return (
            "\n".join(self._raw_blocks),
            "\n".join(self._effective_blocks),
            self._has_tables,
        )


def _extract_html_text(
    html_text: str,
    *,
    table_cell_separator: str,
) -> tuple[str, str, bool]:
    """Trích xuất `(raw_text, effective_text, has_tables)` từ chuỗi HTML đầy đủ hoặc fragment."""
    if not html_text or all(ch in _STYLE_INLINE_WHITESPACE for ch in html_text):
        return "", "", False

    parser = lxml_html.HTMLParser(no_network=True, huge_tree=False)
    try:
        root = lxml_html.fromstring(html_text, parser=parser)
    except etree.ParserError:
        try:
            fragments = lxml_html.fragments_fromstring(html_text, parser=parser)
        except (etree.XMLSyntaxError, etree.ParserError, ValueError, AssertionError):
            raise DocxExtractionError(
                "corrupt_xml",
                "Embedded HTML payload could not be parsed.",
                is_corrupt=True,
            ) from None
        extractor = _HtmlTextExtractor(table_cell_separator=table_cell_separator)
        for frag in fragments:
            if isinstance(frag, str):
                extractor._append_inline_text(frag, preserve_pre=False)
            else:
                extractor.visit_node(frag, depth=1)
        return extractor.finalize()
    except (etree.XMLSyntaxError, ValueError):
        raise DocxExtractionError(
            "corrupt_xml",
            "Embedded HTML payload could not be parsed.",
            is_corrupt=True,
        ) from None

    extractor = _HtmlTextExtractor(table_cell_separator=table_cell_separator)
    root_tag = root.tag.casefold() if isinstance(root.tag, str) else ""
    if root_tag == "html":
        body_nodes = [
            child
            for child in root
            if isinstance(child.tag, str) and child.tag.casefold() == "body"
        ]
        if body_nodes:
            for body_el in body_nodes:
                extractor.visit_node(body_el, depth=1)
        else:
            for child in root:
                if (
                    isinstance(child.tag, str)
                    and child.tag.casefold() in _HTML_SKIP_TAGS
                ):
                    continue
                extractor.visit_node(child, depth=1)
    else:
        extractor.visit_node(root, depth=1)

    return extractor.finalize()


def _validate_table_xml(table: Table) -> None:
    """Kiểm tra cấu trúc XML `w:gridSpan` và `w:vMerge` của bảng trước khi duyệt `python-docx`."""
    tr_tag = qn("w:tr")
    tc_tag = qn("w:tc")
    tc_pr_tag = qn("w:tcPr")
    grid_span_tag = qn("w:gridSpan")
    v_merge_tag = qn("w:vMerge")
    val_attr = qn("w:val")

    row_idx = 0
    for tr in table._tbl.iterchildren():
        if tr.tag != tr_tag:
            continue
        for tc in tr.iterchildren():
            if tc.tag != tc_tag:
                continue
            for tc_child in tc.iterchildren():
                if tc_child.tag != tc_pr_tag:
                    continue
                for prop in tc_child.iterchildren():
                    if prop.tag == grid_span_tag:
                        raw_val = prop.get(val_attr)
                        if raw_val is None:
                            raise DocxExtractionError(
                                "invalid_docx_structure",
                                "DOCX table w:gridSpan is missing w:val attribute.",
                                is_corrupt=True,
                            )
                        try:
                            span_val = int(raw_val)
                        except ValueError:
                            raise DocxExtractionError(
                                "invalid_docx_structure",
                                "DOCX table w:gridSpan has a non-integer w:val attribute.",
                                is_corrupt=True,
                            ) from None
                        if span_val < 1:
                            raise DocxExtractionError(
                                "invalid_docx_structure",
                                "DOCX table w:gridSpan w:val must be >= 1.",
                                is_corrupt=True,
                            )
                    elif prop.tag == v_merge_tag:
                        raw_vmerge = prop.get(val_attr)
                        if raw_vmerge not in (None, "continue", "restart"):
                            raise DocxExtractionError(
                                "invalid_docx_structure",
                                "DOCX table w:vMerge has an invalid w:val attribute.",
                                is_corrupt=True,
                            )
                        if row_idx == 0 and raw_vmerge in (None, "continue"):
                            raise DocxExtractionError(
                                "invalid_docx_structure",
                                "DOCX table has invalid w:vMerge continuation on first row.",
                                is_corrupt=True,
                            )
        row_idx += 1


def _read_paragraph_text(paragraph: Paragraph) -> str:
    """Đọc `paragraph.text` với xử lý lỗi parser XML/encoding trong phạm vi hẹp."""
    try:
        return paragraph.text
    except (etree.XMLSyntaxError, InvalidXmlError, XmlchemyError):
        raise DocxExtractionError(
            "corrupt_xml",
            "DOCX paragraph XML payload is malformed.",
            is_corrupt=True,
        ) from None
    except UnicodeDecodeError:
        raise DocxExtractionError(
            "encoding_error",
            "DOCX paragraph XML contains invalid byte encoding.",
            is_corrupt=True,
        ) from None


def _get_table_rows(table: Table) -> Any:
    """Truy cập `table.rows` với xử lý lỗi XML/cấu trúc bảng trong phạm vi hẹp."""
    try:
        return table.rows
    except (etree.XMLSyntaxError, InvalidXmlError, XmlchemyError):
        raise DocxExtractionError(
            "corrupt_xml",
            "DOCX table XML payload is malformed.",
            is_corrupt=True,
        ) from None
    except ValueError:
        raise DocxExtractionError(
            "invalid_docx_structure",
            "DOCX table XML structure is invalid.",
            is_corrupt=True,
        ) from None


def _get_row_cells(row: Any) -> Any:
    """Truy cập `row.cells` với xử lý lỗi XML/cấu trúc bảng trong phạm vi hẹp."""
    try:
        return row.cells
    except (etree.XMLSyntaxError, InvalidXmlError, XmlchemyError):
        raise DocxExtractionError(
            "corrupt_xml",
            "DOCX table row XML payload is malformed.",
            is_corrupt=True,
        ) from None
    except ValueError:
        raise DocxExtractionError(
            "invalid_docx_structure",
            "DOCX table row XML structure is invalid.",
            is_corrupt=True,
        ) from None


def _extract_cell_blocks(
    cell: _Cell,
    table_cell_separator: str,
    *,
    altchunk_ctx: _AltChunkContext | None = None,
) -> tuple[str, str]:
    """Trích xuất chuỗi thô và chuỗi nội dung thực (không separator) của một ô bảng."""
    raw_parts: list[str] = []
    effective_parts: list[str] = []

    for item in _iter_block_items(cell):
        if isinstance(item, Paragraph):
            text = _read_paragraph_text(item)
            raw_parts.append(text)
            effective_parts.append(text)
        elif isinstance(item, Table):
            tbl_raw, tbl_effective = _extract_table_block(
                item, table_cell_separator, altchunk_ctx=altchunk_ctx
            )
            raw_parts.append(tbl_raw)
            if tbl_effective:
                effective_parts.append(tbl_effective)
        elif isinstance(item, _AltChunkBlock):
            if altchunk_ctx is None:
                raise DocxExtractionError(
                    "invalid_docx_structure",
                    "DOCX altChunk encountered without package context.",
                    is_corrupt=True,
                )
            alt_raw, alt_effective, alt_has_tables = altchunk_ctx.extract_altchunk(
                item, table_cell_separator=table_cell_separator
            )
            if alt_raw or alt_has_tables:
                raw_parts.append(alt_raw)
            if alt_effective:
                effective_parts.append(alt_effective)

    return "\n".join(raw_parts), "\n".join(effective_parts)


def _extract_table_block(
    table: Table,
    table_cell_separator: str,
    *,
    altchunk_ctx: _AltChunkContext | None = None,
) -> tuple[str, str]:
    """Trích xuất bảng theo hàng và ô từ trái sang phải, khử ô gộp bằng XML `<w:tc>`."""
    _validate_table_xml(table)
    seen_tcs: set[Any] = set()
    raw_rows: list[str] = []
    effective_rows: list[str] = []

    for row in _get_table_rows(table):
        row_raw_cells: list[str] = []
        row_effective_cells: list[str] = []
        for cell in _get_row_cells(row):
            tc = cell._tc
            # Dùng chính phần tử XML `<w:tc>` (không dùng id() tạm thời) để khử ô gộp ngang/dọc
            # mà không bỏ nhầm các ô độc lập có cùng nội dung chữ.
            if tc in seen_tcs:
                continue
            seen_tcs.add(tc)

            cell_raw, cell_effective = _extract_cell_blocks(
                cell, table_cell_separator, altchunk_ctx=altchunk_ctx
            )
            row_raw_cells.append(cell_raw)
            if cell_effective.strip():
                row_effective_cells.append(cell_effective)

        if row_raw_cells:
            raw_rows.append(table_cell_separator.join(row_raw_cells))
        if row_effective_cells:
            effective_rows.append(" ".join(row_effective_cells))

    return "\n".join(raw_rows), "\n".join(effective_rows)


def _extract_docx_payload(
    payload: bytes,
    *,
    table_cell_separator: str = " | ",
) -> tuple[str, str, bool]:
    """Parse payload DOCX và trả về `(raw_text, effective_text_without_separators, has_tables)`."""
    if not isinstance(table_cell_separator, str):
        raise TypeError("table_cell_separator must be a str.")

    _validate_opc_package_xml(payload)
    doc = _open_docx_document(io.BytesIO(payload))
    body = getattr(doc.element, "body", None)
    if body is None or getattr(body, "tag", None) != qn("w:body"):
        raise DocxExtractionError(
            "invalid_docx_structure",
            "DOCX main document XML is missing a valid w:body element.",
            is_corrupt=True,
        )

    altchunk_ctx = _AltChunkContext(payload)
    raw_blocks: list[str] = []
    effective_blocks: list[str] = []
    has_tables = False
    try:
        for block in _iter_block_items(doc):
            if isinstance(block, Paragraph):
                text = _read_paragraph_text(block)
                raw_blocks.append(text)
                effective_blocks.append(text)
            elif isinstance(block, Table):
                has_tables = True
                tbl_raw, tbl_effective = _extract_table_block(
                    block, table_cell_separator, altchunk_ctx=altchunk_ctx
                )
                raw_blocks.append(tbl_raw)
                if tbl_effective:
                    effective_blocks.append(tbl_effective)
            elif isinstance(block, _AltChunkBlock):
                alt_raw, alt_effective, alt_has_tables = altchunk_ctx.extract_altchunk(
                    block, table_cell_separator=table_cell_separator
                )
                if alt_has_tables:
                    has_tables = True
                if alt_raw or alt_has_tables:
                    raw_blocks.append(alt_raw)
                if alt_effective:
                    effective_blocks.append(alt_effective)
    finally:
        altchunk_ctx.close()

    return "\n".join(raw_blocks), "\n".join(effective_blocks), has_tables


def extract_docx_text(
    docx_path: Path | BinaryIO,
    *,
    table_cell_separator: str = " | ",
    max_docx_bytes: int = DEFAULT_MAX_DOCX_BYTES,
) -> str:
    """Trích xuất văn bản từ đoạn văn và bảng trong tệp DOCX theo đúng thứ tự tài liệu."""
    effective_max = _validate_max_docx_bytes(max_docx_bytes)
    if isinstance(docx_path, (Path, str)):
        payload = _read_unverified_docx_bytes(
            Path(docx_path), max_docx_bytes=effective_max
        )
    elif hasattr(docx_path, "read"):
        payload = _read_bounded_binary_stream(docx_path, max_docx_bytes=effective_max)
    else:
        raise TypeError("docx_path must be a Path or a binary file-like object.")

    raw_text, _, _ = _extract_docx_payload(
        payload, table_cell_separator=table_cell_separator
    )
    return raw_text


def classify_extracted_docx_text(
    raw_text: str,
    effective_text: str,
    kind: DocxKind,
    *,
    min_char_length: int,
) -> tuple[Literal["extracted", "empty", "too_short"], list[QualityFlag]]:
    """Phân loại kết quả sau parse thành `extracted`, `empty`, hoặc `too_short`."""
    del raw_text
    _validate_docx_kind(kind)
    effective_threshold = _validate_min_char_length(min_char_length)

    trimmed = effective_text.strip()
    if not trimmed:
        return "empty", [_EMPTY_FLAG_BY_KIND[kind]]
    if len(trimmed) < effective_threshold:
        return "too_short", [_TOO_SHORT_FLAG_BY_KIND[kind]]
    return "extracted", []


def extract_verified_docx_file(
    file_state: FileVerificationState,
    kind: DocxKind,
    *,
    raw_data_dir: Path,
    record_flags: Sequence[QualityFlag] = (),
    table_cell_separator: str = " | ",
    min_char_length: int = 50,
    is_trial_run: bool = False,
    skip_sha256_used: bool = False,
    line_number: int | None = None,
    max_docx_bytes: int = DEFAULT_MAX_DOCX_BYTES,
) -> DocxFileExtractionResult:
    """Kiểm tra điều kiện, đọc an toàn và trích xuất một tệp DOCX đã qua Bước 2."""
    _validate_docx_kind(kind)
    effective_min_len = _validate_min_char_length(min_char_length)
    effective_max_bytes = _validate_max_docx_bytes(max_docx_bytes)

    decision = should_extract_docx(
        file_state,
        kind,
        record_flags=record_flags,
        is_trial_run=is_trial_run,
        skip_sha256_used=skip_sha256_used,
    )
    if not decision.eligible:
        return DocxFileExtractionResult(
            kind=kind,
            file_state=_copy_file_state(file_state),
            raw_text=None,
            outcome="skipped",
            added_flags=[],
            skip_reason=decision.skip_reason,
            error_code=None,
            used_skip_sha256_trial=False,
        )

    assert decision.mode in ("official", "trial_skip_sha256")
    used_trial_skip = decision.mode == "trial_skip_sha256"
    line_prefix = f"line {line_number} " if line_number is not None else ""

    read_result = _read_verified_docx_bytes(
        file_state,
        raw_data_dir=raw_data_dir,
        mode=decision.mode,
        max_docx_bytes=effective_max_bytes,
    )
    if read_result.outcome == "source_changed":
        LOGGER.warning(
            "DOCX %s(%s) rejected before parse (%s:%s); re-verification required.",
            line_prefix,
            kind,
            read_result.error_code,
            read_result.source_change_reason,
        )
        return DocxFileExtractionResult(
            kind=kind,
            file_state=read_result.file_state,
            raw_text=None,
            outcome="source_changed",
            added_flags=[],
            skip_reason=None,
            error_code=read_result.error_code,
            used_skip_sha256_trial=used_trial_skip,
        )
    if read_result.outcome == "io_error":
        LOGGER.warning(
            "DOCX %s(%s) read failed (%s).",
            line_prefix,
            kind,
            read_result.error_code,
        )
        return DocxFileExtractionResult(
            kind=kind,
            file_state=read_result.file_state,
            raw_text=None,
            outcome="io_error",
            added_flags=[],
            skip_reason=None,
            error_code=read_result.error_code,
            used_skip_sha256_trial=used_trial_skip,
        )

    assert read_result.payload is not None
    payload = read_result.payload
    verified_state = read_result.file_state

    try:
        raw_text, effective_text, has_tables = _extract_docx_payload(
            payload, table_cell_separator=table_cell_separator
        )
    except DocxExtractionError as exc:
        LOGGER.warning(
            "DOCX %s(%s) parse failed (%s).",
            line_prefix,
            kind,
            exc.error_code,
        )
        corrupt_state = _copy_file_state(
            verified_state,
            extraction_succeeded=False,
            error_code=exc.error_code,
        )
        return DocxFileExtractionResult(
            kind=kind,
            file_state=corrupt_state,
            raw_text=None,
            effective_text=None,
            outcome="corrupt",
            added_flags=[_CORRUPT_FLAG_BY_KIND[kind]],
            skip_reason=None,
            error_code=exc.error_code,
            used_skip_sha256_trial=used_trial_skip,
        )

    outcome, added_flags = classify_extracted_docx_text(
        raw_text,
        effective_text,
        kind,
        min_char_length=effective_min_len,
    )
    ok_state = _copy_file_state(verified_state, extraction_succeeded=True)
    return DocxFileExtractionResult(
        kind=kind,
        file_state=ok_state,
        raw_text=raw_text,
        effective_text=effective_text if has_tables else None,
        outcome=outcome,
        added_flags=added_flags,
        skip_reason=None,
        error_code=None,
        used_skip_sha256_trial=used_trial_skip,
    )


def extract_record_docx(
    record: VerifiedManifestRecord,
    *,
    raw_data_dir: Path,
    config: PreprocessingConfig,
    is_trial_run: bool = False,
    skip_sha256_used: bool = False,
    max_docx_bytes: int = DEFAULT_MAX_DOCX_BYTES,
) -> ExtractedDocxRecord:
    """Trích xuất độc lập cả `original` và `edited` cho một `VerifiedManifestRecord`."""
    orig_result = extract_verified_docx_file(
        record.original_file,
        "original",
        raw_data_dir=raw_data_dir,
        record_flags=record.quality_flags,
        table_cell_separator=config.normalization.table_cell_separator,
        min_char_length=config.quality.min_char_length,
        is_trial_run=is_trial_run,
        skip_sha256_used=skip_sha256_used,
        line_number=record.line_number,
        max_docx_bytes=max_docx_bytes,
    )
    edited_result = extract_verified_docx_file(
        record.edited_file,
        "edited",
        raw_data_dir=raw_data_dir,
        record_flags=record.quality_flags,
        table_cell_separator=config.normalization.table_cell_separator,
        min_char_length=config.quality.min_char_length,
        is_trial_run=is_trial_run,
        skip_sha256_used=skip_sha256_used,
        line_number=record.line_number,
        max_docx_bytes=max_docx_bytes,
    )
    audio_copy = _copy_file_state(record.audio_file, extraction_succeeded=None)
    merged_flags = _merge_quality_flags(
        record.quality_flags,
        orig_result.added_flags,
        edited_result.added_flags,
    )

    return ExtractedDocxRecord(
        line_number=record.line_number,
        local_key=record.local_key,
        record_id=record.record_id,
        title_raw=record.title_raw,
        existing_category=record.existing_category,
        existing_category_reason=record.existing_category_reason,
        original_file=orig_result.file_state,
        edited_file=edited_result.file_state,
        audio_file=audio_copy,
        original_raw_text=orig_result.raw_text,
        edited_raw_text=edited_result.raw_text,
        original_effective_text=orig_result.effective_text,
        edited_effective_text=edited_result.effective_text,
        original_outcome=orig_result.outcome,
        edited_outcome=edited_result.outcome,
        original_skip_reason=orig_result.skip_reason,
        edited_skip_reason=edited_result.skip_reason,
        quality_flags=merged_flags,
    )


def _reset_diagnostics(
    diagnostics: DocxExtractionDiagnostics,
    *,
    is_trial_run: bool,
    skip_sha256_used: bool,
) -> None:
    diagnostics.total_records = 0
    diagnostics.outcome_counts = {"original": {}, "edited": {}}
    diagnostics.skip_reason_counts = {"original": {}, "edited": {}}
    diagnostics.error_code_counts = {"original": {}, "edited": {}}
    diagnostics.added_flag_counts.clear()
    diagnostics.source_modified_count = 0
    diagnostics.is_trial_run = is_trial_run
    diagnostics.skip_sha256_used = skip_sha256_used


def _update_diagnostics(
    diagnostics: DocxExtractionDiagnostics,
    extracted: ExtractedDocxRecord,
    previous_flags: Sequence[QualityFlag],
) -> None:
    diagnostics.total_records += 1

    for kind, outcome, skip_reason, file_state in (
        (
            "original",
            extracted.original_outcome,
            extracted.original_skip_reason,
            extracted.original_file,
        ),
        (
            "edited",
            extracted.edited_outcome,
            extracted.edited_skip_reason,
            extracted.edited_file,
        ),
    ):
        kind_outcomes = diagnostics.outcome_counts[kind]
        kind_outcomes[outcome] = kind_outcomes.get(outcome, 0) + 1

        if skip_reason is not None:
            kind_skips = diagnostics.skip_reason_counts[kind]
            kind_skips[skip_reason] = kind_skips.get(skip_reason, 0) + 1

        if (
            outcome in ("corrupt", "io_error", "source_changed")
            and file_state.error_code
        ):
            kind_errors = diagnostics.error_code_counts[kind]
            kind_errors[file_state.error_code] = (
                kind_errors.get(file_state.error_code, 0) + 1
            )

        if outcome == "source_changed":
            diagnostics.source_modified_count += 1

    prev_set = set(previous_flags)
    for flag in extracted.quality_flags:
        if flag not in prev_set:
            diagnostics.added_flag_counts[flag] = (
                diagnostics.added_flag_counts.get(flag, 0) + 1
            )


def iter_extracted_docx_records(
    verified_records: Iterable[VerifiedManifestRecord],
    config: PreprocessingConfig,
    *,
    raw_data_dir: Path | None = None,
    repo_root: Path | str | None = None,
    is_trial_run: bool | None = None,
    skip_sha256_used: bool | None = None,
    diagnostics: DocxExtractionDiagnostics | None = None,
    max_docx_bytes: int = DEFAULT_MAX_DOCX_BYTES,
) -> Iterator[ExtractedDocxRecord]:
    """Duyệt từng `VerifiedManifestRecord`, trích xuất DOCX và truyền nguyên lỗi iterator Bước 2."""
    effective_raw_dir = (
        raw_data_dir.resolve(strict=False)
        if raw_data_dir is not None
        else resolve_manifest_paths(config, repo_root=repo_root)[0]
    )
    effective_trial = config.is_trial_run if is_trial_run is None else is_trial_run
    effective_skip_sha = (
        config.runtime.skip_sha256 if skip_sha256_used is None else skip_sha256_used
    )
    effective_diagnostics = (
        diagnostics if diagnostics is not None else DocxExtractionDiagnostics()
    )
    _reset_diagnostics(
        effective_diagnostics,
        is_trial_run=effective_trial,
        skip_sha256_used=effective_skip_sha,
    )

    for record in verified_records:
        extracted = extract_record_docx(
            record,
            raw_data_dir=effective_raw_dir,
            config=config,
            is_trial_run=effective_trial,
            skip_sha256_used=effective_skip_sha,
            max_docx_bytes=max_docx_bytes,
        )
        _update_diagnostics(effective_diagnostics, extracted, record.quality_flags)
        yield extracted


def extract_manifest_docx_records(
    manifest_result: ManifestVerificationResult,
    config: PreprocessingConfig,
    *,
    raw_data_dir: Path | None = None,
    repo_root: Path | str | None = None,
    max_docx_bytes: int = DEFAULT_MAX_DOCX_BYTES,
) -> DocxExtractionResult:
    """Trích xuất DOCX cho toàn bộ `ManifestVerificationResult` và bảo toàn trạng thái trial/nguồn."""
    diagnostics = DocxExtractionDiagnostics()
    extracted_records = list(
        iter_extracted_docx_records(
            manifest_result.records,
            config,
            raw_data_dir=raw_data_dir,
            repo_root=repo_root,
            is_trial_run=manifest_result.is_trial_run,
            skip_sha256_used=manifest_result.skip_sha256_used,
            diagnostics=diagnostics,
            max_docx_bytes=max_docx_bytes,
        )
    )

    official_eligible = (
        manifest_result.is_official_eligible
        and not manifest_result.is_trial_run
        and not manifest_result.skip_sha256_used
        and diagnostics.source_modified_count == 0
    )
    return DocxExtractionResult(
        manifest_status=manifest_result.status,
        manifest_completion_status=manifest_result.completion_status,
        is_trial_run=manifest_result.is_trial_run,
        skip_sha256_used=manifest_result.skip_sha256_used,
        is_official_eligible=official_eligible,
        source_manifest_sha256=manifest_result.source_manifest_sha256,
        records=extracted_records,
        diagnostics=diagnostics,
    )
