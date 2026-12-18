"""Kiểm thử toàn diện cho `vov_data_analysis.token_analysis` và tích hợp Step 05 v2."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import types
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import jsonschema
import pandas as pd
import pytest

import vov_data_analysis.pipeline as pipeline_mod
import vov_data_analysis.report as report_mod
from scripts import run_eda as cli_eda
from tests.analysis.conftest import (
    SAMPLE_FINGERPRINT_HASH,
    SAMPLE_MANIFEST_HASH,
    SYNTHETIC_FIXTURES_DIR,
)
from tests.analysis.test_transcript_stats import _build_corpus, _make_record
from vov_data_analysis.config import load_analysis_config
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.report import (
    MANIFEST_FILENAME,
    PublicTableSchema,
    ReportExportError,
    publish_partial_outputs,
)
from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    EdaOutputManifest,
    EdaSummaryReport,
    ModuleRunState,
    ReviewStatus,
    TechnicalStatus,
    TokenizerModelSummary,
    export_eda_report_json_schema,
)
from vov_data_analysis.token_analysis import (
    QWEN_PROMPT_BUDGET_COLUMNS,
    TFIDF_NGRAMS_COLUMNS,
    BaseTokenCounter,
    HuggingFaceExactTokenCounter,
    LightweightTokenEstimator,
    TokenAnalysisContractError,
    TokenCountMeasurement,
    TokenizerUnavailableError,
    analyze_token_lengths,
    build_qwen_prompt_messages,
    count_tfidf_ngrams_for_text,
    estimate_chunk_count,
    evaluate_gate3_readiness,
)
from vov_data_analysis.transcript_stats import TRANSCRIPT_LENGTHS_COLUMNS
from vov_data_preprocessing.deduplicator import compute_exact_text_hash
from vov_data_preprocessing.normalizer import normalize_for_exact_match
from vov_data_preprocessing.schemas import ProcessedRecord

MOCK_TOKENIZER_DIR = SYNTHETIC_FIXTURES_DIR / "mock_tokenizer"


class _FakeWhitespacePyVi:
    __version__ = "0.1.1-test"

    @staticmethod
    def tokenize(text: str) -> str:
        words = text.split()
        if len(words) >= 2:
            return f"{words[0]}_{words[1]} " + " ".join(words[2:])
        return text


class _SpyHFTokenizer:
    """Tokenizer giả lập tối giản có gián điệp kiểm chứng flags và chat_template phân nhánh."""

    def __init__(
        self,
        *,
        vocab_size: int = 32000,
        special_delta: int = 2,
        chat_template: str | None = "fake_jinja_v1",
        raise_missing_template: bool = False,
        reject_enable_thinking: bool = False,
    ) -> None:
        self.vocab_size = vocab_size
        self.special_delta = special_delta
        self.chat_template = chat_template
        self.raise_missing_template = raise_missing_template
        self.reject_enable_thinking = reject_enable_thinking
        self.encode_calls: list[dict[str, Any]] = []
        self.template_calls: list[dict[str, Any]] = []

    def encode(
        self,
        text: str,
        *,
        add_special_tokens: bool = True,
        truncation: bool = False,
        padding: bool = False,
    ) -> list[int]:
        self.encode_calls.append(
            {
                "text": text,
                "add_special_tokens": add_special_tokens,
                "truncation": truncation,
                "padding": padding,
            }
        )
        # Bỏ dấu và đếm từ khoảng trắng để tái lập xác định (không phải whitespace giả cho R).
        content = [10 + idx for idx, _ in enumerate(text.split())]
        if add_special_tokens:
            return (
                [2] * (self.special_delta // 2)
                + content
                + [3] * (self.special_delta - self.special_delta // 2)
            )
        return content

    def render_chat_template(
        self,
        messages: list[dict[str, str]],
        *,
        add_generation_prompt: bool,
        enable_thinking: bool,
    ) -> str:
        # Tạo chuỗi phân biệt rõ add_generation_prompt và enable_thinking, không cộng tuyến tính từng mảnh.
        parts = [
            f"<|im_start|> {m['role']} {m['content']} <|im_end|>" for m in messages
        ]
        suffix = " <|im_start|> assistant" if add_generation_prompt else ""
        think_tag = " <think>" if enable_thinking else " <nothink>"
        return " ".join(parts) + suffix + think_tag

    def apply_chat_template(
        self,
        messages: list[dict[str, str]],
        *,
        tokenize: bool = True,
        add_generation_prompt: bool = False,
        enable_thinking: bool = True,
        truncation: bool = False,
        padding: bool = False,
        return_dict: bool = False,
    ) -> list[int] | str:
        if self.reject_enable_thinking:
            raise TypeError("unexpected keyword argument 'enable_thinking'")
        if self.raise_missing_template or not self.chat_template:
            raise ValueError(
                "Cannot use chat template because chat_template is not set"
            )
        self.template_calls.append(
            {
                "messages": messages,
                "tokenize": tokenize,
                "add_generation_prompt": add_generation_prompt,
                "enable_thinking": enable_thinking,
                "truncation": truncation,
                "padding": padding,
                "return_dict": return_dict,
            }
        )
        rendered = self.render_chat_template(
            messages,
            add_generation_prompt=add_generation_prompt,
            enable_thinking=enable_thinking,
        )
        if not tokenize:
            return rendered
        # Thêm một token biên để chứng minh đếm toàn prompt khác tổng đếm rời từng mảnh.
        words = rendered.split()
        return [100] + [200 + i for i in range(len(words))]


class _FixedCounter(BaseTokenCounter):
    """Bộ đếm cố định theo hàm ánh xạ để test biên chunk/overflow không dùng estimator."""

    def __init__(
        self,
        *,
        model_name: str,
        checkpoint_id: str | None,
        is_exact: bool,
        word_segmentation: str,
        special_tokens: int,
        count_fn: Callable[[str], int],
        fingerprint: str | None = None,
        is_real: bool = False,
    ) -> None:
        self._model_name = model_name
        self._checkpoint_id = checkpoint_id
        self._is_exact = is_exact
        self._word_segmentation = word_segmentation
        self._special_tokens = special_tokens
        self._count_fn = count_fn
        self._fp = fingerprint
        self._is_real = is_real

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def checkpoint_id(self) -> str | None:
        return self._checkpoint_id

    @property
    def is_exact(self) -> bool:
        return self._is_exact

    @property
    def word_segmentation(self) -> str:  # type: ignore[override]
        return self._word_segmentation

    @property
    def special_tokens(self) -> int:
        return self._special_tokens

    @property
    def is_verified_real_tokenizer(self) -> bool:
        return self._is_real

    def resource_fingerprint(self) -> str | None:
        return self._fp

    def count_tokens(self, text: str) -> TokenCountMeasurement:
        c = self._count_fn(text)
        return TokenCountMeasurement(
            content_tokens=c, total_tokens=c + self._special_tokens
        )


def _copy_mock_tokenizer(dst_dir: Path) -> Path:
    dst_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("tokenizer.json", "tokenizer_config.json", "special_tokens_map.json"):
        shutil.copy2(MOCK_TOKENIZER_DIR / fname, dst_dir / fname)
    return dst_dir


# ---------------------------------------------------------------------------
# Nhóm B: Mock Tokenizer, Exact Loader Spy, Estimator, Chunking & Gate 3
# ---------------------------------------------------------------------------


def test_mock_tokenizer_fixture_valid_and_optional_real_hf_integration() -> None:
    """Kiểm định 3 tệp JSON mock_tokenizer và tích hợp thật qua AutoTokenizer nếu có backend offline."""
    files = sorted(p.name for p in MOCK_TOKENIZER_DIR.iterdir() if p.is_file())
    assert files == [
        "special_tokens_map.json",
        "tokenizer.json",
        "tokenizer_config.json",
    ]
    assert not (MOCK_TOKENIZER_DIR / "config.json").exists()

    tok_json = json.loads(
        (MOCK_TOKENIZER_DIR / "tokenizer.json").read_text(encoding="utf-8")
    )
    tok_cfg = json.loads(
        (MOCK_TOKENIZER_DIR / "tokenizer_config.json").read_text(encoding="utf-8")
    )
    sp_map = json.loads(
        (MOCK_TOKENIZER_DIR / "special_tokens_map.json").read_text(encoding="utf-8")
    )
    assert tok_json["model"]["type"] == "WordLevel"
    assert tok_json["model"]["unk_token"] == "[UNK]"
    assert tok_cfg["model_max_length"] == 16
    assert tok_cfg["vov_synthetic_mock"] is True
    assert sp_map["cls_token"] == "[CLS]"
    assert sp_map["sep_token"] == "[SEP]"

    has_transformers = importlib.util.find_spec("transformers") is not None
    has_tokenizers = importlib.util.find_spec("tokenizers") is not None
    if not (has_transformers and has_tokenizers):
        pytest.skip(
            "transformers/tokenizers offline packages are not installed in .venv; "
            "mock_tokenizer JSON structure validated, real AutoTokenizer integration skipped."
        )

    from vov_data_analysis.config import TokenizerSpecConfig

    spec = TokenizerSpecConfig(
        name="synthetic_mock_raw",
        mode="exact",
        checkpoint_id="synthetic/mock",
        tokenizer_revision="main",
        local_path=str(MOCK_TOKENIZER_DIR),
        word_segmentation="none",
        checkpoint_max_length=256,
        special_tokens=2,
        enabled=True,
    )
    counter = HuggingFaceExactTokenCounter(spec)
    assert counter.is_exact is True
    assert counter.is_verified_real_tokenizer is False
    # Ca OOV và dài hơn model_max_length=16 phải không bị cắt ngầm
    long_text = " ".join(["Chuong", "trinh", "OOV_KHONG_CO_TRONG_VOCAB"] * 8)
    meas = counter.count_tokens(long_text)
    assert meas.content_tokens == 24
    assert meas.total_tokens == 26


def test_exact_counter_loader_spy_no_network_pyvi_routing_and_errors(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm spy biên loader: load 1 lần, offline flags, chỉ PhoBERT dùng pyvi, lỗi hợp đồng & đổi fingerprint."""
    phobert_dir = _copy_mock_tokenizer(tmp_repo / "local_toks" / "phobert")
    bamibert_dir = _copy_mock_tokenizer(tmp_repo / "local_toks" / "bamibert")

    loader_calls: list[tuple[str, dict[str, Any]]] = []
    spies: dict[str, _SpyHFTokenizer] = {}

    def _spy_from_pretrained(path_arg: str, **kwargs: Any) -> _SpyHFTokenizer:
        loader_calls.append((path_arg, kwargs))
        spy = _SpyHFTokenizer()
        spies[Path(path_arg).name] = spy
        return spy

    pyvi_calls: list[str] = []

    class _SpyViTokenizer:
        __version__ = "0.1.1-spy"

        @staticmethod
        def tokenize(text: str) -> str:
            pyvi_calls.append(text)
            return _FakeWhitespacePyVi.tokenize(text)

    fake_tf = types.ModuleType("transformers")
    fake_tf.__version__ = "4.51.0-spy"  # type: ignore[attr-defined]

    class _FakeAutoTokenizer:
        @staticmethod
        def from_pretrained(path_arg: str, **kwargs: Any) -> _SpyHFTokenizer:
            return _spy_from_pretrained(path_arg, **kwargs)

    fake_tf.AutoTokenizer = _FakeAutoTokenizer  # type: ignore[attr-defined]
    fake_pyvi = types.ModuleType("pyvi")
    fake_pyvi.__version__ = "0.1.1-spy"  # type: ignore[attr-defined]
    fake_pyvi.ViTokenizer = _SpyViTokenizer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "transformers", fake_tf)
    monkeypatch.setitem(sys.modules, "pyvi", fake_pyvi)

    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "models": [
                    {
                        "name": "phobert_base_v2",
                        "local_path": "local_toks/phobert",
                        "enabled": True,
                    },
                    {
                        "name": "bamibert",
                        "local_path": "local_toks/bamibert",
                        "enabled": True,
                    },
                ],
            }
        },
        repo_root=tmp_repo,
    )
    recs = [
        _make_record(1, cluster_id="dup_0001", original_text="Cong nghe thong tin"),
        _make_record(2, cluster_id="dup_0002", edited_text="Giao thong do thi"),
    ]
    corpus = _build_corpus(recs)

    out1 = analyze_token_lengths(corpus, cfg, repo_root=tmp_repo)
    assert len(loader_calls) == 2
    for _, kwargs in loader_calls:
        assert kwargs["local_files_only"] is True
        assert kwargs["trust_remote_code"] is False

    # Chỉ PhoBERT gọi PyVi (2 văn bản duy nhất); BamiBERT nhận văn bản thô
    assert len(pyvi_calls) == 2
    assert all(
        c["truncation"] is False and c["padding"] is False
        for c in spies["phobert"].encode_calls
    )
    assert all(
        c["truncation"] is False and c["padding"] is False
        for c in spies["bamibert"].encode_calls
    )
    assert any("Cong_nghe" in c["text"] for c in spies["phobert"].encode_calls)
    assert all("_" not in c["text"] for c in spies["bamibert"].encode_calls)

    # Thay 1 byte của tokenizer_config.json và đổi tokenizer_revision phải làm đổi fingerprint
    fp_before = out1.resource_fingerprints["bamibert"]
    cfg_rev2 = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "models": [
                    {
                        "name": "bamibert",
                        "local_path": "local_toks/bamibert",
                        "tokenizer_revision": "v2",
                        "enabled": True,
                    }
                ],
            }
        },
        repo_root=tmp_repo,
    )
    out_rev2 = analyze_token_lengths(corpus, cfg_rev2, repo_root=tmp_repo)
    assert out_rev2.resource_fingerprints["bamibert"] != fp_before

    cfg_bami_only = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "models": [
                    {
                        "name": "bamibert",
                        "local_path": "local_toks/bamibert",
                        "enabled": True,
                    }
                ],
            }
        },
        repo_root=tmp_repo,
    )
    out_b1 = analyze_token_lengths(corpus, cfg_bami_only, repo_root=tmp_repo)
    raw_cfg_bytes = (bamibert_dir / "tokenizer_config.json").read_bytes()
    (bamibert_dir / "tokenizer_config.json").write_bytes(
        raw_cfg_bytes.replace(b"16", b"17")
    )
    out_b2 = analyze_token_lengths(corpus, cfg_bami_only, repo_root=tmp_repo)
    assert (
        out_b1.resource_fingerprints["bamibert"]
        != out_b2.resource_fingerprints["bamibert"]
    )

    # L - C != special_tokens -> TokenAnalysisContractError sạch (không nuốt thành skipped)
    def _bad_special_loader(path_arg: str, **kwargs: Any) -> _SpyHFTokenizer:
        return _SpyHFTokenizer(special_delta=4)

    with pytest.raises(TokenAnalysisContractError, match="special_tokens_mismatch"):
        bad_counter = HuggingFaceExactTokenCounter(
            next(m for m in cfg.token_analysis.models if m.name == "bamibert"),
            repo_root=tmp_repo,
            auto_tokenizer_loader=_bad_special_loader,
        )
        bad_counter.count_tokens("mot hai ba")

    # Thiếu thư mục hoặc thiếu thư viện: warn_and_skip_exact -> skipped, fail -> TokenizerUnavailableError
    shutil.rmtree(phobert_dir)
    cfg_missing_warn = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "missing_tokenizer_policy": "warn_and_skip_exact",
                "models": [
                    {
                        "name": "phobert_base_v2",
                        "local_path": "local_toks/phobert",
                        "enabled": True,
                    },
                    {"name": "bamibert", "local_path": None, "enabled": False},
                ],
            }
        },
        repo_root=tmp_repo,
    )
    skipped_out = analyze_token_lengths(corpus, cfg_missing_warn, repo_root=tmp_repo)
    assert skipped_out.has_any_valid_measurement is False
    by_name = {m.model_name: m for m in skipped_out.result.models}
    assert by_name["phobert_base_v2"].status == "skipped"
    assert by_name["phobert_base_v2"].skip_reason == "missing_local_tokenizer"
    assert by_name["phobert_base_v2"].chunk_count_stats is None
    assert by_name["phobert_base_v2"].total_content_tokens == 0
    assert all(
        v is None
        for v in by_name["phobert_base_v2"].overflow_rates_by_threshold.values()
    )
    assert by_name["bamibert"].status == "skipped"
    assert by_name["bamibert"].skip_reason == "disabled_in_config"

    # Model disabled không gây lỗi ngay cả khi missing_tokenizer_policy='fail'
    cfg_disabled_fail = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": True},
                "missing_tokenizer_policy": "fail",
            }
        },
        repo_root=tmp_repo,
    )
    out_dfail = analyze_token_lengths(corpus, cfg_disabled_fail, repo_root=tmp_repo)
    assert out_dfail.result.tfidf is not None
    assert out_dfail.result.tfidf.status == "completed"

    # Model exact bật nhưng thiếu local_path với policy='fail' -> TokenizerUnavailableError
    cfg_fail = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "missing_tokenizer_policy": "fail",
                "models": [{"name": "phobert_base_v2", "enabled": True}],
            }
        },
        repo_root=tmp_repo,
    )
    with pytest.raises(TokenizerUnavailableError, match="missing_local_tokenizer_path"):
        analyze_token_lengths(corpus, cfg_fail, repo_root=tmp_repo)

    # Duplicate hoặc counter không khớp spec -> TokenAnalysisContractError
    dup_c1 = _FixedCounter(
        model_name="bamibert",
        checkpoint_id="Qualcomm-AI-Research/BamiBERT",
        is_exact=True,
        word_segmentation="none",
        special_tokens=2,
        count_fn=lambda _: 5,
    )
    with pytest.raises(
        TokenAnalysisContractError, match="duplicate_counter_model_name"
    ):
        analyze_token_lengths(corpus, cfg_bami_only, counters=[dup_c1, dup_c1])
    bad_spec_c = _FixedCounter(
        model_name="bamibert",
        checkpoint_id="Qualcomm-AI-Research/BamiBERT",
        is_exact=False,
        word_segmentation="none",
        special_tokens=2,
        count_fn=lambda _: 5,
    )
    with pytest.raises(TokenAnalysisContractError, match="counter_spec_mismatch"):
        analyze_token_lengths(corpus, cfg_bami_only, counters=[bad_spec_c])


