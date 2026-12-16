"""Kiểm thử đơn vị cho `vov_data_preprocessing.io_manifest` (Giai đoạn 02 — Bước 2).

Toàn bộ kiểm thử chỉ chạy trên dữ liệu giả lập trong `tmp_path`, tuyệt đối không đọc
`vov_data_collector/data/`, `state.sqlite3`, `selectors.json` hay tệp local thật.
"""

from __future__ import annotations

import hashlib
import json
import logging
import traceback
from pathlib import Path
from typing import Any

import pytest

from vov_data_preprocessing import io_manifest
from vov_data_preprocessing.config import (
    ExistingCategoryConfig,
    PreprocessingConfig,
    load_config,
)
from vov_data_preprocessing.io_manifest import (
    ManifestIntegrityError,
    ManifestSourceError,
    compute_file_sha256,
    compute_manifest_sha256,
    extract_existing_category,
    extract_existing_category_with_reason,
    iter_verified_manifest_records,
    load_and_verify_manifest,
    load_manifest_records,
    verify_manifest_file,
)
from vov_data_preprocessing.schemas import (
    FileKind,
    ManifestFileEntry,
    QualityFlag,
)

ALL_KINDS: tuple[FileKind, ...] = ("original", "edited", "audio")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_raw_asset(raw_dir: Path, rel_path: str, payload: bytes) -> dict[str, Any]:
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
        "visible_cells": visible_cells
        if visible_cells is not None
        else ["1", f"{title}\nThời sự", "Biên tập viên", "2026-01-15", "HOÀN THÀNH"],
        "files": files if files is not None else {},
    }
    return json.dumps(payload, ensure_ascii=False)


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    snapshot: dict[str, bytes] = {}
    for item in sorted(root.rglob("*")):
        rel = item.relative_to(root).as_posix()
        if item.is_dir():
            snapshot[f"{rel}/"] = b"<DIR>"
        elif item.is_file():
            snapshot[rel] = item.read_bytes()
    return snapshot


def _load_tmp_config(
    tmp_repo: Path,
    *,
    cli_overrides: dict[str, Any] | None = None,
) -> PreprocessingConfig:
    return load_config(
        tmp_repo / "configs" / "preprocessing.example.yaml",
        cli_overrides=cli_overrides,
        repo_root=tmp_repo,
    )


