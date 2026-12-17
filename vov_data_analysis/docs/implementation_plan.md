# Kế hoạch Triển khai Chi tiết Giai đoạn 03 (`vov_data_analysis` & `notebooks`) — VOV-TopicLens

- **Phiên bản tài liệu:** `1.0.0`
- **Trạng thái:** Approved Design Baseline (Đã phê duyệt kế hoạch; Steps 01–10 chưa triển khai; Gates 1–4 `pending`)
- **Nguyên tắc vận hành:** Triển khai tuần tự từng Step; sau mỗi Step phải chạy đủ lệnh kiểm tra, báo cáo thực tế và dừng chờ phê duyệt mới chuyển sang Step tiếp theo. Tuyệt đối không tự ý chạy trên dữ liệu thật hay commit khi chưa được yêu cầu.

---

## 1. Tổng quan Lộ trình 10 Steps & Thứ tự Ưu tiên

Thiết kế lộ trình gồm **10 Steps** nhỏ gọn, độc lập kiểm thử và ưu tiên đẩy sớm hai Decision Gate có nguy cơ làm Phase 02 phải chạy lại (`Step 02: Existing Category` và `Step 03: Deduplication Audit`).

| Step | Tên nhiệm vụ | Module / Thành phần chính | Phụ thuộc | Decision Gate | Mức ưu tiên |
| --- | --- | --- | --- | --- | --- |
| **Step 01** | Foundation, Config, Schemas, Loader & CLI Base | `__init__.py`, `config.py`, `schemas.py`, `loader.py`, `analysis.example.yaml`, `run_eda.py` | Phase 02 hoàn tất | — | P0 (Nền tảng) |
| **Step 02** | Existing Category Probe/Audit & Incremental Orchestrator Slice 1 | `category_audit.py`, `report.py` (cơ bản), `pipeline.py` (cơ bản), `run_eda.py` (`--modules`) | Step 01 | **Gate 1** | P0 (Quyết định rerun Phase 02 `fresh`) |
| **Step 03** | Deduplication Audit & Inter-Cluster Scan | `dedup_audit.py` + nối `pipeline.py` | Step 01, Gate 1 (khi chạy thật) | **Gate 2** | P0 (Quyết định giữ/sửa ngưỡng Phase 02) |
| **Step 04** | Corpus Statistics, Missingness & Eligibility | `corpus_stats.py` + nối `pipeline.py` | Step 01 | — | P1 |
| **Step 05** | Transcript Length & Multi-Tokenizer Analysis | `transcript_stats.py`, `token_analysis.py` + nối `pipeline.py` | Step 01 | **Gate 3** | P1 (PhoBERT 256 / BamiBERT 2048) |
| **Step 06** | Audio Duration & Audio-Text Correlation | `audio_stats.py` + nối `pipeline.py` | Step 01 | — | P1 |
| **Step 07** | Transcript Quality, 5-Bin ASR Proxy & Screening Review | `asr_analysis.py` + nối `pipeline.py` | Step 01 | — | P1 (Bằng chứng RQ5 & mẫu ASR) |
| **Step 08** | Unsupervised Topic Discovery (Cluster-level) | `topic_discovery.py` + nối `pipeline.py` | Step 01, Gate 2 | **Gate 4** (đọc CSV ngay) | P1 (Ứng viên Taxonomy Phase 04) |
| **Step 09** | Visualization, Full Report/Reuse Guards & E2E CLI | `visualization.py`, hoàn thiện `report.py`, `pipeline.py`, `run_eda.py` | Steps 02–08 | — | P0 (Tích hợp & E2E) |
| **Step 10** | Interactive Notebooks, Official Local EDA, Gates Final & Docs Sync | `notebooks/01..04`, `test_notebook_hygiene.py`, `experiment_log.md`, kiểm tra `AGENTS.md`/`methodology.md` | Step 09 | Cập nhật Gate 4 qua NB04 | P0 (Nghiệm thu Phase 03) |

### Sơ đồ phụ thuộc & Decision Gates

```mermaid
flowchart TD
    S01["Step 01: Foundation, Config, Schemas, Loader & CLI Base"] --> S02["Step 02: category_audit + pipeline/report cơ bản\n(Gate 1 + --modules)"]
    S01 --> S03["Step 03: dedup_audit\n(Gate 2)"]
    S02 -->|"Rerun Phase 02 fresh nếu bật existing_category\n(Phải chốt Gate 1 trước khi khóa snapshot Gate 2)"| S03
    S01 --> S04["Step 04: corpus_stats"]
    S01 --> S05["Step 05: transcript_stats & token_analysis\n(Gate 3: PhoBERT 256 / BamiBERT 2048)"]
    S01 --> S06["Step 06: audio_stats"]
    S01 --> S07["Step 07: asr_analysis\n(Review mẫu ASR)"]
    S03 --> S08["Step 08: topic_discovery\n(Gate 4: Đọc CSV trực tiếp)"]
    S07 -.->|"Template stopword hints"| S08
    S02 & S03 & S04 & S05 & S06 & S07 & S08 --> S09["Step 09: visualization, full report/reuse & E2E CLI"]
    S09 --> S10["Step 10: Notebooks 01..04, Official EDA, Gate Final & Docs Sync"]
```

---

## 1.5. Quy tắc Kiểm soát File & Quy trình Pre/Post-Step (Bắt buộc cho Steps 01–10)

