# Thiết kế Kiến trúc Kỹ thuật Giai đoạn 03 (`vov_data_analysis` & `notebooks`) — VOV-TopicLens

- **Phiên bản tài liệu:** `1.2.0` *(Cập nhật cho Step 05 v2: 4 phương pháp TF-IDF + Linear SVM, PhoBERT-base-v2, BamiBERT, Qwen3-8B; loại XLM-R khỏi kiến trúc hiện tại)*
- **Trạng thái:** Revised Design Baseline (Steps 01–04 đã nghiệm thu kỹ thuật trên synthetic offline; Steps 05–10 chưa triển khai; Gate 1 đã đóng do thay đổi phạm vi: `N/A — chủ dự án loại nhãn cũ khỏi phạm vi, chưa khảo sát nguồn`; Gates 2, 3, 4 ở trạng thái `pending`)
- **Đối tượng áp dụng:** Nhánh `feat/phase-03-data-analysis`

---

## 1. Kết quả Repository Inspection & Đánh giá Hiện trạng

### 1.1. Xác minh hiện trạng kho lưu trữ & môi trường thực tế

Qua kiểm tra trực tiếp trên nhánh `feat/phase-03-data-analysis`:

- **Tài liệu & cấu trúc dự án:** `AGENTS.md`, `README.md`, `research/roadmap.md`, `research/research_questions.md`, `research/literature_review.md`, `research/experiment_log.md` (`EXP-2026-001`..`EXP-2026-003`), `.gitignore`, `.gitattributes`, `.env.example`, `requirements-dev.txt`, `configs/project.example.yaml`, `configs/preprocessing.example.yaml`, `schemas/preprocessed_record.schema.json` đều nhất quán. Không có `pyproject.toml`.
- **Môi trường `.venv/` gốc (Python `3.13.2`):** Đã cài các gói nền tảng Phase 02 và các gói EDA lõi tại Step 01 (`pydantic`, `PyYAML`, `RapidFuzz`, `datasketch`, `pandas`, `numpy`, `scipy`, `matplotlib`, `seaborn`, `scikit-learn`, `mutagen`, `jupyterlab`, `nbformat`, `pytest`, `ruff`, `jsonschema`, `pre-commit`). Đã loại bỏ `jiwer` khỏi `vov_data_analysis/requirements.txt`. Các gói **optional exact tokenizer** (`transformers`, `tokenizers`, `pyvi`, `sentencepiece`) chưa cài tại Step 01 (dùng cho Step 05); `ffprobe` chưa có trên `PATH`. Lưu ý phân tách rõ **dependencies cơ bản**, **dependencies kiểm thử** và **optional exact tokenizer** để bộ test offline không phụ thuộc tài nguyên tải sẵn.
- **Hiện trạng code Step 01 (+ Revision 01) đã nghiệm thu trên nhánh:** Đã hoàn thiện `vov_data_analysis/__init__.py` (chưa export `run_eda_pipeline`), `config.py`, `schemas.py`, `loader.py`, `configs/analysis.example.yaml`, `schemas/eda_report.schema.json`, CLI nền `scripts/run_eda.py` (`--validate-config`, `--verify-inputs`, `--dry-run`) và bộ test tổng hợp offline tại `tests/analysis/` (`test_config.py`, `test_schemas.py`, `test_loader.py`). Lưu ý về mặt lịch sử tương thích: code Step 01 hiện vẫn còn `category_audit` trong `CANONICAL_ANALYSIS_MODULES` (8 tên), `CategoryAuditStatus`, `CategoryAuditResult`, `EnabledModulesConfig.category_audit: bool = True`, `CategoryAuditConfig` và cấu hình `category_audit` trong `configs/analysis.example.yaml`; thiết kế từ Step 02 trở đi xử lý tương thích mà **không sửa code/schema Step 01** (xem mục 4.10 và 6.3).
- **Kiểm định trực tiếp đầu ra Phase 02:** Chạy `verify_published_outputs(Path("data/processed/preprocessing_summary.json"))` thành công trên bộ 3 artifact (`records_interim.jsonl`: `85.594.992` bytes, `records_interim.meta.json`: `794` bytes, `records_v1.jsonl`: `43.820.300` bytes). Toàn bộ `2.611 / 2.611` dòng trong `data/processed/records_v1.jsonl` vượt qua kiểm định `ProcessedRecord.model_validate_json` (`schema_version = "1.0.0"`, `34` trường, `28` `QualityFlag`).

| Chỉ số / Tham số nghiệm thu | Giá trị xác minh thực tế (`preprocessing_summary.json` & `records_v1.jsonl`) | Khớp `EXP-2026-003` |
| --- | --- | --- |
| `total_records` | `2.611` | Khớp |
| `original` DOCX (`ok` / `error`) | `2.605` / `6` (`2.605` hợp lệ & trích xuất thành công) | Khớp |
| `edited` DOCX (`ok` / `unavailable` / `error` / `missing`) | `2.569` / `13` / `26` / `3` (`2.569` hợp lệ & trích xuất thành công) | Khớp |
| `audio` (`ok` / `error` / `missing`) | `2.151` / `21` / `439` (`2.151` đạt kiểm định SHA-256) | Khớp |
| `has_paired_transcripts == true` | `2.563` bản ghi | Khớp (`2.611 - 6 - 42 = 2.563`) |
| `flagged_records` / `empty_or_unusable_records` | `513` (`19,65%`) / `0` | Khớp |
| `deduplication` | `2.521` cụm (`2.444` singleton, `67` exact, `10` near, `167` records trong multi-clusters) | Khớp |
| `cluster_size_histogram` | `{"1": 2444, "2": 70, "3": 5, "4": 1, "8": 1}` | Khớp |
| `safe_config` từ Phase 02 | `seed=42`, `existing_category_enabled=false`, `shingle_size=5`, `num_perm=128`, `near_dup_lsh_threshold=0.75`, `near_dup_verify_ratio=0.85`, `from_interim=true` | Khớp |

> **Nguyên tắc thiết kế:** Các con số trên chỉ là **baseline nghiệm thu của snapshot dữ liệu hiện tại**, tuyệt đối không hard-code thành hằng số giả định trong mã nguồn Phase 03.

### 1.2. Những thành phần Phase 02 được tái sử dụng trực tiếp

| Thành phần Phase 02 | Đường dẫn | Vai trò tái sử dụng trong Phase 03 |
| --- | --- | --- |
| `verify_published_outputs`, `resolve_output_targets` | `vov_data_preprocessing/exporter.py` | Kiểm tra toàn vẹn bytes, SHA-256, số dòng JSONL và nhất quán `SummaryReport` trước khi đọc `records_v1.jsonl` |
| `ProcessedRecord`, `SummaryReport`, `QualityFlag`, `FileStateSummary` | `vov_data_preprocessing/schemas.py` | Tái sử dụng trực tiếp làm hợp đồng đọc đầu vào thay vì viết lại schema trùng lặp |
| `normalize_for_exact_match`, `normalize_for_near_match` | `vov_data_preprocessing/normalizer.py` | Tái sử dụng khi kiểm toán lại tập ứng viên near-duplicate & ứng viên nghi bỏ sót ngoài LSH |
| `make_shingles`, `build_minhash`, `verify_near_pair` | `vov_data_preprocessing/deduplicator.py` | Tái sử dụng để đo lại cả Exact/MinHash Jaccard trên shingles lẫn RapidFuzz Normalized Indel ratio trên chuỗi chuẩn hóa |
| `tokenize_words`, `compute_pair_metrics` | `vov_data_preprocessing/quality.py` | Tái sử dụng logic đếm từ / đối chiếu cặp nếu cần tính lại trên tập con lọc |

### 1.3. Các phát hiện, rủi ro & điểm chưa nhất quán phát hiện được

1. **Bẫy truyền `config` vào `verify_published_outputs()`:** `data/processed/preprocessing_summary.json` hiện mang `"from_interim": true` (do lượt chạy đối chiếu cuối là `--from-interim`), trong khi `configs/preprocessing.example.yaml` có `from_interim: false`. Nếu Phase 03 truyền `config=load_config("configs/preprocessing.example.yaml")` vào `verify_published_outputs()`, hàm sẽ báo lỗi `summary_config_mismatch`. **Xử lý:** `loader.py` gọi `verify_published_outputs(summary_path, interim_dir=..., verify_jsonl_line_counts=True, allow_partial=False)` (không ép so khớp `preprocessing.example.yaml`), đồng thời tự kiểm tra `not report.is_trial_run` khi không bật `--allow-trial-input`.
2. **Loại bỏ hoàn toàn khảo sát & sử dụng nhãn chuyên mục cũ (`existing_category`):** Theo quyết định của chủ dự án (do số nhãn sẵn có hạn chế và độ chính xác chưa đủ tin cậy, định hướng dự án là tự nghiên cứu và xây dựng hệ thống taxonomy mới dựa trên nội dung dữ liệu và yêu cầu nghiệp vụ), dự án loại hoàn toàn việc khảo sát (`visible_cells`), trích xuất, kiểm toán và sử dụng `existing_category`. Ghi rõ **chưa đo coverage, noise rate hay độ chính xác** của nhãn cũ; giữ `existing_category_enabled=false` ở Phase 02 và không yêu cầu chạy lại Phase 02 vì nhãn (giữ nguyên khả năng xem xét lại deduplication theo Gate 2). Phân biệt rõ `existing_category_enabled=false` của Phase 02 với các khóa lịch sử `category_audit` còn nằm trong `configs/analysis.example.yaml`, `config.py` và `schemas.py` của Step 01: từ Step 02 trở đi, pipeline chỉ đăng ký **7 module phân tích hoạt động**, tự động loại `category_audit` khỏi lựa chọn mặc định, từ chối yêu cầu CLI tường minh trước I/O, và ghi bản ghi tương thích `status="skipped"`, `reason="excluded_by_project_scope"`, `category_audit=None`.
3. **Trôi tài liệu nhỏ ở `vov_data_preprocessing/README.md:298`:** Dòng này vẫn ghi chú `configs/preprocessing.example.yaml` ghi nhầm "Số từ mỗi shingle", trong khi thực tế `configs/preprocessing.example.yaml:44` đã sửa đúng thành `# Số ký tự Unicode mỗi shingle cho MinHash`. Không sửa file Phase 02 trong lượt thiết kế này, chỉ ghi nhận để không gây hiểu nhầm cho nhóm triển khai.
4. **Lệch danh sách notebook trong `notebooks/README.md`:** `notebooks/README.md` đang liệt kê 3 tên ví dụ cũ (`03_topic_discovery.ipynb`), trong khi Phase 03 chia rõ **4 notebook** theo thiết kế dự kiến (`01_corpus_overview.ipynb`, `02_transcript_length_and_asr_quality.ipynb`, `03_dedup_audit.ipynb`, `04_topic_discovery.ipynb` — đổi tên dự kiến của notebook 03 từ `03_dedup_and_category_audit.ipynb` sang `03_dedup_audit.ipynb`; chưa tạo hay đổi tên file thật). Cần cập nhật `notebooks/README.md` ở Step 10.
5. **Danh sách thư viện `vov_data_analysis/requirements.txt`:** Đã loại bỏ `jiwer` (Phase 02 đã dùng `rapidfuzz.distance.Levenshtein`), giữ `mutagen` làm bộ đọc audio chính và `ffprobe` dự phòng tùy chọn, bổ sung `nbformat` cho kiểm tra vệ sinh notebook, và giữ nhóm optional exact tokenizer (`transformers`, `tokenizers`, `pyvi`, `sentencepiece`) tách khỏi bộ test bắt buộc offline tại Step 01.
6. **Thư mục `vov_data_preprocessing/.venv/` rỗng từ trước:** Vẫn tồn tại song song với `.venv/` gốc; giữ nguyên theo guardrail, không sử dụng cho Phase 03.
7. **Đặc thù 4 phương pháp thực nghiệm (TF-IDF + Linear SVM, PhoBERT-base-v2 256, BamiBERT 2048, Qwen3-8B):** `vov_student/README.md` và `research/literature_review.md` xác nhận PhoBERT (`vinai/phobert-base-v2`) giới hạn **256 subword** và bắt buộc tách từ ngoài (`pyvi` trong dự án này, khác `RDRSegmenter` mà tác giả VinAI khuyến nghị). Trong khi đó, theo model card chính thức (`https://huggingface.co/Qualcomm-AI-Research/BamiBERT`), **BamiBERT** hỗ trợ ngữ cảnh tối đa **`2048` token** và nhận **văn bản thô không cần tách từ ngoài** (`word_segmentation = "none"`). Chủ dự án đã **loại XLM-R (`xlm_roberta_base`) khỏi kế hoạch thực nghiệm hiện tại** và chốt bổ sung **TF-IDF + Linear SVM** (đo số lượng unigram/bigram trước khi fit từ vựng) cùng **Qwen3-8B** (`Qwen/Qwen3-8B`, đối chứng LLM với `native_context = 32768`, `enable_thinking = false`, đo ngân sách prompt mô phỏng). `token_analysis.py` tách 3 nhánh cấu hình (`tfidf`, `qwen3_8b`, `models`) và tách biệt `checkpoint_max_length`, `comparison_thresholds` (`[256, 512, 1024, 2048, 4096]`), và `deployment_eval_cap` tùy chọn (ví dụ mức thử `512` hoặc `1024` trên BamiBERT cho CPU phải gắn nhãn `[EXPERIMENTAL]`).
8. **Tính hợp lệ của Synthetic Fixtures trên clone mới:** Đã kiểm tra trực tiếp `git check-ignore -v --no-index tests/fixtures/synthetic/analysis_processed_sample.jsonl` → khớp quy tắc allowlist `.gitignore:128:!tests/fixtures/synthetic/**`. Do đó fixture JSONL/mock tokenizer nhẹ đặt trong `tests/fixtures/synthetic/` sẽ được Git theo dõi ở clone mới, còn các tệp sinh động, WAV tổng hợp hoặc tệp kiểm thử đường dẫn vẫn ưu tiên tạo trực tiếp trong `tmp_path` từ `conftest.py`. Tuyệt đối không mở ignore cho dữ liệu thật.

---

## 2. Triết lý Kiến trúc & Kế thừa từ Phase 02

Kiến trúc Phase 03 kế thừa trực tiếp các nguyên tắc đã chứng minh hiệu quả ở Phase 02:

1. **Flat Package Architecture:** Tổ chức phẳng toàn bộ module nghiệp vụ trong `vov_data_analysis/`, mỗi file một trách nhiệm (Single Responsibility), không tạo tầng lồng ghép thừa, có DAG phụ thuộc một chiều rõ ràng (không circular import).
2. **PEP 562 Lazy Re-export (`__init__.py`):** Tránh `RuntimeWarning` khi chạy `python -m vov_data_analysis.<module>` đồng thời giữ public API gọn nhẹ.
3. **Layered Configuration (`CLI > local YAML > example YAML`):** Kế thừa mẫu `load_config` + Pydantic `ConfigDict(extra="forbid")` + kiểm tra đường dẫn an toàn bằng `Path.resolve(strict=False)` và `Path.relative_to()` (không dùng `startswith`).
4. **Fail-Fast với Integrity vs. Graceful Degradation với Dữ liệu Cục bộ:**
   - Nếu `verify_published_outputs()` thất bại, SHA-256 thay đổi giữa chừng, hoặc `records_v1.jsonl` vi phạm schema → **dừng ngay (fail-fast)**, không sinh báo cáo sai lệch.
   - Nếu một tệp audio lỗi header, thiếu `ffprobe`, hoặc thiếu một tokenizer cục bộ tùy chọn → **ghi nhận chẩn đoán có cấu trúc và tiếp tục** (không làm sập các phân tích còn lại, trừ khi tắt chế độ fallback).
5. **Tách biệt Báo cáo An toàn & Gói Rà soát Thủ công Cục bộ:**
   - Mọi báo cáo trong `artifacts/reports/eda_v1/` chỉ chứa số liệu tổng hợp, phân bố, top-keywords chung và biểu đồ không lộ PII/transcript thô.
   - Các mẫu cần con người đọc văn bản thật (kiểm toán cụm trùng lặp lớn, lỗi ASR, ứng viên văn bản quá ngắn, giải thích topic) được xuất riêng vào thư mục cục bộ bị Git ignore (`artifacts/reports/eda_v1/manual_review/`).

---

## 3. Cây Thư mục Đề xuất cho Phase 03

Quy ước nhãn trạng thái:
- `[EXISTING]`: Đã tồn tại trước Phase 03, giữ nguyên không sửa.
- `[DONE — Step 01]`: Đã triển khai và nghiệm thu kỹ thuật ở Step 01 (+ Rev 01), giữ nguyên.
- `[MODIFY]`: Đã tồn tại, dự kiến cập nhật trong các Step tiếp theo (chưa sửa trong lượt thiết kế này).
- `[NEW]`: Tệp/thư mục mới dự kiến tạo khi triển khai các Step 02–10.
- `[GENERATED]`: Sinh tự động khi chạy CLI/pipeline.
- `[LOCAL ONLY]`: Chỉ tồn tại cục bộ (bị `.gitignore` loại trừ), tuyệt đối không commit Git.

