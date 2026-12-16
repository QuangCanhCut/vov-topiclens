"""Điều phối toàn bộ quy trình tiền xử lý Giai đoạn 02 (Bước 7).

Nhiệm vụ của file này:
- Điều phối tuần tự từ manifest gốc (`fresh`) hoặc cache trung gian (`--from-interim`):
  Bước 2 (`load_and_verify_manifest`) -> Bước 3 (`extract_manifest_docx_records` hoặc khôi
  phục sạch từ `InterimCacheRecord`) -> Bước 4 (`normalize_extraction_result`) -> Bước 5
  (`assess_normalization_result`) -> Bước 6 (`deduplicate_quality_result`) -> Bước 7
  (ánh xạ `ProcessedRecord`, kiểm định chéo toàn tuyến, ghi tạm, tính checksum, tạo `SummaryReport`
  và công bố nguyên tử có khóa & hoàn tác khi lỗi).
- Bảo đảm chạy thử (`--limit`, `--skip-sha256`) tuyệt đối cô lập trong thư mục `trial/`, không bao
  giờ ghi đè kết quả `official`, và phát hiện mọi cache thiếu, hỏng, sai phạm vi hoặc khác nguồn.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from vov_data_preprocessing.config import PreprocessingConfig
from vov_data_preprocessing.deduplicator import (
    DeduplicationConfigError,
    DeduplicationContractError,
    DeduplicationResult,
    deduplicate_quality_result,
)
from vov_data_preprocessing.docx_extractor import (
    DocxExtractionDiagnostics,
    DocxExtractionResult,
    DocxKind,
    DocxOutcome,
    DocxSkipReason,
    ExtractedDocxRecord,
    _merge_quality_flags,
    classify_extracted_docx_text,
    extract_manifest_docx_records,
    should_extract_docx,
)
from vov_data_preprocessing.docx_extractor import (
    _update_diagnostics as _update_docx_diagnostics,
)
from vov_data_preprocessing.exporter import (
    ExportError,
    InterimCacheMetadata,
    InterimCacheRecord,
    PreprocessingError,
    StagedOutputPublisher,
    _compute_file_size_and_sha256,
    _validate_target_file_path,
    build_summary_report,
    compute_extraction_config_fingerprint,
    compute_source_verification_fingerprint,
    ensure_parquet_dependency,
    is_valid_sha256_strict,
    read_interim_cache_jsonl,
    read_interim_cache_metadata_with_checksum,
    resolve_output_targets,
    to_processed_record,
    utc_timestamp_iso,
    verify_published_outputs,
)
from vov_data_preprocessing.io_manifest import (
    ManifestIntegrityError,
    ManifestSourceError,
    ManifestVerificationResult,
    VerifiedManifestRecord,
    load_and_verify_manifest,
)
from vov_data_preprocessing.normalizer import (
    NormalizationContractError,
    NormalizationResult,
    build_interim_records,
    normalize_extraction_result,
)
from vov_data_preprocessing.quality import (
    QualityAssessmentResult,
    QualityContractError,
    assess_normalization_result,
)
from vov_data_preprocessing.schemas import (
    EXTRACTION_LOGIC_VERSION,
    INTERIM_SCHEMA_VERSION,
    PIPELINE_VERSION,
    FileVerificationState,
    OutputFileChecksum,
    ProcessedRecord,
    QualityFlag,
    SummaryReport,
)

LOGGER = logging.getLogger(__name__)

_VALID_CACHE_CORRUPT_ERROR_CODES = frozenset(
    {
        "corrupt_zip",
        "missing_docx_part",
        "invalid_docx_content_type",
        "corrupt_xml",
        "invalid_docx_structure",
        "encoding_error",
    }
)


class PipelineError(PreprocessingError):
    """Lỗi điều phối, bàn giao hoặc trạng thái nguồn không đủ điều kiện công bố."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(error_code, message, exit_code=1)


class CacheError(PreprocessingError):
    """Lỗi cache interim thiếu, hỏng, sai phiên bản hoặc không tương thích nguồn/cấu hình."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(error_code, message, exit_code=1)


class PipelineRunResult(BaseModel):
    """Kết quả có kiểu trả về cho caller/CLI sau khi công bố thành công bộ đầu ra Bước 7."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["official", "trial"]
    source_mode: Literal["fresh", "from_interim"]
    is_trial_run: bool
    is_official_eligible: bool
    total_records: int = Field(..., ge=0)
    records_with_flags_count: int = Field(default=0, ge=0)
    summary: SummaryReport
    output_files: list[OutputFileChecksum] = Field(default_factory=list)
    summary_artifact_name: str


def _copy_file_state(state: FileVerificationState) -> FileVerificationState:
    return FileVerificationState(**state.model_dump())


