"""Kiểm thử toàn diện cho Step 08 — Unsupervised Topic Discovery (`topic_discovery.py`).

Bao phủ đầy đủ:
- Bộ đối chứng bắt buộc A (18 văn bản tích Descartes + 2 bản sao + 1 bản ngắn: N=21, G=19,
  dùng 18, loại 1, đối chứng độc lập `scikit-learn` thật cho TF-IDF, K-Means, NMF, Frobenius norm,
  từ khóa centroid/H, đại diện gần tâm/W argmax, số lượt fit tối đa và tính tất định).
- Bộ đối chứng bắt buộc B (Hungarian `scipy.optimize.linear_sum_assignment` thật = 3/7 khác
  greedy = 1/3 và row-argmax = 23/42, đối chiếu brute-force, 3 seed [A, B, A] = 13/21, hoán vị,
  rời nhau, seed lặp, 1 seed, seed chính ngoài danh sách, lệch K, tập rỗng, ít từ hơn quota, hòa).
- Ma trận kiểm thử bổ sung T01–T10 hoàn toàn offline trên dữ liệu tổng hợp trong `tmp_repo`/`tmp_path`.
"""

from __future__ import annotations

import builtins
import copy
import csv
import hashlib
import itertools
import json
import sys
import types
import unicodedata
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import scipy.optimize
import scipy.sparse
from jsonschema import Draft202012Validator
from sklearn.cluster import KMeans
from sklearn.decomposition import NMF
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import silhouette_score

import vov_data_analysis.pipeline as pipeline_mod
import vov_data_analysis.report as report_mod
import vov_data_analysis.topic_discovery as topic_mod
from scripts import run_eda as cli_eda
from vov_data_analysis.config import REPO_ROOT as REAL_REPO_ROOT
from vov_data_analysis.config import AnalysisConfig, load_analysis_config
from vov_data_analysis.corpus_stats import analyze_corpus_stats
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.report import (
    MANIFEST_FILENAME,
    PublicTableSchema,
    ReportExportError,
    get_canonical_public_table_schema,
    publish_partial_outputs,
)
from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    EDA_PIPELINE_VERSION,
    EDA_SCHEMA_VERSION,
    EdaOutputManifest,
    EdaSummaryReport,
    InputFingerprints,
    ModuleExecutionRecord,
    ModuleRunState,
    ReviewStatus,
    RunMetadata,
    TechnicalStatus,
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

BENCHMARK_A_BODIES: tuple[str, ...] = (
    "bóng đá sân cỏ cầu thủ huấn luyện viên thi đấu ghi bàn giải vô địch",
    "giáo dục trường lớp học sinh giáo viên giảng dạy bài tập kỳ thi",
    "y tế bệnh viện bác sĩ điều trị bệnh nhân khám sức khỏe thuốc",
)

BENCHMARK_A_TAILS: tuple[str, ...] = (
    "buổi sáng",
    "buổi chiều",
    "hôm nay",
    "hôm qua",
    "tuần tới",
    "tuần trước",
)


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _snapshot_tree(root: Path) -> dict[str, tuple[int, str]]:
    snap: dict[str, tuple[int, str]] = {}
    if not root.exists():
        return snap
    for path in sorted(root.rglob("*")):
        if path.is_file():
            raw = path.read_bytes()
            snap[path.relative_to(root).as_posix()] = (
                len(raw),
                hashlib.sha256(raw).hexdigest(),
            )
    return snap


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
    has_audio: bool = False,
    orig_integrity: bool = True,
    edited_integrity: bool = True,
    orig_extraction: bool | None = None,
    edited_extraction: bool | None = None,
    orig_collector: str | None = None,
    edited_collector: str | None = None,
    title: str | None = None,
    quality_flags: Sequence[QualityFlag] | None = None,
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
        and orig_integrity
        and orig_extraction is True
        and isinstance(orig_text, str)
        and bool(orig_text.strip())
    )
    edit_usable = (
        has_edit
        and edited_integrity
        and edited_extraction is True
        and isinstance(edited_text, str)
        and bool(edited_text.strip())
    )
    has_paired = orig_usable and edit_usable

    if has_paired and orig_text is not None and edited_text is not None:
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
    nvn_orig = (
        compute_non_vietnamese_char_ratio(orig_text)
        if orig_usable and orig_text is not None
        else None
    )
    nvn_edit = (
        compute_non_vietnamese_char_ratio(edited_text)
        if edit_usable and edited_text is not None
        else None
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

    flags = list(quality_flags or [])
    if not quality_flags:
        if orig_usable and orig_text is not None and len(orig_text.strip()) < 50:
            flags.append(QualityFlag.TOO_SHORT_ORIGINAL)
        if edit_usable and edited_text is not None and len(edited_text.strip()) < 50:
            flags.append(QualityFlag.TOO_SHORT_EDITED)
        if not has_audio:
            flags.append(QualityFlag.MISSING_AUDIO)

    cid = cluster_id if cluster_id is not None else f"dup_{idx:04d}"
    return ProcessedRecord(
        record_id=record_id,
        local_key=local_key,
        duplicate_cluster_id=cid,
        duplicate_cluster_size=cluster_size,
        duplicate_match_type=match_type,  # type: ignore[arg-type]
        dedup_source_variant=dedup_variant,  # type: ignore[arg-type]
        exact_text_hash=exact_hash,
        title=title if title is not None else f"Ban tin tong hop gia lap {idx:03d}",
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
        non_vietnamese_char_ratio_original=nvn_orig,
        non_vietnamese_char_ratio_edited=nvn_edit,
        has_paired_transcripts=has_paired,
        pair_char_similarity=pair_m["pair_char_similarity"],
        pair_cer_proxy=pair_m["pair_cer_proxy"],
        pair_wer_proxy=pair_m["pair_wer_proxy"],
        pair_length_ratio=pair_m["pair_length_ratio"],
        quality_flags=flags,
    )


def _compute_modality_summary_local(
    records: Sequence[ProcessedRecord], kind: str
) -> ModalitySummary:
    mod = ModalitySummary()
    ext = 0
    for rec in records:
        st = getattr(rec, f"{kind}_state")
        if st.collector_status == "ok":
            mod.manifest_ok += 1
        elif st.collector_status == "unavailable":
            mod.manifest_unavailable += 1
        elif st.collector_status == "error":
            mod.manifest_error += 1
        elif st.collector_status == "missing":
            mod.manifest_missing += 1
        if st.file_exists:
            mod.file_exists_count += 1
        if st.integrity_passed:
            mod.integrity_passed_count += 1
        if st.extraction_succeeded is True:
            ext += 1
    mod.extraction_succeeded_count = None if kind == "audio" else ext
    return mod


def _build_corpus(
    records: Sequence[ProcessedRecord],
    *,
    is_trial_run: bool = False,
    skip_sha256: bool = False,
) -> LoadedCorpus:
    clusters: dict[str, tuple[int, str]] = {}
    empty_cnt = 0
    flag_counts: dict[QualityFlag, int] = {}
    for rec in records:
        if rec.dedup_source_variant == "none":
            empty_cnt += 1
        clusters[rec.duplicate_cluster_id] = (
            rec.duplicate_cluster_size,
            rec.duplicate_match_type,
        )
        for flg in rec.quality_flags:
            flag_counts[flg] = flag_counts.get(flg, 0) + 1

    hist: dict[str, int] = {}
    for c_size, _ in clusters.values():
        hist[str(c_size)] = hist.get(str(c_size), 0) + 1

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
            limit=len(records) if is_trial_run and records else None,
        ),
        total_records=len(records),
        modalities={
            "original": _compute_modality_summary_local(records, "original"),
            "edited": _compute_modality_summary_local(records, "edited"),
            "audio": _compute_modality_summary_local(records, "audio"),
        },
        quality_flag_counts=flag_counts,
        deduplication=DedupSummary(
            total_clusters=len(clusters),
            singleton_clusters=sum(1 for _, mt in clusters.values() if mt == "unique"),
            exact_clusters=sum(1 for _, mt in clusters.values() if mt == "exact"),
            near_clusters=sum(1 for _, mt in clusters.values() if mt == "near"),
            records_in_multi_clusters=sum(
                1 for r in records if r.duplicate_cluster_size > 1
            ),
            empty_or_unusable_records=empty_cnt,
            cluster_size_histogram=hist,
        ),
        output_files=[],
    )
    rec_digest = _sha256_text("|".join(r.record_id for r in records))
    fps = InputFingerprints(
        processed_summary_sha256="a" * 64,
        processed_records_sha256=rec_digest,
        interim_meta_sha256="c" * 64,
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


def _load_cfg(
    tmp_repo: Path,
    *,
    seed: int = 42,
    output_dir: str = "artifacts/reports/topic_test",
    topic_discovery: dict[str, Any] | None = None,
    reporting: dict[str, Any] | None = None,
    sampling: dict[str, Any] | None = None,
) -> AnalysisConfig:
    overrides: dict[str, Any] = {
        "seed": seed,
        "paths": {"output_dir": output_dir},
    }
    if topic_discovery is not None:
        overrides["topic_discovery"] = topic_discovery
    if reporting is not None:
        overrides["reporting"] = reporting
    if sampling is not None:
        overrides["sampling"] = sampling
    return load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides=overrides,
        repo_root=tmp_repo,
    )


def _build_benchmark_a_records() -> tuple[list[ProcessedRecord], list[str]]:
    """Tạo 21 bản ghi Benchmark A: 18 tích Descartes + 2 bản sao cụm 1 + 1 bản ngắn cụm 19."""
    cartesian_texts = [
        f"{body} {tail}" for body in BENCHMARK_A_BODIES for tail in BENCHMARK_A_TAILS
    ]
    assert len(cartesian_texts) == 18

    records: list[ProcessedRecord] = []
    # Cụm dup_0001 có 3 bản sao giống hệt của cartesian_texts[0]
    first_text = cartesian_texts[0]
    for dup_offset in range(3):
        rec_idx = 1 + dup_offset
        records.append(
            _make_record(
                rec_idx,
                orig_text=first_text,
                edited_text=first_text,
                cluster_id="dup_0001",
                cluster_size=3,
                match_type="exact",
            )
        )

    # 17 cụm singleton tiếp theo dup_0002 .. dup_0018 cho cartesian_texts[1..17]
    for i, text in enumerate(cartesian_texts[1:], start=2):
        rec_idx = i + 2
        records.append(
            _make_record(
                rec_idx,
                orig_text=text,
                edited_text=text,
                cluster_id=f"dup_{i:04d}",
                cluster_size=1,
                match_type="unique",
            )
        )

    # Cụm thứ 19: 1 bản ghi quá ngắn (< 50 ký tự)
    records.append(
        _make_record(
            21,
            orig_text="Bản tin ngắn dưới năm mươi ký tự.",
            edited_text="Bản tin ngắn dưới năm mươi ký tự.",
            cluster_id="dup_0019",
            cluster_size=1,
            match_type="unique",
        )
    )
    assert len(records) == 21
    return records, cartesian_texts


def _make_publish_bundle(
    corpus: LoadedCorpus,
    cfg: AnalysisConfig,
    out: topic_mod.TopicDiscoveryOutput,
    *,
    run_id: str = "run_20261219T040000Z_1234abcd",
) -> tuple[
    EdaSummaryReport,
    RunMetadata,
    dict[str, pd.DataFrame],
    dict[str, pd.DataFrame],
    dict[str, PublicTableSchema],
]:
    safe_cfg = cfg.to_safe_snapshot()
    cfg_sha = cfg.config_snapshot_sha256()
    execs: list[ModuleExecutionRecord] = []
    for mod_name in CANONICAL_ANALYSIS_MODULES:
        if mod_name == "topic_discovery":
            execs.append(
                ModuleExecutionRecord(
                    module_name="topic_discovery",
                    status=ModuleRunState.COMPLETED,
                    duration_sec=0.12,
                    reason=None,
                    resource_fingerprints=dict(out.resource_fingerprints),
                )
            )
        elif mod_name == "category_audit":
            execs.append(
                ModuleExecutionRecord(
                    module_name="category_audit",
                    status=ModuleRunState.SKIPPED,
                    duration_sec=None,
                    reason="excluded_by_project_scope",
                    resource_fingerprints={},
                )
            )
        else:
            execs.append(
                ModuleExecutionRecord(
                    module_name=mod_name,  # type: ignore[arg-type]
                    status=ModuleRunState.NOT_RUN,
                    duration_sec=None,
                    reason="not_selected_for_partial_run",
                    resource_fingerprints={},
                )
            )

    summary = EdaSummaryReport(
        eda_schema_version=EDA_SCHEMA_VERSION,
        run_id=run_id,
        technical_status=TechnicalStatus.PARTIAL,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=corpus.input_fingerprints.is_trial_input,
        input_fingerprints=corpus.input_fingerprints,
        safe_config=safe_cfg,
        module_executions=execs,
        topic_discovery=out.result,
        warnings=list(out.warnings),
    )
    meta = RunMetadata(
        run_id=run_id,
        started_at_utc=datetime(2026, 12, 19, 4, 0, 0, tzinfo=UTC),
        completed_at_utc=datetime(2026, 12, 19, 4, 0, 1, tzinfo=UTC),
        eda_pipeline_version=EDA_PIPELINE_VERSION,
        eda_schema_version=EDA_SCHEMA_VERSION,
        seed=cfg.seed,
        git_commit="cf590e7",
        input_fingerprints=corpus.input_fingerprints,
        safe_config=safe_cfg,
        config_snapshot_sha256=cfg_sha,
        module_executions=execs,
    )
    tables = {
        "topic_model_selection.csv": out.model_selection_df.copy(),
        "topic_top_keywords.csv": out.top_keywords_df.copy(),
    }
    manual = {k: v.copy() for k, v in out.manual_review_tables.items()}
    sel_schema = get_canonical_public_table_schema("topic_model_selection.csv")
    kw_schema = get_canonical_public_table_schema("topic_top_keywords.csv")
    assert sel_schema is not None and kw_schema is not None
    schemas = {
        "topic_model_selection.csv": sel_schema,
        "topic_top_keywords.csv": kw_schema,
    }
    return summary, meta, tables, manual, schemas


# ==============================================================================
# Bộ đối chứng A & B + T05 (Mô hình thực sklearn/scipy, tie-break, quota, fit budget)
# ==============================================================================


