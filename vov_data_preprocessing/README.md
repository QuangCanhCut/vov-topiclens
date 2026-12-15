# VOV Data Preprocessing (`vov_data_preprocessing`)

**Trạng thái:** Sẵn sàng triển khai (Chưa viết mã nguồn) — Giai đoạn 02 của [VOV-TopicLens](../README.md)

---

## 1. Tổng quan & Hiện trạng

`vov_data_preprocessing` chịu trách nhiệm chuyển đổi dữ liệu thô trong `vov_data_collector/data/` (truy cập **chỉ đọc tuyệt đối**) thành các bản ghi JSONL (và tùy chọn Parquet) đã kiểm định, chuẩn hóa tiếng Việt, khử trùng lặp và đúng schema tại `data/interim/` và `data/processed/`.

- **Hiện trạng đầu vào (Giai đoạn 01 — Hoàn tất):** Kho dữ liệu thô cục bộ hiện có **2.611 bản ghi** (`2.605` tệp `original` DOCX, `2.569` tệp `edited` DOCX, `2.151` tệp `audio`), kèm `state.sqlite3` và `manifest.jsonl` (mỗi dòng gồm `local_key`, `title`, `visible_cells` và `files` chứa `path`, `bytes`, `sha256`, `status`, `note`).
- **Hiện trạng Giai đoạn 02:** Mới có khung thư mục, tài liệu này và danh sách thư viện ứng viên đang comment trong [`requirements.txt`](requirements.txt). Chưa có mã nguồn xử lý, chưa có schema trong [`schemas/`](../schemas/README.md), chưa có CLI trong [`scripts/`](../scripts/README.md) và chưa có bộ kiểm thử trong [`tests/`](../tests/README.md).
- **Vai trò chiến lược trong pipeline:**
  1. Cung cấp dữ liệu sạch cùng thống kê thiếu/lỗi làm đầu vào trực tiếp cho **Giai đoạn 03 (EDA)** nhằm tạo bằng chứng thực nghiệm chốt Taxonomy v1.0 ở **Giai đoạn 04**.
  2. Sinh trường `duplicate_cluster_id` tất định và gắn chặt cặp transcript `original` ↔ `edited` theo `local_key`, bảo đảm **Giai đoạn 05** chia tập `Gold Train/Val/Test` và `Unlabeled Pool` không bị rò rỉ dữ liệu.

### Luồng dữ liệu dự kiến

Giữ nguyên 100% tệp `.docx` gốc (không chuyển sang các tệp `.txt` rời) và xử lý theo luồng:

```text
vov_data_collector/data/          (Chỉ đọc — giữ nguyên .docx gốc, audio, state.sqlite3, manifest.jsonl)
        │
        ▼  Trích xuất DOCX + kiểm định SHA-256 / phát hiện rỗng-hỏng + chuẩn hóa cơ bản
data/interim/                     (JSONL trung gian cục bộ, git-ignored)
        │
        ▼  Chuẩn hóa NFC + căn chỉnh original/edited + chỉ số chất lượng + duplicate_cluster_id
data/processed/                   (JSONL chuẩn + tùy chọn Parquet + báo cáo tổng hợp không chứa transcript)
```

### Quy ước làm việc tại máy cục bộ

- **Thư mục làm việc:** Luôn đứng tại thư mục gốc `VOV-TopicLens/` khi chạy code, CLI điều phối, `pytest`, `ruff` và toàn bộ lệnh Git (theo [`AGENTS.md`](../AGENTS.md)).
- **Môi trường ảo:** Tạo `.venv` riêng cho pipeline phân tích/tiền xử lý (tại gốc `VOV-TopicLens/.venv/` hoặc tách riêng cho Giai đoạn 02), **tuyệt đối không** sửa đổi hay dùng chung `vov_data_collector/.venv/`.

---

## 2. Danh sách Nhiệm vụ Triển khai Phase 02 (Checklist theo Thứ tự)