```text
VOV-TopicLens/
├── .gitignore                                       [EXISTING] (Đã ignore /data/, /artifacts/, *.local.yaml, *.jsonl, *.csv)
├── configs/
│   ├── project.example.yaml                         [EXISTING]
│   ├── preprocessing.example.yaml                   [EXISTING]
│   ├── analysis.example.yaml                        [DONE — Step 01] Cấu hình mẫu Phase 03 (tracked Git)
│   └── analysis.local.yaml                          [NEW][LOCAL ONLY] Ghi đè cục bộ (chỉ định local tokenizer)
├── schemas/
│   ├── README.md                                    [DONE — Step 01; MODIFY Step 10] Mô tả schema báo cáo Phase 03
│   ├── preprocessed_record.schema.json              [EXISTING] Hợp đồng đầu vào từ Phase 02
│   └── eda_report.schema.json                       [DONE — Step 01][GENERATED] Sinh tự động từ EdaSummaryReport
├── scripts/
│   ├── run_preprocessing.py                         [EXISTING]
│   └── run_eda.py                                   [DONE — Step 01; MODIFY Step 02–09] CLI điều phối mỏng cho Phase 03
├── vov_data_analysis/
│   ├── README.md                                    [DONE — Step 01; MODIFY Step 02–10] Tài liệu hướng dẫn, hợp đồng, trạng thái từng Step
│   ├── requirements.txt                             [DONE — Step 01] Chốt phiên bản dependencies Phase 03
│   ├── docs/
│   │   ├── architecture.md                          [EXISTING] (Tài liệu này — Revised v1.1.0)
│   │   ├── implementation_plan.md                   [EXISTING] Kế hoạch triển khai chi tiết 10 Steps (Revised v1.1.0)
│   │   └── analysis_methodology.md                  [EXISTING] Phương pháp luận thống kê & phân tích (Revised v1.1.0)
│   ├── __init__.py                                  [DONE — Step 01] Lazy re-export PEP 562
│   ├── config.py                                    [DONE — Step 01] Nạp & kiểm định cấu hình nhiều tầng + bảo vệ đường dẫn
│   ├── schemas.py                                   [DONE — Step 01] Pydantic contracts cho kết quả phân tích, báo cáo & manifest
│   ├── loader.py                                    [DONE — Step 01] Kiểm định `verify_published_outputs()` & nạp `LoadedCorpus`
│   ├── corpus_stats.py                              [NEW — Step 04] Thống kê tổng quan, ma trận phương thức, missingness & eligibility
│   ├── transcript_stats.py                          [NEW — Step 05] Độ dài ký tự, whitespace words, optional PyVi & percentiles (5 lát cắt)
│   ├── token_analysis.py                            [NEW — Step 05] Phân tích đầu vào 4 phương pháp: TF-IDF n-gram, PhoBERT, BamiBERT, Qwen3-8B (+ estimator cũ)
│   ├── audio_stats.py                               [NEW — Step 06] Đọc thời lượng audio (Mutagen + FFprobe fallback) & tương quan
│   ├── dedup_audit.py                               [NEW — Step 03] Kiểm toán cụm trùng lặp, chaining, borderline & LSH recall risk
│   ├── asr_analysis.py                              [NEW — Step 07] Phân tích cặp ASR vs. biên tập, lặp từ, template & lỗi
│   ├── topic_discovery.py                           [NEW — Step 08] Khám phá chủ đề không giám sát cấp cụm (TF-IDF + K-Means + NMF)
│   ├── visualization.py                             [NEW — Step 09] Sinh biểu đồ Matplotlib/Seaborn chuẩn hóa, không lộ dữ liệu thô
│   ├── report.py                                    [NEW — Step 02; MODIFY Step 09] Tổng hợp JSON/Markdown/CSV, ghi nguyên tử & kiểm tra tái lập
│   └── pipeline.py                                  [NEW — Step 02; MODIFY Step 03–09] Điều phối DAG, lọc module hợp lệ, run metadata & manifest
├── notebooks/
│   ├── README.md                                    [MODIFY — Step 10] Cập nhật danh sách 4 notebook & quy trình clear outputs
│   ├── 01_corpus_overview.ipynb                     [NEW — Step 10] Khám phá tổng quan kho & ma trận thiếu dữ liệu
│   ├── 02_transcript_length_and_asr_quality.ipynb   [NEW — Step 10] Phân bố độ dài, tràn token, audio & sai lệch ASR
│   ├── 03_dedup_audit.ipynb                         [NEW — Step 10] Kiểm toán cụm trùng lặp & rủi ro rò rỉ dữ liệu
│   └── 04_topic_discovery.ipynb                     [NEW — Step 10] Diễn giải cụm chủ đề ứng viên cho Phase 04
├── tests/
│   ├── fixtures/synthetic/
│   │   ├── manifest_sample.jsonl                    [EXISTING]
│   │   ├── analysis_processed_sample.jsonl          [DONE — Step 01] Tập synthetic processed records phục vụ EDA tests
│   │   └── mock_tokenizer/                          [NEW — Step 05] Tokenizer cục bộ tối giản (vocab ~100 token) chạy offline
│   └── analysis/
│       ├── __init__.py                              [DONE — Step 01] Package marker tránh đụng tên pytest
│       ├── conftest.py                              [DONE — Step 01] Synthetic corpus & fixtures nền; mở rộng audio/mock tokenizer ở Step 05–06
│       ├── test_config.py                           [DONE — Step 01]
│       ├── test_schemas.py                          [DONE — Step 01]
│       ├── test_loader.py                           [DONE — Step 01]
│       ├── test_corpus_stats.py                     [NEW — Step 04]
│       ├── test_transcript_stats.py                 [NEW — Step 05]
│       ├── test_token_analysis.py                   [NEW — Step 05]
│       ├── test_audio_stats.py                      [NEW — Step 06]
│       ├── test_dedup_audit.py                      [NEW — Step 03]
│       ├── test_asr_analysis.py                     [NEW — Step 07]
│       ├── test_topic_discovery.py                  [NEW — Step 08]
│       ├── test_visualization_and_report.py         [NEW — Step 02 (partial/report); MODIFY Step 09 (+ visualization)]
│       ├── test_pipeline_and_cli.py                 [NEW — Step 02 (foundation/CLI); MODIFY Step 09 (+ E2E full)]
│       └── test_notebook_hygiene.py                 [NEW — Step 10] Xác minh 4 notebook đã xóa output & không chứa PII/path
├── artifacts/reports/eda_v1/                        [GENERATED][LOCAL ONLY] Toàn bộ báo cáo, CSV, PNG, JSON & manual_review
│   ├── tables/                                      [GENERATED][LOCAL ONLY] Bảng CSV chi tiết (aggregate)
│   ├── figures/                                     [GENERATED][LOCAL ONLY] Biểu đồ PNG 300 DPI
│   ├── manual_review/                               [GENERATED][LOCAL ONLY] Mẫu JSON/CSV có trích đoạn để con người rà soát
│   ├── run_metadata.json                            [GENERATED][LOCAL ONLY] Dấu vân tay input, seed, config snapshot
│   ├── eda_manifest.json                            [GENERATED][LOCAL ONLY] Checksum mọi artifact đầu ra, `technical_status` & `review_status`
│   ├── eda_summary.json                             [GENERATED][LOCAL ONLY] Báo cáo tổng hợp khớp `EdaSummaryReport`
│   └── eda_report.md                                [GENERATED][LOCAL ONLY] Báo cáo nghiên cứu tổng hợp tiếng Việt
└── research/
    ├── experiment_log.md                            [MODIFY ở Step 10] Ghi nhận kết quả chạy EDA chính thức (mã `EXP-YYYY-NNN` lấy theo ngày chạy thật)
    └── roadmap.md                                   [MODIFY ở Step 10] Cập nhật trạng thái Phase 03 sau khi nghiệm thu
    └── methodology.md                               [CHECK/MODIFY ở Step 10] Đối chiếu đồng bộ trạng thái & phương pháp nếu có thông tin cũ
    (+ AGENTS.md                                     [CHECK/MODIFY ở Step 10 nếu được duyệt] Kiểm tra đồng bộ mục Current Development Progress)
```

*(Ghi chú: Cây trên cho biết **7 module phân tích hoạt động** là `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis`, `topic_discovery`; `category_audit.py` và `test_category_audit.py` đã bị loại khỏi kế hoạch triển khai).*

---

## 4. Thiết kế Chi tiết Từng Module (`vov_data_analysis/`)

### 4.1. `vov_data_analysis/__init__.py`
1. **Đường dẫn:** `vov_data_analysis/__init__.py`
2. **Mục đích:** Điểm vào package cung cấp lazy re-export công khai cho toàn bộ module phân tích.
3. **Trách nhiệm chính:** Khai báo `__version__`, `__all__`, ánh xạ `__getattr__` và `__dir__` theo PEP 562.
4. **Không thuộc trách nhiệm:** Không eager-import `pandas`/`matplotlib`/`sklearn`; không chạy logic nghiệp vụ hoặc đọc file khi import.
5. **Input:** Tên thuộc tính hoặc `dir()`.
6. **Output:** Đối tượng cấu hình, schema hoặc hàm điều phối tương ứng.
7. **Public API (hiện trạng Step 01):** `__version__`, `DEFAULT_ANALYSIS_CONFIG_PATH`, `AnalysisConfig`, `load_analysis_config`, `EdaSummaryReport`, `LoadedCorpus`, `load_verified_corpus`, v.v. *(Lưu ý: ở Step 01 hiện tại, `__init__.py` chưa export `run_eda_pipeline` và `tests/analysis/test_config.py` đang assert `'run_eda_pipeline' not in pkg.__all__`; việc bổ sung export `run_eda_pipeline` tại `__init__.py` cần giữ hoặc cập nhật đồng bộ khi Tech Lead duyệt thiết kế Step 02/Step 09).*
8. **Function signatures:** `def __getattr__(name: str) -> Any` và `def __dir__() -> list[str]`.
9. **Dependencies:** `importlib`, `typing`.
10. **Edge cases:** Truy cập tên thuộc tính không tồn tại phải ném `AttributeError`.
11. **Error handling:** Chuẩn Python `AttributeError(f"module {__name__!r} has no attribute {name!r}")`.
12. **Test file tương ứng:** `tests/analysis/test_config.py` (kiểm tra lazy import & `RuntimeWarning`).
13. **Lý do cần module:** Ngăn `RuntimeWarning` khi chạy `python -m vov_data_analysis.<module>` và giữ thời gian khởi động `--help` cực nhanh.

### 4.2. `vov_data_analysis/config.py`
1. **Đường dẫn:** `vov_data_analysis/config.py`
2. **Mục đích:** Nạp, trộn nhiều tầng và kiểm định cấu hình Phase 03.
3. **Trách nhiệm chính:** Đọc `analysis.example.yaml`, trộn `analysis.local.yaml` và `cli_overrides` (`CLI > local > example`), kiểm định phạm vi đường dẫn đầu ra chỉ được nằm trong `artifacts/reports/` (tuyệt đối không chạm `vov_data_collector/` hay ghi đè `data/`), sinh `SafeAnalysisConfigSnapshot`.
4. **Không thuộc trách nhiệm:** Không sao chép hay định nghĩa lại cấu hình Phase 02 (`min_char_length`, `near_dup_verify_ratio`) làm hai nguồn độc lập; không thực thi phân tích.
5. **Input:** `config_path`, `local_config_path`, `cli_overrides`, `repo_root`.
6. **Output:** `AnalysisConfig` đã kiểm định đầy đủ.
7. **Public classes/functions:** `ConfigMigrationError`, `AnalysisConfig`, `AnalysisPathsConfig`, `EnabledModulesConfig`, `SamplingConfig`, `TfidfTokenAnalysisConfig`, `Qwen3TokenAnalysisConfig`, `TokenizerSpecConfig`, `TokenAnalysisConfig`, `AudioAnalysisConfig`, `DedupAuditConfig`, `CategoryAuditConfig` *(khóa cấu hình lịch sử Step 01, pipeline Step 02+ bỏ qua không chạy)*, `AsrAnalysisConfig`, `TopicDiscoveryConfig`, `VisualizationConfig`, `ReportingConfig`, `LoggingConfig`, `load_analysis_config`.
8. **Function signatures:**
   ```python
   def load_analysis_config(
       config_path: Path | str = DEFAULT_ANALYSIS_CONFIG_PATH,
       local_config_path: Path | str | None = None,
       cli_overrides: dict[str, Any] | None = None,
       *,
       auto_discover_local: bool = False,
       repo_root: Path | str | None = None,
   ) -> AnalysisConfig: ...
   ```
9. **Dependencies:** `pydantic`, `PyYAML`, `pathlib`, `vov_data_analysis.schemas` (`SafeAnalysisConfigSnapshot`).
10. **Edge cases:** Đường dẫn chứa `..`, ổ đĩa Windows, UNC, symlink thoát `artifacts/reports/`, danh sách `k_values` rỗng hoặc có `k < 2`, ngưỡng percentile ngoài `(0, 100)`.
11. **Error handling:** `FileNotFoundError` khi thiếu file config chỉ định; `TypeError`/`ValueError`/`ValidationError` khi YAML sai kiểu hoặc vi phạm path guard.
12. **Test file tương ứng:** `tests/analysis/test_config.py`.
13. **Lý do cần module:** Đảm bảo tái lập, tách bạch tham số thí nghiệm với dữ liệu nhạy cảm và khóa an toàn đường dẫn trước khi ghi bất kỳ artifact nào.

### 4.3. `vov_data_analysis/schemas.py`
1. **Đường dẫn:** `vov_data_analysis/schemas.py`
2. **Mục đích:** Hợp đồng dữ liệu Pydantic v2 cho toàn bộ kết quả phân tích, báo cáo tổng hợp và manifest đầu ra của Phase 03.
3. **Trách nhiệm chính:** Định nghĩa `EdaSummaryReport` (`EDA_SCHEMA_VERSION = "1.1.0"`, giữ tương thích đọc JSON `1.0.0`), các model kết quả từng task (`CorpusStatsResult`, `TranscriptStatsResult`, `TokenAnalysisResult` kèm `TfidfNgramSummary` & `Qwen3PromptBudgetSummary`, `SignedDistributionSummary`, `AudioStatsResult`, `DedupAuditResult`, `AsrAnalysisResult`, `TopicDiscoveryResult`, cộng model lịch sử Step 01 `CategoryAuditResult`), `RunMetadata`, `InputFingerprints`, `ModuleExecutionRecord`, `EdaOutputManifest`, `SafeAnalysisConfigSnapshot` (kèm `SafeTfidfConfigSnapshot`, `SafeQwen3ConfigSnapshot`), `SafeTokenizerSnapshot`, enum trạng thái (`TechnicalStatus`, `ReviewStatus`, `ModuleRunState`, cộng enum lịch sử `CategoryAuditStatus`) và `export_eda_report_json_schema()`.
   - **Tương thích Step 01 cho `EdaSummaryReport`:** Vì `schemas.py` của Step 01 định nghĩa `CANONICAL_ANALYSIS_MODULES` gồm 8 tên (bao gồm `"category_audit"`) và ràng buộc `technical_status="complete"` yêu cầu đủ 8 `ModuleExecutionRecord` có trạng thái `"completed"` hoặc `"skipped"`, thiết kế từ Step 02+ giữ nguyên hợp đồng `schemas.py` của Step 01 và ghi nhận `category_audit` là một bản ghi tương thích `status="skipped"`, `duration_sec=None`, `reason="excluded_by_project_scope"`, `resource_fingerprints={}`, và `EdaSummaryReport.category_audit = None` (tuyệt đối không khởi tạo `CategoryAuditResult` giả và không đưa `"N/A"`, `"pending"`, hay `"excluded_by_project_scope"` vào các trường Enum không cho phép).
4. **Không thuộc trách nhiệm:** Không định nghĩa lại `ProcessedRecord`/`QualityFlag` của Phase 02; không tính toán thống kê.
5. **Input:** Dữ liệu từ điển/Pydantic từ các module phân tích.
6. **Output:** Model đã kiểm định bất biến (`ConfigDict(extra="forbid")`, `allow_inf_nan=False`) và JSON Schema tại `schemas/eda_report.schema.json`.
7. **Public classes/functions (hiện trạng Step 01):** `EDA_SCHEMA_VERSION`, `EDA_PIPELINE_VERSION`, `TechnicalStatus`, `ReviewStatus`, `ModuleRunState`, `CategoryAuditStatus` *(enum lịch sử Step 01)*, `ModuleExecutionRecord`, `InputFingerprints`, `EdaSummaryReport`, `RunMetadata`, `EdaOutputManifest`, `export_eda_report_json_schema` và các `*Result` models (`CategoryAuditResult` là hợp đồng lịch sử Step 01, không khởi tạo khi chạy).
8. **Function signatures:**
   ```python
   def export_eda_report_json_schema(
       output_path: Path | str | None = None,
       *,
       repo_root: Path | str | None = None,
   ) -> dict[str, Any]: ...
   ```
9. **Dependencies:** `pydantic`, `vov_data_preprocessing.schemas` (`QualityFlag`, `FileKind`).
10. **Edge cases:** Giá trị `NaN`/`Inf` từ NumPy/Pandas khi chia mẫu số bằng `0` (bắt buộc chuyển sang `None` trước khi tạo model); đường dẫn xuất schema trỏ ngoài `schemas/`.
11. **Error handling:** `ValidationError` khi vi phạm bất biến tổng/tỷ lệ; `ValueError` khi xuất schema sai đường dẫn.
12. **Test file tương ứng:** `tests/analysis/test_schemas.py`.
13. **Lý do cần module:** Là hợp đồng dữ liệu duy nhất giữa các module EDA, `report.py`, `notebooks/` và các phase phía sau (`vov_taxonomy`, `vov_dataset`, `vov_student`).

### 4.4. `vov_data_analysis/loader.py`
1. **Đường dẫn:** `vov_data_analysis/loader.py`
2. **Mục đích:** Cổng nhập dữ liệu duy nhất, xác thực toàn vẹn đầu vào Phase 02 và nạp dữ liệu vào cấu trúc chuẩn cho toàn bộ Phase 03.
3. **Trách nhiệm chính:** Gọi `verify_published_outputs()` từ Phase 02, đối chiếu đường dẫn `config.paths.processed_records_path` và `config.paths.interim_meta_path` sau resolve phải **khớp chính xác** với các artifact đã được `verify_published_outputs()` xác minh (từ chối tình huống *xác minh A nhưng đọc B*), khóa SHA-256 `preprocessing_summary.json` trước/sau verify (chống TOCTOU), kiểm tra `not summary.is_trial_run` (trừ khi bật `--allow-trial-input`), đọc streaming `records_v1.jsonl` và kiểm định từng dòng bằng `ProcessedRecord.model_validate_json()`, kiểm tra `record_id == f"rec_{local_key}"`, `local_key` duy nhất và `dedup_source_variant` hợp lệ. `LoadedCorpus` chỉ lưu `records: tuple[ProcessedRecord, ...]` bất biến (không phơi bày `.df` khả biến công khai); mỗi lần gọi `.dataframe_copy()` dựng mới một `pd.DataFrame` cô lập hoàn toàn (chuyển `quality_flags` thành `tuple` và sao chép sâu đệ quy mọi object khả biến lồng nhau).
4. **Không thuộc trách nhiệm:** Không sửa `records_v1.jsonl`; không giải mã DOCX hay audio; không tính chỉ số EDA; không đọc `manifest.jsonl` để probe nhãn cũ.
5. **Input:** `AnalysisConfig`, `repo_root`, `allow_trial_input: bool = False`.
6. **Output:** Dataclass `LoadedCorpus` chứa `summary_report: SummaryReport`, `records: tuple[ProcessedRecord, ...]`, phương thức `.dataframe_copy() -> pd.DataFrame` và `input_fingerprints: InputFingerprints` (SHA-256 của `summary`, `records_v1.jsonl`, `records_interim.meta.json`).
7. **Public classes/functions:** `InputIntegrityError`, `InputFingerprints`, `LoadedCorpus`, `load_verified_corpus`.
8. **Function signatures:**
   ```python
   @dataclass(frozen=True)
   class LoadedCorpus:
       summary_report: SummaryReport
       records: tuple[ProcessedRecord, ...]
       input_fingerprints: InputFingerprints

       def dataframe_copy(self) -> pd.DataFrame:
           # Dựng mới DataFrame từ bản ghi bất biến, chuyển quality_flags sang tuple
           # và sao chép sâu đệ quy mọi object khả biến lồng nhau
           ...

   def load_verified_corpus(
       config: AnalysisConfig,
       *,
       repo_root: Path | str | None = None,
       allow_trial_input: bool = False,
   ) -> LoadedCorpus: ...
   ```
9. **Dependencies:** `pandas`, `vov_data_preprocessing.exporter.verify_published_outputs`, `vov_data_preprocessing.schemas.ProcessedRecord`, `vov_data_analysis.config`.
10. **Edge cases:** `records_v1.jsonl` là đầu ra `trial`, `processed_records_path` trỏ sang file khác với `processed_jsonl` được summary chứng thực (*verify A, read B*), dataset rỗng (`0` dòng), checksum lệch `preprocessing_summary.json`, trùng `local_key`, `records_interim.meta.json` không tìm thấy.
11. **Error handling:** Bắt `ExportError`/`ValidationError` và ném `InputIntegrityError` đã làm sạch (không lộ transcript hay đường dẫn cá nhân).
12. **Test file tương ứng:** `tests/analysis/test_loader.py`.
13. **Lý do cần module:** Tách biệt hoàn toàn logic xác minh an toàn & IO khỏi 7 module phân tích hoạt động, giúp các module phân tích thuần túy nhận `LoadedCorpus`/`dataframe_copy()` sạch.

