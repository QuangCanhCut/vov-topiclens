"""Fixture tổng hợp dùng chung cho bộ kiểm thử Giai đoạn 02 (`vov_data_preprocessing`).

Toàn bộ dữ liệu trong file này đều là dữ liệu giả lập an toàn (synthetic),
tuyệt đối không đọc `vov_data_collector/data/` hay `data/` thật của dự án.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from vov_data_preprocessing.config import DEFAULT_CONFIG_PATH
from vov_data_preprocessing.schemas import (
    FileStateSummary,
    FileVerificationState,
    InterimRecord,
    ProcessedRecord,
    make_record_id,
)

SYNTHETIC_FIXTURES_DIR = (
    Path(__file__).resolve().parent.parent / "fixtures" / "synthetic"
)
SAMPLE_SYNTHETIC_HASH = "a" * 64
SAMPLE_MANIFEST_HASH = "b" * 64


def _try_os_dir_link(link_path: Path, target_path: Path) -> bool:
    """Thử tạo symlink thật hoặc NTFS junction; trả về False nếu môi trường chặn quyền."""
    try:
        os.symlink(target_path, link_path, target_is_directory=True)
        return True
    except OSError:
        if os.name != "nt":
            return False
    try:
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


@pytest.fixture
def make_dir_link(monkeypatch: pytest.MonkeyPatch):
    """Tạo symlink/junction thật nếu OS cho phép, hoặc giả lập `Path.resolve` khi sandbox chặn."""
    simulated_links: list[tuple[Path, Path]] = []
    original_resolve = Path.resolve
    patched = False

    def _patched_resolve(self: Path, strict: bool = False) -> Path:
        resolved = original_resolve(self, strict=strict)
        for link_root, target_root in simulated_links:
            try:
                rel = resolved.relative_to(link_root)
            except ValueError:
                continue
            return target_root if rel == Path(".") else target_root / rel
        return resolved

    def _create(link_path: Path, target_path: Path) -> None:
        nonlocal patched
        if _try_os_dir_link(link_path, target_path):
            return
        link_path.mkdir(parents=True, exist_ok=True)
        simulated_links.append(
            (
                original_resolve(link_path, strict=False),
                original_resolve(target_path, strict=False),
            )
        )
        if not patched:
            monkeypatch.setattr(Path, "resolve", _patched_resolve)
            patched = True

    return _create


@pytest.fixture
def make_file_link(monkeypatch: pytest.MonkeyPatch):
    """Tạo file symlink thật nếu OS cho phép; nếu bị chặn quyền thì mô phỏng `os.lstat` + `Path.resolve`."""
    import stat

    simulated_links: dict[str, Path] = {}
    original_lstat = os.lstat
    original_resolve = Path.resolve
    original_exists = Path.exists
    original_is_file = Path.is_file
    patched = False

    def _norm(p: Path | str) -> str:
        return os.path.normcase(os.path.abspath(os.fspath(p)))

    def _patched_lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        key = _norm(path)
        if key in simulated_links:
            return os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 0, 0, 0, 0, 0, 0, 0))
        return original_lstat(path, *args, **kwargs)

    def _patched_resolve(self: Path, strict: bool = False) -> Path:
        key = _norm(self)
        if key in simulated_links:
            target = simulated_links[key]
            if strict and not target.exists():
                raise FileNotFoundError(target)
            return target
        return original_resolve(self, strict=strict)

    def _patched_exists(self: Path, **kwargs: Any) -> bool:
        key = _norm(self)
        if key in simulated_links:
            return simulated_links[key].exists()
        return original_exists(self, **kwargs)

    def _patched_is_file(self: Path, **kwargs: Any) -> bool:
        key = _norm(self)
        if key in simulated_links:
            return simulated_links[key].is_file()
        return original_is_file(self, **kwargs)

    def _create(link_path: Path, target_path: Path) -> bool:
        nonlocal patched
        try:
            os.symlink(target_path, link_path, target_is_directory=False)
            return True
        except OSError:
            pass
        simulated_links[_norm(link_path)] = original_resolve(target_path, strict=False)
        if not patched:
            monkeypatch.setattr(os, "lstat", _patched_lstat)
            monkeypatch.setattr(Path, "resolve", _patched_resolve)
            monkeypatch.setattr(Path, "exists", _patched_exists)
            monkeypatch.setattr(Path, "is_file", _patched_is_file)
            patched = True
        return False

    return _create


@pytest.fixture
def synthetic_fixtures_dir() -> Path:
    """Trả về đường dẫn thư mục chứa fixture tổng hợp đã đưa lên Git."""
    return SYNTHETIC_FIXTURES_DIR


@pytest.fixture
def tmp_repo(tmp_path: Path) -> Path:
    """Tạo một repository giả lập sạch trong `tmp_path` để cách ly kiểm thử CLI và đường dẫn."""
    repo = tmp_path / "repo"
    (repo / "configs").mkdir(parents=True)
    shutil.copy2(DEFAULT_CONFIG_PATH, repo / "configs" / "preprocessing.example.yaml")
    (repo / "vov_data_collector" / "data").mkdir(parents=True)
    (repo / "data" / "interim").mkdir(parents=True)
    (repo / "data" / "processed").mkdir(parents=True)
    (repo / "schemas").mkdir()
    return repo


@pytest.fixture
def make_file_verification_state():
    """Hàm tạo nhanh đối tượng `FileVerificationState` giả lập hợp lệ."""

    def _factory(**overrides: Any) -> FileVerificationState:
        defaults: dict[str, Any] = {
            "collector_status": "ok",
            "relative_path": "original/0123456789abcdef01234567.docx",
            "manifest_bytes": 1024,
            "manifest_sha256": SAMPLE_SYNTHETIC_HASH,
            "file_exists": True,
            "actual_bytes": 1024,
            "sha256_checked": True,
            "integrity_passed": True,
            "extraction_succeeded": True,
            "error_code": None,
        }
        defaults.update(overrides)
        return FileVerificationState(**defaults)

    return _factory


@pytest.fixture
def make_interim_record(make_file_verification_state):
    """Hàm tạo nhanh bản ghi `InterimRecord` giả lập hợp lệ, gắn đúng `local_key` cho cả 3 tệp."""

    def _factory(
        local_key: str = "0123456789abcdef01234567", **overrides: Any
    ) -> InterimRecord:
        defaults: dict[str, Any] = {
            "source_manifest_sha256": SAMPLE_MANIFEST_HASH,
            "is_trial_run": False,
            "skip_sha256_used": False,
            "record_id": make_record_id(local_key),
            "local_key": local_key,
            "title_raw": "Ban tin nong nghiep tong hop",
            "title_normalized": "Ban tin nong nghiep tong hop",
            "existing_category": None,
            "original_file": make_file_verification_state(
                relative_path=f"original/{local_key}.docx",
            ),
            "edited_file": make_file_verification_state(
                relative_path=f"edited/{local_key}.docx",
            ),
            "audio_file": make_file_verification_state(
                relative_path=f"audio/{local_key}.mp3",
                extraction_succeeded=None,
            ),
            "original_raw_text": "Ban tin thoi su nong nghiep tong hop tai dong bang song Cuu Long.",
            "original_basic_text": "Ban tin thoi su nong nghiep tong hop tai dong bang song Cuu Long.",
            "edited_raw_text": "Ban tin thoi su nong nghiep tong hop tai Dong bang song Cuu Long.",
            "edited_basic_text": "Ban tin thoi su nong nghiep tong hop tai Dong bang song Cuu Long.",
            "quality_flags": [],
        }
        defaults.update(overrides)
        return InterimRecord(**defaults)

    return _factory


@pytest.fixture
def make_processed_record():
    """Hàm tạo nhanh bản ghi `ProcessedRecord` giả lập hợp lệ.

    Các chỉ số `char_count_*` và `word_count_*` mặc định được tính tự động từ
    `len(text)` và `len(text.split())` sau khi áp dụng overrides về văn bản,
    đồng thời vẫn cho phép truyền đè trực tiếp khi cần viết negative test.
    """

    def _factory(
        local_key: str = "0123456789abcdef01234567", **overrides: Any
    ) -> ProcessedRecord:
        default_original = (
            "Ban tin thoi su nong nghiep tong hop tai dong bang song Cuu Long."
        )
        default_edited = (
            "Ban tin thoi su nong nghiep tong hop tai Dong bang song Cuu Long."
        )

        effective_original = overrides.get("original_text", default_original)
        effective_edited = overrides.get("edited_text", default_edited)

        defaults: dict[str, Any] = {
            "record_id": make_record_id(local_key),
            "local_key": local_key,
            "duplicate_cluster_id": "dup_0001",
            "duplicate_cluster_size": 1,
            "duplicate_match_type": "unique",
            "dedup_source_variant": "original",
            "exact_text_hash": SAMPLE_SYNTHETIC_HASH,
            "title": "Ban tin nong nghiep tong hop",
            "existing_category": None,
            "has_original_docx": True,
            "has_edited_docx": True,
            "has_audio": True,
            "original_state": FileStateSummary(
                collector_status="ok",
                file_exists=True,
                integrity_passed=True,
                extraction_succeeded=True,
            ),
            "edited_state": FileStateSummary(
                collector_status="ok",
                file_exists=True,
                integrity_passed=True,
                extraction_succeeded=True,
            ),
            "audio_state": FileStateSummary(
                collector_status="ok",
                file_exists=True,
                integrity_passed=True,
                extraction_succeeded=None,
            ),
            "audio_rel_path": f"audio/{local_key}.mp3",
            "audio_bytes": 409600,
            "original_text": effective_original,
            "edited_text": effective_edited,
            "char_count_original": (
                len(effective_original) if effective_original is not None else 0
            ),
            "word_count_original": (
                len(effective_original.split()) if effective_original is not None else 0
            ),
            "char_count_edited": (
                len(effective_edited) if effective_edited is not None else 0
            ),
            "word_count_edited": (
                len(effective_edited.split()) if effective_edited is not None else 0
            ),
            "word_repetition_ratio_original": 0.0,
            "word_repetition_ratio_edited": 0.0,
            "non_vietnamese_char_ratio_original": 0.0,
            "non_vietnamese_char_ratio_edited": 0.0,
            "has_paired_transcripts": True,
            "pair_char_similarity": 0.98,
            "pair_cer_proxy": 0.02,
            "pair_wer_proxy": 0.08,
            "pair_length_ratio": 1.0,
            "quality_flags": [],
        }
        defaults.update(overrides)
        return ProcessedRecord(**defaults)

    return _factory