1. **Danh sách đường dẫn được phép duy nhất:** Trong từng Step dưới đây, chỉ các đường dẫn liệt kê tường minh (tính từ root `VOV-TopicLens/`, **tuyệt đối không dùng wildcard**) trong `Files to Create` và `Files to Modify` mới được phép tạo hoặc chỉnh sửa. Tách rõ 4 nhóm:
   - **Files to Create / Files to Modify (Tracked Git):** Chỉ tạo khi có mã thực thi/test sử dụng được trong Step hiện tại (cấm tạo skeleton/placeholder rỗng).
   - **Files Generated (Tracked hoặc Artifact sinh tự động):** Chỉ sinh bằng lệnh hợp lệ của Step.
   - **Local Output Only (`artifacts/reports/...`):** Đường dẫn chạy thử/Gate trên máy cục bộ, bị `.gitignore` loại trừ và tách biệt với đầu ra chính thức `artifacts/reports/eda_v1/`.
   - **Files Read-Only (Cấm sửa):** thư mục `vov_data_collector/data/`, tệp `vov_data_collector/data/manifest.jsonl`, `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`, và mã nguồn Phase 02 trong `vov_data_preprocessing/`.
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

## Step 01 — Foundation, Configuration, Schemas, Verified Data Loader & CLI Skeleton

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

## Step 02 — Existing Category Feasibility Probe & Incremental Gate 1 Execution (**Decision Gate 1**)

### 1. Objective
Triển khai `category_audit.py` kết hợp phần lõi ban đầu của `report.py`, `pipeline.py` và cờ `--modules` trong `scripts/run_eda.py` để khảo sát `visible_cells` trong `manifest.jsonl`, xuất bảng CSV kiểm chứng và chạy kiểm thử/quyết định **Gate 1** ngay tại cuối Step 02.

### 2. Why
Đây là bước có khả năng kích hoạt chạy lại Phase 02 **`fresh`** (Bước 2→7, không `--from-interim`) nếu phát hiện `visible_cells` chứa cột danh mục VOV dùng được. Đồng thời **Gate 1 phải được quyết định trước khi khóa snapshot dữ liệu cho Gate 2 (Step 03)**.

### 3. Prerequisites
- Step 01 hoàn tất.

### 4. Scope
- Triển khai `vov_data_analysis/category_audit.py` với **6 trạng thái `CategoryAuditStatus`** thống nhất (`not_probed`, `manifest_missing`, `candidate_found`, `confirmed_unavailable_in_source`, `available_low_quality`, `available_usable`).
- Triển khai phần lõi tối thiểu sử dụng được của `vov_data_analysis/report.py` (xuất CSV, `eda_summary.json`, `run_metadata.json`, `eda_manifest.json` nguyên tử) và `vov_data_analysis/pipeline.py` (điều phối `--modules` trên các module đã tồn tại kèm `.dataframe_copy()`, gắn `technical_status="partial"` và tách đường dẫn xuất riêng khỏi bản chính thức).
- Nối `--modules` và `--force-overwrite` trong `scripts/run_eda.py`.
- Viết `tests/analysis/test_category_audit.py`.

