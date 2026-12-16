"""Nạp, trộn nhiều tầng và kiểm định cấu hình cho Giai đoạn 02 (`vov_data_preprocessing`).

Nhiệm vụ của file này:
- Đọc cấu hình YAML mẫu (`configs/preprocessing.example.yaml`) và cấu hình cục bộ (`*.local.yaml`).
- Áp dụng đúng thứ tự ưu tiên ghi đè: `Cờ CLI > local YAML > example YAML`.
- Kiểm định toàn bộ kiểu dữ liệu, ngưỡng số học (0–1) và ràng buộc cấu hình
  (`existing_category.enabled=True` bắt buộc có `cell_index`).
- Kiểm tra an toàn đường dẫn sau khi `resolve()` theo repository root:
  - Chỉ cho phép đầu ra nằm trong `data/interim/` và `data/processed/` tương ứng.
  - Cấm tuyệt đối đầu ra nằm trong `vov_data_collector/`, trùng `raw_data_dir` hay `manifest.jsonl`.
  - Chặn đường dẫn tuyệt đối, ổ đĩa Windows, UNC, `..` và symlink thoát ra ngoài phạm vi cho phép.
  - Ngăn xung đột giữa đầu ra chính thức và thư mục chạy thử (`trial/`), cũng như trùng tên tệp artifact.
"""

from __future__ import annotations

import os
import re
from copy import deepcopy
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from vov_data_preprocessing.schemas import SafeConfigSnapshot

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = Path("configs/preprocessing.example.yaml")
DEFAULT_LOCAL_CONFIG_FILENAME = "preprocessing.local.yaml"
LOCK_FILENAME = ".preprocessing.lock"

_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")


def normalize_artifact_alias(name: str) -> str:
    """Chuẩn hóa tên tệp độc lập hệ điều hành (chống alias hoa/thường và dấu chấm/khoảng trắng cuối)."""
    return name.rstrip(". ").casefold()


def is_reserved_lock_filename(name: str) -> bool:
    """Kiểm tra tên tệp có trùng với tên khóa dành riêng `.preprocessing.lock` hay không."""
    return normalize_artifact_alias(name) == normalize_artifact_alias(LOCK_FILENAME)


def _validate_relative_repo_path(value: str, field_name: str) -> str:
    """Chặn đường dẫn tuyệt đối, ổ đĩa Windows, UNC, NUL và nhảy thư mục `..`."""
    cleaned = value.strip()
    if not cleaned or "\x00" in cleaned:
        raise ValueError(f"{field_name} must not be empty or contain NUL bytes.")
    # Chặn đường dẫn dẫn đầu '/', '\\' (gồm cả UNC '\\\\', '//' và '\\\\?\\') hoặc ổ đĩa Windows
    if cleaned.startswith(("/", "\\")) or _DRIVE_LETTER_RE.match(cleaned):
        raise ValueError(
            f"{field_name} must be a relative path inside the repository, got: {value!r}"
        )
    normalized = cleaned.replace("\\", "/")
    if (
        ".." in PurePosixPath(normalized).parts
        or ".." in PureWindowsPath(cleaned).parts
    ):
        raise ValueError(
            f"{field_name} must not contain parent directory traversal ('..'): {value!r}"
        )
    return normalized


def _validate_filename(value: str, field_name: str) -> str:
    """Kiểm tra tên tệp thuần, không chứa ký tự phân tách đường dẫn hoặc ký tự ổ đĩa."""
    cleaned = value.strip()
    if not cleaned or cleaned != value or "\x00" in cleaned:
        raise ValueError(
            f"{field_name} must be a non-empty filename without surrounding whitespace."
        )
    if (
        "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or _DRIVE_LETTER_RE.match(cleaned)
        or ":" in cleaned
    ):
        raise ValueError(
            f"{field_name} must be a plain filename without path separators: {value!r}"
        )
    return cleaned


