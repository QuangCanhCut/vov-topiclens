# VOV Data Preprocessing (`vov_data_preprocessing`)

**Trạng thái:** Đang triển khai — Đã hoàn tất Bước 1 (Foundation & Data Contracts) và Bước 2 (Manifest Loading & File Integrity Verification); Bước 3–7 ở trạng thái khung (skeleton) — Giai đoạn 02 của [VOV-TopicLens](../README.md)

---

## 1. Tổng quan & Hiện trạng

`vov_data_preprocessing` chịu trách nhiệm chuyển đổi dữ liệu thô trong `vov_data_collector/data/` (truy cập **chỉ đọc tuyệt đối**) thành các bản ghi JSONL (và tùy chọn Parquet về sau) đã kiểm định, chuẩn hóa tiếng Việt, khử trùng lặp và đúng schema tại `data/interim/` và `data/processed/`.

- **Hiện trạng đầu vào (Giai đoạn 01 — Hoàn tất):** Kho dữ liệu thô cục bộ hiện có **2.611 bản ghi** (`2.605` tệp `original` DOCX, `2.569` tệp `edited` DOCX, `2.151` tệp `audio`), kèm `state.sqlite3` và `manifest.jsonl` (mỗi dòng gồm `local_key`, `title`, `visible_cells` và `files` chứa `path`, `bytes`, `sha256`, `status`, `note`).
- **Hiện trạng Giai đoạn 02 (Sau Bước 2):**
  - **Đã triển khai hoàn chỉnh:** Môi trường `.venv/` tại gốc dự án, [`requirements.txt`](requirements.txt), [`configs/preprocessing.example.yaml`](../configs/preprocessing.example.yaml), [`__init__.py`](__init__.py) (lazy re-export theo PEP 562), [`config.py`](config.py) (nạp cấu hình nhiều tầng + bảo vệ đường dẫn & chống xung đột đầu ra), [`schemas.py`](schemas.py) (hợp đồng dữ liệu Pydantic + 28 cờ `QualityFlag`), [`schemas/preprocessed_record.schema.json`](../schemas/preprocessed_record.schema.json), [`io_manifest.py`](io_manifest.py) (đọc streaming `manifest.jsonl` chỉ đọc, kiểm tra an toàn đường dẫn, đối chiếu tồn tại/`bytes`/SHA-256 cho `original`/`edited`/`audio`, trích xuất `existing_category` và bàn giao `VerifiedManifestRecord`), CLI skeleton [`scripts/run_preprocessing.py`](../scripts/run_preprocessing.py) (`--help` và kiểm tra cấu hình), fixture tổng hợp [`tests/fixtures/synthetic/manifest_sample.jsonl`](../tests/fixtures/synthetic/manifest_sample.jsonl), cùng [`tests/preprocessing/conftest.py`](../tests/preprocessing/conftest.py), [`tests/preprocessing/test_config.py`](../tests/preprocessing/test_config.py), [`tests/preprocessing/test_schemas.py`](../tests/preprocessing/test_schemas.py) và [`tests/preprocessing/test_io_manifest.py`](../tests/preprocessing/test_io_manifest.py).
  - **Mới ở trạng thái khung (skeleton — Bước 3–7):** [`docx_extractor.py`](docx_extractor.py), [`normalizer.py`](normalizer.py), [`quality.py`](quality.py), [`deduplicator.py`](deduplicator.py), [`exporter.py`](exporter.py), [`pipeline.py`](pipeline.py) và 6 tệp kiểm thử tương ứng trong `tests/preprocessing/` (`test_docx_extractor.py`, `test_normalizer.py`, `test_quality.py`, `test_deduplicator.py`, `test_exporter.py`, `test_pipeline_e2e.py`).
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
- **Tính nhất quán snapshot một lượt đọc, dòng trắng & `limit`:** `load_manifest_records()` và `load_and_verify_manifest()` mở `manifest.jsonl` một lượt duy nhất ở chế độ chỉ đọc (`rb`), băm SHA-256 theo từng byte thô ngay trong luồng đọc và đối chiếu `fstat`/`stat`/digest sau đọc. Nếu phát hiện tệp manifest bị sửa, thay thế hoặc xóa trong lúc đọc, hàm lập tức báo lỗi `ManifestSourceError` với `error_code="manifest_modified_during_read"` (không dùng `from exc` để tránh lộ đường dẫn nội bộ trong traceback). Khi bật `runtime.limit`, pipeline chỉ kiểm định tài nguyên cho tối đa `N` bản ghi hợp lệ (`duplicate_check_scope="prefix_until_limit"`), đồng thời rút hết phần byte còn lại trên cùng file handle đang mở để tính `source_manifest_sha256` của toàn bộ tệp manifest.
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