def _assert_aligned_identities(
    stage_name: str,
    left_records: Sequence[Any],
    right_records: Sequence[Any],
    *,
    require_line_number: bool = True,
) -> None:
    if len(left_records) != len(right_records):
        raise PipelineError(
            "pipeline_handoff_count_mismatch",
            f"Record count mismatch at {stage_name}: "
            f"{len(left_records)} != {len(right_records)}.",
        )
    for idx, (left, right) in enumerate(zip(left_records, right_records, strict=True)):
        if left.local_key != right.local_key or left.record_id != right.record_id:
            raise PipelineError(
                "pipeline_handoff_identity_mismatch",
                f"Record identity or order mismatch at {stage_name} (index {idx}).",
            )
        if require_line_number and left.line_number != right.line_number:
            raise PipelineError(
                "pipeline_handoff_line_mismatch",
                f"Record line_number mismatch at {stage_name} (index {idx}).",
            )


def _validate_manifest_for_run(
    manifest_result: ManifestVerificationResult,
    config: PreprocessingConfig,
) -> None:
    if not manifest_result.scope_succeeded:
        raise PipelineError(
            "manifest_incomplete",
            "Manifest verification is incomplete or contains line issues.",
        )
    if not is_valid_sha256_strict(manifest_result.source_manifest_sha256):
        raise PipelineError(
            "manifest_sha256_missing",
            "Valid 64-hex source_manifest_sha256 is required to publish outputs.",
        )
    if (
        manifest_result.is_trial_run != config.is_trial_run
        or manifest_result.skip_sha256_used != config.runtime.skip_sha256
    ):
        raise PipelineError(
            "manifest_mode_mismatch",
            "Manifest verification run mode does not match current PreprocessingConfig.",
        )

    if config.is_trial_run:
        if (
            manifest_result.completion_status != "trial_scope_ok"
            or manifest_result.is_official_eligible
        ):
            raise PipelineError(
                "trial_manifest_state_invalid",
                "Trial run requires manifest completion_status='trial_scope_ok' and is_official_eligible=False.",
            )
    else:
        if (
            not manifest_result.is_official_eligible
            or manifest_result.completion_status != "official_complete"
        ):
            raise PipelineError(
                "official_manifest_ineligible",
                "Official run requires full manifest coverage without trial flags or line issues.",
            )


def _build_cache_records_from_fresh(
    step3_result: DocxExtractionResult,
    step4_result: NormalizationResult,
) -> list[InterimCacheRecord]:
    interim_records = build_interim_records(step4_result)
    _assert_aligned_identities(
        "step3->interim",
        step3_result.records,
        interim_records,
        require_line_number=False,
    )
    _assert_aligned_identities(
        "step4->interim",
        step4_result.records,
        interim_records,
        require_line_number=False,
    )

    cache_records: list[InterimCacheRecord] = []
    for ext_rec, base_interim in zip(
        step3_result.records, interim_records, strict=True
    ):
        cache_records.append(
            InterimCacheRecord(
                **base_interim.model_dump(),
                line_number=ext_rec.line_number,
                existing_category_reason=ext_rec.existing_category_reason,
                original_effective_text=ext_rec.original_effective_text,
                edited_effective_text=ext_rec.edited_effective_text,
                original_outcome=ext_rec.original_outcome,
                edited_outcome=ext_rec.edited_outcome,
                original_skip_reason=ext_rec.original_skip_reason,
                edited_skip_reason=ext_rec.edited_skip_reason,
                extraction_quality_flags=list(ext_rec.quality_flags),
            )
        )
    return cache_records