def _is_within_directory(candidate: Path, base_dir: Path) -> bool:
    """Kiểm tra quan hệ thư mục con bằng `Path.relative_to`, không dùng string startswith."""
    try:
        candidate.relative_to(base_dir)
        return True
    except ValueError:
        return False


def _same_path(path_a: Path, path_b: Path) -> bool:
    return os.path.normcase(str(path_a)) == os.path.normcase(str(path_b))


class PathsConfig(BaseModel):
    """Cấu hình thư mục đầu vào/đầu ra và tên tệp manifest."""

    model_config = ConfigDict(extra="forbid")

    raw_data_dir: str = "vov_data_collector/data"
    manifest_filename: str = "manifest.jsonl"
    interim_dir: str = "data/interim"
    processed_dir: str = "data/processed"
    trial_interim_dir: str = "data/interim/trial"
    trial_processed_dir: str = "data/processed/trial"

    @field_validator(
        "raw_data_dir",
        "interim_dir",
        "processed_dir",
        "trial_interim_dir",
        "trial_processed_dir",
    )
    @classmethod
    def _check_dir(cls, value: str, info: Any) -> str:
        return _validate_relative_repo_path(value, info.field_name)

    @field_validator("manifest_filename")
    @classmethod
    def _check_manifest_filename(cls, value: str) -> str:
        return _validate_filename(value, "manifest_filename")