### 4.5. `vov_data_analysis/corpus_stats.py`
1. **Đường dẫn:** `vov_data_analysis/corpus_stats.py`
2. **Mục đích:** Phân tích tổng quan kho dữ liệu, ma trận hiện diện phương thức, dữ liệu thiếu và tính đủ điều kiện (eligibility) cho từng nhiệm vụ nghiên cứu.
3. **Trách nhiệm chính:** Tính ma trận tổ hợp sự hiện diện file `has_original_docx × has_edited_docx × has_audio`; tách biệt với ma trận 4 nhóm khả dụng văn bản `both_usable`, `original_only`, `edited_only`, `neither_usable` chéo với `has_audio` (không bao giờ ghép hai transcript từ hai bản ghi khác nhau thành cặp ASR); phân bố trạng thái collector 4 mức (`ok`/`unavailable`/`error`/`missing`); tần suất và ma trận đồng xuất hiện (co-occurrence) của 28 `QualityFlag`; lập danh sách hợp duy nhất (unique union) các bản ghi `too_short_*` và `high_non_vn_ratio_*` đưa vào `manual_review/` để đánh giá ứng viên `INSUFFICIENT_INFORMATION`; và đếm số lượng bản ghi/cụm đủ điều kiện cho Phase 04–08.
4. **Không thuộc trách nhiệm:** Không loại bỏ bản ghi khỏi kho dữ liệu gốc; không chốt ngưỡng `INSUFFICIENT_INFORMATION` cuối cùng (thuộc Phase 04).
5. **Input:** `LoadedCorpus`, `AnalysisConfig`.
6. **Output:** `CorpusAnalysisOutput` (`result: CorpusStatsResult`, `modality_matrix_df`, `usability_matrix_df`, `quality_flag_cooccurrence_df`, `eligibility_df`, `manual_review_tables`).
7. **Public classes/functions:** `CorpusAnalysisOutput`, `analyze_corpus_stats`.
8. **Function signatures:**
   ```python
   def analyze_corpus_stats(
       corpus: LoadedCorpus,
       config: AnalysisConfig,
   ) -> CorpusAnalysisOutput: ...
   ```
9. **Dependencies:** `pandas`, `vov_data_preprocessing.schemas.QualityFlag`, `vov_data_analysis.schemas`.
10. **Edge cases:** Corpus `0` bản ghi, `quality_flags` rỗng ở mọi bản ghi, không có bản ghi nào thiếu phương thức.
11. **Error handling:** Mẫu số bằng `0` trả tỷ lệ `None` (không trả `NaN`/`Inf`).
12. **Test file tương ứng:** `tests/analysis/test_corpus_stats.py`.
13. **Lý do cần module:** Cung cấp bức tranh toàn cảnh đầu tiên về độ phủ dữ liệu và xác định chính xác quy mô mẫu khả dụng cho mọi phase sau.

### 4.6. `vov_data_analysis/transcript_stats.py`
1. **Đường dẫn:** `vov_data_analysis/transcript_stats.py`
2. **Mục đích:** Phân tích phân bố độ dài văn bản (ký tự, đơn vị tách khoảng trắng `word_count_*` từ Phase 02, và tùy chọn `word_count_pyvi`) cho `original` và `edited`, đồng thời cung cấp bộ chọn mẫu chung 5 lát cắt (`record/original`, `record/edited`, `cluster_rep/original`, `cluster_rep/edited`, `cluster_rep/preferred`) dùng lại bởi `token_analysis.py`.
3. **Trách nhiệm chính:** Áp dụng đúng quy tắc `usable` của Step 04 (không nối 2 variant, cờ `too_short_*`/`high_non_vn_ratio_*` không tự loại mẫu); tính thống kê mô tả (`count`, `mean`, `std` với `ddof=0`, `min`, `p10..p99` nội suy tuyến tính, `max`, `IQR = p75 - p25`) và đếm ngoại lệ Tukey (`< Q1 - 1.5*IQR`, `> Q3 + 1.5*IQR`) trên 5 lát cắt; đếm `outlier_record_count` hợp duy nhất `record_id` ở cấp record; bổ sung dòng CSV `word_count_pyvi` khi có model bật yêu cầu `pyvi` (nếu thiếu `pyvi`, phát cảnh báo sạch và giữ thống kê cơ bản, không dùng whitespace giả làm `pyvi`).
4. **Không thuộc trách nhiệm:** Không đếm subword token của Transformer hay n-gram TF-IDF (để `token_analysis.py` xử lý); không nhập `transformers`; không tái chuẩn hóa hay cắt ngắn văn bản; không ghi đĩa.
5. **Input:** `LoadedCorpus`, `AnalysisConfig`.
6. **Output:** `TranscriptStatsOutput(result: TranscriptStatsResult, transcript_lengths_df: pd.DataFrame, warnings: tuple[str, ...])` (`tables/transcript_lengths.csv`, không chứa text thô hay ID).
7. **Public classes/functions:** `TranscriptStatsError`, `TranscriptSample`, `TranscriptSlice`, `TranscriptStatsOutput`, `compute_distribution_summary`, `compute_signed_distribution_summary`, `build_transcript_slices`, `analyze_transcript_lengths`.
8. **Function signatures:**
   ```python
   def analyze_transcript_lengths(
       corpus: LoadedCorpus,
       config: AnalysisConfig,
   ) -> TranscriptStatsOutput: ...
   ```
9. **Dependencies:** `numpy`, `pandas`, `vov_data_analysis.config`, `vov_data_analysis.loader`, `vov_data_analysis.schemas` (lazy-import `pyvi` chỉ khi có spec đang bật yêu cầu `pyvi`).
10. **Edge cases:** Corpus rỗng (`count=0`, `DistributionSummary=None`), singleton (`std=0.0`), thiếu `edited`, toàn khoảng trắng, `IQR=0`, thiếu `pyvi`, trial + `skip_sha256`.
11. **Error handling:** `TranscriptStatsError` với mã sạch khi container/record vi phạm hợp đồng; cảnh báo sạch khi thiếu `pyvi`.
12. **Test file tương ứng:** `tests/analysis/test_transcript_stats.py`.
13. **Lý do cần module:** Tách bạch thống kê độ dài văn bản thuần (nhanh, không phụ thuộc model) và chuẩn hóa lát cắt chọn mẫu dùng chung cho Step 05.

### 4.7. `vov_data_analysis/token_analysis.py`
1. **Đường dẫn:** `vov_data_analysis/token_analysis.py`
2. **Mục đích:** Phân tích độ dài đầu vào và ngân sách ngữ cảnh cho đúng **4 phương pháp thực nghiệm** của dự án: (1) **TF-IDF + Linear SVM** (đếm unigram/bigram trước khi fit từ vựng), (2) **PhoBERT-base-v2** (`256`, `pyvi`), (3) **BamiBERT** (`2048`, văn bản thô + tùy chọn `deployment_eval_cap`), và (4) **Qwen3-8B** (`32768`, đo ngân sách prompt `zero_shot_proxy_v1` / `few_shot_proxy_v1` với `enable_thinking=False`), kèm `LightweightTokenEstimator` (chỉ là tiện ích kiểm thử, mặc định `enabled=false`).
3. **Trách nhiệm chính:**
   - **Nhánh TF-IDF:** Chuẩn hóa NFC trên bản sao riêng, dùng `TfidfVectorizer(..., lowercase=True, token_pattern=r"(?u)\b\w+\b", ngram_range=(1, 2)).build_analyzer()` đếm `U`, `G`, `F = U + G`, `D` và tỷ lệ `F == 0` (tuyệt đối không `fit`/`transform`/xuất n-gram).
   - **Nhánh Encoder (`PhoBERT-base-v2`, `BamiBERT`) & Estimator:** `HuggingFaceExactTokenCounter` nạp offline `AutoTokenizer.from_pretrained(local_path, local_files_only=True, trust_remote_code=False)`, chạy `pyvi` chỉ khi `word_segmentation == "pyvi"`, không truncation/padding, xác minh `L - C == special_tokens`; tính tỷ lệ tràn `L > T` (với `C > 0`) qua `comparison_thresholds` (`[256, 512, 1024, 2048, 4096]`), ước lượng số chunk với $B = M - S$, $0 \le O < B$, tách bạch `checkpoint_max_length` với `deployment_eval_cap` (`[EXPERIMENTAL]`).
   - **Nhánh Qwen3-8B:** Nạp tokenizer `Qwen/Qwen3-8B` offline, đo raw `R` (`add_special_tokens=False`) và tổng prompt `P` qua `apply_chat_template(..., tokenize=True, add_generation_prompt=True, enable_thinking=False, truncation=False, padding=False, return_dict=False)` trên 2 profile mô phỏng cố định (`is_proxy=True`); tính `required = P + A`, `remaining = H - required` (cho phép âm), tràn khi `required > H` trên `R > 0` và `P` hợp lệ; không tính chunks.
   - **Gate 3 & Fingerprints:** Kiểm tra `priority_models_exact_ready` (cần đủ cả PhoBERT + BamiBERT exact thật với thư mục và digest tài nguyên tokenizer lõi tách biệt, khớp `expected_core_resource_sha256` và `expected_processed_records_sha256` trên cùng tập đại diện `cluster_rep/preferred`) và `gate3_ready_for_decision` (`False` với estimator/mock/spy backend/trial/thiếu hoặc trùng tài nguyên lõi/lệch mẫu số); tạo cả SHA-256 tài nguyên tổng hợp lẫn digest nội bộ tệp lõi (`compute_core_tokenizer_resource_digest`) cho từng nhánh đã dùng. Khi toàn bộ corpus không có transcript usable, các nhánh và module trả `SKIPPED` (`no_usable_transcripts`), không báo `completed` khi `n_measured=0`.
4. **Không thuộc trách nhiệm:** Không tải model từ HuggingFace Hub nếu `allow_network_download=False`; không gửi transcript ra API ngoài; không huấn luyện model, không suy luận `AutoModel`/`generate`, không dùng Qwen3-8B để chọn Teacher gán nhãn.
5. **Input:** `LoadedCorpus`, `AnalysisConfig` (chứa `tfidf`, `qwen3_8b`, `models`).
6. **Output:** `TokenAnalysisOutput` (`result: TokenAnalysisResult`, `token_lengths_df`, `token_overflow_df`, `tfidf_ngrams_df`, `qwen_prompt_budget_df`, `resource_fingerprints`, `warnings`, `has_any_valid_measurement`, `module_skip_reason`).
7. **Public classes/functions:** `BaseTokenCounter`, `LightweightTokenEstimator`, `HuggingFaceExactTokenCounter`, `TokenizerUnavailableError`, `TokenAnalysisContractError`, `TokenAnalysisOutput`, `estimate_chunk_count`, `count_tfidf_ngrams_for_text`, `build_qwen_prompt_messages`, `compute_core_tokenizer_resource_digest`, `evaluate_gate3_readiness`, `analyze_token_lengths`.
8. **Function signatures:**
   ```python
   def estimate_chunk_count(
       content_token_count: int,
       max_total_length: int,
       *,
       special_tokens: int = 2,
       overlap_tokens: int = 64,
   ) -> int: ...

   def analyze_token_lengths(
       corpus: LoadedCorpus,
       config: AnalysisConfig,
       *,
       counters: Sequence[BaseTokenCounter] | None = None,
   ) -> TokenAnalysisOutput: ...
   ```
9. **Dependencies:** `numpy`, `pandas`, `scikit-learn` (`TfidfVectorizer` analyzer cho nhánh TF-IDF), `vov_data_analysis.config`, `vov_data_analysis.transcript_stats`, `vov_data_analysis.schemas`; import lười `transformers` và `pyvi` chỉ khi kích hoạt exact tokenizer tương ứng.
10. **Edge cases:** Thiếu thư mục tokenizer cục bộ (`warn_and_skip_exact` → `skipped` với `chunk_count_stats=None`/`overflow=None` hoặc `fail` → `TokenizerUnavailableError`), Qwen thiếu `chat_template` (`partial_raw_only`), `O >= M - S`, `C = 0`, `R = 0`, biên `C=254->1`/`255->2`, Qwen `P=32704->0`/`32705->-1`, cap CPU `512`/`1024` vs `2048`.
11. **Error handling:** `TokenizerUnavailableError` khi thiếu tài nguyên offline trong chế độ `fail`; `TokenAnalysisContractError` khi vi phạm hợp đồng `special_tokens`, bounds hoặc kiểu trả về template (không nuốt lỗi hợp đồng thành skip).
12. **Test file tương ứng:** `tests/analysis/test_token_analysis.py` (dùng mock local tokenizer trong `tests/fixtures/synthetic/mock_tokenizer/`).
13. **Lý do cần module:** Đây là cơ sở định lượng trực tiếp cho **Decision Gate 3** (chốt chunking PhoBERT `256` vs long-context BamiBERT `2048` / cap CPU ở Phase 07) đồng thời khảo sát mật độ đặc trưng TF-IDF và độ vừa cửa sổ Qwen3-8B.

### 4.8. `vov_data_analysis/audio_stats.py`
1. **Đường dẫn:** `vov_data_analysis/audio_stats.py`
2. **Mục đích:** Trích xuất thời lượng audio chỉ đọc và phân tích tương quan thời lượng audio ↔ độ dài transcript.
3. **Trách nhiệm chính:** Kiểm tra điều kiện đọc từ `audio_state` (`file_exists=True`, `integrity_passed=True`, kiểm tra đường dẫn an toàn không symlink escape); đọc thời lượng (giây), sample rate, bitrate, codec bằng `mutagen` (ưu tiên); gọi `ffprobe` (`subprocess` an toàn, không `shell=True`, timeout cố định) làm fallback chỉ khi `mutagen` thất bại và `ffprobe` sẵn có; tính tốc độ nói (`words_per_minute`, `chars_per_second`), tương quan Pearson `r` & Spearman `ρ` giữa thời lượng audio và độ dài transcript, và phát hiện outlier (audio `<= 0s`, audio dài nhưng text cực ngắn).
4. **Không thuộc trách nhiệm:** Không sửa/chuyển mã audio; không chạy ASR; không đọc tệp audio hỏng/thiếu `integrity_passed`.
5. **Input:** `LoadedCorpus`, `AnalysisConfig`, `repo_root`.
6. **Output:** `AudioStatsOutput` (`AudioStatsResult` + bảng per-record audio metadata cục bộ không chứa PII).
7. **Public classes/functions:** `AudioProbeRecord`, `probe_audio_file`, `analyze_audio_stats`.
8. **Function signatures:**
   ```python
   def probe_audio_file(
       audio_path: Path,
       *,
       use_ffprobe_fallback: bool = True,
       ffprobe_timeout_sec: float = 10.0,
   ) -> AudioProbeRecord: ...

   def analyze_audio_stats(
       corpus: LoadedCorpus,
       config: AnalysisConfig,
       *,
       repo_root: Path | str | None = None,
   ) -> AudioStatsOutput: ...
   ```
9. **Dependencies:** `mutagen`, `scipy.stats` (Pearson/Spearman), `pandas`, `subprocess` (tùy chọn `ffprobe`).
10. **Edge cases:** `439` thiếu + `21` error audio theo baseline Phase 02, duration `0` hoặc âm, audio hỏng header dù qua SHA-256, `ffprobe` không có trên `PATH`, đường dẫn audio trỏ ra ngoài `raw_data_dir`.
11. **Error handling:** Lỗi đọc từng tệp audio không làm sập toàn pipeline — ghi `probe_status="error"` + `probe_error_code` và đếm vào `AudioStatsResult`.
12. **Test file tương ứng:** `tests/analysis/test_audio_stats.py` (tạo WAV/MP3 tổng hợp nhỏ hoặc mock `mutagen`/`subprocess`).
13. **Lý do cần module:** Kiểm chứng tính nhất quán âm thanh–văn bản (phát hiện bản ghi ASR bị cắt cụt giữa chừng) và hỗ trợ đánh giá `INSUFFICIENT_INFORMATION` / mở rộng đa phương thức.

### 4.9. `vov_data_analysis/dedup_audit.py`
1. **Đường dẫn:** `vov_data_analysis/dedup_audit.py`
2. **Mục đích:** Kiểm toán toàn diện chất lượng phân cụm trùng lặp của Phase 02 (Decision Gate 2) nhằm bảo vệ chống rò rỉ dữ liệu cho Phase 05.
3. **Trách nhiệm chính:**
   - Tính **100% toàn bộ cặp nội cụm** trên tất cả cụm nhiều thành viên (`77` cụm / `119` cặp ở baseline: `70×1 + 5×3 + 1×6 + 1×28`), phân tích riêng các cụm lớn (`size=8`, `size=4`, `5` cụm `size=3`, toàn bộ `10` cụm `near`).
   - Với từng cụm `size >= 2`: tính ma trận cặp theo **Exact Shingle Jaccard** (trên `k=5` character shingles của chuỗi `N`, tách riêng với ước lượng MinHash/LSH) và **RapidFuzz Normalized Indel Similarity** (`fuzz.ratio(E_A, E_B) / 100.0`, phân biệt với Levenshtein dùng cho CER/WER); phát hiện `chaining_suspected` khi `min_pairwise_ratio < tau_verify` ($\tau_{\text{verify}}$ đọc động từ `preprocessing_summary.json`, hiện là `0.85`).
   - **Kiểm toán liên cụm (Inter-cluster scan):** Giữ **đủ mọi biến thể `exact_text_hash` khác nhau** bên trong các cụm `near` (không gộp/đồng nhất số `exact_text_hash` duy nhất với số `duplicate_cluster_id`); bỏ bộ lọc cứng lệch độ dài 25%; chỉ bỏ cặp khỏi nhánh `fuzz.ratio` khi thỏa chặn trên toán học Indel $\frac{2\min(m, n)}{m + n} < \tau_{\min}$ ($\tau_{\min} = 0.75$, xử lý riêng chuỗi rỗng, **không** áp dụng chặn này cho Exact Shingle Jaccard). Phân chia rõ: dải rà soát dưới ngưỡng **`[0.75, tau_verify)`** và nhóm **ứng viên nghi bỏ sót `>= tau_verify`** (chỉ là ứng viên nghi ngờ — không khẳng định nguyên nhân LSH hay chứng minh cùng bản tin khi chưa kiểm chứng). Báo cáo rõ tổng số cặp lý thuyết, cặp loại bởi Indel bound, cặp thực tế tính toán và giới hạn độ phủ.
   - Lập tập rà soát thủ công bắt buộc nội cụm = **hợp duy nhất (union, không áp trần)** của cụm `size=8`, cụm `size=4`, toàn bộ `5` cụm `size=3`, và toàn bộ `10` cụm `near`, xuất vào `manual_review/`.
4. **Không thuộc trách nhiệm:** Không tự sửa `duplicate_cluster_id` trong `data/processed/records_v1.jsonl`.
5. **Input:** `LoadedCorpus`, `AnalysisConfig`.
6. **Output:** `DedupAuditOutput` gồm đúng các trường: `result: DedupAuditResult`, `cluster_audit_df: pd.DataFrame`, `borderline_pairs_df: pd.DataFrame` (dải `[review_lower_ratio, tau_verify)`), `missed_candidates_df: pd.DataFrame` (ứng viên `>= tau_verify`), `manual_review_tables: dict[str, pd.DataFrame]`.
7. **Public classes/functions:** `DedupAuditOutput`, `indel_length_upper_bound`, `audit_deduplication`.
8. **Function signatures:**
   ```python
   def indel_length_upper_bound(len_a: int, len_b: int) -> float: ...

   def audit_deduplication(
       corpus: LoadedCorpus,
       config: AnalysisConfig,
   ) -> DedupAuditOutput: ...
   ```