def _verify_file_state_against_manifest(
    *,
    kind: DocxKind,
    manifest_rec: VerifiedManifestRecord,
    cached_state: FileVerificationState,
    manifest_state: FileVerificationState,
    cached_outcome: DocxOutcome,
    cached_skip_reason: DocxSkipReason | None,
    is_trial_run: bool,
    skip_sha256_used: bool,
    index: int,
) -> None:
    if (
        cached_state.collector_status != manifest_state.collector_status
        or cached_state.relative_path != manifest_state.relative_path
        or cached_state.manifest_bytes != manifest_state.manifest_bytes
        or cached_state.manifest_sha256 != manifest_state.manifest_sha256
        or cached_state.file_exists != manifest_state.file_exists
        or cached_state.actual_bytes != manifest_state.actual_bytes
        or cached_state.sha256_checked != manifest_state.sha256_checked
        or cached_state.integrity_passed != manifest_state.integrity_passed
    ):
        raise CacheError(
            "cache_source_state_mismatch",
            f"Cached {kind} file verification state does not match current manifest verification (index {index}). "
            "Run without --from-interim to rebuild cache.",
        )

    if cached_outcome in ("io_error", "source_changed"):
        raise CacheError(
            "cache_contains_transient_error",
            f"Interim cache contains transient {kind} error ({cached_outcome}) at index {index}; "
            "run without --from-interim to re-extract from source.",
        )

    decision = should_extract_docx(
        manifest_state,
        kind,
        record_flags=manifest_rec.quality_flags,
        is_trial_run=is_trial_run,
        skip_sha256_used=skip_sha256_used,
    )
    if not decision.eligible:
        if (
            cached_outcome != "skipped"
            or cached_skip_reason != decision.skip_reason
            or cached_state.extraction_succeeded is not None
            or cached_state.error_code != manifest_state.error_code
        ):
            raise CacheError(
                "cache_eligibility_mismatch",
                f"Cached ineligible {kind} side does not match Step 2/3 skip eligibility (index {index}).",
            )
    else:
        if cached_outcome == "skipped" or cached_skip_reason is not None:
            raise CacheError(
                "cache_eligibility_mismatch",
                f"Cached {kind} side was marked skipped despite passing Step 2 verification (index {index}).",
            )
        if cached_outcome in ("extracted", "empty", "too_short"):
            if (
                cached_state.extraction_succeeded is not True
                or cached_state.error_code != manifest_state.error_code
            ):
                raise CacheError(
                    "cache_source_state_mismatch",
                    f"Cached extracted {kind} side has inconsistent extraction status (index {index}).",
                )
        elif cached_outcome == "corrupt" and (
            cached_state.extraction_succeeded is not False
            or cached_state.error_code not in _VALID_CACHE_CORRUPT_ERROR_CODES
        ):
            raise CacheError(
                "cache_source_state_mismatch",
                f"Cached corrupt {kind} side is missing a valid DOCX parse error code (index {index}).",
            )


def _overlay_cache_extraction_state(
    manifest_state: FileVerificationState,
    cached_state: FileVerificationState,
    outcome: DocxOutcome,
) -> FileVerificationState:
    state = _copy_file_state(manifest_state)
    if outcome == "skipped":
        return state.model_copy(
            update={
                "extraction_succeeded": None,
                "error_code": manifest_state.error_code,
            }
        )
    if outcome == "corrupt":
        return state.model_copy(
            update={
                "extraction_succeeded": False,
                "error_code": cached_state.error_code,
            }
        )
    return state.model_copy(
        update={
            "extraction_succeeded": True,
            "error_code": manifest_state.error_code,
        }
    )


def _reconstruct_side_from_cache(
    *,
    kind: DocxKind,
    cached_raw_text: str | None,
    cached_effective_text: str | None,
    cached_outcome: DocxOutcome,
    cached_skip_reason: DocxSkipReason | None,
    min_char_length: int,
    index: int,
) -> tuple[DocxOutcome, DocxSkipReason | None, list[QualityFlag]]:
    if cached_outcome in ("io_error", "source_changed"):
        raise CacheError(
            "cache_contains_transient_error",
            f"Interim cache contains transient {kind} error ({cached_outcome}) at index {index}; "
            "run without --from-interim to re-extract from source.",
        )
    if cached_outcome == "skipped":
        return "skipped", cached_skip_reason, []
    if cached_outcome == "corrupt":
        flag = (
            QualityFlag.CORRUPT_ORIGINAL_DOCX
            if kind == "original"
            else QualityFlag.CORRUPT_EDITED_DOCX
        )
        return "corrupt", None, [flag]

    # Các trạng thái trích xuất thành công ("extracted", "empty", "too_short"):
    # luôn phân loại lại bằng classify_extracted_docx_text theo min_char_length hiện tại.
    assert cached_raw_text is not None
    effective_for_classify = (
        cached_effective_text if cached_effective_text is not None else cached_raw_text
    )
    new_outcome, added_flags = classify_extracted_docx_text(
        cached_raw_text,
        effective_for_classify,
        kind,
        min_char_length=min_char_length,
    )
    return new_outcome, None, added_flags


