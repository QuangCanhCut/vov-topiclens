"""Kiểm thử hồi quy Step 02 (`column_kinds`), kiểm toán nội/liên cụm `dedup_audit.py` và tích hợp Gate 2."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from jsonschema import Draft202012Validator
from rapidfuzz import fuzz

import vov_data_analysis.pipeline as pipeline_mod
from scripts import run_eda as cli_eda
from vov_data_analysis.config import REPO_ROOT as REAL_REPO_ROOT
from vov_data_analysis.config import AnalysisConfig, load_analysis_config
from vov_data_analysis.dedup_audit import (
    DEFAULT_SAMPLED_INTER_PAIR_BUDGET,
    INTER_LOWER_BAND_MAX_REVIEW_PAIRS,
    INTER_MISSED_MAX_REVIEW_PAIRS,
    DedupAuditError,
    DedupAuditOutput,
    audit_deduplication,
    compute_exact_shingle_jaccard,
    indel_length_upper_bound,
)
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.pipeline import ModuleRunOutput, PipelineExecutionError
from vov_data_analysis.report import (
    MANIFEST_FILENAME,
    PublicTableSchema,
    ReportExportError,
    normalize_and_bind_table_schemas,
)
from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    DedupAuditResult,
    EdaOutputManifest,
    EdaSummaryReport,
    InputFingerprints,
    ModuleRunState,
    ReviewStatus,
    RunMetadata,
    TechnicalStatus,
)
from vov_data_preprocessing.deduplicator import compute_exact_text_hash, make_shingles
from vov_data_preprocessing.normalizer import (
    normalize_for_exact_match,
    normalize_for_near_match,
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


def _make_dummy_dedup_result() -> DedupAuditResult:
    return DedupAuditResult(
        tau_verify_from_phase02=0.85,
        lsh_threshold_from_phase02=0.75,
        review_lower_bound=0.75,
        total_multi_clusters=0,
        total_intra_cluster_pairs=0,
        chaining_suspected_cluster_count=0,
        mandatory_review_cluster_count=0,
        intercluster_variant_count=1,
        intercluster_cluster_count=1,
        theoretical_inter_pairs=0,
        indel_pruned_pairs=0,
        computed_inter_pairs=0,
        inter_scan_mode="exact_full",
        inter_coverage_ratio=None,
        lower_band_pair_count=0,
        suspected_missed_pair_count=0,
    )


def _ok_doc_state() -> FileStateSummary:
    return FileStateSummary(
        collector_status="ok",
        file_exists=True,
        integrity_passed=True,
        extraction_succeeded=True,
    )


def _missing_doc_state() -> FileStateSummary:
    return FileStateSummary(
        collector_status="missing",
        file_exists=False,
        integrity_passed=False,
        extraction_succeeded=False,
    )


def _missing_audio_state() -> FileStateSummary:
    return FileStateSummary(
        collector_status="missing",
        file_exists=False,
        integrity_passed=False,
        extraction_succeeded=None,
    )


def _build_processed_record(
    *,
    local_key: str,
    cluster_id: str,
    cluster_size: int,
    match_type: str,
    dedup_source_variant: str,
    original_text: str | None = None,
    edited_text: str | None = None,
    title: str = "Ban tin gia lap",
    exact_hash_override: str | None = None,
) -> ProcessedRecord:
    has_orig = original_text is not None
    has_edit = edited_text is not None
    orig_usable = bool(original_text and original_text.strip())
    edit_usable = bool(edited_text and edited_text.strip())

    if exact_hash_override is not None:
        exact_hash: str | None = exact_hash_override
    elif dedup_source_variant == "none":
        exact_hash = None
    else:
        src_text = original_text if dedup_source_variant == "original" else edited_text
        assert src_text is not None
        exact_norm = normalize_for_exact_match(src_text)
        assert exact_norm is not None
        exact_hash = (
            compute_exact_text_hash(exact_norm)
            if exact_norm.strip()
            else hashlib.sha256(src_text.encode("utf-8")).hexdigest()
        )

    flags: list[QualityFlag] = [QualityFlag.MISSING_AUDIO]
    if not has_orig:
        flags.append(QualityFlag.MISSING_ORIGINAL)
    if not has_edit:
        flags.append(QualityFlag.MISSING_EDITED)

    paired = orig_usable and edit_usable
    return ProcessedRecord(
        schema_version="1.0.0",
        record_id=f"rec_{local_key}",
        local_key=local_key,
        duplicate_cluster_id=cluster_id,
        duplicate_cluster_size=cluster_size,
        duplicate_match_type=match_type,  # type: ignore[arg-type]
        dedup_source_variant=dedup_source_variant,  # type: ignore[arg-type]
        exact_text_hash=exact_hash,
        title=title,
        existing_category=None,
        has_original_docx=has_orig,
        has_edited_docx=has_edit,
        has_audio=False,
        original_state=_ok_doc_state() if has_orig else _missing_doc_state(),
        edited_state=_ok_doc_state() if has_edit else _missing_doc_state(),
        audio_state=_missing_audio_state(),
        audio_rel_path=None,
        audio_bytes=None,
        original_text=original_text,
        edited_text=edited_text,
        char_count_original=len(original_text) if original_text is not None else 0,
        word_count_original=len(original_text.split())
        if original_text is not None
        else 0,
        char_count_edited=len(edited_text) if edited_text is not None else 0,
        word_count_edited=len(edited_text.split()) if edited_text is not None else 0,
        word_repetition_ratio_original=0.0 if orig_usable else None,
        word_repetition_ratio_edited=0.0 if edit_usable else None,
        non_vietnamese_char_ratio_original=0.0 if orig_usable else None,
        non_vietnamese_char_ratio_edited=0.0 if edit_usable else None,
        has_paired_transcripts=paired,
        pair_char_similarity=1.0 if paired else None,
        pair_cer_proxy=0.0 if paired else None,
        pair_wer_proxy=0.0 if paired else None,
        pair_length_ratio=1.0 if paired else None,
        quality_flags=flags,
    )


def _build_loaded_corpus(
    records: Sequence[ProcessedRecord],
    *,
    tau_verify: float = 0.85,
    lsh_threshold: float = 0.75,
    shingle_size: int = 5,
    strip_punctuation: bool = True,
    dedup_summary_override: DedupSummary | None = None,
) -> LoadedCorpus:
    if dedup_summary_override is None:
        clusters: dict[str, tuple[int, str]] = {}
        none_count = 0
        for r in records:
            if r.dedup_source_variant == "none":
                none_count += 1
            clusters[r.duplicate_cluster_id] = (
                r.duplicate_cluster_size,
                r.duplicate_match_type,
            )
        hist: dict[str, int] = {}
        for sz, _ in clusters.values():
            hist[str(sz)] = hist.get(str(sz), 0) + 1
        dedup_sum = DedupSummary(
            total_clusters=len(clusters),
            singleton_clusters=sum(1 for _, mt in clusters.values() if mt == "unique"),
            exact_clusters=sum(1 for _, mt in clusters.values() if mt == "exact"),
            near_clusters=sum(1 for _, mt in clusters.values() if mt == "near"),
            records_in_multi_clusters=sum(
                1 for r in records if r.duplicate_cluster_size > 1
            ),
            empty_or_unusable_records=none_count,
            cluster_size_histogram=hist,
        )
    else:
        dedup_sum = dedup_summary_override

    summary_report = SummaryReport(
        run_timestamp_utc="2026-12-17T00:00:00Z",
        is_trial_run=False,
        seed=42,
        safe_config=SafeConfigSnapshot(
            seed=42,
            existing_category_enabled=False,
            min_char_length=50,
            high_repetition_threshold=0.35,
            high_non_vn_char_ratio_threshold=0.25,
            strip_punctuation_for_near_dedup=strip_punctuation,
            shingle_size=shingle_size,
            num_perm=128,
            near_dup_lsh_threshold=lsh_threshold,
            near_dup_verify_ratio=tau_verify,
            export_jsonl=True,
            export_parquet=False,
            skip_sha256=False,
            from_interim=True,
            limit=None,
        ),
        total_records=len(records),
        modalities={
            "original": ModalitySummary(manifest_ok=len(records)),
            "edited": ModalitySummary(manifest_ok=len(records)),
            "audio": ModalitySummary(manifest_missing=len(records)),
        },
        quality_flag_counts={},
        deduplication=dedup_sum,
        output_files=[],
    )
    fps = InputFingerprints(
        processed_summary_sha256=HEX_A,
        processed_records_sha256=HEX_B,
        interim_meta_sha256=HEX_C,
        phase02_schema_version="1.0.0",
        phase02_total_records=max(1, len(records)),
        phase02_from_interim=True,
        is_trial_input=False,
    )
    return LoadedCorpus(
        summary_report=summary_report,
        records=tuple(records),
        input_fingerprints=fps,
    )


def _make_config(
    tmp_repo: Path,
    *,
    output_rel: str = "artifacts/reports/dedup_test",
    lower_ratio: float = 0.75,
    inter_scan_mode: str = "exact_full",
    enable_bound: bool = True,
    audit_all_multi: bool = True,
    mandatory_min_size: int = 3,
    random_seed: int = 42,
    manual_review_per_stratum: int = 15,
    max_excerpt_chars: int = 400,
    export_manual_review: bool = True,
) -> AnalysisConfig:
    return load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "paths": {"output_dir": output_rel},
            "sampling": {
                "random_seed": random_seed,
                "manual_review_per_stratum": manual_review_per_stratum,
                "max_manual_review_excerpt_chars": max_excerpt_chars,
            },
            "dedup_audit": {
                "audit_all_multi_clusters": audit_all_multi,
                "mandatory_cluster_min_size": mandatory_min_size,
                "review_lower_ratio": lower_ratio,
                "inter_scan_mode": inter_scan_mode,
                "enable_indel_length_upper_bound": enable_bound,
            },
            "reporting": {
                "export_manual_review_bundles": export_manual_review,
            },
        },
        repo_root=tmp_repo,
    )


def _snapshot_tree(root: Path) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            raw = p.read_bytes()
            out[p.relative_to(root).as_posix()] = (
                len(raw),
                hashlib.sha256(raw).hexdigest(),
            )
    return out


# ---------------------------------------------------------------------------
# Nhóm 1 (03B): Hồi quy lỗi Step 02 `column_kinds`
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_kind", [["int"], {"kind": "int"}, None, "unknown_kind"])
def test_step02_column_kinds_rejects_unhashable_or_invalid_kinds_cleanly(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    bad_kind: Any,
) -> None:
    """Hồi quy 03B: `column_kinds` không phải str hợp lệ phải ném `invalid_table_schema`, CLI mã 1, bảo toàn bản cũ."""
    with pytest.raises(ReportExportError) as direct_exc:
        normalize_and_bind_table_schemas(
            {
                "t": PublicTableSchema(
                    expected_columns=("size",),
                    column_kinds={"size": bad_kind},
                )
            },
            normalized_tables_by_cf={"t.csv": "t.csv"},
        )
    assert direct_exc.value.error_code == "invalid_table_schema"

    publish_phase02_outputs(tmp_repo)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    stable_rel = "artifacts/reports/step02_colkinds_stable"
    stable_dir = tmp_repo / stable_rel

    def _valid_fake_runner(
        corpus: LoadedCorpus, cfg_arg: Any, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=_make_dummy_dedup_result(),
            tables={"t": pd.DataFrame({"size": [1]})},
            public_table_schemas={
                "t": PublicTableSchema(
                    expected_columns=("size",),
                    column_kinds={"size": "int"},
                )
            },
        )

    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {"dedup_audit": _valid_fake_runner},
    )
    rc_ok = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            stable_rel,
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_ok == 0
    prior_snapshot = _snapshot_tree(stable_dir)

    def _bad_kind_runner(
        corpus: LoadedCorpus, cfg_arg: Any, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=_make_dummy_dedup_result(),
            tables={"t": pd.DataFrame({"size": [1]})},
            public_table_schemas={
                "t": PublicTableSchema(
                    expected_columns=("size",),
                    column_kinds={"size": bad_kind},
                )
            },
        )

    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {"dedup_audit": _bad_kind_runner},
    )

    fresh_rel = "artifacts/reports/step02_colkinds_fresh_fail"
    rc_fresh = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            fresh_rel,
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    cap_fresh = capsys.readouterr()
    assert rc_fresh == 1
    assert "invalid_table_schema" in cap_fresh.err
    assert "Traceback" not in cap_fresh.out + cap_fresh.err
    assert not (tmp_repo / fresh_rel).exists()

    rc_force = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            stable_rel,
            "--modules",
            "dedup_audit",
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    cap_force = capsys.readouterr()
    assert rc_force == 1
    assert "invalid_table_schema" in cap_force.err
    assert "Traceback" not in cap_force.out + cap_force.err
    assert _snapshot_tree(stable_dir) == prior_snapshot


def test_step02_column_kinds_accepts_valid_int_kind() -> None:
    """Ca đối chứng hợp lệ cho `column_kinds={'size': 'int'}`."""
    bound = normalize_and_bind_table_schemas(
        {
            "t": PublicTableSchema(
                expected_columns=("size",),
                column_kinds={"size": "int"},
            )
        },
        normalized_tables_by_cf={"t.csv": "t.csv"},
    )
    assert bound["t.csv"].column_kinds["size"] == "int"


# ---------------------------------------------------------------------------
# Nhóm 2: Nội cụm & Histogram tổng hợp 70×2, 5×3, 1×4, 1×8 (77 cụm / 119 cặp)
# ---------------------------------------------------------------------------


def test_intra_cluster_small_hand_computed_and_baseline_shaped_histogram(
    tmp_repo: Path,
) -> None:
    """Kiểm toán 100% cặp nội cụm ở cả corpus nhỏ tính tay lẫn histogram 70×2 + 5×3 + 1×4 + 1×8."""
    cfg = _make_config(tmp_repo)

    # 1. Corpus nhỏ tính tay độc lập (1 exact size=3, 1 near size=2, 1 singleton)
    t_exact = "Ban tin nong nghiep vung dong bang song cuu long hom nay."
    t_near_a = "Thoi tiet khu vuc mien trung co mua rao va dong rai rac."
    t_near_b = "Thoi tiet khu vuc mien trung co mua rao va dong o vai noi."
    t_single = "Ban tin kinh te tai chinh quoc te buoi sang."
    small_records = [
        _build_processed_record(
            local_key="0001",
            cluster_id="dup_0001",
            cluster_size=3,
            match_type="exact",
            dedup_source_variant="original",
            original_text=t_exact,
        ),
        _build_processed_record(
            local_key="0002",
            cluster_id="dup_0001",
            cluster_size=3,
            match_type="exact",
            dedup_source_variant="original",
            original_text=t_exact,
        ),
        _build_processed_record(
            local_key="0003",
            cluster_id="dup_0001",
            cluster_size=3,
            match_type="exact",
            dedup_source_variant="original",
            original_text=t_exact,
        ),
        _build_processed_record(
            local_key="0004",
            cluster_id="dup_0002",
            cluster_size=2,
            match_type="near",
            dedup_source_variant="original",
            original_text=t_near_a,
        ),
        _build_processed_record(
            local_key="0005",
            cluster_id="dup_0002",
            cluster_size=2,
            match_type="near",
            dedup_source_variant="original",
            original_text=t_near_b,
        ),
        _build_processed_record(
            local_key="0006",
            cluster_id="dup_0003",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text=t_single,
        ),
    ]
    small_out = audit_deduplication(_build_loaded_corpus(small_records), cfg)
    assert small_out.result.total_multi_clusters == 2
    assert small_out.result.total_intra_cluster_pairs == 4  # 3 + 1
    assert small_out.result.mandatory_review_cluster_count == 2  # size=3 + near size=2
    assert list(small_out.cluster_audit_df["duplicate_cluster_id"]) == [
        "dup_0001",
        "dup_0002",
    ]
    row_1 = small_out.cluster_audit_df.iloc[0]
    assert row_1["pair_count"] == 3
    assert row_1["distinct_variant_count"] == 1
    assert row_1["min_indel_ratio"] == pytest.approx(1.0)
    assert row_1["direct_edge_density"] == pytest.approx(1.0)
    assert row_1["min_exact_shingle_jaccard"] == pytest.approx(1.0)
    assert bool(row_1["chaining_suspected"]) is False

    # 2. Histogram tổng hợp 70×2, 5×3, 1×4, 1×8 (tổng 77 cụm multi, 119 cặp) + 1 singleton
    hist_records: list[ProcessedRecord] = []
    rec_idx = 1
    cluster_idx = 1
    for size, count in ((2, 70), (3, 5), (4, 1), (8, 1)):
        for _ in range(count):
            cid = f"dup_{cluster_idx:04d}"
            cluster_idx += 1
            text = f"Ban tin tong hop ma so {cluster_idx:04d} voi noi dung khac biet ro ret."
            for _m in range(size):
                hist_records.append(
                    _build_processed_record(
                        local_key=f"h{rec_idx:05d}",
                        cluster_id=cid,
                        cluster_size=size,
                        match_type="exact",
                        dedup_source_variant="original",
                        original_text=text,
                    )
                )
                rec_idx += 1
    hist_records.append(
        _build_processed_record(
            local_key=f"h{rec_idx:05d}",
            cluster_id=f"dup_{cluster_idx:04d}",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text="Ban tin don le doc lap hoan toan khong trung voi bat ky cum nao.",
        )
    )
    hist_out = audit_deduplication(_build_loaded_corpus(hist_records), cfg)
    assert hist_out.result.total_multi_clusters == 77
    assert hist_out.result.total_intra_cluster_pairs == 119
    assert int(hist_out.cluster_audit_df["pair_count"].sum()) == 119


# ---------------------------------------------------------------------------
# Nhóm 3: Nối dây chuyền (Chaining)
# ---------------------------------------------------------------------------


def test_chaining_detection_vs_non_chaining_cluster(tmp_repo: Path) -> None:
    """Chứng minh A='a'*100, B='a'*90+'b'*10, C='a'*80+'b'*20 cho min=0.80, mean=2.60/3, density=2/3, chaining=True."""
    cfg = _make_config(tmp_repo)
    chain_a = "a" * 100
    chain_b = "a" * 90 + "b" * 10
    chain_c = "a" * 80 + "b" * 20

    tight_a = "x" * 100
    tight_b = "x" * 95 + "y" * 5
    tight_c = "x" * 92 + "y" * 8

    records = [
        _build_processed_record(
            local_key="c1",
            cluster_id="dup_0001",
            cluster_size=3,
            match_type="near",
            dedup_source_variant="original",
            original_text=chain_a,
        ),
        _build_processed_record(
            local_key="c2",
            cluster_id="dup_0001",
            cluster_size=3,
            match_type="near",
            dedup_source_variant="original",
            original_text=chain_b,
        ),
        _build_processed_record(
            local_key="c3",
            cluster_id="dup_0001",
            cluster_size=3,
            match_type="near",
            dedup_source_variant="original",
            original_text=chain_c,
        ),
        _build_processed_record(
            local_key="t1",
            cluster_id="dup_0002",
            cluster_size=3,
            match_type="near",
            dedup_source_variant="original",
            original_text=tight_a,
        ),
        _build_processed_record(
            local_key="t2",
            cluster_id="dup_0002",
            cluster_size=3,
            match_type="near",
            dedup_source_variant="original",
            original_text=tight_b,
        ),
        _build_processed_record(
            local_key="t3",
            cluster_id="dup_0002",
            cluster_size=3,
            match_type="near",
            dedup_source_variant="original",
            original_text=tight_c,
        ),
    ]

    out = audit_deduplication(_build_loaded_corpus(records, tau_verify=0.85), cfg)
    assert out.result.total_multi_clusters == 2
    assert out.result.chaining_suspected_cluster_count == 1

    c_row = out.cluster_audit_df.loc[
        out.cluster_audit_df["duplicate_cluster_id"] == "dup_0001"
    ].iloc[0]
    assert c_row["pair_count"] == 3
    assert c_row["min_indel_ratio"] == pytest.approx(0.80)
    assert c_row["mean_indel_ratio"] == pytest.approx(2.60 / 3.0)
    assert c_row["direct_edge_count"] == 2
    assert c_row["direct_edge_density"] == pytest.approx(2.0 / 3.0)
    assert bool(c_row["chaining_suspected"]) is True

    t_row = out.cluster_audit_df.loc[
        out.cluster_audit_df["duplicate_cluster_id"] == "dup_0002"
    ].iloc[0]
    assert t_row["direct_edge_count"] == 3
    assert t_row["direct_edge_density"] == pytest.approx(1.0)
    assert bool(t_row["chaining_suspected"]) is False


# ---------------------------------------------------------------------------
# Nhóm 4: Đo đúng text theo `dedup_source_variant`, dấu câu E/N, tiếng Việt & < k
# ---------------------------------------------------------------------------


def test_source_variant_selection_e_vs_n_vietnamese_short_and_independent_jaccard(
    tmp_repo: Path,
) -> None:
    """Đo đúng biến thể chọn, phân biệt E/N, tiếng Việt có dấu, chuỗi < k và nhánh Jaccard độc lập bound."""
    cfg = _make_config(tmp_repo, lower_ratio=0.75, enable_bound=True)

    # Bản ghi 1 chọn edited dù original cũng tồn tại; bản ghi 2 chọn original dù edited cũng tồn tại
    # Hai văn bản được chọn chỉ khác dấu câu: E khác nhau nhưng N (strip_punctuation=True) giống hệt!
    text_punct_a = "Hà Nội, Việt Nam: Bản tin thời sự!"
    text_punct_b = "Hà Nội Việt Nam Bản tin thời sự"
    unrelated_orig = "Chuỗi gốc hoàn toàn khác không được phép chọn cho bản ghi 1 vì variant là edited."
    unrelated_edit = "Chuỗi biên tập hoàn toàn khác không được phép chọn cho bản ghi 2 vì variant là original."

    # Cặp < k (độ dài 3 < k=5) -> shingle rỗng -> Jaccard = None
    short_a = "Abc"
    short_b = "Abd"

    records = [
        _build_processed_record(
            local_key="v1",
            cluster_id="dup_0001",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="edited",
            original_text=unrelated_orig,
            edited_text=text_punct_a,
        ),
        _build_processed_record(
            local_key="v2",
            cluster_id="dup_0002",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text=text_punct_b,
            edited_text=unrelated_edit,
        ),
        _build_processed_record(
            local_key="s1",
            cluster_id="dup_0003",
            cluster_size=2,
            match_type="near",
            dedup_source_variant="original",
            original_text=short_a,
        ),
        _build_processed_record(
            local_key="s2",
            cluster_id="dup_0003",
            cluster_size=2,
            match_type="near",
            dedup_source_variant="original",
            original_text=short_b,
        ),
    ]

    out = audit_deduplication(
        _build_loaded_corpus(records, shingle_size=5, strip_punctuation=True), cfg
    )
    # Kiểm tra cụm dup_0003 (chuỗi < k=5): union shingle rỗng -> min/mean jaccard phải là None/NaN
    s_row = out.cluster_audit_df.loc[
        out.cluster_audit_df["duplicate_cluster_id"] == "dup_0003"
    ].iloc[0]
    assert s_row["valid_jaccard_pair_count"] == 0
    assert pd.isna(s_row["min_exact_shingle_jaccard"])
    assert pd.isna(s_row["mean_exact_shingle_jaccard"])

    # Kiểm tra cặp liên cụm (dup_0001, dup_0002): dùng đúng text_punct_a vs text_punct_b
    e_a = normalize_for_exact_match(text_punct_a)
    e_b = normalize_for_exact_match(text_punct_b)
    n_a = normalize_for_near_match(text_punct_a, strip_punctuation=True)
    n_b = normalize_for_near_match(text_punct_b, strip_punctuation=True)
    assert e_a is not None and e_b is not None and n_a is not None and n_b is not None
    assert e_a != e_b
    assert n_a == n_b

    expected_ratio = float(fuzz.ratio(e_a, e_b, processor=None)) / 100.0
    sh_a = make_shingles(n_a, 5)
    sh_b = make_shingles(n_b, 5)
    expected_j = len(sh_a & sh_b) / len(sh_a | sh_b)
    assert expected_j == pytest.approx(1.0)
    assert compute_exact_shingle_jaccard(n_a, n_b, 5) == pytest.approx(1.0)

    assert len(out.missed_candidates_df) == 1
    hit = out.missed_candidates_df.iloc[0]
    assert hit["dedup_source_variant_a"] == "edited"
    assert hit["dedup_source_variant_b"] == "original"
    assert hit["rapidfuzz_indel_ratio"] == pytest.approx(expected_ratio)
    assert hit["exact_shingle_jaccard"] == pytest.approx(1.0)

    # Nhánh Jaccard độc lập với bound Indel: một cặp có Indel bound thấp (< 0.75) vẫn đo được Jaccard
    low_bound_n1 = "chinh sach nong nghiep moi tai dong bang"
    low_bound_n2 = "chinh sach nong nghiep moi tai dong bang mo rong sang nhieu tinh mien nui phia bac"
    assert indel_length_upper_bound(len(low_bound_n1), len(low_bound_n2)) < 0.75
    independent_j = compute_exact_shingle_jaccard(low_bound_n1, low_bound_n2, 5)
    assert independent_j is not None and independent_j > 0.0


# ---------------------------------------------------------------------------
# Nhóm 5: Biên dải (74, 75, 77, 85) & đổi động tau_verify/LSH/lower
# ---------------------------------------------------------------------------


def test_band_boundaries_74_75_77_85_and_dynamic_thresholds(tmp_repo: Path) -> None:
    """Kiểm tra biên 74 (ngoài), 75/77 (borderline), 85 (missed) và cấu hình ngưỡng động độc lập."""
    base = "a" * 100
    variants = [
        ("r100", "dup_0001", base),
        ("r074", "dup_0002", "a" * 74 + "b" * 26),
        ("r075", "dup_0003", "a" * 75 + "b" * 25),
        ("r077", "dup_0004", "a" * 77 + "b" * 23),
        ("r085", "dup_0005", "a" * 85 + "b" * 15),
    ]
    records = [
        _build_processed_record(
            local_key=lk,
            cluster_id=cid,
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text=txt,
        )
        for lk, cid, txt in variants
    ]
    corpus = _build_loaded_corpus(records, tau_verify=0.85, lsh_threshold=0.75)
    out = audit_deduplication(corpus, _make_config(tmp_repo, lower_ratio=0.75))

    pairs_with_base_borderline = {
        (r["duplicate_cluster_id_a"], r["duplicate_cluster_id_b"]): r[
            "rapidfuzz_indel_ratio"
        ]
        for _, r in out.borderline_pairs_df.iterrows()
        if "dup_0001" in (r["duplicate_cluster_id_a"], r["duplicate_cluster_id_b"])
    }
    pairs_with_base_missed = {
        (r["duplicate_cluster_id_a"], r["duplicate_cluster_id_b"]): r[
            "rapidfuzz_indel_ratio"
        ]
        for _, r in out.missed_candidates_df.iterrows()
        if "dup_0001" in (r["duplicate_cluster_id_a"], r["duplicate_cluster_id_b"])
    }

    assert ("dup_0001", "dup_0002") not in pairs_with_base_borderline
    assert ("dup_0001", "dup_0002") not in pairs_with_base_missed
    assert pairs_with_base_borderline[("dup_0001", "dup_0003")] == pytest.approx(0.75)
    assert pairs_with_base_borderline[("dup_0001", "dup_0004")] == pytest.approx(0.77)
    assert pairs_with_base_missed[("dup_0001", "dup_0005")] == pytest.approx(0.85)

    # Đổi động lower=0.76, lsh=0.70, tau=0.88 -> 0.75 bị loại, 0.77 & 0.85 đều rơi vào lower_band
    corpus_dyn = _build_loaded_corpus(records, tau_verify=0.88, lsh_threshold=0.70)
    out_dyn = audit_deduplication(corpus_dyn, _make_config(tmp_repo, lower_ratio=0.76))
    assert out_dyn.result.tau_verify_from_phase02 == 0.88
    assert out_dyn.result.lsh_threshold_from_phase02 == 0.70
    assert out_dyn.result.review_lower_bound == 0.76

    dyn_borderline_with_base = {
        (r["duplicate_cluster_id_a"], r["duplicate_cluster_id_b"])
        for _, r in out_dyn.borderline_pairs_df.iterrows()
        if "dup_0001" in (r["duplicate_cluster_id_a"], r["duplicate_cluster_id_b"])
    }
    assert ("dup_0001", "dup_0003") not in dyn_borderline_with_base
    assert ("dup_0001", "dup_0004") in dyn_borderline_with_base
    assert ("dup_0001", "dup_0005") in dyn_borderline_with_base


# ---------------------------------------------------------------------------
# Nhóm 6: Tiền tố 74/100 và chặn trên toán học Indel (60/100, 59/100, 0, âm)
# ---------------------------------------------------------------------------


def test_prefix_74_100_and_indel_upper_bound_edge_cases(tmp_repo: Path) -> None:
    """Kiểm chứng 74/100 (~0.8505747 >= 0.85), bound 60/100 == 0.75 không prune, 59/100 prune đúng."""
    assert indel_length_upper_bound(0, 0) == 0.0
    assert indel_length_upper_bound(0, 100) == 0.0
    assert indel_length_upper_bound(100, 0) == 0.0
    assert indel_length_upper_bound(60, 100) == pytest.approx(0.75)
    assert indel_length_upper_bound(74, 100) == pytest.approx(148.0 / 174.0)

    with pytest.raises(ValueError):
        indel_length_upper_bound(-1, 10)
    with pytest.raises(TypeError):
        indel_length_upper_bound(True, 10)  # type: ignore[arg-type]

    # Cặp tiền tố 74/100 -> 148/174 >= 0.85 -> nghi bỏ sót
    rec_74_100 = [
        _build_processed_record(
            local_key="p74",
            cluster_id="dup_0001",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text="a" * 74,
        ),
        _build_processed_record(
            local_key="p100",
            cluster_id="dup_0002",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text="a" * 100,
        ),
    ]
    out_74 = audit_deduplication(
        _build_loaded_corpus(rec_74_100),
        _make_config(tmp_repo, lower_ratio=0.75, enable_bound=True),
    )
    assert out_74.result.indel_pruned_pairs == 0
    assert out_74.result.computed_inter_pairs == 1
    assert out_74.result.suspected_missed_pair_count == 1
    assert out_74.missed_candidates_df.iloc[0][
        "rapidfuzz_indel_ratio"
    ] == pytest.approx(148.0 / 174.0)

    # Cặp 60/100 -> bound == 0.75 -> KHÔNG được prune, vào lower_band
    rec_60_100 = [
        _build_processed_record(
            local_key="p60",
            cluster_id="dup_0001",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text="a" * 60,
        ),
        _build_processed_record(
            local_key="p100",
            cluster_id="dup_0002",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text="a" * 100,
        ),
    ]
    out_60 = audit_deduplication(
        _build_loaded_corpus(rec_60_100),
        _make_config(tmp_repo, lower_ratio=0.75, enable_bound=True),
    )
    assert out_60.result.indel_pruned_pairs == 0
    assert out_60.result.computed_inter_pairs == 1
    assert out_60.result.lower_band_pair_count == 1

    # Cặp 59/100 -> bound = 118/159 < 0.75 -> prune khi bật bound, tính khi tắt bound
    rec_59_100 = [
        _build_processed_record(
            local_key="p59",
            cluster_id="dup_0001",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text="a" * 59,
        ),
        _build_processed_record(
            local_key="p100",
            cluster_id="dup_0002",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text="a" * 100,
        ),
    ]
    out_59_on = audit_deduplication(
        _build_loaded_corpus(rec_59_100),
        _make_config(tmp_repo, lower_ratio=0.75, enable_bound=True),
    )
    out_59_off = audit_deduplication(
        _build_loaded_corpus(rec_59_100),
        _make_config(tmp_repo, lower_ratio=0.75, enable_bound=False),
    )
    assert out_59_on.result.indel_pruned_pairs == 1
    assert out_59_on.result.computed_inter_pairs == 0
    assert out_59_off.result.indel_pruned_pairs == 0
    assert out_59_off.result.computed_inter_pairs == 1
    assert out_59_off.result.lower_band_pair_count == 0


# ---------------------------------------------------------------------------
# Nhóm 7: Đối chứng vét cạn (Brute-force scalar equivalence)
# ---------------------------------------------------------------------------


def test_intercluster_pruning_matches_brute_force_scalar_loop(tmp_repo: Path) -> None:
    """Đối chứng bật/tắt bound ở `exact_full` với vòng lặp scalar độc lập không prune."""
    texts_by_cluster = [
        (
            "dup_0001",
            "exact",
            ["ban tin nong nghiep vung dong bang song cuu long 2026."] * 2,
        ),
        (
            "dup_0002",
            "near",
            [
                "thoi su giao thong quoc lo bac nam ngay thu hai.",
                "thoi su giao thong quoc lo bac nam ngay thu ba.",
            ],
        ),
        (
            "dup_0003",
            "unique",
            ["ban tin nong nghiep vung dong bang song cuu long 2025."],
        ),
        ("dup_0004", "unique", ["thoi su giao thong quoc lo bac nam ngay thu tu."]),
        ("dup_0005", "unique", ["ngan"]),
        (
            "dup_0006",
            "unique",
            ["ban tin van hoa nghe thuat truyen thong ba mien bac trung nam."],
        ),
        (
            "dup_0007",
            "unique",
            ["ban tin van hoa nghe thuat truyen thong ba mien bac trung."],
        ),
        (
            "dup_0008",
            "unique",
            [
                "mot ban tin rat dai ve phat trien ha tang nang luong tai tao va chuyen doi so quoc gia."
            ],
        ),
    ]
    records: list[ProcessedRecord] = []
    idx = 1
    for cid, mtype, txt_list in texts_by_cluster:
        for txt in txt_list:
            records.append(
                _build_processed_record(
                    local_key=f"bf{idx:03d}",
                    cluster_id=cid,
                    cluster_size=len(txt_list),
                    match_type=mtype,
                    dedup_source_variant="original",
                    original_text=txt,
                )
            )
            idx += 1

    corpus = _build_loaded_corpus(records, tau_verify=0.85)
    out_pruned = audit_deduplication(
        corpus, _make_config(tmp_repo, lower_ratio=0.75, enable_bound=True)
    )
    out_unpruned = audit_deduplication(
        corpus, _make_config(tmp_repo, lower_ratio=0.75, enable_bound=False)
    )

    # Vòng lặp scalar độc lập trên các đại diện (cluster_id, exact_text_hash)
    rep_map: dict[tuple[str, str], ProcessedRecord] = {}
    for rec in sorted(records, key=lambda r: r.record_id):
        assert rec.exact_text_hash is not None
        rep_map.setdefault((rec.duplicate_cluster_id, rec.exact_text_hash), rec)
    reps = sorted(
        rep_map.values(),
        key=lambda r: (r.duplicate_cluster_id, r.exact_text_hash or "", r.record_id),
    )

    bf_borderline: dict[tuple[str, str, str, str], tuple[float, float | None]] = {}
    bf_missed: dict[tuple[str, str, str, str], tuple[float, float | None]] = {}
    total_cross = 0
    for i in range(len(reps)):
        for j in range(i + 1, len(reps)):
            if reps[i].duplicate_cluster_id == reps[j].duplicate_cluster_id:
                continue
            total_cross += 1
            e_a = normalize_for_exact_match(reps[i].original_text) or ""
            e_b = normalize_for_exact_match(reps[j].original_text) or ""
            n_a = (
                normalize_for_near_match(reps[i].original_text, strip_punctuation=True)
                or ""
            )
            n_b = (
                normalize_for_near_match(reps[j].original_text, strip_punctuation=True)
                or ""
            )
            ratio = float(fuzz.ratio(e_a, e_b, processor=None)) / 100.0
            jacc = compute_exact_shingle_jaccard(n_a, n_b, 5)
            key = (
                reps[i].duplicate_cluster_id,
                reps[i].exact_text_hash or "",
                reps[j].duplicate_cluster_id,
                reps[j].exact_text_hash or "",
            )
            if ratio >= 0.85:
                bf_missed[key] = (ratio, jacc)
            elif ratio >= 0.75:
                bf_borderline[key] = (ratio, jacc)

    def _df_to_map(
        df: pd.DataFrame,
    ) -> dict[tuple[str, str, str, str], tuple[float, float | None]]:
        res: dict[tuple[str, str, str, str], tuple[float, float | None]] = {}
        for _, row in df.iterrows():
            k = (
                row["duplicate_cluster_id_a"],
                row["exact_text_hash_a"],
                row["duplicate_cluster_id_b"],
                row["exact_text_hash_b"],
            )
            j_val = (
                None
                if pd.isna(row["exact_shingle_jaccard"])
                else float(row["exact_shingle_jaccard"])
            )
            res[k] = (float(row["rapidfuzz_indel_ratio"]), j_val)
        return res

    assert out_pruned.result.theoretical_inter_pairs == total_cross
    assert out_pruned.result.indel_pruned_pairs > 0
    assert (
        out_pruned.result.indel_pruned_pairs + out_pruned.result.computed_inter_pairs
        == out_pruned.result.theoretical_inter_pairs
    )
    assert out_unpruned.result.indel_pruned_pairs == 0
    assert out_unpruned.result.computed_inter_pairs == total_cross

    assert _df_to_map(out_pruned.borderline_pairs_df) == _df_to_map(
        out_unpruned.borderline_pairs_df
    )
    assert _df_to_map(out_pruned.missed_candidates_df) == _df_to_map(
        out_unpruned.missed_candidates_df
    )
    assert set(_df_to_map(out_pruned.borderline_pairs_df)) == set(bf_borderline)
    assert set(_df_to_map(out_pruned.missed_candidates_df)) == set(bf_missed)
    for k, (r_val, j_val) in bf_missed.items():
        got_r, got_j = _df_to_map(out_pruned.missed_candidates_df)[k]
        assert got_r == pytest.approx(r_val)
        if j_val is None:
            assert got_j is None
        else:
            assert got_j == pytest.approx(j_val)


# ---------------------------------------------------------------------------
# Nhóm 8: Cụm near nhiều biến thể [2, 1, 1] -> V=4, C=3, P=5
# ---------------------------------------------------------------------------


def test_near_cluster_retains_all_distinct_exact_hashes_and_detects_via_y(
    tmp_repo: Path,
) -> None:
    """Cụm near [X, X, Y] + Z1 + Z2 -> nội cụm 3 cặp, liên cụm V=4, C=3, P=5; chỉ Y khớp Z1."""
    text_x = ("x" * 30) + ("m" * 70)
    text_y = ("x" * 15) + ("m" * 70) + ("y" * 15)
    text_z1 = ("m" * 70) + ("y" * 30)
    text_z2 = "Ban tin du bao thoi tiet bien dong va canh bao bao lon."

    assert float(fuzz.ratio(text_x, text_y, processor=None)) / 100.0 >= 0.85
    assert float(fuzz.ratio(text_y, text_z1, processor=None)) / 100.0 >= 0.85
    assert float(fuzz.ratio(text_x, text_z1, processor=None)) / 100.0 < 0.75

    records = [
        _build_processed_record(
            local_key="n1",
            cluster_id="dup_0001",
            cluster_size=3,
            match_type="near",
            dedup_source_variant="original",
            original_text=text_x,
        ),
        _build_processed_record(
            local_key="n2",
            cluster_id="dup_0001",
            cluster_size=3,
            match_type="near",
            dedup_source_variant="original",
            original_text=text_x,
        ),
        _build_processed_record(
            local_key="n3",
            cluster_id="dup_0001",
            cluster_size=3,
            match_type="near",
            dedup_source_variant="original",
            original_text=text_y,
        ),
        _build_processed_record(
            local_key="z1",
            cluster_id="dup_0002",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text=text_z1,
        ),
        _build_processed_record(
            local_key="z2",
            cluster_id="dup_0003",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text=text_z2,
        ),
    ]

    out = audit_deduplication(_build_loaded_corpus(records), _make_config(tmp_repo))
    assert out.result.total_multi_clusters == 1
    assert out.result.total_intra_cluster_pairs == 3
    assert out.result.intercluster_variant_count == 4
    assert out.result.intercluster_cluster_count == 3
    assert out.result.theoretical_inter_pairs == 5
    assert out.result.suspected_missed_pair_count == 1

    hit = out.missed_candidates_df.iloc[0]
    assert hit["duplicate_cluster_id_a"] == "dup_0001"
    assert hit["duplicate_cluster_id_b"] == "dup_0002"
    assert hit["rep_record_id_a"] == "rec_n3"
    assert hit["rep_record_id_b"] == "rec_z1"

    # Không có cặp nội cụm lọt sang liên cụm và không có cặp đảo chiều
    for df in (out.borderline_pairs_df, out.missed_candidates_df):
        for _, row in df.iterrows():
            assert row["duplicate_cluster_id_a"] != row["duplicate_cluster_id_b"]
            assert row["duplicate_cluster_id_a"] < row["duplicate_cluster_id_b"]


# ---------------------------------------------------------------------------
# Nhóm 9: Thiếu dữ liệu, chuỗi E rỗng, không có cụm multi, P=0
# ---------------------------------------------------------------------------


def test_missing_data_empty_e_and_zero_inter_pairs(tmp_repo: Path) -> None:
    """Singleton none, chuỗi E rỗng 1/2 phía, 0 cụm multi và P=0 phải trả 0/None, không NaN/Inf hoặc trùng giả."""
    cfg = _make_config(tmp_repo)

    # 1. Chỉ gồm singleton 'none' + hai bản ghi chỉ có ký tự vô hình (E == "")
    rec_none = _build_processed_record(
        local_key="m1",
        cluster_id="dup_0001",
        cluster_size=1,
        match_type="unique",
        dedup_source_variant="none",
        original_text=None,
        edited_text=None,
    )
    rec_empty_e1 = _build_processed_record(
        local_key="m2",
        cluster_id="dup_0002",
        cluster_size=1,
        match_type="unique",
        dedup_source_variant="original",
        original_text="\u200b\u00ad",
    )
    rec_empty_e2 = _build_processed_record(
        local_key="m3",
        cluster_id="dup_0003",
        cluster_size=1,
        match_type="unique",
        dedup_source_variant="original",
        original_text="\u200b\ufeff",
    )
    out_empty = audit_deduplication(
        _build_loaded_corpus([rec_none, rec_empty_e1, rec_empty_e2]), cfg
    )
    assert out_empty.result.total_multi_clusters == 0
    assert out_empty.result.total_intra_cluster_pairs == 0
    assert out_empty.result.intercluster_variant_count == 0
    assert out_empty.result.intercluster_cluster_count == 0
    assert out_empty.result.theoretical_inter_pairs == 0
    assert out_empty.result.inter_coverage_ratio is None
    assert out_empty.result.lower_band_pair_count == 0
    assert out_empty.result.suspected_missed_pair_count == 0
    assert len(out_empty.cluster_audit_df) == 0
    assert (
        out_empty.cluster_audit_df.attrs["dedup_audit_meta"][
            "excluded_empty_exact_count"
        ]
        == 2
    )

    # 2. Cụm exact đơn độc (1 cụm -> P = 0) + kiểm tra CSV xuất khi P=0
    rec_only_c1 = _build_processed_record(
        local_key="o1",
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="exact",
        dedup_source_variant="original",
        original_text="Ban tin duy nhat trong kho gia lap.",
    )
    rec_only_c2 = _build_processed_record(
        local_key="o2",
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="exact",
        dedup_source_variant="original",
        original_text="Ban tin duy nhat trong kho gia lap.",
    )
    out_one_cluster = audit_deduplication(
        _build_loaded_corpus([rec_only_c1, rec_only_c2]), cfg
    )
    assert out_one_cluster.result.total_multi_clusters == 1
    assert out_one_cluster.result.intercluster_variant_count == 1
    assert out_one_cluster.result.intercluster_cluster_count == 1
    assert out_one_cluster.result.theoretical_inter_pairs == 0
    assert out_one_cluster.result.inter_coverage_ratio is None


# ---------------------------------------------------------------------------
# Nhóm 10: Dữ liệu sai & cấu hình trái yêu cầu Step 03
# ---------------------------------------------------------------------------


def test_invalid_contracts_and_configs_fail_with_controlled_error_codes(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Sai size/type/hash/variant/summary/threshold hoặc tắt full audit -> đúng mã lỗi, CLI 1, không tạo output."""
    base_rec_a = _build_processed_record(
        local_key="bad01",
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="exact",
        dedup_source_variant="original",
        original_text="Ban tin kiem tra hop dong du lieu so 01.",
    )
    base_rec_b = _build_processed_record(
        local_key="bad02",
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="exact",
        dedup_source_variant="original",
        original_text="Ban tin kiem tra hop dong du lieu so 01.",
    )
    valid_cfg = _make_config(tmp_repo)

    # 1. Sai cluster_size
    bad_size_b = base_rec_b.model_copy(update={"duplicate_cluster_size": 3})
    with pytest.raises(DedupAuditError) as exc_sz:
        audit_deduplication(_build_loaded_corpus([base_rec_a, bad_size_b]), valid_cfg)
    assert exc_sz.value.error_code == "cluster_size_mismatch"

    # 2. Sai match_type (exact nhưng 2 hash khác nhau)
    bad_type_b = _build_processed_record(
        local_key="bad02",
        cluster_id="dup_0001",
        cluster_size=2,
        match_type="exact",
        dedup_source_variant="original",
        original_text="Ban tin kiem tra hop dong du lieu so 02 khac han.",
    )
    with pytest.raises(DedupAuditError) as exc_mt:
        audit_deduplication(_build_loaded_corpus([base_rec_a, bad_type_b]), valid_cfg)
    assert exc_mt.value.error_code == "cluster_match_type_inconsistent"

    # 3. Sai exact_text_hash
    bad_hash_a = base_rec_a.model_copy(update={"exact_text_hash": "0" * 64})
    with pytest.raises(DedupAuditError) as exc_hs:
        audit_deduplication(_build_loaded_corpus([bad_hash_a, base_rec_b]), valid_cfg)
    assert exc_hs.value.error_code == "exact_text_hash_mismatch"

    # 4. Sai text của dedup_source_variant (edited bị None nhưng vẫn gán variant='edited')
    bad_var = base_rec_a.model_copy(
        update={
            "duplicate_cluster_id": "dup_0099",
            "duplicate_cluster_size": 1,
            "duplicate_match_type": "unique",
            "dedup_source_variant": "edited",
            "edited_text": None,
        }
    )
    with pytest.raises(DedupAuditError) as exc_var:
        audit_deduplication(_build_loaded_corpus([bad_var]), valid_cfg)
    assert exc_var.value.error_code == "missing_dedup_source_text"

    # 5. Sai summary.deduplication
    wrong_summary = DedupSummary(
        total_clusters=9,
        singleton_clusters=9,
        exact_clusters=0,
        near_clusters=0,
        records_in_multi_clusters=0,
        empty_or_unusable_records=0,
        cluster_size_histogram={"1": 9},
    )
    with pytest.raises(DedupAuditError) as exc_sum:
        audit_deduplication(
            _build_loaded_corpus(
                [base_rec_a, base_rec_b], dedup_summary_override=wrong_summary
            ),
            valid_cfg,
        )
    assert exc_sum.value.error_code == "summary_dedup_mismatch"

    # 6. Sai threshold (lower >= tau_verify)
    with pytest.raises(DedupAuditError) as exc_thr:
        audit_deduplication(
            _build_loaded_corpus([base_rec_a, base_rec_b], tau_verify=0.75),
            _make_config(tmp_repo, lower_ratio=0.75),
        )
    assert exc_thr.value.error_code == "invalid_dedup_thresholds"

    # 7. audit_all_multi_clusters=False và mandatory_cluster_min_size=4
    with pytest.raises(DedupAuditError) as exc_full:
        audit_deduplication(
            _build_loaded_corpus([base_rec_a, base_rec_b]),
            _make_config(tmp_repo, audit_all_multi=False),
        )
    assert exc_full.value.error_code == "audit_all_multi_clusters_required"

    with pytest.raises(DedupAuditError) as exc_minsz:
        audit_deduplication(
            _build_loaded_corpus([base_rec_a, base_rec_b]),
            _make_config(tmp_repo, mandatory_min_size=4),
        )
    assert exc_minsz.value.error_code == "invalid_mandatory_cluster_min_size"

    # 8. Qua CLI thật khi exact_text_hash bị hỏng -> exit 1, không tạo output
    publish_phase02_outputs(tmp_repo, [bad_hash_a, base_rec_b])
    bad_out_rel = "artifacts/reports/bad_hash_cli"
    rc = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--output-dir",
            bad_out_rel,
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    cap = capsys.readouterr()
    assert rc == 1
    assert "exact_text_hash_mismatch" in cap.err
    assert "Traceback" not in cap.out + cap.err
    assert not (tmp_repo / bad_out_rel).exists()


