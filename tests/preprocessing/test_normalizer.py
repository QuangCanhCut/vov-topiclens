"""Kiểm thử đơn vị và tích hợp cho `vov_data_preprocessing.normalizer` (Giai đoạn 02 — Bước 4).

Toàn bộ kiểm thử chạy trên chuỗi và tệp DOCX tổng hợp tạo bởi `python-docx` trong `tmp_path`,
tuyệt đối không truy cập dữ liệu thật tại `vov_data_collector/data/` hay tệp local thật.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import traceback
import unicodedata
from pathlib import Path
from typing import Any

import docx
import pytest
from pydantic import ValidationError

from vov_data_preprocessing import normalizer
from vov_data_preprocessing.config import PreprocessingConfig, load_config
from vov_data_preprocessing.docx_extractor import (
    ExtractedDocxRecord,
    extract_manifest_docx_records,
    iter_extracted_docx_records,
)
from vov_data_preprocessing.io_manifest import (
    ManifestIntegrityError,
    iter_verified_manifest_records,
    load_and_verify_manifest,
)
from vov_data_preprocessing.normalizer import (
    InterimRunContext,
    NormalizationContractError,
    build_interim_records,
    iter_normalized_records,
    normalize_basic_text,
    normalize_display_text,
    normalize_extraction_result,
    normalize_for_exact_dedup,
    normalize_for_exact_match,
    normalize_for_near_dedup,
    normalize_for_near_match,
    normalize_record,
    normalize_title,
    to_interim_record,
)
from vov_data_preprocessing.schemas import (
    FileVerificationState,
    QualityFlag,
    make_record_id,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _save_doc_bytes(doc: docx.document.Document) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_valid_docx_bytes(text: str) -> bytes:
    doc = docx.Document()
    for line in text.split("\n"):
        doc.add_paragraph(line)
    return _save_doc_bytes(doc)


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


def _make_extracted_record(
    local_key: str = "0123456789abcdef01234567",
    *,
    line_number: int = 1,
    title_raw: str = "  Bản tin\r\n  Hà Nội  ",
    original_raw_text: str | None = None,
    original_effective_text: str | None = None,
    original_succeeded: bool | None = None,
    original_outcome: str | None = None,
    edited_raw_text: str | None = None,
    edited_effective_text: str | None = None,
    edited_succeeded: bool | None = None,
    edited_outcome: str | None = None,
    audio_succeeded: bool | None = None,
    quality_flags: list[QualityFlag] | None = None,
) -> ExtractedDocxRecord:
    def _build_side(
        kind: str, raw: str | None, succeeded: bool | None, outcome: str | None
    ) -> tuple[FileVerificationState, str]:
        if succeeded is True:
            state = FileVerificationState(
                collector_status="ok",
                relative_path=f"{kind}/{local_key}.docx",
                manifest_bytes=128,
                manifest_sha256="a" * 64,
                file_exists=True,
                actual_bytes=128,
                sha256_checked=True,
                integrity_passed=True,
                extraction_succeeded=True,
                error_code=None,
            )
            return state, outcome or "extracted"
        if succeeded is False:
            state = FileVerificationState(
                collector_status="ok",
                relative_path=f"{kind}/{local_key}.docx",
                manifest_bytes=128,
                manifest_sha256="a" * 64,
                file_exists=True,
                actual_bytes=128,
                sha256_checked=True,
                integrity_passed=True,
                extraction_succeeded=False,
                error_code="corrupt_zip",
            )
            return state, outcome or "corrupt"
        state = FileVerificationState(
            collector_status="missing",
            extraction_succeeded=None,
        )
        return state, outcome or "skipped"

    orig_state, eff_orig_outcome = _build_side(
        "original", original_raw_text, original_succeeded, original_outcome
    )
    edit_state, eff_edit_outcome = _build_side(
        "edited", edited_raw_text, edited_succeeded, edited_outcome
    )
    audio_state = FileVerificationState(
        collector_status="missing",
        extraction_succeeded=audio_succeeded,
    )
    return ExtractedDocxRecord(
        line_number=line_number,
        local_key=local_key,
        record_id=make_record_id(local_key),
        title_raw=title_raw,
        existing_category="Thời sự",
        existing_category_reason="extracted",
        original_file=orig_state,
        edited_file=edit_state,
        audio_file=audio_state,
        original_raw_text=original_raw_text,
        edited_raw_text=edited_raw_text,
        original_effective_text=original_effective_text,
        edited_effective_text=edited_effective_text,
        original_outcome=eff_orig_outcome,  # type: ignore[arg-type]
        edited_outcome=eff_edit_outcome,  # type: ignore[arg-type]
        original_skip_reason="missing_in_manifest"
        if eff_orig_outcome == "skipped"
        else None,
        edited_skip_reason="missing_in_manifest"
        if eff_edit_outcome == "skipped"
        else None,
        quality_flags=quality_flags or [],
    )


@pytest.mark.parametrize(
    ("raw_input", "expected"),
    [
        (None, None),
        ("", ""),
        ("\u200b\x00\ufeff", ""),
        (
            "  VOV\tHa\u0300\u00a0No\u0323\u0302i  \r\n\r\n\r\n  12,5%  ",
            "VOV Hà Nội\n\n12,5%",
        ),
        ("Vie\u0323\u0302t\u200bNam", "Việt Nam"),
        ("a\ufeff\u0301", "á"),
        ("A\r\nB\u2028C", "A\nB\nC"),
        (
            "ngân hàng nhà nức công bố lải xuất xuất",
            "ngân hàng nhà nức công bố lải xuất xuất",
        ),
        ("VN-Index: +1,2%", "VN-Index: +1,2%"),
        ("Nữ 👩‍💻  —  12/8/2027", "Nữ 👩‍💻 — 12/8/2027"),
    ],
)
def test_basic_acceptance_examples_and_idempotency(
    raw_input: str | None,
    expected: str | None,
) -> None:
    """1a. Toàn bộ ví dụ nghiệm thu Bước 4, tính NFC và lũy đẳng f(f(x)) == f(x)."""
    actual = normalize_basic_text(raw_input)
    assert actual == expected
    assert normalize_display_text(raw_input) == expected
    assert normalize_basic_text(actual) == actual
    if actual is not None:
        assert unicodedata.is_normalized("NFC", actual)

    assert normalize_title("  VOV\r\n  Hà Nội  ") == "VOV Hà Nội"
    assert normalize_title(normalize_title("  VOV\r\n  Hà Nội  ")) == "VOV Hà Nội"


@pytest.mark.parametrize(
    "sample",
    [
        "Tiếng Việt",
        "Hà Nội",
        "Đắk Lắk",
        "Cộng hòa xã hội chủ nghĩa Việt Nam",
        "Hòa Bình —  12,5%\u00a0VND\r\n\r\n  Thủy\u200b lợi (ASR: lải xuất xuất)  ",
    ],
)
def test_nfc_nfd_vietnamese_pairs_and_all_function_idempotency(sample: str) -> None:
    """1b. Cặp NFC/NFD tiếng Việt cho kết quả giống hệt nhau, chuẩn NFC và lũy đẳng."""
    nfc_in = unicodedata.normalize("NFC", sample)
    nfd_in = unicodedata.normalize("NFD", sample)

    basic_nfc = normalize_basic_text(nfc_in)
    basic_nfd = normalize_basic_text(nfd_in)
    assert basic_nfc == basic_nfd
    assert basic_nfc is not None
    assert unicodedata.is_normalized("NFC", basic_nfc)
    assert normalize_basic_text(basic_nfc) == basic_nfc

    exact_nfc = normalize_for_exact_match(nfc_in)
    exact_nfd = normalize_for_exact_match(nfd_in)
    assert exact_nfc == exact_nfd
    assert exact_nfc is not None
    assert unicodedata.is_normalized("NFC", exact_nfc)
    assert normalize_for_exact_match(exact_nfc) == exact_nfc

    for strip_punct in (True, False):
        near_nfc = normalize_for_near_match(nfc_in, strip_punctuation=strip_punct)
        near_nfd = normalize_for_near_match(nfd_in, strip_punctuation=strip_punct)
        assert near_nfc == near_nfd
        assert near_nfc is not None
        assert unicodedata.is_normalized("NFC", near_nfc)
        assert (
            normalize_for_near_match(near_nfc, strip_punctuation=strip_punct)
            == near_nfc
        )


def test_type_validation_rejects_non_string_without_str_coercion() -> None:
    """1c. Đầu vào sai kiểu báo TypeError rõ ràng, không ép kiểu str()."""
    for bad in (123, b"bytes", ["list"], {"k": "v"}):
        with pytest.raises(TypeError):
            normalize_basic_text(bad)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            normalize_for_exact_match(bad)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            normalize_for_near_match(bad)  # type: ignore[arg-type]

    with pytest.raises(TypeError):
        normalize_title(None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        normalize_for_near_match("VOV", strip_punctuation="yes")  # type: ignore[arg-type]


def test_line_breaks_invisible_controls_and_preserved_content() -> None:
    """2. Kiểm tra riêng từng loại xuống dòng, khoảng trắng Unicode, ký tự ẩn và nội dung bảo toàn."""
    # Xuống dòng: CRLF, CR đơn, LF, NEL, U+2028, U+2029; bỏ dòng trắng đầu/cuối, giữ tối đa 1 dòng trắng
    breaks_raw = "\r\n\nA\r\nB\rC\nD\u0085E\u2028F\u2029G\n\n\n\nH\r\n\r\n"
    assert normalize_basic_text(breaks_raw) == "A\nB\nC\nD\nE\nF\nG\n\nH"

    # Ký tự ẩn, BOM, soft hyphen, NBSP, narrow NBSP, Zs, NUL, C0/C1 (\x80 là C1 khác NEL)
    hidden_raw = (
        "\ufeffĐoạn\u00adthứ\tnhất\u00a0với\u202fnarrow\u3000space"
        "\u200bNUL\x00C0\x07C1\x80tiếp"
    )
    assert (
        normalize_basic_text(hidden_raw)
        == "Đoạnthứ nhất với narrow space NUL C0 C1 tiếp"
    )

    # Bảo toàn ZWJ, ZWNJ, variation selector, emoji, tiền tệ, URL, email, số liệu, ngày giờ, lỗi ASR và '|' thật
    preserved = (
        "Bản tin https://vov.vn/tin?id=1&p=2 | email: btv@vov.vn\n"
        "Giá vàng 82,5 triệu ₫ ($3,200 / €2,950) lúc 14:30 ngày 12/08/2027...\n"
        "Phát thanh viên nói: 'lải xuất xuất' — \u200c\u200d👩‍💻❤️!!!"
    )
    assert normalize_basic_text(preserved) == preserved


def test_record_combinations_table_trap_audio_isolation_and_contract_errors() -> None:
    """3. Độc lập original/edited, bẫy bảng DOCX, giữ raw, bảo toàn audio và lỗi hợp đồng."""
    cfg = PreprocessingConfig()

    # 3a. Bảng 2x2 toàn ô trống vs đoạn văn chứa đúng chữ " | \n | " (giống raw nhưng khác nghĩa)
    rec_blank_table = _make_extracted_record(
        "000000000000000000000001",
        original_raw_text=" | \n | ",
        original_effective_text="",
        original_succeeded=True,
        original_outcome="empty",
        edited_raw_text="Văn bản edited chứa\u200b\x00\ufeffchỉ vài chữ ngắn.",
        edited_effective_text=None,
        edited_succeeded=True,
        edited_outcome="too_short",
        quality_flags=[
            QualityFlag.MISSING_AUDIO,
            QualityFlag.EMPTY_ORIGINAL,
            QualityFlag.TOO_SHORT_EDITED,
        ],
    )
    norm_blank = normalize_record(rec_blank_table, cfg)
    assert norm_blank.original_raw_text == " | \n | "
    assert norm_blank.original_basic_text == ""
    assert norm_blank.original_effective_basic_text == ""
    assert norm_blank.edited_basic_text == "Văn bản edited chứa chỉ vài chữ ngắn."
    assert norm_blank.quality_flags == [
        QualityFlag.MISSING_AUDIO,
        QualityFlag.EMPTY_ORIGINAL,
        QualityFlag.TOO_SHORT_EDITED,
    ]
    assert norm_blank.audio_file.extraction_succeeded is None

    # Đoạn văn thuần có nội dung thật là " | \n | " -> KHÔNG bị xóa thành ""
    rec_para_pipe = _make_extracted_record(
        "000000000000000000000002",
        original_raw_text=" | \n | ",
        original_effective_text=None,
        original_succeeded=True,
        original_outcome="too_short",
        quality_flags=[QualityFlag.TOO_SHORT_ORIGINAL],
    )
    norm_para = normalize_record(rec_para_pipe, cfg)
    assert norm_para.original_raw_text == " | \n | "
    assert norm_para.original_basic_text == "|\n|"
    assert norm_para.quality_flags == [QualityFlag.TOO_SHORT_ORIGINAL]

    # 3b. Dữ liệu cũ không có effective_text và Bước 3 đã gắn outcome='empty' -> không phục hồi từ '|'
    rec_legacy_empty = _make_extracted_record(
        "000000000000000000000003",
        original_raw_text=" | \n | ",
        original_effective_text=None,
        original_succeeded=True,
        original_outcome="empty",
        quality_flags=[QualityFlag.EMPTY_ORIGINAL],
    )
    norm_legacy = normalize_record(rec_legacy_empty, cfg)
    assert norm_legacy.original_basic_text == ""
    assert QualityFlag.EMPTY_ORIGINAL in norm_legacy.quality_flags

    # 3c. Văn bản Bước 3 tưởng ngắn nhưng chỉ toàn ký tự ẩn -> Bước 4 tính lại thành EMPTY_* và bỏ TOO_SHORT_*
    rec_invisible_only = _make_extracted_record(
        "000000000000000000000004",
        original_raw_text="\u200b\x00\ufeff  \t ",
        original_effective_text=None,
        original_succeeded=True,
        original_outcome="too_short",
        edited_succeeded=False,
        edited_outcome="corrupt",
        quality_flags=[
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.CORRUPT_EDITED_DOCX,
        ],
    )
    norm_inv = normalize_record(rec_invisible_only, cfg)
    assert norm_inv.original_basic_text == ""
    assert norm_inv.original_outcome == "too_short"
    assert norm_inv.edited_basic_text is None
    assert norm_inv.quality_flags == [
        QualityFlag.CORRUPT_EDITED_DOCX,
        QualityFlag.EMPTY_ORIGINAL,
    ]

    # 3d. Bảng có chữ xen giữa đoạn + separator tùy chỉnh dài -> basic giữ bảng, cờ đo theo effective_text
    rec_table_text = _make_extracted_record(
        "000000000000000000000005",
        original_raw_text="Đoạn\nA |||||||| B",
        original_effective_text="Đoạn\nA B",
        original_succeeded=True,
        original_outcome="too_short",
        quality_flags=[QualityFlag.TOO_SHORT_ORIGINAL],
    )
    cfg_len10 = PreprocessingConfig.model_validate({"quality": {"min_char_length": 10}})
    norm_tbl_txt = normalize_record(rec_table_text, cfg_len10)
    assert norm_tbl_txt.original_basic_text == "Đoạn\nA |||||||| B"
    assert norm_tbl_txt.original_effective_basic_text == "Đoạn\nA B"
    assert norm_tbl_txt.quality_flags == [QualityFlag.TOO_SHORT_ORIGINAL]

    # 3e. Vi phạm hợp đồng dữ liệu -> NormalizationContractError sạch, không lộ sentinel
    sentinel = "SECRET_TITLE_DO_NOT_LEAK_777"
    bad_contract = _make_extracted_record(
        "000000000000000000000006",
        line_number=42,
        title_raw=sentinel,
        original_raw_text=None,
        original_succeeded=True,
        original_outcome="extracted",
    )
    with pytest.raises(NormalizationContractError, match="Line 42"):
        normalize_record(bad_contract, cfg)


def test_min_char_length_boundaries_nfd_shortening_and_rerun_from_raw() -> None:
    """4. Ranh giới N-1/N/N+1 theo ký tự NFC, rút ngắn NFD->NFC và chạy lại từ raw."""
    threshold = 10
    cfg = PreprocessingConfig.model_validate(
        {"quality": {"min_char_length": threshold}}
    )

    # N-1=9, N=10, N+1=11 sau NFC (dù chuỗi NFD dài hơn 10 code point)
    nfd_nine = unicodedata.normalize(
        "NFD", "àáạảãâấầậ"
    )  # 9 ký tự NFC, 18 code point NFD
    assert len(nfd_nine) > threshold
    assert len(unicodedata.normalize("NFC", nfd_nine)) == threshold - 1

    nfc_ten = "àáạảãâấầậẩ"  # đúng 10 ký tự NFC (nhiều hơn 10 byte UTF-8)
    assert len(nfc_ten) == threshold

    nfc_eleven = "àáạảãâấầậẩẫ"
    assert len(nfc_eleven) == threshold + 1

    rec_short = _make_extracted_record(
        "000000000000000000000010",
        original_raw_text=f"  {nfd_nine}  ",
        original_succeeded=True,
        original_outcome="extracted",  # giả sử Bước 3 chưa gắn cờ
        edited_raw_text=f"  {nfc_ten}  ",
        edited_succeeded=True,
        edited_outcome="extracted",
        quality_flags=[QualityFlag.MISSING_AUDIO, QualityFlag.TOO_SHORT_EDITED],
    )
    norm_10 = normalize_record(rec_short, cfg)
    assert norm_10.quality_flags == [
        QualityFlag.MISSING_AUDIO,
        QualityFlag.TOO_SHORT_ORIGINAL,
    ]

    # Chạy lại cùng bản ghi Bước 3 với ngưỡng nhỏ hơn (N=9) và ngưỡng lớn hơn (N=12) từ raw
    cfg_9 = PreprocessingConfig.model_validate({"quality": {"min_char_length": 9}})
    norm_9 = normalize_record(rec_short, cfg_9)
    assert norm_9.quality_flags == [QualityFlag.MISSING_AUDIO]

    rec_eleven = _make_extracted_record(
        "000000000000000000000011",
        original_raw_text=nfc_eleven,
        original_succeeded=True,
        original_outcome="extracted",
    )
    assert normalize_record(rec_eleven, cfg).quality_flags == []


def test_exact_and_near_matching_helpers_and_config_isolation() -> None:
    """5. Exact giữ dấu câu, Near bật/tắt không ảnh hưởng basic/title/exact/raw/flags."""
    assert normalize_for_exact_match("  VOV\nHà Nội! ") == "vov hà nội!"
    assert normalize_for_exact_match("VOV!") != normalize_for_exact_match("VOV")
    assert (
        normalize_for_near_match("VOV-Hà Nội!", strip_punctuation=True) == "vov hà nội"
    )
    assert (
        normalize_for_near_match("VOV-Hà Nội!", strip_punctuation=False)
        == "vov-hà nội!"
    )

    assert normalize_for_exact_match(None) is None
    assert normalize_for_near_match(None, strip_punctuation=True) is None
    assert normalize_for_near_match("...---!!!", strip_punctuation=True) == ""
    # '%' thuộc nhóm P* (Po), còn '+' và '₫' thuộc nhóm S* (Sm/Sc) nên phải được giữ lại
    assert (
        normalize_for_near_match("VN-Index: +1,2% (100₫)", strip_punctuation=True)
        == "vn index +1 2 100₫"
    )

    # Alias tương thích ngược Bước 1 khớp hoàn toàn
    assert normalize_for_exact_dedup("  VOV\nHà Nội! ") == normalize_for_exact_match(
        "  VOV\nHà Nội! "
    )
    assert normalize_for_near_dedup(
        "VOV-Hà Nội!", strip_punctuation=True
    ) == normalize_for_near_match("VOV-Hà Nội!", strip_punctuation=True)

    # Bật/tắt strip_punctuation_for_near_dedup không làm thay đổi output Bước 4 của bản ghi
    rec = _make_extracted_record(
        "000000000000000000000012",
        original_raw_text="Tin tức VOV-Hà Nội: +1,2%!",
        original_succeeded=True,
        original_outcome="too_short",
        quality_flags=[QualityFlag.TOO_SHORT_ORIGINAL],
    )
    cfg_true = PreprocessingConfig.model_validate(
        {"normalization": {"strip_punctuation_for_near_dedup": True}}
    )
    cfg_false = PreprocessingConfig.model_validate(
        {"normalization": {"strip_punctuation_for_near_dedup": False}}
    )
    assert (
        normalize_record(rec, cfg_true).model_dump()
        == normalize_record(rec, cfg_false).model_dump()
    )


def test_step2_to_step3_to_step4_integration_and_interim_adapter(
    tmp_repo: Path,
) -> None:
    """6. Tích hợp Bước 2 -> Bước 3 -> Bước 4 trên DOCX thật tạo bởi python-docx trong tmp_path."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"

    key1 = "step4int0000000000000001"
    key2 = "step4int0000000000000002"
    key3 = "step4int0000000000000003"

    # Bản ghi 1: NFD tiếng Việt + tab/NBSP/dòng trống + lỗi ASR + bảng có nội dung; edited hỏng
    doc1 = docx.Document()
    doc1.add_paragraph(
        unicodedata.normalize(
            "NFD",
            "  VOV\tHa\u0300\u00a0No\u0323\u0302i: ngân hàng nhà nức công bố lải xuất xuất.  ",
        )
    )
    doc1.add_paragraph("")
    doc1.add_paragraph("")
    t1 = doc1.add_table(rows=2, cols=2)
    t1.cell(0, 0).text = "Chỉ số"
    t1.cell(0, 1).text = "Thay đổi"
    t1.cell(1, 0).text = "VN-Index"
    t1.cell(1, 1).text = "+1,2%"
    orig_1_bytes = _save_doc_bytes(doc1)
    corrupt_edit_1_bytes = b"not-a-valid-docx-zip"

    # Bản ghi 2: original là bảng 2x2 toàn ô trống -> basic "" + EMPTY_ORIGINAL; edited dài hợp lệ
    blank_tbl_doc = docx.Document()
    blank_tbl_doc.add_table(rows=2, cols=2)
    orig_2_bytes = _save_doc_bytes(blank_tbl_doc)
    edit_2_bytes = _make_valid_docx_bytes(
        "Bản tin biên tập đầy đủ về sản xuất nông nghiệp tại Đồng bằng sông Cửu Long."
    )

    # Bản ghi 3: original unavailable, edited ngắn
    edit_3_bytes = _make_valid_docx_bytes("Tin ngắn\u200bđã sửa.")

    manifest_text = (
        "\n".join(
            [
                _make_manifest_line(
                    key1,
                    title="  Thời sự\r\n  Sáng  ",
                    files={
                        "original": _write_raw_asset(
                            raw_dir, f"original/{key1}.docx", orig_1_bytes
                        ),
                        "edited": _write_raw_asset(
                            raw_dir, f"edited/{key1}.docx", corrupt_edit_1_bytes
                        ),
                    },
                ),
                _make_manifest_line(
                    key2,
                    title="Bảng trống",
                    files={
                        "original": _write_raw_asset(
                            raw_dir, f"original/{key2}.docx", orig_2_bytes
                        ),
                        "edited": _write_raw_asset(
                            raw_dir, f"edited/{key2}.docx", edit_2_bytes
                        ),
                    },
                ),
                _make_manifest_line(
                    key3,
                    title="Thiếu bản gốc",
                    files={
                        "original": {
                            "path": None,
                            "bytes": None,
                            "sha256": None,
                            "status": "unavailable",
                            "note": "No original file",
                        },
                        "edited": _write_raw_asset(
                            raw_dir, f"edited/{key3}.docx", edit_3_bytes
                        ),
                    },
                ),
            ]
        )
        + "\n"
    )
    (raw_dir / "manifest.jsonl").write_bytes(manifest_text.encode("utf-8"))

    cfg = _load_tmp_config(tmp_repo)
    tree_before = _snapshot_tree(raw_dir)

    step2 = load_and_verify_manifest(cfg, repo_root=tmp_repo)
    step3 = extract_manifest_docx_records(step2, cfg, repo_root=tmp_repo)
    step3_snapshot = step3.model_dump()

    step4_run1 = normalize_extraction_result(step3, cfg)
    step4_run2 = normalize_extraction_result(step3, cfg)

    assert _snapshot_tree(raw_dir) == tree_before
    assert step3.model_dump() == step3_snapshot
    assert step4_run1.model_dump() == step4_run2.model_dump()
    assert step4_run1.is_official_eligible is True
    assert step4_run1.source_manifest_sha256 == step2.source_manifest_sha256
    assert [r.record_id for r in step4_run1.records] == [
        make_record_id(key1),
        make_record_id(key2),
        make_record_id(key3),
    ]

    r1, r2, r3 = step4_run1.records
    assert r1.title_normalized == "Thời sự Sáng"
    assert r1.original_basic_text == (
        "VOV Hà Nội: ngân hàng nhà nức công bố lải xuất xuất.\n\n"
        "Chỉ số | Thay đổi\nVN-Index | +1,2%"
    )
    assert r1.original_raw_text != r1.original_basic_text
    assert r1.edited_basic_text is None
    assert r1.quality_flags == [
        QualityFlag.MISSING_AUDIO,
        QualityFlag.CORRUPT_EDITED_DOCX,
    ]

    assert r2.original_raw_text == " | \n | "
    assert r2.original_basic_text == ""
    assert r2.edited_basic_text is not None
    assert r2.quality_flags == [
        QualityFlag.MISSING_AUDIO,
        QualityFlag.EMPTY_ORIGINAL,
    ]

    assert r3.original_basic_text is None
    assert r3.edited_basic_text == "Tin ngắn đã sửa."
    assert r3.quality_flags == [
        QualityFlag.UNAVAILABLE_ORIGINAL,
        QualityFlag.MISSING_AUDIO,
        QualityFlag.TOO_SHORT_EDITED,
    ]

    # Adapter sang InterimRecord hợp lệ trong bộ nhớ
    interim_records = build_interim_records(step4_run1)
    assert len(interim_records) == 3
    assert interim_records[1].original_raw_text == " | \n | "
    assert interim_records[1].original_basic_text == ""

    # Trial --limit và --skip-sha256 không bị nâng thành official
    cfg_trial = _load_tmp_config(
        tmp_repo, cli_overrides={"runtime": {"limit": 1, "skip_sha256": True}}
    )
    step2_trial = load_and_verify_manifest(cfg_trial, repo_root=tmp_repo)
    step3_trial = extract_manifest_docx_records(
        step2_trial, cfg_trial, repo_root=tmp_repo
    )
    step4_trial = normalize_extraction_result(step3_trial, cfg_trial)
    assert step4_trial.is_trial_run is True
    assert step4_trial.skip_sha256_used is True
    assert step4_trial.is_official_eligible is False

    # Thiếu run_context, thiếu source_manifest_sha256 hoặc requires_reverification=True -> không cho build InterimRecord
    with pytest.raises(NormalizationContractError):
        to_interim_record(r1)
    with pytest.raises(NormalizationContractError):
        to_interim_record(
            r1,
            run_context=InterimRunContext(
                manifest_status="ok",
                manifest_completion_status="official_complete",
                is_trial_run=False,
                skip_sha256_used=False,
                is_official_eligible=True,
                requires_reverification=False,
                source_manifest_sha256=None,
            ),
        )
    with pytest.raises(NormalizationContractError):
        to_interim_record(
            r1,
            run_context=InterimRunContext(
                manifest_status="ok",
                manifest_completion_status="official_complete",
                is_trial_run=False,
                skip_sha256_used=False,
                is_official_eligible=True,
                requires_reverification=True,
                source_manifest_sha256=step4_run1.source_manifest_sha256,
            ),
        )


