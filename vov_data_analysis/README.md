# VOV Exploratory Data Analysis (`vov_data_analysis`)

**Trạng thái:** Đang ở **Step 02 • Revision 02 (Pipeline & Partial Report Foundation)** trên **dữ liệu tổng hợp (synthetic), offline** — Giai đoạn 03 của [VOV-TopicLens](../README.md). Chưa tự nghiệm thu Step 02, đang chờ review.
- Các bước **Step 03–10** (7 module phân tích nghiệp vụ, `visualization.py`, hoàn thiện full report + tái sử dụng 4 lớp, 4 notebook và chạy EDA cục bộ trên dữ liệu thật) **chưa triển khai**.
- **Trạng thái Decision Gates:**
  - **Decision Gate 1:** Đã đóng do thay đổi phạm vi (`N/A — chủ dự án loại nhãn chuyên mục cũ khỏi phạm vi, chưa khảo sát nguồn`). Không đọc/probe `manifest.jsonl`, không dùng `existing_category`.
  - **Decision Gates 2, 3, 4:** Đang ở trạng thái **`pending`** (chưa chạy trên dữ liệu thật, không tự phê duyệt).

---

## 1. Quy tắc 7 / 0 / 8 & Thành phần đã có

- **7 module phân tích thuộc phạm vi (`ACTIVE_ANALYSIS_MODULES`):** `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis`, `topic_discovery`.
- **0 module nghiệp vụ đã nối ở Step 02:** Production registry `_build_module_registry()` trả về rỗng (`{}`). Không tạo module nghiệp vụ giả hoặc demo runner trong code sản phẩm; đường chạy điều phối E2E ở Step 02 được kiểm chứng bằng **test double** tiêm trong `tests/analysis/` trên `tmp_path`. Module nghiệp vụ thực đầu tiên là `dedup_audit` ở Step 03.
- **8 bản ghi trạng thái chuẩn hóa (`CANONICAL_ANALYSIS_MODULES`):** Mọi báo cáo `EdaSummaryReport` và `RunMetadata` luôn ghi đủ 8 `ModuleExecutionRecord` theo thứ tự chuẩn:
  - `category_audit` (`EXCLUDED_SCOPE_MODULES`): luôn ghi `status="skipped"`, `duration_sec=None`, `reason="excluded_by_project_scope"`, `resource_fingerprints={}` và `EdaSummaryReport.category_audit=None`.
  - Các module hoạt động chưa chọn hoặc chưa triển khai: ghi `status="not_run"`, `duration_sec=None`, kèm mã `reason` sạch (`"module_not_registered"`, `"not_selected_for_partial_run"`, `"disabled_in_config"`), và trường kết quả tương ứng là `None`.
  - Các module hoạt động hoàn tất: ghi `status="completed"` (hoặc `"skipped"` cho trường hợp hợp lệ như `token_analysis`), `duration_sec >= 0.0` đo bằng `time.monotonic()`, và đối tượng kết quả Pydantic đúng kiểu.

