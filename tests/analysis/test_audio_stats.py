"""Kiểm thử đơn vị & tích hợp cho `vov_data_analysis.audio_stats` (Step 06: A01–A16 + ca 8 bản ghi)."""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import types
import warnings
import wave
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

import scripts.run_eda as cli_eda
import vov_data_analysis.audio_stats as audio_mod
import vov_data_analysis.pipeline as pipeline_mod
from tests.analysis.conftest import (
    SAMPLE_FINGERPRINT_HASH,
    SAMPLE_MANIFEST_HASH,
    try_create_dir_link,
    try_create_file_link,
)
from vov_data_analysis.audio_stats import (
    AUDIO_CORRELATION_KEY_ORDER,
    AUDIO_CORRELATIONS_COLUMNS,
    AUDIO_SUMMARY_COLUMNS,
    AudioProbeRecord,
    analyze_audio_stats,
    build_audio_row_index_map,
    compute_pair_correlations,
    detect_tukey_outliers,
    probe_audio_file,
)
from vov_data_analysis.config import load_analysis_config
from vov_data_analysis.loader import LoadedCorpus, load_verified_corpus
from vov_data_analysis.report import (
    MANIFEST_FILENAME,
    ReportExportError,
    get_canonical_public_table_schema,
    publish_partial_outputs,
)
from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    EDA_PIPELINE_VERSION,
    EDA_SCHEMA_VERSION,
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


def _write_pcm_wav(
    target_path: Path,
    *,
    duration_sec: float,
    sample_rate_hz: int = 16000,
) -> int:
    """Tạo tệp WAV PCM mono 16-bit bằng thư viện chuẩn `wave` trong thư mục tạm."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = max(1, round(duration_sec * sample_rate_hz))
    pcm_payload = b"\x00\x00" * n_frames
    with wave.open(str(target_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate_hz)
        wf.writeframes(pcm_payload)
    return target_path.stat().st_size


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


def _make_audio_record(
    idx: int,
    *,
    cluster_id: str | None = None,
    cluster_size: int = 1,
    match_type: str = "unique",
    has_audio: bool = True,
    audio_file_exists: bool | None = None,
    audio_integrity_passed: bool | None = None,
    audio_collector_status: str | None = None,
    audio_rel_path: str | None = None,
    audio_bytes: int | None = None,
    original_text: str | None = "Ban tin thoi su gia lap",
    edited_text: str | None = None,
    original_usable: bool = True,
    edited_usable: bool = False,
    original_integrity_passed: bool = True,
    original_extraction_succeeded: bool = True,
    quality_flags: Sequence[QualityFlag] = (),
) -> ProcessedRecord:
    lk = _hex_key(idx)
    cid = cluster_id or f"dup_{idx:04d}"

    a_exists = has_audio if audio_file_exists is None else audio_file_exists
    a_integrity = a_exists if audio_integrity_passed is None else audio_integrity_passed
    a_status = audio_collector_status or ("ok" if a_exists else "missing")
    audio_state = _make_state(
        collector_status=a_status,
        file_exists=a_exists,
        integrity_passed=a_integrity,
        extraction_succeeded=None,
    )

    if original_text is not None:
        o_state = _make_state(
            collector_status="ok",
            file_exists=True,
            integrity_passed=original_integrity_passed,
            extraction_succeeded=original_extraction_succeeded,
        )
        has_orig = True
    elif not original_extraction_succeeded:
        o_state = _make_state(
            collector_status="ok",
            file_exists=True,
            integrity_passed=True,
            extraction_succeeded=False,
        )
        has_orig = True
    else:
        o_state = _make_state(
            collector_status="missing",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=False,
        )
        has_orig = False

    has_edit = edited_text is not None or edited_usable
    if edited_text is not None:
        e_state = _make_state(
            collector_status="ok",
            file_exists=True,
            integrity_passed=True,
            extraction_succeeded=True,
        )
    else:
        e_state = _make_state(
            collector_status="missing",
            file_exists=False,
            integrity_passed=False,
            extraction_succeeded=False,
        )

    orig_non_empty = isinstance(original_text, str) and bool(original_text.strip())
    edit_non_empty = isinstance(edited_text, str) and bool(edited_text.strip())
    dedup_var = (
        "edited" if edit_non_empty else ("original" if orig_non_empty else "none")
    )
    dedup_source = (
        edited_text
        if dedup_var == "edited"
        else (original_text if dedup_var == "original" else "")
    )
    exact_hash = (
        hashlib.sha256((dedup_source or "").encode("utf-8")).hexdigest()
        if dedup_var != "none"
        else None
    )
    both_usable = (
        orig_non_empty and edit_non_empty and o_state.extraction_succeeded is True
    )

    return ProcessedRecord(
        schema_version="1.0.0",
        record_id=make_record_id(lk),
        local_key=lk,
        duplicate_cluster_id=cid,
        duplicate_cluster_size=cluster_size,
        duplicate_match_type=match_type,  # type: ignore[arg-type]
        dedup_source_variant=dedup_var,  # type: ignore[arg-type]
        exact_text_hash=exact_hash,
        title=f"Ban tin gia lap {idx}",
        existing_category=None,
        has_original_docx=has_orig,
        has_edited_docx=has_edit,
        has_audio=a_exists,
        original_state=o_state,
        edited_state=e_state,
        audio_state=audio_state,
        audio_rel_path=audio_rel_path,
        audio_bytes=audio_bytes,
        original_text=original_text,
        edited_text=edited_text,
        char_count_original=len(original_text) if isinstance(original_text, str) else 0,
        word_count_original=(
            len(original_text.split()) if isinstance(original_text, str) else 0
        ),
        char_count_edited=len(edited_text) if isinstance(edited_text, str) else 0,
        word_count_edited=(
            len(edited_text.split()) if isinstance(edited_text, str) else 0
        ),
        has_paired_transcripts=both_usable,
        pair_char_similarity=0.9 if both_usable else None,
        pair_cer_proxy=0.1 if both_usable else None,
        pair_wer_proxy=0.1 if both_usable else None,
        pair_length_ratio=1.0 if both_usable else None,
        quality_flags=list(quality_flags),
    )


def _sync_cluster_fields(records: Sequence[ProcessedRecord]) -> list[ProcessedRecord]:
    by_cid: dict[str, list[ProcessedRecord]] = {}
    for rec in records:
        by_cid.setdefault(rec.duplicate_cluster_id, []).append(rec)
    synced: list[ProcessedRecord] = []
    for rec in records:
        members = by_cid[rec.duplicate_cluster_id]
        size = len(members)
        if size == 1:
            mtype = "unique"
        else:
            hashes = {m.exact_text_hash for m in members}
            mtype = "exact" if len(hashes) == 1 else "near"
        synced.append(
            rec.model_copy(
                update={
                    "duplicate_cluster_size": size,
                    "duplicate_match_type": mtype,
                }
            )
        )
    return synced


def _build_corpus(
    records: Sequence[ProcessedRecord],
    *,
    is_trial_run: bool = False,
    skip_sha256: bool = False,
) -> LoadedCorpus:
    synced = _sync_cluster_fields(records)
    cluster_map: dict[str, list[ProcessedRecord]] = {}
    for rec in synced:
        cluster_map.setdefault(rec.duplicate_cluster_id, []).append(rec)
    singleton_clusters = sum(1 for rs in cluster_map.values() if len(rs) == 1)
    exact_clusters = sum(
        1
        for rs in cluster_map.values()
        if len(rs) > 1 and rs[0].duplicate_match_type == "exact"
    )
    near_clusters = len(cluster_map) - singleton_clusters - exact_clusters
    records_in_multi = sum(len(rs) for rs in cluster_map.values() if len(rs) > 1)
    empty_count = sum(1 for rec in synced if rec.dedup_source_variant == "none")

    def _mod_sum(kind: str) -> ModalitySummary:
        s = ModalitySummary()
        ext_cnt = 0
        for rec in synced:
            st = getattr(rec, f"{kind}_state")
            if st.collector_status == "ok":
                s.manifest_ok += 1
            elif st.collector_status == "unavailable":
                s.manifest_unavailable += 1
            elif st.collector_status == "error":
                s.manifest_error += 1
            else:
                s.manifest_missing += 1
            if st.file_exists:
                s.file_exists_count += 1
            if st.integrity_passed:
                s.integrity_passed_count += 1
            if st.extraction_succeeded is True:
                ext_cnt += 1
        s.extraction_succeeded_count = None if kind == "audio" else ext_cnt
        return s

    summary = SummaryReport(
        pipeline_version="0.1.0",
        schema_version="1.0.0",
        run_timestamp_utc="2026-12-01T00:00:00Z",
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
            limit=len(synced) if is_trial_run else None,
        ),
        total_records=len(synced),
        modalities={
            "original": _mod_sum("original"),
            "edited": _mod_sum("edited"),
            "audio": _mod_sum("audio"),
        },
        quality_flag_counts={},
        deduplication=DedupSummary(
            total_clusters=len(cluster_map),
            singleton_clusters=singleton_clusters,
            exact_clusters=exact_clusters,
            near_clusters=near_clusters,
            records_in_multi_clusters=records_in_multi,
            empty_or_unusable_records=empty_count,
            cluster_size_histogram={},
        ),
        output_files=[],
    )
    return LoadedCorpus(
        summary_report=summary,
        records=tuple(synced),
        input_fingerprints=InputFingerprints(
            processed_summary_sha256=SAMPLE_MANIFEST_HASH,
            processed_records_sha256=SAMPLE_FINGERPRINT_HASH,
            interim_meta_sha256=SAMPLE_MANIFEST_HASH,
            phase02_schema_version="1.0.0",
            phase02_total_records=max(1, len(synced)),
            phase02_from_interim=True,
            is_trial_input=is_trial_run,
        ),
    )


def _snapshot_tree(root: Path) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            data = p.read_bytes()
            out[p.relative_to(root).as_posix()] = (
                len(data),
                hashlib.sha256(data).hexdigest(),
            )
    return out


def _verify_published_manifest(
    out_dir: Path,
) -> tuple[EdaSummaryReport, RunMetadata, EdaOutputManifest]:
    manifest = EdaOutputManifest.model_validate_json(
        (out_dir / MANIFEST_FILENAME).read_text(encoding="utf-8")
    )
    summary = EdaSummaryReport.model_validate_json(
        (out_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    meta = RunMetadata.model_validate_json(
        (out_dir / "run_metadata.json").read_text(encoding="utf-8")
    )
    by_rel = {item.relative_path: item for item in manifest.artifacts}
    assert MANIFEST_FILENAME not in by_rel
    for rel_path, item in by_rel.items():
        disk_bytes = (out_dir / rel_path).read_bytes()
        assert len(disk_bytes) == item.bytes
        assert hashlib.sha256(disk_bytes).hexdigest() == item.sha256
    return summary, meta, manifest


# ---------------------------------------------------------------------------
# A01 · Mutagen thật trên WAV 2s/5s & tên file Unicode có dấu/khoảng trắng
# ---------------------------------------------------------------------------


def test_a01_real_mutagen_wav_unicode_and_no_fallback(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A01: Đọc WAV 2s và 5s (16kHz mono PCM) bằng Mutagen thật với tên Unicode có dấu/khoảng trắng."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    wav_2s_rel = "audio/bản tin 01 thử nghiệm.wav"
    wav_5s_rel = "audio/bản tin 02 phát thanh.wav"
    bytes_2s = _write_pcm_wav(
        raw_dir / wav_2s_rel, duration_sec=2.0, sample_rate_hz=16000
    )
    bytes_5s = _write_pcm_wav(
        raw_dir / wav_5s_rel, duration_sec=5.0, sample_rate_hz=16000
    )

    ffprobe_called = False

    def _forbid_run(*args: Any, **kwargs: Any) -> Any:
        nonlocal ffprobe_called
        ffprobe_called = True
        raise AssertionError("ffprobe must not be invoked when mutagen succeeds")

    monkeypatch.setattr(audio_mod.subprocess, "run", _forbid_run)

    probe_2s = probe_audio_file(
        raw_dir / wav_2s_rel, use_mutagen=True, use_ffprobe_fallback=True
    )
    assert probe_2s.probe_status == "success"
    assert probe_2s.probe_backend == "mutagen"
    assert probe_2s.fallback_used is False
    assert probe_2s.ffprobe_attempted is False
    assert probe_2s.duration_sec == pytest.approx(2.0, abs=1e-4)
    assert probe_2s.sample_rate_hz == 16000
    assert probe_2s.codec == "pcm_wav"

    rec1 = _make_audio_record(
        1,
        audio_rel_path=wav_2s_rel,
        audio_bytes=bytes_2s,
        original_text="một hai ba bốn",
    )
    rec2 = _make_audio_record(
        2,
        audio_rel_path=wav_5s_rel,
        audio_bytes=bytes_5s,
        original_text="một hai ba bốn năm sáu bảy tám chín mười",
    )
    corpus = _build_corpus([rec1, rec2])
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    out = analyze_audio_stats(corpus, cfg, repo_root=tmp_repo)

    assert not ffprobe_called
    assert out.result is not None
    assert out.result.eligible_audio_count == 2
    assert out.result.probed_success_count == 2
    assert out.result.probed_error_count == 0
    assert out.result.fallback_ffprobe_count == 0
    assert out.result.duration_sec_stats is not None
    assert out.result.duration_sec_stats.min == pytest.approx(2.0, abs=1e-4)
    assert out.result.duration_sec_stats.max == pytest.approx(5.0, abs=1e-4)
    assert list(out.audio_summary_df["sample_rate_hz"]) == [16000, 16000]
    assert list(out.audio_summary_df["probe_backend"]) == ["mutagen", "mutagen"]


# ---------------------------------------------------------------------------
# A02 · Điều kiện hợp lệ E (no_audio, file_not_exists, integrity, path thiếu, trial)
# ---------------------------------------------------------------------------


def test_a02_eligibility_filters_and_trial_integrity_policy(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A02: Các ca ngoài E ghi ineligible đúng lý do, không chạm backend; trial vẫn đòi integrity cho audio."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    wav_rel = "audio/ok.wav"
    wav_bytes = _write_pcm_wav(raw_dir / wav_rel, duration_sec=2.0)

    probe_calls = 0

    def _spy_probe(*args: Any, **kwargs: Any) -> AudioProbeRecord:
        nonlocal probe_calls
        probe_calls += 1
        return AudioProbeRecord(
            probe_status="success",
            probe_error_code=None,
            probe_backend="mutagen",
            duration_sec=2.0,
            sample_rate_hz=16000,
            bitrate_bps=256000,
            codec="pcm_wav",
        )

    monkeypatch.setattr(audio_mod, "probe_audio_file", _spy_probe)

    rec_no_audio = _make_audio_record(1, has_audio=False)
    rec_no_integrity = _make_audio_record(
        2,
        has_audio=True,
        audio_file_exists=True,
        audio_integrity_passed=False,
        audio_rel_path="audio/bad_sha.wav",
    )
    rec_missing_rel = _make_audio_record(
        3,
        has_audio=True,
        audio_file_exists=True,
        audio_integrity_passed=True,
        audio_rel_path=None,
    )
    rec_ok = _make_audio_record(
        4,
        has_audio=True,
        audio_file_exists=True,
        audio_integrity_passed=True,
        audio_rel_path=wav_rel,
        audio_bytes=wav_bytes,
    )

    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    # Ngay cả khi trial + skip_sha256=True, audio vẫn bắt buộc integrity_passed=True
    corpus_trial = _build_corpus(
        [rec_no_audio, rec_no_integrity, rec_missing_rel, rec_ok],
        is_trial_run=True,
        skip_sha256=True,
    )
    out = analyze_audio_stats(corpus_trial, cfg, repo_root=tmp_repo)

    assert probe_calls == 1
    assert out.result is not None
    assert out.result.eligible_audio_count == 1
    assert out.result.missing_or_ineligible_count == 3
    assert out.result.probed_success_count == 1

    df = out.audio_summary_df.set_index("row_no")
    assert df.loc[1, "probe_status"] == "ineligible"
    assert df.loc[1, "probe_error_code"] == "no_audio"
    assert df.loc[2, "probe_status"] == "ineligible"
    assert df.loc[2, "probe_error_code"] == "integrity_not_passed"
    assert df.loc[3, "probe_status"] == "ineligible"
    assert df.loc[3, "probe_error_code"] == "missing_audio_rel_path"
    assert df.loc[4, "probe_status"] == "success"

    # Kiểm tra tổ hợp schema cấm (has_audio=True nhưng audio_state.file_exists=False) ở mức helper
    fake_rec = SimpleNamespace(
        has_audio=True,
        audio_state=SimpleNamespace(file_exists=False, integrity_passed=True),
        audio_rel_path="audio/ghost.wav",
    )
    is_elig, reason = audio_mod._check_audio_eligibility(fake_rec)  # type: ignore[arg-type]
    assert is_elig is False
    assert reason == "file_not_exists"


# ---------------------------------------------------------------------------
# A03 · Kiểm tra đường dẫn an toàn trước I/O (absolute, drive, UNC, traversal, URL, symlink)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bad_rel_path", "expected_code"),
    [
        ("", "missing_audio_rel_path"),
        ("   ", "missing_audio_rel_path"),
        ("audio/bad\x00.wav", "unsafe_audio_path"),
        ("/etc/passwd", "unsafe_audio_path"),
        ("\\Windows\\win.ini", "unsafe_audio_path"),
        ("C:audio/a.wav", "unsafe_audio_path"),
        ("C:\\audio\\a.wav", "unsafe_audio_path"),
        ("\\\\server\\share\\a.wav", "unsafe_audio_path"),
        ("//server/share/a.wav", "unsafe_audio_path"),
        ("http://internal.vov/a.mp3", "unsafe_audio_path"),
        ("https://internal.vov/a.mp3", "unsafe_audio_path"),
        ("file:///etc/passwd", "unsafe_audio_path"),
        ("audio/../secret.wav", "unsafe_audio_path"),
        ("audio\\..\\secret.wav", "unsafe_audio_path"),
        ("original/a.wav", "outside_audio_subdir"),
        ("a.wav", "outside_audio_subdir"),
    ],
)
def test_a03_path_guard_rejects_unsafe_paths_without_backend_io(
    tmp_repo: Path,
    bad_rel_path: str,
    expected_code: str,
) -> None:
    """A03 (helper): Mọi đường dẫn xấu đều bị chặn trước khi mở tệp hay gọi backend."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    (raw_dir / "audio").mkdir(parents=True, exist_ok=True)
    resolved, err_code = audio_mod._validate_and_resolve_audio_path(
        bad_rel_path, raw_dir, expected_bytes=None
    )
    assert resolved is None
    assert err_code == expected_code


