"""Kiểm thử tích hợp và đơn vị cho `vov_data_analysis.loader` và CLI `--verify-inputs`/`--dry-run`."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import vov_data_analysis.loader as loader_mod
from scripts import run_eda as cli_eda
from vov_data_analysis.config import load_analysis_config
from vov_data_analysis.loader import InputIntegrityError, load_verified_corpus


def test_load_verified_corpus_success_and_repeated_load_consistency(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Nạp thành công bộ Phase 02 giả lập qua verifier thật; gọi lại vẫn đồng nhất."""
    artifacts = publish_phase02_outputs(tmp_repo, from_interim=True)
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )

    corpus_1 = load_verified_corpus(cfg, repo_root=tmp_repo)
    corpus_2 = load_verified_corpus(cfg, repo_root=tmp_repo)

    assert not hasattr(corpus_1, "df")
    assert len(corpus_1.records) == 8
    assert corpus_1.records == corpus_2.records
    assert corpus_1.input_fingerprints == corpus_2.input_fingerprints
    assert corpus_1.input_fingerprints.phase02_total_records == 8
    assert corpus_1.input_fingerprints.phase02_from_interim is True
    assert corpus_1.input_fingerprints.is_trial_input is False
    assert (
        corpus_1.input_fingerprints.processed_records_sha256
        == hashlib.sha256(artifacts["processed_jsonl"].read_bytes()).hexdigest()
    )