def _load_and_reconstruct_from_interim(
    *,
    config: PreprocessingConfig,
    manifest_result: ManifestVerificationResult,
    interim_jsonl_path: Path,
    interim_meta_path: Path,
    extraction_fp: str,
    source_fp: str,
) -> tuple[DocxExtractionResult, OutputFileChecksum, OutputFileChecksum]:
    try:
        safe_meta_path = _validate_target_file_path(
            interim_meta_path, interim_meta_path.parent, must_exist=True
        )
        safe_jsonl_path = _validate_target_file_path(
            interim_jsonl_path, interim_jsonl_path.parent, must_exist=True
        )
    except ExportError as exc:
        if exc.error_code == "missing_output_artifact":
            raise CacheError(
                "cache_missing",
                "Interim cache JSONL or metadata file is missing; run without --from-interim first.",
            ) from None
        raise

    try:
        cache_meta, verified_meta_checksum = read_interim_cache_metadata_with_checksum(
            safe_meta_path
        )
    except PreprocessingError as exc:
        raise CacheError(exc.error_code, str(exc)) from None

    if cache_meta.interim_schema_version != INTERIM_SCHEMA_VERSION:
        raise CacheError(
            "cache_version_mismatch",
            "Interim cache schema version is incompatible; run without --from-interim to rebuild.",
        )
    if cache_meta.pipeline_version != PIPELINE_VERSION:
        raise CacheError(
            "cache_version_mismatch",
            "Interim cache pipeline version is incompatible; run without --from-interim to rebuild.",
        )
    if cache_meta.extraction_logic_version != EXTRACTION_LOGIC_VERSION:
        raise CacheError(
            "cache_extraction_version_mismatch",
            "Interim cache extraction logic version is incompatible; run without --from-interim.",
        )
    if cache_meta.source_manifest_sha256 != manifest_result.source_manifest_sha256:
        raise CacheError(
            "cache_manifest_mismatch",
            "Interim cache source_manifest_sha256 does not match current manifest; run without --from-interim.",
        )
    if cache_meta.manifest_completion_status != manifest_result.completion_status:
        raise CacheError(
            "cache_completion_status_mismatch",
            "Interim cache completion_status does not match current run scope; run without --from-interim.",
        )
    if (
        cache_meta.is_trial_run != config.is_trial_run
        or cache_meta.is_trial_run != manifest_result.is_trial_run
        or cache_meta.skip_sha256_used != config.runtime.skip_sha256
        or cache_meta.skip_sha256_used != manifest_result.skip_sha256_used
        or cache_meta.limit != config.runtime.limit
    ):
        raise CacheError(
            "cache_scope_mismatch",
            "Interim cache run scope (trial/skip_sha256/limit) does not match current command; "
            "run without --from-interim.",
        )
    if cache_meta.interim_artifact_name != safe_jsonl_path.name:
        raise CacheError(
            "cache_artifact_name_mismatch",
            "Interim cache artifact filename does not match active configuration.",
        )
    if cache_meta.extraction_config_fingerprint != extraction_fp:
        raise CacheError(
            "cache_extraction_config_mismatch",
            "Extraction configuration (table_cell_separator or existing_category) changed; "
            "run without --from-interim to rebuild cache.",
        )
    if cache_meta.source_verification_fingerprint != source_fp:
        raise CacheError(
            "cache_source_fingerprint_mismatch",
            "Manifest records or pre-extraction file verification states changed; "
            "run without --from-interim to rebuild cache.",
        )

    try:
        cache_records, verified_jsonl_checksum = read_interim_cache_jsonl(
            safe_jsonl_path, cache_meta
        )
    except PreprocessingError as exc:
        if exc.error_code == "unsafe_output_path":
            raise
        raise CacheError(exc.error_code, str(exc)) from None

    if len(cache_records) != len(manifest_result.records):
        raise CacheError(
            "cache_record_count_mismatch",
            "Interim cache record count does not match current verified manifest scope.",
        )

    diagnostics = DocxExtractionDiagnostics(
        is_trial_run=manifest_result.is_trial_run,
        skip_sha256_used=manifest_result.skip_sha256_used,
    )
    reconstructed_records: list[ExtractedDocxRecord] = []

    for idx, (cache_rec, manifest_rec) in enumerate(
        zip(cache_records, manifest_result.records, strict=True)
    ):
        if cache_rec.pipeline_version != PIPELINE_VERSION:
            raise CacheError(
                "cache_version_mismatch",
                f"Interim cache line {idx + 1} pipeline_version is incompatible.",
            )
        if (
            cache_rec.source_manifest_sha256 != manifest_result.source_manifest_sha256
            or cache_rec.is_trial_run != manifest_result.is_trial_run
            or cache_rec.skip_sha256_used != manifest_result.skip_sha256_used
        ):
            raise CacheError(
                "cache_provenance_mismatch",
                f"Interim cache record provenance mismatch at index {idx}.",
            )
        if (
            cache_rec.line_number != manifest_rec.line_number
            or cache_rec.local_key != manifest_rec.local_key
            or cache_rec.record_id != manifest_rec.record_id
            or cache_rec.title_raw != manifest_rec.title_raw
            or cache_rec.existing_category != manifest_rec.existing_category
            or cache_rec.existing_category_reason
            != manifest_rec.existing_category_reason
        ):
            raise CacheError(
                "cache_record_identity_mismatch",
                f"Interim cache record identity or metadata mismatch at index {idx}.",
            )

        if cache_rec.audio_file != manifest_rec.audio_file:
            raise CacheError(
                "cache_audio_state_mismatch",
                f"Cached audio verification state mismatch at index {idx}.",
            )
        _verify_file_state_against_manifest(
            kind="original",
            manifest_rec=manifest_rec,
            cached_state=cache_rec.original_file,
            manifest_state=manifest_rec.original_file,
            cached_outcome=cache_rec.original_outcome,
            cached_skip_reason=cache_rec.original_skip_reason,
            is_trial_run=manifest_result.is_trial_run,
            skip_sha256_used=manifest_result.skip_sha256_used,
            index=idx,
        )
        _verify_file_state_against_manifest(
            kind="edited",
            manifest_rec=manifest_rec,
            cached_state=cache_rec.edited_file,
            manifest_state=manifest_rec.edited_file,
            cached_outcome=cache_rec.edited_outcome,
            cached_skip_reason=cache_rec.edited_skip_reason,
            is_trial_run=manifest_result.is_trial_run,
            skip_sha256_used=manifest_result.skip_sha256_used,
            index=idx,
        )

        orig_outcome, orig_skip, orig_added = _reconstruct_side_from_cache(
            kind="original",
            cached_raw_text=cache_rec.original_raw_text,
            cached_effective_text=cache_rec.original_effective_text,
            cached_outcome=cache_rec.original_outcome,
            cached_skip_reason=cache_rec.original_skip_reason,
            min_char_length=config.quality.min_char_length,
            index=idx,
        )
        edited_outcome, edited_skip, edited_added = _reconstruct_side_from_cache(
            kind="edited",
            cached_raw_text=cache_rec.edited_raw_text,
            cached_effective_text=cache_rec.edited_effective_text,
            cached_outcome=cache_rec.edited_outcome,
            cached_skip_reason=cache_rec.edited_skip_reason,
            min_char_length=config.quality.min_char_length,
            index=idx,
        )

        merged_flags = _merge_quality_flags(
            manifest_rec.quality_flags,
            orig_added,
            edited_added,
        )
        reconstructed_orig_state = _overlay_cache_extraction_state(
            manifest_rec.original_file, cache_rec.original_file, orig_outcome
        )
        reconstructed_edited_state = _overlay_cache_extraction_state(
            manifest_rec.edited_file, cache_rec.edited_file, edited_outcome
        )
        extracted = ExtractedDocxRecord(
            line_number=manifest_rec.line_number,
            local_key=manifest_rec.local_key,
            record_id=manifest_rec.record_id,
            title_raw=manifest_rec.title_raw,
            existing_category=manifest_rec.existing_category,
            existing_category_reason=manifest_rec.existing_category_reason,
            original_file=reconstructed_orig_state,
            edited_file=reconstructed_edited_state,
            audio_file=_copy_file_state(manifest_rec.audio_file),
            original_raw_text=cache_rec.original_raw_text,
            edited_raw_text=cache_rec.edited_raw_text,
            original_effective_text=cache_rec.original_effective_text,
            edited_effective_text=cache_rec.edited_effective_text,
            original_outcome=orig_outcome,
            edited_outcome=edited_outcome,
            original_skip_reason=orig_skip,
            edited_skip_reason=edited_skip,
            quality_flags=merged_flags,
        )
        _update_docx_diagnostics(diagnostics, extracted, manifest_rec.quality_flags)
        reconstructed_records.append(extracted)

    official_eligible = (
        manifest_result.is_official_eligible
        and not manifest_result.is_trial_run
        and not manifest_result.skip_sha256_used
        and diagnostics.source_modified_count == 0
    )
    step3_result = DocxExtractionResult(
        manifest_status=manifest_result.status,
        manifest_completion_status=manifest_result.completion_status,
        is_trial_run=manifest_result.is_trial_run,
        skip_sha256_used=manifest_result.skip_sha256_used,
        is_official_eligible=official_eligible,
        source_manifest_sha256=manifest_result.source_manifest_sha256,
        records=reconstructed_records,
        diagnostics=diagnostics,
    )
    return step3_result, verified_jsonl_checksum, verified_meta_checksum


