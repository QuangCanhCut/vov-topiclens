"""Phân tích độ dài đầu vào cho bốn phương pháp thực nghiệm và kiểm định Gate 3 (`token_analysis.py`).

Nhiệm vụ của file này (Step 05 v2):
- Nhánh 1 — **TF-IDF + Linear SVM** (`vi_unigram_bigram_v1`): chuẩn hóa NFC trên bản sao riêng,
  dùng `TfidfVectorizer.build_analyzer()` đếm số lượt unigram `U`, bigram `G`, tổng `F = U + G`,
  số n-gram khác nhau `D` và tỷ lệ `F == 0` trước khi học từ vựng (tuyệt đối không `fit`/`transform`).
- Nhánh 2 — **Hai Encoder** (`phobert_base_v2` 256/`pyvi`, `bamibert` 2048/`none`) + tiện ích chạy thử
  `LightweightTokenEstimator` (mặc định tắt): đếm `C` (`add_special_tokens=False`) và `L`
  (`add_special_tokens=True`) không truncation/padding, kiểm chứng `L - C == special_tokens`,
  tính tỷ lệ tràn theo `comparison_thresholds`, ước lượng số chunk theo `checkpoint_max_length` và
  `deployment_eval_cap` (`[EXPERIMENTAL]`) trên cùng tập đại diện.
- Nhánh 3 — **Qwen3-8B** (`Qwen/Qwen3-8B`, tắt thinking): nạp tokenizer offline an toàn, đếm
  raw `R` một lần và prompt `P` qua `apply_chat_template(..., add_generation_prompt=True,
  enable_thinking=False)` trên 2 profile mô phỏng cố định (`is_proxy=True`), đánh giá ngân sách
  `required = P + A`, `remaining = H - required` (cho phép âm) và tràn ngữ cảnh (không tính chunk).
- Tạo dấu vân tay SHA-256 xác định cho mọi tài nguyên/backend đã dùng, tuyệt đối không tải mạng,
  không lưu nội dung văn bản hoặc đường dẫn cục bộ ra ngoài, và giữ `gate3_ready_for_decision=False`
  khi thiếu exact tokenizer ưu tiên, dùng mock/estimator/trial hoặc lệch mẫu số so sánh.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import stat
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

import pandas as pd

from vov_data_analysis.config import (
    QWEN3_FEW_SHOT_EXAMPLES_V1,
    QWEN3_PROMPT_SPEC_VERSION,
    QWEN3_SYSTEM_PROMPT_V1,
    QWEN3_USER_PREFIX_V1,
    REPO_ROOT,
    TFIDF_ANALYZER_SPEC_VERSION,
    AnalysisConfig,
    Qwen3TokenAnalysisConfig,
    TfidfTokenAnalysisConfig,
    TokenizerSpecConfig,
)
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.schemas import (
    PRIORITY_ENCODER_CONTRACTS,
    DistributionSummary,
    Qwen3PromptBudgetSummary,
    QwenPromptProfileSummary,
    TfidfNgramSummary,
    TokenAnalysisResult,
    TokenizerModelSummary,
    _is_within_directory,
    check_priority_model_summary_eligible,
)
from vov_data_analysis.transcript_stats import (
    SLICE_ORDER,
    TranscriptSample,
    TranscriptSlice,
    build_transcript_slices,
    compute_distribution_summary,
    compute_signed_distribution_summary,
    validate_corpus_and_config,
)

TFIDF_PROFILE_V1 = "vi_unigram_bigram_v1"
TFIDF_TOKEN_PATTERN = r"(?u)\b\w+\b"
QWEN3_NATIVE_CONTEXT = 32768
QWEN3_ZERO_SHOT_PROFILE = "zero_shot_proxy_v1"
QWEN3_FEW_SHOT_PROFILE = "few_shot_proxy_v1"

_WHITELISTED_TOKENIZER_FILES: tuple[str, ...] = (
    "added_tokens.json",
    "bpe.codes",
    "chat_template.jinja",
    "merges.txt",
    "sentencepiece.bpe.model",
    "special_tokens_map.json",
    "spiece.model",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.json",
    "vocab.txt",
)
_CORE_TOKENIZER_FILES: frozenset[str] = frozenset(
    {
        "bpe.codes",
        "sentencepiece.bpe.model",
        "spiece.model",
        "tokenizer.json",
        "vocab.json",
        "vocab.txt",
    }
)
_CORE_TOKENIZER_DIGEST_FILES: frozenset[str] = frozenset(
    {
        "bpe.codes",
        "merges.txt",
        "sentencepiece.bpe.model",
        "spiece.model",
        "tokenizer.json",
        "vocab.json",
        "vocab.txt",
    }
)

TOKEN_LENGTHS_COLUMNS: tuple[str, ...] = (
    "model_name",
    "is_exact",
    "word_segmentation",
    "scope",
    "variant",
    "metric",
    "n_input",
    "n_usable",
    "n_measured",
    "n_excluded",
    "n_zero_content",
    "n_valid",
    "total_tokens",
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
)

TOKEN_OVERFLOW_COLUMNS: tuple[str, ...] = (
    "model_name",
    "is_exact",
    "word_segmentation",
    "scope",
    "variant",
    "scenario_kind",
    "threshold_tokens",
    "max_total_length",
    "special_tokens",
    "overlap_tokens",
    "n_valid",
    "n_zero_content",
    "n_overflow",
    "overflow_rate",
    "chunk_count_total",
    "chunk_mean",
    "chunk_std",
    "chunk_min",
    "chunk_p10",
    "chunk_p25",
    "chunk_p50",
    "chunk_p75",
    "chunk_p90",
    "chunk_p95",
    "chunk_p99",
    "chunk_max",
    "chunk_iqr",
)

TFIDF_NGRAMS_COLUMNS: tuple[str, ...] = (
    "scope",
    "variant",
    "profile",
    "metric",
    "n_input",
    "n_usable",
    "n_measured",
    "n_excluded",
    "total_count",
    "n_zero_feature_docs",
    "zero_feature_ratio",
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
)

QWEN_PROMPT_BUDGET_COLUMNS: tuple[str, ...] = (
    "scope",
    "variant",
    "profile_name",
    "is_proxy",
    "limit_kind",
    "context_limit",
    "reserved_output_tokens",
    "n_input",
    "n_usable",
    "n_measured",
    "n_zero_raw",
    "n_valid",
    "n_overflow",
    "overflow_rate",
    "token_mean",
    "token_std",
    "token_min",
    "token_p10",
    "token_p25",
    "token_p50",
    "token_p75",
    "token_p90",
    "token_p95",
    "token_p99",
    "token_max",
    "token_iqr",
    "overhead_mean",
    "overhead_p50",
    "overhead_max",
    "remaining_mean",
    "remaining_min",
    "remaining_p10",
    "remaining_p50",
    "remaining_max",
    "shortfall_max",
    "headroom_min",
)

ALLOWED_TOKEN_ANALYSIS_ERROR_CODES: frozenset[str] = frozenset(
    {
        "chat_template_contract_error",
        "counter_spec_mismatch",
        "duplicate_counter_model_name",
        "invalid_chunk_parameters",
        "invalid_qwen_budget_parameters",
        "invalid_tokenizer_output",
        "invalid_word_segmentation_spec",
        "missing_chat_template",
        "missing_local_tokenizer",
        "missing_local_tokenizer_path",
        "missing_pyvi_backend",
        "missing_tokenizer_backend",
        "missing_tokenizer_resources",
        "network_download_forbidden",
        "special_tokens_mismatch",
        "unsafe_local_tokenizer_path",
        "unsupported_chat_template_kwargs",
    }
)


class TokenizerUnavailableError(RuntimeError):
    """Lỗi thiếu tài nguyên hoặc thư viện tokenizer offline (không lộ path hay text)."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(f"[{error_code}] {message}")


