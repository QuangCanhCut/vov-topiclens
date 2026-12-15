"""Bộ kiểm thử dự kiến cho `vov_data_preprocessing.quality` (Giai đoạn 02 — Bước 5).

Các kịch bản kiểm thử sẽ triển khai:
- Tách từ mức word (`word_count` tách biệt với số subword token của mô hình).
- `word_repetition_ratio` và `non_vietnamese_char_ratio` cho cả hai bản `original` và `edited`.
- Các chỉ số theo cặp (`pair_char_similarity` quy đổi 0–1, `pair_cer_proxy`, `pair_wer_proxy`,
  `pair_length_ratio`) lấy `edited` làm reference, xử lý mẫu số bằng 0 -> `None`,
  và trả về `None` khi `has_paired_transcripts=False`.
"""
