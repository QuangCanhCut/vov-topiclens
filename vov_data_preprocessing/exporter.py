"""Xuất dữ liệu hai tầng JSONL/Parquet, hợp đồng cache interim và công bố nguyên tử (Bước 7).

Nhiệm vụ của file này:
- Định nghĩa hợp đồng cache trung gian `InterimCacheRecord` (kế thừa `InterimRecord` với đầy đủ
  `*_effective_text`, `*_outcome`, `*_skip_reason`, `line_number`, `existing_category_reason`,
  `extraction_quality_flags`) và `InterimCacheMetadata` (kèm vân tay cấu hình trích xuất và
  vân tay trạng thái xác minh Bước 2).
- Ánh xạ thuần `to_processed_record(DeduplicatedRecord) -> ProcessedRecord` và xây dựng
  `SummaryReport` sạch không chứa transcript, tiêu đề, `local_key` hay đường dẫn máy.
- Ghi JSONL streaming UTF-8 (không BOM, `\n`, `ensure_ascii=False`, `allow_nan=False`), hỗ trợ
  Parquet tùy chọn qua `pyarrow` import lười với schema tường minh.
- Triển khai `StagedOutputPublisher` (khóa thư mục đích, tạo toàn bộ `.tmp`, tính checksum chính
  xác sau khi đóng writer, thay thế tệp dữ liệu trước và `summary` sau cùng, khôi phục bản cũ khi
  lỗi `os.replace` giữa chừng) và `verify_published_outputs()` để kiểm tra tính toàn vẹn bộ kết quả.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vov_data_preprocessing.config import (
    LOCK_FILENAME,
    REPO_ROOT,
    PreprocessingConfig,
    is_reserved_lock_filename,
    normalize_artifact_alias,
)
from vov_data_preprocessing.deduplicator import DeduplicatedRecord, DeduplicationResult
from vov_data_preprocessing.docx_extractor import DocxOutcome, DocxSkipReason
from vov_data_preprocessing.io_manifest import (
    CompletionStatus,
    ExistingCategoryReason,
    VerifiedManifestRecord,
)
from vov_data_preprocessing.schemas import (
    EXTRACTION_LOGIC_VERSION,
    INTERIM_SCHEMA_VERSION,
    PIPELINE_VERSION,
    SCHEMA_VERSION,
    FileKind,
    FileStateSummary,
    FileVerificationState,
    InterimRecord,
    ModalitySummary,
    OutputFileChecksum,
    ProcessedRecord,
    QualityFlag,
    SummaryReport,
    _is_within_directory,
    _same_resolved_path,
    _validate_plain_artifact_name,
    _validate_required_sha256,
)

LOGGER = logging.getLogger(__name__)

DEFAULT_HASH_CHUNK_SIZE: int = 1024 * 1024  # 1 MiB
_PARQUET_BATCH_SIZE: int = 512
_HEX_SHA256_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")

_REQUIRED_INTERIM_META_KEYS = frozenset(
    {
        "interim_schema_version",
        "pipeline_version",
        "extraction_logic_version",
        "created_timestamp_utc",
        "source_manifest_sha256",
        "manifest_completion_status",
        "is_trial_run",
        "skip_sha256_used",
        "limit",
        "record_count",
        "interim_artifact_name",
        "interim_jsonl_bytes",
        "interim_jsonl_sha256",
        "extraction_config_fingerprint",
        "source_verification_fingerprint",
    }
)

_REQUIRED_INTERIM_CACHE_RECORD_KEYS = frozenset(
    {
        "interim_schema_version",
        "pipeline_version",
        "source_manifest_sha256",
        "is_trial_run",
        "skip_sha256_used",
        "record_id",
        "local_key",
        "title_raw",
        "title_normalized",
        "existing_category",
        "original_file",
        "edited_file",
        "audio_file",
        "original_raw_text",
        "original_basic_text",
        "edited_raw_text",
        "edited_basic_text",
        "quality_flags",
        "line_number",
        "existing_category_reason",
        "original_effective_text",
        "edited_effective_text",
        "original_outcome",
        "edited_outcome",
        "original_skip_reason",
        "edited_skip_reason",
        "extraction_quality_flags",
    }
)


class PreprocessingError(RuntimeError):
    """Ngoại lệ nền tảng đã làm sạch của pipeline tiền xử lý kèm mã lỗi và exit code."""

    def __init__(
        self,
        error_code: str,
        message: str,
        *,
        exit_code: int = 1,
    ) -> None:
        self.error_code = error_code
        self.exit_code = exit_code
        super().__init__(f"[{error_code}] {message}")


class ExportError(PreprocessingError):
    """Lỗi ghi, đọc cache, khóa tệp hoặc công bố/xác minh đầu ra đã làm sạch."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(error_code, message, exit_code=1)


class OptionalDependencyError(PreprocessingError):
    """Lỗi thiếu thư viện tùy chọn (như `pyarrow`) khi người dùng yêu cầu Parquet."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(error_code, message, exit_code=2)


class InterimCacheRecord(InterimRecord):
    """Bản ghi cache interim trên đĩa bảo toàn đủ thông tin trích xuất Bước 3 (bao gồm bảng DOCX)."""

    line_number: int = Field(..., ge=1)
    existing_category_reason: ExistingCategoryReason
    original_effective_text: str | None
    edited_effective_text: str | None
    original_outcome: DocxOutcome
    edited_outcome: DocxOutcome
    original_skip_reason: DocxSkipReason | None
    edited_skip_reason: DocxSkipReason | None
    extraction_quality_flags: list[QualityFlag]

    @field_validator("extraction_quality_flags")
    @classmethod
    def _check_unique_extraction_flags(
        cls, value: list[QualityFlag]
    ) -> list[QualityFlag]:
        if len(value) != len(set(value)):
            raise ValueError(
                "extraction_quality_flags must not contain duplicate entries."
            )
        return value

    @model_validator(mode="after")
    def _validate_cache_record_invariants(self) -> InterimCacheRecord:
        if self.interim_schema_version != INTERIM_SCHEMA_VERSION:
            raise ValueError(
                f"Unsupported interim_schema_version: expected {INTERIM_SCHEMA_VERSION!r}."
            )
        if self.pipeline_version != PIPELINE_VERSION:
            raise ValueError(
                f"Unsupported pipeline_version: expected {PIPELINE_VERSION!r}."
            )

        for kind, outcome, skip_reason, file_state, raw_text, basic_text, eff_text in (
            (
                "original",
                self.original_outcome,
                self.original_skip_reason,
                self.original_file,
                self.original_raw_text,
                self.original_basic_text,
                self.original_effective_text,
            ),
            (
                "edited",
                self.edited_outcome,
                self.edited_skip_reason,
                self.edited_file,
                self.edited_raw_text,
                self.edited_basic_text,
                self.edited_effective_text,
            ),
        ):
            if outcome == "skipped":
                if skip_reason is None:
                    raise ValueError(f"{kind}_skip_reason is required when skipped.")
                if file_state.extraction_succeeded is not None:
                    raise ValueError(
                        f"{kind}_file.extraction_succeeded must be None when skipped."
                    )
                if (
                    raw_text is not None
                    or basic_text is not None
                    or eff_text is not None
                ):
                    raise ValueError(f"{kind} text fields must be None when skipped.")
            elif outcome in ("extracted", "empty", "too_short"):
                if skip_reason is not None:
                    raise ValueError(
                        f"{kind}_skip_reason must be None when outcome is {outcome!r}."
                    )
                if file_state.extraction_succeeded is not True:
                    raise ValueError(
                        f"{kind}_file.extraction_succeeded must be True when outcome is {outcome!r}."
                    )
                if raw_text is None or basic_text is None:
                    raise ValueError(
                        f"{kind} raw/basic text must not be None when outcome is {outcome!r}."
                    )
            else:
                if skip_reason is not None:
                    raise ValueError(
                        f"{kind}_skip_reason must be None when outcome is {outcome!r}."
                    )
                if file_state.extraction_succeeded is not False:
                    raise ValueError(
                        f"{kind}_file.extraction_succeeded must be False when outcome is {outcome!r}."
                    )
                if not file_state.error_code:
                    raise ValueError(
                        f"{kind}_file.error_code is required when outcome is {outcome!r}."
                    )
                if (
                    raw_text is not None
                    or basic_text is not None
                    or eff_text is not None
                ):
                    raise ValueError(
                        f"{kind} text fields must be None when outcome is {outcome!r}."
                    )
        return self


class InterimCacheMetadata(BaseModel):
    """Metadata sạch của cache interim phục vụ đối chiếu tính tương thích và toàn vẹn."""

    model_config = ConfigDict(extra="forbid")

    interim_schema_version: str
    pipeline_version: str
    extraction_logic_version: str
    created_timestamp_utc: str
    source_manifest_sha256: str
    manifest_completion_status: CompletionStatus
    is_trial_run: bool
    skip_sha256_used: bool
    limit: int | None = Field(default=None, ge=1)
    record_count: int = Field(..., ge=0)
    interim_artifact_name: str
    interim_jsonl_bytes: int = Field(..., ge=0)
    interim_jsonl_sha256: str
    extraction_config_fingerprint: str
    source_verification_fingerprint: str

    @field_validator("interim_artifact_name")
    @classmethod
    def _check_artifact_name(cls, value: str) -> str:
        return _validate_plain_artifact_name(value)

    @field_validator(
        "source_manifest_sha256",
        "interim_jsonl_sha256",
        "extraction_config_fingerprint",
        "source_verification_fingerprint",
    )
    @classmethod
    def _check_sha256(cls, value: str) -> str:
        return _validate_required_sha256(value)

    @model_validator(mode="after")
    def _validate_metadata_invariants(self) -> InterimCacheMetadata:
        if self.interim_schema_version != INTERIM_SCHEMA_VERSION:
            raise ValueError(
                f"Incompatible interim_schema_version: expected {INTERIM_SCHEMA_VERSION!r}."
            )
        if self.pipeline_version != PIPELINE_VERSION:
            raise ValueError(
                f"Incompatible pipeline_version: expected {PIPELINE_VERSION!r}."
            )
        if self.extraction_logic_version != EXTRACTION_LOGIC_VERSION:
            raise ValueError(
                f"Incompatible extraction_logic_version: expected {EXTRACTION_LOGIC_VERSION!r}."
            )
        if self.skip_sha256_used and not self.is_trial_run:
            raise ValueError("is_trial_run must be True when skip_sha256_used is True.")
        if self.limit is not None and not self.is_trial_run:
            raise ValueError("is_trial_run must be True when limit is set.")
        if self.is_trial_run:
            if self.manifest_completion_status != "trial_scope_ok":
                raise ValueError(
                    "Trial cache metadata must have manifest_completion_status='trial_scope_ok'."
                )
            if self.limit is None and not self.skip_sha256_used:
                raise ValueError(
                    "Trial cache metadata requires limit or skip_sha256_used=True."
                )
        else:
            if self.manifest_completion_status != "official_complete":
                raise ValueError(
                    "Official cache metadata must have manifest_completion_status='official_complete'."
                )
            if self.skip_sha256_used or self.limit is not None:
                raise ValueError(
                    "Official cache metadata cannot set skip_sha256_used or limit."
                )
        return self


@dataclass(frozen=True)
class ResolvedOutputTargets:
    """Đường dẫn đầu ra đã kiểm tra an toàn theo `repo_root` cho một lượt chạy."""

    interim_dir: Path
    processed_dir: Path
    interim_jsonl_path: Path
    interim_meta_path: Path
    processed_jsonl_path: Path | None
    processed_parquet_path: Path | None
    summary_path: Path


def is_valid_sha256_strict(value: str | None) -> bool:
    """Kiểm tra SHA-256 đúng 64 ký tự hex (không khoảng trắng, không xuống dòng cuối chuỗi)."""
    return (
        isinstance(value, str)
        and len(value) == 64
        and _HEX_SHA256_RE.fullmatch(value) is not None
    )


def utc_timestamp_iso() -> str:
    """Sinh chuỗi timestamp UTC ISO-8601 có múi giờ (`Z`)."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _canonical_sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_extraction_config_fingerprint(config: PreprocessingConfig) -> str:
    """Tính dấu vân tay SHA-256 cho cấu hình ảnh hưởng tới bước trích xuất DOCX & category."""
    payload = {
        "extraction_logic_version": EXTRACTION_LOGIC_VERSION,
        "table_cell_separator": config.normalization.table_cell_separator,
        "existing_category": {
            "enabled": config.existing_category.enabled,
            "cell_index": config.existing_category.cell_index,
            "line_index": config.existing_category.line_index,
        },
    }
    return _canonical_sha256(payload)


