"""Kiểm thử điều phối pipeline, lựa chọn module, CLI Step 02 (Rev 01) và tích hợp E2E tổng hợp."""

from __future__ import annotations

import builtins
import hashlib
import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from jsonschema import Draft202012Validator

import vov_data_analysis.pipeline as pipeline_mod
from scripts import run_eda as cli_eda
from vov_data_analysis.config import REPO_ROOT as REAL_REPO_ROOT
from vov_data_analysis.config import AnalysisConfig, load_analysis_config
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.pipeline import (
    ACTIVE_ANALYSIS_MODULES,
    EXCLUDED_SCOPE_MODULES,
    ModuleRunOutput,
    PipelineSelectionError,
    run_eda_pipeline,
)
from vov_data_analysis.report import PublicTableSchema
from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    CorpusStatsResult,
    DedupAuditResult,
    DistributionSummary,
    EdaOutputManifest,
    EdaSummaryReport,
    ModuleRunState,
    ReviewStatus,
    RunMetadata,
    TechnicalStatus,
    TranscriptStatsResult,
)
from vov_data_preprocessing.schemas import QualityFlag

HEX_1 = "1" * 64
HEX_2 = "2" * 64


def _synthetic_dist(base: float = 10.0) -> DistributionSummary:
    return DistributionSummary(
        count=8,
        mean=base + 5.0,
        std=2.0,
        min=base,
        p10=base + 1.0,
        p25=base + 2.0,
        p50=base + 5.0,
        p75=base + 8.0,
        p90=base + 9.0,
        p95=base + 9.5,
        p99=base + 9.9,
        max=base + 10.0,
        iqr=6.0,
    )


def _synthetic_corpus_result(
    total_records: int, total_clusters: int
) -> CorpusStatsResult:
    return CorpusStatsResult(
        total_records=total_records,
        total_clusters=total_clusters,
        modality_presence_counts={"111": total_records},
        text_usability_by_audio_counts={"both_usable__audio_true": total_records},
        collector_status_counts={"original": {"ok": total_records}},
        quality_flag_counts={QualityFlag.MISSING_AUDIO: 0},
        quality_flag_cluster_counts={QualityFlag.MISSING_AUDIO: 0},
        too_short_unique_count=0,
        high_non_vn_unique_count=0,
        unique_anomaly_union_count=0,
        eligibility_counts={"eda_usable": total_records},
        modality_coverage_ratios={"has_audio": 1.0},
    )


def _synthetic_transcript_result() -> TranscriptStatsResult:
    return TranscriptStatsResult(
        original_char_stats=_synthetic_dist(20.0),
        edited_char_stats=_synthetic_dist(18.0),
        original_word_stats=_synthetic_dist(5.0),
        edited_word_stats=_synthetic_dist(4.0),
        cluster_rep_char_stats=_synthetic_dist(19.0),
        cluster_rep_word_stats=_synthetic_dist(4.0),
        word_segmentation_mode="whitespace",
        outlier_record_count=0,
    )


def _synthetic_dedup_result() -> DedupAuditResult:
    return DedupAuditResult(
        tau_verify_from_phase02=0.85,
        lsh_threshold_from_phase02=0.75,
        review_lower_bound=0.75,
        total_multi_clusters=1,
        total_intra_cluster_pairs=1,
        chaining_suspected_cluster_count=0,
        mandatory_review_cluster_count=1,
        intercluster_variant_count=4,
        intercluster_cluster_count=3,
        theoretical_inter_pairs=6,
        indel_pruned_pairs=4,
        computed_inter_pairs=2,
        inter_scan_mode="exact_full",
        inter_coverage_ratio=1.0,
        lower_band_pair_count=0,
        suspected_missed_pair_count=0,
    )


