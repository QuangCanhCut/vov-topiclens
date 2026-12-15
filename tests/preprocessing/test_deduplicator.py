"""Bộ kiểm thử dự kiến cho `vov_data_preprocessing.deduplicator` (Giai đoạn 02 — Bước 6).

Các kịch bản kiểm thử sẽ triển khai:
- Gom cụm trùng lặp chính xác (SHA-256), MinHash LSH + xác minh `rapidfuzz` (`fuzz.ratio / 100`)
  và bắc cầu bằng Union-Find.
- Chính sách chọn văn bản đại diện (ưu tiên `original`, fallback `edited`) và cô lập bản ghi
  rỗng/hỏng (`dedup_source_variant="none"`).
- Tính tất định của `duplicate_cluster_id` khi đảo ngẫu nhiên thứ tự dữ liệu đầu vào.
"""