def test_lightweight_estimator_rounding_and_chunk_boundaries(tmp_repo: Path) -> None:
    """Kiểm LightweightTokenEstimator (làm tròn nửa đơn vị) và toàn bộ biên chunk + mô phỏng sliding window."""
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "models": [{"name": "lightweight_whitespace_1_5x", "enabled": True}],
            }
        },
        repo_root=tmp_repo,
    )
    est_spec = next(
        m for m in cfg.token_analysis.models if m.name == "lightweight_whitespace_1_5x"
    )
    est = LightweightTokenEstimator(est_spec)
    assert est.is_exact is False
    assert est.count_tokens("mot hai ba bon") == TokenCountMeasurement(6, 8)
    assert est.count_tokens("mot") == TokenCountMeasurement(2, 4)  # round(1.5) == 2
    assert est.count_tokens("mot hai ba") == TokenCountMeasurement(
        4, 6
    )  # round(4.5) == 4

    # Bảng biên chunking M=256, S=2, O=64 -> B=254, stride=190
    expected_table = [
        (0, 0),
        (1, 1),
        (254, 1),
        (255, 2),
        (444, 2),
        (445, 3),
    ]
    for c_val, exp_chunks in expected_table:
        assert (
            estimate_chunk_count(c_val, 256, special_tokens=2, overlap_tokens=64)
            == exp_chunks
        )

    # Đối chứng bằng mô phỏng cửa sổ trượt độc lập
    def _sliding_window_oracle(c: int, m: int, s: int, o: int) -> int:
        if c == 0:
            return 0
        b = m - s
        pos = 0
        chunks = 0
        while pos < c:
            chunks += 1
            if pos + b >= c:
                break
            pos += b - o
        return chunks

    for m, s, o in ((256, 2, 64), (256, 2, 0), (256, 2, 253), (2048, 2, 64)):
        for c in (0, 1, 2, m - s - 1, m - s, m - s + 1, 444, 445, 2046, 2047, 5000):
            assert estimate_chunk_count(
                c, m, special_tokens=s, overlap_tokens=o
            ) == _sliding_window_oracle(c, m, s, o)

    assert estimate_chunk_count(
        1_000_000, 256, special_tokens=2, overlap_tokens=64
    ) == (1 + ((1_000_000 - 254 + 189) // 190))

    for bad_call in (
        lambda: estimate_chunk_count(10, 256, special_tokens=2, overlap_tokens=254),
        lambda: estimate_chunk_count(10, 2, special_tokens=2, overlap_tokens=0),
        lambda: estimate_chunk_count(-1, 256, special_tokens=2, overlap_tokens=64),
        lambda: estimate_chunk_count(10, 256, special_tokens=-1, overlap_tokens=0),
        lambda: estimate_chunk_count(10, 256, special_tokens=2, overlap_tokens=-1),
        lambda: estimate_chunk_count(True, 256),  # type: ignore[arg-type]
    ):
        with pytest.raises((TypeError, ValueError)):
            bad_call()

    # Kiểm thử tập [0, 1, 254, 255, 444, 445] -> n=5, overflow@256=3/5, overflow@512=0/5, sum C=1399, chunks=9
    c_values = [0, 1, 254, 255, 444, 445]
    recs = [
        _make_record(i + 1, cluster_id=f"dup_{i + 1:04d}", edited_text=f"doc_{c}")
        for i, c in enumerate(c_values)
    ]
    c_map = {f"doc_{c}": c for c in c_values}
    cfg_est_off = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "models": [
                    {"name": "phobert_base_v2", "enabled": True},
                ],
            }
        },
        repo_root=tmp_repo,
    )
    exact_dummy = _FixedCounter(
        model_name="phobert_base_v2",
        checkpoint_id="vinai/phobert-base-v2",
        is_exact=True,
        word_segmentation="pyvi",
        special_tokens=2,
        count_fn=lambda txt: c_map[txt],
        fingerprint="a" * 64,
    )
    out = analyze_token_lengths(
        _build_corpus(recs), cfg_est_off, counters=[exact_dummy]
    )
    msum = next(m for m in out.result.models if m.model_name == "phobert_base_v2")
    assert msum.total_content_tokens == 1399
    assert msum.overflow_rates_by_threshold[256] == pytest.approx(3.0 / 5.0)
    assert msum.overflow_rates_by_threshold[512] == pytest.approx(0.0)
    assert msum.chunk_count_stats is not None
    assert msum.chunk_count_stats.count == 5
    ov_df = out.token_overflow_df
    ckpt_pref = ov_df[
        (ov_df["scope"] == "cluster_rep")
        & (ov_df["variant"] == "preferred")
        & (ov_df["scenario_kind"] == "checkpoint")
    ].iloc[0]
    assert int(ckpt_pref["n_valid"]) == 5
    assert int(ckpt_pref["n_zero_content"]) == 1
    assert int(ckpt_pref["n_overflow"]) == 3
    assert int(ckpt_pref["chunk_count_total"]) == 9

    # Ca mẫu số 0 (chỉ C=0) -> overflow_rate = None
    zero_only_out = analyze_token_lengths(
        _build_corpus([_make_record(1, cluster_id="dup_0001", edited_text="doc_0")]),
        cfg_est_off,
        counters=[exact_dummy],
    )
    z_sum = next(
        m for m in zero_only_out.result.models if m.model_name == "phobert_base_v2"
    )
    assert z_sum.overflow_rates_by_threshold[256] is None
    assert z_sum.chunk_count_stats is None


def test_bamibert_2048_vs_deployment_cap_512_and_1024(tmp_repo: Path) -> None:
    """BamiBERT C=600, S=2, O=64: checkpoint 2048 cho 1 chunk, cap 512 cho 2 chunk, không đổi C hay T cố định."""
    recs = [
        _make_record(1, cluster_id="dup_0001", edited_text="len_600"),
        _make_record(2, cluster_id="dup_0002", edited_text="len_510"),
        _make_record(3, cluster_id="dup_0003", edited_text="len_511"),
        _make_record(4, cluster_id="dup_0004", edited_text="len_2046"),
        _make_record(5, cluster_id="dup_0005", edited_text="len_2047"),
    ]
    c_map = {
        "len_600": 600,
        "len_510": 510,
        "len_511": 511,
        "len_2046": 2046,
        "len_2047": 2047,
    }
    bami_counter = _FixedCounter(
        model_name="bamibert",
        checkpoint_id="Qualcomm-AI-Research/BamiBERT",
        is_exact=True,
        word_segmentation="none",
        special_tokens=2,
        count_fn=lambda txt: c_map[txt],
        fingerprint="b" * 64,
    )

    cfg_512 = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "models": [
                    {
                        "name": "bamibert",
                        "deployment_eval_cap": 512,
                        "enabled": True,
                    }
                ],
            }
        },
        repo_root=tmp_repo,
    )
    out_512 = analyze_token_lengths(
        _build_corpus(recs), cfg_512, counters=[bami_counter]
    )
    ov_512 = out_512.token_overflow_df
    pref_ov = ov_512[
        (ov_512["scope"] == "cluster_rep") & (ov_512["variant"] == "preferred")
    ]
    ckpt_row = pref_ov[pref_ov["scenario_kind"] == "checkpoint"].iloc[0]
    cap_row = pref_ov[pref_ov["scenario_kind"] == "deployment_cap"].iloc[0]
    assert int(ckpt_row["threshold_tokens"]) == 2048
    assert (
        int(ckpt_row["n_overflow"]) == 1
    )  # Chỉ len_2047 (L=2049 > 2048; len_2046 có L=2048 vừa)
    assert int(cap_row["threshold_tokens"]) == 512
    assert int(cap_row["n_overflow"]) == 4  # 511, 600, 2046, 2047 tràn; 510 (L=512) vừa

    # Kiểm riêng C=600
    single_600_out = analyze_token_lengths(
        _build_corpus([recs[0]]), cfg_512, counters=[bami_counter]
    )
    s_pref = single_600_out.token_overflow_df[
        (single_600_out.token_overflow_df["scope"] == "cluster_rep")
        & (single_600_out.token_overflow_df["variant"] == "preferred")
    ]
    assert (
        int(
            s_pref[s_pref["scenario_kind"] == "checkpoint"]["chunk_count_total"].iloc[0]
        )
        == 1
    )
    assert (
        int(s_pref[s_pref["scenario_kind"] == "checkpoint"]["n_overflow"].iloc[0]) == 0
    )
    assert (
        int(
            s_pref[s_pref["scenario_kind"] == "deployment_cap"][
                "chunk_count_total"
            ].iloc[0]
        )
        == 2
    )
    assert (
        int(s_pref[s_pref["scenario_kind"] == "deployment_cap"]["n_overflow"].iloc[0])
        == 1
    )

    # Đổi sang cap=1024 giữ nguyên C và các ngưỡng comparison
    cfg_1024 = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "models": [
                    {
                        "name": "bamibert",
                        "deployment_eval_cap": 1024,
                        "enabled": True,
                    }
                ],
            }
        },
        repo_root=tmp_repo,
    )
    out_1024 = analyze_token_lengths(
        _build_corpus(recs), cfg_1024, counters=[bami_counter]
    )
    b_512 = next(m for m in out_512.result.models if m.model_name == "bamibert")
    b_1024 = next(m for m in out_1024.result.models if m.model_name == "bamibert")
    assert b_512.total_content_tokens == b_1024.total_content_tokens
    assert b_512.overflow_rates_by_threshold == b_1024.overflow_rates_by_threshold
    assert b_1024.deployment_eval_cap == 1024


def test_gate3_readiness_logic_and_disqualifiers(tmp_repo: Path) -> None:
    """Kiểm đủ điều kiện Gate 3: mock/estimator/trial/thiếu model/lệch mẫu số giữ False; simulated real mới True."""
    from vov_data_analysis.transcript_stats import compute_distribution_summary

    cfg_both = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "expected_processed_records_sha256": "c" * 64,
                "models": [
                    {
                        "name": "phobert_base_v2",
                        "local_path": "local_toks/phobert",
                        "expected_core_resource_sha256": "1" * 64,
                        "enabled": True,
                    },
                    {
                        "name": "bamibert",
                        "local_path": "local_toks/bamibert",
                        "expected_core_resource_sha256": "2" * 64,
                        "enabled": True,
                    },
                ],
            }
        },
        repo_root=tmp_repo,
    )

    def _mk_summary(name: str, ckpt: str, seg: str, mlen: int) -> TokenizerModelSummary:
        return TokenizerModelSummary(
            model_name=name,
            checkpoint_id=ckpt,
            status="completed",
            is_exact=True,
            word_segmentation=seg,  # type: ignore[arg-type]
            checkpoint_max_length=mlen,
            special_tokens=2,
            overflow_rates_by_threshold={256: 0.0, 512: 0.0, 1024: 0.0, 2048: 0.0},
            chunk_count_stats=compute_distribution_summary([1]),
            total_content_tokens=10,
        )

    pho_sum = _mk_summary("phobert_base_v2", "vinai/phobert-base-v2", "pyvi", 256)
    bami_sum = _mk_summary("bamibert", "Qualcomm-AI-Research/BamiBERT", "none", 2048)
    keys_ok = frozenset({("rec_1", "edited")})
    base_fps = {
        "phobert_base_v2": "a" * 64,
        "bamibert": "b" * 64,
        "phobert_base_v2.core_resource_sha256": "1" * 64,
        "bamibert.core_resource_sha256": "2" * 64,
    }
    base_core_digs = {"phobert_base_v2": "1" * 64, "bamibert": "2" * 64}
    base_dirs = {
        "phobert_base_v2": tmp_repo / "local_toks" / "phobert",
        "bamibert": tmp_repo / "local_toks" / "bamibert",
    }

    # 1. Mô phỏng đủ 2 encoder thật khớp mẫu số & không phải trial/injected -> True
    pr, al, g3, warn = evaluate_gate3_readiness(
        specs=cfg_both.token_analysis.models,
        model_summaries=[pho_sum, bami_sum],
        real_tokenizer_flags={"phobert_base_v2": True, "bamibert": True},
        resource_fingerprints=base_fps,
        core_resource_digests=base_core_digs,
        resolved_local_dirs=base_dirs,
        valid_pref_keys_by_model={"phobert_base_v2": keys_ok, "bamibert": keys_ok},
        is_trial_input=False,
        using_injected_counters=False,
        corpus_provenance_verified=True,
    )
    assert (pr, al, g3, warn) == (True, True, True, ())

    # 2. Lệch mẫu hợp lệ giữa 2 encoder -> aligned=False, gate3=False + warning
    pr2, al2, g3_2, warn2 = evaluate_gate3_readiness(
        specs=cfg_both.token_analysis.models,
        model_summaries=[pho_sum, bami_sum],
        real_tokenizer_flags={"phobert_base_v2": True, "bamibert": True},
        resource_fingerprints=base_fps,
        core_resource_digests=base_core_digs,
        resolved_local_dirs=base_dirs,
        valid_pref_keys_by_model={
            "phobert_base_v2": keys_ok,
            "bamibert": frozenset({("rec_2", "edited")}),
        },
        is_trial_input=False,
        using_injected_counters=False,
        corpus_provenance_verified=True,
    )
    assert pr2 is True
    assert al2 is False
    assert g3_2 is False
    assert "priority_encoder_valid_sample_mismatch" in warn2

    # 3. Mock (real=False), Trial, Injected counter, hoặc chỉ có 1 model -> False
    for bad_kwargs in (
        {"real_tokenizer_flags": {"phobert_base_v2": False, "bamibert": True}},
        {"is_trial_input": True},
        {"using_injected_counters": True},
        {"model_summaries": [pho_sum]},
        {"corpus_provenance_verified": False},
        {
            "valid_pref_keys_by_model": {
                "phobert_base_v2": frozenset(),
                "bamibert": keys_ok,
            }
        },
    ):
        base_kw: dict[str, Any] = {
            "specs": cfg_both.token_analysis.models,
            "model_summaries": [pho_sum, bami_sum],
            "real_tokenizer_flags": {"phobert_base_v2": True, "bamibert": True},
            "resource_fingerprints": dict(base_fps),
            "core_resource_digests": dict(base_core_digs),
            "resolved_local_dirs": dict(base_dirs),
            "valid_pref_keys_by_model": {
                "phobert_base_v2": keys_ok,
                "bamibert": keys_ok,
            },
            "is_trial_input": False,
            "using_injected_counters": False,
            "corpus_provenance_verified": True,
        }
        base_kw.update(bad_kwargs)
        _, _, g3_bad, _ = evaluate_gate3_readiness(**base_kw)
        assert g3_bad is False


# ---------------------------------------------------------------------------
# Nhóm C: TF-IDF & Qwen3-8B
# ---------------------------------------------------------------------------


