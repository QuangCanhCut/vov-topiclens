# VOV Exploratory Data Analysis (`vov_data_analysis`)

**Trạng thái:** Đã triển khai **Step 09 (`visualization.py`, báo cáo Markdown tiếng Việt `eda_report.md`, xuất nguyên tử `full`/`partial`, kiểm tra tái sử dụng 4 lớp & CLI `--report-only`)** và **Step 10A (4 Jupyter notebooks sạch + `tests/analysis/test_notebook_hygiene.py` kiểm chứng cấu trúc, vệ sinh và thực thi `nbclient` trên dữ liệu synthetic offline)** trên nền **7/7 module hoạt động** (`corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis`, `topic_discovery`) — Giai đoạn 03 của [VOV-TopicLens](../README.md). **Chỉ mới kiểm thử trên dữ liệu tổng hợp (synthetic), offline; chưa chạy EDA chính thức trên kho dữ liệu VOV thật `2.611` bản ghi (Step 10B) và chưa đóng Phase 03 (Step 10C).**
- **Step 10B–10C** (chạy EDA cục bộ chính thức trên dữ liệu VOV thật, kiểm chứng đủ 4 lớp, con người rà soát `manual_review/` và chốt kết luận Gates 2–4) **chưa thực hiện**.
- **Trạng thái Decision Gates:**
  - **Decision Gate 1:** Đã đóng do thay đổi phạm vi (`N/A — chủ dự án loại nhãn chuyên mục cũ khỏi phạm vi, chưa khảo sát nguồn`). Không đọc/probe `manifest.jsonl`, không dùng `existing_category`.
  - **Decision Gate 2 (Step 03 — `dedup_audit`):** `pending` (kiểm toán cụm `duplicate_cluster_id` trước khi chia tập Phase 05).
  - **Decision Gate 3 (Step 05 — `token_analysis`):** `pending` (đánh giá giới hạn độ dài token & chiến lược chunking PhoBERT `256` vs BamiBERT `2048` trên dữ liệu thật).
  - **Decision Gate 4 (Step 08 — `topic_discovery`):** `pending` (con người đánh giá các cụm chủ đề ứng viên trên dữ liệu thật để hỗ trợ thiết kế taxonomy Phase 04; chỉ chủ dự án hoặc Domain Reviewer kết luận Gate 4).
  - **Rà soát ASR & Template (Step 07 — `asr_analysis`):** Là hoạt động kiểm tra riêng của con người trên dữ liệu cục bộ (tách biệt với Gate 3), **không** tạo Decision Gate mới; `review_status` giữ ở `pending_human_review`.

---

## 1. Quy tắc 7 / 7 / 8 & Thành phần đã có

- **7 module phân tích thuộc phạm vi (`ACTIVE_ANALYSIS_MODULES`):** `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis`, `topic_discovery`.
- **7/7 module nghiệp vụ đã nối ở Step 08:** `corpus_stats` (Step 04), `transcript_stats` (Step 05), `token_analysis` (Step 05, Decision Gate 3), `audio_stats` (Step 06), `dedup_audit` (Step 03, Decision Gate 2), `asr_analysis` (Step 07) và `topic_discovery` (Step 08, Decision Gate 4) được đăng ký đầy đủ theo đúng thứ tự `ACTIVE_ANALYSIS_MODULES` trong `_build_module_registry()` của `pipeline.py`. Mọi lượt chạy qua `--modules` (kể cả khi truyền đủ 7 module) giữ `technical_status="partial"` và `review_status="pending_human_review"` **vì luồng `--modules` sử dụng publisher `partial` ở Step 08** (không phải do loại `category_audit`; chế độ xuất full `technical_status="complete"` thuộc Step 09).
- **8 bản ghi trạng thái chuẩn hóa (`CANONICAL_ANALYSIS_MODULES`):** Mọi báo cáo `EdaSummaryReport` và `RunMetadata` luôn ghi đủ 8 `ModuleExecutionRecord` theo thứ tự chuẩn:
  - `category_audit` (`EXCLUDED_SCOPE_MODULES`): luôn ghi `status="skipped"`, `duration_sec=None`, `reason="excluded_by_project_scope"`, `resource_fingerprints={}` và `EdaSummaryReport.category_audit=None`.
  - Các module hoạt động không chọn trong lượt partial hoặc tắt trong cấu hình: ghi `status="not_run"`, `duration_sec=None`, kèm mã `reason` sạch (`"not_selected_for_partial_run"`, `"disabled_in_config"`, hoặc `"module_not_registered"` khi mô phỏng thiếu runner), và trường kết quả tương ứng là `None`.
  - Các module hoạt động hoàn tất: ghi `status="completed"` (hoặc `"skipped"` cho trường hợp hợp lệ như `token_analysis` / `audio_stats`), `duration_sec >= 0.0` đo bằng `time.monotonic()`, và đối tượng kết quả Pydantic đúng kiểu.

| Thành phần | Trạng thái | Vai trò |
| --- | --- | --- |
| `vov_data_analysis/__init__.py` | Hoàn thiện Step 01 | PEP 562 lazy re-export (`__version__ = "0.1.0"`); không nạp sớm `pandas`/`sklearn`/`matplotlib`. Import trực tiếp `vov_data_analysis.pipeline.run_eda_pipeline`. |
| `vov_data_analysis/config.py` | Cập nhật Step 05 (Rev 01) | Nạp & kiểm định `AnalysisConfig` (`CLI > local YAML > example YAML`), nhánh `tfidf` & `qwen3_8b` (khóa `checkpoint_id="Qwen/Qwen3-8B"` & `native_context=32768`), lỗi di trú `ConfigMigrationError` cho `xlm_roberta_base` trên mọi nhánh, kiểm định `tokenizer_revision` an toàn, SHA-256 `SafeAnalysisConfigSnapshot`. |
| `vov_data_analysis/schemas.py` | Cập nhật Step 05 (Rev 01, `1.1.0`) | Hợp đồng Pydantic v2 (`EDA_SCHEMA_VERSION = "1.1.0"`, tương thích đọc `1.0.0`), khóa bất biến `DistributionSummary`, `TfidfNgramSummary`, `Qwen3PromptBudgetSummary`, `SafeQwen3ConfigSnapshot`, và đối chiếu đơn nguồn bằng chứng Gate 3 (`validate_gate3_report_evidence`). |
| `vov_data_analysis/loader.py` | Hoàn thiện Step 01 (Rev 01) | Cổng nhập duy nhất qua `verify_published_outputs()`, chặn `verify A / read B` & TOCTOU & `trial` mặc định, cô lập DataFrame qua `LoadedCorpus.dataframe_copy()`. |
| `vov_data_analysis/dedup_audit.py` | Hoàn thiện Step 03 (Rev 01) | Kiểm toán 100% cặp nội cụm (`size >= 2`), phát hiện `chaining_suspected`, quét liên cụm theo từng biến thể `(cluster_id, exact_text_hash)` với `indel_length_upper_bound`, tách dải `[lower, tau_verify)` và `>= tau_verify`, sinh 2 bảng tổng hợp và 2 phiếu `manual_review/`. |
| `vov_data_analysis/corpus_stats.py` | Hoàn thiện Step 04 | Thống kê kho dữ liệu (ma trận hiện diện 8 mã `000`–`111`, ma trận khả dụng 4×2, trạng thái collector 3×4, đồng xuất hiện 28 `QualityFlag` ở cấp record và cluster bằng `int64`, hợp duy nhất 100% `too_short_*`/`high_non_vn_ratio_*` vào `manual_review/`, và 5 nhánh eligibility). |
| `vov_data_analysis/transcript_stats.py` | **Mới — Step 05 v2** | Bộ chọn mẫu chung 5 lát cắt (`record/original`, `record/edited`, `cluster_rep/original`, `cluster_rep/edited`, `cluster_rep/preferred`), thống kê `char_count_*` & `word_count_*` (whitespace + tùy chọn `word_count_pyvi`), phân vị tuyến tính (`ddof=0`) và ngoại lệ Tukey. |
| `vov_data_analysis/token_analysis.py` | Hoàn thiện Step 05 v2 | Phân tích 4 phương pháp thực nghiệm: TF-IDF `U/G/F/D`, PhoBERT-base-v2 (`256`/`pyvi`), BamiBERT (`2048`/`none` + tùy chọn CPU cap), Qwen3-8B (`native_context=32768`, `enable_thinking=False`, prompt budget), cộng `LightweightTokenEstimator` tắt mặc định và logic kiểm định Gate 3. |
| `vov_data_analysis/audio_stats.py` | Hoàn thiện Step 06 (Rev 01) | Kiểm tra đường dẫn an toàn trước I/O (cô lập vòng symlink từng tệp), đọc `mutagen` (ưu tiên) và fallback `ffprobe` JSON một lần gọi (`codec_type=audio`, chọn audio stream đầu tiên, không đoán container hỗn hợp, giải mã `bytes` UTF-8 an toàn), tách `mutagen_unavailable` khỏi fallback, tính `S`/`WPM`/`CPS`, tương quan Pearson/Spearman, ngoại lệ Tukey, `long_sparse_review` và xuất 2 CSV + `AudioStatsResult`. |
| `vov_data_analysis/asr_analysis.py` | Hoàn thiện Step 07 (Rev 01) | Phân tích 4 chỉ số cặp kế thừa từ Phase 02 (`pair_char_similarity`, `pair_cer_proxy`, `pair_wer_proxy`, `pair_length_ratio = len(original)/len(edited)`), 5 tầng CER proxy cố định, cờ cực đoan `length_below_min`/`length_above_max`/`length_extreme` + phần giao từng tầng, hiệu có dấu `original - edited` (`median` của các hiệu), khai phá template đầu/cuối bằng trie ẩn nội dung + tra cứu nội bộ `lookup_template_candidates_local`, lấy mẫu phân tầng làm mù (`random_seed`, trung hòa công thức CSV) và xuất 2 CSV công khai + 1 phiếu `manual_review/`. |
| `vov_data_analysis/topic_discovery.py` | **Mới — Step 08 (Rev 01)** | Khám phá chủ đề không giám sát ở cấp đại diện cụm (Decision Gate 4, RQ1): chọn 1 đại diện/cụm khớp eligibility Step 04, làm sạch tiếng Việt `NFC` + stopword tối thiểu có phiên bản + tài nguyên `.txt` đã duyệt dưới `configs/` (nạp 1 lần/run thành `TopicResourceSnapshot` bất biến kèm SHA-256 trên bytes gốc, hỗ trợ UTF-8 BOM, lazy `pyvi`), học 1 ma trận TF-IDF thưa CSR chung, đánh giá K-Means & NMF (`init="nndsvda"`, xử lý không hội tụ cả ở seed stability với `nmf_stability_nonconvergence`), Hungarian `linear_sum_assignment`, trích đoạn bán phần `<= 75%` (`[SHORT_TEXT_REDACTED]` cho văn bản quá ngắn, trần cứng 400), kiểm định ngữ pháp từ khóa vectorizer và đối chiếu độc lập toàn bộ DataFrame cuối với chính nghiệm đã fit trong RAM (`taxonomy_frozen=False`). |
| `vov_data_analysis/visualization.py` | **Mới — Step 09** | Sinh 8 biểu đồ PNG `300 DPI` (`Agg`, `DejaVu Sans`, ghi nguyên tử `.tmp` → `os.replace`, đóng figure trong `finally`, không metadata đường dẫn/PII) từ payload số đã kiểm định trong RAM. |
| `vov_data_analysis/pipeline.py` | **Cập nhật Step 09** | Hỗ trợ đủ 4 chế độ `dry_run`, `partial`, `full`, `report_only`; chuẩn bị dữ liệu số trong RAM cho 8 biểu đồ (lượt đếm bổ sung giới hạn cho encoder exact ưu tiên của hình 04, băm luồng nội dung audio đủ điều kiện cho `full`); tính lại trực tiếp Lớp 4 khi tái sử dụng. |
| `vov_data_analysis/report.py` | **Cập nhật Step 09** | Sinh `eda_report.md` tiếng Việt UTF-8 (chặn dữ liệu nguồn/đường dẫn máy), xuất nguyên tử `full` (`publish_eda_outputs`, dùng chung lõi TOCTOU/rollback với `publish_partial_outputs`), xác minh toàn diện 4 lớp (`verify_eda_outputs`, `can_reuse_artifacts`) và kiểm tra completeness danh mục artifact. |
| `scripts/run_eda.py` | **Cập nhật Step 09** | CLI mỏng (`allow_abbrev=False`): `--validate-config`, `--verify-inputs`, `--dry-run`, `--modules` (partial), `--config ...` (full), `--report-only --from-artifacts <src> [--output-dir <dst>]`, `--force-overwrite`, `--topic-stopwords-file`, `--topic-templates-file`, bảo vệ gọi CLI trống và mã thoát `0`/`1`/`2`/`130`. |
| `configs/analysis.example.yaml` | Cập nhật Step 05 v2 | Cấu hình mẫu (`seed: 42`, `tfidf.enabled=true`, `qwen3_8b.enabled=false`, PhoBERT 256/`pyvi`, BamiBERT 2048/`none`, `lightweight_whitespace_1_5x.enabled=false`; đã loại `xlm_roberta_base`). |
| `schemas/eda_report.schema.json` | Sinh tự động Step 05 v2 | JSON Schema Draft 2020-12 của `EdaSummaryReport` (`1.1.0`). |