def test_a03_filesystem_errors_size_mismatch_and_simulated_escape(
    tmp_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A03: Thiếu file, directory, size_mismatch và mô phỏng symlink/reparse thoát root."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    audio_dir = raw_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    # 1. Directory thay vì regular file
    (audio_dir / "folder.wav").mkdir()
    # 2. Size mismatch
    bytes_real = _write_pcm_wav(audio_dir / "size_bad.wav", duration_sec=1.0)
    # 3. File missing on disk
    # 4. Simulated symlink/junction escape on file
    _write_pcm_wav(audio_dir / "escaped.wav", duration_sec=1.0)

    probe_calls = 0

    def _forbid_probe(*args: Any, **kwargs: Any) -> AudioProbeRecord:
        nonlocal probe_calls
        probe_calls += 1
        raise AssertionError("Backend must not be called for filesystem/guard errors")

    monkeypatch.setattr(audio_mod, "probe_audio_file", _forbid_probe)

    outside_file = tmp_path / "outside_secret.wav"
    _write_pcm_wav(outside_file, duration_sec=2.0)

    orig_resolve = audio_mod._resolve_path

    def _fake_resolve(path: Path) -> Path:
        if path.name == "escaped.wav":
            return outside_file.resolve(strict=False)
        return orig_resolve(path)

    monkeypatch.setattr(audio_mod, "_resolve_path", _fake_resolve)

    recs = [
        _make_audio_record(1, audio_rel_path="audio/folder.wav"),
        _make_audio_record(
            2, audio_rel_path="audio/size_bad.wav", audio_bytes=bytes_real + 99
        ),
        _make_audio_record(3, audio_rel_path="audio/missing.wav"),
        _make_audio_record(4, audio_rel_path="audio/escaped.wav"),
    ]
    corpus = _build_corpus(recs)
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    out = analyze_audio_stats(corpus, cfg, repo_root=tmp_repo)

    assert probe_calls == 0
    assert out.result is not None
    assert out.result.eligible_audio_count == 4
    assert out.result.probed_error_count == 4
    assert out.result.probed_success_count == 0
    codes = list(out.audio_summary_df["probe_error_code"])
    assert codes == [
        "not_regular_file",
        "size_mismatch",
        "file_not_found",
        "symlink_escape",
    ]

    # Không tự ghép audio/ nếu rel_path chưa có prefix audio/ khi chạy mức helper/record
    raw_dir_res = audio_mod._resolve_safe_raw_data_dir(cfg, tmp_repo)
    assert raw_dir_res == raw_dir.resolve(strict=False)
    _write_pcm_wav(audio_dir / "rec1.wav", duration_sec=1.0)
    bad_no_prefix, code_no_prefix = audio_mod._validate_and_resolve_audio_path(
        "rec1.wav", raw_dir_res, expected_bytes=None
    )
    assert bad_no_prefix is None
    assert code_no_prefix == "outside_audio_subdir"

    # Mô phỏng raw_data_dir chuyển hướng ra ngoài repo -> AudioStatsError("unsafe_raw_data_dir")
    monkeypatch.setattr(
        audio_mod,
        "_resolve_path",
        lambda p: (
            (tmp_path / "escaped_root").resolve(strict=False)
            if p.name == "data" and p.parent.name == "vov_data_collector"
            else orig_resolve(p)
        ),
    )
    with pytest.raises(audio_mod.AudioStatsError) as raw_exc:
        audio_mod._resolve_safe_raw_data_dir(cfg, tmp_repo)
    assert raw_exc.value.error_code == "unsafe_raw_data_dir"


def test_a03_os_symlink_and_junction_escape_guard(
    tmp_repo: Path,
    tmp_path: Path,
) -> None:
    """A03 (OS link): Tạo symlink/NTFS junction thật trỏ ra ngoài raw_data_dir để xác minh guard."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    audio_dir = raw_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    outside_dir = tmp_path / "outside_audio"
    outside_dir.mkdir()
    _write_pcm_wav(outside_dir / "secret.wav", duration_sec=1.0)

    link_dir = audio_dir / "linked_out"
    try_create_dir_link(link_dir, outside_dir)

    res_path, err_code = audio_mod._validate_and_resolve_audio_path(
        "audio/linked_out/secret.wav", raw_dir, expected_bytes=None
    )
    assert res_path is None
    assert err_code == "symlink_escape"

    outside_file = outside_dir / "direct.wav"
    _write_pcm_wav(outside_file, duration_sec=1.0)
    link_file = audio_dir / "direct_link.wav"
    try_create_file_link(link_file, outside_file)
    res_f, err_f = audio_mod._validate_and_resolve_audio_path(
        "audio/direct_link.wav", raw_dir, expected_bytes=None
    )
    assert res_f is None
    assert err_f == "symlink_escape"


# ---------------------------------------------------------------------------
# A04 · Lỗi Mutagen & bảo toàn duration khi thiếu metadata phụ
# ---------------------------------------------------------------------------


def test_a04_mutagen_failure_modes_and_missing_aux_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A04: Kiểm thử mọi ca lỗi Mutagen và giữ duration tốt khi chỉ thiếu sample_rate/bitrate/codec."""
    wav_path = tmp_path / "sample.wav"
    _write_pcm_wav(wav_path, duration_sec=2.0)

    from mutagen import MutagenError

    # 1. Thiếu metadata phụ (sample_rate/bitrate/codec không hợp lệ/thiếu) vẫn giữ duration tốt
    fake_mutagen_ok_minimal = types.SimpleNamespace(
        File=lambda _p: SimpleNamespace(
            info=SimpleNamespace(length=3.5, sample_rate=True, bitrate=-100)
        )
    )
    monkeypatch.setattr(
        audio_mod, "_import_mutagen", lambda: (fake_mutagen_ok_minimal, MutagenError)
    )
    ok_res = probe_audio_file(wav_path, use_mutagen=True, use_ffprobe_fallback=False)
    assert ok_res.probe_status == "success"
    assert ok_res.probe_backend == "mutagen"
    assert ok_res.duration_sec == pytest.approx(3.5)
    assert ok_res.sample_rate_hz is None
    assert ok_res.bitrate_bps is None
    assert ok_res.codec == "unknown"

    # 2. Các dạng lỗi của Mutagen
    bad_cases: list[tuple[Any, str]] = [
        (lambda _p: None, "mutagen_unrecognized_format"),
        (lambda _p: SimpleNamespace(info=None), "mutagen_missing_info"),
        (lambda _p: SimpleNamespace(info=SimpleNamespace()), "mutagen_missing_info"),
        (
            lambda _p: SimpleNamespace(info=SimpleNamespace(length=0.0)),
            "invalid_duration",
        ),
        (
            lambda _p: SimpleNamespace(info=SimpleNamespace(length=-1.2)),
            "invalid_duration",
        ),
        (
            lambda _p: SimpleNamespace(info=SimpleNamespace(length=float("nan"))),
            "invalid_duration",
        ),
        (
            lambda _p: SimpleNamespace(info=SimpleNamespace(length=float("inf"))),
            "invalid_duration",
        ),
        (
            lambda _p: SimpleNamespace(info=SimpleNamespace(length=True)),
            "invalid_duration",
        ),
        (
            lambda _p: (_ for _ in ()).throw(MutagenError("bad header")),
            "mutagen_corrupt_header",
        ),
        (
            lambda _p: (_ for _ in ()).throw(OSError("disk read failed")),
            "mutagen_read_error",
        ),
    ]
    for fn, expected_code in bad_cases:
        fake_mod = types.SimpleNamespace(File=fn)
        monkeypatch.setattr(
            audio_mod, "_import_mutagen", lambda m=fake_mod: (m, MutagenError)
        )
        res = probe_audio_file(wav_path, use_mutagen=True, use_ffprobe_fallback=False)
        assert res.probe_status == "error"
        assert res.mutagen_error_code == expected_code
        assert res.probe_error_code == expected_code
        assert res.fallback_used is False

    # 3. Nếu Mutagen trả invalid_duration (0s) và FFprobe cũng trả 0s -> vẫn là 1 error invalid_duration (không đếm kép)
    fake_zero = types.SimpleNamespace(
        File=lambda _p: SimpleNamespace(info=SimpleNamespace(length=0.0))
    )
    monkeypatch.setattr(audio_mod, "_import_mutagen", lambda: (fake_zero, MutagenError))
    monkeypatch.setattr(audio_mod.shutil, "which", lambda _name: "ffprobe")
    monkeypatch.setattr(
        audio_mod.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0],
            0,
            stdout=_ffprobe_json_bytes(
                streams=[{"codec_type": "audio", "duration": "0.0"}],
                format_duration="0.0",
            ),
            stderr=b"",
        ),
    )
    both_zero = probe_audio_file(
        wav_path,
        use_mutagen=True,
        use_ffprobe_fallback=True,
        ffprobe_executable="ffprobe",
        _ffprobe_checked=True,
    )
    assert both_zero.probe_status == "error"
    assert both_zero.mutagen_error_code == "invalid_duration"
    assert both_zero.ffprobe_error_code == "invalid_duration"
    assert both_zero.probe_error_code == "invalid_duration"


# ---------------------------------------------------------------------------
# A05 · FFprobe fallback (mock boundary + smoke test thật nếu máy có sẵn)
# ---------------------------------------------------------------------------