def test_benchmark_a_cluster_counting_and_real_sklearn_models(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Đối chứng A: N=21, G=19, dùng 18, loại 1, đối chứng sklearn thật, đảo thứ tự & bất biến bản sao."""
    records_21, cartesian_18 = _build_benchmark_a_records()
    publish_phase02_outputs(tmp_repo, records=records_21)

    cfg = _load_cfg(
        tmp_repo,
        seed=42,
        topic_discovery={
            "text_preference": "edited_first",
            "min_char_length": 50,
            "use_vietnamese_word_segmentation": False,
            "tfidf_min_df": 1,
            "tfidf_max_df": 0.85,
            "tfidf_ngram_range": [1, 2],
            "tfidf_max_features": 10000,
            "k_values": [2, 3, 4, 18, 19],
            "stability_seeds": [42, 43, 44],
            "top_k_keywords": 15,
            "representatives_per_cluster": 5,
        },
    )
    from vov_data_analysis.loader import load_verified_corpus

    corpus_21 = load_verified_corpus(cfg, repo_root=tmp_repo)
    assert len(corpus_21.records) == 21

    sel_21 = topic_mod.select_cluster_representatives(
        corpus_21, text_preference="edited_first", min_char_length=50
    )
    assert sel_21.total_clusters_input == 19
    assert sel_21.clusters_used == 18
    assert sel_21.clusters_excluded == 1
    assert sel_21.exclusion_reasons == {
        "no_usable_text": 0,
        "below_min_char_length": 1,
        "empty_after_template_removal": 0,
    }
    assert sel_21.representatives_df["raw_text"].tolist() == cartesian_18

    # Khi chỉ có 18 bản ghi gốc (chưa thêm 2 bản sao), tập văn bản fit phải giữ nguyên 100%
    records_18_only = [
        _make_record(
            idx,
            orig_text=txt,
            edited_text=txt,
            cluster_id=f"dup_{idx:04d}",
            cluster_size=1,
            match_type="unique",
        )
        for idx, txt in enumerate(cartesian_18, start=1)
    ]
    corpus_18 = _build_corpus(records_18_only)
    sel_18 = topic_mod.select_cluster_representatives(
        corpus_18, text_preference="edited_first", min_char_length=50
    )
    assert sel_21.representatives_df["cleaned_text"].tolist() == (
        sel_18.representatives_df["cleaned_text"].tolist()
    )

    out = topic_mod.run_topic_discovery(corpus_21, cfg, repo_root=tmp_repo)
    res = out.result
    assert res.total_clusters_input == 19
    assert res.clusters_used == 18
    assert res.clusters_excluded == 1
    assert res.k_values_evaluated == [2, 3, 4]
    assert res.k_values_skipped == [18, 19]
    assert res.stability_method == "hungarian_linear_sum_assignment"
    assert res.taxonomy_frozen is False
    assert len(res.k_metrics) == 3

    by_k = {m.k: m for m in res.k_metrics}
    assert set(by_k) == {2, 3, 4}

    # K=3 có Silhouette lớn nhất và kích thước K-Means sắp xếp [6, 6, 6]
    assert by_k[3].kmeans_silhouette is not None
    assert by_k[2].kmeans_silhouette is not None
    assert by_k[4].kmeans_silhouette is not None
    assert by_k[3].kmeans_silhouette > by_k[2].kmeans_silhouette
    assert by_k[3].kmeans_silhouette > by_k[4].kmeans_silhouette
    assert by_k[3].min_cluster_size == 6
    assert by_k[3].max_cluster_size == 6

    sel_df = out.model_selection_df
    km3_sizes = sorted(
        int(x)
        for x in sel_df[(sel_df["model"] == "kmeans") & (sel_df["k"] == 3)][
            "topic_size"
        ].tolist()
    )
    assert km3_sizes == [6, 6, 6]

    # K=3, quota=5 và đủ 6 mẫu mỗi nhóm -> 15 dòng representative của K-Means
    rep_df = out.manual_review_tables["topic_representatives"]
    km3_reps = rep_df[
        (rep_df["row_kind"] == "representative")
        & (rep_df["model"] == "kmeans")
        & (rep_df["k"] == 3)
    ]
    assert len(km3_reps) == 15

    # Xác nhận phân vùng thành viên ở K=3 trùng khớp 3 nhóm phần thân bất kể số hiệu nhãn
    row_no_to_body_idx: dict[int, int] = {}
    sorted_recs = sorted(corpus_21.records, key=lambda r: r.record_id)
    for r_no, rec in enumerate(sorted_recs, start=1):
        for b_idx, body in enumerate(BENCHMARK_A_BODIES):
            if rec.edited_text and rec.edited_text.startswith(body):
                row_no_to_body_idx[r_no] = b_idx
    seen_body_groups: set[int] = set()
    for topic_no in (1, 2, 3):
        t_rows = (
            km3_reps[km3_reps["topic_no"] == topic_no]["row_no"].astype(int).tolist()
        )
        assert len(t_rows) == 5
        body_ids = {row_no_to_body_idx[r] for r in t_rows}
        assert len(body_ids) == 1
        seen_body_groups.update(body_ids)
    assert seen_body_groups == {0, 1, 2}

    # Đối chứng độc lập trực tiếp bằng scikit-learn trên 18 văn bản theo đúng thứ tự
    direct_vec = TfidfVectorizer(
        min_df=1, max_df=0.85, ngram_range=(1, 2), max_features=10000
    )
    x_direct = direct_vec.fit_transform(cartesian_18)
    assert scipy.sparse.issparse(x_direct)
    assert x_direct.shape == (18, 103)

    # Chỉ densify ma trận nhỏ (18x103) trong test để kiểm chứng chuẩn Frobenius độc lập ||X - W @ H||_F
    x_dense_small = x_direct.toarray()
    for k_val in (2, 3, 4):
        km_direct = KMeans(n_clusters=k_val, random_state=42, n_init="auto").fit(
            x_direct
        )
        sil_direct = float(
            silhouette_score(x_direct, km_direct.labels_, metric="euclidean")
        )
        assert by_k[k_val].kmeans_silhouette == pytest.approx(sil_direct, abs=1e-12)

        nmf_direct = NMF(
            n_components=k_val,
            init="nndsvda",
            random_state=42,
            solver="cd",
            beta_loss="frobenius",
            shuffle=True,
            max_iter=500,
        )
        w_direct = nmf_direct.fit_transform(x_direct)
        h_direct = nmf_direct.components_
        frob_manual = float(
            np.linalg.norm(x_dense_small - (w_direct @ h_direct), "fro")
        )
        assert float(nmf_direct.reconstruction_err_) == pytest.approx(
            frob_manual, rel=1e-6, abs=1e-6
        )
        assert by_k[k_val].nmf_reconstruction_error == pytest.approx(
            float(nmf_direct.reconstruction_err_), abs=1e-12
        )

    # Đảo ngược thứ tự bản ghi đầu vào và chạy lặp: kết quả và CSV ổn định tuyệt đối
    reversed_corpus = _build_corpus(list(reversed(records_21)))
    out_rev = topic_mod.run_topic_discovery(reversed_corpus, cfg, repo_root=tmp_repo)
    assert out_rev.result == out.result
    pd.testing.assert_frame_equal(out_rev.model_selection_df, out.model_selection_df)
    pd.testing.assert_frame_equal(out_rev.top_keywords_df, out.top_keywords_df)
    pd.testing.assert_frame_equal(
        out_rev.manual_review_tables["topic_representatives"],
        out.manual_review_tables["topic_representatives"],
    )


def test_benchmark_b_hungarian_vs_greedy_and_seed_edge_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Đối chứng B: Hungarian=3/7 != greedy=1/3 != argmax=23/42, spy scipy thật, brute-force và biên."""
    seed_a = [{"a", "b", "c", "d", "e"}, {"a", "b", "f", "g", "h"}]
    seed_b = [{"a", "b", "c", "d", "f"}, {"c", "d", "e", "i", "j"}]

    # Kiểm chứng tay ma trận J = [[2/3, 3/7], [3/7, 0]]
    j_mat = np.array(
        [[len(a & b) / len(a | b) for b in seed_b] for a in seed_a],
        dtype=np.float64,
    )
    assert j_mat[0, 0] == pytest.approx(2.0 / 3.0, abs=1e-12)
    assert j_mat[0, 1] == pytest.approx(3.0 / 7.0, abs=1e-12)
    assert j_mat[1, 0] == pytest.approx(3.0 / 7.0, abs=1e-12)
    assert j_mat[1, 1] == pytest.approx(0.0, abs=1e-12)

    greedy_score = (j_mat[0, 0] + j_mat[1, 1]) / 2.0
    row_argmax_score = (float(np.max(j_mat[0])) + float(np.max(j_mat[1]))) / 2.0
    assert greedy_score == pytest.approx(1.0 / 3.0, abs=1e-12)
    assert row_argmax_score == pytest.approx(23.0 / 42.0, abs=1e-12)

    real_lsa = scipy.optimize.linear_sum_assignment
    lsa_calls: list[tuple[tuple[int, int], tuple[int, ...], tuple[int, ...]]] = []

    def _spy_lsa(*args: Any, **kwargs: Any) -> tuple[np.ndarray, np.ndarray]:
        rows, cols = real_lsa(*args, **kwargs)
        cost_arr = np.asarray(args[0])
        lsa_calls.append(
            (
                (int(cost_arr.shape[0]), int(cost_arr.shape[1])),
                tuple(int(r) for r in rows),
                tuple(int(c) for c in cols),
            )
        )
        return rows, cols

    monkeypatch.setattr(scipy.optimize, "linear_sum_assignment", _spy_lsa)

    score_ab = topic_mod.compute_hungarian_topic_stability([seed_a, seed_b])
    assert score_ab == pytest.approx(3.0 / 7.0, abs=1e-12)
    assert len(lsa_calls) == 1
    assert lsa_calls[0] == ((2, 2), (0, 1), (1, 0))

    # Đối chiếu brute-force mọi hoán vị cho K=3 và K=4
    rng = np.random.default_rng(42)
    vocab = [f"w{i}" for i in range(16)]
    for k_small in (2, 3, 4):
        s1 = [
            set(rng.choice(vocab, size=int(rng.integers(3, 8)), replace=False).tolist())
            for _ in range(k_small)
        ]
        s2 = [
            set(rng.choice(vocab, size=int(rng.integers(2, 7)), replace=False).tolist())
            for _ in range(k_small)
        ]
        expected_bf = max(
            sum(
                len(s1[idx] & s2[perm[idx]]) / len(s1[idx] | s2[perm[idx]])
                for idx in range(k_small)
            )
            / k_small
            for perm in itertools.permutations(range(k_small))
        )
        actual_h = topic_mod.compute_hungarian_topic_stability([s1, s2])
        assert actual_h == pytest.approx(expected_bf, abs=1e-12)

    # Hoán vị nhãn cho 1.0, rời nhau hoàn toàn cho 0.0
    seed_a_perm = [set(seed_a[1]), set(seed_a[0])]
    assert topic_mod.compute_hungarian_topic_stability([seed_a, seed_a_perm]) == (
        pytest.approx(1.0, abs=1e-12)
    )
    seed_disjoint = [{"x1", "x2"}, {"y1", "y2"}]
    assert topic_mod.compute_hungarian_topic_stability([seed_a, seed_disjoint]) == (
        pytest.approx(0.0, abs=1e-12)
    )

    # Ba seed phân biệt [A, B, A_copy] -> 3 cặp -> (3/7 + 1 + 3/7) / 3 = 13/21
    lsa_calls.clear()
    seed_a_copy = [set(t) for t in seed_a]
    score_aba = topic_mod.compute_hungarian_topic_stability(
        [seed_a, seed_b, seed_a_copy]
    )
    assert score_aba == pytest.approx(13.0 / 21.0, abs=1e-12)
    assert len(lsa_calls) == 3

    # Một seed -> None
    assert topic_mod.compute_hungarian_topic_stability([seed_a]) is None
    assert topic_mod.compute_hungarian_topic_stability([]) is None

    # Tập từ khóa rỗng: không coi hai tập rỗng là giống nhau 1.0, nghiệm thiếu từ dương trả None
    assert (
        topic_mod.compute_hungarian_topic_stability(
            [[{"a", "b"}, set()], [{"a", "b"}, set()]]
        )
        is None
    )

    # Topic có ít từ hơn quota & hòa điểm đối xứng vẫn tính chính xác:
    # J = [[1/3, 1/3], [1/2, 0]] -> Hungarian chọn (0->1, 1->0) cho (1/3 + 1/2) / 2 = 5/12
    tied_s1 = [{"a", "b"}, {"c"}]
    tied_s2 = [{"a", "c"}, {"b", "d"}]
    assert topic_mod.compute_hungarian_topic_stability([tied_s1, tied_s2]) == (
        pytest.approx((1.0 / 3.0 + 1.0 / 2.0) / 2.0, abs=1e-12)
    )

    # Lệch số topic giữa các seed hoặc K < 2 phải bị phát hiện và ném lỗi
    with pytest.raises(topic_mod.TopicDiscoveryError) as exc_mismatch:
        topic_mod.compute_hungarian_topic_stability(
            [[{"a"}, {"b"}], [{"a"}, {"b"}, {"c"}]]
        )
    assert exc_mismatch.value.error_code == "mismatched_seed_topic_counts"

    with pytest.raises(topic_mod.TopicDiscoveryError) as exc_k1:
        topic_mod.compute_hungarian_topic_stability([[{"a"}], [{"a"}]])
    assert exc_k1.value.error_code == "invalid_topic_count_for_stability"


# ==============================================================================
# T01 — Chọn đại diện cụm, fallback, ngưỡng 49/50/51, hòa điểm, bất biến & Step 04
# ==============================================================================


def test_t01_representative_selection_preferences_thresholds_ties_and_step04_alignment(
    tmp_repo: Path,
) -> None:
    """T01: edited_first/original_first, fallback, không lách ngưỡng, 49/50/51, tie-break, 3 lý do & Step 04."""
    txt_49 = ("giáo dục học sinh " * 4)[:49].rstrip()
    txt_49 = txt_49 + ("a" * (49 - len(txt_49)))
    txt_50 = ("y tế bệnh viện khám " * 4)[:50].rstrip()
    txt_50 = txt_50 + ("b" * (50 - len(txt_50)))
    txt_51 = ("bóng đá cầu thủ sân " * 4)[:51].rstrip()
    txt_51 = txt_51 + ("c" * (51 - len(txt_51)))
    assert (len(txt_49), len(txt_50), len(txt_51)) == (49, 50, 51)

    long_orig_80 = ("bóng đá sân cỏ cầu thủ thi đấu giải vô địch " * 3)[:80].rstrip()
    long_orig_80 = long_orig_80 + ("d" * (80 - len(long_orig_80)))
    med_edit_60 = ("giáo dục trường lớp học sinh giảng dạy kỳ thi " * 3)[:60].rstrip()
    med_edit_60 = med_edit_60 + ("e" * (60 - len(med_edit_60)))
    long_edit_65 = ("giáo dục trường lớp học sinh giảng dạy bài tập " * 3)[:65].rstrip()
    long_edit_65 = long_edit_65 + ("f" * (65 - len(long_edit_65)))

    records = [
        # dup_0001: edited khả dụng nhưng ngắn (49), original dài (80) trên CÙNG record -> KHÔNG lách sang original!
        _make_record(
            1,
            orig_text=long_orig_80,
            edited_text=txt_49,
            cluster_id="dup_0001",
            cluster_size=1,
            match_type="unique",
        ),
        # dup_0002: edited không khả dụng (None), fallback sang original=50 -> ĐẠT ngưỡng 50
        _make_record(
            2,
            orig_text=txt_50,
            edited_text=None,
            cluster_id="dup_0002",
            cluster_size=1,
            match_type="unique",
        ),
        # dup_0003: rec 3 ngắn (49), rec 4 có fallback original dài (80), rec 5 có edited (60), rec 6 có edited (65),
        # rec 7 hòa độ dài edited (65) nhưng record_id lớn hơn -> rec 6 thắng dưới edited_first!
        _make_record(
            3,
            orig_text=txt_49,
            edited_text=txt_49,
            cluster_id="dup_0003",
            cluster_size=5,
            match_type="near",
        ),
        _make_record(
            4,
            orig_text=long_orig_80,
            edited_text=None,
            cluster_id="dup_0003",
            cluster_size=5,
            match_type="near",
        ),
        _make_record(
            5,
            orig_text=txt_51,
            edited_text=med_edit_60,
            cluster_id="dup_0003",
            cluster_size=5,
            match_type="near",
        ),
        _make_record(
            6,
            orig_text=txt_51,
            edited_text=long_edit_65,
            cluster_id="dup_0003",
            cluster_size=5,
            match_type="near",
        ),
        _make_record(
            7,
            orig_text=txt_51,
            edited_text=long_edit_65,
            cluster_id="dup_0003",
            cluster_size=5,
            match_type="near",
        ),
        # dup_0004: không có text khả dụng (corrupt/missing) -> no_usable_text
        _make_record(
            8,
            orig_text=None,
            edited_text=None,
            orig_collector="ok",
            orig_extraction=False,
            cluster_id="dup_0004",
            cluster_size=1,
            match_type="unique",
        ),
        # dup_0005: đủ dài (>= 50) nhưng toàn stopword + dấu câu -> empty_after_template_removal
        _make_record(
            9,
            orig_text="và của các những là có được trong cho với tại từ đến về theo đã đang sẽ này đó !!!",
            edited_text="và của các những là có được trong cho với tại từ đến về theo đã đang sẽ này đó !!!",
            cluster_id="dup_0005",
            cluster_size=1,
            match_type="unique",
        ),
        # dup_0006: biên 51 ký tự -> đạt
        _make_record(
            10,
            orig_text=txt_51,
            edited_text=txt_51,
            cluster_id="dup_0006",
            cluster_size=1,
            match_type="unique",
        ),
    ]
    corpus = _build_corpus(records)
    records_before = copy.deepcopy(corpus.records)
    df_before = corpus.dataframe_copy()

    # 1. edited_first
    cfg_ef = _load_cfg(
        tmp_repo,
        topic_discovery={"text_preference": "edited_first", "min_char_length": 50},
    )
    cfg_snapshot_before = cfg_ef.model_dump(mode="python")
    sel_ef = topic_mod.select_cluster_representatives(
        corpus, text_preference="edited_first", min_char_length=50
    )
    assert sel_ef.total_clusters_input == 6
    assert sel_ef.clusters_used == 3
    assert sel_ef.clusters_excluded == 3
    assert sel_ef.exclusion_reasons == {
        "no_usable_text": 1,
        "below_min_char_length": 1,
        "empty_after_template_removal": 1,
    }
    reps_ef = sel_ef.representatives_df.set_index("duplicate_cluster_id")
    assert list(reps_ef.index) == ["dup_0002", "dup_0003", "dup_0006"]
    assert reps_ef.loc["dup_0002", "selected_variant"] == "original"
    # rec 6 thắng rec 4 (vì edited là preferred dù 65 < 80) và thắng rec 7 (record_id nhỏ hơn khi hòa 65)
    assert reps_ef.loc["dup_0003", "record_id"] == records[5].record_id
    assert reps_ef.loc["dup_0003", "selected_variant"] == "edited"

    # Đối chiếu Step 04 eligibility: eligible == clusters_used + empty_after_template_removal
    cs_ef = analyze_corpus_stats(corpus, cfg_ef)
    assert cs_ef.result.eligibility_counts["topic_discovery_clusters"] == (
        sel_ef.clusters_used + sel_ef.exclusion_reasons["empty_after_template_removal"]
    )

    # 2. original_first: dup_0001 nay dùng original (80 >= 50) nên đạt, và dup_0003 chọn rec 4 (original 80)!
    cfg_of = _load_cfg(
        tmp_repo,
        topic_discovery={"text_preference": "original_first", "min_char_length": 50},
    )
    sel_of = topic_mod.select_cluster_representatives(
        corpus, text_preference="original_first", min_char_length=50
    )
    assert sel_of.total_clusters_input == 6
    assert sel_of.clusters_used == 4
    assert sel_of.clusters_excluded == 2
    assert sel_of.exclusion_reasons == {
        "no_usable_text": 1,
        "below_min_char_length": 0,
        "empty_after_template_removal": 1,
    }
    reps_of = sel_of.representatives_df.set_index("duplicate_cluster_id")
    assert reps_of.loc["dup_0001", "selected_variant"] == "original"
    assert reps_of.loc["dup_0003", "record_id"] == records[3].record_id

    cs_of = analyze_corpus_stats(corpus, cfg_of)
    assert cs_of.result.eligibility_counts["topic_discovery_clusters"] == (
        sel_of.clusters_used + sel_of.exclusion_reasons["empty_after_template_removal"]
    )

    # Bất biến input
    assert corpus.records == records_before
    pd.testing.assert_frame_equal(corpus.dataframe_copy(), df_before)
    assert cfg_ef.model_dump(mode="python") == cfg_snapshot_before

    # Helper xử lý cả container 0 bản ghi (tình huống loader Phase 02 chặn nhưng helper vẫn an toàn)
    empty_summary = corpus.summary_report.model_copy(
        update={
            "total_records": 0,
            "deduplication": DedupSummary(
                total_clusters=0,
                singleton_clusters=0,
                exact_clusters=0,
                near_clusters=0,
                records_in_multi_clusters=0,
                empty_or_unusable_records=0,
                cluster_size_histogram={},
            ),
        }
    )
    empty_container = types.SimpleNamespace(records=(), summary_report=empty_summary)
    sel_empty = topic_mod.select_cluster_representatives(empty_container)  # type: ignore[arg-type]
    assert sel_empty.total_clusters_input == 0
    assert sel_empty.clusters_used == 0
    assert sel_empty.clusters_excluded == 0
    assert sel_empty.exclusion_reasons == {
        "no_usable_text": 0,
        "below_min_char_length": 0,
        "empty_after_template_removal": 0,
    }


# ==============================================================================
# T02 — Làm sạch tiếng Việt, template đầu/cuối/giữa, NFC/NFD, dấu câu & PyVi lazy
# ==============================================================================


def test_t02_vietnamese_cleaning_templates_nfc_nfd_and_pyvi_lazy_loading(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T02: stopword cụm dài, template chỉ cắt đúng đầu/cuối, không cắt chuỗi con, NFC/NFD & PyVi."""
    sw_path = tmp_repo / "configs" / "custom_stopwords.txt"
    sw_path.write_text(
        "# Stopwords thử nghiệm\n\nquý vị\nquý vị thính giả\nbàn\nquý vị\n",
        encoding="utf-8",
    )
    tpl_path = tmp_repo / "configs" / "custom_templates.txt"
    tpl_path.write_text(
        "prefix\tĐài Tiếng nói Việt Nam\n"
        "prefix\tĐài Tiếng nói Việt Nam xin kính chào\n"
        "suffix\tXin cảm ơn và hẹn gặp lại\n"
        "prefix\tĐài Tiếng nói Việt Nam\n",
        encoding="utf-8",
    )

    # 1. PyVi tắt -> tuyệt đối không import pyvi
    monkeypatch.delitem(sys.modules, "pyvi", raising=False)
    real_import = builtins.__import__

    def _forbid_pyvi_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pyvi" or name.startswith("pyvi."):
            raise AssertionError("pyvi must not be imported when segmentation=False")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _forbid_pyvi_import)

    raw_nfc = (
        "  Đài Tiếng nói Việt Nam xin kính chào, quý vị thính giả thân mến! "
        "Tại địa bàn bàn_thắng bóng_đá giáo dục giao thông; "
        "Đài Tiếng nói Việt Nam xin kính chào ở giữa bài vẫn giữ nguyên, "
        "Xin cảm ơn và hẹn gặp lại ở giữa bài cũng giữ, "
        "Xin cảm ơn và hẹn gặp lại!  "
    )
    raw_nfd = unicodedata.normalize("NFD", raw_nfc)

    rec_nfc = _make_record(1, orig_text=raw_nfc, edited_text=raw_nfc)
    rec_nfd = _make_record(2, orig_text=raw_nfd, edited_text=raw_nfd)
    rec_empty_after = _make_record(
        3,
        orig_text="Đài Tiếng nói Việt Nam xin kính chào quý vị thính giả và của các Xin cảm ơn và hẹn gặp lại!",
        edited_text="Đài Tiếng nói Việt Nam xin kính chào quý vị thính giả và của các Xin cảm ơn và hẹn gặp lại!",
    )
    corpus = _build_corpus([rec_nfc, rec_nfd, rec_empty_after])
    sel = topic_mod.select_cluster_representatives(
        corpus,
        stopwords_file="configs/custom_stopwords.txt",
        templates_file="configs/custom_templates.txt",
        repo_root=tmp_repo,
    )
    assert sel.clusters_used == 2
    assert sel.exclusion_reasons["empty_after_template_removal"] == 1

    cleaned_0 = str(sel.representatives_df.loc[0, "cleaned_text"])
    cleaned_1 = str(sel.representatives_df.loc[1, "cleaned_text"])
    # NFC và NFD cho chuỗi token NFC giống hệt nhau
    assert cleaned_0 == cleaned_1
    assert unicodedata.normalize("NFC", cleaned_0) == cleaned_0
    toks = cleaned_0.split()
    # Cụm "quý vị thính giả" bị loại hết (không để sót "thính giả"), giữ "thân mến"
    assert "thân" in toks and "mến" in toks
    assert "thính" not in toks
    # Không xóa chuỗi con: stopword "bàn" chỉ loại token độc lập "bàn" nếu có, KHÔNG cắt "địa" / "bàn_thắng"?
    # Lưu ý "địa bàn" là 2 từ rời nên "bàn" bị loại còn "địa" giữ nguyên; "bàn_thắng" giữ nguyên trọn token!
    assert "bàn_thắng" in toks
    assert "bàn" not in toks
    # Giữ dấu tiếng Việt phân biệt "giáo" với "giao"
    assert "giáo" in toks and "giao" in toks
    # Câu giống template nằm ở GIỮA bản tin vẫn còn nguyên ("đài", "tiếng", "nói", "việt", "nam", "cảm", "ơn")
    assert "đài" in toks and "việt" in toks and "cảm" in toks

    monkeypatch.setattr(builtins, "__import__", real_import)

    # 2. Bật PyVi với backend hợp lệ giả lập -> sinh từ ghép & bigram từ ghép đúng tfidf_ngram_range
    fake_pyvi_mod = types.ModuleType("pyvi")
    fake_pyvi_mod.__version__ = "0.1.1-synthetic"  # type: ignore[attr-defined]

    class _FakeViTokenizer:
        @staticmethod
        def tokenize(s: str) -> str:
            out = unicodedata.normalize("NFC", s)
            for pair in (
                "giáo dục",
                "trường lớp",
                "học sinh",
                "bóng đá",
                "sân cỏ",
                "cầu thủ",
                "y tế",
                "bệnh viện",
                "bác sĩ",
            ):
                out = out.replace(pair, pair.replace(" ", "_"))
                out = out.replace(
                    pair.capitalize(), pair.capitalize().replace(" ", "_")
                )
            return out

    fake_pyvi_mod.ViTokenizer = _FakeViTokenizer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pyvi", fake_pyvi_mod)

    seg_records = [
        _make_record(
            1,
            orig_text="Chương trình giáo dục trường lớp học sinh nâng cao chất lượng đào tạo mới.",
            edited_text="Chương trình giáo dục trường lớp học sinh nâng cao chất lượng đào tạo mới.",
        ),
        _make_record(
            2,
            orig_text="Hoạt động giáo dục trường lớp học sinh phát triển năng lực toàn diện.",
            edited_text="Hoạt động giáo dục trường lớp học sinh phát triển năng lực toàn diện.",
        ),
        _make_record(
            3,
            orig_text="Giải đấu bóng đá sân cỏ cầu thủ cống hiến nhiều pha lập công đẹp mắt.",
            edited_text="Giải đấu bóng đá sân cỏ cầu thủ cống hiến nhiều pha lập công đẹp mắt.",
        ),
        _make_record(
            4,
            orig_text="Trận cầu bóng đá sân cỏ cầu thủ thu hút đông đảo khán giả cổ vũ.",
            edited_text="Trận cầu bóng đá sân cỏ cầu thủ thu hút đông đảo khán giả cổ vũ.",
        ),
    ]
    seg_corpus = _build_corpus(seg_records)
    seg_cfg = _load_cfg(
        tmp_repo,
        topic_discovery={
            "use_vietnamese_word_segmentation": True,
            "tfidf_min_df": 1,
            "tfidf_max_df": 1.0,
            "tfidf_ngram_range": [1, 2],
            "k_values": [2],
        },
    )
    seg_out = topic_mod.run_topic_discovery(seg_corpus, seg_cfg, repo_root=tmp_repo)
    seg_kws = set(
        seg_out.manual_review_tables["topic_representatives"]
        .query("row_kind == 'keyword'")["keyword"]
        .tolist()
    )
    assert "giáo_dục" in seg_kws
    assert "giáo_dục trường_lớp" in seg_kws

    # Kiểm chứng ngram_range=(2, 2) chỉ sinh bigram (mọi keyword chứa đúng 1 dấu cách)
    bi_cfg = _load_cfg(
        tmp_repo,
        topic_discovery={
            "use_vietnamese_word_segmentation": True,
            "tfidf_min_df": 1,
            "tfidf_max_df": 1.0,
            "tfidf_ngram_range": [2, 2],
            "k_values": [2],
        },
    )
    bi_out = topic_mod.run_topic_discovery(seg_corpus, bi_cfg, repo_root=tmp_repo)
    bi_kws = (
        bi_out.manual_review_tables["topic_representatives"]
        .query("row_kind == 'keyword'")["keyword"]
        .tolist()
    )
    assert bi_kws
    assert all(" " in kw for kw in bi_kws)

    # 3. Bật PyVi nhưng backend thiếu -> báo lỗi có mã missing_pyvi_backend, KHÔNG tự fallback
    monkeypatch.delitem(sys.modules, "pyvi", raising=False)

    def _missing_pyvi_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pyvi" or name.startswith("pyvi."):
            raise ImportError("simulated missing pyvi")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _missing_pyvi_import)
    with pytest.raises(topic_mod.TopicDiscoveryConfigError) as exc_pyvi:
        topic_mod.run_topic_discovery(seg_corpus, seg_cfg, repo_root=tmp_repo)
    assert exc_pyvi.value.error_code == "missing_pyvi_backend"


# ==============================================================================
# T03 — Đọc tài nguyên ở CWD khác, path guard, encoding, format & 1-byte fingerprint
# ==============================================================================


def test_t03_resource_files_cwd_independence_path_guards_encoding_and_1byte_fingerprint(
    tmp_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T03: đổi CWD vẫn bám repo_root, chặn path/encoding/format lỗi, đổi 1 byte đổi fingerprint xuyên tới manifest."""
    records_21, _ = _build_benchmark_a_records()
    publish_phase02_outputs(tmp_repo, records=records_21)

    cfg_yaml = tmp_repo / "configs" / "topic_t03.local.yaml"
    cfg_yaml.write_text(
        "topic_discovery:\n  tfidf_min_df: 1\n  k_values: [2, 3]\n",
        encoding="utf-8",
    )
    sw_file = tmp_repo / "configs" / "sw_t03.txt"
    tpl_file = tmp_repo / "configs" / "tpl_t03.txt"
    sw_file.write_bytes("từ_thừa_thử_nghiệm\n".encode())
    tpl_file.write_bytes("prefix\tlời mở đầu bản tin thử nghiệm\n".encode())

    elsewhere_cwd = tmp_path / "external_cwd"
    elsewhere_cwd.mkdir()
    monkeypatch.chdir(elsewhere_cwd)

    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    rc1 = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(cfg_yaml),
            "--modules",
            "topic_discovery",
            "--topic-stopwords-file",
            "configs/sw_t03.txt",
            "--topic-templates-file",
            "configs/tpl_t03.txt",
            "--output-dir",
            "artifacts/reports/t03_run1",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc1 == 0

    man1 = EdaOutputManifest.model_validate_json(
        (tmp_repo / "artifacts" / "reports" / "t03_run1" / MANIFEST_FILENAME).read_text(
            encoding="utf-8"
        )
    )
    meta1 = RunMetadata.model_validate_json(
        (
            tmp_repo / "artifacts" / "reports" / "t03_run1" / "run_metadata.json"
        ).read_text(encoding="utf-8")
    )

    # Đổi đúng 1 byte (thêm 1 dòng trống `\n` ở cuối file stopwords) — JSONL và safe_config giữ nguyên 100%!
    sw_file.write_bytes("từ_thừa_thử_nghiệm\n\n".encode())
    rc2 = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(cfg_yaml),
            "--modules",
            "topic_discovery",
            "--topic-stopwords-file",
            "configs/sw_t03.txt",
            "--topic-templates-file",
            "configs/tpl_t03.txt",
            "--output-dir",
            "artifacts/reports/t03_run2",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc2 == 0
    man2 = EdaOutputManifest.model_validate_json(
        (tmp_repo / "artifacts" / "reports" / "t03_run2" / MANIFEST_FILENAME).read_text(
            encoding="utf-8"
        )
    )
    assert man1.input_fingerprints == man2.input_fingerprints
    assert man1.config_snapshot_sha256 == man2.config_snapshot_sha256
    assert (
        man1.resource_fingerprints["topic_discovery:custom_stopwords_file_sha256"]
        != man2.resource_fingerprints["topic_discovery:custom_stopwords_file_sha256"]
    )
    assert (
        man1.resource_fingerprints["topic_discovery:effective_stopwords_sha256"]
        != man2.resource_fingerprints["topic_discovery:effective_stopwords_sha256"]
    )
    # Không lưu đường dẫn hay nội dung file tài nguyên vào metadata/manifest
    for raw_json in (
        man1.model_dump_json(),
        meta1.model_dump_json(),
        man2.model_dump_json(),
    ):
        assert "sw_t03.txt" not in raw_json
        assert "tpl_t03.txt" not in raw_json
        assert "từ_thừa_thử_nghiệm" not in raw_json

    # Các ca lỗi đường dẫn, encoding, định dạng template
    (tmp_repo / "outside_configs.txt").write_text("abc\n", encoding="utf-8")
    (tmp_repo / "configs" / "bad_ext.yaml").write_text("abc\n", encoding="utf-8")
    (tmp_repo / "configs" / "bad_utf8.txt").write_bytes(b"\xff\xfe\xfa")
    (tmp_repo / "configs" / "bad_tpl_no_tab.txt").write_text(
        "prefix xin chào\n", encoding="utf-8"
    )
    (tmp_repo / "configs" / "bad_tpl_edge.txt").write_text(
        "middle\txin chào\n", encoding="utf-8"
    )
    (tmp_repo / "configs" / "bad_tpl_punct.txt").write_text(
        "prefix\t!!!\n", encoding="utf-8"
    )
    (tmp_repo / "configs" / "dir_as_file.txt").mkdir()

    cfg_obj = load_analysis_config(
        base_cfg,
        local_config_path=cfg_yaml,
        cli_overrides={"paths": {"output_dir": "artifacts/reports/t03_err"}},
        repo_root=tmp_repo,
    )
    from vov_data_analysis.loader import load_verified_corpus

    verified_corpus = load_verified_corpus(cfg_obj, repo_root=tmp_repo)

    bad_sw_cases = [
        ("../outside.txt", "unsafe_topic_resource_path"),
        (str(sw_file.resolve()), "unsafe_topic_resource_path"),
        ("outside_configs.txt", "unsafe_topic_resource_path"),
        ("data/processed/records_v1.jsonl", "unsafe_topic_resource_path"),
        ("configs/bad_ext.yaml", "invalid_topic_resource_path"),
        ("configs/missing_404.txt", "missing_topic_resource_file"),
        ("configs/dir_as_file.txt", "invalid_topic_resource_file_type"),
        ("configs/bad_utf8.txt", "invalid_topic_resource_encoding"),
    ]
    for bad_path, exp_code in bad_sw_cases:
        with pytest.raises(topic_mod.TopicDiscoveryConfigError) as exc_info:
            topic_mod.run_topic_discovery(
                verified_corpus,
                cfg_obj,
                stopwords_file=bad_path,
                repo_root=tmp_repo,
            )
        assert exc_info.value.error_code == exp_code
        assert str(bad_path) not in str(exc_info.value)

    for bad_tpl in (
        "configs/bad_tpl_no_tab.txt",
        "configs/bad_tpl_edge.txt",
        "configs/bad_tpl_punct.txt",
    ):
        with pytest.raises(topic_mod.TopicDiscoveryConfigError) as exc_tpl:
            topic_mod.run_topic_discovery(
                verified_corpus,
                cfg_obj,
                templates_file=bad_tpl,
                repo_root=tmp_repo,
            )
        assert exc_tpl.value.error_code == "invalid_topic_templates_format"

    # Truyền cờ tài nguyên nhưng KHÔNG chọn topic_discovery -> báo lỗi mã 2 trước I/O, không đọc file
    unreadable_sw = "configs/missing_never_opened.txt"
    rc_wrong_mod = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--modules",
            "corpus_stats",
            "--topic-stopwords-file",
            unreadable_sw,
            "--output-dir",
            "artifacts/reports/t03_wrong_mod",
        ],
        repo_root=tmp_repo,
    )
    err_wrong = capsys.readouterr().err
    assert rc_wrong_mod == 2
    assert unreadable_sw not in err_wrong
    assert not (tmp_repo / "artifacts" / "reports" / "t03_wrong_mod").exists()