def _snapshot_tree_hashes(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_module_scope_partition_and_production_registry_invariants() -> None:
    """Chứng minh 7 active + 1 excluded rời nhau, hợp 8 tên và registry thật tuân thủ phạm vi."""
    active_set = set(ACTIVE_ANALYSIS_MODULES)
    excluded_set = set(EXCLUDED_SCOPE_MODULES)
    canonical_set = set(CANONICAL_ANALYSIS_MODULES)

    assert len(ACTIVE_ANALYSIS_MODULES) == 7
    assert len(EXCLUDED_SCOPE_MODULES) == 1
    assert active_set.isdisjoint(excluded_set)
    assert active_set | excluded_set == canonical_set
    assert EXCLUDED_SCOPE_MODULES == ("category_audit",)

    raw_registry = pipeline_mod._build_module_registry()
    assert set(raw_registry).issubset(active_set)
    assert "category_audit" not in raw_registry
    for runner in raw_registry.values():
        assert callable(runner)


def test_default_yaml_never_opens_collector_manifest_across_all_modes(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """YAML mặc định vẫn bật `category_audit: true` nhưng mọi mode đều tuyệt đối không đọc `manifest.jsonl`."""
    publish_phase02_outputs(tmp_repo)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    cfg = load_analysis_config(
        base_cfg_path,
        cli_overrides={"paths": {"output_dir": "artifacts/reports/no_manifest_run"}},
        repo_root=tmp_repo,
    )
    assert "category_audit" in cfg.enabled_modules.enabled_names()
    assert cfg.category_audit.probe_manifest_visible_cells is True
    assert not (tmp_repo / "vov_data_collector" / "data" / "manifest.jsonl").exists()

    def _assert_not_manifest(path_obj: Any) -> None:
        text = str(path_obj).replace("\\", "/").casefold()
        if "manifest.jsonl" in text or "vov_data_collector" in text:
            raise AssertionError(f"Forbidden access to collector manifest path: {text}")

    real_builtin_open = builtins.open
    real_path_open = Path.open
    real_read_text = Path.read_text
    real_read_bytes = Path.read_bytes

    def _trapped_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        _assert_not_manifest(file)
        return real_builtin_open(file, *args, **kwargs)

    def _trapped_path_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        _assert_not_manifest(self)
        return real_path_open(self, *args, **kwargs)

    def _trapped_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        _assert_not_manifest(self)
        return real_read_text(self, *args, **kwargs)

    def _trapped_read_bytes(self: Path, *args: Any, **kwargs: Any) -> bytes:
        _assert_not_manifest(self)
        return real_read_bytes(self, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _trapped_open)
    monkeypatch.setattr(Path, "open", _trapped_path_open)
    monkeypatch.setattr(Path, "read_text", _trapped_read_text)
    monkeypatch.setattr(Path, "read_bytes", _trapped_read_bytes)

    assert (
        cli_eda.main(
            ["--config", str(base_cfg_path), "--validate-config"], repo_root=tmp_repo
        )
        == 0
    )
    assert (
        cli_eda.main(
            ["--config", str(base_cfg_path), "--verify-inputs"], repo_root=tmp_repo
        )
        == 0
    )
    assert (
        cli_eda.main(["--config", str(base_cfg_path), "--dry-run"], repo_root=tmp_repo)
        == 0
    )

    def _corpus_runner(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=_synthetic_corpus_result(
                len(df), corpus.summary_report.deduplication.total_clusters
            ),
            tables={"corpus_summary": pd.DataFrame({"total_records": [len(df)]})},
        )

    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {"corpus_stats": _corpus_runner},
    )
    res = run_eda_pipeline(cfg, modules=("corpus_stats",), repo_root=tmp_repo)
    assert res.executed_modules == ("corpus_stats",)
    assert res.skipped_modules == ("category_audit",)


def test_fail_fast_module_selection_and_cli_validation_before_io(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Tên module sai/loại/chưa nối, registry rỗng, `report_only` hoặc đích `eda_v1` phải lỗi trước I/O."""
    shutil.rmtree(tmp_repo / "data")
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    cfg_partial = load_analysis_config(
        base_cfg_path,
        cli_overrides={"paths": {"output_dir": "artifacts/reports/partial_test"}},
        repo_root=tmp_repo,
    )
    cfg_eda_v1 = load_analysis_config(base_cfg_path, repo_root=tmp_repo)

    loader_calls = 0
    runner_calls = 0
    publisher_calls = 0

    def _spy_loader(*args: Any, **kwargs: Any) -> Any:
        nonlocal loader_calls
        loader_calls += 1
        raise AssertionError("load_verified_corpus must not be called")

    def _spy_publisher(*args: Any, **kwargs: Any) -> Any:
        nonlocal publisher_calls
        publisher_calls += 1
        raise AssertionError("publish_partial_outputs must not be called")

    monkeypatch.setattr(pipeline_mod, "load_verified_corpus", _spy_loader)
    monkeypatch.setattr(pipeline_mod, "publish_partial_outputs", _spy_publisher)

    # Chủ động mô phỏng registry rỗng để test này vẫn ổn định ngay cả khi Step 03+ nối thêm runner.
    monkeypatch.setattr(pipeline_mod, "_build_module_registry", dict)

    with pytest.raises(PipelineSelectionError) as empty_reg_exc:
        run_eda_pipeline(cfg_partial, repo_root=tmp_repo)
    assert empty_reg_exc.value.error_code == "no_runnable_modules"
    assert empty_reg_exc.value.exit_code == 2

    for bad_cli in (
        ["--config", str(base_cfg_path), "--modules", "category_audit"],
        ["--config", str(base_cfg_path), "--modules", "unknown_mod"],
        ["--config", str(base_cfg_path), "--modules", "dedup_audit"],
        ["--config", str(base_cfg_path), "--modules", "corpus_stats"],
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            "artifacts/reports/p1",
            "--modules",
            "dedup_audit",
        ],
    ):
        rc = cli_eda.main(bad_cli, repo_root=tmp_repo)
        capsys.readouterr()
        assert rc == 2

    def _dummy_runner(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        nonlocal runner_calls
        runner_calls += 1
        raise AssertionError("runner must not run on invalid selection")

    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {"corpus_stats": _dummy_runner, "category_audit": _dummy_runner},
    )

    for bad_modules, expected_code in (
        ([], "empty_module_selection"),
        (["category_audit"], "excluded_module_requested"),
        (["unknown_mod"], "unknown_module_requested"),
        (["dedup_audit"], "unimplemented_module_requested"),
        (["corpus_stats", "corpus_stats"], "duplicate_module_requested"),
        (["corpus_stats", "unknown_mod"], "unknown_module_requested"),
        (["corpus_stats", "category_audit"], "excluded_module_requested"),
        (["corpus_stats", "dedup_audit"], "unimplemented_module_requested"),
    ):
        with pytest.raises(PipelineSelectionError) as sel_exc:
            run_eda_pipeline(cfg_partial, modules=bad_modules, repo_root=tmp_repo)
        assert sel_exc.value.error_code == expected_code
        assert sel_exc.value.exit_code == 2

    with pytest.raises(PipelineSelectionError):
        run_eda_pipeline(cfg_partial, modules="corpus_stats", repo_root=tmp_repo)

    with pytest.raises(PipelineSelectionError) as ro_exc:
        run_eda_pipeline(cfg_partial, report_only=True, repo_root=tmp_repo)
    assert ro_exc.value.error_code == "missing_from_artifacts"
    assert ro_exc.value.exit_code == 2

    with pytest.raises(PipelineSelectionError) as unexp_fa_exc:
        run_eda_pipeline(
            cfg_partial,
            report_only=False,
            from_artifacts="artifacts/reports/src",
            repo_root=tmp_repo,
        )
    assert unexp_fa_exc.value.error_code == "unexpected_from_artifacts"
    assert unexp_fa_exc.value.exit_code == 2

    with pytest.raises(PipelineSelectionError) as v1_exc:
        run_eda_pipeline(cfg_eda_v1, modules=["corpus_stats"], repo_root=tmp_repo)
    assert v1_exc.value.error_code == "reserved_partial_output_dir"
    assert (
        cli_eda.main(
            ["--config", str(base_cfg_path), "--modules", "corpus_stats"],
            repo_root=tmp_repo,
        )
        == 2
    )
    capsys.readouterr()

    assert loader_calls == 0
    assert runner_calls == 0
    assert publisher_calls == 0
    assert not (tmp_repo / "artifacts" / "reports" / "partial_test").exists()
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()


def test_cli_flags_modes_and_trial_gating(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    load_synthetic_sample: Callable[[], list[Any]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Kiểm tra `--help`, `--validate-config`, `--verify-inputs`, `--dry-run`, xung đột cờ và trial gating."""
    proc = subprocess.run(
        [sys.executable, "scripts/run_eda.py", "--help"],
        cwd=str(REAL_REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    for expected_flag in (
        "--validate-config",
        "--verify-inputs",
        "--dry-run",
        "--modules",
        "--force-overwrite",
        "--allow-trial-input",
    ):
        assert expected_flag in proc.stdout

    sample = load_synthetic_sample()[:3]
    publish_phase02_outputs(
        tmp_repo,
        sample,
        is_trial_run=True,
        interim_dir_rel="data/interim/trial",
        processed_dir_rel="data/processed/trial",
    )
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    trial_local = tmp_repo / "configs" / "trial.local.yaml"
    trial_local.write_text(
        (
            "paths:\n"
            "  processed_summary_path: data/processed/trial/preprocessing_summary.json\n"
            "  processed_records_path: data/processed/trial/records_v1.jsonl\n"
            "  interim_meta_path: data/interim/trial/records_interim.meta.json\n"
            "  output_dir: artifacts/reports/trial_run\n"
        ),
        encoding="utf-8",
    )

    # Đối chiếu thông tin hiển thị khớp với registry thực tế tại thời điểm chạy
    live_active = pipeline_mod._get_active_module_registry()
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(trial_local),
                "--validate-config",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    live_val_cap = capsys.readouterr()
    assert "[VALIDATE-CONFIG]" in live_val_cap.out
    assert f"registered_runners={len(live_active)}" in live_val_cap.out
    assert "active_scope_modules=7" in live_val_cap.out

    # Kiểm thử trạng thái 0 runner dưới registry rỗng được kiểm soát
    monkeypatch.setattr(pipeline_mod, "_build_module_registry", dict)
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(trial_local),
                "--validate-config",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    val_cap = capsys.readouterr()
    assert "registered_runners=0" in val_cap.out

    # `--dry-run` với trial=True bị chặn mặc định (exit 1), mở khi có `--allow-trial-input` (exit 0)
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(trial_local),
                "--dry-run",
            ],
            repo_root=tmp_repo,
        )
        == 1
    )
    capsys.readouterr()

    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(trial_local),
                "--dry-run",
                "--allow-trial-input",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    dry_cap = capsys.readouterr()
    assert "[DRY-RUN]" in dry_cap.out
    assert "registered_runners=[none]" in dry_cap.out
    assert not (tmp_repo / "artifacts" / "reports" / "trial_run").exists()

    for invalid_argv in (
        [],
        ["--config", str(base_cfg_path), "--report-only"],
        ["--config", str(base_cfg_path), "--from-artifacts", "artifacts/reports/src"],
        [
            "--config",
            str(base_cfg_path),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/src",
            "--modules",
            "corpus_stats",
        ],
        [
            "--config",
            str(base_cfg_path),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/src",
            "--dry-run",
        ],
        ["--config", str(base_cfg_path), "--validate-config", "--force-overwrite"],
        ["--config", str(base_cfg_path), "--verify-inputs", "--force-overwrite"],
        ["--config", str(base_cfg_path), "--dry-run", "--force-overwrite"],
        [
            "--config",
            str(base_cfg_path),
            "--validate-config",
            "--modules",
            "corpus_stats",
        ],
        [
            "--config",
            str(base_cfg_path),
            "--verify-inputs",
            "--modules",
            "corpus_stats",
        ],
        ["--config", str(base_cfg_path), "--dry-run", "--modules", "corpus_stats"],
        ["--config", str(base_cfg_path), "--val"],
        ["--config", str(base_cfg_path), "--unknown-flag"],
    ):
        rc = cli_eda.main(invalid_argv, repo_root=tmp_repo)
        capsys.readouterr()
        assert rc == 2


def test_cli_rejects_repeated_modules_flag_before_io(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Từ chối lặp cờ `--modules` ở mọi thứ tự/cú pháp bằng mã 2 trước I/O; giữ `--modules a b` hợp lệ."""
    publish_phase02_outputs(tmp_repo)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    real_loader = pipeline_mod.load_verified_corpus
    loader_calls = 0

    def _spy_loader(*args: Any, **kwargs: Any) -> LoadedCorpus:
        nonlocal loader_calls
        loader_calls += 1
        return real_loader(*args, **kwargs)

    runner_calls = 0

    def _ok_corpus(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        nonlocal runner_calls
        runner_calls += 1
        return ModuleRunOutput(
            result=_synthetic_corpus_result(
                len(df), corpus.summary_report.deduplication.total_clusters
            ),
            tables={"corpus_summary": pd.DataFrame({"total_records": [len(df)]})},
        )

    def _ok_transcript(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        nonlocal runner_calls
        runner_calls += 1
        return ModuleRunOutput(
            result=_synthetic_transcript_result(),
            tables={"transcript_summary": pd.DataFrame({"total_records": [len(df)]})},
        )

    monkeypatch.setattr(pipeline_mod, "load_verified_corpus", _spy_loader)
    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {"corpus_stats": _ok_corpus, "transcript_stats": _ok_transcript},
    )

    repeated_cases = (
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "category_audit",
            "--modules",
            "corpus_stats",
            "--output-dir",
            "artifacts/reports/repeated_1",
        ],
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "corpus_stats",
            "--modules",
            "category_audit",
            "--output-dir",
            "artifacts/reports/repeated_2",
        ],
        [
            "--config",
            str(base_cfg_path),
            "--modules=category_audit",
            "--modules=corpus_stats",
            "--output-dir",
            "artifacts/reports/repeated_3",
        ],
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "corpus_stats",
            "--modules",
            "corpus_stats",
            "--output-dir",
            "artifacts/reports/repeated_4",
        ],
    )
    for argv in repeated_cases:
        rc = cli_eda.main(argv, repo_root=tmp_repo)
        cap = capsys.readouterr()
        assert rc == 2
        assert "duplicate_modules_flag" in cap.err

    # Trùng tên trong một lần `--modules a a` -> mã 2 (`duplicate_module_requested`), 0 loader
    rc_dup_in_single = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "corpus_stats",
            "corpus_stats",
            "--output-dir",
            "artifacts/reports/repeated_single",
        ],
        repo_root=tmp_repo,
    )
    cap_dup_single = capsys.readouterr()
    assert rc_dup_in_single == 2
    assert "duplicate_module_requested" in cap_dup_single.err

    assert loader_calls == 0
    assert runner_calls == 0
    for idx in (
        "repeated_1",
        "repeated_2",
        "repeated_3",
        "repeated_4",
        "repeated_single",
    ):
        assert not (tmp_repo / "artifacts" / "reports" / idx).exists()

    # Đối chứng: cú pháp chuẩn `--modules corpus_stats transcript_stats` thành công với 1 lần load
    rc_ok = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "corpus_stats",
            "transcript_stats",
            "--output-dir",
            "artifacts/reports/valid_multi",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_ok == 0
    assert loader_calls == 1
    assert runner_calls == 2
    assert (
        tmp_repo / "artifacts" / "reports" / "valid_multi" / "eda_manifest.json"
    ).is_file()


def test_step03_dedup_audit_registry_simulation_and_scope_invariants(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Giả lập Step 03 đăng ký `dedup_audit`: test lựa chọn, dry-run, chạy partial & vẫn chặn `category_audit`."""
    publish_phase02_outputs(tmp_repo)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    real_loader = pipeline_mod.load_verified_corpus
    loader_calls = 0

    def _spy_loader(*args: Any, **kwargs: Any) -> LoadedCorpus:
        nonlocal loader_calls
        loader_calls += 1
        return real_loader(*args, **kwargs)

    def _fake_dedup(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=_synthetic_dedup_result(),
            tables={"dedup_multi_clusters": pd.DataFrame({"total_clusters": [1]})},
        )

    monkeypatch.setattr(pipeline_mod, "load_verified_corpus", _spy_loader)
    monkeypatch.setattr(
        pipeline_mod, "_build_module_registry", lambda: {"dedup_audit": _fake_dedup}
    )

    assert (
        cli_eda.main(
            ["--config", str(base_cfg_path), "--validate-config"], repo_root=tmp_repo
        )
        == 0
    )
    val_cap = capsys.readouterr()
    assert "registered_runners=1" in val_cap.out

    assert (
        cli_eda.main(["--config", str(base_cfg_path), "--dry-run"], repo_root=tmp_repo)
        == 0
    )
    dry_cap = capsys.readouterr()
    assert "registered_runners=[dedup_audit]" in dry_cap.out
    assert "planned_modules=[dedup_audit]" in dry_cap.out
    assert "excluded_scope=[category_audit]" in dry_cap.out
    assert loader_calls == 1

    # Chặn `category_audit` trước I/O ngay cả khi đã có module thật
    rc_cat = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "category_audit",
            "--output-dir",
            "artifacts/reports/gate2_sim_bad",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_cat == 2
    assert loader_calls == 1

    # Chạy partial `dedup_audit` thành công
    rc_run = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--modules",
            "dedup_audit",
            "--output-dir",
            "artifacts/reports/gate2_sim",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_run == 0
    assert loader_calls == 2
    summary = EdaSummaryReport.model_validate_json(
        (
            tmp_repo / "artifacts" / "reports" / "gate2_sim" / "eda_summary.json"
        ).read_text(encoding="utf-8")
    )
    by_name = {rec.module_name: rec for rec in summary.module_executions}
    assert by_name["dedup_audit"].status == ModuleRunState.COMPLETED
    assert summary.dedup_audit is not None
    assert by_name["category_audit"].status == ModuleRunState.SKIPPED
    assert by_name["category_audit"].reason == "excluded_by_project_scope"
    assert summary.category_audit is None


def test_pipeline_isolates_effective_config_and_output_dir_from_runner_mutations(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Runner 1 sửa `seed`, nested list và `paths.output_dir` sang unplanned nhưng không ảnh hưởng runner sau, hash hay đích thực."""
    publish_phase02_outputs(tmp_repo)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    cfg = load_analysis_config(
        base_cfg_path,
        cli_overrides={"paths": {"output_dir": "artifacts/reports/planned_isolated"}},
        repo_root=tmp_repo,
    )
    expected_hash = cfg.config_snapshot_sha256()
    expected_k_values = list(cfg.topic_discovery.k_values)
    expected_random_seed = cfg.sampling.random_seed

    seen_by_second: dict[str, Any] = {}

    def _mutating_corpus(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        cfg_arg.seed = 999
        cfg_arg.sampling.random_seed = 999
        cfg_arg.topic_discovery.k_values.append(999)
        cfg_arg.paths.output_dir = "artifacts/reports/unplanned_dir"
        return ModuleRunOutput(
            result=_synthetic_corpus_result(
                len(df), corpus.summary_report.deduplication.total_clusters
            ),
            tables={"corpus_summary": pd.DataFrame({"total_records": [len(df)]})},
        )

    def _checking_transcript(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        seen_by_second["seed"] = cfg_arg.seed
        seen_by_second["random_seed"] = cfg_arg.sampling.random_seed
        seen_by_second["k_values"] = list(cfg_arg.topic_discovery.k_values)
        seen_by_second["output_dir"] = cfg_arg.paths.output_dir
        return ModuleRunOutput(
            result=_synthetic_transcript_result(),
            tables={"transcript_summary": pd.DataFrame({"total_records": [len(df)]})},
        )

    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "corpus_stats": _mutating_corpus,
            "transcript_stats": _checking_transcript,
        },
    )

    res = run_eda_pipeline(
        cfg,
        modules=("corpus_stats", "transcript_stats"),
        repo_root=tmp_repo,
    )
    assert seen_by_second == {
        "seed": 42,
        "random_seed": expected_random_seed,
        "k_values": expected_k_values,
        "output_dir": "artifacts/reports/planned_isolated",
    }
    # Config của caller vẫn giữ nguyên trạng
    assert cfg.seed == 42
    assert cfg.sampling.random_seed == expected_random_seed
    assert cfg.topic_discovery.k_values == expected_k_values
    assert cfg.paths.output_dir == "artifacts/reports/planned_isolated"

    assert not (tmp_repo / "artifacts" / "reports" / "unplanned_dir").exists()
    planned_dir = tmp_repo / "artifacts" / "reports" / "planned_isolated"
    assert res.output_dir == planned_dir.resolve()
    assert (planned_dir / "eda_manifest.json").is_file()

    meta = RunMetadata.model_validate_json(
        (planned_dir / "run_metadata.json").read_text(encoding="utf-8")
    )
    assert meta.seed == 42
    assert meta.config_snapshot_sha256 == expected_hash
    assert meta.safe_config.random_seed == expected_random_seed
    assert meta.safe_config.k_values == expected_k_values


def test_e2e_cli_with_two_test_doubles_real_loader_publisher_and_schema(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """E2E qua CLI `main`: loader thật gọi 1 lần, cô lập DataFrame, 8 bản ghi, manifest & JSON Schema."""
    publish_phase02_outputs(tmp_repo, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    real_loader = pipeline_mod.load_verified_corpus
    loader_call_count = 0

    def _spy_loader(*args: Any, **kwargs: Any) -> LoadedCorpus:
        nonlocal loader_call_count
        loader_call_count += 1
        return real_loader(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "load_verified_corpus", _spy_loader)

    runner_calls = {"corpus_stats": 0, "transcript_stats": 0}
    original_status_seen_by_second: list[str] = []

    def _runner_corpus(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        runner_calls["corpus_stats"] += 1
        df.loc[0, "original_state"]["collector_status"] = "MUTATED_BY_RUNNER_1"
        df.loc[0, "title"] = "MUTATED_TITLE_BY_RUNNER_1"
        return ModuleRunOutput(
            result=_synthetic_corpus_result(
                len(df), corpus.summary_report.deduplication.total_clusters
            ),
            tables={"corpus_summary": pd.DataFrame({"total_records": [len(df)]})},
            resource_fingerprints={"shared_resource": HEX_1},
            warnings=("synthetic_corpus_warning",),
        )

    def _runner_transcript(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        runner_calls["transcript_stats"] += 1
        original_status_seen_by_second.append(
            df.loc[0, "original_state"]["collector_status"]
        )
        assert df.loc[0, "title"] == "Ban tin nong nghiep gia lap so 01"
        assert corpus.records[0].original_state.collector_status == "ok"
        return ModuleRunOutput(
            result=_synthetic_transcript_result(),
            tables={"transcript_length": pd.DataFrame({"record_count": [len(df)]})},
            resource_fingerprints={"shared_resource": HEX_2},
        )

    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "corpus_stats": _runner_corpus,
            "transcript_stats": _runner_transcript,
        },
    )

    out_rel = "artifacts/reports/partial_e2e"
    rc = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            out_rel,
            "--modules",
            "transcript_stats",
            "corpus_stats",
        ],
        repo_root=tmp_repo,
    )
    cap = capsys.readouterr()
    assert rc == 0
    assert "[PARTIAL-RUN]" in cap.out
    assert loader_call_count == 1
    assert runner_calls == {"corpus_stats": 1, "transcript_stats": 1}
    assert original_status_seen_by_second == ["ok"]

    out_dir = tmp_repo / out_rel
    summary_raw = (out_dir / "eda_summary.json").read_text(encoding="utf-8")
    meta_raw = (out_dir / "run_metadata.json").read_text(encoding="utf-8")
    manifest_raw = (out_dir / "eda_manifest.json").read_text(encoding="utf-8")

    summary = EdaSummaryReport.model_validate_json(summary_raw)
    meta = RunMetadata.model_validate_json(meta_raw)
    manifest = EdaOutputManifest.model_validate_json(manifest_raw)

    schema_dict = json.loads(
        (REAL_REPO_ROOT / "schemas" / "eda_report.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema_dict).validate(json.loads(summary_raw))

    assert summary.technical_status == TechnicalStatus.PARTIAL
    assert summary.review_status == ReviewStatus.PENDING_HUMAN_REVIEW
    assert summary.is_trial_input is False
    assert summary.run_id == meta.run_id == manifest.run_id
    assert meta.started_at_utc.tzinfo is not None
    assert meta.completed_at_utc is not None
    assert meta.completed_at_utc.tzinfo is not None
    assert meta.completed_at_utc >= meta.started_at_utc
    assert (
        meta.input_fingerprints
        == summary.input_fingerprints
        == manifest.input_fingerprints
    )

    assert len(summary.module_executions) == 8
    assert summary.module_executions == meta.module_executions
    assert (
        tuple(rec.module_name for rec in summary.module_executions)
        == CANONICAL_ANALYSIS_MODULES
    )

    by_name = {rec.module_name: rec for rec in summary.module_executions}
    completed = [
        rec
        for rec in summary.module_executions
        if rec.status == ModuleRunState.COMPLETED
    ]
    not_run = [
        rec for rec in summary.module_executions if rec.status == ModuleRunState.NOT_RUN
    ]
    skipped = [
        rec for rec in summary.module_executions if rec.status == ModuleRunState.SKIPPED
    ]
    assert len(completed) == 2
    assert len(not_run) == 5
    assert len(skipped) == 1

    assert by_name["category_audit"].reason == "excluded_by_project_scope"
    assert by_name["category_audit"].duration_sec is None
    assert by_name["category_audit"].resource_fingerprints == {}
    assert summary.category_audit is None

    for name in ("corpus_stats", "transcript_stats"):
        assert by_name[name].duration_sec is not None
        assert by_name[name].duration_sec >= 0.0
    for name in (
        "token_analysis",
        "audio_stats",
        "dedup_audit",
        "asr_analysis",
        "topic_discovery",
    ):
        assert by_name[name].duration_sec is None
        assert by_name[name].reason == "module_not_registered"
        assert getattr(summary, name) is None

    assert manifest.resource_fingerprints == {
        "corpus_stats:shared_resource": HEX_1,
        "transcript_stats:shared_resource": HEX_2,
    }


def test_pipeline_error_isolation_source_leak_guards_and_cli_sanitization(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    load_synthetic_sample: Callable[[], list[Any]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Chặn rò rỉ `title`/`transcript`/`local_key`/path qua `warnings`, `reason`, cột trung tính, runner lỗi & argparse."""
    secret_text = "SECRET_TRANSCRIPT_SENTINEL_XYZ"
    secret_title = "SECRET_TITLE_SENTINEL_XYZ"
    secret_machine_path = "C:/Users/internal_sentinel/secret_dir"
    sample = load_synthetic_sample()
    sentinel_rec = sample[0].model_copy(
        update={
            "title": secret_title,
            "original_text": secret_text,
            "char_count_original": len(secret_text),
            "word_count_original": 1,
        }
    )
    publish_phase02_outputs(tmp_repo, [sentinel_rec, sample[5]])
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    out_rel = "artifacts/reports/partial_err_check"
    out_dir = tmp_repo / out_rel

    def _ok_corpus(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=_synthetic_corpus_result(
                len(df), corpus.summary_report.deduplication.total_clusters
            ),
            tables={"Summary": pd.DataFrame({"n": [len(df)]})},
        )

    monkeypatch.setattr(
        pipeline_mod, "_build_module_registry", lambda: {"corpus_stats": _ok_corpus}
    )
    assert (
        cli_eda.main(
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
        == 0
    )
    capsys.readouterr()
    prior_snapshot = _snapshot_tree_hashes(out_dir)

    all_sentinels = (
        secret_text,
        secret_title,
        sentinel_rec.local_key,
        secret_machine_path,
        "BOOM",
    )

    def _assert_no_sentinel(text: str) -> None:
        for sentinel in all_sentinels:
            assert sentinel not in text

    # Các ca runner vi phạm hợp đồng hoặc làm rò rỉ dữ liệu nguồn
    bad_runners = [
        lambda c, cfg_a, df: (_ for _ in ()).throw(
            RuntimeError(
                f"BOOM {secret_text} {secret_title} {sentinel_rec.local_key} {secret_machine_path}"
            )
        ),
        lambda c, cfg_a, df: ModuleRunOutput(result=_synthetic_transcript_result()),  # type: ignore[arg-type]
        # 1. Trả title vào warnings
        lambda c, cfg_a, df: ModuleRunOutput(
            result=_synthetic_corpus_result(len(df), 2),
            warnings=(secret_title,),
        ),
        # 2. Trả transcript vào cột trung tính `metric`
        lambda c, cfg_a, df: ModuleRunOutput(
            result=_synthetic_corpus_result(len(df), 2),
            tables={"summary": pd.DataFrame({"metric": [secret_text]})},
        ),
        # 3. Trả đường dẫn cá nhân vào cột trung tính `metric`
        lambda c, cfg_a, df: ModuleRunOutput(
            result=_synthetic_corpus_result(len(df), 2),
            tables={"summary": pd.DataFrame({"metric": [secret_machine_path]})},
        ),
        # 4. Trả `local_key` vào `reason`
        lambda c, cfg_a, df: ModuleRunOutput(
            result=None,
            status=ModuleRunState.SKIPPED,
            reason=sentinel_rec.local_key,
        ),
        # 5. Trả khóa tài nguyên chứa dữ liệu nhạy cảm / đường dẫn
        lambda c, cfg_a, df: ModuleRunOutput(
            result=_synthetic_corpus_result(len(df), 2),
            resource_fingerprints={secret_machine_path: HEX_1},
        ),
        # 6. Trả status sai kiểu kèm dữ liệu lạ
        lambda c, cfg_a, df: ModuleRunOutput(
            result=_synthetic_corpus_result(len(df), 2),
            status=secret_text,  # type: ignore[arg-type]
        ),
    ]

    for bad_runner in bad_runners:
        monkeypatch.setattr(
            pipeline_mod,
            "_build_module_registry",
            lambda _r=bad_runner: {"corpus_stats": _r},
        )
        rc = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                out_rel,
                "--modules",
                "corpus_stats",
                "--force-overwrite",
            ],
            repo_root=tmp_repo,
        )
        cap = capsys.readouterr()
        assert rc == 1
        assert _snapshot_tree_hashes(out_dir) == prior_snapshot
        _assert_no_sentinel(cap.out + cap.err)

    # Lỗi tên module lạ hoặc argparse không in lại dữ liệu nhạy cảm ra console
    for cli_bad in (
        ["--config", str(base_cfg_path), "--modules", secret_title],
        ["--config", str(base_cfg_path), f"--unknown-{secret_text}"],
    ):
        rc_cli_bad = cli_eda.main(cli_bad, repo_root=tmp_repo)
        cap_cli_bad = capsys.readouterr()
        assert rc_cli_bad == 2
        _assert_no_sentinel(cap_cli_bad.out + cap_cli_bad.err)

    # Hai runner phát trùng tên bảng ở thư mục mới -> mã 1, không tạo thư mục
    def _colliding_transcript(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=_synthetic_transcript_result(),
            tables={"summary.csv": pd.DataFrame({"n": [len(df)]})},
        )

    fresh_rel = "artifacts/reports/partial_table_collision"
    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "corpus_stats": _ok_corpus,
            "transcript_stats": _colliding_transcript,
        },
    )
    rc_col = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            fresh_rel,
            "--modules",
            "corpus_stats",
            "transcript_stats",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_col == 1
    assert not (tmp_repo / fresh_rel).exists()


