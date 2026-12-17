# VOV Exploratory Data Analysis (`vov_data_analysis`)

**Trạng thái:** Đang triển khai **Step 01 (Foundation, Config, Schemas, Loader & CLI Base)** — Giai đoạn 03 của [VOV-TopicLens](../README.md).
- Các bước **Step 02–10** (8 module phân tích, `visualization.py`, `report.py`, `pipeline.py`, 4 notebook và chạy EDA cục bộ) **chưa triển khai**.
- Toàn bộ **Decision Gates 1–4** đang ở trạng thái **`pending`**; Step 01 hiện mới chỉ nghiệm thu kỹ thuật trên **dữ liệu tổng hợp (synthetic), offline**.

---

## 1. Thành phần đã có tại Step 01 & Giới hạn Phạm vi

| Thành phần | Trạng thái | Vai trò |
| --- | --- | --- |
| `vov_data_analysis/__init__.py` | Hoàn thiện Step 01 | PEP 562 lazy re-export (`__version__ = "0.1.0"`); không nạp sớm `pandas`/`sklearn`/`matplotlib`/`schemas`. Chưa export `run_eda_pipeline`. |
| `vov_data_analysis/config.py` | Hoàn thiện Step 01 (Rev 01) | Nạp và kiểm định `AnalysisConfig` (`CLI > local YAML > example YAML`), snapshot đầy đủ tham số an toàn (loại `paths.*`, `local_path`, `logging.level`) qua SHA-256 chuẩn tắc, chặn chuyển hướng `artifacts`/`artifacts/reports` cả trong và ngoài repo. |
| `vov_data_analysis/schemas.py` | Hoàn thiện Step 01 (Rev 01) | Hợp đồng Pydantic v2 (`TechnicalStatus`, `ReviewStatus`, `ModuleRunState`, 6 giá trị `CategoryAuditStatus` ràng buộc liên trường, `is_trial_input` khớp `input_fingerprints`, `not_run` cần `reason`, `manual_review/` bắt buộc `local_only_sensitive`), chặn chuyển hướng `schemas/` và sinh JSON Schema Draft 2020-12. |
| `vov_data_analysis/loader.py` | Hoàn thiện Step 01 (Rev 01) | Cổng nhập duy nhất qua `verify_published_outputs()` từ GĐ 02, chặn `verify A / read B`, chặn `trial` mặc định, khóa SHA-256 summary trước/sau verify (`summary_modified_during_load`) + streaming JSONL hash guard, cô lập dữ liệu qua `LoadedCorpus.dataframe_copy()`. |
| `configs/analysis.example.yaml` | Hoàn thiện Step 01 | Cấu hình mẫu chuẩn hóa (`seed: 42`, PhoBERT 256/`pyvi`, BamiBERT 2048/`none`, XLM-R 512/`none`). |
| `schemas/eda_report.schema.json` | Sinh tự động | JSON Schema Draft 2020-12 sinh nguyên tử từ `EdaSummaryReport`. |
| `scripts/run_eda.py` | CLI nền Step 01 | Chỉ hỗ trợ `--help`, `--validate-config`, `--verify-inputs`, `--dry-run`. Chưa có `--modules`, `--report-only`, chạy phân tích hoặc xuất báo cáo. |

---

## 2. Phụ thuộc (`vov_data_analysis/requirements.txt`)

- **Core EDA (đã cài vào `.venv/` gốc):** `pydantic>=2.7,<3`, `PyYAML>=6.0,<7`, `pandas>=2.2,<3`, `numpy>=1.26,<3`, `scipy>=1.13,<2`, `matplotlib>=3.9,<4`, `seaborn>=0.13,<1`, `scikit-learn>=1.5,<2`, `mutagen>=1.47,<2`, `jupyterlab>=4.2,<5`, `nbformat>=5.10,<6`. Đã loại bỏ `jiwer`.
- **Optional exact tokenizer (chưa cài tại Step 01 — dùng cho Step 05):** `transformers`, `tokenizers`, `pyvi`, `sentencepiece` (đang chú thích trong `requirements.txt`).
- **Optional system binary:** `FFmpeg / ffprobe` (chỉ dùng dự phòng tùy chọn nếu `mutagen` không đọc được định dạng đặc biệt).

---

## 3. Quy tắc Cấu hình & Trộn YAML

