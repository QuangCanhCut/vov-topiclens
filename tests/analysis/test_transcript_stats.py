"""Kiểm thử đơn vị cho `vov_data_analysis.transcript_stats` (Step 05A–05F)."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import math
import os
import subprocess
import sys
import types
from collections.abc import Callable, Sequence
from pathlib import Path

import pandas as pd
import pytest

from tests.analysis.conftest import SAMPLE_FINGERPRINT_HASH, SAMPLE_MANIFEST_HASH
from vov_data_analysis.config import load_analysis_config
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.schemas import InputFingerprints, TranscriptStatsResult
from vov_data_analysis.transcript_stats import (
    SLICE_ORDER,
    TRANSCRIPT_LENGTHS_COLUMNS,
    TranscriptStatsError,
    analyze_transcript_lengths,
    build_transcript_slices,
    compute_distribution_summary,
    count_tukey_outliers,
)
from vov_data_preprocessing.schemas import (
    DedupSummary,
    FileStateSummary,
    ModalitySummary,
    ProcessedRecord,
    QualityFlag,
    SafeConfigSnapshot,
    SummaryReport,
    make_record_id,
)


def _hex_key(idx: int) -> str:
    return f"{idx:024x}"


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
    cluster_id: str,
    cluster_size: int = 1,
    match_type: str = "unique",
    original_text: str | None = None,
    edited_text: str | None = None,
    char_count_original: int | None = None,
    word_count_original: int | None = None,
    char_count_edited: int | None = None,
    word_count_edited: int | None = None,
    orig_state: FileStateSummary | None = None,
    edit_state: FileStateSummary | None = None,
    quality_flags: Sequence[QualityFlag] = (),
) -> ProcessedRecord:
    lk = _hex_key(idx)
    has_orig = (
        orig_state.file_exists if orig_state is not None else original_text is not None
    )
    has_edit = (
        edit_state.file_exists if edit_state is not None else edited_text is not None
    )
    o_state = orig_state or (
        _make_state()
        if has_orig
        else _make_state(
            collector_status="missing",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=False,
        )
    )
    e_state = edit_state or (
        _make_state()
        if has_edit
        else _make_state(
            collector_status="missing",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=False,
        )
    )
    o_chars = (
        char_count_original
        if char_count_original is not None
        else (len(original_text) if isinstance(original_text, str) else 0)
    )
    o_words = (
        word_count_original
        if word_count_original is not None
        else (len(original_text.split()) if isinstance(original_text, str) else 0)
    )
    e_chars = (
        char_count_edited
        if char_count_edited is not None
        else (len(edited_text) if isinstance(edited_text, str) else 0)
    )
    e_words = (
        word_count_edited
        if word_count_edited is not None
        else (len(edited_text.split()) if isinstance(edited_text, str) else 0)
    )
    both_usable = (
        has_orig
        and o_state.extraction_succeeded is True
        and isinstance(original_text, str)
        and bool(original_text.strip())
        and has_edit
        and e_state.extraction_succeeded is True
        and isinstance(edited_text, str)
        and bool(edited_text.strip())
    )
    orig_non_empty = isinstance(original_text, str) and bool(original_text.strip())
    edit_non_empty = isinstance(edited_text, str) and bool(edited_text.strip())
    dedup_var = (
        "edited" if edit_non_empty else ("original" if orig_non_empty else "none")
    )
    dedup_source_text = (
        edited_text
        if dedup_var == "edited"
        else (original_text if dedup_var == "original" else "")
    )
    exact_hash = (
        hashlib.sha256((dedup_source_text or "").encode("utf-8")).hexdigest()
        if dedup_var != "none"
        else None
    )
    return ProcessedRecord(
        schema_version="1.0.0",
        record_id=make_record_id(lk),
        local_key=lk,
        duplicate_cluster_id=cluster_id,
        duplicate_cluster_size=cluster_size,
        duplicate_match_type=match_type,  # type: ignore[arg-type]
        dedup_source_variant=dedup_var,  # type: ignore[arg-type]
        exact_text_hash=exact_hash,
        title=f"Ban tin gia lap {idx}",
        existing_category=None,
        has_original_docx=has_orig,
        has_edited_docx=has_edit,
        has_audio=False,
        original_state=o_state,
        edited_state=e_state,
        audio_state=_make_state(
            collector_status="missing",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=None,
        ),
        audio_rel_path=None,
        audio_bytes=None,
        original_text=original_text,
        edited_text=edited_text,
        char_count_original=o_chars,
        word_count_original=o_words,
        char_count_edited=e_chars,
        word_count_edited=e_words,
        has_paired_transcripts=both_usable,
        pair_char_similarity=0.9 if both_usable else None,
        pair_cer_proxy=0.1 if both_usable else None,
        pair_wer_proxy=0.1 if both_usable else None,
        pair_length_ratio=1.0 if both_usable else None,
        quality_flags=list(quality_flags),
    )


def _build_corpus(
    records: Sequence[ProcessedRecord],
    *,
    is_trial_run: bool = False,
    skip_sha256: bool = False,
) -> LoadedCorpus:
    cluster_map: dict[str, list[ProcessedRecord]] = {}
    for rec in records:
        cluster_map.setdefault(rec.duplicate_cluster_id, []).append(rec)
    singleton_clusters = sum(1 for rs in cluster_map.values() if len(rs) == 1)
    exact_clusters = sum(
        1
        for rs in cluster_map.values()
        if len(rs) > 1 and any(r.duplicate_match_type == "exact" for r in rs)
    )
    near_clusters = len(cluster_map) - singleton_clusters - exact_clusters
    records_in_multi = sum(len(rs) for rs in cluster_map.values() if len(rs) > 1)
    empty_count = sum(1 for rec in records if rec.dedup_source_variant == "none")
    summary = SummaryReport(
        pipeline_version="1.1.0",
        schema_version="1.0.0",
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
        ),
        total_records=len(records),
        modalities={
            "original": ModalitySummary(),
            "edited": ModalitySummary(),
            "audio": ModalitySummary(extraction_succeeded_count=None),
        },
        quality_flag_counts={},
        deduplication=DedupSummary(
            total_clusters=len(cluster_map),
            singleton_clusters=singleton_clusters,
            exact_clusters=exact_clusters,
            near_clusters=near_clusters,
            records_in_multi_clusters=records_in_multi,
            empty_or_unusable_records=empty_count,
        ),
        output_files=[],
    )
    fps = InputFingerprints(
        processed_summary_sha256=SAMPLE_MANIFEST_HASH,
        processed_records_sha256=SAMPLE_FINGERPRINT_HASH,
        interim_meta_sha256="d" * 64,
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


def test_distribution_summary_quantiles_tukey_and_edge_cases() -> None:
    """Kiểm định phân vị tính tay `[10..50]`, ngoại lệ `[10,10,10,10,100]` (`IQR=0`), rỗng và singleton."""
    dist = compute_distribution_summary([10, 20, 30, 40, 50])
    assert dist is not None
    assert dist.count == 5
    assert dist.mean == pytest.approx(30.0)
    assert dist.std == pytest.approx(math.sqrt(200.0))
    assert dist.min == pytest.approx(10.0)
    assert dist.p10 == pytest.approx(14.0)
    assert dist.p25 == pytest.approx(20.0)
    assert dist.p50 == pytest.approx(30.0)
    assert dist.p75 == pytest.approx(40.0)
    assert dist.p90 == pytest.approx(46.0)
    assert dist.p95 == pytest.approx(48.0)
    assert dist.p99 == pytest.approx(49.6)
    assert dist.max == pytest.approx(50.0)
    assert dist.iqr == pytest.approx(20.0)

    low_0, high_0, idx_0 = count_tukey_outliers([10, 20, 30, 40, 50], dist)
    assert (low_0, high_0, idx_0) == (0, 0, ())

    # IQR = 0: hàng rào trùng tại 10.0, không chia cho IQR, 100 là đúng 1 ngoại lệ cao
    skew_vals = [10, 10, 10, 10, 100]
    skew_dist = compute_distribution_summary(skew_vals)
    assert skew_dist is not None
    assert skew_dist.iqr == pytest.approx(0.0)
    low_s, high_s, idx_s = count_tukey_outliers(skew_vals, skew_dist)
    assert (low_s, high_s, idx_s) == (0, 1, (4,))

    # Dãy rỗng & phần tử đơn
    assert compute_distribution_summary([]) is None
    assert count_tukey_outliers([]) == (0, 0, ())
    single = compute_distribution_summary([42])
    assert single is not None
    assert single.count == 1
    assert single.mean == pytest.approx(42.0)
    assert single.std == pytest.approx(0.0)
    assert single.iqr == pytest.approx(0.0)

    # Từ chối bool/NaN/Inf
    with pytest.raises(TranscriptStatsError, match="invalid_numeric_value"):
        compute_distribution_summary([True, 10])  # type: ignore[list-item]
    with pytest.raises(TranscriptStatsError, match="invalid_numeric_value"):
        compute_distribution_summary([float("nan")])


def test_four_record_three_cluster_selection_and_order_invariance(
    tmp_repo: Path,
) -> None:
    """Đối chứng bộ 4 record / 3 cụm: A không ghép cặp ASR, preferred [20, 40, 50] và bất biến thứ tự."""
    _ = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    a1 = _make_record(
        1,
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="near",
        original_text="a" * 10,
        char_count_original=10,
        word_count_original=1,
    )
    a2 = _make_record(
        2,
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="near",
        edited_text="b" * 20,
        char_count_edited=20,
        word_count_edited=2,
    )
    b1 = _make_record(
        3,
        cluster_id="dup_0002",
        cluster_size=1,
        original_text="c" * 30,
        edited_text="d" * 40,
        char_count_original=30,
        word_count_original=3,
        char_count_edited=40,
        word_count_edited=4,
    )
    c1 = _make_record(
        4,
        cluster_id="dup_0003",
        cluster_size=1,
        original_text="e" * 50,
        char_count_original=50,
        word_count_original=5,
    )
    assert a1.has_paired_transcripts is False
    assert a2.has_paired_transcripts is False

    corpus_fwd = _build_corpus([a1, a2, b1, c1])
    slices_fwd = build_transcript_slices(corpus_fwd)
    assert [s.char_count for s in slices_fwd[("record", "original")].samples] == [
        10,
        30,
        50,
    ]
    assert [s.char_count for s in slices_fwd[("record", "edited")].samples] == [
        20,
        40,
    ]
    assert [s.char_count for s in slices_fwd[("cluster_rep", "preferred")].samples] == [
        20,
        40,
        50,
    ]

    # Thêm 2 bản ghi cùng variant trong 1 cụm với độ dài khác rõ, đảo thứ tự kiểm chọn min(record_id)
    d1 = _make_record(
        10,
        cluster_id="dup_0004",
        cluster_size=2,
        match_type="near",
        edited_text="x" * 200,
        char_count_edited=200,
        word_count_edited=20,
    )
    d2 = _make_record(
        11,
        cluster_id="dup_0004",
        cluster_size=2,
        match_type="near",
        edited_text="y" * 15,
        char_count_edited=15,
        word_count_edited=3,
    )
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    out_fwd = analyze_transcript_lengths(_build_corpus([a1, a2, b1, c1, d1, d2]), cfg)
    out_rev = analyze_transcript_lengths(_build_corpus([d2, c1, b1, d1, a2, a1]), cfg)
    assert out_fwd.result == out_rev.result
    pd.testing.assert_frame_equal(
        out_fwd.transcript_lengths_df, out_rev.transcript_lengths_df
    )
    # Trong dup_0004, d1 (rec_...0a) < d2 (rec_...0b) nên chọn d1 (char_count=200)
    assert out_fwd.result.cluster_rep_char_stats is not None
    assert out_fwd.result.cluster_rep_char_stats.max == pytest.approx(200.0)


def test_usability_rules_empty_trial_outlier_union_and_no_renorm(
    tmp_repo: Path,
) -> None:
    """Kiểm tra toàn trắng, lỗi trích xuất/toàn vẹn, trial+skip_sha256, too_short usable, union outlier."""
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )

    # 1. Corpus có toàn bản ghi không usable -> DistributionSummary = None, CSV n_measured=0
    whitespace_rec = _make_record(
        1,
        cluster_id="dup_0001",
        original_text="   \n\t ",
        char_count_original=6,
        word_count_original=0,
    )
    extract_fail = _make_record(
        2,
        cluster_id="dup_0002",
        original_text="Noi dung loi",
        orig_state=_make_state(extraction_succeeded=False),
    )
    integrity_fail = _make_record(
        3,
        cluster_id="dup_0003",
        original_text="Noi dung sai sha",
        orig_state=_make_state(integrity_passed=False),
    )
    empty_out = analyze_transcript_lengths(
        _build_corpus([whitespace_rec, extract_fail, integrity_fail]), cfg
    )
    assert empty_out.result.original_char_stats is None
    assert empty_out.result.edited_char_stats is None
    assert empty_out.result.cluster_rep_char_stats is None
    assert empty_out.result.outlier_record_count == 0
    assert (empty_out.transcript_lengths_df["n_measured"] == 0).all()
    assert empty_out.transcript_lengths_df["mean"].isna().all()
    assert empty_out.transcript_lengths_df["outlier_low_count"].isna().all()

    # 2. Trial + skip_sha256=True cho phép integrity_passed=False vẫn usable; too_short vẫn usable
    trial_rec = _make_record(
        4,
        cluster_id="dup_0004",
        original_text="Tin ngan",
        char_count_original=8,
        word_count_original=2,
        orig_state=_make_state(integrity_passed=False, extraction_succeeded=True),
        quality_flags=[
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL,
        ],
    )
    trial_out = analyze_transcript_lengths(
        _build_corpus([trial_rec], is_trial_run=True, skip_sha256=True), cfg
    )
    assert trial_out.result.original_char_stats is not None
    assert trial_out.result.original_char_stats.count == 1
    assert trial_out.result.original_char_stats.std == pytest.approx(0.0)

    # 3. Union outlier trên nhiều thước đo (1 record vướng cả char_count và word_count trên cả 2 variant chỉ đếm 1)
    base_recs = [
        _make_record(
            i,
            cluster_id=f"dup_{i:04d}",
            original_text="a b c d e",
            edited_text="a b c d e",
            char_count_original=10,
            word_count_original=5,
            char_count_edited=10,
            word_count_edited=5,
        )
        for i in range(1, 6)
    ]
    multi_outlier = _make_record(
        6,
        cluster_id="dup_0006",
        original_text="x " * 100,
        edited_text="y " * 100,
        char_count_original=500,
        word_count_original=100,
        char_count_edited=500,
        word_count_edited=100,
    )
    outlier_out = analyze_transcript_lengths(
        _build_corpus([*base_recs, multi_outlier]), cfg
    )
    assert outlier_out.result.outlier_record_count == 1
    assert list(outlier_out.transcript_lengths_df.columns) == list(
        TRANSCRIPT_LENGTHS_COLUMNS
    )


def test_pyvi_optional_metric_vs_whitespace_and_no_transformers_import(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_synthetic_sample: Callable[[], list[ProcessedRecord]],
) -> None:
    """Kiểm `word_count_pyvi` khác whitespace khi bật PyVi, cảnh báo khi thiếu PyVi, và không nạp transformers."""
    cfg_base = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    corpus = _build_corpus(load_synthetic_sample())

    # Không nhập transformers khi chạy transcript_stats
    monkeypatch.setitem(sys.modules, "transformers", None)  # type: ignore[arg-type]
    base_out = analyze_transcript_lengths(corpus, cfg_base)
    assert base_out.warnings == ()
    assert set(base_out.transcript_lengths_df["metric"]) == {
        "char_count",
        "word_count_whitespace",
    }
    assert len(base_out.transcript_lengths_df) == len(SLICE_ORDER) * 2

    # Khi bật PhoBERT (word_segmentation="pyvi") nhưng thiếu pyvi -> giữ thống kê cơ bản + cảnh báo sạch
    cfg_pyvi = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {"models": [{"name": "phobert_base_v2", "enabled": True}]}
        },
        repo_root=tmp_repo,
    )
    monkeypatch.setitem(sys.modules, "pyvi", None)  # type: ignore[arg-type]
    missing_pyvi_out = analyze_transcript_lengths(corpus, cfg_pyvi)
    assert missing_pyvi_out.warnings == ("pyvi_unavailable_for_transcript_stats",)
    assert set(missing_pyvi_out.transcript_lengths_df["metric"]) == {
        "char_count",
        "word_count_whitespace",
    }

    # Khi có pyvi -> ghép từ ghép làm giảm số từ PyVi so với whitespace
    fake_pyvi = types.ModuleType("pyvi")

    class _FakeViTokenizer:
        @staticmethod
        def tokenize(text: str) -> str:
            # Ghép từng cặp từ giả lập để số token PyVi giảm rõ rệt so với whitespace
            words = text.split()
            return " ".join("_".join(words[i : i + 2]) for i in range(0, len(words), 2))

    fake_pyvi.ViTokenizer = _FakeViTokenizer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pyvi", fake_pyvi)
    with_pyvi_out = analyze_transcript_lengths(corpus, cfg_pyvi)
    assert with_pyvi_out.warnings == ()
    assert set(with_pyvi_out.transcript_lengths_df["metric"]) == {
        "char_count",
        "word_count_whitespace",
        "word_count_pyvi",
    }
    assert isinstance(with_pyvi_out.result, TranscriptStatsResult)
    assert with_pyvi_out.result.word_segmentation_mode == "whitespace"
    df_pyvi = with_pyvi_out.transcript_lengths_df
    ws_mean = float(
        df_pyvi[
            (df_pyvi["scope"] == "record")
            & (df_pyvi["variant"] == "original")
            & (df_pyvi["metric"] == "word_count_whitespace")
        ]["mean"].iloc[0]
    )
    pv_mean = float(
        df_pyvi[
            (df_pyvi["scope"] == "record")
            & (df_pyvi["variant"] == "original")
            & (df_pyvi["metric"] == "word_count_pyvi")
        ]["mean"].iloc[0]
    )
    assert pv_mean < ws_mean


def _write_fake_pyvi_pkg(
    site_root: Path,
    *,
    init_body: str = '__author__ = "trungtv"\n',
    submodule_body: str | None = (
        'def tokenize(text: str) -> str:\n    return text.replace("học sinh", "học_sinh")\n'
    ),
) -> Path:
    pkg_dir = site_root / "pyvi"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text(init_body, encoding="utf-8")
    if submodule_body is not None:
        (pkg_dir / "ViTokenizer.py").write_text(submodule_body, encoding="utf-8")
    return site_root


def test_rev03_pyvi_submodule_import_fresh_process_and_missing_cases(
    tmp_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rev 03: tái hiện và xác minh nạp lười `from pyvi import ViTokenizer` trong tiến trình mới."""
    from vov_data_analysis.config import REPO_ROOT

    fake_site_ok = _write_fake_pyvi_pkg(tmp_path / "fake_site_ok")
    fake_site_no_submod = _write_fake_pyvi_pkg(
        tmp_path / "fake_site_no_submod", submodule_body=None
    )
    fake_site_bad_tok = _write_fake_pyvi_pkg(
        tmp_path / "fake_site_bad_tok", submodule_body="tokenize = 123\n"
    )

    # 1. Tiến trình Python mới hoàn toàn: chưa import `pyvi.ViTokenizer` trước đó -> đủ 5 dòng word_count_pyvi
    sub_code = (
        "import os, sys, pathlib\n"
        f"sys.path.insert(0, {str(REPO_ROOT)!r})\n"
        f"sys.path.insert(0, {str(fake_site_ok)!r})\n"
        "assert 'pyvi' not in sys.modules and 'pyvi.ViTokenizer' not in sys.modules\n"
        "import pyvi\n"
        "assert not hasattr(pyvi, 'ViTokenizer')\n"
        "assert 'pyvi.ViTokenizer' not in sys.modules\n"
        "from tests.analysis.test_transcript_stats import _build_corpus, _make_record\n"
        "from vov_data_analysis.config import load_analysis_config\n"
        "from vov_data_analysis.transcript_stats import analyze_transcript_lengths\n"
        f"repo = pathlib.Path({str(tmp_repo)!r})\n"
        "cfg = load_analysis_config(repo / 'configs' / 'analysis.example.yaml', "
        "cli_overrides={'token_analysis': {'models': [{'name': 'phobert_base_v2', 'enabled': True}]}}, "
        "repo_root=repo)\n"
        "rec = _make_record(1, cluster_id='dup_0001', original_text='học sinh đi học', edited_text='học sinh đi học')\n"
        "corpus = _build_corpus([rec])\n"
        "out = analyze_transcript_lengths(corpus, cfg)\n"
        "assert out.warnings == (), out.warnings\n"
        "df = out.transcript_lengths_df\n"
        "pyvi_rows = df[df['metric'] == 'word_count_pyvi']\n"
        "assert len(pyvi_rows) == 5, len(pyvi_rows)\n"
        "assert all(float(v) == 3.0 for v in pyvi_rows['mean'])\n"
        "ws_rows = df[df['metric'] == 'word_count_whitespace']\n"
        "assert all(float(v) == 4.0 for v in ws_rows['mean'])\n"
        "assert 'transformers' not in sys.modules\n"
    )
    env = dict(os.environ)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-c", sub_code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Fresh subprocess failed (exit={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )

    # 2. Kiểm tra ngay trong tiến trình hiện tại với sys.modules/sys.path cô lập (dọn sạch khi thoát)
    saved_pyvi_mods = {
        k: sys.modules[k]
        for k in list(sys.modules)
        if k == "pyvi" or k.startswith("pyvi.")
    }
    try:
        cfg_pyvi = load_analysis_config(
            tmp_repo / "configs" / "analysis.example.yaml",
            cli_overrides={
                "token_analysis": {
                    "models": [{"name": "phobert_base_v2", "enabled": True}]
                }
            },
            repo_root=tmp_repo,
        )
        corpus = _build_corpus(
            [
                _make_record(
                    1,
                    cluster_id="dup_0001",
                    original_text="học sinh đi học",
                    edited_text="học sinh đi học",
                )
            ]
        )
        for mod_name in list(sys.modules):
            if mod_name == "pyvi" or mod_name.startswith("pyvi."):
                sys.modules.pop(mod_name, None)
        monkeypatch.syspath_prepend(str(fake_site_ok))
        parent_pyvi = importlib.import_module("pyvi")
        assert not hasattr(parent_pyvi, "ViTokenizer")
        assert "pyvi.ViTokenizer" not in sys.modules
        out_inproc = analyze_transcript_lengths(corpus, cfg_pyvi)
        assert out_inproc.warnings == ()
        assert (
            out_inproc.transcript_lengths_df["metric"] == "word_count_pyvi"
        ).sum() == 5

        # 3. Thiếu submodule ViTokenizer hoặc tokenize không callable -> giữ 10 dòng cơ bản + cảnh báo sạch
        for bad_site in (fake_site_no_submod, fake_site_bad_tok):
            for mod_name in list(sys.modules):
                if mod_name == "pyvi" or mod_name.startswith("pyvi."):
                    sys.modules.pop(mod_name, None)
            monkeypatch.syspath_prepend(str(bad_site))
            out_missing = analyze_transcript_lengths(corpus, cfg_pyvi)
            assert out_missing.warnings == ("pyvi_unavailable_for_transcript_stats",)
            assert len(out_missing.transcript_lengths_df) == 10
            assert (
                out_missing.transcript_lengths_df["metric"] == "word_count_pyvi"
            ).sum() == 0
    finally:
        for mod_name in list(sys.modules):
            if mod_name == "pyvi" or mod_name.startswith("pyvi."):
                sys.modules.pop(mod_name, None)
        sys.modules.update(saved_pyvi_mods)


def test_rev03_optional_real_pyvi_fresh_process_smoke() -> None:
    """Smoke test tiến trình mới với gói `pyvi` thật nếu đã cài cục bộ (báo skip rõ nếu chưa cài)."""
    from vov_data_analysis.config import REPO_ROOT

    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('pyvi') else 3)",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        pytest.skip(
            "pyvi package is not installed in .venv; real PyVi fresh-process smoke test skipped."
        )

    sub_code = (
        "import sys\n"
        f"sys.path.insert(0, {str(REPO_ROOT)!r})\n"
        "assert 'pyvi.ViTokenizer' not in sys.modules\n"
        "from vov_data_analysis.transcript_stats import _load_pyvi_tokenizer\n"
        "tok = _load_pyvi_tokenizer()\n"
        "assert callable(getattr(tok, 'tokenize', None))\n"
        "seg = tok.tokenize('học sinh')\n"
        "assert isinstance(seg, str) and len(seg) > 0\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", sub_code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
