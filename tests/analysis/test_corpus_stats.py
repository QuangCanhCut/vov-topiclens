"""Kiểm thử toàn diện cho Step 04 (`corpus_stats.py`, tích hợp pipeline, report & CLI)."""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from jsonschema import Draft202012Validator

import vov_data_analysis.pipeline as pipeline_mod
from scripts import run_eda as cli_eda
from tests.analysis.conftest import load_synthetic_processed_sample
from vov_data_analysis.config import REPO_ROOT as REAL_REPO_ROOT
from vov_data_analysis.config import AnalysisConfig, load_analysis_config
from vov_data_analysis.corpus_stats import (
    ALL_QUALITY_FLAGS,
    ELIGIBILITY_COLUMNS,
    MODALITY_MATRIX_COLUMNS,
    MODALITY_PRESENCE_CODES,
    QUALITY_ANOMALY_REVIEW_COLUMNS,
    QUALITY_FLAGS_COLUMNS,
    TEXT_USABILITY_BY_AUDIO_KEYS,
    USABILITY_MATRIX_COLUMNS,
    CorpusStatsError,
    analyze_corpus_stats,
)
from vov_data_analysis.loader import LoadedCorpus, load_verified_corpus
from vov_data_analysis.pipeline import (
    ACTIVE_ANALYSIS_MODULES,
    ModuleRunOutput,
    run_eda_pipeline,
)
from vov_data_analysis.report import (
    MANIFEST_FILENAME,
    PublicTableSchema,
    ReportExportError,
    publish_partial_outputs,
)
from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    EdaOutputManifest,
    EdaSummaryReport,
    ModuleRunState,
    ReviewStatus,
    RunMetadata,
    TechnicalStatus,
)
from vov_data_preprocessing.deduplicator import compute_exact_text_hash
from vov_data_preprocessing.normalizer import normalize_for_exact_match
from vov_data_preprocessing.schemas import (
    DedupSummary,
    FileStateSummary,
    ModalitySummary,
    ProcessedRecord,
    QualityFlag,
    SafeConfigSnapshot,
    SummaryReport,
)

DEFAULT_EXAMPLE_CFG_PATH = REAL_REPO_ROOT / "configs" / "analysis.example.yaml"
EDA_SCHEMA_PATH = REAL_REPO_ROOT / "schemas" / "eda_report.schema.json"


@dataclass(frozen=True)
class _SyntheticEmptyCorpusContainer:
    """Container tương thích tối thiểu để test corpus rỗng trên hàm thuần không nới loader."""

    summary_report: SummaryReport
    records: tuple[ProcessedRecord, ...]


def _make_state(
    *,
    collector_status: str = "ok",
    file_exists: bool = True,
    integrity_passed: bool = True,
    extraction_succeeded: bool | None = True,
) -> FileStateSummary:
    return FileStateSummary(
        collector_status=collector_status,  # type: ignore[arg-type]
        file_exists=file_exists,
        integrity_passed=integrity_passed,
        extraction_succeeded=extraction_succeeded,
    )


def _make_record(
    idx: int,
    *,
    cluster_id: str | None = None,
    cluster_size: int = 1,
    match_type: str = "unique",
    title: str | None = None,
    orig_exists: bool = True,
    orig_collector: str = "ok",
    orig_integrity: bool = True,
    orig_extracted: bool | None = True,
    orig_text: str | None = None,
    edited_exists: bool = True,
    edited_collector: str = "ok",
    edited_integrity: bool = True,
    edited_extracted: bool | None = True,
    edited_text: str | None = None,
    audio_exists: bool = True,
    audio_collector: str = "ok",
    audio_integrity: bool = True,
    flags: Sequence[QualityFlag] = (),
    dedup_source_variant: str | None = None,
    has_paired_override: bool | None = None,
) -> ProcessedRecord:
    local_key = f"{900000000000000000000000 + idx:024d}"
    record_id = f"rec_{local_key}"
    c_id = cluster_id or f"dup_{idx:04d}"

    orig_state = _make_state(
        collector_status=orig_collector,
        file_exists=orig_exists,
        integrity_passed=orig_integrity,
        extraction_succeeded=orig_extracted,
    )
    edited_state = _make_state(
        collector_status=edited_collector,
        file_exists=edited_exists,
        integrity_passed=edited_integrity,
        extraction_succeeded=edited_extracted,
    )
    audio_state = _make_state(
        collector_status=audio_collector,
        file_exists=audio_exists,
        integrity_passed=audio_integrity,
        extraction_succeeded=None,
    )

    orig_usable = (
        orig_exists
        and orig_integrity
        and orig_extracted is True
        and isinstance(orig_text, str)
        and bool(orig_text.strip())
    )
    edited_usable = (
        edited_exists
        and edited_integrity
        and edited_extracted is True
        and isinstance(edited_text, str)
        and bool(edited_text.strip())
    )
    if has_paired_override is not None:
        has_paired = has_paired_override
    else:
        has_paired = orig_usable and edited_usable

    if dedup_source_variant is not None:
        chosen_variant = dedup_source_variant
    elif orig_text is not None and orig_text.strip() and orig_extracted is True:
        chosen_variant = "original"
    elif edited_text is not None and edited_text.strip() and edited_extracted is True:
        chosen_variant = "edited"
    else:
        chosen_variant = "none"

    if chosen_variant == "original":
        assert orig_text is not None
        exact_hash = compute_exact_text_hash(normalize_for_exact_match(orig_text))
    elif chosen_variant == "edited":
        assert edited_text is not None
        exact_hash = compute_exact_text_hash(normalize_for_exact_match(edited_text))
    else:
        exact_hash = None

    char_orig = len(orig_text) if isinstance(orig_text, str) else 0
    word_orig = len(orig_text.split()) if isinstance(orig_text, str) else 0
    char_edited = len(edited_text) if isinstance(edited_text, str) else 0
    word_edited = len(edited_text.split()) if isinstance(edited_text, str) else 0

    return ProcessedRecord(
        record_id=record_id,
        local_key=local_key,
        duplicate_cluster_id=c_id,
        duplicate_cluster_size=cluster_size,
        duplicate_match_type=match_type,  # type: ignore[arg-type]
        dedup_source_variant=chosen_variant,  # type: ignore[arg-type]
        exact_text_hash=exact_hash,
        title=title or f"Ban tin tong hop gia lap {idx:03d}",
        existing_category=None,
        has_original_docx=orig_exists,
        has_edited_docx=edited_exists,
        has_audio=audio_exists,
        original_state=orig_state,
        edited_state=edited_state,
        audio_state=audio_state,
        audio_rel_path=f"audio/{local_key}.mp3" if audio_exists else None,
        audio_bytes=1024 if audio_exists else None,
        original_text=orig_text,
        edited_text=edited_text,
        char_count_original=char_orig,
        word_count_original=word_orig,
        char_count_edited=char_edited,
        word_count_edited=word_edited,
        word_repetition_ratio_original=0.0 if orig_usable else None,
        word_repetition_ratio_edited=0.0 if edited_usable else None,
        non_vietnamese_char_ratio_original=0.0 if orig_usable else None,
        non_vietnamese_char_ratio_edited=0.0 if edited_usable else None,
        has_paired_transcripts=has_paired,
        pair_char_similarity=0.9 if has_paired else None,
        pair_cer_proxy=0.1 if has_paired else None,
        pair_wer_proxy=0.1 if has_paired else None,
        pair_length_ratio=1.0 if has_paired else None,
        quality_flags=list(flags),
    )


def _build_summary_from_records(
    records: Sequence[ProcessedRecord],
    *,
    is_trial_run: bool = False,
    skip_sha256: bool = False,
) -> SummaryReport:
    modalities: dict[str, ModalitySummary] = {}
    for kind in ("original", "edited", "audio"):
        ok_cnt = 0
        unavail_cnt = 0
        err_cnt = 0
        missing_cnt = 0
        exists_cnt = 0
        integrity_cnt = 0
        extracted_cnt = 0
        for rec in records:
            state = getattr(rec, f"{kind}_state")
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
            if state.extraction_succeeded is True:
                extracted_cnt += 1
        modalities[kind] = ModalitySummary(
            manifest_ok=ok_cnt,
            manifest_unavailable=unavail_cnt,
            manifest_error=err_cnt,
            manifest_missing=missing_cnt,
            file_exists_count=exists_cnt,
            integrity_passed_count=integrity_cnt,
            extraction_succeeded_count=None if kind == "audio" else extracted_cnt,
        )

    flag_counts: dict[QualityFlag, int] = {}
    clusters: dict[str, tuple[int, str]] = {}
    empty_count = 0
    for rec in records:
        if rec.dedup_source_variant == "none":
            empty_count += 1
        clusters[rec.duplicate_cluster_id] = (
            rec.duplicate_cluster_size,
            rec.duplicate_match_type,
        )
        for flag in rec.quality_flags:
            flag_counts[flag] = flag_counts.get(flag, 0) + 1

    singleton = sum(1 for _, m in clusters.values() if m == "unique")
    exact = sum(1 for _, m in clusters.values() if m == "exact")
    near = sum(1 for _, m in clusters.values() if m == "near")
    in_multi = sum(1 for r in records if r.duplicate_cluster_size > 1)
    hist: dict[str, int] = {}
    for size, _ in clusters.values():
        hist[str(size)] = hist.get(str(size), 0) + 1

    return SummaryReport(
        run_timestamp_utc="2026-12-18T00:00:00Z",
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
            skip_sha256=skip_sha256,
            from_interim=True,
            limit=len(records) if is_trial_run and records else None,
        ),
        total_records=len(records),
        modalities=modalities,  # type: ignore[arg-type]
        quality_flag_counts=flag_counts,
        deduplication=DedupSummary(
            total_clusters=len(clusters),
            singleton_clusters=singleton,
            exact_clusters=exact,
            near_clusters=near,
            records_in_multi_clusters=in_multi,
            empty_or_unusable_records=empty_count,
            cluster_size_histogram=hist,
        ),
        output_files=[],
    )


def _sync_records_for_e2e(records: Sequence[ProcessedRecord]) -> list[ProcessedRecord]:
    """Chuẩn hóa `exact_text_hash` theo `normalize_for_exact_match` để chạy chung `corpus_stats` và `dedup_audit`."""
    synced: list[ProcessedRecord] = []
    for rec in records:
        if rec.dedup_source_variant == "original" and rec.original_text is not None:
            synced.append(
                rec.model_copy(
                    update={
                        "exact_text_hash": compute_exact_text_hash(
                            normalize_for_exact_match(rec.original_text)
                        )
                    }
                )
            )
        elif rec.dedup_source_variant == "edited" and rec.edited_text is not None:
            synced.append(
                rec.model_copy(
                    update={
                        "exact_text_hash": compute_exact_text_hash(
                            normalize_for_exact_match(rec.edited_text)
                        )
                    }
                )
            )
        else:
            synced.append(rec)
    return synced


def _snapshot_tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _load_test_config(
    tmp_repo: Path,
    *,
    output_dir: str = "artifacts/reports/eda_step04_corpus",
    extra_overrides: dict[str, Any] | None = None,
) -> AnalysisConfig:
    overrides: dict[str, Any] = {"paths": {"output_dir": output_dir}}
    if extra_overrides:
        overrides.update(extra_overrides)
    return load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides=overrides,
        repo_root=tmp_repo,
    )


