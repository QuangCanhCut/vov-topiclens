"""Kiểm thử tích hợp cho `vov_data_preprocessing.pipeline` (Giai đoạn 02 — Bước 7).

Toàn bộ kiểm thử dùng dữ liệu tổng hợp trong `tmp_path`, tuyệt đối không đọc dữ liệu thật GĐ 01.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import traceback
from pathlib import Path
from typing import Any

import docx
import jsonschema
import pytest
from pydantic import ValidationError

from tests.preprocessing.test_deduplicator import (
    TEXT_A,
    TEXT_A2,
    TEXT_B,
    TEXT_B2,
    TEXT_C,
)
from tests.preprocessing.test_docx_extractor import (
    _build_altchunk_docx_bytes,
    _make_mhtml_bytes,
)
from vov_data_preprocessing import docx_extractor, pipeline
from vov_data_preprocessing.config import PreprocessingConfig, load_config
from vov_data_preprocessing.exporter import (
    ExportError,
    PreprocessingError,
    read_interim_cache_metadata,
    verify_published_outputs,
)
from vov_data_preprocessing.pipeline import (
    CacheError,
    PipelineError,
    PipelineRunResult,
    run_pipeline,
    run_preprocessing_pipeline,
)
from vov_data_preprocessing.schemas import (
    ProcessedRecord,
    QualityFlag,
    make_record_id,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _save_doc_bytes(doc: docx.document.Document) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_docx_bytes(text: str) -> bytes:
    doc = docx.Document()
    for line in text.split("\n"):
        doc.add_paragraph(line)
    return _save_doc_bytes(doc)


def _make_table_docx_bytes(rows_data: list[list[str]]) -> bytes:
    doc = docx.Document()
    table = doc.add_table(rows=len(rows_data), cols=len(rows_data[0]))
    for r_idx, row in enumerate(rows_data):
        for c_idx, val in enumerate(row):
            table.cell(r_idx, c_idx).text = val
    return _save_doc_bytes(doc)


def _write_asset(raw_dir: Path, rel_path: str, payload: bytes) -> dict[str, Any]:
    target = raw_dir / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    return {
        "path": rel_path,
        "bytes": len(payload),
        "sha256": _sha256_bytes(payload),
        "status": "ok",
        "note": None,
    }


def _make_manifest_line(
    local_key: str,
    *,
    title: str = "Bản tin tổng hợp",
    visible_cells: list[str] | None = None,
    files: dict[str, Any] | None = None,
) -> str:
    payload = {
        "local_key": local_key,
        "title": title,
        "visible_cells": (
            visible_cells
            if visible_cells is not None
            else ["1", title, "Thời sự", "2026-01-15", "HOÀN THÀNH"]
        ),
        "files": files if files is not None else {},
    }
    return json.dumps(payload, ensure_ascii=False)


def _populate_ten_record_repo(repo: Path) -> None:
    raw_dir = repo / "vov_data_collector" / "data"
    specs: list[tuple[int, bytes | None, bytes | None]] = [
        (1, _make_docx_bytes(TEXT_A), _make_docx_bytes(TEXT_B)),
        (2, _make_docx_bytes(TEXT_A2), None),
        (3, _make_docx_bytes(TEXT_B), None),
        (4, None, _make_docx_bytes(TEXT_B)),
        (5, _make_docx_bytes(TEXT_B2), None),
        (6, None, None),
        (7, _make_table_docx_bytes([["", ""], ["", ""]]), b"not-a-valid-zip"),
        (8, _make_docx_bytes("VOV"), None),
        (9, _make_docx_bytes("vov"), None),
        (10, _make_docx_bytes(TEXT_C), _make_docx_bytes(TEXT_B)),
    ]
    lines: list[str] = []
    for idx, orig_b, edit_b in specs:
        key = f"{idx:024d}"
        files_entry: dict[str, Any] = {}
        if orig_b is not None:
            files_entry["original"] = _write_asset(
                raw_dir, f"original/{key}.docx", orig_b
            )
        else:
            files_entry["original"] = {
                "path": None,
                "bytes": None,
                "sha256": None,
                "status": "unavailable",
                "note": None,
            }
        if edit_b is not None:
            files_entry["edited"] = _write_asset(raw_dir, f"edited/{key}.docx", edit_b)
        else:
            files_entry["edited"] = {
                "path": None,
                "bytes": None,
                "sha256": None,
                "status": "unavailable",
                "note": None,
            }
        files_entry["audio"] = _write_asset(
            raw_dir, f"audio/{key}.mp3", f"AUDIO_{idx}".encode("ascii")
        )
        lines.append(
            _make_manifest_line(key, title=f"Tin tổng hợp {idx}", files=files_entry)
        )
    (raw_dir / "manifest.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _create_isolated_repo(base_tmp: Path, name: str) -> Path:
    repo = base_tmp / name
    (repo / "configs").mkdir(parents=True)
    example_src = Path("configs/preprocessing.example.yaml")
    (repo / "configs" / "preprocessing.example.yaml").write_text(
        example_src.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (repo / "vov_data_collector" / "data").mkdir(parents=True)
    (repo / "data" / "interim").mkdir(parents=True)
    (repo / "data" / "processed").mkdir(parents=True)
    (repo / "schemas").mkdir()
    return repo


def _load_cfg(
    repo: Path,
    *,
    cli_overrides: dict[str, Any] | None = None,
) -> PreprocessingConfig:
    return load_config(
        repo / "configs" / "preprocessing.example.yaml",
        cli_overrides=cli_overrides,
        repo_root=repo,
    )


def _recompute_meta_for_jsonl(jsonl_path: Path, meta_path: Path) -> None:
    raw_bytes = jsonl_path.read_bytes()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["interim_jsonl_bytes"] = len(raw_bytes)
    meta["interim_jsonl_sha256"] = _sha256_bytes(raw_bytes)
    meta["record_count"] = len(raw_bytes.splitlines())
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


# ==============================================================================
# 1. Tích hợp Fresh Bước 2 -> 7 & Kiểm tra Schema / Checksum
# ==============================================================================


def test_fresh_pipeline_ten_record_golden_fixture_and_independent_verification(
    tmp_repo: Path,
) -> None:
    _populate_ten_record_repo(tmp_repo)
    cfg = _load_cfg(tmp_repo)
    run_res = run_pipeline(cfg, repo_root=tmp_repo)

    assert isinstance(run_res, PipelineRunResult)
    assert run_res.mode == "official"
    assert run_res.source_mode == "fresh"
    assert run_res.is_trial_run is False
    assert run_res.is_official_eligible is True
    assert run_res.total_records == 10

    dedup_sum = run_res.summary.deduplication
    assert dedup_sum.total_clusters == 6
    assert dedup_sum.singleton_clusters == 3
    assert dedup_sum.exact_clusters == 2
    assert dedup_sum.near_clusters == 1
    assert dedup_sum.records_in_multi_clusters == 7
    assert dedup_sum.empty_or_unusable_records == 2
    assert dedup_sum.cluster_size_histogram == {"1": 3, "2": 2, "3": 1}

    summary_path = tmp_repo / "data" / "processed" / "preprocessing_summary.json"
    interim_dir = tmp_repo / "data" / "interim"
    verified_summary = verify_published_outputs(
        summary_path,
        interim_dir=interim_dir,
        expected_artifacts=[
            "records_interim.jsonl",
            "records_interim.meta.json",
            "records_v1.jsonl",
        ],
    )
    assert verified_summary == run_res.summary

    processed_path = tmp_repo / "data" / "processed" / "records_v1.jsonl"
    schema = json.loads(
        Path("schemas/preprocessed_record.schema.json").read_text(encoding="utf-8")
    )
    rows = [
        ProcessedRecord.model_validate_json(line)
        for line in processed_path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 10
    assert [r.local_key for r in rows] == [f"{i:024d}" for i in range(1, 11)]
    for r in rows:
        jsonschema.validate(instance=r.model_dump(mode="json"), schema=schema)

    assert run_preprocessing_pipeline(cfg, repo_root=tmp_repo).total_records == 10


# ==============================================================================
# 2. Tương đương Cache (--from-interim), Bảng DOCX & Đổi tham số
# ==============================================================================


def test_from_interim_equivalence_no_docx_parse_and_cache_untouched(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _populate_ten_record_repo(tmp_repo)
    cfg_fresh = _load_cfg(tmp_repo)
    fresh_res = run_pipeline(cfg_fresh, repo_root=tmp_repo)

    processed_path = tmp_repo / "data" / "processed" / "records_v1.jsonl"
    interim_path = tmp_repo / "data" / "interim" / "records_interim.jsonl"
    meta_path = tmp_repo / "data" / "interim" / "records_interim.meta.json"

    fresh_processed_bytes = processed_path.read_bytes()
    cache_bytes_before = interim_path.read_bytes()
    meta_bytes_before = meta_path.read_bytes()

    # Spy chứng minh không gọi parser DOCX khi chạy --from-interim
    def _forbid_docx(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("DOCX parser must not be called during --from-interim.")

    monkeypatch.setattr(docx, "Document", _forbid_docx)
    monkeypatch.setattr(docx_extractor, "extract_docx_text", _forbid_docx)
    monkeypatch.setattr(pipeline, "extract_manifest_docx_records", _forbid_docx)

    cfg_cache = _load_cfg(tmp_repo, cli_overrides={"runtime": {"from_interim": True}})
    cache_res = run_pipeline(cfg_cache, repo_root=tmp_repo)

    assert cache_res.source_mode == "from_interim"
    assert cache_res.is_official_eligible is True
    assert processed_path.read_bytes() == fresh_processed_bytes
    assert interim_path.read_bytes() == cache_bytes_before
    assert meta_path.read_bytes() == meta_bytes_before

    fresh_dump = fresh_res.summary.model_dump()
    cache_dump = cache_res.summary.model_dump()
    fresh_dump.pop("run_timestamp_utc")
    cache_dump.pop("run_timestamp_utc")
    fresh_dump["safe_config"]["from_interim"] = True
    assert fresh_dump == cache_dump


def test_docx_tables_empty_table_real_pipe_and_separator_policy(
    tmp_path: Path,
) -> None:
    repo = _create_isolated_repo(tmp_path, "repo_tables")
    raw_dir = repo / "vov_data_collector" / "data"

    # 1. Bảng có chữ (< 50 ký tự thực nếu bỏ separator, nhưng >= 50 nếu tính separator!)
    # Text thực = "Mục Một | Giá Trị" -> với sep " | ":
    # Cell 1: "123456789012345678901234", Cell 2: "1234567890123456789012" (46 ký tự thực, + " | " = 49, thêm vài ký tự)
    # Dùng 2 ô: 24 + 24 = 48 ký tự thực (< 50) nhưng với sep " | " là 51 ký tự (>= 50)!
    table_docx = _make_table_docx_bytes(
        [["aaaaaaaaaaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbbbbbbbbbb"]]
    )
    empty_table_docx = _make_table_docx_bytes([["", ""], ["", ""]])
    real_pipe_docx = _make_docx_bytes(
        "Đoạn văn có dấu | thật sự ở trong nội dung bản tin thời sự buổi sáng hôm nay."
    )

    lines = [
        _make_manifest_line(
            f"{1:024d}",
            title="Bảng có chữ",
            files={
                "original": _write_asset(
                    raw_dir, f"original/{1:024d}.docx", table_docx
                ),
                "edited": _write_asset(
                    raw_dir, f"edited/{1:024d}.docx", real_pipe_docx
                ),
            },
        ),
        _make_manifest_line(
            f"{2:024d}",
            title="Bảng toàn ô trống",
            files={
                "original": _write_asset(
                    raw_dir, f"original/{2:024d}.docx", empty_table_docx
                ),
                "edited": _write_asset(
                    raw_dir, f"edited/{2:024d}.docx", empty_table_docx
                ),
            },
        ),
    ]
    (raw_dir / "manifest.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    cfg_fresh = _load_cfg(repo)
    run_pipeline(cfg_fresh, repo_root=repo)
    processed_path = repo / "data" / "processed" / "records_v1.jsonl"
    fresh_bytes = processed_path.read_bytes()

    rows = [
        ProcessedRecord.model_validate_json(line)
        for line in fresh_bytes.decode("utf-8").splitlines()
    ]
    # Bảng 48 ký tự thực < min_char_length=50 nên phải gắn TOO_SHORT_ORIGINAL dù có separator là 51 ký tự
    assert QualityFlag.TOO_SHORT_ORIGINAL in rows[0].quality_flags
    assert (
        rows[0].original_text == "aaaaaaaaaaaaaaaaaaaaaaaa | bbbbbbbbbbbbbbbbbbbbbbbb"
    )
    assert (
        rows[0].edited_text
        == "Đoạn văn có dấu | thật sự ở trong nội dung bản tin thời sự buổi sáng hôm nay."
    )
    # Bảng toàn ô trống không phải cặp dùng được
    assert QualityFlag.EMPTY_ORIGINAL in rows[1].quality_flags
    assert QualityFlag.EMPTY_EDITED in rows[1].quality_flags
    assert rows[1].has_paired_transcripts is False
    assert rows[1].dedup_source_variant == "none"

    cfg_cache = _load_cfg(repo, cli_overrides={"runtime": {"from_interim": True}})
    run_pipeline(cfg_cache, repo_root=repo)
    assert processed_path.read_bytes() == fresh_bytes

    # Đổi table_cell_separator phải bị từ chối cache
    cfg_bad_sep = _load_cfg(
        repo,
        cli_overrides={
            "runtime": {"from_interim": True},
            "normalization": {"table_cell_separator": " :: "},
        },
    )
    with pytest.raises(CacheError, match="cache_extraction_config_mismatch"):
        run_pipeline(cfg_bad_sep, repo_root=repo)


def test_from_interim_with_changed_quality_and_dedup_thresholds_matches_fresh(
    tmp_path: Path,
) -> None:
    repo_cache = _create_isolated_repo(tmp_path, "repo_cache")
    repo_fresh_new = _create_isolated_repo(tmp_path, "repo_fresh_new")
    _populate_ten_record_repo(repo_cache)
    _populate_ten_record_repo(repo_fresh_new)

    # Tạo cache với cấu hình baseline
    run_pipeline(_load_cfg(repo_cache), repo_root=repo_cache)

    # Đổi min_char_length (1000 -> đổi TOO_SHORT_ORIGINAL cho TEXT_A/B/C),
    # đổi high_repetition_threshold (0.05) và near_dup_verify_ratio (0.99 -> tách cụm near B/B2)
    new_overrides = {
        "quality": {
            "min_char_length": 200,
            "high_repetition_threshold": 0.05,
        },
        "deduplication": {
            "near_dup_verify_ratio": 0.99,
        },
    }
    cache_new_cfg = _load_cfg(
        repo_cache,
        cli_overrides={**new_overrides, "runtime": {"from_interim": True}},
    )
    fresh_new_cfg = _load_cfg(repo_fresh_new, cli_overrides=new_overrides)

    cache_new_res = run_pipeline(cache_new_cfg, repo_root=repo_cache)
    fresh_new_res = run_pipeline(fresh_new_cfg, repo_root=repo_fresh_new)

    # Cụm near ở baseline (3 thành viên B, B, B2) tách thành 1 cụm exact (size 2) + 1 unique (size 1)
    assert cache_new_res.summary.deduplication.near_clusters == 0
    assert cache_new_res.summary.deduplication.exact_clusters == 3
    assert (repo_cache / "data" / "processed" / "records_v1.jsonl").read_bytes() == (
        repo_fresh_new / "data" / "processed" / "records_v1.jsonl"
    ).read_bytes()
    assert cache_new_res.summary.deduplication == fresh_new_res.summary.deduplication
    assert (
        cache_new_res.summary.quality_flag_counts
        == fresh_new_res.summary.quality_flag_counts
    )

    # Đổi existing_category phải từ chối cache
    cfg_cat = _load_cfg(
        repo_cache,
        cli_overrides={
            "runtime": {"from_interim": True},
            "existing_category": {"enabled": True, "cell_index": 2},
        },
    )
    with pytest.raises(CacheError, match="cache_extraction_config_mismatch"):
        run_pipeline(cfg_cat, repo_root=repo_cache)


# ==============================================================================
# 3. Cache Hỏng / Giả mạo & Nguồn Thay đổi
# ==============================================================================


def test_corrupt_and_tampered_interim_cache_cases_rejected(
    tmp_path: Path,
) -> None:
    def _setup_fresh(name: str) -> tuple[Path, PreprocessingConfig, Path, Path]:
        repo = _create_isolated_repo(tmp_path, name)
        _populate_ten_record_repo(repo)
        run_pipeline(_load_cfg(repo), repo_root=repo)
        cfg_cache = _load_cfg(repo, cli_overrides={"runtime": {"from_interim": True}})
        interim_p = repo / "data" / "interim" / "records_interim.jsonl"
        meta_p = repo / "data" / "interim" / "records_interim.meta.json"
        return repo, cfg_cache, interim_p, meta_p

    # 1. Thiếu metadata
    repo, cfg, _, meta_p = _setup_fresh("c_missing_meta")
    meta_p.unlink()
    with pytest.raises(CacheError, match="cache_missing"):
        run_pipeline(cfg, repo_root=repo)

    # 2. Sai phiên bản interim_schema_version
    repo, cfg, _, meta_p = _setup_fresh("c_bad_ver")
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    meta["interim_schema_version"] = "1.0.0"
    meta_p.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(CacheError, match="invalid_cache_metadata"):
        run_pipeline(cfg, repo_root=repo)

    # 3. Mất trường original_effective_text trong JSONL (cập nhật lại checksum để ép validator trong kiểm tra)
    repo, cfg, interim_p, meta_p = _setup_fresh("c_missing_eff")
    lines = interim_p.read_text(encoding="utf-8").splitlines()
    obj0 = json.loads(lines[0])
    del obj0["original_effective_text"]
    lines[0] = json.dumps(obj0, ensure_ascii=False)
    interim_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(CacheError, match="invalid_cache_jsonl"):
        run_pipeline(cfg, repo_root=repo)

    # 4. SHA-256 trong meta chứa ký tự newline cuối
    repo, cfg, _, meta_p = _setup_fresh("c_sha_newline")
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    meta["source_manifest_sha256"] = meta["source_manifest_sha256"] + "\n"
    meta_p.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(CacheError, match="invalid_cache_metadata"):
        run_pipeline(cfg, repo_root=repo)

    # 5. JSON lỗi ở cuối file
    repo, cfg, interim_p, _ = _setup_fresh("c_corrupt_tail")
    interim_p.write_text(
        interim_p.read_text(encoding="utf-8") + "{corrupt_json\n", encoding="utf-8"
    )
    with pytest.raises(CacheError, match="invalid_cache_jsonl"):
        run_pipeline(cfg, repo_root=repo)

    # 6. Duplicate JSON key lồng nhau (có tính lại checksum)
    repo, cfg, interim_p, meta_p = _setup_fresh("c_dup_nested_key")
    lines = interim_p.read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].replace(
        '"collector_status":"ok"',
        '"collector_status":"ok","collector_status":"ok"',
        1,
    )
    interim_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(CacheError, match="invalid_cache_jsonl"):
        run_pipeline(cfg, repo_root=repo)

    # 7. NaN trong JSONL
    repo, cfg, interim_p, meta_p = _setup_fresh("c_nan")
    lines = interim_p.read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].replace('"line_number":1', '"line_number":NaN', 1)
    interim_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(CacheError, match="invalid_cache_jsonl"):
        run_pipeline(cfg, repo_root=repo)

    # 8. Đảo thứ tự dòng (tính lại checksum để kiểm tra đối chiếu định danh theo thứ tự)
    repo, cfg, interim_p, meta_p = _setup_fresh("c_swapped")
    lines = interim_p.read_text(encoding="utf-8").splitlines()
    lines[0], lines[1] = lines[1], lines[0]
    interim_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(CacheError, match="cache_record_identity_mismatch"):
        run_pipeline(cfg, repo_root=repo)

    # 9. Mất dòng cuối (tính lại checksum để kiểm tra lệch record_count so với manifest)
    repo, cfg, interim_p, meta_p = _setup_fresh("c_missing_line")
    lines = interim_p.read_text(encoding="utf-8").splitlines()
    interim_p.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(CacheError, match="cache_record_count_mismatch"):
        run_pipeline(cfg, repo_root=repo)

    # 10. Trùng record (tính lại checksum)
    repo, cfg, interim_p, meta_p = _setup_fresh("c_dup_record")
    lines = interim_p.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[0]
    interim_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(CacheError, match="duplicate_cache_record"):
        run_pipeline(cfg, repo_root=repo)

    # 11. Checksum sai
    repo, cfg, _, meta_p = _setup_fresh("c_bad_checksum")
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    meta["interim_jsonl_sha256"] = "0" * 64
    meta_p.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(CacheError, match="cache_checksum_mismatch"):
        run_pipeline(cfg, repo_root=repo)

    # 12. Metadata của lượt khác (khác source_verification_fingerprint)
    repo, cfg, _, meta_p = _setup_fresh("c_other_run_meta")
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    meta["source_verification_fingerprint"] = "f" * 64
    meta_p.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(CacheError, match="cache_source_fingerprint_mismatch"):
        run_pipeline(cfg, repo_root=repo)

    # 13. Cache chứa lỗi io_error tạm thời (tính lại checksum)
    repo, cfg, interim_p, meta_p = _setup_fresh("c_io_error")
    lines = interim_p.read_text(encoding="utf-8").splitlines()
    obj0 = json.loads(lines[0])
    obj0["original_outcome"] = "io_error"
    obj0["original_raw_text"] = None
    obj0["original_basic_text"] = None
    obj0["original_effective_text"] = None
    obj0["original_file"]["extraction_succeeded"] = False
    obj0["original_file"]["error_code"] = "read_error"
    lines[0] = json.dumps(obj0, ensure_ascii=False)
    interim_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(CacheError, match="cache_contains_transient_error"):
        run_pipeline(cfg, repo_root=repo)


def test_source_changes_detection_official_and_skip_sha256_limitation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _create_isolated_repo(tmp_path, "repo_src_change")
    raw_dir = repo / "vov_data_collector" / "data"
    key = f"{1:024d}"
    orig_bytes = _make_docx_bytes(
        "Bản tin ban đầu dài đủ năm mươi ký tự để kiểm tra toàn vẹn."
    )
    manifest_line = _make_manifest_line(
        key,
        files={
            "original": _write_asset(raw_dir, f"original/{key}.docx", orig_bytes),
        },
    )
    manifest_path = raw_dir / "manifest.jsonl"
    manifest_path.write_text(manifest_line + "\n", encoding="utf-8")

    # Chạy fresh tạo cache official
    run_pipeline(_load_cfg(repo), repo_root=repo)

    # 1. Đổi nội dung DOCX giữ nguyên kích thước byte (không đổi manifest) -> official phát hiện SHA mismatch
    same_len_bytes = orig_bytes[:-1] + (b"X" if orig_bytes[-1:] != b"X" else b"Y")
    assert len(same_len_bytes) == len(orig_bytes)
    (raw_dir / "original" / f"{key}.docx").write_bytes(same_len_bytes)

    with pytest.raises(CacheError, match="cache_source_fingerprint_mismatch"):
        run_pipeline(
            _load_cfg(repo, cli_overrides={"runtime": {"from_interim": True}}),
            repo_root=repo,
        )

    # Với --skip-sha256 (trial): tạo cache trial, rồi đổi DOCX cùng kích thước ->
    # giới hạn đã biết: skip-sha256 chỉ kiểm tra bytes nên không phát hiện thay đổi cùng kích thước!
    (raw_dir / "original" / f"{key}.docx").write_bytes(orig_bytes)
    run_pipeline(
        _load_cfg(repo, cli_overrides={"runtime": {"skip_sha256": True}}),
        repo_root=repo,
    )
    (raw_dir / "original" / f"{key}.docx").write_bytes(same_len_bytes)
    trial_skip_cache = run_pipeline(
        _load_cfg(
            repo,
            cli_overrides={"runtime": {"skip_sha256": True, "from_interim": True}},
        ),
        repo_root=repo,
    )
    assert trial_skip_cache.is_trial_run is True
    assert trial_skip_cache.is_official_eligible is False

    # Khôi phục bytes hợp lệ; đổi manifest thêm 1 khoảng trắng -> official phát hiện manifest hash đổi
    (raw_dir / "original" / f"{key}.docx").write_bytes(orig_bytes)
    manifest_path.write_text(manifest_line + " \n", encoding="utf-8")
    with pytest.raises(CacheError, match="cache_manifest_mismatch"):
        run_pipeline(
            _load_cfg(repo, cli_overrides={"runtime": {"from_interim": True}}),
            repo_root=repo,
        )

    # Manifest incomplete -> lỗi và không công bố
    manifest_path.write_text(manifest_line + "\n{bad_json\n", encoding="utf-8")
    with pytest.raises(PipelineError, match="manifest_incomplete"):
        run_pipeline(_load_cfg(repo), repo_root=repo)

    # Xóa file asset khi fresh -> giữ record + gắn file_not_found_original (không crash)
    manifest_path.write_text(manifest_line + "\n", encoding="utf-8")
    (raw_dir / "original" / f"{key}.docx").unlink()
    res_missing_asset = run_pipeline(_load_cfg(repo), repo_root=repo)
    assert res_missing_asset.total_records == 1
    assert (
        QualityFlag.FILE_NOT_FOUND_ORIGINAL
        in res_missing_asset.summary.quality_flag_counts
    )

    # Giả lập source_modified_after_verification (Step 3 requires_reverification=True) -> dừng trước công bố
    (raw_dir / "original" / f"{key}.docx").write_bytes(orig_bytes)
    processed_file = repo / "data" / "processed" / "records_v1.jsonl"
    sentinel_before = processed_file.read_bytes()
    orig_extract = docx_extractor.extract_manifest_docx_records

    def _force_reverify(manifest_res, cfg, **kwargs):
        out = orig_extract(manifest_res, cfg, **kwargs)
        out.diagnostics.source_modified_count = 1
        return out

    monkeypatch.setattr(pipeline, "extract_manifest_docx_records", _force_reverify)
    with pytest.raises(PipelineError, match="source_modified_after_verification"):
        run_pipeline(_load_cfg(repo), repo_root=repo)
    assert processed_file.read_bytes() == sentinel_before


# ==============================================================================
# 4. Phạm vi Trial / Official, Empty Batch N=0 & Bảo vệ Bàn giao
# ==============================================================================


def test_trial_official_isolation_and_empty_batch(tmp_repo: Path) -> None:
    _populate_ten_record_repo(tmp_repo)

    # 1. Chạy official tạo sentinel files
    official_res = run_pipeline(_load_cfg(tmp_repo), repo_root=tmp_repo)
    assert official_res.is_official_eligible is True
    off_interim = (tmp_repo / "data" / "interim" / "records_interim.jsonl").read_bytes()
    off_meta = (
        tmp_repo / "data" / "interim" / "records_interim.meta.json"
    ).read_bytes()
    off_proc = (tmp_repo / "data" / "processed" / "records_v1.jsonl").read_bytes()
    off_sum = (
        tmp_repo / "data" / "processed" / "preprocessing_summary.json"
    ).read_bytes()

    # 2. Các chế độ trial (limit nhỏ, limit > N, skip_sha256, limit+skip) -> đều tách vào trial/
    for overrides, exp_n in (
        ({"runtime": {"limit": 3}}, 3),
        ({"runtime": {"limit": 50}}, 10),
        ({"runtime": {"skip_sha256": True}}, 10),
        ({"runtime": {"limit": 4, "skip_sha256": True}}, 4),
    ):
        res = run_pipeline(
            _load_cfg(tmp_repo, cli_overrides=overrides), repo_root=tmp_repo
        )
        assert res.mode == "trial"
        assert res.is_trial_run is True
        assert res.is_official_eligible is False
        assert res.total_records == exp_n
        assert (
            tmp_repo / "data" / "processed" / "trial" / "records_v1.jsonl"
        ).is_file()
        assert (
            tmp_repo / "data" / "interim" / "records_interim.jsonl"
        ).read_bytes() == off_interim
        assert (
            tmp_repo / "data" / "interim" / "records_interim.meta.json"
        ).read_bytes() == off_meta
        assert (
            tmp_repo / "data" / "processed" / "records_v1.jsonl"
        ).read_bytes() == off_proc
        assert (
            tmp_repo / "data" / "processed" / "preprocessing_summary.json"
        ).read_bytes() == off_sum

    # 3. Dùng lại cache trial cùng tham số (limit=4, skip_sha256=True) thành công
    trial_cache_ok = run_pipeline(
        _load_cfg(
            tmp_repo,
            cli_overrides={
                "runtime": {"limit": 4, "skip_sha256": True, "from_interim": True}
            },
        ),
        repo_root=tmp_repo,
    )
    assert trial_cache_ok.source_mode == "from_interim"
    assert trial_cache_ok.is_trial_run is True
    assert trial_cache_ok.is_official_eligible is False

    # 4. Khác limit hoặc khác skip_sha256 bị từ chối cache
    with pytest.raises(CacheError, match="cache_scope_mismatch"):
        run_pipeline(
            _load_cfg(
                tmp_repo,
                cli_overrides={
                    "runtime": {"limit": 5, "skip_sha256": True, "from_interim": True}
                },
            ),
            repo_root=tmp_repo,
        )
    with pytest.raises(CacheError, match="cache_scope_mismatch"):
        run_pipeline(
            _load_cfg(
                tmp_repo,
                cli_overrides={"runtime": {"limit": 4, "from_interim": True}},
            ),
            repo_root=tmp_repo,
        )

    # 5. Không thể dùng cache official cho trial hoặc ngược lại nếu tráo meta/file giữa 2 thư mục
    trial_meta_path = (
        tmp_repo / "data" / "interim" / "trial" / "records_interim.meta.json"
    )
    trial_meta_path.write_bytes(off_meta)
    with pytest.raises(CacheError, match="cache_completion_status_mismatch"):
        run_pipeline(
            _load_cfg(
                tmp_repo,
                cli_overrides={
                    "runtime": {"limit": 4, "skip_sha256": True, "from_interim": True}
                },
            ),
            repo_root=tmp_repo,
        )

    # 6. Batch rỗng N=0 hợp lệ (cả fresh và --from-interim)
    empty_repo = _create_isolated_repo(tmp_repo, "empty_repo")
    (empty_repo / "vov_data_collector" / "data" / "manifest.jsonl").write_text(
        "", encoding="utf-8"
    )
    res_empty_fresh = run_pipeline(_load_cfg(empty_repo), repo_root=empty_repo)
    assert res_empty_fresh.total_records == 0
    assert res_empty_fresh.summary.deduplication.cluster_size_histogram == {}
    assert (empty_repo / "data" / "processed" / "records_v1.jsonl").read_bytes() == b""
    meta_empty = read_interim_cache_metadata(
        empty_repo / "data" / "interim" / "records_interim.meta.json"
    )
    assert meta_empty.record_count == 0
    res_empty_cache = run_pipeline(
        _load_cfg(empty_repo, cli_overrides={"runtime": {"from_interim": True}}),
        repo_root=empty_repo,
    )
    assert res_empty_cache.total_records == 0
    assert res_empty_cache.source_mode == "from_interim"


def test_handoff_tampering_rejected_before_publish(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _populate_ten_record_repo(tmp_repo)
    cfg = _load_cfg(tmp_repo)
    processed_path = tmp_repo / "data" / "processed" / "records_v1.jsonl"

    orig_assess = pipeline.assess_normalization_result
    orig_dedup = pipeline.deduplicate_quality_result

    # 1. Mất 1 record ở Step 5 (khiến Step 6 consistency check phát hiện)
    def _drop_record_step5(norm_res, c):
        res = orig_assess(norm_res, c)
        return res.model_copy(update={"records": res.records[:-1]})

    monkeypatch.setattr(pipeline, "assess_normalization_result", _drop_record_step5)
    with pytest.raises(PipelineError, match="deduplication_error"):
        run_pipeline(cfg, repo_root=tmp_repo)
    monkeypatch.undo()
    assert not processed_path.exists()

    # 2. Tráo thứ tự hai khóa ở Step 6 nhưng giữ N=10
    def _swap_keys_step6(qual_res, c):
        res = orig_dedup(qual_res, c)
        swapped = list(res.records)
        swapped[0], swapped[1] = swapped[1], swapped[0]
        return res.model_copy(update={"records": swapped})

    monkeypatch.setattr(pipeline, "deduplicate_quality_result", _swap_keys_step6)
    with pytest.raises(PipelineError, match="pipeline_handoff_identity_mismatch"):
        run_pipeline(cfg, repo_root=tmp_repo)
    monkeypatch.undo()
    assert not processed_path.exists()

    # 3. is_official_eligible=False trong official run -> từ chối công bố
    def _force_ineligible_step6(qual_res, c):
        res = orig_dedup(qual_res, c)
        return res.model_copy(update={"is_official_eligible": False})

    monkeypatch.setattr(pipeline, "deduplicate_quality_result", _force_ineligible_step6)
    with pytest.raises(PipelineError, match="official_eligibility_rejected"):
        run_pipeline(cfg, repo_root=tmp_repo)
    monkeypatch.undo()
    assert not processed_path.exists()

    # 4. requires_reverification=True trong Step 6 -> từ chối công bố
    def _force_reverify_step6(qual_res, c):
        res = orig_dedup(qual_res, c)
        return res.model_copy(update={"requires_reverification": True})

    monkeypatch.setattr(pipeline, "deduplicate_quality_result", _force_reverify_step6)
    with pytest.raises(PipelineError, match="requires_reverification"):
        run_pipeline(cfg, repo_root=tmp_repo)
    monkeypatch.undo()
    assert not processed_path.exists()

    # 5. Lỗi ở cuối iterator Step 2 -> dừng trước công bố
    def _failing_load(*args: Any, **kwargs: Any) -> Any:
        raise ExportError(
            "simulated_iterator_failure", "Simulated iterator tail error."
        )

    monkeypatch.setattr(pipeline, "load_and_verify_manifest", _failing_load)
    with pytest.raises(ExportError, match="simulated_iterator_failure"):
        run_pipeline(cfg, repo_root=tmp_repo)
    monkeypatch.undo()
    assert not processed_path.exists()


def test_p0_run_pipeline_protects_sentinel_symlink_dangling_trial_and_dir_targets(
    tmp_path: Path,
    make_file_link,
) -> None:
    """P0: `run_pipeline` bảo vệ file sentinel khỏi symlink, dangling symlink, trial->official và thư mục trùng tên."""
    # 1. File đích records_v1.jsonl là symlink trỏ tới sentinel ngoài data/processed (manifest rỗng hợp lệ)
    repo_sym = _create_isolated_repo(tmp_path, "repo_sym")
    (repo_sym / "vov_data_collector" / "data" / "manifest.jsonl").write_text(
        "", encoding="utf-8"
    )
    sentinel_file = repo_sym / "outside_sentinel.jsonl"
    sentinel_file.write_bytes(b"SENTINEL_UNTOUCHED\n")
    proc_target = repo_sym / "data" / "processed" / "records_v1.jsonl"
    make_file_link(proc_target, sentinel_file)
    with pytest.raises(ExportError, match="unsafe_output_path"):
        run_pipeline(_load_cfg(repo_sym), repo_root=repo_sym)
    assert sentinel_file.read_bytes() == b"SENTINEL_UNTOUCHED\n"

    # 2. Đích là thư mục thực chứa file con -> từ chối sạch, không đổi tên thư mục thành .bak hay gây IsADirectoryError
    repo_dir = _create_isolated_repo(tmp_path, "repo_dir")
    (repo_dir / "vov_data_collector" / "data" / "manifest.jsonl").write_text(
        "", encoding="utf-8"
    )
    dir_target = repo_dir / "data" / "processed" / "records_v1.jsonl"
    dir_target.mkdir(parents=True)
    child = dir_target / "inner_keep.txt"
    child.write_text("KEEP_DIR_CHILD", encoding="utf-8")
    with pytest.raises(ExportError, match="unsafe_output_path"):
        run_pipeline(_load_cfg(repo_dir), repo_root=repo_dir)
    assert dir_target.is_dir()
    assert child.read_text(encoding="utf-8") == "KEEP_DIR_CHILD"
    assert list((repo_dir / "data" / "processed").glob("*.bak")) == []

    # 3. Đích trial là symlink trỏ vào file official -> từ chối, file official nguyên vẹn
    repo_trial_link = _create_isolated_repo(tmp_path, "repo_trial_link")
    _populate_ten_record_repo(repo_trial_link)
    run_pipeline(_load_cfg(repo_trial_link), repo_root=repo_trial_link)
    off_proc = repo_trial_link / "data" / "processed" / "records_v1.jsonl"
    off_bytes = off_proc.read_bytes()
    trial_proc_dir = repo_trial_link / "data" / "processed" / "trial"
    trial_proc_dir.mkdir(parents=True, exist_ok=True)
    cfg_trial = _load_cfg(repo_trial_link, cli_overrides={"runtime": {"limit": 2}})
    make_file_link(trial_proc_dir / "records_v1.jsonl", off_proc)
    with pytest.raises(ExportError, match="unsafe_output_path"):
        run_pipeline(cfg_trial, repo_root=repo_trial_link)
    with pytest.raises(ValidationError):
        _load_cfg(repo_trial_link, cli_overrides={"runtime": {"limit": 2}})
    assert off_proc.read_bytes() == off_bytes


def test_p1_from_interim_concurrency_lock_and_external_cache_mutation(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1: Khóa nhất quán một phiên bản cache trong --from-interim, chặn fresh chen ngang và phát hiện sửa ngoài."""
    _populate_ten_record_repo(tmp_repo)
    run_pipeline(_load_cfg(tmp_repo), repo_root=tmp_repo)

    # 1. Tạm dừng lượt cache A giữa lúc chạy -> lượt fresh B trên cùng repo bị chặn ở output_lock_conflict,
    #    trong khi lượt trial C không xung đột với khóa official.
    entered = threading.Event()
    release = threading.Event()
    orig_norm = pipeline.normalize_extraction_result

    def _paused_normalize(step3_res, cfg):
        if cfg.runtime.from_interim:
            entered.set()
            assert release.wait(timeout=15.0)
        return orig_norm(step3_res, cfg)

    monkeypatch.setattr(pipeline, "normalize_extraction_result", _paused_normalize)
    errors_b: list[PreprocessingError] = []
    trial_results: list[PipelineRunResult] = []

    def _run_concurrent_b() -> None:
        assert entered.wait(timeout=15.0)
        try:
            run_pipeline(
                _load_cfg(
                    tmp_repo, cli_overrides={"quality": {"min_char_length": 200}}
                ),
                repo_root=tmp_repo,
            )
        except PreprocessingError as exc:
            errors_b.append(exc)
        try:
            trial_res = run_pipeline(
                _load_cfg(tmp_repo, cli_overrides={"runtime": {"limit": 3}}),
                repo_root=tmp_repo,
            )
            trial_results.append(trial_res)
        finally:
            release.set()

    thread_b = threading.Thread(target=_run_concurrent_b, daemon=True)
    thread_b.start()
    res_a = run_pipeline(
        _load_cfg(tmp_repo, cli_overrides={"runtime": {"from_interim": True}}),
        repo_root=tmp_repo,
    )
    thread_b.join(timeout=15.0)
    monkeypatch.undo()

    assert res_a.is_official_eligible is True
    assert len(errors_b) == 1
    assert isinstance(errors_b[0], ExportError)
    assert "output_lock_conflict" in str(errors_b[0])
    assert len(trial_results) == 1 and trial_results[0].is_trial_run is True
    verified = verify_published_outputs(
        tmp_repo / "data" / "processed" / "preprocessing_summary.json",
        interim_dir=tmp_repo / "data" / "interim",
        config=_load_cfg(tmp_repo, cli_overrides={"runtime": {"from_interim": True}}),
        repo_root=tmp_repo,
    )
    assert verified.total_records == 10

    # 2. Tác nhân ngoài (bỏ qua khóa) thay meta bằng {} sau khi đọc cache -> dừng trước publish và giữ bộ output cũ
    proc_before = (tmp_repo / "data" / "processed" / "records_v1.jsonl").read_bytes()
    sum_before = (
        tmp_repo / "data" / "processed" / "preprocessing_summary.json"
    ).read_bytes()
    meta_path = tmp_repo / "data" / "interim" / "records_interim.meta.json"

    def _tamper_meta_mid_run(step3_res, cfg):
        res = orig_norm(step3_res, cfg)
        meta_path.write_text("{}\n", encoding="utf-8")
        return res

    monkeypatch.setattr(pipeline, "normalize_extraction_result", _tamper_meta_mid_run)
    with pytest.raises(CacheError, match="cache_changed_during_run"):
        run_pipeline(
            _load_cfg(tmp_repo, cli_overrides={"runtime": {"from_interim": True}}),
            repo_root=tmp_repo,
        )
    monkeypatch.undo()
    assert (
        tmp_repo / "data" / "processed" / "records_v1.jsonl"
    ).read_bytes() == proc_before
    assert (
        tmp_repo / "data" / "processed" / "preprocessing_summary.json"
    ).read_bytes() == sum_before
    # Chạy lại fresh sau lỗi thành công
    assert (
        run_pipeline(_load_cfg(tmp_repo), repo_root=tmp_repo).is_official_eligible
        is True
    )