9. **Dependencies:** `rapidfuzz`, `pandas`, `vov_data_preprocessing.normalizer` (`normalize_for_exact_match`, `normalize_for_near_match`), `vov_data_preprocessing.deduplicator` (`make_shingles`).
10. **Edge cases:** Cụm singleton, cặp chuỗi dài `74/100` ký tự trong đó chuỗi ngắn là tiền tố chuỗi dài (`fuzz.ratio/100 ≈ 0.8506 >= 0.85`, không bị lọc nhầm), chuỗi rỗng (`0` ký tự), cặp đạt `0.77` thuộc `[0.75, 0.85)` và cặp biên `0.85`, `exact_text_hash` nhiều hơn số `duplicate_cluster_id` do các cụm `near`.
11. **Error handling:** Kiểm tra hợp đồng `cluster_size` trong dữ liệu khớp kích thước thực tế; phát hiện bất nhất giữa `duplicate_match_type` và số `exact_text_hash` duy nhất trong cụm.
12. **Test file tương ứng:** `tests/analysis/test_dedup_audit.py`.
13. **Lý do cần module:** Đây là chốt chặn quan trọng nhất ngăn rò rỉ dữ liệu Train ↔ Gold Test (Phase 05) do false negative hoặc gộp nhầm bản tin khác chủ đề do bắc cầu LSH.

### 4.10. [ĐÃ LOẠI KHỎI PHẠM VI] Ghi chú Thay đổi Phạm vi & Tương thích cho Nhãn Cũ (`category_audit`)
1. **Quyết định phạm vi của chủ dự án:** Loại bỏ hoàn toàn việc khảo sát, trích xuất, kiểm toán và sử dụng nhãn chuyên mục có sẵn trên hệ thống VOV (`existing_category`). Cơ sở lựa chọn phạm vi: theo thông tin nghiệp vụ do chủ dự án cung cấp, số lượng nhãn sẵn có hạn chế và độ chính xác chưa đủ tin cậy; định hướng của dự án là tự nghiên cứu và xây dựng hệ thống taxonomy mới dựa trên nội dung dữ liệu và yêu cầu nghiệp vụ thực tế. **Chưa đo coverage, noise rate hay độ chính xác của nhãn cũ; tuyệt đối không tự đưa số liệu, không khẳng định nguồn không có nhãn, không gán kết quả kiểm toán giả.**
2. **Đóng Decision Gate 1:** Gate 1 được đóng do thay đổi phạm vi với ghi nhận bằng lời: **`"N/A — chủ dự án loại nhãn cũ khỏi phạm vi, chưa khảo sát nguồn"`**. Khẳng định rõ đây **không phải** kết quả `confirmed_unavailable_in_source`, **không phải** Gate đã đạt trên dữ liệu và **không phải** một giá trị enum mới trong code.
3. **Không triển khai module & không giữ thuật toán cũ:** Không tạo `vov_data_analysis/category_audit.py` hay `tests/analysis/test_category_audit.py`; loại bỏ hoàn toàn `CategoryAuditOutput`, `probe_manifest_visible_cells`, `audit_existing_categories` và luồng đọc `manifest.jsonl` vì nhãn khỏi kế hoạch triển khai (không giữ thuật toán cũ dưới dạng tùy chọn). Giữ `existing_category_enabled=false` ở Phase 02, không yêu cầu chạy lại Phase 02 vì nhãn, và xem corpus là chưa có nhãn chủ đề mục tiêu.
4. **Phương án tương thích với code Step 01 đã nghiệm thu:**
   - Trong codebase Step 01 hiện có: `schemas.py` giữ `CANONICAL_ANALYSIS_MODULES` 8 tên, `CategoryAuditStatus` (`not_probed` chỉ là nhãn enum lịch sử diễn đạt sự kiện chưa khảo sát), `CategoryAuditResult`, và `EdaSummaryReport` dạng `complete` yêu cầu đủ 8 `ModuleExecutionRecord`; `config.py` và `configs/analysis.example.yaml` vẫn giữ `enabled_modules.category_audit: true` và khối `category_audit`.
   - Từ Step 02 trở đi, **chỉ 7 module phân tích hoạt động** có logic và được phép đăng ký vào danh sách module chạy thực tế (`corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis`, `topic_discovery`).
   - `pipeline.py` tự động loại `category_audit` khỏi lựa chọn mặc định kể cả khi `configs/analysis.example.yaml` hoặc cấu hình cũ bật `category_audit: true`; từ chối yêu cầu CLI tường minh (`--modules category_audit`) **trước I/O** với mã thoát `2`.
   - Khi sinh `RunMetadata` và `EdaSummaryReport`, `pipeline.py` không tạo module rỗng và không khởi tạo `CategoryAuditResult` giả; thay vào đó ghi một bản ghi tương thích trong `module_executions`: `module_name="category_audit"`, `status="skipped"` (`ModuleRunState.SKIPPED`), `duration_sec=None`, `reason="excluded_by_project_scope"`, `resource_fingerprints={}`, và giữ `EdaSummaryReport.category_audit = None`. (Các module hoạt động chưa chọn/chưa triển khai ghi `status="not_run"`, `duration_sec=None`, kèm `reason`). Không đưa `"N/A"`, `"pending"`, hay `"excluded_by_project_scope"` vào các trường Enum không cho phép.
5. **Quy tắc bảo mật giữ nguyên:** Giữ nguyên lệnh cấm lộ chuỗi thô `visible_cells`, nhãn thô hoặc PII vào log, schema, CSV công khai hay báo cáo Git. Bỏ `manifest.jsonl` dùng riêng cho probe nhãn khỏi tài nguyên EDA bắt buộc, đồng thời giữ nguyên `eda_manifest.json` của báo cáo và toàn bộ bước xác minh nguồn Phase 02.

### 4.11. `vov_data_analysis/asr_analysis.py`
1. **Đường dẫn:** `vov_data_analysis/asr_analysis.py`
2. **Mục đích:** Phân tích định lượng mức độ nhiễu ASR, sai lệch giữa transcript gốc (`original`) và bản biên tập (`edited`), lặp từ, ký tự bất thường và mẫu template phát thanh (bằng chứng `RQ5`).
3. **Trách nhiệm chính:**
   - Phân tích phân bố 4 chỉ số cặp (`pair_char_similarity`, `pair_cer_proxy`, `pair_wer_proxy`, `pair_length_ratio`) trên tập `has_paired_transcripts=True` (`2.563` cặp theo baseline).
   - Phân tầng mức độ chỉnh sửa theo **5 dải `pair_cer_proxy`** (`clean_or_near_exact`, `minor_asr_or_edits`, `moderate_divergence`, `heavy_divergence`, `extreme_or_rewrite`) kèm nhánh `pair_length_ratio` cực đoan (`< 0.5` hoặc `> 2.0`) — coi đây là **tín hiệu rà soát** cho con người phân tách lỗi ASR vs. biên tập ở Step 07, không tự kết luận nguyên nhân nếu chưa kiểm tra mẫu.
   - Phân tích `word_repetition_ratio_*` và `non_vietnamese_char_ratio_*`.
   - Phát hiện mẫu câu mở đầu/kết thúc (intro/outro/broadcast templates) lặp tần suất cao — giữ trích đoạn/mẫu có khả năng chứa tên riêng trong `manual_review/` cục bộ.
   - Lấy mẫu phân tầng theo 5 dải `pair_cer_proxy` + nhóm `pair_length_ratio` cực đoan vào `manual_review/` để con người rà soát định tính (`RQ5`).
4. **Không thuộc trách nhiệm:** Không dùng `pair_cer_proxy`/`pair_wer_proxy` như thước đo độ chính xác tuyệt đối của engine ASR; không tự sửa nội dung `records_v1.jsonl`.
5. **Input:** `LoadedCorpus`, `AnalysisConfig`.
6. **Output:** `AsrAnalysisOutput` (`result: AsrAnalysisResult`, `divergence_summary_df`, `template_patterns_df`, `manual_review_tables`).
7. **Public classes/functions:** `AsrAnalysisOutput`, `analyze_asr_and_transcript_quality`.
8. **Function signatures:**
   ```python
   def analyze_asr_and_transcript_quality(
       corpus: LoadedCorpus,
       config: AnalysisConfig,
   ) -> AsrAnalysisOutput: ...
   ```
9. **Dependencies:** `numpy`, `pandas`, `vov_data_analysis.schemas`.
10. **Edge cases:** `pair_cer_proxy > 1.0` hoặc `pair_length_ratio` cực lớn/cực nhỏ (biên tập viên cắt bỏ hoặc thêm đoạn dài), transcript quá ngắn khiến 1 từ sai làm `pair_wer_proxy = 1.0`.
11. **Error handling:** Loại trừ an toàn các dòng `has_paired_transcripts=False` khi tính phân bố cặp và ghi rõ mẫu số thực tế trong `AsrAnalysisResult`.
12. **Test file tương ứng:** `tests/analysis/test_asr_analysis.py`.
13. **Lý do cần module:** Định lượng trực tiếp rủi ro nhiễu ASR trước khi thiết kế chiến lược robustness ở Phase 07–08 (`RQ5`).

### 4.12. `vov_data_analysis/topic_discovery.py`
1. **Đường dẫn:** `vov_data_analysis/topic_discovery.py`
2. **Mục đích:** Khám phá chủ đề không giám sát trên toàn kho đã chống trùng lặp để cung cấp danh sách chủ đề ứng viên có căn cứ dữ liệu cho Phase 04 (`vov_taxonomy`).
3. **Trách nhiệm chính:**
   - Chọn **đúng 1 văn bản đại diện cho mỗi `duplicate_cluster_id`** (`edited_first` mặc định), đồng thời báo cáo tường minh **`total_clusters_input`**, **`clusters_used`**, **`clusters_excluded`** kèm phân tích từng lý do loại (`no_usable_text`, `below_min_char_length`, `empty_after_template_removal`).
   - Tiền xử lý riêng cho topic modeling: tách từ tiếng Việt (tùy chọn), loại stopword tiếng Việt + danh sách broadcast template stopwords cấu hình được (ghi nhận dấu vân tay file stopwords/templates vào `resource_fingerprints`).
   - Trích đặc trưng `TfidfVectorizer` (`ngram_range=(1, 2)`), chạy song song **K-Means** và **NMF** qua `k_values` với `seed` cố định; tính **Silhouette Score**, **Reconstruction Error**, phân bố kích thước cụm và **Topic Stability** bằng **đối sánh một-một Hungarian (`scipy.optimize.linear_sum_assignment`)** trên Jaccard của Top-K keywords qua nhiều seed.
   - Xuất Top-K keywords và tài liệu đại diện vào `manual_review/` (bảo vệ PII/tên riêng, **không** đưa trích đoạn/từ khóa chứa tên riêng vào báo cáo Git) để con người kiểm tra trực tiếp cho **Gate 4** ngay tại Step 08.
4. **Không thuộc trách nhiệm:** Tuyệt đối **không** chốt danh mục chủ đề hay tự đặt tên nhãn chính thức (`taxonomy.yaml` thuộc Phase 04); không gán nhãn Gold/Silver; không dùng kết quả TF-IDF/cụm làm biến phân tầng hay feature ở Phase 05–07.
5. **Input:** `LoadedCorpus`, `AnalysisConfig`.
6. **Output:** `TopicDiscoveryOutput` (`result: TopicDiscoveryResult`, `model_selection_df`, `top_keywords_df`, `manual_review_tables`, `resource_fingerprints`).
7. **Public classes/functions:** `TopicDiscoveryOutput`, `ClusterSelectionStats`, `select_cluster_representatives`, `compute_hungarian_topic_stability`, `run_topic_discovery`.
8. **Function signatures:**
   ```python
   @dataclass(frozen=True)
   class ClusterSelectionStats:
       representatives_df: pd.DataFrame
       total_clusters_input: int
       clusters_used: int
       clusters_excluded: int
       exclusion_reasons: dict[str, int]

   def select_cluster_representatives(
       corpus: LoadedCorpus,
       *,
       text_preference: Literal["edited_first", "original_first"] = "edited_first",
       min_char_length: int = 50,
   ) -> ClusterSelectionStats: ...

   def compute_hungarian_topic_stability(
       seed_topics: Sequence[Sequence[set[str]]],
   ) -> float | None: ...

   def run_topic_discovery(
       corpus: LoadedCorpus,
       config: AnalysisConfig,
   ) -> TopicDiscoveryOutput: ...
   ```
9. **Dependencies:** `scikit-learn` (`TfidfVectorizer`, `KMeans`, `NMF`, `silhouette_score`), `scipy.optimize.linear_sum_assignment`, `numpy`, `pandas`, `vov_data_analysis.schemas`.
10. **Edge cases:** Corpus tổng hợp quá nhỏ (`n_samples <= max(k_values)` → tự động lọc hoặc báo rõ `k >= n_samples` bỏ qua hợp lệ), ma trận TF-IDF toàn số `0` sau khi lọc `min_df`/`max_df` hoặc stopwords.
11. **Error handling:** Bắt riêng trường hợp `k >= n_samples` hoặc từ vựng rỗng để trả chẩn đoán rõ ràng mà không crash im lặng.
12. **Test file tương ứng:** `tests/analysis/test_topic_discovery.py`.
13. **Lý do cần module:** Cung cấp bằng chứng thực nghiệm không giám sát cho Phase 04 thiết kế taxonomy, thay thế hoàn toàn việc đoán chủ đề cảm tính.

### 4.13. `vov_data_analysis/visualization.py`
1. **Đường dẫn:** `vov_data_analysis/visualization.py`
2. **Mục đích:** Sinh tập biểu đồ phân tích chất lượng xuất bản (`PNG`) phục vụ báo cáo và notebook.
3. **Trách nhiệm chính:** Vẽ biểu đồ phân bố phương thức & cờ chất lượng, histogram/ECDF độ dài ký tự & subword token kèm đường đánh dấu 256/512/1024/2048 (cho 2 encoder PhoBERT & BamiBERT, không trộn n-gram TF-IDF hoặc prompt Qwen vào hình overflow encoder), phân bố thời lượng audio & scatter correlation, phân bố kích thước cụm trùng lặp & điểm tương đồng, phân bố `pair_cer_proxy`/`pair_wer_proxy`, và đường cong chọn `K` (Silhouette/Reconstruction Error) + phân bố cụm chủ đề.
4. **Không thuộc trách nhiệm:** Không tính toán thống kê nghiệp vụ; không vẽ tiêu đề bản tin, `local_key` hay trích đoạn transcript lên biểu đồ.
5. **Input:** Kết quả các module phân tích + `VisualizationConfig`.
6. **Output:** Danh sách `GeneratedFigure` (tên tệp PNG, đường dẫn, mô tả ngắn).
7. **Public classes/functions:** `GeneratedFigure`, `render_all_figures`.
8. **Function signatures:**
   ```python
   def render_all_figures(
       outputs: Mapping[str, Any],
       figures_dir: Path,
       config: VisualizationConfig,
   ) -> list[GeneratedFigure]: ...
   ```
9. **Dependencies:** `matplotlib` (backend `Agg` khi chạy headless), `seaborn`, `pandas`.
10. **Edge cases:** Module phân tích tương ứng bị tắt hoặc dữ liệu trống (bỏ qua biểu đồ đó và ghi chú), font Unicode tiếng Việt trên Windows (`DejaVu Sans` hỗ trợ tốt tiếng Việt).
11. **Error handling:** Đóng figure (`plt.close(fig)`) trong `finally` để chống rò rỉ bộ nhớ; ghi tạm `.tmp` rồi `os.replace`.
12. **Test file tương ứng:** `tests/analysis/test_visualization_and_report.py`.
13. **Lý do cần module:** Chuẩn hóa hình ảnh nhất quán giữa CLI và Notebooks, tránh code vẽ biểu đồ lặp lại và lộn xộn trong notebook.

### 4.14. `vov_data_analysis/report.py`
1. **Đường dẫn:** `vov_data_analysis/report.py`
2. **Mục đích:** Tổng hợp kết quả toàn tuyến thành `eda_summary.json`, `eda_report.md`, bảng CSV, gói `manual_review/` cục bộ, `run_metadata.json` và `eda_manifest.json` theo cơ chế xuất nguyên tử an toàn.
3. **Trách nhiệm chính:**
   - Xây dựng `EdaSummaryReport` sạch (tách riêng `technical_status` vs `review_status`) và kiểm định schema.
   - Hỗ trợ hai mức triển khai theo lộ trình:
     - **Step 02 (Partial Report Foundation):** Triển khai cơ chế xuất partial an toàn (`publish_partial_outputs` / lõi `publish_eda_outputs` cho các lần chạy từng phần `--modules`): xuất CSV tổng hợp, `manual_review/` (nếu có), `eda_summary.json`, `run_metadata.json`, ghi `eda_manifest.json` **cuối cùng** sau khi toàn bộ artifact khác đã có trên đĩa và khớp SHA-256, chống ghi đè nếu đã có `eda_manifest.json` hợp lệ và `force_overwrite=False`, xử lý lỗi ghi giữa chừng mà **bảo toàn toàn vẹn đầu ra cũ** (viết tạm `.tmp` trong thư mục làm việc trước khi thay thế).
     - **Step 09 (Full Report & 4-Layer Reuse Guards):** Bổ sung sinh `eda_report.md` tiếng Việt hoàn chỉnh, đóng dấu `technical_status="complete"` khi đủ 7 module hoạt động `completed`/`skipped` (và bản ghi tương thích `category_audit="skipped"`), cùng cơ chế kiểm định tái sử dụng 4 lớp (`verify_eda_outputs`, `can_reuse_artifacts`) cho `--report-only`.
   - Kiểm định tái sử dụng 4 lớp (Step 09) kiểm tra đồng thời: (1) `eda_manifest.json` & checksum toàn bộ artifact đầu ra, (2) `InputFingerprints` (SHA-256 dữ liệu Phase 02), (3) `config_snapshot_sha256` (`SafeAnalysisConfigSnapshot`), và (4) `resource_fingerprints` của các module hoạt động (tokenizer specs/local files, stopwords/template files — **không** gồm `manifest.jsonl` probe nhãn cũ). Từ chối tái sử dụng nếu **bất kỳ** thành phần nào đổi, kể cả khi `records_v1.jsonl` không đổi.
4. **Không thuộc trách nhiệm:** Không chạy tính toán phân tích; không trộn thông tin nhạy cảm vào `eda_summary.json` / `eda_report.md`; không tự ý chuyển `review_status` sang `approved`.
5. **Input:** Kết quả các module đã chạy, `LoadedCorpus.input_fingerprints`, `AnalysisConfig`, `technical_status`, `review_status`.
6. **Output:** Bộ artifact tại thư mục riêng `artifacts/reports/<run_tag>/` + `EdaOutputManifest`.
7. **Public classes/functions:** `ReportExportError`, `publish_partial_outputs` (Step 02), `publish_eda_outputs`, `verify_eda_outputs`, `can_reuse_artifacts`.
8. **Function signatures:**
   ```python
   def publish_eda_outputs(
       summary: EdaSummaryReport,
       tables: Mapping[str, pd.DataFrame],
       manual_review_tables: Mapping[str, pd.DataFrame],
       markdown_report: str | None,
       run_metadata: RunMetadata,
       output_dir: Path,
       *,
       force_overwrite: bool = False,
   ) -> EdaOutputManifest: ...

   def verify_eda_outputs(
       manifest_path: Path,
       *,
       expected_input_sha256: str | None = None,
       expected_config_sha256: str | None = None,
       expected_resource_fingerprints: Mapping[str, str] | None = None,
   ) -> EdaOutputManifest: ...
   ```