def _publish_and_load(
    tmp_repo: Path,
    records: Sequence[ProcessedRecord],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    *,
    is_trial_run: bool = False,
    output_dir: str = "artifacts/reports/step04_test",
) -> tuple[LoadedCorpus, AnalysisConfig]:
    publish_phase02_outputs(tmp_repo, records, is_trial_run=is_trial_run)
    cfg = _load_test_config(tmp_repo, output_dir=output_dir)
    corpus = load_verified_corpus(
        cfg, repo_root=tmp_repo, allow_trial_input=is_trial_run
    )
    return corpus, cfg


# ---------------------------------------------------------------------------
# Nhóm 1: 8 tổ hợp hiện diện file, 8 ô khả dụng × audio & đối chiếu SummaryReport
# ---------------------------------------------------------------------------


def test_modality_presence_usability_matrix_and_summary_validation(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Bao phủ đủ 8 tổ hợp 000–111, đủ 8 ô khả dụng, phân biệt collector và phát hiện tampering."""
    long_text = (
        "Ban tin thoi su tong hop gia lap phan tich kinh te xa hoi dia phuong. " * 2
    )
    short_text = "Tin ngan"

    # 10 bản ghi phủ đủ 8 mã 000..111 và đủ 8 ô usability x audio, gồm lỗi extraction/whitespace/integrity
    records = [
        # 1. 000: tất cả đều không tồn tại (ok nhưng không thấy file, unavailable, missing) -> neither_usable, audio=False
        _make_record(
            1,
            orig_exists=False,
            orig_collector="ok",
            orig_integrity=False,
            orig_extracted=False,
            edited_exists=False,
            edited_collector="unavailable",
            edited_integrity=False,
            edited_extracted=False,
            audio_exists=False,
            audio_collector="missing",
            audio_integrity=False,
            flags=[
                QualityFlag.FILE_NOT_FOUND_ORIGINAL,
                QualityFlag.UNAVAILABLE_EDITED,
                QualityFlag.MISSING_AUDIO,
            ],
        ),
        # 2. 001: chỉ có audio hợp lệ, không có docx -> neither_usable, audio=True
        _make_record(
            2,
            orig_exists=False,
            orig_collector="error",
            orig_integrity=False,
            orig_extracted=False,
            edited_exists=False,
            edited_collector="missing",
            edited_integrity=False,
            edited_extracted=False,
            audio_exists=True,
            audio_collector="ok",
            audio_integrity=True,
            flags=[QualityFlag.ERROR_ORIGINAL, QualityFlag.MISSING_EDITED],
        ),
        # 3. 010: edited usable (có cờ too_short_edited nhưng vẫn usable!), audio=False -> edited_only, audio=False
        _make_record(
            3,
            orig_exists=False,
            orig_collector="missing",
            orig_integrity=False,
            orig_extracted=False,
            edited_exists=True,
            edited_collector="ok",
            edited_integrity=True,
            edited_extracted=True,
            edited_text=short_text,
            audio_exists=False,
            audio_collector="error",
            audio_integrity=False,
            flags=[
                QualityFlag.MISSING_ORIGINAL,
                QualityFlag.TOO_SHORT_EDITED,
                QualityFlag.ERROR_AUDIO,
            ],
        ),
        # 4. 011: edited usable + audio hợp lệ -> edited_only, audio=True
        _make_record(
            4,
            orig_exists=False,
            orig_collector="missing",
            orig_integrity=False,
            orig_extracted=False,
            edited_exists=True,
            edited_collector="ok",
            edited_integrity=True,
            edited_extracted=True,
            edited_text=long_text,
            audio_exists=True,
            audio_collector="ok",
            audio_integrity=True,
            flags=[QualityFlag.MISSING_ORIGINAL],
        ),
        # 5. 100: original usable (có high_non_vn_ratio_original nhưng vẫn usable!), audio=False -> original_only, audio=False
        _make_record(
            5,
            orig_exists=True,
            orig_collector="ok",
            orig_integrity=True,
            orig_extracted=True,
            orig_text=long_text,
            edited_exists=False,
            edited_collector="missing",
            edited_integrity=False,
            edited_extracted=False,
            audio_exists=False,
            audio_collector="unavailable",
            audio_integrity=False,
            flags=[
                QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL,
                QualityFlag.MISSING_EDITED,
                QualityFlag.UNAVAILABLE_AUDIO,
            ],
        ),
        # 6. 101: original usable + audio hợp lệ -> original_only, audio=True
        _make_record(
            6,
            orig_exists=True,
            orig_collector="ok",
            orig_integrity=True,
            orig_extracted=True,
            orig_text=long_text,
            edited_exists=False,
            edited_collector="missing",
            edited_integrity=False,
            edited_extracted=False,
            audio_exists=True,
            audio_collector="ok",
            audio_integrity=True,
            flags=[QualityFlag.MISSING_EDITED],
        ),
        # 7. 110 (both_usable): đủ cặp text usable, không có audio -> both_usable, audio=False
        _make_record(
            7,
            orig_exists=True,
            orig_collector="ok",
            orig_integrity=True,
            orig_extracted=True,
            orig_text=long_text,
            edited_exists=True,
            edited_collector="ok",
            edited_integrity=True,
            edited_extracted=True,
            edited_text=long_text,
            audio_exists=False,
            audio_collector="missing",
            audio_integrity=False,
            flags=[QualityFlag.MISSING_AUDIO],
        ),
        # 8. 111 (both_usable): đủ cặp text usable + audio -> both_usable, audio=True
        _make_record(
            8,
            orig_exists=True,
            orig_collector="ok",
            orig_integrity=True,
            orig_extracted=True,
            orig_text=long_text,
            edited_exists=True,
            edited_collector="ok",
            edited_integrity=True,
            edited_extracted=True,
            edited_text=long_text,
            audio_exists=True,
            audio_collector="ok",
            audio_integrity=True,
            flags=[],
        ),
        # 9. 110 nhưng original lỗi trích xuất & edited chỉ là khoảng trắng -> neither_usable, audio=False
        _make_record(
            9,
            orig_exists=True,
            orig_collector="ok",
            orig_integrity=True,
            orig_extracted=False,
            orig_text=None,
            edited_exists=True,
            edited_collector="ok",
            edited_integrity=True,
            edited_extracted=True,
            edited_text="   \t\n  ",
            audio_exists=False,
            audio_collector="missing",
            audio_integrity=False,
            flags=[
                QualityFlag.CORRUPT_ORIGINAL_DOCX,
                QualityFlag.EMPTY_EDITED,
                QualityFlag.MISSING_AUDIO,
            ],
            dedup_source_variant="none",
        ),
        # 10. 111 nhưng original integrity lỗi (dù có chuỗi) & edited usable, audio integrity lỗi -> edited_only, audio=True
        _make_record(
            10,
            orig_exists=True,
            orig_collector="ok",
            orig_integrity=False,
            orig_extracted=False,
            orig_text=None,
            edited_exists=True,
            edited_collector="ok",
            edited_integrity=True,
            edited_extracted=True,
            edited_text=long_text,
            audio_exists=True,
            audio_collector="ok",
            audio_integrity=False,
            flags=[
                QualityFlag.SHA256_MISMATCH_ORIGINAL,
                QualityFlag.SHA256_MISMATCH_AUDIO,
            ],
            dedup_source_variant="edited",
        ),
    ]

    corpus, cfg = _publish_and_load(tmp_repo, records, publish_phase02_outputs)
    out = analyze_corpus_stats(corpus, cfg)
    res = out.result

    assert res.total_records == 10
    assert res.total_clusters == 10

    expected_presence = {
        "000": 1,
        "001": 1,
        "010": 1,
        "011": 1,
        "100": 1,
        "101": 1,
        "110": 2,
        "111": 2,
    }
    assert res.modality_presence_counts == expected_presence
    assert sum(res.modality_presence_counts.values()) == 10
    assert list(out.modality_matrix_df.columns) == list(MODALITY_MATRIX_COLUMNS)
    assert out.modality_matrix_df["presence_code"].tolist() == list(
        MODALITY_PRESENCE_CODES
    )
    assert int(out.modality_matrix_df["record_count"].sum()) == 10

    expected_usability = {
        "both_usable__audio_true": 1,
        "both_usable__audio_false": 1,
        "original_only__audio_true": 1,
        "original_only__audio_false": 1,
        "edited_only__audio_true": 2,
        "edited_only__audio_false": 1,
        "neither_usable__audio_true": 1,
        "neither_usable__audio_false": 2,
    }
    assert res.text_usability_by_audio_counts == expected_usability
    assert set(res.text_usability_by_audio_counts) == set(TEXT_USABILITY_BY_AUDIO_KEYS)
    assert len(res.text_usability_by_audio_counts) == 8
    assert sum(res.text_usability_by_audio_counts.values()) == 10
    assert list(out.usability_matrix_df.columns) == list(USABILITY_MATRIX_COLUMNS)
    assert len(out.usability_matrix_df) == 8
    assert int(out.usability_matrix_df["record_count"].sum()) == 10

    # Đối chiếu tổng có audio giữa hai ma trận = 1 + 1 + 2 + 1 = 5
    audio_from_presence = sum(
        cnt for code, cnt in res.modality_presence_counts.items() if code[2] == "1"
    )
    audio_from_usability = sum(
        cnt
        for k, cnt in res.text_usability_by_audio_counts.items()
        if k.endswith("__audio_true")
    )
    assert audio_from_presence == audio_from_usability == 5

    # Collector status 3x4 độc lập với file_exists (rec 1 có collector_status='ok' nhưng file_exists=False)
    assert res.collector_status_counts == {
        "original": {"ok": 7, "unavailable": 0, "error": 1, "missing": 2},
        "edited": {"ok": 6, "unavailable": 1, "error": 0, "missing": 3},
        "audio": {"ok": 5, "unavailable": 1, "error": 1, "missing": 3},
    }
    for mod in ("original", "edited", "audio"):
        assert sum(res.collector_status_counts[mod].values()) == 10

    # 7 tỷ lệ bao phủ chuẩn, không làm tròn
    assert res.modality_coverage_ratios == {
        "has_original_docx": 6 / 10,
        "has_edited_docx": 6 / 10,
        "has_audio": 5 / 10,
        "has_paired_transcripts": 2 / 10,
        "has_usable_original": 4 / 10,
        "has_usable_edited": 5 / 10,
        "has_any_usable_text": 7 / 10,
    }

    # Kiểm tra ô 0 trong ma trận hiện diện khi tắt một số tổ hợp (vd thiếu 000..101)
    only_111_records = [records[7]]
    summary_only_111 = _build_summary_from_records(only_111_records)
    out_zero = analyze_corpus_stats(
        _SyntheticEmptyCorpusContainer(
            summary_report=summary_only_111, records=tuple(only_111_records)
        ),  # type: ignore[arg-type]
        cfg,
    )
    assert out_zero.result.modality_presence_counts["000"] == 0
    assert out_zero.result.modality_presence_counts["111"] == 1
    assert out_zero.modality_matrix_df["presence_code"].tolist() == list(
        MODALITY_PRESENCE_CODES
    )

    # Kiểm tra CSV đọc lại giữ nguyên số 0 đầu của presence_code
    csv_text = out_zero.modality_matrix_df.to_csv(index=False)
    reloaded_df = pd.read_csv(
        pd.io.common.StringIO(csv_text), dtype={"presence_code": str}
    )
    assert reloaded_df["presence_code"].tolist() == list(MODALITY_PRESENCE_CODES)

    # Cố ý sửa summary_report -> bắt lỗi sạch
    tamper_cases: list[tuple[str, SummaryReport]] = [
        (
            "summary_record_count_mismatch",
            corpus.summary_report.model_copy(update={"total_records": 99}),
        ),
        (
            "summary_cluster_count_mismatch",
            corpus.summary_report.model_copy(
                update={
                    "deduplication": corpus.summary_report.deduplication.model_copy(
                        update={"total_clusters": 99, "singleton_clusters": 99}
                    )
                }
            ),
        ),
        (
            "summary_modality_mismatch",
            corpus.summary_report.model_copy(
                update={
                    "modalities": {
                        **corpus.summary_report.modalities,
                        "original": corpus.summary_report.modalities[
                            "original"
                        ].model_copy(update={"file_exists_count": 99}),
                    }
                }
            ),
        ),
        (
            "summary_modality_mismatch",
            corpus.summary_report.model_copy(
                update={
                    "modalities": {
                        **corpus.summary_report.modalities,
                        "audio": corpus.summary_report.modalities["audio"].model_copy(
                            update={"extraction_succeeded_count": 0}
                        ),
                    }
                }
            ),
        ),
        (
            "summary_quality_flag_mismatch",
            corpus.summary_report.model_copy(
                update={
                    "quality_flag_counts": {
                        **corpus.summary_report.quality_flag_counts,
                        QualityFlag.MISSING_AUDIO: 99,
                    }
                }
            ),
        ),
        (
            "summary_modality_mismatch",
            corpus.summary_report.model_copy(
                update={
                    "modalities": {
                        **corpus.summary_report.modalities,
                        "original": corpus.summary_report.modalities[
                            "original"
                        ].model_copy(update={"manifest_ok": 99}),
                    }
                }
            ),
        ),
        (
            "summary_modality_mismatch",
            corpus.summary_report.model_copy(
                update={
                    "modalities": {
                        **corpus.summary_report.modalities,
                        "edited": corpus.summary_report.modalities["edited"].model_copy(
                            update={"extraction_succeeded_count": 99}
                        ),
                    }
                }
            ),
        ),
    ]
    for expected_err, bad_summary in tamper_cases:
        bad_corpus = LoadedCorpus(
            summary_report=bad_summary,
            records=corpus.records,
            input_fingerprints=corpus.input_fingerprints,
        )
        with pytest.raises(CorpusStatsError) as exc_info:
            analyze_corpus_stats(bad_corpus, cfg)
        assert exc_info.value.error_code == expected_err

    # Biến thể có integrity_passed=False nhưng extraction_succeeded=True & text không rỗng -> không được tính usable
    bad_integrity_rec = _make_record(
        11,
        orig_exists=True,
        orig_integrity=False,
        orig_extracted=True,
        orig_text=long_text,
        edited_exists=False,
        edited_collector="missing",
        edited_integrity=False,
        edited_extracted=False,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        has_paired_override=False,
    )
    bad_integrity_summary = _build_summary_from_records([bad_integrity_rec])
    out_integrity = analyze_corpus_stats(
        _SyntheticEmptyCorpusContainer(
            summary_report=bad_integrity_summary, records=(bad_integrity_rec,)
        ),  # type: ignore[arg-type]
        cfg,
    )
    assert out_integrity.result.modality_coverage_ratios["has_usable_original"] == 0.0
    assert (
        out_integrity.result.text_usability_by_audio_counts[
            "neither_usable__audio_false"
        ]
        == 1
    )

    # Nếu has_paired_transcripts=True nhưng integrity_passed=False làm variant không usable -> báo lỗi sạch
    mismatch_paired = bad_integrity_rec.model_copy(
        update={
            "edited_exists": True,
            "has_edited_docx": True,
            "edited_state": _make_state(
                collector_status="ok",
                file_exists=True,
                integrity_passed=True,
                extraction_succeeded=True,
            ),
            "edited_text": long_text,
            "has_paired_transcripts": True,
        }
    )
    with pytest.raises(CorpusStatsError) as paired_exc:
        analyze_corpus_stats(
            _SyntheticEmptyCorpusContainer(
                summary_report=_build_summary_from_records([mismatch_paired]),
                records=(mismatch_paired,),
            ),  # type: ignore[arg-type]
            cfg,
        )
    assert paired_exc.value.error_code == "paired_transcripts_mismatch"

    # collector_status bất hợp lệ không được tự gộp vào missing
    bad_collector_rec = _make_record(
        12,
        orig_exists=False,
        orig_collector="missing",
        orig_integrity=False,
        orig_extracted=False,
        edited_exists=False,
        edited_collector="missing",
        edited_integrity=False,
        edited_extracted=False,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
    ).model_copy(
        update={
            "audio_state": FileStateSummary.model_construct(
                collector_status="unknown",
                file_exists=False,
                integrity_passed=False,
                extraction_succeeded=None,
            )
        }
    )
    with pytest.raises(CorpusStatsError) as collector_exc:
        analyze_corpus_stats(
            _SyntheticEmptyCorpusContainer(
                summary_report=_build_summary_from_records([bad_collector_rec]),
                records=(bad_collector_rec,),
            ),  # type: ignore[arg-type]
            cfg,
        )
    assert collector_exc.value.error_code == "invalid_collector_status"


# ---------------------------------------------------------------------------
# Nhóm 2: Corpus trống (0 bản ghi), 0 cặp, 0 cờ, >255 bản ghi tránh tràn int8/uint8
# ---------------------------------------------------------------------------


def test_empty_corpus_zero_cases_and_no_int8_overflow(tmp_repo: Path) -> None:
    """Kiểm thử corpus 0 bản ghi, N>0 không cặp/không cờ và >255 dòng cùng cờ không tràn số."""
    cfg = _load_test_config(tmp_repo)

    empty_summary = _build_summary_from_records([])
    empty_container = _SyntheticEmptyCorpusContainer(
        summary_report=empty_summary,
        records=(),
    )
    out_empty = analyze_corpus_stats(empty_container, cfg)  # type: ignore[arg-type]
    res_empty = out_empty.result

    assert res_empty.total_records == 0
    assert res_empty.total_clusters == 0
    assert all(v == 0 for v in res_empty.modality_presence_counts.values())
    assert len(res_empty.modality_presence_counts) == 8
    assert all(v == 0 for v in res_empty.text_usability_by_audio_counts.values())
    assert len(res_empty.text_usability_by_audio_counts) == 8
    assert all(
        v == 0
        for inner in res_empty.collector_status_counts.values()
        for v in inner.values()
    )
    assert len(res_empty.quality_flag_counts) == 28
    assert len(res_empty.quality_flag_cluster_counts) == 28
    assert all(v == 0 for v in res_empty.quality_flag_counts.values())
    assert all(v == 0 for v in res_empty.quality_flag_cluster_counts.values())
    assert res_empty.too_short_unique_count == 0
    assert res_empty.high_non_vn_unique_count == 0
    assert res_empty.unique_anomaly_union_count == 0
    assert res_empty.eligibility_counts == {
        "eda_usable": 0,
        "topic_discovery_clusters": 0,
        "paired_asr_robustness": 0,
        "audio_multimodal_candidates": 0,
        "gold_silver_pool_clusters": 0,
    }
    assert all(v is None for v in res_empty.modality_coverage_ratios.values())
    assert len(out_empty.quality_flag_cooccurrence_df) == 784
    assert out_empty.quality_flag_cooccurrence_df["record_ratio"].isna().all()
    assert out_empty.quality_flag_cooccurrence_df["cluster_ratio"].isna().all()
    assert len(out_empty.manual_review_tables["quality_anomaly_review"]) == 0
    assert list(
        out_empty.manual_review_tables["quality_anomaly_review"].columns
    ) == list(QUALITY_ANOMALY_REVIEW_COLUMNS)

    # N > 0 với 0 cặp và 0 cờ chất lượng
    no_pair_no_flag = [
        _make_record(
            i,
            orig_exists=True,
            orig_text="Ban tin dai sach khong co co nao va thieu edited de kiem tra "
            * 2,
            edited_exists=True,
            edited_collector="ok",
            edited_integrity=True,
            edited_extracted=False,
            edited_text=None,
            audio_exists=True,
            audio_integrity=True,
            flags=[],
        )
        for i in range(1, 4)
    ]
    out_npnf = analyze_corpus_stats(
        _SyntheticEmptyCorpusContainer(
            summary_report=_build_summary_from_records(no_pair_no_flag),
            records=tuple(no_pair_no_flag),
        ),  # type: ignore[arg-type]
        cfg,
    )
    assert out_npnf.result.total_records == 3
    assert out_npnf.result.modality_coverage_ratios["has_paired_transcripts"] == 0.0
    assert out_npnf.result.eligibility_counts["paired_asr_robustness"] == 0
    assert all(v == 0 for v in out_npnf.result.quality_flag_counts.values())
    assert out_npnf.result.unique_anomaly_union_count == 0

    # 300 bản ghi (>255) cùng mang 2 cờ trên 300 cụm -> không tràn int8/uint8
    many_records = [
        _make_record(
            i,
            orig_exists=True,
            orig_text="Tin ngan qua",
            edited_exists=False,
            edited_collector="missing",
            edited_integrity=False,
            edited_extracted=False,
            audio_exists=False,
            audio_collector="missing",
            audio_integrity=False,
            flags=[
                QualityFlag.TOO_SHORT_ORIGINAL,
                QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL,
                QualityFlag.MISSING_EDITED,
                QualityFlag.MISSING_AUDIO,
            ],
        )
        for i in range(1, 301)
    ]
    many_summary = _build_summary_from_records(many_records)
    out_many = analyze_corpus_stats(
        _SyntheticEmptyCorpusContainer(
            summary_report=many_summary, records=tuple(many_records)
        ),  # type: ignore[arg-type]
        cfg,
    )
    assert out_many.result.total_records == 300
    assert out_many.result.total_clusters == 300
    assert out_many.result.quality_flag_counts[QualityFlag.TOO_SHORT_ORIGINAL] == 300
    assert (
        out_many.result.quality_flag_cluster_counts[QualityFlag.TOO_SHORT_ORIGINAL]
        == 300
    )
    pair_row = out_many.quality_flag_cooccurrence_df[
        (out_many.quality_flag_cooccurrence_df["flag_i"] == "too_short_original")
        & (
            out_many.quality_flag_cooccurrence_df["flag_j"]
            == "high_non_vn_ratio_original"
        )
    ].iloc[0]
    assert int(pair_row["record_count"]) == 300
    assert int(pair_row["cluster_count"]) == 300
    assert out_many.result.too_short_unique_count == 300
    assert out_many.result.high_non_vn_unique_count == 300
    assert out_many.result.unique_anomaly_union_count == 300
    assert len(out_many.manual_review_tables["quality_anomaly_review"]) == 300


# ---------------------------------------------------------------------------
# Nhóm 3: 28 cờ, 784 dòng, đối xứng, 2 cấp đồng xuất hiện, union 100%, công thức & đảo input
# ---------------------------------------------------------------------------


def test_quality_flags_cooccurrence_anomaly_review_and_shuffle_invariance(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Kiểm 28 cờ (784 dòng), đối xứng, đồng xuất hiện cấp cụm khác cấp record, union > quota, formula guard & bất biến hoán vị."""
    cfg = _load_test_config(
        tmp_repo,
        extra_overrides={
            "sampling": {
                "manual_review_per_stratum": 2,
                "max_manual_review_excerpt_chars": 50,
            }
        },
    )

    # Cụm dup_0001 có 2 bản ghi mang 2 cờ khác nhau (chỉ đồng xuất hiện ở cấp cụm, không cùng record)
    r1 = _make_record(
        1,
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="near",
        orig_exists=True,
        orig_text="=CMD|'/C calc'!A0 " + ("Noi dung gia lap ngan " * 2),
        edited_exists=False,
        edited_collector="missing",
        edited_integrity=False,
        edited_extracted=False,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        flags=[
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.MISSING_EDITED,
            QualityFlag.MISSING_AUDIO,
        ],
    )
    r2 = _make_record(
        2,
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="near",
        orig_exists=False,
        orig_collector="missing",
        orig_integrity=False,
        orig_extracted=False,
        edited_exists=True,
        edited_text="\t+SUM(A1:A2) " + ("Noi dung ky tu la " * 4),
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        flags=[
            QualityFlag.MISSING_ORIGINAL,
            QualityFlag.HIGH_NON_VN_RATIO_EDITED,
            QualityFlag.MISSING_AUDIO,
        ],
    )
    # Bản ghi 3..6 để |S ∪ H| = 5 > quota=2, kiểm tra lấy đủ 100% union và bảo vệ công thức -, @
    r3 = _make_record(
        3,
        orig_exists=True,
        orig_text="-100 phan tram ngan",
        edited_exists=True,
        edited_text='@HYPERLINK("http://example.invalid")',
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        flags=[
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.TOO_SHORT_EDITED,
            QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL,
            QualityFlag.MISSING_AUDIO,
        ],
    )
    r4 = _make_record(
        4,
        orig_exists=True,
        orig_text="Ngan 4",
        edited_exists=False,
        edited_collector="missing",
        edited_integrity=False,
        edited_extracted=False,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        flags=[
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.MISSING_EDITED,
            QualityFlag.MISSING_AUDIO,
        ],
    )
    r5 = _make_record(
        5,
        orig_exists=True,
        orig_text="Ngan 5",
        edited_exists=False,
        edited_collector="missing",
        edited_integrity=False,
        edited_extracted=False,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        flags=[
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.MISSING_EDITED,
            QualityFlag.MISSING_AUDIO,
        ],
    )

    ordered_records = [r1, r2, r3, r4, r5]
    corpus_ord, _ = _publish_and_load(
        tmp_repo, ordered_records, publish_phase02_outputs
    )
    out_ord = analyze_corpus_stats(corpus_ord, cfg)

    q_df = out_ord.quality_flag_cooccurrence_df
    assert list(q_df.columns) == list(QUALITY_FLAGS_COLUMNS)
    assert len(q_df) == 28 * 28 == 784
    flag_values = [f.value for f in ALL_QUALITY_FLAGS]
    assert q_df["flag_i"].tolist() == [fi for fi in flag_values for _ in flag_values]
    assert q_df["flag_j"].tolist() == [fj for _ in flag_values for fj in flag_values]

    # Đối xứng hoàn toàn
    rec_pivot = q_df.pivot(index="flag_i", columns="flag_j", values="record_count")
    clu_pivot = q_df.pivot(index="flag_i", columns="flag_j", values="cluster_count")
    assert (rec_pivot.values == rec_pivot.values.T).all()
    assert (clu_pivot.values == clu_pivot.values.T).all()

    # Đường chéo khớp quality_flag_counts và quality_flag_cluster_counts
    for flag in ALL_QUALITY_FLAGS:
        assert (
            int(rec_pivot.loc[flag.value, flag.value])
            == out_ord.result.quality_flag_counts[flag]
        )
        assert (
            int(clu_pivot.loc[flag.value, flag.value])
            == out_ord.result.quality_flag_cluster_counts[flag]
        )

    # r1 (too_short_original) và r2 (high_non_vn_ratio_edited) cùng cụm dup_0001
    assert int(rec_pivot.loc["too_short_original", "high_non_vn_ratio_edited"]) == 0
    assert int(clu_pivot.loc["too_short_original", "high_non_vn_ratio_edited"]) == 1

    # Không giới hạn bởi manual_review_per_stratum=2: lấy đủ 100% union (5 bản ghi, 4 cụm)
    assert out_ord.result.too_short_unique_count == 4
    assert out_ord.result.high_non_vn_unique_count == 2
    assert out_ord.result.unique_anomaly_union_count == 5
    rev_df = out_ord.manual_review_tables["quality_anomaly_review"]
    assert list(rev_df.columns) == list(QUALITY_ANOMALY_REVIEW_COLUMNS)
    assert len(rev_df) == 5
    assert rev_df["record_id"].tolist() == sorted(r.record_id for r in ordered_records)
    assert (rev_df["reviewer_decision"] == "").all()
    assert (rev_df["reviewer_notes"] == "").all()
    for forbidden_col in ("title", "local_key", "original_text", "edited_text"):
        assert forbidden_col not in rev_df.columns

    # Bảo vệ ô bảng tính và giới hạn độ dài trích đoạn <= 50
    by_rec = rev_df.set_index("record_id")
    ex1 = str(by_rec.loc[r1.record_id, "original_excerpt"])
    ex2 = str(by_rec.loc[r2.record_id, "edited_excerpt"])
    ex3_orig = str(by_rec.loc[r3.record_id, "original_excerpt"])
    ex3_ed = str(by_rec.loc[r3.record_id, "edited_excerpt"])
    assert ex1.startswith("'=") and len(ex1) <= 50 and ex1.endswith("...")
    assert ex2.startswith("'+") and len(ex2) <= 50 and ex2.endswith("...")
    assert ex3_orig.startswith("'-") and len(ex3_orig) <= 50
    assert ex3_ed.startswith("'@") and len(ex3_ed) <= 50

    # Đảo thứ tự input -> kết quả JSON và toàn bộ 5 bảng giống hệt nhau
    shuffled = list(ordered_records)
    random.Random(42).shuffle(shuffled)
    corpus_shuf, _ = _publish_and_load(tmp_repo, shuffled, publish_phase02_outputs)
    out_shuf = analyze_corpus_stats(corpus_shuf, cfg)
    assert out_shuf.result == out_ord.result
    pd.testing.assert_frame_equal(
        out_shuf.modality_matrix_df, out_ord.modality_matrix_df
    )
    pd.testing.assert_frame_equal(
        out_shuf.usability_matrix_df, out_ord.usability_matrix_df
    )
    pd.testing.assert_frame_equal(
        out_shuf.quality_flag_cooccurrence_df, out_ord.quality_flag_cooccurrence_df
    )
    pd.testing.assert_frame_equal(out_shuf.eligibility_df, out_ord.eligibility_df)
    pd.testing.assert_frame_equal(
        out_shuf.manual_review_tables["quality_anomaly_review"],
        out_ord.manual_review_tables["quality_anomaly_review"],
    )


# ---------------------------------------------------------------------------
# Nhóm 4: Năm nhánh eligibility, cận ngưỡng min_char_length & text_preference
# ---------------------------------------------------------------------------


def test_eligibility_five_branches_boundaries_preferences_and_cluster_non_pairing(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Kiểm cận min_char_length (49/50/51/strip), đổi text_preference, fallback, audio integrity & không ghép cặp khác record."""
    txt_49 = "a" * 49
    txt_50 = "b" * 50
    txt_51 = "c" * 51
    txt_49_padded = "   " + ("d" * 49) + "   "

    records = [
        # 1. Cụm C1: edited=49 (usable nhưng < 50), original=51 -> với edited_first KHÔNG rơi fallback sang original!
        _make_record(
            1,
            cluster_id="dup_0001",
            cluster_size=1,
            match_type="unique",
            orig_exists=True,
            orig_text=txt_51,
            edited_exists=True,
            edited_text=txt_49,
            audio_exists=True,
            audio_integrity=True,
        ),
        # 2. Cụm C2: edited không usable, fallback sang original=50 (đạt đúng ngưỡng 50)
        _make_record(
            2,
            cluster_id="dup_0002",
            cluster_size=1,
            match_type="unique",
            orig_exists=True,
            orig_text=txt_50,
            edited_exists=False,
            edited_collector="missing",
            edited_integrity=False,
            edited_extracted=False,
            audio_exists=True,
            audio_integrity=False,  # integrity audio lỗi -> loại khỏi audio_multimodal_candidates
            flags=[QualityFlag.MISSING_EDITED, QualityFlag.SHA256_MISMATCH_AUDIO],
        ),
        # 3 & 4. Cụm C3 có 2 record: rec 3 chỉ original ("  " + 49 + "  " -> strip=49), rec 4 chỉ edited (51)
        # Không được tính paired_asr_robustness dù cùng cụm!
        _make_record(
            3,
            cluster_id="dup_0003",
            cluster_size=2,
            match_type="near",
            orig_exists=True,
            orig_text=txt_49_padded,
            edited_exists=False,
            edited_collector="missing",
            edited_integrity=False,
            edited_extracted=False,
            audio_exists=False,
            audio_collector="missing",
            audio_integrity=False,
            flags=[QualityFlag.MISSING_EDITED, QualityFlag.MISSING_AUDIO],
        ),
        _make_record(
            4,
            cluster_id="dup_0003",
            cluster_size=2,
            match_type="near",
            orig_exists=False,
            orig_collector="missing",
            orig_integrity=False,
            orig_extracted=False,
            edited_exists=True,
            edited_text=txt_51,
            audio_exists=True,
            audio_integrity=True,
            flags=[QualityFlag.MISSING_ORIGINAL],
        ),
        # 5. Cụm C4: không text usable nhưng có audio hợp lệ -> không vào nhánh nào kể cả multimodal
        _make_record(
            5,
            cluster_id="dup_0004",
            cluster_size=1,
            match_type="unique",
            orig_exists=False,
            orig_collector="missing",
            orig_integrity=False,
            orig_extracted=False,
            edited_exists=False,
            edited_collector="missing",
            edited_integrity=False,
            edited_extracted=False,
            audio_exists=True,
            audio_integrity=True,
            flags=[QualityFlag.MISSING_ORIGINAL, QualityFlag.MISSING_EDITED],
        ),
    ]

    corpus, cfg_edited_first = _publish_and_load(
        tmp_repo, records, publish_phase02_outputs
    )
    out_ef = analyze_corpus_stats(corpus, cfg_edited_first)

    assert (
        out_ef.result.eligibility_counts
        == {
            "eda_usable": 4,
            "topic_discovery_clusters": 2,  # C2 (fallback orig=50) + C3 (rec 4 edited=51); C1 chọn edited=49 nên bị loại
            "paired_asr_robustness": 1,  # chỉ rec 1
            "audio_multimodal_candidates": 2,  # rec 1 + rec 4 (rec 2 audio integrity lỗi, rec 5 không có text)
            "gold_silver_pool_clusters": 3,  # C1, C2, C3
        }
    )
    elig_df = out_ef.eligibility_df
    assert list(elig_df.columns) == list(ELIGIBILITY_COLUMNS)
    by_task = elig_df.set_index("task")
    assert by_task.loc["topic_discovery_clusters", "primary_unit"] == "cluster"
    assert int(by_task.loc["topic_discovery_clusters", "record_count"]) == 2
    assert int(by_task.loc["topic_discovery_clusters", "cluster_count"]) == 2
    assert by_task.loc["gold_silver_pool_clusters", "primary_unit"] == "cluster"
    assert int(by_task.loc["gold_silver_pool_clusters", "record_count"]) == 4
    assert int(by_task.loc["gold_silver_pool_clusters", "cluster_count"]) == 3

    # Đổi text_preference sang original_first -> C1 giờ chọn original=51 nên đạt Topic Discovery (3 cụm: C1, C2, C3)
    cfg_orig_first = _load_test_config(
        tmp_repo,
        extra_overrides={"topic_discovery": {"text_preference": "original_first"}},
    )
    out_of = analyze_corpus_stats(corpus, cfg_orig_first)
    assert out_of.result.eligibility_counts["topic_discovery_clusters"] == 3


# ---------------------------------------------------------------------------
# Nhóm 5: Ví dụ đối chứng tính tay 5 bản ghi (A1, A2, B1, C1, D1)
# ---------------------------------------------------------------------------


def test_five_record_hand_computed_reference_benchmark(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Đối chứng chính xác ví dụ 5 bản ghi A1, A2, B1, C1, D1 (N=5, K=4, S=3, H=1, union=3)."""
    short_same = "Tin van ngan gia lap."  # 21 ký tự < 50
    long_text = "Ban tin thoi su tong hop gia lap phan tich kinh te va giao thong."  # 63 ký tự >= 50
    short_non_vn = "Tin ngan ky tu la \u2603\u2603\u2603\u2603\u2603\u2603"

    a1 = _make_record(
        1,
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="exact",
        orig_exists=True,
        orig_text=short_same,
        edited_exists=False,
        edited_collector="missing",
        edited_integrity=False,
        edited_extracted=False,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        flags=[
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.MISSING_EDITED,
            QualityFlag.MISSING_AUDIO,
        ],
    )
    a2 = _make_record(
        2,
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="exact",
        orig_exists=False,
        orig_collector="missing",
        orig_integrity=False,
        orig_extracted=False,
        edited_exists=True,
        edited_text=short_same,
        audio_exists=True,
        audio_collector="ok",
        audio_integrity=True,
        flags=[QualityFlag.MISSING_ORIGINAL, QualityFlag.TOO_SHORT_EDITED],
    )
    b1 = _make_record(
        3,
        cluster_id="dup_0002",
        cluster_size=1,
        match_type="unique",
        orig_exists=True,
        orig_text=short_non_vn,
        edited_exists=True,
        edited_text=short_same,
        audio_exists=True,
        audio_collector="ok",
        audio_integrity=True,
        flags=[
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.TOO_SHORT_EDITED,
            QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL,
        ],
    )
    c1 = _make_record(
        4,
        cluster_id="dup_0003",
        cluster_size=1,
        match_type="unique",
        orig_exists=True,
        orig_collector="ok",
        orig_integrity=True,
        orig_extracted=False,
        orig_text=None,
        edited_exists=False,
        edited_collector="missing",
        edited_integrity=False,
        edited_extracted=False,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        flags=[
            QualityFlag.CORRUPT_ORIGINAL_DOCX,
            QualityFlag.MISSING_EDITED,
            QualityFlag.MISSING_AUDIO,
        ],
    )
    d1 = _make_record(
        5,
        cluster_id="dup_0004",
        cluster_size=1,
        match_type="unique",
        orig_exists=False,
        orig_collector="missing",
        orig_integrity=False,
        orig_extracted=False,
        edited_exists=True,
        edited_text=long_text,
        audio_exists=True,
        audio_collector="ok",
        audio_integrity=False,
        flags=[QualityFlag.MISSING_ORIGINAL, QualityFlag.SHA256_MISMATCH_AUDIO],
    )

    corpus, cfg = _publish_and_load(
        tmp_repo, [a1, a2, b1, c1, d1], publish_phase02_outputs
    )
    assert cfg.topic_discovery.min_char_length == 50

    out = analyze_corpus_stats(corpus, cfg)
    res = out.result

    assert res.total_records == 5
    assert res.total_clusters == 4

    assert res.text_usability_by_audio_counts == {
        "both_usable__audio_true": 1,
        "both_usable__audio_false": 0,
        "original_only__audio_true": 0,
        "original_only__audio_false": 1,
        "edited_only__audio_true": 2,
        "edited_only__audio_false": 0,
        "neither_usable__audio_true": 0,
        "neither_usable__audio_false": 1,
    }
    assert res.too_short_unique_count == 3
    assert res.high_non_vn_unique_count == 1
    assert res.unique_anomaly_union_count == 3

    xy_row = out.quality_flag_cooccurrence_df[
        (out.quality_flag_cooccurrence_df["flag_i"] == "too_short_original")
        & (out.quality_flag_cooccurrence_df["flag_j"] == "too_short_edited")
    ].iloc[0]
    assert int(xy_row["record_count"]) == 1
    assert int(xy_row["cluster_count"]) == 2

    assert res.eligibility_counts == {
        "eda_usable": 4,
        "topic_discovery_clusters": 1,
        "paired_asr_robustness": 1,
        "audio_multimodal_candidates": 2,
        "gold_silver_pool_clusters": 3,
    }

    expected_pairs = [
        ("eda_usable", "record", 4, 3),
        ("topic_discovery_clusters", "cluster", 1, 1),
        ("paired_asr_robustness", "record", 1, 1),
        ("audio_multimodal_candidates", "record", 2, 2),
        ("gold_silver_pool_clusters", "cluster", 4, 3),
    ]
    actual_pairs = [
        (
            str(row["task"]),
            str(row["primary_unit"]),
            int(row["record_count"]),
            int(row["cluster_count"]),
        )
        for row in out.eligibility_df.to_dict(orient="records")
    ]
    assert actual_pairs == expected_pairs


# ---------------------------------------------------------------------------
# Nhóm 6: E2E qua CLI thật, loader thật, adapter thật, publisher thật
# ---------------------------------------------------------------------------


def test_e2e_cli_solo_and_combined_corpus_stats_with_dedup_audit(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Chạy CLI thật cho riêng corpus_stats, riêng dedup_audit và chung cả hai (1 lần load, khớp tuyệt đối)."""
    sample = _sync_records_for_e2e(load_synthetic_processed_sample())
    publish_phase02_outputs(tmp_repo, sample)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    real_loader = pipeline_mod.load_verified_corpus
    load_calls = 0

    def _spy_loader(*args: Any, **kwargs: Any) -> LoadedCorpus:
        nonlocal load_calls
        load_calls += 1
        return real_loader(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "load_verified_corpus", _spy_loader)

    # 1. Chạy riêng corpus_stats
    solo_corpus_rel = "artifacts/reports/eda_step04_corpus"
    rc_solo = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            solo_corpus_rel,
            "--modules",
            "corpus_stats",
        ],
        repo_root=tmp_repo,
    )
    cap_solo = capsys.readouterr()
    assert rc_solo == 0
    assert "[PARTIAL-RUN]" in cap_solo.out
    assert load_calls == 1

    solo_dir = tmp_repo / solo_corpus_rel
    actual_files = {
        p.relative_to(solo_dir).as_posix() for p in solo_dir.rglob("*") if p.is_file()
    }
    expected_8_files = {
        "tables/corpus_modality_matrix.csv",
        "tables/corpus_usability_matrix.csv",
        "tables/quality_flags.csv",
        "tables/eligibility.csv",
        "manual_review/quality_anomaly_review.csv",
        "eda_summary.json",
        "run_metadata.json",
        "eda_manifest.json",
    }
    assert actual_files == expected_8_files

    summary_solo = EdaSummaryReport.model_validate_json(
        (solo_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    meta_solo = RunMetadata.model_validate_json(
        (solo_dir / "run_metadata.json").read_text(encoding="utf-8")
    )
    manifest_solo = EdaOutputManifest.model_validate_json(
        (solo_dir / MANIFEST_FILENAME).read_text(encoding="utf-8")
    )

    schema_obj = json.loads(EDA_SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator(schema_obj).validate(summary_solo.model_dump(mode="json"))

    assert summary_solo.technical_status == TechnicalStatus.PARTIAL
    assert summary_solo.review_status == ReviewStatus.PENDING_HUMAN_REVIEW
    assert tuple(r.module_name for r in summary_solo.module_executions) == (
        CANONICAL_ANALYSIS_MODULES
    )
    assert (
        sum(
            r.status == ModuleRunState.COMPLETED for r in summary_solo.module_executions
        )
        == 1
    )
    assert (
        sum(r.status == ModuleRunState.NOT_RUN for r in summary_solo.module_executions)
        == 6
    )
    assert (
        sum(r.status == ModuleRunState.SKIPPED for r in summary_solo.module_executions)
        == 1
    )
    by_name_solo = {r.module_name: r for r in summary_solo.module_executions}
    assert by_name_solo["corpus_stats"].status == ModuleRunState.COMPLETED
    assert by_name_solo["category_audit"].status == ModuleRunState.SKIPPED
    assert by_name_solo["category_audit"].reason == "excluded_by_project_scope"
    assert summary_solo.category_audit is None
    assert summary_solo.corpus_stats is not None
    assert meta_solo.run_id == summary_solo.run_id == manifest_solo.run_id

    by_rel_solo = {item.relative_path: item for item in manifest_solo.artifacts}
    assert MANIFEST_FILENAME not in by_rel_solo
    assert set(by_rel_solo) == expected_8_files - {MANIFEST_FILENAME}
    for rel_path, item in by_rel_solo.items():
        disk_bytes = (solo_dir / rel_path).read_bytes()
        assert len(disk_bytes) == item.bytes
        assert hashlib.sha256(disk_bytes).hexdigest() == item.sha256
    assert (
        by_rel_solo["manual_review/quality_anomaly_review.csv"].sensitivity
        == "local_only_sensitive"
    )
    for tbl in (
        "tables/corpus_modality_matrix.csv",
        "tables/corpus_usability_matrix.csv",
        "tables/quality_flags.csv",
        "tables/eligibility.csv",
    ):
        assert by_rel_solo[tbl].sensitivity == "public_aggregate"

    # Kiểm tra header và giữ số 0 đầu trên đĩa
    mod_csv = pd.read_csv(
        solo_dir / "tables" / "corpus_modality_matrix.csv",
        dtype={"presence_code": str},
    )
    assert list(mod_csv.columns) == list(MODALITY_MATRIX_COLUMNS)
    assert mod_csv["presence_code"].tolist() == list(MODALITY_PRESENCE_CODES)
    assert len(pd.read_csv(solo_dir / "tables" / "quality_flags.csv")) == 784

    # 2. Chạy riêng dedup_audit
    solo_dedup_rel = "artifacts/reports/eda_step04_dedup"
    rc_dedup = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            solo_dedup_rel,
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_dedup == 0
    assert load_calls == 2

    # 3. Chạy chung corpus_stats dedup_audit -> 1 lần load, 2 completed, 5 not_run, 1 skipped
    combined_rel = "artifacts/reports/eda_step04_combined"
    rc_comb = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            combined_rel,
            "--modules",
            "corpus_stats",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_comb == 0
    assert load_calls == 3

    comb_dir = tmp_repo / combined_rel
    summary_comb = EdaSummaryReport.model_validate_json(
        (comb_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    assert (
        sum(
            r.status == ModuleRunState.COMPLETED for r in summary_comb.module_executions
        )
        == 2
    )
    assert (
        sum(r.status == ModuleRunState.NOT_RUN for r in summary_comb.module_executions)
        == 5
    )
    assert (
        sum(r.status == ModuleRunState.SKIPPED for r in summary_comb.module_executions)
        == 1
    )
    assert summary_comb.corpus_stats == summary_solo.corpus_stats
    assert summary_comb.dedup_audit is not None

    for rel_csv in (
        "tables/corpus_modality_matrix.csv",
        "tables/corpus_usability_matrix.csv",
        "tables/quality_flags.csv",
        "tables/eligibility.csv",
        "manual_review/quality_anomaly_review.csv",
    ):
        assert (comb_dir / rel_csv).read_bytes() == (solo_dir / rel_csv).read_bytes()


# ---------------------------------------------------------------------------
# Nhóm 7: validate-config, dry-run, guards, cờ reporting & rollback khi force thất bại
# ---------------------------------------------------------------------------


def test_cli_validate_dry_run_guards_reporting_flags_and_overwrite_rollback(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Kiểm validate-config/dry-run động theo registry, chặn guards, tắt CSV/review, review rỗng và rollback."""
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    registry = pipeline_mod._build_module_registry()
    assert {"corpus_stats", "dedup_audit"}.issubset(set(registry))
    assert "category_audit" not in registry

    registered = [name for name in ACTIVE_ANALYSIS_MODULES if name in registry]
    cfg = load_analysis_config(base_cfg_path, repo_root=tmp_repo)
    enabled = set(cfg.enabled_modules.enabled_names())
    planned = [name for name in registered if name in enabled]

    assert (
        cli_eda.main(
            ["--config", str(base_cfg_path), "--validate-config"], repo_root=tmp_repo
        )
        == 0
    )
    val_cap = capsys.readouterr()
    assert f"active_scope_modules={len(ACTIVE_ANALYSIS_MODULES)}," in val_cap.out
    assert f"registered_runners={len(registered)}," in val_cap.out

    sample = _sync_records_for_e2e(load_synthetic_processed_sample())
    publish_phase02_outputs(tmp_repo, sample)
    corpus_calls = 0
    real_analyze = pipeline_mod.analyze_corpus_stats

    def _spy_analyze(*args: Any, **kwargs: Any) -> Any:
        nonlocal corpus_calls
        corpus_calls += 1
        return real_analyze(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "analyze_corpus_stats", _spy_analyze)

    assert (
        cli_eda.main(["--config", str(base_cfg_path), "--dry-run"], repo_root=tmp_repo)
        == 0
    )
    dry_cap = capsys.readouterr()
    assert f"registered_runners=[{', '.join(registered)}]," in dry_cap.out
    assert f"planned_modules=[{', '.join(planned)}]," in dry_cap.out
    assert corpus_calls == 0
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()

    # Chặn category_audit, lặp cờ --modules, eda_v1
    for bad_argv in (
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "category_audit",
            "--output-dir",
            "artifacts/reports/bad_cat",
        ],
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "corpus_stats",
            "--modules",
            "corpus_stats",
            "--output-dir",
            "artifacts/reports/bad_rep",
        ],
        ["--config", str(base_cfg_path), "--modules", "corpus_stats"],
    ):
        assert cli_eda.main(bad_argv, repo_root=tmp_repo) == 2
        capsys.readouterr()

    # Trial bị chặn nếu chưa bật --allow-trial-input
    publish_phase02_outputs(
        tmp_repo,
        sample[:3],
        is_trial_run=True,
        interim_dir_rel="data/interim/trial",
        processed_dir_rel="data/processed/trial",
    )
    trial_cfg = tmp_repo / "configs" / "trial_step04.local.yaml"
    trial_cfg.write_text(
        (
            "paths:\n"
            "  processed_summary_path: data/processed/trial/preprocessing_summary.json\n"
            "  processed_records_path: data/processed/trial/records_v1.jsonl\n"
            "  interim_meta_path: data/interim/trial/records_interim.meta.json\n"
            "  output_dir: artifacts/reports/trial_step04\n"
        ),
        encoding="utf-8",
    )
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(trial_cfg),
                "--modules",
                "corpus_stats",
            ],
            repo_root=tmp_repo,
        )
        == 1
    )
    capsys.readouterr()

    # Tắt export_manual_review_bundles -> 7 file, không sinh manual_review, nhưng vẫn tính đủ số lượng
    publish_phase02_outputs(tmp_repo, sample)
    cfg_mr_off = _load_test_config(
        tmp_repo,
        output_dir="artifacts/reports/step04_mr_off",
        extra_overrides={"reporting": {"export_manual_review_bundles": False}},
    )
    res_mr_off = run_eda_pipeline(
        cfg_mr_off, modules=["corpus_stats"], repo_root=tmp_repo
    )
    mr_off_dir = tmp_repo / "artifacts" / "reports" / "step04_mr_off"
    assert not (mr_off_dir / "manual_review").exists()
    assert len(list(mr_off_dir.rglob("*"))) == 8  # 7 files + 1 tables/ dir
    assert len([p for p in mr_off_dir.rglob("*") if p.is_file()]) == 7
    assert (
        res_mr_off.summary is not None and res_mr_off.summary.corpus_stats is not None
    )
    assert res_mr_off.summary.corpus_stats.too_short_unique_count == 1
    assert res_mr_off.summary.corpus_stats.unique_anomaly_union_count == 1

    # Bảng review rỗng (0 dòng anomaly) -> 7 file, không tạo quality_anomaly_review.csv
    clean_only = [
        _make_record(
            1,
            orig_exists=True,
            orig_text="Ban tin sach dai du do dai cho kiem thu offline " * 2,
            edited_exists=True,
            edited_text="Ban tin sach dai du do dai cho kiem thu offline " * 2,
            audio_exists=True,
            audio_integrity=True,
        )
    ]
    publish_phase02_outputs(tmp_repo, clean_only)
    cfg_empty_rev = _load_test_config(
        tmp_repo, output_dir="artifacts/reports/step04_empty_rev"
    )
    run_eda_pipeline(cfg_empty_rev, modules=["corpus_stats"], repo_root=tmp_repo)
    empty_rev_dir = tmp_repo / "artifacts" / "reports" / "step04_empty_rev"
    assert not (empty_rev_dir / "manual_review").exists()
    assert len([p for p in empty_rev_dir.rglob("*") if p.is_file()]) == 7

    # Tắt export_csv_tables -> không xuất tables/*.csv
    cfg_no_csv = _load_test_config(
        tmp_repo,
        output_dir="artifacts/reports/step04_no_csv",
        extra_overrides={"reporting": {"export_csv_tables": False}},
    )
    run_eda_pipeline(cfg_no_csv, modules=["corpus_stats"], repo_root=tmp_repo)
    no_csv_dir = tmp_repo / "artifacts" / "reports" / "step04_no_csv"
    assert not (no_csv_dir / "tables").exists()
    assert {
        p.relative_to(no_csv_dir).as_posix()
        for p in no_csv_dir.rglob("*")
        if p.is_file()
    } == {"eda_summary.json", "run_metadata.json", "eda_manifest.json"}

    # Bảo vệ ghi đè & giữ nguyên bản cũ khi --force-overwrite thất bại
    publish_phase02_outputs(tmp_repo, sample)
    ow_rel = "artifacts/reports/step04_overwrite"
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                ow_rel,
                "--modules",
                "corpus_stats",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    capsys.readouterr()
    ow_dir = tmp_repo / ow_rel
    snap_before = _snapshot_tree_bytes(ow_dir)

    rc_no_force = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            ow_rel,
            "--modules",
            "corpus_stats",
        ],
        repo_root=tmp_repo,
    )
    cap_nf = capsys.readouterr()
    assert rc_no_force == 1
    assert "output_already_accepted" in cap_nf.err
    assert _snapshot_tree_bytes(ow_dir) == snap_before

    # Giả lập lỗi trong analyze_corpus_stats khi bật --force-overwrite -> bản cũ vẫn nguyên vẹn
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise CorpusStatsError(
            "summary_record_count_mismatch", "SENSITIVE_INTERNAL_TEXT"
        )

    monkeypatch.setattr(pipeline_mod, "analyze_corpus_stats", _boom)
    rc_fail_force = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            ow_rel,
            "--modules",
            "corpus_stats",
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    cap_ff = capsys.readouterr()
    assert rc_fail_force == 1
    assert "summary_record_count_mismatch" in cap_ff.err
    assert "SENSITIVE_INTERNAL_TEXT" not in cap_ff.err + cap_ff.out
    assert _snapshot_tree_bytes(ow_dir) == snap_before


