"""Điểm vào dòng lệnh (CLI) mỏng cho Giai đoạn 03 (`vov_data_analysis`).

Luôn chạy từ thư mục gốc `VOV-TopicLens/`, ví dụ:
  .\\.venv\\Scripts\\python.exe scripts/run_eda.py --help
  .\\.venv\\Scripts\\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --validate-config

Ở Step 07:
- Hỗ trợ kiểm định cấu hình/đầu vào (`--validate-config`, `--verify-inputs`, `--dry-run`).
- Bổ sung `--modules` (chỉ nhận một lần mỗi lệnh) và `--force-overwrite` kết nối vào
  `vov_data_analysis.pipeline` (đã đăng ký 6/7 module hoạt động: `corpus_stats`,
  `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis`).
- Ví dụ chạy cục bộ sau nghiệm thu (chỉ chạy khi được yêu cầu):
  .\\.venv\\Scripts\\python.exe scripts/run_eda.py --modules corpus_stats --output-dir artifacts/reports/eda_step04_corpus
  .\\.venv\\Scripts\\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --modules transcript_stats token_analysis --output-dir artifacts/reports/eda_gate3_tokens
  .\\.venv\\Scripts\\python.exe scripts/run_eda.py --modules audio_stats --output-dir artifacts/reports/eda_step06_audio
  .\\.venv\\Scripts\\python.exe scripts/run_eda.py --modules asr_analysis --output-dir artifacts/reports/eda_step07_asr
- Từ chối sớm trước I/O với mã thoát `2` khi lặp cờ `--modules`, yêu cầu `category_audit`,
  tên module sai, module chưa nối hoặc chọn đích mặc định `eda_v1` cho `partial`.
- Trả mã thoát `130` khi nhận `KeyboardInterrupt` và không in nguyên văn tham số/dữ liệu người dùng.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, NoReturn

import yaml
from pydantic import ValidationError

# Cho phép chạy trực tiếp `python scripts/run_eda.py` từ root mà không cần cài editable.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from vov_data_analysis.config import (
    DEFAULT_ANALYSIS_CONFIG_PATH,
    ConfigMigrationError,
    load_analysis_config,
)
from vov_data_analysis.loader import InputIntegrityError, load_verified_corpus
from vov_data_analysis.pipeline import (
    ACTIVE_ANALYSIS_MODULES,
    EXCLUDED_SCOPE_MODULES,
    PipelineExecutionError,
    PipelineSelectionError,
    _get_active_module_registry,
    run_eda_pipeline,
)
from vov_data_analysis.report import ReportExportError


class _SanitizedArgumentParser(argparse.ArgumentParser):
    """Bộ phân tích CLI không in lại giá trị/cờ thô của người dùng khi báo lỗi cú pháp."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._last_error_code = "invalid_cli_arguments"

    def error(self, message: str) -> NoReturn:
        if self._last_error_code == "duplicate_modules_flag":
            print(
                "Lỗi CLI [duplicate_modules_flag]: cờ --modules chỉ được truyền một lần "
                "trong mỗi lệnh; hãy truyền danh sách module sau một cờ --modules duy nhất.",
                file=sys.stderr,
            )
        else:
            print(
                "Lỗi CLI [invalid_cli_arguments]: cú pháp, cờ hoặc tham số dòng lệnh không hợp lệ.",
                file=sys.stderr,
            )
        self.print_usage(sys.stderr)
        self.exit(2)