def test_a05_ffprobe_invocation_contract_and_error_cases(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A05: Kiểm tra argv tách rời, shell=False, timeout, DEVNULL, không rò stderr và các ca lỗi ffprobe."""
    wav_path = tmp_repo / "vov_data_collector" / "data" / "audio" / "clip.wav"
    _write_pcm_wav(wav_path, duration_sec=2.0)

    captured_calls: list[dict[str, Any]] = []

    def _mock_success(
        cmd: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[bytes]:
        captured_calls.append({"cmd": cmd, "kwargs": kwargs})
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=_ffprobe_json_bytes(
                streams=[{"codec_type": "audio", "duration": "4.25"}],
                format_duration="4.25",
            ),
            stderr=b"secret_stderr_ignored",
        )

    monkeypatch.setattr(audio_mod.subprocess, "run", _mock_success)
    res_ok = probe_audio_file(
        wav_path,
        use_mutagen=False,
        use_ffprobe_fallback=True,
        ffprobe_timeout_sec=7.5,
        ffprobe_executable="C:/fake/ffprobe.exe",
        _ffprobe_checked=True,
    )
    assert res_ok.probe_status == "success"
    assert res_ok.probe_backend == "ffprobe"
    assert res_ok.fallback_used is False  # Mutagen tắt -> không tính fallback
    assert res_ok.duration_sec == pytest.approx(4.25)
    assert len(captured_calls) == 1
    expected_cmd = [
        "C:/fake/ffprobe.exe",
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-show_entries",
        "stream=codec_type,duration:format=duration",
        "-of",
        "json",
        str(wav_path),
    ]
    assert captured_calls[0]["cmd"] == expected_cmd
    assert captured_calls[0]["kwargs"]["shell"] is False
    assert captured_calls[0]["kwargs"]["timeout"] == 7.5
    assert captured_calls[0]["kwargs"]["stdin"] == subprocess.DEVNULL
    assert captured_calls[0]["kwargs"]["capture_output"] is True
    assert not captured_calls[0]["kwargs"].get("text")

    # Các ca lỗi ffprobe (hợp đồng JSON & audio stream)
    error_scenarios: list[tuple[Any, str]] = [
        (subprocess.TimeoutExpired(cmd="ffprobe", timeout=5.0), "ffprobe_timeout"),
        (FileNotFoundError("gone"), "ffprobe_unavailable"),
        (
            subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"INTERNAL_SECRET"),
            "ffprobe_nonzero_exit",
        ),
        (
            subprocess.CompletedProcess([], 0, stdout=b"  \n", stderr=b""),
            "ffprobe_empty_output",
        ),
        (
            subprocess.CompletedProcess(
                [],
                0,
                stdout=_ffprobe_json_bytes(
                    streams=[{"codec_type": "audio", "duration": "N/A"}],
                    format_duration="N/A",
                ),
                stderr=b"",
            ),
            "audio_duration_unavailable",
        ),
        (
            subprocess.CompletedProcess(
                [],
                0,
                stdout=_ffprobe_json_bytes(
                    streams=[{"codec_type": "video", "duration": "4.0"}],
                    format_duration="4.0",
                ),
                stderr=b"",
            ),
            "no_audio_stream",
        ),
        (
            subprocess.CompletedProcess([], 0, stdout=b"{bad json", stderr=b""),
            "ffprobe_invalid_json",
        ),
        (
            subprocess.CompletedProcess(
                [],
                0,
                stdout=_ffprobe_json_bytes(
                    streams=[{"codec_type": "audio", "duration": "abc"}]
                ),
                stderr=b"",
            ),
            "ffprobe_parse_error",
        ),
        (
            subprocess.CompletedProcess(
                [],
                0,
                stdout=_ffprobe_json_bytes(
                    streams=[{"codec_type": "audio", "duration": "nan"}]
                ),
                stderr=b"",
            ),
            "invalid_duration",
        ),
        (
            subprocess.CompletedProcess(
                [],
                0,
                stdout=_ffprobe_json_bytes(
                    streams=[{"codec_type": "audio", "duration": "inf"}]
                ),
                stderr=b"",
            ),
            "invalid_duration",
        ),
        (
            subprocess.CompletedProcess(
                [],
                0,
                stdout=_ffprobe_json_bytes(
                    streams=[{"codec_type": "audio", "duration": "0"}]
                ),
                stderr=b"",
            ),
            "invalid_duration",
        ),
        (
            subprocess.CompletedProcess(
                [],
                0,
                stdout=_ffprobe_json_bytes(
                    streams=[{"codec_type": "audio", "duration": "-2.5"}]
                ),
                stderr=b"",
            ),
            "invalid_duration",
        ),
    ]
    for outcome, expected_err in error_scenarios:

        def _runner(*args: Any, out: Any = outcome, **kwargs: Any) -> Any:
            if isinstance(out, BaseException):
                raise out
            return out

        monkeypatch.setattr(audio_mod.subprocess, "run", _runner)
        bad = probe_audio_file(
            wav_path,
            use_mutagen=False,
            use_ffprobe_fallback=True,
            ffprobe_executable="ffprobe",
            _ffprobe_checked=True,
        )
        assert bad.probe_status == "error"
        assert bad.ffprobe_attempted is True
        assert bad.ffprobe_error_code == expected_err
        assert bad.probe_error_code == expected_err

    # Chặn playlist / tài liệu
    m3u_path = tmp_repo / "vov_data_collector" / "data" / "audio" / "list.m3u"
    m3u_path.write_text("#EXTM3U\n", encoding="utf-8")
    blocked = probe_audio_file(
        m3u_path,
        use_mutagen=False,
        use_ffprobe_fallback=True,
        ffprobe_executable="ffprobe",
        _ffprobe_checked=True,
    )
    assert blocked.probe_status == "error"
    assert blocked.ffprobe_error_code == "ffprobe_blocked_extension"
    assert blocked.ffprobe_attempted is False


def test_a05_real_ffprobe_smoke_on_wav(tmp_path: Path) -> None:
    """A05 (smoke thật): Kiểm tra ffprobe thật nếu máy có cài, ngược lại skip sạch."""
    ffprobe_exe = shutil.which("ffprobe")
    if ffprobe_exe is None:
        pytest.skip("ffprobe binary is not installed in this environment.")
    wav_path = tmp_path / "smoke_2s.wav"
    _write_pcm_wav(wav_path, duration_sec=2.0, sample_rate_hz=16000)
    res = probe_audio_file(
        wav_path,
        use_mutagen=False,
        use_ffprobe_fallback=True,
        ffprobe_executable=ffprobe_exe,
        _ffprobe_checked=True,
    )
    assert res.probe_status == "success"
    assert res.probe_backend == "ffprobe"
    assert res.duration_sec == pytest.approx(2.0, abs=0.05)


# ---------------------------------------------------------------------------
# A06 · 4 tổ hợp cờ backend, thiếu binary, SKIPPED vs COMPLETED lỗi hết vs E=0
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("use_mutagen", "use_ffprobe", "has_binary"),
    [
        (True, True, True),
        (True, True, False),
        (True, False, True),
        (False, True, True),
        (False, True, False),
        (False, False, False),
    ],
)
def test_a06_backend_flag_matrix_and_skipped_vs_error_distinction(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    use_mutagen: bool,
    use_ffprobe: bool,
    has_binary: bool,
) -> None:
    """A06: Tôn trọng 4 tổ hợp cờ backend, không đếm fallback khi chỉ bật ffprobe, phân biệt SKIPPED."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    wav_rel = "audio/test.wav"
    wav_bytes = _write_pcm_wav(raw_dir / wav_rel, duration_sec=2.0)

    which_calls = 0

    def _fake_which(_name: str) -> str | None:
        nonlocal which_calls
        which_calls += 1
        return "ffprobe" if has_binary else None

    monkeypatch.setattr(audio_mod.shutil, "which", _fake_which)

    mutagen_calls = 0
    ffprobe_calls = 0

    import mutagen as real_mutagen
    from mutagen import MutagenError

    def _count_and_call_mutagen(p: Any) -> Any:
        nonlocal mutagen_calls
        mutagen_calls += 1
        return real_mutagen.File(p)

    monkeypatch.setattr(
        audio_mod,
        "_import_mutagen",
        lambda: (
            types.SimpleNamespace(File=_count_and_call_mutagen),
            MutagenError,
        ),
    )

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        nonlocal ffprobe_calls
        ffprobe_calls += 1
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=_ffprobe_json_bytes(
                streams=[{"codec_type": "audio", "duration": "2.0"}],
                format_duration="2.0",
            ),
            stderr=b"",
        )

    monkeypatch.setattr(audio_mod.subprocess, "run", _fake_run)

    rec = _make_audio_record(1, audio_rel_path=wav_rel, audio_bytes=wav_bytes)
    corpus = _build_corpus([rec])
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "audio_analysis": {
                "use_mutagen": use_mutagen,
                "use_ffprobe_fallback": use_ffprobe,
            }
        },
        repo_root=tmp_repo,
    )
    out = analyze_audio_stats(corpus, cfg, repo_root=tmp_repo)

    # shutil.which chỉ gọi tối đa 1 lần khi use_ffprobe=True
    assert which_calls == (1 if use_ffprobe else 0)
    if not use_mutagen:
        assert mutagen_calls == 0

    if not use_mutagen and (not use_ffprobe or not has_binary):
        # Không có backend khả dụng -> SKIPPED theo contract runner
        assert out.has_any_usable_backend is False
        assert out.result is None
        assert len(out.audio_summary_df) == 0
        assert len(out.audio_correlations_df) == 0
        assert out.module_skip_reason is not None
    elif not use_mutagen and use_ffprobe and has_binary:
        assert out.has_any_usable_backend is True
        assert out.result is not None
        assert out.result.probed_success_count == 1
        assert out.result.fallback_ffprobe_count == 0
        assert ffprobe_calls == 1
        assert out.audio_summary_df.iloc[0]["probe_backend"] == "ffprobe"
        assert bool(out.audio_summary_df.iloc[0]["fallback_used"]) is False
    else:
        assert out.has_any_usable_backend is True
        assert out.result is not None
        assert out.result.probed_success_count == 1
        assert ffprobe_calls == 0
        assert out.audio_summary_df.iloc[0]["probe_backend"] == "mutagen"


# ---------------------------------------------------------------------------
# A07 · Ngưỡng d_min=1.0, 0.5s, 1.0s, 2.0s, 5.0s, WPM=120 & CPS=8
# ---------------------------------------------------------------------------


def test_a07_duration_thresholds_and_wpm_cps_rates(tmp_repo: Path) -> None:
    """A07: 0.5s vào S nhưng không vào P; 1.0s vào P; 2s (4w,16c) & 5s (10w,40c) -> WPM=120, CPS=8."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    b_05 = _write_pcm_wav(raw_dir / "audio/d05.wav", duration_sec=0.5)
    b_10 = _write_pcm_wav(raw_dir / "audio/d10.wav", duration_sec=1.0)
    b_20 = _write_pcm_wav(raw_dir / "audio/d20.wav", duration_sec=2.0)
    b_50 = _write_pcm_wav(raw_dir / "audio/d50.wav", duration_sec=5.0)

    # 16 chars & 4 words: "mot hai ba bonn!" (len=16, words=4)
    text_2s = "mot hai ba bonn!"
    assert len(text_2s) == 16 and len(text_2s.split()) == 4
    # 40 chars & 10 words:
    text_5s = "a b c d e f g h iiiiiiiiii jjjjjjjjjjjjj"
    assert len(text_5s) == 40 and len(text_5s.split()) == 10
    text_1s = "mot hai!"
    assert len(text_1s) == 8 and len(text_1s.split()) == 2

    recs = [
        _make_audio_record(
            1, audio_rel_path="audio/d05.wav", audio_bytes=b_05, original_text="mot hai"
        ),
        _make_audio_record(
            2, audio_rel_path="audio/d10.wav", audio_bytes=b_10, original_text=text_1s
        ),
        _make_audio_record(
            3, audio_rel_path="audio/d20.wav", audio_bytes=b_20, original_text=text_2s
        ),
        _make_audio_record(
            4, audio_rel_path="audio/d50.wav", audio_bytes=b_50, original_text=text_5s
        ),
    ]
    corpus = _build_corpus(recs)
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    out = analyze_audio_stats(corpus, cfg, repo_root=tmp_repo)

    assert out.result is not None
    assert out.result.probed_success_count == 4
    assert out.result.duration_sec_stats is not None
    assert out.result.duration_sec_stats.count == 4
    assert out.result.wpm_original_stats is not None
    assert out.result.wpm_original_stats.count == 3
    assert out.result.cps_original_stats is not None
    assert out.result.cps_original_stats.count == 3

    df = out.audio_summary_df.set_index("row_no")
    assert bool(df.loc[1, "too_short_for_rate"]) is True
    assert pd.isna(df.loc[1, "words_per_minute"])
    assert pd.isna(df.loc[1, "chars_per_second"])

    for row_idx in (2, 3, 4):
        assert bool(df.loc[row_idx, "too_short_for_rate"]) is False
        assert float(df.loc[row_idx, "words_per_minute"]) == pytest.approx(120.0)
        assert float(df.loc[row_idx, "chars_per_second"]) == pytest.approx(8.0)


# ---------------------------------------------------------------------------
# A08 · Cô lập cặp audio-text (không fallback edited, không ghép chéo cụm, không 0 giả)
# ---------------------------------------------------------------------------


def test_a08_text_isolation_no_edited_fallback_and_no_cross_record_pairing(
    tmp_repo: Path,
) -> None:
    """A08: Không dùng edited thay original, không ghép chéo trong cùng cụm, không thay thiếu bằng 0."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    b1 = _write_pcm_wav(raw_dir / "audio/a1.wav", duration_sec=2.0)
    b2 = _write_pcm_wav(raw_dir / "audio/a2.wav", duration_sec=3.0)
    b3 = _write_pcm_wav(raw_dir / "audio/a3.wav", duration_sec=4.0)
    b4 = _write_pcm_wav(raw_dir / "audio/a4.wav", duration_sec=5.0)
    b5 = _write_pcm_wav(raw_dir / "audio/a5.wav", duration_sec=6.0)

    # 1: chỉ có edited
    r1 = _make_audio_record(
        1,
        audio_rel_path="audio/a1.wav",
        audio_bytes=b1,
        original_text=None,
        edited_text="Noi dung bien tap hop le",
        original_usable=False,
        edited_usable=True,
    )
    # 2: original toàn khoảng trắng
    r2 = _make_audio_record(
        2,
        audio_rel_path="audio/a2.wav",
        audio_bytes=b2,
        original_text="   \t\n ",
        original_usable=False,
    )
    # 3: extraction_succeeded=False
    r3 = _make_audio_record(
        3,
        audio_rel_path="audio/a3.wav",
        audio_bytes=b3,
        original_text=None,
        original_usable=False,
        original_extraction_succeeded=False,
    )
    # 4: original không đạt integrity
    r4 = _make_audio_record(
        4,
        audio_rel_path="audio/a4.wav",
        audio_bytes=b4,
        original_text="Van ban khong dat sha256",
        original_usable=False,
        original_integrity_passed=False,
    )
    # 5 & 6: cùng cluster dup_0900; r5 có audio nhưng không có original, r6 có original nhưng không có audio
    r5 = _make_audio_record(
        5,
        cluster_id="dup_0900",
        audio_rel_path="audio/a5.wav",
        audio_bytes=b5,
        original_text=None,
        edited_text="Ban bien tap cung cum",
        original_usable=False,
        edited_usable=True,
    )
    r6 = _make_audio_record(
        6,
        cluster_id="dup_0900",
        has_audio=False,
        original_text="Ban goc cung cum khong co audio",
        edited_text="Ban bien tap cung cum",
        original_usable=True,
        edited_usable=True,
    )

    corpus = _build_corpus([r1, r2, r3, r4, r5, r6])
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    out = analyze_audio_stats(corpus, cfg, repo_root=tmp_repo)

    assert out.result is not None
    assert out.result.eligible_audio_count == 5
    assert out.result.probed_success_count == 5
    assert out.result.duration_sec_stats is not None
    assert out.result.duration_sec_stats.count == 5
    assert out.result.wpm_original_stats is None
    assert out.result.cps_original_stats is None
    assert out.result.pearson_duration_char_r is None
    assert out.result.spearman_duration_char_rho is None

    df = out.audio_summary_df
    assert all(not bool(v) for v in df.loc[df["row_no"] <= 5, "original_usable"])
    assert df.loc[df["row_no"] <= 5, "char_count_original"].isna().all()
    assert df.loc[df["row_no"] <= 5, "word_count_original"].isna().all()
    assert df["words_per_minute"].isna().all()
    assert df["chars_per_second"].isna().all()


# ---------------------------------------------------------------------------
# A09 · Các ca biên thống kê & tương quan (E=0, S=0, n=0/1/2, hằng số, ties, âm)
# ---------------------------------------------------------------------------


