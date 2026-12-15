"""Trích xuất văn bản từ tệp DOCX và phát hiện tệp hỏng/rỗng (Dự kiến: Bước 3).

Nhiệm vụ của file này:
- Dùng `python-docx` đọc sạch văn bản từ cả đoạn văn (`paragraphs`) lẫn bảng (`tables`)
  theo đúng thứ tự xuất hiện trong thân tài liệu, không sửa đổi tệp `.docx` gốc.
- Loại bỏ văn bản bị nhân đôi do ô gộp (merged cells) trong bảng.
- Bắt tường minh các lỗi tệp ZIP hỏng (`BadZipFile`), lỗi phân tích XML, lỗi mã hóa ký tự
  hoặc tài liệu rỗng để gắn cờ `corrupt_*_docx`, `empty_*` thay vì làm sập pipeline.

Đầu vào dự kiến: Đường dẫn tới tệp `.docx` (`original` hoặc `edited`) đã kiểm tra tồn tại.
Đầu ra dự kiến: Chuỗi văn bản thô trích xuất được (hoặc trạng thái lỗi trích xuất).
"""

from __future__ import annotations

from pathlib import Path


def extract_docx_text(
    docx_path: Path,
    *,
    table_cell_separator: str = " | ",
) -> str:
    """Trích xuất văn bản từ đoạn văn và bảng trong tệp DOCX theo đúng thứ tự tài liệu."""
    raise NotImplementedError("Planned for Phase 02 Step 3.")