### 5. Out of Scope
- Không tự sửa `configs/preprocessing.local.yaml`, không tự chạy lại Phase 02.
- Không vẽ biểu đồ (`visualization.py`) hay xuất Markdown đầy đủ (`eda_report.md` thuộc Step 09).
- Không sửa `research/research_questions.md` khi chưa có quyết định của người dùng tại Decision Gate 1.

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `vov_data_analysis/category_audit.py`
- `vov_data_analysis/report.py`
- `vov_data_analysis/pipeline.py`
- `tests/analysis/test_category_audit.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (khi được yêu cầu chạy Gate 1 cục bộ):** `artifacts/reports/eda_gate1_category/tables/category_probe_structure.csv`, `artifacts/reports/eda_gate1_category/tables/category_distribution.csv`, `artifacts/reports/eda_gate1_category/eda_summary.json`, `artifacts/reports/eda_gate1_category/run_metadata.json`, `artifacts/reports/eda_gate1_category/eda_manifest.json`, `artifacts/reports/eda_gate1_category/manual_review/`
- **Read-Only (Cấm sửa):** `vov_data_collector/data/manifest.jsonl`, `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`

### 7b. Conditional Files to Modify (Chỉ cập nhật khi thỏa đủ điều kiện Gate)
- `research/experiment_log.md` — **CHỈ** được phép cập nhật khi thỏa đồng thời 3 điều kiện: (1) đã có kết quả chạy cục bộ thực tế, (2) người dùng đã xác nhận kết luận Decision Gate 1, và (3) có yêu cầu ghi nhận kết quả. Tuyệt đối không cập nhật chỉ vì synthetic tests pass.

### 8. Implementation Details
- **Phân tách 6 trạng thái (`CategoryAuditStatus`):**
  1. `not_probed`: không bật probe và `existing_category_enabled=false`.
  2. `manifest_missing`: bật probe nhưng không tìm thấy `manifest.jsonl` cục bộ.
  3. `candidate_found`: đã probe `visible_cells` và phát hiện cột có khả năng chứa nhãn theo tín hiệu cấu trúc, nhưng chưa xác nhận được ý nghĩa thực tế hoặc chất lượng nhãn.
  4. `confirmed_unavailable_in_source`: đọc read-only `manifest.jsonl` qua `load_manifest_records()`, tổng hợp cấu trúc ẩn danh theo `cell_index`/`line_index` (số bản ghi có cột, tỷ lệ nhiều dòng `\n`, tỷ lệ rỗng, cardinality, độ dài min/median/max — **tuyệt đối không** xuất text thô), xác nhận nguồn không có cột danh mục dùng được → đặt audit nhãn cũ là **`N/A`** và đề xuất thu hẹp `RQ1`.
  5. `available_low_quality`: khi `existing_category_enabled=true`, đã trích xuất nhưng độ phủ thấp, mất cân bằng cực đoan hoặc nhiễu/mâu thuẫn nội cụm cao.
  6. `available_usable`: khi `existing_category_enabled=true`, tính coverage, phân bố lớp, imbalance ratio, Gini, long-tail, độ nhất quán nội cụm **trên chính xác cùng một tập `eligible_labeled_multi_clusters`** (mẫu số `== 0` trả `None`), và trích mẫu phân tầng vào `manual_review/` (`RQ1`).
- **Tích hợp CLI/Pipeline tối thiểu:** `pipeline.py` đăng ký `category_audit`, dùng `corpus.dataframe_copy()`, và xuất bảng + `eda_summary.json` + `eda_manifest.json` với `technical_status="partial"`, `review_status="pending_human_review"` vào thư mục riêng `artifacts/reports/eda_gate1_category/`.

### 9. Input / Output
- **Input:** `LoadedCorpus`, `AnalysisConfig`, tùy chọn read-only `manifest.jsonl`.
- **Output:** `CategoryAuditOutput` (`result: CategoryAuditResult`, `probe_structure_df`, `category_distribution_df`, `manual_review_tables`, `resource_fingerprints`).

### 10. Edge Cases
- `manifest.jsonl` không tồn tại trên môi trường chỉ có `records_v1.jsonl` → trả `manifest_missing`, không crash.
- Tập cụm nhiều thành viên đủ nhãn có kích thước `0` → `intra_cluster_consistency = None` (mẫu số `0`).
- Độ dài mảng `visible_cells` khác nhau giữa các bản ghi hoặc ô gộp `tiêu đề\nchuyên mục`.

### 11. Testing Plan
- Test đủ **6 trạng thái** (`not_probed`, `manifest_missing`, `candidate_found`, `confirmed_unavailable_in_source`, `available_low_quality`, `available_usable`) trên `manifest_sample.jsonl` tổng hợp và `tmp_path`.
- Xác nhận không rò rỉ chuỗi chữ `visible_cells` vào JSON/CSV công khai.
- Test tính `intra_cluster_consistency` khi có cụm bị thiếu nhãn 1 phần (bảo đảm tử số và mẫu số dùng chung đúng tập cụm đủ nhãn) và khi mẫu số `0` trả `None`.
- Test chạy `scripts/run_eda.py --modules category_audit --output-dir <tmp>` trên dữ liệu synthetic.

### 12. Validation Commands
```powershell
# Lệnh test tự động bắt buộc (synthetic offline):
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_category_audit.py -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis

# Lệnh chạy Gate 1 cục bộ trên dữ liệu thật (CHỈ chạy khi được yêu cầu):
.\.venv\Scripts\python.exe scripts/run_eda.py --modules category_audit --output-dir artifacts/reports/eda_gate1_category
```

### 13. Expected Artifacts
- `category_audit.py`, khung chạy `pipeline.py`/`report.py`/`run_eda.py` cho `--modules`.
- *(Chỉ khi chạy Gate 1 cục bộ)* Bộ CSV & manifest tại `artifacts/reports/eda_gate1_category/`.

### 14. Acceptance Criteria
- Test tự động pass 100% ở trạng thái synthetic offline (`technical_status` đạt chuẩn).
- **Trạng thái Gate 1:** giữ **`pending`** nếu chỉ mới chạy synthetic test; chỉ đánh dấu đã chốt khi người dùng chạy lệnh Gate 1 trên `manifest.jsonl` thật và ghi kết luận vào `research/experiment_log.md`.

### 15. Human Review (**Decision Gate 1**)
- **Người duyệt:** Chủ dự án / Tech Lead; **nơi ghi kết luận:** `research/experiment_log.md` (`EXP-YYYY-NNN`).
- **Đọc trực tiếp:** `artifacts/reports/eda_gate1_category/tables/category_probe_structure.csv` (hoặc `category_distribution.csv`).
- **Quyết định bắt buộc trước khi khóa snapshot cho Gate 2:**
  - *Phương án A:* Có cột chuyên mục → cấu hình `existing_category` trong `configs/preprocessing.local.yaml` và chạy lại Phase 02 **`fresh` (`Step 2→7`, không dùng `--from-interim`)** vì `compute_extraction_config_fingerprint()` thay đổi.
  - *Phương án B:* Không có/quá nhiễu → giữ `existing_category_enabled=false`, đánh dấu audit nhãn cũ là `N/A` và thu hẹp `RQ1`.

### 16. Risks & Mitigation
- *Rủi ro:* Hiểu nhầm `--from-interim` lấy lại được `existing_category` hoặc dùng test synthetic để tự phê duyệt Gate 1. *Giảm thiểu:* Bắt buộc chạy `fresh` nếu chọn Phương án A và mặc định giữ Gate 1 `pending` nếu thiếu rà soát thật.

### 17. Dependencies for Next Step
- Sau khi Decision Gate 1 được chốt (có rerun Phase 02 hay giữ nguyên `records_v1.jsonl`), mới chốt dữ liệu cho Step 03–08.

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 02 existing category probe and audit`

