"""Kiểm thử Partial Report Publisher (`report.py`), toàn vẹn manifest, TOCTOU, Ctrl+C rollback và path guard (Step 02 Rev 01)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

import vov_data_analysis.pipeline as pipeline_mod
import vov_data_analysis.report as report_mod
from scripts import run_eda as cli_eda
from vov_data_analysis.config import AnalysisConfig, load_analysis_config
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.pipeline import ModuleRunOutput
from vov_data_analysis.report import (
    MANIFEST_FILENAME,
    PublicTableSchema,
    ReportExportError,
    publish_partial_outputs,
    validate_partial_output_dir,
)
from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    CorpusStatsResult,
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
from vov_data_preprocessing.schemas import QualityFlag

HEX_A = "a" * 64
HEX_B = "b" * 64
HEX_C = "c" * 64
HEX_D = "d" * 64


def _snapshot_digest_map(root: Path) -> dict[str, tuple[int, str]]:
    """Ánh xạ toàn bộ tệp dưới `root` thành `{rel_path: (bytes, sha256)}`."""
    snapshot: dict[str, tuple[int, str]] = {}
    for file_path in sorted(root.rglob("*")):
        if file_path.is_file():
            raw = file_path.read_bytes()
            snapshot[file_path.relative_to(root).as_posix()] = (
                len(raw),
                hashlib.sha256(raw).hexdigest(),
            )
    return snapshot


def _build_partial_bundle(
    cfg: AnalysisConfig,
    *,
    run_id: str = "run_partial_01",
    total_records: int = 8,
    resource_fps: dict[str, str] | None = None,
    meta_seed: int | None = None,
    tz: Any = UTC,
    warnings: list[str] | None = None,
) -> tuple[EdaSummaryReport, RunMetadata]:
    fps = InputFingerprints(
        processed_summary_sha256=HEX_A,
        processed_records_sha256=HEX_B,
        interim_meta_sha256=HEX_C,
        phase02_schema_version="1.0.0",
        phase02_total_records=total_records,
        phase02_from_interim=True,
        is_trial_input=False,
    )
    execs: list[ModuleExecutionRecord] = []
    for name in CANONICAL_ANALYSIS_MODULES:
        if name == "corpus_stats":
            execs.append(
                ModuleExecutionRecord(
                    module_name="corpus_stats",
                    status=ModuleRunState.COMPLETED,
                    duration_sec=0.05,
                    resource_fingerprints=resource_fps or {"lexicon": HEX_D},
                )
            )
        elif name == "category_audit":
            execs.append(
                ModuleExecutionRecord(
                    module_name="category_audit",
                    status=ModuleRunState.SKIPPED,
                    duration_sec=None,
                    reason="excluded_by_project_scope",
                )
            )
        else:
            execs.append(
                ModuleExecutionRecord(
                    module_name=name,  # type: ignore[arg-type]
                    status=ModuleRunState.NOT_RUN,
                    duration_sec=None,
                    reason="module_not_registered",
                )
            )

    safe_cfg = cfg.to_safe_snapshot()
    cfg_sha = cfg.config_snapshot_sha256()
    summary = EdaSummaryReport(
        run_id=run_id,
        technical_status=TechnicalStatus.PARTIAL,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=False,
        input_fingerprints=fps,
        safe_config=safe_cfg,
        module_executions=execs,
        corpus_stats=CorpusStatsResult(
            total_records=total_records,
            total_clusters=max(1, total_records - 1),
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
        ),
        warnings=warnings or [],
    )
    meta = RunMetadata(
        run_id=run_id,
        started_at_utc=datetime(2026, 12, 17, 10, 0, tzinfo=tz),
        completed_at_utc=datetime(2026, 12, 17, 10, 0, 1, tzinfo=tz),
        seed=cfg.seed if meta_seed is None else meta_seed,
        git_commit=None,
        input_fingerprints=fps,
        safe_config=safe_cfg,
        config_snapshot_sha256=cfg_sha,
        module_executions=execs,
    )
    return summary, meta


def test_partial_manifest_disk_hashes_write_order_and_manual_review_sensitivity(
    tmp_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kiểm tra SHA-256 thực trên đĩa, thứ tự ghi manifest cuối cùng và bật/tắt manual_review."""
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    out_rel = "artifacts/reports/partial_manifest_check"
    cfg_on = load_analysis_config(
        base_cfg_path,
        cli_overrides={
            "paths": {"output_dir": out_rel},
            "reporting": {"export_manual_review_bundles": True},
        },
        repo_root=tmp_repo,
    )
    summary_on, meta_on = _build_partial_bundle(cfg_on, run_id="run_mr_on")

    write_sequence: list[str] = []
    real_atomic_write = report_mod._atomic_write_bytes

    def _spy_atomic_write(target_path: Path, payload: bytes) -> tuple[int, str]:
        write_sequence.append(target_path.name)
        return real_atomic_write(target_path, payload)

    monkeypatch.setattr(report_mod, "_atomic_write_bytes", _spy_atomic_write)

    pii_sentinel = "SENSITIVE_EXCERPT_ONLY_FOR_LOCAL_REVIEW_777"
    tables = {
        "corpus_summary": pd.DataFrame(
            {"metric": ["total_records", "optional_note"], "value": [8, None]}
        )
    }
    manual_review_tables = {
        "anomaly_review": pd.DataFrame({"sample_idx": [1], "excerpt": [pii_sentinel]})
    }

    manifest = publish_partial_outputs(
        summary=summary_on,
        run_metadata=meta_on,
        tables=tables,
        manual_review_tables=manual_review_tables,
        output_dir=out_rel,
        repo_root=tmp_repo,
    )

    assert write_sequence[-1] == MANIFEST_FILENAME
    assert MANIFEST_FILENAME not in write_sequence[:-1]

    out_dir = tmp_repo / out_rel
    reloaded = EdaOutputManifest.model_validate_json(
        (out_dir / MANIFEST_FILENAME).read_text(encoding="utf-8")
    )
    assert reloaded == manifest

    artifact_paths = [item.relative_path for item in reloaded.artifacts]
    assert len(artifact_paths) == len(set(artifact_paths))
    assert MANIFEST_FILENAME not in artifact_paths
    assert set(artifact_paths) == {
        "eda_summary.json",
        "run_metadata.json",
        "tables/corpus_summary.csv",
        "manual_review/anomaly_review.csv",
    }

    by_rel = {item.relative_path: item for item in reloaded.artifacts}
    for rel_path, item in by_rel.items():
        disk_file = out_dir / rel_path
        disk_bytes = disk_file.read_bytes()
        assert len(disk_bytes) == item.bytes
        assert hashlib.sha256(disk_bytes).hexdigest() == item.sha256

    assert by_rel["tables/corpus_summary.csv"].kind == "table"
    assert by_rel["tables/corpus_summary.csv"].sensitivity == "public_aggregate"
    assert by_rel["manual_review/anomaly_review.csv"].kind == "manual_review"
    assert (
        by_rel["manual_review/anomaly_review.csv"].sensitivity == "local_only_sensitive"
    )

    public_csv = (out_dir / "tables" / "corpus_summary.csv").read_text(encoding="utf-8")
    assert "None" not in public_csv
    for public_rel in (
        "eda_summary.json",
        "run_metadata.json",
        "eda_manifest.json",
        "tables/corpus_summary.csv",
    ):
        assert pii_sentinel not in (out_dir / public_rel).read_text(encoding="utf-8")
    assert pii_sentinel in (out_dir / "manual_review" / "anomaly_review.csv").read_text(
        encoding="utf-8"
    )

    # Hợp lệ với đường dẫn tuyệt đối nội bộ bên trong tmp_repo
    abs_target = tmp_repo / "artifacts" / "reports" / "partial_abs_valid"
    manifest_abs = publish_partial_outputs(
        summary=summary_on,
        run_metadata=meta_on,
        tables=tables,
        manual_review_tables={},
        output_dir=abs_target,
        repo_root=tmp_repo,
    )
    assert manifest_abs.run_id == "run_mr_on"
    assert (abs_target / MANIFEST_FILENAME).is_file()

    # Tắt export_manual_review_bundles -> không sinh manual_review/ và không lộ sentinel
    out_off_rel = "artifacts/reports/partial_mr_off"
    cfg_off = load_analysis_config(
        base_cfg_path,
        cli_overrides={
            "paths": {"output_dir": out_off_rel},
            "reporting": {"export_manual_review_bundles": False},
        },
        repo_root=tmp_repo,
    )
    summary_off, meta_off = _build_partial_bundle(cfg_off, run_id="run_mr_off")
    manifest_off = publish_partial_outputs(
        summary=summary_off,
        run_metadata=meta_off,
        tables=tables,
        manual_review_tables=manual_review_tables,
        output_dir=out_off_rel,
        repo_root=tmp_repo,
    )
    out_off_dir = tmp_repo / out_off_rel
    assert not (out_off_dir / "manual_review").exists()
    assert all(item.kind != "manual_review" for item in manifest_off.artifacts)
    for disk_file in out_off_dir.rglob("*"):
        if disk_file.is_file():
            assert pii_sentinel not in disk_file.read_text(encoding="utf-8")


def test_partial_guards_public_contracts_seed_utc_and_diagnostics(
    tmp_repo: Path,
) -> None:
    """Chặn cột nhạy cảm, giá trị nguồn/path trong cột trung tính, `PublicTableSchema`, sai `seed` và non-UTC."""
    out_rel = "artifacts/reports/guard_tbl"
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={"paths": {"output_dir": out_rel}},
        repo_root=tmp_repo,
    )
    summary, meta = _build_partial_bundle(cfg)

    for forbidden_col in (
        "title",
        "local_key",
        "original_text",
        "existing_category",
        "file_path",
    ):
        with pytest.raises(ReportExportError) as col_exc:
            publish_partial_outputs(
                summary=summary,
                run_metadata=meta,
                tables={"bad_tbl": pd.DataFrame({forbidden_col: ["v1"]})},
                manual_review_tables={},
                output_dir=out_rel,
                repo_root=tmp_repo,
            )
        assert col_exc.value.error_code == "unsafe_public_table_column"

    for bad_name in ("../escape", "nested/tbl", "eda_summary", "CON", ""):
        with pytest.raises(ReportExportError) as name_exc:
            publish_partial_outputs(
                summary=summary,
                run_metadata=meta,
                tables={bad_name: pd.DataFrame({"n": [1]})},
                manual_review_tables={},
                output_dir=out_rel,
                repo_root=tmp_repo,
            )
        assert name_exc.value.error_code == "invalid_table_name"

    with pytest.raises(ReportExportError) as inf_exc:
        publish_partial_outputs(
            summary=summary,
            run_metadata=meta,
            tables={"bad_inf": pd.DataFrame({"x": [float("inf")]})},
            manual_review_tables={},
            output_dir=out_rel,
            repo_root=tmp_repo,
        )
    assert inf_exc.value.error_code == "invalid_numeric_value"

    # Chặn văn bản tự do, đường dẫn cá nhân và giá trị nguồn trong cột trung tính `metric`
    for bad_cell, expected_code in (
        ("C:/Users/alice/private.txt", "unsafe_public_table_value"),
        ("Free form transcript sentence inside table", "unsafe_public_table_value"),
        ("SECRET_SRC_SENTINEL", "source_data_leak_detected"),
    ):
        with pytest.raises(ReportExportError) as cell_exc:
            publish_partial_outputs(
                summary=summary,
                run_metadata=meta,
                tables={"neutral": pd.DataFrame({"metric": [bad_cell]})},
                manual_review_tables={},
                output_dir=out_rel,
                repo_root=tmp_repo,
                forbidden_source_values=("SECRET_SRC_SENTINEL",),
            )
        assert cell_exc.value.error_code == expected_code

    # Kiểm tra PublicTableSchema: sai cột/kiểu/domain bị từ chối
    strict_schema = {
        "counts.csv": PublicTableSchema(
            expected_columns=("split_code", "n"),
            column_kinds={"split_code": "code", "n": "int"},
            allowed_values={"split_code": frozenset({"eda_usable", "excluded"})},
        )
    }
    with pytest.raises(ReportExportError) as schema_exc:
        publish_partial_outputs(
            summary=summary,
            run_metadata=meta,
            tables={
                "counts": pd.DataFrame({"split_code": ["unexpected_code"], "n": [8]})
            },
            manual_review_tables={},
            output_dir=out_rel,
            repo_root=tmp_repo,
            table_schemas=strict_schema,
        )
    assert schema_exc.value.error_code == "public_table_schema_violation"

    # Chặn cảnh báo chứa văn bản tự do
    s_bad_warn, m_bad_warn = _build_partial_bundle(
        cfg, warnings=["This free prose might leak title"]
    )
    with pytest.raises(ReportExportError) as warn_exc:
        publish_partial_outputs(
            summary=s_bad_warn,
            run_metadata=m_bad_warn,
            tables={},
            manual_review_tables={},
            output_dir=out_rel,
            repo_root=tmp_repo,
        )
    assert warn_exc.value.error_code == "unsafe_diagnostic_text"

    # Nhóm B2: chặn sai lệch RunMetadata.seed và timestamp offset khác UTC (+07:00)
    s_seed, m_seed = _build_partial_bundle(cfg, meta_seed=123456)
    with pytest.raises(ReportExportError) as seed_exc:
        publish_partial_outputs(
            summary=s_seed,
            run_metadata=m_seed,
            tables={},
            manual_review_tables={},
            output_dir=out_rel,
            repo_root=tmp_repo,
        )
    assert seed_exc.value.error_code == "metadata_summary_mismatch"

    tz7 = timezone(timedelta(hours=7))
    s_tz, m_tz = _build_partial_bundle(cfg, tz=tz7)
    with pytest.raises(ReportExportError) as tz_exc:
        publish_partial_outputs(
            summary=s_tz,
            run_metadata=m_tz,
            tables={},
            manual_review_tables={},
            output_dir=out_rel,
            repo_root=tmp_repo,
        )
    assert tz_exc.value.error_code == "invalid_run_timestamps"
    assert not (tmp_repo / out_rel).exists()


