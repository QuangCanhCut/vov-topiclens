# Thư mục Notebooks (`notebooks`)

**Trạng thái:** Đã triển khai **Step 10A (Revision 02)** (4 notebooks sạch + kiểm thử `tests/analysis/test_notebook_hygiene.py` trên dữ liệu synthetic offline). **Chưa chạy** trên bộ báo cáo VOV thật `artifacts/reports/eda_v1/` (chờ **Step 10B** khi chủ dự án cấp phép); **Gate 1 đã đóng (`N/A`)** và **Gates 2–4 đang ở trạng thái `pending`**.

---

## 1. Danh mục 4 Notebooks & Ánh xạ Artifact

| Notebook | Module nguồn | Bảng công khai (`tables/*.csv`) | Biểu đồ (`figures/*.png`) | Gói rà soát cục bộ (`manual_review/*.csv`) | Decision Gate / RQ |
| --- | --- | --- | --- | --- | --- |
| `01_corpus_overview.ipynb` | `corpus_stats` | `corpus_modality_matrix.csv`, `corpus_usability_matrix.csv`, `quality_flags.csv`, `eligibility.csv` | `01_modality_coverage.png`, `02_quality_flags_and_cooccurrence.png` | `quality_anomaly_review.csv` (100% hợp duy nhất `too_short_*` ∪ `high_non_vn_ratio_*`) | Gate 1: `N/A` (đóng) · Chuẩn bị Phase 04–05 |
| `02_transcript_length_and_asr_quality.ipynb` | `transcript_stats`, `token_analysis`, `audio_stats`, `asr_analysis` | `transcript_lengths.csv`, `token_lengths.csv`, `token_overflow.csv`, `tfidf_ngrams.csv`, `qwen_prompt_budget.csv`, `audio_summary.csv`, `audio_correlations.csv`, `asr_divergence_summary.csv`, `asr_template_patterns.csv` | `03_transcript_length_distribution.png`, `04_token_overflow_comparison.png`, `05_audio_duration_and_correlation.png`, `07_asr_divergence_distribution.png` | `asr_divergence_samples.csv` (làm mù 5 dải CER proxy + tỷ lệ độ dài cực đoan) | **Gate 3** (`pending`) · `RQ5` (rà soát ASR độc lập) |
| `03_dedup_audit.ipynb` | `dedup_audit` | `dedup_multi_clusters.csv`, `dedup_intercluster_summary.csv` | `06_dedup_cluster_and_similarity.png` | `dedup_mandatory_clusters.csv`, `dedup_intercluster_review.csv` | **Gate 2** (`pending`) |
| `04_topic_discovery.ipynb` | `topic_discovery` | `topic_model_selection.csv`, `topic_top_keywords.csv` | `08_topic_k_selection_and_sizes.png` | `topic_representatives.csv` (`row_kind=keyword` ↔ `representative`) | **Gate 4** (`pending`) · `RQ1` |

---

## 2. Môi trường, Chọn Kernel & Cách Chạy

1. **Kernel chuẩn:** Chọn interpreter `.venv` tại gốc repository (`.\.venv\Scripts\python.exe`, tên kernel `python3`).
2. **Chế độ offline bắt buộc:** Các notebook tự đặt mặc định `HF_HUB_OFFLINE="1"` và `TRANSFORMERS_OFFLINE="1"`, không tải model hay gọi mạng.
3. **Chạy từ hai thư mục làm việc (CWD):** Mỗi notebook độc lập, tự dò `REPO_ROOT` từ `Path.cwd()` và các thư mục cha (kiểm tra sự tồn tại của `configs/analysis.example.yaml`, `schemas/` và `notebooks/`). Có thể chạy **Run All** từ:
   - Thư mục gốc repository (`VOV-TopicLens/`), hoặc
   - Thư mục `notebooks/` (`VOV-TopicLens/notebooks/`).