def test_lazy_streaming_error_propagation_privacy_and_bug_propagation(
    tmp_repo: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """7. Iterator xử lý từng phần tử, truyền nguyên lỗi nguồn, bảo mật log/traceback và không nuốt bug."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    sentinel_title = "SECRET_STEP4_TITLE_901"
    sentinel_key = "ffff00001111222233334444"
    sentinel_body = "SECRET_STEP4_BODY_902"
    sentinel_cell = "SECRET_STEP4_CELL_903"

    doc_bytes = _make_valid_docx_bytes(f"Nội dung hợp lệ {sentinel_body} đủ độ dài.")
    (raw_dir / "manifest.jsonl").write_text(
        _make_manifest_line(
            sentinel_key,
            title=sentinel_title,
            visible_cells=["1", sentinel_cell],
            files={
                "original": _write_raw_asset(
                    raw_dir, f"original/{sentinel_key}.docx", doc_bytes
                )
            },
        )
        + "\n{broken tail json}\n",
        encoding="utf-8",
    )

    cfg = _load_tmp_config(tmp_repo)

    # Chứng minh lazy streaming: chỉ đọc 1 bản ghi đầu tiên khi gọi next()
    consumed: list[str] = []

    def _spied_records() -> Any:
        for idx in range(3):
            rec = _make_extracted_record(
                f"aaaa0000000000000000000{idx}",
                line_number=idx + 1,
                original_raw_text="Nội dung thử nghiệm lazy iterator.",
                original_succeeded=True,
                original_outcome="too_short",
            )
            consumed.append(rec.local_key)
            yield rec

    lazy_iter = iter_normalized_records(_spied_records(), cfg)
    assert consumed == []
    first = next(lazy_iter)
    assert first.local_key == "aaaa00000000000000000000"
    assert consumed == ["aaaa00000000000000000000"]

    # Lỗi manifest ở cuối luồng Bước 2 -> Bước 3 -> Bước 4 phải nổi lên nguyên vẹn
    streamed: list[Any] = []
    with pytest.raises(ManifestIntegrityError):
        streamed.extend(
            iter_normalized_records(
                iter_extracted_docx_records(
                    iter_verified_manifest_records(cfg, repo_root=tmp_repo),
                    cfg,
                    repo_root=tmp_repo,
                ),
                cfg,
            )
        )
    assert len(streamed) == 1

    # Kiểm tra log & traceback của NormalizationContractError không lộ dữ liệu nhạy cảm
    bad_rec = _make_extracted_record(
        sentinel_key,
        line_number=9,
        title_raw=sentinel_title,
        original_raw_text=sentinel_body,
        original_succeeded=False,
        original_outcome="corrupt",
    )
    with caplog.at_level(logging.WARNING, logger="vov_data_preprocessing.normalizer"):
        try:
            normalize_record(bad_rec, cfg)
            pytest.fail("Expected NormalizationContractError")
        except NormalizationContractError as exc:
            tb_text = "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            )
            for secret in (sentinel_title, sentinel_key, sentinel_body, sentinel_cell):
                assert secret not in str(exc)
                assert secret not in tb_text

    joined_logs = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (
        sentinel_title,
        sentinel_key,
        sentinel_body,
        sentinel_cell,
        str(raw_dir),
    ):
        assert secret not in joined_logs

    # Lỗi lập trình mô phỏng không bị nuốt
    def _simulated_bug(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise RuntimeError("Simulated programming bug in normalizer")

    monkeypatch.setattr(normalizer, "normalize_basic_text", _simulated_bug)
    good_rec = _make_extracted_record(
        "bbbb00000000000000000001",
        original_raw_text="Văn bản mẫu hợp lệ.",
        original_succeeded=True,
        original_outcome="too_short",
    )
    with pytest.raises(RuntimeError, match="Simulated programming bug in normalizer"):
        normalize_record(good_rec, cfg)


def test_p1_interim_record_gating_across_incomplete_duplicate_trial_and_official_runs(
    tmp_repo: Path,
) -> None:
    """P1 Regression: Kiểm soát chặt build_interim_records() và to_interim_record() theo trạng thái lượt chạy."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key1 = "p1step400000000000000001"
    key2 = "p1step400000000000000002"
    doc_bytes_1 = _make_valid_docx_bytes(
        "Bản tin hợp lệ số một phục vụ kiểm thử điều kiện đóng gói InterimRecord."
    )
    doc_bytes_2 = _make_valid_docx_bytes(
        "Bản tin hợp lệ số hai phục vụ kiểm thử điều kiện đóng gói InterimRecord."
    )

    line1 = _make_manifest_line(
        key1,
        title="Tin 1",
        files={
            "original": _write_raw_asset(raw_dir, f"original/{key1}.docx", doc_bytes_1)
        },
    )
    line2 = _make_manifest_line(
        key2,
        title="Tin 2",
        files={
            "original": _write_raw_asset(raw_dir, f"original/{key2}.docx", doc_bytes_2)
        },
    )

    manifest_path = raw_dir / "manifest.jsonl"
    cfg = _load_tmp_config(tmp_repo)

    # 1. Manifest incomplete (có record hợp lệ + dòng JSON hỏng) -> TỪ CHỐI tạo InterimRecord
    manifest_path.write_text(f"{line1}\n{{broken json}}\n", encoding="utf-8")
    step2_inc = load_and_verify_manifest(cfg, repo_root=tmp_repo, strict=False)
    step3_inc = extract_manifest_docx_records(step2_inc, cfg, repo_root=tmp_repo)
    step4_inc = normalize_extraction_result(step3_inc, cfg)
    assert step4_inc.manifest_status == "incomplete"
    assert step4_inc.manifest_completion_status == "incomplete"
    assert step4_inc.is_official_eligible is False
    assert step4_inc.is_trial_run is False
    assert len(step4_inc.records) == 1
    with pytest.raises(NormalizationContractError, match="incomplete"):
        build_interim_records(step4_inc)
    with pytest.raises(NormalizationContractError, match="incomplete"):
        to_interim_record(step4_inc.records[0], run_context=step4_inc)

    # 2. Manifest có duplicate local_key -> TỪ CHỐI tạo InterimRecord
    manifest_path.write_text(f"{line1}\n{line1}\n", encoding="utf-8")
    step2_dup = load_and_verify_manifest(cfg, repo_root=tmp_repo, strict=False)
    step3_dup = extract_manifest_docx_records(step2_dup, cfg, repo_root=tmp_repo)
    step4_dup = normalize_extraction_result(step3_dup, cfg)
    assert step4_dup.manifest_status == "incomplete"
    assert step4_dup.is_official_eligible is False
    with pytest.raises(NormalizationContractError, match="incomplete"):
        build_interim_records(step4_dup)
    with pytest.raises(NormalizationContractError, match="incomplete"):
        to_interim_record(step4_dup.records[0], run_context=step4_dup)

    # Khôi phục manifest sạch cho các ca 3-8
    manifest_path.write_text(f"{line1}\n{line2}\n", encoding="utf-8")

    # 3. Trial sử dụng --limit -> CHO PHÉP tạo InterimRecord thử nghiệm, giữ nguyên cờ trial
    cfg_limit = _load_tmp_config(tmp_repo, cli_overrides={"runtime": {"limit": 1}})
    step2_limit = load_and_verify_manifest(cfg_limit, repo_root=tmp_repo)
    step3_limit = extract_manifest_docx_records(
        step2_limit, cfg_limit, repo_root=tmp_repo
    )
    step4_limit = normalize_extraction_result(step3_limit, cfg_limit)
    assert step4_limit.is_trial_run is True
    assert step4_limit.skip_sha256_used is False
    assert step4_limit.is_official_eligible is False
    interim_limit = build_interim_records(step4_limit)
    assert len(interim_limit) == 1
    assert interim_limit[0].is_trial_run is True
    assert interim_limit[0].skip_sha256_used is False
    assert interim_limit[0].source_manifest_sha256 == step2_limit.source_manifest_sha256

    # 4. Trial sử dụng --skip-sha256 -> CHO PHÉP tạo InterimRecord thử nghiệm, bảo toàn cả is_trial_run & skip_sha256_used
    cfg_skip = _load_tmp_config(
        tmp_repo, cli_overrides={"runtime": {"skip_sha256": True}}
    )
    step2_skip = load_and_verify_manifest(cfg_skip, repo_root=tmp_repo)
    step3_skip = extract_manifest_docx_records(step2_skip, cfg_skip, repo_root=tmp_repo)
    step4_skip = normalize_extraction_result(step3_skip, cfg_skip)
    assert step4_skip.is_trial_run is True
    assert step4_skip.skip_sha256_used is True
    assert step4_skip.is_official_eligible is False
    interim_skip = build_interim_records(step4_skip)
    assert len(interim_skip) == 2
    for rec in interim_skip:
        assert rec.is_trial_run is True
        assert rec.skip_sha256_used is True
        assert rec.original_file.sha256_checked is False
        assert rec.original_file.integrity_passed is False

    # 5. Thiếu source_manifest_sha256 -> TỪ CHỐI
    step2_no_hash = load_and_verify_manifest(
        cfg, repo_root=tmp_repo, include_manifest_sha256=False
    )
    step3_no_hash = extract_manifest_docx_records(
        step2_no_hash, cfg, repo_root=tmp_repo
    )
    step4_no_hash = normalize_extraction_result(step3_no_hash, cfg)
    assert step4_no_hash.source_manifest_sha256 is None
    assert step4_no_hash.is_official_eligible is False
    with pytest.raises(NormalizationContractError, match="source_manifest_sha256"):
        build_interim_records(step4_no_hash)
    with pytest.raises(NormalizationContractError, match="source_manifest_sha256"):
        to_interim_record(step4_no_hash.records[0], run_context=step4_no_hash)

    # 6. requires_reverification=True (file đổi giữa Bước 2 và Bước 3) -> TỪ CHỐI
    step2_reverify = load_and_verify_manifest(cfg, repo_root=tmp_repo)
    (raw_dir / f"original/{key1}.docx").write_bytes(doc_bytes_1 + b"TAMPER")
    step3_reverify = extract_manifest_docx_records(
        step2_reverify, cfg, repo_root=tmp_repo
    )
    step4_reverify = normalize_extraction_result(step3_reverify, cfg)
    assert step4_reverify.requires_reverification is True
    assert step4_reverify.is_official_eligible is False
    with pytest.raises(NormalizationContractError, match="re-verification"):
        build_interim_records(step4_reverify)
    with pytest.raises(NormalizationContractError, match="re-verification"):
        to_interim_record(step4_reverify.records[0], run_context=step4_reverify)

    # Khôi phục file sạch cho ca 7 & 8
    (raw_dir / f"original/{key1}.docx").write_bytes(doc_bytes_1)

    # 7. Lượt official hợp lệ -> CHO PHÉP tạo InterimRecord chính thức
    step2_ok = load_and_verify_manifest(cfg, repo_root=tmp_repo)
    step3_ok = extract_manifest_docx_records(step2_ok, cfg, repo_root=tmp_repo)
    step4_ok = normalize_extraction_result(step3_ok, cfg)
    assert step4_ok.is_official_eligible is True
    assert step4_ok.manifest_completion_status == "official_complete"
    interim_ok = build_interim_records(step4_ok)
    assert len(interim_ok) == 2
    assert interim_ok[0].is_trial_run is False
    assert interim_ok[0].skip_sha256_used is False
    assert interim_ok[0].source_manifest_sha256 == step2_ok.source_manifest_sha256
    single_ok = to_interim_record(step4_ok.records[0], run_context=step4_ok)
    assert single_ok.model_dump() == interim_ok[0].model_dump()

    # 8. Gọi adapter đơn lẻ thiếu hoặc mâu thuẫn ngữ cảnh lượt chạy -> TỪ CHỐI, không suy đoán official
    with pytest.raises(NormalizationContractError, match="run_context"):
        to_interim_record(step4_ok.records[0])
    with pytest.raises(ValidationError):
        InterimRunContext(is_trial_run=False)  # type: ignore[call-arg]
    with pytest.raises(NormalizationContractError):
        to_interim_record(
            step4_ok.records[0],
            run_context=InterimRunContext(
                manifest_status="ok",
                manifest_completion_status="official_complete",
                is_trial_run=False,
                skip_sha256_used=False,
                is_official_eligible=False,
                requires_reverification=False,
                source_manifest_sha256=step4_ok.source_manifest_sha256,
            ),
        )
    with pytest.raises(NormalizationContractError):
        to_interim_record(
            step4_ok.records[0],
            run_context=InterimRunContext(
                manifest_status="ok",
                manifest_completion_status="trial_scope_ok",
                is_trial_run=True,
                skip_sha256_used=True,
                is_official_eligible=True,
                requires_reverification=False,
                source_manifest_sha256=step4_ok.source_manifest_sha256,
            ),
        )
    with pytest.raises(NormalizationContractError):
        to_interim_record(
            step4_ok.records[0],
            run_context=InterimRunContext(
                manifest_status="ok",
                manifest_completion_status="official_complete",
                is_trial_run=False,
                skip_sha256_used=True,
                is_official_eligible=True,
                requires_reverification=False,
                source_manifest_sha256=step4_ok.source_manifest_sha256,
            ),
        )
