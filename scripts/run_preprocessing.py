"""Điểm vào dòng lệnh (CLI) mỏng để chạy tiền xử lý Giai đoạn 02 (`vov_data_preprocessing`).

Luôn chạy từ thư mục gốc `VOV-TopicLens/`, ví dụ:
  .\\.venv\\Scripts\\python.exe scripts/run_preprocessing.py --help
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

# Cho phép chạy trực tiếp `python scripts/run_preprocessing.py` từ root mà không cần cài package dạng editable.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from vov_data_preprocessing.config import DEFAULT_CONFIG_PATH, load_config


def build_parser() -> argparse.ArgumentParser:
    """Khởi tạo bộ phân tích tham số CLI cho pipeline tiền xử lý Giai đoạn 02."""
    parser = argparse.ArgumentParser(
        description=(
            "CLI tiền xử lý dữ liệu Giai đoạn 02 — VOV-TopicLens "
            "(Hiện ở Bước 1: đã sẵn sàng nạp/kiểm định cấu hình; pipeline Bước 2–7 đang lên khung)."
        )
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Đường dẫn tệp YAML cấu hình gốc (mặc định: configs/preprocessing.example.yaml).",
    )
    parser.add_argument(
        "--local-config",
        type=Path,
        default=None,
        help="Đường dẫn tệp YAML ghi đè cục bộ (tự tìm configs/preprocessing.local.yaml nếu bỏ trống).",
    )
    parser.add_argument(
        "--from-interim",
        action="store_true",
        default=None,
        help="Tái sử dụng cache interim JSONL tương thích thay vì giải nén lại toàn bộ DOCX.",
    )
    parser.add_argument(
        "--skip-sha256",
        action="store_true",
        default=None,
        help="Bỏ qua kiểm tra SHA-256 để chạy thử nhanh (kết quả tách riêng vào thư mục trial).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Chỉ xử lý N bản ghi đầu để chạy thử (kết quả tách riêng vào thư mục trial).",
    )

    parquet_group = parser.add_mutually_exclusive_group()
    parquet_group.add_argument(
        "--export-parquet",
        dest="export_parquet",
        action="store_true",
        default=None,
        help="Yêu cầu xuất thêm định dạng Parquet (chưa triển khai ở Bước 1).",
    )
    parquet_group.add_argument(
        "--no-parquet",
        dest="export_parquet",
        action="store_false",
        default=None,
        help="Tắt xuất Parquet kể cả khi cấu hình YAML có bật.",
    )
    return parser


def build_cli_overrides(args: argparse.Namespace) -> dict[str, Any]:
    """Chuyển các cờ được người dùng truyền từ CLI thành từ điển ghi đè cấu hình."""
    overrides: dict[str, Any] = {}
    runtime_overrides: dict[str, Any] = {}
    output_overrides: dict[str, Any] = {}

    if args.from_interim is not None:
        runtime_overrides["from_interim"] = args.from_interim
    if args.skip_sha256 is not None:
        runtime_overrides["skip_sha256"] = args.skip_sha256
    if args.limit is not None:
        runtime_overrides["limit"] = args.limit
    if args.export_parquet is not None:
        output_overrides["export_parquet"] = args.export_parquet

    if runtime_overrides:
        overrides["runtime"] = runtime_overrides
    if output_overrides:
        overrides["output"] = output_overrides
    return overrides


def main(argv: list[str] | None = None) -> int:
    """Đọc tham số CLI, kiểm định cấu hình nhiều tầng và thông báo trạng thái Bước 1."""
    parser = build_parser()
    args = parser.parse_args(argv)

    cli_overrides = build_cli_overrides(args)
    try:
        cfg = load_config(
            config_path=args.config,
            local_config_path=args.local_config,
            cli_overrides=cli_overrides,
            auto_discover_local=True,
        )
    except (
        FileNotFoundError,
        ValueError,
        TypeError,
        ValidationError,
        yaml.YAMLError,
    ) as exc:
        print(f"Lỗi cấu hình: {exc}", file=sys.stderr)
        return 2

    if cfg.output.export_parquet:
        print(
            "Chức năng xuất Parquet (--export-parquet / output.export_parquet=true) chưa được "
            "triển khai vì các gói tùy chọn (pandas, pyarrow) chưa được cài đặt.",
            file=sys.stderr,
        )
        return 2

    print(
        "Pipeline tiền xử lý (Bước 2–7) chưa được triển khai (not implemented). "
        "Cấu hình Bước 1 đã được nạp và kiểm định hợp lệ.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