4. **Phân biệt hai chế độ chạy ở cell 1:**
   - `EXECUTION_MODE = "official"` *(mặc định)*: chỉ đọc `artifacts/reports/eda_v1/`, cấm `ALLOW_TRIAL_INPUT_FOR_TEST=True`, cấm tự chọn thư mục khác hay tự chạy lại pipeline. Nếu chưa có `eda_v1/`, notebook in hướng dẫn lệnh CLI Step 10B rồi dừng phần đọc (`BUNDLE_READY=False`).
   - `EXECUTION_MODE = "isolated_test"`: chỉ dùng cho kiểm thử tự động trong `tmp_repo` cô lập.
5. **Phạm vi xác minh phiên bản tại cell 1:**
   - Notebook xác minh **Lớp 1** (`eda_manifest.json`, checksum từng byte, schema, nhất quán metadata/summary), **Lớp 2** (`InputFingerprints` từ `load_verified_corpus()`), và **Lớp 3** (`SafeAnalysisConfigSnapshot` và `config_snapshot_sha256` độc lập từ `load_analysis_config()`).
   - **Lớp 4** (tính lại trực tiếp `resource_fingerprints` từ tài nguyên trên đĩa/môi trường như tokenizer, PyVi, stopwords/templates, audio stream SHA-256) được thực hiện ở Step 10B qua CLI `--report-only` hoặc API `can_reuse_artifacts()`.
6. **Thu hồi phiên đọc fail-closed khi chạy lại trên cùng kernel & lọc ngoại lệ:** Cell 1 thu hồi tại chỗ (`in-place`) phiên đọc cũ (`_ACTIVE_BUNDLE_SESSION`), đặt `BUNDLE_READY = False`, dọn các biến trung gian/manual/đối soát do notebook quản lý và khóa tạm mọi hàm đọc (bao gồm cả `_read_verified_bytes_internal`) ngay đầu cell trước mọi lệnh có thể lỗi. Nhờ kiểm tra trạng thái và mã lượt chạy hiện hành **trước khi đọc đĩa**, mọi alias hàm đọc đã lưu từ lượt trước đều bị từ chối bằng `NotebookSafeError("bundle_not_verified")` mà không phát sinh I/O. Các lỗi biên cấu hình/nguồn/artifact/đối soát đều được bọc qua `NotebookSafeError` (giữ mã lỗi chuẩn, ẩn giá trị YAML thô, đường dẫn cá nhân và nội dung nguồn); không dùng `assert` trong code cell. *(Các cell mục tiêu của NB03 cell 7 và NB04 cell 5 cũng tự đọc bảng CSV công khai đã xác minh của lượt hiện tại để tránh `NameError` khi chạy riêng sau cell 1.)*
7. **Đối soát API tùy chọn trong RAM:** Mặc định `RUN_OPTIONAL_API_CHECK = False` để tránh tính lại mỗi lần Run All. Khi bật `True`, notebook gọi hàm công khai tương ứng trong `vov_data_analysis.*` trên bản sao cấu hình sâu và so sánh với `summary.*` trong RAM (module `skipped` được báo rõ `SKIPPED`, không ghi nhận đã đối soát). Riêng **Notebook 04**, nếu bundle được chạy với `--topic-stopwords-file` hoặc `--topic-templates-file`, phải khai báo đúng `TOPIC_STOPWORDS_REL_PATH` / `TOPIC_TEMPLATES_REL_PATH` (dưới `configs/*.txt`); notebook kiểm tra khớp `topic_discovery:*` fingerprints trước khi fit và chặn ngay nếu thiếu hoặc lệch tài nguyên.
8. **Diễn giải lấy mẫu Gate 2 ở Notebook 03:** Hai cột `unreviewed_missed_count` và `unreviewed_lower_band_count` trong CSV chỉ bằng `eligible - selected` (`outside_sample_not_selected`), **không** phản ánh việc con người đã đọc hay chưa đọc mẫu. Trạng thái rà soát thực tế trong bundle luôn là `undetermined_in_bundle` (hoặc `missing_manual_review_evidence` khi tắt xuất `manual_review/` mà vẫn có cụm/cặp cần duyệt).