# ==============================================================================
# T04 & T05 — Ma trận biên, zero vectors, K>n_features, suy biến, NMF caution, fit count
# ==============================================================================


def test_t04_matrix_and_model_edge_cases_zero_vectors_degeneracy_and_nmf_caution(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T04: đủ 12 ca biên từ 0 ứng viên, K>=n_fit, K>n_features, vocab rỗng, DF xung đột, zero vector tới NMF size=0."""
    # 1. Không có ứng viên usable (clusters_used == 0)
    rec_unusable = _make_record(
        1, orig_text=None, edited_text=None, orig_collector="missing"
    )
    out_none = topic_mod.run_topic_discovery(
        _build_corpus([rec_unusable]),
        _load_cfg(tmp_repo, topic_discovery={"k_values": [2, 3]}),
        repo_root=tmp_repo,
    )
    assert out_none.result.clusters_used == 0
    assert out_none.result.k_values_evaluated == []
    assert out_none.result.k_values_skipped == [2, 3]
    assert out_none.result.k_metrics == []
    assert len(out_none.model_selection_df) == 4
    assert set(out_none.model_selection_df["status"]) == {"skipped"}
    assert set(out_none.model_selection_df["diagnostic_code"]) == {"no_usable_clusters"}
    assert out_none.top_keywords_df.empty
    assert out_none.manual_review_tables == {}

    # 2. Mọi K đều >= clusters_used (3 cụm hợp lệ, K=[4, 6], min_df=5 vẫn KHÔNG ép fit TF-IDF!)
    three_recs = [
        _make_record(
            i,
            orig_text=f"{BENCHMARK_A_BODIES[i - 1]} buổi sáng",
            edited_text=f"{BENCHMARK_A_BODIES[i - 1]} buổi sáng",
        )
        for i in range(1, 4)
    ]
    out_all_skip = topic_mod.run_topic_discovery(
        _build_corpus(three_recs),
        _load_cfg(tmp_repo, topic_discovery={"tfidf_min_df": 5, "k_values": [4, 6]}),
        repo_root=tmp_repo,
    )
    assert out_all_skip.result.clusters_used == 3
    assert out_all_skip.result.k_values_evaluated == []
    assert out_all_skip.result.k_values_skipped == [4, 6]
    assert set(out_all_skip.model_selection_df["diagnostic_code"]) == {
        "k_ge_clusters_used"
    }

    # 3. min_df / max_df xung đột (5 cụm, K=[2], min_df=5, max_df=0.5 -> max_doc=2 < 5)
    five_recs = [
        _make_record(
            i,
            orig_text=f"{BENCHMARK_A_BODIES[i % 3]} hôm nay bản tin số {i}",
            edited_text=f"{BENCHMARK_A_BODIES[i % 3]} hôm nay bản tin số {i}",
        )
        for i in range(1, 6)
    ]
    with pytest.raises(topic_mod.TopicDiscoveryConfigError) as exc_df:
        topic_mod.run_topic_discovery(
            _build_corpus(five_recs),
            _load_cfg(
                tmp_repo,
                topic_discovery={
                    "tfidf_min_df": 5,
                    "tfidf_max_df": 0.5,
                    "k_values": [2],
                },
            ),
            repo_root=tmp_repo,
        )
    assert exc_df.value.error_code == "infeasible_tfidf_df_bounds"

    # 4. Từ vựng rỗng dù min_df <= max_df_docs (5 cụm hoàn toàn rời nhau, min_df=4, max_df=1.0, K=[2])
    disjoint_5 = [
        _make_record(
            1,
            orig_text="alpha01 alpha02 alpha03 alpha04 alpha05 alpha06 alpha07 alpha08 alpha09",
            edited_text="alpha01 alpha02 alpha03 alpha04 alpha05 alpha06 alpha07 alpha08 alpha09",
        ),
        _make_record(
            2,
            orig_text="bravo01 bravo02 bravo03 bravo04 bravo05 bravo06 bravo07 bravo08 bravo09",
            edited_text="bravo01 bravo02 bravo03 bravo04 bravo05 bravo06 bravo07 bravo08 bravo09",
        ),
        _make_record(
            3,
            orig_text="charlie01 charlie02 charlie03 charlie04 charlie05 charlie06 charlie07",
            edited_text="charlie01 charlie02 charlie03 charlie04 charlie05 charlie06 charlie07",
        ),
        _make_record(
            4,
            orig_text="delta01 delta02 delta03 delta04 delta05 delta06 delta07 delta08 delta09",
            edited_text="delta01 delta02 delta03 delta04 delta05 delta06 delta07 delta08 delta09",
        ),
        _make_record(
            5,
            orig_text="echo01 echo02 echo03 echo04 echo05 echo06 echo07 echo08 echo09 echo10",
            edited_text="echo01 echo02 echo03 echo04 echo05 echo06 echo07 echo08 echo09 echo10",
        ),
    ]
    with pytest.raises(topic_mod.TopicDiscoveryConfigError) as exc_empty_v:
        topic_mod.run_topic_discovery(
            _build_corpus(disjoint_5),
            _load_cfg(
                tmp_repo,
                topic_discovery={
                    "tfidf_min_df": 4,
                    "tfidf_max_df": 1.0,
                    "k_values": [2],
                },
            ),
            repo_root=tmp_repo,
        )
    assert exc_empty_v.value.error_code == "empty_tfidf_vocabulary"

    # 5. Một hàng zero sau min_df + kiểm tra K == n_fit bị skip với k_ge_n_fit & giữ warning khi tắt CSV
    zero_row_recs = [
        _make_record(
            1,
            orig_text=f"{BENCHMARK_A_BODIES[0]} buổi sáng",
            edited_text=f"{BENCHMARK_A_BODIES[0]} buổi sáng",
        ),
        _make_record(
            2,
            orig_text=f"{BENCHMARK_A_BODIES[0]} buổi chiều",
            edited_text=f"{BENCHMARK_A_BODIES[0]} buổi chiều",
        ),
        _make_record(
            3,
            orig_text=f"{BENCHMARK_A_BODIES[1]} buổi sáng",
            edited_text=f"{BENCHMARK_A_BODIES[1]} buổi sáng",
        ),
        _make_record(
            4,
            orig_text=f"{BENCHMARK_A_BODIES[1]} buổi chiều",
            edited_text=f"{BENCHMARK_A_BODIES[1]} buổi chiều",
        ),
        # Bản ghi thứ 5 chỉ gồm các từ xuất hiện đúng 1 lần -> vector bằng 0 khi min_df=2
        _make_record(
            5,
            orig_text="đơn_lẻ_một đơn_lẻ_hai đơn_lẻ_ba đơn_lẻ_bốn đơn_lẻ_năm đơn_lẻ_sáu",
            edited_text="đơn_lẻ_một đơn_lẻ_hai đơn_lẻ_ba đơn_lẻ_bốn đơn_lẻ_năm đơn_lẻ_sáu",
        ),
    ]
    cfg_zero1 = _load_cfg(
        tmp_repo,
        topic_discovery={"tfidf_min_df": 2, "tfidf_max_df": 1.0, "k_values": [2, 4]},
        reporting={"export_csv_tables": False},
    )
    out_zero1 = topic_mod.run_topic_discovery(
        _build_corpus(zero_row_recs), cfg_zero1, repo_root=tmp_repo
    )
    assert out_zero1.result.clusters_used == 5
    # n_fit = 5 - 1 = 4 -> K=2 evaluated, K=4 (== n_fit) skipped với k_ge_n_fit!
    assert out_zero1.result.k_values_evaluated == [2]
    assert out_zero1.result.k_values_skipped == [4]
    assert "tfidf_zero_vectors_excluded_from_fit" in out_zero1.warnings
    assert set(out_zero1.model_selection_df["zero_vector_count"].astype(int)) == {1}
    assert set(out_zero1.model_selection_df["n_fit"].astype(int)) == {4}
    k4_rows = out_zero1.model_selection_df[out_zero1.model_selection_df["k"] == 4]
    assert set(k4_rows["diagnostic_code"]) == {"k_ge_n_fit"}
    # Hàng số 5 (row_no=5) tuyệt đối không xuất hiện trong đại diện!
    rep_z = out_zero1.manual_review_tables["topic_representatives"]
    assert 5 not in set(
        rep_z.query("row_kind == 'representative'")["row_no"].astype(int).tolist()
    )

    # 6. Toàn ma trận bằng 0 (mô phỏng ma trận sparse 0 nnz sau transform) -> empty_tfidf_matrix
    orig_build_matrix = topic_mod._build_shared_tfidf_matrix

    def _mock_zero_matrix(*args: Any, **kwargs: Any) -> Any:
        _, terms = orig_build_matrix(*args, **kwargs)
        return scipy.sparse.csr_matrix((4, len(terms)), dtype=np.float64), terms

    monkeypatch.setattr(topic_mod, "_build_shared_tfidf_matrix", _mock_zero_matrix)
    with pytest.raises(topic_mod.TopicDiscoveryConfigError) as exc_all_zero:
        topic_mod.run_topic_discovery(
            _build_corpus(zero_row_recs[:4]),
            _load_cfg(tmp_repo, topic_discovery={"tfidf_min_df": 1, "k_values": [2]}),
            repo_root=tmp_repo,
        )
    assert exc_all_zero.value.error_code == "empty_tfidf_matrix"
    monkeypatch.setattr(topic_mod, "_build_shared_tfidf_matrix", orig_build_matrix)

    # 7. K > n_features (6 cụm, chỉ có 2 từ vựng `alpha_mot`, `beta_hai`, K=3 < n_fit=6 nhưng n_features=2 < 3)
    low_feat_recs = [
        _make_record(
            i,
            orig_text=("alpha_mot " * 8) if i <= 3 else ("beta_hai " * 8),
            edited_text=("alpha_mot " * 8) if i <= 3 else ("beta_hai " * 8),
        )
        for i in range(1, 7)
    ]
    out_k_gt_f = topic_mod.run_topic_discovery(
        _build_corpus(low_feat_recs),
        _load_cfg(
            tmp_repo,
            topic_discovery={
                "tfidf_min_df": 1,
                "tfidf_max_df": 1.0,
                "tfidf_ngram_range": [1, 1],
                "k_values": [2, 3],
            },
        ),
        repo_root=tmp_repo,
    )
    assert out_k_gt_f.result.k_values_evaluated == [2, 3]
    m_by_k = {m.k: m for m in out_k_gt_f.result.k_metrics}
    # Ở K=2: cả K-Means và NMF đều chạy được, 2 vector phân biệt cho 2 cụm size [3, 3]
    assert m_by_k[2].kmeans_silhouette is not None
    assert m_by_k[2].nmf_reconstruction_error is not None
    # Ở K=3: n_features=2 < 3 nên NMF nndsvda bị skip riêng; đồng thời n_distinct_vectors=2 < 3 nên K-Means suy biến!
    assert m_by_k[3].nmf_reconstruction_error is None
    assert m_by_k[3].nmf_stability_hungarian is None
    assert m_by_k[3].min_cluster_size == 0
    assert m_by_k[3].kmeans_stability_hungarian is None
    nmf_k3 = out_k_gt_f.model_selection_df.query("model == 'nmf' and k == 3")
    assert len(nmf_k3) == 1
    assert nmf_k3.iloc[0]["status"] == "skipped"
    assert nmf_k3.iloc[0]["diagnostic_code"] == "nmf_nndsvda_k_gt_n_features"
    km_k3 = out_k_gt_f.model_selection_df.query("model == 'kmeans' and k == 3")
    assert len(km_k3) == 3
    assert set(km_k3["status"]) == {"degenerate"}
    assert set(km_k3["diagnostic_code"]) == {"insufficient_distinct_vectors"}

    # 7b. Tất cả n_fit vector giống hệt nhau (n_distinct_vectors == 1) -> actual_labels == 1 -> silhouette = None
    identical_recs = [
        _make_record(
            i,
            orig_text=f"{BENCHMARK_A_BODIES[0]} buổi sáng",
            edited_text=f"{BENCHMARK_A_BODIES[0]} buổi sáng",
        )
        for i in range(1, 5)
    ]
    out_ident = topic_mod.run_topic_discovery(
        _build_corpus(identical_recs),
        _load_cfg(
            tmp_repo,
            topic_discovery={"tfidf_min_df": 1, "tfidf_max_df": 1.0, "k_values": [2]},
        ),
        repo_root=tmp_repo,
    )
    assert out_ident.result.k_metrics[0].kmeans_silhouette is None
    assert out_ident.result.k_metrics[0].min_cluster_size == 0

    # 8. NMF không hội tụ (kích hoạt ConvergenceWarning thật của sklearn NMF với max_iter=1)
    records_21, _ = _build_benchmark_a_records()
    corpus_21 = _build_corpus(records_21)
    real_nmf_cls = NMF

    def _low_iter_nmf(*args: Any, **kwargs: Any) -> NMF:
        kwargs["max_iter"] = 1
        return real_nmf_cls(*args, **kwargs)

    monkeypatch.setattr(topic_mod, "_get_sklearn_nmf_class", lambda: _low_iter_nmf)
    out_nonconv = topic_mod.run_topic_discovery(
        corpus_21,
        _load_cfg(
            tmp_repo,
            topic_discovery={
                "tfidf_min_df": 1,
                "k_values": [3],
                "stability_seeds": [42, 43],
            },
        ),
        repo_root=tmp_repo,
    )
    assert "nmf_convergence_warning_detected" in out_nonconv.warnings
    nmf_nc_rows = out_nonconv.model_selection_df.query("model == 'nmf' and k == 3")
    assert set(nmf_nc_rows["status"]) == {"completed_with_caution"}
    assert set(nmf_nc_rows["diagnostic_code"]) == {"nmf_convergence_warning"}
    monkeypatch.undo()

    # 9. Hàng W toàn 0 (unassigned) và thành phần NMF có size=0 nhưng H có từ khóa dương
    # Kiểm chứng trực tiếp trên bộ tổng hợp nghiệm NMF thật để đảm bảo không dồn vào topic 1 & vẫn giữ từ khóa H
    w_synth = np.array(
        [
            [0.8, 0.1, 0.2],
            [0.7, 0.0, 0.3],
            [0.1, 0.9, 0.4],
            [0.0, 0.0, 0.0],  # Hàng W toàn 0 -> unassigned = 1
        ],
        dtype=np.float64,
    )
    # Topic 3 (index 2) không bao giờ thắng argmax ở cột 2 (0.2 < 0.8, 0.3 < 0.7, 0.4 < 0.9) -> size = 0!
    # Nhưng H[2] vẫn có trọng số dương cho từ khóa!
    h_synth = np.array(
        [
            [0.9, 0.4, 0.0, 0.0],
            [0.0, 0.2, 0.8, 0.0],
            [0.0, 0.0, 0.3, 0.7],
        ],
        dtype=np.float64,
    )
    nmf_art = topic_mod._summarize_nmf_primary_fit(
        w_matrix=w_synth,
        h_matrix=h_synth,
        reconstruction_error=0.25,
        converged=True,
        vocab_terms=("bóng_đá", "giáo_dục", "kinh_tế", "y_tế"),
        fit_row_nos=(1, 2, 3, 4),
        fit_variants=("edited", "edited", "edited", "edited"),
        fit_excerpts=("Ex 1", "Ex 2", "Ex 3", "Ex 4"),
        top_k_keywords=5,
        representatives_per_cluster=5,
    )
    assert nmf_art.topic_sizes == (2, 1, 0)
    assert nmf_art.unassigned_count == 1
    assert sum(nmf_art.topic_sizes) + nmf_art.unassigned_count == 4
    assert nmf_art.status == "completed_with_caution"
    # Topic 3 (index 2) có size=0, 0 đại diện, nhưng VẪN có đủ 2 từ khóa dương ('y_tế', 'kinh_tế')!
    assert len(nmf_art.representatives_by_topic[2]) == 0
    assert [kw.term for kw in nmf_art.keywords_by_topic[2]] == ["y_tế", "kinh_tế"]
    # Hàng W toàn 0 (row_no=4) không xuất hiện ở bất kỳ topic nào!
    all_rep_rows = [r.row_no for reps in nmf_art.representatives_by_topic for r in reps]
    assert 4 not in all_rep_rows


def test_t05_keywords_representatives_tie_breaks_quota_and_fit_budget(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T05: tie-break từ khóa NFC tăng dần, tie-break mẫu theo row_no, không lặp fit, seed chính ngoài stability_seeds."""
    # 1. Tie-break từ khóa có cùng trọng số dương: hòa theo từ NFC tăng dần, bỏ qua trọng số <= 0
    kws = topic_mod._extract_top_keywords_from_weights(
        np.array([0.0, 0.5, 0.5, -0.1, 0.8], dtype=np.float64),
        vocab_terms=("an_ninh", "bóng_đá", "âm_nhạc", "đời_sống", "y_tế"),
        term_to_no={"an_ninh": 1, "bóng_đá": 2, "âm_nhạc": 3, "đời_sống": 4, "y_tế": 5},
        top_k=10,
    )
    # Chỉ lấy 3 từ > 0.0: 0.8 ('y_tế'), rồi hòa 0.5 giữa 'bóng_đá' và 'âm_nhạc' ('bóng_đá' < 'âm_nhạc' theo NFC code point)
    assert [item.term for item in kws] == ["y_tế", "bóng_đá", "âm_nhạc"]
    assert [item.rank for item in kws] == [1, 2, 3]

    # 2. Đếm chính xác số lượt fit: tối đa 1 lần cho mỗi (method, K, seed), tái dùng lượt chính nếu trùng,
    # và khi seed chính nằm ngoài stability_seeds thì KHÔNG đưa seed chính vào trung bình stability!
    records_21, _ = _build_benchmark_a_records()
    corpus_21 = _build_corpus(records_21)

    km_seen_seeds: list[tuple[int, int]] = []
    nmf_seen_seeds: list[tuple[int, int]] = []
    real_km = KMeans
    real_nmf = NMF

    def _spy_km(*args: Any, **kwargs: Any) -> KMeans:
        km_seen_seeds.append((int(kwargs["n_clusters"]), int(kwargs["random_state"])))
        return real_km(*args, **kwargs)

    def _spy_nmf(*args: Any, **kwargs: Any) -> NMF:
        nmf_seen_seeds.append(
            (int(kwargs["n_components"]), int(kwargs["random_state"]))
        )
        return real_nmf(*args, **kwargs)

    monkeypatch.setattr(topic_mod, "_get_sklearn_kmeans_class", lambda: _spy_km)
    monkeypatch.setattr(topic_mod, "_get_sklearn_nmf_class", lambda: _spy_nmf)

    # 2a. stability_seeds=[42, 42, 43] với seed chính=42 -> chỉ fit seed 42 và 43 (2 lượt/K/model, không lặp 42!)
    cfg_dup_seed = _load_cfg(
        tmp_repo,
        seed=42,
        topic_discovery={
            "tfidf_min_df": 1,
            "k_values": [2, 3],
            "stability_seeds": [42, 42, 43],
        },
    )
    topic_mod.run_topic_discovery(corpus_21, cfg_dup_seed, repo_root=tmp_repo)
    assert km_seen_seeds == [(2, 42), (2, 43), (3, 42), (3, 43)]
    assert nmf_seen_seeds == [(2, 42), (2, 43), (3, 42), (3, 43)]

    # 2b. seed chính=99 nằm ngoài stability_seeds=[42] (chỉ 1 seed stability) -> stability PHẢI là None!
    # (Chứng minh seed chính=99 không bị lén đưa vào danh sách stability_seeds để thành 2 seed!)
    km_seen_seeds.clear()
    nmf_seen_seeds.clear()
    cfg_outside = _load_cfg(
        tmp_repo,
        seed=99,
        topic_discovery={
            "tfidf_min_df": 1,
            "k_values": [3],
            "stability_seeds": [42],
        },
    )
    out_outside = topic_mod.run_topic_discovery(
        corpus_21, cfg_outside, repo_root=tmp_repo
    )
    assert km_seen_seeds == [(3, 99), (3, 42)]
    assert nmf_seen_seeds == [(3, 99), (3, 42)]
    assert out_outside.result.k_metrics[0].kmeans_stability_hungarian is None
    assert out_outside.result.k_metrics[0].nmf_stability_hungarian is None


# ==============================================================================
# T06 & T07 — CLI 7/7, dry-run, cô lập backend, 4 tổ hợp cờ export & JSON-only
# ==============================================================================


def test_t06_cli_integration_registry_7_of_7_combinations_and_isolation(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T06: registry đủ 7/7 đúng thứ tự, dry-run, chạy đơn lẻ/tổ hợp, không chạm audio hay transformers."""
    # 1. Kiểm tra import trực tiếp topic_discovery KHÔNG nạp sớm sklearn.*, transformers, mutagen hay pyvi;
    #    đồng thời --validate-config trên CLI KHÔNG nạp sớm sklearn.cluster, sklearn.decomposition, transformers, mutagen hay pyvi.
    probe_code = (
        "import sys; "
        "import vov_data_analysis.topic_discovery; "
        "td_heavy = {'sklearn.cluster', 'sklearn.decomposition', 'sklearn.feature_extraction', 'sklearn.metrics', 'transformers', 'mutagen', 'pyvi'}; "
        "td_loaded = td_heavy.intersection(sys.modules); "
        "assert not td_loaded, f'topic_discovery eagerly loaded: {td_loaded}'; "
        "from scripts import run_eda; "
        "rc = run_eda.main(['--validate-config']); "
        "assert rc == 0; "
        "cli_heavy = {'sklearn.cluster', 'sklearn.decomposition', 'sklearn.metrics', 'transformers', 'mutagen', 'pyvi'}; "
        "cli_loaded = cli_heavy.intersection(sys.modules); "
        "assert not cli_loaded, f'CLI validate-config eagerly loaded: {cli_loaded}'"
    )
    import subprocess

    proc = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=str(REAL_REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    reg = pipeline_mod._get_active_module_registry()
    assert tuple(reg.keys()) == pipeline_mod.ACTIVE_ANALYSIS_MODULES
    assert len(reg) == 7
    assert "category_audit" not in reg

    records_21, _ = _build_benchmark_a_records()
    publish_phase02_outputs(tmp_repo, records=records_21)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = tmp_repo / "configs" / "t06.local.yaml"
    local_cfg.write_text(
        "topic_discovery:\n  tfidf_min_df: 1\n  k_values: [2, 3, 18]\n",
        encoding="utf-8",
    )

    # Dry-run hiển thị đủ 7 runner theo thứ tự chuẩn, không chạy runner và không tạo output_dir
    topic_calls = 0
    real_run_topic = pipeline_mod.run_topic_discovery

    def _spy_topic(*args: Any, **kwargs: Any) -> Any:
        nonlocal topic_calls
        topic_calls += 1
        return real_run_topic(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "run_topic_discovery", _spy_topic)
    rc_dry = cli_eda.main(
        ["--config", str(base_cfg), "--local-config", str(local_cfg), "--dry-run"],
        repo_root=tmp_repo,
    )
    dry_out = capsys.readouterr().out
    assert rc_dry == 0
    assert topic_calls == 0
    expected_7_str = ", ".join(pipeline_mod.ACTIVE_ANALYSIS_MODULES)
    assert f"registered_runners=[{expected_7_str}]" in dry_out
    assert "excluded_scope=[category_audit]" in dry_out
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()

    # category_audit vẫn bị từ chối với mã 2 trước I/O
    rc_cat = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--modules",
            "category_audit",
            "--output-dir",
            "artifacts/reports/t06_cat",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_cat == 2

    # Chạy riêng topic_discovery: gọi nghiệp vụ đúng 1 lần, không chạm transformers hay mutagen
    real_import = builtins.__import__

    def _guard_unrelated_imports(name: str, *args: Any, **kwargs: Any) -> Any:
        if name in {"transformers", "mutagen", "pyvi"} or name.startswith(
            ("transformers.", "mutagen.", "pyvi.")
        ):
            raise AssertionError(f"Unrequested backend imported: {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _guard_unrelated_imports)
    rc_single = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            "artifacts/reports/t06_topic_only",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    monkeypatch.setattr(builtins, "__import__", real_import)
    assert rc_single == 0
    assert topic_calls == 1

    # Chạy kết hợp corpus_stats + asr_analysis + topic_discovery và chạy đủ 7 runner qua --modules
    rc_combo = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "corpus_stats",
            "asr_analysis",
            "topic_discovery",
            "--output-dir",
            "artifacts/reports/t06_combo",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_combo == 0

    rc_all7 = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            *pipeline_mod.ACTIVE_ANALYSIS_MODULES,
            "--output-dir",
            "artifacts/reports/t06_all7",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_all7 == 0
    sum_all7 = EdaSummaryReport.model_validate_json(
        (
            tmp_repo / "artifacts" / "reports" / "t06_all7" / "eda_summary.json"
        ).read_text(encoding="utf-8")
    )
    # Lượt --modules vẫn technical_status=partial, review_status=pending_human_review ngay cả khi có đủ 7 runner!
    assert sum_all7.technical_status == TechnicalStatus.PARTIAL
    assert sum_all7.review_status == ReviewStatus.PENDING_HUMAN_REVIEW
    assert sum_all7.category_audit is None
    by_mod = {r.module_name: r for r in sum_all7.module_executions}
    assert by_mod["category_audit"].status == ModuleRunState.SKIPPED
    assert by_mod["category_audit"].reason == "excluded_by_project_scope"
    assert by_mod["topic_discovery"].status == ModuleRunState.COMPLETED


@pytest.mark.parametrize(
    ("export_csv", "export_manual"),
    [(True, True), (True, False), (False, True), (False, False)],
)
def test_t07_export_flag_combinations_json_only_and_multi_module_preservation(
    tmp_repo: Path,
    export_csv: bool,
    export_manual: bool,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T07: 4 tổ hợp cờ CSV/manual, kiểm định JSON-only và RAM, không lộ từ thô khi tắt manual, giữ output module khác."""
    records_21, _ = _build_benchmark_a_records()
    publish_phase02_outputs(tmp_repo, records=records_21)

    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = (
        tmp_repo / "configs" / f"t07_{int(export_csv)}_{int(export_manual)}.local.yaml"
    )
    local_cfg.write_text(
        f"topic_discovery:\n  tfidf_min_df: 1\n  k_values: [2, 3]\n"
        f"reporting:\n  export_csv_tables: {str(export_csv).lower()}\n"
        f"  export_manual_review_bundles: {str(export_manual).lower()}\n",
        encoding="utf-8",
    )
    out_rel = f"artifacts/reports/t07_{int(export_csv)}_{int(export_manual)}"
    rc = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "corpus_stats",
            "topic_discovery",
            "--output-dir",
            out_rel,
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc == 0

    out_dir = tmp_repo / out_rel
    man = EdaOutputManifest.model_validate_json(
        (out_dir / MANIFEST_FILENAME).read_text(encoding="utf-8")
    )
    rel_paths = {item.relative_path for item in man.artifacts}
    assert "eda_summary.json" in rel_paths
    assert "run_metadata.json" in rel_paths

    if export_csv:
        assert "tables/topic_model_selection.csv" in rel_paths
        assert "tables/topic_top_keywords.csv" in rel_paths
        assert "tables/corpus_modality_matrix.csv" in rel_paths
    else:
        assert not (out_dir / "tables").exists()

    if export_manual:
        assert "manual_review/topic_representatives.csv" in rel_paths
        assert "manual_review/quality_anomaly_review.csv" in rel_paths
    else:
        assert not (out_dir / "manual_review").exists()
        # Khi tắt manual, tuyệt đối không xuất từ khóa tiếng Việt thô ở bất kỳ file nào!
        for file_p in out_dir.rglob("*"):
            if file_p.is_file():
                txt = file_p.read_text(encoding="utf-8")
                for kw_probe in ("bóng", "giáo", "bệnh", "trường"):
                    assert kw_probe not in txt

    # Kiểm tra JSON-only trực tiếp với tables={} và table_schemas={}: summary sai vẫn bị bắt!
    if not export_csv and not export_manual:
        cfg_obj = load_analysis_config(
            base_cfg,
            local_config_path=local_cfg,
            cli_overrides={"paths": {"output_dir": "artifacts/reports/t07_json_bad"}},
            repo_root=tmp_repo,
        )
        corpus_mem = _build_corpus(records_21)
        out_mem = topic_mod.run_topic_discovery(corpus_mem, cfg_obj, repo_root=tmp_repo)
        j_sum, j_meta, _, _, _ = _make_publish_bundle(corpus_mem, cfg_obj, out_mem)
        assert j_sum.topic_discovery is not None
        # Sửa k_values_skipped làm thiếu K=3 khỏi hợp cấu hình -> bị chặn ngay ở JSON-only!
        bad_sum = j_sum.model_copy(
            update={
                "topic_discovery": j_sum.topic_discovery.model_copy(
                    update={
                        "k_values_evaluated": [2],
                        "k_values_skipped": [],
                        "k_metrics": [j_sum.topic_discovery.k_metrics[0]],
                    }
                )
            }
        )
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                bad_sum,
                j_meta,
                {},
                {},
                "artifacts/reports/t07_json_bad",
                repo_root=tmp_repo,
            )


# ==============================================================================
# T08 — Chống lộ PII, CSV injection, ký tự điều khiển, repr & đối chiếu từ khóa 2 bảng
# ==============================================================================


def test_t08_pii_csv_injection_control_chars_leak_prevention_and_keyword_join(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T08: tên riêng giả, sentinel, dấu phẩy/nháy/BOM/xuống dòng/=+-@/control, repr an toàn & join 2 bảng."""
    pii_tokens = ("=SUM(9,9)", "+CMD()", "-LEAK", "@ADMIN")
    records: list[ProcessedRecord] = []
    idx = 1
    for b_idx, body in enumerate(BENCHMARK_A_BODIES):
        for t_idx in range(4):
            op = pii_tokens[t_idx]
            noisy_text = (
                f'\ufeff{op}\x07 "Nguyễn Văn Giả {idx}", địa chỉ nội bộ,\r\n'
                f"{body} chuyên mục đặc biệt {t_idx}\tSENTINEL_PII_MARKER_{b_idx}"
            )
            records.append(
                _make_record(
                    idx,
                    orig_text=noisy_text,
                    edited_text=noisy_text,
                    title=f"SECRET_TITLE_MARKER_{idx}",
                )
            )
            idx += 1

    publish_phase02_outputs(tmp_repo, records=records)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = tmp_repo / "configs" / "t08.local.yaml"
    local_cfg.write_text(
        "topic_discovery:\n  tfidf_min_df: 1\n  k_values: [2, 3]\n"
        "sampling:\n  max_manual_review_excerpt_chars: 90\n",
        encoding="utf-8",
    )

    cfg_obj = load_analysis_config(
        base_cfg,
        local_config_path=local_cfg,
        cli_overrides={"paths": {"output_dir": "artifacts/reports/t08_run"}},
        repo_root=tmp_repo,
    )
    corpus_obj = _build_corpus(records)
    sel_obj = topic_mod.select_cluster_representatives(corpus_obj)
    out_obj = topic_mod.run_topic_discovery(corpus_obj, cfg_obj, repo_root=tmp_repo)

    # repr() / str() không lộ transcript, tên riêng, record_id, local_key
    for text_repr in (
        repr(sel_obj),
        str(sel_obj),
        repr(out_obj),
        str(out_obj),
    ):
        assert "SENTINEL_PII_MARKER" not in text_repr
        assert "Nguyễn Văn Giả" not in text_repr
        assert records[0].record_id not in text_repr
        assert records[0].local_key not in text_repr

    rc = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            "artifacts/reports/t08_run",
        ],
        repo_root=tmp_repo,
    )
    cap = capsys.readouterr()
    assert rc == 0
    assert "SENTINEL_PII_MARKER" not in (cap.out + cap.err)
    assert "SECRET_TITLE_MARKER" not in (cap.out + cap.err)

    out_dir = tmp_repo / "artifacts" / "reports" / "t08_run"
    for public_rel in (
        "eda_summary.json",
        "run_metadata.json",
        "eda_manifest.json",
        "tables/topic_model_selection.csv",
        "tables/topic_top_keywords.csv",
    ):
        pub_txt = (out_dir / public_rel).read_text(encoding="utf-8")
        assert "SENTINEL_PII_MARKER" not in pub_txt.upper()
        assert "SECRET_TITLE_MARKER" not in pub_txt.upper()
        assert "Nguyễn" not in pub_txt
        assert records[0].record_id not in pub_txt
        assert records[0].local_key not in pub_txt

    # Đọc lại manual_review/topic_representatives.csv bằng csv.DictReader chuẩn
    manual_path = out_dir / "manual_review" / "topic_representatives.csv"
    with manual_path.open("r", encoding="utf-8", newline="") as fh:
        parsed_rows = list(csv.DictReader(fh))
    assert parsed_rows
    for row in parsed_rows:
        assert records[0].record_id not in json.dumps(row, ensure_ascii=False)
        if row["row_kind"] == "representative":
            ex = row["excerpt"]
            assert 1 <= len(ex) <= 90
            assert not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in ex)
            assert ex[0] not in ("=", "+", "-", "@")
            assert ex.startswith("'")
            assert row["keyword"] == ""
            assert row["term_no"] == ""
        else:
            assert row["row_kind"] == "keyword"
            assert row["excerpt"] == ""
            assert row["row_no"] == ""
            assert row["sample_rank"] == ""

    # Đối chiếu khớp 1-1 từ khóa giữa tables/topic_top_keywords.csv và manual_review (row_kind=keyword)
    pub_kw_df = pd.read_csv(out_dir / "tables" / "topic_top_keywords.csv")
    man_df = pd.read_csv(manual_path)
    man_kw_df = man_df[man_df["row_kind"] == "keyword"].reset_index(drop=True)
    assert len(pub_kw_df) == len(man_kw_df)
    assert pub_kw_df["model"].tolist() == man_kw_df["model"].tolist()
    assert pub_kw_df["k"].astype(int).tolist() == man_kw_df["k"].astype(int).tolist()
    assert (
        pub_kw_df["topic_no"].astype(int).tolist()
        == man_kw_df["topic_no"].astype(int).tolist()
    )
    assert (
        pub_kw_df["rank"].astype(int).tolist()
        == man_kw_df["keyword_rank"].astype(int).tolist()
    )
    assert (
        pub_kw_df["term_no"].astype(int).tolist()
        == man_kw_df["term_no"].astype(int).tolist()
    )
    np.testing.assert_allclose(
        pub_kw_df["weight"].to_numpy(dtype=float),
        man_kw_df["weight"].to_numpy(dtype=float),
        rtol=1e-9,
        atol=1e-12,
    )


# ==============================================================================
# T09 — Đột biến đơn trường trên summary, metric, size, rank, score, term_no, sample, excerpt, fp
# ==============================================================================


def test_t09_negative_single_field_tampering_matrix_across_layers(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T09: sửa từng trường riêng lẻ qua publish_partial_outputs trực tiếp & pipeline, bắt đúng lỗi + rollback."""
    records_21, _ = _build_benchmark_a_records()
    corpus = _build_corpus(records_21)
    cfg = _load_cfg(
        tmp_repo,
        topic_discovery={"tfidf_min_df": 1, "k_values": [2, 3, 18]},
    )
    out = topic_mod.run_topic_discovery(corpus, cfg, repo_root=tmp_repo)
    base_sum, base_meta, base_tables, base_manual, base_schemas = _make_publish_bundle(
        corpus, cfg, out
    )

    control_rel = "artifacts/reports/t09_control"
    control_dir = tmp_repo / control_rel
    publish_partial_outputs(
        base_sum,
        base_meta,
        base_tables,
        base_manual,
        control_rel,
        repo_root=tmp_repo,
        table_schemas=base_schemas,
    )
    control_snap = _snapshot_tree(control_dir)

    def _assert_rejected(
        tag: str,
        *,
        s: EdaSummaryReport = base_sum,
        m: RunMetadata = base_meta,
        t: dict[str, pd.DataFrame] | None = None,
        mr: dict[str, pd.DataFrame] | None = None,
        sc: dict[str, PublicTableSchema] | None = None,
        expected_codes: set[str] | None = None,
    ) -> None:
        tbls = {k: v.copy() for k, v in base_tables.items()} if t is None else t
        mans = {k: v.copy() for k, v in base_manual.items()} if mr is None else mr
        schs = dict(base_schemas) if sc is None else sc

        fresh_rel = f"artifacts/reports/t09_fail_{tag}"
        with pytest.raises(ReportExportError) as exc_fresh:
            publish_partial_outputs(
                s,
                m,
                tbls,
                mans,
                fresh_rel,
                repo_root=tmp_repo,
                table_schemas=schs,
            )
        if expected_codes is not None:
            assert exc_fresh.value.error_code in expected_codes, (
                f"{tag}: unexpected code {exc_fresh.value.error_code}"
            )
        assert not (tmp_repo / fresh_rel / MANIFEST_FILENAME).exists()

        with pytest.raises(ReportExportError) as exc_ov:
            publish_partial_outputs(
                s,
                m,
                tbls,
                mans,
                control_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
                table_schemas=schs,
            )
        if expected_codes is not None:
            assert exc_ov.value.error_code in expected_codes
        assert _snapshot_tree(control_dir) == control_snap

    assert base_sum.topic_discovery is not None
    td = base_sum.topic_discovery

    # 1. Summary: thiếu khóa lý do loại (exclusion_reasons rỗng khi clusters_excluded == 0 trên corpus 18)
    s_missing_reasons = base_sum.model_copy(
        update={
            "topic_discovery": td.model_copy(
                update={
                    "total_clusters_input": 18,
                    "clusters_used": 18,
                    "clusters_excluded": 0,
                    "exclusion_reasons": {},
                }
            )
        }
    )
    _assert_rejected(
        "missing_reason_keys",
        s=s_missing_reasons,
        expected_codes={"public_table_schema_violation", "invalid_report_contract"},
    )

    # 2. Summary: K trùng / thiếu / thừa / lệch k_metrics
    _assert_rejected(
        "k_missing_from_union",
        s=base_sum.model_copy(
            update={"topic_discovery": td.model_copy(update={"k_values_skipped": []})}
        ),
        expected_codes={"public_table_schema_violation"},
    )
    _assert_rejected(
        "k_metrics_missing_entry",
        s=base_sum.model_copy(
            update={
                "topic_discovery": td.model_copy(
                    update={"k_metrics": [td.k_metrics[0]]}
                )
            }
        ),
        expected_codes={"public_table_schema_violation"},
    )

    # 3. Metric trong CSV lệch JSON
    t_bad_metric = copy.deepcopy(base_tables)
    t_bad_metric["topic_model_selection.csv"].loc[0, "metric_value"] = 0.123456
    _assert_rejected(
        "csv_metric_disagrees_json",
        t=t_bad_metric,
        expected_codes={"public_table_schema_violation"},
    )

    # 4. Distribution size sai tổng (sum(topic_size) + unassigned != n_fit)
    t_bad_size = copy.deepcopy(base_tables)
    t_bad_size["topic_model_selection.csv"].loc[0, "topic_size"] = 99
    _assert_rejected(
        "topic_size_wrong_sum",
        t=t_bad_size,
        expected_codes={"public_table_schema_violation"},
    )

    # 5. Keyword sai thứ hạng (rank nhảy cóc) và trọng số <= 0 hoặc ngược thứ tự
    t_bad_rank = copy.deepcopy(base_tables)
    t_bad_rank["topic_top_keywords.csv"].loc[0, "rank"] = 2
    _assert_rejected(
        "kw_bad_rank",
        t=t_bad_rank,
        expected_codes={"public_table_schema_violation"},
    )

    t_zero_weight = copy.deepcopy(base_tables)
    t_zero_weight["topic_top_keywords.csv"].loc[0, "weight"] = 0.0
    _assert_rejected(
        "kw_zero_weight",
        t=t_zero_weight,
        expected_codes={"public_table_schema_violation"},
    )

    # 6. Mã từ (term_no) không đối chiếu được giữa bảng công khai và manual_review
    t_bad_term = copy.deepcopy(base_tables)
    t_bad_term["topic_top_keywords.csv"].loc[0, "term_no"] = 9999
    _assert_rejected(
        "term_no_mismatch",
        t=t_bad_term,
        expected_codes={"public_table_schema_violation"},
    )

    # 7. Sample representative: trùng row_no giữa 2 topic của cùng (model, K) hoặc sai thứ tự khoảng cách
    mr_dup_sample = copy.deepcopy(base_manual)
    rep_df = mr_dup_sample["topic_representatives"]
    km2_t1 = rep_df.index[
        (rep_df["row_kind"] == "representative")
        & (rep_df["model"] == "kmeans")
        & (rep_df["k"] == 2)
        & (rep_df["topic_no"] == 1)
    ]
    km2_t2 = rep_df.index[
        (rep_df["row_kind"] == "representative")
        & (rep_df["model"] == "kmeans")
        & (rep_df["k"] == 2)
        & (rep_df["topic_no"] == 2)
    ]
    rep_df.loc[km2_t2[0], "row_no"] = rep_df.loc[km2_t1[0], "row_no"]
    _assert_rejected(
        "duplicate_sample_across_topics",
        mr=mr_dup_sample,
        expected_codes={"public_table_schema_violation"},
    )

    mr_bad_score_order = copy.deepcopy(base_manual)
    rep_s = mr_bad_score_order["topic_representatives"]
    rep_s.loc[km2_t1[0], "distance_or_score"] = 9.9
    rep_s.loc[km2_t1[1], "distance_or_score"] = 0.1
    _assert_rejected(
        "bad_distance_order",
        mr=mr_bad_score_order,
        expected_codes={"public_table_schema_violation"},
    )

    # 8. row_no vượt miền [1, N] và excerpt chứa công thức chưa trung hòa
    mr_bad_rowno = copy.deepcopy(base_manual)
    mr_bad_rowno["topic_representatives"].loc[km2_t1[0], "row_no"] = 999
    _assert_rejected(
        "row_no_out_of_bounds",
        mr=mr_bad_rowno,
        expected_codes={"public_table_schema_violation"},
    )

    mr_bad_excerpt = copy.deepcopy(base_manual)
    mr_bad_excerpt["topic_representatives"].loc[km2_t1[0], "excerpt"] = "=CMD()"
    _assert_rejected(
        "unneutralized_formula_excerpt",
        mr=mr_bad_excerpt,
        expected_codes={"public_table_schema_violation"},
    )

    # 9. Thiếu resource_fingerprints bắt buộc của topic_discovery
    bad_execs = [
        rec.model_copy(update={"resource_fingerprints": {}})
        if rec.module_name == "topic_discovery"
        else rec
        for rec in base_sum.module_executions
    ]
    _assert_rejected(
        "missing_topic_fingerprints",
        s=base_sum.model_copy(update={"module_executions": bad_execs}),
        m=base_meta.model_copy(update={"module_executions": bad_execs}),
        expected_codes={"public_table_schema_violation", "invalid_report_contract"},
    )

    # 10. Sai tên bảng / nhầm bucket / nới cột schema
    _assert_rejected(
        "missing_top_keywords_table",
        t={
            "topic_model_selection.csv": base_tables["topic_model_selection.csv"].copy()
        },
        sc={"topic_model_selection.csv": base_schemas["topic_model_selection.csv"]},
        expected_codes={"public_table_schema_violation"},
    )
    _assert_rejected(
        "manual_table_in_public_bucket",
        t={
            **copy.deepcopy(base_tables),
            "topic_representatives.csv": base_manual["topic_representatives"].copy(),
        },
        sc=base_schemas,
        expected_codes={
            "unsafe_public_table_column",
            "unsafe_public_table_value",
            "public_table_schema_violation",
        },
    )
    t_bad_col = copy.deepcopy(base_tables)
    t_bad_col["topic_top_keywords.csv"] = t_bad_col["topic_top_keywords.csv"].rename(
        columns={"term_no": "tampered_col"}
    )
    _assert_rejected(
        "tampered_column_name",
        t=t_bad_col,
        sc=None,
        expected_codes={"public_table_schema_violation"},
    )

    # 11. Tầng pipeline đối chiếu corpus thật: tráo excerpt của đại diện sang nội dung giả -> bị pipeline chặn!
    publish_phase02_outputs(tmp_repo, records=records_21)
    cfg_yaml = tmp_repo / "configs" / "t09_pipe.local.yaml"
    cfg_yaml.write_text(
        "topic_discovery:\n  tfidf_min_df: 1\n  k_values: [2, 3, 18]\n",
        encoding="utf-8",
    )
    real_td_fn = pipeline_mod.run_topic_discovery

    def _tampered_excerpt_runner(*args: Any, **kwargs: Any) -> Any:
        real_out = real_td_fn(*args, **kwargs)
        bad_mr = real_out.manual_review_tables["topic_representatives"].copy()
        rep_mask = bad_mr["row_kind"] == "representative"
        first_rep_idx = bad_mr.index[rep_mask][0]
        bad_mr.loc[first_rep_idx, "excerpt"] = (
            "Trích đoạn giả mạo không khớp bản ghi nguồn."
        )
        return topic_mod.TopicDiscoveryOutput(
            result=real_out.result,
            model_selection_df=real_out.model_selection_df,
            top_keywords_df=real_out.top_keywords_df,
            manual_review_tables={"topic_representatives": bad_mr},
            resource_fingerprints=real_out.resource_fingerprints,
            warnings=real_out.warnings,
        )

    monkeypatch.setattr(pipeline_mod, "run_topic_discovery", _tampered_excerpt_runner)
    rc_pipe_bad = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--local-config",
            str(cfg_yaml),
            "--modules",
            "topic_discovery",
            "--output-dir",
            control_rel,
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    err_pipe = capsys.readouterr().err
    assert rc_pipe_bad == 1
    assert "topic_corpus_verification_failed" in err_pipe
    assert _snapshot_tree(control_dir) == control_snap


# ==============================================================================
# T10 — CLI E2E, SHA-256 6 artifacts, JSON Schema, overwrite guard & rollback nguyên byte
# ==============================================================================


def test_t10_e2e_cli_manifest_sha256_overwrite_guards_and_rollback(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T10: CLI E2E kiểm chứng SHA-256 6 file, cấm đích sai, chặn overwrite không cờ, rollback nguyên byte."""
    records_21, _ = _build_benchmark_a_records()
    publish_phase02_outputs(tmp_repo, records=records_21)

    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = tmp_repo / "configs" / "t10.local.yaml"
    local_cfg.write_text(
        "topic_discovery:\n  tfidf_min_df: 1\n  k_values: [2, 3, 4, 18, 19]\n",
        encoding="utf-8",
    )

    out_rel = "artifacts/reports/eda_gate4_synthetic"
    rc = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            out_rel,
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc == 0

    out_dir = tmp_repo / out_rel
    expected_6_files = {
        "tables/topic_model_selection.csv",
        "tables/topic_top_keywords.csv",
        "manual_review/topic_representatives.csv",
        "eda_summary.json",
        "run_metadata.json",
        "eda_manifest.json",
    }
    actual_files = {
        p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file()
    }
    assert actual_files == expected_6_files

    summary_raw = (out_dir / "eda_summary.json").read_text(encoding="utf-8")
    schema_dict = json.loads(
        (REAL_REPO_ROOT / "schemas" / "eda_report.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema_dict).validate(json.loads(summary_raw))

    manifest = EdaOutputManifest.model_validate_json(
        (out_dir / MANIFEST_FILENAME).read_text(encoding="utf-8")
    )
    by_rel = {item.relative_path: item for item in manifest.artifacts}
    assert set(by_rel) == expected_6_files - {MANIFEST_FILENAME}
    for rel_p, item in by_rel.items():
        raw_b = (out_dir / rel_p).read_bytes()
        assert len(raw_b) == item.bytes
        assert hashlib.sha256(raw_b).hexdigest() == item.sha256
    assert (
        by_rel["manual_review/topic_representatives.csv"].sensitivity
        == "local_only_sensitive"
    )
    assert by_rel["tables/topic_model_selection.csv"].sensitivity == "public_aggregate"
    assert by_rel["tables/topic_top_keywords.csv"].sensitivity == "public_aggregate"

    snap_accepted = _snapshot_tree(out_dir)

    # 1. Đích cấm: eda_v1 và thoát ngoài artifacts/reports -> mã 2 trước khi chạm dữ liệu
    for bad_out in ("artifacts/reports/eda_v1", "data/processed/bad", "../escape"):
        rc_bad = cli_eda.main(
            [
                "--config",
                str(base_cfg),
                "--local-config",
                str(local_cfg),
                "--modules",
                "topic_discovery",
                "--output-dir",
                bad_out,
            ],
            repo_root=tmp_repo,
        )
        capsys.readouterr()
        assert rc_bad == 2

    # 2. Overwrite không cờ --force-overwrite -> mã 1 (output_already_accepted), bảo toàn nguyên byte
    rc_no_ov = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            out_rel,
        ],
        repo_root=tmp_repo,
    )
    err_no_ov = capsys.readouterr().err
    assert rc_no_ov == 1
    assert "output_already_accepted" in err_no_ov
    assert _snapshot_tree(out_dir) == snap_accepted

    # 3. Mô phỏng lỗi hệ thống giữa bước chuyển đích cũ sang backup và đặt staging vào đích -> rollback từng byte!
    real_move_dir = report_mod._move_dir
    move_count = 0

    def _fail_second_move(src: Path, dst: Path) -> None:
        nonlocal move_count
        move_count += 1
        if move_count == 2:
            raise OSError("simulated handoff failure after backup move")
        real_move_dir(src, dst)

    monkeypatch.setattr(report_mod, "_move_dir", _fail_second_move)
    rc_handoff_fail = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            out_rel,
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    monkeypatch.setattr(report_mod, "_move_dir", real_move_dir)
    assert rc_handoff_fail == 1
    assert _snapshot_tree(out_dir) == snap_accepted
    assert list((tmp_repo / "artifacts" / "reports").glob(".*")) == []


# ==============================================================================
# Revision 01 — Regression Tests (TDD Red -> Green) cho các mục P1 và P2
# ==============================================================================


def _normalize_whitespace_nfc_for_test(text: str) -> str:
    nfc = unicodedata.normalize("NFC", text)
    chars: list[str] = []
    for ch in nfc:
        if ch in ("\n", "\r", "\t"):
            chars.append(" ")
            continue
        if unicodedata.category(ch) in ("Cc", "Cf"):
            continue
        chars.append(ch)
    return " ".join("".join(chars).split())


def _strip_excerpt_wrappers(excerpt: str) -> str:
    return excerpt.removeprefix("'").removesuffix("...")


def test_rev01_p1_excerpt_truncation_and_keyword_grammar_guards(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev01 P1 (§2): 0/81 dòng bộ A lộ toàn văn, test biên excerpt & chặn keyword sai cú pháp/công thức."""
    # 1. Kiểm thử hàm build_topic_representative_excerpt ở đủ các ca biên
    cap = 60
    below_cap = "bóng đá sân cỏ cầu thủ huấn luyện viên thi đấu hôm nay"
    equal_cap = (
        "a" * 10 + " " + "b" * 10 + " " + "c" * 10 + " " + "d" * 10 + " " + "e" * 16
    )
    assert len(equal_cap) == cap
    above_cap = ("giáo dục trường lớp học sinh giảng dạy " * 5).strip()
    ws_collapses_below_cap = (
        "y   tế\t\tbệnh\n\nviện   bác   sĩ   khám   bệnh   hôm   nay" + (" " * 40)
    )
    assert len(ws_collapses_below_cap) > cap
    assert len(_normalize_whitespace_nfc_for_test(ws_collapses_below_cap)) < cap
    single_word = "trường_học_một_từ_liền_mạch_không_có_khoảng_trắng_để_kiểm_thử"
    nfc_text = "bóng đá sân cỏ cầu thủ huấn luyện viên ghi bàn giải vô địch"
    nfd_text = unicodedata.normalize("NFD", nfc_text)

    for raw_sample in (
        below_cap,
        equal_cap,
        above_cap,
        ws_collapses_below_cap,
        single_word,
        nfc_text,
        nfd_text,
    ):
        norm_full = _normalize_whitespace_nfc_for_test(raw_sample)
        exc = topic_mod.build_topic_representative_excerpt(
            raw_sample, max_manual_review_excerpt_chars=cap
        )
        assert 1 <= len(exc) <= cap
        assert unicodedata.normalize("NFC", exc) == exc
        assert not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in exc)
        assert exc.endswith("...")
        stripped_body = _strip_excerpt_wrappers(exc)
        assert stripped_body != norm_full
        assert len(stripped_body) <= (len(norm_full) * 3) // 4
        assert norm_full.startswith(stripped_body)

    assert topic_mod.build_topic_representative_excerpt(
        nfc_text, max_manual_review_excerpt_chars=cap
    ) == topic_mod.build_topic_representative_excerpt(
        nfd_text, max_manual_review_excerpt_chars=cap
    )

    # Tiền tố công thức =, +, -, @, BOM và xuống dòng: trần vẫn tính cả ' và ..., không lộ toàn văn
    for prefix in ("=", "+", "-", "@"):
        noisy = f"\ufeff{prefix}SUM(1,2)\r\n\x07bản tin kiểm thử bảo mật nội dung ngắn"
        norm_noisy = _normalize_whitespace_nfc_for_test(noisy)
        exc_noisy = topic_mod.build_topic_representative_excerpt(
            noisy, max_manual_review_excerpt_chars=cap
        )
        assert 1 <= len(exc_noisy) <= cap
        assert exc_noisy.startswith("'")
        assert exc_noisy[0] not in ("=", "+", "-", "@")
        assert exc_noisy.endswith("...")
        assert not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in exc_noisy)
        recovered = _strip_excerpt_wrappers(exc_noisy)
        assert recovered != norm_noisy
        assert len(recovered) <= (len(norm_noisy) * 3) // 4

    # Văn bản quá ngắn không thể trích an toàn -> chỉ báo cố định không chứa nội dung
    for tiny in ("a", "ab", "abc", "\ufeff\t x \n"):
        tiny_norm = _normalize_whitespace_nfc_for_test(tiny)
        exc_tiny = topic_mod.build_topic_representative_excerpt(
            tiny, max_manual_review_excerpt_chars=cap
        )
        assert 1 <= len(exc_tiny) <= cap
        assert not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in exc_tiny)
        assert exc_tiny[0] not in ("=", "+", "-", "@")
        assert tiny_norm not in exc_tiny
        assert _strip_excerpt_wrappers(exc_tiny) != tiny_norm

    # Trần cứng 400 dù max_manual_review_excerpt_chars cấu hình 1000
    very_long = "bản tin phát thanh tổng hợp văn hóa giáo dục thể thao " * 20
    exc_cap400 = topic_mod.build_topic_representative_excerpt(
        very_long, max_manual_review_excerpt_chars=1000
    )
    assert len(exc_cap400) <= 400
    assert exc_cap400.endswith("...")

    # 2. Tái hiện luồng bình thường trên Benchmark A (min_df=1, K=[2,3,4,18,19], cap mặc định 400):
    # Kỳ vọng 0/81 dòng representative chứa toàn văn (kể cả khi bỏ ' và ...)
    records_21, _ = _build_benchmark_a_records()
    publish_phase02_outputs(tmp_repo, records=records_21)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = tmp_repo / "configs" / "rev01_p1_a.local.yaml"
    local_cfg.write_text(
        "topic_discovery:\n  tfidf_min_df: 1\n  k_values: [2, 3, 4, 18, 19]\n",
        encoding="utf-8",
    )
    out_rel = "artifacts/reports/rev01_p1_a_normal"
    rc = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            out_rel,
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc == 0

    sorted_recs = sorted(records_21, key=lambda r: r.record_id)
    man_csv = tmp_repo / out_rel / "manual_review" / "topic_representatives.csv"
    with man_csv.open("r", encoding="utf-8", newline="") as fh:
        parsed_rows = list(csv.DictReader(fh))
    rep_rows = [r for r in parsed_rows if r["row_kind"] == "representative"]
    assert len(rep_rows) == 81

    full_match_count = 0
    for r in rep_rows:
        rec_obj = sorted_recs[int(r["row_no"]) - 1]
        src_txt = (
            rec_obj.edited_text if r["variant"] == "edited" else rec_obj.original_text
        )
        assert src_txt is not None
        norm_src = _normalize_whitespace_nfc_for_test(src_txt)
        ex_val = r["excerpt"]
        assert 1 <= len(ex_val) <= 400
        if ex_val == norm_src or _strip_excerpt_wrappers(ex_val) == norm_src:
            full_match_count += 1
    assert full_match_count == 0

    # 3. Tái hiện tiêm lỗi keyword "=1+1" tại _format_representatives_dataframe (qua CLI)
    # và gọi trực tiếp publish_partial_outputs (cả bản đầy đủ lẫn manual-only) -> PHẢI bị chặn!
    real_fmt_rep = topic_mod._format_representatives_dataframe

    def _inject_formula_keyword(rows: Sequence[Any]) -> pd.DataFrame:
        df = real_fmt_rep(rows)
        kw_mask = df["row_kind"] == "keyword"
        min_tno = int(df.loc[kw_mask, "term_no"].min())
        df.loc[kw_mask & (df["term_no"] == min_tno), "keyword"] = "=1+1"
        return df

    monkeypatch.setattr(
        topic_mod, "_format_representatives_dataframe", _inject_formula_keyword
    )
    out_formula_rel = "artifacts/reports/rev01_p1_formula_kw_cli"
    rc_formula = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            out_formula_rel,
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    monkeypatch.setattr(topic_mod, "_format_representatives_dataframe", real_fmt_rep)
    assert rc_formula == 1
    assert not (tmp_repo / out_formula_rel / MANIFEST_FILENAME).exists()

    # Kiểm tra trực tiếp publish_partial_outputs (cả full và manual-only) cho các keyword sai ngữ pháp
    corpus_21 = _build_corpus(records_21)
    cfg_full = _load_cfg(
        tmp_repo,
        topic_discovery={"tfidf_min_df": 1, "k_values": [2, 3, 18]},
    )
    out_clean = topic_mod.run_topic_discovery(corpus_21, cfg_full, repo_root=tmp_repo)
    b_sum, b_meta, b_tbls, b_man, b_schs = _make_publish_bundle(
        corpus_21, cfg_full, out_clean
    )
    cfg_man_only = _load_cfg(
        tmp_repo,
        topic_discovery={"tfidf_min_df": 1, "k_values": [2, 3, 18]},
        reporting={"export_csv_tables": False, "export_manual_review_bundles": True},
    )
    out_man_only = topic_mod.run_topic_discovery(
        corpus_21, cfg_man_only, repo_root=tmp_repo
    )
    mo_sum, mo_meta, _, mo_man, _ = _make_publish_bundle(
        corpus_21, cfg_man_only, out_man_only
    )

    bad_kw_candidates = (
        "=1+1",  # Tiền tố công thức & ký tự ngoài \w
        "+cmd",
        "-flag",
        "@ref",
        "z_một z_hai z_ba",  # Vượt ngram_range=(1, 2), vẫn giữ đúng thứ tự NFC
        "z_bóng  z_đá",  # Khoảng trắng kép, vẫn giữ đúng thứ tự NFC
        "z",  # Ngắn hơn \w\w+, vẫn giữ đúng thứ tự NFC
        "Bóng Đá",  # Chữ hoa không khớp bộ chuẩn hóa lowercase
    )
    for bad_idx, bad_kw in enumerate(bad_kw_candidates):
        tampered_full_man = copy.deepcopy(b_man)
        df_f = tampered_full_man["topic_representatives"]
        kw_m = df_f["row_kind"] == "keyword"
        min_t = int(df_f.loc[kw_m, "term_no"].min())
        # Chọn term_no sao cho không vi phạm thứ tự từ điển trước khi tới kiểm tra cú pháp
        target_t = (
            min_t
            if bad_kw < str(df_f.loc[kw_m, "keyword"].min())
            else int(df_f.loc[kw_m, "term_no"].max())
        )
        df_f.loc[kw_m & (df_f["term_no"] == target_t), "keyword"] = bad_kw
        with pytest.raises(ReportExportError) as exc_pub_kw:
            publish_partial_outputs(
                b_sum,
                b_meta,
                b_tbls,
                tampered_full_man,
                f"artifacts/reports/rev01_bad_kw_full_{bad_idx}",
                repo_root=tmp_repo,
                table_schemas=b_schs,
            )
        assert exc_pub_kw.value.error_code == "public_table_schema_violation"

        tampered_mo_man = copy.deepcopy(mo_man)
        df_mo = tampered_mo_man["topic_representatives"]
        kw_mo = df_mo["row_kind"] == "keyword"
        df_mo.loc[kw_mo & (df_mo["term_no"] == target_t), "keyword"] = bad_kw
        with pytest.raises(ReportExportError) as exc_mo_kw:
            publish_partial_outputs(
                mo_sum,
                mo_meta,
                {},
                tampered_mo_man,
                f"artifacts/reports/rev01_bad_kw_mo_{bad_idx}",
                repo_root=tmp_repo,
                table_schemas={},
            )
        assert exc_mo_kw.value.error_code == "public_table_schema_violation"

    # Kiểm tra dương: từ ghép PyVi có dấu gạch dưới và chữ số hợp lệ vẫn được publisher chấp nhận
    fake_pyvi = types.ModuleType("pyvi")
    fake_pyvi.__version__ = "0.1.1-rev01"  # type: ignore[attr-defined]

    class _FakeViTok:
        @staticmethod
        def tokenize(text: str) -> str:
            return (
                text.replace("bóng đá", "bóng_đá")
                .replace("giáo dục", "giáo_dục")
                .replace("y tế", "y_tế")
            )

    fake_pyvi.ViTokenizer = _FakeViTok  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pyvi", fake_pyvi)
    pyvi_recs = [
        _make_record(
            i,
            orig_text=(
                f"bóng đá năm 2026 sân cỏ cầu thủ trận đấu số {i} giải vô địch mùa thu"
                if i <= 3
                else f"giáo dục năm 2027 trường lớp học sinh lớp {i} kỳ thi học kỳ"
            ),
            edited_text=(
                f"bóng đá năm 2026 sân cỏ cầu thủ trận đấu số {i} giải vô địch mùa thu"
                if i <= 3
                else f"giáo dục năm 2027 trường lớp học sinh lớp {i} kỳ thi học kỳ"
            ),
        )
        for i in range(1, 7)
    ]
    pyvi_corpus = _build_corpus(pyvi_recs)
    pyvi_cfg = _load_cfg(
        tmp_repo,
        topic_discovery={
            "use_vietnamese_word_segmentation": True,
            "tfidf_min_df": 1,
            "tfidf_max_df": 1.0,
            "k_values": [2],
        },
    )
    pyvi_out = topic_mod.run_topic_discovery(pyvi_corpus, pyvi_cfg, repo_root=tmp_repo)
    p_sum, p_meta, p_tbls, p_man, p_schs = _make_publish_bundle(
        pyvi_corpus, pyvi_cfg, pyvi_out
    )
    man_pyvi_kws = set(
        p_man["topic_representatives"]
        .query("row_kind == 'keyword'")["keyword"]
        .tolist()
    )
    assert "bóng_đá" in man_pyvi_kws or "giáo_dục" in man_pyvi_kws
    assert "2026" in man_pyvi_kws
    publish_partial_outputs(
        p_sum,
        p_meta,
        p_tbls,
        p_man,
        "artifacts/reports/rev01_pyvi_valid_kw",
        repo_root=tmp_repo,
        table_schemas=p_schs,
    )