---

## 2. Phụ thuộc (`vov_data_analysis/requirements.txt`)

- **Core EDA (đã cài vào `.venv/` gốc):** `pydantic>=2.7,<3`, `PyYAML>=6.0,<7`, `pandas>=2.2,<3`, `numpy>=1.26,<3`, `scipy>=1.13,<2`, `matplotlib>=3.9,<4`, `seaborn>=0.13,<1`, `scikit-learn>=1.5,<2`, `mutagen>=1.47,<2`, `jupyterlab>=4.2,<5`, `nbformat>=5.10,<6`. Không thêm dependency mới ở Step 02.
- **Optional exact tokenizer (chưa cài trong `.venv` — dùng cho Step 05 nếu chạy exact offline):** `transformers>=4.51,<5`, `tokenizers>=0.21,<1`, `pyvi>=0.1.1,<1`, `sentencepiece>=0.2,<1` (không thêm runtime inference).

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

## 4. Thiết kế & Quy ước `dedup_audit.py` (Step 03 — Decision Gate 2)

- **Vai trò Gate 2:** Kiểm toán chất lượng gom cụm `duplicate_cluster_id` của Phase 02 trước khi Phase 05 dùng `duplicate_cluster_id` làm khóa chống rò rỉ dữ liệu. Step 03 **không** sửa cụm Phase 02 và **không** tự phê duyệt Gate 2 (`review_status = "pending_human_review"`).
- **Tái sử dụng logic Phase 02 & tách bạch 3 chỉ số:**
  - Chọn đúng `original_text` hoặc `edited_text` theo `dedup_source_variant` (`"none"` được kiểm tra `exact_text_hash is None` + singleton và loại khỏi tập so sánh văn bản).
  - Nhánh Indel: `E = normalize_for_exact_match(text)` -> `rapidfuzz_indel_ratio = rapidfuzz.fuzz.ratio(E_a, E_b, processor=None) / 100.0` (Normalized Indel Similarity, khác Levenshtein của CER/WER).
  - Nhánh Shingle Jaccard: `N = normalize_for_near_match(text, strip_punctuation=safe_config.strip_punctuation_for_near_dedup)` -> `make_shingles(N, k=safe_config.shingle_size)` (Unicode character shingles) -> `exact_shingle_jaccard = |S_a ∩ S_b| / |S_a ∪ S_b|` (tách riêng với MinHash/LSH của Phase 02). Khi `|S_a ∪ S_b| == 0`, trả `None` (xuất ô trống CSV, không gán `0.0` hay `1.0`).
  - Đọc động từ Phase 02 `safe_config`: `tau_verify = near_dup_verify_ratio`, `lsh_threshold = near_dup_lsh_threshold`, `shingle_size`, `strip_punctuation_for_near_dedup`; đọc `lower = config.dedup_audit.review_lower_ratio`, kiểm tra `0 < lower < tau_verify <= 1`.
- **Kiểm toán nội cụm (`size >= 2`):** Duyệt 100% các cụm nhiều thành viên (`audit_all_multi_clusters=True` bắt buộc), tính đủ `m(m - 1) / 2` cặp bản ghi không rút gọn theo hash, không dùng Indel bound. Đánh dấu `chaining_suspected = (min_indel_ratio < tau_verify)` và `direct_edge_density = direct_edge_count / pair_count` (`ratio >= tau_verify`).
- **Đơn vị đếm liên cụm & xử lý ca biên rỗng:**
  - Giữ đúng 1 đại diện (`min((record_id, local_key))`) cho từng `(duplicate_cluster_id, exact_text_hash)` có `E != ""`. Bản ghi có `E == ""` được đếm vào `excluded_empty_exact_count` và loại khỏi tập biến thể trước khi chốt `V`, `C`, `P`.
  - Với $v_c$ biến thể của cụm $c$: $V = \sum_c v_c$, $C$ là số cụm có đại diện ($C \le V$), tổng cặp liên cụm lý thuyết $P = \frac{V(V - 1)}{2} - \sum_c \frac{v_c(v_c - 1)}{2}$.
  - Hàm `indel_length_upper_bound(m, n)` từ chối kiểu không phải `int`/`bool` (`TypeError`) và độ dài âm (`ValueError`); trả `0.0` nếu $m = 0$ hoặc $n = 0$ (chuỗi rỗng không tạo cặp trùng); trả $\frac{2\min(m, n)}{m + n}$ khi $m, n > 0$.
  - Khi `enable_indel_length_upper_bound=True`, chỉ loại cặp khỏi nhánh `fuzz.ratio` khi `2 * min(m, n) / (m + n) < lower` (bằng `lower` vẫn tính). Kết quả `cdist(..., dtype=np.float64, workers=1)` gần `lower` đều được kiểm chứng lại bằng `fuzz.ratio(..., processor=None)` dạng scalar trước khi phân dải `[lower, tau_verify)` (`lower_band`) và `>= tau_verify` (`suspected_missed`). Chặn Indel **không** áp dụng cho nhánh `exact_shingle_jaccard` (`Jaccard` luôn đo trực tiếp trên các cặp được đưa vào bảng phát hiện/rà soát).
- **Bộ đếm độ phủ & chế độ `sampled`:**
  - Gọi $S$ là số cặp được xét trước prune ($0 \le S \le P$), $B$ là số cặp bị loại bởi Indel bound, $F$ là số cặp thực tính `fuzz.ratio` ($S = B + F$). Chế độ `exact_full` có $S = P$; `inter_coverage_ratio = S / P` khi $P > 0$ và `None` khi $P = 0$ (CSV để ô trống). Báo riêng `computed_inter_ratio = F / P` và `unscanned_inter_pairs = P - S`.
  - Chế độ `sampled` (lựa chọn kỹ thuật nội bộ khi cấu hình chưa đặt ngân sách riêng): lấy đều không hoàn lại $S = \min(P, 10\_000)$ cặp theo thứ tự cặp chuẩn với `seed = config.sampling.random_seed`, phát cảnh báo `"inter_scan_sampled_do_not_extrapolate"` và không ngoại suy kết quả sang toàn bộ $P$.
- **Lấy mẫu rà soát thủ công (`manual_review/`) & bảo toàn đầu ra công khai:**
  - `dedup_mandatory_clusters.csv`: hợp duy nhất (không áp trần) mọi cụm `cluster_size >= mandatory_cluster_min_size` (mặc định `3`, từ chối `> 3`) và mọi cụm `near` (kể cả size 2), cộng tối đa `min(15, sampling.manual_review_per_stratum)` cặp `exact` size 2 ngoài hợp bắt buộc phân tầng theo tertile độ dài `E`.
  - `dedup_intercluster_review.csv`: tối đa `30` ứng viên `>= tau_verify` (ưu tiên điểm giảm dần + tertile độ dài) và tối đa `20` cặp trong `[lower, tau_verify)` (phân tầng 3 tiểu dải điểm), không cắt ngắn `borderline_pairs_df`/`missed_candidates_df` hay sửa count gốc; trộn ngẫu nhiên có seed (`review_order`) và cắt trích đoạn theo `sampling.max_manual_review_excerpt_chars`.
- **Đầu ra dự kiến khi chạy `--modules dedup_audit --output-dir artifacts/reports/eda_gate2_dedup` (7 tệp nếu cả 2 bảng `manual_review/` có dòng):**
  - `tables/dedup_multi_clusters.csv`, `tables/dedup_intercluster_summary.csv`, `manual_review/dedup_mandatory_clusters.csv`, `manual_review/dedup_intercluster_review.csv`, `eda_summary.json`, `run_metadata.json`, `eda_manifest.json`.

---

## 5. Thiết kế & Quy ước `corpus_stats.py` (Step 04)

- **Tách bạch 3 lớp trạng thái & định nghĩa `usable`:**
  - *Trạng thái collector (`collector_status_counts`):* Phân bố 3×4 cho `original`, `edited`, `audio` qua 4 mức `ok`, `unavailable`, `error`, `missing` (kể cả giá trị `0`, không tự gộp trạng thái lạ vào `missing`).
  - *Hiện diện file (`modality_presence_counts` & `tables/corpus_modality_matrix.csv`):* 8 tổ hợp bit `000`–`111` theo thứ tự `(has_original_docx, has_edited_docx, has_audio)` (khi đọc lại CSV bằng `pandas`, truyền `dtype={"presence_code": str}` để giữ số `0` đầu).
  - *Khả dụng transcript (`text_usability_by_audio_counts` & `tables/corpus_usability_matrix.csv`):* Một biến thể (`original` hoặc `edited`) chỉ `usable` khi `has_*` đúng, `state.file_exists` đúng, `state.integrity_passed` đúng (trừ lượt chạy thử `is_trial_run=True` và `safe_config.skip_sha256=True`), `state.extraction_succeeded is True`, và văn bản là chuỗi không rỗng sau `.strip()`. Các cờ `too_short_*` và `high_non_vn_ratio_*` **không** tự động loại văn bản khỏi `usable`. Xét cặp trong cùng `record_id` để gán đúng 1 trong 4 nhóm (`both_usable`, `original_only`, `edited_only`, `neither_usable`) × `has_audio` (8 ô, tổng bằng $N$).
  - *Tỷ lệ bao phủ (`modality_coverage_ratios`):* Đủ 7 khóa chuẩn (`has_original_docx`, `has_edited_docx`, `has_audio`, `has_paired_transcripts`, `has_usable_original`, `has_usable_edited`, `has_any_usable_text`) trên mẫu số $N$; trả `None` (JSON `null`, ô CSV rỗng) nếu $N = 0$. Khẳng định `has_paired_transcripts == both_usable` trên từng bản ghi và đối chiếu chéo với `SummaryReport`.
- **Đồng xuất hiện `QualityFlag` ở 2 cấp (`tables/quality_flags.csv`):**
  - Lấy đủ 28 cờ theo đúng thứ tự enum `QualityFlag` (784 dòng có thứ tự `(flag_i, flag_j)`). Tính $C_{\text{record}} = F^T F$ và $C_{\text{cluster}} = G^T G$ bằng kiểu `int64` (tránh tràn `int8`/`uint8`), trong đó $G$ là phép OR theo từng cờ trên mỗi `duplicate_cluster_id`.