---

## Step 03 — Deduplication Audit & Inter-Cluster Scan (**Decision Gate 2**)

### 1. Objective
Triển khai `dedup_audit.py` và nối vào `pipeline.py`/`scripts/run_eda.py` để kiểm toán **100% toàn bộ `77` multi-record clusters (`119` cặp nội cụm theo baseline)**, tính dải rà soát `[0.75, tau_verify)`, phát hiện chaining và quét ứng viên nghi bỏ sót liên cụm cho **Gate 2** ngay cuối Step 03.

### 2. Why
Phase 05 dựa hoàn toàn vào `duplicate_cluster_id` để chống rò rỉ dữ liệu giữa `Gold Train/Val/Test` và `Unlabeled Pool`. Phải kiểm toán sau khi Gate 1 đã khóa snapshot dữ liệu.

### 3. Prerequisites
- Step 01 hoàn tất; **Decision Gate 1** phải được chốt trước khi khóa snapshot dữ liệu cho Step 03 chạy chính thức trên dữ liệu thật.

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

# Lệnh chạy Gate 2 cục bộ trên dữ liệu thật (CHỈ chạy khi được yêu cầu và Gate 1 đã xong):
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
- Step 01 hoàn tất.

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

## Step 05 — Transcript Length & Extensible Multi-Tokenizer Analysis (**Decision Gate 3**)

### 1. Objective
Triển khai `transcript_stats.py` (ký tự, whitespace units, từ tiếng Việt) và `token_analysis.py` (đếm token mở rộng theo nhiều mô hình: chế độ estimator + exact offline tokenizer cho PhoBERT, XLM-R, BamiBERT, Teacher LLM).

### 2. Why
Các Encoder có thông số khác biệt rõ rệt: **PhoBERT** (`vinai/phobert-base-v2`, `256` token, bắt buộc tách từ ngoài `pyvi`), **BamiBERT** (`Qualcomm-AI-Research/BamiBERT`, theo model card hỗ trợ tối đa **`2048` token**, đầu vào văn bản thô không cần tách từ ngoài), và **XLM-R** (`xlm-roberta-base`, `512` token, đối chứng). Cần đo chính xác tỷ lệ tràn và số chunk để chốt chiến lược cho **Gate 3** ở Phase 07 mà không nhầm giới hạn mô hình.

### 3. Prerequisites
- Step 01 hoàn tất.

### 4. Scope
- Triển khai `vov_data_analysis/transcript_stats.py` và `vov_data_analysis/token_analysis.py`.
- Tạo mock local tokenizer tối giản trong `tests/fixtures/synthetic/mock_tokenizer/` để test offline 100%.
- Đăng ký `transcript_stats`, `token_analysis` vào `pipeline.py`, `report.py` và `scripts/run_eda.py`.
- Viết `tests/analysis/test_transcript_stats.py` và `tests/analysis/test_token_analysis.py`.

