"""Đọc dữ liệu đầu vào chỉ đọc từ `manifest.jsonl` và kiểm định tệp trên đĩa (Dự kiến: Bước 2).

Nhiệm vụ của file này:
- Đọc `vov_data_collector/data/manifest.jsonl` ở chế độ chỉ đọc tuyệt đối (không sửa/xóa dữ liệu gốc).
- Kiểm định từng dòng bằng `ManifestRecord` và phát hiện ngay nếu bị trùng `local_key` / `record_id`.
- Tách bạch kiểm tra tồn tại trên đĩa, dung lượng `bytes`, và mã băm SHA-256 (có hỗ trợ `--skip-sha256`
  khi chạy thử) so với trạng thái thu thập ban đầu (`ok`, `unavailable`, `error`, `missing`).
- Trích xuất an toàn trường `existing_category` từ `visible_cells` theo chỉ số cấu hình cục bộ,
  không giữ lại toàn bộ `visible_cells` hay `note` nhạy cảm.

Đầu vào dự kiến: `manifest_path: Path`, `raw_data_dir: Path`, `ExistingCategoryConfig`.
Đầu ra dự kiến: Danh sách `ManifestRecord`, `FileVerificationState` và `QualityFlag`.
"""

from __future__ import annotations

from pathlib import Path

from vov_data_preprocessing.config import ExistingCategoryConfig
from vov_data_preprocessing.schemas import (
    FileKind,
    FileVerificationState,
    ManifestFileEntry,
    ManifestRecord,
    QualityFlag,
)


def compute_file_sha256(path: Path) -> str:
    """Tính mã băm SHA-256 (chữ thường 64 ký tự hex) của tệp theo từng khối ở chế độ chỉ đọc."""
    raise NotImplementedError("Planned for Phase 02 Step 2.")


def load_manifest_records(
    manifest_path: Path,
    limit: int | None = None,
) -> tuple[list[ManifestRecord], str]:
    """Đọc `manifest.jsonl`, kiểm tra duy nhất `local_key` và trả về `(danh_sách_bản_ghi, sha256_manifest)`."""
    raise NotImplementedError("Planned for Phase 02 Step 2.")


def extract_existing_category(
    visible_cells: list[str],
    cfg: ExistingCategoryConfig,
) -> str | None:
    """Trích xuất nhãn danh mục cũ từ `visible_cells` theo cấu hình cục bộ (trả về `None` nếu tắt)."""
    raise NotImplementedError("Planned for Phase 02 Step 2.")


def verify_manifest_file(
    entry: ManifestFileEntry | None,
    kind: FileKind,
    raw_data_dir: Path,
    *,
    skip_sha256: bool = False,
) -> tuple[FileVerificationState, list[QualityFlag]]:
    """Kiểm định tồn tại trên đĩa, kích thước byte và SHA-256 cho một tệp (`original`/`edited`/`audio`)."""
    raise NotImplementedError("Planned for Phase 02 Step 2.")
