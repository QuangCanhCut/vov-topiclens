"""Kiểm thử Partial Report Publisher (`report.py`), toàn vẹn manifest, TOCTOU, Ctrl+C rollback và path guard (Step 02 Rev 01)."""

from __future__ import annotations

import hashlib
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