def test_tfidf_ngram_reference_table_nfc_nfd_and_no_fit_spy(
    tmp_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kiểm định 5 ca TF-IDF U/G/F/D, NFC==NFD, chặn fit/transform và không nhập pyvi/transformers."""
    import unicodedata

    from sklearn.feature_extraction.text import TfidfVectorizer

    def _forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Phase 03 TF-IDF branch must never call fit or transform.")

    monkeypatch.setattr(TfidfVectorizer, "fit", _forbidden)
    monkeypatch.setattr(TfidfVectorizer, "fit_transform", _forbidden)
    monkeypatch.setattr(TfidfVectorizer, "transform", _forbidden)
    monkeypatch.setitem(sys.modules, "transformers", None)  # type: ignore[arg-type]
    monkeypatch.setitem(sys.modules, "pyvi", None)  # type: ignore[arg-type]

    expected_rows = [
        ("Lãi suất lãi suất", 4, 3, 7, 4),
        ("VOV 1, AI!", 3, 2, 5, 5),
        ("Ngân hàng giảm lãi suất.", 5, 4, 9, 9),
        ("A", 1, 0, 1, 1),
        ("!!!", 0, 0, 0, 0),
    ]
    for text, exp_u, exp_g, exp_f, exp_d in expected_rows:
        meas_nfc = count_tfidf_ngrams_for_text(unicodedata.normalize("NFC", text))
        meas_nfd = count_tfidf_ngrams_for_text(unicodedata.normalize("NFD", text))
        assert (
            meas_nfc.unigram_count,
            meas_nfc.bigram_count,
            meas_nfc.total_ngram_count,
            meas_nfc.distinct_ngram_count,
        ) == (exp_u, exp_g, exp_f, exp_d)
        assert meas_nfc == meas_nfd

    cfg_tfidf_only = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
    )
    recs = [
        _make_record(i + 1, cluster_id=f"dup_{i + 1:04d}", edited_text=text)
        for i, (text, *_rest) in enumerate(expected_rows)
    ]
    out = analyze_token_lengths(_build_corpus(recs), cfg_tfidf_only)
    assert out.result.tfidf is not None
    assert out.result.tfidf.status == "completed"
    assert out.result.tfidf.n_measured == 5
    assert out.result.tfidf.n_zero_feature_docs == 1
    assert out.result.tfidf.zero_feature_ratio == pytest.approx(1.0 / 5.0)
    assert out.result.tfidf.total_unigrams == 13
    assert out.result.tfidf.total_bigrams == 9
    assert out.result.tfidf.total_ngrams == 22
    assert out.result.tfidf.vocab_or_idf_fitted is False
    assert out.token_overflow_df.empty
    assert list(out.tfidf_ngrams_df.columns) == list(TFIDF_NGRAMS_COLUMNS)


def test_qwen3_8b_prompt_budget_mock_template_bounds_and_errors(tmp_repo: Path) -> None:
    """Kiểm Qwen3-8B mock template, đối chứng tokenize=False, ngưỡng H/A, R=0 và thiếu template."""
    # Kiểm cấu trúc messages zero-shot (2) & few-shot (6)
    zs_msgs = build_qwen_prompt_messages("Tin tuc hom nay", "zero_shot_proxy_v1")
    fs_msgs = build_qwen_prompt_messages("Tin tuc hom nay", "few_shot_proxy_v1")
    assert len(zs_msgs) == 2
    assert len(fs_msgs) == 6
    assert sum(1 for m in fs_msgs if "Tin tuc hom nay" in m["content"]) == 1
    assert zs_msgs[-1]["content"] == "Transcript:\nTin tuc hom nay"

    spy_tok = _SpyHFTokenizer()
    recs = [
        _make_record(1, cluster_id="dup_0001", edited_text="mot hai ba"),
        _make_record(
            2, cluster_id="dup_0002", edited_text="   ."
        ),  # raw R=1 vẫn có token
    ]
    # Kiểm tokenize=False rồi encode(add_special_tokens=False) vs apply_chat_template(tokenize=True)
    rendered = spy_tok.apply_chat_template(
        zs_msgs,
        tokenize=False,
        add_generation_prompt=True,
        enable_thinking=False,
    )
    assert isinstance(rendered, str)
    assert "<|im_start|> assistant <nothink>" in rendered
    assert len(spy_tok.encode(rendered, add_special_tokens=False)) + 1 == len(
        spy_tok.apply_chat_template(
            zs_msgs,
            tokenize=True,
            add_generation_prompt=True,
            enable_thinking=False,
        )
    )
    # Kiểm tra phi tuyến: tổng đếm từng mảnh nhỏ khác tổng toàn prompt
    piecewise_sum = sum(
        len(spy_tok.encode(m["content"], add_special_tokens=False)) for m in zs_msgs
    )
    full_p = len(
        spy_tok.apply_chat_template(
            zs_msgs,
            tokenize=True,
            add_generation_prompt=True,
            enable_thinking=False,
        )
    )
    assert piecewise_sum != full_p

    # Kiểm ngưỡng H=32768, A=64 với P=32703, 32704, 32705 và runtime H=8192 với P=8140 (shortfall 12)
    class _BudgetSpyTokenizer(_SpyHFTokenizer):
        def __init__(
            self, p_by_tag: dict[str, int], raw_by_tag: dict[str, int]
        ) -> None:
            super().__init__()
            self._p_by_tag = p_by_tag
            self._raw_by_tag = raw_by_tag

        def encode(
            self,
            text: str,
            *,
            add_special_tokens: bool = True,
            truncation: bool = False,
            padding: bool = False,
        ) -> list[int]:
            self.encode_calls.append(
                {"text": text, "add_special_tokens": add_special_tokens}
            )
            r_len = self._raw_by_tag[text]
            return [1] * r_len

        def apply_chat_template(
            self,
            messages: list[dict[str, str]],
            *,
            tokenize: bool = True,
            add_generation_prompt: bool = False,
            enable_thinking: bool = True,
            truncation: bool = False,
            padding: bool = False,
            return_dict: bool = False,
        ) -> list[int]:
            assert add_generation_prompt is True
            assert enable_thinking is False
            assert truncation is False
            assert padding is False
            assert return_dict is False
            last_content = messages[-1]["content"]
            raw_text = last_content.removeprefix("Transcript:\n")
            p_len = self._p_by_tag[raw_text]
            return [9] * p_len

    # Ca 1: H=32768, A=64, P in {32703, 32704, 32705} -> remaining in {1, 0, -1}, 1/3 tràn
    b_tok1 = _BudgetSpyTokenizer(
        p_by_tag={"d1": 32703, "d2": 32704, "d3": 32705, "d_zero": 50},
        raw_by_tag={"d1": 100, "d2": 100, "d3": 100, "d_zero": 0},
    )
    cfg_q1 = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "qwen3_8b": {
                    "enabled": True,
                    "prompt_profiles": ["zero_shot_proxy_v1"],
                },
            }
        },
        repo_root=tmp_repo,
    )
    recs_q1 = [
        _make_record(1, cluster_id="dup_0001", edited_text="d1"),
        _make_record(2, cluster_id="dup_0002", edited_text="d2"),
        _make_record(3, cluster_id="dup_0003", edited_text="d3"),
        _make_record(4, cluster_id="dup_0004", edited_text="d_zero"),
    ]
    out_q1 = analyze_token_lengths(
        _build_corpus(recs_q1), cfg_q1, qwen_tokenizer_loader=lambda *a, **kw: b_tok1
    )
    # R chỉ đếm đúng 1 lần mỗi doc (4 docs) và add_special_tokens=False
    assert len(b_tok1.encode_calls) == 4
    assert all(c["add_special_tokens"] is False for c in b_tok1.encode_calls)
    qsum1 = out_q1.result.qwen3_8b
    assert qsum1 is not None
    assert qsum1.status == "completed"
    assert qsum1.n_zero_raw == 1
    assert qsum1.n_valid_raw == 3
    p1 = qsum1.profiles[0]
    assert p1.n_valid == 3
    assert p1.n_overflow == 1
    assert p1.overflow_rate == pytest.approx(1.0 / 3.0)
    assert p1.remaining_budget_stats is not None
    assert p1.remaining_budget_stats.min == pytest.approx(-1.0)
    assert p1.remaining_budget_stats.max == pytest.approx(1.0)
    assert p1.shortfall_tokens_stats is not None
    assert p1.shortfall_tokens_stats.max == pytest.approx(1.0)
    assert list(out_q1.qwen_prompt_budget_df.columns) == list(
        QWEN_PROMPT_BUDGET_COLUMNS
    )
    assert out_q1.token_overflow_df.empty  # Không có chunk row cho Qwen

    # Ca 2: P=8140, H_runtime=8192, A=64 -> thiếu 12 ở runtime nhưng vẫn vừa native 32768
    b_tok2 = _BudgetSpyTokenizer(p_by_tag={"d8k": 8140}, raw_by_tag={"d8k": 7900})
    cfg_q2 = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "qwen3_8b": {
                    "enabled": True,
                    "runtime_context": 8192,
                    "prompt_profiles": ["zero_shot_proxy_v1"],
                },
            }
        },
        repo_root=tmp_repo,
    )
    out_q2 = analyze_token_lengths(
        _build_corpus([_make_record(1, cluster_id="dup_0001", edited_text="d8k")]),
        cfg_q2,
        qwen_tokenizer_loader=lambda *a, **kw: b_tok2,
    )
    assert out_q2.result.qwen3_8b is not None
    by_limit = {p.limit_kind: p for p in out_q2.result.qwen3_8b.profiles}
    assert by_limit["native_context"].n_overflow == 0
    assert by_limit["runtime_context"].n_overflow == 1
    assert by_limit["runtime_context"].remaining_budget_stats is not None
    assert by_limit["runtime_context"].remaining_budget_stats.min == pytest.approx(
        -12.0
    )
    assert by_limit["runtime_context"].shortfall_tokens_stats is not None
    assert by_limit["runtime_context"].shortfall_tokens_stats.max == pytest.approx(12.0)

    # Ca 3: Thiếu chat_template -> giữ raw (partial_raw_only) dưới warn_and_skip_exact, lỗi dưới fail
    no_tpl_tok = _SpyHFTokenizer(raise_missing_template=True)
    out_notpl = analyze_token_lengths(
        _build_corpus(recs[:1]),
        cfg_q1,
        qwen_tokenizer_loader=lambda *a, **kw: no_tpl_tok,
    )
    assert out_notpl.result.qwen3_8b is not None
    assert out_notpl.result.qwen3_8b.status == "partial_raw_only"
    assert out_notpl.result.qwen3_8b.raw_status == "completed"
    assert out_notpl.result.qwen3_8b.profiles[0].status == "skipped"
    assert out_notpl.result.qwen3_8b.profiles[0].skip_reason == "missing_chat_template"

    cfg_qfail = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "missing_tokenizer_policy": "fail",
                "qwen3_8b": {"enabled": True},
            }
        },
        repo_root=tmp_repo,
    )
    with pytest.raises(TokenizerUnavailableError, match="missing_chat_template"):
        analyze_token_lengths(
            _build_corpus(recs[:1]),
            cfg_qfail,
            qwen_tokenizer_loader=lambda *a, **kw: no_tpl_tok,
        )

    # Ca 4: Kiểu trả về sai của apply_chat_template là lỗi hợp đồng (phải fail cả với warn_and_skip_exact)
    bad_ret_tok = _SpyHFTokenizer()
    bad_ret_tok.apply_chat_template = lambda *a, **kw: {"input_ids": [1, 2]}  # type: ignore[method-assign]
    with pytest.raises(TokenAnalysisContractError, match="invalid_tokenizer_output"):
        analyze_token_lengths(
            _build_corpus(recs[:1]),
            cfg_q1,
            qwen_tokenizer_loader=lambda *a, **kw: bad_ret_tok,
        )


# ---------------------------------------------------------------------------
# Nhóm D: Tích hợp Pipeline/CLI, Kiểm định Bảng Report, PII & Hồi quy
# ---------------------------------------------------------------------------


def test_cli_pipeline_step05_file_sets_roundtrip_manifest_and_overwrite_rollback(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    load_synthetic_sample: Callable[[], list[ProcessedRecord]],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Chạy CLI trên tmp_repo: mặc định 5 file, đủ 4 nhánh 8 file, 4 module, tắt CSV, round-trip và rollback."""
    normalized_recs: list[ProcessedRecord] = []
    for rec in load_synthetic_sample():
        if rec.dedup_source_variant == "edited" and rec.edited_text is not None:
            fixed_hash: str | None = compute_exact_text_hash(
                normalize_for_exact_match(rec.edited_text)
            )
        elif rec.dedup_source_variant == "original" and rec.original_text is not None:
            fixed_hash = compute_exact_text_hash(
                normalize_for_exact_match(rec.original_text)
            )
        else:
            fixed_hash = None
        normalized_recs.append(
            ProcessedRecord.model_validate(
                rec.model_dump(mode="python") | {"exact_text_hash": fixed_hash}
            )
        )
    publish_phase02_outputs(tmp_repo, normalized_recs)
    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"

    load_calls = 0
    real_loader = pipeline_mod.load_verified_corpus

    def _counting_loader(*args: Any, **kwargs: Any) -> LoadedCorpus:
        nonlocal load_calls
        load_calls += 1
        return real_loader(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "load_verified_corpus", _counting_loader)

    # 1. Mặc định (chỉ TF-IDF bật) chạy transcript_stats + token_analysis -> 5 file (2 CSV + 3 JSON)
    out_def_rel = "artifacts/reports/step05_default"
    rc_def = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            out_def_rel,
            "--modules",
            "transcript_stats",
            "token_analysis",
        ],
        repo_root=tmp_repo,
    )
    captured_def = capsys.readouterr()
    assert rc_def == 0, captured_def.err
    assert load_calls == 1

    out_def_dir = tmp_repo / out_def_rel
    def_files = {
        p.relative_to(out_def_dir).as_posix()
        for p in out_def_dir.rglob("*")
        if p.is_file()
    }
    assert def_files == {
        "tables/transcript_lengths.csv",
        "tables/tfidf_ngrams.csv",
        "eda_summary.json",
        "run_metadata.json",
        "eda_manifest.json",
    }

    summary_def = EdaSummaryReport.model_validate_json(
        (out_def_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    assert summary_def.technical_status == TechnicalStatus.PARTIAL
    assert summary_def.review_status == ReviewStatus.PENDING_HUMAN_REVIEW
    assert (
        sum(r.status == ModuleRunState.COMPLETED for r in summary_def.module_executions)
        == 2
    )
    assert (
        sum(r.status == ModuleRunState.NOT_RUN for r in summary_def.module_executions)
        == 5
    )
    assert (
        sum(r.status == ModuleRunState.SKIPPED for r in summary_def.module_executions)
        == 1
    )
    assert summary_def.token_analysis is not None
    assert summary_def.token_analysis.gate3_ready_for_decision is False

    # Kiểm chứng JSON Schema Draft 2020-12
    validator = jsonschema.Draft202012Validator(export_eda_report_json_schema())
    validator.validate(
        json.loads((out_def_dir / "eda_summary.json").read_text(encoding="utf-8"))
    )

    # Kiểm tra int keys trong overflow_rates_by_threshold sau JSON round-trip
    manifest_def = EdaOutputManifest.model_validate_json(
        (out_def_dir / MANIFEST_FILENAME).read_text(encoding="utf-8")
    )
    for item in manifest_def.artifacts:
        disk_bytes = (out_def_dir / item.relative_path).read_bytes()
        assert len(disk_bytes) == item.bytes
        assert hashlib.sha256(disk_bytes).hexdigest() == item.sha256

    # Chống ghi đè mặc định
    rc_no_overwrite = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            out_def_rel,
            "--modules",
            "transcript_stats",
        ],
        repo_root=tmp_repo,
    )
    capsys.readouterr()
    assert rc_no_overwrite == 1

    # Rollback khi --force-overwrite gặp lỗi
    before_digest = (out_def_dir / "eda_manifest.json").read_bytes()
    with monkeypatch.context() as mctx:
        mctx.setattr(
            report_mod,
            "_atomic_write_bytes",
            lambda p, data: (_ for _ in ()).throw(OSError("Simulated failure")),
        )
        rc_rb = cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                out_def_rel,
                "--modules",
                "transcript_stats",
                "--force-overwrite",
            ],
            repo_root=tmp_repo,
        )
        capsys.readouterr()
        assert rc_rb == 1
    assert (out_def_dir / "eda_manifest.json").read_bytes() == before_digest

    # 2. Chạy đủ cả 4 module đã đăng ký -> 1 lần load, 4 completed, 3 not_run, 1 skipped
    out_4mod_rel = "artifacts/reports/step05_four_modules"
    rc_4mod = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            out_4mod_rel,
            "--modules",
            "corpus_stats",
            "transcript_stats",
            "token_analysis",
            "dedup_audit",
        ],
        repo_root=tmp_repo,
    )
    captured_4 = capsys.readouterr()
    assert rc_4mod == 0, captured_4.err
    assert load_calls == 4
    summary_4 = EdaSummaryReport.model_validate_json(
        (tmp_repo / out_4mod_rel / "eda_summary.json").read_text(encoding="utf-8")
    )
    assert (
        sum(r.status == ModuleRunState.COMPLETED for r in summary_4.module_executions)
        == 4
    )
    assert (
        sum(r.status == ModuleRunState.NOT_RUN for r in summary_4.module_executions)
        == 3
    )
    assert (
        sum(r.status == ModuleRunState.SKIPPED for r in summary_4.module_executions)
        == 1
    )

    # 3. Bật đủ cả 4 nhánh bằng fixture offline -> đủ đúng 8 file (5 CSV + 3 JSON)
    _copy_mock_tokenizer(tmp_repo / "local_toks" / "phobert")
    _copy_mock_tokenizer(tmp_repo / "local_toks" / "bamibert")
    _copy_mock_tokenizer(tmp_repo / "local_toks" / "qwen3_8b")
    fake_tf = types.ModuleType("transformers")
    fake_tf.__version__ = "4.51.0-spy"  # type: ignore[attr-defined]

    class _FakeAuto:
        @staticmethod
        def from_pretrained(path_arg: str, **kwargs: Any) -> _SpyHFTokenizer:
            return _SpyHFTokenizer()

    fake_tf.AutoTokenizer = _FakeAuto  # type: ignore[attr-defined]
    fake_pyvi = types.ModuleType("pyvi")
    fake_pyvi.__version__ = "0.1.1-spy"  # type: ignore[attr-defined]
    fake_pyvi.ViTokenizer = _FakeWhitespacePyVi  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "transformers", fake_tf)
    monkeypatch.setitem(sys.modules, "pyvi", fake_pyvi)

    all4_local = tmp_repo / "configs" / "all4.local.yaml"
    all4_local.write_text(
        (
            "token_analysis:\n"
            "  tfidf:\n"
            "    enabled: true\n"
            "  qwen3_8b:\n"
            "    enabled: true\n"
            "    local_path: local_toks/qwen3_8b\n"
            "  models:\n"
            "    - name: phobert_base_v2\n"
            "      local_path: local_toks/phobert\n"
            "      enabled: true\n"
            "    - name: bamibert\n"
            "      local_path: local_toks/bamibert\n"
            "      enabled: true\n"
        ),
        encoding="utf-8",
    )
    out_all8_rel = "artifacts/reports/step05_all8"
    rc_all8 = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(all4_local),
            "--output-dir",
            out_all8_rel,
            "--modules",
            "transcript_stats",
            "token_analysis",
        ],
        repo_root=tmp_repo,
    )
    captured_all8 = capsys.readouterr()
    assert rc_all8 == 0, captured_all8.err
    out_all8_dir = tmp_repo / out_all8_rel
    all8_files = {
        p.relative_to(out_all8_dir).as_posix()
        for p in out_all8_dir.rglob("*")
        if p.is_file()
    }
    assert all8_files == {
        "tables/transcript_lengths.csv",
        "tables/token_lengths.csv",
        "tables/token_overflow.csv",
        "tables/tfidf_ngrams.csv",
        "tables/qwen_prompt_budget.csv",
        "eda_summary.json",
        "run_metadata.json",
        "eda_manifest.json",
    }
    summary_all8 = EdaSummaryReport.model_validate_json(
        (out_all8_dir / "eda_summary.json").read_text(encoding="utf-8")
    )
    assert summary_all8.token_analysis is not None
    # Int keys trong overflow_rates_by_threshold sau JSON round-trip
    phobert_sum = next(
        m
        for m in summary_all8.token_analysis.models
        if m.model_name == "phobert_base_v2"
    )
    assert all(isinstance(k, int) for k in phobert_sum.overflow_rates_by_threshold)
    # Mock tokenizer không được tính là đủ điều kiện Gate 3 thật
    assert summary_all8.token_analysis.gate3_ready_for_decision is False

    # 4. Tắt export_csv_tables -> chỉ có 3 JSON
    nocsv_local = tmp_repo / "configs" / "nocsv.local.yaml"
    nocsv_local.write_text("reporting:\n  export_csv_tables: false\n", encoding="utf-8")
    out_nocsv_rel = "artifacts/reports/step05_nocsv"
    rc_nocsv = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(nocsv_local),
            "--output-dir",
            out_nocsv_rel,
            "--modules",
            "transcript_stats",
            "token_analysis",
        ],
        repo_root=tmp_repo,
    )
    captured_nocsv = capsys.readouterr()
    assert rc_nocsv == 0, captured_nocsv.err
    nocsv_files = {
        p.relative_to(tmp_repo / out_nocsv_rel).as_posix()
        for p in (tmp_repo / out_nocsv_rel).rglob("*")
        if p.is_file()
    }
    assert nocsv_files == {"eda_summary.json", "run_metadata.json", "eda_manifest.json"}

    # 5. --validate-config và --dry-run không gọi tokenizer và không ghi báo cáo
    called_tok = False
    monkeypatch.setattr(
        fake_tf.AutoTokenizer,
        "from_pretrained",
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("Must not load tokenizer")
        ),
    )
    assert not called_tok
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(all4_local),
                "--validate-config",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--local-config",
                str(all4_local),
                "--dry-run",
            ],
            repo_root=tmp_repo,
        )
        == 0
    )
    capsys.readouterr()

    # Các cờ CLI bị chặn với exit code 2
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--modules",
                "transcript_stats",
                "--modules",
                "token_analysis",
            ],
            repo_root=tmp_repo,
        )
        == 2
    )
    assert (
        cli_eda.main(
            ["--config", str(base_cfg_path), "--modules", "category_audit"],
            repo_root=tmp_repo,
        )
        == 2
    )
    assert (
        cli_eda.main(
            [
                "--config",
                str(base_cfg_path),
                "--output-dir",
                "artifacts/reports/eda_v1",
                "--modules",
                "transcript_stats",
            ],
            repo_root=tmp_repo,
        )
        == 2
    )
    capsys.readouterr()


