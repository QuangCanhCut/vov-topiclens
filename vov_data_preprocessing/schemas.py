"""Hợp đồng dữ liệu và Pydantic v2 schemas cho Giai đoạn 02 (`vov_data_preprocessing`).

Nhiệm vụ của file này:
- Định nghĩa hợp đồng dữ liệu 3 tầng: `ManifestRecord` (đầu vào từ GĐ 01)
  -> `InterimRecord` (dữ liệu trung gian) -> `ProcessedRecord` (đầu ra chuẩn cho GĐ 03–08).
- Định nghĩa `QualityFlag` Enum (28 cờ chuẩn hóa) cho lỗi thiếu tệp, hỏng DOCX,
  sai SHA-256 và cảnh báo chất lượng.
- Tách bạch 4 trạng thái độc lập của từng tệp: trạng thái collector, tồn tại trên đĩa,
  vượt qua kiểm định toàn vẹn, và kết quả trích xuất nội dung.
- Định nghĩa `SummaryReport` chỉ chứa thống kê tổng hợp sạch (không chứa transcript/title/đường dẫn nội bộ).
- Tự động sinh `schemas/preprocessed_record.schema.json` trực tiếp từ `ProcessedRecord`
  với cơ chế bảo vệ đường dẫn và ghi nguyên tử trong phạm vi `schemas/`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from enum import Enum
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "1.0.0"
INTERIM_SCHEMA_VERSION = "2.0.0"
EXTRACTION_LOGIC_VERSION = "1.0.0"
PIPELINE_VERSION = "0.1.0"

REPO_ROOT = Path(__file__).resolve().parent.parent

_HEX_SHA256_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")
_POSITIVE_INT_KEY_RE = re.compile(r"^[1-9]\d*$")

FileKind = Literal["original", "edited", "audio"]
CollectorStatus = Literal["ok", "unavailable", "error"]
ManifestFileStatus = Literal["ok", "unavailable", "error", "missing"]
DedupSourceVariant = Literal["original", "edited", "none"]
DuplicateMatchType = Literal["unique", "exact", "near"]


class QualityFlag(str, Enum):
    """Các cờ chuẩn hóa ghi nhận lỗi toàn vẹn, thiếu phương thức và cảnh báo chất lượng."""

    # Thiếu khóa phương thức trong manifest.jsonl
    MISSING_ORIGINAL = "missing_original"
    MISSING_EDITED = "missing_edited"
    MISSING_AUDIO = "missing_audio"

    # Trạng thái thu thập từ Giai đoạn 01 không phải "ok"
    UNAVAILABLE_ORIGINAL = "unavailable_original"
    UNAVAILABLE_EDITED = "unavailable_edited"
    UNAVAILABLE_AUDIO = "unavailable_audio"
    ERROR_ORIGINAL = "error_original"
    ERROR_EDITED = "error_edited"
    ERROR_AUDIO = "error_audio"

    # Lỗi kiểm tra tệp trên đĩa & toàn vẹn bytes / SHA-256
    FILE_NOT_FOUND_ORIGINAL = "file_not_found_original"
    FILE_NOT_FOUND_EDITED = "file_not_found_edited"
    FILE_NOT_FOUND_AUDIO = "file_not_found_audio"
    SIZE_MISMATCH_ORIGINAL = "size_mismatch_original"
    SIZE_MISMATCH_EDITED = "size_mismatch_edited"
    SIZE_MISMATCH_AUDIO = "size_mismatch_audio"
    SHA256_MISMATCH_ORIGINAL = "sha256_mismatch_original"
    SHA256_MISMATCH_EDITED = "sha256_mismatch_edited"
    SHA256_MISMATCH_AUDIO = "sha256_mismatch_audio"

    # Lỗi trích xuất DOCX và tính khả dụng của văn bản
    CORRUPT_ORIGINAL_DOCX = "corrupt_original_docx"
    CORRUPT_EDITED_DOCX = "corrupt_edited_docx"
    EMPTY_ORIGINAL = "empty_original"
    EMPTY_EDITED = "empty_edited"
    TOO_SHORT_ORIGINAL = "too_short_original"
    TOO_SHORT_EDITED = "too_short_edited"

    # Cảnh báo chất lượng nội dung transcript
    HIGH_REPETITION_ORIGINAL = "high_repetition_original"
    HIGH_REPETITION_EDITED = "high_repetition_edited"
    HIGH_NON_VN_RATIO_ORIGINAL = "high_non_vn_ratio_original"
    HIGH_NON_VN_RATIO_EDITED = "high_non_vn_ratio_edited"


def make_record_id(local_key: str) -> str:
    """Tạo `record_id` tất định theo định dạng `rec_<local_key>`, giữ nguyên toàn bộ `local_key`."""
    _validate_local_key(local_key)
    return f"rec_{local_key}"


def _validate_local_key(value: str) -> str:
    if not value or value.strip() != value or any(ch.isspace() for ch in value):
        raise ValueError("local_key must be a non-empty string without whitespace.")
    return value


def _validate_optional_sha256(value: str | None) -> str | None:
    if value is None:
        return None
    if len(value) != 64 or _HEX_SHA256_RE.fullmatch(value) is None:
        raise ValueError("sha256 must be a 64-character hexadecimal string.")
    return value.lower()


def _validate_required_sha256(value: str) -> str:
    if len(value) != 64 or _HEX_SHA256_RE.fullmatch(value) is None:
        raise ValueError("sha256 must be a 64-character hexadecimal string.")
    return value.lower()


def _validate_safe_relative_path(value: str | None) -> str | None:
    # Chặn đường dẫn tuyệt đối (kể cả ký tự ổ đĩa Windows, UNC) và nhảy thư mục cha (`..`).
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or "\x00" in cleaned:
        raise ValueError("Relative path must not be empty or contain NUL bytes.")
    if cleaned.startswith(("/", "\\")) or _DRIVE_LETTER_RE.match(cleaned):
        raise ValueError(f"Path must be relative, got: {value!r}")
    normalized = cleaned.replace("\\", "/")
    if (
        ".." in PurePosixPath(normalized).parts
        or ".." in PureWindowsPath(cleaned).parts
    ):
        raise ValueError(
            f"Relative path must not contain parent traversal ('..'): {value!r}"
        )
    return normalized


def _validate_plain_artifact_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or cleaned != value or "\x00" in cleaned:
        raise ValueError(
            "artifact_name must be a non-empty filename without leading/trailing whitespace."
        )
    if (
        "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or _DRIVE_LETTER_RE.match(cleaned)
        or ":" in cleaned
    ):
        raise ValueError(
            f"artifact_name must be a plain filename without path separators: {value!r}"
        )
    return cleaned


def _validate_unique_flags(flags: list[QualityFlag]) -> list[QualityFlag]:
    if len(flags) != len(set(flags)):
        raise ValueError("quality_flags must not contain duplicate entries.")
    return flags


def _is_within_directory(candidate: Path, base_dir: Path) -> bool:
    """Kiểm tra quan hệ thư mục con bằng `Path.relative_to` (không dùng startswith)."""
    try:
        candidate.relative_to(base_dir)
        return True
    except ValueError:
        return False


def _same_resolved_path(path_a: Path, path_b: Path) -> bool:
    return os.path.normcase(str(path_a)) == os.path.normcase(str(path_b))


def _resolve_safe_schema_output_path(
    output_path: Path | str,
    repo_root: Path | str | None = None,
) -> Path:
    """Xác thực đường dẫn xuất JSON Schema chỉ được nằm trong `schemas/` của repository."""
    raw_str = str(output_path)
    if not raw_str or not raw_str.strip() or "\x00" in raw_str:
        raise ValueError("Schema output path must not be empty or contain NUL bytes.")
    if raw_str.startswith(("\\\\", "//")):
        raise ValueError(
            f"UNC or network schema output paths are forbidden: {raw_str!r}"
        )

    resolved_root = (
        Path(repo_root).resolve(strict=False)
        if repo_root is not None
        else REPO_ROOT.resolve(strict=False)
    )
    allowed_schemas_base = resolved_root / "schemas"
    collector_root = (resolved_root / "vov_data_collector").resolve(strict=False)
    data_root = (resolved_root / "data").resolve(strict=False)

    raw_path = Path(raw_str)
    if raw_path.is_absolute():
        candidate = raw_path
    else:
        normalized = raw_str.replace("\\", "/")
        if (
            _DRIVE_LETTER_RE.match(raw_str)
            or ".." in PurePosixPath(normalized).parts
            or ".." in PureWindowsPath(raw_str).parts
        ):
            raise ValueError(
                f"Relative schema output path must not escape repository: {raw_str!r}"
            )
        candidate = resolved_root / raw_path

    # Kiểm tra trước cả trường hợp `schemas/` hoặc thư mục con chứa symlink dẫn ra ngoài.
    resolved_target = candidate.resolve(strict=False)
    if _is_within_directory(resolved_target, collector_root) or _is_within_directory(
        resolved_target, data_root
    ):
        raise ValueError(
            f"Schema output path must never target collector or data directories: {resolved_target}"
        )

    if not _is_within_directory(
        resolved_target, allowed_schemas_base
    ) or _same_resolved_path(resolved_target, allowed_schemas_base):
        raise ValueError(
            f"Schema output path must resolve to a JSON file inside {allowed_schemas_base}, "
            f"got: {resolved_target}"
        )

    if resolved_target.suffix.lower() != ".json":
        raise ValueError(
            f"Schema output path must use the '.json' extension, got: {resolved_target.name!r}"
        )

    if resolved_target.exists() and resolved_target.is_dir():
        raise ValueError(
            f"Schema output path points to an existing directory: {resolved_target}"
        )

    return resolved_target


class ManifestFileEntry(BaseModel):
    """Thông tin một tệp (`original`, `edited`, hoặc `audio`) trong `manifest.jsonl` GĐ 01."""

    model_config = ConfigDict(extra="forbid")

    path: str | None = None
    bytes: int | None = Field(default=None, ge=0)
    sha256: str | None = None
    status: CollectorStatus
    note: str | None = None

    @field_validator("sha256")
    @classmethod
    def _check_sha256(cls, value: str | None) -> str | None:
        return _validate_optional_sha256(value)

    @property
    def missing_ok_metadata_fields(self) -> tuple[str, ...]:
        """Liệt kê các trường bắt buộc (`path`, `bytes`, `sha256`) bị thiếu khi `status == 'ok'`."""
        if self.status != "ok":
            return ()
        missing: list[str] = []
        if not self.path or not self.path.strip():
            missing.append("path")
        if self.bytes is None:
            missing.append("bytes")
        if self.sha256 is None:
            missing.append("sha256")
        return tuple(missing)

    @property
    def is_incomplete_ok_entry(self) -> bool:
        """Trả về `True` nếu `status == 'ok'` nhưng thiếu `path`, `bytes` hoặc `sha256`."""
        return bool(self.missing_ok_metadata_fields)

    @property
    def has_complete_ok_metadata(self) -> bool:
        """Trả về `True` chỉ khi `status == 'ok'` và đủ cả `path`, `bytes`, `sha256`."""
        return self.status == "ok" and not self.missing_ok_metadata_fields


class ManifestRecord(BaseModel):
    """Hợp đồng đầu vào khớp từng dòng JSON do `vov_data_collector/collector.py` xuất ra."""

    model_config = ConfigDict(extra="forbid")

    local_key: str
    title: str
    visible_cells: list[str] = Field(default_factory=list)
    files: dict[FileKind, ManifestFileEntry] = Field(default_factory=dict)

    @field_validator("local_key")
    @classmethod
    def _check_local_key(cls, value: str) -> str:
        return _validate_local_key(value)


class FileVerificationState(BaseModel):
    """Trạng thái kiểm định chi tiết của một tệp, tách bạch 4 tầng trạng thái.

    Bốn tầng gồm: `collector_status` (trạng thái GĐ 01), `file_exists` (tồn tại trên đĩa),
    `integrity_passed` (đạt kiểm tra bytes/SHA-256), và `extraction_succeeded`
    (trích xuất được nội dung; để `None` với tệp audio).
    """

    model_config = ConfigDict(extra="forbid")

    collector_status: ManifestFileStatus = "missing"
    relative_path: str | None = None
    manifest_bytes: int | None = Field(default=None, ge=0)
    manifest_sha256: str | None = None
    file_exists: bool = False
    actual_bytes: int | None = Field(default=None, ge=0)
    sha256_checked: bool = False
    integrity_passed: bool = False
    extraction_succeeded: bool | None = None
    error_code: str | None = None

    @field_validator("relative_path")
    @classmethod
    def _check_relative_path(cls, value: str | None) -> str | None:
        return _validate_safe_relative_path(value)

    @field_validator("manifest_sha256")
    @classmethod
    def _check_manifest_sha256(cls, value: str | None) -> str | None:
        return _validate_optional_sha256(value)

    @model_validator(mode="after")
    def _validate_state_consistency(self) -> FileVerificationState:
        if not self.file_exists:
            if self.integrity_passed:
                raise ValueError(
                    "integrity_passed cannot be True when file_exists is False."
                )
            if self.extraction_succeeded is True:
                raise ValueError(
                    "extraction_succeeded cannot be True when file_exists is False."
                )
            if self.sha256_checked:
                raise ValueError(
                    "sha256_checked cannot be True when file_exists is False."
                )
        if self.integrity_passed and not self.sha256_checked:
            raise ValueError(
                "integrity_passed cannot be True when sha256_checked is False."
            )
        return self


class FileStateSummary(BaseModel):
    """Bản tóm tắt 4 trạng thái kiểm định của một tệp được lưu trong `ProcessedRecord`."""

    model_config = ConfigDict(extra="forbid")

    collector_status: ManifestFileStatus
    file_exists: bool
    integrity_passed: bool
    extraction_succeeded: bool | None = None

    @model_validator(mode="after")
    def _validate_state_consistency(self) -> FileStateSummary:
        if not self.file_exists:
            if self.integrity_passed:
                raise ValueError(
                    "integrity_passed cannot be True when file_exists is False."
                )
            if self.extraction_succeeded is True:
                raise ValueError(
                    "extraction_succeeded cannot be True when file_exists is False."
                )
        return self


class InterimRecord(BaseModel):
    """Bản ghi trung gian lưu tại `data/interim/` sau khi trích xuất DOCX và chuẩn hóa cơ bản.

    Lưu cả văn bản vừa trích xuất (`*_raw_text`) lẫn văn bản chuẩn hóa cơ bản (`*_basic_text`),
    cùng thông tin phiên bản/checksum manifest để kiểm tra tính tương thích khi chạy `--from-interim`.
    Không lưu `visible_cells` hoặc `note` thô từ collector.
    """

    model_config = ConfigDict(extra="forbid")

    # Thông tin phiên bản & nguồn để phát hiện cache interim cũ không còn khớp
    interim_schema_version: str = INTERIM_SCHEMA_VERSION
    pipeline_version: str = PIPELINE_VERSION
    source_manifest_sha256: str
    is_trial_run: bool = False
    skip_sha256_used: bool = False

    # Định danh và metadata sạch
    record_id: str
    local_key: str
    title_raw: str
    title_normalized: str
    existing_category: str | None = None

    # Trạng thái kiểm định từng tệp đầu vào
    original_file: FileVerificationState
    edited_file: FileVerificationState
    audio_file: FileVerificationState

    # Hai tầng văn bản phục vụ chỉnh sửa luật chuẩn hóa khi dùng --from-interim
    original_raw_text: str | None = None
    original_basic_text: str | None = None
    edited_raw_text: str | None = None
    edited_basic_text: str | None = None

    quality_flags: list[QualityFlag] = Field(default_factory=list)

    @field_validator("local_key")
    @classmethod
    def _check_local_key(cls, value: str) -> str:
        return _validate_local_key(value)

    @field_validator("source_manifest_sha256")
    @classmethod
    def _check_source_manifest_sha256(cls, value: str) -> str:
        return _validate_required_sha256(value)

    @field_validator("quality_flags")
    @classmethod
    def _check_quality_flags(cls, value: list[QualityFlag]) -> list[QualityFlag]:
        return _validate_unique_flags(value)

    @model_validator(mode="after")
    def _validate_invariants(self) -> InterimRecord:
        expected_id = make_record_id(self.local_key)
        if self.record_id != expected_id:
            raise ValueError(
                f"record_id must equal {expected_id!r}, got {self.record_id!r}."
            )
        if self.audio_file.extraction_succeeded is not None:
            raise ValueError(
                "audio_file.extraction_succeeded must be None because audio does not undergo DOCX extraction."
            )
        if self.skip_sha256_used:
            if not self.is_trial_run:
                raise ValueError(
                    "is_trial_run must be True when skip_sha256_used is True."
                )
            for field_name, file_state in (
                ("original_file", self.original_file),
                ("edited_file", self.edited_file),
                ("audio_file", self.audio_file),
            ):
                if file_state.sha256_checked or file_state.integrity_passed:
                    raise ValueError(
                        f"{field_name} cannot mark sha256_checked or integrity_passed as True "
                        "when skip_sha256_used is True."
                    )
        return self


class ProcessedRecord(BaseModel):
    """Hợp đồng đầu ra chính thức của Giai đoạn 02 tại `data/processed/`, nuôi cho GĐ 03–08."""

    model_config = ConfigDict(extra="forbid")

    # 1. Định danh & phân cụm chống rò rỉ dữ liệu
    schema_version: str = SCHEMA_VERSION
    record_id: str
    local_key: str

    duplicate_cluster_id: str = Field(..., pattern=r"^dup_\d{4,}$")
    duplicate_cluster_size: int = Field(..., ge=1)
    duplicate_match_type: DuplicateMatchType
    dedup_source_variant: DedupSourceVariant
    exact_text_hash: str | None = None

    # 2. Metadata & trạng thái hiện diện các phương thức
    title: str
    existing_category: str | None = None

    has_original_docx: bool
    has_edited_docx: bool
    has_audio: bool
    original_state: FileStateSummary
    edited_state: FileStateSummary
    audio_state: FileStateSummary
    audio_rel_path: str | None = None
    audio_bytes: int | None = Field(default=None, ge=0)

    # 3. Văn bản sau chuẩn hóa hiển thị (giữ nguyên lỗi ASR trên original_text)
    original_text: str | None = None
    edited_text: str | None = None

    # 4. Chỉ số độ dài & chất lượng đơn bản ghi (đầy đủ cho cả original và edited)
    char_count_original: int = Field(default=0, ge=0)
    word_count_original: int = Field(default=0, ge=0)
    char_count_edited: int = Field(default=0, ge=0)
    word_count_edited: int = Field(default=0, ge=0)

    word_repetition_ratio_original: float | None = Field(default=None, ge=0.0, le=1.0)
    word_repetition_ratio_edited: float | None = Field(default=None, ge=0.0, le=1.0)
    non_vietnamese_char_ratio_original: float | None = Field(
        default=None, ge=0.0, le=1.0
    )
    non_vietnamese_char_ratio_edited: float | None = Field(default=None, ge=0.0, le=1.0)

    # 5. Chỉ số so khớp theo cặp (chỉ tính khi đủ cả 2 bản; lấy edited làm reference)
    has_paired_transcripts: bool
    pair_char_similarity: float | None = Field(default=None, ge=0.0, le=1.0)
    pair_cer_proxy: float | None = Field(default=None, ge=0.0)
    pair_wer_proxy: float | None = Field(default=None, ge=0.0)
    pair_length_ratio: float | None = Field(default=None, ge=0.0)

    quality_flags: list[QualityFlag] = Field(default_factory=list)

    @field_validator("local_key")
    @classmethod
    def _check_local_key(cls, value: str) -> str:
        return _validate_local_key(value)

    @field_validator("exact_text_hash")
    @classmethod
    def _check_exact_text_hash(cls, value: str | None) -> str | None:
        return _validate_optional_sha256(value)

    @field_validator("audio_rel_path")
    @classmethod
    def _check_audio_rel_path(cls, value: str | None) -> str | None:
        return _validate_safe_relative_path(value)

    @field_validator("quality_flags")
    @classmethod
    def _check_quality_flags(cls, value: list[QualityFlag]) -> list[QualityFlag]:
        return _validate_unique_flags(value)

    @model_validator(mode="after")
    def _validate_invariants(self) -> ProcessedRecord:
        # 1. Đảm bảo record_id khớp chính xác f"rec_{local_key}"
        expected_id = make_record_id(self.local_key)
        if self.record_id != expected_id:
            raise ValueError(
                f"record_id must equal {expected_id!r}, got {self.record_id!r}."
            )

        # 2. Bảo đảm audio không bao giờ mang trạng thái trích xuất DOCX và cờ has_* khớp file_exists
        if self.audio_state.extraction_succeeded is not None:
            raise ValueError(
                "audio_state.extraction_succeeded must be None because audio does not undergo DOCX extraction."
            )
        if self.has_original_docx != self.original_state.file_exists:
            raise ValueError("has_original_docx must match original_state.file_exists.")
        if self.has_edited_docx != self.edited_state.file_exists:
            raise ValueError("has_edited_docx must match edited_state.file_exists.")
        if self.has_audio != self.audio_state.file_exists:
            raise ValueError("has_audio must match audio_state.file_exists.")

        # 3. Kiểm tra nhất quán nguồn văn bản dùng cho dedup
        has_usable_original = bool(self.original_text and self.original_text.strip())
        has_usable_edited = bool(self.edited_text and self.edited_text.strip())

        if self.dedup_source_variant == "none":
            if self.exact_text_hash is not None:
                raise ValueError(
                    "exact_text_hash must be None when dedup_source_variant is 'none'."
                )
            if (
                self.duplicate_cluster_size != 1
                or self.duplicate_match_type != "unique"
            ):
                raise ValueError(
                    "Records with dedup_source_variant='none' must be isolated singletons "
                    "(duplicate_cluster_size=1, duplicate_match_type='unique')."
                )
        elif self.dedup_source_variant == "original":
            if not has_usable_original:
                raise ValueError(
                    "original_text must be present and non-empty when dedup_source_variant is 'original'."
                )
            if self.exact_text_hash is None:
                raise ValueError(
                    "exact_text_hash is required when dedup_source_variant is 'original'."
                )
        elif self.dedup_source_variant == "edited":
            if not has_usable_edited:
                raise ValueError(
                    "edited_text must be present and non-empty when dedup_source_variant is 'edited'."
                )
            if self.exact_text_hash is None:
                raise ValueError(
                    "exact_text_hash is required when dedup_source_variant is 'edited'."
                )

        # 4. Kiểm tra nhất quán giữa kích thước cụm và loại khớp trùng lặp
        if self.duplicate_cluster_size == 1 and self.duplicate_match_type != "unique":
            raise ValueError(
                "duplicate_match_type must be 'unique' when duplicate_cluster_size == 1."
            )
        if self.duplicate_cluster_size > 1 and self.duplicate_match_type == "unique":
            raise ValueError(
                "duplicate_match_type cannot be 'unique' when duplicate_cluster_size > 1."
            )

        # 5. Kiểm tra nhất quán chỉ số theo cặp (pair_*)
        if self.has_paired_transcripts:
            if not has_usable_original or not has_usable_edited:
                raise ValueError(
                    "Both original_text and edited_text must be non-empty when has_paired_transcripts is True."
                )
        else:
            pair_fields = (
                self.pair_char_similarity,
                self.pair_cer_proxy,
                self.pair_wer_proxy,
                self.pair_length_ratio,
            )
            if any(value is not None for value in pair_fields):
                raise ValueError(
                    "All pair_* metrics must be None when has_paired_transcripts is False."
                )

        return self


class ModalitySummary(BaseModel):
    """Thống kê số lượng theo từng loại tệp (`original`, `edited`, hoặc `audio`)."""

    model_config = ConfigDict(extra="forbid")

    manifest_ok: int = Field(default=0, ge=0)
    manifest_unavailable: int = Field(default=0, ge=0)
    manifest_error: int = Field(default=0, ge=0)
    manifest_missing: int = Field(default=0, ge=0)
    file_exists_count: int = Field(default=0, ge=0)
    integrity_passed_count: int = Field(default=0, ge=0)
    extraction_succeeded_count: int | None = Field(default=None, ge=0)


class DedupSummary(BaseModel):
    """Thống kê tổng hợp kết quả gom cụm trùng lặp (không chứa nội dung văn bản)."""

    model_config = ConfigDict(extra="forbid")

    total_clusters: int = Field(..., ge=0)
    singleton_clusters: int = Field(..., ge=0)
    exact_clusters: int = Field(..., ge=0)
    near_clusters: int = Field(..., ge=0)
    records_in_multi_clusters: int = Field(..., ge=0)
    empty_or_unusable_records: int = Field(..., ge=0)
    cluster_size_histogram: dict[str, int] = Field(default_factory=dict)

    @field_validator("cluster_size_histogram")
    @classmethod
    def _check_histogram(cls, value: dict[str, int]) -> dict[str, int]:
        for size_key, count in value.items():
            if not _POSITIVE_INT_KEY_RE.match(size_key):
                raise ValueError(
                    f"cluster_size_histogram keys must be positive integer strings, got: {size_key!r}"
                )
            if count < 0:
                raise ValueError(
                    f"cluster_size_histogram counts must be non-negative, got {count} for key {size_key!r}."
                )
        return value

    @model_validator(mode="after")
    def _check_cluster_totals(self) -> DedupSummary:
        if (
            self.singleton_clusters + self.exact_clusters + self.near_clusters
            != self.total_clusters
        ):
            raise ValueError(
                "singleton_clusters + exact_clusters + near_clusters must equal total_clusters."
            )
        return self


class OutputFileChecksum(BaseModel):
    """Thông tin dung lượng và SHA-256 của từng tệp đầu ra do pipeline tạo thành."""

    model_config = ConfigDict(extra="forbid")

    artifact_name: str
    format: Literal["jsonl", "parquet", "json"]
    bytes: int = Field(..., ge=0)
    sha256: str

    @field_validator("artifact_name")
    @classmethod
    def _check_artifact_name(cls, value: str) -> str:
        return _validate_plain_artifact_name(value)

    @field_validator("sha256")
    @classmethod
    def _check_sha256(cls, value: str) -> str:
        return _validate_required_sha256(value)


class SafeConfigSnapshot(BaseModel):
    """Ảnh chụp siêu tham số an toàn để lưu vào báo cáo (không lộ đường dẫn máy hay chỉ số cột)."""

    model_config = ConfigDict(extra="forbid")

    seed: int = Field(..., ge=0)
    existing_category_enabled: bool
    min_char_length: int = Field(..., ge=1)
    high_repetition_threshold: float = Field(..., ge=0.0, le=1.0)
    high_non_vn_char_ratio_threshold: float = Field(..., ge=0.0, le=1.0)
    strip_punctuation_for_near_dedup: bool
    shingle_size: int = Field(..., ge=1)
    num_perm: int = Field(..., ge=16)
    near_dup_lsh_threshold: float = Field(..., gt=0.0, le=1.0)
    near_dup_verify_ratio: float = Field(..., gt=0.0, le=1.0)
    export_jsonl: bool
    export_parquet: bool
    skip_sha256: bool
    from_interim: bool
    limit: int | None = Field(default=None, ge=1)


class SummaryReport(BaseModel):
    """Báo cáo tổng kết một lần chạy tiền xử lý (chỉ gồm số đếm, checksum và cấu hình an toàn)."""

    model_config = ConfigDict(extra="forbid")

    pipeline_version: str = PIPELINE_VERSION
    schema_version: str = SCHEMA_VERSION
    run_timestamp_utc: str
    is_trial_run: bool
    seed: int = Field(..., ge=0)
    safe_config: SafeConfigSnapshot
    total_records: int = Field(..., ge=0)
    modalities: dict[FileKind, ModalitySummary]
    quality_flag_counts: dict[QualityFlag, int] = Field(default_factory=dict)
    deduplication: DedupSummary
    output_files: list[OutputFileChecksum] = Field(default_factory=list)

    @field_validator("quality_flag_counts")
    @classmethod
    def _check_flag_counts(
        cls, value: dict[QualityFlag, int]
    ) -> dict[QualityFlag, int]:
        for flag, count in value.items():
            if count < 0:
                raise ValueError(
                    f"quality_flag_counts must be non-negative, got {count} for {flag.value}."
                )
        return value


def export_processed_record_json_schema(
    output_path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Sinh JSON Schema từ `ProcessedRecord` và ghi nguyên tử vào `schemas/` nếu truyền `output_path`."""
    schema = ProcessedRecord.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"

    if output_path is not None:
        resolved_target = _resolve_safe_schema_output_path(
            output_path, repo_root=repo_root
        )
        payload = json.dumps(schema, ensure_ascii=False, indent=2) + "\n"
        resolved_target.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_name = tempfile.mkstemp(
            prefix=f".{resolved_target.stem}.",
            suffix=".tmp",
            dir=str(resolved_target.parent),
        )
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
            os.replace(tmp_name, resolved_target)
        except Exception:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    return schema


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sinh tệp JSON Schema từ Pydantic model ProcessedRecord."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("schemas/preprocessed_record.schema.json"),
        help="Đường dẫn tệp JSON Schema đầu ra trong phạm vi thư mục schemas/.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    try:
        export_processed_record_json_schema(args.output)
    except ValueError as exc:
        print(f"Schema export rejected: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    print(f"Wrote ProcessedRecord JSON Schema to {args.output}")