def test_a09_correlation_and_empty_edge_cases_no_warnings(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A09: Kiểm tra E=0, S=0, n=0/1/2, biến hằng, ties, tương quan âm, không warning số học hay NaN/Inf."""
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")

        # 1. Không có ứng viên E=0
        c_empty_e = _build_corpus([_make_audio_record(1, has_audio=False)])
        out_empty_e = analyze_audio_stats(c_empty_e, cfg, repo_root=tmp_repo)
        assert out_empty_e.result is not None
        assert out_empty_e.result.eligible_audio_count == 0
        assert out_empty_e.result.missing_or_ineligible_count == 1
        assert out_empty_e.result.duration_sec_stats is None
        assert "no_eligible_audio_records" in out_empty_e.warnings

        # 2. Tất cả audio lỗi (E=2, S=0)
        c_all_err = _build_corpus(
            [
                _make_audio_record(1, audio_rel_path="audio/missing1.wav"),
                _make_audio_record(2, audio_rel_path="audio/missing2.wav"),
            ]
        )
        out_all_err = analyze_audio_stats(c_all_err, cfg, repo_root=tmp_repo)
        assert out_all_err.result is not None
        assert out_all_err.result.probed_error_count == 2
        assert out_all_err.result.probed_success_count == 0
        assert out_all_err.result.duration_sec_stats is None
        assert "no_valid_audio_durations" in out_all_err.warnings

        # 3. Helper correlation n=0, n=1, n=2, hằng số, ties, tương quan âm
        p0, s0 = compute_pair_correlations([], [])
        assert (
            p0["n_pairs"] == 0
            and p0["coefficient"] is None
            and p0["reason_code"] == "insufficient_pairs"
        )
        assert (
            s0["n_pairs"] == 0
            and s0["coefficient"] is None
            and s0["reason_code"] == "insufficient_pairs"
        )

        p1, s1 = compute_pair_correlations([2.0], [10])
        assert p1["n_pairs"] == 1 and p1["reason_code"] == "insufficient_pairs"
        assert s1["n_pairs"] == 1 and s1["reason_code"] == "insufficient_pairs"

        p_const, s_const = compute_pair_correlations([2.0, 2.0, 2.0], [10, 20, 30])
        assert (
            p_const["coefficient"] is None
            and p_const["reason_code"] == "constant_input"
        )
        assert (
            s_const["coefficient"] is None
            and s_const["reason_code"] == "constant_input"
        )

        p2, s2 = compute_pair_correlations([2.0, 4.0], [10, 20])
        assert p2["coefficient"] == pytest.approx(1.0)
        assert p2["p_value"] == pytest.approx(1.0)
        assert p2["reason_code"] is None
        assert s2["coefficient"] == pytest.approx(1.0)
        assert s2["p_value"] is None
        assert s2["reason_code"] == "undefined_p_value_n2"

        p_neg, s_neg = compute_pair_correlations([1.0, 2.0, 3.0, 4.0], [40, 30, 20, 10])
        assert p_neg["coefficient"] == pytest.approx(-1.0)
        assert s_neg["coefficient"] == pytest.approx(-1.0)

        p_ties, s_ties = compute_pair_correlations(
            [1.0, 2.0, 2.0, 4.0], [10, 20, 20, 40]
        )
        assert -1.0 <= p_ties["coefficient"] <= 1.0
        assert -1.0 <= s_ties["coefficient"] <= 1.0
        assert 0.0 <= p_ties["p_value"] <= 1.0
        assert 0.0 <= s_ties["p_value"] <= 1.0

    relevant_warnings = [
        w
        for w in caught
        if issubclass(w.category, (RuntimeWarning, UserWarning))
        and "scipy" in str(w.filename).lower()
    ]
    assert not relevant_warnings


# ---------------------------------------------------------------------------
# A10 · Vector kiểm chuẩn Pearson/Spearman, bất biến hoán vị và phi tuyến
# ---------------------------------------------------------------------------


def test_a10_reference_correlation_vectors_permutation_and_nonlinear() -> None:
    """A10: Kiểm chuẩn d=[2,4,6,8], char=[4,8,12,16], word=[1,3,2,4], hoán vị & phi tuyến."""
    d = [2.0, 4.0, 6.0, 8.0]
    chars = [4, 8, 12, 16]
    words = [1, 3, 2, 4]

    p_c, s_c = compute_pair_correlations(d, chars)
    assert p_c["coefficient"] == pytest.approx(1.0, abs=1e-12)
    assert p_c["p_value"] == pytest.approx(0.0, abs=1e-12)
    assert s_c["coefficient"] == pytest.approx(1.0, abs=1e-12)
    assert s_c["p_value"] == pytest.approx(0.0, abs=1e-12)

    p_w, s_w = compute_pair_correlations(d, words)
    assert p_w["coefficient"] == pytest.approx(0.8, abs=1e-12)
    assert p_w["p_value"] == pytest.approx(0.2, abs=1e-6)
    assert s_w["coefficient"] == pytest.approx(0.8, abs=1e-12)
    assert s_w["p_value"] == pytest.approx(0.2, abs=1e-6)

    # Hoán vị cùng nhau giữ nguyên kết quả
    perm = [2, 0, 3, 1]
    p_w_perm, s_w_perm = compute_pair_correlations(
        [d[i] for i in perm], [words[i] for i in perm]
    )
    assert p_w_perm["coefficient"] == pytest.approx(p_w["coefficient"], abs=1e-12)
    assert s_w_perm["coefficient"] == pytest.approx(s_w["coefficient"], abs=1e-12)

    # Phi tuyến đơn điệu tăng -> Spearman=1.0 khác Pearson
    p_nl, s_nl = compute_pair_correlations(
        [1.0, 2.0, 3.0, 4.0, 5.0], [1, 2, 4, 16, 256]
    )
    assert s_nl["coefficient"] == pytest.approx(1.0, abs=1e-12)
    assert p_nl["coefficient"] < 0.95
    assert not math.isclose(p_nl["coefficient"], s_nl["coefficient"], abs_tol=0.05)


# ---------------------------------------------------------------------------
# A11 · Ngoại lệ Tukey (IQR=0, đúng cận, k!=1.5, gộp duy nhất & long_sparse_review)
# ---------------------------------------------------------------------------


def test_a11_tukey_outliers_k_sensitivity_and_long_sparse_review(
    tmp_repo: Path,
) -> None:
    """A11: Kiểm tra IQR=0, biên đúng bằng Q3+k*IQR, k=1.0 vs k=1.5, union outlier_count & long_sparse_review."""
    # 1. IQR = 0
    low0, high0, idx0 = detect_tukey_outliers([10, 10, 10, 10, 100], iqr_factor=1.5)
    assert (low0, high0, idx0) == (0, 1, (4,))

    # 2. [1, 2, 3, 4, 7]: Q1=2, Q3=4, IQR=2 -> upper(1.5)=7.0 (không ngoại lệ), upper(1.0)=6.0 (7 ngoại lệ)
    low15, high15, idx15 = detect_tukey_outliers([1, 2, 3, 4, 7], iqr_factor=1.5)
    assert (low15, high15, idx15) == (0, 0, ())
    low10, high10, idx10 = detect_tukey_outliers([1, 2, 3, 4, 7], iqr_factor=1.0)
    assert (low10, high10, idx10) == (0, 1, (4,))

    # 3. End-to-end: bản ghi trúng nhiều cờ chỉ đếm 1 lần và long_sparse_review kích hoạt đúng
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    # Durations: [2.0, 2.0, 2.0, 2.0, 2.0, 20.0] -> Q1=2, Q3=2, IQR=0 -> 20.0 > Q3 & > upper
    # WPMs/CPSs: 5 bản ghi đầu có WPM cao đều nhau (vd: 600..650), bản ghi 6 có WPM cực thấp (vd: 6)
    durations = [2.0, 2.0, 2.0, 2.0, 2.0, 20.0]
    texts = [
        "a " * 20,  # 20 words / 2s -> WPM=600, CPS=20
        "a " * 21,  # WPM=630
        "a " * 22,  # WPM=660
        "a " * 23,  # WPM=690
        "a " * 24,  # WPM=720
        "x y",  # 2 words / 20s -> WPM=6 (< Q1 - 1.5*IQR), CPS=0.15 (< Q1 - 1.5*IQR)
    ]
    recs = []
    for i, (dur, txt) in enumerate(zip(durations, texts, strict=True), start=1):
        rel = f"audio/o{i}.wav"
        b = _write_pcm_wav(raw_dir / rel, duration_sec=dur)
        recs.append(
            _make_audio_record(
                i, audio_rel_path=rel, audio_bytes=b, original_text=txt.strip()
            )
        )
    # Thêm 1 bản ghi không có text (thiếu WPM/CPS) -> không bị gắn cờ wpm_outlier/cps_outlier/long_sparse_review
    b7 = _write_pcm_wav(raw_dir / "audio/o7.wav", duration_sec=2.0)
    recs.append(
        _make_audio_record(
            7,
            audio_rel_path="audio/o7.wav",
            audio_bytes=b7,
            original_text=None,
            original_usable=False,
        )
    )
    corpus = _build_corpus(recs)
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    out = analyze_audio_stats(corpus, cfg, repo_root=tmp_repo)
    assert out.result is not None
    assert (
        out.result.outlier_count == 1
    )  # bản ghi 6 trúng cả duration, wpm, cps nhưng chỉ đếm 1 lần

    df = out.audio_summary_df.set_index("row_no")
    assert bool(df.loc[6, "duration_outlier"]) is True
    assert bool(df.loc[6, "wpm_outlier"]) is True
    assert bool(df.loc[6, "cps_outlier"]) is True
    assert bool(df.loc[6, "any_outlier"]) is True
    assert bool(df.loc[6, "long_sparse_review"]) is True
    assert pd.isna(df.loc[7, "wpm_outlier"])
    assert pd.isna(df.loc[7, "cps_outlier"])
    assert bool(df.loc[7, "any_outlier"]) is False
    assert bool(df.loc[7, "long_sparse_review"]) is False


# ---------------------------------------------------------------------------
# A12 · CLI & Pipeline integration (CWD ngoài tmp_repo, standalone/5-module, dry-run, CSV off)
# ---------------------------------------------------------------------------


def test_a12_pipeline_and_cli_integration_from_foreign_cwd(
    tmp_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """A12: Chạy CLI riêng, chạy ghép 5 module, dry-run, validate-config, CWD khác repo_root và export_csv_tables=False."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    b1 = _write_pcm_wav(raw_dir / "audio/cli_1.wav", duration_sec=2.0)
    b2 = _write_pcm_wav(raw_dir / "audio/cli_2.wav", duration_sec=4.0)
    recs = [
        _make_audio_record(
            1,
            audio_rel_path="audio/cli_1.wav",
            audio_bytes=b1,
            original_text="ban tin thu nhat hai muoi ky tu",
            edited_text="ban tin thu nhat",
        ),
        _make_audio_record(
            2,
            audio_rel_path="audio/cli_2.wav",
            audio_bytes=b2,
            original_text="ban tin thu hai dai hon nhieu chu va ky tu hon nua",
            edited_text="ban tin thu hai dai hon",
        ),
    ]
    publish_phase02_outputs(tmp_repo, recs)

    outside_cwd = tmp_path / "foreign_cwd"
    outside_cwd.mkdir()
    monkeypatch.chdir(outside_cwd)

    cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    input_before = _snapshot_tree(tmp_repo / "data")
    cfg_bytes_before = cfg_path.read_bytes()

    # Spy loader count & chặn chạy trên root thật
    load_calls = 0
    real_loader = pipeline_mod.load_verified_corpus

    def _spy_loader(
        cfg_arg: Any, *, repo_root: Any = None, allow_trial_input: bool = False
    ) -> LoadedCorpus:
        nonlocal load_calls
        load_calls += 1
        assert Path(repo_root).resolve(strict=False) == tmp_repo.resolve(strict=False)
        return real_loader(
            cfg_arg, repo_root=repo_root, allow_trial_input=allow_trial_input
        )

    monkeypatch.setattr(pipeline_mod, "load_verified_corpus", _spy_loader)

    # 1. --validate-config (không load corpus, không probe)
    assert (
        cli_eda.main(
            ["--config", str(cfg_path), "--validate-config"], repo_root=tmp_repo
        )
        == 0
    )
    val_out = capsys.readouterr().out
    assert "[VALIDATE-CONFIG]" in val_out
    assert load_calls == 0

    # 2. --dry-run (load corpus 1 lần, không probe, không ghi output)
    assert (
        cli_eda.main(["--config", str(cfg_path), "--dry-run"], repo_root=tmp_repo) == 0
    )
    dry_out = capsys.readouterr().out
    assert "[DRY-RUN]" in dry_out
    assert "audio_stats" in dry_out
    assert load_calls == 1
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()

    # 3. Chạy riêng --modules audio_stats -> 1 completed, 6 not_run, 1 skipped
    out_single_rel = "artifacts/reports/step06_single"
    rc_single = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--output-dir",
            out_single_rel,
            "--modules",
            "audio_stats",
        ],
        repo_root=tmp_repo,
    )
    assert rc_single == 0, capsys.readouterr().err
    capsys.readouterr()
    assert load_calls == 2

    out_single_dir = tmp_repo / out_single_rel
    summary_s, _meta_s, _manifest_s = _verify_published_manifest(out_single_dir)
    assert summary_s.technical_status == TechnicalStatus.PARTIAL
    assert summary_s.review_status == ReviewStatus.PENDING_HUMAN_REVIEW
    assert (
        sum(m.status == ModuleRunState.COMPLETED for m in summary_s.module_executions)
        == 1
    )
    assert (
        sum(m.status == ModuleRunState.NOT_RUN for m in summary_s.module_executions)
        == 6
    )
    assert (
        sum(m.status == ModuleRunState.SKIPPED for m in summary_s.module_executions)
        == 1
    )
    assert (out_single_dir / "tables" / "audio_summary.csv").is_file()
    assert (out_single_dir / "tables" / "audio_correlations.csv").is_file()
    assert summary_s.audio_stats is not None
    assert summary_s.audio_stats.probed_success_count == 2

    # 4. Chạy ghép 5 module (corpus_stats, transcript_stats, token_analysis, audio_stats, dedup_audit)
    out_multi_rel = "artifacts/reports/step06_five"
    rc_multi = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--output-dir",
            out_multi_rel,
            "--modules",
            "corpus_stats",
            "transcript_stats",
            "token_analysis",
            "audio_stats",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    assert rc_multi == 0, capsys.readouterr().err
    capsys.readouterr()
    assert load_calls == 3

    summary_m, _, _ = _verify_published_manifest(tmp_repo / out_multi_rel)
    assert (
        sum(m.status == ModuleRunState.COMPLETED for m in summary_m.module_executions)
        == 5
    )
    assert (
        sum(m.status == ModuleRunState.NOT_RUN for m in summary_m.module_executions)
        == 2
    )
    assert (
        sum(m.status == ModuleRunState.SKIPPED for m in summary_m.module_executions)
        == 1
    )

    # 5. export_csv_tables=False -> không xuất CSV nhưng vẫn validate JSON & manifest
    no_csv_local = tmp_repo / "configs" / "nocsv.local.yaml"
    no_csv_local.write_text(
        "reporting:\n  export_csv_tables: false\n", encoding="utf-8"
    )
    out_nocsv_rel = "artifacts/reports/step06_nocsv"
    rc_nocsv = cli_eda.main(
        [
            "--config",
            str(cfg_path),
            "--local-config",
            str(no_csv_local),
            "--output-dir",
            out_nocsv_rel,
            "--modules",
            "audio_stats",
        ],
        repo_root=tmp_repo,
    )
    assert rc_nocsv == 0
    capsys.readouterr()
    out_nocsv_dir = tmp_repo / out_nocsv_rel
    assert not (out_nocsv_dir / "tables").exists()
    summary_nc, _, manifest_nc = _verify_published_manifest(out_nocsv_dir)
    assert summary_nc.audio_stats is not None
    assert len(manifest_nc.artifacts) == 2  # eda_summary.json + run_metadata.json

    # Đầu vào & config không bị thay đổi
    assert _snapshot_tree(tmp_repo / "data") == input_before
    assert cfg_path.read_bytes() == cfg_bytes_before


# ---------------------------------------------------------------------------
# A13 · Publisher tamper detection & bảo toàn rollback khi force_overwrite thất bại
# ---------------------------------------------------------------------------


def _build_valid_audio_publish_bundle(
    tmp_repo: Path,
    *,
    run_id: str = "run_20261201T000000Z_12345678",
) -> tuple[EdaSummaryReport, RunMetadata, dict[str, pd.DataFrame], dict[str, Any]]:
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    b1 = _write_pcm_wav(raw_dir / "audio/pub1.wav", duration_sec=2.0)
    b2 = _write_pcm_wav(raw_dir / "audio/pub2.wav", duration_sec=4.0)
    b3 = _write_pcm_wav(raw_dir / "audio/pub3.wav", duration_sec=6.0)
    recs = [
        _make_audio_record(
            1, audio_rel_path="audio/pub1.wav", audio_bytes=b1, original_text="a b"
        ),
        _make_audio_record(
            2, audio_rel_path="audio/pub2.wav", audio_bytes=b2, original_text="a b c d"
        ),
        _make_audio_record(
            3,
            audio_rel_path="audio/pub3.wav",
            audio_bytes=b3,
            original_text="a b c d e f",
        ),
    ]
    corpus = _build_corpus(recs)
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    out = analyze_audio_stats(corpus, cfg, repo_root=tmp_repo)
    assert out.result is not None

    safe_cfg = cfg.to_safe_snapshot()
    cfg_sha = compute_config_snapshot_sha256(safe_cfg)
    mod_execs = []
    for mod in CANONICAL_ANALYSIS_MODULES:
        if mod == "category_audit":
            mod_execs.append(
                ModuleExecutionRecord(
                    module_name=mod,
                    status=ModuleRunState.SKIPPED,
                    duration_sec=None,
                    reason="excluded_by_project_scope",
                )
            )
        elif mod == "audio_stats":
            mod_execs.append(
                ModuleExecutionRecord(
                    module_name=mod,
                    status=ModuleRunState.COMPLETED,
                    duration_sec=0.05,
                    resource_fingerprints=dict(out.resource_fingerprints),
                )
            )
        else:
            mod_execs.append(
                ModuleExecutionRecord(
                    module_name=mod,
                    status=ModuleRunState.NOT_RUN,
                    duration_sec=None,
                    reason="not_selected_for_partial_run",
                )
            )

    summary = EdaSummaryReport(
        eda_schema_version=EDA_SCHEMA_VERSION,
        run_id=run_id,
        technical_status=TechnicalStatus.PARTIAL,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=False,
        input_fingerprints=corpus.input_fingerprints,
        safe_config=safe_cfg,
        module_executions=mod_execs,
        audio_stats=out.result,
        warnings=list(out.warnings),
    )
    now = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    meta = RunMetadata(
        run_id=run_id,
        started_at_utc=now,
        completed_at_utc=now,
        eda_pipeline_version=EDA_PIPELINE_VERSION,
        eda_schema_version=EDA_SCHEMA_VERSION,
        seed=cfg.seed,
        input_fingerprints=corpus.input_fingerprints,
        safe_config=safe_cfg,
        config_snapshot_sha256=cfg_sha,
        module_executions=mod_execs,
    )
    tables = {
        "audio_summary": out.audio_summary_df.copy(),
        "audio_correlations": out.audio_correlations_df.copy(),
    }
    schemas = {
        "audio_summary": get_canonical_public_table_schema("audio_summary"),
        "audio_correlations": get_canonical_public_table_schema("audio_correlations"),
    }
    return summary, meta, tables, schemas  # type: ignore[return-value]


