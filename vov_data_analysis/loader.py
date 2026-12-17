"""Cổng nhập dữ liệu duy nhất đã xác thực toàn vẹn từ Giai đoạn 02 (`loader.py`).

Nhiệm vụ của file này:
- Kiểm định trọn bộ đầu ra Giai đoạn 02 thông qua `verify_published_outputs()` trước khi đọc
  bất kỳ bản ghi nào (`allow_partial=False`, kiểm tra số dòng JSONL và metadata interim).
- Đối chiếu đường dẫn `config.paths.processed_records_path` và `config.paths.interim_meta_path`
  sau phân giải phải khớp chính xác với artifact được `SummaryReport` chứng thực (chặn lỗi
  *verify A nhưng read B*, kể cả khi hai tệp có nội dung giống hệt nhau).
- Đọc streaming từng byte của JSONL đã xác minh, kiểm định `ProcessedRecord.model_validate_json()`,
  `record_id == f"rec_{local_key}"`, tính duy nhất của `local_key`, `dedup_source_variant`,
  và đối chiếu lại SHA-256 trên chính những byte đã parse (chống TOCTOU).
- Đóng gói `LoadedCorpus` chỉ lưu bản ghi chuẩn bất biến (`tuple[ProcessedRecord, ...]`),
  không phơi bày bảng nền khả biến trực tiếp, và tạo bản sao cô lập hoàn toàn qua
  `.dataframe_copy()` (tách cả đối tượng khả biến lồng nhau như `quality_flags` và `*_state`).
"""

from __future__ import annotations

import hashlib
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
from pydantic import ValidationError

from vov_data_analysis.config import REPO_ROOT, AnalysisConfig
from vov_data_analysis.schemas import (
    InputFingerprints,
    _is_within_directory,
    _same_resolved_path,
)
from vov_data_preprocessing.config import normalize_artifact_alias
from vov_data_preprocessing.exporter import ExportError, verify_published_outputs
from vov_data_preprocessing.schemas import (
    ProcessedRecord,
    SummaryReport,
    make_record_id,
)

_ALLOWED_DEDUP_VARIANTS = frozenset({"original", "edited", "none"})


class InputIntegrityError(Exception):
    """Ngoại lệ đầu vào đã làm sạch (không lộ transcript, `local_key`, tiêu đề hay path cá nhân)."""

    def __init__(
        self,
        error_code: str,
        message: str,
        *,
        line_number: int | None = None,
        exit_code: int = 1,
    ) -> None:
        self.error_code = error_code
        self.message = message
        self.line_number = line_number
        self.exit_code = exit_code
        if line_number is not None:
            formatted = f"[{error_code}] line {line_number}: {message}"
        else:
            formatted = f"[{error_code}] {message}"
        super().__init__(formatted)


def _compute_file_sha256_and_bytes(file_path: Path) -> tuple[int, str]:
    hasher = hashlib.sha256()
    total_bytes = 0
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
            total_bytes += len(chunk)
    return total_bytes, hasher.hexdigest()


def _resolve_verified_artifact_targets(
    report: SummaryReport,
    *,
    summary_dir: Path,
    interim_dir: Path,
) -> tuple[Path, Path, int, str, int, str]:
    """Xác định tệp `processed_jsonl` và `interim_meta` từ `SummaryReport` đã qua kiểm định."""
    meta_entries = [
        entry
        for entry in report.output_files
        if entry.format == "json"
        and normalize_artifact_alias(entry.artifact_name).endswith(".meta.json")
    ]
    if len(meta_entries) != 1:
        raise InputIntegrityError(
            "missing_interim_meta_entry",
            "Verified SummaryReport must reference exactly one '.meta.json' interim entry.",
        )
    meta_entry = meta_entries[0]
    meta_alias = normalize_artifact_alias(meta_entry.artifact_name)
    interim_stem_alias = meta_alias[: -len(".meta.json")]

    processed_jsonl_entries = [
        entry
        for entry in report.output_files
        if entry.format == "jsonl"
        and normalize_artifact_alias(Path(entry.artifact_name).stem)
        != interim_stem_alias
    ]
    if len(processed_jsonl_entries) != 1:
        raise InputIntegrityError(
            "missing_processed_jsonl_entry",
            "Verified SummaryReport must reference exactly one processed JSONL artifact.",
        )
    processed_entry = processed_jsonl_entries[0]

    verified_processed_path = (summary_dir / processed_entry.artifact_name).resolve(
        strict=False
    )
    verified_interim_meta_path = (interim_dir / meta_entry.artifact_name).resolve(
        strict=False
    )
    return (
        verified_processed_path,
        verified_interim_meta_path,
        processed_entry.bytes,
        processed_entry.sha256,
        meta_entry.bytes,
        meta_entry.sha256,
    )