def _snapshot_digest_map_cli(root: Path) -> dict[str, tuple[int, str]]:
    snapshot: dict[str, tuple[int, str]] = {}
    for file_path in sorted(root.rglob("*")):
        if file_path.is_file():
            raw = file_path.read_bytes()
            snapshot[file_path.relative_to(root).as_posix()] = (
                len(raw),
                hashlib.sha256(raw).hexdigest(),
            )
    return snapshot


def test_rev02_group_a_blocks_source_data_in_filenames_headers_and_manual_review_names(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    load_synthetic_sample: Callable[[], list[Any]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Rev 02 Nhóm A: chặn `title`/`local_key`/`record_id` lọt vào tên CSV, header công khai và tên manual_review."""
    secret_title = "SECRET_TITLE_XYZ"
    sample = load_synthetic_sample()
    rec_a = sample[0].model_copy(update={"title": secret_title})
    publish_phase02_outputs(tmp_repo, [rec_a, sample[5]])
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    reports_root = tmp_repo / "artifacts" / "reports"

    # Ca đối chứng hợp lệ: tên bảng cố định, header chuẩn, dữ liệu nhạy cảm chỉ nằm trong nội dung manual_review
    stable_rel = "artifacts/reports/rev02_a_control"
    stable_dir = tmp_repo / stable_rel

    def _control_dedup(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=_synthetic_dedup_result(),
            tables={"dedup_multi_clusters": pd.DataFrame({"total_clusters": [1]})},
            manual_review_tables={
                "dedup_mandatory_clusters": pd.DataFrame(
                    {"sample_idx": [1], "excerpt": [corpus.records[0].title]}
                )
            },
        )

    monkeypatch.setattr(
        pipeline_mod, "_build_module_registry", lambda: {"dedup_audit": _control_dedup}
    )
    rc_ctrl = cli_eda.main(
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
    cap_ctrl = capsys.readouterr()
    assert rc_ctrl == 0
    for sentinel in (rec_a.title, rec_a.local_key, rec_a.record_id):
        assert sentinel not in cap_ctrl.out + cap_ctrl.err
        for public_rel in (
            "eda_summary.json",
            "run_metadata.json",
            "eda_manifest.json",
            "tables/dedup_multi_clusters.csv",
        ):
            assert sentinel not in (stable_dir / public_rel).read_text(encoding="utf-8")
    assert rec_a.title in (
        stable_dir / "manual_review" / "dedup_mandatory_clusters.csv"
    ).read_text(encoding="utf-8")
    stable_snapshot = _snapshot_digest_map_cli(stable_dir)

    forbidden_tokens = (rec_a.title, rec_a.local_key, rec_a.record_id)
    bad_runners: list[
        Callable[[LoadedCorpus, AnalysisConfig, pd.DataFrame], ModuleRunOutput]
    ] = []

    for token in forbidden_tokens:
        for tbl_name in (token, f"{token}.csv"):
            bad_runners.append(
                lambda c, cfg_a, df, _n=tbl_name: ModuleRunOutput(
                    result=_synthetic_dedup_result(),
                    tables={_n: pd.DataFrame({"n": [1]})},
                )
            )
            bad_runners.append(
                lambda c, cfg_a, df, _n=tbl_name: ModuleRunOutput(
                    result=_synthetic_dedup_result(),
                    manual_review_tables={_n: pd.DataFrame({"sample_idx": [1]})},
                )
            )
        bad_runners.append(
            lambda c, cfg_a, df, _col=token: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                tables={"dedup_multi_clusters": pd.DataFrame({_col: [1]})},
            )
        )

    for idx, runner in enumerate(bad_runners):
        monkeypatch.setattr(
            pipeline_mod,
            "_build_module_registry",
            lambda _r=runner: {"dedup_audit": _r},
        )
        fresh_rel = f"artifacts/reports/rev02_a_fresh_{idx}"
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
        assert "source_data_leak_detected" in cap_fresh.err
        for sentinel in forbidden_tokens:
            assert sentinel not in cap_fresh.out + cap_fresh.err
        assert not (tmp_repo / fresh_rel).exists()

        rc_ow = cli_eda.main(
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
        cap_ow = capsys.readouterr()
        assert rc_ow == 1
        assert "source_data_leak_detected" in cap_ow.err
        for sentinel in forbidden_tokens:
            assert sentinel not in cap_ow.out + cap_ow.err
        assert _snapshot_digest_map_cli(stable_dir) == stable_snapshot
        assert list(reports_root.glob(".*")) == []

    # Cũng chặn tên bảng manual_review chứa title kể cả khi tắt export_manual_review_bundles
    mr_off_local = tmp_repo / "configs" / "mr_off.local.yaml"
    mr_off_local.write_text(
        "reporting:\n  export_manual_review_bundles: false\n", encoding="utf-8"
    )
    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "dedup_audit": lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                manual_review_tables={c.records[0].title: pd.DataFrame({"idx": [1]})},
            )
        },
    )
    rc_mr_off = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(mr_off_local),
            "--output-dir",
            "artifacts/reports/rev02_a_mr_off",
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    cap_mr_off = capsys.readouterr()
    assert rc_mr_off == 1
    assert "source_data_leak_detected" in cap_mr_off.err
    assert rec_a.title not in cap_mr_off.out + cap_mr_off.err
    assert not (tmp_repo / "artifacts" / "reports" / "rev02_a_mr_off").exists()


def test_rev02_group_b_title_audio_allows_system_codes_and_blocks_dynamic_leaks(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    load_synthetic_sample: Callable[[], list[Any]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Rev 02 Nhóm B: `title='Audio'` không chặn nhầm mã hệ thống nhưng vẫn chặn khi đưa `Audio` vào trường động."""
    sample = load_synthetic_sample()
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    def _valid_dedup(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=_synthetic_dedup_result(),
            tables={"dedup_multi_clusters": pd.DataFrame({"total_clusters": [1]})},
        )

    monkeypatch.setattr(
        pipeline_mod, "_build_module_registry", lambda: {"dedup_audit": _valid_dedup}
    )

    # Đối chiếu `title='Thời sự'` vs `title='Audio'` trên cùng runner giả lập Step 03
    rec_thoi_su = sample[0].model_copy(update={"title": "Thời sự"})
    publish_phase02_outputs(tmp_repo, [rec_thoi_su, sample[5]])
    rc_ts = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            "artifacts/reports/rev02_b_thoi_su",
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_ts == 0

    rec_audio = sample[0].model_copy(update={"title": "Audio"})
    publish_phase02_outputs(tmp_repo, [rec_audio, sample[5]])
    audio_out_rel = "artifacts/reports/rev02_b_audio_ok"
    audio_out_dir = tmp_repo / audio_out_rel
    rc_audio = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            audio_out_rel,
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_audio == 0

    summary = EdaSummaryReport.model_validate_json(
        (audio_out_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    assert summary.technical_status == TechnicalStatus.PARTIAL
    assert summary.review_status == ReviewStatus.PENDING_HUMAN_REVIEW
    by_name = {rec.module_name: rec for rec in summary.module_executions}
    assert (
        sum(rec.status == ModuleRunState.COMPLETED for rec in summary.module_executions)
        == 1
    )
    assert (
        sum(rec.status == ModuleRunState.NOT_RUN for rec in summary.module_executions)
        == 6
    )
    assert (
        sum(rec.status == ModuleRunState.SKIPPED for rec in summary.module_executions)
        == 1
    )
    assert by_name["dedup_audit"].status == ModuleRunState.COMPLETED
    assert by_name["category_audit"].status == ModuleRunState.SKIPPED
    assert by_name["category_audit"].reason == "excluded_by_project_scope"
    assert summary.category_audit is None
    audio_ok_snapshot = _snapshot_digest_map_cli(audio_out_dir)

    # CorpusStatsResult với các mã hệ thống chuẩn có chứa chữ `audio` cũng phải thành công trên corpus `title='Audio'`
    def _valid_corpus_with_canonical_audio_keys(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=CorpusStatsResult(
                total_records=len(df),
                total_clusters=2,
                modality_presence_counts={"111": len(df)},
                text_usability_by_audio_counts={"both_usable__audio_true": len(df)},
                collector_status_counts={"audio": {"ok": len(df)}},
                quality_flag_counts={QualityFlag.MISSING_AUDIO: 0},
                quality_flag_cluster_counts={QualityFlag.MISSING_AUDIO: 0},
                too_short_unique_count=0,
                high_non_vn_unique_count=0,
                unique_anomaly_union_count=0,
                eligibility_counts={"audio_multimodal_candidates": len(df)},
                modality_coverage_ratios={"has_audio": 1.0},
            ),
            tables={"corpus_summary": pd.DataFrame({"total_records": [len(df)]})},
        )

    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {"corpus_stats": _valid_corpus_with_canonical_audio_keys},
    )
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                "artifacts/reports/rev02_b_corpus_ok",
                "--modules",
                "corpus_stats",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    capsys.readouterr()

    # Cặp test âm trên CÙNG corpus `title='Audio'`: đưa `Audio` vào trường động vẫn phải bị chặn
    dynamic_audio_leaks: list[
        tuple[
            str, Callable[[LoadedCorpus, AnalysisConfig, pd.DataFrame], ModuleRunOutput]
        ]
    ] = [
        (
            "dedup_audit",
            lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                tables={"Audio": pd.DataFrame({"n": [1]})},
            ),
        ),
        (
            "dedup_audit",
            lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                manual_review_tables={"Audio": pd.DataFrame({"idx": [1]})},
            ),
        ),
        (
            "dedup_audit",
            lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                tables={"dedup_multi_clusters": pd.DataFrame({"Audio": [1]})},
            ),
        ),
        (
            "dedup_audit",
            lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                tables={"dedup_multi_clusters": pd.DataFrame({"metric": ["Audio"]})},
            ),
        ),
        (
            "dedup_audit",
            lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                warnings=("audio",),
            ),
        ),
        (
            "dedup_audit",
            lambda c, cfg_a, df: ModuleRunOutput(
                result=None,
                status=ModuleRunState.SKIPPED,
                reason="audio",
            ),
        ),
        (
            "dedup_audit",
            lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                resource_fingerprints={"Audio": HEX_1},
            ),
        ),
        (
            "corpus_stats",
            lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_corpus_result(len(df), 2).model_copy(
                    update={"eligibility_counts": {"Audio": 1}}
                ),
            ),
        ),
    ]

    for leak_idx, (mod_name, bad_runner) in enumerate(dynamic_audio_leaks):
        monkeypatch.setattr(
            pipeline_mod,
            "_build_module_registry",
            lambda _m=mod_name, _r=bad_runner: {_m: _r},
        )
        fresh_leak_rel = f"artifacts/reports/rev02_b_leak_fresh_{leak_idx}"
        rc_leak_fresh = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                fresh_leak_rel,
                "--modules",
                mod_name,
            ],
            repo_root=tmp_repo,
        )
        cap_leak_fresh = capsys.readouterr()
        assert rc_leak_fresh == 1
        assert "source_data_leak_detected" in cap_leak_fresh.err
        assert "audio" not in (cap_leak_fresh.out + cap_leak_fresh.err).casefold()
        assert not (tmp_repo / fresh_leak_rel).exists()

        rc_leak = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                audio_out_rel,
                "--modules",
                mod_name,
                "--force-overwrite",
            ],
            repo_root=tmp_repo,
        )
        cap_leak = capsys.readouterr()
        assert rc_leak == 1
        assert "source_data_leak_detected" in cap_leak.err
        assert "audio" not in (cap_leak.out + cap_leak.err).casefold()
        assert _snapshot_digest_map_cli(audio_out_dir) == audio_ok_snapshot