| Thành phần | Trạng thái | Vai trò |
| --- | --- | --- |
| `vov_data_analysis/__init__.py` | Hoàn thiện Step 01 | PEP 562 lazy re-export (`__version__ = "0.1.0"`); không nạp sớm `pandas`/`sklearn`/`matplotlib`. Import trực tiếp `vov_data_analysis.pipeline.run_eda_pipeline`. |
| `vov_data_analysis/config.py` | Hoàn thiện Step 01 (Rev 01) | Nạp & kiểm định `AnalysisConfig` (`CLI > local YAML > example YAML`), SHA-256 chuẩn tắc `SafeAnalysisConfigSnapshot` (loại `paths.*`, `local_path`, `logging.level`), chặn chuyển hướng `artifacts`/`artifacts/reports`. |
| `vov_data_analysis/schemas.py` | Hoàn thiện Step 01 (Rev 01) | Hợp đồng Pydantic v2 (`TechnicalStatus`, `ReviewStatus`, `ModuleRunState`, `EdaSummaryReport`, `RunMetadata`, `EdaOutputManifest`), chặn chuyển hướng `schemas/` và sinh JSON Schema Draft 2020-12. |
| `vov_data_analysis/loader.py` | Hoàn thiện Step 01 (Rev 01) | Cổng nhập duy nhất qua `verify_published_outputs()`, chặn `verify A / read B` & TOCTOU & `trial` mặc định, cô lập DataFrame qua `LoadedCorpus.dataframe_copy()`. |
| `vov_data_analysis/pipeline.py` | **Step 02 (Rev 02)** | Tách 7/0/8, kiểm chọn `--modules` & đích partial trước I/O, nạp `load_verified_corpus()` 1 lần, khóa bất biến `effective_config`/`seed`/`snapshot`/`output_dir` và cấp bản sao sâu config/DataFrame cho từng runner, xác thực kiểu container ở biên runner, gắn chặt `PublicTableSchema` tại từng runner trước khi gộp, áp dụng bộ lọc giá trị nguồn & mã chẩn đoán sạch. |
| `vov_data_analysis/report.py` | **Step 02 (Rev 02)** | Bộ ghi `partial` nguyên tử (`publish_partial_outputs`): khóa `eda_v1`, chặn symlink/junction/alias nội bộ (`aliasB -> snapshotA`), kiểm định metadata (`run_id`, semver, hex `git_commit`, chuẩn UTC, `seed`), phân biệt theo ngữ cảnh khóa/mã hệ thống với trường động, chặn dữ liệu nguồn ở tên file (`tables/` & `manual_review/`), header cột công khai & dữ liệu ô, từ chối `PublicTableSchema` mồ côi/trùng tên/sai kiểu, chống TOCTOU, backup/rollback trước `OSError` và `KeyboardInterrupt`, ghi `eda_manifest.json` cuối cùng. |
| `scripts/run_eda.py` | **Step 02 (Rev 01/02)** | CLI mỏng (`allow_abbrev=False`): `--validate-config`, `--verify-inputs`, `--dry-run`, `--modules` (chỉ nhận 1 lần/lệnh), `--force-overwrite`, ẩn dữ liệu người dùng khi lỗi argparse, ánh xạ mã thoát `0`/`1`/`2`/`130`. |
| `configs/analysis.example.yaml` | Hoàn thiện Step 01 | Cấu hình mẫu (`seed: 42`, PhoBERT 256/`pyvi`, BamiBERT 2048/`none`, XLM-R 512/`none`). Khóa `category_audit` giữ nguyên để tương thích Step 01 nhưng bị bỏ qua khi điều phối và không đọc `manifest.jsonl`. |
| `schemas/eda_report.schema.json` | Sinh tự động Step 01 | JSON Schema Draft 2020-12 của `EdaSummaryReport`. |

---

## 2. Phụ thuộc (`vov_data_analysis/requirements.txt`)

- **Core EDA (đã cài vào `.venv/` gốc):** `pydantic>=2.7,<3`, `PyYAML>=6.0,<7`, `pandas>=2.2,<3`, `numpy>=1.26,<3`, `scipy>=1.13,<2`, `matplotlib>=3.9,<4`, `seaborn>=0.13,<1`, `scikit-learn>=1.5,<2`, `mutagen>=1.47,<2`, `jupyterlab>=4.2,<5`, `nbformat>=5.10,<6`. Không thêm dependency mới ở Step 02.
- **Optional exact tokenizer (chưa cài — dùng cho Step 05):** `transformers`, `tokenizers`, `pyvi`, `sentencepiece`.

---

## 3. Hợp đồng CLI, Mã thoát & Xuất Partial

### Chế độ CLI (`scripts/run_eda.py`)

