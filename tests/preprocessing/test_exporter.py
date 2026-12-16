"""Kiểm thử đơn vị cho `vov_data_preprocessing.exporter` (Giai đoạn 02 — Bước 7).

Phủ ánh xạ `ProcessedRecord`, đối chiếu `schemas/preprocessed_record.schema.json`,
ghi JSONL nguyên tử (UTF-8 không BOM, LF, không NaN), `SummaryReport`,
`StagedOutputPublisher` (lỗi giữa dòng, lúc đóng writer, lỗi thay file thứ 2/summary có rollback),
khóa thư mục đích, `verify_published_outputs`, Parquet tùy chọn (`pyarrow`), bảo vệ đường dẫn và riêng tư.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import tempfile
import traceback
import unicodedata
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from pydantic import ValidationError

from tests.preprocessing.test_deduplicator import (
    _build_quality_record,
    _build_quality_result,
)
from vov_data_preprocessing import exporter
from vov_data_preprocessing.config import load_config
from vov_data_preprocessing.deduplicator import deduplicate_quality_result
from vov_data_preprocessing.exporter import (
    ExportError,
    InterimCacheMetadata,
    InterimCacheRecord,
    OptionalDependencyError,
    StagedOutputPublisher,
    build_summary_report,
    compute_extraction_config_fingerprint,
    ensure_parquet_dependency,
    export_parquet,
    resolve_output_targets,
    to_processed_record,
    verify_published_outputs,
    write_jsonl_atomic,
    write_summary_report,
)
from vov_data_preprocessing.schemas import (
    EXTRACTION_LOGIC_VERSION,
    INTERIM_SCHEMA_VERSION,
    PIPELINE_VERSION,
    FileStateSummary,
    FileVerificationState,
    ProcessedRecord,
    QualityFlag,
    make_record_id,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_tmp_config(
    tmp_repo: Path,
    *,
    cli_overrides: dict[str, Any] | None = None,
):
    return load_config(
        tmp_repo / "configs" / "preprocessing.example.yaml",
        cli_overrides=cli_overrides,
        repo_root=tmp_repo,
    )


def test_to_processed_record_mapping_edge_cases_and_json_schema(
    tmp_repo: Path,
) -> None:
    cfg = _load_tmp_config(tmp_repo)
    key_a = "0123456789ab000000000001"
    key_b = "0123456789ab000000000002"
    key_c = "0123456789ab000000000003"
    key_d = "0123456789ab000000000004"

    # 1. Cặp dùng được có Unicode NFD, ký tự đặc biệt, xuống dòng, audio 0 byte, proxy > 1.0
    rec_a = _build_quality_record(
        key_a,
        cfg,
        line_number=1,
        title_raw=unicodedata.normalize("NFD", "Tiêu  đề\tđặc biệt — 100%"),
        original_raw_text="Dong 1\r\nDong 2 dai hon nhieu so voi ban sua de tao proxy lon hon mot",
        edited_raw_text="Dong 1",
    )
    rec_a = rec_a.model_copy(
        update={
            "audio_file": FileVerificationState(
                collector_status="ok",
                relative_path=f"audio/{key_a}.mp3",
                manifest_bytes=0,
                manifest_sha256=_sha256_bytes(b""),
                file_exists=True,
                actual_bytes=0,
                sha256_checked=True,
                integrity_passed=True,
                extraction_succeeded=None,
                error_code=None,
            )
        }
    )

    # 2. Cùng tiền tố 12 ký tự, original hỏng ZIP, edited rỗng, thiếu audio -> none
    rec_b = _build_quality_record(
        key_b,
        cfg,
        line_number=2,
        title_raw="Bản tin lỗi ZIP",
        original_corrupt=True,
        edited_raw_text="   ",
        edited_outcome="empty",
    )
    rec_b = rec_b.model_copy(
        update={
            "audio_file": FileVerificationState(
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
            "quality_flags": [*rec_b.quality_flags, QualityFlag.MISSING_AUDIO],
        }
    )

    # 3. File tồn tại nhưng sai SHA-256 -> bị bỏ qua ở Bước 3 (skipped)
    rec_c = _build_quality_record(
        key_c,
        cfg,
        line_number=3,
        title_raw="Bản tin sai checksum",
        original_raw_text=None,
        edited_raw_text=None,
    )
    rec_c = rec_c.model_copy(
        update={
            "original_file": FileVerificationState(
                collector_status="ok",
                relative_path=f"original/{key_c}.docx",
                manifest_bytes=120,
                manifest_sha256="a" * 64,
                file_exists=True,
                actual_bytes=120,
                sha256_checked=True,
                integrity_passed=False,
                extraction_succeeded=None,
                error_code=None,
            ),
            "quality_flags": [
                QualityFlag.SHA256_MISMATCH_ORIGINAL,
                QualityFlag.UNAVAILABLE_EDITED,
            ],
        }
    )

    # 4. Cặp bình thường với original là bảng và edited bình thường -> giữ dấu tiếng Việt và separator
    rec_d = _build_quality_record(
        key_d,
        cfg,
        line_number=4,
        title_raw="Tin bảng",
        original_raw_text="Ô 1 | Ô 2",
        original_effective_text="Ô 1\nÔ 2",
        edited_raw_text="Ô 1 Ô 2",
    )

    qr = _build_quality_result([rec_a, rec_b, rec_c, rec_d])
    dedup_res = deduplicate_quality_result(qr, cfg)

    schema = json.loads(
        Path("schemas/preprocessed_record.schema.json").read_text(encoding="utf-8")
    )
    processed_list = [to_processed_record(r) for r in dedup_res.records]
    assert len(processed_list) == 4

    for src, proc in zip(dedup_res.records, processed_list, strict=True):
        assert isinstance(proc, ProcessedRecord)
        assert proc.record_id == make_record_id(src.local_key)
        assert proc.title == src.title_normalized
        assert proc.duplicate_cluster_id == src.duplicate_cluster_id
        assert proc.exact_text_hash == src.exact_text_hash
        assert proc.quality_flags == src.quality_flags
        assert proc.audio_state.extraction_succeeded is None

        dumped = proc.model_dump(mode="json")
        for forbidden in (
            "original_raw_text",
            "edited_raw_text",
            "original_effective_basic_text",
            "edited_effective_basic_text",
            "line_number",
            "pair_alignment_category",
            "visible_cells",
            "note",
        ):
            assert forbidden not in dumped
        jsonschema.validate(instance=dumped, schema=schema)

    proc_a, proc_b, proc_c, proc_d = processed_list
    assert proc_a.record_id != proc_b.record_id
    assert proc_a.audio_bytes == 0
    assert proc_a.has_audio is True
    assert proc_a.pair_cer_proxy is not None and proc_a.pair_cer_proxy > 1.0
    assert proc_a.pair_length_ratio is not None and proc_a.pair_length_ratio > 1.0
    assert (
        proc_a.original_text
        == "Dong 1\nDong 2 dai hon nhieu so voi ban sua de tao proxy lon hon mot"
    )

    assert proc_b.has_audio is False
    assert proc_b.audio_bytes is None
    assert proc_b.original_state.file_exists is True
    assert proc_b.original_state.extraction_succeeded is False
    assert proc_b.edited_text == ""
    assert proc_b.pair_char_similarity is None
    assert proc_b.pair_cer_proxy is None
    assert proc_b.pair_wer_proxy is None
    assert proc_b.pair_length_ratio is None
    assert proc_b.dedup_source_variant == "none"

    assert proc_c.original_state.file_exists is True
    assert proc_c.original_state.integrity_passed is False
    assert proc_c.original_state.extraction_succeeded is None

    assert proc_d.original_text == "Ô 1 | Ô 2"


def test_write_jsonl_atomic_no_bom_lf_no_nan_and_summary_report(
    tmp_repo: Path,
    make_processed_record,
) -> None:
    cfg = _load_tmp_config(tmp_repo)
    recs = [
        make_processed_record(
            f"{1:024d}",
            original_text="Dòng 1\nDòng 2 tiếng Việt",
            edited_text="Dòng 1\nDòng 2 tiếng Việt",
        ),
        make_processed_record(f"{2:024d}"),
    ]
    out_jsonl = tmp_repo / "data" / "processed" / "records_v1.jsonl"
    checksum = write_jsonl_atomic(recs, out_jsonl)

    raw_bytes = out_jsonl.read_bytes()
    assert not raw_bytes.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in raw_bytes
    assert raw_bytes.endswith(b"\n")
    assert checksum.bytes == len(raw_bytes)
    assert checksum.sha256 == _sha256_bytes(raw_bytes)
    lines = raw_bytes.decode("utf-8").splitlines()
    assert len(lines) == 2
    assert "Dòng 1\\nDòng 2 tiếng Việt" in lines[0]

    # Từ chối NaN khi serialize JSONL và không tạo tệp đích khi ghi rớt
    bad_rec = make_processed_record(f"{3:024d}").model_copy(
        update={"pair_char_similarity": float("nan")}
    )
    nan_target = tmp_repo / "data" / "processed" / "nan_test.jsonl"
    with pytest.raises(ExportError, match="jsonl_write_error"):
        write_jsonl_atomic([bad_rec], nan_target)
    assert not nan_target.exists()
    assert list(nan_target.parent.glob("*.tmp")) == []

    # SummaryReport
    q_recs = [
        _build_quality_record(
            f"{1:024d}", cfg, line_number=1, original_raw_text="Xin chào Việt Nam."
        )
    ]
    dedup_res = deduplicate_quality_result(_build_quality_result(q_recs), cfg)
    summary = build_summary_report(dedup_res, cfg, [checksum])
    summary_path = tmp_repo / "data" / "processed" / "preprocessing_summary.json"
    summary_chk = write_summary_report(summary, summary_path)
    assert summary_chk.format == "json"
    assert summary.modalities["audio"].extraction_succeeded_count is None
    assert summary_path.is_file()


def test_parquet_missing_dependency_and_optional_roundtrip(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_processed_record,
) -> None:
    parquet_target = tmp_repo / "data" / "processed" / "records_v1.parquet"

    # Mô phỏng thiếu pyarrow -> OptionalDependencyError (exit_code=2), không tạo file tạm/đích
    monkeypatch.setitem(__import__("sys").modules, "pyarrow", None)
    with pytest.raises(OptionalDependencyError) as exc_info:
        ensure_parquet_dependency()
    assert exc_info.value.exit_code == 2

    with pytest.raises(OptionalDependencyError) as exc_export:
        export_parquet([make_processed_record(f"{1:024d}")], parquet_target)
    assert exc_export.value.exit_code == 2
    assert not parquet_target.exists()
    assert list(parquet_target.parent.glob("*.tmp")) == []


def test_parquet_optional_roundtrip_when_pyarrow_installed(
    tmp_repo: Path,
    make_processed_record,
) -> None:
    pa_pq = pytest.importorskip("pyarrow.parquet")

    # Bao gồm cả trường hợp có dữ liệu và cột tùy chọn toàn null
    all_null_record = make_processed_record(
        f"{2:024d}",
        dedup_source_variant="none",
        exact_text_hash=None,
        duplicate_cluster_id="dup_0002",
        duplicate_cluster_size=1,
        duplicate_match_type="unique",
        existing_category=None,
        original_text=None,
        edited_text=None,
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
            collector_status="missing",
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
        word_repetition_ratio_original=None,
        word_repetition_ratio_edited=None,
        non_vietnamese_char_ratio_original=None,
        non_vietnamese_char_ratio_edited=None,
        has_paired_transcripts=False,
        pair_char_similarity=None,
        pair_cer_proxy=None,
        pair_wer_proxy=None,
        pair_length_ratio=None,
        quality_flags=[QualityFlag.MISSING_ORIGINAL, QualityFlag.MISSING_AUDIO],
    )
    records = [make_processed_record(f"{1:024d}"), all_null_record]

    out_pq = tmp_repo / "data" / "processed" / "records_v1.parquet"
    chk = export_parquet(records, out_pq)
    assert chk.bytes == out_pq.stat().st_size
    read_back = pa_pq.read_table(out_pq).to_pylist()
    assert read_back == [r.model_dump(mode="json") for r in records]

    # Cột tùy chọn toàn null hoàn toàn
    all_null_pq = tmp_repo / "data" / "processed" / "all_null.parquet"
    export_parquet([all_null_record], all_null_pq)
    assert pa_pq.read_table(all_null_pq).to_pylist() == [
        all_null_record.model_dump(mode="json")
    ]

    empty_pq = tmp_repo / "data" / "processed" / "empty.parquet"
    export_parquet([], empty_pq)
    assert pa_pq.read_table(empty_pq).num_rows == 0


def test_staged_publisher_failures_rollback_and_locks(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_processed_record,
) -> None:
    cfg = _load_tmp_config(tmp_repo)
    processed_dir = tmp_repo / "data" / "processed"
    interim_dir = tmp_repo / "data" / "interim"
    data_target = processed_dir / "records_v1.jsonl"
    summary_target = processed_dir / "preprocessing_summary.json"
    interim_target = interim_dir / "records_interim.jsonl"

    q_recs = [
        _build_quality_record(
            f"{1:024d}", cfg, line_number=1, original_raw_text="Bản tin cũ tổng hợp."
        )
    ]
    dedup_res = deduplicate_quality_result(_build_quality_result(q_recs), cfg)
    summary_model = build_summary_report(dedup_res, cfg, [])

    # 1. Lỗi giữa dòng khi chưa có output cũ -> không tạo file đích, dọn hết .tmp
    def _failing_records():
        yield make_processed_record(f"{1:024d}")
        raise ValueError("mid_stream_boom")

    with (
        pytest.raises(ExportError, match="jsonl_write_error"),
        StagedOutputPublisher([processed_dir]) as pub,
    ):
        pub.stage_jsonl(_failing_records(), data_target)
    assert not data_target.exists()
    assert list(processed_dir.glob("*.tmp")) == []
    assert not (processed_dir / ".preprocessing.lock").exists()

    # 2. Lỗi lúc đóng writer (flush/fsync) -> dọn sạch .tmp
    with (
        pytest.raises(ExportError, match="jsonl_write_error"),
        StagedOutputPublisher([processed_dir]) as pub,
    ):
        monkeypatch.setattr(
            os, "fsync", lambda _fd: (_ for _ in ()).throw(OSError("fsync_fail"))
        )
        try:
            pub.stage_jsonl([make_processed_record(f"{1:024d}")], data_target)
        finally:
            monkeypatch.undo()
    assert not data_target.exists()
    assert list(processed_dir.glob("*.tmp")) == []
    assert not (processed_dir / ".preprocessing.lock").exists()

    # 3. Tạo bộ output official cũ làm mốc để kiểm tra rollback khi thay file thứ 2 hoặc summary
    old_interim_bytes = b'{"old":"interim"}\n'
    old_data_bytes = b'{"old":"processed"}\n'
    old_summary_bytes = b'{"old":"summary"}\n'
    interim_target.write_bytes(old_interim_bytes)
    data_target.write_bytes(old_data_bytes)
    summary_target.write_bytes(old_summary_bytes)

    # 3a. Lỗi khi thay file dữ liệu thứ 2 (data_target sau interim_target) -> rollback nguyên vẹn
    real_replace = os.replace
    replace_calls = 0

    def _fail_on_second_target_replace(src: Any, dst: Any) -> None:
        nonlocal replace_calls
        if not str(dst).endswith(".bak"):
            replace_calls += 1
            if replace_calls == 2:
                raise OSError("disk_full_second_replace")
        real_replace(src, dst)

    with StagedOutputPublisher([interim_dir, processed_dir]) as pub:
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], interim_target)
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], data_target)
        pub.stage_json_model(summary_model, summary_target, is_summary=True)
        monkeypatch.setattr(os, "replace", _fail_on_second_target_replace)
        with pytest.raises(ExportError, match="publish_failed"):
            pub.publish()
        monkeypatch.undo()

    assert interim_target.read_bytes() == old_interim_bytes
    assert data_target.read_bytes() == old_data_bytes
    assert summary_target.read_bytes() == old_summary_bytes
    assert list(interim_dir.glob("*.tmp")) == []
    assert list(processed_dir.glob("*.tmp")) == []
    assert list(processed_dir.glob("*.bak")) == []

    # 3b. Lỗi khi thay summary (file cuối cùng) -> rollback cả data_target & interim_target
    def _fail_on_summary_replace(src: Any, dst: Any) -> None:
        if Path(dst) == summary_target and str(src).endswith(".tmp"):
            raise OSError("summary_replace_denied")
        real_replace(src, dst)

    with StagedOutputPublisher([interim_dir, processed_dir]) as pub:
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], interim_target)
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], data_target)
        pub.stage_json_model(summary_model, summary_target, is_summary=True)
        monkeypatch.setattr(os, "replace", _fail_on_summary_replace)
        with pytest.raises(ExportError, match="publish_failed"):
            pub.publish()
        monkeypatch.undo()

    assert interim_target.read_bytes() == old_interim_bytes
    assert data_target.read_bytes() == old_data_bytes
    assert summary_target.read_bytes() == old_summary_bytes
    assert list(processed_dir.glob("*.bak")) == []

    # 3b-bis. Khi rollback cũng gặp lỗi I/O -> giữ nguyên file .bak dự phòng trên đĩa để phục hồi thủ công
    def _fail_summary_and_restore(src: Any, dst: Any) -> None:
        if Path(dst) == summary_target and str(src).endswith(".tmp"):
            raise OSError("summary_write_denied")
        if Path(dst) == data_target and str(src).endswith(".bak"):
            raise OSError("data_restore_denied")
        real_replace(src, dst)

    with StagedOutputPublisher([interim_dir, processed_dir]) as pub:
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], interim_target)
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], data_target)
        pub.stage_json_model(summary_model, summary_target, is_summary=True)
        monkeypatch.setattr(os, "replace", _fail_summary_and_restore)
        with pytest.raises(ExportError, match="publish_rollback_incomplete"):
            pub.publish()
        monkeypatch.undo()

    bak_files = list(processed_dir.glob("*.bak"))
    assert len(bak_files) == 1
    assert bak_files[0].read_bytes() == old_data_bytes
    bak_files[0].unlink()
    data_target.write_bytes(old_data_bytes)
    assert summary_target.read_bytes() == old_summary_bytes

    # 3c. Lỗi thay summary khi CHƯA có file cũ nào -> xóa hết file mới tạo ở bước trước, không để nửa bộ
    interim_target.unlink()
    data_target.unlink()
    summary_target.unlink()
    with StagedOutputPublisher([interim_dir, processed_dir]) as pub:
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], interim_target)
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], data_target)
        pub.stage_json_model(summary_model, summary_target, is_summary=True)
        monkeypatch.setattr(os, "replace", _fail_on_summary_replace)
        with pytest.raises(ExportError, match="publish_failed"):
            pub.publish()
        monkeypatch.undo()

    assert not interim_target.exists()
    assert not data_target.exists()
    assert not summary_target.exists()

    # 4. Xung đột lock: publisher thứ hai bị từ chối và KHÔNG xóa lock của publisher thứ nhất
    with StagedOutputPublisher([processed_dir]):
        lock_file = processed_dir / ".preprocessing.lock"
        assert lock_file.is_file()
        token_before = lock_file.read_text(encoding="ascii")
        with (
            pytest.raises(ExportError, match="output_lock_conflict"),
            StagedOutputPublisher([processed_dir]),
        ):
            pass
        assert lock_file.is_file()
        assert lock_file.read_text(encoding="ascii") == token_before
    assert not (processed_dir / ".preprocessing.lock").exists()


def _write_complete_output_fixture(
    tmp_repo: Path,
    cfg: Any,
    key: str = f"{1:024d}",
) -> tuple[Path, Path, Path, Path]:
    processed_dir = tmp_repo / "data" / "processed"
    interim_dir = tmp_repo / "data" / "interim"
    interim_path = interim_dir / "records_interim.jsonl"
    meta_path = interim_dir / "records_interim.meta.json"
    data_path = processed_dir / "records_v1.jsonl"
    summary_path = processed_dir / "preprocessing_summary.json"

    q_rec = _build_quality_record(
        key, cfg, line_number=1, original_raw_text="Bản tin kiểm định."
    )
    dedup_res = deduplicate_quality_result(_build_quality_result([q_rec]), cfg)
    proc_rec = to_processed_record(dedup_res.records[0])
    cache_rec = InterimCacheRecord(
        source_manifest_sha256="b" * 64,
        is_trial_run=False,
        skip_sha256_used=False,
        record_id=q_rec.record_id,
        local_key=q_rec.local_key,
        title_raw=q_rec.title_raw,
        title_normalized=q_rec.title_normalized,
        existing_category=q_rec.existing_category,
        existing_category_reason=q_rec.existing_category_reason,
        original_file=q_rec.original_file,
        edited_file=q_rec.edited_file,
        audio_file=q_rec.audio_file,
        original_raw_text=q_rec.original_raw_text,
        original_basic_text=q_rec.original_basic_text,
        original_effective_text=None,
        edited_raw_text=q_rec.edited_raw_text,
        edited_basic_text=q_rec.edited_basic_text,
        edited_effective_text=None,
        original_outcome=q_rec.original_outcome,
        edited_outcome=q_rec.edited_outcome,
        original_skip_reason=q_rec.original_skip_reason,
        edited_skip_reason=q_rec.edited_skip_reason,
        extraction_quality_flags=list(q_rec.quality_flags),
        quality_flags=list(q_rec.quality_flags),
        line_number=1,
    )
    interim_chk = write_jsonl_atomic([cache_rec], interim_path)
    meta_model = InterimCacheMetadata(
        interim_schema_version=INTERIM_SCHEMA_VERSION,
        pipeline_version=PIPELINE_VERSION,
        extraction_logic_version=EXTRACTION_LOGIC_VERSION,
        created_timestamp_utc="2026-01-01T00:00:00Z",
        source_manifest_sha256="b" * 64,
        manifest_completion_status="official_complete",
        is_trial_run=False,
        skip_sha256_used=False,
        limit=None,
        record_count=1,
        interim_artifact_name=interim_path.name,
        interim_jsonl_bytes=interim_chk.bytes,
        interim_jsonl_sha256=interim_chk.sha256,
        extraction_config_fingerprint=compute_extraction_config_fingerprint(cfg),
        source_verification_fingerprint="c" * 64,
    )
    meta_bytes = (meta_model.model_dump_json(indent=2) + "\n").encode("utf-8")
    meta_path.write_bytes(meta_bytes)
    from vov_data_preprocessing.schemas import OutputFileChecksum

    meta_chk = OutputFileChecksum(
        artifact_name=meta_path.name,
        format="json",
        bytes=len(meta_bytes),
        sha256=_sha256_bytes(meta_bytes),
    )
    data_chk = write_jsonl_atomic([proc_rec], data_path)
    summary = build_summary_report(dedup_res, cfg, [interim_chk, meta_chk, data_chk])
    write_summary_report(summary, summary_path)
    return interim_path, meta_path, data_path, summary_path


def test_verify_published_outputs_detects_missing_tampered_and_mixed_runs(
    tmp_repo: Path,
    make_processed_record,
) -> None:
    cfg = _load_tmp_config(tmp_repo)
    processed_dir = tmp_repo / "data" / "processed"
    interim_dir = tmp_repo / "data" / "interim"
    summary_path = processed_dir / "preprocessing_summary.json"

    # Chưa có summary -> lỗi
    with pytest.raises(ExportError, match="missing_summary_report"):
        verify_published_outputs(
            summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
        )

    _, _, data_path, summary_path = _write_complete_output_fixture(tmp_repo, cfg)
    verified = verify_published_outputs(
        summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
    )
    assert verified.total_records == 1

    # Trộn file từ lượt khác (thay đổi nội dung records_v1.jsonl nhưng giữ nguyên summary cũ)
    write_jsonl_atomic([make_processed_record(f"{2:024d}")], data_path)
    with pytest.raises(ExportError, match="output_checksum_mismatch"):
        verify_published_outputs(
            summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
        )

    # Xóa file dataset -> báo thiếu file
    data_path.unlink()
    with pytest.raises(ExportError, match="missing_output_artifact"):
        verify_published_outputs(
            summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
        )


def test_p1_verify_published_outputs_strict_full_set_and_metadata_invariants(
    tmp_repo: Path,
    make_file_link,
    make_processed_record,
) -> None:
    """P1: Từ chối summary thiếu output_files, rỗng, thiếu/thừa vai trò, sai thư mục, symlink, sai metadata."""
    cfg = _load_tmp_config(tmp_repo)
    interim_dir = tmp_repo / "data" / "interim"
    _interim_path, meta_path, data_path, summary_path = _write_complete_output_fixture(
        tmp_repo, cfg
    )

    # 1. Summary thiếu hẳn khóa output_files trong JSON thô
    raw_sum = json.loads(summary_path.read_text(encoding="utf-8"))
    raw_no_key = dict(raw_sum)
    raw_no_key.pop("output_files")
    summary_path.write_text(json.dumps(raw_no_key, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ExportError, match="missing_output_files"):
        verify_published_outputs(
            summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
        )

    # 2. Summary có output_files = []
    raw_empty = dict(raw_sum)
    raw_empty["output_files"] = []
    summary_path.write_text(json.dumps(raw_empty, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ExportError, match="empty_output_files"):
        verify_published_outputs(
            summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
        )

    # 3. Summary thiếu một entry (bỏ interim meta) -> từ chối mặc định, nhưng allow_partial=True chấp nhận phần khai báo hợp lệ
    raw_missing_one = dict(raw_sum)
    raw_missing_one["output_files"] = [
        e for e in raw_sum["output_files"] if e["artifact_name"] != meta_path.name
    ]
    summary_path.write_text(
        json.dumps(raw_missing_one, indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(ExportError, match="output_set_mismatch"):
        verify_published_outputs(
            summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
        )
    # allow_partial=True phải cho kiểm tra tường minh phần khai báo hợp lệ
    partial_ok = verify_published_outputs(
        summary_path, interim_dir=interim_dir, allow_partial=True
    )
    assert partial_ok.total_records == 1

    # 4. Thừa entry (kể cả khi checksum của file thừa hợp lệ trên đĩa)
    extra_file = tmp_repo / "data" / "processed" / "extra.json"
    extra_bytes = b'{"extra":1}\n'
    extra_file.write_bytes(extra_bytes)
    raw_extra = dict(raw_sum)
    raw_extra["output_files"] = [
        *raw_sum["output_files"],
        {
            "artifact_name": "extra.json",
            "format": "json",
            "bytes": len(extra_bytes),
            "sha256": _sha256_bytes(extra_bytes),
        },
    ]
    summary_path.write_text(json.dumps(raw_extra, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ExportError, match="output_set_mismatch"):
        verify_published_outputs(
            summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
        )

    # 5. Sai thư mục (records_v1.jsonl bị đặt sang interim_dir thay vì processed_dir)
    summary_path.write_text(json.dumps(raw_sum, indent=2) + "\n", encoding="utf-8")
    moved_proc = interim_dir / data_path.name
    moved_proc.write_bytes(data_path.read_bytes())
    data_path.unlink()
    with pytest.raises(ExportError, match="missing_output_artifact"):
        verify_published_outputs(
            summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
        )
    data_path.write_bytes(moved_proc.read_bytes())
    moved_proc.unlink()

    # 6. Metadata cache bị sửa nội dung (limit/record_count sai dù đã cập nhật lại SHA-256 trong summary)
    meta_obj = json.loads(meta_path.read_text(encoding="utf-8"))
    meta_obj["record_count"] = 99
    new_meta_bytes = (json.dumps(meta_obj, indent=2) + "\n").encode("utf-8")
    meta_path.write_bytes(new_meta_bytes)
    raw_tampered_meta = json.loads(json.dumps(raw_sum))
    for entry in raw_tampered_meta["output_files"]:
        if entry["artifact_name"] == meta_path.name:
            entry["bytes"] = len(new_meta_bytes)
            entry["sha256"] = _sha256_bytes(new_meta_bytes)
    summary_path.write_text(
        json.dumps(raw_tampered_meta, indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(ExportError, match="metadata_summary_mismatch"):
        verify_published_outputs(
            summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
        )

    # 7. Khôi phục hợp lệ rồi kiểm tra artifact là symlink -> bị từ chối
    _write_complete_output_fixture(tmp_repo, cfg)
    outside = tmp_repo / "outside_artifact.jsonl"
    outside.write_bytes(data_path.read_bytes())
    data_path.unlink()
    make_file_link(data_path, outside)
    with pytest.raises(ExportError, match="unsafe_output_path"):
        verify_published_outputs(
            summary_path, interim_dir=interim_dir, config=cfg, repo_root=tmp_repo
        )


def test_p0_target_protection_symlinks_directories_lock_and_preflight_mutation(
    tmp_repo: Path,
    make_file_link,
    make_processed_record,
) -> None:
    """P0: Bảo vệ file đích khỏi symlink, dangling symlink, thư mục chứa sentinel, .preprocessing.lock và đổi kiểu trước publish."""
    cfg = _load_tmp_config(tmp_repo)
    processed_dir = tmp_repo / "data" / "processed"
    data_target = processed_dir / "records_v1.jsonl"
    sentinel_file = tmp_repo / "outside_sentinel.jsonl"
    sentinel_payload = b"KEEP_OUTSIDE_SENTINEL_UNTOUCHED\n"
    sentinel_file.write_bytes(sentinel_payload)

    # 1. File đích là symlink trỏ ra sentinel ngoài data/processed -> từ chối, sentinel không đổi
    make_file_link(data_target, sentinel_file)
    with pytest.raises(ExportError, match="unsafe_output_path"):
        resolve_output_targets(cfg, repo_root=tmp_repo)
    with pytest.raises(ExportError, match="unsafe_output_path"):
        write_jsonl_atomic([make_processed_record(f"{1:024d}")], data_target)
    assert sentinel_file.read_bytes() == sentinel_payload
    if data_target.exists() or os.path.islink(data_target):
        data_target.unlink(missing_ok=True)

    # 2. Đích là thư mục chứa 1 file con sentinel -> từ chối, thư mục và file con còn nguyên
    data_target_dir = processed_dir / "dir_collision.jsonl"
    data_target_dir.mkdir()
    child_sentinel = data_target_dir / "child_keep.txt"
    child_sentinel.write_text("DO_NOT_DELETE", encoding="utf-8")
    with pytest.raises(ExportError, match="unsafe_output_path"):
        write_jsonl_atomic([make_processed_record(f"{1:024d}")], data_target_dir)
    with (
        pytest.raises(ExportError, match="unsafe_output_path"),
        StagedOutputPublisher([processed_dir]) as pub,
    ):
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], data_target_dir)
    assert data_target_dir.is_dir()
    assert child_sentinel.read_text(encoding="utf-8") == "DO_NOT_DELETE"
    child_sentinel.unlink()
    data_target_dir.rmdir()

    # 3. Tên dành riêng .preprocessing.lock ở các writer độc lập -> bị từ chối
    for lock_name in (
        ".preprocessing.lock",
        ".PREPROCESSING.LOCK",
        ".preprocessing.lock.",
    ):
        with pytest.raises(ExportError, match="reserved_lock_filename"):
            write_jsonl_atomic(
                [make_processed_record(f"{1:024d}")], processed_dir / lock_name
            )

    # 4. Đích đổi kiểu thành thư mục SAU khi stage và TRƯỚC khi publish() -> từ chối trước khi replace bất kỳ file nào
    clean_target = processed_dir / "mutating_target.jsonl"
    other_target = processed_dir / "other_target.jsonl"
    other_target.write_bytes(b"OLD_OTHER\n")
    with StagedOutputPublisher([processed_dir]) as pub:
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], other_target)
        pub.stage_jsonl([make_processed_record(f"{1:024d}")], clean_target)
        clean_target.mkdir()
        (clean_target / "sentinel.txt").write_text("SAFE", encoding="utf-8")
        with pytest.raises(ExportError, match="unsafe_output_path"):
            pub.publish()
    assert other_target.read_bytes() == b"OLD_OTHER\n"
    assert (clean_target / "sentinel.txt").read_text(encoding="utf-8") == "SAFE"

    # 5. Dangling symlink ở writer độc lập
    dangling_target = tmp_repo / "dangling_should_not_exist.jsonl"
    dangling_link = processed_dir / "dangling_out.jsonl"
    make_file_link(dangling_link, dangling_target)
    with pytest.raises(ExportError, match="unsafe_output_path"):
        write_jsonl_atomic([make_processed_record(f"{1:024d}")], dangling_link)
    assert not dangling_target.exists()


def test_p1_lock_lifecycle_write_mkdir_mkstemp_fsync_and_post_commit_cleanup(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_processed_record,
) -> None:
    """P1: Dọn lock đúng khi os.write/short-write/mkdir lỗi, chuẩn hóa mkstemp/fsync, phân biệt lỗi dọn backup."""
    cfg = _load_tmp_config(tmp_repo)
    interim_dir = tmp_repo / "data" / "interim"
    processed_dir = tmp_repo / "data" / "processed"
    interim_lock = interim_dir / ".preprocessing.lock"
    processed_lock = processed_dir / ".preprocessing.lock"

    # 1. os.write ném OSError khi ghi token -> KHÔNG sót lock, lượt sau chạy bình thường
    real_write = os.write

    def _fail_lock_write(fd: int, data: bytes) -> int:
        if len(data) == 32 and data.isalnum():
            raise OSError(errno.EIO, "lock write failed")
        return real_write(fd, data)

    monkeypatch.setattr(os, "write", _fail_lock_write)
    with pytest.raises(ExportError, match="output_lock_error"):
        StagedOutputPublisher([processed_dir]).acquire_locks()
    monkeypatch.undo()
    assert not processed_lock.exists()
    with StagedOutputPublisher([processed_dir]):
        assert processed_lock.is_file()
    assert not processed_lock.exists()

    # 2. os.write ghi thiếu byte (1 byte rồi 0 byte) -> báo lỗi, KHÔNG sót lock
    short_calls = 0

    def _short_lock_write(fd: int, data: bytes) -> int:
        nonlocal short_calls
        if len(data) in (32, 31):
            short_calls += 1
            return 1 if short_calls == 1 else 0
        return real_write(fd, data)

    monkeypatch.setattr(os, "write", _short_lock_write)
    with pytest.raises(ExportError, match="output_lock_error"):
        StagedOutputPublisher([processed_dir]).acquire_locks()
    monkeypatch.undo()
    assert not processed_lock.exists()

    # 3. Path.mkdir lỗi ở thư mục thứ 2 -> giải phóng khóa thư mục thứ 1
    second_dir = processed_dir / "nested_fail"
    real_mkdir = Path.mkdir

    def _fail_second_mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.resolve(strict=False) == second_dir.resolve(strict=False):
            raise OSError(errno.EACCES, "cannot create dir")
        real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", _fail_second_mkdir)
    with pytest.raises(ExportError, match="output_dir_create_error"):
        StagedOutputPublisher([interim_dir, second_dir]).acquire_locks()
    monkeypatch.undo()
    assert not interim_lock.exists()
    assert not (second_dir / ".preprocessing.lock").exists()

    # 4. mkstemp lỗi -> ExportError không lộ path
    monkeypatch.setattr(
        tempfile,
        "mkstemp",
        lambda **_kw: (_ for _ in ()).throw(
            OSError(f"cannot create temp inside {tmp_repo}")
        ),
    )
    with pytest.raises(ExportError, match="temp_file_create_error") as exc_tmp:
        write_jsonl_atomic(
            [make_processed_record(f"{1:024d}")], processed_dir / "records_v1.jsonl"
        )
    monkeypatch.undo()
    assert str(tmp_repo) not in str(exc_tmp.value)

    # 5. _write_parquet_to_path không được nuốt lỗi os.fsync thật (EIO), chỉ bỏ qua lỗi OS không hỗ trợ fsync
    class _FakeTable:
        @classmethod
        def from_pylist(cls, batch, schema=None):
            return batch

    class _FakePA:
        Table = _FakeTable

        @staticmethod
        def struct(fields):
            return fields

        @staticmethod
        def field(name, typ, nullable=True):
            return (name, typ, nullable)

        @staticmethod
        def schema(fields):
            return fields

        @staticmethod
        def list_(x):
            return [x]

        @staticmethod
        def string():
            return "str"

        @staticmethod
        def bool_():
            return "bool"

        @staticmethod
        def int64():
            return "int64"

        @staticmethod
        def float64():
            return "float64"

    class _FakeWriter:
        def __init__(self, path: str, schema: Any) -> None:
            self._path = Path(path)

        def write_table(self, table: Any) -> None:
            self._path.write_bytes(b"PAR1FAKE")

        def close(self) -> None:
            pass

    class _FakePQ:
        ParquetWriter = _FakeWriter

    monkeypatch.setattr(
        exporter, "ensure_parquet_dependency", lambda: (_FakePA, _FakePQ)
    )
    monkeypatch.setattr(
        os, "fsync", lambda _fd: (_ for _ in ()).throw(OSError(errno.EINVAL, "einval"))
    )
    chk_einval = export_parquet(
        [make_processed_record(f"{1:024d}")], processed_dir / "fsync_einval.parquet"
    )
    assert chk_einval.bytes == len(b"PAR1FAKE")

    monkeypatch.setattr(
        os, "fsync", lambda _fd: (_ for _ in ()).throw(OSError(errno.EIO, "io error"))
    )
    with pytest.raises(ExportError):
        export_parquet(
            [make_processed_record(f"{1:024d}")], processed_dir / "fsync_eio.parquet"
        )
    monkeypatch.undo()

    # 6. Lỗi dọn .bak sau commit -> mã lỗi riêng post_commit_backup_cleanup_error và giữ dữ liệu mới
    target = processed_dir / "records_v1.jsonl"
    sum_path = processed_dir / "preprocessing_summary.json"
    write_jsonl_atomic([make_processed_record(f"{1:024d}")], target)
    sum_path.write_bytes(b'{"old":"summary"}\n')
    q_rec = _build_quality_record(
        f"{1:024d}", cfg, line_number=1, original_raw_text="Bản tin kiểm định."
    )
    dedup_res = deduplicate_quality_result(_build_quality_result([q_rec]), cfg)

    real_unlink = Path.unlink

    def _fail_bak_unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.name.endswith(".bak"):
            raise OSError(errno.EACCES, "cannot unlink backup")
        real_unlink(self, *args, **kwargs)

    with StagedOutputPublisher([processed_dir]) as pub:
        chk = pub.stage_jsonl([make_processed_record(f"{1:024d}")], target)
        sum_model = build_summary_report(dedup_res, cfg, [chk])
        pub.stage_json_model(sum_model, sum_path, is_summary=True)
        monkeypatch.setattr(Path, "unlink", _fail_bak_unlink)
        with pytest.raises(ExportError, match="post_commit_backup_cleanup_error"):
            pub.publish()
        monkeypatch.undo()
    assert json.loads(sum_path.read_text(encoding="utf-8"))["total_records"] == 1


def test_exporter_privacy_and_derived_filename_collision_safety(
    tmp_repo: Path,
    make_dir_link,
    caplog: pytest.LogCaptureFixture,
) -> None:
    base_cfg = tmp_repo / "configs" / "preprocessing.example.yaml"

    # Derived .meta.json / .parquet basename collision bị chặn ở config và resolve_output_targets
    with pytest.raises(ValidationError, match="distinct"):
        load_config(
            base_cfg,
            cli_overrides={
                "output": {
                    "interim_filename": "shared.jsonl",
                    "summary_filename": "shared.meta.json",
                }
            },
            repo_root=tmp_repo,
        )

    with pytest.raises(ValidationError, match="distinct"):
        load_config(
            base_cfg,
            cli_overrides={
                "output": {
                    "interim_filename": "same_name.jsonl",
                    "processed_filename": "same_name.jsonl",
                }
            },
            repo_root=tmp_repo,
        )

    cfg = _load_tmp_config(tmp_repo)
    targets = resolve_output_targets(cfg, repo_root=tmp_repo)
    assert targets.interim_meta_path.name == "records_interim.meta.json"

    # Symlink thoát ra collector bên trong data/processed -> bị chặn khi resolve_output_targets
    escape_link = tmp_repo / "data" / "processed" / "escape_sub"
    make_dir_link(escape_link, tmp_repo / "vov_data_collector" / "data")
    bad_cfg = cfg.model_copy(
        update={
            "paths": cfg.paths.model_copy(
                update={"processed_dir": "data/processed/escape_sub"}
            )
        }
    )
    with pytest.raises(ExportError, match="unsafe_output_path"):
        resolve_output_targets(bad_cfg, repo_root=tmp_repo)

    # Privacy sentinel trong SummaryReport và lỗi JSONL
    sentinel_text = "SECRET_EXPORTER_TRANSCRIPT_9182"
    sentinel_title = "SECRET_EXPORTER_TITLE_7364"
    sentinel_key = "SECRET_KEY_1234567890"
    rec = _build_quality_record(
        sentinel_key,
        cfg,
        line_number=1,
        title_raw=sentinel_title,
        original_raw_text=sentinel_text,
    )
    dedup_res = deduplicate_quality_result(_build_quality_result([rec]), cfg)
    summary = build_summary_report(dedup_res, cfg, [])
    summary_json = summary.model_dump_json()
    for secret in (sentinel_text, sentinel_title, sentinel_key):
        assert secret not in summary_json

    with caplog.at_level(logging.WARNING), pytest.raises(ExportError) as exc_info:
        verify_published_outputs(
            tmp_repo / "data" / "processed" / "missing_summary.json"
        )
    tb = "".join(
        traceback.format_exception(
            type(exc_info.value), exc_info.value, exc_info.value.__traceback__
        )
    )
    assert str(tmp_repo) not in str(exc_info.value)
    assert str(tmp_repo) not in tb
    assert str(tmp_repo) not in caplog.text


def test_p1_verify_published_outputs_requires_processed_format_and_validates_combos(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1: Từ chối bộ output không bật định dạng processed; kiểm chứng JSONL-only, Parquet-only và cả hai."""
    cfg = _load_tmp_config(tmp_repo)
    interim_dir = tmp_repo / "data" / "interim"
    processed_dir = tmp_repo / "data" / "processed"
    _interim_path, _meta_path, data_path, summary_path = _write_complete_output_fixture(
        tmp_repo, cfg
    )

    # 1. JSONL-only hợp lệ (không truyền config) -> passes
    verified_jsonl_only = verify_published_outputs(summary_path)
    assert verified_jsonl_only.total_records == 1

    # 2. Xóa processed JSONL & entry, đặt export_jsonl=False, export_parquet=False -> PHẢI bị từ chối
    data_bytes = data_path.read_bytes()
    data_path.unlink()
    raw_sum = json.loads(summary_path.read_text(encoding="utf-8"))
    no_proc_sum = json.loads(json.dumps(raw_sum))
    no_proc_sum["safe_config"]["export_jsonl"] = False
    no_proc_sum["safe_config"]["export_parquet"] = False
    no_proc_sum["output_files"] = [
        e for e in raw_sum["output_files"] if e["artifact_name"] != data_path.name
    ]
    summary_path.write_text(json.dumps(no_proc_sum, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ExportError, match="output_set_mismatch"):
        verify_published_outputs(summary_path)

    # 3. Dùng interim JSONL để thay thế processed khi export_jsonl=True (chỉ có 1 file JSONL là interim) -> từ chối
    only_interim_sum = json.loads(json.dumps(raw_sum))
    only_interim_sum["safe_config"]["export_jsonl"] = True
    only_interim_sum["safe_config"]["export_parquet"] = False
    only_interim_sum["output_files"] = list(no_proc_sum["output_files"])
    summary_path.write_text(
        json.dumps(only_interim_sum, indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(ExportError, match="output_set_mismatch"):
        verify_published_outputs(summary_path)

    # allow_partial=True tường minh cho phép kiểm tra phần khai báo hiện có
    assert verify_published_outputs(summary_path, allow_partial=True).total_records == 1

    # 4. Parquet-only hợp lệ (không bật export_jsonl, bật export_parquet)
    data_path.write_bytes(data_bytes)
    parquet_path = processed_dir / "records_v1.parquet"
    try:
        import pyarrow.parquet as pq
    except ImportError:
        # Chỉ kiểm tra vai trò, dung lượng và checksum khi thiếu PyArrow.
        pq_bytes = b"checksum-only fixture"
        parquet_path.write_bytes(pq_bytes)
    else:
        # Fixture JSONL ở trên có đúng một ProcessedRecord.
        row = ProcessedRecord.model_validate_json(data_bytes)
        export_parquet([row], parquet_path)
        assert pq.read_table(parquet_path).to_pylist() == [row.model_dump(mode="json")]
        pq_bytes = parquet_path.read_bytes()
    pq_entry = {
        "artifact_name": parquet_path.name,
        "format": "parquet",
        "bytes": len(pq_bytes),
        "sha256": _sha256_bytes(pq_bytes),
    }

    pq_only_sum = json.loads(json.dumps(raw_sum))
    pq_only_sum["safe_config"]["export_jsonl"] = False
    pq_only_sum["safe_config"]["export_parquet"] = True
    pq_only_sum["output_files"] = [
        *no_proc_sum["output_files"],
        pq_entry,
    ]
    summary_path.write_text(json.dumps(pq_only_sum, indent=2) + "\n", encoding="utf-8")
    data_path.unlink()

    cfg_pq_only = load_config(
        tmp_repo / "configs" / "preprocessing.example.yaml",
        cli_overrides={"output": {"export_jsonl": False, "export_parquet": True}},
        repo_root=tmp_repo,
    )
    verified_pq_only = verify_published_outputs(summary_path)
    assert verified_pq_only.safe_config.export_parquet is True
    assert (
        verify_published_outputs(
            summary_path,
            interim_dir=interim_dir,
            config=cfg_pq_only,
            repo_root=tmp_repo,
        ).total_records
        == 1
    )

    # 5. Khai báo cả hai (export_jsonl=True, export_parquet=True) nhưng thiếu Parquet -> từ chối
    data_path.write_bytes(data_bytes)
    both_missing_pq = json.loads(json.dumps(raw_sum))
    both_missing_pq["safe_config"]["export_jsonl"] = True
    both_missing_pq["safe_config"]["export_parquet"] = True
    summary_path.write_text(
        json.dumps(both_missing_pq, indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(ExportError, match="output_set_mismatch"):
        verify_published_outputs(summary_path)

    # Đủ cả JSONL + Parquet -> passes cả khi có và không truyền config
    both_ok = json.loads(json.dumps(raw_sum))
    both_ok["safe_config"]["export_jsonl"] = True
    both_ok["safe_config"]["export_parquet"] = True
    both_ok["output_files"] = [*raw_sum["output_files"], pq_entry]
    summary_path.write_text(json.dumps(both_ok, indent=2) + "\n", encoding="utf-8")
    cfg_both = load_config(
        tmp_repo / "configs" / "preprocessing.example.yaml",
        cli_overrides={"output": {"export_jsonl": True, "export_parquet": True}},
        repo_root=tmp_repo,
    )
    assert verify_published_outputs(summary_path).total_records == 1
    assert (
        verify_published_outputs(
            summary_path,
            interim_dir=interim_dir,
            config=cfg_both,
            repo_root=tmp_repo,
        ).total_records
        == 1
    )

    # 6. Cross-platform alias trong SummaryReport dưới normcase POSIX (records_v1.jsonl vs RECORDS_V1.JSONL.)
    monkeypatch.setattr(os.path, "normcase", lambda s: s)
    dup_alias_sum = json.loads(json.dumps(both_ok))
    dup_alias_sum["output_files"][-1] = {
        "artifact_name": "RECORDS_V1.JSONL.",
        "format": "jsonl",
        "bytes": len(data_bytes),
        "sha256": _sha256_bytes(data_bytes),
    }
    summary_path.write_text(
        json.dumps(dup_alias_sum, indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(ExportError, match="duplicate_output_entry"):
        verify_published_outputs(summary_path)


def test_p1_verify_published_outputs_rejects_corrupt_parquet_when_pyarrow_installed(
    tmp_repo: Path,
) -> None:
    """8.1: Khi có PyArrow, file Parquet 24-byte hỏng vẫn bị từ chối (invalid_output_parquet) dù khớp checksum."""
    pytest.importorskip("pyarrow")
    cfg = _load_tmp_config(tmp_repo)
    processed_dir = tmp_repo / "data" / "processed"
    _interim_path, _meta_path, data_path, summary_path = _write_complete_output_fixture(
        tmp_repo, cfg
    )
    raw_sum = json.loads(summary_path.read_text(encoding="utf-8"))
    data_path.unlink()

    corrupt_pq = processed_dir / "records_v1.parquet"
    corrupt_bytes = b"PAR1" + b"\x00" * 16 + b"PAR1"
    corrupt_pq.write_bytes(corrupt_bytes)

    corrupt_sum = json.loads(json.dumps(raw_sum))
    corrupt_sum["safe_config"]["export_jsonl"] = False
    corrupt_sum["safe_config"]["export_parquet"] = True
    corrupt_sum["output_files"] = [
        *[e for e in raw_sum["output_files"] if e["artifact_name"] != data_path.name],
        {
            "artifact_name": corrupt_pq.name,
            "format": "parquet",
            "bytes": len(corrupt_bytes),
            "sha256": _sha256_bytes(corrupt_bytes),
        },
    ]
    summary_path.write_text(json.dumps(corrupt_sum, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(ExportError, match="invalid_output_parquet"):
        verify_published_outputs(summary_path)


def test_p1_rollback_multi_error_priority_and_cleanup_isolation(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_processed_record,
) -> None:
    """P1: Rollback ưu tiên khôi phục dữ liệu trước dọn tệp tạm/backup dư và cách ly từng lỗi."""
    cfg = _load_tmp_config(tmp_repo)
    interim_dir = tmp_repo / "data" / "interim"
    processed_dir = tmp_repo / "data" / "processed"
    interim_path, meta_path, data_path, summary_path = _write_complete_output_fixture(
        tmp_repo, cfg
    )
    old_interim = interim_path.read_bytes()
    old_meta = meta_path.read_bytes()
    old_data = data_path.read_bytes()
    old_summary = summary_path.read_bytes()

    q_new = _build_quality_record(
        f"{2:024d}", cfg, line_number=1, original_raw_text="Bản tin mới cho rollback."
    )
    dedup_new = deduplicate_quality_result(_build_quality_result([q_new]), cfg)
    summary_new = build_summary_report(dedup_new, cfg, [])

    real_replace = os.replace
    real_unlink = Path.unlink

    # 1. os.replace lỗi khi thay data_path ĐỒNG THỜI remaining_tmp.unlink lỗi -> dữ liệu cũ vẫn khôi phục nguyên vẹn
    def _fail_data_replace(src: Any, dst: Any) -> None:
        if Path(dst) == data_path and str(src).endswith(".tmp"):
            raise PermissionError("replace_data_denied")
        real_replace(src, dst)

    def _fail_tmp_unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.name.endswith(".tmp"):
            raise PermissionError("unlink_tmp_denied")
        real_unlink(self, *args, **kwargs)

    with StagedOutputPublisher([interim_dir, processed_dir]) as pub:
        pub.stage_jsonl([make_processed_record(f"{2:024d}")], interim_path)
        pub.stage_jsonl([make_processed_record(f"{2:024d}")], data_path)
        pub.stage_json_model(summary_new, summary_path, is_summary=True)
        monkeypatch.setattr(os, "replace", _fail_data_replace)
        monkeypatch.setattr(Path, "unlink", _fail_tmp_unlink)
        with pytest.raises(ExportError, match="publish_failed"):
            pub.publish()
    monkeypatch.undo()

    assert not (interim_dir / ".preprocessing.lock").exists()
    assert not (processed_dir / ".preprocessing.lock").exists()
    assert interim_path.read_bytes() == old_interim
    assert data_path.read_bytes() == old_data
    assert summary_path.read_bytes() == old_summary
    # Dọn các .tmp còn kẹt do PermissionError mô phỏng để chạy verify trọn bộ
    for tmp_left in list(interim_dir.glob("*.tmp")) + list(processed_dir.glob("*.tmp")):
        tmp_left.unlink()
    assert verify_published_outputs(summary_path).total_records == 1

    # 2. Lỗi khôi phục MỘT backup (summary restore lỗi), nhưng backup của data & interim VẪN phải được thử khôi phục
    def _fail_sum_replace_and_data_restore(src: Any, dst: Any) -> None:
        if Path(dst) == summary_path and str(src).endswith(".tmp"):
            raise PermissionError("replace_summary_denied")
        if Path(dst) == data_path and str(src).endswith(".bak"):
            raise PermissionError("restore_data_denied")
        real_replace(src, dst)

    with StagedOutputPublisher([interim_dir, processed_dir]) as pub:
        pub.stage_jsonl([make_processed_record(f"{2:024d}")], interim_path)
        pub.stage_jsonl([make_processed_record(f"{2:024d}")], data_path)
        pub.stage_json_model(summary_new, summary_path, is_summary=True)
        monkeypatch.setattr(os, "replace", _fail_sum_replace_and_data_restore)
        with pytest.raises(ExportError, match="publish_rollback_incomplete"):
            pub.publish()
    monkeypatch.undo()

    # interim_path (thay trước data_path) vẫn phải được khôi phục về old_interim dù restore data_path bị lỗi!
    assert interim_path.read_bytes() == old_interim
    assert not (interim_dir / ".preprocessing.lock").exists()
    assert not (processed_dir / ".preprocessing.lock").exists()
    bak_left = list(processed_dir.glob("*.bak"))
    assert len(bak_left) == 1 and bak_left[0].read_bytes() == old_data
    bak_left[0].unlink()
    data_path.write_bytes(old_data)
    meta_path.write_bytes(old_meta)
    assert verify_published_outputs(summary_path).total_records == 1

    # 3. post_publish_verify lỗi kết hợp cleanup .tmp lỗi -> giữ nguyên mã lỗi post_publish_verify và khôi phục trọn bộ
    def _verify_fail() -> None:
        raise ExportError("post_publish_verify_boom", "Verify failed intentionally.")

    with StagedOutputPublisher([interim_dir, processed_dir]) as pub:
        pub.stage_jsonl([make_processed_record(f"{2:024d}")], interim_path)
        pub.stage_jsonl([make_processed_record(f"{2:024d}")], data_path)
        pub.stage_json_model(summary_new, summary_path, is_summary=True)
        monkeypatch.setattr(Path, "unlink", _fail_tmp_unlink)
        with pytest.raises(ExportError, match="post_publish_verify_boom"):
            pub.publish(post_publish_verify=_verify_fail)
    monkeypatch.undo()

    assert interim_path.read_bytes() == old_interim
    assert data_path.read_bytes() == old_data
    assert summary_path.read_bytes() == old_summary
    assert not (interim_dir / ".preprocessing.lock").exists()
    assert not (processed_dir / ".preprocessing.lock").exists()
    for tmp_left in list(interim_dir.glob("*.tmp")) + list(processed_dir.glob("*.tmp")):
        tmp_left.unlink()

    # 4. cleanup_staged() độc lập: file .tmp đầu tiên lỗi unlink không ngăn dọn file .tmp thứ hai, và __exit__ không che lỗi chính
    fail_first_only = {"done": False}

    def _fail_first_tmp_unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.name.endswith(".tmp") and not fail_first_only["done"]:
            fail_first_only["done"] = True
            raise PermissionError("unlink_first_tmp_denied")
        real_unlink(self, *args, **kwargs)

    with (
        pytest.raises(RuntimeError, match="primary_caller_error"),
        StagedOutputPublisher([processed_dir]) as pub_exit,
    ):
        pub_exit.stage_jsonl([make_processed_record(f"{1:024d}")], data_path)
        pub_exit.stage_jsonl([make_processed_record(f"{2:024d}")], data_path)
        monkeypatch.setattr(Path, "unlink", _fail_first_tmp_unlink)
        raise RuntimeError("primary_caller_error")
    monkeypatch.undo()
    assert not (processed_dir / ".preprocessing.lock").exists()
    # Chỉ còn tối đa 1 .tmp bị lỗi unlink; file .tmp thứ hai phải đã bị xóa
    remaining_tmps = list(processed_dir.glob("*.tmp"))
    assert len(remaining_tmps) == 1
    remaining_tmps[0].unlink()
