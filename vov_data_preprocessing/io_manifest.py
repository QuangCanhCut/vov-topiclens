"""Đọc dữ liệu đầu vào chỉ đọc từ `manifest.jsonl` và kiểm định tệp trên đĩa (Bước 2).

Nhiệm vụ của file này:
- Nạp `manifest.jsonl` từ thư mục dữ liệu thô đã cấu hình theo từng dòng (streaming UTF-8),
  không sửa/xóa dữ liệu gốc và không nạp toàn bộ tệp vào RAM.
- Phát hiện lỗi encoding, JSON hỏng, sai schema `ManifestRecord`, khóa rỗng/chứa khoảng trắng
  hoặc trùng `local_key` kèm số dòng vật lý, tiếp tục kiểm tra các dòng còn lại và báo rõ
  trạng thái không hoàn chỉnh (`incomplete` / `ManifestIntegrityError`).
- Kiểm tra an toàn đường dẫn trước mọi thao tác `stat()`/`open()` (chặn tuyệt đối đường dẫn
  tuyệt đối, ổ đĩa Windows, UNC, NUL, `..` và symlink/junction thoát khỏi phạm vi cho phép).
- Kiểm định độc lập 3 loại tệp `original`, `edited`, `audio` (tồn tại file thường, `bytes`,
  SHA-256 theo khối 1 MiB, hỗ trợ `--skip-sha256` và `--limit`), tách bạch `FileVerificationState`
  và `QualityFlag` chuẩn hóa.
- Trích xuất an toàn `existing_category` từ `visible_cells` theo chỉ số cấu hình cục bộ và
  bàn giao `VerifiedManifestRecord` sạch cho Bước 3 (không rò rỉ `visible_cells`, `note`,
  `title`, `local_key` hay đường dẫn nội bộ vào log/lỗi/chẩn đoán).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from vov_data_preprocessing.config import (
    REPO_ROOT,
    ExistingCategoryConfig,
    PreprocessingConfig,
)
from vov_data_preprocessing.schemas import (
    FileKind,
    FileVerificationState,
    ManifestFileEntry,
    ManifestRecord,
    QualityFlag,
    make_record_id,
)

LOGGER = logging.getLogger(__name__)

DEFAULT_HASH_CHUNK_SIZE: int = 1024 * 1024  # 1 MiB
FILE_KINDS: tuple[FileKind, ...] = ("original", "edited", "audio")

_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")
_HEX_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")

ManifestLineErrorCode = Literal[
    "invalid_utf8",
    "invalid_json",
    "duplicate_json_key",
    "invalid_schema",
    "empty_local_key",
    "invalid_local_key",
    "duplicate_local_key",
]
ExistingCategoryReason = Literal[
    "disabled",
    "extracted",
    "cell_index_out_of_range",
    "line_index_out_of_range",
    "empty_cell",
    "empty_line",
    "ambiguous_multiline_cell",
]
ManifestSourceErrorCode = Literal[
    "unsafe_raw_data_dir",
    "unsafe_manifest_path",
    "manifest_not_found",
    "manifest_not_regular_file",
    "manifest_permission_denied",
    "manifest_read_error",
    "manifest_modified_during_read",
]
CompletionStatus = Literal[
    "official_complete",
    "trial_scope_ok",
    "scope_ok_without_manifest_hash",
    "incomplete",
]

_MISSING_FLAG_BY_KIND: dict[FileKind, QualityFlag] = {
    "original": QualityFlag.MISSING_ORIGINAL,
    "edited": QualityFlag.MISSING_EDITED,
    "audio": QualityFlag.MISSING_AUDIO,
}
_UNAVAILABLE_FLAG_BY_KIND: dict[FileKind, QualityFlag] = {
    "original": QualityFlag.UNAVAILABLE_ORIGINAL,
    "edited": QualityFlag.UNAVAILABLE_EDITED,
    "audio": QualityFlag.UNAVAILABLE_AUDIO,
}
_ERROR_FLAG_BY_KIND: dict[FileKind, QualityFlag] = {
    "original": QualityFlag.ERROR_ORIGINAL,
    "edited": QualityFlag.ERROR_EDITED,
    "audio": QualityFlag.ERROR_AUDIO,
}
_FILE_NOT_FOUND_FLAG_BY_KIND: dict[FileKind, QualityFlag] = {
    "original": QualityFlag.FILE_NOT_FOUND_ORIGINAL,
    "edited": QualityFlag.FILE_NOT_FOUND_EDITED,
    "audio": QualityFlag.FILE_NOT_FOUND_AUDIO,
}
_SIZE_MISMATCH_FLAG_BY_KIND: dict[FileKind, QualityFlag] = {
    "original": QualityFlag.SIZE_MISMATCH_ORIGINAL,
    "edited": QualityFlag.SIZE_MISMATCH_EDITED,
    "audio": QualityFlag.SIZE_MISMATCH_AUDIO,
}
_SHA256_MISMATCH_FLAG_BY_KIND: dict[FileKind, QualityFlag] = {
    "original": QualityFlag.SHA256_MISMATCH_ORIGINAL,
    "edited": QualityFlag.SHA256_MISMATCH_EDITED,
    "audio": QualityFlag.SHA256_MISMATCH_AUDIO,
}


class ManifestSourceError(RuntimeError):
    """Lỗi nguồn manifest không mở được hoặc vi phạm ranh giới an toàn đường dẫn (đã làm sạch)."""

    def __init__(self, error_code: ManifestSourceErrorCode, message: str) -> None:
        self.error_code: ManifestSourceErrorCode = error_code
        super().__init__(f"[{error_code}] {message}")


class ExistingCategoryResult(BaseModel):
    """Kết quả trích xuất `existing_category` kèm lý do chuẩn hóa (không lộ `visible_cells`)."""

    model_config = ConfigDict(extra="forbid")

    value: str | None = None
    reason: ExistingCategoryReason


class ManifestLineIssue(BaseModel):
    """Mô tả lỗi cấu trúc hoặc trùng khóa tại một dòng vật lý trong `manifest.jsonl`."""

    model_config = ConfigDict(extra="forbid")

    line_number: int = Field(..., ge=1)
    error_code: ManifestLineErrorCode
    first_line_number: int | None = Field(default=None, ge=1)


class ManifestDiagnostics(BaseModel):
    """Thống kê chẩn đoán sạch cho một lượt đọc và kiểm định `manifest.jsonl`."""

    model_config = ConfigDict(extra="forbid")

    total_lines_read: int = Field(default=0, ge=0)
    blank_line_count: int = Field(default=0, ge=0)
    valid_record_count: int = Field(default=0, ge=0)
    records_with_flags_count: int = Field(default=0, ge=0)
    total_flag_count: int = Field(default=0, ge=0)
    line_issue_count: int = Field(default=0, ge=0)
    line_issue_counts_by_code: dict[str, int] = Field(default_factory=dict)
    quality_flag_counts: dict[QualityFlag, int] = Field(default_factory=dict)
    file_error_code_counts: dict[FileKind, dict[str, int]] = Field(
        default_factory=lambda: {"original": {}, "edited": {}, "audio": {}}
    )
    existing_category_counts: dict[str, int] = Field(default_factory=dict)
    is_trial_run: bool = False
    skip_sha256_used: bool = False
    limit: int | None = Field(default=None, ge=1)
    limit_reached: bool = False
    full_manifest_scanned: bool = False
    duplicate_check_scope: Literal["full_manifest", "prefix_until_limit"] = (
        "full_manifest"
    )


class ManifestIntegrityError(ValueError):
    """Exception tổng hợp khi quá trình đọc `manifest.jsonl` phát hiện dòng lỗi hoặc trùng khóa."""

    def __init__(
        self,
        line_issues: Sequence[ManifestLineIssue],
        diagnostics: ManifestDiagnostics,
    ) -> None:
        self.line_issues: tuple[ManifestLineIssue, ...] = tuple(line_issues)
        self.diagnostics: ManifestDiagnostics = diagnostics
        summary_parts: list[str] = []
        for issue in self.line_issues[:5]:
            if issue.first_line_number is not None:
                summary_parts.append(
                    f"line {issue.line_number}: {issue.error_code} (first at line {issue.first_line_number})"
                )
            else:
                summary_parts.append(f"line {issue.line_number}: {issue.error_code}")
        remainder = len(self.line_issues) - len(summary_parts)
        suffix = f" (+{remainder} more)" if remainder > 0 else ""
        super().__init__(
            f"Incomplete manifest read: {len(self.line_issues)} line issue(s) across "
            f"{diagnostics.total_lines_read} line(s) [{'; '.join(summary_parts)}{suffix}]."
        )


class VerifiedManifestRecord(BaseModel):
    """Đầu ra bàn giao từ Bước 2 sang Bước 3 (không mang `visible_cells` hoặc `note` thô)."""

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
    quality_flags: list[QualityFlag] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_handoff_invariants(self) -> VerifiedManifestRecord:
        expected_id = make_record_id(self.local_key)
        if self.record_id != expected_id:
            raise ValueError("record_id does not match make_record_id(local_key).")
        if len(self.quality_flags) != len(set(self.quality_flags)):
            raise ValueError("quality_flags must not contain duplicate entries.")
        for field_name, file_state in (
            ("original_file", self.original_file),
            ("edited_file", self.edited_file),
            ("audio_file", self.audio_file),
        ):
            if file_state.extraction_succeeded is not None:
                raise ValueError(
                    f"{field_name}.extraction_succeeded must be None at Step 2."
                )
        return self


class ManifestVerificationResult(BaseModel):
    """Kết quả đầy đủ của một lượt đọc và kiểm định `manifest.jsonl` ở Bước 2."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "incomplete"]
    is_trial_run: bool
    skip_sha256_used: bool
    source_manifest_sha256: str | None = None
    records: list[VerifiedManifestRecord] = Field(default_factory=list)
    line_issues: list[ManifestLineIssue] = Field(default_factory=list)
    diagnostics: ManifestDiagnostics

    @field_validator("source_manifest_sha256")
    @classmethod
    def _check_manifest_sha256(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _HEX_SHA256_RE.match(value):
            raise ValueError(
                "source_manifest_sha256 must be a 64-character hexadecimal string."
            )
        return value.lower()

    @property
    def scope_succeeded(self) -> bool:
        """Trả về `True` nếu đọc sạch phạm vi được yêu cầu (kể cả khi dừng tại `--limit`)."""
        return self.status == "ok" and not self.line_issues

    @property
    def full_manifest_covered(self) -> bool:
        """Trả về `True` chỉ khi đã đọc sạch toàn bộ `manifest.jsonl` tới EOF."""
        return self.scope_succeeded and self.diagnostics.full_manifest_scanned

    @property
    def is_complete(self) -> bool:
        """Trả về `True` chỉ khi đọc trọn vẹn toàn bộ manifest không lỗi dòng hay cắt ngắn."""
        return self.full_manifest_covered

    @property
    def is_official_eligible(self) -> bool:
        """Trả về `True` chỉ khi lượt đọc đủ điều kiện nghiệm thu chính thức (toàn bộ, không trial, có hash)."""
        return (
            self.full_manifest_covered
            and not self.is_trial_run
            and not self.skip_sha256_used
            and self.source_manifest_sha256 is not None
        )

    @property
    def completion_status(self) -> CompletionStatus:
        """Phân loại rõ trạng thái hoàn thành cho các bước sau tránh nhầm trial với chính thức."""
        if not self.scope_succeeded:
            return "incomplete"
        if self.is_official_eligible:
            return "official_complete"
        if self.is_trial_run:
            return "trial_scope_ok"
        return "scope_ok_without_manifest_hash"


def _is_within_directory(candidate: Path, base_dir: Path) -> bool:
    """Kiểm tra quan hệ thư mục con bằng `Path.relative_to`, không dùng string prefix."""
    try:
        candidate.relative_to(base_dir)
        return True
    except ValueError:
        return False


def _same_path(path_a: Path, path_b: Path) -> bool:
    return os.path.normcase(str(path_a)) == os.path.normcase(str(path_b))


def _validate_chunk_size(chunk_size: int | None) -> int:
    if chunk_size is None:
        return DEFAULT_HASH_CHUNK_SIZE
    if (
        isinstance(chunk_size, bool)
        or not isinstance(chunk_size, int)
        or chunk_size < 1
    ):
        raise ValueError("chunk_size must be a positive integer.")
    return chunk_size


def _validate_limit(limit: int | None) -> None:
    if limit is not None and (
        isinstance(limit, bool) or not isinstance(limit, int) or limit < 1
    ):
        raise ValueError("limit must be a positive integer or None.")


def _stream_sha256(path: Path, *, chunk_size: int | None = None) -> str:
    """Tính mã băm SHA-256 chữ thường 64 ký tự hex bằng đọc nhị phân theo khối."""
    effective_chunk_size = _validate_chunk_size(chunk_size)
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(effective_chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def compute_file_sha256(path: Path, *, chunk_size: int | None = None) -> str:
    """Tính mã băm SHA-256 (chữ thường 64 ký tự hex) của tệp theo từng khối ở chế độ chỉ đọc."""
    return _stream_sha256(path, chunk_size=chunk_size)


def _resolve_safe_resource_path(
    raw_path: str,
    raw_data_dir: Path,
) -> tuple[str, Path] | None:
    """Xác thực đường dẫn tương đối của tài nguyên nằm an toàn trong `raw_data_dir`."""
    if "\x00" in raw_path:
        return None
    cleaned = raw_path.strip()
    if not cleaned:
        return None
    if cleaned.startswith(("/", "\\")) or _DRIVE_LETTER_RE.match(cleaned):
        return None
    win_path = PureWindowsPath(cleaned)
    if win_path.drive or win_path.root or win_path.is_absolute():
        return None
    normalized = cleaned.replace("\\", "/")
    posix_path = PurePosixPath(normalized)
    if posix_path.is_absolute():
        return None
    if ".." in posix_path.parts or ".." in win_path.parts:
        return None

    parts = [part for part in posix_path.parts if part not in ("", ".")]
    if not parts:
        return None

    try:
        raw_root_resolved = raw_data_dir.resolve(strict=False)
        candidate_resolved = raw_root_resolved.joinpath(*parts).resolve(strict=False)
    except (OSError, RuntimeError):
        return None

    if not _is_within_directory(candidate_resolved, raw_root_resolved):
        return None
    if _same_path(candidate_resolved, raw_root_resolved):
        return None

    rel_posix = PurePosixPath(*parts).as_posix()
    return rel_posix, candidate_resolved


def _validate_and_stat_manifest_path(
    manifest_path: Path,
    *,
    raw_data_dir: Path | None = None,
) -> Path:
    """Kiểm tra phạm vi an toàn và trạng thái tệp thường của `manifest.jsonl` trước khi mở."""
    raw_str = str(manifest_path)
    if not raw_str or not raw_str.strip() or "\x00" in raw_str:
        raise ManifestSourceError(
            "unsafe_manifest_path",
            "Manifest path must not be empty or contain NUL bytes.",
        )

    try:
        if raw_data_dir is not None:
            raw_root_resolved = raw_data_dir.resolve(strict=False)
        else:
            raw_root_resolved = manifest_path.parent.resolve(strict=False)
        manifest_resolved = manifest_path.resolve(strict=False)
    except (OSError, RuntimeError):
        raise ManifestSourceError(
            "unsafe_manifest_path",
            "Failed to resolve manifest path safely.",
        ) from None

    if not _is_within_directory(manifest_resolved, raw_root_resolved) or _same_path(
        manifest_resolved, raw_root_resolved
    ):
        raise ManifestSourceError(
            "unsafe_manifest_path",
            "Manifest path resolves outside the configured raw data directory.",
        )

    try:
        st = manifest_resolved.stat()
    except FileNotFoundError:
        raise ManifestSourceError(
            "manifest_not_found",
            "Configured manifest file does not exist.",
        ) from None
    except PermissionError:
        raise ManifestSourceError(
            "manifest_permission_denied",
            "Permission denied when accessing manifest file.",
        ) from None
    except OSError:
        raise ManifestSourceError(
            "manifest_read_error",
            "OS error while accessing manifest file metadata.",
        ) from None

    if not stat.S_ISREG(st.st_mode):
        raise ManifestSourceError(
            "manifest_not_regular_file",
            "Configured manifest path does not point to a regular file.",
        )
    return manifest_resolved


def resolve_manifest_paths(
    config: PreprocessingConfig,
    *,
    repo_root: Path | str | None = None,
) -> tuple[Path, Path]:
    """Resolve `raw_data_dir` và `manifest_path` từ `config` và `repo_root` (độc lập CWD)."""
    try:
        effective_root = (
            Path(repo_root) if repo_root is not None else REPO_ROOT
        ).resolve(strict=False)
        raw_dir_candidate = effective_root / config.paths.raw_data_dir
        raw_dir_resolved = raw_dir_candidate.resolve(strict=False)
    except (OSError, RuntimeError):
        raise ManifestSourceError(
            "unsafe_raw_data_dir",
            "Failed to resolve raw_data_dir safely.",
        ) from None

    if not _is_within_directory(raw_dir_resolved, effective_root):
        raise ManifestSourceError(
            "unsafe_raw_data_dir",
            "Configured raw_data_dir resolves outside repository root.",
        )

    manifest_candidate = raw_dir_candidate / config.paths.manifest_filename
    try:
        manifest_resolved = manifest_candidate.resolve(strict=False)
    except (OSError, RuntimeError):
        raise ManifestSourceError(
            "unsafe_manifest_path",
            "Failed to resolve manifest path safely.",
        ) from None

    if not _is_within_directory(manifest_resolved, raw_dir_resolved) or _same_path(
        manifest_resolved, raw_dir_resolved
    ):
        raise ManifestSourceError(
            "unsafe_manifest_path",
            "Configured manifest path resolves outside raw_data_dir.",
        )

    return raw_dir_resolved, manifest_resolved


def compute_manifest_sha256(
    manifest_path: Path,
    *,
    raw_data_dir: Path | None = None,
    chunk_size: int | None = None,
) -> str:
    """Tính SHA-256 trên toàn bộ byte gốc của tệp `manifest.jsonl` (tách biệt với `--limit`)."""
    manifest_resolved = _validate_and_stat_manifest_path(
        manifest_path, raw_data_dir=raw_data_dir
    )
    try:
        return _stream_sha256(manifest_resolved, chunk_size=chunk_size)
    except PermissionError:
        raise ManifestSourceError(
            "manifest_permission_denied",
            "Permission denied while reading manifest file for hashing.",
        ) from None
    except OSError:
        raise ManifestSourceError(
            "manifest_read_error",
            "OS error while reading manifest file for hashing.",
        ) from None


def extract_existing_category_with_reason(
    visible_cells: Sequence[str],
    cfg: ExistingCategoryConfig,
) -> ExistingCategoryResult:
    """Trích xuất `existing_category` từ `visible_cells` kèm mã lý do rõ ràng, không suy đoán."""
    if not cfg.enabled:
        return ExistingCategoryResult(value=None, reason="disabled")

    if (
        cfg.cell_index is None
        or cfg.cell_index < 0
        or cfg.cell_index >= len(visible_cells)
    ):
        return ExistingCategoryResult(value=None, reason="cell_index_out_of_range")

    raw_cell = visible_cells[cfg.cell_index]
    # Tách dòng trước khi trim để giữ đúng chỉ số dòng cấu hình.
    lines = raw_cell.splitlines()

    if cfg.line_index is not None:
        if len(lines) == 0:
            return ExistingCategoryResult(value=None, reason="empty_cell")
        if cfg.line_index < 0 or cfg.line_index >= len(lines):
            return ExistingCategoryResult(value=None, reason="line_index_out_of_range")
        selected = lines[cfg.line_index].strip()
        if not selected:
            return ExistingCategoryResult(value=None, reason="empty_line")
        return ExistingCategoryResult(value=selected, reason="extracted")

    if not raw_cell.strip():
        return ExistingCategoryResult(value=None, reason="empty_cell")
    if len(lines) == 1:
        return ExistingCategoryResult(value=lines[0].strip(), reason="extracted")
    return ExistingCategoryResult(value=None, reason="ambiguous_multiline_cell")


def extract_existing_category(
    visible_cells: list[str],
    cfg: ExistingCategoryConfig,
) -> str | None:
    """Trích xuất nhãn danh mục cũ từ `visible_cells` theo cấu hình cục bộ (trả về `None` nếu tắt)."""
    return extract_existing_category_with_reason(visible_cells, cfg).value


def _stat_regular_file(
    target_resolved: Path,
) -> tuple[bool, int | None, str | None, bool]:
    """Kiểm tra `stat()` an toàn: trả `(file_exists, actual_bytes, error_code, missing_on_disk)`."""
    try:
        st = target_resolved.stat()
    except FileNotFoundError:
        return False, None, None, True
    except PermissionError:
        return False, None, "permission_denied", False
    except OSError:
        return False, None, "stat_error", False
    if not stat.S_ISREG(st.st_mode):
        return False, None, "not_regular_file", False
    return True, st.st_size, None, False


def _ok_failure_state(
    entry: ManifestFileEntry,
    *,
    relative_path: str | None = None,
    error_code: str | None = None,
) -> FileVerificationState:
    return FileVerificationState(
        collector_status="ok",
        relative_path=relative_path,
        manifest_bytes=entry.bytes,
        manifest_sha256=entry.sha256,
        file_exists=False,
        actual_bytes=None,
        sha256_checked=False,
        integrity_passed=False,
        extraction_succeeded=None,
        error_code=error_code,
    )


def verify_manifest_file(
    entry: ManifestFileEntry | None,
    kind: FileKind,
    raw_data_dir: Path,
    *,
    skip_sha256: bool = False,
) -> tuple[FileVerificationState, list[QualityFlag]]:
    """Kiểm định tồn tại trên đĩa, kích thước byte và SHA-256 cho một tệp (`original`/`edited`/`audio`)."""
    if kind not in FILE_KINDS:
        raise ValueError(f"Unsupported file kind: {kind!r}")

    if entry is None:
        return (
            FileVerificationState(
                collector_status="missing",
                relative_path=None,
                manifest_bytes=None,
                manifest_sha256=None,
                file_exists=False,
                actual_bytes=None,
                sha256_checked=False,
                integrity_passed=False,
                extraction_succeeded=None,
                error_code=None,
            ),
            [_MISSING_FLAG_BY_KIND[kind]],
        )

    if entry.status in ("unavailable", "error"):
        flags = [
            _UNAVAILABLE_FLAG_BY_KIND[kind]
            if entry.status == "unavailable"
            else _ERROR_FLAG_BY_KIND[kind]
        ]
        rel_path: str | None = None
        file_exists = False
        actual_bytes: int | None = None
        error_code: str | None = None

        if entry.path is not None and (
            "\x00" in entry.path or bool(entry.path.strip())
        ):
            resolved = _resolve_safe_resource_path(entry.path, raw_data_dir)
            if resolved is None:
                error_code = "unsafe_path"
            else:
                rel_path, target_resolved = resolved
                file_exists, actual_bytes, error_code, _ = _stat_regular_file(
                    target_resolved
                )

        return (
            FileVerificationState(
                collector_status=entry.status,
                relative_path=rel_path,
                manifest_bytes=entry.bytes,
                manifest_sha256=entry.sha256,
                file_exists=file_exists,
                actual_bytes=actual_bytes,
                sha256_checked=False,
                integrity_passed=False,
                extraction_succeeded=None,
                error_code=error_code,
            ),
            flags,
        )

    # Nhánh status == "ok"
    missing_fields = entry.missing_ok_metadata_fields
    if entry.path is not None and "\x00" in entry.path:
        return _ok_failure_state(entry, error_code="unsafe_path"), []

    if "path" in missing_fields or entry.path is None:
        return _ok_failure_state(entry, error_code="incomplete_ok_metadata"), []

    resolved = _resolve_safe_resource_path(entry.path, raw_data_dir)
    if resolved is None:
        return _ok_failure_state(entry, error_code="unsafe_path"), []

    rel_path, target_resolved = resolved
    file_exists, actual_bytes, stat_error_code, missing_on_disk = _stat_regular_file(
        target_resolved
    )
    if missing_on_disk:
        return (
            _ok_failure_state(
                entry,
                relative_path=rel_path,
                error_code="incomplete_ok_metadata" if missing_fields else None,
            ),
            [_FILE_NOT_FOUND_FLAG_BY_KIND[kind]],
        )
    if not file_exists or actual_bytes is None:
        return _ok_failure_state(
            entry, relative_path=rel_path, error_code=stat_error_code
        ), []

    flags: list[QualityFlag] = []
    size_ok: bool | None = None
    if entry.bytes is not None:
        size_ok = actual_bytes == entry.bytes
        if not size_ok:
            flags.append(_SIZE_MISMATCH_FLAG_BY_KIND[kind])

    sha256_checked = False
    integrity_passed = False
    io_error_code: str | None = None

    if not skip_sha256 and entry.sha256 is not None:
        try:
            actual_sha256 = compute_file_sha256(target_resolved)
        except PermissionError:
            io_error_code = "permission_denied"
        except OSError:
            io_error_code = "read_error"
        else:
            sha256_checked = True
            sha256_ok = actual_sha256 == entry.sha256
            if not sha256_ok:
                flags.append(_SHA256_MISMATCH_FLAG_BY_KIND[kind])
            integrity_passed = bool(
                entry.has_complete_ok_metadata and size_ok is True and sha256_ok
            )

    final_error_code = io_error_code or (
        "incomplete_ok_metadata" if missing_fields else None
    )
    return (
        FileVerificationState(
            collector_status="ok",
            relative_path=rel_path,
            manifest_bytes=entry.bytes,
            manifest_sha256=entry.sha256,
            file_exists=True,
            actual_bytes=actual_bytes,
            sha256_checked=sha256_checked,
            integrity_passed=integrity_passed,
            extraction_succeeded=None,
            error_code=final_error_code,
        ),
        flags,
    )


class _DuplicateJsonKeyError(ValueError):
    """Lỗi nội bộ khi phát hiện khóa trùng lặp trong một JSON object của manifest."""


@dataclass
class _SnapshotTracker:
    """Lưu mã băm SHA-256 nhất quán từ chính lượt đọc streaming `manifest.jsonl`."""

    sha256: str | None = None


def _reject_json_constant(token: str) -> Any:
    del token
    raise ValueError("Non-standard JSON constant is not allowed.")


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise _DuplicateJsonKeyError("Duplicate JSON object key detected.")
        obj[key] = value
    return obj


def _stats_match(stat_a: os.stat_result, stat_b: os.stat_result) -> bool:
    if stat_a.st_size != stat_b.st_size or stat_a.st_mtime_ns != stat_b.st_mtime_ns:
        return False
    if stat_a.st_ino and stat_b.st_ino:
        return stat_a.st_dev == stat_b.st_dev and stat_a.st_ino == stat_b.st_ino
    return True


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise _DuplicateJsonKeyError("Duplicate JSON object key detected.")
        obj[key] = value
    return obj


def _stats_match(stat_a: os.stat_result, stat_b: os.stat_result) -> bool:
    if (
        stat_a.st_size != stat_b.st_size
        or stat_a.st_mtime_ns != stat_b.st_mtime_ns
    ):
        return False
    if stat_a.st_ino and stat_b.st_ino:
        return stat_a.st_dev == stat_b.st_dev and stat_a.st_ino == stat_b.st_ino
    return True


def _record_line_issue(
    line_issues: list[ManifestLineIssue],
    diagnostics: ManifestDiagnostics,
    *,
    line_number: int,
    error_code: ManifestLineErrorCode,
    first_line_number: int | None = None,
) -> None:
    issue = ManifestLineIssue(
        line_number=line_number,
        error_code=error_code,
        first_line_number=first_line_number,
    )
    line_issues.append(issue)
    diagnostics.line_issue_count += 1
    diagnostics.line_issue_counts_by_code[error_code] = (
        diagnostics.line_issue_counts_by_code.get(error_code, 0) + 1
    )
    if first_line_number is not None:
        LOGGER.warning(
            "Manifest line %d rejected (%s, first seen at line %d).",
            line_number,
            error_code,
            first_line_number,
        )
    else:
        LOGGER.warning("Manifest line %d rejected (%s).", line_number, error_code)


def _classify_key_or_schema_error(payload: Any) -> ManifestLineErrorCode:
    if isinstance(payload, dict) and "local_key" in payload:
        raw_key = payload["local_key"]
        if isinstance(raw_key, str):
            if raw_key.strip() == "":
                return "empty_local_key"
            if raw_key.strip() != raw_key or any(ch.isspace() for ch in raw_key):
                return "invalid_local_key"
    return "invalid_schema"


def _iter_manifest_entries(
    manifest_resolved: Path,
    *,
    limit: int | None,
    line_issues: list[ManifestLineIssue],
    diagnostics: ManifestDiagnostics,
    compute_full_sha256: bool = False,
    snapshot_tracker: _SnapshotTracker | None = None,
) -> Iterator[tuple[int, ManifestRecord]]:
    seen_local_keys: dict[str, int] = {}
    try:
        path_before = manifest_resolved.stat()
    except FileNotFoundError:
        raise ManifestSourceError(
            "manifest_not_found",
            "Configured manifest file does not exist.",
        ) from None
    except PermissionError:
        raise ManifestSourceError(
            "manifest_permission_denied",
            "Permission denied when accessing manifest file.",
        ) from None
    except OSError:
        raise ManifestSourceError(
            "manifest_read_error",
            "OS error while accessing manifest file metadata.",
        ) from None

    if not stat.S_ISREG(path_before.st_mode):
        raise ManifestSourceError(
            "manifest_not_regular_file",
            "Configured manifest path does not point to a regular file.",
        )

    try:
        handle = manifest_resolved.open("rb")
    except PermissionError:
        raise ManifestSourceError(
            "manifest_permission_denied",
            "Permission denied when opening manifest file.",
        ) from None
    except OSError:
        raise ManifestSourceError(
            "manifest_read_error",
            "OS error when opening manifest file.",
        ) from None

    hasher = hashlib.sha256()
    bytes_hashed = 0
    reached_eof = True

    with handle:
        try:
            before_fstat = os.fstat(handle.fileno())
        except OSError:
            raise ManifestSourceError(
                "manifest_read_error",
                "OS error while inspecting open manifest handle.",
            ) from None

        if not stat.S_ISREG(before_fstat.st_mode):
            raise ManifestSourceError(
                "manifest_not_regular_file",
                "Configured manifest path does not point to a regular file.",
            )
        if not _stats_match(before_fstat, path_before):
            raise ManifestSourceError(
                "manifest_modified_during_read",
                "Manifest file changed between path check and file open.",
            )

        try:
            for line_number, raw_line in enumerate(handle, start=1):
                hasher.update(raw_line)
                bytes_hashed += len(raw_line)
                diagnostics.total_lines_read += 1

                try:
                    decoded = raw_line.decode("utf-8")
                except UnicodeDecodeError:
                    _record_line_issue(
                        line_issues,
                        diagnostics,
                        line_number=line_number,
                        error_code="invalid_utf8",
                    )
                    continue

                if decoded.strip() == "":
                    diagnostics.blank_line_count += 1
                    continue

                try:
                    payload = json.loads(
                        decoded,
                        parse_constant=_reject_json_constant,
                        object_pairs_hook=_reject_duplicate_json_keys,
                    )
                except _DuplicateJsonKeyError:
                    _record_line_issue(
                        line_issues,
                        diagnostics,
                        line_number=line_number,
                        error_code="duplicate_json_key",
                    )
                    continue
                except (json.JSONDecodeError, ValueError):
                    _record_line_issue(
                        line_issues,
                        diagnostics,
                        line_number=line_number,
                        error_code="invalid_json",
                    )
                    continue

                if not isinstance(payload, dict):
                    _record_line_issue(
                        line_issues,
                        diagnostics,
                        line_number=line_number,
                        error_code="invalid_schema",
                    )
                    continue

                key_error = _classify_key_or_schema_error(payload)
                if key_error != "invalid_schema":
                    _record_line_issue(
                        line_issues,
                        diagnostics,
                        line_number=line_number,
                        error_code=key_error,
                    )
                    continue

                try:
                    record = ManifestRecord.model_validate(payload)
                except ValidationError:
                    _record_line_issue(
                        line_issues,
                        diagnostics,
                        line_number=line_number,
                        error_code="invalid_schema",
                    )
                    continue

                first_seen = seen_local_keys.get(record.local_key)
                if first_seen is not None:
                    _record_line_issue(
                        line_issues,
                        diagnostics,
                        line_number=line_number,
                        error_code="duplicate_local_key",
                        first_line_number=first_seen,
                    )
                    continue

                seen_local_keys[record.local_key] = line_number
                diagnostics.valid_record_count += 1
                yield line_number, record

                if limit is not None and diagnostics.valid_record_count >= limit:
                    diagnostics.limit_reached = True
                    reached_eof = False
                    break

            diagnostics.full_manifest_scanned = reached_eof

            if compute_full_sha256 and not reached_eof:
                chunk_size = _validate_chunk_size(None)
                while chunk := handle.read(chunk_size):
                    hasher.update(chunk)
                    bytes_hashed += len(chunk)

            after_fstat = os.fstat(handle.fileno())
        except PermissionError:
            raise ManifestSourceError(
                "manifest_permission_denied",
                "Permission denied while streaming manifest file.",
            ) from None
        except OSError:
            raise ManifestSourceError(
                "manifest_read_error",
                "OS error while streaming manifest file.",
            ) from None

        if not _stats_match(before_fstat, after_fstat):
            raise ManifestSourceError(
                "manifest_modified_during_read",
                "Manifest file metadata changed while reading.",
            )
        if (reached_eof or compute_full_sha256) and (
            bytes_hashed != before_fstat.st_size or bytes_hashed != after_fstat.st_size
        ):
            raise ManifestSourceError(
                "manifest_modified_during_read",
                "Manifest byte length changed while reading.",
            )
        if not _stats_match(before_fstat, after_fstat):
            raise ManifestSourceError(
                "manifest_modified_during_read",
                "Manifest file metadata changed while reading.",
            )
        if (reached_eof or compute_full_sha256) and (
            bytes_hashed != before_fstat.st_size
            or bytes_hashed != after_fstat.st_size
        ):
            raise ManifestSourceError(
                "manifest_modified_during_read",
                "Manifest byte length changed while reading.",
            )

    try:
        path_after = manifest_resolved.stat()
    except FileNotFoundError:
        raise ManifestSourceError(
            "manifest_modified_during_read",
            "Manifest file disappeared or was replaced while reading.",
        ) from None
    except PermissionError:
        raise ManifestSourceError(
            "manifest_permission_denied",
            "Permission denied after reading manifest file.",
        ) from None
    except OSError:
        raise ManifestSourceError(
            "manifest_read_error",
            "OS error while verifying manifest snapshot after reading.",
        ) from None

    if not stat.S_ISREG(path_after.st_mode) or not _stats_match(
        before_fstat, path_after
    ):
        raise ManifestSourceError(
            "manifest_modified_during_read",
            "Manifest file was replaced or modified during read.",
        )

    if compute_full_sha256:
        stream_digest = hasher.hexdigest().lower()
        try:
            post_digest = _stream_sha256(manifest_resolved)
        except FileNotFoundError:
            raise ManifestSourceError(
                "manifest_modified_during_read",
                "Manifest file disappeared during snapshot verification.",
            ) from None
        except PermissionError:
            raise ManifestSourceError(
                "manifest_permission_denied",
                "Permission denied during manifest snapshot verification.",
            ) from None
        except OSError:
            raise ManifestSourceError(
                "manifest_read_error",
                "OS error during manifest snapshot verification.",
            ) from None

        if post_digest != stream_digest:
            raise ManifestSourceError(
                "manifest_modified_during_read",
                "Manifest contents changed during read.",
            )
        if snapshot_tracker is not None:
            snapshot_tracker.sha256 = stream_digest


def verify_manifest_record(
    record: ManifestRecord,
    *,
    line_number: int,
    raw_data_dir: Path,
    existing_category_cfg: ExistingCategoryConfig,
    skip_sha256: bool = False,
) -> VerifiedManifestRecord:
    """Kiểm định cả 3 tệp của một `ManifestRecord` hợp lệ và đóng gói bản ghi bàn giao."""
    states: dict[FileKind, FileVerificationState] = {}
    ordered_flags: list[QualityFlag] = []
    seen_flags: set[QualityFlag] = set()

    for kind in FILE_KINDS:
        state, kind_flags = verify_manifest_file(
            record.files.get(kind),
            kind,
            raw_data_dir,
            skip_sha256=skip_sha256,
        )
        states[kind] = state
        for flag in kind_flags:
            if flag not in seen_flags:
                seen_flags.add(flag)
                ordered_flags.append(flag)

    category_result = extract_existing_category_with_reason(
        record.visible_cells, existing_category_cfg
    )
    return VerifiedManifestRecord(
        line_number=line_number,
        local_key=record.local_key,
        record_id=make_record_id(record.local_key),
        title_raw=record.title,
        existing_category=category_result.value,
        existing_category_reason=category_result.reason,
        original_file=states["original"],
        edited_file=states["edited"],
        audio_file=states["audio"],
        quality_flags=ordered_flags,
    )


def _update_diagnostics_for_verified_record(
    diagnostics: ManifestDiagnostics,
    verified: VerifiedManifestRecord,
) -> None:
    if verified.quality_flags:
        diagnostics.records_with_flags_count += 1
        diagnostics.total_flag_count += len(verified.quality_flags)
        for flag in verified.quality_flags:
            diagnostics.quality_flag_counts[flag] = (
                diagnostics.quality_flag_counts.get(flag, 0) + 1
            )

    for kind, state in (
        ("original", verified.original_file),
        ("edited", verified.edited_file),
        ("audio", verified.audio_file),
    ):
        if state.error_code is not None:
            kind_counts = diagnostics.file_error_code_counts[kind]
            kind_counts[state.error_code] = kind_counts.get(state.error_code, 0) + 1

    reason = verified.existing_category_reason
    diagnostics.existing_category_counts[reason] = (
        diagnostics.existing_category_counts.get(reason, 0) + 1
    )


def load_manifest_records(
    manifest_path: Path,
    limit: int | None = None,
    *,
    raw_data_dir: Path | None = None,
) -> tuple[list[ManifestRecord], str]:
    """Đọc `manifest.jsonl` một lượt, kiểm tra duy nhất `local_key` và trả về `(records, sha256_manifest)`."""
    _validate_limit(limit)
    manifest_resolved = _validate_and_stat_manifest_path(
        manifest_path, raw_data_dir=raw_data_dir
    )

    line_issues: list[ManifestLineIssue] = []
    diagnostics = ManifestDiagnostics(
        is_trial_run=limit is not None,
        skip_sha256_used=False,
        limit=limit,
        duplicate_check_scope="prefix_until_limit"
        if limit is not None
        else "full_manifest",
    )
    snapshot_tracker = _SnapshotTracker()
    records: list[ManifestRecord] = []
    for _, record in _iter_manifest_entries(
        manifest_resolved,
        limit=limit,
        line_issues=line_issues,
        diagnostics=diagnostics,
        compute_full_sha256=True,
        snapshot_tracker=snapshot_tracker,
    ):
        records.append(record)

    if line_issues:
        raise ManifestIntegrityError(line_issues, diagnostics)
    if snapshot_tracker.sha256 is None:
        raise ManifestSourceError(
            "manifest_modified_during_read",
            "Manifest snapshot checksum could not be finalized.",
        )
    return records, snapshot_tracker.sha256


def _iter_verified_manifest_records_impl(
    config: PreprocessingConfig,
    *,
    repo_root: Path | str | None = None,
    diagnostics: ManifestDiagnostics | None = None,
    line_issues: list[ManifestLineIssue] | None = None,
    raise_on_incomplete: bool = True,
    compute_full_sha256: bool = False,
    snapshot_tracker: _SnapshotTracker | None = None,
) -> Iterator[VerifiedManifestRecord]:
    raw_dir_resolved, manifest_resolved = resolve_manifest_paths(
        config, repo_root=repo_root
    )
    _validate_and_stat_manifest_path(manifest_resolved, raw_data_dir=raw_dir_resolved)

    effective_diagnostics = (
        diagnostics if diagnostics is not None else ManifestDiagnostics()
    )
    effective_diagnostics.total_lines_read = 0
    effective_diagnostics.blank_line_count = 0
    effective_diagnostics.valid_record_count = 0
    effective_diagnostics.records_with_flags_count = 0
    effective_diagnostics.total_flag_count = 0
    effective_diagnostics.line_issue_count = 0
    effective_diagnostics.line_issue_counts_by_code.clear()
    effective_diagnostics.quality_flag_counts.clear()
    effective_diagnostics.file_error_code_counts = {
        "original": {},
        "edited": {},
        "audio": {},
    }
    effective_diagnostics.existing_category_counts.clear()
    effective_diagnostics.is_trial_run = config.is_trial_run
    effective_diagnostics.skip_sha256_used = config.runtime.skip_sha256
    effective_diagnostics.limit = config.runtime.limit
    effective_diagnostics.limit_reached = False
    effective_diagnostics.full_manifest_scanned = False
    effective_diagnostics.duplicate_check_scope = (
        "prefix_until_limit" if config.runtime.limit is not None else "full_manifest"
    )

    effective_issues = line_issues if line_issues is not None else []
    effective_issues.clear()

    for line_number, record in _iter_manifest_entries(
        manifest_resolved,
        limit=config.runtime.limit,
        line_issues=effective_issues,
        diagnostics=effective_diagnostics,
        compute_full_sha256=compute_full_sha256,
        snapshot_tracker=snapshot_tracker,
    ):
        verified = verify_manifest_record(
            record,
            line_number=line_number,
            raw_data_dir=raw_dir_resolved,
            existing_category_cfg=config.existing_category,
            skip_sha256=config.runtime.skip_sha256,
        )
        _update_diagnostics_for_verified_record(effective_diagnostics, verified)
        yield verified

    if effective_issues and raise_on_incomplete:
        raise ManifestIntegrityError(effective_issues, effective_diagnostics)


def iter_verified_manifest_records(
    config: PreprocessingConfig,
    *,
    repo_root: Path | str | None = None,
    diagnostics: ManifestDiagnostics | None = None,
    line_issues: list[ManifestLineIssue] | None = None,
    raise_on_incomplete: bool = True,
) -> Iterator[VerifiedManifestRecord]:
    """Duyệt từng bản ghi từ `manifest.jsonl` và kiểm định độc lập 3 tệp để bàn giao cho Bước 3."""
    return _iter_verified_manifest_records_impl(
        config,
        repo_root=repo_root,
        diagnostics=diagnostics,
        line_issues=line_issues,
        raise_on_incomplete=raise_on_incomplete,
    )


def load_and_verify_manifest(
    config: PreprocessingConfig,
    *,
    repo_root: Path | str | None = None,
    include_manifest_sha256: bool = True,
    strict: bool = False,
) -> ManifestVerificationResult:
    """Nạp toàn bộ (hoặc tới `limit`) bản ghi manifest đã kiểm định trong cùng một snapshot đọc."""
    diagnostics = ManifestDiagnostics()
    line_issues: list[ManifestLineIssue] = []
    snapshot_tracker = _SnapshotTracker()
    records = list(
        _iter_verified_manifest_records_impl(
            config,
            repo_root=repo_root,
            diagnostics=diagnostics,
            line_issues=line_issues,
            raise_on_incomplete=False,
            compute_full_sha256=include_manifest_sha256,
            snapshot_tracker=snapshot_tracker,
        )
    )

    if strict and line_issues:
        raise ManifestIntegrityError(line_issues, diagnostics)

    return ManifestVerificationResult(
        status="incomplete" if line_issues else "ok",
        is_trial_run=config.is_trial_run,
        skip_sha256_used=config.runtime.skip_sha256,
        source_manifest_sha256=snapshot_tracker.sha256,
        records=records,
        line_issues=line_issues,
        diagnostics=diagnostics,
    )