| Tổ hợp lệnh | Mã thoát | Hành vi kiểm chứng ở Step 02 (Rev 02) |
| --- | --- | --- |
| `--help` | `0` | Hiển thị đủ cờ gồm `--modules`, `--force-overwrite`, `--allow-trial-input`; không đọc dữ liệu. |
| `--validate-config` | `0` | Kiểm định YAML và path guard; phân biệt `yaml_enabled_keys`, `active_scope_modules=7`, `registered_runners`; không đọc corpus hay ghi đĩa. |
| `--verify-inputs` | `0` | Gọi `load_verified_corpus()` đúng 1 lần trên fixture hợp lệ; in `[VERIFY-INPUTS]`; không xuất file. |
| `--dry-run` (độc lập) | `0` | Nạp/xác minh corpus 1 lần, báo `registered_runners` hợp lệ (`[none]` khi chưa nối runner), không chạy runner, không tạo thư mục đầu ra. |
| `--modules ...` (truyền 1 lần, khi có runner hợp lệ) + `--output-dir artifacts/reports/<run_tag>` | `0` | Chạy trên bản sao `model_copy(deep=True)` của config và `dataframe_copy()`, xuất bộ `partial` và `eda_manifest.json` cuối cùng. |
| Thiếu mode, mode xung đột, **lặp cờ `--modules`**, `--force-overwrite` sai ngữ cảnh, cờ viết tắt/lạ, `--modules category_audit`/tên lạ/chưa nối, đích `eda_v1` hoặc alias | `2` | Từ chối **trước I/O** với thông báo sạch (không in nguyên văn cờ/giá trị người dùng, không gọi loader/runner/publisher). |
| Lỗi toàn vẹn đầu vào, trial chưa bật `--allow-trial-input`, runner ném lỗi/sai model/sai kiểu container/schema bảng mồ côi hoặc trùng/rò rỉ giá trị nguồn (tên file, header, metadata, ô)/trùng tên bảng, từ chối ghi đè/TOCTOU hoặc `PermissionError` filesystem | `1` | Không traceback hoặc lộ transcript/title/`local_key`/đường dẫn cá nhân; bảo toàn bản cũ hợp lệ nếu có. |
| Tín hiệu ngắt `KeyboardInterrupt` (Ctrl+C) | `130` | Kích hoạt dọn staging/khôi phục backup bản cũ nếu đã chuyển bước trước khi thoát sạch với mã `130`. |

### Hợp đồng bộ `partial`, Bảo toàn TOCTOU & Ranh giới An toàn Dữ liệu (`report.py`)

- **Đích ghi bắt buộc & Chống alias:** Mọi lượt chạy `partial` phải dùng thư mục con riêng `artifacts/reports/<run_tag>/` (cho phép cả đường dẫn tuyệt đối nội bộ hợp lệ dưới `repo_root`). Tuyệt đối chặn `artifacts/reports`, `artifacts/reports/eda_v1`, nhánh con của `eda_v1`, cũng như mọi symlink/NTFS junction hoặc alias thành phần trung gian — kể cả `aliasB -> snapshotA` cùng nằm dưới `artifacts/reports/`.
- **Trạng thái & Thời gian chuẩn:** `technical_status = "partial"`, `review_status = "pending_human_review"`, `RunMetadata.seed == safe_config.seed`, và cả `started_at_utc`/`completed_at_utc` bắt buộc mang múi giờ UTC thật (`utcoffset() == 0`, từ chối naive hoặc offset khác UTC).
- **Dữ liệu tổng hợp công khai vs Rà soát nội bộ:**
  - `tables/*.csv` (`kind="table"`, `sensitivity="public_aggregate"`): kiểm tra tên bảng (kể cả có/không hậu tố `.csv`), tiêu đề cột công khai và hợp đồng cột/kiểu/miền (`PublicTableSchema`, từ chối schema mồ côi, trùng tên sau chuẩn hóa hoặc sai kiểu); cấm tên cột nhạy cảm (`local_key`, `title`, `original_text`, `file_path`...), cấm đường dẫn máy, văn bản tự do, `NaN`/`Infinity`/`None` dạng chuỗi và tập giá trị nguồn trích xuất từ corpus (`local_key`, `record_id`, `title`, `original_text`, `edited_text`).
  - Phân biệt theo ngữ cảnh trường giữa khóa cố định của schema, tên module chuẩn, enum, timestamp, hash và mã hệ thống đã xác thực với các trường động do runner cung cấp (`warnings`, `reason` của runner, `resource_fingerprints` key, tên bảng `tables/` lẫn `manual_review/`, tiêu đề cột công khai, giá trị ô và khóa không thuộc miền hệ thống). Metadata (`run_id`, `eda_pipeline_version`, `eda_schema_version`, `git_commit`) được xác thực cả định dạng lẫn chống gài giá trị nguồn khi gọi publisher trực tiếp.
  - Dữ liệu mẫu cần rà soát thủ công chỉ được phép xuất vào phần nội dung `manual_review/*.csv` (`kind="manual_review"`, `sensitivity="local_only_sensitive"`) khi `export_manual_review_bundles=True` và bảng có dòng (tên file `manual_review` vẫn phải không chứa dữ liệu nguồn vì xuất hiện trong `eda_manifest.json`); nếu tắt cấu hình thì không tạo thư mục `manual_review/`.
  - **Giới hạn trách nhiệm tự động:** Kiểm tra tự động không thay thế rà soát của con người — biểu thức kiểm tra không thể nhận diện mọi dạng PII ngữ nghĩa (tên người/địa danh không xuất hiện nguyên văn trong trường chuẩn); do đó người dùng vẫn phải rà soát bảng tổng hợp và giữ `manual_review/` hoàn toàn cục bộ trước khi chia sẻ.
