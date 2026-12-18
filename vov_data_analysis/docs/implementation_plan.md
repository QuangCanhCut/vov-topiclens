# Kế hoạch Triển khai Chi tiết Giai đoạn 03 (`vov_data_analysis` & `notebooks`) — VOV-TopicLens

- **Phiên bản tài liệu:** `1.2.0` *(Cập nhật cho Step 05 v2: chốt 4 phương pháp thực nghiệm TF-IDF + Linear SVM, PhoBERT-base-v2, BamiBERT, Qwen3-8B; loại XLM-R khỏi kế hoạch hiện tại)*
- **Trạng thái:** Revised Design Baseline (Steps 01–04 đã nghiệm thu kỹ thuật trên synthetic offline; Steps 05–10 chưa triển khai; Gate 1 đã đóng do thay đổi phạm vi: `N/A — chủ dự án loại nhãn cũ khỏi phạm vi, chưa khảo sát nguồn`; Gates 2, 3, 4 ở trạng thái `pending`)
- **Nguyên tắc vận hành:** Triển khai tuần tự từng Step; sau mỗi Step phải chạy đủ lệnh kiểm tra, báo cáo thực tế và dừng chờ phê duyệt mới chuyển sang Step tiếp theo. Tuyệt đối không tự ý chạy trên dữ liệu thật hay commit khi chưa được yêu cầu.

---

## 1. Tổng quan Lộ trình 10 Steps & Thứ tự Ưu tiên

Thiết kế lộ trình giữ nguyên **10 Steps**, **7 module phân tích hoạt động** (`corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis`, `topic_discovery`) và **3 Decision Gates hiệu lực giữ nguyên số** (Gate 2 ở Step 03, Gate 3 ở Step 05, Gate 4 ở Step 08/NB04). Step 01 đã nghiệm thu; **Step 02** được thiết kế lại thành **Pipeline & Partial Report Foundation** (xây khung điều phối mở rộng, xuất partial an toàn và tương thích schema Step 01) trước khi chạy module nghiệp vụ đầu tiên là `dedup_audit` ở Step 03 (Gate 2).

| Step | Tên nhiệm vụ | Module / Thành phần chính | Phụ thuộc | Decision Gate | Mức ưu tiên |
| --- | --- | --- | --- | --- | --- |
| **Step 01** | Foundation, Config, Schemas, Loader & CLI Base *(Đã nghiệm thu + Rev 01)* | `__init__.py`, `config.py`, `schemas.py`, `loader.py`, `analysis.example.yaml`, `run_eda.py` | Phase 02 hoàn tất | — | P0 (Nền tảng — Đã xong) |
| **Step 02** | Pipeline & Partial Report Foundation | `pipeline.py` (nền điều phối), `report.py` (xuất partial an toàn), nối `--modules`/`--force-overwrite` ở `run_eda.py` *(chưa có module nghiệp vụ mới)* | Step 01 | *(Gate 1 đóng — `N/A`)* | P0 (Hạ tầng điều phối & partial) |
| **Step 03** | Deduplication Audit & Inter-Cluster Scan | `dedup_audit.py` + nối `pipeline.py` | Step 01, Step 02 | **Gate 2** | P0 (Module thực đầu tiên; quyết định giữ/sửa `dedup.*`) |
| **Step 04** | Corpus Statistics, Missingness & Eligibility | `corpus_stats.py` + nối `pipeline.py` | Step 01, Step 02 | — | P1 |
| **Step 05** | Transcript Length & Four-Method Input Analysis | `transcript_stats.py`, `token_analysis.py` (TF-IDF n-gram, PhoBERT 256, BamiBERT 2048, Qwen3-8B prompt budget) + nối `pipeline.py` | Step 01, Step 02 | **Gate 3** | P1 (PhoBERT 256 / BamiBERT 2048; kèm baseline TF-IDF & đối chứng Qwen3-8B) |
| **Step 06** | Audio Duration & Audio-Text Correlation | `audio_stats.py` + nối `pipeline.py` | Step 01, Step 02 | — | P1 |
| **Step 07** | Transcript Quality, 5-Bin ASR Proxy & Screening Review | `asr_analysis.py` + nối `pipeline.py` | Step 01, Step 02 | — | P1 (Bằng chứng RQ5 & mẫu ASR) |
| **Step 08** | Unsupervised Topic Discovery (Cluster-level) | `topic_discovery.py` + nối `pipeline.py` | Step 01, Step 02, Gate 2 | **Gate 4** (đọc CSV ngay) | P1 (Ứng viên Taxonomy Phase 04) |
| **Step 09** | Visualization, Full Report/Reuse Guards & E2E CLI | `visualization.py`, hoàn thiện `report.py`, `pipeline.py`, `run_eda.py` | Steps 02–08 | — | P0 (Tích hợp & E2E) |
| **Step 10** | Interactive Notebooks, Official Local EDA, Gates Final & Docs Sync | `notebooks/01..04` (`03_dedup_audit.ipynb`), `test_notebook_hygiene.py`, `experiment_log.md`, đồng bộ `research/` & `README.md` | Step 09 | Cập nhật Gate 4 qua NB04 | P0 (Nghiệm thu Phase 03) |

### Sơ đồ phụ thuộc & Decision Gates

```mermaid
flowchart TD
    S01["Step 01: Foundation, Config, Schemas, Loader & CLI Base\n(Đã nghiệm thu + Rev 01)"] --> S02["Step 02: Pipeline & Partial Report Foundation\n(pipeline.py + report.py cơ bản + --modules)"]
    S02 --> S03["Step 03: dedup_audit\n(Gate 2 — Module thực đầu tiên)"]
    S02 --> S04["Step 04: corpus_stats"]
    S02 --> S05["Step 05: transcript_stats & token_analysis\n(Gate 3: PhoBERT 256 / BamiBERT 2048 + TF-IDF / Qwen3-8B)"]
    S02 --> S06["Step 06: audio_stats"]
    S02 --> S07["Step 07: asr_analysis\n(Review mẫu ASR)"]
    S03 --> S08["Step 08: topic_discovery\n(Gate 4: Đọc CSV trực tiếp)"]
    S07 -.->|"Template stopword hints"| S08
    S03 & S04 & S05 & S06 & S07 & S08 --> S09["Step 09: visualization, full report/reuse & E2E CLI"]
    S09 --> S10["Step 10: Notebooks 01..04, Official EDA, Gates Final & Docs Sync"]
```

---

## 1.5. Quy tắc Kiểm soát File & Quy trình Pre/Post-Step (Bắt buộc cho Steps 01–10)

1. **Danh sách đường dẫn được phép duy nhất:** Trong từng Step dưới đây, chỉ các đường dẫn liệt kê tường minh (tính từ root `VOV-TopicLens/`, **tuyệt đối không dùng wildcard**) trong `Files to Create` và `Files to Modify` mới được phép tạo hoặc chỉnh sửa. Tách rõ 4 nhóm:
   - **Files to Create / Files to Modify (Tracked Git):** Chỉ tạo khi có mã thực thi/test sử dụng được trong Step hiện tại (cấm tạo skeleton/placeholder rỗng).
   - **Files Generated (Tracked hoặc Artifact sinh tự động):** Chỉ sinh bằng lệnh hợp lệ của Step.
   - **Local Output Only (`artifacts/reports/...`):** Đường dẫn chạy thử/Gate trên máy cục bộ, bị `.gitignore` loại trừ và tách biệt với đầu ra chính thức `artifacts/reports/eda_v1/`.
   - **Files Read-Only (Cấm sửa):** thư mục `vov_data_collector/data/`, `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`, `data/interim/records_interim.meta.json`, và mã nguồn Phase 02 trong `vov_data_preprocessing/`. *(Lưu ý: `manifest.jsonl` không còn là tài nguyên EDA bắt buộc sau khi loại nhãn cũ khỏi phạm vi).*
2. **Thao tác BẮT BUỘC TRƯỚC MỖI STEP:**
   - Đọc lại toàn bộ mục Step tương ứng trong `implementation_plan.md` và phần module liên quan trong `architecture.md`.
   - Công bố rõ danh sách đường dẫn dự định tạo/sửa đúng theo bảng Step đó.
   - Chạy `git status --short --untracked-files=all` để ghi nhận trạng thái sạch ban đầu và bảo toàn mọi thay đổi sẵn có của người dùng.
   - Nếu phát hiện cần sửa/tạo đường dẫn ngoài danh sách được phép, **dừng giải thích lý do và xin duyệt riêng phần mở rộng**.
3. **Thao tác BẮT BUỘC CUỐI MỖI STEP:**
   - Đối chiếu mọi thay đổi với trạng thái đầu Step bằng `git status --short --untracked-files=all` và `git diff` (kiểm tra cả nội dung file mới tạo, không chỉ `--check`).
   - Không tự ý xóa hoặc hoàn tác thay đổi sẵn có của người dùng.
   - Phân biệt rõ **`technical_status`** (synthetic tests pass) với **`review_status`** (kết quả rà soát dữ liệu thật — giữ **`pending`** nếu chỉ chạy synthetic tests hoặc chưa được người dùng yêu cầu chạy trên dữ liệu thật). Chỉ chạy cục bộ trên `2.611` bản ghi thật khi có yêu cầu rõ ràng. Báo cáo kết quả thực tế và **dừng chờ review**.

---

## 2. Chi tiết Từng Implementation Step

---

## Step 01 — Foundation, Configuration, Schemas, Verified Data Loader & CLI Skeleton *(Đã nghiệm thu + Revision 01)*

> **Trạng thái nghiệm thu:** Step 01 và Revision 01 đã được triển khai và nghiệm thu kỹ thuật trên dữ liệu tổng hợp offline (`test_config.py`, `test_schemas.py`, `test_loader.py`). Mục dưới đây được giữ nguyên như hồ sơ thiết kế ban đầu của Step 01; hiện trạng code Step 01 vẫn còn 8 tên trong `CANONICAL_ANALYSIS_MODULES` (gồm `category_audit`), `CategoryAuditStatus`, `CategoryAuditResult` và khóa `category_audit` trong `configs/analysis.example.yaml` — các Step tiếp theo giữ nguyên code Step 01 và áp dụng quy tắc tương thích ở Step 02+.

### 1. Objective
Thiết lập nền tảng kỹ thuật cho `vov_data_analysis/`: môi trường thư viện phân tích tối thiểu, cấu hình nhiều tầng, toàn bộ hợp đồng dữ liệu Pydantic + JSON Schema, bộ nạp kiểm định `loader.py` tái sử dụng `verify_published_outputs()` của Phase 02, và CLI skeleton `scripts/run_eda.py`.

### 2. Why
Mọi module phân tích phía sau đều phải đọc dữ liệu sạch đã xác minh checksum từ một cổng duy nhất và tuân thủ chuẩn an toàn đường dẫn/không rò rỉ dữ liệu giống Phase 02.

### 3. Prerequisites
- Phase 02 đã hoàn tất nghiệm thu chính thức (`data/processed/preprocessing_summary.json`, `data/processed/records_v1.jsonl`, `data/interim/records_interim.meta.json`).
- Tài liệu thiết kế trong `vov_data_analysis/docs/` đã được phê duyệt.

### 4. Scope
- Chốt dependencies Phase 03 trong `vov_data_analysis/requirements.txt` (cài trong `.venv/` gốc; không cài thừa `jiwer`).
- Triển khai `vov_data_analysis/__init__.py` (PEP 562 lazy), `config.py`, `schemas.py`, `loader.py`.
- Tạo `configs/analysis.example.yaml` và sinh `schemas/eda_report.schema.json`.
- Tạo CLI skeleton `scripts/run_eda.py` hỗ trợ `--help`, `--validate-config`, `--verify-inputs`, `--dry-run`.
- Tạo fixture tổng hợp `tests/fixtures/synthetic/analysis_processed_sample.jsonl` và test cho Bước 01.

### 5. Out of Scope
- Chưa viết logic cho 8 module phân tích (chỉ tạo hoặc để bước tương ứng tạo).
- Chưa chạy EDA trên `records_v1.jsonl` thật (chỉ được phép test `--verify-inputs` sau khi review nếu người dùng yêu cầu).

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `configs/analysis.example.yaml`
- `scripts/run_eda.py`
- `vov_data_analysis/__init__.py`
- `vov_data_analysis/config.py`
- `vov_data_analysis/schemas.py`
- `vov_data_analysis/loader.py`
- `tests/fixtures/synthetic/analysis_processed_sample.jsonl` *(hoặc kết hợp sinh fixture kiểm thử lỗi checksum động trong `tmp_path` từ `conftest.py`; đã kiểm tra `git check-ignore -v --no-index` khớp `.gitignore:128`)*
- `tests/analysis/conftest.py`
- `tests/analysis/test_config.py`
- `tests/analysis/test_schemas.py`
- `tests/analysis/test_loader.py`

### 6b. Files Generated / Read-Only
- **Generated (Tracked):** `schemas/eda_report.schema.json`
- **Read-Only (Cấm sửa):** `data/processed/preprocessing_summary.json`, `data/processed/records_v1.jsonl`, `data/interim/records_interim.meta.json`, `vov_data_collector/data/manifest.jsonl`, `vov_data_preprocessing/schemas.py`, `vov_data_preprocessing/exporter.py`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `vov_data_analysis/requirements.txt`
- `schemas/README.md`
- `vov_data_analysis/README.md`