---

## 3. Xem Mẫu Nội bộ An toàn (`manual_review/`)

- Khi tệp `manual_review/*.csv` tồn tại trong bundle đã xác minh, notebook **có đọc và kiểm tra SHA-256 cục bộ** trong RAM (trong phạm vi biến cục bộ) để báo số lượng dòng/phân tầng an toàn và kiểm chứng phép nối 5 khóa 1–1 của Notebook 04.
- Cờ mặc định `ENABLE_LOCAL_SENSITIVE_PREVIEW = False` kiểm soát việc **không hiển thị nội dung thô** (từ khóa thô, trích đoạn transcript, tiêu đề, `local_key` hay `record_id`) ra output notebook.
- Khi con người duyệt trực tiếp trên máy nội bộ VOV:
  - Mở các tệp `artifacts/reports/eda_v1/manual_review/*.csv` (đã được `.gitignore` loại trừ).
  - Riêng **Notebook 04**: `tables/topic_top_keywords.csv` chỉ chứa `term_no`. Khi ghép với `manual_review/topic_representatives.csv`, notebook lọc `row_kind == "keyword"` và thực hiện phép nối **1–1 (`validate="one_to_one"`)** bằng đầy đủ **5 khóa tổ hợp**: `("model", "k", "topic_no", "rank", "term_no")` ↔ `("model", "k", "topic_no", "keyword_rank", "term_no")`, tách biệt hoàn toàn với `row_kind == "representative"`.
  - Tuyệt đối không chép từ khóa thô, trích đoạn transcript, `local_key`, `record_id` hoặc đường dẫn cá nhân vào notebook, Git, tài liệu hay log.

---

## 4. Xử lý Lỗi Phiên bản & Vệ sinh Trước khi Commit

| Mã lỗi thường gặp | Nguyên nhân | Cách xử lý |
| --- | --- | --- |
| `artifact_checksum_mismatch` | Một CSV/PNG/JSON trong bundle bị sửa hoặc thiếu byte | Không bỏ qua lỗi; chạy lại lượt `full` mới hoặc kiểm tra toàn vẹn thư mục `eda_v1/`. |
| `input_checksum_mismatch` | Dữ liệu Phase 02 thay đổi so với bundle EDA | Xác nhận đúng snapshot Phase 02 rồi chạy lại lượt `full` mới trên snapshot đó. |
| `config_mismatch` | `configs/analysis.example.yaml` hoặc `analysis.local.yaml` khác snapshot tạo bundle | Khôi phục đúng file cấu hình của run hoặc chạy lượt `full` mới tương ứng. |
| `trial_input_forbidden` | Cố đọc đầu vào gắn cờ `trial` ở chế độ `official` | Chỉ dùng bundle được sinh từ đầu vào chính thức Phase 02. |
| `incomplete_manifest` | Thiếu `eda_manifest.json` hoặc bundle không phải `complete` | Chờ/chạy hoàn tất lệnh `full` (không trỏ vào lượt `partial`). |

Trước khi đưa bất kỳ thay đổi notebook nào vào Git, bắt buộc xóa toàn bộ cell outputs và chạy kiểm thử vệ sinh. *(Lưu ý phụ thuộc kiểm thử: `nbformat` kiểm tra cấu trúc & vệ sinh; `nbclient` và `ipykernel` là bắt buộc để chạy nhóm kiểm thử thực thi kernel — nếu thiếu và pytest `skip`, kết quả đó **chưa** đủ điều kiện nghiệm thu Step 10A.)*

```powershell
.\.venv\Scripts\python.exe -m jupyter nbconvert --clear-output --inplace notebooks/*.ipynb
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_notebook_hygiene.py -q -rs
```

[Quay lại README gốc của VOV-TopicLens](../README.md)