### Ba mức chuẩn hóa văn bản (`normalizer.py`) & Quy ước chỉ số (`quality.py`)
1. `normalize_display_text`: Chuẩn hóa Unicode **NFC**, xuống dòng, ký tự điều khiển/zero-width và khoảng trắng thừa; **giữ nguyên chữ hoa/thường, dấu câu và lỗi ASR** trên `original_text`.
2. `normalize_for_exact_dedup`: NFC + chữ thường + gom khoảng trắng, **giữ nguyên dấu câu** để tính `exact_text_hash` (SHA-256).
3. `normalize_for_near_dedup`: Tùy chọn lược dấu câu (`strip_punctuation_for_near_dedup`) riêng cho shingling MinHash và `rapidfuzz`.
4. **Chỉ số chất lượng:** `word_count_*` là đếm từ mức word/khoảng trắng (không phải subword token của PhoBERT/Encoder); `pair_char_similarity = fuzz.ratio(original, edited) / 100.0`; `pair_cer_proxy` và `pair_wer_proxy` lấy `edited` làm reference (có thể `> 1.0`); mẫu số bằng `0` hoặc thiếu một bên thì các chỉ số liên quan nhận `None`.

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
- [ ] Dùng `python-docx` trích xuất sạch cả đoạn văn (`paragraphs`) lẫn bảng (`tables`) theo đúng thứ tự thân tài liệu cho cả `original` và `edited` (loại bỏ trùng ô do merge cell).
- [ ] Bắt tường minh các lỗi cấu trúc ZIP/XML hỏng (`BadZipFile`, lỗi parse XML), lỗi mã hóa ký tự, tài liệu rỗng hoặc quá ngắn.
- [ ] Gắn `quality_flags` chuẩn hóa (`corrupt_original_docx`, `corrupt_edited_docx`, `empty_original`, `empty_edited`, `too_short_original`, `too_short_edited`...).

### Bước 4: Chuẩn hóa Unicode & Văn bản tiếng Việt (`normalizer.py`)
- [ ] Triển khai `normalize_display_text`: chuẩn hóa Unicode NFC, làm sạch khoảng trắng thừa, ký tự điều khiển (`\u200b`, `\u00a0`) và dấu xuống dòng mà vẫn giữ nguyên tín hiệu nội dung và đặc trưng lỗi ASR.
- [ ] Triển khai `normalize_for_exact_dedup`: NFC + chữ thường + gom khoảng trắng (giữ nguyên dấu câu).
- [ ] Triển khai `normalize_for_near_dedup`: hỗ trợ tùy chọn lược dấu câu cho bước shingling/so khớp mờ.

### Bước 5: Căn chỉnh cặp `original` ↔ `edited` & Tính chỉ số chất lượng (`quality.py`)
- [ ] Ghép cặp `original` (ASR) và `edited` theo cùng `local_key`, xử lý đầy đủ mọi tổ hợp thiếu một trong hai bản.
- [ ] Tính đầy đủ chỉ số chất lượng đơn bản ghi cho cả `original` và `edited` (`char_count_*`, `word_count_*`, `word_repetition_ratio_*`, `non_vietnamese_char_ratio_*`).
- [ ] Với các bản ghi có `has_paired_transcripts=True`, tính `pair_char_similarity` (`fuzz.ratio / 100.0`), `pair_cer_proxy`, `pair_wer_proxy` (`edited` làm reference) và `pair_length_ratio`.

### Bước 6: Khử trùng lặp chính xác & gần đúng (`deduplicator.py`)
- [ ] **Trùng lặp chính xác:** Tính SHA-256 (`exact_text_hash`) trên kết quả `normalize_for_exact_dedup` với chính sách ưu tiên `original` hợp lệ, fallback sang `edited` hợp lệ.
- [ ] **Trùng lặp gần đúng:** Dùng **MinHash LSH (`datasketch`)** kết hợp xác minh cặp ứng viên bằng **`rapidfuzz`** (`fuzz.ratio / 100.0 >= near_dup_verify_ratio`) và gom cụm bắc cầu bằng **Union-Find**.
- [ ] **Cô lập bản ghi rỗng/hỏng:** Bản ghi không có text dùng được nhận `dedup_source_variant="none"`, `exact_text_hash=null`, `duplicate_cluster_size=1`, `duplicate_match_type="unique"` và `duplicate_cluster_id` riêng biệt.
- [ ] **Gán `duplicate_cluster_id` tất định:** Sắp xếp cụm theo `min(local_key)` và gắn đúng `duplicate_match_type` (`unique` / `exact` / `near`).