def test_p1_cache_version_file_state_eligibility_and_handoff_tampering_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1: Kiểm tra phiên bản dòng/meta, trạng thái kiểm định Bước 2 trong cache và bàn giao Bước 3-7."""

    # 1. Cache tampering scenarios (có tính lại bytes/sha256 meta để ép kiểm tra quy tắc bên trong)
    def _fresh_repo(name: str) -> tuple[Path, PreprocessingConfig, Path, Path, bytes]:
        repo = _create_isolated_repo(tmp_path, name)
        _populate_ten_record_repo(repo)
        run_pipeline(_load_cfg(repo), repo_root=repo)
        sentinel = (repo / "data" / "processed" / "records_v1.jsonl").read_bytes()
        cfg_cache = _load_cfg(repo, cli_overrides={"runtime": {"from_interim": True}})
        return (
            repo,
            cfg_cache,
            repo / "data" / "interim" / "records_interim.jsonl",
            repo / "data" / "interim" / "records_interim.meta.json",
            sentinel,
        )

    # 1a. Đổi pipeline_version chỉ trong 1 dòng JSONL -> từ chối
    repo, cfg, interim_p, meta_p, sentinel = _fresh_repo("c_row_pv")
    lines = interim_p.read_text(encoding="utf-8").splitlines()
    obj0 = json.loads(lines[0])
    obj0["pipeline_version"] = "9.9.9"
    lines[0] = json.dumps(obj0, ensure_ascii=False)
    interim_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(CacheError, match="invalid_cache_jsonl|cache_version_mismatch"):
        run_pipeline(cfg, repo_root=repo)
    assert (repo / "data" / "processed" / "records_v1.jsonl").read_bytes() == sentinel

    # 1b. Đổi pipeline_version ở cả meta và mọi dòng -> từ chối
    repo, cfg, interim_p, meta_p, sentinel = _fresh_repo("c_meta_pv")
    lines = [
        json.dumps(
            {**json.loads(line), "pipeline_version": "9.9.9"}, ensure_ascii=False
        )
        for line in interim_p.read_text(encoding="utf-8").splitlines()
    ]
    interim_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    meta_obj = json.loads(meta_p.read_text(encoding="utf-8"))
    meta_obj["pipeline_version"] = "9.9.9"
    meta_p.write_text(json.dumps(meta_obj, indent=2) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(
        CacheError, match="invalid_cache_metadata|cache_version_mismatch"
    ):
        run_pipeline(cfg, repo_root=repo)
    assert (repo / "data" / "processed" / "records_v1.jsonl").read_bytes() == sentinel

    # 1c. DOCX đang qua kiểm định Bước 2 -> sửa cache sha256_checked=False, integrity_passed=False -> từ chối
    repo, cfg, interim_p, meta_p, sentinel = _fresh_repo("c_sha_false")
    lines = interim_p.read_text(encoding="utf-8").splitlines()
    obj0 = json.loads(lines[0])
    obj0["original_file"]["sha256_checked"] = False
    obj0["original_file"]["integrity_passed"] = False
    lines[0] = json.dumps(obj0, ensure_ascii=False)
    interim_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(CacheError, match="cache_source_state_mismatch"):
        run_pipeline(cfg, repo_root=repo)
    assert (repo / "data" / "processed" / "records_v1.jsonl").read_bytes() == sentinel

    # 1d. DOCX đủ điều kiện Bước 2 -> sửa cache outcome=skipped, reason=missing_in_manifest -> từ chối
    repo, cfg, interim_p, meta_p, sentinel = _fresh_repo("c_fake_skipped")
    lines = interim_p.read_text(encoding="utf-8").splitlines()
    obj0 = json.loads(lines[0])
    obj0["original_outcome"] = "skipped"
    obj0["original_skip_reason"] = "missing_in_manifest"
    obj0["original_raw_text"] = None
    obj0["original_basic_text"] = None
    obj0["original_effective_text"] = None
    obj0["original_file"]["extraction_succeeded"] = None
    lines[0] = json.dumps(obj0, ensure_ascii=False)
    interim_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _recompute_meta_for_jsonl(interim_p, meta_p)
    with pytest.raises(
        CacheError, match="cache_eligibility_mismatch|cache_skip_state_mismatch"
    ):
        run_pipeline(cfg, repo_root=repo)
    assert (repo / "data" / "processed" / "records_v1.jsonl").read_bytes() == sentinel

    # 2. End-to-end handoff tampering scenarios (có sẵn bộ official sentinel trên đĩa)
    repo_h = _create_isolated_repo(tmp_path, "repo_handoff")
    _populate_ten_record_repo(repo_h)
    cfg_h = _load_cfg(repo_h)
    run_pipeline(cfg_h, repo_root=repo_h)
    proc_h = repo_h / "data" / "processed" / "records_v1.jsonl"
    sentinel_h = proc_h.read_bytes()

    orig_norm = pipeline.normalize_extraction_result
    orig_dedup = pipeline.deduplicate_quality_result
    orig_to_proc = pipeline.to_processed_record

    # 2a. Bước 4 diagnostics.total_records = 9 cho 10 record
    def _bad_step4_diag(step3_res, c):
        res = orig_norm(step3_res, c)
        bad_diag = res.diagnostics.model_copy(update={"total_records": 9})
        return res.model_copy(update={"diagnostics": bad_diag})

    monkeypatch.setattr(pipeline, "normalize_extraction_result", _bad_step4_diag)
    with pytest.raises(PipelineError, match="diagnostics_count_mismatch"):
        run_pipeline(cfg_h, repo_root=repo_h)
    monkeypatch.undo()
    assert proc_h.read_bytes() == sentinel_h

    # 2b. Bước 6 manifest_completion_status="incomplete" -> từ chối trước publish
    def _bad_step6_completion(qual_res, c):
        res = orig_dedup(qual_res, c)
        return res.model_copy(update={"manifest_completion_status": "incomplete"})

    monkeypatch.setattr(pipeline, "deduplicate_quality_result", _bad_step6_completion)
    with pytest.raises(PipelineError, match="completion_status_mismatch"):
        run_pipeline(cfg_h, repo_root=repo_h)
    monkeypatch.undo()
    assert proc_h.read_bytes() == sentinel_h

    # 2c. Bước 6 histogram = {"10": 5} cho 10 record -> từ chối trước publish
    def _bad_step6_hist(qual_res, c):
        res = orig_dedup(qual_res, c)
        bad_summary = res.summary.model_copy(
            update={"cluster_size_histogram": {"10": 5}}
        )
        return res.model_copy(update={"summary": bad_summary})

    monkeypatch.setattr(pipeline, "deduplicate_quality_result", _bad_step6_hist)
    with pytest.raises(PipelineError, match="dedup_histogram_mismatch"):
        run_pipeline(cfg_h, repo_root=repo_h)
    monkeypatch.undo()
    assert proc_h.read_bytes() == sentinel_h

    # 2d. Adapter to_processed_record thay cặp (local_key, record_id) bằng cặp khác hợp lệ cú pháp -> từ chối trước publish
    def _swap_adapter_key(rec):
        proc = orig_to_proc(rec)
        fake_key = "9" * 24
        return proc.model_copy(
            update={"local_key": fake_key, "record_id": make_record_id(fake_key)}
        )

    monkeypatch.setattr(pipeline, "to_processed_record", _swap_adapter_key)
    with pytest.raises(PipelineError, match="pipeline_handoff_identity_mismatch"):
        run_pipeline(cfg_h, repo_root=repo_h)
    monkeypatch.undo()
    assert proc_h.read_bytes() == sentinel_h


def test_p1_verify_failure_after_publish_triggers_rollback(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1: Khi xác minh bộ đã công bố thất bại sau commit tạm, publisher phải khôi phục toàn bộ file cũ."""
    _populate_ten_record_repo(tmp_repo)
    cfg_base = _load_cfg(tmp_repo)
    run_pipeline(cfg_base, repo_root=tmp_repo)

    old_proc = (tmp_repo / "data" / "processed" / "records_v1.jsonl").read_bytes()
    old_sum = (
        tmp_repo / "data" / "processed" / "preprocessing_summary.json"
    ).read_bytes()
    old_interim = (tmp_repo / "data" / "interim" / "records_interim.jsonl").read_bytes()
    old_meta = (
        tmp_repo / "data" / "interim" / "records_interim.meta.json"
    ).read_bytes()

    cfg_new = _load_cfg(tmp_repo, cli_overrides={"quality": {"min_char_length": 200}})
    monkeypatch.setattr(
        pipeline,
        "verify_published_outputs",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            ExportError("post_publish_verify_boom", "Simulated post-publish failure.")
        ),
    )
    with pytest.raises(ExportError, match="post_publish_verify_boom"):
        run_pipeline(cfg_new, repo_root=tmp_repo)
    monkeypatch.undo()

    assert (
        tmp_repo / "data" / "processed" / "records_v1.jsonl"
    ).read_bytes() == old_proc
    assert (
        tmp_repo / "data" / "processed" / "preprocessing_summary.json"
    ).read_bytes() == old_sum
    assert (
        tmp_repo / "data" / "interim" / "records_interim.jsonl"
    ).read_bytes() == old_interim
    assert (
        tmp_repo / "data" / "interim" / "records_interim.meta.json"
    ).read_bytes() == old_meta


