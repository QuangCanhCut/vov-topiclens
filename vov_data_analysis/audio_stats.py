"""Phân tích thời lượng audio và tương quan với transcript gốc (Step 06 — `audio_stats.py`).

Nhiệm vụ của module:
- Kiểm định an toàn đường dẫn audio trước mọi thao tác I/O (`raw_data_dir` theo `repo_root`,
  chặn tuyệt đối đường dẫn tuyệt đối, ổ đĩa Windows, UNC, traversal, URL, NUL và symlink/
  NTFS junction thoát vùng đọc; chỉ mở regular file và đối chiếu `audio_bytes` khi có).
- Kiểm tra điều kiện đọc (`has_audio`, `audio_state.file_exists`, `audio_state.integrity_passed`,
  `audio_rel_path` không rỗng — giữ yêu cầu integrity cho audio ngay cả khi `trial`).
- Đọc thời lượng và metadata cho phép bằng `mutagen` (ưu tiên) và `ffprobe` (fallback tùy chọn
  với `shell=False`, `stdin=DEVNULL`, `timeout`, không lộ `stderr`/exception thô).
- Tính phân bố thời lượng (trên `S`), tốc độ văn bản (`WPM`, `CPS` trên `Pw`, `Pc` với
  `d >= min_valid_duration_sec` và `original` usable của chính bản ghi), tương quan
  Pearson `r` / Spearman `ρ`, phát hiện ngoại lệ Tukey với `outlier_iqr_factor` cấu hình được
  và tín hiệu rà soát `long_sparse_review`.
- Xuất hai bảng chuẩn `audio_summary_df` (`tables/audio_summary.csv`) và
  `audio_correlations_df` (`tables/audio_correlations.csv`) cùng `AudioStatsResult` sạch PII.
"""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

import numpy as np
import pandas as pd
from scipy import stats as scipy_stats

from vov_data_analysis.config import REPO_ROOT, AnalysisConfig
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.schemas import (
    AudioStatsResult,
    DistributionSummary,
    _is_within_directory,
    _same_resolved_path,
)
from vov_data_analysis.transcript_stats import (
    TranscriptStatsError,
    compute_distribution_summary,
    is_variant_usable,
    validate_corpus_and_config,
)
from vov_data_preprocessing.schemas import ProcessedRecord

AUDIO_SUMMARY_COLUMNS: tuple[str, ...] = (
    "row_no",
    "extension_group",
    "eligible",
    "probe_status",
    "probe_error_code",
    "probe_backend",
    "mutagen_error_code",
    "ffprobe_attempted",
    "ffprobe_error_code",
    "fallback_used",
    "ffprobe_available",
    "duration_sec",
    "sample_rate_hz",
    "bitrate_bps",
    "codec",
    "too_short_for_rate",
    "original_usable",
    "char_count_original",
    "word_count_original",
    "words_per_minute",
    "chars_per_second",
    "duration_outlier",
    "wpm_outlier",
    "cps_outlier",
    "any_outlier",
    "long_sparse_review",
)

AUDIO_CORRELATIONS_COLUMNS: tuple[str, ...] = (
    "text_metric",
    "method",
    "n_pairs",
    "coefficient",
    "p_value",
    "reason_code",
)

AUDIO_CORRELATION_KEY_ORDER: tuple[tuple[str, str], ...] = (
    ("char_count_original", "pearson"),
    ("char_count_original", "spearman"),
    ("word_count_original", "pearson"),
    ("word_count_original", "spearman"),
)

AUDIO_PROBE_STATUSES: frozenset[str] = frozenset({"success", "error", "ineligible"})
AUDIO_PROBE_BACKENDS: frozenset[str] = frozenset({"mutagen", "ffprobe"})
AUDIO_KNOWN_EXTENSIONS: frozenset[str] = frozenset(
    {"mp3", "wav", "m4a", "ogg", "flac", "aac", "wma", "amr", "opus", "webm"}
)
AUDIO_EXTENSION_GROUPS: frozenset[str] = AUDIO_KNOWN_EXTENSIONS | frozenset(
    {"other", "unknown"}
)
AUDIO_CODECS: frozenset[str] = frozenset(
    {
        "pcm_wav",
        "mp3",
        "aac",
        "mp4_alac",
        "flac",
        "ogg_vorbis",
        "ogg_opus",
        "opus",
        "wma",
        "amr",
        "aiff",
        "webm",
        "unknown",
        "other",
    }
)
AUDIO_INELIGIBLE_ERROR_CODES: frozenset[str] = frozenset(
    {
        "no_audio",
        "file_not_exists",
        "integrity_not_passed",
        "missing_audio_rel_path",
    }
)
AUDIO_PATH_ERROR_CODES: frozenset[str] = frozenset(
    {
        "unsafe_audio_path",
        "outside_audio_subdir",
        "symlink_escape",
        "symlink_loop",
        "file_not_found",
        "permission_denied",
        "io_error",
        "not_regular_file",
        "size_mismatch",
    }
)
AUDIO_MUTAGEN_ERROR_CODES: frozenset[str] = frozenset(
    {
        "mutagen_unavailable",
        "mutagen_unrecognized_format",
        "mutagen_corrupt_header",
        "mutagen_missing_info",
        "mutagen_read_error",
        "invalid_duration",
    }
)
AUDIO_FFPROBE_ERROR_CODES: frozenset[str] = frozenset(
    {
        "ffprobe_unavailable",
        "ffprobe_blocked_extension",
        "ffprobe_timeout",
        "ffprobe_nonzero_exit",
        "ffprobe_empty_output",
        "ffprobe_decode_error",
        "ffprobe_invalid_json",
        "no_audio_stream",
        "audio_duration_unavailable",
        "ffprobe_parse_error",
        "ffprobe_exec_error",
        "invalid_duration",
    }
)
AUDIO_PROBE_ERROR_CODES: frozenset[str] = (
    AUDIO_INELIGIBLE_ERROR_CODES
    | AUDIO_PATH_ERROR_CODES
    | AUDIO_MUTAGEN_ERROR_CODES
    | AUDIO_FFPROBE_ERROR_CODES
    | frozenset({"no_audio_backend_available"})
)
AUDIO_CORRELATION_TEXT_METRICS: frozenset[str] = frozenset(
    {"char_count_original", "word_count_original"}
)
AUDIO_CORRELATION_METHODS: frozenset[str] = frozenset({"pearson", "spearman"})
AUDIO_CORRELATION_REASON_CODES: frozenset[str] = frozenset(
    {
        "insufficient_pairs",
        "constant_input",
        "undefined_p_value_n2",
        "non_finite_result",
    }
)
ALLOWED_AUDIO_STATS_ERROR_CODES: frozenset[str] = frozenset(
    {
        "duplicate_record_identity",
        "invalid_analysis_config",
        "invalid_audio_config",
        "invalid_corpus_container",
        "invalid_numeric_value",
        "invalid_processed_record",
        "record_id_mismatch",
        "unsafe_raw_data_dir",
    }
)