def compute_source_verification_fingerprint(
    records: Sequence[VerifiedManifestRecord],
) -> str:
    """Tính dấu vân tay SHA-256 cho thứ tự định danh và trạng thái kiểm định Bước 2 trước trích xuất."""
    payload = [
        {
            "line_number": rec.line_number,
            "local_key": rec.local_key,
            "record_id": rec.record_id,
            "existing_category": rec.existing_category,
            "existing_category_reason": rec.existing_category_reason,
            "original_file": rec.original_file.model_dump(mode="json"),
            "edited_file": rec.edited_file.model_dump(mode="json"),
            "audio_file": rec.audio_file.model_dump(mode="json"),
            "quality_flags": [flag.value for flag in rec.quality_flags],
        }
        for rec in records
    ]
    return _canonical_sha256(payload)


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON key detected.")
        obj[key] = value
    return obj


def _reject_non_finite_json_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant is not allowed: {token!r}")


def _strict_json_loads(raw_text: str) -> Any:
    return json.loads(
        raw_text,
        object_pairs_hook=_reject_duplicate_json_keys,
        parse_constant=_reject_non_finite_json_constant,
    )


def _compute_file_size_and_sha256(path: Path) -> tuple[int, str]:
    hasher = hashlib.sha256()
    total_bytes = 0
    with path.open("rb") as handle:
        while chunk := handle.read(DEFAULT_HASH_CHUNK_SIZE):
            total_bytes += len(chunk)
            hasher.update(chunk)
    return total_bytes, hasher.hexdigest().lower()


_UNSUPPORTED_FSYNC_ERRNOS: frozenset[int] = frozenset(
    err
    for err in (
        getattr(errno, "EINVAL", None),
        getattr(errno, "EROFS", None),
        getattr(errno, "EOPNOTSUPP", None),
        getattr(errno, "ENOTSUP", None),
    )
    if isinstance(err, int)
)


def _safe_fsync(fd: int) -> None:
    """Đồng bộ mô tả tệp; chỉ bỏ qua mã lỗi OS không hỗ trợ fsync, giữ nguyên mọi lỗi I/O thật."""
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno in _UNSUPPORTED_FSYNC_ERRNOS:
            return
        raise


