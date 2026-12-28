# Nhật ký Thực nghiệm (Experiment Log) — VOV-TopicLens

**Trạng thái:** Đang cập nhật — Đã **hoàn tất Giai đoạn 02** (`EXP-2026-003`: `2.611` bản ghi, `Official Run v1.1.0`). **Giai đoạn 03 đang thực hiện** (chưa hoàn thành toàn bộ): `EXP-2026-004` đã chạy EDA chính thức; **Step 10B** hoàn thành kỹ thuật; **Step 10C.1** hoàn thành; **Step 10C.2** đã kiểm chứng Gate 2; **Step 10C.3** đã kiểm chứng và chốt Gate 3 trong phạm vi chiến lược token và chunking (còn 2 mục `OPEN` của `D18b` theo dõi tại Phase 06); **Step 10C.4** đã hoàn tất rà soát ASR & Audio (`94` mẫu, Decision Log `D20–D26`, đang trình chủ dự án & Tech Lead nghiệm thu — không tạo Gate mới). Trạng thái Decision Gates hiện hành: **`Gate 1 = N/A — excluded_by_project_scope`**, **`Gate 2 = APPROVED với ràng buộc bắt buộc tại Phase 05`**, **`Gate 3 = APPROVED trong phạm vi chiến lược token và chunking (2 mục OPEN của D18b theo dõi tại Phase 06)`**, **`Gate 4 = PENDING`**. **Chưa** huấn luyện mô hình; **`Taxonomy Frozen = FALSE`**.

## Quy tắc Ghi chép

1. Mỗi thực nghiệm (phân cụm chủ đề EDA, benchmark prompt Teacher, huấn luyện Student, thử nghiệm distillation hoặc benchmark CPU) phải được cấp một mã `Experiment ID` duy nhất (ví dụ: `EXP-2027-001`).
2. Tuyệt đối không ghi các số liệu bịa đặt, ước lượng cảm tính hoặc chưa được kiểm chứng.
3. Ghi rõ thẻ phiên bản tập dữ liệu, tên phân vùng (ví dụ `gold_val` so với `gold_test`), random seed và mã commit Git tương ứng.
4. Không dán transcript VOV thật hoặc metadata nội bộ nhạy cảm vào mục `Quan sát`. Chỉ tóm tắt mẫu lỗi ở mức khái quát hoặc dùng ví dụ tổng hợp.

---

## Mẫu Ghi chép Thực nghiệm (Template)

Sao chép mẫu sau cho mỗi lần chạy thực nghiệm mới:

```markdown
## [EXP-YYYY-NNN] Tiêu đề ngắn mô tả thực nghiệm

- **Ngày thực hiện:** YYYY-MM-DD
- **Giai đoạn:** Giai đoạn 0X (Tên module)
- **Người thực hiện / Agent:** Tên
- **Git Commit:** `<commit-hash>`

### Giả thuyết (Hypothesis)
Nêu rõ giả thuyết có thể kiểm chứng trước khi chạy thực nghiệm.

### Phiên bản Tập dữ liệu & Phân vùng
- **Phiên bản Dataset:** `vX.Y.Z`
- **Tập Huấn luyện:** (ví dụ: `gold_train` / `silver_train` / `gold_train+silver_train`)
- **Tập Đánh giá:** (ví dụ: `gold_val` — giữ `gold_test` tuyệt đối cho kiểm chuẩn cuối)
- **Biến thể Transcript:** (ví dụ: `original` / `edited` / `mixed`)

### Cấu hình Mô hình & Huấn luyện
- **Họ mô hình / Tên mô hình:**
- **Tệp cấu hình:** `configs/...`
- **Phiên bản Prompt (nếu là Teacher):**
- **Random Seed:** `42`
- **Phần cứng:** (CPU / GPU, dung lượng RAM)

### Kết quả Chỉ số (Metrics)
| Chỉ số | Giá trị | Ghi chú |
| --- | --- | --- |
| Accuracy | Chưa có | |
| Macro F1 | Chưa có | |
| Weighted F1 | Chưa có | |
| Độ trễ CPU (P50 / P95 ms) | Chưa có | |
| RAM đỉnh (MB) | Chưa có | |

### Quan sát (Observations)
Nhận xét thực nghiệm súc tích (hành vi theo từng lớp, dạng lỗi điển hình, độ nhạy với nhiễu ASR).

### Giới hạn (Limitations)
Các ràng buộc đã biết, giới hạn kích thước mẫu hoặc yếu tố gây nhiễu.

### Kết luận (Conclusion)
Chấp nhận / Bác bỏ / Điều chỉnh giả thuyết và bước tiếp theo.
```

---

## Danh sách Thực nghiệm Đã Ghi nhận

## [EXP-2026-001] Kiểm định Tổng thể Giai đoạn 02 trên Dữ liệu Tổng hợp (Bước 08)

- **Ngày thực hiện:** 2026-12-16
- **Giai đoạn:** Giai đoạn 02 (`vov_data_preprocessing` — Bước 08)
- **Người thực hiện / Agent:** Coding Agent + Kiểm định Tự động CLI
- **Git Commit:** `a94caa8` *(working tree đang có thay đổi Bước 08 chưa commit)*

### Mục tiêu Kiểm định (Scope)
Kiểm chứng toàn tuyến Bước 01–07 từ CLI `scripts/run_preprocessing.py` tới tệp xuất cuối bằng 100% dữ liệu tổng hợp cô lập, xác nhận tương đương `fresh` ↔ `--from-interim`, cô lập `trial/`, khôi phục rollback, kiểm định schema và kiểm tra an toàn quyền riêng tư trước khi nghiệm thu dữ liệu VOV thật.

### Môi trường & Cấu hình Kiểm thử
- **Hệ điều hành & Python:** Windows 11 (`Windows-11-10.0.26300-SP0`), Python `3.13.2` (`.venv/` gốc)
- **Phiên bản gói chính:** `pydantic 2.14.4`, `python-docx 1.2.0`, `PyYAML 6.0.5`, `rapidfuzz 3.14.7`, `datasketch 1.10.0`, `numpy 2.5.5`, `jsonschema 4.26.0`, `pytest 8.4.2`, `ruff 0.17.7`; **`pyarrow` chưa cài** trong `.venv/` tối thiểu.
- **Fixture & Cấu hình:** `configs/preprocessing.example.yaml` (`seed=42`, `min_char_length=50`, `high_repetition_threshold=0.30`, `high_non_vn_char_ratio_threshold=0.15`, `shingle_size=5`, `num_perm=128`, `near_dup_lsh_threshold=0.75`, `near_dup_verify_ratio=0.85`), bộ tổng hợp 10 bản ghi & biến thể đổi ngưỡng (`min_char_length=200`, `near_dup_verify_ratio=0.99`), chế độ `trial` và `N=0`.

