"""Kiểm thử đơn vị, hồi quy, tích hợp và benchmark nhỏ cho `vov_data_preprocessing.deduplicator` (Bước 6).

Toàn bộ dữ liệu trong tệp kiểm thử này là dữ liệu tổng hợp trong bộ nhớ hoặc `tmp_path`,
tuyệt đối không đọc dữ liệu thật Giai đoạn 01, không gọi mạng và không ghi cache thật ra đĩa.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import random
import subprocess
import sys
import traceback
import unicodedata
from pathlib import Path
from typing import Any

import docx
import pytest
from datasketch import MinHash, MinHashLSH
from rapidfuzz import fuzz

from vov_data_preprocessing import deduplicator
from vov_data_preprocessing.config import (
    DeduplicationConfig,
    NormalizationConfig,
    PreprocessingConfig,
    load_config,
)
from vov_data_preprocessing.deduplicator import (
    DeduplicatedRecord,
    DeduplicationConfigError,
    DeduplicationContractError,
    DeduplicationResult,
    assign_clusters,
    assign_duplicate_clusters,
    build_minhash,
    compute_exact_hash,
    compute_exact_text_hash,
    deduplicate_quality_result,
    deduplicate_records,
    iter_candidate_pairs,
    make_shingles,
    select_dedup_source,
    verify_near_pair,
)
from vov_data_preprocessing.docx_extractor import (
    DocxOutcome,
    ExtractedDocxRecord,
    extract_manifest_docx_records,
)
from vov_data_preprocessing.io_manifest import load_and_verify_manifest
from vov_data_preprocessing.normalizer import (
    normalize_extraction_result,
    normalize_for_exact_match,
    normalize_for_near_match,
    normalize_record,
)
from vov_data_preprocessing.quality import (
    QualityAssessedRecord,
    QualityAssessmentResult,
    QualityDiagnostics,
    assess_normalization_result,
    assess_record_quality,
)
from vov_data_preprocessing.schemas import (
    FileStateSummary,
    FileVerificationState,
    ProcessedRecord,
    QualityFlag,
    make_record_id,
)

SAMPLE_SHA = "c" * 64
SAMPLE_MANIFEST_SHA = "d" * 64

TEXT_A = "Đài khí tượng dự báo mưa rào trên vùng núi phía Bắc vào đêm nay."
TEXT_B = (
    "Sáng nay, thành phố Hà Nội khai mạc ngày hội đọc sách tại thư viện trung tâm. "
    "Chương trình có sự tham gia của học sinh và giáo viên đến từ nhiều trường trên địa bàn."
)
TEXT_C = "Các đội tuyển bóng đá nữ bước vào vòng chung kết giải quốc gia."
TEXT_A2 = unicodedata.normalize("NFD", TEXT_A.upper().replace("DỰ", "  DỰ "))
TEXT_B2 = TEXT_B.replace(",", "").replace(".", "!")
EXPECTED_VOV_SHA256 = "e09fcdb2927b1316888ff5f3bd17d6b8ea9fe3e5125c3e2c25bfc83d0046ac5a"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _save_doc_bytes(doc: docx.document.Document) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_valid_docx_bytes(text: str) -> bytes:
    doc = docx.Document()
    for line in text.split("\n"):
        doc.add_paragraph(line)
    return _save_doc_bytes(doc)


def _make_empty_table_docx_bytes(rows: int = 2, cols: int = 2) -> bytes:
    doc = docx.Document()
    table = doc.add_table(rows=rows, cols=cols)
    for row in table.rows:
        for cell in row.cells:
            cell.text = ""
    return _save_doc_bytes(doc)


def _write_raw_asset(raw_dir: Path, rel_path: str, payload: bytes) -> dict[str, Any]:
    target = raw_dir / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    return {
        "path": rel_path,
        "bytes": len(payload),
        "sha256": _sha256_bytes(payload),
        "status": "ok",
        "note": None,
    }


def _make_manifest_line(
    local_key: str,
    *,
    title: str = "Bản tin tổng hợp",
    files: dict[str, Any] | None = None,
) -> str:
    payload = {
        "local_key": local_key,
        "title": title,
        "visible_cells": ["1", title, "Biên tập", "2026-01-15", "HOÀN THÀNH"],
        "files": files if files is not None else {},
    }
    return json.dumps(payload, ensure_ascii=False)


def _load_tmp_config(
    tmp_repo: Path,
    *,
    cli_overrides: dict[str, Any] | None = None,
) -> PreprocessingConfig:
    return load_config(
        tmp_repo / "configs" / "preprocessing.example.yaml",
        cli_overrides=cli_overrides,
        repo_root=tmp_repo,
    )


def _make_file_state(
    local_key: str,
    kind: str,
    *,
    present: bool = True,
    extraction_succeeded: bool | None = True,
    collector_status: str = "ok",
    error_code: str | None = None,
) -> FileVerificationState:
    if kind == "audio":
        ext_state = None
        rel = f"audio/{local_key}.mp3" if present else None
    else:
        ext_state = extraction_succeeded if present else None
        rel = f"{kind}/{local_key}.docx" if present else None

    if not present:
        return FileVerificationState(
            collector_status=collector_status,  # type: ignore[arg-type]
            relative_path=None,
            manifest_bytes=None,
            manifest_sha256=None,
            file_exists=False,
            actual_bytes=None,
            sha256_checked=False,
            integrity_passed=False,
            extraction_succeeded=None,
            error_code=error_code,
        )

    return FileVerificationState(
        collector_status=collector_status,  # type: ignore[arg-type]
        relative_path=rel,
        manifest_bytes=512,
        manifest_sha256=SAMPLE_SHA,
        file_exists=True,
        actual_bytes=512,
        sha256_checked=True,
        integrity_passed=True,
        extraction_succeeded=ext_state,
        error_code=error_code,
    )


def _build_quality_record(
    local_key: str,
    config: PreprocessingConfig,
    *,
    line_number: int = 1,
    title_raw: str = "Bản tin tổng hợp",
    original_raw_text: str | None = None,
    edited_raw_text: str | None = None,
    original_effective_text: str | None = None,
    edited_effective_text: str | None = None,
    original_outcome: DocxOutcome | None = None,
    edited_outcome: DocxOutcome | None = None,
    original_corrupt: bool = False,
    edited_corrupt: bool = False,
    initial_flags: list[QualityFlag] | None = None,
) -> QualityAssessedRecord:
    orig_flags: list[QualityFlag] = list(initial_flags or [])

    if original_corrupt:
        orig_state = _make_file_state(
            local_key,
            "original",
            present=True,
            extraction_succeeded=False,
            error_code="corrupt_zip",
        )
        orig_out: DocxOutcome = original_outcome or "corrupt"
        if QualityFlag.CORRUPT_ORIGINAL_DOCX not in orig_flags:
            orig_flags.append(QualityFlag.CORRUPT_ORIGINAL_DOCX)
        orig_raw_val = None
        orig_eff_val = None
    elif original_raw_text is not None:
        orig_state = _make_file_state(
            local_key, "original", present=True, extraction_succeeded=True
        )
        orig_out = original_outcome or "extracted"
        orig_raw_val = original_raw_text
        orig_eff_val = original_effective_text
    else:
        orig_state = _make_file_state(
            local_key,
            "original",
            present=False,
            extraction_succeeded=None,
            collector_status="unavailable",
        )
        orig_out = original_outcome or "skipped"
        if QualityFlag.UNAVAILABLE_ORIGINAL not in orig_flags:
            orig_flags.append(QualityFlag.UNAVAILABLE_ORIGINAL)
        orig_raw_val = None
        orig_eff_val = None

    if edited_corrupt:
        edited_state = _make_file_state(
            local_key,
            "edited",
            present=True,
            extraction_succeeded=False,
            error_code="corrupt_zip",
        )
        edited_out: DocxOutcome = edited_outcome or "corrupt"
        if QualityFlag.CORRUPT_EDITED_DOCX not in orig_flags:
            orig_flags.append(QualityFlag.CORRUPT_EDITED_DOCX)
        edited_raw_val = None
        edited_eff_val = None
    elif edited_raw_text is not None:
        edited_state = _make_file_state(
            local_key, "edited", present=True, extraction_succeeded=True
        )
        edited_out = edited_outcome or "extracted"
        edited_raw_val = edited_raw_text
        edited_eff_val = edited_effective_text
    else:
        edited_state = _make_file_state(
            local_key,
            "edited",
            present=False,
            extraction_succeeded=None,
            collector_status="unavailable",
        )
        edited_out = edited_outcome or "skipped"
        if QualityFlag.UNAVAILABLE_EDITED not in orig_flags:
            orig_flags.append(QualityFlag.UNAVAILABLE_EDITED)
        edited_raw_val = None
        edited_eff_val = None

    extracted = ExtractedDocxRecord(
        line_number=line_number,
        local_key=local_key,
        record_id=make_record_id(local_key),
        title_raw=title_raw,
        existing_category=None,
        existing_category_reason="disabled",
        original_file=orig_state,
        edited_file=edited_state,
        audio_file=_make_file_state(local_key, "audio", present=True),
        original_raw_text=orig_raw_val,
        original_effective_text=orig_eff_val,
        edited_raw_text=edited_raw_val,
        edited_effective_text=edited_eff_val,
        original_outcome=orig_out,
        edited_outcome=edited_out,
        original_skip_reason=(
            "collector_status_unavailable"
            if orig_state.collector_status == "unavailable"
            else None
        ),
        edited_skip_reason=(
            "collector_status_unavailable"
            if edited_state.collector_status == "unavailable"
            else None
        ),
        quality_flags=orig_flags,
    )
    normalized = normalize_record(extracted, config)
    return assess_record_quality(normalized, config)


def _to_processed_record(record: DeduplicatedRecord) -> ProcessedRecord:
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
        original_state=FileStateSummary(
            collector_status=record.original_file.collector_status,
            file_exists=record.original_file.file_exists,
            integrity_passed=record.original_file.integrity_passed,
            extraction_succeeded=record.original_file.extraction_succeeded,
        ),
        edited_state=FileStateSummary(
            collector_status=record.edited_file.collector_status,
            file_exists=record.edited_file.file_exists,
            integrity_passed=record.edited_file.integrity_passed,
            extraction_succeeded=record.edited_file.extraction_succeeded,
        ),
        audio_state=FileStateSummary(
            collector_status=record.audio_file.collector_status,
            file_exists=record.audio_file.file_exists,
            integrity_passed=record.audio_file.integrity_passed,
            extraction_succeeded=record.audio_file.extraction_succeeded,
        ),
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


def _build_ten_record_quality_batch(
    config: PreprocessingConfig,
) -> list[QualityAssessedRecord]:
    specs: list[
        tuple[int, str | None, str | None, str | None, DocxOutcome | None, bool]
    ] = [
        (1, TEXT_A, TEXT_B, None, None, False),
        (2, TEXT_A2, None, None, None, False),
        (3, TEXT_B, None, None, None, False),
        (4, None, TEXT_B, None, None, False),
        (5, TEXT_B2, None, None, None, False),
        (6, None, None, None, None, False),
        (7, " | \n | ", None, "", "empty", True),
        (8, "VOV", None, None, None, False),
        (9, "vov", None, None, None, False),
        (10, TEXT_C, TEXT_B, None, None, False),
    ]
    records: list[QualityAssessedRecord] = []
    for idx, orig, edited, orig_eff, orig_outcome, edited_corrupt in specs:
        key = f"{idx:024d}"
        records.append(
            _build_quality_record(
                key,
                config,
                line_number=idx,
                title_raw=f"Bản tin số {idx}",
                original_raw_text=orig,
                edited_raw_text=edited,
                original_effective_text=orig_eff,
                original_outcome=orig_outcome,
                edited_corrupt=edited_corrupt,
            )
        )
    return records


def _build_quality_result(
    records: list[QualityAssessedRecord],
    *,
    is_official_eligible: bool = True,
    manifest_status: str = "ok",
    manifest_completion_status: str = "official_complete",
    is_trial_run: bool = False,
    skip_sha256_used: bool = False,
    requires_reverification: bool = False,
    source_manifest_sha256: str | None = SAMPLE_MANIFEST_SHA,
) -> QualityAssessmentResult:
    both = sum(1 for r in records if r.pair_alignment_category == "both_usable")
    orig_only = sum(1 for r in records if r.pair_alignment_category == "original_only")
    edited_only = sum(1 for r in records if r.pair_alignment_category == "edited_only")
    neither = sum(1 for r in records if r.pair_alignment_category == "neither_usable")
    flagged = sum(1 for r in records if r.quality_flags)
    flag_counts: dict[QualityFlag, int] = {}
    for r in records:
        for flag in r.quality_flags:
            flag_counts[flag] = flag_counts.get(flag, 0) + 1

    return QualityAssessmentResult(
        manifest_status=manifest_status,  # type: ignore[arg-type]
        manifest_completion_status=manifest_completion_status,  # type: ignore[arg-type]
        is_trial_run=is_trial_run,
        skip_sha256_used=skip_sha256_used,
        is_official_eligible=is_official_eligible,
        requires_reverification=requires_reverification,
        source_manifest_sha256=source_manifest_sha256,
        records=records,
        diagnostics=QualityDiagnostics(
            total_records=len(records),
            both_usable_count=both,
            original_only_count=orig_only,
            edited_only_count=edited_only,
            neither_usable_count=neither,
            paired_metrics_count=both,
            records_with_flags_count=flagged,
            quality_flag_counts=flag_counts,
            is_trial_run=is_trial_run,
            skip_sha256_used=skip_sha256_used,
        ),
    )


def _build_thirty_appendix_texts() -> list[str]:
    base_texts = [
        "Sáng nay, thành phố Hà Nội khai mạc ngày hội đọc sách tại thư viện trung tâm. Chương trình có sự tham gia của học sinh và giáo viên đến từ nhiều trường trên địa bàn.",
        "Tuyến xe buýt mới từ nhà ga đến trung tâm thành phố sẽ hoạt động từ tuần sau. Hành khách có thể thanh toán bằng thẻ hoặc mua vé trực tiếp trên xe.",
        "Đội tuyển bóng đá nữ đã hoàn thành buổi tập cuối cùng trước trận chung kết diễn ra vào tối mai. Huấn luyện viên cho biết toàn đội đang có tinh thần tốt.",
        "Mưa lớn khiến nhiều tuyến đường tại khu vực miền núi bị chia cắt. Chính quyền địa phương đã bố trí lực lượng hướng dẫn người dân đi theo các tuyến đường khác.",
        "Giá lúa tại các tỉnh đồng bằng sông Cửu Long tăng nhẹ trong tuần qua. Nhiều hợp tác xã đã ký hợp đồng cung cấp gạo cho doanh nghiệp xuất khẩu trong nước.",
    ]
    variants: list[str] = []
    for idx, text in enumerate(base_texts):
        parts = text.split()
        alt = (
            text.replace("học sinh", "sinh viên")
            if idx == 0
            else " ".join(parts[:10] + ["mới"] + parts[10:])
        )
        variants += [
            text,
            alt,
            text.replace(".", "!"),
            text + " Chương trình tiếp tục vào ngày mai.",
            "Bản tin hôm nay. " + text,
            "Bản tin hôm nay. "
            + " ".join(parts[:9] + base_texts[(idx + 1) % 5].split()[9:]),
        ]
    return variants


# ==============================================================================
# 1. Bộ mẫu 10 bản ghi có đáp án cố định & Integration Steps 2 -> 3 -> 4 -> 5 -> 6
# ==============================================================================


def test_ten_record_golden_fixture_and_processed_record_compatibility(
    tmp_repo: Path,
) -> None:
    config = _load_tmp_config(tmp_repo)
    records = _build_ten_record_quality_batch(config)
    quality_result = _build_quality_result(records)

    dedup_result = deduplicate_quality_result(quality_result, config)
    assert isinstance(dedup_result, DeduplicationResult)
    assert len(dedup_result.records) == 10
    assert dedup_result.is_official_eligible is True

    expected_by_key = {
        f"{1:024d}": ("original", "dup_0001", 2, "exact"),
        f"{2:024d}": ("original", "dup_0001", 2, "exact"),
        f"{3:024d}": ("original", "dup_0002", 3, "near"),
        f"{4:024d}": ("edited", "dup_0002", 3, "near"),
        f"{5:024d}": ("original", "dup_0002", 3, "near"),
        f"{6:024d}": ("none", "dup_0003", 1, "unique"),
        f"{7:024d}": ("none", "dup_0004", 1, "unique"),
        f"{8:024d}": ("original", "dup_0005", 2, "exact"),
        f"{9:024d}": ("original", "dup_0005", 2, "exact"),
        f"{10:024d}": ("original", "dup_0006", 1, "unique"),
    }

    by_key = {rec.local_key: rec for rec in dedup_result.records}
    assert [rec.local_key for rec in dedup_result.records] == [
        rec.local_key for rec in records
    ]

    for key, (exp_src, exp_cid, exp_size, exp_type) in expected_by_key.items():
        rec = by_key[key]
        assert rec.dedup_source_variant == exp_src
        assert rec.duplicate_cluster_id == exp_cid
        assert rec.duplicate_cluster_size == exp_size
        assert rec.duplicate_match_type == exp_type
        processed = _to_processed_record(rec)
        assert processed.duplicate_cluster_id == exp_cid

    assert by_key[f"{8:024d}"].exact_text_hash == EXPECTED_VOV_SHA256
    assert by_key[f"{9:024d}"].exact_text_hash == EXPECTED_VOV_SHA256
    assert by_key[f"{6:024d}"].exact_text_hash is None
    assert by_key[f"{7:024d}"].exact_text_hash is None
    assert by_key[f"{1:024d}"].exact_text_hash == by_key[f"{2:024d}"].exact_text_hash
    assert by_key[f"{3:024d}"].exact_text_hash == by_key[f"{4:024d}"].exact_text_hash
    assert by_key[f"{3:024d}"].exact_text_hash != by_key[f"{5:024d}"].exact_text_hash
    assert (
        by_key[f"{1:024d}"].duplicate_cluster_id
        != by_key[f"{10:024d}"].duplicate_cluster_id
    )

    summary = dedup_result.summary
    assert summary.total_clusters == 6
    assert summary.singleton_clusters == 3
    assert summary.exact_clusters == 2
    assert summary.near_clusters == 1
    assert summary.records_in_multi_clusters == 7
    assert summary.empty_or_unusable_records == 2
    assert summary.cluster_size_histogram == {"1": 3, "2": 2, "3": 1}

    diag = dedup_result.diagnostics
    assert diag.total_records == 10
    assert diag.source_original_count == 7
    assert diag.source_edited_count == 1
    assert diag.source_none_count == 2
    assert diag.unique_exact_hashes_count == 5
    assert diag.pre_near_exact_multi_groups_count == 3
    assert diag.pre_near_records_in_exact_groups == 6
    assert diag.lsh_indexed_representatives == 4
    assert diag.lsh_skipped_empty_near_text == 0
    assert diag.lsh_skipped_too_short_representatives == 1
    assert diag.near_pairs_accepted >= 1
    assert diag.near_union_merges == 1
    assert diag.max_cluster_size == 3


def test_end_to_end_step2_to_step6_synthetic_pipeline(tmp_repo: Path) -> None:
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    manifest_lines: list[str] = []

    raw_specs: list[tuple[int, bytes | None, bytes | None]] = [
        (1, _make_valid_docx_bytes(TEXT_A), _make_valid_docx_bytes(TEXT_B)),
        (2, _make_valid_docx_bytes(TEXT_A2), None),
        (3, _make_valid_docx_bytes(TEXT_B), None),
        (4, None, _make_valid_docx_bytes(TEXT_B)),
        (5, _make_valid_docx_bytes(TEXT_B2), None),
        (6, None, None),
        (7, _make_empty_table_docx_bytes(), b"not-a-valid-zip-archive"),
        (8, _make_valid_docx_bytes("VOV"), None),
        (9, _make_valid_docx_bytes("vov"), None),
        (10, _make_valid_docx_bytes(TEXT_C), _make_valid_docx_bytes(TEXT_B)),
    ]

    for idx, orig_bytes, edited_bytes in raw_specs:
        key = f"{idx:024d}"
        files_entry: dict[str, Any] = {}
        if orig_bytes is not None:
            files_entry["original"] = _write_raw_asset(
                raw_dir, f"original/{key}.docx", orig_bytes
            )
        else:
            files_entry["original"] = {
                "path": None,
                "bytes": None,
                "sha256": None,
                "status": "unavailable",
                "note": None,
            }
        if edited_bytes is not None:
            files_entry["edited"] = _write_raw_asset(
                raw_dir, f"edited/{key}.docx", edited_bytes
            )
        else:
            files_entry["edited"] = {
                "path": None,
                "bytes": None,
                "sha256": None,
                "status": "unavailable",
                "note": None,
            }
        files_entry["audio"] = _write_raw_asset(
            raw_dir, f"audio/{key}.mp3", f"SYNTH_AUDIO_{idx}".encode("ascii")
        )
        manifest_lines.append(
            _make_manifest_line(key, title=f"Tin tổng hợp {idx}", files=files_entry)
        )

    (raw_dir / "manifest.jsonl").write_text(
        "\n".join(manifest_lines) + "\n", encoding="utf-8"
    )

    config = _load_tmp_config(tmp_repo)
    step2 = load_and_verify_manifest(config, repo_root=tmp_repo)
    step3 = extract_manifest_docx_records(step2, config, repo_root=tmp_repo)
    step4 = normalize_extraction_result(step3, config)
    step5 = assess_normalization_result(step4, config)
    step6 = deduplicate_quality_result(step5, config)

    assert step6.is_official_eligible is True
    assert step6.manifest_status == "ok"
    assert step6.manifest_completion_status == "official_complete"
    assert step6.is_trial_run is False
    assert step6.skip_sha256_used is False
    assert step6.requires_reverification is False
    assert step6.source_manifest_sha256 == step2.source_manifest_sha256
    assert len(step6.records) == 10

    by_key = {rec.local_key: rec for rec in step6.records}
    assert by_key[f"{1:024d}"].duplicate_cluster_id == "dup_0001"
    assert by_key[f"{2:024d}"].duplicate_cluster_id == "dup_0001"
    assert by_key[f"{3:024d}"].duplicate_cluster_id == "dup_0002"
    assert by_key[f"{4:024d}"].duplicate_cluster_id == "dup_0002"
    assert by_key[f"{5:024d}"].duplicate_cluster_id == "dup_0002"
    assert by_key[f"{6:024d}"].duplicate_cluster_id == "dup_0003"
    assert by_key[f"{7:024d}"].duplicate_cluster_id == "dup_0004"
    assert by_key[f"{8:024d}"].duplicate_cluster_id == "dup_0005"
    assert by_key[f"{9:024d}"].duplicate_cluster_id == "dup_0005"
    assert by_key[f"{10:024d}"].duplicate_cluster_id == "dup_0006"

    assert QualityFlag.EMPTY_ORIGINAL in by_key[f"{7:024d}"].quality_flags
    assert QualityFlag.CORRUPT_EDITED_DOCX in by_key[f"{7:024d}"].quality_flags
    assert QualityFlag.TOO_SHORT_ORIGINAL in by_key[f"{8:024d}"].quality_flags

    for rec in step6.records:
        processed = _to_processed_record(rec)
        assert processed.local_key == rec.local_key


# ==============================================================================
# 2. Exact Hash & Normalization Tests (Spec 6.2.3)
# ==============================================================================


def test_exact_hash_unicode_case_whitespace_punctuation_and_diacritics(
    tmp_repo: Path,
) -> None:
    expected_vov = hashlib.sha256(b"vov").hexdigest()
    assert compute_exact_text_hash("vov") == expected_vov == EXPECTED_VOV_SHA256
    assert compute_exact_hash("vov") == expected_vov

    nfd = unicodedata.normalize("NFD", "VOV\tHà\n\nNội!")
    nfc = unicodedata.normalize("NFC", "vov hà nội!")
    exact_nfd = normalize_for_exact_match(nfd)
    exact_nfc = normalize_for_exact_match(nfc)
    assert exact_nfd == "vov hà nội!"
    assert exact_nfc == "vov hà nội!"
    assert (
        compute_exact_text_hash(exact_nfd)
        == hashlib.sha256("vov hà nội!".encode()).hexdigest()
    )

    assert compute_exact_text_hash(
        normalize_for_exact_match("VOV!") or ""
    ) != compute_exact_text_hash(normalize_for_exact_match("VOV") or "")

    assert compute_exact_text_hash(
        normalize_for_exact_match("mưa rào") or ""
    ) != compute_exact_text_hash(normalize_for_exact_match("mua rao") or "")

    with pytest.raises(ValueError, match="non-empty"):
        compute_exact_text_hash("")
    with pytest.raises(ValueError, match="non-empty"):
        compute_exact_text_hash("   \t\n ")
    with pytest.raises(TypeError):
        compute_exact_text_hash(None)  # type: ignore[arg-type]

    cfg_strip = _load_tmp_config(
        tmp_repo,
        cli_overrides={"normalization": {"strip_punctuation_for_near_dedup": True}},
    )
    cfg_keep = _load_tmp_config(
        tmp_repo,
        cli_overrides={"normalization": {"strip_punctuation_for_near_dedup": False}},
    )
    rec_a = _build_quality_record(
        "000000000000000000000001", cfg_strip, original_raw_text="Tin mới: VOV!"
    )
    res_strip, _, _ = deduplicate_records([rec_a], cfg_strip)
    res_keep, _, _ = deduplicate_records([rec_a], cfg_keep)
    assert res_strip[0].exact_text_hash == res_keep[0].exact_text_hash
    assert (
        res_strip[0].exact_text_hash
        == hashlib.sha256("tin mới: vov!".encode()).hexdigest()
    )


# ==============================================================================
# 3. Shingle & Short-Text Policy Tests (Spec 6.2.4)
# ==============================================================================


def test_make_shingles_and_build_minhash_short_and_edge_cases(
    tmp_repo: Path,
) -> None:
    assert make_shingles("abcdef", 3) == {"abc", "bcd", "cde", "def"}
    assert make_shingles("aaaaa", 3) == {"aaa"}
    assert make_shingles("", 5) == set()
    assert make_shingles("abcd", 5) == set()
    assert make_shingles("abcde", 5) == {"abcde"}
    assert make_shingles("abcdef", 5) == {"abcde", "bcdef"}

    # Unicode NFC code-point slicing (không cắt trên byte UTF-8)
    assert make_shingles("đà lạt", 3) == {"đà ", "à l", " lạ", "lạt"}

    with pytest.raises(ValueError, match="empty shingle set"):
        build_minhash([], num_perm=128, seed=42)

    # Hai chuỗi ngắn khác nhau không bao giờ bị gộp vì chữ ký rỗng
    cfg_k5 = _load_tmp_config(tmp_repo)
    r1 = _build_quality_record(
        "000000000000000000000001", cfg_k5, line_number=1, original_raw_text="ab"
    )
    r2 = _build_quality_record(
        "000000000000000000000002", cfg_k5, line_number=2, original_raw_text="cd"
    )
    r_punct = _build_quality_record(
        "000000000000000000000003", cfg_k5, line_number=3, original_raw_text="!!!???"
    )
    r_punct_dup = _build_quality_record(
        "000000000000000000000004", cfg_k5, line_number=4, original_raw_text="!!!???"
    )
    out, summary, diag = deduplicate_records([r1, r2, r_punct, r_punct_dup], cfg_k5)
    assert out[0].duplicate_cluster_id != out[1].duplicate_cluster_id
    assert out[0].duplicate_match_type == "unique"
    assert out[1].duplicate_match_type == "unique"
    assert out[2].duplicate_cluster_id == out[3].duplicate_cluster_id
    assert out[2].duplicate_match_type == "exact"
    assert diag.lsh_skipped_empty_near_text == 1
    assert diag.lsh_skipped_too_short_representatives == 2
    assert diag.lsh_indexed_representatives == 0
    assert summary.exact_clusters == 1

    # Hai bản tin khác nhau có cùng tập shingle {"aaaaa"} vẫn phải qua RapidFuzz và bị từ chối
    r_5a = _build_quality_record(
        "000000000000000000000011", cfg_k5, line_number=1, original_raw_text="aaaaa"
    )
    r_10a = _build_quality_record(
        "000000000000000000000012", cfg_k5, line_number=2, original_raw_text="a" * 10
    )
    out_same_shingle, _, diag_same_shingle = deduplicate_records([r_5a, r_10a], cfg_k5)
    assert (
        out_same_shingle[0].duplicate_cluster_id
        != out_same_shingle[1].duplicate_cluster_id
    )
    assert diag_same_shingle.lsh_candidate_pairs_verified == 1
    assert diag_same_shingle.near_pairs_rejected == 1

    # Cấu hình k=3 cho len(N) in (k-1, k, k+1): k-1 bị bỏ qua, k và k+1 được index
    cfg_k3 = _load_tmp_config(
        tmp_repo, cli_overrides={"deduplication": {"shingle_size": 3}}
    )
    r_k3_short = _build_quality_record(
        "000000000000000000000020", cfg_k3, line_number=1, original_raw_text="xy"
    )
    r_k3_exact_k = _build_quality_record(
        "000000000000000000000021", cfg_k3, line_number=2, original_raw_text="abc"
    )
    r_k3_k_plus_1 = _build_quality_record(
        "000000000000000000000022", cfg_k3, line_number=3, original_raw_text="pqrs"
    )
    out_k3_lens, _, diag_k3_lens = deduplicate_records(
        [r_k3_short, r_k3_exact_k, r_k3_k_plus_1], cfg_k3
    )
    assert diag_k3_lens.lsh_skipped_too_short_representatives == 1
    assert diag_k3_lens.lsh_indexed_representatives == 2
    assert len({r.duplicate_cluster_id for r in out_k3_lens}) == 3

    # Cấu hình k=3 ghép được cụm near đủ Jaccard cao (8/9 = 0.889) và RapidFuzz >= 0.85
    r_k3_a = _build_quality_record(
        "000000000000000000000023",
        cfg_k3,
        line_number=1,
        original_raw_text="abcdefghij",
    )
    r_k3_b = _build_quality_record(
        "000000000000000000000024",
        cfg_k3,
        line_number=2,
        original_raw_text="abcdefghijk",
    )
    out_k3, _, diag_k3 = deduplicate_records([r_k3_a, r_k3_b], cfg_k3)
    assert diag_k3.lsh_indexed_representatives == 2
    assert out_k3[0].duplicate_cluster_id == out_k3[1].duplicate_cluster_id
    assert out_k3[0].duplicate_match_type == "near"


# ==============================================================================
# 4. Scorer Boundary, Transitivity & Config Override Tests (Spec 6.2.1)
# ==============================================================================


def test_verify_boundary_and_transitive_union_find_across_thresholds(
    tmp_repo: Path,
) -> None:
    s_a = "a" * 20
    s_b = "a" * 17 + "b" * 3
    s_c = "a" * 14 + "b" * 6

    score_ab = fuzz.ratio(s_a, s_b, processor=None) / 100.0
    score_bc = fuzz.ratio(s_b, s_c, processor=None) / 100.0
    score_ac = fuzz.ratio(s_a, s_c, processor=None) / 100.0
    assert score_ab == pytest.approx(0.85)
    assert score_bc == pytest.approx(0.85)
    assert score_ac == pytest.approx(0.70)

    keys = ["k1", "k2", "k3"]
    variants = {"k1": "original", "k2": "original", "k3": "original"}
    exact_texts = {"k1": s_a, "k2": s_b, "k3": s_c}
    exact_hashes = {k: compute_exact_text_hash(v) for k, v in exact_texts.items()}
    candidate_pairs = [("k1", "k2"), ("k2", "k3"), ("k1", "k3")]

    # Ngưỡng 0.85: AB và BC đạt (>=), AC bị loại (<), cả 3 cùng cụm near nhờ bắc cầu
    assign_85, summary_85, stats_85 = assign_clusters(
        keys,
        source_variant_by_key=variants,  # type: ignore[arg-type]
        exact_hash_by_key=exact_hashes,
        exact_text_by_key=exact_texts,
        candidate_pairs=candidate_pairs,
        verify_ratio=0.85,
    )
    assert {a.duplicate_cluster_id for a in assign_85.values()} == {"dup_0001"}
    assert {a.duplicate_match_type for a in assign_85.values()} == {"near"}
    assert summary_85.near_clusters == 1
    assert stats_85["lsh_candidate_pairs_verified"] == 3
    assert stats_85["near_pairs_accepted"] == 2
    assert stats_85["near_pairs_rejected"] == 1
    assert stats_85["near_union_merges"] == 2

    # Ngưỡng 0.80: cũng nối thành 1 cụm near
    assign_80, _, stats_80 = assign_clusters(
        keys,
        source_variant_by_key=variants,  # type: ignore[arg-type]
        exact_hash_by_key=exact_hashes,
        exact_text_by_key=exact_texts,
        candidate_pairs=candidate_pairs,
        verify_ratio=0.80,
    )
    assert {a.duplicate_cluster_id for a in assign_80.values()} == {"dup_0001"}
    assert stats_80["near_pairs_accepted"] == 2

    # Ngưỡng 0.90: toàn bộ 3 cạnh bị loại -> 3 singleton unique
    assign_90, summary_90, stats_90 = assign_clusters(
        keys,
        source_variant_by_key=variants,  # type: ignore[arg-type]
        exact_hash_by_key=exact_hashes,
        exact_text_by_key=exact_texts,
        candidate_pairs=candidate_pairs,
        verify_ratio=0.90,
    )
    assert {a.duplicate_match_type for a in assign_90.values()} == {"unique"}
    assert summary_90.singleton_clusters == 3
    assert stats_90["near_pairs_rejected"] == 3
    assert stats_90["near_union_merges"] == 0

    # Tam giác có cả 3 cạnh đạt: accepted=3 nhưng union_merges=2
    s_b_close = "a" * 19 + "b"
    s_c_close = "a" * 19 + "c"
    tri_texts = {"k1": s_a, "k2": s_b_close, "k3": s_c_close}
    tri_hashes = {k: compute_exact_text_hash(v) for k, v in tri_texts.items()}
    _, _, tri_stats = assign_clusters(
        keys,
        source_variant_by_key=variants,  # type: ignore[arg-type]
        exact_hash_by_key=tri_hashes,
        exact_text_by_key=tri_texts,
        candidate_pairs=candidate_pairs,
        verify_ratio=0.85,
    )
    assert tri_stats["near_pairs_accepted"] == 3
    assert tri_stats["near_union_merges"] == 2

    # Kiểm tra qua assign_duplicate_clusters với config đổi ngưỡng
    dedup_cfg_90 = DeduplicationConfig(near_dup_verify_ratio=0.90, shingle_size=3)
    norm_cfg = NormalizationConfig(strip_punctuation_for_near_dedup=True)
    skeleton_res = assign_duplicate_clusters(
        [("k1", s_a, None), ("k2", s_b, None), ("k3", s_c, None)],
        dedup_cfg=dedup_cfg_90,
        norm_cfg=norm_cfg,
        seed=42,
    )
    assert all(v.duplicate_match_type == "unique" for v in skeleton_res.values())


# ==============================================================================
# 5. Real LSH Punctuation Trap (Spec 6.2.2)
# ==============================================================================


def test_real_lsh_punctuation_trap_verifies_on_exact_not_near(
    tmp_repo: Path,
) -> None:
    config = _load_tmp_config(tmp_repo)
    r1 = _build_quality_record(
        "000000000000000000000001",
        config,
        line_number=1,
        original_raw_text="thời tiết",
    )
    r2 = _build_quality_record(
        "000000000000000000000002",
        config,
        line_number=2,
        original_raw_text="thời!!!!!!!! tiết",
    )
    assert normalize_for_near_match("thời tiết", strip_punctuation=True) == (
        normalize_for_near_match("thời!!!!!!!! tiết", strip_punctuation=True)
    )
    expected_ratio = (
        fuzz.ratio("thời tiết", "thời!!!!!!!! tiết", processor=None) / 100.0
    )
    assert expected_ratio == pytest.approx(18 / 26, rel=1e-6)
    assert expected_ratio < 0.85

    out, summary, diag = deduplicate_records([r1, r2], config)
    assert diag.lsh_indexed_representatives == 2
    assert diag.lsh_candidate_pairs_verified == 1
    assert diag.near_pairs_accepted == 0
    assert diag.near_pairs_rejected == 1
    assert summary.singleton_clusters == 2
    assert out[0].duplicate_cluster_id != out[1].duplicate_cluster_id
    assert out[0].duplicate_match_type == "unique"
    assert out[1].duplicate_match_type == "unique"


# ==============================================================================
# 6. Representative Policy, Tables & Research Limitation (Spec 4.1 & 6.2.5)
# ==============================================================================


def test_representative_policy_tables_flags_and_research_limitation(
    tmp_repo: Path,
) -> None:
    config = _load_tmp_config(tmp_repo)

    # 1. Fallback sang edited khi original hỏng/rỗng; giữ original nếu original hợp lệ dù ngắn/lặp
    r_edited_fallback = _build_quality_record(
        "000000000000000000000001",
        config,
        line_number=1,
        original_corrupt=True,
        edited_raw_text=TEXT_A,
    )
    r_orig_short_flagged = _build_quality_record(
        "000000000000000000000002",
        config,
        line_number=2,
        original_raw_text="tin tin tin tin",
        edited_raw_text=TEXT_A,
    )
    assert QualityFlag.TOO_SHORT_ORIGINAL in r_orig_short_flagged.quality_flags
    assert QualityFlag.HIGH_REPETITION_ORIGINAL in r_orig_short_flagged.quality_flags

    # Giới hạn nghiên cứu: cùng edited TEXT_B nhưng original khác nhau (TEXT_A vs TEXT_C) -> không gộp
    r_diff_orig_1 = _build_quality_record(
        "000000000000000000000003",
        config,
        line_number=3,
        title_raw="Cùng tiêu đề giả lập",
        original_raw_text=TEXT_A,
        edited_raw_text=TEXT_B,
    )
    r_diff_orig_2 = _build_quality_record(
        "000000000000000000000004",
        config,
        line_number=4,
        title_raw="Cùng tiêu đề giả lập",
        original_raw_text=TEXT_C,
        edited_raw_text=TEXT_B,
    )

    # Cùng 12 ký tự đầu của local_key nhưng nội dung khác nhau -> cụm độc lập
    r_prefix_1 = _build_quality_record(
        "sharedprefix000000000001",
        config,
        line_number=5,
        original_raw_text="Bản tin nông nghiệp đồng bằng sông Hồng.",
    )
    r_prefix_2 = _build_quality_record(
        "sharedprefix000000000002",
        config,
        line_number=6,
        original_raw_text="Giải bóng chuyền nữ quốc tế cúp truyền hình.",
    )

    out, _, _ = deduplicate_records(
        [
            r_edited_fallback,
            r_orig_short_flagged,
            r_diff_orig_1,
            r_diff_orig_2,
            r_prefix_1,
            r_prefix_2,
        ],
        config,
    )
    assert out[0].dedup_source_variant == "edited"
    assert out[1].dedup_source_variant == "original"
    assert out[2].duplicate_cluster_id != out[3].duplicate_cluster_id
    assert out[4].duplicate_cluster_id != out[5].duplicate_cluster_id
    assert out[0].duplicate_cluster_id == out[2].duplicate_cluster_id
    assert out[0].duplicate_match_type == "exact"

    # 2. Bảng có chữ với separator khác nhau vẫn khớp exact qua effective_basic_text;
    # bảng toàn ô trống -> none; dấu "|" thật trong văn bản vẫn giữ nguyên.
    cfg_sep_pipe = _load_tmp_config(
        tmp_repo, cli_overrides={"normalization": {"table_cell_separator": " | "}}
    )
    cfg_sep_tab = _load_tmp_config(
        tmp_repo, cli_overrides={"normalization": {"table_cell_separator": " || "}}
    )
    r_table_1 = _build_quality_record(
        "000000000000000000000010",
        cfg_sep_pipe,
        line_number=1,
        original_raw_text="Mục | Giá\nLúa | 8000",
        original_effective_text="Mục\nGiá\nLúa\n8000",
    )
    r_table_2 = _build_quality_record(
        "000000000000000000000011",
        cfg_sep_tab,
        line_number=2,
        original_raw_text="Mục || Giá\nLúa || 8000",
        original_effective_text="Mục\nGiá\nLúa\n8000",
    )
    r_empty_tbl = _build_quality_record(
        "000000000000000000000012",
        cfg_sep_pipe,
        line_number=3,
        original_raw_text=" | \n | ",
        original_effective_text="",
        original_outcome="empty",
    )
    r_real_pipe_1 = _build_quality_record(
        "000000000000000000000013",
        cfg_sep_pipe,
        line_number=4,
        original_raw_text="Mã | A",
        original_effective_text="Mã | A",
    )
    r_real_pipe_2 = _build_quality_record(
        "000000000000000000000014",
        cfg_sep_pipe,
        line_number=5,
        original_raw_text="Mã A",
        original_effective_text="Mã A",
    )

    out_tbl, _, _ = deduplicate_records(
        [r_table_1, r_table_2, r_empty_tbl, r_real_pipe_1, r_real_pipe_2],
        cfg_sep_pipe,
    )
    assert out_tbl[0].exact_text_hash == out_tbl[1].exact_text_hash
    assert out_tbl[0].duplicate_cluster_id == out_tbl[1].duplicate_cluster_id
    assert out_tbl[2].dedup_source_variant == "none"
    assert out_tbl[2].exact_text_hash is None
    assert out_tbl[3].exact_text_hash != out_tbl[4].exact_text_hash


# ==============================================================================
# 7. Determinism, Shuffles, PYTHONHASHSEED, Edge Batches & Contract Errors (Spec 6.2.6)
# ==============================================================================


def test_determinism_ten_shuffles_reverse_and_no_input_mutation(
    tmp_repo: Path,
) -> None:
    config = _load_tmp_config(tmp_repo)
    base_records = _build_ten_record_quality_batch(config)
    before_dumps = [rec.model_dump() for rec in base_records]

    base_out, base_summary, base_diag = deduplicate_records(base_records, config)
    assert [rec.model_dump() for rec in base_records] == before_dumps

    expected_mapping = {
        rec.local_key: (
            rec.dedup_source_variant,
            rec.exact_text_hash,
            rec.duplicate_cluster_id,
            rec.duplicate_cluster_size,
            rec.duplicate_match_type,
        )
        for rec in base_out
    }

    orderings: list[list[QualityAssessedRecord]] = [list(reversed(base_records))]
    for seed in range(10):
        shuffled = list(base_records)
        random.Random(seed).shuffle(shuffled)
        orderings.append(shuffled)

    for ordered in orderings:
        out, summary, diag = deduplicate_records(ordered, config)
        assert [r.local_key for r in out] == [r.local_key for r in ordered]
        assert summary == base_summary
        assert diag == base_diag
        for rec in out:
            assert (
                rec.dedup_source_variant,
                rec.exact_text_hash,
                rec.duplicate_cluster_id,
                rec.duplicate_cluster_size,
                rec.duplicate_match_type,
            ) == expected_mapping[rec.local_key]

    # Đảo thứ tự và chiều cạnh khi truyền trực tiếp vào assign_clusters
    keys = ["k1", "k2", "k3", "k4"]
    exact_texts = {
        "k1": "a" * 20,
        "k2": "a" * 17 + "b" * 3,
        "k3": "a" * 14 + "b" * 6,
        "k4": "x" * 20,
    }
    hashes = {k: compute_exact_text_hash(v) for k, v in exact_texts.items()}
    variants = {k: "original" for k in keys}
    a1, s1, _ = assign_clusters(
        keys,
        source_variant_by_key=variants,  # type: ignore[arg-type]
        exact_hash_by_key=hashes,
        exact_text_by_key=exact_texts,
        candidate_pairs=[("k1", "k2"), ("k2", "k3")],
        verify_ratio=0.85,
    )
    a2, s2, _ = assign_clusters(
        list(reversed(keys)),
        source_variant_by_key=variants,  # type: ignore[arg-type]
        exact_hash_by_key=hashes,
        exact_text_by_key=exact_texts,
        candidate_pairs=[("k3", "k2"), ("k2", "k1")],
        verify_ratio=0.85,
    )
    assert a1 == a2
    assert s1 == s2


def test_determinism_across_pythonhashseed(tmp_repo: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent.parent
    script = (
        "import json; "
        "from vov_data_preprocessing.config import DeduplicationConfig, NormalizationConfig; "
        "from vov_data_preprocessing.deduplicator import assign_duplicate_clusters; "
        "items = ["
        "('k1', 'Đài khí tượng dự báo mưa rào trên vùng núi phía Bắc vào đêm nay.', None),"
        "('k2', 'Sáng nay, thành phố Hà Nội khai mạc ngày hội đọc sách tại thư viện trung tâm. Chương trình có sự tham gia của học sinh và giáo viên đến từ nhiều trường trên địa bàn.', None),"
        "('k3', None, 'Sáng nay thành phố Hà Nội khai mạc ngày hội đọc sách tại thư viện trung tâm! Chương trình có sự tham gia của học sinh và giáo viên đến từ nhiều trường trên địa bàn!'),"
        "('k4', None, None),"
        "]; "
        "res = assign_duplicate_clusters(items, dedup_cfg=DeduplicationConfig(), norm_cfg=NormalizationConfig(), seed=42); "
        "print(json.dumps({k: vars(v) for k, v in res.items()}, sort_keys=True))"
    )

    outputs: list[str] = []
    for hash_seed in ("1", "999"):
        env = os.environ.copy()
        env["PYTHONHASHSEED"] = hash_seed
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.append(proc.stdout.strip())
    assert outputs[0] == outputs[1]


def test_edge_batches_empty_single_all_none_all_exact_and_duplicate_keys(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _load_tmp_config(tmp_repo)

    # 0 record
    out0, sum0, diag0 = deduplicate_records([], config)
    assert out0 == []
    assert sum0.total_clusters == 0
    assert sum0.cluster_size_histogram == {}
    assert diag0.max_cluster_size == 0

    # 1 record
    r1 = _build_quality_record(
        "000000000000000000000001", config, original_raw_text=TEXT_A
    )
    out1, sum1, diag1 = deduplicate_records([r1], config)
    assert len(out1) == 1
    assert out1[0].duplicate_cluster_id == "dup_0001"
    assert out1[0].duplicate_match_type == "unique"
    assert sum1.singleton_clusters == 1
    assert diag1.max_cluster_size == 1

    # Tất cả none
    none_recs = [
        _build_quality_record(f"{i:024d}", config, line_number=i) for i in range(1, 4)
    ]
    out_none, sum_none, diag_none = deduplicate_records(none_recs, config)
    assert len({r.duplicate_cluster_id for r in out_none}) == 3
    assert sum_none.empty_or_unusable_records == 3
    assert sum_none.singleton_clusters == 3
    assert diag_none.unique_exact_hashes_count == 0
    assert diag_none.lsh_indexed_representatives == 0

    # Tất cả exact: chỉ có 1 đại diện -> verify_near_pair gọi đúng 0 lần
    verify_calls = 0
    orig_verify = deduplicator.verify_near_pair

    def _spy_verify(*args: Any, **kwargs: Any) -> tuple[bool, float]:
        nonlocal verify_calls
        verify_calls += 1
        return orig_verify(*args, **kwargs)

    monkeypatch.setattr(deduplicator, "verify_near_pair", _spy_verify)
    exact_recs = [
        _build_quality_record(
            f"{i:024d}", config, line_number=i, original_raw_text=TEXT_A
        )
        for i in range(1, 5)
    ]
    out_exact, sum_exact, diag_exact = deduplicate_records(exact_recs, config)
    assert verify_calls == 0
    assert diag_exact.lsh_candidate_pairs_verified == 0
    assert sum_exact.exact_clusters == 1
    assert sum_exact.cluster_size_histogram == {"4": 1}
    assert {r.duplicate_cluster_id for r in out_exact} == {"dup_0001"}

    # Trùng local_key -> DeduplicationContractError kèm hai số dòng và không lộ key
    dup_key = "000000000000000000000099"
    d1 = _build_quality_record(dup_key, config, line_number=3, original_raw_text=TEXT_A)
    d2 = _build_quality_record(dup_key, config, line_number=8, original_raw_text=TEXT_C)
    with pytest.raises(DeduplicationContractError) as exc_info:
        deduplicate_records([d1, d2], config)
    msg = str(exc_info.value)
    assert "8" in msg and "3" in msg
    assert dup_key not in msg


def test_upstream_contract_mismatches_raise_clean_error(tmp_repo: Path) -> None:
    config = _load_tmp_config(tmp_repo)
    valid = _build_quality_record(
        "000000000000000000000001", config, line_number=4, original_raw_text=TEXT_A
    )

    bad_cat = valid.model_copy(
        update={
            "pair_alignment_category": "edited_only",
            "has_paired_transcripts": False,
        }
    )
    with pytest.raises(DeduplicationContractError, match="Line 4"):
        select_dedup_source(bad_cat)

    bad_id = QualityAssessedRecord.model_construct(
        **{**valid.model_dump(), "record_id": "rec_wrong"}
    )
    with pytest.raises(DeduplicationContractError, match="Line 4"):
        select_dedup_source(bad_id)


# ==============================================================================
# 8. Run Status, Iterator Error, Zero I/O, Privacy & Spy (Spec 6.2.7)
# ==============================================================================


def test_run_eligibility_propagation_and_iterator_error(tmp_repo: Path) -> None:
    config = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(config)

    # Trial limit -> giữ is_trial_run=True và is_official_eligible=False
    trial_qr = _build_quality_result(
        recs,
        is_official_eligible=False,
        manifest_status="ok",
        manifest_completion_status="trial_scope_ok",
        is_trial_run=True,
        skip_sha256_used=False,
    )
    trial_res = deduplicate_quality_result(trial_qr, config)
    assert trial_res.is_trial_run is True
    assert trial_res.is_official_eligible is False

    # Trial skip_sha256 -> không thể nâng thành official
    skip_qr = _build_quality_result(
        recs,
        is_official_eligible=True,
        manifest_status="ok",
        manifest_completion_status="official_complete",
        is_trial_run=True,
        skip_sha256_used=True,
    )
    skip_res = deduplicate_quality_result(skip_qr, config)
    assert skip_res.is_official_eligible is False

    # Incomplete / requires_reverification / thiếu hash -> is_official_eligible=False
    for kwargs in (
        {"manifest_status": "incomplete", "manifest_completion_status": "incomplete"},
        {"requires_reverification": True},
        {"source_manifest_sha256": None},
    ):
        qr = _build_quality_result(recs, is_official_eligible=True, **kwargs)  # type: ignore[arg-type]
        res = deduplicate_quality_result(qr, config)
        assert res.is_official_eligible is False

    # Lỗi ở cuối iterator phải truyền lên nguyên vẹn
    def _failing_iter():
        yield recs[0]
        yield recs[1]
        raise RuntimeError("iterator_tail_failure")

    with pytest.raises(RuntimeError, match="iterator_tail_failure"):
        deduplicate_records(_failing_iter(), config)


def test_zero_file_io_privacy_and_no_all_pairs_comparison(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    config = _load_tmp_config(tmp_repo)
    sentinel_text = "Nội dung mật SENTINEL_TRANSCRIPT_9988"
    sentinel_title = "Tiêu đề mật SENTINEL_TITLE_7766"
    sentinel_key = "SENTINEL_KEY_5544332211"

    r1 = _build_quality_record(
        sentinel_key,
        config,
        line_number=2,
        title_raw=sentinel_title,
        original_raw_text=sentinel_text,
    )
    r2 = _build_quality_record(
        sentinel_key,
        config,
        line_number=5,
        title_raw=sentinel_title,
        original_raw_text=sentinel_text,
    )

    def _forbid_io(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Step 6 must never open files or parse DOCX.")

    monkeypatch.setattr(Path, "open", _forbid_io)
    monkeypatch.setattr(docx, "Document", _forbid_io)

    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(DeduplicationContractError) as exc_info,
    ):
        deduplicate_records([r1, r2], config)

    tb_text = "".join(
        traceback.format_exception(
            type(exc_info.value), exc_info.value, exc_info.value.__traceback__
        )
    )
    combined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    for sensitive in (sentinel_text, sentinel_title, sentinel_key):
        assert sensitive not in str(exc_info.value)
        assert sensitive not in tb_text
        assert sensitive not in combined_logs

    # Spy chứng minh không so sánh mọi cặp khi các văn bản khác hẳn nhau
    verify_calls = 0
    orig_verify = deduplicator.verify_near_pair

    def _spy_verify(*args: Any, **kwargs: Any) -> tuple[bool, float]:
        nonlocal verify_calls
        verify_calls += 1
        return orig_verify(*args, **kwargs)

    monkeypatch.setattr(deduplicator, "verify_near_pair", _spy_verify)
    unrelated = [
        _build_quality_record(
            f"{i:024d}",
            config,
            line_number=i,
            original_raw_text=(
                f"Chủ đề độc lập số {i} với nội dung hoàn toàn riêng biệt "
                + (
                    "alpha beta gamma delta epsilon "
                    if i % 2 == 0
                    else "một hai ba bốn năm sáu "
                )
                + f"kết thúc bản tin {chr(65 + i) * 6}."
            ),
        )
        for i in range(1, 9)
    ]
    out_unrel, _, _ = deduplicate_records(unrelated, config)
    assert len(out_unrel) == 8
    total_pairs = 8 * 7 // 2
    assert verify_calls < total_pairs


# ==============================================================================
# 9. Infeasible LSH Config & Seed/NumPerm Tests (Spec 6.2.8)
# ==============================================================================


def test_infeasible_lsh_config_and_alternative_seed_num_perm(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_impossible_1 = _load_tmp_config(
        tmp_repo, cli_overrides={"deduplication": {"near_dup_lsh_threshold": 1.0}}
    )
    with pytest.raises(DeduplicationConfigError, match="MinHashLSH"):
        deduplicate_records([], cfg_impossible_1)

    cfg_impossible_2 = _load_tmp_config(
        tmp_repo,
        cli_overrides={
            "deduplication": {"num_perm": 16, "near_dup_lsh_threshold": 0.99999}
        },
    )
    with pytest.raises(DeduplicationConfigError, match="MinHashLSH"):
        deduplicate_records([], cfg_impossible_2)

    cfg_bad_seed = _load_tmp_config(tmp_repo, cli_overrides={"seed": 2**32})
    with pytest.raises(DeduplicationConfigError, match="MinHash"):
        deduplicate_records([], cfg_bad_seed)

    # Mock MinHashLSH ném lỗi khởi tạo có kiểm soát
    def _broken_lsh(*args: Any, **kwargs: Any) -> MinHashLSH:
        raise ValueError("forced_lsh_failure")

    monkeypatch.setattr(deduplicator, "MinHashLSH", _broken_lsh)
    cfg_ok = _load_tmp_config(tmp_repo)
    with pytest.raises(DeduplicationConfigError, match="forced_lsh_failure"):
        deduplicate_records([], cfg_ok)
    monkeypatch.undo()

    # Nhánh num_perm và seed hợp lệ khác
    cfg_alt = _load_tmp_config(
        tmp_repo, cli_overrides={"seed": 123, "deduplication": {"num_perm": 64}}
    )
    recs = _build_ten_record_quality_batch(cfg_alt)
    out_alt, summary_alt, _ = deduplicate_records(recs, cfg_alt)
    assert len(out_alt) == 10
    assert summary_alt.total_clusters >= 1


# ==============================================================================
# 10. Đánh giá khả năng bỏ sót LSH: Character 5-gram vs Word 5-gram (Spec 7 & Phụ lục)
# ==============================================================================


def _word_shingles_5(near_text: str) -> set[str]:
    tokens = near_text.split()
    if len(tokens) < 5:
        return set()
    return {" ".join(tokens[i : i + 5]) for i in range(len(tokens) - 4)}


def test_thirty_synthetic_texts_lsh_recall_char_vs_word_5gram(
    tmp_repo: Path,
) -> None:
    config = _load_tmp_config(tmp_repo)
    texts = _build_thirty_appendix_texts()
    assert len(texts) == 30

    exact_texts = [normalize_for_exact_match(t) or "" for t in texts]
    near_texts = [
        normalize_for_near_match(t, strip_punctuation=True) or "" for t in texts
    ]
    hashes = [compute_exact_text_hash(e) for e in exact_texts]
    assert len(set(hashes)) == 30

    keys = [f"{idx:024d}" for idx in range(30)]
    all_pairs = [(i, j) for i in range(30) for j in range(i + 1, 30)]
    assert len(all_pairs) == 435

    ground_truth: set[tuple[str, str]] = set()
    for i, j in all_pairs:
        passed, _ = verify_near_pair(
            exact_texts[i],
            exact_texts[j],
            verify_ratio=config.deduplication.near_dup_verify_ratio,
        )
        if passed:
            ground_truth.add((keys[i], keys[j]))
    assert len(ground_truth) == 53

    # 1. Character 5-gram qua hàm production iter_candidate_pairs
    char_stats: dict[str, int] = {}
    char_candidates = set(
        iter_candidate_pairs(
            list(zip(keys, near_texts, strict=True)),
            shingle_size=config.deduplication.shingle_size,
            num_perm=config.deduplication.num_perm,
            lsh_threshold=config.deduplication.near_dup_lsh_threshold,
            seed=config.seed,
            stats=char_stats,
        )
    )
    assert char_stats["indexed"] == 30
    assert char_stats["skipped_too_short"] == 0

    # 2. Word 5-gram (giữ cố định seed, num_perm, threshold, scorer trên E)
    word_lsh = MinHashLSH(
        threshold=config.deduplication.near_dup_lsh_threshold,
        num_perm=config.deduplication.num_perm,
    )
    word_candidates: set[tuple[str, str]] = set()
    word_indexed = 0
    for key, near_text in zip(keys, near_texts, strict=True):
        w_shingles = _word_shingles_5(near_text)
        assert len(w_shingles) >= 1
        mh = MinHash(num_perm=config.deduplication.num_perm, seed=config.seed)
        mh.update_batch([s.encode("utf-8") for s in sorted(w_shingles)])
        for match_key in sorted(set(word_lsh.query(mh))):
            if match_key != key:
                pair = (key, match_key) if key < match_key else (match_key, key)
                word_candidates.add(pair)
        word_lsh.insert(key, mh)
        word_indexed += 1
    assert word_indexed == 30

    total_p = len(all_pairs)
    for label, candidates in (
        ("char_5gram", char_candidates),
        ("word_5gram", word_candidates),
    ):
        true_positives = candidates & ground_truth
        missed = ground_truth - candidates
        rejected = candidates - ground_truth
        assert len(true_positives) + len(missed) == len(ground_truth), label
        assert len(true_positives) + len(rejected) == len(candidates), label
        recall = len(true_positives) / len(ground_truth)
        reduction = 1.0 - (len(candidates) / total_p)
        assert 0.0 <= recall <= 1.0
        assert 0.0 <= reduction <= 1.0

    # Kiểm chứng định tính: Char 5-gram đạt recall cao hơn Word 5-gram trên bộ biến đổi này
    assert len(char_candidates & ground_truth) >= len(word_candidates & ground_truth)


# ==============================================================================
# 11. P1 Regression Tests: Run-Level Consistency, Official Eligibility & P2 Streaming
# ==============================================================================


def test_p1_valid_official_and_empty_batch_eligibility(tmp_repo: Path) -> None:
    cfg_official = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(cfg_official)
    qr_official = _build_quality_result(recs)
    res_official = deduplicate_quality_result(qr_official, cfg_official)
    assert res_official.is_official_eligible is True
    assert res_official.summary.total_clusters == 6
    assert res_official.summary.cluster_size_histogram == {"1": 3, "2": 2, "3": 1}

    # Batch rỗng hợp lệ
    qr_empty = _build_quality_result([])
    res_empty_official = deduplicate_quality_result(qr_empty, cfg_official)
    assert res_empty_official.is_official_eligible is True
    assert res_empty_official.summary.total_clusters == 0
    assert res_empty_official.summary.cluster_size_histogram == {}

    cfg_trial = _load_tmp_config(tmp_repo, cli_overrides={"runtime": {"limit": 5}})
    res_empty_trial = deduplicate_quality_result(qr_empty, cfg_trial)
    assert res_empty_trial.is_official_eligible is False


def test_p1_missing_or_extra_record_raises_contract_error(tmp_repo: Path) -> None:
    config = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(config)
    qr = _build_quality_result(recs)

    # Thiếu 1 record nhưng giữ nguyên diagnostics (total_records=10)
    missing_qr = qr.model_copy(update={"records": recs[:-1]})
    with pytest.raises(DeduplicationContractError, match="total_records"):
        deduplicate_quality_result(missing_qr, config)

    # Thừa 1 record nhưng giữ nguyên diagnostics (total_records=10)
    extra_rec = _build_quality_record(
        f"{11:024d}",
        config,
        line_number=11,
        original_raw_text=TEXT_C,
    )
    extra_qr = qr.model_copy(update={"records": [*recs, extra_rec]})
    with pytest.raises(DeduplicationContractError, match="total_records"):
        deduplicate_quality_result(extra_qr, config)


def test_p1_alignment_group_counts_mismatch_with_same_total(tmp_repo: Path) -> None:
    config = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(config)
    qr = _build_quality_result(recs)

    # Tổng 4 nhóm vẫn bằng 10 nhưng sai lệch ngược chiều giữa original_only và neither_usable
    bad_diag = qr.diagnostics.model_copy(
        update={
            "original_only_count": qr.diagnostics.original_only_count + 1,
            "neither_usable_count": qr.diagnostics.neither_usable_count - 1,
        }
    )
    bad_qr = qr.model_copy(update={"diagnostics": bad_diag})
    with pytest.raises(DeduplicationContractError, match="alignment"):
        deduplicate_quality_result(bad_qr, config)


def test_p1_paired_metrics_and_records_with_flags_mismatch(tmp_repo: Path) -> None:
    config = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(config)
    qr = _build_quality_result(recs)

    # paired_metrics_count sai lệch (dùng model_construct để mô phỏng dữ liệu upstream lỗi)
    bad_paired_diag = QualityDiagnostics.model_construct(
        **{
            **qr.diagnostics.model_dump(),
            "paired_metrics_count": qr.diagnostics.paired_metrics_count + 1,
        }
    )
    bad_paired_qr = QualityAssessmentResult.model_construct(
        **{**qr.model_dump(), "records": recs, "diagnostics": bad_paired_diag}
    )
    with pytest.raises(DeduplicationContractError, match="paired_metrics_count"):
        deduplicate_quality_result(bad_paired_qr, config)

    # records_with_flags_count sai lệch
    bad_flagged_diag = qr.diagnostics.model_copy(
        update={"records_with_flags_count": qr.diagnostics.records_with_flags_count + 1}
    )
    bad_flagged_qr = qr.model_copy(update={"diagnostics": bad_flagged_diag})
    with pytest.raises(DeduplicationContractError, match="records_with_flags_count"):
        deduplicate_quality_result(bad_flagged_qr, config)


@pytest.mark.parametrize(
    "case",
    ["wrong_count", "missing_flag", "extra_flag", "extra_zero_flag"],
)
def test_p1_quality_flag_counts_mismatch_raises(
    tmp_repo: Path,
    case: str,
) -> None:
    config = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(config)
    qr = _build_quality_result(recs)
    counts = dict(qr.diagnostics.quality_flag_counts)
    assert QualityFlag.UNAVAILABLE_EDITED in counts

    if case == "wrong_count":
        counts[QualityFlag.UNAVAILABLE_EDITED] += 1
    elif case == "missing_flag":
        del counts[QualityFlag.UNAVAILABLE_EDITED]
    elif case == "extra_flag":
        counts[QualityFlag.HIGH_REPETITION_EDITED] = 1
    elif case == "extra_zero_flag":
        counts[QualityFlag.HIGH_REPETITION_EDITED] = 0

    bad_diag = qr.diagnostics.model_copy(update={"quality_flag_counts": counts})
    bad_qr = qr.model_copy(update={"diagnostics": bad_diag})
    with pytest.raises(DeduplicationContractError, match="quality_flag_counts"):
        deduplicate_quality_result(bad_qr, config)


def test_p1_trial_and_skip_sha_metadata_mismatch_raises(tmp_repo: Path) -> None:
    config = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(config)
    qr = _build_quality_result(recs)

    bad_trial_qr = qr.model_copy(
        update={"diagnostics": qr.diagnostics.model_copy(update={"is_trial_run": True})}
    )
    with pytest.raises(DeduplicationContractError, match="is_trial_run"):
        deduplicate_quality_result(bad_trial_qr, config)

    bad_skip_qr = qr.model_copy(
        update={
            "diagnostics": qr.diagnostics.model_copy(update={"skip_sha256_used": True})
        }
    )
    with pytest.raises(DeduplicationContractError, match="skip_sha256_used"):
        deduplicate_quality_result(bad_skip_qr, config)


def test_p1_config_trial_flags_prevent_official_eligibility_and_preserve_upstream_trial(
    tmp_repo: Path,
) -> None:
    cfg_official = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(cfg_official)
    qr_official = _build_quality_result(recs)

    # Upstream official nhưng config bật --limit -> is_official_eligible phải False
    cfg_limit = _load_tmp_config(tmp_repo, cli_overrides={"runtime": {"limit": 5}})
    res_limit = deduplicate_quality_result(qr_official, cfg_limit)
    assert res_limit.is_official_eligible is False

    # Upstream official nhưng config bật --skip-sha256 -> is_official_eligible phải False
    cfg_skip = _load_tmp_config(
        tmp_repo, cli_overrides={"runtime": {"skip_sha256": True}}
    )
    res_skip = deduplicate_quality_result(qr_official, cfg_skip)
    assert res_skip.is_official_eligible is False

    # Upstream trial nhưng config official -> bảo toàn trạng thái trial của upstream
    qr_trial = _build_quality_result(
        recs,
        is_official_eligible=False,
        manifest_status="ok",
        manifest_completion_status="trial_scope_ok",
        is_trial_run=True,
        skip_sha256_used=True,
    )
    res_trial = deduplicate_quality_result(qr_trial, cfg_official)
    assert res_trial.is_trial_run is True
    assert res_trial.skip_sha256_used is True
    assert res_trial.diagnostics.is_trial_run is True
    assert res_trial.diagnostics.skip_sha256_used is True
    assert res_trial.is_official_eligible is False


@pytest.mark.parametrize(
    "bad_sha256",
    [
        "a" * 64 + "\n",
        " " + "a" * 64,
        "a" * 64 + " ",
        "\t" + "a" * 64,
        "a" * 63,
        "a" * 65,
        "g" * 64,
        "a" * 63 + "z",
        None,
    ],
)
def test_p1_strict_sha256_rejects_non_exact_hashes_for_official_eligibility(
    tmp_repo: Path,
    bad_sha256: str | None,
) -> None:
    config = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(config)
    qr = _build_quality_result(recs, source_manifest_sha256=bad_sha256)
    res = deduplicate_quality_result(qr, config)
    assert res.is_official_eligible is False


def test_p1_requires_reverification_not_official_eligible(tmp_repo: Path) -> None:
    config = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(config)
    qr = _build_quality_result(recs, requires_reverification=True)
    res = deduplicate_quality_result(qr, config)
    assert res.requires_reverification is True
    assert res.is_official_eligible is False


def test_p1_no_upstream_mutation_on_success_and_on_error(tmp_repo: Path) -> None:
    config = _load_tmp_config(tmp_repo)
    recs = _build_ten_record_quality_batch(config)
    qr = _build_quality_result(recs)
    snapshot_before = qr.model_dump()

    deduplicate_quality_result(qr, config)
    assert qr.model_dump() == snapshot_before

    bad_qr = qr.model_copy(update={"records": recs[:-1]})
    bad_snapshot = bad_qr.model_dump()
    with pytest.raises(DeduplicationContractError):
        deduplicate_quality_result(bad_qr, config)
    assert bad_qr.model_dump() == bad_snapshot


def test_p1_privacy_and_fail_fast_before_lsh_on_inconsistent_batch(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    config = _load_tmp_config(tmp_repo)
    sentinel_text = "Nội dung mật SENTINEL_P1_TEXT_1122"
    sentinel_title = "Tiêu đề mật SENTINEL_P1_TITLE_3344"
    sentinel_key = "SENTINEL_P1_KEY_55667788"

    r1 = _build_quality_record(
        sentinel_key,
        config,
        line_number=1,
        title_raw=sentinel_title,
        original_raw_text=sentinel_text,
    )
    r2 = _build_quality_record(
        f"{2:024d}",
        config,
        line_number=2,
        original_raw_text=TEXT_A,
    )
    qr = _build_quality_result([r1, r2])
    inconsistent_qr = qr.model_copy(update={"records": [r1]})

    def _forbid_lsh(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("LSH/MinHash must not run when batch consistency fails.")

    monkeypatch.setattr(deduplicator, "iter_candidate_pairs", _forbid_lsh)
    monkeypatch.setattr(deduplicator, "MinHashLSH", _forbid_lsh)

    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(DeduplicationContractError) as exc_info,
    ):
        deduplicate_quality_result(inconsistent_qr, config)

    tb_text = "".join(
        traceback.format_exception(
            type(exc_info.value), exc_info.value, exc_info.value.__traceback__
        )
    )
    combined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    for sensitive in (sentinel_text, sentinel_title, sentinel_key, SAMPLE_MANIFEST_SHA):
        assert sensitive not in str(exc_info.value)
        assert sensitive not in tb_text
        assert sensitive not in combined_logs


def test_p2_assign_clusters_streams_generator_and_verifies_each_pair_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s_a = "a" * 20
    s_b = "a" * 17 + "b" * 3
    s_c = "a" * 14 + "b" * 6
    keys = ["k1", "k2", "k3"]
    variants = {"k1": "original", "k2": "original", "k3": "original"}
    exact_texts = {"k1": s_a, "k2": s_b, "k3": s_c}
    exact_hashes = {k: compute_exact_text_hash(v) for k, v in exact_texts.items()}

    verify_calls: list[tuple[str, str]] = []
    orig_verify = deduplicator.verify_near_pair

    def _spy_verify(
        text_a: str, text_b: str, *, verify_ratio: float
    ) -> tuple[bool, float]:
        verify_calls.append((text_a, text_b))
        return orig_verify(text_a, text_b, verify_ratio=verify_ratio)

    monkeypatch.setattr(deduplicator, "verify_near_pair", _spy_verify)

    def _pair_generator():
        yield ("k1", "k1")
        yield ("k1", "k2")
        yield ("k2", "k1")
        yield ("k2", "k3")
        yield ("k3", "k2")
        yield ("k1", "k3")

    assignments, summary, stats = assign_clusters(
        keys,
        source_variant_by_key=variants,  # type: ignore[arg-type]
        exact_hash_by_key=exact_hashes,
        exact_text_by_key=exact_texts,
        candidate_pairs=_pair_generator(),
        verify_ratio=0.85,
    )
    assert len(verify_calls) == 3
    assert stats["lsh_candidate_pairs_verified"] == 3
    assert stats["near_pairs_accepted"] == 2
    assert stats["near_pairs_rejected"] == 1
    assert stats["near_union_merges"] == 2
    assert summary.near_clusters == 1
    assert {a.duplicate_cluster_id for a in assignments.values()} == {"dup_0001"}
