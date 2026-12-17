"""Kiểm thử đơn vị cho `__init__.py`, `config.py` và cấu hình/đường dẫn CLI Step 01."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

import vov_data_analysis.config as config_mod
from scripts import run_eda as cli_eda
from vov_data_analysis.config import AnalysisConfig, load_analysis_config


def test_package_lazy_import_is_lightweight_and_exposes_step01_api() -> None:
    """Import `vov_data_analysis` trong tiến trình mới không nạp sớm thư viện nặng."""
    code = (
        "import sys, vov_data_analysis as pkg; "
        "heavy = {'pandas', 'sklearn', 'matplotlib', 'scipy', 'seaborn', "
        "'vov_data_analysis.schemas', 'vov_data_analysis.config', 'vov_data_analysis.loader'}; "
        "loaded = heavy.intersection(sys.modules); "
        "assert not loaded, f'Eagerly loaded: {loaded}'; "
        "assert 'run_eda_pipeline' not in pkg.__all__; "
        "assert isinstance(pkg.__version__, str); "
        "assert 'AnalysisConfig' in dir(pkg); "
        "print(pkg.DEFAULT_ANALYSIS_CONFIG_PATH.as_posix())"
    )
    proc = subprocess.run(
        [sys.executable, "-W", "error::RuntimeWarning", "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "configs/analysis.example.yaml"

    import vov_data_analysis

    with pytest.raises(AttributeError, match="non_existent_symbol"):
        _ = vov_data_analysis.non_existent_symbol


def test_example_yaml_defaults_and_no_dir_creation(tmp_repo: Path) -> None:
    """Nạp YAML mẫu thành công, giữ đúng thông số Baseline và không tạo thư mục đầu ra."""
    out_dir = tmp_repo / "artifacts" / "reports" / "eda_v1"
    assert not out_dir.exists()

    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        repo_root=tmp_repo,
    )

    assert not out_dir.exists()
    assert cfg.seed == 42
    assert len(cfg.enabled_modules.enabled_names()) == 8
    assert cfg.dedup_audit.review_lower_ratio == pytest.approx(0.75)
    assert cfg.topic_discovery.stability_matching == "hungarian"
    assert cfg.asr_analysis.cer_severity_bins == [0.0, 0.02, 0.10, 0.25, 0.50]

    by_name = {m.name: m for m in cfg.token_analysis.models}
    assert by_name["lightweight_whitespace_1_5x"].enabled is True
    assert by_name["phobert_base_v2"].enabled is False
    assert by_name["phobert_base_v2"].checkpoint_max_length == 256
    assert by_name["phobert_base_v2"].word_segmentation == "pyvi"
    assert by_name["bamibert"].enabled is False
    assert by_name["bamibert"].checkpoint_max_length == 2048
    assert by_name["bamibert"].word_segmentation == "none"
    assert by_name["xlm_roberta_base"].checkpoint_max_length == 512
    assert all(
        m.local_path is None for m in cfg.token_analysis.models if m.mode == "exact"
    )


def test_config_precedence_and_tokenizer_merge_by_name(tmp_repo: Path) -> None:
    """Kiểm tra `CLI > local > example`, trộn `token_analysis.models` theo `name` và danh sách thường thay thế."""
    base_path = tmp_repo / "configs" / "analysis.example.yaml"
    local_path = tmp_repo / "configs" / "analysis.local.yaml"
    local_path.write_text(
        (
            "seed: 77\n"
            "token_analysis:\n"
            "  models:\n"
            "    - name: phobert_base_v2\n"
            "      local_path: local_models/phobert\n"
            "      enabled: true\n"
            "topic_discovery:\n"
            "  k_values: [4, 7]\n"
        ),
        encoding="utf-8",
    )

    # Không bật auto_discover_local mặc định
    cfg_base_only = load_analysis_config(base_path, repo_root=tmp_repo)
    assert cfg_base_only.seed == 42

    cfg = load_analysis_config(
        base_path,
        local_config_path=local_path,
        cli_overrides={
            "seed": 99,
            "paths": {"output_dir": "artifacts/reports/eda_custom"},
        },
        repo_root=tmp_repo,
    )
    assert cfg.seed == 99
    assert cfg.paths.output_dir == "artifacts/reports/eda_custom"
    assert cfg.topic_discovery.k_values == [4, 7]

    by_name = {m.name: m for m in cfg.token_analysis.models}
    # Không làm mất BamiBERT/XLM-R/lightweight và giữ thuộc tính gốc của PhoBERT
    assert set(by_name) == {
        "lightweight_whitespace_1_5x",
        "phobert_base_v2",
        "bamibert",
        "xlm_roberta_base",
    }
    assert by_name["phobert_base_v2"].enabled is True
    assert by_name["phobert_base_v2"].local_path == "local_models/phobert"
    assert by_name["phobert_base_v2"].checkpoint_max_length == 256
    assert by_name["phobert_base_v2"].word_segmentation == "pyvi"
    assert by_name["bamibert"].checkpoint_max_length == 2048

    # Truyền nhầm local YAML bị thiếu phải báo FileNotFoundError
    with pytest.raises(FileNotFoundError):
        load_analysis_config(
            base_path,
            local_config_path=tmp_repo / "configs" / "missing.local.yaml",
            repo_root=tmp_repo,
        )


def test_config_rejects_invalid_values_duplicates_and_malformed_yaml(
    tmp_repo: Path,
) -> None:
    """Từ chối khóa lạ, YAML lỗi, trùng tên tokenizer, `k=1`, `overlap==M-S`, cap sai, CER không tăng."""
    base_path = tmp_repo / "configs" / "analysis.example.yaml"

    with pytest.raises(ValidationError):
        load_analysis_config(
            base_path,
            cli_overrides={"unknown_top_key": 1},
            repo_root=tmp_repo,
        )

    with pytest.raises(ValidationError):
        load_analysis_config(
            base_path,
            cli_overrides={"topic_discovery": {"nested_unknown": True}},
            repo_root=tmp_repo,
        )

    malformed = tmp_repo / "configs" / "bad.yaml"
    malformed.write_text("seed: [1, 2\n", encoding="utf-8")
    with pytest.raises(yaml.YAMLError):
        load_analysis_config(malformed, repo_root=tmp_repo)

    dup_local = tmp_repo / "configs" / "dup.local.yaml"
    dup_local.write_text(
        (
            "token_analysis:\n"
            "  models:\n"
            "    - name: phobert_base_v2\n"
            "      enabled: true\n"
            "    - name: phobert_base_v2\n"
            "      enabled: false\n"
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate tokenizer model name"):
        load_analysis_config(base_path, local_config_path=dup_local, repo_root=tmp_repo)

    with pytest.raises(ValidationError, match=">= 2"):
        load_analysis_config(
            base_path,
            cli_overrides={"topic_discovery": {"k_values": [1, 4]}},
            repo_root=tmp_repo,
        )

    # PhoBERT có M=256, S=2 -> M - S = 254; overlap_tokens == 254 phải bị chặn
    with pytest.raises(ValidationError, match="M - S"):
        load_analysis_config(
            base_path,
            cli_overrides={"token_analysis": {"overlap_tokens": 254}},
            repo_root=tmp_repo,
        )

    # Giảm deployment_eval_cap xuống 66 (66 - 2 = 64 == overlap_tokens) phải bị chặn
    with pytest.raises(ValidationError, match="M - S"):
        load_analysis_config(
            base_path,
            cli_overrides={
                "token_analysis": {
                    "models": [{"name": "bamibert", "deployment_eval_cap": 66}]
                }
            },
            repo_root=tmp_repo,
        )

    # deployment_eval_cap vượt quá checkpoint_max_length phải bị chặn
    with pytest.raises(ValidationError, match="cannot exceed checkpoint_max_length"):
        load_analysis_config(
            base_path,
            cli_overrides={
                "token_analysis": {
                    "models": [{"name": "phobert_base_v2", "deployment_eval_cap": 512}]
                }
            },
            repo_root=tmp_repo,
        )

    # CER bins không tăng nghiêm ngặt hoặc không bắt đầu từ 0.0
    for bad_bins in ([0.01, 0.1, 0.2], [0.0, 0.1, 0.1, 0.5]):
        with pytest.raises(ValidationError, match="cer_severity_bins"):
            load_analysis_config(
                base_path,
                cli_overrides={"asr_analysis": {"cer_severity_bins": bad_bins}},
                repo_root=tmp_repo,
            )

    with pytest.raises(ValidationError):
        load_analysis_config(
            base_path,
            cli_overrides={"token_analysis": {"allow_network_download": True}},
            repo_root=tmp_repo,
        )


@pytest.mark.parametrize(
    "bad_output_dir",
    [
        "data/processed/eda_bad",
        "data/interim/eda_bad",
        "vov_data_collector/data/eda_bad",
        "vov_data_collector/eda_bad",
        "artifacts/reports",
        "artifacts/reports_fake/eda_v1",
        "artifacts/reports/../escape",
        "../outside",
        "C:/temp/eda_out",
        "G:\\outside\\eda_out",
        "\\\\server\\share\\eda_out",
        "/tmp/eda_out",
    ],
)
def test_output_path_guard_rejects_unsafe_targets(
    tmp_repo: Path, bad_output_dir: str
) -> None:
    """Path guard từ chối mọi đường dẫn thoát `artifacts/reports/` hoặc chạm `data/`/`collector`."""
    base_path = tmp_repo / "configs" / "analysis.example.yaml"
    with pytest.raises((ValidationError, ValueError)):
        load_analysis_config(
            base_path,
            cli_overrides={"paths": {"output_dir": bad_output_dir}},
            repo_root=tmp_repo,
        )


def test_output_path_guard_blocks_symlink_and_anchor_escape(
    tmp_repo: Path, tmp_path: Path, make_dir_link: Callable[[Path, Path], None]
) -> None:
    """Chặn symlink/junction thật hướng ra ngoài repo hoặc chuyển hướng sang thư mục nội bộ khác."""
    outside = tmp_path / "outside_target"
    outside.mkdir()
    in_repo_scripts = tmp_repo / "scripts"
    in_repo_scripts.mkdir(exist_ok=True)
    base_path = tmp_repo / "configs" / "analysis.example.yaml"

    # Trường hợp 1: thư mục con `artifacts/reports/link_run` trỏ ra ngoài repo
    child_link = tmp_repo / "artifacts" / "reports" / "link_run"
    make_dir_link(child_link, outside)
    with pytest.raises((ValidationError, ValueError)):
        load_analysis_config(
            base_path,
            cli_overrides={"paths": {"output_dir": "artifacts/reports/link_run"}},
            repo_root=tmp_repo,
        )

    # Trường hợp 2: chính `artifacts/reports` là link trỏ sang `scripts/` trong cùng repo
    reports_anchor = tmp_repo / "artifacts" / "reports"
    shutil.rmtree(reports_anchor)
    make_dir_link(reports_anchor, in_repo_scripts)
    with pytest.raises((ValidationError, ValueError)):
        load_analysis_config(
            base_path,
            cli_overrides={"paths": {"output_dir": "artifacts/reports/eda_v1"}},
            repo_root=tmp_repo,
        )
    assert not (in_repo_scripts / "eda_v1").exists()


def test_output_path_guard_blocks_simulated_in_repo_and_outside_anchor_redirects(
    tmp_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kiểm thử logic độc lập (không phụ thuộc quyền OS): chặn chuyển hướng `artifacts`/`reports` sang `scripts/` hoặc ngoài repo."""
    base_path = tmp_repo / "configs" / "analysis.example.yaml"
    resolved_root = tmp_repo.resolve(strict=False)
    scripts_target = (resolved_root / "scripts").resolve(strict=False)
    scripts_target.mkdir(exist_ok=True)
    outside_target = (tmp_path / "outside_target").resolve(strict=False)
    outside_target.mkdir(exist_ok=True)

    scenarios: list[tuple[Path, str]] = [
        (resolved_root / "artifacts", "artifacts/reports/eda_v1"),
        (resolved_root / "artifacts" / "reports", "artifacts/reports/eda_v1"),
        (
            resolved_root / "artifacts" / "reports" / "link_run",
            "artifacts/reports/link_run",
        ),
    ]

    for fake_target in (scripts_target, outside_target):
        for redirect_src, output_dir in scenarios:

            def _fake_resolve(
                path: Path,
                _src: Path = redirect_src,
                _dst: Path = fake_target,
            ) -> Path:
                real = path.resolve(strict=False)
                if real == _src:
                    return _dst
                return real

            monkeypatch.setattr(config_mod, "_resolve_path", _fake_resolve)
            with pytest.raises((ValidationError, ValueError)):
                load_analysis_config(
                    base_path,
                    cli_overrides={"paths": {"output_dir": output_dir}},
                    repo_root=tmp_repo,
                )
    assert not (scripts_target / "eda_v1").exists()
    assert not (outside_target / "eda_v1").exists()