def test_overwrite_protection_stale_table_cleanup_and_unmanaged_dir_rejection(
    tmp_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kiểm tra từ chối ghi đè, xóa sạch bảng cũ khi force, và chặn thư mục lạ / trùng tên / không đọc được / file đặc biệt."""
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    out_rel = "artifacts/reports/partial_overwrite"
    out_dir = tmp_repo / out_rel
    cfg = load_analysis_config(
        base_cfg_path,
        cli_overrides={"paths": {"output_dir": out_rel}},
        repo_root=tmp_repo,
    )

    s1, m1 = _build_partial_bundle(cfg, run_id="run_v1", total_records=8)
    publish_partial_outputs(
        summary=s1,
        run_metadata=m1,
        tables={"old_table": pd.DataFrame({"count": [8]})},
        manual_review_tables={"old_review": pd.DataFrame({"idx": [1]})},
        output_dir=out_rel,
        repo_root=tmp_repo,
    )
    v1_snapshot = _snapshot_digest_map(out_dir)

    s2, m2 = _build_partial_bundle(cfg, run_id="run_v2", total_records=10)
    with pytest.raises(ReportExportError) as reject_exc:
        publish_partial_outputs(
            summary=s2,
            run_metadata=m2,
            tables={"new_table": pd.DataFrame({"count": [10]})},
            manual_review_tables={},
            output_dir=out_rel,
            force_overwrite=False,
            repo_root=tmp_repo,
        )
    assert reject_exc.value.error_code == "output_already_accepted"
    assert _snapshot_digest_map(out_dir) == v1_snapshot

    m2_out = publish_partial_outputs(
        summary=s2,
        run_metadata=m2,
        tables={"new_table": pd.DataFrame({"count": [10]})},
        manual_review_tables={},
        output_dir=out_rel,
        force_overwrite=True,
        repo_root=tmp_repo,
    )
    assert m2_out.run_id == "run_v2"
    assert not (out_dir / "tables" / "old_table.csv").exists()
    assert not (out_dir / "manual_review").exists()
    assert (out_dir / "tables" / "new_table.csv").is_file()

    # Tệp lạ xuất hiện sẵn -> từ chối kể cả force_overwrite=True
    foreign_file = out_dir / "user_notes.txt"
    foreign_file.write_text("do not delete user file", encoding="utf-8")
    before_foreign = _snapshot_digest_map(out_dir)

    s3, m3 = _build_partial_bundle(cfg, run_id="run_v3", total_records=12)
    with pytest.raises(ReportExportError) as foreign_exc:
        publish_partial_outputs(
            summary=s3,
            run_metadata=m3,
            tables={"v3_table": pd.DataFrame({"count": [12]})},
            manual_review_tables={},
            output_dir=out_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
        )
    assert foreign_exc.value.error_code == "unmanaged_output_directory"
    assert _snapshot_digest_map(out_dir) == before_foreign

    # Mô phỏng thư mục không đọc được trong os.walk (onerror) -> từ chối an toàn
    foreign_file.unlink()

    def _walk_unreadable(
        top: Any, followlinks: bool = False, onerror: Any = None
    ) -> Any:
        if onerror is not None:
            onerror(PermissionError("C:/Users/secret/denied_subdir"))
        return iter(())

    with monkeypatch.context() as mp:
        mp.setattr(report_mod.os, "walk", _walk_unreadable)
        with pytest.raises(ReportExportError) as walk_exc:
            publish_partial_outputs(
                summary=s3,
                run_metadata=m3,
                tables={"v3_table": pd.DataFrame({"count": [12]})},
                manual_review_tables={},
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
        assert walk_exc.value.error_code == "unreadable_output_directory"
        assert "secret" not in str(walk_exc.value)

    # Mô phỏng hai tệp trùng tên khi chuẩn hóa hoa/thường trên Linux (`new_table.csv` và `NEW_TABLE.csv`)
    real_walk = os.walk

    def _walk_case_dup(top: Any, followlinks: bool = False, onerror: Any = None) -> Any:
        for cur_root, dnames, fnames in real_walk(
            top, followlinks=followlinks, onerror=onerror
        ):
            if Path(cur_root).name == "tables":
                yield cur_root, dnames, ["new_table.csv", "NEW_TABLE.csv"]
            else:
                yield cur_root, dnames, fnames

    real_lstat = os.lstat

    def _lstat_case_dup(path: Any, *args: Any, **kwargs: Any) -> Any:
        p = Path(path)
        if p.name == "NEW_TABLE.csv":
            return real_lstat(p.with_name("new_table.csv"), *args, **kwargs)
        return real_lstat(path, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(report_mod.os, "walk", _walk_case_dup)
        mp.setattr(report_mod.os, "lstat", _lstat_case_dup)
        with pytest.raises(ReportExportError) as dup_exc:
            publish_partial_outputs(
                summary=s3,
                run_metadata=m3,
                tables={"v3_table": pd.DataFrame({"count": [12]})},
                manual_review_tables={},
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
        assert dup_exc.value.error_code == "duplicate_existing_artifact_name"

    # Mô phỏng file đặc biệt không phải regular file (FIFO)
    def _lstat_special_file(path: Any, *args: Any, **kwargs: Any) -> Any:
        res = real_lstat(path, *args, **kwargs)
        if Path(path).name == "new_table.csv":
            fake_list = list(res)
            fake_list[0] = (res.st_mode & ~0o170000) | stat.S_IFIFO
            return os.stat_result(fake_list)
        return res

    with monkeypatch.context() as mp:
        mp.setattr(report_mod.os, "lstat", _lstat_special_file)
        with pytest.raises(ReportExportError) as spec_exc:
            publish_partial_outputs(
                summary=s3,
                run_metadata=m3,
                tables={"v3_table": pd.DataFrame({"count": [12]})},
                manual_review_tables={},
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
        assert spec_exc.value.error_code == "unmanaged_output_directory"

    # Manifest hỏng: từ chối an toàn
    (out_dir / MANIFEST_FILENAME).write_text("{broken_manifest", encoding="utf-8")
    before_corrupt = _snapshot_digest_map(out_dir)
    with pytest.raises(ReportExportError) as corrupt_exc:
        publish_partial_outputs(
            summary=s3,
            run_metadata=m3,
            tables={"v3_table": pd.DataFrame({"count": [12]})},
            manual_review_tables={},
            output_dir=out_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
        )
    assert corrupt_exc.value.error_code == "invalid_existing_manifest"
    assert _snapshot_digest_map(out_dir) == before_corrupt


def test_toctou_target_mutations_during_staging_abort_and_preserve_target(
    tmp_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nhóm A1: thay đổi đích lúc đang ghi staging (thêm file lạ, sửa file cũ, tráo run_id) -> hủy & bảo toàn."""
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    out_rel = "artifacts/reports/toctou_target"
    out_dir = tmp_repo / out_rel
    cfg = load_analysis_config(
        base_cfg_path,
        cli_overrides={"paths": {"output_dir": out_rel}},
        repo_root=tmp_repo,
    )
    reports_root = tmp_repo / "artifacts" / "reports"

    # Dựng bản hợp lệ ban đầu
    s1, m1 = _build_partial_bundle(cfg, run_id="run_initial", total_records=8)
    publish_partial_outputs(
        summary=s1,
        run_metadata=m1,
        tables={"stable_t": pd.DataFrame({"n": [8]})},
        manual_review_tables={"stable_mr": pd.DataFrame({"idx": [1]})},
        output_dir=out_rel,
        repo_root=tmp_repo,
    )

    s_new, m_new = _build_partial_bundle(cfg, run_id="run_attempt", total_records=15)
    real_atomic_write = report_mod._atomic_write_bytes

    # Ca 1: Khi đang ghi `eda_manifest.json` vào staging, người dùng tạo thêm `user_note.txt` trong bản cũ
    injected_1 = {"done": False}

    def _inject_user_note(target_path: Path, payload: bytes) -> tuple[int, str]:
        if not injected_1["done"] and target_path.name == MANIFEST_FILENAME:
            injected_1["done"] = True
            (out_dir / "user_note.txt").write_text("KEEP_USER_NOTE", encoding="utf-8")
        return real_atomic_write(target_path, payload)

    with monkeypatch.context() as mp:
        mp.setattr(report_mod, "_atomic_write_bytes", _inject_user_note)
        with pytest.raises(ReportExportError) as exc_note:
            publish_partial_outputs(
                summary=s_new,
                run_metadata=m_new,
                tables={"new_t": pd.DataFrame({"n": [15]})},
                manual_review_tables={},
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
    assert exc_note.value.error_code == "target_modified_during_publish"
    assert (out_dir / "user_note.txt").read_text(encoding="utf-8") == "KEEP_USER_NOTE"
    assert (out_dir / "tables" / "stable_t.csv").is_file()
    assert not (out_dir / "tables" / "new_t.csv").exists()
    assert list(reports_root.glob(".*")) == []

    # Ca 2: Đưa target về sạch rồi sửa nội dung 1 file được quản lý ngay trong lúc staging
    (out_dir / "user_note.txt").unlink()
    injected_2 = {"done": False}

    def _tamper_managed_file(target_path: Path, payload: bytes) -> tuple[int, str]:
        if not injected_2["done"] and target_path.name == MANIFEST_FILENAME:
            injected_2["done"] = True
            (out_dir / "tables" / "stable_t.csv").write_text(
                "n\n999\n", encoding="utf-8"
            )
        return real_atomic_write(target_path, payload)

    with monkeypatch.context() as mp:
        mp.setattr(report_mod, "_atomic_write_bytes", _tamper_managed_file)
        with pytest.raises(ReportExportError) as exc_edit:
            publish_partial_outputs(
                summary=s_new,
                run_metadata=m_new,
                tables={"new_t": pd.DataFrame({"n": [15]})},
                manual_review_tables={},
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
    assert exc_edit.value.error_code == "target_modified_during_publish"
    assert (out_dir / "tables" / "stable_t.csv").read_text(
        encoding="utf-8"
    ) == "n\n999\n"
    assert list(reports_root.glob(".*")) == []

    # Ca 3: Thay toàn bộ thư mục đích bằng một bộ hợp lệ khác có `run_id="run_newer"` ngay lúc staging
    shutil.rmtree(out_dir)
    publish_partial_outputs(
        summary=s1,
        run_metadata=m1,
        tables={"stable_t": pd.DataFrame({"n": [8]})},
        manual_review_tables={},
        output_dir=out_rel,
        repo_root=tmp_repo,
    )
    alt_rel = "artifacts/reports/toctou_alt_newer"
    s_alt, m_alt = _build_partial_bundle(cfg, run_id="run_newer", total_records=42)
    publish_partial_outputs(
        summary=s_alt,
        run_metadata=m_alt,
        tables={"newer_t": pd.DataFrame({"n": [42]})},
        manual_review_tables={},
        output_dir=alt_rel,
        repo_root=tmp_repo,
    )
    alt_snapshot = _snapshot_digest_map(tmp_repo / alt_rel)

    injected_3 = {"done": False}

    def _swap_to_newer_bundle(target_path: Path, payload: bytes) -> tuple[int, str]:
        if not injected_3["done"] and target_path.name == MANIFEST_FILENAME:
            injected_3["done"] = True
            shutil.rmtree(out_dir)
            shutil.copytree(tmp_repo / alt_rel, out_dir)
        return real_atomic_write(target_path, payload)

    with monkeypatch.context() as mp:
        mp.setattr(report_mod, "_atomic_write_bytes", _swap_to_newer_bundle)
        with pytest.raises(ReportExportError) as exc_swap:
            publish_partial_outputs(
                summary=s_new,
                run_metadata=m_new,
                tables={"new_t": pd.DataFrame({"n": [15]})},
                manual_review_tables={},
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
    assert exc_swap.value.error_code == "target_modified_during_publish"
    assert _snapshot_digest_map(out_dir) == alt_snapshot
    assert list(reports_root.glob(".*")) == []


def test_fault_injection_rollback_and_keyboard_interrupt_and_permission_errors(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Mô phỏng >= 3 điểm lỗi, Ctrl+C (A2) tại 3 vị trí + CLI 130, và PermissionError (A4)."""
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    reports_root = tmp_repo / "artifacts" / "reports"

    # Ca 0: Lượt đầu lỗi manifest -> không để lại target/staging rác
    first_rel = "artifacts/reports/partial_first_fault"
    cfg_first = load_analysis_config(
        base_cfg_path,
        cli_overrides={"paths": {"output_dir": first_rel}},
        repo_root=tmp_repo,
    )
    s0, m0 = _build_partial_bundle(cfg_first, run_id="run_first_fail")
    real_replace = report_mod._replace_path

    def _fail_first_manifest(src: Path, dst: Path) -> None:
        if dst.name == MANIFEST_FILENAME:
            raise OSError("Simulated failure writing manifest on first run")
        real_replace(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(report_mod, "_replace_path", _fail_first_manifest)
        with pytest.raises(ReportExportError) as exc_first:
            publish_partial_outputs(
                summary=s0,
                run_metadata=m0,
                tables={"t0": pd.DataFrame({"v": [1]})},
                manual_review_tables={},
                output_dir=first_rel,
                repo_root=tmp_repo,
            )
    assert exc_first.value.error_code == "atomic_write_failed"
    assert not (tmp_repo / first_rel).exists()
    assert list(reports_root.glob(".*")) == []

    # Dựng bản v1 hợp lệ gồm cả manual_review để kiểm chứng rollback & Ctrl+C
    out_rel = "artifacts/reports/partial_rollback_target"
    out_dir = tmp_repo / out_rel
    cfg = load_analysis_config(
        base_cfg_path,
        cli_overrides={"paths": {"output_dir": out_rel}},
        repo_root=tmp_repo,
    )
    s_v1, m_v1 = _build_partial_bundle(cfg, run_id="run_v1_stable", total_records=8)
    publish_partial_outputs(
        summary=s_v1,
        run_metadata=m_v1,
        tables={"stable_t": pd.DataFrame({"n": [8]})},
        manual_review_tables={
            "stable_mr": pd.DataFrame({"idx": [1], "note": ["v1_note"]})
        },
        output_dir=out_rel,
        repo_root=tmp_repo,
    )
    before_map = _snapshot_digest_map(out_dir)

    s_v2, m_v2 = _build_partial_bundle(cfg, run_id="run_v2_new", total_records=99)
    new_tables = {"new_t": pd.DataFrame({"n": [99]})}
    new_mr = {"new_mr": pd.DataFrame({"idx": [2], "note": ["v2_note"]})}

    # 3 điểm lỗi OSError kinh điển
    for err_file, expected_code in (
        ("eda_summary.json", "atomic_write_failed"),
        (MANIFEST_FILENAME, "atomic_write_failed"),
    ):
        hit = {"flag": False}

        def _fail_once(
            src: Path, dst: Path, _name: str = err_file, _h: dict[str, bool] = hit
        ) -> None:
            if not _h["flag"] and dst.name == _name:
                _h["flag"] = True
                raise OSError(f"Simulated mid-write error on {_name}")
            real_replace(src, dst)

        with monkeypatch.context() as mp:
            mp.setattr(report_mod, "_replace_path", _fail_once)
            with pytest.raises(ReportExportError) as exc_mid:
                publish_partial_outputs(
                    summary=s_v2,
                    run_metadata=m_v2,
                    tables=new_tables,
                    manual_review_tables=new_mr,
                    output_dir=out_rel,
                    force_overwrite=True,
                    repo_root=tmp_repo,
                )
        assert hit["flag"] is True
        assert exc_mid.value.error_code == expected_code
        assert _snapshot_digest_map(out_dir) == before_map
        assert list(reports_root.glob(".*")) == []

    real_move_dir = report_mod._move_dir
    hit_swap = {"flag": False}

    def _fail_once_swap(src: Path, dst: Path) -> None:
        if (
            not hit_swap["flag"]
            and ".staging." in src.name
            and dst == out_dir.resolve()
        ):
            hit_swap["flag"] = True
            raise OSError("Simulated OS failure moving staging into target")
        real_move_dir(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(report_mod, "_move_dir", _fail_once_swap)
        with pytest.raises(ReportExportError) as exc3:
            publish_partial_outputs(
                summary=s_v2,
                run_metadata=m_v2,
                tables=new_tables,
                manual_review_tables=new_mr,
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
    assert hit_swap["flag"] is True
    assert exc3.value.error_code == "atomic_publish_failed"
    assert _snapshot_digest_map(out_dir) == before_map
    assert list(reports_root.glob(".*")) == []

    # Nhóm A2: KeyboardInterrupt tại 3 vị trí -> khôi phục bản cũ & truyền tiếp ngắt
    # A2.1: Ctrl+C lúc đang ghi staging
    def _ki_staging(src: Path, dst: Path) -> None:
        if dst.name == "eda_summary.json":
            raise KeyboardInterrupt("Ctrl+C during staging")
        real_replace(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(report_mod, "_replace_path", _ki_staging)
        with pytest.raises(KeyboardInterrupt):
            publish_partial_outputs(
                summary=s_v2,
                run_metadata=m_v2,
                tables=new_tables,
                manual_review_tables=new_mr,
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
    assert _snapshot_digest_map(out_dir) == before_map
    assert list(reports_root.glob(".*")) == []

    # A2.2: Ctrl+C ngay sau khi chuyển bản cũ sang backup (trước khi đặt staging vào đích)
    real_inspect = report_mod._inspect_existing_target

    def _ki_after_backup(
        target_dir: Path, *, force_overwrite: bool, check_overwrite_policy: bool = True
    ) -> Any:
        if ".backup." in target_dir.name:
            raise KeyboardInterrupt("Ctrl+C right after moving target to backup")
        return real_inspect(
            target_dir,
            force_overwrite=force_overwrite,
            check_overwrite_policy=check_overwrite_policy,
        )

    with monkeypatch.context() as mp:
        mp.setattr(report_mod, "_inspect_existing_target", _ki_after_backup)
        with pytest.raises(KeyboardInterrupt):
            publish_partial_outputs(
                summary=s_v2,
                run_metadata=m_v2,
                tables=new_tables,
                manual_review_tables=new_mr,
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
    assert _snapshot_digest_map(out_dir) == before_map
    assert list(reports_root.glob(".*")) == []

    # A2.3: Ctrl+C ngay khi chuyển staging vào đích -> khôi phục bản cũ & truyền tiếp ngắt
    def _ki_before_swap(src: Path, dst: Path) -> None:
        if ".staging." in src.name and dst == out_dir.resolve():
            raise KeyboardInterrupt("Ctrl+C during staging->target swap")
        real_move_dir(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(report_mod, "_move_dir", _ki_before_swap)
        with pytest.raises(KeyboardInterrupt):
            publish_partial_outputs(
                summary=s_v2,
                run_metadata=m_v2,
                tables=new_tables,
                manual_review_tables=new_mr,
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
    assert _snapshot_digest_map(out_dir) == before_map
    assert list(reports_root.glob(".*")) == []

    # A2.4: CLI nhận KeyboardInterrupt khi publish -> mã thoát 130, khôi phục bản cũ
    publish_phase02_outputs(tmp_repo)

    def _ok_corpus(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=s_v2.corpus_stats,
            tables={"new_cli_t": pd.DataFrame({"n": [len(df)]})},
        )

    with monkeypatch.context() as mp:
        mp.setattr(
            pipeline_mod, "_build_module_registry", lambda: {"corpus_stats": _ok_corpus}
        )
        mp.setattr(report_mod, "_move_dir", _ki_before_swap)
        rc_ki = cli_eda.main(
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
    cap_ki = capsys.readouterr()
    assert rc_ki == 130
    assert "KeyboardInterrupt" in cap_ki.err
    assert _snapshot_digest_map(out_dir) == before_map
    assert list(reports_root.glob(".*")) == []

    # A4: PermissionError ở tempfile.mkdtemp và lỗi đọc bộ cũ -> mã lỗi ổn định, CLI 1, không lộ path
    def _perm_mkdtemp(*args: Any, **kwargs: Any) -> str:
        raise PermissionError("C:/Users/secret_user/denied_mkdtemp")

    with monkeypatch.context() as mp:
        mp.setattr(report_mod.tempfile, "mkdtemp", _perm_mkdtemp)
        with pytest.raises(ReportExportError) as mkd_exc:
            publish_partial_outputs(
                summary=s_v2,
                run_metadata=m_v2,
                tables=new_tables,
                manual_review_tables={},
                output_dir="artifacts/reports/a4_mkdtemp",
                repo_root=tmp_repo,
            )
    assert mkd_exc.value.error_code == "staging_creation_failed"
    assert "secret_user" not in str(mkd_exc.value)

    with monkeypatch.context() as mp:
        mp.setattr(
            pipeline_mod, "_build_module_registry", lambda: {"corpus_stats": _ok_corpus}
        )
        mp.setattr(report_mod.tempfile, "mkdtemp", _perm_mkdtemp)
        rc_mkd_cli = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                "artifacts/reports/a4_mkdtemp_cli",
                "--modules",
                "corpus_stats",
            ],
            repo_root=tmp_repo,
        )
    cap_mkd = capsys.readouterr()
    assert rc_mkd_cli == 1
    assert "staging_creation_failed" in cap_mkd.err
    assert "secret_user" not in cap_mkd.err

    real_iterdir = Path.iterdir

    def _perm_iterdir(self: Path) -> Any:
        if self == out_dir.resolve():
            raise PermissionError("C:/Users/secret_user/denied_read")
        return real_iterdir(self)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "iterdir", _perm_iterdir)
        with pytest.raises(ReportExportError) as iter_exc:
            publish_partial_outputs(
                summary=s_v2,
                run_metadata=m_v2,
                tables=new_tables,
                manual_review_tables={},
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
    assert iter_exc.value.error_code == "unreadable_output_directory"
    assert "secret_user" not in str(iter_exc.value)

    # A2/A4 cuối: OS chặn cả bước restore (kể cả rmtree lỗi) -> giữ nguyên backup dir, báo rollback_failed
    def _fail_swap_and_restore(src: Path, dst: Path) -> None:
        if ".staging." in src.name and dst == out_dir.resolve():
            raise OSError("Simulated swap failure")
        if ".backup." in src.name and dst == out_dir.resolve():
            raise OSError("Simulated OS lock preventing rollback restore")
        real_move_dir(src, dst)

    def _fail_rmtree(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("Simulated cleanup PermissionError")

    with monkeypatch.context() as mp:
        mp.setattr(report_mod, "_move_dir", _fail_swap_and_restore)
        mp.setattr(report_mod.shutil, "rmtree", _fail_rmtree)
        with pytest.raises(ReportExportError) as exc4:
            publish_partial_outputs(
                summary=s_v2,
                run_metadata=m_v2,
                tables=new_tables,
                manual_review_tables=new_mr,
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
    assert exc4.value.error_code == "rollback_failed"
    preserved_backups = list(reports_root.glob(f".{out_dir.name}.backup.*"))
    assert len(preserved_backups) == 1
    assert _snapshot_digest_map(preserved_backups[0]) == before_map


@pytest.mark.parametrize(
    ("bad_output_dir", "expected_error_code"),
    [
        ("artifacts/reports", "unsafe_output_dir"),
        ("artifacts/reports/eda_v1", "reserved_partial_output_dir"),
        ("artifacts/reports/EDA_V1", "reserved_partial_output_dir"),
        ("artifacts/reports/eda_v1/nested_sub", "reserved_partial_output_dir"),
        ("artifacts/reports/eda_v1.", "reserved_partial_output_dir"),
        ("artifacts/reports/../escape", "unsafe_output_dir"),
        ("artifacts/reports_fake/run1", "unsafe_output_dir"),
        ("data/processed/bad", "unsafe_output_dir"),
        ("vov_data_collector/bad", "unsafe_output_dir"),
        ("C:/temp/bad_out", "unsafe_output_dir"),
        ("\\\\server\\share\\bad_out", "unsafe_output_dir"),
        ("/tmp/bad_out", "unsafe_output_dir"),
    ],
)
def test_partial_output_path_guard_blocks_eda_v1_and_unsafe_paths_via_publisher_and_cli(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    bad_output_dir: str,
    expected_error_code: str,
) -> None:
    """Với runner hợp lệ đã đăng ký, CLI và publisher chặn đúng mã lỗi đường dẫn trước loader + ca đối chứng thành công."""
    with pytest.raises(ReportExportError) as direct_exc:
        validate_partial_output_dir(bad_output_dir, repo_root=tmp_repo)
    assert direct_exc.value.error_code == expected_error_code

    publish_phase02_outputs(tmp_repo)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    cfg_template = load_analysis_config(base_cfg_path, repo_root=tmp_repo)
    s_ok, _ = _build_partial_bundle(cfg_template)

    real_loader = pipeline_mod.load_verified_corpus
    loader_calls = 0

    def _spy_loader(*args: Any, **kwargs: Any) -> LoadedCorpus:
        nonlocal loader_calls
        loader_calls += 1
        return real_loader(*args, **kwargs)

    def _valid_corpus_runner(
        corpus: LoadedCorpus, cfg_arg: AnalysisConfig, df: pd.DataFrame
    ) -> ModuleRunOutput:
        return ModuleRunOutput(
            result=s_ok.corpus_stats,
            tables={"counts": pd.DataFrame({"n": [len(df)]})},
        )

    monkeypatch.setattr(pipeline_mod, "load_verified_corpus", _spy_loader)
    monkeypatch.setattr(
        pipeline_mod,
        "_build_module_registry",
        lambda: {"corpus_stats": _valid_corpus_runner},
    )

    rc = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            bad_output_dir,
            "--modules",
            "corpus_stats",
        ],
        repo_root=tmp_repo,
    )
    cap = capsys.readouterr()
    assert rc == 2
    assert loader_calls == 0
    if expected_error_code == "reserved_partial_output_dir":
        assert "reserved_partial_output_dir" in cap.err

    # Ca đối chứng: cùng runner với đích partial hợp lệ phải tới được loader và chạy thành công
    rc_ctrl = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            "artifacts/reports/valid_control_run",
            "--modules",
            "corpus_stats",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_ctrl == 0
    assert loader_calls == 1
    assert (
        tmp_repo / "artifacts" / "reports" / "valid_control_run" / MANIFEST_FILENAME
    ).is_file()


def test_partial_output_path_guard_blocks_real_symlinks_and_internal_alias_when_os_permits(
    tmp_repo: Path,
    tmp_path: Path,
    make_dir_link: Callable[[Path, Path], None],
) -> None:
    """Chặn symlink/junction thật trỏ ra ngoài, trỏ sang `eda_v1`, `scripts/` hoặc `aliasB -> snapshotA` nội bộ."""
    outside_dir = tmp_path / "outside_partial"
    outside_dir.mkdir()
    eda_v1_dir = tmp_repo / "artifacts" / "reports" / "eda_v1"
    eda_v1_dir.mkdir(parents=True, exist_ok=True)
    scripts_dir = tmp_repo / "scripts"
    scripts_dir.mkdir(exist_ok=True)

    snapshot_a = tmp_repo / "artifacts" / "reports" / "snapshotA"
    snapshot_a.mkdir(parents=True, exist_ok=True)
    alias_b = tmp_repo / "artifacts" / "reports" / "aliasB"
    make_dir_link(alias_b, snapshot_a)
    with pytest.raises(ReportExportError) as alias_exc:
        validate_partial_output_dir("artifacts/reports/aliasB", repo_root=tmp_repo)
    assert alias_exc.value.error_code == "unsafe_output_dir"

    link_outside = tmp_repo / "artifacts" / "reports" / "link_outside"
    make_dir_link(link_outside, outside_dir)
    with pytest.raises(ReportExportError):
        validate_partial_output_dir(
            "artifacts/reports/link_outside", repo_root=tmp_repo
        )

    link_v1 = tmp_repo / "artifacts" / "reports" / "alias_to_v1"
    make_dir_link(link_v1, eda_v1_dir)
    with pytest.raises(ReportExportError):
        validate_partial_output_dir("artifacts/reports/alias_to_v1", repo_root=tmp_repo)

    reports_anchor = tmp_repo / "artifacts" / "reports"
    shutil.rmtree(reports_anchor)
    make_dir_link(reports_anchor, scripts_dir)
    with pytest.raises(ReportExportError):
        validate_partial_output_dir(
            "artifacts/reports/partial_safe", repo_root=tmp_repo
        )


def test_partial_output_path_guard_blocks_simulated_anchor_and_internal_alias_redirects(
    tmp_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kiểm thử logic độc lập: chặn `aliasB -> snapshotA` cùng dưới `artifacts/reports/`, thành phần trung gian & ép không xóa `snapshotA`."""
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    snapshot_a_rel = "artifacts/reports/snapshotA"
    snapshot_a_dir = tmp_repo / snapshot_a_rel
    cfg = load_analysis_config(
        base_cfg_path,
        cli_overrides={"paths": {"output_dir": snapshot_a_rel}},
        repo_root=tmp_repo,
    )
    s_a, m_a = _build_partial_bundle(cfg, run_id="run_snapshot_a")
    publish_partial_outputs(
        summary=s_a,
        run_metadata=m_a,
        tables={"snap_t": pd.DataFrame({"n": [8]})},
        manual_review_tables={},
        output_dir=snapshot_a_rel,
        repo_root=tmp_repo,
    )
    snapshot_a_before = _snapshot_digest_map(snapshot_a_dir)

    resolved_root = tmp_repo.resolve(strict=False)
    scripts_target = (resolved_root / "scripts").resolve(strict=False)
    scripts_target.mkdir(exist_ok=True)
    outside_target = (tmp_path / "outside_target").resolve(strict=False)
    outside_target.mkdir(exist_ok=True)
    snapshot_a_resolved = snapshot_a_dir.resolve(strict=False)
    eda_v1_target = (resolved_root / "artifacts" / "reports" / "eda_v1").resolve(
        strict=False
    )

    scenarios: list[tuple[Path, str, Path]] = [
        (resolved_root / "artifacts", "artifacts/reports/partial_run", scripts_target),
        (
            resolved_root / "artifacts" / "reports",
            "artifacts/reports/partial_run",
            outside_target,
        ),
        (
            resolved_root / "artifacts" / "reports" / "link_run",
            "artifacts/reports/link_run",
            outside_target,
        ),
        (
            resolved_root / "artifacts" / "reports" / "link_run",
            "artifacts/reports/link_run",
            eda_v1_target,
        ),
        # Nhóm A3: alias nội bộ `aliasB -> snapshotA` và thành phần trung gian `alias_parent/child`
        (
            resolved_root / "artifacts" / "reports" / "aliasB",
            "artifacts/reports/aliasB",
            snapshot_a_resolved,
        ),
        (
            resolved_root / "artifacts" / "reports" / "alias_parent",
            "artifacts/reports/alias_parent/nested",
            snapshot_a_resolved,
        ),
    ]

    s_b, m_b = _build_partial_bundle(cfg, run_id="run_via_alias", total_records=20)
    for redirect_src, output_rel, fake_target in scenarios:

        def _fake_resolve(
            path: Path,
            _src: Path = redirect_src,
            _dst: Path = fake_target,
        ) -> Path:
            real = path.resolve(strict=False)
            if real == _src:
                return _dst
            return real

        with monkeypatch.context() as mp:
            mp.setattr(report_mod, "_resolve_path", _fake_resolve)
            with pytest.raises(ReportExportError):
                publish_partial_outputs(
                    summary=s_b,
                    run_metadata=m_b,
                    tables={"overwrite_t": pd.DataFrame({"n": [20]})},
                    manual_review_tables={},
                    output_dir=output_rel,
                    force_overwrite=True,
                    repo_root=tmp_repo,
                )

    assert _snapshot_digest_map(snapshot_a_dir) == snapshot_a_before


def test_rev02_direct_publisher_metadata_filenames_headers_schemas_and_containers(
    tmp_repo: Path,
) -> None:
    """Rev 02: kiểm chứng trực tiếp tại `publish_partial_outputs` cho metadata, tên file, header, schema và container."""
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    stable_rel = "artifacts/reports/rev02_pub_stable"
    stable_dir = tmp_repo / stable_rel
    reports_root = tmp_repo / "artifacts" / "reports"
    cfg = load_analysis_config(
        base_cfg_path,
        cli_overrides={"paths": {"output_dir": stable_rel}},
        repo_root=tmp_repo,
    )
    summary, meta = _build_partial_bundle(cfg, run_id="run_pub_stable")
    publish_partial_outputs(
        summary=summary,
        run_metadata=meta,
        tables={"counts": pd.DataFrame({"metric": ["ok"]})},
        manual_review_tables={},
        output_dir=stable_rel,
        repo_root=tmp_repo,
    )
    stable_snapshot = _snapshot_digest_map(stable_dir)

    sentinel = "SECRET_TITLE_XYZ"
    sentinel_ver = "SECRET_VER_XYZ"

    # 1. Chặn sentinel trong RunMetadata.git_commit / eda_pipeline_version / run_id (kể cả gọi trực tiếp)
    for bad_sum, bad_meta, fvals, expected_code in (
        (
            summary,
            meta.model_copy(update={"git_commit": sentinel}),
            (sentinel,),
            "source_data_leak_detected",
        ),
        (
            summary,
            meta.model_copy(update={"git_commit": "not_hex_commit"}),
            None,
            "invalid_run_metadata",
        ),
        (
            summary,
            meta.model_copy(update={"eda_pipeline_version": sentinel_ver}),
            (sentinel_ver,),
            "source_data_leak_detected",
        ),
        (
            summary,
            meta.model_copy(update={"eda_pipeline_version": "invalid_ver"}),
            None,
            "invalid_run_metadata",
        ),
        (
            summary.model_copy(update={"run_id": sentinel}),
            meta.model_copy(update={"run_id": sentinel}),
            (sentinel,),
            "source_data_leak_detected",
        ),
    ):
        with pytest.raises(ReportExportError) as meta_exc:
            publish_partial_outputs(
                summary=bad_sum,
                run_metadata=bad_meta,
                tables={"counts": pd.DataFrame({"metric": ["ok"]})},
                manual_review_tables={},
                output_dir=stable_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
                forbidden_source_values=fvals,
            )
        assert meta_exc.value.error_code == expected_code
        assert sentinel not in str(meta_exc.value)
        assert sentinel_ver not in str(meta_exc.value)
        assert _snapshot_digest_map(stable_dir) == stable_snapshot
        assert list(reports_root.glob(".*")) == []

        fresh_meta_rel = "artifacts/reports/rev02_pub_meta_fresh"
        with pytest.raises(ReportExportError) as fresh_meta_exc:
            publish_partial_outputs(
                summary=bad_sum,
                run_metadata=bad_meta,
                tables={"counts": pd.DataFrame({"metric": ["ok"]})},
                manual_review_tables={},
                output_dir=fresh_meta_rel,
                repo_root=tmp_repo,
                forbidden_source_values=fvals,
            )
        assert fresh_meta_exc.value.error_code == expected_code
        assert not (tmp_repo / fresh_meta_rel).exists()

    # 2. Chặn sentinel trong tên bảng public, tên bảng manual_review và header cột public khi gọi trực tiếp
    for bad_tables, bad_mr in (
        ({sentinel: pd.DataFrame({"n": [1]})}, {}),
        ({f"{sentinel}.csv": pd.DataFrame({"n": [1]})}, {}),
        ({}, {sentinel: pd.DataFrame({"idx": [1]})}),
        ({}, {f"{sentinel}.csv": pd.DataFrame({"idx": [1]})}),
        ({"counts": pd.DataFrame({sentinel: [1]})}, {}),
    ):
        with pytest.raises(ReportExportError) as leak_exc:
            publish_partial_outputs(
                summary=summary,
                run_metadata=meta,
                tables=bad_tables,
                manual_review_tables=bad_mr,
                output_dir=stable_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
                forbidden_source_values=(sentinel,),
            )
        assert leak_exc.value.error_code == "source_data_leak_detected"
        assert sentinel not in str(leak_exc.value)
        assert _snapshot_digest_map(stable_dir) == stable_snapshot

    # 3. Kiểm tra table_schemas trực tiếp: mồ côi, trùng sau chuẩn hóa, sai kiểu và khớp chuẩn hóa `.csv`
    schema_ok = PublicTableSchema(
        expected_columns=("metric",),
        column_kinds={"metric": "code"},
        allowed_values={"metric": frozenset({"ok"})},
    )
    with pytest.raises(ReportExportError) as orphan_exc:
        publish_partial_outputs(
            summary=summary,
            run_metadata=meta,
            tables={"counts": pd.DataFrame({"metric": ["invalid"]})},
            manual_review_tables={},
            output_dir=stable_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
            table_schemas={"count": schema_ok},
        )
    assert orphan_exc.value.error_code == "orphan_table_schema"

    with pytest.raises(ReportExportError) as dup_schema_exc:
        publish_partial_outputs(
            summary=summary,
            run_metadata=meta,
            tables={"counts": pd.DataFrame({"metric": ["ok"]})},
            manual_review_tables={},
            output_dir=stable_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
            table_schemas={"counts": schema_ok, "COUNTS.CSV": schema_ok},
        )
    assert dup_schema_exc.value.error_code == "duplicate_table_schema"

    with pytest.raises(ReportExportError) as bad_schema_exc:
        publish_partial_outputs(
            summary=summary,
            run_metadata=meta,
            tables={"counts": pd.DataFrame({"metric": ["ok"]})},
            manual_review_tables={},
            output_dir=stable_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
            table_schemas=["not_a_mapping"],  # type: ignore[arg-type]
        )
    assert bad_schema_exc.value.error_code == "invalid_table_schema"

    # Khớp tên khác biệt đuôi `.csv` nhưng giá trị sai -> bị chặn bởi schema
    with pytest.raises(ReportExportError) as mismatch_val_exc:
        publish_partial_outputs(
            summary=summary,
            run_metadata=meta,
            tables={"counts.csv": pd.DataFrame({"metric": ["invalid"]})},
            manual_review_tables={},
            output_dir=stable_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
            table_schemas={"counts": schema_ok},
        )
    assert mismatch_val_exc.value.error_code == "public_table_schema_violation"
    assert _snapshot_digest_map(stable_dir) == stable_snapshot

    # 4. Container sai kiểu trực tiếp tại publisher -> ReportExportError có kiểm soát
    for bad_call in (
        lambda: publish_partial_outputs(
            summary=None,  # type: ignore[arg-type]
            run_metadata=meta,
            tables={},
            manual_review_tables={},
            output_dir=stable_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
        ),
        lambda: publish_partial_outputs(
            summary=summary,
            run_metadata=meta,
            tables=None,  # type: ignore[arg-type]
            manual_review_tables={},
            output_dir=stable_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
        ),
        lambda: publish_partial_outputs(
            summary=summary,
            run_metadata=meta,
            tables={},
            manual_review_tables=None,  # type: ignore[arg-type]
            output_dir=stable_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
        ),
        lambda: publish_partial_outputs(
            summary=summary,
            run_metadata=meta,
            tables={},
            manual_review_tables={},
            output_dir=stable_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
            forbidden_source_values="bare_string_forbidden",
        ),
    ):
        with pytest.raises(ReportExportError):
            bad_call()
        assert _snapshot_digest_map(stable_dir) == stable_snapshot

    # Khớp tên khác biệt đuôi `.csv` và giá trị `"ok"` -> thành công
    ok_manifest = publish_partial_outputs(
        summary=summary,
        run_metadata=meta,
        tables={"counts.csv": pd.DataFrame({"metric": ["ok"]})},
        manual_review_tables={},
        output_dir="artifacts/reports/rev02_pub_schema_ok",
        repo_root=tmp_repo,
        table_schemas={"counts": schema_ok},
    )
    assert any(
        item.relative_path == "tables/counts.csv" for item in ok_manifest.artifacts
    )


# ==============================================================================
# Step 09: Kiểm định 8 hình PNG, Matplotlib hygiene, 4 lớp tái sử dụng & rollback
# ==============================================================================


def _make_full_source_bundle(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    *,
    output_dir: str = "artifacts/reports/step09_src_full",
    export_manual_review: bool = True,
    export_csv: bool = True,
    export_markdown: bool = True,
    with_custom_topic_files: bool = False,
) -> tuple[Path, Path, Path, str | None, str | None, list[Any]]:
    from tests.analysis.test_pipeline_and_cli import (
        _build_rich_step09_records,
        _copy_distinct_mock_tokenizers,
        _install_offline_tokenizer_shims,
        _write_step09_full_local_yaml,
    )

    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg_path = _write_step09_full_local_yaml(
        tmp_repo,
        output_dir=output_dir,
        export_manual_review=export_manual_review,
        export_csv=export_csv,
        export_markdown=export_markdown,
    )
    sw_rel: str | None = None
    tpl_rel: str | None = None
    if with_custom_topic_files:
        sw_rel = "configs/step09_stopwords.txt"
        tpl_rel = "configs/step09_templates.txt"
        (tmp_repo / sw_rel).write_text("tu_dung_gia_lap\n", encoding="utf-8")
        (tmp_repo / tpl_rel).write_text(
            "prefix\tmo dau ban tin gia lap\n", encoding="utf-8"
        )

    cfg = load_analysis_config(
        base_cfg_path, local_config_path=local_cfg_path, repo_root=tmp_repo
    )
    res = pipeline_mod.run_eda_pipeline(
        cfg,
        repo_root=tmp_repo,
        topic_stopwords_file=sw_rel,
        topic_templates_file=tpl_rel,
    )
    assert res.output_dir is not None
    return base_cfg_path, local_cfg_path, res.output_dir, sw_rel, tpl_rel, records


def test_step09_all_8_pngs_integrity_dpi_no_pii_and_figure_hygiene(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Nhóm 3: giải mã 8 PNG (300 DPI, không rỗng, sạch metadata), kiểm bất biến tính tay & đóng figure khi lỗi."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt
    import numpy as np
    from PIL import Image

    from vov_data_analysis.config import VisualizationConfig
    from vov_data_analysis.visualization import (
        CANONICAL_FIGURE_FILENAMES,
        VisualizationError,
        render_all_figures,
    )
    from vov_data_preprocessing.schemas import QualityFlag

    _, _, src_dir, _, _, records = _make_full_source_bundle(
        tmp_repo,
        monkeypatch,
        publish_phase02_outputs,
        output_dir="artifacts/reports/fig_check",
    )
    fig_dir = src_dir / "figures"
    forbidden_markers = [str(tmp_repo), "Ban tin gia lap"] + [
        r.local_key for r in records
    ]

    for fname in CANONICAL_FIGURE_FILENAMES:
        p = fig_dir / fname
        assert p.is_file(), f"Missing PNG {fname}"
        with Image.open(p) as img:
            assert img.format == "PNG"
            w, h = img.size
            assert w >= 800 and h >= 500
            dpi_info = img.info.get("dpi")
            assert dpi_info is not None
            assert abs(float(dpi_info[0]) - 300.0) < 1.5
            assert abs(float(dpi_info[1]) - 300.0) < 1.5
            arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
            assert float(arr.std()) > 5.0
            for meta_k, meta_v in img.info.items():
                if meta_k == "dpi":
                    continue
                meta_txt = str(meta_v)
                for marker in forbidden_markers:
                    assert marker not in meta_txt

    # Fixture tính tay: kiểm tra biên L == t vs L == t + 1, CER > 1.0, ma trận 28x28 & rò rỉ figure.
    fignums_before = list(plt.get_fignums())
    n_flags = len(QualityFlag)
    mat_28 = np.zeros((n_flags, n_flags), dtype=np.int64)
    mat_28[0, 0] = 2
    mat_28[1, 1] = 1
    mat_28[0, 1] = mat_28[1, 0] = 1
    hand_payloads: dict[str, Any] = {
        "02_quality_flags_and_cooccurrence": {
            "total_records": 3,
            "flag_names": [f.value for f in QualityFlag],
            "flag_counts": np.diag(mat_28).tolist(),
            "cooccurrence_matrix": mat_28.tolist(),
        },
        "04_token_overflow_comparison": {
            "encoders": [
                {
                    "model_name": "phobert_base_v2",
                    "display_label": "PhoBERT-base-v2",
                    "is_exact": True,
                    "word_segmentation": "pyvi",
                    "checkpoint_max_length": 256,
                    "n_valid": 4,
                    "n_zero_content": 0,
                    "total_tokens": [
                        255,
                        256,
                        257,
                        512,
                    ],  # Biên L=256 không tràn, L=257 tràn!
                    "overflow_rates_by_threshold": {256: 0.5, 512: 0.0},
                    "is_verified_real_tokenizer": False,
                }
            ],
            "comparison_thresholds": [256, 512],
            "encoder_comparison_aligned": None,
            "skipped_encoder_note": None,
            "contains_unverified_tokenizer": True,
        },
        "07_asr_divergence_distribution": {
            "cer_values": [0.01, 0.05, 0.15, 1.35],
            "wer_values": [0.02, 0.10, 0.25, 1.50],
            "length_ratios": [0.4, 1.0, 1.2, 2.5],
            "cer_severity_bins": [0.0, 0.02, 0.10, 0.25, 0.50],
            "extreme_length_ratio_min": 0.5,
            "extreme_length_ratio_max": 2.0,
        },
    }
    hand_out = tmp_repo / "artifacts" / "reports" / "hand_figs"
    viz_cfg = VisualizationConfig(
        dpi=150, figure_format="png", font_family="DejaVu Sans"
    )
    gen = render_all_figures(hand_payloads, hand_out, viz_cfg)
    assert len(gen) == 3
    assert list(plt.get_fignums()) == fignums_before
    assert list(hand_out.glob("*.tmp")) == []

    # Sai lệch 1 - ECDF(t) != overflow_rate(t) -> VisualizationError (KHÔNG skip âm thầm!)
    bad_p = {
        "04_token_overflow_comparison": {
            **hand_payloads["04_token_overflow_comparison"],
            "encoders": [
                {
                    **hand_payloads["04_token_overflow_comparison"]["encoders"][0],
                    "overflow_rates_by_threshold": {
                        256: 0.75,
                        512: 0.0,
                    },  # Sai! L=256 chỉ tràn 2/4 = 0.5
                }
            ],
        }
    }
    with pytest.raises(VisualizationError) as bad_exc:
        render_all_figures(bad_p, hand_out, viz_cfg)
    assert bad_exc.value.error_code == "figure_data_consistency_error"
    assert list(plt.get_fignums()) == fignums_before

    # Ép savefig ném OSError -> đóng sạch figure & không sót .tmp
    from matplotlib.figure import Figure

    def _boom_savefig(self: Any, *args: Any, **kwargs: Any) -> None:
        raise OSError("simulated disk full during savefig")

    with monkeypatch.context() as mp:
        mp.setattr(Figure, "savefig", _boom_savefig)
        with pytest.raises(VisualizationError) as save_exc:
            render_all_figures(hand_payloads, hand_out, viz_cfg)
    assert save_exc.value.error_code == "figure_render_failed"
    assert list(plt.get_fignums()) == fignums_before
    assert list(hand_out.glob("*.tmp")) == []

    # Kiểm tra bất biến hình 06 (tổng cặp nội cụm = k(k-1)/2) và hình 08 (sum(size)+unassigned == n_fit)
    fig06_bad = {
        "06_dedup_cluster_and_similarity": {
            "cluster_size_histogram": {"1": 2, "3": 1},
            "intra_indel_ratios": [
                0.9,
                0.85,
            ],  # Sai: cụm size=3 phải có 3*(3-1)/2 = 3 cặp
            "intra_jaccard_ratios": [0.8, 0.7],
            "total_intra_cluster_pairs": 3,
            "tau_verify_from_phase02": 0.85,
            "review_lower_bound": 0.75,
        }
    }
    with pytest.raises(VisualizationError) as e06:
        render_all_figures(fig06_bad, hand_out, viz_cfg)
    assert e06.value.error_code == "figure_data_consistency_error"

    fig08_bad = {
        "08_topic_k_selection_and_sizes": {
            "k_values_evaluated": [2],
            "k_values_skipped": [],
            "model_level_metrics": {
                ("kmeans", 2): {"metric_value": 0.4, "stability_hungarian": 0.8},
                ("nmf", 2): {"metric_value": 1.2, "stability_hungarian": 0.7},
            },
            "topic_sizes": {
                ("kmeans", 2): {1: 4, 2: 5},
                ("nmf", 2): {1: 3, 2: 4},
            },
            "unassigned_counts": {
                ("kmeans", 2): 0,
                ("nmf", 2): 1,
            },  # Sai: 3+4+1=8 != n_fit=9
            "model_statuses": {("kmeans", 2): "completed", ("nmf", 2): "completed"},
            "n_fit": 9,
            "clusters_used": 9,
        }
    }
    with pytest.raises(VisualizationError) as e08:
        render_all_figures(fig08_bad, hand_out, viz_cfg)
    assert e08.value.error_code == "figure_data_consistency_error"
    assert list(plt.get_fignums()) == fignums_before


def test_step09_report_only_reuse_success_spies_and_default_sibling_dir(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Nhóm 4: full -> report-only thành công (mặc định <src>_report & đích riêng), dựng lại MD, 0 lần gọi runner/probe/render."""
    base_cfg_path, local_cfg_path, src_dir, sw_rel, tpl_rel, _ = (
        _make_full_source_bundle(
            tmp_repo,
            monkeypatch,
            publish_phase02_outputs,
            output_dir="artifacts/reports/reuse_src",
            with_custom_topic_files=True,
            export_manual_review=False,
        )
    )
    src_before = _snapshot_digest_map(src_dir)

    md_calls = 0
    real_build_md = pipeline_mod.build_eda_markdown_report

    def _spy_build_md(*args: Any, **kwargs: Any) -> str:
        nonlocal md_calls
        md_calls += 1
        return real_build_md(*args, **kwargs)

    def _forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(
            "Must NOT rerun analysis modules, probes, or figure rendering during report-only!"
        )

    monkeypatch.setattr(pipeline_mod, "build_eda_markdown_report", _spy_build_md)
    monkeypatch.setattr(pipeline_mod, "render_all_figures", _forbid)
    monkeypatch.setattr(pipeline_mod, "_run_corpus_stats_module", _forbid)
    monkeypatch.setattr(pipeline_mod, "_run_transcript_stats_module", _forbid)
    monkeypatch.setattr(pipeline_mod, "_run_token_analysis_module", _forbid)
    monkeypatch.setattr(pipeline_mod, "_run_audio_stats_module", _forbid)
    monkeypatch.setattr(pipeline_mod, "_run_dedup_audit_module", _forbid)
    monkeypatch.setattr(pipeline_mod, "_run_asr_analysis_module", _forbid)
    monkeypatch.setattr(pipeline_mod, "_run_topic_discovery_module", _forbid)
    monkeypatch.setattr(
        pipeline_mod.HuggingFaceExactTokenCounter, "count_tokens", _forbid
    )
    import vov_data_analysis.audio_stats as audio_mod

    monkeypatch.setattr(audio_mod, "probe_audio_file", _forbid)

    # Mặc định sibling <src>_report
    rc_def = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/reuse_src",
            "--topic-stopwords-file",
            str(sw_rel),
            "--topic-templates-file",
            str(tpl_rel),
        ],
        repo_root=tmp_repo,
    )
    cap_def = capsys.readouterr()
    assert rc_def == 0, cap_def.err
    assert "[REPORT-ONLY]" in cap_def.out
    assert md_calls == 1

    sibling_dir = tmp_repo / "artifacts" / "reports" / "reuse_src_report"
    assert (sibling_dir / "eda_manifest.json").is_file()
    assert (sibling_dir / "eda_report.md").is_file()
    rebuilt_md = (sibling_dir / "eda_report.md").read_text(encoding="utf-8")
    assert "`report_only`" in rebuilt_md
    assert rebuilt_md != (src_dir / "eda_report.md").read_text(encoding="utf-8")
    assert _snapshot_digest_map(src_dir) == src_before

    # Xác minh cả nguồn và đích
    assert report_mod.verify_eda_outputs(
        src_dir / "eda_manifest.json", repo_root=tmp_repo
    )
    assert report_mod.verify_eda_outputs(
        sibling_dir / "eda_manifest.json", repo_root=tmp_repo
    )

    # Từ chối export_json=false & export_markdown=false rõ ràng trên report_only
    no_json_cfg = tmp_repo / "configs" / "no_json.local.yaml"
    no_json_cfg.write_text(
        local_cfg_path.read_text(encoding="utf-8").replace(
            "export_json: true", "export_json: false"
        ),
        encoding="utf-8",
    )
    rc_nj = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(no_json_cfg),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/reuse_src",
            "--topic-stopwords-file",
            str(sw_rel),
            "--topic-templates-file",
            str(tpl_rel),
        ],
        repo_root=tmp_repo,
    )
    cap_nj = capsys.readouterr()
    assert rc_nj == 2 and "json_export_required" in cap_nj.err

    no_md_cfg = tmp_repo / "configs" / "no_md.local.yaml"
    no_md_cfg.write_text(
        local_cfg_path.read_text(encoding="utf-8").replace(
            "export_markdown: true", "export_markdown: false"
        ),
        encoding="utf-8",
    )
    rc_nm = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(no_md_cfg),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/reuse_src",
            "--topic-stopwords-file",
            str(sw_rel),
            "--topic-templates-file",
            str(tpl_rel),
        ],
        repo_root=tmp_repo,
    )
    cap_nm = capsys.readouterr()
    assert rc_nm == 2 and "markdown_export_disabled_in_config" in cap_nm.err


def test_step09_reuse_blocked_across_all_4_layers_and_overlap_guard(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Nhóm 5 & 6: chặn từng yếu tố đơn lẻ qua đủ 4 lớp, giữ nguyên đích cũ và chặn nguồn/đích trùng."""
    base_cfg_path, local_cfg_path, src_dir, sw_rel, tpl_rel, records = (
        _make_full_source_bundle(
            tmp_repo,
            monkeypatch,
            publish_phase02_outputs,
            output_dir="artifacts/reports/guard_src",
            with_custom_topic_files=True,
            export_manual_review=False,
        )
    )
    dst_rel = "artifacts/reports/guard_dst"

    def _run_ro(
        extra_args: list[str] | None = None,
        *,
        local_override: Path | None = None,
        src_rel: str = "artifacts/reports/guard_src",
    ) -> tuple[int, str]:
        argv = [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_override or local_cfg_path),
            "--report-only",
            "--from-artifacts",
            src_rel,
            "--output-dir",
            dst_rel,
            "--topic-stopwords-file",
            str(sw_rel),
            "--topic-templates-file",
            str(tpl_rel),
        ]
        if extra_args:
            argv.extend(extra_args)
        rc = cli_eda.main(argv, repo_root=tmp_repo)
        cap = capsys.readouterr()
        return rc, cap.out + cap.err

    # Chặn trùng nguồn/đích kể cả có --force-overwrite
    rc_ov = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--report-only",
            "--from-artifacts",
            "artifacts/reports/guard_src",
            "--output-dir",
            "artifacts/reports/guard_src",
            "--force-overwrite",
        ],
        repo_root=tmp_repo,
    )
    cap_ov = capsys.readouterr()
    assert rc_ov == 2
    assert "source_target_overlap" in cap_ov.err

    # LỚP 1: sửa 1 byte PNG, MD, CSV, summary, metadata
    for rel_tamper in (
        "figures/01_modality_coverage.png",
        "eda_report.md",
        "tables/transcript_lengths.csv",
        "eda_summary.json",
        "run_metadata.json",
    ):
        tp = src_dir / rel_tamper
        orig_b = tp.read_bytes()
        tp.write_bytes(orig_b + b" ")
        rc_t, err_t = _run_ro()
        assert rc_t == 1 and "artifact_checksum_mismatch" in err_t, (rel_tamper, err_t)
        tp.write_bytes(orig_b)

    # LỚP 1: xóa đồng thời file PNG & dòng manifest -> bị chặn bởi incomplete_manifest
    import json

    manifest_p = src_dir / "eda_manifest.json"
    orig_manifest = manifest_p.read_bytes()
    png_del_p = src_dir / "figures" / "01_modality_coverage.png"
    orig_png_del = png_del_p.read_bytes()
    m_obj_png = json.loads(orig_manifest.decode("utf-8"))
    m_obj_png["artifacts"] = [
        a
        for a in m_obj_png["artifacts"]
        if a["relative_path"] != "figures/01_modality_coverage.png"
    ]
    manifest_p.write_text(json.dumps(m_obj_png, indent=2), encoding="utf-8")
    png_del_p.unlink()
    rc_del_png, err_del_png = _run_ro()
    assert rc_del_png == 1 and "incomplete_manifest" in err_del_png
    manifest_p.write_bytes(orig_manifest)
    png_del_p.write_bytes(orig_png_del)

    # LỚP 1: xóa đồng thời file CSV & dòng manifest -> bị chặn bởi incomplete_manifest
    tbl_p = src_dir / "tables" / "transcript_lengths.csv"
    orig_tbl = tbl_p.read_bytes()
    m_obj = json.loads(orig_manifest.decode("utf-8"))
    m_obj["artifacts"] = [
        a
        for a in m_obj["artifacts"]
        if a["relative_path"] != "tables/transcript_lengths.csv"
    ]
    manifest_p.write_text(json.dumps(m_obj, indent=2), encoding="utf-8")
    tbl_p.unlink()
    rc_del, err_del = _run_ro()
    assert rc_del == 1 and "incomplete_manifest" in err_del
    manifest_p.write_bytes(orig_manifest)
    tbl_p.write_bytes(orig_tbl)

    # LỚP 1: trộn run_id giữa manifest và eda_summary.json -> metadata_summary_mismatch
    m_mix = json.loads(orig_manifest.decode("utf-8"))
    m_mix["run_id"] = "run_20260101T000000Z_deadbeef"
    manifest_p.write_text(json.dumps(m_mix, indent=2), encoding="utf-8")
    rc_mix, err_mix = _run_ro()
    assert rc_mix == 1 and "metadata_summary_mismatch" in err_mix
    manifest_p.write_bytes(orig_manifest)

    # LỚP 1: dùng nguồn partial -> bị chặn bởi incomplete_manifest
    rc_part = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(local_cfg_path),
            "--output-dir",
            "artifacts/reports/partial_src_bad",
            "--modules",
            "corpus_stats",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_part == 0
    rc_use_part, err_use_part = _run_ro(src_rel="artifacts/reports/partial_src_bad")
    assert rc_use_part == 1 and "incomplete_manifest" in err_use_part

    # LỚP 3 (giữ nguyên JSONL): đổi seed và đổi tokenizer_revision -> config_mismatch
    bad_cfg = tmp_repo / "configs" / "bad_seed.local.yaml"
    bad_cfg.write_text(
        local_cfg_path.read_text(encoding="utf-8") + "\nseed: 99\n",
        encoding="utf-8",
    )
    rc3, err3 = _run_ro(local_override=bad_cfg)
    assert rc3 == 1 and "config_mismatch" in err3

    bad_rev_cfg = tmp_repo / "configs" / "bad_rev.local.yaml"
    bad_rev_cfg.write_text(
        local_cfg_path.read_text(encoding="utf-8").replace(
            "tokenizer_revision: main", "tokenizer_revision: v2", 1
        ),
        encoding="utf-8",
    )
    rc3_rev, err3_rev = _run_ro(local_override=bad_rev_cfg)
    assert rc3_rev == 1 and "config_mismatch" in err3_rev

    # LỚP 4 (giữ nguyên JSONL & config snapshot): sửa file tokenizer cục bộ tại cùng đường dẫn
    tok_cfg = tmp_repo / "local_toks" / "bamibert" / "tokenizer_config.json"
    orig_tok = tok_cfg.read_bytes()
    tok_cfg.write_bytes(orig_tok.replace(b"16", b"17"))
    rc4_tok, err4_tok = _run_ro()
    assert rc4_tok == 1 and "resource_fingerprint_mismatch" in err4_tok
    tok_cfg.write_bytes(orig_tok)

    # LỚP 4: sửa file stopwords & templates tại cùng đường dẫn -> resource_fingerprint_mismatch
    sw_path = tmp_repo / str(sw_rel)
    orig_sw = sw_path.read_bytes()
    sw_path.write_text("tu_dung_khac\n", encoding="utf-8")
    rc4_sw, err4_sw = _run_ro()
    assert rc4_sw == 1 and "resource_fingerprint_mismatch" in err4_sw
    sw_path.write_bytes(orig_sw)

    tpl_path = tmp_repo / str(tpl_rel)
    orig_tpl = tpl_path.read_bytes()
    tpl_path.write_text("suffix\tket thuc ban tin gia lap\n", encoding="utf-8")
    rc4_tpl, err4_tpl = _run_ro()
    assert rc4_tpl == 1 and "resource_fingerprint_mismatch" in err4_tpl
    tpl_path.write_bytes(orig_tpl)

    # LỚP 4: sửa byte nội dung tệp WAV đủ điều kiện trên đĩa -> resource_fingerprint_mismatch
    first_wav_rel = next(r.audio_rel_path for r in records if r.audio_rel_path)
    wav_path = tmp_repo / "vov_data_collector" / "data" / first_wav_rel
    orig_wav = wav_path.read_bytes()
    tampered_wav = bytearray(orig_wav)
    tampered_wav[-1] ^= 0xFF
    wav_path.write_bytes(bytes(tampered_wav))
    rc4_au, err4_au = _run_ro()
    assert rc4_au == 1 and "resource_fingerprint_mismatch" in err4_au
    wav_path.write_bytes(orig_wav)

    # LỚP 2: thay đầu vào Phase 02 hợp lệ khác (9 cụm singleton nguyên vẹn) -> input_checksum_mismatch
    publish_phase02_outputs(tmp_repo, records[:9], from_interim=True)
    rc2, err2 = _run_ro()
    assert rc2 == 1 and "input_checksum_mismatch" in err2

    # Đích chưa từng được ghi trong mọi ca lỗi
    assert not (tmp_repo / dst_rel).exists()


def test_step09_full_publish_error_and_keyboard_interrupt_preserve_existing_target(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Nhóm 6: tiêm OSError lúc vẽ hình & KeyboardInterrupt lúc hoán đổi -> bảo toàn từng byte đích cũ."""
    base_cfg_path, local_cfg_path, target_dir, _, _, _ = _make_full_source_bundle(
        tmp_repo,
        monkeypatch,
        publish_phase02_outputs,
        output_dir="artifacts/reports/rollback_target",
        export_manual_review=False,
    )
    before = _snapshot_digest_map(target_dir)

    def _boom_render(*args: Any, **kwargs: Any) -> Any:
        raise OSError("simulated figure write failure")

    with monkeypatch.context() as mp:
        mp.setattr(pipeline_mod, "render_all_figures", _boom_render)
        rc_err = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(local_cfg_path),
                "--force-overwrite",
            ],
            repo_root=tmp_repo,
        )
    capsys.readouterr()
    assert rc_err == 1
    assert _snapshot_digest_map(target_dir) == before

    real_move = report_mod._move_dir

    def _ki_swap(src: Path, dst: Path) -> None:
        if ".staging." in src.name and dst == target_dir.resolve():
            raise KeyboardInterrupt("Ctrl+C during full swap")
        real_move(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(report_mod, "_move_dir", _ki_swap)
        rc_ki = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(local_cfg_path),
                "--force-overwrite",
            ],
            repo_root=tmp_repo,
        )
    capsys.readouterr()
    assert rc_ki == 130
    assert _snapshot_digest_map(target_dir) == before


# ==============================================================================
# Step 09 Revision 01: Regression Tests (R5, R6, R7, R8)
# ==============================================================================


def test_rev01_r5_immutable_artifacts_prewrite_validation_and_single_snapshot(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """R5: chặn payload immutable_artifacts sai trước mọi lần ghi & chỉ đọc snapshot nguồn một lần."""
    import json as _json

    base_cfg_path, local_cfg_path, src_dir, _, _, _ = _make_full_source_bundle(
        tmp_repo,
        monkeypatch,
        publish_phase02_outputs,
        output_dir="artifacts/reports/r5_src",
        export_manual_review=False,
    )
    manifest_obj = report_mod.verify_eda_outputs(
        src_dir / "eda_manifest.json", repo_root=tmp_repo
    )
    summary_obj = report_mod.EdaSummaryReport.model_validate_json(
        (src_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    meta_obj = report_mod.RunMetadata.model_validate_json(
        (src_dir / "run_metadata.json").read_text(encoding="utf-8")
    )
    valid_imm: dict[str, tuple[bytes, Any, Any]] = {}
    for item in manifest_obj.artifacts:
        if item.relative_path in ("eda_manifest.json", "eda_report.md"):
            continue
        valid_imm[item.relative_path] = (
            (src_dir / item.relative_path).read_bytes(),
            item.kind,
            item.sensitivity,
        )

    existing_dst = tmp_repo / "artifacts" / "reports" / "r5_existing_dst"
    shutil.copytree(src_dir, existing_dst)
    existing_before = _snapshot_digest_map(existing_dst)

    def _forbid_write(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(
            "Must validate immutable_artifacts BEFORE creating staging or writing any bytes!"
        )

    bad_cases: list[dict[str, tuple[bytes, Any, Any]]] = []
    # 1. path traversal
    c_trav = dict(valid_imm)
    c_trav["tables/../escape.csv"] = (b"a\n1\n", "table", "public_aggregate")
    bad_cases.append(c_trav)
    # 2. case collision
    c_dup = dict(valid_imm)
    c_dup["TABLES/eligibility.csv"] = c_dup["tables/eligibility.csv"]
    bad_cases.append(c_dup)
    # 3. wrong kind/sensitivity
    c_kind = dict(valid_imm)
    c_kind["figures/01_modality_coverage.png"] = (
        c_kind["figures/01_modality_coverage.png"][0],
        "table",
        "local_only_sensitive",
    )
    bad_cases.append(c_kind)
    # 4. eda_report.md leaked inside immutable_artifacts
    c_md = dict(valid_imm)
    c_md["eda_report.md"] = (b"# old\n", "report", "public_aggregate")
    bad_cases.append(c_md)
    # 5. tampered eda_summary.json disagreeing with summary arg
    c_sum = dict(valid_imm)
    s_bad = _json.loads(c_sum["eda_summary.json"][0].decode("utf-8"))
    s_bad["run_id"] = "run_20260101T000000Z_bad00000"
    c_sum["eda_summary.json"] = (
        _json.dumps(s_bad).encode("utf-8"),
        "summary",
        "public_aggregate",
    )
    bad_cases.append(c_sum)
    # 6. missing required figure
    c_miss = dict(valid_imm)
    del c_miss["figures/01_modality_coverage.png"]
    bad_cases.append(c_miss)

    with monkeypatch.context() as mp:
        mp.setattr(report_mod.tempfile, "mkdtemp", _forbid_write)
        mp.setattr(report_mod, "_atomic_write_bytes", _forbid_write)
        for bad_imm in bad_cases:
            with pytest.raises(ReportExportError):
                report_mod.publish_eda_outputs(
                    summary=summary_obj,
                    tables={},
                    manual_review_tables={},
                    markdown_report="# rebuilt ok\n",
                    run_metadata=meta_obj,
                    output_dir="artifacts/reports/r5_existing_dst",
                    force_overwrite=True,
                    repo_root=tmp_repo,
                    immutable_artifacts=bad_imm,
                    allow_preserved_review_status=True,
                )
    assert _snapshot_digest_map(existing_dst) == existing_before

    # Layer 3 config mismatch must reject BEFORE streaming eligible audio hashing!
    bad_cfg = tmp_repo / "configs" / "r5_bad_seed.local.yaml"
    bad_cfg.write_text(
        local_cfg_path.read_text(encoding="utf-8") + "\nseed: 77\n",
        encoding="utf-8",
    )
    with monkeypatch.context() as mp:
        mp.setattr(
            pipeline_mod, "_compute_eligible_audio_content_sha256", _forbid_write
        )
        rc_cfg = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(bad_cfg),
                "--report-only",
                "--from-artifacts",
                "artifacts/reports/r5_src",
                "--output-dir",
                "artifacts/reports/r5_should_not_exist",
            ],
            repo_root=tmp_repo,
        )
        cap_cfg = capsys.readouterr()
        assert rc_cfg == 1 and "config_mismatch" in cap_cfg.err
    assert not (tmp_repo / "artifacts" / "reports" / "r5_should_not_exist").exists()

    # Single snapshot: sửa source_dir SAU khi load_verified_corpus -> report-only vẫn dùng trọn snapshot đã xác minh (không đọc lại nguồn)
    real_loader = pipeline_mod.load_verified_corpus
    src_md = src_dir / "eda_report.md"
    orig_src_md = src_md.read_bytes()

    def _mutate_src_after_loader(*args: Any, **kwargs: Any) -> Any:
        res = real_loader(*args, **kwargs)
        src_md.write_bytes(orig_src_md + b"\n<!-- mutated mid-run -->\n")
        return res

    with monkeypatch.context() as mp:
        mp.setattr(pipeline_mod, "load_verified_corpus", _mutate_src_after_loader)
        rc_snap = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(local_cfg_path),
                "--report-only",
                "--from-artifacts",
                "artifacts/reports/r5_src",
                "--output-dir",
                "artifacts/reports/r5_snap_dst",
            ],
            repo_root=tmp_repo,
        )
        cap_snap = capsys.readouterr()
    src_md.write_bytes(orig_src_md)
    assert rc_snap == 0, cap_snap.err
    rebuilt_snap_md = (
        tmp_repo / "artifacts" / "reports" / "r5_snap_dst" / "eda_report.md"
    ).read_text(encoding="utf-8")
    assert "mutated mid-run" not in rebuilt_snap_md
    assert report_mod.verify_eda_outputs(
        tmp_repo / "artifacts" / "reports" / "r5_snap_dst" / "eda_manifest.json",
        repo_root=tmp_repo,
    )


def test_rev01_r6_fig04_both_threshold_sets_step_ecdf_and_fig08_k16_no_overlap(
    tmp_repo: Path,
) -> None:
    """R6: Hình 04 hỗ trợ cả 2 dải ngưỡng + ECDF bậc thang đúng (n=1, trùng lặp, log); Hình 08 K=6..16 (n=8000) 0 chồng lấp."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt
    import numpy as np

    from vov_data_analysis.config import VisualizationConfig
    from vov_data_analysis.visualization import (
        _render_fig_04_token_overflow,
        _render_fig_08_topic_discovery,
        render_all_figures,
    )

    out_dir = tmp_repo / "artifacts" / "reports" / "r6_figs"
    viz_cfg = VisualizationConfig(
        dpi=300, figure_format="png", font_family="DejaVu Sans"
    )

    # 1. Hình 04: hai dải ngưỡng + n=1 + giá trị trùng + biên t và t+1
    short_tokens = [18, 22, 24, 25, 25, 26, 27, 28, 30, 31]
    long_tokens = [180, 256, 257, 420, 512, 513, 1024, 1500, 2048, 2049, 3200]
    for label, vals, thresholds in (
        ("short_demo", short_tokens, [16, 32, 64, 256, 2048]),
        ("design_real", long_tokens, [256, 512, 1024, 2048, 4096]),
        ("single_sample", [25], [16, 32, 64, 256, 2048]),
        ("all_equal", [25, 25, 25, 25], [16, 32, 64, 256, 2048]),
    ):
        ov = {
            t: float(sum(1 for v in vals if v > t)) / float(len(vals))
            for t in thresholds
        }
        payload04 = {
            "encoders": [
                {
                    "model_name": "phobert_base_v2",
                    "display_label": "PhoBERT-base-v2",
                    "is_exact": True,
                    "word_segmentation": "pyvi",
                    "checkpoint_max_length": 256,
                    "n_valid": len(vals),
                    "n_zero_content": 0,
                    "total_tokens": vals,
                    "overflow_rates_by_threshold": ov,
                    "is_verified_real_tokenizer": False,
                },
                {
                    "model_name": "bamibert",
                    "display_label": "BamiBERT",
                    "is_exact": True,
                    "word_segmentation": "none",
                    "checkpoint_max_length": 2048,
                    "n_valid": len(vals),
                    "n_zero_content": 0,
                    "total_tokens": vals,
                    "overflow_rates_by_threshold": ov,
                    "is_verified_real_tokenizer": False,
                },
            ],
            "comparison_thresholds": thresholds,
            "encoder_comparison_aligned": True,
            "skipped_encoder_note": None,
            "contains_unverified_tokenizer": True,
        }
        fig, _ = _render_fig_04_token_overflow(plt, payload04)
        try:
            ax_ecdf = fig.axes[1]
            # Trục ECDF phải dùng log scale để vùng < 32 không bị nén thành 1 vạch đứng khi M=2048
            assert ax_ecdf.get_xscale() == "log", (
                f"{label}: expected log xscale on fig 04 ECDF"
            )
            step_lines = [ln for ln in ax_ecdf.get_lines() if len(ln.get_xdata()) >= 3]
            assert step_lines, f"{label}: missing ECDF step curve"
            ys = np.asarray(step_lines[0].get_ydata(), dtype=np.float64)
            assert ys[0] == 0.0 and ys[-1] == 1.0, (
                f"{label}: ECDF step must start at y=0 and end at y=1"
            )
        finally:
            plt.close(fig)

    # 2. Hình 08 stress test: K=[6, 8, 10, 12, 14, 16] (+ skipped 18), n_fit=8000 (nhãn 3-4 chữ số)
    k_eval = [6, 8, 10, 12, 14, 16]
    n_fit = 8000
    model_metrics: dict[tuple[str, int], dict[str, float | None]] = {}
    topic_sizes: dict[tuple[str, int], dict[int, int]] = {}
    unassigned_map: dict[tuple[str, int], int] = {}
    status_map: dict[tuple[str, int], str] = {}
    for k in k_eval:
        base_sz = (n_fit - 120) // k
        rem = (n_fit - 120) - base_sz * k
        sizes_km = {t: base_sz + (1 if t <= rem else 0) for t in range(1, k + 1)}
        # Giả lập 1 topic rỗng ở K=16 cho NMF
        if k == 16:
            sizes_nmf = {
                t: (0 if t == 16 else (n_fit - 120) // 15) for t in range(1, k + 1)
            }
            sizes_nmf[1] += (n_fit - 120) - sum(sizes_nmf.values())
        else:
            sizes_nmf = {t: base_sz + (1 if t <= rem else 0) for t in range(1, k + 1)}
        model_metrics[("kmeans", k)] = {
            "metric_value": 0.12 + 0.01 * k,
            "stability_hungarian": 0.88 - 0.02 * (k - 6),
        }
        model_metrics[("nmf", k)] = {
            "metric_value": 42.0 - 1.5 * k,
            "stability_hungarian": 0.91 - 0.015 * (k - 6),
        }
        topic_sizes[("kmeans", k)] = sizes_km
        topic_sizes[("nmf", k)] = sizes_nmf
        unassigned_map[("kmeans", k)] = 120
        unassigned_map[("nmf", k)] = 120
        status_map[("kmeans", k)] = "completed_with_caution" if k == 16 else "completed"
        status_map[("nmf", k)] = "completed"

    payload08 = {
        "k_values_evaluated": k_eval,
        "k_values_skipped": [18],
        "model_level_metrics": model_metrics,
        "topic_sizes": topic_sizes,
        "unassigned_counts": unassigned_map,
        "model_statuses": status_map,
        "n_fit": n_fit,
        "clusters_used": n_fit,
    }
    fig8, _ = _render_fig_08_topic_discovery(plt, payload08)
    try:
        fig8.canvas.draw()
        renderer = fig8.canvas.get_renderer()
        for ax in fig8.axes:
            # Kiểm tra chồng lấp bounding-box của xtick labels
            xt_boxes = [
                lbl.get_window_extent(renderer=renderer)
                for lbl in ax.get_xticklabels()
                if lbl.get_visible() and lbl.get_text().strip()
            ]
            for i in range(len(xt_boxes)):
                for j in range(i + 1, len(xt_boxes)):
                    assert not xt_boxes[i].overlaps(xt_boxes[j]), (
                        f"X-tick overlap in subplot {ax.get_title()!r}: "
                        f"{xt_boxes[i]} vs {xt_boxes[j]}"
                    )
            # Kiểm tra chồng lấp các text trực tiếp trên subplot (ví dụ số trên cột)
            txt_boxes = [
                t.get_window_extent(renderer=renderer)
                for t in ax.texts
                if t.get_visible() and t.get_text().strip()
            ]
            for i in range(len(txt_boxes)):
                for j in range(i + 1, len(txt_boxes)):
                    assert not txt_boxes[i].overlaps(txt_boxes[j]), (
                        f"Bar/text overlap in subplot {ax.get_title()!r}: "
                        f"{txt_boxes[i]} vs {txt_boxes[j]}"
                    )
    finally:
        plt.close(fig8)

    gen = render_all_figures(
        {"08_topic_k_selection_and_sizes": payload08}, out_dir, viz_cfg
    )
    assert len(gen) == 1 and gen[0].path.is_file()


def test_rev01_r7_renderer_mid_draw_failure_closes_only_new_figure(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R7: lỗi xảy ra sau plt.subplots() nhưng trước return vẫn phải đóng đúng figure mới, giữ nguyên figure ngoài."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt
    from matplotlib.axes import Axes

    from vov_data_analysis.config import VisualizationConfig
    from vov_data_analysis.visualization import VisualizationError, render_all_figures

    user_fig = plt.figure()
    try:
        before = list(plt.get_fignums())
        assert user_fig.number in before

        def _boom_hist(self: Any, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("simulated mid-draw failure in Axes.hist")

        monkeypatch.setattr(Axes, "hist", _boom_hist)
        out_dir = tmp_repo / "artifacts" / "reports" / "r7_mid_fail"
        viz_cfg = VisualizationConfig(
            dpi=150, figure_format="png", font_family="DejaVu Sans"
        )
        payload07 = {
            "07_asr_divergence_distribution": {
                "cer_values": [0.01, 0.05, 0.2],
                "wer_values": [0.02, 0.08, 0.3],
                "length_ratios": [0.9, 1.0, 1.1],
                "cer_severity_bins": [0.0, 0.02, 0.1, 0.25, 0.5],
                "extreme_length_ratio_min": 0.5,
                "extreme_length_ratio_max": 2.0,
            }
        }
        with pytest.raises(VisualizationError) as exc_info:
            render_all_figures(payload07, out_dir, viz_cfg)
        assert exc_info.value.error_code == "figure_render_failed"
        assert list(plt.get_fignums()) == before
        assert list(out_dir.glob("*.tmp")) == []
    finally:
        plt.close(user_fig)


def test_rev01_r8_markdown_trial_warning_absent_files_and_gate3_chunk_stats(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """R8: cảnh báo trial/synthetic, không trỏ tới file chưa xuất ở Gate 2/4/ASR, và bảng chunking Gate 3."""
    from tests.analysis.test_pipeline_and_cli import (
        _build_rich_step09_records,
        _copy_distinct_mock_tokenizers,
        _install_offline_tokenizer_shims,
        _write_step09_full_local_yaml,
    )

    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, is_trial_run=True, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    for exp_mr, exp_csv in (
        (False, False),
        (False, True),
        (True, False),
        (True, True),
    ):
        tag = f"r8_mr{int(exp_mr)}_csv{int(exp_csv)}"
        local_p = _write_step09_full_local_yaml(
            tmp_repo,
            output_dir=f"artifacts/reports/{tag}",
            export_manual_review=exp_mr,
            export_csv=exp_csv,
        )
        cfg = load_analysis_config(
            base_cfg_path, local_config_path=local_p, repo_root=tmp_repo
        )
        res = pipeline_mod.run_eda_pipeline(
            cfg, allow_trial_input=True, repo_root=tmp_repo
        )
        assert res.output_dir is not None
        md = (res.output_dir / "eda_report.md").read_text(encoding="utf-8")

        # 1. Cảnh báo trial / synthetic nổi bật đầu báo cáo
        assert "is_trial_input = true" in md
        assert "CẢNH BÁO DỮ LIỆU THỬ / TỔNG HỢP" in md
        # 2. Gate 1 N/A, Gate 2-4 pending, review_status pending_human_review
        assert "Gate 1" in md and "N/A" in md
        assert "pending_human_review" in md
        # 3. Gate 3 có P50/P95/Max chunk & tách estimator
        assert "P50 chunk" in md and "P95 chunk" in md and "Max chunk" in md
        assert "n_valid" in md and "n_zero_content" in md

        # 4. Không trỏ người dùng mở tệp không tồn tại
        if not exp_mr:
            assert "chưa xuất" in md.lower()
            assert (
                "Đọc `dedup_multi_clusters.csv`, `dedup_intercluster_summary.csv` và `manual_review/dedup_*.csv`"
                not in md
            )
            assert "xem gói `manual_review/asr_divergence_samples.csv`" not in md
        else:
            assert (
                res.output_dir / "manual_review" / "asr_divergence_samples.csv"
            ).is_file()
            assert "manual_review/asr_divergence_samples.csv" in md

        if not exp_csv:
            assert "export_csv_tables = false" in md
            assert "Đọc `topic_model_selection.csv`" not in md
        else:
            assert "topic_model_selection.csv" in md


def _build_hotfix_rev01_synthetic_inputs(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    *,
    output_dir: str = "artifacts/reports/hotfix_rev01_src",
    title_override: str = "Test",
    extra_title_override: str | None = "Minh",
) -> tuple[
    EdaSummaryReport,
    RunMetadata,
    dict[str, pd.DataFrame],
    dict[str, pd.DataFrame],
    list[str],
    Path,
    Path,
    Any,
]:
    """Dựng bộ summary/metadata/tables synthetic 100% để kiểm thử Hotfix Revision 01."""
    from tests.analysis.test_pipeline_and_cli import (
        _build_rich_step09_records,
        _copy_distinct_mock_tokenizers,
        _install_offline_tokenizer_shims,
        _write_step09_full_local_yaml,
    )

    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    records[0] = records[0].model_copy(update={"title": title_override})
    if extra_title_override is not None and len(records) > 1:
        records[1] = records[1].model_copy(update={"title": extra_title_override})
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg_path = _write_step09_full_local_yaml(tmp_repo, output_dir=output_dir)
    cfg = load_analysis_config(
        base_cfg_path, local_config_path=local_cfg_path, repo_root=tmp_repo
    )
    res = pipeline_mod.run_eda_pipeline(cfg, repo_root=tmp_repo)
    assert res.output_dir is not None
    summary = EdaSummaryReport.model_validate_json(
        (res.output_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    run_meta = RunMetadata.model_validate_json(
        (res.output_dir / "run_metadata.json").read_text(encoding="utf-8")
    )
    forbidden = list(
        pipeline_mod._extract_forbidden_source_values(
            pipeline_mod.load_verified_corpus(cfg, repo_root=tmp_repo)
        )
    )
    return summary, run_meta, {}, {}, forbidden, base_cfg_path, local_cfg_path, res


def test_hotfix_rev01_static_markdown_lines_allow_benign_4char_titles_and_full_roundtrip(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Hotfix Rev 01 (scenarios 1, 2, 8): title 4 ký tự trùng văn bản tĩnh không gây false positive."""
    from tests.analysis.test_pipeline_and_cli import (
        _build_rich_step09_records,
        _copy_distinct_mock_tokenizers,
        _install_offline_tokenizer_shims,
        _write_step09_full_local_yaml,
    )

    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    # Hai tiêu đề synthetic 4 ký tự trùng từ nằm trong khung Markdown tĩnh (Gold Test / train/val/test / xác minh).
    records[0] = records[0].model_copy(update={"title": "Test"})
    records[1] = records[1].model_copy(update={"title": "Minh"})
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg_path = _write_step09_full_local_yaml(
        tmp_repo, output_dir="artifacts/reports/hotfix_rev01_full"
    )
    cfg = load_analysis_config(
        base_cfg_path, local_config_path=local_cfg_path, repo_root=tmp_repo
    )
    corpus = pipeline_mod.load_verified_corpus(cfg, repo_root=tmp_repo)
    forbidden = pipeline_mod._extract_forbidden_source_values(corpus)

    # Full run phải xuất thành công cả eda_report.md và vượt qua verify_eda_outputs.
    full_res = pipeline_mod.run_eda_pipeline(cfg, repo_root=tmp_repo)
    assert full_res.output_dir is not None
    assert full_res.technical_status is TechnicalStatus.COMPLETE
    manifest = report_mod.verify_eda_outputs(
        full_res.output_dir / "eda_manifest.json",
        expected_input_fingerprints=corpus.input_fingerprints,
        expected_config_sha256=compute_config_snapshot_sha256(cfg.to_safe_snapshot()),
        repo_root=tmp_repo,
        forbidden_source_values=forbidden,
    )
    assert manifest.technical_status is TechnicalStatus.COMPLETE

    # Report-only run cũng phải dựng lại và xác minh nhất quán với cùng forbidden_values.
    rebuilt_dir = tmp_repo / "artifacts" / "reports" / "hotfix_rev01_report_only"
    ro_res = pipeline_mod.run_eda_pipeline(
        cfg,
        report_only=True,
        from_artifacts=str(full_res.output_dir),
        output_dir=str(rebuilt_dir),
        repo_root=tmp_repo,
    )
    assert ro_res.output_dir == rebuilt_dir
    ro_manifest = report_mod.verify_eda_outputs(
        rebuilt_dir / "eda_manifest.json",
        expected_input_fingerprints=corpus.input_fingerprints,
        expected_config_sha256=compute_config_snapshot_sha256(cfg.to_safe_snapshot()),
        repo_root=tmp_repo,
        forbidden_source_values=forbidden,
    )
    assert ro_manifest.technical_status is TechnicalStatus.COMPLETE
    assert (
        report_mod.can_reuse_artifacts(
            full_res.output_dir / "eda_manifest.json",
            expected_input_fingerprints=corpus.input_fingerprints,
            expected_config_sha256=compute_config_snapshot_sha256(
                cfg.to_safe_snapshot()
            ),
            expected_resource_fingerprints=dict(manifest.resource_fingerprints),
            repo_root=tmp_repo,
            forbidden_source_values=forbidden,
            raise_on_mismatch=True,
        )
        is True
    )


def test_hotfix_rev01_dynamic_slots_still_block_4char_title_and_static_word_leaks(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Hotfix Rev 01 (scenarios 3, 4, 6): khe động chứa title 4 ký tự trùng từ tĩnh vẫn bị chặn."""
    from vov_data_analysis.visualization import GeneratedFigure

    summary, run_meta, _, _, forbidden, _, _, res = (
        _build_hotfix_rev01_synthetic_inputs(
            tmp_repo,
            monkeypatch,
            publish_phase02_outputs,
            output_dir="artifacts/reports/hotfix_rev01_dyn",
            title_override="Test",
            extra_title_override="Minh",
        )
    )
    # 1. source_run_id trong dòng report_only (không phân biệt hoa/thường và chuỗi con)
    for bad_run_id in ("run_test_01", "RUN_TEST_01", "x_minh_y"):
        with pytest.raises(ReportExportError) as exc_info:
            report_mod.build_eda_markdown_report(
                summary,
                run_meta,
                mode_label="report_only",
                source_run_id=bad_run_id,
                forbidden_values=forbidden,
            )
        assert exc_info.value.error_code == "source_data_leak_detected"

    # 2. supplementary_notes (khe động)
    with pytest.raises(ReportExportError) as exc_info:
        report_mod.build_eda_markdown_report(
            summary,
            run_meta,
            supplementary_notes={"fig04_extra_counting_cost": "ghi chu TEST noi bo"},
            forbidden_values=forbidden,
        )
    assert exc_info.value.error_code == "source_data_leak_detected"

    # 3. figure_skip_reasons (khe động)
    with pytest.raises(ReportExportError) as exc_info:
        report_mod.build_eda_markdown_report(
            summary,
            run_meta,
            figure_skip_reasons={"01_modality_coverage.png": "ly do minh hoa"},
            forbidden_values=forbidden,
        )
    assert exc_info.value.error_code == "source_data_leak_detected"

    # 4. GeneratedFigure.description / title (khe động)
    bad_fig = GeneratedFigure(
        filename="01_modality_coverage.png",
        path=res.output_dir / "figures" / "01_modality_coverage.png",
        description="Bieu do chua prefix_test_suffix",
        source_module="corpus_stats",
        title="Hinh 01",
    )
    with pytest.raises(ReportExportError) as exc_info:
        report_mod.build_eda_markdown_report(
            summary,
            run_meta,
            generated_figures=[bad_fig],
            forbidden_values=forbidden,
        )
    assert exc_info.value.error_code == "source_data_leak_detected"

    # 5. summary.warnings (khe động)
    bad_summary = summary.model_copy(
        update={"warnings": [*summary.warnings, "warn_TEST_flag"]}
    )
    with pytest.raises(ReportExportError) as exc_info:
        report_mod.build_eda_markdown_report(
            bad_summary,
            run_meta,
            forbidden_values=forbidden,
        )
    assert exc_info.value.error_code == "source_data_leak_detected"


def test_hotfix_rev01_blocks_all_source_fields_paths_urls_and_tampered_static_lines() -> (
    None
):
    """Hotfix Rev 01 (scenarios 5, 6, 7, 9): chặn mọi trường nguồn, hoa/thường, URL/path và sửa dòng tĩnh."""
    forbidden = [
        "rec_aaaaaaaaaaaaaaaaaaaaaaaa",
        "aaaaaaaaaaaaaaaaaaaaaaaa",
        "Noi dung goc ASR synthetic rat dai",
        "Ban bien tap synthetic rat dai",
        "Tieu de bi mat synthetic",
        "Test",
        "Minh",
    ]
    # Kiểm tra từng trường nguồn & không phân biệt hoa/thường / chuỗi con
    for leaked in (
        "Dong thuong chua rec_aaaaaaaaaaaaaaaaaaaaaaaa o giua.",
        "Dong thuong chua AAAAAAAAAAAAAAAAAAAAAAAA hoa.",
        "Dong thuong chua noi dung goc asr synthetic rat dai.",
        "Dong thuong chua BAN BIEN TAP SYNTHETIC RAT DAI.",
        "Dong thuong chua tieu de bi mat synthetic.",
        "Dong tinh bi chinh sua: Gold Test va train/val/test co them ghi chu.",
        "- Các ngưỡng heuristic trong báo cáo này đều được đánh dấu Test.",
    ):
        with pytest.raises(ReportExportError) as exc_info:
            report_mod._validate_markdown_public_safety(
                f"# Bao cao\n\n{leaked}\n", forbidden_values=forbidden
            )
        assert exc_info.value.error_code == "source_data_leak_detected"

    # Kiểm tra đường dẫn máy & URL nội bộ vẫn bị chặn
    for bad_path_or_url in (
        "Duong dan C:\\Users\\alice\\secret.txt bi lo.",
        "Dia chi http://127.0.0.1:8080/internal bi lo.",
    ):
        with pytest.raises(ReportExportError) as exc_info:
            report_mod._validate_markdown_public_safety(
                f"# Bao cao\n\n{bad_path_or_url}\n", forbidden_values=forbidden
            )
        assert exc_info.value.error_code == "source_data_leak_detected"

    # Kiểm tra rò rỉ đa dòng trải qua 2 dòng không phải dòng tĩnh chuẩn
    with pytest.raises(ReportExportError) as exc_info:
        report_mod._validate_markdown_public_safety(
            "Dong 1 noi dung goc asr\nsynthetic rat dai\n",
            forbidden_values=["noi dung goc asr\nsynthetic rat dai"],
        )
    assert exc_info.value.error_code == "source_data_leak_detected"


def test_hotfix_rev01_tampered_report_on_disk_and_atomic_rollback_on_leak(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Hotfix Rev 01 (scenarios 9, 10): phát hiện sửa eda_report.md và bảo toàn nguyên tử khi lỗi."""
    from tests.analysis.test_pipeline_and_cli import (
        _build_rich_step09_records,
        _copy_distinct_mock_tokenizers,
        _install_offline_tokenizer_shims,
        _write_step09_full_local_yaml,
    )

    _copy_distinct_mock_tokenizers(tmp_repo)
    _install_offline_tokenizer_shims(monkeypatch)
    records = _build_rich_step09_records(tmp_repo)
    records[0] = records[0].model_copy(update={"title": "Test"})
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg_path = _write_step09_full_local_yaml(
        tmp_repo, output_dir="artifacts/reports/hotfix_rev01_atomic"
    )
    cfg = load_analysis_config(
        base_cfg_path, local_config_path=local_cfg_path, repo_root=tmp_repo
    )
    corpus = pipeline_mod.load_verified_corpus(cfg, repo_root=tmp_repo)
    forbidden = pipeline_mod._extract_forbidden_source_values(corpus)
    res = pipeline_mod.run_eda_pipeline(cfg, repo_root=tmp_repo)
    assert res.output_dir is not None

    # 1. Cố tình sửa eda_report.md (kể cả cập nhật lại checksum trong manifest) để chèn dữ liệu nguồn -> bị chặn!
    tampered_dir = tmp_repo / "artifacts" / "reports" / "hotfix_rev01_tampered"
    shutil.copytree(res.output_dir, tampered_dir)
    md_path = tampered_dir / "eda_report.md"
    new_md_bytes = (md_path.read_text(encoding="utf-8") + "\nDong chen Test\n").encode(
        "utf-8"
    )
    md_path.write_bytes(new_md_bytes)
    man_path = tampered_dir / "eda_manifest.json"
    man_data = json.loads(man_path.read_text(encoding="utf-8"))
    for art in man_data["artifacts"]:
        if art["relative_path"] == "eda_report.md":
            art["bytes"] = len(new_md_bytes)
            art["sha256"] = hashlib.sha256(new_md_bytes).hexdigest()
    man_path.write_text(json.dumps(man_data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ReportExportError) as exc_info:
        report_mod.verify_eda_outputs(
            man_path,
            expected_input_fingerprints=corpus.input_fingerprints,
            expected_config_sha256=compute_config_snapshot_sha256(
                cfg.to_safe_snapshot()
            ),
            repo_root=tmp_repo,
            forbidden_source_values=forbidden,
        )
    assert exc_info.value.error_code == "source_data_leak_detected"

    # 2. Khi publish_eda_outputs thất bại vì leak ở báo cáo mới, bản cũ vẫn còn nguyên và không sót staging.
    orig_manifest_bytes = (res.output_dir / "eda_manifest.json").read_bytes()
    orig_summary = EdaSummaryReport.model_validate_json(
        (res.output_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    orig_meta = RunMetadata.model_validate_json(
        (res.output_dir / "run_metadata.json").read_text(encoding="utf-8")
    )
    new_safe_cfg = orig_summary.safe_config.model_copy(
        update={"export_csv_tables": False, "export_manual_review_bundles": False}
    )
    orig_summary_no_csv = orig_summary.model_copy(update={"safe_config": new_safe_cfg})
    orig_meta_no_csv = orig_meta.model_copy(
        update={
            "safe_config": new_safe_cfg,
            "config_snapshot_sha256": compute_config_snapshot_sha256(new_safe_cfg),
        }
    )
    with pytest.raises(ReportExportError) as exc_info:
        report_mod.publish_eda_outputs(
            orig_summary_no_csv,
            {},
            {},
            "# Bao cao\n\nDong ro ri Test\n",
            orig_meta_no_csv,
            res.output_dir,
            force_overwrite=True,
            repo_root=tmp_repo,
            forbidden_source_values=forbidden,
        )
    assert exc_info.value.error_code == "source_data_leak_detected"
    assert (res.output_dir / "eda_manifest.json").read_bytes() == orig_manifest_bytes
    leftover_staging = list((tmp_repo / "artifacts" / "reports").glob("*.staging.*"))
    assert leftover_staging == []