def _verify_end_to_end_handoff(
    *,
    config: PreprocessingConfig,
    manifest_result: ManifestVerificationResult,
    step3_result: DocxExtractionResult,
    step4_result: NormalizationResult,
    step5_result: QualityAssessmentResult,
    step6_result: DeduplicationResult,
) -> None:
    _assert_aligned_identities(
        "step2->step3", manifest_result.records, step3_result.records
    )
    _assert_aligned_identities(
        "step3->step4", step3_result.records, step4_result.records
    )
    _assert_aligned_identities(
        "step4->step5", step4_result.records, step5_result.records
    )
    _assert_aligned_identities(
        "step5->step6", step5_result.records, step6_result.records
    )

    expected_n = len(manifest_result.records)
    expected_sha = manifest_result.source_manifest_sha256
    expected_completion = manifest_result.completion_status
    expected_official = not config.is_trial_run

    for stage_name, stage_res in (
        ("step3", step3_result),
        ("step4", step4_result),
        ("step5", step5_result),
        ("step6", step6_result),
    ):
        if stage_res.requires_reverification:
            raise PipelineError(
                "requires_reverification",
                f"Source modified during processing ({stage_name}); re-verification required.",
            )
        if stage_res.manifest_status != "ok":
            raise PipelineError(
                "upstream_manifest_incomplete",
                f"Stage {stage_name} reported incomplete manifest_status.",
            )
        if stage_res.manifest_completion_status != expected_completion:
            raise PipelineError(
                "completion_status_mismatch",
                f"Stage {stage_name} manifest_completion_status does not match Step 2.",
            )
        if stage_res.source_manifest_sha256 != expected_sha:
            raise PipelineError(
                "manifest_sha256_drift",
                f"Stage {stage_name} source_manifest_sha256 does not match Step 2.",
            )
        if (
            stage_res.is_trial_run != config.is_trial_run
            or stage_res.skip_sha256_used != config.runtime.skip_sha256
        ):
            raise PipelineError(
                "run_mode_drift",
                f"Stage {stage_name} trial/skip state does not match current config.",
            )
        if stage_res.diagnostics.total_records != expected_n:
            raise PipelineError(
                "diagnostics_count_mismatch",
                f"Stage {stage_name} diagnostics total_records ({stage_res.diagnostics.total_records}) "
                f"does not match manifest record count ({expected_n}).",
            )
        if stage_res.is_official_eligible != expected_official:
            if config.is_trial_run:
                raise PipelineError(
                    "trial_official_eligibility_violation",
                    f"Trial stage {stage_name} cannot produce is_official_eligible=True.",
                )
            raise PipelineError(
                "official_eligibility_rejected",
                f"Official run failed eligibility gate at {stage_name}.",
            )

    if step6_result.quality_diagnostics.total_records != expected_n:
        raise PipelineError(
            "diagnostics_count_mismatch",
            "Step 6 propagated quality_diagnostics total_records does not match manifest count.",
        )

    # Đối chiếu thống kê cụm thực tế từ danh sách DeduplicatedRecord với DedupSummary.
    cluster_members: dict[str, list[Any]] = defaultdict(list)
    for rec in step6_result.records:
        cluster_members[rec.duplicate_cluster_id].append(rec)

    actual_hist_counter: Counter[str] = Counter()
    singleton_actual = 0
    exact_actual = 0
    near_actual = 0
    multi_records_actual = 0
    for members in cluster_members.values():
        c_size = len(members)
        actual_hist_counter[str(c_size)] += 1
        match_types = {m.duplicate_match_type for m in members}
        sizes = {m.duplicate_cluster_size for m in members}
        if sizes != {c_size} or len(match_types) != 1:
            raise PipelineError(
                "dedup_cluster_invariant_mismatch",
                "Cluster member size or match_type disagrees with actual cluster membership.",
            )
        m_type = next(iter(match_types))
        if c_size == 1:
            if m_type != "unique":
                raise PipelineError(
                    "dedup_cluster_invariant_mismatch",
                    "Singleton cluster must have duplicate_match_type='unique'.",
                )
            singleton_actual += 1
        else:
            multi_records_actual += c_size
            if m_type == "exact":
                exact_actual += 1
            elif m_type == "near":
                near_actual += 1
            else:
                raise PipelineError(
                    "dedup_cluster_invariant_mismatch",
                    "Multi-member cluster cannot have duplicate_match_type='unique'.",
                )

    expected_hist = dict(sorted(actual_hist_counter.items(), key=lambda kv: int(kv[0])))
    dedup_summary = step6_result.summary
    if (
        dedup_summary.cluster_size_histogram != expected_hist
        or dedup_summary.total_clusters != len(cluster_members)
        or dedup_summary.singleton_clusters != singleton_actual
        or dedup_summary.exact_clusters != exact_actual
        or dedup_summary.near_clusters != near_actual
        or dedup_summary.records_in_multi_clusters != multi_records_actual
        or sum(int(k) * v for k, v in dedup_summary.cluster_size_histogram.items())
        != expected_n
    ):
        raise PipelineError(
            "dedup_histogram_mismatch",
            "Step 6 DedupSummary counts or histogram disagree with actual cluster assignments.",
        )


