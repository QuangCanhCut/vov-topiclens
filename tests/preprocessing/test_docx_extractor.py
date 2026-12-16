"""Kiểm thử đơn vị và tích hợp cho `vov_data_preprocessing.docx_extractor` (Giai đoạn 02 — Bước 3).

Toàn bộ kiểm thử dùng DOCX tổng hợp do `python-docx` và `zipfile` tạo trong `tmp_path`
hoặc `io.BytesIO`; tuyệt đối không đọc `vov_data_collector/data/`, `state.sqlite3`,
`selectors.json` hay tệp YAML cục bộ thật.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import traceback
import unicodedata
import zipfile
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import docx
import pytest
from lxml import etree

from vov_data_preprocessing import docx_extractor
from vov_data_preprocessing.config import PreprocessingConfig, load_config
from vov_data_preprocessing.docx_extractor import (
    DocxExtractionError,
    DocxKind,
    classify_extracted_docx_text,
    extract_docx_text,
    extract_manifest_docx_records,
    extract_record_docx,
    extract_verified_docx_file,
    iter_extracted_docx_records,
    should_extract_docx,
)
from vov_data_preprocessing.io_manifest import (
    ManifestIntegrityError,
    ManifestSourceError,
    VerifiedManifestRecord,
    iter_verified_manifest_records,
    load_and_verify_manifest,
)
from vov_data_preprocessing.schemas import (
    FileVerificationState,
    QualityFlag,
    make_record_id,
)

ALL_DOCX_KINDS: tuple[DocxKind, ...] = ("original", "edited")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _save_doc_bytes(doc: docx.document.Document) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _write_docx_bytes(path: Path, payload: bytes) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return payload


def _make_valid_docx_bytes(text: str) -> bytes:
    doc = docx.Document()
    for line in text.split("\n"):
        doc.add_paragraph(line)
    return _save_doc_bytes(doc)


def _rewrite_docx_zip(
    base_docx_bytes: bytes,
    *,
    drop_members: set[str] | None = None,
    replace_members: dict[str, bytes] | None = None,
) -> bytes:
    drop_set = drop_members or set()
    replacements = replace_members or {}
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(base_docx_bytes), "r") as zin,
        zipfile.ZipFile(out, "w") as zout,
    ):
        for item in zin.infolist():
            if item.filename in drop_set:
                continue
            data = replacements.get(item.filename, zin.read(item.filename))
            zout.writestr(item, data)
    return out.getvalue()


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


def _make_verified_record(
    local_key: str = "0123456789abcdef01234567",
    *,
    title_raw: str = "Bản tin tổng hợp",
    original_file: FileVerificationState | None = None,
    edited_file: FileVerificationState | None = None,
    audio_file: FileVerificationState | None = None,
    quality_flags: list[QualityFlag] | None = None,
    line_number: int = 1,
) -> VerifiedManifestRecord:
    return VerifiedManifestRecord(
        line_number=line_number,
        local_key=local_key,
        record_id=make_record_id(local_key),
        title_raw=title_raw,
        existing_category=None,
        existing_category_reason="disabled",
        original_file=original_file
        or FileVerificationState(
            collector_status="missing",
            extraction_succeeded=None,
        ),
        edited_file=edited_file
        or FileVerificationState(
            collector_status="missing",
            extraction_succeeded=None,
        ),
        audio_file=audio_file
        or FileVerificationState(
            collector_status="missing",
            extraction_succeeded=None,
        ),
        quality_flags=quality_flags or [],
    )


def _make_ok_state_for_bytes(
    rel_path: str,
    payload: bytes,
    *,
    skip_sha256: bool = False,
) -> FileVerificationState:
    return FileVerificationState(
        collector_status="ok",
        relative_path=rel_path,
        manifest_bytes=len(payload),
        manifest_sha256=_sha256_bytes(payload),
        file_exists=True,
        actual_bytes=len(payload),
        sha256_checked=not skip_sha256,
        integrity_passed=not skip_sha256,
        extraction_succeeded=None,
        error_code=None,
    )


def test_vietnamese_nfd_tabs_breaks_blank_paragraphs_asr_errors_and_ooxml_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """1. Bảo toàn NFD tiếng Việt, tab, khoảng trắng, ngắt dòng, đoạn trống, lỗi ASR và đường dẫn fallback OOXML."""
    doc = docx.Document()
    p1 = doc.add_paragraph()
    # Dấu tổ hợp NFD + viết hoa tên riêng + hai khoảng trắng + lỗi ASR
    nfd_part = unicodedata.normalize(
        "NFD", "ĐỒNG BẰNG SÔNG CỬU LONG — Tiến độ thủy lợi"
    )
    run1 = p1.add_run(nfd_part)
    run1.add_tab()
    run1.add_text("hai  khoảng   trắng (ASR: cô vít mười chín, xăng dầu E5).")
    run1.add_break()
    run1.add_text("Dòng mềm giữ nguyên.")

    doc.add_paragraph("")
    doc.add_paragraph("Đoạn sau đoạn trống, giữ nguyên dấu câu: 12,5%; VOV1!")

    tbl = doc.add_table(rows=1, cols=2)
    tbl.cell(0, 0).text = "Mục"
    tbl.cell(0, 1).text = "Giá trị"

    docx_path = tmp_path / "vietnamese_fidelity.docx"
    payload = _write_docx_bytes(docx_path, _save_doc_bytes(doc))

    expected = (
        f"{nfd_part}\thai  khoảng   trắng (ASR: cô vít mười chín, xăng dầu E5)."
        "\nDòng mềm giữ nguyên."
        "\n\nĐoạn sau đoạn trống, giữ nguyên dấu câu: 12,5%; VOV1!"
        "\nMục | Giá trị"
    )

    extracted_file = extract_docx_text(docx_path)
    extracted_stream = extract_docx_text(io.BytesIO(payload))
    assert extracted_file == expected
    assert extracted_stream == expected
    assert not unicodedata.is_normalized("NFC", extracted_file)
    assert not extracted_file.endswith("\n")

    # Kiểm chứng nhánh fallback OOXML khi phiên bản không cung cấp iter_inner_content()
    real_open = docx_extractor._open_docx_document

    class _NoInnerContentProxy:
        def __init__(self, wrapped: Any) -> None:
            self._wrapped = wrapped
            self.element = wrapped.element

    monkeypatch.setattr(
        docx_extractor,
        "_open_docx_document",
        lambda stream: _NoInnerContentProxy(real_open(stream)),
    )
    extracted_fallback = extract_docx_text(docx_path)
    assert extracted_fallback == expected


def test_block_order_required_example_tables_merges_nested_and_custom_separator(
    tmp_path: Path,
) -> None:
    """2. Đúng thứ tự đoạn-bảng-đoạn, chỉ có bảng, nhiều đoạn trong ô, ô gộp, ô trùng chữ, bảng lồng và separator."""
    # Ví dụ bắt buộc trong đặc tả
    req_doc = docx.Document()
    req_doc.add_paragraph("Bản tin tài chính")
    req_doc.add_paragraph("Thị trường ghi nhận nhiều biến động.")
    req_tbl = req_doc.add_table(rows=2, cols=2)
    req_tbl.cell(0, 0).text = "Chỉ số"
    req_tbl.cell(0, 1).text = "Thay đổi"
    req_tbl.cell(1, 0).text = "VN-Index"
    req_tbl.cell(1, 1).text = "+1,2%"
    req_doc.add_paragraph("Nhà đầu tư tiếp tục theo dõi thị trường.")

    req_path = tmp_path / "required_example.docx"
    _write_docx_bytes(req_path, _save_doc_bytes(req_doc))
    assert extract_docx_text(req_path) == (
        "Bản tin tài chính\n"
        "Thị trường ghi nhận nhiều biến động.\n"
        "Chỉ số | Thay đổi\n"
        "VN-Index | +1,2%\n"
        "Nhà đầu tư tiếp tục theo dõi thị trường."
    )

    # Tài liệu chỉ có bảng + 2 đoạn trong ô + separator tùy chỉnh
    tbl_only = docx.Document()
    t1 = tbl_only.add_table(rows=1, cols=2)
    c0 = t1.cell(0, 0)
    c0.paragraphs[0].text = "Dòng một"
    c0.add_paragraph("Dòng hai")
    t1.cell(0, 1).text = "Cột hai"
    tbl_only_path = tmp_path / "table_only.docx"
    _write_docx_bytes(tbl_only_path, _save_doc_bytes(tbl_only))
    assert extract_docx_text(tbl_only_path, table_cell_separator=" :: ") == (
        "Dòng một\nDòng hai :: Cột hai"
    )

    # Ô gộp ngang, gộp dọc (kể cả hàng chỉ chứa ô gộp dọc tiếp nối), hai ô độc lập trùng chữ, và bảng lồng
    complex_doc = docx.Document()
    t2 = complex_doc.add_table(rows=4, cols=3)
    t2.cell(0, 0).merge(t2.cell(0, 1))
    t2.cell(0, 0).text = "Gộp ngang"
    t2.cell(0, 2).text = "C02"

    t2.cell(1, 0).merge(t2.cell(2, 0))
    t2.cell(1, 0).text = "Gộp dọc"
    t2.cell(1, 1).text = "Trùng chữ"
    t2.cell(1, 2).text = "Trùng chữ"

    nested_host = t2.cell(2, 1)
    nested_host.paragraphs[0].text = "Trước bảng lồng"
    nested = nested_host.add_table(rows=1, cols=2)
    nested.cell(0, 0).text = "Con 1"
    nested.cell(0, 1).text = "Con 2"
    nested_host.add_paragraph("Sau bảng lồng")
    t2.cell(2, 2).text = "C22"

    # Hàng 3 gộp dọc toàn hàng từ (1,0) -> không tạo thêm dòng lặp, nhưng (3,1) và (3,2) gộp ngang riêng
    t2.cell(3, 0).merge(t2.cell(3, 2))
    t2.cell(3, 0).text = "Chân bảng"

    complex_path = tmp_path / "complex_table.docx"
    _write_docx_bytes(complex_path, _save_doc_bytes(complex_doc))
    extracted_complex = extract_docx_text(complex_path)
    # Lưu ý python-docx add_table() chèn một paragraph rỗng trước/sau bảng lồng bên trong ô
    assert extracted_complex == (
        "Gộp ngang | C02\n"
        "Gộp dọc | Trùng chữ | Trùng chữ\n"
        "Trước bảng lồng\nCon 1 | Con 2\n\nSau bảng lồng | C22\n"
        "Chân bảng"
    )


@pytest.mark.parametrize("kind", ALL_DOCX_KINDS)
def test_empty_whitespace_blank_table_and_min_char_length_thresholds(
    tmp_repo: Path,
    kind: DocxKind,
) -> None:
    """3. Tài liệu rỗng, chỉ khoảng trắng, bảng ô trống và ranh giới ngưỡng N-1 / N / N+1."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    expected_empty_flag = (
        QualityFlag.EMPTY_ORIGINAL if kind == "original" else QualityFlag.EMPTY_EDITED
    )
    expected_short_flag = (
        QualityFlag.TOO_SHORT_ORIGINAL
        if kind == "original"
        else QualityFlag.TOO_SHORT_EDITED
    )

    # 3a. DOCX rỗng chuẩn
    empty_doc = docx.Document()
    empty_bytes = _save_doc_bytes(empty_doc)
    _write_docx_bytes(raw_dir / f"{kind}/empty.docx", empty_bytes)
    res_empty = extract_verified_docx_file(
        _make_ok_state_for_bytes(f"{kind}/empty.docx", empty_bytes),
        kind,
        raw_data_dir=raw_dir,
        min_char_length=10,
    )
    assert res_empty.outcome == "empty"
    assert res_empty.raw_text == ""
    assert res_empty.file_state.extraction_succeeded is True
    assert res_empty.added_flags == [expected_empty_flag]

    # 3b. Chỉ khoảng trắng / tab
    ws_bytes = _make_valid_docx_bytes("   \t  \n  ")
    _write_docx_bytes(raw_dir / f"{kind}/ws.docx", ws_bytes)
    res_ws = extract_verified_docx_file(
        _make_ok_state_for_bytes(f"{kind}/ws.docx", ws_bytes),
        kind,
        raw_data_dir=raw_dir,
        min_char_length=10,
    )
    assert res_ws.outcome == "empty"
    assert res_ws.raw_text == "   \t  \n  "
    assert res_ws.added_flags == [expected_empty_flag]

    # 3c. Bảng 2x2 toàn ô trống -> có ' | ' trong raw_text nhưng vẫn là empty, không thành too_short
    blank_tbl_doc = docx.Document()
    blank_tbl = blank_tbl_doc.add_table(rows=2, cols=2)
    blank_tbl.cell(0, 0).text = "  "
    blank_tbl.cell(0, 1).text = ""
    blank_tbl_bytes = _save_doc_bytes(blank_tbl_doc)
    _write_docx_bytes(raw_dir / f"{kind}/blank_tbl.docx", blank_tbl_bytes)
    res_tbl = extract_verified_docx_file(
        _make_ok_state_for_bytes(f"{kind}/blank_tbl.docx", blank_tbl_bytes),
        kind,
        raw_data_dir=raw_dir,
        min_char_length=10,
    )
    assert res_tbl.outcome == "empty"
    assert res_tbl.raw_text == "   | \n | "
    assert res_tbl.added_flags == [expected_empty_flag]
    assert expected_short_flag not in res_tbl.added_flags

    # 3d. Bảng có chữ rất ngắn ("A" + "B") không bị tính nhầm độ dài của separator " |||| "
    sep_doc = docx.Document()
    sep_tbl = sep_doc.add_table(rows=1, cols=2)
    sep_tbl.cell(0, 0).text = "A"
    sep_tbl.cell(0, 1).text = "B"
    sep_bytes = _save_doc_bytes(sep_doc)
    _write_docx_bytes(raw_dir / f"{kind}/sep_short.docx", sep_bytes)
    res_sep = extract_verified_docx_file(
        _make_ok_state_for_bytes(f"{kind}/sep_short.docx", sep_bytes),
        kind,
        raw_data_dir=raw_dir,
        table_cell_separator=" |||||||| ",
        min_char_length=5,
    )
    assert res_sep.raw_text == "A |||||||| B"
    assert res_sep.outcome == "too_short"
    assert res_sep.added_flags == [expected_short_flag]

    # 3e. Kiểm tra ranh giới ngưỡng N=10 với N-1 (9), N (10), N+1 (11) và khoảng trắng đầu/cuối không đổi raw_text
    threshold = 10
    for length, expected_outcome, expected_flags in (
        (threshold - 1, "too_short", [expected_short_flag]),
        (threshold, "extracted", []),
        (threshold + 1, "extracted", []),
    ):
        raw_with_spaces = f"  {'x' * length}  "
        payload = _make_valid_docx_bytes(raw_with_spaces)
        rel = f"{kind}/len_{length}.docx"
        _write_docx_bytes(raw_dir / rel, payload)
        res = extract_verified_docx_file(
            _make_ok_state_for_bytes(rel, payload),
            kind,
            raw_data_dir=raw_dir,
            min_char_length=threshold,
        )
        assert res.outcome == expected_outcome
        assert res.raw_text == raw_with_spaces
        assert res.added_flags == expected_flags
        assert res.file_state.extraction_succeeded is True

    # Kiểm tra classify_extracted_docx_text loại trừ lẫn nhau
    out_empty, flags_empty = classify_extracted_docx_text(
        " | ", "", kind, min_char_length=5
    )
    assert out_empty == "empty"
    assert flags_empty == [expected_empty_flag]


