# VOV Data Preprocessing (`vov_data_preprocessing`)

**Trạng thái:** **Hoàn tất** — Đã chốt mã nguồn, kiểm thử tổng hợp (`259 passed, 6 skipped`), sửa hỗ trợ `<w:altChunk>` MHTML/HTML (`v1.1.0`) và nghiệm thu chính thức (`Official Run`) toàn bộ **2.611 bản ghi** cục bộ (tái lập từng byte `fresh` ↔ `--from-interim`) — Giai đoạn 02 của [VOV-TopicLens](../README.md)

---

## 1. Tổng quan & Hiện trạng

`vov_data_preprocessing` chịu trách nhiệm chuyển đổi dữ liệu thô trong `vov_data_collector/data/` (truy cập **chỉ đọc tuyệt đối**) thành các bản ghi JSONL (và tùy chọn Parquet về sau) đã kiểm định, chuẩn hóa tiếng Việt, khử trùng lặp và đúng schema tại `data/interim/` và `data/processed/`.

- **Hiện trạng đầu vào (Giai đoạn 01 — Hoàn tất):** Kho dữ liệu thô cục bộ hiện có **2.611 bản ghi** (`2.605` tệp `original` DOCX, `2.569` tệp `edited` DOCX, `2.151` tệp `audio`), kèm `state.sqlite3` và `manifest.jsonl` (mỗi dòng gồm `local_key`, `title`, `visible_cells` và `files` chứa `path`, `bytes`, `sha256`, `status`, `note`).
- **Hiện trạng Giai đoạn 02 (Hoàn tất — Mã nguồn, Kiểm thử Tổng hợp & Nghiệm thu Chính thức):**
  - **Đã triển khai & kiểm chứng trên dữ liệu tổng hợp:** Môi trường `.venv/` tại gốc dự án (`requirements.txt` cho luồng JSONL tối thiểu; `pyarrow>=16.0` tùy chọn cho Parquet), [`configs/preprocessing.example.yaml`](../configs/preprocessing.example.yaml), [`__init__.py`](__init__.py) (lazy re-export theo PEP 562), [`config.py`](config.py), [`schemas.py`](schemas.py) (`INTERIM_SCHEMA_VERSION = "2.0.0"`, `EXTRACTION_LOGIC_VERSION = "1.1.0"`, `PIPELINE_VERSION = "0.1.0"`), [`schemas/preprocessed_record.schema.json`](../schemas/preprocessed_record.schema.json), 6 module xử lý [`io_manifest.py`](io_manifest.py), [`docx_extractor.py`](docx_extractor.py), [`normalizer.py`](normalizer.py), [`quality.py`](quality.py), [`deduplicator.py`](deduplicator.py), [`exporter.py`](exporter.py), bộ điều phối [`pipeline.py`](pipeline.py), CLI [`scripts/run_preprocessing.py`](../scripts/run_preprocessing.py), fixture tổng hợp [`tests/fixtures/synthetic/manifest_sample.jsonl`](../tests/fixtures/synthetic/manifest_sample.jsonl) và đầy đủ bộ kiểm thử Bước 1–8 (`259 passed, 6 skipped` trong `.venv` tối thiểu).
  - **Cài đặt tối thiểu vs. Parquet tùy chọn:** Môi trường mặc định chỉ cần [`requirements.txt`](requirements.txt) (+ [`requirements-dev.txt`](../requirements-dev.txt) để chạy test/lint) để xuất JSONL; chỉ cài thêm `pyarrow>=16.0` nếu bật `--export-parquet` hoặc `output.export_parquet: true`.
  - **Đã hoàn tất nghiệm thu thực tế (`Official Run`):** Đã chạy kiểm chứng theo nấc `Trial 10` → `Trial 100` → `Official Full (2.611 bản ghi)` và xác minh `--from-interim` khớp tuyệt đối từng byte SHA-256 (chi tiết số liệu tại Mục 7 bên dưới và [`EXP-2026-003`](../research/experiment_log.md#exp-2026-003-nghi%E1%BB%87m-thu-ch%C3%ADnh-th%E1%BB%A9c-giai-%C4%91o%E1%BA%A1n-02-tr%C3%AAn-to%C3%A0n-b%E1%BB%99-kho-d%E1%BB%AF-li%E1%BB%87u-c%E1%BB%A5c-b%E1%BB%99-official-run-v110)).
- **Vai trò chiến lược trong pipeline:**
  1. Cung cấp dữ liệu sạch cùng thống kê thiếu/lỗi làm đầu vào trực tiếp cho **Giai đoạn 03 (EDA)** nhằm tạo bằng chứng thực nghiệm chốt Taxonomy v1.0 ở **Giai đoạn 04**.
  2. Sinh trường `duplicate_cluster_id` tất định và gắn chặt cặp transcript `original` ↔ `edited` theo `local_key`, bảo đảm **Giai đoạn 05** chia tập `Gold Train/Val/Test` và `Unlabeled Pool` không bị rò rỉ dữ liệu.

### Luồng dữ liệu dự kiến

Giữ nguyên 100% tệp `.docx` gốc (không chuyển sang các tệp `.txt` rời) và xử lý theo luồng:

```text
vov_data_collector/data/          (Chỉ đọc — giữ nguyên .docx gốc, audio, state.sqlite3, manifest.jsonl)
        │
        ▼  Trích xuất DOCX + kiểm định SHA-256 / phát hiện rỗng-hỏng + chuẩn hóa cơ bản
data/interim/                     (JSONL trung gian cục bộ, git-ignored; chạy thử tách vào data/interim/trial/)
        │
        ▼  Chuẩn hóa NFC + căn chỉnh original/edited + chỉ số chất lượng + duplicate_cluster_id
data/processed/                   (JSONL chuẩn + báo cáo tổng hợp; chạy thử tách vào data/processed/trial/)
```

### Quy ước làm việc, Thứ tự ưu tiên Cấu hình & Kiểm thử

- **Thư mục làm việc:** Luôn đứng tại thư mục gốc `VOV-TopicLens/` khi chạy code, CLI điều phối, `pytest`, `ruff` và toàn bộ lệnh Git (theo [`AGENTS.md`](../AGENTS.md)).
- **Môi trường ảo:** Dùng `.venv/` tại gốc `VOV-TopicLens/.venv/` (tách biệt hoàn toàn khỏi `vov_data_collector/.venv/`).
- **Thứ tự ưu tiên cấu hình (`config.py`):** `Cờ CLI > configs/preprocessing.local.yaml (hoặc --local-config) > configs/preprocessing.example.yaml`.
- **Sinh lại JSON Schema (Draft 2020-12) không phát sinh `RuntimeWarning`:**

```powershell
.\.venv\Scripts\python.exe -W error::RuntimeWarning -m vov_data_preprocessing.schemas --output schemas/preprocessed_record.schema.json
```

- **Chạy kiểm thử Bước 1 (trên dữ liệu tổng hợp):**

```powershell
.\.venv\Scripts\python.exe -m pytest tests/preprocessing/ -v
```

*(Nếu môi trường Windows bị giới hạn quyền đọc `%TEMP%`, truyền thêm `--basetemp=.pytest_cache/tmp`).*

---

## 2. Quy tắc An toàn Đường dẫn, Hợp đồng Schema & Chỉ số

### Quy tắc bảo vệ dữ liệu đầu vào/đầu ra (`config.py`, `schemas.py`)
- **Phạm vi đầu ra hợp lệ:** Sau khi `resolve()` theo repository root (kiểm tra bằng `Path.relative_to`, không dùng `startswith`), `interim_dir` và `trial_interim_dir` bắt buộc nằm trong `data/interim/`; `processed_dir` và `trial_processed_dir` bắt buộc nằm trong `data/processed/`.
- **Cấm xâm phạm vùng thô & thoát thư mục:** Tuyệt đối từ chối đường dẫn trỏ vào `vov_data_collector/`, trùng `raw_data_dir` hoặc `manifest.jsonl`, đường dẫn tuyệt đối/ổ đĩa Windows (`C:\...`), UNC (`\\server\...`), `..`, và symlink/NTFS junction dẫn ra ngoài phạm vi cho phép.
- **Ngăn xung đột đầu ra:** Từ chối `interim_dir == trial_interim_dir`, `processed_dir == trial_processed_dir`, `processed_filename == summary_filename` hoặc bất kỳ hai tệp artifact đích nào trùng đường dẫn thực tế (vẫn giữ hợp lệ quan hệ cha/con mặc định giữa `data/processed/` và `data/processed/trial/`).
- **Bảo vệ xuất JSON Schema:** `export_processed_record_json_schema()` chỉ cho phép ghi nguyên tử (`.tmp` → `os.replace`) tệp `.json` nằm trong thư mục `schemas/` của repository; truyền `output_path=None` chỉ trả về `dict`.

### Quy tắc nhất quán giữa các trường Schema (`schemas.py`)
- **`QualityFlag` Enum:** Định nghĩa **28 cờ chuẩn hóa** chia làm 4 nhóm (thiếu entry manifest: 3, trạng thái collector không `ok`: 6, lỗi tồn tại/bytes/SHA-256 trên đĩa: 9, hỏng/rỗng/ngắn DOCX: 6, cảnh báo lặp từ/ký tự ngoài tiếng Việt: 4).
- **Tách bạch 4 trạng thái tệp (`FileVerificationState` & `FileStateSummary`):** `collector_status`, `file_exists`, `integrity_passed`, `extraction_succeeded` (với tệp `audio`, `extraction_succeeded` bắt buộc là `None`). Không cho phép `file_exists=False` mà `integrity_passed=True`, `extraction_succeeded=True` hoặc `sha256_checked=True`; không cho phép `integrity_passed=True` khi `sha256_checked=False`.
- **`InterimRecord`:** Nếu `skip_sha256_used=True` thì `is_trial_run` bắt buộc phải là `True` và không tệp nào được đánh dấu `sha256_checked=True` hay `integrity_passed=True`.
- **`ProcessedRecord`:**
  - `record_id == f"rec_{local_key}"` (giữ nguyên toàn bộ `local_key`, không cắt ngắn).
  - `has_original_docx == original_state.file_exists`, `has_edited_docx == edited_state.file_exists`, `has_audio == audio_state.file_exists`.
  - Khi `dedup_source_variant == "original"` (hoặc `"edited"`), transcript tương ứng phải tồn tại/không rỗng và `exact_text_hash` phải hợp lệ; khi `"none"`, phải cô lập thành singleton (`exact_text_hash=None`, `duplicate_cluster_size=1`, `duplicate_match_type="unique"`).
  - Khi `has_paired_transcripts=True`, cả `original_text` và `edited_text` phải tồn tại và khác rỗng; khi `False`, cả 4 trường `pair_*` phải là `None`.
- **`ManifestFileEntry` & `SummaryReport`:** Cho phép `path`, `bytes`, `sha256` nhận `null` khi `status` là `unavailable`/`error`, đồng thời cung cấp property (`is_incomplete_ok_entry`, `missing_ok_metadata_fields`, `has_complete_ok_metadata`) để Bước 2 phát hiện `status == "ok"` thiếu metadata. `SummaryReport` chỉ chấp nhận key `QualityFlag` hợp lệ, số đếm `>= 0`, `artifact_name` không chứa đường dẫn, và chặn mọi trường nhạy cảm (`transcript`, `title`, `visible_cells`).
- **Phân biệt Pydantic validation và JSON Schema validation:** `schemas/preprocessed_record.schema.json` (Draft 2020-12) kiểm tra cấu trúc JSON, kiểu dữ liệu, pattern và giới hạn số từng trường độc lập (phù hợp cho công cụ ngoài Python), còn các bất biến phụ thuộc chéo giữa nhiều trường (`has_original_docx == original_state.file_exists`, `has_paired_transcripts`, `dedup_source_variant`, `record_id == f"rec_{local_key}"`) được thực thi bởi Pydantic `@model_validator`.

### Quy tắc Đọc Manifest, Kiểm định Toàn vẹn & Trích xuất Nhãn Cũ (`io_manifest.py`)

- **Quy ước đường dẫn từ `collector.py`:** Tệp `manifest.jsonl` nằm trực tiếp trong `raw_data_dir` (mặc định `vov_data_collector/data/manifest.jsonl`). Trường `files[kind].path` khi `status == "ok"` luôn là đường dẫn POSIX tương đối tính từ `raw_data_dir` (ví dụ `original/<local_key>.docx`, `audio/<local_key>.mp3` hoặc `.m4a`/`.wav`...). Bước 2 luôn dùng trực tiếp `entry.path`, tuyệt đối không suy đoán tên/đuôi tệp từ `local_key` và không ghép `raw_data_dir` hai lần.
- **Tính nhất quán snapshot một lượt đọc, dòng trắng & `limit`:** `load_manifest_records()` và `load_and_verify_manifest()` mở `manifest.jsonl` ở chế độ chỉ đọc (`rb`), băm SHA-256 theo từng byte thô ngay trong lúc parse và đối chiếu `fstat`/`stat`; khi bật hash toàn nguồn (`compute_full_sha256=True`), mã hiện tại băm trong lúc parse (và rút tiếp phần byte còn lại nếu dừng bởi `--limit`) rồi mở lại tệp một lần nữa để đối chiếu digest hậu đọc nhằm phát hiện thay đổi ngoài luồng. Nếu phát hiện tệp manifest bị sửa, thay thế hoặc xóa trong lúc đọc, hàm lập tức báo lỗi `ManifestSourceError` với `error_code="manifest_modified_during_read"` (không dùng `from exc` để tránh lộ đường dẫn nội bộ trong traceback). Khi bật `runtime.limit`, pipeline chỉ kiểm định tài nguyên cho tối đa `N` bản ghi hợp lệ (`duplicate_check_scope="prefix_until_limit"`).
- **Phát hiện khóa JSON trùng & dòng lỗi:** Dùng `object_pairs_hook` khi parse JSON từng dòng để bắt khóa trùng lặp ở cả cấp bản ghi lẫn object lồng trong `files` (`error_code="duplicate_json_key"`), bên cạnh `invalid_utf8`, `invalid_json`, `invalid_schema`, `empty_local_key`, `invalid_local_key` và `duplicate_local_key`. Các dòng hợp lệ khác vẫn được kiểm định tiếp và lượt đọc bị đánh dấu `incomplete`. Log và thông báo lỗi chỉ ghi số dòng vật lý và `error_code`, tuyệt đối không lộ tên trường, `local_key`, `title`, `visible_cells`, `note` hay đường dẫn tuyệt đối.
- **Phân biệt rõ 4 mức hoàn thành (`ManifestVerificationResult`):**

| Thuộc tính / Trạng thái | Ý nghĩa |
| --- | --- |
| `scope_succeeded` | Đọc sạch trong phạm vi được yêu cầu (`status == "ok"` và không có `line_issues`, kể cả khi dừng tại `--limit`). |
| `full_manifest_covered` / `is_complete` | Đã duyệt sạch **toàn bộ** `manifest.jsonl` tới EOF (`full_manifest_scanned=True`), không bị cắt bởi `--limit`. |
| `is_trial_run` | Đang bật `--limit` hoặc `--skip-sha256`; đầu ra bắt buộc tách vào `trial/`, không đủ chuẩn nghiệm thu chính thức. |
| `is_official_eligible` | `True` chỉ khi `full_manifest_covered=True`, `is_trial_run=False`, `skip_sha256_used=False` và có `source_manifest_sha256`. |
| `completion_status` | `"official_complete"` \| `"trial_scope_ok"` \| `"scope_ok_without_manifest_hash"` \| `"incomplete"`. |

- **Bảng ánh xạ trạng thái tệp, `QualityFlag` và `error_code`** *(thứ tự ưu tiên `error_code` trên một tệp: `unsafe_path > permission_denied > not_regular_file > stat_error > read_error > incomplete_ok_metadata`; `extraction_succeeded` luôn là `None` ở Bước 2)*:

| Tình huống đầu vào (`files[kind]`) | `collector_status` | `file_exists` | `sha256_checked` | `integrity_passed` | `QualityFlag` | `error_code` |
| --- | --- | --- | --- | --- | --- | --- |
| Thiếu key `kind` trong `files` | `missing` | `False` | `False` | `False` | `missing_<kind>` | `None` |
| `status` là `unavailable` / `error` (metadata `null` hoặc đường dẫn an toàn không tồn tại) | `unavailable` / `error` | `False` | `False` | `False` | `unavailable_<kind>` / `error_<kind>` | `None` |
| `status` là `unavailable` / `error` nhưng có tệp an toàn trên đĩa | `unavailable` / `error` | `True` | `False` | `False` | `unavailable_<kind>` / `error_<kind>` | `None` (hoặc lỗi stat nếu có) |
| Đường dẫn không an toàn (`..`, tuyệt đối, ổ đĩa `C:`, UNC, NUL, symlink thoát root) | giữ status | `False` | `False` | `False` | không gắn `file_not_found` | `unsafe_path` |
| `status == "ok"` thiếu `path` | `ok` | `False` | `False` | `False` | `[]` | `incomplete_ok_metadata` |
| `status == "ok"` đường dẫn an toàn nhưng thiếu tệp trên đĩa | `ok` | `False` | `False` | `False` | `file_not_found_<kind>` | `None` hoặc `incomplete_ok_metadata` |
| `status == "ok"` là thư mục / không đủ quyền / lỗi `stat` | `ok` | `False` | `False` | `False` | `[]` | `not_regular_file` / `permission_denied` / `stat_error` |
| `status == "ok"` đọc được tệp nhưng lỗi quyền/IO khi băm | `ok` | `True` | `False` | `False` | có thể kèm `size_mismatch_<kind>` | `permission_denied` / `read_error` |
| `status == "ok"` đủ thông tin, bật `skip_sha256=True` | `ok` | `True` | `False` | `False` | `size_mismatch_<kind>` nếu lệch `bytes` | `None` |
| `status == "ok"` thiếu `bytes` hoặc `sha256` | `ok` | `True` | tùy có `sha256` | `False` | chỉ gắn mismatch cho trường có dữ liệu | `incomplete_ok_metadata` |
| `status == "ok"` lệch `bytes` hoặc lệch `sha256` | `ok` | `True` | `True` | `False` | `size_mismatch_<kind>` / `sha256_mismatch_<kind>` | `None` |
| `status == "ok"` đủ metadata và khớp cả `bytes` lẫn `sha256` | `ok` | `True` | `True` | `True` | `[]` | `None` |

- **Điều kiện bàn giao DOCX sang Bước 3 (`docx_extractor.py`):**
  - **Cấm chỉ dựa vào `file_exists=True`:** Tệp tồn tại trên đĩa vẫn có thể là tệp `unavailable`/`error` mồ côi, tệp sai kích thước/SHA-256, tệp lỗi quyền đọc hoặc tệp thiếu metadata kiểm định.
  - **Tệp hợp lệ chính thức:** `collector_status == "ok"`, `file_exists is True`, `sha256_checked is True`, `integrity_passed is True`, `error_code is None`, không mang `size_mismatch_*`/`sha256_mismatch_*` và lượt đọc đạt `is_official_eligible=True`.
  - **Tệp sai checksum / kích thước (`size_mismatch_*`, `sha256_mismatch_*`):** Đã đọc được byte nhưng không khớp manifest (`integrity_passed=False`); giữ `extraction_succeeded=None` (không mặc định giải nén như dữ liệu sạch trừ khi chính sách Bước 3 quy định kiểm tra riêng có gắn cờ).
  - **Tệp lỗi đọc / đường dẫn / không phải file thường (`unsafe_path`, `permission_denied`, `not_regular_file`, `stat_error`, `read_error`):** Tuyệt đối không mở giải nén; giữ nguyên `error_code` và `extraction_succeeded=None`.
  - **Tệp thiếu metadata (`incomplete_ok_metadata`) hoặc trạng thái `missing` / `unavailable` / `error`:** Không có đủ bằng chứng toàn vẹn để xem là tệp đạt chuẩn (kể cả khi tệp tồn tại trên đĩa ở `unavailable`/`error`); giữ `integrity_passed=False` và không giải nén nhầm thành dữ liệu sạch.
  - **Chế độ chạy thử (`is_trial_run=True` / `skip_sha256_used=True`):** Nếu chạy thử với `--skip-sha256`, các tệp `ok` có `file_exists=True` và không có `size_mismatch_*`/`error_code` chỉ được xử lý phục vụ thử nghiệm vào `data/interim/trial/` và `data/processed/trial/`, tuyệt đối không được dùng làm đầu ra chính thức.

- **Ví dụ gọi API Bước 2 với dữ liệu giả lập:**

```python
from pathlib import Path
from vov_data_preprocessing.config import load_config
from vov_data_preprocessing.io_manifest import load_and_verify_manifest

cfg = load_config(
    Path("configs/preprocessing.example.yaml"),
    cli_overrides={"runtime": {"limit": 5, "skip_sha256": False}},
    repo_root=Path("/path/to/synthetic_repo"),
)
result = load_and_verify_manifest(cfg, repo_root=Path("/path/to/synthetic_repo"))
if not result.scope_succeeded:
    # Kiểm tra result.line_issues (chỉ gồm line_number, error_code, first_line_number)
    raise RuntimeError(f"Manifest không hoàn chỉnh: {len(result.line_issues)} lỗi dòng")
if not result.is_official_eligible:
    # Ví dụ đang chạy trial (--limit / --skip-sha256) -> chỉ ghi vào trial/
    _ = result.completion_status

for verified in result.records:
    # Bàn giao sạch sang Bước 3 (không chứa visible_cells hoặc note thô)
    _ = (
        verified.record_id,
        verified.original_file,
        verified.edited_file,
        verified.quality_flags,
    )
```

### Quy tắc Trích xuất DOCX & Phát hiện Tệp Hỏng/Rỗng (`docx_extractor.py`)

- **API công khai (chỉ sử dụng trên `VerifiedManifestRecord` hoặc dữ liệu tổng hợp):**
  - `should_extract_docx(file_state, kind, *, record_flags=(), is_trial_run=False, skip_sha256_used=False) -> DocxEligibilityDecision`
  - `extract_docx_text(docx_path, *, table_cell_separator=" | ", max_docx_bytes=50 MiB) -> str`
  - `classify_extracted_docx_text(raw_text, effective_text, kind, *, min_char_length) -> tuple[outcome, added_flags]`
  - `extract_verified_docx_file(...) -> DocxFileExtractionResult`
  - `extract_record_docx(record, *, raw_data_dir, config, ...) -> ExtractedDocxRecord`
  - `iter_extracted_docx_records(verified_records, config, ...) -> Iterator[ExtractedDocxRecord]` *(truyền nguyên lỗi `ManifestIntegrityError` / `ManifestSourceError` từ Bước 2)*
  - `extract_manifest_docx_records(manifest_result, config, ...) -> DocxExtractionResult`
- **Điều kiện mở tệp & tách biệt chế độ chạy thử (`trial`):**
  - Áp dụng độc lập cho từng bản `original` và `edited`; không mở lại hoặc băm lại `audio` (`audio_file.extraction_succeeded` luôn giữ `None`).
  - **Chế độ chính thức (`official`):** Chỉ trích xuất khi `collector_status == "ok"`, `file_exists=True`, `error_code is None`, đủ `relative_path`/`manifest_bytes`/`manifest_sha256`/`actual_bytes`, không có `size_mismatch_*`/`sha256_mismatch_*`, `sha256_checked=True` và `integrity_passed=True`.
  - **Trial chỉ đặt `--limit`:** Áp dụng đúng chuẩn kiểm định đầy đủ từng tệp như lượt chính thức nhưng giữ `is_trial_run=True`, `is_official_eligible=False`.
  - **Trial bật `--skip-sha256`:** Chỉ cho phép đọc thử khi **cả** `is_trial_run=True` và `skip_sha256_used=True`, đồng thời tệp `ok`, đường dẫn an toàn, đủ metadata, khớp `bytes`, không có `sha256_mismatch_*` và chưa kiểm SHA-256 (`sha256_checked=False`). Luôn giữ `sha256_checked=False`, `integrity_passed=False` và `is_official_eligible=False`.
  - **Chống thay đổi tệp sau Bước 2 (anti-TOCTOU):** Trước khi parse, Bước 3 kiểm tra lại đường dẫn an toàn qua `_resolve_safe_resource_path()`, đọc `bytes` trong giới hạn `DEFAULT_MAX_DOCX_BYTES` (50 MiB), đối chiếu lại kích thước và SHA-256 (ở chế độ `official`). Nếu tệp bị thay đổi/xóa, parser không chạy; tệp nhận `outcome="source_changed"`, `error_code="source_modified_after_verification"` với metadata có cấu trúc (`manifest_bytes` giữ nguyên, `actual_bytes` phản ánh kích thước mới quan sát được hoặc `None` nếu tệp bị xóa/không còn là file thường, `sha256_checked` phản ánh đúng việc đã đối chiếu hash của phiên bản hiện tại hay chưa, `integrity_passed=False`, `extraction_succeeded=False`, không gắn nhầm `corrupt_*_docx`) và `DocxExtractionResult.requires_reverification=True`, `is_official_eligible=False`.
- **Quy ước trích xuất đoạn văn, bảng & kiểm định cấu trúc XML:**
  - Trước khi duyệt nội dung, Bước 3 xác thực cấu trúc XML gói OPC (`[Content_Types].xml`, `_rels/.rels`, `*.rels` gồm thuộc tính `Target`) và cấu trúc XML bảng (`w:gridSpan` có `w:val` nguyên `>= 1`, `w:vMerge` hợp lệ không đặt tiếp nối ở hàng đầu tiên); mọi lỗi cấu trúc đều ánh xạ sạch về `DocxExtractionError` (`corrupt_*_docx`).
  - Duyệt các block trực tiếp của `w:body` và `w:tc` (`w:p`, `w:tbl`, `w:altChunk`) theo đúng thứ tự xuất hiện trong XML Word bằng `python-docx` (`1.2.0`) và `lxml`, giữ đúng vị trí ngay cả với tài liệu hỗn hợp giữa đoạn/bảng Word và HTML nhúng.
  - Với `<w:altChunk>`, tra quan hệ nội bộ `aFChunk` trong `.rels` tương ứng của part chứa nó (chặn `TargetMode="External"`, URL ngoài, nhảy thư mục `..`, thiếu/trùng `Id` hoặc vượt ngưỡng kích thước giải nén), hỗ trợ cả MHTML (`multipart/related`, `message/rfc822`, chọn HTML chính theo `start`/`Content-ID`, giải mã nghiêm ngặt `quoted-printable`/`base64`/8-bit, kiểm tra `defects`) lẫn HTML trực tiếp; trích xuất văn bản nội dung qua `lxml.html` (chặn mạng/huge-tree, bỏ `head`/`title`/`style`/`script`/comment/`hidden`, bảo toàn thẻ inline/`tail`/thực thể/bảng HTML và tách `raw`/`effective` theo cùng hợp đồng `table_cell_separator`). Mọi lỗi giải mã/charset/cấu trúc đều ánh xạ sang `corrupt_*_docx` thay vì trả rỗng sai.
  - Bảo toàn nguyên trạng dấu tiếng Việt (kể cả dấu tổ hợp NFD), chữ hoa/thường, dấu câu, khoảng trắng, tab, ngắt dòng, đoạn trống và lỗi ASR ban đầu (không NFC/strip/lowercase ở Bước 3); ghép block bằng `"\n"`, không thêm dòng cuối.
  - Các ô trong một hàng bảng nối bằng `config.normalization.table_cell_separator` (mặc định `" | "`); các đoạn trong ô và các hàng nối bằng `"\n"`; hỗ trợ bảng lồng đúng thứ tự và khử trùng lặp ô gộp ngang/dọc bằng identity phần tử XML `<w:tc>` trong phạm vi từng bảng (giữ nguyên các ô độc lập có nội dung giống nhau).
  - Đánh giá rỗng/ngắn dùng `quality.min_char_length` (mặc định `50`) trên phần văn bản thực đã loại bỏ `table_cell_separator` nhân tạo và trim tạm thời hai đầu (không làm biến đổi `*_raw_text`). Bảng toàn ô trống là `empty_*`, không bao giờ vừa gắn `empty_*` vừa gắn `too_short_*`.
- **Bảng ánh xạ kết quả trích xuất, `extraction_succeeded`, `QualityFlag` và `error_code`:**

| Tình huống Bước 3 | `*_raw_text` | `extraction_succeeded` | `outcome` | `QualityFlag` thêm mới | `error_code` |
| --- | --- | --- | --- | --- | --- |
| Không đủ điều kiện ở Bước 2 (`missing`, `unavailable`, `error`, lệch `bytes`/SHA-256, thiếu metadata, `unsafe_path`...) | `None` | `None` (giữ Bước 2) | `skipped` | Không thêm (giữ cờ Bước 2) | Giữ Bước 2 |
| Đường dẫn thoát root khi kiểm tra lại trước mở / lỗi quyền / lỗi đọc hệ thống / vượt quá 50 MiB | `None` | `False` | `io_error` | Không gắn `corrupt_*_docx` | `unsafe_path` / `permission_denied` / `read_error` / `file_too_large` |
| Tệp bị sửa, thay thế hoặc xóa sau Bước 2 | `None` | `False` | `source_changed` | Không gắn `corrupt_*_docx` | `source_modified_after_verification` |
| Gói ZIP/OPC hỏng, thiếu part XML bắt buộc, sai content-type Word, lỗi XML hoặc encoding | `None` | `False` | `corrupt` | `corrupt_original_docx` / `corrupt_edited_docx` | `corrupt_zip` / `missing_docx_part` / `invalid_docx_content_type` / `corrupt_xml` / `invalid_docx_structure` / `encoding_error` |
| Mở thành công nhưng văn bản thực (không tính separator bảng) rỗng hoặc chỉ khoảng trắng | Giữ nguyên chuỗi thô | `True` | `empty` | `empty_original` / `empty_edited` | `None` |
| Mở thành công, có chữ thực nhưng `len(trimmed_effective) < min_char_length` | Giữ nguyên chuỗi thô | `True` | `too_short` | `too_short_original` / `too_short_edited` | `None` |
| Mở thành công và `len(trimmed_effective) >= min_char_length` | Giữ nguyên chuỗi thô | `True` | `extracted` | Không thêm | `None` |

- **Giới hạn phạm vi Bước 3:** Chỉ trích xuất phần thân chính (`w:body`) của `.docx` (bao gồm `w:p`, `w:tbl` và `w:altChunk` dạng MHTML/HTML nội bộ). RTF/định dạng nhúng không phải HTML-MHTML, header, footer, textbox, chú thích/tracked changes và ảnh/OCR chưa được hỗ trợ ở Bước 3.
- **Ví dụ gọi API Bước 2 → Bước 3 với dữ liệu tổng hợp:**

```python
from pathlib import Path
from vov_data_preprocessing.config import load_config
from vov_data_preprocessing.docx_extractor import extract_manifest_docx_records
from vov_data_preprocessing.io_manifest import load_and_verify_manifest

cfg = load_config(
    Path("configs/preprocessing.example.yaml"),
    cli_overrides={"runtime": {"limit": 5, "skip_sha256": False}},
    repo_root=Path("/path/to/synthetic_repo"),
)
step2_result = load_and_verify_manifest(cfg, repo_root=Path("/path/to/synthetic_repo"))
step3_result = extract_manifest_docx_records(
    step2_result, cfg, repo_root=Path("/path/to/synthetic_repo")
)
for extracted in step3_result.records:
    _ = (
        extracted.record_id,
        extracted.original_outcome,
        extracted.edited_outcome,
        extracted.quality_flags,
    )
```

### Quy tắc Chuẩn hóa Unicode NFC & Văn bản Tiếng Việt (`normalizer.py` — Bước 4)

- **API công khai (thuần, tất định, không phụ thuộc locale/CWD, không I/O):**
  - Chuẩn hóa chuỗi thuần: `normalize_basic_text(text)` (alias `normalize_display_text`), `normalize_title(title)`, `normalize_for_exact_match(text)` (alias `normalize_for_exact_dedup`), `normalize_for_near_match(text, *, strip_punctuation=True)` (alias `normalize_for_near_dedup`).
  - Chuẩn hóa cấp bản ghi & streaming: `normalize_record(record, config) -> NormalizedRecord`, `iter_normalized_records(records, config, ...) -> Iterator[NormalizedRecord]`, `normalize_extraction_result(extraction_result, config) -> NormalizationResult`.
  - Adapter `InterimRecord` trong bộ nhớ (chưa ghi đĩa Bước 7): `InterimRunContext`, `to_interim_record(record, run_context=...) -> InterimRecord`, `build_interim_records(result) -> list[InterimRecord]`. Cả hai adapter đều từ chối khi thiếu `run_context`, `manifest_status != "ok"`, `manifest_completion_status == "incomplete"`, `requires_reverification=True`, hoặc thiếu `source_manifest_sha256`; chỉ cho phép lượt `official_complete` (`is_official_eligible=True`) hoặc lượt trial hợp lệ (`trial_scope_ok`, giữ nguyên `is_trial_run` và `skip_sha256_used`).
- **Bảng quy tắc chuẩn hóa Unicode, ký tự ẩn & khoảng trắng (chính sách kỹ thuật Bước 4):**

| Mức xử lý / Nhóm ký tự | Quy tắc áp dụng | Thành phần giữ nguyên tuyệt đối |
| --- | --- | --- |
| **Xuống dòng** | Đổi `CRLF` (`\r\n`) → `\n` trước; đổi `CR` (`\r`), `NEL` (`U+0085`), `U+2028`, `U+2029` → `\n` | Ranh giới đoạn `\n` giữa các đoạn (tối đa 1 dòng trắng liên tiếp; bỏ dòng trắng đầu/cuối) |
| **Ký tự xóa hẳn** | Xóa BOM (`U+FEFF`) và soft hyphen (`U+00AD`) | — |
| **Ký tự đổi thành space `" "` (tránh dính từ)** | Tab (`\t`), `U+200B`, NBSP (`U+00A0`), narrow NBSP (`U+202F`), khoảng trắng ngang Unicode (`Zs`) và ký tự điều khiển (`Cc`) còn lại | **Không** xóa hàng loạt `Cf`/`Mn`/`Mc`; giữ nguyên `ZWJ` (`U+200D`), `ZWNJ` (`U+200C`), variation selector, emoji |
| **Unicode Normalization** | Áp dụng `unicodedata.normalize("NFC", ...)` sau bước dọn ký tự ẩn để ghép dấu tổ hợp đứng cạnh nhau (ví dụ `a\ufeff\u0301` → `á`) | Không dùng `NFKC`/`NFKD`, không chuyển ASCII, không đổi vị trí dấu thanh |
| **Khoảng trắng & tiêu đề** | Gom khoảng trắng ngang liên tiếp thành `" "`, trim đầu/cuối từng dòng. `normalize_title` dồn về 1 dòng | Chữ hoa/thường, dấu tiếng Việt, dấu câu, URL, email, số thập phân, ký hiệu tiền tệ và **toàn bộ lỗi ASR / lặp từ ASR** |
| **Exact Match (hỗ trợ Bước 6)** | Từ `basic`: đổi `\n` → `" "`, gom khoảng trắng, `.lower()` (không dùng `casefold`), bảo đảm NFC | Giữ nguyên dấu câu, số, ký hiệu; chuỗi chỉ còn trống trả về `""` (Bước 6 phải bỏ qua chuỗi rỗng) |
| **Near Match (hỗ trợ Bước 6)** | Từ `exact`: nếu `strip_punctuation=True`, thay từng ký tự Unicode nhóm `P*` bằng `" "` rồi gom lại; nếu `False`, giữ nguyên `exact` | Giữ nhóm ký hiệu `S*` (như `+`, `₫`), không ghi đè `basic` hoặc `raw` |

- **Bảo toàn trường, tính lại cờ & xử lý bảng DOCX:**
  - **Giữ nguyên hoàn toàn:** `title_raw`, `original_raw_text`, `edited_raw_text`, trạng thái `FileVerificationState` (không đổi `extraction_succeeded` nếu `basic` thành rỗng/ngắn), `original_outcome`/`edited_outcome`, `audio_file`, cùng các cờ Bước 2–3 (`missing_*`, `unavailable_*`, `error_*`, `file_not_found_*`, `size_mismatch_*`, `sha256_mismatch_*`, `corrupt_*_docx`).
  - **Tính lại ở Bước 4:** Chỉ xóa và tính lại `empty_original`, `empty_edited`, `too_short_original`, `too_short_edited` theo `len()` Python trên chuỗi NFC hữu ích so với `quality.min_char_length` (mặc định `50`).
  - **Xử lý bẫy bảng DOCX (`effective_text`):** Bước 3 chuyển tiếp trường tùy chọn `original_effective_text` / `edited_effective_text` chỉ cho tài liệu có bảng (`str`, kể cả `""` với bảng toàn ô trống; `None` với tài liệu thuần đoạn văn). Bước 4 kiểm tra bằng `is not None`: với bảng toàn ô trống (`effective_basic == ""`), `basic_text` nhận `""` và gắn `empty_*`; với bảng có chữ, `basic_text` giữ bản trình bày hàng/ô đã làm sạch nhưng cờ `too_short_*` đo trên `effective_basic` (không tính `table_cell_separator`). Khi đọc từ cache cũ (`--from-interim` ở Bước 7) chưa có `effective_text` và đã mang `outcome="empty"`, hệ thống không phục hồi chữ từ dấu `"|"`; lưu ý cho Bước 7 cần lưu thêm thông tin bảng/hiệu lực nếu muốn đổi `min_char_length` khi chạy `--from-interim` mà không đọc lại DOCX.
- **Ví dụ Raw → Basic → Exact → Near (dữ liệu tổng hợp):**

```text
raw   : "  VOV\tHa\u0300\u00a0No\u0323\u0302i: ngân hàng nhà nức công bố lải xuất xuất!\r\n\r\n\r\nVN-Index: +1,2%  "
basic : "VOV Hà Nội: ngân hàng nhà nức công bố lải xuất xuất!\n\nVN-Index: +1,2%"
exact : "vov hà nội: ngân hàng nhà nức công bố lải xuất xuất! vn-index: +1,2%"
near  : "vov hà nội ngân hàng nhà nức công bố lải xuất xuất vn index +1 2"   (strip_punctuation=True)
```

- **Chưa áp dụng ở Bước 4 (dành cho Bước 5–7):** Không sửa chính tả/ASR, không xóa lặp từ, không tự xóa template lời dẫn chưa có bằng chứng EDA, không tính CER/WER/metrics (Bước 5), không tính `exact_text_hash`/MinHash/LSH (Bước 6), không ghi JSONL/Parquet hay CLI `--from-interim` (Bước 7).

### Căn chỉnh Cặp `original` ↔ `edited` & Chỉ số Chất lượng (`quality.py` — Bước 5)

- **Luồng bàn giao Bước 4 → Bước 5 → Bước 6:**
  - Đầu vào Bước 5 là `NormalizedRecord` / `NormalizationResult` của Bước 4 (không dùng `InterimRecord` vì `InterimRecord` chưa lưu `*_effective_basic_text` của bảng; bước ghi/khôi phục cache `--from-interim` thuộc Bước 7).
  - Đầu ra Bước 5 là `QualityAssessedRecord` / `QualityAssessmentResult` giữ nguyên toàn bộ metadata, trạng thái kiểm định, `raw`/`basic`/`effective_basic` và cờ Bước 2–4, đồng thời cung cấp đầy đủ **13 trường chỉ số chất lượng** đúng tên trong `ProcessedRecord` để bàn giao sang Bước 6 (`deduplicator.py`).
  - **Lưu ý cho Bước 7:** Cần bảo toàn cùng một `NormalizationResult` cho adapter theo lô (tránh truyền `InterimRunContext` từ lượt khác vào `to_interim_record` đơn lẻ khi tích hợp pipeline Bước 7).
- **API công khai (`quality.py`):**
  - Hàm thuần: `tokenize_words(text)`, `compute_repetition_ratio(text)`, `compute_non_vietnamese_char_ratio(text)`, `compute_transcript_metrics(basic_text, *, effective_text=None)`, `compute_single_transcript_metrics(text, *, effective_text=None)`, `compute_pair_metrics(original_text, edited_text)`.
  - Xử lý bản ghi & streaming: `assess_record_quality(record, config) -> QualityAssessedRecord`, `iter_quality_records(records, config, ...) -> Iterator[QualityAssessedRecord]`, `assess_normalization_result(norm_result, config) -> QualityAssessmentResult`.
- **Chính sách dữ liệu bảng (`B_i` vs `X_i`) & điều kiện khả dụng:**
  - Với mỗi phía `i` ∈ `{original, edited}`: gọi `B_i = *_basic_text`, và `X_i = *_effective_basic_text` nếu khác `None` (tài liệu có bảng), ngược lại `B_i`.
  - `char_count_* = len(B_i)` và `word_count_* = len(B_i.split())` đo trên `B_i` để khớp chính xác với văn bản lưu về sau (tính cả `\n` và dấu câu, **không** đếm byte UTF-8 và **không** phải subword token của PhoBERT/Encoder).
  - `word_repetition_ratio_*`, `non_vietnamese_char_ratio_*` và cả 4 `pair_*` đo trên `X_i` nhằm loại bỏ ảnh hưởng của `table_cell_separator` nhân tạo; vì vậy với tài liệu có bảng, độ dài mẫu số trong `pair_*` đo trực tiếp trên `X`, có thể nhỏ hơn `char_count_*` trên `B`.
  - Một phía được tính là dùng được khi `extraction_succeeded is True`, `file_exists=True`, `B_i` và `X_i` khác rỗng sau `.strip()`. Bản `too_short` nhưng không rỗng **vẫn được giữ và ghép cặp** (`has_paired_transcripts = usable_original and usable_edited`).
- **Định nghĩa 13 trường chỉ số chất lượng & quy tắc `None`:**

| Nhóm / Trường | Công thức & Quy ước | Khi thiếu / rỗng / mẫu số = 0 |
| --- | --- | --- |
| `char_count_{original,edited}` | `len(B_i)` (code point NFC, gồm cả space/LF/dấu câu) | `0` |
| `word_count_{original,edited}` | `len(B_i.split())` (word-level theo khoảng trắng) | `0` |
| `word_repetition_ratio_{original,edited}` | Chuẩn hóa từng token (`lower()` + NFC + bỏ dấu câu `P*` hai đầu, bỏ rỗng); đánh dấu hợp các khối lặp liền kề độ dài `k ∈ {1, 2, 3}` (`T[j-k:j] == T[j:j+k]`); `số_vị_trí_đánh_dấu / (n - 1)` nằm trong `[0.0, 1.0]` | `None` nếu `n < 2` hoặc không dùng được |
| `non_vietnamese_char_ratio_{original,edited}` | Trên `X_i` NFC: `số_ký_tự_bất_thường / số_ký_tự_khác_whitespace`. Chấp nhận chữ cái tiếng Việt (`aăâeêioôơuưy` + 5 dấu thanh + `Đđ`), `A-Z/a-z`, `Nd`, `P*`, `Sc`, `Sm` và ngoại lệ `{"°", "²", "³"}`; luôn coi `U+FFFD` là bất thường | `None` nếu không có ký tự khác whitespace |
| `has_paired_transcripts` | `usable_original and usable_edited` (chỉ `True` ở nhóm `both_usable`) | `False` |
| `pair_char_similarity` | `rapidfuzz.fuzz.ratio(E, O, processor=None) / 100.0` trong `[0.0, 1.0]` (`E = X_edited`, `O = X_original`) | `None` |
| `pair_cer_proxy` | `Levenshtein.distance(E, O) / len(E)` (chi phí đồng nhất `1,1,1`, có thể `> 1.0`, không clamp) | `None` |
| `pair_wer_proxy` | `Levenshtein.distance(E.split(), O.split()) / len(E.split())` (tách token bằng `split()` nguyên bản, có thể `> 1.0`, không clamp) | `None` |
| `pair_length_ratio` | `len(O) / len(E)` (`> 0.0`, có thể `> 1.0`) | `None` |

- **Ngưỡng & thứ tự cập nhật 4 cờ Bước 5:**
  - Dùng ngưỡng từ `config.quality`: `high_repetition_threshold` (`0.30`) và `high_non_vn_char_ratio_threshold` (`0.15`) với phép so sánh nghiêm ngặt `ratio > threshold` (bằng ngưỡng không gắn cờ, `None` không gắn cờ, không làm tròn trước khi so sánh).
  - Xóa 4 cờ Bước 5 cũ trước khi tính lại; giữ nguyên thứ tự và giá trị cờ Bước 2–4; gắn cờ mới theo thứ tự: `HIGH_REPETITION_ORIGINAL`, `HIGH_NON_VN_RATIO_ORIGINAL`, `HIGH_REPETITION_EDITED`, `HIGH_NON_VN_RATIO_EDITED`.
- **Ví dụ tính tay kiểm chứng (dữ liệu tổng hợp, `E = edited`, `O = original`):**

| `original` (`O`) | `edited` (`E`) | `pair_char_similarity` | `pair_cer_proxy` | `pair_wer_proxy` | `pair_length_ratio` |
| --- | --- | ---: | ---: | ---: | ---: |
| `"Hà Nội đẹp đẹp"` | `"Hà Nội đẹp"` | `5/6 ≈ 0.8333` | `4/10 = 0.4` | `1/3 ≈ 0.3333` | `14/10 = 1.4` |
| `"lải xuất"` | `"lãi suất"` | `3/4 = 0.75` | `2/8 = 0.25` | `2/2 = 1.0` | `8/8 = 1.0` |
| `"a b c"` | `"a"` | `1/3 ≈ 0.3333` | `4/1 = 4.0` | `2/1 = 2.0` | `5/1 = 5.0` |
| `"Tin"` | `""` | `None` | `None` | `None` | `None` |

- **Giới hạn phương pháp Bước 5:**
  - `pair_cer_proxy` và `pair_wer_proxy` là chỉ số proxy đo độ lệch giữa bản ASR (`original`) và bản biên tập (`edited`), không phải WER/CER chuẩn của hệ thống ASR (vì biên tập viên có thể đổi dấu câu, rút gọn hoặc viết lại câu).
  - `non_vietnamese_char_ratio_*` là bộ chỉ báo dựa trên tập ký tự quy ước, không phải mô hình nhận diện ngôn ngữ (emoji, chữ hệ khác hoặc tên riêng có dấu ngoại ngữ có thể tăng chỉ số hợp lệ về mặt kỹ thuật).
  - `word_repetition_ratio_*` chỉ phát hiện lặp liền kề độ dài `1..3` token (chưa bao quát lặp cụm dài hơn hoặc lặp cách xa).

### Khử trùng lặp Chính xác, Gần đúng & Gom cụm Tất định (`deduplicator.py` — Bước 6)

- **API công khai & mô hình dữ liệu (`deduplicator.py`):**
  - Mô hình kết quả: `ClusterAssignment` (dataclass giữ tương thích ngược), `DeduplicatedRecord` (kế thừa `QualityAssessedRecord` + 5 trường công khai khớp `ProcessedRecord`), `DeduplicationDiagnostics` (chỉ gồm số đếm an toàn) và `DeduplicationResult` (bảo toàn metadata `manifest_*`, `is_trial_run`, `skip_sha256_used`, `is_official_eligible`, `requires_reverification`, `source_manifest_sha256`).
  - Ngoại lệ an toàn: `DeduplicationContractError` (lỗi hợp đồng Bước 5 → Bước 6, chỉ kèm số dòng/mã lỗi) và `DeduplicationConfigError` (lỗi cấu hình hoặc khởi tạo `MinHash`/`MinHashLSH` bất khả thi, không âm thầm đổi ngưỡng hay bỏ qua near dedup).
  - Hàm theo trách nhiệm: `select_dedup_source`, `compute_exact_text_hash` (alias `compute_exact_hash`), `make_shingles`, `build_minhash`, `iter_candidate_pairs`, `verify_near_pair`, `UnionFind`, `assign_clusters`, `assign_duplicate_clusters`, `deduplicate_records`, `deduplicate_quality_result`.
- **Chính sách chọn văn bản đại diện & giới hạn nghiên cứu:**
  - Mỗi bản tin là một đỉnh ứng với một `local_key`. Không bao giờ so hai phía `original` ↔ `edited` của cùng bản tin để phát hiện trùng.
  - Thứ tự ưu tiên chọn nguồn từ Bước 5 (`*_effective_basic_text` nếu khác `None`, ngược lại `*_basic_text`, không dùng toán tử `or`): `both_usable` / `original_only` → `"original"`, `edited_only` → `"edited"`, `neither_usable` → `"none"`. Không ghép `original + edited`, không dùng tiêu đề/tên tệp làm văn bản thay thế, không đổi sang `edited` chỉ vì `original` ngắn hơn hay có cờ `too_short_*`/`high_repetition_*`.
  - **Giới hạn đã ghi nhận:** Nếu hai bản tin có `edited` giống nhau nhưng `original` hợp lệ khác nhau, cả hai vẫn đi theo `original` nên sẽ không được nối cụm trong Bước 6.
- **Tách biệt chuỗi `E` (exact & verify) và `N` (shingle & LSH):**
  - `E = normalize_for_exact_match(selected_text)` (NFC, `.lower()`, gom khoảng trắng, **giữ nguyên dấu câu**). Khi `E` khác rỗng, `exact_text_hash = hashlib.sha256(E.encode("utf-8")).hexdigest()` (64 ký tự hex thường; không dùng `hash()` của Python). Bản ghi `"none"` có `exact_text_hash=None`, không băm `""` và luôn tạo singleton `unique` riêng biệt.
  - Chỉ **1 đại diện** (`min(local_key)`) cho mỗi `exact_text_hash` hợp lệ đi tiếp vào giai đoạn near dedup.
  - `N = normalize_for_near_match(selected_text, strip_punctuation=config.normalization.strip_punctuation_for_near_dedup)`. Sinh tập shingle **ở mức code point Unicode NFC** (`{N[i:i+k]}`, không dùng multiset và không cắt theo byte UTF-8) với `k = deduplication.shingle_size` (mặc định `5`). *(Lưu ý: chú thích cũ ở dòng 44 trong [`configs/preprocessing.example.yaml`](../configs/preprocessing.example.yaml) ghi nhầm "Số từ mỗi shingle", nhưng chuẩn triển khai Bước 6 theo hợp đồng repo là **character 5-gram Unicode**).*
  - **Chính sách chuỗi ngắn & dấu câu:** Nếu `N` rỗng (ví dụ văn bản chỉ gồm dấu câu khi `strip_punctuation=True`) hoặc `len(N) < k`, giữ kết quả exact dedup nhưng **không tạo MinHash rỗng** và bỏ qua LSH (đếm riêng trong `lsh_skipped_empty_near_text` / `lsh_skipped_too_short_representatives`).
- **MinHash LSH → RapidFuzz → Union-Find & ID tất định:**
  - `MinHash(num_perm=..., seed=config.seed)` cập nhật theo khối UTF-8 trên tập shingle đã sắp xếp (bất biến theo `PYTHONHASHSEED`) và `MinHashLSH(threshold=near_dup_lsh_threshold, num_perm=num_perm)` hoàn toàn trong bộ nhớ. Mặc định `threshold=0.75`, `num_perm=128`, `seed=42`.
  - Cặp ứng viên `(min_key, max_key)` khác `exact_text_hash` được truyền trực tiếp dạng streaming từ `iter_candidate_pairs()` sang `assign_clusters()` (tránh nhân đôi danh sách ứng viên trong RAM) và xác minh mỗi cặp duy nhất tối đa một lần bằng `rapidfuzz.fuzz.ratio(E_a, E_b, processor=None) / 100.0 >= near_dup_verify_ratio` (mặc định `0.85`) trên chuỗi **`E` giữ dấu câu** (không xác minh trên `N`, không dùng `token_set_ratio` hay `partial_ratio`).
  - Dùng `UnionFind` (path compression + union by size) trên đồ thị vô hướng gồm cạnh exact và cạnh near đạt ngưỡng; **hỗ trợ bắc cầu** (`A–B` và `B–C` đạt → `A, B, C` cùng cụm `near` dù `A–C < 0.85`). Vì tính bắc cầu, Giai đoạn 03 (EDA) cần kiểm tra các cụm kích thước lớn để phát hiện nối dây chuyền.
  - Các thành phần liên thông được sắp xếp tăng dần theo `min(local_key)` (thứ tự chuỗi Python) và đánh số `dup_0001`, `dup_0002`... (không cắt nếu vượt `9999`), trả bản ghi ra theo đúng thứ tự đầu vào. `duplicate_cluster_id` chỉ có tính tất định trong **cùng một snapshot + cấu hình**, không phải khóa vĩnh viễn khi thêm/bớt bản ghi.
  - Gắn `duplicate_match_type` ở cấp cụm: `size == 1` → `"unique"`, `size > 1` với 1 `exact_text_hash` → `"exact"`, `size > 1` với từ 2 `exact_text_hash` trở lên → `"near"`.
- **Kiểm tra nhất quán cấp lượt chạy & điều kiện `is_official_eligible` (`deduplicate_quality_result`):**
  - Trước khi chạy MinHash/LSH, `deduplicate_quality_result()` gọi `_validate_quality_result_consistency()` để đối chiếu tuyến tính `records` với `QualityDiagnostics` (`total_records`, cả 4 nhóm `pair_alignment_category`, `paired_metrics_count`, `records_with_flags_count`, `quality_flag_counts`, cùng `is_trial_run` và `skip_sha256_used`). Mọi sai lệch đều ném `DeduplicationContractError` đã làm sạch, không tự sửa số liệu hay tiếp tục gom cụm.
  - Chỉ đặt `is_official_eligible=True` khi **đồng thời** thỏa: upstream `is_official_eligible=True`, `manifest_status == "ok"`, `manifest_completion_status == "official_complete"`, `source_manifest_sha256` khớp nghiêm ngặt đúng 64 ký tự hex (`fullmatch`, không chấp nhận khoảng trắng hay `\n` cuối chuỗi), `quality_result.is_trial_run=False`, `quality_result.skip_sha256_used=False`, `requires_reverification=False`, và cấu hình hiện tại không chạy thử (`not config.is_trial_run`, `not config.runtime.skip_sha256`, `config.runtime.limit is None`). Lượt `trial` hoặc `incomplete` hợp lệ về cấu trúc vẫn giữ nguyên trạng thái upstream và chỉ phục vụ phân tích chẩn đoán.
- **Ví dụ minh họa 10 bản ghi tổng hợp (cấu hình baseline, không phải dữ liệu thật):**

| Khóa rút gọn | `original` | `edited` | `dedup_source_variant` | `duplicate_cluster_id` | `duplicate_cluster_size` | `duplicate_match_type` |
| --- | --- | --- | --- | --- | ---: | --- |
| `01` | `A` | `B` | `original` | `dup_0001` | 2 | `exact` |
| `02` | `A2` (NFD, hoa, 2 space) | thiếu | `original` | `dup_0001` | 2 | `exact` |
| `03` | `B` | thiếu | `original` | `dup_0002` | 3 | `near` |
| `04` | thiếu | `B` | `edited` | `dup_0002` | 3 | `near` |
| `05` | `B2` (đổi dấu câu) | thiếu | `original` | `dup_0002` | 3 | `near` |
| `06` | thiếu | thiếu | `none` | `dup_0003` | 1 | `unique` |
| `07` | bảng toàn ô trống | DOCX hỏng | `none` | `dup_0004` | 1 | `unique` |
| `08` | `"VOV"` | thiếu | `original` | `dup_0005` | 2 | `exact` |
| `09` | `"vov"` | thiếu | `original` | `dup_0005` | 2 | `exact` |
| `10` | `C` | `B` | `original` | `dup_0006` | 1 | `unique` |

- **Lưu ý giới hạn LSH & kiểm tra Phase 03:** MinHash LSH là chỉ mục xấp xỉ nhằm tránh so sánh toàn bộ \(N(N-1)/2\) cặp, nên có thể bỏ sót một số cặp gần ngưỡng (đo được ở thử nghiệm 30 mẫu tổng hợp) hoặc nối nhầm các bản tin ngắn chỉ khác số liệu/địa danh nhưng đạt `fuzz.ratio >= 0.85`. Ở Giai đoạn 03 (EDA), cần kiểm toán phân bố `cluster_size_histogram`, các cụm `near` lớn và mẫu cặp có độ tương đồng tiệm cận ngưỡng trên dữ liệu thật trước khi khóa tập ở Giai đoạn 05.

### Xuất dữ liệu Hai tầng, Cache `--from-interim` & CLI (`exporter.py`, `pipeline.py`, `scripts/run_preprocessing.py` — Bước 7)

- **Bản đồ tệp đầu ra (`resolve_output_targets`):**
  - Chế độ `official`: `data/interim/records_interim.jsonl`, `data/interim/records_interim.meta.json`, `data/processed/records_v1.jsonl` (mặc định bật), `data/processed/records_v1.parquet` (nếu bật Parquet), `data/processed/preprocessing_summary.json`.
  - Chế độ `trial` (`--limit` hoặc `--skip-sha256`): cô lập toàn bộ vào `data/interim/trial/` và `data/processed/trial/`, tuyệt đối không chạm dữ liệu `official`.
  - Tên tệp `.meta.json` và `.parquet` được suy từ `stem` của `interim_filename` và `processed_filename`. Cache interim JSONL luôn cần được tạo khi chạy `fresh` kể cả khi chỉ xuất processed Parquet.
- **Điều kiện công bố `official` vs `trial`:**
  - Chỉ công bố `official` khi `manifest_status == "ok"`, `official_complete`, `source_manifest_sha256` khớp nghiêm ngặt 64 hex (`fullmatch`), không có `--limit` / `--skip-sha256` / `requires_reverification`, tất cả các bước 2–6 đạt điều kiện và `step6_result.is_official_eligible=True`.
  - Mọi lượt `--limit` (kể cả `limit > N`), `--skip-sha256` hoặc cả hai đều có `is_trial_run=True`, `is_official_eligible=False` và tách riêng sang `trial/`. Không tự hạ lượt lỗi xuống `trial`.
- **Hợp đồng cache interim (`INTERIM_SCHEMA_VERSION = "2.0.0"`, `EXTRACTION_LOGIC_VERSION = "1.1.0"`, `PIPELINE_VERSION = "0.1.0"`):**
  - `InterimCacheRecord` kế thừa `InterimRecord` và lưu tường minh (không điền mặc định ngầm khi đọc) `line_number`, `existing_category_reason`, `*_effective_text` (phân biệt `None` với `""` của bảng trống), `*_outcome`, `*_skip_reason` và `extraction_quality_flags`.
  - `InterimCacheMetadata` lưu `pipeline_version`, `source_manifest_sha256`, `manifest_completion_status`, `is_trial_run`, `skip_sha256_used`, `limit`, `record_count`, `interim_jsonl_bytes`, `interim_jsonl_sha256`, `extraction_config_fingerprint` và `source_verification_fingerprint` (SHA-256 trên JSON canonical).
  - **Tương thích `--from-interim`:** Cho phép tái sử dụng cache và tính lại đầy đủ từ Bước 4–6 (kể cả phân loại lại `too_short_*`/`empty_*` khi đổi `min_char_length`) khi thay đổi ngưỡng chất lượng (`quality.*`), tham số dedup (`seed`, `deduplication.*`, `strip_punctuation_for_near_dedup`) hoặc định dạng xuất processed. **Từ chối** cache khi đổi `pipeline_version`, `interim_schema_version`, `extraction_logic_version`, `table_cell_separator`, `existing_category`, nguồn manifest/DOCX, `limit`/`skip_sha256`/`trial`, trạng thái kiểm định Bước 2 (`sha256_checked`/`integrity_passed`/quy tắc `should_extract_docx`), cache đời `1.0.0` thiếu `*_effective_text`/metadata, hoặc cache chứa lỗi `io_error`/`source_changed`. Nếu cache cũ không tương thích, cần chạy lại không có `--from-interim` để tạo mới.
  - **Chi phí I/O & khóa đồng bộ khi chạy `--from-interim`:** Luồng `--from-interim` không mở hay giải nén `.docx` (`docx.Document`), nhưng **vẫn chạy lại Bước 2 (`load_and_verify_manifest`)** để kiểm định kích thước/SHA-256 nguồn (ở chế độ `official`, vẫn đọc file nguồn để băm xác minh; ở `--skip-sha256` chỉ kiểm tra kích thước nên không phát hiện thay đổi cùng dung lượng byte). Cả `fresh` và `--from-interim` đều khóa đồng thời cả `interim_dir` và `processed_dir` từ trước khi đọc cache tới khi hoàn tất công bố/xác minh, băm trực tiếp byte metadata đã đọc và kiểm tra lại checksum cache trước khi commit để tránh trộn phiên bản. Cache là đầu vào chỉ đọc khi chạy `--from-interim`.
- **Định dạng JSONL, Parquet tùy chọn & Kiểm tra trọn bộ đầu ra:**
  - JSONL ghi streaming UTF-8 không BOM, `ensure_ascii=False`, `allow_nan=False`, `\n` LF trên cả Windows.
  - Parquet (`export_parquet`) dùng `pyarrow` import lười với schema Arrow tường minh (hỗ trợ struct, list cờ và batch rỗng/toàn `null`). Nếu yêu cầu Parquet mà chưa cài `pyarrow`, pipeline thoát mã `2` trước khi chạm đầu ra.
  - Consumer đọc đầu ra **phải** dùng `verify_published_outputs()` dựa trên `preprocessing_summary.json`. Mặc định (`allow_partial=False`), hàm bắt buộc kiểm định trọn bộ: khóa `output_files` hiện diện và khác rỗng, đủ đúng vai trò (`interim_jsonl`, `interim_meta` và các định dạng processed bật trong `safe_config`), không symlink/reparse point/trùng/tự băm summary, đối chiếu chéo `InterimCacheMetadata`, bytes/SHA-256, nội dung/số dòng JSONL, số dòng Parquet (nếu có `pyarrow`) và bất biến `SummaryReport`. Chỉ dùng `allow_partial=True` khi gọi xác minh tường minh một phần khai báo. Tuyệt đối không tự gom tệp cũ bằng `glob`.
- **Bảo vệ tệp đích, khóa thư mục & phân loại lỗi dự kiến:**
  - `config.py` và `exporter.py` chặn tên dành riêng `.preprocessing.lock` (gồm biến thể hoa/thường và alias dấu `.` cuối trên Windows), từ chối symlink (kể cả dangling symlink), reparse point/junction thoát ra ngoài, thư mục trùng tên tệp đích, và kiểm tra lại đích bằng `os.lstat` dưới khóa trước khi `stage_*` lẫn trước khi `publish()`. Đường dẫn đích giữ trực tiếp theo `active_dir / filename` mà không giải tham chiếu symlink cuối.
  - `StagedOutputPublisher` khóa độc quyền `[interim_dir, processed_dir]` theo thứ tự cố định (ghi token có kiểm tra short write & `_safe_fsync`, tự hoàn tác mọi khóa do chính instance tạo nếu `mkdir`/`os.open`/`os.write` thất bại và không xóa khóa của tiến trình khác), ghi toàn bộ `.tmp` (flush + `_safe_fsync` + đóng handle), sao chép bản thường cũ ra `.bak` đã đồng bộ mà giữ nguyên tên đích liên tục tới khi `os.replace` các tệp dữ liệu trước và `preprocessing_summary.json` sau cùng, rồi chạy `verify_published_outputs()` trước khi xóa `.bak`.
  - Lỗi dự kiến được chuẩn hóa sạch (không lộ đường dẫn cục bộ, transcript, `local_key`, chuỗi Pydantic hay traceback thô) và phân tách rõ: lỗi trước commit (`publish_failed` sau rollback sạch), lỗi rollback (`publish_rollback_incomplete`, giữ nguyên `.bak` để người phụ trách kiểm tra thủ công trước khi chạy tiếp; tuyệt đối **không** hướng dẫn tự động xóa khóa tiến trình đang chạy hoặc xóa hàng loạt file backup), và lỗi dọn backup sau khi bộ kết quả mới đã công bố/xác minh thành công (`post_commit_backup_cleanup_error`). Lưu ý: `os.replace` chỉ nguyên tử cho từng tệp riêng lẻ; `preprocessing_summary.json` (công bố cuối) + `verify_published_outputs()` là chốt kiểm định tính toàn vẹn của cả bộ đầu ra.
  - **Bảng xử lý lỗi thường gặp trên CLI (mã thoát `0` / `1` / `2`):**
    - Mã `2`: sai cú pháp cờ hoặc xung đột `--export-parquet`/`--no-parquet`, lỗi đọc/cú pháp YAML hoặc đường dẫn vi phạm bảo vệ an toàn (`ValidationError`), thiếu `pyarrow` khi bật Parquet (`missing_pyarrow`). Khắc phục: sửa YAML/cờ, truyền `--no-parquet`, hoặc cài `pyarrow>=16.0`.
    - Mã `1`: nguồn `manifest_incomplete` / `source_modified_after_verification` / `output_lock_conflict` / lỗi cache (`cache_missing`, `cache_version_mismatch`, `cache_extraction_config_mismatch`, `cache_manifest_mismatch`, `cache_changed_during_run`) / lỗi publish. Khắc phục: kiểm tra tiến trình khác đang giữ `.preprocessing.lock`, chạy lại bỏ `--from-interim` để dựng cache mới, hoặc kiểm tra `.bak` nếu gặp `publish_rollback_incomplete`.
- **Ví dụ chạy CLI từ thư mục gốc (`scripts/run_preprocessing.py` — Exit `0`: thành công/`--help`, `1`: lỗi nguồn/cache/nhất quán/I/O, `2`: lỗi cú pháp/cấu hình/thiếu `pyarrow`):**

```powershell
.\.venv\Scripts\python.exe scripts/run_preprocessing.py --help
.\.venv\Scripts\python.exe scripts/run_preprocessing.py --limit 10
.\.venv\Scripts\python.exe scripts/run_preprocessing.py --limit 10 --from-interim
.\.venv\Scripts\python.exe scripts/run_preprocessing.py --limit 10 --skip-sha256
.\.venv\Scripts\python.exe scripts/run_preprocessing.py --config configs/preprocessing.example.yaml --local-config configs/preprocessing.local.yaml
.\.venv\Scripts\python.exe scripts/run_preprocessing.py --from-interim --no-parquet
.\.venv\Scripts\python.exe scripts/run_preprocessing.py --from-interim --export-parquet
```

---

## 3. Danh sách Nhiệm vụ Triển khai Phase 02 (Checklist theo Thứ tự)

### Bước 1: Thiết lập môi trường & Hợp đồng dữ liệu (Foundation & Contracts)
- [x] Tạo môi trường ảo `.venv` độc lập tại gốc `VOV-TopicLens/.venv/` (không chạm `vov_data_collector/.venv/`), chốt phiên bản gói trong [`requirements.txt`](requirements.txt) và [`requirements-dev.txt`](../requirements-dev.txt).
- [x] Định nghĩa đầy đủ Pydantic models trong [`schemas.py`](schemas.py) (`ManifestRecord`, `InterimRecord`, `ProcessedRecord`, `SummaryReport`, 28 cờ `QualityFlag`, bảo vệ ghi nguyên tử JSON Schema trong `schemas/`) và sinh tự động [`schemas/preprocessed_record.schema.json`](../schemas/preprocessed_record.schema.json).
- [x] Tạo cấu hình mẫu [`configs/preprocessing.example.yaml`](../configs/preprocessing.example.yaml) (`seed: 42`, ngưỡng baseline ban đầu) và hoàn thiện [`config.py`](config.py) theo thứ tự ưu tiên `CLI > local YAML > example YAML` kèm kiểm tra an toàn đường dẫn & chống xung đột đầu ra.
- [x] Hoàn thiện lazy re-export trong [`__init__.py`](__init__.py) (không phát sinh `RuntimeWarning`), tạo CLI skeleton [`scripts/run_preprocessing.py`](../scripts/run_preprocessing.py), các module skeleton Bước 2–7 và bộ kiểm thử tổng hợp Bước 1 (`test_config.py`, `test_schemas.py`).

### Bước 2: Đọc dữ liệu chỉ đọc & Kiểm định toàn vẹn đầu vào (`io_manifest.py`)
- [x] Xây dựng loader đọc `manifest.jsonl` từ `vov_data_collector/data/` ở chế độ chỉ đọc tuyệt đối và phát hiện trùng lặp `local_key` / `record_id`.
- [x] Kiểm tra tính hợp lệ của các trường metadata bắt buộc trên từng dòng manifest (kể cả phát hiện `status == "ok"` thiếu `path`/`bytes`/`sha256` qua `is_incomplete_ok_entry`) và trích xuất an toàn `existing_category` theo cấu hình cục bộ.
- [x] Đối chiếu các tệp `original`, `edited`, `audio` có `status == "ok"`: xác minh tệp tồn tại trên đĩa, khớp kích thước `bytes` và khớp mã băm `sha256` (hỗ trợ `--skip-sha256` cho chạy thử).
- [x] Ghi nhận mọi trường hợp thiếu tệp, `status` là `unavailable`/`error`, hoặc sai lệch `sha256` vào `FileVerificationState` và `quality_flags` thay vì làm dừng pipeline hay chỉnh sửa dữ liệu thô.

### Bước 3: Trích xuất DOCX & Phát hiện tệp rỗng/hỏng (`docx_extractor.py`)
- [x] Dùng `python-docx` trích xuất sạch cả đoạn văn (`paragraphs`) lẫn bảng (`tables`) theo đúng thứ tự thân tài liệu cho cả `original` và `edited` (loại bỏ trùng ô do merge cell).
- [x] Bắt tường minh các lỗi cấu trúc ZIP/XML hỏng (`BadZipFile`, lỗi parse XML), lỗi mã hóa ký tự, tài liệu rỗng hoặc quá ngắn.
- [x] Gắn `quality_flags` chuẩn hóa (`corrupt_original_docx`, `corrupt_edited_docx`, `empty_original`, `empty_edited`, `too_short_original`, `too_short_edited`...).

### Bước 4: Chuẩn hóa Unicode & Văn bản tiếng Việt (`normalizer.py`)
- [x] Triển khai `normalize_basic_text` / `normalize_display_text` và `normalize_title`: chuẩn hóa Unicode NFC, làm sạch khoảng trắng thừa, ký tự ẩn/điều khiển (`\u200b`, `\u00a0`, `\ufeff`, `\u00ad`) và dấu xuống dòng mà vẫn giữ nguyên tín hiệu nội dung và đặc trưng lỗi ASR.
- [x] Triển khai `normalize_for_exact_match` / `normalize_for_exact_dedup`: NFC + chữ thường + gom khoảng trắng (giữ nguyên dấu câu).
- [x] Triển khai `normalize_for_near_match` / `normalize_for_near_dedup`: hỗ trợ tùy chọn lược dấu câu `P*` cho bước shingling/so khớp mờ, cùng chuẩn hóa cấp bản ghi (`normalize_record`, `iter_normalized_records`) và tính lại cờ `empty_*` / `too_short_*`.

### Bước 5: Căn chỉnh cặp `original` ↔ `edited` & Tính chỉ số chất lượng (`quality.py`)
- [x] Ghép cặp `original` (ASR) và `edited` theo cùng `local_key`, xử lý đầy đủ mọi tổ hợp thiếu một trong hai bản (`both_usable`, `original_only`, `edited_only`, `neither_usable`).
- [x] Tính đầy đủ chỉ số chất lượng đơn bản ghi cho cả `original` và `edited` (`char_count_*`, `word_count_*`, `word_repetition_ratio_*`, `non_vietnamese_char_ratio_*`).
- [x] Với các bản ghi có `has_paired_transcripts=True`, tính `pair_char_similarity` (`fuzz.ratio / 100.0`), `pair_cer_proxy`, `pair_wer_proxy` (`edited` làm reference) và `pair_length_ratio`, cùng cập nhật 4 cờ chất lượng Bước 5.

### Bước 6: Khử trùng lặp chính xác & gần đúng (`deduplicator.py`)
- [x] **Trùng lặp chính xác:** Tính SHA-256 (`exact_text_hash`) trên kết quả `normalize_for_exact_dedup` với chính sách ưu tiên `original` hợp lệ, fallback sang `edited` hợp lệ.
- [x] **Trùng lặp gần đúng:** Dùng **MinHash LSH (`datasketch`)** kết hợp xác minh cặp ứng viên bằng **`rapidfuzz`** (`fuzz.ratio / 100.0 >= near_dup_verify_ratio`) và gom cụm bắc cầu bằng **Union-Find**.
- [x] **Cô lập bản ghi rỗng/hỏng:** Bản ghi không có text dùng được nhận `dedup_source_variant="none"`, `exact_text_hash=null`, `duplicate_cluster_size=1`, `duplicate_match_type="unique"` và `duplicate_cluster_id` riêng biệt.
- [x] **Gán `duplicate_cluster_id` tất định:** Sắp xếp cụm theo `min(local_key)` và gắn đúng `duplicate_match_type` (`unique` / `exact` / `near`).

### Bước 7: Xuất dữ liệu hai tầng & CLI điều phối (`exporter.py`, `pipeline.py`, `scripts/run_preprocessing.py`)
- [x] **Tầng `data/interim/`:** Xuất `InterimCacheRecord` (`INTERIM_SCHEMA_VERSION = "2.0.0"`, bảo toàn `*_effective_text`, `raw_text`, `basic_text`, `outcome`, `skip_reason` và `InterimCacheMetadata`) ra JSONL bằng ghi nguyên tử (`.tmp` → `replace`).
- [x] **Tầng `data/processed/`:** Xuất `ProcessedRecord` ra JSONL (và Parquet tùy chọn qua `pyarrow`; cô lập kết quả `--limit` / `--skip-sha256` sang thư mục `trial/`).
- [x] Xuất `SummaryReport` JSON chỉ chứa số đếm tổng hợp, checksum đầu ra và `SafeConfigSnapshot` (không chứa transcript, `title`, `visible_cells` hay đường dẫn cục bộ).
- [x] Hoàn thiện CLI [`scripts/run_preprocessing.py`](../scripts/run_preprocessing.py) nối với `run_pipeline` / `run_preprocessing_pipeline` (bao gồm kiểm tra tương thích `--from-interim` và `verify_published_outputs`).

### Bước 8: Kiểm thử tổng hợp, Chất lượng code & Đồng bộ tài liệu
- [x] Hoàn thiện đầy đủ unit test, integration test và CLI E2E test trong `tests/preprocessing/` (`test_config.py`, `test_schemas.py`, `test_io_manifest.py`, `test_docx_extractor.py`, `test_normalizer.py`, `test_quality.py`, `test_deduplicator.py`, `test_exporter.py`, `test_pipeline.py`, `test_cli.py`, `test_pipeline_e2e.py`) bằng **100% dữ liệu tổng hợp**.
- [x] Vượt qua toàn bộ `pytest` trên môi trường tối thiểu JSONL (`259 passed, 6 skipped` sau khi bổ sung test `<w:altChunk>`; `6` ca Parquet thật dùng `pytest.importorskip` bỏ qua do `.venv` thiếu `pyarrow`), `ruff check`, `ruff format --check`.
- [x] Cập nhật lại tài liệu này (kèm ma trận kiểm định Bước 01–07 và checklist nghiệm thu thực tế), bảng tiến độ tại [`README.md`](../README.md), [`research/roadmap.md`](../research/roadmap.md), [`research/methodology.md`](../research/methodology.md) và ghi nhận kết quả vào [`research/experiment_log.md`](../research/experiment_log.md).
- [x] Kiểm tra vệ sinh Git từ thư mục gốc (`git status --short`, `git diff --check`, `git diff --cached --name-only`, `git diff --cached --check`, `git check-ignore -v`, `git ls-files`).

---

## 4. Ma trận Kiểm định Bước 01–07 (Dữ liệu Tổng hợp)

| Phần | Điều cần chứng minh | Test cụ thể tiêu biểu | Loại | Nguồn dữ liệu / Mô phỏng | Trạng thái & Khoảng trống |
| --- | --- | --- | --- | --- | --- |
| **01 · Config & Schema** | `CLI > local > example`; cờ vắng giữ YAML; `record_id` không đụng tiền tố; chặn đường dẫn/alias/đích bất hợp lệ; đồng bộ JSON Schema | `test_config.py`, `test_schemas.py` | Unit | YAML/fixture tổng hợp; mô phỏng `normcase` POSIX & `pyarrow=None` | **Đạt.** Nhánh Parquet với YAML bật chỉ chạy thật khi cài `pyarrow` |
| **02 · Manifest** | Băm SHA-256 trên byte nguồn; bắt JSON hỏng, trùng key lồng, trùng `local_key`, đổi nguồn giữa lúc đọc; hỗ trợ `limit` & `skip`; không rớt record thiếu/lỗi file | `test_io_manifest.py` | Unit + Integration | Tệp giả trong `tmp_path` + `make_dir_link`; mô phỏng race `manifest` giữa chừng | **Đạt.** Sẵn sàng kiểm định manifest VOV thật |
| **03 · DOCX** | Đoạn văn + bảng đúng thứ tự, ô gộp, bảng lồng/trống; phát hiện ZIP/XML hỏng, đổi file sau Bước 2; giữ bên còn lại khi 1 bên hỏng; không mở audio bằng parser DOCX | `test_docx_extractor.py` | Unit + Integration | DOCX giả tạo qua `python-docx` / `BytesIO` + XML lỗi tổng hợp | **Đạt.** Giới hạn đã ghi: chỉ đọc thân `w:body` |
| **04 · Chuẩn hóa** | NFC/NFD, khoảng trắng, control chars, giữ hoa/dấu/xuống dòng/lỗi ASR; phân biệt `None` vs `""`; `table_cell_separator` tùy chỉnh không nuốt dấu `\|` thật | `test_normalizer.py` | Unit + Integration | Chuỗi tiếng Việt tổng hợp nhiều biến thể + bảng `effective_text` | **Đạt.** Thuần bộ nhớ, tất định theo `seed`/locale |
| **05 · Quality** | Đủ 4 nhóm `pair_alignment`; đếm `char`/`word` trên `basic`, tỷ lệ & `pair_*` trên `effective`; ngưỡng `>`; 4 `null` khi thiếu cặp; proxy có thể `> 1`; giữ cờ upstream | `test_quality.py` | Unit + Integration | Bảng tính tay cố định + 4 tổ hợp thiếu/lỗi tổng hợp | **Đạt.** Không đổi thuật toán hay làm tròn số liệu |
| **06 · Dedup** | Ưu tiên `original` rồi fallback `edited`; `"none"` thành singleton; exact SHA-256, near LSH+`fuzz.ratio`, bắc cầu Union-Find; ID ổn định qua 10 lần xáo trộn & `PYTHONHASHSEED`; diagnostics khớp | `test_deduplicator.py` | Unit + Benchmark tổng hợp | Bộ 10 bản ghi đáp án cố định + 30 văn bản tổng hợp (`Char` vs `Word` 5-gram) | **Đạt.** Candidate recall trên 30 mẫu tổng hợp không suy rộng thành độ chính xác VOV thật |
| **07 · Xuất & CLI** | Tương đương `fresh` vs `--from-interim`, từ chối cache đổi nguồn/ngữ cảnh, cô lập `trial/`, rollback đa lỗi, lock đồng thời, `output_files` đầy đủ, UTF-8/LF, kiểm định schema JSON thô trước Pydantic, nhất quán cụm & `TOO_SHORT`, CLI `0`/`1`/`2`, riêng tư sentinel (gồm `\\` & POSIX) | `test_exporter.py`, `test_pipeline.py`, `test_cli.py`, `test_pipeline_e2e.py` | Unit + Integration + E2E subprocess | Repo tạm cô lập với 10 bản ghi (`14413` B, `6` cụm); mô phỏng `os.write`/`unlink`/`os.replace` lỗi & `os.lstat` symlink khi OS chặn privilege | **Đạt** cho JSONL trên `.venv` tối thiểu; **skip** `6` ca cần `pyarrow` thật (`4` unit/integration + `2` E2E `both`/`parquet_only`) do `.venv` offline chưa cài `pyarrow` |

---

## 5. Minh họa Schema Đầu ra (Dữ liệu Tổng hợp)

```json
{
  "record_id": "rec_000000000000000000000000",
  "local_key": "000000000000000000000000",
  "duplicate_cluster_id": "dup_0001",
  "duplicate_cluster_size": 1,
  "duplicate_match_type": "unique",
  "dedup_source_variant": "original",
  "has_original_docx": true,
  "has_edited_docx": true,
  "has_audio": true,
  "original_text": "Bản tin thời sự tổng hợp về tình hình sản xuất nông nghiệp tại đồng bằng sông Cửu Long.",
  "edited_text": "Bản tin thời sự tổng hợp về tình hình sản xuất nông nghiệp tại Đồng bằng sông Cửu Long.",
  "quality_flags": [],
  "char_count_original": 87
}
```

---

## 6. Lưu ý Kiến trúc & Nguyên tắc An toàn (Guardrails)

1. **Không làm sạch quá tay lên `original_text`:** Chỉ chuẩn hóa Unicode NFC, khoảng trắng và ký tự lỗi định dạng. Tuyệt đối **không** sửa lỗi chính tả, viết lại câu hay xóa lỗi nhận dạng ASR trên `original_text`, vì Giai đoạn 08 (RQ5) cần đo mức suy giảm hiệu năng do lỗi ASR thực tế so với `edited_text`.
2. **Không loại bỏ bản ghi lỗi/thiếu ngay ở Giai đoạn 02:** Giữ nguyên toàn bộ bản ghi trong phạm vi manifest đã xác minh ở đầu ra kèm `quality_flags` rõ ràng để Giai đoạn 03 (EDA) thống kê chính xác dữ liệu thiếu/hỏng. Việc lọc mẫu đạt chuẩn sẽ thực hiện ở Giai đoạn 05 khi chia tập.
3. **Bảo toàn nhãn danh mục cũ từ `visible_cells`:** Trích xuất `existing_category` qua cấu hình cục bộ `configs/preprocessing.local.yaml` (git-ignored), không đưa toàn bộ `visible_cells` hay `note` xuống đầu ra.
4. **Tuân thủ tuyệt đối quy tắc bảo toàn dữ liệu ([`AGENTS.md`](../AGENTS.md)):**
   - Không sửa, xóa, di chuyển hoặc ghi đè `vov_data_collector/data/`, `state.sqlite3`, `manifest.jsonl`, `selectors.json` hay `vov_data_collector/.venv/`.
   - Giữ toàn bộ đầu ra tại `data/interim/` và `data/processed/` cục bộ và bị loại trừ khỏi Git; không commit tệp `.docx`, dữ liệu thật hay đoạn trích transcript lên Git.

---

## 7. Kết quả Nghiệm thu Thực tế Chính thức (`Official Run` — Hoàn tất)

Sau khi kiểm chứng theo từng nấc an toàn trên dữ liệu cục bộ (`Trial 10`: phát hiện và khắc phục triệt để cấu trúc `<w:altChunk>` MHTML/HTML tại bản `1.1.0` → `10/10` cặp đạt; `Trial 100`: `100/100` DOCX `original`/`edited` trích xuất thành công, `0` cờ lỗi, `99` cụm), lượt chạy chính thức (`Official Run`) toàn bộ snapshot Giai đoạn 01 đã hoàn tất vào ngày `2026-12-16 UTC` (cùng cấu hình baseline `configs/preprocessing.example.yaml`, `seed=42`, `skip_sha256=false`, `limit=null`, `existing_category_enabled=false`, `export_jsonl=true`, `export_parquet=false`).

### 7.1. Thông số sản phẩm đầu ra hai tầng (`data/interim/` và `data/processed/`)

| Tệp đầu ra (cục bộ, git-ignored) | Vai trò & Phiên bản | Dung lượng (bytes) | Số bản ghi / Trạng thái | Ghi chú kiểm định |
| --- | --- | ---: | --- | --- |
| `data/interim/records_interim.jsonl` | Cache văn bản thô & `basic` + `effective` (`INTERIM_SCHEMA_VERSION = "2.0.0"`) | `85.594.992` (~`81,63 MiB`) | `2.611` dòng | Giữ nguyên từng byte (bất biến) khi chạy `--from-interim` |
| `data/interim/records_interim.meta.json` | Metadata & vân tay nguồn/cấu hình cache (`EXTRACTION_LOGIC_VERSION = "1.1.0"`) | `794` | `official_complete` (`limit = null`) | Khớp `interim_jsonl_bytes` và `interim_jsonl_sha256`; không đổi khi `--from-interim` |
| `data/processed/records_v1.jsonl` | Tập dữ liệu chuẩn đầu vào cho Phase 03 EDA (`SCHEMA_VERSION = "1.0.0"`) | `43.820.300` (~`41,79 MiB`) | `2.611` bản ghi (`0` rớt dòng) | SHA-256 của `fresh` và `--from-interim` **khớp tuyệt đối từng byte** |
| `data/processed/preprocessing_summary.json` | Báo cáo thống kê & kiểm định tổng hợp sạch | `101` dòng JSON | `is_trial_run = false` | Đã qua kiểm định checksum bộ 3 artifact |

### 7.2. Thống kê theo loại tệp (`modalities`), cờ chất lượng và khử trùng lặp

| Loại dữ liệu | Hợp lệ trên manifest (`ok`) | Trạng thái khác từ Phase 01 | Tồn tại & Qua SHA-256 | Trích xuất DOCX thành công |
| --- | ---: | --- | ---: | ---: |
| `original` (DOCX ASR) | `2.605` (`99,77%`) | `6` `error` | `2.605 / 2.605` | **`2.605 / 2.605` (`100%`)** |
| `edited` (DOCX biên tập) | `2.569` (`98,39%`) | `13` `unavailable`, `26` `error`, `3` `missing` | `2.569 / 2.569` | **`2.569 / 2.569` (`100%`)** |
| `audio` (MP3) | `2.151` (`82,38%`) | `21` `error`, `439` `missing` | `2.151 / 2.151` | `None` *(không giải mã audio ở GĐ 02)* |

- **Tổng hợp cờ chất lượng (`flagged_records = 513 / 2.611`):**
  - *Cờ từ nguồn GĐ 01:* `missing_audio` (`439`), `error_edited` (`26`), `error_audio` (`21`), `unavailable_edited` (`13`), `error_original` (`6`), `missing_edited` (`3`).
  - *Cờ trích xuất DOCX GĐ 02:* `0` `corrupt_original_docx`, `0` `corrupt_edited_docx`, `0` `empty_original`, `0` `empty_edited`.
  - *Cờ chất lượng nội dung (`min_char_length=50`, `high_non_vn=0.15`, `high_rep=0.30`):* `too_short_original` (`11`), `too_short_edited` (`12`), `high_non_vn_ratio_original` (`1`), `high_non_vn_ratio_edited` (`2`), `0` `high_repetition_*`.
- **Khử trùng lặp tất định (`deduplication`):**
  - Tổng số cụm: **`2.521` cụm** (từ `2.611` bản ghi), **`0` bản ghi không có văn bản** (`empty_or_unusable_records = 0` — cả 6 bản ghi lỗi `original` đều fallback sang `edited` hợp lệ).
  - Phân bố loại cụm: `2.444` cụm đơn (`singleton`), **`67` cụm trùng chính xác (`exact`)**, **`10` cụm trùng gần đúng (`near`)**; tổng **`167` bản ghi (`6,40%`)** thuộc các cụm nhiều thành viên.
  - Biểu đồ kích thước cụm (`cluster_size_histogram`): `{"1": 2444, "2": 70, "3": 5, "4": 1, "8": 1}` *(tổng cụm = `2.521`; tổng thành viên = `2.444 + 70×2 + 5×3 + 1×4 + 1×8 = 2.611`)*.
- **Lưu ý chuyển giao sang Giai đoạn 03 (EDA):** Cần kiểm toán riêng `1` cụm kích thước `8` và `1` cụm kích thước `4` (để xác nhận phát lại thật hay nối bắc cầu LSH), đồng thời lưu ý `existing_category_enabled=false` trong lượt này (có thể cấu hình `cell_index` ở `configs/preprocessing.local.yaml` nếu cần trích xuất nhãn danh mục cũ về sau).

---

## 8. Tiêu chí Nghiệm thu (Definition of Done)

- [x] Toàn bộ kiểm thử `pytest` (`259 passed, 6 skipped` trên dữ liệu tổng hợp) và kiểm tra `ruff` đạt trên môi trường tối thiểu, không có rò rỉ dữ liệu nhạy cảm trong `git diff`.
- [x] Tài liệu module (gồm ma trận kiểm định & số liệu nghiệm thu chính thức), bảng tiến độ ở [`README.md`](../README.md), [`research/roadmap.md`](../research/roadmap.md), [`research/methodology.md`](../research/methodology.md) và [`research/experiment_log.md`](../research/experiment_log.md) đã được cập nhật đúng thực tế.
- [x] Pipeline chạy tái lập (`seed=42`) từ đầu đến cuối trên toàn bộ `2.611` bản ghi cục bộ của Giai đoạn 01 (`fresh` khớp từng byte với `--from-interim`) mà không làm thay đổi `vov_data_collector/data/`.
- [x] `100%` bản ghi đầu ra thật (`2.611 / 2.611`) trong `data/processed/records_v1.jsonl` vượt qua kiểm định Pydantic/JSON Schema và có `duplicate_cluster_id` tất định (`2.521` cụm) phục vụ Giai đoạn 03 (EDA).

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
