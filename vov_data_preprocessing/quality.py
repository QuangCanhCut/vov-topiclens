"""Tính chỉ số chất lượng đơn bản ghi và chỉ số so khớp cặp `original` ↔ `edited` (Dự kiến: Bước 5).

Quy ước công thức và cách xử lý:
- Cách tách từ (`word_count_*`): Đếm từ theo tách từ mức khoảng trắng/word trên văn bản
  hiển thị; KHÔNG đồng nhất với số lượng subword token của mô hình Encoder (như PhoBERT).
- `word_repetition_ratio_{original,edited}`: Tỷ lệ lặp từ/cụm từ (dấu hiệu lặp ASR) nằm trong
  [0.0, 1.0]; trả về `None` nếu `word_count == 0`.
- `non_vietnamese_char_ratio_{original,edited}`: Tỷ lệ ký tự ngoài chữ cái tiếng Việt, số
  và dấu câu chuẩn trên tổng ký tự khác khoảng trắng, nằm trong [0.0, 1.0]; trả về `None` nếu rỗng.
- Chỉ số theo cặp (`pair_*`): CHỈ tính khi cả `original` và `edited` đều dùng được
  (`has_paired_transcripts=True`); các trường hợp thiếu/rỗng một bên trả về `None`.
- `pair_char_similarity`: `rapidfuzz.fuzz.ratio(original, edited) / 100.0` (quy đổi về thang 0.0–1.0).
- `pair_cer_proxy` & `pair_wer_proxy`: Khoảng cách chỉnh sửa mức ký tự/từ lấy `edited` làm
  văn bản chuẩn (reference); trả về `None` nếu độ dài `edited` bằng 0.
- `pair_length_ratio`: `len(original_chars) / len(edited_chars)`; trả về `None` nếu mẫu số bằng 0.
"""

from __future__ import annotations

from typing import Any


def tokenize_words(text: str) -> list[str]:
    """Tách văn bản hiển thị thành danh sách từ (word-level, không phải subword token)."""
    raise NotImplementedError("Planned for Phase 02 Step 5.")


def compute_single_transcript_metrics(text: str | None) -> dict[str, Any]:
    """Tính số ký tự, số từ, tỷ lệ lặp từ và tỷ lệ ký tự ngoài tiếng Việt cho một transcript."""
    raise NotImplementedError("Planned for Phase 02 Step 5.")


def compute_pair_metrics(
    original_text: str | None,
    edited_text: str | None,
) -> dict[str, float | None]:
    """Tính độ tương đồng, xấp xỉ CER/WER (lấy `edited` làm reference) và tỷ lệ độ dài theo cặp."""
    raise NotImplementedError("Planned for Phase 02 Step 5.")