def test_a13_publisher_semantic_tamper_guards_and_rollback(tmp_repo: Path) -> None:
    """A13: Từ chối mọi mâu thuẫn CSV/JSON trong report.py và bảo toàn bytes cũ khi force_overwrite lỗi."""
    summary, meta, tables, schemas = _build_valid_audio_publish_bundle(tmp_repo)
    target_rel = "artifacts/reports/a13_audio"
    target_dir = tmp_repo / target_rel

    # Publish bản hợp lệ ban đầu
    publish_partial_outputs(
        summary=summary,
        run_metadata=meta,
        tables=tables,
        manual_review_tables={},
        output_dir=target_rel,
        repo_root=tmp_repo,
        table_schemas=schemas,
    )
    baseline_snapshot = _snapshot_tree(target_dir)

    def _expect_reject(
        s_mod: EdaSummaryReport,
        m_mod: RunMetadata,
        t_mod: dict[str, pd.DataFrame],
        sc_mod: dict[str, Any],
    ) -> None:
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary=s_mod,
                run_metadata=m_mod,
                tables=t_mod,
                manual_review_tables={},
                output_dir=target_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
                table_schemas=sc_mod,
            )
        # Bản cũ trên đĩa phải được bảo toàn 100% từng byte
        assert _snapshot_tree(target_dir) == baseline_snapshot

    # 1. Thiếu một bảng bắt buộc
    _expect_reject(
        summary,
        meta,
        {"audio_summary": tables["audio_summary"].copy()},
        {"audio_summary": schemas["audio_summary"]},
    )

    # 2. Lặp row_no
    df_dup_row = tables["audio_summary"].copy()
    df_dup_row.loc[1, "row_no"] = 1
    _expect_reject(summary, meta, {**tables, "audio_summary": df_dup_row}, schemas)

    # 3. Sửa WPM sai công thức
    df_bad_wpm = tables["audio_summary"].copy()
    df_bad_wpm.loc[0, "words_per_minute"] = 999.0
    _expect_reject(summary, meta, {**tables, "audio_summary": df_bad_wpm}, schemas)

    # 4. Sửa n_pairs trong audio_correlations.csv
    df_bad_np = tables["audio_correlations"].copy()
    df_bad_np.loc[0, "n_pairs"] = 99
    _expect_reject(summary, meta, {**tables, "audio_correlations": df_bad_np}, schemas)

    # 5. Sửa p_value
    df_bad_p = tables["audio_correlations"].copy()
    df_bad_p.loc[0, "p_value"] = 0.75
    _expect_reject(summary, meta, {**tables, "audio_correlations": df_bad_p}, schemas)

    # 6. Sửa hệ số tương quan word
    df_bad_wc = tables["audio_correlations"].copy()
    df_bad_wc.loc[2, "coefficient"] = 0.123
    _expect_reject(summary, meta, {**tables, "audio_correlations": df_bad_wc}, schemas)

    # 7. Sửa bộ đếm JSON
    assert summary.audio_stats is not None
    bad_s_cnt = summary.model_copy(
        update={
            "audio_stats": summary.audio_stats.model_copy(
                update={"probed_success_count": 2, "probed_error_count": 1}
            )
        }
    )
    _expect_reject(bad_s_cnt, meta, tables, schemas)

    # 8. Sai fallback_used khi probe_backend == "mutagen"
    df_bad_fb = tables["audio_summary"].copy()
    df_bad_fb.loc[0, "fallback_used"] = True
    _expect_reject(summary, meta, {**tables, "audio_summary": df_bad_fb}, schemas)

    # 9. Duration âm
    df_neg_d = tables["audio_summary"].copy()
    df_neg_d.loc[0, "duration_sec"] = -1.0
    _expect_reject(summary, meta, {**tables, "audio_summary": df_neg_d}, schemas)

    # 10. Tráo char_count_original & word_count_original
    df_swap_cw = tables["audio_summary"].copy()
    c0 = df_swap_cw.loc[0, "char_count_original"]
    w0 = df_swap_cw.loc[0, "word_count_original"]
    df_swap_cw.loc[0, "char_count_original"] = w0
    df_swap_cw.loc[0, "word_count_original"] = c0
    _expect_reject(summary, meta, {**tables, "audio_summary": df_swap_cw}, schemas)

    # 11. Sửa JSON pearson_duration_char_r
    bad_s_corr = summary.model_copy(
        update={
            "audio_stats": summary.audio_stats.model_copy(
                update={"pearson_duration_char_r": -0.5}
            )
        }
    )
    _expect_reject(bad_s_corr, meta, tables, schemas)

    # 12. Phát bảng audio khi module not_run
    not_run_execs = [
        ModuleExecutionRecord(
            module_name=m.module_name,
            status=ModuleRunState.NOT_RUN
            if m.module_name == "audio_stats"
            else m.status,
            duration_sec=None if m.module_name == "audio_stats" else m.duration_sec,
            reason="not_selected_for_partial_run"
            if m.module_name == "audio_stats"
            else m.reason,
        )
        for m in summary.module_executions
    ]
    bad_s_notrun = summary.model_copy(
        update={"module_executions": not_run_execs, "audio_stats": None}
    )
    bad_m_notrun = meta.model_copy(update={"module_executions": not_run_execs})
    _expect_reject(bad_s_notrun, bad_m_notrun, tables, schemas)


# ---------------------------------------------------------------------------
# A14 · Bảo vệ PII / secret leak & không false-positive với mã hợp lệ
# ---------------------------------------------------------------------------


def test_a14_no_pii_or_raw_error_leak_and_valid_codes_allowed(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """A14: Chuỗi nhạy cảm trong path/title/text/stderr/exception không lọt ra artifact hay CLI."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    secret_file_tag = "SECRET_FILENAME_TOKEN_9911"
    secret_title = "SECRET_TITLE_XYZ_8822 error mp3"
    secret_text = "SECRET_TRANSCRIPT_BODY_7733 error success"
    secret_stderr = "SECRET_FFPROBE_STDERR_6644"
    secret_exc = "SECRET_MUTAGEN_EXC_5555"
    secret_codec = "SECRET_CODEC_TAG_4444"
    secret_media_tag = "SECRET_MEDIA_TAG_3333"

    wav_ok_rel = "audio/ok_clean.wav"
    wav_bad_rel = f"audio/{secret_file_tag}.wav"
    b_ok = _write_pcm_wav(raw_dir / wav_ok_rel, duration_sec=2.0)
    (raw_dir / wav_bad_rel).write_bytes(b"not a real audio")

    r_ok = _make_audio_record(
        1, audio_rel_path=wav_ok_rel, audio_bytes=b_ok, original_text=secret_text
    ).model_copy(update={"title": secret_title})
    r_bad = _make_audio_record(
        2,
        audio_rel_path=wav_bad_rel,
        audio_bytes=len(b"not a real audio"),
        original_text="van ban thu hai",
    )

    import mutagen as real_mutagen
    from mutagen import MutagenError

    def _custom_mutagen_file(path: str) -> Any:
        if secret_file_tag in str(path):
            raise MutagenError(secret_exc)
        real_obj = real_mutagen.File(path)
        return SimpleNamespace(
            info=SimpleNamespace(
                length=real_obj.info.length,
                sample_rate=real_obj.info.sample_rate,
                bitrate=real_obj.info.bitrate,
                codec=secret_codec,
            ),
            tags={"TIT2": secret_media_tag},
        )

    monkeypatch.setattr(
        audio_mod,
        "_import_mutagen",
        lambda: (types.SimpleNamespace(File=_custom_mutagen_file), MutagenError),
    )
    monkeypatch.setattr(audio_mod.shutil, "which", lambda _name: "ffprobe")
    monkeypatch.setattr(
        audio_mod.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 1, stdout=b"", stderr=secret_stderr.encode("utf-8")
        ),
    )

    publish_phase02_outputs(tmp_repo, [r_ok, r_bad])
    out_rel = "artifacts/reports/a14_privacy"
    rc = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--output-dir",
            out_rel,
            "--modules",
            "audio_stats",
        ],
        repo_root=tmp_repo,
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err

    out_dir = tmp_repo / out_rel
    all_texts = [captured.out, captured.err]
    for p in sorted(out_dir.rglob("*")):
        if p.is_file():
            all_texts.append(p.read_text(encoding="utf-8"))
    joined = "\n".join(all_texts)

    for forbidden in (
        secret_file_tag,
        secret_title,
        secret_text,
        secret_stderr,
        secret_exc,
        secret_codec,
        secret_media_tag,
        r_ok.record_id,
        r_bad.record_id,
        r_ok.local_key,
        r_bad.local_key,
    ):
        assert forbidden not in joined


# ---------------------------------------------------------------------------
# A15 · Tính tất định khi đảo thứ tự input & nhạy theo cấu hình
# ---------------------------------------------------------------------------


def test_a15_order_invariance_repeatability_and_config_sensitivity(
    tmp_repo: Path,
) -> None:
    """A15: Đảo thứ tự input cho hai bảng y hệt; đổi min_valid_duration_sec và outlier_iqr_factor phản ánh đúng."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    durs = [0.8, 1.5, 2.0, 2.0, 2.0, 2.0, 10.0]
    recs = []
    for i, dur in enumerate(durs, start=1):
        rel = f"audio/det_{i}.wav"
        b = _write_pcm_wav(raw_dir / rel, duration_sec=dur)
        recs.append(
            _make_audio_record(
                i,
                audio_rel_path=rel,
                audio_bytes=b,
                original_text=" ".join(["tu"] * (i * 2)),
            )
        )

    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    out_a = analyze_audio_stats(_build_corpus(recs), cfg, repo_root=tmp_repo)
    out_b = analyze_audio_stats(
        _build_corpus(list(reversed(recs))), cfg, repo_root=tmp_repo
    )

    assert out_a.result == out_b.result
    assert out_a.resource_fingerprints == out_b.resource_fingerprints
    pd.testing.assert_frame_equal(out_a.audio_summary_df, out_b.audio_summary_df)
    pd.testing.assert_frame_equal(
        out_a.audio_correlations_df, out_b.audio_correlations_df
    )

    # Đổi min_valid_duration_sec từ 1.0 -> 0.5 thì bản ghi 0.8s trở thành đủ điều kiện ghép cặp
    cfg_dmin = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={"audio_analysis": {"min_valid_duration_sec": 0.5}},
        repo_root=tmp_repo,
    )
    out_dmin = analyze_audio_stats(_build_corpus(recs), cfg_dmin, repo_root=tmp_repo)
    assert out_a.result is not None and out_dmin.result is not None
    assert out_a.result.wpm_original_stats is not None
    assert out_dmin.result.wpm_original_stats is not None
    assert (
        out_dmin.result.wpm_original_stats.count
        == out_a.result.wpm_original_stats.count + 1
    )

    # Đổi outlier_iqr_factor với [1, 2, 3, 4, 7] -> k=1.5 không outlier, k=1.0 có 1 outlier
    recs_iqr = []
    for i, dur in enumerate([1.0, 2.0, 3.0, 4.0, 7.0], start=1):
        rel = f"audio/iqr_{i}.wav"
        b = _write_pcm_wav(raw_dir / rel, duration_sec=dur)
        recs_iqr.append(
            _make_audio_record(
                100 + i,
                audio_rel_path=rel,
                audio_bytes=b,
                original_text=None,
                original_usable=False,
            )
        )
    out_k15 = analyze_audio_stats(_build_corpus(recs_iqr), cfg, repo_root=tmp_repo)
    cfg_k10 = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={"audio_analysis": {"outlier_iqr_factor": 1.0}},
        repo_root=tmp_repo,
    )
    out_k10 = analyze_audio_stats(_build_corpus(recs_iqr), cfg_k10, repo_root=tmp_repo)
    assert out_k15.result is not None and out_k10.result is not None
    assert out_k15.result.outlier_count == 0
    assert out_k10.result.outlier_count == 1


# ---------------------------------------------------------------------------
# A16 · Kiểm chứng hồi quy Step 05 & dọn sạch PyVi trong sys.modules
# ---------------------------------------------------------------------------