def _verify_processed_records_alignment(
    processed_records: Sequence[ProcessedRecord],
    manifest_records: Sequence[VerifiedManifestRecord],
) -> None:
    if len(processed_records) != len(manifest_records):
        raise PipelineError(
            "pipeline_handoff_count_mismatch",
            "Processed record count does not match verified manifest count.",
        )
    seen_keys: set[str] = set()
    seen_ids: set[str] = set()
    for idx, (proc, man) in enumerate(
        zip(processed_records, manifest_records, strict=True)
    ):
        if proc.local_key != man.local_key or proc.record_id != man.record_id:
            raise PipelineError(
                "pipeline_handoff_identity_mismatch",
                f"Processed record identity or order mismatch at index {idx}.",
            )
        if proc.local_key in seen_keys or proc.record_id in seen_ids:
            raise PipelineError(
                "pipeline_handoff_duplicate_identity",
                f"Duplicate identity detected in processed records at index {idx}.",
            )
        seen_keys.add(proc.local_key)
        seen_ids.add(proc.record_id)


def run_pipeline(
    config: PreprocessingConfig,
    *,
    repo_root: Path | str | None = None,
) -> PipelineRunResult:
    """Chạy toàn bộ pipeline Phase 02 (Bước 2–7) từ nguồn hoặc `--from-interim` và công bố nguyên tử."""
    if not isinstance(config, PreprocessingConfig):
        raise TypeError("config must be a PreprocessingConfig.")

    targets = resolve_output_targets(config, repo_root=repo_root)
    if config.output.export_parquet:
        ensure_parquet_dependency()

    try:
        manifest_result = load_and_verify_manifest(
            config,
            repo_root=repo_root,
            include_manifest_sha256=True,
            strict=False,
        )
    except ManifestSourceError as exc:
        raise PipelineError(exc.error_code, str(exc)) from None
    except ManifestIntegrityError:
        raise PipelineError(
            "manifest_integrity_error",
            "Manifest contains structural line issues or duplicate keys; aborting without publishing.",
        ) from None

    _validate_manifest_for_run(manifest_result, config)

    extraction_fp = compute_extraction_config_fingerprint(config)
    source_fp = compute_source_verification_fingerprint(manifest_result.records)
    assert manifest_result.source_manifest_sha256 is not None

    # Giữ chung khóa hai thư mục [interim_dir, processed_dir] từ trước khi đọc cache/trích xuất
    # cho tới khi hoàn tất công bố & xác minh bộ tệp để ngăn tranh chấp phiên bản cache.
    lock_dirs = [targets.interim_dir, targets.processed_dir]
    with StagedOutputPublisher(lock_dirs) as publisher:
        fresh_cache_records: list[InterimCacheRecord] | None = None
        verified_cache_checksum: OutputFileChecksum | None = None
        verified_meta_checksum: OutputFileChecksum | None = None

        if config.runtime.from_interim:
            (
                step3_result,
                verified_cache_checksum,
                verified_meta_checksum,
            ) = _load_and_reconstruct_from_interim(
                config=config,
                manifest_result=manifest_result,
                interim_jsonl_path=targets.interim_jsonl_path,
                interim_meta_path=targets.interim_meta_path,
                extraction_fp=extraction_fp,
                source_fp=source_fp,
            )
            try:
                step4_result = normalize_extraction_result(step3_result, config)
            except NormalizationContractError as exc:
                raise PipelineError("normalization_contract_error", str(exc)) from None
        else:
            try:
                step3_result = extract_manifest_docx_records(
                    manifest_result, config, repo_root=repo_root
                )
                if step3_result.requires_reverification:
                    raise PipelineError(
                        "source_modified_after_verification",
                        "Source DOCX modified after Step 2 verification; re-run from manifest.",
                    )
                step4_result = normalize_extraction_result(step3_result, config)
                fresh_cache_records = _build_cache_records_from_fresh(
                    step3_result, step4_result
                )
            except (ManifestSourceError, ManifestIntegrityError) as exc:
                raise PipelineError("upstream_manifest_error", str(exc)) from None
            except NormalizationContractError as exc:
                raise PipelineError("normalization_contract_error", str(exc)) from None

        try:
            step5_result = assess_normalization_result(step4_result, config)
            step6_result = deduplicate_quality_result(step5_result, config)
        except QualityContractError as exc:
            raise PipelineError("quality_contract_error", str(exc)) from None
        except (DeduplicationContractError, DeduplicationConfigError) as exc:
            raise PipelineError("deduplication_error", str(exc)) from None

        _verify_end_to_end_handoff(
            config=config,
            manifest_result=manifest_result,
            step3_result=step3_result,
            step4_result=step4_result,
            step5_result=step5_result,
            step6_result=step6_result,
        )

        processed_records: list[ProcessedRecord] = [
            to_processed_record(rec) for rec in step6_result.records
        ]
        _verify_processed_records_alignment(processed_records, manifest_result.records)

        output_checksums: list[OutputFileChecksum] = []

        if config.runtime.from_interim:
            assert verified_cache_checksum is not None
            assert verified_meta_checksum is not None
            output_checksums.extend([verified_cache_checksum, verified_meta_checksum])
        else:
            assert fresh_cache_records is not None
            interim_checksum = publisher.stage_jsonl(
                fresh_cache_records, targets.interim_jsonl_path
            )
            interim_meta = InterimCacheMetadata(
                interim_schema_version=INTERIM_SCHEMA_VERSION,
                pipeline_version=PIPELINE_VERSION,
                extraction_logic_version=EXTRACTION_LOGIC_VERSION,
                created_timestamp_utc=utc_timestamp_iso(),
                source_manifest_sha256=manifest_result.source_manifest_sha256,
                manifest_completion_status=manifest_result.completion_status,
                is_trial_run=config.is_trial_run,
                skip_sha256_used=config.runtime.skip_sha256,
                limit=config.runtime.limit,
                record_count=len(fresh_cache_records),
                interim_artifact_name=targets.interim_jsonl_path.name,
                interim_jsonl_bytes=interim_checksum.bytes,
                interim_jsonl_sha256=interim_checksum.sha256,
                extraction_config_fingerprint=extraction_fp,
                source_verification_fingerprint=source_fp,
            )
            meta_checksum = publisher.stage_json_model(
                interim_meta, targets.interim_meta_path, is_summary=False
            )
            output_checksums.extend([interim_checksum, meta_checksum])

        if config.output.export_jsonl:
            assert targets.processed_jsonl_path is not None
            output_checksums.append(
                publisher.stage_jsonl(processed_records, targets.processed_jsonl_path)
            )
        if config.output.export_parquet:
            assert targets.processed_parquet_path is not None
            output_checksums.append(
                publisher.stage_parquet(
                    processed_records, targets.processed_parquet_path
                )
            )

        summary_report = build_summary_report(
            step6_result,
            config,
            output_checksums,
        )
        publisher.stage_json_model(
            summary_report, targets.summary_path, is_summary=True
        )

        # Kiểm tra lại snapshot cache ngay trước commit để chặn mọi tác nhân ngoài không tôn trọng khóa.
        if config.runtime.from_interim:
            assert verified_cache_checksum is not None
            assert verified_meta_checksum is not None
            try:
                checked_jsonl = _validate_target_file_path(
                    targets.interim_jsonl_path, targets.interim_dir, must_exist=True
                )
                checked_meta = _validate_target_file_path(
                    targets.interim_meta_path, targets.interim_dir, must_exist=True
                )
                now_j_bytes, now_j_sha = _compute_file_size_and_sha256(checked_jsonl)
                now_m_bytes, now_m_sha = _compute_file_size_and_sha256(checked_meta)
            except (OSError, ExportError):
                raise CacheError(
                    "cache_changed_during_run",
                    "Interim cache files changed or became inaccessible before publishing.",
                ) from None
            if (
                now_j_bytes != verified_cache_checksum.bytes
                or now_j_sha != verified_cache_checksum.sha256
                or now_m_bytes != verified_meta_checksum.bytes
                or now_m_sha != verified_meta_checksum.sha256
            ):
                raise CacheError(
                    "cache_changed_during_run",
                    "Interim cache was modified concurrently during --from-interim execution; aborting publish.",
                )

        publisher.publish(
            post_publish_verify=lambda: verify_published_outputs(
                targets.summary_path,
                interim_dir=targets.interim_dir,
                config=config,
                repo_root=repo_root,
            )
        )

    return PipelineRunResult(
        mode="trial" if config.is_trial_run else "official",
        source_mode="from_interim" if config.runtime.from_interim else "fresh",
        is_trial_run=config.is_trial_run,
        is_official_eligible=step6_result.is_official_eligible,
        total_records=len(processed_records),
        records_with_flags_count=step6_result.quality_diagnostics.records_with_flags_count,
        summary=summary_report,
        output_files=output_checksums,
        summary_artifact_name=targets.summary_path.name,
    )


def run_preprocessing_pipeline(
    config: PreprocessingConfig,
    *,
    repo_root: Path | str | None = None,
) -> SummaryReport:
    """Chạy toàn bộ pipeline tiền xử lý Giai đoạn 02 từ manifest gốc hoặc từ cache interim."""
    return run_pipeline(config, repo_root=repo_root).summary