_DRIVE_LETTER_RE = re.compile(r"\A[A-Za-z]:")
_URL_SCHEME_RE = re.compile(r"\A[A-Za-z][A-Za-z0-9+.-]*://")
_BLOCKED_FFPROBE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".m3u",
        ".m3u8",
        ".pls",
        ".xspf",
        ".asx",
        ".cue",
        ".txt",
        ".json",
        ".jsonl",
        ".xml",
        ".html",
        ".htm",
        ".svg",
        ".pdf",
        ".docx",
        ".doc",
        ".csv",
        ".yaml",
        ".yml",
    }
)
_ERROR_CODE_PRIORITY: dict[str, int] = {
    "invalid_duration": 0,
    "no_audio_stream": 1,
    "unsafe_audio_path": 2,
    "outside_audio_subdir": 2,
    "symlink_escape": 2,
    "symlink_loop": 2,
    "file_not_found": 3,
    "permission_denied": 3,
    "io_error": 3,
    "not_regular_file": 3,
    "size_mismatch": 3,
    "audio_duration_unavailable": 4,
    "ffprobe_timeout": 5,
    "ffprobe_exec_error": 5,
    "mutagen_read_error": 5,
    "ffprobe_nonzero_exit": 6,
    "mutagen_corrupt_header": 7,
    "mutagen_missing_info": 7,
    "mutagen_unrecognized_format": 7,
    "ffprobe_decode_error": 8,
    "ffprobe_invalid_json": 8,
    "ffprobe_empty_output": 8,
    "ffprobe_parse_error": 8,
    "ffprobe_blocked_extension": 8,
    "mutagen_unavailable": 9,
    "ffprobe_unavailable": 9,
    "no_audio_backend_available": 10,
}
_CORR_CLAMP_TOL = 1e-12
_ORDER_TOL = 1e-12


class AudioStatsError(ValueError):
    """Lỗi vi phạm hợp đồng đầu vào hoặc an toàn thư mục của `audio_stats.py`."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(f"[{error_code}] {message}")


@dataclass(frozen=True)
class AudioProbeRecord:
    """Kết quả đọc một tệp audio đã chuẩn hóa (không chứa path, exception thô hay tag)."""

    probe_status: Literal["success", "error"]
    probe_error_code: str | None
    probe_backend: Literal["mutagen", "ffprobe"] | None
    duration_sec: float | None
    sample_rate_hz: int | None
    bitrate_bps: int | None
    codec: str | None
    mutagen_error_code: str | None = None
    ffprobe_attempted: bool = False
    ffprobe_error_code: str | None = None
    fallback_used: bool = False


@dataclass(frozen=True)
class AudioStatsOutput:
    """Đầu ra chuẩn hóa của `analyze_audio_stats` (không ghi đĩa trong module)."""

    result: AudioStatsResult | None
    audio_summary_df: pd.DataFrame
    audio_correlations_df: pd.DataFrame
    warnings: tuple[str, ...] = ()
    ffprobe_available: bool | None = None
    resource_fingerprints: dict[str, str] = field(default_factory=dict)
    has_any_usable_backend: bool = True
    module_skip_reason: str | None = None


def _resolve_path(path: Path) -> Path:
    """Phân giải đường dẫn thực tế (tách helper để kiểm thử mô phỏng an toàn)."""
    return path.resolve(strict=False)


def _is_symlink_loop_oserror(exc: OSError) -> bool:
    """Nhận diện lỗi vòng lặp symlink đa nền tảng (POSIX `ELOOP` / Windows reparse loop)."""
    win_err = getattr(exc, "winerror", None)
    return getattr(exc, "errno", None) == errno.ELOOP or win_err in {1921, 1463}


def _safe_resolve_audio_component(path: Path) -> tuple[Path | None, str | None]:
    """Phân giải đường dẫn cho đúng một tệp audio; cô lập vòng link và lỗi hệ điều hành thành mã tĩnh."""
    try:
        return _resolve_path(path), None
    except RuntimeError:
        return None, "symlink_loop"
    except FileNotFoundError:
        return None, "file_not_found"
    except PermissionError:
        return None, "permission_denied"
    except OSError as exc:
        if _is_symlink_loop_oserror(exc):
            return None, "symlink_loop"
        return None, "io_error"


def _is_reparse_or_link(path: Path) -> bool:
    """Phát hiện symlink hoặc NTFS junction/reparse point mà không theo liên kết."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(file_attrs & reparse_flag)


def _import_mutagen() -> tuple[Any, type[BaseException]]:
    """Nhập lười `mutagen` và `MutagenError` (tách helper phục vụ kiểm thử)."""
    import mutagen
    from mutagen import MutagenError

    return mutagen, MutagenError


def _extract_extension_group(audio_rel_path: str | None) -> str:
    """Phân nhóm phần mở rộng theo allowlist hữu hạn, không suy đoán codec từ suffix."""
    if not isinstance(audio_rel_path, str) or not audio_rel_path.strip():
        return "unknown"
    cleaned = audio_rel_path.strip().replace("\\", "/")
    suffix = PurePosixPath(cleaned).suffix.casefold().lstrip(".")
    if not suffix:
        return "unknown"
    if suffix in AUDIO_KNOWN_EXTENSIONS:
        return suffix
    return "other"


def _check_audio_eligibility(rec: ProcessedRecord) -> tuple[bool, str | None]:
    """Xác định bản ghi có thuộc tập ứng viên đọc audio `E` hay không."""
    if not rec.has_audio:
        return False, "no_audio"
    if not rec.audio_state.file_exists:
        return False, "file_not_exists"
    if not rec.audio_state.integrity_passed:
        return False, "integrity_not_passed"
    if not isinstance(rec.audio_rel_path, str) or not rec.audio_rel_path.strip():
        return False, "missing_audio_rel_path"
    return True, None


def _resolve_safe_raw_data_dir(config: AnalysisConfig, effective_root: Path) -> Path:
    """Phân giải và xác thực `paths.raw_data_dir` theo `effective_root` (không phụ thuộc CWD)."""
    raw_rel = config.paths.raw_data_dir
    if not isinstance(raw_rel, str) or not raw_rel.strip() or "\x00" in raw_rel:
        raise AudioStatsError(
            "unsafe_raw_data_dir", "paths.raw_data_dir must be a valid relative path."
        )
    cleaned = raw_rel.strip()
    if (
        cleaned.startswith(("/", "\\"))
        or _DRIVE_LETTER_RE.match(cleaned)
        or _URL_SCHEME_RE.match(cleaned)
    ):
        raise AudioStatsError(
            "unsafe_raw_data_dir", "paths.raw_data_dir must be repository-relative."
        )
    norm = cleaned.replace("\\", "/")
    posix_p = PurePosixPath(norm)
    win_p = PureWindowsPath(cleaned)
    if (
        posix_p.is_absolute()
        or win_p.is_absolute()
        or win_p.drive
        or ".." in posix_p.parts
        or ".." in win_p.parts
    ):
        raise AudioStatsError(
            "unsafe_raw_data_dir", "paths.raw_data_dir must not traverse outside repo."
        )

    parts = [part for part in posix_p.parts if part not in ("", ".")]
    if not parts:
        raise AudioStatsError(
            "unsafe_raw_data_dir", "paths.raw_data_dir must not be empty."
        )

    try:
        root_resolved = _resolve_path(effective_root)
    except (RuntimeError, OSError) as exc:
        raise AudioStatsError(
            "unsafe_raw_data_dir",
            "Repository root could not be safely resolved.",
        ) from exc
    collector_root_expected = root_resolved / "vov_data_collector"
    if parts[0].casefold() != "vov_data_collector":
        raise AudioStatsError(
            "unsafe_raw_data_dir",
            "paths.raw_data_dir must follow collector convention under vov_data_collector/.",
        )

    current = root_resolved
    for part in parts:
        current = current / part
        if current.exists() or _is_reparse_or_link(current):
            try:
                resolved_comp = _resolve_path(current)
            except (RuntimeError, OSError) as exc:
                raise AudioStatsError(
                    "unsafe_raw_data_dir",
                    "raw_data_dir ancestor could not be safely resolved.",
                ) from exc
            if not _is_within_directory(resolved_comp, root_resolved):
                raise AudioStatsError(
                    "unsafe_raw_data_dir",
                    "raw_data_dir ancestor resolves outside repository root.",
                )

    raw_candidate = root_resolved.joinpath(*parts)
    try:
        raw_resolved = _resolve_path(raw_candidate)
        collector_resolved = _resolve_path(collector_root_expected)
    except (RuntimeError, OSError) as exc:
        raise AudioStatsError(
            "unsafe_raw_data_dir",
            "raw_data_dir could not be safely resolved.",
        ) from exc
    if not _is_within_directory(raw_resolved, root_resolved) or not (
        _is_within_directory(raw_resolved, collector_resolved)
    ):
        raise AudioStatsError(
            "unsafe_raw_data_dir",
            "raw_data_dir resolves outside permitted collector scope.",
        )
    if not _same_resolved_path(raw_resolved, raw_candidate):
        raise AudioStatsError(
            "unsafe_raw_data_dir",
            "raw_data_dir redirects through an alias or link.",
        )
    return raw_resolved