def test_valid_vietnamese_records_multichunk_zero_bytes_and_prefix_keys(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """1. Dòng hợp lệ tiếng Việt, đủ 3 tệp (kể cả audio .m4a), đọc nhiều khối, 0 byte và khóa chung tiền tố."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key_a = "0123456789ab000000000001"
    key_b = "0123456789ab000000000002"

    # Tạo tệp đủ lớn so với chunk_size=16 để kiểm chứng đọc theo nhiều khối
    orig_bytes_a = b"DOCX_SYNTH_ORIG_" * 10
    edit_bytes_a = b"DOCX_SYNTH_EDIT_" * 12
    audio_bytes_a = b"M4A_SYNTH_AUDIO_" * 20

    files_a = {
        "original": _write_raw_asset(raw_dir, f"original/{key_a}.docx", orig_bytes_a),
        "edited": _write_raw_asset(raw_dir, f"edited/{key_a}.docx", edit_bytes_a),
        "audio": _write_raw_asset(raw_dir, f"audio/{key_a}.m4a", audio_bytes_a),
    }
    # Tệp 0 byte có SHA-256 khớp để bảo đảm không dùng truthiness cho bytes=0
    files_b = {
        "original": _write_raw_asset(raw_dir, f"original/{key_b}.docx", b""),
        "edited": _write_raw_asset(raw_dir, f"edited/{key_b}.docx", b"e"),
        "audio": _write_raw_asset(raw_dir, f"audio/{key_b}.mp3", b"a"),
    }

    manifest_path = raw_dir / "manifest.jsonl"
    manifest_text = (
        "\n".join(
            [
                _make_manifest_line(
                    key_a,
                    title="Bản tin nông nghiệp Đồng bằng sông Cửu Long",
                    files=files_a,
                ),
                _make_manifest_line(
                    key_b,
                    title="Bản tin giao thông đô thị Hà Nội",
                    files=files_b,
                ),
            ]
        )
        + "\n"
    )
    manifest_bytes = manifest_text.encode("utf-8")
    manifest_path.write_bytes(manifest_bytes)

    # Kiểm chứng đọc nhiều khối trực tiếp trên compute_file_sha256 và trong load_and_verify_manifest
    assert compute_file_sha256(
        raw_dir / f"audio/{key_a}.m4a", chunk_size=16
    ) == _sha256_bytes(audio_bytes_a)
    with pytest.raises(ValueError, match="chunk_size"):
        compute_file_sha256(raw_dir / f"audio/{key_a}.m4a", chunk_size=0)
    with pytest.raises(ValueError, match="chunk_size"):
        compute_file_sha256(raw_dir / f"audio/{key_a}.m4a", chunk_size=True)  # type: ignore[arg-type]

    read_sizes: list[int] = []
    orig_open = Path.open

    def _spied_open(self: Path, *args: Any, **kwargs: Any):
        handle = orig_open(self, *args, **kwargs)
        if self == (raw_dir / f"audio/{key_a}.m4a").resolve():
            orig_read = handle.read

            def _tracked_read(size: int = -1) -> bytes:
                read_sizes.append(size)
                return orig_read(size)

            handle.read = _tracked_read  # type: ignore[method-assign]
        return handle

    monkeypatch.setattr(io_manifest, "DEFAULT_HASH_CHUNK_SIZE", 16)
    monkeypatch.setattr(Path, "open", _spied_open)

    cfg = _load_tmp_config(tmp_repo)
    result = load_and_verify_manifest(cfg, repo_root=tmp_repo)

    assert result.is_complete is True
    assert result.status == "ok"
    assert result.is_trial_run is False
    assert result.skip_sha256_used is False
    assert result.source_manifest_sha256 == _sha256_bytes(manifest_bytes)
    assert len(result.records) == 2
    assert len(read_sizes) > 1
    assert all(size == 16 for size in read_sizes)

    rec_a, rec_b = result.records
    assert rec_a.line_number == 1
    assert rec_a.record_id == f"rec_{key_a}"
    assert rec_a.title_raw == "Bản tin nông nghiệp Đồng bằng sông Cửu Long"
    assert rec_a.quality_flags == []
    assert rec_a.audio_file.relative_path == f"audio/{key_a}.m4a"
    for state in (rec_a.original_file, rec_a.edited_file, rec_a.audio_file):
        assert state.collector_status == "ok"
        assert state.file_exists is True
        assert state.sha256_checked is True
        assert state.integrity_passed is True
        assert state.extraction_succeeded is None
        assert state.error_code is None

    assert rec_b.line_number == 2
    assert rec_b.record_id == f"rec_{key_b}"
    assert rec_a.record_id != rec_b.record_id
    assert rec_b.original_file.manifest_bytes == 0
    assert rec_b.original_file.actual_bytes == 0
    assert rec_b.original_file.file_exists is True
    assert rec_b.original_file.sha256_checked is True
    assert rec_b.original_file.integrity_passed is True


def test_manifest_missing_directory_and_line_level_errors_continue_and_fail(
    tmp_repo: Path,
) -> None:
    """2. Manifest mất/là thư mục, JSON hỏng, UTF-8 lỗi, sai schema, khóa trống/trùng và dòng trắng."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    cfg = _load_tmp_config(tmp_repo)

    # Manifest chưa tồn tại -> ManifestSourceError
    with pytest.raises(ManifestSourceError) as missing_exc:
        load_and_verify_manifest(cfg, repo_root=tmp_repo)
    assert missing_exc.value.error_code == "manifest_not_found"

    # Manifest là thư mục -> manifest_not_regular_file
    manifest_dir = raw_dir / "manifest.jsonl"
    manifest_dir.mkdir()
    with pytest.raises(ManifestSourceError) as dir_exc:
        load_and_verify_manifest(cfg, repo_root=tmp_repo)
    assert dir_exc.value.error_code == "manifest_not_regular_file"
    manifest_dir.rmdir()

    # Dòng trắng xen giữa các dòng hợp lệ vẫn giữ số dòng vật lý và status == "ok"
    key1 = "111111111111111111111111"
    key2 = "222222222222222222222222"
    manifest_path = raw_dir / "manifest.jsonl"
    clean_bytes = (
        _make_manifest_line(key1) + "\n\n" + _make_manifest_line(key2) + "\n"
    ).encode("utf-8")
    manifest_path.write_bytes(clean_bytes)
    clean_res = load_and_verify_manifest(cfg, repo_root=tmp_repo)
    assert clean_res.is_complete is True
    assert clean_res.diagnostics.blank_line_count == 1
    assert [r.line_number for r in clean_res.records] == [1, 3]

    # Hỗn hợp đủ các loại lỗi dòng trong một manifest
    manifest_path.write_bytes(
        _make_manifest_line(key1).encode("utf-8")  # line 1: hợp lệ
        + b"\n"
        + b"\n"  # line 2: dòng trắng
        + b"{broken json\n"  # line 3: invalid_json
        + b"\xff\xfeinvalid_utf8\n"  # line 4: invalid_utf8
        + json.dumps({"local_key": key2}).encode(
            "utf-8"
        )  # line 5: thiếu title -> invalid_schema
        + b"\n"
        + _make_manifest_line("").encode("utf-8")  # line 6: empty_local_key
        + b"\n"
        + _make_manifest_line(f"  {key2}  ").encode(
            "utf-8"
        )  # line 7: invalid_local_key (không tự trim)
        + b"\n"
        + _make_manifest_line(key1).encode(
            "utf-8"
        )  # line 8: duplicate_local_key (first=1)
        + b"\n"
        + _make_manifest_line(key2).encode("utf-8")  # line 9: hợp lệ sau các dòng lỗi
        + b"\n"
    )

    res = load_and_verify_manifest(cfg, repo_root=tmp_repo)
    assert res.status == "incomplete"
    assert res.is_complete is False
    assert [r.local_key for r in res.records] == [key1, key2]
    assert [r.line_number for r in res.records] == [1, 9]

    assert [
        (i.line_number, i.error_code, i.first_line_number) for i in res.line_issues
    ] == [
        (3, "invalid_json", None),
        (4, "invalid_utf8", None),
        (5, "invalid_schema", None),
        (6, "empty_local_key", None),
        (7, "invalid_local_key", None),
        (8, "duplicate_local_key", 1),
    ]
    assert res.diagnostics.total_lines_read == 9
    assert res.diagnostics.blank_line_count == 1
    assert res.diagnostics.valid_record_count == 2
    assert res.diagnostics.line_issue_count == 6

    with pytest.raises(ManifestIntegrityError, match="Incomplete manifest read"):
        load_and_verify_manifest(cfg, repo_root=tmp_repo, strict=True)

    with pytest.raises(ManifestIntegrityError) as lm_exc:
        load_manifest_records(manifest_path, raw_data_dir=raw_dir)
    assert any(
        issue.error_code == "duplicate_local_key" and issue.first_line_number == 1
        for issue in lm_exc.value.line_issues
    )

    with pytest.raises(ManifestIntegrityError):
        list(
            iter_verified_manifest_records(
                cfg, repo_root=tmp_repo, raise_on_incomplete=True
            )
        )


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_verify_manifest_file_status_missing_incomplete_absent_and_os_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: FileKind,
) -> None:
    """3. Tham số hóa 3 loại tệp: thiếu key, unavailable/error, ok thiếu metadata, mất file, thư mục, lỗi quyền."""
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()

    # 3a. Thiếu key
    state_missing, flags_missing = verify_manifest_file(None, kind, raw_dir)
    assert state_missing.collector_status == "missing"
    assert state_missing.file_exists is False
    assert state_missing.sha256_checked is False
    assert state_missing.integrity_passed is False
    assert state_missing.extraction_succeeded is None
    assert flags_missing == [QualityFlag(f"missing_{kind}")]

    # 3b. unavailable / error với metadata null
    for status in ("unavailable", "error"):
        entry = ManifestFileEntry(
            status=status, path=None, bytes=None, sha256=None, note="hidden"
        )
        st, fl = verify_manifest_file(entry, kind, raw_dir)
        assert st.collector_status == status
        assert st.file_exists is False
        assert st.sha256_checked is False
        assert st.integrity_passed is False
        assert st.extraction_succeeded is None
        assert fl == [QualityFlag(f"{status}_{kind}")]

    # 3c. unavailable có đường dẫn an toàn tồn tại trên đĩa -> stat phản ánh file_exists=True, không băm
    unavail_rel = f"{kind}/orphan.dat"
    _write_raw_asset(raw_dir, unavail_rel, b"orphan")
    spy_calls = 0

    def _fail_if_hashed(path: Path, *, chunk_size: int | None = None) -> str:
        nonlocal spy_calls
        spy_calls += 1
        return "0" * 64

    monkeypatch.setattr(io_manifest, "compute_file_sha256", _fail_if_hashed)
    st_unavail_disk, fl_unavail_disk = verify_manifest_file(
        ManifestFileEntry(status="unavailable", path=unavail_rel), kind, raw_dir
    )
    assert spy_calls == 0
    assert st_unavail_disk.file_exists is True
    assert st_unavail_disk.actual_bytes == 6
    assert st_unavail_disk.sha256_checked is False
    assert st_unavail_disk.integrity_passed is False
    assert fl_unavail_disk == [QualityFlag(f"unavailable_{kind}")]
    monkeypatch.undo()

    # 3d. ok nhưng thiếu từng trường metadata (không gán nhầm mismatch)
    rel_good = f"{kind}/partial.dat"
    payload = b"partial_payload"
    _write_raw_asset(raw_dir, rel_good, payload)
    expected_sha = _sha256_bytes(payload)

    st_no_path, fl_no_path = verify_manifest_file(
        ManifestFileEntry(
            status="ok", path=None, bytes=len(payload), sha256=expected_sha
        ),
        kind,
        raw_dir,
    )
    assert st_no_path.error_code == "incomplete_ok_metadata"
    assert st_no_path.file_exists is False
    assert st_no_path.integrity_passed is False
    assert fl_no_path == []

    st_no_bytes, fl_no_bytes = verify_manifest_file(
        ManifestFileEntry(status="ok", path=rel_good, bytes=None, sha256=expected_sha),
        kind,
        raw_dir,
    )
    assert st_no_bytes.file_exists is True
    assert st_no_bytes.sha256_checked is True
    assert st_no_bytes.integrity_passed is False
    assert st_no_bytes.error_code == "incomplete_ok_metadata"
    assert fl_no_bytes == []

    st_no_sha, fl_no_sha = verify_manifest_file(
        ManifestFileEntry(status="ok", path=rel_good, bytes=len(payload), sha256=None),
        kind,
        raw_dir,
    )
    assert st_no_sha.file_exists is True
    assert st_no_sha.sha256_checked is False
    assert st_no_sha.integrity_passed is False
    assert st_no_sha.error_code == "incomplete_ok_metadata"
    assert fl_no_sha == []

    # 3e. ok nhưng file không tồn tại trên đĩa -> file_not_found_<kind>
    st_absent, fl_absent = verify_manifest_file(
        ManifestFileEntry(
            status="ok", path=f"{kind}/missing_on_disk.dat", bytes=10, sha256="a" * 64
        ),
        kind,
        raw_dir,
    )
    assert st_absent.collector_status == "ok"
    assert st_absent.file_exists is False
    assert st_absent.error_code is None
    assert fl_absent == [QualityFlag(f"file_not_found_{kind}")]

    # 3f. Thư mục thay cho file thường
    dir_instead = raw_dir / kind / "a_directory"
    dir_instead.mkdir(parents=True)
    st_dir, fl_dir = verify_manifest_file(
        ManifestFileEntry(
            status="ok", path=f"{kind}/a_directory", bytes=0, sha256=_sha256_bytes(b"")
        ),
        kind,
        raw_dir,
    )
    assert st_dir.file_exists is False
    assert st_dir.error_code == "not_regular_file"
    assert fl_dir == []

    # 3g. Mô phỏng lỗi quyền khi stat và khi đọc băm
    orig_stat = Path.stat
    perm_target = (raw_dir / rel_good).resolve()

    def _perm_stat(self: Path, *args: Any, **kwargs: Any):
        if self == perm_target:
            raise PermissionError("simulated stat denied")
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _perm_stat)
    st_perm_stat, fl_perm_stat = verify_manifest_file(
        ManifestFileEntry(
            status="ok", path=rel_good, bytes=len(payload), sha256=expected_sha
        ),
        kind,
        raw_dir,
    )
    assert st_perm_stat.file_exists is False
    assert st_perm_stat.error_code == "permission_denied"
    assert fl_perm_stat == []
    monkeypatch.undo()

    def _perm_hash(path: Path, *, chunk_size: int | None = None) -> str:
        raise PermissionError("simulated read denied")

    monkeypatch.setattr(io_manifest, "compute_file_sha256", _perm_hash)
    st_perm_read, fl_perm_read = verify_manifest_file(
        ManifestFileEntry(
            status="ok", path=rel_good, bytes=len(payload), sha256=expected_sha
        ),
        kind,
        raw_dir,
    )
    assert st_perm_read.file_exists is True
    assert st_perm_read.actual_bytes == len(payload)
    assert st_perm_read.sha256_checked is False
    assert st_perm_read.integrity_passed is False
    assert st_perm_read.error_code == "permission_denied"
    assert fl_perm_read == []
    monkeypatch.undo()

    # 3h. Mô phỏng lỗi OSError chung khi stat và khi đọc băm
    def _os_err_stat(self: Path, *args: Any, **kwargs: Any):
        if self == perm_target:
            raise OSError("simulated stat io error")
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _os_err_stat)
    st_stat_err, fl_stat_err = verify_manifest_file(
        ManifestFileEntry(
            status="ok", path=rel_good, bytes=len(payload), sha256=expected_sha
        ),
        kind,
        raw_dir,
    )
    assert st_stat_err.file_exists is False
    assert st_stat_err.error_code == "stat_error"
    assert fl_stat_err == []
    monkeypatch.undo()

    def _os_err_hash(path: Path, *, chunk_size: int | None = None) -> str:
        raise OSError("simulated read io error")

    monkeypatch.setattr(io_manifest, "compute_file_sha256", _os_err_hash)
    st_read_err, fl_read_err = verify_manifest_file(
        ManifestFileEntry(
            status="ok", path=rel_good, bytes=len(payload), sha256=expected_sha
        ),
        kind,
        raw_dir,
    )
    assert st_read_err.file_exists is True
    assert st_read_err.actual_bytes == len(payload)
    assert st_read_err.sha256_checked is False
    assert st_read_err.integrity_passed is False
    assert st_read_err.error_code == "read_error"
    assert fl_read_err == []


