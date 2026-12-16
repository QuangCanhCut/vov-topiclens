"""Kiểm thử giao diện dòng lệnh `scripts/run_preprocessing.py` (Giai đoạn 02 — Bước 7).

Mọi lệnh CLI đều chạy trong `tmp_repo` cô lập với dữ liệu tổng hợp,
tuyệt đối không chạy trên dữ liệu thật hay `configs/preprocessing.local.yaml` trên máy.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import run_preprocessing as cli_script
from scripts.run_preprocessing import build_cli_overrides, build_parser, main
from tests.preprocessing.test_pipeline import (
    _make_docx_bytes,
    _make_manifest_line,
    _populate_ten_record_repo,
    _write_asset,
)


def _setup_subprocess_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "sub_repo"
    (repo / "configs").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    (repo / "vov_data_preprocessing").mkdir(parents=True)
    (repo / "vov_data_collector" / "data").mkdir(parents=True)
    (repo / "data" / "interim").mkdir(parents=True)
    (repo / "data" / "processed").mkdir(parents=True)
    (repo / "schemas").mkdir(parents=True)

    shutil.copy2(
        Path("configs/preprocessing.example.yaml"),
        repo / "configs" / "preprocessing.example.yaml",
    )
    shutil.copy2(
        Path("scripts/run_preprocessing.py"),
        repo / "scripts" / "run_preprocessing.py",
    )
    for py_file in Path("vov_data_preprocessing").glob("*.py"):
        shutil.copy2(py_file, repo / "vov_data_preprocessing" / py_file.name)

    _populate_ten_record_repo(repo)
    return repo


def test_cli_help_and_all_seven_flags_parsing() -> None:
    parser = build_parser()
    args_all = parser.parse_args(
        [
            "--config",
            "configs/preprocessing.example.yaml",
            "--local-config",
            "configs/custom.yaml",
            "--from-interim",
            "--skip-sha256",
            "--limit",
            "7",
            "--export-parquet",
        ]
    )
    overrides = build_cli_overrides(args_all)
    assert overrides == {
        "runtime": {"from_interim": True, "skip_sha256": True, "limit": 7},
        "output": {"export_parquet": True},
    }

    args_no_pq = parser.parse_args(["--no-parquet"])
    assert build_cli_overrides(args_no_pq) == {"output": {"export_parquet": False}}
    assert build_cli_overrides(parser.parse_args([])) == {}

    # Hai cờ Parquet loại trừ nhau -> argparse thoát mã 2
    with pytest.raises(SystemExit) as exc_sys:
        parser.parse_args(["--export-parquet", "--no-parquet"])
    assert exc_sys.value.code == 2

    proc = subprocess.run(
        [sys.executable, "scripts/run_preprocessing.py", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    for flag in (
        "--config",
        "--local-config",
        "--from-interim",
        "--skip-sha256",
        "--limit",
        "--export-parquet",
        "--no-parquet",
    ):
        assert flag in proc.stdout


def test_cli_exit_codes_precedence_and_privacy_sentinels(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli_script, "_REPO_ROOT", tmp_repo)
    base_cfg = tmp_repo / "configs" / "preprocessing.example.yaml"

    # Tạo manifest tổng hợp chứa sentinel nhạy cảm để kiểm tra không rò ra stdout/stderr khi thành công hay lỗi
    raw_dir = tmp_repo / "vov_data_collector" / "data"
    sentinel_text = "SECRET_CLI_TRANSCRIPT_8899"
    sentinel_title = "SECRET_CLI_TITLE_7744"
    sentinel_key = "SECRET_CLI_KEY_11223344"
    docx_bytes = _make_docx_bytes(
        f"{sentinel_text} đủ năm mươi ký tự để kiểm tra trích xuất và chuẩn hóa."
    )
    manifest_line = _make_manifest_line(
        sentinel_key,
        title=sentinel_title,
        files={
            "original": _write_asset(
                raw_dir, f"original/{sentinel_key}.docx", docx_bytes
            )
        },
    )
    manifest_path = raw_dir / "manifest.jsonl"
    manifest_path.write_text(manifest_line + "\n", encoding="utf-8")

    # 1. --from-interim khi chưa có cache -> exit 1, thông báo an toàn
    assert main(["--config", str(base_cfg), "--from-interim"]) == 1
    err_no_cache = capsys.readouterr().err
    assert "cache_missing" in err_no_cache
    assert str(tmp_repo) not in err_no_cache

    # 2. Chạy fresh thành công (local YAML đặt limit=5, CLI không truyền limit -> TRIAL)
    local_cfg = tmp_repo / "configs" / "preprocessing.local.yaml"
    local_cfg.write_text("runtime:\n  limit: 5\n", encoding="utf-8")
    assert main(["--config", str(base_cfg)]) == 0
    out_trial = capsys.readouterr().out
    assert "[TRIAL]" in out_trial
    assert "fresh" in out_trial
    for secret in (sentinel_text, sentinel_title, sentinel_key, str(tmp_repo)):
        assert secret not in out_trial

    # 3. --export-parquet khi thiếu pyarrow -> exit 2
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    assert main(["--config", str(base_cfg), "--export-parquet"]) == 2
    err_pq = capsys.readouterr().err
    assert "Parquet" in err_pq
    monkeypatch.undo()
    monkeypatch.setattr(cli_script, "_REPO_ROOT", tmp_repo)

    # 4. YAML lỗi cú pháp -> exit 2, không rò path/traceback
    bad_yaml = tmp_repo / "configs" / "broken.yaml"
    bad_yaml.write_text("seed: [1, 2\n", encoding="utf-8")
    assert main(["--config", str(bad_yaml)]) == 2
    err_yaml = capsys.readouterr().err
    assert "Lỗi cấu hình" in err_yaml
    assert str(tmp_repo) not in err_yaml

    # 5. Missing config -> exit 2
    assert main(["--config", str(tmp_repo / "configs" / "nope.yaml")]) == 2
    assert "Lỗi cấu hình" in capsys.readouterr().err

    # 6. --limit 0 -> exit 2
    assert main(["--config", str(base_cfg), "--limit", "0"]) == 2
    assert "Lỗi cấu hình" in capsys.readouterr().err

    # 7. Manifest lỗi -> exit 1 và không lộ dữ liệu nhạy cảm
    manifest_path.write_text(manifest_line + "\n{broken_json\n", encoding="utf-8")
    assert main(["--config", str(base_cfg), "--local-config", str(local_cfg)]) == 1
    err_manifest = capsys.readouterr().err
    assert "manifest_incomplete" in err_manifest
    assert "Traceback" not in err_manifest
    for secret in (sentinel_text, sentinel_title, sentinel_key, str(tmp_repo)):
        assert secret not in err_manifest

    # 8. Lỗi I/O hoặc UTF-8 khi đọc cấu hình -> exit 2, thông báo đã làm sạch không lộ đường dẫn
    bad_utf8_cfg = tmp_repo / "configs" / "bad_utf8.yaml"
    bad_utf8_cfg.write_bytes(b"\xff\xfe\xfd")
    assert main(["--config", str(bad_utf8_cfg)]) == 2
    err_utf8 = capsys.readouterr().err
    assert "Lỗi cấu hình" in err_utf8
    assert str(tmp_repo) not in err_utf8
    assert "Traceback" not in err_utf8

    def _raise_oserror(*_a, **_kw):
        raise OSError(f"Permission denied: {tmp_repo / 'secret.yaml'}")

    monkeypatch.setattr(cli_script, "load_config", _raise_oserror)
    assert main(["--config", str(base_cfg)]) == 2
    err_io_cfg = capsys.readouterr().err
    assert "Lỗi cấu hình" in err_io_cfg
    assert str(tmp_repo) not in err_io_cfg
    assert "Traceback" not in err_io_cfg


def test_cli_subprocess_fresh_and_from_interim_in_isolated_repo(
    tmp_path: Path,
) -> None:
    sub_repo = _setup_subprocess_repo(tmp_path)

    # 1. Subprocess fresh official run
    proc_fresh = subprocess.run(
        [
            sys.executable,
            "scripts/run_preprocessing.py",
            "--config",
            "configs/preprocessing.example.yaml",
            "--no-parquet",
        ],
        cwd=str(sub_repo),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_fresh.returncode == 0, proc_fresh.stderr
    assert "[OFFICIAL]" in proc_fresh.stdout
    assert "fresh" in proc_fresh.stdout
    assert "records=10" in proc_fresh.stdout
    assert "clusters=6" in proc_fresh.stdout
    assert "Traceback" not in proc_fresh.stderr

    processed_file = sub_repo / "data" / "processed" / "records_v1.jsonl"
    fresh_bytes = processed_file.read_bytes()

    # 2. Subprocess --from-interim official run
    proc_cache = subprocess.run(
        [
            sys.executable,
            "scripts/run_preprocessing.py",
            "--config",
            "configs/preprocessing.example.yaml",
            "--from-interim",
            "--no-parquet",
        ],
        cwd=str(sub_repo),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_cache.returncode == 0, proc_cache.stderr
    assert "[OFFICIAL]" in proc_cache.stdout
    assert "from_interim" in proc_cache.stdout
    assert processed_file.read_bytes() == fresh_bytes

    # 3. Subprocess trial run (--limit 3 --skip-sha256) không chạm official
    proc_trial = subprocess.run(
        [
            sys.executable,
            "scripts/run_preprocessing.py",
            "--limit",
            "3",
            "--skip-sha256",
        ],
        cwd=str(sub_repo),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_trial.returncode == 0, proc_trial.stderr
    assert "[TRIAL]" in proc_trial.stdout
    assert "records=3" in proc_trial.stdout
    assert processed_file.read_bytes() == fresh_bytes
    assert (sub_repo / "data" / "processed" / "trial" / "records_v1.jsonl").is_file()
