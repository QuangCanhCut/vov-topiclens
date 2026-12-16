# Nhật ký Thực nghiệm (Experiment Log) — VOV-TopicLens

**Trạng thái:** Đang cập nhật — Đã **hoàn tất Giai đoạn 02** trên toàn bộ kho dữ liệu cục bộ (`EXP-2026-003`: `2.611` bản ghi, `Official Run v1.1.0`); **chưa** chạy phân tích EDA Giai đoạn 03 hoặc huấn luyện mô hình.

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

[Quay lại README gốc của VOV-TopicLens](../README.md)
