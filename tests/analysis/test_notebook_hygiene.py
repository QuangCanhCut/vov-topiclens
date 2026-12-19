"""Kiểm thử cấu trúc, vệ sinh bảo mật, thực thi kernel và chặn lệch phiên bản cho 4 notebooks (Step 10A).

Tách bạch rõ 4 lớp kiểm thử:
1. Structure Validation (`nbformat` v4, đủ 4 notebook bắt buộc, cấu trúc Markdown/Code, ID cell duy nhất).
2. Hygiene Validation (output rỗng, `execution_count=None`, chặn widgets/attachments/base64,
   đường dẫn cá nhân Windows/UNC/Unix, ID 24-hex độc lập, credential/token, URL nội bộ,
   mẫu nhạy cảm giả lập — không báo nhầm SHA-256 64-hex hoặc Git SHA-1 40-hex; test âm + test dương).
3. Kernel Execution Validation (`nbclient` trong tiến trình kernel cô lập từ cả `root` và `notebooks/`
   trên bản sao tạm; không sửa notebook thật trong repository).
4. Synthetic E2E Verification & Tamper/Mismatch Blocking (chặn thiếu bundle chính thức, sửa CSV,
   lệch config snapshot, lệch input Phase 02, và dữ liệu `trial` ở chế độ `official` ngay tại cell đầu).

Toàn bộ dữ liệu kiểm thử là synthetic offline trong `tmp_path`; tuyệt đối không mở dữ liệu VOV thật.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import logging
import os
import re
import shutil
import stat
import sys
import warnings
import wave
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import nbformat
import pytest
import yaml

from scripts import run_eda as cli_eda
from vov_data_analysis.config import REPO_ROOT as REAL_REPO_ROOT
from vov_data_preprocessing.deduplicator import compute_exact_text_hash
from vov_data_preprocessing.normalizer import normalize_for_exact_match
from vov_data_preprocessing.schemas import (
    FileStateSummary,
    ProcessedRecord,
    QualityFlag,
    make_record_id,
)

NOTEBOOKS_DIR = REAL_REPO_ROOT / "notebooks"
REQUIRED_NOTEBOOKS: tuple[str, ...] = (
    "01_corpus_overview.ipynb",
    "02_transcript_length_and_asr_quality.ipynb",
    "03_dedup_audit.ipynb",
    "04_topic_discovery.ipynb",
)

# Các mẫu phát hiện rò rỉ (không in chuỗi khớp ra báo cáo lỗi).
_WINDOWS_DRIVE_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]")
_UNC_PATH_RE = re.compile(r"\\\\[A-Za-z0-9_.$ -]+[\\/][A-Za-z0-9_.$ -]+")
_UNIX_PERSONAL_OR_FILE_URI_RE = re.compile(
    r"(?i)(?:/Users/|/home/|/mnt/[a-z]/)[A-Za-z0-9_.-]+|file:///[A-Za-z]:"
)
# Chặn chuỗi 24-hex độc lập hoặc dạng `rec_<24-hex>`; tránh bắt nhầm SHA-1 (40-hex) & SHA-256 (64-hex).
_HEX_24_STANDALONE_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{24}(?![0-9a-fA-F])")
_CREDENTIAL_PATTERN_RE = re.compile(
    r"(?i)(?:"
    r"['\"]?\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|secret[_-]?key|client[_-]?secret|password|passwd|cookie|session[_-]?id|authorization)\b['\"]?\s*[:=]\s*"
    r"(?:['\"][^'\"\s](?:[^'\"]{2,}[^'\"\s])?['\"]|(?!None\b|null\b|False\b|false\b|True\b|true\b)[^\s,'\"}\]]{4,})"
    r"|\bsk-[A-Za-z0-9]{16,}\b"
    r"|\bhf_[A-Za-z0-9]{16,}\b"
    r"|\bghp_[A-Za-z0-9]{20,}\b"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
    r")"
)
_INTERNAL_URL_RE = re.compile(
    r"(?i)https?://(?:"
    r"localhost"
    r"|127\.0\.0\.1"
    r"|10(?:\.\d{1,3}){3}"
    r"|192\.168(?:\.\d{1,3}){2}"
    r"|172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2}"
    r"|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:internal|local|corp|lan|intranet)"
    r")(?:[:/]|$)"
)
_PROTECTED_COLLECTOR_REF_RE = re.compile(
    r"(?i)(?:selectors\.json|state\.sqlite3|vov_data_collector[\\/]+data)"
)
_BASE64_EMBED_RE = re.compile(r"(?i)data:image/[a-z0-9+.-]+;base64,")
_DEFAULT_SENSITIVE_MARKERS: tuple[str, ...] = (
    "SYNTHETIC_SENSITIVE_TRANSCRIPT_DO_NOT_COMMIT",
)
_RAW_CELL_ID_SCHEMA_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_FORBIDDEN_METADATA_KEYS = frozenset(
    {"widgets", "application/vnd.jupyter.widget-state+json"}
)


@dataclass(frozen=True)
class NotebookHygieneViolation:
    """Mô tả vi phạm vệ sinh chỉ gồm vị trí và loại lỗi (tuyệt đối không in nội dung)."""

    notebook_name: str
    cell_index: int | None
    violation_kind: str

    def format_safe(self) -> str:
        loc = f"cell={self.cell_index}" if self.cell_index is not None else "file"
        return f"{self.notebook_name} [{loc}] -> {self.violation_kind}"


def _format_violations(violations: Sequence[NotebookHygieneViolation]) -> str:
    return "\n".join(v.format_safe() for v in violations)


def _iter_json_strings(obj: Any) -> list[str]:
    """Thu thập toàn bộ khóa và giá trị chuỗi bên trong metadata/JSON lồng nhau."""
    found: list[str] = []
    if isinstance(obj, str):
        found.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                found.append(k)
            found.extend(_iter_json_strings(v))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            found.extend(_iter_json_strings(item))
    return found


def _has_forbidden_metadata_key(obj: Any) -> bool:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.casefold() in _FORBIDDEN_METADATA_KEYS:
                return True
            if _has_forbidden_metadata_key(v):
                return True
    elif isinstance(obj, (list, tuple)):
        return any(_has_forbidden_metadata_key(item) for item in obj)
    return False


def _scan_text_for_hygiene(
    text: str,
    *,
    notebook_name: str,
    cell_index: int | None,
    sensitive_markers: Sequence[str],
    allow_collector_doc_ref: bool = False,
) -> list[NotebookHygieneViolation]:
    violations: list[NotebookHygieneViolation] = []
    if _BASE64_EMBED_RE.search(text):
        violations.append(
            NotebookHygieneViolation(notebook_name, cell_index, "embedded_base64_image")
        )
    if _WINDOWS_DRIVE_PATH_RE.search(text):
        violations.append(
            NotebookHygieneViolation(notebook_name, cell_index, "windows_local_path")
        )
    if _UNC_PATH_RE.search(text):
        violations.append(
            NotebookHygieneViolation(notebook_name, cell_index, "unc_network_path")
        )
    if _UNIX_PERSONAL_OR_FILE_URI_RE.search(text):
        violations.append(
            NotebookHygieneViolation(
                notebook_name, cell_index, "unix_personal_or_file_uri_path"
            )
        )
    if _HEX_24_STANDALONE_RE.search(text):
        violations.append(
            NotebookHygieneViolation(notebook_name, cell_index, "standalone_24hex_id")
        )
    if _CREDENTIAL_PATTERN_RE.search(text):
        violations.append(
            NotebookHygieneViolation(
                notebook_name, cell_index, "credential_or_token_pattern"
            )
        )
    if _INTERNAL_URL_RE.search(text):
        violations.append(
            NotebookHygieneViolation(notebook_name, cell_index, "internal_url_pattern")
        )
    if not allow_collector_doc_ref and _PROTECTED_COLLECTOR_REF_RE.search(text):
        violations.append(
            NotebookHygieneViolation(
                notebook_name, cell_index, "protected_collector_reference"
            )
        )
    text_cf = text.casefold()
    for marker in sensitive_markers:
        if marker and marker.casefold() in text_cf:
            violations.append(
                NotebookHygieneViolation(
                    notebook_name, cell_index, "sensitive_transcript_marker"
                )
            )
            break
    return violations


def _has_kernel_execution_deps() -> bool:
    return (
        importlib.util.find_spec("nbclient") is not None
        and importlib.util.find_spec("ipykernel") is not None
    )


def _require_kernel_execution_deps() -> tuple[Any, type[Exception]]:
    if not _has_kernel_execution_deps():
        pytest.skip(
            "SKIPPED [INCOMPLETE_ACCEPTANCE]: Thiếu nbclient hoặc ipykernel — "
            "chưa đủ điều kiện nghiệm thu thực thi kernel Step 10A."
        )
    import nbclient as _nbclient_mod
    from nbclient.exceptions import CellExecutionError as _CellExecutionError

    return _nbclient_mod, _CellExecutionError


def _is_reparse_or_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(os.path, "isjunction", None)
        if callable(is_junction) and is_junction(path):
            return True
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return True
        reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0
        file_attrs = getattr(st, "st_file_attributes", None) or 0
        return bool(reparse_attr and (file_attrs & reparse_attr))
    except OSError:
        return False


def validate_notebook_structure(
    nb_path: Path,
    *,
    display_name: str | None = None,
    sensitive_markers: Sequence[str] = _DEFAULT_SENSITIVE_MARKERS,
) -> tuple[nbformat.NotebookNode | None, list[NotebookHygieneViolation]]:
    """Lớp 1: Xác thực `cell.id` trên JSON gốc trước `nbformat.reads` và kiểm định `nbformat` v4 (không sửa file)."""
    name = display_name if display_name is not None else nb_path.name
    violations: list[NotebookHygieneViolation] = []
    try:
        raw_text = nb_path.read_text(encoding="utf-8")
        raw_json = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, [
            NotebookHygieneViolation(name, None, "invalid_utf8_or_json_format")
        ]

    if not isinstance(raw_json, dict) or raw_json.get("nbformat") != 4:
        return None, [NotebookHygieneViolation(name, None, "not_nbformat_v4")]

    raw_cells = raw_json.get("cells")
    minor = raw_json.get("nbformat_minor", 0)
    requires_cell_id = isinstance(minor, int) and minor >= 5
    seen_raw_ids: set[str] = set()
    if isinstance(raw_cells, list):
        for idx, raw_cell in enumerate(raw_cells):
            if not isinstance(raw_cell, dict):
                violations.append(
                    NotebookHygieneViolation(name, idx, "invalid_raw_cell_object")
                )
                continue
            if "id" not in raw_cell or raw_cell.get("id") is None:
                if requires_cell_id:
                    violations.append(
                        NotebookHygieneViolation(name, idx, "missing_required_cell_id")
                    )
            else:
                raw_cid = raw_cell.get("id")
                if not isinstance(raw_cid, str) or not raw_cid.strip():
                    violations.append(
                        NotebookHygieneViolation(name, idx, "invalid_cell_id_format")
                    )
                else:
                    violations.extend(
                        _scan_text_for_hygiene(
                            raw_cid,
                            notebook_name=name,
                            cell_index=idx,
                            sensitive_markers=sensitive_markers,
                        )
                    )
                    if raw_cid in seen_raw_ids:
                        violations.append(
                            NotebookHygieneViolation(name, idx, "duplicate_cell_id")
                        )
                    seen_raw_ids.add(raw_cid)
                    if requires_cell_id and not _RAW_CELL_ID_SCHEMA_RE.fullmatch(
                        raw_cid
                    ):
                        violations.append(
                            NotebookHygieneViolation(
                                name, idx, "invalid_cell_id_format"
                            )
                        )

    # Thay cell.id bằng placeholder an toàn trên bản sao trong bộ nhớ trước khi gọi nbformat
    # để nbformat không thể phát warning chứa raw ID nhạy cảm/trùng lặp; không sửa file trên đĩa.
    nb_dict_for_nbformat = dict(raw_json)
    if isinstance(raw_cells, list):
        nb_dict_for_nbformat["cells"] = [
            {**raw_cell, "id": f"hygiene-cell-{idx}"}
            if isinstance(raw_cell, dict)
            else raw_cell
            for idx, raw_cell in enumerate(raw_cells)
        ]

    try:
        with warnings.catch_warnings(record=True):
            warnings.simplefilter("always")
            nb = nbformat.reads(json.dumps(nb_dict_for_nbformat), as_version=4)
            nbformat.validate(nb)
    except (nbformat.ValidationError, ValueError, TypeError):
        violations.append(
            NotebookHygieneViolation(name, None, "nbformat_schema_validation_failed")
        )
        return None, violations

    if not nb.cells:
        violations.append(NotebookHygieneViolation(name, None, "empty_notebook_cells"))
        return nb, violations

    has_markdown = False
    has_code = False
    for cell in nb.cells:
        ctype = cell.get("cell_type")
        if ctype == "markdown":
            has_markdown = True
        elif ctype == "code":
            has_code = True

    if not has_markdown:
        violations.append(NotebookHygieneViolation(name, None, "missing_markdown_cell"))
    if not has_code:
        violations.append(NotebookHygieneViolation(name, None, "missing_code_cell"))

    return nb, violations


def inspect_notebook_hygiene(
    nb_path: Path,
    *,
    display_name: str | None = None,
    sensitive_markers: Sequence[str] = _DEFAULT_SENSITIVE_MARKERS,
) -> list[NotebookHygieneViolation]:
    """Lớp 2: Kiểm tra vệ sinh toàn diện file `.ipynb` (không in nội dung khi báo lỗi)."""
    name = display_name if display_name is not None else nb_path.name
    nb, violations = validate_notebook_structure(
        nb_path,
        display_name=name,
        sensitive_markers=sensitive_markers,
    )
    if nb is None:
        return violations

    # File-level metadata
    file_meta = nb.get("metadata") or {}
    if _has_forbidden_metadata_key(file_meta):
        violations.append(
            NotebookHygieneViolation(name, None, "forbidden_widget_metadata")
        )
    for meta_str in _iter_json_strings(file_meta):
        violations.extend(
            _scan_text_for_hygiene(
                meta_str,
                notebook_name=name,
                cell_index=None,
                sensitive_markers=sensitive_markers,
            )
        )

    # Per-cell checks
    for idx, cell in enumerate(nb.cells):
        ctype = cell.get("cell_type")
        if ctype == "code":
            outputs = cell.get("outputs", None)
            if not isinstance(outputs, list) or len(outputs) > 0:
                violations.append(
                    NotebookHygieneViolation(name, idx, "non_empty_cell_outputs")
                )
            if cell.get("execution_count", None) is not None:
                violations.append(
                    NotebookHygieneViolation(name, idx, "non_null_execution_count")
                )
        else:
            if "outputs" in cell and cell.get("outputs"):
                violations.append(
                    NotebookHygieneViolation(name, idx, "unexpected_non_code_outputs")
                )
            if "execution_count" in cell and cell.get("execution_count") is not None:
                violations.append(
                    NotebookHygieneViolation(
                        name, idx, "unexpected_non_code_execution_count"
                    )
                )

        attachments = cell.get("attachments", None)
        if attachments:
            violations.append(
                NotebookHygieneViolation(name, idx, "non_empty_cell_attachments")
            )

        cell_meta = cell.get("metadata") or {}
        if _has_forbidden_metadata_key(cell_meta):
            violations.append(
                NotebookHygieneViolation(name, idx, "forbidden_cell_widget_metadata")
            )
        for meta_str in _iter_json_strings(cell_meta):
            violations.extend(
                _scan_text_for_hygiene(
                    meta_str,
                    notebook_name=name,
                    cell_index=idx,
                    sensitive_markers=sensitive_markers,
                )
            )

        source_text = cell.get("source", "")
        if isinstance(source_text, str):
            violations.extend(
                _scan_text_for_hygiene(
                    source_text,
                    notebook_name=name,
                    cell_index=idx,
                    sensitive_markers=sensitive_markers,
                )
            )
        else:
            violations.append(
                NotebookHygieneViolation(name, idx, "invalid_cell_source_type")
            )

    return violations


def scan_notebooks_directory(
    notebooks_dir: Path,
    *,
    required_names: Sequence[str] = REQUIRED_NOTEBOOKS,
    sensitive_markers: Sequence[str] = _DEFAULT_SENSITIVE_MARKERS,
) -> list[NotebookHygieneViolation]:
    """Quét đệ quy 100% file `.ipynb` trong `notebooks/` (không theo symlink/junction, đòi đủ 4 tên ở gốc)."""
    if not notebooks_dir.is_dir() or _is_reparse_or_link(notebooks_dir):
        return [
            NotebookHygieneViolation(
                notebooks_dir.name, None, "missing_or_unsafe_notebooks_directory"
            )
        ]

    resolved_root = notebooks_dir.resolve(strict=False)
    violations: list[NotebookHygieneViolation] = []
    discovered_nbs: list[tuple[str, Path]] = []
    root_nb_names: set[str] = set()

    for current_root, dir_names, file_names in os.walk(
        notebooks_dir, topdown=True, followlinks=False
    ):
        cur = Path(current_root)
        kept_dirs: list[str] = []
        for d_name in sorted(dir_names):
            d_path = cur / d_name
            rel_dir = d_path.relative_to(notebooks_dir).as_posix()
            if _is_reparse_or_link(d_path):
                violations.append(
                    NotebookHygieneViolation(
                        rel_dir, None, "symlink_or_reparse_entry_forbidden"
                    )
                )
                continue
            try:
                d_path.resolve(strict=False).relative_to(resolved_root)
            except ValueError:
                violations.append(
                    NotebookHygieneViolation(
                        rel_dir, None, "symlink_or_reparse_entry_forbidden"
                    )
                )
                continue
            kept_dirs.append(d_name)
        dir_names[:] = kept_dirs

        for f_name in sorted(file_names):
            if not f_name.casefold().endswith(".ipynb"):
                continue
            f_path = cur / f_name
            rel_nb = f_path.relative_to(notebooks_dir).as_posix()
            if _is_reparse_or_link(f_path):
                violations.append(
                    NotebookHygieneViolation(
                        rel_nb, None, "symlink_or_reparse_entry_forbidden"
                    )
                )
                continue
            try:
                f_path.resolve(strict=False).relative_to(resolved_root)
            except ValueError:
                violations.append(
                    NotebookHygieneViolation(
                        rel_nb, None, "symlink_or_reparse_entry_forbidden"
                    )
                )
                continue
            discovered_nbs.append((rel_nb, f_path))
            if cur == notebooks_dir:
                root_nb_names.add(f_name)

    if not discovered_nbs and not violations:
        return [
            NotebookHygieneViolation(
                notebooks_dir.name, None, "no_notebooks_found_empty_pass_forbidden"
            )
        ]

    for req_name in required_names:
        if req_name not in root_nb_names:
            violations.append(
                NotebookHygieneViolation(req_name, None, "missing_required_notebook")
            )

    for rel_nb, nb_path in discovered_nbs:
        violations.extend(
            inspect_notebook_hygiene(
                nb_path,
                display_name=rel_nb,
                sensitive_markers=sensitive_markers,
            )
        )
    return violations


# ==============================================================================
# Lớp 1 & Lớp 2: Kiểm thử dương trên `notebooks/` thật
# ==============================================================================


def test_required_notebooks_exist_and_pass_structure_validation() -> None:
    """Lớp 1 (Structure): Đủ 4 notebook bắt buộc và toàn bộ `.ipynb` hợp lệ `nbformat` v4."""
    assert NOTEBOOKS_DIR.is_dir()
    found_paths = sorted(NOTEBOOKS_DIR.glob("*.ipynb"))
    assert found_paths, "notebooks/ must contain at least one .ipynb file."
    found_names = {p.name for p in found_paths}
    for req in REQUIRED_NOTEBOOKS:
        assert req in found_names, f"Missing required notebook: {req}"

    all_violations: list[NotebookHygieneViolation] = []
    for nb_path in found_paths:
        _, vlist = validate_notebook_structure(nb_path)
        all_violations.extend(vlist)
    assert not all_violations, _format_violations(all_violations)


def test_all_notebooks_pass_hygiene_validation() -> None:
    """Lớp 2 (Hygiene): 100% file `.ipynb` trong `notebooks/` sạch outputs, metadata, path, ID."""
    violations = scan_notebooks_directory(NOTEBOOKS_DIR)
    assert not violations, _format_violations(violations)


# ==============================================================================
# Lớp 2: Kiểm thử âm trong `tmp_path` & không bắt nhầm SHA-256 / SHA-1
# ==============================================================================


def _make_clean_nb() -> nbformat.NotebookNode:
    nb = nbformat.v4.new_notebook()
    nb.metadata = {
        "kernelspec": {
            "display_name": "Python 3",
            "language": "python",
            "name": "python3",
        },
        "language_info": {"name": "python"},
    }
    nb.cells = [
        nbformat.v4.new_markdown_cell("# Demo sạch\n\nKiểm tra vệ sinh synthetic."),
        nbformat.v4.new_code_cell("x = 1 + 1\nassert x == 2\n"),
    ]
    nbformat.validate(nb)
    return nb


def test_hygiene_allows_sha256_and_git_sha1_without_false_positive(
    tmp_path: Path,
) -> None:
    """Không được nhận nhầm digest SHA-256 (64-hex) hoặc Git commit SHA-1 (40-hex) thành ID 24-hex."""
    nb = _make_clean_nb()
    sha256_sample = "a" * 64
    sha1_sample = "b" * 40
    nb.cells[
        0
    ].source = (
        f"Ví dụ hash tổng hợp SHA-256: `{sha256_sample}` và SHA-1: `{sha1_sample}`."
    )
    nb.cells[
        1
    ].source = f"EXPECTED_HASH = '{sha256_sample}'\nGIT_REF = '{sha1_sample}'\n"
    target = tmp_path / "clean_hashes.ipynb"
    target.write_text(nbformat.writes(nb), encoding="utf-8")

    violations = inspect_notebook_hygiene(target)
    assert violations == [], _format_violations(violations)


def test_hygiene_rejects_empty_directory_and_missing_required(tmp_path: Path) -> None:
    """Thư mục rỗng hoặc thiếu tên bắt buộc phải bị từ chối (cấm pass rỗng)."""
    empty_dir = tmp_path / "empty_nbs"
    empty_dir.mkdir()
    v_empty = scan_notebooks_directory(empty_dir)
    assert any(
        v.violation_kind == "no_notebooks_found_empty_pass_forbidden" for v in v_empty
    )

    partial_dir = tmp_path / "partial_nbs"
    partial_dir.mkdir()
    (partial_dir / REQUIRED_NOTEBOOKS[0]).write_text(
        nbformat.writes(_make_clean_nb()), encoding="utf-8"
    )
    v_partial = scan_notebooks_directory(partial_dir)
    missing_kinds = [
        (v.notebook_name, v.violation_kind)
        for v in v_partial
        if v.violation_kind == "missing_required_notebook"
    ]
    assert len(missing_kinds) == len(REQUIRED_NOTEBOOKS) - 1


@pytest.mark.parametrize(
    ("mutator_name", "expected_kind", "secret_probe"),
    [
        ("outputs", "non_empty_cell_outputs", "SECRET_OUTPUT_LEAK_TOKEN"),
        ("exec_count", "non_null_execution_count", ""),
        ("file_widgets", "forbidden_widget_metadata", "WIDGET_SECRET_STATE"),
        ("cell_widgets", "forbidden_cell_widget_metadata", "CELL_WIDGET_SECRET"),
        ("attachments", "non_empty_cell_attachments", "ATTACH_BASE64_PAYLOAD"),
        ("win_path", "windows_local_path", "G:\\PRIVATE\\USER_FOLDER"),
        ("unc_path", "unc_network_path", "\\\\internal-srv\\share"),
        ("unix_home", "unix_personal_or_file_uri_path", "/Users/alice_private"),
        ("hex24", "standalone_24hex_id", "0123456789abcdef01234567"),
        ("rec_hex24", "standalone_24hex_id", "rec_abcdef0123456789abcdef01"),
        (
            "credential",
            "credential_or_token_pattern",
            "api_key = 'sk-1234567890abcdef'",
        ),
        ("internal_url", "internal_url_pattern", "http://192.168.10.25/internal"),
        ("collector_ref", "protected_collector_reference", "selectors.json"),
        (
            "sensitive_marker",
            "sensitive_transcript_marker",
            "SYNTHETIC_SENSITIVE_TRANSCRIPT_DO_NOT_COMMIT",
        ),
        ("embed_base64", "embedded_base64_image", "data:image/png;base64,AAAA"),
    ],
)
def test_hygiene_negative_cases_detect_violation_without_leaking_content(
    tmp_path: Path,
    mutator_name: str,
    expected_kind: str,
    secret_probe: str,
) -> None:
    """Test âm: phát hiện đúng loại vi phạm và tuyệt đối không in chuỗi vi phạm ra thông báo."""
    nb = _make_clean_nb()
    if mutator_name == "outputs":
        nb.cells[1].outputs = [
            nbformat.v4.new_output("stream", name="stdout", text=secret_probe)
        ]
    elif mutator_name == "exec_count":
        nb.cells[1].execution_count = 3
    elif mutator_name == "file_widgets":
        nb.metadata["widgets"] = {"state": secret_probe}
    elif mutator_name == "cell_widgets":
        nb.cells[1].metadata["widgets"] = {"model": secret_probe}
    elif mutator_name == "attachments":
        nb.cells[0]["attachments"] = {
            "img.png": {"image/png": secret_probe},
        }
    elif mutator_name == "win_path":
        nb.cells[1].source = f"BAD = r'{secret_probe}\\file.txt'\n"
    elif mutator_name == "unc_path":
        nb.cells[1].source = f"BAD = r'{secret_probe}\\data'\n"
    elif mutator_name == "unix_home":
        nb.cells[0].source = f"Path: {secret_probe}/notes"
    elif mutator_name == "hex24":
        nb.cells[1].source = f"DOC = '{secret_probe}'\n"
    elif mutator_name == "rec_hex24":
        nb.cells[1].source = f"RID = '{secret_probe}'\n"
    elif mutator_name == "credential":
        nb.cells[1].source = f"{secret_probe}\n"
    elif mutator_name == "internal_url":
        nb.cells[0].source = f"Endpoint {secret_probe}"
    elif mutator_name == "collector_ref":
        nb.cells[0].source = f"Không đọc {secret_probe}"
    elif mutator_name == "sensitive_marker":
        nb.cells[0].source = f"Mẫu cấm: {secret_probe}"
    elif mutator_name == "embed_base64":
        nb.cells[0].source = f"![x]({secret_probe})"

    target = tmp_path / f"bad_{mutator_name}.ipynb"
    target.write_text(nbformat.writes(nb), encoding="utf-8")

    violations = inspect_notebook_hygiene(target)
    assert any(v.violation_kind == expected_kind for v in violations), (
        f"Expected {expected_kind}, got {_format_violations(violations)}"
    )
    safe_msg = _format_violations(violations)
    if secret_probe:
        assert secret_probe not in safe_msg
    assert f"bad_{mutator_name}.ipynb" in safe_msg


# ==============================================================================
# Helpers cho Lớp 3 & Lớp 4: Synthetic E2E + thực thi `nbclient` cô lập
# ==============================================================================


def _write_synthetic_pcm_wav(target: Path, duration_sec: float, sr: int = 8000) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    n_frames = max(1, round(duration_sec * sr))
    with wave.open(str(target), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00" * n_frames)
    return target.stat().st_size


def _copy_distinct_mock_tokenizers_with_qwen(
    tmp_repo: Path,
) -> tuple[Path, Path, Path]:
    mock_src = REAL_REPO_ROOT / "tests" / "fixtures" / "synthetic" / "mock_tokenizer"
    phobert_dir = tmp_repo / "local_toks" / "phobert"
    bamibert_dir = tmp_repo / "local_toks" / "bamibert"
    qwen_dir = tmp_repo / "local_toks" / "qwen3"
    for dst in (phobert_dir, bamibert_dir, qwen_dir):
        dst.mkdir(parents=True, exist_ok=True)
        for fn in (
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
        ):
            shutil.copy2(mock_src / fn, dst / fn)

    bami_tok = json.loads((bamibert_dir / "tokenizer.json").read_text(encoding="utf-8"))
    bami_tok["model"]["vocab"]["bami_marker_tok"] = 999
    (bamibert_dir / "tokenizer.json").write_text(
        json.dumps(bami_tok, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    qwen_tok = json.loads((qwen_dir / "tokenizer.json").read_text(encoding="utf-8"))
    qwen_tok["model"]["vocab"]["qwen_marker_tok"] = 1001
    (qwen_dir / "tokenizer.json").write_text(
        json.dumps(qwen_tok, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return phobert_dir, bamibert_dir, qwen_dir


def _write_fake_site_for_notebook_kernel(site_dir: Path) -> Path:
    """Tạo gói `transformers` và `pyvi` giả lập cục bộ cho subprocess kernel (không tải mạng)."""
    if site_dir.exists():
        shutil.rmtree(site_dir)
    site_dir.mkdir(parents=True, exist_ok=True)

    tf_pkg = site_dir / "transformers"
    tf_pkg.mkdir()
    (tf_pkg / "__init__.py").write_text(
        (
            "__version__ = '4.51.0-nbtest'\n"
            "class _MockTok:\n"
            "    chat_template = 'nbtest_qwen_template_v1'\n"
            "    def encode(self, text, *, add_special_tokens=True, truncation=False, padding=False):\n"
            "        content = [100 + i for i in range(len(text.split()))]\n"
            "        return ([2] + content + [3]) if add_special_tokens else content\n"
            "    def apply_chat_template(self, messages, *, tokenize=True, add_generation_prompt=True,\n"
            "                            enable_thinking=False, truncation=False, padding=False, return_dict=False):\n"
            "        total_words = sum(len(str(m.get('content', '')).split()) for m in messages)\n"
            "        return [1] * (total_words + 6)\n"
            "class AutoTokenizer:\n"
            "    @staticmethod\n"
            "    def from_pretrained(path, **kwargs):\n"
            "        return _MockTok()\n"
        ),
        encoding="utf-8",
    )

    pv_pkg = site_dir / "pyvi"
    pv_pkg.mkdir()
    (pv_pkg / "__init__.py").write_text(
        "__version__ = '0.1.1-nbtest'\n", encoding="utf-8"
    )
    (pv_pkg / "ViTokenizer.py").write_text(
        (
            "def tokenize(text):\n"
            "    w = text.split()\n"
            "    return (f'{w[0]}_{w[1]} ' + ' '.join(w[2:])) if len(w) >= 2 else text\n"
        ),
        encoding="utf-8",
    )
    return site_dir


def _build_rich_step10_records(tmp_repo: Path) -> list[ProcessedRecord]:
    """Tạo 16 bản ghi synthetic phủ đủ 7 module, 5 dải CER, template lặp, multi-cluster & anomalies."""
    prefix_tpl = "Chào mừng quý vị đến với bản tin thời sự tổng hợp sáng nay "
    suffix_tpl = " cảm ơn quý thính giả đã quan tâm theo dõi chương trình."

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
        extra_flags: tuple[QualityFlag, ...] = (),
        pair_cer: float | None = None,
        pair_wer: float | None = None,
        pair_sim: float | None = None,
        pair_lr: float | None = None,
    ) -> ProcessedRecord:
        lkey = f"{idx:024x}"
        rid = make_record_id(lkey)
        orig_usable = has_orig and bool(orig_text and orig_text.strip())
        edit_usable = has_edit and bool(edit_text and edit_text.strip())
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
            title=f"Tieu de synthetic nhay cam so {idx:02d}",
            has_original_docx=has_orig,
            has_edited_docx=has_edit,
            has_audio=has_audio,
            audio_rel_path=audio_rel,
            audio_bytes=audio_bytes,
            original_state=_state(
                exists=has_orig,
                integrity=has_orig,
                extracted=True if has_orig else None,
                status="ok" if has_orig else "missing",
            ),
            edited_state=_state(
                exists=has_edit,
                integrity=has_edit,
                extracted=True if has_edit else None,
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

    agri_a = f"{prefix_tpl}Nông nghiệp đồng bằng phát triển lúa gạo bền vững và thủy sản sạch xuất khẩu.{suffix_tpl}"
    agri_b = f"{prefix_tpl}Nông dân mở rộng mô hình lúa gạo hữu cơ kết hợp nuôi trồng thủy sản sạch.{suffix_tpl}"
    agri_c = f"{prefix_tpl}Hợp tác xã nông nghiệp đầu tư hệ thống tưới tiết kiệm cho vùng trồng lúa gạo.{suffix_tpl}"
    traf_a = "Giao thông đô thị triển khai tuyến đường sắt trên cao giảm ùn tắc cầu đường và nâng cấp xe buýt công cộng."
    traf_b = "Dự án mở rộng cầu đường và cải tạo nút giao thông đô thị góp phần giảm thời gian đi lại khu vực trung tâm."
    traf_c = "Cơ quan quản lý giao thông tăng cường điều tiết tại tuyến đường lớn và mở thêm bãi đỗ xe buýt đô thị."
    med_a = "Ngành y tế đẩy mạnh tiêm chủng vắc xin phòng bệnh tại các bệnh viện tuyến cơ sở và khám chữa bệnh từ xa."
    med_b = "Bệnh viện trung ương ứng dụng hồ sơ sức khỏe điện tử nâng cao hiệu quả chăm sóc y tế và phân phối vắc xin."
    med_c = "Chương trình y tế cộng đồng tập trung phòng chống dịch bệnh theo mùa và hỗ trợ thiết bị bệnh viện huyện."

    return [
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


def _write_local_yaml(
    tmp_repo: Path,
    *,
    filename: str = "analysis.local.yaml",
    output_dir: str = "artifacts/reports/eda_v1",
    enable_encoders: bool = True,
    enable_qwen: bool = True,
    use_mutagen: bool = True,
    export_manual_review: bool = True,
    overlap_tokens: int = 4,
    seed: int = 42,
) -> Path:
    local_cfg: dict[str, Any] = {
        "seed": seed,
        "paths": {"output_dir": output_dir},
        "token_analysis": {
            "missing_tokenizer_policy": "warn_and_skip_exact",
            "comparison_thresholds": [16, 32, 64, 256, 2048],
            "overlap_tokens": overlap_tokens,
            "tfidf": {"enabled": True, "profile": "vi_unigram_bigram_v1"},
            "qwen3_8b": {
                "enabled": enable_qwen,
                "checkpoint_id": "Qwen/Qwen3-8B",
                "tokenizer_revision": "main",
                "local_path": "local_toks/qwen3" if enable_qwen else None,
                "native_context": 32768,
                "runtime_context": 4096 if enable_qwen else None,
                "reserved_output_tokens": 64,
                "prompt_profiles": ["zero_shot_proxy_v1", "few_shot_proxy_v1"],
                "enable_thinking": False,
            },
            "models": [
                {
                    "name": "phobert_base_v2",
                    "mode": "exact",
                    "checkpoint_id": "vinai/phobert-base-v2",
                    "tokenizer_revision": "main",
                    "local_path": "local_toks/phobert" if enable_encoders else None,
                    "word_segmentation": "pyvi",
                    "checkpoint_max_length": 256,
                    "special_tokens": 2,
                    "is_priority_model": True,
                    "enabled": enable_encoders,
                },
                {
                    "name": "bamibert",
                    "mode": "exact",
                    "checkpoint_id": "Qualcomm-AI-Research/BamiBERT",
                    "tokenizer_revision": "main",
                    "local_path": "local_toks/bamibert" if enable_encoders else None,
                    "word_segmentation": "none",
                    "checkpoint_max_length": 2048,
                    "special_tokens": 2,
                    "deployment_eval_cap": 512 if enable_encoders else None,
                    "is_priority_model": True,
                    "enabled": enable_encoders,
                },
            ],
        },
        "audio_analysis": {
            "use_mutagen": use_mutagen,
            "use_ffprobe_fallback": False,
        },
        "topic_discovery": {
            "k_values": [2, 3, 4],
            "tfidf_min_df": 2,
            "tfidf_max_df": 0.95,
            "min_char_length": 40,
            "stability_seeds": [42, 43],
            "top_k_keywords": 8,
            "representatives_per_cluster": 3,
        },
        "reporting": {
            "export_csv_tables": True,
            "export_markdown": True,
            "export_json": True,
            "export_manual_review_bundles": export_manual_review,
        },
    }
    p = tmp_repo / "configs" / filename
    p.write_text(
        yaml.safe_dump(local_cfg, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return p


def _copy_real_notebooks_into_tmp_repo(tmp_repo: Path) -> dict[str, str]:
    dst_dir = tmp_repo / "notebooks"
    dst_dir.mkdir(parents=True, exist_ok=True)
    digests: dict[str, str] = {}
    for name in REQUIRED_NOTEBOOKS:
        src = NOTEBOOKS_DIR / name
        data = src.read_bytes()
        digests[name] = hashlib.sha256(data).hexdigest()
        (dst_dir / name).write_bytes(data)
    return digests


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)


def _assert_no_secret_markers(
    haystack: str, markers: Sequence[str], label: str
) -> None:
    clean = _strip_ansi(haystack).casefold()
    for idx, marker in enumerate(markers):
        if marker and marker.casefold() in clean:
            pytest.fail(
                f"Sensitive marker #{idx} leaked in {label}",
                pytrace=False,
            )


def _collect_executed_outputs_text(nb: nbformat.NotebookNode) -> str:
    parts: list[str] = []
    for cell in nb.cells:
        for out in cell.get("outputs", []):
            otype = out.get("output_type")
            if otype == "stream":
                parts.append(str(out.get("text", "")))
            elif otype in ("execute_result", "display_data"):
                data = out.get("data", {})
                if "text/plain" in data:
                    parts.append(str(data["text/plain"]))
                if "text/html" in data:
                    parts.append(str(data["text/html"]))
            elif otype == "error":
                parts.append(str(out.get("ename", "")))
                parts.append(str(out.get("evalue", "")))
                tb = out.get("traceback")
                if isinstance(tb, list):
                    parts.extend(_strip_ansi(str(line)) for line in tb)
                elif isinstance(tb, str):
                    parts.append(_strip_ansi(tb))
    return "\n".join(parts)


def _execute_notebook_in_sandbox(
    nb_path: Path,
    *,
    run_cwd: Path,
    sandbox_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_site_dir: Path | None = None,
    param_overrides: dict[str, Any] | None = None,
    nb_out: list[nbformat.NotebookNode] | None = None,
) -> nbformat.NotebookNode:
    """Thực thi bản sao notebook qua `nbclient` cô lập hoàn toàn, không bỏ qua lỗi cell."""
    nbclient_mod, _ = _require_kernel_execution_deps()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    nb = nbformat.reads(nb_path.read_text(encoding="utf-8"), as_version=4)
    if nb_out is not None:
        nb_out.append(nb)
    if param_overrides:
        # Chèn cell ghi đè tham số ngay trong block tham số đầu tiên của cell code 0.
        injected = "\n".join(f"{k} = {v!r}" for k, v in param_overrides.items())
        for cell in nb.cells:
            if cell.get("cell_type") == "code":
                marker = "# --- END PARAMETERS ---"
                assert marker in cell.source, (
                    f"Missing parameter marker in {nb_path.name}"
                )
                cell.source = cell.source.replace(marker, f"{injected}\n{marker}", 1)
                break

    iso_ipy = sandbox_dir / "ipython"
    iso_run = sandbox_dir / "jupyter_runtime"
    iso_data = sandbox_dir / "jupyter_data"
    iso_cfg = sandbox_dir / "jupyter_config"
    for d in (iso_ipy, iso_run, iso_data, iso_cfg):
        d.mkdir(parents=True, exist_ok=True)

    pythonpath_parts = [str(REAL_REPO_ROOT)]
    if fake_site_dir is not None:
        pythonpath_parts.insert(0, str(fake_site_dir))

    with monkeypatch.context() as mp:
        mp.setenv("IPYTHONDIR", str(iso_ipy))
        mp.setenv("JUPYTER_RUNTIME_DIR", str(iso_run))
        mp.setenv("JUPYTER_DATA_DIR", str(iso_data))
        mp.setenv("JUPYTER_CONFIG_DIR", str(iso_cfg))
        mp.setenv("HF_HUB_OFFLINE", "1")
        mp.setenv("TRANSFORMERS_OFFLINE", "1")
        mp.setenv("MPLBACKEND", "Agg")
        mp.setenv("OMP_NUM_THREADS", "1")
        mp.setenv("OPENBLAS_NUM_THREADS", "1")
        mp.setenv("MKL_NUM_THREADS", "1")
        mp.setenv("PYTHONPATH", os.pathsep.join(pythonpath_parts))

        client = nbclient_mod.NotebookClient(
            nb,
            timeout=120,
            kernel_name="python3",
            resources={"metadata": {"path": str(run_cwd)}},
        )
        client.execute()
    return nb


def _assert_real_notebooks_unchanged(before_digests: dict[str, str]) -> None:
    for name, expected_sha in before_digests.items():
        actual_sha = hashlib.sha256((NOTEBOOKS_DIR / name).read_bytes()).hexdigest()
        assert actual_sha == expected_sha, (
            f"Real notebook modified unexpectedly: {name}"
        )


# ==============================================================================
# Lớp 3 & Lớp 4: Thực thi `nbclient` trên synthetic E2E & kiểm tra chặn sai lệch
# ==============================================================================


def test_nbclient_full_synthetic_bundle_executes_from_root_and_notebooks_cwd(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Lớp 3: Toàn bộ 4 notebook chạy sạch trên bundle full synthetic từ cả root & `notebooks/`."""
    _require_kernel_execution_deps()
    _copy_distinct_mock_tokenizers_with_qwen(tmp_repo)
    fake_site = _write_fake_site_for_notebook_kernel(tmp_repo.parent / "fake_site_full")
    records = _build_rich_step10_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = _write_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/eda_v1",
        enable_encoders=True,
        enable_qwen=True,
        use_mutagen=True,
        export_manual_review=True,
    )

    with monkeypatch.context() as mp:
        mp.syspath_prepend(str(fake_site))
        mp.delitem(sys.modules, "transformers", raising=False)
        mp.delitem(sys.modules, "pyvi", raising=False)
        mp.delitem(sys.modules, "pyvi.ViTokenizer", raising=False)
        rc = cli_eda.main(
            ["--config", str(base_cfg), "--local-config", str(local_cfg)],
            repo_root=tmp_repo,
        )
    cap = capsys.readouterr()
    assert rc == 0, cap.err + cap.out

    # Kiểm chứng dữ liệu template và manual review đều có mặt để kiểm tra sâu các nhánh.
    bundle_dir = tmp_repo / "artifacts" / "reports" / "eda_v1"
    assert (bundle_dir / "tables" / "qwen_prompt_budget.csv").is_file()
    assert (bundle_dir / "tables" / "asr_template_patterns.csv").is_file()
    assert (bundle_dir / "manual_review" / "topic_representatives.csv").is_file()

    before_digests = _copy_real_notebooks_into_tmp_repo(tmp_repo)
    forbidden_probes = (
        [rec.local_key for rec in records]
        + [rec.record_id for rec in records]
        + [rec.title for rec in records]
        + [
            "Chào mừng quý vị đến với bản tin thời sự tổng hợp",
            "Nông nghiệp đồng bằng phát triển lúa gạo",
            str(tmp_repo),
        ]
    )

    for cwd_label, run_cwd in (
        ("root", tmp_repo),
        ("notebooks", tmp_repo / "notebooks"),
    ):
        for nb_name in REQUIRED_NOTEBOOKS:
            executed_nb = _execute_notebook_in_sandbox(
                tmp_repo / "notebooks" / nb_name,
                run_cwd=run_cwd,
                sandbox_dir=tmp_repo.parent / f"sbx_{cwd_label}_{nb_name[:-6]}",
                monkeypatch=monkeypatch,
                fake_site_dir=fake_site,
            )
            # Xác nhận tất cả code cells đều đã thực thi.
            for cell in executed_nb.cells:
                if cell.get("cell_type") == "code":
                    assert cell.get("execution_count") is not None
            # Không lộ PII, ID nguồn, trích đoạn, title hoặc đường dẫn máy vào output.
            out_text = _collect_executed_outputs_text(executed_nb)
            assert "BUNDLE_READY=True" in out_text or "Đã xác minh" in out_text
            if nb_name == REQUIRED_NOTEBOOKS[3]:
                assert "COMPOSITE_KEY_JOIN=OK" in out_text
            for probe in forbidden_probes:
                assert probe not in out_text, (
                    f"Output leak detected in {nb_name} ({cwd_label})"
                )

    _assert_real_notebooks_unchanged(before_digests)