def _validate_and_resolve_audio_path(
    audio_rel_path: str,
    raw_root: Path,
    *,
    expected_bytes: int | None,
) -> tuple[Path | None, str | None]:
    """Xác thực đường dẫn tương đối audio trước I/O, chặn symlink escape, non-regular và size mismatch."""
    if not isinstance(audio_rel_path, str):
        return None, "missing_audio_rel_path"
    if "\x00" in audio_rel_path:
        return None, "unsafe_audio_path"
    cleaned = audio_rel_path.strip()
    if not cleaned:
        return None, "missing_audio_rel_path"
    if _URL_SCHEME_RE.match(cleaned) or cleaned.lower().startswith(
        ("file:", "http:", "https:")
    ):
        return None, "unsafe_audio_path"
    if (
        cleaned.startswith(("/", "\\"))
        or _DRIVE_LETTER_RE.match(cleaned)
        or ":" in cleaned
    ):
        return None, "unsafe_audio_path"

    win_path = PureWindowsPath(cleaned)
    if win_path.drive or win_path.root or win_path.is_absolute():
        return None, "unsafe_audio_path"
    normalized = cleaned.replace("\\", "/")
    posix_path = PurePosixPath(normalized)
    if posix_path.is_absolute():
        return None, "unsafe_audio_path"
    if ".." in posix_path.parts or ".." in win_path.parts:
        return None, "unsafe_audio_path"

    parts = [part for part in posix_path.parts if part not in ("", ".")]
    if not parts:
        return None, "missing_audio_rel_path"
    if parts[0].casefold() != "audio" or len(parts) < 2:
        return None, "outside_audio_subdir"

    raw_root_resolved, raw_err = _safe_resolve_audio_component(raw_root)
    if raw_err is not None or raw_root_resolved is None:
        return None, raw_err or "io_error"
    audio_root_candidate = raw_root_resolved / parts[0]
    if _is_reparse_or_link(audio_root_candidate):
        resolved_audio_root, root_link_err = _safe_resolve_audio_component(
            audio_root_candidate
        )
        if root_link_err is not None or resolved_audio_root is None:
            return None, root_link_err or "symlink_loop"
        if not _is_within_directory(resolved_audio_root, raw_root_resolved):
            return None, "symlink_escape"
    audio_root_resolved, ar_err = _safe_resolve_audio_component(audio_root_candidate)
    if ar_err is not None or audio_root_resolved is None:
        return None, ar_err or "symlink_loop"
    if not _is_within_directory(
        audio_root_resolved, raw_root_resolved
    ) or not _same_resolved_path(audio_root_resolved, audio_root_candidate):
        return None, "symlink_escape"

    current = raw_root_resolved
    for part in parts:
        current = current / part
        if _is_reparse_or_link(current):
            resolved_step, step_err = _safe_resolve_audio_component(current)
            if step_err is not None or resolved_step is None:
                return None, step_err or "symlink_loop"
            if not _is_within_directory(
                resolved_step, raw_root_resolved
            ) or not _is_within_directory(resolved_step, audio_root_resolved):
                return None, "symlink_escape"

    candidate_resolved, cand_err = _safe_resolve_audio_component(current)
    if cand_err is not None or candidate_resolved is None:
        return None, cand_err or "symlink_loop"
    if not _is_within_directory(
        candidate_resolved, raw_root_resolved
    ) or not _is_within_directory(candidate_resolved, audio_root_resolved):
        return None, "symlink_escape"
    if _same_resolved_path(
        candidate_resolved, raw_root_resolved
    ) or _same_resolved_path(candidate_resolved, audio_root_resolved):
        return None, "outside_audio_subdir"

    try:
        st = os.lstat(current)
    except FileNotFoundError:
        return None, "file_not_found"
    except PermissionError:
        return None, "permission_denied"
    except OSError as exc:
        if _is_symlink_loop_oserror(exc):
            return None, "symlink_loop"
        return None, "io_error"

    if stat.S_ISLNK(st.st_mode) or _is_reparse_or_link(current):
        # Cho phép nếu link hợp lệ trỏ bên trong audio_root_resolved, lúc đó kiểm tra file đích:
        try:
            st = os.stat(candidate_resolved)
        except FileNotFoundError:
            return None, "file_not_found"
        except PermissionError:
            return None, "permission_denied"
        except OSError as exc:
            if _is_symlink_loop_oserror(exc):
                return None, "symlink_loop"
            return None, "io_error"

    if not stat.S_ISREG(st.st_mode):
        return None, "not_regular_file"

    if expected_bytes is not None and st.st_size != expected_bytes:
        return None, "size_mismatch"

    return candidate_resolved, None


def _sanitize_mutagen_codec(audio_obj: Any, info_obj: Any) -> str:
    """Ánh xạ kiểu container/codec từ Mutagen qua allowlist tĩnh (không dựa vào suffix, không lấy tag tự do)."""
    obj_name = type(audio_obj).__name__.casefold()
    info_name = type(info_obj).__name__.casefold()
    raw_codec = getattr(info_obj, "codec", None)
    codec_str = raw_codec.strip().casefold() if isinstance(raw_codec, str) else ""

    if obj_name == "wave" or "wavestreaminfo" in info_name:
        return "pcm_wav"
    if obj_name == "mp3" or "mpeginfo" in info_name:
        return "mp3"
    if obj_name == "flac" or "flac" in info_name:
        return "flac"
    if obj_name == "oggvorbis" or "oggvorbisinfo" in info_name:
        return "ogg_vorbis"
    if obj_name == "oggopus" or "oggopusinfo" in info_name:
        return "ogg_opus"
    if obj_name == "aiff" or "aiffinfo" in info_name:
        return "aiff"
    if obj_name == "asf" or "asfinfo" in info_name:
        return "wma"
    if obj_name == "aac" or "aacinfo" in info_name:
        return "aac"
    if obj_name == "mp4" or "mp4info" in info_name:
        if "alac" in codec_str:
            return "mp4_alac"
        if "mp4a" in codec_str or "aac" in codec_str:
            return "aac"
        return "other"
    if "opus" in codec_str:
        return "opus"
    if "vorbis" in codec_str:
        return "ogg_vorbis"
    if "aac" in codec_str:
        return "aac"
    if "mp3" in codec_str:
        return "mp3"
    if "amr" in codec_str:
        return "amr"
    if "webm" in codec_str:
        return "webm"
    return "unknown"