def _is_reparse_point(st: os.stat_result) -> bool:
    return bool(
        getattr(st, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    )


def _validate_directory_chain(
    dir_path: Path,
    *,
    resolved_root: Path,
    allowed_root: Path,
    collector_root: Path,
    raw_data_resolved: Path,
    manifest_resolved: Path,
) -> Path:
    try:
        resolved_dir = dir_path.resolve(strict=False)
    except (OSError, RuntimeError):
        raise ExportError(
            "unsafe_output_path",
            "Failed to resolve configured output directory safely.",
        ) from None

    if (
        _is_within_directory(resolved_dir, collector_root)
        or _is_within_directory(resolved_dir, raw_data_resolved)
        or _same_resolved_path(resolved_dir, manifest_resolved)
        or not _is_within_directory(resolved_dir, allowed_root)
    ):
        raise ExportError(
            "unsafe_output_path",
            "Configured output directory violates repository safety boundaries.",
        )

    try:
        rel = dir_path.relative_to(resolved_root)
    except ValueError:
        raise ExportError(
            "unsafe_output_path",
            "Configured output directory escapes repository root.",
        ) from None

    cur = resolved_root
    for part in rel.parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            continue
        except OSError:
            raise ExportError(
                "unsafe_output_path",
                "Failed to inspect configured output directory path.",
            ) from None
        if stat.S_ISLNK(st.st_mode) or _is_reparse_point(st):
            raise ExportError(
                "unsafe_output_path",
                "Configured output directory chain must not contain symlinks or junctions.",
            )
        if not stat.S_ISDIR(st.st_mode):
            raise ExportError(
                "unsafe_output_path",
                "Configured output directory path collides with a non-directory entry.",
            )
    return dir_path


def _validate_target_file_path(
    target_path: Path,
    expected_parent_dir: Path | None = None,
    *,
    must_exist: bool = False,
) -> Path:
    raw_path = Path(target_path)
    try:
        plain_name = _validate_plain_artifact_name(raw_path.name)
    except ValueError:
        raise ExportError(
            "unsafe_output_path",
            "Target output filename failed plain-filename validation.",
        ) from None

    if is_reserved_lock_filename(plain_name):
        raise ExportError(
            "reserved_lock_filename",
            f"Reserved lock filename {LOCK_FILENAME!r} cannot be used as an output artifact.",
        )

    if expected_parent_dir is not None:
        if raw_path.parent.resolve(strict=False) != expected_parent_dir.resolve(
            strict=False
        ):
            raise ExportError(
                "unsafe_output_path",
                "Target output path does not belong to its expected active directory.",
            )
        direct_path = expected_parent_dir / plain_name
    else:
        direct_path = raw_path

    parent = direct_path.parent
    try:
        pst = os.lstat(parent)
    except FileNotFoundError:
        pst = None
    except OSError:
        raise ExportError(
            "unsafe_output_path",
            "Target parent directory is inaccessible.",
        ) from None

    if pst is not None:
        if stat.S_ISLNK(pst.st_mode) or _is_reparse_point(pst):
            raise ExportError(
                "unsafe_output_path",
                "Target parent directory must not be a symlink or reparse point.",
            )
        if not stat.S_ISDIR(pst.st_mode):
            raise ExportError(
                "unsafe_output_path",
                "Target parent path is not a directory.",
            )

    try:
        st = os.lstat(direct_path)
    except FileNotFoundError:
        if must_exist:
            raise ExportError(
                "missing_output_artifact",
                f"Output artifact {plain_name!r} is missing.",
            ) from None
        return direct_path
    except OSError:
        raise ExportError(
            "unsafe_output_path",
            f"Failed to inspect target path for {plain_name!r}.",
        ) from None

    if stat.S_ISLNK(st.st_mode) or _is_reparse_point(st):
        raise ExportError(
            "unsafe_output_path",
            f"Target path {plain_name!r} must not be a symlink or reparse point.",
        )
    if stat.S_ISDIR(st.st_mode):
        raise ExportError(
            "unsafe_output_path",
            f"Target path {plain_name!r} collides with an existing directory.",
        )
    if not stat.S_ISREG(st.st_mode):
        raise ExportError(
            "unsafe_output_path",
            f"Target path {plain_name!r} exists and is not a regular file.",
        )
    return direct_path


def _resolve_repo_root(repo_root: Path | str | None) -> Path:
    return (
        Path(repo_root).resolve(strict=False)
        if repo_root is not None
        else REPO_ROOT.resolve(strict=False)
    )


def resolve_output_targets(
    config: PreprocessingConfig,
    *,
    repo_root: Path | str | None = None,
) -> ResolvedOutputTargets:
    """Kiểm tra và giải quyết toàn bộ đường dẫn đầu ra (official & trial) theo `repo_root`."""
    if not isinstance(config, PreprocessingConfig):
        raise TypeError("config must be a PreprocessingConfig.")

    resolved_root = _resolve_repo_root(repo_root)
    expected_interim_root = resolved_root / "data" / "interim"
    expected_processed_root = resolved_root / "data" / "processed"
    collector_root = (resolved_root / "vov_data_collector").resolve(strict=False)
    raw_data_resolved = (resolved_root / config.paths.raw_data_dir).resolve(
        strict=False
    )
    manifest_resolved = (raw_data_resolved / config.paths.manifest_filename).resolve(
        strict=False
    )

    interim_official_lexical = resolved_root / config.paths.interim_dir
    interim_trial_lexical = resolved_root / config.paths.trial_interim_dir
    processed_official_lexical = resolved_root / config.paths.processed_dir
    processed_trial_lexical = resolved_root / config.paths.trial_processed_dir

    # Kiểm tra an toàn chuỗi thư mục cấu hình mà không dereference tệp đích cuối.
    interim_official = _validate_directory_chain(
        interim_official_lexical,
        resolved_root=resolved_root,
        allowed_root=expected_interim_root,
        collector_root=collector_root,
        raw_data_resolved=raw_data_resolved,
        manifest_resolved=manifest_resolved,
    )
    interim_trial = _validate_directory_chain(
        interim_trial_lexical,
        resolved_root=resolved_root,
        allowed_root=expected_interim_root,
        collector_root=collector_root,
        raw_data_resolved=raw_data_resolved,
        manifest_resolved=manifest_resolved,
    )
    processed_official = _validate_directory_chain(
        processed_official_lexical,
        resolved_root=resolved_root,
        allowed_root=expected_processed_root,
        collector_root=collector_root,
        raw_data_resolved=raw_data_resolved,
        manifest_resolved=manifest_resolved,
    )
    processed_trial = _validate_directory_chain(
        processed_trial_lexical,
        resolved_root=resolved_root,
        allowed_root=expected_processed_root,
        collector_root=collector_root,
        raw_data_resolved=raw_data_resolved,
        manifest_resolved=manifest_resolved,
    )

    if _same_resolved_path(
        interim_official.resolve(strict=False), interim_trial.resolve(strict=False)
    ) or _same_resolved_path(
        processed_official.resolve(strict=False), processed_trial.resolve(strict=False)
    ):
        raise ExportError(
            "output_path_collision",
            "Official and trial output directories must resolve to distinct locations.",
        )

    def _build_pair(interim_base: Path, processed_base: Path) -> dict[str, Path | None]:
        return {
            "interim_jsonl": interim_base / config.output.interim_filename,
            "interim_meta": interim_base / config.output.interim_meta_filename,
            "processed_jsonl": (
                processed_base / config.output.processed_filename
                if config.output.export_jsonl
                else None
            ),
            "processed_parquet": (
                processed_base / config.output.processed_parquet_filename
                if config.output.export_parquet
                else None
            ),
            "summary": processed_base / config.output.summary_filename,
        }

    official_map = _build_pair(interim_official, processed_official)
    trial_map = _build_pair(interim_trial, processed_trial)

    protected_dirs = (
        interim_official.resolve(strict=False),
        interim_trial.resolve(strict=False),
        processed_official.resolve(strict=False),
        processed_trial.resolve(strict=False),
    )
    all_targets = [
        path
        for mapping in (official_map, trial_map)
        for path in mapping.values()
        if path is not None
    ]
    normalized_targets = [
        (
            os.path.normcase(str(path.parent.resolve(strict=False))),
            normalize_artifact_alias(path.name),
        )
        for path in all_targets
    ]
    if len(normalized_targets) != len(set(normalized_targets)):
        raise ExportError(
            "output_path_collision",
            "Output file paths collide between official/trial or derived artifact names.",
        )

    active_interim = interim_trial if config.is_trial_run else interim_official
    active_processed = processed_trial if config.is_trial_run else processed_official
    active_map = trial_map if config.is_trial_run else official_map

    active_names = [path.name for path in active_map.values() if path is not None]
    for name in active_names:
        if is_reserved_lock_filename(name):
            raise ExportError(
                "reserved_lock_filename",
                f"Output artifact filename must not use reserved lock filename {LOCK_FILENAME!r}.",
            )
    lowered_names = [normalize_artifact_alias(name) for name in active_names]
    if len(lowered_names) != len(set(lowered_names)):
        raise ExportError(
            "output_path_collision",
            "Active output artifact basenames must be distinct for SummaryReport.",
        )

    # Kiểm tra đích tồn tại trên đĩa dưới chế độ hiện tại bằng os.lstat (chặn symlink/dir/reparse point).
    validated_interim_jsonl = _validate_target_file_path(
        active_map["interim_jsonl"],
        active_interim,  # type: ignore[arg-type]
    )
    validated_interim_meta = _validate_target_file_path(
        active_map["interim_meta"],
        active_interim,  # type: ignore[arg-type]
    )
    validated_processed_jsonl = (
        _validate_target_file_path(active_map["processed_jsonl"], active_processed)
        if active_map["processed_jsonl"] is not None
        else None
    )
    validated_processed_parquet = (
        _validate_target_file_path(active_map["processed_parquet"], active_processed)
        if active_map["processed_parquet"] is not None
        else None
    )
    validated_summary = _validate_target_file_path(
        active_map["summary"],
        active_processed,  # type: ignore[arg-type]
    )

    for target in all_targets:
        resolved_target = target.resolve(strict=False)
        if (
            _is_within_directory(resolved_target, collector_root)
            or _is_within_directory(resolved_target, raw_data_resolved)
            or _same_resolved_path(resolved_target, manifest_resolved)
            or any(_same_resolved_path(resolved_target, d) for d in protected_dirs)
        ):
            raise ExportError(
                "unsafe_output_path",
                "Output artifact path collides with protected repository resources.",
            )

    return ResolvedOutputTargets(
        interim_dir=active_interim,
        processed_dir=active_processed,
        interim_jsonl_path=validated_interim_jsonl,
        interim_meta_path=validated_interim_meta,
        processed_jsonl_path=validated_processed_jsonl,
        processed_parquet_path=validated_processed_parquet,
        summary_path=validated_summary,
    )


def ensure_parquet_dependency() -> Any:
    """Import lười `pyarrow`; báo `OptionalDependencyError` (exit 2) nếu thiếu thư viện."""
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise OptionalDependencyError(
            "missing_pyarrow",
            "Parquet export was requested (--export-parquet / output.export_parquet=true) "
            "but optional dependency 'pyarrow' is not installed.",
        ) from None
    return pa, pq


def to_processed_record(record: DeduplicatedRecord) -> ProcessedRecord:
    """Ánh xạ thuần từ `DeduplicatedRecord` (Bước 6) sang `ProcessedRecord` đúng schema."""
    if not isinstance(record, DeduplicatedRecord):
        raise TypeError("record must be a DeduplicatedRecord.")

    def _to_state_summary(state: FileVerificationState) -> FileStateSummary:
        return FileStateSummary(
            collector_status=state.collector_status,
            file_exists=state.file_exists,
            integrity_passed=state.integrity_passed,
            extraction_succeeded=state.extraction_succeeded,
        )

    return ProcessedRecord(
        record_id=record.record_id,
        local_key=record.local_key,
        duplicate_cluster_id=record.duplicate_cluster_id,
        duplicate_cluster_size=record.duplicate_cluster_size,
        duplicate_match_type=record.duplicate_match_type,
        dedup_source_variant=record.dedup_source_variant,
        exact_text_hash=record.exact_text_hash,
        title=record.title_normalized,
        existing_category=record.existing_category,
        has_original_docx=record.original_file.file_exists,
        has_edited_docx=record.edited_file.file_exists,
        has_audio=record.audio_file.file_exists,
        original_state=_to_state_summary(record.original_file),
        edited_state=_to_state_summary(record.edited_file),
        audio_state=_to_state_summary(record.audio_file),
        audio_rel_path=record.audio_file.relative_path,
        audio_bytes=record.audio_file.actual_bytes,
        original_text=record.original_basic_text,
        edited_text=record.edited_basic_text,
        char_count_original=record.char_count_original,
        word_count_original=record.word_count_original,
        char_count_edited=record.char_count_edited,
        word_count_edited=record.word_count_edited,
        word_repetition_ratio_original=record.word_repetition_ratio_original,
        word_repetition_ratio_edited=record.word_repetition_ratio_edited,
        non_vietnamese_char_ratio_original=record.non_vietnamese_char_ratio_original,
        non_vietnamese_char_ratio_edited=record.non_vietnamese_char_ratio_edited,
        has_paired_transcripts=record.has_paired_transcripts,
        pair_char_similarity=record.pair_char_similarity,
        pair_cer_proxy=record.pair_cer_proxy,
        pair_wer_proxy=record.pair_wer_proxy,
        pair_length_ratio=record.pair_length_ratio,
        quality_flags=list(record.quality_flags),
    )


def _compute_modality_summaries(
    records: Sequence[DeduplicatedRecord],
) -> dict[FileKind, ModalitySummary]:
    total = len(records)
    summaries: dict[FileKind, ModalitySummary] = {}

    for kind, attr in (
        ("original", "original_file"),
        ("edited", "edited_file"),
        ("audio", "audio_file"),
    ):
        ok_cnt = 0
        unavail_cnt = 0
        err_cnt = 0
        missing_cnt = 0
        exists_cnt = 0
        integrity_cnt = 0
        extracted_cnt = 0

        for rec in records:
            state: FileVerificationState = getattr(rec, attr)
            if state.collector_status == "ok":
                ok_cnt += 1
            elif state.collector_status == "unavailable":
                unavail_cnt += 1
            elif state.collector_status == "error":
                err_cnt += 1
            else:
                missing_cnt += 1

            if state.file_exists:
                exists_cnt += 1
            if state.integrity_passed:
                integrity_cnt += 1
            if kind != "audio" and state.extraction_succeeded is True:
                extracted_cnt += 1

        if ok_cnt + unavail_cnt + err_cnt + missing_cnt != total:
            raise ExportError(
                "modality_summary_invariant_error",
                "Modality collector counts do not sum to total_records.",
            )

        summaries[kind] = ModalitySummary(
            manifest_ok=ok_cnt,
            manifest_unavailable=unavail_cnt,
            manifest_error=err_cnt,
            manifest_missing=missing_cnt,
            file_exists_count=exists_cnt,
            integrity_passed_count=integrity_cnt,
            extraction_succeeded_count=None if kind == "audio" else extracted_cnt,
        )

    return summaries


def build_summary_report(
    dedup_result: DeduplicationResult,
    config: PreprocessingConfig,
    output_files: Sequence[OutputFileChecksum],
    *,
    run_timestamp_utc: str | None = None,
) -> SummaryReport:
    """Tạo `SummaryReport` sạch từ kết quả Bước 6 và checksum tệp đầu ra đã đóng writer."""
    if not isinstance(dedup_result, DeduplicationResult):
        raise TypeError("dedup_result must be a DeduplicationResult.")
    if not isinstance(config, PreprocessingConfig):
        raise TypeError("config must be a PreprocessingConfig.")

    total_records = len(dedup_result.records)
    dedup_summary = dedup_result.summary
    if (
        dedup_summary.singleton_clusters + dedup_summary.records_in_multi_clusters
        != total_records
    ):
        raise ExportError(
            "summary_invariant_error",
            "DedupSummary member totals do not match total_records.",
        )

    modalities = _compute_modality_summaries(dedup_result.records)
    flag_counts = dict(dedup_result.quality_diagnostics.quality_flag_counts)
    effective_trial = dedup_result.is_trial_run or config.is_trial_run

    return SummaryReport(
        run_timestamp_utc=run_timestamp_utc or utc_timestamp_iso(),
        is_trial_run=effective_trial,
        seed=config.seed,
        safe_config=config.to_safe_snapshot(),
        total_records=total_records,
        modalities=modalities,
        quality_flag_counts=flag_counts,
        deduplication=dedup_summary,
        output_files=list(output_files),
    )


def _create_unique_temp_path(target_path: Path, *, suffix: str = ".tmp") -> Path:
    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise ExportError(
            "output_dir_create_error",
            f"Failed to create directory for artifact {target_path.name!r}.",
        ) from None

    fd: int | None = None
    tmp_name: str | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target_path.stem}.",
            suffix=suffix,
            dir=str(target_path.parent),
        )
        fd_to_close = fd
        fd = None
        os.close(fd_to_close)
    except OSError:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise ExportError(
            "temp_file_create_error",
            f"Failed to create temporary file for artifact {target_path.name!r}.",
        ) from None
    return Path(tmp_name)