- **Danh sách rà soát bất thường (`manual_review/quality_anomaly_review.csv`):**
  - Lấy **100% hợp duy nhất** ($S \cup H$) của tập bản ghi có `too_short_*` ($S$) hoặc `high_non_vn_ratio_*` ($H$), sắp xếp ổn định theo `record_id`, **không** áp trần theo `manual_review_per_stratum` và không gom thành 1 dòng/cụm. Trích đoạn giới hạn theo `sampling.max_manual_review_excerpt_chars`, trung hòa công thức bảng tính (`=`, `+`, `-`, `@` -> thêm `'`), bỏ trống cột đánh giá thủ công và không đưa ra ngoài `manual_review/`.
- **5 nhánh Eligibility (`tables/eligibility.csv` & `eligibility_counts`):**

| Khóa nhánh | Điều kiện đánh giá trên từng record ở Step 04 | Đơn vị chính JSON | Lưu ý & giới hạn |
| --- | --- | --- | --- |
| `eda_usable` | Có ít nhất 1 biến thể transcript `usable` | `record` | Bao gồm cả bản ghi `too_short_*` |
| `topic_discovery_clusters` | Chọn biến thể `usable` theo `topic_discovery.text_preference` (fallback khi biến thể ưu tiên không `usable`), độ dài sau `.strip()` đạt `>= topic_discovery.min_char_length`; đếm số cụm có ít nhất 1 record đạt | `cluster` | Ước tính trước lọc template và trước Gate 2; chưa chọn đại diện cuối hay chạy mô hình |
| `paired_asr_robustness` | `has_paired_transcripts == True` và `both_usable` trên cùng `record_id` | `record` | Không bắt buộc có audio |
| `audio_multimodal_candidates` | Có ít nhất 1 transcript `usable` và `has_audio`, `audio_state.file_exists`, `audio_state.integrity_passed` đều `True` | `record` | Chưa đọc tệp audio |
| `gold_silver_pool_clusters` | Cụm có ít nhất 1 thành viên có transcript `usable` | `cluster` | Trần ứng viên trước rà soát; các số liệu cấp cụm phụ thuộc snapshot Phase 02 tới khi chốt Gate 2 |

  - Cả hai đơn vị (`record_count`/`total_records`/`record_ratio` và `cluster_count`/`total_clusters`/`cluster_ratio`) đều được giữ nguyên trong `tables/eligibility.csv`, còn JSON `eligibility_counts` giữ đúng 5 khóa theo đơn vị chính.
- **Bảo vệ tên/mã chứa `"audio"` khi `title="Audio"`:** `report.py` giữ bộ từ vựng cố định tin cậy (`_TRUSTED_PUBLIC_TABLE_VOCABULARIES`) chỉ áp dụng cho đúng 4 bảng chuẩn Step 04 và đúng cột/miền mã chuẩn (`has_audio`, `missing_audio`, `audio_multimodal_candidates`...), không tin `PublicTableSchema` động từ runner và không tắt kiểm tra `forbidden_source_values`.
- **Đầu ra dự kiến khi chạy `--modules corpus_stats --output-dir artifacts/reports/eda_step04_corpus` (8 tệp nếu bật CSV và có dòng anomaly; 7 tệp nếu tắt review hoặc không có dòng anomaly):**
  - `tables/corpus_modality_matrix.csv`, `tables/corpus_usability_matrix.csv`, `tables/quality_flags.csv`, `tables/eligibility.csv`, `manual_review/quality_anomaly_review.csv` (khi bật & có dòng), `eda_summary.json`, `run_metadata.json`, `eda_manifest.json`.

---

## 6. Thiết kế & Quy ước `transcript_stats.py` & `token_analysis.py` (Step 05 v2 — Decision Gate 3)

- **Chốt đúng 4 phương pháp thực nghiệm (đã loại XLM-R):**
  1. **TF-IDF + Linear SVM** (`vi_unigram_bigram_v1`): chuẩn hóa `NFC` trên bản sao riêng, đếm bằng `TfidfVectorizer(analyzer="word", lowercase=True, strip_accents=None, stop_words=None, token_pattern=r"(?u)\b\w+\b", ngram_range=(1, 2)).build_analyzer()` ra số lượt unigram `U`, bigram `G`, tổng `F = U + G`, số khác nhau `D` và tỷ lệ `F == 0` trước khi học từ vựng (tuyệt đối không `fit`/`transform`/xuất n-gram).
  2. **PhoBERT-base-v2** (`vinai/phobert-base-v2`, `M=256`, `special_tokens=2`, `word_segmentation="pyvi"` — lưu ý dự án dùng `pyvi`, khác `RDRSegmenter` mà tác giả VinAI khuyến nghị).
  3. **BamiBERT** (`Qualcomm-AI-Research/BamiBERT`, `M=2048`, `special_tokens=2`, `word_segmentation="none"`, tùy chọn `deployment_eval_cap` `[EXPERIMENTAL]` cho CPU như `512` hoặc `1024`).
  4. **Qwen3-8B** (`Qwen/Qwen3-8B`, `native_context=32768`, tùy chọn `runtime_context`, `reserved_output_tokens=64`, `enable_thinking=false`): đối chứng LLM đo raw `R` (`add_special_tokens=False`) và prompt `P` qua `apply_chat_template(..., add_generation_prompt=True, enable_thinking=False)` trên 2 profile mô phỏng cố định (`zero_shot_proxy_v1`, `few_shot_proxy_v1`, `is_proxy=True`); không fine-tune, không tự chọn Teacher gán nhãn, không so sánh trực tiếp tỷ lệ tràn với encoder.
  *(Ghi chú: `lightweight_whitespace_1_5x` là tiện ích chạy thử `[PRELIMINARY]`, mặc định `enabled: false`, không nằm trong 4 kết quả nghiên cứu).*
- **Quy ước chọn mẫu 5 lát cắt & JSON summary:** Xét `usable` riêng từng biến thể theo quy tắc Step 04 (`too_short_*`, `high_non_vn_ratio_*` không tự loại mẫu). Năm lát cắt CSV gồm `record/original`, `record/edited`, `cluster_rep/original`, `cluster_rep/edited` và `cluster_rep/preferred` (chọn đại diện cụm theo `min(record_id)`, `preferred` ưu tiên `edited` usable rồi mới đến `original` usable; không ghép cặp ASR giữa 2 record khác nhau). Các summary JSON của Step 05 dùng `cluster_rep/preferred`.
- **Cách đọc 5 bảng CSV đầu ra:**
  - `tables/transcript_lengths.csv`: mỗi dòng theo `(scope, variant, metric)` (`char_count`, `word_count_whitespace`, và `word_count_pyvi` nếu có model bật yêu cầu `pyvi`), gồm `n_input`, `n_usable`, `n_measured`, `n_excluded`, `mean..iqr` (`ddof=0`, phân vị tuyến tính), `outlier_low_count`/`outlier_high_count` (Tukey `< Q1 - 1.5*IQR`, `> Q3 + 1.5*IQR`).
  - `tables/token_lengths.csv`: mỗi dòng theo `(model_name, scope, variant, metric)` (`content_tokens`, `total_tokens`), ghi rõ `is_exact`, `word_segmentation`, `n_zero_content`, `n_valid`, `total_tokens` và phân bố.
  - `tables/token_overflow.csv`: tách riêng 3 `scenario_kind` (`comparison` tại `comparison_thresholds` không tính chunk; `checkpoint` tại `checkpoint_max_length`; `deployment_cap` nếu đặt `deployment_eval_cap`), tính tràn `L > T` trên mẫu `C > 0` và số chunk (`1` nếu `0 < C <= B`, else `1 + ceil((C - B) / (B - O))`); `chunk_count_stats` trong JSON khớp kịch bản hiệu lực (`deployment_cap` nếu đặt `deployment_eval_cap`, ngược lại `checkpoint`), đồng thời kiểm định nhất quán nội nhóm `(model_name, scope, variant)`, đơn điệu theo ngưỡng và khớp `n_valid`/`n_zero_content` với `tables/token_lengths.csv`.
  - `tables/tfidf_ngrams.csv`: phân bố `unigram_count`, `bigram_count`, `total_ngram_count`, `distinct_ngram_count`, `total_count` và `n_zero_feature_docs`/`zero_feature_ratio`.
  - `tables/qwen_prompt_budget.csv`: dòng `raw` (`is_proxy=false`, không prompt/overflow) tách khỏi từng `(profile_name, limit_kind)` (`native_context` / `runtime_context`), báo `required = P + A`, `remaining = H - required` (có dấu), `shortfall_max`, `headroom_min` và tỷ lệ tràn `required > H` trên `R > 0`.
- **Quy ước model disabled / skipped & Gate 3:** Model `enabled: false` không load và ghi `status="skipped"`, `skip_reason="disabled_in_config"` (`chunk_count_stats=None`, `total_content_tokens=0`, tỷ lệ `None`). Thiếu tài nguyên local với `warn_and_skip_exact` ghi `skipped` kèm mã lý do; khi không có nhánh nào đo được transcript usable (ví dụ toàn khoảng trắng/lỗi extraction, phân biệt với văn bản `"!!!"` tạo 0 n-gram TF-IDF) thì từng nhánh và `token_analysis` trả `SKIPPED` (`no_usable_transcripts`), không xuất bảng giả. `gate3_ready_for_decision` chỉ `True` khi cả hai encoder ưu tiên (`phobert_base_v2`, `bamibert` và bất kỳ `is_priority_model` nào khác) đều bật, dùng thư mục cục bộ và digest tài nguyên lõi (`*.core_resource_sha256`) tách biệt, khớp `expected_core_resource_sha256`, `expected_processed_records_sha256`, hoàn tất exact qua backend cài đặt thật trên cùng tập mẫu hợp lệ (`encoder_comparison_aligned=True`) và không phải `trial`/mock/estimator; Gate 3 luôn ở `review_status="pending_human_review"`.
- **Ngoại lệ `.gitignore`:** `.gitignore` gốc giữ quy tắc bảo vệ `*token*` cho bí mật cục bộ và bổ sung đúng hai ngoại lệ theo đường dẫn gốc (`!/vov_data_analysis/token_analysis.py` và `!/tests/analysis/test_token_analysis.py`) để bảo đảm mã nguồn Step 05 luôn có mặt khi checkout sang máy khác.
- **Mẫu ghi đè cục bộ ẩn danh (`configs/analysis.local.yaml`):**

```yaml
token_analysis:
  tfidf:
    enabled: true
  qwen3_8b:
    enabled: true
    local_path: "local_models/qwen3_8b"
    runtime_context: null
    reserved_output_tokens: 64
  models:
    - name: "phobert_base_v2"
      local_path: "local_models/phobert_base_v2"
      enabled: true
    - name: "bamibert"
      local_path: "local_models/bamibert"
      enabled: true
```

---

## 7. Thiết kế & Quy ước `audio_stats.py` (Step 06)

- **Đơn vị & Ghép cặp:** Đơn vị đo là **từng bản ghi** (`N = len(corpus.records)`, sắp xếp nội bộ theo `record_id` để gán `row_no = 1..N`). Tuyệt đối không gộp theo `duplicate_cluster_id`, không ghép chéo audio của bản ghi này với text của bản ghi khác, và không dùng `edited` thay cho `original`.
- **Tập mẫu & Điều kiện đọc:**
  - `E` (`eligible_audio_count`): `has_audio`, `audio_state.file_exists`, `audio_state.integrity_passed` đều `True` và `audio_rel_path` khác rỗng (audio luôn đòi `integrity_passed=True` ngay cả ở lượt `trial`; không đòi `extraction_succeeded=True`). Ngoài `E` ghi `probe_status="ineligible"` và không mở tệp.
  - `S` (`probed_success_count`): thuộc `E` và backend trả thời lượng hữu hạn `d > 0` (`E = S + probed_error_count`).
  - `P`: thuộc `S`, `d >= min_valid_duration_sec` (mặc định `1.0` giây — `[PRELIMINARY]`) và `original` của chính bản ghi đạt chuẩn `usable` (`is_variant_usable`). Chia riêng `Pw` (`word_count_original > 0`) cho `WPM = 60 * word_count_original / duration_sec` và `Pc` (`char_count_original > 0`) cho `CPS = char_count_original / duration_sec`.