def _sanitize_positive_int_meta(value: Any, *, max_bound: int) -> int | None:
    """Chuẩn hóa metadata nguyên dương (`>= 1` sau làm tròn, chặn `OverflowError`/non-finite/`bool`)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        fval = float(value)
    except OverflowError:
        return None
    if not math.isfinite(fval) or fval <= 0.0 or fval > float(max_bound):
        return None
    rounded = round(fval)
    if rounded < 1 or rounded > max_bound:
        return None
    return int(rounded)


def _probe_with_mutagen(
    audio_path: Path,
) -> tuple[float | None, int | None, int | None, str | None, str | None]:
    """Đọc metadata audio bằng Mutagen; trả `(duration, sr, bitrate, codec, error_code)`."""
    try:
        mutagen_mod, mutagen_err = _import_mutagen()
    except ImportError:
        return None, None, None, None, "mutagen_unavailable"

    try:
        audio = mutagen_mod.File(str(audio_path))
    except mutagen_err:
        return None, None, None, None, "mutagen_corrupt_header"
    except EOFError:
        return None, None, None, None, "mutagen_corrupt_header"
    except OSError:
        return None, None, None, None, "mutagen_read_error"
    except ValueError:
        return None, None, None, None, "mutagen_corrupt_header"

    if audio is None:
        return None, None, None, None, "mutagen_unrecognized_format"

    info = getattr(audio, "info", None)
    if info is None or not hasattr(info, "length"):
        return None, None, None, None, "mutagen_missing_info"

    obj_name = type(audio).__name__.casefold()
    info_name = type(info).__name__.casefold()
    is_container = (
        obj_name in {"mp4", "asf"} or "mp4info" in info_name or "asfinfo" in info_name
    )
    if is_container:
        ch_val = getattr(info, "channels", None)
        sr_raw = getattr(info, "sample_rate", None)
        codec_raw = getattr(info, "codec", None)
        has_audio_ev = (
            (
                isinstance(ch_val, (int, float))
                and not isinstance(ch_val, bool)
                and ch_val > 0
            )
            or (
                isinstance(sr_raw, (int, float))
                and not isinstance(sr_raw, bool)
                and sr_raw > 0
            )
            or (isinstance(codec_raw, str) and bool(codec_raw.strip()))
        )
        if not has_audio_ev:
            return None, None, None, None, "mutagen_missing_info"

    raw_len = getattr(info, "length", None)
    if raw_len is None:
        return None, None, None, None, "mutagen_missing_info"
    if isinstance(raw_len, bool) or not isinstance(raw_len, (int, float)):
        return None, None, None, None, "invalid_duration"
    try:
        duration_sec = float(raw_len)
    except OverflowError:
        return None, None, None, None, "invalid_duration"
    if not math.isfinite(duration_sec) or duration_sec <= 0.0:
        return None, None, None, None, "invalid_duration"

    sample_rate_hz = _sanitize_positive_int_meta(
        getattr(info, "sample_rate", None), max_bound=1_000_000
    )
    bitrate_bps = _sanitize_positive_int_meta(
        getattr(info, "bitrate", None), max_bound=100_000_000
    )
    codec = _sanitize_mutagen_codec(audio, info)
    return duration_sec, sample_rate_hz, bitrate_bps, codec, None


def _reject_json_constant(token: str) -> Any:
    """Từ chối `NaN`/`Infinity` không chuẩn RFC JSON trong phản hồi FFprobe."""
    raise ValueError(f"Unsupported JSON constant: {token}")


def _parse_ffprobe_duration_value(raw: Any) -> tuple[float | None, str | None]:
    """Phân giải trường duration trong JSON FFprobe thành `(duration > 0, reason)`."""
    if raw is None:
        return None, "missing"
    if isinstance(raw, bool):
        return None, "invalid_duration"
    if isinstance(raw, (int, float)):
        try:
            d_val = float(raw)
        except OverflowError:
            return None, "invalid_duration"
        if not math.isfinite(d_val) or d_val <= 0.0:
            return None, "invalid_duration"
        return d_val, None
    if isinstance(raw, str):
        tok = raw.strip()
        if not tok or tok.upper() == "N/A":
            return None, "missing"
        try:
            d_val = float(tok)
        except ValueError:
            return None, "ffprobe_parse_error"
        if not math.isfinite(d_val) or d_val <= 0.0:
            return None, "invalid_duration"
        return d_val, None
    return None, "ffprobe_parse_error"


def _probe_with_ffprobe(
    audio_path: Path,
    *,
    ffprobe_executable: str,
    timeout_sec: float,
) -> tuple[float | None, bool, str | None]:
    """Đọc audio stream & duration qua 1 lần gọi `ffprobe` JSON (`bytes`, không rò `stderr`)."""
    if audio_path.suffix.casefold() in _BLOCKED_FFPROBE_EXTENSIONS:
        return None, False, "ffprobe_blocked_extension"

    cmd = [
        ffprobe_executable,
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-show_entries",
        "stream=codec_type,duration:format=duration",
        "-of",
        "json",
        str(audio_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, True, "ffprobe_timeout"
    except FileNotFoundError:
        return None, True, "ffprobe_unavailable"
    except UnicodeDecodeError:
        return None, True, "ffprobe_decode_error"
    except (OSError, subprocess.SubprocessError):
        return None, True, "ffprobe_exec_error"

    if proc.returncode != 0:
        return None, True, "ffprobe_nonzero_exit"

    raw_stdout = proc.stdout
    if raw_stdout is None:
        stdout_text = ""
    elif isinstance(raw_stdout, (bytes, bytearray)):
        try:
            stdout_text = bytes(raw_stdout).decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return None, True, "ffprobe_decode_error"
    elif isinstance(raw_stdout, str):
        stdout_text = raw_stdout
    else:
        return None, True, "ffprobe_decode_error"

    if not stdout_text.strip():
        return None, True, "ffprobe_empty_output"

    try:
        payload = json.loads(stdout_text, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, ValueError):
        return None, True, "ffprobe_invalid_json"

    if not isinstance(payload, dict):
        return None, True, "ffprobe_invalid_json"
    streams = payload.get("streams")
    if not isinstance(streams, list):
        return None, True, "ffprobe_invalid_json"
    for item in streams:
        if not isinstance(item, dict):
            return None, True, "ffprobe_invalid_json"
        ctype = item.get("codec_type")
        if ctype is not None and not isinstance(ctype, str):
            return None, True, "ffprobe_invalid_json"
    fmt = payload.get("format")
    if fmt is not None and not isinstance(fmt, dict):
        return None, True, "ffprobe_invalid_json"

    audio_streams = [
        item
        for item in streams
        if isinstance(item.get("codec_type"), str)
        and item["codec_type"].strip().casefold() == "audio"
    ]
    if not audio_streams:
        return None, True, "no_audio_stream"

    selected_stream = audio_streams[0]
    stream_dur, stream_err = _parse_ffprobe_duration_value(
        selected_stream.get("duration")
    )
    if stream_dur is not None:
        return stream_dur, True, None
    if stream_err in {"invalid_duration", "ffprobe_parse_error"}:
        return None, True, stream_err

    # Chỉ cho phép fallback sang format.duration khi xác nhận đây là tệp 1 luồng thuần audio
    if len(streams) == 1:
        raw_fmt_dur = fmt.get("duration") if isinstance(fmt, dict) else None
        fmt_dur, fmt_err = _parse_ffprobe_duration_value(raw_fmt_dur)
        if fmt_dur is not None:
            return fmt_dur, True, None
        if fmt_err in {"invalid_duration", "ffprobe_parse_error"}:
            return None, True, fmt_err

    return None, True, "audio_duration_unavailable"


def _select_final_error_code(
    mutagen_error: str | None,
    ffprobe_error: str | None,
) -> str:
    """Chọn mã lỗi cuối nhất quán từ lỗi từng backend (ưu tiên `invalid_duration`)."""
    candidates = [code for code in (mutagen_error, ffprobe_error) if code is not None]
    if not candidates:
        return "no_audio_backend_available"
    return min(candidates, key=lambda code: _ERROR_CODE_PRIORITY.get(code, 99))


def probe_audio_file(
    audio_path: Path,
    *,
    use_mutagen: bool = True,
    use_ffprobe_fallback: bool = True,
    ffprobe_timeout_sec: float = 10.0,
    ffprobe_executable: str | None = None,
    _ffprobe_checked: bool = False,
) -> AudioProbeRecord:
    """Đọc thời lượng và metadata cho một tệp audio cục bộ đã kiểm tra đường dẫn."""
    if not isinstance(audio_path, Path):
        raise AudioStatsError(
            "invalid_audio_config", "audio_path must be a pathlib.Path instance."
        )
    if (
        isinstance(ffprobe_timeout_sec, bool)
        or not isinstance(ffprobe_timeout_sec, (int, float))
        or not math.isfinite(float(ffprobe_timeout_sec))
        or float(ffprobe_timeout_sec) <= 0.0
    ):
        raise AudioStatsError(
            "invalid_audio_config",
            "ffprobe_timeout_sec must be a finite positive number.",
        )

    raw_str = str(audio_path)
    if not raw_str or "\x00" in raw_str or _URL_SCHEME_RE.match(raw_str):
        return AudioProbeRecord(
            probe_status="error",
            probe_error_code="unsafe_audio_path",
            probe_backend=None,
            duration_sec=None,
            sample_rate_hz=None,
            bitrate_bps=None,
            codec=None,
        )

    try:
        st = os.stat(audio_path)
    except FileNotFoundError:
        return AudioProbeRecord(
            probe_status="error",
            probe_error_code="file_not_found",
            probe_backend=None,
            duration_sec=None,
            sample_rate_hz=None,
            bitrate_bps=None,
            codec=None,
        )
    except PermissionError:
        return AudioProbeRecord(
            probe_status="error",
            probe_error_code="permission_denied",
            probe_backend=None,
            duration_sec=None,
            sample_rate_hz=None,
            bitrate_bps=None,
            codec=None,
        )
    except OSError as exc:
        return AudioProbeRecord(
            probe_status="error",
            probe_error_code="symlink_loop"
            if _is_symlink_loop_oserror(exc)
            else "io_error",
            probe_backend=None,
            duration_sec=None,
            sample_rate_hz=None,
            bitrate_bps=None,
            codec=None,
        )

    if not stat.S_ISREG(st.st_mode):
        return AudioProbeRecord(
            probe_status="error",
            probe_error_code="not_regular_file",
            probe_backend=None,
            duration_sec=None,
            sample_rate_hz=None,
            bitrate_bps=None,
            codec=None,
        )

    mutagen_error: str | None = None
    if use_mutagen:
        dur, sr, br, codec, mutagen_error = _probe_with_mutagen(audio_path)
        if dur is not None:
            return AudioProbeRecord(
                probe_status="success",
                probe_error_code=None,
                probe_backend="mutagen",
                duration_sec=dur,
                sample_rate_hz=sr,
                bitrate_bps=br,
                codec=codec or "unknown",
                mutagen_error_code=None,
                ffprobe_attempted=False,
                ffprobe_error_code=None,
                fallback_used=False,
            )

    ffprobe_attempted = False
    ffprobe_error: str | None = None
    if use_ffprobe_fallback:
        exe = (
            ffprobe_executable
            if _ffprobe_checked
            else (
                ffprobe_executable
                if ffprobe_executable is not None
                else shutil.which("ffprobe")
            )
        )
        if exe is None:
            ffprobe_error = "ffprobe_unavailable"
        else:
            dur_ff, ffprobe_attempted, ffprobe_error = _probe_with_ffprobe(
                audio_path,
                ffprobe_executable=exe,
                timeout_sec=float(ffprobe_timeout_sec),
            )
            if dur_ff is not None:
                mutagen_attempted_and_failed = bool(
                    use_mutagen
                    and mutagen_error is not None
                    and mutagen_error != "mutagen_unavailable"
                )
                return AudioProbeRecord(
                    probe_status="success",
                    probe_error_code=None,
                    probe_backend="ffprobe",
                    duration_sec=dur_ff,
                    sample_rate_hz=None,
                    bitrate_bps=None,
                    codec="unknown",
                    mutagen_error_code=mutagen_error,
                    ffprobe_attempted=ffprobe_attempted,
                    ffprobe_error_code=None,
                    fallback_used=mutagen_attempted_and_failed,
                )

    final_err = _select_final_error_code(mutagen_error, ffprobe_error)
    return AudioProbeRecord(
        probe_status="error",
        probe_error_code=final_err,
        probe_backend=None,
        duration_sec=None,
        sample_rate_hz=None,
        bitrate_bps=None,
        codec=None,
        mutagen_error_code=mutagen_error,
        ffprobe_attempted=ffprobe_attempted,
        ffprobe_error_code=ffprobe_error,
        fallback_used=False,
    )


def detect_tukey_outliers(
    values: Sequence[int | float],
    *,
    iqr_factor: float = 1.5,
    dist: DistributionSummary | None = None,
) -> tuple[int, int, tuple[int, ...]]:
    """Phát hiện ngoại lệ Tukey nghiêm ngặt (`< Q1 - k*IQR`, `> Q3 + k*IQR`) không chia cho `IQR`."""
    if isinstance(iqr_factor, bool) or not isinstance(iqr_factor, (int, float)):
        raise AudioStatsError(
            "invalid_audio_config", "iqr_factor must be a positive finite number."
        )
    k = float(iqr_factor)
    if not math.isfinite(k) or k <= 0.0:
        raise AudioStatsError(
            "invalid_audio_config", "iqr_factor must be strictly greater than 0."
        )
    if not values:
        return 0, 0, ()
    summary = dist if dist is not None else compute_distribution_summary(values)
    if summary is None:
        return 0, 0, ()

    lower = summary.p25 - k * summary.iqr
    upper = summary.p75 + k * summary.iqr
    low_count = 0
    high_count = 0
    outlier_indices: list[int] = []
    for idx, val in enumerate(values):
        fval = float(val)
        if fval < lower:
            low_count += 1
            outlier_indices.append(idx)
        elif fval > upper:
            high_count += 1
            outlier_indices.append(idx)
    return low_count, high_count, tuple(outlier_indices)


def _clamp_correlation_stat(value: float, *, low: float, high: float) -> float | None:
    if not math.isfinite(value):
        return None
    if low - _CORR_CLAMP_TOL <= value < low:
        return low
    if high < value <= high + _CORR_CLAMP_TOL:
        return high
    if low <= value <= high:
        return value
    return None


def compute_pair_correlations(
    durations: Sequence[float],
    counts: Sequence[int | float],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Tính tương quan hai phía Pearson `r` và Spearman `ρ` cho các cặp đã ghép cùng bản ghi."""
    if len(durations) != len(counts):
        raise AudioStatsError(
            "invalid_numeric_value",
            "Paired duration and count vectors must have identical length.",
        )

    n_pairs = len(durations)
    if n_pairs < 2:
        empty = {
            "n_pairs": n_pairs,
            "coefficient": None,
            "p_value": None,
            "reason_code": "insufficient_pairs",
        }
        return dict(empty), dict(empty)

    x_arr = np.asarray([float(v) for v in durations], dtype=np.float64)
    y_arr = np.asarray([float(v) for v in counts], dtype=np.float64)
    if not np.all(np.isfinite(x_arr)) or not np.all(np.isfinite(y_arr)):
        raise AudioStatsError(
            "invalid_numeric_value",
            "Correlation input vectors must contain only finite numbers.",
        )

    if np.all(x_arr == x_arr[0]) or np.all(y_arr == y_arr[0]):
        const_res = {
            "n_pairs": n_pairs,
            "coefficient": None,
            "p_value": None,
            "reason_code": "constant_input",
        }
        return dict(const_res), dict(const_res)

    pr = scipy_stats.pearsonr(x_arr, y_arr, alternative="two-sided")
    r_val = _clamp_correlation_stat(float(pr.statistic), low=-1.0, high=1.0)
    p_pearson = _clamp_correlation_stat(float(pr.pvalue), low=0.0, high=1.0)
    if r_val is None or p_pearson is None:
        pearson_row = {
            "n_pairs": n_pairs,
            "coefficient": None,
            "p_value": None,
            "reason_code": "non_finite_result",
        }
    else:
        pearson_row = {
            "n_pairs": n_pairs,
            "coefficient": r_val,
            "p_value": p_pearson,
            "reason_code": None,
        }

    sr = scipy_stats.spearmanr(x_arr, y_arr, alternative="two-sided")
    rho_val = _clamp_correlation_stat(float(sr.statistic), low=-1.0, high=1.0)
    if n_pairs == 2:
        if rho_val is None:
            spearman_row = {
                "n_pairs": n_pairs,
                "coefficient": None,
                "p_value": None,
                "reason_code": "non_finite_result",
            }
        else:
            spearman_row = {
                "n_pairs": n_pairs,
                "coefficient": rho_val,
                "p_value": None,
                "reason_code": "undefined_p_value_n2",
            }
    else:
        p_spearman = _clamp_correlation_stat(float(sr.pvalue), low=0.0, high=1.0)
        if rho_val is None or p_spearman is None:
            spearman_row = {
                "n_pairs": n_pairs,
                "coefficient": None,
                "p_value": None,
                "reason_code": "non_finite_result",
            }
        else:
            spearman_row = {
                "n_pairs": n_pairs,
                "coefficient": rho_val,
                "p_value": p_spearman,
                "reason_code": None,
            }

    return pearson_row, spearman_row


