"""Chuẩn hóa Unicode NFC và làm sạch văn bản tiếng Việt theo 3 mức (Dự kiến: Bước 4).

Nhiệm vụ của file này tách rõ 3 mục đích xử lý:
1. `normalize_display_text`: Chuẩn hóa Unicode NFC, thống nhất dấu xuống dòng, loại bỏ
   ký tự điều khiển / zero-width và khoảng trắng thừa. Tuyệt đối GIỮ NGUYÊN chữ hoa/thường,
   dấu câu và lỗi nhận dạng ASR thực tế trên `original_text` (không tự ý sửa chính tả).
2. `normalize_for_exact_dedup`: Chuẩn hóa NFC + viết thường + gom khoảng trắng, vẫn
   GIỮ NGUYÊN dấu câu để tính mã băm trùng lặp chính xác (`exact_text_hash`).
3. `normalize_for_near_dedup`: Chuẩn hóa phục vụ MinHash LSH và so khớp `rapidfuzz`,
   hỗ trợ cấu hình lược bỏ dấu câu riêng (`strip_punctuation_for_near_dedup`).

Đầu vào dự kiến: Chuỗi văn bản thô hoặc văn bản hiển thị.
Đầu ra dự kiến: Chuỗi văn bản đã chuẩn hóa đúng theo từng mục đích.
"""

from __future__ import annotations


def normalize_display_text(text: str) -> str:
    """Chuẩn hóa Unicode NFC và khoảng trắng/ký tự điều khiển nhưng giữ nguyên lỗi ASR."""
    raise NotImplementedError("Planned for Phase 02 Step 4.")


def normalize_for_exact_dedup(text: str) -> str:
    """Chuẩn hóa văn bản cho khử trùng lặp chính xác (NFC, viết thường, gom khoảng trắng, giữ dấu câu)."""
    raise NotImplementedError("Planned for Phase 02 Step 4.")


def normalize_for_near_dedup(text: str, *, strip_punctuation: bool = True) -> str:
    """Chuẩn hóa văn bản cho khử trùng lặp gần đúng (tùy chọn lược dấu câu)."""
    raise NotImplementedError("Planned for Phase 02 Step 4.")