@pytest.mark.parametrize("kind", ALL_DOCX_KINDS)
@pytest.mark.parametrize(
    ("variant_name", "expected_error_code"),
    [
        ("zero_bytes", "corrupt_zip"),
        ("fake_text_docx", "corrupt_zip"),
        ("broken_zip_header", "corrupt_zip"),
        ("zip_missing_content_types", "missing_docx_part"),
        ("missing_document_xml", "missing_docx_part"),
        ("missing_officedocument_rel", "missing_docx_part"),
        ("wrong_content_type", "invalid_docx_content_type"),
        ("malformed_document_xml", "corrupt_xml"),
        ("malformed_content_types_xml", "corrupt_xml"),
        ("invalid_utf8_xml", "corrupt_xml"),
        ("wrong_root_missing_body", "invalid_docx_structure"),
    ],
)
def test_corrupt_docx_variants_even_when_step2_hash_matches(
    tmp_repo: Path,
    kind: DocxKind,
    variant_name: str,
    expected_error_code: str,
) -> None:
    """4. Các biến thể DOCX hỏng (kể cả khi bytes & SHA-256 khớp manifest ở Bước 2) đều gắn corrupt_*_docx."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    base_bytes = _make_valid_docx_bytes("Nội dung mẫu hợp lệ cho việc tạo gói hỏng.")

    payloads: dict[str, bytes] = {
        "zero_bytes": b"",
        "fake_text_docx": b"This is plain text pretending to be a DOCX file.",
        "broken_zip_header": b"PK\x03\x04corrupted_header_payload",
        "zip_missing_content_types": _rewrite_docx_zip(
            base_bytes, drop_members={"[Content_Types].xml"}
        ),
        "missing_document_xml": _rewrite_docx_zip(
            base_bytes, drop_members={"word/document.xml"}
        ),
        "missing_officedocument_rel": _rewrite_docx_zip(
            base_bytes,
            replace_members={
                "_rels/.rels": b"<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'/>"
            },
        ),
        "wrong_content_type": _rewrite_docx_zip(
            base_bytes,
            replace_members={
                "[Content_Types].xml": _rewrite_content_types_to_xlsx(base_bytes)
            },
        ),
        "malformed_document_xml": _rewrite_docx_zip(
            base_bytes,
            replace_members={"word/document.xml": b"<w:document><unclosed>"},
        ),
        "malformed_content_types_xml": _rewrite_docx_zip(
            base_bytes,
            replace_members={"[Content_Types].xml": b"<Types><broken"},
        ),
        "invalid_utf8_xml": _rewrite_docx_zip(
            base_bytes,
            replace_members={
                "word/document.xml": b"<?xml version='1.0' encoding='UTF-8'?><w:document>\xff\xfe</w:document>"
            },
        ),
        "wrong_root_missing_body": _rewrite_docx_zip(
            base_bytes,
            replace_members={"word/document.xml": b"<root/>"},
        ),
    }

    bad_bytes = payloads[variant_name]
    local_key = "abcdef0123456789abcdef01"
    rel_path = f"{kind}/{local_key}.docx"
    files = {kind: _write_raw_asset(raw_dir, rel_path, bad_bytes)}
    manifest_path = raw_dir / "manifest.jsonl"
    manifest_path.write_text(
        _make_manifest_line(local_key, files=files) + "\n", encoding="utf-8"
    )

    cfg = _load_tmp_config(tmp_repo)
    step2 = load_and_verify_manifest(cfg, repo_root=tmp_repo)
    assert step2.is_official_eligible is True
    step2_state = getattr(step2.records[0], f"{kind}_file")
    assert step2_state.integrity_passed is True

    step3 = extract_manifest_docx_records(step2, cfg, repo_root=tmp_repo)
    rec = step3.records[0]
    out_state = getattr(rec, f"{kind}_file")
    expected_corrupt_flag = (
        QualityFlag.CORRUPT_ORIGINAL_DOCX
        if kind == "original"
        else QualityFlag.CORRUPT_EDITED_DOCX
    )

    assert getattr(rec, f"{kind}_outcome") == "corrupt"
    assert getattr(rec, f"{kind}_raw_text") is None
    assert out_state.file_exists is True
    assert out_state.integrity_passed is True
    assert out_state.extraction_succeeded is False
    assert out_state.error_code == expected_error_code
    assert expected_corrupt_flag in rec.quality_flags
    assert (
        QualityFlag.MISSING_ORIGINAL not in rec.quality_flags
        if kind == "original"
        else QualityFlag.MISSING_EDITED not in rec.quality_flags
    )
    assert QualityFlag.FILE_NOT_FOUND_ORIGINAL not in rec.quality_flags
    assert QualityFlag.FILE_NOT_FOUND_EDITED not in rec.quality_flags


def _rewrite_content_types_to_xlsx(base_docx_bytes: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(base_docx_bytes), "r") as zin:
        ct = zin.read("[Content_Types].xml")
    return ct.replace(
        b"wordprocessingml.document.main+xml",
        b"spreadsheetml.sheet.main+xml",
    )


def test_ineligible_unsafe_modified_permission_and_parser_spy(
    tmp_repo: Path,
    make_dir_link,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """5. Không gọi parser khi không đủ điều kiện/path không an toàn/file đổi sau Bước 2/lỗi quyền."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    parser_calls = 0
    real_open_doc = docx_extractor._open_docx_document

    def _spied_open_doc(stream: Any) -> Any:
        nonlocal parser_calls
        parser_calls += 1
        return real_open_doc(stream)

    monkeypatch.setattr(docx_extractor, "_open_docx_document", _spied_open_doc)

    # 5a. Các trường hợp bị chặn ngay ở should_extract_docx -> parser không chạy
    valid_bytes = _make_valid_docx_bytes(
        "Nội dung dài hợp lệ cho bản tin thời sự buổi sáng tại Hà Nội."
    )
    _write_docx_bytes(raw_dir / "original/orphan.docx", valid_bytes)

    ineligible_cases = [
        ("missing", FileVerificationState(collector_status="missing"), ()),
        (
            "unavailable_with_file",
            FileVerificationState(
                collector_status="unavailable",
                relative_path="original/orphan.docx",
                file_exists=True,
                actual_bytes=len(valid_bytes),
            ),
            (QualityFlag.UNAVAILABLE_ORIGINAL,),
        ),
        (
            "error_status",
            FileVerificationState(collector_status="error"),
            (QualityFlag.ERROR_ORIGINAL,),
        ),
        (
            "file_not_exists",
            FileVerificationState(
                collector_status="ok",
                relative_path="original/missing.docx",
                manifest_bytes=10,
                manifest_sha256="a" * 64,
                file_exists=False,
            ),
            (QualityFlag.FILE_NOT_FOUND_ORIGINAL,),
        ),
        (
            "incomplete_ok_metadata",
            FileVerificationState(
                collector_status="ok",
                relative_path="original/orphan.docx",
                manifest_bytes=None,
                manifest_sha256="a" * 64,
                file_exists=True,
                actual_bytes=len(valid_bytes),
                error_code="incomplete_ok_metadata",
            ),
            (),
        ),
        (
            "size_mismatch",
            FileVerificationState(
                collector_status="ok",
                relative_path="original/orphan.docx",
                manifest_bytes=len(valid_bytes) + 1,
                manifest_sha256=_sha256_bytes(valid_bytes),
                file_exists=True,
                actual_bytes=len(valid_bytes),
                sha256_checked=True,
                integrity_passed=False,
            ),
            (QualityFlag.SIZE_MISMATCH_ORIGINAL,),
        ),
        (
            "sha256_mismatch_even_with_skip_flag",
            FileVerificationState(
                collector_status="ok",
                relative_path="original/orphan.docx",
                manifest_bytes=len(valid_bytes),
                manifest_sha256="0" * 64,
                file_exists=True,
                actual_bytes=len(valid_bytes),
                sha256_checked=True,
                integrity_passed=False,
            ),
            (QualityFlag.SHA256_MISMATCH_ORIGINAL,),
        ),
        (
            "unsafe_path_step2",
            FileVerificationState(
                collector_status="ok",
                relative_path=None,
                file_exists=False,
                error_code="unsafe_path",
            ),
            (),
        ),
    ]

    for _, state, flags in ineligible_cases:
        decision = should_extract_docx(
            state,
            "original",
            record_flags=flags,
            is_trial_run=True,
            skip_sha256_used=True,
        )
        assert decision.eligible is False
        res = extract_verified_docx_file(
            state,
            "original",
            raw_data_dir=raw_dir,
            record_flags=flags,
            is_trial_run=True,
            skip_sha256_used=True,
        )
        assert res.outcome == "skipped"
        assert res.raw_text is None
        assert res.file_state.extraction_succeeded is None
        assert res.added_flags == []

    assert parser_calls == 0

    # 5b. Symlink / junction thoát root bị chặn trước khi mở
    outside_dir = tmp_repo.parent / "outside_secret"
    outside_dir.mkdir()
    _write_docx_bytes(outside_dir / "secret.docx", valid_bytes)
    link_dir = raw_dir / "original" / "escaped_link"
    make_dir_link(link_dir, outside_dir)
    escaped_state = _make_ok_state_for_bytes(
        "original/escaped_link/secret.docx", valid_bytes
    )
    res_escape = extract_verified_docx_file(
        escaped_state, "original", raw_data_dir=raw_dir
    )
    assert res_escape.outcome == "io_error"
    assert res_escape.error_code == "unsafe_path"
    assert res_escape.file_state.file_exists is False
    assert res_escape.file_state.extraction_succeeded is False
    assert parser_calls == 0

    # 5c. Tệp bị thay đổi sau Bước 2 (cùng kích thước khác nội dung, khác kích thước, bị xóa, thành thư mục)
    changed_same_len_rel = "original/changed_same_len.docx"
    orig_payload = _make_valid_docx_bytes("Bản tin ban đầu dài đúng chuẩn AAAA.")
    _write_docx_bytes(raw_dir / changed_same_len_rel, orig_payload)
    state_same_len = _make_ok_state_for_bytes(changed_same_len_rel, orig_payload)
    # Sửa 1 byte giữ nguyên độ dài
    _write_docx_bytes(
        raw_dir / changed_same_len_rel,
        orig_payload[:-1] + (b"B" if orig_payload[-1:] != b"B" else b"C"),
    )
    res_changed_same = extract_verified_docx_file(
        state_same_len, "original", raw_data_dir=raw_dir
    )
    assert res_changed_same.outcome == "source_changed"
    assert res_changed_same.error_code == "source_modified_after_verification"
    assert res_changed_same.file_state.integrity_passed is False
    assert res_changed_same.file_state.extraction_succeeded is False
    assert res_changed_same.added_flags == []

    # Đổi kích thước
    changed_size_rel = "original/changed_size.docx"
    _write_docx_bytes(raw_dir / changed_size_rel, orig_payload)
    state_diff_size = _make_ok_state_for_bytes(changed_size_rel, orig_payload)
    _write_docx_bytes(raw_dir / changed_size_rel, orig_payload + b"extra")
    res_changed_size = extract_verified_docx_file(
        state_diff_size, "original", raw_data_dir=raw_dir
    )
    assert res_changed_size.outcome == "source_changed"
    assert res_changed_size.error_code == "source_modified_after_verification"

    # Bị xóa sau Bước 2
    deleted_rel = "original/deleted_after.docx"
    _write_docx_bytes(raw_dir / deleted_rel, orig_payload)
    state_deleted = _make_ok_state_for_bytes(deleted_rel, orig_payload)
    (raw_dir / deleted_rel).unlink()
    res_deleted = extract_verified_docx_file(
        state_deleted, "original", raw_data_dir=raw_dir
    )
    assert res_deleted.outcome == "source_changed"
    assert res_deleted.file_state.file_exists is False
    assert res_deleted.file_state.integrity_passed is False

    # Lỗi quyền đọc (mocked PermissionError) -> io_error, không gắn corrupt
    perm_rel = "original/perm_denied.docx"
    _write_docx_bytes(raw_dir / perm_rel, orig_payload)
    state_perm = _make_ok_state_for_bytes(perm_rel, orig_payload)
    real_path_open = Path.open

    def _deny_perm_open(self: Path, *args: Any, **kwargs: Any):
        if self.name == "perm_denied.docx":
            raise PermissionError("Simulated OS permission denial")
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _deny_perm_open)
    res_perm = extract_verified_docx_file(state_perm, "original", raw_data_dir=raw_dir)
    assert res_perm.outcome == "io_error"
    assert res_perm.error_code == "permission_denied"
    assert res_perm.file_state.extraction_succeeded is False
    assert res_perm.added_flags == []
    assert parser_calls == 0