- **Thứ tự staging, Chống TOCTOU & Bảo toàn Rollback:**
  1. `eda_manifest.json` được ghi **cuối cùng** trong thư mục staging cùng filesystem sau khi xác minh byte & SHA-256 trên đĩa của mọi artifact (`resource_fingerprints` mang khóa `<module_name>:<resource_key>`).
  2. Khi thư mục đích đã tồn tại: `force_overwrite=False` bị từ chối (`output_already_accepted`); `force_overwrite=True` kiểm tra **100%** thư mục thuộc quản lý publisher (từ chối thư mục không đọc được, tệp đặc biệt/symlink, tệp lạ hoặc hai tệp trùng tên sau `casefold()`).
  3. Tại bước chuyển giao đích, chuyển đích cũ sang thư mục backup để đóng băng và **đối chiếu lại** dấu vân tay của từng tệp khớp 100% ảnh chụp trước staging: nếu phát hiện tệp mới (`user_note.txt`), tệp bị sửa hoặc đổi `run_id`, hủy công bố và trả lại nguyên trạng dữ liệu mới xuất hiện (`target_modified_during_publish`).
  4. Cả `OSError` và `KeyboardInterrupt` xảy ra sau khi chuyển đích cũ sang backup đều tự động hoàn nguyên bản cũ và dọn staging của lượt chạy; nếu bước khôi phục bị OS chặn, giữ nguyên thư mục backup và báo `rollback_failed`. *(Lưu ý: cơ chế này không thể bảo đảm phục hồi tự động trong trường hợp mất điện đột ngột hoặc `SIGKILL` từ hệ điều hành).*

---

## 4. Lệnh Kiểm chứng Step 02 (Rev 02) & Lộ trình Kế tiếp

```powershell
# 1. Kiểm tra import & CLI không phát sinh RuntimeWarning (từ root VOV-TopicLens):
.\.venv\Scripts\python.exe -W error::RuntimeWarning -c "from vov_data_analysis.pipeline import run_eda_pipeline; from vov_data_analysis.report import publish_partial_outputs"
.\.venv\Scripts\python.exe -W error::RuntimeWarning scripts/run_eda.py --help
.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --validate-config

# 2. Chạy kiểm thử offline synthetic cho Step 01 + Step 02:
.\.venv\Scripts\python.exe -m pytest tests/analysis/ -v -rs
.\.venv\Scripts\python.exe -m pytest tests/preprocessing/ tests/analysis/ --import-mode=importlib -q -rs

# 3. Kiểm tra lint & format cho các file Python Step 02:
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis/pipeline.py vov_data_analysis/report.py scripts/run_eda.py tests/analysis/test_pipeline_and_cli.py tests/analysis/test_visualization_and_report.py
.\.venv\Scripts\python.exe -m ruff format --check vov_data_analysis/pipeline.py vov_data_analysis/report.py scripts/run_eda.py tests/analysis/test_pipeline_and_cli.py tests/analysis/test_visualization_and_report.py
```

> **Lệnh tương lai (CHƯA khả dụng ở Step 02 — thuộc Step 03):**
> ```powershell
> # Chỉ khả dụng sau khi triển khai và nối vov_data_analysis/dedup_audit.py ở Step 03 (Decision Gate 2):
> .\.venv\Scripts\python.exe scripts/run_eda.py --modules dedup_audit --output-dir artifacts/reports/eda_gate2_dedup
> ```
> Ở Step 02, chạy `--modules dedup_audit` sẽ trả mã thoát `2` trước I/O do chưa có runner nào đăng ký trong sản phẩm.

---

## Lưu ý Bảo mật & Các Việc Chưa Chạy

- `artifacts/reports/` và `configs/analysis.local.yaml` bị `.gitignore` loại trừ; tuyệt đối không đưa dữ liệu VOV thật hoặc trích đoạn transcript lên Git.
- Chưa triển khai Step 03–10 (`dedup_audit`, `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `asr_analysis`, `topic_discovery`, `visualization`, `verify_eda_outputs`, full report/Markdown, `--report-only`, 4 notebooks) và chưa chạy trên dữ liệu VOV thật.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