def build_audio_row_index_map(corpus: LoadedCorpus) -> dict[int, str]:
    """Tái tạo ánh xạ nội bộ `row_no -> record_id` từ snapshot đang chạy (không xuất ra CSV/JSON)."""
    sorted_records = sorted(corpus.records, key=lambda rec: rec.record_id)
    return {idx: rec.record_id for idx, rec in enumerate(sorted_records, start=1)}


def _build_empty_audio_summary_df() -> pd.DataFrame:
    return pd.DataFrame(columns=list(AUDIO_SUMMARY_COLUMNS))


def _build_empty_audio_correlations_df() -> pd.DataFrame:
    return pd.DataFrame(columns=list(AUDIO_CORRELATIONS_COLUMNS))


def _make_audio_summary_dataframe(rows: list[dict[str, Any]]) -> pd.DataFrame:
    if not rows:
        return _build_empty_audio_summary_df()
    df = pd.DataFrame(rows, columns=list(AUDIO_SUMMARY_COLUMNS))
    df["row_no"] = df["row_no"].astype("int64")
    for bool_col in (
        "eligible",
        "ffprobe_attempted",
        "fallback_used",
        "original_usable",
        "any_outlier",
        "long_sparse_review",
    ):
        df[bool_col] = df[bool_col].astype("bool")
    for nullable_bool_col in (
        "ffprobe_available",
        "too_short_for_rate",
        "duration_outlier",
        "wpm_outlier",
        "cps_outlier",
    ):
        df[nullable_bool_col] = df[nullable_bool_col].astype("boolean")
    for int_col in (
        "sample_rate_hz",
        "bitrate_bps",
        "char_count_original",
        "word_count_original",
    ):
        df[int_col] = df[int_col].astype("Int64")
    for float_col in ("duration_sec", "words_per_minute", "chars_per_second"):
        df[float_col] = df[float_col].astype("float64")
    return df