def _write_jsonl_to_path(
    records: Iterable[BaseModel],
    dest_path: Path,
    *,
    artifact_name: str,
) -> OutputFileChecksum:
    try:
        with dest_path.open("w", encoding="utf-8", newline="\n") as handle:
            for record in records:
                payload = record.model_dump(mode="json")
                line = json.dumps(
                    payload,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                )
                handle.write(line)
                handle.write("\n")
            handle.flush()
            _safe_fsync(handle.fileno())
    except (OSError, TypeError, ValueError):
        raise ExportError(
            "jsonl_write_error",
            f"Failed to serialize or write JSONL artifact {artifact_name!r}.",
        ) from None

    try:
        byte_count, digest = _compute_file_size_and_sha256(dest_path)
    except OSError:
        raise ExportError(
            "checksum_error",
            f"Failed to compute checksum for JSONL artifact {artifact_name!r}.",
        ) from None

    return OutputFileChecksum(
        artifact_name=artifact_name,
        format="jsonl",
        bytes=byte_count,
        sha256=digest,
    )


def _write_json_model_to_path(
    model: BaseModel,
    dest_path: Path,
    *,
    artifact_name: str,
) -> OutputFileChecksum:
    try:
        payload = model.model_dump(mode="json")
        serialized = (
            json.dumps(
                payload,
                ensure_ascii=False,
                allow_nan=False,
                indent=2,
            )
            + "\n"
        )
        with dest_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(serialized)
            handle.flush()
            _safe_fsync(handle.fileno())
    except (OSError, TypeError, ValueError):
        raise ExportError(
            "json_write_error",
            f"Failed to serialize or write JSON artifact {artifact_name!r}.",
        ) from None

    try:
        byte_count, digest = _compute_file_size_and_sha256(dest_path)
    except OSError:
        raise ExportError(
            "checksum_error",
            f"Failed to compute checksum for JSON artifact {artifact_name!r}.",
        ) from None

    return OutputFileChecksum(
        artifact_name=artifact_name,
        format="json",
        bytes=byte_count,
        sha256=digest,
    )


def _build_processed_arrow_schema(pa: Any) -> Any:
    file_state_struct = pa.struct(
        [
            pa.field("collector_status", pa.string(), nullable=False),
            pa.field("file_exists", pa.bool_(), nullable=False),
            pa.field("integrity_passed", pa.bool_(), nullable=False),
            pa.field("extraction_succeeded", pa.bool_(), nullable=True),
        ]
    )
    return pa.schema(
        [
            pa.field("schema_version", pa.string(), nullable=False),
            pa.field("record_id", pa.string(), nullable=False),
            pa.field("local_key", pa.string(), nullable=False),
            pa.field("duplicate_cluster_id", pa.string(), nullable=False),
            pa.field("duplicate_cluster_size", pa.int64(), nullable=False),
            pa.field("duplicate_match_type", pa.string(), nullable=False),
            pa.field("dedup_source_variant", pa.string(), nullable=False),
            pa.field("exact_text_hash", pa.string(), nullable=True),
            pa.field("title", pa.string(), nullable=False),
            pa.field("existing_category", pa.string(), nullable=True),
            pa.field("has_original_docx", pa.bool_(), nullable=False),
            pa.field("has_edited_docx", pa.bool_(), nullable=False),
            pa.field("has_audio", pa.bool_(), nullable=False),
            pa.field("original_state", file_state_struct, nullable=False),
            pa.field("edited_state", file_state_struct, nullable=False),
            pa.field("audio_state", file_state_struct, nullable=False),
            pa.field("audio_rel_path", pa.string(), nullable=True),
            pa.field("audio_bytes", pa.int64(), nullable=True),
            pa.field("original_text", pa.string(), nullable=True),
            pa.field("edited_text", pa.string(), nullable=True),
            pa.field("char_count_original", pa.int64(), nullable=False),
            pa.field("word_count_original", pa.int64(), nullable=False),
            pa.field("char_count_edited", pa.int64(), nullable=False),
            pa.field("word_count_edited", pa.int64(), nullable=False),
            pa.field("word_repetition_ratio_original", pa.float64(), nullable=True),
            pa.field("word_repetition_ratio_edited", pa.float64(), nullable=True),
            pa.field("non_vietnamese_char_ratio_original", pa.float64(), nullable=True),
            pa.field("non_vietnamese_char_ratio_edited", pa.float64(), nullable=True),
            pa.field("has_paired_transcripts", pa.bool_(), nullable=False),
            pa.field("pair_char_similarity", pa.float64(), nullable=True),
            pa.field("pair_cer_proxy", pa.float64(), nullable=True),
            pa.field("pair_wer_proxy", pa.float64(), nullable=True),
            pa.field("pair_length_ratio", pa.float64(), nullable=True),
            pa.field(
                "quality_flags",
                pa.list_(pa.field("item", pa.string(), nullable=False)),
                nullable=False,
            ),
        ]
    )


