"""Kiểm thử đơn vị và tích hợp cho `vov_data_preprocessing.quality` (Giai đoạn 02 — Bước 5).

Toàn bộ kiểm thử chạy trên chuỗi và tệp DOCX tổng hợp tạo bởi `python-docx` trong `tmp_path`,
không truy cập dữ liệu thật của Giai đoạn 01, không gọi mạng và không tạo trường Bước 6.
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

from vov_data_preprocessing import quality
from vov_data_preprocessing.config import PreprocessingConfig, load_config
from vov_data_preprocessing.docx_extractor import (
    extract_manifest_docx_records,
    iter_extracted_docx_records,
)
from vov_data_preprocessing.io_manifest import (
    ManifestIntegrityError,
    iter_verified_manifest_records,
    load_and_verify_manifest,
)
from vov_data_preprocessing.normalizer import (
    NormalizedRecord,
    iter_normalized_records,
    normalize_basic_text,
    normalize_extraction_result,
)
from vov_data_preprocessing.quality import (
    PairQualityMetrics,
    QualityAssessmentResult,
    QualityContractError,
    QualityDiagnostics,
    TranscriptQualityMetrics,
    assess_normalization_result,
    assess_record_quality,
    compute_non_vietnamese_char_ratio,
    compute_pair_metrics,
    compute_repetition_ratio,
    compute_single_transcript_metrics,
    compute_transcript_metrics,
    iter_quality_records,
    tokenize_words,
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


def _make_normalized_record(
    local_key: str = "0123456789abcdef01234567",
    *,
    line_number: int = 1,
    title_raw: str = "Bản tin tổng hợp",
    original_raw_text: str | None = None,
    original_basic_text: str | None = None,
    original_effective_basic_text: str | None = None,
    original_succeeded: bool | None = None,
    original_outcome: str | None = None,
    original_exists: bool | None = None,
    edited_raw_text: str | None = None,
    edited_basic_text: str | None = None,
    edited_effective_basic_text: str | None = None,
    edited_succeeded: bool | None = None,
    edited_outcome: str | None = None,
    edited_exists: bool | None = None,
    audio_exists: bool = False,
    quality_flags: list[QualityFlag] | None = None,
) -> NormalizedRecord:
    def _build_side(
        kind: str,
        raw: str | None,
        basic: str | None,
        succeeded: bool | None,
        outcome: str | None,
        exists_override: bool | None,
    ) -> tuple[FileVerificationState, str]:
        if succeeded is True:
            state = FileVerificationState(
                collector_status="ok",
                relative_path=f"{kind}/{local_key}.docx",
                manifest_bytes=128,
                manifest_sha256="a" * 64,
                file_exists=True if exists_override is None else exists_override,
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
                file_exists=True if exists_override is None else exists_override,
                actual_bytes=128,
                sha256_checked=True,
                integrity_passed=True,
                extraction_succeeded=False,
                error_code="corrupt_zip",
            )
            return state, outcome or "corrupt"
        state = FileVerificationState(
            collector_status="missing",
            file_exists=False if exists_override is None else exists_override,
            extraction_succeeded=None,
        )
        return state, outcome or "skipped"

    orig_state, eff_orig_outcome = _build_side(
        "original",
        original_raw_text,
        original_basic_text,
        original_succeeded,
        original_outcome,
        original_exists,
    )
    edit_state, eff_edit_outcome = _build_side(
        "edited",
        edited_raw_text,
        edited_basic_text,
        edited_succeeded,
        edited_outcome,
        edited_exists,
    )
    audio_state = FileVerificationState(
        collector_status="ok" if audio_exists else "missing",
        relative_path=f"audio/{local_key}.mp3" if audio_exists else None,
        manifest_bytes=1024 if audio_exists else None,
        manifest_sha256=("b" * 64) if audio_exists else None,
        file_exists=audio_exists,
        actual_bytes=1024 if audio_exists else None,
        sha256_checked=audio_exists,
        integrity_passed=audio_exists,
        extraction_succeeded=None,
    )
    return NormalizedRecord(
        line_number=line_number,
        local_key=local_key,
        record_id=make_record_id(local_key),
        title_raw=title_raw,
        title_normalized=title_raw.strip(),
        existing_category="Thời sự",
        existing_category_reason="extracted",
        original_file=orig_state,
        edited_file=edit_state,
        audio_file=audio_state,
        original_raw_text=original_raw_text,
        original_basic_text=original_basic_text,
        original_effective_basic_text=original_effective_basic_text,
        edited_raw_text=edited_raw_text,
        edited_basic_text=edited_basic_text,
        edited_effective_basic_text=edited_effective_basic_text,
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


def test_four_alignment_combinations_edge_cases_and_prefix_keys() -> None:
    """1. Bốn tổ hợp 11/10/01/00, hỏng/rỗng/too_short, thiếu audio, trùng title và chung tiền tố 12 ký tự."""
    cfg = PreprocessingConfig()
    shared_title = "Bản tin thời sự tổng hợp"

    # 11: cả hai dùng được (dù too_short và thiếu audio) -> vẫn ghép cặp
    rec_11 = _make_normalized_record(
        "0123456789ab000000000001",
        line_number=1,
        title_raw=shared_title,
        original_raw_text="Tin ngắn",
        original_basic_text="Tin ngắn",
        original_succeeded=True,
        original_outcome="too_short",
        edited_raw_text="Tin vắn",
        edited_basic_text="Tin vắn",
        edited_succeeded=True,
        edited_outcome="too_short",
        audio_exists=False,
        quality_flags=[
            QualityFlag.MISSING_AUDIO,
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.TOO_SHORT_EDITED,
        ],
    )
    # 10: original tốt, edited corrupt (chung 12 ký tự đầu + chung title)
    rec_10 = _make_normalized_record(
        "0123456789ab000000000002",
        line_number=2,
        title_raw=shared_title,
        original_raw_text="Bản tin buổi sáng tại Hà Nội.",
        original_basic_text="Bản tin buổi sáng tại Hà Nội.",
        original_succeeded=True,
        edited_succeeded=False,
        edited_outcome="corrupt",
        quality_flags=[QualityFlag.MISSING_AUDIO, QualityFlag.CORRUPT_EDITED_DOCX],
    )
    # 01: original mở được nhưng rỗng (""), edited tốt
    rec_01 = _make_normalized_record(
        "0123456789ab000000000003",
        line_number=3,
        title_raw=shared_title,
        original_raw_text="   ",
        original_basic_text="",
        original_succeeded=True,
        original_outcome="empty",
        edited_raw_text="Bản tin đã biên tập đầy đủ.",
        edited_basic_text="Bản tin đã biên tập đầy đủ.",
        edited_succeeded=True,
        quality_flags=[QualityFlag.MISSING_AUDIO, QualityFlag.EMPTY_ORIGINAL],
    )
    # 00: cả hai không dùng được (original skipped, edited source_changed)
    rec_00 = _make_normalized_record(
        "0123456789ab000000000004",
        line_number=4,
        title_raw=shared_title,
        original_succeeded=None,
        edited_succeeded=False,
        edited_outcome="source_changed",
        quality_flags=[QualityFlag.MISSING_ORIGINAL, QualityFlag.MISSING_AUDIO],
    )

    # Đảo thứ tự đầu vào để chứng minh không ghép nhầm theo vị trí hay title
    diag = QualityDiagnostics()
    assessed = list(
        iter_quality_records([rec_00, rec_01, rec_10, rec_11], cfg, diagnostics=diag)
    )
    assert [r.record_id for r in assessed] == [
        make_record_id("0123456789ab000000000004"),
        make_record_id("0123456789ab000000000003"),
        make_record_id("0123456789ab000000000002"),
        make_record_id("0123456789ab000000000001"),
    ]
    a_00, a_01, a_10, a_11 = assessed

    assert a_11.pair_alignment_category == "both_usable"
    assert a_11.has_paired_transcripts is True
    assert a_11.pair_char_similarity is not None

    assert a_10.pair_alignment_category == "original_only"
    assert a_10.has_paired_transcripts is False
    assert a_10.char_count_original == len("Bản tin buổi sáng tại Hà Nội.")
    assert a_10.char_count_edited == 0
    assert a_10.pair_char_similarity is None
    assert a_10.pair_cer_proxy is None
    assert a_10.pair_wer_proxy is None
    assert a_10.pair_length_ratio is None

    assert a_01.pair_alignment_category == "edited_only"
    assert a_01.has_paired_transcripts is False
    assert a_01.char_count_original == 0
    assert a_01.word_count_original == 0
    assert a_01.word_repetition_ratio_original is None
    assert a_01.non_vietnamese_char_ratio_original is None
    assert a_01.char_count_edited == len("Bản tin đã biên tập đầy đủ.")

    assert a_00.pair_alignment_category == "neither_usable"
    assert a_00.has_paired_transcripts is False
    assert a_00.char_count_original == 0
    assert a_00.char_count_edited == 0

    assert diag.total_records == 4
    assert diag.both_usable_count == 1
    assert diag.original_only_count == 1
    assert diag.edited_only_count == 1
    assert diag.neither_usable_count == 1
    assert diag.paired_metrics_count == 1


def test_counts_word_tokenization_and_nfc_equivalence() -> None:
    """2. char_count theo code point NFC, LF, word_count, single token, None/empty và giữ lỗi ASR."""
    assert tokenize_words("công nghệ thông tin") == ["công", "nghệ", "thông", "tin"]
    assert compute_single_transcript_metrics(None) == {
        "char_count": 0,
        "word_count": 0,
        "word_repetition_ratio": None,
        "non_vietnamese_char_ratio": None,
    }
    assert compute_single_transcript_metrics("") == {
        "char_count": 0,
        "word_count": 0,
        "word_repetition_ratio": None,
        "non_vietnamese_char_ratio": None,
    }

    single_tok = compute_transcript_metrics("VOV1")
    assert single_tok.char_count == 4
    assert single_tok.word_count == 1
    assert single_tok.word_repetition_ratio is None
    assert single_tok.non_vietnamese_char_ratio == 0.0

    with_lf_and_asr = "lải xuất\n12,5%!"
    m_lf = compute_transcript_metrics(with_lf_and_asr)
    assert m_lf.char_count == 15  # tính cả '\n' và dấu câu, không đếm byte UTF-8
    assert m_lf.word_count == 3

    # NFD đi qua Bước 4 thành NFC khớp hoàn toàn với đầu vào NFC
    raw_nfd = unicodedata.normalize("NFD", "Hà Nội: lải xuất xuất 12,5%\nTin mới")
    norm_from_nfd = normalize_basic_text(raw_nfd)
    norm_from_nfc = normalize_basic_text(unicodedata.normalize("NFC", raw_nfd))
    assert norm_from_nfd == norm_from_nfc
    assert compute_transcript_metrics(norm_from_nfd) == compute_transcript_metrics(
        norm_from_nfc
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("tin", None),
        ("tin mới tin", 0.0),
        ("tin tin mới", 1 / 2),
        ("tin tin tin tin", 1.0),
        ("Hà Nội Hà Nội", 2 / 3),
        ("Hôm nay mưa hôm nay mưa", 3 / 5),
        ("Tin, tin!", 1.0),
        ("ma má", 0.0),
        (
            "a b c d a b c d",
            0.0,
        ),  # lặp khối dài 4 > k=3 nên không bắt là lặp liền kề k in {1,2,3}
        ("... --- !!!", None),  # toàn dấu câu -> n=0 -> None
        ("Tin mới tin mới tin mới", 4 / 5),  # k=2 chồng lấn không đếm trùng
    ],
)
def test_repetition_ratio_fixed_examples_and_bounds(
    text: str | None,
    expected: float | None,
) -> None:
    """3. Kiểm tra 8 ví dụ nghiệm thu lặp từ/cụm 1..3 token, chồng lấn và miền [0, 1]."""
    actual = compute_repetition_ratio(text)
    if expected is None:
        assert actual is None
    else:
        assert actual is not None
        assert 0.0 <= actual <= 1.0
        assert actual == pytest.approx(expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("VOV 2026: +1,2% — 50₫", 0.0),
        ("VOV\ufffd", 1 / 4),
        ("a \ufffd \ufffd", 2 / 3),
        ("Đắk Lắk — AI GDP USD $100 €50 37°C m² m³", 0.0),
        ("   \n\t ", None),
        ("Tin tức 👨‍💻", 2 / 8),  # 2 code points emoji (U+1F468, U+1F4BB) trên 8? Đợi:
    ],
)
def test_non_vietnamese_char_ratio_examples(
    text: str,
    expected: float | None,
) -> None:
    """4a. Kiểm tra tập ký tự hợp lệ và ví dụ tính tay non_vietnamese_char_ratio."""
    if "👨‍💻" in text:
        # "Tin tức 👨‍💻": non-ws = T,i,n,t,ứ,c (6) + \U0001f468, \u200d, \U0001f4bb (3) = 9; 3 bất thường
        expected = 3 / 9
    actual = compute_non_vietnamese_char_ratio(text)
    if expected is None:
        assert actual is None
    else:
        assert actual is not None
        assert 0.0 <= actual <= 1.0
        assert actual == pytest.approx(expected)


def test_non_vietnamese_full_vowel_tone_set_and_foreign_scripts() -> None:
    """4b. Toàn bộ nguyên âm + 5 thanh điệu tiếng Việt (NFC) cho 0.0; ký tự ngoài bảng chữ cái cảnh báo đúng."""
    vowels = "aăâeêioôơuưy"
    tones = ("", "\u0300", "\u0301", "\u0309", "\u0303", "\u0323")
    all_vn = "Đđ " + "".join(
        unicodedata.normalize("NFC", v + t)
        for v in (vowels + vowels.upper())
        for t in tones
    )
    assert compute_non_vietnamese_char_ratio(all_vn) == 0.0

    # Chữ Cyrillic / Nhật: "VOV 東京" -> 5 ký tự non-ws, 2 ký tự ngoài quy ước
    assert compute_non_vietnamese_char_ratio("VOV 東京") == pytest.approx(2 / 5)


@pytest.mark.parametrize(
    ("original", "edited", "exp_sim", "exp_cer", "exp_wer", "exp_len_ratio"),
    [
        ("Hà Nội", "Hà Nội", 1.0, 0.0, 0.0, 1.0),
        ("Hà Nội đẹp đẹp", "Hà Nội đẹp", 5 / 6, 4 / 10, 1 / 3, 14 / 10),
        ("lải xuất", "lãi suất", 3 / 4, 2 / 8, 2 / 2, 1.0),
        ("a b c", "a", 1 / 3, 4.0, 2.0, 5.0),
        ("a", "a b c", 1 / 3, 4 / 5, 2 / 3, 1 / 5),
        ("Tin.", "tin", 4 / 7, 2 / 3, 1.0, 4 / 3),
        ("a\nb", "a b", 2 / 3, 1 / 3, 0.0, 1.0),
        (None, "Tin", None, None, None, None),
        ("Tin", "", None, None, None, None),
    ],
)
def test_pair_metrics_fixed_answer_table(
    original: str | None,
    edited: str | None,
    exp_sim: float | None,
    exp_cer: float | None,
    exp_wer: float | None,
    exp_len_ratio: float | None,
) -> None:
    """5a. Đối chiếu trực tiếp toàn bộ 9 ca đáp án cố định trong đặc tả."""
    res = compute_pair_metrics(original_text=original, edited_text=edited)
    if exp_sim is None:
        assert res == {
            "pair_char_similarity": None,
            "pair_cer_proxy": None,
            "pair_wer_proxy": None,
            "pair_length_ratio": None,
        }
    else:
        assert res["pair_char_similarity"] == pytest.approx(exp_sim)
        assert res["pair_cer_proxy"] == pytest.approx(exp_cer)
        assert res["pair_wer_proxy"] == pytest.approx(exp_wer)
        assert res["pair_length_ratio"] == pytest.approx(exp_len_ratio)


def test_pair_metrics_swap_direction_and_token_sequence_wer() -> None:
    """5b. Đảo reference giữ similarity nhưng đổi chiều CER/WER/length_ratio; WER đo trên dãy token."""
    m1 = compute_pair_metrics(original_text="a b c", edited_text="a")
    m2 = compute_pair_metrics(original_text="a", edited_text="a b c")
    assert m1["pair_char_similarity"] == pytest.approx(m2["pair_char_similarity"])
    assert m1["pair_cer_proxy"] == 4.0
    assert m2["pair_cer_proxy"] == pytest.approx(4 / 5)
    assert m1["pair_wer_proxy"] == 2.0
    assert m2["pair_wer_proxy"] == pytest.approx(2 / 3)
    assert m1["pair_length_ratio"] == 5.0
    assert m2["pair_length_ratio"] == pytest.approx(1 / 5)

    # Hoán đổi 2 token: "a b" vs "b a" -> 2 phép chỉnh sửa cấp token trên 2 token => WER = 1.0
    swapped = compute_pair_metrics(original_text="a b", edited_text="b a")
    assert swapped["pair_wer_proxy"] == pytest.approx(1.0)


def test_quality_flags_strict_thresholds_order_and_recompute_from_same_source() -> None:
    """6. Ngưỡng nghiêm ngặt (>), nhiều cờ cùng lúc, thứ tự chuẩn và xóa cờ Bước 5 cũ khi chạy lại."""
    # "tin tin mới" -> repetition = 1/2 = 0.5; "a \ufffd" -> non_vn = 1/2 = 0.5
    # Dùng "tin tin \ufffd": tokens=['tin', 'tin', '\ufffd'] (n=3) -> rep = 1/2 = 0.5; non_ws = 7, '\ufffd'=1 -> non_vn = 1/7
    # Dùng "tin tin \ufffd\ufffd\ufffd\ufffd": rep = 1/2 = 0.5; non_ws = 10, '\ufffd'=4 -> non_vn = 0.4
    rec = _make_normalized_record(
        "0123456789abcdef01234567",
        original_raw_text="tin tin \ufffd\ufffd\ufffd\ufffd",
        original_basic_text="tin tin \ufffd\ufffd\ufffd\ufffd",
        original_succeeded=True,
        original_outcome="too_short",
        edited_raw_text="báo báo 東京東京",
        edited_basic_text="báo báo 東京東京",
        edited_succeeded=True,
        edited_outcome="too_short",
        quality_flags=[
            QualityFlag.MISSING_AUDIO,
            QualityFlag.TOO_SHORT_ORIGINAL,
            QualityFlag.TOO_SHORT_EDITED,
            QualityFlag.HIGH_REPETITION_ORIGINAL,  # cờ cũ sẽ bị thay bằng kết quả tính lại
            QualityFlag.HIGH_NON_VN_RATIO_EDITED,
        ],
    )

    # Tại đúng ngưỡng (=): rep == 0.5 (threshold=0.5), non_vn == 0.4 (threshold=0.4) -> KHÔNG gắn cờ
    cfg_equal = PreprocessingConfig.model_validate(
        {
            "quality": {
                "high_repetition_threshold": 0.5,
                "high_non_vn_char_ratio_threshold": 0.4,
            }
        }
    )
    res_equal = assess_record_quality(rec, cfg_equal)
    assert res_equal.word_repetition_ratio_original == pytest.approx(0.5)
    assert res_equal.non_vietnamese_char_ratio_original == pytest.approx(0.4)
    assert res_equal.quality_flags == [
        QualityFlag.MISSING_AUDIO,
        QualityFlag.TOO_SHORT_ORIGINAL,
        QualityFlag.TOO_SHORT_EDITED,
    ]

    # Dưới ngưỡng chút (0.49 và 0.39) -> gắn đủ cả 4 cờ theo đúng thứ tự chuẩn
    cfg_strict = PreprocessingConfig.model_validate(
        {
            "quality": {
                "high_repetition_threshold": 0.49,
                "high_non_vn_char_ratio_threshold": 0.39,
            }
        }
    )
    res_strict = assess_record_quality(rec, cfg_strict)
    assert res_strict.quality_flags == [
        QualityFlag.MISSING_AUDIO,
        QualityFlag.TOO_SHORT_ORIGINAL,
        QualityFlag.TOO_SHORT_EDITED,
        QualityFlag.HIGH_REPETITION_ORIGINAL,
        QualityFlag.HIGH_NON_VN_RATIO_ORIGINAL,
        QualityFlag.HIGH_REPETITION_EDITED,
        QualityFlag.HIGH_NON_VN_RATIO_EDITED,
    ]


def test_step2_to_step5_integration_with_tables_custom_separator_and_blank_table(
    tmp_repo: Path,
) -> None:
    """7. Tích hợp Bước 2 -> 3 -> 4 -> 5 trên DOCX thật: bảng có chữ, bảng trống, '|' thật và separator tùy chỉnh."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key_tbl = "step5int0000000000000001"
    key_blank = "step5int0000000000000002"
    key_pipe = "step5int0000000000000003"

    # 1. Bảng có chữ: original và edited giống hệt nhau để pair metrics bất biến khi đổi separator
    doc_tbl = docx.Document()
    doc_tbl.add_paragraph("Bản tin kinh tế")
    tbl = doc_tbl.add_table(rows=1, cols=2)
    tbl.cell(0, 0).text = "Chỉ số"
    tbl.cell(0, 1).text = "VN-Index"
    tbl_bytes = _save_doc_bytes(doc_tbl)

    # 2. Bảng 2x2 toàn ô trống -> không sinh cặp giả dù raw có ' | '
    doc_blank = docx.Document()
    doc_blank.add_table(rows=2, cols=2)
    blank_bytes = _save_doc_bytes(doc_blank)
    good_edited_bytes = _make_valid_docx_bytes(
        "Bản tin biên tập đầy đủ về tình hình kinh tế vĩ mô quý một."
    )

    # 3. Đoạn văn thuần có chữ '|' thật
    pipe_orig_bytes = _make_valid_docx_bytes("A | B")
    pipe_edit_bytes = _make_valid_docx_bytes("A | B")

    manifest_text = (
        "\n".join(
            [
                _make_manifest_line(
                    key_tbl,
                    title="Kinh tế",
                    files={
                        "original": _write_raw_asset(
                            raw_dir, f"original/{key_tbl}.docx", tbl_bytes
                        ),
                        "edited": _write_raw_asset(
                            raw_dir, f"edited/{key_tbl}.docx", tbl_bytes
                        ),
                    },
                ),
                _make_manifest_line(
                    key_blank,
                    title="Bảng trống",
                    files={
                        "original": _write_raw_asset(
                            raw_dir, f"original/{key_blank}.docx", blank_bytes
                        ),
                        "edited": _write_raw_asset(
                            raw_dir, f"edited/{key_blank}.docx", good_edited_bytes
                        ),
                    },
                ),
                _make_manifest_line(
                    key_pipe,
                    title="Ký tự dọc thật",
                    files={
                        "original": _write_raw_asset(
                            raw_dir, f"original/{key_pipe}.docx", pipe_orig_bytes
                        ),
                        "edited": _write_raw_asset(
                            raw_dir, f"edited/{key_pipe}.docx", pipe_edit_bytes
                        ),
                    },
                ),
            ]
        )
        + "\n"
    )
    (raw_dir / "manifest.jsonl").write_bytes(manifest_text.encode("utf-8"))

    cfg_default = _load_tmp_config(tmp_repo)
    cfg_wide_sep = _load_tmp_config(
        tmp_repo,
        cli_overrides={"normalization": {"table_cell_separator": " |||||||| "}},
    )

    res_default = assess_normalization_result(
        normalize_extraction_result(
            extract_manifest_docx_records(
                load_and_verify_manifest(cfg_default, repo_root=tmp_repo),
                cfg_default,
                repo_root=tmp_repo,
            ),
            cfg_default,
        ),
        cfg_default,
    )
    res_wide = assess_normalization_result(
        normalize_extraction_result(
            extract_manifest_docx_records(
                load_and_verify_manifest(cfg_wide_sep, repo_root=tmp_repo),
                cfg_wide_sep,
                repo_root=tmp_repo,
            ),
            cfg_wide_sep,
        ),
        cfg_wide_sep,
    )

    assert res_default.is_official_eligible is True
    assert res_default.diagnostics.both_usable_count == 2
    assert res_default.diagnostics.edited_only_count == 1
    assert res_default.diagnostics.original_only_count == 0
    assert res_default.diagnostics.neither_usable_count == 0
    assert res_default.diagnostics.paired_metrics_count == 2

    # Bản ghi bảng có chữ: đổi separator chỉ đổi char_count (B_i), không đổi ratio hay pair_* (X_i)
    tbl_d, blank_d, pipe_d = res_default.records
    tbl_w = res_wide.records[0]
    assert tbl_d.char_count_original < tbl_w.char_count_original
    assert tbl_d.word_repetition_ratio_original == tbl_w.word_repetition_ratio_original
    assert (
        tbl_d.non_vietnamese_char_ratio_original
        == tbl_w.non_vietnamese_char_ratio_original
    )
    assert (
        tbl_d.pair_char_similarity == tbl_w.pair_char_similarity == pytest.approx(1.0)
    )
    assert tbl_d.pair_cer_proxy == tbl_w.pair_cer_proxy == 0.0
    assert tbl_d.pair_wer_proxy == tbl_w.pair_wer_proxy == 0.0
    assert tbl_d.pair_length_ratio == tbl_w.pair_length_ratio == 1.0

    # Bảng trống không tạo cặp giả
    assert blank_d.pair_alignment_category == "edited_only"
    assert blank_d.has_paired_transcripts is False
    assert blank_d.char_count_original == 0
    assert blank_d.pair_char_similarity is None

    # Ký tự '|' thật trên đoạn văn được bảo toàn trong count và ghép cặp
    assert pipe_d.pair_alignment_category == "both_usable"
    assert pipe_d.char_count_original == 5
    assert pipe_d.word_count_original == 3
    assert pipe_d.pair_char_similarity == pytest.approx(1.0)


