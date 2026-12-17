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
    res = run_eda_pipeline(cfg, repo_root=tmp_repo)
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
    assert ro_exc.value.error_code == "report_only_not_implemented"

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
        ["--config", str(base_cfg_path)],
        ["--config", str(base_cfg_path), "--force-overwrite"],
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

    res = run_eda_pipeline(cfg, repo_root=tmp_repo)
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
    assert pipeline_mod._build_module_registry() == {}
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
