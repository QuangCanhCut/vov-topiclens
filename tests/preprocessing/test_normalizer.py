"""Bộ kiểm thử dự kiến cho `vov_data_preprocessing.normalizer` (Giai đoạn 02 — Bước 4).

Các kịch bản kiểm thử sẽ triển khai:
- `normalize_display_text`: chuẩn hóa NFD -> NFC, dọn ký tự điều khiển/zero-width và dấu xuống dòng
  nhưng giữ nguyên chữ hoa/thường và lỗi ASR thực tế.
- `normalize_for_exact_dedup`: NFC + viết thường + gom khoảng trắng, giữ nguyên dấu câu.
- `normalize_for_near_dedup`: tùy chọn lược dấu câu trên văn bản đã chuẩn hóa.
"""