- **An toàn đường dẫn & Backend đọc metadata (`Revision 01`):**
  - Phân giải `paths.raw_data_dir` theo `repo_root` hiệu lực (không phụ thuộc CWD), không tự ghép thêm `audio/` hoặc suy tên tệp từ `local_key`. Chặn tuyệt đối đường dẫn rỗng, NUL, URL, đường dẫn tuyệt đối, ổ đĩa Windows, UNC, `..`, đường dẫn ngoài vùng `audio/`, symlink/junction/reparse thoát vùng đọc, tệp không phải regular file và lệch kích thước `audio_bytes` (nếu có). Vòng lặp symlink/reparse (`RuntimeError`/`ELOOP`) tại **từng tệp audio** được cô lập thành lỗi `symlink_loop` của riêng tệp đó để batch và CLI vẫn hoàn tất các tệp hợp lệ còn lại (trong khi lỗi phân giải `paths.raw_data_dir` ở cấp cấu hình vẫn làm dừng an toàn với `AudioStatsError`).
  - *Giới hạn kiểm chứng:* Cờ `audio_state.integrity_passed` được kế thừa từ Phase 02 — module kiểm tra lại kích thước `audio_bytes` trên đĩa nếu khác hợp đồng nhưng **không tính lại SHA-256 nội dung audio**; dấu vân tay `probe_metadata_digest` trong `resource_fingerprints` chỉ băm metadata đầu ra đã chuẩn hóa, không thay thế checksum nội dung audio.
  - Đọc tuần tự bằng `mutagen` (ưu tiên) và fallback `ffprobe` (`shell=False`, `stdin=DEVNULL`, `timeout=ffprobe_timeout_sec`, `-protocol_whitelist file`, chặn playlist/tài liệu, đọc `stdout` dạng `bytes` rồi giải mã UTF-8 nghiêm ngặt, bỏ qua `stderr`, không rò exception thô). Với `mutagen`, hàm làm tròn `sample_rate_hz`/`bitrate_bps` sau chuyển đổi đòi hỏi giá trị nguyên dương `>= 1` (tránh làm tròn về `0` hoặc `OverflowError`) nhưng không để thiếu metadata phụ phá hỏng `duration_sec` hợp lệ; với các container (`MP4`/`ASF`), Mutagen chỉ được chấp nhận khi có bằng chứng âm thanh (`channels > 0`, `sample_rate > 0` hoặc `codec`), lưu ý thêm rằng thư viện container vẫn có giới hạn nếu nhà đóng gói ghi duration container sai lệch.
  - **Chính sách FFprobe JSON & xác minh luồng âm thanh (`P0`):** Ở cả hai chế độ trực tiếp (`use_mutagen=false`) và dự phòng, mỗi tệp chỉ gọi `ffprobe` đúng một lần với `-show_entries stream=codec_type,duration:format=duration -of json`. Bắt buộc có ít nhất một luồng `codec_type == "audio"` (tệp chỉ có video hoặc `streams=[]` bị từ chối với mã `no_audio_stream`), chọn **luồng audio đầu tiên theo thứ tự file** một cách tất định (không cộng dồn hay lấy trung bình), ưu tiên `stream.duration` (chấp nhận cả audio im lặng) và chỉ cho phép fallback sang `format.duration` khi xác nhận đây là **tệp một luồng thuần audio** (`len(streams) == 1`); các container hỗn hợp thiếu `stream.duration` bị trả mã tĩnh `audio_duration_unavailable`.
  - **Phân biệt `mutagen_unavailable` vs `fallback_used` (`P1`):** `fallback_ffprobe_count` và `fallback_used` chỉ bằng `True`/`+1` khi `use_mutagen=true`, Mutagen đã thực sự gọi `File()` trên tệp audio rồi thất bại (`mutagen_corrupt_header`, `mutagen_missing_info`, `mutagen_unrecognized_format`, `mutagen_read_error`, `invalid_duration`) và `ffprobe` cứu thành công. Khi gói `mutagen` không import được (`mutagen_unavailable`), hệ thống ghi cảnh báo `"mutagen_not_available"` và `mutagen_error_code="mutagen_unavailable"` theo hợp đồng nhưng giữ `fallback_used=False`.
  - **Kiểm định publisher trước khi ghi manifest (`report.py`):** Tách riêng allowlist cho `mutagen_error_code` và `ffprobe_error_code`; khóa tính đồng nhất của `ffprobe_available` trên mọi dòng theo `use_ffprobe_fallback`; chặn metadata phụ `<= 0` hoặc rò lịch sử backend trên dòng `ineligible`/lỗi đường dẫn; kiểm định biên chặt `[-1, 1]` và `[0, 1]` không nới sai số cho tương quan; và thực thi bộ bất biến cấp JSON (`outlier_count <= S`, `wpm/cps count <= S`, `fallback_ffprobe_count == 0` khi tắt 1 trong 2 backend, `n_char < 2` hoặc `n_char == 2` Spearman và ghép cặp `r`/`p_value`) ngay cả khi `reporting.export_csv_tables: false`.
- **Tương quan, Ngoại lệ & Hai bảng đầu ra (`tables/audio_summary.csv`, `tables/audio_correlations.csv`):**
  - `tables/audio_summary.csv` (cục bộ, không chứa `record_id`/`local_key`/tên tệp/tag thô) gồm `N` dòng với 26 cột từ `row_no` đến `long_sparse_review`. Các hàm tổng hợp theo báo cáo có thể tính trực tiếp bằng `pandas` (trả `None`/`null` khi mẫu số bằng `0`):
    - Độ phủ thành công toàn kho: `S / N = (df["probe_status"] == "success").sum() / len(df)`.
    - Tỷ lệ probe thành công trên ứng viên: `S / E = (df["probe_status"] == "success").sum() / df["eligible"].sum()`.
    - Tỷ lệ theo định dạng (`extension_group`): `df.groupby("extension_group").apply(lambda g: (g["probe_status"] == "success").sum() / g["eligible"].sum() if g["eligible"].sum() > 0 else None)`.
    - Đếm lỗi theo nguyên nhân: `df.loc[df["probe_status"] == "error", "probe_error_code"].value_counts()`; số fallback cứu thành công: `int(df["fallback_used"].sum())`; số cặp hợp lệ `Pw`, `Pc` từ `words_per_minute.notna().sum()` và `chars_per_second.notna().sum()`.
  - `tables/audio_correlations.csv` luôn có 4 dòng cho `(char_count_original | word_count_original) × (pearson | spearman)`. Trong `eda_summary.json → audio_stats` (14 trường cố định của `AudioStatsResult`), hệ số và p-value chỉ lưu nhánh `char_count_original`; tương quan theo `word_count_original` chỉ nằm trong `tables/audio_correlations.csv` (nên khi đặt `reporting.export_csv_tables: false`, chỉ có thống kê JSON nhánh `char_count_original` được ghi ra đĩa).
  - *Giới hạn diễn giải:* Tốc độ `WPM` là số đơn vị tách khoảng trắng trên mỗi phút tệp audio (bao gồm cả nhạc hiệu và khoảng lặng), không phải tốc độ phát âm chuẩn; `p-value` tương quan chỉ mang tính thăm dò (cùng cụm có thể xuất hiện nhiều lần và có thể có thiên lệch chọn mẫu nếu một số định dạng đọc lỗi nhiều hơn). Ngoại lệ Tukey dùng `outlier_iqr_factor` (so sánh nghiêm ngặt `< Q1 - k*IQR` hoặc `> Q3 + k*IQR`), `outlier_count` là hợp duy nhất cấp bản ghi và `long_sparse_review` chỉ là tín hiệu ưu tiên kiểm tra thủ công.

---

## 8. Thiết kế & Quy ước `asr_analysis.py` (Step 07 — Tín hiệu Rà soát RQ5)

- **Nguồn gốc chỉ số & Giới hạn diễn giải (bắt buộc):**
  - Bốn chỉ số cặp được lấy **nguyên trạng** từ `vov_data_preprocessing/quality.py:compute_pair_metrics(original_text, edited_text)` (không tính lại trên toàn kho, không gọi `jiwer`, không tách từ PyVi):
    - `edited` là bản tham chiếu (`ref`), `original` là giả thuyết (`hyp`).
    - `pair_char_similarity = fuzz.ratio(edited, original, processor=None) / 100.0` trong `[0.0, 1.0]`.
    - `pair_cer_proxy = Levenshtein.distance(edited, original) / len(edited)` trong `[0.0, +∞)` (được phép `> 1.0` khi bản biên tập rút ngắn).
    - `pair_wer_proxy = Levenshtein.distance(edited.split(), original.split()) / len(edited.split())` trong `[0.0, +∞)` (được phép `> 1.0`).
    - **`pair_length_ratio = len(original) / len(edited)`** trong `(0.0, +∞)` (`PairQualityMetrics` và `QualityAssessedRecord` yêu cầu `gt=0.0`). Dùng tên cột/dòng cố định `length_below_min` (`ratio < min`) và `length_above_max` (`ratio > max`), tuyệt đối không đảo tỷ số.
  - Theo hợp đồng Phase 02 (`PairQualityMetrics._validate_all_or_none`, `QualityAssessedRecord._validate_record_invariants`), cả 4 trường `pair_*` luôn bắt buộc (khác `None`, hữu hạn) khi `has_paired_transcripts=True`. Ngược lại, `word_repetition_ratio_*` (`None` nếu `< 2` từ sau strip dấu câu) và `non_vietnamese_char_ratio_*` (`None` nếu `0` ký tự non-whitespace) có thể thiếu hợp lệ trên bản ghi có cặp; mỗi chỉ số phụ được tính độc lập trên tập cặp có đủ cả 2 phía hợp lệ của riêng chỉ số đó mà không loại cặp khỏi CER/WER/length/similarity.
  - **Cảnh báo RQ5:** `CER/WER proxy` chỉ đo khác biệt văn bản giữa `original` và `edited` (`edited` có thể rút gọn, bổ sung hoặc viết lại). Các tỷ lệ là **tín hiệu sàng lọc** cho `RQ5`, **không** suy ra độ chính xác của engine ASR, **không** lấy `1 − CER` làm accuracy, **không** tự gán nhãn lỗi ASR, **không** tự loại bản ghi hay sinh stopword tự động. Các bản ghi trong cùng `duplicate_cluster_id` có thể đóng góp nhiều quan sát — không diễn giải các dòng như mẫu độc lập đại diện toàn bộ âm thanh VOV.
- **Mẫu số `P` & Bảng tổng hợp `tables/asr_divergence_summary.csv` (18 dòng × 17 cột):**
  - `N = len(corpus.records)`, `P` là số bản ghi có `has_paired_transcripts=True` (không yêu cầu có audio, không gộp cụm, không ghép chéo record, tôn trọng ngoại lệ `is_trial_run and safe_config.skip_sha256`). Khi `P = 0` trên corpus không rỗng, module vẫn `COMPLETED` với 5 tầng `= 0`, mọi phân bố & median `= None`, 18 dòng có `denominator = 0`, `ratio = null`, header template rỗng `0` dòng và không tạo file `manual_review/`.
  - Kiểm định nghiêm ngặt `config.asr_analysis.cer_severity_bins`: đúng **5 mốc** hữu hạn, tăng nghiêm ngặt, bắt đầu từ `0.0`. Năm khóa cố định: `clean_or_near_exact`, `minor_asr_or_edits`, `moderate_divergence`, `heavy_divergence`, `extreme_or_rewrite` (mặc định `[0.0, 0.02, 0.10, 0.25, 0.50]` `[PRELIMINARY]`, tổng bằng `P`).
  - Hiệu chỉ số phụ dùng quy ước `original − edited` và lấy **`median` của các hiệu từng cặp** (`compute_signed_distribution_summary(...).p50`), không lấy hiệu của hai median và không lấy trị tuyệt đối.
  - Bảng `tables/asr_divergence_summary.csv` giữ thứ tự cố định 18 dòng: 4 phân bố cặp (`pair_char_similarity` đặt trong CSV, không mở rộng `AsrAnalysisResult`), 6 phân bố chỉ số phụ (`_original`, `_edited`, `_diff`), 5 tầng CER (có `extreme_overlap_count`, tổng giao bằng `extreme_length_ratio_count`), và 3 dòng `length_below_min`, `length_above_max`, `length_extreme`.
  - Hỗ trợ `extract_paired_metric_vectors(corpus, config)` trả các vector số học hợp lệ trong RAM để Step 09 vẽ histogram/ECDF thật mà không dựng histogram giả từ phân vị.
