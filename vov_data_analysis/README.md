# VOV Exploratory Data Analysis (`vov_data_analysis`)

**Trạng thái:** Đang ở **Step 07 (`asr_analysis`, tích hợp cùng `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats` và `dedup_audit`)** trên **dữ liệu tổng hợp (synthetic), offline** — Giai đoạn 03 của [VOV-TopicLens](../README.md). **Chưa chạy trên kho dữ liệu thật `2.611` bản ghi** và chưa tự nghiệm thu Step 07 (đang chờ review kỹ thuật; Step 06 Revision 01 đã được nghiệm thu kỹ thuật).
- Các bước **Step 08–10** (`topic_discovery`, `visualization.py`, full report + tái sử dụng 4 lớp, 4 notebook và chạy EDA cục bộ trên dữ liệu thật) **chưa triển khai**.
- **Trạng thái Decision Gates:**
  - **Decision Gate 1:** Đã đóng do thay đổi phạm vi (`N/A — chủ dự án loại nhãn chuyên mục cũ khỏi phạm vi, chưa khảo sát nguồn`). Không đọc/probe `manifest.jsonl`, không dùng `existing_category`.
  - **Decision Gates 2, 3, 4:** Đang ở trạng thái **`pending`** (chưa chạy trên dữ liệu thật, không tự phê duyệt).
  - **Rà soát ASR (Step 07):** Là hoạt động kiểm tra của con người trên dữ liệu cục bộ khi được phép chạy thật, **không** tạo Decision Gate mới; `review_status` giữ ở `pending_human_review`.

---

## 1. Quy tắc 7 / 2 / 8 & Thành phần đã có

- **7 module phân tích thuộc phạm vi (`ACTIVE_ANALYSIS_MODULES`):** `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit`, `asr_analysis`, `topic_discovery`.
- **6 module nghiệp vụ đã nối ở Step 07:** `corpus_stats` (Step 04), `transcript_stats` (Step 05), `token_analysis` (Step 05, Decision Gate 3), `audio_stats` (Step 06), `dedup_audit` (Step 03, Decision Gate 2) và `asr_analysis` (Step 07) được đăng ký trong `_build_module_registry()` của `pipeline.py` (còn 1 module Step 08 là `topic_discovery` chưa nối ghi `not_run` / `"module_not_registered"`).
- **8 bản ghi trạng thái chuẩn hóa (`CANONICAL_ANALYSIS_MODULES`):** Mọi báo cáo `EdaSummaryReport` và `RunMetadata` luôn ghi đủ 8 `ModuleExecutionRecord` theo thứ tự chuẩn:
  - `category_audit` (`EXCLUDED_SCOPE_MODULES`): luôn ghi `status="skipped"`, `duration_sec=None`, `reason="excluded_by_project_scope"`, `resource_fingerprints={}` và `EdaSummaryReport.category_audit=None`.
  - Các module hoạt động chưa chọn hoặc chưa triển khai: ghi `status="not_run"`, `duration_sec=None`, kèm mã `reason` sạch (`"module_not_registered"`, `"not_selected_for_partial_run"`, `"disabled_in_config"`), và trường kết quả tương ứng là `None`.
  - Các module hoạt động hoàn tất: ghi `status="completed"` (hoặc `"skipped"` cho trường hợp hợp lệ như `token_analysis`), `duration_sec >= 0.0` đo bằng `time.monotonic()`, và đối tượng kết quả Pydantic đúng kiểu.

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
| `vov_data_analysis/asr_analysis.py` | **Mới — Step 07** | Phân tích 4 chỉ số cặp kế thừa từ Phase 02 (`pair_char_similarity`, `pair_cer_proxy`, `pair_wer_proxy`, `pair_length_ratio = len(original)/len(edited)`), 5 tầng CER proxy cố định, cờ cực đoan `length_below_min`/`length_above_max`/`length_extreme` + phần giao từng tầng, hiệu có dấu `original - edited` (`median` của các hiệu), khai phá template đầu/cuối bằng trie ẩn nội dung + tra cứu nội bộ `lookup_template_candidates_local`, lấy mẫu phân tầng làm mù (`random_seed`, trung hòa công thức CSV) và xuất 2 CSV công khai + 1 phiếu `manual_review/`. |
| `vov_data_analysis/pipeline.py` | **Step 02–07** | Tách 7/6/8, đăng ký `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats`, `dedup_audit` và `asr_analysis` kèm `PublicTableSchema` chuẩn, truyền `effective_root` cho `audio_stats`, phân giải đường dẫn tương đối `local_path` theo `repo_root`, cô lập config/DataFrame và bọc mã lỗi `AsrAnalysisError`. |
| `vov_data_analysis/report.py` | **Cập nhật Step 07** | Bổ sung hợp đồng `_CANONICAL_PUBLIC_TABLE_SPECS` cho `asr_divergence_summary.csv` (18 dòng) và `asr_template_patterns.csv`, kiểm định JSON-only kể cả khi tắt CSV, đối soát chéo bảng RAM, kiểm định đại số `mean(diff) = mean(orig) - mean(edit)`, ngưỡng `Fraction`/`Decimal` template và kiểm định phiếu mù `manual_review/asr_divergence_samples.csv` trước khi ghi manifest. |
| `scripts/run_eda.py` | **Step 02–07** | CLI mỏng (`allow_abbrev=False`): `--validate-config`, `--verify-inputs`, `--dry-run`, `--modules` (đã nối 6/7 module gồm `asr_analysis`), `--force-overwrite`, bắt `ConfigMigrationError`, ánh xạ mã thoát `0`/`1`/`2`/`130`. |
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