### 8. Implementation Details
- `config.py`: `AnalysisConfig` với `ConfigDict(extra="forbid")`, path guard bằng `Path.resolve(strict=False)` + `Path.relative_to()` cấm ghi vào `vov_data_collector/` hoặc `data/`, chỉ cho phép ghi đầu ra vào `artifacts/reports/`. Thứ tự ưu tiên `CLI > analysis.local.yaml > analysis.example.yaml`. Ghi rõ `BamiBERT` `checkpoint_max_length=2048` (`word_segmentation="none"`), `PhoBERT` `256` (`word_segmentation="pyvi"`), `XLM-R` `512` (`word_segmentation="none"`).
- `schemas.py`: Định nghĩa `EdaSummaryReport` (tách `TechnicalStatus` vs `ReviewStatus`), `RunMetadata`, `InputFingerprints`, `ModuleExecutionRecord`, `EdaOutputManifest`, `SafeAnalysisConfigSnapshot`, toàn bộ 8 `*Result` models theo đúng bảng trường tối thiểu mục 6.3 của `architecture.md`, `export_eda_report_json_schema()` ghi nguyên tử trong `schemas/`. Chặn `NaN`/`Inf` (`allow_inf_nan=False`).
- `loader.py`: `load_verified_corpus(config, *, repo_root=None, allow_trial_input=False) -> LoadedCorpus`. Gọi `verify_published_outputs(summary_path, interim_dir=..., verify_jsonl_line_counts=True, allow_partial=False)`, kiểm tra đường dẫn `config.paths.processed_records_path` sau resolve phải **khớp chính xác** với artifact `processed_jsonl` đã được verify (chặn *verify A, read B*). Chặn `summary.is_trial_run=True` trừ khi `allow_trial_input=True`. Parse từng dòng `records_v1.jsonl` bằng `ProcessedRecord.model_validate_json()`, kiểm tra `record_id == f"rec_{local_key}"`, duy nhất `local_key`, `dedup_source_variant in {"original", "edited", "none"}`, tạo `pd.DataFrame` kèm `.dataframe_copy()` và `InputFingerprints`. Vì `pd.DataFrame.copy(deep=True)` không sao chép đệ quy các Python object khả biến lồng nhau (`quality_flags`, `list`, `dict`, nested objects), thiết kế Step 01 bắt buộc: (a) ưu tiên biểu diễn bất biến (ví dụ `tuple` cho `quality_flags`) khi phù hợp, (b) sao chép sâu đệ quy mọi object khả biến còn lại bên trong `.dataframe_copy()`, và (c) không cho phép một module phân tích làm thay đổi dữ liệu nguồn của module khác.
- `scripts/run_eda.py`: Hỗ trợ `--help`, `--validate-config`, `--verify-inputs`, `--dry-run`, `--output-dir`, `--allow-trial-input`.

### 9. Input / Output
- **Input:** `configs/analysis.example.yaml`, `data/processed/preprocessing_summary.json`, `data/processed/records_v1.jsonl`.
- **Output:** `AnalysisConfig`, `LoadedCorpus`, `schemas/eda_report.schema.json`.

### 10. Edge Cases
- `preprocessing_summary.json` bị thiếu hoặc checksum lệch `records_v1.jsonl`.
- Tình huống **xác minh summary trỏ tệp A nhưng `processed_records_path` trỏ sang tệp B** (phải reject ngay).
- `records_v1.jsonl` có `0` dòng, dòng JSON lỗi, hoặc trùng `local_key` / sai `record_id`.
- `is_trial_run=True` khi chạy EDA chính thức.
- Đường dẫn `output_dir` chứa `..`, UNC, ổ đĩa Windows, hoặc symlink thoát `artifacts/reports/`.

### 11. Testing Plan
- `test_config.py`: lazy import không `RuntimeWarning`, precedence `CLI > local > example`, path guard, từ chối `k < 2` hoặc `extra` fields, BamiBERT `checkpoint_max_length=2048`.
- `test_schemas.py`: validate `EdaSummaryReport`, kiểm tra đầy đủ bảng trường `ModuleExecutionRecord`, `TechnicalStatus` vs `ReviewStatus`, đủ **6 trạng thái `CategoryAuditStatus`** (`not_probed`, `manifest_missing`, `candidate_found`, `confirmed_unavailable_in_source`, `available_low_quality`, `available_usable`), chặn `NaN`/`Inf`, đồng bộ Draft 2020-12 `eda_report.schema.json`, bảo vệ đường dẫn xuất schema.
- `test_loader.py`: chạy trên `tmp_repo` với `analysis_processed_sample.jsonl`; kiểm tra bắt lỗi **verify A nhưng read B**, checksum lệch, `trial` bị chặn mặc định, trùng `local_key`, `0` dòng, kiểm tra cô lập DataFrame & **synthetic mutation tests cho nested mutable objects** (`quality_flags`, `list`, `dict`, nested objects).

### 12. Validation Commands
```powershell
.\.venv\Scripts\python.exe -W error::RuntimeWarning -m vov_data_analysis.schemas --output schemas/eda_report.schema.json
.\.venv\Scripts\python.exe scripts/run_eda.py --help
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_config.py tests/analysis/test_schemas.py tests/analysis/test_loader.py -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis
.\.venv\Scripts\python.exe -m ruff format --check vov_data_analysis scripts tests/analysis
```

### 13. Expected Artifacts
- `schemas/eda_report.schema.json` khớp 100% với `EdaSummaryReport`.

### 14. Acceptance Criteria
- Không phát sinh `RuntimeWarning`, `ruff check` & `ruff format --check` pass 100%.
- Toàn bộ unit test Bước 01 pass trên dữ liệu tổng hợp.
- `loader.py` từ chối mọi artifact thiếu checksum hoặc bị sửa 1 byte.

### 15. Human Review
- Duyệt hợp đồng `EdaSummaryReport`, `configs/analysis.example.yaml` và danh sách gói trong `vov_data_analysis/requirements.txt`.

### 16. Risks & Mitigation
- *Rủi ro:* Cài gói mới vào `.venv/` gốc xung đột với thư viện Phase 02. *Giảm thiểu:* Kiểm tra `pip check` và chạy lại `pytest tests/preprocessing/` ngay sau khi cài gói Phase 03.

### 17. Dependencies for Next Step
- Bàn giao `AnalysisConfig`, `LoadedCorpus`, `schemas.py` cho Step 02–08.

### 18. Suggested Git Commit Message
`feat(analysis): complete phase 03 step 01 foundation, schemas, config and verified loader`

---

## Step 02 — Pipeline & Partial Report Foundation

> **Cơ sở thiết kế lại Step 02:** Chủ dự án đã quyết định loại hoàn toàn việc khảo sát, trích xuất, kiểm toán và sử dụng nhãn chuyên mục cũ (`existing_category`) khỏi phạm vi dự án (do số lượng nhãn sẵn có hạn chế và độ chính xác chưa đủ tin cậy; chưa đo coverage, noise rate hay độ chính xác). Gate 1 được đóng với ghi nhận: **`"N/A — chủ dự án loại nhãn cũ khỏi phạm vi, chưa khảo sát nguồn"`**. Step 02 được thiết kế lại thành tầng nền tảng điều phối (`pipeline.py`) và xuất báo cáo từng phần an toàn (`report.py`) cho **7 module phân tích hoạt động** (giữ tương thích schema 8 bản ghi của Step 01).

### 1. Objective
Triển khai phần lõi điều phối có thể mở rộng của `vov_data_analysis/pipeline.py`, cơ chế xuất partial an toàn của `vov_data_analysis/report.py`, và mở rộng cờ CLI tối thiểu (`--modules`, `--force-overwrite`) trong `scripts/run_eda.py` trên nền `loader.py` đã xác minh ở Step 01. Step 02 **chưa** triển khai bất kỳ module phân tích nghiệp vụ mới nào.

### 2. Why
Tách bạch hạ tầng điều phối, lựa chọn module hợp lệ, xử lý tương thích Step 01 (`category_audit` bị loại khỏi phạm vi), ghi artifact/manifest nguyên tử và chống ghi đè thành một bước nền tảng sạch sẽ trước khi nối module nghiệp vụ đầu tiên (`dedup_audit` tại Step 03 — Gate 2).

### 3. Prerequisites
- Step 01 (+ Revision 01) đã hoàn tất và pass toàn bộ tests (`test_config.py`, `test_schemas.py`, `test_loader.py`).

### 4. Scope
- Triển khai `vov_data_analysis/pipeline.py` (khung điều phối mở rộng cho 7 module hoạt động, quy tắc lọc/từ chối `category_audit`, ghi đủ 8 `ModuleExecutionRecord` tương thích schema Step 01, nạp `load_verified_corpus()` đúng 1 lần, cô lập `dataframe_copy()`, quản lý `technical_status="partial"` vs `review_status="pending_human_review"`).
- Triển khai `vov_data_analysis/report.py` phần lõi xuất partial an toàn (xuất bảng CSV, `manual_review/` nếu có, `eda_summary.json`, `run_metadata.json`, ghi `eda_manifest.json` **cuối cùng** kèm SHA-256 mọi artifact, `InputFingerprints`, `config_snapshot_sha256`, `resource_fingerprints`, chống ghi đè khi chưa `--force-overwrite`, bảo toàn đầu ra cũ khi lỗi ghi giữa chừng).
- Cập nhật `scripts/run_eda.py` nối `--modules` và `--force-overwrite` (giữ nguyên `--help`, `--validate-config`, `--verify-inputs`, `--dry-run`, `--output-dir`, `--allow-trial-input` và mã thoát `0`/`1`/`2`).
- Tạo `tests/analysis/test_pipeline_and_cli.py` và `tests/analysis/test_visualization_and_report.py` *(dùng lại đúng tên tệp dự kiến của Step 09; ở Step 02 chỉ kiểm thử điều phối, CLI và xuất partial bằng test double trong `tests/analysis/`, chưa kiểm thử biểu đồ)*.

### 5. Out of Scope
- **Không** triển khai `dedup_audit.py` hay bất kỳ module phân tích nghiệp vụ nào khác trong Step 02 (không đẩy dedup từ Step 03 lên Step 02).
- **Không** tạo `category_audit.py`, `test_category_audit.py`, module demo trong mã nguồn sản phẩm, hoặc đăng ký tên module giả vào CLI / `schemas.py`.
- **Không** probe `manifest.jsonl` (`visible_cells`), không chạy lại Phase 02, không sửa code/test/YAML/schema Step 01.
- **Không** vẽ biểu đồ (`visualization.py`), không sinh `eda_report.md` đầy đủ hay `--report-only` (thuộc Step 09).
- **Không** chạy trên dữ liệu VOV thật tại Step 02.