def test_lazy_streaming_no_disk_io_run_states_duplicate_keys_and_long_text(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """8. Lazy next(), không mở file nguồn ở Bước 5, bảo toàn trạng thái lượt, khóa trùng, lỗi cuối và transcript dài."""
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    key1 = "step5run0000000000000001"
    key2 = "step5run0000000000000002"
    doc_bytes = _make_valid_docx_bytes(
        "Nội dung bản tin thời sự buổi sáng tại Hà Nội đủ dài để kiểm định."
    )
    line1 = _make_manifest_line(
        key1,
        files={
            "original": _write_raw_asset(raw_dir, f"original/{key1}.docx", doc_bytes),
            "edited": _write_raw_asset(raw_dir, f"edited/{key1}.docx", doc_bytes),
        },
    )
    line2 = _make_manifest_line(
        key2,
        files={
            "original": _write_raw_asset(raw_dir, f"original/{key2}.docx", doc_bytes),
        },
    )
    manifest_path = raw_dir / "manifest.jsonl"
    manifest_path.write_text(f"{line1}\n{line2}\n", encoding="utf-8")
    cfg = _load_tmp_config(tmp_repo)

    # 8a. Lazy streaming chỉ tiêu thụ từng phần tử
    consumed: list[str] = []

    def _lazy_source() -> Any:
        for i in range(3):
            rec = _make_normalized_record(
                f"lazy0000000000000000000{i}",
                line_number=i + 1,
                original_raw_text="Văn bản thử nghiệm.",
                original_basic_text="Văn bản thử nghiệm.",
                original_succeeded=True,
            )
            consumed.append(rec.local_key)
            yield rec

    q_iter = iter_quality_records(_lazy_source(), cfg)
    assert consumed == []
    first = next(q_iter)
    assert first.local_key == "lazy00000000000000000000"
    assert consumed == ["lazy00000000000000000000"]

    # 8b. Bước 5 tuyệt đối không mở lại tệp trên đĩa (spy Path.open) + bất biến + tất định
    step4_ok = normalize_extraction_result(
        extract_manifest_docx_records(
            load_and_verify_manifest(cfg, repo_root=tmp_repo),
            cfg,
            repo_root=tmp_repo,
        ),
        cfg,
    )
    step4_before = step4_ok.model_dump()

    open_calls = 0
    real_open = Path.open

    def _spy_open(self: Path, *args: Any, **kwargs: Any):
        nonlocal open_calls
        open_calls += 1
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _spy_open)
    res1 = assess_normalization_result(step4_ok, cfg)
    res2 = assess_normalization_result(step4_ok, cfg)
    assert open_calls == 0
    assert step4_ok.model_dump() == step4_before
    assert res1.model_dump() == res2.model_dump()
    assert res1.is_official_eligible is True
    monkeypatch.undo()

    # 8c. Trạng thái trial limit/skip, thiếu hash, source_changed và duplicate manifest
    cfg_trial = _load_tmp_config(
        tmp_repo, cli_overrides={"runtime": {"limit": 1, "skip_sha256": True}}
    )
    res_trial = assess_normalization_result(
        normalize_extraction_result(
            extract_manifest_docx_records(
                load_and_verify_manifest(cfg_trial, repo_root=tmp_repo),
                cfg_trial,
                repo_root=tmp_repo,
            ),
            cfg_trial,
        ),
        cfg_trial,
    )
    assert res_trial.is_trial_run is True
    assert res_trial.skip_sha256_used is True
    assert res_trial.is_official_eligible is False

    res_no_hash = assess_normalization_result(
        normalize_extraction_result(
            extract_manifest_docx_records(
                load_and_verify_manifest(
                    cfg, repo_root=tmp_repo, include_manifest_sha256=False
                ),
                cfg,
                repo_root=tmp_repo,
            ),
            cfg,
        ),
        cfg,
    )
    assert res_no_hash.source_manifest_sha256 is None
    assert res_no_hash.is_official_eligible is False

    step2_tamper = load_and_verify_manifest(cfg, repo_root=tmp_repo)
    (raw_dir / f"original/{key1}.docx").write_bytes(doc_bytes + b"X")
    res_reverify = assess_normalization_result(
        normalize_extraction_result(
            extract_manifest_docx_records(step2_tamper, cfg, repo_root=tmp_repo),
            cfg,
        ),
        cfg,
    )
    assert res_reverify.requires_reverification is True
    assert res_reverify.is_official_eligible is False
    (raw_dir / f"original/{key1}.docx").write_bytes(doc_bytes)

    # 8d. Manifest có dòng hỏng / duplicate local_key -> lỗi cuối luồng nổi lên hoặc đánh dấu incomplete
    manifest_path.write_text(f"{line1}\n{line1}\n", encoding="utf-8")
    res_dup_manifest = assess_normalization_result(
        normalize_extraction_result(
            extract_manifest_docx_records(
                load_and_verify_manifest(cfg, repo_root=tmp_repo, strict=False),
                cfg,
                repo_root=tmp_repo,
            ),
            cfg,
        ),
        cfg,
    )
    assert res_dup_manifest.manifest_status == "incomplete"
    assert res_dup_manifest.is_official_eligible is False

    # Truyền trực tiếp duplicate local_key vào iter_quality_records -> QualityContractError chỉ ghi số dòng
    dup_rec_1 = _make_normalized_record(key1, line_number=1)
    dup_rec_2 = _make_normalized_record(key1, line_number=5)
    with pytest.raises(QualityContractError, match="line 5") as dup_exc:
        list(iter_quality_records([dup_rec_1, dup_rec_2], cfg))
    assert key1 not in str(dup_exc.value)

    # Lỗi cuối iterator từ Bước 2 -> 3 -> 4 -> 5 nổi lên nguyên vẹn
    manifest_path.write_text(f"{line1}\n{{broken json}}\n", encoding="utf-8")
    streamed: list[Any] = []
    with pytest.raises(ManifestIntegrityError):
        streamed.extend(
            iter_quality_records(
                iter_normalized_records(
                    iter_extracted_docx_records(
                        iter_verified_manifest_records(cfg, repo_root=tmp_repo),
                        cfg,
                        repo_root=tmp_repo,
                    ),
                    cfg,
                ),
                cfg,
            )
        )
    assert len(streamed) == 1

    # 8e. Transcript dài vừa phải (~1.500 từ) chạy tốt bằng RapidFuzz mà không tạo ma trận lớn
    long_edit = " ".join(f"từ{i % 97}" for i in range(1500))
    long_orig = " ".join(
        f"từ{i % 97}" if i % 150 != 0 else "từ_sai" for i in range(1500)
    )
    long_metrics = compute_pair_metrics(original_text=long_orig, edited_text=long_edit)
    assert long_metrics["pair_wer_proxy"] == pytest.approx(10 / 1500)


