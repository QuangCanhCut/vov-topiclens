"""Phát hiện và gom cụm trùng lặp chính xác & gần đúng (Dự kiến: Bước 6).

Quy trình thuật toán:
  Exact SHA-256 -> MinHash LSH (`datasketch`) -> Xác minh RapidFuzz
  (`fuzz.ratio(a, b) / 100.0 >= near_dup_verify_ratio`) -> Union-Find (bắc cầu) ->
  Gán `duplicate_cluster_id` tất định theo thứ tự `min(local_key)`.

Các bất biến bắt buộc:
- Văn bản đại diện để gom cụm: ưu tiên `original_text` hợp lệ, dùng `edited_text` nếu thiếu `original`.
- Bản ghi không có văn bản sử dụng được phải cô lập thành cụm riêng:
  `dedup_source_variant="none"`, `exact_text_hash=None`, `duplicate_cluster_size=1`,
  `duplicate_match_type="unique"` (tuyệt đối không gom các bản ghi rỗng vào cùng một cụm).
- Quy tắc gán `duplicate_match_type` ở cấp cụm:
  - `unique`: cụm chỉ có 1 bản ghi.
  - `exact`: cụm có >= 2 bản ghi cùng chung một `exact_text_hash`.
  - `near`: cụm có >= 2 bản ghi nhưng chứa nhiều `exact_text_hash` khác nhau.
"""

from __future__ import annotations

from dataclasses import dataclass

from vov_data_preprocessing.config import DeduplicationConfig, NormalizationConfig
from vov_data_preprocessing.schemas import DedupSourceVariant, DuplicateMatchType


@dataclass(frozen=True)
class ClusterAssignment:
    """Kết quả gán cụm trùng lặp tất định cho một `local_key`."""

    duplicate_cluster_id: str
    duplicate_cluster_size: int
    duplicate_match_type: DuplicateMatchType
    dedup_source_variant: DedupSourceVariant
    exact_text_hash: str | None


def compute_exact_text_hash(normalized_exact_text: str) -> str:
    """Tính mã băm SHA-256 (hex chữ thường) cho văn bản đã chuẩn hóa exact dedup."""
    raise NotImplementedError("Planned for Phase 02 Step 6.")


def assign_duplicate_clusters(
    records_texts: list[tuple[str, str | None, str | None]],
    *,
    dedup_cfg: DeduplicationConfig,
    norm_cfg: NormalizationConfig,
    seed: int = 42,
) -> dict[str, ClusterAssignment]:
    """Gom cụm trùng lặp chính xác/gần đúng và gán `duplicate_cluster_id` bất biến theo thứ tự input."""
    raise NotImplementedError("Planned for Phase 02 Step 6.")