- **Khai phá mẫu đầu/cuối ẩn nội dung (`tables/asr_template_patterns.csv`) & Tra cứu nội bộ:**
  - Tách 4 nhóm `(variant, edge)` với `variant ∈ {original, edited}`, `edge ∈ {prefix, suffix}`. Chuẩn hóa `NFC` + `casefold()` + thu gọn khoảng trắng trên bản sao RAM (giữ nguyên dấu tiếng Việt).
  - Duyệt token nguyên vẹn bám đầu/cuối trong `template_edge_chars` (mặc định `160`), yêu cầu tối thiểu `TEMPLATE_MIN_ALNUM_UNITS = 4` `[PRELIMINARY]` đơn vị chứa chữ/số.
  - Mỗi record đóng góp tối đa 1 phiếu cho mỗi `(variant, edge, normalized_pattern)` trên mẫu số `P`. Giữ mẫu có `df >= 2` và kiểm tra chính xác `Fraction(df, P) >= Fraction(Decimal(str(min_doc_freq_ratio)))` (tránh sai số ceil số thực). Dùng cây trie loại cụm ngắn bị phần mở rộng trực tiếp cùng tập hỗ trợ bao trùm; giữ lại cả hai khi độ phủ giảm.
  - Đánh số `candidate_no` từ `1` theo `(variant, edge, -df, -pattern_chars, -pattern_units, normalized_pattern)`. Tuyệt đối không xuất chuỗi mẫu, hash nội dung hay ID nguồn vào CSV công khai.
  - Để tra cứu nội bộ trên máy được cấp phép (không gọi tự động qua CLI/stdout/log/file phụ), đối chiếu `processed_records_sha256` và `config_snapshot_sha256` trong `run_metadata.json` / `eda_manifest.json` rồi gọi `lookup_template_candidates_local(corpus, config, candidate_nos=...)` trong RAM. Chỉ template đã được con người duyệt và loại thông tin nhận dạng mới được cân nhắc đưa sang Step 08.
- **Lấy mẫu & Quy trình Human Review làm mù (`manual_review/asr_divergence_samples.csv`):**
  - Rút không hoàn lại bằng RNG cục bộ `random.Random(sampling.random_seed)`: 5 lượt theo 5 tầng CER (`min(quota, ứng viên)`) cộng 1 lượt độc lập nhóm cực đoan (ưu tiên cân bằng hai phía `below_min` và `above_max` khi `quota >= 2`). Hợp duy nhất theo `record_id` (tối đa `min(P, 6 * quota)`, không cắt mất cặp thuộc tầng CER đã trúng lượt cực đoan) và trộn ngẫu nhiên thứ tự cuối để làm mù.
  - Bảng chỉ gồm 6 cột làm mù: `sample_no`, `row_no` (theo thứ tự `record_id` toàn kho giống Step 06), `original_excerpt`, `edited_excerpt`, `review_decision` (trống), `review_note` (trống). Ưu tiên trích đoạn quanh vùng sai khác đầu tiên; loại bỏ ký tự điều khiển/định dạng (`Cc`/`Cf` gồm BOM `\ufeff`, xuống dòng), thu gọn khoảng trắng, trung hòa tiền tố công thức bảng tính (`=`, `+`, `-`, `@` -> `'...`), và giới hạn độ dài `<= max_manual_review_excerpt_chars` sau khi thêm ký tự bảo vệ và `...`.
  - **Cải tiến & Bảo vệ bổ sung (`Revision 01`):**
    - *Cửa sổ trích đoạn giữ bằng chứng sai khác:* Khi hai chuỗi sau làm sạch bằng nhau, luôn trích đoạn đầu (không thêm dấu giả để ép khác nhau). Khi có điểm khác biệt, căn biên từ chỉ được phép dừng trước điểm sai khác (tính cả tiền tố bảo vệ `'` và dấu `...`) để không làm mất ký tự khác nhau; với cặp tiền tố, ưu tiên vùng tiếp giáp và phần mở rộng ở bản dài.
    - *Bảo toàn số mẫu và đối soát corpus:* Publisher độc lập kiểm tra cận suy ra từ JSON `max(B, X) <= M <= min(P, B + X)` (với `B = sum(min(q, n_i))`, `X = min(q, extreme_length_ratio_count)`); trước khi gọi publisher, `pipeline.py` kiểm tra kết quả ASR với corpus đã xác minh (`paired_transcript_count`, `row_no` 1-based thuộc tập cặp, lượt chọn tất định theo `seed`/`quota`, và khớp trích đoạn qua `build_aligned_excerpts`; không dựng trích đoạn khi tắt manual review; mã lỗi tĩnh `asr_corpus_verification_failed`).
    - *Guard ngữ nghĩa hẹp Step 07 (`report.py`):* (1) Tầng chứa `CER min` và `CER max` phải có count dương; (2) cận dưới/trên của `extreme_length_ratio_count` suy ra từ `length_ratio_stats.min/max` và ngưỡng thật (bắt buộc `== P` khi toàn dải nằm ngoài một phía, `<= P - 1` khi một cực trị nằm trong khoảng bình thường, `>= 2` khi vượt hai phía); (3) bất đẳng thức Popoviciu `std <= (max - min) / 2` và kiểm tra chính xác `count == 1` (`min == mean == max`, `std == 0`) cho phân bố JSON & CSV; (4) `2 * pattern_units - 1 <= pattern_chars <= template_edge_chars`; (5) kiểm tra miền `[0, 1]` trước khi so gần đúng cho `ratio`/`doc_freq_ratio` và dùng dung sai chặt `math.isclose(rel_tol=1e-9, abs_tol=1e-12)` vì JSON và CSV dùng chung giá trị float64 chưa làm tròn trong RAM (kể cả `mean(diff) == mean(original) - mean(edited)`).
    - *`repr` an toàn trên bộ nhớ RAM:* Các dataclass nội bộ (`AsrAnalysisOutput`, `PairedMetricVectors`, `TemplateCandidateMatch`, `ManualReviewSelection`) ẩn trường nhạy cảm (`record_ids`, `original_texts`, `edited_texts`, `normalized_pattern`, nội dung DataFrame) khỏi `repr`/`str` để giảm nguy cơ lộ transcript trong notebook. **Lưu ý:** dữ liệu vẫn nằm trong RAM cho tính toán và tra cứu cục bộ được cấp phép qua thuộc tính trực tiếp.
  - Khi chạy rà soát dữ liệu thật (chỉ sau khi được yêu cầu riêng), người đọc được phép ghi nhận các kết luận: *nghi sai nhận dạng ASR*, *biên tập hình thức*, *rút gọn/bổ sung*, *viết lại*, *hỗn hợp*, hoặc *chưa đủ bằng chứng*. Chỉ kết luận lỗi ASR khi có bằng chứng đối chiếu thích hợp (không điền sẵn kết luận, không sửa trực tiếp artifact đã băm SHA-256). Chỉ đưa số liệu tổng hợp đã loại PII vào tài liệu Git.

---

## 9. Thiết kế & Quy ước `topic_discovery.py` (Step 08 — Decision Gate 4, RQ1)

- **Mục tiêu nghiên cứu & Ranh giới phạm vi:**
  - Khám phá cấu trúc chủ đề không giám sát ở cấp cụm trùng lặp để phục vụ **RQ1** và cung cấp bằng chứng thực nghiệm giúp con người thiết kế taxonomy Giai đoạn 04 (`taxonomy_frozen=False`, tuyệt đối không dùng `existing_category`, không tự chốt số lớp hay đặt tên chủ đề, không xuất bảng ánh xạ toàn bộ bản ghi → cụm chủ đề).
  - Ký hiệu `N = len(corpus.records)` là tổng số bản ghi đầu vào và `G` là số `duplicate_cluster_id` duy nhất (kể cả singleton; không hardcode `2.611` hay `2.521`). Phân biệt rạch ròi **cụm trùng lặp đầu vào** (`duplicate_cluster_id` từ Phase 02) với **nhóm chủ đề đầu ra** (`topic_no = 1..K` của K-Means / NMF).
- **Thứ tự chọn tập văn bản đại diện cụm & Khớp tuyệt đối Step 04:**
  1. *Usability cấp bản ghi:* Áp dụng đúng quy tắc `is_variant_usable` của Step 04 (tồn tại file, `extraction_succeeded=True`, `integrity_passed=True` theo chính sách Phase 02 và `text.strip()` khác rỗng). Chọn biến thể theo `topic_discovery.text_preference` (`edited_first` hoặc `original_first`), chỉ fallback sang biến thể còn lại khi biến thể ưu tiên không `usable`. Không nối hai bản; nếu `edited` khả dụng nhưng ngắn hơn `min_char_length` thì **không** tự lấy `original` dài hơn trên cùng `record_id` để lách ngưỡng.
  2. *Ngưỡng độ dài trước khi loại template:* Kiểm tra `len(chosen.strip()) >= min_char_length` (mặc định `50` `[PRELIMINARY]`) trên tất cả bản ghi trong cụm (nếu một thành viên không đạt vẫn xét thành viên khác cùng cụm). Số cụm có ít nhất một ứng viên đạt ở mốc này bằng chính xác `eligibility_counts["topic_discovery_clusters"]` của Step 04 (`eligible_step04 == clusters_used + empty_after_template_removal`).
  3. *Làm sạch & Chọn 1 đại diện duy nhất mỗi cụm:* Làm sạch từng ứng viên đủ dài; trong các ứng viên còn nội dung (`cleaned_text != ""`), chọn đúng 1 đại diện theo thứ tự tất định: ưu tiên đúng biến thể được cấu hình (`is_preferred_variant`), rồi độ dài `len(chosen.strip())` giảm dần, rồi `record_id` tăng dần. Tập đại diện đưa vào mô hình được sắp theo `duplicate_cluster_id` tăng dần. Chỉ số `row_no` phục vụ rà soát là 1-based (`1..N`) theo `record_id` tăng dần của toàn corpus giống Step 06–07.
  4. *Bảo toàn 3 lý do loại cụm:* Luôn xuất đủ 3 khóa trong `exclusion_reasons` kể cả khi bằng `0`: `no_usable_text` (cụm không có biến thể khả dụng), `below_min_char_length` (có text khả dụng nhưng mọi thành viên đều `< min_char_length`), và `empty_after_template_removal` (đạt độ dài nhưng toàn bộ ứng viên rỗng sau làm sạch template/stopword/token `< 2` ký tự trước thống kê DF). Mỗi cụm bị loại được đếm đúng 1 lần: `G == clusters_used + clusters_excluded` và `sum(exclusion_reasons.values()) == clusters_excluded`. Không gộp các văn bản bị mất toàn bộ đặc trưng sau lọc `tfidf_min_df`/`tfidf_max_df` (`zero_vector_count`) vào 3 lý do này.