def test_a16_pyvi_teardown_leaves_sys_modules_clean(
    tmp_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A16: Sau khi test Rev 03 chạy (kể cả khi pyvi ban đầu chưa import), sys.modules không còn pyvi giả."""
    from tests.analysis.test_token_analysis import (
        test_rev03_pyvi_submodule_fresh_process_token_analysis_and_cli,
    )

    saved_pyvi = {
        k: sys.modules.pop(k)
        for k in list(sys.modules)
        if k == "pyvi" or k.startswith("pyvi.")
    }
    try:
        assert "pyvi" not in sys.modules
        sub_tmp = tmp_path / "rev03_sub"
        sub_tmp.mkdir()
        test_rev03_pyvi_submodule_fresh_process_token_analysis_and_cli(
            tmp_repo=tmp_repo,
            tmp_path=sub_tmp,
            monkeypatch=monkeypatch,
            publish_phase02_outputs=publish_phase02_outputs,
            capsys=capsys,
        )
        # Sau khi test chạy xong (ngay cả trước pytest monkeypatch finalizer), không được sót pyvi: None
        assert sys.modules.get("pyvi", "ABSENT") is not None
        leaked = [k for k in sys.modules if k == "pyvi" or k.startswith("pyvi.")]
        assert leaked == []
    finally:
        for k in list(sys.modules):
            if k == "pyvi" or k.startswith("pyvi."):
                sys.modules.pop(k, None)
        sys.modules.update(saved_pyvi)


# ---------------------------------------------------------------------------
# Ca tích hợp tối thiểu 8 bản ghi synthetic chuẩn nghiệm thu
# ---------------------------------------------------------------------------


def test_eight_record_acceptance_suite_end_to_end(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Ca tích hợp 8 bản ghi synthetic khớp kỳ vọng Section 5 và đọc lại toàn bộ JSON/CSV/manifest."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    audio_dir = raw_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    b3 = _write_pcm_wav(audio_dir / "row3_2s.wav", duration_sec=2.0)
    b4 = _write_pcm_wav(audio_dir / "row4_5s.wav", duration_sec=5.0)
    b5 = _write_pcm_wav(audio_dir / "row5_05s.wav", duration_sec=0.5)
    (audio_dir / "row6_4s_fallback.wav").write_bytes(b"FAKE_MP3_NEEDS_FFPROBE")
    b6 = (audio_dir / "row6_4s_fallback.wav").stat().st_size
    b7 = _write_pcm_wav(audio_dir / "row7_3s_edited_only.wav", duration_sec=3.0)
    (audio_dir / "row8_0s_invalid.wav").write_bytes(b"FAKE_ZERO_LEN")
    b8 = (audio_dir / "row8_0s_invalid.wav").stat().st_size

    txt_4w_16c = "mot hai ba bonn!"  # 4 words, 16 chars
    txt_10w_40c = "a b c d e f g h iiiiiiiiii jjjjjjjjjjjjj"  # 10 words, 40 chars
    txt_8w_32c = "a b c d e f ggggggggg hhhhhhhhhh"  # 8 words, 32 chars
    assert len(txt_4w_16c) == 16 and len(txt_4w_16c.split()) == 4
    assert len(txt_10w_40c) == 40 and len(txt_10w_40c.split()) == 10
    assert len(txt_8w_32c) == 32 and len(txt_8w_32c.split()) == 8

    records = [
        # 1: Không có audio
        _make_audio_record(1, has_audio=False, original_text="ban tin khong co audio"),
        # 2: Có audio nhưng không đạt integrity
        _make_audio_record(
            2,
            has_audio=True,
            audio_file_exists=True,
            audio_integrity_passed=False,
            audio_rel_path="audio/row2_bad_sha.wav",
            original_text="ban tin loi sha256",
        ),
        # 3: WAV 2s, 4w, 16c -> WPM=120, CPS=8
        _make_audio_record(
            3,
            audio_rel_path="audio/row3_2s.wav",
            audio_bytes=b3,
            original_text=txt_4w_16c,
        ),
        # 4: WAV 5s, 10w, 40c -> WPM=120, CPS=8
        _make_audio_record(
            4,
            audio_rel_path="audio/row4_5s.wav",
            audio_bytes=b4,
            original_text=txt_10w_40c,
        ),
        # 5: WAV 0.5s -> too_short_for_rate
        _make_audio_record(
            5,
            audio_rel_path="audio/row5_05s.wav",
            audio_bytes=b5,
            original_text="tin ngan",
        ),
        # 6: Mutagen lỗi, ffprobe đọc được 4s, 8w, 32c -> fallback, WPM=120, CPS=8
        _make_audio_record(
            6,
            audio_rel_path="audio/row6_4s_fallback.wav",
            audio_bytes=b6,
            original_text=txt_8w_32c,
        ),
        # 7: WAV 3s, chỉ có edited
        _make_audio_record(
            7,
            audio_rel_path="audio/row7_3s_edited_only.wav",
            audio_bytes=b7,
            original_text=None,
            edited_text="Chi co ban bien tap hop le",
            original_usable=False,
            edited_usable=True,
        ),
        # 8: Mutagen và ffprobe đều trả 0 -> error invalid_duration
        _make_audio_record(
            8,
            audio_rel_path="audio/row8_0s_invalid.wav",
            audio_bytes=b8,
            original_text="ban tin thoi luong khong",
        ),
    ]

    import mutagen as real_mutagen
    from mutagen import MutagenError

    def _custom_mutagen_file(path: str) -> Any:
        name = Path(path).name
        if name == "row6_4s_fallback.wav":
            raise MutagenError("corrupt header")
        if name == "row8_0s_invalid.wav":
            return SimpleNamespace(info=SimpleNamespace(length=0.0))
        return real_mutagen.File(path)

    monkeypatch.setattr(
        audio_mod,
        "_import_mutagen",
        lambda: (types.SimpleNamespace(File=_custom_mutagen_file), MutagenError),
    )
    monkeypatch.setattr(audio_mod.shutil, "which", lambda _name: "ffprobe")

    def _custom_ffprobe(
        cmd: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[bytes]:
        target_name = Path(cmd[-1]).name
        if target_name == "row6_4s_fallback.wav":
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_ffprobe_json_bytes(
                    streams=[{"codec_type": "audio", "duration": "4.0"}],
                    format_duration="4.0",
                ),
                stderr=b"",
            )
        if target_name == "row8_0s_invalid.wav":
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_ffprobe_json_bytes(
                    streams=[{"codec_type": "audio", "duration": "0.0"}],
                    format_duration="0.0",
                ),
                stderr=b"",
            )
        raise AssertionError(f"Unexpected ffprobe call for {target_name}")

    monkeypatch.setattr(audio_mod.subprocess, "run", _custom_ffprobe)

    publish_phase02_outputs(tmp_repo, records)
    out_rel = "artifacts/reports/eda_step06_eight_records"
    rc = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--output-dir",
            out_rel,
            "--modules",
            "audio_stats",
        ],
        repo_root=tmp_repo,
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err

    out_dir = tmp_repo / out_rel
    summary, meta, manifest = _verify_published_manifest(out_dir)
    res = summary.audio_stats
    assert res is not None

    assert res.eligible_audio_count == 6
    assert res.missing_or_ineligible_count == 2
    assert res.probed_success_count == 5
    assert res.probed_error_count == 1
    assert res.fallback_ffprobe_count == 1
    assert res.invalid_duration_count == 1

    assert res.duration_sec_stats is not None
    assert res.duration_sec_stats.count == 5
    assert res.duration_sec_stats.mean == pytest.approx(2.9, abs=1e-6)
    assert res.duration_sec_stats.p50 == pytest.approx(3.0, abs=1e-6)

    assert res.wpm_original_stats is not None
    assert res.wpm_original_stats.count == 3
    assert res.wpm_original_stats.mean == pytest.approx(120.0, abs=1e-6)
    assert res.cps_original_stats is not None
    assert res.cps_original_stats.count == 3
    assert res.cps_original_stats.mean == pytest.approx(8.0, abs=1e-6)

    assert res.pearson_duration_char_r == pytest.approx(1.0, abs=1e-6)
    assert res.spearman_duration_char_rho == pytest.approx(1.0, abs=1e-6)

    summary_df = pd.read_csv(out_dir / "tables" / "audio_summary.csv")
    corr_df = pd.read_csv(out_dir / "tables" / "audio_correlations.csv")
    assert len(summary_df) == 8
    assert tuple(summary_df.columns) == AUDIO_SUMMARY_COLUMNS
    assert len(corr_df) == 4
    assert tuple(corr_df.columns) == AUDIO_CORRELATIONS_COLUMNS
    assert [
        tuple(r) for r in corr_df[["text_metric", "method"]].itertuples(index=False)
    ] == list(AUDIO_CORRELATION_KEY_ORDER)

    for _, crow in corr_df.iterrows():
        assert int(crow["n_pairs"]) == 3
        assert float(crow["coefficient"]) == pytest.approx(1.0, abs=1e-6)

    # Kiểm tra độ phủ S/N = 62.5%, S/E = 5/6
    n_total = len(summary_df)
    s_count = int((summary_df["probe_status"] == "success").sum())
    e_count = int(summary_df["eligible"].sum())
    assert s_count / n_total == pytest.approx(0.625)
    assert s_count / e_count == pytest.approx(5.0 / 6.0)
    assert (
        summary_df.set_index("row_no").loc[8, "probe_error_code"] == "invalid_duration"
    )
    assert bool(summary_df.set_index("row_no").loc[6, "fallback_used"]) is True
    assert pd.isna(summary_df.set_index("row_no").loc[1, "too_short_for_rate"])
    assert pd.isna(summary_df.set_index("row_no").loc[1, "duration_outlier"])
    assert bool(summary_df.set_index("row_no").loc[1, "any_outlier"]) is False

    # In-RAM row lookup matches record_id
    loaded = load_verified_corpus(
        load_analysis_config(
            tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
        ),
        repo_root=tmp_repo,
    )
    row_map = build_audio_row_index_map(loaded)
    assert len(row_map) == 8
    assert row_map[1] == make_record_id(_hex_key(1))
    assert row_map[8] == make_record_id(_hex_key(8))
    assert meta.run_id == summary.run_id == manifest.run_id


# ---------------------------------------------------------------------------
# Revision 01 · Regression tests (P0 FFprobe JSON/streams + P1 fallback/paths/publisher)
# ---------------------------------------------------------------------------


def _ffprobe_json_bytes(
    *,
    streams: list[dict[str, Any]] | None = None,
    format_duration: Any = "missing",
    pretty: bool = False,
) -> bytes:
    payload: dict[str, Any] = {}
    if streams is not None:
        payload["streams"] = streams
    if format_duration != "missing":
        payload["format"] = {"duration": format_duration}
    return json.dumps(payload, indent=2 if pretty else None).encode("utf-8") + b"\n"


def _sync_audio_bundle_safe_config(
    summary: EdaSummaryReport,
    meta: RunMetadata,
    *,
    use_mutagen: bool | None = None,
    use_ffprobe_fallback: bool | None = None,
    export_csv_tables: bool | None = None,
) -> tuple[EdaSummaryReport, RunMetadata]:
    updates: dict[str, Any] = {}
    if use_mutagen is not None:
        updates["use_mutagen"] = use_mutagen
    if use_ffprobe_fallback is not None:
        updates["use_ffprobe_fallback"] = use_ffprobe_fallback
    if export_csv_tables is not None:
        updates["export_csv_tables"] = export_csv_tables
    new_safe = summary.safe_config.model_copy(update=updates)
    new_sha = compute_config_snapshot_sha256(new_safe)
    return (
        summary.model_copy(update={"safe_config": new_safe}),
        meta.model_copy(
            update={"safe_config": new_safe, "config_snapshot_sha256": new_sha}
        ),
    )


def test_rev01_p0_ffprobe_audio_stream_verification_and_duration_selection(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Rev01 P0: Xác minh codec_type=audio, chọn đúng stream duration, từ chối video-only và JSON lỗi."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    audio_dir = raw_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    b_wav = _write_pcm_wav(audio_dir / "case_wav_2s.wav", duration_sec=2.0)
    (audio_dir / "case_video_only.webm").write_bytes(b"WEBM_VIDEO_ONLY")
    b_webm = (audio_dir / "case_video_only.webm").stat().st_size
    (audio_dir / "case_mixed_av.mp4").write_bytes(b"MP4_VIDEO_AND_AUDIO")
    b_mp4 = (audio_dir / "case_mixed_av.mp4").stat().st_size

    txt = "xin chao ban"  # 3 words, 12 chars -> at 2s: 90 WPM, 6 CPS
    assert len(txt) == 12 and len(txt.split()) == 3

    recs = [
        _make_audio_record(
            1,
            audio_rel_path="audio/case_wav_2s.wav",
            audio_bytes=b_wav,
            original_text=txt,
        ),
        _make_audio_record(
            2,
            audio_rel_path="audio/case_video_only.webm",
            audio_bytes=b_webm,
            original_text=txt,
        ),
        _make_audio_record(
            3,
            audio_rel_path="audio/case_mixed_av.mp4",
            audio_bytes=b_mp4,
            original_text=txt,
        ),
    ]
    publish_phase02_outputs(tmp_repo, recs)

    cfg_local = tmp_repo / "configs" / "rev01_ffprobe_only.local.yaml"
    cfg_local.write_text(
        "audio_analysis:\n  use_mutagen: false\n  use_ffprobe_fallback: true\n",
        encoding="utf-8",
    )

    seen_invocations: list[tuple[list[str], dict[str, Any]]] = []

    def _mock_ffprobe_cli(
        cmd: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[bytes]:
        seen_invocations.append((list(cmd), dict(kwargs)))
        name = Path(cmd[-1]).name
        if name == "case_wav_2s.wav":
            out_b = _ffprobe_json_bytes(
                streams=[{"codec_type": "audio", "duration": "2.0"}],
                format_duration="2.0",
            )
        elif name == "case_video_only.webm":
            out_b = _ffprobe_json_bytes(
                streams=[{"codec_type": "video", "duration": "4.0"}],
                format_duration="4.0",
            )
        elif name == "case_mixed_av.mp4":
            out_b = _ffprobe_json_bytes(
                streams=[
                    {"codec_type": "video", "duration": "4.0"},
                    {"codec_type": "audio", "duration": "2.0"},
                ],
                format_duration="4.0",
            )
        else:
            raise AssertionError(f"Unexpected target: {name}")
        return subprocess.CompletedProcess(cmd, 0, stdout=out_b, stderr=b"")

    monkeypatch.setattr(audio_mod.shutil, "which", lambda _n: "C:/bin/ffprobe.exe")
    monkeypatch.setattr(audio_mod.subprocess, "run", _mock_ffprobe_cli)

    out_rel = "artifacts/reports/rev01_p0_table"
    rc = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--local-config",
            str(cfg_local),
            "--output-dir",
            out_rel,
            "--modules",
            "audio_stats",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc == 0

    assert len(seen_invocations) == 3
    for cmd_arg, kw in seen_invocations:
        assert cmd_arg[:-1] == [
            "C:/bin/ffprobe.exe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-show_entries",
            "stream=codec_type,duration:format=duration",
            "-of",
            "json",
        ]
        assert kw["shell"] is False
        assert kw["stdin"] == subprocess.DEVNULL
        assert kw["capture_output"] is True
        assert not kw.get("text")
        assert not kw.get("encoding")

    summary, _, _ = _verify_published_manifest(tmp_repo / out_rel)
    assert summary.audio_stats is not None
    assert summary.audio_stats.eligible_audio_count == 3
    assert summary.audio_stats.probed_success_count == 2
    assert summary.audio_stats.probed_error_count == 1
    assert summary.audio_stats.fallback_ffprobe_count == 0
    assert summary.audio_stats.wpm_original_stats is not None
    assert summary.audio_stats.wpm_original_stats.count == 2
    assert summary.audio_stats.cps_original_stats is not None
    assert summary.audio_stats.cps_original_stats.count == 2

    df = pd.read_csv(tmp_repo / out_rel / "tables" / "audio_summary.csv").set_index(
        "row_no"
    )
    assert df.loc[1, "probe_status"] == "success"
    assert float(df.loc[1, "duration_sec"]) == pytest.approx(2.0)
    assert float(df.loc[1, "words_per_minute"]) == pytest.approx(90.0)
    assert float(df.loc[1, "chars_per_second"]) == pytest.approx(6.0)

    assert df.loc[2, "probe_status"] == "error"
    assert df.loc[2, "probe_error_code"] == "no_audio_stream"
    assert df.loc[2, "ffprobe_error_code"] == "no_audio_stream"
    assert pd.isna(df.loc[2, "duration_sec"])
    assert pd.isna(df.loc[2, "words_per_minute"])
    assert pd.isna(df.loc[2, "chars_per_second"])

    assert df.loc[3, "probe_status"] == "success"
    assert float(df.loc[3, "duration_sec"]) == pytest.approx(2.0)
    assert float(df.loc[3, "words_per_minute"]) == pytest.approx(90.0)
    assert float(df.loc[3, "chars_per_second"]) == pytest.approx(6.0)

    # Edge cases trực tiếp qua probe_audio_file
    probe_target = audio_dir / "case_wav_2s.wav"

    def _run_json(
        payload_bytes: bytes,
    ) -> AudioProbeRecord:
        monkeypatch.setattr(
            audio_mod.subprocess,
            "run",
            lambda c, **kw: subprocess.CompletedProcess(
                c, 0, stdout=payload_bytes, stderr=b""
            ),
        )
        return probe_audio_file(
            probe_target,
            use_mutagen=False,
            use_ffprobe_fallback=True,
            ffprobe_executable="ffprobe",
            _ffprobe_checked=True,
        )

    # Multi-audio-stream: chọn stream audio đầu tiên theo thứ tự file
    r_multi = _run_json(
        _ffprobe_json_bytes(
            streams=[
                {"codec_type": "audio", "duration": "2.25"},
                {"codec_type": "audio", "duration": "5.75"},
            ],
            format_duration="6.0",
        )
    )
    assert r_multi.probe_status == "success"
    assert r_multi.duration_sec == pytest.approx(2.25)

    # Một luồng thuần audio nhưng stream.duration thiếu/N/A -> fallback format.duration
    r_single_na = _run_json(
        _ffprobe_json_bytes(
            streams=[{"codec_type": "audio", "duration": "N/A"}],
            format_duration="2.5",
        )
    )
    assert r_single_na.probe_status == "success"
    assert r_single_na.duration_sec == pytest.approx(2.5)

    # Mixed container (video + audio) mà stream audio thiếu duration -> KHÔNG đoán từ container
    r_mixed_na = _run_json(
        _ffprobe_json_bytes(
            streams=[
                {"codec_type": "video", "duration": "4.0"},
                {"codec_type": "audio", "duration": "N/A"},
            ],
            format_duration="4.0",
        )
    )
    assert r_mixed_na.probe_status == "error"
    assert r_mixed_na.ffprobe_error_code == "audio_duration_unavailable"

    # JSON nhiều dòng hợp lệ vẫn parse được + audio im lặng hợp lệ
    r_pretty = _run_json(
        _ffprobe_json_bytes(
            streams=[{"codec_type": "audio", "duration": 2.0}],
            format_duration=2.0,
            pretty=True,
        )
    )
    assert r_pretty.probe_status == "success"
    assert r_pretty.duration_sec == pytest.approx(2.0)

    # Các dạng phản hồi lỗi cấu trúc/giá trị
    bad_payloads: list[tuple[bytes, str]] = [
        (b"   \n\t", "ffprobe_empty_output"),
        (_ffprobe_json_bytes(streams=[], format_duration="4.0"), "no_audio_stream"),
        (b"{not json", "ffprobe_invalid_json"),
        (b'{"streams":[]}{"streams":[]}', "ffprobe_invalid_json"),
        (b"[]", "ffprobe_invalid_json"),
        (b'{"format":{"duration":"2.0"}}', "ffprobe_invalid_json"),
        (b'{"streams":"bad"}', "ffprobe_invalid_json"),
        (
            _ffprobe_json_bytes(streams=[{"codec_type": "audio", "duration": True}]),
            "invalid_duration",
        ),
        (
            _ffprobe_json_bytes(streams=[{"codec_type": "audio", "duration": "0"}]),
            "invalid_duration",
        ),
        (
            _ffprobe_json_bytes(streams=[{"codec_type": "audio", "duration": "-2.5"}]),
            "invalid_duration",
        ),
        (
            _ffprobe_json_bytes(streams=[{"codec_type": "audio", "duration": "nan"}]),
            "invalid_duration",
        ),
        (
            _ffprobe_json_bytes(streams=[{"codec_type": "audio", "duration": "inf"}]),
            "invalid_duration",
        ),
        (
            _ffprobe_json_bytes(streams=[{"codec_type": "audio", "duration": "abc"}]),
            "ffprobe_parse_error",
        ),
    ]
    for payload_b, expected_code in bad_payloads:
        bad_r = _run_json(payload_b)
        assert bad_r.probe_status == "error"
        assert bad_r.ffprobe_error_code == expected_code

    # Mutagen unrecognized + FFprobe video-only -> ưu tiên no_audio_stream làm lỗi cuối
    monkeypatch.setattr(
        audio_mod,
        "_import_mutagen",
        lambda: (types.SimpleNamespace(File=lambda _p: None), Exception),
    )
    monkeypatch.setattr(
        audio_mod.subprocess,
        "run",
        lambda c, **kw: subprocess.CompletedProcess(
            c,
            0,
            stdout=_ffprobe_json_bytes(
                streams=[{"codec_type": "video", "duration": "4.0"}],
                format_duration="4.0",
            ),
            stderr=b"",
        ),
    )
    r_prio = probe_audio_file(
        audio_dir / "case_video_only.webm",
        use_mutagen=True,
        use_ffprobe_fallback=True,
        ffprobe_executable="ffprobe",
        _ffprobe_checked=True,
    )
    assert r_prio.probe_status == "error"
    assert r_prio.mutagen_error_code == "mutagen_unrecognized_format"
    assert r_prio.ffprobe_error_code == "no_audio_stream"
    assert r_prio.probe_error_code == "no_audio_stream"


def test_rev01_p0_ffprobe_bytes_decoding_bad_stderr_and_bad_stdout(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rev01 P0: stderr byte lỗi không làm sập JSON stdout; stdout byte lỗi chỉ hỏng 1 bản ghi."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    audio_dir = raw_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    b1 = _write_pcm_wav(audio_dir / "bad_bytes.wav", duration_sec=2.0)
    b2 = _write_pcm_wav(audio_dir / "good_bytes.wav", duration_sec=3.0)

    monkeypatch.setattr(audio_mod.shutil, "which", lambda _n: "ffprobe")

    def _run_bytes(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        assert not kwargs.get("text")
        name = Path(cmd[-1]).name
        if name == "bad_bytes.wav":
            return subprocess.CompletedProcess(
                cmd, 0, stdout=b"\xff\xfe\x80BAD_UTF8", stderr=b"\xff\xfeSECRET_STDERR"
            )
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=_ffprobe_json_bytes(
                streams=[{"codec_type": "audio", "duration": "3.0"}],
                format_duration="3.0",
            ),
            stderr=b"\xff\xfe\x80IGNORED_BAD_STDERR",
        )

    monkeypatch.setattr(audio_mod.subprocess, "run", _run_bytes)
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "audio_analysis": {"use_mutagen": False, "use_ffprobe_fallback": True}
        },
        repo_root=tmp_repo,
    )
    recs = [
        _make_audio_record(1, audio_rel_path="audio/bad_bytes.wav", audio_bytes=b1),
        _make_audio_record(2, audio_rel_path="audio/good_bytes.wav", audio_bytes=b2),
    ]
    out = analyze_audio_stats(_build_corpus(recs), cfg, repo_root=tmp_repo)
    assert out.result is not None
    assert out.result.eligible_audio_count == 2
    assert out.result.probed_success_count == 1
    assert out.result.probed_error_count == 1

    df = out.audio_summary_df.set_index("row_no")
    assert df.loc[1, "probe_status"] == "error"
    assert df.loc[1, "probe_error_code"] == "ffprobe_decode_error"
    assert df.loc[2, "probe_status"] == "success"
    assert float(df.loc[2, "duration_sec"]) == pytest.approx(3.0)

    # Nếu helper/mock ném UnicodeDecodeError trực tiếp cũng chuyển thành mã tĩnh, không sập batch
    def _raise_udec(cmd: list[str], **kwargs: Any) -> Any:
        if Path(cmd[-1]).name == "bad_bytes.wav":
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad stderr byte")
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=_ffprobe_json_bytes(
                streams=[{"codec_type": "audio", "duration": "3.0"}]
            ),
            stderr=b"",
        )

    monkeypatch.setattr(audio_mod.subprocess, "run", _raise_udec)
    out2 = analyze_audio_stats(_build_corpus(recs), cfg, repo_root=tmp_repo)
    assert out2.result is not None
    assert out2.result.probed_success_count == 1
    assert out2.result.probed_error_count == 1
    assert (
        out2.audio_summary_df.set_index("row_no").loc[1, "probe_error_code"]
        == "ffprobe_decode_error"
    )


def test_rev01_p0_optional_real_ffmpeg_ffprobe_cli_three_cases(
    tmp_repo: Path,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Rev01 P0 (tích hợp thật tùy chọn): Nếu có ffmpeg + ffprobe, sinh 3 tệp synthetic và chạy CLI."""
    ffprobe_exe = shutil.which("ffprobe")
    ffmpeg_exe = shutil.which("ffmpeg")
    if ffprobe_exe is None or ffmpeg_exe is None:
        pytest.skip(
            "ffmpeg and/or ffprobe binaries are not installed in this environment."
        )

    audio_dir = tmp_repo / "vov_data_collector" / "data" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    wav_p = audio_dir / "real_2s.wav"
    webm_p = audio_dir / "real_4s_video_only.webm"
    mp4_p = audio_dir / "real_4s_vid_2s_aud.mp4"

    subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono",
            "-t",
            "2",
            str(wav_p),
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=4:size=64x64:rate=10",
            "-an",
            str(webm_p),
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=4:size=64x64:rate=10",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono:duration=2",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(mp4_p),
        ],
        check=True,
        capture_output=True,
    )

    txt = "xin chao ban"
    recs = [
        _make_audio_record(
            1,
            audio_rel_path="audio/real_2s.wav",
            audio_bytes=wav_p.stat().st_size,
            original_text=txt,
        ),
        _make_audio_record(
            2,
            audio_rel_path="audio/real_4s_video_only.webm",
            audio_bytes=webm_p.stat().st_size,
            original_text=txt,
        ),
        _make_audio_record(
            3,
            audio_rel_path="audio/real_4s_vid_2s_aud.mp4",
            audio_bytes=mp4_p.stat().st_size,
            original_text=txt,
        ),
    ]
    publish_phase02_outputs(tmp_repo, recs)
    cfg_local = tmp_repo / "configs" / "real_ffprobe.local.yaml"
    cfg_local.write_text(
        "audio_analysis:\n  use_mutagen: false\n  use_ffprobe_fallback: true\n",
        encoding="utf-8",
    )
    out_rel = "artifacts/reports/rev01_real_ffmpeg"
    rc = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--local-config",
            str(cfg_local),
            "--output-dir",
            out_rel,
            "--modules",
            "audio_stats",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc == 0

    df = pd.read_csv(tmp_repo / out_rel / "tables" / "audio_summary.csv").set_index(
        "row_no"
    )
    assert df.loc[1, "probe_status"] == "success"
    assert float(df.loc[1, "duration_sec"]) == pytest.approx(2.0, abs=0.1)
    assert df.loc[2, "probe_status"] == "error"
    assert df.loc[2, "probe_error_code"] == "no_audio_stream"
    assert df.loc[3, "probe_status"] == "success"
    assert float(df.loc[3, "duration_sec"]) == pytest.approx(2.0, abs=0.15)