### 6. Files to Create (Tracked — Đường dẫn từ root; dự kiến cho Step 02 sau khi được duyệt)
- `vov_data_analysis/pipeline.py`
- `vov_data_analysis/report.py`
- `tests/analysis/test_pipeline_and_cli.py`
- `tests/analysis/test_visualization_and_report.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only:** Không chạy trên dữ liệu VOV thật tại Step 02 (mọi kiểm thử ghi vào `tmp_path`).
- **Read-Only (Cấm sửa):** `vov_data_collector/data/**`, `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`, `data/interim/records_interim.meta.json`, và toàn bộ tệp Step 01 đã nghiệm thu (`vov_data_analysis/__init__.py`, `config.py`, `schemas.py`, `loader.py`, `configs/analysis.example.yaml`, `schemas/eda_report.schema.json`, `tests/analysis/test_config.py`, `test_schemas.py`, `test_loader.py`).

### 7. Files to Modify (Tracked — Đường dẫn từ root; dự kiến cho Step 02 sau khi được duyệt)
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`

### 8. Implementation Details
- **Phân tách 7 module hoạt động vs 8 bản ghi schema Step 01:**
  - `pipeline.py` khai báo `ACTIVE_ANALYSIS_MODULES = ("corpus_stats", "transcript_stats", "token_analysis", "audio_stats", "dedup_audit", "asr_analysis", "topic_discovery")` (7 module) và `EXCLUDED_SCOPE_MODULES = ("category_audit",)`.
  - Không đăng ký `category_audit` vào registry module có thể chạy. Tự động loại `category_audit` khỏi lựa chọn mặc định ngay cả khi `configs/analysis.example.yaml` hoặc cấu hình cũ đặt `enabled_modules.category_audit: true` (và không đọc/probe `manifest.jsonl`).
  - Nếu người dùng truyền tường minh `--modules category_audit` (hoặc bất kỳ tên không hợp lệ nào), CLI/pipeline **từ chối ngay trước I/O** (trước khi gọi `load_verified_corpus()`) với thông báo rõ ràng và mã thoát `2`.
  - Khi sinh `RunMetadata` và `EdaSummaryReport`: ghi bản ghi tương thích cố định cho `category_audit` trong `module_executions` với `status=ModuleRunState.SKIPPED` (`"skipped"`), `duration_sec=None`, `reason="excluded_by_project_scope"`, `resource_fingerprints={}`, và giữ `EdaSummaryReport.category_audit = None` (không khởi tạo `CategoryAuditResult` giả; không đưa `"N/A"`, `"pending"` hay `"excluded_by_project_scope"` vào các Enum không cho phép). Các module hoạt động chưa chọn/chưa triển khai ghi `status=ModuleRunState.NOT_RUN` (`"not_run"`), `duration_sec=None`, kèm `reason`.
- **Không tạo module demo & Không xuất báo cáo rỗng:** Ở Step 02 chưa có module phân tích thật nào được đăng ký trong registry sản phẩm; khi chạy chế độ thực thi (không truyền `--validate-config`/`--verify-inputs`/`--dry-run`) mà không có module hoạt động khả dụng nào, CLI báo rõ cho người dùng và **không** xuất bộ báo cáo rỗng như thành công. Đường chạy khung điều phối đầy đủ được kiểm chứng bằng **test double** truyền qua tham số kiểm thử nội bộ trong `tests/analysis/` trên dữ liệu synthetic ở `tmp_path`.
- **Nạp dữ liệu 1 lần & Cô lập:** Gọi `load_verified_corpus()` đúng 1 lần cho mỗi lượt chạy; truyền `corpus.dataframe_copy()` cho từng module để đảm bảo tính cô lập.
- **Xuất partial nguyên tử & Manifest ghi cuối (`report.py`):**
  - Khi chạy tập con module (hoặc qua test double tại Step 02), luôn gán `technical_status="partial"` và `review_status="pending_human_review"`.
  - Ghi mọi bảng CSV, `manual_review/` (nếu có — luôn gắn `sensitivity="local_only_sensitive"`), `eda_summary.json` và `run_metadata.json` qua tệp tạm `.tmp` rồi `os.replace`.
  - Tính SHA-256 và byte size thực trên đĩa của tất cả artifact vừa ghi, rồi mới ghi **`eda_manifest.json` sau cùng**.
  - Kiểm tra chống ghi đè: nếu `output_dir` đã chứa `eda_manifest.json` hợp lệ và `force_overwrite=False`, từ chối ghi đè (`ReportExportError`, mã thoát `1`).
  - Xử lý lỗi ghi giữa chừng / gián đoạn: chuẩn bị/ghi tạm vào staging hoặc `.tmp` trước khi thay thế đích; nếu thất bại giữa chừng, dọn tệp tạm và **bảo toàn nguyên vẹn** bộ artifact hợp lệ cũ (nếu có).

### 9. Input / Output
- **Input:** `AnalysisConfig`, cờ CLI (`--modules`, `--force-overwrite`, `--validate-config`, `--verify-inputs`, `--dry-run`, `--output-dir`, `--allow-trial-input`), `LoadedCorpus` (nạp 1 lần).
- **Output:** `EdaPipelineRunResult`, `EdaSummaryReport` (`technical_status="partial"`, `review_status="pending_human_review"`), `RunMetadata`, `EdaOutputManifest`, bảng CSV/JSON trong `tmp_path` (khi test).

### 10. Edge Cases
- YAML Step 01 bật `enabled_modules.category_audit: true` và `category_audit.probe_manifest_visible_cells: true` → tuyệt đối không probe `manifest.jsonl`, không báo lỗi thiếu `manifest.jsonl`.
- `--modules category_audit` hoặc `--modules unknown_mod` → từ chối ngay trước I/O (không đọc `records_v1.jsonl`), mã thoát `2`.
- Chạy thực thi ở Step 02 khi chưa có module thật nào triển khai → báo rõ chưa có module hoạt động khả dụng, không xuất bộ báo cáo rỗng với mã `0`.
- Lỗi ghi giữa chừng (disk/OS error mô phỏng) khi đã có output hợp lệ trước đó → output cũ vẫn toàn vẹn 100%, không tạo `eda_manifest.json` nửa vời.
- Tránh rò rỉ PII, `title`, `local_key`, `local_path` hoặc transcript vào `eda_summary.json`, `run_metadata.json`, `eda_manifest.json` và log CLI.

### 11. Testing Plan
- `test_pipeline_and_cli.py` (tạo ở Step 02 — synthetic offline trong `tmp_path`):
  1. YAML Step 01 bật `category_audit: true` & `probe_manifest_visible_cells: true` vẫn không probe/đọc `manifest.jsonl` (kể cả khi `manifest.jsonl` không tồn tại).
  2. CLI từ chối `--modules category_audit` (và tên lạ) **trước I/O** (xác nhận `load_verified_corpus` không được gọi, exit code `2`).
  3. Kiểm tra chỉ gọi `load_verified_corpus()` **đúng 1 lần** dù chạy nhiều module test double.
  4. Đường chạy `partial` hợp lệ với test double trên synthetic corpus: xuất `eda_summary.json` (`technical_status="partial"`, `review_status="pending_human_review"`), `run_metadata.json`, `eda_manifest.json`, kiểm chứng phân biệt **7 module hoạt động** vs **8 bản ghi tương thích** (`category_audit` có `status="skipped"`, `reason="excluded_by_project_scope"`, `category_audit=None`; các module hoạt động chưa chạy là `not_run` kèm `reason`).
  5. Không rò rỉ PII/transcript/path cá nhân vào output công khai hay thông báo CLI.
  6. Chạy CLI thực thi khi chưa có module hoạt động khả dụng báo rõ trạng thái và không xuất bộ báo cáo rỗng như thành công.
  7. Bảo toàn toàn bộ chế độ Step 01 (`--help`, `--validate-config`, `--verify-inputs`, `--dry-run`, mã thoát `0`/`1`/`2`).
- `test_visualization_and_report.py` (tạo ở Step 02 — phần partial report & manifest):
  1. Ghi nguyên tử CSV/JSON/`manual_review/` (`sensitivity="local_only_sensitive"`), ghi `eda_manifest.json` **cuối cùng** kèm SHA-256 và `resource_fingerprints` khớp 100%.
  2. Chống ghi đè khi thư mục đã có `eda_manifest.json` hợp lệ và chưa bật `--force-overwrite`; cho phép khi bật `--force-overwrite`.
  3. Mô phỏng lỗi ghi giữa chừng (`OSError`/exception trong lúc xuất) → kiểm chứng bộ artifact hợp lệ cũ trước đó được **bảo toàn nguyên vẹn**, không bị ghi đè hay hỏng manifest.

### 12. Validation Commands
```powershell
.\.venv\Scripts\python.exe -m pytest tests/analysis/ -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe scripts/run_eda.py --help
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis
.\.venv\Scripts\python.exe -m ruff format --check vov_data_analysis scripts tests/analysis
```

### 13. Expected Artifacts
- `vov_data_analysis/pipeline.py`, `vov_data_analysis/report.py`, `scripts/run_eda.py` (`--modules`, `--force-overwrite`), `tests/analysis/test_pipeline_and_cli.py`, `tests/analysis/test_visualization_and_report.py`.

### 14. Acceptance Criteria
- Toàn bộ tests Step 01 + Step 02 pass 100% offline trên dữ liệu synthetic; `ruff check` & `ruff format --check` sạch 0 lỗi.
- Khung `pipeline.py` & `report.py` xử lý đúng 7 module hoạt động / 8 bản ghi tương thích, từ chối `category_audit` trước I/O, không tạo module demo sản phẩm và bảo toàn đầu ra cũ khi lỗi ghi giữa chừng.
- **Chưa** chạy EDA trên dữ liệu VOV thật; giữ nguyên Gate 1 đóng (`N/A`) và Gates 2–4 `pending`.

### 15. Human Review
- Tech Lead / Chủ dự án rà soát hợp đồng `pipeline.py`, `report.py`, xử lý tương thích Step 01 và bộ test offline trước khi chuyển sang Step 03 (`dedup_audit`, Decision Gate 2).

### 16. Risks & Mitigation
- *Rủi ro:* Vô tình tạo module giả trong mã nguồn sản phẩm hoặc làm thay đổi hành vi CLI Step 01 (`--validate-config`, `--verify-inputs`, `--dry-run`). *Giảm thiểu:* Chỉ dùng test double tiêm trong `tests/analysis/` và chạy lại toàn bộ regression tests Step 01.

### 17. Dependencies for Next Step
- Bàn giao khung `pipeline.py` và `report.py` (partial publishing) sẵn sàng cho Step 03 (`--modules dedup_audit`) và các Step 04–08 nối thẳng vào mà không phải viết lại hạ tầng điều phối.

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 02 pipeline and partial report foundation`

---

## Step 03 — Deduplication Audit & Inter-Cluster Scan (**Decision Gate 2**)

### 1. Objective
Triển khai `dedup_audit.py` (module phân tích thực đầu tiên) và nối vào `pipeline.py`/`scripts/run_eda.py` để kiểm toán **100% toàn bộ `77` multi-record clusters (`119` cặp nội cụm theo baseline)**, tính dải rà soát `[0.75, tau_verify)`, phát hiện chaining và quét ứng viên nghi bỏ sót liên cụm cho **Gate 2** ngay cuối Step 03.

### 2. Why
Phase 05 dựa hoàn toàn vào `duplicate_cluster_id` để chống rò rỉ dữ liệu giữa `Gold Train/Val/Test` và `Unlabeled Pool`. Do Gate 1 đã đóng (`N/A`) và `existing_category_enabled=false` được giữ nguyên ở Phase 02, `dedup_audit` là Decision Gate sớm đầu tiên quyết định có giữ hay chỉnh tham số `deduplication.*` của Phase 02 trước khi chạy Topic Discovery (Step 08).

### 3. Prerequisites
- Step 01 đã nghiệm thu và Step 02 (`pipeline.py`, `report.py` foundation) đã hoàn thành. *(Không còn điều kiện chờ probe, rerun hay duyệt Gate 1).*

### 4. Scope
- Triển khai `vov_data_analysis/dedup_audit.py`.
- Tái sử dụng `normalize_for_exact_match`, `normalize_for_near_match`, `make_shingles` từ Phase 02.
- Kết nối `dedup_audit` vào `pipeline.py`, `report.py` và `scripts/run_eda.py` (`--modules dedup_audit`).
- Viết `tests/analysis/test_dedup_audit.py`.

### 5. Out of Scope
- Không sửa trực tiếp `duplicate_cluster_id` trong `records_v1.jsonl`.

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `vov_data_analysis/dedup_audit.py`
- `tests/analysis/test_dedup_audit.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (khi chạy Gate 2 cục bộ):** `artifacts/reports/eda_gate2_dedup/tables/dedup_multi_clusters.csv`, `artifacts/reports/eda_gate2_dedup/tables/dedup_intercluster_summary.csv`, `artifacts/reports/eda_gate2_dedup/manual_review/dedup_mandatory_clusters.csv`, `artifacts/reports/eda_gate2_dedup/manual_review/dedup_intercluster_review.csv`, `artifacts/reports/eda_gate2_dedup/eda_summary.json`, `artifacts/reports/eda_gate2_dedup/run_metadata.json`, `artifacts/reports/eda_gate2_dedup/eda_manifest.json`
- **Read-Only (Cấm sửa):** `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `vov_data_analysis/pipeline.py`
- `vov_data_analysis/report.py`
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`

### 7b. Conditional Files to Modify (Chỉ cập nhật khi thỏa đủ điều kiện Gate)
- `research/experiment_log.md` — **CHỈ** được phép cập nhật khi thỏa đồng thời 3 điều kiện: (1) đã có kết quả chạy cục bộ thực tế, (2) người dùng đã xác nhận kết luận Decision Gate 2, và (3) có yêu cầu ghi nhận kết quả. Tuyệt đối không cập nhật chỉ vì synthetic tests pass.

### 8. Implementation Details
- Đọc động `tau_verify = summary.safe_config.near_dup_verify_ratio` (hiện `0.85`) và `lsh_threshold = summary.safe_config.near_dup_lsh_threshold` (`0.75`) từ Phase 02.
- **Nội cụm (100% các cụm `size >= 2`):** Tính tất cả `m(m-1)/2` cặp (`119` cặp trên `77` cụm ở baseline):
  1. `exact_shingle_jaccard` trên `k=5` character shingles của chuỗi `N` (tách riêng khỏi ước lượng MinHash/LSH).
  2. `rapidfuzz_indel_ratio = fuzz.ratio(E_i, E_j, processor=None) / 100.0` (chỉ rõ đây là **Normalized Indel Similarity**, khác với Levenshtein dùng cho CER/WER).
  - Gắn `chaining_suspected = (min_pairwise_rapidfuzz < tau_verify)`.
- **Liên cụm (Inter-cluster scan):**
  - Giữ **đủ mọi biến thể `exact_text_hash` khác nhau** bên trong các cụm `near` (không gộp/đồng nhất với số `duplicate_cluster_id`).
  - **Không** dùng bộ lọc cứng lệch độ dài 25%. Với chuỗi $E_A, E_B$ có độ dài $m, n$, xử lý riêng trường hợp rỗng ($m=0$ hoặc $n=0$); khi $m, n > 0$ chỉ bỏ khỏi nhánh `fuzz.ratio` nếu $\frac{2\min(m, n)}{m + n} < \text{review\_lower\_ratio}$ (`0.75`). Tuyệt đối **không** dùng chặn này cho nhánh Exact Shingle Jaccard.
  - Phân tách 2 nhóm cặp khác cụm: dải dưới ngưỡng **`[0.75, tau_verify)`** và nhóm **ứng viên nghi bỏ sót `>= tau_verify`** (không tự khẳng định nguyên nhân LSH hay chứng minh cùng bản tin khi chưa đọc nội dung). Báo cáo đủ mẫu số lý thuyết, số cặp bị loại bởi Indel bound, số cặp thực tính và giới hạn độ phủ.
- **Tập rà soát thủ công bắt buộc nội cụm:** Lấy **hợp duy nhất (union, không áp trần)** của cụm `size=8`, cụm `size=4`, toàn bộ `5` cụm `size=3`, và toàn bộ `10` cụm `near`.
- Trả về đúng hợp đồng `DedupAuditOutput(result, cluster_audit_df, borderline_pairs_df, missed_candidates_df, manual_review_tables)`.

### 9. Input / Output
- **Input:** `LoadedCorpus`, `AnalysisConfig`.
- **Output:** `DedupAuditOutput` (`result: DedupAuditResult`, `cluster_audit_df`, `borderline_pairs_df`, `missed_candidates_df`, `manual_review_tables`).

### 10. Edge Cases
- Hai chuỗi dài `74` và `100` ký tự trong đó chuỗi ngắn là tiền tố chuỗi dài: Indel similarity $= 2\times 74 / 174 \approx 0.8506 \ge 0.85$ — không được phép bị bộ lọc độ dài bỏ sót!
- Chuỗi rỗng `""` ($m = 0$ hoặc $n = 0$).
- Cặp đạt `0.77` thuộc `[0.75, 0.85)` (không bị cutoff `0.80` loại) và cặp đạt đúng biên `0.85`.
- Cụm `near` có số `exact_text_hash` duy nhất nhiều hơn số `duplicate_cluster_id`.

### 11. Testing Plan
- Test bộ tổng hợp gồm: cụm exact, cụm near chaining (`A-B >= 0.85, B-C >= 0.85, A-C < 0.85`), cặp khác cụm đạt **`0.77`** (phải xuất hiện trong `borderline_pairs_df`), cặp đúng biên **`0.85`** (phải xuất hiện trong `missed_candidates_df`), cặp **`74/100` tiền tố** (vượt qua Indel bound và được phát hiện `>= 0.85`), cụm `near` giữ đủ nhiều biến thể `exact_text_hash`, chuỗi rỗng và singleton `"none"`.
- Test chạy `scripts/run_eda.py --modules dedup_audit --output-dir <tmp>` trên dữ liệu synthetic.

### 12. Validation Commands
```powershell
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_dedup_audit.py -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis

# Lệnh chạy Gate 2 cục bộ trên dữ liệu thật (CHỈ chạy khi được yêu cầu):
.\.venv\Scripts\python.exe scripts/run_eda.py --modules dedup_audit --output-dir artifacts/reports/eda_gate2_dedup
```

### 13. Expected Artifacts
- Module `dedup_audit.py` + bảng kiểm toán cụm và liên cụm.

### 14. Acceptance Criteria
- Tính đủ 100% cặp nội cụm và pass mọi test ca biên (`0.77`, `0.85`, `74/100`).
- **Trạng thái Gate 2:** giữ **`pending`** nếu chỉ mới chạy synthetic test; chỉ đánh dấu đã chốt khi rà soát `dedup_multi_clusters.csv` & `manual_review/` trên dữ liệu thật và ghi kết luận vào `research/experiment_log.md`.

### 15. Human Review (**Decision Gate 2**)
- **Người duyệt:** Chủ dự án / Researcher; **nơi ghi kết luận:** `research/experiment_log.md`.
- **Đọc trực tiếp:** `tables/dedup_multi_clusters.csv`, `tables/dedup_intercluster_summary.csv`, `manual_review/dedup_mandatory_clusters.csv`, `manual_review/dedup_intercluster_review.csv`.
- **Quyết định:** Giữ ngưỡng Phase 02 (`0.75 / 0.85`) hay chỉnh `deduplication.*` và chạy lại Phase 02 bằng **`--from-interim`** (hợp lệ khi chỉ đổi tham số `deduplication.*`) rồi chạy lại Step 03 kiểm chứng.

### 16. Risks & Mitigation
- *Rủi ro:* Tính all-pairs chậm trên ~`2.530` biến thể đại diện. *Giảm thiểu:* Dùng chặn trên toán học chính xác của Indel ($2\min(m,n)/(m+n) < 0.75$) kết hợp `rapidfuzz.process.cdist(..., workers=1)` bằng C++ (chỉ mất vài trăm mili-giây mà không đánh mất độ chính xác nhánh `fuzz.ratio`).

### 17. Dependencies for Next Step
- Sau khi Gate 2 xác nhận cụm ổn định, `topic_discovery.py` (Step 08) mới khóa tập cụm làm đại diện.

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 03 deduplication audit and false-negative probe`

---

## Step 04 — Corpus Statistics, Missingness & Eligibility Analysis

### 1. Objective
Triển khai `corpus_stats.py` phân tích ma trận hiện diện phương thức, phân bố/đồng xuất hiện `QualityFlag`, bản ghi quá ngắn và tính số lượng mẫu đủ điều kiện cho từng phase/nhiệm vụ nghiên cứu.

### 2. Why
Cung cấp bảng thống kê nền chuẩn xác về mức độ thiếu dữ liệu trước khi chọn quy mô tập Gold/Silver (Phase 05) và định nghĩa ứng viên `INSUFFICIENT_INFORMATION` (Phase 04).

### 3. Prerequisites
- Step 01 (+ Revision 01) và Step 02 (hạ tầng `pipeline.py`, `report.py`) hoàn tất.

### 4. Scope
- Triển khai `vov_data_analysis/corpus_stats.py` và `tests/analysis/test_corpus_stats.py`.

### 5. Out of Scope
- Chưa đo độ dài token hay thời lượng audio.

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `vov_data_analysis/corpus_stats.py`
- `tests/analysis/test_corpus_stats.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (khi chạy kiểm tra cục bộ):** `artifacts/reports/eda_step04_corpus/tables/corpus_modality_matrix.csv`, `artifacts/reports/eda_step04_corpus/tables/corpus_usability_matrix.csv`, `artifacts/reports/eda_step04_corpus/tables/quality_flags.csv`, `artifacts/reports/eda_step04_corpus/tables/eligibility.csv`, `artifacts/reports/eda_step04_corpus/manual_review/quality_anomaly_review.csv`, `artifacts/reports/eda_step04_corpus/eda_summary.json`, `artifacts/reports/eda_step04_corpus/run_metadata.json`, `artifacts/reports/eda_step04_corpus/eda_manifest.json`
- **Read-Only (Cấm sửa):** `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `vov_data_analysis/pipeline.py`
- `vov_data_analysis/report.py`
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`

### 8. Implementation Details
- Tách bạch **sự hiện diện file** (`has_original_docx × has_edited_docx × has_audio` — 8 tổ hợp boolean) khỏi **transcript sử dụng được**: lập ma trận 4 nhóm khả dụng văn bản `both_usable`, `original_only`, `edited_only`, `neither_usable` chéo với `has_audio` (không ghép 2 transcript từ 2 bản ghi khác nhau thành cặp ASR).
- Phân bố `collector_status` (`ok`/`unavailable`/`error`/`missing`) cho 3 phương thức.
- Tần suất 28 `QualityFlag` + ma trận đồng xuất hiện (`co-occurrence` `N_flags × N_flags`).
- Lập danh sách rà soát thủ công **100% hợp duy nhất (unique union)** các bản ghi mang cờ `too_short_*` (`too_short_original`, `too_short_edited`) và `high_non_vn_ratio_*` (`high_non_vn_ratio_original`, `high_non_vn_ratio_edited`) để kiểm tra ứng viên `INSUFFICIENT_INFORMATION`.
- Bảng Eligibility theo 5 nhánh nghiên cứu: `eda_usable`, `topic_discovery_clusters`, `paired_asr_robustness`, `audio_multimodal_candidates`, `gold_silver_pool_clusters`.
- Đăng ký `corpus_stats` vào `pipeline.py`/`report.py` (`--modules corpus_stats`).

### 9. Input / Output
- **Input:** `LoadedCorpus`, `AnalysisConfig`.
- **Output:** `CorpusAnalysisOutput` (`result: CorpusStatsResult`, `modality_matrix_df`, `usability_matrix_df`, `quality_flag_cooccurrence_df`, `eligibility_df`, `manual_review_tables`).

### 10. Edge Cases
- Bản ghi có `has_original_docx=True` nhưng văn bản rỗng/extraction lỗi (`neither_usable` dù `file_exists=True`).
- Bản ghi mang đồng thời nhiều cờ `too_short_*` và `high_non_vn_ratio_*` (không được đếm trùng trong danh sách review duy nhất).
- Mẫu số `0` trả tỷ lệ `None` (không `NaN`).

### 11. Testing Plan
- Kiểm thử tổng hợp với đủ các tổ hợp thiếu/lỗi/file tồn tại nhưng text rỗng; xác nhận tổng ma trận 8 tổ hợp == `total_records`, tổng ma trận usability `both_usable + original_only + edited_only + neither_usable == total_records`, danh sách `unique_anomaly_union_count` loại trùng đúng, co-occurrence đối xứng và đường chéo chính bằng số lần xuất hiện từng cờ.

### 12. Validation Commands
```powershell
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_corpus_stats.py -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis
```

### 13. Expected Artifacts
- `corpus_stats.py` và bảng thống kê missingness/eligibility.

### 14. Acceptance Criteria
- Tổng các thành phần trong ma trận phương thức khớp 100% với `total_records` và `SummaryReport.modalities`.

### 15. Human Review
- Xem xét tỷ lệ bản ghi ngắn (`too_short_*`) và sự phù hợp cho các nhánh Gold/Silver/Audio.

### 16. Risks & Mitigation
- *Rủi ro:* Đếm trùng bản ghi trong cụm lặp khi báo cáo quy mô mẫu huấn luyện. *Giảm thiểu:* Luôn báo song song cả `record_count` lẫn `cluster_count`.

### 17. Dependencies for Next Step
- Cung cấp bảng eligibility cho `report.py` (Step 09) và Phase 04–05.

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 04 corpus statistics and missingness analysis`

---

## Step 05 — Transcript Length & Four-Method Input Analysis (**Decision Gate 3**)

### 1. Objective
Triển khai `transcript_stats.py` (ký tự, đơn vị tách khoảng trắng `word_count_*`, tùy chọn `word_count_pyvi`) và `token_analysis.py` phục vụ đúng **4 phương pháp thực nghiệm đã chốt**: (1) **TF-IDF + Linear SVM** (đếm `U`, `G`, `F = U + G`, `D` trước khi học từ vựng), (2) **PhoBERT-base-v2** (`vinai/phobert-base-v2`, `256` token, `pyvi`), (3) **BamiBERT** (`Qualcomm-AI-Research/BamiBERT`, `2048` token, văn bản thô, tùy chọn `deployment_eval_cap`), và (4) **Qwen3-8B** (`Qwen/Qwen3-8B`, đo ngân sách prompt `zero_shot_proxy_v1` / `few_shot_proxy_v1` khi `enable_thinking=False`). `LightweightTokenEstimator` chỉ là tiện ích chạy thử kỹ thuật, mặc định `enabled: false`, không nằm trong 4 kết quả nghiên cứu.

### 2. Why
Các phương pháp có đơn vị đầu vào và giới hạn ngữ cảnh khác biệt rõ rệt: **TF-IDF + Linear SVM** đo mật độ unigram/bigram trước khi fit trên train; **PhoBERT-base-v2** (`256` token, bắt buộc `pyvi` — dự án dùng `pyvi`, khác `RDRSegmenter` mà tác giả VinAI khuyến nghị); **BamiBERT** (`2048` token theo model card, đầu vào văn bản thô, có thể thử cap CPU `512`/`1024` `[EXPERIMENTAL]`); và **Qwen3-8B** (`native_context = 32768`, đối chứng LLM zero-shot/few-shot trên Gold về sau, không tự quyết định Teacher gán nhãn). Cần đo chính xác từng nhánh để chốt chiến lược chunking cho **Gate 3** ở Phase 07 mà không trộn đơn vị đo hoặc nhầm giới hạn mô hình.

### 3. Prerequisites
- Step 01 (+ Revision 01) và Step 02 (hạ tầng `pipeline.py`, `report.py`) hoàn tất (không chờ Gate 2 và không yêu cầu chạy `corpus_stats` hay `dedup_audit` trước).

### 4. Scope
- Cập nhật đồng bộ tài liệu thiết kế Phase 03 (`v1.2.0`), `configs/analysis.example.yaml` (3 nhánh `tfidf`, `qwen3_8b`, `models` và loại `xlm_roberta_base`), `config.py` (kèm lỗi di trú rõ ràng nếu override cũ còn `xlm_roberta_base`), `schemas.py` (`EDA_SCHEMA_VERSION = "1.1.0"`, giữ tương thích đọc artifact cũ) và sinh lại `schemas/eda_report.schema.json`.
- Triển khai `vov_data_analysis/transcript_stats.py` và `vov_data_analysis/token_analysis.py` với quy ước chọn mẫu chung 5 lát cắt (`record/original`, `record/edited`, `cluster_rep/original`, `cluster_rep/edited`, `cluster_rep/preferred`).
- Tạo mock local tokenizer tối giản trong `tests/fixtures/synthetic/mock_tokenizer/` (đúng 3 tệp JSON, không có `config.json` hoặc weights) để test offline 100%.
- Đăng ký `transcript_stats`, `token_analysis` vào `pipeline.py`, `report.py` (5 hợp đồng bảng công khai chuẩn) và `scripts/run_eda.py`.
- Viết `tests/analysis/test_transcript_stats.py`, `tests/analysis/test_token_analysis.py` và cập nhật `tests/analysis/test_config.py`, `tests/analysis/test_schemas.py`.

### 5. Out of Scope
- Không tự tải weights hay tokenizer từ HuggingFace Hub qua mạng; không huấn luyện SVM/Encoder/SLM; không gọi `fit`/`transform` TF-IDF; không chạy inference Qwen3-8B và không tự quyết định Teacher gán nhãn; không đưa `XLM-R`, `14B` hay model thứ năm vào kế hoạch Step 05; giữ nguyên logic khám phá chủ đề không giám sát ở Step 08.

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `vov_data_analysis/transcript_stats.py`
- `vov_data_analysis/token_analysis.py`
- `tests/fixtures/synthetic/mock_tokenizer/tokenizer.json`
- `tests/fixtures/synthetic/mock_tokenizer/tokenizer_config.json`
- `tests/fixtures/synthetic/mock_tokenizer/special_tokens_map.json`
- `tests/analysis/test_transcript_stats.py`
- `tests/analysis/test_token_analysis.py`

### 6b. Files Generated (Tracked) & Local Output Only & Read-Only
- **Generated (Tracked):** `schemas/eda_report.schema.json` *(sinh tự động bằng `python -W error::RuntimeWarning -m vov_data_analysis.schemas --output schemas/eda_report.schema.json`, không chỉnh tay)*
- **Local Output Only (khi chạy Gate 3 cục bộ):** tối đa 5 CSV và 3 JSON trong `artifacts/reports/eda_gate3_tokens/`: `tables/transcript_lengths.csv`, `tables/token_lengths.csv`, `tables/token_overflow.csv`, `tables/tfidf_ngrams.csv`, `tables/qwen_prompt_budget.csv`, `eda_summary.json`, `run_metadata.json`, `eda_manifest.json`
- **Read-Only (Cấm sửa):** `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`, `data/interim/records_interim.meta.json`, `vov_data_collector/data/**`, `vov_data_preprocessing/**`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `vov_data_analysis/pipeline.py`
- `vov_data_analysis/report.py`
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`
- `vov_data_analysis/docs/implementation_plan.md`
- `vov_data_analysis/docs/architecture.md`
- `vov_data_analysis/docs/analysis_methodology.md`
- `configs/analysis.example.yaml`
- `vov_data_analysis/config.py`
- `vov_data_analysis/schemas.py`
- `vov_data_analysis/requirements.txt`
- `schemas/README.md`
- `tests/analysis/test_config.py`
- `tests/analysis/test_schemas.py`

### 7b. Conditional Files to Modify (Chỉ cập nhật khi thỏa đủ điều kiện Gate)
- `research/experiment_log.md` — **CHỈ** được phép cập nhật khi thỏa đồng thời 3 điều kiện: (1) đã có kết quả chạy cục bộ thực tế, (2) người dùng đã xác nhận kết luận Decision Gate 3, và (3) có yêu cầu ghi nhận kết quả. Tuyệt đối không cập nhật chỉ vì synthetic tests pass.

### 8. Implementation Details
- **Quy ước chọn mẫu chung (`transcript_stats.py`):** Dùng cùng quy tắc `usable` của Step 04 trên `corpus.records` (không đọc lại JSONL, không sửa dữ liệu, cờ `too_short_*`/`high_non_vn_ratio_*` không tự loại mẫu). Lập 5 lát cắt CSV: `record/original`, `record/edited`, `cluster_rep/original`, `cluster_rep/edited`, `cluster_rep/preferred` (chọn đại diện theo `min(record_id)` thay vì độ dài; `preferred` ưu tiên `edited` usable trong cụm rồi mới đến `original` usable). Các summary JSON của Step 05 dùng `cluster_rep/preferred`.
- `transcript_stats.py`: Tính `DistributionSummary` (`ddof=0`, phân vị nội suy tuyến tính, `IQR = p75 - p25`; rỗng trả `None`, 1 phần tử `std=0.0`) và ngoại lệ Tukey (`< Q1 - 1.5*IQR`, `> Q3 + 1.5*IQR`) cho `char_count_*` và `word_count_*` (đơn vị khoảng trắng từ Phase 02). Bổ sung dòng CSV `word_count_pyvi` khi có model bật yêu cầu `pyvi` (nếu thiếu `pyvi`, phát cảnh báo sạch và giữ thống kê cơ bản, không dùng whitespace giả làm `pyvi`). `outlier_record_count` đếm hợp duy nhất `record_id` ngoại lệ trên `record` scope ở cả 2 variant.
- `token_analysis.py`:
  - **Nhánh TF-IDF + Linear SVM:** Dùng `TfidfVectorizer(analyzer="word", lowercase=True, strip_accents=None, stop_words=None, token_pattern=r"(?u)\b\w+\b", ngram_range=(1, 2)).build_analyzer()` trên bản sao chuẩn hóa NFC; tính `U`, `G = max(U - 1, 0)`, `F = U + G`, `D = len(set(terms))` và tỷ lệ `F == 0` trước khi học từ vựng (cấm `fit`/`transform`/xuất n-gram).
  - **Nhánh Encoder (`PhoBERT-base-v2`, `BamiBERT`) & `LightweightTokenEstimator`:** Exact chỉ nạp `AutoTokenizer.from_pretrained(local_path, local_files_only=True, trust_remote_code=False)` (không fallback Hub, phân giải tương đối theo `repo_root`, kiểm chứng `L - C == spec.special_tokens` và không truncation/padding). Áp dụng công thức $B = M - S$, $0 \le O < B$, tràn khi $C + S > T$ trên $C > 0$, `chunks = 1` nếu $0 < C \le B$ else `1 + ceil((C - B)/(B - O))` (`C = 0` trả `0` chunk và loại khỏi mẫu số). Tách `checkpoint_max_length` (256 / 2048), `comparison_thresholds` (`[256, 512, 1024, 2048, 4096]`), và `deployment_eval_cap` (`[EXPERIMENTAL]`).
  - **Nhánh Qwen3-8B:** Nạp offline tokenizer `Qwen/Qwen3-8B` tương tự; đếm `R` (`add_special_tokens=False`) một lần và `P` bằng `apply_chat_template(messages, tokenize=True, add_generation_prompt=True, enable_thinking=False, truncation=False, padding=False, return_dict=False)` trên 2 profile mô phỏng cố định (`zero_shot_proxy_v1`, `few_shot_proxy_v1`, `is_proxy=True`). Đánh giá ngân sách theo `H` (`native_context=32768`, tùy chọn `runtime_context <= N`) và `A = reserved_output_tokens` (`0 < A < D`): `required = P + A`, `remaining = H - required` (cho phép âm qua `SignedDistributionSummary` + tách riêng `headroom`/`shortfall`), tràn khi `required > H` trên `R > 0` và `P` hợp lệ; không tính chunks cho Qwen.
  - **Trạng thái & Gate 3:** `priority_models_exact_ready` chỉ `True` khi đủ cả PhoBERT (`256`, `pyvi`) và BamiBERT (`2048`, `none`) dùng backend cài đặt thật cùng thư mục/tài nguyên tokenizer lõi tách biệt, khớp `expected_core_resource_sha256` và `expected_processed_records_sha256` trên cùng tập `cluster_rep/preferred` (`encoder_comparison_aligned=True`). `gate3_ready_for_decision` giữ `False` với mock, estimator, spy, trial, trùng digest/thư mục, thiếu chứng thực hoặc sai lệch mẫu số, và Gate 3 luôn ở `review_status="pending_human_review"`. Khi `chunk_count_stats` được ghi ở JSON, đối chiếu CSV theo kịch bản hiệu lực (`deployment_cap` nếu đặt `deployment_eval_cap`, ngược lại `checkpoint`), bảo đảm bất biến nội nhóm và liên bảng `token_lengths.csv` ↔ `token_overflow.csv`.

### 9. Input / Output
- **Input:** `LoadedCorpus`, `AnalysisConfig`.
- **Output:** `TranscriptStatsOutput`, `TokenAnalysisOutput` (kèm tối đa 5 bảng CSV công khai, `resource_fingerprints`, `warnings`).

### 10. Edge Cases
- Override cũ còn `xlm_roberta_base` → trả `ConfigMigrationError` rõ ràng (`retired_model_xlm_roberta_base`), không tự thêm lại.
- Thư mục `local_path` chưa có trên máy khi `missing_tokenizer_policy="warn_and_skip_exact"` → từng nhánh/model ghi `status="skipped"` kèm mã lý do sạch (`chunk_count_stats=None`, `total_content_tokens=0`, tỷ lệ `None`), giữ `gate3_ready_for_decision=False`; khi không đo được bản ghi usable nào trên cả 5 lát cắt thì các nhánh và `token_analysis` trả `SKIPPED` (`no_usable_transcripts`), phân biệt rõ với văn bản usable `"!!!"` (`n_measured=1`, `n_zero_feature_docs=1`, `zero_feature_ratio=1.0`).
- Qwen thiếu `chat_template` hoặc không hỗ trợ `enable_thinking=False` → giữ kết quả `raw` (`partial_raw_only`) khi `warn_and_skip_exact`, đánh dấu profile `skipped`.
- Biên công thức `M=256, S=2, O=64`: `C=254` → `1` chunk, `C=255` → `2` chunks, `C=444` → `2` chunks, `C=445` → `3` chunks, `C=0` → `0` chunks. Qwen `H=32768, A=64`: `P=32704` → `remaining=0` (không tràn), `P=32705` → `remaining=-1` (tràn).

### 11. Testing Plan
- `test_transcript_stats.py`: đối chứng phân vị tính tay `[10, 20, 30, 40, 50]`, ngoại lệ Tukey `[10, 10, 10, 10, 100]` (`IQR=0`), bộ 4 record/3 cụm kiểm `cluster_rep/preferred`, ca rỗng/singleton/thiếu edited/trial/multi-metric outlier, PyVi vs whitespace, không import `transformers`.
- `test_token_analysis.py`: kiểm định fixture `mock_tokenizer/`, integration offline với `HuggingFaceExactTokenCounter` (nếu có `transformers`), spy kiểm loader/no-network/no-truncation/PyVi-only-PhoBERT, `LightweightTokenEstimator`, toàn bộ biên chunking & BamiBERT `2048` vs cap `512`/`1024`, đối chứng 5 ca TF-IDF `U/G/F/D` + NFC/NFD + spy chặn `fit`/`transform`, mock `chat_template` Qwen3-8B (`zero_shot_proxy_v1`/`few_shot_proxy_v1`, `add_generation_prompt=True`, `enable_thinking=False`, ngưỡng `32703/32704/32705`, `shortfall`), điều kiện Gate 3, tích hợp CLI/pipeline (`transcript_stats`, `token_analysis`, 4 modules), kiểm định bảng `report.py` và chống rò PII/path.
- `test_config.py` & `test_schemas.py`: cập nhật default YAML 3 nhánh, test di trú loại `xlm_roberta_base`, merge theo `name`/field, đọc JSON v1.0.0 cũ và validate JSON Schema Draft 2020-12 v1.1.0 mới.

### 12. Validation Commands
```powershell
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
.\.venv\Scripts\python.exe -W error::RuntimeWarning -m vov_data_analysis.schemas --output schemas/eda_report.schema.json
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_transcript_stats.py tests/analysis/test_token_analysis.py -v -rs
.\.venv\Scripts\python.exe -m pytest tests/preprocessing/ tests/analysis/ -q -rs
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis

# Lệnh chạy Gate 3 cục bộ trên dữ liệu thật (CHỈ chạy khi chủ dự án yêu cầu;
# phải có analysis.local.yaml bật đủ PhoBERT, BamiBERT và tùy chọn TF-IDF/Qwen3-8B):
.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --modules transcript_stats token_analysis --output-dir artifacts/reports/eda_gate3_tokens
```

### 13. Expected Artifacts
- Hai module thống kê độ dài & phân tích 4 phương pháp, `mock_tokenizer/` fixture offline, 5 hợp đồng bảng công khai và `schemas/eda_report.schema.json` cập nhật (`1.1.0`).

### 14. Acceptance Criteria
- Test tự động pass 100% offline trên dữ liệu synthetic; phân biệt rõ estimator, counter giả, exact trên mock tokenizer và exact checkpoint thật chưa chạy.
- **Trạng thái Gate 3:** giữ **`pending`** nếu chỉ mới chạy synthetic test hoặc thiếu exact tokenizer của PhoBERT/BamiBERT.

### 15. Human Review (**Decision Gate 3**)
- **Người duyệt:** Chủ dự án / ML Engineer; **nơi ghi kết luận:** `research/experiment_log.md`.
- **Đọc trực tiếp:** `tables/transcript_lengths.csv`, `tables/token_lengths.csv`, `tables/token_overflow.csv`, `tables/tfidf_ngrams.csv`, `tables/qwen_prompt_budget.csv`.
- **Quyết định:** Sau khi chạy với exact tokenizer cục bộ cho PhoBERT (`256`) và BamiBERT (`2048`), chốt chiến lược `chunking` (`M, O`) cho PhoBERT vs phương án BamiBERT (`2048` hoặc thử cap CPU). Không quy đổi thẳng token encoder thành chi phí Teacher và không dùng Qwen3-8B (đối chứng LLM) để tự quyết định Teacher gán nhãn.

### 16. Risks & Mitigation
- *Rủi ro:* Đưa kết luận từ `LightweightTokenEstimator`, mock tokenizer, hoặc nhầm BamiBERT max `512` thay vì `2048`; hoặc trộn đơn vị đo TF-IDF/Qwen vào tỷ lệ tràn encoder. *Giảm thiểu:* Tách 3 nhánh cấu hình/schema độc lập, gắn `is_exact`/`is_proxy`, tách `checkpoint_max_length=2048` khỏi `deployment_eval_cap`, và giữ `gate3_ready_for_decision=False` nếu thiếu exact tokenizer ưu tiên hoặc lệch mẫu số.

### 17. Dependencies for Next Step
- Kết quả cung cấp trực tiếp cho Step 09 (`visualization.py`, `report.py`).

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 05 transcript length and four-method token analysis`

---

## Step 06 — Audio Duration & Audio-Text Correlation

### 1. Objective
Triển khai `audio_stats.py` đọc metadata & thời lượng toàn bộ tệp audio hợp lệ bằng `mutagen` (ưu tiên) và `ffprobe` (fallback tùy chọn), tính tốc độ nói và tương quan với độ dài transcript.

### 2. Why
Kiểm tra độ khớp giữa độ dài âm thanh thực tế và transcript ASR (phát hiện các ca ASR nhận dạng sót nửa bài hoặc audio rỗng/hỏng header), đồng thời định lượng dữ liệu phục vụ hướng mở rộng đa phương thức.

### 3. Prerequisites
- Step 01 (+ Revision 01, `mutagen` được cài trong `.venv/`) và Step 02 (hạ tầng `pipeline.py`, `report.py`) hoàn tất.

### 4. Scope
- Triển khai `vov_data_analysis/audio_stats.py` và `tests/analysis/test_audio_stats.py`.

### 5. Out of Scope
- Không sửa/convert tệp audio; không chạy mô hình ASR trên audio.

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `vov_data_analysis/audio_stats.py`
- `tests/analysis/test_audio_stats.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (khi chạy kiểm tra cục bộ):** `artifacts/reports/eda_step06_audio/tables/audio_summary.csv`, `artifacts/reports/eda_step06_audio/tables/audio_correlations.csv`, `artifacts/reports/eda_step06_audio/eda_summary.json`, `artifacts/reports/eda_step06_audio/run_metadata.json`, `artifacts/reports/eda_step06_audio/eda_manifest.json`
- **Read-Only (Cấm sửa):** thư mục `vov_data_collector/data/audio/`, `data/processed/records_v1.jsonl`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `vov_data_analysis/pipeline.py`
- `vov_data_analysis/report.py`
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`

### 8. Implementation Details
- Chỉ mở các tệp có `has_audio == True` và `audio_state.integrity_passed == True` và `audio_rel_path is not None`.
- Kiểm tra an toàn đường dẫn bằng `Path.resolve()` + `Path.relative_to(raw_data_dir)` (cấm symlink thoát thư mục thô).
- Đọc với `mutagen.File(audio_path)`: lấy `info.length`, `sample_rate`, `bitrate`, codec.
- Nếu `mutagen` trả `None` hoặc `length <= 0` và `use_ffprobe_fallback=True` và `shutil.which("ffprobe")` có sẵn: gọi `ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1` với `shell=False` và `timeout=ffprobe_timeout_sec`.
- Tính `words_per_minute = word_count_original / (duration_sec / 60.0)` và `chars_per_second = char_count_original / duration_sec` (khi `duration_sec >= min_valid_duration_sec` và có text).
- Tính hệ số tương quan **Pearson `r`** và **Spearman `ρ`** kèm p-value giữa `duration_sec` và `char_count_original`, `word_count_original` (lưu ý diễn giải đây là **tín hiệu rà soát**, không mặc nhiên kết luận audio và transcript khớp từng câu).
- Phát hiện outlier theo IQR và đăng ký `audio_stats` vào `pipeline.py`/`report.py` (`--modules audio_stats`).

### 9. Input / Output
- **Input:** `LoadedCorpus`, `AnalysisConfig`, `repo_root`.
- **Output:** `AudioStatsOutput` (`result: AudioStatsResult`, `audio_summary_df`, `audio_correlations_df`).

### 10. Edge Cases
- `439` bản ghi thiếu audio + `21` bản ghi `error_audio` theo baseline Phase 02.
- Tệp audio lỗi header dù đã qua kiểm định SHA-256.
- `ffprobe` chưa cài trên máy (`shutil.which("ffprobe") is None`) → ghi nhận `ffprobe_available=False`, không crash.
- Duration `<= 0` → gắn cờ `invalid_duration`, loại khỏi phép chia tốc độ nói để tránh chia cho 0; `n < 2` hoặc phương sai bằng `0` → trả tương quan `None`.

### 11. Testing Plan
- Dùng thư viện chuẩn `wave` tạo file `.wav` tổng hợp 2 giây và 5 giây trong `tmp_path` để test `mutagen` thật; mock `mutagen`/`subprocess` để test fallback `ffprobe`, timeout, `ffprobe` vắng mặt, file hỏng, `n < 2` trả `None`, và symlink thoát `raw_data_dir`.

### 12. Validation Commands
```powershell
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_audio_stats.py -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis
```

### 13. Expected Artifacts
- Module `audio_stats.py` và bộ kiểm thử tổng hợp.

### 14. Acceptance Criteria
- Đọc chính xác thời lượng tệp tổng hợp, xử lý an toàn 100% file lỗi/thiếu mà không làm dừng pipeline.

### 15. Human Review
- Kiểm tra tỷ lệ audio hợp lệ đọc được thành công trên máy cục bộ và các outlier audio–text bất thường (nếu có).

### 16. Risks & Mitigation
- *Rủi ro:* `mutagen` không đọc được vài tệp định dạng lạ (`.amr`/`.wma`) khi máy chưa cài `ffprobe`. *Giảm thiểu:* Báo cáo rõ số tệp không đọc được theo từng đuôi mở rộng để người dùng cân nhắc cài `ffmpeg` cục bộ nếu tỷ lệ lỗi đáng kể.

### 17. Dependencies for Next Step
- Cung cấp bảng audio cho `visualization.py` và `report.py` (Step 09).

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 06 audio duration and correlation analysis`

---

## Step 07 — Transcript Quality, Editing Severity & ASR Noise Analysis

### 1. Objective
Triển khai `asr_analysis.py` phân tích sai lệch giữa `original_text` và `edited_text`, tách biệt lỗi ASR với biên tập rút gọn/viết lại, thống kê lặp từ/ký tự bất thường, phát hiện template mở đầu/kết thúc và xuất mẫu rà soát cho `RQ5`.

### 2. Why
Xác lập baseline định lượng và định tính về tác động của nhiễu ASR trước khi thiết kế chiến lược tăng cường độ bền vững ở Phase 07–08 (`RQ5`), đồng thời phát hiện các template phát thanh gây nhiễu cho Topic Discovery (Step 08).

### 3. Prerequisites
- Step 01 (+ Revision 01) và Step 02 (hạ tầng `pipeline.py`, `report.py`) hoàn tất.

### 4. Scope
- Triển khai `vov_data_analysis/asr_analysis.py` và `tests/analysis/test_asr_analysis.py`.

### 5. Out of Scope
- Không chỉnh sửa `original_text` hay tự động cắt template khỏi `records_v1.jsonl`.

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `vov_data_analysis/asr_analysis.py`
- `tests/analysis/test_asr_analysis.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (khi chạy rà soát ASR cục bộ):** `artifacts/reports/eda_step07_asr/tables/asr_divergence_summary.csv`, `artifacts/reports/eda_step07_asr/tables/asr_template_patterns.csv`, `artifacts/reports/eda_step07_asr/manual_review/asr_divergence_samples.csv`, `artifacts/reports/eda_step07_asr/eda_summary.json`, `artifacts/reports/eda_step07_asr/run_metadata.json`, `artifacts/reports/eda_step07_asr/eda_manifest.json`
- **Read-Only (Cấm sửa):** `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `vov_data_analysis/pipeline.py`
- `vov_data_analysis/report.py`
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`

### 8. Implementation Details
- Tính thống kê mô tả cho `pair_char_similarity`, `pair_cer_proxy`, `pair_wer_proxy`, `pair_length_ratio` trên tập `has_paired_transcripts == True`.
- Thống nhất phân tầng **5 mức `pair_cer_proxy`** (`[PRELIMINARY]`): `clean_or_near_exact` (`[0, 0.02)`), `minor_asr_or_edits` (`[0.02, 0.10)`), `moderate_divergence` (`[0.10, 0.25)`), `heavy_divergence` (`[0.25, 0.50)`), `extreme_or_rewrite` (`>= 0.50`), kết hợp nhánh `pair_length_ratio` cực đoan (`< 0.5` hoặc `> 2.0`).
- Thống kê phân bố `word_repetition_ratio_*` và `non_vietnamese_char_ratio_*` giữa `original` vs `edited`.
- Khai phá tiền tố-hậu tố thường gặp ở `template_edge_chars` (`>= template_min_doc_freq_ratio`), **giữ mọi trích đoạn/mẫu có nguy cơ chứa tên riêng trong `manual_review/` cục bộ**, chỉ xuất thống kê tổng hợp an toàn ra bảng công khai.
- Lấy mẫu phân tầng theo 5 dải `pair_cer_proxy` + nhóm `pair_length_ratio` cực đoan vào `manual_review/asr_divergence_samples.csv` để thực hiện **rà soát mẫu ASR ngay tại Step 07**, và kết nối `asr_analysis` vào `pipeline.py`/`scripts/run_eda.py`.

### 9. Input / Output
- **Input:** `LoadedCorpus`, `AnalysisConfig`.
- **Output:** `AsrAnalysisOutput` (`result: AsrAnalysisResult`, `divergence_summary_df`, `template_patterns_df`, `manual_review_tables`).

### 10. Edge Cases
- `pair_cer_proxy > 1.0`; `pair_length_ratio` cực đoan (`< 0.5` hoặc `> 2.0`); bản ghi chỉ có 1 bản (`has_paired_transcripts=False`); transcript ngắn hơn `template_edge_chars`; tập `0` cặp trả summary `None`.

### 11. Testing Plan
- Corpus tổng hợp gồm đủ 5 mức `pair_cer_proxy` (gồm `> 1.0`), ca `pair_length_ratio < 0.5` và `> 2.0`, nhiễu lặp từ + intro lặp lại ở `>= 50%` mẫu giả lập; xác minh đếm đúng cả 5 tầng, flag `is_screening_signal_only=True` và phát hiện đúng template lặp.

### 12. Validation Commands
```powershell
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_asr_analysis.py -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis

# Lệnh chạy trích mẫu review ASR cục bộ tại Step 07 (CHỈ chạy khi được yêu cầu):
.\.venv\Scripts\python.exe scripts/run_eda.py --modules asr_analysis --output-dir artifacts/reports/eda_step07_asr
```

### 13. Expected Artifacts
- `asr_analysis.py` + bảng phân tầng 5 mức CER proxy & mẫu review ASR.

### 14. Acceptance Criteria
- Tách bạch rõ mẫu số `has_paired_transcripts=True`, gắn `is_screening_signal_only=True`, ghi rõ giới hạn `pair_cer_proxy`/`pair_wer_proxy` chỉ là **tín hiệu rà soát**, không phải độ chính xác tuyệt đối của ASR engine.

### 15. Human Review (Step 07 ASR Sample Review)
- Duy trì rà soát trực tiếp các mẫu trong `manual_review/asr_divergence_samples.csv` (5 tầng CER + length ratio cực đoan) khi chạy cục bộ để phân biệt lỗi ASR vs biên tập và rà soát PII/tên riêng trong danh sách template trước khi dùng cho Step 08.

### 16. Risks & Mitigation
- *Rủi ro:* Đánh đồng bản tin bị biên tập viên viết lại dài/ngắn với lỗi ASR nặng. *Giảm thiểu:* Theo dõi đồng thời `pair_length_ratio` và tách thành nhóm riêng khi phân tầng.

### 17. Dependencies for Next Step
- Gợi ý danh sách template/stopword cho `topic_discovery.py` (Step 08).

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 07 transcript quality and ASR divergence analysis`

---

## Step 08 — Unsupervised Topic Discovery (**Decision Gate 4**)

### 1. Objective
Triển khai `topic_discovery.py` chạy mô hình hóa chủ đề không giám sát ở cấp đại diện cụm (`TF-IDF` + `K-Means` + `NMF`) qua nhiều giá trị `K`, đo Silhouette Score & Multi-seed Stability, xuất từ khóa nổi bật và gói đại diện cụm phục vụ thiết kế Taxonomy Phase 04.

### 2. Why
Đảm bảo bộ chủ đề trong `vov_taxonomy/taxonomy.yaml` được đề xuất từ cấu trúc thực tế của kho dữ liệu VOV thay vì tự nghĩ ra danh mục chủ quan.

### 3. Prerequisites
- Step 01 (+ Revision 01), Step 02 và Step 03 (Decision Gate 2 xác nhận cụm sạch trên dữ liệu thật khi chạy chính thức) hoàn tất; tham khảo kết quả template đã rà soát sạch PII từ Step 07.

### 4. Scope
- Triển khai `vov_data_analysis/topic_discovery.py`.
- Kết nối `topic_discovery` vào `pipeline.py`, `report.py` và `scripts/run_eda.py` (`--modules topic_discovery`).
- Viết `tests/analysis/test_topic_discovery.py`.

### 5. Out of Scope
- Tuyệt đối **không** chốt danh mục chủ đề (`taxonomy.yaml` giữ nguyên `draft`); không gán nhãn Gold/Silver; không xuất toàn bộ tài liệu gán cụm làm nhãn tự động cho Student; chưa viết Notebook 04 (thuộc Step 10).

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `vov_data_analysis/topic_discovery.py`
- `tests/analysis/test_topic_discovery.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (khi chạy Gate 4 cục bộ tại Step 08):** `artifacts/reports/eda_gate4_topics/tables/topic_model_selection.csv`, `artifacts/reports/eda_gate4_topics/tables/topic_top_keywords.csv`, `artifacts/reports/eda_gate4_topics/manual_review/topic_representatives.csv`, `artifacts/reports/eda_gate4_topics/eda_summary.json`, `artifacts/reports/eda_gate4_topics/run_metadata.json`, `artifacts/reports/eda_gate4_topics/eda_manifest.json`
- **Read-Only (Cấm sửa):** `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `vov_data_analysis/pipeline.py`
- `vov_data_analysis/report.py`
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`

### 7b. Conditional Files to Modify (Chỉ cập nhật khi thỏa đủ điều kiện Gate)
- `research/experiment_log.md` — **CHỈ** được phép cập nhật khi thỏa đồng thời 3 điều kiện: (1) đã có kết quả chạy cục bộ thực tế, (2) người dùng đã xác nhận kết luận Decision Gate 4, và (3) có yêu cầu ghi nhận kết quả. Tuyệt đối không cập nhật chỉ vì synthetic tests pass.

### 8. Implementation Details
- Chọn **đúng 1 đại diện cho mỗi `duplicate_cluster_id`** (mặc định `edited_first`, fallback `original_text`), đồng thời tính và xuất đầy đủ **`total_clusters_input`**, **`clusters_used`**, **`clusters_excluded`** và bảng lý do loại (`no_usable_text`, `below_min_char_length`, `empty_after_template_removal`).
- Làm sạch phục vụ TF-IDF (không sửa dữ liệu gốc): hạ chữ thường NFC, loại stopword tiếng Việt + template stopwords cấu hình (lưu SHA-256 tài nguyên vào `resource_fingerprints`), tùy chọn tách từ tiếng Việt (`pyvi`) nếu bật.
- Vector hóa `TfidfVectorizer(ngram_range=..., min_df=..., max_df=..., max_features=...)`.
- Với mỗi `k` trong `k_values`:
  - Chạy `KMeans(n_clusters=k, random_state=seed, n_init="auto")` → tính Silhouette Score, phân bố kích thước cụm, Top-K keywords theo centroid.
  - Chạy `NMF(n_components=k, init="nndsvda", random_state=seed)` → tính Reconstruction Error (`frobenius`), kích thước cụm theo `argmax`, Top-K keywords theo ma trận `H`.
  - Tính **Topic Stability** bằng **duy nhất thuật toán đối sánh một-một Hungarian (`scipy.optimize.linear_sum_assignment`)** tối đa hóa tổng Jaccard Top-K keywords giữa các cặp seed trong `stability_seeds` (tuyệt đối không dùng greedy/argmax nhiều-về-một).
- Xuất `manual_review/topic_representatives.csv` (chỉ lưu cục bộ vì keywords/trích đoạn có thể chứa tên riêng/PII) và các CSV tổng hợp (`topic_model_selection.csv`, `topic_top_keywords.csv`) để con người đọc ngay cho **Gate 4** tại Step 08.

### 9. Input / Output
- **Input:** `LoadedCorpus`, `AnalysisConfig`.
- **Output:** `TopicDiscoveryOutput` (`result: TopicDiscoveryResult`, `model_selection_df`, `top_keywords_df`, `manual_review_tables`, `resource_fingerprints`).

### 10. Edge Cases
- Số đại diện cụm `<= max(k_values)` (tự động lọc `k < clusters_used` và ghi vào `k_values_skipped`).
- Có cụm bị loại do `below_min_char_length` hoặc `empty_after_template_removal`.
- Từ vựng rỗng sau khi lọc `min_df`/`max_df` → báo `TopicDiscoveryConfigError` rõ ràng.

### 11. Testing Plan
- Tập dữ liệu tổng hợp gồm 18 văn bản chia thành 3 nhóm chủ đề rõ ràng + 2 bản ghi trùng lặp cùng 1 cụm + 1 cụm quá ngắn/bị loại (kiểm chứng báo đúng `total_clusters_input`, `clusters_used`, `clusters_excluded` và lý do); kiểm chứng tính tái lập theo `seed`, Silhouette đạt đỉnh ở `K=3`, **hàm `compute_hungarian_topic_stability` dùng `scipy.optimize.linear_sum_assignment` (khác biệt đúng với greedy trong case đối lập)**, và xử lý `k >= n_samples`.
- Test chạy `scripts/run_eda.py --modules topic_discovery --output-dir <tmp>` trên dữ liệu synthetic.

### 12. Validation Commands
```powershell
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_topic_discovery.py -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis

# Lệnh chạy Gate 4 cục bộ để đọc CSV trực tiếp ngay tại Step 08 (CHỈ chạy khi được yêu cầu):
.\.venv\Scripts\python.exe scripts/run_eda.py --modules topic_discovery --output-dir artifacts/reports/eda_gate4_topics
```

### 13. Expected Artifacts
- `topic_discovery.py` + bảng CSV đánh giá `K` và Top keywords ứng viên.

### 14. Acceptance Criteria
- Chạy tái lập 100% theo `seed=42`, chọn đúng 1 văn bản/cụm, báo đủ lý do lọc cụm, dùng chuẩn Hungarian `linear_sum_assignment`.
- **Trạng thái Gate 4:** giữ **`pending`** nếu chỉ mới chạy synthetic test; quyết định sơ bộ đọc trực tiếp từ `tables/topic_model_selection.csv`, `tables/topic_top_keywords.csv` và `manual_review/topic_representatives.csv` ngay tại Step 08 (Notebook 04 ở Step 10 chỉ hỗ trợ trực quan hóa & đối chiếu lại).

### 15. Human Review (**Decision Gate 4**)
- **Người duyệt:** Chủ dự án / Domain Reviewer; **nơi ghi kết luận:** `research/experiment_log.md`.
- **Đọc trực tiếp ngay tại Step 08:** `tables/topic_model_selection.csv`, `tables/topic_top_keywords.csv`, `manual_review/topic_representatives.csv` (bảo vệ PII/tên riêng, không chép trích đoạn ra tài liệu Git) để lập danh sách chủ đề ứng viên & ca pha trộn `content_type` cho Phase 04.

### 16. Risks & Mitigation
- *Rủi ro:* Khám phá chủ đề trên toàn bộ 2.521 cụm gây *conceptual leakage* nhẹ cho tập `Gold Test` về sau, hoặc nhầm lẫn biến nhóm với biến phân tầng. *Giảm thiểu:* Ghi nhận giới hạn này; chỉ diễn giải ở mức vĩ mô; ở Phase 05 dùng `duplicate_cluster_id` làm **biến nhóm (group key)** tách biệt hoàn toàn khỏi **biến phân tầng (stratification)**; không mang nhãn/từ khóa TF-IDF sang Phase 05–07.

### 17. Dependencies for Next Step
- Toàn bộ 7 module phân tích hoạt động đã nối vào `pipeline.py`/`report.py` (kèm bản ghi tương thích `category_audit="skipped"`) và sẵn sàng cho Step 09 hoàn thiện biểu đồ, báo cáo Markdown đầy đủ & kiểm thử E2E.

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 08 unsupervised topic discovery`

---

## Step 09 — Visualization, Full Reporting/Reuse Guards & End-to-End Pipeline/CLI

### 1. Objective
Triển khai `visualization.py`, hoàn thiện đầy đủ `report.py` (báo cáo Markdown tiếng Việt, cơ chế kiểm định tái sử dụng `--report-only` nghiêm ngặt), `pipeline.py` và CLI `scripts/run_eda.py` để tạo trọn bộ `eda_summary.json`, `eda_report.md`, `tables/`, `figures/`, `manual_review/`, `run_metadata.json` và `eda_manifest.json`.

### 2. Why
Hợp nhất toàn bộ 7 module phân tích hoạt động thành quy trình E2E chuẩn hóa, trực quan hóa đầy đủ biểu đồ và khóa chặt an toàn tái sử dụng / chống gián đoạn trước khi chạy trên dữ liệu thật ở Step 10.

### 3. Prerequisites
- Steps 01–08 hoàn tất và pass toàn bộ unit tests.

### 4. Scope
- Triển khai `vov_data_analysis/visualization.py`.
- Hoàn thiện `vov_data_analysis/report.py` (báo cáo tiếng Việt, tách `technical_status` vs `review_status`, kiểm định tái sử dụng 4 lớp), `vov_data_analysis/pipeline.py` (full DAG cho 7 module hoạt động + bản ghi tương thích `category_audit="skipped"`, `--dry-run`, `--report-only`) và `scripts/run_eda.py`.
- Mở rộng `tests/analysis/test_visualization_and_report.py` (thêm biểu đồ, Markdown, `--report-only`) và `tests/analysis/test_pipeline_and_cli.py` (thêm E2E đầy đủ 7 module).

### 5. Out of Scope
- Chưa viết 4 Jupyter notebooks và chưa chạy EDA chính thức trên kho VOV thật (thuộc Step 10).

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `vov_data_analysis/visualization.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (E2E trên synthetic tmp_path trong test):** không ghi đè `artifacts/reports/eda_v1/` thật.
- **Read-Only (Cấm sửa):** `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `vov_data_analysis/report.py`
- `vov_data_analysis/pipeline.py`
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`
- `tests/analysis/test_visualization_and_report.py`
- `tests/analysis/test_pipeline_and_cli.py`

### 8. Implementation Details
- `visualization.py`: Sinh 8 biểu đồ PNG 300 DPI với `matplotlib.use("Agg")`, font `DejaVu Sans`, đóng figure trong `finally`, ghi nguyên tử `.tmp` → `os.replace`.
- `report.py`:
  - Tạo `EdaSummaryReport` (tách `technical_status` vs `review_status="pending_human_review"`), `RunMetadata`, `eda_report.md` tiếng Việt (`[PRELIMINARY / EXPERIMENTAL]` cho các ngưỡng heuristic), ghi vào thư mục làm việc/staging riêng và **chỉ xuất `eda_manifest.json` với `technical_status="complete"` sau khi xác minh toàn bộ file đầu ra khớp SHA-256** (đủ 7 module hoạt động `completed`/`skipped` + bản ghi tương thích `category_audit` là `skipped`, `reason="excluded_by_project_scope"`, `category_audit=None`).
  - Kiểm định tái sử dụng (`verify_eda_outputs` / `--report-only`): kiểm tra đủ (1) `eda_manifest.json` & checksum mọi artifact đầu ra, (2) `InputFingerprints`, (3) `config_snapshot_sha256`, và (4) `resource_fingerprints` từng module hoạt động (tokenizer cục bộ, file stopwords/templates). **Từ chối gộp/tái dùng** nếu có bất kỳ thay đổi nào dù `records_v1.jsonl` giữ nguyên.
- `pipeline.py`: Chạy theo DAG 7 module hoạt động với `corpus.dataframe_copy()`, đo thời gian từng module, hỗ trợ `--modules`, `--dry-run`, `--report-only --from-artifacts`.

### 9. Input / Output
- **Input:** `AnalysisConfig`, cờ CLI.
- **Output:** Bộ artifacts chuẩn trong `artifacts/reports/<run_tag>/` + `EdaPipelineRunResult`.

### 10. Edge Cases
- Chạy một phần (`--modules`) gắn `technical_status="partial"`; chạy bị lỗi/gián đoạn giữa chừng gắn `technical_status="interrupted"`/`"failed"`, không được phép gán `complete`.
- Đổi cấu hình phân tích, đổi tokenizer hoặc đổi file stopwords/templates trong khi `records_v1.jsonl` giữ nguyên → `--report-only` phải từ chối (`config_mismatch` / `resource_fingerprint_mismatch`).
- Chạy đè lần 2 lên thư mục đã hoàn chỉnh không truyền `--force-overwrite` → dừng an toàn.

### 11. Testing Plan
- `test_visualization_and_report.py` *(mở rộng từ Step 02)*: bổ sung kiểm tra tạo đủ PNG không rò bộ nhớ, `eda_report.md`, `EdaSummaryReport` pass `eda_report.schema.json`, `verify_eda_outputs()` phát hiện sửa 1 byte trên CSV/JSON, và **từ chối `--report-only` khi đổi tham số config, đổi tokenizer spec hoặc đổi nội dung file stopwords dù `records_v1.jsonl` không đổi** (bên cạnh các test partial/overwrite/gián đoạn đã có ở Step 02).
- `test_pipeline_and_cli.py` *(mở rộng từ Step 02)*: bổ sung E2E trên `tmp_repo` tổng hợp đầy đủ 7 module hoạt động + bản ghi tương thích `category_audit="skipped"`, `--report-only`, lỗi checksum lệch (bên cạnh các test Step 02).

### 12. Validation Commands
```powershell
.\.venv\Scripts\python.exe -m pytest tests/analysis/ -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe scripts/run_eda.py --help
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis
.\.venv\Scripts\python.exe -m ruff format --check vov_data_analysis scripts tests/analysis
```

### 13. Expected Artifacts
- Toàn bộ package `vov_data_analysis/` và `scripts/run_eda.py` hoàn chỉnh, sẵn sàng cho Notebook và Official Local Run.

### 14. Acceptance Criteria
- 100% E2E synthetic pipeline pass, tái lập từng byte ở `eda_summary.json` (trừ timestamp), và vượt qua `verify_eda_outputs()`.

### 15. Human Review
- Kiểm tra cấu trúc `eda_report.md` và biểu đồ thử nghiệm sinh từ dữ liệu tổng hợp.

### 16. Risks & Mitigation
- *Rủi ro:* `matplotlib` lỗi hiển thị dấu tiếng Việt hoặc tràn lề chữ trên Windows. *Giảm thiểu:* Chuẩn hóa `DejaVu Sans` + `constrained_layout=True` / `bbox_inches="tight"`.

### 17. Dependencies for Next Step
- Bàn giao toàn bộ API và pipeline hoàn chỉnh cho Step 10 (Notebooks & Official Local Run).

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 09 visualization, atomic reporting and full CLI pipeline`

---

## Step 10 — Interactive Notebooks, Official Local EDA Run & Documentation Sync

### 1. Objective
Xây dựng 4 Jupyter Notebooks chuẩn sạch (`notebooks/01..04`, với notebook 03 là `03_dedup_audit.ipynb`), kiểm thử vệ sinh notebook tự động, thực thi EDA chính thức trên dữ liệu VOV cục bộ (`2.611` bản ghi — **chỉ khi được yêu cầu**), đối chiếu & chốt **3 Decision Gates hiệu lực (Gates 2, 3, 4; ghi nhận Gate 1 đã đóng — `N/A — chủ dự án loại nhãn cũ khỏi phạm vi, chưa khảo sát nguồn`)** với sự rà soát của người dùng (Notebook 04 diễn giải bổ sung cho Gate 4 trên **đúng cùng phiên bản dữ liệu & cấu hình**), và đồng bộ tài liệu dự án (`research/experiment_log.md`, `research/roadmap.md`, `README.md`, kiểm tra đồng bộ `research/research_questions.md`, `research/literature_review.md`, `research/methodology.md`, `AGENTS.md`).

### 2. Why
Biến kết quả tính toán thành báo cáo nghiên cứu có diễn giải của con người và bằng chứng thực nghiệm sẵn sàng chuyển sang **Phase 04 (`vov_taxonomy`)** và **Phase 05 (`vov_dataset`)**, đồng thời bảo đảm không có sự lệch pha giữa code thực tế và tài liệu dự án.

### 3. Prerequisites
- Step 09 hoàn tất; toàn bộ unit/integration/E2E tests đều pass.

### 4. Scope
- Tạo 4 notebooks trong `notebooks/` gọi thẳng module `vov_data_analysis.*`.
- Tạo `tests/analysis/test_notebook_hygiene.py`.
- Chạy `scripts/run_eda.py` trên dữ liệu cục bộ (`artifacts/reports/eda_v1/` — chỉ khi được yêu cầu).
- Thực hiện Human Review cho 3 Decision Gates hiệu lực (Gates 2, 3, 4) + rà soát mẫu ASR và kiểm chứng Notebook 04 đọc đúng phiên bản dữ liệu/cấu hình đã chạy ở Step 08/10.
- Xóa toàn bộ cell outputs của 4 notebooks trước khi chốt.
- Cập nhật `notebooks/README.md`, `vov_data_analysis/README.md`, `README.md`, `research/roadmap.md`, `research/experiment_log.md` (chọn mã `EXP-YYYY-NNN` theo đúng quy ước và **thời điểm chạy thật**, không ghi transcript thật hay tên riêng PII).
- Kiểm tra rà soát trạng thái/tham chiếu nhãn cũ ở `research/research_questions.md`, `research/literature_review.md`, `research/methodology.md`, `vov_taxonomy/taxonomy.yaml` và `AGENTS.md` (xin duyệt trước khi sửa `AGENTS.md` hoặc các tài liệu ngoài phạm vi nếu có chỉnh sửa).

### 5. Out of Scope
- Không chốt `vov_taxonomy/taxonomy.yaml` (thuộc Phase 04); không gán nhãn Gold/Silver (thuộc Phase 05); không ghi nội dung chứa PII/tên riêng vào tài liệu Git.

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `notebooks/01_corpus_overview.ipynb`
- `notebooks/02_transcript_length_and_asr_quality.ipynb`
- `notebooks/03_dedup_audit.ipynb`
- `notebooks/04_topic_discovery.ipynb`
- `tests/analysis/test_notebook_hygiene.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (chạy chính thức cục bộ):** `artifacts/reports/eda_v1/eda_summary.json`, `artifacts/reports/eda_v1/eda_report.md`, `artifacts/reports/eda_v1/run_metadata.json`, `artifacts/reports/eda_v1/eda_manifest.json`, `artifacts/reports/eda_v1/tables/*.csv` *(local only)*, `artifacts/reports/eda_v1/figures/*.png` *(local only)*, `artifacts/reports/eda_v1/manual_review/*` *(local only)*
- **Read-Only (Cấm sửa):** `vov_data_collector/data/**`, `data/processed/records_v1.jsonl` (trừ trường hợp Gate 2 có quyết định rerun Phase 02 `--from-interim` riêng cho `deduplication.*`)

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `notebooks/README.md`
- `vov_data_analysis/README.md`
- `README.md`
- `research/roadmap.md`
- `research/experiment_log.md`
- `research/research_questions.md`, `research/literature_review.md`, `research/methodology.md` *(nếu kiểm tra cần đồng bộ quyết định loại nhãn cũ & trạng thái Phase 03)*
- `AGENTS.md` *(chỉ kiểm tra đồng bộ mục Current Development Progress / mô tả Phase 03 và xin duyệt trước khi sửa nếu có chỉnh sửa)*

### 8. Implementation Details
- Mỗi notebook chỉ chứa cell Markdown giải thích câu hỏi/diễn giải + cell Python ngắn gọi hàm `vov_data_analysis.*` và hiển thị bảng/biểu đồ từ `artifacts/reports/eda_v1/`.
- Notebook `04_topic_discovery.ipynb` đầu cell phải đối chiếu `eda_manifest.json` (`input_fingerprints`, `config_snapshot_sha256`) để xác nhận bảng CSV/từ khóa đang diễn giải khớp **đúng phiên bản dữ liệu & cấu hình** của lần chạy chính thức.
- `test_notebook_hygiene.py` dùng `nbformat` kiểm tra 100% file `.ipynb` trong `notebooks/`: không có `outputs`, `execution_count is None`, không chứa pattern đường dẫn cá nhân (`C:\`, `G:\`, `/Users/`), không chứa khóa `24-hex` thật.
- Chạy chính thức từ root (khi được người dùng yêu cầu): `.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml`.

### 9. Input / Output
- **Input:** `data/processed/records_v1.jsonl` (đã verify), cấu hình cục bộ (đường dẫn tokenizer PhoBERT/BamiBERT nếu có).
- **Output:** `artifacts/reports/eda_v1/*` (cục bộ, git-ignored), 4 notebook sạch không output, nhật ký `EXP-YYYY-NNN` (theo ngày chạy thực tế).

### 10. Edge Cases
- Chạy notebook trên máy Windows khác CWD (bảo đảm cell đầu dò tìm `REPO_ROOT` bằng `AGENTS.md` hoặc `Path.cwd()`).
- Notebook còn sót output widget metadata hoặc đường dẫn cá nhân.
- Thiếu exact tokenizer của PhoBERT/BamiBERT → Gate 3 vẫn giữ `pending`, không đánh dấu hoàn tất toàn bộ Phase 03 khi Gate chưa đủ bằng chứng.

### 11. Testing Plan
- `test_notebook_hygiene.py` + chạy lại toàn bộ `pytest tests/preprocessing/ tests/analysis/` (bảo đảm không làm hỏng bất kỳ test nào của Phase 02 & Phase 03).

### 12. Validation Commands
```powershell
.\.venv\Scripts\python.exe -m pytest tests/preprocessing/ tests/analysis/ -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe -m ruff check vov_data_preprocessing vov_data_analysis scripts tests
.\.venv\Scripts\python.exe -m ruff format --check vov_data_preprocessing vov_data_analysis scripts tests
git status --short --untracked-files=all
git diff --check
git check-ignore -v artifacts/reports/eda_v1/ configs/analysis.local.yaml
```

### 13. Expected Artifacts
- Bộ báo cáo EDA chính thức cục bộ `artifacts/reports/eda_v1/` đã kiểm định `verify_eda_outputs()`.
- 4 notebook sạch sẵn sàng đưa lên Git.

### 14. Acceptance Criteria
- Toàn bộ checklist nghiệm thu cuối Phase 03 bên dưới đạt 100% (tách bạch `technical_status == "complete"` với `review_status == "approved"` sau khi hoàn tất Human Review).

### 15. Human Review
- Nghiệm thu toàn bộ kết quả thực tế tại `artifacts/reports/eda_v1/eda_report.md` + `manual_review/` (bảo vệ PII/tên riêng) và chốt bằng văn bản **3 Decision Gates hiệu lực (Gates 2, 3, 4; ghi nhận Gate 1 đóng — `N/A`)** trước khi chuyển sang Phase 04.

### 16. Risks & Mitigation
- *Rủi ro:* Quên xóa cell output chứa transcript thật trong `.ipynb` trước khi commit. *Giảm thiểu:* Bắt buộc `test_notebook_hygiene.py` fail ngay nếu còn `outputs`, kiểm tra sạch PII trước khi cập nhật `experiment_log.md`, và giữ trạng thái Gate `pending` nếu thiếu rà soát dữ liệu thật.

### 17. Dependencies for Next Step
- Bàn giao toàn bộ bằng chứng thực nghiệm Phase 03 để bắt đầu **Phase 04 (`vov_taxonomy`)** và **Phase 05 (`vov_dataset`)**.

### 18. Suggested Git Commit Message
`feat(analysis): complete phase 03 notebooks, official local EDA validation and docs sync`

---

## 3. Bảng Theo dõi Tiến độ Triển khai (Markdown Checklist)

- [x] **Step 01:** Foundation, Configuration, Schemas, Verified Data Loader & CLI Base *(Đã nghiệm thu kỹ thuật synthetic offline + Revision 01)*
- [ ] **Step 02:** Pipeline & Partial Report Foundation *(Gate 1 đóng: `N/A — chủ dự án loại nhãn cũ khỏi phạm vi, chưa khảo sát nguồn`)*
- [ ] **Step 03:** Deduplication Audit & Inter-Cluster Scan (**Decision Gate 2**)
- [ ] **Step 04:** Corpus Statistics, Missingness & Eligibility Analysis
- [ ] **Step 05:** Transcript Length & Four-Method Input Analysis (**Decision Gate 3**)
- [ ] **Step 06:** Audio Duration & Audio-Text Correlation
- [ ] **Step 07:** Transcript Quality, 5-Bin ASR Proxy & Screening Review
- [ ] **Step 08:** Unsupervised Topic Discovery (**Decision Gate 4**)
- [ ] **Step 09:** Visualization, Full Reporting/Reuse Guards & End-to-End Pipeline/CLI
- [ ] **Step 10:** Interactive Notebooks, Official Local EDA Run & Documentation Sync

---

## 4. Checklist Nghiệm thu Cuối Phase 03 (Final Acceptance Checklist)

- [ ] Toàn bộ test tự động (`pytest tests/analysis/` và `pytest tests/preprocessing/`) đạt 100% trên dữ liệu tổng hợp, offline, không dùng dữ liệu VOV thật (`technical_status` của code & tests).
- [ ] `ruff check` và `ruff format --check` sạch 0 lỗi; `python -W error::RuntimeWarning -m vov_data_analysis.schemas` thoát mã 0.
- [ ] Đã chạy `scripts/run_eda.py` thành công trên `2.611` bản ghi cục bộ khi được yêu cầu (`technical_status == "complete"`), `verify_eda_outputs()` xác minh toàn vẹn checksum mọi artifact, config snapshot và resource fingerprints trong `artifacts/reports/eda_v1/` (với 7 module hoạt động `completed`/`skipped` và bản ghi tương thích `category_audit="skipped"`, `reason="excluded_by_project_scope"`).
- [ ] Đã chốt rõ bằng văn bản (`review_status == "approved"`) cả **3 Decision Gates hiệu lực** trên dữ liệu thật (và ghi nhận Gate 1 đã đóng do thay đổi phạm vi: `N/A — chủ dự án loại nhãn cũ khỏi phạm vi, chưa khảo sát nguồn`): (1) **Gate 2** ngưỡng dedup (sau rà soát 100% hợp `size=8`, `size=4`, `5` cụm `size=3`, `10` cụm `near` & liên cụm `[0.75, tau_verify)` / `>= tau_verify`); (2) **Gate 3** chiến lược chunking dựa trên exact tokenizer cho PhoBERT `256` / BamiBERT `2048` (kèm TF-IDF pre-vocabulary và Qwen3-8B prompt budget); (3) **Gate 4** danh sách chủ đề ứng viên (đọc CSV ở Step 08 và đối chiếu đúng phiên bản qua Notebook 04 ở Step 10).
- [ ] Toàn bộ 4 file `.ipynb` (`01_corpus_overview.ipynb`, `02_transcript_length_and_asr_quality.ipynb`, `03_dedup_audit.ipynb`, `04_topic_discovery.ipynb`) đã được xóa sạch cell outputs/metadata nhạy cảm (pass `test_notebook_hygiene.py`).
- [ ] `vov_data_collector/data/` và `data/processed/records_v1.jsonl` (trừ trường hợp Gate 2 có quyết định rerun Phase 02 `--from-interim` riêng cho `deduplication.*`) không bị chỉnh sửa ngoài ý muốn, và `existing_category_enabled=false` được giữ nguyên ở Phase 02.
- [ ] `vov_data_analysis/README.md`, `notebooks/README.md`, `README.md`, `research/roadmap.md`, `research/experiment_log.md` (mã `EXP-YYYY-NNN` theo ngày chạy thật), và đồng bộ kiểm tra `research/research_questions.md`, `research/literature_review.md`, `research/methodology.md`, `AGENTS.md` đã được cập nhật số liệu tổng hợp đã kiểm chứng sạch PII.