def _freeze_or_deepcopy_value(value: Any) -> Any:
    """Chuyển chuỗi/tập khả biến sang dạng an toàn và sao chép đệ quy mọi đối tượng còn lại."""
    if isinstance(value, dict):
        return {k: _freeze_or_deepcopy_value(v) for k, v in value.items()}
    if isinstance(value, (list, set)):
        return deepcopy(value)
    return deepcopy(value)


def _record_to_isolated_row(record: ProcessedRecord) -> dict[str, Any]:
    """Tạo một bản sao dòng hoàn toàn độc lập từ `ProcessedRecord` bất biến."""
    raw = record.model_dump(mode="python")
    # Chuyển `quality_flags` thành `tuple[str, ...]` bất biến để tránh đột biến danh sách giữa các module.
    raw["quality_flags"] = tuple(
        flag.value if hasattr(flag, "value") else str(flag)
        for flag in record.quality_flags
    )
    for key, val in raw.items():
        if key != "quality_flags" and isinstance(val, (dict, list, set)):
            raw[key] = _freeze_or_deepcopy_value(val)
    return raw


@dataclass(frozen=True)
class LoadedCorpus:
    """Container bất biến chứa dữ liệu Phase 02 đã kiểm định và dấu vân tay SHA-256."""

    summary_report: SummaryReport
    records: tuple[ProcessedRecord, ...]
    input_fingerprints: InputFingerprints

    def dataframe_copy(self) -> pd.DataFrame:
        """Dựng mới một `pd.DataFrame` cô lập hoàn toàn (không chia sẻ nested mutable objects)."""
        rows = [_record_to_isolated_row(record) for record in self.records]
        return pd.DataFrame(rows)


def _ensure_safe_input_path(path: Path, effective_root: Path, *, label: str) -> Path:
    resolved = path.resolve(strict=False)
    if not _is_within_directory(resolved, effective_root):
        raise InputIntegrityError(
            "input_path_escape",
            f"Configured {label} path resolves outside the repository root.",
        )
    if not path.exists() or not path.is_file():
        raise InputIntegrityError(
            "missing_input_file",
            f"Required Phase 02 {label} file does not exist.",
        )
    return resolved