def test_broken_file_does_not_drop_other_valid_files_in_same_record(
    tmp_repo: Path,
) -> None:
    """3h. Một tệp lỗi trong bản ghi vẫn giữ bản ghi và kiểm định hai tệp còn lại."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key = "333333333333333333333333"
    files = {
        "original": _write_raw_asset(raw_dir, f"original/{key}.docx", b"valid-orig"),
        "edited": {
            "path": f"edited/{key}.docx",
            "bytes": 123,
            "sha256": "c" * 64,
            "status": "ok",
            "note": None,
        },
        "audio": _write_raw_asset(raw_dir, f"audio/{key}.mp3", b"valid-audio"),
    }
    (raw_dir / "manifest.jsonl").write_text(
        _make_manifest_line(key, files=files) + "\n", encoding="utf-8"
    )
    res = load_and_verify_manifest(_load_tmp_config(tmp_repo), repo_root=tmp_repo)
    assert len(res.records) == 1
    rec = res.records[0]
    assert rec.original_file.integrity_passed is True
    assert rec.edited_file.file_exists is False
    assert rec.audio_file.integrity_passed is True
    assert rec.quality_flags == [QualityFlag.FILE_NOT_FOUND_EDITED]


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_size_and_sha256_mismatch_combinations_per_kind(
    tmp_path: Path,
    kind: FileKind,
) -> None:
    """4a. Tham số hóa 3 loại tệp: sai nội dung cùng size, sai size khớp SHA, và sai cả hai."""
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    rel = f"{kind}/sample.bin"
    disk_bytes = b"actual_content_16"
    _write_raw_asset(raw_dir, rel, disk_bytes)
    disk_sha = _sha256_bytes(disk_bytes)

    # Cùng bytes, khác nội dung -> chỉ sha256_mismatch_<kind>
    st_hash, fl_hash = verify_manifest_file(
        ManifestFileEntry(
            status="ok", path=rel, bytes=len(disk_bytes), sha256="f" * 64
        ),
        kind,
        raw_dir,
    )
    assert st_hash.sha256_checked is True
    assert st_hash.integrity_passed is False
    assert fl_hash == [QualityFlag(f"sha256_mismatch_{kind}")]

    # Sai kích thước nhưng SHA-256 khớp -> chỉ size_mismatch_<kind>
    st_size, fl_size = verify_manifest_file(
        ManifestFileEntry(
            status="ok", path=rel, bytes=len(disk_bytes) + 10, sha256=disk_sha
        ),
        kind,
        raw_dir,
    )
    assert st_size.sha256_checked is True
    assert st_size.integrity_passed is False
    assert fl_size == [QualityFlag(f"size_mismatch_{kind}")]

    # Sai cả kích thước và SHA-256 -> size trước hash
    st_both, fl_both = verify_manifest_file(
        ManifestFileEntry(
            status="ok", path=rel, bytes=len(disk_bytes) + 10, sha256="f" * 64
        ),
        kind,
        raw_dir,
    )
    assert st_both.sha256_checked is True
    assert st_both.integrity_passed is False
    assert fl_both == [
        QualityFlag(f"size_mismatch_{kind}"),
        QualityFlag(f"sha256_mismatch_{kind}"),
    ]


def test_multiple_flags_order_and_record_vs_flag_counts(tmp_repo: Path) -> None:
    """4b. Nhiều cờ trên cùng 1 record tuân theo thứ tự original -> edited -> audio, size trước hash."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key = "444444444444444444444444"

    _write_raw_asset(raw_dir, f"original/{key}.docx", b"orig")
    _write_raw_asset(raw_dir, f"edited/{key}.docx", b"edit")
    _write_raw_asset(raw_dir, f"audio/{key}.mp3", b"audio")

    files = {
        "original": {
            "path": f"original/{key}.docx",
            "bytes": 999,
            "sha256": "a" * 64,
            "status": "ok",
            "note": None,
        },
        "edited": {
            "path": f"edited/{key}.docx",
            "bytes": 4,
            "sha256": "b" * 64,
            "status": "ok",
            "note": None,
        },
        "audio": {
            "path": f"audio/{key}.mp3",
            "bytes": 999,
            "sha256": _sha256_bytes(b"audio"),
            "status": "ok",
            "note": None,
        },
    }
    (raw_dir / "manifest.jsonl").write_text(
        _make_manifest_line(key, files=files) + "\n", encoding="utf-8"
    )
    res = load_and_verify_manifest(_load_tmp_config(tmp_repo), repo_root=tmp_repo)
    assert len(res.records) == 1
    assert res.records[0].quality_flags == [
        QualityFlag.SIZE_MISMATCH_ORIGINAL,
        QualityFlag.SHA256_MISMATCH_ORIGINAL,
        QualityFlag.SHA256_MISMATCH_EDITED,
        QualityFlag.SIZE_MISMATCH_AUDIO,
    ]
    assert res.diagnostics.records_with_flags_count == 1
    assert res.diagnostics.total_flag_count == 4


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "../outside_secret.txt",
        "original/../../outside_secret.txt",
        "..\\..\\outside_secret.txt",
        "/abs/posix/path.docx",
        "\\abs\\windows\\path.docx",
        "C:drive_relative.docx",
        "C:\\temp\\abs.docx",
        "C:/temp/abs.docx",
        "\\\\server\\share\\file.docx",
        "//server/share/file.docx",
        "original/bad\x00name.docx",
        ".",
    ],
)
def test_unsafe_resource_paths_are_rejected_without_opening(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    unsafe_path: str,
) -> None:
    """5a. Chặn path traversal, POSIX/Windows tuyệt đối, C:foo, UNC, NUL; không mở tệp ngoài."""
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_bytes(b"SECRET")

    opened_paths: list[Path] = []
    orig_open = Path.open

    def _spy_open(self: Path, *args: Any, **kwargs: Any):
        opened_paths.append(self)
        return orig_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _spy_open)

    state, flags = verify_manifest_file(
        ManifestFileEntry(
            status="ok",
            path=unsafe_path,
            bytes=len(b"SECRET"),
            sha256=_sha256_bytes(b"SECRET"),
        ),
        "original",
        raw_dir,
    )
    assert state.relative_path is None
    assert state.file_exists is False
    assert state.error_code == "unsafe_path"
    assert flags == []
    assert opened_paths == []


