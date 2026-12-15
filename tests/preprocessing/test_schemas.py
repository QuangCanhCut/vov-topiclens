"""Kiểm thử đơn vị cho các hợp đồng dữ liệu Pydantic, an toàn JSON Schema (P0.3) và bất biến P1."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import ValidationError

import vov_data_preprocessing
from vov_data_preprocessing.schemas import (
    PIPELINE_VERSION,
    DedupSummary,
    FileStateSummary,
    FileVerificationState,
    ManifestFileEntry,
    ManifestRecord,
    ModalitySummary,
    OutputFileChecksum,
    ProcessedRecord,
    QualityFlag,
    SafeConfigSnapshot,
    SummaryReport,
    export_processed_record_json_schema,
    make_record_id,
)


def test_lazy_package_exports_preserve_public_api() -> None:
    """P2: Cơ chế lazy re-export giữ nguyên `__version__`, `__all__` và public API."""
    assert vov_data_preprocessing.__version__ == PIPELINE_VERSION
    assert vov_data_preprocessing.make_record_id is make_record_id
    assert vov_data_preprocessing.ProcessedRecord is ProcessedRecord
    assert "load_config" in dir(vov_data_preprocessing)

    with pytest.raises(AttributeError):
        _ = vov_data_preprocessing.non_existent_symbol


def test_manifest_record_and_incomplete_ok_entry_detection(
    synthetic_fixtures_dir: Path,
) -> None:
    """Kiểm tra `ManifestRecord` đọc đủ missing/unavailable và nhận diện entry `ok` thiếu metadata."""
    manifest_file = synthetic_fixtures_dir / "manifest_sample.jsonl"
    lines = manifest_file.read_text(encoding="utf-8").splitlines()
    records = [ManifestRecord.model_validate_json(line) for line in lines]

    assert len(records) == 2
    assert records[0].local_key == "0123456789abcdef01234567"
    assert records[0].files["original"].has_complete_ok_metadata is True
    assert records[0].files["original"].is_incomplete_ok_entry is False
    assert records[1].files["edited"].status == "unavailable"
    assert records[1].files["edited"].is_incomplete_ok_entry is False
    assert "audio" not in records[1].files

    # status="ok" nhưng thiếu path/bytes/sha256 vẫn parse được để Bước 2 gắn cờ, không làm rớt bản ghi.
    partial_record = ManifestRecord(
        local_key="abcdef0123456789abcdef01",
        title="Ban tin thieu metadata file",
        files={
            "original": ManifestFileEntry(
                status="ok", path="original/x.docx", bytes=None, sha256=None
            ),
            "edited": ManifestFileEntry(status="error", note="Timeout"),
        },
    )
    orig_entry = partial_record.files["original"]
    assert orig_entry.is_incomplete_ok_entry is True
    assert orig_entry.has_complete_ok_metadata is False
    assert orig_entry.missing_ok_metadata_fields == ("bytes", "sha256")


def test_make_record_id_preserves_full_local_key_and_avoids_prefix_collision(
    make_interim_record, make_processed_record
) -> None:
    """`record_id` giữ nguyên toàn bộ `local_key` nên 2 khóa chung 12 ký tự đầu không bao giờ đụng nhau."""
    key_a = "0123456789ab000000000001"
    key_b = "0123456789ab000000000002"
    assert make_record_id(key_a) == f"rec_{key_a}"
    assert make_record_id(key_b) == f"rec_{key_b}"
    assert make_record_id(key_a) != make_record_id(key_b)

    with pytest.raises(ValueError, match="non-empty"):
        make_record_id("")

    with pytest.raises(ValueError, match="without whitespace"):
        make_record_id("abc def")

    with pytest.raises(ValidationError, match="record_id must equal"):
        make_interim_record(local_key=key_a, record_id="rec_0123456789ab")

    with pytest.raises(ValidationError, match="record_id must equal"):
        make_processed_record(local_key=key_a, record_id="rec_0001")


def test_file_verification_state_and_summary_invariants() -> None:
    """P1.1: Cấm file không tồn tại nhưng đạt toàn vẹn hoặc trích xuất thành công; cho phép file hỏng."""
    # File tồn tại nhưng hỏng hoặc không đạt kiểm định SHA-256 phải hợp lệ
    corrupt_state = FileVerificationState(
        collector_status="ok",
        relative_path="original/key1.docx",
        file_exists=True,
        sha256_checked=True,
        integrity_passed=False,
        extraction_succeeded=False,
        error_code="BadZipFile",
    )
    assert corrupt_state.file_exists is True
    assert corrupt_state.extraction_succeeded is False

    # file_exists=False nhưng integrity_passed=True -> từ chối
    with pytest.raises(ValidationError, match="integrity_passed cannot be True"):
        FileVerificationState(
            file_exists=False, sha256_checked=True, integrity_passed=True
        )
    with pytest.raises(ValidationError, match="integrity_passed cannot be True"):
        FileStateSummary(
            collector_status="missing", file_exists=False, integrity_passed=True
        )

    # file_exists=False nhưng extraction_succeeded=True -> từ chối
    with pytest.raises(ValidationError, match="extraction_succeeded cannot be True"):
        FileVerificationState(file_exists=False, extraction_succeeded=True)
    with pytest.raises(ValidationError, match="extraction_succeeded cannot be True"):
        FileStateSummary(
            collector_status="missing",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=True,
        )

    # file_exists=False nhưng sha256_checked=True -> từ chối
    with pytest.raises(ValidationError, match="sha256_checked cannot be True"):
        FileVerificationState(file_exists=False, sha256_checked=True)

    # Bỏ qua SHA-256 (sha256_checked=False) nhưng integrity_passed=True -> từ chối
    with pytest.raises(ValidationError, match="sha256_checked is False"):
        FileVerificationState(
            file_exists=True, sha256_checked=False, integrity_passed=True
        )


def test_interim_record_invariants_and_skip_sha256_rules(
    make_file_verification_state, make_interim_record
) -> None:
    """P1.3: Kiểm tra raw/basic text, cấm `visible_cells`, audio `extraction_succeeded=None` và `skip_sha256`."""
    record = make_interim_record(
        original_raw_text="Dong   1\r\nDong 2",
        original_basic_text="Dong 1\nDong 2",
    )
    assert record.original_raw_text != record.original_basic_text
    assert record.original_file.relative_path == f"original/{record.local_key}.docx"
    assert record.audio_file.extraction_succeeded is None

    # Chế độ bỏ qua SHA-256 hợp lệ (bắt buộc is_trial_run=True và các file không đánh dấu đã kiểm tra SHA-256)
    trial_skip_record = make_interim_record(
        is_trial_run=True,
        skip_sha256_used=True,
        original_file=make_file_verification_state(
            sha256_checked=False, integrity_passed=False
        ),
        edited_file=make_file_verification_state(
            relative_path="edited/0123456789abcdef01234567.docx",
            sha256_checked=False,
            integrity_passed=False,
        ),
        audio_file=make_file_verification_state(
            relative_path="audio/0123456789abcdef01234567.mp3",
            sha256_checked=False,
            integrity_passed=False,
            extraction_succeeded=None,
        ),
    )
    assert trial_skip_record.skip_sha256_used is True

    # skip_sha256_used=True nhưng is_trial_run=False -> từ chối
    with pytest.raises(ValidationError, match="is_trial_run must be True"):
        make_interim_record(
            is_trial_run=False,
            skip_sha256_used=True,
            original_file=make_file_verification_state(
                sha256_checked=False, integrity_passed=False
            ),
            edited_file=make_file_verification_state(
                sha256_checked=False, integrity_passed=False
            ),
            audio_file=make_file_verification_state(
                sha256_checked=False,
                integrity_passed=False,
                extraction_succeeded=None,
            ),
        )

    # skip_sha256_used=True nhưng file lại ghi nhận integrity_passed=True -> từ chối
    with pytest.raises(ValidationError, match="when skip_sha256_used is True"):
        make_interim_record(is_trial_run=True, skip_sha256_used=True)

    # audio_file.extraction_succeeded != None -> từ chối
    with pytest.raises(ValidationError, match="audio_file.extraction_succeeded"):
        make_interim_record(
            audio_file=make_file_verification_state(extraction_succeeded=True)
        )

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        make_interim_record(visible_cells=["col1", "col2"])


def test_processed_record_six_consistent_cases_and_negative_invariants(
    make_processed_record,
) -> None:
    """P1.2: Kiểm tra đủ 6 kịch bản hợp lệ nhất quán và các negative test đúng nguyên nhân lỗi."""
    # 1. Thiếu cả hai tệp DOCX và thiếu audio
    missing_both = make_processed_record(
        dedup_source_variant="none",
        exact_text_hash=None,
        duplicate_cluster_id="dup_0010",
        duplicate_cluster_size=1,
        duplicate_match_type="unique",
        has_original_docx=False,
        has_edited_docx=False,
        has_audio=False,
        original_state=FileStateSummary(
            collector_status="missing",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=None,
        ),
        edited_state=FileStateSummary(
            collector_status="unavailable",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=None,
        ),
        audio_state=FileStateSummary(
            collector_status="missing",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=None,
        ),
        audio_rel_path=None,
        audio_bytes=None,
        original_text=None,
        edited_text=None,
        word_repetition_ratio_original=None,
        word_repetition_ratio_edited=None,
        non_vietnamese_char_ratio_original=None,
        non_vietnamese_char_ratio_edited=None,
        has_paired_transcripts=False,
        pair_char_similarity=None,
        pair_cer_proxy=None,
        pair_wer_proxy=None,
        pair_length_ratio=None,
        quality_flags=[
            QualityFlag.MISSING_ORIGINAL,
            QualityFlag.UNAVAILABLE_EDITED,
            QualityFlag.MISSING_AUDIO,
        ],
    )
    assert missing_both.char_count_original == 0
    assert missing_both.dedup_source_variant == "none"

    # 2. Tệp tồn tại trên đĩa nhưng văn bản trích xuất rỗng
    empty_text_rec = make_processed_record(
        dedup_source_variant="none",
        exact_text_hash=None,
        original_text="",
        edited_text=None,
        has_edited_docx=False,
        edited_state=FileStateSummary(
            collector_status="unavailable",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=None,
        ),
        word_repetition_ratio_original=None,
        word_repetition_ratio_edited=None,
        non_vietnamese_char_ratio_original=None,
        non_vietnamese_char_ratio_edited=None,
        has_paired_transcripts=False,
        pair_char_similarity=None,
        pair_cer_proxy=None,
        pair_wer_proxy=None,
        pair_length_ratio=None,
        quality_flags=[QualityFlag.EMPTY_ORIGINAL, QualityFlag.UNAVAILABLE_EDITED],
    )
    assert empty_text_rec.original_state.file_exists is True

    # 3. Tệp DOCX tồn tại nhưng giải nén/extraction thất bại (file hỏng)
    corrupt_docx_rec = make_processed_record(
        dedup_source_variant="none",
        exact_text_hash=None,
        original_state=FileStateSummary(
            collector_status="ok",
            file_exists=True,
            integrity_passed=False,
            extraction_succeeded=False,
        ),
        edited_state=FileStateSummary(
            collector_status="ok",
            file_exists=True,
            integrity_passed=False,
            extraction_succeeded=False,
        ),
        original_text=None,
        edited_text=None,
        word_repetition_ratio_original=None,
        word_repetition_ratio_edited=None,
        non_vietnamese_char_ratio_original=None,
        non_vietnamese_char_ratio_edited=None,
        has_paired_transcripts=False,
        pair_char_similarity=None,
        pair_cer_proxy=None,
        pair_wer_proxy=None,
        pair_length_ratio=None,
        quality_flags=[
            QualityFlag.CORRUPT_ORIGINAL_DOCX,
            QualityFlag.CORRUPT_EDITED_DOCX,
        ],
    )
    assert corrupt_docx_rec.original_state.extraction_succeeded is False

    # 4. Chỉ có bản original
    only_original = make_processed_record(
        dedup_source_variant="original",
        has_edited_docx=False,
        edited_state=FileStateSummary(
            collector_status="unavailable",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=None,
        ),
        edited_text=None,
        word_repetition_ratio_edited=None,
        non_vietnamese_char_ratio_edited=None,
        has_paired_transcripts=False,
        pair_char_similarity=None,
        pair_cer_proxy=None,
        pair_wer_proxy=None,
        pair_length_ratio=None,
        quality_flags=[QualityFlag.UNAVAILABLE_EDITED],
    )
    assert only_original.char_count_original == 65
    assert only_original.word_count_original == 14

    # 5. Chỉ có bản edited (fallback dedup sang edited)
    only_edited = make_processed_record(
        dedup_source_variant="edited",
        has_original_docx=False,
        original_state=FileStateSummary(
            collector_status="error",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=None,
        ),
        original_text=None,
        word_repetition_ratio_original=None,
        non_vietnamese_char_ratio_original=None,
        has_paired_transcripts=False,
        pair_char_similarity=None,
        pair_cer_proxy=None,
        pair_wer_proxy=None,
        pair_length_ratio=None,
        quality_flags=[QualityFlag.ERROR_ORIGINAL],
    )
    assert only_edited.char_count_edited == 65
    assert only_edited.word_count_edited == 14

    # 6. Có đủ cả hai bản transcript (CER/WER proxy được phép > 1.0)
    paired = make_processed_record(pair_cer_proxy=1.45, pair_wer_proxy=1.25)
    assert paired.has_paired_transcripts is True
    assert paired.pair_cer_proxy == 1.45
    assert paired.char_count_original == 65
    assert paired.word_count_original == 14

    # Negative tests — mỗi bài test khớp đúng thông báo lỗi nguyên nhân
    with pytest.raises(
        ValidationError, match="has_original_docx must match original_state.file_exists"
    ):
        make_processed_record(has_original_docx=False)

    with pytest.raises(
        ValidationError, match="has_edited_docx must match edited_state.file_exists"
    ):
        make_processed_record(has_edited_docx=False)

    with pytest.raises(
        ValidationError, match="has_audio must match audio_state.file_exists"
    ):
        make_processed_record(has_audio=False)

    with pytest.raises(ValidationError, match="audio_state.extraction_succeeded"):
        make_processed_record(
            audio_state=FileStateSummary(
                collector_status="ok",
                file_exists=True,
                integrity_passed=True,
                extraction_succeeded=True,
            )
        )

    with pytest.raises(
        ValidationError,
        match="Both original_text and edited_text must be non-empty",
    ):
        make_processed_record(has_paired_transcripts=True, edited_text="   ")

    with pytest.raises(
        ValidationError, match="original_text must be present and non-empty"
    ):
        make_processed_record(
            dedup_source_variant="original",
            original_text="   ",
            has_paired_transcripts=False,
            pair_char_similarity=None,
            pair_cer_proxy=None,
            pair_wer_proxy=None,
            pair_length_ratio=None,
        )

    with pytest.raises(
        ValidationError, match="edited_text must be present and non-empty"
    ):
        make_processed_record(
            dedup_source_variant="edited",
            edited_text=None,
            has_edited_docx=False,
            edited_state=FileStateSummary(
                collector_status="missing", file_exists=False, integrity_passed=False
            ),
            has_paired_transcripts=False,
            pair_char_similarity=None,
            pair_cer_proxy=None,
            pair_wer_proxy=None,
            pair_length_ratio=None,
        )

    with pytest.raises(ValidationError, match="exact_text_hash must be None"):
        make_processed_record(
            dedup_source_variant="none",
            exact_text_hash="a" * 64,
            duplicate_cluster_size=1,
            duplicate_match_type="unique",
        )

    with pytest.raises(ValidationError, match="isolated singletons"):
        make_processed_record(
            dedup_source_variant="none",
            exact_text_hash=None,
            duplicate_cluster_size=2,
            duplicate_match_type="exact",
        )

    with pytest.raises(ValidationError, match="All pair_\\* metrics must be None"):
        make_processed_record(
            has_paired_transcripts=False,
            pair_char_similarity=0.5,
            pair_cer_proxy=None,
            pair_wer_proxy=None,
            pair_length_ratio=None,
        )

    with pytest.raises(ValidationError, match="pair_char_similarity"):
        make_processed_record(pair_char_similarity=1.2)

    with pytest.raises(ValidationError, match="Path must be relative"):
        make_processed_record(audio_rel_path="C:/absolute/audio.mp3")

    with pytest.raises(ValidationError, match="duplicate entries"):
        make_processed_record(
            quality_flags=[QualityFlag.MISSING_AUDIO, QualityFlag.MISSING_AUDIO],
        )


def test_summary_report_strict_validation() -> None:
    """P1.5: Kiểm tra `SummaryReport` siết chặt cờ hợp lệ, số không âm, histogram và cấm dữ liệu nhạy cảm."""
    base_kwargs = {
        "run_timestamp_utc": "2026-12-16T00:00:00Z",
        "is_trial_run": True,
        "seed": 42,
        "safe_config": SafeConfigSnapshot(
            seed=42,
            existing_category_enabled=False,
            min_char_length=50,
            high_repetition_threshold=0.30,
            high_non_vn_char_ratio_threshold=0.15,
            strip_punctuation_for_near_dedup=True,
            shingle_size=5,
            num_perm=128,
            near_dup_lsh_threshold=0.75,
            near_dup_verify_ratio=0.85,
            export_jsonl=True,
            export_parquet=False,
            skip_sha256=False,
            from_interim=False,
            limit=3,
        ),
        "total_records": 2,
        "modalities": {
            "original": ModalitySummary(
                manifest_ok=2,
                file_exists_count=2,
                integrity_passed_count=2,
                extraction_succeeded_count=2,
            ),
            "edited": ModalitySummary(
                manifest_ok=1,
                manifest_unavailable=1,
                file_exists_count=1,
                integrity_passed_count=1,
                extraction_succeeded_count=1,
            ),
            "audio": ModalitySummary(
                manifest_ok=1,
                manifest_missing=1,
                file_exists_count=1,
                integrity_passed_count=1,
                extraction_succeeded_count=None,
            ),
        },
        "quality_flag_counts": {
            QualityFlag.UNAVAILABLE_EDITED: 1,
            QualityFlag.MISSING_AUDIO: 1,
        },
        "deduplication": DedupSummary(
            total_clusters=2,
            singleton_clusters=2,
            exact_clusters=0,
            near_clusters=0,
            records_in_multi_clusters=0,
            empty_or_unusable_records=0,
            cluster_size_histogram={"1": 2},
        ),
        "output_files": [
            OutputFileChecksum(
                artifact_name="records_v1.jsonl",
                format="jsonl",
                bytes=512,
                sha256="f" * 64,
            )
        ],
    }

    report = SummaryReport(**base_kwargs)
    assert report.total_records == 2

    with pytest.raises(ValidationError):
        SummaryReport(**{**base_kwargs, "quality_flag_counts": {"invalid_flag": 1}})

    with pytest.raises(ValidationError, match="non-negative"):
        SummaryReport(
            **{
                **base_kwargs,
                "quality_flag_counts": {QualityFlag.MISSING_AUDIO: -1},
            }
        )

    with pytest.raises(ValidationError, match="positive integer strings"):
        DedupSummary(
            total_clusters=1,
            singleton_clusters=1,
            exact_clusters=0,
            near_clusters=0,
            records_in_multi_clusters=0,
            empty_or_unusable_records=0,
            cluster_size_histogram={"0": 1},
        )

    with pytest.raises(ValidationError, match="must equal total_clusters"):
        DedupSummary(
            total_clusters=5,
            singleton_clusters=1,
            exact_clusters=1,
            near_clusters=0,
            records_in_multi_clusters=2,
            empty_or_unusable_records=0,
            cluster_size_histogram={"1": 1, "2": 1},
        )

    with pytest.raises(ValidationError, match="plain filename"):
        OutputFileChecksum(
            artifact_name="../data/records_v1.jsonl",
            format="jsonl",
            bytes=10,
            sha256="f" * 64,
        )

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        SummaryReport(**{**base_kwargs, "visible_cells": ["secret"]})


def test_p0_json_schema_export_security_and_atomic_write(
    tmp_repo: Path, make_dir_link
) -> None:
    """P0.3: Chỉ cho phép ghi nguyên tử JSON Schema trong `schemas/`, chặn collector/data/symlink."""
    # output_path=None chỉ trả về dict, không ghi tệp
    in_memory = export_processed_record_json_schema(output_path=None)
    assert in_memory["$schema"] == "https://json-schema.org/draft/2020-12/schema"

    # Ghi hợp lệ vào tmp_repo/schemas/preprocessed_record.schema.json
    target = tmp_repo / "schemas" / "preprocessed_record.schema.json"
    export_processed_record_json_schema(target, repo_root=tmp_repo)
    assert target.is_file()
    leftover_tmps = list((tmp_repo / "schemas").glob("*.tmp"))
    assert leftover_tmps == []

    # Ghi đè nhiều lần vẫn an toàn, không để lại file tạm
    export_processed_record_json_schema(
        Path("schemas/sub/custom.schema.json"), repo_root=tmp_repo
    )
    assert (tmp_repo / "schemas" / "sub" / "custom.schema.json").is_file()

    # Chặn ghi vào vov_data_collector/data, data/processed, ngoài schemas/, UNC và đuôi không phải .json
    for unsafe_target in (
        tmp_repo / "vov_data_collector" / "data" / "manifest.jsonl",
        tmp_repo / "data" / "processed" / "schema.json",
        tmp_repo / "schemas_other" / "schema.json",
        tmp_repo / "schemas",
        tmp_repo / "schemas" / "schema.txt",
        Path("../outside.json"),
        Path("\\\\server\\share\\schema.json"),
    ):
        with pytest.raises(ValueError):
            export_processed_record_json_schema(unsafe_target, repo_root=tmp_repo)

    # Chặn symlink / NTFS junction bên trong schemas/ dẫn ra collector hoặc ngoài repo
    escape_link = tmp_repo / "schemas" / "escape_dir"
    make_dir_link(escape_link, tmp_repo / "vov_data_collector" / "data")
    with pytest.raises(ValueError, match="collector or data"):
        export_processed_record_json_schema(
            escape_link / "evil.json", repo_root=tmp_repo
        )


def test_generated_json_schema_draft_sync_and_validation_boundaries(
    make_processed_record,
) -> None:
    """Kiểm tra JSON Schema Draft 2020-12, đồng bộ với file tracked và giới hạn của JSON Schema."""
    schema_path = Path("schemas/preprocessed_record.schema.json")
    assert schema_path.is_file(), "Missing schemas/preprocessed_record.schema.json"

    checked_in_schema = json.loads(schema_path.read_text(encoding="utf-8"))
    generated_schema = export_processed_record_json_schema()
    assert checked_in_schema == generated_schema
    assert (
        checked_in_schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    )

    valid_payload = make_processed_record().model_dump(mode="json")
    jsonschema.validate(instance=valid_payload, schema=checked_in_schema)

    invalid_payload = dict(valid_payload)
    invalid_payload["duplicate_cluster_id"] = "invalid_cluster"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance=invalid_payload, schema=checked_in_schema)

    # Giới hạn đã biết của JSON Schema: kiểm tra cấu trúc từng trường nhưng không chạy
    # được các ràng buộc chéo trong Pydantic `@model_validator` (ví dụ has_original_docx != file_exists).
    cross_field_broken = dict(valid_payload)
    cross_field_broken["has_original_docx"] = False
    jsonschema.validate(instance=cross_field_broken, schema=checked_in_schema)
    with pytest.raises(
        ValidationError, match="has_original_docx must match original_state.file_exists"
    ):
        ProcessedRecord.model_validate(cross_field_broken)