## 9. Lệnh Kiểm chứng (Synthetic Offline) & Lệnh Chạy Cục bộ Tương lai

### Các lệnh đã kiểm chứng trên synthetic offline (Step 07)

```powershell
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
$base = ".pytest_cache/step07_" + [guid]::NewGuid().ToString("N")
New-Item -ItemType Directory -Path $base -Force | Out-Null

# 1. Kiểm thử Step 07 (S01–S16 + bộ đối chứng A, B, C):
.\.venv\Scripts\python.exe -m pytest tests/analysis/test_asr_analysis.py -v -rs --basetemp="$base/asr"

# 2. Hồi quy toàn bộ Phase 02 & Phase 03:
.\.venv\Scripts\python.exe -m pytest tests/analysis/ -q -rs --basetemp="$base/analysis"
.\.venv\Scripts\python.exe -m pytest tests/preprocessing/ tests/analysis/ -q -rs --basetemp="$base/all"
.\.venv\Scripts\python.exe -m pytest tests/preprocessing/ tests/analysis/ --import-mode=importlib -q -rs --basetemp="$base/importlib"

# 3. Kiểm tra lint, format & CLI nền:
.\.venv\Scripts\python.exe -m ruff check vov_data_analysis scripts tests/analysis
.\.venv\Scripts\python.exe -m ruff format --check vov_data_analysis/asr_analysis.py tests/analysis/test_asr_analysis.py vov_data_analysis/pipeline.py vov_data_analysis/report.py scripts/run_eda.py
.\.venv\Scripts\python.exe scripts/run_eda.py --help
.\.venv\Scripts\python.exe scripts/run_eda.py --config configs/analysis.example.yaml --validate-config
```

### Lệnh dự kiến chạy trên dữ liệu cục bộ (**chỉ chạy sau khi được yêu cầu** — hiện CHƯA chạy)

```powershell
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

- `artifacts/reports/` và `configs/analysis.local.yaml` bị `.gitignore` loại trừ; tuyệt đối không đưa dữ liệu VOV thật hoặc trích đoạn transcript lên Git.
- Chưa triển khai Step 08–10 (`topic_discovery`, `visualization`, `verify_eda_outputs`, full report/Markdown, `--report-only`, 4 notebooks) và chưa chạy trên dữ liệu VOV thật.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