# ---------------------------------------------------------------------------
# Nhóm 11: Lấy mẫu human review, bất biến thứ tự & chế độ `sampled`
# ---------------------------------------------------------------------------


def test_sampling_quotas_order_invariance_and_sampled_inter_scan_mode(
    tmp_repo: Path,
) -> None:
    """Kiểm tra hợp bắt buộc (giao + near size 2, không áp trần), quota 15/20/30, đảo thứ tự & sampled mode."""
    records: list[ProcessedRecord] = []
    # 1. Cụm near size=4 (vừa size>=3 vừa near -> không đếm trùng) + near size=2
    records.extend(
        [
            _build_processed_record(
                local_key=f"m4_{i}",
                cluster_id="dup_0001",
                cluster_size=4,
                match_type="near",
                dedup_source_variant="original",
                original_text=f"Ban tin near bon thanh vien bien the so {i} de kiem thu.",
            )
            for i in range(4)
        ]
    )
    records.extend(
        [
            _build_processed_record(
                local_key="m2n_0",
                cluster_id="dup_0002",
                cluster_size=2,
                match_type="near",
                dedup_source_variant="original",
                original_text="Ban tin near hai thanh vien phien ban mot thu nghiem.",
            ),
            _build_processed_record(
                local_key="m2n_1",
                cluster_id="dup_0002",
                cluster_size=2,
                match_type="near",
                dedup_source_variant="original",
                original_text="Ban tin near hai thanh vien phien ban hai thu nghiem.",
            ),
        ]
    )
    # 2. 20 cụm exact size=2 (đủ để test quota bổ sung 15)
    for k in range(20):
        cid = f"dup_{k + 3:04d}"
        txt = f"Cum exact size hai so {k:02d} voi do dai khac nhau " + (
            "x" * (k * 3 + 5)
        )
        for m in range(2):
            records.append(
                _build_processed_record(
                    local_key=f"e2_{k:02d}_{m}",
                    cluster_id=cid,
                    cluster_size=2,
                    match_type="exact",
                    dedup_source_variant="original",
                    original_text=txt,
                )
            )

    # 3. Các singleton tạo >30 cặp >=0.85 và >20 cặp [0.75, 0.85) với anchor
    anchor_str = "a" * 100
    records.append(
        _build_processed_record(
            local_key="anc",
            cluster_id="dup_0100",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text=anchor_str,
        )
    )
    # 35 cặp missed với anchor (đặt cụm có chữ cái cuối khác nhau tránh trộn) -> sẽ có rất nhiều cặp >=0.85 giữa chúng nữa
    for idx in range(10):
        # "a"*90 + pad khác nhau nhẹ để ratio >= 0.85 với nhau -> 10*9/2 + 10 = 55 cặp missed!
        txt = ("a" * 90) + chr(ord("b") + idx) * 10
        records.append(
            _build_processed_record(
                local_key=f"ms_{idx:02d}",
                cluster_id=f"dup_{101 + idx:04d}",
                cluster_size=1,
                match_type="unique",
                dedup_source_variant="original",
                original_text=txt,
            )
        )
    # Thêm nhóm borderline [0.75, 0.85) với anchor: "a"*77 + char*23 -> với anchor có ratio=0.77, với nhau có 0.77? Không, đổi thành các cặp rời rạc
    for idx in range(24):
        base_b = f"nhom{idx:02d}_" + ("m" * 90)
        near_b = f"nhom{idx:02d}_" + ("m" * 70) + ("n" * 20)
        records.append(
            _build_processed_record(
                local_key=f"bl_a_{idx:02d}",
                cluster_id=f"dup_{200 + idx * 2:04d}",
                cluster_size=1,
                match_type="unique",
                dedup_source_variant="original",
                original_text=base_b,
            )
        )
        records.append(
            _build_processed_record(
                local_key=f"bl_b_{idx:02d}",
                cluster_id=f"dup_{201 + idx * 2:04d}",
                cluster_size=1,
                match_type="unique",
                dedup_source_variant="original",
                original_text=near_b,
            )
        )

    cfg = _make_config(tmp_repo, random_seed=42, manual_review_per_stratum=15)
    out_fwd = audit_deduplication(_build_loaded_corpus(records), cfg)
    out_rev = audit_deduplication(_build_loaded_corpus(list(reversed(records))), cfg)

    assert (
        out_fwd.result.mandatory_review_cluster_count == 2
    )  # dup_0001 + dup_0002 (union duy nhất)
    assert out_fwd.result.suspected_missed_pair_count > INTER_MISSED_MAX_REVIEW_PAIRS
    assert out_fwd.result.lower_band_pair_count > INTER_LOWER_BAND_MAX_REVIEW_PAIRS

    # Hai DataFrame phát hiện không bị cắt bởi hạn mức rà soát
    assert (
        len(out_fwd.missed_candidates_df) == out_fwd.result.suspected_missed_pair_count
    )
    assert len(out_fwd.borderline_pairs_df) == out_fwd.result.lower_band_pair_count

    mand_df = out_fwd.manual_review_tables["dedup_mandatory_clusters"]
    assert (
        len(mand_df.loc[mand_df["review_group"] == "mandatory"]) == 7
    )  # C(4,2) + C(2,2)
    assert len(mand_df.loc[mand_df["review_group"] == "supplementary"]) == 15

    inter_rev_df = out_fwd.manual_review_tables["dedup_intercluster_review"]
    missed_sel = inter_rev_df.loc[inter_rev_df["stratum"].str.startswith("missed_")]
    lower_sel = inter_rev_df.loc[inter_rev_df["stratum"].str.startswith("borderline_")]
    assert len(missed_sel) == INTER_MISSED_MAX_REVIEW_PAIRS
    assert len(lower_sel) == INTER_LOWER_BAND_MAX_REVIEW_PAIRS

    # Đảo thứ tự bản ghi đầu vào giữ nguyên lựa chọn phiếu & kết quả
    assert out_fwd.result == out_rev.result
    pd.testing.assert_frame_equal(
        out_fwd.manual_review_tables["dedup_mandatory_clusters"],
        out_rev.manual_review_tables["dedup_mandatory_clusters"],
    )
    pd.testing.assert_frame_equal(
        out_fwd.manual_review_tables["dedup_intercluster_review"],
        out_rev.manual_review_tables["dedup_intercluster_review"],
    )

    # Tôn trọng hạn mức nhỏ hơn khi manual_review_per_stratum=4
    out_small_quota = audit_deduplication(
        _build_loaded_corpus(records),
        _make_config(tmp_repo, random_seed=42, manual_review_per_stratum=4),
    )
    mand_small = out_small_quota.manual_review_tables["dedup_mandatory_clusters"]
    assert len(mand_small.loc[mand_small["review_group"] == "supplementary"]) == 4

    # Chế độ `sampled` trên corpus có P > 10_000 (150 cụm -> P = 11_175)
    sampled_records = [
        _build_processed_record(
            local_key=f"smp_{i:04d}",
            cluster_id=f"dup_{i + 1:04d}",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text=f"Van ban tong hop thu {i:04d} dung cho kiem thu che do sampled.",
        )
        for i in range(150)
    ]
    cfg_sampled = _make_config(
        tmp_repo, inter_scan_mode="sampled", random_seed=42, enable_bound=True
    )
    out_s1 = audit_deduplication(_build_loaded_corpus(sampled_records), cfg_sampled)
    out_s2 = audit_deduplication(
        _build_loaded_corpus(list(reversed(sampled_records))), cfg_sampled
    )
    expected_p = (150 * 149) // 2
    assert out_s1.result.theoretical_inter_pairs == expected_p
    assert out_s1.result.inter_scan_mode == "sampled"
    assert (
        out_s1.result.indel_pruned_pairs + out_s1.result.computed_inter_pairs
        == DEFAULT_SAMPLED_INTER_PAIR_BUDGET
    )
    assert out_s1.result.inter_coverage_ratio == pytest.approx(
        DEFAULT_SAMPLED_INTER_PAIR_BUDGET / expected_p
    )
    assert out_s1.result == out_s2.result