def test_step05_privacy_sentinels_canonical_collision_and_report_contracts(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Chặn rò PII/path, giữ nguyên kiểm định bảng/schema giả, và không chặn nhầm từ khóa chuẩn trùng nguồn."""
    sentinel_title = "ORIGINAL_SECRET_TITLE_XYZ"
    sentinel_text = (
        "SECRET_TRANSCRIPT_BODY_999 original edited preferred comparison checkpoint raw"
    )
    sentinel_path = "C:/Users/alice_secret/private_tok_dir"

    rec = _make_record(
        1,
        cluster_id="dup_0001",
        original_text=sentinel_text,
        edited_text=sentinel_text,
    )
    rec = ProcessedRecord.model_validate(
        rec.model_dump(mode="python") | {"title": sentinel_title}
    )
    publish_phase02_outputs(tmp_repo, [rec])

    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    cfg_leak_test = tmp_repo / "configs" / "privacy.local.yaml"
    cfg_leak_test.write_text(
        (
            "token_analysis:\n"
            "  models:\n"
            "    - name: phobert_base_v2\n"
            f"      local_path: {sentinel_path!r}\n"
            "      enabled: true\n"
        ),
        encoding="utf-8",
    )

    out_rel = "artifacts/reports/step05_privacy_ok"
    rc = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--local-config",
            str(cfg_leak_test),
            "--output-dir",
            out_rel,
            "--modules",
            "transcript_stats",
            "token_analysis",
        ],
        repo_root=tmp_repo,
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err

    # Từ khóa chuẩn ('original', 'edited', 'preferred') xuất hiện trong transcript vẫn phải xuất hợp lệ
    out_dir = tmp_repo / out_rel
    assert (out_dir / "tables" / "transcript_lengths.csv").is_file()
    assert (out_dir / "tables" / "tfidf_ngrams.csv").is_file()

    # Không rò rỉ bất kỳ sentinel nào ở mọi tệp và stdout/stderr
    all_text = captured.out + captured.err
    for fpath in out_dir.rglob("*"):
        if fpath.is_file():
            all_text += fpath.read_text(encoding="utf-8")
    for forbidden_tok in (
        sentinel_title,
        "SECRET_TRANSCRIPT_BODY_999",
        "alice_secret",
        "private_tok_dir",
    ):
        assert forbidden_tok not in all_text

    # Kiểm định đảo thứ tự input không làm đổi kết quả và không đột biến config/records
    cfg = load_analysis_config(base_cfg_path, repo_root=tmp_repo)
    cfg_before = cfg.model_dump()
    r1 = _make_record(
        1, cluster_id="dup_0001", original_text="Mot hai ba", edited_text="Mot hai"
    )
    r2 = _make_record(
        2, cluster_id="dup_0002", original_text="Bon nam sau", edited_text="Bon nam"
    )
    c_fwd = _build_corpus([r1, r2])
    c_rev = _build_corpus([r2, r1])
    out_fwd = analyze_token_lengths(c_fwd, cfg)
    out_rev = analyze_token_lengths(c_rev, cfg)
    assert out_fwd.result == out_rev.result
    pd.testing.assert_frame_equal(out_fwd.tfidf_ngrams_df, out_rev.tfidf_ngrams_df)
    assert cfg.model_dump() == cfg_before

    # Test âm hợp đồng bảng công khai ở report.py (schema giả, header thiếu/đảo, kiểu sai, mã sai)
    from datetime import UTC, datetime

    from vov_data_analysis.schemas import (
        EdaSummaryReport,
        InputFingerprints,
        ModuleExecutionRecord,
        RunMetadata,
    )
    from vov_data_analysis.transcript_stats import analyze_transcript_lengths

    ts_stub = analyze_transcript_lengths(c_fwd, cfg)
    execs = [
        ModuleExecutionRecord(
            module_name=name,  # type: ignore[arg-type]
            status=(
                ModuleRunState.SKIPPED
                if name == "category_audit"
                else (
                    ModuleRunState.COMPLETED
                    if name == "transcript_stats"
                    else ModuleRunState.NOT_RUN
                )
            ),
            duration_sec=0.05 if name == "transcript_stats" else None,
            reason=(
                "excluded_by_project_scope"
                if name == "category_audit"
                else (
                    None
                    if name == "transcript_stats"
                    else "not_selected_for_partial_run"
                )
            ),
        )
        for name in CANONICAL_ANALYSIS_MODULES
    ]
    safe_cfg = cfg.to_safe_snapshot()
    cfg_sha = cfg.config_snapshot_sha256()
    fps = InputFingerprints(
        processed_summary_sha256=SAMPLE_MANIFEST_HASH,
        processed_records_sha256=SAMPLE_FINGERPRINT_HASH,
        interim_meta_sha256="d" * 64,
        phase02_schema_version="1.0.0",
        phase02_total_records=2,
        phase02_from_interim=True,
        is_trial_input=False,
    )
    summary_stub = EdaSummaryReport(
        run_id="run_20261218T000000Z_12345678",
        technical_status=TechnicalStatus.PARTIAL,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=False,
        input_fingerprints=fps,
        safe_config=safe_cfg,
        module_executions=execs,
        transcript_stats=ts_stub.result,
    )
    meta_stub = RunMetadata(
        run_id="run_20261218T000000Z_12345678",
        started_at_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
        completed_at_utc=datetime(2026, 12, 18, 0, 1, tzinfo=UTC),
        seed=cfg.seed,
        input_fingerprints=fps,
        safe_config=safe_cfg,
        config_snapshot_sha256=cfg_sha,
        module_executions=execs,
    )

    valid_tl_df = ts_stub.transcript_lengths_df

    # 1. Thiếu header / đảo header / dư header
    for bad_df in (
        valid_tl_df.drop(columns=["iqr"]),
        valid_tl_df[list(reversed(TRANSCRIPT_LENGTHS_COLUMNS))],
        valid_tl_df.assign(extra_col=1),
        valid_tl_df.assign(n_input="not_an_int"),
        valid_tl_df.assign(scope="bad_scope_code"),
    ):
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary=summary_stub,
                run_metadata=meta_stub,
                tables={"transcript_lengths": bad_df},
                manual_review_tables={},
                output_dir="artifacts/reports/bad_step05_tbl",
                repo_root=tmp_repo,
                forbidden_source_values=["SECRET_BAD_SENTINEL"],
            )

    # 2. Schema giả từ runner bị chặn ngay cả khi bảng khớp
    fake_schema = PublicTableSchema(
        expected_columns=TRANSCRIPT_LENGTHS_COLUMNS,
        column_kinds={"scope": "code"},
        allowed_values={"scope": frozenset({"record", "cluster_rep", "hacked"})},
    )
    with pytest.raises(ReportExportError, match="public_table_schema_violation"):
        publish_partial_outputs(
            summary=summary_stub,
            run_metadata=meta_stub,
            tables={"transcript_lengths": valid_tl_df},
            manual_review_tables={},
            output_dir="artifacts/reports/bad_step05_schema",
            repo_root=tmp_repo,
            table_schemas={"transcript_lengths": fake_schema},
        )


def _snapshot_dir_bytes(target_dir: Path) -> dict[str, bytes]:
    return {
        p.relative_to(target_dir).as_posix(): p.read_bytes()
        for p in sorted(target_dir.rglob("*"))
        if p.is_file()
    }


def _make_full_synthetic_step05_bundle(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    qwen_overrides: dict[str, Any] | None = None,
    extra_model_overrides: list[dict[str, Any]] | None = None,
    enable_encoders: bool = True,
    enable_tfidf: bool = True,
    enable_qwen: bool = True,
) -> dict[str, Any]:
    """Tạo bộ summary/metadata/tables/config hợp lệ bằng pipeline offline phục vụ test đột biến publisher."""
    from datetime import UTC, datetime

    from vov_data_analysis.config import compute_config_snapshot_sha256
    from vov_data_analysis.schemas import (
        EdaSummaryReport,
        InputFingerprints,
        ModuleExecutionRecord,
        RunMetadata,
    )
    from vov_data_analysis.transcript_stats import analyze_transcript_lengths

    _copy_mock_tokenizer(tmp_repo / "local_toks" / "phobert")
    _copy_mock_tokenizer(tmp_repo / "local_toks" / "bamibert")
    _copy_mock_tokenizer(tmp_repo / "local_toks" / "qwen3_8b")

    fake_tf = types.ModuleType("transformers")
    fake_tf.__version__ = "4.51.0-spy"  # type: ignore[attr-defined]

    class _FakeAuto:
        @staticmethod
        def from_pretrained(path_arg: str, **kwargs: Any) -> _SpyHFTokenizer:
            return _SpyHFTokenizer()

    fake_tf.AutoTokenizer = _FakeAuto  # type: ignore[attr-defined]
    fake_pyvi = types.ModuleType("pyvi")
    fake_pyvi.__version__ = "0.1.1-spy"  # type: ignore[attr-defined]
    fake_pyvi.ViTokenizer = _FakeWhitespacePyVi  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "transformers", fake_tf)
    monkeypatch.setitem(sys.modules, "pyvi", fake_pyvi)

    models_cfg: list[dict[str, Any]] = extra_model_overrides or [
        {
            "name": "phobert_base_v2",
            "local_path": "local_toks/phobert",
            "enabled": enable_encoders,
        },
        {
            "name": "bamibert",
            "local_path": "local_toks/bamibert",
            "enabled": enable_encoders,
        },
    ]
    qcfg_dict: dict[str, Any] = {
        "enabled": enable_qwen,
        "local_path": "local_toks/qwen3_8b",
        "tokenizer_revision": "main",
    }
    if qwen_overrides:
        qcfg_dict.update(qwen_overrides)

    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": enable_tfidf},
                "qwen3_8b": qcfg_dict,
                "models": models_cfg,
            }
        },
        repo_root=tmp_repo,
    )
    recs = [
        _make_record(
            1,
            cluster_id="dup_0001",
            original_text="ban tin thoi su hom nay dai hai muoi sau ky tu nhe",
            edited_text="ban tin thoi su da bien tap hai muoi sau ky tu chuan",
        ),
        _make_record(
            2,
            cluster_id="dup_0002",
            original_text="ban tin kinh te tai chinh buoi sang nay rat ngan gon",
            edited_text="ban tin kinh te tai chinh buoi sang da bien tap xong",
        ),
        _make_record(
            3,
            cluster_id="dup_0003",
            original_text="du bao thoi tiet mien bac mua rao vai noi ngay mai",
            edited_text="du bao thoi tiet khu vuc mien bac da bien tap chuan",
        ),
    ]
    corpus = _build_corpus(recs)
    ts_out = analyze_transcript_lengths(corpus, cfg)
    tok_out = analyze_token_lengths(corpus, cfg, repo_root=tmp_repo)

    execs: list[ModuleExecutionRecord] = []
    for name in CANONICAL_ANALYSIS_MODULES:
        if name == "category_audit":
            execs.append(
                ModuleExecutionRecord(
                    module_name=name,  # type: ignore[arg-type]
                    status=ModuleRunState.SKIPPED,
                    reason="excluded_by_project_scope",
                )
            )
        elif name == "transcript_stats":
            execs.append(
                ModuleExecutionRecord(
                    module_name=name,  # type: ignore[arg-type]
                    status=ModuleRunState.COMPLETED,
                    duration_sec=0.05,
                )
            )
        elif name == "token_analysis":
            execs.append(
                ModuleExecutionRecord(
                    module_name=name,  # type: ignore[arg-type]
                    status=ModuleRunState.COMPLETED,
                    duration_sec=0.08,
                    resource_fingerprints=dict(tok_out.resource_fingerprints),
                )
            )
        else:
            execs.append(
                ModuleExecutionRecord(
                    module_name=name,  # type: ignore[arg-type]
                    status=ModuleRunState.NOT_RUN,
                    reason="not_selected_for_partial_run",
                )
            )

    safe_cfg = cfg.to_safe_snapshot()
    cfg_sha = compute_config_snapshot_sha256(safe_cfg)
    fps = InputFingerprints(
        processed_summary_sha256=SAMPLE_MANIFEST_HASH,
        processed_records_sha256=SAMPLE_FINGERPRINT_HASH,
        interim_meta_sha256="d" * 64,
        phase02_schema_version="1.0.0",
        phase02_total_records=len(recs),
        phase02_from_interim=True,
        is_trial_input=False,
    )
    summary = EdaSummaryReport(
        run_id="run_20261218T000000Z_abcdef12",
        technical_status=TechnicalStatus.PARTIAL,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=False,
        input_fingerprints=fps,
        safe_config=safe_cfg,
        module_executions=execs,
        transcript_stats=ts_out.result,
        token_analysis=tok_out.result,
    )
    meta = RunMetadata(
        run_id=summary.run_id,
        started_at_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
        completed_at_utc=datetime(2026, 12, 18, 0, 1, tzinfo=UTC),
        seed=cfg.seed,
        input_fingerprints=fps,
        safe_config=safe_cfg,
        config_snapshot_sha256=cfg_sha,
        module_executions=execs,
    )
    tables: dict[str, pd.DataFrame] = {
        "transcript_lengths": ts_out.transcript_lengths_df,
    }
    if not tok_out.token_lengths_df.empty:
        tables["token_lengths"] = tok_out.token_lengths_df
    if not tok_out.token_overflow_df.empty:
        tables["token_overflow"] = tok_out.token_overflow_df
    if not tok_out.tfidf_ngrams_df.empty:
        tables["tfidf_ngrams"] = tok_out.tfidf_ngrams_df
    if not tok_out.qwen_prompt_budget_df.empty:
        tables["qwen_prompt_budget"] = tok_out.qwen_prompt_budget_df
    return {
        "cfg": cfg,
        "summary": summary,
        "meta": meta,
        "tables": tables,
        "ts_out": ts_out,
        "tok_out": tok_out,
    }


def test_rev01_publisher_qwen_metadata_privacy_and_rollback(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rev 01 P0-2: chặn SYNTH_SECRET_REVISION_9000 dù nằm ở result, config+result, hay khi overwrite."""
    bundle = _make_full_synthetic_step05_bundle(tmp_repo, monkeypatch)
    out_rel = "artifacts/reports/rev01_qwen_priv"

    # Tạo bản hợp lệ trước để kiểm chứng rollback dưới force_overwrite=True
    publish_partial_outputs(
        summary=bundle["summary"],
        run_metadata=bundle["meta"],
        tables=bundle["tables"],
        manual_review_tables={},
        output_dir=out_rel,
        repo_root=tmp_repo,
        forbidden_source_values=["main"],  # "main" hợp lệ nếu là mã chuẩn
    )
    out_dir = tmp_repo / out_rel
    before_snap = _snapshot_dir_bytes(out_dir)

    from vov_data_analysis.config import compute_config_snapshot_sha256
    from vov_data_analysis.schemas import RunMetadata

    secret_rev = "SYNTH_SECRET_REVISION_9000"

    # Ca 1: Đưa sentinel chỉ vào token_analysis.qwen3_8b.tokenizer_revision -> bị chặn & giữ nguyên bản cũ
    s_bad_rev = EdaSummaryReport.model_validate(
        bundle["summary"].model_dump(mode="python")
        | {
            "token_analysis": bundle["summary"].token_analysis.model_dump(mode="python")
            | {
                "qwen3_8b": bundle["summary"].token_analysis.qwen3_8b.model_dump(
                    mode="python"
                )
                | {"tokenizer_revision": secret_rev}
            }
        }
    )
    with pytest.raises(ReportExportError) as exc1:
        publish_partial_outputs(
            summary=s_bad_rev,
            run_metadata=bundle["meta"],
            tables=bundle["tables"],
            manual_review_tables={},
            output_dir=out_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
            forbidden_source_values=[secret_rev],
        )
    assert exc1.value.error_code == "source_data_leak_detected"
    assert secret_rev not in exc1.value.message
    assert _snapshot_dir_bytes(out_dir) == before_snap

    # Ca 2: Đưa sentinel vào CẢ safe_config.qwen3_8b_token_analysis.tokenizer_revision VÀ result với hash khớp!
    safe_dict = bundle["summary"].safe_config.model_dump(mode="python")
    safe_dict["qwen3_8b_token_analysis"]["tokenizer_revision"] = secret_rev
    s_both = EdaSummaryReport.model_validate(
        bundle["summary"].model_dump(mode="python")
        | {
            "safe_config": safe_dict,
            "token_analysis": bundle["summary"].token_analysis.model_dump(mode="python")
            | {
                "qwen3_8b": bundle["summary"].token_analysis.qwen3_8b.model_dump(
                    mode="python"
                )
                | {"tokenizer_revision": secret_rev}
            },
        }
    )
    m_both = RunMetadata.model_validate(
        bundle["meta"].model_dump(mode="python")
        | {
            "safe_config": safe_dict,
            "config_snapshot_sha256": compute_config_snapshot_sha256(
                s_both.safe_config
            ),
        }
    )
    with pytest.raises(ReportExportError) as exc2:
        publish_partial_outputs(
            summary=s_both,
            run_metadata=m_both,
            tables=bundle["tables"],
            manual_review_tables={},
            output_dir="artifacts/reports/rev01_qwen_fresh_block",
            repo_root=tmp_repo,
            forbidden_source_values=[secret_rev],
        )
    assert exc2.value.error_code == "source_data_leak_detected"
    assert not (tmp_repo / "artifacts/reports/rev01_qwen_fresh_block").exists()

    # Ca 3: Revision hoặc checkpoint khác config (không thuộc forbidden_source_values) vẫn bị từ chối sạch
    s_diff_rev = EdaSummaryReport.model_validate(
        bundle["summary"].model_dump(mode="python")
        | {
            "token_analysis": bundle["summary"].token_analysis.model_dump(mode="python")
            | {
                "qwen3_8b": bundle["summary"].token_analysis.qwen3_8b.model_dump(
                    mode="python"
                )
                | {"tokenizer_revision": "v2"}
            }
        }
    )
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            summary=s_diff_rev,
            run_metadata=bundle["meta"],
            tables=bundle["tables"],
            manual_review_tables={},
            output_dir=out_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
        )
    assert _snapshot_dir_bytes(out_dir) == before_snap


