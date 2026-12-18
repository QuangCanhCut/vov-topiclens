"""Kiểm thử Phase 03 Step 07 (`asr_analysis.py`) — S01 đến S16 và bộ đối chứng A, B, C.

Toàn bộ kiểm thử chạy offline trên dữ liệu tổng hợp (synthetic) trong `tmp_repo`,
không đọc dữ liệu VOV thật, không tải tokenizer/model và không gọi API ngoài.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import math
import random
import unicodedata
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from pydantic import ValidationError

import vov_data_analysis.asr_analysis as asr_mod
import vov_data_analysis.pipeline as pipeline_mod
import vov_data_analysis.report as report_mod
from scripts import run_eda as cli_eda
from vov_data_analysis.config import AnalysisConfig, load_analysis_config
from vov_data_analysis.loader import LoadedCorpus, load_verified_corpus
from vov_data_analysis.pipeline import run_eda_pipeline
from vov_data_analysis.report import (
    MANIFEST_FILENAME,
    ReportExportError,
    get_canonical_public_table_schema,
    publish_partial_outputs,
)
from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    EDA_PIPELINE_VERSION,
    EDA_SCHEMA_VERSION,
    AsrAnalysisResult,
    EdaOutputManifest,
    EdaSummaryReport,
    InputFingerprints,
    ModuleExecutionRecord,
    ModuleRunState,
    ReviewStatus,
    RunMetadata,
    TechnicalStatus,
    compute_config_snapshot_sha256,
)
from vov_data_preprocessing.normalizer import normalize_for_exact_match
from vov_data_preprocessing.quality import (
    compute_non_vietnamese_char_ratio,
    compute_pair_metrics,
    compute_repetition_ratio,
)
from vov_data_preprocessing.schemas import (
    DedupSummary,
    FileStateSummary,
    ModalitySummary,
    ProcessedRecord,
    QualityFlag,
    SafeConfigSnapshot,
    SummaryReport,
)

HEX_A = "a" * 64
HEX_B = "b" * 64
HEX_C = "c" * 64
HEX_D = "d" * 64
CANONICAL_CER_KEYS = (
    "clean_or_near_exact",
    "minor_asr_or_edits",
    "moderate_divergence",
    "heavy_divergence",
    "extreme_or_rewrite",
)
EXPECTED_DIVERGENCE_METRICS = (
    "pair_char_similarity",
    "pair_cer_proxy",
    "pair_wer_proxy",
    "pair_length_ratio",
    "word_repetition_ratio_original",
    "word_repetition_ratio_edited",
    "word_repetition_ratio_diff",
    "non_vietnamese_char_ratio_original",
    "non_vietnamese_char_ratio_edited",
    "non_vietnamese_char_ratio_diff",
    *CANONICAL_CER_KEYS,
    "length_below_min",
    "length_above_max",
    "length_extreme",
)
EXPECTED_DIVERGENCE_COLS = (
    "metric",
    "count",
    "denominator",
    "ratio",
    "extreme_overlap_count",
    "mean",
    "std",
    "min",
    "p10",
    "p25",
    "p50",
    "p75",
    "p90",
    "p95",
    "p99",
    "max",
    "iqr",
)
EXPECTED_TEMPLATE_COLS = (
    "candidate_no",
    "variant",
    "edge",
    "doc_freq",
    "denominator",
    "doc_freq_ratio",
    "pattern_chars",
    "pattern_units",
)
EXPECTED_MANUAL_COLS = (
    "sample_no",
    "row_no",
    "original_excerpt",
    "edited_excerpt",
    "review_decision",
    "review_note",
)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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
    orig_text: str | None,
    edited_text: str | None,
    cluster_id: str | None = None,
    cluster_size: int = 1,
    match_type: str = "unique",
    has_audio: bool = True,
    orig_integrity: bool = True,
    edited_integrity: bool = True,
    orig_extraction: bool | None = None,
    edited_extraction: bool | None = None,
    orig_collector: str | None = None,
    edited_collector: str | None = None,
    override_pair_metrics: dict[str, float | None] | None = None,
    override_has_paired: bool | None = None,
    override_aux_metrics: dict[str, float | None] | None = None,
    title: str | None = None,
    quality_flags: list[QualityFlag] | None = None,
) -> ProcessedRecord:
    local_key = f"{idx:024d}"
    record_id = f"rec_{local_key}"
    has_orig = orig_text is not None
    has_edit = edited_text is not None

    if orig_extraction is None:
        orig_extraction = has_orig
    if edited_extraction is None:
        edited_extraction = has_edit
    if orig_collector is None:
        orig_collector = "ok" if has_orig else "missing"
    if edited_collector is None:
        edited_collector = "ok" if has_edit else "missing"

    orig_usable = (
        has_orig
        and orig_extraction is True
        and isinstance(orig_text, str)
        and bool(orig_text.strip())
    )
    edit_usable = (
        has_edit
        and edited_extraction is True
        and isinstance(edited_text, str)
        and bool(edited_text.strip())
    )

    if override_has_paired is not None:
        has_paired = override_has_paired
    else:
        has_paired = orig_usable and edit_usable and orig_integrity and edited_integrity

    if has_paired:
        if override_pair_metrics is not None:
            pair_m = override_pair_metrics
        else:
            pair_m = compute_pair_metrics(orig_text, edited_text)
    else:
        pair_m = {
            "pair_char_similarity": None,
            "pair_cer_proxy": None,
            "pair_wer_proxy": None,
            "pair_length_ratio": None,
        }

    rep_orig = (
        compute_repetition_ratio(orig_text)
        if orig_usable and orig_text is not None
        else None
    )
    rep_edit = (
        compute_repetition_ratio(edited_text)
        if edit_usable and edited_text is not None
        else None
    )
    non_vn_orig = (
        compute_non_vietnamese_char_ratio(orig_text)
        if orig_usable and orig_text is not None
        else None
    )
    non_vn_edit = (
        compute_non_vietnamese_char_ratio(edited_text)
        if edit_usable and edited_text is not None
        else None
    )
    if override_aux_metrics is not None:
        rep_orig = override_aux_metrics.get("word_repetition_ratio_original", rep_orig)
        rep_edit = override_aux_metrics.get("word_repetition_ratio_edited", rep_edit)
        non_vn_orig = override_aux_metrics.get(
            "non_vietnamese_char_ratio_original", non_vn_orig
        )
        non_vn_edit = override_aux_metrics.get(
            "non_vietnamese_char_ratio_edited", non_vn_edit
        )

    if edit_usable and edited_text is not None:
        dedup_variant = "edited"
        norm_src = normalize_for_exact_match(edited_text) or edited_text
        exact_hash: str | None = _sha256_text(norm_src)
    elif orig_usable and orig_text is not None:
        dedup_variant = "original"
        norm_src = normalize_for_exact_match(orig_text) or orig_text
        exact_hash = _sha256_text(norm_src)
    else:
        dedup_variant = "none"
        exact_hash = None

    c_id = cluster_id if cluster_id is not None else f"dup_{idx:04d}"
    return ProcessedRecord(
        record_id=record_id,
        local_key=local_key,
        duplicate_cluster_id=c_id,
        duplicate_cluster_size=cluster_size,
        duplicate_match_type=match_type,  # type: ignore[arg-type]
        dedup_source_variant=dedup_variant,  # type: ignore[arg-type]
        exact_text_hash=exact_hash,
        title=title if title is not None else f"Ban tin tong hop so {idx:03d}",
        has_original_docx=has_orig,
        has_edited_docx=has_edit,
        has_audio=has_audio,
        original_state=_make_state(
            collector_status=orig_collector,
            file_exists=has_orig,
            integrity_passed=has_orig and orig_integrity,
            extraction_succeeded=orig_extraction if has_orig else False,
        ),
        edited_state=_make_state(
            collector_status=edited_collector,
            file_exists=has_edit,
            integrity_passed=has_edit and edited_integrity,
            extraction_succeeded=edited_extraction if has_edit else False,
        ),
        audio_state=_make_state(
            collector_status="ok" if has_audio else "missing",
            file_exists=has_audio,
            integrity_passed=has_audio,
            extraction_succeeded=None,
        ),
        audio_rel_path=f"audio/{local_key}.mp3" if has_audio else None,
        audio_bytes=1024 if has_audio else None,
        original_text=orig_text,
        edited_text=edited_text,
        char_count_original=len(orig_text) if orig_usable and orig_text else 0,
        word_count_original=len(orig_text.split()) if orig_usable and orig_text else 0,
        char_count_edited=len(edited_text) if edit_usable and edited_text else 0,
        word_count_edited=(
            len(edited_text.split()) if edit_usable and edited_text else 0
        ),
        word_repetition_ratio_original=rep_orig,
        word_repetition_ratio_edited=rep_edit,
        non_vietnamese_char_ratio_original=non_vn_orig,
        non_vietnamese_char_ratio_edited=non_vn_edit,
        has_paired_transcripts=has_paired,
        pair_char_similarity=pair_m["pair_char_similarity"],
        pair_cer_proxy=pair_m["pair_cer_proxy"],
        pair_wer_proxy=pair_m["pair_wer_proxy"],
        pair_length_ratio=pair_m["pair_length_ratio"],
        quality_flags=list(quality_flags or []),
    )


def _build_corpus_from_records(
    records: Sequence[ProcessedRecord],
    *,
    is_trial_run: bool = False,
    skip_sha256: bool = False,
) -> LoadedCorpus:
    clusters: dict[str, tuple[int, str]] = {}
    empty_count = 0
    for rec in records:
        if rec.dedup_source_variant == "none":
            empty_count += 1
        clusters[rec.duplicate_cluster_id] = (
            rec.duplicate_cluster_size,
            rec.duplicate_match_type,
        )
    hist: dict[str, int] = {}
    for size, _ in clusters.values():
        key = str(size)
        hist[key] = hist.get(key, 0) + 1
    dedup = DedupSummary(
        total_clusters=len(clusters),
        singleton_clusters=sum(1 for _, mt in clusters.values() if mt == "unique"),
        exact_clusters=sum(1 for _, mt in clusters.values() if mt == "exact"),
        near_clusters=sum(1 for _, mt in clusters.values() if mt == "near"),
        records_in_multi_clusters=sum(
            1 for r in records if r.duplicate_cluster_size > 1
        ),
        empty_or_unusable_records=empty_count,
        cluster_size_histogram=hist,
    )
    summary = SummaryReport(
        pipeline_version="0.1.0",
        schema_version="1.0.0",
        run_timestamp_utc="2026-12-19T00:00:00Z",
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
            limit=len(records) if (is_trial_run and not skip_sha256) else None,
        ),
        total_records=len(records),
        modalities={
            "original": ModalitySummary(
                file_exists_count=sum(1 for r in records if r.has_original_docx)
            ),
            "edited": ModalitySummary(
                file_exists_count=sum(1 for r in records if r.has_edited_docx)
            ),
            "audio": ModalitySummary(
                file_exists_count=sum(1 for r in records if r.has_audio)
            ),
        },
        quality_flag_counts={},
        deduplication=dedup,
        output_files=[],
    )
    fps = InputFingerprints(
        processed_summary_sha256=HEX_A,
        processed_records_sha256=HEX_B,
        interim_meta_sha256=HEX_C,
        phase02_schema_version="1.0.0",
        phase02_total_records=max(1, len(records)),
        phase02_from_interim=True,
        is_trial_input=is_trial_run,
    )
    return LoadedCorpus(
        summary_report=summary,
        records=tuple(records),
        input_fingerprints=fps,
    )


def _load_cfg(tmp_repo: Path, **overrides: Any) -> AnalysisConfig:
    base = tmp_repo / "configs" / "analysis.example.yaml"
    merged_overrides = dict(overrides)
    if "paths" not in merged_overrides:
        merged_overrides["paths"] = {"output_dir": "artifacts/reports/step07_test"}
    return load_analysis_config(
        base,
        cli_overrides=merged_overrides,
        repo_root=tmp_repo,
    )


def _make_bundle_for_publish(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    asr_output: asr_mod.AsrAnalysisOutput,
    *,
    run_id: str = "run_20261219T010000Z_deadbeef",
    total_records_override: int | None = None,
) -> tuple[
    EdaSummaryReport, RunMetadata, dict[str, pd.DataFrame], dict[str, pd.DataFrame]
]:
    safe_cfg = config.to_safe_snapshot()
    cfg_sha = compute_config_snapshot_sha256(safe_cfg)
    fps = corpus.input_fingerprints
    if total_records_override is not None:
        fps = fps.model_copy(update={"phase02_total_records": total_records_override})
    exec_records = [
        ModuleExecutionRecord(
            module_name=name,  # type: ignore[arg-type]
            status=(
                ModuleRunState.COMPLETED
                if name == "asr_analysis"
                else (
                    ModuleRunState.SKIPPED
                    if name == "category_audit"
                    else ModuleRunState.NOT_RUN
                )
            ),
            duration_sec=0.05 if name == "asr_analysis" else None,
            reason=(
                None
                if name == "asr_analysis"
                else (
                    "excluded_by_project_scope"
                    if name == "category_audit"
                    else "not_selected_for_partial_run"
                )
            ),
            resource_fingerprints={},
        )
        for name in CANONICAL_ANALYSIS_MODULES
    ]
    summary = EdaSummaryReport(
        eda_schema_version=EDA_SCHEMA_VERSION,
        run_id=run_id,
        technical_status=TechnicalStatus.PARTIAL,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=fps.is_trial_input,
        input_fingerprints=fps,
        safe_config=safe_cfg,
        module_executions=exec_records,
        asr_analysis=asr_output.result,
        warnings=[],
    )
    now = datetime(2026, 12, 19, 1, 0, 0, tzinfo=UTC)
    meta = RunMetadata(
        run_id=run_id,
        started_at_utc=now,
        completed_at_utc=now,
        eda_pipeline_version=EDA_PIPELINE_VERSION,
        eda_schema_version=EDA_SCHEMA_VERSION,
        seed=config.seed,
        git_commit="abc1234",
        input_fingerprints=fps,
        safe_config=safe_cfg,
        config_snapshot_sha256=cfg_sha,
        module_executions=exec_records,
    )
    tables = {
        "asr_divergence_summary": asr_output.divergence_summary_df.copy(),
        "asr_template_patterns": asr_output.template_patterns_df.copy(),
    }
    manual = {k: v.copy() for k, v in asr_output.manual_review_tables.items()}
    return summary, meta, tables, manual


def _sync_safe_config(
    summary: EdaSummaryReport,
    meta: RunMetadata,
    safe_cfg_updates: dict[str, Any],
) -> tuple[EdaSummaryReport, RunMetadata]:
    new_safe = summary.safe_config.model_copy(update=safe_cfg_updates)
    new_sha = compute_config_snapshot_sha256(new_safe)
    return (
        summary.model_copy(update={"safe_config": new_safe}),
        meta.model_copy(
            update={"safe_config": new_safe, "config_snapshot_sha256": new_sha}
        ),
    )


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _read_csv_raw_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


# ==============================================================================
# Bộ đối chứng A — Vector tổng hợp (pure helpers)
# ==============================================================================


def test_ref_dataset_a_vector_math_and_diff_median_sign() -> None:
    """Bộ đối chứng A: xác minh số học vector CER/WER/ratio, giao cực đoan, hợp quota và median(diff)."""
    cer = [0.0, 0.02, 0.10, 0.25, 0.50, 0.80, 1.25, 1.50]
    wer = [0.0, 0.05, 0.15, 0.30, 0.55, 0.90, 1.40, 1.60]
    ratio = [1.0, 1.0, 1.0, 1.0, 0.50, 2.00, 0.40, 2.50]
    sim = [1.0, 0.98, 0.90, 0.75, 0.50, 0.40, 0.30, 0.20]

    vec = asr_mod.compute_asr_vector_metrics(
        similarities=sim,
        cer_values=cer,
        wer_values=wer,
        length_ratios=ratio,
        rep_orig=[0.1, 0.2, 0.9],
        rep_edit=[0.6, 0.1, 0.4],
        non_vn_orig=[0.0, 0.05],
        non_vn_edit=[0.02, 0.01],
        cer_bins=(0.0, 0.02, 0.10, 0.25, 0.50),
        extreme_min=0.5,
        extreme_max=2.0,
    )
    assert vec.paired_count == 8
    assert [vec.cer_stratum_counts[k] for k in CANONICAL_CER_KEYS] == [1, 1, 1, 1, 4]
    assert sum(vec.cer_stratum_counts.values()) == 8
    assert [vec.cer_extreme_overlap_counts[k] for k in CANONICAL_CER_KEYS] == [
        0,
        0,
        0,
        0,
        2,
    ]
    assert vec.below_min_count == 1
    assert vec.above_max_count == 1
    assert vec.extreme_count == 2
    assert vec.cer_stats is not None
    assert vec.wer_stats is not None
    assert vec.length_ratio_stats is not None
    assert vec.similarity_stats is not None
    assert vec.cer_stats.mean == pytest.approx(0.5525, abs=1e-12)
    assert vec.cer_stats.p50 == pytest.approx(0.375, abs=1e-12)
    assert vec.wer_stats.mean == pytest.approx(0.61875, abs=1e-12)
    assert vec.wer_stats.p50 == pytest.approx(0.425, abs=1e-12)
    assert vec.length_ratio_stats.mean == pytest.approx(1.175, abs=1e-12)
    assert vec.length_ratio_stats.p50 == pytest.approx(1.0, abs=1e-12)
    assert vec.repetition_diff_median == pytest.approx(0.1, abs=1e-12)
    assert vec.repetition_diff_median != pytest.approx(-0.2, abs=1e-6)
    assert vec.non_vn_diff_median == pytest.approx(0.01, abs=1e-12)

    df = vec.divergence_summary_df
    assert tuple(df.columns) == EXPECTED_DIVERGENCE_COLS
    assert tuple(df["metric"].tolist()) == EXPECTED_DIVERGENCE_METRICS
    by_m = df.set_index("metric")
    for k, exp_ratio in zip(
        CANONICAL_CER_KEYS, [0.125, 0.125, 0.125, 0.125, 0.5], strict=True
    ):
        assert float(by_m.loc[k, "ratio"]) == pytest.approx(exp_ratio, abs=1e-12)
    assert float(by_m.loc["length_extreme", "ratio"]) == pytest.approx(0.25, abs=1e-12)

    # Hợp quota=15 trên 8 cặp (cùng 2 cặp cực đoan) cho đúng 8 dòng duy nhất
    sel = asr_mod.select_manual_review_samples(
        record_ids=[f"rec_{i:024d}" for i in range(1, 9)],
        row_nos=list(range(1, 9)),
        cer_strata=[
            asr_mod.classify_cer_stratum(c, (0.0, 0.02, 0.10, 0.25, 0.50)) for c in cer
        ],
        length_ratios=ratio,
        extreme_min=0.5,
        extreme_max=2.0,
        per_stratum=15,
        random_seed=42,
    )
    assert len(sel.selected_record_ids) == 8
    assert len(set(sel.selected_record_ids)) == 8


# ==============================================================================
# S01 — Denominator P, audio independence, same cluster, no cross-pairing
# ==============================================================================


def test_s01_pairing_rules_audio_independence_and_no_cross_record_pairing(
    tmp_repo: Path,
) -> None:
    """S01: chỉ nhận bản có cặp cùng record; thiếu audio vẫn tính; cùng cụm không nhân đôi/ghép chéo."""
    records = [
        _make_record(
            1,
            orig_text="Ban tin kinh te sang thu hai tai Ha Noi.",
            edited_text="Ban tin kinh te sang thu hai tai Ha Noi.",
            has_audio=False,
        ),
        _make_record(
            2,
            orig_text="Ban tin thoi su buoi sang ve giao thong do thi.",
            edited_text="Ban tin thoi su buoi sang ve giao thong.",
            cluster_id="dup_0002",
            cluster_size=2,
            match_type="exact",
            has_audio=True,
        ),
        _make_record(
            3,
            orig_text="Ban tin thoi su buoi sang ve giao thong do thi.",
            edited_text="Ban tin thoi su buoi sang ve giao thong.",
            cluster_id="dup_0002",
            cluster_size=2,
            match_type="exact",
            has_audio=False,
        ),
        _make_record(
            4,
            orig_text="Chi co ban goc ASR thuoc cum bo sung nhau.",
            edited_text=None,
            cluster_id="dup_0003",
            cluster_size=2,
            match_type="near",
        ),
        _make_record(
            5,
            orig_text=None,
            edited_text="Chi co ban bien tap thuoc cung cum khong duoc ghep cheo.",
            cluster_id="dup_0003",
            cluster_size=2,
            match_type="near",
        ),
    ]
    corpus = _build_corpus_from_records(records)
    cfg = _load_cfg(tmp_repo)
    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)

    assert out.result.paired_transcript_count == 3
    assert out.result.is_screening_signal_only is True
    assert sum(out.result.cer_stratum_counts.values()) == 3
    by_m = out.divergence_summary_df.set_index("metric")
    assert int(by_m.loc["pair_cer_proxy", "denominator"]) == 3
    assert int(by_m.loc["pair_cer_proxy", "count"]) == 3


# ==============================================================================
# S02 — Contract contradictions, trial/skip_sha256, duplicates, invalid numerics
# ==============================================================================


def test_s02_contract_violations_trial_skip_sha_and_no_source_leak(
    tmp_repo: Path,
) -> None:
    """S02: phát hiện cờ mâu thuẫn, trial có/không skip SHA, duplicate identity, bool/NaN/Inf/out-of-range."""
    secret = "SENTINEL_S02_SECRET_VALUE"
    cfg = _load_cfg(tmp_repo)

    # 1. Cờ True nhưng integrity_passed=False trên official run -> lỗi
    rec_bad_integrity = _make_record(
        1,
        orig_text=f"Noi dung {secret} ban goc",
        edited_text=f"Noi dung {secret} ban sua",
        orig_integrity=False,
        override_has_paired=True,
        override_pair_metrics={
            "pair_char_similarity": 1.0,
            "pair_cer_proxy": 0.0,
            "pair_wer_proxy": 0.0,
            "pair_length_ratio": 1.0,
        },
        title=secret,
    )
    corpus_bad = _build_corpus_from_records([rec_bad_integrity], is_trial_run=False)
    with pytest.raises(asr_mod.AsrAnalysisError) as exc_int:
        asr_mod.analyze_asr_and_transcript_quality(corpus_bad, cfg)
    assert exc_int.value.error_code == "paired_flag_state_mismatch"
    assert secret not in str(exc_int.value)
    assert rec_bad_integrity.record_id not in str(exc_int.value)

    # 2. Trial + skip_sha256=True: integrity_passed=False vẫn hợp lệ
    corpus_trial_ok = _build_corpus_from_records(
        [rec_bad_integrity], is_trial_run=True, skip_sha256=True
    )
    out_trial = asr_mod.analyze_asr_and_transcript_quality(corpus_trial_ok, cfg)
    assert out_trial.result.paired_transcript_count == 1

    # 3. Trial nhưng skip_sha256=False: vẫn phải chặn
    corpus_trial_no_skip = _build_corpus_from_records(
        [rec_bad_integrity], is_trial_run=True, skip_sha256=False
    )
    with pytest.raises(asr_mod.AsrAnalysisError) as exc_trial:
        asr_mod.analyze_asr_and_transcript_quality(corpus_trial_no_skip, cfg)
    assert exc_trial.value.error_code == "paired_flag_state_mismatch"

    # 4. Cờ False nhưng cả hai bản đều usable -> lỗi mâu thuẫn
    rec_false_usable = _make_record(
        2,
        orig_text="Ban goc day du noi dung.",
        edited_text="Ban sua day du noi dung.",
        override_has_paired=False,
    )
    with pytest.raises(asr_mod.AsrAnalysisError) as exc_false:
        asr_mod.analyze_asr_and_transcript_quality(
            _build_corpus_from_records([rec_false_usable]), cfg
        )
    assert exc_false.value.error_code == "paired_flag_state_mismatch"

    # 5. Thiếu một trường pair_* trên bản ghi có cờ True (dùng model_construct mô phỏng bypass)
    valid = _make_record(3, orig_text="A b c", edited_text="A b c")
    missing_cer = valid.model_copy(update={"pair_cer_proxy": None})
    with pytest.raises(asr_mod.AsrAnalysisError) as exc_miss:
        asr_mod.analyze_asr_and_transcript_quality(
            _build_corpus_from_records([missing_cer]), cfg
        )
    assert exc_miss.value.error_code == "missing_required_pair_metric"

    # 6. Duplicate identity
    with pytest.raises(asr_mod.AsrAnalysisError) as exc_dup:
        asr_mod.analyze_asr_and_transcript_quality(
            _build_corpus_from_records([valid, valid]), cfg
        )
    assert exc_dup.value.error_code == "duplicate_record_identity"

    # 7. bool/NaN/Inf/âm/out-of-range trên vector/record
    for bad_val in (True, False, float("nan"), float("inf"), float("-inf"), -0.01):
        bad_rec = valid.model_copy(update={"pair_cer_proxy": bad_val})
        with pytest.raises(asr_mod.AsrAnalysisError) as exc_num:
            asr_mod.analyze_asr_and_transcript_quality(
                _build_corpus_from_records([bad_rec]), cfg
            )
        assert exc_num.value.error_code == "invalid_numeric_value"
        assert secret not in str(exc_num.value)

    bad_sim = valid.model_copy(update={"pair_char_similarity": 1.01})
    with pytest.raises(asr_mod.AsrAnalysisError) as exc_sim:
        asr_mod.analyze_asr_and_transcript_quality(
            _build_corpus_from_records([bad_sim]), cfg
        )
    assert exc_sim.value.error_code == "invalid_numeric_value"

    bad_len = valid.model_copy(update={"pair_length_ratio": 0.0})
    with pytest.raises(asr_mod.AsrAnalysisError) as exc_len:
        asr_mod.analyze_asr_and_transcript_quality(
            _build_corpus_from_records([bad_len]), cfg
        )
    assert exc_len.value.error_code == "invalid_numeric_value"

    bad_aux = valid.model_copy(update={"word_repetition_ratio_original": 1.2})
    with pytest.raises(asr_mod.AsrAnalysisError) as exc_aux:
        asr_mod.analyze_asr_and_transcript_quality(
            _build_corpus_from_records([bad_aux]), cfg
        )
    assert exc_aux.value.error_code == "invalid_numeric_value"


# ==============================================================================
# S03 — CER thresholds, nextafter boundaries, custom bins, invalid bin lists
# ==============================================================================


def test_s03_cer_boundaries_nextafter_and_bin_validation(tmp_repo: Path) -> None:
    """S03: kiểm định từng biên 0, 0.02, 0.10, 0.25, 0.50 bằng nextafter, CER > 1 và config sai."""
    bins = (0.0, 0.02, 0.10, 0.25, 0.50)
    assert asr_mod.classify_cer_stratum(0.0, bins) == "clean_or_near_exact"
    assert (
        asr_mod.classify_cer_stratum(math.nextafter(0.02, -math.inf), bins)
        == "clean_or_near_exact"
    )
    assert asr_mod.classify_cer_stratum(0.02, bins) == "minor_asr_or_edits"
    assert (
        asr_mod.classify_cer_stratum(math.nextafter(0.10, -math.inf), bins)
        == "minor_asr_or_edits"
    )
    assert asr_mod.classify_cer_stratum(0.10, bins) == "moderate_divergence"
    assert (
        asr_mod.classify_cer_stratum(math.nextafter(0.25, -math.inf), bins)
        == "moderate_divergence"
    )
    assert asr_mod.classify_cer_stratum(0.25, bins) == "heavy_divergence"
    assert (
        asr_mod.classify_cer_stratum(math.nextafter(0.50, -math.inf), bins)
        == "heavy_divergence"
    )
    assert asr_mod.classify_cer_stratum(0.50, bins) == "extreme_or_rewrite"
    assert asr_mod.classify_cer_stratum(1.85, bins) == "extreme_or_rewrite"

    custom_bins = (0.0, 0.05, 0.15, 0.30, 0.60)
    assert asr_mod.classify_cer_stratum(0.03, custom_bins) == "clean_or_near_exact"
    assert asr_mod.classify_cer_stratum(0.55, custom_bins) == "heavy_divergence"
    assert asr_mod.classify_cer_stratum(0.60, custom_bins) == "extreme_or_rewrite"

    for bad_bins in (
        [0.0, 0.5],
        [0.0, 0.1, 0.2, 0.3],
        [0.0, 0.02, 0.1, 0.25, 0.5, 0.8],
        [0.01, 0.02, 0.1, 0.25, 0.5],
        [0.0, 0.1, 0.1, 0.25, 0.5],
        [0.0, 0.02, float("nan"), 0.25, 0.5],
        [0.0, 0.02, 0.1, 0.25, float("inf")],
        [False, 0.02, 0.1, 0.25, 0.5],
    ):
        with pytest.raises(asr_mod.AsrAnalysisError) as exc_bin:
            asr_mod.validate_cer_severity_bins(bad_bins)  # type: ignore[arg-type]
        assert exc_bin.value.error_code == "invalid_cer_severity_bins"

    # Cấu hình YAML hợp lệ ở config.py (chỉ 2 mốc) phải bị asr_analysis từ chối rõ ràng
    cfg_two = _load_cfg(tmp_repo, asr_analysis={"cer_severity_bins": [0.0, 0.5]})
    corpus = _build_corpus_from_records(
        [_make_record(1, orig_text="Abc def", edited_text="Abc def")]
    )
    with pytest.raises(asr_mod.AsrAnalysisError) as exc_cfg:
        asr_mod.analyze_asr_and_transcript_quality(corpus, cfg_two)
    assert exc_cfg.value.error_code == "invalid_cer_severity_bins"


# ==============================================================================
# S04 — Extreme length ratios & overlaps across CER strata
# ==============================================================================


def test_s04_length_ratio_boundaries_custom_and_multi_stratum_overlap() -> None:
    """S04: đúng biên 0.5/2.0 không cực đoan; nextafter trong/ngoài; giao trên nhiều tầng CER."""
    ratios = [
        math.nextafter(0.5, -math.inf),
        0.5,
        1.0,
        2.0,
        math.nextafter(2.0, math.inf),
    ]
    cers = [0.01, 0.05, 0.15, 0.30, 0.60]
    vec = asr_mod.compute_asr_vector_metrics(
        similarities=[0.9] * 5,
        cer_values=cers,
        wer_values=cers,
        length_ratios=ratios,
        rep_orig=[],
        rep_edit=[],
        non_vn_orig=[],
        non_vn_edit=[],
        cer_bins=(0.0, 0.02, 0.10, 0.25, 0.50),
        extreme_min=0.5,
        extreme_max=2.0,
    )
    assert vec.below_min_count == 1
    assert vec.above_max_count == 1
    assert vec.extreme_count == 2
    assert vec.cer_extreme_overlap_counts == {
        "clean_or_near_exact": 1,
        "minor_asr_or_edits": 0,
        "moderate_divergence": 0,
        "heavy_divergence": 0,
        "extreme_or_rewrite": 1,
    }
    assert sum(vec.cer_extreme_overlap_counts.values()) == vec.extreme_count

    vec_custom = asr_mod.compute_asr_vector_metrics(
        similarities=[0.9] * 5,
        cer_values=cers,
        wer_values=cers,
        length_ratios=ratios,
        rep_orig=[],
        rep_edit=[],
        non_vn_orig=[],
        non_vn_edit=[],
        cer_bins=(0.0, 0.02, 0.10, 0.25, 0.50),
        extreme_min=0.8,
        extreme_max=1.5,
    )
    assert vec_custom.below_min_count == 2
    assert vec_custom.above_max_count == 2
    assert vec_custom.extreme_count == 4


# ==============================================================================
# S05 — All four distributions, singleton, constant vector, >1 preserved
# ==============================================================================


def test_s05_distributions_singleton_and_constant_vector() -> None:
    """S05: P=1 cho std=0; vector hằng cho iqr=0, std=0; bảo toàn CER/WER > 1."""
    single = asr_mod.compute_asr_vector_metrics(
        similarities=[0.42],
        cer_values=[1.75],
        wer_values=[2.5],
        length_ratios=[3.2],
        rep_orig=[0.25],
        rep_edit=[0.25],
        non_vn_orig=[0.0],
        non_vn_edit=[0.0],
        cer_bins=(0.0, 0.02, 0.10, 0.25, 0.50),
        extreme_min=0.5,
        extreme_max=2.0,
    )
    assert single.cer_stats is not None
    assert single.cer_stats.count == 1
    assert single.cer_stats.std == 0.0
    assert single.cer_stats.iqr == 0.0
    assert single.cer_stats.max == 1.75
    assert single.wer_stats is not None and single.wer_stats.max == 2.5
    assert single.similarity_stats is not None and single.similarity_stats.mean == 0.42

    const = asr_mod.compute_asr_vector_metrics(
        similarities=[0.8, 0.8, 0.8],
        cer_values=[0.2, 0.2, 0.2],
        wer_values=[0.3, 0.3, 0.3],
        length_ratios=[1.1, 1.1, 1.1],
        rep_orig=[],
        rep_edit=[],
        non_vn_orig=[],
        non_vn_edit=[],
        cer_bins=(0.0, 0.02, 0.10, 0.25, 0.50),
        extreme_min=0.5,
        extreme_max=2.0,
    )
    assert const.cer_stats is not None
    assert const.cer_stats.std == pytest.approx(0.0, abs=1e-12)
    assert const.cer_stats.iqr == pytest.approx(0.0, abs=1e-12)
    assert const.cer_stats.min == const.cer_stats.max == pytest.approx(0.2)


# ==============================================================================
# S06 — Auxiliary ratios missing one/both sides, one valid / one all-null
# ==============================================================================


def test_s06_auxiliary_ratios_missing_sides_and_independent_denominators(
    tmp_repo: Path,
) -> None:
    """S06: thiếu một phía tỷ lệ phụ vẫn giữ cặp trong CER; chỉ tính trên giao hai phía hợp lệ."""
    records = [
        _make_record(
            1,
            orig_text="Tu",
            edited_text="Mot hai ba bon",
            override_aux_metrics={
                "word_repetition_ratio_original": None,
                "word_repetition_ratio_edited": 0.0,
                "non_vietnamese_char_ratio_original": 0.10,
                "non_vietnamese_char_ratio_edited": 0.02,
            },
        ),
        _make_record(
            2,
            orig_text="Mot hai ba",
            edited_text="Mot hai ba bon",
            override_aux_metrics={
                "word_repetition_ratio_original": None,
                "word_repetition_ratio_edited": None,
                "non_vietnamese_char_ratio_original": 0.04,
                "non_vietnamese_char_ratio_edited": 0.06,
            },
        ),
        _make_record(
            3,
            orig_text="Alpha beta gamma",
            edited_text="Alpha beta delta",
            override_aux_metrics={
                "word_repetition_ratio_original": None,
                "word_repetition_ratio_edited": None,
                "non_vietnamese_char_ratio_original": 0.0,
                "non_vietnamese_char_ratio_edited": None,
            },
        ),
    ]
    out = asr_mod.analyze_asr_and_transcript_quality(
        _build_corpus_from_records(records), _load_cfg(tmp_repo)
    )
    assert out.result.paired_transcript_count == 3
    assert out.result.repetition_diff_median is None
    assert out.result.non_vn_diff_median == pytest.approx(0.03, abs=1e-12)
    by_m = out.divergence_summary_df.set_index("metric")
    assert int(by_m.loc["word_repetition_ratio_diff", "count"]) == 0
    assert pd.isna(by_m.loc["word_repetition_ratio_diff", "mean"])
    assert int(by_m.loc["non_vietnamese_char_ratio_diff", "count"]) == 2
    assert float(by_m.loc["non_vietnamese_char_ratio_diff", "ratio"]) == pytest.approx(
        2 / 3, abs=1e-12
    )
    assert float(by_m.loc["non_vietnamese_char_ratio_diff", "mean"]) == pytest.approx(
        float(by_m.loc["non_vietnamese_char_ratio_original", "mean"])
        - float(by_m.loc["non_vietnamese_char_ratio_edited", "mean"]),
        abs=1e-12,
    )


# ==============================================================================
# S07 — P = 0 on non-empty corpus
# ==============================================================================


def test_s07_zero_paired_records_on_non_empty_corpus(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """S07: P=0 -> COMPLETED, 5 tầng=0, stats/median=None, 18 dòng ratio=None, 0-row template, không file manual."""
    records = [
        _make_record(1, orig_text="Chi co ban goc so mot.", edited_text=None),
        _make_record(2, orig_text=None, edited_text="Chi co ban sua so hai."),
    ]
    publish_phase02_outputs(tmp_repo, records=records)
    cfg = _load_cfg(tmp_repo)
    run_res = run_eda_pipeline(cfg, modules=["asr_analysis"], repo_root=tmp_repo)
    assert run_res.executed_modules == ("asr_analysis",)
    assert run_res.summary is not None
    res = run_res.summary.asr_analysis
    assert res is not None
    assert res.paired_transcript_count == 0
    assert res.cer_proxy_stats is None
    assert res.wer_proxy_stats is None
    assert res.length_ratio_stats is None
    assert res.repetition_diff_median is None
    assert res.non_vn_diff_median is None
    assert res.extreme_length_ratio_count == 0
    assert res.template_candidate_count == 0
    assert res.is_screening_signal_only is True
    assert res.cer_stratum_counts == {k: 0 for k in CANONICAL_CER_KEYS}

    out_dir = tmp_repo / "artifacts" / "reports" / "step07_test"
    assert not (out_dir / "manual_review" / "asr_divergence_samples.csv").exists()
    div_hdr, div_rows = _read_csv_raw_rows(
        out_dir / "tables" / "asr_divergence_summary.csv"
    )
    assert tuple(div_hdr) == EXPECTED_DIVERGENCE_COLS
    assert len(div_rows) == 18
    for row in div_rows:
        assert row["count"] == "0"
        assert row["denominator"] == "0"
        assert row["ratio"] == ""
        assert row["mean"] == ""
    tpl_hdr, tpl_rows = _read_csv_raw_rows(
        out_dir / "tables" / "asr_template_patterns.csv"
    )
    assert tuple(tpl_hdr) == EXPECTED_TEMPLATE_COLS
    assert tpl_rows == []


# ==============================================================================
# S08 & S09 + Bộ đối chứng B — Template detection & local lookup
# ==============================================================================


def test_ref_dataset_b_and_s08_s09_templates_and_local_lookup(tmp_repo: Path) -> None:
    """Bộ đối chứng B + S08/S09: tiền tố/hậu tố, NFC/NFD, cắt ranh giới từ, ngưỡng 0.50/0.51, subsumption, P=1."""
    intro_nfc = "Kính chào quý thính giả"
    intro_nfd = unicodedata.normalize("NFD", intro_nfc)
    outro = "cảm ơn quý vị đã lắng nghe"

    records = [
        _make_record(
            1,
            orig_text=f"{intro_nfc} mot hai ba bon nam",
            edited_text=f"Noi dung khac mot hai ba {outro}",
        ),
        _make_record(
            2,
            orig_text=f"  {intro_nfd.upper()}   sau bay tam chin muoi",
            edited_text=f"Noi dung khac sau bay tam {outro.upper()}",
        ),
        _make_record(
            3,
            orig_text=f"{intro_nfc} muoi mot muoi hai muoi ba",
            edited_text="Noi dung khong co mau ket thuc so ba.",
        ),
        _make_record(
            4,
            orig_text=f"{intro_nfc} {intro_nfc} muoi bon muoi lam",
            edited_text="Noi dung khong co mau ket thuc so bon.",
        ),
        # Đưa câu mở đầu vào giữa văn bản -> không được tăng df
        _make_record(
            5,
            orig_text=f"Mo dau khac {intro_nfc} phan cuoi khac",
            edited_text="Noi dung so nam khong co mau dau cuoi.",
        ),
        _make_record(
            6,
            orig_text="Ban tin sau noi dung rieng biet hoan toan.",
            edited_text="Ban tin sau noi dung rieng biet hoan toan.",
        ),
        _make_record(
            7,
            orig_text="Tin ngan bay.",
            edited_text="Tin ngan bay.",
        ),
        _make_record(
            8,
            orig_text="!!! ??? ... ---",
            edited_text="Ban tin tam chi co dau cau o ban goc.",
        ),
    ]
    corpus = _build_corpus_from_records(records)

    cfg_50 = _load_cfg(
        tmp_repo,
        asr_analysis={"template_min_doc_freq_ratio": 0.50, "template_edge_chars": 160},
    )
    out_50 = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg_50)
    tpl_50 = out_50.template_patterns_df
    assert tuple(tpl_50.columns) == EXPECTED_TEMPLATE_COLS
    assert len(tpl_50) == 1
    assert tpl_50.iloc[0]["variant"] == "original"
    assert tpl_50.iloc[0]["edge"] == "prefix"
    assert int(tpl_50.iloc[0]["doc_freq"]) == 4
    assert int(tpl_50.iloc[0]["denominator"]) == 8
    assert float(tpl_50.iloc[0]["doc_freq_ratio"]) == pytest.approx(0.5, abs=1e-12)
    assert intro_nfc.casefold() not in tpl_50.to_csv(index=False).casefold()

    # Ngưỡng 0.51 làm ứng viên 4/8 biến mất
    cfg_51 = _load_cfg(
        tmp_repo,
        asr_analysis={"template_min_doc_freq_ratio": 0.51, "template_edge_chars": 160},
    )
    out_51 = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg_51)
    assert len(out_51.template_patterns_df) == 0

    # Ngưỡng 0.25 bắt được cả hậu tố độc lập ở edited (2/8)
    cfg_25 = _load_cfg(
        tmp_repo,
        asr_analysis={"template_min_doc_freq_ratio": 0.25, "template_edge_chars": 160},
    )
    out_25 = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg_25)
    pairs = set(
        zip(
            out_25.template_patterns_df["variant"],
            out_25.template_patterns_df["edge"],
            out_25.template_patterns_df["doc_freq"],
            strict=True,
        )
    )
    assert ("original", "prefix", 4) in pairs
    assert ("edited", "suffix", 2) in pairs
    # Không lộ chuỗi mẫu trong bảng công khai
    csv_blob = out_25.template_patterns_df.to_csv(index=False).casefold()
    assert "kính chào" not in csv_blob
    assert "lắng nghe" not in csv_blob

    # Helper tra cứu nội bộ trả đúng pattern + row_no theo fingerprint
    lookup = asr_mod.lookup_template_candidates_local(corpus, cfg_25)
    assert (
        lookup.processed_records_sha256
        == corpus.input_fingerprints.processed_records_sha256
    )
    by_cand = {item.candidate_no: item for item in lookup.matches}
    prefix_match = next(
        m for m in by_cand.values() if m.variant == "original" and m.edge == "prefix"
    )
    assert prefix_match.normalized_pattern == intro_nfc.casefold()
    assert prefix_match.matched_row_nos == (1, 2, 3, 4)

    # Kiểm tra edge_chars=20 chỉ nhận ranh giới từ nguyên vẹn (không cắt giữa từ "giả")
    cfg_tight = _load_cfg(
        tmp_repo,
        asr_analysis={"template_min_doc_freq_ratio": 0.25, "template_edge_chars": 20},
    )
    tight_lookup = asr_mod.lookup_template_candidates_local(corpus, cfg_tight)
    orig_tight = [
        m
        for m in tight_lookup.matches
        if m.variant == "original" and m.edge == "prefix"
    ]
    assert len(orig_tight) == 1
    assert orig_tight[0].normalized_pattern == "kính chào quý thính"
    assert orig_tight[0].pattern_chars <= 20
    assert orig_tight[0].pattern_units == 4
    assert all(m.pattern_chars <= 20 for m in tight_lookup.matches)

    # P=1 -> không bao giờ coi mẫu xuất hiện 1 lần là template
    one_corpus = _build_corpus_from_records([records[0]])
    out_one = asr_mod.analyze_asr_and_transcript_quality(one_corpus, cfg_25)
    assert out_one.result.template_candidate_count == 0
    assert len(out_one.template_patterns_df) == 0

    # Kiểm tra sai số số thực 0.14 * 100 = 14.000000000000002 (phải nhận df=14/100)
    assert asr_mod.meets_template_df_threshold(14, 100, 0.14) is True
    assert asr_mod.meets_template_df_threshold(13, 100, 0.14) is False


def test_s09_template_subsumption_keeps_diverging_support(tmp_repo: Path) -> None:
    """S09: giữ cả cụm ngắn khi phần mở rộng có df thấp hơn; loại cụm ngắn có cùng tập record."""
    records = [
        _make_record(
            1,
            orig_text="Chao mung quy vi den voi ban tin kinh te sang.",
            edited_text="Mot.",
        ),
        _make_record(
            2,
            orig_text="Chao mung quy vi den voi ban tin kinh te chieu.",
            edited_text="Hai.",
        ),
        _make_record(
            3,
            orig_text="Chao mung quy vi den voi chuong trinh the thao.",
            edited_text="Ba.",
        ),
    ]
    cfg = _load_cfg(
        tmp_repo,
        asr_analysis={"template_min_doc_freq_ratio": 0.50, "template_edge_chars": 160},
    )
    corpus = _build_corpus_from_records(records)
    lookup = asr_mod.lookup_template_candidates_local(corpus, cfg)
    orig_prefixes = [
        (m.normalized_pattern, m.doc_freq)
        for m in lookup.matches
        if m.variant == "original" and m.edge == "prefix"
    ]
    assert ("chao mung quy vi den voi", 3) in orig_prefixes
    assert ("chao mung quy vi den voi ban tin kinh te", 2) in orig_prefixes
    assert len(orig_prefixes) == 2


# ==============================================================================
# S10 — Stratified sampling, balance, dedup union, blinding, determinism
# ==============================================================================


def test_s10_sampling_quota_balance_union_blinding_and_determinism(
    tmp_repo: Path,
) -> None:
    """S10: hơn quota mỗi tầng, nhóm rỗng, quota=1, giao CER & extreme, cân bằng 2 phía, đảo input."""
    records: list[ProcessedRecord] = []
    # Tạo 4 cặp cho từng tầng trong 4 tầng (bỏ trống tầng moderate)
    for stratum_idx, cer_val in enumerate((0.0, 0.05, 0.30, 0.80)):
        for k in range(4):
            idx = stratum_idx * 10 + k + 1
            ratio = 1.0
            if stratum_idx == 3 and k == 0:
                ratio = 0.2
            elif stratum_idx == 3 and k == 1:
                ratio = 3.0
            elif stratum_idx == 2 and k == 0:
                ratio = 0.3
            elif stratum_idx == 2 and k == 1:
                ratio = 2.8
            records.append(
                _make_record(
                    idx,
                    orig_text=f"Ban goc mau {idx:02d} noi dung phan tang.",
                    edited_text=f"Ban sua mau {idx:02d} noi dung phan tang.",
                    override_pair_metrics={
                        "pair_char_similarity": 0.7,
                        "pair_cer_proxy": cer_val,
                        "pair_wer_proxy": cer_val,
                        "pair_length_ratio": ratio,
                    },
                )
            )

    cfg = _load_cfg(
        tmp_repo,
        sampling={"random_seed": 42, "manual_review_per_stratum": 2},
    )
    corpus_a = _build_corpus_from_records(records)
    rng = random.Random(999)
    shuffled = list(records)
    rng.shuffle(shuffled)
    corpus_b = _build_corpus_from_records(shuffled)

    out_a = asr_mod.analyze_asr_and_transcript_quality(corpus_a, cfg)
    out_b = asr_mod.analyze_asr_and_transcript_quality(corpus_b, cfg)
    df_a = out_a.manual_review_tables["asr_divergence_samples"]
    df_b = out_b.manual_review_tables["asr_divergence_samples"]
    assert tuple(df_a.columns) == EXPECTED_MANUAL_COLS
    assert df_a.equals(df_b)
    assert df_a["row_no"].is_unique
    assert df_a["sample_no"].tolist() == list(range(1, len(df_a) + 1))
    assert (df_a["review_decision"] == "").all()
    assert (df_a["review_note"] == "").all()

    # Seed khác cho thứ tự/mẫu khác khi có đủ ứng viên
    cfg_other_seed = _load_cfg(
        tmp_repo,
        sampling={"random_seed": 123, "manual_review_per_stratum": 2},
    )
    out_other = asr_mod.analyze_asr_and_transcript_quality(corpus_a, cfg_other_seed)
    df_other = out_other.manual_review_tables["asr_divergence_samples"]
    assert df_a["row_no"].tolist() != df_other["row_no"].tolist()

    # Helper kiểm tra cân bằng hai phía cực đoan khi quota >= 2
    sel = asr_mod.select_manual_review_samples(
        record_ids=[r.record_id for r in records],
        row_nos=list(range(1, len(records) + 1)),
        cer_strata=[
            asr_mod.classify_cer_stratum(
                float(r.pair_cer_proxy), (0.0, 0.02, 0.10, 0.25, 0.50)
            )
            for r in records
        ],
        length_ratios=[float(r.pair_length_ratio) for r in records],
        extreme_min=0.5,
        extreme_max=2.0,
        per_stratum=2,
        random_seed=42,
    )
    assert len(sel.extreme_below_selected) == 1
    assert len(sel.extreme_above_selected) == 1
    assert len(sel.selected_record_ids) == len(set(sel.selected_record_ids))
    # Không cắt mất cặp đã chọn bởi lượt CER nếu cùng tầng với cặp từ lượt cực đoan
    assert len(sel.selected_record_ids) <= min(len(records), 6 * 2)

    # quota=1
    sel_q1 = asr_mod.select_manual_review_samples(
        record_ids=[r.record_id for r in records],
        row_nos=list(range(1, len(records) + 1)),
        cer_strata=[
            asr_mod.classify_cer_stratum(
                float(r.pair_cer_proxy), (0.0, 0.02, 0.10, 0.25, 0.50)
            )
            for r in records
        ],
        length_ratios=[float(r.pair_length_ratio) for r in records],
        extreme_min=0.5,
        extreme_max=2.0,
        per_stratum=1,
        random_seed=42,
    )
    assert len(sel_q1.extreme_draw_ids) == 1
    assert len(sel_q1.selected_record_ids) <= 6


# ==============================================================================
# S11 — PII sanitization, CSV round-trip, formula neutralization, no leaks
# ==============================================================================


def test_s11_sanitization_formula_neutralization_and_zero_leaks(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """S11: dấu phẩy/nháy, xuống dòng, BOM, control char, tiền tố công thức = + - @ và không rò PII."""
    pii_name = "NGUYEN_VAN_GIA_LAP_999"
    tricky_orig = f'\ufeff  =SUM(A1:A2), "{pii_name}"\n\t\x00dong hai ' + "x" * 120
    tricky_edit = f'  \ufeff+12345; @cmd\r\n-abc "{pii_name}" ' + "y" * 120
    records = [
        _make_record(
            1,
            orig_text=tricky_orig,
            edited_text=tricky_edit,
            title=f"Tieu de nhay cam {pii_name}",
        )
    ]
    publish_phase02_outputs(tmp_repo, records=records)
    rc = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--modules",
            "asr_analysis",
            "--output-dir",
            "artifacts/reports/s11_test",
        ],
        repo_root=tmp_repo,
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert pii_name not in captured.out
    assert pii_name not in captured.err

    out_dir = tmp_repo / "artifacts" / "reports" / "s11_test"
    for pub_rel in (
        "tables/asr_divergence_summary.csv",
        "tables/asr_template_patterns.csv",
        "eda_summary.json",
        "run_metadata.json",
        "eda_manifest.json",
    ):
        content = (out_dir / pub_rel).read_text(encoding="utf-8")
        assert pii_name not in content
        assert records[0].record_id not in content

    hdr, rows = _read_csv_raw_rows(
        out_dir / "manual_review" / "asr_divergence_samples.csv"
    )
    assert tuple(hdr) == EXPECTED_MANUAL_COLS
    assert len(rows) == 1
    for col in ("original_excerpt", "edited_excerpt"):
        val = rows[0][col]
        assert len(val) <= 400
        assert "\ufeff" not in val
        assert "\n" not in val and "\r" not in val and "\x00" not in val
        assert val.startswith("'")
        assert not any(unicodedata.category(ch) in {"Cc", "Cf"} for ch in val)

    # Kiểm tra trực tiếp độ dài sau khi thêm ' và ... ở biên nhỏ
    short_san = asr_mod.sanitize_review_cell(
        "  \ufeff=12345678901234567890", max_chars=12
    )
    assert len(short_san) <= 12
    assert short_san.startswith("'")
    assert short_san.endswith("...")


# ==============================================================================
# Bộ đối chứng C & S12 — Real Phase 02 quality.py E2E + immutability
# ==============================================================================


def test_ref_dataset_c_and_s12_real_phase02_integration_and_immutability(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Bộ đối chứng C + S12: tính bằng quality.py thật, đối chiếu tay, xác nhận chiều ratio, E2E CLI."""
    # Ví dụ tính tay độc lập:
    # orig = "ab cde" (6 chars, 2 words), edit = "ab" (2 chars, 1 word)
    # Levenshtein chars = 4 -> CER = 4/2 = 2.0 (>1)
    # Levenshtein words = 1 -> WER = 1/1 = 1.0
    # length_ratio = 6/2 = 3.0 (>2.0, chứng minh len(original) / len(edited))
    hand_m = compute_pair_metrics("ab cde", "ab")
    assert hand_m["pair_cer_proxy"] == pytest.approx(2.0)
    assert hand_m["pair_wer_proxy"] == pytest.approx(1.0)
    assert hand_m["pair_length_ratio"] == pytest.approx(3.0)

    intro = "Kính chào quý thính giả"
    records = [
        _make_record(
            1,
            orig_text=f"{intro} ban tin nong nghiep hom nay tai mien tay.",
            edited_text=f"{intro} ban tin nong nghiep hom nay tai mien tay.",
        ),
        _make_record(
            2,
            orig_text=f"{intro} ban tin giao thong quoc lo mot hom nay.",
            edited_text=f"{intro} ban tin giao thong quoc lo mot hom nay.",
        ),
        _make_record(
            3,
            orig_text=f"{intro} chuong trinh y te cong dong mua he nam nay.",
            edited_text=f"{intro} chuong trinh y te cong dong mua he nay.",
        ),
        _make_record(
            4,
            orig_text="ab cde",
            edited_text="ab",
            cluster_id="dup_0004",
            cluster_size=1,
            match_type="unique",
        ),
        _make_record(
            5,
            orig_text="Mot",
            edited_text="Mot hai ba bon nam sau bay tam chin muoi",
            cluster_id="dup_0005",
            cluster_size=1,
            match_type="unique",
        ),
        _make_record(
            6,
            orig_text="Chi co ban goc trong cum cap doi.",
            edited_text=None,
            cluster_id="dup_0006",
            cluster_size=2,
            match_type="near",
        ),
        _make_record(
            7,
            orig_text=None,
            edited_text="Chi co ban bien tap trong cung cum.",
            cluster_id="dup_0006",
            cluster_size=2,
            match_type="near",
        ),
    ]
    # Kiểm chứng record 5 có word_repetition_ratio_original=None hợp lệ từ quality.py thật
    assert records[4].word_repetition_ratio_original is None
    assert records[3].pair_length_ratio == pytest.approx(3.0)
    assert records[3].pair_cer_proxy == pytest.approx(2.0)
    assert (
        records[4].pair_length_ratio is not None and records[4].pair_length_ratio < 0.5
    )

    publish_phase02_outputs(tmp_repo, records=records)
    cfg = _load_cfg(
        tmp_repo,
        paths={"output_dir": "artifacts/reports/ref_c"},
        asr_analysis={"template_min_doc_freq_ratio": 0.50},
    )
    corpus = load_verified_corpus(cfg, repo_root=tmp_repo)
    before_records_json = [r.model_dump(mode="json") for r in corpus.records]
    before_cfg_json = cfg.model_dump(mode="json")

    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
    assert [r.model_dump(mode="json") for r in corpus.records] == before_records_json
    assert cfg.model_dump(mode="json") == before_cfg_json
    assert out.result.paired_transcript_count == 5
    assert out.result.cer_stratum_counts == {
        "clean_or_near_exact": 2,
        "minor_asr_or_edits": 1,
        "moderate_divergence": 0,
        "heavy_divergence": 0,
        "extreme_or_rewrite": 2,
    }
    assert out.result.extreme_length_ratio_count == 2
    assert out.result.template_candidate_count == 2
    assert set(
        zip(
            out.template_patterns_df["variant"],
            out.template_patterns_df["edge"],
            out.template_patterns_df["doc_freq"],
            strict=True,
        )
    ) == {("original", "prefix", 3), ("edited", "prefix", 3)}

    # Chạy qua CLI thật trên tmp_repo
    local_override = tmp_repo / "configs" / "asr_c.yaml"
    local_override.write_text(
        "asr_analysis:\n  template_min_doc_freq_ratio: 0.50\n",
        encoding="utf-8",
    )
    rc = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--local-config",
            str(local_override),
            "--modules",
            "asr_analysis",
            "--output-dir",
            "artifacts/reports/ref_c_cli",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc == 0

    out_dir = tmp_repo / "artifacts" / "reports" / "ref_c_cli"
    manifest = EdaOutputManifest.model_validate_json(
        (out_dir / MANIFEST_FILENAME).read_text(encoding="utf-8")
    )
    rel_paths = {item.relative_path for item in manifest.artifacts}
    assert rel_paths == {
        "tables/asr_divergence_summary.csv",
        "tables/asr_template_patterns.csv",
        "manual_review/asr_divergence_samples.csv",
        "eda_summary.json",
        "run_metadata.json",
    }
    for item in manifest.artifacts:
        data = (out_dir / item.relative_path).read_bytes()
        assert len(data) == item.bytes
        assert hashlib.sha256(data).hexdigest() == item.sha256

    summary_disk = EdaSummaryReport.model_validate_json(
        (out_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    assert summary_disk.input_fingerprints.phase02_total_records == 7
    assert summary_disk.asr_analysis is not None
    assert summary_disk.asr_analysis.paired_transcript_count == 5
    assert summary_disk.asr_analysis.template_candidate_count == 2


# ==============================================================================
# S13 — CLI from foreign CWD, combined modules, dry-run, dynamic registry
# ==============================================================================


def test_s13_cli_foreign_cwd_combined_modules_and_dry_run(
    tmp_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    load_synthetic_sample: Callable[[], list[ProcessedRecord]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """S13: chạy CLI từ CWD khác, ASR riêng, kết hợp corpus_stats/audio_stats, dry-run, gọi runner 1 lần."""
    sample = load_synthetic_sample()
    publish_phase02_outputs(tmp_repo, records=sample)
    foreign_cwd = tmp_path / "foreign_cwd"
    foreign_cwd.mkdir()
    monkeypatch.chdir(foreign_cwd)

    expected_min_registered = frozenset(
        {
            "corpus_stats",
            "transcript_stats",
            "token_analysis",
            "audio_stats",
            "dedup_audit",
            "asr_analysis",
        }
    )
    registered = pipeline_mod._get_active_module_registry()
    assert expected_min_registered.issubset(registered)
    assert set(registered).issubset(set(pipeline_mod.ACTIVE_ANALYSIS_MODULES))
    assert "category_audit" not in registered
    assert "asr_analysis" in registered

    cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    rc_val = cli_eda.main(
        ["--config", str(cfg_path), "--validate-config"],
        repo_root=tmp_repo,
    )
    val_out = capsys.readouterr().out
    assert rc_val == 0
    assert f"registered_runners={len(registered)}" in val_out

    rc_dry = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--modules",
            "asr_analysis",
            "--dry-run",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_dry == 2

    rc_dry_ok = cli_eda.main(
        ["--config", str(cfg_path), "--dry-run"], repo_root=tmp_repo
    )
    dry_out = capsys.readouterr().out
    assert rc_dry_ok == 0
    assert f"registered_runners=[{', '.join(registered)}]" in dry_out
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()

    call_count = 0
    real_analyze = pipeline_mod.analyze_asr_and_transcript_quality

    def _spy_analyze(corpus: LoadedCorpus, cfg: AnalysisConfig) -> Any:
        nonlocal call_count
        call_count += 1
        return real_analyze(corpus, cfg)

    monkeypatch.setattr(
        pipeline_mod, "analyze_asr_and_transcript_quality", _spy_analyze
    )
    rc_asr = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--modules",
            "asr_analysis",
            "--output-dir",
            "artifacts/reports/s13_asr",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_asr == 0
    assert call_count == 1

    rc_combo = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--modules",
            "corpus_stats",
            "audio_stats",
            "asr_analysis",
            "--output-dir",
            "artifacts/reports/s13_combo",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_combo == 0
    combo_sum = EdaSummaryReport.model_validate_json(
        (
            tmp_repo / "artifacts" / "reports" / "s13_combo" / "eda_summary.json"
        ).read_text(encoding="utf-8")
    )
    assert combo_sum.corpus_stats is not None
    assert combo_sum.asr_analysis is not None
    assert combo_sum.topic_discovery is None
    assert combo_sum.dedup_audit is None
    assert (
        tmp_repo
        / "artifacts"
        / "reports"
        / "s13_combo"
        / "manual_review"
        / "quality_anomaly_review.csv"
    ).exists()
    assert (
        tmp_repo
        / "artifacts"
        / "reports"
        / "s13_combo"
        / "manual_review"
        / "asr_divergence_samples.csv"
    ).exists()


# ==============================================================================
# S14 — Export flag combinations, JSON-only, RAM cross-checks, orphan tables
# ==============================================================================


@pytest.mark.parametrize(
    ("export_csv", "export_manual"),
    [(True, True), (True, False), (False, True), (False, False)],
)
def test_s14_export_flag_matrix_and_orphan_table_guards(
    tmp_repo: Path,
    export_csv: bool,
    export_manual: bool,
) -> None:
    """S14: 4 tổ hợp cờ export, JSON-only hợp lệ, bảng RAM vẫn kiểm định, chặn 1/2 bảng hoặc orphan."""
    records = [
        _make_record(
            1, orig_text="Mot hai ba bon nam.", edited_text="Mot hai ba bon sau."
        )
    ]
    corpus = _build_corpus_from_records(records)
    cfg = _load_cfg(
        tmp_repo,
        reporting={
            "export_csv_tables": export_csv,
            "export_manual_review_bundles": export_manual,
        },
    )
    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
    summary, meta, tables, manual = _make_bundle_for_publish(corpus, cfg, out)
    out_dir = f"artifacts/reports/s14_{int(export_csv)}_{int(export_manual)}"
    schemas = {
        "asr_divergence_summary": get_canonical_public_table_schema(
            "asr_divergence_summary"
        ),
        "asr_template_patterns": get_canonical_public_table_schema(
            "asr_template_patterns"
        ),
    }
    publish_partial_outputs(
        summary,
        meta,
        tables,
        manual,
        out_dir,
        repo_root=tmp_repo,
        table_schemas=schemas,  # type: ignore[arg-type]
    )
    target = tmp_repo / out_dir
    assert (target / "tables" / "asr_divergence_summary.csv").exists() is export_csv
    assert (target / "tables" / "asr_template_patterns.csv").exists() is export_csv
    assert (
        target / "manual_review" / "asr_divergence_samples.csv"
    ).exists() is export_manual

    if not export_csv:
        # JSON-only: tables={} và table_schemas={} vẫn hợp lệ
        json_only_dir = f"artifacts/reports/s14_json_{int(export_manual)}"
        publish_partial_outputs(
            summary,
            meta,
            {},
            manual,
            json_only_dir,
            repo_root=tmp_repo,
            table_schemas={},
        )
        assert (tmp_repo / json_only_dir / "eda_summary.json").exists()

        # Chỉ truyền 1/2 bảng RAM phải bị từ chối ngay cả khi tắt CSV
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary,
                meta,
                {"asr_divergence_summary": tables["asr_divergence_summary"]},
                manual,
                "artifacts/reports/s14_half_ram",
                repo_root=tmp_repo,
            )

    # Module không chạy nhưng có bảng ASR -> bị từ chối
    not_run_execs = [
        rec.model_copy(
            update={
                "status": ModuleRunState.NOT_RUN,
                "duration_sec": None,
                "reason": "not_selected_for_partial_run",
            }
        )
        if rec.module_name == "asr_analysis"
        else rec
        for rec in summary.module_executions
    ]
    nr_summary = summary.model_copy(
        update={"asr_analysis": None, "module_executions": not_run_execs}
    )
    nr_meta = meta.model_copy(update={"module_executions": not_run_execs})
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            nr_summary,
            nr_meta,
            tables,
            {},
            "artifacts/reports/s14_orphan",
            repo_root=tmp_repo,
        )

    # Chặn orphan manual_review table khi asr_analysis chưa chạy
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            nr_summary,
            nr_meta,
            {},
            {"asr_divergence_samples": manual["asr_divergence_samples"]}
            if manual
            else {
                "asr_divergence_samples": pd.DataFrame(
                    columns=list(EXPECTED_MANUAL_COLS)
                )
            },
            "artifacts/reports/s14_orphan_manual",
            repo_root=tmp_repo,
        )

    # Không làm mất manual_review của module khác khi asr_analysis không chạy
    other_manual = {
        "other_module_review": pd.DataFrame({"sample_no": [1], "note": [""]})
    }
    publish_partial_outputs(
        nr_summary,
        nr_meta,
        {},
        other_manual,
        "artifacts/reports/s14_other_manual_ok",
        repo_root=tmp_repo,
    )
    if export_manual:
        assert (
            tmp_repo
            / "artifacts"
            / "reports"
            / "s14_other_manual_ok"
            / "manual_review"
            / "other_module_review.csv"
        ).exists()


# ==============================================================================
# S15 — Publisher semantic tamper matrix (model vs publisher separation)
# ==============================================================================


def test_s15_publisher_tamper_matrix(tmp_repo: Path) -> None:
    """S15: mỗi đột biến bị bắt đúng lớp (ValidationError của model hoặc ReportExportError của publisher)."""
    records = [
        _make_record(
            1,
            orig_text="Kính chào quý thính giả mot hai ba bon.",
            edited_text="Kính chào quý thính giả mot hai ba bon.",
        ),
        _make_record(
            2,
            orig_text="Kính chào quý thính giả sau bay tam chin.",
            edited_text="Ban ngan.",
        ),
    ]
    corpus = _build_corpus_from_records(records)
    cfg = _load_cfg(tmp_repo, asr_analysis={"template_min_doc_freq_ratio": 0.50})
    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
    summary, meta, tables, manual = _make_bundle_for_publish(corpus, cfg, out)

    def _expect_reject(
        s: EdaSummaryReport,
        m: RunMetadata,
        t: dict[str, pd.DataFrame],
        man: dict[str, pd.DataFrame],
        tag: str,
    ) -> None:
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                s, m, t, man, f"artifacts/reports/s15_{tag}", repo_root=tmp_repo
            )

    # Tách lỗi model Pydantic
    with pytest.raises(ValidationError):
        AsrAnalysisResult.model_validate(
            {**out.result.model_dump(), "is_screening_signal_only": False}
        )

    assert summary.asr_analysis is not None
    # 1. Tổng tầng lệch P
    bad_strata = dict(summary.asr_analysis.cer_stratum_counts)
    bad_strata["clean_or_near_exact"] += 1
    _expect_reject(
        summary.model_copy(
            update={
                "asr_analysis": summary.asr_analysis.model_copy(
                    update={"cer_stratum_counts": bad_strata}
                )
            }
        ),
        meta,
        tables,
        manual,
        "stratum_sum",
    )

    # 2. Legacy alias cũ
    alias_strata = {
        "exact_match": 1,
        "low_cer": 1,
        "medium_cer": 0,
        "high_cer": 0,
        "extreme_cer": 0,
    }
    _expect_reject(
        summary.model_copy(
            update={
                "asr_analysis": summary.asr_analysis.model_copy(
                    update={"cer_stratum_counts": alias_strata}
                )
            }
        ),
        meta,
        tables,
        manual,
        "legacy_alias",
    )

    # 3. P > N
    _expect_reject(
        summary.model_copy(
            update={
                "input_fingerprints": summary.input_fingerprints.model_copy(
                    update={"phase02_total_records": 1}
                )
            }
        ),
        meta.model_copy(
            update={
                "input_fingerprints": meta.input_fingerprints.model_copy(
                    update={"phase02_total_records": 1}
                )
            }
        ),
        tables,
        manual,
        "p_gt_n",
    )

    # 4. safe_config.cer_severity_bins sai độ dài (đồng bộ SHA)
    s_bins, m_bins = _sync_safe_config(summary, meta, {"cer_severity_bins": [0.0, 0.5]})
    _expect_reject(s_bins, m_bins, tables, manual, "bad_bins_len")

    # 5. count > P ở CSV divergence
    t_count = copy.deepcopy(tables)
    t_count["asr_divergence_summary"].loc[0, "count"] = 9
    _expect_reject(summary, meta, t_count, manual, "count_gt_p")

    # 6. mean sai giữa JSON và CSV
    t_mean = copy.deepcopy(tables)
    t_mean["asr_divergence_summary"].loc[1, "mean"] = 999.0
    _expect_reject(summary, meta, t_mean, manual, "mean_mismatch")

    # 7. median diff sai so với JSON
    _expect_reject(
        summary.model_copy(
            update={
                "asr_analysis": summary.asr_analysis.model_copy(
                    update={"repetition_diff_median": 0.99}
                )
            }
        ),
        meta,
        tables,
        manual,
        "median_diff",
    )

    # 8. overlap sai
    t_ov = copy.deepcopy(tables)
    mask_clean = t_ov["asr_divergence_summary"]["metric"] == "clean_or_near_exact"
    t_ov["asr_divergence_summary"].loc[mask_clean, "extreme_overlap_count"] = 1
    _expect_reject(summary, meta, t_ov, manual, "overlap_bad")

    # 9. below_min + above_max != extreme
    t_ext = copy.deepcopy(tables)
    mask_below = t_ext["asr_divergence_summary"]["metric"] == "length_below_min"
    t_ext["asr_divergence_summary"].loc[mask_below, "count"] = 5
    _expect_reject(summary, meta, t_ext, manual, "extreme_sum")

    # 10. template df dưới ngưỡng
    t_tpl = copy.deepcopy(tables)
    t_tpl["asr_template_patterns"].loc[0, "doc_freq"] = 1
    _expect_reject(summary, meta, t_tpl, manual, "tpl_df")

    # 11. manual review duplicate row_no
    m_dup = copy.deepcopy(manual)
    m_dup["asr_divergence_samples"].loc[1, "row_no"] = m_dup[
        "asr_divergence_samples"
    ].loc[0, "row_no"]
    _expect_reject(summary, meta, tables, m_dup, "manual_dup_row")

    # 12. manual review formula chưa trung hòa
    m_form = copy.deepcopy(manual)
    m_form["asr_divergence_samples"].loc[0, "original_excerpt"] = "  \ufeff=CMD()"
    _expect_reject(summary, meta, tables, m_form, "manual_formula")

    # 13. manual review điền sẵn review_decision
    m_fill = copy.deepcopy(manual)
    m_fill["asr_divergence_samples"].loc[0, "review_decision"] = "asr_error"
    _expect_reject(summary, meta, tables, m_fill, "manual_prefilled")

    # 14. P=0 nhưng có template_candidate_count > 0
    zero_res = AsrAnalysisResult(
        paired_transcript_count=0,
        cer_proxy_stats=None,
        wer_proxy_stats=None,
        length_ratio_stats=None,
        cer_stratum_counts={k: 0 for k in CANONICAL_CER_KEYS},
        extreme_length_ratio_count=0,
        repetition_diff_median=None,
        non_vn_diff_median=None,
        template_candidate_count=1,
        is_screening_signal_only=True,
    )
    _expect_reject(
        summary.model_copy(update={"asr_analysis": zero_res}),
        meta,
        {},
        {},
        "p0_with_tpl",
    )

    # 15. mean(diff) != mean(orig) - mean(edit)
    t_diff_alg = copy.deepcopy(tables)
    idx_rep_diff = (
        t_diff_alg["asr_divergence_summary"]["metric"] == "word_repetition_ratio_diff"
    )
    t_diff_alg["asr_divergence_summary"].loc[idx_rep_diff, "mean"] = (
        float(t_diff_alg["asr_divergence_summary"].loc[idx_rep_diff, "mean"].iloc[0])
        + 0.25
    )
    _expect_reject(summary, meta, t_diff_alg, manual, "diff_mean_algebra")

    # 16. Schema runner nới lỏng bị chặn
    bad_schema = report_mod.PublicTableSchema(
        expected_columns=EXPECTED_TEMPLATE_COLS,
        column_kinds={"variant": "code"},
        allowed_values={"variant": frozenset({"original", "edited", "hacked"})},
    )
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            summary,
            meta,
            tables,
            manual,
            "artifacts/reports/s15_bad_schema",
            repo_root=tmp_repo,
            table_schemas={"asr_template_patterns": bad_schema},
        )