### Bước 7: Xuất dữ liệu hai tầng & CLI điều phối (`exporter.py`, `pipeline.py`, `scripts/run_preprocessing.py`)
- [ ] **Tầng `data/interim/`:** Xuất `InterimRecord` (kèm phiên bản schema, `source_manifest_sha256`, `raw_text` + `basic_text`) ra JSONL bằng ghi nguyên tử (`.tmp` → `replace`).
- [ ] **Tầng `data/processed/`:** Xuất `ProcessedRecord` ra JSONL (cô lập kết quả `--limit` / `--skip-sha256` sang thư mục `trial/`).
- [ ] Xuất `SummaryReport` JSON chỉ chứa số đếm tổng hợp, checksum đầu ra và `SafeConfigSnapshot` (không chứa transcript, `title`, `visible_cells` hay đường dẫn cục bộ).
- [ ] Hoàn thiện CLI [`scripts/run_preprocessing.py`](../scripts/run_preprocessing.py) nối với `run_preprocessing_pipeline` (bao gồm kiểm tra tương thích `--from-interim`).

### Bước 8: Kiểm thử tổng hợp, Chất lượng code & Đồng bộ tài liệu
- [ ] Hoàn thiện đầy đủ unit test & integration test trong `tests/preprocessing/` (`test_io_manifest.py`, `test_docx_extractor.py`, `test_normalizer.py`, `test_quality.py`, `test_deduplicator.py`, `test_exporter.py`, `test_pipeline_e2e.py`) bằng **100% dữ liệu tổng hợp**.
- [ ] Đảm bảo vượt qua toàn bộ `pytest`, `ruff check`, `ruff format --check`.
- [ ] Cập nhật lại tài liệu này, bảng tiến độ tại [`README.md`](../README.md), [`research/roadmap.md`](../research/roadmap.md) và ghi nhận kết quả chạy Phase 02 vào [`research/experiment_log.md`](../research/experiment_log.md).
- [ ] Kiểm tra vệ sinh Git từ thư mục gốc trước khi commit: `git status --short`, `git diff --cached --name-only`, `git diff --cached --check` và `git check-ignore -v`.

---

## 4. Minh họa Schema Đầu ra (Dữ liệu Tổng hợp)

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

## 5. Lưu ý Kiến trúc & Nguyên tắc An toàn (Guardrails)

1. **Không làm sạch quá tay lên `original_text`:** Chỉ chuẩn hóa Unicode NFC, khoảng trắng và ký tự lỗi định dạng. Tuyệt đối **không** sửa lỗi chính tả, viết lại câu hay xóa lỗi nhận dạng ASR trên `original_text`, vì Giai đoạn 08 (RQ5) cần đo mức suy giảm hiệu năng do lỗi ASR thực tế so với `edited_text`.
2. **Không loại bỏ bản ghi lỗi/thiếu ngay ở Giai đoạn 02:** Giữ nguyên toàn bộ `2.611` bản ghi trong đầu ra kèm `quality_flags` rõ ràng để Giai đoạn 03 (EDA) thống kê chính xác dữ liệu thiếu/hỏng. Việc lọc mẫu đạt chuẩn sẽ thực hiện ở Giai đoạn 05 khi chia tập.
3. **Bảo toàn nhãn danh mục cũ từ `visible_cells`:** Trích xuất `existing_category` qua cấu hình cục bộ `configs/preprocessing.local.yaml` (git-ignored), không đưa toàn bộ `visible_cells` hay `note` xuống đầu ra.
4. **Tuân thủ tuyệt đối quy tắc bảo toàn dữ liệu ([`AGENTS.md`](../AGENTS.md)):**
   - Không sửa, xóa, di chuyển hoặc ghi đè `vov_data_collector/data/`, `state.sqlite3`, `manifest.jsonl`, `selectors.json` hay `vov_data_collector/.venv/`.
   - Giữ toàn bộ đầu ra tại `data/interim/` và `data/processed/` cục bộ và bị loại trừ khỏi Git; không commit tệp `.docx`, dữ liệu thật hay đoạn trích transcript lên Git.

---

## 6. Tiêu chí Nghiệm thu (Definition of Done)

- [ ] Pipeline chạy tái lập (`seed=42`) từ đầu đến cuối trên toàn bộ `2.611` bản ghi cục bộ mà không làm thay đổi `vov_data_collector/data/`.
- [ ] `100%` bản ghi đầu ra trong `data/processed/` vượt qua kiểm định Pydantic/JSON Schema và có `duplicate_cluster_id` tất định.
- [ ] Báo cáo thống kê toàn vẹn tệp (SHA-256, tệp hỏng/rỗng, số lượng thiếu từng phương thức, phân bố cụm trùng lặp) được xuất rõ ràng, sẵn sàng cho Giai đoạn 03 (EDA).
- [ ] Toàn bộ kiểm thử `pytest` (trên dữ liệu tổng hợp) và kiểm tra `ruff` đạt `100%`, không có rò rỉ dữ liệu nhạy cảm trong `git diff`.
- [ ] Tài liệu module, bảng tiến độ ở [`README.md`](../README.md), [`research/roadmap.md`](../research/roadmap.md) và [`research/experiment_log.md`](../research/experiment_log.md) đã được cập nhật đúng thực tế.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