class TokenAnalysisContractError(ValueError):
    """Lỗi vi phạm hợp đồng toán học, cấu hình hoặc đầu ra tokenizer (phải fail sạch)."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(f"[{error_code}] {message}")


@dataclass(frozen=True)
class TokenCountMeasurement:
    """Số đếm token cho một văn bản đơn lẻ (`content_tokens` và `total_tokens`)."""

    content_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class TfidfDocMeasurement:
    """Số đếm n-gram TF-IDF trước khi học từ vựng cho một văn bản."""

    unigram_count: int
    bigram_count: int
    total_ngram_count: int
    distinct_ngram_count: int


@dataclass(frozen=True)
class TokenAnalysisOutput:
    """Đầu ra chuẩn hóa của `analyze_token_lengths` (không ghi đĩa trong module)."""

    result: TokenAnalysisResult
    token_lengths_df: pd.DataFrame
    token_overflow_df: pd.DataFrame
    tfidf_ngrams_df: pd.DataFrame
    qwen_prompt_budget_df: pd.DataFrame
    resource_fingerprints: dict[str, str]
    warnings: tuple[str, ...] = ()
    has_any_valid_measurement: bool = False
    module_skip_reason: str | None = None


def _require_strict_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, not {type(value).__name__}.")
    return value


def estimate_chunk_count(
    content_token_count: int,
    max_total_length: int,
    *,
    special_tokens: int = 2,
    overlap_tokens: int = 64,
) -> int:
    """Ước lượng số đoạn (chunk) theo công thức chuẩn `B = M - S`, `0 <= O < B`."""
    c_val = _require_strict_int(content_token_count, "content_token_count")
    m_val = _require_strict_int(max_total_length, "max_total_length")
    s_val = _require_strict_int(special_tokens, "special_tokens")
    o_val = _require_strict_int(overlap_tokens, "overlap_tokens")

    if c_val < 0:
        raise ValueError("content_token_count must be >= 0.")
    if s_val < 0:
        raise ValueError("special_tokens must be >= 0.")
    if m_val <= s_val:
        raise ValueError("max_total_length (M) must be > special_tokens (S).")
    budget = m_val - s_val
    if o_val < 0 or o_val >= budget:
        raise ValueError("overlap_tokens (O) must satisfy 0 <= O < M - S.")

    if c_val == 0:
        return 0
    if c_val <= budget:
        return 1
    stride = budget - o_val
    return 1 + ((c_val - budget + stride - 1) // stride)


def _sha256_canonical_json(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(os.path, "isjunction", None)
        if callable(is_junction) and is_junction(path):
            return True
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return True
        reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0
        file_attrs = getattr(st, "st_file_attributes", None) or 0
        return bool(reparse_attr and (file_attrs & reparse_attr))
    except OSError:
        return False


def _ensure_no_escaping_relative_ancestors(candidate: Path, root: Path) -> None:
    try:
        rel_parts = candidate.relative_to(root).parts
    except ValueError:
        return
    current = root
    for part in rel_parts:
        current = current / part
        if _is_reparse_or_symlink(current):
            raise TokenizerUnavailableError(
                "unsafe_local_tokenizer_path",
                "Local tokenizer path contains a symlink or junction.",
            )
        if current.exists():
            resolved = current.resolve(strict=False)
            if not _is_within_directory(resolved, root):
                raise TokenizerUnavailableError(
                    "unsafe_local_tokenizer_path",
                    "Local tokenizer path resolves outside repository root.",
                )


def resolve_safe_local_tokenizer_dir(
    local_path: str | None,
    *,
    repo_root: Path | str | None = None,
) -> Path:
    """Phân giải và xác thực thư mục tokenizer cục bộ (không phụ thuộc CWD, không fallback Hub)."""
    if local_path is None:
        raise TokenizerUnavailableError(
            "missing_local_tokenizer_path",
            "local_path is not configured for offline exact tokenizer.",
        )
    if (
        not isinstance(local_path, str)
        or not local_path.strip()
        or "\x00" in local_path
    ):
        raise TokenizerUnavailableError(
            "unsafe_local_tokenizer_path",
            "Configured local_path must be a clean non-empty path string.",
        )
    cleaned = local_path.strip()
    effective_root = (
        Path(repo_root).resolve(strict=False)
        if repo_root is not None
        else REPO_ROOT.resolve(strict=False)
    )
    raw_path = Path(cleaned)
    if raw_path.is_absolute():
        resolved_dir = raw_path.resolve(strict=False)
    else:
        normalized = cleaned.replace("\\", "/")
        if (
            ".." in PurePosixPath(normalized).parts
            or ".." in PureWindowsPath(cleaned).parts
        ):
            raise TokenizerUnavailableError(
                "unsafe_local_tokenizer_path",
                "Relative local_path must not contain parent directory traversal ('..').",
            )
        candidate = effective_root / raw_path
        _ensure_no_escaping_relative_ancestors(candidate, effective_root)
        resolved_dir = candidate.resolve(strict=False)
        if not _is_within_directory(resolved_dir, effective_root):
            raise TokenizerUnavailableError(
                "unsafe_local_tokenizer_path",
                "Relative local_path escapes repository root.",
            )

    collector_root = (effective_root / "vov_data_collector").resolve(strict=False)
    data_root = (effective_root / "data").resolve(strict=False)
    if _is_within_directory(resolved_dir, collector_root) or _is_within_directory(
        resolved_dir, data_root
    ):
        raise TokenizerUnavailableError(
            "unsafe_local_tokenizer_path",
            "Local tokenizer path must never point inside data/ or vov_data_collector/.",
        )

    if _is_reparse_or_symlink(resolved_dir):
        raise TokenizerUnavailableError(
            "unsafe_local_tokenizer_path",
            "Local tokenizer directory must not be a symlink or junction.",
        )
    if not resolved_dir.exists() or not resolved_dir.is_dir():
        raise TokenizerUnavailableError(
            "missing_local_tokenizer",
            "Configured local tokenizer directory does not exist.",
        )

    found_core = False
    for filename in _WHITELISTED_TOKENIZER_FILES:
        file_path = resolved_dir / filename
        if not file_path.exists() and not _is_reparse_or_symlink(file_path):
            continue
        if _is_reparse_or_symlink(file_path):
            resolved_file = file_path.resolve(strict=False)
            if not _is_within_directory(resolved_file, resolved_dir):
                raise TokenizerUnavailableError(
                    "unsafe_local_tokenizer_path",
                    "Tokenizer resource file resolves outside tokenizer directory.",
                )
        if not file_path.is_file():
            raise TokenizerUnavailableError(
                "unsafe_local_tokenizer_path",
                "Tokenizer resource entry is not a regular file.",
            )
        if filename in _CORE_TOKENIZER_FILES:
            found_core = True

    if not found_core:
        raise TokenizerUnavailableError(
            "missing_tokenizer_resources",
            "Configured local tokenizer directory lacks required tokenizer resource files.",
        )
    return resolved_dir


def _collect_tokenizer_file_digests(local_dir: Path) -> list[dict[str, str]]:
    digests: list[dict[str, str]] = []
    for filename in sorted(_WHITELISTED_TOKENIZER_FILES):
        file_path = local_dir / filename
        if file_path.is_file():
            sha = hashlib.sha256(file_path.read_bytes()).hexdigest()
            digests.append({"file": filename, "sha256": sha})
    return digests


def compute_core_tokenizer_resource_digest(local_dir: Path) -> str:
    """Tính SHA-256 chỉ trên các tệp tài nguyên tokenizer cốt lõi theo byte thực tế.

    Độc lập hoàn toàn với `model_name`, đường dẫn thư mục, `tokenizer_config.json`,
    `special_tokens_map.json`, `checkpoint_id` tự khai, chế độ PyVi hay `deployment_eval_cap`.
    """
    core_digests: list[dict[str, str]] = []
    for filename in sorted(_CORE_TOKENIZER_DIGEST_FILES):
        file_path = local_dir / filename
        if file_path.is_file():
            sha = hashlib.sha256(file_path.read_bytes()).hexdigest()
            core_digests.append({"file": filename, "sha256": sha})
    return _sha256_canonical_json({"core_files": core_digests})


def _is_real_installed_module(mod: Any) -> bool:
    mod_file = getattr(mod, "__file__", None)
    mod_spec = getattr(mod, "__spec__", None)
    return isinstance(mod_file, str) and bool(mod_file.strip()) and mod_spec is not None


def compute_tfidf_resource_fingerprint(config: TfidfTokenAnalysisConfig) -> str:
    """Tính SHA-256 tài nguyên cho nhánh TF-IDF (spec analyzer, NFC, phiên bản scikit-learn)."""
    sklearn_mod = importlib.import_module("sklearn")
    return _sha256_canonical_json(
        {
            "profile": config.profile,
            "analyzer_spec_version": TFIDF_ANALYZER_SPEC_VERSION,
            "unicode_normalization": "NFC",
            "analyzer": "word",
            "lowercase": True,
            "strip_accents": None,
            "stop_words": None,
            "token_pattern": TFIDF_TOKEN_PATTERN,
            "ngram_range": [1, 2],
            "sklearn_version": str(getattr(sklearn_mod, "__version__", "unknown")),
        }
    )


def compute_local_tokenizer_fingerprint(
    local_dir: Path,
    *,
    spec: TokenizerSpecConfig,
    transformers_version: str,
    tokenizers_version: str | None = None,
    pyvi_version: str | None = None,
) -> str:
    """Tính SHA-256 tài nguyên cho tokenizer exact cục bộ (không xuất đường dẫn)."""
    return _sha256_canonical_json(
        {
            "model_name": spec.name,
            "checkpoint_id": spec.checkpoint_id,
            "tokenizer_revision": spec.tokenizer_revision,
            "word_segmentation": spec.word_segmentation,
            "special_tokens": spec.special_tokens,
            "checkpoint_max_length": spec.checkpoint_max_length,
            "deployment_eval_cap": spec.deployment_eval_cap,
            "transformers_version": transformers_version,
            "tokenizers_version": tokenizers_version,
            "pyvi_version": pyvi_version,
            "files": _collect_tokenizer_file_digests(local_dir),
        }
    )


def compute_qwen_resource_fingerprint(
    qcfg: Qwen3TokenAnalysisConfig,
    *,
    local_dir: Path | None,
    chat_template: Any,
    transformers_version: str,
    tokenizers_version: str | None = None,
) -> str:
    """Tính SHA-256 tài nguyên cho Qwen3-8B (tokenizer, chat_template, prompt spec, phiên bản backend)."""
    if isinstance(chat_template, (dict, list)):
        tpl_repr = json.dumps(
            chat_template, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
    else:
        tpl_repr = str(chat_template) if chat_template is not None else ""
    template_sha = hashlib.sha256(tpl_repr.encode("utf-8")).hexdigest()
    file_digests = _collect_tokenizer_file_digests(local_dir) if local_dir else []
    return _sha256_canonical_json(
        {
            "checkpoint_id": qcfg.checkpoint_id,
            "tokenizer_revision": qcfg.tokenizer_revision,
            "native_context": qcfg.native_context,
            "runtime_context": qcfg.runtime_context,
            "reserved_output_tokens": qcfg.reserved_output_tokens,
            "prompt_profiles": list(qcfg.prompt_profiles),
            "enable_thinking": qcfg.enable_thinking,
            "prompt_spec_version": QWEN3_PROMPT_SPEC_VERSION,
            "system_prompt": QWEN3_SYSTEM_PROMPT_V1,
            "user_prefix": QWEN3_USER_PREFIX_V1,
            "few_shot_examples": [list(pair) for pair in QWEN3_FEW_SHOT_EXAMPLES_V1],
            "chat_template_sha256": template_sha,
            "transformers_version": transformers_version,
            "tokenizers_version": tokenizers_version,
            "files": file_digests,
        }
    )


def _get_installed_pkg_version(module_name: str) -> str | None:
    try:
        mod = importlib.import_module(module_name)
    except (ImportError, OSError):
        return None
    ver = getattr(mod, "__version__", None)
    return str(ver) if ver is not None else "unknown"


def _validate_encoder_segmentation_contract(spec: TokenizerSpecConfig) -> None:
    if (
        spec.name == "phobert_base_v2" or spec.checkpoint_id == "vinai/phobert-base-v2"
    ) and spec.word_segmentation != "pyvi":
        raise TokenAnalysisContractError(
            "invalid_word_segmentation_spec",
            "PhoBERT-base-v2 requires word_segmentation='pyvi'.",
        )
    if (
        spec.name == "bamibert" or spec.checkpoint_id == "Qualcomm-AI-Research/BamiBERT"
    ) and spec.word_segmentation != "none":
        raise TokenAnalysisContractError(
            "invalid_word_segmentation_spec",
            "BamiBERT requires word_segmentation='none'.",
        )


def _is_mock_tokenizer_dir(local_dir: Path, tokenizer: Any) -> bool:
    cfg_path = local_dir / "tokenizer_config.json"
    if cfg_path.is_file():
        try:
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg_data = {}
        if isinstance(cfg_data, dict) and cfg_data.get("vov_synthetic_mock") is True:
            return True
    vocab_size = getattr(tokenizer, "vocab_size", None)
    return isinstance(vocab_size, int) and vocab_size < 1000


def _validate_1d_token_ids(raw_ids: Any, *, label: str) -> list[int]:
    if not isinstance(raw_ids, Sequence) or isinstance(
        raw_ids, (str, bytes, bytearray)
    ):
        raise TokenAnalysisContractError(
            "invalid_tokenizer_output",
            f"{label} must return a 1D sequence of integer token IDs.",
        )
    ids: list[int] = []
    for item in raw_ids:
        if isinstance(item, bool) or not isinstance(item, int):
            raise TokenAnalysisContractError(
                "invalid_tokenizer_output",
                f"{label} must return flat integer token IDs without nested batches or booleans.",
            )
        if item < 0:
            raise TokenAnalysisContractError(
                "invalid_tokenizer_output",
                f"{label} returned a negative token ID.",
            )
        ids.append(item)
    return ids


class BaseTokenCounter(ABC):
    """Giao diện trừu tượng cho bộ đếm token (estimator hoặc exact tokenizer)."""

    @property
    @abstractmethod
    def model_name(self) -> str: ...

    @property
    @abstractmethod
    def checkpoint_id(self) -> str | None: ...

    @property
    @abstractmethod
    def is_exact(self) -> bool: ...

    @property
    @abstractmethod
    def word_segmentation(self) -> Literal["none", "pyvi"]: ...

    @property
    @abstractmethod
    def special_tokens(self) -> int: ...

    @property
    def is_verified_real_tokenizer(self) -> bool:
        """Chỉ `True` khi nạp tokenizer sản xuất thật với backend thật và digest đã xác minh."""
        return False

    @property
    def verification_warnings(self) -> tuple[str, ...]:
        """Danh sách mã cảnh báo an toàn về độ tin cậy xác thực tokenizer."""
        return ()

    def core_resource_digest(self) -> str | None:
        """SHA-256 tài nguyên tokenizer cốt lõi độc lập cấu hình (hoặc `None` nếu không có)."""
        return None

    def resolved_local_dir(self) -> Path | None:
        """Thư mục cục bộ đã phân giải dùng nội bộ trong bộ nhớ (không xuất ra ngoài)."""
        return None

    @abstractmethod
    def resource_fingerprint(self) -> str | None: ...

    @abstractmethod
    def count_tokens(self, text: str) -> TokenCountMeasurement: ...


class LightweightTokenEstimator(BaseTokenCounter):
    """Bộ ước lượng nhanh theo hệ số nhân whitespace (`is_exact=False`, chỉ phục vụ chạy thử)."""

    def __init__(self, spec: TokenizerSpecConfig) -> None:
        if spec.mode != "estimator" or spec.multiplier is None:
            raise TokenAnalysisContractError(
                "counter_spec_mismatch",
                "LightweightTokenEstimator requires a spec with mode='estimator' and multiplier.",
            )
        self._spec = spec

    @property
    def model_name(self) -> str:
        return self._spec.name

    @property
    def checkpoint_id(self) -> str | None:
        return self._spec.checkpoint_id

    @property
    def is_exact(self) -> bool:
        return False

    @property
    def word_segmentation(self) -> Literal["none", "pyvi"]:
        return self._spec.word_segmentation

    @property
    def special_tokens(self) -> int:
        return self._spec.special_tokens

    def resource_fingerprint(self) -> str | None:
        return None

    def count_tokens(self, text: str) -> TokenCountMeasurement:
        if not isinstance(text, str):
            raise TokenAnalysisContractError(
                "invalid_tokenizer_output",
                "Input text to LightweightTokenEstimator must be a string.",
            )
        word_units = len(text.split())
        content = round(word_units * float(self._spec.multiplier or 1.5))
        return TokenCountMeasurement(
            content_tokens=content,
            total_tokens=content + self._spec.special_tokens,
        )


class HuggingFaceExactTokenCounter(BaseTokenCounter):
    """Bộ đếm exact offline từ `AutoTokenizer.from_pretrained(..., local_files_only=True)`."""

    def __init__(
        self,
        spec: TokenizerSpecConfig,
        *,
        repo_root: Path | str | None = None,
        allow_network_download: bool = False,
        auto_tokenizer_loader: Callable[..., Any] | None = None,
        pyvi_tokenizer: Any | None = None,
    ) -> None:
        if allow_network_download:
            raise TokenAnalysisContractError(
                "network_download_forbidden",
                "Network downloads are strictly forbidden in offline token analysis.",
            )
        if spec.mode != "exact":
            raise TokenAnalysisContractError(
                "counter_spec_mismatch",
                "HuggingFaceExactTokenCounter requires a spec with mode='exact'.",
            )
        _validate_encoder_segmentation_contract(spec)

        self._spec = spec
        self._local_dir = resolve_safe_local_tokenizer_dir(
            spec.local_path, repo_root=repo_root
        )

        self._vi_tokenizer: Any | None = None
        pyvi_ver: str | None = None
        pyvi_backend_real = True
        if spec.word_segmentation == "pyvi":
            if pyvi_tokenizer is not None:
                self._vi_tokenizer = pyvi_tokenizer
                pyvi_ver = str(getattr(pyvi_tokenizer, "__version__", "injected"))
                pyvi_backend_real = False
            else:
                try:
                    from pyvi import ViTokenizer as vi_tok

                    if vi_tok is None or not callable(
                        getattr(vi_tok, "tokenize", None)
                    ):
                        raise ImportError("pyvi.ViTokenizer.tokenize missing")
                    pyvi_mod = importlib.import_module("pyvi")
                    self._vi_tokenizer = vi_tok
                    pyvi_ver = str(
                        getattr(pyvi_mod, "__version__", None)
                        or getattr(vi_tok, "__version__", None)
                        or "unknown"
                    )
                    pyvi_backend_real = _is_real_installed_module(
                        pyvi_mod
                    ) and _is_real_installed_module(vi_tok)
                except (ImportError, OSError):
                    raise TokenizerUnavailableError(
                        "missing_pyvi_backend",
                        "Required 'pyvi' backend is not installed for word-segmented exact tokenizer.",
                    ) from None

        tf_backend_real = False
        if auto_tokenizer_loader is not None:
            loader_fn = auto_tokenizer_loader
            transformers_ver = _get_installed_pkg_version("transformers") or "injected"
            tf_backend_real = False
        else:
            try:
                tf_mod = importlib.import_module("transformers")
                auto_tok_cls = getattr(tf_mod, "AutoTokenizer", None)
                if auto_tok_cls is None or not callable(
                    getattr(auto_tok_cls, "from_pretrained", None)
                ):
                    raise ImportError("transformers.AutoTokenizer missing")
                loader_fn = auto_tok_cls.from_pretrained
                transformers_ver = str(getattr(tf_mod, "__version__", "unknown"))
                tf_backend_real = _is_real_installed_module(tf_mod)
            except (ImportError, OSError):
                raise TokenizerUnavailableError(
                    "missing_tokenizer_backend",
                    "Required 'transformers' backend is not installed for exact tokenizer.",
                ) from None

        try:
            self._tokenizer = loader_fn(
                str(self._local_dir),
                local_files_only=True,
                trust_remote_code=False,
            )
        except (OSError, ValueError, RuntimeError):
            raise TokenizerUnavailableError(
                "missing_local_tokenizer",
                "Failed to load offline HuggingFace tokenizer from configured local directory.",
            ) from None

        tokenizers_ver = _get_installed_pkg_version("tokenizers")
        self._core_digest = compute_core_tokenizer_resource_digest(self._local_dir)
        ver_warnings: list[str] = []
        if _is_mock_tokenizer_dir(self._local_dir, self._tokenizer):
            ver_warnings.append("mock_tokenizer_detected")
        if not tf_backend_real or not pyvi_backend_real:
            ver_warnings.append("unverified_tokenizer_backend")
        if spec.expected_core_resource_sha256 is None:
            ver_warnings.append("missing_verified_tokenizer_digest")
        elif self._core_digest != spec.expected_core_resource_sha256:
            ver_warnings.append("tokenizer_core_digest_mismatch")

        self._verification_warnings = tuple(ver_warnings)
        self._is_real = len(self._verification_warnings) == 0
        self._fingerprint = compute_local_tokenizer_fingerprint(
            self._local_dir,
            spec=spec,
            transformers_version=transformers_ver,
            tokenizers_version=tokenizers_ver,
            pyvi_version=pyvi_ver,
        )

    @property
    def model_name(self) -> str:
        return self._spec.name

    @property
    def checkpoint_id(self) -> str | None:
        return self._spec.checkpoint_id

    @property
    def is_exact(self) -> bool:
        return True

    @property
    def word_segmentation(self) -> Literal["none", "pyvi"]:
        return self._spec.word_segmentation

    @property
    def special_tokens(self) -> int:
        return self._spec.special_tokens

    @property
    def is_verified_real_tokenizer(self) -> bool:
        return self._is_real

    @property
    def verification_warnings(self) -> tuple[str, ...]:
        return self._verification_warnings

    def core_resource_digest(self) -> str | None:
        return self._core_digest

    def resolved_local_dir(self) -> Path | None:
        return self._local_dir

    def resource_fingerprint(self) -> str | None:
        return self._fingerprint

    def _prepare_text(self, text: str) -> str:
        if not isinstance(text, str):
            raise TokenAnalysisContractError(
                "invalid_tokenizer_output",
                "Input text to HuggingFaceExactTokenCounter must be a string.",
            )
        if self._spec.word_segmentation == "pyvi":
            assert self._vi_tokenizer is not None
            segmented = self._vi_tokenizer.tokenize(text)
            if not isinstance(segmented, str):
                raise TokenAnalysisContractError(
                    "invalid_tokenizer_output",
                    "PyVi tokenizer must return a string.",
                )
            return segmented
        return text

    def count_tokens(self, text: str) -> TokenCountMeasurement:
        prepared = self._prepare_text(text)
        raw_content = self._tokenizer.encode(
            prepared,
            add_special_tokens=False,
            truncation=False,
            padding=False,
        )
        raw_total = self._tokenizer.encode(
            prepared,
            add_special_tokens=True,
            truncation=False,
            padding=False,
        )
        content_ids = _validate_1d_token_ids(
            raw_content, label="tokenizer.encode(add_special_tokens=False)"
        )
        total_ids = _validate_1d_token_ids(
            raw_total, label="tokenizer.encode(add_special_tokens=True)"
        )
        content_len = len(content_ids)
        total_len = len(total_ids)
        if total_len - content_len != self._spec.special_tokens:
            raise TokenAnalysisContractError(
                "special_tokens_mismatch",
                f"Observed special token count ({total_len - content_len}) does not match "
                f"configured special_tokens ({self._spec.special_tokens}) for {self._spec.name!r}.",
            )
        return TokenCountMeasurement(
            content_tokens=content_len,
            total_tokens=total_len,
        )


def _build_tfidf_word_analyzer() -> Callable[[str], list[str]]:
    sklearn_text = importlib.import_module("sklearn.feature_extraction.text")
    vectorizer = sklearn_text.TfidfVectorizer(
        analyzer="word",
        lowercase=True,
        strip_accents=None,
        stop_words=None,
        token_pattern=TFIDF_TOKEN_PATTERN,
        ngram_range=(1, 2),
    )
    return vectorizer.build_analyzer()


def count_tfidf_ngrams_for_text(
    text: str,
    *,
    analyzer: Callable[[str], Sequence[str]] | None = None,
) -> TfidfDocMeasurement:
    """Đếm unigram `U`, bigram `G`, tổng `F = U + G`, và số khác nhau `D` trước khi học từ vựng."""
    if not isinstance(text, str):
        raise TokenAnalysisContractError(
            "invalid_tokenizer_output",
            "Input text to TF-IDF n-gram counter must be a string.",
        )
    analyze_fn = analyzer if analyzer is not None else _build_tfidf_word_analyzer()
    normalized = unicodedata.normalize("NFC", text)
    terms = list(analyze_fn(normalized))
    u_count = 0
    g_count = 0
    for term in terms:
        if " " in term:
            g_count += 1
        else:
            u_count += 1
    return TfidfDocMeasurement(
        unigram_count=u_count,
        bigram_count=g_count,
        total_ngram_count=u_count + g_count,
        distinct_ngram_count=len(set(terms)),
    )


def _analyze_tfidf_branch(
    slices: Mapping[tuple[str, str], TranscriptSlice],
    config: TfidfTokenAnalysisConfig,
) -> tuple[TfidfNgramSummary, pd.DataFrame, dict[str, str]]:
    pref_slice = slices[("cluster_rep", "preferred")]
    if not config.enabled:
        return (
            TfidfNgramSummary(
                status="skipped",
                skip_reason="disabled_in_config",
                profile=config.profile,
                n_input=pref_slice.n_input,
                n_usable=pref_slice.n_usable,
                n_measured=0,
                n_zero_feature_docs=0,
                zero_feature_ratio=None,
            ),
            pd.DataFrame(columns=list(TFIDF_NGRAMS_COLUMNS)),
            {},
        )
    if not any(len(slices[k].samples) > 0 for k in SLICE_ORDER):
        return (
            TfidfNgramSummary(
                status="skipped",
                skip_reason="no_usable_transcripts",
                profile=config.profile,
                n_input=pref_slice.n_input,
                n_usable=pref_slice.n_usable,
                n_measured=0,
                n_zero_feature_docs=0,
                zero_feature_ratio=None,
            ),
            pd.DataFrame(columns=list(TFIDF_NGRAMS_COLUMNS)),
            {},
        )

    analyzer = _build_tfidf_word_analyzer()
    doc_cache: dict[tuple[str, str], TfidfDocMeasurement] = {}
    rows: list[dict[str, Any]] = []
    pref_summary_data: dict[str, Any] = {}

    metric_extractors: tuple[
        tuple[
            Literal[
                "unigram_count",
                "bigram_count",
                "total_ngram_count",
                "distinct_ngram_count",
            ],
            Callable[[TfidfDocMeasurement], int],
        ],
        ...,
    ] = (
        ("unigram_count", lambda m: m.unigram_count),
        ("bigram_count", lambda m: m.bigram_count),
        ("total_ngram_count", lambda m: m.total_ngram_count),
        ("distinct_ngram_count", lambda m: m.distinct_ngram_count),
    )

    for scope, variant in SLICE_ORDER:
        slice_obj = slices[(scope, variant)]
        slice_measurements: list[TfidfDocMeasurement] = []
        for sample in slice_obj.samples:
            cache_key = (sample.record_id, sample.variant)
            if cache_key not in doc_cache:
                doc_cache[cache_key] = count_tfidf_ngrams_for_text(
                    sample.text, analyzer=analyzer
                )
            slice_measurements.append(doc_cache[cache_key])

        n_measured = len(slice_measurements)
        n_zero = sum(1 for item in slice_measurements if item.total_ngram_count == 0)
        zero_ratio = float(n_zero) / float(n_measured) if n_measured > 0 else None

        for metric_name, extractor in metric_extractors:
            vals = [extractor(item) for item in slice_measurements]
            dist = compute_distribution_summary(vals)
            total_cnt = int(sum(vals))
            rows.append(
                {
                    "scope": scope,
                    "variant": variant,
                    "profile": config.profile,
                    "metric": metric_name,
                    "n_input": slice_obj.n_input,
                    "n_usable": slice_obj.n_usable,
                    "n_measured": n_measured,
                    "n_excluded": slice_obj.n_excluded,
                    "total_count": total_cnt,
                    "n_zero_feature_docs": n_zero,
                    "zero_feature_ratio": zero_ratio,
                    "mean": dist.mean if dist is not None else None,
                    "std": dist.std if dist is not None else None,
                    "min": dist.min if dist is not None else None,
                    "p10": dist.p10 if dist is not None else None,
                    "p25": dist.p25 if dist is not None else None,
                    "p50": dist.p50 if dist is not None else None,
                    "p75": dist.p75 if dist is not None else None,
                    "p90": dist.p90 if dist is not None else None,
                    "p95": dist.p95 if dist is not None else None,
                    "p99": dist.p99 if dist is not None else None,
                    "max": dist.max if dist is not None else None,
                    "iqr": dist.iqr if dist is not None else None,
                }
            )
            if scope == "cluster_rep" and variant == "preferred":
                pref_summary_data[metric_name] = (dist, total_cnt)
                pref_summary_data["n_measured"] = n_measured
                pref_summary_data["n_zero"] = n_zero
                pref_summary_data["zero_ratio"] = zero_ratio

    u_dist, u_total = pref_summary_data["unigram_count"]
    g_dist, g_total = pref_summary_data["bigram_count"]
    f_dist, f_total = pref_summary_data["total_ngram_count"]
    d_dist, _ = pref_summary_data["distinct_ngram_count"]

    summary = TfidfNgramSummary(
        status="completed",
        skip_reason=None,
        profile=config.profile,
        n_input=pref_slice.n_input,
        n_usable=pref_slice.n_usable,
        n_measured=int(pref_summary_data["n_measured"]),
        n_zero_feature_docs=int(pref_summary_data["n_zero"]),
        zero_feature_ratio=pref_summary_data["zero_ratio"],
        unigram_count_stats=u_dist,
        bigram_count_stats=g_dist,
        total_ngram_count_stats=f_dist,
        distinct_ngram_count_stats=d_dist,
        total_unigrams=u_total,
        total_bigrams=g_total,
        total_ngrams=f_total,
    )
    df = pd.DataFrame(rows, columns=list(TFIDF_NGRAMS_COLUMNS))
    fps = {"tfidf": compute_tfidf_resource_fingerprint(config)}
    return summary, df, fps


def build_qwen_prompt_messages(
    transcript_text: str,
    profile_name: Literal["zero_shot_proxy_v1", "few_shot_proxy_v1"],
) -> list[dict[str, str]]:
    """Tạo danh sách `messages` mô phỏng cố định cho Qwen3-8B (không nội suy Jinja)."""
    if not isinstance(transcript_text, str):
        raise TokenAnalysisContractError(
            "invalid_tokenizer_output",
            "Transcript text for Qwen prompt builder must be a string.",
        )
    messages: list[dict[str, str]] = [
        {"role": "system", "content": QWEN3_SYSTEM_PROMPT_V1}
    ]
    if profile_name == QWEN3_FEW_SHOT_PROFILE:
        for ex_user, ex_assistant in QWEN3_FEW_SHOT_EXAMPLES_V1:
            messages.append(
                {"role": "user", "content": f"{QWEN3_USER_PREFIX_V1}{ex_user}"}
            )
            messages.append({"role": "assistant", "content": ex_assistant})
    elif profile_name != QWEN3_ZERO_SHOT_PROFILE:
        raise TokenAnalysisContractError(
            "invalid_qwen_budget_parameters",
            f"Unsupported Qwen prompt profile: {profile_name!r}",
        )
    messages.append(
        {"role": "user", "content": f"{QWEN3_USER_PREFIX_V1}{transcript_text}"}
    )
    return messages


def _load_qwen_offline_tokenizer(
    qcfg: Qwen3TokenAnalysisConfig,
    *,
    repo_root: Path | str | None = None,
    qwen_tokenizer_loader: Callable[..., Any] | None = None,
) -> tuple[Any, Path | None, str, str | None]:
    if qwen_tokenizer_loader is not None:
        local_dir = (
            resolve_safe_local_tokenizer_dir(qcfg.local_path, repo_root=repo_root)
            if qcfg.local_path is not None
            else None
        )
        tok = qwen_tokenizer_loader(
            str(local_dir) if local_dir is not None else qcfg.checkpoint_id,
            local_files_only=True,
            trust_remote_code=False,
        )
        return (
            tok,
            local_dir,
            _get_installed_pkg_version("transformers") or "injected",
            _get_installed_pkg_version("tokenizers"),
        )

    local_dir = resolve_safe_local_tokenizer_dir(qcfg.local_path, repo_root=repo_root)
    try:
        tf_mod = importlib.import_module("transformers")
        auto_tok_cls = getattr(tf_mod, "AutoTokenizer", None)
        if auto_tok_cls is None or not callable(
            getattr(auto_tok_cls, "from_pretrained", None)
        ):
            raise ImportError("transformers.AutoTokenizer missing")
        transformers_ver = str(getattr(tf_mod, "__version__", "unknown"))
    except (ImportError, OSError):
        raise TokenizerUnavailableError(
            "missing_tokenizer_backend",
            "Required 'transformers' backend is not installed for Qwen3-8B tokenizer.",
        ) from None

    try:
        tok = auto_tok_cls.from_pretrained(
            str(local_dir),
            local_files_only=True,
            trust_remote_code=False,
        )
    except (OSError, ValueError, RuntimeError):
        raise TokenizerUnavailableError(
            "missing_local_tokenizer",
            "Failed to load offline Qwen3-8B tokenizer from configured local directory.",
        ) from None

    return (
        tok,
        local_dir,
        transformers_ver,
        _get_installed_pkg_version("tokenizers"),
    )


def _apply_qwen_chat_template_count(
    tokenizer: Any,
    messages: list[dict[str, str]],
) -> int:
    apply_fn = getattr(tokenizer, "apply_chat_template", None)
    if not callable(apply_fn):
        raise TokenizerUnavailableError(
            "missing_chat_template",
            "Qwen3-8B tokenizer does not provide apply_chat_template.",
        )
    if getattr(tokenizer, "chat_template", None) in (None, ""):
        raise TokenizerUnavailableError(
            "missing_chat_template",
            "Qwen3-8B tokenizer lacks a configured chat_template.",
        )
    try:
        raw_ids = apply_fn(
            messages,
            tokenize=True,
            add_generation_prompt=True,
            enable_thinking=False,
            truncation=False,
            padding=False,
            return_dict=False,
        )
    except TypeError as exc:
        msg = str(exc).casefold()
        if "unexpected keyword argument" in msg or "enable_thinking" in msg:
            raise TokenizerUnavailableError(
                "unsupported_chat_template_kwargs",
                "Tokenizer apply_chat_template does not support required Qwen3 arguments.",
            ) from None
        raise TokenAnalysisContractError(
            "chat_template_contract_error",
            "Unexpected TypeError inside Qwen3 chat template execution.",
        ) from None
    except ValueError as exc:
        msg = str(exc).casefold()
        if "chat_template" in msg or "template" in msg:
            raise TokenizerUnavailableError(
                "missing_chat_template",
                "Qwen3-8B tokenizer failed due to missing or unsupported chat template.",
            ) from None
        raise TokenAnalysisContractError(
            "chat_template_contract_error",
            "Qwen3-8B chat template raised ValueError on valid synthetic messages.",
        ) from None

    ids = _validate_1d_token_ids(
        raw_ids, label="tokenizer.apply_chat_template(tokenize=True)"
    )
    return len(ids)


def _analyze_qwen_branch(
    slices: Mapping[tuple[str, str], TranscriptSlice],
    qcfg: Qwen3TokenAnalysisConfig,
    *,
    missing_policy: Literal["warn_and_skip_exact", "fail"],
    repo_root: Path | str | None = None,
    qwen_tokenizer_loader: Callable[..., Any] | None = None,
) -> tuple[Qwen3PromptBudgetSummary, pd.DataFrame, dict[str, str], bool]:
    pref_slice = slices[("cluster_rep", "preferred")]
    if not qcfg.enabled:
        return (
            Qwen3PromptBudgetSummary(
                checkpoint_id=qcfg.checkpoint_id,
                tokenizer_revision=qcfg.tokenizer_revision,
                status="skipped",
                skip_reason="disabled_in_config",
                is_exact=True,
                native_context=qcfg.native_context,
                runtime_context=qcfg.runtime_context,
                reserved_output_tokens=qcfg.reserved_output_tokens,
                raw_status="skipped",
                raw_skip_reason="disabled_in_config",
                n_input=pref_slice.n_input,
                n_usable=pref_slice.n_usable,
                n_raw_measured=0,
                n_zero_raw=0,
                n_valid_raw=0,
            ),
            pd.DataFrame(columns=list(QWEN_PROMPT_BUDGET_COLUMNS)),
            {},
            False,
        )

    try:
        tokenizer, local_dir, tf_ver, tok_ver = _load_qwen_offline_tokenizer(
            qcfg, repo_root=repo_root, qwen_tokenizer_loader=qwen_tokenizer_loader
        )
    except TokenizerUnavailableError as exc:
        if missing_policy == "fail":
            raise
        return (
            Qwen3PromptBudgetSummary(
                checkpoint_id=qcfg.checkpoint_id,
                tokenizer_revision=qcfg.tokenizer_revision,
                status="skipped",
                skip_reason=exc.error_code,
                is_exact=True,
                native_context=qcfg.native_context,
                runtime_context=qcfg.runtime_context,
                reserved_output_tokens=qcfg.reserved_output_tokens,
                raw_status="skipped",
                raw_skip_reason=exc.error_code,
                n_input=pref_slice.n_input,
                n_usable=pref_slice.n_usable,
                n_raw_measured=0,
                n_zero_raw=0,
                n_valid_raw=0,
            ),
            pd.DataFrame(columns=list(QWEN_PROMPT_BUDGET_COLUMNS)),
            {},
            False,
        )

    # Đếm R đúng 1 lần cho mỗi (record_id, variant) bằng add_special_tokens=False.
    raw_cache: dict[tuple[str, str], int] = {}
    prompt_cache: dict[tuple[str, str, str], int] = {}
    prompt_skip_reason: str | None = None

    all_unique_samples: dict[tuple[str, str], TranscriptSample] = {}
    for scope, variant in SLICE_ORDER:
        for sample in slices[(scope, variant)].samples:
            all_unique_samples.setdefault((sample.record_id, sample.variant), sample)

    if not all_unique_samples:
        return (
            Qwen3PromptBudgetSummary(
                checkpoint_id=qcfg.checkpoint_id,
                tokenizer_revision=qcfg.tokenizer_revision,
                status="skipped",
                skip_reason="no_usable_transcripts",
                is_exact=True,
                native_context=qcfg.native_context,
                runtime_context=qcfg.runtime_context,
                reserved_output_tokens=qcfg.reserved_output_tokens,
                raw_status="skipped",
                raw_skip_reason="no_usable_transcripts",
                n_input=pref_slice.n_input,
                n_usable=pref_slice.n_usable,
                n_raw_measured=0,
                n_zero_raw=0,
                n_valid_raw=0,
            ),
            pd.DataFrame(columns=list(QWEN_PROMPT_BUDGET_COLUMNS)),
            {},
            False,
        )

    for key, sample in all_unique_samples.items():
        raw_ids = _validate_1d_token_ids(
            tokenizer.encode(
                sample.text,
                add_special_tokens=False,
                truncation=False,
                padding=False,
            ),
            label="qwen_tokenizer.encode(add_special_tokens=False)",
        )
        raw_cache[key] = len(raw_ids)

    # Kiểm thử & đếm từng profile (nếu thiếu chat_template -> giữ raw khi warn_and_skip_exact).
    for profile_name in qcfg.prompt_profiles:
        if prompt_skip_reason is not None:
            break
        for key, sample in all_unique_samples.items():
            try:
                messages = build_qwen_prompt_messages(sample.text, profile_name)
                p_len = _apply_qwen_chat_template_count(tokenizer, messages)
            except TokenizerUnavailableError as exc:
                if missing_policy == "fail":
                    raise
                prompt_skip_reason = exc.error_code
                break
            prompt_cache[(profile_name, key[0], key[1])] = p_len

    # Dựng bảng CSV và summary cho raw R trước.
    rows: list[dict[str, Any]] = []
    pref_raw_stats: DistributionSummary | None = None
    pref_raw_total = 0
    pref_raw_measured = 0
    pref_raw_zero = 0
    pref_raw_valid = 0

    for scope, variant in SLICE_ORDER:
        slice_obj = slices[(scope, variant)]
        raw_vals = [raw_cache[(s.record_id, s.variant)] for s in slice_obj.samples]
        n_measured = len(raw_vals)
        n_zero_raw = sum(1 for r in raw_vals if r == 0)
        n_valid = n_measured - n_zero_raw
        dist_r = compute_distribution_summary(raw_vals)
        rows.append(
            {
                "scope": scope,
                "variant": variant,
                "profile_name": "raw",
                "is_proxy": False,
                "limit_kind": None,
                "context_limit": None,
                "reserved_output_tokens": None,
                "n_input": slice_obj.n_input,
                "n_usable": slice_obj.n_usable,
                "n_measured": n_measured,
                "n_zero_raw": n_zero_raw,
                "n_valid": n_valid,
                "n_overflow": None,
                "overflow_rate": None,
                "token_mean": dist_r.mean if dist_r else None,
                "token_std": dist_r.std if dist_r else None,
                "token_min": dist_r.min if dist_r else None,
                "token_p10": dist_r.p10 if dist_r else None,
                "token_p25": dist_r.p25 if dist_r else None,
                "token_p50": dist_r.p50 if dist_r else None,
                "token_p75": dist_r.p75 if dist_r else None,
                "token_p90": dist_r.p90 if dist_r else None,
                "token_p95": dist_r.p95 if dist_r else None,
                "token_p99": dist_r.p99 if dist_r else None,
                "token_max": dist_r.max if dist_r else None,
                "token_iqr": dist_r.iqr if dist_r else None,
                "overhead_mean": None,
                "overhead_p50": None,
                "overhead_max": None,
                "remaining_mean": None,
                "remaining_min": None,
                "remaining_p10": None,
                "remaining_p50": None,
                "remaining_max": None,
                "shortfall_max": None,
                "headroom_min": None,
            }
        )
        if scope == "cluster_rep" and variant == "preferred":
            pref_raw_stats = dist_r
            pref_raw_total = int(sum(raw_vals))
            pref_raw_measured = n_measured
            pref_raw_zero = n_zero_raw
            pref_raw_valid = n_valid

    limit_specs: list[tuple[Literal["native_context", "runtime_context"], int]] = [
        ("native_context", qcfg.native_context)
    ]
    if qcfg.runtime_context is not None:
        limit_specs.append(("runtime_context", qcfg.runtime_context))

    pref_profile_summaries: list[QwenPromptProfileSummary] = []
    reserved = qcfg.reserved_output_tokens

    if prompt_skip_reason is not None:
        for profile_name in qcfg.prompt_profiles:
            for limit_kind, context_limit in limit_specs:
                pref_profile_summaries.append(
                    QwenPromptProfileSummary(
                        profile_name=profile_name,
                        status="skipped",
                        skip_reason=prompt_skip_reason,
                        limit_kind=limit_kind,
                        context_limit=context_limit,
                        reserved_output_tokens=reserved,
                        n_input=pref_slice.n_input,
                        n_usable=pref_slice.n_usable,
                        n_measured=0,
                        n_zero_raw=0,
                        n_valid=0,
                        n_overflow=0,
                    )
                )
    else:
        for profile_name in qcfg.prompt_profiles:
            for limit_kind, context_limit in limit_specs:
                for scope, variant in SLICE_ORDER:
                    slice_obj = slices[(scope, variant)]
                    n_measured = len(slice_obj.samples)
                    valid_p: list[int] = []
                    valid_overheads: list[int] = []
                    valid_required: list[int] = []
                    valid_remaining: list[int] = []
                    valid_headroom: list[int] = []
                    valid_shortfall: list[int] = []
                    n_zero_raw = 0
                    n_overflow = 0

                    for sample in slice_obj.samples:
                        r_val = raw_cache[(sample.record_id, sample.variant)]
                        if r_val == 0:
                            n_zero_raw += 1
                            continue
                        p_val = prompt_cache[
                            (profile_name, sample.record_id, sample.variant)
                        ]
                        req_val = p_val + reserved
                        rem_val = context_limit - req_val
                        if req_val > context_limit:
                            n_overflow += 1
                        valid_p.append(p_val)
                        valid_overheads.append(p_val - r_val)
                        valid_required.append(req_val)
                        valid_remaining.append(rem_val)
                        valid_headroom.append(max(0, rem_val))
                        valid_shortfall.append(max(0, -rem_val))

                    n_valid = len(valid_p)
                    ov_rate = (
                        float(n_overflow) / float(n_valid) if n_valid > 0 else None
                    )
                    p_dist = compute_distribution_summary(valid_p)
                    ov_dist = compute_signed_distribution_summary(valid_overheads)
                    req_dist = compute_distribution_summary(valid_required)
                    rem_dist = compute_signed_distribution_summary(valid_remaining)
                    hr_dist = compute_distribution_summary(valid_headroom)
                    sf_dist = compute_distribution_summary(valid_shortfall)

                    rows.append(
                        {
                            "scope": scope,
                            "variant": variant,
                            "profile_name": profile_name,
                            "is_proxy": True,
                            "limit_kind": limit_kind,
                            "context_limit": context_limit,
                            "reserved_output_tokens": reserved,
                            "n_input": slice_obj.n_input,
                            "n_usable": slice_obj.n_usable,
                            "n_measured": n_measured,
                            "n_zero_raw": n_zero_raw,
                            "n_valid": n_valid,
                            "n_overflow": n_overflow,
                            "overflow_rate": ov_rate,
                            "token_mean": p_dist.mean if p_dist else None,
                            "token_std": p_dist.std if p_dist else None,
                            "token_min": p_dist.min if p_dist else None,
                            "token_p10": p_dist.p10 if p_dist else None,
                            "token_p25": p_dist.p25 if p_dist else None,
                            "token_p50": p_dist.p50 if p_dist else None,
                            "token_p75": p_dist.p75 if p_dist else None,
                            "token_p90": p_dist.p90 if p_dist else None,
                            "token_p95": p_dist.p95 if p_dist else None,
                            "token_p99": p_dist.p99 if p_dist else None,
                            "token_max": p_dist.max if p_dist else None,
                            "token_iqr": p_dist.iqr if p_dist else None,
                            "overhead_mean": ov_dist.mean if ov_dist else None,
                            "overhead_p50": ov_dist.p50 if ov_dist else None,
                            "overhead_max": ov_dist.max if ov_dist else None,
                            "remaining_mean": rem_dist.mean if rem_dist else None,
                            "remaining_min": rem_dist.min if rem_dist else None,
                            "remaining_p10": rem_dist.p10 if rem_dist else None,
                            "remaining_p50": rem_dist.p50 if rem_dist else None,
                            "remaining_max": rem_dist.max if rem_dist else None,
                            "shortfall_max": sf_dist.max if sf_dist else None,
                            "headroom_min": hr_dist.min if hr_dist else None,
                        }
                    )
                    if scope == "cluster_rep" and variant == "preferred":
                        pref_profile_summaries.append(
                            QwenPromptProfileSummary(
                                profile_name=profile_name,
                                status="completed",
                                skip_reason=None,
                                limit_kind=limit_kind,
                                context_limit=context_limit,
                                reserved_output_tokens=reserved,
                                n_input=slice_obj.n_input,
                                n_usable=slice_obj.n_usable,
                                n_measured=n_measured,
                                n_zero_raw=n_zero_raw,
                                n_valid=n_valid,
                                n_overflow=n_overflow,
                                overflow_rate=ov_rate,
                                prompt_token_stats=p_dist,
                                prompt_overhead_stats=ov_dist,
                                required_token_stats=req_dist,
                                remaining_budget_stats=rem_dist,
                                headroom_tokens_stats=hr_dist,
                                shortfall_tokens_stats=sf_dist,
                            )
                        )

    qwen_status: Literal["completed", "partial_raw_only"] = (
        "partial_raw_only" if prompt_skip_reason is not None else "completed"
    )
    summary = Qwen3PromptBudgetSummary(
        checkpoint_id=qcfg.checkpoint_id,
        tokenizer_revision=qcfg.tokenizer_revision,
        status=qwen_status,
        skip_reason=prompt_skip_reason,
        is_exact=True,
        native_context=qcfg.native_context,
        runtime_context=qcfg.runtime_context,
        reserved_output_tokens=reserved,
        raw_status="completed",
        raw_skip_reason=None,
        n_input=pref_slice.n_input,
        n_usable=pref_slice.n_usable,
        n_raw_measured=pref_raw_measured,
        n_zero_raw=pref_raw_zero,
        n_valid_raw=pref_raw_valid,
        total_raw_tokens=pref_raw_total,
        raw_token_stats=pref_raw_stats,
        profiles=pref_profile_summaries,
    )
    fp = compute_qwen_resource_fingerprint(
        qcfg,
        local_dir=local_dir,
        chat_template=getattr(tokenizer, "chat_template", None),
        transformers_version=tf_ver,
        tokenizers_version=tok_ver,
    )
    df = pd.DataFrame(rows, columns=list(QWEN_PROMPT_BUDGET_COLUMNS))
    has_valid = pref_raw_measured > 0 or any(
        len(slices[k].samples) > 0 for k in SLICE_ORDER
    )
    return summary, df, {"qwen3_8b": fp}, has_valid


def evaluate_gate3_readiness(
    *,
    specs: Sequence[TokenizerSpecConfig],
    model_summaries: Sequence[TokenizerModelSummary],
    real_tokenizer_flags: Mapping[str, bool],
    resource_fingerprints: Mapping[str, str],
    valid_pref_keys_by_model: Mapping[str, frozenset[tuple[str, str]]],
    is_trial_input: bool,
    using_injected_counters: bool,
    core_resource_digests: Mapping[str, str] | None = None,
    resolved_local_dirs: Mapping[str, Path] | None = None,
    corpus_provenance_verified: bool = False,
) -> tuple[bool, bool | None, bool, tuple[str, ...]]:
    """Đánh giá độc lập tín hiệu `priority_models_exact_ready` và `gate3_ready_for_decision`.

    Lưu ý: `gate3_ready_for_decision` chỉ là tín hiệu sẵn sàng kỹ thuật để con người xem xét,
    tuyệt đối không tự phê duyệt Gate 3.
    """
    summary_by_name = {item.model_name: item for item in model_summaries}
    spec_by_name = {spec.name: spec for spec in specs}
    warnings: list[str] = []

    required_priority_names: set[str] = set(PRIORITY_ENCODER_CONTRACTS)
    for spec in specs:
        if spec.is_priority_model:
            required_priority_names.add(spec.name)
    if not required_priority_names:
        return False, None, False, ()

    core_digests_map = core_resource_digests or {}
    local_dirs_map = resolved_local_dirs or {}

    shared_dir_conflict = False
    seen_norm_dirs: set[str] = set()
    for name in sorted(required_priority_names):
        dir_path = local_dirs_map.get(name)
        if dir_path is not None:
            norm_dir = os.path.normcase(str(dir_path.resolve(strict=False)))
            if norm_dir in seen_norm_dirs:
                shared_dir_conflict = True
            seen_norm_dirs.add(norm_dir)
    if shared_dir_conflict:
        warnings.append("priority_encoder_shared_local_dir")

    duplicate_core_digest = False
    seen_core_digests: set[str] = set()
    for name in sorted(required_priority_names):
        digest_val = core_digests_map.get(name) or resource_fingerprints.get(
            f"{name}.core_resource_sha256"
        )
        if digest_val is not None:
            if digest_val in seen_core_digests:
                duplicate_core_digest = True
            seen_core_digests.add(digest_val)
    if duplicate_core_digest:
        warnings.append("priority_encoder_duplicate_core_resource")

    def _is_priority_spec_ready(name: str) -> bool:
        spec = spec_by_name.get(name)
        summary = summary_by_name.get(name)
        if spec is None or summary is None:
            return False
        if (
            not spec.enabled
            or spec.mode != "exact"
            or spec.local_path is None
            or spec.expected_core_resource_sha256 is None
        ):
            return False
        if not check_priority_model_summary_eligible(summary):
            return False
        if (
            summary.checkpoint_id != spec.checkpoint_id
            or summary.word_segmentation != spec.word_segmentation
            or summary.checkpoint_max_length != spec.checkpoint_max_length
            or summary.special_tokens != spec.special_tokens
            or summary.deployment_eval_cap != spec.deployment_eval_cap
        ):
            return False
        if not real_tokenizer_flags.get(name, False):
            return False
        if name not in resource_fingerprints:
            return False
        obs_core = core_digests_map.get(name) or resource_fingerprints.get(
            f"{name}.core_resource_sha256"
        )
        if obs_core is None or obs_core != spec.expected_core_resource_sha256:
            return False
        return bool(valid_pref_keys_by_model.get(name))

    priority_ready = (
        bool(required_priority_names)
        and not shared_dir_conflict
        and not duplicate_core_digest
        and all(
            _is_priority_spec_ready(name) for name in sorted(required_priority_names)
        )
    )

    completed_exact_priority_keys = [
        valid_pref_keys_by_model[name]
        for name in sorted(required_priority_names)
        if name in valid_pref_keys_by_model
        and name in summary_by_name
        and summary_by_name[name].status == "completed"
        and summary_by_name[name].is_exact
    ]
    comparison_aligned: bool | None = None
    if len(completed_exact_priority_keys) >= 2:
        first_keys = completed_exact_priority_keys[0]
        comparison_aligned = all(
            keys == first_keys for keys in completed_exact_priority_keys[1:]
        )
        if not comparison_aligned:
            warnings.append("priority_encoder_valid_sample_mismatch")

    if not corpus_provenance_verified:
        warnings.append("unverified_corpus_provenance")

    gate3_ready = bool(
        priority_ready
        and comparison_aligned is True
        and not is_trial_input
        and not using_injected_counters
        and corpus_provenance_verified
    )
    return priority_ready, comparison_aligned, gate3_ready, tuple(warnings)


def _build_skipped_encoder_summary(
    spec: TokenizerSpecConfig,
    *,
    skip_reason: str,
    thresholds: Sequence[int],
) -> TokenizerModelSummary:
    return TokenizerModelSummary(
        model_name=spec.name,
        checkpoint_id=spec.checkpoint_id,
        status="skipped",
        skip_reason=skip_reason,
        is_exact=(spec.mode == "exact"),
        word_segmentation=spec.word_segmentation,
        checkpoint_max_length=spec.checkpoint_max_length,
        special_tokens=spec.special_tokens,
        deployment_eval_cap=spec.deployment_eval_cap,
        overflow_rates_by_threshold={t: None for t in thresholds},
        chunk_count_stats=None,
        total_content_tokens=0,
    )


def _resolve_counters_for_specs(
    specs: Sequence[TokenizerSpecConfig],
    *,
    counters: Sequence[BaseTokenCounter] | None,
    missing_policy: Literal["warn_and_skip_exact", "fail"],
    allow_network_download: bool,
    repo_root: Path | str | None,
) -> tuple[dict[str, BaseTokenCounter], dict[str, str]]:
    """Ánh xạ mỗi `TokenizerSpecConfig` đang bật vào counter hoặc lý do `skipped`."""
    resolved: dict[str, BaseTokenCounter] = {}
    skipped_reasons: dict[str, str] = {}

    if counters is not None:
        injected_by_name: dict[str, BaseTokenCounter] = {}
        for counter in counters:
            if not isinstance(counter, BaseTokenCounter):
                raise TokenAnalysisContractError(
                    "counter_spec_mismatch",
                    "Every injected counter must implement BaseTokenCounter.",
                )
            if counter.model_name in injected_by_name:
                raise TokenAnalysisContractError(
                    "duplicate_counter_model_name",
                    f"Duplicate counter model_name provided: {counter.model_name!r}",
                )
            injected_by_name[counter.model_name] = counter

        spec_by_name = {spec.name: spec for spec in specs}
        for name in injected_by_name:
            if name not in spec_by_name:
                raise TokenAnalysisContractError(
                    "counter_spec_mismatch",
                    f"Injected counter {name!r} does not match any configured model spec.",
                )

        for spec in specs:
            if not spec.enabled:
                skipped_reasons[spec.name] = "disabled_in_config"
                continue
            counter = injected_by_name.get(spec.name)
            if counter is None:
                if missing_policy == "fail" and spec.mode == "exact":
                    raise TokenizerUnavailableError(
                        "missing_local_tokenizer",
                        f"Missing injected counter for enabled exact model {spec.name!r}.",
                    )
                skipped_reasons[spec.name] = "missing_injected_counter"
                continue
            if (
                counter.is_exact != (spec.mode == "exact")
                or counter.word_segmentation != spec.word_segmentation
                or counter.special_tokens != spec.special_tokens
            ):
                raise TokenAnalysisContractError(
                    "counter_spec_mismatch",
                    f"Injected counter attributes conflict with TokenizerSpecConfig for {spec.name!r}.",
                )
            resolved[spec.name] = counter
        return resolved, skipped_reasons

    for spec in specs:
        if not spec.enabled:
            skipped_reasons[spec.name] = "disabled_in_config"
            continue
        if spec.mode == "estimator":
            resolved[spec.name] = LightweightTokenEstimator(spec)
            continue
        try:
            resolved[spec.name] = HuggingFaceExactTokenCounter(
                spec,
                repo_root=repo_root,
                allow_network_download=allow_network_download,
            )
        except TokenizerUnavailableError as exc:
            if missing_policy == "fail":
                raise
            skipped_reasons[spec.name] = exc.error_code

    return resolved, skipped_reasons


def analyze_token_lengths(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
    *,
    counters: Sequence[BaseTokenCounter] | None = None,
    repo_root: Path | str | None = None,
    qwen_tokenizer_loader: Callable[..., Any] | None = None,
) -> TokenAnalysisOutput:
    """Phân tích đầy đủ 4 phương pháp (TF-IDF, PhoBERT, BamiBERT, Qwen3-8B) trên 5 lát cắt."""
    validate_corpus_and_config(corpus, config)
    slices = build_transcript_slices(corpus)
    tcfg = config.token_analysis
    warnings: list[str] = []
    resource_fingerprints: dict[str, str] = {}

    # 1. Nhánh TF-IDF + Linear SVM
    tfidf_summary, tfidf_df, tfidf_fps = _analyze_tfidf_branch(slices, tcfg.tfidf)
    resource_fingerprints.update(tfidf_fps)

    # 2. Nhánh Encoder (PhoBERT, BamiBERT) + Estimator tùy chọn
    resolved_counters, skipped_reasons = _resolve_counters_for_specs(
        tcfg.models,
        counters=counters,
        missing_policy=tcfg.missing_tokenizer_policy,
        allow_network_download=tcfg.allow_network_download,
        repo_root=repo_root,
    )

    all_unique_samples: dict[tuple[str, str], TranscriptSample] = {}
    for scope, variant in SLICE_ORDER:
        for sample in slices[(scope, variant)].samples:
            all_unique_samples.setdefault((sample.record_id, sample.variant), sample)

    model_summaries: list[TokenizerModelSummary] = []
    length_rows: list[dict[str, Any]] = []
    overflow_rows: list[dict[str, Any]] = []
    real_tokenizer_flags: dict[str, bool] = {}
    valid_pref_keys_by_model: dict[str, frozenset[tuple[str, str]]] = {}
    core_resource_digests: dict[str, str] = {}
    resolved_local_dirs: dict[str, Path] = {}

    for spec in tcfg.models:
        if spec.name in skipped_reasons:
            model_summaries.append(
                _build_skipped_encoder_summary(
                    spec,
                    skip_reason=skipped_reasons[spec.name],
                    thresholds=tcfg.comparison_thresholds,
                )
            )
            continue

        if not all_unique_samples:
            model_summaries.append(
                _build_skipped_encoder_summary(
                    spec,
                    skip_reason="no_usable_transcripts",
                    thresholds=tcfg.comparison_thresholds,
                )
            )
            continue

        counter = resolved_counters[spec.name]
        real_tokenizer_flags[spec.name] = counter.is_verified_real_tokenizer
        for w in counter.verification_warnings:
            if w not in warnings:
                warnings.append(w)
        fp = counter.resource_fingerprint()
        if fp is not None:
            resource_fingerprints[spec.name] = fp
        core_dig = counter.core_resource_digest()
        if core_dig is not None:
            core_resource_digests[spec.name] = core_dig
            resource_fingerprints[f"{spec.name}.core_resource_sha256"] = core_dig
        local_dir = counter.resolved_local_dir()
        if local_dir is not None:
            resolved_local_dirs[spec.name] = local_dir

        # Đếm 1 lần cho mỗi (model_name, record_id, variant).
        count_cache: dict[tuple[str, str], TokenCountMeasurement] = {}
        for key, sample in all_unique_samples.items():
            meas = counter.count_tokens(sample.text)
            if not isinstance(meas, TokenCountMeasurement):
                raise TokenAnalysisContractError(
                    "invalid_tokenizer_output",
                    "Counter must return TokenCountMeasurement.",
                )
            if meas.total_tokens - meas.content_tokens != spec.special_tokens:
                raise TokenAnalysisContractError(
                    "special_tokens_mismatch",
                    f"Measured L - C does not match spec.special_tokens for {spec.name!r}.",
                )
            count_cache[key] = meas

        pref_overflow_rates: dict[int, float | None] = {}
        pref_chunk_stats: DistributionSummary | None = None
        pref_total_content = 0

        for scope, variant in SLICE_ORDER:
            slice_obj = slices[(scope, variant)]
            measurements = [
                count_cache[(s.record_id, s.variant)] for s in slice_obj.samples
            ]
            c_vals = [m.content_tokens for m in measurements]
            l_vals = [m.total_tokens for m in measurements]
            n_measured = len(measurements)
            n_zero_content = sum(1 for c in c_vals if c == 0)
            valid_pairs = [
                (sample, meas)
                for sample, meas in zip(slice_obj.samples, measurements, strict=True)
                if meas.content_tokens > 0
            ]
            n_valid = len(valid_pairs)

            if scope == "cluster_rep" and variant == "preferred":
                valid_pref_keys_by_model[spec.name] = frozenset(
                    (sample.record_id, sample.variant) for sample, _ in valid_pairs
                )
                pref_total_content = int(sum(c_vals))

            for metric_name, vals in (
                ("content_tokens", c_vals),
                ("total_tokens", l_vals),
            ):
                dist = compute_distribution_summary(vals)
                length_rows.append(
                    {
                        "model_name": spec.name,
                        "is_exact": counter.is_exact,
                        "word_segmentation": spec.word_segmentation,
                        "scope": scope,
                        "variant": variant,
                        "metric": metric_name,
                        "n_input": slice_obj.n_input,
                        "n_usable": slice_obj.n_usable,
                        "n_measured": n_measured,
                        "n_excluded": slice_obj.n_excluded,
                        "n_zero_content": n_zero_content,
                        "n_valid": n_valid,
                        "total_tokens": int(sum(vals)),
                        "mean": dist.mean if dist else None,
                        "std": dist.std if dist else None,
                        "min": dist.min if dist else None,
                        "p10": dist.p10 if dist else None,
                        "p25": dist.p25 if dist else None,
                        "p50": dist.p50 if dist else None,
                        "p75": dist.p75 if dist else None,
                        "p90": dist.p90 if dist else None,
                        "p95": dist.p95 if dist else None,
                        "p99": dist.p99 if dist else None,
                        "max": dist.max if dist else None,
                        "iqr": dist.iqr if dist else None,
                    }
                )

            # Kịch bản 1: Comparison thresholds (không tính chunks)
            for threshold in tcfg.comparison_thresholds:
                n_overflow = sum(
                    1 for _, meas in valid_pairs if meas.total_tokens > threshold
                )
                ov_rate = float(n_overflow) / float(n_valid) if n_valid > 0 else None
                overflow_rows.append(
                    {
                        "model_name": spec.name,
                        "is_exact": counter.is_exact,
                        "word_segmentation": spec.word_segmentation,
                        "scope": scope,
                        "variant": variant,
                        "scenario_kind": "comparison",
                        "threshold_tokens": threshold,
                        "max_total_length": None,
                        "special_tokens": spec.special_tokens,
                        "overlap_tokens": None,
                        "n_valid": n_valid,
                        "n_zero_content": n_zero_content,
                        "n_overflow": n_overflow,
                        "overflow_rate": ov_rate,
                        "chunk_count_total": None,
                        "chunk_mean": None,
                        "chunk_std": None,
                        "chunk_min": None,
                        "chunk_p10": None,
                        "chunk_p25": None,
                        "chunk_p50": None,
                        "chunk_p75": None,
                        "chunk_p90": None,
                        "chunk_p95": None,
                        "chunk_p99": None,
                        "chunk_max": None,
                        "chunk_iqr": None,
                    }
                )
                if scope == "cluster_rep" and variant == "preferred":
                    pref_overflow_rates[threshold] = ov_rate

            # Kịch bản 2 & 3: Checkpoint max length & Optional deployment_eval_cap
            cap_scenarios: list[tuple[Literal["checkpoint", "deployment_cap"], int]] = [
                ("checkpoint", spec.checkpoint_max_length)
            ]
            if spec.deployment_eval_cap is not None:
                cap_scenarios.append(("deployment_cap", spec.deployment_eval_cap))

            for scenario_kind, max_len in cap_scenarios:
                n_overflow = sum(
                    1 for _, meas in valid_pairs if meas.total_tokens > max_len
                )
                ov_rate = float(n_overflow) / float(n_valid) if n_valid > 0 else None
                chunk_vals = [
                    estimate_chunk_count(
                        meas.content_tokens,
                        max_len,
                        special_tokens=spec.special_tokens,
                        overlap_tokens=tcfg.overlap_tokens,
                    )
                    for _, meas in valid_pairs
                ]
                chunk_dist = compute_distribution_summary(chunk_vals)
                chunk_total = int(sum(chunk_vals))
                overflow_rows.append(
                    {
                        "model_name": spec.name,
                        "is_exact": counter.is_exact,
                        "word_segmentation": spec.word_segmentation,
                        "scope": scope,
                        "variant": variant,
                        "scenario_kind": scenario_kind,
                        "threshold_tokens": max_len,
                        "max_total_length": max_len,
                        "special_tokens": spec.special_tokens,
                        "overlap_tokens": tcfg.overlap_tokens,
                        "n_valid": n_valid,
                        "n_zero_content": n_zero_content,
                        "n_overflow": n_overflow,
                        "overflow_rate": ov_rate,
                        "chunk_count_total": chunk_total,
                        "chunk_mean": chunk_dist.mean if chunk_dist else None,
                        "chunk_std": chunk_dist.std if chunk_dist else None,
                        "chunk_min": chunk_dist.min if chunk_dist else None,
                        "chunk_p10": chunk_dist.p10 if chunk_dist else None,
                        "chunk_p25": chunk_dist.p25 if chunk_dist else None,
                        "chunk_p50": chunk_dist.p50 if chunk_dist else None,
                        "chunk_p75": chunk_dist.p75 if chunk_dist else None,
                        "chunk_p90": chunk_dist.p90 if chunk_dist else None,
                        "chunk_p95": chunk_dist.p95 if chunk_dist else None,
                        "chunk_p99": chunk_dist.p99 if chunk_dist else None,
                        "chunk_max": chunk_dist.max if chunk_dist else None,
                        "chunk_iqr": chunk_dist.iqr if chunk_dist else None,
                    }
                )
                if (
                    scope == "cluster_rep"
                    and variant == "preferred"
                    and max_len == spec.effective_max_length
                ):
                    pref_chunk_stats = chunk_dist

        model_summaries.append(
            TokenizerModelSummary(
                model_name=spec.name,
                checkpoint_id=spec.checkpoint_id,
                status="completed",
                skip_reason=None,
                is_exact=counter.is_exact,
                word_segmentation=spec.word_segmentation,
                checkpoint_max_length=spec.checkpoint_max_length,
                special_tokens=spec.special_tokens,
                deployment_eval_cap=spec.deployment_eval_cap,
                overflow_rates_by_threshold=pref_overflow_rates,
                chunk_count_stats=pref_chunk_stats,
                total_content_tokens=pref_total_content,
            )
        )

    # 3. Nhánh Qwen3-8B (đối chứng LLM)
    qwen_summary, qwen_df, qwen_fps, _ = _analyze_qwen_branch(
        slices,
        tcfg.qwen3_8b,
        missing_policy=tcfg.missing_tokenizer_policy,
        repo_root=repo_root,
        qwen_tokenizer_loader=qwen_tokenizer_loader,
    )
    resource_fingerprints.update(qwen_fps)

    # 4. Đánh giá điều kiện sẵn sàng Gate 3
    corpus_provenance_verified = bool(
        tcfg.expected_processed_records_sha256 is not None
        and tcfg.expected_processed_records_sha256
        == corpus.input_fingerprints.processed_records_sha256
    )
    priority_ready, comparison_aligned, gate3_ready, gate3_warnings = (
        evaluate_gate3_readiness(
            specs=tcfg.models,
            model_summaries=model_summaries,
            real_tokenizer_flags=real_tokenizer_flags,
            resource_fingerprints=resource_fingerprints,
            valid_pref_keys_by_model=valid_pref_keys_by_model,
            is_trial_input=bool(
                corpus.input_fingerprints.is_trial_input
                or corpus.summary_report.is_trial_run
            ),
            using_injected_counters=(counters is not None),
            core_resource_digests=core_resource_digests,
            resolved_local_dirs=resolved_local_dirs,
            corpus_provenance_verified=corpus_provenance_verified,
        )
    )
    for w in gate3_warnings:
        if w not in warnings:
            warnings.append(w)

    token_lengths_df = pd.DataFrame(length_rows, columns=list(TOKEN_LENGTHS_COLUMNS))
    token_overflow_df = pd.DataFrame(
        overflow_rows, columns=list(TOKEN_OVERFLOW_COLUMNS)
    )

    tfidf_has_valid = tfidf_summary.status == "completed" and len(tfidf_df) > 0
    encoder_has_valid = (
        any(m.status == "completed" for m in model_summaries)
        and len(token_lengths_df) > 0
    )
    qwen_has_valid = qwen_summary.raw_status == "completed" and len(qwen_df) > 0
    has_any_valid = bool(tfidf_has_valid or encoder_has_valid or qwen_has_valid)

    if has_any_valid:
        module_skip_reason: str | None = None
    elif not all_unique_samples:
        module_skip_reason = "no_usable_transcripts"
    elif (
        tfidf_summary.skip_reason == "disabled_in_config"
        and all(m.skip_reason == "disabled_in_config" for m in model_summaries)
        and qwen_summary.skip_reason == "disabled_in_config"
    ):
        module_skip_reason = "all_branches_disabled"
    else:
        module_skip_reason = "no_token_analysis_branch_completed"

    result = TokenAnalysisResult(
        models=model_summaries,
        tfidf=tfidf_summary,
        qwen3_8b=qwen_summary,
        priority_models_exact_ready=priority_ready,
        encoder_comparison_aligned=comparison_aligned,
        gate3_ready_for_decision=gate3_ready,
    )

    return TokenAnalysisOutput(
        result=result,
        token_lengths_df=token_lengths_df,
        token_overflow_df=token_overflow_df,
        tfidf_ngrams_df=tfidf_df,
        qwen_prompt_budget_df=qwen_df,
        resource_fingerprints=resource_fingerprints,
        warnings=tuple(warnings),
        has_any_valid_measurement=has_any_valid,
        module_skip_reason=module_skip_reason,
    )
