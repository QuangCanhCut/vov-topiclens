"""Kiểm thử tích hợp đầu-cuối (E2E) từ CLI tới tệp xuất cuối cho Phase 02 (`vov_data_preprocessing` — Bước 8).

Toàn bộ kiểm thử chạy qua `subprocess` trên repo tạm cô lập với dữ liệu tổng hợp,
tuyệt đối không đọc hoặc ghi vào kho VOV thật hay `configs/preprocessing.local.yaml`.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from tests.preprocessing.test_cli import _setup_subprocess_repo
from tests.preprocessing.test_pipeline import (
    _make_docx_bytes,
    _make_manifest_line,
    _write_asset,
)
from vov_data_preprocessing.config import PreprocessingConfig, load_config
from vov_data_preprocessing.exporter import (
    InterimCacheMetadata,
    InterimCacheRecord,
    read_interim_cache_metadata,
    verify_published_outputs,
)
from vov_data_preprocessing.schemas import (
    ProcessedRecord,
    QualityFlag,
    SummaryReport,
    export_processed_record_json_schema,
    make_record_id,
)

GOLDEN_TEN_PROCESSED_BYTES = 14413
GOLDEN_TEN_PROCESSED_SHA256 = (
    "785537da99787e4d5d52b39aa5a6f05388553fe0079daa7b36c1b89cf3a7927f"
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _snapshot_tree_hashes(root: Path) -> dict[str, tuple[int, str]]:
    snapshot: dict[str, tuple[int, str]] = {}
    for item in sorted(root.rglob("*")):
        if item.is_file():
            raw = item.read_bytes()
            snapshot[item.relative_to(root).as_posix()] = (len(raw), _sha256_bytes(raw))
    return snapshot


def _run_cli_subprocess(
    repo: Path, args: list[str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/run_preprocessing.py", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _load_repo_cfg(
    repo: Path,
    *,
    cli_overrides: dict[str, Any] | None = None,
    auto_discover_local: bool = False,
) -> PreprocessingConfig:
    return load_config(
        repo / "configs" / "preprocessing.example.yaml",
        cli_overrides=cli_overrides,
        auto_discover_local=auto_discover_local,
        repo_root=repo,
    )


def _independent_audit_outputs(
    repo: Path,
    cfg: PreprocessingConfig,
    *,
    expected_processed_bytes: int | None = None,
    expected_processed_sha256: str | None = None,
) -> tuple[SummaryReport, list[ProcessedRecord], InterimCacheMetadata]:
    interim_dir = repo / cfg.active_interim_dir
    processed_dir = repo / cfg.active_processed_dir
    summary_path = processed_dir / cfg.output.summary_filename
    interim_jsonl = interim_dir / cfg.output.interim_filename
    interim_meta_path = interim_dir / cfg.output.interim_meta_filename
    processed_jsonl = processed_dir / cfg.output.processed_filename

    summary = verify_published_outputs(
        summary_path,
        interim_dir=interim_dir,
        config=cfg,
        repo_root=repo,
        allow_partial=False,
    )

    # Đối chiếu độc lập checksum trên đĩa và đảm bảo summary không tự băm chính nó
    parquet_path = processed_dir / cfg.output.processed_parquet_filename
    expected_paths = {
        interim_jsonl.name: interim_jsonl,
        interim_meta_path.name: interim_meta_path,
    }
    if cfg.output.export_jsonl:
        expected_paths[processed_jsonl.name] = processed_jsonl
    if cfg.output.export_parquet:
        expected_paths[parquet_path.name] = parquet_path
    assert summary_path.name not in expected_paths
    assert {e.artifact_name for e in summary.output_files} == set(expected_paths)
    for entry in summary.output_files:
        raw = expected_paths[entry.artifact_name].read_bytes()
        assert len(raw) == entry.bytes
        assert _sha256_bytes(raw) == entry.sha256

    # Kiểm tra trực tiếp các object trên đĩa, trước khi Pydantic có thể ép kiểu.
    raw_rows: list[dict[str, Any]] = []
    if cfg.output.export_jsonl:
        raw_processed = processed_jsonl.read_bytes()
        assert not raw_processed.startswith(b"\xef\xbb\xbf")
        assert b"\r" not in raw_processed
        if raw_processed:
            assert raw_processed.endswith(b"\n")
        if expected_processed_bytes is not None:
            assert len(raw_processed) == expected_processed_bytes
        if expected_processed_sha256 is not None:
            assert _sha256_bytes(raw_processed) == expected_processed_sha256
        raw_rows = [
            json.loads(line.decode("utf-8")) for line in raw_processed.splitlines()
        ]
    if cfg.output.export_parquet:
        import pyarrow.parquet as pq

        parquet_rows = pq.read_table(parquet_path).to_pylist()
        if cfg.output.export_jsonl:
            assert parquet_rows == raw_rows
        else:
            raw_rows = parquet_rows

    # So sánh JSON Schema snapshot với schema sinh trong bộ nhớ (không ghi đè snapshot)
    repo_schema = json.loads(
        Path("schemas/preprocessed_record.schema.json").read_text(encoding="utf-8")
    )
    assert repo_schema == export_processed_record_json_schema(None)

    # Đối chiếu tập & thứ tự (local_key, record_id) từ manifest -> interim -> processed
    manifest_lines = [
        json.loads(line)
        for line in (repo / cfg.manifest_path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    scoped_manifest = (
        manifest_lines[: cfg.runtime.limit]
        if cfg.runtime.limit is not None
        else manifest_lines
    )
    expected_pairs = [
        (item["local_key"], make_record_id(item["local_key"]))
        for item in scoped_manifest
    ]

    interim_rows = [
        InterimCacheRecord.model_validate_json(line)
        for line in interim_jsonl.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    processed_rows: list[ProcessedRecord] = []
    validator_cls = jsonschema.validators.validator_for(repo_schema)
    validator_cls.check_schema(repo_schema)
    validator = validator_cls(repo_schema)
    for raw_row in raw_rows:
        validator.validate(raw_row)
        processed_rows.append(ProcessedRecord.model_validate(raw_row))

    assert len(expected_pairs) == summary.total_records
    assert [(r.local_key, r.record_id) for r in interim_rows] == expected_pairs
    assert [(r.local_key, r.record_id) for r in processed_rows] == expected_pairs
    assert len({r.local_key for r in processed_rows}) == len(processed_rows)

    # Tự đếm thống kê modality, quality_flags và clusters từ processed_rows để đối chiếu SummaryReport
    for kind, state_attr in (
        ("original", "original_state"),
        ("edited", "edited_state"),
        ("audio", "audio_state"),
    ):
        mod = summary.modalities[kind]
        states = [getattr(r, state_attr) for r in processed_rows]
        assert mod.manifest_ok == sum(s.collector_status == "ok" for s in states)
        assert mod.manifest_unavailable == sum(
            s.collector_status == "unavailable" for s in states
        )
        assert mod.manifest_error == sum(s.collector_status == "error" for s in states)
        assert mod.manifest_missing == sum(
            s.collector_status == "missing" for s in states
        )
        assert mod.file_exists_count == sum(s.file_exists for s in states)
        assert mod.integrity_passed_count == sum(s.integrity_passed for s in states)
        if kind == "audio":
            assert mod.extraction_succeeded_count is None
        else:
            assert mod.extraction_succeeded_count == sum(
                s.extraction_succeeded is True for s in states
            )

    flag_counter: Counter[QualityFlag] = Counter()
    for row in processed_rows:
        flag_counter.update(row.quality_flags)
    assert dict(summary.quality_flag_counts) == dict(flag_counter)

    clusters: dict[str, list[ProcessedRecord]] = {}
    for row in processed_rows:
        clusters.setdefault(row.duplicate_cluster_id, []).append(row)
    for members in clusters.values():
        assert all(r.duplicate_cluster_size == len(members) for r in members), (
            "cluster_size_mismatch"
        )
        assert len({r.duplicate_match_type for r in members}) == 1, (
            "cluster_type_mismatch"
        )
    hist_counter = Counter(str(len(members)) for members in clusters.values())
    assert sum(hist_counter.values()) == summary.deduplication.total_clusters
    assert (
        sum(int(sz) * cnt for sz, cnt in hist_counter.items()) == summary.total_records
    )
    assert summary.deduplication.cluster_size_histogram == dict(
        sorted(hist_counter.items(), key=lambda kv: int(kv[0]))
    )
    assert summary.deduplication.singleton_clusters == sum(
        len(members) == 1 for members in clusters.values()
    )
    assert summary.deduplication.exact_clusters == sum(
        len(members) > 1 and members[0].duplicate_match_type == "exact"
        for members in clusters.values()
    )
    assert summary.deduplication.near_clusters == sum(
        len(members) > 1 and members[0].duplicate_match_type == "near"
        for members in clusters.values()
    )
    assert summary.deduplication.records_in_multi_clusters == sum(
        len(members) for members in clusters.values() if len(members) > 1
    )
    assert summary.deduplication.empty_or_unusable_records == sum(
        r.dedup_source_variant == "none" for r in processed_rows
    )

    cache_meta = read_interim_cache_metadata(interim_meta_path)
    return summary, processed_rows, cache_meta


def test_e2e_cli_fresh_a_b_cache_c_threshold_change_and_independent_audit(
    tmp_path: Path,
) -> None:
    """8.3 & 8.4: Fresh A -> Fresh B -> Cache C -> Đổi ngưỡng qua CLI thật trên repo tạm cô lập."""
    repo = _setup_subprocess_repo(tmp_path)
    raw_before = _snapshot_tree_hashes(repo / "vov_data_collector" / "data")
    cfg_base = _load_repo_cfg(repo)

    # 1. Fresh A
    proc_a = _run_cli_subprocess(
        repo,
        ["--config", "configs/preprocessing.example.yaml", "--no-parquet"],
    )
    assert proc_a.returncode == 0, proc_a.stderr
    assert "[OFFICIAL]" in proc_a.stdout
    sum_a, rows_a, meta_a = _independent_audit_outputs(
        repo,
        cfg_base,
        expected_processed_bytes=GOLDEN_TEN_PROCESSED_BYTES,
        expected_processed_sha256=GOLDEN_TEN_PROCESSED_SHA256,
    )
    assert sum_a.quality_flag_counts.get(QualityFlag.TOO_SHORT_ORIGINAL, 0) == 2
    assert sum_a.quality_flag_counts.get(QualityFlag.TOO_SHORT_EDITED, 0) == 0
    assert sum_a.deduplication.total_clusters == 6
    assert sum_a.deduplication.singleton_clusters == 3
    assert sum_a.deduplication.exact_clusters == 2
    assert sum_a.deduplication.near_clusters == 1
    assert sum_a.deduplication.records_in_multi_clusters == 7
    assert sum_a.deduplication.empty_or_unusable_records == 2
    assert sum_a.deduplication.cluster_size_histogram == {"1": 3, "2": 2, "3": 1}
    bytes_a = (repo / "data" / "processed" / "records_v1.jsonl").read_bytes()

    # 2. Fresh B (cùng snapshot, cùng cấu hình)
    proc_b = _run_cli_subprocess(
        repo,
        ["--config", "configs/preprocessing.example.yaml", "--no-parquet"],
    )
    assert proc_b.returncode == 0, proc_b.stderr
    sum_b, rows_b, meta_b = _independent_audit_outputs(
        repo,
        cfg_base,
        expected_processed_bytes=GOLDEN_TEN_PROCESSED_BYTES,
        expected_processed_sha256=GOLDEN_TEN_PROCESSED_SHA256,
    )
    assert (repo / "data" / "processed" / "records_v1.jsonl").read_bytes() == bytes_a
    assert rows_b == rows_a
    assert (
        meta_b.source_verification_fingerprint == meta_a.source_verification_fingerprint
    )
    assert sum_b.deduplication == sum_a.deduplication

    # 3. Cache C (--from-interim): processed giống A từng byte, cache giữ nguyên byte
    interim_path = repo / "data" / "interim" / "records_interim.jsonl"
    meta_path = repo / "data" / "interim" / "records_interim.meta.json"
    interim_before_c = interim_path.read_bytes()
    meta_before_c = meta_path.read_bytes()

    proc_c = _run_cli_subprocess(
        repo,
        [
            "--config",
            "configs/preprocessing.example.yaml",
            "--from-interim",
            "--no-parquet",
        ],
    )
    assert proc_c.returncode == 0, proc_c.stderr
    assert "from_interim" in proc_c.stdout
    cfg_cache = _load_repo_cfg(repo, cli_overrides={"runtime": {"from_interim": True}})
    _independent_audit_outputs(
        repo,
        cfg_cache,
        expected_processed_bytes=GOLDEN_TEN_PROCESSED_BYTES,
        expected_processed_sha256=GOLDEN_TEN_PROCESSED_SHA256,
    )
    assert (repo / "data" / "processed" / "records_v1.jsonl").read_bytes() == bytes_a
    assert interim_path.read_bytes() == interim_before_c
    assert meta_path.read_bytes() == meta_before_c

    # 4. Đổi ngưỡng (min_char_length=200, near_dup_verify_ratio=0.99) -> 7 cụm, so với fresh độc lập
    local_override_yaml = (
        "quality:\n"
        "  min_char_length: 200\n"
        "deduplication:\n"
        "  near_dup_verify_ratio: 0.99\n"
    )
    (repo / "configs" / "preprocessing.local.yaml").write_text(
        local_override_yaml, encoding="utf-8"
    )
    proc_mod_cache = _run_cli_subprocess(repo, ["--from-interim", "--no-parquet"])
    assert proc_mod_cache.returncode == 0, proc_mod_cache.stderr
    cfg_mod_cache = _load_repo_cfg(
        repo,
        cli_overrides={"runtime": {"from_interim": True}},
        auto_discover_local=True,
    )
    sum_mod_cache, rows_mod_cache, _ = _independent_audit_outputs(repo, cfg_mod_cache)
    assert sum_mod_cache.safe_config.min_char_length == 200
    assert sum_mod_cache.safe_config.near_dup_verify_ratio == 0.99
    assert sum_mod_cache.quality_flag_counts[QualityFlag.TOO_SHORT_ORIGINAL] == 7
    assert sum_mod_cache.quality_flag_counts[QualityFlag.TOO_SHORT_EDITED] == 3
    assert sum_mod_cache.deduplication.total_clusters == 7
    assert sum_mod_cache.deduplication.near_clusters == 0
    assert sum_mod_cache.deduplication.exact_clusters == 3

    fresh_mod_repo = _setup_subprocess_repo(tmp_path / "fresh_mod_wrap")
    (fresh_mod_repo / "configs" / "preprocessing.local.yaml").write_text(
        local_override_yaml, encoding="utf-8"
    )
    proc_mod_fresh = _run_cli_subprocess(fresh_mod_repo, ["--no-parquet"])
    assert proc_mod_fresh.returncode == 0, proc_mod_fresh.stderr
    cfg_mod_fresh = _load_repo_cfg(fresh_mod_repo, auto_discover_local=True)
    sum_mod_fresh, rows_mod_fresh, _ = _independent_audit_outputs(
        fresh_mod_repo, cfg_mod_fresh
    )
    assert (repo / "data" / "processed" / "records_v1.jsonl").read_bytes() == (
        fresh_mod_repo / "data" / "processed" / "records_v1.jsonl"
    ).read_bytes()
    assert rows_mod_cache == rows_mod_fresh
    assert sum_mod_cache.deduplication == sum_mod_fresh.deduplication
    assert sum_mod_cache.quality_flag_counts == sum_mod_fresh.quality_flag_counts

    # Đổi table_cell_separator phải bị từ chối cache và giữ nguyên output trước đó
    before_bad_sep = (repo / "data" / "processed" / "records_v1.jsonl").read_bytes()
    (repo / "configs" / "bad_sep.local.yaml").write_text(
        "normalization:\n  table_cell_separator: ' :: '\n", encoding="utf-8"
    )
    proc_bad_sep = _run_cli_subprocess(
        repo,
        ["--local-config", "configs/bad_sep.local.yaml", "--from-interim"],
    )
    assert proc_bad_sep.returncode == 1
    assert "cache_extraction_config_mismatch" in proc_bad_sep.stderr
    assert (
        repo / "data" / "processed" / "records_v1.jsonl"
    ).read_bytes() == before_bad_sep

    # Bất biến toàn bộ kho dữ liệu thô giả lập
    assert _snapshot_tree_hashes(repo / "vov_data_collector" / "data") == raw_before


def test_e2e_cli_trial_isolation_error_recovery_empty_batch_and_privacy(
    tmp_path: Path,
) -> None:
    """8.3 & 8.4: Cô lập trial, lỗi/phục hồi CLI, N=0 và kiểm tra riêng tư sentinel."""
    repo = _setup_subprocess_repo(tmp_path)
    cfg_official = _load_repo_cfg(repo)

    proc_off = _run_cli_subprocess(repo, ["--no-parquet"])
    assert proc_off.returncode == 0, proc_off.stderr
    off_files = {
        "interim": (repo / "data" / "interim" / "records_interim.jsonl"),
        "meta": (repo / "data" / "interim" / "records_interim.meta.json"),
        "processed": (repo / "data" / "processed" / "records_v1.jsonl"),
        "summary": (repo / "data" / "processed" / "preprocessing_summary.json"),
    }
    off_snapshot = {name: p.read_bytes() for name, p in off_files.items()}

    # 1. Các chế độ trial qua CLI thật
    for cli_args, overrides in (
        (["--limit", "3", "--no-parquet"], {"runtime": {"limit": 3}}),
        (["--limit", "50", "--no-parquet"], {"runtime": {"limit": 50}}),
        (["--skip-sha256", "--no-parquet"], {"runtime": {"skip_sha256": True}}),
        (
            ["--limit", "4", "--skip-sha256", "--no-parquet"],
            {"runtime": {"limit": 4, "skip_sha256": True}},
        ),
    ):
        res = _run_cli_subprocess(repo, cli_args)
        assert res.returncode == 0, res.stderr
        assert "[TRIAL]" in res.stdout
        trial_cfg = _load_repo_cfg(repo, cli_overrides=overrides)
        _independent_audit_outputs(repo, trial_cfg)
        for name, p in off_files.items():
            assert p.read_bytes() == off_snapshot[name]

    # Trial --from-interim sai limit -> exit 1, official nguyên vẹn
    bad_trial_cache = _run_cli_subprocess(
        repo, ["--limit", "5", "--skip-sha256", "--from-interim"]
    )
    assert bad_trial_cache.returncode == 1
    assert "cache_scope_mismatch" in bad_trial_cache.stderr
    for name, p in off_files.items():
        assert p.read_bytes() == off_snapshot[name]

    # 2. Sửa hỏng cache bên ngoài -> --from-interim phát hiện, giữ processed/summary cũ -> chạy fresh phục hồi
    off_files["interim"].write_text(
        off_files["interim"].read_text(encoding="utf-8") + "{corrupt_tail\n",
        encoding="utf-8",
    )
    proc_bad_cache = _run_cli_subprocess(repo, ["--from-interim", "--no-parquet"])
    assert proc_bad_cache.returncode == 1
    assert "invalid_cache_jsonl" in proc_bad_cache.stderr
    assert off_files["processed"].read_bytes() == off_snapshot["processed"]
    assert off_files["summary"].read_bytes() == off_snapshot["summary"]

    proc_recover = _run_cli_subprocess(repo, ["--no-parquet"])
    assert proc_recover.returncode == 0, proc_recover.stderr
    assert (
        verify_published_outputs(
            off_files["summary"], config=cfg_official, repo_root=repo
        ).total_records
        == 10
    )
    recovered_snapshot = {name: p.read_bytes() for name, p in off_files.items()}

    # 3. Manifest hỏng -> fresh exit 1, giữ nguyên bộ official vừa phục hồi
    manifest_p = repo / "vov_data_collector" / "data" / "manifest.jsonl"
    manifest_p.write_text(
        manifest_p.read_text(encoding="utf-8") + "{broken_manifest_line\n",
        encoding="utf-8",
    )
    proc_bad_manifest = _run_cli_subprocess(repo, ["--no-parquet"])
    assert proc_bad_manifest.returncode == 1
    assert "manifest_incomplete" in proc_bad_manifest.stderr
    for name, p in off_files.items():
        assert p.read_bytes() == recovered_snapshot[name]

    # 4. Batch rỗng N=0 qua CLI (fresh + --from-interim)
    empty_repo = _setup_subprocess_repo(tmp_path / "empty_e2e_wrap")
    raw_empty_dir = empty_repo / "vov_data_collector" / "data"
    shutil.rmtree(raw_empty_dir)
    raw_empty_dir.mkdir(parents=True)
    (raw_empty_dir / "manifest.jsonl").write_text("", encoding="utf-8")
    assert _run_cli_subprocess(empty_repo, ["--no-parquet"]).returncode == 0
    assert (
        _run_cli_subprocess(empty_repo, ["--from-interim", "--no-parquet"]).returncode
        == 0
    )
    empty_sum, empty_rows, _ = _independent_audit_outputs(
        empty_repo,
        _load_repo_cfg(empty_repo, cli_overrides={"runtime": {"from_interim": True}}),
        expected_processed_bytes=0,
    )
    assert empty_sum.total_records == 0
    assert empty_sum.deduplication.cluster_size_histogram == {}
    assert empty_rows == []

    # 5. Kiểm tra riêng tư sentinel (note, visible_cells, title, transcript, local_key, path) qua CLI
    priv_repo = _setup_subprocess_repo(tmp_path / "privacy_wrap")
    priv_raw = priv_repo / "vov_data_collector" / "data"
    shutil.rmtree(priv_raw)
    priv_raw.mkdir(parents=True)
    sentinels = {
        "text": "SENTINEL_E2E_TRANSCRIPT_9101",
        "title": "SENTINEL_E2E_TITLE_9102",
        "note": "SENTINEL_E2E_NOTE_9103",
        "cell": "SENTINEL_E2E_CELL_9104",
        "key": "SENTINEL_E2E_KEY_9105",
    }
    orig_asset = _write_asset(
        priv_raw,
        f"original/{sentinels['key']}.docx",
        _make_docx_bytes(
            f"{sentinels['text']} đủ dài để vượt quá ngưỡng năm mươi ký tự tiếng Việt."
        ),
    )
    orig_asset["note"] = sentinels["note"]
    line = _make_manifest_line(
        sentinels["key"],
        title=sentinels["title"],
        visible_cells=["1", sentinels["cell"], "Thời sự", "2026-01-15", "OK"],
        files={"original": orig_asset},
    )
    (priv_raw / "manifest.jsonl").write_text(line + "\n", encoding="utf-8")
    priv_ok = _run_cli_subprocess(priv_repo, ["--no-parquet"])
    assert priv_ok.returncode == 0, priv_ok.stderr

    priv_summary_txt = (
        priv_repo / "data" / "processed" / "preprocessing_summary.json"
    ).read_text(encoding="utf-8")
    priv_meta_txt = (
        priv_repo / "data" / "interim" / "records_interim.meta.json"
    ).read_text(encoding="utf-8")
    priv_proc_txt = (priv_repo / "data" / "processed" / "records_v1.jsonl").read_text(
        encoding="utf-8"
    )

    # Chuỗi đường dẫn Windows trong JSON có dấu gạch chéo ngược đã escape.
    priv_summary_txt = priv_summary_txt.replace("\\\\", "\\")
    priv_meta_txt = priv_meta_txt.replace("\\\\", "\\")
    for forbidden in (*sentinels.values(), str(priv_repo), priv_repo.as_posix()):
        assert forbidden not in priv_ok.stdout
        assert forbidden not in priv_ok.stderr
        assert forbidden not in priv_summary_txt
        assert forbidden not in priv_meta_txt
    assert sentinels["note"] not in priv_proc_txt
    assert sentinels["cell"] not in priv_proc_txt

    # Kịch bản lỗi với sentinel -> stderr không rò sentinel hay path
    (priv_raw / "manifest.jsonl").write_text(line + "\n{bad\n", encoding="utf-8")
    priv_err = _run_cli_subprocess(priv_repo, ["--no-parquet"])
    assert priv_err.returncode == 1
    for forbidden in (*sentinels.values(), str(priv_repo), priv_repo.as_posix()):
        assert forbidden not in priv_err.stdout
        assert forbidden not in priv_err.stderr


def test_audit_detects_invalid_types_and_inconsistent_clusters(tmp_path: Path) -> None:
    """Mỗi lần chỉ sửa một trường của thành viên thứ hai, đồng bộ lại checksum."""
    repo = _setup_subprocess_repo(tmp_path)
    cfg = _load_repo_cfg(repo)
    proc = _run_cli_subprocess(repo, ["--no-parquet"])
    assert proc.returncode == 0, proc.stderr
    _independent_audit_outputs(repo, cfg)
    processed = repo / cfg.active_processed_dir / cfg.output.processed_filename
    summary = processed.with_name(cfg.output.summary_filename)
    original = processed.read_bytes()
    original_summary = summary.read_bytes()
    for field, value, error, pattern in (
        ("char_count_original", "64", jsonschema.ValidationError, "integer"),
        ("duplicate_cluster_size", 3, AssertionError, "cluster_size_mismatch"),
        ("duplicate_match_type", "near", AssertionError, "cluster_type_mismatch"),
    ):
        lines = original.splitlines()
        row = json.loads(lines[1])
        assert row[field] != value
        row[field] = value
        lines[1] = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        data = b"\n".join(lines) + b"\n"
        processed.write_bytes(data)
        report = json.loads(original_summary)
        entry = next(
            e for e in report["output_files"] if e["artifact_name"] == processed.name
        )
        entry.update(bytes=len(data), sha256=_sha256_bytes(data))
        summary.write_text(json.dumps(report), encoding="utf-8")
        with pytest.raises(error, match=pattern):
            _independent_audit_outputs(repo, cfg)


@pytest.mark.parametrize("export_jsonl", [True, False], ids=["both", "parquet_only"])
def test_e2e_cli_audit_parquet_outputs(tmp_path: Path, export_jsonl: bool) -> None:
    pytest.importorskip("pyarrow.parquet")
    repo = _setup_subprocess_repo(tmp_path)
    (repo / "configs" / "preprocessing.local.yaml").write_text(
        f"output:\n  export_jsonl: {str(export_jsonl).lower()}\n  export_parquet: true\n",
        encoding="utf-8",
    )
    cfg = _load_repo_cfg(repo, auto_discover_local=True)
    assert cfg.output.export_jsonl == export_jsonl and cfg.output.export_parquet
    proc = _run_cli_subprocess(repo, ["--export-parquet"])
    assert proc.returncode == 0, proc.stderr
    assert (
        repo / cfg.active_processed_dir / cfg.output.processed_filename
    ).exists() == export_jsonl
    summary, rows, _ = _independent_audit_outputs(repo, cfg)
    assert summary.total_records == len(rows) == 10
    assert summary.deduplication.total_clusters == 6