# ---------------------------------------------------------------------------
# Nhóm 8: Chống rò rỉ PII sentinel, case `title="Audio"`, test âm & bất biến
# ---------------------------------------------------------------------------


def test_pii_sentinel_isolation_title_audio_security_and_immutability(
    tmp_repo: Path,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Chặn rò rỉ sentinel ở công khai, chạy thành công khi title='Audio', chặn mã/schema giả & giữ bất biến."""
    title_sentinel = "SENTINEL_TITLE_PRIVATE_991"
    orig_sentinel = "SENTINEL_ORIG_TRANSCRIPT_882"
    edited_sentinel = "SENTINEL_EDITED_TRANSCRIPT_773"

    r_audio_title = _make_record(
        1,
        title="Audio",
        orig_exists=True,
        orig_text=f"{orig_sentinel} ngan",
        edited_exists=False,
        edited_collector="missing",
        edited_integrity=False,
        edited_extracted=False,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        flags=[
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.MISSING_EDITED,
            QualityFlag.MISSING_AUDIO,
        ],
    )
    r_sentinel = _make_record(
        2,
        title=title_sentinel,
        orig_exists=True,
        orig_text=f"{orig_sentinel} du dai " + ("noi dung " * 8),
        edited_exists=True,
        edited_text=f"{edited_sentinel} du dai " + ("noi dung " * 8),
        audio_exists=True,
        audio_integrity=True,
        flags=[QualityFlag.HIGH_NON_VN_RATIO_EDITED],
    )

    publish_phase02_outputs(tmp_repo, [r_audio_title, r_sentinel])
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    cfg = _load_test_config(tmp_repo, output_dir="artifacts/reports/step04_audio_title")
    cfg_before = cfg.model_copy(deep=True)
    corpus = load_verified_corpus(cfg, repo_root=tmp_repo)
    records_before = tuple(r.model_copy(deep=True) for r in corpus.records)
    summary_before = corpus.summary_report.model_copy(deep=True)

    # Kiểm tra bất biến trên analyze_corpus_stats thuần
    pure_out = analyze_corpus_stats(corpus, cfg)
    assert pure_out.result.total_records == 2
    assert cfg == cfg_before
    assert corpus.summary_report == summary_before
    assert corpus.records == records_before

    # Chạy E2E thật qua CLI với title="Audio" -> phải thành công (exit 0)
    out_rel = "artifacts/reports/step04_audio_title"
    rc = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            out_rel,
            "--modules",
            "corpus_stats",
        ],
        repo_root=tmp_repo,
    )
    cap = capsys.readouterr()
    assert rc == 0
    out_dir = tmp_repo / out_rel

    # Không rò rỉ sentinel ở stdout/stderr, JSON, public CSV, header hay tên file
    for token in (
        title_sentinel,
        r_sentinel.local_key,
        r_sentinel.record_id,
        orig_sentinel,
        edited_sentinel,
    ):
        assert token not in cap.out + cap.err
    for public_file in (
        out_dir / "eda_summary.json",
        out_dir / "run_metadata.json",
        out_dir / "eda_manifest.json",
        out_dir / "tables" / "corpus_modality_matrix.csv",
        out_dir / "tables" / "corpus_usability_matrix.csv",
        out_dir / "tables" / "quality_flags.csv",
        out_dir / "tables" / "eligibility.csv",
    ):
        content = public_file.read_text(encoding="utf-8")
        for token in (
            title_sentinel,
            r_sentinel.local_key,
            r_sentinel.record_id,
            orig_sentinel,
            edited_sentinel,
        ):
            assert token not in content
        assert title_sentinel not in public_file.name

    # Giá trị chuẩn chứa "audio" được xuất đúng trong public tables
    elig_csv = (out_dir / "tables" / "eligibility.csv").read_text(encoding="utf-8")
    flags_csv = (out_dir / "tables" / "quality_flags.csv").read_text(encoding="utf-8")
    assert "audio_multimodal_candidates" in elig_csv
    assert "missing_audio" in flags_csv

    # Test âm trên cùng corpus title="Audio": không cho phép mã ngoài miền hoặc schema giả qua mặt
    summary_obj = EdaSummaryReport.model_validate_json(
        (out_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    meta_obj = RunMetadata.model_validate_json(
        (out_dir / "run_metadata.json").read_text(encoding="utf-8")
    )
    forbidden = ("Audio", title_sentinel)

    # 1. Cột giả "Audio" trong bảng chuẩn dù runner tự bịa PublicTableSchema cho phép
    fake_schema_col = {
        "corpus_modality_matrix": PublicTableSchema(
            expected_columns=("Audio",),
            column_kinds={"Audio": "int"},
        )
    }
    with pytest.raises(ReportExportError) as leak_col_exc:
        publish_partial_outputs(
            summary=summary_obj,
            run_metadata=meta_obj,
            tables={"corpus_modality_matrix": pd.DataFrame({"Audio": [1]})},
            manual_review_tables={},
            output_dir="artifacts/reports/leak_neg_1",
            repo_root=tmp_repo,
            table_schemas=fake_schema_col,
            forbidden_source_values=forbidden,
        )
    assert leak_col_exc.value.error_code == "source_data_leak_detected"

    # 2. Giá trị ngoài miền trong cột `task` của `eligibility` dù runner tự khai báo allowed_values chứa "Audio"
    fake_schema_val = {
        "eligibility": PublicTableSchema(
            expected_columns=ELIGIBILITY_COLUMNS,
            column_kinds={
                "task": "code",
                "primary_unit": "code",
                "record_count": "int",
                "total_records": "int",
                "record_ratio": "float",
                "cluster_count": "int",
                "total_clusters": "int",
                "cluster_ratio": "float",
            },
            allowed_values={
                "task": frozenset({"Audio", "audio_custom"}),
                "primary_unit": frozenset({"record"}),
            },
        )
    }
    for bad_task in ("Audio", "audio_custom"):
        with pytest.raises(ReportExportError) as leak_val_exc:
            publish_partial_outputs(
                summary=summary_obj,
                run_metadata=meta_obj,
                tables={
                    "eligibility": pd.DataFrame(
                        {
                            "task": [bad_task],
                            "primary_unit": ["record"],
                            "record_count": [1],
                            "total_records": [2],
                            "record_ratio": [0.5],
                            "cluster_count": [1],
                            "total_clusters": [2],
                            "cluster_ratio": [0.5],
                        }
                    )
                },
                manual_review_tables={},
                output_dir="artifacts/reports/leak_neg_2",
                repo_root=tmp_repo,
                table_schemas=fake_schema_val,
                forbidden_source_values=forbidden,
            )
        assert leak_val_exc.value.error_code == "source_data_leak_detected"

    # 3. Bảng không thuộc tập bảng chuẩn cố định -> vẫn chặn "has_audio" / "audio_multimodal_candidates"
    with pytest.raises(ReportExportError) as untrusted_tbl_exc:
        publish_partial_outputs(
            summary=summary_obj,
            run_metadata=meta_obj,
            tables={"untrusted_table": pd.DataFrame({"has_audio": [True]})},
            manual_review_tables={},
            output_dir="artifacts/reports/leak_neg_3",
            repo_root=tmp_repo,
            forbidden_source_values=forbidden,
        )
    assert untrusted_tbl_exc.value.error_code == "source_data_leak_detected"


# ---------------------------------------------------------------------------
# Nhóm 9 (Step 04 Revision 01): Khóa chặt hợp đồng 4 bảng chuẩn trước schema giả/thiếu
# ---------------------------------------------------------------------------


def _clone_module_output_with_table_mutation(
    base_output: ModuleRunOutput,
    *,
    table_key: str,
    mutated_df: pd.DataFrame,
    mutated_schema: PublicTableSchema | None = None,
    drop_schema: bool = False,
) -> ModuleRunOutput:
    """Sao chép tách biệt `tables` và `public_table_schemas`, tạo biến thể bằng `dataclasses.replace`."""
    new_tables: dict[str, pd.DataFrame] = {
        k: df.copy(deep=True) for k, df in base_output.tables.items()
    }
    new_tables[table_key] = mutated_df.copy(deep=True)

    new_schemas: dict[str, PublicTableSchema] = dict(base_output.public_table_schemas)
    if drop_schema:
        new_schemas.pop(table_key, None)
    elif mutated_schema is not None:
        new_schemas[table_key] = mutated_schema

    return replace(
        base_output,
        tables=new_tables,
        public_table_schemas=new_schemas,
    )


def test_rev01_canonical_eligibility_cases_a_to_d_cli_and_direct_publisher(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Tái hiện & kiểm định 4 ca A/B/C/D trên bảng `eligibility` qua cả CLI và `publish_partial_outputs`."""
    r_audio = _make_record(
        1,
        title="Audio",
        orig_exists=True,
        orig_text="Ban tin gia lap ngan de tao anomaly review",
        edited_exists=False,
        edited_collector="missing",
        edited_integrity=False,
        edited_extracted=False,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        flags=[
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.MISSING_EDITED,
            QualityFlag.MISSING_AUDIO,
        ],
    )
    r_pair = _make_record(
        2,
        title="Ban tin thu hai khong trung token loi",
        orig_exists=True,
        orig_text="Ban tin thoi su gia lap du dai cho nhanh topic discovery " * 2,
        edited_exists=True,
        edited_text="Ban tin thoi su gia lap du dai cho nhanh topic discovery " * 2,
        audio_exists=True,
        audio_integrity=True,
        flags=[],
    )
    publish_phase02_outputs(tmp_repo, [r_audio, r_pair])
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    # Tạo bản baseline hợp lệ để kiểm chứng `--force-overwrite` không phá bản cũ khi ca A-D thất bại
    overwrite_rel = "artifacts/reports/rev01_overwrite_base"
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                overwrite_rel,
                "--modules",
                "corpus_stats",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    capsys.readouterr()
    overwrite_dir = tmp_repo / overwrite_rel
    snap_before = _snapshot_tree_bytes(overwrite_dir)

    summary_obj = EdaSummaryReport.model_validate_json(
        (overwrite_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    meta_obj = RunMetadata.model_validate_json(
        (overwrite_dir / "run_metadata.json").read_text(encoding="utf-8")
    )

    cfg = _load_test_config(tmp_repo, output_dir="artifacts/reports/rev01_probe")
    corpus = load_verified_corpus(cfg, repo_root=tmp_repo)
    base_output = pipeline_mod._run_corpus_stats_module(
        corpus, cfg, corpus.dataframe_copy()
    )

    orig_elig_df = base_output.tables["eligibility"].copy(deep=True)
    orig_elig_schema = base_output.public_table_schemas["eligibility"]

    # Ca A: chỉ giữ cột `task` với schema giả 1 cột
    df_case_a = orig_elig_df[["task"]].copy(deep=True)
    schema_case_a = PublicTableSchema(
        expected_columns=("task",),
        column_kinds={"task": "code"},
        allowed_values={"task": orig_elig_schema.allowed_values["task"]},
    )
    out_case_a = _clone_module_output_with_table_mutation(
        base_output,
        table_key="eligibility",
        mutated_df=df_case_a,
        mutated_schema=schema_case_a,
    )

    # Ca B: đủ 8 header gốc, đổi dòng đầu thành `invalid_task`, schema giả mở rộng allowed_values
    df_case_bcd = orig_elig_df.copy(deep=True)
    df_case_bcd.loc[0, "task"] = "invalid_task"
    schema_case_b = PublicTableSchema(
        expected_columns=orig_elig_schema.expected_columns,
        column_kinds=orig_elig_schema.column_kinds,
        allowed_values={
            "task": orig_elig_schema.allowed_values["task"]
            | frozenset({"invalid_task"}),
            "primary_unit": orig_elig_schema.allowed_values["primary_unit"],
        },
    )
    out_case_b = _clone_module_output_with_table_mutation(
        base_output,
        table_key="eligibility",
        mutated_df=df_case_bcd,
        mutated_schema=schema_case_b,
    )

    # Ca C: như B nhưng bỏ schema của `eligibility` khỏi `public_table_schemas`
    out_case_c = _clone_module_output_with_table_mutation(
        base_output,
        table_key="eligibility",
        mutated_df=df_case_bcd,
        drop_schema=True,
    )

    # Ca D: như B nhưng giữ nguyên schema chuẩn
    out_case_d = _clone_module_output_with_table_mutation(
        base_output,
        table_key="eligibility",
        mutated_df=df_case_bcd,
    )

    cases: list[tuple[str, ModuleRunOutput]] = [
        ("case_a", out_case_a),
        ("case_b", out_case_b),
        ("case_c", out_case_c),
        ("case_d", out_case_d),
    ]

    forbidden = ("Audio", r_pair.title, r_audio.local_key, r_pair.local_key)
    for case_name, variant_out in cases:
        with monkeypatch.context() as m:
            m.setattr(
                pipeline_mod,
                "_build_module_registry",
                lambda _v=variant_out: {"corpus_stats": lambda c, cfg_a, df: _v},
            )
            fresh_rel = f"artifacts/reports/rev01_{case_name}_fresh"
            rc_fresh = cli_eda.main(
                [
                    "--config",
                    str(base_cfg_path),
                    "--output-dir",
                    fresh_rel,
                    "--modules",
                    "corpus_stats",
                ],
                repo_root=tmp_repo,
            )
            cap_fresh = capsys.readouterr()
            assert rc_fresh == 1, f"{case_name} fresh rc={rc_fresh}"
            assert "public_table_schema_violation" in cap_fresh.err, case_name
            assert "invalid_task" not in cap_fresh.out + cap_fresh.err, case_name
            assert "Traceback" not in cap_fresh.out + cap_fresh.err, case_name
            assert not (tmp_repo / fresh_rel).exists(), case_name

            rc_force = cli_eda.main(
                [
                    "--config",
                    str(base_cfg_path),
                    "--output-dir",
                    overwrite_rel,
                    "--modules",
                    "corpus_stats",
                    "--force-overwrite",
                ],
                repo_root=tmp_repo,
            )
            cap_force = capsys.readouterr()
            assert rc_force == 1, f"{case_name} force rc={rc_force}"
            assert "public_table_schema_violation" in cap_force.err, case_name
            assert "invalid_task" not in cap_force.out + cap_force.err, case_name
            assert _snapshot_tree_bytes(overwrite_dir) == snap_before, case_name

        # Tái hiện & kiểm chứng trực tiếp qua `publish_partial_outputs`
        direct_rel = f"artifacts/reports/rev01_{case_name}_direct"
        with pytest.raises(ReportExportError) as direct_exc:
            publish_partial_outputs(
                summary=summary_obj,
                run_metadata=meta_obj,
                tables=variant_out.tables,
                manual_review_tables={},
                output_dir=direct_rel,
                repo_root=tmp_repo,
                table_schemas=variant_out.public_table_schemas,
                forbidden_source_values=forbidden,
            )
        assert direct_exc.value.error_code == "public_table_schema_violation", case_name
        assert not (tmp_repo / direct_rel).exists(), case_name


@pytest.mark.parametrize(
    ("table_key", "mutation_mode"),
    [
        ("corpus_modality_matrix", "bad_code_fake_schema"),
        ("corpus_modality_matrix", "bad_code_no_schema"),
        ("corpus_modality_matrix", "wrong_type"),
        ("corpus_modality_matrix", "missing_column"),
        ("corpus_modality_matrix", "extra_column"),
        ("corpus_modality_matrix", "swapped_columns"),
        ("corpus_usability_matrix", "bad_code_fake_schema"),
        ("corpus_usability_matrix", "bad_code_no_schema"),
        ("corpus_usability_matrix", "wrong_type"),
        ("corpus_usability_matrix", "missing_column"),
        ("corpus_usability_matrix", "extra_column"),
        ("corpus_usability_matrix", "swapped_columns"),
        ("quality_flags", "bad_code_i_fake_schema"),
        ("quality_flags", "bad_code_j_no_schema"),
        ("quality_flags", "wrong_type"),
        ("quality_flags", "missing_column"),
        ("quality_flags", "extra_column"),
        ("quality_flags", "swapped_columns"),
        ("eligibility", "bad_task_fake_schema"),
        ("eligibility", "bad_unit_no_schema"),
        ("eligibility", "wrong_type"),
        ("eligibility", "missing_column"),
        ("eligibility", "extra_column"),
        ("eligibility", "swapped_columns"),
        ("ELIGIBILITY", "bad_unit_no_schema"),
        ("Eligibility.CSV", "missing_column"),
        ("Corpus_Modality_Matrix.csv", "bad_code_no_schema"),
        ("QUALITY_FLAGS", "bad_code_i_fake_schema"),
        ("eligibility", "relaxed_schema_only_valid_df"),
    ],
)
def test_rev01_parameterized_four_canonical_tables_schema_enforcement(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    table_key: str,
    mutation_mode: str,
) -> None:
    """Kiểm định tham số hóa cả 4 bảng chuẩn Step 04 (kể cả hoa/thường & `.csv`) trước mọi sai lệch hợp đồng."""
    r_audio = _make_record(
        1,
        title="Audio",
        orig_exists=True,
        orig_text="Ban tin gia lap dai du cho kiem thu bang chuan " * 2,
        edited_exists=True,
        edited_text="Ban tin gia lap dai du cho kiem thu bang chuan " * 2,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        flags=[QualityFlag.MISSING_AUDIO],
    )
    publish_phase02_outputs(tmp_repo, [r_audio])
    cfg = _load_test_config(tmp_repo, output_dir="artifacts/reports/rev01_param_base")
    corpus = load_verified_corpus(cfg, repo_root=tmp_repo)
    base_output = pipeline_mod._run_corpus_stats_module(
        corpus, cfg, corpus.dataframe_copy()
    )

    out_dir_base = "artifacts/reports/rev01_param_pub_base"
    run_eda_pipeline(
        _load_test_config(tmp_repo, output_dir=out_dir_base),
        modules=["corpus_stats"],
        repo_root=tmp_repo,
    )
    base_path = tmp_repo / out_dir_base
    summary_obj = EdaSummaryReport.model_validate_json(
        (base_path / "eda_summary.json").read_text(encoding="utf-8")
    )
    meta_obj = RunMetadata.model_validate_json(
        (base_path / "run_metadata.json").read_text(encoding="utf-8")
    )

    stem_cf = table_key.casefold().removesuffix(".csv")

    tables = {k: df.copy(deep=True) for k, df in base_output.tables.items()}
    schemas = dict(base_output.public_table_schemas)
    orig_df = tables.pop(stem_cf)
    orig_schema = schemas.pop(stem_cf)

    df = orig_df.copy(deep=True)
    new_schema: PublicTableSchema | None = orig_schema

    if mutation_mode in ("bad_code_fake_schema", "bad_code_no_schema"):
        if stem_cf == "corpus_modality_matrix":
            col, bad_val = "presence_code", "222"
        else:
            col, bad_val = "text_usability_group", "invalid_group"
        df[col] = df[col].astype(object)
        df.loc[0, col] = bad_val
        if mutation_mode.endswith("fake_schema"):
            new_schema = PublicTableSchema(
                expected_columns=orig_schema.expected_columns,
                column_kinds=orig_schema.column_kinds,
                allowed_values={
                    **orig_schema.allowed_values,
                    col: orig_schema.allowed_values[col] | frozenset({bad_val}),
                },
            )
        else:
            new_schema = None
    elif mutation_mode in ("bad_code_i_fake_schema", "bad_code_j_no_schema"):
        col = "flag_i" if "i_" in mutation_mode else "flag_j"
        df[col] = df[col].astype(object)
        df.loc[0, col] = "invalid_flag"
        if mutation_mode.endswith("fake_schema"):
            new_schema = PublicTableSchema(
                expected_columns=orig_schema.expected_columns,
                column_kinds=orig_schema.column_kinds,
                allowed_values={
                    **orig_schema.allowed_values,
                    col: orig_schema.allowed_values[col] | frozenset({"invalid_flag"}),
                },
            )
        else:
            new_schema = None
    elif mutation_mode in ("bad_task_fake_schema", "bad_unit_no_schema"):
        col, bad_val = (
            ("task", "invalid_task")
            if "task" in mutation_mode
            else ("primary_unit", "invalid_unit")
        )
        df[col] = df[col].astype(object)
        df.loc[0, col] = bad_val
        if mutation_mode.endswith("fake_schema"):
            new_schema = PublicTableSchema(
                expected_columns=orig_schema.expected_columns,
                column_kinds=orig_schema.column_kinds,
                allowed_values={
                    **orig_schema.allowed_values,
                    col: orig_schema.allowed_values[col] | frozenset({bad_val}),
                },
            )
        else:
            new_schema = None
    elif mutation_mode == "wrong_type":
        df["record_count"] = df["record_count"].astype(object)
        df.loc[0, "record_count"] = 1.5
        new_schema = PublicTableSchema(
            expected_columns=orig_schema.expected_columns,
            column_kinds={**orig_schema.column_kinds, "record_count": "float"},
            allowed_values=orig_schema.allowed_values,
        )
    elif mutation_mode == "missing_column":
        cols = list(df.columns[:-1])
        df = df[cols].copy(deep=True)
        new_schema = PublicTableSchema(
            expected_columns=tuple(cols),
            column_kinds={c: orig_schema.column_kinds[c] for c in cols},
            allowed_values={
                c: v for c, v in orig_schema.allowed_values.items() if c in cols
            },
        )
    elif mutation_mode == "extra_column":
        df["extra_metric"] = 1
        new_schema = PublicTableSchema(
            expected_columns=tuple(df.columns),
            column_kinds={**orig_schema.column_kinds, "extra_metric": "int"},
            allowed_values=orig_schema.allowed_values,
        )
    elif mutation_mode == "swapped_columns":
        cols = list(df.columns)
        cols[0], cols[1] = cols[1], cols[0]
        df = df[cols].copy(deep=True)
        new_schema = PublicTableSchema(
            expected_columns=tuple(cols),
            column_kinds=orig_schema.column_kinds,
            allowed_values=orig_schema.allowed_values,
        )
    elif mutation_mode == "relaxed_schema_only_valid_df":
        new_schema = PublicTableSchema(
            expected_columns=orig_schema.expected_columns,
            column_kinds=orig_schema.column_kinds,
            allowed_values={
                "task": orig_schema.allowed_values["task"]
                | frozenset({"invalid_task"}),
                "primary_unit": orig_schema.allowed_values["primary_unit"],
            },
        )
    else:
        raise AssertionError(f"Unknown mutation_mode: {mutation_mode}")

    tables[table_key] = df
    if new_schema is not None:
        schemas[table_key] = new_schema

    target_rel = "artifacts/reports/rev01_param_fail"
    with pytest.raises(ReportExportError) as exc_info:
        publish_partial_outputs(
            summary=summary_obj,
            run_metadata=meta_obj,
            tables=tables,
            manual_review_tables={},
            output_dir=target_rel,
            repo_root=tmp_repo,
            table_schemas=schemas,
            forbidden_source_values=("Audio", r_audio.local_key),
        )
    assert exc_info.value.error_code == "public_table_schema_violation"
    assert not (tmp_repo / target_rel).exists()

    # Bảng ngoài Step 04 không có schema vẫn hoạt động bình thường
    custom_rel = "artifacts/reports/rev01_custom_table_ok"
    manifest_custom = publish_partial_outputs(
        summary=summary_obj,
        run_metadata=meta_obj,
        tables={"custom_summary": pd.DataFrame({"metric_code": ["ok"], "n": [2]})},
        manual_review_tables={},
        output_dir=custom_rel,
        repo_root=tmp_repo,
        forbidden_source_values=("Audio", r_audio.local_key),
    )
    assert any(
        item.relative_path == "tables/custom_summary.csv"
        for item in manifest_custom.artifacts
    )


def test_rev01_trial_skip_sha256_usability_policy(tmp_repo: Path) -> None:
    """Bảo vệ hành vi `trial` + `skip_sha256` đã quy định cho `analyze_corpus_stats`."""
    cfg = _load_test_config(tmp_repo)
    rec = _make_record(
        1,
        orig_exists=True,
        orig_integrity=False,
        orig_extracted=True,
        orig_text="Ban tin gia lap dung cho kiem thu chinh sach trial skip sha256 " * 2,
        edited_exists=False,
        edited_collector="missing",
        edited_integrity=False,
        edited_extracted=False,
        audio_exists=False,
        audio_collector="missing",
        audio_integrity=False,
        has_paired_override=False,
    )

    for is_trial, skip_sha, expected_ratio in (
        (True, True, 1.0),
        (True, False, 0.0),
        (False, False, 0.0),
    ):
        summary = _build_summary_from_records(
            [rec], is_trial_run=is_trial, skip_sha256=skip_sha
        )
        out = analyze_corpus_stats(
            _SyntheticEmptyCorpusContainer(summary_report=summary, records=(rec,)),  # type: ignore[arg-type]
            cfg,
        )
        assert (
            out.result.modality_coverage_ratios["has_usable_original"] == expected_ratio
        )