def test_rev01_p1_mutagen_unavailable_not_counted_as_fallback(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Rev01 P1: Khi use_mutagen=True nhưng import mutagen lỗi, FFprobe cứu thành công KHÔNG đếm fallback."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    recs = []
    for i in (1, 2, 3):
        rel = f"audio/no_mut_{i}.wav"
        b = _write_pcm_wav(raw_dir / rel, duration_sec=float(i + 1))
        recs.append(_make_audio_record(i, audio_rel_path=rel, audio_bytes=b))

    def _missing_mutagen() -> Any:
        raise ImportError("mutagen package absent")

    monkeypatch.setattr(audio_mod, "_import_mutagen", _missing_mutagen)
    monkeypatch.setattr(audio_mod.shutil, "which", lambda _n: "ffprobe")

    def _ffprobe_ok(
        cmd: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[bytes]:
        name = Path(cmd[-1]).name
        idx = int(name.split("_")[-1].split(".")[0])
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=_ffprobe_json_bytes(
                streams=[{"codec_type": "audio", "duration": str(float(idx + 1))}],
                format_duration=str(float(idx + 1)),
            ),
            stderr=b"",
        )

    monkeypatch.setattr(audio_mod.subprocess, "run", _ffprobe_ok)
    publish_phase02_outputs(tmp_repo, recs)

    out_rel = "artifacts/reports/rev01_mutagen_missing"
    rc = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--output-dir",
            out_rel,
            "--modules",
            "audio_stats",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc == 0

    summary, _, _ = _verify_published_manifest(tmp_repo / out_rel)
    assert summary.audio_stats is not None
    assert summary.audio_stats.eligible_audio_count == 3
    assert summary.audio_stats.probed_success_count == 3
    assert summary.audio_stats.fallback_ffprobe_count == 0
    assert "mutagen_not_available" in summary.warnings

    df = pd.read_csv(tmp_repo / out_rel / "tables" / "audio_summary.csv")
    assert list(df["probe_backend"]) == ["ffprobe", "ffprobe", "ffprobe"]
    assert list(df["mutagen_error_code"]) == ["mutagen_unavailable"] * 3
    assert list(df["fallback_used"]) == [False, False, False]

    # Đối chứng: khi Mutagen có cài và gọi File() bị corrupt_header rồi FFprobe đọc được -> MỚI đếm fallback=True
    from mutagen import MutagenError

    monkeypatch.setattr(
        audio_mod,
        "_import_mutagen",
        lambda: (
            types.SimpleNamespace(
                File=lambda _p: (_ for _ in ()).throw(MutagenError("corrupt"))
            ),
            MutagenError,
        ),
    )
    rec_fb = probe_audio_file(
        raw_dir / "audio/no_mut_1.wav",
        use_mutagen=True,
        use_ffprobe_fallback=True,
        ffprobe_executable="ffprobe",
        _ffprobe_checked=True,
    )
    assert rec_fb.probe_status == "success"
    assert rec_fb.mutagen_error_code == "mutagen_corrupt_header"
    assert rec_fb.fallback_used is True


def test_rev01_p1_sanitize_positive_int_meta_rounding_and_overflow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rev01 P1: _sanitize_positive_int_meta không làm tròn về 0 và không sập vì OverflowError."""
    assert audio_mod._sanitize_positive_int_meta(0.2, max_bound=1_000_000) is None
    assert audio_mod._sanitize_positive_int_meta(0.4, max_bound=1_000_000) is None
    assert audio_mod._sanitize_positive_int_meta(0.5, max_bound=1_000_000) is None
    assert audio_mod._sanitize_positive_int_meta(0.6, max_bound=1_000_000) == 1
    assert audio_mod._sanitize_positive_int_meta(10**400, max_bound=1_000_000) is None
    assert audio_mod._sanitize_positive_int_meta(-8000, max_bound=1_000_000) is None
    assert audio_mod._sanitize_positive_int_meta(True, max_bound=1_000_000) is None
    assert (
        audio_mod._sanitize_positive_int_meta(float("nan"), max_bound=1_000_000) is None
    )
    assert audio_mod._sanitize_positive_int_meta(16000.4, max_bound=1_000_000) == 16000

    wav_path = tmp_path / "weird_meta.wav"
    _write_pcm_wav(wav_path, duration_sec=3.0)
    from mutagen import MutagenError

    monkeypatch.setattr(
        audio_mod,
        "_import_mutagen",
        lambda: (
            types.SimpleNamespace(
                File=lambda _p: SimpleNamespace(
                    info=SimpleNamespace(length=3.0, sample_rate=0.2, bitrate=10**400)
                )
            ),
            MutagenError,
        ),
    )
    res = probe_audio_file(wav_path, use_mutagen=True, use_ffprobe_fallback=False)
    assert res.probe_status == "success"
    assert res.duration_sec == pytest.approx(3.0)
    assert res.sample_rate_hz is None
    assert res.bitrate_bps is None


def test_rev01_p1_symlink_loop_isolated_per_file_and_cli_succeeds(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Rev01 P1: Vòng symlink trên 1 file (RuntimeError/ELOOP) chỉ thành error của file đó, CLI vẫn thoát 0."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    audio_dir = raw_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    (audio_dir / "loop.wav").write_bytes(b"LOOP_PLACEHOLDER")
    b_good = _write_pcm_wav(audio_dir / "good.wav", duration_sec=2.0)

    recs = [
        _make_audio_record(
            1, audio_rel_path="audio/loop.wav", audio_bytes=None, original_text="a b"
        ),
        _make_audio_record(
            2, audio_rel_path="audio/good.wav", audio_bytes=b_good, original_text="a b"
        ),
    ]
    publish_phase02_outputs(tmp_repo, recs)

    orig_resolve = audio_mod._resolve_path

    def _mock_resolve_with_loop(p: Path) -> Path:
        if p.name == "loop.wav":
            raise RuntimeError(f"Symlink loop from {p}")
        return orig_resolve(p)

    monkeypatch.setattr(audio_mod, "_resolve_path", _mock_resolve_with_loop)

    out_rel = "artifacts/reports/rev01_symlink_loop"
    rc = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--output-dir",
            out_rel,
            "--modules",
            "audio_stats",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc == 0

    summary, _, _ = _verify_published_manifest(tmp_repo / out_rel)
    assert summary.audio_stats is not None
    assert summary.audio_stats.eligible_audio_count == 2
    assert summary.audio_stats.probed_success_count == 1
    assert summary.audio_stats.probed_error_count == 1

    df = pd.read_csv(tmp_repo / out_rel / "tables" / "audio_summary.csv").set_index(
        "row_no"
    )
    assert df.loc[1, "probe_status"] == "error"
    assert df.loc[1, "probe_error_code"] == "symlink_loop"
    assert pd.isna(df.loc[1, "mutagen_error_code"])
    assert bool(df.loc[1, "ffprobe_attempted"]) is False
    assert pd.isna(df.loc[1, "ffprobe_error_code"])
    assert df.loc[2, "probe_status"] == "success"

    # Kiểm tra OSError(errno.ELOOP) cũng thành symlink_loop
    def _mock_resolve_eloop(p: Path) -> Path:
        if p.name == "loop.wav":
            raise OSError(errno.ELOOP, "Too many levels of symbolic links")
        return orig_resolve(p)

    monkeypatch.setattr(audio_mod, "_resolve_path", _mock_resolve_eloop)
    bad_p, bad_c = audio_mod._validate_and_resolve_audio_path(
        "audio/loop.wav", orig_resolve(raw_dir), expected_bytes=None
    )
    assert bad_p is None and bad_c == "symlink_loop"

    # Lỗi raw_data_dir ở mức config không bao giờ bị nuốt
    monkeypatch.setattr(
        audio_mod,
        "_resolve_path",
        lambda p: (
            (_ for _ in ()).throw(RuntimeError("root loop"))
            if p.name == "data" and p.parent.name == "vov_data_collector"
            else orig_resolve(p)
        ),
    )
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    with pytest.raises(audio_mod.AudioStatsError) as raw_err:
        audio_mod._resolve_safe_raw_data_dir(cfg, tmp_repo)
    assert raw_err.value.error_code == "unsafe_raw_data_dir"


def test_rev01_p1_os_self_symlink_loop_skip_if_forbidden(tmp_repo: Path) -> None:
    """Rev01 P1 (OS symlink): Nếu OS cho phép, tạo self-symlink loop thật và kiểm tra xử lý an toàn."""
    audio_dir = tmp_repo / "vov_data_collector" / "data" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    loop_path = audio_dir / "self_loop.wav"
    try:
        os.symlink("self_loop.wav", loop_path)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"OS does not permit creating symlink in test sandbox: {exc}")

    res_p, err_c = audio_mod._validate_and_resolve_audio_path(
        "audio/self_loop.wav",
        tmp_repo / "vov_data_collector" / "data",
        expected_bytes=None,
    )
    assert res_p is None
    assert err_c in {"symlink_loop", "symlink_escape", "file_not_found", "io_error"}


def test_rev01_p1_publisher_csv_backend_and_range_hardening(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rev01 P1 (Publisher CSV/backend): Chặn mâu thuẫn ffprobe_available, domain âm/0, split error allowlist & tolerance."""
    # Bundle 1: Mutagen chuẩn
    summary_m, meta_m, tables_m, schemas_m = _build_valid_audio_publish_bundle(tmp_repo)
    target_rel = "artifacts/reports/rev01_pub_csv"
    target_dir = tmp_repo / target_rel
    publish_partial_outputs(
        summary=summary_m,
        run_metadata=meta_m,
        tables=tables_m,
        manual_review_tables={},
        output_dir=target_rel,
        repo_root=tmp_repo,
        table_schemas=schemas_m,
    )
    baseline = _snapshot_tree(target_dir)

    fresh_idx = 0

    def _expect_reject(
        s_mod: EdaSummaryReport,
        m_mod: RunMetadata,
        t_mod: dict[str, pd.DataFrame],
        sc_mod: dict[str, Any],
    ) -> None:
        nonlocal fresh_idx
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary=s_mod,
                run_metadata=m_mod,
                tables=t_mod,
                manual_review_tables={},
                output_dir=target_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
                table_schemas=sc_mod,
            )
        assert _snapshot_tree(target_dir) == baseline

        fresh_idx += 1
        fresh_rel = f"artifacts/reports/rev01_fresh_csv_{fresh_idx}"
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary=s_mod,
                run_metadata=m_mod,
                tables=t_mod,
                manual_review_tables={},
                output_dir=fresh_rel,
                repo_root=tmp_repo,
                table_schemas=sc_mod,
            )
        assert not (tmp_repo / fresh_rel / MANIFEST_FILENAME).exists()

    # 1. ffprobe_available không nhất quán giữa các dòng
    df_incons_ff = tables_m["audio_summary"].copy()
    df_incons_ff.loc[1, "ffprobe_available"] = not bool(
        df_incons_ff.loc[0, "ffprobe_available"]
    )
    _expect_reject(
        summary_m, meta_m, {**tables_m, "audio_summary": df_incons_ff}, schemas_m
    )

    # 2. use_ffprobe_fallback=False nhưng ffprobe_available != null
    s_no_ff, m_no_ff = _sync_audio_bundle_safe_config(
        summary_m, meta_m, use_ffprobe_fallback=False
    )
    df_ff_nonnull = tables_m["audio_summary"].copy()
    df_ff_nonnull["ffprobe_available"] = True
    _expect_reject(
        s_no_ff, m_no_ff, {**tables_m, "audio_summary": df_ff_nonnull}, schemas_m
    )

    # 3. sample_rate_hz <= 0 hoặc quá ngưỡng; bitrate_bps <= 0 hoặc quá ngưỡng
    for col, bad_v in (
        ("sample_rate_hz", -8000),
        ("sample_rate_hz", 0),
        ("sample_rate_hz", 2_000_000),
        ("bitrate_bps", -10),
        ("bitrate_bps", 0),
        ("bitrate_bps", 200_000_000),
    ):
        df_bad_meta = tables_m["audio_summary"].copy()
        df_bad_meta.loc[0, col] = bad_v
        _expect_reject(
            summary_m, meta_m, {**tables_m, "audio_summary": df_bad_meta}, schemas_m
        )

    # 4. Cross-backend error code: mutagen_error_code="ffprobe_timeout" hoặc ffprobe_error_code="mutagen_corrupt_header"
    df_cross_mut = tables_m["audio_summary"].copy()
    df_cross_mut.loc[0, "mutagen_error_code"] = "ffprobe_timeout"
    _expect_reject(
        summary_m, meta_m, {**tables_m, "audio_summary": df_cross_mut}, schemas_m
    )

    df_cross_ff = tables_m["audio_summary"].copy()
    df_cross_ff.loc[0, "ffprobe_error_code"] = "mutagen_corrupt_header"
    _expect_reject(
        summary_m, meta_m, {**tables_m, "audio_summary": df_cross_ff}, schemas_m
    )

    # 5. Mutagen success row mang ffprobe_error_code
    df_mut_with_fferr = tables_m["audio_summary"].copy()
    df_mut_with_fferr.loc[0, "ffprobe_error_code"] = "ffprobe_timeout"
    _expect_reject(
        summary_m, meta_m, {**tables_m, "audio_summary": df_mut_with_fferr}, schemas_m
    )

    # 6. Tương quan audio_correlations.csv lọt ngoài [-1, 1] hoặc [0, 1] (dù chênh rất nhỏ 1e-7)
    df_corr_bad_p = tables_m["audio_correlations"].copy()
    df_corr_bad_p.loc[0, "p_value"] = -1e-7
    _expect_reject(
        summary_m, meta_m, {**tables_m, "audio_correlations": df_corr_bad_p}, schemas_m
    )

    df_corr_bad_r = tables_m["audio_correlations"].copy()
    df_corr_bad_r.loc[0, "coefficient"] = 1.0 + 1e-7
    _expect_reject(
        summary_m, meta_m, {**tables_m, "audio_correlations": df_corr_bad_r}, schemas_m
    )

    # Bundle 2: Chạy FFprobe thật (mocked JSON) để kiểm tra các rule FFprobe + path error + blocked_extension + unavailable
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    bf1 = _write_pcm_wav(raw_dir / "audio/ff1.wav", duration_sec=2.0)
    bf2 = _write_pcm_wav(raw_dir / "audio/ff2.wav", duration_sec=4.0)
    (raw_dir / "audio/ff_missing.wav").write_bytes(b"X")
    (raw_dir / "audio/ff_blocked.m3u").write_text("#EXTM3U\n", encoding="utf-8")

    recs_ff = [
        _make_audio_record(
            11, audio_rel_path="audio/ff1.wav", audio_bytes=bf1, original_text="a b"
        ),
        _make_audio_record(
            12, audio_rel_path="audio/ff2.wav", audio_bytes=bf2, original_text="a b c d"
        ),
        _make_audio_record(
            13,
            audio_rel_path="audio/ff_missing.wav",
            audio_bytes=999,
            original_text="a",
        ),
        _make_audio_record(
            14,
            audio_rel_path="audio/ff_blocked.m3u",
            audio_bytes=(raw_dir / "audio/ff_blocked.m3u").stat().st_size,
            original_text="a",
        ),
    ]
    monkeypatch.setattr(audio_mod.shutil, "which", lambda _n: "ffprobe")

    def _ffprobe_bundle2(
        cmd: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[bytes]:
        name = Path(cmd[-1]).name
        dur = "2.0" if name == "ff1.wav" else "4.0"
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=_ffprobe_json_bytes(
                streams=[{"codec_type": "audio", "duration": dur}]
            ),
            stderr=b"",
        )

    monkeypatch.setattr(audio_mod.subprocess, "run", _ffprobe_bundle2)
    cfg_ff = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "audio_analysis": {"use_mutagen": False, "use_ffprobe_fallback": True}
        },
        repo_root=tmp_repo,
    )
    out_ff = analyze_audio_stats(_build_corpus(recs_ff), cfg_ff, repo_root=tmp_repo)
    assert out_ff.result is not None

    safe_ff = cfg_ff.to_safe_snapshot()
    sha_ff = compute_config_snapshot_sha256(safe_ff)
    execs_ff = [
        ModuleExecutionRecord(
            module_name=m,
            status=(
                ModuleRunState.SKIPPED
                if m == "category_audit"
                else (
                    ModuleRunState.COMPLETED
                    if m == "audio_stats"
                    else ModuleRunState.NOT_RUN
                )
            ),
            duration_sec=0.02 if m == "audio_stats" else None,
            reason=(
                "excluded_by_project_scope"
                if m == "category_audit"
                else (None if m == "audio_stats" else "not_selected_for_partial_run")
            ),
            resource_fingerprints=(
                dict(out_ff.resource_fingerprints) if m == "audio_stats" else {}
            ),
        )
        for m in CANONICAL_ANALYSIS_MODULES
    ]
    s_ff = EdaSummaryReport(
        eda_schema_version=EDA_SCHEMA_VERSION,
        run_id="run_20261201T000000Z_abcdef12",
        technical_status=TechnicalStatus.PARTIAL,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=False,
        input_fingerprints=_build_corpus(recs_ff).input_fingerprints,
        safe_config=safe_ff,
        module_executions=execs_ff,
        audio_stats=out_ff.result,
        warnings=list(out_ff.warnings),
    )
    now = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    m_ff = RunMetadata(
        run_id=s_ff.run_id,
        started_at_utc=now,
        completed_at_utc=now,
        eda_pipeline_version=EDA_PIPELINE_VERSION,
        eda_schema_version=EDA_SCHEMA_VERSION,
        seed=cfg_ff.seed,
        input_fingerprints=s_ff.input_fingerprints,
        safe_config=safe_ff,
        config_snapshot_sha256=sha_ff,
        module_executions=execs_ff,
    )
    t_ff = {
        "audio_summary": out_ff.audio_summary_df.copy(),
        "audio_correlations": out_ff.audio_correlations_df.copy(),
    }

    # Hợp lệ ban đầu (chứa cả ffprobe success, size_mismatch path error, ffprobe_blocked_extension)
    ff_target = "artifacts/reports/rev01_pub_ff_ok"
    publish_partial_outputs(
        summary=s_ff,
        run_metadata=m_ff,
        tables=t_ff,
        manual_review_tables={},
        output_dir=ff_target,
        repo_root=tmp_repo,
        table_schemas=schemas_m,
    )
    ff_baseline = _snapshot_tree(tmp_repo / ff_target)

    def _expect_ff_reject(
        df_mut: pd.DataFrame,
        s_alt: EdaSummaryReport = s_ff,
        m_alt: RunMetadata = m_ff,
    ) -> None:
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary=s_alt,
                run_metadata=m_alt,
                tables={**t_ff, "audio_summary": df_mut},
                manual_review_tables={},
                output_dir=ff_target,
                force_overwrite=True,
                repo_root=tmp_repo,
                table_schemas=schemas_m,
            )
        assert _snapshot_tree(tmp_repo / ff_target) == ff_baseline

    # 7. FFprobe success nhưng ffprobe_available=False trên toàn bộ/1 dòng
    df_ff_false = t_ff["audio_summary"].copy()
    df_ff_false.loc[0, "ffprobe_available"] = False
    _expect_ff_reject(df_ff_false)
    df_ff_all_false = t_ff["audio_summary"].copy()
    df_ff_all_false["ffprobe_available"] = False
    _expect_ff_reject(df_ff_all_false)

    # 8. FFprobe success nhưng gán sample_rate_hz hoặc codec != unknown
    df_ff_sr = t_ff["audio_summary"].copy()
    df_ff_sr.loc[0, "sample_rate_hz"] = 16000
    _expect_ff_reject(df_ff_sr)
    df_ff_codec = t_ff["audio_summary"].copy()
    df_ff_codec.loc[0, "codec"] = "pcm_wav"
    _expect_ff_reject(df_ff_codec)

    # 9. Path error row mang lịch sử backend giả
    df_path_mut = t_ff["audio_summary"].copy()
    df_path_mut.loc[2, "mutagen_error_code"] = "mutagen_read_error"
    _expect_ff_reject(df_path_mut)

    # 10. ffprobe_blocked_extension nhưng ffprobe_attempted=True
    df_blk_att = t_ff["audio_summary"].copy()
    df_blk_att.loc[3, "ffprobe_attempted"] = True
    _expect_ff_reject(df_blk_att)