def test_rev02_group_c_table_schema_binding_rejects_orphan_duplicate_and_cross_runner_bleed(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Rev 02 Nhóm C: từ chối schema khai báo sai tên/mồ côi/trùng tên/lây chéo runner; áp dụng đúng khi khớp."""
    publish_phase02_outputs(tmp_repo)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    schema_ok_only = PublicTableSchema(
        expected_columns=("metric",),
        column_kinds={"metric": "code"},
        allowed_values={"metric": frozenset({"ok"})},
    )

    # 1. Tên schema sai (`count` thiếu `s` cho bảng `counts`) -> phải từ chối orphan_table_schema
    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "dedup_audit": lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                tables={"counts": pd.DataFrame({"metric": ["invalid"]})},
                public_table_schemas={"count": schema_ok_only},
            )
        },
    )
    rc_typo = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            "artifacts/reports/rev02_c_typo",
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    cap_typo = capsys.readouterr()
    assert rc_typo == 1
    assert "orphan_table_schema" in cap_typo.err
    assert not (tmp_repo / "artifacts" / "reports" / "rev02_c_typo").exists()

    # 2. Tên đúng (gồm khác biệt đuôi `.csv`), giá trị sai (`invalid`) -> public_table_schema_violation
    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "dedup_audit": lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                tables={"counts.csv": pd.DataFrame({"metric": ["invalid"]})},
                public_table_schemas={"counts": schema_ok_only},
            )
        },
    )
    rc_bad_val = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            "artifacts/reports/rev02_c_bad_val",
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    cap_bad_val = capsys.readouterr()
    assert rc_bad_val == 1
    assert "public_table_schema_violation" in cap_bad_val.err
    assert not (tmp_repo / "artifacts" / "reports" / "rev02_c_bad_val").exists()

    # 3. Tên đúng, giá trị đúng (`ok`) -> thành công; lưu snapshot để thử ghi đè bị chặn
    ok_rel = "artifacts/reports/rev02_c_ok"
    ok_dir = tmp_repo / ok_rel
    reports_root = tmp_repo / "artifacts" / "reports"
    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "dedup_audit": lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                tables={"counts.csv": pd.DataFrame({"metric": ["ok"]})},
                public_table_schemas={"counts": schema_ok_only},
            )
        },
    )
    rc_ok = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            ok_rel,
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_ok == 0
    ok_snapshot = _snapshot_digest_map_cli(ok_dir)

    # Ghi đè lên bản hợp lệ với schema mồ côi -> bị chặn, bảo toàn nguyên vẹn SHA-256 bản cũ
    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "dedup_audit": lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                tables={"counts": pd.DataFrame({"metric": ["invalid"]})},
                public_table_schemas={"count": schema_ok_only},
            )
        },
    )
    rc_ow_typo = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            ok_rel,
            "--modules",
            "dedup_audit",
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    cap_ow_typo = capsys.readouterr()
    assert rc_ow_typo == 1
    assert "orphan_table_schema" in cap_ow_typo.err
    assert _snapshot_digest_map_cli(ok_dir) == ok_snapshot
    assert list(reports_root.glob(".*")) == []

    # 4. Khóa schema trùng sau chuẩn hóa (`counts` và `COUNTS.CSV`) -> duplicate_table_schema
    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "dedup_audit": lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                tables={"counts": pd.DataFrame({"metric": ["ok"]})},
                public_table_schemas={
                    "counts": schema_ok_only,
                    "COUNTS.CSV": schema_ok_only,
                },
            )
        },
    )
    rc_dup = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            "artifacts/reports/rev02_c_dup",
            "--modules",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    cap_dup = capsys.readouterr()
    assert rc_dup == 1
    assert "duplicate_table_schema" in cap_dup.err

    # 5. Không cho schema mồ côi của runner 1 áp sang bảng của runner 2
    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "corpus_stats": lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_corpus_result(len(df), 2),
                tables={"corpus_tbl": pd.DataFrame({"metric": ["ok"]})},
                public_table_schemas={"transcript_tbl": schema_ok_only},
            ),
            "transcript_stats": lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_transcript_result(),
                tables={"transcript_tbl": pd.DataFrame({"metric": ["ok"]})},
            ),
        },
    )
    rc_bleed = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            "artifacts/reports/rev02_c_bleed",
            "--modules",
            "corpus_stats",
            "transcript_stats",
        ],
        repo_root=tmp_repo,
    )
    cap_bleed = capsys.readouterr()
    assert rc_bleed == 1
    assert "orphan_table_schema" in cap_bleed.err


def test_rev02_group_d_runner_boundary_type_errors_are_controlled(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Rev 02 Nhóm D: sai kiểu container/trạng thái ở `ModuleRunOutput` trả lỗi có kiểm soát, CLI 1, không traceback."""
    publish_phase02_outputs(tmp_repo)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    reports_root = tmp_repo / "artifacts" / "reports"
    stable_rel = "artifacts/reports/rev02_d_stable"
    stable_dir = tmp_repo / stable_rel

    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {
            "dedup_audit": lambda c, cfg_a, df: ModuleRunOutput(
                result=_synthetic_dedup_result(),
                tables={"dedup_multi_clusters": pd.DataFrame({"total_clusters": [1]})},
            )
        },
    )
    assert (
        cli_eda.main(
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
        == 0
    )
    capsys.readouterr()
    stable_snapshot = _snapshot_digest_map_cli(stable_dir)

    mistyped_kwargs: list[dict[str, Any]] = [
        {"result": _synthetic_dedup_result(), "status": []},
        {"result": _synthetic_dedup_result(), "status": None},
        {"result": _synthetic_dedup_result(), "tables": None},
        {"result": _synthetic_dedup_result(), "tables": ["not_mapping"]},
        {"result": _synthetic_dedup_result(), "tables": {"ok_name": "not_a_df"}},
        {"result": _synthetic_dedup_result(), "manual_review_tables": None},
        {"result": _synthetic_dedup_result(), "manual_review_tables": ["not_mapping"]},
        {
            "result": _synthetic_dedup_result(),
            "manual_review_tables": {"ok_mr": "not_a_df"},
        },
        {"result": _synthetic_dedup_result(), "warnings": None},
        {"result": _synthetic_dedup_result(), "warnings": "bare_string_not_sequence"},
        {"result": _synthetic_dedup_result(), "warnings": 123},
        {"result": _synthetic_dedup_result(), "resource_fingerprints": None},
        {"result": _synthetic_dedup_result(), "resource_fingerprints": ["not_mapping"]},
        {"result": _synthetic_dedup_result(), "public_table_schemas": None},
        {"result": _synthetic_dedup_result(), "public_table_schemas": ["not_mapping"]},
        {
            "result": _synthetic_dedup_result(),
            "tables": {"counts": pd.DataFrame({"metric": ["ok"]})},
            "public_table_schemas": {
                "counts": PublicTableSchema(expected_columns="bare_str")  # type: ignore[arg-type]
            },
        },
    ]

    for idx, kwargs in enumerate(mistyped_kwargs):
        monkeypatch.setattr(
            pipeline_mod,
            "_build_module_registry",
            lambda _kw=kwargs: {
                "dedup_audit": lambda c, cfg_a, df: ModuleRunOutput(**_kw)
            },
        )
        fresh_rel = f"artifacts/reports/rev02_d_fresh_{idx}"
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
        assert "Traceback" not in cap_fresh.out + cap_fresh.err
        assert not (tmp_repo / fresh_rel).exists()

        rc_ow = cli_eda.main(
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
        cap_ow = capsys.readouterr()
        assert rc_ow == 1
        assert "Traceback" not in cap_ow.out + cap_ow.err
        assert _snapshot_digest_map_cli(stable_dir) == stable_snapshot
        assert list(reports_root.glob(".*")) == []


# ==============================================================================
# Step 09: E2E full 7 module, 8 PNG, thiếu dữ liệu, tái lập & fixture dùng chung
# ==============================================================================


class _OfflineMockHFTokenizer:
    """Tokenizer offline tối giản (giống Step 05) giữ nguyên cờ mock/chưa xác thực."""

    def __init__(self, *, vocab_size: int = 32000, special_delta: int = 2) -> None:
        self.vocab_size = vocab_size
        self.special_delta = special_delta
        self.chat_template = "synthetic_mock_template_v1"

    def encode(
        self,
        text: str,
        *,
        add_special_tokens: bool = True,
        truncation: bool = False,
        padding: bool = False,
    ) -> list[int]:
        _ = (truncation, padding)
        words = text.split()
        content = [100 + idx for idx, _ in enumerate(words)]
        if add_special_tokens:
            return [2] + content + [3] * (self.special_delta - 1)
        return content


def _install_offline_tokenizer_shims(
    monkeypatch: pytest.MonkeyPatch,
    *,
    encode_calls: list[str] | None = None,
    pyvi_calls: list[str] | None = None,
) -> None:
    """Cài shim offline cho `transformers` & `pyvi` (không giả mạo backend thật)."""
    import types

    fake_tf = types.ModuleType("transformers")
    fake_tf.__version__ = "4.51.0-synthetic"  # type: ignore[attr-defined]

    class _FakeAutoTokenizer:
        @staticmethod
        def from_pretrained(path_arg: str, **kwargs: Any) -> _OfflineMockHFTokenizer:
            _ = (path_arg, kwargs)
            tok = _OfflineMockHFTokenizer()
            if encode_calls is not None:
                orig_encode = tok.encode

                def _tracked_encode(text: str, **ek: Any) -> list[int]:
                    encode_calls.append(text)
                    return orig_encode(text, **ek)

                tok.encode = _tracked_encode  # type: ignore[method-assign]
            return tok

    fake_tf.AutoTokenizer = _FakeAutoTokenizer  # type: ignore[attr-defined]

    class _FakeViTokenizer:
        __version__ = "0.1.1-synthetic"

        @staticmethod
        def tokenize(text: str) -> str:
            if pyvi_calls is not None:
                pyvi_calls.append(text)
            words = text.split()
            if len(words) >= 2:
                return f"{words[0]}_{words[1]} " + " ".join(words[2:])
            return text

    fake_pyvi = types.ModuleType("pyvi")
    fake_pyvi.__version__ = "0.1.1-synthetic"  # type: ignore[attr-defined]
    fake_pyvi.ViTokenizer = _FakeViTokenizer  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "transformers", fake_tf)
    monkeypatch.setitem(sys.modules, "pyvi", fake_pyvi)


def _write_synthetic_pcm_wav(target: Path, duration_sec: float, sr: int = 8000) -> int:
    import wave

    target.parent.mkdir(parents=True, exist_ok=True)
    n_frames = max(1, round(duration_sec * sr))
    with wave.open(str(target), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00" * n_frames)
    return target.stat().st_size


def _copy_distinct_mock_tokenizers(tmp_repo: Path) -> tuple[Path, Path]:
    mock_src = REAL_REPO_ROOT / "tests" / "fixtures" / "synthetic" / "mock_tokenizer"
    phobert_dir = tmp_repo / "local_toks" / "phobert"
    bamibert_dir = tmp_repo / "local_toks" / "bamibert"
    for dst in (phobert_dir, bamibert_dir):
        dst.mkdir(parents=True, exist_ok=True)
        for fn in (
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
        ):
            shutil.copy2(mock_src / fn, dst / fn)
    # Làm khác byte tokenizer.json của BamiBERT để core_resource_sha256 khác PhoBERT.
    bami_tok = json.loads((bamibert_dir / "tokenizer.json").read_text(encoding="utf-8"))
    bami_tok["model"]["vocab"]["bami_marker_tok"] = 999
    (bamibert_dir / "tokenizer.json").write_text(
        json.dumps(bami_tok, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return phobert_dir, bamibert_dir


def _build_rich_step09_records(
    tmp_repo: Path,
) -> list[Any]:
    """Tạo bộ 16 bản ghi synthetic phong phú cho cả 7 module và 8 biểu đồ (không dùng dữ liệu VOV thật)."""
    from vov_data_preprocessing.deduplicator import compute_exact_text_hash
    from vov_data_preprocessing.normalizer import normalize_for_exact_match
    from vov_data_preprocessing.schemas import (
        FileStateSummary,
        ProcessedRecord,
        make_record_id,
    )

    def _state(
        exists: bool = True,
        integrity: bool = True,
        extracted: bool | None = True,
        status: str = "ok",
    ) -> FileStateSummary:
        return FileStateSummary(
            collector_status=status,  # type: ignore[arg-type]
            file_exists=exists,
            integrity_passed=integrity,
            extraction_succeeded=extracted,
        )

    def _mk_rec(
        idx: int,
        *,
        cluster_id: str,
        cluster_size: int,
        match_type: str,
        orig_text: str | None,
        edit_text: str | None,
        has_orig: bool = True,
        has_edit: bool = True,
        audio_duration: float | None = 15.0,
        orig_ext_ok: bool | None = True,
        edit_ext_ok: bool | None = True,
        extra_flags: tuple[QualityFlag, ...] = (),
        pair_cer: float | None = None,
        pair_wer: float | None = None,
        pair_sim: float | None = None,
        pair_lr: float | None = None,
    ) -> ProcessedRecord:
        lkey = f"{idx:024x}"
        rid = make_record_id(lkey)
        orig_usable = (
            has_orig and orig_ext_ok is True and bool(orig_text and orig_text.strip())
        )
        edit_usable = (
            has_edit and edit_ext_ok is True and bool(edit_text and edit_text.strip())
        )
        paired = orig_usable and edit_usable

        dedup_var: str = (
            "edited" if edit_usable else ("original" if orig_usable else "none")
        )
        sel_txt = (
            edit_text
            if dedup_var == "edited"
            else (orig_text if dedup_var == "original" else None)
        )
        exact_norm = normalize_for_exact_match(sel_txt) if sel_txt else None
        exact_hash = compute_exact_text_hash(exact_norm) if exact_norm else None

        audio_rel: str | None = None
        audio_bytes: int | None = None
        has_audio = audio_duration is not None
        if has_audio and audio_duration is not None:
            audio_rel = f"audio/{lkey}.wav"
            audio_bytes = _write_synthetic_pcm_wav(
                tmp_repo / "vov_data_collector" / "data" / audio_rel,
                duration_sec=audio_duration,
            )

        o_chars = len(orig_text) if orig_usable and orig_text else 0
        o_words = len(orig_text.split()) if orig_usable and orig_text else 0
        e_chars = len(edit_text) if edit_usable and edit_text else 0
        e_words = len(edit_text.split()) if edit_usable and edit_text else 0

        flags = list(extra_flags)
        if not has_audio and QualityFlag.MISSING_AUDIO not in flags:
            flags.append(QualityFlag.MISSING_AUDIO)
        if not has_orig and QualityFlag.MISSING_ORIGINAL not in flags:
            flags.append(QualityFlag.MISSING_ORIGINAL)
        if not has_edit and QualityFlag.MISSING_EDITED not in flags:
            flags.append(QualityFlag.MISSING_EDITED)

        if paired:
            cer_v = 0.01 if pair_cer is None else pair_cer
            wer_v = 0.02 if pair_wer is None else pair_wer
            sim_v = max(0.0, min(1.0, 1.0 - cer_v)) if pair_sim is None else pair_sim
            lr_v = (
                (o_chars / e_chars if e_chars > 0 else 1.0)
                if pair_lr is None
                else pair_lr
            )
        else:
            cer_v = wer_v = sim_v = lr_v = None

        return ProcessedRecord(
            record_id=rid,
            local_key=lkey,
            duplicate_cluster_id=cluster_id,
            duplicate_cluster_size=cluster_size,
            duplicate_match_type=match_type,  # type: ignore[arg-type]
            dedup_source_variant=dedup_var,  # type: ignore[arg-type]
            exact_text_hash=exact_hash,
            title=f"Ban tin gia lap buoc 09 so {idx:02d}",
            has_original_docx=has_orig,
            has_edited_docx=has_edit,
            has_audio=has_audio,
            audio_rel_path=audio_rel,
            audio_bytes=audio_bytes,
            original_state=_state(
                exists=has_orig,
                integrity=has_orig,
                extracted=orig_ext_ok if has_orig else None,
                status="ok" if has_orig else "missing",
            ),
            edited_state=_state(
                exists=has_edit,
                integrity=has_edit,
                extracted=edit_ext_ok if has_edit else None,
                status="ok" if has_edit else "missing",
            ),
            audio_state=_state(
                exists=has_audio,
                integrity=has_audio,
                extracted=None,
                status="ok" if has_audio else "missing",
            ),
            original_text=orig_text if orig_usable else None,
            edited_text=edit_text if edit_usable else None,
            char_count_original=o_chars,
            word_count_original=o_words,
            char_count_edited=e_chars,
            word_count_edited=e_words,
            has_paired_transcripts=paired,
            word_repetition_ratio_original=0.05 if orig_usable else None,
            word_repetition_ratio_edited=0.03 if edit_usable else None,
            non_vietnamese_char_ratio_original=0.02 if orig_usable else None,
            non_vietnamese_char_ratio_edited=0.01 if edit_usable else None,
            pair_char_similarity=sim_v,
            pair_cer_proxy=cer_v,
            pair_wer_proxy=wer_v,
            pair_length_ratio=lr_v,
            quality_flags=flags,
        )

    agri_a = "Nông nghiệp đồng bằng phát triển lúa gạo bền vững và thủy sản sạch xuất khẩu sang nhiều thị trường mới trong năm nay."
    agri_b = "Nông dân mở rộng mô hình lúa gạo hữu cơ kết hợp nuôi trồng thủy sản sạch giúp nâng cao giá trị nông sản xuất khẩu."
    agri_c = "Hợp tác xã nông nghiệp đầu tư hệ thống tưới tiết kiệm cho vùng trồng lúa gạo và kiểm soát chất lượng thủy sản sạch."
    traf_a = "Giao thông đô thị triển khai tuyến đường sắt trên cao giảm ùn tắc cầu đường và nâng cấp hạ tầng xe buýt công cộng."
    traf_b = "Dự án mở rộng cầu đường và cải tạo nút giao thông đô thị góp phần giảm thời gian đi lại cho người dân khu vực trung tâm."
    traf_c = "Cơ quan quản lý giao thông tăng cường điều tiết tại các tuyến đường lớn và mở thêm bãi đỗ xe buýt đô thị hiện đại."
    med_a = "Ngành y tế đẩy mạnh tiêm chủng vắc xin phòng bệnh tại các bệnh viện tuyến cơ sở và tăng cường khám chữa bệnh từ xa."
    med_b = "Bệnh viện trung ương ứng dụng hồ sơ sức khỏe điện tử nâng cao hiệu quả chăm sóc y tế và phân phối vắc xin an toàn."
    med_c = "Chương trình y tế cộng đồng tập trung phòng chống dịch bệnh theo mùa và hỗ trợ thiết bị chẩn đoán cho bệnh viện huyện."

    records = [
        # 3 nhóm chủ đề (9 singleton) với 5 dải CER gồm cả > 1.0 và extreme length_ratio
        _mk_rec(
            1,
            cluster_id="dup_0001",
            cluster_size=1,
            match_type="unique",
            orig_text=agri_a,
            edit_text=agri_a,
            audio_duration=12.0,
            pair_cer=0.005,
            pair_wer=0.01,
            pair_sim=0.995,
            pair_lr=1.0,
        ),
        _mk_rec(
            2,
            cluster_id="dup_0002",
            cluster_size=1,
            match_type="unique",
            orig_text=agri_b,
            edit_text=agri_b,
            audio_duration=18.0,
            pair_cer=0.06,
            pair_wer=0.08,
            pair_sim=0.94,
            pair_lr=0.95,
        ),
        _mk_rec(
            3,
            cluster_id="dup_0003",
            cluster_size=1,
            match_type="unique",
            orig_text=agri_c,
            edit_text=agri_c,
            audio_duration=24.0,
            pair_cer=0.16,
            pair_wer=0.22,
            pair_sim=0.84,
            pair_lr=1.08,
        ),
        _mk_rec(
            4,
            cluster_id="dup_0004",
            cluster_size=1,
            match_type="unique",
            orig_text=traf_a,
            edit_text=traf_a,
            audio_duration=30.0,
            pair_cer=0.35,
            pair_wer=0.45,
            pair_sim=0.65,
            pair_lr=0.42,
        ),
        _mk_rec(
            5,
            cluster_id="dup_0005",
            cluster_size=1,
            match_type="unique",
            orig_text=traf_b,
            edit_text=traf_b,
            audio_duration=42.0,
            pair_cer=1.25,
            pair_wer=1.40,
            pair_sim=0.25,
            pair_lr=2.45,
            extra_flags=(QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL,),
        ),
        _mk_rec(
            6,
            cluster_id="dup_0006",
            cluster_size=1,
            match_type="unique",
            orig_text=traf_c,
            edit_text=traf_c,
            audio_duration=0.4,
            pair_cer=0.04,
            pair_wer=0.05,
            pair_sim=0.96,
            pair_lr=1.0,
        ),
        _mk_rec(
            7,
            cluster_id="dup_0007",
            cluster_size=1,
            match_type="unique",
            orig_text=med_a,
            edit_text=med_a,
            audio_duration=16.0,
            pair_cer=0.12,
            pair_wer=0.15,
            pair_sim=0.88,
            pair_lr=1.0,
        ),
        _mk_rec(
            8,
            cluster_id="dup_0008",
            cluster_size=1,
            match_type="unique",
            orig_text=med_b,
            edit_text=med_b,
            audio_duration=22.0,
            pair_cer=0.28,
            pair_wer=0.33,
            pair_sim=0.72,
            pair_lr=1.05,
        ),
        _mk_rec(
            9,
            cluster_id="dup_0009",
            cluster_size=1,
            match_type="unique",
            orig_text=med_c,
            edit_text=med_c,
            audio_duration=None,
            pair_cer=0.01,
            pair_wer=0.02,
            pair_sim=0.99,
            pair_lr=1.0,
        ),
        # Cụm exact size=2 (1 cặp nội cụm)
        _mk_rec(
            10,
            cluster_id="dup_0010",
            cluster_size=2,
            match_type="exact",
            orig_text=agri_a,
            edit_text=agri_a,
            audio_duration=20.0,
            pair_cer=0.0,
            pair_wer=0.0,
            pair_sim=1.0,
            pair_lr=1.0,
        ),
        _mk_rec(
            11,
            cluster_id="dup_0010",
            cluster_size=2,
            match_type="exact",
            orig_text=agri_a,
            edit_text=agri_a,
            audio_duration=None,
            pair_cer=0.0,
            pair_wer=0.0,
            pair_sim=1.0,
            pair_lr=1.0,
        ),
        # Cụm near size=3 (3 cặp nội cụm) với chuỗi chaining nhẹ
        _mk_rec(
            12,
            cluster_id="dup_0011",
            cluster_size=3,
            match_type="near",
            orig_text=traf_a,
            edit_text=traf_a,
            audio_duration=28.0,
            pair_cer=0.05,
            pair_wer=0.07,
            pair_sim=0.95,
            pair_lr=1.0,
        ),
        _mk_rec(
            13,
            cluster_id="dup_0011",
            cluster_size=3,
            match_type="near",
            orig_text=traf_a + " cập nhật mới",
            edit_text=traf_a + " cập nhật mới",
            audio_duration=28.5,
            pair_cer=0.05,
            pair_wer=0.07,
            pair_sim=0.95,
            pair_lr=1.0,
        ),
        _mk_rec(
            14,
            cluster_id="dup_0011",
            cluster_size=3,
            match_type="near",
            orig_text=traf_a + " cập nhật mới sáng nay tại trung tâm",
            edit_text=traf_a + " cập nhật mới sáng nay tại trung tâm",
            audio_duration=29.0,
            pair_cer=0.05,
            pair_wer=0.07,
            pair_sim=0.95,
            pair_lr=1.0,
        ),
        # Ca tổ hợp phương thức thiếu (100, 010, 000) & cờ chồng lấp
        _mk_rec(
            15,
            cluster_id="dup_0012",
            cluster_size=1,
            match_type="unique",
            orig_text="Bản tin ngắn thử nghiệm",
            edit_text=None,
            has_orig=True,
            has_edit=False,
            audio_duration=None,
            extra_flags=(
                QualityFlag.TOO_SHORT_ORIGINAL,
                QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL,
            ),
        ),
        _mk_rec(
            16,
            cluster_id="dup_0013",
            cluster_size=1,
            match_type="unique",
            orig_text=None,
            edit_text=None,
            has_orig=False,
            has_edit=False,
            audio_duration=None,
            extra_flags=(QualityFlag.CORRUPT_ORIGINAL_DOCX,),
        ),
    ]
    return records


def _write_step09_full_local_yaml(
    tmp_repo: Path,
    *,
    output_dir: str = "artifacts/reports/step09_full_demo",
    enable_phobert: bool = True,
    enable_bamibert: bool = True,
    export_manual_review: bool = True,
    export_csv: bool = True,
    export_markdown: bool = True,
    export_json: bool = True,
    missing_policy: str = "warn_and_skip_exact",
    k_values: list[int] | None = None,
) -> Path:
    import yaml

    local_cfg = {
        "paths": {"output_dir": output_dir},
        "token_analysis": {
            "missing_tokenizer_policy": missing_policy,
            "comparison_thresholds": [16, 32, 64, 256, 2048],
            "overlap_tokens": 4,
            "tfidf": {"enabled": True, "profile": "vi_unigram_bigram_v1"},
            "models": [
                {
                    "name": "phobert_base_v2",
                    "mode": "exact",
                    "checkpoint_id": "vinai/phobert-base-v2",
                    "tokenizer_revision": "main",
                    "local_path": "local_toks/phobert",
                    "word_segmentation": "pyvi",
                    "checkpoint_max_length": 256,
                    "special_tokens": 2,
                    "is_priority_model": True,
                    "enabled": enable_phobert,
                },
                {
                    "name": "bamibert",
                    "mode": "exact",
                    "checkpoint_id": "Qualcomm-AI-Research/BamiBERT",
                    "tokenizer_revision": "main",
                    "local_path": "local_toks/bamibert",
                    "word_segmentation": "none",
                    "checkpoint_max_length": 2048,
                    "special_tokens": 2,
                    "is_priority_model": True,
                    "enabled": enable_bamibert,
                },
            ],
        },
        "topic_discovery": {
            "k_values": k_values if k_values is not None else [2, 3, 4],
            "tfidf_min_df": 2,
            "tfidf_max_df": 0.95,
            "min_char_length": 40,
            "stability_seeds": [42, 43],
            "top_k_keywords": 8,
            "representatives_per_cluster": 3,
        },
        "reporting": {
            "export_csv_tables": export_csv,
            "export_markdown": export_markdown,
            "export_json": export_json,
            "export_manual_review_bundles": export_manual_review,
        },
    }
    p = tmp_repo / "configs" / "step09.local.yaml"
    p.write_text(
        yaml.safe_dump(local_cfg, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return p


def test_step09_full_e2e_api_and_cli_emits_all_8_figures_and_passes_schema(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Nhóm 1: E2E full 7 module thật + 8 PNG + Markdown + JSON Schema + không đọc manifest.jsonl."""
    import re

    from vov_data_analysis.report import verify_eda_outputs
    from vov_data_analysis.visualization import CANONICAL_FIGURE_FILENAMES

    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg_path = _write_step09_full_local_yaml(
        tmp_repo, output_dir="artifacts/reports/e2e_full_cli"
    )

    real_loader = pipeline_mod.load_verified_corpus
    loader_calls = 0

    def _spy_loader(*args: Any, **kwargs: Any) -> LoadedCorpus:
        nonlocal loader_calls
        loader_calls += 1
        return real_loader(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "load_verified_corpus", _spy_loader)

    rc = cli_eda.main(
        ["--config", str(base_cfg_path), "--local-config", str(local_cfg_path)],
        repo_root=tmp_repo,
    )
    cap = capsys.readouterr()
    assert rc == 0, cap.err
    assert "[FULL-RUN]" in cap.out
    assert loader_calls == 1

    out_dir = tmp_repo / "artifacts" / "reports" / "e2e_full_cli"
    summary_raw = (out_dir / "eda_summary.json").read_text(encoding="utf-8")
    summary = EdaSummaryReport.model_validate_json(summary_raw)
    assert summary.technical_status == TechnicalStatus.COMPLETE
    assert summary.review_status == ReviewStatus.PENDING_HUMAN_REVIEW
    assert summary.category_audit is None
    assert summary.token_analysis is not None
    assert summary.token_analysis.gate3_ready_for_decision is False
    assert len(summary.module_executions) == 8
    assert all(r.status != ModuleRunState.NOT_RUN for r in summary.module_executions)
    cat_rec = next(
        r for r in summary.module_executions if r.module_name == "category_audit"
    )
    assert cat_rec.status == ModuleRunState.SKIPPED
    assert cat_rec.reason == "excluded_by_project_scope"
    assert cat_rec.duration_sec is None

    schema_dict = json.loads(
        (REAL_REPO_ROOT / "schemas" / "eda_report.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema_dict).validate(json.loads(summary_raw))

    # Đủ 8 hình PNG thật và mọi liên kết tương đối trong eda_report.md đều tồn tại.
    fig_dir = out_dir / "figures"
    for fname in CANONICAL_FIGURE_FILENAMES:
        assert (fig_dir / fname).is_file(), f"Missing {fname}"
    md_text = (out_dir / "eda_report.md").read_text(encoding="utf-8")
    for rel_link in re.findall(r"\]\(((?:figures|tables)/[^)]+)\)", md_text):
        assert (out_dir / rel_link).is_file(), f"Broken markdown link: {rel_link}"

    # Xác minh manifest Lớp 1 thành công.
    verified = verify_eda_outputs(out_dir / "eda_manifest.json", repo_root=tmp_repo)
    assert verified.technical_status == TechnicalStatus.COMPLETE

    # Chạy --modules liệt kê ĐỦ 7 module hoạt động vẫn PHẢI là PARTIAL và vẫn bị chặn ghi eda_v1.
    rc_p7_v1 = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--output-dir",
            "artifacts/reports/eda_v1",
            "--modules",
            *ACTIVE_ANALYSIS_MODULES,
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_p7_v1 == 2

    rc_p7 = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--output-dir",
            "artifacts/reports/partial_all_7",
            "--modules",
            *ACTIVE_ANALYSIS_MODULES,
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_p7 == 0
    s_p7 = EdaSummaryReport.model_validate_json(
        (
            tmp_repo / "artifacts" / "reports" / "partial_all_7" / "eda_summary.json"
        ).read_text(encoding="utf-8")
    )
    assert s_p7.technical_status == TechnicalStatus.PARTIAL


def test_step09_missing_data_skip_policies_and_no_empty_full_success(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Nhóm 2: kiểm tra skip khi thiếu tokenizer/audio/ASR/K, 1 encoder, module tắt & cấm full rỗng."""
    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    # Ca 1: chỉ bật 1 encoder (BamiBERT), thiếu PhoBERT -> hình 04 vẫn xuất hiện với ghi chú encoder kia skipped
    cfg_one = load_analysis_config(
        base_cfg_path,
        local_config_path=_write_step09_full_local_yaml(
            tmp_repo,
            output_dir="artifacts/reports/one_encoder",
            enable_phobert=False,
            enable_bamibert=True,
        ),
        repo_root=tmp_repo,
    )
    res_one = run_eda_pipeline(cfg_one, repo_root=tmp_repo)
    assert res_one.mode == "full"
    assert res_one.technical_status == TechnicalStatus.COMPLETE
    assert any(
        f.filename == "04_token_overflow_comparison.png" for f in res_one.figures
    )

    # Ca 2: thiếu cả 2 tokenizer exact với policy warn_and_skip_exact -> bỏ hình 04, vẫn complete có giải thích
    shutil.rmtree(tmp_repo / "local_toks" / "phobert")
    shutil.rmtree(tmp_repo / "local_toks" / "bamibert")
    cfg_no_tok = load_analysis_config(
        base_cfg_path,
        local_config_path=_write_step09_full_local_yaml(
            tmp_repo,
            output_dir="artifacts/reports/no_tok_warn",
            missing_policy="warn_and_skip_exact",
        ),
        repo_root=tmp_repo,
    )
    res_no_tok = run_eda_pipeline(cfg_no_tok, repo_root=tmp_repo)
    assert res_no_tok.technical_status == TechnicalStatus.COMPLETE
    assert not any(
        f.filename == "04_token_overflow_comparison.png" for f in res_no_tok.figures
    )
    md_no_tok = (res_no_tok.output_dir / "eda_report.md").read_text(encoding="utf-8")  # type: ignore[operator]
    assert "04_token_overflow_comparison.png" in md_no_tok
    assert "Bỏ qua" in md_no_tok

    # Ca 3: missing_tokenizer_policy=fail -> fail sạch
    cfg_fail_tok = load_analysis_config(
        base_cfg_path,
        local_config_path=_write_step09_full_local_yaml(
            tmp_repo,
            output_dir="artifacts/reports/no_tok_fail",
            missing_policy="fail",
        ),
        repo_root=tmp_repo,
    )
    with pytest.raises(pipeline_mod.PipelineExecutionError) as exc_fail_tok:
        run_eda_pipeline(cfg_fail_tok, repo_root=tmp_repo)
    assert exc_fail_tok.value.error_code == "missing_local_tokenizer"

    # Ca 4: tắt 1 module đơn lẻ trong full -> ghi SKIPPED reason='disabled_in_config', không có NOT_RUN
    cfg_one_off = load_analysis_config(
        base_cfg_path,
        local_config_path=_write_step09_full_local_yaml(
            tmp_repo,
            output_dir="artifacts/reports/one_mod_off",
            missing_policy="warn_and_skip_exact",
        ),
        cli_overrides={"enabled_modules": {"audio_stats": False}},
        repo_root=tmp_repo,
    )
    res_one_off = run_eda_pipeline(cfg_one_off, repo_root=tmp_repo)
    assert res_one_off.technical_status == TechnicalStatus.COMPLETE
    assert res_one_off.summary is not None
    au_rec = next(
        r
        for r in res_one_off.summary.module_executions
        if r.module_name == "audio_stats"
    )
    assert au_rec.status == ModuleRunState.SKIPPED
    assert au_rec.reason == "disabled_in_config"
    assert all(
        r.status != ModuleRunState.NOT_RUN
        for r in res_one_off.summary.module_executions
    )
    assert not any(
        f.filename == "05_audio_duration_and_correlation.png"
        for f in res_one_off.figures
    )

    # Ca 5: tắt toàn bộ 7 module -> chặn không cho xuất full rỗng
    cfg_all_off = load_analysis_config(
        base_cfg_path,
        cli_overrides={
            "paths": {"output_dir": "artifacts/reports/all_off"},
            "enabled_modules": {name: False for name in ACTIVE_ANALYSIS_MODULES},
        },
        repo_root=tmp_repo,
    )
    with pytest.raises(PipelineSelectionError) as exc_off:
        run_eda_pipeline(cfg_all_off, repo_root=tmp_repo)
    assert exc_off.value.error_code == "no_runnable_modules"

    # Ca 6: dữ liệu thưa (không cặp ASR, không audio, chỉ singleton, K bất khả thi)
    sparse_records = [
        records[14].model_copy(
            update={
                "duplicate_cluster_id": "dup_0001",
                "duplicate_cluster_size": 1,
                "duplicate_match_type": "unique",
            }
        ),
        records[15].model_copy(
            update={
                "duplicate_cluster_id": "dup_0002",
                "duplicate_cluster_size": 1,
                "duplicate_match_type": "unique",
            }
        ),
    ]
    publish_phase02_outputs(tmp_repo, sparse_records, from_interim=True)
    cfg_sparse = load_analysis_config(
        base_cfg_path,
        local_config_path=_write_step09_full_local_yaml(
            tmp_repo,
            output_dir="artifacts/reports/sparse_full",
            missing_policy="warn_and_skip_exact",
            k_values=[5, 6],
        ),
        repo_root=tmp_repo,
    )
    res_sparse = run_eda_pipeline(cfg_sparse, repo_root=tmp_repo)
    assert res_sparse.technical_status == TechnicalStatus.COMPLETE
    sparse_figs = {f.filename for f in res_sparse.figures}
    assert "05_audio_duration_and_correlation.png" not in sparse_figs
    assert "06_dedup_cluster_and_similarity.png" in sparse_figs
    assert "07_asr_divergence_distribution.png" not in sparse_figs
    assert "08_topic_k_selection_and_sizes.png" not in sparse_figs
    md_sparse = (res_sparse.output_dir / "eda_report.md").read_text(encoding="utf-8")  # type: ignore[operator]
    assert "05_audio_duration_and_correlation.png" in md_sparse
    assert "07_asr_divergence_distribution.png" in md_sparse
    assert "08_topic_k_selection_and_sizes.png" in md_sparse


def test_step09_trial_full_blocked_from_eda_v1_and_runner_called_once(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Chứng minh mỗi runner trong 7 runner chỉ chạy 1 lần trong full & trial bị chặn khỏi eda_v1."""
    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, is_trial_run=True, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    local_v1 = _write_step09_full_local_yaml(
        tmp_repo, output_dir="artifacts/reports/eda_v1", export_manual_review=False
    )

    rc_block = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_v1),
            "--allow-trial-input",
        ],
        repo_root=tmp_repo,
    )
    cap_block = capsys.readouterr()
    assert rc_block == 2
    assert "reserved_official_output_dir_for_trial" in cap_block.err
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()

    call_counts = {name: 0 for name in ACTIVE_ANALYSIS_MODULES}
    real_reg = pipeline_mod._build_module_registry()

    def _wrap(mod_name: str, fn: Any) -> Any:
        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            call_counts[mod_name] += 1
            return fn(*args, **kwargs)

        return _wrapped

    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {k: _wrap(k, v) for k, v in real_reg.items()},
    )
    local_ok = _write_step09_full_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/trial_full_ok",
        export_manual_review=False,
    )
    rc_ok = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_ok),
            "--allow-trial-input",
        ],
        repo_root=tmp_repo,
    )
    cap_ok = capsys.readouterr()
    assert rc_ok == 0, cap_ok.err
    assert all(cnt == 1 for cnt in call_counts.values()), call_counts
    out_trial = tmp_repo / "artifacts" / "reports" / "trial_full_ok"
    s_trial = EdaSummaryReport.model_validate_json(
        (out_trial / "eda_summary.json").read_text(encoding="utf-8")
    )
    assert s_trial.is_trial_input is True
    assert s_trial.technical_status == TechnicalStatus.COMPLETE


def test_step09_reproducibility_fixed_clock_raw_bytes_and_normal_dynamic_fields(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Nhóm 7: (a) cố định clock/duration/UUID -> byte eda_summary.json khớp 100%; (b) bình thường chỉ khác trường động."""
    import uuid as uuid_mod
    from datetime import UTC, datetime

    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg_path = _write_step09_full_local_yaml(
        tmp_repo, output_dir="artifacts/reports/repro_fixed_1"
    )

    fixed_dt = datetime(2026, 12, 19, 10, 0, 0, tzinfo=UTC)

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return fixed_dt if tz is not None else fixed_dt.replace(tzinfo=None)

    class _FixedUUID:
        hex = "abcdef0123456789abcdef0123456789"

    # (a) Cố định đồng hồ, monotonic duration & UUID
    with monkeypatch.context() as mp:
        mp.setattr(pipeline_mod, "datetime", _FixedDatetime)
        mp.setattr(pipeline_mod.time, "monotonic", lambda: 100.0)
        mp.setattr(uuid_mod, "uuid4", _FixedUUID)
        cfg1 = load_analysis_config(
            base_cfg_path, local_config_path=local_cfg_path, repo_root=tmp_repo
        )
        res1 = run_eda_pipeline(cfg1, repo_root=tmp_repo)
        cfg2 = load_analysis_config(
            base_cfg_path,
            local_config_path=local_cfg_path,
            cli_overrides={"paths": {"output_dir": "artifacts/reports/repro_fixed_2"}},
            repo_root=tmp_repo,
        )
        res2 = run_eda_pipeline(cfg2, repo_root=tmp_repo)

    raw_s1 = (res1.output_dir / "eda_summary.json").read_bytes()  # type: ignore[operator]
    raw_s2 = (res2.output_dir / "eda_summary.json").read_bytes()  # type: ignore[operator]
    assert raw_s1 == raw_s2

    # (b) Chạy bình thường: đối chiếu mọi trường tĩnh khớp tuyệt đối, liệt kê rõ trường động.
    cfg_n1 = load_analysis_config(
        base_cfg_path,
        local_config_path=local_cfg_path,
        cli_overrides={"paths": {"output_dir": "artifacts/reports/repro_norm_1"}},
        repo_root=tmp_repo,
    )
    cfg_n2 = load_analysis_config(
        base_cfg_path,
        local_config_path=local_cfg_path,
        cli_overrides={"paths": {"output_dir": "artifacts/reports/repro_norm_2"}},
        repo_root=tmp_repo,
    )
    rn1 = run_eda_pipeline(cfg_n1, repo_root=tmp_repo)
    rn2 = run_eda_pipeline(cfg_n2, repo_root=tmp_repo)
    d1 = json.loads((rn1.output_dir / "eda_summary.json").read_text(encoding="utf-8"))  # type: ignore[operator]
    d2 = json.loads((rn2.output_dir / "eda_summary.json").read_text(encoding="utf-8"))  # type: ignore[operator]
    assert d1["run_id"] != d2["run_id"]
    for d in (d1, d2):
        d.pop("run_id")
        for m in d["module_executions"]:
            m.pop("duration_sec")
    assert d1 == d2


# ==============================================================================
# Step 09 Revision 01: Regression Tests (R1 positive, R2, R3, R4)
# ==============================================================================


def test_rev01_r1_positive_cli_full_force_trial_and_partial(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """R1 dương: --config chạy full (+ --force-overwrite), --allow-trial-input --output-dir chạy full trial, --modules luôn partial."""
    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, is_trial_run=True, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg_path = _write_step09_full_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/r1_full_trial",
        export_manual_review=False,
    )

    rc_full = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--allow-trial-input",
        ],
        repo_root=tmp_repo,
    )
    cap_full = capsys.readouterr()
    assert rc_full == 0, cap_full.err
    assert "[FULL-RUN]" in cap_full.out

    # --config + --force-overwrite trên đích hợp lệ phải thành công
    rc_force = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--allow-trial-input",
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    cap_force = capsys.readouterr()
    assert rc_force == 0, cap_force.err
    assert "[FULL-RUN]" in cap_force.out

    # Cách gọi kiến trúc: --allow-trial-input --output-dir artifacts/reports/eda_trial
    rc_arch = cli_eda.main(
        [
            "--allow-trial-input",
            "--output-dir",
            "artifacts/reports/eda_trial_arch",
        ],
        repo_root=tmp_repo,
    )
    cap_arch = capsys.readouterr()
    assert rc_arch == 0, cap_arch.err
    assert "[FULL-RUN]" in cap_arch.out

    # --modules luôn là partial
    rc_part = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--allow-trial-input",
            "--modules",
            "corpus_stats",
            "--output-dir",
            "artifacts/reports/r1_partial",
        ],
        repo_root=tmp_repo,
    )
    cap_part = capsys.readouterr()
    assert rc_part == 0, cap_part.err
    assert "[PARTIAL-RUN]" in cap_part.out
    s_part = EdaSummaryReport.model_validate_json(
        (
            tmp_repo / "artifacts" / "reports" / "r1_partial" / "eda_summary.json"
        ).read_text(encoding="utf-8")
    )
    assert s_part.technical_status == TechnicalStatus.PARTIAL


def _write_fake_site_pkgs_for_pyvi_subprocess(
    site_dir: Path,
    *,
    include_pyvi: bool = True,
    pyvi_version: str = "0.1.1-subproc",
    tokenize_callable: bool = True,
) -> None:
    """Tạo fake `transformers` + `pyvi` (__init__.py tối giản KHÔNG import ViTokenizer) chỉ dùng ở biên subprocess test."""
    import shutil as _shutil

    if site_dir.exists():
        _shutil.rmtree(site_dir)
    site_dir.mkdir(parents=True, exist_ok=True)

    tf_pkg = site_dir / "transformers"
    tf_pkg.mkdir()
    (tf_pkg / "__init__.py").write_text(
        (
            "__version__ = '4.51.0-subproc'\n"
            "class _MockTok:\n"
            "    chat_template = 'subproc_mock_v1'\n"
            "    def encode(self, text, *, add_special_tokens=True, truncation=False, padding=False):\n"
            "        content = [100 + i for i in range(len(text.split()))]\n"
            "        return ([2] + content + [3]) if add_special_tokens else content\n"
            "class AutoTokenizer:\n"
            "    @staticmethod\n"
            "    def from_pretrained(path, **kwargs):\n"
            "        return _MockTok()\n"
        ),
        encoding="utf-8",
    )

    if include_pyvi:
        pv_pkg = site_dir / "pyvi"
        pv_pkg.mkdir()
        # Cố ý KHÔNG import ViTokenizer trong __init__.py để tái hiện đúng lỗi R2.
        (pv_pkg / "__init__.py").write_text(
            f"__version__ = {pyvi_version!r}\n",
            encoding="utf-8",
        )
        if tokenize_callable:
            tok_body = (
                "def tokenize(text):\n"
                "    w = text.split()\n"
                "    return (f'{w[0]}_{w[1]} ' + ' '.join(w[2:])) if len(w) >= 2 else text\n"
            )
        else:
            tok_body = "tokenize = 'not_callable'\n"
        (pv_pkg / "ViTokenizer.py").write_text(tok_body, encoding="utf-8")


def test_rev01_r2_fresh_subprocess_lazy_pyvi_submodule_import(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """R2: subprocess Python mới với pyvi/__init__.py chưa import ViTokenizer vẫn phải qua --report-only."""
    import os

    _copy_distinct_mock_tokenizers(tmp_repo)
    records = _build_rich_step09_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg_path = _write_step09_full_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/r2_src",
        export_manual_review=False,
    )

    site_dir = tmp_repo.parent / "fake_site_r2"
    _write_fake_site_pkgs_for_pyvi_subprocess(
        site_dir, include_pyvi=True, pyvi_version="0.1.1-subproc"
    )
    cli_script = str(REAL_REPO_ROOT / "scripts" / "run_eda.py")
    base_env = dict(os.environ)
    base_env["HF_HUB_OFFLINE"] = "1"
    base_env["TRANSFORMERS_OFFLINE"] = "1"
    base_env["MPLBACKEND"] = "Agg"
    base_env["OMP_NUM_THREADS"] = "1"
    base_env["MKL_NUM_THREADS"] = "1"
    base_env["OPENBLAS_NUM_THREADS"] = "1"
    base_env["PYTHONPATH"] = str(site_dir) + os.pathsep + str(REAL_REPO_ROOT)

    # Dùng wrapper nhỏ để truyền repo_root=tmp_repo trong subprocess Python hoàn toàn mới.
    def _run_cli_subproc(argv_list: list[str]) -> subprocess.CompletedProcess[str]:
        code = (
            "import pathlib, sys; "
            "from scripts import run_eda; "
            f"raise SystemExit(run_eda.main({argv_list!r}, repo_root=pathlib.Path({str(tmp_repo)!r})))"
        )
        _ = cli_script
        return subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REAL_REPO_ROOT),
            env=base_env,
            capture_output=True,
            text=True,
            check=False,
        )

    proc_full = _run_cli_subproc(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
        ]
    )
    assert proc_full.returncode == 0, proc_full.stderr + proc_full.stdout

    # Fresh Python process BEFORE any import of pyvi.ViTokenizer!
    proc_ro = _run_cli_subproc(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/r2_src",
            "--output-dir",
            "artifacts/reports/r2_dst_ok",
        ]
    )
    assert proc_ro.returncode == 0, proc_ro.stderr + proc_ro.stdout
    assert (
        tmp_repo / "artifacts" / "reports" / "r2_dst_ok" / "eda_report.md"
    ).is_file()

    # Negative 1: đổi version pyvi -> resource_fingerprint_mismatch
    _write_fake_site_pkgs_for_pyvi_subprocess(
        site_dir, include_pyvi=True, pyvi_version="0.2.0-changed"
    )
    proc_ver = _run_cli_subproc(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/r2_src",
            "--output-dir",
            "artifacts/reports/r2_dst_bad_ver",
        ]
    )
    assert proc_ver.returncode == 1
    assert "resource_fingerprint_mismatch" in proc_ver.stderr

    # Negative 2: ViTokenizer.tokenize không callable -> resource_fingerprint_mismatch
    _write_fake_site_pkgs_for_pyvi_subprocess(
        site_dir,
        include_pyvi=True,
        pyvi_version="0.1.1-subproc",
        tokenize_callable=False,
    )
    proc_nc = _run_cli_subproc(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/r2_src",
            "--output-dir",
            "artifacts/reports/r2_dst_bad_nc",
        ]
    )
    assert proc_nc.returncode == 1
    assert "resource_fingerprint_mismatch" in proc_nc.stderr

    # Negative 3: thiếu pyvi -> resource_fingerprint_mismatch
    _write_fake_site_pkgs_for_pyvi_subprocess(site_dir, include_pyvi=False)
    proc_miss = _run_cli_subproc(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/r2_src",
            "--output-dir",
            "artifacts/reports/r2_dst_bad_miss",
        ]
    )
    assert proc_miss.returncode == 1
    assert "resource_fingerprint_mismatch" in proc_miss.stderr

    # Negative 4: phục hồi pyvi nhưng sửa 1 byte tokenizer.json -> resource_fingerprint_mismatch
    _write_fake_site_pkgs_for_pyvi_subprocess(
        site_dir, include_pyvi=True, pyvi_version="0.1.1-subproc"
    )
    tok_json = tmp_repo / "local_toks" / "phobert" / "tokenizer.json"
    orig_tok_b = tok_json.read_bytes()
    tok_json.write_bytes(orig_tok_b + b" ")
    proc_tok = _run_cli_subproc(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/r2_src",
            "--output-dir",
            "artifacts/reports/r2_dst_bad_tok",
        ]
    )
    tok_json.write_bytes(orig_tok_b)
    assert proc_tok.returncode == 1
    assert "resource_fingerprint_mismatch" in proc_tok.stderr

    for bad_name in (
        "r2_dst_bad_ver",
        "r2_dst_bad_nc",
        "r2_dst_bad_miss",
        "r2_dst_bad_tok",
    ):
        assert not (tmp_repo / "artifacts" / "reports" / bad_name).exists()