def _make_audio_correlations_dataframe(rows: list[dict[str, Any]]) -> pd.DataFrame:
    if not rows:
        return _build_empty_audio_correlations_df()
    df = pd.DataFrame(rows, columns=list(AUDIO_CORRELATIONS_COLUMNS))
    df["n_pairs"] = df["n_pairs"].astype("int64")
    df["coefficient"] = df["coefficient"].astype("float64")
    df["p_value"] = df["p_value"].astype("float64")
    return df


def _compute_mutagen_runtime_version(use_mutagen: bool) -> tuple[bool, str | None]:
    if not use_mutagen:
        return False, None
    try:
        mutagen_mod, _ = _import_mutagen()
    except ImportError:
        return False, None
    ver = getattr(mutagen_mod, "version_string", None)
    return True, str(ver) if ver is not None else "installed"


def _build_resource_fingerprints(
    *,
    config: AnalysisConfig,
    mutagen_available: bool,
    mutagen_version: str | None,
    ffprobe_available: bool | None,
    summary_rows: list[dict[str, Any]],
) -> dict[str, str]:
    runtime_payload = {
        "use_mutagen": config.audio_analysis.use_mutagen,
        "mutagen_available": mutagen_available,
        "mutagen_version": mutagen_version,
        "use_ffprobe_fallback": config.audio_analysis.use_ffprobe_fallback,
        "ffprobe_available": ffprobe_available,
        "ffprobe_timeout_sec": float(config.audio_analysis.ffprobe_timeout_sec),
        "min_valid_duration_sec": float(config.audio_analysis.min_valid_duration_sec),
        "outlier_iqr_factor": float(config.audio_analysis.outlier_iqr_factor),
    }
    runtime_sha = hashlib.sha256(
        json.dumps(runtime_payload, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()

    metadata_entries = [
        {
            "row_no": r["row_no"],
            "extension_group": r["extension_group"],
            "eligible": r["eligible"],
            "probe_status": r["probe_status"],
            "probe_error_code": r["probe_error_code"],
            "probe_backend": r["probe_backend"],
            "duration_sec": r["duration_sec"],
            "sample_rate_hz": r["sample_rate_hz"],
            "bitrate_bps": r["bitrate_bps"],
            "codec": r["codec"],
        }
        for r in summary_rows
    ]
    metadata_sha = hashlib.sha256(
        json.dumps(metadata_entries, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    return {
        "probe_runtime": runtime_sha,
        "probe_metadata_digest": metadata_sha,
    }


def analyze_audio_stats(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    *,
    repo_root: Path | str | None = None,
) -> AudioStatsOutput:
    """Phân tích độ phủ audio, phân bố thời lượng, WPM/CPS, tương quan và ngoại lệ cấp bản ghi."""
    try:
        records, summary_report = validate_corpus_and_config(corpus, config)
    except TranscriptStatsError as exc:
        raise AudioStatsError(exc.error_code, exc.message) from None

    effective_root = (
        Path(repo_root).resolve(strict=False)
        if repo_root is not None
        else REPO_ROOT.resolve(strict=False)
    )
    raw_root = _resolve_safe_raw_data_dir(config, effective_root)

    audio_cfg = config.audio_analysis
    use_mutagen = bool(audio_cfg.use_mutagen)
    use_ffprobe = bool(audio_cfg.use_ffprobe_fallback)
    d_min = float(audio_cfg.min_valid_duration_sec)
    iqr_k = float(audio_cfg.outlier_iqr_factor)

    mutagen_available, mutagen_version = _compute_mutagen_runtime_version(use_mutagen)
    ffprobe_exe: str | None = shutil.which("ffprobe") if use_ffprobe else None
    ffprobe_available: bool | None = (ffprobe_exe is not None) if use_ffprobe else None

    warnings_list: list[str] = []
    if use_ffprobe and ffprobe_available is False:
        warnings_list.append("ffprobe_not_available_on_path")
    if use_mutagen and not mutagen_available:
        warnings_list.append("mutagen_not_available")

    has_usable_backend = bool(
        (use_mutagen and mutagen_available) or (use_ffprobe and ffprobe_available)
    )

    skip_text_sha256 = bool(
        summary_report.is_trial_run and summary_report.safe_config.skip_sha256
    )
    sorted_records = sorted(records, key=lambda rec: rec.record_id)

    # Kiểm kê tập ứng viên E trước khi quyết định skip nếu thiếu toàn bộ backend
    eligibility_list: list[tuple[ProcessedRecord, bool, str | None]] = []
    eligible_count = 0
    for rec in sorted_records:
        is_elig, inelig_reason = _check_audio_eligibility(rec)
        eligibility_list.append((rec, is_elig, inelig_reason))
        if is_elig:
            eligible_count += 1

    if eligible_count > 0 and not has_usable_backend:
        if not use_mutagen and not use_ffprobe:
            skip_reason = "all_audio_backends_disabled"
        elif not use_mutagen and use_ffprobe and ffprobe_available is False:
            skip_reason = "ffprobe_unavailable_and_mutagen_disabled"
        elif use_mutagen and not mutagen_available and not use_ffprobe:
            skip_reason = "mutagen_unavailable_and_ffprobe_disabled"
        else:
            skip_reason = "no_audio_backend_available"
        return AudioStatsOutput(
            result=None,
            audio_summary_df=_build_empty_audio_summary_df(),
            audio_correlations_df=_build_empty_audio_correlations_df(),
            warnings=tuple(warnings_list),
            ffprobe_available=ffprobe_available,
            resource_fingerprints={},
            has_any_usable_backend=False,
            module_skip_reason=skip_reason,
        )

    rows: list[dict[str, Any]] = []
    success_durations: list[float] = []
    success_row_indices: list[int] = []
    wpm_values: list[float] = []
    wpm_row_indices: list[int] = []
    cps_values: list[float] = []
    cps_row_indices: list[int] = []

    char_pair_d: list[float] = []
    char_pair_c: list[int] = []
    word_pair_d: list[float] = []
    word_pair_w: list[int] = []

    probed_success_count = 0
    probed_error_count = 0
    missing_or_ineligible_count = 0
    fallback_ffprobe_count = 0
    invalid_duration_count = 0

    for row_idx, (rec, is_elig, inelig_reason) in enumerate(eligibility_list):
        row_no = row_idx + 1
        ext_group = _extract_extension_group(rec.audio_rel_path)

        orig_usable = is_variant_usable(
            rec.has_original_docx,
            rec.original_state,
            rec.original_text,
            skip_sha256_allowed=skip_text_sha256,
        )
        char_orig = int(rec.char_count_original) if orig_usable else None
        word_orig = int(rec.word_count_original) if orig_usable else None

        if not is_elig:
            missing_or_ineligible_count += 1
            rows.append(
                {
                    "row_no": row_no,
                    "extension_group": ext_group,
                    "eligible": False,
                    "probe_status": "ineligible",
                    "probe_error_code": inelig_reason,
                    "probe_backend": None,
                    "mutagen_error_code": None,
                    "ffprobe_attempted": False,
                    "ffprobe_error_code": None,
                    "fallback_used": False,
                    "ffprobe_available": ffprobe_available,
                    "duration_sec": None,
                    "sample_rate_hz": None,
                    "bitrate_bps": None,
                    "codec": None,
                    "too_short_for_rate": None,
                    "original_usable": orig_usable,
                    "char_count_original": char_orig,
                    "word_count_original": word_orig,
                    "words_per_minute": None,
                    "chars_per_second": None,
                    "duration_outlier": None,
                    "wpm_outlier": None,
                    "cps_outlier": None,
                    "any_outlier": False,
                    "long_sparse_review": False,
                }
            )
            continue

        assert rec.audio_rel_path is not None
        validated_path, path_err = _validate_and_resolve_audio_path(
            rec.audio_rel_path,
            raw_root,
            expected_bytes=rec.audio_bytes,
        )
        if path_err is not None or validated_path is None:
            probed_error_count += 1
            rows.append(
                {
                    "row_no": row_no,
                    "extension_group": ext_group,
                    "eligible": True,
                    "probe_status": "error",
                    "probe_error_code": path_err or "unsafe_audio_path",
                    "probe_backend": None,
                    "mutagen_error_code": None,
                    "ffprobe_attempted": False,
                    "ffprobe_error_code": None,
                    "fallback_used": False,
                    "ffprobe_available": ffprobe_available,
                    "duration_sec": None,
                    "sample_rate_hz": None,
                    "bitrate_bps": None,
                    "codec": None,
                    "too_short_for_rate": None,
                    "original_usable": orig_usable,
                    "char_count_original": char_orig,
                    "word_count_original": word_orig,
                    "words_per_minute": None,
                    "chars_per_second": None,
                    "duration_outlier": None,
                    "wpm_outlier": None,
                    "cps_outlier": None,
                    "any_outlier": False,
                    "long_sparse_review": False,
                }
            )
            continue

        probe_rec = probe_audio_file(
            validated_path,
            use_mutagen=use_mutagen,
            use_ffprobe_fallback=use_ffprobe,
            ffprobe_timeout_sec=float(audio_cfg.ffprobe_timeout_sec),
            ffprobe_executable=ffprobe_exe,
            _ffprobe_checked=True,
        )

        if probe_rec.probe_status != "success" or probe_rec.duration_sec is None:
            probed_error_count += 1
            if probe_rec.probe_error_code == "invalid_duration":
                invalid_duration_count += 1
            rows.append(
                {
                    "row_no": row_no,
                    "extension_group": ext_group,
                    "eligible": True,
                    "probe_status": "error",
                    "probe_error_code": probe_rec.probe_error_code,
                    "probe_backend": None,
                    "mutagen_error_code": probe_rec.mutagen_error_code,
                    "ffprobe_attempted": probe_rec.ffprobe_attempted,
                    "ffprobe_error_code": probe_rec.ffprobe_error_code,
                    "fallback_used": False,
                    "ffprobe_available": ffprobe_available,
                    "duration_sec": None,
                    "sample_rate_hz": None,
                    "bitrate_bps": None,
                    "codec": None,
                    "too_short_for_rate": None,
                    "original_usable": orig_usable,
                    "char_count_original": char_orig,
                    "word_count_original": word_orig,
                    "words_per_minute": None,
                    "chars_per_second": None,
                    "duration_outlier": None,
                    "wpm_outlier": None,
                    "cps_outlier": None,
                    "any_outlier": False,
                    "long_sparse_review": False,
                }
            )
            continue

        probed_success_count += 1
        if probe_rec.fallback_used:
            fallback_ffprobe_count += 1

        d_val = float(probe_rec.duration_sec)
        too_short = d_val < d_min
        success_durations.append(d_val)
        success_row_indices.append(row_idx)

        wpm_val: float | None = None
        cps_val: float | None = None
        if not too_short and orig_usable:
            if word_orig is not None and word_orig > 0:
                wpm_val = 60.0 * float(word_orig) / d_val
                wpm_values.append(wpm_val)
                wpm_row_indices.append(row_idx)
                word_pair_d.append(d_val)
                word_pair_w.append(word_orig)
            if char_orig is not None and char_orig > 0:
                cps_val = float(char_orig) / d_val
                cps_values.append(cps_val)
                cps_row_indices.append(row_idx)
                char_pair_d.append(d_val)
                char_pair_c.append(char_orig)

        rows.append(
            {
                "row_no": row_no,
                "extension_group": ext_group,
                "eligible": True,
                "probe_status": "success",
                "probe_error_code": None,
                "probe_backend": probe_rec.probe_backend,
                "mutagen_error_code": probe_rec.mutagen_error_code,
                "ffprobe_attempted": probe_rec.ffprobe_attempted,
                "ffprobe_error_code": probe_rec.ffprobe_error_code,
                "fallback_used": probe_rec.fallback_used,
                "ffprobe_available": ffprobe_available,
                "duration_sec": d_val,
                "sample_rate_hz": probe_rec.sample_rate_hz,
                "bitrate_bps": probe_rec.bitrate_bps,
                "codec": probe_rec.codec or "unknown",
                "too_short_for_rate": too_short,
                "original_usable": orig_usable,
                "char_count_original": char_orig,
                "word_count_original": word_orig,
                "words_per_minute": wpm_val,
                "chars_per_second": cps_val,
                "duration_outlier": False,
                "wpm_outlier": False if wpm_val is not None else None,
                "cps_outlier": False if cps_val is not None else None,
                "any_outlier": False,
                "long_sparse_review": False,
            }
        )

    duration_stats = compute_distribution_summary(success_durations)
    wpm_stats = compute_distribution_summary(wpm_values)
    cps_stats = compute_distribution_summary(cps_values)

    _, _, dur_out_pos = detect_tukey_outliers(
        success_durations, iqr_factor=iqr_k, dist=duration_stats
    )
    _, _, wpm_out_pos = detect_tukey_outliers(
        wpm_values, iqr_factor=iqr_k, dist=wpm_stats
    )
    _, _, cps_out_pos = detect_tukey_outliers(
        cps_values, iqr_factor=iqr_k, dist=cps_stats
    )

    for pos in dur_out_pos:
        rows[success_row_indices[pos]]["duration_outlier"] = True
    for pos in wpm_out_pos:
        rows[wpm_row_indices[pos]]["wpm_outlier"] = True
    for pos in cps_out_pos:
        rows[cps_row_indices[pos]]["cps_outlier"] = True

    wpm_lower = (
        (wpm_stats.p25 - iqr_k * wpm_stats.iqr) if wpm_stats is not None else None
    )
    cps_lower = (
        (cps_stats.p25 - iqr_k * cps_stats.iqr) if cps_stats is not None else None
    )

    outlier_count = 0
    for row in rows:
        is_any = bool(
            row["duration_outlier"] is True
            or row["wpm_outlier"] is True
            or row["cps_outlier"] is True
        )
        row["any_outlier"] = is_any
        if is_any:
            outlier_count += 1

        if (
            duration_stats is not None
            and row["duration_sec"] is not None
            and float(row["duration_sec"]) > duration_stats.p75 + _ORDER_TOL
        ):
            sparse_wpm = (
                wpm_lower is not None
                and row["words_per_minute"] is not None
                and float(row["words_per_minute"]) < wpm_lower
            )
            sparse_cps = (
                cps_lower is not None
                and row["chars_per_second"] is not None
                and float(row["chars_per_second"]) < cps_lower
            )
            if sparse_wpm or sparse_cps:
                row["long_sparse_review"] = True

    char_pearson, char_spearman = compute_pair_correlations(char_pair_d, char_pair_c)
    word_pearson, word_spearman = compute_pair_correlations(word_pair_d, word_pair_w)

    corr_rows: list[dict[str, Any]] = [
        {
            "text_metric": "char_count_original",
            "method": "pearson",
            **char_pearson,
        },
        {
            "text_metric": "char_count_original",
            "method": "spearman",
            **char_spearman,
        },
        {
            "text_metric": "word_count_original",
            "method": "pearson",
            **word_pearson,
        },
        {
            "text_metric": "word_count_original",
            "method": "spearman",
            **word_spearman,
        },
    ]

    if eligible_count == 0:
        warnings_list.append("no_eligible_audio_records")
    elif probed_success_count == 0:
        warnings_list.append("no_valid_audio_durations")

    result = AudioStatsResult(
        eligible_audio_count=eligible_count,
        probed_success_count=probed_success_count,
        probed_error_count=probed_error_count,
        missing_or_ineligible_count=missing_or_ineligible_count,
        fallback_ffprobe_count=fallback_ffprobe_count,
        invalid_duration_count=invalid_duration_count,
        duration_sec_stats=duration_stats,
        wpm_original_stats=wpm_stats,
        cps_original_stats=cps_stats,
        pearson_duration_char_r=char_pearson["coefficient"],
        pearson_p_value=char_pearson["p_value"],
        spearman_duration_char_rho=char_spearman["coefficient"],
        spearman_p_value=char_spearman["p_value"],
        outlier_count=outlier_count,
    )

    summary_df = _make_audio_summary_dataframe(rows)
    correlations_df = _make_audio_correlations_dataframe(corr_rows)
    fingerprints = _build_resource_fingerprints(
        config=config,
        mutagen_available=mutagen_available,
        mutagen_version=mutagen_version,
        ffprobe_available=ffprobe_available,
        summary_rows=rows,
    )

    return AudioStatsOutput(
        result=result,
        audio_summary_df=summary_df,
        audio_correlations_df=correlations_df,
        warnings=tuple(warnings_list),
        ffprobe_available=ffprobe_available,
        resource_fingerprints=fingerprints,
        has_any_usable_backend=True,
        module_skip_reason=None,
    )