9. **Dependencies:** `json`, `hashlib`, `os`, `pandas`, `vov_data_analysis.schemas`.
10. **Edge cases:** Chạy một phần (`--modules`), chạy gián đoạn để lại tệp `.tmp` chưa hoàn chỉnh (không được ghi đè/phá hỏng `eda_manifest.json` cũ đã hợp lệ), đổi cấu hình/tokenizer/stopwords dù `records_v1.jsonl` không đổi, khóa tệp trên Windows.
11. **Error handling:** `ReportExportError` với mã lỗi sạch (`output_already_accepted`, `input_checksum_mismatch`, `config_mismatch`, `resource_fingerprint_mismatch`, `artifact_checksum_mismatch`, `incomplete_manifest`, `atomic_write_failed`).
12. **Test file tương ứng:** `tests/analysis/test_visualization_and_report.py` (tạo ở Step 02 cho partial report/manifest/atomic write/gián đoạn; mở rộng ở Step 09 cho biểu đồ, Markdown đầy đủ & `--report-only`).
13. **Lý do cần module:** Kế thừa kỷ luật atomic publishing + checksum manifest từ Phase 02 để đảm bảo kết quả EDA không bao giờ bị lẫn phiên bản, không dùng nhầm kết quả chạy dở hay cấu hình cũ.

### 4.15. `vov_data_analysis/pipeline.py`
1. **Đường dẫn:** `vov_data_analysis/pipeline.py`
2. **Mục đích:** Điều phối toàn bộ DAG thực thi của Phase 03 từ kiểm định đầu vào tới công bố báo cáo (xây nền tảng điều phối và kiểm chọn module tại Step 02, nối dần 7 module hoạt động ở Steps 03–08, hoàn thiện full E2E ở Step 09).
3. **Trách nhiệm chính:**
   - Kiểm tra cấu hình, xác thực lựa chọn `--modules` hợp lệ **trước I/O** (từ chối `category_audit` hoặc tên không hợp lệ ở CLI với mã thoát `2`), và tự động loại `category_audit` khỏi lựa chọn mặc định kể cả khi YAML Step 01 đặt `enabled_modules.category_audit: true`.
   - Tại Step 02 (khi chưa có module nghiệp vụ thực nào triển khai), không tạo module demo trong mã nguồn sản phẩm và không đăng ký tên giả vào CLI/schema; nếu người dùng chạy chế độ thực thi mà không có module hoạt động nào khả dụng/được chọn hợp lệ, báo rõ trạng thái và **không** xuất một bộ báo cáo rỗng như thành công. Đường chạy khung điều phối ở Step 02 được kiểm chứng bằng **test double** tiêm vào trong `tests/analysis/` với dữ liệu synthetic trong `tmp_path`.
   - Gọi `load_verified_corpus()` **đúng 1 lần** cho mỗi lượt chạy thực thi; truyền `LoadedCorpus` kèm `dataframe_copy()` để cô lập DataFrame giữa các module.
   - Đo thời gian và ghi đủ 8 `ModuleExecutionRecord` tương thích schema Step 01: 7 module hoạt động (`completed`/`skipped`/`failed`/`not_run` kèm `reason`), cộng 1 bản ghi tương thích cố định cho `category_audit` (`status="skipped"`, `duration_sec=None`, `reason="excluded_by_project_scope"`, `resource_fingerprints={}`, `EdaSummaryReport.category_audit=None`).
   - Tách rõ `technical_status` (`complete` | `partial` | `failed` | `interrupted`) với `review_status` (`pending_human_review` | `approved` | `rerun_required`), tách đường dẫn chạy từng phần khỏi `artifacts/reports/eda_v1/`, hỗ trợ `--dry-run` (Step 01–02+) và `--report-only` (Step 09, chỉ khi `verify_eda_outputs` khớp đủ 4 lớp), rồi gọi `visualization.py` (từ Step 09) và `report.py`.
4. **Không thuộc trách nhiệm:** Không parse CLI arguments (`scripts/run_eda.py`); không sửa dữ liệu Phase 01/02; không probe `manifest.jsonl` hay khởi tạo `CategoryAuditResult` giả.
5. **Input:** `AnalysisConfig`, tham số runtime (`modules`, `dry_run`, `report_only`, `allow_trial_input`, `force_overwrite`, `repo_root`, và optional registry/runner phục vụ test double cô lập).
6. **Output:** `EdaPipelineRunResult` (tổng hợp trạng thái chạy, danh sách module đã chạy/bỏ qua, `EdaSummaryReport`, `EdaOutputManifest | None`).
7. **Public classes/functions:** `ACTIVE_ANALYSIS_MODULES` (7 module hoạt động), `EXCLUDED_SCOPE_MODULES` (`("category_audit",)`), `EdaPipelineRunResult`, `run_eda_pipeline`.
8. **Function signatures:**
   ```python
   def run_eda_pipeline(
       config: AnalysisConfig,
       *,
       modules: Sequence[str] | None = None,
       dry_run: bool = False,
       report_only: bool = False,
       allow_trial_input: bool = False,
       force_overwrite: bool = False,
       repo_root: Path | str | None = None,
   ) -> EdaPipelineRunResult: ...
   ```
9. **Dependencies:** Các module phân tích hoạt động đã triển khai, `config.py`, `schemas.py`, `loader.py`, `report.py`, và `visualization.py` (từ Step 09).
10. **Edge cases:** Yêu cầu `--modules category_audit` bị chặn trước khi đọc corpus; YAML Step 01 bật `category_audit: true` vẫn không chạy và không probe `manifest.jsonl`; chạy khi chưa có module thực hợp lệ ở Step 02 không xuất báo cáo rỗng; chạy đơn lẻ 1 module (`--modules dedup_audit` ở Step 03) gắn `technical_status="partial"`; `--report-only` ở Step 09 từ chối khi input, `config_snapshot_sha256` hoặc `resource_fingerprints` thay đổi.
11. **Error handling:** Chuẩn hóa mã thoát và thông báo lỗi sạch cho CLI (`scripts/run_eda.py`: `0` thành công, `1` lỗi toàn vẹn đầu vào/xuất báo cáo, `2` lỗi cấu hình/lựa chọn module/CLI).
12. **Test file tương ứng:** `tests/analysis/test_pipeline_and_cli.py` (tạo ở Step 02 cho foundation/test double/CLI; mở rộng ở Step 09 cho E2E full 7 module).
13. **Lý do cần module:** Tách lớp điều phối khỏi CLI mỏng và khỏi các module phân tích thuần, đảm bảo cả CLI lẫn Jupyter Notebooks đều dùng chung logic chuẩn hóa.

---

## 5. Sơ đồ Kiến trúc, Luồng Dữ liệu & Decision Gates

### 5.1. Kiến trúc tổng thể (Overall Architecture)

```mermaid
flowchart TD
    P2["Phase 02 Published Outputs\n(records_v1.jsonl + summary.json + interim.meta.json)"] --> L["loader.py\n(verify_published_outputs + ProcessedRecord)"]
    CFG["configs/analysis.example.yaml\n+ analysis.local.yaml + CLI flags"] --> C["config.py\n(AnalysisConfig + Path Guard)"]
    C --> PL["pipeline.py\n(DAG Orchestrator — 7 Active Modules)"]
    L --> PL
    A1["vov_data_collector/data/audio/ (Read-Only)"] -.->|"Chỉ tệp audio integrity_passed=True"| M4["audio_stats.py"]
    PL --> M2["corpus_stats.py"]
    PL --> M3["transcript_stats.py & token_analysis.py"]
    PL --> M4
    PL --> M5["dedup_audit.py"]
    PL --> M7["asr_analysis.py"]
    PL --> M8["topic_discovery.py"]
    M2 & M3 & M4 & M5 & M7 & M8 --> V["visualization.py & report.py"]
    V --> ART["artifacts/reports/eda_v1/\n(eda_summary.json, eda_report.md, tables, figures, manual_review)"]
    ART --> NB["notebooks/01..04\n(Diễn giải & Trực quan)"]
```

### 5.2. Luồng Dữ liệu End-to-End (Data Flow)

```mermaid
flowchart LR
    A["Phase 02 Artifacts\n(data/processed/)"] --> B["Integrity Gate\n(SHA-256, bytes, line count)"]
    B --> C["LoadedCorpus\n(records + dataframe_copy + fingerprints)"]
    C --> D["7 Module Phân tích Hoạt động\n(chỉ đọc bản sao LoadedCorpus.dataframe_copy)"]
    D --> E["Audit Tables & Manual Review\n(tách công khai vs LOCAL ONLY)"]
    E --> F["Visualization & Summary\n(PNG 300 DPI + EdaSummaryReport)"]
    F --> G["Atomic Publish + eda_manifest.json\n(technical_status + review_status)"]
    G --> H["Bằng chứng cho Phase 04–08"]
```

### 5.3. Đồ thị Phụ thuộc Module (Module Dependency DAG — Không Circular Import)

```mermaid
flowchart TD
    INIT["__init__.py (PEP 562 Lazy)"] -.-> CFG["config.py"]
    INIT -.-> PL["pipeline.py"]
    CFG --> SCH["schemas.py"]
    LDR["loader.py"] --> CFG
    LDR --> SCH
    MODS["7 Module Phân tích Hoạt động\n(corpus, transcript, token, audio,\ndedup, asr, topic)"] --> SCH
    MODS --> LDR
    VIZ["visualization.py"] --> SCH
    RPT["report.py"] --> SCH
    PL --> CFG
    PL --> SCH
    PL --> LDR
    PL --> MODS
    PL --> VIZ
    PL --> RPT
    CLI["scripts/run_eda.py"] --> CFG
    CLI --> PL
```

### 5.4. Luồng Thực thi, Tính Độc lập & Tái sử dụng (Execution Pipeline)

```mermaid
flowchart TD
    S0["Bước 1: Load Config & Verify Phase 02\n(Step 01 + Foundation Step 02)"] --> G2["Gate 2: dedup_audit (Step 03)\n(Đường chạy module thực đầu tiên)"]
    S0 --> P1["Song song / Độc lập (Steps 04–07):\ncorpus_stats | transcript_stats |\ntoken_analysis | audio_stats | asr_analysis"]
    G2 --> T1["Gate 4: topic_discovery (Step 08)\n(Phụ thuộc cụm sạch + template từ asr_analysis)"]
    P1 --> T1
    G2 & P1 & T1 --> R1["visualization.py + report.py (Step 09)\n(Tổng hợp & Xuất artifacts)"]
```

- **Module chạy độc lập (không phụ thuộc nhau):** `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis` — đều chỉ nhận `LoadedCorpus` + `AnalysisConfig`. Đường chạy module phân tích thực đầu tiên là `dedup_audit` tại Step 03 (`Gate 2`), sau khi Step 02 hoàn tất hạ tầng `pipeline.py` & `report.py`.
- **Module có thứ tự phụ thuộc logic:** `loader.py` phải chạy đầu tiên; `topic_discovery` hưởng lợi từ kết quả template/stopword của `asr_analysis` và kiểm toán cụm của `dedup_audit`; `visualization.py` và `report.py` chạy cuối.
- **Tái sử dụng khi chạy lại / `--report-only`:** Khi `eda_manifest.json`, checksum toàn bộ artifact, `input_fingerprints`, `config_snapshot_sha256` và `resource_fingerprints` của từng module hoạt động khớp tuyệt đối, mới được phép tái tổng hợp báo cáo (`--report-only`). Nếu thay đổi bất kỳ thành phần nào (kể cả đổi tokenizer cục bộ hoặc file stopwords/templates dù `records_v1.jsonl` giữ nguyên), hệ thống từ chối gộp/tái dùng và yêu cầu chạy lại module tương ứng vào thư mục chạy mới (hoặc `--force-overwrite`).
- **Khi Phase 02 thay đổi (`records_v1.jsonl` có SHA-256 mới):** Toàn bộ Phase 03 phải chạy lại từ đầu; hệ thống tự động từ chối trộn artifact cũ bằng đối chiếu `input_fingerprints`.
- **Các bước bắt buộc có Human Review:** (1) Rà soát `manual_review/` của `dedup_audit` gồm hợp bắt buộc `size=8`, `size=4`, `5×size=3`, `10×near` & liên cụm `[0.75, tau_verify)` / `>= tau_verify` (**Gate 2**); (2) Rà soát tỷ lệ tràn exact tokenizer PhoBERT `256` & BamiBERT `2048` (**Gate 3**); (3) Rà soát mẫu sai lệch ASR 5 tầng (**Step 07**); (4) Đọc CSV chủ đề ứng viên ở Step 08 và diễn giải bổ sung qua Notebook 04 ở Step 10 (**Gate 4**).

### 5.5. Sơ đồ & Bảng Kiểm soát 3 Decision Gates Hiệu lực (Gates 2, 3, 4)

> **Ghi chú lịch sử về Decision Gate 1:** Gate 1 (khảo sát/kiểm toán `existing_category`) đã được đóng do thay đổi phạm vi: **`N/A — chủ dự án loại nhãn cũ khỏi phạm vi, chưa khảo sát nguồn`**. Ba Decision Gates còn hiệu lực là **Gate 2** (Step 03), **Gate 3** (Step 05) và **Gate 4** (Step 08 / NB04); cả 3 hiện ở trạng thái **`pending`**.

```mermaid
flowchart TD
    DG2["Decision Gate 2: Dedup Audit\n(Tại Step 03 — Module thực đầu tiên)"] -->|"Cụm size=8, 4, 3, near & [0.75, tau_verify) hợp lệ"| OK2["Chấp nhận ngưỡng LSH 0.75 / tau_verify 0.85"]
    DG2 -->|"Phát hiện chaining xấu hoặc ứng viên >= 0.85 nhiều"| RR2["Chỉnh ngưỡng dedup.* & chạy lại Phase 02\n(Dùng --from-interim khi chỉ đổi dedup.*)\n→ Chạy lại Step 03 kiểm chứng"]
    DG3["Decision Gate 3: Token & Chunking\n(Tại Step 05)"] --> P7["Chốt chunking PhoBERT (256) / BamiBERT (2048) / CPU cap\n(Gate 3 pending nếu thiếu exact tokenizer ưu tiên)"]
    DG4["Decision Gate 4: Topic Candidates\n(Đọc CSV ngay tại Step 08;\nNotebook 04 diễn giải thêm ở Step 10)"] --> P4["Chốt danh sách chủ đề ứng viên cho Phase 04\n(Chưa đóng băng taxonomy tại Phase 03)"]
```

| Gate | Step chạy | Lệnh PowerShell chạy được ngay tại Step (cô lập) | Input & Bảng/CSV cần đọc | Điều kiện ra quyết định | Người duyệt & Nơi ghi kết luận | Rerun Phase 02 nếu đổi dữ liệu |
| --- | --- | --- | --- | --- | --- | --- |
| **Gate 2** (Dedup Audit) | Step 03 | `.\.venv\Scripts\python.exe scripts/run_eda.py --modules dedup_audit --output-dir artifacts/reports/eda_gate2_dedup` | `records_v1.jsonl` (`existing_category_enabled=false`); đọc `tables/dedup_multi_clusters.csv`, `tables/dedup_intercluster_summary.csv`, `manual_review/dedup_*.csv` | Rà soát **đủ hợp** cụm `size=8` (`1`), `size=4` (`1`), `size=3` (`5`) và `10` cụm `near` + ứng viên `>= tau_verify` + mẫu `[0.75, tau_verify)`. Nếu không có rò rỉ nghiêm trọng → đóng băng cụm cho Phase 05. | Chủ dự án / Researcher; ghi vào `research/experiment_log.md` | Nếu chỉ đổi tham số `deduplication.*` → được dùng **`--from-interim`** rồi chạy lại Step 03 kiểm chứng |
| **Gate 3** (Token & Chunking) | Step 05 | `.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --modules transcript_stats token_analysis --output-dir artifacts/reports/eda_gate3_tokens` | `records_v1.jsonl` + local tokenizers; đọc `tables/transcript_lengths.csv`, `tables/token_lengths.csv`, `tables/token_overflow.csv`, `tables/tfidf_ngrams.csv`, `tables/qwen_prompt_budget.csv` | Nếu thiếu exact tokenizer của mô hình ưu tiên (PhoBERT `256` + `pyvi`, BamiBERT `2048`) hoặc chỉ mới chạy estimator/mock/synthetic → Gate 3 ở trạng thái **`pending`**. Chỉ chốt khi có exact overflow/chunking thực tế trên cùng tập đại diện. | Chủ dự án / ML Engineer; ghi vào `research/experiment_log.md` | Không cần chạy lại Phase 02 |
| **Gate 4** (Topic Candidates) | Step 08 (diễn giải sâu bằng Notebook 04 ở Step 10) | `.\.venv\Scripts\python.exe scripts/run_eda.py --modules topic_discovery --output-dir artifacts/reports/eda_gate4_topics` | Đại diện cấp cụm (`2.521` cụm); đọc **trực tiếp CSV ngay tại Step 08**: `tables/topic_model_selection.csv`, `tables/topic_top_keywords.csv`, `manual_review/topic_representatives.csv` | Kiểm tra số cụm vào/dùng/loại, độ ổn định Hungarian theo `K`, diễn giải tách `primary_topic` vs `content_type`. Chốt danh sách ứng viên cho Phase 04 (không chốt taxonomy ở đây). | Chủ dự án / Domain Reviewer; ghi nháp ở Step 08, cập nhật đối chiếu Notebook 04 tại Step 10 trong `research/experiment_log.md` | Không cần chạy lại Phase 02 (chạy lại Step 08 nếu đổi danh sách templates/stopwords) |

### 5.6. Quan hệ Phase 03 với các Phase phía sau (Downstream Impact)

```mermaid
flowchart LR
    P3["Phase 03: vov_data_analysis"] -->|"Top keywords + K clusters + Insufficient info candidates"| P4["Phase 04: vov_taxonomy\n(Thiết kế Taxonomy v1.0 & Guideline độc lập)"]
    P3 -->|"Verified clusters + Dedup audit + Eligibility counts"| P5["Phase 05: vov_dataset\n(Chia tập Gold Train/Val/Test + Unlabeled Pool)"]
    P3 -->|"Token budgets + Prompt template warnings + Representative lengths"| P6["Phase 06: vov_teacher\n(Thiết kế Prompt & Chi phí Teacher LLM)"]
    P3 -->|"Token overflow rates (256/512/2048) + ASR noise profile"| P7["Phase 07: vov_student\n(TF-IDF + SVM, PhoBERT/BamiBERT chunking & Qwen3-8B LLM ref)"]
    P3 -->|"Baseline paired CER/WER proxy distribution & Audio correlation"| P8["Phase 08: vov_evaluation\n(Phân tầng đánh giá độ bền ASR)"]
```

---

## 6. Hợp đồng Dữ liệu (Data Contracts)

### 6.1. Chiến lược cấu trúc dữ liệu theo tầng

| Tầng | Cấu trúc lựa chọn | Lý do kỹ thuật |
| --- | --- | --- |
| **Biên I/O, Config & Summary JSON** | **Pydantic v2 (`BaseModel`, `extra="forbid"`)** | Kế thừa trực tiếp `ProcessedRecord` và `SummaryReport` từ Phase 02; tự động chặn trường lạ, chặn `NaN`/`Inf` khi serialize JSON, sinh JSON Schema chuẩn |
| **Container dữ liệu đã verify** | **Python `@dataclass(frozen=True)` (`LoadedCorpus`)** | Nhẹ, giữ nguyên cả `tuple[ProcessedRecord, ...]` (tính toàn vẹn chuẩn) lẫn `pd.DataFrame` (tính toán nhanh) cùng `input_fingerprints` bất biến |
| **Tính toán thống kê & bảng CSV** | **Pandas `DataFrame`** | Thống kê mô tả, percentile, groupby, crosstab co-occurrence, lọc vector hóa nhanh và xuất CSV trực tiếp |