def _write_parquet_to_path(
    records: Iterable[BaseModel],
    dest_path: Path,
    *,
    artifact_name: str,
) -> OutputFileChecksum:
    pa, pq = ensure_parquet_dependency()
    schema = _build_processed_arrow_schema(pa)
    writer = None
    wrote_any = False

    try:
        writer = pq.ParquetWriter(str(dest_path), schema)
        batch: list[dict[str, Any]] = []
        for record in records:
            batch.append(record.model_dump(mode="json"))
            if len(batch) >= _PARQUET_BATCH_SIZE:
                table = pa.Table.from_pylist(batch, schema=schema)
                writer.write_table(table)
                wrote_any = True
                batch.clear()
        if batch or not wrote_any:
            table = pa.Table.from_pylist(batch, schema=schema)
            writer.write_table(table)
        writer.close()
        writer = None
    except OptionalDependencyError:
        raise
    except (OSError, TypeError, ValueError, RuntimeError):
        if writer is not None:
            try:
                writer.close()
            except (OSError, RuntimeError, ValueError, TypeError):
                LOGGER.debug("Failed to close ParquetWriter after write error.")
        raise ExportError(
            "parquet_write_error",
            f"Failed to serialize or write Parquet artifact {artifact_name!r}.",
        ) from None

    try:
        with dest_path.open("r+b") as handle:
            _safe_fsync(handle.fileno())
    except OSError:
        raise ExportError(
            "parquet_write_error",
            f"Failed to sync Parquet artifact {artifact_name!r}.",
        ) from None

    try:
        byte_count, digest = _compute_file_size_and_sha256(dest_path)
    except OSError:
        raise ExportError(
            "checksum_error",
            f"Failed to compute checksum for Parquet artifact {artifact_name!r}.",
        ) from None

    return OutputFileChecksum(
        artifact_name=artifact_name,
        format="parquet",
        bytes=byte_count,
        sha256=digest,
    )


def _atomic_replace_checked(tmp_path: Path, target_path: Path) -> None:
    _validate_target_file_path(target_path, target_path.parent)
    try:
        os.replace(tmp_path, target_path)
    except OSError:
        raise ExportError(
            "atomic_replace_error",
            f"Failed to publish artifact {target_path.name!r} cleanly.",
        ) from None