def test_nbclient_skipped_resources_no_manual_review_and_optional_api_check(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Lớp 3 & 4: Chế độ `isolated_test` với module/nhánh skipped, tắt `manual_review` và bật đối soát API trong RAM."""
    _require_kernel_execution_deps()
    records = _build_rich_step10_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = _write_local_yaml(
        tmp_repo,
        filename="isolated.local.yaml",
        output_dir="artifacts/reports/eda_isolated_skip",
        enable_encoders=False,
        enable_qwen=False,
        use_mutagen=False,
        export_manual_review=False,
    )

    rc = cli_eda.main(
        ["--config", str(base_cfg), "--local-config", str(local_cfg)],
        repo_root=tmp_repo,
    )
    cap = capsys.readouterr()
    assert rc == 0, cap.err + cap.out

    before_digests = _copy_real_notebooks_into_tmp_repo(tmp_repo)
    overrides = {
        "EXECUTION_MODE": "isolated_test",
        "LOCAL_CONFIG_REL_PATH": "configs/isolated.local.yaml",
        "BUNDLE_REL_DIR": "artifacts/reports/eda_isolated_skip",
        "RUN_OPTIONAL_API_CHECK": True,
    }
    for nb_name in REQUIRED_NOTEBOOKS:
        executed_nb = _execute_notebook_in_sandbox(
            tmp_repo / "notebooks" / nb_name,
            run_cwd=tmp_repo,
            sandbox_dir=tmp_repo.parent / f"sbx_skip_{nb_name[:-6]}",
            monkeypatch=monkeypatch,
            param_overrides=overrides,
        )
        for cell in executed_nb.cells:
            if cell.get("cell_type") == "code":
                assert cell.get("execution_count") is not None
        out_text = _collect_executed_outputs_text(executed_nb)
        assert "API_CROSS_CHECK=OK" in out_text

    _assert_real_notebooks_unchanged(before_digests)


def test_nbclient_missing_official_bundle_stops_gracefully_without_picking_other_dir(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Thiếu `artifacts/reports/eda_v1/` trong chế độ `official`: dừng đọc lịch sự, không tự nhặt thư mục khác."""
    _require_kernel_execution_deps()
    (tmp_repo / "artifacts" / "reports" / "other_run").mkdir(parents=True)
    before_digests = _copy_real_notebooks_into_tmp_repo(tmp_repo)

    for nb_name in REQUIRED_NOTEBOOKS:
        executed_nb = _execute_notebook_in_sandbox(
            tmp_repo / "notebooks" / nb_name,
            run_cwd=tmp_repo,
            sandbox_dir=tmp_repo.parent / f"sbx_missing_{nb_name[:-6]}",
            monkeypatch=monkeypatch,
        )
        out_text = _collect_executed_outputs_text(executed_nb)
        assert "BUNDLE_READY=False" in out_text
        assert "other_run" not in out_text

    _assert_real_notebooks_unchanged(before_digests)


def test_nbclient_blocks_tampered_csv_config_input_and_trial_before_downstream_cells(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Lớp 4: Không mock verifier — cell đầu phải chặn sửa CSV, lệch config, lệch input và dữ liệu trial."""
    _, CellExecutionError = _require_kernel_execution_deps()
    _copy_distinct_mock_tokenizers_with_qwen(tmp_repo)
    fake_site = _write_fake_site_for_notebook_kernel(
        tmp_repo.parent / "fake_site_tamper"
    )
    records = _build_rich_step10_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = _write_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/eda_v1",
        enable_encoders=True,
        enable_qwen=True,
        use_mutagen=True,
        export_manual_review=True,
    )

    with monkeypatch.context() as mp:
        mp.syspath_prepend(str(fake_site))
        mp.delitem(sys.modules, "transformers", raising=False)
        mp.delitem(sys.modules, "pyvi", raising=False)
        mp.delitem(sys.modules, "pyvi.ViTokenizer", raising=False)
        rc = cli_eda.main(
            ["--config", str(base_cfg), "--local-config", str(local_cfg)],
            repo_root=tmp_repo,
        )
    cap = capsys.readouterr()
    assert rc == 0, cap.err + cap.out

    before_digests = _copy_real_notebooks_into_tmp_repo(tmp_repo)
    bundle_dir = tmp_repo / "artifacts" / "reports" / "eda_v1"

    # 1. Sửa 1 byte trong CSV của từng notebook -> chặn artifact_checksum_mismatch trên cả 4 notebook.
    tamper_csv_map = {
        REQUIRED_NOTEBOOKS[0]: bundle_dir / "tables" / "eligibility.csv",
        REQUIRED_NOTEBOOKS[1]: bundle_dir / "tables" / "transcript_lengths.csv",
        REQUIRED_NOTEBOOKS[2]: bundle_dir / "tables" / "dedup_multi_clusters.csv",
        REQUIRED_NOTEBOOKS[3]: bundle_dir / "tables" / "topic_model_selection.csv",
    }
    for nb_name, csv_path in tamper_csv_map.items():
        original_bytes = csv_path.read_bytes()
        csv_path.write_bytes(original_bytes + b" ")
        try:
            captured_nb: list[nbformat.NotebookNode] = []
            with pytest.raises(CellExecutionError) as exc_info:
                _execute_notebook_in_sandbox(
                    tmp_repo / "notebooks" / nb_name,
                    run_cwd=tmp_repo,
                    sandbox_dir=tmp_repo.parent / f"sbx_csv_{nb_name[:-6]}",
                    monkeypatch=monkeypatch,
                    fake_site_dir=fake_site,
                    nb_out=captured_nb,
                )
            assert "artifact_checksum_mismatch" in str(exc_info.value)
            code_cells = [
                c for c in captured_nb[0].cells if c.get("cell_type") == "code"
            ]
            assert all(c.get("execution_count") is None for c in code_cells[1:])
        finally:
            csv_path.write_bytes(original_bytes)

    # 2. Lệch cấu hình (đổi overlap_tokens trong local YAML) -> chặn config_mismatch.
    orig_local_yaml = local_cfg.read_text(encoding="utf-8")
    _write_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/eda_v1",
        enable_encoders=True,
        enable_qwen=True,
        use_mutagen=True,
        export_manual_review=True,
        overlap_tokens=6,
    )
    try:
        with pytest.raises(CellExecutionError) as exc_info:
            _execute_notebook_in_sandbox(
                tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[3],
                run_cwd=tmp_repo,
                sandbox_dir=tmp_repo.parent / "sbx_cfg_mismatch",
                monkeypatch=monkeypatch,
                fake_site_dir=fake_site,
            )
        assert "config_mismatch" in str(exc_info.value)
    finally:
        local_cfg.write_text(orig_local_yaml, encoding="utf-8")

    # 3. Lệch input Phase 02 -> chặn input_checksum_mismatch.
    altered_records = list(records)
    altered_records[0] = altered_records[0].model_copy(
        update={
            "title": "Tieu de da thay doi phien ban synthetic",
        }
    )
    publish_phase02_outputs(tmp_repo, altered_records, from_interim=True)
    with pytest.raises(CellExecutionError) as exc_info:
        _execute_notebook_in_sandbox(
            tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[0],
            run_cwd=tmp_repo,
            sandbox_dir=tmp_repo.parent / "sbx_inp_mismatch",
            monkeypatch=monkeypatch,
            fake_site_dir=fake_site,
        )
    assert "input_checksum_mismatch" in str(exc_info.value)

    # 4. Đầu vào trial ở chế độ official -> chặn trial_input_forbidden ngay tại cell đầu.
    publish_phase02_outputs(tmp_repo, records, is_trial_run=True, from_interim=True)
    with pytest.raises(CellExecutionError) as exc_info:
        _execute_notebook_in_sandbox(
            tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[2],
            run_cwd=tmp_repo,
            sandbox_dir=tmp_repo.parent / "sbx_trial_blocked",
            monkeypatch=monkeypatch,
            fake_site_dir=fake_site,
        )
    assert "trial_input_forbidden" in str(exc_info.value)

    _assert_real_notebooks_unchanged(before_digests)


# ==============================================================================
# Step 10A · Revision 01: Kiểm thử tái hiện & xác minh 5 nhóm vấn đề P1/P2
# ==============================================================================


def _build_kernel_env(
    sandbox_dir: Path,
    *,
    fake_site_dir: Path | None = None,
) -> dict[str, str]:
    iso_ipy = sandbox_dir / "ipython"
    iso_run = sandbox_dir / "jupyter_runtime"
    iso_data = sandbox_dir / "jupyter_data"
    iso_cfg = sandbox_dir / "jupyter_config"
    for d in (iso_ipy, iso_run, iso_data, iso_cfg):
        d.mkdir(parents=True, exist_ok=True)
    pythonpath_parts = [str(REAL_REPO_ROOT)]
    if fake_site_dir is not None:
        pythonpath_parts.insert(0, str(fake_site_dir))
    return {
        "IPYTHONDIR": str(iso_ipy),
        "JUPYTER_RUNTIME_DIR": str(iso_run),
        "JUPYTER_DATA_DIR": str(iso_data),
        "JUPYTER_CONFIG_DIR": str(iso_cfg),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "MPLBACKEND": "Agg",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "PYTHONPATH": os.pathsep.join(pythonpath_parts),
    }


def _collect_cell_outputs_and_media(
    cell: nbformat.NotebookNode,
) -> tuple[str, bool, bool]:
    """Trả về `(text_all_channels, has_html_table, has_png_image)` cho đúng 1 cell."""
    parts: list[str] = []
    has_table = False
    has_png = False
    for out in cell.get("outputs", []):
        otype = out.get("output_type")
        if otype == "stream":
            parts.append(str(out.get("text", "")))
        elif otype in ("execute_result", "display_data"):
            data = out.get("data", {})
            if "text/plain" in data:
                parts.append(str(data["text/plain"]))
            if "text/html" in data:
                html = str(data["text/html"])
                parts.append(html)
                if "<table" in html.casefold():
                    has_table = True
            if "image/png" in data:
                has_png = True
        elif otype == "error":
            parts.append(str(out.get("ename", "")))
            parts.append(str(out.get("evalue", "")))
            tb = out.get("traceback")
            if isinstance(tb, list):
                parts.extend(_strip_ansi(str(line)) for line in tb)
            elif isinstance(tb, str):
                parts.append(_strip_ansi(tb))
    return "\n".join(parts), has_table, has_png


def test_rev01_p1_same_kernel_stale_state_blocked_after_config_failure(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """P1: Chạy lại cell 1 bị lỗi config trên CÙNG kernel không được giữ `BUNDLE_READY=True` hay in dữ liệu cũ."""
    _nbclient, _CellExecutionError = _require_kernel_execution_deps()

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    _copy_distinct_mock_tokenizers_with_qwen(tmp_repo)
    fake_site = _write_fake_site_for_notebook_kernel(
        tmp_repo.parent / "fake_site_rev1_s1"
    )
    records = _build_rich_step10_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = _write_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/eda_v1",
        enable_encoders=True,
        enable_qwen=True,
        use_mutagen=True,
        export_manual_review=True,
    )
    with monkeypatch.context() as mp:
        mp.syspath_prepend(str(fake_site))
        mp.delitem(sys.modules, "transformers", raising=False)
        mp.delitem(sys.modules, "pyvi", raising=False)
        mp.delitem(sys.modules, "pyvi.ViTokenizer", raising=False)
        rc = cli_eda.main(
            ["--config", str(base_cfg), "--local-config", str(local_cfg)],
            repo_root=tmp_repo,
        )
    cap = capsys.readouterr()
    assert rc == 0, cap.err + cap.out

    orig_local_yaml = local_cfg.read_text(encoding="utf-8")
    before_digests = _copy_real_notebooks_into_tmp_repo(tmp_repo)

    for nb_name in REQUIRED_NOTEBOOKS:
        nb_path = tmp_repo / "notebooks" / nb_name
        nb = nbformat.reads(nb_path.read_text(encoding="utf-8"), as_version=4)
        code_indices = [
            i for i, c in enumerate(nb.cells) if c.get("cell_type") == "code"
        ]
        assert len(code_indices) >= 2
        first_code_idx = code_indices[0]
        downstream_indices = code_indices[1:]

        env_vars = _build_kernel_env(
            tmp_repo.parent / f"sbx_rev01_reuse_{nb_name[:-6]}",
            fake_site_dir=fake_site,
        )
        with monkeypatch.context() as mp:
            for k, v in env_vars.items():
                mp.setenv(k, v)
            client = _nbclient.NotebookClient(
                nb,
                timeout=120,
                kernel_name="python3",
                resources={"metadata": {"path": str(tmp_repo)}},
            )
            with client.setup_kernel():
                # Lượt 1: hợp lệ toàn bộ.
                for ci in code_indices:
                    client.execute_cell(nb.cells[ci], ci)
                out1_text, _, _ = _collect_cell_outputs_and_media(
                    nb.cells[first_code_idx]
                )
                assert "BUNDLE_READY=True" in out1_text

                # Lượt 2: làm hỏng local YAML, chạy lại cell 1 trên CÙNG kernel, rồi ép chạy các cell sau.
                local_cfg.write_text("seed: -99\n", encoding="utf-8")
                try:
                    for ci in code_indices:
                        nb.cells[ci].outputs = []
                        nb.cells[ci].execution_count = None
                    with pytest.raises(_CellExecutionError):
                        client.execute_cell(nb.cells[first_code_idx], first_code_idx)

                    for ci in downstream_indices:
                        client.execute_cell(nb.cells[ci], ci)
                        cell_text, has_table, has_png = _collect_cell_outputs_and_media(
                            nb.cells[ci]
                        )
                        assert (
                            "BUNDLE_READY=False" in cell_text
                            or "[NOT_READY]" in cell_text
                        ), (
                            f"{nb_name} cell {ci} did not stay fail-closed after config failure"
                        )
                        assert not has_table, (
                            f"{nb_name} cell {ci} rendered stale HTML table after failure"
                        )
                        assert not has_png, (
                            f"{nb_name} cell {ci} rendered stale PNG after failure"
                        )
                        assert "COMPOSITE_KEY_JOIN=OK" not in cell_text
                        assert "API_CROSS_CHECK=OK" not in cell_text
                        assert "Tổng bản ghi (N):" not in cell_text
                        assert "Độ phủ audio:" not in cell_text
                        assert "Ngưỡng Phase 02" not in cell_text
                        assert "Cụm đầu vào (G)=" not in cell_text
                finally:
                    local_cfg.write_text(orig_local_yaml, encoding="utf-8")

                # Lượt 3: khôi phục YAML hợp lệ -> chạy lại sạch trên cùng kernel.
                for ci in code_indices:
                    nb.cells[ci].outputs = []
                    nb.cells[ci].execution_count = None
                    client.execute_cell(nb.cells[ci], ci)
                out3_text, _, _ = _collect_cell_outputs_and_media(
                    nb.cells[first_code_idx]
                )
                assert "BUNDLE_READY=True" in out3_text

    _assert_real_notebooks_unchanged(before_digests)


def test_rev01_p1_error_outputs_tracebacks_sanitized_and_no_assert_in_notebooks(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """P1: Không dùng `assert` trong notebook, không lộ marker/path nhạy cảm từ YAML qua ValidationError/traceback."""
    import ast

    # Phần A: 0 nút ast.Assert trong mọi code cell của 4 notebook thật.
    for nb_name in REQUIRED_NOTEBOOKS:
        nb = nbformat.reads(
            (NOTEBOOKS_DIR / nb_name).read_text(encoding="utf-8"), as_version=4
        )
        for idx, cell in enumerate(nb.cells):
            if cell.get("cell_type") != "code":
                continue
            tree = ast.parse(cell.source)
            assert_nodes = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
            assert not assert_nodes, (
                f"{nb_name} cell {idx} must not use assert statements"
            )

    # Phần B: Module skipped ở NB02 với RUN_OPTIONAL_API_CHECK=True phải ghi SKIPPED, không báo đã đối soát OK.
    _, CellExecutionError = _require_kernel_execution_deps()
    records = _build_rich_step10_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    skip_cfg = _write_local_yaml(
        tmp_repo,
        filename="skip_nb02.local.yaml",
        output_dir="artifacts/reports/eda_rev1_skip_nb02",
        enable_encoders=False,
        enable_qwen=False,
        use_mutagen=False,
        export_manual_review=False,
    )
    rc = cli_eda.main(
        ["--config", str(base_cfg), "--local-config", str(skip_cfg)],
        repo_root=tmp_repo,
    )
    assert rc == 0, capsys.readouterr().err
    before_digests = _copy_real_notebooks_into_tmp_repo(tmp_repo)
    nb02_skip = _execute_notebook_in_sandbox(
        tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[1],
        run_cwd=tmp_repo,
        sandbox_dir=tmp_repo.parent / "sbx_rev01_nb02_skip_api",
        monkeypatch=monkeypatch,
        param_overrides={
            "EXECUTION_MODE": "isolated_test",
            "LOCAL_CONFIG_REL_PATH": "configs/skip_nb02.local.yaml",
            "BUNDLE_REL_DIR": "artifacts/reports/eda_rev1_skip_nb02",
            "RUN_OPTIONAL_API_CHECK": True,
        },
    )
    skip_out = _collect_executed_outputs_text(nb02_skip)
    assert "audio_stats" in skip_out and "SKIPPED" in skip_out

    # Phần C: YAML lỗi chứa marker giả nhạy cảm & đường dẫn cá nhân -> không rò qua stream/evalue/traceback.
    secret_val = "SYNTH_YAML_SECRET_9941"
    secret_user = "PrivateUser_9941"
    bad_yaml_path = tmp_repo / "configs" / "analysis.local.yaml"
    bad_yaml_path.write_text(
        (
            f'seed: "{secret_val}"\n'
            "paths:\n"
            f'  output_dir: "D:\\\\{secret_user}\\\\escape"\n'
        ),
        encoding="utf-8",
    )
    captured_nb: list[nbformat.NotebookNode] = []
    with pytest.raises(CellExecutionError) as exc_info:
        _execute_notebook_in_sandbox(
            tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[3],
            run_cwd=tmp_repo,
            sandbox_dir=tmp_repo.parent / "sbx_rev01_yaml_leak",
            monkeypatch=monkeypatch,
            nb_out=captured_nb,
        )
    all_out = _collect_executed_outputs_text(captured_nb[0])
    exc_text = _strip_ansi(str(exc_info.value))
    _assert_no_secret_markers(
        all_out, (secret_val, secret_user), "notebook error outputs/traceback"
    )
    _assert_no_secret_markers(
        exc_text, (secret_val, secret_user), "nbclient CellExecutionError"
    )
    _assert_real_notebooks_unchanged(before_digests)


def test_rev01_p2_nb04_optional_api_check_syncs_custom_topic_stopwords_and_templates(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """P2: NB04 `RUN_OPTIONAL_API_CHECK=True` phải đồng bộ đúng tài nguyên stopwords/templates và chặn lệch trước khi fit."""
    _, CellExecutionError = _require_kernel_execution_deps()
    from vov_data_analysis.config import load_analysis_config
    from vov_data_analysis.loader import load_verified_corpus
    from vov_data_analysis.topic_discovery import run_topic_discovery

    records = _build_rich_step10_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"

    stop_file = tmp_repo / "configs" / "custom_stop.txt"
    tpl_file = tmp_repo / "configs" / "custom_tpl.txt"
    stop_file.write_text(
        "# stopword thu nghiem\nđồng bằng\ntriển khai\ncộng đồng\n",
        encoding="utf-8",
    )
    tpl_file.write_text(
        (
            "prefix\tChào mừng quý vị đến với bản tin thời sự tổng hợp sáng nay\n"
            "suffix\tcảm ơn quý thính giả đã quan tâm theo dõi chương trình\n"
        ),
        encoding="utf-8",
    )

    local_cfg = _write_local_yaml(
        tmp_repo,
        filename="topic_res.local.yaml",
        output_dir="artifacts/reports/eda_rev1_topic_custom",
        enable_encoders=False,
        enable_qwen=False,
        use_mutagen=False,
        export_manual_review=True,
    )
    rc = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(local_cfg),
            "--topic-stopwords-file",
            "configs/custom_stop.txt",
            "--topic-templates-file",
            "configs/custom_tpl.txt",
        ],
        repo_root=tmp_repo,
    )
    cap = capsys.readouterr()
    assert rc == 0, cap.err + cap.out

    # Chứng minh trực tiếp tài nguyên mặc định vs tài nguyên tùy chỉnh thực sự khác nhau.
    cfg_obj = load_analysis_config(
        base_cfg, local_config_path=local_cfg, repo_root=tmp_repo
    )
    corpus_obj = load_verified_corpus(cfg_obj, repo_root=tmp_repo)
    out_default = run_topic_discovery(corpus_obj, cfg_obj, repo_root=tmp_repo)
    out_custom = run_topic_discovery(
        corpus_obj,
        cfg_obj,
        stopwords_file="configs/custom_stop.txt",
        templates_file="configs/custom_tpl.txt",
        repo_root=tmp_repo,
    )
    assert out_default.resource_fingerprints != out_custom.resource_fingerprints

    # Cũng tạo 1 bundle mặc định để kiểm tra ca default.
    def_cfg = _write_local_yaml(
        tmp_repo,
        filename="topic_def.local.yaml",
        output_dir="artifacts/reports/eda_rev1_topic_default",
        enable_encoders=False,
        enable_qwen=False,
        use_mutagen=False,
        export_manual_review=True,
    )
    rc_def = cli_eda.main(
        ["--config", str(base_cfg), "--local-config", str(def_cfg)],
        repo_root=tmp_repo,
    )
    assert rc_def == 0, capsys.readouterr().err

    before_digests = _copy_real_notebooks_into_tmp_repo(tmp_repo)

    # 1. Bundle mặc định + tham số None -> PASS.
    nb_def = _execute_notebook_in_sandbox(
        tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[3],
        run_cwd=tmp_repo,
        sandbox_dir=tmp_repo.parent / "sbx_rev01_nb04_def",
        monkeypatch=monkeypatch,
        param_overrides={
            "EXECUTION_MODE": "isolated_test",
            "LOCAL_CONFIG_REL_PATH": "configs/topic_def.local.yaml",
            "BUNDLE_REL_DIR": "artifacts/reports/eda_rev1_topic_default",
            "RUN_OPTIONAL_API_CHECK": True,
        },
    )
    assert "API_CROSS_CHECK=OK" in _collect_executed_outputs_text(nb_def)

    # 2. Bundle có stopwords + templates + truyền đúng cả hai -> PASS.
    nb_custom = _execute_notebook_in_sandbox(
        tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[3],
        run_cwd=tmp_repo,
        sandbox_dir=tmp_repo.parent / "sbx_rev01_nb04_custom_ok",
        monkeypatch=monkeypatch,
        param_overrides={
            "EXECUTION_MODE": "isolated_test",
            "LOCAL_CONFIG_REL_PATH": "configs/topic_res.local.yaml",
            "BUNDLE_REL_DIR": "artifacts/reports/eda_rev1_topic_custom",
            "RUN_OPTIONAL_API_CHECK": True,
            "TOPIC_STOPWORDS_REL_PATH": "configs/custom_stop.txt",
            "TOPIC_TEMPLATES_REL_PATH": "configs/custom_tpl.txt",
        },
    )
    custom_out_text = _collect_executed_outputs_text(nb_custom)
    assert "API_CROSS_CHECK=OK" in custom_out_text
    assert "COMPOSITE_KEY_JOIN=OK" in custom_out_text

    # 3. Bundle có tài nguyên riêng nhưng NB04 bỏ trống stopwords -> chặn topic_resource_mismatch trước khi fit.
    with pytest.raises(CellExecutionError) as exc_miss_arg:
        _execute_notebook_in_sandbox(
            tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[3],
            run_cwd=tmp_repo,
            sandbox_dir=tmp_repo.parent / "sbx_rev01_nb04_custom_omit",
            monkeypatch=monkeypatch,
            param_overrides={
                "EXECUTION_MODE": "isolated_test",
                "LOCAL_CONFIG_REL_PATH": "configs/topic_res.local.yaml",
                "BUNDLE_REL_DIR": "artifacts/reports/eda_rev1_topic_custom",
                "RUN_OPTIONAL_API_CHECK": True,
            },
        )
    assert "topic_resource_mismatch" in _strip_ansi(str(exc_miss_arg.value))

    # 4. Sửa 1 dòng trong custom_stop.txt -> chặn topic_resource_mismatch trước khi fit.
    orig_stop = stop_file.read_text(encoding="utf-8")
    stop_file.write_text(orig_stop + "bệnh viện\n", encoding="utf-8")
    try:
        with pytest.raises(CellExecutionError) as exc_bad_stop:
            _execute_notebook_in_sandbox(
                tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[3],
                run_cwd=tmp_repo,
                sandbox_dir=tmp_repo.parent / "sbx_rev01_nb04_custom_tampered",
                monkeypatch=monkeypatch,
                param_overrides={
                    "EXECUTION_MODE": "isolated_test",
                    "LOCAL_CONFIG_REL_PATH": "configs/topic_res.local.yaml",
                    "BUNDLE_REL_DIR": "artifacts/reports/eda_rev1_topic_custom",
                    "RUN_OPTIONAL_API_CHECK": True,
                    "TOPIC_STOPWORDS_REL_PATH": "configs/custom_stop.txt",
                    "TOPIC_TEMPLATES_REL_PATH": "configs/custom_tpl.txt",
                },
            )
        assert "topic_resource_mismatch" in _strip_ansi(str(exc_bad_stop.value))
    finally:
        stop_file.write_text(orig_stop, encoding="utf-8")

    # 5. Xóa tạm custom_tpl.txt -> chặn missing_topic_resource_file.
    orig_tpl = tpl_file.read_text(encoding="utf-8")
    tpl_file.unlink()
    try:
        with pytest.raises(CellExecutionError) as exc_no_tpl:
            _execute_notebook_in_sandbox(
                tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[3],
                run_cwd=tmp_repo,
                sandbox_dir=tmp_repo.parent / "sbx_rev01_nb04_tpl_missing",
                monkeypatch=monkeypatch,
                param_overrides={
                    "EXECUTION_MODE": "isolated_test",
                    "LOCAL_CONFIG_REL_PATH": "configs/topic_res.local.yaml",
                    "BUNDLE_REL_DIR": "artifacts/reports/eda_rev1_topic_custom",
                    "RUN_OPTIONAL_API_CHECK": True,
                    "TOPIC_STOPWORDS_REL_PATH": "configs/custom_stop.txt",
                    "TOPIC_TEMPLATES_REL_PATH": "configs/custom_tpl.txt",
                },
            )
        assert "missing_topic_resource_file" in _strip_ansi(str(exc_no_tpl.value))
    finally:
        tpl_file.write_text(orig_tpl, encoding="utf-8")

    _assert_real_notebooks_unchanged(before_digests)


def _build_lower_band_pair_records(n_pairs: int) -> list[ProcessedRecord]:
    """Tạo `n_pairs` cặp liên cụm rời nhau có Indel similarity ~0.8024 ∈ [0.75, 0.85)."""
    records: list[ProcessedRecord] = []
    idx = 1
    for p in range(n_pairs):
        # Dùng 2 ký tự Latin Extended-A riêng biệt lặp thành từ có khoảng trắng để mỗi cặp có token df=2
        # cho TF-IDF và không giao nhau giữa các cặp khác nhau.
        ch_a = chr(0x0100 + p * 2)
        ch_b = chr(0x0101 + p * 2)
        word = (ch_a + ch_b) * 2
        long_txt = " ".join([word] * 20)  # 99 ký tự (20 từ)
        short_txt = " ".join(
            [word] * 14
        )  # 69 ký tự (14 từ); 2*69 / (69+99) = 0.8214 ∈ [0.75, 0.85)
        for txt in (long_txt, short_txt):
            lkey = f"{idx:024x}"
            norm = normalize_for_exact_match(txt)
            ehash = compute_exact_text_hash(norm)
            records.append(
                ProcessedRecord(
                    record_id=make_record_id(lkey),
                    local_key=lkey,
                    duplicate_cluster_id=f"dup_{idx:04d}",
                    duplicate_cluster_size=1,
                    duplicate_match_type="unique",
                    dedup_source_variant="edited",
                    exact_text_hash=ehash,
                    title=f"Cap synthetic {idx:03d}",
                    has_original_docx=False,
                    has_edited_docx=True,
                    has_audio=False,
                    original_state=FileStateSummary(
                        collector_status="missing",
                        file_exists=False,
                        integrity_passed=False,
                        extraction_succeeded=None,
                    ),
                    edited_state=FileStateSummary(
                        collector_status="ok",
                        file_exists=True,
                        integrity_passed=True,
                        extraction_succeeded=True,
                    ),
                    audio_state=FileStateSummary(
                        collector_status="missing",
                        file_exists=False,
                        integrity_passed=False,
                        extraction_succeeded=None,
                    ),
                    edited_text=txt,
                    char_count_original=0,
                    word_count_original=0,
                    char_count_edited=len(txt),
                    word_count_edited=len(txt.split()),
                    has_paired_transcripts=False,
                    quality_flags=[
                        QualityFlag.MISSING_ORIGINAL,
                        QualityFlag.MISSING_AUDIO,
                    ],
                )
            )
            idx += 1
    return records


def test_rev01_p2_nb03_gate2_sampling_distinguishes_outside_sample_from_human_review_status(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """P2: NB03 phải tách eligible / selected / ngoài mẫu khỏi tình trạng người duyệt thực tế chưa xác định."""
    _require_kernel_execution_deps()
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    before_digests = _copy_real_notebooks_into_tmp_repo(tmp_repo)

    # Ca 1: 25 cặp dưới ngưỡng -> chọn 20 vào mẫu, 5 ngoài mẫu (không gọi là 5 lượt duyệt bắt buộc vô hạn).
    recs_25 = _build_lower_band_pair_records(25)
    publish_phase02_outputs(tmp_repo, recs_25, from_interim=True)
    cfg_25 = _write_local_yaml(
        tmp_repo,
        filename="dedup_25.local.yaml",
        output_dir="artifacts/reports/eda_rev1_dedup_25",
        enable_encoders=False,
        enable_qwen=False,
        use_mutagen=False,
        export_manual_review=True,
    )
    assert (
        cli_eda.main(
            ["--config", str(base_cfg), "--local-config", str(cfg_25)],
            repo_root=tmp_repo,
        )
        == 0
    ), capsys.readouterr().err
    nb_25 = _execute_notebook_in_sandbox(
        tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[2],
        run_cwd=tmp_repo,
        sandbox_dir=tmp_repo.parent / "sbx_rev01_nb03_25",
        monkeypatch=monkeypatch,
        param_overrides={
            "EXECUTION_MODE": "isolated_test",
            "LOCAL_CONFIG_REL_PATH": "configs/dedup_25.local.yaml",
            "BUNDLE_REL_DIR": "artifacts/reports/eda_rev1_dedup_25",
        },
    )
    out_25 = _collect_executed_outputs_text(nb_25)
    assert "outside_sample_not_selected" in out_25
    assert "undetermined_in_bundle" in out_25
    assert (
        "eligible=25 | selected=20 | outside_sample_not_selected=5 | "
        "human_review_status=undetermined_in_bundle" in out_25
    )

    # Ca 2: 20 cặp dưới ngưỡng -> 20/20 vào mẫu (outside_sample=0), VẪN phải báo chưa xác định người duyệt.
    recs_20 = _build_lower_band_pair_records(20)
    publish_phase02_outputs(tmp_repo, recs_20, from_interim=True)
    cfg_20 = _write_local_yaml(
        tmp_repo,
        filename="dedup_20.local.yaml",
        output_dir="artifacts/reports/eda_rev1_dedup_20",
        enable_encoders=False,
        enable_qwen=False,
        use_mutagen=False,
        export_manual_review=True,
    )
    assert (
        cli_eda.main(
            ["--config", str(base_cfg), "--local-config", str(cfg_20)],
            repo_root=tmp_repo,
        )
        == 0
    ), capsys.readouterr().err
    nb_20 = _execute_notebook_in_sandbox(
        tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[2],
        run_cwd=tmp_repo,
        sandbox_dir=tmp_repo.parent / "sbx_rev01_nb03_20",
        monkeypatch=monkeypatch,
        param_overrides={
            "EXECUTION_MODE": "isolated_test",
            "LOCAL_CONFIG_REL_PATH": "configs/dedup_20.local.yaml",
            "BUNDLE_REL_DIR": "artifacts/reports/eda_rev1_dedup_20",
        },
    )
    out_20 = _collect_executed_outputs_text(nb_20)
    assert "undetermined_in_bundle" in out_20
    assert (
        "eligible=20 | selected=20 | outside_sample_not_selected=0 | "
        "human_review_status=undetermined_in_bundle" in out_20
    )
    assert "đã đọc đủ" not in out_20.casefold()

    # Ca 3: Tắt manual_review khi có cặp cần xem -> báo missing_manual_review_evidence.
    cfg_nomr = _write_local_yaml(
        tmp_repo,
        filename="dedup_nomr.local.yaml",
        output_dir="artifacts/reports/eda_rev1_dedup_nomr",
        enable_encoders=False,
        enable_qwen=False,
        use_mutagen=False,
        export_manual_review=False,
    )
    assert (
        cli_eda.main(
            ["--config", str(base_cfg), "--local-config", str(cfg_nomr)],
            repo_root=tmp_repo,
        )
        == 0
    ), capsys.readouterr().err
    nb_nomr = _execute_notebook_in_sandbox(
        tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[2],
        run_cwd=tmp_repo,
        sandbox_dir=tmp_repo.parent / "sbx_rev01_nb03_nomr",
        monkeypatch=monkeypatch,
        param_overrides={
            "EXECUTION_MODE": "isolated_test",
            "LOCAL_CONFIG_REL_PATH": "configs/dedup_nomr.local.yaml",
            "BUNDLE_REL_DIR": "artifacts/reports/eda_rev1_dedup_nomr",
        },
    )
    out_nomr = _collect_executed_outputs_text(nb_nomr)
    assert "missing_manual_review_evidence" in out_nomr

    _assert_real_notebooks_unchanged(before_digests)


def test_rev01_p2_hygiene_recursive_subdir_scan_and_root_required_check(
    tmp_path: Path,
) -> None:
    """P2: Quét đệ quy thư mục con phát hiện `.ipynb` bẩn nhưng vẫn đòi đủ 4 tên ở đúng gốc."""
    nb_root = tmp_path / "nbs"
    nb_root.mkdir()
    for name in REQUIRED_NOTEBOOKS:
        (nb_root / name).write_text(nbformat.writes(_make_clean_nb()), encoding="utf-8")

    nested = nb_root / "nested" / "sub"
    nested.mkdir(parents=True)
    dirty = _make_clean_nb()
    dirty_marker = "SUBDIR_SECRET_LEAK_7741"
    dirty.cells[1].outputs = [
        nbformat.v4.new_output("stream", name="stdout", text=dirty_marker)
    ]
    (nested / "dirty_child.ipynb").write_text(nbformat.writes(dirty), encoding="utf-8")

    violations = scan_notebooks_directory(nb_root)
    assert any(
        "dirty_child.ipynb" in v.notebook_name
        and v.violation_kind == "non_empty_cell_outputs"
        for v in violations
    ), _format_violations(violations)
    assert dirty_marker not in _format_violations(violations)

    # Xóa 1 file bắt buộc ở gốc nhưng đặt cùng tên trong thư mục con -> vẫn báo thiếu ở gốc.
    (nb_root / REQUIRED_NOTEBOOKS[0]).unlink()
    (nested / REQUIRED_NOTEBOOKS[0]).write_text(
        nbformat.writes(_make_clean_nb()), encoding="utf-8"
    )
    violations_missing_root = scan_notebooks_directory(nb_root)
    assert any(
        v.notebook_name == REQUIRED_NOTEBOOKS[0]
        and v.violation_kind == "missing_required_notebook"
        for v in violations_missing_root
    ), _format_violations(violations_missing_root)


def test_rev01_p2_hygiene_raw_json_cell_id_duplicate_missing_and_24hex(
    tmp_path: Path,
) -> None:
    """P2: Kiểm tra `cell.id` trực tiếp từ JSON gốc trước `nbformat.reads` (không sửa file)."""
    raw_nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {"name": "python"},
        },
        "cells": [
            {
                "cell_type": "markdown",
                "id": "dup-id",
                "metadata": {},
                "source": "# Tiêu đề\n",
            },
            {
                "cell_type": "code",
                "id": "dup-id",
                "metadata": {},
                "execution_count": None,
                "outputs": [],
                "source": "x = 1\n",
            },
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": None,
                "outputs": [],
                "source": "y = 2\n",
            },
            {
                "cell_type": "code",
                "id": "0123456789abcdef01234567",
                "metadata": {},
                "execution_count": None,
                "outputs": [],
                "source": "z = 3\n",
            },
        ],
    }
    target = tmp_path / "raw_ids.ipynb"
    raw_bytes = json.dumps(raw_nb, ensure_ascii=False, indent=2).encode("utf-8")
    target.write_bytes(raw_bytes)

    violations = inspect_notebook_hygiene(target)
    kinds = {v.violation_kind for v in violations}
    assert "duplicate_cell_id" in kinds, _format_violations(violations)
    assert "missing_required_cell_id" in kinds, _format_violations(violations)
    assert "standalone_24hex_id" in kinds, _format_violations(violations)
    assert "0123456789abcdef01234567" not in _format_violations(violations)
    assert target.read_bytes() == raw_bytes


@pytest.mark.parametrize(
    ("payload_snippet", "secret_probe"),
    [
        ('CFG = {"api_key": "fake_json_secret_123456"}', "fake_json_secret_123456"),
        ("CFG = {'access_token': 'fake_dict_token_654321'}", "fake_dict_token_654321"),
        ('"authorization": "Bearer abcdef1234567890"', "abcdef1234567890"),
    ],
)
def test_rev01_p2_hygiene_quoted_json_and_dict_credentials(
    tmp_path: Path,
    payload_snippet: str,
    secret_probe: str,
) -> None:
    """P2: Phát hiện credential dạng JSON/dict có khóa đặt trong dấu ngoặc kép/đơn mà không in giá trị."""
    nb = _make_clean_nb()
    nb.cells[1].source = f"{payload_snippet}\n"
    target = tmp_path / "quoted_cred.ipynb"
    target.write_text(nbformat.writes(nb), encoding="utf-8")

    violations = inspect_notebook_hygiene(target)
    assert any(v.violation_kind == "credential_or_token_pattern" for v in violations), (
        _format_violations(violations)
    )
    assert secret_probe not in _format_violations(violations)


def test_rev01_p2_missing_kernel_deps_skips_only_execution_group_with_clear_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2: Khi thiếu `nbclient`/`ipykernel`, chỉ skip nhóm thực thi kernel kèm cảnh báo chưa đủ nghiệm thu."""
    monkeypatch.setattr(
        sys.modules[__name__], "_has_kernel_execution_deps", lambda: False
    )
    with pytest.raises(pytest.skip.Exception) as exc_info:
        _require_kernel_execution_deps()
    assert "INCOMPLETE_ACCEPTANCE" in str(exc_info.value)


# ==============================================================================
# Step 10A · Revision 02: Kiểm thử tái hiện & xác minh 3 nhóm vấn đề mới
# ==============================================================================


def _execute_probe_cell_json(
    client: Any,
    source: str,
    cell_index: int = 999,
) -> dict[str, Any]:
    """Chạy cell kiểm chứng tạm trong kernel (không ghi xuống đĩa) và giải mã JSON kết quả."""
    probe_cell = nbformat.v4.new_code_cell(source.strip() + "\n")
    probe_cell["id"] = f"rev02-probe-{cell_index}"
    client.nb["cells"].append(probe_cell)
    try:
        idx = len(client.nb["cells"]) - 1
        client.execute_cell(probe_cell, idx)
    finally:
        client.nb["cells"].pop()
    text_parts: list[str] = []
    for out in probe_cell.get("outputs", []):
        if out.get("output_type") == "stream" and out.get("name") == "stdout":
            text_parts.append(str(out.get("text", "")))
    payload_text = "".join(text_parts).strip()
    assert payload_text, "Probe cell produced no JSON stdout output."
    return json.loads(payload_text.splitlines()[-1])


def test_rev02_p1_same_kernel_revokes_reader_aliases_pre_io_and_clears_managed_manual_state(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev02 P1: Thu hồi triệt để mọi alias đọc trước I/O và dọn sạch biến manual/tạm do notebook quản lý."""
    nbclient_mod, CellExecutionError = _require_kernel_execution_deps()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    _copy_distinct_mock_tokenizers_with_qwen(tmp_repo)
    fake_site = _write_fake_site_for_notebook_kernel(
        tmp_repo.parent / "fake_site_rev02_s1"
    )
    records = _build_rich_step10_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = _write_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/eda_v1",
        enable_encoders=True,
        enable_qwen=True,
        use_mutagen=True,
        export_manual_review=True,
    )
    with monkeypatch.context() as mp:
        mp.syspath_prepend(str(fake_site))
        mp.delitem(sys.modules, "transformers", raising=False)
        mp.delitem(sys.modules, "pyvi", raising=False)
        mp.delitem(sys.modules, "pyvi.ViTokenizer", raising=False)
        rc_full = cli_eda.main(
            ["--config", str(base_cfg), "--local-config", str(local_cfg)],
            repo_root=tmp_repo,
        )
    cap_full = capsys.readouterr()
    assert rc_full == 0, cap_full.err + cap_full.out

    no_mr_cfg = _write_local_yaml(
        tmp_repo,
        filename="no_mr.local.yaml",
        output_dir="artifacts/reports/eda_rev2_no_mr",
        enable_encoders=False,
        enable_qwen=False,
        use_mutagen=False,
        export_manual_review=False,
    )
    rc_nomr = cli_eda.main(
        ["--config", str(base_cfg), "--local-config", str(no_mr_cfg)],
        repo_root=tmp_repo,
    )
    cap_nomr = capsys.readouterr()
    assert rc_nomr == 0, cap_nomr.err + cap_nomr.out

    orig_local_yaml = local_cfg.read_text(encoding="utf-8")
    before_digests = _copy_real_notebooks_into_tmp_repo(tmp_repo)

    artifact_probes = {
        REQUIRED_NOTEBOOKS[0]: (
            "eligibility.csv",
            "quality_anomaly_review.csv",
            "01_modality_coverage.png",
        ),
        REQUIRED_NOTEBOOKS[1]: (
            "transcript_lengths.csv",
            "asr_divergence_samples.csv",
            "03_transcript_length_distribution.png",
        ),
        REQUIRED_NOTEBOOKS[2]: (
            "dedup_multi_clusters.csv",
            "dedup_mandatory_clusters.csv",
            "06_dedup_cluster_and_similarity.png",
        ),
        REQUIRED_NOTEBOOKS[3]: (
            "topic_model_selection.csv",
            "topic_representatives.csv",
            "08_topic_k_selection_and_sizes.png",
        ),
    }
    managed_clear_names = (
        "_verified_items",
        "_verified_bundle_dir",
        "_loaded_summary",
        "_loaded_meta",
        "mr_df",
        "mr_asr_df",
        "mand_df",
        "ir_df",
        "mr_topic_df",
        "kw_mr_df",
        "rep_mr_df",
        "mr_key_df",
        "merged_kw",
        "live_out",
        "_live_out",
        "live_td_out",
        "live_resources",
    )

    for nb_name in REQUIRED_NOTEBOOKS:
        pub_csv, mr_csv, fig_png = artifact_probes[nb_name]
        nb_path = tmp_repo / "notebooks" / nb_name
        nb_base = nbformat.reads(nb_path.read_text(encoding="utf-8"), as_version=4)
        code_indices = [
            i for i, c in enumerate(nb_base.cells) if c.get("cell_type") == "code"
        ]
        first_code_idx = code_indices[0]
        downstream_indices = code_indices[1:]
        orig_cell1_src = nb_base.cells[first_code_idx].source
        marker = "# --- END PARAMETERS ---"
        assert marker in orig_cell1_src

        def _with_overrides(
            src: str, overrides: dict[str, Any], _marker: str = marker
        ) -> str:
            inj = "\n".join(f"{k} = {v!r}" for k, v in overrides.items())
            return src.replace(_marker, f"{inj}\n{_marker}", 1)

        env_vars = _build_kernel_env(
            tmp_repo.parent / f"sbx_rev02_revoke_{nb_name[:-6]}",
            fake_site_dir=fake_site,
        )
        with monkeypatch.context() as mp:
            for k, v in env_vars.items():
                mp.setenv(k, v)
            client = nbclient_mod.NotebookClient(
                nb_base,
                timeout=120,
                kernel_name="python3",
                resources={"metadata": {"path": str(tmp_repo)}},
            )
            with client.setup_kernel():
                # Lượt 1: chạy full hợp lệ có manual_review + bật API cross-check để kiểm chứng dọn biến tạm.
                nb_base.cells[first_code_idx].source = _with_overrides(
                    orig_cell1_src, {"RUN_OPTIONAL_API_CHECK": True}
                )
                for ci in code_indices:
                    client.execute_cell(nb_base.cells[ci], ci)
                out1_text, _, _ = _collect_cell_outputs_and_media(
                    nb_base.cells[first_code_idx]
                )
                assert "BUNDLE_READY=True" in out1_text
                opt1_text, _, _ = _collect_cell_outputs_and_media(
                    nb_base.cells[code_indices[-1]]
                )
                assert "API_CROSS_CHECK=OK" in opt1_text

                # Lưu alias trong biến người dùng (không được phép chạm tới _u_marker).
                capture_res = _execute_probe_cell_json(
                    client,
                    """
import json as _j
_u_pub = read_verified_public_csv
_u_mr = read_verified_manual_review_csv
_u_fig = show_verified_figure
_u_int = globals().get("_read_verified_bytes_internal")
_u_marker = "USER_VAR_PRESERVED"
print(_j.dumps({"has_u_int": callable(_u_int)}))
""",
                    cell_index=901,
                )
                assert capture_res["has_u_int"] is True

                # Lượt 2: làm hỏng YAML -> chạy lại cell 1 lỗi -> ép chạy tất cả cell sau -> probe pre-I/O.
                local_cfg.write_text("seed: -99\n", encoding="utf-8")
                try:
                    nb_base.cells[first_code_idx].source = _with_overrides(
                        orig_cell1_src, {"RUN_OPTIONAL_API_CHECK": True}
                    )
                    for ci in code_indices:
                        nb_base.cells[ci].outputs = []
                        nb_base.cells[ci].execution_count = None
                    with pytest.raises(CellExecutionError):
                        client.execute_cell(
                            nb_base.cells[first_code_idx], first_code_idx
                        )
                    for ci in downstream_indices:
                        client.execute_cell(nb_base.cells[ci], ci)
                        cell_text, has_table, has_png = _collect_cell_outputs_and_media(
                            nb_base.cells[ci]
                        )
                        assert (
                            "BUNDLE_READY=False" in cell_text
                            or "[NOT_READY]" in cell_text
                        ), f"{nb_name} cell {ci} did not remain fail-closed"
                        assert not has_table, (
                            f"{nb_name} cell {ci} rendered stale HTML table"
                        )
                        assert not has_png, f"{nb_name} cell {ci} rendered stale PNG"
                        assert "COMPOSITE_KEY_JOIN=OK" not in cell_text
                        assert "API_CROSS_CHECK=OK" not in cell_text

                    probe2 = _execute_probe_cell_json(
                        client,
                        f"""
import json as _j
from pathlib import Path as _P

_managed = {managed_clear_names!r}
_lingering = [n for n in _managed if globals().get(n) is not None]

_orig_rb = _P.read_bytes
_calls = {{
    "cur_pub": read_verified_public_csv,
    "cur_mr": read_verified_manual_review_csv,
    "cur_fig": show_verified_figure,
    "cur_int": globals().get("_read_verified_bytes_internal"),
    "alias_pub": _u_pub,
    "alias_mr": _u_mr,
    "alias_fig": _u_fig,
    "alias_int": _u_int,
}}
_args = {{
    "cur_pub": ({pub_csv!r},),
    "cur_mr": ({mr_csv!r},),
    "cur_fig": ({fig_png!r}, "probe"),
    "cur_int": ({f"manual_review/{mr_csv}"!r},),
    "alias_pub": ({pub_csv!r},),
    "alias_mr": ({mr_csv!r},),
    "alias_fig": ({fig_png!r}, "probe"),
    "alias_int": ({f"manual_review/{mr_csv}"!r},),
}}
_results = {{}}
for _k, _fn in _calls.items():
    if not callable(_fn):
        _results[_k] = {{"callable": False}}
        continue
    _io = {{"attempted": False}}
    def _trap_rb(self):
        _io["attempted"] = True
        raise RuntimeError("UNEXPECTED_IO")
    _P.read_bytes = _trap_rb
    try:
        _fn(*_args[_k])
        _results[_k] = {{"callable": True, "raised": False, "code": None, "io": _io["attempted"]}}
    except NotebookSafeError as _exc:
        _results[_k] = {{"callable": True, "raised": True, "code": _exc.error_code, "io": _io["attempted"]}}
    except RuntimeError:
        _results[_k] = {{"callable": True, "raised": True, "code": "runtime_or_io", "io": _io["attempted"]}}
    finally:
        _P.read_bytes = _orig_rb

print(_j.dumps({{
    "user_var_ok": globals().get("_u_marker") == "USER_VAR_PRESERVED",
    "lingering": _lingering,
    "results": _results,
}}))
""",
                        cell_index=902,
                    )
                    assert probe2["user_var_ok"] is True
                    assert probe2["lingering"] == [], (
                        f"{nb_name} lingering managed vars: {probe2['lingering']}"
                    )
                    for label, res in probe2["results"].items():
                        if res["callable"]:
                            assert res["raised"] is True, (
                                f"{nb_name} {label} returned data after verification failure!"
                            )
                            assert res["code"] == "bundle_not_verified", (
                                f"{nb_name} {label} wrong error code: {res}"
                            )
                            assert res["io"] is False, (
                                f"{nb_name} {label} attempted disk I/O after failure!"
                            )
                finally:
                    local_cfg.write_text(orig_local_yaml, encoding="utf-8")

                # Lượt 3: khôi phục YAML hợp lệ -> alias lượt 1 VẪN phải bị thu hồi vĩnh viễn.
                nb_base.cells[first_code_idx].source = _with_overrides(
                    orig_cell1_src, {"RUN_OPTIONAL_API_CHECK": False}
                )
                for ci in code_indices:
                    nb_base.cells[ci].outputs = []
                    nb_base.cells[ci].execution_count = None
                    client.execute_cell(nb_base.cells[ci], ci)
                out3_text, _, _ = _collect_cell_outputs_and_media(
                    nb_base.cells[first_code_idx]
                )
                assert "BUNDLE_READY=True" in out3_text

                probe3 = _execute_probe_cell_json(
                    client,
                    f"""
import json as _j
from pathlib import Path as _P

_r3_mr = read_verified_manual_review_csv
_r3_int = globals().get("_read_verified_bytes_internal")
_orig_rb = _P.read_bytes
_old_res = {{}}
for _k, _fn, _a in (
    ("u_mr", _u_mr, ({mr_csv!r},)),
    ("u_int", _u_int, ({f"manual_review/{mr_csv}"!r},)),
):
    _io = {{"attempted": False}}
    def _trap_rb(self):
        _io["attempted"] = True
        raise RuntimeError("UNEXPECTED_IO")
    _P.read_bytes = _trap_rb
    try:
        _fn(*_a)
        _old_res[_k] = {{"raised": False, "code": None, "io": _io["attempted"]}}
    except NotebookSafeError as _exc:
        _old_res[_k] = {{"raised": True, "code": _exc.error_code, "io": _io["attempted"]}}
    except RuntimeError:
        _old_res[_k] = {{"raised": True, "code": "runtime_or_io", "io": _io["attempted"]}}
    finally:
        _P.read_bytes = _orig_rb
print(_j.dumps({{"old_res": _old_res}}))
""",
                    cell_index=903,
                )
                for label, res in probe3["old_res"].items():
                    assert res == {
                        "raised": True,
                        "code": "bundle_not_verified",
                        "io": False,
                    }, f"{nb_name} {label} from Run 1 stayed usable in Run 3: {res}"

                # Lượt 4: chuyển sang bundle KHÔNG có manual_review trên cùng kernel.
                nb_base.cells[first_code_idx].source = _with_overrides(
                    orig_cell1_src,
                    {
                        "EXECUTION_MODE": "isolated_test",
                        "LOCAL_CONFIG_REL_PATH": "configs/no_mr.local.yaml",
                        "BUNDLE_REL_DIR": "artifacts/reports/eda_rev2_no_mr",
                        "RUN_OPTIONAL_API_CHECK": False,
                    },
                )
                for ci in code_indices:
                    nb_base.cells[ci].outputs = []
                    nb_base.cells[ci].execution_count = None
                    client.execute_cell(nb_base.cells[ci], ci)
                out4_text, _, _ = _collect_cell_outputs_and_media(
                    nb_base.cells[first_code_idx]
                )
                assert "BUNDLE_READY=True" in out4_text

                probe4 = _execute_probe_cell_json(
                    client,
                    f"""
import json as _j
from pathlib import Path as _P

_managed = {managed_clear_names!r}
_lingering = [n for n in _managed if globals().get(n) is not None]
_cur_mr_is_none = read_verified_manual_review_csv({mr_csv!r}) is None
_orig_rb = _P.read_bytes
_r3_res = {{}}
for _k, _fn, _a in (
    ("r3_mr", _r3_mr, ({mr_csv!r},)),
    ("r3_int", _r3_int, ({f"manual_review/{mr_csv}"!r},)),
):
    _io = {{"attempted": False}}
    def _trap_rb(self):
        _io["attempted"] = True
        raise RuntimeError("UNEXPECTED_IO")
    _P.read_bytes = _trap_rb
    try:
        _fn(*_a)
        _r3_res[_k] = {{"raised": False, "code": None, "io": _io["attempted"]}}
    except NotebookSafeError as _exc:
        _r3_res[_k] = {{"raised": True, "code": _exc.error_code, "io": _io["attempted"]}}
    except RuntimeError:
        _r3_res[_k] = {{"raised": True, "code": "runtime_or_io", "io": _io["attempted"]}}
    finally:
        _P.read_bytes = _orig_rb
print(_j.dumps({{
    "lingering": _lingering,
    "cur_mr_is_none": _cur_mr_is_none,
    "r3_res": _r3_res,
}}))
""",
                    cell_index=904,
                )
                assert probe4["lingering"] == [], (
                    f"{nb_name} lingering vars after switching to no-MR bundle: {probe4['lingering']}"
                )
                assert probe4["cur_mr_is_none"] is True
                for label, res in probe4["r3_res"].items():
                    assert res == {
                        "raised": True,
                        "code": "bundle_not_verified",
                        "io": False,
                    }, f"{nb_name} {label} from Run 3 leaked into Run 4: {res}"

    _assert_real_notebooks_unchanged(before_digests)


def test_rev02_p2_standalone_target_cells_nb03_cell7_and_nb04_cell5_without_prior_cells(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev02 P2: Chạy riêng NB03 cell 7 và NB04 cell 5 sau cell khởi tạo không gặp NameError và xử lý thiếu bảng đúng."""
    nbclient_mod, CellExecutionError = _require_kernel_execution_deps()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    records = _build_rich_step10_records(tmp_repo)
    publish_phase02_outputs(tmp_repo, records, from_interim=True)
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    local_cfg = _write_local_yaml(
        tmp_repo,
        output_dir="artifacts/reports/eda_v1",
        enable_encoders=False,
        enable_qwen=False,
        use_mutagen=False,
        export_manual_review=True,
    )
    rc = cli_eda.main(
        ["--config", str(base_cfg), "--local-config", str(local_cfg)],
        repo_root=tmp_repo,
    )
    cap = capsys.readouterr()
    assert rc == 0, cap.err + cap.out

    orig_local_yaml = local_cfg.read_text(encoding="utf-8")
    before_digests = _copy_real_notebooks_into_tmp_repo(tmp_repo)

    # NB03: chỉ chạy cell 1 rồi nhảy thẳng sang cell 7.
    nb03 = nbformat.reads(
        (tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[2]).read_text(encoding="utf-8"),
        as_version=4,
    )
    assert nb03.cells[1]["cell_type"] == "code"
    assert nb03.cells[7]["cell_type"] == "code"
    env_nb03 = _build_kernel_env(tmp_repo.parent / "sbx_rev02_nb03_cell7")
    with monkeypatch.context() as mp:
        for k, v in env_nb03.items():
            mp.setenv(k, v)
        client03 = nbclient_mod.NotebookClient(
            nb03,
            timeout=120,
            kernel_name="python3",
            resources={"metadata": {"path": str(tmp_repo)}},
        )
        with client03.setup_kernel():
            client03.execute_cell(nb03.cells[1], 1)
            client03.execute_cell(nb03.cells[7], 7)
            c7_text, _, _ = _collect_cell_outputs_and_media(nb03.cells[7])
            assert "outside_sample_not_selected" in c7_text
            assert "undetermined_in_bundle" in c7_text

            # Sau reset lỗi trên cùng kernel -> cell 7 phải fail-closed.
            local_cfg.write_text("seed: -99\n", encoding="utf-8")
            try:
                nb03.cells[1].outputs = []
                nb03.cells[7].outputs = []
                with pytest.raises(CellExecutionError):
                    client03.execute_cell(nb03.cells[1], 1)
                client03.execute_cell(nb03.cells[7], 7)
                c7_fail, has_table, _ = _collect_cell_outputs_and_media(nb03.cells[7])
                assert "BUNDLE_READY=False" in c7_fail or "[NOT_READY]" in c7_fail
                assert not has_table
                assert "outside_sample_not_selected" not in c7_fail
            finally:
                local_cfg.write_text(orig_local_yaml, encoding="utf-8")

    # NB04: chỉ chạy cell 1 rồi nhảy thẳng sang cell 5.
    nb04 = nbformat.reads(
        (tmp_repo / "notebooks" / REQUIRED_NOTEBOOKS[3]).read_text(encoding="utf-8"),
        as_version=4,
    )
    assert nb04.cells[1]["cell_type"] == "code"
    assert nb04.cells[5]["cell_type"] == "code"
    env_nb04 = _build_kernel_env(tmp_repo.parent / "sbx_rev02_nb04_cell5")
    with monkeypatch.context() as mp:
        for k, v in env_nb04.items():
            mp.setenv(k, v)
        client04 = nbclient_mod.NotebookClient(
            nb04,
            timeout=120,
            kernel_name="python3",
            resources={"metadata": {"path": str(tmp_repo)}},
        )
        with client04.setup_kernel():
            client04.execute_cell(nb04.cells[1], 1)
            client04.execute_cell(nb04.cells[5], 5)
            c5_text, _, _ = _collect_cell_outputs_and_media(nb04.cells[5])
            assert "COMPOSITE_KEY_JOIN=OK" in c5_text
            assert "empty_nmf_topics_with_keywords=" in c5_text

            # Giả lập thiếu topic_model_selection.csv -> KHÔNG được báo số nhóm NMF rỗng bằng 0.
            wrap_cell = nbformat.v4.new_code_cell(
                "_orig_pub_reader = read_verified_public_csv\n"
                "def read_verified_public_csv(fname):\n"
                "    if fname == 'topic_model_selection.csv':\n"
                "        return None\n"
                "    return _orig_pub_reader(fname)\n"
            )
            wrap_cell["id"] = "rev02-wrap-reader"
            client04.nb["cells"].append(wrap_cell)
            try:
                client04.execute_cell(wrap_cell, len(client04.nb["cells"]) - 1)
            finally:
                client04.nb["cells"].pop()
            nb04.cells[5].outputs = []
            client04.execute_cell(nb04.cells[5], 5)
            c5_missing_sel, _, _ = _collect_cell_outputs_and_media(nb04.cells[5])
            assert "COMPOSITE_KEY_JOIN=OK" in c5_missing_sel
            assert "empty_nmf_topics_with_keywords=0" not in c5_missing_sel
            assert (
                "empty_nmf_topics_with_keywords=unknown_missing_selection_table"
                in c5_missing_sel
            )

            # Sau reset lỗi trên cùng kernel -> cell 5 phải fail-closed.
            local_cfg.write_text("seed: -99\n", encoding="utf-8")
            try:
                nb04.cells[1].outputs = []
                nb04.cells[5].outputs = []
                with pytest.raises(CellExecutionError):
                    client04.execute_cell(nb04.cells[1], 1)
                client04.execute_cell(nb04.cells[5], 5)
                c5_fail, _, _ = _collect_cell_outputs_and_media(nb04.cells[5])
                assert "BUNDLE_READY=False" in c5_fail or "[NOT_READY]" in c5_fail
                assert "COMPOSITE_KEY_JOIN=OK" not in c5_fail
            finally:
                local_cfg.write_text(orig_local_yaml, encoding="utf-8")

    _assert_real_notebooks_unchanged(before_digests)


def test_rev02_p2_hygiene_duplicate_24hex_cell_id_never_leaks_via_nbformat_warnings_or_logs(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev02 P2: Hai cell trùng ID giả 24-hex không được làm rò ID qua warning, stdout/stderr, log hay báo cáo lỗi."""
    dup_hex_id = "deadbeefcafebabe01234567"
    nb_dir = tmp_path / "nbs"
    nb_dir.mkdir()
    for name in REQUIRED_NOTEBOOKS:
        (nb_dir / name).write_text(nbformat.writes(_make_clean_nb()), encoding="utf-8")

    raw_nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {"name": "python"},
        },
        "cells": [
            {
                "cell_type": "markdown",
                "id": dup_hex_id,
                "metadata": {},
                "source": "# Tiêu đề\n",
            },
            {
                "cell_type": "code",
                "id": dup_hex_id,
                "metadata": {},
                "execution_count": None,
                "outputs": [],
                "source": "x = 1\n",
            },
        ],
    }
    target = nb_dir / "dup_24hex.ipynb"
    raw_bytes = json.dumps(raw_nb, ensure_ascii=False, indent=2).encode("utf-8")
    target.write_bytes(raw_bytes)

    filters_before = list(warnings.filters)
    with (
        caplog.at_level(logging.DEBUG),
        warnings.catch_warnings(record=True) as caught_warnings,
    ):
        warnings.simplefilter("always")
        file_violations = inspect_notebook_hygiene(target)
        dir_violations = scan_notebooks_directory(nb_dir)
    assert list(warnings.filters) == filters_before

    cap = capsys.readouterr()
    for label, vlist in (("file", file_violations), ("dir", dir_violations)):
        kinds = {v.violation_kind for v in vlist}
        assert "duplicate_cell_id" in kinds, f"{label}: {_format_violations(vlist)}"
        assert "standalone_24hex_id" in kinds, f"{label}: {_format_violations(vlist)}"
        assert dup_hex_id.casefold() not in _format_violations(vlist).casefold()
        assert dup_hex_id.casefold() not in repr(vlist).casefold()

    assert target.read_bytes() == raw_bytes
    assert dup_hex_id.casefold() not in cap.out.casefold()
    assert dup_hex_id.casefold() not in cap.err.casefold()
    assert dup_hex_id.casefold() not in caplog.text.casefold()
    for w in caught_warnings:
        assert dup_hex_id.casefold() not in str(w.message).casefold(), (
            f"Warning leaked raw 24-hex cell id via {w.category.__name__}"
        )