### 5. Out of Scope
- Không tự tải weights hay tokenizer từ HuggingFace Hub qua mạng; không huấn luyện Encoder; không quy đổi trực tiếp số token encoder thành chi phí Teacher trước khi chọn Teacher.

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `vov_data_analysis/transcript_stats.py`
- `vov_data_analysis/token_analysis.py`
- `tests/fixtures/synthetic/mock_tokenizer/tokenizer.json`
- `tests/fixtures/synthetic/mock_tokenizer/tokenizer_config.json`
- `tests/fixtures/synthetic/mock_tokenizer/special_tokens_map.json`
- `tests/analysis/test_transcript_stats.py`
- `tests/analysis/test_token_analysis.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (khi chạy Gate 3 cục bộ):** `artifacts/reports/eda_gate3_tokens/tables/transcript_lengths.csv`, `artifacts/reports/eda_gate3_tokens/tables/token_lengths.csv`, `artifacts/reports/eda_gate3_tokens/tables/token_overflow.csv`, `artifacts/reports/eda_gate3_tokens/eda_summary.json`, `artifacts/reports/eda_gate3_tokens/run_metadata.json`, `artifacts/reports/eda_gate3_tokens/eda_manifest.json`
- **Read-Only (Cấm sửa):** `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `vov_data_analysis/pipeline.py`
- `vov_data_analysis/report.py`
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`

### 7b. Conditional Files to Modify (Chỉ cập nhật khi thỏa đủ điều kiện Gate)
- `research/experiment_log.md` — **CHỈ** được phép cập nhật khi thỏa đồng thời 3 điều kiện: (1) đã có kết quả chạy cục bộ thực tế, (2) người dùng đã xác nhận kết luận Decision Gate 3, và (3) có yêu cầu ghi nhận kết quả. Tuyệt đối không cập nhật chỉ vì synthetic tests pass.

### 8. Implementation Details
- `transcript_stats.py`: Tính phân bố (`mean`, `std`, `min`, `p10`, `p25`, `p50`, `p75`, `p90`, `p95`, `p99`, `max`, `IQR`) cho `char_count_*`, `word_count_*` (whitespace) và word-segmented count (khi bật `pyvi`) riêng cho `original` và `edited`, trên cả cấp bản ghi lẫn cấp đại diện cụm.
- `token_analysis.py`:
  - `BaseTokenCounter` + `LightweightTokenEstimator` (chỉ phục vụ chạy thử, `is_exact=False`) + `HuggingFaceExactTokenCounter(local_path, local_files_only=True, truncation=False, word_segmentation=...)`.
  - Hỗ trợ PhoBERT (`vinai/phobert-base-v2`, `max=256`, `word_segmentation="pyvi"`), BamiBERT (`Qualcomm-AI-Research/BamiBERT`, `max=2048`, `word_segmentation="none"`, tách bạch với `deployment_eval_cap` tùy chọn nếu thử `512` trên CPU `[EXPERIMENTAL]`), XLM-R (`xlm-roberta-base`, `max=512`, `word_segmentation="none"`).
  - Áp dụng công thức chuẩn với $C$ (token nội dung), $S$ (special tokens), $M$ (`max_total_length`), $B = M - S$, $O$ (`overlap_tokens`, $0 \le O < B$): tràn nếu $C + S > M$; văn bản hợp lệ ($C > 0$) có `chunks = 1` nếu $C \le B$, ngược lại `1 + ceil((C - B) / (B - O))` (**không** cộng/trừ `S` hai lần).
  - Nếu thiếu exact tokenizer cục bộ của mô hình ưu tiên (PhoBERT hoặc BamiBERT), ghi trạng thái `status="skipped"` kèm lý do, đặt `gate3_ready_for_decision=False` (Gate 3 **`pending`**).
  - Khi chưa chọn Teacher LLM cho Phase 06, chỉ xuất ước lượng giả định tham khảo kèm tên tokenizer nguồn, tuyệt đối **không** quy đổi thẳng token encoder thành chi phí API/Teacher.

### 9. Input / Output
- **Input:** `LoadedCorpus`, `AnalysisConfig`.
- **Output:** `TranscriptStatsOutput`, `TokenAnalysisOutput` (kèm `resource_fingerprints` của từng tokenizer cục bộ).

### 10. Edge Cases
- Thư mục `local_path` chưa có trên máy khi `missing_tokenizer_policy="warn_and_skip_exact"` → đánh dấu `skipped` và `gate3_ready_for_decision=False`.
- Biên công thức `M=256, S=2, O=64`: `C=254` phải cho `1` chunk, `C=255` phải cho `2` chunk; `C=0` cho `0` chunk; `O >= M - S` bị từ chối.

### 11. Testing Plan
- `test_transcript_stats.py`: kiểm định chính xác percentiles, IQR, tập chỉ có 1 bản ghi, bản ghi thiếu `edited`.
- `test_token_analysis.py`: test `LightweightTokenEstimator`, test `HuggingFaceExactTokenCounter` với `mock_tokenizer/` (`local_files_only=True`, không truncation), test `estimate_chunk_count` tại đúng các ca biên `M=256, S=2, O=64, C=254 -> 1` và `C=255 -> 2`, test BamiBERT config `checkpoint_max_length=2048` (`word_segmentation="none"`) vs optional `deployment_eval_cap=512`, test PhoBERT `pyvi`, và test thiếu local tokenizer ưu tiên dẫn đến `status="skipped"` + `gate3_ready_for_decision=False`.

### 12. Validation Commands
```powershell
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_transcript_stats.py tests/analysis/test_token_analysis.py -v --basetemp=.pytest_cache/tmp
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis

# Lệnh chạy Gate 3 cục bộ trên dữ liệu thật (CHỈ chạy khi được yêu cầu sau khi cấu hình local tokenizer;
# bắt buộc truyền rõ --config và --local-config để nạp exact tokenizer cục bộ, tránh chỉ chạy estimator):
.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --modules transcript_stats token_analysis --output-dir artifacts/reports/eda_gate3_tokens
```

### 13. Expected Artifacts
- Hai module thống kê độ dài + `mock_tokenizer/` fixture offline.

### 14. Acceptance Criteria
- Test tự động pass 100% offline. Phân biệt rõ `is_exact`, `checkpoint_max_length` (PhoBERT `256` / BamiBERT `2048` / XLM-R `512`) và `deployment_eval_cap`.
- **Trạng thái Gate 3:** giữ **`pending`** nếu chỉ mới chạy synthetic test hoặc thiếu exact tokenizer của PhoBERT/BamiBERT.

### 15. Human Review (**Decision Gate 3**)
- **Người duyệt:** Chủ dự án / ML Engineer; **nơi ghi kết luận:** `research/experiment_log.md`.
- **Đọc trực tiếp:** `tables/transcript_lengths.csv`, `tables/token_lengths.csv`, `tables/token_overflow.csv`.
- **Quyết định:** Sau khi chạy với exact tokenizer cục bộ cho PhoBERT (`256`) và BamiBERT (`2048`) (và XLM-R `512` đối chứng nếu có), chốt chiến lược `chunking` (`M, O`) cho PhoBERT vs phương án BamiBERT (`2048` hoặc thử `512` CPU). Không quy đổi thẳng token encoder thành chi phí Teacher trước khi chọn Teacher ở Phase 06.

### 16. Risks & Mitigation
- *Rủi ro:* Đưa kết luận từ `LightweightTokenEstimator` hoặc nhầm BamiBERT max `512` thay vì `2048` của model card. *Giảm thiểu:* Bắt buộc gắn cờ `is_exact`, tách `checkpoint_max_length=2048` khỏi `deployment_eval_cap`, và tự động giữ `gate3_ready_for_decision=False` nếu thiếu exact tokenizer ưu tiên.

### 17. Dependencies for Next Step
- Kết quả cung cấp trực tiếp cho Step 09 (`visualization.py`, `report.py`).

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 05 transcript length and extensible token analysis`

