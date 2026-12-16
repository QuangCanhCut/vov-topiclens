"""Kiểm thử đơn vị cho nạp cấu hình, an toàn đường dẫn (P0), chống xung đột và CLI cách ly."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from scripts import run_preprocessing as cli_script
from scripts.run_preprocessing import build_cli_overrides, build_parser, main
from vov_data_preprocessing.config import (
    DEFAULT_CONFIG_PATH,
    is_reserved_lock_filename,
    load_config,
    normalize_artifact_alias,
)
from vov_data_preprocessing.exporter import resolve_output_targets


def test_load_example_config_defaults(tmp_repo: Path) -> None:
    """Kiểm tra tệp cấu hình mẫu nạp đúng toàn bộ siêu tham số baseline đã chốt."""
    cfg = load_config(
        tmp_repo / "configs" / "preprocessing.example.yaml", repo_root=tmp_repo
    )

    assert cfg.seed == 42
    assert cfg.existing_category.enabled is False
    assert cfg.existing_category.cell_index is None
    assert cfg.existing_category.line_index is None
    assert cfg.quality.min_char_length == 50
    assert cfg.deduplication.shingle_size == 5
    assert cfg.deduplication.num_perm == 128
    assert cfg.deduplication.near_dup_lsh_threshold == 0.75
    assert cfg.deduplication.near_dup_verify_ratio == 0.85
    assert cfg.output.export_jsonl is True
    assert cfg.output.export_parquet is False
    assert cfg.is_trial_run is False
    assert cfg.active_interim_dir == Path("data/interim")
    assert cfg.active_processed_dir == Path("data/processed")


def test_config_priority_cli_over_local_over_example(tmp_repo: Path) -> None:
    """Kiểm tra thứ tự ưu tiên ghi đè bắt buộc: Cờ CLI > local YAML > example YAML."""
    local_cfg_path = tmp_repo / "configs" / "preprocessing.local.yaml"
    local_cfg_path.write_text(
        (
            "existing_category:\n"
            "  enabled: true\n"
            "  cell_index: 1\n"
            "  line_index: 1\n"
            "quality:\n"
            "  min_char_length: 80\n"
            "runtime:\n"
            "  limit: 25\n"
        ),
        encoding="utf-8",
    )

    cfg = load_config(
        config_path=tmp_repo / "configs" / "preprocessing.example.yaml",
        local_config_path=local_cfg_path,
        cli_overrides={"runtime": {"limit": 10}, "quality": {"min_char_length": 100}},
        repo_root=tmp_repo,
    )

    assert cfg.existing_category.enabled is True
    assert cfg.existing_category.cell_index == 1
    assert cfg.existing_category.line_index == 1
    assert cfg.quality.min_char_length == 100
    assert cfg.runtime.limit == 10
    assert cfg.seed == 42


def test_config_auto_discover_local_when_enabled(tmp_repo: Path) -> None:
    """Kiểm tra cơ chế tự tìm `preprocessing.local.yaml` cạnh file gốc khi bật `auto_discover_local`."""
    base_path = tmp_repo / "configs" / "preprocessing.example.yaml"
    local_path = tmp_repo / "configs" / "preprocessing.local.yaml"
    local_path.write_text("seed: 99\n", encoding="utf-8")

    cfg_without_auto = load_config(
        base_path, auto_discover_local=False, repo_root=tmp_repo
    )
    cfg_with_auto = load_config(base_path, auto_discover_local=True, repo_root=tmp_repo)

    assert cfg_without_auto.seed == 42
    assert cfg_with_auto.seed == 99


def test_trial_run_isolates_output_directories(tmp_repo: Path) -> None:
    """Kiểm tra `--limit` và `--skip-sha256` tự tách đầu ra sang thư mục `trial/`."""
    base_path = tmp_repo / "configs" / "preprocessing.example.yaml"

    cfg_limit = load_config(
        base_path, cli_overrides={"runtime": {"limit": 5}}, repo_root=tmp_repo
    )
    assert cfg_limit.is_trial_run is True
    assert cfg_limit.active_interim_dir == Path("data/interim/trial")
    assert cfg_limit.active_processed_dir == Path("data/processed/trial")

    cfg_skip = load_config(
        base_path, cli_overrides={"runtime": {"skip_sha256": True}}, repo_root=tmp_repo
    )
    assert cfg_skip.is_trial_run is True
    assert cfg_skip.active_interim_dir == Path("data/interim/trial")
    assert cfg_skip.active_processed_dir == Path("data/processed/trial")


def test_config_rejects_invalid_thresholds_and_fields(tmp_repo: Path) -> None:
    """Kiểm tra hệ thống từ chối ngưỡng sai, thiếu `cell_index`, khóa lạ và file không tồn tại."""
    base_path = tmp_repo / "configs" / "preprocessing.example.yaml"

    with pytest.raises(ValidationError, match="cell_index"):
        load_config(
            base_path,
            cli_overrides={"existing_category": {"enabled": True, "cell_index": None}},
            repo_root=tmp_repo,
        )

    with pytest.raises(ValidationError, match="near_dup_verify_ratio"):
        load_config(
            base_path,
            cli_overrides={"deduplication": {"near_dup_verify_ratio": 85.0}},
            repo_root=tmp_repo,
        )

    with pytest.raises(ValidationError, match="min_char_length"):
        load_config(
            base_path,
            cli_overrides={"quality": {"min_char_length": 0}},
            repo_root=tmp_repo,
        )

    with pytest.raises(ValidationError, match="limit"):
        load_config(
            base_path,
            cli_overrides={"runtime": {"limit": 0}},
            repo_root=tmp_repo,
        )

    with pytest.raises(ValidationError, match="export_jsonl"):
        load_config(
            base_path,
            cli_overrides={"output": {"export_jsonl": False, "export_parquet": False}},
            repo_root=tmp_repo,
        )

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        load_config(
            base_path,
            cli_overrides={"unexpected_section": {"foo": "bar"}},
            repo_root=tmp_repo,
        )

    with pytest.raises(FileNotFoundError):
        load_config(
            base_path,
            local_config_path=tmp_repo / "configs" / "does_not_exist.yaml",
            repo_root=tmp_repo,
        )


def test_p0_path_validation_blocks_collector_raw_prefix_and_windows_escapes(
    tmp_repo: Path,
) -> None:
    """P0.1: Cấm tuyệt đối output trỏ vào collector, raw_data_dir, ngoài phạm vi hoặc đường dẫn Windows/UNC."""
    base_path = tmp_repo / "configs" / "preprocessing.example.yaml"

    # Cấm đưa processed_dir hoặc interim_dir vào vov_data_collector/data
    with pytest.raises(ValidationError, match="vov_data_collector"):
        load_config(
            base_path,
            cli_overrides={"paths": {"processed_dir": "vov_data_collector/data"}},
            repo_root=tmp_repo,
        )
    with pytest.raises(ValidationError, match="vov_data_collector"):
        load_config(
            base_path,
            cli_overrides={"paths": {"interim_dir": "vov_data_collector/data/sub"}},
            repo_root=tmp_repo,
        )

    # Không dùng string startswith: data/processed_extra và data/interim_extra phải bị từ chối
    with pytest.raises(ValidationError, match="must resolve within"):
        load_config(
            base_path,
            cli_overrides={"paths": {"processed_dir": "data/processed_extra"}},
            repo_root=tmp_repo,
        )
    with pytest.raises(ValidationError, match="must resolve within"):
        load_config(
            base_path,
            cli_overrides={"paths": {"interim_dir": "data/interim_extra"}},
            repo_root=tmp_repo,
        )

    # Cấm hoán đổi thư mục interim sang processed và ngược lại
    with pytest.raises(ValidationError, match="must resolve within"):
        load_config(
            base_path,
            cli_overrides={"paths": {"interim_dir": "data/processed/sub"}},
            repo_root=tmp_repo,
        )

    # Cấm đường dẫn tuyệt đối Windows, UNC, dấu gạch chéo đầu và '..'
    for bad_path in (
        "../outside",
        "data/processed/../../outside",
        "C:/temp/processed",
        "C:\\temp\\processed",
        "\\\\server\\share\\processed",
        "//server/share/processed",
        "/data/processed",
    ):
        with pytest.raises(ValidationError):
            load_config(
                base_path,
                cli_overrides={"paths": {"processed_dir": bad_path}},
                repo_root=tmp_repo,
            )

    # Cấm raw_data_dir chồng lấn lên thư mục đầu ra
    with pytest.raises(ValidationError, match="overlap"):
        load_config(
            base_path,
            cli_overrides={"paths": {"raw_data_dir": "data/processed"}},
            repo_root=tmp_repo,
        )


def test_p0_path_validation_blocks_symlink_escape_from_allowed_output_dir(
    tmp_repo: Path,
    make_dir_link,
) -> None:
    """P0.1: Chặn symlink / NTFS junction bên trong `data/processed/` trỏ ra ngoài hoặc vào collector."""
    base_path = tmp_repo / "configs" / "preprocessing.example.yaml"
    escape_link = tmp_repo / "data" / "processed" / "escape_to_collector"
    make_dir_link(escape_link, tmp_repo / "vov_data_collector" / "data")

    with pytest.raises(ValidationError, match="vov_data_collector"):
        load_config(
            base_path,
            cli_overrides={
                "paths": {"processed_dir": "data/processed/escape_to_collector"}
            },
            repo_root=tmp_repo,
        )

    outside_dir = tmp_repo.parent / "outside_workspace"
    outside_dir.mkdir(exist_ok=True)
    outside_link = tmp_repo / "data" / "interim" / "escape_outside"
    make_dir_link(outside_link, outside_dir)

    with pytest.raises(ValidationError, match="must resolve within"):
        load_config(
            base_path,
            cli_overrides={"paths": {"interim_dir": "data/interim/escape_outside"}},
            repo_root=tmp_repo,
        )


def test_p0_output_conflict_validation_rejects_collisions_and_keeps_defaults_valid(
    tmp_repo: Path,
) -> None:
    """P0.2: Từ chối xung đột giữa official vs trial hoặc trùng tên tệp; giữ hợp lệ mặc định."""
    base_path = tmp_repo / "configs" / "preprocessing.example.yaml"

    # Cấu hình mặc định (data/processed và data/processed/trial) vẫn hợp lệ dù có quan hệ cha/con
    default_cfg = load_config(base_path, repo_root=tmp_repo)
    assert default_cfg.paths.processed_dir == "data/processed"
    assert default_cfg.paths.trial_processed_dir == "data/processed/trial"

    # processed_dir trùng trial_processed_dir (kể cả viết khác dạng như ./ hoặc \)
    with pytest.raises(ValidationError, match="distinct directories"):
        load_config(
            base_path,
            cli_overrides={
                "paths": {
                    "processed_dir": "data/processed",
                    "trial_processed_dir": "data/processed/.",
                }
            },
            repo_root=tmp_repo,
        )

    # interim_dir trùng trial_interim_dir
    with pytest.raises(ValidationError, match="distinct directories"):
        load_config(
            base_path,
            cli_overrides={
                "paths": {
                    "interim_dir": "data/interim/custom",
                    "trial_interim_dir": "data/interim/custom",
                }
            },
            repo_root=tmp_repo,
        )

    # processed_filename trùng summary_filename
    with pytest.raises(ValidationError, match="must not be identical"):
        load_config(
            base_path,
            cli_overrides={
                "output": {
                    "processed_filename": "shared_output.json",
                    "summary_filename": "shared_output.json",
                }
            },
            repo_root=tmp_repo,
        )

    # Artifact đích trùng đúng thư mục trial_interim_dir
    with pytest.raises(ValidationError, match="collides"):
        load_config(
            base_path,
            cli_overrides={
                "paths": {
                    "interim_dir": "data/interim",
                    "trial_interim_dir": "data/interim/trial",
                },
                "output": {"interim_filename": "trial"},
            },
            repo_root=tmp_repo,
        )


def test_safe_snapshot_excludes_sensitive_paths_and_indices(tmp_repo: Path) -> None:
    """Kiểm tra `SafeConfigSnapshot` không để lộ đường dẫn máy hay chỉ số `visible_cells`."""
    cfg = load_config(
        tmp_repo / "configs" / "preprocessing.example.yaml",
        cli_overrides={
            "existing_category": {"enabled": True, "cell_index": 1, "line_index": 1}
        },
        repo_root=tmp_repo,
    )
    snapshot = cfg.to_safe_snapshot()
    dumped = snapshot.model_dump()

    assert snapshot.existing_category_enabled is True
    assert "cell_index" not in dumped
    assert "line_index" not in dumped
    assert "raw_data_dir" not in dumped


def test_cli_isolated_with_tmp_repo_and_parquet_override(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Kiểm tra CLI trong `tmp_repo` cô lập khỏi `preprocessing.local.yaml` và tách khỏi trạng thái cài PyArrow."""
    monkeypatch.setattr(cli_script, "_REPO_ROOT", tmp_repo)
    (tmp_repo / "vov_data_collector" / "data" / "manifest.jsonl").write_text(
        "", encoding="utf-8"
    )
    base_cfg = tmp_repo / "configs" / "preprocessing.example.yaml"
    local_cfg = tmp_repo / "configs" / "preprocessing.local.yaml"
    local_cfg.write_text("output:\n  export_parquet: true\n", encoding="utf-8")

    # Tách kiểm tra precedence + thiếu pyarrow bằng monkeypatch có phạm vi riêng
    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "pyarrow", None)
        code_keep_yaml = main(["--config", str(base_cfg)])
        err_keep_yaml = capsys.readouterr().err
        assert code_keep_yaml == 2
        assert "Parquet" in err_keep_yaml

        # Truyền --no-parquet -> ghi đè thành False -> không yêu cầu PyArrow -> thoát mã 0
        code_override = main(["--config", str(base_cfg), "--no-parquet"])
        out_override = capsys.readouterr().out
        assert code_override == 0
        assert "OFFICIAL" in out_override
        assert (tmp_repo / "data" / "processed" / "records_v1.jsonl").is_file()


