"""Điều phối toàn bộ quy trình tiền xử lý Giai đoạn 02 (Dự kiến: Bước 7).

Nhiệm vụ của file này:
- Điều phối tuần tự: đọc `manifest.jsonl` -> kiểm tra đĩa & SHA-256 -> trích xuất DOCX ->
  lưu cache `data/interim/` -> chuẩn hóa 3 mức -> tính chỉ số chất lượng & so cặp ->
  khử trùng lặp tất định -> xuất `data/processed/` và `SummaryReport`.
- Kiểm tra tính tương thích cache khi chạy `--from-interim` (đối chiếu
  `interim_schema_version`, `source_manifest_sha256` và `is_trial_run`).
- Cô lập kết quả các lần chạy thử (`--limit`, `--skip-sha256`) sang thư mục `trial/`
  để không ghi đè dữ liệu nghiệm thu chính thức.
"""

from __future__ import annotations

from vov_data_preprocessing.config import PreprocessingConfig
from vov_data_preprocessing.schemas import SummaryReport


def run_preprocessing_pipeline(config: PreprocessingConfig) -> SummaryReport:
    """Chạy toàn bộ pipeline tiền xử lý Giai đoạn 02 từ manifest gốc hoặc từ cache interim."""
    raise NotImplementedError("Planned for Phase 02 Step 7.")