---

## Step 06 — Audio Duration & Audio-Text Correlation

### 1. Objective
Triển khai `audio_stats.py` đọc metadata & thời lượng toàn bộ tệp audio hợp lệ bằng `mutagen` (ưu tiên) và `ffprobe` (fallback tùy chọn), tính tốc độ nói và tương quan với độ dài transcript.

### 2. Why
Kiểm tra độ khớp giữa độ dài âm thanh thực tế và transcript ASR (phát hiện các ca ASR nhận dạng sót nửa bài hoặc audio rỗng/hỏng header), đồng thời định lượng dữ liệu phục vụ hướng mở rộng đa phương thức.

### 3. Prerequisites
- Step 01 hoàn tất (`mutagen` được cài trong `.venv/`).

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
- Step 01 hoàn tất.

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
- Step 01 & Step 03 (Decision Gate 2 xác nhận cụm sạch trên dữ liệu thật khi chạy chính thức) hoàn tất; tham khảo kết quả template đã rà soát sạch PII từ Step 07.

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
- Toàn bộ 8 module phân tích đã nối vào `pipeline.py`/`report.py` và sẵn sàng cho Step 09 hoàn thiện biểu đồ, báo cáo Markdown đầy đủ & kiểm thử E2E.

### 18. Suggested Git Commit Message
`feat(analysis): implement phase 03 step 08 unsupervised topic discovery`

---

## Step 09 — Visualization, Full Reporting/Reuse Guards & End-to-End Pipeline/CLI

### 1. Objective
Triển khai `visualization.py`, hoàn thiện đầy đủ `report.py` (báo cáo Markdown tiếng Việt, cơ chế kiểm định tái sử dụng `--report-only` nghiêm ngặt), `pipeline.py` và CLI `scripts/run_eda.py` để tạo trọn bộ `eda_summary.json`, `eda_report.md`, `tables/`, `figures/`, `manual_review/`, `run_metadata.json` và `eda_manifest.json`.

### 2. Why
Hợp nhất toàn bộ 8 module phân tích thành quy trình E2E chuẩn hóa, trực quan hóa đầy đủ biểu đồ và khóa chặt an toàn tái sử dụng / chống gián đoạn trước khi chạy trên dữ liệu thật ở Step 10.

### 3. Prerequisites
- Steps 01–08 hoàn tất và pass toàn bộ unit tests.

### 4. Scope
- Triển khai `vov_data_analysis/visualization.py`.
- Hoàn thiện `vov_data_analysis/report.py` (báo cáo tiếng Việt, tách `technical_status` vs `review_status`, kiểm định tái sử dụng 4 lớp), `vov_data_analysis/pipeline.py` (full DAG, `--dry-run`, `--report-only`) và `scripts/run_eda.py`.
- Viết `tests/analysis/test_visualization_and_report.py` và `tests/analysis/test_pipeline_and_cli.py`.