- **Làm sạch tiếng Việt, Tài nguyên tùy chọn & Băm SHA-256 đơn nguồn:**
  - Chuẩn hóa Unicode `NFC`, loại ký tự điều khiển/định dạng (`Cc`/`Cf`), tùy chọn tách từ `pyvi.ViTokenizer.tokenize` (chỉ nạp lười khi `use_vietnamese_word_segmentation: true`; nếu thiếu gói `pyvi` thì dừng với mã lỗi `missing_pyvi_backend`, tuyệt đối không tự chuyển sang tách khoảng trắng), chuyển chữ thường giữ nguyên dấu tiếng Việt và tách đơn vị từ `\b\w+\b` nhất quán cho cả văn bản, stopword và template.
  - Template mở đầu (`prefix`) và kết thúc (`suffix`) chỉ khớp bám chặt ở đầu hoặc cuối dãy token (ưu tiên mẫu dài nhất trước), tuyệt đối không xóa câu giống template nằm ở giữa bản tin và không thay thế chuỗi con. Stopword/cụm từ được loại theo ranh giới token từ trái sang phải (ưu tiên cụm dài nhất khi chồng lấn), sau đó giữ các token độ dài `>= 2` ký tự từ (`\b\w\w+\b`).
  - *Tài nguyên mặc định & Cờ CLI tùy chọn:* Mặc định dùng danh sách hư từ tiếng Việt tối thiểu có phiên bản công khai trong module (`DEFAULT_TOPIC_STOPWORDS_VERSION = "vi_minimal_experimental_v1"`, 40 hư từ chức năng thuần ngữ pháp `[EXPERIMENTAL]`, không chứa từ chủ đề) và danh sách template rỗng (`DEFAULT_TOPIC_TEMPLATES_VERSION = "empty_default_v1"`, không tự động dùng ứng viên template chưa duyệt của Step 07). Do `TopicDiscoveryConfig` khóa `extra="forbid"`, khi đã có danh sách do con người duyệt sạch PII, người vận hành truyền qua hai cờ CLI chỉ đọc tùy chọn:
    - `--topic-stopwords-file configs/<ten_file>.txt`: tệp UTF-8 `.txt` tương đối nằm dưới `configs/` của `repo_root`; mỗi dòng một từ hoặc cụm từ (bỏ qua dòng trống và dòng chú thích bắt đầu bằng `#`; từ chối dòng chứa ký tự tab `\t` hoặc không sinh được token từ hợp lệ với mã `invalid_topic_stopwords_format`); được hợp nhất (union khử trùng) với danh sách mặc định `vi_minimal_experimental_v1`.
    - `--topic-templates-file configs/<ten_file>.txt`: tệp UTF-8 `.txt` tương đối dưới `configs/`; mỗi dòng theo định dạng `<edge>\t<cụm mẫu>` phân cách bằng đúng 1 ký tự tab với `<edge>` là `prefix` hoặc `suffix` (bỏ qua dòng trống và dòng `#`, khử trùng mẫu lặp; từ chối dòng sai định dạng hoặc mẫu rỗng token với mã `invalid_topic_templates_format`); được hợp nhất với danh sách template mặc định.
  - *An toàn đường dẫn, UTF-8 BOM, Đọc một lần & Vị trí `resource_fingerprints`:* Giới hạn chặt dưới `configs/` theo `repo_root` hiệu lực (độc lập CWD, chặn `..`, đường dẫn tuyệt đối/ổ đĩa/UNC, symlink/junction, thư mục, sai đuôi `.txt`). CLI **từ chối ngay với mã thoát `2` (`topic_resources_without_topic_discovery`)** nếu truyền `--topic-stopwords-file` hoặc `--topic-templates-file` trong mọi chế độ chỉ đọc (`--validate-config`, `--verify-inputs`, `--dry-run`) hoặc khi `--modules` không chứa `topic_discovery`. Tệp UTF-8 hợp lệ có hoặc không có UTF-8 BOM (`\xef\xbb\xbf`) đều được chấp nhận (từ chối byte không phải UTF-8 hợp lệ hoặc chứa NUL `\x00`): hệ thống tính SHA-256 trên **đúng bytes gốc đọc một lần** (bao gồm cả BOM nếu có) rồi bỏ tiền tố `\ufeff` trước khi parse. Trong một lượt chạy pipeline, mỗi tệp tài nguyên khác nhau chỉ gọi `read_bytes()` **đúng 1 lần** để tạo `TopicResourceSnapshot` bất biến truyền chung cho runner và tầng đối soát corpus/fingerprint (**không cache toàn cục**, mỗi lượt chạy mới đọc lại từ đĩa). Vị trí thực của dấu vân tay: nằm trong `module_executions[*].resource_fingerprints` của `eda_summary.json` và `run_metadata.json` (khóa không tiền tố như `default_stopwords_sha256`, `effective_stopwords_sha256`, `custom_*_file_sha256`, `segmentation_backend_sha256`), và nằm ở khóa cấp cao nhất `resource_fingerprints` của `eda_manifest.json` với tiền tố `<module_name>:` (ví dụ `topic_discovery:effective_stopwords_sha256`). Tuyệt đối không lưu đường dẫn hay nội dung tệp tài nguyên vào JSON/log/lỗi.
- **Một ma trận TF-IDF chung, K-Means, NMF & Độ ổn định Hungarian:**
  - *Ma trận chung:* Học đúng 1 lần `TfidfVectorizer` thưa (CSR, `float64`) trên tập `clusters_used` đại diện cụm theo cấu hình (`tfidf_min_df=5`, `tfidf_max_df=0.85`, `tfidf_ngram_range=(1, 2)`, `tfidf_max_features=10000`, `k_values=[6, 8, 10, 12, 14, 16]` mặc định trong `configs/analysis.example.yaml` `[EXPERIMENTAL]`; phân biệt rõ với `[2, 3, 4, 18, 19]` của bộ kiểm thử đối chứng synthetic A; không dùng đặc trưng baseline SVM Step 05, không densify toàn ma trận). Nếu `clusters_used == 0` hoặc mọi `K >= clusters_used`, đánh dấu toàn bộ `K` là `skipped` (`no_usable_clusters` / `k_ge_clusters_used`) mà không ép fit TF-IDF. Nếu cần fit mà `min_df`/`max_df` xung đột, từ vựng rỗng hoặc toàn ma trận bằng `0`, ném `TopicDiscoveryConfigError` có mã an toàn. Nếu chỉ một số hàng trở thành vector `0` sau lọc DF/`max_features`, loại các hàng đó khỏi phép fit, giữ ánh xạ về đúng `row_no` gốc, ghi rõ `zero_vector_count`, `n_fit = clusters_used - zero_vector_count` làm mẫu số mô hình và phát cảnh báo `"tfidf_zero_vectors_excluded_from_fit"` (kể cả khi tắt CSV).
  - *Ngân sách fit & Tái sử dụng lượt chính:* Với mỗi `K` theo thứ tự cấu hình, chỉ đánh giá khi `2 <= K < n_fit` (trong lượt có ít nhất 1 `K` được fit TF-IDF, mọi `K >= n_fit` đều đưa vào `k_values_skipped` với mã `k_ge_n_fit`). Lượt chính dùng `config.seed` (mặc định `42`) để xuất metrics, kích thước, từ khóa và mẫu đại diện. Các `stability_seeds` (mặc định `[42, 43, 44]`) lấy theo thứ tự phân biệt, tái sử dụng ngay kết quả lượt chính nếu trùng seed và **không** tự chèn `config.seed` vào trung bình stability nếu `config.seed` nằm ngoài `stability_seeds` (tối đa 1 lần fit cho mỗi bộ `(model, K, seed)` — tối đa `36` lượt fit ở cấu hình mặc định 6 giá trị `K`; tuyệt đối không fit lại mô hình để kiểm định đầu ra).
  - *K-Means:* `KMeans(n_clusters=K, random_state=seed, n_init="auto")`. Silhouette trung bình tính bằng `silhouette_score(X_fit, labels, metric="euclidean")` bắt buộc hữu hạn khi `2 <= số cụm thực khác rỗng < n_fit` và `null` trong các trường hợp còn lại. Khi thiếu vector phân biệt hoặc phát sinh cụm rỗng, đánh dấu `status="degenerate"` (`insufficient_distinct_vectors` / `kmeans_empty_cluster`), phát cảnh báo `"kmeans_degenerate_cluster_detected"`, không trích từ khóa/đại diện giả từ tâm rỗng và không dùng nghiệm suy biến cho `kmeans_stability_hungarian`. Đại diện mỗi chủ đề xếp theo khoảng cách Euclidean tới centroid tăng dần (hòa theo `row_no` tăng dần), lấy tối đa `min(representatives_per_cluster, topic_size)` mẫu trong đúng nhóm được gán. **Quy ước schema:** `TopicKMetrics` trong JSON chứa `kmeans_silhouette`, `nmf_reconstruction_error`, `kmeans_stability_hungarian`, `nmf_stability_hungarian`, và một cặp `(min_cluster_size, max_cluster_size)` lấy từ **lượt K-Means chính (`config.seed`)**; kích thước từng chủ đề của cả K-Means lẫn NMF đều được xuất riêng trong `tables/topic_model_selection.csv` để Step 09 vẽ `fig_08`.
  - *NMF:* `NMF(n_components=K, init="nndsvda", random_state=seed, solver="cd", beta_loss="frobenius", shuffle=True, max_iter=500)`. Nếu `n_features < K` khiến `nndsvda` bất khả thi, NMF ghi riêng `status="skipped"` (`nmf_nndsvda_k_gt_n_features`, `nmf_reconstruction_error=null`, `nmf_stability_hungarian=null`) mà không tự đổi `init`, vẫn giữ kết quả K-Means ở cùng `K`. Sai số tái tạo lấy trực tiếp từ chuẩn Frobenius `reconstruction_err_` ($X \approx W H$). Từ khóa trích từ hàng `H[t]` (giữ nguyên từ khóa kể cả khi thành phần không thắng argmax lần nào). Kích thước và mẫu đại diện gán theo `argmax_t W[i, t]` (hòa điểm dương chọn chỉ số nhỏ nhất; hàng `W[i]` toàn `0` được tách riêng vào `unassigned_count`, không dồn vào topic `1`; thành phần `topic_size == 0` xuất `0` đại diện). Đại diện xếp theo `W[i, t]` giảm dần (hòa theo `row_no` tăng dần) — lưu ý **`W[i, t]` là độ trội của thành phần không âm, không phải xác suất**, và một bản tin vẫn có thể mang nhiều chủ đề phụ. **Xử lý `ConvergenceWarning` (Revision 01):** mọi seed không hội tụ đều kích hoạt cảnh báo cấp run `"nmf_convergence_warning_detected"` (không làm mất các cảnh báo khác); nếu bất kỳ seed nào trong `stability_seeds` không hội tụ thì **`nmf_stability_hungarian = null`** (không bỏ riêng seed lỗi rồi lấy trung bình phần còn lại), trạng thái của cặp `(nmf, K)` chuyển thành `completed_with_caution` với `diagnostic_code = "nmf_convergence_warning"` (nếu lượt chính không hội tụ) hoặc `"nmf_stability_nonconvergence"` (nếu chỉ seed khác trong tập stability không hội tụ). Riêng khi **chỉ seed chính không hội tụ và nằm ngoài `stability_seeds`**, giữ `completed_with_caution` / `nmf_convergence_warning` cho lượt chính và vẫn tính `nmf_stability_hungarian` trên đúng tập `stability_seeds` đã cấu hình khi tất cả seed đó hội tụ hợp lệ. *Giới hạn phương pháp:* khởi tạo tất định `NNDSVDa` chỉ đổi thứ tự cập nhật tọa độ qua `shuffle=True`, nên điểm stability đổi seed của NMF thường cao hơn khởi tạo ngẫu nhiên và cần được đọc thận trọng cùng sai số, phân bố kích thước và nội dung mẫu.
  - *Xếp hạng từ khóa & Độ ổn định Hungarian:* Từ khóa mỗi chủ đề chỉ lấy trọng số dương hữu hạn (`> 0`), sắp giảm dần, hòa theo chuỗi `NFC` tăng dần, giới hạn `top_k_keywords` (mặc định `15`). Với mỗi `(model, K)` độc lập, lập ma trận Jaccard $J \in [0, 1]^{K \times K}$ với $J_{a,b} = \frac{|A_a \cap B_b|}{|A_a \cup B_b|}$ cho từng cặp seed không thứ tự `i < j` (với 3 seed có đúng 3 cặp), giải bài toán ghép cặp một-một cực đại bằng `scipy.optimize.linear_sum_assignment(-J)` và lấy trung bình cộng điểm các cặp seed trong `[0, 1]`. Nếu có `< 2` seed phân biệt hoặc bất kỳ seed nào có chủ đề rỗng từ khóa dương thì `stability = null` kèm mã chẩn đoán (`stability_insufficient_distinct_seeds` / `stability_insufficient_valid_seeds`).