def test_rev01_gate3_publisher_and_runner_locks(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rev 01 P1-3: khóa Gate 3 ở cả evaluate_gate3_readiness và publish_partial_outputs."""
    from vov_data_analysis.config import compute_config_snapshot_sha256
    from vov_data_analysis.schemas import (
        ModuleExecutionRecord,
        RunMetadata,
        SafeAnalysisConfigSnapshot,
    )

    bundle = _make_full_synthetic_step05_bundle(
        tmp_repo,
        monkeypatch,
        extra_model_overrides=[
            {
                "name": "phobert_base_v2",
                "local_path": "local_toks/phobert",
                "expected_core_resource_sha256": "1" * 64,
                "enabled": True,
            },
            {
                "name": "bamibert",
                "local_path": "local_toks/bamibert",
                "expected_core_resource_sha256": "2" * 64,
                "enabled": True,
            },
        ],
    )
    cfg = bundle["cfg"]

    pho_chunk_stats = next(
        m.chunk_count_stats
        for m in bundle["tok_out"].result.models
        if m.model_name == "phobert_base_v2"
    )

    def _mk_ok_model(
        name: str, ckpt: str, seg: str, mlen: int
    ) -> TokenizerModelSummary:
        return TokenizerModelSummary(
            model_name=name,
            checkpoint_id=ckpt,
            status="completed",
            is_exact=True,
            word_segmentation=seg,  # type: ignore[arg-type]
            checkpoint_max_length=mlen,
            special_tokens=2,
            overflow_rates_by_threshold={256: 0.0, 512: 0.0, 1024: 0.0, 2048: 0.0},
            chunk_count_stats=pho_chunk_stats,
            total_content_tokens=100,
        )

    pho_ok = _mk_ok_model("phobert_base_v2", "vinai/phobert-base-v2", "pyvi", 256)
    bami_ok = _mk_ok_model("bamibert", "Qualcomm-AI-Research/BamiBERT", "none", 2048)

    # 1. evaluate_gate3_readiness: hai tập mẫu bằng số lượng (len=2) nhưng khác thành viên -> False
    rev01_fps = {
        "phobert_base_v2": "a" * 64,
        "bamibert": "b" * 64,
        "phobert_base_v2.core_resource_sha256": "1" * 64,
        "bamibert.core_resource_sha256": "2" * 64,
    }
    rev01_core = {"phobert_base_v2": "1" * 64, "bamibert": "2" * 64}
    rev01_dirs = {
        "phobert_base_v2": tmp_repo / "local_toks" / "phobert",
        "bamibert": tmp_repo / "local_toks" / "bamibert",
    }
    pr, al, g3, warns = evaluate_gate3_readiness(
        specs=cfg.token_analysis.models,
        model_summaries=[pho_ok, bami_ok],
        real_tokenizer_flags={"phobert_base_v2": True, "bamibert": True},
        resource_fingerprints=rev01_fps,
        core_resource_digests=rev01_core,
        resolved_local_dirs=rev01_dirs,
        valid_pref_keys_by_model={
            "phobert_base_v2": frozenset({("rec_1", "edited"), ("rec_2", "edited")}),
            "bamibert": frozenset({("rec_1", "edited"), ("rec_3", "edited")}),
        },
        is_trial_input=False,
        using_injected_counters=False,
        corpus_provenance_verified=True,
    )
    assert pr is True
    assert al is False
    assert g3 is False
    assert "priority_encoder_valid_sample_mismatch" in warns

    # Dương tính trên bằng chứng mô phỏng đầy đủ (tách khỏi phê duyệt thật Gate 3)
    pr_pos, al_pos, g3_pos, warns_pos = evaluate_gate3_readiness(
        specs=cfg.token_analysis.models,
        model_summaries=[pho_ok, bami_ok],
        real_tokenizer_flags={"phobert_base_v2": True, "bamibert": True},
        resource_fingerprints=rev01_fps,
        core_resource_digests=rev01_core,
        resolved_local_dirs=rev01_dirs,
        valid_pref_keys_by_model={
            "phobert_base_v2": frozenset({("rec_1", "edited"), ("rec_2", "edited")}),
            "bamibert": frozenset({("rec_1", "edited"), ("rec_2", "edited")}),
        },
        is_trial_input=False,
        using_injected_counters=False,
        corpus_provenance_verified=True,
    )
    assert (pr_pos, al_pos, g3_pos, warns_pos) == (True, True, True, ())

    # 2. Publisher phải chặn nếu summary giả mạo gate3_ready_for_decision=True với encoder skipped/disabled/thiếu fingerprint/hoán đổi checkpoint
    # Lưu ý: truyền trực tiếp payload cho publish_partial_outputs (tắt CSV để cô lập kiểm định JSON/Gate3)
    safe_no_csv = bundle["summary"].safe_config.model_dump(mode="python") | {
        "export_csv_tables": False
    }
    tok_exec_no_bami = [
        {
            **rec.model_dump(mode="python"),
            "resource_fingerprints": {"phobert_base_v2": "a" * 64, "tfidf": "c" * 64},
        }
        if rec.module_name == "token_analysis"
        else rec.model_dump(mode="python")
        for rec in bundle["summary"].module_executions
    ]
    safe_no_csv_obj = SafeAnalysisConfigSnapshot.model_validate(safe_no_csv)
    tok_exec_no_bami_objs = [
        ModuleExecutionRecord.model_validate(r) for r in tok_exec_no_bami
    ]
    tok_ready_obj = bundle["summary"].token_analysis.model_copy(
        update={
            "models": [pho_ok, bami_ok],
            "priority_models_exact_ready": True,
            "encoder_comparison_aligned": True,
            "gate3_ready_for_decision": True,
        }
    )
    s_missing_fp = bundle["summary"].model_copy(
        update={
            "safe_config": safe_no_csv_obj,
            "module_executions": tok_exec_no_bami_objs,
            "token_analysis": tok_ready_obj,
        }
    )
    m_missing_fp = RunMetadata.model_validate(
        bundle["meta"].model_dump(mode="python")
        | {
            "safe_config": safe_no_csv,
            "config_snapshot_sha256": compute_config_snapshot_sha256(
                s_missing_fp.safe_config
            ),
            "module_executions": tok_exec_no_bami,
        }
    )
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            summary=s_missing_fp,
            run_metadata=m_missing_fp,
            tables={},
            manual_review_tables={},
            output_dir="artifacts/reports/rev01_gate3_missing_fp",
            repo_root=tmp_repo,
        )
    assert not (tmp_repo / "artifacts/reports/rev01_gate3_missing_fp").exists()

    # Hoán đổi checkpoint ở BamiBERT (dùng checkpoint PhoBERT) cũng bị chặn ở publisher
    bad_bami = bami_ok.model_copy(update={"checkpoint_id": "vinai/phobert-base-v2"})
    tok_swapped_obj = tok_ready_obj.model_copy(update={"models": [pho_ok, bad_bami]})
    s_swapped = s_missing_fp.model_copy(update={"token_analysis": tok_swapped_obj})
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            summary=s_swapped,
            run_metadata=m_missing_fp,
            tables={},
            manual_review_tables={},
            output_dir="artifacts/reports/rev01_gate3_swap",
            repo_root=tmp_repo,
        )


def test_rev01_publisher_csv_json_consistency_mutations_and_rollback(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rev 01 P1-4: tái hiện và chặn toàn bộ đột biến 5 CSV ↔ JSON, thiếu bảng, thiếu dòng, sai P95/ratio và rollback."""

    bundle = _make_full_synthetic_step05_bundle(
        tmp_repo,
        monkeypatch,
        extra_model_overrides=[
            {
                "name": "phobert_base_v2",
                "local_path": "local_toks/phobert",
                "enabled": True,
            },
            {
                "name": "bamibert",
                "local_path": "local_toks/bamibert",
                "deployment_eval_cap": 512,
                "enabled": True,
            },
        ],
    )
    out_rel = "artifacts/reports/rev01_csv_baseline"
    publish_partial_outputs(
        summary=bundle["summary"],
        run_metadata=bundle["meta"],
        tables=bundle["tables"],
        manual_review_tables={},
        output_dir=out_rel,
        repo_root=tmp_repo,
    )
    out_dir = tmp_repo / out_rel
    before_snap = _snapshot_dir_bytes(out_dir)

    # Các đột biến trên bản sao tables phải bị từ chối và rollback nguyên vẹn bản trước đó
    # 1. p95 = 999999 khi max không đổi trong transcript_lengths.csv
    tl_bad_p95 = bundle["tables"]["transcript_lengths"].copy()
    tl_bad_p95.loc[
        (tl_bad_p95["scope"] == "record")
        & (tl_bad_p95["variant"] == "original")
        & (tl_bad_p95["metric"] == "char_count"),
        "p95",
    ] = 999999.0

    # 2. Thiếu dòng record/original/char_count
    tl_missing_row = bundle["tables"]["transcript_lengths"][
        ~(
            (bundle["tables"]["transcript_lengths"]["scope"] == "record")
            & (bundle["tables"]["transcript_lengths"]["variant"] == "original")
            & (bundle["tables"]["transcript_lengths"]["metric"] == "char_count")
        )
    ].copy()

    # 3. Nhét dòng bất hợp lệ record/preferred
    tl_bad_slice = bundle["tables"]["transcript_lengths"].copy()
    extra_row = tl_bad_slice.iloc[[0]].copy()
    extra_row["variant"] = "preferred"
    tl_bad_slice = pd.concat([tl_bad_slice, extra_row], ignore_index=True)

    # 4. PyVi chỉ có 1 lát cắt thay vì đủ 5 lát cắt
    tl_partial_pyvi = bundle["tables"]["transcript_lengths"].copy()
    tl_partial_pyvi = tl_partial_pyvi[
        ~(
            (tl_partial_pyvi["metric"] == "word_count_pyvi")
            & (tl_partial_pyvi["scope"] == "cluster_rep")
        )
    ].copy()

    # 5. Sai ratio/P95 ở tfidf_ngrams.csv
    tf_bad_p95 = bundle["tables"]["tfidf_ngrams"].copy()
    tf_bad_p95.loc[tf_bad_p95.index[0], "p95"] = 999999.0
    tf_bad_ratio = bundle["tables"]["tfidf_ngrams"].copy()
    tf_bad_ratio.loc[tf_bad_ratio.index[0], "zero_feature_ratio"] = 0.5

    # 6. Sai Qwen profile (thiếu profile hoặc sai remaining_min)
    qw_missing_prof = bundle["tables"]["qwen_prompt_budget"][
        bundle["tables"]["qwen_prompt_budget"]["profile_name"] != "few_shot_proxy_v1"
    ].copy()
    qw_bad_rem = bundle["tables"]["qwen_prompt_budget"].copy()
    mask_zs = qw_bad_rem["profile_name"] == "zero_shot_proxy_v1"
    qw_bad_rem.loc[mask_zs, "remaining_min"] = 999999.0

    # 7. Sai token_overflow.csv (mất deployment_cap hoặc sai special_tokens)
    ov_missing_cap = bundle["tables"]["token_overflow"][
        bundle["tables"]["token_overflow"]["scenario_kind"] != "deployment_cap"
    ].copy()
    ov_bad_special = bundle["tables"]["token_overflow"].copy()
    ov_bad_special.loc[ov_bad_special.index[0], "special_tokens"] = 99

    mutations: list[dict[str, pd.DataFrame]] = [
        {**bundle["tables"], "transcript_lengths": tl_bad_p95},
        {**bundle["tables"], "transcript_lengths": tl_missing_row},
        {**bundle["tables"], "transcript_lengths": tl_bad_slice},
        {**bundle["tables"], "transcript_lengths": tl_partial_pyvi},
        {**bundle["tables"], "tfidf_ngrams": tf_bad_p95},
        {**bundle["tables"], "tfidf_ngrams": tf_bad_ratio},
        {**bundle["tables"], "qwen_prompt_budget": qw_missing_prof},
        {**bundle["tables"], "qwen_prompt_budget": qw_bad_rem},
        {**bundle["tables"], "token_overflow": ov_missing_cap},
        {**bundle["tables"], "token_overflow": ov_bad_special},
        # Thiếu bảng bắt buộc khi export_csv_tables=True
        {k: v for k, v in bundle["tables"].items() if k != "tfidf_ngrams"},
        {k: v for k, v in bundle["tables"].items() if k != "token_overflow"},
    ]
    for mutated_tables in mutations:
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary=bundle["summary"],
                run_metadata=bundle["meta"],
                tables=mutated_tables,
                manual_review_tables={},
                output_dir=out_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
        assert _snapshot_dir_bytes(out_dir) == before_snap

    # 8. Model bị tắt trong safe_config nhưng lại có status='completed' trong JSON (kể cả khi tắt CSV) -> bị chặn
    from vov_data_analysis.config import compute_config_snapshot_sha256
    from vov_data_analysis.schemas import RunMetadata, SafeAnalysisConfigSnapshot

    safe_disabled = bundle["summary"].safe_config.model_dump(mode="python")
    safe_disabled["export_csv_tables"] = False
    for tok in safe_disabled["tokenizers"]:
        if tok["name"] == "bamibert":
            tok["enabled"] = False
    safe_disabled_obj = SafeAnalysisConfigSnapshot.model_validate(safe_disabled)
    s_disabled_completed = bundle["summary"].model_copy(
        update={"safe_config": safe_disabled_obj}
    )
    m_disabled_completed = RunMetadata.model_validate(
        bundle["meta"].model_dump(mode="python")
        | {
            "safe_config": safe_disabled_obj,
            "config_snapshot_sha256": compute_config_snapshot_sha256(safe_disabled_obj),
        }
    )
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            summary=s_disabled_completed,
            run_metadata=m_disabled_completed,
            tables={},
            manual_review_tables={},
            output_dir="artifacts/reports/rev01_disabled_completed",
            repo_root=tmp_repo,
        )