class _SingleUseModulesAction(argparse.Action):
    """Action cho `--modules`: chỉ chấp nhận xuất hiện tối đa 1 lần trong một lệnh CLI."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        if getattr(namespace, self.dest, None) is not None:
            if isinstance(parser, _SanitizedArgumentParser):
                parser._last_error_code = "duplicate_modules_flag"
            parser.error("duplicate_modules_flag")
        parsed_values = list(values) if isinstance(values, (list, tuple)) else [values]
        setattr(namespace, self.dest, parsed_values)


def build_parser() -> argparse.ArgumentParser:
    """Khởi tạo bộ phân tích tham số CLI cho Phase 03 (tắt viết tắt cờ bất định)."""
    parser = _SanitizedArgumentParser(
        description=(
            "CLI phân tích khám phá dữ liệu Giai đoạn 03 (Step 07: corpus_stats, transcript_stats, token_analysis, audio_stats, dedup_audit, asr_analysis) — VOV-TopicLens. "
            "Chọn một chế độ: --validate-config, --verify-inputs, --dry-run hoặc thực thi --modules."
        ),
        allow_abbrev=False,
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
        help="Ghi đè thư mục xuất báo cáo (lượt partial bắt buộc dùng thư mục riêng dưới artifacts/reports/, không dùng eda_v1).",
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
        help="Kiểm định cấu hình và đầu vào một lần rồi in kế hoạch chạy, không ghi đĩa.",
    )
    parser.add_argument(
        "--modules",
        nargs="+",
        action=_SingleUseModulesAction,
        default=None,
        metavar="MODULE",
        help="Danh sách module phân tích thuộc phạm vi để chạy chế độ partial (chỉ truyền 1 lần; cấm category_audit).",
    )
    parser.add_argument(
        "--force-overwrite",
        action="store_true",
        default=False,
        help="Cho phép ghi đè thư mục kết quả partial đã có eda_manifest.json do publisher quản lý.",
    )
    return parser


def build_cli_overrides(args: argparse.Namespace) -> dict[str, Any]:
    """Chuyển các cờ CLI thành từ điển ghi đè cấu hình."""
    overrides: dict[str, Any] = {}
    if args.output_dir is not None:
        overrides["paths"] = {"output_dir": args.output_dir}
    return overrides


def main(argv: list[str] | None = None, *, repo_root: Path | None = None) -> int:
    """Điều phối CLI Phase 03 (`0` thành công, `1` lỗi thực thi/dữ liệu, `2` CLI/cấu hình, `130` Ctrl+C)."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        if exc.code in (None, 0):
            return 0
        return int(exc.code) if isinstance(exc.code, int) else 2

    read_only_modes = [
        name
        for name, enabled in (
            ("--validate-config", args.validate_config),
            ("--verify-inputs", args.verify_inputs),
            ("--dry-run", args.dry_run),
        )
        if enabled
    ]
    has_modules = args.modules is not None

    if not read_only_modes and not has_modules:
        print(
            "Lỗi CLI: yêu cầu chọn đúng một chế độ trong "
            "{--validate-config, --verify-inputs, --dry-run} hoặc truyền --modules để chạy partial.",
            file=sys.stderr,
        )
        parser.print_usage(sys.stderr)
        return 2

    if len(read_only_modes) > 1:
        print(
            "Lỗi CLI: các chế độ --validate-config, --verify-inputs và --dry-run xung đột nhau.",
            file=sys.stderr,
        )
        return 2

    if read_only_modes and has_modules:
        print(
            "Lỗi CLI: không thể kết hợp --modules với chế độ chỉ kiểm tra "
            f"{read_only_modes[0]}.",
            file=sys.stderr,
        )
        return 2

    if args.force_overwrite and (read_only_modes or not has_modules):
        print(
            "Lỗi CLI: --force-overwrite chỉ được dùng cùng chế độ thực thi --modules.",
            file=sys.stderr,
        )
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
    except ConfigMigrationError as exc:
        print(
            f"Lỗi di trú cấu hình [{exc.error_code}]: cấu hình chứa mô hình đã loại khỏi phạm vi hiện tại.",
            file=sys.stderr,
        )
        return 2
    except (ValueError, TypeError, ValidationError, OSError, UnicodeDecodeError):
        print(
            "Lỗi cấu hình: cấu hình hoặc đường dẫn đầu ra không hợp lệ.",
            file=sys.stderr,
        )
        return 2

    if args.validate_config:
        enabled_yaml_keys = config.enabled_modules.enabled_names()
        registered_runners = _get_active_module_registry()
        print(
            f"[VALIDATE-CONFIG] Cấu hình hợp lệ: seed={config.seed}, "
            f"yaml_enabled_keys={len(enabled_yaml_keys)}, "
            f"active_scope_modules={len(ACTIVE_ANALYSIS_MODULES)}, "
            f"registered_runners={len(registered_runners)}, "
            f"excluded_scope={list(EXCLUDED_SCOPE_MODULES)}, "
            f"output_dir={config.paths.output_dir}"
        )
        return 0

    if args.verify_inputs:
        try:
            corpus = load_verified_corpus(
                config,
                repo_root=effective_root,
                allow_trial_input=bool(args.allow_trial_input),
            )
        except KeyboardInterrupt:
            print(
                "Đã dừng theo tín hiệu ngắt (KeyboardInterrupt) trong khi kiểm định đầu vào.",
                file=sys.stderr,
            )
            return 130
        except InputIntegrityError as exc:
            print(f"Lỗi toàn vẹn đầu vào: [{exc.error_code}]", file=sys.stderr)
            return exc.exit_code

        cluster_count = corpus.summary_report.deduplication.total_clusters
        print(
            f"[VERIFY-INPUTS] Đầu vào Phase 02 hợp lệ: "
            f"records={len(corpus.records)}, clusters={cluster_count}, "
            f"schema_version={corpus.input_fingerprints.phase02_schema_version}, "
            f"trial={corpus.input_fingerprints.is_trial_input}"
        )
        return 0

    try:
        result = run_eda_pipeline(
            config,
            modules=args.modules,
            dry_run=bool(args.dry_run),
            report_only=False,
            allow_trial_input=bool(args.allow_trial_input),
            force_overwrite=bool(args.force_overwrite),
            repo_root=effective_root,
        )
    except KeyboardInterrupt:
        print(
            "Đã dừng theo tín hiệu ngắt (KeyboardInterrupt); đã kích hoạt dọn dẹp/khôi phục an toàn nếu cần.",
            file=sys.stderr,
        )
        return 130
    except PipelineSelectionError as exc:
        print(f"Lỗi lựa chọn pipeline: {exc}", file=sys.stderr)
        return exc.exit_code
    except InputIntegrityError as exc:
        print(f"Lỗi toàn vẹn đầu vào: [{exc.error_code}]", file=sys.stderr)
        return exc.exit_code
    except (PipelineExecutionError, ReportExportError) as exc:
        print(f"Lỗi thực thi hoặc xuất báo cáo: {exc}", file=sys.stderr)
        return exc.exit_code

    if result.mode == "dry_run" and result.dry_run_plan is not None:
        plan = result.dry_run_plan
        reg_text = (
            ", ".join(plan.registered_modules) if plan.registered_modules else "none"
        )
        plan_text = ", ".join(plan.planned_modules) if plan.planned_modules else "none"
        excl_text = ", ".join(plan.excluded_modules)
        print(
            f"[DRY-RUN] Kiểm định cấu hình & đầu vào thành công: "
            f"records={plan.record_count}, clusters={plan.cluster_count}, "
            f"active_scope_modules={len(ACTIVE_ANALYSIS_MODULES)}, "
            f"registered_runners=[{reg_text}], "
            f"planned_modules=[{plan_text}], "
            f"excluded_scope=[{excl_text}], "
            f"output_dir={plan.output_dir}"
        )
        return 0

    print(
        f"[PARTIAL-RUN] Hoàn tất xuất bộ partial: run_id={result.run_id}, "
        f"technical_status={result.technical_status.value if result.technical_status else 'none'}, "
        f"review_status={result.review_status.value if result.review_status else 'none'}, "
        f"executed={list(result.executed_modules)}, "
        f"output_dir={config.paths.output_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