### Bước 1: Thiết lập môi trường & Hợp đồng dữ liệu (Foundation & Contracts)
- [ ] Tạo môi trường ảo `.venv` độc lập (không chạm `vov_data_collector/.venv/`), mở comment và pin phiên bản các gói cần thiết trong [`requirements.txt`](requirements.txt) (`python-docx`, `pydantic`, `rapidfuzz`, `datasketch`, `tqdm`; bổ sung `pandas`/`pyarrow` nếu xuất Parquet), đồng thời cài công cụ dev từ [`requirements-dev.txt`](../requirements-dev.txt) (`pytest`, `ruff`).
- [ ] Định nghĩa Pydantic model và xuất JSON Schema chuẩn trong [`schemas/`](../schemas/README.md) cho bản ghi tiền xử lý, bao gồm 4 nhóm trường:
  - *Định danh & gom cụm:* `record_id`, `local_key`, `duplicate_cluster_id`, `exact_text_hash`.
  - *Metadata đối chiếu (phục vụ EDA & kiểm toán nhãn cũ ở GĐ 03):* `title`, cờ hiện diện `has_original_docx`, `has_edited_docx`, `has_audio`, trạng thái tệp từ manifest và trường danh mục hệ thống cũ trích từ `visible_cells` (nếu có và an toàn bảo mật).
  - *Nội dung văn bản:* `original_text`, `edited_text` sau chuẩn hóa và metadata độ dài.
  - *Chất lượng & sai khác:* `quality_flags`, `char_count_*`, `word_count_*`, chỉ số chất lượng heuristic và chỉ số sai khác giữa `original` và `edited`.
- [ ] Tạo tệp cấu hình mẫu `configs/preprocessing.example.yaml` (bổ sung cho [`configs/project.example.yaml`](../configs/project.example.yaml)) quản lý đường dẫn tương đối, ngưỡng độ dài tối thiểu, ngưỡng MinHash/similarity cho near-duplicate và `seed: 42`.

### Bước 2: Đọc dữ liệu chỉ đọc & Kiểm định toàn vẹn đầu vào
- [ ] Xây dựng loader đọc `manifest.jsonl` từ `vov_data_collector/data/` ở chế độ chỉ đọc tuyệt đối.
- [ ] Kiểm tra tính hợp lệ của các trường metadata bắt buộc trên từng dòng manifest.
- [ ] Đối chiếu các tệp `original`, `edited`, `audio` có `status == "ok"`: xác minh tệp tồn tại trên đĩa, khớp kích thước `bytes` và khớp mã băm `sha256`.
- [ ] Ghi nhận mọi trường hợp thiếu tệp, `status` là `unavailable`/`error`, hoặc sai lệch `sha256` vào `quality_flags` thay vì làm dừng pipeline hay chỉnh sửa dữ liệu thô.

### Bước 3: Trích xuất DOCX & Phát hiện tệp rỗng/hỏng
- [ ] Dùng `python-docx` trích xuất sạch cả đoạn văn (`paragraphs`) lẫn bảng (`tables`) theo đúng thứ tự tài liệu cho cả `original` và `edited`.
- [ ] Bắt tường minh các lỗi cấu trúc ZIP/XML hỏng (`BadZipFile`, lỗi parse XML), lỗi mã hóa ký tự, tài liệu rỗng hoặc quá ngắn.
- [ ] Gắn `quality_flags` chuẩn hóa (ví dụ: `corrupt_original_docx`, `corrupt_edited_docx`, `empty_original`, `too_short_original`, `missing_edited`, `missing_audio`, `sha256_mismatch`...).

### Bước 4: Chuẩn hóa Unicode & Văn bản tiếng Việt
- [ ] Chuẩn hóa toàn bộ văn bản về chuẩn **Unicode NFC** (`unicodedata.normalize("NFC", text)`) để thống nhất dấu thanh tiếng Việt (NFD vs. NFC).
- [ ] Làm sạch khoảng trắng thừa, ký tự điều khiển (control chars, zero-width space `\u200b`, NBSP `\u00a0`), chuẩn hóa dấu xuống dòng và các dấu câu lỗi hiển thị.
- [ ] Xử lý/lọc nhẹ các đoạn template lặp vô nghĩa (nếu phát hiện khi kiểm tra) nhưng giữ nguyên tín hiệu nội dung và đặc trưng lỗi ASR.