def test_cli_isolated_parquet_yaml_succeeds_when_pyarrow_installed(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Khi PyArrow đã được cài và YAML bật `export_parquet: true`, CLI không ghi đè phải thoát mã 0."""
    pytest.importorskip("pyarrow")
    monkeypatch.setattr(cli_script, "_REPO_ROOT", tmp_repo)
    (tmp_repo / "vov_data_collector" / "data" / "manifest.jsonl").write_text(
        "", encoding="utf-8"
    )
    base_cfg = tmp_repo / "configs" / "preprocessing.example.yaml"
    local_cfg = tmp_repo / "configs" / "preprocessing.local.yaml"
    local_cfg.write_text("output:\n  export_parquet: true\n", encoding="utf-8")

    code = main(["--config", str(base_cfg)])
    out = capsys.readouterr().out
    assert code == 0
    assert "OFFICIAL" in out
    assert (tmp_repo / "data" / "processed" / "records_v1.parquet").is_file()


def test_p0_reserved_lock_filename_and_windows_aliases_rejected(
    tmp_repo: Path,
) -> None:
    """P0: Tên khóa dành riêng `.preprocessing.lock` và alias Windows bị từ chối ở mọi trường output."""
    base_path = tmp_repo / "configs" / "preprocessing.example.yaml"
    for field_name in ("interim_filename", "processed_filename", "summary_filename"):
        for bad_name in (
            ".preprocessing.lock",
            ".PREPROCESSING.LOCK",
            ".preprocessing.lock.",
        ):
            with pytest.raises(ValidationError):
                load_config(
                    base_path,
                    cli_overrides={"output": {field_name: bad_name}},
                    repo_root=tmp_repo,
                )

    # Alias hoa/thường hoặc dấu chấm cuối trùng basename trong cùng SummaryReport
    with pytest.raises(ValidationError, match="distinct"):
        load_config(
            base_path,
            cli_overrides={
                "output": {
                    "processed_filename": "Shared_Output.JSONL",
                    "interim_filename": "shared_output.jsonl.",
                }
            },
            repo_root=tmp_repo,
        )


@pytest.mark.parametrize(
    "lock_variant",
    [
        ".preprocessing.lock",
        ".PREPROCESSING.LOCK",
        ".PreProcessing.Lock",
        ".preprocessing.lock.",
        ".PREPROCESSING.LOCK.",
    ],
)
def test_p2_cross_platform_reserved_lock_aliases(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    lock_variant: str,
) -> None:
    """P2: Alias khóa dành riêng phải bị chặn độc lập hệ điều hành (kể cả normcase dạng POSIX)."""
    monkeypatch.setattr(os.path, "normcase", lambda s: s)
    assert is_reserved_lock_filename(lock_variant) is True
    assert normalize_artifact_alias(lock_variant) == ".preprocessing.lock"

    base_path = tmp_repo / "configs" / "preprocessing.example.yaml"
    for field_name in ("interim_filename", "processed_filename", "summary_filename"):
        with pytest.raises(ValidationError):
            load_config(
                base_path,
                cli_overrides={"output": {field_name: lock_variant}},
                repo_root=tmp_repo,
            )


def test_p2_cross_platform_basename_collision_and_case_preservation(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2: Chặn xung đột basename chỉ khác hoa/thường hoặc dấu chấm cuối dưới normcase POSIX; giữ tên gốc hợp lệ."""
    monkeypatch.setattr(os.path, "normcase", lambda s: s)
    base_path = tmp_repo / "configs" / "preprocessing.example.yaml"

    with pytest.raises(ValidationError, match="identical"):
        load_config(
            base_path,
            cli_overrides={
                "output": {
                    "processed_filename": "Records_V1.jsonl",
                    "summary_filename": "records_v1.jsonl",
                }
            },
            repo_root=tmp_repo,
        )

    with pytest.raises(ValidationError, match="distinct"):
        load_config(
            base_path,
            cli_overrides={
                "output": {
                    "processed_filename": "records_v1.jsonl",
                    "interim_filename": "records_v1.jsonl.",
                }
            },
            repo_root=tmp_repo,
        )

    # Tên hợp lệ có chữ hoa phải được giữ nguyên khi resolve target
    cfg_mixed = load_config(
        base_path,
        cli_overrides={"output": {"processed_filename": "Custom_Records_V1.jsonl"}},
        repo_root=tmp_repo,
    )
    targets = resolve_output_targets(cfg_mixed, repo_root=tmp_repo)
    assert targets.processed_jsonl_path is not None
    assert targets.processed_jsonl_path.name == "Custom_Records_V1.jsonl"


def test_cli_rejects_invalid_config_and_invalid_limit(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Kiểm tra CLI từ chối cấu hình vi phạm P0 hoặc `--limit <= 0` với exit code 2."""
    monkeypatch.setattr(cli_script, "_REPO_ROOT", tmp_repo)
    base_cfg = tmp_repo / "configs" / "preprocessing.example.yaml"
    bad_local = tmp_repo / "configs" / "bad.local.yaml"
    bad_local.write_text(
        "paths:\n  processed_dir: vov_data_collector/data\n", encoding="utf-8"
    )

    assert main(["--config", str(base_cfg), "--local-config", str(bad_local)]) == 2
    assert "Lỗi cấu hình" in capsys.readouterr().err

    for bad_limit in ("0", "-5"):
        assert main(["--config", str(base_cfg), "--limit", bad_limit]) == 2
        assert "Lỗi cấu hình" in capsys.readouterr().err


def test_cli_handles_trial_mode_flags_and_help(tmp_repo: Path) -> None:
    """Kiểm tra parse cờ chế độ trial (`--limit`, `--skip-sha256`) và lệnh `--help` thực tế."""
    parser = build_parser()
    args = parser.parse_args(["--limit", "3", "--skip-sha256", "--from-interim"])
    overrides = build_cli_overrides(args)
    assert overrides == {
        "runtime": {"limit": 3, "skip_sha256": True, "from_interim": True}
    }

    cfg = load_config(
        tmp_repo / "configs" / "preprocessing.example.yaml",
        cli_overrides=overrides,
        repo_root=tmp_repo,
    )
    assert cfg.is_trial_run is True
    assert cfg.active_interim_dir == Path("data/interim/trial")
    assert cfg.active_processed_dir == Path("data/processed/trial")

    proc = subprocess.run(
        [sys.executable, "scripts/run_preprocessing.py", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "--export-parquet" in proc.stdout
    assert "--no-parquet" in proc.stdout
    assert "--skip-sha256" in proc.stdout
    assert str(DEFAULT_CONFIG_PATH).replace("\\", "/") in proc.stdout.replace("\\", "/")