def _extract_attr_path(obj: Any, dotted_path: str) -> Any:
    current = obj
    for part in dotted_path.split("."):
        current = getattr(current, part)
    return current


@pytest.mark.parametrize(
    ("field_path", "override_dict", "expected_value"),
    [
        (
            "category_audit.probe_sample_limit",
            {"category_audit": {"probe_sample_limit": 10}},
            10,
        ),
        (
            "category_audit.imbalance_warn_ratio",
            {"category_audit": {"imbalance_warn_ratio": 20}},
            20.0,
        ),
        (
            "sampling.manual_review_per_stratum",
            {"sampling": {"manual_review_per_stratum": 20}},
            20,
        ),
        (
            "sampling.max_manual_review_excerpt_chars",
            {"sampling": {"max_manual_review_excerpt_chars": 600}},
            600,
        ),
        (
            "audio_analysis.outlier_iqr_factor",
            {"audio_analysis": {"outlier_iqr_factor": 2}},
            2.0,
        ),
        (
            "audio_analysis.ffprobe_timeout_sec",
            {"audio_analysis": {"ffprobe_timeout_sec": 25.0}},
            25.0,
        ),
        (
            "dedup_audit.mandatory_cluster_min_size",
            {"dedup_audit": {"mandatory_cluster_min_size": 4}},
            4,
        ),
        (
            "dedup_audit.audit_all_multi_clusters",
            {"dedup_audit": {"audit_all_multi_clusters": False}},
            False,
        ),
        (
            "asr_analysis.template_edge_chars",
            {"asr_analysis": {"template_edge_chars": 200}},
            200,
        ),
        (
            "asr_analysis.template_min_doc_freq_ratio",
            {"asr_analysis": {"template_min_doc_freq_ratio": 0.08}},
            0.08,
        ),
        (
            "topic_discovery.tfidf_min_df",
            {"topic_discovery": {"tfidf_min_df": 10}},
            10,
        ),
        (
            "topic_discovery.text_preference",
            {"topic_discovery": {"text_preference": "original_first"}},
            "original_first",
        ),
        (
            "topic_discovery.min_char_length",
            {"topic_discovery": {"min_char_length": 80}},
            80,
        ),
        (
            "topic_discovery.use_vietnamese_word_segmentation",
            {"topic_discovery": {"use_vietnamese_word_segmentation": True}},
            True,
        ),
        (
            "topic_discovery.tfidf_max_df",
            {"topic_discovery": {"tfidf_max_df": 0.7}},
            0.7,
        ),
        (
            "topic_discovery.tfidf_ngram_range",
            {"topic_discovery": {"tfidf_ngram_range": [1, 3]}},
            (1, 3),
        ),
        (
            "topic_discovery.tfidf_max_features",
            {"topic_discovery": {"tfidf_max_features": 20000}},
            20000,
        ),
        (
            "topic_discovery.stability_seeds",
            {"topic_discovery": {"stability_seeds": [42, 43, 99]}},
            [42, 43, 99],
        ),
        (
            "topic_discovery.representatives_per_cluster",
            {"topic_discovery": {"representatives_per_cluster": 8}},
            8,
        ),
        (
            "visualization.dpi",
            {"visualization": {"dpi": 150}},
            150,
        ),
        (
            "visualization.font_family",
            {"visualization": {"font_family": "Arial"}},
            "Arial",
        ),
        (
            "reporting.export_markdown",
            {"reporting": {"export_markdown": False}},
            False,
        ),
        (
            "reporting.export_manual_review_bundles",
            {"reporting": {"export_manual_review_bundles": False}},
            False,
        ),
    ],
)
def test_config_snapshot_detects_all_safe_parameter_changes(
    tmp_repo: Path,
    field_path: str,
    override_dict: dict[str, Any],
    expected_value: Any,
) -> None:
    """Mọi thay đổi tham số phân tích/artifact an toàn đều phải làm đổi `config_snapshot_sha256`."""
    base_path = tmp_repo / "configs" / "analysis.example.yaml"
    base_cfg = load_analysis_config(base_path, repo_root=tmp_repo)
    base_hash = base_cfg.config_snapshot_sha256()

    changed_cfg = load_analysis_config(
        base_path, cli_overrides=override_dict, repo_root=tmp_repo
    )
    assert _extract_attr_path(changed_cfg, field_path) == expected_value
    assert changed_cfg.config_snapshot_sha256() != base_hash