- Thứ tự ưu tiên: **Cờ CLI > `configs/analysis.local.yaml` > `configs/analysis.example.yaml`** (`auto_discover_local=False` mặc định trong CLI; file cục bộ chỉ được nạp khi truyền `--local-config`).
- **Quy tắc trộn `token_analysis.models`:** Không thay thế cả danh sách như list thông thường mà **trộn theo khóa `name`** (giữ nguyên các mô hình khác và các thuộc tính không bị ghi đè; từ chối trùng `name` trong cùng một tầng). Các list thông thường (như `k_values`, `comparison_thresholds`, `cer_severity_bins`) thay thế toàn bộ.
- `output_dir` mặc định là `artifacts/reports/eda_v1`, bắt buộc phân giải vào thư mục con hợp lệ bên dưới `artifacts/reports/` (kiểm tra cả anchor `artifacts` và `artifacts/reports`, chặn `..`, ổ đĩa Windows, UNC, `data/`, `vov_data_collector/` và symlink/junction thoát repo root).

---

## 4. Cô lập Đầu vào, Bảo mật & Sinh JSON Schema

- **Chống verify A / read B & TOCTOU:** `load_verified_corpus()` khóa kích thước + SHA-256 của `preprocessing_summary.json` cả **trước và sau** khi gọi `verify_published_outputs()` (`allow_partial=False`, không truyền `preprocessing.example.yaml`), ép đường dẫn `processed_records_path` và `interim_meta_path` khớp chính xác với artifact được chứng thực, và kiểm tra lại SHA-256 trên chính những byte JSONL đã parse.
- **Bảo vệ nhãn, anchor & snapshot cấu hình:**
  - Mọi artifact có `kind="manual_review"` hoặc nằm trong `manual_review/` bắt buộc mang `sensitivity="local_only_sensitive"`; `kind="manual_review"` bắt buộc nằm dưới `manual_review/`.
  - `artifacts`, `artifacts/reports` và `schemas/` phải phân giải về đúng vị trí dưới `repo_root` (chặn chuyển hướng sang thư mục khác kể cả trong repo như `scripts/`).
  - `SafeAnalysisConfigSnapshot` chụp tường minh mọi tham số phân tích & xuất artifact, sắp xếp khóa chuẩn tắc (bất biến thứ tự khai báo), loại trừ có chủ đích `paths.*`, `local_path` và `logging.level`.
  - Hợp đồng `CategoryAuditResult` kiểm tra tính nhất quán liên trường của cả 6 trạng thái (lưu ý: logic xác nhận bao phủ toàn nguồn cho `confirmed_unavailable_in_source` thuộc Step 02).
- **Cô lập bảng dữ liệu (`LoadedCorpus.dataframe_copy()`):** `LoadedCorpus` không phơi bày thuộc tính `.df` khả biến công khai. Mỗi lần gọi `.dataframe_copy()` dựng mới một `pd.DataFrame` từ bản ghi bất biến, chuyển `quality_flags` sang `tuple` và sao chép đệ quy các trường dạng `dict`/`list` (`original_state`, `edited_state`, `audio_state`).
- **An toàn thông tin:** Lỗi đầu vào được gói gọn trong `InputIntegrityError`; không xuất transcript, tiêu đề, `local_key`, `local_path` hay đường dẫn máy cá nhân ra `SafeAnalysisConfigSnapshot`, console hoặc báo cáo.

---

## 5. Cách sử dụng CLI & Kiểm thử Step 01

```powershell
# Kiểm tra CLI và cấu hình (từ thư mục gốc VOV-TopicLens):
.\.venv\Scripts\python.exe scripts/run_eda.py --help
.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --validate-config

# Sinh lại JSON Schema không phát sinh RuntimeWarning:
.\.venv\Scripts\python.exe -W error::RuntimeWarning -m vov_data_analysis.schemas --output schemas/eda_report.schema.json

# Chạy bộ test tổng hợp offline của Step 01 (bao gồm gói `tests/analysis/__init__.py` tránh trùng tên khi chạy gộp với Phase 02):
.\.venv\Scripts\python.exe -m pytest tests/analysis/ -q -rs
```

> Lưu ý: Tại Step 01, không chạy `--verify-inputs`, `--dry-run` hay EDA trên dữ liệu VOV thật trong kiểm thử tự động; toàn bộ nghiệm thu kỹ thuật sử dụng fixture tổng hợp trong `tests/fixtures/synthetic/analysis_processed_sample.jsonl` và repo giả lập cô lập trong `tmp_path`.

---

## Lưu ý Bảo mật & Các Việc Chưa Chạy

- `artifacts/reports/` và `configs/analysis.local.yaml` bị `.gitignore` loại trừ; tuyệt đối không đưa trích đoạn transcript thô lên Git.
- Chưa triển khai Step 02–10 (`category_audit`, `dedup_audit`, `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `asr_analysis`, `topic_discovery`, `visualization`, `report`, `pipeline`, 4 notebooks) và chưa thực hiện bất kỳ lượt chạy EDA thật hay phê duyệt Decision Gate nào.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