def _setup_mock_hf_and_pyvi(
    monkeypatch: pytest.MonkeyPatch,
    *,
    vocab_size: int = 32000,
) -> None:
    fake_tf = types.ModuleType("transformers")
    fake_tf.__version__ = "4.51.0-spy"  # type: ignore[attr-defined]

    class _FakeAuto:
        @staticmethod
        def from_pretrained(path_arg: str, **kwargs: Any) -> _SpyHFTokenizer:
            _ = (path_arg, kwargs)
            return _SpyHFTokenizer(vocab_size=vocab_size)

    fake_tf.AutoTokenizer = _FakeAuto  # type: ignore[attr-defined]
    fake_pyvi = types.ModuleType("pyvi")
    fake_pyvi.__version__ = "0.1.1-spy"  # type: ignore[attr-defined]
    fake_pyvi.ViTokenizer = _FakeWhitespacePyVi  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "transformers", fake_tf)
    monkeypatch.setitem(sys.modules, "pyvi", fake_pyvi)


def _make_text_with_exact_tokens(n_tokens: int, *, tag: str = "tok") -> str:
    if n_tokens <= 0:
        return ""
    return " ".join(f"{tag}{idx}" for idx in range(n_tokens))


def _build_rev02_bundle_for_lengths(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    token_lengths: Sequence[int],
    bamibert_cap: int | None,
    comparison_thresholds: Sequence[int] = (256, 512, 1024, 2048, 4096),
) -> dict[str, Any]:
    from datetime import UTC, datetime

    from vov_data_analysis.config import compute_config_snapshot_sha256
    from vov_data_analysis.schemas import (
        EdaSummaryReport,
        InputFingerprints,
        ModuleExecutionRecord,
        RunMetadata,
    )
    from vov_data_analysis.transcript_stats import analyze_transcript_lengths

    _copy_mock_tokenizer(tmp_repo / "local_toks" / "phobert")
    _copy_mock_tokenizer(tmp_repo / "local_toks" / "bamibert")
    _setup_mock_hf_and_pyvi(monkeypatch)

    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "comparison_thresholds": list(comparison_thresholds),
                "tfidf": {"enabled": True},
                "qwen3_8b": {"enabled": False},
                "models": [
                    {
                        "name": "phobert_base_v2",
                        "local_path": "local_toks/phobert",
                        "enabled": True,
                    },
                    {
                        "name": "bamibert",
                        "local_path": "local_toks/bamibert",
                        "deployment_eval_cap": bamibert_cap,
                        "enabled": True,
                    },
                ],
            }
        },
        repo_root=tmp_repo,
    )
    recs = [
        _make_record(
            idx + 1,
            cluster_id=f"dup_{idx + 1:04d}",
            original_text=_make_text_with_exact_tokens(c_len, tag="orig"),
            edited_text=_make_text_with_exact_tokens(c_len, tag="edit"),
        )
        for idx, c_len in enumerate(token_lengths)
    ]
    corpus = _build_corpus(recs)
    ts_out = analyze_transcript_lengths(corpus, cfg)
    tok_out = analyze_token_lengths(corpus, cfg, repo_root=tmp_repo)

    execs: list[ModuleExecutionRecord] = []
    for name in CANONICAL_ANALYSIS_MODULES:
        if name == "category_audit":
            execs.append(
                ModuleExecutionRecord(
                    module_name=name,  # type: ignore[arg-type]
                    status=ModuleRunState.SKIPPED,
                    reason="excluded_by_project_scope",
                )
            )
        elif name == "transcript_stats":
            execs.append(
                ModuleExecutionRecord(
                    module_name=name,  # type: ignore[arg-type]
                    status=ModuleRunState.COMPLETED,
                    duration_sec=0.05,
                )
            )
        elif name == "token_analysis":
            execs.append(
                ModuleExecutionRecord(
                    module_name=name,  # type: ignore[arg-type]
                    status=ModuleRunState.COMPLETED,
                    duration_sec=0.08,
                    resource_fingerprints=dict(tok_out.resource_fingerprints),
                )
            )
        else:
            execs.append(
                ModuleExecutionRecord(
                    module_name=name,  # type: ignore[arg-type]
                    status=ModuleRunState.NOT_RUN,
                    reason="not_selected_for_partial_run",
                )
            )

    safe_cfg = cfg.to_safe_snapshot()
    fps = InputFingerprints(
        processed_summary_sha256=SAMPLE_MANIFEST_HASH,
        processed_records_sha256=SAMPLE_FINGERPRINT_HASH,
        interim_meta_sha256="d" * 64,
        phase02_schema_version="1.0.0",
        phase02_total_records=len(recs),
        phase02_from_interim=True,
        is_trial_input=False,
    )
    summary = EdaSummaryReport(
        run_id="run_20261218T000000Z_abcdef12",
        technical_status=TechnicalStatus.PARTIAL,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=False,
        input_fingerprints=fps,
        safe_config=safe_cfg,
        module_executions=execs,
        transcript_stats=ts_out.result,
        token_analysis=tok_out.result,
    )
    meta = RunMetadata(
        run_id=summary.run_id,
        started_at_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
        completed_at_utc=datetime(2026, 12, 18, 0, 1, tzinfo=UTC),
        seed=cfg.seed,
        input_fingerprints=fps,
        safe_config=safe_cfg,
        config_snapshot_sha256=compute_config_snapshot_sha256(safe_cfg),
        module_executions=execs,
    )
    tables = {
        "transcript_lengths": ts_out.transcript_lengths_df,
        "token_lengths": tok_out.token_lengths_df,
        "token_overflow": tok_out.token_overflow_df,
        "tfidf_ngrams": tok_out.tfidf_ngrams_df,
    }
    return {
        "cfg": cfg,
        "summary": summary,
        "meta": meta,
        "tables": tables,
        "tok_out": tok_out,
    }


def _verify_published_manifest_and_files(out_dir: Path) -> EdaSummaryReport:
    manifest = EdaOutputManifest.model_validate_json(
        (out_dir / MANIFEST_FILENAME).read_text(encoding="utf-8")
    )
    for item in manifest.artifacts:
        raw = (out_dir / item.relative_path).read_bytes()
        assert len(raw) == item.bytes
        assert hashlib.sha256(raw).hexdigest() == item.sha256
    return EdaSummaryReport.model_validate_json(
        (out_dir / "eda_summary.json").read_text(encoding="utf-8")
    )


