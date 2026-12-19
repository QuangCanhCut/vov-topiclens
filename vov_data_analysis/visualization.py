"""Sinh 8 biểu đồ phân tích khoa học PNG (300 DPI) cho Giai đoạn 03 (`vov_data_analysis`).

Nhiệm vụ của module (Step 09):
- Chỉ vẽ từ các payload số học đã chuẩn bị và đối soát trong RAM bởi `pipeline.py`.
- Không tự tính lại thống kê nghiệp vụ, không phục dựng histogram/ECDF/boxplot từ trung bình
  hay phân vị tổng hợp, không đọc tệp `manual_review/`, không ghi `record_id`/`local_key`/
  tiêu đề/trích đoạn hay đường dẫn máy vào ảnh hoặc metadata PNG.
- Nạp lười `matplotlib`, cố định backend headless `Agg` trước `pyplot`, cô lập cấu hình qua
  `rc_context`, luôn đóng figure trong `finally` (kể cả khi `savefig` lỗi), và ghi tệp PNG
  nguyên tử qua `.tmp` rồi `os.replace`.
"""

from __future__ import annotations

import math
import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from vov_data_analysis.config import VisualizationConfig
from vov_data_preprocessing.schemas import QualityFlag

CANONICAL_FIGURE_SPECS: tuple[tuple[str, str, str, str], ...] = (
    (
        "01_modality_coverage",
        "01_modality_coverage.png",
        "corpus_stats",
        "Độ phủ tệp phương thức và mức độ khả dụng văn bản theo audio (cấp record)",
    ),
    (
        "02_quality_flags_and_cooccurrence",
        "02_quality_flags_and_cooccurrence.png",
        "corpus_stats",
        "Tần suất và ma trận đồng xuất hiện 28 cờ QualityFlag (cấp record)",
    ),
    (
        "03_transcript_length_distribution",
        "03_transcript_length_distribution.png",
        "transcript_stats",
        "Phân bố độ dài ký tự và từ tách khoảng trắng (original vs edited, cấp record)",
    ),
    (
        "04_token_overflow_comparison",
        "04_token_overflow_comparison.png",
        "token_analysis",
        "So sánh tỷ lệ tràn ngưỡng và ECDF tổng token các encoder exact (cluster_rep/preferred)",
    ),
    (
        "05_audio_duration_and_correlation",
        "05_audio_duration_and_correlation.png",
        "audio_stats",
        "Phân bố thời lượng audio hợp lệ và tương quan với số ký tự original",
    ),
    (
        "06_dedup_cluster_and_similarity",
        "06_dedup_cluster_and_similarity.png",
        "dedup_audit",
        "Phân bố kích thước cụm (trục log) và tương đồng cặp nội cụm Indel/Jaccard",
    ),
    (
        "07_asr_divergence_distribution",
        "07_asr_divergence_distribution.png",
        "asr_analysis",
        "Phân bố tín hiệu sàng lọc CER proxy, WER proxy và tỷ lệ độ dài (original/edited)",
    ),
    (
        "08_topic_k_selection_and_sizes",
        "08_topic_k_selection_and_sizes.png",
        "topic_discovery",
        "Đường cong đánh giá theo K và kích thước chủ đề K-Means / NMF (chưa chọn K tối ưu)",
    ),
)

CANONICAL_FIGURE_KEYS: tuple[str, ...] = tuple(
    item[0] for item in CANONICAL_FIGURE_SPECS
)
CANONICAL_FIGURE_FILENAMES: tuple[str, ...] = tuple(
    item[1] for item in CANONICAL_FIGURE_SPECS
)

# Bảng màu Okabe-Ito thân thiện với người mù màu và giữ độ tương phản tốt khi in đen trắng.
_PALETTE = {
    "blue": "#0072B2",
    "orange": "#D55E00",
    "green": "#009E73",
    "sky": "#56B4E9",
    "purple": "#CC79A7",
    "yellow": "#E69F00",
    "slate": "#4B5563",
    "dark": "#111827",
    "grid": "#D1D5DB",
    "muted": "#9CA3AF",
}

_PRESENCE_LABELS: dict[str, str] = {
    "000": "000\n(Thiếu hết)",
    "001": "001\n(A)",
    "010": "010\n(E)",
    "011": "011\n(E+A)",
    "100": "100\n(O)",
    "101": "101\n(O+A)",
    "110": "110\n(O+E)",
    "111": "111\n(O+E+A)",
}

_USABILITY_LABELS: dict[str, str] = {
    "both_usable": "Cả hai\nkhả dụng",
    "original_only": "Chỉ original\nkhả dụng",
    "edited_only": "Chỉ edited\nkhả dụng",
    "neither_usable": "Không có văn bản\nkhả dụng",
}

_ENCODER_STYLES: dict[str, dict[str, Any]] = {
    "phobert_base_v2": {
        "color": _PALETTE["blue"],
        "linestyle": "-",
        "marker": "o",
        "hatch": "",
    },
    "bamibert": {
        "color": _PALETTE["orange"],
        "linestyle": "--",
        "marker": "s",
        "hatch": "//",
    },
}

_PNG_SAFE_METADATA = {"Software": "VOV-TopicLens Phase03"}
_FLOAT_TOL = 1e-6


class VisualizationError(RuntimeError):
    """Lỗi khi kiểm định dữ liệu đầu vào hình hoặc ghi tệp PNG (thông báo sạch)."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(f"[{error_code}] {message}")


@dataclass(frozen=True)
class GeneratedFigure:
    """Siêu dữ liệu công khai an toàn của một biểu đồ PNG đã xuất thành công."""

    filename: str
    path: Path
    description: str
    source_module: str = ""
    title: str = ""

    def with_published_dir(self, figures_dir: Path) -> GeneratedFigure:
        """Tạo bản sao trỏ đường dẫn tới thư mục `figures/` chính thức sau khi publish."""
        return replace(self, path=figures_dir / self.filename)


def _require_mapping(obj: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(obj, Mapping):
        raise VisualizationError(
            "invalid_figure_payload",
            f"Figure payload for {label} must be a mapping.",
        )
    return obj


def _require_non_negative_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise VisualizationError(
            "figure_data_consistency_error",
            f"Expected integer count for {label}.",
        )
    parsed = int(value)
    if parsed < 0:
        raise VisualizationError(
            "figure_data_consistency_error",
            f"Count must be non-negative for {label}.",
        )
    return parsed


def _require_finite_array(values: Any, label: str) -> np.ndarray:
    if values is None or isinstance(values, (str, bytes, Mapping)):
        raise VisualizationError(
            "invalid_figure_payload",
            f"Expected numeric sequence for {label}.",
        )
    try:
        arr = np.asarray(list(values), dtype=np.float64)
    except (TypeError, ValueError):
        raise VisualizationError(
            "invalid_figure_payload",
            f"Could not convert {label} into a numeric array.",
        ) from None
    if arr.size > 0 and not np.all(np.isfinite(arr)):
        raise VisualizationError(
            "figure_data_consistency_error",
            f"Non-finite values detected in figure data for {label}.",
        )
    return arr


def _compute_ecdf_step_curve(
    values: np.ndarray,
    *,
    x_left: float,
    x_right: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Dựng đường bậc thang ECDF liên tục phải có nền `y=0` dưới min và `y=1` trên max."""
    if values.size == 0:
        empty = np.asarray([], dtype=np.float64)
        return empty, empty, empty, empty
    uniq_x, counts = np.unique(np.sort(values), return_counts=True)
    cum_y = np.cumsum(counts, dtype=np.float64) / float(values.size)
    xs_list: list[float] = []
    ys_list: list[float] = []
    if x_left < float(uniq_x[0]):
        xs_list.append(float(x_left))
        ys_list.append(0.0)
    xs_list.extend(float(v) for v in uniq_x)
    ys_list.extend(float(v) for v in cum_y)
    if x_right > float(uniq_x[-1]):
        xs_list.append(float(x_right))
        ys_list.append(1.0)
    return (
        np.asarray(xs_list, dtype=np.float64),
        np.asarray(ys_list, dtype=np.float64),
        uniq_x.astype(np.float64),
        cum_y.astype(np.float64),
    )