def test_rev01_p1_fit_verification_catches_swapped_topics_and_tampered_outputs(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev01 P1 (§3): đối chiếu DataFrame cuối với nghiệm đã fit không fit lại — chặn tráo topic/quota/score/keyword."""
    records_21, _ = _build_benchmark_a_records()
    publish_phase02_outputs(tmp_repo, records=records_21)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = tmp_repo / "configs" / "rev01_p1_s3.local.yaml"
    local_cfg.write_text(
        "topic_discovery:\n  tfidf_min_df: 1\n  k_values: [2, 3, 4, 18, 19]\n",
        encoding="utf-8",
    )

    # Tạo đích kiểm soát hợp lệ trước để kiểm tra rollback byte-for-byte
    ctrl_rel = "artifacts/reports/rev01_s3_ctrl"
    ctrl_dir = tmp_repo / ctrl_rel
    rc_ok = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            ctrl_rel,
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_ok == 0
    ctrl_snap = _snapshot_tree(ctrl_dir)

    # Đếm số lần fit trên lượt sạch để đảm bảo không bao giờ fit lại để kiểm định!
    real_fit_km = topic_mod._fit_kmeans_once
    real_fit_nmf = topic_mod._fit_nmf_once
    fit_counts = {"km": 0, "nmf": 0}

    def _spy_km(*args: Any, **kwargs: Any) -> Any:
        fit_counts["km"] += 1
        return real_fit_km(*args, **kwargs)

    def _spy_nmf(*args: Any, **kwargs: Any) -> Any:
        fit_counts["nmf"] += 1
        return real_fit_nmf(*args, **kwargs)

    monkeypatch.setattr(topic_mod, "_fit_kmeans_once", _spy_km)
    monkeypatch.setattr(topic_mod, "_fit_nmf_once", _spy_nmf)
    corpus_21 = _build_corpus(records_21)
    cfg_a = _load_cfg(
        tmp_repo,
        topic_discovery={"tfidf_min_df": 1, "k_values": [2, 3, 4, 18, 19]},
    )
    topic_mod.run_topic_discovery(corpus_21, cfg_a, repo_root=tmp_repo)
    # 3 giá trị K đánh giá [2,3,4] × 3 seed [42,43,44] = 9 lượt mỗi thuật toán, KHÔNG tăng thêm!
    assert fit_counts == {"km": 9, "nmf": 9}
    monkeypatch.setattr(topic_mod, "_fit_kmeans_once", real_fit_km)
    monkeypatch.setattr(topic_mod, "_fit_nmf_once", real_fit_nmf)

    real_fmt_rep = topic_mod._format_representatives_dataframe
    real_fmt_kw = topic_mod._format_top_keywords_dataframe

    # Ca 1 (Tái hiện chính xác của Tech Lead): hoán đổi 2 nhóm 5 mẫu giữa topic_no 1 và 2 của K-Means K=3
    def _swap_kmeans_k3_topics_1_and_2(rows: Sequence[Any]) -> pd.DataFrame:
        df = real_fmt_rep(rows)
        m1 = (
            (df["row_kind"] == "representative")
            & (df["model"] == "kmeans")
            & (df["k"] == 3)
            & (df["topic_no"] == 1)
        )
        m2 = (
            (df["row_kind"] == "representative")
            & (df["model"] == "kmeans")
            & (df["k"] == 3)
            & (df["topic_no"] == 2)
        )
        idx1 = list(df.index[m1])
        idx2 = list(df.index[m2])
        assert len(idx1) == 5 and len(idx2) == 5
        # Sắp row_no của nhóm chuyển đến tăng dần để vẫn qua điều kiện hòa điểm
        g1 = (
            df.loc[idx1, ["row_no", "variant", "excerpt"]]
            .sort_values("row_no")
            .reset_index(drop=True)
        )
        g2 = (
            df.loc[idx2, ["row_no", "variant", "excerpt"]]
            .sort_values("row_no")
            .reset_index(drop=True)
        )
        for pos, dst_i in enumerate(idx1):
            df.loc[dst_i, "row_no"] = g2.loc[pos, "row_no"]
            df.loc[dst_i, "variant"] = g2.loc[pos, "variant"]
            df.loc[dst_i, "excerpt"] = g2.loc[pos, "excerpt"]
        for pos, dst_i in enumerate(idx2):
            df.loc[dst_i, "row_no"] = g1.loc[pos, "row_no"]
            df.loc[dst_i, "variant"] = g1.loc[pos, "variant"]
            df.loc[dst_i, "excerpt"] = g1.loc[pos, "excerpt"]
        return df

    monkeypatch.setattr(
        topic_mod, "_format_representatives_dataframe", _swap_kmeans_k3_topics_1_and_2
    )
    rc_swap_fresh = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            "artifacts/reports/rev01_s3_swap_fresh",
        ],
        repo_root=tmp_repo,
    )
    err_swap = capsys.readouterr().err
    assert rc_swap_fresh == 1
    assert "topic_internal_verification_failed" in err_swap
    assert not (
        tmp_repo / "artifacts/reports/rev01_s3_swap_fresh" / MANIFEST_FILENAME
    ).exists()

    rc_swap_ov = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            ctrl_rel,
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_swap_ov == 1
    assert _snapshot_tree(ctrl_dir) == ctrl_snap

    # Ca 2: thay 1 mẫu bằng dòng hợp lệ ngoài top-5 quota (mẫu thứ 6 của đúng cụm K=3!)
    sel_a = topic_mod.select_cluster_representatives(corpus_21)
    rep_row_map = {
        int(r["row_no"]): (
            str(r["selected_variant"]),
            topic_mod.build_topic_representative_excerpt(
                str(r["raw_text"]), max_manual_review_excerpt_chars=400
            ),
        )
        for r in sel_a.representatives_df.to_dict(orient="records")
    }

    def _replace_with_outside_quota_member(rows: Sequence[Any]) -> pd.DataFrame:
        df = real_fmt_rep(rows)
        km3_mask = (
            (df["row_kind"] == "representative")
            & (df["model"] == "kmeans")
            & (df["k"] == 3)
        )
        used_rnos = set(df.loc[km3_mask, "row_no"].astype(int).tolist())
        # Bộ A có 18 đại diện fit, K=3 chọn 15 -> còn 3 đại diện hợp lệ ngoài top-5 quota
        unused_rnos = sorted(set(rep_row_map) - used_rnos)
        assert unused_rnos
        replacement_rno = unused_rnos[0]
        target_idx = df.index[
            km3_mask & (df["topic_no"] == 1) & (df["sample_rank"] == 5)
        ][0]
        rep_var, rep_exc = rep_row_map[replacement_rno]
        df.loc[target_idx, "row_no"] = replacement_rno
        df.loc[target_idx, "variant"] = rep_var
        df.loc[target_idx, "excerpt"] = rep_exc
        return df

    monkeypatch.setattr(
        topic_mod,
        "_format_representatives_dataframe",
        _replace_with_outside_quota_member,
    )
    with pytest.raises(topic_mod.TopicDiscoveryError) as exc_outside:
        topic_mod.run_topic_discovery(corpus_21, cfg_a, repo_root=tmp_repo)
    assert exc_outside.value.error_code == "topic_internal_verification_failed"

    # Ca 3: thay distance_or_score nhưng vẫn giữ thứ tự đơn điệu
    def _tamper_score_preserving_order(rows: Sequence[Any]) -> pd.DataFrame:
        df = real_fmt_rep(rows)
        m = (
            (df["row_kind"] == "representative")
            & (df["model"] == "kmeans")
            & (df["k"] == 3)
            & (df["topic_no"] == 1)
            & (df["sample_rank"] == 5)
        )
        idx = df.index[m][0]
        df.loc[idx, "distance_or_score"] = (
            float(df.loc[idx, "distance_or_score"]) + 0.05
        )
        return df

    monkeypatch.setattr(
        topic_mod, "_format_representatives_dataframe", _tamper_score_preserving_order
    )
    with pytest.raises(topic_mod.TopicDiscoveryError) as exc_score:
        topic_mod.run_topic_discovery(corpus_21, cfg_a, repo_root=tmp_repo)
    assert exc_score.value.error_code == "topic_internal_verification_failed"

    # Ca 4: đổi keyword thành token tiếng Việt hợp lệ nhưng không khớp nghiệm fit (mục 2 & 3)
    def _tamper_keyword_to_valid_wrong_token(rows: Sequence[Any]) -> pd.DataFrame:
        df = real_fmt_rep(rows)
        kw_m = df["row_kind"] == "keyword"
        max_tno = int(df.loc[kw_m, "term_no"].max())
        df.loc[kw_m & (df["term_no"] == max_tno), "keyword"] = "zzzz_hop_le"
        return df

    monkeypatch.setattr(
        topic_mod,
        "_format_representatives_dataframe",
        _tamper_keyword_to_valid_wrong_token,
    )
    with pytest.raises(topic_mod.TopicDiscoveryError) as exc_wrong_kw:
        topic_mod.run_topic_discovery(corpus_21, cfg_a, repo_root=tmp_repo)
    assert exc_wrong_kw.value.error_code == "topic_internal_verification_failed"
    monkeypatch.setattr(topic_mod, "_format_representatives_dataframe", real_fmt_rep)

    # Ca 5: xóa 1 từ khóa và sửa term_no trên bảng công khai KỂ CẢ KHI TẮT MANUAL
    cfg_no_manual = _load_cfg(
        tmp_repo,
        topic_discovery={"tfidf_min_df": 1, "k_values": [2, 3]},
        reporting={"export_manual_review_bundles": False},
    )

    def _drop_last_keyword(rows: Sequence[Any]) -> pd.DataFrame:
        df = real_fmt_kw(rows)
        return df.iloc[:-1].reset_index(drop=True)

    monkeypatch.setattr(topic_mod, "_format_top_keywords_dataframe", _drop_last_keyword)
    with pytest.raises(topic_mod.TopicDiscoveryError) as exc_drop_kw:
        topic_mod.run_topic_discovery(corpus_21, cfg_no_manual, repo_root=tmp_repo)
    assert exc_drop_kw.value.error_code == "topic_internal_verification_failed"

    def _tamper_term_no(rows: Sequence[Any]) -> pd.DataFrame:
        df = real_fmt_kw(rows)
        orig_tno = int(df.loc[0, "term_no"])
        df.loc[0, "term_no"] = orig_tno + 1 if orig_tno < 100 else orig_tno - 1
        return df

    monkeypatch.setattr(topic_mod, "_format_top_keywords_dataframe", _tamper_term_no)
    with pytest.raises(topic_mod.TopicDiscoveryError) as exc_tno:
        topic_mod.run_topic_discovery(corpus_21, cfg_no_manual, repo_root=tmp_repo)
    assert exc_tno.value.error_code == "topic_internal_verification_failed"

    # Ca 6: xóa 1 từ khóa ở thành phần NMF có topic_size == 0 (K=4, topic_no=4 trên bộ A) -> bị chặn!
    def _drop_nmf_k4_empty_topic_keyword(rows: Sequence[Any]) -> pd.DataFrame:
        df = real_fmt_kw(rows)
        drop_idx = df.index[
            (df["model"] == "nmf") & (df["k"] == 4) & (df["topic_no"] == 4)
        ]
        assert len(drop_idx) > 0
        return df.drop(index=drop_idx[-1]).reset_index(drop=True)

    monkeypatch.setattr(
        topic_mod, "_format_top_keywords_dataframe", _drop_nmf_k4_empty_topic_keyword
    )
    with pytest.raises(topic_mod.TopicDiscoveryError) as exc_nmf_empty_kw:
        topic_mod.run_topic_discovery(corpus_21, cfg_a, repo_root=tmp_repo)
    assert exc_nmf_empty_kw.value.error_code == "topic_internal_verification_failed"
    monkeypatch.setattr(topic_mod, "_format_top_keywords_dataframe", real_fmt_kw)

    # Ca 7: đột biến in-place DataFrame QUA BIÊN RUNNER (sau khi run_topic_discovery đã trả về)
    # bằng cách tráo 2 nhóm 5 mẫu giữa topic 1 & 2 -> tầng pipeline chặn trước staging, không fit lại!
    real_pipeline_td = pipeline_mod.run_topic_discovery

    def _mutate_after_return_runner(*args: Any, **kwargs: Any) -> Any:
        real_out = real_pipeline_td(*args, **kwargs)
        df_mut = real_out.manual_review_tables["topic_representatives"]
        m1 = (
            (df_mut["row_kind"] == "representative")
            & (df_mut["model"] == "kmeans")
            & (df_mut["k"] == 3)
            & (df_mut["topic_no"] == 1)
        )
        m2 = (
            (df_mut["row_kind"] == "representative")
            & (df_mut["model"] == "kmeans")
            & (df_mut["k"] == 3)
            & (df_mut["topic_no"] == 2)
        )
        idx1 = list(df_mut.index[m1])
        idx2 = list(df_mut.index[m2])
        g1 = (
            df_mut.loc[idx1, ["row_no", "variant", "excerpt"]]
            .sort_values("row_no")
            .reset_index(drop=True)
        )
        g2 = (
            df_mut.loc[idx2, ["row_no", "variant", "excerpt"]]
            .sort_values("row_no")
            .reset_index(drop=True)
        )
        for pos, dst_i in enumerate(idx1):
            df_mut.loc[dst_i, "row_no"] = g2.loc[pos, "row_no"]
            df_mut.loc[dst_i, "variant"] = g2.loc[pos, "variant"]
            df_mut.loc[dst_i, "excerpt"] = g2.loc[pos, "excerpt"]
        for pos, dst_i in enumerate(idx2):
            df_mut.loc[dst_i, "row_no"] = g1.loc[pos, "row_no"]
            df_mut.loc[dst_i, "variant"] = g1.loc[pos, "variant"]
            df_mut.loc[dst_i, "excerpt"] = g1.loc[pos, "excerpt"]
        return real_out

    monkeypatch.setattr(
        pipeline_mod, "run_topic_discovery", _mutate_after_return_runner
    )
    rc_mut_boundary = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            ctrl_rel,
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    err_mut_boundary = capsys.readouterr().err
    monkeypatch.setattr(pipeline_mod, "run_topic_discovery", real_pipeline_td)
    assert rc_mut_boundary == 1
    assert "topic_corpus_verification_failed" in err_mut_boundary
    assert _snapshot_tree(ctrl_dir) == ctrl_snap


def test_rev01_p1_publisher_invariants_json_only_manual_only_and_full_tables(
    tmp_repo: Path,
) -> None:
    """Rev01 P1 (§4): khóa bất biến JSON-only, manual-only, diagnostic/silhouette/term_no + test dương đầy đủ."""
    records_21, _ = _build_benchmark_a_records()
    corpus_21 = _build_corpus(records_21)

    cfg_full = _load_cfg(
        tmp_repo,
        topic_discovery={"tfidf_min_df": 1, "k_values": [2, 3, 4, 18, 19]},
    )
    out_full = topic_mod.run_topic_discovery(corpus_21, cfg_full, repo_root=tmp_repo)
    f_sum, f_meta, f_tbls, f_man, f_schs = _make_publish_bundle(
        corpus_21, cfg_full, out_full
    )

    cfg_json = _load_cfg(
        tmp_repo,
        topic_discovery={"tfidf_min_df": 1, "k_values": [2, 3, 4, 18, 19]},
        reporting={"export_csv_tables": False, "export_manual_review_bundles": False},
    )
    out_json = topic_mod.run_topic_discovery(corpus_21, cfg_json, repo_root=tmp_repo)
    j_sum, j_meta, _, _, _ = _make_publish_bundle(corpus_21, cfg_json, out_json)

    cfg_mo = _load_cfg(
        tmp_repo,
        topic_discovery={"tfidf_min_df": 1, "k_values": [2, 3, 4, 18, 19]},
        reporting={"export_csv_tables": False, "export_manual_review_bundles": True},
    )
    out_mo = topic_mod.run_topic_discovery(corpus_21, cfg_mo, repo_root=tmp_repo)
    mo_sum, mo_meta, _, mo_man, _ = _make_publish_bundle(corpus_21, cfg_mo, out_mo)

    # Tạo đích control hợp lệ cho từng chế độ để kiểm tra cả đích mới lẫn --force-overwrite rollback
    ctrl_rel = "artifacts/reports/rev01_s4_ctrl"
    ctrl_dir = tmp_repo / ctrl_rel
    publish_partial_outputs(
        f_sum,
        f_meta,
        f_tbls,
        f_man,
        ctrl_rel,
        repo_root=tmp_repo,
        table_schemas=f_schs,
    )
    ctrl_snap = _snapshot_tree(ctrl_dir)

    def _assert_pub_rejected(
        tag: str,
        *,
        summary: EdaSummaryReport,
        meta: RunMetadata,
        tables: dict[str, pd.DataFrame],
        manual: dict[str, pd.DataFrame],
        schemas: dict[str, PublicTableSchema],
    ) -> None:
        fresh_rel = f"artifacts/reports/rev01_s4_reject_{tag}"
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary,
                meta,
                tables,
                manual,
                fresh_rel,
                repo_root=tmp_repo,
                table_schemas=schemas,
            )
        assert not (tmp_repo / fresh_rel / MANIFEST_FILENAME).exists()
        assert list((tmp_repo / "artifacts" / "reports").glob(".*")) == []

        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary,
                meta,
                tables,
                manual,
                ctrl_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
                table_schemas=schemas,
            )
        assert _snapshot_tree(ctrl_dir) == ctrl_snap
        assert list((tmp_repo / "artifacts" / "reports").glob(".*")) == []

    assert j_sum.topic_discovery is not None
    j_td = j_sum.topic_discovery

    # 4.1a JSON-only: K=3 với min_cluster_size=max_cluster_size=18 (tổng tối thiểu 54 > 18) -> từ chối
    bad_size_metrics = [
        m.model_copy(update={"min_cluster_size": 18, "max_cluster_size": 18})
        if m.k == 3
        else m
        for m in j_td.k_metrics
    ]
    _assert_pub_rejected(
        "json_min_max_sum_54",
        summary=j_sum.model_copy(
            update={
                "topic_discovery": j_td.model_copy(
                    update={"k_metrics": bad_size_metrics}
                )
            }
        ),
        meta=j_meta,
        tables={},
        manual={},
        schemas={},
    )

    # 4.1b JSON-only: chuyển K=2 sang skipped trong khi vẫn đánh giá K=3, 4 -> từ chối
    _assert_pub_rejected(
        "json_k2_skipped_k34_eval",
        summary=j_sum.model_copy(
            update={
                "topic_discovery": j_td.model_copy(
                    update={
                        "k_values_evaluated": [3, 4],
                        "k_values_skipped": [2, 18, 19],
                        "k_metrics": [m for m in j_td.k_metrics if m.k in (3, 4)],
                    }
                )
            }
        ),
        meta=j_meta,
        tables={},
        manual={},
        schemas={},
    )

    # 4.1c JSON-only: giữ nmf_stability_hungarian nhưng xóa nmf_reconstruction_error -> từ chối
    bad_nmf_null_err = [
        m.model_copy(update={"nmf_reconstruction_error": None}) if m.k == 3 else m
        for m in j_td.k_metrics
    ]
    _assert_pub_rejected(
        "json_nmf_stab_without_err",
        summary=j_sum.model_copy(
            update={
                "topic_discovery": j_td.model_copy(
                    update={"k_metrics": bad_nmf_null_err}
                )
            }
        ),
        meta=j_meta,
        tables={},
        manual={},
        schemas={},
    )

    # 4.2 Manual-only: giữ duy nhất dòng keyword đầu tiên (thiếu toàn bộ mẫu representative) -> từ chối
    only_first_kw_df = (
        mo_man["topic_representatives"]
        .query("row_kind == 'keyword'")
        .iloc[:1]
        .reset_index(drop=True)
    )
    _assert_pub_rejected(
        "manual_only_single_kw_no_reps",
        summary=mo_sum,
        meta=mo_meta,
        tables={},
        manual={"topic_representatives": only_first_kw_df},
        schemas={},
    )

    # 4.3a Full tables: đổi diagnostic_code của 1 dòng completed thành no_usable_clusters dù clusters_used=18
    t_bad_diag_comp = {k: v.copy() for k, v in f_tbls.items()}
    sel_comp = t_bad_diag_comp["topic_model_selection.csv"]
    comp_idx = sel_comp.index[sel_comp["status"] == "completed"][0]
    sel_comp.loc[comp_idx, "diagnostic_code"] = "no_usable_clusters"
    _assert_pub_rejected(
        "full_completed_no_usable_diag",
        summary=f_sum,
        meta=f_meta,
        tables=t_bad_diag_comp,
        manual=f_man,
        schemas=f_schs,
    )

    # 4.3b Full tables: đổi diagnostic_code của 1 dòng skipped (K=18) thành no_usable_clusters dù clusters_used=18
    t_bad_diag_skip = {k: v.copy() for k, v in f_tbls.items()}
    sel_skip = t_bad_diag_skip["topic_model_selection.csv"]
    skip_idx = sel_skip.index[
        (sel_skip["status"] == "skipped") & (sel_skip["k"] == 18)
    ][0]
    sel_skip.loc[skip_idx, "diagnostic_code"] = "no_usable_clusters"
    _assert_pub_rejected(
        "full_skipped_no_usable_diag",
        summary=f_sum,
        meta=f_meta,
        tables=t_bad_diag_skip,
        manual=f_man,
        schemas=f_schs,
    )

    # 4.3c Full tables: đặt đồng thời kmeans_silhouette (JSON) và metric_value (CSV) ở K=3 về null dù có 3 nhóm != 0
    assert f_sum.topic_discovery is not None
    f_td = f_sum.topic_discovery
    f_sum_null_sil = f_sum.model_copy(
        update={
            "topic_discovery": f_td.model_copy(
                update={
                    "k_metrics": [
                        m.model_copy(update={"kmeans_silhouette": None})
                        if m.k == 3
                        else m
                        for m in f_td.k_metrics
                    ]
                }
            )
        }
    )
    t_null_sil = {k: v.copy() for k, v in f_tbls.items()}
    sel_ns = t_null_sil["topic_model_selection.csv"]
    sel_ns.loc[(sel_ns["model"] == "kmeans") & (sel_ns["k"] == 3), "metric_value"] = (
        np.nan
    )
    _assert_pub_rejected(
        "full_k3_null_silhouette_nonempty",
        summary=f_sum_null_sil,
        meta=f_meta,
        tables=t_null_sil,
        manual=f_man,
        schemas=f_schs,
    )

    # 4.3d Full tables: đổi đồng bộ term_no lớn nhất thành 20001 (> tfidf_max_features=10000) trên cả 2 bảng
    t_big_term = {k: v.copy() for k, v in f_tbls.items()}
    m_big_term = {k: v.copy() for k, v in f_man.items()}
    kw_pub = t_big_term["topic_top_keywords.csv"]
    kw_man = m_big_term["topic_representatives"]
    max_tno = int(kw_pub["term_no"].max())
    kw_pub.loc[kw_pub["term_no"] == max_tno, "term_no"] = 20001
    kw_man.loc[
        (kw_man["row_kind"] == "keyword") & (kw_man["term_no"] == max_tno), "term_no"
    ] = 20001
    _assert_pub_rejected(
        "full_term_no_gt_max_features",
        summary=f_sum,
        meta=f_meta,
        tables=t_big_term,
        manual=m_big_term,
        schemas=f_schs,
    )

    # 4.5 Ma trận test dương: K không sắp tăng, mọi K skip, thiếu feature NMF, K-Means suy biến,
    # NMF topic size=0 có keyword, zero vector, seed lặp và cả 4 tổ hợp export đều publish thành công!
    positive_configs: list[tuple[str, LoadedCorpus, dict[str, Any]]] = [
        (
            "unsorted_k",
            corpus_21,
            {
                "tfidf_min_df": 1,
                "k_values": [4, 2, 18, 3, 19],
                "stability_seeds": [42, 42, 43],
            },
        ),
        (
            "all_skip_k_ge_g",
            _build_corpus(
                [
                    _make_record(
                        i,
                        orig_text=f"{BENCHMARK_A_BODIES[i - 1]} buổi sáng",
                        edited_text=f"{BENCHMARK_A_BODIES[i - 1]} buổi sáng",
                    )
                    for i in range(1, 4)
                ]
            ),
            {"tfidf_min_df": 5, "k_values": [4, 6]},
        ),
        (
            "low_feat_and_degenerate",
            _build_corpus(
                [
                    _make_record(
                        i,
                        orig_text=("alpha_mot " * 8) if i <= 3 else ("beta_hai " * 8),
                        edited_text=("alpha_mot " * 8) if i <= 3 else ("beta_hai " * 8),
                    )
                    for i in range(1, 7)
                ]
            ),
            {
                "tfidf_min_df": 1,
                "tfidf_max_df": 1.0,
                "tfidf_ngram_range": [1, 1],
                "k_values": [2, 3],
                "stability_seeds": [42, 42],
            },
        ),
        (
            "zero_vector_present",
            _build_corpus(
                [
                    _make_record(
                        1,
                        orig_text=f"{BENCHMARK_A_BODIES[0]} buổi sáng",
                        edited_text=f"{BENCHMARK_A_BODIES[0]} buổi sáng",
                    ),
                    _make_record(
                        2,
                        orig_text=f"{BENCHMARK_A_BODIES[0]} buổi chiều",
                        edited_text=f"{BENCHMARK_A_BODIES[0]} buổi chiều",
                    ),
                    _make_record(
                        3,
                        orig_text=f"{BENCHMARK_A_BODIES[1]} buổi sáng",
                        edited_text=f"{BENCHMARK_A_BODIES[1]} buổi sáng",
                    ),
                    _make_record(
                        4,
                        orig_text=f"{BENCHMARK_A_BODIES[1]} buổi chiều",
                        edited_text=f"{BENCHMARK_A_BODIES[1]} buổi chiều",
                    ),
                    _make_record(
                        5,
                        orig_text="đơn_lẻ_một đơn_lẻ_hai đơn_lẻ_ba đơn_lẻ_bốn đơn_lẻ_năm đơn_lẻ_sáu",
                        edited_text="đơn_lẻ_một đơn_lẻ_hai đơn_lẻ_ba đơn_lẻ_bốn đơn_lẻ_năm đơn_lẻ_sáu",
                    ),
                ]
            ),
            {"tfidf_min_df": 2, "tfidf_max_df": 1.0, "k_values": [2, 4]},
        ),
    ]
    for case_name, c_obj, td_overrides in positive_configs:
        for exp_csv, exp_man in (
            (True, True),
            (True, False),
            (False, True),
            (False, False),
        ):
            c_cfg = _load_cfg(
                tmp_repo,
                topic_discovery=td_overrides,
                reporting={
                    "export_csv_tables": exp_csv,
                    "export_manual_review_bundles": exp_man,
                },
            )
            c_out = topic_mod.run_topic_discovery(c_obj, c_cfg, repo_root=tmp_repo)
            cs, cm, ct, cmr, csc = _make_publish_bundle(c_obj, c_cfg, c_out)
            pub_tables = ct if exp_csv else {}
            pub_schemas = csc if exp_csv else {}
            pub_manual = cmr if exp_man else {}
            publish_partial_outputs(
                cs,
                cm,
                pub_tables,
                pub_manual,
                f"artifacts/reports/rev01_pos_{case_name}_{int(exp_csv)}_{int(exp_man)}",
                repo_root=tmp_repo,
                table_schemas=pub_schemas,
            )


def test_rev01_p2_single_read_resources_bom_and_readonly_cli_guards(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev01 P2 (§5a & §6): đọc đúng 1 lần mỗi tệp tài nguyên/run, không cache toàn cục, kiểm BOM & cờ read-only."""
    records_21, _ = _build_benchmark_a_records()
    publish_phase02_outputs(tmp_repo, records=records_21)

    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = tmp_repo / "configs" / "rev01_p2_res.local.yaml"
    local_cfg.write_text(
        "topic_discovery:\n  tfidf_min_df: 1\n  k_values: [2, 3]\n",
        encoding="utf-8",
    )
    sw_path = tmp_repo / "configs" / "rev01_sw.txt"
    tpl_path = tmp_repo / "configs" / "rev01_tpl.txt"
    sw_path.write_bytes("từ_dừng_thử_nghiệm\n".encode())
    tpl_path.write_bytes("prefix\tlời mở đầu thử nghiệm\n".encode())

    # Spy trên thao tác Path.read_bytes thực tế
    real_read_bytes = Path.read_bytes
    read_log: list[Path] = []

    def _spy_read_bytes(self: Path) -> bytes:
        res_p = self.resolve(strict=False)
        if res_p in (sw_path.resolve(strict=False), tpl_path.resolve(strict=False)):
            read_log.append(res_p)
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _spy_read_bytes)

    # 1. Không dùng tệp tài nguyên -> 0 lần read_bytes trên tài nguyên
    read_log.clear()
    rc0 = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--output-dir",
            "artifacts/reports/rev01_p2_no_res",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc0 == 0
    assert len(read_log) == 0

    # 2. Dùng 1 tệp stopword -> ĐÚNG 1 lần read_bytes trong toàn lượt CLI (không phải 3 lần!)
    read_log.clear()
    rc1 = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--topic-stopwords-file",
            "configs/rev01_sw.txt",
            "--output-dir",
            "artifacts/reports/rev01_p2_sw_run1",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc1 == 0
    assert read_log == [sw_path.resolve(strict=False)]

    # 3. Dùng cả 2 tệp -> đúng 1 lần mỗi tệp khác nhau
    read_log.clear()
    rc2 = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--topic-stopwords-file",
            "configs/rev01_sw.txt",
            "--topic-templates-file",
            "configs/rev01_tpl.txt",
            "--output-dir",
            "artifacts/reports/rev01_p2_both_run",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc2 == 0
    assert read_log.count(sw_path.resolve(strict=False)) == 1
    assert read_log.count(tpl_path.resolve(strict=False)) == 1
    assert len(read_log) == 2

    # 4. Đổi 1 byte giữa 2 run (và kiểm chứng UTF-8 BOM được chấp nhận + đổi SHA-256)
    man1 = EdaOutputManifest.model_validate_json(
        (tmp_repo / "artifacts/reports/rev01_p2_sw_run1" / MANIFEST_FILENAME).read_text(
            encoding="utf-8"
        )
    )
    sw_path.write_bytes(b"\xef\xbb\xbf" + "từ_dừng_thử_nghiệm\n".encode())
    read_log.clear()
    rc_bom = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--modules",
            "topic_discovery",
            "--topic-stopwords-file",
            "configs/rev01_sw.txt",
            "--output-dir",
            "artifacts/reports/rev01_p2_sw_bom",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_bom == 0
    assert read_log == [sw_path.resolve(strict=False)]
    man_bom = EdaOutputManifest.model_validate_json(
        (tmp_repo / "artifacts/reports/rev01_p2_sw_bom" / MANIFEST_FILENAME).read_text(
            encoding="utf-8"
        )
    )
    assert (
        man1.resource_fingerprints["topic_discovery:custom_stopwords_file_sha256"]
        != man_bom.resource_fingerprints["topic_discovery:custom_stopwords_file_sha256"]
    )
    assert (
        man1.resource_fingerprints["topic_discovery:effective_stopwords_sha256"]
        != man_bom.resource_fingerprints["topic_discovery:effective_stopwords_sha256"]
    )

    # 5. Xác minh CLI từ chối cờ tài nguyên Step 08 ở mọi chế độ read-only (--validate-config/--verify-inputs/--dry-run)
    for ro_flag in ("--validate-config", "--verify-inputs", "--dry-run"):
        rc_ro = cli_eda.main(
            [
                "--config",
                str(base_cfg),
                ro_flag,
                "--topic-stopwords-file",
                "configs/rev01_sw.txt",
            ],
            repo_root=tmp_repo,
        )
        err_ro = capsys.readouterr().err
        assert rc_ro == 2
        assert "topic_resources_without_topic_discovery" in err_ro