def test_rev01_p1_publisher_json_only_validation_and_ram_tables(
    tmp_repo: Path,
) -> None:
    """Rev01 P1 (Publisher JSON-only): Kiểm định bất biến JSON khi export_csv_tables=false và kiểm tra RAM tables."""
    summary, meta, tables, schemas = _build_valid_audio_publish_bundle(tmp_repo)
    summary_nc, meta_nc = _sync_audio_bundle_safe_config(
        summary, meta, export_csv_tables=False
    )

    target_rel = "artifacts/reports/rev01_pub_json_only"
    target_dir = tmp_repo / target_rel
    publish_partial_outputs(
        summary=summary_nc,
        run_metadata=meta_nc,
        tables={},
        manual_review_tables={},
        output_dir=target_rel,
        repo_root=tmp_repo,
        table_schemas={},
    )
    assert not (target_dir / "tables").exists()
    baseline = _snapshot_tree(target_dir)

    fresh_idx = 0

    def _expect_json_reject(s_mod: EdaSummaryReport, m_mod: RunMetadata) -> None:
        nonlocal fresh_idx
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary=s_mod,
                run_metadata=m_mod,
                tables={},
                manual_review_tables={},
                output_dir=target_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
                table_schemas={},
            )
        assert _snapshot_tree(target_dir) == baseline

        fresh_idx += 1
        fresh_rel = f"artifacts/reports/rev01_fresh_json_{fresh_idx}"
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary=s_mod,
                run_metadata=m_mod,
                tables={},
                manual_review_tables={},
                output_dir=fresh_rel,
                repo_root=tmp_repo,
                table_schemas={},
            )
        assert not (tmp_repo / fresh_rel / MANIFEST_FILENAME).exists()

    assert summary_nc.audio_stats is not None
    res = summary_nc.audio_stats

    # 1. outlier_count > S
    _expect_json_reject(
        summary_nc.model_copy(
            update={"audio_stats": res.model_copy(update={"outlier_count": 999})}
        ),
        meta_nc,
    )

    # 2. cps_original_stats.count > S
    assert res.cps_original_stats is not None
    _expect_json_reject(
        summary_nc.model_copy(
            update={
                "audio_stats": res.model_copy(
                    update={
                        "cps_original_stats": res.cps_original_stats.model_copy(
                            update={"count": 999}
                        )
                    }
                )
            }
        ),
        meta_nc,
    )

    # 3. wpm_original_stats.count > S
    assert res.wpm_original_stats is not None
    _expect_json_reject(
        summary_nc.model_copy(
            update={
                "audio_stats": res.model_copy(
                    update={
                        "wpm_original_stats": res.wpm_original_stats.model_copy(
                            update={"count": 999}
                        )
                    }
                )
            }
        ),
        meta_nc,
    )

    # 4. Thiếu pearson_duration_char_r nhưng pearson_p_value vẫn có giá trị
    _expect_json_reject(
        summary_nc.model_copy(
            update={
                "audio_stats": res.model_copy(
                    update={"pearson_duration_char_r": None, "pearson_p_value": 0.05}
                )
            }
        ),
        meta_nc,
    )

    # 5. Có pearson_duration_char_r nhưng pearson_p_value=None
    _expect_json_reject(
        summary_nc.model_copy(
            update={
                "audio_stats": res.model_copy(
                    update={"pearson_duration_char_r": 0.9, "pearson_p_value": None}
                )
            }
        ),
        meta_nc,
    )

    # 6. Thiếu spearman_duration_char_rho nhưng spearman_p_value vẫn có giá trị
    _expect_json_reject(
        summary_nc.model_copy(
            update={
                "audio_stats": res.model_copy(
                    update={
                        "spearman_duration_char_rho": None,
                        "spearman_p_value": 0.05,
                    }
                )
            }
        ),
        meta_nc,
    )

    # 7. n_char == 1 nhưng correlation vẫn có giá trị
    _expect_json_reject(
        summary_nc.model_copy(
            update={
                "audio_stats": res.model_copy(
                    update={
                        "cps_original_stats": res.cps_original_stats.model_copy(
                            update={"count": 1}
                        )
                    }
                )
            }
        ),
        meta_nc,
    )

    # 8. n_char == 2 nhưng spearman_p_value != None
    _expect_json_reject(
        summary_nc.model_copy(
            update={
                "audio_stats": res.model_copy(
                    update={
                        "cps_original_stats": res.cps_original_stats.model_copy(
                            update={"count": 2}
                        ),
                        "spearman_duration_char_rho": 1.0,
                        "spearman_p_value": 0.0,
                    }
                )
            }
        ),
        meta_nc,
    )

    # 9. use_mutagen=False nhưng fallback_ffprobe_count > 0
    s_nomut, m_nomut = _sync_audio_bundle_safe_config(
        summary_nc, meta_nc, use_mutagen=False
    )
    _expect_json_reject(
        s_nomut.model_copy(
            update={"audio_stats": res.model_copy(update={"fallback_ffprobe_count": 1})}
        ),
        m_nomut,
    )

    # Ngoại lệ hợp lệ n_char == 2 cho Spearman (p_value=None) vẫn được chấp nhận
    s_n2 = summary_nc.model_copy(
        update={
            "audio_stats": res.model_copy(
                update={
                    "cps_original_stats": res.cps_original_stats.model_copy(
                        update={"count": 2}
                    ),
                    "spearman_duration_char_rho": 1.0,
                    "spearman_p_value": None,
                }
            )
        }
    )
    publish_partial_outputs(
        summary=s_n2,
        run_metadata=meta_nc,
        tables={},
        manual_review_tables={},
        output_dir="artifacts/reports/rev01_json_n2_ok",
        repo_root=tmp_repo,
        table_schemas={},
    )

    # Nếu truyền tables trong RAM khi export_csv_tables=False: hợp lệ thì publish (không ghi CSV), sai thì từ chối
    ram_out_rel = "artifacts/reports/rev01_json_ram_ok"
    publish_partial_outputs(
        summary=summary_nc,
        run_metadata=meta_nc,
        tables=tables,
        manual_review_tables={},
        output_dir=ram_out_rel,
        repo_root=tmp_repo,
        table_schemas=schemas,
    )
    assert not (tmp_repo / ram_out_rel / "tables").exists()

    bad_ram_tables = {**tables, "audio_summary": tables["audio_summary"].copy()}
    bad_ram_tables["audio_summary"].loc[0, "words_per_minute"] = 999.0
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            summary=summary_nc,
            run_metadata=meta_nc,
            tables=bad_ram_tables,
            manual_review_tables={},
            output_dir="artifacts/reports/rev01_json_ram_bad",
            repo_root=tmp_repo,
            table_schemas=schemas,
        )
