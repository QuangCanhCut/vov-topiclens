"""Bộ kiểm thử dự kiến cho `vov_data_preprocessing.docx_extractor` (Giai đoạn 02 — Bước 3).

Các kịch bản kiểm thử sẽ triển khai (tạo `.docx` tổng hợp trong `tmp_path`):
- Trích xuất cả đoạn văn và bảng đúng thứ tự xuất hiện trong thân tài liệu.
- Loại bỏ văn bản lặp do ô gộp (merged cells) trong bảng.
- Bắt tường minh tệp ZIP hỏng, XML sai cấu trúc và tài liệu rỗng.
"""
