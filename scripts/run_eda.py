"""Điểm vào dòng lệnh (CLI) mỏng cho Giai đoạn 03 (`vov_data_analysis`).

Luôn chạy từ thư mục gốc `VOV-TopicLens/`, ví dụ:
  .\\.venv\\Scripts\\python.exe scripts/run_eda.py --help
  .\\.venv\\Scripts\\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --validate-config

Ở Step 01, CLI chỉ hỗ trợ kiểm định cấu hình và kiểm định đầu vào đã xác minh
(`--validate-config`, `--verify-inputs`, `--dry-run`), chưa chạy module phân tích
hay xuất báo cáo chính thức.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

# Cho phép chạy trực tiếp `python scripts/run_eda.py` từ root mà không cần cài editable.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from vov_data_analysis.config import (
    DEFAULT_ANALYSIS_CONFIG_PATH,
    load_analysis_config,
)
from vov_data_analysis.loader import InputIntegrityError, load_verified_corpus


def build_parser() -> argparse.ArgumentParser:
    """Khởi tạo bộ phân tích tham số CLI cho Step 01 (chỉ kiểm tra cấu hình/đầu vào)."""
    parser = argparse.ArgumentParser(
        description=(
            "CLI phân tích khám phá dữ liệu Giai đoạn 03 (Step 01) — VOV-TopicLens. "
            "Yêu cầu chọn đúng một chế độ: --validate-config, --verify-inputs hoặc --dry-run."
        )
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_ANALYSIS_CONFIG_PATH,
        help="Đường dẫn tệp YAML cấu hình gốc (mặc định: configs/analysis.example.yaml).",
    )
    parser.add_argument(
        "--local-config",
        type=Path,
        default=None,
        help="Đường dẫn tệp YAML ghi đè cục bộ (chỉ nạp khi truyền rõ).",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=None,
        help="Ghi đè thư mục xuất báo cáo (bắt buộc nằm trong phạm vi artifacts/reports/).",
    )
    parser.add_argument(
        "--allow-trial-input",
        action="store_true",
        default=False,
        help="Cho phép kiểm định đầu vào gắn cờ is_trial_run=True từ Giai đoạn 02.",
    )
    parser.add_argument(
        "--validate-config",
        action="store_true",
        default=False,
        help="Chỉ kiểm định YAML và an toàn đường dẫn, không đọc artifact dữ liệu.",
    )
    parser.add_argument(
        "--verify-inputs",
        action="store_true",
        default=False,
        help="Kiểm định toàn vẹn đầu ra Phase 02 qua loader và in thống kê tối thiểu.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Thực hiện kiểm định cấu hình và đầu vào rồi in kế hoạch chạy, không ghi đĩa.",
    )
    return parser


def build_cli_overrides(args: argparse.Namespace) -> dict[str, Any]:
    """Chuyển các cờ CLI thành từ điển ghi đè cấu hình."""
    overrides: dict[str, Any] = {}
    if args.output_dir is not None:
        overrides["paths"] = {"output_dir": args.output_dir}
    return overrides


def main(argv: list[str] | None = None, *, repo_root: Path | None = None) -> int:
    """Điều phối CLI Step 01 và ánh xạ mã thoát (`0` thành công, `1` đầu vào, `2` cấu hình/CLI)."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        if exc.code in (None, 0):
            return 0
        return int(exc.code) if isinstance(exc.code, int) else 2

    selected_modes = [
        name
        for name, enabled in (
            ("--validate-config", args.validate_config),
            ("--verify-inputs", args.verify_inputs),
            ("--dry-run", args.dry_run),
        )
        if enabled
    ]
    if len(selected_modes) != 1:
        print(
            "Lỗi CLI: Step 01 yêu cầu chọn đúng một chế độ trong "
            "{--validate-config, --verify-inputs, --dry-run}.",
            file=sys.stderr,
        )
        parser.print_usage(sys.stderr)
        return 2

    effective_root = _REPO_ROOT if repo_root is None else Path(repo_root)
    cli_overrides = build_cli_overrides(args)

    try:
        config = load_analysis_config(
            config_path=args.config,
            local_config_path=args.local_config,
            cli_overrides=cli_overrides,
            auto_discover_local=False,
            repo_root=effective_root,
        )
    except FileNotFoundError:
        print(
            "Lỗi cấu hình: không tìm thấy tệp cấu hình được chỉ định.",
            file=sys.stderr,
        )
        return 2
    except yaml.YAMLError:
        print(
            "Lỗi cấu hình: tệp YAML cấu hình không đúng cú pháp.",
            file=sys.stderr,
        )
        return 2
    except (ValueError, TypeError, ValidationError, OSError, UnicodeDecodeError):
        print(
            "Lỗi cấu hình: cấu hình hoặc đường dẫn đầu ra không hợp lệ.",
            file=sys.stderr,
        )
        return 2

    enabled_modules = config.enabled_modules.enabled_names()
    if args.validate_config:
        print(
            f"[VALIDATE-CONFIG] Cấu hình hợp lệ: seed={config.seed}, "
            f"modules={len(enabled_modules)}, output_dir={config.paths.output_dir}"
        )
        return 0

    try:
        corpus = load_verified_corpus(
            config,
            repo_root=effective_root,
            allow_trial_input=bool(args.allow_trial_input),
        )
    except InputIntegrityError as exc:
        print(f"Lỗi toàn vẹn đầu vào: {exc}", file=sys.stderr)
        return exc.exit_code

    cluster_count = corpus.summary_report.deduplication.total_clusters
    if args.verify_inputs:
        print(
            f"[VERIFY-INPUTS] Đầu vào Phase 02 hợp lệ: "
            f"records={len(corpus.records)}, clusters={cluster_count}, "
            f"schema_version={corpus.input_fingerprints.phase02_schema_version}, "
            f"trial={corpus.input_fingerprints.is_trial_input}"
        )
        return 0

    # Chế độ --dry-run: chỉ in kế hoạch kiểm định, tuyệt đối không tạo thư mục hay tệp báo cáo.
    module_list = ", ".join(enabled_modules)
    print(
        f"[DRY-RUN] Kiểm định cấu hình & đầu vào thành công: "
        f"records={len(corpus.records)}, clusters={cluster_count}, "
        f"planned_modules=[{module_list}], output_dir={config.paths.output_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