- **Hợp đồng 6 tệp đầu ra & Hướng dẫn đọc Decision Gate 4 trực tiếp từ 3 bảng CSV:**
  - Sáu tệp chuẩn dưới `artifacts/reports/<run_tag>/` (khi bật `reporting.export_csv_tables: true`, `reporting.export_manual_review_bundles: true` và có `K` khả thi; dùng `--force-overwrite` để ghi đè đích đã có manifest hợp lệ):
    1. `tables/topic_model_selection.csv` (`public_aggregate`): dạng dài, gồm đúng `K` dòng (`topic_no = 1..K`, **không** thêm dòng summary riêng) cho mỗi `(model, K)` đã fit và đúng `1` dòng trạng thái (`topic_no/topic_size/unassigned_count/metric_value/stability_hungarian` để trống) cho mỗi `(model, K)` bị `skipped`. Ví dụ trên bộ đối chứng A (`K = [2, 3, 4, 18, 19]`, `n_fit = 18`), bảng có đúng $2 \times (2 + 3 + 4) + 4 = 22$ dòng dữ liệu và cả `K = 18, 19` đều mang mã `k_ge_n_fit`. **Lưu ý quan trọng khi đọc/tổng hợp:** các cột cấp corpus và cấp `(model, K)` (`total_clusters_input`, `clusters_used`, `clusters_excluded`, `excluded_*`, `n_fit`, `zero_vector_count`, `unassigned_count`, `metric_value`, `stability_hungarian`) được lặp lại trên từng dòng `topic_no` để tự mô tả — **tuyệt đối không cộng gộp (`SUM`)** các cột này qua các dòng `topic_no`; chỉ `sum(topic_size) + unassigned_count == n_fit` trong phạm vi từng cặp `(model, K)` đã fit.
    2. `tables/topic_top_keywords.csv` (`public_aggregate`): chỉ gồm `(model, k, topic_no, rank, term_no, weight)`, trong đó `term_no` (`1..V`, luôn kiểm định `<= tfidf_max_features`) là mã số nguyên nội bộ theo thứ tự từ vựng `NFC` của cùng lượt chạy (không chứa từ tiếng Việt thô hay hash từ).
    3. `manual_review/topic_representatives.csv` (`local_only_sensitive`): bảng nhạy cảm duy nhất của Step 08, tách rõ hai loại dòng không nhân chéo: `row_kind="keyword"` mang từ tiếng Việt thô `keyword` (bắt buộc qua kiểm định ngữ pháp token TF-IDF `\w\w+`, đúng `tfidf_ngram_range`, NFC, không khoảng trắng kép/control, không tiền tố công thức `= + - @`, tôn trọng từ ghép PyVi có `_` và chữ số) cùng khóa ghép `(model, k, topic_no, keyword_rank, term_no, weight)`, và `row_kind="representative"` mang tối đa `5` mẫu mặc định mỗi nhóm cùng `(model, k, topic_no, sample_rank, row_no, variant, distance_or_score, excerpt)`. **Bảo vệ trích đoạn ngắn (Revision 01):** chuẩn hóa NFC, bỏ `Cc`/`Cf`/BOM và thu gọn khoảng trắng trước khi cắt; trần cứng là `min(sampling.max_manual_review_excerpt_chars, 400)` ký tự (tính cả dấu lược `...` và tiền tố trung hòa công thức `'`); ngay cả khi văn bản ngắn hơn hoặc bằng trần cũng chỉ xuất tối đa `75%` phần nội dung đã chuẩn hóa (cắt tại ranh giới từ gần nhất khi khả thi rồi nối `...`, hoặc dùng chỉ báo cố định `[SHORT_TEXT_REDACTED]` không chứa nội dung nếu văn bản `< 4` ký tự), không bao giờ xuất trọn toàn văn bản tin ngắn, không xuất `record_id`, `local_key` hay đường dẫn. Nếu đặt `reporting.export_manual_review_bundles: false`, hệ thống không xuất từ khóa thô hay trích đoạn ở bất kỳ tệp nào — khi đó **không đủ bằng chứng định tính để duyệt Gate 4**.
    4. `eda_summary.json`, `run_metadata.json`, `eda_manifest.json`: lưu `TopicDiscoveryResult` (`taxonomy_frozen=false`), `module_executions[*].resource_fingerprints` (JSON/metadata), `resource_fingerprints` cấp cao nhất có tiền tố module và SHA-256 kiểm chứng toàn bộ artifact (manifest).
  - **Quy trình đọc 3 CSV phục vụ Decision Gate 4 (dành cho con người sau khi chạy cục bộ được phép):**
    1. *Kiểm tra điều kiện tiên quyết:* Xác nhận **Decision Gate 2** (Step 03) đã chốt đúng snapshot cụm trùng lặp (`processed_records_sha256`); nếu cấu hình khử trùng lặp Phase 02 thay đổi thì bắt buộc chạy lại Step 08 trên snapshot mới. *(Lưu ý tách biệt: **Decision Gate 3** thuộc Step 05 về giới hạn token/chunking; việc rà soát danh sách ứng viên template phát thanh là hoạt động rà soát riêng của **Step 07** trước khi cân nhắc đưa sang `--topic-templates-file` ở Step 08.)* Chỉ rà soát trên các mẫu phát thanh đã được kiểm soát sạch PII nội bộ.
    2. *Kiểm tra độ phủ & chẩn đoán (`tables/topic_model_selection.csv`):* Đọc `total_clusters_input` ($G$), `clusters_used`, 3 cột `excluded_*`, `zero_vector_count`, `n_fit`, `status` và `diagnostic_code` để nắm tỷ lệ cụm thực sự tham gia mô hình.
    3. *Khoanh vùng ứng viên `K` theo từng thuật toán:* Chỉ so sánh Silhouette giữa các `K` trong nội bộ K-Means và so sánh `nmf_frobenius_error` trên cùng ma trận $X$ trong nội bộ NMF (tuyệt đối không cộng gộp hai thang đo và không mặc định `K` có lỗi Frobenius nhỏ nhất là số lớp thật vì lỗi NMF thường giảm đơn điệu khi tăng `K`). Kết hợp đọc `stability_hungarian` và phân bố `topic_size` (phát hiện cụm quá nhỏ/rỗng hoặc một cụm khổng lồ nuốt phần lớn kho).
    4. *Đối chiếu từ khóa & mẫu đại diện (`manual_review/topic_representatives.csv` ↔ `tables/topic_top_keywords.csv`):* Lọc `row_kind == "keyword"` (khớp 1-1 với `tables/topic_top_keywords.csv` qua `(model, k, topic_no, keyword_rank == rank, term_no)`) để đọc nhóm từ đặc trưng kể cả cho thành phần NMF có `topic_size == 0`; sau đó lọc `row_kind == "representative"` đọc tối đa `5` trích đoạn mặc định mỗi nhóm. Ghi nhận rõ nhóm nào đồng nhất về chủ đề, nhóm nào trộn nhiều chủ đề, nhóm nào bị chi phối bởi khuôn mẫu lời dẫn chương trình (template/boilerplate) và nhóm nào phản ánh thể loại/hình thức phát thanh.
    5. *Tách bạch khái niệm cho Taxonomy Phase 04:* Khi tổng hợp ghi chú cho Giai đoạn 04, phân biệt rõ ở mức khái niệm giữa **`primary_topic`** (chủ đề nội dung chính, ví dụ giáo dục, y tế, giao thông), **`secondary_topics`** (các chủ đề phụ cùng xuất hiện trong bản tin đa chủ đề), **`content_type`** (thể loại/khuôn phát thanh như bản tin tổng hợp, chuyên mục, phóng sự, phỏng vấn), **`UNKNOWN`** (có nội dung rõ nhưng nằm ngoài hệ chủ đề hiện hành) và **`INSUFFICIENT_INFORMATION`** (văn bản quá ngắn, đứt đoạn hoặc chỉ còn lời chào/nhạc hiệu không đủ căn cứ gán chủ đề).
    6. *Vòng lặp tinh chỉnh & Phê duyệt Gate 4:* Nếu phát hiện stopword hoặc lời dẫn chương trình làm nhiễu cụm, cập nhật tệp tài nguyên đã duyệt dưới `configs/*.txt` và **chạy lại Step 08**; Notebook 04 (Step 10) sẽ dùng để đối chiếu trực quan bổ sung trên đúng phiên bản artifact đó. **Chỉ Chủ dự án (Project Owner) hoặc Domain Reviewer mới có thẩm quyền kết luận Decision Gate 4**; chỉ ghi kết luận vào `research/experiment_log.md` sau khi đã có kết quả chạy thật được người dùng xác nhận và yêu cầu ghi.
- **Cảnh báo Rò rỉ Khái niệm (Conceptual Leakage) & Tách biệt `duplicate_cluster_id`:**
  - Vì Step 08 chạy khám phá không giám sát trên toàn bộ tập đại diện cụm **trước khi chia tập `Gold Test`** ở Phase 05, kết quả Step 08 tồn tại nguy cơ **rò rỉ khái niệm (conceptual leakage)** nếu dùng sai mục đích.
  - Mọi kết quả từ Step 08 **chỉ được diễn giải ở mức cấu trúc vĩ mô** để hỗ trợ con người định hình hệ nhãn Phase 04. **Tuyệt đối nghiêm cấm** dùng danh sách từ khóa, chỉ số cụm (`topic_no`/cluster ID của K-Means hoặc NMF) hay các mẫu đại diện đã đọc ở Step 08 làm nhãn gán sẵn, gợi ý pre-annotation, đặc trưng đầu vào (features), quy tắc lọc mẫu hay biến phân tầng (stratification variable) cho Giai đoạn 05–07.
  - Khóa `duplicate_cluster_id` từ Phase 02 là **khóa nhóm chống rò rỉ dữ liệu giữa các tập chia** (group-aware splitting key để không tách các bản sao trùng/gần trùng sang hai phía Train và Test), phải được giữ **tách biệt hoàn toàn** với biến phân tầng nhãn chủ đề ở Phase 05.

---

## 10. Lệnh Kiểm chứng (Synthetic Offline) & Lệnh Chạy Cục bộ Tương lai

### Các lệnh đã kiểm chứng trên synthetic offline (Step 08 · Revision 01)