def test_shared_prefix_sibling_and_symlink_junction_escape_for_resource_and_manifest(
    tmp_repo: Path,
    make_dir_link,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """5b. Chặn thư mục chung tiền tố và symlink/junction thoát root cho cả tài nguyên lẫn manifest."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    sibling_dir = tmp_repo / "vov_data_collector" / "data_extra"
    sibling_dir.mkdir(parents=True)
    sibling_secret = sibling_dir / "secret.docx"
    sibling_secret.write_bytes(b"SIBLING_SECRET")

    outside_dir = tmp_repo.parent / "outside_escape"
    outside_dir.mkdir(parents=True)
    outside_file = outside_dir / "escape.docx"
    outside_file.write_bytes(b"OUTSIDE_SECRET")
    outside_manifest = outside_dir / "manifest.jsonl"
    outside_manifest.write_text(
        _make_manifest_line("555555555555555555555555") + "\n", encoding="utf-8"
    )

    # Liên kết symlink/junction trong raw_dir thoát sang sibling & ngoài repo
    link_sibling = raw_dir / "original" / "to_sibling"
    link_sibling.parent.mkdir(parents=True, exist_ok=True)
    make_dir_link(link_sibling, sibling_dir)

    link_outside = raw_dir / "original" / "to_outside"
    make_dir_link(link_outside, outside_dir)

    cfg_escaped = _load_tmp_config(
        tmp_repo,
        cli_overrides={"paths": {"raw_data_dir": "vov_data_collector/escaped_raw"}},
    )
    raw_escape_link = tmp_repo / "vov_data_collector" / "escaped_raw"
    make_dir_link(raw_escape_link, outside_dir)

    opened_targets: list[Path] = []
    orig_open = Path.open

    def _spy_open(self: Path, *args: Any, **kwargs: Any):
        opened_targets.append(self)
        return orig_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _spy_open)

    for escaped_rel, payload in (
        ("original/to_sibling/secret.docx", b"SIBLING_SECRET"),
        ("original/to_outside/escape.docx", b"OUTSIDE_SECRET"),
    ):
        st, fl = verify_manifest_file(
            ManifestFileEntry(
                status="ok",
                path=escaped_rel,
                bytes=len(payload),
                sha256=_sha256_bytes(payload),
            ),
            "original",
            raw_dir,
        )
        assert st.relative_path is None
        assert st.file_exists is False
        assert st.error_code == "unsafe_path"
        assert fl == []

    # Chặn symlink/junction thoát khỏi raw_dir cho manifest
    manifest_escape_dir = raw_dir / "escape_manifest_dir"
    make_dir_link(manifest_escape_dir, outside_dir)
    with pytest.raises(ManifestSourceError) as m_exc:
        compute_manifest_sha256(
            manifest_escape_dir / "manifest.jsonl",
            raw_data_dir=raw_dir,
        )
    assert m_exc.value.error_code == "unsafe_manifest_path"

    # Chặn raw_data_dir là symlink thoát ra ngoài repo_root (cả khi tạo sau load_config)
    with pytest.raises(ManifestSourceError) as r_exc:
        load_and_verify_manifest(cfg_escaped, repo_root=tmp_repo)
    assert r_exc.value.error_code == "unsafe_raw_data_dir"

    assert opened_targets == []


def test_skip_sha256_and_limit_independence_and_full_manifest_hash(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """6. skip_sha256 không băm tài nguyên nhưng vẫn bắt sai bytes; limit tách biệt và băm đủ byte manifest."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key1 = "666666666666666666666661"
    key2 = "666666666666666666666662"

    files1 = {
        "original": _write_raw_asset(raw_dir, f"original/{key1}.docx", b"12345"),
        "edited": _write_raw_asset(raw_dir, f"edited/{key1}.docx", b"edit1"),
        "audio": _write_raw_asset(raw_dir, f"audio/{key1}.mp3", b"audio1"),
    }
    # Làm lệch bytes ở edited để test skip_sha256 vẫn phát hiện size_mismatch
    files1_wrong_size = dict(files1)
    files1_wrong_size["edited"] = {
        **files1["edited"],
        "bytes": 999,
    }
    files2 = {
        "original": _write_raw_asset(raw_dir, f"original/{key2}.docx", b"orig2"),
        "edited": _write_raw_asset(raw_dir, f"edited/{key2}.docx", b"edit2"),
        "audio": _write_raw_asset(raw_dir, f"audio/{key2}.mp3", b"audio2"),
    }

    manifest_bytes = (
        "\n".join(
            [
                _make_manifest_line(key1, files=files1_wrong_size),
                _make_manifest_line(key2, files=files2),
            ]
        )
        + "\n"
    ).encode("utf-8")
    (raw_dir / "manifest.jsonl").write_bytes(manifest_bytes)
    full_manifest_hash = _sha256_bytes(manifest_bytes)

    # 6a. skip_sha256=True -> không gọi compute_file_sha256, vẫn bắt size_mismatch_edited
    resource_hash_calls: list[Path] = []
    orig_compute_file_sha256 = io_manifest.compute_file_sha256

    def _spy_compute_file_sha256(path: Path, *, chunk_size: int | None = None) -> str:
        resource_hash_calls.append(path)
        return orig_compute_file_sha256(path, chunk_size=chunk_size)

    monkeypatch.setattr(io_manifest, "compute_file_sha256", _spy_compute_file_sha256)
    cfg_skip = _load_tmp_config(
        tmp_repo, cli_overrides={"runtime": {"skip_sha256": True}}
    )
    skip_res = load_and_verify_manifest(cfg_skip, repo_root=tmp_repo)

    assert resource_hash_calls == []
    assert skip_res.is_trial_run is True
    assert skip_res.skip_sha256_used is True
    assert skip_res.source_manifest_sha256 == full_manifest_hash
    assert skip_res.records[0].edited_file.sha256_checked is False
    assert skip_res.records[0].edited_file.integrity_passed is False
    assert skip_res.records[0].quality_flags == [QualityFlag.SIZE_MISMATCH_EDITED]

    # 6b. limit=1 với skip_sha256=False -> vẫn băm 3 tệp của bản ghi 1, không đụng tệp của bản ghi 2
    resource_hash_calls.clear()
    cfg_limit = _load_tmp_config(tmp_repo, cli_overrides={"runtime": {"limit": 1}})
    limit_res = load_and_verify_manifest(cfg_limit, repo_root=tmp_repo)

    assert len(limit_res.records) == 1
    assert limit_res.records[0].local_key == key1
    assert limit_res.is_trial_run is True
    assert limit_res.skip_sha256_used is False
    assert limit_res.source_manifest_sha256 == full_manifest_hash
    assert limit_res.diagnostics.limit_reached is True
    assert limit_res.diagnostics.duplicate_check_scope == "prefix_until_limit"
    assert limit_res.diagnostics.total_lines_read == 1
    assert len(resource_hash_calls) == 3
    assert all(key2 not in p.name for p in resource_hash_calls)

    # 6c. limit=1 gặp dòng lỗi trước khi đủ 1 bản ghi hợp lệ -> vẫn dừng tại N bản ghi hợp lệ và báo incomplete
    mixed_bytes = b"{bad_json_line_1\n" + manifest_bytes
    (raw_dir / "manifest.jsonl").write_bytes(mixed_bytes)
    mixed_res = load_and_verify_manifest(cfg_limit, repo_root=tmp_repo)
    assert mixed_res.status == "incomplete"
    assert mixed_res.is_complete is False
    assert [r.local_key for r in mixed_res.records] == [key1]
    assert mixed_res.records[0].line_number == 2
    assert [(i.line_number, i.error_code) for i in mixed_res.line_issues] == [
        (1, "invalid_json")
    ]
    assert mixed_res.diagnostics.total_lines_read == 2
    assert mixed_res.diagnostics.limit_reached is True
    assert mixed_res.source_manifest_sha256 == _sha256_bytes(mixed_bytes)


def test_existing_category_mapping_and_privacy_sentinels(
    tmp_repo: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """7. Mapping existing_category và kiểm tra không rò rỉ chuỗi đánh dấu qua log/lỗi/bàn giao."""
    # 7a. Các kịch bản extract_existing_category
    cells = [
        "1",
        "   Tiêu đề bản tin   \n   Thời sự - Chính trị   ",
        "   Chỉ một dòng   ",
        "   \n   ",
        "",
    ]
    assert (
        extract_existing_category(cells, ExistingCategoryConfig(enabled=False)) is None
    )
    assert (
        extract_existing_category_with_reason(
            cells, ExistingCategoryConfig(enabled=False)
        ).reason
        == "disabled"
    )

    # splitlines() trước trim -> line_index=1 lấy đúng "Thời sự - Chính trị"
    res_ok = extract_existing_category_with_reason(
        cells, ExistingCategoryConfig(enabled=True, cell_index=1, line_index=1)
    )
    assert res_ok.value == "Thời sự - Chính trị"
    assert res_ok.reason == "extracted"

    # line_index=None trên ô 1 dòng -> trích xuất an toàn
    res_single = extract_existing_category_with_reason(
        cells, ExistingCategoryConfig(enabled=True, cell_index=2, line_index=None)
    )
    assert res_single.value == "Chỉ một dòng"
    assert res_single.reason == "extracted"

    # line_index=None trên ô nhiều dòng -> không đoán, trả None
    res_multi = extract_existing_category_with_reason(
        cells, ExistingCategoryConfig(enabled=True, cell_index=1, line_index=None)
    )
    assert res_multi.value is None
    assert res_multi.reason == "ambiguous_multiline_cell"

    # Ô rỗng, dòng rỗng, vượt chỉ số
    assert (
        extract_existing_category_with_reason(
            cells, ExistingCategoryConfig(enabled=True, cell_index=4, line_index=0)
        ).reason
        == "empty_cell"
    )
    assert (
        extract_existing_category_with_reason(
            cells, ExistingCategoryConfig(enabled=True, cell_index=3, line_index=0)
        ).reason
        == "empty_line"
    )
    assert (
        extract_existing_category_with_reason(
            cells, ExistingCategoryConfig(enabled=True, cell_index=99, line_index=0)
        ).reason
        == "cell_index_out_of_range"
    )
    assert (
        extract_existing_category_with_reason(
            cells, ExistingCategoryConfig(enabled=True, cell_index=2, line_index=5)
        ).reason
        == "line_index_out_of_range"
    )

    # 7b. Kiểm tra không rò rỉ chuỗi nhạy cảm qua log, exception hoặc diagnostics
    sentinel_note = "SENTINEL_NOTE_PRIVATE_XYZ"
    sentinel_title = "SENTINEL_TITLE_PRIVATE_XYZ"
    sentinel_cell = "SENTINEL_CELL_PRIVATE_XYZ"
    sentinel_key = "SENTINEL_KEY_PRIVATE_999"
    sentinel_bad_json = '{"local_key": "SENTINEL_BAD_JSON_XYZ", invalid'

    raw_dir = tmp_repo / "vov_data_collector" / "data"
    (raw_dir / "manifest.jsonl").write_text(
        "\n".join(
            [
                _make_manifest_line(
                    sentinel_key,
                    title=sentinel_title,
                    visible_cells=["1", sentinel_cell],
                    files={
                        "original": {
                            "path": None,
                            "bytes": None,
                            "sha256": None,
                            "status": "error",
                            "note": sentinel_note,
                        }
                    },
                ),
                _make_manifest_line(sentinel_key, title=sentinel_title),
                sentinel_bad_json,
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    cfg = _load_tmp_config(tmp_repo)
    with caplog.at_level(logging.WARNING, logger="vov_data_preprocessing.io_manifest"):
        res = load_and_verify_manifest(cfg, repo_root=tmp_repo)

    assert len(res.records) == 1
    dumped_record = res.records[0].model_dump()
    assert "visible_cells" not in dumped_record
    assert "note" not in dumped_record
    assert "note" not in dumped_record["original_file"]

    diag_json = res.diagnostics.model_dump_json()
    with pytest.raises(ManifestIntegrityError) as err_info:
        load_and_verify_manifest(cfg, repo_root=tmp_repo, strict=True)
    err_text = str(err_info.value)

    for surface in (caplog.text, diag_json, err_text):
        assert sentinel_note not in surface
        assert sentinel_cell not in surface
        assert sentinel_title not in surface
        assert sentinel_key not in surface
        assert "SENTINEL_BAD_JSON_XYZ" not in surface


def test_readonly_immutability_determinism_cwd_independence_and_local_isolation(
    tmp_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """8. Bất biến dữ liệu thô, tất định khi chạy lại, độc lập CWD và không đọc nhầm YAML local."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key = "888888888888888888888888"
    files = {
        "original": _write_raw_asset(raw_dir, f"original/{key}.docx", b"orig_bytes"),
        "edited": _write_raw_asset(raw_dir, f"edited/{key}.docx", b"edit_bytes"),
        "audio": _write_raw_asset(raw_dir, f"audio/{key}.mp3", b"audio_bytes"),
    }
    (raw_dir / "manifest.jsonl").write_text(
        _make_manifest_line(
            key,
            visible_cells=["1", "Tiêu đề\nNông nghiệp"],
            files=files,
        )
        + "\n",
        encoding="utf-8",
    )

    # Tạo preprocessing.local.yaml trong tmp_repo với existing_category=true; load_config mặc định không tự nạp nó
    (tmp_repo / "configs" / "preprocessing.local.yaml").write_text(
        "existing_category:\n  enabled: true\n  cell_index: 1\n  line_index: 1\n",
        encoding="utf-8",
    )

    before_snapshot = _snapshot_tree(raw_dir)
    cfg = _load_tmp_config(tmp_repo)
    first = load_and_verify_manifest(cfg, repo_root=tmp_repo)
    second = load_and_verify_manifest(cfg, repo_root=tmp_repo)

    other_cwd = tmp_path / "unrelated_cwd"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)
    third = load_and_verify_manifest(cfg, repo_root=tmp_repo)

    after_snapshot = _snapshot_tree(raw_dir)
    assert before_snapshot == after_snapshot
    assert first.model_dump() == second.model_dump() == third.model_dump()
    assert first.records[0].existing_category is None
    assert first.records[0].existing_category_reason == "disabled"


def test_manifest_snapshot_consistency_detects_midread_modification_and_limit_hash(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """9. P0: Băm một lượt trên snapshot đang đọc; phát hiện mọi sửa đổi giữa lúc đọc kể cả dưới limit."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    keys = [
        "900000000000000000000001",
        "900000000000000000000002",
        "900000000000000000000003",
    ]
    lines: list[str] = []
    for key in keys:
        files = {
            "original": _write_raw_asset(
                raw_dir, f"original/{key}.docx", f"orig_{key}".encode()
            ),
            "edited": _write_raw_asset(
                raw_dir, f"edited/{key}.docx", f"edit_{key}".encode()
            ),
            "audio": _write_raw_asset(
                raw_dir, f"audio/{key}.mp3", f"audio_{key}".encode()
            ),
        }
        lines.append(
            _make_manifest_line(
                key,
                title="Bản tin kiểm định snapshot nhất quán",
                files=files,
            )
        )

    manifest_path = raw_dir / "manifest.jsonl"
    original_bytes = ("\n".join(lines) + "\n").encode("utf-8")
    expected_full_hash = _sha256_bytes(original_bytes)

    # 9a. Với limit=1 trên 3 bản ghi: tính đúng hash toàn tệp và không băm tài nguyên bản ghi 2-3
    manifest_path.write_bytes(original_bytes)
    resource_hash_calls: list[Path] = []
    orig_compute_file_sha256 = io_manifest.compute_file_sha256

    def _spy_resource_hash(path: Path, *, chunk_size: int | None = None) -> str:
        resource_hash_calls.append(path)
        return orig_compute_file_sha256(path, chunk_size=chunk_size)

    monkeypatch.setattr(io_manifest, "compute_file_sha256", _spy_resource_hash)
    cfg_limit = _load_tmp_config(tmp_repo, cli_overrides={"runtime": {"limit": 1}})
    res_limit = load_and_verify_manifest(cfg_limit, repo_root=tmp_repo)
    assert res_limit.source_manifest_sha256 == expected_full_hash
    assert len(res_limit.records) == 1
    assert len(resource_hash_calls) == 3
    assert all(keys[0] in p.name for p in resource_hash_calls)
    monkeypatch.undo()

    # 9b. Sửa nội dung cùng kích thước ngay trong lượt đọc -> phát hiện manifest_modified_during_read
    same_size_bytes = original_bytes.replace(b"2026-01-15", b"2026-01-16", 1)
    assert len(same_size_bytes) == len(original_bytes)

    manifest_path.write_bytes(original_bytes)
    orig_verify_record = io_manifest.verify_manifest_record
    mutated_once = False

    def _mutate_same_size_during_verify(*args: Any, **kwargs: Any):
        nonlocal mutated_once
        if not mutated_once:
            mutated_once = True
            manifest_path.write_bytes(same_size_bytes)
        return orig_verify_record(*args, **kwargs)

    monkeypatch.setattr(
        io_manifest, "verify_manifest_record", _mutate_same_size_during_verify
    )
    cfg_full = _load_tmp_config(tmp_repo)
    with pytest.raises(ManifestSourceError) as same_size_exc:
        load_and_verify_manifest(cfg_full, repo_root=tmp_repo)
    assert same_size_exc.value.error_code == "manifest_modified_during_read"
    monkeypatch.undo()

    # 9c. Sửa khác kích thước phần cuối manifest khi dùng limit=1 -> vẫn phát hiện lỗi snapshot
    manifest_path.write_bytes(original_bytes)
    mutated_limit = False

    def _mutate_tail_during_limit(*args: Any, **kwargs: Any):
        nonlocal mutated_limit
        if not mutated_limit:
            mutated_limit = True
            manifest_path.write_bytes(original_bytes + b'{"extra": "tail"}\n')
        return orig_verify_record(*args, **kwargs)

    monkeypatch.setattr(
        io_manifest, "verify_manifest_record", _mutate_tail_during_limit
    )
    with pytest.raises(ManifestSourceError) as limit_mut_exc:
        load_and_verify_manifest(cfg_limit, repo_root=tmp_repo)
    assert limit_mut_exc.value.error_code == "manifest_modified_during_read"
    monkeypatch.undo()

    # 9d. Thay thế/sửa manifest khi gọi load_manifest_records() -> phát hiện lỗi snapshot
    manifest_path.write_bytes(original_bytes)
    orig_model_validate = io_manifest.ManifestRecord.model_validate
    mutated_records_call = False

    def _mutate_during_load_records(cls: Any, payload: Any):
        nonlocal mutated_records_call
        if not mutated_records_call:
            mutated_records_call = True
            manifest_path.write_bytes(original_bytes[:-2] + b"}\n")
        return orig_model_validate(payload)

    monkeypatch.setattr(
        io_manifest.ManifestRecord,
        "model_validate",
        classmethod(_mutate_during_load_records),
    )
    with pytest.raises(ManifestSourceError) as rec_mut_exc:
        load_manifest_records(manifest_path, raw_data_dir=raw_dir)
    assert rec_mut_exc.value.error_code == "manifest_modified_during_read"
    monkeypatch.undo()

    # 9e. Sửa manifest giữa chừng trong lúc lặp iter_verified_manifest_records() -> phát hiện lỗi snapshot
    manifest_path.write_bytes(original_bytes)
    iterator = iter_verified_manifest_records(cfg_full, repo_root=tmp_repo)
    first_item = next(iterator)
    assert first_item.local_key == keys[0]
    manifest_path.write_bytes(original_bytes + b"\n")
    with pytest.raises(ManifestSourceError) as iter_mut_exc:
        list(iterator)
    assert iter_mut_exc.value.error_code == "manifest_modified_during_read"


def test_exception_privacy_no_sensitive_paths_or_fields_in_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """10. P1: Traceback (traceback.format_exc()) và str(exc) không rò rỉ đường dẫn nội bộ hay dữ liệu."""
    sentinel_dir = "SENTINEL_PRIVATE_TRACEBACK_DIR"
    repo_root = tmp_path / sentinel_dir / "repo"
    (repo_root / "configs").mkdir(parents=True)
    example_cfg = Path("configs/preprocessing.example.yaml")
    (repo_root / "configs" / "preprocessing.example.yaml").write_bytes(
        example_cfg.read_bytes()
    )
    raw_dir = repo_root / "vov_data_collector" / "data"
    raw_dir.mkdir(parents=True)
    cfg = _load_tmp_config(repo_root)
    manifest_path = raw_dir / "manifest.jsonl"

    # 10a. manifest_not_found không lộ sentinel_dir trong str(exc) hoặc traceback
    try:
        load_and_verify_manifest(cfg, repo_root=repo_root)
        pytest.fail("Expected ManifestSourceError for missing manifest")
    except ManifestSourceError as exc:
        tb_text = traceback.format_exc()
        assert exc.error_code == "manifest_not_found"
        assert exc.__cause__ is None
        assert exc.__suppress_context__ is True
        assert sentinel_dir not in str(exc)
        assert sentinel_dir not in tb_text

    # 10b. PermissionError / OSError có nhúng đường dẫn nhạy cảm vẫn không rò rỉ ra traceback
    manifest_path.write_text(_make_manifest_line("a" * 24) + "\n", encoding="utf-8")
    orig_open = Path.open

    def _raise_perm_with_secret(self: Path, *args: Any, **kwargs: Any):
        if self == manifest_path.resolve():
            raise PermissionError(f"Access denied to {self}")
        return orig_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _raise_perm_with_secret)
    try:
        load_and_verify_manifest(cfg, repo_root=repo_root)
        pytest.fail("Expected ManifestSourceError for permission denied")
    except ManifestSourceError as exc:
        tb_text = traceback.format_exc()
        assert exc.error_code == "manifest_permission_denied"
        assert exc.__cause__ is None
        assert exc.__suppress_context__ is True
        assert sentinel_dir not in str(exc)
        assert sentinel_dir not in tb_text
    monkeypatch.undo()

    orig_stat = Path.stat

    def _raise_oserror_with_secret(self: Path, *args: Any, **kwargs: Any):
        if self == manifest_path.resolve():
            raise OSError(f"Disk error reading {self}")
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _raise_oserror_with_secret)
    try:
        compute_manifest_sha256(manifest_path, raw_data_dir=raw_dir)
        pytest.fail("Expected ManifestSourceError for stat read error")
    except ManifestSourceError as exc:
        tb_text = traceback.format_exc()
        assert exc.error_code == "manifest_read_error"
        assert exc.__cause__ is None
        assert exc.__suppress_context__ is True
        assert sentinel_dir not in str(exc)
        assert sentinel_dir not in tb_text
    monkeypatch.undo()

    # 10c. ManifestIntegrityError không lộ sentinel trong str(exc) hoặc traceback
    sentinel_key = "SENTINEL_KEY_TB_XYZ"
    sentinel_title = "SENTINEL_TITLE_TB_XYZ"
    sentinel_note = "SENTINEL_NOTE_TB_XYZ"
    sentinel_cell = "SENTINEL_CELL_TB_XYZ"
    manifest_path.write_text(
        "\n".join(
            [
                _make_manifest_line(
                    sentinel_key,
                    title=sentinel_title,
                    visible_cells=["1", sentinel_cell],
                    files={"original": {"status": "error", "note": sentinel_note}},
                ),
                f'{{"local_key": "{sentinel_key}", "local_key": "{sentinel_key}", "title": "{sentinel_title}"}}',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    try:
        load_and_verify_manifest(cfg, repo_root=repo_root, strict=True)
        pytest.fail("Expected ManifestIntegrityError")
    except ManifestIntegrityError as exc:
        tb_text = traceback.format_exc()
        for secret in (
            sentinel_dir,
            sentinel_key,
            sentinel_title,
            sentinel_note,
            sentinel_cell,
        ):
            assert secret not in str(exc)
            assert secret not in tb_text


def test_duplicate_json_keys_at_record_and_nested_levels(
    tmp_repo: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """11. P1: Phát hiện duplicate JSON object keys ở cấp record và object lồng trong `files`."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key_first = "a10000000000000000000001"
    key_last = "a10000000000000000000005"

    dup_top_line = (
        '{"local_key": "SENTINEL_DUP_TOP_1", "local_key": "SENTINEL_DUP_TOP_2", '
        '"title": "T", "visible_cells": [], "files": {}}'
    )
    dup_files_line = (
        '{"local_key": "b20000000000000000000002", "title": "T", "visible_cells": [], '
        '"files": {"original": {"status": "unavailable"}, "original": {"status": "error"}}}'
    )
    dup_nested_sha_line = (
        '{"local_key": "c30000000000000000000003", "title": "T", "visible_cells": [], '
        '"files": {"original": {"status": "ok", "path": "original/x.docx", "bytes": 1, '
        '"sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", '
        '"sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}}'
    )

    (raw_dir / "manifest.jsonl").write_bytes(
        "\n".join(
            [
                _make_manifest_line(key_first),  # line 1: hợp lệ
                dup_top_line,  # line 2: trùng key cấp root
                dup_files_line,  # line 3: trùng key trong files
                dup_nested_sha_line,  # line 4: trùng sha256 trong files.original
                _make_manifest_line(key_last),  # line 5: hợp lệ
            ]
        ).encode("utf-8")
        + b"\n"
    )

    cfg = _load_tmp_config(tmp_repo)
    with caplog.at_level(logging.WARNING, logger="vov_data_preprocessing.io_manifest"):
        res = load_and_verify_manifest(cfg, repo_root=tmp_repo)

    assert res.status == "incomplete"
    assert res.scope_succeeded is False
    assert res.is_complete is False
    assert res.is_official_eligible is False
    assert res.completion_status == "incomplete"
    assert [r.local_key for r in res.records] == [key_first, key_last]
    assert [r.line_number for r in res.records] == [1, 5]
    assert [(i.line_number, i.error_code) for i in res.line_issues] == [
        (2, "duplicate_json_key"),
        (3, "duplicate_json_key"),
        (4, "duplicate_json_key"),
    ]
    assert res.diagnostics.line_issue_counts_by_code["duplicate_json_key"] == 3

    diag_json = res.diagnostics.model_dump_json()
    assert "sha256" not in caplog.text
    for secret in (
        "SENTINEL_DUP_TOP_1",
        "SENTINEL_DUP_TOP_2",
        "aaaaaaaaaaaaaaaa",
        "bbbbbbbbbbbbbbbb",
    ):
        assert secret not in caplog.text
        assert secret not in diag_json


def test_completion_semantics_distinguishes_official_trial_partial_and_incomplete(
    tmp_repo: Path,
) -> None:
    """12. P1: Phân biệt rõ đọc xong phạm vi, phủ toàn manifest, chạy thử nghiệm và đủ chuẩn chính thức."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key1 = "d10000000000000000000001"
    key2 = "d20000000000000000000002"
    manifest_path = raw_dir / "manifest.jsonl"
    manifest_path.write_bytes(
        "\n".join(
            [
                _make_manifest_line(key1),
                _make_manifest_line(key2),
            ]
        ).encode("utf-8")
        + b"\n"
    )

    # 1. Chính thức đầy đủ
    official_res = load_and_verify_manifest(
        _load_tmp_config(tmp_repo), repo_root=tmp_repo
    )
    assert official_res.scope_succeeded is True
    assert official_res.full_manifest_covered is True
    assert official_res.is_complete is True
    assert official_res.is_trial_run is False
    assert official_res.is_official_eligible is True
    assert official_res.completion_status == "official_complete"

    # 2. --limit=1 trên manifest 2 dòng -> phạm vi đạt, chưa phủ toàn bộ, là trial, không đủ chuẩn chính thức
    limit_partial_res = load_and_verify_manifest(
        _load_tmp_config(tmp_repo, cli_overrides={"runtime": {"limit": 1}}),
        repo_root=tmp_repo,
    )
    assert limit_partial_res.scope_succeeded is True
    assert limit_partial_res.full_manifest_covered is False
    assert limit_partial_res.is_complete is False
    assert limit_partial_res.is_trial_run is True
    assert limit_partial_res.is_official_eligible is False
    assert limit_partial_res.completion_status == "trial_scope_ok"

    # 3. --limit=5 trên manifest 2 dòng -> phủ tới EOF nhưng vẫn là trial, không đủ chuẩn chính thức
    limit_full_res = load_and_verify_manifest(
        _load_tmp_config(tmp_repo, cli_overrides={"runtime": {"limit": 5}}),
        repo_root=tmp_repo,
    )
    assert limit_full_res.scope_succeeded is True
    assert limit_full_res.full_manifest_covered is True
    assert limit_full_res.is_complete is True
    assert limit_full_res.is_trial_run is True
    assert limit_full_res.is_official_eligible is False
    assert limit_full_res.completion_status == "trial_scope_ok"

    # 4. --skip-sha256=True -> phủ toàn bộ nhưng là trial, không đủ chuẩn chính thức
    skip_res = load_and_verify_manifest(
        _load_tmp_config(tmp_repo, cli_overrides={"runtime": {"skip_sha256": True}}),
        repo_root=tmp_repo,
    )
    assert skip_res.scope_succeeded is True
    assert skip_res.full_manifest_covered is True
    assert skip_res.is_complete is True
    assert skip_res.is_trial_run is True
    assert skip_res.is_official_eligible is False
    assert skip_res.completion_status == "trial_scope_ok"

    # 5. Tắt hash manifest (include_manifest_sha256=False) -> thiếu checksum nguồn nên không đạt official_complete
    no_hash_res = load_and_verify_manifest(
        _load_tmp_config(tmp_repo),
        repo_root=tmp_repo,
        include_manifest_sha256=False,
    )
    assert no_hash_res.scope_succeeded is True
    assert no_hash_res.full_manifest_covered is True
    assert no_hash_res.is_complete is True
    assert no_hash_res.is_trial_run is False
    assert no_hash_res.is_official_eligible is False
    assert no_hash_res.completion_status == "scope_ok_without_manifest_hash"

    # 6. Lỗi cấu trúc dòng -> incomplete toàn phần
    manifest_path.write_bytes(
        (_make_manifest_line(key1) + "\n{broken\n").encode("utf-8")
    )
    incomplete_res = load_and_verify_manifest(
        _load_tmp_config(tmp_repo), repo_root=tmp_repo
    )
    assert incomplete_res.scope_succeeded is False
    assert incomplete_res.full_manifest_covered is False
    assert incomplete_res.is_complete is False
    assert incomplete_res.is_official_eligible is False
    assert incomplete_res.completion_status == "incomplete"
