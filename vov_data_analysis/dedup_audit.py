"""Kiểm toán khử trùng lặp nội cụm & quét liên cụm (Giai đoạn 03 — Step 03 / Gate 2).

Nhiệm vụ của file này:
- Tái sử dụng đúng logic chuẩn hóa (`normalize_for_exact_match`, `normalize_for_near_match`)
  và tạo Unicode character k-shingles (`make_shingles`) cùng hợp đồng dữ liệu từ Giai đoạn 02.
- Kiểm toán 100% các cặp bản ghi trong toàn bộ cụm nhiều thành viên (`size >= 2`), tách bạch
  `Exact Shingle Jaccard` trên chuỗi `N` và `RapidFuzz Normalized Indel Similarity`
  (`fuzz.ratio / 100.0`) trên chuỗi `E`, gắn cờ nghi nối dây chuyền (`min_ratio < tau_verify`).
- Quét liên cụm trên từng biến thể `exact_text_hash` duy nhất của mỗi cụm (`(cluster_id, hash)`),
  sử dụng chặn trên toán học Indel (`2 * min(m, n) / (m + n)`) khi bật, tách dải dưới ngưỡng
  `[review_lower_ratio, tau_verify)` và ứng viên nghi bỏ sót `>= tau_verify`.
- Xây dựng gói phiếu rà soát thủ công cục bộ (`manual_review_tables`) cho hợp bắt buộc nội cụm,
  bổ sung phân tầng `exact` kích thước 2 và ứng viên liên cụm với kích thước trích đoạn giới hạn.
"""

from __future__ import annotations

import math
import random
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import pandas as pd
from rapidfuzz import fuzz, process

from vov_data_analysis.config import AnalysisConfig
from vov_data_analysis.loader import LoadedCorpus
from vov_data_analysis.schemas import DedupAuditResult
from vov_data_preprocessing.deduplicator import compute_exact_text_hash, make_shingles
from vov_data_preprocessing.normalizer import (
    normalize_for_exact_match,
    normalize_for_near_match,
)
from vov_data_preprocessing.schemas import ProcessedRecord, make_record_id

DEFAULT_SAMPLED_INTER_PAIR_BUDGET: int = 10_000
MANDATORY_REVIEW_FLOOR_MIN_SIZE: int = 3
EXTRA_EXACT_SIZE2_MAX_PAIRS: int = 15
INTER_MISSED_MAX_REVIEW_PAIRS: int = 30
INTER_LOWER_BAND_MAX_REVIEW_PAIRS: int = 20

CLUSTER_AUDIT_COLUMNS: tuple[str, ...] = (
    "duplicate_cluster_id",
    "duplicate_match_type",
    "cluster_size",
    "distinct_variant_count",
    "pair_count",
    "min_indel_ratio",
    "mean_indel_ratio",
    "max_indel_ratio",
    "direct_edge_count",
    "direct_edge_density",
    "valid_jaccard_pair_count",
    "min_exact_shingle_jaccard",
    "mean_exact_shingle_jaccard",
    "chaining_suspected",
    "is_mandatory_review",
)

INTER_PAIR_COLUMNS: tuple[str, ...] = (
    "pair_key",
    "band",
    "duplicate_cluster_id_a",
    "duplicate_cluster_id_b",
    "exact_text_hash_a",
    "exact_text_hash_b",
    "rep_record_id_a",
    "rep_record_id_b",
    "dedup_source_variant_a",
    "dedup_source_variant_b",
    "char_len_e_a",
    "char_len_e_b",
    "rapidfuzz_indel_ratio",
    "exact_shingle_jaccard",
)

INTERCLUSTER_SUMMARY_COLUMNS: tuple[str, ...] = (
    "tau_verify_from_phase02",
    "lsh_threshold_from_phase02",
    "review_lower_bound",
    "shingle_size",
    "strip_punctuation_for_near_dedup",
    "inter_scan_mode",
    "indel_length_upper_bound_enabled",
    "total_records_input",
    "source_original_count",
    "source_edited_count",
    "source_none_count",
    "excluded_empty_exact_count",
    "empty_near_text_variant_count",
    "empty_shingle_variant_count",
    "total_multi_clusters",
    "total_intra_cluster_pairs",
    "chaining_suspected_cluster_count",
    "mandatory_review_cluster_count",
    "intercluster_variant_count",
    "intercluster_cluster_count",
    "theoretical_inter_pairs",
    "scanned_inter_pairs",
    "unscanned_inter_pairs",
    "indel_pruned_pairs",
    "computed_inter_pairs",
    "inter_coverage_ratio",
    "computed_inter_ratio",
    "lower_band_pair_count",
    "suspected_missed_pair_count",
    "jaccard_measured_inter_pairs",
    "sampled_pair_budget",
    "sampling_seed",
    "eligible_missed_review_count",
    "selected_missed_review_count",
    "unreviewed_missed_count",
    "eligible_lower_band_review_count",
    "selected_lower_band_review_count",
    "unreviewed_lower_band_count",
)

MANDATORY_CLUSTER_REVIEW_COLUMNS: tuple[str, ...] = (
    "review_order",
    "review_group",
    "mandatory_reason",
    "stratum",
    "duplicate_cluster_id",
    "duplicate_match_type",
    "cluster_size",
    "chaining_suspected",
    "record_id_a",
    "local_key_a",
    "dedup_source_variant_a",
    "exact_text_hash_a",
    "char_len_e_a",
    "record_id_b",
    "local_key_b",
    "dedup_source_variant_b",
    "exact_text_hash_b",
    "char_len_e_b",
    "rapidfuzz_indel_ratio",
    "exact_shingle_jaccard",
    "direct_edge",
    "excerpt_a",
    "excerpt_b",
    "reviewer_decision",
    "reviewer_notes",
)

INTERCLUSTER_REVIEW_COLUMNS: tuple[str, ...] = (
    "review_order",
    "stratum",
    "pair_key",
    "duplicate_cluster_id_a",
    "duplicate_cluster_id_b",
    "record_id_a",
    "local_key_a",
    "dedup_source_variant_a",
    "exact_text_hash_a",
    "char_len_e_a",
    "record_id_b",
    "local_key_b",
    "dedup_source_variant_b",
    "exact_text_hash_b",
    "char_len_e_b",
    "rapidfuzz_indel_ratio",
    "exact_shingle_jaccard",
    "excerpt_a",
    "excerpt_b",
    "reviewer_decision",
    "reviewer_notes",
)