def test_p2_pipeline_parquet_optional_both_and_parquet_only_fresh_vs_cache(
    tmp_path: Path,
) -> None:
    """P2: Kiểm thử tích hợp fresh & cache cho cả hai định dạng và Parquet-only khi cài PyArrow."""
    pa_pq = pytest.importorskip("pyarrow.parquet")

    # 1. Both JSONL + Parquet (fresh -> --from-interim)
    repo_both = _create_isolated_repo(tmp_path, "repo_both_pq")
    _populate_ten_record_repo(repo_both)
    cfg_both_fresh = _load_cfg(
        repo_both,
        cli_overrides={"output": {"export_jsonl": True, "export_parquet": True}},
    )
    run_pipeline(cfg_both_fresh, repo_root=repo_both)
    jsonl_rows = [
        json.loads(line)
        for line in (repo_both / "data" / "processed" / "records_v1.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    pq_rows_fresh = pa_pq.read_table(
        repo_both / "data" / "processed" / "records_v1.parquet"
    ).to_pylist()
    assert pq_rows_fresh == jsonl_rows

    cfg_both_cache = _load_cfg(
        repo_both,
        cli_overrides={
            "output": {"export_jsonl": True, "export_parquet": True},
            "runtime": {"from_interim": True},
        },
    )
    run_pipeline(cfg_both_cache, repo_root=repo_both)
    pq_rows_cache = pa_pq.read_table(
        repo_both / "data" / "processed" / "records_v1.parquet"
    ).to_pylist()
    assert pq_rows_cache == jsonl_rows

    # 2. Parquet-only (export_jsonl=False, export_parquet=True)
    repo_only = _create_isolated_repo(tmp_path, "repo_only_pq")
    _populate_ten_record_repo(repo_only)
    cfg_pq_only = _load_cfg(
        repo_only,
        cli_overrides={"output": {"export_jsonl": False, "export_parquet": True}},
    )
    run_pipeline(cfg_pq_only, repo_root=repo_only)
    assert not (repo_only / "data" / "processed" / "records_v1.jsonl").exists()
    assert (repo_only / "data" / "interim" / "records_interim.jsonl").is_file()
    assert (
        pa_pq.read_table(
            repo_only / "data" / "processed" / "records_v1.parquet"
        ).to_pylist()
        == jsonl_rows
    )
    verified_only = verify_published_outputs(
        repo_only / "data" / "processed" / "preprocessing_summary.json",
        interim_dir=repo_only / "data" / "interim",
        config=cfg_pq_only,
        repo_root=repo_only,
    )
    assert verified_only.total_records == 10


def test_p1_run_pipeline_rollback_when_replace_and_pending_backup_unlink_both_fail(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1: Khi os.replace lỗi và dọn pending backup .bak của records_v1 cũng lỗi, pipeline vẫn khôi phục trọn bộ cũ."""
    _populate_ten_record_repo(tmp_repo)
    cfg_base = _load_cfg(tmp_repo)
    run_pipeline(cfg_base, repo_root=tmp_repo)

    interim_p = tmp_repo / "data" / "interim" / "records_interim.jsonl"
    meta_p = tmp_repo / "data" / "interim" / "records_interim.meta.json"
    proc_p = tmp_repo / "data" / "processed" / "records_v1.jsonl"
    sum_p = tmp_repo / "data" / "processed" / "preprocessing_summary.json"

    old_interim = interim_p.read_bytes()
    old_meta = meta_p.read_bytes()
    old_proc = proc_p.read_bytes()
    old_sum = sum_p.read_bytes()

    cfg_new = _load_cfg(tmp_repo, cli_overrides={"quality": {"min_char_length": 200}})
    real_replace = os.replace
    real_unlink = Path.unlink

    def _fail_proc_replace(src: Any, dst: Any) -> None:
        if Path(dst) == proc_p and str(src).endswith(".tmp"):
            raise PermissionError(f"Permission denied replacing {dst}")
        real_replace(src, dst)

    def _fail_pending_bak_unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.name.startswith(".records_v1.") and self.name.endswith(".bak"):
            raise PermissionError(f"Permission denied unlinking {self}")
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(os, "replace", _fail_proc_replace)
    monkeypatch.setattr(Path, "unlink", _fail_pending_bak_unlink)
    with pytest.raises(ExportError, match="publish_failed") as exc_info:
        run_pipeline(cfg_new, repo_root=tmp_repo)
    monkeypatch.undo()

    tb_str = "".join(
        traceback.format_exception(
            type(exc_info.value), exc_info.value, exc_info.value.__traceback__
        )
    )
    assert "PermissionError" not in str(exc_info.value)
    assert str(tmp_repo) not in str(exc_info.value)
    assert "Permission denied" not in tb_str

    # Toàn bộ 4 tệp cũ giữ nguyên từng byte, không còn lock
    assert interim_p.read_bytes() == old_interim
    assert meta_p.read_bytes() == old_meta
    assert proc_p.read_bytes() == old_proc
    assert sum_p.read_bytes() == old_sum
    assert not (tmp_repo / "data" / "interim" / ".preprocessing.lock").exists()
    assert not (tmp_repo / "data" / "processed" / ".preprocessing.lock").exists()
    assert (
        verify_published_outputs(
            sum_p, config=cfg_base, repo_root=tmp_repo
        ).total_records
        == 10
    )


def test_altchunk_pipeline_cache_1_0_0_rejected_and_1_1_0_full_integration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm thử cache 1.0.0 bị từ chối và luồng đầy đủ Bước 2–7 cho DOCX w:altChunk (1.1.0)."""
    repo = _create_isolated_repo(tmp_path, "altchunk_pipe")
    raw_dir = repo / "vov_data_collector" / "data"

    orig_html = (
        "<!DOCTYPE html><html><head><title>TITLE_SENTINEL_HIDE</title></head><body>"
        "<p><span>Bản tin </span><span>thời sự phát thanh</span> tiếng Việt có dấu, "
        "dài hơn ngưỡng năm mươi ký tự.</p>"
        "<table><tr><td>Mục</td><td>Giá trị</td></tr></table>"
        "</body></html>"
    )
    edited_html = (
        "<!DOCTYPE html><html><body>"
        "<p><span>Bản tin </span><span>thời sự phát thanh</span> tiếng Việt đã biên tập, "
        "đủ dài và chuẩn hóa.</p>"
        "<table><tr><td>Mục</td><td>Giá trị</td></tr></table>"
        "</body></html>"
    )
    orig_bytes = _build_altchunk_docx_bytes(
        chunks=[
            {"part_name": "word/afchunk.mht", "payload": _make_mhtml_bytes(orig_html)}
        ]
    )
    edited_bytes = _build_altchunk_docx_bytes(
        chunks=[
            {"part_name": "word/afchunk.mht", "payload": _make_mhtml_bytes(edited_html)}
        ]
    )

    line = _make_manifest_line(
        "f10000000000000000000001",
        title="Bản tin altChunk tổng hợp",
        files={
            "original": _write_asset(raw_dir, "original/r1.docx", orig_bytes),
            "edited": _write_asset(raw_dir, "edited/r1.docx", edited_bytes),
            "audio": _write_asset(raw_dir, "audio/r1.mp3", b"FAKE_MP3_ALT"),
        },
    )
    (raw_dir / "manifest.jsonl").write_text(line + "\n", encoding="utf-8")

    # 1. Chạy fresh với cache 1.1.0
    cfg_fresh = _load_cfg(repo)
    res_fresh = run_pipeline(cfg_fresh, repo_root=repo)
    assert res_fresh.mode == "official"
    assert res_fresh.source_mode == "fresh"
    assert res_fresh.is_official_eligible is True
    assert res_fresh.total_records == 1

    meta_path = repo / "data" / "interim" / "records_interim.meta.json"
    proc_path = repo / "data" / "processed" / "records_v1.jsonl"
    sum_path = repo / "data" / "processed" / "preprocessing_summary.json"
    meta_obj = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta_obj["extraction_logic_version"] == "1.1.0"

    fresh_proc_bytes = proc_path.read_bytes()
    row = ProcessedRecord.model_validate_json(fresh_proc_bytes.decode("utf-8").strip())
    assert row.original_text == (
        "Bản tin thời sự phát thanh tiếng Việt có dấu, dài hơn ngưỡng năm mươi ký tự.\n"
        "Mục | Giá trị"
    )
    assert row.edited_text == (
        "Bản tin thời sự phát thanh tiếng Việt đã biên tập, đủ dài và chuẩn hóa.\n"
        "Mục | Giá trị"
    )
    assert row.has_paired_transcripts is True
    assert row.pair_char_similarity is not None
    assert row.pair_cer_proxy is not None
    assert row.pair_wer_proxy is not None
    assert row.pair_length_ratio is not None
    assert QualityFlag.EMPTY_ORIGINAL not in row.quality_flags
    assert QualityFlag.EMPTY_EDITED not in row.quality_flags
    assert "TITLE_SENTINEL_HIDE" not in fresh_proc_bytes.decode("utf-8")

    # 2. --from-interim dùng cache 1.1.0 khớp từng byte và không gọi extract_manifest_docx_records
    cfg_cache = _load_cfg(repo, cli_overrides={"runtime": {"from_interim": True}})
    monkeypatch.setattr(
        pipeline,
        "extract_manifest_docx_records",
        lambda *a, **kw: pytest.fail("Should not re-parse DOCX on --from-interim"),
    )
    res_cache = run_pipeline(cfg_cache, repo_root=repo)
    assert res_cache.mode == "official"
    assert res_cache.source_mode == "from_interim"
    assert proc_path.read_bytes() == fresh_proc_bytes
    monkeypatch.undo()

    # 3. Hạ metadata xuống cache cũ 1.0.0 -> bị từ chối và không làm hỏng bộ output đang có
    old_sum_bytes = sum_path.read_bytes()
    meta_old = dict(meta_obj)
    meta_old["extraction_logic_version"] = "1.0.0"
    meta_path.write_text(json.dumps(meta_old), encoding="utf-8")
    with pytest.raises(CacheError):
        run_pipeline(cfg_cache, repo_root=repo)
    assert proc_path.read_bytes() == fresh_proc_bytes
    assert sum_path.read_bytes() == old_sum_bytes
