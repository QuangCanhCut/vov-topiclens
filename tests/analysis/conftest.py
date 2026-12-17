"""Fixture tổng hợp dùng chung cho bộ kiểm thử Giai đoạn 03 (`vov_data_analysis`).

Toàn bộ dữ liệu kiểm thử trong tệp này sử dụng dữ liệu giả lập an toàn (synthetic),
tuyệt đối không đọc `vov_data_collector/data/`, `data/`, hoặc `configs/*.local.yaml` thật.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from vov_data_analysis.config import DEFAULT_ANALYSIS_CONFIG_PATH
from vov_data_preprocessing.exporter import (
    InterimCacheMetadata,
    InterimCacheRecord,
    StagedOutputPublisher,
    utc_timestamp_iso,
)
from vov_data_preprocessing.schemas import (
    EXTRACTION_LOGIC_VERSION,
    INTERIM_SCHEMA_VERSION,
    PIPELINE_VERSION,
    DedupSummary,
    FileVerificationState,
    ModalitySummary,
    OutputFileChecksum,
    ProcessedRecord,
    QualityFlag,
    SafeConfigSnapshot,
    SummaryReport,
)

SYNTHETIC_FIXTURES_DIR = (
    Path(__file__).resolve().parent.parent / "fixtures" / "synthetic"
)
SYNTHETIC_PROCESSED_SAMPLE_PATH = (
    SYNTHETIC_FIXTURES_DIR / "analysis_processed_sample.jsonl"
)
SAMPLE_MANIFEST_HASH = "b" * 64
SAMPLE_FINGERPRINT_HASH = "c" * 64


def try_create_dir_link(link_path: Path, target_path: Path) -> None:
    """Tạo symlink hoặc NTFS junction thật; chỉ skip nếu hệ điều hành chặn cả hai."""
    try:
        os.symlink(target_path, link_path, target_is_directory=True)
        return
    except OSError as sym_exc:
        if os.name != "nt":
            pytest.skip(f"OS does not allow directory symlink creation: {sym_exc}")
    try:
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as junc_exc:
        pytest.skip(
            f"OS restricts directory symlink and NTFS junction creation: {junc_exc}"
        )


def try_create_file_link(link_path: Path, target_path: Path) -> None:
    """Tạo file symlink thật; chỉ skip nếu hệ điều hành hạn chế quyền tạo symlink."""
    try:
        os.symlink(target_path, link_path, target_is_directory=False)
    except OSError as exc:
        pytest.skip(f"OS restricts file symlink creation: {exc}")


@pytest.fixture
def make_dir_link() -> Callable[[Path, Path], None]:
    """Fixture cung cấp helper tạo symlink/junction thư mục phục vụ test OS-dependent."""
    return try_create_dir_link


@pytest.fixture
def load_synthetic_sample() -> Callable[[], list[ProcessedRecord]]:
    """Fixture cung cấp hàm nạp mẫu `ProcessedRecord` tổng hợp."""
    return load_synthetic_processed_sample


@pytest.fixture
def publish_phase02_outputs() -> Callable[..., dict[str, Path]]:
    """Fixture xuất bộ artifact Phase 02 giả lập qua `StagedOutputPublisher` thật."""
    return publish_synthetic_phase02_outputs


@pytest.fixture
def tmp_repo(tmp_path: Path) -> Path:
    """Tạo repository giả lập sạch trong `tmp_path` để cô lập kiểm thử Phase 03."""
    repo = tmp_path / "repo"
    (repo / "configs").mkdir(parents=True)
    shutil.copy2(
        DEFAULT_ANALYSIS_CONFIG_PATH, repo / "configs" / "analysis.example.yaml"
    )
    (repo / "vov_data_collector" / "data").mkdir(parents=True)
    (repo / "data" / "interim").mkdir(parents=True)
    (repo / "data" / "processed").mkdir(parents=True)
    (repo / "schemas").mkdir()
    (repo / "artifacts" / "reports").mkdir(parents=True)
    return repo


def load_synthetic_processed_sample() -> list[ProcessedRecord]:
    """Đọc toàn bộ bản ghi tổng hợp chuẩn từ `analysis_processed_sample.jsonl`."""
    lines = SYNTHETIC_PROCESSED_SAMPLE_PATH.read_text(encoding="utf-8").splitlines()
    return [ProcessedRecord.model_validate_json(line) for line in lines if line.strip()]


def _to_file_verification_state(
    summary: Any,
    rel_path: str,
    *,
    is_audio: bool = False,
) -> FileVerificationState:
    has_bytes = 512 if summary.integrity_passed else None
    sha_val = (
        hashlib.sha256(rel_path.encode("utf-8")).hexdigest()
        if summary.file_exists and summary.collector_status == "ok"
        else None
    )
    is_corrupt = (
        summary.file_exists
        and summary.integrity_passed
        and summary.extraction_succeeded is False
    )
    error_code = (
        "synthetic_corrupt_docx"
        if is_corrupt
        else (None if summary.integrity_passed else "synthetic_file_issue")
    )
    if is_audio or not summary.file_exists:
        ext_state = None
    else:
        ext_state = summary.extraction_succeeded
    return FileVerificationState(
        collector_status=summary.collector_status,
        relative_path=rel_path if summary.file_exists else None,
        manifest_bytes=has_bytes,
        manifest_sha256=sha_val,
        file_exists=summary.file_exists,
        actual_bytes=has_bytes if summary.file_exists else None,
        sha256_checked=summary.file_exists,
        integrity_passed=summary.integrity_passed,
        extraction_succeeded=ext_state,
        error_code=error_code,
    )


def _to_interim_cache_record(
    rec: ProcessedRecord, *, line_number: int, is_trial_run: bool
) -> InterimCacheRecord:
    def _outcome(state: Any, text: str | None) -> tuple[str, str | None]:
        if not state.file_exists:
            if state.collector_status == "unavailable":
                return "skipped", "collector_status_unavailable"
            if state.collector_status == "error":
                return "skipped", "collector_status_error"
            if state.collector_status == "missing":
                return "skipped", "missing_in_manifest"
            return "skipped", "file_not_exists"
        if state.extraction_succeeded is True:
            if not text or not text.strip():
                return "empty", None
            if len(text) < 50:
                return "too_short", None
            return "extracted", None
        return "corrupt", None

    orig_outcome, orig_skip = _outcome(rec.original_state, rec.original_text)
    edit_outcome, edit_skip = _outcome(rec.edited_state, rec.edited_text)
    orig_text = (
        rec.original_text
        if orig_outcome in ("extracted", "empty", "too_short")
        else None
    )
    edit_text = (
        rec.edited_text if edit_outcome in ("extracted", "empty", "too_short") else None
    )

    return InterimCacheRecord(
        interim_schema_version=INTERIM_SCHEMA_VERSION,
        pipeline_version=PIPELINE_VERSION,
        source_manifest_sha256=SAMPLE_MANIFEST_HASH,
        is_trial_run=is_trial_run,
        skip_sha256_used=False,
        record_id=rec.record_id,
        local_key=rec.local_key,
        title_raw=rec.title,
        title_normalized=rec.title,
        existing_category=rec.existing_category,
        original_file=_to_file_verification_state(
            rec.original_state, f"original/{rec.local_key}.docx"
        ),
        edited_file=_to_file_verification_state(
            rec.edited_state, f"edited/{rec.local_key}.docx"
        ),
        audio_file=_to_file_verification_state(
            rec.audio_state, f"audio/{rec.local_key}.mp3", is_audio=True
        ),
        original_raw_text=orig_text,
        original_basic_text=orig_text,
        edited_raw_text=edit_text,
        edited_basic_text=edit_text,
        quality_flags=list(rec.quality_flags),
        line_number=line_number,
        existing_category_reason="disabled",
        original_effective_text=orig_text,
        edited_effective_text=edit_text,
        original_outcome=orig_outcome,  # type: ignore[arg-type]
        edited_outcome=edit_outcome,  # type: ignore[arg-type]
        original_skip_reason=orig_skip,  # type: ignore[arg-type]
        edited_skip_reason=edit_skip,  # type: ignore[arg-type]
        extraction_quality_flags=list(rec.quality_flags),
    )


def _compute_dedup_summary(records: Sequence[ProcessedRecord]) -> DedupSummary:
    clusters: dict[str, tuple[int, str]] = {}
    empty_count = 0
    for rec in records:
        if rec.dedup_source_variant == "none":
            empty_count += 1
        clusters[rec.duplicate_cluster_id] = (
            rec.duplicate_cluster_size,
            rec.duplicate_match_type,
        )
    singleton_clusters = sum(1 for _, mtype in clusters.values() if mtype == "unique")
    exact_clusters = sum(1 for _, mtype in clusters.values() if mtype == "exact")
    near_clusters = sum(1 for _, mtype in clusters.values() if mtype == "near")
    records_in_multi = sum(1 for rec in records if rec.duplicate_cluster_size > 1)
    histogram: dict[str, int] = {}
    for size, _ in clusters.values():
        key = str(size)
        histogram[key] = histogram.get(key, 0) + 1
    return DedupSummary(
        total_clusters=len(clusters),
        singleton_clusters=singleton_clusters,
        exact_clusters=exact_clusters,
        near_clusters=near_clusters,
        records_in_multi_clusters=records_in_multi,
        empty_or_unusable_records=empty_count,
        cluster_size_histogram=histogram,
    )


def _compute_modality_summary(
    records: Sequence[ProcessedRecord], kind: str
) -> ModalitySummary:
    summary = ModalitySummary()
    extraction_count = 0
    for rec in records:
        state = getattr(rec, f"{kind}_state")
        if state.collector_status == "ok":
            summary.manifest_ok += 1
        elif state.collector_status == "unavailable":
            summary.manifest_unavailable += 1
        elif state.collector_status == "error":
            summary.manifest_error += 1
        elif state.collector_status == "missing":
            summary.manifest_missing += 1
        if state.file_exists:
            summary.file_exists_count += 1
        if state.integrity_passed:
            summary.integrity_passed_count += 1
        if state.extraction_succeeded is True:
            extraction_count += 1
    if kind != "audio":
        summary.extraction_succeeded_count = extraction_count
    else:
        summary.extraction_succeeded_count = None
    return summary


def publish_synthetic_phase02_outputs(
    repo_root: Path,
    records: Sequence[ProcessedRecord] | None = None,
    *,
    is_trial_run: bool = False,
    from_interim: bool = True,
    interim_dir_rel: str = "data/interim",
    processed_dir_rel: str = "data/processed",
    processed_filename: str = "records_v1.jsonl",
    summary_filename: str = "preprocessing_summary.json",
    interim_filename: str = "records_interim.jsonl",
    interim_meta_filename: str = "records_interim.meta.json",
    raw_processed_lines: Sequence[str] | None = None,
) -> dict[str, Path]:
    """Xuất bộ artifact Phase 02 giả lập bằng `StagedOutputPublisher` thật cho test E2E."""
    chosen_records = (
        list(records) if records is not None else load_synthetic_processed_sample()
    )
    interim_dir = repo_root / interim_dir_rel
    processed_dir = repo_root / processed_dir_rel
    interim_dir.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)

    interim_jsonl_path = interim_dir / interim_filename
    interim_meta_path = interim_dir / interim_meta_filename
    processed_jsonl_path = processed_dir / processed_filename
    summary_path = processed_dir / summary_filename

    cache_records = [
        _to_interim_cache_record(rec, line_number=idx, is_trial_run=is_trial_run)
        for idx, rec in enumerate(chosen_records, start=1)
    ]

    with StagedOutputPublisher([interim_dir, processed_dir]) as publisher:
        interim_chk = publisher.stage_jsonl(cache_records, interim_jsonl_path)
        cache_meta = InterimCacheMetadata(
            interim_schema_version=INTERIM_SCHEMA_VERSION,
            pipeline_version=PIPELINE_VERSION,
            extraction_logic_version=EXTRACTION_LOGIC_VERSION,
            created_timestamp_utc=utc_timestamp_iso(),
            source_manifest_sha256=SAMPLE_MANIFEST_HASH,
            manifest_completion_status=(
                "trial_scope_ok" if is_trial_run else "official_complete"
            ),
            is_trial_run=is_trial_run,
            skip_sha256_used=False,
            limit=len(chosen_records) if is_trial_run else None,
            record_count=len(chosen_records),
            interim_artifact_name=interim_filename,
            interim_jsonl_bytes=interim_chk.bytes,
            interim_jsonl_sha256=interim_chk.sha256,
            extraction_config_fingerprint=SAMPLE_FINGERPRINT_HASH,
            source_verification_fingerprint=SAMPLE_FINGERPRINT_HASH,
        )
        meta_chk = publisher.stage_json_model(cache_meta, interim_meta_path)
        processed_chk = publisher.stage_jsonl(chosen_records, processed_jsonl_path)

        flag_counts: dict[QualityFlag, int] = {}
        for rec in chosen_records:
            for flag in rec.quality_flags:
                flag_counts[flag] = flag_counts.get(flag, 0) + 1

        summary = SummaryReport(
            pipeline_version=PIPELINE_VERSION,
            schema_version=chosen_records[0].schema_version
            if chosen_records
            else "1.0.0",
            run_timestamp_utc=utc_timestamp_iso(),
            is_trial_run=is_trial_run,
            seed=42,
            safe_config=SafeConfigSnapshot(
                seed=42,
                existing_category_enabled=False,
                min_char_length=50,
                high_repetition_threshold=0.35,
                high_non_vn_char_ratio_threshold=0.25,
                strip_punctuation_for_near_dedup=True,
                shingle_size=5,
                num_perm=128,
                near_dup_lsh_threshold=0.75,
                near_dup_verify_ratio=0.85,
                export_jsonl=True,
                export_parquet=False,
                skip_sha256=False,
                from_interim=from_interim,
                limit=len(chosen_records) if is_trial_run else None,
            ),
            total_records=len(chosen_records),
            modalities={
                "original": _compute_modality_summary(chosen_records, "original"),
                "edited": _compute_modality_summary(chosen_records, "edited"),
                "audio": _compute_modality_summary(chosen_records, "audio"),
            },
            quality_flag_counts=flag_counts,
            deduplication=_compute_dedup_summary(chosen_records),
            output_files=[interim_chk, meta_chk, processed_chk],
        )
        publisher.stage_json_model(summary, summary_path, is_summary=True)
        publisher.publish()

    # Tùy chọn ghi lại raw_processed_lines (dùng để tạo ca semantic sai có cập nhật lại checksum thật).
    if raw_processed_lines is not None:
        raw_bytes = ("\n".join(raw_processed_lines) + "\n").encode("utf-8")
        processed_jsonl_path.write_bytes(raw_bytes)
        new_chk = OutputFileChecksum(
            artifact_name=processed_filename,
            format="jsonl",
            bytes=len(raw_bytes),
            sha256=hashlib.sha256(raw_bytes).hexdigest(),
        )
        summary_data = json.loads(summary_path.read_text(encoding="utf-8"))
        summary_data["total_records"] = len(raw_processed_lines)
        for item in summary_data["output_files"]:
            if item["artifact_name"] == processed_filename:
                item["bytes"] = new_chk.bytes
                item["sha256"] = new_chk.sha256
        summary_path.write_text(
            json.dumps(summary_data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        meta_data = json.loads(interim_meta_path.read_text(encoding="utf-8"))
        meta_data["record_count"] = len(raw_processed_lines)
        meta_bytes = (
            json.dumps(meta_data, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        interim_meta_path.write_bytes(meta_bytes)
        summary_data["output_files"] = [
            {
                **item,
                "bytes": len(meta_bytes),
                "sha256": hashlib.sha256(meta_bytes).hexdigest(),
            }
            if item["artifact_name"] == interim_meta_filename
            else item
            for item in summary_data["output_files"]
        ]
        # Bổ sung dòng placeholder hợp lệ cho interim_jsonl để count khớp record_count nếu số dòng đổi.
        if len(raw_processed_lines) != len(chosen_records):
            padded_interim = [
                json.dumps(
                    cache_records[min(i, len(cache_records) - 1)].model_dump(
                        mode="json"
                    ),
                    ensure_ascii=False,
                )
                for i in range(len(raw_processed_lines))
            ]
            int_bytes = ("\n".join(padded_interim) + "\n").encode("utf-8")
            interim_jsonl_path.write_bytes(int_bytes)
            int_sha = hashlib.sha256(int_bytes).hexdigest()
            meta_data["interim_jsonl_bytes"] = len(int_bytes)
            meta_data["interim_jsonl_sha256"] = int_sha
            meta_bytes = (
                json.dumps(meta_data, ensure_ascii=False, indent=2) + "\n"
            ).encode("utf-8")
            interim_meta_path.write_bytes(meta_bytes)
            for item in summary_data["output_files"]:
                if item["artifact_name"] == interim_filename:
                    item["bytes"] = len(int_bytes)
                    item["sha256"] = int_sha
                elif item["artifact_name"] == interim_meta_filename:
                    item["bytes"] = len(meta_bytes)
                    item["sha256"] = hashlib.sha256(meta_bytes).hexdigest()
        summary_path.write_text(
            json.dumps(summary_data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return {
        "interim_jsonl": interim_jsonl_path,
        "interim_meta": interim_meta_path,
        "processed_jsonl": processed_jsonl_path,
        "summary_json": summary_path,
    }