def test_validators_privacy_sentinels_and_programming_bug_propagation(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """9. Kiểm định Pydantic (NaN/Inf/âm/ngoài miền/nửa cặp, proxy > 1 hợp lệ), bảo mật log và bug thật."""
    # Validator từ chối NaN, Inf, âm, >1 cho ratio/similarity, <=0 cho length_ratio, nửa cặp
    with pytest.raises(ValidationError):
        TranscriptQualityMetrics(char_count=-1, word_count=0)
    with pytest.raises(ValidationError):
        TranscriptQualityMetrics(
            char_count=3, word_count=1, word_repetition_ratio=float("nan")
        )
    with pytest.raises(ValidationError):
        TranscriptQualityMetrics(
            char_count=3, word_count=1, non_vietnamese_char_ratio=1.1
        )
    with pytest.raises(ValidationError):
        PairQualityMetrics(
            pair_char_similarity=0.5,
            pair_cer_proxy=None,
            pair_wer_proxy=None,
            pair_length_ratio=None,
        )
    with pytest.raises(ValidationError):
        PairQualityMetrics(
            pair_char_similarity=0.5,
            pair_cer_proxy=float("inf"),
            pair_wer_proxy=0.2,
            pair_length_ratio=1.0,
        )
    with pytest.raises(ValidationError):
        PairQualityMetrics(
            pair_char_similarity=0.5,
            pair_cer_proxy=0.1,
            pair_wer_proxy=0.2,
            pair_length_ratio=0.0,
        )

    # Proxy > 1.0 hợp lệ
    valid_high_proxy = PairQualityMetrics(
        pair_char_similarity=0.33,
        pair_cer_proxy=4.0,
        pair_wer_proxy=2.0,
        pair_length_ratio=5.0,
    )
    assert valid_high_proxy.pair_cer_proxy == 4.0

    # QualityDiagnostics bắt sai lệch tổng nhóm
    with pytest.raises(ValidationError):
        QualityDiagnostics(
            total_records=5,
            both_usable_count=1,
            original_only_count=1,
            edited_only_count=1,
            neither_usable_count=1,
            paired_metrics_count=1,
        )

    # Privacy sentinel ở lỗi hợp đồng
    cfg = PreprocessingConfig()
    sentinel_title = "SECRET_STEP5_TITLE_881"
    sentinel_key = "eeeebbbbccccddddeeee0001"
    sentinel_body = "SECRET_STEP5_BODY_882"
    bad_rec = NormalizedRecord.model_construct(
        line_number=17,
        local_key=sentinel_key,
        record_id=make_record_id(sentinel_key),
        title_raw=sentinel_title,
        title_normalized=sentinel_title,
        existing_category="Thời sự",
        existing_category_reason="extracted",
        original_file=FileVerificationState(
            collector_status="ok",
            relative_path=f"original/{sentinel_key}.docx",
            manifest_bytes=128,
            manifest_sha256="a" * 64,
            file_exists=True,
            actual_bytes=128,
            sha256_checked=True,
            integrity_passed=True,
            extraction_succeeded=False,
            error_code="corrupt_zip",
        ),
        edited_file=FileVerificationState(
            collector_status="missing", extraction_succeeded=None
        ),
        audio_file=FileVerificationState(
            collector_status="missing", extraction_succeeded=None
        ),
        original_raw_text=sentinel_body,
        original_basic_text=sentinel_body,
        original_effective_basic_text=None,
        edited_raw_text=None,
        edited_basic_text=None,
        edited_effective_basic_text=None,
        original_outcome="corrupt",
        edited_outcome="skipped",
        original_skip_reason=None,
        edited_skip_reason="missing_in_manifest",
        quality_flags=[QualityFlag.CORRUPT_ORIGINAL_DOCX],
    )
    with caplog.at_level(logging.WARNING, logger="vov_data_preprocessing.quality"):
        try:
            assess_record_quality(bad_rec, cfg)
            pytest.fail("Expected QualityContractError")
        except QualityContractError as exc:
            tb_text = "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            )
            for secret in (sentinel_title, sentinel_key, sentinel_body):
                assert secret not in str(exc)
                assert secret not in tb_text

    joined_logs = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (sentinel_title, sentinel_key, sentinel_body):
        assert secret not in joined_logs

    # Đảm bảo QualityAssessmentResult giữ model_construct=False & validator bình thường
    assert isinstance(
        QualityAssessmentResult(
            manifest_status="ok",
            manifest_completion_status="official_complete",
            is_trial_run=False,
            skip_sha256_used=False,
            is_official_eligible=True,
            requires_reverification=False,
            source_manifest_sha256="c" * 64,
            records=[],
            diagnostics=QualityDiagnostics(),
        ),
        QualityAssessmentResult,
    )

    # Lỗi lập trình mô phỏng phải nổi lên thay vì bị nuốt
    def _simulated_bug(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise RuntimeError("Simulated programming bug in quality metrics")

    monkeypatch.setattr(quality, "compute_transcript_metrics", _simulated_bug)
    ok_rec = _make_normalized_record(
        "cccc00000000000000000001",
        original_raw_text="Văn bản mẫu hợp lệ.",
        original_basic_text="Văn bản mẫu hợp lệ.",
        original_succeeded=True,
    )
    with pytest.raises(RuntimeError, match="Simulated programming bug in quality"):
        assess_record_quality(ok_rec, cfg)