def test_rev02_p0_bamibert_deployment_eval_cap_publish_and_cli(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    publish_phase02_outputs: Callable[..., dict[str, Path]],
) -> None:
    """Rev 02 P0: kiểm thử xuyên suốt BamiBERT với deployment_eval_cap qua publisher và CLI."""
    matrix_cases = [
        (600, None, 1, None, 1.0),
        (510, 512, 1, 1, 1.0),
        (511, 512, 1, 2, 2.0),
        (600, 512, 1, 2, 2.0),
        (600, 1024, 1, 1, 1.0),
        (1500, 1024, 1, 2, 2.0),
        (1500, 2048, 1, 1, 1.0),
    ]
    for idx, (
        c_len,
        cap_val,
        exp_ckpt_chunks,
        exp_cap_chunks,
        exp_json_mean,
    ) in enumerate(matrix_cases):
        bundle = _build_rev02_bundle_for_lengths(
            tmp_repo,
            monkeypatch,
            token_lengths=[c_len, c_len, c_len],
            bamibert_cap=cap_val,
        )
        out_rel = f"artifacts/reports/rev02_p0_case_{idx}"
        publish_partial_outputs(
            summary=bundle["summary"],
            run_metadata=bundle["meta"],
            tables=bundle["tables"],
            manual_review_tables={},
            output_dir=out_rel,
            repo_root=tmp_repo,
        )
        out_dir = tmp_repo / out_rel
        read_summary = _verify_published_manifest_and_files(out_dir)
        assert read_summary.token_analysis is not None
        bami_json = next(
            m for m in read_summary.token_analysis.models if m.model_name == "bamibert"
        )
        assert bami_json.chunk_count_stats is not None
        assert bami_json.chunk_count_stats.mean == pytest.approx(exp_json_mean)

        ov_df = pd.read_csv(out_dir / "tables" / "token_overflow.csv")
        bami_pref = ov_df[
            (ov_df["model_name"] == "bamibert")
            & (ov_df["scope"] == "cluster_rep")
            & (ov_df["variant"] == "preferred")
        ]
        ckpt_row = bami_pref[bami_pref["scenario_kind"] == "checkpoint"].iloc[0]
        assert ckpt_row["chunk_mean"] == pytest.approx(float(exp_ckpt_chunks))
        if cap_val is not None:
            cap_row = bami_pref[bami_pref["scenario_kind"] == "deployment_cap"].iloc[0]
            assert cap_row["chunk_mean"] == pytest.approx(float(exp_cap_chunks))
            if cap_val == 2048:
                for col in (
                    "n_overflow",
                    "overflow_rate",
                    "chunk_count_total",
                    "chunk_mean",
                    "chunk_std",
                    "chunk_min",
                    "chunk_p50",
                    "chunk_p95",
                    "chunk_max",
                    "chunk_iqr",
                ):
                    assert cap_row[col] == pytest.approx(ckpt_row[col])
        else:
            assert (bami_pref["scenario_kind"] == "deployment_cap").sum() == 0

    # Tập nhiều độ dài với cap=512: toàn bộ 12 thống kê chunk_count_stats phải khớp deployment_cap (khác checkpoint)
    multi_bundle = _build_rev02_bundle_for_lengths(
        tmp_repo,
        monkeypatch,
        token_lengths=[100, 511, 600, 1200, 1500],
        bamibert_cap=512,
    )
    multi_rel = "artifacts/reports/rev02_p0_multi"
    publish_partial_outputs(
        summary=multi_bundle["summary"],
        run_metadata=multi_bundle["meta"],
        tables=multi_bundle["tables"],
        manual_review_tables={},
        output_dir=multi_rel,
        repo_root=tmp_repo,
    )
    multi_dir = tmp_repo / multi_rel
    multi_summary = _verify_published_manifest_and_files(multi_dir)
    multi_ov = pd.read_csv(multi_dir / "tables" / "token_overflow.csv")
    bami_multi = multi_ov[
        (multi_ov["model_name"] == "bamibert")
        & (multi_ov["scope"] == "cluster_rep")
        & (multi_ov["variant"] == "preferred")
    ]
    cap_multi_row = bami_multi[bami_multi["scenario_kind"] == "deployment_cap"].iloc[0]
    ckpt_multi_row = bami_multi[bami_multi["scenario_kind"] == "checkpoint"].iloc[0]
    assert multi_summary.token_analysis is not None
    bami_multi_json = next(
        m for m in multi_summary.token_analysis.models if m.model_name == "bamibert"
    )
    assert bami_multi_json.chunk_count_stats is not None
    assert cap_multi_row["chunk_mean"] > ckpt_multi_row["chunk_mean"]
    for stat_attr in (
        "mean",
        "std",
        "min",
        "p10",
        "p25",
        "p50",
        "p75",
        "p90",
        "p95",
        "p99",
        "max",
        "iqr",
    ):
        assert getattr(bami_multi_json.chunk_count_stats, stat_attr) == pytest.approx(
            float(cap_multi_row[f"chunk_{stat_attr}"])
        )

    # Cố ý đổi JSON chunk_count_stats về phân bố checkpoint (all 1.0) khi cap=512 -> publisher phải chặn và rollback
    from vov_data_analysis.schemas import DistributionSummary

    before_multi_snap = _snapshot_dir_bytes(multi_dir)
    ckpt_only_dist = DistributionSummary(
        count=5,
        mean=1.0,
        std=0.0,
        min=1.0,
        p10=1.0,
        p25=1.0,
        p50=1.0,
        p75=1.0,
        p90=1.0,
        p95=1.0,
        p99=1.0,
        max=1.0,
        iqr=0.0,
    )
    forged_models = [
        (
            m.model_copy(update={"chunk_count_stats": ckpt_only_dist})
            if m.model_name == "bamibert"
            else m
        )
        for m in multi_summary.token_analysis.models
    ]
    forged_summary = multi_bundle["summary"].model_copy(
        update={
            "token_analysis": multi_bundle["summary"].token_analysis.model_copy(
                update={"models": forged_models}
            )
        }
    )
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            summary=forged_summary,
            run_metadata=multi_bundle["meta"],
            tables=multi_bundle["tables"],
            manual_review_tables={},
            output_dir=multi_rel,
            force_overwrite=True,
            repo_root=tmp_repo,
        )
    assert _snapshot_dir_bytes(multi_dir) == before_multi_snap

    # Chạy CLI E2E thật trên tmp_repo với bamibert cap=512 và C=600 -> đọc lại CSV, JSON, manifest
    cli_recs = [
        _make_record(
            10 + i,
            cluster_id=f"dup_{1000 + i:04d}",
            original_text=_make_text_with_exact_tokens(600, tag="origcli"),
            edited_text=_make_text_with_exact_tokens(600, tag="editcli"),
        )
        for i in range(3)
    ]
    publish_phase02_outputs(tmp_repo, cli_recs)
    cap_cli_local = tmp_repo / "configs" / "rev02_cap512.local.yaml"
    cap_cli_local.write_text(
        (
            "token_analysis:\n"
            "  tfidf:\n"
            "    enabled: true\n"
            "  models:\n"
            "    - name: phobert_base_v2\n"
            "      local_path: local_toks/phobert\n"
            "      enabled: true\n"
            "    - name: bamibert\n"
            "      local_path: local_toks/bamibert\n"
            "      deployment_eval_cap: 512\n"
            "      enabled: true\n"
        ),
        encoding="utf-8",
    )
    cli_out_rel = "artifacts/reports/rev02_cli_cap512"
    rc = cli_eda.main(
        [
            "--config",
            str(tmp_repo / "configs" / "analysis.example.yaml"),
            "--local-config",
            str(cap_cli_local),
            "--output-dir",
            cli_out_rel,
            "--modules",
            "transcript_stats",
            "token_analysis",
        ],
        repo_root=tmp_repo,
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    cli_summary = _verify_published_manifest_and_files(tmp_repo / cli_out_rel)
    assert cli_summary.token_analysis is not None
    bami_cli = next(
        m for m in cli_summary.token_analysis.models if m.model_name == "bamibert"
    )
    assert bami_cli.chunk_count_stats is not None
    assert bami_cli.chunk_count_stats.mean == pytest.approx(2.0)


def test_rev02_p1_overflow_cross_row_and_cross_table_invariants(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rev 02 P1-3: chặn mâu thuẫn giữa các dòng cùng nhóm (n_valid, ngưỡng, tổng chunk) và với token_lengths.csv."""
    # Ca dương với comparison_thresholds không trùng checkpoint (256, 2048) + BamiBERT cap=2048
    pos_bundle = _build_rev02_bundle_for_lengths(
        tmp_repo,
        monkeypatch,
        token_lengths=[40, 50, 60],
        bamibert_cap=2048,
        comparison_thresholds=[128, 384, 768],
    )
    out_rel = "artifacts/reports/rev02_p1_overflow_pos"
    publish_partial_outputs(
        summary=pos_bundle["summary"],
        run_metadata=pos_bundle["meta"],
        tables=pos_bundle["tables"],
        manual_review_tables={},
        output_dir=out_rel,
        repo_root=tmp_repo,
    )
    out_dir = tmp_repo / out_rel
    _verify_published_manifest_and_files(out_dir)
    before_snap = _snapshot_dir_bytes(out_dir)

    # Bộ mẫu chuẩn 3 bản tin ngắn cho các đột biến trên PhoBERT
    base_bundle = _build_rev02_bundle_for_lengths(
        tmp_repo,
        monkeypatch,
        token_lengths=[20, 30, 40],
        bamibert_cap=2048,
    )
    base_rel = "artifacts/reports/rev02_p1_overflow_base"
    publish_partial_outputs(
        summary=base_bundle["summary"],
        run_metadata=base_bundle["meta"],
        tables=base_bundle["tables"],
        manual_review_tables={},
        output_dir=base_rel,
        repo_root=tmp_repo,
    )
    base_dir = tmp_repo / base_rel
    base_snap = _snapshot_dir_bytes(base_dir)
    ov_orig = base_bundle["tables"]["token_overflow"]
    tl_orig = base_bundle["tables"]["token_lengths"]

    # Âm 1: PhoBERT cluster_rep/preferred T=256 comparison=0/3 nhưng checkpoint sửa thành 3/3, chunk_count_total=3
    ov_mut_ckpt = ov_orig.copy()
    mask_pho_ckpt = (
        (ov_mut_ckpt["model_name"] == "phobert_base_v2")
        & (ov_mut_ckpt["scope"] == "cluster_rep")
        & (ov_mut_ckpt["variant"] == "preferred")
        & (ov_mut_ckpt["scenario_kind"] == "checkpoint")
    )
    ov_mut_ckpt.loc[mask_pho_ckpt, "n_overflow"] = 3
    ov_mut_ckpt.loc[mask_pho_ckpt, "overflow_rate"] = 1.0

    # Âm 2: comparison@256 giữ tỷ lệ 0.0 nhưng sửa n_valid=3000 (trái với các dòng cùng nhóm và token_lengths)
    ov_mut_nvalid = ov_orig.copy()
    mask_pho_comp256 = (
        (ov_mut_nvalid["model_name"] == "phobert_base_v2")
        & (ov_mut_nvalid["scope"] == "cluster_rep")
        & (ov_mut_nvalid["variant"] == "preferred")
        & (ov_mut_nvalid["scenario_kind"] == "comparison")
        & (ov_mut_nvalid["threshold_tokens"] == 256)
    )
    ov_mut_nvalid.loc[mask_pho_comp256, "n_valid"] = 3000

    # Âm 3: Toàn bộ dòng token_overflow của 1 nhóm đổi đồng bộ n_valid=2 (vẫn tự nhất quán nội bảng) nhưng trái token_lengths.csv (n_valid=3)
    tl_shifted = tl_orig.copy()
    mask_tl_shift = (
        (tl_shifted["model_name"] == "phobert_base_v2")
        & (tl_shifted["scope"] == "cluster_rep")
        & (tl_shifted["variant"] == "preferred")
    )
    tl_shifted.loc[mask_tl_shift, "n_valid"] = 2
    tl_shifted.loc[mask_tl_shift, "n_zero_content"] = 1

    # Âm 4: n_overflow=0 nhưng chunk_count_total=5 > n_valid=3 ở checkpoint
    ov_mut_chunk_tot = ov_orig.copy()
    ov_mut_chunk_tot.loc[mask_pho_ckpt, "chunk_count_total"] = 5
    ov_mut_chunk_tot.loc[mask_pho_ckpt, "chunk_mean"] = 5.0 / 3.0
    ov_mut_chunk_tot.loc[mask_pho_ckpt, "chunk_max"] = 3.0
    ov_mut_chunk_tot.loc[mask_pho_ckpt, "chunk_p99"] = 2.96
    ov_mut_chunk_tot.loc[mask_pho_ckpt, "chunk_p95"] = 2.8
    ov_mut_chunk_tot.loc[mask_pho_ckpt, "chunk_p90"] = 2.6
    ov_mut_chunk_tot.loc[mask_pho_ckpt, "chunk_p75"] = 2.0
    ov_mut_chunk_tot.loc[mask_pho_ckpt, "chunk_iqr"] = 1.0
    ov_mut_chunk_tot.loc[mask_pho_ckpt, "chunk_std"] = 0.9428090415820634

    # Âm 5: cap == M=2048 nhưng sửa lệch trường chunk_std giữa deployment_cap và checkpoint
    ov_mut_cap_eq_m = ov_orig.copy()
    mask_bami_cap = (
        (ov_mut_cap_eq_m["model_name"] == "bamibert")
        & (ov_mut_cap_eq_m["scope"] == "cluster_rep")
        & (ov_mut_cap_eq_m["variant"] == "preferred")
        & (ov_mut_cap_eq_m["scenario_kind"] == "deployment_cap")
    )
    ov_mut_cap_eq_m.loc[mask_bami_cap, "chunk_count_total"] = 4

    for mutated in (
        {**base_bundle["tables"], "token_overflow": ov_mut_ckpt},
        {**base_bundle["tables"], "token_overflow": ov_mut_nvalid},
        {**base_bundle["tables"], "token_lengths": tl_shifted},
        {**base_bundle["tables"], "token_overflow": ov_mut_chunk_tot},
        {**base_bundle["tables"], "token_overflow": ov_mut_cap_eq_m},
    ):
        with pytest.raises(ReportExportError):
            publish_partial_outputs(
                summary=base_bundle["summary"],
                run_metadata=base_bundle["meta"],
                tables=mutated,
                manual_review_tables={},
                output_dir=base_rel,
                force_overwrite=True,
                repo_root=tmp_repo,
            )
        assert _snapshot_dir_bytes(base_dir) == base_snap
    assert _snapshot_dir_bytes(out_dir) == before_snap


def test_rev02_p1_gate3_core_resource_distinctness_and_provenance(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rev 02 P1-4: chặn Gate 3 khi dùng lại thư mục/bản sao cùng tài nguyên, spy hoặc thiếu chứng thực."""
    from vov_data_analysis.config import compute_config_snapshot_sha256

    # Chuẩn bị 2 bản sao mock KHÔNG còn vov_synthetic_mock trong tokenizer_config.json (vocab_size=32000 ở spy)
    shared_dir = tmp_repo / "local_toks" / "shared_nomock"
    copy_dir = tmp_repo / "local_toks" / "copy_nomock"
    distinct_dir = tmp_repo / "local_toks" / "distinct_nomock"
    for d in (shared_dir, copy_dir, distinct_dir):
        _copy_mock_tokenizer(d)
        tcfg_p = d / "tokenizer_config.json"
        raw_tc = json.loads(tcfg_p.read_text(encoding="utf-8"))
        raw_tc.pop("vov_synthetic_mock", None)
        tcfg_p.write_text(json.dumps(raw_tc), encoding="utf-8")

    # Đổi metadata vô hại ở copy_dir
    (copy_dir / "tokenizer_config.json").write_text(
        json.dumps({"model_max_length": 2048, "custom_note": "renamed_copy"}),
        encoding="utf-8",
    )

    # Đổi bytes thực tế trong tokenizer.json ở distinct_dir
    tok_json_distinct = json.loads(
        (distinct_dir / "tokenizer.json").read_text(encoding="utf-8")
    )
    tok_json_distinct["model"]["vocab"]["tu_rieng_khac"] = 999
    (distinct_dir / "tokenizer.json").write_text(
        json.dumps(tok_json_distinct), encoding="utf-8"
    )

    _setup_mock_hf_and_pyvi(monkeypatch, vocab_size=32000)
    recs = [
        _make_record(
            1,
            cluster_id="dup_0101",
            original_text="ban tin kinh te buoi sang hom nay ngan gon",
            edited_text="ban tin kinh te buoi sang da bien tap xong",
        )
    ]
    corpus = _build_corpus(recs)

    # 1. Cùng local_path cho PhoBERT và BamiBERT -> gate3_ready_for_decision=False
    cfg_same_dir = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "models": [
                    {
                        "name": "phobert_base_v2",
                        "local_path": "local_toks/shared_nomock",
                        "enabled": True,
                    },
                    {
                        "name": "bamibert",
                        "local_path": "local_toks/shared_nomock",
                        "enabled": True,
                    },
                ]
            }
        },
        repo_root=tmp_repo,
    )
    out_same = analyze_token_lengths(corpus, cfg_same_dir, repo_root=tmp_repo)
    assert out_same.result.gate3_ready_for_decision is False
    assert "priority_encoder_shared_local_dir" in out_same.warnings

    from vov_data_analysis.token_analysis import compute_core_tokenizer_resource_digest

    d_shared = compute_core_tokenizer_resource_digest(shared_dir)
    d_distinct = compute_core_tokenizer_resource_digest(distinct_dir)
    assert d_shared == compute_core_tokenizer_resource_digest(copy_dir)
    assert d_distinct != d_shared

    # 2. Hai thư mục khác nhau nhưng nội dung tài nguyên lõi giống hệt nhau -> gate3_ready_for_decision=False
    cfg_dup_bytes = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "models": [
                    {
                        "name": "phobert_base_v2",
                        "local_path": "local_toks/shared_nomock",
                        "enabled": True,
                    },
                    {
                        "name": "bamibert",
                        "local_path": "local_toks/copy_nomock",
                        "enabled": True,
                    },
                ]
            }
        },
        repo_root=tmp_repo,
    )
    out_dup = analyze_token_lengths(corpus, cfg_dup_bytes, repo_root=tmp_repo)
    assert out_dup.result.gate3_ready_for_decision is False
    assert "priority_encoder_duplicate_core_resource" in out_dup.warnings

    # 3. Hai thư mục nội dung lõi khác nhau, có expected digests, nhưng backend là spy/mock -> vẫn False (offline analysis vẫn chạy)
    cfg_spy_with_digests = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "expected_processed_records_sha256": corpus.input_fingerprints.processed_records_sha256,
                "models": [
                    {
                        "name": "phobert_base_v2",
                        "local_path": "local_toks/shared_nomock",
                        "expected_core_resource_sha256": d_shared,
                        "enabled": True,
                    },
                    {
                        "name": "bamibert",
                        "local_path": "local_toks/distinct_nomock",
                        "expected_core_resource_sha256": d_distinct,
                        "enabled": True,
                    },
                ],
            }
        },
        repo_root=tmp_repo,
    )
    out_spy_ok = analyze_token_lengths(corpus, cfg_spy_with_digests, repo_root=tmp_repo)
    assert [
        m.status
        for m in out_spy_ok.result.models
        if m.model_name in {"phobert_base_v2", "bamibert"}
    ] == [
        "completed",
        "completed",
    ]
    assert out_spy_ok.result.gate3_ready_for_decision is False
    assert "unverified_tokenizer_backend" in out_spy_ok.warnings

    # 4. Dương tính ở evaluate_gate3_readiness khi đầy đủ bằng chứng mô phỏng xác thực (không tự approve Gate 3)
    pho_sum = next(
        m for m in out_spy_ok.result.models if m.model_name == "phobert_base_v2"
    )
    bami_sum = next(m for m in out_spy_ok.result.models if m.model_name == "bamibert")
    pr_ok, al_ok, g3_ok, warns_ok = evaluate_gate3_readiness(
        specs=cfg_spy_with_digests.token_analysis.models,
        model_summaries=[pho_sum, bami_sum],
        real_tokenizer_flags={"phobert_base_v2": True, "bamibert": True},
        resource_fingerprints={
            "phobert_base_v2": "1" * 64,
            "bamibert": "2" * 64,
            "phobert_base_v2.core_resource_sha256": d_shared,
            "bamibert.core_resource_sha256": d_distinct,
        },
        core_resource_digests={"phobert_base_v2": d_shared, "bamibert": d_distinct},
        resolved_local_dirs={"phobert_base_v2": shared_dir, "bamibert": distinct_dir},
        valid_pref_keys_by_model={
            "phobert_base_v2": frozenset({("rec_1", "edited")}),
            "bamibert": frozenset({("rec_1", "edited")}),
        },
        is_trial_input=False,
        using_injected_counters=False,
        corpus_provenance_verified=True,
    )
    assert (pr_ok, al_ok, g3_ok, warns_ok) == (True, True, True, ())

    # 5. Publisher chặn nếu giả mạo gate3_ready_for_decision=True nhưng thiếu expected_processed_records_sha256 hoặc trùng core_resource_sha256
    bundle = _build_rev02_bundle_for_lengths(
        tmp_repo,
        monkeypatch,
        token_lengths=[30, 40],
        bamibert_cap=None,
    )
    safe_base = bundle["summary"].safe_config.model_dump(mode="python") | {
        "export_csv_tables": False,
        "expected_processed_records_sha256": bundle[
            "summary"
        ].input_fingerprints.processed_records_sha256,
        "tokenizers": [
            (
                tok | {"expected_core_resource_sha256": "a" * 64}
                if tok["name"] == "phobert_base_v2"
                else (
                    tok | {"expected_core_resource_sha256": "b" * 64}
                    if tok["name"] == "bamibert"
                    else tok
                )
            )
            for tok in bundle["summary"].safe_config.model_dump(mode="python")[
                "tokenizers"
            ]
        ],
    }
    from vov_data_analysis.schemas import (
        ModuleExecutionRecord,
        RunMetadata,
        SafeAnalysisConfigSnapshot,
    )

    safe_forged_obj = SafeAnalysisConfigSnapshot.model_validate(safe_base)
    execs_dup_fp = [
        (
            ModuleExecutionRecord.model_validate(
                rec.model_dump(mode="python")
                | {
                    "resource_fingerprints": dict(rec.resource_fingerprints)
                    | {
                        "phobert_base_v2.core_resource_sha256": "a" * 64,
                        "bamibert.core_resource_sha256": "a" * 64,  # cố ý trùng
                    }
                }
            )
            if rec.module_name == "token_analysis"
            else rec
        )
        for rec in bundle["summary"].module_executions
    ]
    tok_ready = bundle["summary"].token_analysis.model_copy(
        update={
            "priority_models_exact_ready": True,
            "encoder_comparison_aligned": True,
            "gate3_ready_for_decision": True,
        }
    )
    s_dup_fp = bundle["summary"].model_copy(
        update={
            "safe_config": safe_forged_obj,
            "module_executions": execs_dup_fp,
            "token_analysis": tok_ready,
        }
    )
    m_dup_fp = RunMetadata.model_validate(
        bundle["meta"].model_dump(mode="python")
        | {
            "safe_config": safe_forged_obj,
            "config_snapshot_sha256": compute_config_snapshot_sha256(safe_forged_obj),
            "module_executions": [r.model_dump(mode="python") for r in execs_dup_fp],
        }
    )
    with pytest.raises(ReportExportError):
        publish_partial_outputs(
            summary=s_dup_fp,
            run_metadata=m_dup_fp,
            tables={},
            manual_review_tables={},
            output_dir="artifacts/reports/rev02_gate3_dup_fp",
            repo_root=tmp_repo,
        )