def test_config_snapshot_tokenizer_multiplier_key_order_exclusions_and_privacy(
    tmp_repo: Path,
) -> None:
    """Thay đổi `multiplier` đổi hash; đảo thứ tự khóa YAML giữ nguyên hash; loại nhóm nhạy cảm/vận hành."""
    base_path = tmp_repo / "configs" / "analysis.example.yaml"
    base_cfg = load_analysis_config(base_path, repo_root=tmp_repo)
    base_hash = base_cfg.config_snapshot_sha256()

    # Thay đổi multiplier trên lightweight_whitespace_1_5x (1.5 -> 2)
    mult_cfg = load_analysis_config(
        base_path,
        cli_overrides={
            "token_analysis": {
                "models": [{"name": "lightweight_whitespace_1_5x", "multiplier": 2}]
            }
        },
        repo_root=tmp_repo,
    )
    mult_model = next(
        m
        for m in mult_cfg.token_analysis.models
        if m.name == "lightweight_whitespace_1_5x"
    )
    assert mult_model.multiplier == pytest.approx(2.0)
    assert mult_cfg.config_snapshot_sha256() != base_hash

    # Hai cấu hình tương đương nhưng đảo ngược thứ tự khóa top-level & danh sách tokenizer phải ra cùng hash
    raw_base = yaml.safe_load(base_path.read_text(encoding="utf-8"))
    reversed_top = {k: raw_base[k] for k in reversed(list(raw_base.keys()))}
    reversed_top["token_analysis"] = dict(reversed_top["token_analysis"])
    reversed_top["token_analysis"]["models"] = list(
        reversed(reversed_top["token_analysis"]["models"])
    )
    reordered_path = tmp_repo / "configs" / "reordered.yaml"
    reordered_path.write_text(
        yaml.safe_dump(reversed_top, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    reordered_cfg = load_analysis_config(reordered_path, repo_root=tmp_repo)
    assert reordered_cfg.config_snapshot_sha256() == base_hash

    # Nhóm logging.level và paths.output_dir bị loại khỏi safe snapshot để tránh nhiễu fingerprint không thuộc phân tích
    excluded_cfg = load_analysis_config(
        base_path,
        cli_overrides={
            "logging": {"level": "DEBUG"},
            "paths": {"output_dir": "artifacts/reports/eda_other"},
        },
        repo_root=tmp_repo,
    )
    assert excluded_cfg.config_snapshot_sha256() == base_hash

    # Sentinel đường dẫn riêng tư trong local_path không lọt vào snapshot JSON
    sentinel_path = "C:/Users/secret_user/private_tok_sentinel"
    secret_cfg = load_analysis_config(
        base_path,
        cli_overrides={
            "token_analysis": {
                "models": [
                    {
                        "name": "phobert_base_v2",
                        "local_path": sentinel_path,
                        "enabled": True,
                    }
                ]
            }
        },
        repo_root=tmp_repo,
    )
    snap_json = json.dumps(
        secret_cfg.to_safe_snapshot().model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
    )
    assert sentinel_path not in snap_json
    assert "secret_user" not in snap_json
    assert "private_tok_sentinel" not in snap_json


def test_cli_step01_help_validate_config_and_error_exit_codes(
    tmp_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI `--help` và `--validate-config` chạy sạch không cần `data/`; sai chế độ/cờ trả mã 2."""
    proc = subprocess.run(
        [sys.executable, "scripts/run_eda.py", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "--validate-config" in proc.stdout
    assert "--verify-inputs" in proc.stdout
    assert "--dry-run" in proc.stdout

    # Xóa sạch `data/` trong `tmp_repo` để chứng minh `--validate-config` không đọc dữ liệu
    shutil.rmtree(tmp_repo / "data")
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"

    rc_ok = cli_eda.main(
        ["--config", str(base_cfg), "--validate-config"],
        repo_root=tmp_repo,
    )
    captured = capsys.readouterr()
    assert rc_ok == 0
    assert "[VALIDATE-CONFIG]" in captured.out
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()

    # 0 mode, 2 mode đồng thời và cờ --modules chưa hỗ trợ đều phải trả về exit code 2
    assert cli_eda.main(["--config", str(base_cfg)], repo_root=tmp_repo) == 2
    capsys.readouterr()
    assert (
        cli_eda.main(
            ["--config", str(base_cfg), "--validate-config", "--dry-run"],
            repo_root=tmp_repo,
        )
        == 2
    )
    capsys.readouterr()
    assert (
        cli_eda.main(
            ["--config", str(base_cfg), "--modules", "category_audit"],
            repo_root=tmp_repo,
        )
        == 2
    )
    capsys.readouterr()

    # --output-dir trỏ vào thư mục dữ liệu phải trả mã 2
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg),
                "--output-dir",
                "data/processed/bad",
                "--validate-config",
            ],
            repo_root=tmp_repo,
        )
        == 2
    )
    capsys.readouterr()

    # Xác minh kiểu AnalysisConfig được export sạch
    assert isinstance(
        load_analysis_config(base_cfg, repo_root=tmp_repo), AnalysisConfig
    )