### 6.2. Chi tiết hợp đồng đầu vào & quy tắc xử lý giá trị đặc biệt

- **Input Schema:** Đọc trực tiếp `ProcessedRecord` (`34` trường, `schema_version = "1.0.0"`) từ `data/processed/records_v1.jsonl` sau khi `verify_published_outputs()` thông qua. Đường dẫn `config.paths.processed_records_path` (sau `resolve`) **bắt buộc** trùng khớp với đường dẫn `processed_jsonl` đã được `verify_published_outputs()` kiểm chứng (*verify A, read B* bị từ chối bằng `InputIntegrityError`).
- **Ràng buộc đối chiếu trực tiếp từ `vov_data_preprocessing/schemas.py`:**
  - `record_id: str` (bắt buộc, không null, bằng `f"rec_{local_key}"`).
  - `local_key: str` (bắt buộc, không rỗng, không khoảng trắng, duy nhất trên toàn bộ corpus).
  - `dedup_source_variant: Literal["original", "edited", "none"]` (bắt buộc, **non-nullable**, không chấp nhận `None`).
  - `exact_text_hash: str | None` (bắt buộc `None` nếu `dedup_source_variant == "none"`).
  - `duplicate_cluster_id: str` (khớp `^dup_\d{4,}$`), `duplicate_cluster_size: int >= 1`, `duplicate_match_type: Literal["unique", "exact", "near"]`.
- **Cô lập DataFrame dùng chung (DataFrame Isolation):** `LoadedCorpus` không phơi bày thuộc tính `.df` khả biến công khai; hơn nữa `pd.DataFrame.copy(deep=True)` không sao chép đệ quy các Python object khả biến lồng nhau (`quality_flags`, `list`, `dict`, nested objects). Vì vậy Step 01 đã thiết kế và kiểm chứng: (1) dựng mới `DataFrame` từ `records` bất biến qua `corpus.dataframe_copy()`, (2) chuyển `quality_flags` thành `tuple`, (3) sao chép sâu đệ quy mọi object khả biến lồng nhau (`original_state`, `edited_state`, `audio_state`), (4) cấm tuyệt đối mọi module phân tích làm thay đổi dữ liệu nguồn của module khác, và (5) kiểm chứng bằng synthetic mutation tests đối với nested objects trong `tests/analysis/test_loader.py`.
- **Required fields (không được `None`):** `record_id`, `local_key`, `duplicate_cluster_id`, `duplicate_cluster_size`, `duplicate_match_type`, `dedup_source_variant`, `title`, `has_original_docx`, `has_edited_docx`, `has_audio`, `original_state`, `edited_state`, `audio_state`, `char_count_original`, `word_count_original`, `char_count_edited`, `word_count_edited`, `has_paired_transcripts`, `quality_flags`.
- **Optional / Nullable fields (hợp đồng nguồn Phase 02):** `existing_category` *(trường hợp đồng đầu vào Phase 02 — luôn `None` khi `existing_category_enabled=false`; Phase 03 bỏ qua không sử dụng)*, `exact_text_hash`, `audio_rel_path`, `audio_bytes`, `original_text`, `edited_text`, `word_repetition_ratio_*`, `non_vietnamese_char_ratio_*`, `pair_char_similarity`, `pair_cer_proxy`, `pair_wer_proxy`, `pair_length_ratio`.
- **Quy tắc mẫu số bắt buộc (Denominator Rules):**
  - Tỷ lệ bao phủ phương thức toàn kho (ví dụ `% có audio`, `% có cặp khả dụng`): mẫu số là `total_records` (`2.611`).
  - Phân bố lỗi/thiếu trong phương thức đã tải hoặc cặp hợp lệ: ghi rõ cả `denominator` lẫn `numerator` trong mọi bảng/JSON (ví dụ `pair_cer_proxy` tính trên `has_paired_transcripts == True`, hiện tại là `2.563`; thời lượng audio tính trên `audio_probed_success_count`).
  - Tỷ lệ cấp cụm (Topic Discovery, tỷ lệ cụm trùng): mẫu số là `total_clusters` (`2.521`).
  - Khi mẫu số `== 0` (ví dụ corpus synthetic nhỏ không có cặp nào): tỷ lệ trả về **`None`** (trong JSON) / `NaN` chuẩn hóa thành `null`, tuyệt đối không bịa `0.0` hay ném `ZeroDivisionError`.
- **Empty dataset & Invalid record:** Nếu `records_v1.jsonl` có `0` dòng hoặc có bất kỳ dòng nào không pass `ProcessedRecord.model_validate_json()`, `loader.py` ném `InputIntegrityError` ngay lập tức (fail-fast).

### 6.3. Bảng Hợp đồng Trường Tối thiểu cho Toàn bộ Models Đầu ra (`schemas.py`)