### 5. Out of Scope
- Chưa viết 4 Jupyter notebooks và chưa chạy EDA chính thức trên kho VOV thật (thuộc Step 10).

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `vov_data_analysis/visualization.py`
- `tests/analysis/test_visualization_and_report.py`
- `tests/analysis/test_pipeline_and_cli.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (E2E trên synthetic tmp_path trong test):** không ghi đè `artifacts/reports/eda_v1/` thật.
- **Read-Only (Cấm sửa):** `data/processed/records_v1.jsonl`, `data/processed/preprocessing_summary.json`

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `vov_data_analysis/report.py`
- `vov_data_analysis/pipeline.py`
- `scripts/run_eda.py`
- `vov_data_analysis/README.md`

### 8. Implementation Details
- `visualization.py`: Sinh 8 biểu đồ PNG 300 DPI với `matplotlib.use("Agg")`, font `DejaVu Sans`, đóng figure trong `finally`, ghi nguyên tử `.tmp` → `os.replace`.
- `report.py`:
  - Tạo `EdaSummaryReport` (tách `technical_status` vs `review_status="pending_human_review"`), `RunMetadata`, `eda_report.md` tiếng Việt (`[PRELIMINARY / EXPERIMENTAL]` cho các ngưỡng heuristic), ghi vào thư mục làm việc/staging riêng và **chỉ xuất `eda_manifest.json` với `technical_status="complete"` sau khi xác minh toàn bộ file đầu ra khớp SHA-256**.
  - Kiểm định tái sử dụng (`verify_eda_outputs` / `--report-only`): kiểm tra đủ (1) `eda_manifest.json` & checksum mọi artifact đầu ra, (2) `InputFingerprints`, (3) `config_snapshot_sha256`, và (4) `resource_fingerprints` từng module (tokenizer cục bộ, file stopwords/templates, manifest). **Từ chối gộp/tái dùng** nếu có bất kỳ thay đổi nào dù `records_v1.jsonl` giữ nguyên.
- `pipeline.py`: Chạy theo DAG với `corpus.dataframe_copy()`, đo thời gian từng module, hỗ trợ `--modules`, `--dry-run`, `--report-only --from-artifacts`.

### 9. Input / Output
- **Input:** `AnalysisConfig`, cờ CLI.
- **Output:** Bộ artifacts chuẩn trong `artifacts/reports/<run_tag>/` + `EdaPipelineRunResult`.

### 10. Edge Cases
- Chạy một phần (`--modules`) gắn `technical_status="partial"`; chạy bị lỗi/gián đoạn giữa chừng gắn `technical_status="interrupted"`/`"failed"`, không được phép gán `complete`.
- Đổi cấu hình phân tích, đổi tokenizer hoặc đổi file stopwords/templates trong khi `records_v1.jsonl` giữ nguyên → `--report-only` phải từ chối (`config_mismatch` / `resource_fingerprint_mismatch`).
- Chạy đè lần 2 lên thư mục đã hoàn chỉnh không truyền `--force-overwrite` → dừng an toàn.

### 11. Testing Plan
- `test_visualization_and_report.py`: kiểm tra tạo đủ PNG không rỗng, `EdaSummaryReport` pass `eda_report.schema.json`, `verify_eda_outputs()` phát hiện sửa 1 byte trên CSV/JSON, chặn ghi đè khi chưa `--force-overwrite`, test **gián đoạn ghi (`interrupted`)**, trạng thái **`partial`**, và **từ chối `--report-only` khi đổi tham số config, đổi tokenizer spec hoặc đổi nội dung file stopwords dù `records_v1.jsonl` không đổi**.
- `test_pipeline_and_cli.py`: E2E trên `tmp_repo` tổng hợp đủ các chế độ (`--help`, `--validate-config`, `--verify-inputs`, `--dry-run`, full run, `--modules` partial, `--report-only`, lỗi checksum lệch).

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
Xây dựng 4 Jupyter Notebooks chuẩn sạch (`notebooks/01..04`), kiểm thử vệ sinh notebook tự động, thực thi EDA chính thức trên dữ liệu VOV cục bộ (`2.611` bản ghi — **chỉ khi được yêu cầu**), đối chiếu & chốt toàn bộ 4 Decision Gates với sự rà soát của người dùng (Notebook 04 diễn giải bổ sung cho Gate 4 trên **đúng cùng phiên bản dữ liệu & cấu hình**), và đồng bộ tài liệu dự án (`research/experiment_log.md`, `research/roadmap.md`, `README.md`, kiểm tra đồng bộ `AGENTS.md` và `research/methodology.md`).

### 2. Why
Biến kết quả tính toán thành báo cáo nghiên cứu có diễn giải của con người và bằng chứng thực nghiệm sẵn sàng chuyển sang **Phase 04 (`vov_taxonomy`)** và **Phase 05 (`vov_dataset`)**, đồng thời bảo đảm không có sự lệch pha giữa code thực tế và tài liệu dự án.

### 3. Prerequisites
- Step 09 hoàn tất; toàn bộ unit/integration/E2E tests đều pass.

### 4. Scope
- Tạo 4 notebooks trong `notebooks/` gọi thẳng module `vov_data_analysis.*`.
- Tạo `tests/analysis/test_notebook_hygiene.py`.
- Chạy `scripts/run_eda.py` trên dữ liệu cục bộ (`artifacts/reports/eda_v1/` — chỉ khi được yêu cầu).
- Thực hiện Human Review cho 4 Decision Gates và kiểm chứng Notebook 04 đọc đúng phiên bản dữ liệu/cấu hình đã chạy ở Step 08/10.
- Xóa toàn bộ cell outputs của 4 notebooks trước khi chốt.
- Cập nhật `notebooks/README.md`, `vov_data_analysis/README.md`, `README.md`, `research/roadmap.md`, `research/experiment_log.md` (chọn mã `EXP-YYYY-NNN` theo đúng quy ước và **thời điểm chạy thật**, không ghi transcript thật hay tên riêng PII).
- Kiểm tra rà soát trạng thái cũ/lệch pha ở `research/methodology.md` và `AGENTS.md` (nếu cần cập nhật `AGENTS.md`, báo và xin duyệt phần mở rộng trước khi sửa).

### 5. Out of Scope
- Không chốt `vov_taxonomy/taxonomy.yaml` (thuộc Phase 04); không gán nhãn Gold/Silver (thuộc Phase 05); không ghi nội dung chứa PII/tên riêng vào tài liệu Git.

### 6. Files to Create (Tracked — Đường dẫn từ root)
- `notebooks/01_corpus_overview.ipynb`
- `notebooks/02_transcript_length_and_asr_quality.ipynb`
- `notebooks/03_dedup_and_category_audit.ipynb`
- `notebooks/04_topic_discovery.ipynb`
- `tests/analysis/test_notebook_hygiene.py`

### 6b. Local Output Only & Read-Only
- **Local Output Only (chạy chính thức cục bộ):** `artifacts/reports/eda_v1/eda_summary.json`, `artifacts/reports/eda_v1/eda_report.md`, `artifacts/reports/eda_v1/run_metadata.json`, `artifacts/reports/eda_v1/eda_manifest.json`, `artifacts/reports/eda_v1/tables/*.csv` *(local only)*, `artifacts/reports/eda_v1/figures/*.png` *(local only)*, `artifacts/reports/eda_v1/manual_review/*` *(local only)*
- **Read-Only (Cấm sửa):** `vov_data_collector/data/**`, `data/processed/records_v1.jsonl` (trừ trường hợp Gate 1/2 có quyết định rerun Phase 02 riêng)

### 7. Files to Modify (Tracked — Đường dẫn từ root)
- `notebooks/README.md`
- `vov_data_analysis/README.md`
- `README.md`
- `research/roadmap.md`
- `research/experiment_log.md`
- `research/methodology.md` *(nếu kiểm tra thấy nội dung trạng thái/kế hoạch Phase 03 đã cũ)*
- `AGENTS.md` *(chỉ kiểm tra đồng bộ mục Current Development Progress và xin duyệt trước khi sửa nếu có chỉnh sửa)*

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
- Nghiệm thu toàn bộ kết quả thực tế tại `artifacts/reports/eda_v1/eda_report.md` + `manual_review/` (bảo vệ PII/tên riêng) và chốt bằng văn bản toàn bộ 4 Decision Gates trước khi chuyển sang Phase 04.

### 16. Risks & Mitigation
- *Rủi ro:* Quên xóa cell output chứa transcript thật trong `.ipynb` trước khi commit. *Giảm thiểu:* Bắt buộc `test_notebook_hygiene.py` fail ngay nếu còn `outputs`, kiểm tra sạch PII trước khi cập nhật `experiment_log.md`, và giữ trạng thái Gate `pending` nếu thiếu rà soát dữ liệu thật.

### 17. Dependencies for Next Step
- Bàn giao toàn bộ bằng chứng thực nghiệm Phase 03 để bắt đầu **Phase 04 (`vov_taxonomy`)** và **Phase 05 (`vov_dataset`)**.

### 18. Suggested Git Commit Message
`feat(analysis): complete phase 03 notebooks, official local EDA validation and docs sync`

---

## 3. Bảng Theo dõi Tiến độ Triển khai (Markdown Checklist)

- [ ] **Step 01:** Foundation, Configuration, Schemas, Verified Data Loader & CLI Base
- [ ] **Step 02:** Existing Category Feasibility Probe & Incremental Gate 1 Execution (**Decision Gate 1**)
- [ ] **Step 03:** Deduplication Audit & Inter-Cluster Scan (**Decision Gate 2**)
- [ ] **Step 04:** Corpus Statistics, Missingness & Eligibility Analysis
- [ ] **Step 05:** Transcript Length & Extensible Multi-Tokenizer Analysis (**Decision Gate 3**)
- [ ] **Step 06:** Audio Duration & Audio-Text Correlation
- [ ] **Step 07:** Transcript Quality, 5-Bin ASR Proxy & Screening Review
- [ ] **Step 08:** Unsupervised Topic Discovery (**Decision Gate 4**)
- [ ] **Step 09:** Visualization, Full Reporting/Reuse Guards & End-to-End Pipeline/CLI
- [ ] **Step 10:** Interactive Notebooks, Official Local EDA Run & Documentation Sync

---

## 4. Checklist Nghiệm thu Cuối Phase 03 (Final Acceptance Checklist)

- [ ] Toàn bộ test tự động (`pytest tests/analysis/` và `pytest tests/preprocessing/`) đạt 100% trên dữ liệu tổng hợp, offline, không dùng dữ liệu VOV thật (`technical_status` của code & tests).
- [ ] `ruff check` và `ruff format --check` sạch 0 lỗi; `python -W error::RuntimeWarning -m vov_data_analysis.schemas` thoát mã 0.
- [ ] Đã chạy `scripts/run_eda.py` thành công trên `2.611` bản ghi cục bộ khi được yêu cầu (`technical_status == "complete"`), `verify_eda_outputs()` xác minh toàn vẹn checksum mọi artifact, config snapshot và resource fingerprints trong `artifacts/reports/eda_v1/`.
- [ ] Đã chốt rõ bằng văn bản (`review_status == "approved"`) cả **4 Decision Gates** trên dữ liệu thật: (1) Gate 1 `existing_category` (khóa trước Gate 2); (2) Gate 2 ngưỡng dedup (sau rà soát 100% hợp `size=8`, `size=4`, `5` cụm `size=3`, `10` cụm `near` & liên cụm `[0.75, tau_verify)` / `>= tau_verify`); (3) Gate 3 chiến lược chunking dựa trên exact tokenizer cho PhoBERT `256` / BamiBERT `2048` (+ XLM-R `512` đối chứng); (4) Gate 4 danh sách chủ đề ứng viên (đọc CSV ở Step 08 và đối chiếu đúng phiên bản qua Notebook 04 ở Step 10).
- [ ] Toàn bộ 4 file `.ipynb` đã được xóa sạch cell outputs/metadata nhạy cảm (pass `test_notebook_hygiene.py`).
- [ ] `vov_data_collector/data/` và `data/processed/records_v1.jsonl` (trừ trường hợp Gate 1/2 có quyết định rerun Phase 02 riêng) không bị chỉnh sửa ngoài ý muốn.
- [ ] `vov_data_analysis/README.md`, `notebooks/README.md`, `README.md`, `research/roadmap.md`, `research/experiment_log.md` (mã `EXP-YYYY-NNN` theo ngày chạy thật), và đồng bộ kiểm tra `research/methodology.md`, `AGENTS.md` đã được cập nhật số liệu tổng hợp đã kiểm chứng sạch PII.