class DedupAuditError(ValueError):
    """Lỗi vi phạm hợp đồng dữ liệu hoặc cấu hình kiểm toán trùng lặp (không lộ dữ liệu nguồn)."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(f"[{error_code}] {message}")


@dataclass(frozen=True)
class DedupAuditOutput:
    """Đầu ra chuẩn hóa của module `dedup_audit.py` theo `architecture.md` mục 4.9."""

    result: DedupAuditResult
    cluster_audit_df: pd.DataFrame
    borderline_pairs_df: pd.DataFrame
    missed_candidates_df: pd.DataFrame
    manual_review_tables: dict[str, pd.DataFrame]


@dataclass(frozen=True)
class _PreparedRecord:
    record_id: str
    local_key: str
    duplicate_cluster_id: str
    duplicate_cluster_size: int
    duplicate_match_type: Literal["unique", "exact", "near"]
    dedup_source_variant: Literal["original", "edited", "none"]
    exact_text_hash: str | None
    raw_text: str | None
    exact_text: str | None
    near_text: str | None
    shingles: frozenset[str]


@dataclass(frozen=True)
class _InterVariant:
    cluster_id: str
    cluster_idx: int
    exact_text_hash: str
    record_id: str
    local_key: str
    dedup_source_variant: Literal["original", "edited"]
    raw_text: str
    exact_text: str
    near_text: str
    shingles: frozenset[str]
    len_e: int


@dataclass(frozen=True)
class _IntraPairDetail:
    cluster_id: str
    match_type: Literal["exact", "near"]
    cluster_size: int
    chaining_suspected: bool
    is_mandatory: bool
    mandatory_reason: str
    rec_a: _PreparedRecord
    rec_b: _PreparedRecord
    indel_ratio: float
    jaccard: float | None
    direct_edge: bool


@dataclass(frozen=True)
class _InterPairDetail:
    pair_key: str
    band: Literal["lower_band", "suspected_missed"]
    var_a: _InterVariant
    var_b: _InterVariant
    indel_ratio: float
    jaccard: float | None


def indel_length_upper_bound(len_a: int, len_b: int) -> float:
    """Tính chặn trên toán học của Normalized Indel Similarity (`2 * min(m, n) / (m + n)`).

    Quy ước ca biên:
    - Độ dài âm bị từ chối (`ValueError`); kiểu không phải `int` hoặc `bool` bị từ chối (`TypeError`).
    - Nếu một trong hai độ dài bằng `0` (`m == 0` hoặc `n == 0`), trả về `0.0` (không chia cho 0;
      chuỗi rỗng không bao giờ được coi là cặp trùng khớp).
    """
    if isinstance(len_a, bool) or not isinstance(len_a, int):
        raise TypeError("len_a must be an integer.")
    if isinstance(len_b, bool) or not isinstance(len_b, int):
        raise TypeError("len_b must be an integer.")
    if len_a < 0 or len_b < 0:
        raise ValueError("len_a and len_b must be non-negative integers.")
    if len_a == 0 or len_b == 0:
        return 0.0
    return (2.0 * min(len_a, len_b)) / float(len_a + len_b)


def compute_exact_shingle_jaccard(
    near_text_a: str,
    near_text_b: str,
    shingle_size: int,
) -> float | None:
    """Tính chính xác Jaccard trên tập character k-shingles của hai chuỗi `N`.

    Trả về `None` khi hợp hai tập shingle rỗng (tránh chia cho 0 hoặc gán giống nhau giả).
    """
    if (
        isinstance(shingle_size, bool)
        or not isinstance(shingle_size, int)
        or shingle_size < 1
    ):
        raise DedupAuditError(
            "invalid_dedup_thresholds",
            "shingle_size must be a positive integer.",
        )
    shingles_a = make_shingles(near_text_a, shingle_size)
    shingles_b = make_shingles(near_text_b, shingle_size)
    return _jaccard_from_sets(shingles_a, shingles_b)


def _jaccard_from_sets(
    shingles_a: frozenset[str] | set[str],
    shingles_b: frozenset[str] | set[str],
) -> float | None:
    union_len = len(shingles_a | shingles_b)
    if union_len == 0:
        return None
    inter_len = len(shingles_a & shingles_b)
    return float(inter_len) / float(union_len)


def _compute_indel_ratio(exact_a: str, exact_b: str) -> float:
    """Tính Normalized Indel Similarity (`rapidfuzz.fuzz.ratio / 100.0`) với xử lý chuỗi rỗng."""
    if not exact_a or not exact_b:
        return 0.0
    return float(fuzz.ratio(exact_a, exact_b, processor=None)) / 100.0


def _validate_finite_float(value: Any, *, name: str, allow_one: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DedupAuditError(
            "invalid_dedup_thresholds",
            f"{name} must be a finite numeric probability.",
        )
    num = float(value)
    if not math.isfinite(num):
        raise DedupAuditError(
            "invalid_dedup_thresholds",
            f"{name} must be finite.",
        )
    upper_ok = num <= 1.0 if allow_one else num < 1.0
    if not (0.0 < num and upper_ok):
        raise DedupAuditError(
            "invalid_dedup_thresholds",
            f"{name} fell outside valid probability range.",
        )
    return num


def _validate_audit_inputs_and_thresholds(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
) -> tuple[float, float, float, int, bool]:
    if not isinstance(corpus, LoadedCorpus):
        raise DedupAuditError(
            "invalid_corpus_container",
            "corpus must be a LoadedCorpus instance.",
        )
    if not isinstance(config, AnalysisConfig):
        raise DedupAuditError(
            "invalid_analysis_config",
            "config must be an AnalysisConfig instance.",
        )

    audit_cfg = config.dedup_audit
    if audit_cfg.audit_all_multi_clusters is not True:
        raise DedupAuditError(
            "audit_all_multi_clusters_required",
            "Step 03 requires audit_all_multi_clusters=True to audit 100% of multi-record clusters.",
        )
    if (
        isinstance(audit_cfg.mandatory_cluster_min_size, bool)
        or not isinstance(audit_cfg.mandatory_cluster_min_size, int)
        or audit_cfg.mandatory_cluster_min_size < 2
        or audit_cfg.mandatory_cluster_min_size > MANDATORY_REVIEW_FLOOR_MIN_SIZE
    ):
        raise DedupAuditError(
            "invalid_mandatory_cluster_min_size",
            "mandatory_cluster_min_size must be between 2 and 3 so size>=3 clusters remain mandatory.",
        )

    safe_p2 = corpus.summary_report.safe_config
    tau_verify = _validate_finite_float(
        safe_p2.near_dup_verify_ratio,
        name="safe_config.near_dup_verify_ratio",
        allow_one=True,
    )
    lsh_threshold = _validate_finite_float(
        safe_p2.near_dup_lsh_threshold,
        name="safe_config.near_dup_lsh_threshold",
        allow_one=True,
    )
    lower = _validate_finite_float(
        audit_cfg.review_lower_ratio,
        name="config.dedup_audit.review_lower_ratio",
        allow_one=False,
    )
    if not (0.0 < lower < tau_verify <= 1.0):
        raise DedupAuditError(
            "invalid_dedup_thresholds",
            "Threshold ordering must satisfy 0 < review_lower_ratio < near_dup_verify_ratio <= 1.",
        )

    shingle_size = safe_p2.shingle_size
    if (
        isinstance(shingle_size, bool)
        or not isinstance(shingle_size, int)
        or shingle_size < 1
    ):
        raise DedupAuditError(
            "invalid_dedup_thresholds",
            "safe_config.shingle_size must be a positive integer.",
        )
    strip_punctuation = safe_p2.strip_punctuation_for_near_dedup
    if not isinstance(strip_punctuation, bool):
        raise DedupAuditError(
            "invalid_dedup_thresholds",
            "safe_config.strip_punctuation_for_near_dedup must be a bool.",
        )

    return tau_verify, lsh_threshold, lower, shingle_size, strip_punctuation


def _prepare_and_validate_corpus(
    corpus: LoadedCorpus,
    *,
    shingle_size: int,
    strip_punctuation: bool,
) -> tuple[
    list[_PreparedRecord],
    dict[str, list[_PreparedRecord]],
    dict[str, int],
]:
    records = corpus.records
    summary_report = corpus.summary_report
    if not records:
        raise DedupAuditError(
            "empty_processed_corpus",
            "LoadedCorpus must contain at least one ProcessedRecord.",
        )
    if len(records) != summary_report.total_records:
        raise DedupAuditError(
            "summary_record_count_mismatch",
            "LoadedCorpus record count does not match summary_report.total_records.",
        )

    seen_local_keys: set[str] = set()
    seen_record_ids: set[str] = set()
    exact_cache: dict[str, str] = {}
    near_cache: dict[str, str] = {}
    shingle_cache: dict[str, frozenset[str]] = {}

    prepared: list[_PreparedRecord] = []
    source_counts = {"original": 0, "edited": 0, "none": 0}
    excluded_empty_exact = 0

    for rec in records:
        if not isinstance(rec, ProcessedRecord):
            raise DedupAuditError(
                "invalid_processed_record",
                "Every item in corpus.records must be a ProcessedRecord.",
            )
        if rec.local_key in seen_local_keys or rec.record_id in seen_record_ids:
            raise DedupAuditError(
                "duplicate_record_identity",
                "Duplicate local_key or record_id encountered in corpus.records.",
            )
        if rec.record_id != make_record_id(rec.local_key):
            raise DedupAuditError(
                "record_id_mismatch",
                "Record ID does not match deterministic rec_<local_key> contract.",
            )
        seen_local_keys.add(rec.local_key)
        seen_record_ids.add(rec.record_id)

        variant = rec.dedup_source_variant
        if variant not in ("original", "edited", "none"):
            raise DedupAuditError(
                "invalid_dedup_source_variant",
                "Unsupported dedup_source_variant encountered in record.",
            )
        source_counts[variant] += 1

        if variant == "none":
            if (
                rec.exact_text_hash is not None
                or rec.duplicate_cluster_size != 1
                or rec.duplicate_match_type != "unique"
            ):
                raise DedupAuditError(
                    "invalid_none_variant_contract",
                    "Records with dedup_source_variant='none' must have exact_text_hash=None and be unique singletons.",
                )
            prepared.append(
                _PreparedRecord(
                    record_id=rec.record_id,
                    local_key=rec.local_key,
                    duplicate_cluster_id=rec.duplicate_cluster_id,
                    duplicate_cluster_size=rec.duplicate_cluster_size,
                    duplicate_match_type=rec.duplicate_match_type,
                    dedup_source_variant="none",
                    exact_text_hash=None,
                    raw_text=None,
                    exact_text=None,
                    near_text=None,
                    shingles=frozenset(),
                )
            )
            continue

        selected_text = rec.original_text if variant == "original" else rec.edited_text
        if not isinstance(selected_text, str) or not selected_text.strip():
            raise DedupAuditError(
                "missing_dedup_source_text",
                "Selected dedup_source_variant text is missing or whitespace-only.",
            )
        if rec.exact_text_hash is None:
            raise DedupAuditError(
                "missing_exact_text_hash",
                "exact_text_hash must be present when dedup_source_variant is usable.",
            )

        exact_norm = exact_cache.get(selected_text)
        if exact_norm is None:
            computed_e = normalize_for_exact_match(selected_text)
            assert computed_e is not None
            exact_norm = computed_e
            exact_cache[selected_text] = exact_norm

        if not exact_norm:
            excluded_empty_exact += 1
            prepared.append(
                _PreparedRecord(
                    record_id=rec.record_id,
                    local_key=rec.local_key,
                    duplicate_cluster_id=rec.duplicate_cluster_id,
                    duplicate_cluster_size=rec.duplicate_cluster_size,
                    duplicate_match_type=rec.duplicate_match_type,
                    dedup_source_variant=variant,
                    exact_text_hash=rec.exact_text_hash.lower(),
                    raw_text=selected_text,
                    exact_text="",
                    near_text="",
                    shingles=frozenset(),
                )
            )
            continue

        expected_hash = compute_exact_text_hash(exact_norm)
        if rec.exact_text_hash.lower() != expected_hash:
            raise DedupAuditError(
                "exact_text_hash_mismatch",
                "Record exact_text_hash does not match SHA-256 of normalize_for_exact_match(selected_text).",
            )

        near_norm = near_cache.get(selected_text)
        if near_norm is None:
            computed_n = normalize_for_near_match(
                selected_text, strip_punctuation=strip_punctuation
            )
            assert computed_n is not None
            near_norm = computed_n
            near_cache[selected_text] = near_norm

        shingles = shingle_cache.get(near_norm)
        if shingles is None:
            shingles = frozenset(make_shingles(near_norm, shingle_size))
            shingle_cache[near_norm] = shingles

        prepared.append(
            _PreparedRecord(
                record_id=rec.record_id,
                local_key=rec.local_key,
                duplicate_cluster_id=rec.duplicate_cluster_id,
                duplicate_cluster_size=rec.duplicate_cluster_size,
                duplicate_match_type=rec.duplicate_match_type,
                dedup_source_variant=variant,
                exact_text_hash=expected_hash,
                raw_text=selected_text,
                exact_text=exact_norm,
                near_text=near_norm,
                shingles=shingles,
            )
        )

    clusters: dict[str, list[_PreparedRecord]] = {}
    for item in prepared:
        clusters.setdefault(item.duplicate_cluster_id, []).append(item)

    singleton_clusters = 0
    exact_clusters = 0
    near_clusters = 0
    records_in_multi = 0
    computed_hist: dict[str, int] = {}

    for cluster_id in sorted(clusters):
        members = clusters[cluster_id]
        members.sort(key=lambda m: (m.record_id, m.local_key))
        actual_size = len(members)
        size_key = str(actual_size)
        computed_hist[size_key] = computed_hist.get(size_key, 0) + 1

        declared_sizes = {m.duplicate_cluster_size for m in members}
        if declared_sizes != {actual_size}:
            raise DedupAuditError(
                "cluster_size_mismatch",
                "Declared duplicate_cluster_size does not match actual cluster member count.",
            )

        match_types = {m.duplicate_match_type for m in members}
        if len(match_types) != 1:
            raise DedupAuditError(
                "cluster_match_type_inconsistent",
                "Members within the same duplicate_cluster_id have conflicting duplicate_match_type values.",
            )
        match_type = members[0].duplicate_match_type

        if actual_size == 1:
            if match_type != "unique":
                raise DedupAuditError(
                    "cluster_match_type_inconsistent",
                    "Singleton cluster must have duplicate_match_type='unique'.",
                )
            singleton_clusters += 1
            continue

        records_in_multi += actual_size
        if match_type == "unique":
            raise DedupAuditError(
                "cluster_match_type_inconsistent",
                "Multi-record cluster cannot have duplicate_match_type='unique'.",
            )
        if any(
            m.dedup_source_variant == "none" or m.exact_text_hash is None
            for m in members
        ):
            raise DedupAuditError(
                "invalid_multi_cluster_member",
                "Multi-record cluster cannot contain dedup_source_variant='none' or exact_text_hash=None.",
            )

        distinct_hashes = {
            m.exact_text_hash for m in members if m.exact_text_hash is not None
        }
        if match_type == "exact":
            if len(distinct_hashes) != 1:
                raise DedupAuditError(
                    "cluster_match_type_inconsistent",
                    "Exact cluster must contain exactly one distinct exact_text_hash.",
                )
            exact_clusters += 1
        elif match_type == "near":
            if len(distinct_hashes) < 2:
                raise DedupAuditError(
                    "cluster_match_type_inconsistent",
                    "Near cluster must contain at least two distinct exact_text_hash values.",
                )
            near_clusters += 1

    dedup_summary = summary_report.deduplication
    expected_hist = {
        str(k): int(v)
        for k, v in dedup_summary.cluster_size_histogram.items()
        if int(v) > 0
    }
    if (
        len(clusters) != dedup_summary.total_clusters
        or singleton_clusters != dedup_summary.singleton_clusters
        or exact_clusters != dedup_summary.exact_clusters
        or near_clusters != dedup_summary.near_clusters
        or records_in_multi != dedup_summary.records_in_multi_clusters
        or source_counts["none"] != dedup_summary.empty_or_unusable_records
        or computed_hist != expected_hist
    ):
        raise DedupAuditError(
            "summary_dedup_mismatch",
            "Cluster statistics computed from records do not match summary_report.deduplication.",
        )

    counts = {
        "source_original_count": source_counts["original"],
        "source_edited_count": source_counts["edited"],
        "source_none_count": source_counts["none"],
        "excluded_empty_exact_count": excluded_empty_exact,
    }
    return prepared, clusters, counts


def _truncate_excerpt(text: str, max_chars: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_chars:
        return collapsed
    if max_chars <= 3:
        return collapsed[:max_chars]
    return collapsed[: max_chars - 3] + "..."


def _assign_length_tertile_strata(
    lengths: Sequence[int],
    *,
    prefix: str,
) -> list[str]:
    n = len(lengths)
    if n == 0:
        return []
    ordered_idx = sorted(range(n), key=lambda idx: (lengths[idx], idx))
    labels = ["short", "medium", "long"]
    strata = [""] * n
    for rank, orig_idx in enumerate(ordered_idx):
        tier = min(2, (rank * 3) // max(1, n))
        strata[orig_idx] = f"{prefix}_{labels[tier]}"
    return strata


def _stratified_sample_indices(
    strata: Sequence[str],
    *,
    max_samples: int,
    seed: int,
) -> list[int]:
    total = len(strata)
    if total == 0 or max_samples <= 0:
        return []
    if total <= max_samples:
        return list(range(total))

    rng = random.Random(seed)
    buckets: dict[str, list[int]] = {}
    for idx, label in enumerate(strata):
        buckets.setdefault(label, []).append(idx)

    for bucket_indices in buckets.values():
        rng.shuffle(bucket_indices)

    selected: list[int] = []
    bucket_keys = sorted(buckets)
    cursor = {k: 0 for k in bucket_keys}
    while len(selected) < max_samples:
        progressed = False
        for key in bucket_keys:
            pos = cursor[key]
            bucket = buckets[key]
            if pos < len(bucket):
                selected.append(bucket[pos])
                cursor[key] = pos + 1
                progressed = True
                if len(selected) >= max_samples:
                    break
        if not progressed:
            break
    return selected


def _audit_intra_clusters(
    clusters: dict[str, list[_PreparedRecord]],
    *,
    tau_verify: float,
    mandatory_min_size: int,
) -> tuple[
    pd.DataFrame,
    list[_IntraPairDetail],
    list[_IntraPairDetail],
    int,
    int,
    int,
]:
    cluster_rows: list[dict[str, Any]] = []
    mandatory_pairs: list[_IntraPairDetail] = []
    supplementary_exact2_pairs: list[_IntraPairDetail] = []
    total_intra_pairs = 0
    chaining_count = 0
    mandatory_cluster_count = 0

    for cluster_id in sorted(clusters):
        members = clusters[cluster_id]
        cluster_size = len(members)
        if cluster_size < 2:
            continue

        match_type = members[0].duplicate_match_type
        assert match_type in ("exact", "near")

        distinct_hashes = {
            m.exact_text_hash for m in members if m.exact_text_hash is not None
        }
        is_size_mandatory = cluster_size >= mandatory_min_size
        is_near_mandatory = match_type == "near"
        is_mandatory = is_size_mandatory or is_near_mandatory
        if is_size_mandatory and is_near_mandatory:
            mandatory_reason = "size_and_near"
        elif is_size_mandatory:
            mandatory_reason = "size_threshold"
        elif is_near_mandatory:
            mandatory_reason = "near_cluster"
        else:
            mandatory_reason = "none"

        if is_mandatory:
            mandatory_cluster_count += 1

        pair_ratios: list[float] = []
        pair_jaccards: list[float] = []
        direct_edge_count = 0
        pair_records_buffer: list[
            tuple[_PreparedRecord, _PreparedRecord, float, float | None, bool]
        ] = []

        for idx_a in range(cluster_size):
            rec_a = members[idx_a]
            exact_a = rec_a.exact_text or ""
            for idx_b in range(idx_a + 1, cluster_size):
                rec_b = members[idx_b]
                exact_b = rec_b.exact_text or ""
                ratio = _compute_indel_ratio(exact_a, exact_b)
                jaccard = _jaccard_from_sets(rec_a.shingles, rec_b.shingles)
                is_direct = ratio >= tau_verify
                pair_ratios.append(ratio)
                if jaccard is not None:
                    pair_jaccards.append(jaccard)
                if is_direct:
                    direct_edge_count += 1
                pair_records_buffer.append((rec_a, rec_b, ratio, jaccard, is_direct))

        pair_count = len(pair_ratios)
        assert pair_count == (cluster_size * (cluster_size - 1)) // 2
        total_intra_pairs += pair_count

        min_ratio = min(pair_ratios)
        mean_ratio = sum(pair_ratios) / float(pair_count)
        max_ratio = max(pair_ratios)
        direct_density = float(direct_edge_count) / float(pair_count)
        chaining_suspected = min_ratio < tau_verify
        if chaining_suspected:
            chaining_count += 1

        valid_jaccard_count = len(pair_jaccards)
        min_jaccard: float | None = min(pair_jaccards) if pair_jaccards else None
        mean_jaccard: float | None = (
            sum(pair_jaccards) / float(valid_jaccard_count) if pair_jaccards else None
        )

        cluster_rows.append(
            {
                "duplicate_cluster_id": cluster_id,
                "duplicate_match_type": match_type,
                "cluster_size": cluster_size,
                "distinct_variant_count": len(distinct_hashes),
                "pair_count": pair_count,
                "min_indel_ratio": min_ratio,
                "mean_indel_ratio": mean_ratio,
                "max_indel_ratio": max_ratio,
                "direct_edge_count": direct_edge_count,
                "direct_edge_density": direct_density,
                "valid_jaccard_pair_count": valid_jaccard_count,
                "min_exact_shingle_jaccard": min_jaccard,
                "mean_exact_shingle_jaccard": mean_jaccard,
                "chaining_suspected": chaining_suspected,
                "is_mandatory_review": is_mandatory,
            }
        )

        for rec_a, rec_b, ratio, jaccard, is_direct in pair_records_buffer:
            detail = _IntraPairDetail(
                cluster_id=cluster_id,
                match_type=match_type,
                cluster_size=cluster_size,
                chaining_suspected=chaining_suspected,
                is_mandatory=is_mandatory,
                mandatory_reason=mandatory_reason,
                rec_a=rec_a,
                rec_b=rec_b,
                indel_ratio=ratio,
                jaccard=jaccard,
                direct_edge=is_direct,
            )
            if is_mandatory:
                mandatory_pairs.append(detail)
            elif match_type == "exact" and cluster_size == 2:
                supplementary_exact2_pairs.append(detail)

    if cluster_rows:
        cluster_df = pd.DataFrame(cluster_rows, columns=list(CLUSTER_AUDIT_COLUMNS))
    else:
        cluster_df = pd.DataFrame(columns=list(CLUSTER_AUDIT_COLUMNS))

    return (
        cluster_df,
        mandatory_pairs,
        supplementary_exact2_pairs,
        total_intra_pairs,
        chaining_count,
        mandatory_cluster_count,
    )


def _build_inter_variants(
    clusters: dict[str, list[_PreparedRecord]],
) -> tuple[list[_InterVariant], int, int, int]:
    """Giữ đúng 1 đại diện cho mỗi `(duplicate_cluster_id, exact_text_hash)` có `E` không rỗng."""
    grouped: dict[tuple[str, str], list[_PreparedRecord]] = {}
    for cluster_id in sorted(clusters):
        for rec in clusters[cluster_id]:
            if (
                rec.dedup_source_variant == "none"
                or rec.exact_text_hash is None
                or not rec.exact_text
            ):
                continue
            grouped.setdefault((cluster_id, rec.exact_text_hash), []).append(rec)

    variants_raw: list[tuple[str, str, _PreparedRecord]] = []
    for key in sorted(grouped):
        cluster_id, exact_hash = key
        reps = sorted(grouped[key], key=lambda r: (r.record_id, r.local_key))
        variants_raw.append((cluster_id, exact_hash, reps[0]))

    cluster_id_to_idx: dict[str, int] = {}
    variants: list[_InterVariant] = []
    empty_near_count = 0
    empty_shingle_count = 0

    for cluster_id, exact_hash, rep in variants_raw:
        c_idx = cluster_id_to_idx.get(cluster_id)
        if c_idx is None:
            c_idx = len(cluster_id_to_idx)
            cluster_id_to_idx[cluster_id] = c_idx
        assert rep.dedup_source_variant in ("original", "edited")
        assert rep.raw_text is not None
        assert rep.exact_text is not None
        near_text = rep.near_text or ""
        if not near_text:
            empty_near_count += 1
        if not rep.shingles:
            empty_shingle_count += 1
        variants.append(
            _InterVariant(
                cluster_id=cluster_id,
                cluster_idx=c_idx,
                exact_text_hash=exact_hash,
                record_id=rep.record_id,
                local_key=rep.local_key,
                dedup_source_variant=rep.dedup_source_variant,
                raw_text=rep.raw_text,
                exact_text=rep.exact_text,
                near_text=near_text,
                shingles=rep.shingles,
                len_e=len(rep.exact_text),
            )
        )

    variants.sort(key=lambda v: (v.cluster_id, v.exact_text_hash, v.record_id))
    return variants, len(cluster_id_to_idx), empty_near_count, empty_shingle_count


def _canonical_pair_order(
    var_1: _InterVariant,
    var_2: _InterVariant,
) -> tuple[_InterVariant, _InterVariant]:
    key_1 = (var_1.cluster_id, var_1.exact_text_hash, var_1.record_id)
    key_2 = (var_2.cluster_id, var_2.exact_text_hash, var_2.record_id)
    return (var_1, var_2) if key_1 <= key_2 else (var_2, var_1)


def _format_pair_key(var_a: _InterVariant, var_b: _InterVariant) -> str:
    return (
        f"{var_a.cluster_id}:{var_a.exact_text_hash[:12]}"
        f"__{var_b.cluster_id}:{var_b.exact_text_hash[:12]}"
    )


def _scan_intercluster_exact_full(
    variants: list[_InterVariant],
    *,
    lower: float,
    tau_verify: float,
    enable_bound: bool,
) -> tuple[int, int, list[_InterPairDetail], list[_InterPairDetail]]:
    total_v = len(variants)
    if total_v < 2:
        return 0, 0, [], []

    ordered = sorted(
        variants,
        key=lambda v: (v.len_e, v.cluster_id, v.exact_text_hash, v.record_id),
    )
    lengths = [v.len_e for v in ordered]
    exact_texts = [v.exact_text for v in ordered]
    cluster_indices = [v.cluster_idx for v in ordered]

    positions_by_cluster: dict[int, list[int]] = {}
    for pos, c_idx in enumerate(cluster_indices):
        positions_by_cluster.setdefault(c_idx, []).append(pos)

    safe_cutoff = max(0.0, lower * 100.0 - 1e-4)
    pruned_pairs = 0
    computed_pairs = 0
    borderline: list[_InterPairDetail] = []
    missed: list[_InterPairDetail] = []

    for p in range(total_v - 1):
        v_p = ordered[p]
        c_p = v_p.cluster_idx
        m_len = lengths[p]

        if enable_bound:
            lo = p + 1
            hi = total_v
            while lo < hi:
                mid = (lo + hi) // 2
                if indel_length_upper_bound(m_len, lengths[mid]) < lower:
                    hi = mid
                else:
                    lo = mid + 1
            q_end = lo
        else:
            q_end = total_v

        if q_end < total_v:
            pos_list = positions_by_cluster[c_p]
            same_cluster_after = len(pos_list) - bisect_left(pos_list, q_end)
            pruned_pairs += (total_v - q_end) - same_cluster_after

        batch_indices = [q for q in range(p + 1, q_end) if cluster_indices[q] != c_p]
        if not batch_indices:
            continue

        computed_pairs += len(batch_indices)
        batch_texts = [exact_texts[q] for q in batch_indices]
        mat = process.cdist(
            [v_p.exact_text],
            batch_texts,
            scorer=fuzz.ratio,
            processor=None,
            score_cutoff=safe_cutoff,
            dtype=np.float64,
            workers=1,
        )
        row = mat[0]
        hit_positions = (
            np.flatnonzero(row >= safe_cutoff)
            if safe_cutoff > 0.0
            else range(len(batch_indices))
        )

        for hit_idx in hit_positions:
            q = batch_indices[int(hit_idx)]
            v_q = ordered[q]
            var_a, var_b = _canonical_pair_order(v_p, v_q)
            ratio = _compute_indel_ratio(var_a.exact_text, var_b.exact_text)
            if ratio < lower:
                continue
            jaccard = _jaccard_from_sets(var_a.shingles, var_b.shingles)
            band: Literal["lower_band", "suspected_missed"] = (
                "suspected_missed" if ratio >= tau_verify else "lower_band"
            )
            detail = _InterPairDetail(
                pair_key=_format_pair_key(var_a, var_b),
                band=band,
                var_a=var_a,
                var_b=var_b,
                indel_ratio=ratio,
                jaccard=jaccard,
            )
            if band == "suspected_missed":
                missed.append(detail)
            else:
                borderline.append(detail)

    return pruned_pairs, computed_pairs, borderline, missed


def _scan_intercluster_sampled(
    variants: list[_InterVariant],
    *,
    theoretical_pairs: int,
    budget: int,
    seed: int,
    lower: float,
    tau_verify: float,
    enable_bound: bool,
) -> tuple[int, int, int, list[_InterPairDetail], list[_InterPairDetail]]:
    total_v = len(variants)
    if total_v < 2 or theoretical_pairs <= 0:
        return 0, 0, 0, [], []

    # `variants` đã sắp theo `(cluster_id, exact_text_hash, record_id)` nên mỗi cụm là đoạn liên tiếp.
    cluster_end_by_idx: dict[int, int] = {}
    for pos, item in enumerate(variants):
        cluster_end_by_idx[item.cluster_idx] = pos + 1

    prefix = [0] * (total_v + 1)
    for pos, item in enumerate(variants):
        c_end = cluster_end_by_idx[item.cluster_idx]
        prefix[pos + 1] = prefix[pos] + (total_v - c_end)
    assert prefix[total_v] == theoretical_pairs

    scanned_pairs = min(theoretical_pairs, budget)
    rng = random.Random(seed)
    sampled_ranks = rng.sample(range(theoretical_pairs), scanned_pairs)
    sampled_ranks.sort()

    pruned_pairs = 0
    computed_pairs = 0
    borderline: list[_InterPairDetail] = []
    missed: list[_InterPairDetail] = []

    for rank in sampled_ranks:
        i = bisect_right(prefix, rank) - 1
        c_end = cluster_end_by_idx[variants[i].cluster_idx]
        j = c_end + (rank - prefix[i])
        var_a, var_b = _canonical_pair_order(variants[i], variants[j])

        if enable_bound and indel_length_upper_bound(var_a.len_e, var_b.len_e) < lower:
            pruned_pairs += 1
            continue

        computed_pairs += 1
        ratio = _compute_indel_ratio(var_a.exact_text, var_b.exact_text)
        if ratio < lower:
            continue
        jaccard = _jaccard_from_sets(var_a.shingles, var_b.shingles)
        band: Literal["lower_band", "suspected_missed"] = (
            "suspected_missed" if ratio >= tau_verify else "lower_band"
        )
        detail = _InterPairDetail(
            pair_key=_format_pair_key(var_a, var_b),
            band=band,
            var_a=var_a,
            var_b=var_b,
            indel_ratio=ratio,
            jaccard=jaccard,
        )
        if band == "suspected_missed":
            missed.append(detail)
        else:
            borderline.append(detail)

    return scanned_pairs, pruned_pairs, computed_pairs, borderline, missed


def _inter_details_to_df(details: Sequence[_InterPairDetail]) -> pd.DataFrame:
    if not details:
        return pd.DataFrame(columns=list(INTER_PAIR_COLUMNS))
    ordered = sorted(
        details,
        key=lambda d: (
            -d.indel_ratio,
            d.var_a.cluster_id,
            d.var_a.exact_text_hash,
            d.var_b.cluster_id,
            d.var_b.exact_text_hash,
            d.var_a.record_id,
            d.var_b.record_id,
        ),
    )
    rows = [
        {
            "pair_key": d.pair_key,
            "band": d.band,
            "duplicate_cluster_id_a": d.var_a.cluster_id,
            "duplicate_cluster_id_b": d.var_b.cluster_id,
            "exact_text_hash_a": d.var_a.exact_text_hash,
            "exact_text_hash_b": d.var_b.exact_text_hash,
            "rep_record_id_a": d.var_a.record_id,
            "rep_record_id_b": d.var_b.record_id,
            "dedup_source_variant_a": d.var_a.dedup_source_variant,
            "dedup_source_variant_b": d.var_b.dedup_source_variant,
            "char_len_e_a": d.var_a.len_e,
            "char_len_e_b": d.var_b.len_e,
            "rapidfuzz_indel_ratio": d.indel_ratio,
            "exact_shingle_jaccard": d.jaccard,
        }
        for d in ordered
    ]
    return pd.DataFrame(rows, columns=list(INTER_PAIR_COLUMNS))


def _build_mandatory_clusters_review_df(
    mandatory_pairs: Sequence[_IntraPairDetail],
    supplementary_exact2_pairs: Sequence[_IntraPairDetail],
    *,
    random_seed: int,
    manual_review_per_stratum: int,
    max_excerpt_chars: int,
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []

    for d in mandatory_pairs:
        rows.append(
            {
                "review_group": "mandatory",
                "mandatory_reason": d.mandatory_reason,
                "stratum": f"mandatory_{d.mandatory_reason}",
                "duplicate_cluster_id": d.cluster_id,
                "duplicate_match_type": d.match_type,
                "cluster_size": d.cluster_size,
                "chaining_suspected": d.chaining_suspected,
                "record_id_a": d.rec_a.record_id,
                "local_key_a": d.rec_a.local_key,
                "dedup_source_variant_a": d.rec_a.dedup_source_variant,
                "exact_text_hash_a": d.rec_a.exact_text_hash,
                "char_len_e_a": len(d.rec_a.exact_text or ""),
                "record_id_b": d.rec_b.record_id,
                "local_key_b": d.rec_b.local_key,
                "dedup_source_variant_b": d.rec_b.dedup_source_variant,
                "exact_text_hash_b": d.rec_b.exact_text_hash,
                "char_len_e_b": len(d.rec_b.exact_text or ""),
                "rapidfuzz_indel_ratio": d.indel_ratio,
                "exact_shingle_jaccard": d.jaccard,
                "direct_edge": d.direct_edge,
                "excerpt_a": _truncate_excerpt(
                    d.rec_a.raw_text or "", max_excerpt_chars
                ),
                "excerpt_b": _truncate_excerpt(
                    d.rec_b.raw_text or "", max_excerpt_chars
                ),
                "reviewer_decision": "",
                "reviewer_notes": "",
            }
        )

    supp_quota = min(EXTRA_EXACT_SIZE2_MAX_PAIRS, manual_review_per_stratum)
    if supplementary_exact2_pairs and supp_quota > 0:
        ordered_supp = sorted(
            supplementary_exact2_pairs,
            key=lambda d: (d.cluster_id, d.rec_a.record_id, d.rec_b.record_id),
        )
        supp_lengths = [
            min(len(d.rec_a.exact_text or ""), len(d.rec_b.exact_text or ""))
            for d in ordered_supp
        ]
        supp_strata = _assign_length_tertile_strata(
            supp_lengths, prefix="supplementary_exact_size2"
        )
        chosen_indices = _stratified_sample_indices(
            supp_strata, max_samples=supp_quota, seed=random_seed
        )
        for idx in chosen_indices:
            d = ordered_supp[idx]
            rows.append(
                {
                    "review_group": "supplementary",
                    "mandatory_reason": "none",
                    "stratum": supp_strata[idx],
                    "duplicate_cluster_id": d.cluster_id,
                    "duplicate_match_type": d.match_type,
                    "cluster_size": d.cluster_size,
                    "chaining_suspected": d.chaining_suspected,
                    "record_id_a": d.rec_a.record_id,
                    "local_key_a": d.rec_a.local_key,
                    "dedup_source_variant_a": d.rec_a.dedup_source_variant,
                    "exact_text_hash_a": d.rec_a.exact_text_hash,
                    "char_len_e_a": len(d.rec_a.exact_text or ""),
                    "record_id_b": d.rec_b.record_id,
                    "local_key_b": d.rec_b.local_key,
                    "dedup_source_variant_b": d.rec_b.dedup_source_variant,
                    "exact_text_hash_b": d.rec_b.exact_text_hash,
                    "char_len_e_b": len(d.rec_b.exact_text or ""),
                    "rapidfuzz_indel_ratio": d.indel_ratio,
                    "exact_shingle_jaccard": d.jaccard,
                    "direct_edge": d.direct_edge,
                    "excerpt_a": _truncate_excerpt(
                        d.rec_a.raw_text or "", max_excerpt_chars
                    ),
                    "excerpt_b": _truncate_excerpt(
                        d.rec_b.raw_text or "", max_excerpt_chars
                    ),
                    "reviewer_decision": "",
                    "reviewer_notes": "",
                }
            )

    if not rows:
        return pd.DataFrame(columns=list(MANDATORY_CLUSTER_REVIEW_COLUMNS))

    rows.sort(
        key=lambda r: (
            r["review_group"],
            r["duplicate_cluster_id"],
            r["record_id_a"],
            r["record_id_b"],
        )
    )
    random.Random(random_seed + 101).shuffle(rows)
    for order_idx, row in enumerate(rows, start=1):
        row["review_order"] = order_idx
    return pd.DataFrame(rows, columns=list(MANDATORY_CLUSTER_REVIEW_COLUMNS))


def _select_missed_review_pairs(
    missed_pairs: Sequence[_InterPairDetail],
) -> list[tuple[_InterPairDetail, str]]:
    if not missed_pairs:
        return []
    ordered = sorted(
        missed_pairs,
        key=lambda d: (
            -d.indel_ratio,
            d.var_a.cluster_id,
            d.var_a.exact_text_hash,
            d.var_b.cluster_id,
            d.var_b.exact_text_hash,
            d.var_a.record_id,
            d.var_b.record_id,
        ),
    )
    min_lengths = [min(d.var_a.len_e, d.var_b.len_e) for d in ordered]
    strata = _assign_length_tertile_strata(min_lengths, prefix="missed_len")
    if len(ordered) <= INTER_MISSED_MAX_REVIEW_PAIRS:
        return list(zip(ordered, strata, strict=True))

    buckets: dict[str, list[int]] = {}
    for idx, label in enumerate(strata):
        buckets.setdefault(label, []).append(idx)

    selected_indices: list[int] = []
    bucket_keys = sorted(buckets)
    cursor = {k: 0 for k in bucket_keys}
    while len(selected_indices) < INTER_MISSED_MAX_REVIEW_PAIRS:
        progressed = False
        for key in bucket_keys:
            pos = cursor[key]
            bucket = buckets[key]
            if pos < len(bucket):
                selected_indices.append(bucket[pos])
                cursor[key] = pos + 1
                progressed = True
                if len(selected_indices) >= INTER_MISSED_MAX_REVIEW_PAIRS:
                    break
        if not progressed:
            break
    return [(ordered[idx], strata[idx]) for idx in selected_indices]


def _select_lower_band_review_pairs(
    borderline_pairs: Sequence[_InterPairDetail],
    *,
    lower: float,
    tau_verify: float,
    random_seed: int,
) -> list[tuple[_InterPairDetail, str]]:
    if not borderline_pairs:
        return []
    ordered = sorted(
        borderline_pairs,
        key=lambda d: (
            -d.indel_ratio,
            d.var_a.cluster_id,
            d.var_a.exact_text_hash,
            d.var_b.cluster_id,
            d.var_b.exact_text_hash,
            d.var_a.record_id,
            d.var_b.record_id,
        ),
    )
    span = tau_verify - lower
    band_labels = ("borderline_band_low", "borderline_band_mid", "borderline_band_high")
    strata: list[str] = []
    for d in ordered:
        rel = (d.indel_ratio - lower) / span if span > 0.0 else 0.0
        tier = min(2, max(0, int(rel * 3.0)))
        strata.append(band_labels[tier])

    chosen_indices = _stratified_sample_indices(
        strata,
        max_samples=INTER_LOWER_BAND_MAX_REVIEW_PAIRS,
        seed=random_seed + 202,
    )
    return [(ordered[idx], strata[idx]) for idx in chosen_indices]


def _build_intercluster_review_df(
    missed_pairs: Sequence[_InterPairDetail],
    borderline_pairs: Sequence[_InterPairDetail],
    *,
    lower: float,
    tau_verify: float,
    random_seed: int,
    max_excerpt_chars: int,
) -> tuple[pd.DataFrame, dict[str, int]]:
    selected_missed = _select_missed_review_pairs(missed_pairs)
    selected_lower = _select_lower_band_review_pairs(
        borderline_pairs,
        lower=lower,
        tau_verify=tau_verify,
        random_seed=random_seed,
    )
    combined = selected_missed + selected_lower

    review_meta = {
        "eligible_missed_review_count": len(missed_pairs),
        "selected_missed_review_count": len(selected_missed),
        "unreviewed_missed_count": len(missed_pairs) - len(selected_missed),
        "eligible_lower_band_review_count": len(borderline_pairs),
        "selected_lower_band_review_count": len(selected_lower),
        "unreviewed_lower_band_count": len(borderline_pairs) - len(selected_lower),
    }

    if not combined:
        return pd.DataFrame(columns=list(INTERCLUSTER_REVIEW_COLUMNS)), review_meta

    rows = [
        {
            "stratum": stratum,
            "pair_key": d.pair_key,
            "duplicate_cluster_id_a": d.var_a.cluster_id,
            "duplicate_cluster_id_b": d.var_b.cluster_id,
            "record_id_a": d.var_a.record_id,
            "local_key_a": d.var_a.local_key,
            "dedup_source_variant_a": d.var_a.dedup_source_variant,
            "exact_text_hash_a": d.var_a.exact_text_hash,
            "char_len_e_a": d.var_a.len_e,
            "record_id_b": d.var_b.record_id,
            "local_key_b": d.var_b.local_key,
            "dedup_source_variant_b": d.var_b.dedup_source_variant,
            "exact_text_hash_b": d.var_b.exact_text_hash,
            "char_len_e_b": d.var_b.len_e,
            "rapidfuzz_indel_ratio": d.indel_ratio,
            "exact_shingle_jaccard": d.jaccard,
            "excerpt_a": _truncate_excerpt(d.var_a.raw_text, max_excerpt_chars),
            "excerpt_b": _truncate_excerpt(d.var_b.raw_text, max_excerpt_chars),
            "reviewer_decision": "",
            "reviewer_notes": "",
        }
        for d, stratum in combined
    ]
    rows.sort(
        key=lambda r: (
            r["pair_key"],
            r["record_id_a"],
            r["record_id_b"],
        )
    )
    random.Random(random_seed + 303).shuffle(rows)
    for order_idx, row in enumerate(rows, start=1):
        row["review_order"] = order_idx
    return pd.DataFrame(rows, columns=list(INTERCLUSTER_REVIEW_COLUMNS)), review_meta


def audit_deduplication(
    corpus: LoadedCorpus,
    config: AnalysisConfig,
) -> DedupAuditOutput:
    """Thực hiện kiểm toán nội cụm 100% và quét liên cụm cho Decision Gate 2 trong bộ nhớ."""
    (
        tau_verify,
        lsh_threshold,
        lower,
        shingle_size,
        strip_punctuation,
    ) = _validate_audit_inputs_and_thresholds(corpus, config)

    _, clusters, prep_counts = _prepare_and_validate_corpus(
        corpus,
        shingle_size=shingle_size,
        strip_punctuation=strip_punctuation,
    )

    (
        cluster_audit_df,
        mandatory_pairs,
        supplementary_exact2_pairs,
        total_intra_pairs,
        chaining_count,
        mandatory_cluster_count,
    ) = _audit_intra_clusters(
        clusters,
        tau_verify=tau_verify,
        mandatory_min_size=config.dedup_audit.mandatory_cluster_min_size,
    )

    variants, intercluster_cluster_count, empty_near_count, empty_shingle_count = (
        _build_inter_variants(clusters)
    )
    intercluster_variant_count = len(variants)

    cluster_var_counts: dict[int, int] = {}
    for var in variants:
        cluster_var_counts[var.cluster_idx] = (
            cluster_var_counts.get(var.cluster_idx, 0) + 1
        )
    within_cluster_variant_pairs = sum(
        (cnt * (cnt - 1)) // 2 for cnt in cluster_var_counts.values()
    )
    theoretical_inter_pairs = (
        intercluster_variant_count * (intercluster_variant_count - 1)
    ) // 2 - within_cluster_variant_pairs

    scan_mode = config.dedup_audit.inter_scan_mode
    enable_bound = config.dedup_audit.enable_indel_length_upper_bound
    if scan_mode == "exact_full":
        scanned_inter_pairs = theoretical_inter_pairs
        indel_pruned_pairs, computed_inter_pairs, borderline_list, missed_list = (
            _scan_intercluster_exact_full(
                variants,
                lower=lower,
                tau_verify=tau_verify,
                enable_bound=enable_bound,
            )
        )
    else:
        (
            scanned_inter_pairs,
            indel_pruned_pairs,
            computed_inter_pairs,
            borderline_list,
            missed_list,
        ) = _scan_intercluster_sampled(
            variants,
            theoretical_pairs=theoretical_inter_pairs,
            budget=DEFAULT_SAMPLED_INTER_PAIR_BUDGET,
            seed=config.sampling.random_seed,
            lower=lower,
            tau_verify=tau_verify,
            enable_bound=enable_bound,
        )

    assert indel_pruned_pairs + computed_inter_pairs == scanned_inter_pairs
    assert scanned_inter_pairs <= theoretical_inter_pairs
    assert intercluster_cluster_count <= intercluster_variant_count

    inter_coverage_ratio: float | None = (
        float(scanned_inter_pairs) / float(theoretical_inter_pairs)
        if theoretical_inter_pairs > 0
        else None
    )

    borderline_pairs_df = _inter_details_to_df(borderline_list)
    missed_candidates_df = _inter_details_to_df(missed_list)

    mandatory_review_df = _build_mandatory_clusters_review_df(
        mandatory_pairs,
        supplementary_exact2_pairs,
        random_seed=config.sampling.random_seed,
        manual_review_per_stratum=config.sampling.manual_review_per_stratum,
        max_excerpt_chars=config.sampling.max_manual_review_excerpt_chars,
    )
    intercluster_review_df, review_meta = _build_intercluster_review_df(
        missed_list,
        borderline_list,
        lower=lower,
        tau_verify=tau_verify,
        random_seed=config.sampling.random_seed,
        max_excerpt_chars=config.sampling.max_manual_review_excerpt_chars,
    )

    jaccard_measured_inter = sum(
        1 for d in borderline_list + missed_list if d.jaccard is not None
    )

    cluster_audit_df.attrs["dedup_audit_meta"] = {
        **prep_counts,
        "empty_near_text_variant_count": empty_near_count,
        "empty_shingle_variant_count": empty_shingle_count,
        "scanned_inter_pairs": scanned_inter_pairs,
        "jaccard_measured_inter_pairs": jaccard_measured_inter,
        **review_meta,
    }

    result = DedupAuditResult(
        tau_verify_from_phase02=tau_verify,
        lsh_threshold_from_phase02=lsh_threshold,
        review_lower_bound=lower,
        total_multi_clusters=len(cluster_audit_df),
        total_intra_cluster_pairs=total_intra_pairs,
        chaining_suspected_cluster_count=chaining_count,
        mandatory_review_cluster_count=mandatory_cluster_count,
        intercluster_variant_count=intercluster_variant_count,
        intercluster_cluster_count=intercluster_cluster_count,
        theoretical_inter_pairs=theoretical_inter_pairs,
        indel_pruned_pairs=indel_pruned_pairs,
        computed_inter_pairs=computed_inter_pairs,
        inter_scan_mode=scan_mode,
        inter_coverage_ratio=inter_coverage_ratio,
        lower_band_pair_count=len(borderline_pairs_df),
        suspected_missed_pair_count=len(missed_candidates_df),
    )

    return DedupAuditOutput(
        result=result,
        cluster_audit_df=cluster_audit_df,
        borderline_pairs_df=borderline_pairs_df,
        missed_candidates_df=missed_candidates_df,
        manual_review_tables={
            "dedup_mandatory_clusters": mandatory_review_df,
            "dedup_intercluster_review": intercluster_review_df,
        },
    )


def build_dedup_intercluster_summary_df(
    output: DedupAuditOutput,
    corpus: LoadedCorpus,
    config: AnalysisConfig,
) -> pd.DataFrame:
    """Dựng bảng tổng hợp công khai một dòng từ `DedupAuditOutput` (không quét lại cặp)."""
    res = output.result
    safe_p2 = corpus.summary_report.safe_config
    meta = output.cluster_audit_df.attrs.get("dedup_audit_meta", {})

    if "source_original_count" in meta:
        src_orig = int(meta["source_original_count"])
        src_edit = int(meta["source_edited_count"])
        src_none = int(meta["source_none_count"])
    else:
        src_orig = sum(
            1 for r in corpus.records if r.dedup_source_variant == "original"
        )
        src_edit = sum(1 for r in corpus.records if r.dedup_source_variant == "edited")
        src_none = sum(1 for r in corpus.records if r.dedup_source_variant == "none")

    scanned_pairs = int(
        meta.get(
            "scanned_inter_pairs", res.indel_pruned_pairs + res.computed_inter_pairs
        )
    )
    computed_ratio: float | None = (
        float(res.computed_inter_pairs) / float(res.theoretical_inter_pairs)
        if res.theoretical_inter_pairs > 0
        else None
    )

    if "jaccard_measured_inter_pairs" in meta:
        jaccard_measured = int(meta["jaccard_measured_inter_pairs"])
    else:
        jaccard_measured = int(
            output.borderline_pairs_df["exact_shingle_jaccard"].notna().sum()
            + output.missed_candidates_df["exact_shingle_jaccard"].notna().sum()
        )

    inter_rev_df = output.manual_review_tables.get("dedup_intercluster_review")
    if "selected_missed_review_count" in meta:
        eligible_missed = int(meta["eligible_missed_review_count"])
        selected_missed = int(meta["selected_missed_review_count"])
        unreviewed_missed = int(meta["unreviewed_missed_count"])
        eligible_lower = int(meta["eligible_lower_band_review_count"])
        selected_lower = int(meta["selected_lower_band_review_count"])
        unreviewed_lower = int(meta["unreviewed_lower_band_count"])
    elif (
        inter_rev_df is not None
        and not inter_rev_df.empty
        and "stratum" in inter_rev_df.columns
    ):
        selected_missed = int(
            inter_rev_df["stratum"].astype(str).str.startswith("missed_").sum()
        )
        selected_lower = int(
            inter_rev_df["stratum"].astype(str).str.startswith("borderline_").sum()
        )
        eligible_missed = res.suspected_missed_pair_count
        eligible_lower = res.lower_band_pair_count
        unreviewed_missed = eligible_missed - selected_missed
        unreviewed_lower = eligible_lower - selected_lower
    else:
        eligible_missed = res.suspected_missed_pair_count
        selected_missed = 0
        unreviewed_missed = eligible_missed
        eligible_lower = res.lower_band_pair_count
        selected_lower = 0
        unreviewed_lower = eligible_lower

    row = {
        "tau_verify_from_phase02": res.tau_verify_from_phase02,
        "lsh_threshold_from_phase02": res.lsh_threshold_from_phase02,
        "review_lower_bound": res.review_lower_bound,
        "shingle_size": safe_p2.shingle_size,
        "strip_punctuation_for_near_dedup": safe_p2.strip_punctuation_for_near_dedup,
        "inter_scan_mode": res.inter_scan_mode,
        "indel_length_upper_bound_enabled": config.dedup_audit.enable_indel_length_upper_bound,
        "total_records_input": len(corpus.records),
        "source_original_count": src_orig,
        "source_edited_count": src_edit,
        "source_none_count": src_none,
        "excluded_empty_exact_count": int(meta.get("excluded_empty_exact_count", 0)),
        "empty_near_text_variant_count": int(
            meta.get("empty_near_text_variant_count", 0)
        ),
        "empty_shingle_variant_count": int(meta.get("empty_shingle_variant_count", 0)),
        "total_multi_clusters": res.total_multi_clusters,
        "total_intra_cluster_pairs": res.total_intra_cluster_pairs,
        "chaining_suspected_cluster_count": res.chaining_suspected_cluster_count,
        "mandatory_review_cluster_count": res.mandatory_review_cluster_count,
        "intercluster_variant_count": res.intercluster_variant_count,
        "intercluster_cluster_count": res.intercluster_cluster_count,
        "theoretical_inter_pairs": res.theoretical_inter_pairs,
        "scanned_inter_pairs": scanned_pairs,
        "unscanned_inter_pairs": res.theoretical_inter_pairs - scanned_pairs,
        "indel_pruned_pairs": res.indel_pruned_pairs,
        "computed_inter_pairs": res.computed_inter_pairs,
        "inter_coverage_ratio": res.inter_coverage_ratio,
        "computed_inter_ratio": computed_ratio,
        "lower_band_pair_count": res.lower_band_pair_count,
        "suspected_missed_pair_count": res.suspected_missed_pair_count,
        "jaccard_measured_inter_pairs": jaccard_measured,
        "sampled_pair_budget": (
            DEFAULT_SAMPLED_INTER_PAIR_BUDGET
            if res.inter_scan_mode == "sampled"
            else None
        ),
        "sampling_seed": config.sampling.random_seed,
        "eligible_missed_review_count": eligible_missed,
        "selected_missed_review_count": selected_missed,
        "unreviewed_missed_count": unreviewed_missed,
        "eligible_lower_band_review_count": eligible_lower,
        "selected_lower_band_review_count": selected_lower,
        "unreviewed_lower_band_count": unreviewed_lower,
    }
    return pd.DataFrame([row], columns=list(INTERCLUSTER_SUMMARY_COLUMNS))