# ==============================================================================
# S16 — Atomicity, byte-for-byte rollback on overwrite failure, manifest last
# ==============================================================================


def test_s16_atomicity_and_byte_for_byte_rollback(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S16: đích mới lỗi không có manifest; đích cũ force_overwrite=True bảo toàn từng byte khi lỗi."""
    records = [
        _make_record(
            1, orig_text="Mot hai ba bon nam.", edited_text="Mot hai ba bon nam."
        )
    ]
    corpus = _build_corpus_from_records(records)
    cfg = _load_cfg(tmp_repo)
    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
    summary, meta, tables, manual = _make_bundle_for_publish(corpus, cfg, out)

    # 1. Đích mới lỗi validation -> không tạo manifest
    bad_tables = copy.deepcopy(tables)
    bad_tables["asr_divergence_summary"].loc[0, "denominator"] = 99
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            summary,
            meta,
            bad_tables,
            manual,
            "artifacts/reports/s16_new_fail",
            repo_root=tmp_repo,
        )
    assert not (
        tmp_repo / "artifacts" / "reports" / "s16_new_fail" / MANIFEST_FILENAME
    ).exists()

    # 2. Xuất đích hợp lệ lần 1
    target_rel = "artifacts/reports/s16_target"
    target_dir = tmp_repo / target_rel
    manifest_1 = publish_partial_outputs(
        summary, meta, tables, manual, target_rel, repo_root=tmp_repo
    )
    snap_before = _snapshot_tree(target_dir)

    # 3. force_overwrite=True thất bại ở validation -> giữ nguyên từng byte
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            summary,
            meta,
            bad_tables,
            manual,
            target_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
        )
    assert _snapshot_tree(target_dir) == snap_before

    # 4. force_overwrite=True thất bại OSError giữa lúc ghi -> rollback từng byte
    real_replace = report_mod._move_dir
    calls = 0

    def _fail_on_staging_move(src: Path, dst: Path) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated disk error")
        real_replace(src, dst)

    monkeypatch.setattr(report_mod, "_move_dir", _fail_on_staging_move)
    with pytest.raises(ReportExportError) as exc_io:
        publish_partial_outputs(
            summary,
            meta,
            tables,
            manual,
            target_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
        )
    assert exc_io.value.error_code == "atomic_publish_failed"
    assert _snapshot_tree(target_dir) == snap_before

    # 5. Xuất lại thành công và kiểm tra SHA-256
    monkeypatch.setattr(report_mod, "_move_dir", real_replace)
    manifest_2 = publish_partial_outputs(
        summary,
        meta,
        tables,
        manual,
        target_rel,
        force_overwrite=True,
        repo_root=tmp_repo,
    )
    assert manifest_2.run_id == manifest_1.run_id
    for item in manifest_2.artifacts:
        disk = (target_dir / item.relative_path).read_bytes()
        assert len(disk) == item.bytes
        assert hashlib.sha256(disk).hexdigest() == item.sha256


# ==============================================================================
# Revision 01 Regression Tests (P1-1, P1-2, P1-3, P1-4, P2)
# ==============================================================================


def _assert_publish_rejected_with_rollback(
    tmp_repo: Path,
    *,
    control_bundle: tuple[
        EdaSummaryReport,
        RunMetadata,
        dict[str, pd.DataFrame],
        dict[str, pd.DataFrame],
    ],
    mutated_summary: EdaSummaryReport,
    mutated_meta: RunMetadata,
    mutated_tables: dict[str, pd.DataFrame],
    mutated_manual: dict[str, pd.DataFrame],
    tag: str,
    table_schemas: dict[str, report_mod.PublicTableSchema] | None = None,
    expected_error_code: str = "public_table_schema_violation",
) -> None:
    """Xác minh bản đối chứng xuất sạch, rồi đột biến bị từ chối ở cả đích mới lẫn đích cũ."""
    c_summary, c_meta, c_tables, c_manual = control_bundle
    control_rel = f"artifacts/reports/rev01_{tag}_control"
    publish_partial_outputs(
        c_summary,
        c_meta,
        c_tables,
        c_manual,
        control_rel,
        repo_root=tmp_repo,
        table_schemas=table_schemas,
    )
    control_dir = tmp_repo / control_rel
    assert (control_dir / MANIFEST_FILENAME).exists()
    snap_before = _snapshot_tree(control_dir)

    # Đích mới -> từ chối, không tạo manifest
    new_rel = f"artifacts/reports/rev01_{tag}_new_fail"
    with pytest.raises(ReportExportError) as exc_new:
        publish_partial_outputs(
            mutated_summary,
            mutated_meta,
            mutated_tables,
            mutated_manual,
            new_rel,
            repo_root=tmp_repo,
            table_schemas=table_schemas,
        )
    assert exc_new.value.error_code == expected_error_code
    assert not (tmp_repo / new_rel / MANIFEST_FILENAME).exists()

    # Đích cũ với force_overwrite=True -> từ chối, bảo toàn từng byte
    with pytest.raises(ReportExportError) as exc_ov:
        publish_partial_outputs(
            mutated_summary,
            mutated_meta,
            mutated_tables,
            mutated_manual,
            control_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
            table_schemas=table_schemas,
        )
    assert exc_ov.value.error_code == expected_error_code
    assert _snapshot_tree(control_dir) == snap_before


def _make_json_only_bundle(
    corpus: LoadedCorpus,
    tmp_repo: Path,
    *,
    asr_overrides: dict[str, Any] | None = None,
) -> tuple[
    AnalysisConfig,
    EdaSummaryReport,
    RunMetadata,
    dict[str, pd.DataFrame],
    dict[str, pd.DataFrame],
]:
    cfg = _load_cfg(
        tmp_repo,
        asr_analysis={"template_min_doc_freq_ratio": 0.50, **(asr_overrides or {})},
        reporting={
            "export_csv_tables": False,
            "export_manual_review_bundles": False,
        },
    )
    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
    summary, meta, _, _ = _make_bundle_for_publish(corpus, cfg, out)
    return cfg, summary, meta, {}, {}


def _two_pair_s15_records() -> list[ProcessedRecord]:
    return [
        _make_record(
            1,
            orig_text="Kính chào quý thính giả mot hai ba bon.",
            edited_text="Kính chào quý thính giả mot hai ba bon.",
        ),
        _make_record(
            2,
            orig_text="Kính chào quý thính giả sau bay tam chin.",
            edited_text="Ban ngan.",
        ),
    ]


def test_rev01_p1_1_aligned_excerpts_preserve_diff_and_opening(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev01 P1-1: build_aligned_excerpts và CLI giữ đúng điểm khác biệt, bản giống lấy đoạn đầu, an toàn công thức."""
    # 1. Đúng ca tái hiện của Tech Lead
    prefix = "Bản tin chiều nay xin gửi tới quý vị mã tham chiếu " + "T" * 15
    original = prefix + "1" + " nội dung khác" * 45
    edited = prefix + "2" + " nội dung khác" * 45
    x, y = asr_mod.build_aligned_excerpts(original, edited, max_chars=50)
    assert x != y
    assert "1" in x
    assert "2" in y
    assert len(x) <= 50
    assert len(y) <= 50

    # 2. Hai chuỗi dài giống hệt tại 50 và 400 -> lấy đoạn đầu, không thêm dấu giả
    for cap in (50, 400):
        eq_x, eq_y = asr_mod.build_aligned_excerpts(original, original, max_chars=cap)
        assert eq_x == eq_y
        assert len(eq_x) <= cap
        assert eq_x.startswith("Bản tin chiều nay")
        assert eq_x == asr_mod.sanitize_review_cell(original, max_chars=cap)

    # 3. Sai khác gần đầu, gần cuối (có dấu tiếng Việt), và trường hợp một bản là tiền tố
    vn_base = "Chương trình phát thanh đối ngoại Tiếng nói Việt Nam " * 6
    vn_a = vn_base + "đồng bào cả nước"
    vn_b = vn_base + "đồng bào miền núi"
    va, vb = asr_mod.build_aligned_excerpts(vn_a, vn_b, max_chars=50)
    assert va != vb
    assert "cả nước" in va
    assert "miền núi" in vb
    assert len(va) <= 50
    assert len(vb) <= 50

    hd_a = "X" + " bản tin kinh tế sáng nay" * 8
    hd_b = "Y" + " bản tin kinh tế sáng nay" * 8
    ha, hb = asr_mod.build_aligned_excerpts(hd_a, hd_b, max_chars=50)
    assert ha.startswith("X")
    assert hb.startswith("Y")
    assert len(ha) <= 50
    assert len(hb) <= 50

    pref_short = "Bản tin tổng hợp thời sự buổi sáng " * 6 + "kết thúc"
    pref_long = pref_short + " phần mở rộng thêm chi tiết đặc biệt"
    ps, pl = asr_mod.build_aligned_excerpts(pref_short, pref_long, max_chars=50)
    assert ps != pl
    assert "kết thúc" in ps
    assert "kết thúc" in pl
    assert "mở rộng" in pl
    assert len(ps) <= 50
    assert len(pl) <= 50

    # 4. Ký tự công thức = + - @ ngay đầu cửa sổ sau cắt (kể cả sau khoảng trắng/BOM)
    for op in ("=", "+", "-", "@"):
        f_prefix = "Mở đầu chương trình phát sóng sáng nay " + "K" * 18 + " "
        f_orig = f_prefix + op + "SUM(1,2)A" + " hậu tố dài" * 12
        f_edit = f_prefix + op + "SUM(1,2)B" + " hậu tố dài" * 12
        fx, fy = asr_mod.build_aligned_excerpts(f_orig, f_edit, max_chars=30)
        assert fx != fy
        assert len(fx) <= 30
        assert len(fy) <= 30
        for cell in (fx, fy):
            assert not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in cell)
            if cell.lstrip(" \t\r\n\ufeff")[:1] in ("=", "+", "-", "@"):
                pytest.fail(f"Unneutralized formula prefix in cell: {cell!r}")
        assert "A" in fx
        assert "B" in fy

        # Có khoảng trắng/BOM xen trước ký tự công thức
        fb_orig = f_prefix + "\ufeff  " + op + "123A" + " đuôi dài" * 12
        fb_edit = f_prefix + "\ufeff  " + op + "123B" + " đuôi dài" * 12
        fbx, fby = asr_mod.build_aligned_excerpts(fb_orig, fb_edit, max_chars=30)
        assert fbx != fby
        assert "A" in fbx
        assert "B" in fby
        for cell in (fbx, fby):
            assert len(cell) <= 30
            assert not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in cell)
            stripped = cell.lstrip(" \t\r\n\ufeff")
            assert not (stripped and stripped[0] in ("=", "+", "-", "@"))

    # 5. End-to-end qua CLI với max_manual_review_excerpt_chars=50 đọc lại CSV
    recs = [_make_record(1, orig_text=original, edited_text=edited)]
    publish_phase02_outputs(tmp_repo, records=recs)
    cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    cfg_text = cfg_path.read_text(encoding="utf-8").replace(
        "max_manual_review_excerpt_chars: 400",
        "max_manual_review_excerpt_chars: 50",
    )
    custom_cfg = tmp_repo / "configs" / "rev01_p1_1.yaml"
    custom_cfg.write_text(cfg_text, encoding="utf-8")
    rc = cli_eda.main(
        [
            "--config",
            str(custom_cfg),
            "--modules",
            "asr_analysis",
            "--output-dir",
            "artifacts/reports/rev01_p1_1_cli",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc == 0
    review_csv = (
        tmp_repo
        / "artifacts"
        / "reports"
        / "rev01_p1_1_cli"
        / "manual_review"
        / "asr_divergence_samples.csv"
    )
    df = pd.read_csv(review_csv, dtype=str, keep_default_na=False)
    assert len(df) == 1
    row_x = str(df.loc[0, "original_excerpt"])
    row_y = str(df.loc[0, "edited_excerpt"])
    assert row_x != row_y
    assert "1" in row_x
    assert "2" in row_y
    assert len(row_x) <= 50
    assert len(row_y) <= 50


def test_rev01_p1_2_sample_count_bounds_and_corpus_linkage(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev01 P1-2: cận số mẫu suy ra từ JSON, chấp nhận overlap hợp lệ, pipeline chặn đổi row_no/tráo trích đoạn."""
    records = [
        *_two_pair_s15_records(),
        _make_record(
            3,
            orig_text="Ban ghi thu ba chi co ban goc khong co edited.",
            edited_text=None,
        ),
    ]
    corpus = _build_corpus_from_records(records)
    cfg = _load_cfg(
        tmp_repo,
        asr_analysis={"template_min_doc_freq_ratio": 0.50},
        sampling={"manual_review_per_stratum": 15},
    )
    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
    summary, meta, tables, manual = _make_bundle_for_publish(corpus, cfg, out)
    assert len(manual["asr_divergence_samples"]) == 2
    assert set(manual["asr_divergence_samples"]["row_no"].tolist()) == {1, 2}

    # 1. Publisher cắt phiếu 2 -> 1 dòng phải bị từ chối + rollback
    m_cut = copy.deepcopy(manual)
    m_cut["asr_divergence_samples"] = (
        m_cut["asr_divergence_samples"].iloc[:1].reset_index(drop=True)
    )
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(summary, meta, tables, manual),
        mutated_summary=summary,
        mutated_meta=meta,
        mutated_tables=tables,
        mutated_manual=m_cut,
        tag="p1_2_cut_row",
    )

    # 2. Ca hợp lệ có overlap: B=2, X=2, max(B,X) <= M < min(P, B+X)
    overlap_records = [
        _make_record(
            i,
            orig_text="Noi dung chung",
            edited_text="Noi dung chung",
            override_pair_metrics={
                "pair_char_similarity": 0.99,
                "pair_cer_proxy": 0.01,
                "pair_wer_proxy": 0.02,
                "pair_length_ratio": 0.25 if i <= 2 else 1.0,
            },
        )
        for i in range(1, 7)
    ]
    ov_corpus = _build_corpus_from_records(overlap_records)
    ov_cfg = _load_cfg(
        tmp_repo,
        sampling={"manual_review_per_stratum": 2, "random_seed": 7},
    )
    ov_out = asr_mod.analyze_asr_and_transcript_quality(ov_corpus, ov_cfg)
    ov_df = ov_out.manual_review_tables["asr_divergence_samples"]
    assert 2 <= len(ov_df) <= 4
    # Với seed=7 hoặc thử vài seed để khẳng định có trường hợp overlap M < B + X
    found_strict_overlap = False
    for s_val in range(1, 30):
        s_cfg = _load_cfg(
            tmp_repo,
            sampling={"manual_review_per_stratum": 2, "random_seed": s_val},
        )
        s_out = asr_mod.analyze_asr_and_transcript_quality(ov_corpus, s_cfg)
        s_len = len(s_out.manual_review_tables["asr_divergence_samples"])
        if 2 <= s_len < 4:
            s_sum, s_meta, s_tbl, s_man = _make_bundle_for_publish(
                ov_corpus, s_cfg, s_out
            )
            publish_partial_outputs(
                s_sum,
                s_meta,
                s_tbl,
                s_man,
                f"artifacts/reports/rev01_p1_2_overlap_ok_{s_val}",
                repo_root=tmp_repo,
            )
            found_strict_overlap = True
            break
    assert found_strict_overlap

    # 3. Pipeline/CLI chặn monkeypatch runner đổi row_no -> 3 (không cặp) và tráo trích đoạn giữa 2 dòng
    publish_phase02_outputs(tmp_repo, records=records)
    cfg_path = tmp_repo / "configs" / "rev01_p1_2.yaml"
    cfg_text = (
        (tmp_repo / "configs" / "analysis.example.yaml")
        .read_text(encoding="utf-8")
        .replace(
            "template_min_doc_freq_ratio: 0.25", "template_min_doc_freq_ratio: 0.5"
        )
    )
    cfg_path.write_text(cfg_text, encoding="utf-8")

    # Tạo đích cũ hợp lệ để kiểm tra bảo toàn từng byte khi CLI lỗi
    valid_rel = "artifacts/reports/rev01_p1_2_cli_existing"
    rc_ok = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--modules",
            "asr_analysis",
            "--output-dir",
            valid_rel,
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_ok == 0
    existing_dir = tmp_repo / valid_rel
    existing_snap = _snapshot_tree(existing_dir)

    real_analyze = pipeline_mod.analyze_asr_and_transcript_quality

    # 3a. Đổi một row_no thành 3 (record không có edited)
    def _tamper_row_no(c: LoadedCorpus, ac: AnalysisConfig) -> Any:
        res_out = real_analyze(c, ac)
        df_bad = res_out.manual_review_tables["asr_divergence_samples"].copy()
        df_bad.loc[0, "row_no"] = 3
        return asr_mod.AsrAnalysisOutput(
            result=res_out.result,
            divergence_summary_df=res_out.divergence_summary_df,
            template_patterns_df=res_out.template_patterns_df,
            manual_review_tables={"asr_divergence_samples": df_bad},
        )

    monkeypatch.setattr(
        pipeline_mod, "analyze_asr_and_transcript_quality", _tamper_row_no
    )
    new_bad_row_rel = "artifacts/reports/rev01_p1_2_cli_bad_row"
    rc_bad_row = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--modules",
            "asr_analysis",
            "--output-dir",
            new_bad_row_rel,
        ],
        repo_root=tmp_repo,
    )
    err_row = capsys.readouterr().err
    assert rc_bad_row != 0
    assert not (tmp_repo / new_bad_row_rel / MANIFEST_FILENAME).exists()
    assert "rec_000000000000000000000003" not in err_row
    assert "Kính chào quý thính giả" not in err_row

    rc_bad_row_ov = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--modules",
            "asr_analysis",
            "--output-dir",
            valid_rel,
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_bad_row_ov != 0
    assert _snapshot_tree(existing_dir) == existing_snap

    # 3b. Tráo trích đoạn giữa 2 dòng hợp lệ (row_no vẫn là 1 và 2)
    def _swap_excerpts(c: LoadedCorpus, ac: AnalysisConfig) -> Any:
        res_out = real_analyze(c, ac)
        df_bad = res_out.manual_review_tables["asr_divergence_samples"].copy()
        orig_0 = df_bad.loc[0, "original_excerpt"]
        edit_0 = df_bad.loc[0, "edited_excerpt"]
        df_bad.loc[0, "original_excerpt"] = df_bad.loc[1, "original_excerpt"]
        df_bad.loc[0, "edited_excerpt"] = df_bad.loc[1, "edited_excerpt"]
        df_bad.loc[1, "original_excerpt"] = orig_0
        df_bad.loc[1, "edited_excerpt"] = edit_0
        return asr_mod.AsrAnalysisOutput(
            result=res_out.result,
            divergence_summary_df=res_out.divergence_summary_df,
            template_patterns_df=res_out.template_patterns_df,
            manual_review_tables={"asr_divergence_samples": df_bad},
        )

    monkeypatch.setattr(
        pipeline_mod, "analyze_asr_and_transcript_quality", _swap_excerpts
    )
    new_swap_rel = "artifacts/reports/rev01_p1_2_cli_swap"
    rc_swap = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--modules",
            "asr_analysis",
            "--output-dir",
            new_swap_rel,
        ],
        repo_root=tmp_repo,
    )
    err_swap = capsys.readouterr().err
    assert rc_swap != 0
    assert not (tmp_repo / new_swap_rel / MANIFEST_FILENAME).exists()
    assert "Kính chào quý thính giả" not in err_swap

    rc_swap_ov = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--modules",
            "asr_analysis",
            "--output-dir",
            valid_rel,
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_swap_ov != 0
    assert _snapshot_tree(existing_dir) == existing_snap

    # 4. Khi tắt manual review -> không gọi build_aligned_excerpts
    monkeypatch.setattr(
        pipeline_mod, "analyze_asr_and_transcript_quality", real_analyze
    )

    def _forbid_excerpt(*_args: Any, **_kwargs: Any) -> tuple[str, str]:
        raise AssertionError(
            "build_aligned_excerpts must not be called when export_manual_review_bundles=False"
        )

    monkeypatch.setattr(asr_mod, "build_aligned_excerpts", _forbid_excerpt)
    monkeypatch.setattr(
        pipeline_mod,
        "build_aligned_excerpts",
        _forbid_excerpt,
        raising=False,
    )
    no_man_cfg = tmp_repo / "configs" / "rev01_p1_2_no_manual.yaml"
    no_man_cfg.write_text(
        cfg_text.replace(
            "export_manual_review_bundles: true",
            "export_manual_review_bundles: false",
        ),
        encoding="utf-8",
    )
    rc_no_man = cli_eda.main(
        [
            "--config",
            str(no_man_cfg),
            "--modules",
            "asr_analysis",
            "--output-dir",
            "artifacts/reports/rev01_p1_2_no_manual",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_no_man == 0


def test_rev01_p1_3_guard1_cer_min_max_strata(tmp_repo: Path) -> None:
    """Rev01 P1-3.1: tầng chứa min và tầng chứa max phải có count dương (JSON-only và CSV đồng bộ)."""
    corpus = _build_corpus_from_records(_two_pair_s15_records())
    # A. JSON-only
    _, j_sum, j_meta, j_tbl, j_man = _make_json_only_bundle(corpus, tmp_repo)
    assert j_sum.asr_analysis is not None
    bad_strata = {
        "clean_or_near_exact": 2,
        "minor_asr_or_edits": 0,
        "moderate_divergence": 0,
        "heavy_divergence": 0,
        "extreme_or_rewrite": 0,
    }
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(j_sum, j_meta, j_tbl, j_man),
        mutated_summary=j_sum.model_copy(
            update={
                "asr_analysis": j_sum.asr_analysis.model_copy(
                    update={"cer_stratum_counts": bad_strata}
                )
            }
        ),
        mutated_meta=j_meta,
        mutated_tables={},
        mutated_manual={},
        tag="p1_3_1_json_only",
    )

    # B. CSV đồng bộ với JSON sai
    cfg = _load_cfg(tmp_repo, asr_analysis={"template_min_doc_freq_ratio": 0.50})
    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
    c_sum, c_meta, c_tbl, c_man = _make_bundle_for_publish(corpus, cfg, out)
    assert c_sum.asr_analysis is not None
    t_sync = copy.deepcopy(c_tbl)
    div_df = t_sync["asr_divergence_summary"]
    for idx_s, key_s in enumerate(CANONICAL_CER_KEYS):
        mask = div_df["metric"] == key_s
        cnt_s = 2 if idx_s == 0 else 0
        div_df.loc[mask, "count"] = cnt_s
        div_df.loc[mask, "ratio"] = float(cnt_s) / 2.0
        div_df.loc[mask, "extreme_overlap_count"] = 1 if idx_s == 0 else 0
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(c_sum, c_meta, c_tbl, c_man),
        mutated_summary=c_sum.model_copy(
            update={
                "asr_analysis": c_sum.asr_analysis.model_copy(
                    update={"cer_stratum_counts": bad_strata}
                )
            }
        ),
        mutated_meta=c_meta,
        mutated_tables=t_sync,
        mutated_manual=c_man,
        tag="p1_3_1_synced_csv",
    )

    # C. Đúng biên phải vào tầng mới (cer == bins[1] -> minor_asr_or_edits)
    b_recs = [
        _make_record(
            1,
            orig_text="abcd",
            edited_text="abcd",
            override_pair_metrics={
                "pair_char_similarity": 0.95,
                "pair_cer_proxy": 0.05,
                "pair_wer_proxy": 0.05,
                "pair_length_ratio": 1.0,
            },
        )
    ]
    b_corpus = _build_corpus_from_records(b_recs)
    _, b_sum, b_meta, b_tbl, b_man = _make_json_only_bundle(b_corpus, tmp_repo)
    assert b_sum.asr_analysis is not None
    assert b_sum.asr_analysis.cer_stratum_counts["minor_asr_or_edits"] == 1
    bad_b_strata = {
        "clean_or_near_exact": 1,
        "minor_asr_or_edits": 0,
        "moderate_divergence": 0,
        "heavy_divergence": 0,
        "extreme_or_rewrite": 0,
    }
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(b_sum, b_meta, b_tbl, b_man),
        mutated_summary=b_sum.model_copy(
            update={
                "asr_analysis": b_sum.asr_analysis.model_copy(
                    update={"cer_stratum_counts": bad_b_strata}
                )
            }
        ),
        mutated_meta=b_meta,
        mutated_tables={},
        mutated_manual={},
        tag="p1_3_1_boundary",
    )


def test_rev01_p1_3_guard2_length_extreme_bounds(tmp_repo: Path) -> None:
    """Rev01 P1-3.2: cận extreme_length_ratio_count theo min/max và ngưỡng (JSON-only, CSV, export=False có bảng RAM)."""
    corpus = _build_corpus_from_records(_two_pair_s15_records())
    # A. JSON-only: min=1.0, max>2.0, P=2 -> extreme=2 bất hợp lệ
    _, j_sum, j_meta, j_tbl, j_man = _make_json_only_bundle(corpus, tmp_repo)
    assert j_sum.asr_analysis is not None
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(j_sum, j_meta, j_tbl, j_man),
        mutated_summary=j_sum.model_copy(
            update={
                "asr_analysis": j_sum.asr_analysis.model_copy(
                    update={"extreme_length_ratio_count": 2}
                )
            }
        ),
        mutated_meta=j_meta,
        mutated_tables={},
        mutated_manual={},
        tag="p1_3_2_json_only",
    )

    # B. Có bảng trong RAM khi export_csv_tables=False
    ram_cfg = _load_cfg(
        tmp_repo,
        asr_analysis={"template_min_doc_freq_ratio": 0.50},
        reporting={
            "export_csv_tables": False,
            "export_manual_review_bundles": False,
        },
    )
    ram_out = asr_mod.analyze_asr_and_transcript_quality(corpus, ram_cfg)
    r_sum, r_meta, r_tbl, _ = _make_bundle_for_publish(corpus, ram_cfg, ram_out)
    assert r_sum.asr_analysis is not None
    t_ram = copy.deepcopy(r_tbl)
    div_r = t_ram["asr_divergence_summary"]
    div_r.loc[div_r["metric"] == "length_above_max", ["count", "ratio"]] = [2, 1.0]
    div_r.loc[div_r["metric"] == "length_extreme", ["count", "ratio"]] = [2, 1.0]
    div_r.loc[div_r["metric"] == "clean_or_near_exact", "extreme_overlap_count"] = 1
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(r_sum, r_meta, r_tbl, {}),
        mutated_summary=r_sum.model_copy(
            update={
                "asr_analysis": r_sum.asr_analysis.model_copy(
                    update={"extreme_length_ratio_count": 2}
                )
            }
        ),
        mutated_meta=r_meta,
        mutated_tables=t_ram,
        mutated_manual={},
        tag="p1_3_2_ram_no_export",
    )

    # C. Vượt cả hai phía (min < 0.5, max > 2.0, P=4): extreme=1 bị từ chối; 2, 3, 4 đều hợp lệ
    both_recs = [
        _make_record(
            i,
            orig_text="a",
            edited_text="a",
            override_pair_metrics={
                "pair_char_similarity": 0.5,
                "pair_cer_proxy": 0.5,
                "pair_wer_proxy": 0.5,
                "pair_length_ratio": lr,
            },
        )
        for i, lr in enumerate((0.2, 1.0, 1.2, 3.0), start=1)
    ]
    both_corpus = _build_corpus_from_records(both_recs)
    _, b_sum, b_meta, b_tbl, b_man = _make_json_only_bundle(both_corpus, tmp_repo)
    assert b_sum.asr_analysis is not None
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(b_sum, b_meta, b_tbl, b_man),
        mutated_summary=b_sum.model_copy(
            update={
                "asr_analysis": b_sum.asr_analysis.model_copy(
                    update={"extreme_length_ratio_count": 1}
                )
            }
        ),
        mutated_meta=b_meta,
        mutated_tables={},
        mutated_manual={},
        tag="p1_3_2_both_sides_too_low",
    )
    for ok_cnt in (2, 3, 4):
        publish_partial_outputs(
            b_sum.model_copy(
                update={
                    "asr_analysis": b_sum.asr_analysis.model_copy(
                        update={"extreme_length_ratio_count": ok_cnt}
                    )
                }
            ),
            b_meta,
            {},
            {},
            f"artifacts/reports/rev01_p1_3_2_both_ok_{ok_cnt}",
            repo_root=tmp_repo,
        )

    # D. Toàn dải vượt trên (min=2.5, max=3.5, P=2) -> phải == P=2
    all_hi_recs = [
        _make_record(
            i,
            orig_text="a",
            edited_text="a",
            override_pair_metrics={
                "pair_char_similarity": 0.5,
                "pair_cer_proxy": 0.5,
                "pair_wer_proxy": 0.5,
                "pair_length_ratio": lr,
            },
        )
        for i, lr in enumerate((2.5, 3.5), start=1)
    ]
    hi_corpus = _build_corpus_from_records(all_hi_recs)
    _, h_sum, h_meta, h_tbl, h_man = _make_json_only_bundle(hi_corpus, tmp_repo)
    assert h_sum.asr_analysis is not None
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(h_sum, h_meta, h_tbl, h_man),
        mutated_summary=h_sum.model_copy(
            update={
                "asr_analysis": h_sum.asr_analysis.model_copy(
                    update={"extreme_length_ratio_count": 1}
                )
            }
        ),
        mutated_meta=h_meta,
        mutated_tables={},
        mutated_manual={},
        tag="p1_3_2_all_above",
    )


def test_rev01_p1_3_guard3_popoviciu_std_and_singleton(tmp_repo: Path) -> None:
    """Rev01 P1-3.3: chặn std vượt (max - min)/2 và ràng buộc count=1 trên JSON-only lẫn CSV."""
    corpus = _build_corpus_from_records(_two_pair_s15_records())
    # A. JSON-only: CER std = 999
    _, j_sum, j_meta, j_tbl, j_man = _make_json_only_bundle(corpus, tmp_repo)
    assert j_sum.asr_analysis is not None
    assert j_sum.asr_analysis.cer_proxy_stats is not None
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(j_sum, j_meta, j_tbl, j_man),
        mutated_summary=j_sum.model_copy(
            update={
                "asr_analysis": j_sum.asr_analysis.model_copy(
                    update={
                        "cer_proxy_stats": j_sum.asr_analysis.cer_proxy_stats.model_copy(
                            update={"std": 999.0}
                        )
                    }
                )
            }
        ),
        mutated_meta=j_meta,
        mutated_tables={},
        mutated_manual={},
        tag="p1_3_3_json_std999",
    )

    # B. CSV: pair_char_similarity std = 999
    cfg = _load_cfg(tmp_repo, asr_analysis={"template_min_doc_freq_ratio": 0.50})
    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
    c_sum, c_meta, c_tbl, c_man = _make_bundle_for_publish(corpus, cfg, out)
    t_sim = copy.deepcopy(c_tbl)
    t_sim["asr_divergence_summary"].loc[0, "std"] = 999.0
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(c_sum, c_meta, c_tbl, c_man),
        mutated_summary=c_sum,
        mutated_meta=c_meta,
        mutated_tables=t_sim,
        mutated_manual=c_man,
        tag="p1_3_3_csv_sim_std999",
    )

    # C. Tập 1 phần tử có std != 0 (JSON bị lớp model chặn với invalid_report_contract; CSV bị publisher guard chặn)
    one_corpus = _build_corpus_from_records(_two_pair_s15_records()[:1])
    _, o_sum, o_meta, o_tbl, o_man = _make_json_only_bundle(one_corpus, tmp_repo)
    assert o_sum.asr_analysis is not None
    assert o_sum.asr_analysis.cer_proxy_stats is not None
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(o_sum, o_meta, o_tbl, o_man),
        mutated_summary=o_sum.model_copy(
            update={
                "asr_analysis": o_sum.asr_analysis.model_copy(
                    update={
                        "cer_proxy_stats": o_sum.asr_analysis.cer_proxy_stats.model_copy(
                            update={"std": 0.01}
                        )
                    }
                )
            }
        ),
        mutated_meta=o_meta,
        mutated_tables={},
        mutated_manual={},
        tag="p1_3_3_singleton_std",
        expected_error_code="invalid_report_contract",
    )

    # C2. CSV count=1: đột biến trực tiếp trên bảng để kiểm tra đúng nhánh _validate_step07_dist_dict
    one_cfg = _load_cfg(tmp_repo)
    one_out = asr_mod.analyze_asr_and_transcript_quality(one_corpus, one_cfg)
    oc_sum, oc_meta, oc_tbl, oc_man = _make_bundle_for_publish(
        one_corpus, one_cfg, one_out
    )
    t_one_bad = copy.deepcopy(oc_tbl)
    t_one_bad["asr_divergence_summary"].loc[1, "std"] = 0.01
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(oc_sum, oc_meta, oc_tbl, oc_man),
        mutated_summary=oc_sum,
        mutated_meta=oc_meta,
        mutated_tables=t_one_bad,
        mutated_manual=oc_man,
        tag="p1_3_3_csv_singleton_std",
    )


def test_rev01_p1_3_guard4_template_chars_vs_units(tmp_repo: Path) -> None:
    """Rev01 P1-3.4: 2*pattern_units - 1 <= pattern_chars <= template_edge_chars (1 candidate cô lập)."""
    corpus = _build_corpus_from_records(_two_pair_s15_records())
    cfg = _load_cfg(tmp_repo, asr_analysis={"template_min_doc_freq_ratio": 0.50})
    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
    summary, meta, tables, manual = _make_bundle_for_publish(corpus, cfg, out)
    # Đảm bảo chỉ có đúng 1 candidate để không bị sort order che khuất lỗi
    assert len(tables["asr_template_patterns"]) == 1
    assert int(tables["asr_template_patterns"].loc[0, "pattern_chars"]) == 23
    assert int(tables["asr_template_patterns"].loc[0, "pattern_units"]) == 5

    t_units = copy.deepcopy(tables)
    t_units["asr_template_patterns"].loc[0, "pattern_units"] = 999
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(summary, meta, tables, manual),
        mutated_summary=summary,
        mutated_meta=meta,
        mutated_tables=t_units,
        mutated_manual=manual,
        tag="p1_3_4_units_999",
    )

    t_chars = copy.deepcopy(tables)
    t_chars["asr_template_patterns"].loc[0, "pattern_chars"] = 1
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(summary, meta, tables, manual),
        mutated_summary=summary,
        mutated_meta=meta,
        mutated_tables=t_chars,
        mutated_manual=manual,
        tag="p1_3_4_chars_1",
    )


def test_rev01_p1_3_guard5_ratio_domain_and_tight_tolerance(tmp_repo: Path) -> None:
    """Rev01 P1-3.5: ratio/doc_freq_ratio nằm trong [0,1] trước isclose; chênh 0.00005 JSON↔CSV và mean(diff) bị chặn."""
    corpus = _build_corpus_from_records(_two_pair_s15_records())
    cfg = _load_cfg(tmp_repo, asr_analysis={"template_min_doc_freq_ratio": 0.50})
    out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
    summary, meta, tables, manual = _make_bundle_for_publish(corpus, cfg, out)

    t_ratio = copy.deepcopy(tables)
    t_ratio["asr_divergence_summary"].loc[0, "ratio"] = 1.0000000001
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(summary, meta, tables, manual),
        mutated_summary=summary,
        mutated_meta=meta,
        mutated_tables=t_ratio,
        mutated_manual=manual,
        tag="p1_3_5_div_ratio_gt1",
    )

    t_df_ratio = copy.deepcopy(tables)
    t_df_ratio["asr_template_patterns"].loc[0, "doc_freq_ratio"] = 1.0000000001
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(summary, meta, tables, manual),
        mutated_summary=summary,
        mutated_meta=meta,
        mutated_tables=t_df_ratio,
        mutated_manual=manual,
        tag="p1_3_5_tpl_ratio_gt1",
    )

    t_cer_delta = copy.deepcopy(tables)
    cer_mask = t_cer_delta["asr_divergence_summary"]["metric"] == "pair_cer_proxy"
    t_cer_delta["asr_divergence_summary"].loc[cer_mask, "mean"] = (
        float(t_cer_delta["asr_divergence_summary"].loc[cer_mask, "mean"].iloc[0])
        + 0.00005
    )
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(summary, meta, tables, manual),
        mutated_summary=summary,
        mutated_meta=meta,
        mutated_tables=t_cer_delta,
        mutated_manual=manual,
        tag="p1_3_5_cer_delta",
    )

    t_diff_delta = copy.deepcopy(tables)
    diff_mask = (
        t_diff_delta["asr_divergence_summary"]["metric"] == "word_repetition_ratio_diff"
    )
    t_diff_delta["asr_divergence_summary"].loc[diff_mask, "mean"] = (
        float(t_diff_delta["asr_divergence_summary"].loc[diff_mask, "mean"].iloc[0])
        + 0.00005
    )
    _assert_publish_rejected_with_rollback(
        tmp_repo,
        control_bundle=(summary, meta, tables, manual),
        mutated_summary=summary,
        mutated_meta=meta,
        mutated_tables=t_diff_delta,
        mutated_manual=manual,
        tag="p1_3_5_diff_delta",
    )


def test_rev01_p1_4_dynamic_registry_with_simulated_step08_runner(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    load_synthetic_sample: Callable[[], list[ProcessedRecord]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev01 P1-4: mô phỏng registry 7 runner có topic_discovery -> ASR riêng & tổ hợp S13 đều chạy đúng, không gọi Step 08."""
    sample = load_synthetic_sample()
    publish_phase02_outputs(tmp_repo, records=sample)
    cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    base_registry = dict(pipeline_mod._get_active_module_registry())

    def _forbidden_topic_discovery(
        _corpus: LoadedCorpus, _cfg: AnalysisConfig, _df: pd.DataFrame
    ) -> Any:
        raise AssertionError("topic_discovery must not be called in this test")

    sim_registry = {**base_registry, "topic_discovery": _forbidden_topic_discovery}
    monkeypatch.setattr(
        pipeline_mod, "_get_active_module_registry", lambda: sim_registry
    )
    monkeypatch.setattr(pipeline_mod, "_build_module_registry", lambda: sim_registry)

    registered = pipeline_mod._get_active_module_registry()
    assert len(registered) == 7
    assert "topic_discovery" in registered
    assert "category_audit" not in registered
    assert set(registered).issubset(set(pipeline_mod.ACTIVE_ANALYSIS_MODULES))

    rc_dry = cli_eda.main(["--config", str(cfg_path), "--dry-run"], repo_root=tmp_repo)
    dry_out = capsys.readouterr().out
    assert rc_dry == 0
    assert "topic_discovery" in dry_out
    assert "asr_analysis" in dry_out

    call_count = 0
    real_analyze = pipeline_mod.analyze_asr_and_transcript_quality

    def _spy_analyze(corpus: LoadedCorpus, cfg: AnalysisConfig) -> Any:
        nonlocal call_count
        call_count += 1
        return real_analyze(corpus, cfg)

    monkeypatch.setattr(
        pipeline_mod, "analyze_asr_and_transcript_quality", _spy_analyze
    )

    rc_asr = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--modules",
            "asr_analysis",
            "--output-dir",
            "artifacts/reports/rev01_p1_4_asr",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_asr == 0
    assert call_count == 1

    rc_combo = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--modules",
            "corpus_stats",
            "audio_stats",
            "asr_analysis",
            "--output-dir",
            "artifacts/reports/rev01_p1_4_combo",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_combo == 0
    assert call_count == 2


def test_rev01_p2_safe_repr_suppresses_sensitive_fields(tmp_repo: Path) -> None:
    """Rev01 P2: repr/str không lộ record_ids, transcript, normalized_pattern hay bảng review nhạy cảm."""
    sentinel_orig = "SENTINEL_ORIG_TRANSCRIPT_9X7Z kính chào quý thính giả mật alpha"
    sentinel_edit = "SENTINEL_EDIT_TRANSCRIPT_9X7Z kính chào quý thính giả mật alpha"
    recs = [
        _make_record(101, orig_text=sentinel_orig, edited_text=sentinel_edit),
        _make_record(102, orig_text=sentinel_orig, edited_text=sentinel_edit),
    ]
    sentinel_id = recs[0].record_id
    corpus = _build_corpus_from_records(recs)

    for export_manual in (False, True):
        cfg = _load_cfg(
            tmp_repo,
            asr_analysis={"template_min_doc_freq_ratio": 0.50},
            reporting={"export_manual_review_bundles": export_manual},
        )
        vectors = asr_mod.extract_paired_metric_vectors(corpus, cfg)
        for text_repr in (repr(vectors), str(vectors)):
            assert sentinel_id not in text_repr
            assert "SENTINEL_ORIG_TRANSCRIPT_9X7Z" not in text_repr
            assert "SENTINEL_EDIT_TRANSCRIPT_9X7Z" not in text_repr
        # Tra cứu trực tiếp trong RAM vẫn giữ nguyên
        assert sentinel_id in vectors.record_ids
        assert sentinel_orig in vectors.original_texts

        out = asr_mod.analyze_asr_and_transcript_quality(corpus, cfg)
        for text_repr in (repr(out), str(out)):
            assert sentinel_id not in text_repr
            assert "SENTINEL_ORIG_TRANSCRIPT_9X7Z" not in text_repr
            assert "SENTINEL_EDIT_TRANSCRIPT_9X7Z" not in text_repr
        if export_manual:
            assert "asr_divergence_samples" in out.manual_review_tables

    lookup = asr_mod.lookup_template_candidates_local(
        corpus,
        _load_cfg(tmp_repo, asr_analysis={"template_min_doc_freq_ratio": 0.50}),
    )
    assert lookup.matches
    sentinel_pattern = lookup.matches[0].normalized_pattern
    for obj in (lookup.matches[0], lookup):
        for text_repr in (repr(obj), str(obj)):
            assert sentinel_pattern not in text_repr
            assert "sentinel_orig_transcript_9x7z" not in text_repr.lower()

    sel = asr_mod.select_manual_review_samples(
        record_ids=tuple(r.record_id for r in recs),
        row_nos=(1, 2),
        cer_strata=("clean_or_near_exact", "clean_or_near_exact"),
        length_ratios=(1.0, 1.0),
        extreme_min=0.5,
        extreme_max=2.0,
        per_stratum=1,
        random_seed=42,
    )
    for text_repr in (repr(sel), str(sel)):
        assert sentinel_id not in text_repr
        assert recs[1].record_id not in text_repr
    assert sel.selected_record_ids