def test_trial_modes_context_gating_and_audio_untouched(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """6. Trial --limit, trial --skip-sha256, thiếu ngữ cảnh trial và audio không bị mở lại."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key = "11223344556677889900aabb"
    orig_bytes = _make_valid_docx_bytes(
        "Bản tin thử nghiệm số một phục vụ kiểm tra quy trình tiền xử lý VOV."
    )
    edit_bytes = _make_valid_docx_bytes(
        "Bản tin thử nghiệm số một đã biên tập phục vụ kiểm tra quy trình VOV."
    )
    audio_bytes = b"SYNTH_MP3_BYTES_DO_NOT_READ"

    files = {
        "original": _write_raw_asset(raw_dir, f"original/{key}.docx", orig_bytes),
        "edited": _write_raw_asset(raw_dir, f"edited/{key}.docx", edit_bytes),
        "audio": _write_raw_asset(raw_dir, f"audio/{key}.mp3", audio_bytes),
    }
    (raw_dir / "manifest.jsonl").write_text(
        _make_manifest_line(key, files=files) + "\n", encoding="utf-8"
    )

    audio_opened = False
    real_open = Path.open

    def _spy_audio_open(self: Path, *args: Any, **kwargs: Any):
        nonlocal audio_opened
        if self.suffix == ".mp3":
            audio_opened = True
        return real_open(self, *args, **kwargs)

    # 6a. Trial chỉ đặt limit -> dùng điều kiện đầy đủ, giữ is_trial_run=True, is_official_eligible=False
    cfg_limit = _load_tmp_config(tmp_repo, cli_overrides={"runtime": {"limit": 1}})
    step2_limit = load_and_verify_manifest(cfg_limit, repo_root=tmp_repo)
    assert step2_limit.is_trial_run is True
    assert step2_limit.skip_sha256_used is False
    assert step2_limit.is_official_eligible is False

    monkeypatch.setattr(Path, "open", _spy_audio_open)
    step3_limit = extract_manifest_docx_records(
        step2_limit, cfg_limit, repo_root=tmp_repo
    )
    assert audio_opened is False
    assert step3_limit.is_trial_run is True
    assert step3_limit.is_official_eligible is False
    assert step3_limit.records[0].original_outcome == "extracted"
    assert step3_limit.records[0].original_file.integrity_passed is True
    assert step3_limit.records[0].audio_file.extraction_succeeded is None

    # 6b. Trial bật skip_sha256 -> chỉ trích xuất khi có cờ tường minh và đúng là trial; giữ sha256_checked=False
    cfg_skip = _load_tmp_config(
        tmp_repo, cli_overrides={"runtime": {"skip_sha256": True}}
    )
    step2_skip = load_and_verify_manifest(cfg_skip, repo_root=tmp_repo)
    assert step2_skip.is_trial_run is True
    assert step2_skip.skip_sha256_used is True

    # Thiếu ngữ cảnh trial -> mặc định từ chối file chưa kiểm tra hash
    state_unchecked = step2_skip.records[0].original_file
    assert state_unchecked.sha256_checked is False
    assert (
        should_extract_docx(
            state_unchecked, "original", is_trial_run=False, skip_sha256_used=True
        ).eligible
        is False
    )
    assert (
        should_extract_docx(
            state_unchecked, "original", is_trial_run=False, skip_sha256_used=False
        ).eligible
        is False
    )

    step3_skip = extract_manifest_docx_records(step2_skip, cfg_skip, repo_root=tmp_repo)
    assert audio_opened is False
    assert step3_skip.is_trial_run is True
    assert step3_skip.skip_sha256_used is True
    assert step3_skip.is_official_eligible is False
    rec_skip = step3_skip.records[0]
    assert rec_skip.original_outcome == "extracted"
    assert rec_skip.original_file.sha256_checked is False
    assert rec_skip.original_file.integrity_passed is False
    assert rec_skip.original_file.extraction_succeeded is True
    assert rec_skip.audio_file.extraction_succeeded is None


def test_record_combinations_isolation_flag_order_and_input_immutability(
    tmp_repo: Path,
) -> None:
    """7. Mọi tổ hợp original/edited (tốt/hỏng/thiếu), giữ thứ tự cờ, không mất dòng sau và không mutate đầu vào."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    cfg = _load_tmp_config(tmp_repo, cli_overrides={"quality": {"min_char_length": 15}})

    good_orig = _make_valid_docx_bytes(
        "Nội dung original đạt ngưỡng tối thiểu mười lăm ký tự."
    )
    good_edit = _make_valid_docx_bytes(
        "Nội dung edited đạt ngưỡng tối thiểu mười lăm ký tự."
    )
    corrupt_bytes = b"not-a-zip"

    # Ghi tệp thật trong tmp_repo
    _write_docx_bytes(raw_dir / "original/k1.docx", good_orig)
    _write_docx_bytes(raw_dir / "edited/k1.docx", corrupt_bytes)
    _write_docx_bytes(raw_dir / "original/k2.docx", corrupt_bytes)
    _write_docx_bytes(raw_dir / "edited/k2.docx", good_edit)
    _write_docx_bytes(raw_dir / "original/k3.docx", corrupt_bytes)
    _write_docx_bytes(raw_dir / "edited/k3.docx", corrupt_bytes)
    _write_docx_bytes(raw_dir / "original/k5.docx", good_orig)
    _write_docx_bytes(raw_dir / "edited/k5.docx", good_edit)

    records_in = [
        _make_verified_record(
            "000000000000000000000001",
            line_number=1,
            original_file=_make_ok_state_for_bytes("original/k1.docx", good_orig),
            edited_file=_make_ok_state_for_bytes("edited/k1.docx", corrupt_bytes),
            audio_file=FileVerificationState(collector_status="missing"),
            quality_flags=[QualityFlag.MISSING_AUDIO],
        ),
        _make_verified_record(
            "000000000000000000000002",
            line_number=2,
            original_file=_make_ok_state_for_bytes("original/k2.docx", corrupt_bytes),
            edited_file=_make_ok_state_for_bytes("edited/k2.docx", good_edit),
        ),
        _make_verified_record(
            "000000000000000000000003",
            line_number=3,
            original_file=_make_ok_state_for_bytes("original/k3.docx", corrupt_bytes),
            edited_file=_make_ok_state_for_bytes("edited/k3.docx", corrupt_bytes),
        ),
        _make_verified_record(
            "000000000000000000000004",
            line_number=4,
            quality_flags=[QualityFlag.MISSING_ORIGINAL, QualityFlag.MISSING_EDITED],
        ),
        _make_verified_record(
            "000000000000000000000005",
            line_number=5,
            original_file=_make_ok_state_for_bytes("original/k5.docx", good_orig),
            edited_file=_make_ok_state_for_bytes("edited/k5.docx", good_edit),
        ),
    ]
    before_snapshots = [rec.model_dump() for rec in records_in]

    extracted = [
        extract_record_docx(rec, raw_data_dir=raw_dir, config=cfg) for rec in records_in
    ]

    # Đầu vào không bị mutate
    assert [rec.model_dump() for rec in records_in] == before_snapshots
    assert [r.record_id for r in extracted] == [r.record_id for r in records_in]

    # k1: original tốt, edited hỏng -> giữ MISSING_AUDIO trước rồi mới thêm CORRUPT_EDITED_DOCX
    assert extracted[0].original_outcome == "extracted"
    assert extracted[0].edited_outcome == "corrupt"
    assert extracted[0].original_raw_text is not None
    assert extracted[0].edited_raw_text is None
    assert extracted[0].quality_flags == [
        QualityFlag.MISSING_AUDIO,
        QualityFlag.CORRUPT_EDITED_DOCX,
    ]

    # k2: original hỏng, edited tốt
    assert extracted[1].original_outcome == "corrupt"
    assert extracted[1].edited_outcome == "extracted"
    assert extracted[1].original_raw_text is None
    assert extracted[1].edited_raw_text is not None
    assert extracted[1].quality_flags == [QualityFlag.CORRUPT_ORIGINAL_DOCX]

    # k3: cả hai hỏng
    assert extracted[2].quality_flags == [
        QualityFlag.CORRUPT_ORIGINAL_DOCX,
        QualityFlag.CORRUPT_EDITED_DOCX,
    ]

    # k4: cả hai thiếu
    assert extracted[3].original_outcome == "skipped"
    assert extracted[3].edited_outcome == "skipped"
    assert extracted[3].original_file.extraction_succeeded is None
    assert extracted[3].edited_file.extraction_succeeded is None

    # k5: dòng tốt sau các dòng lỗi vẫn trích xuất nguyên vẹn
    assert extracted[4].original_outcome == "extracted"
    assert extracted[4].edited_outcome == "extracted"
    assert extracted[4].quality_flags == []


def test_step2_to_step3_integration_iterator_errors_determinism_privacy_and_bug_propagation(
    tmp_repo: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """8. Tích hợp Bước 2 -> 3, truyền lỗi iterator, bất biến đĩa, tái lập, bảo mật log và không nuốt lỗi lập trình."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    sentinel_title = "SECRET_TITLE_SENTINEL_991"
    sentinel_key = "aaaabbbbccccddddeeee0001"
    sentinel_body = "SECRET_BODY_SENTINEL_992"
    sentinel_cell = "SECRET_CELL_SENTINEL_993"
    sentinel_note = "SECRET_NOTE_SENTINEL_994"

    # Bản ghi 1: chứa ví dụ bảng tài chính + bản ghi lỗi ở edited
    req_doc = docx.Document()
    req_doc.add_paragraph("Bản tin tài chính")
    req_doc.add_paragraph("Thị trường ghi nhận nhiều biến động.")
    req_tbl = req_doc.add_table(rows=2, cols=2)
    req_tbl.cell(0, 0).text = "Chỉ số"
    req_tbl.cell(0, 1).text = "Thay đổi"
    req_tbl.cell(1, 0).text = "VN-Index"
    req_tbl.cell(1, 1).text = "+1,2%"
    req_doc.add_paragraph("Nhà đầu tư tiếp tục theo dõi thị trường.")
    orig_1 = _save_doc_bytes(req_doc)
    corrupt_edit_1 = b"<not_a_zip_with_secret_" + sentinel_body.encode("utf-8") + b">"

    # Bản ghi 2: edited ngắn hơn ngưỡng, original unavailable
    short_edit_2 = _make_valid_docx_bytes(f"Ngắn {sentinel_body}")
    key2 = "aaaabbbbccccddddeeee0002"

    manifest_path = raw_dir / "manifest.jsonl"
    manifest_text = (
        "\n".join(
            [
                _make_manifest_line(
                    sentinel_key,
                    title=sentinel_title,
                    visible_cells=["1", sentinel_cell],
                    files={
                        "original": _write_raw_asset(
                            raw_dir, f"original/{sentinel_key}.docx", orig_1
                        ),
                        "edited": _write_raw_asset(
                            raw_dir, f"edited/{sentinel_key}.docx", corrupt_edit_1
                        ),
                    },
                ),
                _make_manifest_line(
                    key2,
                    title="Bản tin số 2",
                    files={
                        "original": {
                            "path": None,
                            "bytes": None,
                            "sha256": None,
                            "status": "unavailable",
                            "note": sentinel_note,
                        },
                        "edited": _write_raw_asset(
                            raw_dir, f"edited/{key2}.docx", short_edit_2
                        ),
                    },
                ),
            ]
        )
        + "\n"
    )
    manifest_path.write_bytes(manifest_text.encode("utf-8"))

    cfg = _load_tmp_config(tmp_repo)
    tree_before = _snapshot_tree(raw_dir)

    with caplog.at_level(
        logging.WARNING, logger="vov_data_preprocessing.docx_extractor"
    ):
        step2_run1 = load_and_verify_manifest(cfg, repo_root=tmp_repo)
        step3_run1 = extract_manifest_docx_records(step2_run1, cfg, repo_root=tmp_repo)
        step2_run2 = load_and_verify_manifest(cfg, repo_root=tmp_repo)
        step3_run2 = extract_manifest_docx_records(step2_run2, cfg, repo_root=tmp_repo)

    tree_after = _snapshot_tree(raw_dir)
    assert tree_before == tree_after
    assert step3_run1.model_dump() == step3_run2.model_dump()
    assert step3_run1.is_official_eligible is True
    assert step3_run1.requires_reverification is False

    rec1, rec2 = step3_run1.records
    assert rec1.original_raw_text == (
        "Bản tin tài chính\n"
        "Thị trường ghi nhận nhiều biến động.\n"
        "Chỉ số | Thay đổi\n"
        "VN-Index | +1,2%\n"
        "Nhà đầu tư tiếp tục theo dõi thị trường."
    )
    assert rec1.edited_raw_text is None
    assert rec1.quality_flags == [
        QualityFlag.MISSING_AUDIO,
        QualityFlag.CORRUPT_EDITED_DOCX,
    ]
    assert rec2.original_outcome == "skipped"
    assert rec2.edited_outcome == "too_short"
    assert rec2.quality_flags == [
        QualityFlag.UNAVAILABLE_ORIGINAL,
        QualityFlag.MISSING_AUDIO,
        QualityFlag.TOO_SHORT_EDITED,
    ]

    # Kiểm tra log không rò rỉ dữ liệu nhạy cảm hay đường dẫn
    joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    for sentinel in (
        sentinel_title,
        sentinel_key,
        sentinel_body,
        sentinel_cell,
        sentinel_note,
        str(raw_dir),
    ):
        assert sentinel not in joined_logs

    # Kiểm tra iterator Bước 2 -> Bước 3 truyền lỗi ManifestIntegrityError ở cuối
    manifest_with_bad_tail = (manifest_text + "{invalid json line at end}\n").encode(
        "utf-8"
    )
    manifest_path.write_bytes(manifest_with_bad_tail)
    streamed: list[Any] = []
    with pytest.raises(ManifestIntegrityError):
        streamed.extend(
            iter_extracted_docx_records(
                iter_verified_manifest_records(cfg, repo_root=tmp_repo),
                cfg,
                repo_root=tmp_repo,
            )
        )
    assert len(streamed) == 2

    # ManifestSourceError được truyền thẳng lên khi thiếu manifest
    manifest_path.unlink()
    with pytest.raises(ManifestSourceError):
        list(
            iter_extracted_docx_records(
                iter_verified_manifest_records(cfg, repo_root=tmp_repo),
                cfg,
                repo_root=tmp_repo,
            )
        )

    # DocxExtractionError che giấu dữ liệu nội bộ trong thông báo ngoại lệ
    try:
        extract_docx_text(io.BytesIO(corrupt_edit_1))
        pytest.fail("Expected DocxExtractionError for corrupt payload")
    except DocxExtractionError as exc:
        tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        assert sentinel_body not in str(exc)
        assert sentinel_body not in tb_text

    # Lỗi lập trình mô phỏng phải nổi lên thay vì bị biến thành corrupt_docx
    def _simulated_bug(*args: Any, **kwargs: Any):
        del args, kwargs
        raise RuntimeError("Simulated programming bug inside block traversal")

    monkeypatch.setattr(docx_extractor, "_iter_block_items", _simulated_bug)
    with pytest.raises(RuntimeError, match="Simulated programming bug"):
        extract_docx_text(io.BytesIO(orig_1))


def _make_base_table_docx_bytes() -> bytes:
    doc = docx.Document()
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Ô A"
    tbl.cell(0, 1).text = "Ô B"
    tbl.cell(1, 0).text = "Ô C"
    tbl.cell(1, 1).text = "Ô D"
    return _save_doc_bytes(doc)


def _build_p0_corrupt_xml_variants() -> dict[str, bytes]:
    base_bytes = _make_base_table_docx_bytes()
    with zipfile.ZipFile(io.BytesIO(base_bytes), "r") as zin:
        doc_xml = zin.read("word/document.xml")

    return {
        "gridspan_non_int": _rewrite_docx_zip(
            base_bytes,
            replace_members={
                "word/document.xml": doc_xml.replace(
                    b"<w:tcPr>", b'<w:tcPr><w:gridSpan w:val="abc"/>', 1
                )
            },
        ),
        "gridspan_missing_val": _rewrite_docx_zip(
            base_bytes,
            replace_members={
                "word/document.xml": doc_xml.replace(
                    b"<w:tcPr>", b"<w:tcPr><w:gridSpan/>", 1
                )
            },
        ),
        "vmerge_first_row_empty": _rewrite_docx_zip(
            base_bytes,
            replace_members={
                "word/document.xml": doc_xml.replace(
                    b"<w:tcPr>", b"<w:tcPr><w:vMerge/>", 1
                )
            },
        ),
        "vmerge_first_row_continue": _rewrite_docx_zip(
            base_bytes,
            replace_members={
                "word/document.xml": doc_xml.replace(
                    b"<w:tcPr>", b'<w:tcPr><w:vMerge w:val="continue"/>', 1
                )
            },
        ),
        "vmerge_invalid_val": _rewrite_docx_zip(
            base_bytes,
            replace_members={
                "word/document.xml": doc_xml.replace(
                    b"<w:tcPr>", b'<w:tcPr><w:vMerge w:val="bogus"/>', 1
                )
            },
        ),
        "rels_wrong_root": _rewrite_docx_zip(
            base_bytes,
            replace_members={"_rels/.rels": b"<WrongRoot/>"},
        ),
        "content_types_wrong_root": _rewrite_docx_zip(
            base_bytes,
            replace_members={"[Content_Types].xml": b"<WrongTypes/>"},
        ),
        "rel_missing_target_root": _rewrite_docx_zip(
            base_bytes,
            replace_members={
                "_rels/.rels": (
                    b"<?xml version='1.0' encoding='UTF-8' standalone='yes'?>"
                    b"<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                    b"<Relationship Id='rId1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument'/>"
                    b"</Relationships>"
                )
            },
        ),
        "rel_missing_target_document": _rewrite_docx_zip(
            base_bytes,
            replace_members={
                "word/_rels/document.xml.rels": (
                    b"<?xml version='1.0' encoding='UTF-8' standalone='yes'?>"
                    b"<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                    b"<Relationship Id='rId1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles'/>"
                    b"</Relationships>"
                )
            },
        ),
    }


@pytest.mark.parametrize("kind", ALL_DOCX_KINDS)
@pytest.mark.parametrize(
    "variant_name",
    [
        "gridspan_non_int",
        "gridspan_missing_val",
        "vmerge_first_row_empty",
        "vmerge_first_row_continue",
        "vmerge_invalid_val",
        "rels_wrong_root",
        "content_types_wrong_root",
        "rel_missing_target_root",
        "rel_missing_target_document",
    ],
)
def test_p0_xml_structural_corruption_does_not_crash_pipeline(
    tmp_repo: Path,
    kind: DocxKind,
    variant_name: str,
) -> None:
    """P0 Regression: 6+ lỗi XML bảng/OPC đều thành corrupt_*_docx và không làm dừng record còn lại."""
    variants = _build_p0_corrupt_xml_variants()
    bad_bytes = variants[variant_name]
    sibling_kind: DocxKind = "edited" if kind == "original" else "original"

    # API cấp thấp phải nâng DocxExtractionError có error_code sạch
    with pytest.raises(DocxExtractionError) as exc_info:
        extract_docx_text(io.BytesIO(bad_bytes))
    assert exc_info.value.is_corrupt is True
    assert exc_info.value.error_code == "invalid_docx_structure"

    raw_dir = tmp_repo / "vov_data_collector" / "data"
    good_sibling_bytes = _make_valid_docx_bytes(
        "Nội dung bản tin hợp lệ cùng bản ghi để chứng minh không mất dữ liệu."
    )
    good_next_bytes = _make_valid_docx_bytes(
        "Bản ghi tiếp theo vẫn phải được trích xuất đầy đủ sau khi gặp lỗi trước đó."
    )

    key1 = "p0test000000000000000001"
    key2 = "p0test000000000000000002"
    files_1 = {
        kind: _write_raw_asset(raw_dir, f"{kind}/{key1}.docx", bad_bytes),
        sibling_kind: _write_raw_asset(
            raw_dir, f"{sibling_kind}/{key1}.docx", good_sibling_bytes
        ),
    }
    files_2 = {
        "original": _write_raw_asset(raw_dir, f"original/{key2}.docx", good_next_bytes),
        "edited": _write_raw_asset(raw_dir, f"edited/{key2}.docx", good_next_bytes),
    }
    (raw_dir / "manifest.jsonl").write_text(
        _make_manifest_line(key1, files=files_1)
        + "\n"
        + _make_manifest_line(key2, files=files_2)
        + "\n",
        encoding="utf-8",
    )

    cfg = _load_tmp_config(tmp_repo)
    step2 = load_and_verify_manifest(cfg, repo_root=tmp_repo)
    step3 = extract_manifest_docx_records(step2, cfg, repo_root=tmp_repo)
    assert len(step3.records) == 2

    rec1, rec2 = step3.records
    expected_corrupt_flag = (
        QualityFlag.CORRUPT_ORIGINAL_DOCX
        if kind == "original"
        else QualityFlag.CORRUPT_EDITED_DOCX
    )
    assert getattr(rec1, f"{kind}_outcome") == "corrupt"
    assert getattr(rec1, f"{kind}_raw_text") is None
    assert getattr(rec1, f"{kind}_file").extraction_succeeded is False
    assert getattr(rec1, f"{kind}_file").error_code == "invalid_docx_structure"
    assert expected_corrupt_flag in rec1.quality_flags

    # Tệp còn lại trong cùng bản ghi và bản ghi tiếp theo vẫn thành công
    assert getattr(rec1, f"{sibling_kind}_outcome") == "extracted"
    assert getattr(rec1, f"{sibling_kind}_raw_text") is not None
    assert getattr(rec1, f"{sibling_kind}_file").extraction_succeeded is True
    assert rec2.original_outcome == "extracted"
    assert rec2.edited_outcome == "extracted"


@pytest.mark.parametrize(
    ("mutation_kind", "expected_exists", "expected_sha_checked", "size_delta"),
    [
        ("size_changed", True, False, 17),
        ("same_size_content_changed", True, True, 0),
        ("deleted", False, False, None),
        ("replaced_with_dir", False, False, None),
    ],
)
def test_p1_source_changed_metadata_consistency_and_immutability(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    mutation_kind: str,
    expected_exists: bool,
    expected_sha_checked: bool,
    size_delta: int | None,
) -> None:
    """P1 Regression: Kiểm tra chính xác actual_bytes, manifest_bytes, sha256_checked và bất biến đầu vào."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    parser_calls = 0
    real_open_doc = docx_extractor._open_docx_document

    def _spied_open_doc(stream: Any) -> Any:
        nonlocal parser_calls
        parser_calls += 1
        return real_open_doc(stream)

    monkeypatch.setattr(docx_extractor, "_open_docx_document", _spied_open_doc)

    key = "p1test000000000000000001"
    orig_bytes = _make_valid_docx_bytes(
        "Nội dung bản gốc ban đầu trước khi bị thay đổi sau Bước 2 kiểm định."
    )
    edited_bytes = _make_valid_docx_bytes(
        "Nội dung bản biên tập vẫn giữ nguyên để kiểm tra cô lập giữa hai tệp."
    )
    orig_rel = f"original/{key}.docx"
    edited_rel = f"edited/{key}.docx"

    files = {
        "original": _write_raw_asset(raw_dir, orig_rel, orig_bytes),
        "edited": _write_raw_asset(raw_dir, edited_rel, edited_bytes),
    }
    (raw_dir / "manifest.jsonl").write_text(
        _make_manifest_line(key, files=files) + "\n", encoding="utf-8"
    )

    cfg = _load_tmp_config(tmp_repo)
    step2 = load_and_verify_manifest(cfg, repo_root=tmp_repo)
    step2_before = step2.model_dump()
    assert step2.is_official_eligible is True

    target_path = raw_dir / orig_rel
    if mutation_kind == "size_changed":
        assert size_delta is not None
        target_path.write_bytes(orig_bytes + (b"Z" * size_delta))
        expected_actual_bytes: int | None = len(orig_bytes) + size_delta
    elif mutation_kind == "same_size_content_changed":
        flipped = b"Y" if orig_bytes[-1:] != b"Y" else b"X"
        target_path.write_bytes(orig_bytes[:-1] + flipped)
        expected_actual_bytes = len(orig_bytes)
    elif mutation_kind == "deleted":
        target_path.unlink()
        expected_actual_bytes = None
    elif mutation_kind == "replaced_with_dir":
        target_path.unlink()
        target_path.mkdir()
        expected_actual_bytes = None
    else:
        raise AssertionError(f"Unexpected mutation_kind: {mutation_kind}")

    step3 = extract_manifest_docx_records(step2, cfg, repo_root=tmp_repo)

    # Đầu vào Bước 2 không bị mutate
    assert step2.model_dump() == step2_before
    # Parser chỉ được gọi cho file edited hợp lệ, không gọi cho original đã đổi
    assert parser_calls == 1

    assert step3.requires_reverification is True
    assert step3.is_official_eligible is False
    assert step3.diagnostics.source_modified_count == 1
    assert step3.diagnostics.outcome_counts["original"] == {"source_changed": 1}

    rec = step3.records[0]
    orig_state = rec.original_file
    assert rec.original_outcome == "source_changed"
    assert rec.original_raw_text is None
    assert orig_state.file_exists is expected_exists
    assert orig_state.manifest_bytes == len(orig_bytes)
    assert orig_state.actual_bytes == expected_actual_bytes
    assert orig_state.sha256_checked is expected_sha_checked
    assert orig_state.integrity_passed is False
    assert orig_state.extraction_succeeded is False
    assert orig_state.error_code == "source_modified_after_verification"
    assert QualityFlag.CORRUPT_ORIGINAL_DOCX not in rec.quality_flags

    # Bản edited cùng record không bị ảnh hưởng
    assert rec.edited_outcome == "extracted"
    assert rec.edited_raw_text is not None
    assert rec.edited_file.extraction_succeeded is True


def test_effective_text_forwarding_distinguishes_tables_from_paragraphs(
    tmp_repo: Path,
) -> None:
    """Chuyển tiếp effective_text cho tài liệu có bảng và giữ None cho tài liệu thuần đoạn văn."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    cfg = _load_tmp_config(tmp_repo)

    # 1. Bảng 2x2 toàn ô trống -> original_effective_text == ""
    blank_tbl_doc = docx.Document()
    blank_tbl_doc.add_table(rows=2, cols=2)
    blank_tbl_bytes = _save_doc_bytes(blank_tbl_doc)

    # 2. Tài liệu thuần đoạn văn chứa chữ " | \n | " -> original_effective_text is None
    pure_para_bytes = _make_valid_docx_bytes(" | \n | ")

    # 3. Tài liệu có đoạn văn + bảng có chữ -> original_effective_text không chứa separator nhân tạo
    mixed_doc = docx.Document()
    mixed_doc.add_paragraph("Đoạn mở đầu")
    mixed_tbl = mixed_doc.add_table(rows=1, cols=2)
    mixed_tbl.cell(0, 0).text = "Ô một"
    mixed_tbl.cell(0, 1).text = "Ô hai"
    mixed_bytes = _save_doc_bytes(mixed_doc)

    _write_docx_bytes(raw_dir / "original/blank_tbl.docx", blank_tbl_bytes)
    _write_docx_bytes(raw_dir / "original/pure_para.docx", pure_para_bytes)
    _write_docx_bytes(raw_dir / "original/mixed.docx", mixed_bytes)

    rec_blank = extract_record_docx(
        _make_verified_record(
            "e10000000000000000000001",
            original_file=_make_ok_state_for_bytes(
                "original/blank_tbl.docx", blank_tbl_bytes
            ),
        ),
        raw_data_dir=raw_dir,
        config=cfg,
    )
    assert rec_blank.original_raw_text == " | \n | "
    assert rec_blank.original_effective_text == ""
    assert rec_blank.original_outcome == "empty"

    rec_para = extract_record_docx(
        _make_verified_record(
            "e10000000000000000000002",
            original_file=_make_ok_state_for_bytes(
                "original/pure_para.docx", pure_para_bytes
            ),
        ),
        raw_data_dir=raw_dir,
        config=cfg,
    )
    assert rec_para.original_raw_text == " | \n | "
    assert rec_para.original_effective_text is None
    assert rec_para.original_outcome == "too_short"

    rec_mixed = extract_record_docx(
        _make_verified_record(
            "e10000000000000000000003",
            original_file=_make_ok_state_for_bytes("original/mixed.docx", mixed_bytes),
        ),
        raw_data_dir=raw_dir,
        config=cfg,
    )
    assert rec_mixed.original_raw_text == "Đoạn mở đầu\nÔ một | Ô hai"
    assert rec_mixed.original_effective_text == "Đoạn mở đầu\nÔ một Ô hai"


_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_AFCHUNK_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/aFChunk"
)


def _make_mhtml_bytes(
    html_body: str | bytes,
    *,
    cte: str = "quoted-printable",
    charset: str = "utf-8",
    include_text_plain: str | None = None,
    include_image: bool = False,
    start_cid: str | None = None,
    html_cid: str | None = None,
) -> bytes:
    msg = EmailMessage()
    subtype = "related"
    if start_cid is not None:
        msg.add_header("Content-Type", f'multipart/related; start="{start_cid}"')
    else:
        msg.make_related()
    assert msg.get_content_subtype() == subtype

    if include_image:
        img = EmailMessage()
        img.set_content(b"\x89PNG\r\n\x1a\nFAKEPNG", maintype="image", subtype="png")
        img.add_header("Content-ID", "<img-1@vov.local>")
        msg.attach(img)

    if include_text_plain is not None:
        txt = EmailMessage()
        txt.set_content(include_text_plain, subtype="plain", charset="utf-8")
        msg.attach(txt)

    html_part = EmailMessage()
    if isinstance(html_body, str):
        html_part.set_content(html_body, subtype="html", charset=charset, cte=cte)
    else:
        html_part.set_content(html_body, maintype="text", subtype="html", cte=cte)
        html_part.set_param("charset", charset)
    if html_cid is not None:
        html_part.add_header("Content-ID", html_cid)
    msg.attach(html_part)
    return msg.as_bytes()


def _build_altchunk_docx_bytes(
    *,
    paragraphs_before: list[str] | None = None,
    paragraphs_after: list[str] | None = None,
    chunks: list[dict[str, Any]] | None = None,
) -> bytes:
    """Tạo DOCX tổng hợp có tùy chọn đoạn Word trước/sau và một hoặc nhiều phần tử `w:altChunk`."""
    doc = docx.Document()
    for text in paragraphs_before or []:
        doc.add_paragraph(text)
    before_count = len(doc.paragraphs)
    for text in paragraphs_after or []:
        doc.add_paragraph(text)
    base_bytes = _save_doc_bytes(doc)

    chunk_specs = chunks or []
    with zipfile.ZipFile(io.BytesIO(base_bytes), "r") as zin:
        files = {name: zin.read(name) for name in zin.namelist()}

    doc_root = etree.fromstring(files["word/document.xml"])
    body = doc_root.find(f"{{{_W_NS}}}body")
    assert body is not None

    rels_root = etree.fromstring(files["word/_rels/document.xml.rels"])
    ct_root = etree.fromstring(files["[Content_Types].xml"])

    existing_p = body.findall(f"{{{_W_NS}}}p")
    insert_index = (
        list(body).index(existing_p[before_count])
        if before_count < len(existing_p)
        else next(
            (i for i, el in enumerate(body) if el.tag == f"{{{_W_NS}}}sectPr"),
            len(body),
        )
    )

    for idx, spec in enumerate(chunk_specs, start=1):
        rid = spec.get("rid", f"rIdAlt{idx}")
        part_name = spec.get("part_name", f"word/afchunk_{idx}.mht")
        target = spec.get("target", part_name.removeprefix("word/"))
        rel_type = spec.get("rel_type", _AFCHUNK_TYPE)
        target_mode = spec.get("target_mode")
        content_type = spec.get("content_type", "message/rfc822")
        payload = spec.get("payload", b"")
        add_rel = spec.get("add_rel", True)
        add_zip_part = spec.get("add_zip_part", True)
        add_override = spec.get("add_override", True)

        alt_el = etree.Element(f"{{{_W_NS}}}altChunk", nsmap={"r": _R_NS})
        if spec.get("set_rid", True):
            alt_el.set(f"{{{_R_NS}}}id", rid)
        body.insert(insert_index, alt_el)
        insert_index += 1

        if add_rel:
            rel_el = etree.SubElement(rels_root, f"{{{_REL_NS}}}Relationship")
            rel_el.set("Id", rid)
            rel_el.set("Type", rel_type)
            rel_el.set("Target", target)
            if target_mode is not None:
                rel_el.set("TargetMode", target_mode)

        if add_zip_part:
            files[part_name] = payload

        if add_override and content_type is not None:
            ct_override = etree.SubElement(ct_root, f"{{{_CT_NS}}}Override")
            ct_override.set("PartName", f"/{part_name.lstrip('/')}")
            ct_override.set("ContentType", content_type)

    files["word/document.xml"] = etree.tostring(
        doc_root, xml_declaration=True, encoding="UTF-8"
    )
    files["word/_rels/document.xml.rels"] = etree.tostring(
        rels_root, xml_declaration=True, encoding="UTF-8"
    )
    files["[Content_Types].xml"] = etree.tostring(
        ct_root, xml_declaration=True, encoding="UTF-8"
    )

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, data in files.items():
            zout.writestr(name, data)
    return out.getvalue()


def test_altchunk_mhtml_only_document_extracts_vietnamese_text(
    tmp_repo: Path,
) -> None:
    """Tái hiện lỗi 1: DOCX chỉ có một `w:altChunk` MHTML chứa đoạn tiếng Việt."""
    mhtml = _make_mhtml_bytes("<html><body><p>Tiếng Việt có dấu</p></body></html>")
    docx_bytes = _build_altchunk_docx_bytes(
        chunks=[{"part_name": "word/afchunk.mht", "payload": mhtml}]
    )

    # 1. API trực tiếp extract_docx_text
    assert extract_docx_text(io.BytesIO(docx_bytes)) == "Tiếng Việt có dấu"

    # 2. Nhánh pipeline có kiểm định SHA-256
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    _write_docx_bytes(raw_dir / "original/alt_only.docx", docx_bytes)
    res = extract_verified_docx_file(
        _make_ok_state_for_bytes("original/alt_only.docx", docx_bytes),
        "original",
        raw_data_dir=raw_dir,
        min_char_length=5,
    )
    assert res.outcome == "extracted"
    assert res.file_state.extraction_succeeded is True
    assert res.raw_text == "Tiếng Việt có dấu"


def test_altchunk_mixed_word_and_mhtml_preserves_document_order(
    tmp_repo: Path,
) -> None:
    """Tái hiện lỗi 2: Đoạn trước -> w:altChunk -> Đoạn sau phải giữ đủ 3 đoạn đúng thứ tự."""
    mhtml = _make_mhtml_bytes("<html><body><p>Đoạn giữa tiếng Việt</p></body></html>")
    docx_bytes = _build_altchunk_docx_bytes(
        paragraphs_before=["Đoạn trước"],
        paragraphs_after=["Đoạn sau"],
        chunks=[{"part_name": "word/afchunk.mht", "payload": mhtml}],
    )
    expected = "Đoạn trước\nĐoạn giữa tiếng Việt\nĐoạn sau"

    assert extract_docx_text(io.BytesIO(docx_bytes)) == expected

    raw_dir = tmp_repo / "vov_data_collector" / "data"
    _write_docx_bytes(raw_dir / "edited/alt_mixed.docx", docx_bytes)
    res = extract_verified_docx_file(
        _make_ok_state_for_bytes("edited/alt_mixed.docx", docx_bytes),
        "edited",
        raw_data_dir=raw_dir,
        min_char_length=5,
    )
    assert res.outcome == "extracted"
    assert res.file_state.extraction_succeeded is True
    assert res.raw_text == expected


def _build_nested_altchunk_table_docx_bytes(
    *,
    html_payload: bytes,
    cell_prefix: str = "Tiền tố ô",
) -> bytes:
    """Tạo DOCX có bảng Word chứa `<w:altChunk>` ngay trong ô `<w:tc>` để kiểm tra thứ tự ô."""
    doc = docx.Document()
    tbl = doc.add_table(rows=1, cols=2)
    tbl.cell(0, 0).text = "Ô chữ thường"
    tbl.cell(0, 1).text = cell_prefix
    base_bytes = _save_doc_bytes(doc)
    with zipfile.ZipFile(io.BytesIO(base_bytes), "r") as zin:
        files = {name: zin.read(name) for name in zin.namelist()}

    doc_root = etree.fromstring(files["word/document.xml"])
    tcs = doc_root.findall(f".//{{{_W_NS}}}tc")
    assert len(tcs) >= 2
    target_tc = tcs[1]
    alt_el = etree.Element(f"{{{_W_NS}}}altChunk", nsmap={"r": _R_NS})
    alt_el.set(f"{{{_R_NS}}}id", "rIdCellChunk")
    target_tc.append(alt_el)

    rels_root = etree.fromstring(files["word/_rels/document.xml.rels"])
    rel_el = etree.SubElement(rels_root, f"{{{_REL_NS}}}Relationship")
    rel_el.set("Id", "rIdCellChunk")
    rel_el.set("Type", _AFCHUNK_TYPE)
    rel_el.set("Target", "cell_chunk.html")

    ct_root = etree.fromstring(files["[Content_Types].xml"])
    ct_override = etree.SubElement(ct_root, f"{{{_CT_NS}}}Override")
    ct_override.set("PartName", "/word/cell_chunk.html")
    ct_override.set("ContentType", "text/html")

    files["word/document.xml"] = etree.tostring(
        doc_root, xml_declaration=True, encoding="UTF-8"
    )
    files["word/_rels/document.xml.rels"] = etree.tostring(
        rels_root, xml_declaration=True, encoding="UTF-8"
    )
    files["[Content_Types].xml"] = etree.tostring(
        ct_root, xml_declaration=True, encoding="UTF-8"
    )
    files["word/cell_chunk.html"] = html_payload

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, data in files.items():
            zout.writestr(name, data)
    return out.getvalue()


def test_altchunk_both_sides_multiple_chunks_custom_targets_and_cell_chunk(
    tmp_repo: Path,
) -> None:
    """Bao phủ cả original/edited, nhiều altChunk, đường dẫn tương đối/tuyệt đối nội bộ và ô bảng."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    cfg = _load_tmp_config(tmp_repo, cli_overrides={"quality": {"min_char_length": 5}})

    # Original: 2 altChunk xen kẽ đoạn Word + target tương đối ../chunks/.. và tuyệt đối /embedded/..
    mhtml_1 = _make_mhtml_bytes(
        "<p>Phần nhúng một (bên trên)</p>", cte="quoted-printable"
    )
    html_2 = "<p>Phần nhúng hai ở thư mục khác</p>".encode()
    orig_bytes = _build_altchunk_docx_bytes(
        paragraphs_before=["Mở đầu Word"],
        paragraphs_after=["Kết thúc Word"],
        chunks=[
            {
                "rid": "rIdCustom1",
                "part_name": "chunks/rel_part.mht",
                "target": "../chunks/rel_part.mht",
                "payload": mhtml_1,
            },
            {
                "rid": "rIdCustom2",
                "part_name": "embedded/abs_part.html",
                "target": "/embedded/abs_part.html",
                "content_type": "text/html",
                "payload": html_2,
            },
        ],
    )

    # Edited: altChunk nằm trong ô bảng Word
    edited_bytes = _build_nested_altchunk_table_docx_bytes(
        html_payload="<p>Nội dung HTML trong ô bảng</p>".encode()
    )

    _write_docx_bytes(raw_dir / "original/multi_alt.docx", orig_bytes)
    _write_docx_bytes(raw_dir / "edited/cell_alt.docx", edited_bytes)
    rec = extract_record_docx(
        _make_verified_record(
            "a10000000000000000000001",
            original_file=_make_ok_state_for_bytes(
                "original/multi_alt.docx", orig_bytes
            ),
            edited_file=_make_ok_state_for_bytes("edited/cell_alt.docx", edited_bytes),
        ),
        raw_data_dir=raw_dir,
        config=cfg,
    )
    assert rec.original_outcome == "extracted"
    assert rec.original_raw_text == (
        "Mở đầu Word\nPhần nhúng một (bên trên)\n"
        "Phần nhúng hai ở thư mục khác\nKết thúc Word"
    )
    assert rec.edited_outcome == "extracted"
    assert rec.edited_raw_text == "Ô chữ thường | Tiền tố ô\nNội dung HTML trong ô bảng"
    assert (
        rec.edited_effective_text
        == "Ô chữ thường Tiền tố ô\nNội dung HTML trong ô bảng"
    )


def test_altchunk_html_fidelity_inline_entities_nfd_tables_and_invisible_tags(
    tmp_repo: Path,
) -> None:
    """Bảo toàn NFD, thẻ inline/tail, thực thể, loại head/script/style/comment và tách bảng HTML."""
    nfd_phrase = unicodedata.normalize("NFD", "Đoạn tiếng Việt NFD với lỗi cô vít")
    html_doc = (
        "<!DOCTYPE html><html>"
        "<head><title>TIÊU ĐỀ HEAD KHÔNG ĐƯỢC LỌT</title>"
        "<style>body { color: red; }</style></head>"
        "<body>"
        "<script>var hidden_secret = 'NO_LEAK_SCRIPT';</script>"
        "<!-- comment ẩn không lọt -->"
        f"<p>Mở đầu | thật: <span>{nfd_phrase}</span> <b>đậm</b>và<i>liền</i>.<br/>"
        "Dòng&nbsp;thứ &amp; hai &#35;1.</p>"
        "<ul><li>Mục một</li><li>Mục hai</li></ul>"
        "<div hidden>Khối hidden không lọt</div>"
        '<div style="display: none">Khối display none không lọt</div>'
        "<table><tr><th>Cột 1</th><th>Cột 2</th></tr>"
        "<tr><td>Giá trị A</td><td>Giá trị B</td></tr></table>"
        "</body></html>"
    )
    mhtml = _make_mhtml_bytes(
        html_doc,
        cte="base64",
        include_text_plain="TEXT PLAIN KHÔNG ĐƯỢC CHÈN VÀO",
        include_image=True,
        start_cid="<main-html@vov.local>",
        html_cid="<main-html@vov.local>",
    )
    docx_bytes = _build_altchunk_docx_bytes(
        chunks=[{"part_name": "word/rich_content.mht", "payload": mhtml}]
    )

    raw_dir = tmp_repo / "vov_data_collector" / "data"
    _write_docx_bytes(raw_dir / "original/rich.docx", docx_bytes)
    res = extract_verified_docx_file(
        _make_ok_state_for_bytes("original/rich.docx", docx_bytes),
        "original",
        raw_data_dir=raw_dir,
        table_cell_separator=" :: ",
        min_char_length=10,
    )
    assert res.outcome == "extracted"
    assert res.raw_text == (
        f"Mở đầu | thật: {nfd_phrase} đậmvàliền.\n"
        "Dòng\xa0thứ & hai #1.\n"
        "Mục một\nMục hai\n"
        "Cột 1 :: Cột 2\n"
        "Giá trị A :: Giá trị B"
    )
    assert res.effective_text == (
        f"Mở đầu | thật: {nfd_phrase} đậmvàliền.\n"
        "Dòng\xa0thứ & hai #1.\n"
        "Mục một\nMục hai\n"
        "Cột 1 Cột 2\n"
        "Giá trị A Giá trị B"
    )
    for forbidden in (
        "TIÊU ĐỀ HEAD",
        "color: red",
        "NO_LEAK_SCRIPT",
        "comment ẩn",
        "TEXT PLAIN",
        "FAKEPNG",
        "Khối hidden",
        "display none",
    ):
        assert forbidden not in res.raw_text


def test_altchunk_fragment_windows1258_and_empty_html_variants(
    tmp_repo: Path,
) -> None:
    """Hỗ trợ HTML fragment không có wrapper, charset khai báo trong `<meta>` và phân loại rỗng thực."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    frag_bytes = '<meta charset="windows-1258"><p>Ban tin ngan</p>'.encode(
        "windows-1258"
    )
    frag_docx = _build_altchunk_docx_bytes(
        chunks=[
            {
                "part_name": "word/frag.html",
                "content_type": "text/html",
                "payload": frag_bytes,
            }
        ]
    )
    assert extract_docx_text(io.BytesIO(frag_docx)) == "Ban tin ngan"

    empty_mhtml = _make_mhtml_bytes(
        "<html><head><title>Chỉ có head</title></head><body><!-- trống -->   </body></html>"
    )
    empty_docx = _build_altchunk_docx_bytes(
        chunks=[{"part_name": "word/empty.mht", "payload": empty_mhtml}]
    )
    _write_docx_bytes(raw_dir / "original/empty_html.docx", empty_docx)
    res_empty = extract_verified_docx_file(
        _make_ok_state_for_bytes("original/empty_html.docx", empty_docx),
        "original",
        raw_data_dir=raw_dir,
    )
    assert res_empty.outcome == "empty"
    assert res_empty.raw_text == ""
    assert res_empty.effective_text is None
    assert res_empty.added_flags == [QualityFlag.EMPTY_ORIGINAL]

    empty_tbl_docx = _build_altchunk_docx_bytes(
        chunks=[
            {
                "part_name": "word/empty_tbl.html",
                "content_type": "text/html",
                "payload": b"<table><tr><td></td><td>   </td></tr></table>",
            }
        ]
    )
    _write_docx_bytes(raw_dir / "edited/empty_tbl.docx", empty_tbl_docx)
    res_empty_tbl = extract_verified_docx_file(
        _make_ok_state_for_bytes("edited/empty_tbl.docx", empty_tbl_docx),
        "edited",
        raw_data_dir=raw_dir,
    )
    assert res_empty_tbl.outcome == "empty"
    assert res_empty_tbl.effective_text == ""
    assert res_empty_tbl.added_flags == [QualityFlag.EMPTY_EDITED]


@pytest.mark.parametrize(
    ("case_name", "expected_error_code"),
    [
        ("missing_rid_attr", "invalid_docx_structure"),
        ("missing_rel_entry", "missing_docx_part"),
        ("duplicate_rel_id", "invalid_docx_structure"),
        ("wrong_rel_type", "invalid_docx_structure"),
        ("external_target_mode", "invalid_docx_structure"),
        ("traversal_target", "invalid_docx_structure"),
        ("uri_scheme_target", "invalid_docx_structure"),
        ("missing_zip_member", "missing_docx_part"),
        ("unsupported_rtf_content_type", "invalid_docx_content_type"),
        ("unsupported_image_content_type", "invalid_docx_content_type"),
        ("mime_missing_end_boundary", "invalid_docx_structure"),
        ("invalid_base64_payload", "encoding_error"),
        ("invalid_quoted_printable_payload", "encoding_error"),
        ("invalid_utf8_bytes", "encoding_error"),
        ("unknown_charset", "encoding_error"),
    ],
)
def test_altchunk_rejects_corrupt_or_unsafe_opc_mime_and_encoding_variants(
    tmp_repo: Path,
    case_name: str,
    expected_error_code: str,
) -> None:
    """Từ chối rõ ràng các lỗi OPC/quan hệ/MIME/encoding, không trả rỗng sai và giữ phía edited."""
    valid_mhtml = _make_mhtml_bytes(
        "<html><body><p>Bản edited hợp lệ.</p></body></html>"
    )
    edited_bytes = _build_altchunk_docx_bytes(
        chunks=[{"part_name": "word/ok_edited.mht", "payload": valid_mhtml}]
    )

    if case_name == "missing_rid_attr":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "set_rid": False,
                    "add_rel": False,
                    "add_zip_part": False,
                    "add_override": False,
                }
            ]
        )
    elif case_name == "missing_rel_entry":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[{"add_rel": False, "add_zip_part": False, "add_override": False}]
        )
    elif case_name == "duplicate_rel_id":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {"rid": "rIdDup", "part_name": "word/a1.mht", "payload": valid_mhtml},
                {"rid": "rIdDup", "part_name": "word/a2.mht", "payload": valid_mhtml},
            ]
        )
    elif case_name == "wrong_rel_type":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "rel_type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
                    "payload": valid_mhtml,
                }
            ]
        )
    elif case_name == "external_target_mode":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "target": "afchunk.mht",
                    "target_mode": "External",
                    "payload": valid_mhtml,
                }
            ]
        )
    elif case_name == "traversal_target":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "target": "../../secret.mht",
                    "add_zip_part": False,
                    "add_override": False,
                }
            ]
        )
    elif case_name == "uri_scheme_target":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "target": "https://example.invalid/chunk.html",
                    "add_zip_part": False,
                    "add_override": False,
                }
            ]
        )
    elif case_name == "missing_zip_member":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[{"part_name": "word/missing.mht", "add_zip_part": False}]
        )
    elif case_name == "unsupported_rtf_content_type":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "part_name": "word/chunk.rtf",
                    "content_type": "application/rtf",
                    "payload": rb"{\rtf1 Hello}",
                }
            ]
        )
    elif case_name == "unsupported_image_content_type":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "part_name": "word/chunk.png",
                    "content_type": "image/png",
                    "payload": b"\x89PNG\r\n\x1a\n",
                }
            ]
        )
    elif case_name == "mime_missing_end_boundary":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "payload": (
                        b'Content-Type: multipart/related; boundary="b1"\r\n\r\n'
                        b"--b1\r\nContent-Type: text/html; charset=utf-8\r\n\r\n<p>Hi</p>\r\n"
                    )
                }
            ]
        )
    elif case_name == "invalid_base64_payload":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "payload": (
                        b"Content-Type: text/html; charset=utf-8\r\n"
                        b"Content-Transfer-Encoding: base64\r\n\r\nNOT!VALID!BASE64!\r\n"
                    )
                }
            ]
        )
    elif case_name == "invalid_quoted_printable_payload":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "payload": (
                        b"Content-Type: text/html; charset=utf-8\r\n"
                        b"Content-Transfer-Encoding: quoted-printable\r\n\r\n<p>Bad=ZZ</p>\r\n"
                    )
                }
            ]
        )
    elif case_name == "invalid_utf8_bytes":
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "part_name": "word/bad_utf8.html",
                    "content_type": "text/html",
                    "payload": b"<p>\xff\xfe</p>",
                }
            ]
        )
    else:
        assert case_name == "unknown_charset"
        bad_bytes = _build_altchunk_docx_bytes(
            chunks=[
                {
                    "part_name": "word/bad_cs.html",
                    "content_type": "text/html; charset=x-unknown-charset-999",
                    "payload": b"<p>Test</p>",
                }
            ]
        )

    with pytest.raises(DocxExtractionError) as direct_exc:
        extract_docx_text(io.BytesIO(bad_bytes))
    assert direct_exc.value.error_code == expected_error_code

    raw_dir = tmp_repo / "vov_data_collector" / "data"
    cfg = _load_tmp_config(tmp_repo, cli_overrides={"quality": {"min_char_length": 5}})
    _write_docx_bytes(raw_dir / f"original/{case_name}.docx", bad_bytes)
    _write_docx_bytes(raw_dir / f"edited/{case_name}_ok.docx", edited_bytes)
    rec = extract_record_docx(
        _make_verified_record(
            "b10000000000000000000001",
            original_file=_make_ok_state_for_bytes(
                f"original/{case_name}.docx", bad_bytes
            ),
            edited_file=_make_ok_state_for_bytes(
                f"edited/{case_name}_ok.docx", edited_bytes
            ),
        ),
        raw_data_dir=raw_dir,
        config=cfg,
    )
    assert rec.original_outcome == "corrupt"
    assert rec.original_raw_text is None
    assert rec.original_file.extraction_succeeded is False
    assert rec.original_file.error_code == expected_error_code
    assert QualityFlag.CORRUPT_ORIGINAL_DOCX in rec.quality_flags
    assert QualityFlag.EMPTY_ORIGINAL not in rec.quality_flags
    assert rec.edited_outcome == "extracted"
    assert rec.edited_raw_text == "Bản edited hợp lệ."


def test_altchunk_enforces_embedded_part_size_limit(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Từ chối phần nhúng altChunk vượt giới hạn kích thước giải nén."""
    monkeypatch.setattr(docx_extractor, "_MAX_ALTCHUNK_PART_BYTES", 128)
    big_mhtml = _make_mhtml_bytes(
        "<p>" + ("Nội dung dài vượt quá giới hạn giải nén. " * 20) + "</p>"
    )
    docx_bytes = _build_altchunk_docx_bytes(
        chunks=[{"part_name": "word/big.mht", "payload": big_mhtml}]
    )

    raw_dir = tmp_repo / "vov_data_collector" / "data"
    _write_docx_bytes(raw_dir / "original/big_alt.docx", docx_bytes)
    res = extract_verified_docx_file(
        _make_ok_state_for_bytes("original/big_alt.docx", docx_bytes),
        "original",
        raw_data_dir=raw_dir,
    )
    assert res.outcome == "corrupt"
    assert res.error_code == "file_too_large"
    assert QualityFlag.CORRUPT_ORIGINAL_DOCX in res.added_flags


def test_altchunk_quoted_printable_allows_valid_raw_utf8_and_rejects_bad_bytes() -> (
    None
):
    """Hỗ trợ ký tự UTF-8 hợp lệ xen `=3D`/soft-break trong quoted-printable, nhưng chặn byte hỏng."""
    mixed_qp_mhtml = (
        'Content-Type: multipart/related; boundary="b_qp"\r\n\r\n'
        "--b_qp\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        "Content-Transfer-Encoding: quoted-printable\r\n\r\n"
        '<p class=3D"lead">Bản tin =\r\n'
        "Tiếng Việt có dấu (=3D1)</p>\r\n"
        "--b_qp--\r\n"
    ).encode()
    ok_docx = _build_altchunk_docx_bytes(
        chunks=[{"part_name": "word/afchunk.mht", "payload": mixed_qp_mhtml}]
    )
    assert extract_docx_text(io.BytesIO(ok_docx)) == "Bản tin Tiếng Việt có dấu (=1)"

    corrupt_qp_mhtml = (
        b'Content-Type: multipart/related; boundary="b_qp"\r\n\r\n'
        b"--b_qp\r\n"
        b"Content-Type: text/html; charset=utf-8\r\n"
        b"Content-Transfer-Encoding: quoted-printable\r\n\r\n"
        b"<p>Byte loi \xff\xfe</p>\r\n"
        b"--b_qp--\r\n"
    )
    bad_docx = _build_altchunk_docx_bytes(
        chunks=[{"part_name": "word/afchunk.mht", "payload": corrupt_qp_mhtml}]
    )
    with pytest.raises(DocxExtractionError) as exc_info:
        extract_docx_text(io.BytesIO(bad_docx))
    assert exc_info.value.error_code == "encoding_error"