> **Quy tắc bất biến chung:** Mọi model dưới đây dùng `ConfigDict(extra="forbid")` và từ chối `NaN`/`Inf`. Không sử dụng `dict` tự do thay thế cho các contract đã chốt.
> **Trường CẤM xuất ra bất kỳ public model/JSON/CSV nào (`EdaSummaryReport`, `RunMetadata`, `EdaOutputManifest`, `tables/*.csv`):** `original_text`, `edited_text`, `title`, `visible_cells` chuỗi thô, trích đoạn có tên riêng/PII, đường dẫn máy cá nhân (`C:\`, `G:\`, tên user), cookie, token, API key hay URL nội bộ VOV.

#### A. Nhóm Metadata, Báo cáo Tổng hợp & Manifest

| Model | Trường tối thiểu | Kiểu Pydantic | Bắt buộc / Nullable | Đơn vị / Giá trị | Mẫu số / Nguồn | Khi skipped / lỗi / N/A |
| --- | --- | --- | --- | --- | --- | --- |
| **`InputFingerprints`** | `processed_summary_sha256`, `processed_records_sha256`, `interim_meta_sha256` | `str` (64-hex) | Bắt buộc (non-null) | SHA-256 hex | Hash tệp Phase 02 khi nạp | Fail-fast `InputIntegrityError` nếu thiếu/sai |
| **`InputFingerprints`** | `phase02_schema_version`, `phase02_total_records`, `phase02_from_interim`, `is_trial_input` | `str`, `int >= 1`, `bool`, `bool` | Bắt buộc | Phiên bản / count / flag | Từ `SummaryReport` | Fail-fast nếu `is_trial_input=True` mà chưa cho phép |
| **`ModuleExecutionRecord`** | `module_name`, `status` | `str`, `Literal["completed","skipped","failed","not_run"]` | Bắt buộc | Tên module & trạng thái | `pipeline.py` | Ghi rõ `"skipped"`/`"failed"`/`"not_run"` kèm `reason` |
| **`ModuleExecutionRecord`** | `duration_sec`, `reason`, `resource_fingerprints` | `float >= 0 \| None`, `str \| None`, `dict[str, str]` | Bắt buộc (`duration`/`reason` nullable) | Giây / mô tả / SHA-256 map | Theo tài nguyên module dùng | `None` nếu `not_run`; `{}` nếu không có file phụ |
| **`RunMetadata`** | `run_id`, `started_at_utc`, `completed_at_utc`, `eda_pipeline_version`, `eda_schema_version` | `str`, `datetime` | Bắt buộc (`completed_at` nullable khi chạy dở) | ISO-8601 UTC | Hệ thống | Nếu gián đoạn → `completed_at_utc=None` |
| **`RunMetadata`** | `seed`, `git_commit`, `input_fingerprints`, `safe_config`, `config_snapshot_sha256`, `module_executions` | `int`, `str \| None`, models, `str`, `list` | Bắt buộc (`git_commit` nullable) | Seed / hash / records | `config.py` & `loader.py` | Không bao gồm `analysis.local.yaml` nhạy cảm |
| **`EdaSummaryReport`** | `eda_schema_version`, `run_id`, `technical_status`, `review_status`, `is_trial_input` | `str`, `str`, `TechnicalStatus`, `ReviewStatus`, `bool` | Bắt buộc | `"complete"\|"partial"\|"failed"\|"interrupted"`, `"pending_human_review"\|"approved"\|"rerun_required"` | `pipeline.py` | Không bao giờ tự đánh dấu `review_status="approved"` khi mới chạy code/test |
| **`EdaSummaryReport`** | `input_fingerprints`, `safe_config`, `module_executions` | Nested models | Bắt buộc | — | Từ `RunMetadata` | Schema Step 01 cần đủ 8 `ModuleExecutionRecord` cho `complete`: 7 module hoạt động chưa chạy ghi `"not_run"`; `category_audit` ghi `"skipped"` kèm `reason="excluded_by_project_scope"` |
| **`EdaSummaryReport`** | `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `category_audit`, `asr_analysis`, `topic_discovery` | `*Result \| None` | **Nullable** (`None` khi chưa chạy/skipped/failed) | Nested Result Models | 7 module phân tích hoạt động + 1 khe tương thích Step 01 (`category_audit`) | Bằng `None` nếu `status != "completed"` (trừ `token_analysis` có thể trả `Result` có trạng thái nội bộ; **`category_audit` luôn là `None`**) |
| **`EdaSummaryReport`** | `warnings` | `list[str]` | Bắt buộc (có thể rỗng) | Chuỗi chẩn đoán sạch | Tất cả module | Không được chứa text thô hoặc đường dẫn nội bộ |
| **`EdaOutputManifest`** | `eda_schema_version`, `run_id`, `technical_status`, `review_status`, `input_fingerprints`, `config_snapshot_sha256`, `resource_fingerprints` | Models & `str` | Bắt buộc | — | `report.py` | Dùng kiểm tra hợp lệ khi `--report-only` |
| **`EdaOutputManifest`** | `artifacts` | `list[ManifestArtifactItem]` (`relative_path`, `sha256`, `bytes`, `kind`, `sensitivity`) | Bắt buộc | Đường dẫn tương đối trong `output_dir` | `report.py` sau ghi đĩa | Chỉ viết `eda_manifest.json` sau khi mọi artifact khác đã khớp SHA-256 |

#### B. Nhóm 7 `*Result` Models Hoạt động (và 1 Hợp đồng Lịch sử Step 01)

| Result Model | Trường tối thiểu bắt buộc / chính | Kiểu Pydantic | Nullable / Đơn vị / Mẫu số | Khi skipped / dữ liệu rỗng / N/A |
| --- | --- | --- | --- | --- |
| **`CorpusStatsResult`** | `total_records`, `total_clusters`, `modality_presence_counts`, `text_usability_by_audio_counts`, `collector_status_counts`, `quality_flag_counts`, `quality_flag_cluster_counts`, `too_short_unique_count`, `high_non_vn_unique_count`, `unique_anomaly_union_count`, `eligibility_counts` | `int >= 0` & `dict[str, int]` | Mẫu số chính: `total_records` / `total_clusters`; tỷ lệ đi kèm `float \| None` | Nếu `total_records == 0`, tỷ lệ trả `None` |
| **`TranscriptStatsResult`** | `original_char_stats`, `edited_char_stats`, `original_word_stats`, `edited_word_stats`, `cluster_rep_char_stats`, `cluster_rep_word_stats`, `word_segmentation_mode`, `outlier_record_count` | `DistributionSummary \| None`, `str`, `int >= 0` | Ký tự / từ whitespace (hoặc âm tiết); mỗi `DistributionSummary` gồm `count, mean, std, min, p10..p99, max, iqr` | Nếu số bản ghi khả dụng `== 0`, trường `DistributionSummary` tương ứng là `None` |
| **`TokenAnalysisResult`** | `models` (`list[TokenizerModelSummary]`), `priority_models_exact_ready`, `gate3_ready_for_decision`, `tfidf` (`TfidfNgramSummary \| None`), `qwen3_8b` (`Qwen3PromptBudgetSummary \| None`), `encoder_comparison_aligned` (`bool \| None`) | `list`, `bool`, `TfidfNgramSummary \| None`, `Qwen3PromptBudgetSummary \| None` | Mỗi `TokenizerModelSummary`: `model_name`, `checkpoint_id`, `status` (`"completed"\|"skipped"`), `skip_reason \| None`, `is_exact`, `word_segmentation`, `checkpoint_max_length`, `special_tokens`, `deployment_eval_cap \| None`, `overflow_rates_by_threshold` (`dict[int, float \| None]`), `chunk_count_stats` (`DistributionSummary \| None`), `total_content_tokens` (`int`). `TfidfNgramSummary` đo `U/G/F/D` và `F=0` trên `cluster_rep/preferred`. `Qwen3PromptBudgetSummary` đo raw `R` và prompt `P`, `remaining` (`SignedDistributionSummary`) cho `zero_shot_proxy_v1`/`few_shot_proxy_v1` | Thiếu local tokenizer ưu tiên → `status="skipped"`, `chunk_count_stats=None`, `total_content_tokens=0`, tỷ lệ `None`, `gate3_ready_for_decision=False`. Đọc JSON `1.0.0` cũ chấp nhận `tfidf`/`qwen3_8b`/`encoder_comparison_aligned=None` |
| **`AudioStatsResult`** | `eligible_audio_count`, `probed_success_count`, `probed_error_count`, `missing_or_ineligible_count`, `fallback_ffprobe_count`, `invalid_duration_count`, `duration_sec_stats`, `wpm_original_stats`, `cps_original_stats`, `pearson_duration_char_r`, `pearson_p_value`, `spearman_duration_char_rho`, `spearman_p_value`, `outlier_count` | `int >= 0`, `DistributionSummary \| None`, `float \| None` | Giây / WPM / CPS / hệ số `[-1, 1]`; mẫu số: `probed_success_count` (duration) hoặc cặp hợp lệ (tương quan) | Nếu `n < 2` hoặc phương sai `== 0`, tương quan & `p_value` là `None` |
| **`DedupAuditResult`** | `tau_verify_from_phase02`, `lsh_threshold_from_phase02`, `review_lower_bound`, `total_multi_clusters`, `total_intra_cluster_pairs`, `chaining_suspected_cluster_count`, `mandatory_review_cluster_count`, `intercluster_variant_count`, `intercluster_cluster_count`, `theoretical_inter_pairs`, `indel_pruned_pairs`, `computed_inter_pairs`, `inter_scan_mode` (`"exact_full"\|"sampled"`), `inter_coverage_ratio`, `lower_band_pair_count`, `suspected_missed_pair_count` | `float`, `int >= 0`, `Literal`, `float \| None` | Cặp / cụm; `total_intra_cluster_pairs` (`119` trên `77` cụm baseline); `inter_scan_mode` ghi rõ giới hạn phủ | Nếu `total_multi_clusters == 0`, count = `0`; không dùng `None` cho count |
| **`CategoryAuditResult`** *(Hợp đồng lịch sử Step 01 — không khởi tạo khi chạy)* | `category_audit_status` (`CategoryAuditStatus`), `existing_category_enabled_phase02`, `manifest_probed`, `probe_record_count`, `candidate_column_count`, ... | `CategoryAuditStatus`, `bool`, `int >= 0`, `float \| None`, `str` | Tồn tại trong `schemas.py` của Step 01 để giữ tương thích schema (`not_probed` chỉ diễn đạt sự kiện chưa khảo sát) | Đã loại khỏi phạm vi thực thi; `EdaSummaryReport.category_audit` luôn là `None`, `ModuleExecutionRecord` là `status="skipped"`, `reason="excluded_by_project_scope"` |
| **`AsrAnalysisResult`** | `paired_transcript_count`, `cer_proxy_stats`, `wer_proxy_stats`, `length_ratio_stats`, `cer_stratum_counts` (5 mức), `extreme_length_ratio_count`, `repetition_diff_median`, `non_vn_diff_median`, `template_candidate_count`, `is_screening_signal_only` (`Literal[True]`) | `int >= 0`, `DistributionSummary \| None`, `dict[str, int]`, `float \| None`, `bool` | Mẫu số: `paired_transcript_count` (`has_paired_transcripts=True`, baseline `2.563`); giữ được `cer/wer > 1.0` | Nếu `paired_transcript_count == 0`, mọi summary & median trả `None` |
| **`TopicDiscoveryResult`** | `total_clusters_input`, `clusters_used`, `clusters_excluded`, `exclusion_reasons` (`no_usable_text`, `below_min_char_length`, `empty_after_template_removal`), `k_values_evaluated`, `k_values_skipped`, `stability_method` (`Literal["hungarian_linear_sum_assignment"]`), `k_metrics` (`list[TopicKMetrics]`), `taxonomy_frozen` (`Literal[False]`) | `int >= 0`, `dict[str, int]`, `list`, `Literal` | Cụm (`total_clusters` đầu vào); mỗi `TopicKMetrics`: `k`, `kmeans_silhouette \| None`, `nmf_reconstruction_error \| None`, `kmeans_stability_hungarian \| None`, `nmf_stability_hungarian \| None`, `min_cluster_size`, `max_cluster_size` | Nếu `k >= clusters_used`, đưa `k` vào `k_values_skipped` |

---

## 7. Kiến trúc Cấu hình (`configs/analysis.example.yaml`)

> **Lưu ý cấu hình Step 05 v2 (`1.2.0`):** Khối `token_analysis` sử dụng 3 nhánh độc lập (`tfidf`, `qwen3_8b`, `models`) cho đúng 4 phương pháp đã chốt (TF-IDF + Linear SVM, PhoBERT-base-v2, BamiBERT, Qwen3-8B), loại `xlm_roberta_base` và đặt `lightweight_whitespace_1_5x.enabled: false`. Các khóa `enabled_modules.category_audit: true` và `category_audit.*` là khóa lịch sử Step 01; pipeline tự động loại `category_audit` khỏi lựa chọn mặc định và không probe `manifest.jsonl`.

```yaml
# ==============================================================================
# Mẫu Cấu hình Phân tích Khám phá Giai đoạn 03 (EDA) — VOV-TopicLens
# ==============================================================================
# Sao chép thành `configs/analysis.local.yaml` để ghi đè cục bộ (git-ignored).
# Thứ tự ưu tiên: Cờ CLI > configs/analysis.local.yaml > configs/analysis.example.yaml.
# Tham số Phase 02 KHÔNG lặp lại tại đây mà được đọc động từ `preprocessing_summary.json`.
# ==============================================================================

seed: 42

paths:
  processed_summary_path: "data/processed/preprocessing_summary.json"
  processed_records_path: "data/processed/records_v1.jsonl"
  interim_meta_path: "data/interim/records_interim.meta.json"
  raw_data_dir: "vov_data_collector/data"
  manifest_filename: "manifest.jsonl"
  output_dir: "artifacts/reports/eda_v1"

enabled_modules:
  corpus_stats: true
  transcript_stats: true
  token_analysis: true
  audio_stats: true
  dedup_audit: true
  category_audit: true                      # Khóa lịch sử Step 01; pipeline Step 02+ tự động bỏ qua (excluded_by_project_scope)
  asr_analysis: true
  topic_discovery: true

sampling:
  random_seed: 42
  manual_review_per_stratum: 15             # [PRELIMINARY] Số mẫu rút trích mỗi tầng để rà soát thủ công
  max_manual_review_excerpt_chars: 400      # Chỉ dùng trong manual_review/ (LOCAL ONLY)

token_analysis:
  comparison_thresholds: [256, 512, 1024, 2048, 4096]
  overlap_tokens: 64                        # [PRELIMINARY] Số token nội dung chồng lấn O (0 <= O < M - S)
  allow_network_download: false             # Bắt buộc false để bảo vệ dữ liệu & tái lập offline
  missing_tokenizer_policy: "warn_and_skip_exact"  # warn_and_skip_exact | fail
  tfidf:
    enabled: true
    profile: "vi_unigram_bigram_v1"
  qwen3_8b:
    enabled: false
    checkpoint_id: "Qwen/Qwen3-8B"
    tokenizer_revision: "main"
    local_path: null
    native_context: 32768
    runtime_context: null
    reserved_output_tokens: 64
    prompt_profiles: ["zero_shot_proxy_v1", "few_shot_proxy_v1"]
    enable_thinking: false
  models:
    - name: "lightweight_whitespace_1_5x"
      mode: "estimator"
      multiplier: 1.5                       # [PRELIMINARY] Tiện ích chạy thử kỹ thuật, mặc định tắt
      checkpoint_max_length: 256
      special_tokens: 2
      enabled: false
      is_priority_model: false
    - name: "phobert_base_v2"
      mode: "exact"
      checkpoint_id: "vinai/phobert-base-v2"
      tokenizer_revision: "main"
      local_path: null                      # Cấu hình đường dẫn cục bộ trong analysis.local.yaml
      word_segmentation: "pyvi"             # Dự án dùng PyVi (khác RDRSegmenter của tác giả VinAI)
      checkpoint_max_length: 256
      special_tokens: 2
      deployment_eval_cap: null
      is_priority_model: true
      enabled: false
    - name: "bamibert"
      mode: "exact"
      checkpoint_id: "Qualcomm-AI-Research/BamiBERT"
      tokenizer_revision: "main"
      local_path: null
      word_segmentation: "none"             # Model card BamiBERT nhận văn bản thô, không cần pyvi
      checkpoint_max_length: 2048           # Theo model card chính thức Qualcomm-AI-Research/BamiBERT
      special_tokens: 2
      deployment_eval_cap: null             # Có thể đặt 512/1024 nếu thử giới hạn CPU ([EXPERIMENTAL])
      is_priority_model: true
      enabled: false

audio_analysis:
  use_mutagen: true
  use_ffprobe_fallback: true
  ffprobe_timeout_sec: 10.0
  min_valid_duration_sec: 1.0               # [PRELIMINARY] Ngưỡng phát hiện audio quá ngắn/rỗng
  outlier_iqr_factor: 1.5                   # [PRELIMINARY]

dedup_audit:
  audit_all_multi_clusters: true
  mandatory_cluster_min_size: 3             # Rà soát đủ hợp size>=3 (1 size 8, 1 size 4, 5 size 3) + toàn bộ near
  review_lower_ratio: 0.75                  # [PRELIMINARY] Cận dưới dải [0.75, tau_verify); tau_verify lấy từ Phase 02
  inter_scan_mode: "exact_full"             # exact_full | sampled
  enable_indel_length_upper_bound: true     # Chỉ lọc nhánh fuzz.ratio bằng 2*min(m,n)/(m+n) < review_lower_ratio

category_audit:                             # Khóa lịch sử Step 01; không sử dụng và không probe manifest.jsonl từ Step 02+
  probe_manifest_visible_cells: true
  probe_sample_limit: null
  imbalance_warn_ratio: 10.0                # [PRELIMINARY]

asr_analysis:
  cer_severity_bins: [0.0, 0.02, 0.10, 0.25, 0.50]  # [PRELIMINARY] 5 dải: <0.02, 0.02-0.10, 0.10-0.25, 0.25-0.50, >=0.50
  extreme_length_ratio_min: 0.5             # [PRELIMINARY]
  extreme_length_ratio_max: 2.0             # [PRELIMINARY]
  template_min_doc_freq_ratio: 0.03         # [PRELIMINARY] Tần suất xuất hiện đầu/cuối bản tin để phát hiện template
  template_edge_chars: 160

topic_discovery:
  text_preference: "edited_first"           # edited_first | original_first
  min_char_length: 50                       # [PRELIMINARY] Đồng bộ mặc định với Phase 02
  use_vietnamese_word_segmentation: false
  tfidf_min_df: 5                           # [PRELIMINARY]
  tfidf_max_df: 0.85                        # [PRELIMINARY]
  tfidf_ngram_range: [1, 2]
  tfidf_max_features: 10000
  k_values: [6, 8, 10, 12, 14, 16]          # [PRELIMINARY]
  stability_seeds: [42, 43, 44]
  stability_matching: "hungarian"           # Đối sánh một-một cố định bằng scipy.optimize.linear_sum_assignment
  top_k_keywords: 15
  representatives_per_cluster: 5

visualization:
  dpi: 300
  figure_format: "png"
  font_family: "DejaVu Sans"

reporting:
  export_csv_tables: true
  export_markdown: true
  export_json: true
  export_manual_review_bundles: true        # Chỉ ghi trong manual_review/ (git-ignored)

logging:
  level: "INFO"
```

### Phân loại rành mạch nguồn gốc tham số
- **Tham số kế thừa động từ Phase 02 (không cấu hình trùng):** `near_dup_lsh_threshold`, `near_dup_verify_ratio`, `shingle_size`, `num_perm`, `existing_category_enabled`, `seed` của bản chạy tiền xử lý → đọc trực tiếp từ `preprocessing_summary.json` (`safe_config`).
- **Tham số bắt buộc:** `paths.*`, `seed`, `token_analysis.comparison_thresholds`, `topic_discovery.k_values` (số `>= 2`).
- **Tham số `[PRELIMINARY / EXPERIMENTAL]`:** Toàn bộ ngưỡng heuristic chưa có kiểm chứng trên kho VOV thật (`manual_review_per_stratum`, `multiplier: 1.5`, `overlap_tokens: 64`, `deployment_eval_cap`, `min_valid_duration_sec`, `review_lower_ratio: 0.75`, `cer_severity_bins`, `extreme_length_ratio_*`, `tfidf_min_df`/`max_df`, `k_values`). Không được diễn giải thành tiêu chuẩn cố định trước khi chạy EDA.
- **Tham số cần Human Review / cấu hình cục bộ:** `token_analysis.models[*].local_path` (đặt trong `analysis.local.yaml`), danh sách broadcast stopwords bổ sung cho `topic_discovery`.

---

## 8. Thiết kế CLI Mỏng (`scripts/run_eda.py`)

```powershell
# 1. Xem hướng dẫn & kiểm tra tham số
.\.venv\Scripts\python.exe scripts/run_eda.py --help

# 2. Chỉ kiểm định cấu hình & tính toàn vẹn input Phase 02 (không chạy tính toán, không ghi file)
.\.venv\Scripts\python.exe scripts/run_eda.py --validate-config
.\.venv\Scripts\python.exe scripts/run_eda.py --verify-inputs
.\.venv\Scripts\python.exe scripts/run_eda.py --dry-run

# 3. Chạy toàn bộ Phase 03 chính thức
.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml

# 4. Chạy riêng từng module (từ Step 03+ với module hoạt động đầu tiên; xuất vào thư mục riêng, KHÔNG đè bản chính thức)
.\.venv\Scripts\python.exe scripts/run_eda.py --modules dedup_audit --output-dir artifacts/reports/eda_gate2_dedup

# 5. Tái tổng hợp báo cáo từ kết quả đã chạy khi input + config + resource fingerprints không đổi
.\.venv\Scripts\python.exe scripts/run_eda.py --report-only --from-artifacts artifacts/reports/eda_v1

# 6. Chạy thử trên synthetic fixture hoặc đầu ra trial Phase 02 (không đè bản chính thức)
.\.venv\Scripts\python.exe scripts/run_eda.py --config path/to/synthetic_cfg.yaml --output-dir artifacts/reports/eda_synthetic
.\.venv\Scripts\python.exe scripts/run_eda.py --allow-trial-input --output-dir artifacts/reports/eda_trial
```

| Cờ CLI | Hành vi dự kiến | Mã thoát |
| --- | --- | --- |
| `--config`, `--local-config` | Nạp & trộn cấu hình `CLI > local > example` | `2` nếu sai YAML/path guard |
| `--modules <tên...>` | Chạy tập con các module hoạt động đã triển khai; gắn `technical_status="partial"`; khuyến nghị đi kèm `--output-dir` tách biệt. Từ chối `--modules category_audit` (hoặc tên không hợp lệ) trước I/O với mã `2`; ở Step 02 khi chưa có module thực nào, báo rõ và không xuất báo cáo rỗng | `0` khi thành công, `2` nếu tên module bị loại/không hợp lệ hoặc không có module khả dụng |
| `--validate-config` | Chỉ kiểm định YAML + path guard và thoát | `0` / `2` |
| `--verify-inputs` | Gọi `load_verified_corpus` kiểm định Phase 02 artifacts và thoát | `0` / `1` |
| `--dry-run` | Chạy `validate-config` + `verify-inputs` + in kế hoạch module không ghi đĩa | `0` / `1` / `2` |
| `--report-only`, `--from-artifacts` | Kiểm tra toàn bộ `eda_manifest`, checksum đầu ra, `input_fingerprints`, `config_snapshot_sha256` và `resource_fingerprints` trước khi tái xuất | `1` nếu có bất kỳ sai lệch nào |
| `--output-dir` | Ghi đè thư mục xuất (vẫn phải nằm trong `artifacts/reports/`) | `2` nếu thoát phạm vi |
| `--allow-trial-input` | Cho phép đọc dữ liệu từ `data/processed/trial/` (bắt buộc gắn `is_trial_input=True`) | `0` / `1` |
| `--force-overwrite` | Cho phép ghi đè thư mục đã có `eda_manifest.json` nghiệm thu | `1` nếu không bật mà đã tồn tại |

---

## 9. Kiến trúc Artifacts & Reporting (`artifacts/reports/eda_v1/`)

| Tệp artifact | Định dạng | Module sinh | Mức nhạy cảm & Git | Phase tiêu thụ |
| --- | --- | --- | --- | --- |
| `run_metadata.json` | JSON | `report.py` | Thấp (`LOCAL ONLY` — `artifacts/` ignored) | Nội bộ EDA & `experiment_log.md` |
| `eda_manifest.json` | JSON | `report.py` | Thấp (`LOCAL ONLY`) | Xác minh toàn vẹn báo cáo |
| `eda_summary.json` | JSON (`EdaSummaryReport`) | `report.py` | Thấp (`LOCAL ONLY`, không chứa transcript/PII) | Phase 04–08 & `experiment_log.md` |
| `eda_report.md` | Markdown | `report.py` | Thấp (`LOCAL ONLY`, chỉ số tổng hợp) | Human Review & Báo cáo thực tập |
| `tables/corpus_modality_matrix.csv`, `quality_flags.csv`, `eligibility.csv` | CSV | `corpus_stats.py` / `report.py` | Thấp (`LOCAL ONLY`) | Phase 04–05 |
| `tables/transcript_lengths.csv`, `token_lengths.csv`, `token_overflow.csv`, `tfidf_ngrams.csv`, `qwen_prompt_budget.csv` | CSV | `transcript_stats.py` / `token_analysis.py` / `report.py` | Thấp (`LOCAL ONLY`) | Phase 06–07 (Gate 3 + TF-IDF + Qwen3-8B budget) |
| `tables/audio_summary.csv`, `audio_correlations.csv` | CSV | `audio_stats.py` | Thấp (`LOCAL ONLY`) | Phase 04 & Mở rộng |
| `tables/dedup_multi_clusters.csv`, `dedup_intercluster_summary.csv` | CSV | `dedup_audit.py` | Trung bình (`LOCAL ONLY`, không chứa text) | Phase 05 (Decision Gate 2) |
| `tables/asr_divergence_summary.csv`, `asr_template_patterns.csv` | CSV | `asr_analysis.py` | Trung bình (`LOCAL ONLY`, rà soát PII trước trích) | Phase 06–08 (RQ5) |
| `tables/topic_model_selection.csv`, `topic_top_keywords.csv` | CSV | `topic_discovery.py` | Trung bình (`LOCAL ONLY`, kiểm tra tên riêng trước trích) | Phase 04 (Decision Gate 4) |
| `figures/*.png` (`01_`..`08_`) | PNG (300 DPI) | `visualization.py` | Thấp (`LOCAL ONLY`) | Notebooks & Khóa luận |
| `manual_review/*.csv` (dedup clusters/borderline/missed, quality anomalies, ASR samples, topic reps) | CSV/JSON | `corpus_stats` / `dedup_audit` / `asr_analysis` / `topic_discovery` | **CAO — Chứa trích đoạn transcript/tên riêng (`LOCAL ONLY`, tuyệt đối cấm commit)** | Human Reviewer nội bộ |

### Cơ chế chống trộn phiên bản, gián đoạn & ghi đè ngoài ý muốn
1. **Dấu vân tay toàn diện (`InputFingerprints` + `config_snapshot_sha256` + `resource_fingerprints`):** `run_metadata.json` và `eda_manifest.json` lưu SHA-256 của dữ liệu Phase 02 (`records_v1.jsonl`, `preprocessing_summary.json`, `records_interim.meta.json`), hash của `SafeAnalysisConfigSnapshot` và dấu vân tay tài nguyên từng module hoạt động (đường dẫn/phiên bản tokenizer cục bộ, tệp stopwords/templates; không gồm `manifest.jsonl` probe nhãn cũ).
2. **Kiểm tra trước khi tái dùng (`--report-only` / `--from-artifacts`):** `verify_eda_outputs()` kiểm tra đủ 4 lớp: (a) toàn bộ checksum artifact đầu ra trong `eda_manifest.json`, (b) `InputFingerprints`, (c) `config_snapshot_sha256`, và (d) `resource_fingerprints`. Nếu **bất kỳ** thành phần nào đổi (kể cả khi `records_v1.jsonl` giữ nguyên hoàn toàn nhưng đổi tokenizer, đổi file stopwords hay đổi tham số config), hệ thống **từ chối gộp/tái dùng** và yêu cầu chạy lại các module bị ảnh hưởng.
3. **Tách trạng thái chạy kỹ thuật với duyệt nghiên cứu & Cô lập từng lần chạy:**
   - `technical_status` ∈ `{"complete", "partial", "failed", "interrupted"}`; `review_status` ∈ `{"pending_human_review", "approved", "rerun_required"}`. Chạy code thành công chỉ chuyển `technical_status = "complete"`, tuyệt đối không tự chuyển `review_status = "approved"`.
   - Các lần chạy thử, chạy Gate riêng (`--modules`) hoặc chạy chưa đủ xuất vào thư mục riêng (`artifacts/reports/eda_gate*/` hoặc `artifacts/reports/<run_tag>/`); quá trình ghi dùng staging/file `.tmp` nguyên tử, **chỉ ghi `eda_manifest.json` đánh dấu `"complete"` sau khi kiểm định đủ toàn bộ artifact**.
4. **Chống ghi đè:** Mặc định từ chối ghi đè thư mục đích đã chứa `eda_manifest.json` hợp lệ trừ khi truyền tường minh `--force-overwrite` (hoặc xuất sang thư mục mới).

---

## 10. Kiến trúc 4 Jupyter Notebooks (`notebooks/`)

> **Nguyên tắc vàng:** Notebook **chỉ** gọi hàm từ `vov_data_analysis.*`, đọc dữ liệu từ `artifacts/reports/eda_v1/` hoặc `LoadedCorpus`, vẽ biểu đồ và trình bày diễn giải của kỹ sư/nhà nghiên cứu. Tuyệt đối không viết logic tính toán trùng lặp trong cell và bắt buộc chạy quy trình xóa toàn bộ `outputs` + `execution_count` + kiểm tra không sót chuỗi nội bộ trước khi commit.

### 10.1. `notebooks/01_corpus_overview.ipynb`
1. **Research objective:** Đánh giá độ hoàn chỉnh, cân đối phương thức và khả dụng mẫu của kho dữ liệu VOV sau Phase 02.
2. **Research questions:** Có bao nhiêu bản ghi đủ điều kiện cho từng nhánh phân tích? Dữ liệu thiếu/lỗi tập trung ở đâu?
3. **Input:** `LoadedCorpus` + `artifacts/reports/eda_v1/tables/corpus_*.csv`.
4. **Sections:** (1) Xác thực toàn vẹn Phase 02; (2) Ma trận hiện diện phương thức; (3) Phân tích cờ chất lượng & đồng xuất hiện; (4) Ứng viên văn bản quá ngắn (`INSUFFICIENT_INFORMATION`); (5) Bảng eligibility cho Phase 04–08.
5. **Các bước phân tích:** Gọi `load_verified_corpus()`, `analyze_corpus_stats()`, đối chiếu `summary_report`.
6. **Biểu đồ:** Bar chart trạng thái từng phương thức; UpSet/Heatmap tổ hợp `original × edited × audio` và co-occurrence `QualityFlag`.
7. **Bảng thống kê:** Modality matrix, Top quality flags, Eligibility counts.
8. **Module Python gọi:** `vov_data_analysis.loader`, `vov_data_analysis.corpus_stats`, `vov_data_analysis.visualization`.
9. **Expected findings:** Xác nhận `2.563` cặp đầy đủ, `439` thiếu audio, không có bản ghi mất hoàn toàn chữ (`0`).
10. **Human review points:** Xác minh 100% danh sách hợp duy nhất các bản ghi `too_short_*` và `high_non_vn_ratio_*` trong `manual_review/quality_anomaly_review.csv` để phân loại tin vắn hợp lệ vs. `INSUFFICIENT_INFORMATION`.
11. **Output:** Bảng tổng hợp trong `tables/corpus_*.csv` & hình `01_*.png`.
12. **Kết luận cần đưa ra:** Quy mô mẫu khả dụng tối đa cho Gold/Unlabeled Pool (phân biệt `file_exists` với nhóm khả dụng văn bản `both_usable`, `original_only`, `edited_only`, `neither_usable`) và tỷ lệ mất dữ liệu audio nếu mở rộng đa phương thức.

### 10.2. `notebooks/02_transcript_length_and_asr_quality.ipynb`
1. **Research objective:** Đo phân bố độ dài văn bản/subword token, thời lượng audio và độ lệch ASR (`original`) vs biên tập (`edited`).
2. **Research questions:** Tỷ lệ văn bản vượt 256 token (PhoBERT) và 2048 token (BamiBERT) là bao nhiêu? Mật độ unigram/bigram TF-IDF và ngân sách prompt Qwen3-8B (`32768`) ra sao? Nhiễu ASR ảnh hưởng thế nào (`RQ5`)?
3. **Input:** `LoadedCorpus` + `tables/transcript_*.csv`, `token_*.csv`, `audio_*.csv`, `asr_*.csv`.
4. **Sections:** (1) Độ dài ký tự & từ; (2) So sánh Tokenizers & Tràn ngữ cảnh (**Gate 3**); (3) Thời lượng audio & Tương quan audio–text (tín hiệu rà soát); (4) Phân tầng 5 mức `pair_cer_proxy` + `pair_length_ratio` cực đoan, lặp từ & mẫu template.
5. **Các bước phân tích:** Gọi `analyze_transcript_lengths()`, `analyze_token_lengths()`, `analyze_audio_stats()`, `analyze_asr_and_transcript_quality()`.
6. **Biểu đồ:** Histogram/ECDF độ dài token với vạch 256/512/1024/2048; Scatter audio duration vs char count; Distribution `pair_cer_proxy` & `pair_char_similarity`.
7. **Bảng thống kê:** Percentiles P10..P99, bảng tràn ngưỡng `[256, 512, 1024, 2048, 4096]`, bảng tương quan Pearson/Spearman, bảng phân tầng 5 mức CER proxy.
8. **Module Python gọi:** `transcript_stats`, `token_analysis`, `audio_stats`, `asr_analysis`.
9. **Expected findings:** Tỷ lệ đáng kể bản tin phát thanh dài vượt 256 token PhoBERT (cần chunking), trong khi BamiBERT (`2048` đầu vào thô) có khả năng bao phủ lớn hơn nhiều; phân tách được tín hiệu sai lệch nhẹ vs nhóm biên tập lại câu.
10. **Human review points:** Đọc mẫu từ `manual_review/` ở 5 dải `pair_cer_proxy` và nhóm `pair_length_ratio` cực đoan để xác nhận nguyên nhân sai lệch (ASR vs. biên tập) và rà soát danh sách template mở đầu/kết thúc.
11. **Output:** Kết luận đối chiếu chiến lược chunking (Gate 3) & danh sách bằng chứng `RQ5`.
12. **Kết luận cần đưa ra:** Khuyến nghị cụ thể `max_length`, `overlap_tokens` cho PhoBERT `256` / BamiBERT `2048` / mức thử CPU ở Phase 07.

### 10.3. `notebooks/03_dedup_audit.ipynb`
1. **Research objective:** Giải quyết **Decision Gate 2** (Kiểm toán khử trùng lặp & rủi ro rò rỉ dữ liệu cho Phase 05). *(Lưu ý: tên tệp dự kiến được đổi từ `03_dedup_and_category_audit.ipynb` sang `03_dedup_audit.ipynb` sau khi chủ dự án loại bỏ nhãn cũ khỏi phạm vi).*
2. **Research questions:** Ngưỡng LSH `0.75` / RapidFuzz `0.85` có gây nối bắc cầu (chaining) trong cụm nhiều thành viên hoặc bỏ sót cặp trùng lặp liên cụm hay không? Có cần chỉnh tham số `deduplication.*` của Phase 02 qua `--from-interim` trước khi chia tập Phase 05 không?
3. **Input:** `LoadedCorpus` + `tables/dedup_*.csv` + `manual_review/dedup_*.csv`.
4. **Sections:** (1) Phân tích tổng quan `2.521` cụm & cụm size lớn (`size=8`, `size=4`, `5×size=3`); (2) Chaining & So sánh Exact Shingle Jaccard (`N`) vs Normalized Indel `fuzz.ratio/100` (`E`) trong cụm `near`; (3) Kết quả kiểm tra liên cụm (`[0.75, tau_verify)` và ứng viên nghi bỏ sót `>= tau_verify`) cùng hiệu quả chặn trên toán học Indel; (4) Đánh giá rủi ro data leakage theo `duplicate_cluster_id` cho Phase 05.
5. **Các bước phân tích:** Gọi `audit_deduplication()`.
6. **Biểu đồ:** Phân bố kích thước cụm (log-scale), boxplot đối chiếu `fuzz.ratio/100` vs `exact_shingle_jaccard` trong cụm `near` và dải liên cụm.
7. **Bảng thống kê:** Danh sách đặc tính cụm `>= 3`, bảng ca borderline `[0.75, tau_verify)`, bảng ứng viên nghi bỏ sót `>= tau_verify` và thống kê cặp bị loại bởi Indel bound vs thực tính.
8. **Module Python gọi:** `vov_data_analysis.dedup_audit`, `vov_data_analysis.visualization`.
9. **Expected findings:** Xác định rõ bản chất hợp bắt buộc (`size=8`, `size=4`, `5` cụm `size=3`, `10` cụm `near`) và xác nhận liệu ngưỡng `0.75 / 0.85` có đủ an toàn để khóa `duplicate_cluster_id` hay cần rerun Phase 02 với `--from-interim`.
10. **Human review points:** Bắt buộc duyệt thủ công 100% hợp `size=8`, `size=4`, `5` cụm `size=3`, `10` cụm `near`, các ứng viên nghi bỏ sót `>= tau_verify` và mẫu dải `[0.75, tau_verify)` trong `manual_review/`.
11. **Output:** Quyết định đóng băng cụm Phase 02 hoặc chỉnh `deduplication.*` (`--from-interim`) trước Phase 05.
12. **Kết luận cần đưa ra:** Xác nhận chính thức cho **Gate 2** (ghi chú Gate 1 đã đóng: `N/A — chủ dự án loại nhãn cũ khỏi phạm vi, chưa khảo sát nguồn`).

### 10.4. `notebooks/04_topic_discovery.ipynb`
1. **Research objective:** Diễn giải bổ sung & trực quan hóa các cụm chủ đề không giám sát cho **Decision Gate 4** (sau khi đã đọc trực tiếp CSV ở Step 08) làm căn cứ thiết kế `vov_taxonomy` (Phase 04).
2. **Research questions:** Dữ liệu tự nhiên phân thành bao nhiêu nhóm chủ đề lớn? Những cụm nào phản ánh `primary_topic` vs `content_type`?
3. **Input:** `LoadedCorpus` + `tables/topic_*.csv`, `manual_review/topic_representatives.csv`.
4. **Sections:** (1) Lựa chọn đại diện cấp cụm & thống kê cụm vào/dùng/loại kèm lý do; (2) Đánh giá `K` trên K-Means (Silhouette) & NMF (Reconstruction Error) + Độ ổn định đối sánh 1-1 Hungarian; (3) Bảng Top-15 keywords của từng chủ đề ứng viên; (4) Diễn giải thủ công & tách `primary_topic` vs `content_type`; (5) Đánh giá rủi ro conceptual leakage Gold Test & quy tắc tách grouping vs stratification.
5. **Các bước phân tích:** Gọi `run_topic_discovery()`.
6. **Biểu đồ:** Đường cong Silhouette & Reconstruction Error theo `K`; biểu đồ Topic Stability; phân bố kích thước cụm chủ đề ở `K` tối ưu gợi ý.
7. **Bảng thống kê:** Bảng chỉ số theo `K`, bảng Top keywords K-Means & NMF.
8. **Module Python gọi:** `topic_discovery`, `visualization`.
9. **Expected findings:** Tập hợp các cụm chủ đề nổi bật và nhận diện những dạng bản tin pha trộn (ví dụ tin tổng hợp vs phóng sự chuyên đề).
10. **Human review points:** Chuyên gia/người thực hiện gán tên mô tả tạm thời cho từng cụm từ Top keywords + đọc tài liệu đại diện trong `manual_review/`.
11. **Output:** Danh sách chủ đề ứng viên & ca biên đưa sang Phase 04 (`vov_taxonomy`).
12. **Kết luận cần đưa ra:** Gợi ý khung chủ đề khởi điểm cho pilot annotation & đo IAA ở Phase 04 (không chốt taxonomy ngay tại đây).

### 10.5. Quy trình vệ sinh Notebook trước khi Commit
1. Chạy toàn bộ notebook trên dữ liệu cục bộ để xem biểu đồ/bảng và xuất kết luận.
2. Trước khi `git add`: xóa toàn bộ cell outputs và `execution_count` (`jupyter nbconvert --clear-output --inplace notebooks/*.ipynb` hoặc công cụ chuẩn hóa tương đương).
3. Chạy kiểm thử tự động `tests/analysis/test_notebook_hygiene.py` kiểm tra từng `.ipynb`:
   - Mọi `cell.outputs == []` và `cell.execution_count is None`.
   - Không chứa đường dẫn cục bộ (`C:\`, `G:\`, `/Users/`), không chứa chuỗi nhận dạng nhạy cảm hoặc khóa `24-hex` thật, không chứa `metadata.widgets` rác hay thông tin máy cá nhân.

---

## 11. Chiến lược Kiểm thử (`tests/analysis/`)

Phân tách tuyệt đối **Automated Tests** (100% dữ liệu tổng hợp, offline, không GPU, không tải model, không đọc `vov_data_collector/data/` hay `data/processed/` thật) với **Official Local Validation** (chạy `scripts/run_eda.py` trên dữ liệu cục bộ sau khi toàn bộ code và test đã pass).

| Tệp kiểm thử | Module kiểm thử | Ca kiểm thử & Edge cases trọng tâm | Fixture tổng hợp | Tiêu chí chấp nhận |
| --- | --- | --- | --- | --- |
| `test_config.py` | `__init__.py`, `config.py` | Lazy import không `RuntimeWarning`; `CLI > local > example`; path guard cấm `vov_data_collector/`, `data/`, `..`, UNC, symlink escape; từ chối `k < 2` | `tmp_repo` | 100% pass, không đụng config thật |
| `test_schemas.py` | `schemas.py` | Validate `EdaSummaryReport`, `RunMetadata`, `EdaOutputManifest`; chặn `NaN`/`Inf`; đồng bộ `eda_report.schema.json` Draft 2020-12; bảo vệ ghi nguyên tử schema trong `schemas/` | Dữ liệu Pydantic tổng hợp | Schema sync 100%, reject mọi lỗi bất biến |
| `test_loader.py` | `loader.py` | Gọi `verify_published_outputs()` thành công; chặn `is_trial_run=True` khi chưa cho phép; bắt tình huống **verify A nhưng read B** (`processed_records_path` khác artifact đã verify); bắt sai SHA-256, thiếu dòng, trùng `local_key`, sai `record_id`, `0` dòng; synthetic mutation test cho nested mutable objects (`quality_flags`, `list`, `dict`) & `.dataframe_copy()` | `analysis_processed_sample.jsonl` trong `tmp_path` | Fail-fast chính xác, cô lập 100%, không lộ path/text |
| `test_corpus_stats.py` | `corpus_stats.py` | Ma trận 3 phương thức tách riêng với nhóm khả dụng văn bản `both_usable/original_only/edited_only/neither_usable × audio`, co-occurrence `QualityFlag`, unique union `too_short_*` + `high_non_vn_ratio_*`, mẫu số `0` trả `None` | `LoadedCorpus` tổng hợp | Tổng hợp khớp chính xác từng tổ hợp |
| `test_transcript_stats.py` | `transcript_stats.py` | Percentile `p10..p99`, `original` vs `edited`, thiếu 1 bên, outlier, 1 bản ghi (`std=0`) | `LoadedCorpus` tổng hợp | Không `NaN`/`Inf` lọt JSON |
| `test_token_analysis.py` | `token_analysis.py` | `LightweightTokenEstimator` vs `HuggingFaceExactTokenCounter` (`local_files_only=True`), PhoBERT `256` (`pyvi`) vs BamiBERT `2048` (raw + CPU cap `512`/`1024`), `estimate_chunk_count` biên `M=256, S=2, O=64`, TF-IDF `U/G/F/D` + NFC/NFD, Qwen3-8B `zero_shot_proxy_v1`/`few_shot_proxy_v1` (`enable_thinking=False`, `H=32768, A=64`), thiếu local tokenizer → `skipped` & `gate3_ready_for_decision=False` | `tests/fixtures/synthetic/mock_tokenizer/` | Chạy 100% offline, không gọi mạng |
| `test_audio_stats.py` | `audio_stats.py` | Đọc WAV/MP3 tổng hợp qua `mutagen`, fallback `ffprobe` (mock `subprocess`), audio lỗi/0s/thiếu, chặn symlink escape ngoài `raw_data_dir`, tương quan Spearman/Pearson | File WAV nhỏ tạo bằng module `wave` trong `tmp_path` | Graceful degradation khi file lỗi, khớp số học |
| `test_dedup_audit.py` | `dedup_audit.py` | Phân biệt Exact Shingle Jaccard (`N`), MinHash (`N`) và Normalized Indel `fuzz.ratio/100` (`E`), phát hiện chaining `A-B-C`, kiểm tra **100% cặp nội cụm**, giữ đủ biến thể `exact_text_hash` trong cụm `near`, kiểm tra cặp `0.77` thuộc `[0.75, 0.85)`, biên `0.85`, cặp tiền tố dài **`74/100`** ký tự (Indel ≈ `0.8506`, không bị lọc nhầm) | Bộ tổng hợp có exact, near, chaining, `0.77`, `0.85` & `74/100` | Phát hiện đủ ca chaining & ứng viên nghi bỏ sót |
| `test_asr_analysis.py` | `asr_analysis.py` | Phân tầng 5 dải `pair_cer_proxy` (gồm `> 1.0`) + `pair_length_ratio` cực đoan (`<0.5`, `>2.0`), lặp từ, non-VN ratio, phát hiện template giả lập, lọc đúng `has_paired_transcripts=True` | `LoadedCorpus` tổng hợp có template lặp | Mẫu số & phân tầng khớp tính tay |
| `test_topic_discovery.py` | `topic_discovery.py` | Chọn đúng 1 đại diện/cụm (`edited_first`), báo đủ `clusters_input/used/excluded` & lý do, TF-IDF + K-Means + NMF, đối sánh 1-1 Hungarian `linear_sum_assignment`, xử lý `k >= n_samples` & từ vựng rỗng | Tập synthetic 18 văn bản thuộc 3 chủ đề giả lập rõ rệt | Tái lập theo `seed=42`, tách đúng cụm giả lập |
| `test_visualization_and_report.py` | `report.py` (Step 02) + `visualization.py` (Step 09) | **Step 02:** ghi nguyên tử CSV/JSON, `eda_manifest.json` ghi cuối, checksum SHA-256, tách `technical_status="partial"` vs `review_status="pending_human_review"`, chống ghi đè khi chưa `--force-overwrite`, lỗi ghi giữa chừng bảo toàn đầu ra cũ. **Step 09:** thêm sinh PNG không rò bộ nhớ, `eda_report.md`, `--report-only` từ chối khi đổi `config`/`tokenizer`/`stopwords` dù `records_v1.jsonl` không đổi | Kết quả synthetic trong `tmp_path` | `verify_eda_outputs()` & partial report pass 100% |
| `test_pipeline_and_cli.py` | `pipeline.py`, `scripts/run_eda.py` | **Step 02:** YAML Step 01 bật `category_audit` không probe, từ chối `--modules category_audit` trước I/O (exit `2`), load corpus 1 lần, test double partial hợp lệ không rò PII, 7 module hoạt động vs 8 bản ghi tương thích (`category_audit="skipped"`), không xuất báo cáo rỗng khi không có module hợp lệ, bảo toàn `--help`/`--validate-config`/`--verify-inputs`/`--dry-run`. **Step 09:** E2E đủ 7 module, `--report-only`, lỗi checksum lệch | `tmp_repo` tổng hợp đầy đủ + test double cô lập (Step 02) | Exit codes `0`/`1`/`2` đúng quy định |
| `test_notebook_hygiene.py` | `notebooks/*.ipynb` | Kiểm tra tất cả `.ipynb` trong `notebooks/` đã xóa `outputs`, `execution_count=None`, không chứa path cá nhân/key/transcript | File `.ipynb` thật trên repo | Đảm bảo sạch 100% trước mọi commit |

---

## 12. Ranh giới Bảo mật & Quyết định Kiến trúc Chính (ADRs)

### 12.1. Ranh giới Bảo mật & Quản trị Dữ liệu
- **Read-only tuyệt đối lên Phase 01 & 02:** `vov_data_collector/data/` và `data/processed/records_v1.jsonl` chỉ mở ở chế độ đọc (`r`/`rb`).
- **Tách công khai vs. `manual_review/`:** Mọi file JSON/Markdown/CSV dùng trích số liệu sang `research/experiment_log.md` tuyệt đối không chứa `title`, `local_key`, `visible_cells` hay trích đoạn transcript; các file hỗ trợ đọc mẫu cho con người bắt buộc đặt trong `artifacts/reports/eda_v1/manual_review/`.
- **Zero External Network:** Cấm gọi bất kỳ cloud LLM hay HuggingFace network download nào trong quá trình phân tích transcript thật; mọi exact tokenizer đều bắt buộc `local_files_only=True`.
- **Phạm vi nghiên cứu nghiêm ngặt:** Không chốt `vov_taxonomy/taxonomy.yaml`, không gán nhãn Gold/Silver, không huấn luyện Teacher/Student trong Phase 03.

### 12.2. Các Quyết định Kiến trúc Chính & Lý do
1. **Tái sử dụng `verify_published_outputs()` không truyền `preprocessing.example.yaml`:** Vì `from_interim` có thể khác giữa lần chạy `fresh` và kiểm chứng tái lập, đối chiếu SHA-256 + `not is_trial_run` trên `preprocessing_summary.json` đảm bảo tính linh hoạt mà vẫn an toàn tuyệt đối.
2. **Loại bỏ nhãn cũ khỏi phạm vi & Tách Step 02 thành Pipeline/Partial Report Foundation trước `dedup_audit` (Step 03):** Chủ dự án đã đóng Gate 1 (`N/A — chủ dự án loại nhãn cũ khỏi phạm vi, chưa khảo sát nguồn`) vì số nhãn sẵn có hạn chế và độ chính xác chưa đủ tin cậy, chuyển toàn bộ trọng tâm xây dựng taxonomy sang dữ liệu nội dung thực tế (Step 08 + Phase 04) và giữ `existing_category_enabled=false` ở Phase 02. Do đó Step 02 được tái thiết kế thành **Pipeline & Partial Report Foundation** để hoàn thiện khung điều phối 7 module hoạt động, cơ chế xuất partial nguyên tử + `eda_manifest.json` và tương thích schema Step 01 trước khi chạy module nghiệp vụ đầu tiên là `dedup_audit` (Step 03, Decision Gate 2).
3. **Dùng Strategy Pattern nhẹ cho `token_analysis.py` và tách 3 nhánh cấu hình cho 4 phương pháp:** Cho phép chạy đếm TF-IDF (`vi_unigram_bigram_v1`), `HuggingFaceExactTokenCounter` cho PhoBERT (`vinai/phobert-base-v2`, `max=256`, `pyvi` — ghi rõ khác `RDRSegmenter` của VinAI) và BamiBERT (`Qualcomm-AI-Research/BamiBERT`, `max=2048`, văn bản thô, tùy chọn CPU `deployment_eval_cap`), và nhánh Qwen3-8B (`Qwen/Qwen3-8B`, `native_context=32768`, `enable_thinking=false`) khi đã chuẩn bị tokenizer cục bộ. Loại bỏ XLM-R; giữ `LightweightTokenEstimator` tắt mặc định chỉ cho smoke test. Thiếu exact tokenizer của mô hình ưu tiên (PhoBERT, BamiBERT) thì ghi `skipped` và giữ Gate 3 `pending`.
4. **Dùng `Topic Discovery` ở cấp cụm (`2.521` đại diện) nhưng báo động rủi ro Gold Test leakage:** Khám phá chủ đề trên toàn bộ 2.521 cụm giúp thiết kế taxonomy bao quát kho dữ liệu thực, nhưng tạo rủi ro *conceptual leakage* nhẹ nếu `Gold Test` nằm trong phần đã khảo sát khái niệm; cần ghi nhận trung thực giới hạn này, chỉ diễn giải mức vĩ mô, giữ danh sách `duplicate_cluster_id` làm biến **nhóm (group)** tách biệt khỏi biến **phân tầng (stratification)** ở Phase 05, và tuyệt đối không dùng kết quả TF-IDF/K-Means hay cluster ID của Phase 03 làm nhãn Gold, nhãn gợi ý, đặc trưng hay pre-annotation ở Phase 05–07 (xem chi tiết tại [`analysis_methodology.md`](analysis_methodology.md)).