### Bước 5: Căn chỉnh cặp `original` ↔ `edited` & Tính chỉ số chất lượng
- [ ] Ghép cặp `original` (ASR) và `edited` theo cùng `local_key`, xử lý đầy đủ mọi tổ hợp có thể thiếu một trong hai bản (kho thô hiện có `2.605` `original` vs. `2.569` `edited` trên `2.611` bản ghi).
- [ ] Tính các chỉ số chất lượng heuristic cho từng transcript: số ký tự (`char_count`), số từ (`word_count`), tỷ lệ lặp từ/cụm từ (dấu hiệu lặp ASR) và tỷ lệ ký tự/token bất thường ngoài bảng chữ cái tiếng Việt/số/dấu câu chuẩn.
- [ ] Với các bản ghi có đủ cả `original` và `edited`, tính chỉ số sai khác văn bản theo cặp (ví dụ tỷ lệ tương đồng `rapidfuzz`, khoảng cách chỉnh sửa mức ký tự/từ) làm tiền đề cho phân tích chất lượng ASR ở Giai đoạn 03 và RQ5 ở Giai đoạn 08.

### Bước 6: Khử trùng lặp chính xác & gần đúng (`duplicate_cluster_id`)
- [ ] **Trùng lặp chính xác (Exact duplicate):** Tạo bản văn bản chuẩn hóa sâu cho mục đích so khớp (`NFC` + chữ thường + gom khoảng trắng) và tính SHA-256 để gom nhóm các bản ghi giống hệt nhau.
- [ ] **Trùng lặp gần đúng (Near duplicate):** Dùng **MinHash LSH (`datasketch`)** kết hợp xác minh cặp ứng viên bằng **`rapidfuzz`** theo ngưỡng cấu hình trong YAML, sau đó gom cụm bắc cầu bằng **Union-Find** (connected components).
- [ ] **Gán `duplicate_cluster_id` tất định (deterministic):** Sắp xếp cụm theo `local_key` nhỏ nhất trong cụm để mọi lần chạy lại với cùng dữ liệu đều cho ra đúng một mã cụm nhất quán.
- [ ] Quy định rõ chính sách chọn văn bản đại diện để phân cụm (ví dụ: ưu tiên `original_text` đã chuẩn hóa để nhất quán trên toàn corpus, fallback sang `edited_text` nếu thiếu `original`).

### Bước 7: Xuất dữ liệu hai tầng & CLI điều phối
- [ ] **Tầng `data/interim/`:** Xuất dữ liệu sau trích xuất DOCX + kiểm định toàn vẹn + chuẩn hóa cơ bản ra JSONL (ghi nguyên tử qua tệp `.tmp` rồi `replace`).
- [ ] **Tầng `data/processed/`:** Xuất tập dữ liệu sạch có phiên bản (JSONL và tùy chọn Parquet) đã có đầy đủ `duplicate_cluster_id`, chỉ số chất lượng và chỉ số căn chỉnh `original`/`edited`.
- [ ] Xuất kèm tệp báo cáo thống kê tổng hợp (chỉ gồm số đếm: tổng bản ghi, số cụm trùng lặp, thống kê `quality_flags`, checksum tệp đầu ra — **tuyệt đối không chứa nội dung transcript**).
- [ ] Viết CLI entrypoint mỏng trong [`scripts/`](../scripts/README.md) (ví dụ `scripts/run_preprocessing.py`) để chạy toàn bộ pipeline bằng một lệnh từ thư mục gốc `VOV-TopicLens/`.