def test_rev02_p1_no_usable_transcripts_and_partial_variant_status(
    tmp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev 02 P1-5: không báo completed khi không đo được transcript usable nào; phân biệt với '!!!'."""
    from tests.analysis.test_transcript_stats import _make_state

    base_cfg_path = tmp_repo / "configs" / "analysis.example.yaml"
    cfg_default = load_analysis_config(base_cfg_path, repo_root=tmp_repo)

    # 1. Toàn khoảng trắng ở original, không có edited, TF-IDF mặc định -> SKIPPED, reason='no_usable_transcripts'
    rec_ws = _make_record(1, cluster_id="dup_0201", original_text="   \t\n  ")
    corpus_ws = _build_corpus([rec_ws])
    out_ws = analyze_token_lengths(corpus_ws, cfg_default, repo_root=tmp_repo)
    assert out_ws.result.tfidf is not None
    assert out_ws.result.tfidf.status == "skipped"
    assert out_ws.result.tfidf.skip_reason == "no_usable_transcripts"
    assert out_ws.tfidf_ngrams_df.empty
    assert out_ws.has_any_valid_measurement is False
    assert out_ws.result.gate3_ready_for_decision is False

    mod_ws = pipeline_mod._run_token_analysis_module(
        corpus_ws, cfg_default, corpus_ws.dataframe_copy()
    )
    assert mod_ws.status == ModuleRunState.SKIPPED
    assert mod_ws.reason == "no_usable_transcripts"
    assert mod_ws.tables == {}
    assert mod_ws.resource_fingerprints == {}

    # E2E CLI với bản ghi toàn khoảng trắng -> không xuất bảng giả của token_analysis
    publish_phase02_outputs(tmp_repo, [rec_ws])
    rc_ws = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            "artifacts/reports/rev02_ws_only",
            "--modules",
            "transcript_stats",
            "token_analysis",
        ],
        repo_root=tmp_repo,
    )
    assert rc_ws == 0, capsys.readouterr().err
    ws_dir = tmp_repo / "artifacts/reports/rev02_ws_only"
    sum_ws = _verify_published_manifest_and_files(ws_dir)
    exec_ws = {r.module_name: r for r in sum_ws.module_executions}
    assert exec_ws["token_analysis"].status == ModuleRunState.SKIPPED
    assert exec_ws["token_analysis"].reason == "no_usable_transcripts"
    assert not (ws_dir / "tables" / "tfidf_ngrams.csv").exists()

    # 2. Extraction hỏng hoặc integrity không đạt -> cũng SKIPPED 'no_usable_transcripts'
    rec_bad_ext = _make_record(
        2,
        cluster_id="dup_0202",
        original_text=None,
        orig_state=_make_state(
            collector_status="ok",
            file_exists=True,
            integrity_passed=True,
            extraction_succeeded=False,
        ),
    )
    rec_bad_int = _make_record(
        3,
        cluster_id="dup_0203",
        original_text=None,
        orig_state=_make_state(
            collector_status="ok",
            file_exists=True,
            integrity_passed=False,
            extraction_succeeded=None,
        ),
    )
    for bad_rec in (rec_bad_ext, rec_bad_int):
        c_bad = _build_corpus([bad_rec])
        mod_bad = pipeline_mod._run_token_analysis_module(
            c_bad, cfg_default, c_bad.dataframe_copy()
        )
        assert mod_bad.status == ModuleRunState.SKIPPED
        assert mod_bad.reason == "no_usable_transcripts"

    # 3. Tắt mọi nhánh -> SKIPPED 'all_branches_disabled'
    cfg_disabled = load_analysis_config(
        base_cfg_path,
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "qwen3_8b": {"enabled": False},
                "models": [
                    {"name": "phobert_base_v2", "enabled": False},
                    {"name": "bamibert", "enabled": False},
                ],
            }
        },
        repo_root=tmp_repo,
    )
    c_valid = _build_corpus(
        [_make_record(4, cluster_id="dup_0204", original_text="ban tin thoi su")]
    )
    mod_dis = pipeline_mod._run_token_analysis_module(
        c_valid, cfg_disabled, c_valid.dataframe_copy()
    )
    assert mod_dis.status == ModuleRunState.SKIPPED
    assert mod_dis.reason == "all_branches_disabled"

    # 4. Chỉ có "!!!" (có văn bản usable nhưng không sinh n-gram) -> TF-IDF completed với n_measured=1, n_zero=1, ratio=1.0
    #    và giữ quy ước C=0 / R=0 cho encoder / Qwen (n_valid=0, overflow_rate=None)
    _copy_mock_tokenizer(tmp_repo / "local_toks" / "phobert")
    _copy_mock_tokenizer(tmp_repo / "local_toks" / "qwen3_8b")
    _setup_mock_hf_and_pyvi(monkeypatch)
    rec_punct = _make_record(5, cluster_id="dup_0205", original_text="!!!")
    publish_phase02_outputs(tmp_repo, [rec_punct])
    rc_punct = cli_eda.main(
        [
            "--config",
            str(base_cfg_path),
            "--output-dir",
            "artifacts/reports/rev02_punct",
            "--modules",
            "transcript_stats",
            "token_analysis",
        ],
        repo_root=tmp_repo,
    )
    assert rc_punct == 0, capsys.readouterr().err
    sum_punct = _verify_published_manifest_and_files(
        tmp_repo / "artifacts/reports/rev02_punct"
    )
    assert sum_punct.token_analysis is not None
    assert sum_punct.token_analysis.tfidf is not None
    assert sum_punct.token_analysis.tfidf.status == "completed"
    assert sum_punct.token_analysis.tfidf.n_measured == 1
    assert sum_punct.token_analysis.tfidf.n_zero_feature_docs == 1
    assert sum_punct.token_analysis.tfidf.zero_feature_ratio == pytest.approx(1.0)

    c_punct = _build_corpus([rec_punct])
    cfg_zero_cr = load_analysis_config(
        base_cfg_path,
        cli_overrides={
            "token_analysis": {
                "tfidf": {"enabled": False},
                "qwen3_8b": {
                    "enabled": True,
                    "local_path": "local_toks/qwen3_8b",
                },
                "models": [
                    {
                        "name": "phobert_base_v2",
                        "local_path": "local_toks/phobert",
                        "enabled": True,
                    }
                ],
            }
        },
        repo_root=tmp_repo,
    )

    class _ZeroPunctTokenizer(_SpyHFTokenizer):
        def encode(
            self,
            text: str,
            *,
            add_special_tokens: bool = True,
            truncation: bool = False,
            padding: bool = False,
        ) -> list[int]:
            _ = (text, truncation, padding)
            return [2, 3] if add_special_tokens else []

    zero_out = analyze_token_lengths(
        c_punct,
        cfg_zero_cr,
        counters=[
            _FixedCounter(
                model_name="phobert_base_v2",
                checkpoint_id="vinai/phobert-base-v2",
                is_exact=True,
                word_segmentation="pyvi",
                special_tokens=2,
                count_fn=lambda _t: 0,
            )
        ],
        repo_root=tmp_repo,
        qwen_tokenizer_loader=lambda *a, **kw: _ZeroPunctTokenizer(),
    )
    pho_zero = next(
        m for m in zero_out.result.models if m.model_name == "phobert_base_v2"
    )
    assert pho_zero.status == "completed"
    assert pho_zero.total_content_tokens == 0
    assert all(v is None for v in pho_zero.overflow_rates_by_threshold.values())
    assert zero_out.result.qwen3_8b is not None
    assert zero_out.result.qwen3_8b.n_raw_measured == 1
    assert zero_out.result.qwen3_8b.n_zero_raw == 1
    assert zero_out.result.qwen3_8b.n_valid_raw == 0
    assert all(p.overflow_rate is None for p in zero_out.result.qwen3_8b.profiles)

    # 5. Chỉ có original hoặc chỉ có edited, cùng trường hợp tắt 1 nhánh khi nhánh khác còn hợp lệ -> vẫn COMPLETED
    for variant_rec in (
        _make_record(6, cluster_id="dup_0206", original_text="ban tin sang"),
        _make_record(7, cluster_id="dup_0207", edited_text="ban tin bien tap"),
    ):
        c_var = _build_corpus([variant_rec])
        mod_var = pipeline_mod._run_token_analysis_module(
            c_var, cfg_default, c_var.dataframe_copy()
        )
        assert mod_var.status == ModuleRunState.COMPLETED
        assert "tfidf_ngrams" in mod_var.tables


def _write_rev03_fake_pyvi_pkg(
    site_root: Path,
    *,
    submodule_body: str | None = (
        'def tokenize(text: str) -> str:\n    return text.replace("học sinh", "học_sinh")\n'
    ),
) -> Path:
    pkg_dir = site_root / "pyvi"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text('__author__ = "trungtv"\n', encoding="utf-8")
    if submodule_body is not None:
        (pkg_dir / "ViTokenizer.py").write_text(submodule_body, encoding="utf-8")
    return site_root


def test_rev03_pyvi_submodule_fresh_process_token_analysis_and_cli(
    tmp_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    publish_phase02_outputs: Callable[..., dict[str, Path]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rev 03: kiểm tra `analyze_token_lengths` đầu tiên trong tiến trình mới + CLI E2E với cấu trúc PyVi thật."""
    from vov_data_analysis.config import REPO_ROOT

    _copy_mock_tokenizer(tmp_repo / "local_toks" / "phobert")
    _copy_mock_tokenizer(tmp_repo / "local_toks" / "bamibert")
    _copy_mock_tokenizer(tmp_repo / "local_toks" / "qwen3_8b")

    fake_site_ok = _write_rev03_fake_pyvi_pkg(tmp_path / "fake_site_ok")
    fake_site_no_submod = _write_rev03_fake_pyvi_pkg(
        tmp_path / "fake_site_no_submod", submodule_body=None
    )
    fake_site_bad_tok = _write_rev03_fake_pyvi_pkg(
        tmp_path / "fake_site_bad_tok", submodule_body="tokenize = 123\n"
    )

    # 1. Tiến trình Python mới chỉ gọi `analyze_token_lengths` đầu tiên (KHÔNG gọi transcript_stats trước)
    sub_code = (
        "import pathlib, sys, types\n"
        f"sys.path.insert(0, {str(REPO_ROOT)!r})\n"
        f"sys.path.insert(0, {str(fake_site_ok)!r})\n"
        "assert 'pyvi' not in sys.modules and 'pyvi.ViTokenizer' not in sys.modules\n"
        "import pyvi\n"
        "assert not hasattr(pyvi, 'ViTokenizer')\n"
        "assert 'pyvi.ViTokenizer' not in sys.modules\n"
        "recorded_encode_texts = {}\n"
        "class _PerPathSpyHF:\n"
        "    vocab_size = 32000\n"
        "    chat_template = 'fake_jinja_v1'\n"
        "    def __init__(self, key):\n"
        "        self.key = key\n"
        "    def encode(self, text, *, add_special_tokens=True, truncation=False, padding=False):\n"
        "        if not add_special_tokens:\n"
        "            recorded_encode_texts.setdefault(self.key, []).append(text)\n"
        "        c = [10 + i for i, _ in enumerate(text.split())]\n"
        "        return ([2] + c + [3]) if add_special_tokens else c\n"
        "    def apply_chat_template(self, messages, *, tokenize=True, add_generation_prompt=False, enable_thinking=True, truncation=False, padding=False, return_dict=False):\n"
        "        return [100] + [200 + i for i in range(12)]\n"
        "fake_tf = types.ModuleType('transformers')\n"
        "fake_tf.__version__ = '4.51.0-spy'\n"
        "class _FakeAuto:\n"
        "    @staticmethod\n"
        "    def from_pretrained(path_arg, **kwargs):\n"
        "        name = pathlib.Path(path_arg).name\n"
        "        return _PerPathSpyHF(name)\n"
        "fake_tf.AutoTokenizer = _FakeAuto\n"
        "sys.modules['transformers'] = fake_tf\n"
        "from tests.analysis.test_transcript_stats import _build_corpus, _make_record\n"
        "from vov_data_analysis.config import load_analysis_config\n"
        "from vov_data_analysis.token_analysis import analyze_token_lengths\n"
        f"repo = pathlib.Path({str(tmp_repo)!r})\n"
        "cfg = load_analysis_config(\n"
        "    repo / 'configs' / 'analysis.example.yaml',\n"
        "    cli_overrides={'token_analysis': {\n"
        "        'qwen3_8b': {'enabled': True, 'local_path': 'local_toks/qwen3_8b'},\n"
        "        'models': [\n"
        "            {'name': 'phobert_base_v2', 'local_path': 'local_toks/phobert', 'enabled': True},\n"
        "            {'name': 'bamibert', 'local_path': 'local_toks/bamibert', 'enabled': True},\n"
        "        ],\n"
        "    }},\n"
        "    repo_root=repo,\n"
        ")\n"
        "rec = _make_record(1, cluster_id='dup_0001', original_text='học sinh đi học', edited_text='học sinh đi học')\n"
        "corpus = _build_corpus([rec])\n"
        "out = analyze_token_lengths(corpus, cfg, repo_root=repo)\n"
        "pho = next(m for m in out.result.models if m.model_name == 'phobert_base_v2')\n"
        "bami = next(m for m in out.result.models if m.model_name == 'bamibert')\n"
        "assert pho.status == 'completed', (pho.status, pho.skip_reason)\n"
        "assert bami.status == 'completed'\n"
        "assert out.result.qwen3_8b is not None and out.result.qwen3_8b.raw_status == 'completed'\n"
        "assert recorded_encode_texts['phobert'] == ['học_sinh đi học', 'học_sinh đi học']\n"
        "assert recorded_encode_texts['bamibert'] == ['học sinh đi học', 'học sinh đi học']\n"
        "assert recorded_encode_texts['qwen3_8b'] == ['học sinh đi học', 'học sinh đi học']\n"
        "assert out.result.gate3_ready_for_decision is False\n"
    )
    env = dict(os.environ)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-c", sub_code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Fresh subprocess failed (exit={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )

    # 2. Cô lập HF spy trong tiến trình test cho các ca thiếu submodule / không callable / TF-IDF / CLI
    fake_tf = types.ModuleType("transformers")
    fake_tf.__version__ = "4.51.0-spy"  # type: ignore[attr-defined]

    class _FakeAuto:
        @staticmethod
        def from_pretrained(path_arg: str, **kwargs: Any) -> _SpyHFTokenizer:
            _ = (path_arg, kwargs)
            return _SpyHFTokenizer(vocab_size=32000)

    fake_tf.AutoTokenizer = _FakeAuto  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "transformers", fake_tf)

    corpus = _build_corpus(
        [
            _make_record(
                1,
                cluster_id="dup_0001",
                original_text="học sinh đi học",
                edited_text="học sinh đi học",
            )
        ]
    )

    saved_pyvi_mods = {
        k: sys.modules[k]
        for k in list(sys.modules)
        if k == "pyvi" or k.startswith("pyvi.")
    }
    try:
        for bad_site in (fake_site_no_submod, fake_site_bad_tok):
            for policy in ("warn_and_skip_exact", "fail"):
                for mod_name in list(sys.modules):
                    if mod_name == "pyvi" or mod_name.startswith("pyvi."):
                        sys.modules.pop(mod_name, None)
                monkeypatch.syspath_prepend(str(bad_site))
                cfg_bad = load_analysis_config(
                    tmp_repo / "configs" / "analysis.example.yaml",
                    cli_overrides={
                        "token_analysis": {
                            "missing_tokenizer_policy": policy,
                            "models": [
                                {
                                    "name": "phobert_base_v2",
                                    "local_path": "local_toks/phobert",
                                    "enabled": True,
                                }
                            ],
                        }
                    },
                    repo_root=tmp_repo,
                )
                if policy == "fail":
                    with pytest.raises(
                        TokenizerUnavailableError, match="missing_pyvi_backend"
                    ):
                        analyze_token_lengths(corpus, cfg_bad, repo_root=tmp_repo)
                else:
                    out_bad = analyze_token_lengths(corpus, cfg_bad, repo_root=tmp_repo)
                    pho_bad = next(
                        m
                        for m in out_bad.result.models
                        if m.model_name == "phobert_base_v2"
                    )
                    assert pho_bad.status == "skipped"
                    assert pho_bad.skip_reason == "missing_pyvi_backend"
                    assert out_bad.result.gate3_ready_for_decision is False

        # TF-IDF đơn lẻ không phụ thuộc PyVi
        with monkeypatch.context() as mp:
            mp.setitem(sys.modules, "pyvi", None)  # type: ignore[arg-type]
            cfg_tfidf_only = load_analysis_config(
                tmp_repo / "configs" / "analysis.example.yaml", repo_root=tmp_repo
            )
            out_tfidf = analyze_token_lengths(
                corpus, cfg_tfidf_only, repo_root=tmp_repo
            )
            assert out_tfidf.result.tfidf is not None
            assert out_tfidf.result.tfidf.status == "completed"

        # 3. Lượt CLI E2E với cấu trúc gói PyVi đúng upstream: đọc lại CSV, JSON và manifest
        for mod_name in list(sys.modules):
            if mod_name == "pyvi" or mod_name.startswith("pyvi."):
                sys.modules.pop(mod_name, None)
        monkeypatch.syspath_prepend(str(fake_site_ok))
        assert not hasattr(importlib.import_module("pyvi"), "ViTokenizer")
        assert "pyvi.ViTokenizer" not in sys.modules

        publish_phase02_outputs(
            tmp_repo,
            [
                _make_record(
                    10,
                    cluster_id="dup_0010",
                    original_text="học sinh đi học",
                    edited_text="học sinh đi học",
                )
            ],
        )
        cli_local = tmp_repo / "configs" / "rev03_pyvi.local.yaml"
        cli_local.write_text(
            (
                "token_analysis:\n"
                "  tfidf:\n"
                "    enabled: true\n"
                "  models:\n"
                "    - name: phobert_base_v2\n"
                "      local_path: local_toks/phobert\n"
                "      enabled: true\n"
                "    - name: bamibert\n"
                "      local_path: local_toks/bamibert\n"
                "      enabled: true\n"
            ),
            encoding="utf-8",
        )
        cli_out_rel = "artifacts/reports/rev03_pyvi_cli"
        rc = cli_eda.main(
            [
                "--config",
                str(tmp_repo / "configs" / "analysis.example.yaml"),
                "--local-config",
                str(cli_local),
                "--output-dir",
                cli_out_rel,
                "--modules",
                "transcript_stats",
                "token_analysis",
            ],
            repo_root=tmp_repo,
        )
        captured = capsys.readouterr()
        assert rc == 0, captured.err

        cli_out_dir = tmp_repo / cli_out_rel
        cli_summary = _verify_published_manifest_and_files(cli_out_dir)
        assert "pyvi_unavailable_for_transcript_stats" not in cli_summary.warnings
        assert cli_summary.token_analysis is not None
        pho_cli = next(
            m
            for m in cli_summary.token_analysis.models
            if m.model_name == "phobert_base_v2"
        )
        assert pho_cli.status == "completed"
        assert cli_summary.token_analysis.gate3_ready_for_decision is False

        tl_csv = pd.read_csv(cli_out_dir / "tables" / "transcript_lengths.csv")
        pyvi_csv = tl_csv[tl_csv["metric"] == "word_count_pyvi"]
        assert len(pyvi_csv) == 5
        assert all(float(v) == 3.0 for v in pyvi_csv["mean"])
        assert (cli_out_dir / "tables" / "token_lengths.csv").is_file()
        assert (cli_out_dir / "tables" / "token_overflow.csv").is_file()
        assert (cli_out_dir / "tables" / "tfidf_ngrams.csv").is_file()
    finally:
        for mod_name in list(sys.modules):
            if mod_name == "pyvi" or mod_name.startswith("pyvi."):
                sys.modules.pop(mod_name, None)
        sys.modules.update(saved_pyvi_mods)