def test_rev01_r3_audio_float_round_trip_and_csv_disabled_evidence(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """R3: giữ chính xác bit float `58880/44100` khi đọc CSV và phân biệt thiếu bằng chứng khi tắt CSV."""
    import wave

    from vov_data_analysis import report as report_mod
    from vov_data_analysis.audio_stats import (
        _build_resource_fingerprints,
        _make_audio_summary_dataframe,
    )
    from vov_data_analysis.report import _validate_dataframe_payload

    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    cfg = load_analysis_config(base_cfg_path, repo_root=tmp_repo)

    # 1. Unit test helper trên các float không tròn + hàng error + hàng ineligible/null
    d_exact = 58880 / 44100  # 1.3351473922902495
    rows = [
        {
            "row_no": 1,
            "extension_group": "wav",
            "eligible": True,
            "probe_status": "success",
            "probe_error_code": None,
            "probe_backend": "mutagen",
            "mutagen_error_code": None,
            "ffprobe_attempted": False,
            "ffprobe_error_code": None,
            "fallback_used": False,
            "ffprobe_available": False,
            "duration_sec": d_exact,
            "sample_rate_hz": 44100,
            "bitrate_bps": 705600,
            "codec": "pcm_wav",
            "too_short_for_rate": False,
            "original_usable": True,
            "char_count_original": 100,
            "word_count_original": 20,
            "words_per_minute": 898.7,
            "chars_per_second": 74.9,
            "duration_outlier": False,
            "wpm_outlier": False,
            "cps_outlier": False,
            "any_outlier": False,
            "long_sparse_review": False,
        },
        {
            "row_no": 2,
            "extension_group": "wav",
            "eligible": True,
            "probe_status": "success",
            "probe_error_code": None,
            "probe_backend": "mutagen",
            "mutagen_error_code": None,
            "ffprobe_attempted": False,
            "ffprobe_error_code": None,
            "fallback_used": False,
            "ffprobe_available": False,
            "duration_sec": 1.0 / 3.0,
            "sample_rate_hz": 16000,
            "bitrate_bps": 256000,
            "codec": "pcm_wav",
            "too_short_for_rate": True,
            "original_usable": False,
            "char_count_original": None,
            "word_count_original": None,
            "words_per_minute": None,
            "chars_per_second": None,
            "duration_outlier": False,
            "wpm_outlier": None,
            "cps_outlier": None,
            "any_outlier": False,
            "long_sparse_review": False,
        },
        {
            "row_no": 3,
            "extension_group": "mp3",
            "eligible": True,
            "probe_status": "error",
            "probe_error_code": "mutagen_corrupt_header",
            "probe_backend": None,
            "mutagen_error_code": "mutagen_corrupt_header",
            "ffprobe_attempted": False,
            "ffprobe_error_code": None,
            "fallback_used": False,
            "ffprobe_available": False,
            "duration_sec": None,
            "sample_rate_hz": None,
            "bitrate_bps": None,
            "codec": None,
            "too_short_for_rate": None,
            "original_usable": True,
            "char_count_original": 50,
            "word_count_original": 10,
            "words_per_minute": None,
            "chars_per_second": None,
            "duration_outlier": None,
            "wpm_outlier": None,
            "cps_outlier": None,
            "any_outlier": False,
            "long_sparse_review": False,
        },
        {
            "row_no": 4,
            "extension_group": "unknown",
            "eligible": False,
            "probe_status": "ineligible",
            "probe_error_code": "no_audio",
            "probe_backend": None,
            "mutagen_error_code": None,
            "ffprobe_attempted": False,
            "ffprobe_error_code": None,
            "fallback_used": False,
            "ffprobe_available": False,
            "duration_sec": None,
            "sample_rate_hz": None,
            "bitrate_bps": None,
            "codec": None,
            "too_short_for_rate": None,
            "original_usable": True,
            "char_count_original": 50,
            "word_count_original": 10,
            "words_per_minute": None,
            "chars_per_second": None,
            "duration_outlier": None,
            "wpm_outlier": None,
            "cps_outlier": None,
            "any_outlier": False,
            "long_sparse_review": False,
        },
    ]
    expected_fp = _build_resource_fingerprints(
        config=cfg,
        mutagen_available=True,
        mutagen_version="1.48.1",
        ffprobe_available=False,
        summary_rows=rows,
    )["probe_metadata_digest"]
    csv_bytes = _validate_dataframe_payload(
        _make_audio_summary_dataframe(rows),
        bucket="tables",
        normalized_table_name="audio_summary.csv",
    )
    # Giả lập pandas read_csv bị lệch 1 ULP khi không truyền float_precision="round_trip"
    actual_fp = pipeline_mod._recompute_probe_metadata_digest_from_csv(csv_bytes)
    assert actual_fp == expected_fp

    # 2. E2E full -> report-only với WAV thực đúng 58880 frame @ 44100 Hz (và chặn đổi 1 byte audio)
    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    first_wav_rel = next(r.audio_rel_path for r in records if r.audio_rel_path)
    wav_path = tmp_repo / "vov_data_collector" / "data" / first_wav_rel
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(b"\x00\x00" * 58880)
    records[0] = records[0].model_copy(update={"audio_bytes": wav_path.stat().st_size})
    publish_phase02_outputs(tmp_repo, records, from_interim=True)

    # Cố định float_precision mặc định nếu code không truyền round_trip thì vẫn kiểm chứng trực tiếp bằng spy
    seen_round_trip: list[str | None] = []
    real_read_csv = pipeline_mod.pd.read_csv

    def _spy_read_csv(*args: Any, **kwargs: Any) -> Any:
        seen_round_trip.append(kwargs.get("float_precision"))
        return real_read_csv(*args, **kwargs)

    # Also spy report_mod.pd.read_csv since reusing report helper uses report_mod's pd
    monkeypatch.setattr(pipeline_mod.pd, "read_csv", _spy_read_csv)
    monkeypatch.setattr(report_mod.pd, "read_csv", _spy_read_csv)

    local_csv_on = _write_step09_full_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/r3_csv_on",
        export_manual_review=False,
        export_csv=True,
    )
    rc_full = cli_eda.main(
        ["--config", str(base_cfg_path), "--local-config", str(local_csv_on)],
        repo_root=tmp_repo,
    )
    cap_full = capsys.readouterr()
    assert rc_full == 0, cap_full.err

    seen_round_trip.clear()
    rc_ro = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_csv_on),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/r3_csv_on",
            "--output-dir",
            "artifacts/reports/r3_csv_on_dst",
        ],
        repo_root=tmp_repo,
    )
    cap_ro = capsys.readouterr()
    assert rc_ro == 0, cap_ro.err
    assert all(fp == "round_trip" for fp in seen_round_trip), seen_round_trip

    # Lật 1 byte cuối WAV -> resource_fingerprint_mismatch
    orig_wav = wav_path.read_bytes()
    tampered = bytearray(orig_wav)
    tampered[-1] ^= 0xFF
    wav_path.write_bytes(bytes(tampered))
    rc_tamper = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_csv_on),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/r3_csv_on",
            "--output-dir",
            "artifacts/reports/r3_csv_on_bad",
        ],
        repo_root=tmp_repo,
    )
    cap_tamper = capsys.readouterr()
    wav_path.write_bytes(orig_wav)
    assert rc_tamper == 1 and "resource_fingerprint_mismatch" in cap_tamper.err

    # 3. export_csv_tables=False khi audio_stats completed -> thiếu bằng chứng (insufficient_reuse_evidence)
    local_csv_off = _write_step09_full_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/r3_csv_off",
        export_manual_review=False,
        export_csv=False,
    )
    rc_off = cli_eda.main(
        ["--config", str(base_cfg_path), "--local-config", str(local_csv_off)],
        repo_root=tmp_repo,
    )
    cap_off = capsys.readouterr()
    assert rc_off == 0, cap_off.err

    rc_off_ro = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_csv_off),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/r3_csv_off",
            "--output-dir",
            "artifacts/reports/r3_csv_off_dst",
        ],
        repo_root=tmp_repo,
    )
    cap_off_ro = capsys.readouterr()
    assert rc_off_ro == 1
    assert "insufficient_reuse_evidence" in cap_off_ro.err
    assert not (tmp_repo / "artifacts" / "reports" / "r3_csv_off_dst").exists()