def _save_figure_atomic(fig: Any, target_path: Path, *, dpi: int) -> None:
    """Ghi PNG qua tệp tạm cùng thư mục rồi `os.replace`; xóa `.tmp` khi lỗi hoặc ngắt."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target_path.stem}.",
        suffix=".tmp",
        dir=str(target_path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as handle:
            fig.savefig(
                handle,
                format="png",
                dpi=dpi,
                bbox_inches="tight",
                facecolor="white",
                edgecolor="none",
                metadata=_PNG_SAFE_METADATA,
            )
            handle.flush()
        os.replace(tmp_path, target_path)
    except KeyboardInterrupt:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise VisualizationError(
            "figure_render_failed",
            f"Failed to save PNG figure {target_path.name}.",
        ) from exc


def _render_fig_01_modality_coverage(
    plt: Any, payload: Mapping[str, Any]
) -> tuple[Any, str]:
    total_records = _require_non_negative_int(
        payload.get("total_records"), "fig01.total_records"
    )
    if total_records == 0:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig01 requires total_records > 0.",
        )

    presence_counts = _require_mapping(
        payload.get("modality_presence_counts"), "fig01.modality_presence_counts"
    )
    usability_counts = _require_mapping(
        payload.get("text_usability_by_audio_counts"),
        "fig01.text_usability_by_audio_counts",
    )

    presence_codes = ("000", "001", "010", "011", "100", "101", "110", "111")
    presence_vals = [
        _require_non_negative_int(presence_counts.get(code, 0), f"presence[{code}]")
        for code in presence_codes
    ]
    if sum(presence_vals) != total_records:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig01 modality presence counts do not sum to total_records.",
        )

    groups = ("both_usable", "original_only", "edited_only", "neither_usable")
    audio_true_vals = [
        _require_non_negative_int(
            usability_counts.get(f"{g}__audio_true", 0), f"usability[{g},True]"
        )
        for g in groups
    ]
    audio_false_vals = [
        _require_non_negative_int(
            usability_counts.get(f"{g}__audio_false", 0), f"usability[{g},False]"
        )
        for g in groups
    ]
    if sum(audio_true_vals) + sum(audio_false_vals) != total_records:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig01 usability x audio 8-cell counts do not sum to total_records.",
        )

    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.2), constrained_layout=True)

    # Panel 1: 8 tổ hợp hiện diện tệp trên đĩa (O, E, A)
    ax0 = axes[0]
    x0 = np.arange(len(presence_codes))
    bars0 = ax0.bar(
        x0,
        presence_vals,
        color=_PALETTE["blue"],
        edgecolor=_PALETTE["dark"],
        linewidth=0.6,
    )
    ax0.set_xticks(x0)
    ax0.set_xticklabels([_PRESENCE_LABELS[c] for c in presence_codes], fontsize=8.5)
    ax0.set_ylabel("Số bản ghi (record)")
    ax0.set_title(
        f"Hiện diện tệp theo 8 tổ hợp (O/E/A)\nPhạm vi: record (N = {total_records})",
        fontsize=10.5,
        fontweight="bold",
    )
    ax0.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
    ax0.set_axisbelow(True)
    ymax0 = max(presence_vals) if presence_vals else 1
    ax0.set_ylim(0, ymax0 * 1.2 + 0.5)
    for bar, val in zip(bars0, presence_vals, strict=True):
        pct = 100.0 * val / total_records
        ax0.text(
            bar.get_x() + bar.get_width() / 2.0,
            bar.get_height() + ymax0 * 0.02 + 0.05,
            f"{val}\n({pct:.1f}%)",
            ha="center",
            va="bottom",
            fontsize=7.3,
        )

    # Panel 2: Khả dụng văn bản x có tệp audio (stacked counts)
    ax1 = axes[1]
    x1 = np.arange(len(groups))
    b_true = ax1.bar(
        x1,
        audio_true_vals,
        label="Có tệp audio (has_audio = True)",
        color=_PALETTE["green"],
        edgecolor=_PALETTE["dark"],
        linewidth=0.6,
    )
    b_false = ax1.bar(
        x1,
        audio_false_vals,
        bottom=audio_true_vals,
        label="Không có tệp audio (has_audio = False)",
        color=_PALETTE["orange"],
        edgecolor=_PALETTE["dark"],
        linewidth=0.6,
        hatch="//",
    )
    ax1.set_xticks(x1)
    ax1.set_xticklabels([_USABILITY_LABELS[g] for g in groups], fontsize=8.5)
    ax1.set_ylabel("Số bản ghi (record)")
    ax1.set_title(
        f"Khả dụng văn bản × hiện diện audio\nTổng 8 ô = {total_records}/{total_records} record",
        fontsize=10.5,
        fontweight="bold",
    )
    ax1.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
    ax1.set_axisbelow(True)
    totals1 = [t + f for t, f in zip(audio_true_vals, audio_false_vals, strict=True)]
    ymax1 = max(totals1) if totals1 else 1
    ax1.set_ylim(0, ymax1 * 1.25 + 0.5)
    for idx, (t_val, f_val, tot) in enumerate(
        zip(audio_true_vals, audio_false_vals, totals1, strict=True)
    ):
        if tot > 0:
            pct = 100.0 * tot / total_records
            ax1.text(
                idx,
                tot + ymax1 * 0.02 + 0.05,
                f"{tot} ({pct:.1f}%)\n[{t_val} | {f_val}]",
                ha="center",
                va="bottom",
                fontsize=7.3,
            )
        else:
            ax1.text(
                idx, ymax1 * 0.02 + 0.05, "0", ha="center", va="bottom", fontsize=7.3
            )
    ax1.legend(loc="upper right", fontsize=8.2, frameon=True)
    _ = (b_true, b_false)

    fig.suptitle(
        "Hình 01: Độ phủ tệp phương thức và khả dụng transcript theo audio (O=original, E=edited, A=audio)",
        fontsize=12,
        fontweight="bold",
    )
    desc = (
        f"Độ phủ hiện diện 8 tổ hợp O/E/A và ma trận khả dụng transcript × audio "
        f"trên toàn bộ N={total_records} bản ghi (tổng 8 ô = {total_records})."
    )
    return fig, desc


def _render_fig_02_quality_flags(
    plt: Any, payload: Mapping[str, Any]
) -> tuple[Any, str]:
    total_records = _require_non_negative_int(
        payload.get("total_records"), "fig02.total_records"
    )
    if total_records == 0:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig02 requires total_records > 0.",
        )

    flag_names = list(payload.get("flag_names", ()))
    expected_flag_names = [f.value for f in QualityFlag]
    if flag_names != expected_flag_names:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig02 flag_names must match all 28 canonical QualityFlag enum values in order.",
        )

    raw_counts = payload.get("flag_counts")
    raw_matrix = payload.get("cooccurrence_matrix")
    if raw_counts is None or raw_matrix is None:
        raise VisualizationError(
            "invalid_figure_payload",
            "fig02 requires flag_counts and cooccurrence_matrix.",
        )

    counts = np.asarray(raw_counts, dtype=np.int64)
    mat = np.asarray(raw_matrix, dtype=np.int64)
    n_flags = len(expected_flag_names)
    if counts.shape != (n_flags,) or mat.shape != (n_flags, n_flags):
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig02 counts/matrix shapes do not match 28 QualityFlag dimensions.",
        )
    if np.any(counts < 0) or np.any(mat < 0):
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig02 counts and co-occurrence matrix must be non-negative.",
        )
    if not np.array_equal(mat, mat.T):
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig02 co-occurrence matrix must be symmetric.",
        )
    if not np.array_equal(np.diag(mat), counts):
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig02 matrix diagonal must equal per-flag record counts.",
        )
    if np.any(counts > total_records):
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig02 flag count cannot exceed total_records.",
        )

    fig, axes = plt.subplots(
        1,
        2,
        figsize=(16.5, 9.5),
        gridspec_kw={"width_ratios": [1.0, 1.35]},
        constrained_layout=True,
    )

    # Panel 1: Bar ngang tần suất 28 cờ (cùng thứ tự với heatmap)
    ax0 = axes[0]
    y_pos = np.arange(n_flags)
    ax0.barh(
        y_pos,
        counts,
        color=_PALETTE["blue"],
        edgecolor=_PALETTE["dark"],
        linewidth=0.4,
    )
    ax0.set_yticks(y_pos)
    ax0.set_yticklabels(flag_names, fontsize=7.6)
    ax0.invert_yaxis()
    ax0.set_xlabel("Số bản ghi mang cờ (record)")
    ax0.set_title(
        f"Tần suất từng cờ chất lượng (N = {total_records})\n"
        "Các cờ không loại trừ nhau — KHÔNG cộng tỷ lệ thành 100%",
        fontsize=10.2,
        fontweight="bold",
    )
    ax0.grid(axis="x", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
    ax0.set_axisbelow(True)
    xmax = int(counts.max()) if counts.size else 1
    ax0.set_xlim(0, max(1, xmax) * 1.28 + 0.3)
    for idx, val in enumerate(counts):
        pct = 100.0 * float(val) / float(total_records)
        ax0.text(
            float(val) + max(1, xmax) * 0.015 + 0.03,
            idx,
            f"{int(val)} ({pct:.1f}%)",
            va="center",
            ha="left",
            fontsize=6.9,
        )

    # Panel 2: Heatmap đồng xuất hiện 28x28
    ax1 = axes[1]
    vmax = int(mat.max()) if mat.size else 0
    im = ax1.imshow(
        mat,
        cmap="Blues",
        aspect="auto",
        interpolation="nearest",
        vmin=0,
        vmax=max(1, vmax),
    )
    ax1.set_xticks(np.arange(n_flags))
    ax1.set_yticks(np.arange(n_flags))
    ax1.set_xticklabels(flag_names, rotation=90, fontsize=6.6)
    ax1.set_yticklabels(flag_names, fontsize=6.6)
    ax1.set_title(
        f"Ma trận đồng xuất hiện 28 × 28 QualityFlag (số nguyên int64)\n"
        f"Đối xứng; đường chéo = số bản ghi mang từng cờ (N = {total_records})",
        fontsize=10.2,
        fontweight="bold",
    )
    cbar = fig.colorbar(im, ax=ax1, fraction=0.04, pad=0.02)
    cbar.set_label("Số bản ghi đồng xuất hiện (record)")

    # Chỉ in số trên ô có giá trị > 0 để tránh rối mắt ở nền 0 nhưng giữ rõ đường chéo/cặp thực.
    if vmax > 0:
        thresh = vmax * 0.55
        for i in range(n_flags):
            for j in range(n_flags):
                val = int(mat[i, j])
                if val > 0:
                    ax1.text(
                        j,
                        i,
                        str(val),
                        ha="center",
                        va="center",
                        fontsize=5.2,
                        color="white" if val > thresh else _PALETTE["dark"],
                    )

    fig.suptitle(
        "Hình 02: Tần suất và đồng xuất hiện 28 cờ QualityFlag (cùng thứ tự chuẩn enum)",
        fontsize=12.5,
        fontweight="bold",
    )
    active_flags = int(np.sum(counts > 0))
    desc = (
        f"Tần suất và ma trận đồng xuất hiện đối xứng 28x28 QualityFlag trên N={total_records} bản ghi "
        f"({active_flags}/28 cờ có phát sinh; các cờ không loại trừ nhau)."
    )
    return fig, desc


def _render_fig_03_transcript_lengths(
    plt: Any, payload: Mapping[str, Any]
) -> tuple[Any, str]:
    orig_chars = _require_finite_array(
        payload.get("original_chars"), "fig03.original_chars"
    )
    edit_chars = _require_finite_array(
        payload.get("edited_chars"), "fig03.edited_chars"
    )
    orig_words = _require_finite_array(
        payload.get("original_words"), "fig03.original_words"
    )
    edit_words = _require_finite_array(
        payload.get("edited_words"), "fig03.edited_words"
    )
    n_records = _require_non_negative_int(payload.get("n_records"), "fig03.n_records")
    if orig_chars.size != orig_words.size or edit_chars.size != edit_words.size:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig03 character and word vector lengths must match within each variant.",
        )
    if (
        (orig_chars.size > 0 and np.any(orig_chars < 0))
        or (edit_chars.size > 0 and np.any(edit_chars < 0))
        or (orig_words.size > 0 and np.any(orig_words < 0))
        or (edit_words.size > 0 and np.any(edit_words < 0))
    ):
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig03 transcript lengths must be non-negative.",
        )

    fig, axes = plt.subplots(2, 2, figsize=(13.5, 8.6), constrained_layout=True)

    series_specs = (
        (
            0,
            "Ký tự (char_count)",
            orig_chars,
            edit_chars,
            "Số ký tự",
        ),
        (
            1,
            "Từ tách khoảng trắng (word_count_whitespace)",
            orig_words,
            edit_words,
            "Số từ tách bằng khoảng trắng",
        ),
    )

    for row_idx, label, arr_o, arr_e, xlabel in series_specs:
        ax_hist = axes[row_idx, 0]
        ax_ecdf = axes[row_idx, 1]

        combined = np.concatenate([a for a in (arr_o, arr_e) if a.size > 0])
        if combined.size > 0:
            bins = min(30, max(6, int(math.sqrt(combined.size) * 2)))
            bin_edges = np.linspace(
                float(combined.min()),
                float(combined.max())
                if combined.max() > combined.min()
                else float(combined.min()) + 1.0,
                bins + 1,
            )
            if arr_o.size > 0:
                ax_hist.hist(
                    arr_o,
                    bins=bin_edges,
                    alpha=0.50,
                    color=_PALETTE["blue"],
                    edgecolor=_PALETTE["dark"],
                    linewidth=0.45,
                    label=f"original usable (n={arr_o.size}/{n_records})",
                )
            if arr_e.size > 0:
                ax_hist.hist(
                    arr_e,
                    bins=bin_edges,
                    facecolor="none",
                    edgecolor=_PALETTE["orange"],
                    linewidth=1.4,
                    hatch="//",
                    label=f"edited usable (n={arr_e.size}/{n_records})",
                )
            # Đánh dấu phần đuôi P95 và max không cắt bỏ ngoại lệ.
            p95 = float(np.percentile(combined, 95, method="linear"))
            max_v = float(combined.max())
            ax_hist.axvline(
                p95,
                color=_PALETTE["purple"],
                linestyle="--",
                linewidth=1.1,
                label=f"P95 gộp = {p95:.1f}",
            )
            ax_hist.axvline(
                max_v,
                color=_PALETTE["slate"],
                linestyle=":",
                linewidth=1.1,
                label=f"Max = {max_v:.0f}",
            )
            ax_hist.legend(fontsize=7.6, frameon=True)
        else:
            ax_hist.text(0.5, 0.5, "N/A (n = 0)", ha="center", va="center", fontsize=11)

        ax_hist.set_xlabel(xlabel)
        ax_hist.set_ylabel("Số bản ghi (record)")
        ax_hist.set_title(
            f"Histogram {label}\nGiữ toàn bộ giá trị đuôi, không cắt ngoại lệ",
            fontsize=10,
            fontweight="bold",
        )
        ax_hist.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
        ax_hist.set_axisbelow(True)

        if combined.size > 0:
            c_min = float(combined.min())
            c_max = float(combined.max())
            pad = max(1.0, (c_max - c_min) * 0.05)
            x_lo = max(0.0, c_min - pad)
            x_hi = c_max + pad
        else:
            x_lo, x_hi = 0.0, 1.0

        if arr_o.size > 0:
            xo, yo, _, _ = _compute_ecdf_step_curve(arr_o, x_left=x_lo, x_right=x_hi)
            ax_ecdf.step(
                xo,
                yo,
                where="post",
                color=_PALETTE["blue"],
                linestyle="-",
                linewidth=1.9,
                label=f"original (n={arr_o.size})",
            )
        if arr_e.size > 0:
            xe, ye, _, _ = _compute_ecdf_step_curve(arr_e, x_left=x_lo, x_right=x_hi)
            ax_ecdf.step(
                xe,
                ye,
                where="post",
                color=_PALETTE["orange"],
                linestyle="--",
                linewidth=1.7,
                label=f"edited (n={arr_e.size})",
            )
        if arr_o.size == 0 and arr_e.size == 0:
            ax_ecdf.text(0.5, 0.5, "N/A (n = 0)", ha="center", va="center", fontsize=11)
        else:
            ax_ecdf.axhline(
                0.95, color=_PALETTE["purple"], linestyle=":", linewidth=0.9
            )
            ax_ecdf.set_xlim(x_lo, x_hi)
            ax_ecdf.legend(loc="lower right", fontsize=7.8, frameon=True)
        ax_ecdf.set_xlabel(xlabel)
        ax_ecdf.set_ylabel("Xác suất tích lũy ECDF")
        ax_ecdf.set_ylim(-0.02, 1.04)
        ax_ecdf.set_title(
            f"ECDF {label}\nPhạm vi: record usable",
            fontsize=10,
            fontweight="bold",
        )
        ax_ecdf.grid(True, linestyle=":", color=_PALETTE["grid"], alpha=0.9)

    fig.suptitle(
        f"Hình 03: Phân bố độ dài transcript original vs edited (scope: record, N = {n_records})",
        fontsize=12,
        fontweight="bold",
    )
    desc = (
        f"Histogram và ECDF ký tự/từ tách khoảng trắng trên tập usable cấp record "
        f"(original n={orig_chars.size}/{n_records}, edited n={edit_chars.size}/{n_records})."
    )
    return fig, desc


def _render_fig_04_token_overflow(
    plt: Any, payload: Mapping[str, Any]
) -> tuple[Any, str]:
    encoders = payload.get("encoders")
    if not isinstance(encoders, Sequence) or isinstance(encoders, (str, bytes)):
        raise VisualizationError(
            "invalid_figure_payload",
            "fig04 requires a sequence of completed exact encoder entries.",
        )
    if not encoders:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig04 cannot render with an empty encoder list.",
        )

    raw_thresholds = payload.get("comparison_thresholds")
    if not isinstance(raw_thresholds, Sequence) or isinstance(
        raw_thresholds, (str, bytes)
    ):
        raise VisualizationError(
            "invalid_figure_payload",
            "fig04 requires comparison_thresholds.",
        )
    thresholds = sorted(
        {_require_non_negative_int(t, "fig04.threshold") for t in raw_thresholds}
    )
    if not thresholds or any(t <= 0 for t in thresholds):
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig04 comparison_thresholds must be positive integers.",
        )

    aligned = payload.get("encoder_comparison_aligned")
    skipped_note = payload.get("skipped_encoder_note")
    is_mock_or_unverified = bool(payload.get("contains_unverified_tokenizer", False))

    parsed_encoders: list[dict[str, Any]] = []
    for entry in encoders:
        em = _require_mapping(entry, "fig04.encoder")
        name = str(em.get("model_name", ""))
        if name not in ("phobert_base_v2", "bamibert"):
            raise VisualizationError(
                "figure_data_consistency_error",
                "fig04 only permits exact priority encoders (phobert_base_v2, bamibert).",
            )
        if not bool(em.get("is_exact", False)):
            raise VisualizationError(
                "figure_data_consistency_error",
                "fig04 must never mix non-exact estimators into encoder overflow curves.",
            )
        total_tokens = _require_finite_array(
            em.get("total_tokens"), f"fig04.{name}.total_tokens"
        )
        n_valid = _require_non_negative_int(em.get("n_valid"), f"fig04.{name}.n_valid")
        if total_tokens.size != n_valid:
            raise VisualizationError(
                "figure_data_consistency_error",
                f"fig04 total_tokens length disagrees with n_valid for {name}.",
            )
        if n_valid == 0:
            raise VisualizationError(
                "figure_data_consistency_error",
                f"fig04 encoder {name} has zero valid samples (C > 0).",
            )
        if np.any(total_tokens <= 0):
            raise VisualizationError(
                "figure_data_consistency_error",
                f"fig04 total_tokens must be strictly positive for {name}.",
            )
        max_len = _require_non_negative_int(
            em.get("checkpoint_max_length"), f"fig04.{name}.checkpoint_max_length"
        )
        ov_rates_map = _require_mapping(
            em.get("overflow_rates_by_threshold"),
            f"fig04.{name}.overflow_rates_by_threshold",
        )
        rates: list[float] = []
        for t in thresholds:
            if t not in ov_rates_map or ov_rates_map[t] is None:
                raise VisualizationError(
                    "figure_data_consistency_error",
                    f"fig04 missing overflow rate at threshold {t} for {name}.",
                )
            reported_rate = float(ov_rates_map[t])
            ecdf_at_t = float(np.mean(total_tokens <= t))
            expected_rate = 1.0 - ecdf_at_t
            if not math.isclose(
                reported_rate, expected_rate, rel_tol=0.0, abs_tol=_FLOAT_TOL
            ):
                raise VisualizationError(
                    "figure_data_consistency_error",
                    f"fig04 1-ECDF(t) != overflow_rate(t) for {name} at t={t}.",
                )
            rates.append(reported_rate)

        parsed_encoders.append(
            {
                "model_name": name,
                "label": str(em.get("display_label", name)),
                "word_segmentation": str(em.get("word_segmentation", "none")),
                "checkpoint_max_length": max_len,
                "n_valid": n_valid,
                "n_zero_content": _require_non_negative_int(
                    em.get("n_zero_content", 0), f"fig04.{name}.n_zero_content"
                ),
                "total_tokens": total_tokens,
                "rates": rates,
                "is_verified_real": bool(em.get("is_verified_real_tokenizer", False)),
            }
        )

    fig, axes = plt.subplots(1, 2, figsize=(14.0, 5.4), constrained_layout=True)

    # Panel 1: Grouped bar overflow rate theo comparison_thresholds (L > t)
    ax0 = axes[0]
    x = np.arange(len(thresholds), dtype=np.float64)
    n_enc = len(parsed_encoders)
    width = 0.72 / float(max(1, n_enc))
    for idx, enc in enumerate(parsed_encoders):
        st = _ENCODER_STYLES.get(
            enc["model_name"],
            {"color": _PALETTE["green"], "linestyle": "-", "marker": "^", "hatch": ""},
        )
        offset = (idx - (n_enc - 1) / 2.0) * width
        pct_vals = [r * 100.0 for r in enc["rates"]]
        bars = ax0.bar(
            x + offset,
            pct_vals,
            width=width * 0.94,
            color=st["color"],
            edgecolor=_PALETTE["dark"],
            linewidth=0.5,
            hatch=st["hatch"],
            label=(
                f"{enc['label']} ({enc['word_segmentation']}, "
                f"M={enc['checkpoint_max_length']}, n={enc['n_valid']})"
            ),
        )
        for bar, pval in zip(bars, pct_vals, strict=True):
            ax0.text(
                bar.get_x() + bar.get_width() / 2.0,
                bar.get_height() + 1.5,
                f"{pval:.1f}%",
                ha="center",
                va="bottom",
                fontsize=7.2,
                rotation=0 if n_enc == 1 else 90 if len(thresholds) > 4 else 0,
            )

    ax0.set_xticks(x)
    ax0.set_xticklabels([f"{t}" for t in thresholds], fontsize=9)
    ax0.set_xlabel("Ngưỡng tổng token t (tràn khi L = C + S > t)")
    ax0.set_ylabel("Tỷ lệ tràn ngưỡng (%)")
    ax0.set_ylim(0, 118)
    ax0.set_title(
        "Tỷ lệ vượt ngưỡng L > t (cluster_rep / preferred)\nChỉ mẫu hợp lệ C > 0",
        fontsize=10.2,
        fontweight="bold",
    )
    ax0.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
    ax0.set_axisbelow(True)
    ax0.legend(loc="upper right", fontsize=7.6, frameon=True)

    # Panel 2: ECDF tổng token L = C + S (trục log cơ số 2 giữ rõ cả vùng < 32 lẫn mốc 2048/4096)
    from matplotlib.ticker import FixedLocator, FuncFormatter

    ax1 = axes[1]
    all_obs_min = min(float(enc["total_tokens"].min()) for enc in parsed_encoders)
    all_obs_max = max(float(enc["total_tokens"].max()) for enc in parsed_encoders)
    all_ref_max = max(
        [float(t) for t in thresholds]
        + [float(enc["checkpoint_max_length"]) for enc in parsed_encoders]
    )
    all_ref_min = min(
        [float(t) for t in thresholds]
        + [float(enc["checkpoint_max_length"]) for enc in parsed_encoders]
    )
    x_left = max(1.0, min(all_obs_min, all_ref_min) * 0.72)
    x_right = max(all_obs_max, all_ref_max) * 1.25

    for idx, enc in enumerate(parsed_encoders):
        st = _ENCODER_STYLES.get(
            enc["model_name"],
            {"color": _PALETTE["green"], "linestyle": "-", "marker": "^", "hatch": ""},
        )
        xs, ys, ux, uy = _compute_ecdf_step_curve(
            enc["total_tokens"], x_left=x_left, x_right=x_right
        )
        ax1.step(
            xs,
            ys,
            where="post",
            color=st["color"],
            linestyle=st["linestyle"],
            linewidth=2.3 if idx == 0 else 1.75,
            label=f"{enc['label']} (n={enc['n_valid']})",
            zorder=3 + idx,
        )
        # Đặt marker thưa tại các bậc để 2 đường gần trùng vẫn phân biệt rõ ràng khi in.
        marker_kwargs: dict[str, Any] = {
            "linestyle": "none",
            "marker": st["marker"],
            "markersize": 4.8 if idx == 0 else 5.2,
            "color": st["color"],
            "zorder": 4 + idx,
        }
        if idx > 0:
            marker_kwargs["markerfacecolor"] = "none"
            marker_kwargs["markeredgewidth"] = 1.15
        step_stride = max(1, ux.size // 12)
        ax1.plot(ux[::step_stride], uy[::step_stride], **marker_kwargs)
        ax1.axvline(
            enc["checkpoint_max_length"],
            color=st["color"],
            linestyle=":",
            linewidth=1.25,
            label=f"M {enc['label']} = {enc['checkpoint_max_length']}",
        )

    for t in thresholds:
        ax1.axvline(
            t, color=_PALETTE["muted"], linestyle="--", linewidth=0.75, alpha=0.55
        )

    ax1.set_xscale("log", base=2)
    ax1.set_xlim(x_left, x_right)
    candidate_ticks = sorted(
        {
            v
            for v in (
                8,
                16,
                32,
                64,
                128,
                256,
                512,
                1024,
                2048,
                4096,
                8192,
                *thresholds,
                *[int(enc["checkpoint_max_length"]) for enc in parsed_encoders],
            )
            if x_left <= float(v) <= x_right
        }
    )
    if candidate_ticks:
        ax1.xaxis.set_major_locator(FixedLocator(candidate_ticks))
        ax1.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{round(v)}"))
    ax1.tick_params(axis="x", labelsize=7.8)
    ax1.set_xlabel("Tổng số token L = C + S (thang log₂, subword token)")
    ax1.set_ylabel("Xác suất tích lũy ECDF (1 − ECDF(t) = overflow_rate(t))")
    ax1.set_ylim(-0.04, 1.06)
    ax1.set_title(
        "ECDF tổng token (không trộn TF-IDF, Qwen3-8B hay estimator)",
        fontsize=10.2,
        fontweight="bold",
    )
    ax1.grid(True, which="major", linestyle=":", color=_PALETTE["grid"], alpha=0.9)

    # Nếu toàn bộ điểm quan sát tập trung ở vùng ngắn trong khi M kéo tới >=1024, thêm inset tuyến tính phóng to.
    show_inset = (all_obs_max <= 128.0) and (x_right >= 1024.0)
    if show_inset:
        ax1.legend(loc="lower right", fontsize=7.1, frameon=True, framealpha=0.94)
        ax_in = ax1.inset_axes([0.38, 0.36, 0.44, 0.48])
        in_lo = max(1.0, all_obs_min - 2.0)
        in_hi = all_obs_max + 2.0
        for idx, enc in enumerate(parsed_encoders):
            st = _ENCODER_STYLES.get(
                enc["model_name"],
                {
                    "color": _PALETTE["green"],
                    "linestyle": "-",
                    "marker": "^",
                    "hatch": "",
                },
            )
            ixs, iys, iux, iuy = _compute_ecdf_step_curve(
                enc["total_tokens"], x_left=in_lo, x_right=in_hi
            )
            ax_in.step(
                ixs,
                iys,
                where="post",
                color=st["color"],
                linestyle=st["linestyle"],
                linewidth=2.0 if idx == 0 else 1.5,
            )
            mk: dict[str, Any] = {
                "linestyle": "none",
                "marker": st["marker"],
                "markersize": 3.8 if idx == 0 else 4.2,
                "color": st["color"],
            }
            if idx > 0:
                mk["markerfacecolor"] = "none"
                mk["markeredgewidth"] = 1.0
            ax_in.plot(iux, iuy, **mk)
        for t in thresholds:
            if in_lo <= float(t) <= in_hi:
                ax_in.axvline(
                    t, color=_PALETTE["muted"], linestyle="--", linewidth=0.75
                )
        ax_in.set_xlim(in_lo, in_hi)
        ax_in.set_ylim(-0.04, 1.06)
        ax_in.set_title(
            f"Phóng to tuyến tính [{in_lo:.0f}, {in_hi:.0f}]",
            fontsize=7.3,
            fontweight="bold",
        )
        ax_in.tick_params(labelsize=6.5)
        ax_in.grid(True, linestyle=":", color=_PALETTE["grid"], alpha=0.85)
    else:
        ax1.legend(loc="lower right", fontsize=7.4, frameon=True)

    notes: list[str] = []
    if is_mock_or_unverified:
        notes.append("TÀI NGUYÊN MÔ PHỎNG / CHƯA XÁC THỰC — Gate 3 CHỜ DUYỆT")
    if aligned is False:
        notes.append("Lưu ý: tập mẫu hợp lệ giữa hai encoder không trùng nhau")
    if skipped_note:
        notes.append(str(skipped_note))
    subtitle = " | ".join(notes)
    title_text = "Hình 04: So sánh tràn ngưỡng và ECDF token của encoder ưu tiên (cluster_rep/preferred)"
    if subtitle:
        title_text = f"{title_text}\n[{subtitle}]"
    fig.suptitle(title_text, fontsize=11.2, fontweight="bold")

    desc = (
        f"Tỷ lệ tràn L>t và ECDF tổng token cho {', '.join(e['model_name'] for e in parsed_encoders)} "
        f"trên lát cắt cluster_rep/preferred (đối chiếu khớp 1-ECDF(t)=overflow_rate(t))."
    )
    return fig, desc


def _render_fig_05_audio_duration_and_corr(
    plt: Any, payload: Mapping[str, Any]
) -> tuple[Any, str]:
    durations = _require_finite_array(payload.get("durations_sec"), "fig05.durations")
    corr_durations = _require_finite_array(
        payload.get("corr_durations_sec"), "fig05.corr_durations"
    )
    corr_chars = _require_finite_array(payload.get("corr_chars"), "fig05.corr_chars")
    total_records = _require_non_negative_int(
        payload.get("total_records"), "fig05.total_records"
    )
    min_valid_dur = float(payload.get("min_valid_duration_sec", 1.0))

    if durations.size == 0:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig05 requires at least one valid probed audio duration.",
        )
    if corr_durations.size != corr_chars.size:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig05 correlation vectors must have equal length.",
        )
    if np.any(durations < 0):
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig05 audio durations must be non-negative.",
        )

    pearson_r = payload.get("pearson_r")
    spearman_rho = payload.get("spearman_rho")
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.2), constrained_layout=True)

    # Panel 1: Histogram thời lượng hợp lệ (giây)
    ax0 = axes[0]
    bins = min(30, max(5, int(math.sqrt(durations.size) * 2)))
    counts_h, _, _ = ax0.hist(
        durations,
        bins=bins,
        color=_PALETTE["sky"],
        edgecolor=_PALETTE["dark"],
        linewidth=0.5,
    )
    max_h = float(counts_h.max()) if counts_h.size else 1.0
    ax0.set_ylim(0, max(1.0, max_h) * 1.26)
    ax0.axvline(
        min_valid_dur,
        color=_PALETTE["orange"],
        linestyle="--",
        linewidth=1.3,
        label=f"Ngưỡng min_valid = {min_valid_dur:.1f}s [PRELIMINARY]",
    )
    ax0.set_xlabel("Thời lượng audio (giây)")
    ax0.set_ylabel("Số bản ghi (record)")
    ax0.set_title(
        f"Phân bố thời lượng audio probe thành công\n(n = {durations.size}/{total_records} record)",
        fontsize=10.2,
        fontweight="bold",
    )
    ax0.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
    ax0.set_axisbelow(True)
    ax0.legend(loc="upper right", fontsize=7.8, frameon=True)

    # Panel 2: Scatter duration vs char_count_original (cùng hàng)
    ax1 = axes[1]
    if corr_durations.size > 0:
        ax1.scatter(
            corr_durations,
            corr_chars,
            color=_PALETTE["blue"],
            edgecolor="white",
            linewidth=0.5,
            s=42,
            alpha=0.85,
            label=f"Cặp hợp lệ cùng hàng (n = {corr_durations.size})",
        )
        r_txt = f"{float(pearson_r):.3f}" if pearson_r is not None else "N/A"
        rho_txt = f"{float(spearman_rho):.3f}" if spearman_rho is not None else "N/A"
        stats_box = (
            f"n cặp = {corr_durations.size}\n"
            f"Pearson r = {r_txt}\n"
            f"Spearman ρ = {rho_txt}\n"
            "(tín hiệu sàng lọc)"
        )
        ax1.text(
            0.03,
            0.97,
            stats_box,
            transform=ax1.transAxes,
            ha="left",
            va="top",
            fontsize=8.3,
            bbox={
                "boxstyle": "round,pad=0.35",
                "facecolor": "white",
                "edgecolor": _PALETTE["slate"],
                "alpha": 0.92,
            },
        )
        ax1.legend(loc="lower right", fontsize=7.8, frameon=True)
    else:
        ax1.text(
            0.5,
            0.5,
            "N/A (n = 0 cặp hợp lệ)",
            ha="center",
            va="center",
            fontsize=11,
            color=_PALETTE["slate"],
        )

    ax1.set_xlabel("Thời lượng audio (giây)")
    ax1.set_ylabel("Số ký tự transcript original (char_count_original)")
    ax1.set_title(
        f"Tương quan thời lượng vs độ dài original\n"
        f"(duration >= {min_valid_dur:.1f}s & original usable; n = {corr_durations.size})",
        fontsize=10.2,
        fontweight="bold",
    )
    ax1.grid(True, linestyle=":", color=_PALETTE["grid"], alpha=0.9)

    fig.suptitle(
        "Hình 05: Phân bố thời lượng audio và tương quan với số ký tự bản tin gốc (nguồn: audio_summary_df)",
        fontsize=11.8,
        fontweight="bold",
    )
    desc = (
        f"Histogram thời lượng audio (n={durations.size}/{total_records}) và scatter với char_count_original "
        f"từ cùng hàng hợp lệ (n={corr_durations.size})."
    )
    return fig, desc


def _render_fig_06_dedup_audit(plt: Any, payload: Mapping[str, Any]) -> tuple[Any, str]:
    hist_raw = _require_mapping(
        payload.get("cluster_size_histogram"), "fig06.cluster_size_histogram"
    )
    if not hist_raw:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig06 requires non-empty cluster_size_histogram.",
        )

    size_counts: dict[int, int] = {}
    for k_raw, v_raw in hist_raw.items():
        sz = _require_non_negative_int(int(k_raw), "fig06.cluster_size")
        cnt = _require_non_negative_int(v_raw, f"fig06.hist[{sz}]")
        if sz < 1:
            raise VisualizationError(
                "figure_data_consistency_error",
                "fig06 cluster_size must be >= 1.",
            )
        size_counts[sz] = cnt

    max_sz = max(size_counts)
    sizes_axis = list(range(1, max_sz + 1))
    counts_axis = [size_counts.get(s, 0) for s in sizes_axis]

    indel_vals = _require_finite_array(
        payload.get("intra_indel_ratios"), "fig06.intra_indel_ratios"
    )
    jaccard_vals = _require_finite_array(
        payload.get("intra_jaccard_ratios"), "fig06.intra_jaccard_ratios"
    )
    expected_pairs = _require_non_negative_int(
        payload.get("total_intra_cluster_pairs"), "fig06.total_intra_cluster_pairs"
    )
    if indel_vals.size != expected_pairs:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig06 intra Indel pair count disagrees with total_intra_cluster_pairs.",
        )
    if jaccard_vals.size > expected_pairs:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig06 Jaccard pair count exceeds total_intra_cluster_pairs.",
        )

    tau_verify = float(payload.get("tau_verify_from_phase02", 0.85))
    review_lower = float(payload.get("review_lower_bound", 0.75))
    chaining_cnt = _require_non_negative_int(
        payload.get("chaining_suspected_cluster_count", 0), "fig06.chaining_count"
    )
    lower_band_cnt = _require_non_negative_int(
        payload.get("lower_band_pair_count", 0), "fig06.lower_band_pair_count"
    )
    missed_cnt = _require_non_negative_int(
        payload.get("suspected_missed_pair_count", 0),
        "fig06.suspected_missed_pair_count",
    )
    inter_scan_mode = str(payload.get("inter_scan_mode", "exact_full"))
    total_clusters = sum(counts_axis)

    fig, axes = plt.subplots(1, 2, figsize=(13.8, 5.4), constrained_layout=True)

    # Panel 1: Số cụm theo kích thước (bao gồm singleton, trục y log, xử lý bin 0)
    ax0 = axes[0]
    bar_colors = [_PALETTE["sky"] if s == 1 else _PALETTE["orange"] for s in sizes_axis]
    bars = ax0.bar(
        sizes_axis,
        counts_axis,
        color=bar_colors,
        edgecolor=_PALETTE["dark"],
        linewidth=0.6,
    )
    ax0.set_yscale("log")
    max_cnt = max(counts_axis) if counts_axis else 1
    ax0.set_ylim(0.6, max(10.0, max_cnt * 3.0))
    ax0.set_xticks(sizes_axis)
    ax0.set_xlabel("Kích thước cụm duplicate_cluster_size (số bản ghi/cụm)")
    ax0.set_ylabel("Số cụm (thang log)")
    ax0.set_title(
        f"Phân bố kích thước cụm (gồm singleton = 1)\n"
        f"Tổng G = {total_clusters} cụm | Nghi chaining = {chaining_cnt}",
        fontsize=10.2,
        fontweight="bold",
    )
    ax0.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
    ax0.set_axisbelow(True)
    for sz, cnt, bar in zip(sizes_axis, counts_axis, bars, strict=True):
        if cnt > 0:
            ax0.text(
                sz,
                cnt * 1.15,
                str(cnt),
                ha="center",
                va="bottom",
                fontsize=8.2,
                fontweight="bold",
            )
        else:
            ax0.text(
                sz,
                0.72,
                "0",
                ha="center",
                va="bottom",
                fontsize=7.6,
                color=_PALETTE["muted"],
            )

    # Panel 2: Boxplot điểm tương đồng nội cụm (không áp ngưỡng Indel sang Jaccard)
    ax1 = axes[1]
    box_data: list[np.ndarray] = []
    box_labels: list[str] = []
    box_colors: list[str] = []
    if indel_vals.size > 0:
        box_data.append(indel_vals)
        box_labels.append(f"Indel ratio\n(fuzz.ratio/100)\nn = {indel_vals.size}")
        box_colors.append(_PALETTE["blue"])
    if jaccard_vals.size > 0:
        box_data.append(jaccard_vals)
        box_labels.append(f"Exact Shingle\nJaccard (N)\nn = {jaccard_vals.size}")
        box_colors.append(_PALETTE["green"])

    if box_data:
        bp = ax1.boxplot(
            box_data,
            tick_labels=box_labels,
            patch_artist=True,
            widths=0.45,
            medianprops={"color": _PALETTE["dark"], "linewidth": 1.6},
            flierprops={
                "marker": "o",
                "markersize": 4.5,
                "markerfacecolor": _PALETTE["orange"],
                "alpha": 0.8,
            },
        )
        for patch, color in zip(bp["boxes"], box_colors, strict=True):
            patch.set_facecolor(color)
            patch.set_alpha(0.65)
            patch.set_edgecolor(_PALETTE["dark"])
        # Chỉ vẽ đoạn tham chiếu tau_verify tại vị trí cột Indel (không kéo ngang sang Jaccard).
        if indel_vals.size > 0:
            ax1.plot(
                [0.62, 1.38],
                [tau_verify, tau_verify],
                color=_PALETTE["orange"],
                linestyle="--",
                linewidth=1.5,
                label=f"τ_verify Phase 02 = {tau_verify:.2f} (chỉ Indel)",
            )
            ax1.legend(loc="lower left", fontsize=7.6, frameon=True)
        ax1.set_ylim(-0.04, 1.08)
    else:
        ax1.text(
            0.5,
            0.5,
            "Không có cụm multi-record (n cặp = 0)",
            ha="center",
            va="center",
            fontsize=10.5,
            color=_PALETTE["slate"],
        )
        ax1.set_ylim(0, 1)

    inter_note = (
        f"Rà soát liên cụm ({inter_scan_mode}):\n"
        f"[{review_lower:.2f}, {tau_verify:.2f}) = {lower_band_cnt} cặp | "
        f"≥ {tau_verify:.2f} = {missed_cnt} cặp"
    )
    ax1.text(
        0.98,
        0.03,
        inter_note,
        transform=ax1.transAxes,
        ha="right",
        va="bottom",
        fontsize=7.3,
        bbox={
            "boxstyle": "round,pad=0.3",
            "facecolor": "white",
            "edgecolor": _PALETTE["slate"],
            "alpha": 0.92,
        },
    )
    ax1.set_ylabel("Điểm tương đồng [0, 1]")
    ax1.set_title(
        f"Tương đồng cặp nội cụm (tổng = {expected_pairs} cặp)\n"
        "Không áp ngưỡng Indel sang Jaccard",
        fontsize=10.2,
        fontweight="bold",
    )
    ax1.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
    ax1.set_axisbelow(True)

    fig.suptitle(
        "Hình 06: Kiểm toán cụm trùng lặp và tương đồng nội cụm (nguồn: dedup_audit)",
        fontsize=11.8,
        fontweight="bold",
    )
    desc = (
        f"Phân bố kích thước {total_clusters} cụm trên trục log và boxplot tương đồng nội cụm "
        f"(Indel n={indel_vals.size}, Jaccard n={jaccard_vals.size}, tổng cặp={expected_pairs})."
    )
    return fig, desc


def _render_fig_07_asr_divergence(
    plt: Any, payload: Mapping[str, Any]
) -> tuple[Any, str]:
    cer = _require_finite_array(payload.get("cer_values"), "fig07.cer_values")
    wer = _require_finite_array(payload.get("wer_values"), "fig07.wer_values")
    lr = _require_finite_array(payload.get("length_ratios"), "fig07.length_ratios")
    if cer.size == 0 or not (cer.size == wer.size == lr.size):
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig07 requires non-empty equal-length CER, WER, and length ratio vectors.",
        )
    if np.any(cer < 0) or np.any(wer < 0) or np.any(lr < 0):
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig07 proxy metrics must be non-negative.",
        )

    cer_bins = [float(b) for b in payload.get("cer_severity_bins", ())]
    if len(cer_bins) != 5:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig07 requires exactly 5 cer_severity_bins boundaries.",
        )
    ext_min = float(payload.get("extreme_length_ratio_min", 0.5))
    ext_max = float(payload.get("extreme_length_ratio_max", 2.0))
    n_pairs = int(cer.size)

    fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.9), constrained_layout=True)

    # Panel 1: CER proxy (không cắt về [0, 1])
    ax0 = axes[0]
    bins_cer = min(28, max(6, int(math.sqrt(n_pairs) * 2)))
    ax0.hist(
        cer,
        bins=bins_cer,
        color=_PALETTE["blue"],
        edgecolor=_PALETTE["dark"],
        linewidth=0.5,
    )
    cer_labels_txt = ", ".join(f"{b:g}" for b in cer_bins[1:])
    for b_idx, b_val in enumerate(cer_bins[1:], start=1):
        ax0.axvline(
            b_val,
            color=_PALETTE["orange"],
            linestyle="--",
            linewidth=1.0,
            alpha=0.9,
            label=f"Mốc dải CER: {cer_labels_txt}" if b_idx == 1 else None,
        )
    n_cer_gt1 = int(np.sum(cer > 1.0))
    ax0.set_xlabel("pair_cer_proxy (KHÔNG cắt về [0, 1])")
    ax0.set_ylabel("Số cặp (paired record)")
    ax0.set_title(
        f"CER proxy (n = {n_pairs})\nSố cặp > 1.0: {n_cer_gt1} | Max = {cer.max():.2f}",
        fontsize=10,
        fontweight="bold",
    )
    ax0.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
    ax0.set_axisbelow(True)
    ax0.legend(loc="upper right", fontsize=7.6, frameon=True)

    # Panel 2: WER proxy (không cắt về [0, 1])
    ax1 = axes[1]
    bins_wer = min(28, max(6, int(math.sqrt(n_pairs) * 2)))
    ax1.hist(
        wer,
        bins=bins_wer,
        color=_PALETTE["green"],
        edgecolor=_PALETTE["dark"],
        linewidth=0.5,
    )
    n_wer_gt1 = int(np.sum(wer > 1.0))
    ax1.set_xlabel("pair_wer_proxy (KHÔNG cắt về [0, 1])")
    ax1.set_ylabel("Số cặp (paired record)")
    ax1.set_title(
        f"WER proxy (n = {n_pairs})\nSố cặp > 1.0: {n_wer_gt1} | Max = {wer.max():.2f}",
        fontsize=10,
        fontweight="bold",
    )
    ax1.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
    ax1.set_axisbelow(True)

    # Panel 3: Tỷ lệ độ dài len(original) / len(edited)
    ax2 = axes[2]
    bins_lr = min(28, max(6, int(math.sqrt(n_pairs) * 2)))
    ax2.hist(
        lr,
        bins=bins_lr,
        color=_PALETTE["purple"],
        edgecolor=_PALETTE["dark"],
        linewidth=0.5,
    )
    ax2.axvline(
        ext_min,
        color=_PALETTE["orange"],
        linestyle="--",
        linewidth=1.2,
        label=f"min = {ext_min:g} [PRELIMINARY]",
    )
    ax2.axvline(
        ext_max,
        color=_PALETTE["blue"],
        linestyle=":",
        linewidth=1.3,
        label=f"max = {ext_max:g} [PRELIMINARY]",
    )
    ax2.set_xlabel("pair_length_ratio = len(original) / len(edited)")
    ax2.set_ylabel("Số cặp (paired record)")
    ax2.set_title(
        f"Tỷ lệ độ dài cặp (n = {n_pairs})\nMax = {lr.max():.2f}",
        fontsize=10,
        fontweight="bold",
    )
    ax2.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.9)
    ax2.set_axisbelow(True)
    ax2.legend(loc="upper right", fontsize=7.6, frameon=True)

    fig.suptitle(
        "Hình 07: Phân bố độ lệch transcript (tín hiệu sàng lọc proxy — KHÔNG phải tỷ lệ lỗi engine ASR đã xác minh)",
        fontsize=11.4,
        fontweight="bold",
    )
    desc = (
        f"Histogram CER proxy, WER proxy (giữ nguyên giá trị >1.0) và tỷ lệ độ dài "
        f"trên n={n_pairs} cặp transcript hợp lệ (5 mốc CER: {cer_bins})."
    )
    return fig, desc


def _render_fig_08_topic_discovery(
    plt: Any, payload: Mapping[str, Any]
) -> tuple[Any, str]:
    k_evaluated = sorted(
        {
            _require_non_negative_int(k, "fig08.k_eval")
            for k in payload.get("k_values_evaluated", ())
        }
    )
    k_skipped = sorted(
        {
            _require_non_negative_int(k, "fig08.k_skip")
            for k in payload.get("k_values_skipped", ())
        }
    )
    if not k_evaluated:
        raise VisualizationError(
            "figure_data_consistency_error",
            "fig08 requires at least one evaluated K.",
        )

    model_level = _require_mapping(payload.get("model_level_metrics"), "fig08.metrics")
    topic_sizes = _require_mapping(payload.get("topic_sizes"), "fig08.topic_sizes")
    unassigned_map = _require_mapping(
        payload.get("unassigned_counts"), "fig08.unassigned_counts"
    )
    status_map = _require_mapping(payload.get("model_statuses"), "fig08.model_statuses")
    n_fit = _require_non_negative_int(payload.get("n_fit", 0), "fig08.n_fit")
    clusters_used = _require_non_negative_int(
        payload.get("clusters_used", 0), "fig08.clusters_used"
    )

    # Đối chiếu sum(topic_size) + unassigned == n_fit cho từng (model, K) đã fit.
    for model_name in ("kmeans", "nmf"):
        for k in k_evaluated:
            key = (model_name, k)
            st = str(status_map.get(key, "skipped"))
            sizes_dict = topic_sizes.get(key)
            if st == "skipped":
                continue
            if not isinstance(sizes_dict, Mapping) or len(sizes_dict) != k:
                raise VisualizationError(
                    "figure_data_consistency_error",
                    f"fig08 topic_sizes missing or incomplete for ({model_name}, K={k}).",
                )
            unassigned = _require_non_negative_int(
                unassigned_map.get(key, 0), f"fig08.unassigned[{model_name},{k}]"
            )
            size_sum = sum(
                _require_non_negative_int(v, f"fig08.size[{model_name},{k},{t}]")
                for t, v in sizes_dict.items()
            )
            if size_sum + unassigned != n_fit:
                raise VisualizationError(
                    "figure_data_consistency_error",
                    f"fig08 sum(topic_size)+unassigned ({size_sum}+{unassigned}) != n_fit ({n_fit}) for ({model_name}, K={k}).",
                )

    all_k_sorted = sorted(set(k_evaluated) | set(k_skipped))
    # Chia khối tối đa 3 giá trị K mỗi hàng để tránh nhồi 6 subplot (K=6..16) vào cùng 1 hàng gây chồng lấp.
    n_k_cols = min(3, max(1, len(k_evaluated)))
    k_blocks = [
        k_evaluated[i : i + n_k_cols] for i in range(0, len(k_evaluated), n_k_cols)
    ]
    n_size_rows = 2 * len(k_blocks)
    fig_height = 5.4 + 2.35 * float(n_size_rows)
    fig = plt.figure(figsize=(16.2, fig_height), constrained_layout=True)
    gs = fig.add_gridspec(
        1 + n_size_rows, 3, height_ratios=[1.55] + [1.0] * n_size_rows
    )

    # Hàng 1: 3 biểu đồ đường theo K, tách thang đo & chiều tốt hơn rõ ràng
    def _plot_metric_panel(
        ax: Any,
        *,
        title: str,
        ylabel: str,
        series: Sequence[tuple[str, str, str, str, list[float]]],
        ylim: tuple[float, float] | None = None,
    ) -> None:
        has_any = False
        for label, color, linestyle, marker, ys in series:
            y_arr = np.asarray(ys, dtype=np.float64)
            if np.any(np.isfinite(y_arr)):
                has_any = True
            ax.plot(
                all_k_sorted,
                y_arr,
                color=color,
                linestyle=linestyle,
                marker=marker,
                markersize=6.5,
                linewidth=1.8,
                label=label,
            )
        if not has_any:
            ax.text(
                0.5,
                0.5,
                "N/A (không có giá trị hợp lệ)",
                transform=ax.transAxes,
                ha="center",
                va="center",
                fontsize=9.5,
                color=_PALETTE["slate"],
            )
        if k_skipped:
            for ks in k_skipped:
                ax.axvline(ks, color=_PALETTE["muted"], linestyle=":", linewidth=1.0)
        ax.set_xticks(all_k_sorted)
        ax.set_xlabel("Số chủ đề K (không tự chọn K tối ưu)")
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontsize=9.8, fontweight="bold")
        if ylim is not None:
            ax.set_ylim(*ylim)
        ax.grid(True, linestyle=":", color=_PALETTE["grid"], alpha=0.9)
        ax.legend(fontsize=7.6, frameon=True)

    km_sil = [
        float(model_level.get(("kmeans", k), {}).get("metric_value"))
        if model_level.get(("kmeans", k), {}).get("metric_value") is not None
        else float("nan")
        for k in all_k_sorted
    ]
    nmf_err = [
        float(model_level.get(("nmf", k), {}).get("metric_value"))
        if model_level.get(("nmf", k), {}).get("metric_value") is not None
        else float("nan")
        for k in all_k_sorted
    ]
    km_stab = [
        float(model_level.get(("kmeans", k), {}).get("stability_hungarian"))
        if model_level.get(("kmeans", k), {}).get("stability_hungarian") is not None
        else float("nan")
        for k in all_k_sorted
    ]
    nmf_stab = [
        float(model_level.get(("nmf", k), {}).get("stability_hungarian"))
        if model_level.get(("nmf", k), {}).get("stability_hungarian") is not None
        else float("nan")
        for k in all_k_sorted
    ]

    _plot_metric_panel(
        fig.add_subplot(gs[0, 0]),
        title="K-Means: Euclidean Silhouette\n(Cao hơn tốt hơn; khoảng trống = không hợp lệ)",
        ylabel="Silhouette score [-1, 1]",
        series=[("K-Means Silhouette", _PALETTE["blue"], "-", "o", km_sil)],
        ylim=(-1.05, 1.05),
    )
    _plot_metric_panel(
        fig.add_subplot(gs[0, 1]),
        title="NMF: Sai số tái dựng Frobenius\n(Thấp hơn tái dựng tốt hơn; không chọn K tự động)",
        ylabel="Frobenius reconstruction error [0, +∞)",
        series=[("NMF Frobenius error", _PALETTE["orange"], "--", "s", nmf_err)],
    )
    _plot_metric_panel(
        fig.add_subplot(gs[0, 2]),
        title="Độ ổn định Hungarian (Jaccard từ khóa)\n(Cao hơn ổn định hơn; giữa các seed)",
        ylabel="Stability Hungarian [0, 1]",
        series=[
            ("K-Means", _PALETTE["blue"], "-", "o", km_stab),
            ("NMF", _PALETTE["orange"], "--", "s", nmf_stab),
        ],
        ylim=(-0.05, 1.08),
    )

    # Hàng kích thước chủ đề: mỗi khối tối đa 3 cột K × 2 hàng (K-Means, NMF).
    for block_idx, k_chunk in enumerate(k_blocks):
        for m_idx, (model_name, model_label, color) in enumerate(
            (
                ("kmeans", "K-Means", _PALETTE["blue"]),
                ("nmf", "NMF", _PALETTE["orange"]),
            )
        ):
            grid_row = 1 + block_idx * 2 + m_idx
            for k_idx, k in enumerate(k_chunk):
                ax = fig.add_subplot(gs[grid_row, k_idx])
                key = (model_name, k)
                st = str(status_map.get(key, "skipped"))
                if st == "skipped":
                    ax.text(
                        0.5,
                        0.5,
                        "Skipped\n(không khả thi)",
                        transform=ax.transAxes,
                        ha="center",
                        va="center",
                        fontsize=7.8,
                        color=_PALETTE["slate"],
                    )
                    ax.set_title(f"{model_label} K={k} [skipped]", fontsize=8.3)
                    ax.set_xticks([])
                    ax.set_yticks([])
                    continue

                sizes_dict = topic_sizes[key]
                unassigned = int(unassigned_map.get(key, 0))
                topic_nos = list(range(1, k + 1))
                vals = [int(sizes_dict.get(t, 0)) for t in topic_nos]
                labels = [f"T{t}" for t in topic_nos]
                colors_bar = [color] * k
                if unassigned > 0:
                    vals.append(unassigned)
                    labels.append("NA")
                    colors_bar.append(_PALETTE["muted"])

                xpos = np.arange(len(vals))
                ax.bar(
                    xpos,
                    vals,
                    color=colors_bar,
                    edgecolor=_PALETTE["dark"],
                    linewidth=0.45,
                )
                dense_bars = len(vals) > 8
                ax.set_xticks(xpos)
                if dense_bars:
                    ax.set_xticklabels(
                        labels,
                        fontsize=6.3,
                        rotation=55,
                        ha="right",
                        rotation_mode="anchor",
                    )
                else:
                    ax.set_xticklabels(labels, fontsize=7.0, rotation=0)
                max_v = max(vals) if vals else 1
                topic_only_vals = [int(sizes_dict.get(t, 0)) for t in topic_nos]
                min_topic = min(topic_only_vals) if topic_only_vals else 0
                max_topic = max(topic_only_vals) if topic_only_vals else 0
                ax.set_ylim(0, max(1, max_v) * (1.16 if dense_bars else 1.28) + 0.3)
                if not dense_bars:
                    for xi, vi in zip(xpos, vals, strict=True):
                        ax.text(
                            xi,
                            vi + max(1, max_v) * 0.03,
                            str(vi),
                            ha="center",
                            va="bottom",
                            fontsize=6.6,
                        )
                tag = (
                    " [caution]"
                    if st == "completed_with_caution"
                    else (" [degen]" if st == "degenerate" else "")
                )
                if dense_bars:
                    ax.set_title(
                        f"{model_label} K={k}{tag} (n={n_fit}, {min_topic}–{max_topic})",
                        fontsize=8.2,
                        fontweight="bold",
                    )
                else:
                    ax.set_title(
                        f"{model_label} K={k}{tag} (n={n_fit})",
                        fontsize=8.2,
                        fontweight="bold",
                    )
                if k_idx == 0:
                    ax.set_ylabel("Số cụm")
                ax.grid(axis="y", linestyle=":", color=_PALETTE["grid"], alpha=0.8)
                ax.set_axisbelow(True)

    skip_txt = f" | K bỏ qua: {k_skipped}" if k_skipped else ""
    fig.suptitle(
        f"Hình 08: Đánh giá K-Means / NMF theo K (clusters_used={clusters_used}, n_fit={n_fit}{skip_txt}) — "
        "CHƯA CHỐT K TỐI ƯU, CHƯA ĐÓNG BĂNG TAXONOMY",
        fontsize=11.0,
        fontweight="bold",
    )
    desc = (
        f"Chỉ số đánh giá cấp (model, K) tách thang đo và kích thước topic cho K={k_evaluated} "
        f"(clusters_used={clusters_used}, n_fit={n_fit}, NA=unassigned)."
    )
    return fig, desc


_RENDERERS = {
    "01_modality_coverage": _render_fig_01_modality_coverage,
    "02_quality_flags_and_cooccurrence": _render_fig_02_quality_flags,
    "03_transcript_length_distribution": _render_fig_03_transcript_lengths,
    "04_token_overflow_comparison": _render_fig_04_token_overflow,
    "05_audio_duration_and_correlation": _render_fig_05_audio_duration_and_corr,
    "06_dedup_cluster_and_similarity": _render_fig_06_dedup_audit,
    "07_asr_divergence_distribution": _render_fig_07_asr_divergence,
    "08_topic_k_selection_and_sizes": _render_fig_08_topic_discovery,
}


def render_all_figures(
    outputs: Mapping[str, Any],
    figures_dir: Path,
    config: VisualizationConfig,
) -> list[GeneratedFigure]:
    """Vẽ tối đa 8 biểu đồ PNG từ dữ liệu số đã kiểm định và lưu nguyên tử vào `figures_dir`."""
    if not isinstance(outputs, Mapping):
        raise VisualizationError(
            "invalid_figure_payload",
            "outputs must be a mapping from canonical figure keys to numeric payloads.",
        )
    if not isinstance(config, VisualizationConfig):
        raise VisualizationError(
            "invalid_visualization_config",
            "config must be a validated VisualizationConfig instance.",
        )
    if config.figure_format != "png":
        raise VisualizationError(
            "unsupported_figure_format",
            "Step 09 only supports PNG figure export.",
        )

    out_dir = Path(figures_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Xác định trước có ít nhất 1 hình cần vẽ để giữ nạp lười Matplotlib thực sự.
    active_specs: list[tuple[str, str, str, str, Mapping[str, Any]]] = []
    for key, filename, source_mod, title in CANONICAL_FIGURE_SPECS:
        payload = outputs.get(key)
        if payload is None:
            continue
        payload_map = _require_mapping(payload, key)
        if bool(payload_map.get("skip", False)):
            continue
        active_specs.append((key, filename, source_mod, title, payload_map))

    if not active_specs:
        return []

    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt

    dpi = int(config.dpi)
    font_family = str(config.font_family)
    rc_overrides = {
        "figure.dpi": dpi,
        "savefig.dpi": dpi,
        "figure.constrained_layout.h_pad": 0.08,
        "figure.constrained_layout.w_pad": 0.06,
        "figure.constrained_layout.hspace": 0.06,
        "figure.constrained_layout.wspace": 0.04,
        "font.family": "sans-serif",
        "font.sans-serif": [font_family, "DejaVu Sans"],
        "axes.unicode_minus": False,
        "axes.edgecolor": _PALETTE["slate"],
        "axes.linewidth": 0.8,
    }

    generated: list[GeneratedFigure] = []
    with matplotlib.rc_context(rc_overrides):
        for key, filename, source_mod, title, payload_map in active_specs:
            renderer = _RENDERERS[key]
            fig = None
            fignums_before_item = set(plt.get_fignums())
            try:
                fig, desc = renderer(plt, payload_map)
                target_path = out_dir / filename
                _save_figure_atomic(fig, target_path, dpi=dpi)
            except (VisualizationError, KeyboardInterrupt):
                raise
            except (OSError, RuntimeError, ValueError) as exc:
                raise VisualizationError(
                    "figure_render_failed",
                    f"Failed while rendering PNG figure {filename}.",
                ) from exc
            finally:
                if fig is not None:
                    plt.close(fig)
                # Chỉ đóng các figure phát sinh bởi chính lượt gọi này; tuyệt đối không dùng plt.close("all").
                for fig_num in list(plt.get_fignums()):
                    if fig_num not in fignums_before_item:
                        plt.close(fig_num)
            generated.append(
                GeneratedFigure(
                    filename=filename,
                    path=target_path,
                    description=desc,
                    source_module=source_mod,
                    title=title,
                )
            )
    return generated