def test_rev01_p2_nmf_stability_nonconvergence_branches_and_fit_budget(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rev01 P2 (§5b): xử lý NMF không hội tụ ở seed stability, seed chính ngoài stability & giữ cảnh báo khác."""
    records_21, _ = _build_benchmark_a_records()
    # Thêm 1 cụm có từ đơn lẻ để kiểm chứng giữ nguyên warning khác (tfidf_zero_vectors_excluded_from_fit)
    extra_zero_rec = _make_record(
        22,
        orig_text="độc_bản_một độc_bản_hai độc_bản_ba độc_bản_bốn độc_bản_năm độc_bản_sáu",
        edited_text="độc_bản_một độc_bản_hai độc_bản_ba độc_bản_bốn độc_bản_năm độc_bản_sáu",
        cluster_id="dup_0020",
        cluster_size=1,
        match_type="unique",
    )
    corpus_with_zero = _build_corpus([*records_21, extra_zero_rec])
    real_fit_nmf = topic_mod._fit_nmf_once

    # Nhánh 1: K=3, primary_seed=42, stability_seeds=[42, 43, 44], seed 43 trả converged=False
    seen_nmf_1: list[tuple[int, int]] = []

    def _nmf_seed43_nonconv(x_fit: Any, *, k: int, seed: int) -> Any:
        seen_nmf_1.append((k, seed))
        w, h, err, conv = real_fit_nmf(x_fit, k=k, seed=seed)
        if k == 3 and seed == 43:
            return w, h, err, False
        return w, h, err, conv

    monkeypatch.setattr(topic_mod, "_fit_nmf_once", _nmf_seed43_nonconv)
    cfg_b1 = _load_cfg(
        tmp_repo,
        seed=42,
        topic_discovery={
            "tfidf_min_df": 2,
            "k_values": [3],
            "stability_seeds": [42, 43, 44],
        },
    )
    out_b1 = topic_mod.run_topic_discovery(corpus_with_zero, cfg_b1, repo_root=tmp_repo)
    assert seen_nmf_1 == [(3, 42), (3, 43), (3, 44)]  # Không tăng số lượt fit!
    assert "nmf_convergence_warning_detected" in out_b1.warnings
    assert "tfidf_zero_vectors_excluded_from_fit" in out_b1.warnings
    assert out_b1.result.k_metrics[0].nmf_stability_hungarian is None
    nmf_b1 = out_b1.model_selection_df.query("model == 'nmf' and k == 3")
    assert set(nmf_b1["status"]) == {"completed_with_caution"}
    assert set(nmf_b1["diagnostic_code"]) == {"nmf_stability_nonconvergence"}
    assert nmf_b1["stability_hungarian"].isna().all()
    # Kiểm chứng đồng bộ với publisher (dương)
    b1_s, b1_m, b1_t, b1_mr, b1_sc = _make_publish_bundle(
        corpus_with_zero, cfg_b1, out_b1
    )
    publish_partial_outputs(
        b1_s,
        b1_m,
        b1_t,
        b1_mr,
        "artifacts/reports/rev01_p2_nmf_b1",
        repo_root=tmp_repo,
        table_schemas=b1_sc,
    )
    # Kiểm chứng âm trên publisher: nếu gài stability != None khi diagnostic == nmf_stability_nonconvergence -> chặn!
    assert b1_s.topic_discovery is not None
    b1_s_bad = b1_s.model_copy(
        update={
            "topic_discovery": b1_s.topic_discovery.model_copy(
                update={
                    "k_metrics": [
                        b1_s.topic_discovery.k_metrics[0].model_copy(
                            update={"nmf_stability_hungarian": 1.0}
                        )
                    ]
                }
            )
        }
    )
    b1_t_bad = {k: v.copy() for k, v in b1_t.items()}
    sel_b1_bad = b1_t_bad["topic_model_selection.csv"]
    sel_b1_bad.loc[sel_b1_bad["model"] == "nmf", "stability_hungarian"] = 1.0
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            b1_s_bad,
            b1_m,
            b1_t_bad,
            b1_mr,
            "artifacts/reports/rev01_p2_nmf_b1_bad",
            repo_root=tmp_repo,
            table_schemas=b1_sc,
        )

    # Nhánh 2: Chỉ seed chính (99) không hội tụ và nằm NGOÀI stability_seeds=[42, 43, 44]
    seen_nmf_2: list[tuple[int, int]] = []

    def _nmf_primary99_nonconv(x_fit: Any, *, k: int, seed: int) -> Any:
        seen_nmf_2.append((k, seed))
        w, h, err, conv = real_fit_nmf(x_fit, k=k, seed=seed)
        if k == 3 and seed == 99:
            return w, h, err, False
        return w, h, err, conv

    monkeypatch.setattr(topic_mod, "_fit_nmf_once", _nmf_primary99_nonconv)
    cfg_b2 = _load_cfg(
        tmp_repo,
        seed=99,
        topic_discovery={
            "tfidf_min_df": 2,
            "k_values": [3],
            "stability_seeds": [42, 43, 44],
        },
    )
    out_b2 = topic_mod.run_topic_discovery(corpus_with_zero, cfg_b2, repo_root=tmp_repo)
    assert seen_nmf_2 == [(3, 99), (3, 42), (3, 43), (3, 44)]
    assert "nmf_convergence_warning_detected" in out_b2.warnings
    assert "tfidf_zero_vectors_excluded_from_fit" in out_b2.warnings
    assert out_b2.result.k_metrics[0].nmf_stability_hungarian is not None
    assert 0.0 <= out_b2.result.k_metrics[0].nmf_stability_hungarian <= 1.0
    nmf_b2 = out_b2.model_selection_df.query("model == 'nmf' and k == 3")
    assert set(nmf_b2["status"]) == {"completed_with_caution"}
    assert set(nmf_b2["diagnostic_code"]) == {"nmf_convergence_warning"}
    b2_s, b2_m, b2_t, b2_mr, b2_sc = _make_publish_bundle(
        corpus_with_zero, cfg_b2, out_b2
    )
    publish_partial_outputs(
        b2_s,
        b2_m,
        b2_t,
        b2_mr,
        "artifacts/reports/rev01_p2_nmf_b2",
        repo_root=tmp_repo,
        table_schemas=b2_sc,
    )

    # Nhánh 3: Seed chính (42) nằm TRONG stability_seeds=[42, 43, 44] và seed 42 không hội tụ
    seen_nmf_3: list[tuple[int, int]] = []

    def _nmf_primary42_nonconv(x_fit: Any, *, k: int, seed: int) -> Any:
        seen_nmf_3.append((k, seed))
        w, h, err, conv = real_fit_nmf(x_fit, k=k, seed=seed)
        if k == 3 and seed == 42:
            return w, h, err, False
        return w, h, err, conv

    monkeypatch.setattr(topic_mod, "_fit_nmf_once", _nmf_primary42_nonconv)
    out_b3 = topic_mod.run_topic_discovery(corpus_with_zero, cfg_b1, repo_root=tmp_repo)
    assert seen_nmf_3 == [(3, 42), (3, 43), (3, 44)]
    assert "nmf_convergence_warning_detected" in out_b3.warnings
    assert out_b3.result.k_metrics[0].nmf_stability_hungarian is None
    nmf_b3 = out_b3.model_selection_df.query("model == 'nmf' and k == 3")
    assert set(nmf_b3["status"]) == {"completed_with_caution"}
    assert set(nmf_b3["diagnostic_code"]) == {"nmf_convergence_warning"}
    b3_s, b3_m, b3_t, b3_mr, b3_sc = _make_publish_bundle(
        corpus_with_zero, cfg_b1, out_b3
    )
    publish_partial_outputs(
        b3_s,
        b3_m,
        b3_t,
        b3_mr,
        "artifacts/reports/rev01_p2_nmf_b3",
        repo_root=tmp_repo,
        table_schemas=b3_sc,
    )
    monkeypatch.setattr(topic_mod, "_fit_nmf_once", real_fit_nmf)