### Lệnh Đã Chạy & Kết quả Chỉ số
- `pytest tests/preprocessing/ --collect-only -q`: thu thập `239` test cases.
- `pytest tests/preprocessing/test_exporter.py -k "requires_processed_format or parquet" -v -rs`: `2 passed, 2 skipped` (`pyarrow` chưa cài).
- `pytest tests/preprocessing/test_config.py tests/preprocessing/test_exporter.py tests/preprocessing/test_pipeline.py tests/preprocessing/test_cli.py tests/preprocessing/test_pipeline_e2e.py -q -rs`: `48 passed, 4 skipped`.
- `pytest tests/preprocessing/ -q -ra`: **`235 passed, 4 skipped`** (`0 failed`, `0 xfailed`).
- `ruff check` & `ruff format --check`: `0` lỗi (`All checks passed!`).
- **Mốc E2E Golden Fixture 10 bản ghi tổng hợp (`Fresh A` / `Fresh B` / `Cache C`):**
  - Tổng bản ghi: `10`; Tổng cụm: `6` (`3` singleton, `2` exact, `1` near, `7` thành viên cụm nhiều bản ghi, `2` không dùng được); `cluster_size_histogram = {"1": 3, "2": 2, "3": 1}`.
  - `records_v1.jsonl`: `14413` bytes, SHA-256 `785537da99787e4d5d52b39aa5a6f05388553fe0079daa7b36c1b89cf3a7927f` (UTF-8 không BOM, LF); `Fresh B` và `Cache C (--from-interim)` khớp từng byte với `Fresh A`, cache không đổi byte và nguồn thô bất biến.
  - Cấu hình đổi `min_char_length=200` + `near_dup_verify_ratio=0.99`: `7` cụm (`near_clusters=0`, `exact_clusters=3`), `--from-interim` khớp từng byte với `fresh`.

### Giới hạn (Limitations)
- Chưa chạy trên kho dữ liệu VOV thật tại `vov_data_collector/data/` và chưa bắt đầu Giai đoạn 03.
- 4 test Parquet thật (`pytest.importorskip`) bị bỏ qua do `.venv/` hiện tại chưa cài `pyarrow` (không có wheel offline); kiểm chứng Parquet thật cần môi trường có `pyarrow>=16.0` (đã xác nhận riêng ở lượt review trước trên Linux với PyArrow 26.0.1).
- Test symlink tệp (`make_file_link`) fallback sang mô phỏng `os.lstat`/`Path.resolve` khi Windows sandbox từ chối `WinError 1314`, và test POSIX `normcase` chạy bằng `monkeypatch` trên Windows.