```powershell
$py = ".\.venv\Scripts\python.exe"
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
$env:OMP_NUM_THREADS = "1"
$env:OPENBLAS_NUM_THREADS = "1"
$env:MKL_NUM_THREADS = "1"
$base = ".pytest_cache/step08_rev01_" + [guid]::NewGuid().ToString("N")
New-Item -ItemType Directory -Path $base -Force | Out-Null

# 1. Kiểm thử Step 08 (Bộ đối chứng A, B, ma trận T01–T10 & 5 ca hồi quy Rev 01 với sklearn/scipy thật):
& $py -m pytest tests/analysis/test_topic_discovery.py -v -rs --basetemp="$base/topic"

# 2. Hồi quy toàn bộ Phase 02 & Phase 03:
& $py -m pytest tests/analysis/ -q -rs --basetemp="$base/analysis"
& $py -m pytest tests/preprocessing/ tests/analysis/ -q -rs --basetemp="$base/all"
& $py -m pytest tests/preprocessing/ tests/analysis/ --import-mode=importlib -q -rs --basetemp="$base/importlib"

# 3. Kiểm tra lint, format & CLI nền:
& $py -m ruff check vov_data_analysis scripts tests/analysis
& $py -m ruff format --check vov_data_analysis/topic_discovery.py tests/analysis/test_topic_discovery.py vov_data_analysis/pipeline.py vov_data_analysis/report.py scripts/run_eda.py
& $py scripts/run_eda.py --help
& $py scripts/run_eda.py --config configs/analysis.example.yaml --validate-config
```

### Lệnh tham khảo chạy trên dữ liệu cục bộ (**chỉ tham khảo, tuyệt đối CHƯA chạy trên dữ liệu thật trong nhiệm vụ này**)

```powershell
# Chạy riêng Step 08 (Decision Gate 4 — chỉ tham khảo, CHƯA chạy trên kho dữ liệu thật):
.\.venv\Scripts\python.exe scripts/run_eda.py --modules topic_discovery --output-dir artifacts/reports/eda_gate4_topics

# Chạy riêng Step 07 (asr_analysis) trên dữ liệu cục bộ (CHƯA chạy trong lần build này):
.\.venv\Scripts\python.exe scripts/run_eda.py --modules asr_analysis --output-dir artifacts/reports/eda_step07_asr

# Chạy riêng Step 06 (audio_stats) trên dữ liệu cục bộ:
.\.venv\Scripts\python.exe scripts/run_eda.py --modules audio_stats --output-dir artifacts/reports/eda_step06_audio

# Chạy Gate 3 (Step 05) khi đã cấu hình local tokenizers trong configs/analysis.local.yaml:
.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --modules transcript_stats token_analysis --output-dir artifacts/reports/eda_gate3_tokens

# Chạy riêng Step 04 (corpus_stats):
.\.venv\Scripts\python.exe scripts/run_eda.py --modules corpus_stats --output-dir artifacts/reports/eda_step04_corpus

# Chạy riêng Step 03 (Gate 2):
.\.venv\Scripts\python.exe scripts/run_eda.py --modules dedup_audit --output-dir artifacts/reports/eda_gate2_dedup
```
> Hiện tại mọi bước trên mới kiểm chứng trên dữ liệu synthetic offline; **Gates 2, 3, 4 vẫn ở trạng thái `pending`**.

---

## Lưu ý Bảo mật & Các Việc Chưa Chạy

- `artifacts/reports/` và `configs/analysis.local.yaml` bị `.gitignore` loại trừ; tuyệt đối không đưa dữ liệu VOV thật, từ khóa chưa rà soát PII hoặc trích đoạn transcript lên Git.
- Step 09 và Step 10A (4 notebooks sạch + `test_notebook_hygiene.py`) đã triển khai và kiểm thử trên synthetic offline; **chưa thực hiện Step 10B–10C** (chưa chạy trên dữ liệu VOV thật và chưa phê duyệt Gates 2–4).

---

---

## 10. Trực quan hóa, Báo cáo Đầy đủ & Tái sử dụng 4 lớp (Step 09)

> **Lưu ý:** Các lệnh PowerShell dưới đây chỉ mang tính **minh họa vận hành** — **chưa** chạy trên dữ liệu VOV thật trong phiên triển khai Step 09 (chỉ chạy kiểm thử trên fixture synthetic cô lập trong `tmp_repo`).

### 10.1. Ví dụ lệnh PowerShell tại thư mục gốc `VOV-TopicLens/`

```powershell
$py = ".\.venv\Scripts\python.exe"

# 1. Dry-run (chỉ kiểm định cấu hình & đầu vào Phase 02, không chạy runner hay ghi đĩa)
& $py scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --dry-run

# 2. Chạy đầy đủ (full) — điều phối 7 module hoạt động, 8 hình PNG, Markdown & JSON
& $py scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --output-dir artifacts/reports/eda_v1

# 3. Chạy từng phần (partial) — luôn mang technical_status="partial" và bị chặn khỏi eda_v1
& $py scripts/run_eda.py --config configs/analysis.example.yaml --modules corpus_stats dedup_audit --output-dir artifacts/reports/eda_partial_check

# 4. Dựng lại báo cáo từ kết quả complete đã xác minh đủ 4 lớp (--report-only)
#    Mặc định đích là thư mục anh em `<tên_nguồn>_report` (ví dụ artifacts/reports/eda_v1_report).
& $py scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --report-only --from-artifacts artifacts/reports/eda_v1

# 5. Chỉ định đích tường minh cho --report-only (cấm trùng hoặc lồng nhau với nguồn kể cả --force-overwrite)
& $py scripts/run_eda.py --config configs/analysis.example.yaml --local-config configs/analysis.local.yaml --report-only --from-artifacts artifacts/reports/eda_v1 --output-dir artifacts/reports/eda_v1_rebuilt
```

Gọi CLI trống (`& $py scripts/run_eda.py` không truyền cờ nào) bị từ chối sớm với mã thoát `2` (`empty_cli_invocation`). Chỉ truyền cờ bổ trợ như `--force-overwrite`, `--output-dir`, `--allow-trial-input` đứng riêng hoặc cờ tài nguyên mà không có yêu cầu chạy tường minh (`--config <yaml>`, `--local-config <yaml>`, `--allow-trial-input --output-dir <dir>`, hoặc một cờ chế độ) cũng bị từ chối sớm trước I/O với mã thoát `2` (`missing_explicit_execution_mode`).

### 10.2. Cấu trúc thư mục đầu ra `full`

```text
artifacts/reports/<run_tag>/
├── eda_summary.json             # Báo cáo tổng hợp chuẩn hóa (khớp schemas/eda_report.schema.json)
├── eda_report.md                # Báo cáo Markdown tiếng Việt UTF-8 (công khai an toàn)
├── run_metadata.json            # Siêu dữ liệu tái lập, seed, UTC timestamps, config_snapshot_sha256
├── eda_manifest.json            # Kích thước byte & SHA-256 của mọi tệp (ghi cuối cùng, không tự băm)
├── tables/*.csv                 # Bảng tổng hợp công khai (khi export_csv_tables=true)
├── figures/                     # 8 biểu đồ PNG 300 DPI (DejaVu Sans, Agg)
│   ├── 01_modality_coverage.png
│   ├── 02_quality_flags_and_cooccurrence.png
│   ├── 03_transcript_length_distribution.png
│   ├── 04_token_overflow_comparison.png
│   ├── 05_audio_duration_and_correlation.png
│   ├── 06_dedup_cluster_and_similarity.png
│   ├── 07_asr_divergence_distribution.png
│   └── 08_topic_k_selection_and_sizes.png
└── manual_review/*.csv          # Gói rà soát cục bộ (chỉ khi export_manual_review_bundles=true)
```

### 10.3. Điều kiện kiểm tra tái sử dụng 4 lớp (`verify_eda_outputs` & `can_reuse_artifacts`)

| Lớp | Nội dung xác minh | Mã lỗi khi sai lệch |
| --- | --- | --- |
| **1. Đầu ra** | Nguồn `complete`, `review_status != rerun_required`, khớp chéo `run_id`/`version`/`InputFingerprints`/`safe_config`/`module_executions`/`resource_fingerprints`, kiểm tra đủ danh mục tệp kỳ vọng (cấm xóa cả tệp lẫn dòng manifest), giải mã PNG, schema bảng CSV và SHA-256 từng byte. | `incomplete_manifest`, `artifact_checksum_mismatch`, `metadata_summary_mismatch` |
| **2. Đầu vào** | Nạp & kiểm chứng lại Phase 02 qua `load_verified_corpus()`, so sánh toàn bộ 7 trường `InputFingerprints`. | `input_checksum_mismatch` hoặc mã lỗi gốc `InputIntegrityError` |
| **3. Cấu hình** | So sánh `SafeAnalysisConfigSnapshot` và `config_snapshot_sha256` chuẩn tắc (`paths.output_dir` được loại khỏi snapshot nên đổi `--output-dir` không làm hỏng lớp 3). | `config_mismatch` |
| **4. Tài nguyên** | Tính lại trực tiếp từ tài nguyên đang có trên đĩa/môi trường (`token_analysis`: TF-IDF/local tokenizers/`from pyvi import ViTokenizer`/Qwen; `transcript_stats`: `pyvi_runtime` nếu có model dùng `pyvi`; `topic_discovery`: stopwords/templates/segmentation; `audio_stats`: `probe_runtime` + `probe_metadata_digest` từ `audio_summary.csv` qua parser `float_precision="round_trip"` + băm luồng `eligible_audio_content_sha256` không probe lại audio). Với module/nhánh `skipped` do thiếu tài nguyên, xác minh lại điều kiện khả dụng thực tế (module chủ động tắt không phụ thuộc backend). Khi `audio_stats` hoàn tất nhưng `export_csv_tables=false`, từ chối tái sử dụng bằng `insufficient_reuse_evidence` do thiếu bảng bằng chứng `audio_summary.csv`. | `resource_fingerprint_mismatch`, `insufficient_reuse_evidence` |

### 10.4. Mã lỗi thường gặp & Cách khắc phục

| Mã lỗi | Mã thoát CLI | Nguyên nhân & Cách xử lý |
| --- | --- | --- |
| `empty_cli_invocation` / `missing_explicit_execution_mode` / `conflicting_modes` / `missing_from_artifacts` | `2` | Sai tổ hợp cờ CLI hoặc truyền cờ bổ trợ (như `--force-overwrite`) đứng riêng; truyền đúng một chế độ hợp lệ hoặc `--config <yaml>`. |
| `source_target_overlap` | `2` | Nguồn và đích `--report-only` trùng hoặc lồng nhau; chọn thư mục anh em khác (hoặc bỏ `--output-dir` để dùng `<tên_nguồn>_report`). |
| `reserved_official_output_dir_for_trial` | `2` | Dữ liệu `is_trial_input=True` không được ghi vào `artifacts/reports/eda_v1/`; chỉ định thư mục thử nghiệm riêng. |
| `json_export_required` / `markdown_export_disabled_in_config` | `2` | Tắt `export_json` (bắt buộc cho mọi lượt ghi) hoặc tắt `export_markdown` khi chạy `--report-only`. |
| `incomplete_manifest` / `artifact_checksum_mismatch` | `1` | Bộ nguồn không phải `complete`, bị sửa đổi hoặc thiếu tệp; chạy lại lượt `full` mới vào thư mục sạch. |
| `insufficient_reuse_evidence` | `1` | Nguồn thiếu bảng bằng chứng cần cho Lớp 4 (ví dụ `audio_stats` hoàn tất khi `export_csv_tables=false` nên không có `audio_summary.csv`) hoặc lý do `skipped` không thể xác minh lại; cần chạy lại `full` với `export_csv_tables=true`. |
| `input_checksum_mismatch` / `config_mismatch` / `resource_fingerprint_mismatch` | `1` | Dữ liệu Phase 02, cấu hình snapshot hoặc tài nguyên (tokenizer/stopwords/templates/audio/runtime hoặc backend nay đã khả dụng cho module từng `skipped`) đã thay đổi; phải chạy lại `full` thay vì `--report-only`. |
| `output_already_accepted` | `1` | Đích đã chứa bộ kết quả hợp lệ; chọn thư mục mới hoặc thêm `--force-overwrite` (không bỏ qua kiểm định 4 lớp). |
| `rollback_failed` | `1` | Ghi lỗi và OS chặn cả bước khôi phục bản cũ; giữ nguyên thư mục `.backup.*` để khôi phục thủ công. |

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