### Bước 8: Kiểm thử tổng hợp, Chất lượng code & Đồng bộ tài liệu
- [ ] Viết unit test và integration test bằng `pytest` trong [`tests/`](../tests/README.md) phủ đủ các thành phần (trích xuất DOCX gồm cả bảng + DOCX hỏng, chuẩn hóa NFC/NFD, kiểm định SHA-256, căn chỉnh cặp, gom cụm exact/near-duplicate và chạy end-to-end). Dùng **100% dữ liệu tổng hợp** (tạo DOCX giả lập trong `tmp_path` và JSON mẫu trong `tests/fixtures/synthetic/`).
- [ ] Bảo đảm type annotations (`Python 3.10+`), docstrings đầy đủ và vượt qua `ruff check`, `ruff format --check` và `pytest`.
- [ ] Cập nhật lại tài liệu này (`vov_data_preprocessing/README.md`), bảng tiến độ tại [`README.md`](../README.md), [`research/roadmap.md`](../research/roadmap.md) và ghi nhận kết quả chạy Phase 02 vào [`research/experiment_log.md`](../research/experiment_log.md) (chỉ ghi số liệu tổng hợp, không dán transcript thật).
- [ ] Kiểm tra vệ sinh Git từ thư mục gốc trước khi commit: `git status --short`, `git diff --cached --name-only`, `git diff --cached --check` và `git check-ignore -v` đối với `data/interim/` và `data/processed/`.

---

## 3. Minh họa Schema Đầu ra (Dữ liệu Tổng hợp)

```json
{
  "record_id": "rec_0001_synthetic",
  "local_key": "000000000000000000000000",
  "duplicate_cluster_id": "dup_0001",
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

## 4. Lưu ý Kiến trúc & Nguyên tắc An toàn (Guardrails)

1. **Không làm sạch quá tay lên `original_text`:** Chỉ chuẩn hóa Unicode NFC, khoảng trắng và ký tự lỗi định dạng. Tuyệt đối **không** sửa lỗi chính tả, viết lại câu hay xóa lỗi nhận dạng ASR trên `original_text`, vì Giai đoạn 08 (RQ5) cần đo mức suy giảm hiệu năng do lỗi ASR thực tế so với `edited_text`.
2. **Không loại bỏ bản ghi lỗi/thiếu ngay ở Giai đoạn 02:** Giữ nguyên toàn bộ `2.611` bản ghi trong đầu ra kèm `quality_flags` rõ ràng để Giai đoạn 03 (EDA) thống kê chính xác dữ liệu thiếu/hỏng. Việc lọc mẫu đạt chuẩn sẽ thực hiện ở Giai đoạn 05 khi chia tập.
3. **Bảo toàn nhãn danh mục cũ từ `visible_cells`:** Kiểm tra cấu trúc `visible_cells` trên máy cục bộ để giữ lại trường danh mục hệ thống cũ phục vụ kiểm toán nhãn (Giai đoạn 03 / RQ1), đồng thời bảo đảm không lưu trường chứa thông tin cá nhân hay dữ liệu nhạy cảm.
4. **Tuân thủ tuyệt đối quy tắc bảo toàn dữ liệu ([`AGENTS.md`](../AGENTS.md)):**
   - Không sửa, xóa, di chuyển hoặc ghi đè `vov_data_collector/data/`, `state.sqlite3`, `manifest.jsonl`, `selectors.json` hay `vov_data_collector/.venv/`.
   - Giữ toàn bộ đầu ra tại `data/interim/` và `data/processed/` cục bộ và bị loại trừ khỏi Git; không commit tệp `.docx`, dữ liệu thật hay đoạn trích transcript lên Git.

---

## 5. Tiêu chí Nghiệm thu (Definition of Done)

- [ ] Pipeline chạy tái lập (`seed=42`) từ đầu đến cuối trên toàn bộ `2.611` bản ghi cục bộ mà không làm thay đổi `vov_data_collector/data/`.
- [ ] `100%` bản ghi đầu ra trong `data/processed/` vượt qua kiểm định Pydantic/JSON Schema và có `duplicate_cluster_id` tất định.
- [ ] Báo cáo thống kê toàn vẹn tệp (SHA-256, tệp hỏng/rỗng, số lượng thiếu từng phương thức, phân bố cụm trùng lặp) được xuất rõ ràng, sẵn sàng cho Giai đoạn 03 (EDA).
- [ ] Toàn bộ kiểm thử `pytest` (trên dữ liệu tổng hợp) và kiểm tra `ruff` đạt `100%`, không có rò rỉ dữ liệu nhạy cảm trong `git diff`.
- [ ] Tài liệu module, bảng tiến độ ở [`README.md`](../README.md), [`research/roadmap.md`](../research/roadmap.md) và [`research/experiment_log.md`](../research/experiment_log.md) đã được cập nhật đúng thực tế.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