# ---------------------------------------------------------------------------
# Nhóm 12: Bảo vệ dữ liệu, sentinel, title='Audio', tắt manual_review & bảng 0 dòng
# ---------------------------------------------------------------------------


def test_sentinel_protection_excerpt_limit_audio_title_and_manual_review_toggles(
    tmp_repo: Path,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Sentinel chỉ có trong manual_review/ (cắt đúng hạn mức), không rò rỉ ra bảng công khai/JSON/manifest/CLI; title='Audio' vẫn pass."""
    secret_title = "Audio"
    secret_text = "SECRET_TRANSCRIPT_SENTINEL_999 " + ("noi dung dai " * 30)
    secret_key = "SECRETKEY999"

    records = [
        _build_processed_record(
            local_key=secret_key,
            cluster_id="dup_0001",
            cluster_size=2,
            match_type="exact",
            dedup_source_variant="original",
            original_text=secret_text,
            title=secret_title,
        ),
        _build_processed_record(
            local_key="norm002",
            cluster_id="dup_0001",
            cluster_size=2,
            match_type="exact",
            dedup_source_variant="original",
            original_text=secret_text,
            title="Ban tin binh thuong",
        ),
        _build_processed_record(
            local_key="norm003",
            cluster_id="dup_0002",
            cluster_size=1,
            match_type="unique",
            dedup_source_variant="original",
            original_text="Ban tin doc lap hoan toan khac biet khong lien quan.",
            title="Ban tin thu ba",
        ),
    ]
    # Bắt buộc manual review (exact size=2 chỉ vào supplementary khi mandatory_min_size=3 -> cả 2 vẫn có)
    publish_phase02_outputs(tmp_repo, records)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    excerpt_cap_cfg = tmp_repo / "configs" / "excerpt_cap.local.yaml"
    excerpt_cap_cfg.write_text(
        "sampling:\n  max_manual_review_excerpt_chars: 60\n", encoding="utf-8"
    )
    out_on_rel = "artifacts/reports/sentinel_on"
    rc_on = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(excerpt_cap_cfg),
            "--output-dir",
            out_on_rel,
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    cap_on = capsys.readouterr()
    assert rc_on == 0
    for sentinel in ("SECRET_TRANSCRIPT_SENTINEL_999", secret_key):
        assert sentinel not in cap_on.out + cap_on.err

    out_on_dir = tmp_repo / out_on_rel
    for public_file in (
        out_on_dir / "eda_summary.json",
        out_on_dir / "run_metadata.json",
        out_on_dir / "eda_manifest.json",
        out_on_dir / "tables" / "dedup_multi_clusters.csv",
        out_on_dir / "tables" / "dedup_intercluster_summary.csv",
    ):
        txt = public_file.read_text(encoding="utf-8")
        assert "SECRET_TRANSCRIPT_SENTINEL_999" not in txt
        assert secret_key not in txt
        assert "Audio" not in txt

    mr_mand_path = out_on_dir / "manual_review" / "dedup_mandatory_clusters.csv"
    assert mr_mand_path.is_file()
    mr_df = pd.read_csv(mr_mand_path)
    assert len(mr_df) == 1
    assert len(str(mr_df.iloc[0]["excerpt_a"])) <= 60
    assert "SECRET_TRANSCRIPT_SENTINEL_999" in str(mr_df.iloc[0]["excerpt_a"])
    # Không có cặp liên cụm -> không tạo tệp rỗng trong manual_review/
    assert not (out_on_dir / "manual_review" / "dedup_intercluster_review.csv").exists()

    # Khi tắt export_manual_review_bundles -> không tạo thư mục manual_review/
    mr_off_cfg = tmp_repo / "configs" / "mr_off.local.yaml"
    mr_off_cfg.write_text(
        "reporting:\n  export_manual_review_bundles: false\n", encoding="utf-8"
    )
    out_off_rel = "artifacts/reports/sentinel_off"
    rc_off = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(mr_off_cfg),
            "--output-dir",
            out_off_rel,
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_off == 0
    assert not (tmp_repo / out_off_rel / "manual_review").exists()


# ---------------------------------------------------------------------------
# Nhóm 13: Tích hợp E2E qua CLI thật trên repo giả
# ---------------------------------------------------------------------------


def _sync_sample_records_for_dedup(
    raw_sample: Sequence[ProcessedRecord],
) -> list[ProcessedRecord]:
    """Dựng lại bản ghi từ mẫu synthetic sao cho `exact_text_hash` khớp SHA-256 của `E` theo Phase 02."""
    synced: list[ProcessedRecord] = []
    for rec in raw_sample:
        synced.append(
            _build_processed_record(
                local_key=rec.local_key,
                cluster_id=rec.duplicate_cluster_id,
                cluster_size=rec.duplicate_cluster_size,
                match_type=rec.duplicate_match_type,
                dedup_source_variant=rec.dedup_source_variant,
                original_text=rec.original_text,
                edited_text=rec.edited_text,
                title=rec.title,
            )
        )
    return synced


def test_e2e_cli_gate2_integration_real_loader_runner_and_publisher(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    load_synthetic_sample: Callable[[], list[ProcessedRecord]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Chạy CLI thật `--modules dedup_audit --output-dir artifacts/reports/eda_gate2_dedup` với 1 lần load & 7 artifact."""
    sample = _sync_sample_records_for_dedup(load_synthetic_sample())
    # Bổ sung 1 cụm near size=3 (chaining) + 1 cặp liên cụm nghi bỏ sót để tạo đủ cả 2 file manual_review
    sample.extend(
        [
            _build_processed_record(
                local_key="e2e_c1",
                cluster_id="dup_0010",
                cluster_size=3,
                match_type="near",
                dedup_source_variant="original",
                original_text="a" * 100,
            ),
            _build_processed_record(
                local_key="e2e_c2",
                cluster_id="dup_0010",
                cluster_size=3,
                match_type="near",
                dedup_source_variant="original",
                original_text="a" * 90 + "b" * 10,
            ),
            _build_processed_record(
                local_key="e2e_c3",
                cluster_id="dup_0010",
                cluster_size=3,
                match_type="near",
                dedup_source_variant="original",
                original_text="a" * 80 + "b" * 20,
            ),
            _build_processed_record(
                local_key="e2e_m1",
                cluster_id="dup_0011",
                cluster_size=1,
                match_type="unique",
                dedup_source_variant="original",
                original_text="a" * 86 + "b" * 14,
            ),
        ]
    )
    publish_phase02_outputs(tmp_repo, sample)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    real_loader = pipeline_mod.load_verified_corpus
    real_audit = pipeline_mod.audit_deduplication
    call_counts = {"loader": 0, "audit": 0}

    def _spy_loader(*args: Any, **kwargs: Any) -> LoadedCorpus:
        call_counts["loader"] += 1
        return real_loader(*args, **kwargs)

    def _spy_audit(*args: Any, **kwargs: Any) -> DedupAuditOutput:
        call_counts["audit"] += 1
        return real_audit(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "load_verified_corpus", _spy_loader)
    monkeypatch.setattr(pipeline_mod, "audit_deduplication", _spy_audit)

    out_rel = "artifacts/reports/eda_gate2_dedup"
    rc = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "dedup_audit",
            "--output-dir",
            out_rel,
        ],
        repo_root=tmp_repo,
    )
    cap = capsys.readouterr()
    assert rc == 0
    assert "[PARTIAL-RUN]" in cap.out
    assert call_counts == {"loader": 1, "audit": 1}

    out_dir = tmp_repo / out_rel
    actual_rel_files = {
        p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file()
    }
    expected_7_files = {
        "tables/dedup_multi_clusters.csv",
        "tables/dedup_intercluster_summary.csv",
        "manual_review/dedup_mandatory_clusters.csv",
        "manual_review/dedup_intercluster_review.csv",
        "eda_summary.json",
        "run_metadata.json",
        "eda_manifest.json",
    }
    assert actual_rel_files == expected_7_files

    summary_raw = (out_dir / "eda_summary.json").read_text(encoding="utf-8")
    meta_raw = (out_dir / "run_metadata.json").read_text(encoding="utf-8")
    manifest_raw = (out_dir / "eda_manifest.json").read_text(encoding="utf-8")

    schema_dict = json.loads(
        (REAL_REPO_ROOT / "schemas" / "eda_report.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema_dict).validate(json.loads(summary_raw))

    summary = EdaSummaryReport.model_validate_json(summary_raw)
    meta = RunMetadata.model_validate_json(meta_raw)
    manifest = EdaOutputManifest.model_validate_json(manifest_raw)

    assert summary.technical_status == TechnicalStatus.PARTIAL
    assert summary.review_status == ReviewStatus.PENDING_HUMAN_REVIEW
    assert len(summary.module_executions) == 8
    assert (
        tuple(r.module_name for r in summary.module_executions)
        == CANONICAL_ANALYSIS_MODULES
    )
    by_name = {r.module_name: r for r in summary.module_executions}
    assert by_name["dedup_audit"].status == ModuleRunState.COMPLETED
    assert by_name["dedup_audit"].duration_sec is not None
    assert by_name["category_audit"].status == ModuleRunState.SKIPPED
    assert by_name["category_audit"].duration_sec is None
    assert by_name["category_audit"].reason == "excluded_by_project_scope"
    assert by_name["category_audit"].resource_fingerprints == {}
    assert summary.category_audit is None
    for other_mod in (
        "corpus_stats",
        "transcript_stats",
        "token_analysis",
        "audio_stats",
        "asr_analysis",
        "topic_discovery",
    ):
        assert by_name[other_mod].status == ModuleRunState.NOT_RUN
        assert getattr(summary, other_mod) is None

    # Đối chiếu DedupAuditResult khớp với 2 CSV đọc lại từ đĩa
    clusters_csv = pd.read_csv(out_dir / "tables" / "dedup_multi_clusters.csv")
    summary_csv = pd.read_csv(out_dir / "tables" / "dedup_intercluster_summary.csv")
    assert len(summary_csv) == 1
    assert summary.dedup_audit is not None
    res = summary.dedup_audit
    s_row = summary_csv.iloc[0]
    assert len(clusters_csv) == res.total_multi_clusters
    assert int(clusters_csv["pair_count"].sum()) == res.total_intra_cluster_pairs
    assert (
        int(clusters_csv["chaining_suspected"].sum())
        == res.chaining_suspected_cluster_count
    )
    assert (
        int(clusters_csv["is_mandatory_review"].sum())
        == res.mandatory_review_cluster_count
    )
    assert int(s_row["theoretical_inter_pairs"]) == res.theoretical_inter_pairs
    assert int(s_row["indel_pruned_pairs"]) == res.indel_pruned_pairs
    assert int(s_row["computed_inter_pairs"]) == res.computed_inter_pairs
    assert int(s_row["lower_band_pair_count"]) == res.lower_band_pair_count
    assert int(s_row["suspected_missed_pair_count"]) == res.suspected_missed_pair_count

    # Checksum & byte size khớp đĩa và manifest không tự liệt kê
    by_rel = {item.relative_path: item for item in manifest.artifacts}
    assert MANIFEST_FILENAME not in by_rel
    assert set(by_rel) == expected_7_files - {MANIFEST_FILENAME}
    for rel_path, item in by_rel.items():
        disk_bytes = (out_dir / rel_path).read_bytes()
        assert len(disk_bytes) == item.bytes
        assert hashlib.sha256(disk_bytes).hexdigest() == item.sha256
    assert (
        by_rel["manual_review/dedup_mandatory_clusters.csv"].sensitivity
        == "local_only_sensitive"
    )
    assert (
        by_rel["manual_review/dedup_intercluster_review.csv"].sensitivity
        == "local_only_sensitive"
    )
    assert by_rel["tables/dedup_multi_clusters.csv"].sensitivity == "public_aggregate"
    assert meta.run_id == summary.run_id == manifest.run_id


# ---------------------------------------------------------------------------
# Nhóm 14: Hồi quy CLI (7/1/category_audit, dry-run, chặn eda_v1/trial/ghi đè)
# ---------------------------------------------------------------------------


def test_cli_step03_regression_validate_dry_run_and_guards(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    load_synthetic_sample: Callable[[], list[ProcessedRecord]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Kiểm tra validate-config (7/registry động), dry-run không gọi runner, chặn category_audit/lặp cờ/eda_v1/trial/ghi đè."""
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    registry = pipeline_mod._build_module_registry()
    assert "dedup_audit" in registry and callable(registry["dedup_audit"])
    assert "category_audit" not in registry
    assert set(registry) <= set(pipeline_mod.ACTIVE_ANALYSIS_MODULES)
    registered = [
        name for name in pipeline_mod.ACTIVE_ANALYSIS_MODULES if name in registry
    ]
    cfg = load_analysis_config(base_cfg_path, repo_root=tmp_repo)
    enabled = set(cfg.enabled_modules.enabled_names())
    planned = [name for name in registered if name in enabled]
    assert "dedup_audit" in planned

    assert (
        cli_eda.main(
            ["--config", str(base_cfg_path), "--validate-config"], repo_root=tmp_repo
        )
        == 0
    )
    val_cap = capsys.readouterr()
    assert (
        f"active_scope_modules={len(pipeline_mod.ACTIVE_ANALYSIS_MODULES)},"
        in val_cap.out
    )
    assert f"registered_runners={len(registered)}," in val_cap.out
    assert f"excluded_scope={list(pipeline_mod.EXCLUDED_SCOPE_MODULES)}," in val_cap.out

    sample = _sync_sample_records_for_dedup(load_synthetic_sample())
    publish_phase02_outputs(tmp_repo, sample)
    audit_calls = 0
    real_audit = pipeline_mod.audit_deduplication

    def _spy_audit(*args: Any, **kwargs: Any) -> DedupAuditOutput:
        nonlocal audit_calls
        audit_calls += 1
        return real_audit(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "audit_deduplication", _spy_audit)

    assert (
        cli_eda.main(["--config", str(base_cfg_path), "--dry-run"], repo_root=tmp_repo)
        == 0
    )
    dry_cap = capsys.readouterr()
    reg_text = ", ".join(registered) if registered else "none"
    plan_text = ", ".join(planned) if planned else "none"
    assert f"registered_runners=[{reg_text}]," in dry_cap.out
    assert f"planned_modules=[{plan_text}]," in dry_cap.out
    assert audit_calls == 0
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()

    # Chặn category_audit, lặp cờ --modules, eda_v1
    for bad_argv in (
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "category_audit",
            "--output-dir",
            "artifacts/reports/reg_cat",
        ],
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "dedup_audit",
            "--modules",
            "dedup_audit",
            "--output-dir",
            "artifacts/reports/reg_rep",
        ],
        ["--config", str(base_cfg_path), "--modules", "dedup_audit"],
    ):
        assert cli_eda.main(bad_argv, repo_root=tmp_repo) == 2
        capsys.readouterr()

    # Chặn trial khi chưa bật --allow-trial-input
    publish_phase02_outputs(
        tmp_repo,
        sample[:3],
        is_trial_run=True,
        interim_dir_rel="data/interim/trial",
        processed_dir_rel="data/processed/trial",
    )
    trial_cfg = tmp_repo / "configs" / "trial_reg.local.yaml"
    trial_cfg.write_text(
        (
            "paths:\n"
            "  processed_summary_path: data/processed/trial/preprocessing_summary.json\n"
            "  processed_records_path: data/processed/trial/records_v1.jsonl\n"
            "  interim_meta_path: data/interim/trial/records_interim.meta.json\n"
            "  output_dir: artifacts/reports/reg_trial\n"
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
                "dedup_audit",
            ],
            repo_root=tmp_repo,
        )
        == 1
    )
    capsys.readouterr()

    # Ghi đè thiếu --force-overwrite bị từ chối và bảo toàn bộ cũ
    publish_phase02_outputs(tmp_repo, sample)
    out_rel = "artifacts/reports/reg_overwrite"
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                out_rel,
                "--modules",
                "dedup_audit",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    capsys.readouterr()
    snap_before = _snapshot_tree(tmp_repo / out_rel)

    rc_no_force = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            out_rel,
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    cap_no_force = capsys.readouterr()
    assert rc_no_force == 1
    assert "output_already_accepted" in cap_no_force.err
    assert _snapshot_tree(tmp_repo / out_rel) == snap_before


# ---------------------------------------------------------------------------
# Nhóm 15 (Step 03 Rev 01): Tương thích đa runner (3 runner) & ranh giới lỗi runner
# ---------------------------------------------------------------------------


def test_cli_step03_dry_run_and_validate_compatible_with_three_runners(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    load_synthetic_sample: Callable[[], list[ProcessedRecord]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Mô phỏng registry có 3 runner (corpus_stats, transcript_stats, dedup_audit) cho validate-config và dry-run."""
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    real_registry = pipeline_mod._build_module_registry()
    assert "dedup_audit" in real_registry and callable(real_registry["dedup_audit"])
    real_dedup_runner = real_registry["dedup_audit"]

    def _never_called_corpus(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        raise AssertionError("corpus_stats double must not run during dry-run")

    def _never_called_transcript(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        raise AssertionError("transcript_stats double must not run during dry-run")

    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "transcript_stats": _never_called_transcript,
            "dedup_audit": real_dedup_runner,
            "corpus_stats": _never_called_corpus,
        },
    )

    sample = _sync_sample_records_for_dedup(load_synthetic_sample())
    publish_phase02_outputs(tmp_repo, sample)
    audit_calls = 0
    real_audit = pipeline_mod.audit_deduplication

    def _spy_audit(*args: Any, **kwargs: Any) -> DedupAuditOutput:
        nonlocal audit_calls
        audit_calls += 1
        return real_audit(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "audit_deduplication", _spy_audit)

    # Trường hợp 1: cả 3 runner đều bật trong analysis.example.yaml
    sim_registry = pipeline_mod._build_module_registry()
    assert set(sim_registry) <= set(pipeline_mod.ACTIVE_ANALYSIS_MODULES)
    expected_registered = [
        name for name in pipeline_mod.ACTIVE_ANALYSIS_MODULES if name in sim_registry
    ]
    assert expected_registered == ["corpus_stats", "transcript_stats", "dedup_audit"]

    cfg_all = load_analysis_config(base_cfg_path, repo_root=tmp_repo)
    enabled_all = set(cfg_all.enabled_modules.enabled_names())
    expected_planned_all = [n for n in expected_registered if n in enabled_all]
    assert expected_planned_all == ["corpus_stats", "transcript_stats", "dedup_audit"]

    assert (
        cli_eda.main(
            ["--config", str(base_cfg_path), "--validate-config"], repo_root=tmp_repo
        )
        == 0
    )
    val_all = capsys.readouterr()
    assert (
        f"active_scope_modules={len(pipeline_mod.ACTIVE_ANALYSIS_MODULES)},"
        in val_all.out
    )
    assert f"registered_runners={len(expected_registered)}," in val_all.out
    assert f"excluded_scope={list(pipeline_mod.EXCLUDED_SCOPE_MODULES)}," in val_all.out

    assert (
        cli_eda.main(["--config", str(base_cfg_path), "--dry-run"], repo_root=tmp_repo)
        == 0
    )
    dry_all = capsys.readouterr()
    assert f"registered_runners=[{', '.join(expected_registered)}]," in dry_all.out
    assert f"planned_modules=[{', '.join(expected_planned_all)}]," in dry_all.out
    assert audit_calls == 0
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()

    # Trường hợp 2: tắt transcript_stats qua local config tạm -> registered=3, planned=[corpus_stats, dedup_audit]
    disable_cfg = tmp_repo / "configs" / "disable_transcript.local.yaml"
    disable_cfg.write_text(
        "enabled_modules:\n  transcript_stats: false\n",
        encoding="utf-8",
    )
    cfg_partial = load_analysis_config(
        base_cfg_path,
        local_config_path=disable_cfg,
        auto_discover_local=False,
        repo_root=tmp_repo,
    )
    enabled_partial = set(cfg_partial.enabled_modules.enabled_names())
    expected_planned_partial = [n for n in expected_registered if n in enabled_partial]
    assert expected_planned_partial == ["corpus_stats", "dedup_audit"]

    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(disable_cfg),
                "--validate-config",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    val_part = capsys.readouterr()
    assert f"registered_runners={len(expected_registered)}," in val_part.out

    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(disable_cfg),
                "--dry-run",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    dry_part = capsys.readouterr()
    assert f"registered_runners=[{', '.join(expected_registered)}]," in dry_part.out
    assert f"planned_modules=[{', '.join(expected_planned_partial)}]," in dry_part.out
    assert audit_calls == 0
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()


def test_runner_exception_boundary_sanitizes_errors_and_preserves_outputs(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    load_synthetic_sample: Callable[[], list[ProcessedRecord]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Ranh giới runner chặn PipelineExecutionError/RuntimeError/DedupAuditError lạ, giữ KeyboardInterrupt=130 và bảo toàn bản cũ."""
    SENTINEL_MSG = "SYNTHETIC_PRIVATE_TITLE_X91"
    SENTINEL_CODE = "SYNTHETIC_PRIVATE_CODE_Z82"

    sample = _sync_sample_records_for_dedup(load_synthetic_sample())
    publish_phase02_outputs(tmp_repo, sample)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    # Tạo một bản xuất hợp lệ trước để kiểm tra bảo toàn byte-for-byte khi chạy --force-overwrite mà runner lỗi
    existing_rel = "artifacts/reports/boundary_existing"
    existing_dir = tmp_repo / existing_rel
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                existing_rel,
                "--modules",
                "dedup_audit",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    capsys.readouterr()
    snap_existing = _snapshot_tree(existing_dir)

    error_cases: list[tuple[str, str, BaseException, str, tuple[str, ...]]] = [
        (
            "pee_exit0_msg",
            "dedup_audit",
            PipelineExecutionError("test_error", SENTINEL_MSG, exit_code=0),
            "module_execution_failed",
            (SENTINEL_MSG, "test_error"),
        ),
        (
            "pee_exit0_code",
            "dedup_audit",
            PipelineExecutionError(
                SENTINEL_CODE, "clean synthetic message", exit_code=0
            ),
            "module_execution_failed",
            (SENTINEL_CODE, "clean synthetic message"),
        ),
        (
            "pee_default_exit",
            "dedup_audit",
            PipelineExecutionError("custom_code", SENTINEL_MSG),
            "module_execution_failed",
            (SENTINEL_MSG, "custom_code"),
        ),
        (
            "runtime_error",
            "dedup_audit",
            RuntimeError(SENTINEL_MSG),
            "module_execution_failed",
            (SENTINEL_MSG,),
        ),
        (
            "dedup_unknown_code",
            "dedup_audit",
            DedupAuditError(f"unknown_{SENTINEL_CODE}", SENTINEL_MSG),
            "module_execution_failed",
            (SENTINEL_CODE, SENTINEL_MSG),
        ),
        (
            "dedup_allowed_code_with_sentinel_msg",
            "dedup_audit",
            DedupAuditError("exact_text_hash_mismatch", SENTINEL_MSG),
            "exact_text_hash_mismatch",
            (SENTINEL_MSG,),
        ),
        (
            "non_dedup_runner_raises_dedup_error",
            "corpus_stats",
            DedupAuditError("exact_text_hash_mismatch", SENTINEL_MSG),
            "module_execution_failed",
            ("exact_text_hash_mismatch", SENTINEL_MSG),
        ),
    ]

    for (
        case_name,
        target_module,
        exc_to_raise,
        expected_code,
        forbidden_tokens,
    ) in error_cases:

        def _make_raising_runner(err: BaseException) -> Any:
            def _raising_runner(
                corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
            ) -> ModuleRunOutput:
                raise err

            return _raising_runner

        with monkeypatch.context() as m:
            m.setattr(
                pipeline_mod,
                "_build_module_registry",
                lambda err=exc_to_raise, mod=target_module: {
                    mod: _make_raising_runner(err)
                },
            )

            fresh_rel = f"artifacts/reports/boundary_fresh_{case_name}"
            rc_fresh = cli_eda.main(
                [
                    "--config",
                    str(base_cfg_path),
                    "--output-dir",
                    fresh_rel,
                    "--modules",
                    target_module,
                ],
                repo_root=tmp_repo,
            )
            cap_fresh = capsys.readouterr()
            assert rc_fresh == 1, f"{case_name} fresh rc={rc_fresh}"
            assert expected_code in cap_fresh.err, case_name
            combined_fresh = cap_fresh.out + cap_fresh.err
            assert "Traceback" not in combined_fresh, case_name
            for token in forbidden_tokens:
                assert token not in combined_fresh, f"{case_name} leaked {token}"
            assert not (tmp_repo / fresh_rel).exists(), case_name

            rc_force = cli_eda.main(
                [
                    "--config",
                    str(base_cfg_path),
                    "--output-dir",
                    existing_rel,
                    "--modules",
                    target_module,
                    "--force-overwrite",
                ],
                repo_root=tmp_repo,
            )
            cap_force = capsys.readouterr()
            assert rc_force == 1, f"{case_name} force rc={rc_force}"
            assert expected_code in cap_force.err, case_name
            combined_force = cap_force.out + cap_force.err
            assert "Traceback" not in combined_force, case_name
            for token in forbidden_tokens:
                assert token not in combined_force, f"{case_name} force leaked {token}"
            assert _snapshot_tree(existing_dir) == snap_existing, case_name

    # KeyboardInterrupt trong runner phải giữ mã 130 và không làm hỏng bản cũ
    with monkeypatch.context() as m:

        def _interrupt_runner(
            corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
        ) -> ModuleRunOutput:
            raise KeyboardInterrupt

        m.setattr(
            pipeline_mod,
            "_build_module_registry",
            lambda: {"dedup_audit": _interrupt_runner},
        )
        fresh_kbi = "artifacts/reports/boundary_fresh_kbi"
        rc_kbi = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                fresh_kbi,
                "--modules",
                "dedup_audit",
            ],
            repo_root=tmp_repo,
        )
        cap_kbi = capsys.readouterr()
        assert rc_kbi == 130
        assert "Traceback" not in cap_kbi.out + cap_kbi.err
        assert not (tmp_repo / fresh_kbi).exists()

        rc_kbi_force = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                existing_rel,
                "--modules",
                "dedup_audit",
                "--force-overwrite",
            ],
            repo_root=tmp_repo,
        )
        cap_kbi_force = capsys.readouterr()
        assert rc_kbi_force == 130
        assert "Traceback" not in cap_kbi_force.out + cap_kbi_force.err
        assert _snapshot_tree(existing_dir) == snap_existing

    # Đường chạy dedup_audit thật (không monkeypatch registry) khi exact_text_hash bị hỏng -> exact_text_hash_mismatch, CLI 1
    bad_sample = list(sample)
    bad_sample[0] = bad_sample[0].model_copy(
        update={
            "exact_text_hash": "0" * 64,
            "original_text": f"Ban tin hong hash voi {SENTINEL_MSG}",
            "title": SENTINEL_MSG,
        }
    )
    publish_phase02_outputs(tmp_repo, bad_sample)
    fresh_real = "artifacts/reports/boundary_real_bad_hash"
    rc_real = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            fresh_real,
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    cap_real = capsys.readouterr()
    assert rc_real == 1
    assert "exact_text_hash_mismatch" in cap_real.err
    assert SENTINEL_MSG not in cap_real.out + cap_real.err
    assert "Traceback" not in cap_real.out + cap_real.err
    assert not (tmp_repo / fresh_real).exists()

    rc_real_force = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            existing_rel,
            "--modules",
            "dedup_audit",
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    cap_real_force = capsys.readouterr()
    assert rc_real_force == 1
    assert "exact_text_hash_mismatch" in cap_real_force.err
    assert SENTINEL_MSG not in cap_real_force.out + cap_real_force.err
    assert "Traceback" not in cap_real_force.out + cap_real_force.err
    assert _snapshot_tree(existing_dir) == snap_existing