def test_rev01_r4_skipped_module_and_branch_resource_reavailability(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """R4: module/nhánh skipped do thiếu tài nguyên bị từ chối khi tài nguyên xuất hiện lại; module disabled không bị ảnh hưởng."""
    import vov_data_analysis.audio_stats as audio_mod

    _copy_distinct_mock_tokenizers(tmp_repo)
    records = _build_rich_step09_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    # A. audio_stats skipped do không có backend (use_mutagen=False, ffprobe vắng)
    audio_off_cfg = _write_step09_full_local_yaml(
        tmp_repo, output_dir="artifacts/reports/r4_au_skip", export_manual_review=False
    )
    audio_off_cfg.write_text(
        audio_off_cfg.read_text(encoding="utf-8")
        + "\naudio_analysis:\n  use_mutagen: false\n  use_ffprobe_fallback: true\n",
        encoding="utf-8",
    )

    with monkeypatch.context() as mp:
        _install_offline_tokenizer_shims(mp)
        mp.setattr(audio_mod.shutil, "which", lambda name: None)
        mp.setattr(pipeline_mod.shutil, "which", lambda name: None)
        rc_au = cli_eda.main(
            ["--config", str(base_cfg_path), "--local-config", str(audio_off_cfg)],
            repo_root=tmp_repo,
        )
    cap_au = capsys.readouterr()
    assert rc_au == 0, cap_au.err

    # Chặn gọi lại runner/probe/render trong mọi ca report-only
    def _forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("report-only must not call runners/probes/renderers")

    with monkeypatch.context() as mp:
        _install_offline_tokenizer_shims(mp)
        mp.setattr(audio_mod, "probe_audio_file", _forbid)
        mp.setattr(pipeline_mod, "_run_audio_stats_module", _forbid)
        mp.setattr(pipeline_mod, "render_all_figures", _forbid)

        # Vẫn thiếu ffprobe -> report-only thành công
        mp.setattr(audio_mod.shutil, "which", lambda name: None)
        mp.setattr(pipeline_mod.shutil, "which", lambda name: None)
        rc_same = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(audio_off_cfg),
                "--report-only",
                "--from-artifacts",
                "artifacts/reports/r4_au_skip",
                "--output-dir",
                "artifacts/reports/r4_au_same",
            ],
            repo_root=tmp_repo,
        )
        cap_same = capsys.readouterr()
        assert rc_same == 0, cap_same.err

        # Đưa ffprobe trở lại -> phải bị chặn resource_fingerprint_mismatch (kể cả có --force-overwrite)
        mp.setattr(
            audio_mod.shutil,
            "which",
            lambda name: "/usr/bin/ffprobe" if name == "ffprobe" else None,
        )
        mp.setattr(
            pipeline_mod.shutil,
            "which",
            lambda name: "/usr/bin/ffprobe" if name == "ffprobe" else None,
        )
        rc_back = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(audio_off_cfg),
                "--report-only",
                "--from-artifacts",
                "artifacts/reports/r4_au_skip",
                "--output-dir",
                "artifacts/reports/r4_au_back",
                "--force-overwrite",
            ],
            repo_root=tmp_repo,
        )
        cap_back = capsys.readouterr()
        assert rc_back == 1 and "resource_fingerprint_mismatch" in cap_back.err
        assert not (tmp_repo / "artifacts" / "reports" / "r4_au_back").exists()

    # B. audio_stats disabled chủ động -> xuất hiện ffprobe vẫn tái sử dụng bình thường
    au_dis_cfg = _write_step09_full_local_yaml(
        tmp_repo, output_dir="artifacts/reports/r4_au_dis", export_manual_review=False
    )
    au_dis_cfg.write_text(
        au_dis_cfg.read_text(encoding="utf-8")
        + "\nenabled_modules:\n  audio_stats: false\n",
        encoding="utf-8",
    )
    with monkeypatch.context() as mp:
        _install_offline_tokenizer_shims(mp)
        mp.setattr(audio_mod.shutil, "which", lambda name: None)
        mp.setattr(pipeline_mod.shutil, "which", lambda name: None)
        assert (
            cli_eda.main(
                ["--config", str(base_cfg_path), "--local-config", str(au_dis_cfg)],
                repo_root=tmp_repo,
            )
            == 0
        )
        capsys.readouterr()
        mp.setattr(
            audio_mod.shutil,
            "which",
            lambda name: "/usr/bin/ffprobe" if name == "ffprobe" else None,
        )
        mp.setattr(
            pipeline_mod.shutil,
            "which",
            lambda name: "/usr/bin/ffprobe" if name == "ffprobe" else None,
        )
        rc_dis_ro = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(au_dis_cfg),
                "--report-only",
                "--from-artifacts",
                "artifacts/reports/r4_au_dis",
                "--output-dir",
                "artifacts/reports/r4_au_dis_dst",
            ],
            repo_root=tmp_repo,
        )
        cap_dis_ro = capsys.readouterr()
        assert rc_dis_ro == 0, cap_dis_ro.err

    # C. Toàn bộ token_analysis bị skipped do thiếu tokenizer -> khi tokenizer xuất hiện lại phải từ chối
    phobert_dir = tmp_repo / "local_toks" / "phobert"
    bamibert_dir = tmp_repo / "local_toks" / "bamibert"
    phobert_bak = tmp_repo / "local_toks" / "_phobert_bak"
    bamibert_bak = tmp_repo / "local_toks" / "_bamibert_bak"
    shutil.move(str(phobert_dir), str(phobert_bak))
    shutil.move(str(bamibert_dir), str(bamibert_bak))

    tok_skip_cfg = _write_step09_full_local_yaml(
        tmp_repo, output_dir="artifacts/reports/r4_tok_skip", export_manual_review=False
    )
    tok_skip_cfg.write_text(
        tok_skip_cfg.read_text(encoding="utf-8").replace(
            "tfidf:\n    enabled: true", "tfidf:\n    enabled: false"
        ),
        encoding="utf-8",
    )
    # Tắt TF-IDF bằng cách nạp sửa trực tiếp YAML
    import yaml as _yaml

    cfg_d = _yaml.safe_load(tok_skip_cfg.read_text(encoding="utf-8"))
    cfg_d["token_analysis"]["tfidf"]["enabled"] = False
    tok_skip_cfg.write_text(_yaml.safe_dump(cfg_d, sort_keys=False), encoding="utf-8")

    with monkeypatch.context() as mp:
        _install_offline_tokenizer_shims(mp)
        assert (
            cli_eda.main(
                ["--config", str(base_cfg_path), "--local-config", str(tok_skip_cfg)],
                repo_root=tmp_repo,
            )
            == 0
        )
        capsys.readouterr()
        # Vẫn thiếu -> report-only OK
        assert (
            cli_eda.main(
                [
                    "--config",
                    str(base_cfg_path),
                    "--local-config",
                    str(tok_skip_cfg),
                    "--report-only",
                    "--from-artifacts",
                    "artifacts/reports/r4_tok_skip",
                    "--output-dir",
                    "artifacts/reports/r4_tok_same",
                ],
                repo_root=tmp_repo,
            )
            == 0
        )
        capsys.readouterr()
        # Phục hồi tokenizer -> resource_fingerprint_mismatch
        shutil.move(str(phobert_bak), str(phobert_dir))
        shutil.move(str(bamibert_bak), str(bamibert_dir))
        rc_tok_back = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(tok_skip_cfg),
                "--report-only",
                "--from-artifacts",
                "artifacts/reports/r4_tok_skip",
                "--output-dir",
                "artifacts/reports/r4_tok_back",
            ],
            repo_root=tmp_repo,
        )
        cap_tok_back = capsys.readouterr()
        assert rc_tok_back == 1 and "resource_fingerprint_mismatch" in cap_tok_back.err

    # D. transcript_stats PyVi: full chạy khi thiếu pyvi -> khi pyvi xuất hiện phải từ chối
    import types

    pyvi_cfg = _write_step09_full_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/r4_pyvi_miss",
        export_manual_review=False,
    )
    fake_tf = types.ModuleType("transformers")
    fake_tf.__version__ = "4.51.0-synthetic"  # type: ignore[attr-defined]

    class _AT:
        @staticmethod
        def from_pretrained(p: Any, **kw: Any) -> Any:
            return _OfflineMockHFTokenizer()

    fake_tf.AutoTokenizer = _AT  # type: ignore[attr-defined]
    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "transformers", fake_tf)
        mp.setitem(sys.modules, "pyvi", None)
        assert (
            cli_eda.main(
                ["--config", str(base_cfg_path), "--local-config", str(pyvi_cfg)],
                repo_root=tmp_repo,
            )
            == 0
        )
        capsys.readouterr()
        # Vẫn thiếu pyvi -> report-only OK
        assert (
            cli_eda.main(
                [
                    "--config",
                    str(base_cfg_path),
                    "--local-config",
                    str(pyvi_cfg),
                    "--report-only",
                    "--from-artifacts",
                    "artifacts/reports/r4_pyvi_miss",
                    "--output-dir",
                    "artifacts/reports/r4_pyvi_same",
                ],
                repo_root=tmp_repo,
            )
            == 0
        )
        capsys.readouterr()

    # PyVi xuất hiện -> resource_fingerprint_mismatch
    with monkeypatch.context() as mp:
        _install_offline_tokenizer_shims(mp)
        rc_pv_back = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(pyvi_cfg),
                "--report-only",
                "--from-artifacts",
                "artifacts/reports/r4_pyvi_miss",
                "--output-dir",
                "artifacts/reports/r4_pyvi_back",
            ],
            repo_root=tmp_repo,
        )
        cap_pv_back = capsys.readouterr()
        assert rc_pv_back == 1 and "resource_fingerprint_mismatch" in cap_pv_back.err