def write_jsonl_atomic(
    records: Iterable[BaseModel],
    output_path: Path,
) -> OutputFileChecksum:
    """Ghi danh sách bản ghi Pydantic ra JSONL theo cơ chế nguyên tử và trả về checksum."""
    target = _validate_target_file_path(Path(output_path))
    tmp_path = _create_unique_temp_path(target)
    try:
        checksum = _write_jsonl_to_path(records, tmp_path, artifact_name=target.name)
        _atomic_replace_checked(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return checksum


def write_summary_report(
    report: SummaryReport,
    output_path: Path,
) -> OutputFileChecksum:
    """Ghi nguyên tử báo cáo `SummaryReport` (không chứa dữ liệu nhạy cảm) ra JSON."""
    if not isinstance(report, SummaryReport):
        raise TypeError("report must be a SummaryReport.")
    target = _validate_target_file_path(Path(output_path))
    tmp_path = _create_unique_temp_path(target)
    try:
        checksum = _write_json_model_to_path(
            report, tmp_path, artifact_name=target.name
        )
        _atomic_replace_checked(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return checksum


def export_parquet(
    records: Iterable[BaseModel],
    output_path: Path,
) -> OutputFileChecksum:
    """Xuất bản ghi `ProcessedRecord` ra Parquet (import lười `pyarrow`, ghi nguyên tử)."""
    ensure_parquet_dependency()
    target = _validate_target_file_path(Path(output_path))
    tmp_path = _create_unique_temp_path(target)
    try:
        checksum = _write_parquet_to_path(records, tmp_path, artifact_name=target.name)
        _atomic_replace_checked(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return checksum


def _copy_regular_file_to_backup(target_path: Path) -> Path:
    """Sao chép tệp thường hiện có ra `.bak` đã đồng bộ mà vẫn giữ tên đích liên tục."""
    direct = _validate_target_file_path(
        target_path, target_path.parent, must_exist=True
    )
    backup_path = _create_unique_temp_path(direct, suffix=".bak")
    try:
        with (
            direct.open("rb") as src_handle,
            backup_path.open("wb") as bak_handle,
        ):
            while chunk := src_handle.read(DEFAULT_HASH_CHUNK_SIZE):
                bak_handle.write(chunk)
            bak_handle.flush()
            _safe_fsync(bak_handle.fileno())
    except OSError:
        try:
            backup_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ExportError(
            "backup_create_error",
            f"Failed to create backup copy for artifact {direct.name!r}.",
        ) from None
    return backup_path


class StagedOutputPublisher:
    """Điều phối khóa thư mục, tạo toàn bộ file `.tmp` và công bố/khôi phục khi lỗi."""

    def __init__(self, lock_dirs: Sequence[Path]) -> None:
        unique_dirs: list[Path] = []
        seen: set[str] = set()
        for raw_dir in lock_dirs:
            raw_path = Path(raw_dir)
            resolved = raw_path.resolve(strict=False)
            norm = os.path.normcase(str(resolved))
            if norm not in seen:
                seen.add(norm)
                unique_dirs.append(raw_path)
        unique_dirs.sort(key=lambda p: os.path.normcase(str(p.resolve(strict=False))))
        self._lock_dirs = unique_dirs
        self._lock_dir_norms = seen
        self._locks: list[tuple[Path, str]] = []
        self._staged: list[tuple[Path, Path, bool]] = []  # (tmp, target, is_summary)

    def __enter__(self) -> Self:
        self.acquire_locks()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        cleanup_exc: ExportError | None = None
        try:
            self.cleanup_staged(suppress_errors=exc is not None)
        except ExportError as err:
            cleanup_exc = err
        finally:
            self.release_locks(
                suppress_errors=(exc is not None or cleanup_exc is not None)
            )
        if cleanup_exc is not None and exc is None:
            raise cleanup_exc

    def _release_locks_quietly(self) -> None:
        self.release_locks(suppress_errors=True)

    def acquire_locks(self) -> None:
        """Khóa độc quyền các thư mục đích để ngăn hai tiến trình ghi đè chéo nhau."""
        for directory in self._lock_dirs:
            try:
                directory.mkdir(parents=True, exist_ok=True)
            except OSError:
                self._release_locks_quietly()
                raise ExportError(
                    "output_dir_create_error",
                    "Failed to create target output directory before locking.",
                ) from None

            try:
                dir_stat = os.lstat(directory)
            except OSError:
                self._release_locks_quietly()
                raise ExportError(
                    "unsafe_output_path",
                    "Failed to inspect target output directory before locking.",
                ) from None
            if (
                stat.S_ISLNK(dir_stat.st_mode)
                or _is_reparse_point(dir_stat)
                or not stat.S_ISDIR(dir_stat.st_mode)
            ):
                self._release_locks_quietly()
                raise ExportError(
                    "unsafe_output_path",
                    "Target output lock directory must be a real directory.",
                )

            lock_path = directory / LOCK_FILENAME
            token = uuid.uuid4().hex
            fd: int | None = None
            try:
                fd = os.open(
                    str(lock_path),
                    os.O_CREAT | os.O_EXCL | os.O_RDWR,
                )
            except FileExistsError:
                self._release_locks_quietly()
                raise ExportError(
                    "output_lock_conflict",
                    "Target output directory is currently locked by another preprocessing run.",
                ) from None
            except OSError:
                self._release_locks_quietly()
                raise ExportError(
                    "output_lock_error",
                    "Failed to acquire exclusive lock on target output directory.",
                ) from None

            # Chỉ ghi nhận lock vào self._locks sau khi ghi đầy đủ token; nếu ghi/sync/đóng lỗi
            # thì đóng fd và xóa chính lock vừa tạo bằng O_EXCL trước khi hoàn tác các khóa trước đó.
            try:
                token_bytes = token.encode("ascii")
                written = 0
                while written < len(token_bytes):
                    count = os.write(fd, token_bytes[written:])
                    if count <= 0:
                        raise OSError(errno.EIO, "Short write on lock file.")
                    written += count
                _safe_fsync(fd)
                fd_to_close = fd
                fd = None
                os.close(fd_to_close)
            except OSError:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                try:
                    lock_path.unlink(missing_ok=True)
                except OSError:
                    pass
                self._release_locks_quietly()
                raise ExportError(
                    "output_lock_error",
                    "Failed while writing or syncing exclusive output lock file.",
                ) from None
            self._locks.append((lock_path, token))

    def release_locks(self, *, suppress_errors: bool = False) -> None:
        """Giải phóng các lock do chính instance này tạo (không xóa lock của tiến trình khác)."""
        release_failed = False
        while self._locks:
            lock_path, token = self._locks.pop()
            try:
                st = os.lstat(lock_path)
            except FileNotFoundError:
                continue
            except OSError:
                release_failed = True
                continue
            if (
                stat.S_ISLNK(st.st_mode)
                or _is_reparse_point(st)
                or not stat.S_ISREG(st.st_mode)
            ):
                release_failed = True
                continue
            try:
                if lock_path.read_text(encoding="ascii") == token:
                    lock_path.unlink(missing_ok=True)
            except (OSError, UnicodeDecodeError):
                release_failed = True
        if release_failed and not suppress_errors:
            raise ExportError(
                "lock_release_error",
                "Failed to cleanly release one or more output directory locks.",
            )

    def cleanup_staged(self, *, suppress_errors: bool = False) -> None:
        """Dọn mọi tệp `.tmp` còn sót của chính lượt chạy hiện tại; lỗi từng tệp không chặn tệp khác."""
        cleanup_failed = False
        while self._staged:
            tmp_path, _, _ = self._staged.pop()
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                cleanup_failed = True
        if cleanup_failed and not suppress_errors:
            raise ExportError(
                "staged_cleanup_error",
                "Failed to remove one or more temporary staged files.",
            )

    def _validate_stage_target(self, target_path: Path) -> Path:
        parent_norm = os.path.normcase(str(target_path.parent.resolve(strict=False)))
        if self._lock_dir_norms and parent_norm not in self._lock_dir_norms:
            raise ExportError(
                "unlocked_output_directory",
                "Target output directory is not protected by this publisher's active locks.",
            )
        return _validate_target_file_path(target_path, target_path.parent)

    def stage_jsonl(
        self,
        records: Iterable[BaseModel],
        target_path: Path,
    ) -> OutputFileChecksum:
        direct_target = self._validate_stage_target(Path(target_path))
        tmp_path = _create_unique_temp_path(direct_target)
        self._staged.append((tmp_path, direct_target, False))
        return _write_jsonl_to_path(records, tmp_path, artifact_name=direct_target.name)

    def stage_json_model(
        self,
        model: BaseModel,
        target_path: Path,
        *,
        is_summary: bool = False,
    ) -> OutputFileChecksum:
        direct_target = self._validate_stage_target(Path(target_path))
        tmp_path = _create_unique_temp_path(direct_target)
        self._staged.append((tmp_path, direct_target, is_summary))
        return _write_json_model_to_path(
            model, tmp_path, artifact_name=direct_target.name
        )

    def stage_parquet(
        self,
        records: Iterable[BaseModel],
        target_path: Path,
    ) -> OutputFileChecksum:
        ensure_parquet_dependency()
        direct_target = self._validate_stage_target(Path(target_path))
        tmp_path = _create_unique_temp_path(direct_target)
        self._staged.append((tmp_path, direct_target, False))
        return _write_parquet_to_path(
            records, tmp_path, artifact_name=direct_target.name
        )

    def publish(
        self,
        *,
        post_publish_verify: Callable[[], Any] | None = None,
    ) -> None:
        """Công bố toàn bộ file tạm đã tạo (dữ liệu trước, `summary` sau cùng) có backup & rollback."""
        ordered = sorted(self._staged, key=lambda item: (item[2], item[1].name))
        for _, target_path, _ in ordered:
            self._validate_stage_target(target_path)

        backups: list[tuple[Path, Path]] = []
        created_new: list[Path] = []
        remaining_tmps: list[Path] = [item[0] for item in ordered]
        pending_backup: Path | None = None
        verify_exc: ExportError | None = None

        def _rollback_all() -> tuple[bool, bool]:
            data_rollback_failed = False
            cleanup_failed = False

            # Ưu tiên khôi phục dữ liệu đã công bố (tạo mới / backup) trước khi dọn tệp tạm.
            for new_target in reversed(created_new):
                try:
                    new_target.unlink(missing_ok=True)
                except OSError:
                    data_rollback_failed = True
            for orig_target, backup_path in reversed(backups):
                try:
                    if backup_path.exists():
                        os.replace(backup_path, orig_target)
                except OSError:
                    data_rollback_failed = True

            # Sau khi đã thử khôi phục mọi file dữ liệu, mới dọn pending backup và .tmp còn dư.
            if pending_backup is not None:
                try:
                    pending_backup.unlink(missing_ok=True)
                except OSError:
                    cleanup_failed = True
            for tmp_path in remaining_tmps:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    cleanup_failed = True

            self._staged.clear()
            return data_rollback_failed, cleanup_failed

        try:
            for tmp_path, target_path, _ in ordered:
                self._validate_stage_target(target_path)
                try:
                    os.lstat(target_path)
                    existed = True
                except FileNotFoundError:
                    existed = False

                if existed:
                    pending_backup = _copy_regular_file_to_backup(target_path)
                    os.replace(tmp_path, target_path)
                    backups.append((target_path, pending_backup))
                    pending_backup = None
                else:
                    os.replace(tmp_path, target_path)
                    created_new.append(target_path)
                remaining_tmps.remove(tmp_path)

            if post_publish_verify is not None:
                try:
                    post_publish_verify()
                except ExportError as exc:
                    verify_exc = exc
                    raise OSError("post_publish_verify_failed") from exc
        except (OSError, ExportError) as exc:
            if (
                verify_exc is None
                and not backups
                and not created_new
                and isinstance(exc, ExportError)
                and exc.error_code != "backup_create_error"
            ):
                _rollback_all()
                raise
            data_rollback_failed, cleanup_failed = _rollback_all()
            if data_rollback_failed:
                raise ExportError(
                    "publish_rollback_incomplete",
                    "Failed while publishing outputs; rollback could not restore all previous files "
                    "(backup files preserved on disk).",
                ) from None
            if cleanup_failed:
                LOGGER.warning(
                    "Rollback restored previous outputs, but leftover temporary/backup cleanup failed."
                )
            if verify_exc is not None:
                raise verify_exc from None
            raise ExportError(
                "publish_failed",
                "Failed while publishing staged outputs; previous outputs were restored cleanly.",
            ) from None

        cleanup_failed = False
        for _, backup_path in backups:
            try:
                backup_path.unlink(missing_ok=True)
            except OSError:
                cleanup_failed = True
        self._staged.clear()
        if cleanup_failed:
            raise ExportError(
                "post_commit_backup_cleanup_error",
                "Outputs were published and verified, but removing one or more backup files failed.",
            )


def read_interim_cache_metadata_with_checksum(
    meta_path: Path,
) -> tuple[InterimCacheMetadata, OutputFileChecksum]:
    """Đọc, kiểm định `InterimCacheMetadata` và tính checksum trên chính byte vừa parse."""
    try:
        direct_meta = _validate_target_file_path(Path(meta_path), must_exist=True)
    except ExportError as exc:
        if exc.error_code == "missing_output_artifact":
            raise ExportError(
                "cache_metadata_missing",
                "Interim cache metadata file is missing.",
            ) from None
        raise

    try:
        raw_bytes = direct_meta.read_bytes()
    except OSError:
        raise ExportError(
            "invalid_cache_metadata",
            "Interim cache metadata file is unreadable.",
        ) from None

    digest = hashlib.sha256(raw_bytes).hexdigest().lower()
    try:
        raw_text = raw_bytes.decode("utf-8")
        payload = _strict_json_loads(raw_text)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise ExportError(
            "invalid_cache_metadata",
            "Interim cache metadata is unreadable or contains invalid JSON.",
        ) from None

    if not isinstance(payload, dict):
        raise ExportError(
            "invalid_cache_metadata",
            "Interim cache metadata must be a JSON object.",
        )
    missing_keys = _REQUIRED_INTERIM_META_KEYS - set(payload.keys())
    if missing_keys:
        raise ExportError(
            "invalid_cache_metadata",
            f"Interim cache metadata is missing {len(missing_keys)} required field(s).",
        )

    try:
        model = InterimCacheMetadata.model_validate(payload)
    except ValueError:
        raise ExportError(
            "invalid_cache_metadata",
            "Interim cache metadata failed schema validation.",
        ) from None

    checksum = OutputFileChecksum(
        artifact_name=direct_meta.name,
        format="json",
        bytes=len(raw_bytes),
        sha256=digest,
    )
    return model, checksum


def read_interim_cache_metadata(meta_path: Path) -> InterimCacheMetadata:
    """Đọc và kiểm định chặt chẽ tệp metadata cache interim (không dùng default ngầm)."""
    model, _ = read_interim_cache_metadata_with_checksum(meta_path)
    return model


def read_interim_cache_jsonl(
    jsonl_path: Path,
    expected_meta: InterimCacheMetadata,
) -> tuple[list[InterimCacheRecord], OutputFileChecksum]:
    """Đọc streaming, đối chiếu SHA-256/bytes từng byte thực tế và kiểm định `InterimCacheRecord`."""
    try:
        direct_jsonl = _validate_target_file_path(Path(jsonl_path), must_exist=True)
    except ExportError as exc:
        if exc.error_code == "missing_output_artifact":
            raise ExportError(
                "cache_jsonl_missing",
                "Interim cache JSONL file is missing.",
            ) from None
        raise

    hasher = hashlib.sha256()
    total_bytes = 0
    records: list[InterimCacheRecord] = []
    seen_keys: set[str] = set()

    try:
        with direct_jsonl.open("rb") as handle:
            for line_idx, raw_line in enumerate(handle, start=1):
                total_bytes += len(raw_line)
                hasher.update(raw_line)
                stripped = raw_line.rstrip(b"\r\n")
                if not stripped:
                    raise ExportError(
                        "invalid_cache_jsonl",
                        f"Unexpected blank line in interim cache at line {line_idx}.",
                    )
                try:
                    decoded = stripped.decode("utf-8")
                    payload = _strict_json_loads(decoded)
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                    raise ExportError(
                        "invalid_cache_jsonl",
                        f"Corrupt UTF-8 or JSON in interim cache at line {line_idx}.",
                    ) from None

                if not isinstance(payload, dict):
                    raise ExportError(
                        "invalid_cache_jsonl",
                        f"Interim cache line {line_idx} must be a JSON object.",
                    )
                missing_keys = _REQUIRED_INTERIM_CACHE_RECORD_KEYS - set(payload.keys())
                if missing_keys:
                    raise ExportError(
                        "invalid_cache_jsonl",
                        f"Interim cache line {line_idx} is missing required schema fields.",
                    )
                try:
                    record = InterimCacheRecord.model_validate(payload)
                except ValueError:
                    raise ExportError(
                        "invalid_cache_jsonl",
                        f"Interim cache line {line_idx} failed schema validation.",
                    ) from None

                if record.pipeline_version != expected_meta.pipeline_version:
                    raise ExportError(
                        "cache_version_mismatch",
                        f"Interim cache line {line_idx} pipeline_version does not match cache metadata.",
                    )
                if record.local_key in seen_keys:
                    raise ExportError(
                        "duplicate_cache_record",
                        f"Duplicate local_key in interim cache at line {line_idx}.",
                    )
                seen_keys.add(record.local_key)
                records.append(record)
    except ExportError:
        raise
    except OSError:
        raise ExportError(
            "cache_read_error",
            "Failed to read interim cache JSONL file.",
        ) from None

    actual_sha256 = hasher.hexdigest().lower()
    if (
        total_bytes != expected_meta.interim_jsonl_bytes
        or actual_sha256 != expected_meta.interim_jsonl_sha256
    ):
        raise ExportError(
            "cache_checksum_mismatch",
            "Interim cache JSONL size or SHA-256 does not match cache metadata.",
        )
    if len(records) != expected_meta.record_count:
        raise ExportError(
            "cache_record_count_mismatch",
            "Interim cache record count does not match cache metadata.",
        )

    checksum = OutputFileChecksum(
        artifact_name=direct_jsonl.name,
        format="jsonl",
        bytes=total_bytes,
        sha256=actual_sha256,
    )
    return records, checksum


def _validate_summary_internal_invariants(report: SummaryReport) -> None:
    if report.schema_version != SCHEMA_VERSION:
        raise ExportError(
            "invalid_summary_report",
            "SummaryReport schema_version is incompatible.",
        )
    if report.pipeline_version != PIPELINE_VERSION:
        raise ExportError(
            "invalid_summary_report",
            "SummaryReport pipeline_version is incompatible.",
        )
    if set(report.modalities.keys()) != {"original", "edited", "audio"}:
        raise ExportError(
            "invalid_summary_report",
            "SummaryReport modalities must contain original, edited, and audio.",
        )
    for kind, mod in report.modalities.items():
        if (
            mod.manifest_ok
            + mod.manifest_unavailable
            + mod.manifest_error
            + mod.manifest_missing
            != report.total_records
        ):
            raise ExportError(
                "invalid_summary_report",
                f"Modality summary totals for {kind!r} do not equal total_records.",
            )
        if kind == "audio" and mod.extraction_succeeded_count is not None:
            raise ExportError(
                "invalid_summary_report",
                "Audio modality extraction_succeeded_count must be None.",
            )
        if kind != "audio" and mod.extraction_succeeded_count is None:
            raise ExportError(
                "invalid_summary_report",
                f"Modality {kind!r} must include extraction_succeeded_count.",
            )

    dedup = report.deduplication
    if (
        dedup.singleton_clusters + dedup.records_in_multi_clusters
        != report.total_records
    ):
        raise ExportError(
            "invalid_summary_report",
            "DedupSummary member total does not match SummaryReport.total_records.",
        )
    if sum(dedup.cluster_size_histogram.values()) != dedup.total_clusters:
        raise ExportError(
            "invalid_summary_report",
            "DedupSummary histogram cluster count does not match total_clusters.",
        )
    if (
        sum(
            int(size_str) * cnt
            for size_str, cnt in dedup.cluster_size_histogram.items()
        )
        != report.total_records
    ):
        raise ExportError(
            "invalid_summary_report",
            "DedupSummary histogram member sum does not match SummaryReport.total_records.",
        )


def _count_and_validate_jsonl_records(file_path: Path, *, artifact_name: str) -> int:
    line_count = 0
    try:
        with file_path.open("rb") as handle:
            for raw_line in handle:
                stripped = raw_line.rstrip(b"\r\n")
                if not stripped:
                    raise ExportError(
                        "invalid_output_jsonl",
                        f"Blank line detected in JSONL artifact {artifact_name!r}.",
                    )
                try:
                    parsed = _strict_json_loads(stripped.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                    raise ExportError(
                        "invalid_output_jsonl",
                        f"Invalid JSON line detected in artifact {artifact_name!r}.",
                    ) from None
                if not isinstance(parsed, dict):
                    raise ExportError(
                        "invalid_output_jsonl",
                        f"JSONL line in {artifact_name!r} must be a JSON object.",
                    )
                line_count += 1
    except ExportError:
        raise
    except OSError:
        raise ExportError(
            "output_read_error",
            f"Failed to read JSONL artifact {artifact_name!r} during verification.",
        ) from None
    return line_count


def verify_published_outputs(
    summary_path: Path,
    *,
    interim_dir: Path | None = None,
    config: PreprocessingConfig | None = None,
    repo_root: Path | str | None = None,
    expected_artifacts: Sequence[str] | None = None,
    verify_jsonl_line_counts: bool = True,
    allow_partial: bool = False,
) -> SummaryReport:
    """Kiểm định trọn bộ đầu ra đã công bố qua `SummaryReport`, metadata cache, bytes, SHA-256 và số dòng."""
    try:
        summary_file = _validate_target_file_path(Path(summary_path), must_exist=True)
    except ExportError as exc:
        if exc.error_code == "missing_output_artifact":
            raise ExportError(
                "missing_summary_report",
                "SummaryReport file is missing.",
            ) from None
        raise

    try:
        raw_text = summary_file.read_text(encoding="utf-8")
        payload = _strict_json_loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise ExportError(
            "invalid_summary_report",
            "SummaryReport is unreadable or contains invalid JSON.",
        ) from None

    if (
        not isinstance(payload, dict)
        or "output_files" not in payload
        or not isinstance(payload["output_files"], list)
    ):
        raise ExportError(
            "missing_output_files",
            "SummaryReport must explicitly include an 'output_files' list.",
        )
    if not allow_partial and len(payload["output_files"]) == 0:
        raise ExportError(
            "empty_output_files",
            "SummaryReport 'output_files' must not be empty for full-set verification.",
        )

    try:
        report = SummaryReport.model_validate(payload)
    except ValueError:
        raise ExportError(
            "invalid_summary_report",
            "SummaryReport failed strict schema validation.",
        ) from None

    _validate_summary_internal_invariants(report)

    processed_dir = summary_file.parent
    if interim_dir is None:
        if processed_dir.name == "trial":
            inferred_interim = processed_dir.parent.parent / "interim" / "trial"
        else:
            inferred_interim = processed_dir.parent / "interim"
    else:
        inferred_interim = Path(interim_dir)

    seen_aliases: set[str] = set()
    summary_alias = normalize_artifact_alias(summary_file.name)
    for entry in report.output_files:
        if is_reserved_lock_filename(entry.artifact_name):
            raise ExportError(
                "unsafe_output_path",
                "SummaryReport must not reference reserved lock files.",
            )
        alias = normalize_artifact_alias(entry.artifact_name)
        if alias in seen_aliases:
            raise ExportError(
                "duplicate_output_entry",
                "SummaryReport lists duplicate artifact names.",
            )
        if alias == summary_alias:
            raise ExportError(
                "summary_self_hash_forbidden",
                "SummaryReport must not list itself in output_files.",
            )
        seen_aliases.add(alias)

    if allow_partial:
        for entry in report.output_files:
            proc_candidate = processed_dir / entry.artifact_name
            interim_candidate = inferred_interim / entry.artifact_name
            try:
                os.lstat(proc_candidate)
                proc_exists = True
            except FileNotFoundError:
                proc_exists = False
            except OSError:
                raise ExportError(
                    "unsafe_output_path", "Failed inspecting processed candidate."
                ) from None
            try:
                os.lstat(interim_candidate)
                interim_exists = True
            except FileNotFoundError:
                interim_exists = False
            except OSError:
                raise ExportError(
                    "unsafe_output_path", "Failed inspecting interim candidate."
                ) from None

            if proc_exists and interim_exists:
                raise ExportError(
                    "ambiguous_output_artifact",
                    "Artifact name exists in both processed and interim directories.",
                )
            if proc_exists:
                target_file = _validate_target_file_path(
                    proc_candidate, processed_dir, must_exist=True
                )
            elif interim_exists:
                target_file = _validate_target_file_path(
                    interim_candidate, inferred_interim, must_exist=True
                )
            else:
                raise ExportError(
                    "missing_output_artifact",
                    f"Output artifact {entry.artifact_name!r} listed in SummaryReport is missing.",
                )
            actual_bytes, actual_sha256 = _compute_file_size_and_sha256(target_file)
            if actual_bytes != entry.bytes or actual_sha256 != entry.sha256:
                raise ExportError(
                    "output_checksum_mismatch",
                    f"Checksum or byte count mismatch for artifact {entry.artifact_name!r}.",
                )
            if verify_jsonl_line_counts and entry.format == "jsonl":
                line_count = _count_and_validate_jsonl_records(
                    target_file, artifact_name=entry.artifact_name
                )
                if line_count != report.total_records:
                    raise ExportError(
                        "output_record_count_mismatch",
                        f"JSONL line count ({line_count}) for {entry.artifact_name!r} "
                        f"does not match SummaryReport.total_records ({report.total_records}).",
                    )
        if expected_artifacts is not None:
            expected_aliases = {normalize_artifact_alias(n) for n in expected_artifacts}
            if not expected_aliases.issubset(seen_aliases):
                raise ExportError(
                    "missing_expected_artifact",
                    "SummaryReport is missing expected output artifact entries.",
                )
        return report

    # Chế độ kiểm định trọn bộ (mặc định): bắt buộc bật ít nhất một định dạng processed,
    # đối chiếu chính xác vai trò, thư mục, metadata và định dạng đã khai báo.
    if not (report.safe_config.export_jsonl or report.safe_config.export_parquet):
        raise ExportError(
            "output_set_mismatch",
            "SummaryReport must enable at least one processed output format "
            "(export_jsonl or export_parquet) for full-set verification.",
        )

    if config is not None:
        targets = resolve_output_targets(config, repo_root=repo_root)
        if normalize_artifact_alias(summary_file.name) != normalize_artifact_alias(
            targets.summary_path.name
        ) or summary_file.parent.resolve(strict=False) != targets.processed_dir.resolve(
            strict=False
        ):
            raise ExportError(
                "output_path_mismatch",
                "SummaryReport location does not match resolved configuration targets.",
            )
        if (
            inferred_interim.resolve(strict=False)
            != targets.interim_dir.resolve(strict=False)
            or report.is_trial_run != config.is_trial_run
            or report.safe_config != config.to_safe_snapshot()
        ):
            raise ExportError(
                "summary_config_mismatch",
                "SummaryReport configuration or trial mode does not match current PreprocessingConfig.",
            )
        expected_specs: dict[tuple[str, str], tuple[str, Path]] = {
            (
                normalize_artifact_alias(targets.interim_jsonl_path.name),
                "jsonl",
            ): ("interim_jsonl", targets.interim_dir),
            (
                normalize_artifact_alias(targets.interim_meta_path.name),
                "json",
            ): ("interim_meta", targets.interim_dir),
        }
        if targets.processed_jsonl_path is not None:
            expected_specs[
                (
                    normalize_artifact_alias(targets.processed_jsonl_path.name),
                    "jsonl",
                )
            ] = ("processed_jsonl", targets.processed_dir)
        if targets.processed_parquet_path is not None:
            expected_specs[
                (
                    normalize_artifact_alias(targets.processed_parquet_path.name),
                    "parquet",
                )
            ] = ("processed_parquet", targets.processed_dir)

        actual_keys = [
            (normalize_artifact_alias(e.artifact_name), e.format)
            for e in report.output_files
        ]
        if set(actual_keys) != set(expected_specs.keys()) or len(actual_keys) != len(
            expected_specs
        ):
            raise ExportError(
                "output_set_mismatch",
                "SummaryReport output_files do not match the exact expected artifacts for this configuration.",
            )
        role_entries: dict[str, tuple[OutputFileChecksum, Path]] = {}
        for entry in report.output_files:
            role, expected_dir = expected_specs[
                (normalize_artifact_alias(entry.artifact_name), entry.format)
            ]
            target_file = _validate_target_file_path(
                expected_dir / entry.artifact_name, expected_dir, must_exist=True
            )
            role_entries[role] = (entry, target_file)
    else:
        meta_entries = [
            e
            for e in report.output_files
            if e.format == "json"
            and normalize_artifact_alias(e.artifact_name).endswith(".meta.json")
        ]
        other_json_entries = [
            e
            for e in report.output_files
            if e.format == "json"
            and not normalize_artifact_alias(e.artifact_name).endswith(".meta.json")
        ]
        if len(meta_entries) != 1 or other_json_entries:
            raise ExportError(
                "output_set_mismatch",
                "SummaryReport must contain exactly one interim '.meta.json' entry and no extra JSON entries.",
            )
        meta_entry = meta_entries[0]
        meta_alias = normalize_artifact_alias(meta_entry.artifact_name)
        interim_stem_alias = meta_alias[: -len(".meta.json")]
        jsonl_entries = [e for e in report.output_files if e.format == "jsonl"]
        interim_jsonl_candidates = [
            e
            for e in jsonl_entries
            if normalize_artifact_alias(Path(e.artifact_name).stem)
            == interim_stem_alias
        ]
        processed_jsonl_candidates = [
            e
            for e in jsonl_entries
            if normalize_artifact_alias(Path(e.artifact_name).stem)
            != interim_stem_alias
        ]
        parquet_entries = [e for e in report.output_files if e.format == "parquet"]

        if len(interim_jsonl_candidates) != 1:
            raise ExportError(
                "output_set_mismatch",
                "SummaryReport must contain exactly one interim JSONL matching the cache metadata stem.",
            )
        expected_proc_jsonl_cnt = 1 if report.safe_config.export_jsonl else 0
        expected_proc_pq_cnt = 1 if report.safe_config.export_parquet else 0
        if len(processed_jsonl_candidates) != expected_proc_jsonl_cnt:
            raise ExportError(
                "output_set_mismatch",
                "SummaryReport processed JSONL entries do not match safe_config.export_jsonl.",
            )
        if len(parquet_entries) != expected_proc_pq_cnt:
            raise ExportError(
                "output_set_mismatch",
                "SummaryReport processed Parquet entries do not match safe_config.export_parquet.",
            )

        role_entries = {
            "interim_meta": (
                meta_entry,
                _validate_target_file_path(
                    inferred_interim / meta_entry.artifact_name,
                    inferred_interim,
                    must_exist=True,
                ),
            ),
            "interim_jsonl": (
                interim_jsonl_candidates[0],
                _validate_target_file_path(
                    inferred_interim / interim_jsonl_candidates[0].artifact_name,
                    inferred_interim,
                    must_exist=True,
                ),
            ),
        }
        if processed_jsonl_candidates:
            role_entries["processed_jsonl"] = (
                processed_jsonl_candidates[0],
                _validate_target_file_path(
                    processed_dir / processed_jsonl_candidates[0].artifact_name,
                    processed_dir,
                    must_exist=True,
                ),
            )
        if parquet_entries:
            role_entries["processed_parquet"] = (
                parquet_entries[0],
                _validate_target_file_path(
                    processed_dir / parquet_entries[0].artifact_name,
                    processed_dir,
                    must_exist=True,
                ),
            )

    if (
        "processed_jsonl" not in role_entries
        and "processed_parquet" not in role_entries
    ):
        raise ExportError(
            "output_set_mismatch",
            "SummaryReport must include at least one processed dataset artifact.",
        )
    if report.safe_config.export_jsonl and "processed_jsonl" not in role_entries:
        raise ExportError(
            "output_set_mismatch",
            "SummaryReport is missing required processed JSONL artifact.",
        )
    if report.safe_config.export_parquet and "processed_parquet" not in role_entries:
        raise ExportError(
            "output_set_mismatch",
            "SummaryReport is missing required processed Parquet artifact.",
        )

    if expected_artifacts is not None:
        expected_aliases = {normalize_artifact_alias(n) for n in expected_artifacts}
        if seen_aliases != expected_aliases:
            raise ExportError(
                "output_set_mismatch",
                "SummaryReport output_files do not match expected_artifacts.",
            )

    # Đối chiếu byte & SHA-256 cho tất cả tệp trong tập đầy đủ, cùng số dòng JSONL / Parquet.
    for entry, target_file in role_entries.values():
        try:
            actual_bytes, actual_sha256 = _compute_file_size_and_sha256(target_file)
        except OSError:
            raise ExportError(
                "output_read_error",
                f"Failed to read artifact {entry.artifact_name!r} for checksum verification.",
            ) from None
        if actual_bytes != entry.bytes or actual_sha256 != entry.sha256:
            raise ExportError(
                "output_checksum_mismatch",
                f"Checksum or byte count mismatch for artifact {entry.artifact_name!r}.",
            )
        if verify_jsonl_line_counts and entry.format == "jsonl":
            line_count = _count_and_validate_jsonl_records(
                target_file, artifact_name=entry.artifact_name
            )
            if line_count != report.total_records:
                raise ExportError(
                    "output_record_count_mismatch",
                    f"JSONL line count ({line_count}) for {entry.artifact_name!r} "
                    f"does not match SummaryReport.total_records ({report.total_records}).",
                )
        elif entry.format == "parquet":
            try:
                import pyarrow.parquet as pq
            except ImportError:
                pq = None
            if pq is not None:
                try:
                    num_rows = pq.read_metadata(str(target_file)).num_rows
                except (OSError, ValueError, RuntimeError):
                    raise ExportError(
                        "invalid_output_parquet",
                        f"Failed to read Parquet metadata for {entry.artifact_name!r}.",
                    ) from None
                if num_rows != report.total_records:
                    raise ExportError(
                        "output_record_count_mismatch",
                        f"Parquet row count ({num_rows}) for {entry.artifact_name!r} "
                        f"does not match SummaryReport.total_records ({report.total_records}).",
                    )

    # Đối chiếu liên kết chặt giữa InterimCacheMetadata, interim JSONL và SummaryReport.
    meta_entry, meta_file = role_entries["interim_meta"]
    interim_entry, _ = role_entries["interim_jsonl"]
    cache_meta, parsed_meta_chk = read_interim_cache_metadata_with_checksum(meta_file)
    if (
        parsed_meta_chk.bytes != meta_entry.bytes
        or parsed_meta_chk.sha256 != meta_entry.sha256
    ):
        raise ExportError(
            "output_checksum_mismatch",
            "Interim cache metadata checksum does not match SummaryReport.",
        )
    if (
        normalize_artifact_alias(cache_meta.interim_artifact_name)
        != normalize_artifact_alias(interim_entry.artifact_name)
        or cache_meta.interim_jsonl_bytes != interim_entry.bytes
        or cache_meta.interim_jsonl_sha256 != interim_entry.sha256
        or cache_meta.record_count != report.total_records
        or cache_meta.is_trial_run != report.is_trial_run
        or cache_meta.skip_sha256_used != report.safe_config.skip_sha256
        or cache_meta.limit != report.safe_config.limit
        or cache_meta.pipeline_version != report.pipeline_version
    ):
        raise ExportError(
            "metadata_summary_mismatch",
            "Interim cache metadata is inconsistent with SummaryReport or interim JSONL checksum.",
        )

    return report