def test_load_verified_corpus_trial_mode_rules(
    tmp_repo: Path,
    load_synthetic_sample: Callable[[], list[Any]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Đầu ra trial bị chặn mặc định và chỉ cho phép khi `allow_trial_input=True` (vẫn check hash)."""
    sample = load_synthetic_sample()[:3]
    publish_phase02_outputs(
        tmp_repo,
        sample,
        is_trial_run=True,
        interim_dir_rel="data/interim/trial",
        processed_dir_rel="data/processed/trial",
    )
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "paths": {
                "processed_summary_path": "data/processed/trial/preprocessing_summary.json",
                "processed_records_path": "data/processed/trial/records_v1.jsonl",
                "interim_meta_path": "data/interim/trial/records_interim.meta.json",
            }
        },
        repo_root=tmp_repo,
    )

    with pytest.raises(InputIntegrityError) as exc_info:
        load_verified_corpus(cfg, repo_root=tmp_repo, allow_trial_input=False)
    assert exc_info.value.error_code == "trial_input_forbidden"

    corpus_trial = load_verified_corpus(cfg, repo_root=tmp_repo, allow_trial_input=True)
    assert corpus_trial.input_fingerprints.is_trial_input is True
    assert len(corpus_trial.records) == 3


def test_loader_rejects_missing_partial_verify_a_read_b_and_tamper(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Chặn thiếu file, partial summary, verify A/read B (cùng bytes), sửa 1 byte giữ nguyên size, rỗng & JSON lỗi."""
    # 1. Thiếu file
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    with pytest.raises(InputIntegrityError) as missing_exc:
        load_verified_corpus(cfg, repo_root=tmp_repo)
    assert missing_exc.value.error_code == "missing_input_file"

    # 2. Verify A nhưng đọc B (hai file có byte giống hệt nhau!)
    artifacts = publish_phase02_outputs(tmp_repo)
    duplicate_b = artifacts["processed_jsonl"].parent / "records_clone_b.jsonl"
    duplicate_b.write_bytes(artifacts["processed_jsonl"].read_bytes())
    cfg_read_b = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "paths": {"processed_records_path": "data/processed/records_clone_b.jsonl"}
        },
        repo_root=tmp_repo,
    )
    with pytest.raises(InputIntegrityError) as ab_exc:
        load_verified_corpus(cfg_read_b, repo_root=tmp_repo)
    assert ab_exc.value.error_code == "verified_path_mismatch"

    # 3. Sửa 1 byte giữ nguyên độ dài (SHA-256 mismatch)
    raw = bytearray(artifacts["processed_jsonl"].read_bytes())
    idx = raw.find(b"Ban tin nong nghiep gia lap so 01")
    assert idx != -1
    raw[idx] = ord("X")
    artifacts["processed_jsonl"].write_bytes(bytes(raw))
    with pytest.raises(InputIntegrityError) as tamper_exc:
        load_verified_corpus(cfg, repo_root=tmp_repo)
    assert tamper_exc.value.error_code == "output_checksum_mismatch"

    # 4. Sai số dòng (khi summary không cập nhật) -> output_checksum_mismatch / record_count
    publish_phase02_outputs(tmp_repo)
    lines = artifacts["processed_jsonl"].read_text(encoding="utf-8").splitlines()
    artifacts["processed_jsonl"].write_text(
        "\n".join(lines[:-1]) + "\n", encoding="utf-8"
    )
    with pytest.raises(InputIntegrityError):
        load_verified_corpus(cfg, repo_root=tmp_repo)

    # 5. File rỗng (kể cả cập nhật checksum vẫn không vượt qua full verification)
    artifacts["processed_jsonl"].write_bytes(b"")
    with pytest.raises(InputIntegrityError):
        load_verified_corpus(cfg, repo_root=tmp_repo)

    # 6. Dòng JSON lỗi (kể cả nếu cập nhật checksum cho JSON hỏng -> verifier bắt invalid_output_jsonl)
    bad_json_bytes = b"{not_valid_json}\n"
    artifacts["processed_jsonl"].write_bytes(bad_json_bytes)
    summary_data = json.loads(artifacts["summary_json"].read_text(encoding="utf-8"))
    for entry in summary_data["output_files"]:
        if entry["artifact_name"] == "records_v1.jsonl":
            entry["bytes"] = len(bad_json_bytes)
            entry["sha256"] = hashlib.sha256(bad_json_bytes).hexdigest()
    artifacts["summary_json"].write_text(
        json.dumps(summary_data, indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(InputIntegrityError) as json_exc:
        load_verified_corpus(cfg, repo_root=tmp_repo)
    assert json_exc.value.error_code == "invalid_output_jsonl"

    # 7. Partial summary (output_files rỗng) bị chặn
    summary_data["output_files"] = []
    artifacts["summary_json"].write_text(
        json.dumps(summary_data, indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(InputIntegrityError) as partial_exc:
        load_verified_corpus(cfg, repo_root=tmp_repo)
    assert partial_exc.value.error_code == "empty_output_files"


def test_loader_catches_semantic_errors_with_valid_checksums(
    tmp_repo: Path,
    load_synthetic_sample: Callable[[], list[Any]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Khi checksum & số dòng hợp lệ, `loader.py` phải tự bắt trùng `local_key`, sai `record_id`, sai variant."""
    sample = load_synthetic_sample()
    base_records = [sample[0], sample[5]]
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )

    # 1. Trùng local_key giữa dòng 1 và dòng 2 (cập nhật lại checksum thật cho file đã sửa)
    line1 = base_records[0].model_dump(mode="json")
    line2_dup_key = base_records[0].model_dump(mode="json")
    line2_dup_key["duplicate_cluster_id"] = "dup_0099"
    publish_phase02_outputs(
        tmp_repo,
        base_records,
        raw_processed_lines=[
            json.dumps(line1, ensure_ascii=False),
            json.dumps(line2_dup_key, ensure_ascii=False),
        ],
    )
    with pytest.raises(InputIntegrityError) as dup_exc:
        load_verified_corpus(cfg, repo_root=tmp_repo)
    assert dup_exc.value.error_code == "duplicate_local_key"
    assert dup_exc.value.line_number == 2

    # 2. record_id không khớp rec_{local_key}
    raw_bad_id = base_records[0].model_dump(mode="json")
    raw_bad_id["record_id"] = "rec_wrong_id"
    publish_phase02_outputs(
        tmp_repo,
        base_records[:1],
        raw_processed_lines=[json.dumps(raw_bad_id, ensure_ascii=False)],
    )
    with pytest.raises(InputIntegrityError) as id_exc:
        load_verified_corpus(cfg, repo_root=tmp_repo)
    assert id_exc.value.error_code == "invalid_processed_record"
    assert id_exc.value.line_number == 1

    # 3. dedup_source_variant không hợp lệ
    raw_bad_var = base_records[0].model_dump(mode="json")
    raw_bad_var["dedup_source_variant"] = "unknown_variant"
    publish_phase02_outputs(
        tmp_repo,
        base_records[:1],
        raw_processed_lines=[json.dumps(raw_bad_var, ensure_ascii=False)],
    )
    with pytest.raises(InputIntegrityError) as var_exc:
        load_verified_corpus(cfg, repo_root=tmp_repo)
    assert var_exc.value.error_code == "invalid_processed_record"
    assert var_exc.value.line_number == 1


def test_dataframe_copy_isolates_nested_mutable_objects_and_records(
    tmp_repo: Path,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Sửa bảng A (gồm dict/list lồng nhau) tuyệt đối không làm đổi bảng B hay bản ghi gốc."""
    publish_phase02_outputs(tmp_repo)
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    corpus = load_verified_corpus(cfg, repo_root=tmp_repo)

    df_a = corpus.dataframe_copy()
    df_b = corpus.dataframe_copy()

    assert df_a is not df_b
    assert isinstance(df_a.loc[0, "quality_flags"], tuple)
    with pytest.raises(AttributeError):
        df_a.loc[0, "quality_flags"].append("tampered")  # type: ignore[attr-defined]

    # Sửa sâu bên trong dict lồng nhau của dòng 0 trong df_a và cột giá trị
    df_a.loc[0, "original_state"]["collector_status"] = "TAMPERED_STATUS"
    df_a.loc[0, "title"] = "TAMPERED_TITLE"
    df_a.at[1, "quality_flags"] = ("tampered_flag",)

    assert df_b.loc[0, "original_state"]["collector_status"] == "ok"
    assert df_b.loc[0, "title"] == "Ban tin nong nghiep gia lap so 01"
    assert df_b.loc[1, "quality_flags"] == ("missing_audio",)
    assert corpus.records[0].original_state.collector_status == "ok"
    assert corpus.records[0].title == "Ban tin nong nghiep gia lap so 01"


def test_cli_verify_inputs_and_dry_run_and_privacy_isolation(
    tmp_repo: Path,
    capsys: pytest.CaptureFixture[str],
    load_synthetic_sample: Callable[[], list[Any]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Kiểm tra `--verify-inputs`, `--dry-run` trên repo giả: exit 0/1/2, không ghi file, không lộ text."""
    sample = load_synthetic_sample()
    secret_text = "NOI_DUNG_NHAY_CAM_KHONG_DUOC_IN_RA_CONSOLE_12345"
    secret_title = "TIEU_DE_NOI_BO_BI_MAT_999"
    sentinel_rec = sample[0].model_copy(
        update={
            "title": secret_title,
            "original_text": secret_text,
            "char_count_original": len(secret_text),
            "word_count_original": 1,
        }
    )
    artifacts = publish_phase02_outputs(tmp_repo, [sentinel_rec, sample[5]])
    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"

    # --verify-inputs -> exit 0, không lộ text/title/local_key
    rc_verify = cli_eda.main(
        ["--config", str(base_cfg), "--verify-inputs"], repo_root=tmp_repo
    )
    cap = capsys.readouterr()
    assert rc_verify == 0
    assert "[VERIFY-INPUTS]" in cap.out
    assert "records=2" in cap.out
    assert secret_text not in cap.out + cap.err
    assert secret_title not in cap.out + cap.err
    assert sentinel_rec.local_key not in cap.out + cap.err

    # --dry-run -> exit 0, không sinh thư mục báo cáo eda_v1
    rc_dry = cli_eda.main(["--config", str(base_cfg), "--dry-run"], repo_root=tmp_repo)
    cap = capsys.readouterr()
    assert rc_dry == 0
    assert "[DRY-RUN]" in cap.out
    assert not (tmp_repo / "artifacts" / "reports" / "eda_v1").exists()
    assert secret_text not in cap.out + cap.err
    assert secret_title not in cap.out + cap.err
    assert sentinel_rec.local_key not in cap.out + cap.err

    # Làm hỏng JSONL -> exit 1 và không lộ nội dung
    artifacts["processed_jsonl"].write_bytes(b"{broken}\n")
    rc_err = cli_eda.main(
        ["--config", str(base_cfg), "--verify-inputs"], repo_root=tmp_repo
    )
    cap = capsys.readouterr()
    assert rc_err == 1
    assert secret_text not in cap.out + cap.err
    assert sentinel_rec.local_key not in cap.out + cap.err

    # Sai config -> exit 2
    rc_cfg_err = cli_eda.main(
        [
            "--config",
            str(base_cfg),
            "--local-config",
            str(tmp_repo / "configs" / "nonexistent.local.yaml"),
            "--verify-inputs",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_cfg_err == 2


def test_loader_detects_summary_toctou_modification_and_control(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Phát hiện `preprocessing_summary.json` bị thay đổi cùng độ dài trong lúc nạp (TOCTOU) và ca đối chứng."""
    artifacts = publish_phase02_outputs(tmp_repo)
    summary_path = artifacts["summary_json"]
    original_bytes = summary_path.read_bytes()
    assert b'"seed": 42' in original_bytes
    tampered_bytes = original_bytes.replace(b'"seed": 42', b'"seed": 43', 1)
    assert len(tampered_bytes) == len(original_bytes)
    assert (
        hashlib.sha256(tampered_bytes).hexdigest()
        != hashlib.sha256(original_bytes).hexdigest()
    )

    base_cfg = tmp_repo / "configs" / "analysis.example.yaml"
    cfg = load_analysis_config(base_cfg, repo_root=tmp_repo)
    real_verifier = loader_mod.verify_published_outputs

    # 1. Ca đối chứng: không sửa summary giữa chừng -> thành công với SHA-256 khớp file gốc
    def _verify_passthrough(*args: Any, **kwargs: Any) -> Any:
        return real_verifier(*args, **kwargs)

    monkeypatch.setattr(loader_mod, "verify_published_outputs", _verify_passthrough)
    corpus_ok = load_verified_corpus(cfg, repo_root=tmp_repo)
    assert (
        corpus_ok.input_fingerprints.processed_summary_sha256
        == hashlib.sha256(original_bytes).hexdigest()
    )

    # 2. Ca lỗi TOCTOU: verifier thật xong -> đổi summary cùng độ dài -> loader phải chặn ngay
    def _verify_then_swap_summary(*args: Any, **kwargs: Any) -> Any:
        report = real_verifier(*args, **kwargs)
        summary_path.write_bytes(tampered_bytes)
        return report

    monkeypatch.setattr(
        loader_mod, "verify_published_outputs", _verify_then_swap_summary
    )
    with pytest.raises(InputIntegrityError) as toctou_exc:
        load_verified_corpus(cfg, repo_root=tmp_repo)
    assert toctou_exc.value.error_code == "summary_modified_during_load"

    # 3. Kiểm tra qua CLI `--verify-inputs`: khôi phục file gốc rồi kích hoạt lại swap -> trả mã 1
    summary_path.write_bytes(original_bytes)
    rc_cli = cli_eda.main(
        ["--config", str(base_cfg), "--verify-inputs"], repo_root=tmp_repo
    )
    cap = capsys.readouterr()
    assert rc_cli == 1
    assert "summary_modified_during_load" in cap.err
    assert str(tmp_repo) not in cap.err
