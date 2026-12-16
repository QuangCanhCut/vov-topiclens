"""Phát hiện và gom cụm trùng lặp chính xác & gần đúng (Giai đoạn 02 — Bước 6).

Quy trình thuật toán:
  Chọn văn bản đại diện (`original` ưu tiên, fallback `edited`, không có thì `"none"`) ->
  Exact SHA-256 trên chuỗi `E = normalize_for_exact_match(...)` ->
  Chọn 1 đại diện `min(local_key)` cho mỗi nhóm exact ->
  Character Shingling Unicode NFC (`k = shingle_size`, mặc định 5) trên `N = normalize_for_near_match(...)` ->
  MinHash Signature & MinHash LSH (`datasketch`, seed tường minh) ->
  Xác minh cặp ứng viên bằng RapidFuzz (`fuzz.ratio(E_a, E_b, processor=None) / 100.0 >= near_dup_verify_ratio`) ->
  Union-Find (path compression + union by size, hỗ trợ bắc cầu) ->
  Gán `duplicate_cluster_id` tất định (`dup_0001`, `dup_0002`, ...) theo thứ tự `min(local_key)`.

Các bất biến bắt buộc:
- Không xóa, lọc hay thay đổi văn bản `raw` / `basic` hoặc các trường chỉ số/cờ Bước 5.
- N bản ghi hợp lệ vào -> N bản ghi ra theo đúng thứ tự đầu vào.
- Bản ghi `dedup_source_variant="none"` có `exact_text_hash=None`, luôn tách thành singleton
  (`duplicate_cluster_size=1`, `duplicate_match_type="unique"`).
- `duplicate_match_type` thống nhất ở cấp cụm (`unique`, `exact`, `near`).
- Không log hoặc đưa nội dung transcript, `title`, `local_key`, hash từng bản tin hay đường dẫn
  vào thông báo lỗi.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from datasketch import MinHash, MinHashLSH
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from rapidfuzz import fuzz

from vov_data_preprocessing.config import (
    DeduplicationConfig,
    NormalizationConfig,
    PreprocessingConfig,
)
from vov_data_preprocessing.docx_extractor import DocxKind
from vov_data_preprocessing.io_manifest import CompletionStatus
from vov_data_preprocessing.normalizer import (
    normalize_for_exact_match,
    normalize_for_near_match,
)
from vov_data_preprocessing.quality import (
    QualityAssessedRecord,
    QualityAssessmentResult,
    QualityDiagnostics,
)
from vov_data_preprocessing.schemas import (
    DedupSourceVariant,
    DedupSummary,
    DuplicateMatchType,
    FileVerificationState,
    QualityFlag,
    _validate_local_key,
    _validate_optional_sha256,
    make_record_id,
)

LOGGER = logging.getLogger(__name__)

_MINHASH_UPDATE_BATCH_SIZE: int = 4096
_HEX_SHA256_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")


class DeduplicationContractError(ValueError):
    """Lỗi vi phạm hợp đồng dữ liệu Bước 5 -> Bước 6 đã làm sạch (không lộ nội dung/đường dẫn)."""


class DeduplicationConfigError(ValueError):
    """Lỗi cấu hình hoặc khởi tạo MinHash/MinHashLSH không hợp lệ đã làm sạch."""


@dataclass(frozen=True)
class ClusterAssignment:
    """Kết quả gán cụm trùng lặp tất định cho một `local_key`."""

    duplicate_cluster_id: str
    duplicate_cluster_size: int
    duplicate_match_type: DuplicateMatchType
    dedup_source_variant: DedupSourceVariant
    exact_text_hash: str | None


class DeduplicatedRecord(QualityAssessedRecord):
    """Kết quả Bước 6 giữ nguyên toàn bộ trường Bước 5 và bổ sung 5 trường phân cụm trùng lặp."""

    dedup_source_variant: DedupSourceVariant
    exact_text_hash: str | None = None
    duplicate_cluster_id: str = Field(..., pattern=r"^dup_\d{4,}$")
    duplicate_cluster_size: int = Field(..., ge=1)
    duplicate_match_type: DuplicateMatchType

    @field_validator("exact_text_hash")
    @classmethod
    def _check_exact_text_hash(cls, value: str | None) -> str | None:
        return _validate_optional_sha256(value)

    @model_validator(mode="after")
    def _validate_dedup_invariants(self) -> DeduplicatedRecord:
        orig_measured = (
            self.original_effective_basic_text
            if self.original_effective_basic_text is not None
            else self.original_basic_text
        )
        edited_measured = (
            self.edited_effective_basic_text
            if self.edited_effective_basic_text is not None
            else self.edited_basic_text
        )
        orig_usable = bool(
            self.original_basic_text and self.original_basic_text.strip()
        ) and bool(orig_measured and orig_measured.strip())
        edited_usable = bool(
            self.edited_basic_text and self.edited_basic_text.strip()
        ) and bool(edited_measured and edited_measured.strip())

        if self.dedup_source_variant == "none":
            if (
                orig_usable
                or edited_usable
                or self.pair_alignment_category != "neither_usable"
            ):
                raise ValueError(
                    "dedup_source_variant='none' requires neither side to be usable."
                )
            if self.exact_text_hash is not None:
                raise ValueError(
                    "exact_text_hash must be None when dedup_source_variant is 'none'."
                )
            if (
                self.duplicate_cluster_size != 1
                or self.duplicate_match_type != "unique"
            ):
                raise ValueError(
                    "Records with dedup_source_variant='none' must be isolated singletons."
                )
        elif self.dedup_source_variant == "original":
            if not orig_usable or self.pair_alignment_category not in (
                "both_usable",
                "original_only",
            ):
                raise ValueError(
                    "dedup_source_variant='original' requires a usable original transcript."
                )
            if self.exact_text_hash is None:
                raise ValueError(
                    "exact_text_hash is required when dedup_source_variant is 'original'."
                )
        elif self.dedup_source_variant == "edited":
            if not edited_usable or self.pair_alignment_category != "edited_only":
                raise ValueError(
                    "dedup_source_variant='edited' requires an edited_only usable transcript."
                )
            if self.exact_text_hash is None:
                raise ValueError(
                    "exact_text_hash is required when dedup_source_variant is 'edited'."
                )

        if self.duplicate_cluster_size == 1 and self.duplicate_match_type != "unique":
            raise ValueError(
                "duplicate_match_type must be 'unique' when duplicate_cluster_size == 1."
            )
        if self.duplicate_cluster_size > 1 and self.duplicate_match_type == "unique":
            raise ValueError(
                "duplicate_match_type cannot be 'unique' when duplicate_cluster_size > 1."
            )
        return self


class DeduplicationDiagnostics(BaseModel):
    """Thống kê chẩn đoán thuật toán cấp lượt chạy (chỉ gồm số đếm an toàn)."""

    model_config = ConfigDict(extra="forbid")

    total_records: int = Field(default=0, ge=0)
    source_original_count: int = Field(default=0, ge=0)
    source_edited_count: int = Field(default=0, ge=0)
    source_none_count: int = Field(default=0, ge=0)
    unique_exact_hashes_count: int = Field(default=0, ge=0)
    pre_near_exact_multi_groups_count: int = Field(default=0, ge=0)
    pre_near_records_in_exact_groups: int = Field(default=0, ge=0)
    lsh_indexed_representatives: int = Field(default=0, ge=0)
    lsh_skipped_empty_near_text: int = Field(default=0, ge=0)
    lsh_skipped_too_short_representatives: int = Field(default=0, ge=0)
    lsh_candidate_pairs_verified: int = Field(default=0, ge=0)
    near_pairs_accepted: int = Field(default=0, ge=0)
    near_pairs_rejected: int = Field(default=0, ge=0)
    near_union_merges: int = Field(default=0, ge=0)
    max_cluster_size: int = Field(default=0, ge=0)
    is_trial_run: bool = False
    skip_sha256_used: bool = False

    @model_validator(mode="after")
    def _validate_diagnostics(self) -> DeduplicationDiagnostics:
        if (
            self.source_original_count
            + self.source_edited_count
            + self.source_none_count
            != self.total_records
        ):
            raise ValueError(
                "Sum of source counts (original + edited + none) must equal total_records."
            )
        if (
            self.lsh_indexed_representatives
            + self.lsh_skipped_empty_near_text
            + self.lsh_skipped_too_short_representatives
            != self.unique_exact_hashes_count
        ):
            raise ValueError(
                "Sum of indexed and skipped LSH representatives must equal unique_exact_hashes_count."
            )
        if (
            self.near_pairs_accepted + self.near_pairs_rejected
            != self.lsh_candidate_pairs_verified
        ):
            raise ValueError(
                "near_pairs_accepted + near_pairs_rejected must equal lsh_candidate_pairs_verified."
            )
        if self.near_union_merges > self.near_pairs_accepted:
            raise ValueError("near_union_merges cannot exceed near_pairs_accepted.")
        if self.total_records == 0 and self.max_cluster_size != 0:
            raise ValueError("max_cluster_size must be 0 when total_records is 0.")
        if self.total_records > 0 and not (
            1 <= self.max_cluster_size <= self.total_records
        ):
            raise ValueError(
                "max_cluster_size must be within [1, total_records] when total_records > 0."
            )
        return self


class DeduplicationResult(BaseModel):
    """Kết quả đầy đủ của Bước 6 cho toàn bộ một lượt từ `QualityAssessmentResult`."""

    model_config = ConfigDict(extra="forbid")

    manifest_status: Literal["ok", "incomplete"]
    manifest_completion_status: CompletionStatus
    is_trial_run: bool
    skip_sha256_used: bool
    is_official_eligible: bool
    requires_reverification: bool
    source_manifest_sha256: str | None = None
    records: list[DeduplicatedRecord] = Field(default_factory=list)
    summary: DedupSummary
    diagnostics: DeduplicationDiagnostics
    quality_diagnostics: QualityDiagnostics


def _copy_file_state(file_state: FileVerificationState) -> FileVerificationState:
    return FileVerificationState(**file_state.model_dump())


def _require_non_bool_int(value: Any, *, name: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DeduplicationConfigError(f"{name} must be an integer >= {minimum}.")
    if value < minimum:
        raise DeduplicationConfigError(f"{name} must be >= {minimum}, got {value}.")
    return value


def _require_finite_prob(
    value: Any,
    *,
    name: str,
    allow_zero: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DeduplicationConfigError(f"{name} must be a finite float in (0, 1].")
    number = float(value)
    if not math.isfinite(number):
        raise DeduplicationConfigError(f"{name} must be a finite float.")
    if allow_zero:
        if not (0.0 <= number <= 1.0):
            raise DeduplicationConfigError(f"{name} must be in [0, 1], got {number}.")
    elif not (0.0 < number <= 1.0):
        raise DeduplicationConfigError(f"{name} must be in (0, 1], got {number}.")
    return number


def _validate_lsh_and_minhash_config(
    *,
    shingle_size: int,
    num_perm: int,
    lsh_threshold: float,
    verify_ratio: float | None = None,
    seed: int = 42,
) -> MinHashLSH:
    """Kiểm định cấu hình MinHash/LSH và khởi tạo chỉ mục bộ nhớ (không nuốt lỗi cấu hình)."""
    _require_non_bool_int(shingle_size, name="shingle_size", minimum=1)
    valid_num_perm = _require_non_bool_int(num_perm, name="num_perm", minimum=1)
    valid_seed = _require_non_bool_int(seed, name="seed", minimum=0)
    valid_threshold = _require_finite_prob(
        lsh_threshold,
        name="near_dup_lsh_threshold",
    )
    if verify_ratio is not None:
        _require_finite_prob(verify_ratio, name="near_dup_verify_ratio")

    try:
        MinHash(num_perm=valid_num_perm, seed=valid_seed)
    except (ValueError, TypeError) as exc:
        raise DeduplicationConfigError(
            f"Invalid MinHash configuration (num_perm={valid_num_perm}, seed={valid_seed}): {exc}"
        ) from None

    try:
        lsh = MinHashLSH(threshold=valid_threshold, num_perm=valid_num_perm)
    except (ValueError, TypeError) as exc:
        raise DeduplicationConfigError(
            "Infeasible MinHashLSH configuration "
            f"(threshold={valid_threshold}, num_perm={valid_num_perm}): {exc}"
        ) from None

    return lsh


def _resolve_and_validate_side(
    *,
    kind: DocxKind,
    file_state: FileVerificationState,
    raw_text: str | None,
    basic_text: str | None,
    effective_basic_text: str | None,
    line_number: int,
) -> tuple[bool, str | None]:
    if file_state.extraction_succeeded is True:
        if not file_state.file_exists or raw_text is None or basic_text is None:
            LOGGER.warning(
                "Step 6 contract violation at line %d (%s): inconsistent extracted state.",
                line_number,
                kind,
            )
            raise DeduplicationContractError(
                f"Line {line_number} ({kind}): extraction_succeeded=True requires file_exists=True and non-None raw/basic texts."
            )
        measured_text = (
            effective_basic_text if effective_basic_text is not None else basic_text
        )
        usable = bool(basic_text.strip()) and bool(measured_text.strip())
        return usable, measured_text if usable else None

    if (
        raw_text is not None
        or basic_text is not None
        or effective_basic_text is not None
    ):
        LOGGER.warning(
            "Step 6 contract violation at line %d (%s): non-None text when extraction_succeeded is not True.",
            line_number,
            kind,
        )
        raise DeduplicationContractError(
            f"Line {line_number} ({kind}): text fields must be None when extraction_succeeded is not True."
        )
    return False, None


def select_dedup_source(
    record: QualityAssessedRecord,
) -> tuple[DedupSourceVariant, str | None]:
    """Chọn văn bản đại diện cho một bản ghi Bước 5: ưu tiên `original`, fallback `edited`, không có -> `none`."""
    if not isinstance(record, QualityAssessedRecord):
        raise TypeError("record must be a QualityAssessedRecord.")

    try:
        _validate_local_key(record.local_key)
        expected_id = make_record_id(record.local_key)
    except ValueError as exc:
        raise DeduplicationContractError(
            f"Line {record.line_number}: invalid local_key contract."
        ) from exc

    if record.record_id != expected_id:
        raise DeduplicationContractError(
            f"Line {record.line_number}: record_id does not match make_record_id(local_key)."
        )
    if record.audio_file.extraction_succeeded is not None:
        raise DeduplicationContractError(
            f"Line {record.line_number}: audio_file.extraction_succeeded must be None."
        )

    orig_usable, orig_measured = _resolve_and_validate_side(
        kind="original",
        file_state=record.original_file,
        raw_text=record.original_raw_text,
        basic_text=record.original_basic_text,
        effective_basic_text=record.original_effective_basic_text,
        line_number=record.line_number,
    )
    edited_usable, edited_measured = _resolve_and_validate_side(
        kind="edited",
        file_state=record.edited_file,
        raw_text=record.edited_raw_text,
        basic_text=record.edited_basic_text,
        effective_basic_text=record.edited_effective_basic_text,
        line_number=record.line_number,
    )

    if orig_usable and edited_usable:
        expected_category = "both_usable"
        expected_paired = True
    elif orig_usable:
        expected_category = "original_only"
        expected_paired = False
    elif edited_usable:
        expected_category = "edited_only"
        expected_paired = False
    else:
        expected_category = "neither_usable"
        expected_paired = False

    if (
        record.pair_alignment_category != expected_category
        or record.has_paired_transcripts != expected_paired
    ):
        LOGGER.warning(
            "Step 6 contract violation at line %d: alignment category/paired flag mismatch.",
            record.line_number,
        )
        raise DeduplicationContractError(
            f"Line {record.line_number}: pair_alignment_category or has_paired_transcripts is inconsistent with transcript usability."
        )

    if expected_category in ("both_usable", "original_only"):
        return "original", orig_measured
    if expected_category == "edited_only":
        return "edited", edited_measured
    return "none", None


def compute_exact_text_hash(normalized_exact_text: str) -> str:
    """Tính mã băm SHA-256 (64 ký tự hex chữ thường) cho chuỗi exact non-empty."""
    if not isinstance(normalized_exact_text, str):
        raise TypeError("normalized_exact_text must be a str.")
    if not normalized_exact_text.strip():
        raise ValueError("normalized_exact_text must be a non-empty string.")
    return hashlib.sha256(normalized_exact_text.encode("utf-8")).hexdigest()


def compute_exact_hash(normalized_exact_text: str) -> str:
    """Alias chuẩn theo tên tham khảo Step 6 cho `compute_exact_text_hash`."""
    return compute_exact_text_hash(normalized_exact_text)


def make_shingles(text: str, shingle_size: int) -> set[str]:
    """Sinh tập shingle theo cửa sổ trượt `shingle_size` code point Unicode (không dùng multiset)."""
    if not isinstance(text, str):
        raise TypeError("text must be a str.")
    k = _require_non_bool_int(shingle_size, name="shingle_size", minimum=1)
    if not text or len(text) < k:
        return set()
    return {text[idx : idx + k] for idx in range(len(text) - k + 1)}


def build_minhash(
    shingles: Iterable[str],
    *,
    num_perm: int,
    seed: int,
) -> MinHash:
    """Tạo chữ ký `datasketch.MinHash` tất định từ tập shingle không rỗng."""
    valid_num_perm = _require_non_bool_int(num_perm, name="num_perm", minimum=1)
    valid_seed = _require_non_bool_int(seed, name="seed", minimum=0)

    unique_shingles: set[str] = set()
    for item in shingles:
        if not isinstance(item, str):
            raise TypeError("Every shingle must be a str.")
        unique_shingles.add(item)

    if not unique_shingles:
        raise ValueError("Cannot build MinHash from an empty shingle set.")

    ordered = sorted(unique_shingles)
    try:
        minhash = MinHash(num_perm=valid_num_perm, seed=valid_seed)
    except (ValueError, TypeError) as exc:
        raise DeduplicationConfigError(
            f"Invalid MinHash configuration (num_perm={valid_num_perm}, seed={valid_seed}): {exc}"
        ) from None

    for start in range(0, len(ordered), _MINHASH_UPDATE_BATCH_SIZE):
        chunk = [
            shingle.encode("utf-8")
            for shingle in ordered[start : start + _MINHASH_UPDATE_BATCH_SIZE]
        ]
        minhash.update_batch(chunk)

    return minhash


def iter_candidate_pairs(
    representatives: Sequence[tuple[str, str]],
    *,
    shingle_size: int,
    num_perm: int,
    lsh_threshold: float,
    seed: int = 42,
    stats: dict[str, int] | None = None,
) -> Iterator[tuple[str, str]]:
    """Duyệt các cặp ứng viên `(min_key, max_key)` từ MinHash LSH theo thứ tự tất định."""
    lsh = _validate_lsh_and_minhash_config(
        shingle_size=shingle_size,
        num_perm=num_perm,
        lsh_threshold=lsh_threshold,
        seed=seed,
    )

    if stats is not None:
        stats["indexed"] = 0
        stats["skipped_empty_near_text"] = 0
        stats["skipped_too_short"] = 0

    seen_rep_keys: set[str] = set()
    normalized_reps: list[tuple[str, str]] = []
    for rep_key, near_text in representatives:
        if not isinstance(rep_key, str) or not isinstance(near_text, str):
            raise TypeError("Each representative must be a (str, str) tuple.")
        if rep_key in seen_rep_keys:
            raise DeduplicationContractError(
                "Duplicate representative key supplied to iter_candidate_pairs."
            )
        seen_rep_keys.add(rep_key)
        normalized_reps.append((rep_key, near_text))

    normalized_reps.sort(key=lambda item: item[0])

    def _generate() -> Iterator[tuple[str, str]]:
        for rep_key, near_text in normalized_reps:
            if not near_text:
                if stats is not None:
                    stats["skipped_empty_near_text"] += 1
                continue
            if len(near_text) < shingle_size:
                if stats is not None:
                    stats["skipped_too_short"] += 1
                continue

            shingles = make_shingles(near_text, shingle_size)
            minhash = build_minhash(shingles, num_perm=num_perm, seed=seed)

            raw_matches = lsh.query(minhash)
            for match_key in sorted(set(raw_matches)):
                if match_key == rep_key:
                    continue
                pair = (
                    (rep_key, match_key)
                    if rep_key < match_key
                    else (match_key, rep_key)
                )
                yield pair

            lsh.insert(rep_key, minhash)
            if stats is not None:
                stats["indexed"] += 1

    return _generate()


def verify_near_pair(
    exact_text_a: str,
    exact_text_b: str,
    *,
    verify_ratio: float,
) -> tuple[bool, float]:
    """Xác minh cặp ứng viên trên chuỗi `E` (giữ dấu câu) bằng `fuzz.ratio / 100.0 >= verify_ratio`."""
    if not isinstance(exact_text_a, str) or not isinstance(exact_text_b, str):
        raise TypeError("exact_text_a and exact_text_b must be str.")
    threshold = _require_finite_prob(verify_ratio, name="near_dup_verify_ratio")
    score = float(fuzz.ratio(exact_text_a, exact_text_b, processor=None)) / 100.0
    return score >= threshold, score


class UnionFind:
    """Cấu trúc Union-Find (Disjoint Set Union) hỗ trợ path compression và union by size."""

    def __init__(self, items: Iterable[str] = ()) -> None:
        self._parent: dict[str, str] = {}
        self._size: dict[str, int] = {}
        for item in items:
            self.add(item)

    def add(self, item: str) -> None:
        """Thêm phần tử mới nếu chưa tồn tại trong cấu trúc."""
        if item not in self._parent:
            self._parent[item] = item
            self._size[item] = 1

    def find(self, item: str) -> str:
        """Tìm đại diện gốc của `item` kèm path compression (dạng lặp)."""
        if item not in self._parent:
            raise KeyError("Unknown UnionFind item at index lookup.")
        root = item
        while self._parent[root] != root:
            root = self._parent[root]
        curr = item
        while curr != root:
            parent = self._parent[curr]
            self._parent[curr] = root
            curr = parent
        return root

    def union(self, item_a: str, item_b: str) -> bool:
        """Hợp nhất hai tập chứa `item_a` và `item_b`; trả về `True` nếu làm giảm số cụm."""
        root_a = self.find(item_a)
        root_b = self.find(item_b)
        if root_a == root_b:
            return False
        if self._size[root_a] < self._size[root_b]:
            root_a, root_b = root_b, root_a
        self._parent[root_b] = root_a
        self._size[root_a] += self._size[root_b]
        return True

    def connected(self, item_a: str, item_b: str) -> bool:
        """Kiểm tra hai phần tử có thuộc cùng một thành phần liên thông hay không."""
        return self.find(item_a) == self.find(item_b)

    def components(self) -> list[list[str]]:
        """Trả về các thành phần liên thông đã sắp mỗi cụm và sắp toàn bộ theo `min(item)`."""
        grouped: dict[str, list[str]] = {}
        for item in self._parent:
            root = self.find(item)
            grouped.setdefault(root, []).append(item)

        sorted_groups = [sorted(members) for members in grouped.values()]
        sorted_groups.sort(key=lambda members: members[0])
        return sorted_groups


def assign_clusters(
    all_keys: Sequence[str],
    *,
    source_variant_by_key: Mapping[str, DedupSourceVariant],
    exact_hash_by_key: Mapping[str, str | None],
    exact_text_by_key: Mapping[str, str],
    candidate_pairs: Iterable[tuple[str, str]],
    verify_ratio: float,
) -> tuple[dict[str, ClusterAssignment], DedupSummary, dict[str, int]]:
    """Hợp nhất cạnh exact + near qua Union-Find, gán ID tất định và tạo `DedupSummary`."""
    threshold = _require_finite_prob(verify_ratio, name="near_dup_verify_ratio")

    seen_keys: set[str] = set()
    for key in all_keys:
        if key in seen_keys:
            raise DeduplicationContractError("Duplicate local_key in assign_clusters.")
        if key not in source_variant_by_key or key not in exact_hash_by_key:
            raise DeduplicationContractError(
                "Missing source_variant or exact_hash mapping for record key."
            )
        seen_keys.add(key)

    uf = UnionFind(all_keys)

    exact_groups: dict[str, list[str]] = {}
    empty_or_unusable = 0
    for key in all_keys:
        source_variant = source_variant_by_key[key]
        exact_hash = exact_hash_by_key[key]
        if source_variant == "none" or exact_hash is None:
            if source_variant != "none" or exact_hash is not None:
                raise DeduplicationContractError(
                    "Inconsistent source_variant and exact_hash for unusable record."
                )
            empty_or_unusable += 1
            continue
        if key not in exact_text_by_key:
            raise DeduplicationContractError(
                "Missing exact_text for usable record key."
            )
        exact_groups.setdefault(exact_hash, []).append(key)

    pre_near_exact_multi_groups = 0
    pre_near_records_in_exact_groups = 0
    for exact_hash, members in exact_groups.items():
        ordered_members = sorted(members)
        anchor = ordered_members[0]
        anchor_text = exact_text_by_key[anchor]
        if len(ordered_members) > 1:
            pre_near_exact_multi_groups += 1
            pre_near_records_in_exact_groups += len(ordered_members)
        for member in ordered_members[1:]:
            if exact_text_by_key[member] != anchor_text:
                raise DeduplicationContractError(
                    "Exact hash collision or inconsistent normalized exact text detected."
                )
            uf.union(anchor, member)

    seen_candidate_pairs: set[tuple[str, str]] = set()
    verified_count = 0
    accepted_count = 0
    rejected_count = 0
    union_merges = 0
    for raw_a, raw_b in candidate_pairs:
        if raw_a == raw_b:
            continue
        if raw_a not in seen_keys or raw_b not in seen_keys:
            raise DeduplicationContractError(
                "Candidate pair references unknown local_key."
            )
        pair = (raw_a, raw_b) if raw_a < raw_b else (raw_b, raw_a)
        if pair in seen_candidate_pairs:
            continue
        seen_candidate_pairs.add(pair)

        key_a, key_b = pair
        hash_a = exact_hash_by_key[key_a]
        hash_b = exact_hash_by_key[key_b]
        if hash_a is None or hash_b is None:
            raise DeduplicationContractError(
                "Candidate pair cannot contain an unusable ('none') record."
            )
        if hash_a == hash_b:
            continue

        verified_count += 1
        passed, _ = verify_near_pair(
            exact_text_by_key[key_a],
            exact_text_by_key[key_b],
            verify_ratio=threshold,
        )
        if passed:
            accepted_count += 1
            if uf.union(key_a, key_b):
                union_merges += 1
        else:
            rejected_count += 1

    components = uf.components()
    assignments: dict[str, ClusterAssignment] = {}
    singleton_clusters = 0
    exact_clusters = 0
    near_clusters = 0
    records_in_multi_clusters = 0
    size_counts: dict[int, int] = {}
    max_cluster_size = 0

    for cluster_idx, members in enumerate(components, start=1):
        cluster_id = f"dup_{cluster_idx:04d}"
        cluster_size = len(members)
        max_cluster_size = max(max_cluster_size, cluster_size)
        size_counts[cluster_size] = size_counts.get(cluster_size, 0) + 1

        if cluster_size == 1:
            match_type: DuplicateMatchType = "unique"
            singleton_clusters += 1
        else:
            records_in_multi_clusters += cluster_size
            member_hashes: set[str] = set()
            for member in members:
                member_hash = exact_hash_by_key[member]
                if member_hash is None:
                    raise DeduplicationContractError(
                        "Unusable record with exact_text_hash=None cannot join a multi-record cluster."
                    )
                member_hashes.add(member_hash)
            if len(member_hashes) == 1:
                match_type = "exact"
                exact_clusters += 1
            else:
                match_type = "near"
                near_clusters += 1

        for member in members:
            assignments[member] = ClusterAssignment(
                duplicate_cluster_id=cluster_id,
                duplicate_cluster_size=cluster_size,
                duplicate_match_type=match_type,
                dedup_source_variant=source_variant_by_key[member],
                exact_text_hash=exact_hash_by_key[member],
            )

    histogram = {
        str(size): size_counts[size]
        for size in sorted(size_counts)
        if size_counts[size] > 0
    }
    summary = DedupSummary(
        total_clusters=len(components),
        singleton_clusters=singleton_clusters,
        exact_clusters=exact_clusters,
        near_clusters=near_clusters,
        records_in_multi_clusters=records_in_multi_clusters,
        empty_or_unusable_records=empty_or_unusable,
        cluster_size_histogram=histogram,
    )

    _verify_post_cluster_invariants(
        all_keys=all_keys,
        assignments=assignments,
        summary=summary,
        exact_hash_by_key=exact_hash_by_key,
    )

    stats = {
        "unique_exact_hashes_count": len(exact_groups),
        "pre_near_exact_multi_groups_count": pre_near_exact_multi_groups,
        "pre_near_records_in_exact_groups": pre_near_records_in_exact_groups,
        "lsh_candidate_pairs_verified": verified_count,
        "near_pairs_accepted": accepted_count,
        "near_pairs_rejected": rejected_count,
        "near_union_merges": union_merges,
        "max_cluster_size": max_cluster_size,
    }
    return assignments, summary, stats


def _verify_post_cluster_invariants(
    *,
    all_keys: Sequence[str],
    assignments: Mapping[str, ClusterAssignment],
    summary: DedupSummary,
    exact_hash_by_key: Mapping[str, str | None],
) -> None:
    total_records = len(all_keys)
    hist_cluster_sum = sum(summary.cluster_size_histogram.values())
    hist_record_sum = sum(
        int(size_str) * count
        for size_str, count in summary.cluster_size_histogram.items()
    )
    if hist_cluster_sum != summary.total_clusters:
        raise DeduplicationContractError(
            "DedupSummary histogram cluster total mismatch."
        )
    if hist_record_sum != total_records:
        raise DeduplicationContractError(
            "DedupSummary histogram weighted record sum mismatch."
        )
    if (
        summary.singleton_clusters + summary.exact_clusters + summary.near_clusters
        != summary.total_clusters
    ):
        raise DeduplicationContractError("DedupSummary cluster count sum mismatch.")
    if summary.singleton_clusters + summary.records_in_multi_clusters != total_records:
        raise DeduplicationContractError("DedupSummary record count sum mismatch.")

    members_by_cluster: dict[str, list[str]] = {}
    cluster_by_hash: dict[str, str] = {}
    for key in all_keys:
        assignment = assignments[key]
        members_by_cluster.setdefault(assignment.duplicate_cluster_id, []).append(key)
        exact_hash = exact_hash_by_key[key]
        if exact_hash is None:
            if (
                assignment.dedup_source_variant != "none"
                or assignment.duplicate_cluster_size != 1
                or assignment.duplicate_match_type != "unique"
            ):
                raise DeduplicationContractError(
                    "Record with exact_text_hash=None must remain an isolated unique singleton."
                )
        else:
            existing_cluster = cluster_by_hash.get(exact_hash)
            if existing_cluster is None:
                cluster_by_hash[exact_hash] = assignment.duplicate_cluster_id
            elif existing_cluster != assignment.duplicate_cluster_id:
                raise DeduplicationContractError(
                    "Records sharing the same exact_text_hash were placed in different clusters."
                )

    for cluster_id, members in members_by_cluster.items():
        actual_size = len(members)
        for member in members:
            if assignments[member].duplicate_cluster_size != actual_size:
                raise DeduplicationContractError(
                    f"Declared cluster size mismatch for {cluster_id}."
                )


def _select_exact_representatives(
    ordered_keys: Sequence[str],
    *,
    exact_hash_by_key: Mapping[str, str | None],
    selected_text_by_key: Mapping[str, str],
    strip_punctuation: bool,
) -> list[tuple[str, str]]:
    """Chọn đúng 1 đại diện (`min(local_key)`) cho mỗi `exact_text_hash` hợp lệ."""
    rep_key_by_hash: dict[str, str] = {}
    for key in ordered_keys:
        exact_hash = exact_hash_by_key[key]
        if exact_hash is None:
            continue
        existing = rep_key_by_hash.get(exact_hash)
        if existing is None or key < existing:
            rep_key_by_hash[exact_hash] = key

    representatives: list[tuple[str, str]] = []
    for rep_key in sorted(rep_key_by_hash.values()):
        near_text = normalize_for_near_match(
            selected_text_by_key[rep_key],
            strip_punctuation=strip_punctuation,
        )
        assert near_text is not None
        representatives.append((rep_key, near_text))
    return representatives


def assign_duplicate_clusters(
    records_texts: list[tuple[str, str | None, str | None]],
    *,
    dedup_cfg: DeduplicationConfig,
    norm_cfg: NormalizationConfig,
    seed: int = 42,
) -> dict[str, ClusterAssignment]:
    """Gom cụm trùng lặp chính xác/gần đúng và gán `duplicate_cluster_id` bất biến theo thứ tự input."""
    if not isinstance(dedup_cfg, DeduplicationConfig):
        raise TypeError("dedup_cfg must be a DeduplicationConfig.")
    if not isinstance(norm_cfg, NormalizationConfig):
        raise TypeError("norm_cfg must be a NormalizationConfig.")

    _validate_lsh_and_minhash_config(
        shingle_size=dedup_cfg.shingle_size,
        num_perm=dedup_cfg.num_perm,
        lsh_threshold=dedup_cfg.near_dup_lsh_threshold,
        verify_ratio=dedup_cfg.near_dup_verify_ratio,
        seed=seed,
    )

    all_keys: list[str] = []
    seen_keys: set[str] = set()
    source_variant_by_key: dict[str, DedupSourceVariant] = {}
    exact_hash_by_key: dict[str, str | None] = {}
    exact_text_by_key: dict[str, str] = {}
    selected_text_by_key: dict[str, str] = {}

    for idx, item in enumerate(records_texts, start=1):
        local_key, original_text, edited_text = item
        try:
            _validate_local_key(local_key)
        except ValueError as exc:
            raise DeduplicationContractError(
                f"Item {idx}: invalid local_key contract."
            ) from exc
        if local_key in seen_keys:
            raise DeduplicationContractError(
                f"Duplicate local_key encountered at item {idx}."
            )
        seen_keys.add(local_key)
        all_keys.append(local_key)

        chosen_variant: DedupSourceVariant = "none"
        chosen_text: str | None = None
        chosen_exact: str | None = None
        for candidate_variant, candidate_text in (
            ("original", original_text),
            ("edited", edited_text),
        ):
            if candidate_text is not None:
                exact_candidate = normalize_for_exact_match(candidate_text)
                if exact_candidate is not None and exact_candidate.strip():
                    chosen_variant = candidate_variant  # type: ignore[assignment]
                    chosen_text = candidate_text
                    chosen_exact = exact_candidate
                    break

        source_variant_by_key[local_key] = chosen_variant
        if chosen_variant == "none" or chosen_text is None or chosen_exact is None:
            exact_hash_by_key[local_key] = None
        else:
            exact_hash_by_key[local_key] = compute_exact_text_hash(chosen_exact)
            exact_text_by_key[local_key] = chosen_exact
            selected_text_by_key[local_key] = chosen_text

    representatives = _select_exact_representatives(
        all_keys,
        exact_hash_by_key=exact_hash_by_key,
        selected_text_by_key=selected_text_by_key,
        strip_punctuation=norm_cfg.strip_punctuation_for_near_dedup,
    )
    candidate_pairs = iter_candidate_pairs(
        representatives,
        shingle_size=dedup_cfg.shingle_size,
        num_perm=dedup_cfg.num_perm,
        lsh_threshold=dedup_cfg.near_dup_lsh_threshold,
        seed=seed,
    )
    assignments, _, _ = assign_clusters(
        all_keys,
        source_variant_by_key=source_variant_by_key,
        exact_hash_by_key=exact_hash_by_key,
        exact_text_by_key=exact_text_by_key,
        candidate_pairs=candidate_pairs,
        verify_ratio=dedup_cfg.near_dup_verify_ratio,
    )
    return assignments


def deduplicate_records(
    records: Iterable[QualityAssessedRecord],
    config: PreprocessingConfig,
    *,
    is_trial_run: bool | None = None,
    skip_sha256_used: bool | None = None,
) -> tuple[list[DeduplicatedRecord], DedupSummary, DeduplicationDiagnostics]:
    """Thực thi Bước 6 trên chuỗi `QualityAssessedRecord`, bảo toàn thứ tự và toàn bộ trường Bước 5."""
    if not isinstance(config, PreprocessingConfig):
        raise TypeError("config must be a PreprocessingConfig.")

    dedup_cfg = config.deduplication
    norm_cfg = config.normalization
    _validate_lsh_and_minhash_config(
        shingle_size=dedup_cfg.shingle_size,
        num_perm=dedup_cfg.num_perm,
        lsh_threshold=dedup_cfg.near_dup_lsh_threshold,
        verify_ratio=dedup_cfg.near_dup_verify_ratio,
        seed=config.seed,
    )

    materialized: list[QualityAssessedRecord] = []
    seen_keys: dict[str, int] = {}
    all_keys: list[str] = []
    source_variant_by_key: dict[str, DedupSourceVariant] = {}
    exact_hash_by_key: dict[str, str | None] = {}
    exact_text_by_key: dict[str, str] = {}
    selected_text_by_key: dict[str, str] = {}

    source_original_count = 0
    source_edited_count = 0
    source_none_count = 0

    for record in records:
        if not isinstance(record, QualityAssessedRecord):
            raise TypeError("Every item in records must be a QualityAssessedRecord.")
        first_line = seen_keys.get(record.local_key)
        if first_line is not None:
            LOGGER.warning(
                "Duplicate local_key encountered at line %d (first seen at line %d).",
                record.line_number,
                first_line,
            )
            raise DeduplicationContractError(
                f"Duplicate local_key at line {record.line_number} (first seen at line {first_line})."
            )
        seen_keys[record.local_key] = record.line_number
        materialized.append(record)
        all_keys.append(record.local_key)

        variant, selected_text = select_dedup_source(record)
        source_variant_by_key[record.local_key] = variant
        if variant == "none":
            source_none_count += 1
            exact_hash_by_key[record.local_key] = None
            continue

        if variant == "original":
            source_original_count += 1
        else:
            source_edited_count += 1

        assert selected_text is not None
        exact_text = normalize_for_exact_match(selected_text)
        if exact_text is None or not exact_text.strip():
            raise DeduplicationContractError(
                f"Line {record.line_number}: usable transcript normalized to empty exact text."
            )
        exact_hash_by_key[record.local_key] = compute_exact_text_hash(exact_text)
        exact_text_by_key[record.local_key] = exact_text
        selected_text_by_key[record.local_key] = selected_text

    representatives = _select_exact_representatives(
        all_keys,
        exact_hash_by_key=exact_hash_by_key,
        selected_text_by_key=selected_text_by_key,
        strip_punctuation=norm_cfg.strip_punctuation_for_near_dedup,
    )
    lsh_stats: dict[str, int] = {}
    candidate_pairs = iter_candidate_pairs(
        representatives,
        shingle_size=dedup_cfg.shingle_size,
        num_perm=dedup_cfg.num_perm,
        lsh_threshold=dedup_cfg.near_dup_lsh_threshold,
        seed=config.seed,
        stats=lsh_stats,
    )
    assignments, summary, cluster_stats = assign_clusters(
        all_keys,
        source_variant_by_key=source_variant_by_key,
        exact_hash_by_key=exact_hash_by_key,
        exact_text_by_key=exact_text_by_key,
        candidate_pairs=candidate_pairs,
        verify_ratio=dedup_cfg.near_dup_verify_ratio,
    )

    dedup_records: list[DeduplicatedRecord] = []
    for record in materialized:
        assignment = assignments[record.local_key]
        dedup_records.append(
            DeduplicatedRecord(
                line_number=record.line_number,
                local_key=record.local_key,
                record_id=record.record_id,
                title_raw=record.title_raw,
                title_normalized=record.title_normalized,
                existing_category=record.existing_category,
                existing_category_reason=record.existing_category_reason,
                original_file=_copy_file_state(record.original_file),
                edited_file=_copy_file_state(record.edited_file),
                audio_file=_copy_file_state(record.audio_file),
                original_raw_text=record.original_raw_text,
                original_basic_text=record.original_basic_text,
                original_effective_basic_text=record.original_effective_basic_text,
                edited_raw_text=record.edited_raw_text,
                edited_basic_text=record.edited_basic_text,
                edited_effective_basic_text=record.edited_effective_basic_text,
                original_outcome=record.original_outcome,
                edited_outcome=record.edited_outcome,
                original_skip_reason=record.original_skip_reason,
                edited_skip_reason=record.edited_skip_reason,
                char_count_original=record.char_count_original,
                word_count_original=record.word_count_original,
                char_count_edited=record.char_count_edited,
                word_count_edited=record.word_count_edited,
                word_repetition_ratio_original=record.word_repetition_ratio_original,
                word_repetition_ratio_edited=record.word_repetition_ratio_edited,
                non_vietnamese_char_ratio_original=record.non_vietnamese_char_ratio_original,
                non_vietnamese_char_ratio_edited=record.non_vietnamese_char_ratio_edited,
                pair_alignment_category=record.pair_alignment_category,
                has_paired_transcripts=record.has_paired_transcripts,
                pair_char_similarity=record.pair_char_similarity,
                pair_cer_proxy=record.pair_cer_proxy,
                pair_wer_proxy=record.pair_wer_proxy,
                pair_length_ratio=record.pair_length_ratio,
                quality_flags=list(record.quality_flags),
                dedup_source_variant=assignment.dedup_source_variant,
                exact_text_hash=assignment.exact_text_hash,
                duplicate_cluster_id=assignment.duplicate_cluster_id,
                duplicate_cluster_size=assignment.duplicate_cluster_size,
                duplicate_match_type=assignment.duplicate_match_type,
            )
        )

    effective_trial = config.is_trial_run if is_trial_run is None else is_trial_run
    effective_skip_sha = (
        config.runtime.skip_sha256 if skip_sha256_used is None else skip_sha256_used
    )

    diagnostics = DeduplicationDiagnostics(
        total_records=len(dedup_records),
        source_original_count=source_original_count,
        source_edited_count=source_edited_count,
        source_none_count=source_none_count,
        unique_exact_hashes_count=cluster_stats["unique_exact_hashes_count"],
        pre_near_exact_multi_groups_count=cluster_stats[
            "pre_near_exact_multi_groups_count"
        ],
        pre_near_records_in_exact_groups=cluster_stats[
            "pre_near_records_in_exact_groups"
        ],
        lsh_indexed_representatives=lsh_stats.get("indexed", 0),
        lsh_skipped_empty_near_text=lsh_stats.get("skipped_empty_near_text", 0),
        lsh_skipped_too_short_representatives=lsh_stats.get("skipped_too_short", 0),
        lsh_candidate_pairs_verified=cluster_stats["lsh_candidate_pairs_verified"],
        near_pairs_accepted=cluster_stats["near_pairs_accepted"],
        near_pairs_rejected=cluster_stats["near_pairs_rejected"],
        near_union_merges=cluster_stats["near_union_merges"],
        max_cluster_size=cluster_stats["max_cluster_size"],
        is_trial_run=effective_trial,
        skip_sha256_used=effective_skip_sha,
    )
    return dedup_records, summary, diagnostics


def _is_valid_sha256_strict(value: str | None) -> bool:
    """Kiểm tra SHA-256 đúng 64 ký tự hex, không ký tự thừa hoặc xuống dòng cuối chuỗi."""
    return (
        isinstance(value, str)
        and len(value) == 64
        and _HEX_SHA256_RE.fullmatch(value) is not None
    )


def _validate_quality_result_consistency(
    quality_result: QualityAssessmentResult,
) -> None:
    """Kiểm tra tính nhất quán giữa `records`, `diagnostics` và metadata lượt chạy Bước 5."""
    diag = quality_result.diagnostics
    if not isinstance(diag, QualityDiagnostics):
        raise DeduplicationContractError(
            "QualityAssessmentResult.diagnostics must be a QualityDiagnostics."
        )

    if quality_result.is_trial_run != diag.is_trial_run:
        LOGGER.warning(
            "Step 5->6 contract mismatch on is_trial_run (result=%s, diagnostics=%s).",
            quality_result.is_trial_run,
            diag.is_trial_run,
        )
        raise DeduplicationContractError(
            "QualityAssessmentResult.is_trial_run does not match diagnostics.is_trial_run."
        )
    if quality_result.skip_sha256_used != diag.skip_sha256_used:
        LOGGER.warning(
            "Step 5->6 contract mismatch on skip_sha256_used (result=%s, diagnostics=%s).",
            quality_result.skip_sha256_used,
            diag.skip_sha256_used,
        )
        raise DeduplicationContractError(
            "QualityAssessmentResult.skip_sha256_used does not match diagnostics.skip_sha256_used."
        )

    actual_total = len(quality_result.records)
    if actual_total != diag.total_records:
        LOGGER.warning(
            "Step 5->6 contract mismatch on total_records (records=%d, diagnostics=%d).",
            actual_total,
            diag.total_records,
        )
        raise DeduplicationContractError(
            f"QualityAssessmentResult record count mismatch: len(records)={actual_total}, "
            f"diagnostics.total_records={diag.total_records}."
        )

    both_usable = 0
    original_only = 0
    edited_only = 0
    neither_usable = 0
    paired_metrics = 0
    records_with_flags = 0
    flag_counts: dict[QualityFlag, int] = {}

    for record in quality_result.records:
        if not isinstance(record, QualityAssessedRecord):
            raise TypeError(
                "Every item in quality_result.records must be a QualityAssessedRecord."
            )

        cat = record.pair_alignment_category
        if cat == "both_usable":
            both_usable += 1
        elif cat == "original_only":
            original_only += 1
        elif cat == "edited_only":
            edited_only += 1
        elif cat == "neither_usable":
            neither_usable += 1
        else:
            raise DeduplicationContractError(
                f"Line {record.line_number}: unknown pair_alignment_category."
            )

        if record.has_paired_transcripts != (cat == "both_usable"):
            raise DeduplicationContractError(
                f"Line {record.line_number}: has_paired_transcripts is inconsistent with pair_alignment_category."
            )
        if record.has_paired_transcripts:
            paired_metrics += 1

        if record.quality_flags:
            if len(record.quality_flags) != len(set(record.quality_flags)):
                raise DeduplicationContractError(
                    f"Line {record.line_number}: duplicate entries in quality_flags."
                )
            records_with_flags += 1
            for flag in record.quality_flags:
                flag_counts[flag] = flag_counts.get(flag, 0) + 1

    count_checks = (
        ("both_usable_count", both_usable, diag.both_usable_count),
        ("original_only_count", original_only, diag.original_only_count),
        ("edited_only_count", edited_only, diag.edited_only_count),
        ("neither_usable_count", neither_usable, diag.neither_usable_count),
    )
    for field_name, actual_val, expected_val in count_checks:
        if actual_val != expected_val:
            LOGGER.warning(
                "Step 5->6 contract mismatch on alignment count %s (records=%d, diagnostics=%d).",
                field_name,
                actual_val,
                expected_val,
            )
            raise DeduplicationContractError(
                f"QualityAssessmentResult alignment count mismatch for {field_name}: "
                f"records={actual_val}, diagnostics={expected_val}."
            )

    if paired_metrics != diag.paired_metrics_count:
        LOGGER.warning(
            "Step 5->6 contract mismatch on paired_metrics_count (records=%d, diagnostics=%d).",
            paired_metrics,
            diag.paired_metrics_count,
        )
        raise DeduplicationContractError(
            f"QualityAssessmentResult paired_metrics_count mismatch: "
            f"records={paired_metrics}, diagnostics={diag.paired_metrics_count}."
        )

    if records_with_flags != diag.records_with_flags_count:
        LOGGER.warning(
            "Step 5->6 contract mismatch on records_with_flags_count (records=%d, diagnostics=%d).",
            records_with_flags,
            diag.records_with_flags_count,
        )
        raise DeduplicationContractError(
            f"QualityAssessmentResult records_with_flags_count mismatch: "
            f"records={records_with_flags}, diagnostics={diag.records_with_flags_count}."
        )

    if dict(diag.quality_flag_counts) != flag_counts:
        LOGGER.warning(
            "Step 5->6 contract mismatch on quality_flag_counts (records_keys=%d, diagnostics_keys=%d).",
            len(flag_counts),
            len(diag.quality_flag_counts),
        )
        raise DeduplicationContractError(
            "QualityAssessmentResult quality_flag_counts does not match counts computed from records."
        )


def _is_official_eligible(
    quality_result: QualityAssessmentResult,
    config: PreprocessingConfig,
) -> bool:
    """Chỉ cho phép `is_official_eligible=True` khi cả upstream lẫn cấu hình hiện tại đạt chuẩn official."""
    return (
        quality_result.is_official_eligible
        and quality_result.manifest_status == "ok"
        and quality_result.manifest_completion_status == "official_complete"
        and _is_valid_sha256_strict(quality_result.source_manifest_sha256)
        and not quality_result.is_trial_run
        and not quality_result.skip_sha256_used
        and not quality_result.requires_reverification
        and not config.is_trial_run
        and not config.runtime.skip_sha256
        and config.runtime.limit is None
    )


def deduplicate_quality_result(
    quality_result: QualityAssessmentResult,
    config: PreprocessingConfig,
) -> DeduplicationResult:
    """Adapter cấp lượt cho `QualityAssessmentResult` từ Bước 5 sang Bước 6."""
    if not isinstance(quality_result, QualityAssessmentResult):
        raise TypeError("quality_result must be a QualityAssessmentResult.")
    if not isinstance(config, PreprocessingConfig):
        raise TypeError("config must be a PreprocessingConfig.")

    _validate_quality_result_consistency(quality_result)

    dedup_records, summary, diagnostics = deduplicate_records(
        quality_result.records,
        config,
        is_trial_run=quality_result.is_trial_run,
        skip_sha256_used=quality_result.skip_sha256_used,
    )

    official_eligible = _is_official_eligible(quality_result, config)

    return DeduplicationResult(
        manifest_status=quality_result.manifest_status,
        manifest_completion_status=quality_result.manifest_completion_status,
        is_trial_run=quality_result.is_trial_run,
        skip_sha256_used=quality_result.skip_sha256_used,
        is_official_eligible=official_eligible,
        requires_reverification=quality_result.requires_reverification,
        source_manifest_sha256=quality_result.source_manifest_sha256,
        records=dedup_records,
        summary=summary,
        diagnostics=diagnostics,
        quality_diagnostics=QualityDiagnostics(
            **quality_result.diagnostics.model_dump()
        ),
    )