class ExistingCategoryConfig(BaseModel):
    """Cấu hình trích xuất nhãn danh mục cũ từ cột `visible_cells` (tùy chọn cục bộ)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    cell_index: int | None = Field(default=None, ge=0)
    line_index: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check_enabled_indices(self) -> ExistingCategoryConfig:
        if self.enabled and self.cell_index is None:
            raise ValueError(
                "existing_category.cell_index must be set when enabled is True."
            )
        return self


class NormalizationConfig(BaseModel):
    """Tùy chọn chuẩn hóa Unicode và văn bản tiếng Việt."""

    model_config = ConfigDict(extra="forbid")

    strip_punctuation_for_near_dedup: bool = True
    table_cell_separator: str = " | "


class QualityConfig(BaseModel):
    """Các ngưỡng gắn cờ chất lượng transcript."""

    model_config = ConfigDict(extra="forbid")

    min_char_length: int = Field(default=50, ge=1)
    high_repetition_threshold: float = Field(default=0.30, ge=0.0, le=1.0)
    high_non_vn_char_ratio_threshold: float = Field(default=0.15, ge=0.0, le=1.0)


class DeduplicationConfig(BaseModel):
    """Siêu tham số phát hiện trùng lặp chính xác và gần đúng (MinHash LSH + RapidFuzz)."""

    model_config = ConfigDict(extra="forbid")

    shingle_size: int = Field(default=5, ge=1)
    num_perm: int = Field(default=128, ge=16)
    near_dup_lsh_threshold: float = Field(default=0.75, gt=0.0, le=1.0)
    near_dup_verify_ratio: float = Field(default=0.85, gt=0.0, le=1.0)


class OutputConfig(BaseModel):
    """Định dạng xuất dữ liệu và tên các tệp kết quả."""

    model_config = ConfigDict(extra="forbid")

    export_jsonl: bool = True
    export_parquet: bool = False
    interim_filename: str = "records_interim.jsonl"
    processed_filename: str = "records_v1.jsonl"
    summary_filename: str = "preprocessing_summary.json"

    @field_validator("interim_filename", "processed_filename", "summary_filename")
    @classmethod
    def _check_filenames(cls, value: str, info: Any) -> str:
        cleaned = _validate_filename(value, info.field_name)
        if is_reserved_lock_filename(cleaned):
            raise ValueError(
                f"{info.field_name} must not use reserved lock filename {LOCK_FILENAME!r}."
            )
        return cleaned

    @model_validator(mode="after")
    def _check_at_least_one_format(self) -> OutputConfig:
        if not self.export_jsonl and not self.export_parquet:
            raise ValueError(
                "At least one of output.export_jsonl or output.export_parquet must be True."
            )
        for derived_name in (
            self.interim_meta_filename,
            self.processed_parquet_filename,
        ):
            if is_reserved_lock_filename(derived_name):
                raise ValueError(
                    f"Derived output artifact filename must not use reserved lock filename {LOCK_FILENAME!r}."
                )
        return self

    @property
    def interim_meta_filename(self) -> str:
        """Tên tệp metadata cache dẫn xuất từ stem của `interim_filename`."""
        return f"{Path(self.interim_filename).stem}.meta.json"

    @property
    def processed_parquet_filename(self) -> str:
        """Tên tệp Parquet dẫn xuất từ stem của `processed_filename`."""
        return f"{Path(self.processed_filename).stem}.parquet"


class RuntimeConfig(BaseModel):
    """Các cờ điều khiển thực thi (cache interim, bỏ qua SHA-256, giới hạn số mẫu chạy thử)."""

    model_config = ConfigDict(extra="forbid")

    skip_sha256: bool = False
    from_interim: bool = False
    limit: int | None = Field(default=None, ge=1)


class PreprocessingConfig(BaseModel):
    """Cấu hình tổng đã kiểm định của module `vov_data_preprocessing`."""

    model_config = ConfigDict(extra="forbid")

    seed: int = Field(default=42, ge=0)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    existing_category: ExistingCategoryConfig = Field(
        default_factory=ExistingCategoryConfig
    )
    normalization: NormalizationConfig = Field(default_factory=NormalizationConfig)
    quality: QualityConfig = Field(default_factory=QualityConfig)
    deduplication: DeduplicationConfig = Field(default_factory=DeduplicationConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)

    @model_validator(mode="after")
    def _validate_paths_and_conflicts(
        self, info: ValidationInfo
    ) -> PreprocessingConfig:
        """Kiểm tra chéo phạm vi đường dẫn an toàn và ngăn xung đột đầu ra sau khi merge."""
        context = info.context or {}
        raw_root = context.get("repo_root")
        resolved_root = (
            Path(raw_root).resolve(strict=False)
            if raw_root is not None
            else REPO_ROOT.resolve(strict=False)
        )

        # Giữ nguyên mốc data/interim và data/processed dưới root (chưa resolve symlink trên nhánh mốc)
        # để phát hiện nếu chính thư mục data/interim hoặc data/processed bị trỏ symlink ra ngoài.
        expected_interim_root = resolved_root / "data" / "interim"
        expected_processed_root = resolved_root / "data" / "processed"
        collector_root = (resolved_root / "vov_data_collector").resolve(strict=False)

        raw_data_resolved = (resolved_root / self.paths.raw_data_dir).resolve(
            strict=False
        )
        manifest_resolved = (raw_data_resolved / self.paths.manifest_filename).resolve(
            strict=False
        )
        interim_resolved = (resolved_root / self.paths.interim_dir).resolve(
            strict=False
        )
        trial_interim_resolved = (resolved_root / self.paths.trial_interim_dir).resolve(
            strict=False
        )
        processed_resolved = (resolved_root / self.paths.processed_dir).resolve(
            strict=False
        )
        trial_processed_resolved = (
            resolved_root / self.paths.trial_processed_dir
        ).resolve(strict=False)

        if not _is_within_directory(raw_data_resolved, resolved_root):
            raise ValueError(
                f"paths.raw_data_dir must stay within repository root: {raw_data_resolved}"
            )
        if _is_within_directory(
            raw_data_resolved, expected_interim_root
        ) or _is_within_directory(raw_data_resolved, expected_processed_root):
            raise ValueError(
                "paths.raw_data_dir must not overlap with interim or processed output directories."
            )

        for field_name, candidate, allowed_root in (
            ("paths.interim_dir", interim_resolved, expected_interim_root),
            ("paths.trial_interim_dir", trial_interim_resolved, expected_interim_root),
            ("paths.processed_dir", processed_resolved, expected_processed_root),
            (
                "paths.trial_processed_dir",
                trial_processed_resolved,
                expected_processed_root,
            ),
        ):
            if _is_within_directory(candidate, collector_root):
                raise ValueError(
                    f"{field_name} must never point inside vov_data_collector: {candidate}"
                )
            if _is_within_directory(candidate, raw_data_resolved) or _same_path(
                candidate, manifest_resolved
            ):
                raise ValueError(
                    f"{field_name} must not overlap with raw_data_dir or manifest: {candidate}"
                )
            if not _is_within_directory(candidate, allowed_root):
                raise ValueError(
                    f"{field_name} must resolve within {allowed_root}, got: {candidate}"
                )

        if _same_path(interim_resolved, trial_interim_resolved):
            raise ValueError(
                "paths.interim_dir and paths.trial_interim_dir must resolve to distinct directories."
            )
        if _same_path(processed_resolved, trial_processed_resolved):
            raise ValueError(
                "paths.processed_dir and paths.trial_processed_dir must resolve to distinct directories."
            )
        if normalize_artifact_alias(
            self.output.processed_filename
        ) == normalize_artifact_alias(self.output.summary_filename):
            raise ValueError(
                "output.processed_filename and output.summary_filename must not be identical."
            )

        active_basenames = [
            self.output.interim_filename,
            self.output.interim_meta_filename,
            self.output.summary_filename,
        ]
        if self.output.export_jsonl:
            active_basenames.append(self.output.processed_filename)
        if self.output.export_parquet:
            active_basenames.append(self.output.processed_parquet_filename)
        for basename in active_basenames:
            if is_reserved_lock_filename(basename):
                raise ValueError(
                    f"Output artifact filename must not use reserved lock filename {LOCK_FILENAME!r}."
                )
        normalized_basenames = [
            normalize_artifact_alias(name) for name in active_basenames
        ]
        if len(normalized_basenames) != len(set(normalized_basenames)):
            raise ValueError(
                "Active output artifact filenames (including derived .meta.json/.parquet names) "
                "must remain distinct so SummaryReport basenames do not collide."
            )

        artifact_targets = [
            (interim_resolved / self.output.interim_filename).resolve(strict=False),
            (trial_interim_resolved / self.output.interim_filename).resolve(
                strict=False
            ),
            (interim_resolved / self.output.interim_meta_filename).resolve(
                strict=False
            ),
            (trial_interim_resolved / self.output.interim_meta_filename).resolve(
                strict=False
            ),
            (processed_resolved / self.output.summary_filename).resolve(strict=False),
            (trial_processed_resolved / self.output.summary_filename).resolve(
                strict=False
            ),
        ]
        if self.output.export_jsonl:
            artifact_targets.extend(
                [
                    (processed_resolved / self.output.processed_filename).resolve(
                        strict=False
                    ),
                    (trial_processed_resolved / self.output.processed_filename).resolve(
                        strict=False
                    ),
                ]
            )
        if self.output.export_parquet:
            artifact_targets.extend(
                [
                    (
                        processed_resolved / self.output.processed_parquet_filename
                    ).resolve(strict=False),
                    (
                        trial_processed_resolved
                        / self.output.processed_parquet_filename
                    ).resolve(strict=False),
                ]
            )
        normalized_targets = [
            (
                os.path.normcase(str(path.parent)),
                normalize_artifact_alias(path.name),
            )
            for path in artifact_targets
        ]
        if len(normalized_targets) != len(set(normalized_targets)):
            raise ValueError(
                "Output artifact paths collide after path resolution; official and trial outputs must remain distinct."
            )

        protected_dirs = (
            interim_resolved,
            trial_interim_resolved,
            processed_resolved,
            trial_processed_resolved,
        )
        for target in artifact_targets:
            if _is_within_directory(target, collector_root) or _is_within_directory(
                target, raw_data_resolved
            ):
                raise ValueError(
                    f"Output artifact path must not target collector or raw_data_dir: {target}"
                )
            if _same_path(target, manifest_resolved) or any(
                _same_path(target, directory) for directory in protected_dirs
            ):
                raise ValueError(
                    f"Output artifact path collides with manifest or output directory: {target}"
                )

        return self

    @property
    def is_trial_run(self) -> bool:
        """Trả về `True` nếu đang chạy thử (`--limit` hoặc `--skip-sha256`) để cô lập đầu ra."""
        return self.runtime.limit is not None or self.runtime.skip_sha256

    @property
    def active_interim_dir(self) -> Path:
        """Thư mục lưu interim thực tế (tự chuyển sang `trial/` nếu là lần chạy thử)."""
        return Path(
            self.paths.trial_interim_dir
            if self.is_trial_run
            else self.paths.interim_dir
        )

    @property
    def active_processed_dir(self) -> Path:
        """Thư mục lưu processed thực tế (tự chuyển sang `trial/` nếu là lần chạy thử)."""
        return Path(
            self.paths.trial_processed_dir
            if self.is_trial_run
            else self.paths.processed_dir
        )

    @property
    def manifest_path(self) -> Path:
        """Đường dẫn chỉ đọc tới tệp `manifest.jsonl` của Giai đoạn 01."""
        return Path(self.paths.raw_data_dir) / self.paths.manifest_filename

    def to_safe_snapshot(self) -> SafeConfigSnapshot:
        """Tạo bản chụp cấu hình đã làm sạch (không chứa đường dẫn máy hay chỉ số cột)."""
        return SafeConfigSnapshot(
            seed=self.seed,
            existing_category_enabled=self.existing_category.enabled,
            min_char_length=self.quality.min_char_length,
            high_repetition_threshold=self.quality.high_repetition_threshold,
            high_non_vn_char_ratio_threshold=self.quality.high_non_vn_char_ratio_threshold,
            strip_punctuation_for_near_dedup=self.normalization.strip_punctuation_for_near_dedup,
            shingle_size=self.deduplication.shingle_size,
            num_perm=self.deduplication.num_perm,
            near_dup_lsh_threshold=self.deduplication.near_dup_lsh_threshold,
            near_dup_verify_ratio=self.deduplication.near_dup_verify_ratio,
            export_jsonl=self.output.export_jsonl,
            export_parquet=self.output.export_parquet,
            skip_sha256=self.runtime.skip_sha256,
            from_interim=self.runtime.from_interim,
            limit=self.runtime.limit,
        )


def _read_yaml_mapping(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Configuration file not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise TypeError(
            f"Configuration file must define a YAML mapping at root: {path}"
        )
    return raw


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Trộn đệ quy từ điển `override` đè lên bản sao của `base` (`override` luôn thắng)."""
    merged = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def load_config(
    config_path: Path | str = DEFAULT_CONFIG_PATH,
    local_config_path: Path | str | None = None,
    cli_overrides: dict[str, Any] | None = None,
    *,
    auto_discover_local: bool = False,
    repo_root: Path | str | None = None,
) -> PreprocessingConfig:
    """Nạp và kiểm định cấu hình theo thứ tự ưu tiên: `CLI > local YAML > example YAML`."""
    base_path = Path(config_path)
    merged = _read_yaml_mapping(base_path)

    resolved_local: Path | None = None
    if local_config_path is not None:
        resolved_local = Path(local_config_path)
        if not resolved_local.is_file():
            raise FileNotFoundError(
                f"Local configuration file not found: {resolved_local}"
            )
    elif auto_discover_local:
        candidate = base_path.parent / DEFAULT_LOCAL_CONFIG_FILENAME
        if candidate.is_file():
            resolved_local = candidate

    if resolved_local is not None:
        merged = deep_merge(merged, _read_yaml_mapping(resolved_local))

    if cli_overrides:
        merged = deep_merge(merged, cli_overrides)

    effective_root = (
        Path(repo_root).resolve(strict=False)
        if repo_root is not None
        else REPO_ROOT.resolve(strict=False)
    )
    return PreprocessingConfig.model_validate(
        merged, context={"repo_root": effective_root}
    )