def load_verified_corpus(
    config: AnalysisConfig,
    *,
    repo_root: Path | str | None = None,
    allow_trial_input: bool = False,
) -> LoadedCorpus:
    """Xác thực toàn vẹn đầu ra Phase 02 và nạp streaming `LoadedCorpus` an toàn."""
    effective_root = (
        Path(repo_root).resolve(strict=False)
        if repo_root is not None
        else REPO_ROOT.resolve(strict=False)
    )

    summary_candidate = config.resolve_repo_path(
        config.paths.processed_summary_path, repo_root=effective_root
    )
    records_candidate = config.resolve_repo_path(
        config.paths.processed_records_path, repo_root=effective_root
    )
    interim_meta_candidate = config.resolve_repo_path(
        config.paths.interim_meta_path, repo_root=effective_root
    )

    resolved_summary = _ensure_safe_input_path(
        summary_candidate, effective_root, label="processed_summary_path"
    )
    resolved_records = _ensure_safe_input_path(
        records_candidate, effective_root, label="processed_records_path"
    )
    resolved_interim_meta = _ensure_safe_input_path(
        interim_meta_candidate, effective_root, label="interim_meta_path"
    )

    # Khóa kích thước và SHA-256 của summary trước khi gọi verifier (chống TOCTOU đổi file giữa chừng).
    try:
        pre_summary_bytes, pre_summary_sha256 = _compute_file_sha256_and_bytes(
            resolved_summary
        )
    except OSError:
        raise InputIntegrityError(
            "summary_read_error",
            "Failed to compute pre-verification integrity hash for Phase 02 summary file.",
        ) from None
    if pre_summary_bytes == 0:
        raise InputIntegrityError(
            "empty_summary_file",
            "Phase 02 summary file is empty.",
        )

    try:
        report = verify_published_outputs(
            resolved_summary,
            interim_dir=resolved_interim_meta.parent,
            repo_root=effective_root,
            verify_jsonl_line_counts=True,
            allow_partial=False,
        )
    except ExportError as exc:
        raise InputIntegrityError(
            exc.error_code,
            "Phase 02 output integrity verification failed.",
        ) from None
    except (OSError, ValueError):
        raise InputIntegrityError(
            "phase02_verification_failed",
            "Failed while verifying Phase 02 published outputs.",
        ) from None

    if report.is_trial_run and not allow_trial_input:
        raise InputIntegrityError(
            "trial_input_forbidden",
            "Trial Phase 02 outputs are blocked unless allow_trial_input=True.",
        )

    (
        verified_processed_path,
        verified_interim_meta_path,
        expected_processed_bytes,
        expected_processed_sha256,
        expected_meta_bytes,
        expected_meta_sha256,
    ) = _resolve_verified_artifact_targets(
        report,
        summary_dir=resolved_summary.parent,
        interim_dir=resolved_interim_meta.parent,
    )

    # Chặn tuyệt đối tình huống kiểm định summary cho tệp A nhưng cấu hình đọc sang tệp B.
    if not _same_resolved_path(resolved_records, verified_processed_path):
        raise InputIntegrityError(
            "verified_path_mismatch",
            "Configured processed_records_path does not match the JSONL artifact verified by SummaryReport.",
        )
    if not _same_resolved_path(resolved_interim_meta, verified_interim_meta_path):
        raise InputIntegrityError(
            "verified_interim_meta_mismatch",
            "Configured interim_meta_path does not match the interim metadata verified by SummaryReport.",
        )

    try:
        meta_bytes, meta_sha256 = _compute_file_sha256_and_bytes(resolved_interim_meta)
    except OSError:
        raise InputIntegrityError(
            "metadata_read_error",
            "Failed to compute integrity hash for Phase 02 metadata files.",
        ) from None

    if meta_bytes != expected_meta_bytes or meta_sha256 != expected_meta_sha256:
        raise InputIntegrityError(
            "interim_meta_checksum_mismatch",
            "Interim metadata file checksum changed or does not match SummaryReport.",
        )

    parsed_records: list[ProcessedRecord] = []
    seen_local_keys: set[str] = set()
    stream_hasher = hashlib.sha256()
    stream_bytes = 0

    try:
        with verified_processed_path.open("rb") as handle:
            for line_number, raw_line in enumerate(handle, start=1):
                stream_hasher.update(raw_line)
                stream_bytes += len(raw_line)
                try:
                    line_text = raw_line.decode("utf-8")
                except UnicodeDecodeError:
                    raise InputIntegrityError(
                        "invalid_utf8",
                        "Processed JSONL contains invalid UTF-8 bytes.",
                        line_number=line_number,
                    ) from None
                stripped = line_text.rstrip("\r\n")
                if not stripped.strip():
                    raise InputIntegrityError(
                        "blank_jsonl_line",
                        "Processed JSONL must not contain blank lines.",
                        line_number=line_number,
                    )
                try:
                    record = ProcessedRecord.model_validate_json(stripped)
                except ValidationError:
                    raise InputIntegrityError(
                        "invalid_processed_record",
                        "Record failed ProcessedRecord schema validation.",
                        line_number=line_number,
                    ) from None

                if record.record_id != make_record_id(record.local_key):
                    raise InputIntegrityError(
                        "record_id_mismatch",
                        "Record ID does not match expected 'rec_<local_key>' format.",
                        line_number=line_number,
                    )
                if record.local_key in seen_local_keys:
                    raise InputIntegrityError(
                        "duplicate_local_key",
                        "Duplicate local_key detected in processed JSONL.",
                        line_number=line_number,
                    )
                if record.dedup_source_variant not in _ALLOWED_DEDUP_VARIANTS:
                    raise InputIntegrityError(
                        "invalid_dedup_source_variant",
                        "Invalid dedup_source_variant value.",
                        line_number=line_number,
                    )
                seen_local_keys.add(record.local_key)
                parsed_records.append(record)
    except OSError:
        raise InputIntegrityError(
            "processed_read_error",
            "Failed while reading verified processed JSONL file.",
        ) from None

    if not parsed_records:
        raise InputIntegrityError(
            "empty_processed_corpus",
            "Processed JSONL file contains zero records.",
        )
    if len(parsed_records) != report.total_records:
        raise InputIntegrityError(
            "record_count_mismatch",
            "Parsed record count does not match SummaryReport.total_records.",
        )

    stream_sha256 = stream_hasher.hexdigest()
    if (
        stream_bytes != expected_processed_bytes
        or stream_sha256 != expected_processed_sha256
    ):
        raise InputIntegrityError(
            "streamed_checksum_mismatch",
            "Processed JSONL bytes read during parsing do not match verified SummaryReport checksum.",
        )

    # Đối chiếu lại kích thước và SHA-256 của summary sau khi đọc xong để khóa đúng phiên bản báo cáo & dấu vân tay.
    try:
        post_summary_bytes, post_summary_sha256 = _compute_file_sha256_and_bytes(
            resolved_summary
        )
    except OSError:
        raise InputIntegrityError(
            "summary_read_error",
            "Failed to compute post-load integrity hash for Phase 02 summary file.",
        ) from None
    if (
        post_summary_bytes != pre_summary_bytes
        or post_summary_sha256 != pre_summary_sha256
    ):
        raise InputIntegrityError(
            "summary_modified_during_load",
            "Phase 02 summary file changed during verification and loading.",
        )

    fingerprints = InputFingerprints(
        processed_summary_sha256=post_summary_sha256,
        processed_records_sha256=stream_sha256,
        interim_meta_sha256=meta_sha256,
        phase02_schema_version=report.schema_version,
        phase02_total_records=report.total_records,
        phase02_from_interim=report.safe_config.from_interim,
        is_trial_input=report.is_trial_run,
    )

    return LoadedCorpus(
        summary_report=report,
        records=tuple(parsed_records),
        input_fingerprints=fingerprints,
    )