### Kết luận (Conclusion)
Đạt chuẩn kiểm định mã nguồn và kiểm thử tổng hợp Bước 01–08 trên môi trường JSONL tối thiểu; đủ điều kiện chuyển sang lượt nghiệm thu `trial` → `official` trên dữ liệu VOV thật theo checklist tại [`../vov_data_preprocessing/README.md`](../vov_data_preprocessing/README.md#7-checklist-nghi%E1%BB%87m-thu-th%E1%BB%B1c-t%E1%BA%BF-sau-b%C6%B0%E1%BB%9Bc-08-k%E1%BA%BF-ho%E1%BA%A1ch--ch%C6%B0a-th%E1%BB%B1c-thi).

---

## [EXP-2026-002] Rà soát Kiểm thử E2E Hậu kiểm Bước 08 (`VOV_Step08_Audit.patch`)

- **Ngày thực hiện:** 2026-12-17
- **Giai đoạn:** Giai đoạn 02 (`vov_data_preprocessing` — Bước 08 Audit Fix)
- **Người thực hiện / Agent:** Coding Agent + Đối chiếu bản vá độc lập
- **Git Commit:** `a94caa8` *(working tree đang giữ thay đổi Bước 08 + bản vá E2E chưa commit; mã production không đổi)*

### Mục tiêu Kiểm định (Scope)
Áp dụng bản vá kiểm toán `VOV_Step08_Audit.patch` vào `tests/preprocessing/test_pipeline_e2e.py` để xác thực trực tiếp JSONL thô trên đĩa bằng `jsonschema` trước khi Pydantic ép kiểu, kiểm tra nhất quán thành viên cụm (`duplicate_cluster_size`, `duplicate_match_type`), kiểm định `TOO_SHORT_ORIGINAL`/`TOO_SHORT_EDITED` + `safe_config`, bổ sung kiểm tra thoát `\\`/`as_posix()` cho đường dẫn riêng tư Windows/POSIX và bao phủ kiểm toán E2E cho chế độ `both` / `parquet_only`.

### Lệnh Đã Chạy & Kết quả Chỉ số (`.venv/` gốc, không cài `pyarrow`)
- `pytest tests/preprocessing/test_pipeline_e2e.py -q -ra`: **`3 passed, 2 skipped`** (`5` thu thập; `2` ca `test_e2e_cli_audit_parquet_outputs[both|parquet_only]` bỏ qua do thiếu `pyarrow`).
- `pytest tests/preprocessing/test_exporter.py tests/preprocessing/test_pipeline.py tests/preprocessing/test_cli.py tests/preprocessing/test_pipeline_e2e.py tests/preprocessing/test_config.py -q -ra`: **`49 passed, 6 skipped`** (`55` thu thập).
- `pytest tests/preprocessing/ -q -ra`: **`236 passed, 6 skipped`** (`242` thu thập, `0 failed`, `0 xfailed`).
  - Phân bố 6 ca `skipped` (`pytest.importorskip`): `test_config.py:384` (`1`), `test_exporter.py:317` (`1`), `test_exporter.py:1249` (`1`), `test_pipeline.py:1204` (`1`), `test_pipeline_e2e.py:596` (`2`).
- `ruff check` & `ruff format --check`: `0` lỗi (`All checks passed!`, `26 files already formatted`).
- **Xác minh bổ sung trong `test_pipeline_e2e.py` (dữ liệu tổng hợp):**
  - Mốc baseline 10 bản ghi (`records_v1.jsonl` = `14413` bytes, SHA-256 `785537da99787e4d5d52b39aa5a6f05388553fe0079daa7b36c1b89cf3a7927f`, không BOM, không `\r`): `TOO_SHORT_ORIGINAL = 2`, `TOO_SHORT_EDITED = 0`.
  - Mốc đổi ngưỡng (`min_char_length=200`, `near_dup_verify_ratio=0.99`, đối chiếu `safe_config`): `TOO_SHORT_ORIGINAL = 7`, `TOO_SHORT_EDITED = 3`, `7` cụm (`near_clusters=0`, `exact_clusters=3`).
  - `test_audit_detects_invalid_types_and_inconsistent_clusters`: bắt đủ 3 ca đột biến đơn trường (`char_count_original="64"` -> `jsonschema.ValidationError`; `duplicate_cluster_size=3` -> `AssertionError("cluster_size_mismatch")`; `duplicate_match_type="near"` -> `AssertionError("cluster_type_mismatch")`).

### Giới hạn (Limitations)
- Môi trường `.venv/` gốc chưa cài `pyarrow` nên `6` ca kiểm thử cần `pyarrow` thực tế bị `skipped`; việc thực thi toàn bộ 6 ca Parquet và kiểm chứng chéo trên Linux cần thực hiện ở môi trường có cài `pyarrow>=16.0` (độc lập ngoài phiên kiểm thử cục bộ này).
- Vẫn **chưa** chạy trên dữ liệu VOV thật tại `vov_data_collector/data/` và chưa bắt đầu Giai đoạn 03.

### Kết luận (Conclusion)
Bộ kiểm thử E2E đã lấp đầy các khoảng trống về schema thô trên đĩa, nhất quán cụm, `TOO_SHORT` và đường dẫn riêng tư Windows; sẵn sàng cho lượt review cuối trước khi chạy thử (`trial` -> `official`) trên dữ liệu VOV thật.

---

## [EXP-2026-003] Nghiệm thu Chính thức Giai đoạn 02 trên Toàn bộ Kho Dữ liệu Cục bộ (`Official Run v1.1.0`)

- **Ngày thực hiện:** 2026-12-17 *(run UTC timestamp: `2026-12-16T19:23:03Z` `fresh` → `2026-12-16T19:24:30Z` `--from-interim`)*
- **Giai đoạn:** Giai đoạn 02 (`vov_data_preprocessing` — Đóng Phase 02)
- **Người thực hiện / Agent:** Người phụ trách vận hành CLI + Coding Agent đối chiếu thống kê
- **Git Commit:** `09ec826` (`fix(preprocessing): support DOCX w:altChunk MHTML/HTML extraction (v1.1.0)`)

### Phạm vi & Cấu hình Thực thi (`SafeConfigSnapshot`)
- **Chế độ chạy:** `Official` (`is_trial_run = false`, `manifest_completion_status = "official_complete"`, `limit = null`, `skip_sha256 = false`).
- **Bộ kiểm thử mã nguồn kèm theo trước chạy thật:** `259 passed, 6 skipped` trong `tests/preprocessing/` (`ruff check` và `ruff format --check` `0` lỗi).
- **Cấu hình áp dụng (`configs/preprocessing.example.yaml`):** `seed = 42`, `existing_category_enabled = false`, `min_char_length = 50`, `high_repetition_threshold = 0.30`, `high_non_vn_char_ratio_threshold = 0.15`, `strip_punctuation_for_near_dedup = true`, `shingle_size = 5`, `num_perm = 128`, `near_dup_lsh_threshold = 0.75`, `near_dup_verify_ratio = 0.85`, `export_jsonl = true`, `export_parquet = false`.

### Kết quả Dữ liệu Interim (`data/interim/`) & Processed (`data/processed/`)
| Sản phẩm đầu ra (git-ignored) | Phiên bản hợp đồng | Dung lượng (bytes) | Bản ghi / Trạng thái | Tính bất biến & Tái lập |
| --- | --- | ---: | --- | --- |
| `data/interim/records_interim.jsonl` | `INTERIM_SCHEMA_VERSION = "2.0.0"` | `85.594.992` (~`81,63 MiB`) | `2.611` dòng | Không đổi byte khi chạy `--from-interim` |
| `data/interim/records_interim.meta.json` | `EXTRACTION_LOGIC_VERSION = "1.1.0"` | `794` | `official_complete` (`record_count = 2.611`) | Vân tay nguồn/trích xuất ổn định; không đổi khi `--from-interim` |
| `data/processed/records_v1.jsonl` | `SCHEMA_VERSION = "1.0.0"` | `43.820.300` (~`41,79 MiB`) | `2.611` bản ghi (`0` mất dòng) | **Khớp tuyệt đối từng byte SHA-256** giữa `fresh` và `--from-interim` |
| `data/processed/preprocessing_summary.json` | `PIPELINE_VERSION = "0.1.0"` | `101` dòng JSON | `is_trial_run = false` | Kiểm định đầy đủ 3 artifact đầu ra |

### Kết quả Theo Phương thức (`modalities`), Cờ Chất lượng & Khử Trùng lặp
| Chỉ số | Giá trị thực tế | Ghi chú |
| --- | --- | --- |
| Tổng số bản ghi (`total_records`) | **`2.611`** | Khớp `100%` snapshot Giai đoạn 01 |
| `original` (DOCX ASR) | `2.605` `ok` / `6` `error` | **`2.605 / 2.605`** tồn tại, đạt SHA-256 và trích xuất thành công (`0` rỗng, `0` hỏng) |
| `edited` (DOCX biên tập) | `2.569` `ok` / `13` `unavailable` / `26` `error` / `3` `missing` | **`2.569 / 2.569`** tồn tại, đạt SHA-256 và trích xuất thành công (`0` rỗng, `0` hỏng) |
| `audio` (MP3) | `2.151` `ok` / `21` `error` / `439` `missing` | **`2.151 / 2.151`** tồn tại & đạt SHA-256 |
| Bản ghi có cờ (`flagged_records`) | `513` (`19,65%`) | Gồm `missing_audio` (`439`), `error_edited` (`26`), `error_audio` (`21`), `unavailable_edited` (`13`), `too_short_edited` (`12`), `too_short_original` (`11`), `error_original` (`6`), `missing_edited` (`3`), `high_non_vn_ratio_edited` (`2`), `high_non_vn_ratio_original` (`1`) |
| Bản ghi không có văn bản (`empty_or_unusable_records`) | **`0`** | `100%` bản ghi đều có ít nhất 1 transcript hợp lệ cho EDA & chia tập |
| Tổng cụm khử trùng lặp (`total_clusters`) | **`2.521` cụm** | `2.444` singleton + **`67` exact** + **`10` near** (`167` bản ghi thuộc cụm nhiều thành viên = `6,40%`) |
| Biểu đồ kích thước cụm (`cluster_size_histogram`) | `{"1": 2444, "2": 70, "3": 5, "4": 1, "8": 1}` | Tổng thành viên `= 2.611`, tổng cụm `= 2.521` |

### Quan sát & Giới hạn (Observations & Limitations)
- Việc phát hiện và nâng cấp `<w:altChunk>` MHTML/HTML (`v1.1.0`) qua bước `Trial 10` trước đó đã giúp tỷ lệ trích xuất thành công đạt **100% (`5.174 / 5.174` DOCX hợp lệ)** trên toàn kho mà không ghi nhận bất kỳ tệp hỏng cấu trúc ZIP/XML hay tệp rỗng ngoài ý muốn nào.
- Chạy `--from-interim` từ tầng `data/interim/` cho kết quả `records_v1.jsonl` khớp từng byte với lượt `fresh` (`clusters=2.521`, `flagged_records=513`) và giữ nguyên toàn bộ tệp cache.
- **Giới hạn ghi nhận khi bước sang Giai đoạn 03 (EDA):**
  1. Cần kiểm toán riêng `1` cụm kích thước `8` và `1` cụm kích thước `4` ở Giai đoạn 03 để xác nhận bản tin phát lại thật hay nối bắc cầu LSH trước khi khóa chia tập ở Giai đoạn 05.
  2. `existing_category_enabled = false` ở lượt này (nhãn danh mục cũ chưa được trích xuất); `6` test Parquet vẫn bỏ qua do `.venv` chưa cài `pyarrow` (`export_parquet = false`).

### Kết luận (Conclusion)
**Nghiệm thu đạt và chính thức hoàn tất Giai đoạn 02 (`vov_data_preprocessing`)**; kho dữ liệu đầu ra sạch (`data/interim/` & `data/processed/`) sẵn sàng làm đầu vào trực tiếp cho **Giai đoạn 03 — Phân tích Dữ liệu Khám phá (`vov_data_analysis`)**.

---

## [EXP-2026-004] Chạy EDA Chính thức Giai đoạn 03 trên Toàn bộ Kho Dữ liệu Cục bộ (`eda_v1`, kèm Hotfix Revision 01)

- **Ngày thực hiện:** 2026-12-20 *(run UTC timestamp: `2026-12-19T23:25:55.734017+00:00` → `2026-12-19T23:45:36.227293+00:00`; wall duration CLI: `1266.9s`)*
- **Giai đoạn:** Giai đoạn 03 (`vov_data_analysis` — Step 10B Official Local EDA Run + Hotfix Revision 01)
- **Người thực hiện / Agent:** Coding Agent + Kiểm định Tự động CLI / `nbclient` (offline, chờ con người rà soát Step 10C)
- **Git Branch & Commit:** `feat/phase-03-data-analysis` @ `dcf3f537c7a4abae85dffa6cfb5406fcb54cf255` *(working tree đang có Hotfix Revision 01 chưa commit trên đúng 2 tệp: `vov_data_analysis/report.py` SHA-256 `c35ef11c0f49b595355e87bf031570b1b1fdea8bdd5394f91795cce950229399`, `tests/analysis/test_visualization_and_report.py` SHA-256 `640ca39b5654e075760b6b22a16f09dbc0a2bc02eee9fbfcd59ccb0380cab641`)*

### Mục tiêu (Objective)
Thực thi một lượt EDA đầy đủ chính thức (`technical_status = complete`, 7 module hoạt động + 1 bản ghi tương thích `category_audit = skipped`) trên snapshot Phase 02 (`2.611` bản ghi, `EXP-2026-003`) với đủ 4 phương pháp phân tích đầu vào (`TF-IDF + Linear SVM`, `PhoBERT-base-v2`, `BamiBERT`, `Qwen3-8B`), kiểm định đủ 4 lớp qua `--report-only` sang đích phụ `artifacts/reports/eda_v1_report/`, thực thi 4 notebook trong RAM (`nbclient`) và kiểm tra tự động 8 biểu đồ PNG `300 DPI` để bàn giao cho Human Review (Step 10C).

### Phiên bản Dữ liệu, Cấu hình & Tài nguyên (100% offline khi xử lý VOV)
- **Đầu vào Phase 02 (bất biến trước/sau chạy, `is_trial_input = false`, `phase02_schema_version = "1.0.0"`, `phase02_from_interim = true`):**
  - `data/processed/preprocessing_summary.json`: SHA-256 `410590c0d54ed840357abda281e9959093d506e5c7ec84c5bd17512e052b108b`
  - `data/processed/records_v1.jsonl` (`2.611` bản ghi, `2.521` cụm, `77` cụm nhiều thành viên, `119` cặp nội cụm): SHA-256 `17261c7e9a44295d209d997b5131bb5f7991b8966ec8f96a359740b46d88dce3`
  - `data/interim/records_interim.meta.json`: SHA-256 `1f9887715aa51555895288d8a661c623811ee29d2e7893205711c5146453f111`
  - Tham số Phase 02 kế thừa: `existing_category_enabled = false`, `near_dup_lsh_threshold = 0.75`, `near_dup_verify_ratio = 0.85`, `shingle_size = 5`, `num_perm = 128`, `strip_punctuation_for_near_dedup = true`.
- **Cấu hình EDA:** `configs/analysis.example.yaml` + `configs/analysis.local.yaml` (git-ignored); `seed = 42`; `allow_network_download = false`; `config_snapshot_sha256 = e864fc50eab9131aa04ee2161840884e899bb7873c0c9b923c51a8b4a62d9560`; `comparison_thresholds = [256, 512, 1024, 2048, 4096]`, `overlap_tokens = 64`; `dedup_audit.inter_scan_mode = exact_full`, `review_lower_ratio = 0.75`; `topic_discovery.k_values = [6, 8, 10, 12, 14, 16]`, `stability_seeds = [42, 43, 44]`, `stability_matching = hungarian`; không dùng tệp stopwords/templates tùy chỉnh.
- **Môi trường & Gói chính:** Python `3.13.2` (`.venv/` gốc), `18` logical CPUs, `15.50 GB` RAM (chạy tuần tự, 1 luồng `OMP/OPENBLAS/MKL_NUM_THREADS=1`, không GPU), `transformers 4.57.6`, `tokenizers 0.22.2`, `pyvi 0.1.1`, `sentencepiece 0.2.3`, `huggingface-hub 0.36.2`, `mutagen 1.48.1` (`ffprobe` chưa cài trên `PATH`), `scikit-learn 1.10.0`, `scipy 1.18.1`, `pandas 2.3.3`, `numpy 2.5.5`, `matplotlib 3.11.2`, `nbclient 0.11.0`, `nbformat 5.11.1`, `ipykernel 7.4.0`.
- **Tokenizer cục bộ (chỉ tệp tokenizer, không trọng số, `auto_map=false`, `trust_remote_code=false`):**
  - `phobert_base_v2` (`vinai/phobert-base-v2`, tải thủ công & đối chiếu offline tại rev `5fa53c5412ff8eaa68ac485d9ed891a35441e83d`, `pyvi`, `M=256`): core digest `68486c91ad64764733767b61f3ca3ef1d7a100aa36d3e602e33a9234163b3104`.
  - `bamibert` (`Qualcomm-AI-Research/BamiBERT`, rev `57bc1340debbe4e348ec549047a763caebe4a977`, `word_segmentation="none"`, `M=2048`): core digest `46f48962f88fd30a91c9dfe445f0adab95a5b461131ba06e22ad4c5321578241`.
  - `qwen3_8b` (`Qwen/Qwen3-8B`, rev `b968826d9c46dd6066d109eabc6255188de91218`, `native_context=32768`, `reserved_output_tokens=64`, `enable_thinking=false`).

### Lệnh Tái lập Chính thức (Chế độ Offline)
```powershell
$env:HF_HUB_OFFLINE = "1"; $env:TRANSFORMERS_OFFLINE = "1"; $env:HF_HUB_DISABLE_TELEMETRY = "1"; $env:MPLBACKEND = "Agg"
$env:OMP_NUM_THREADS = "1"; $env:OPENBLAS_NUM_THREADS = "1"; $env:MKL_NUM_THREADS = "1"
.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --output-dir artifacts/reports/eda_v1
.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --report-only --from-artifacts artifacts/reports/eda_v1 --output-dir artifacts/reports/eda_v1_report
```

### Trạng thái Artifact & Kết quả Tổng hợp (Đã xác minh 4 lớp)
- **Run ID:** `run_20261219T232555Z_180e3037` | `technical_status = "complete"` | `review_status = "pending_human_review"` | `is_trial_input = false` | Cảnh báo: `["ffprobe_not_available_on_path"]`.
- **Gói artifact `artifacts/reports/eda_v1/` (`33` tệp, `4.853.094` bytes, `eda_manifest.json` SHA-256 `f7821279220ee745b38e5f55da14491622457db891cf57c4e006fdf441bfb0ab`):** `17` CSV công khai (`tables/`), `8` PNG `300 DPI` (`figures/`), `5` CSV nội bộ (`manual_review/`), `eda_summary.json`, `run_metadata.json`, `eda_report.md` (`21.725` bytes).
- **Kiểm tra dựng lại `--report-only` (`artifacts/reports/eda_v1_report/`):** exit `0` (`51.46s`), `33` tệp, `eda_manifest.json` SHA-256 `86fd1f873155a8a231ea04b399fdf0754673cabc99b9b69481fdf4ed345d071f`, `resource_fingerprints` khớp tuyệt đối `eda_v1/`.
- **Kiểm thử & notebook:** `pytest tests/preprocessing/ tests/analysis/` (trước hotfix, mặc định & `--import-mode=importlib`): `583 passed, 13 skipped, 0 failed`. Sau Hotfix Revision 01: `test_visualization_and_report.py` (`31 passed, 1 skipped`), `test_pipeline_and_cli.py` (`21 passed`), `test_notebook_hygiene.py` (`36 passed` trước & sau chạy RAM), `tests/analysis/` (`328 passed, 7 skipped, 0 failed`). Cả 4 notebook chạy sạch trong RAM (`nbclient`, `allow_errors=False`, `BUNDLE_READY=True`, `0` lỗi, SHA-256 tệp `.ipynb` bất biến).
- **Bảng tóm tắt chỉ số chính (7 module hoạt động `completed`; `category_audit` `skipped` / `excluded_by_project_scope`):**

| Nhánh / Module | Thời lượng (s) | Kết quả đo tổng hợp |
| --- | ---: | --- |
| `corpus_stats` | `0.0362` | `2.611` bản ghi / `2.521` cụm; `both_usable=2.563` (`2.110` có audio, `453` không audio), `original_only=42` (`35/7`), `edited_only=6` (`6/0`), `neither_usable=0`; `10/28` cờ hoạt động; hợp bất thường duy nhất `13` (`too_short=12`, `high_non_vn=2`) khớp `quality_anomaly_review.csv=13`; eligibility: `eda_usable=2.611`, `topic_discovery_clusters=2.512`, `paired_asr_robustness=2.563`, `audio_multimodal_candidates=2.151`, `gold_silver_pool_clusters=2.521`. |
| `transcript_stats` | `72.3737` | `cluster_rep/preferred` (`n=2.521`): ký tự `p50=2.059`, `p95=25.311`, `p99=42.600,4`, `max=90.362`; từ whitespace `p50=469`, `p95=5.838`, `max=20.670`; từ `pyvi` `p50=367`, `p95=4.647`, `max=16.366`; `outlier_record_count=226`. |
| `token_analysis` (**Gate 3: `pending` tại Step 10B — `20/12/2026`; đã `APPROVED` trong phạm vi token/chunking tại Step 10C.3 — `27/12/2026`**) | `206.1472` | `priority_models_exact_ready=true`, `encoder_comparison_aligned=true`, `gate3_ready_for_decision=true`. Trên `cluster_rep/preferred` (`n=2.521`, `n_zero=0`): **PhoBERT-base-v2** (`M=256, pyvi`): `total=2.727.411` content tokens, `p50=385`, `p95=4.868`, `max=17.240`, tràn `>256`: `1.383/2.521` (`54,86%`), `chunks`: `total=15.120`, `mean=5,9976`, `p50=2`, `p95=26`, `max=91`. **BamiBERT** (`M=2048, none`): `total=3.452.445` content tokens, `p50=496`, `p95=6.065`, `max=21.646`, tràn `>2048`: `566/2.521` (`22,45%`), `chunks`: `total=3.539`, `mean=1,4038`, `p50=1`, `p95=4`, `max=11`. **TF-IDF** (`U+G`, `n=2.521`): `U=3.302.749`, `G=3.300.229`, `F=6.602.978`, `n_zero_feature_docs=1` (`0,04%`). **Qwen3-8B** (`H=32768, A=64, enable_thinking=false`): `raw` `p50=552`, `p95=6.671`, `max=23.835`; `zero_shot_proxy_v1` `oh=53`, `max=23.888`, `0/2.521` tràn (`headroom_min=8.816`); `few_shot_proxy_v1` `oh=110`, `max=23.945`, `0/2.521` tràn (`headroom_min=8.759`). Estimator `disabled_in_config`. |
| `audio_stats` | `27.4468` | `E=2.151`, `S=2.063` (`95,91%`), lỗi `88` (`m4a: 86 mutagen_missing_info`, `mp3: 2 mutagen_corrupt_header`), `missing_or_ineligible=460`, `fallback_ffprobe=0`, `invalid_duration=0`; thời lượng `p50=197,56s`, `p95=1.766,16s`, `max=7.051,91s`; `WPM` (`n=2.057`) `p50=196,97`; tương quan (`n=2.057`): `char` Pearson `r=0,9611` / Spearman `ρ=0,9736`, `word` Pearson `r=0,9618` / Spearman `ρ=0,9741` (`p=0.0`); `outlier_count=250`, `long_sparse_review=14`. |
| `dedup_audit` (**Gate 2: `pending` tại Step 10B — `20/12/2026`; đã `APPROVED` có ràng buộc tại Step 10C.2 — `22/12/2026`**) | `752.5760` | `tau_verify=0.85`, `lsh=0.75`, `lower=0.75`; `77` cụm nhiều thành viên, `119` cặp nội cụm, **`1` cụm nghi chaining**, `14` cụm bắt buộc (`56` cặp) + `15` cặp `exact` size-2 (`71` dòng `dedup_mandatory_clusters.csv`). Quét liên cụm `exact_full` (`coverage=100%`, `2.532` biến thể / `2.521` cụm): `3.204.234` cặp lý thuyết, cắt nhánh Indel `2.556.553`, thực tính `647.681`, dải `[0.75, 0.85)` = **`11` cặp** (`11/11` trong mẫu), nghi bỏ sót `>=0.85` = **`4` cặp** (`4/4` trong mẫu). |
| `asr_analysis` (`RQ5`, rà soát độc lập) | `2.3638` | `P=2.563` cặp (`is_screening_signal_only=true`); 5 tầng CER proxy: `clean_or_near_exact=2.228` (`86,93%`), `minor_asr_or_edits=211` (`8,23%`), `moderate_divergence=78` (`3,04%`), `heavy_divergence=20` (`0,78%`), `extreme_or_rewrite=26` (`1,01%`); cực đoan độ dài `10` (`<0.5`: `1`, `>2.0`: `9`, cả 10 giao với `extreme_or_rewrite`); `cer_proxy`: `p50=0,0`, `p90=0,0382`, `p95=0,0976`, `p99=0,4903`, `max=29.205,0`; `wer_proxy`: `p50=0,0`, `p95=0,1884`, `max=6.735,0`; hiệu median `original - edited` cho lặp từ và non-VN đều `0,0`; `template_candidate_count=0`; `asr_divergence_samples.csv=80` dòng. |
| `topic_discovery` (**Gate 4 `pending`**) | `84.0394` | `2.521` cụm vào, **`2.512` dùng**, `9` loại (`below_min_char_length=9`, `empty_after_template_removal=0`, `no_usable_text=0`), `zero_vector_count=0`, `n_fit=2.512`, `K=[6,8,10,12,14,16]` (`0` K skip), `taxonomy_frozen=false`. K-Means Silhouette (`-0.0023`..`0.0062`), Stability Hungarian (`0.4438`..`0.5445`). NMF Frobenius (`45.2339`..`43.8057`), Stability (`0.6383`..`1.0000`, `1.0` ở `K=6,8`). Nối 5 khóa 1–1 (`topic_top_keywords.csv` ↔ `manual_review/topic_representatives.csv` `keyword`): **`1.980/1.980` khớp**, `660` dòng `representative`. |

### Hạn chế tại thời điểm chạy Step 10B (`20/12/2026` — Lưu giữ lịch sử)
1. `review_status = "pending_human_review"` *(bất biến trong bộ artifact EDA gốc)*; **tại thời điểm chạy Step 10B (`20/12/2026`)**, Decision Gates 2, 3, 4 đều ở trạng thái `pending` (**Gate 1 = `N/A`**). Sau đó, **Gate 2** được cập nhật tại Step 10C.2 (`22/12/2026`) và **Gate 3** được cập nhật tại Step 10C.3 (`27/12/2026`) ở các mục bên dưới.
2. `ffprobe` chưa cài trên `PATH`, khiến `86` tệp `.m4a` (`mutagen_missing_info`) và `2` tệp `.mp3` (`mutagen_corrupt_header`) chưa có cơ chế fallback đọc metadata.
3. Kiểm tra 8 biểu đồ PNG hiện mới dừng ở mức **tự động bằng máy** (chữ ký PNG, kích thước, `300 DPI`, SHA-256, phương sai pixel, metadata an toàn); **chưa mở xem bằng mắt người** để đánh giá thẩm mỹ/cắt nhãn tiếng Việt.
4. `Hotfix Revision 01` đang ở trạng thái working tree chưa commit (cần người dùng rà soát diff `vov_data_analysis/report.py` và `tests/analysis/test_visualization_and_report.py` trước khi commit); `ruff format --check` toàn repo còn 1 cảnh báo định dạng có từ trước trong khối mã Markdown của `vov_data_analysis/docs/architecture.md` (59 tệp Python đã chuẩn).
5. **Conceptual leakage:** Khám phá chủ đề trên toàn bộ `2.512` cụm chỉ dùng tham khảo vĩ mô khi thiết kế taxonomy Phase 04; không chuyển cụm/từ khóa thành nhãn hay đặc trưng cho Phase 05–07. Số đếm token và proxy Qwen3-8B chưa phản ánh F1, độ chính xác hay độ trễ suy luận CPU; `CER/WER proxy` chỉ là tín hiệu sàng lọc, không phải accuracy của engine ASR.

### Kết luận tại thời điểm chạy Step 10B (`20/12/2026` — Lưu giữ lịch sử)
**Đạt toàn bộ tiêu chí kỹ thuật Step 10B** (`technical_status = "complete"`, kiểm định 4 lớp `--report-only` đạt, 4 notebook chạy sạch trong RAM, 8 PNG hợp lệ bằng máy). Tại thời điểm `20/12/2026`: **dừng chờ chủ dự án nghiệm thu Hotfix Revision 01 và tiến hành Human Review (Step 10C)**; chưa chốt Gates 2–4 và chưa chuyển sang Phase 04.

### Cập nhật Decision Gate 2 — Step 10C.2 *(Chủ dự án duyệt & kiểm chứng độc lập: `2026-12-22`; Revision 01: `2026-12-22`)*

**Lịch sử & trạng thái Decision Gates (`A`: tại thời điểm chạy Step 10B vs `B`: sau Human Review Step 10C.2 vs `C`: sau Step 10C.3):**

| Decision Gate | A. Tại Step 10B (`20/12/2026`) | B. Sau Step 10C.2 (`22/12/2026`) | C. Sau Step 10C.3 (`27/12/2026`) | Ghi chú |
| --- | --- | --- | --- | --- |
| **Gate 1** (`existing_category`) | `N/A — excluded_by_project_scope` | `N/A — excluded_by_project_scope` | `N/A — excluded_by_project_scope` | Không khảo sát nhãn cũ |
| **Gate 2** (`dedup_audit`) | `PENDING` | **`APPROVED với ràng buộc bắt buộc tại Phase 05`** | **`APPROVED với ràng buộc bắt buộc tại Phase 05`** | `Ready for Step 10C.3 = YES` |
| **Gate 3** (`token_analysis`) | `PENDING` | `PENDING` | **`APPROVED trong phạm vi chiến lược token và chunking`** | `2` mục `OPEN` của `D18b` theo dõi tại Phase 06; `Ready for Step 10C.4 = YES` |
| **Gate 4** (`topic_discovery`) | `PENDING` | `PENDING` | `PENDING` | Chờ Step 10C.5 |

**Phân biệt bắt buộc 3 lớp trạng thái (không ghi đè lẫn nhau):**
1. *Immutable EDA artifact status:* `review_status = pending_human_review` giữ nguyên trong `eda_manifest.json`, `eda_summary.json` và `eda_report.md`.
2. *Human Review decision status:* `Gate 1 = N/A`, `Gate 2 = APPROVED với ràng buộc bắt buộc tại Phase 05`, `Gate 3 = APPROVED trong phạm vi chiến lược token và chunking` *(kèm 2 mục `OPEN` tại Phase 06)*, `Gate 4 = PENDING` (`Taxonomy Frozen = FALSE`, `Phase 03 = IN PROGRESS`, `Ready for Step 10C.4 = YES`).
3. *Implementation status của Phase 05–08:* `PENDING / NOT YET IMPLEMENTED` (chưa xây dựng `split_group_id`, chưa huấn luyện mô hình, chưa chạy inference/benchmark).

- **Phân tách mốc ngày:** Chạy EDA chính thức `2026-12-20` (UTC `2026-12-19T23:25:55Z` → `23:45:36Z`, `run_id = run_20261219T232555Z_180e3037`); chủ dự án duyệt 5 quyết định kỹ thuật **D09–D13** ngày `2026-12-22`; kiểm chứng độc lập & mô phỏng `split_group_id` trong RAM ngày `2026-12-22`.
- **Nguồn & fingerprint khóa phiên:** `eda_manifest.json` (`f7821279...41bfb0ab`, `33/33` artifact khớp), `dedup_mandatory_clusters.csv` (`1bf8a93a...b6f1478`), `dedup_intercluster_review.csv` (`ce4cebc4...401547`), `records_v1.jsonl` (`17261c7e...88dce3`, `2.611` bản ghi / `2.521` cụm), `preprocessing_summary.json` (`410590c0...2b108b`), phiếu `VOV_10C2_quyet_dinh_rev01.json` (`195645bf...688af2d`, đọc tại chỗ, không chép vào repo), chuỗi 86 quyết định chuẩn hóa SHA-256 `44840296e89795d23e7cee86666575260e3d20333ade242a78629cdb717ee799`.
- **Tổng hợp 86/86 quyết định (`HUMAN-REVIEWED`, `0` lỗi đối chiếu JSONL):** Nội cụm `71/71` `SAME` (`8` `SAME/EDIT`: `N01, N08, N13, N16, N39, N44, N55, N64`; `63` `SAME/IDENTICAL`; `29/77` cụm nhiều thành viên đã xem, `48` ngoài mẫu; `56` cùng hash / `15` khác hash; `7` cặp `IDENTICAL` khác chuỗi chuẩn hóa; tam giác nối dây chuyền `N01/N55/N64` cả `3/3` `SAME/EDIT`). Liên cụm `15/15` (`4/4` dải `>=0,85` `SAME/EDIT` gồm `L04` đã sửa thành `SAME/EDIT`; `11/11` dải `[0,75, 0,85)` gồm `10` `SAME/EDIT` + `L10` `PARTIAL/SEGMENT`). Tổng: `85` `SAME` + `1` `PARTIAL`.
- **Quyết định D09–D13 (`APPROVED` ngày `2026-12-22`; D11–D12 bổ sung hướng chia tập ban đầu, không sửa hồi tố tài liệu thiết kế cũ):** **D09** giữ LSH `0,75` & Indel `0,85` (tách biệt cận dưới kiểm toán `0,75`); **D10** giữ nguyên Phase 02, EDA và cụm chaining đã duyệt; **D11** Phase 05 bắt buộc tạo `split_group_id` bằng nối `14` cặp `SAME` liên cụm; **D12** giữ `L10` là `PARTIAL/SEGMENT`, bắt buộc cùng tập, ưu tiên `A`, giữ `B` truy vết; **D13** quy tắc chọn đại diện 5 bước cố định, `L04` ưu tiên `B`, giữ cả hai nguồn.
- **Mô phỏng `split_group_id` trong RAM (`DERIVED`):** Gốc `2.521` nhóm (`{1:2444,2:70,3:5,4:1,8:1}`) → chỉ `14` `SAME` `2.507` nhóm (`28` cụm / `29` rec, `L10` còn tách) → `14` `SAME` + `L10` **`2.506` nhóm** (`30` cụm phân biệt / `31` rec; `{1:2415,2:83,3:6,4:1,8:1}`). Cả `6/6` kiểm tra bất biến (bao gồm `L07/N50` thành nhóm cỡ `3`, hoán vị/đảo chiều/trùng cạnh, và 2 phép thử âm cố ý) đạt **`PASS`**.
- **Vệ sinh tĩnh notebook & giới hạn:** `pytest tests/analysis/test_notebook_hygiene.py -k "not execute"`: `35 passed, 1 deselected` (`4` notebook `outputs=[]`, `execution_count=null`, `attachments=0`; không thực thi lại notebook). Giới hạn: không suy ra precision `100%`/recall toàn kho từ `14/15`, chưa quy lỗi LSH khi chưa có bằng chứng, `5` cặp `SAME` có `UB_Indel < 0,85`, còn `48` cụm nhiều thành viên ngoài mẫu và các cặp `< 0,75`.
- **Trạng thái nghiệm thu:** **Decision Gate 2 = `APPROVED với ràng buộc bắt buộc tại Phase 05`** (`Ready for Step 10C.3 = YES`; `Gate 1 = N/A`, `Gate 3/4 = PENDING`, `Phase 03 = IN PROGRESS`, `Taxonomy Frozen = FALSE`, `manifest.review_status = pending_human_review` giữ nguyên). Báo cáo chi tiết: [`../vov_data_analysis/reports/step_10c2_deduplication_review.md`](../vov_data_analysis/reports/step_10c2_deduplication_review.md).

### Cập nhật Decision Gate 3 — Step 10C.3 *(Chủ dự án duyệt & kiểm chứng độc lập: `2026-12-27`)*

- **Phân tách mốc ngày:** Chạy EDA chính thức `2026-12-20` (UTC `2026-12-19T23:25:55Z` → `23:45:36Z`, `run_id = run_20261219T232555Z_180e3037`); chủ dự án xác nhận chiến lược encoder, phương án đánh giá và Decision Log **D14–D19** ngày `2026-12-27`; kiểm chứng độc lập 5 CSV, 2 PNG, công thức chunking và 12 điều kiện biên trong RAM ngày `2026-12-27`.
- **Nguồn & đối soát toàn vẹn (`artifacts/reports/eda_v1/`):** `eda_manifest.json` SHA-256 `f7821279...41bfb0ab` (`33/33` artifact khớp bytes & SHA-256); `is_trial_input = false`; `technical_status = complete`; `review_status = pending_human_review` *(bất biến trong artifact gốc)*; `run_metadata.json` không có `technical_status`/`review_status` cấp top-level; 3 cờ Gate 3 trong `eda_summary.json` đều `True` (`priority_models_exact_ready`, `encoder_comparison_aligned`, `gate3_ready_for_decision`); `lightweight_whitespace_1_5x` `skipped` (`disabled_in_config`).
- **Tóm tắt số liệu xác minh (`cluster_rep/preferred`, `N = 2.521`, `0` zero-content — phân biệt với `2.506` nhóm `split_group_id` trước lọc của Gate 2):**
  - `transcript_lengths.csv` (`15` dòng): ký tự `P50/P95/Max = 2.059 / 25.311 / 90.362`, khoảng trắng `469 / 5.838 / 20.670`, `PyVi` `367 / 4.647 / 16.366`. Hình 03 dùng `record` (`2.605` `original`, `2.569` `edited` trên `2.611`).
  - `token_lengths.csv` (`20` dòng) & `token_overflow.csv` (`60` dòng, `0` dòng `deployment_cap`): **PhoBERT-base-v2** (`M=256, S=2, B=254, O=64, pyvi`) $\sum C = 2.727.411$, $\sum L = 2.732.453$, `L P50/P95/Max = 385 / 4.868 / 17.240`, tràn `1.383/2.521` (`54,86%`), `K = 15.120` đoạn (`P95/Max = 26 / 91`), tổng trước padding `[DERIVED]` = `3.563.987`. **BamiBERT** (`M=2048, S=2, B=2046, O=64, none`) $\sum C = 3.452.445$, $\sum L = 3.457.487$, `L P50/P95/Max = 496 / 6.065 / 21.646`, tràn `566/2.521` (`22,45%`), vừa 1 đoạn `77,55%` (`+32,41 pp`), `K = 3.539` đoạn (`-76,59%`, `4,27×`, `P95/Max = 4 / 11`), tổng trước padding `[DERIVED]` = `3.524.675`; dòng `comparison` vượt `1.024`: `929`, vượt `512`: `1.251` *(không có chunk count toàn kho cho hai cap này)*. Đã kiểm chứng `12/12` biên `estimate_chunk_count` trong RAM (`C = 0/254/255/444/445/17238` và `0/2046/2047/4028/4029/21644`).
  - `tfidf_ngrams.csv` (`20` dòng): `U = 3.302.749`, `G = 3.300.229`, `U+G = 6.602.978`, `n_zero_feature_docs = 1` (`0,04%`), `vocab_or_idf_fitted = False`.
  - `qwen_prompt_budget.csv` (`15` dòng, `enable_thinking = False`, `H = 32.768`, `A = 64`): `raw max = 23.835`, `zero_shot_proxy_v1 max = 23.888` (dư tối thiểu `8.816`), `few_shot_proxy_v1 max = 23.945` (dư tối thiểu `8.759`), cả hai proxy tràn `0/2.521`.
- **Decision Log D14–D19 (tóm tắt):** **D14** dùng `2.521` đại diện `cluster_rep/preferred`, áp dụng `split_group_id` trước chunking, không giao nhóm Val/Test (kể cả Silver Train & few-shot); **D15** PhoBERT `256/2/254/64/190` + Head Truncation đối chứng (`O=0/32` tùy chọn); **D16** BamiBERT thô `2048/2/2046/64/1982` + Dynamic Padding/gom batch theo độ dài, kế hoạch so sánh cap `1.024` trên CPU (`512` nếu cần), chưa chọn production; **D17** 1 quyết định/tài liệu, đơn nhãn mean logits vs trọng số theo token nội dung mới (tổng trọng số = `C`), ưu tiên loss cấp tài liệu; **D18a** TF-IDF + Linear SVM toàn văn `U+G`, chỉ fit trên `Train`, kiểm tra `n_zero_feature_docs=1` và vector rỗng sau fit; **D18b** hướng đối chứng Qwen3-8B GPU riêng (không chạy CPU VOV, không phải duyệt Teacher hay truyền dữ liệu); **D19** `Gold Val` chọn cấu hình, `Gold Test` giữ kín, đánh giá F1 theo nhóm độ dài + latency CPU P50/P95/throughput/peak RAM (ghi riêng runtime Qwen GPU, không xếp hạng chéo CPU vs GPU).
- **2 hạng mục `OPEN` thuộc Phase 06 (gắn với `D18b`):** **(1)** Chủ dự án và đơn vị quản lý dữ liệu xác nhận hạ tầng GPU & phạm vi dữ liệu trước khi chuyển dữ liệu VOV thật ra ngoài nội bộ (chưa xác nhận thì không chuyển dữ liệu thật). **(2)** Khi có codebook/ví dụ/prompt thật, đếm lại bằng đúng `chat_template`, `H` hiệu lực và `A` phù hợp; phương án giảm ví dụ rồi ghi `overflow` là `[PROPOSED]`, chưa phê duyệt.
- **Trạng thái nghiệm thu:** **Decision Gate 3 = `APPROVED trong phạm vi chiến lược token và chunking`** (`Ready for Step 10C.4 = YES`; `Gate 1 = N/A`, `Gate 2 = APPROVED với ràng buộc bắt buộc tại Phase 05`, `Gate 4 = PENDING`, `Phase 03 = IN PROGRESS`, `Taxonomy Frozen = FALSE`, `manifest.review_status = pending_human_review` giữ nguyên). Báo cáo chi tiết: [`../vov_data_analysis/reports/step_10c3_token_chunking_review.md`](../vov_data_analysis/reports/step_10c3_token_chunking_review.md).

### Cập nhật Rà soát ASR & Audio — Step 10C.4 *(Rà soát cục bộ: `2026-12-28`; Revision 01: `2026-12-28` — Trình nghiệm thu, không tạo Gate mới)*

- **Phân tách mốc ngày & Git baseline:** Chạy EDA chính thức `2026-12-20` (`run_id = run_20261219T232555Z_180e3037`, `dcf3f53` kèm `Hotfix Revision 01` chưa commit); đối chiếu phiếu `VOV_10C4_review_rev01.json` và kiểm chứng toàn văn cấu trúc cục bộ trong RAM ngày `2026-12-28` (`af4703f`).
- **Nguồn & toàn vẹn khóa phiên:** `eda_manifest.json` (`f7821279...41bfb0ab`, `33/33` artifact khớp), `records_v1.jsonl` (`17261c7e...88dce3`, `2.611` bản ghi), `manual_review/asr_divergence_samples.csv` (`ba8d53fa...29dd6fa` = `sig`), phiếu `VOV_10C4_review_rev01.json` (`df27f619...15808c7`, đọc từ tệp đính kèm, không lưu vào Git). Ghép theo `row_no` (`record_id` tăng dần trước khi lọc): `80 S` + `14 A`, giao rỗng (`S ∩ A = ∅`).
- **Tổng hợp 94 mẫu (Rev01, giữ tách biệt vòng 1 tái dựng và 12 chỉnh sửa vòng 2 có hỗ trợ AI):**
  - `80 S` (`kind`: `MIX 52, SAME 15, EDIT 11, LEX 1, BAD_REF 1`; `impact`: `LOW 75 [93,75%], HIGH 1 [S17], UNKNOWN 4 [S09, S12, S39, S75]`; `evidence`: `EXCERPT 51, FULL 22, SOUND_PART 4, SOUND_FULL 3`; `action`: `ORIGINAL 78, EDITED 2 [S35, S55]`). Không ngoại suy `75/80` ra toàn kho do lấy mẫu phân tầng dư ở `CER >= 50%` (`20/80` vs `26/2.563`), và **không** gọi `75` `LOW` là `75` cặp Gold đã xác nhận.
  - `14 A` (`CUT / SOUND_PART / LOW / ORIGINAL`, thống kê tách biệt; `8 m4a, 5 mp3, 1 wav`; trung vị `WPM 58,01` vs `196,97`, `CPS 4,20` vs `14,35`, `dur 1.052,73s`; `14/14` có `original == edited` trong Phase 02; `A14` kích hoạt qua `WPM`; `A12` gắn cờ `high_non_vn_ratio`). Chủ dự án xác nhận giữ ưu tiên `Original` cho cả `14` ca dựa trên quan sát nghe trực tiếp (cuộc họp/hội nghị có tiếng ồn hoặc tiếng nước ngoài).
- **Toàn kho cặp transcript, mẫu số & độ nhạy `S17`:** `2.563` cặp (`2.473` cụm) → `2.153` giống hệt + `410` khác → `409` khác loại `S17` (`123/409 = 30,07%` có `CER >= 10%`) → **`405` ứng viên khác nhau sau tách thêm `4` `UNKNOWN` (`4/4` thuộc `409`)**; số cặp đủ điều kiện `Gold` và `Gold Test` thực tế **chưa xác định**. Xác minh `S17 = C05` (`29.205` vs `1` ký tự) đạt cực đại đồng thời trên `CER/WER/O/E` (`checkInfo.same_maximum = true`). Trung bình theo `N = 2.563 / 2.562 / 409`: `CER` `1.141,89% / 2,41% / 15,08%`, `WER` `266,32% / 3,54% / 22,19%`, `O/E` `12,4056 / 1,0111 / 1,0696`. `template_candidate_count = 0` (`3%`, `160` ký tự biên). Audio: `2.151` eligible / `2.063` thành công / `2.057` có `WPM/CPS` / `88` lỗi (`86 m4a, 2 mp3`, chưa có `ffprobe`) / `250` ngoại lệ (`189` chỉ dài, `14` dài & thưa).
- **Đối chiếu cấu trúc toàn văn cục bộ trong RAM *(không đưa văn bản thô ra dịch vụ AI ngoài; không phải đọc hiểu ngữ nghĩa mới)*:** `S74` giống hệt `100%` toàn văn (`26.741` ký tự); `S54` có `Counter(O)==Counter(E)` (chỉ chứng minh cùng tần suất ký tự) kèm bằng chứng vị trí `Indel.opcodes` (`3` khối khớp lớn + dịch chuyển/đảo khối); `8` ca hợp lệ `O/E > 2,0` có `E/O = 13,80%–47,61%` (mức giảm độ dài tương đối `52,39%–86,20%`; riêng `S66/S71`: `E/O = 23,12%–26,30%`, giảm `73,70%–76,88%`); **`S12`** là chuỗi con đuôi liên tiếp chính xác (`o_raw.find(e_raw) = 2.943`, `E/O = 41,16%`, giảm `58,84%`); **`S39/S75`** giảm `62,67% / 86,20%`, không liên tiếp (`O_span [62,7%..100%]` / `[69,6%..99,8%]`); **`S09`** có mức độ khác biệt cấu trúc lớn nhất & ưu tiên kiểm chứng ngữ nghĩa cao nhất trong nhóm `UNKNOWN` (`0` khối `>= 30ch`); cả `4` ca `UNKNOWN` giữ nguyên và tách khỏi đánh giá Gold theo cặp.
- **Decision Log `D20–D26` (tóm tắt trạng thái chuẩn hóa):** **`INHERITED — APPROVED`:** baseline `TF-IDF` word unigram+bigram + `Linear SVM` kế thừa từ **`D18a`** trong **D23**. **`USER-CONFIRMED` / `SUBMITTED FOR SIGN-OFF`:** **D20** tách `S17` (`BAD_REF`) khỏi đánh giá cần đủ hai bản; **D21** giữ cả hai bản, ưu tiên `Original` triển khai & `14` ca `A` (chưa triển khai `D05`); **D24** giữ nguyên kết quả review `14` audio (phân biệt với QC Phase 05 đề xuất). **`VERIFIED OBSERVATION` / `PROPOSED — DEFERRED`:** **D26** chưa có template đạt ngưỡng, đề xuất xem lại ở Step 10C.5. **`PROPOSED — PENDING APPROVAL`:** **D22** đề xuất `ΔMacro-F1 (pp) = 100 × (Macro-F1_Edited − Macro-F1_Original)` & `Flip Rate` cho Phase 08 (không fit Val/Test, tách `UNKNOWN`); **D23** `Character N-gram` bổ sung; **D25** `ffprobe` tùy chọn trên `88` tệp lỗi (không bắt buộc để khép lại Step 10C.4, không khẳng định giải thích mọi lỗi).
- **Trạng thái trình nghiệm thu:** **Step 10C.4 hoàn tất Revision 01, đủ điều kiện trình chủ dự án & Tech Lead nghiệm thu** (không tạo Gate mới; `Gate 1 = N/A`, `Gate 2 = APPROVED với ràng buộc Phase 05`, `Gate 3 = APPROVED trong phạm vi token/chunking`, `Gate 4 = PENDING`, `Phase 03 = IN PROGRESS`, `Taxonomy Frozen = FALSE`, `manifest.review_status = pending_human_review` bất biến). Báo cáo chi tiết: [`../vov_data_analysis/reports/step_10c4_asr_audio_review.md`](../vov_data_analysis/reports/step_10c4_asr_audio_review.md).

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
