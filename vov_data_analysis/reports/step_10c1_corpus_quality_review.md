# Phase 03 — Step 10C.1: Đánh giá chất lượng Corpus

*Corpus Quality Assessment & Human Review (Revision 01)*

| Thuộc tính | Giá trị |
| --- | --- |
| **Dự án** | `VOV-TopicLens` — Phase 03: Exploratory Data Analysis |
| **Tài liệu** | Step 10C.1 — Corpus Quality Assessment & Human Review *(Revision 01)* |
| **Ngày thực hiện Human Review** | `22/12/2026` |
| **Ngày tạo / cập nhật báo cáo** | `22/12/2026` *(Revision 01 — `22/12/2026`)* |
| **Run ID (EDA chính thức)** | `run_20261219T232555Z_180e3037` |
| **Phiên bản Schema / Pipeline** | `eda_schema_version = 1.1.0` · `eda_pipeline_version = 0.1.0` |
| **Seed tái lập / Git commit** | `seed = 42` · `git_commit = dcf3f53` |
| **Trạng thái kỹ thuật artifact EDA** | `complete` |
| **Trạng thái rà soát artifact EDA** | `pending_human_review` *(giữ nguyên trong bộ artifact chính thức)* |
| **Trạng thái Step 10C.1** | `COMPLETED` (`13/13` đã đánh giá) |
| **Trạng thái Phase 03 tổng thể** | `IN PROGRESS` |
| **Taxonomy Frozen** | `FALSE` |
| **Mức độ bảo mật tài liệu** | Git-safe (`public_aggregate` + quyết định đã ẩn danh; không chứa dữ liệu nguồn nội bộ) |

> **Lưu ý về phân loại bằng chứng:** Xuyên suốt báo cáo này, mọi nhận định đều được gắn nhãn rõ ràng theo bốn cấp độ:
> - **`OBSERVED`**: Số liệu đo trực tiếp từ bộ artifact EDA chính thức (`artifacts/reports/eda_v1/`).
> - **`HUMAN-REVIEWED`**: Kết luận đánh giá thủ công do chủ dự án/người duyệt trực tiếp cung cấp.
> - **`DERIVED`**: Số liệu tính toán đại số từ các kết quả `OBSERVED` và/hoặc `HUMAN-REVIEWED` (chưa phải kết quả chạy lại pipeline).
> - **`PROPOSED`**: Quy tắc, chính sách hoặc bước điều chỉnh đề xuất cho các giai đoạn tiếp theo (chưa triển khai vào mã nguồn).

---

## 1. Executive Summary

Báo cáo này lưu trữ kết quả đánh giá chất lượng kho dữ liệu (`corpus_stats`) và kết quả Human Review **100% danh sách bất thường mục tiêu (`13/13` bản ghi)** trong phạm vi **Phase 03 — Step 10C.1** của dự án **VOV-TopicLens**, dựa trên bộ kết quả EDA chính thức `run_20261219T232555Z_180e3037`.

- **Độ phủ kỹ thuật rất cao (`OBSERVED`):** Toàn bộ `2.611/2.611` bản ghi (`100,00%`, thuộc `2.521` cụm trùng lặp `duplicate_cluster_id` từ snapshot Phase 02) đều có ít nhất một biến thể transcript khả dụng về mặt kỹ thuật (`neither_usable = 0`). Có `2.563/2.611` bản ghi (`98,16%`) có đủ cặp `original` và `edited` khả dụng trên cùng `record_id`, và `2.151/2.611` bản ghi (`82,38%`) có tệp audio đạt kiểm định toàn vẹn (`2.110` bản ghi, tức `80,81%`, hội tụ đầy đủ cả 3 phương thức `O + E + A`).
- **Kết quả Human Review 13/13 bản ghi bất thường (`HUMAN-REVIEWED`):** Trên tập hợp duy nhất `13` bản ghi bị gắn cờ `too_short_*` (`12`) hoặc `high_non_vn_ratio_*` (`2`, giao nhau `1`), người duyệt xác nhận:
  - **`11/13` (`84,62%` tập review; `0,42%` toàn corpus)** là `INSUFFICIENT_INFORMATION` (cả hai phiên bản quá ngắn, `10–44` ký tự, không đủ căn cứ xác định chủ đề độc lập).
  - **`1/13` (`7,69%` tập review; `0,04%` toàn corpus)** là `VALID` (dòng CSV `4`, `4.576 / 4.576` ký tự, nội dung đa ngôn ngữ Việt – Nga về chương trình nghệ thuật).
  - **`1/13` (`7,69%` tập review; `0,04%` toàn corpus)** là `USE_ORIGINAL` (dòng CSV `6`, `original = 29.205` ký tự nhưng `edited = 1` ký tự).
- **Quy đổi cấp cụm (`DERIVED`):** `13` bản ghi được rà soát thuộc đúng **`10` cụm duy nhất** (do `3` cặp dòng thuộc cùng cụm `exact` kích thước `2`: dòng `3–13`, `7–8`, `10–12`). Trong đó `11` bản ghi `INSUFFICIENT_INFORMATION` tương ứng **`8` cụm duy nhất**, `1` bản ghi `VALID` thuộc `1` cụm và `1` bản ghi `USE_ORIGINAL` thuộc `1` cụm.
- **Dự phóng tập ứng viên so với Topic Discovery chính thức (`DERIVED` vs `OBSERVED`):** Nếu loại trừ `11` bản ghi (`8` cụm) thiếu thông tin và áp dụng chính sách fallback theo chất lượng (**D05**), tập ứng viên dự kiến là **`2.600` bản ghi (`99,58%`) / `2.513` cụm (`99,68%`)**. Con số này lớn hơn đúng `1` cụm so với `2.512` cụm của `topic_discovery` chính thức hiện hành — do ở run hiện tại, cấu hình `text_preference = edited_first` đã chọn bản `edited` dài `1` ký tự của dòng `6` rồi loại cụm này dưới ngưỡng `min_char_length = 50`.
- **Phát hiện độ nhạy nghiêm trọng đối với `pair_cer_proxy` / `pair_wer_proxy` (`DERIVED` — D07):** Trên `2.563` cặp, trung vị `CER proxy = 0`, trung vị `WER proxy = 0`, nhưng trung bình bị kéo lệch cực mạnh (`mean CER ≈ 11,418918`, `max = 29.205`; `mean WER ≈ 2,663196`, `max = 6.735`). Khi bỏ riêng giá trị cực đại khỏi từng metric (phân tích độ nhạy cấp tổng hợp), `CER proxy mean` giảm ~`474×` xuống còn **`≈ 0,024078`** (riêng `max` chiếm **`99,79%`** tổng CER), và `WER proxy mean` giảm ~`75×` xuống còn **`≈ 0,035430`** (riêng `max` chiếm **`98,67%`** tổng WER). Nội dung này được chuyển giao bắt buộc sang **Step 10C.4** để xác minh cấp bản ghi.
- **Mức độ sẵn sàng:** Step 10C.1 hoàn thành đầy đủ về đánh giá, Human Review và tài liệu hóa; **đủ điều kiện chuyển sang Step 10C.2 (`READY = YES`)** sau khi người dùng nghiệm thu. Ba Decision Gates còn hiệu lực (`Gate 2`, `Gate 3`, `Gate 4`) tiếp tục giữ **`PENDING`**, `Gate 1` giữ **`N/A — excluded_by_project_scope`**, và `taxonomy_frozen` giữ **`FALSE`**.

---

## 2. Mục tiêu và phạm vi đánh giá

### 2.1. Mục tiêu của Step 10C.1

Step 10C.1 là bước đọc hiểu, kiểm chứng và tài liệu hóa đầu tiên trong chuỗi nghiệm thu con người (Step 10C) sau khi hoàn tất chạy EDA chính thức (Step 10B):

1. Đối chiếu toàn bộ số liệu tổng quan kho dữ liệu (`corpus_modality_matrix.csv`, `corpus_usability_matrix.csv`, `quality_flags.csv`, `eligibility.csv`, Hình 01 và Hình 02) với hợp đồng dữ liệu Phase 02 và `eda_summary.json`.
2. Ghi nhận đầy đủ, minh bạch và có kiểm soát bảo mật kết quả Human Review `13/13` bản ghi bất thường (`quality_anomaly_review.csv`).
3. Phân tích chéo cấp bản ghi (`record-level`) và cấp cụm (`cluster-level`), giải thích chênh lệch `2.512` vs `2.513` cụm và thực hiện phân tích độ nhạy tổng hợp cho chỉ số ASR proxy.
4. Chốt 8 insight và Decision Log `D01`–`D08` làm đầu vào có truy vết cho Step 10C.2–10C.5 cũng như Phase 04–08.

### 2.2. Phạm vi trong và ngoài nhiệm vụ

- **Trong phạm vi:** Chỉ đọc tài liệu thiết kế, mã nguồn liên quan (`corpus_stats.py`, `asr_analysis.py`, `topic_discovery.py`), `notebooks/01_corpus_overview.ipynb` và bộ artifact EDA chính thức tại `artifacts/reports/eda_v1/`; xác minh SHA-256 và tính toán đối chiếu chỉ đọc trong RAM; tạo duy nhất tài liệu này (`vov_data_analysis/reports/step_10c1_corpus_quality_review.md`).
- **Ngoài phạm vi (không thực hiện):**
  - Không chạy lại Phase 01, Phase 02 hay pipeline EDA Phase 03.
  - Không sửa mã nguồn Python, tests, configs, schemas, notebooks, `research/*`, `vov_data_analysis/docs/*`, file HTML hướng dẫn đọc hiểu hiện có trong `vov_data_analysis/reports/`, file Excel Human Review hoặc dữ liệu gốc.
  - Không thay đổi `review_status = pending_human_review` trong bộ artifact `artifacts/reports/eda_v1/`.
  - Không phê duyệt **Gate 2 / Gate 3 / Gate 4**, không đóng băng taxonomy (`taxonomy_frozen = false`), không huấn luyện mô hình và không tạo trước báo cáo Step 10C.2–10C.6.
- **Nhãn chuyên mục cũ (`existing_category`):** Theo quyết định phạm vi dự án, **Gate 1** được đóng ở trạng thái **`N/A — excluded_by_project_scope`** (chưa khảo sát nguồn, chưa đo coverage/noise rate hay độ chính xác của nhãn hệ thống cũ, không dùng `existing_category` dưới bất kỳ vai trò nào).

---

## 3. Data Provenance & Reproducibility

### 3.1. Siêu dữ liệu lượt chạy EDA chính thức (`OBSERVED`)

| Tham số tái lập | Giá trị xác minh |
| --- | --- |
| `run_id` | `run_20261219T232555Z_180e3037` |
| `started_at_utc` | `2026-12-19T23:25:55.734017Z` |
| `completed_at_utc` | `2026-12-19T23:45:36.227293Z` |
| `eda_pipeline_version` | `0.1.0` |
| `eda_schema_version` | `1.1.0` |
| `git_commit` | `dcf3f53` |
| `seed` (`random_seed`) | `42` |
| `technical_status` | `complete` (`7/7` module hoạt động `completed`; `category_audit` = `skipped` do `excluded_by_project_scope`) |
| `review_status` | `pending_human_review` |
| `config_snapshot_sha256` | `e864fc50eab9131aa04ee2161840884e899bb7873c0c9b923c51a8b4a62d9560` |
| `warnings` | `["ffprobe_not_available_on_path"]` |
| Tham số chính liên quan Step 10C.1 | `text_preference = "edited_first"`, `min_char_length = 50`, `max_manual_review_excerpt_chars = 400`, `extreme_length_ratio_min = 0.5`, `extreme_length_ratio_max = 2.0`, `cer_severity_bins = [0.0, 0.02, 0.1, 0.25, 0.5]` |

### 3.2. Dấu vân tay đầu vào Phase 02 (`OBSERVED`)

| Trường `input_fingerprints` | Giá trị |
| --- | --- |
| `phase02_schema_version` | `1.0.0` |
| `phase02_total_records` | `2611` |
| `phase02_from_interim` | `true` |
| `is_trial_input` | `false` |
| `processed_summary_sha256` | `410590c0d54ed840357abda281e9959093d506e5c7ec84c5bd17512e052b108b` |
| `processed_records_sha256` | `17261c7e9a44295d209d997b5131bb5f7991b8966ec8f96a359740b46d88dce3` |
| `interim_meta_sha256` | `1f9887715aa51555895288d8a661c623811ee29d2e7893205711c5146453f111` |

### 3.3. Kiểm tra toàn vẹn SHA-256 các artifact sử dụng (`OBSERVED`)

Toàn bộ tệp được sử dụng trong Step 10C.1 đều được tính lại kích thước byte và SHA-256 trong RAM và đối chiếu với `artifacts/reports/eda_v1/eda_manifest.json` (`sha256 = f7821279220ee745b38e5f55da14491622457db891cf57c4e006fdf441bfb0ab`, khớp 100% giá trị dự kiến).

| Tệp artifact (tương đối trong `artifacts/reports/eda_v1/`) | Độ nhạy | Kích thước (bytes) | SHA-256 | Khớp manifest |
| --- | --- | ---: | --- | :---: |
| `eda_manifest.json` | `control` | — | `f7821279220ee745b38e5f55da14491622457db891cf57c4e006fdf441bfb0ab` | `MATCH` (dự kiến) |
| `eda_report.md` | `public_aggregate` | `21.725` | `e15cb611f4507b919dcd97d61ed6666ee6723ba6a5b67aa2e79353a5e3254132` | `MATCH` |
| `eda_summary.json` | `public_aggregate` | `31.880` | `a6395eac017e1ba214c5589c9d4308a563173e20b412586ddcc62a727f574f65` | `MATCH` |
| `run_metadata.json` | `public_aggregate` | `8.471` | `abc0a55fcbd3bd46933bbcaf21caec4eed54ca73b4f5c6ff8e2676e01b73f583` | `MATCH` |
| `tables/corpus_modality_matrix.csv` | `public_aggregate` | `438` | `42e255eeca7bc3863e9e74c1a48d7e400ff75a362247e0b5286e8c39bd524c92` | `MATCH` |
| `tables/corpus_usability_matrix.csv` | `public_aggregate` | `397` | `827837c812db48e71912b50b73f00321306be7250fc20ebe0d1723ad6ee62359` | `MATCH` |
| `tables/quality_flags.csv` | `public_aggregate` | `49.137` | `8380ecc7c02b1f8ba2ac904aae2a5949b013afaf762fd057c01e2074752c0116` | `MATCH` |
| `tables/eligibility.csv` | `public_aggregate` | `480` | `1d9123681952570d73ad733bb815b930961c01b6b52f6a50288efd0a34e268eb` | `MATCH` |
| `tables/dedup_multi_clusters.csv` | `public_aggregate` | `5.693` | `c3aa1db6a0e185dd6b6a3b9cbdb552fbc2377ac9d77b25ea06583fd6d79b2429` | `MATCH` |
| `tables/asr_divergence_summary.csv` | `public_aggregate` | `2.318` | `ffd875c5e2f3e842eeffadd57456d13b8e61d54cdb18ba59f9265a10f2b93111` | `MATCH` |
| `manual_review/quality_anomaly_review.csv` | `local_only_sensitive` | `3.569` | `8c866b0a6beff28c07f88f7dda6a70a9fa118c2c53fc3eefa8d0869ea9987982` | `MATCH` (dự kiến) |
| `figures/01_modality_coverage.png` | `public_aggregate` | `251.730` | `cce0a6234ac43eb7dbb8d9a972f44576fe9006ce925a9c3504cc6ffbb5f42e70` | `MATCH` |
| `figures/02_quality_flags_and_cooccurrence.png` | `public_aggregate` | `698.844` | `203878e0e9c8e635fe1d11482989b715bd3a41ae1f818453e82fb3333f9ec4b1` | `MATCH` |

---

## 4. Phương pháp đánh giá và định nghĩa chỉ số

### 4.1. Phân biệt ba lớp trạng thái & định nghĩa `usable` kỹ thuật

Theo `vov_data_analysis/corpus_stats.py` (`_is_variant_usable`), đánh giá chất lượng kỹ thuật tách biệt rõ 3 lớp:

1. **Trạng thái thu thập (`collector_status_counts`):** 4 mức `ok`, `unavailable`, `error`, `missing` cho `original`, `edited`, `audio` (kế thừa từ Phase 01–02).
2. **Sự hiện diện tệp (`modality_presence_counts`):** 8 mã nhị phân `000`–`111` theo thứ tự bit `(has_original_docx, has_edited_docx, has_audio)`.
3. **Khả dụng transcript kỹ thuật (`text_usability_by_audio_counts`):** Đối với lượt chạy **chính thức không phải trial** (`is_trial_run = false`) hiện tại, một biến thể `v ∈ {original, edited}` được coi là `usable` khi và chỉ khi:

$$\text{usable}(r, v) \iff \text{has\_file}(r, v) \land \text{file\_exists}(r, v) \land \text{integrity\_passed}(r, v) \land (\text{extraction\_succeeded}(r, v) = \text{True}) \land (\text{len}(\text{text}(r, v).\text{strip}()) > 0)$$

  *(Lưu ý theo `_is_variant_usable`: riêng ở lượt chạy thử nghiệm `is_trial_run = true` kèm `skip_sha256 = true`, điều kiện `integrity_passed` mới được miễn trừ).*

> **Quy tắc quan trọng:** Các cờ chất lượng `too_short_*` và `high_non_vn_ratio_*` **không** tự động loại bản ghi khỏi tập `usable` kỹ thuật. Việc ghép cặp `both_usable` luôn xét trên **cùng một `record_id`** (không bao giờ ghép `original` của bản ghi này với `edited` của bản ghi khác).

### 4.2. Công thức độ phủ, đồng xuất hiện và hợp bất thường

- **Tỷ lệ bao phủ phương thức** (mẫu số toàn kho $N = 2.611$, trả `None` nếu $N = 0$):

$$\text{Coverage}_m = \frac{N_m}{N}$$

- **Ma trận đồng xuất hiện `QualityFlag` (`int64`, 28 cờ):** Với tổng số bản ghi $N = 2.611$, tổng số cụm $G = 2.521$, ma trận chỉ báo cấp bản ghi $F_r \in \{0, 1\}^{N \times 28}$ và ma trận chỉ báo gộp phép OR cấp cụm $F_c \in \{0, 1\}^{G \times 28}$:

$$C_{\text{record}} = F_r^T F_r, \qquad C_{\text{cluster}} = F_c^T F_c$$

  Đường chéo chính $C_{ii}$ là số bản ghi/cụm mang cờ $i$; các ô ngoài đường chéo $C_{ij}$ ($i \ne j$) là số bản ghi/cụm đồng thời mang cả hai cờ $i$ và $j$. Do các cờ **không loại trừ nhau**, tuyệt đối không cộng tỷ lệ từng cờ thành $100\%$.

- **Hợp duy nhất tập bất thường cần rà soát thủ công** (theo nguyên lý bù – trừ):

$$|S \cup H| = |S| + |H| - |S \cap H|$$

  trong đó $S$ là tập bản ghi có `too_short_original` hoặc `too_short_edited`, và $H$ là tập bản ghi có `high_non_vn_ratio_original` hoặc `high_non_vn_ratio_edited`.

### 4.3. Hệ thống mẫu số và công thức phân tích độ nhạy ASR proxy

- **Bốn mẫu số chuẩn hóa:**
  - $N = 2.611$: Tổng số bản ghi cấp record.
  - $G = 2.521$: Tổng số cụm trùng lặp (`duplicate_cluster_id`) cấp cluster theo snapshot Phase 02.
  - $R = 13$: Tổng số bản ghi thuộc tập cảnh báo bất thường đã rà soát (`quality_anomaly_review.csv`).
  - $R_c = 10$: Số cụm duy nhất tương ứng với $R = 13$ bản ghi đã rà soát.
- **Chỉ số ASR proxy (từ `vov_data_preprocessing/quality.py`):** Với `edited` đóng vai trò tham chiếu (`ref`) và `original` đóng vai trò giả thuyết (`hyp`) trên $n = 2.563$ cặp:

$$\text{CER}_{\text{proxy}} = \frac{d_{\text{char}}(E, O)}{|E|}, \qquad \text{WER}_{\text{proxy}} = \frac{d_{\text{word}}(E, O)}{|E_{\text{words}}|}, \qquad \text{LengthRatio} = \frac{|O|}{|E|}$$

  Lưu ý: $\text{CER}_{\text{proxy}}$ và $\text{WER}_{\text{proxy}}$ có thể lớn hơn $1{,}0$ khi $|O| > |E|$.

- **Phân tích độ nhạy khi loại riêng giá trị cực đại của từng metric** (tính từ thống kê tổng hợp `eda_summary.json`):

$$\bar{x}_{-\max} = \frac{\bar{x} \cdot n - x_{\max}}{n - 1}, \qquad \text{Share}_{\max} = \frac{x_{\max}}{\bar{x} \cdot n}$$

- **Quy ước đánh chỉ số dòng CSV:** Đọc tệp `manual_review/quality_anomaly_review.csv` bằng trình đọc CSV chuẩn `csv.DictReader` (tôn trọng quoting/newline RFC 4180, không tách dòng bằng `split`), trong đó **header là dòng `1`** và **13 bản ghi dữ liệu nằm từ dòng `2` đến dòng `14`**.

---

## 5. Corpus Overview

### 5.1. Tổng quan quy mô & độ phủ kho dữ liệu (`OBSERVED` / `DERIVED`)

| Chỉ số | Giá trị | Tỷ lệ trên $N = 2.611$ | Nguồn / Loại |
| --- | ---: | ---: | --- |
| Tổng bản ghi (`total_records`) | `2.611` | `100,00%` | `OBSERVED` |
| Tổng cụm trùng lặp (`total_clusters`) | `2.521` | — *(trung bình `1,0357` rec/cluster)* | `OBSERVED` |
| `both_usable` (cả `original` & `edited` khả dụng cùng `record_id`) | `2.563` | `98,16%` | `OBSERVED` |
| `original_only` (chỉ `original` khả dụng) | `42` | `1,61%` | `OBSERVED` |
| `edited_only` (chỉ `edited` khả dụng) | `6` | `0,23%` | `OBSERVED` |
| `neither_usable` (không có văn bản khả dụng) | `0` | `0,00%` | `OBSERVED` |
| `has_usable_original` | `2.605` | `99,77%` | `OBSERVED` |
| `has_usable_edited` | `2.569` | `98,39%` | `OBSERVED` |
| `has_any_usable_text` | `2.611` | `100,00%` | `OBSERVED` |
| `has_audio` (có tệp audio hợp lệ SHA-256) | `2.151` | `82,38%` | `OBSERVED` |
| Không có audio theo độ phủ (`has_audio = False`) | `460` | `17,62%` | `DERIVED` (`2.611 - 2.151`) |
| Có đầy đủ cả `Original + Edited + Audio` (`111`) | `2.110` | `80,81%` | `OBSERVED` |

### 5.2. Trạng thái thu thập theo phương thức (`collector_status_counts`, `OBSERVED`)

| Phương thức | `ok` | `unavailable` | `error` | `missing` | Tổng |
| --- | ---: | ---: | ---: | ---: | ---: |
| `original` (DOCX ASR gốc) | `2.605` (`99,77%`) | `0` (`0,00%`) | `6` (`0,23%`) | `0` (`0,00%`) | `2.611` |
| `edited` (DOCX biên tập) | `2.569` (`98,39%`) | `13` (`0,50%`) | `26` (`1,00%`) | `3` (`0,11%`) | `2.611` |
| `audio` (tệp âm thanh) | `2.151` (`82,38%`) | `0` (`0,00%`) | `21` (`0,80%`) | `439` (`16,81%`) | `2.611` |

> **Phân biệt bắt buộc giữa hai đại lượng thiếu audio (KHÔNG đồng nhất):**
> - **Thiếu audio theo ma trận độ phủ (`has_audio = False`):** **`460` bản ghi (`17,62%`)** — tức tổng số bản ghi không có tệp audio khả dụng trên đĩa (`453` ở tổ hợp `110` + `7` ở tổ hợp `100`).
> - **Cờ `QualityFlag.missing_audio`:** **`439` bản ghi (`16,81%`, thuộc `428` cụm)** — chỉ tính các bản ghi không có audio ở trạng thái `missing` từ collector.
> - Phần chênh lệch **`21` bản ghi (`0,80%`, thuộc `19` cụm)** chính là cờ `QualityFlag.error_audio` (`collector_status = error`): `439 + 21 = 460`.

### 5.3. Bảng điều kiện khả dụng theo 5 nhánh nghiên cứu (`tables/eligibility.csv`, `OBSERVED`)

| Nhánh `task` | Đơn vị chính | `record_count` | Tỷ lệ trên $N = 2.611$ | `cluster_count` | Tỷ lệ trên $G = 2.521$ | Ghi chú |
| --- | :---: | ---: | ---: | ---: | ---: | --- |
| `eda_usable` | `record` | `2.611` | `100,00%` | `2.521` | `100,00%` | Bao gồm cả bản ghi `too_short_*` |
| `topic_discovery_clusters` | `cluster` | `2.599` | `99,54%` | `2.512` | `99,64%` | Áp dụng `edited_first` + `min_char_length = 50` (trước lọc template) |
| `paired_asr_robustness` | `record` | `2.563` | `98,16%` | `2.473` | `98,10%` | Không bắt buộc có audio; gồm cả cặp có `edited` chỉ `1` ký tự |
| `audio_multimodal_candidates` | `record` | `2.151` | `82,38%` | `2.077` | `82,39%` | Chưa xét lỗi đọc metadata (`88` lỗi probe ở `audio_stats`) |
| `gold_silver_pool_clusters` | `cluster` | `2.611` | `100,00%` | `2.521` | `100,00%` | Trần ứng viên kỹ thuật trước Human Review và trước Gate 2 |

*Ghi chú (`DERIVED`):* Mọi con số cấp cụm trong bảng trên còn phụ thuộc snapshot `duplicate_cluster_id` của Phase 02 cho tới khi **Gate 2** được phê duyệt.

**Phân tích bổ sung cấp cụm đối với phương thức Audio (`DERIVED`):**

Đối chiếu `tables/quality_flags.csv`, `tables/eligibility.csv`, `eda_summary.json` và logic gộp cờ phép OR theo cụm trong `vov_data_analysis/corpus_stats.py`:

| Tập hợp cấp cụm (theo snapshot Phase 02, $G = 2.521$) | Số cụm | Tỷ lệ trên $G = 2.521$ | Nguồn |
| --- | ---: | ---: | --- |
| Cụm có ít nhất một `audio_multimodal_candidates` | `2.077` | `82,39%` | `OBSERVED` |
| Tập $B$: cụm hoàn toàn không có audio candidate nào (`2.521 - 2.077`) | **`444`** | `17,61%` | `DERIVED` |
| Cụm có ít nhất một thành viên mang cờ `missing_audio` | `428` | `16,98%` | `OBSERVED` |
| Cụm có ít nhất một thành viên mang cờ `error_audio` | `19` | `0,75%` | `OBSERVED` |
| Phần giao cấp cụm `missing_audio ∩ error_audio` | `0` | `0,00%` | `OBSERVED` |
| Tập $A$: cụm có ít nhất một thành viên thiếu hoặc lỗi audio (`428 + 19 - 0`) | **`447`** | `17,73%` | `DERIVED` |
| **Cụm trạng thái audio hỗn hợp ($A \setminus B = 447 - 444$)** | **`3`** | `0,12%` | `DERIVED` |

- **Điều kiện chứng minh $B \subseteq A$ trên snapshot hiện tại:** Vì `eda_usable = 2.611/2.611` (`100%`), `unavailable_audio = 0`, `file_not_found_audio = 0`, `size_mismatch_audio = 0` và `sha256_mismatch_audio = 0`, nên một bản ghi không đạt `audio_multimodal_candidates` khi và chỉ khi mang cờ `missing_audio` hoặc `error_audio` (`439 + 21 = 460 = 2.611 - 2.151`). Do mọi cụm đều khác rỗng, bất kỳ cụm nào thuộc $B$ (0 audio candidate) đều phải chứa ít nhất một thành viên thiếu hoặc lỗi audio, do đó $B \subseteq A$.
- **Diễn giải (`DERIVED`):** Chênh lệch `447 - 444 = 3` cụm là **`3` cụm nhiều thành viên có trạng thái audio hỗn hợp (*mixed-audio clusters*)** — chứa đồng thời thành viên thiếu/lỗi audio và thành viên có audio đủ điều kiện. **Không** được nhầm lẫn giữa *cụm có ít nhất một thành viên thiếu/lỗi audio* (`447`) với *cụm hoàn toàn không có audio hợp lệ* (`444`).

---

## 6. Phân tích Figure 01 — Modality Coverage

Tham chiếu biểu đồ cục bộ (không sao chép ảnh vào Git): [01_modality_coverage.png](../../artifacts/reports/eda_v1/figures/01_modality_coverage.png) *(300 DPI, `DejaVu Sans`, SHA-256 `cce0a6234ac43eb7dbb8d9a972f44576fe9006ce925a9c3504cc6ffbb5f42e70`)*.

Biểu đồ gồm hai panel song song trên toàn bộ `N = 2.611` bản ghi: (trái) phân bố 8 tổ hợp nhị phân hiện diện tệp `O/E/A` (`000`–`111`); (phải) cột chồng 4 nhóm khả dụng văn bản (`both_usable`, `original_only`, `edited_only`, `neither_usable`) tách theo `has_audio = True / False`.

### 6.1. Ma trận hiện diện tệp 8 tổ hợp (`tables/corpus_modality_matrix.csv`, `OBSERVED`)

| Mã `O/E/A` | `original` | `edited` | `audio` | Số bản ghi | Tỷ lệ trên `2.611` | Diễn giải |
| :---: | :---: | :---: | :---: | ---: | ---: | --- |
| `000` | `False` | `False` | `False` | `0` | `0,00%` | Không có bản ghi trắng hoàn toàn |
| `001` | `False` | `False` | `True` | `0` | `0,00%` | Không có bản ghi chỉ có audio |
| `010` | `False` | `True` | `False` | `0` | `0,00%` | Không có |
| `011` | `False` | `True` | `True` | `6` | `0,23%` | Thiếu `original` (6 ca `error_original`) |
| `100` | `True` | `False` | `False` | `7` | `0,27%` | Chỉ có `original`, thiếu cả `edited` lẫn `audio` |
| `101` | `True` | `False` | `True` | `35` | `1,34%` | Có `original + audio`, thiếu `edited` |
| `110` | `True` | `True` | `False` | `453` | `17,35%` | Có đủ cặp transcript nhưng không có `audio` |
| `111` | `True` | `True` | `True` | `2.110` | `80,81%` | Đầy đủ cả 3 phương thức (`O + E + A`) |
| **Tổng** | `2.605` | `2.569` | `2.151` | **`2.611`** | **`100,00%`** | Khớp `100%` `SummaryReport` Phase 02 |

### 6.2. Ma trận khả dụng văn bản × hiện diện audio (`tables/corpus_usability_matrix.csv`, `OBSERVED`)

| Nhóm khả dụng văn bản | `has_audio = True` | `has_audio = False` | Tổng nhóm | Tỷ lệ trên `2.611` |
| --- | ---: | ---: | ---: | ---: |
| `both_usable` | `2.110` | `453` | **`2.563`** | **`98,16%`** |
| `original_only` | `35` | `7` | **`42`** | **`1,61%`** |
| `edited_only` | `6` | `0` | **`6`** | **`0,23%`** |
| `neither_usable` | `0` | `0` | **`0`** | **`0,00%`** |
| **Tổng** | **`2.151` (`82,38%`)** | **`460` (`17,62%`)** | **`2.611`** | **`100,00%`** |

### 6.3. Diễn giải trực quan và ý nghĩa nghiên cứu

- **Khớp tuyệt đối giữa hiện diện tệp và khả dụng kỹ thuật (`OBSERVED`):** Trong mọi tổ hợp `011` (`6`), `100` (`7`), `101` (`35`), `110` (`453`), `111` (`2.110`), số lượng bản ghi trùng khớp 1-1 với các nhóm khả dụng tương ứng. Điều này chứng minh không có tệp DOCX hiện diện nào bị lỗi giải nén hoặc trống văn bản trắng ở mức kỹ thuật (`empty_original = 0`, `empty_edited = 0`, `corrupt_*_docx = 0`).
- **Tính bền vững cho hướng Text-first:** Phần lớn kho (`98,16%`) cung cấp đủ cặp `original`/`edited`, và `100,00%` có ít nhất một văn bản khả dụng kỹ thuật. Ngược lại, cột `110` (`453` bản ghi = `17,35%`) cộng `100` (`7` bản ghi = `0,27%`) tạo thành **`460` bản ghi (`17,62%`) không có audio**. Nếu bắt buộc Audio làm đầu vào, dự án sẽ loại khỏi tập ứng viên kỹ thuật **`460` bản ghi có ít nhất một transcript khả dụng kỹ thuật (`17,62%` corpus)** — cơ sở cho **D01** và **D08**.
- **Giới hạn chất lượng ngữ nghĩa của nhóm `460` bản ghi (`OBSERVED` / `DERIVED`):** Chất lượng ngữ nghĩa của toàn bộ nhóm này **chưa được xác minh**. Đối chiếu `tables/quality_flags.csv`: `missing_audio ∩ too_short_original = 1`, `missing_audio ∩ too_short_edited = 1`, `too_short_original ∩ too_short_edited = 11`, `too_short_original = 11`, `error_audio ∩ too_short_original = 0`, `missing_audio ∩ error_audio = 0` và `unavailable_audio = 0`. Kết hợp với kết quả Human Review (`11/11` bản ghi cả hai phiên bản quá ngắn là `INSUFFICIENT_INFORMATION`), có đúng **`1` bản ghi** thuộc nhóm `460` không có audio đồng thời thuộc nhóm `11` bản ghi đã xác nhận thiếu thông tin → dự phóng **`459` bản ghi ứng viên không có audio** (chi tiết ở Mục 12.1 và Insight 8 / D08; chưa áp dụng vào pipeline).

---

## 7. Phân tích Figure 02 — Quality Flags & Co-occurrence

Tham chiếu biểu đồ cục bộ (không sao chép ảnh vào Git): [02_quality_flags_and_cooccurrence.png](../../artifacts/reports/eda_v1/figures/02_quality_flags_and_cooccurrence.png) *(300 DPI, `DejaVu Sans`, SHA-256 `203878e0e9c8e635fe1d11482989b715bd3a41ae1f818453e82fb3333f9ec4b1`)*.

Biểu đồ gồm hai panel theo đúng thứ tự chuẩn enum `QualityFlag` (28 cờ): (trái) biểu đồ cột ngang tần suất cấp bản ghi (lưu ý ghi chú trên hình: các cờ không loại trừ nhau); (phải) heatmap đối xứng `28 × 28` biểu diễn đồng xuất hiện bằng số nguyên `int64`.

### 7.1. Toàn bộ 10/28 cờ `QualityFlag` có phát sinh (`tables/quality_flags.csv`, `OBSERVED`)

Có đúng **10/28 cờ** có giá trị dương; **18/28 cờ còn lại bằng `0`** trên toàn kho, gồm: `missing_original`, `unavailable_original`, `unavailable_audio`, toàn bộ 3 cờ `file_not_found_*`, 3 cờ `size_mismatch_*`, 3 cờ `sha256_mismatch_*`, 2 cờ `corrupt_*_docx`, 2 cờ `empty_*`, và 2 cờ `high_repetition_*`. Không ghi nhận `file_not_found_*`, `size_mismatch_*`, `sha256_mismatch_*` hoặc `corrupt_*_docx` trong các phép kiểm tra Phase 02 trên snapshot hiện tại. Cần phân biệt rõ kết quả kiểm tra toàn vẹn trên các tệp hiện diện này với các trạng thái thu thập `missing` / `unavailable` / `error` từ collector (phát sinh trên `audio`, `edited`, `original`).

| Cờ `QualityFlag` | `record_count` | Tỷ lệ trên $N = 2.611$ | `cluster_count` | Tỷ lệ trên $G = 2.521$ | Nhóm bản chất |
| --- | ---: | ---: | ---: | ---: | --- |
| `missing_audio` | `439` | `16,8135%` | `428` | `16,9774%` | Collector / thiếu tệp |
| `error_edited` | `26` | `0,9958%` | `26` | `1,0313%` | Collector / lỗi tải |
| `error_audio` | `21` | `0,8043%` | `19` | `0,7537%` | Collector / lỗi tải |
| `unavailable_edited` | `13` | `0,4979%` | `13` | `0,5157%` | Collector / không có trên nguồn |
| `too_short_edited` | `12` | `0,4596%` | `9` | `0,3570%` | Bất thường nội dung (mục tiêu review) |
| `too_short_original` | `11` | `0,4213%` | `8` | `0,3173%` | Bất thường nội dung (mục tiêu review) |
| `error_original` | `6` | `0,2298%` | `6` | `0,2380%` | Collector / lỗi tải |
| `missing_edited` | `3` | `0,1149%` | `3` | `0,1190%` | Collector / thiếu tệp |
| `high_non_vn_ratio_edited` | `2` | `0,0766%` | `2` | `0,0793%` | Bất thường nội dung (mục tiêu review) |
| `high_non_vn_ratio_original` | `1` | `0,0383%` | `1` | `0,0397%` | Bất thường nội dung (mục tiêu review) |

### 7.2. Toàn bộ 8 cặp cờ đồng xuất hiện dương ngoài đường chéo (`OBSERVED`)

| Cặp cờ (`flag_i` + `flag_j`) | `record_count` | `cluster_count` | Ý nghĩa cấu trúc |
| --- | ---: | ---: | --- |
| `too_short_original` + `too_short_edited` | `11` | `8` | Cả hai phiên bản cùng ngắn (tương ứng đúng `11` ca `INSUFFICIENT_INFORMATION`) |
| `error_audio` + `missing_edited` | `3` | `3` | Trùng khớp 100% với `3` bản ghi `missing_edited` |
| `missing_audio` + `unavailable_edited` | `2` | `2` | Nhóm thiếu song song `audio` và `edited` |
| `error_edited` + `missing_audio` | `2` | `2` | Lỗi tải `edited` đi kèm thiếu `audio` |
| `missing_audio` + `too_short_original` | `1` | `1` | `1` bản ghi vừa quá ngắn `original` vừa thiếu `audio` |
| `missing_audio` + `too_short_edited` | `1` | `1` | `1` bản ghi vừa quá ngắn `edited` vừa thiếu `audio` |
| `high_non_vn_ratio_edited` + `too_short_edited` | `1` | `1` | **Điểm giao $\lvert S \cap H \rvert = 1$** (dòng CSV `6`: `edited` dài `1` ký tự) |
| `high_non_vn_ratio_original` + `high_non_vn_ratio_edited` | `1` | `1` | Nội dung đa ngôn ngữ ở cả 2 phiên bản (dòng CSV `4`: `4.576` ký tự) |

### 7.3. Kiểm chứng nguyên lý bù – trừ của tập cảnh báo bất thường (`OBSERVED` / `DERIVED`)

- Số bản ghi duy nhất có `too_short_*`: $|S| = 12$ (`0,46%` của `2.611`).
- Số bản ghi duy nhất có `high_non_vn_ratio_*`: $|H| = 2$ (`0,08%` của `2.611`).
- Phần giao giữa hai tập: $|S \cap H| = 1$ (`0,04%` của `2.611`, chính là dòng CSV `6`).
- **Hợp duy nhất cần rà soát:** $|S \cup H| = 12 + 2 - 1 = \mathbf{13}$ bản ghi (`0,50%` của `2.611`). Khớp hoàn toàn với `unique_anomaly_union_count = 13` trong `eda_summary.json` và số dòng dữ liệu trong `manual_review/quality_anomaly_review.csv`.

---

## 8. Human Review Protocol

- **Quy tắc chọn mẫu (100% Census):** Không áp trần lấy mẫu (`manual_review_per_stratum` không giới hạn bảng này). Toàn bộ **`13/13`** bản ghi thuộc hợp duy nhất `too_short_original ∪ too_short_edited ∪ high_non_vn_ratio_original ∪ high_non_vn_ratio_edited` đều được đưa vào `manual_review/quality_anomaly_review.csv`, sắp xếp ổn định theo `record_id`, trích đoạn giới hạn `400` ký tự và trung hòa tiền tố công thức bảng tính.
- **Định dạng đọc chuẩn:** Đọc tệp bằng `csv.DictReader` đúng chuẩn (tên cột ở **dòng `1`**, dữ liệu ở **dòng `2`–`14`**). Không dùng thao tác cắt chuỗi thủ công.
- **Ngày đánh giá:** `22/12/2026`.
- **Nguyên tắc phán quyết:** Các quyết định hoàn toàn do con người đọc nội dung cục bộ thực hiện (**`HUMAN-REVIEWED`**), **không** suy ra tự động từ độ dài ký tự.
- **Danh mục quyết định chuẩn hóa sau review:**
  - `INSUFFICIENT_INFORMATION`: Cả hai phiên bản đều không đủ thông tin ngữ nghĩa để xác định chủ đề độc lập.
  - `VALID`: Nội dung vẫn có giá trị ngữ nghĩa hợp lệ cho phân loại chủ đề dù kích hoạt cờ cảnh báo.
  - `USE_ORIGINAL`: Bản `edited` không đủ thông tin/bị rút gọn cực đoan, nhưng bản `original` vẫn sử dụng được.
  - `VALID_SHORT`: Nhãn phụ cho trường hợp nội dung ngắn nhưng vẫn đủ thông tin (sau review chuẩn hóa: `0` ca).
  - `NEEDS_REVIEW`: Cần người thứ hai/chuyên gia xem thêm (`0` ca).
- **Ghi nhận chuẩn hóa dòng CSV `4`:** Quyết định ban đầu ghi trong phiếu làm việc là `VALID_SHORT`; sau review kỹ thuật, do bản ghi dài `4.576` ký tự ở cả hai phiên bản (không hề ngắn) và nguyên nhân gắn cờ là `high_non_vn_ratio_*`, quyết định được chuẩn hóa thành **`VALID`**. Phiếu Excel gốc **không bị chỉnh sửa** và **chưa gán nhãn taxonomy chính thức**.
- **Bảo mật:** Không đưa `record_id`, `duplicate_cluster_id` thực, `local_key`, trích đoạn văn bản gốc hay tên riêng lấy từ dữ liệu nội bộ vào báo cáo Git này.

---

## 9. Human Review Results

### 9.1. Bảng tổng hợp kết quả theo hai mẫu số và cấp cụm (`HUMAN-REVIEWED` / `DERIVED`)

| Hạng mục / Quyết định | Số bản ghi | Tỷ lệ / tập review ($R = 13$) | Tỷ lệ / toàn corpus ($N = 2.611$) | Số cụm duy nhất | Tỷ lệ / cụm review ($R_c = 10$) | Tỷ lệ / toàn cụm ($G = 2.521$) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Đã hoàn tất đánh giá | `13` | `100,00%` | `0,50%` | `10` | `100,00%` | `0,40%` |
| `INSUFFICIENT_INFORMATION` | **`11`** | **`84,62%`** | `0,42%`* | **`8`** | **`80,00%`** | `0,32%`* |
| `VALID` | **`1`** | **`7,69%`** | `0,04%` | **`1`** | **`10,00%`** | `0,04%` |
| `USE_ORIGINAL` | **`1`** | **`7,69%`** | `0,04%` | **`1`** | **`10,00%`** | `0,04%` |
| `VALID_SHORT` *(sau chuẩn hóa)* | `0` | `0,00%` | `0,00%` | `0` | `0,00%` | `0,00%` |
| `NEEDS_REVIEW` | `0` | `0,00%` | `0,00%` | `0` | `0,00%` | `0,00%` |

> **\*Cảnh báo diễn giải thống kê bắt buộc:** Tỷ lệ **`11/2.611` (`0,42%`)** (hoặc `8/2.521` cụm = `0,32%`) **không phải** là tỷ lệ lỗi hoặc tỷ lệ thiếu thông tin thực tế của toàn bộ dataset. Đây chỉ là tỷ lệ thiếu thông tin **đã được xác nhận trong tập cảnh báo mục tiêu `13` bản ghi**. Phần còn lại (`2.598` bản ghi **ngoài tập cảnh báo mục tiêu** `too_short_* ∪ high_non_vn_ratio_*`, vẫn có thể mang các cờ chất lượng khác như `missing_audio`, `error_edited`...) chưa được kiểm tra ngữ nghĩa ở Step 10C.1.

### 9.2. Bảng chi tiết 13 trường hợp đã ẩn danh (`HUMAN-REVIEWED`)

*Các nhãn `C01`–`C10` là mã cụm ẩn danh chỉ dùng trong báo cáo này, không phải `duplicate_cluster_id` thực. Số dòng CSV tính từ file gốc chưa sắp xếp (header = dòng `1`).*

| Dòng CSV | Cụm ẩn danh | `char_count_original` | `char_count_edited` | Cờ kích hoạt | Quyết định chuẩn hóa | Nhóm đánh giá |
| ---: | :---: | ---: | ---: | --- | --- | --- |
| `2` | `C01` | `42` | `42` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (đơn lẻ) |
| `3` | `C02` | `17` | `17` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (cặp exact với dòng `13`) |
| `4` | `C03` | `4.576` | `4.576` | `high_non_vn_o`, `high_non_vn_e` | `VALID` *(từ `VALID_SHORT`)* | Nhóm B (đa ngôn ngữ Việt – Nga) |
| `5` | `C04` | `10` | `10` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (đơn lẻ) |
| `6` | `C05` | `29.205` | `1` | `too_short_e`, `high_non_vn_e` | `USE_ORIGINAL` | Nhóm C (giao $\lvert S \cap H \rvert$) |
| `7` | `C06` | `15` | `15` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (cặp exact với dòng `8`) |
| `8` | `C06` | `15` | `15` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (cặp exact với dòng `7`) |
| `9` | `C07` | `10` | `10` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (đơn lẻ) |
| `10` | `C08` | `28` | `28` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (cặp exact với dòng `12`) |
| `11` | `C09` | `37` | `37` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (đơn lẻ) |
| `12` | `C08` | `28` | `28` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (cặp exact với dòng `10`) |
| `13` | `C02` | `17` | `17` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (cặp exact với dòng `3`) |
| `14` | `C10` | `44` | `44` | `too_short_o`, `too_short_e` | `INSUFFICIENT_INFORMATION` | Nhóm A (đơn lẻ) |

*Ghi chú viết tắt cột cờ:* `too_short_o` = `too_short_original`; `too_short_e` = `too_short_edited`; `high_non_vn_o` = `high_non_vn_ratio_original`; `high_non_vn_e` = `high_non_vn_ratio_edited`.

---

## 10. Phân tích các trường hợp đặc biệt

### 10.1. Nhóm A — `INSUFFICIENT_INFORMATION` (11 bản ghi, 8 cụm duy nhất)

- **Đặc điểm định lượng (`OBSERVED`):** Độ dài cả `original` lẫn `edited` đều bằng nhau trong từng bản ghi và nằm trong khoảng **`10–44` ký tự** (dưới ngưỡng sàng lọc `50` ký tự); toàn bộ `11/11` đồng thời mang cả hai cờ `too_short_original` và `too_short_edited`.
- **Nhận định nội dung (`HUMAN-REVIEWED`):** Gồm lời cảm ơn, lời kết, câu rời rạc không đủ ngữ cảnh để xác định chủ đề độc lập.
- **Hướng xử lý (`PROPOSED`):** Không đưa vào tập phân loại chủ đề thông thường; **giữ nguyên trong dữ liệu gốc** để đảm bảo khả năng truy vết, tái lập và nghiên cứu phát hiện ca thiếu thông tin (`INSUFFICIENT_INFORMATION` ở Phase 04).

### 10.2. Nhóm B — `VALID`: Dòng CSV `4` (đa ngôn ngữ Việt – Nga, `4.576 / 4.576` ký tự)

- **Đặc điểm định lượng (`OBSERVED`):** `char_count_original = 4.576`, `char_count_edited = 4.576`; chỉ kích hoạt `high_non_vn_ratio_original` và `high_non_vn_ratio_edited` (không ngắn).
- **Nhận định nội dung (`HUMAN-REVIEWED`):** Là nội dung đa ngôn ngữ Việt – Nga liên quan đến một chương trình nghệ thuật, có đầy đủ giá trị ngữ nghĩa để phân loại chủ đề.
- **Chuẩn hóa nhãn quyết định:** Phiếu ban đầu ghi `VALID_SHORT`; sau rà soát đã chuẩn hóa thành **`VALID`** do bản ghi không ngắn và nguyên nhân cảnh báo là tỷ lệ ký tự ngoài tiếng Việt cao. **Không** chỉnh sửa phiếu Excel gốc và **không** gán nhãn taxonomy chính thức tại đây.
- **Ý nghĩa nghiên cứu:** Nếu sử dụng `high_non_vn_ratio_*` như bộ lọc loại bỏ tự động thay vì tín hiệu rà soát, hệ thống **có nguy cơ gây selection bias** và có thể làm suy giảm tính đại diện của các nội dung đa ngôn ngữ, đối ngoại và giao lưu văn hóa (**D04**). Lưu ý hiện chỉ có `1` bản ghi đa ngôn ngữ được xác nhận hợp lệ trong nhóm `high_non_vn_ratio_*` và dự án **chưa định lượng mức độ thiên lệch thực tế**.

### 10.3. Nhóm C — `USE_ORIGINAL`: Dòng CSV `6` (`29.205 / 1` ký tự)

- **Đặc điểm định lượng (`OBSERVED`):** Điểm giao duy nhất của hai tập cờ ($|S \cap H| = 1$): `original` dài **`29.205` ký tự** (không mang cờ bất thường nào), trong khi `edited` chỉ còn **`1` ký tự** (kích hoạt đồng thời `too_short_edited` và `high_non_vn_ratio_edited`).
- **Nhận định nội dung (`HUMAN-REVIEWED`):** Bản `original` vẫn chứa nội dung sử dụng được cho bài toán phân loại chủ đề.
- **Giới hạn quy kết nguyên nhân:** Tại thời điểm này **chưa có bằng chứng** để kết luận việc bản `edited` chỉ còn `1` ký tự là lỗi của biên tập viên, lỗi hệ thống lưu trữ hay lỗi ASR; báo cáo **không suy diễn nguyên nhân** khi chưa điều tra dữ liệu gốc ở bước thích hợp.
- **Đề xuất xử lý (`PROPOSED`):**
  1. Sử dụng `original` cho phân loại chủ đề (**D05** — phục hồi `1` cụm bị loại khỏi Topic Discovery hiện tại).
  2. **Không** sử dụng `edited` của bản ghi này làm tham chiếu đánh giá ASR (**D07** — cần xác minh trực tiếp ở Step 10C.4 vì tỷ số `29.205 / 1 = 29.205` trùng khớp đúng giá trị `max CER proxy` và `max length_ratio`).

---

## 11. Record-level và Cluster-level Analysis

Đối chiếu trong RAM giữa `manual_review/quality_anomaly_review.csv` và `tables/dedup_multi_clusters.csv` (không xuất mã `duplicate_cluster_id` thực) cho thấy `13` bản ghi rà soát quy về **`10` cụm duy nhất theo snapshot phân nhóm Phase 02 hiện tại**:

| Cụm ẩn danh | Loại cụm Phase 02 | Kích thước cụm | `min_indel_ratio` | `chaining_suspected` | Các dòng CSV | `orig / edit` chars | Quyết định |
| :---: | :---: | ---: | ---: | :---: | :---: | ---: | --- |
| `C02` | `exact` | `2` | `1,0000` | `False` | **`3` và `13`** | `17 / 17` | `INSUFFICIENT_INFORMATION` |
| `C06` | `exact` | `2` | `1,0000` | `False` | **`7` và `8`** | `15 / 15` | `INSUFFICIENT_INFORMATION` |
| `C08` | `exact` | `2` | `1,0000` | `False` | **`10` và `12`** | `28 / 28` | `INSUFFICIENT_INFORMATION` |
| `C01, C04, C07, C09, C10` | `singleton` | `1` *(mỗi cụm)* | — | — | `2, 5, 9, 11, 14` | `10–44` | `INSUFFICIENT_INFORMATION` |
| `C03` | `singleton` | `1` | — | — | `4` | `4.576 / 4.576` | `VALID` |
| `C05` | `singleton` | `1` | — | — | `6` | `29.205 / 1` | `USE_ORIGINAL` |

- **Kiểm tra tổng hợp (`OBSERVED` / `DERIVED`):**
  - Tổng cụm trong tập review: `3` cụm `exact` size-2 (`6` bản ghi) + `7` cụm `singleton` (`7` bản ghi) = **`10` cụm (`13` bản ghi)**.
  - Nhóm `INSUFFICIENT_INFORMATION`: `3` cụm size-2 (`6` bản ghi) + `5` singleton (`5` bản ghi) = **`8` cụm (`11` bản ghi)**.
  - Nhóm `VALID`: **`1` cụm (`1` bản ghi)**.
  - Nhóm `USE_ORIGINAL`: **`1` cụm (`1` bản ghi)**.
- **Ý nghĩa chống đếm trùng:** Khi báo cáo `11` bản ghi thiếu thông tin, nếu chỉ dùng con số cấp bản ghi sẽ chênh `+3` đơn vị so với **`8` cụm duy nhất theo snapshot phân nhóm Phase 02 hiện tại** (lưu ý: báo cáo **chưa chứng minh tính độc lập thống kê** giữa các cụm). Mọi phân tích phía sau (Step 10C.2 trở đi và Phase 05) bắt buộc báo cáo song song hai đơn vị (**D06**). Toàn bộ kiểm toán cụm trùng lặp và **Gate 2** được chuyển sang **Step 10C.2** (`Gate 2` vẫn **`PENDING`**).

---

## 12. Projected Data Pool

### 12.1. Phân biệt rõ số liệu chính thức (`OBSERVED`) và số liệu dự phóng (`DERIVED` / `PROPOSED`)

| Tập dữ liệu / Giai đoạn | Số bản ghi (`record`) | Số cụm (`cluster`) | Trạng thái | Ghi chú |
| --- | ---: | ---: | --- | --- |
| **Official Corpus** (Phase 02 snapshot) | **`2.611`** (`100,00%`) | **`2.521`** (`100,00%`) | `OBSERVED` | Chưa lọc ngữ nghĩa |
| **Official Topic Discovery** (run Step 10B) | `2.599` *(đủ ĐK Step 04)* | **`2.512`** (`99,64%`) | `OBSERVED` | `9` cụm bị loại `below_min_char_length` |
| **Projected Candidate Pool** (theo Human Review 10C.1) | **`2.600`** (`99,58%`) | **`2.513`** (`99,68%`) | `DERIVED` / `PROPOSED` | `2.611 - 11 = 2.600`; `2.521 - 8 = 2.513` |

**Phân hoạch dự phóng `2.600` bản ghi ứng viên theo trạng thái Audio (`DERIVED` / `PROPOSED`):**

Đối chiếu `tables/quality_flags.csv` trên phân hoạch trạng thái audio của snapshot hiện tại (`missing_audio ∩ error_audio = 0`, `unavailable_audio = 0`, `missing_audio ∩ too_short_original = 1`, `missing_audio ∩ too_short_edited = 1`, `too_short_original ∩ too_short_edited = 11`, `total too_short_original = 11`, `error_audio ∩ too_short_original = 0`) cùng xác nhận `11/11` bản ghi hai phía cùng quá ngắn là `INSUFFICIENT_INFORMATION`:

| Nhóm trong Projected Candidate Pool | Trước Human Review | Đã xác nhận `INSUFFICIENT_INFORMATION` | Projected Candidate Records | Tỷ trọng / `2.600` |
| --- | ---: | ---: | ---: | ---: |
| Có Audio (`has_audio = True`) | `2.151` | `10` | **`2.141`** | `82,35%` |
| Không có Audio (`has_audio = False`) | `460` | `1` (`missing_audio`) | **`459`** | `17,65%` |
| **Tổng cộng** | **`2.611`** | **`11`** | **`2.600`** | **`100,00%`** |

*Lưu ý:* Đây là số liệu dự phóng (`DERIVED`), **chưa áp dụng vào pipeline**; chất lượng ngữ nghĩa của các bản ghi ngoài tập cảnh báo mục tiêu ở cả hai nhóm vẫn chưa được xác minh.

### 12.2. Giải thích chênh lệch đúng `1` cụm giữa `2.512` và `2.513`

Đối chiếu trực tiếp cấu hình và mã nguồn hiện hành:
- Cấu hình `configs/analysis.example.yaml` đặt `text_preference = "edited_first"` và `min_char_length = 50`.
- Trong `vov_data_analysis/corpus_stats.py` (`_select_topic_preferred_text`) và `vov_data_analysis/topic_discovery.py` (`_select_cluster_representatives_with_resources`), hệ thống chọn `edited_text` ngay khi `edited_usable == True` theo hàm `_is_variant_usable`: phải thỏa đồng thời `has_edited_docx`, `edited_state.file_exists`, `edited_state.integrity_passed` (trên official non-trial run), `edited_state.extraction_succeeded == True`, và `isinstance(text, str) and bool(text.strip())`. Sau khi thỏa các điều kiện kỹ thuật còn lại, một văn bản `1` ký tự khác khoảng trắng vẫn có thể được coi là `usable` về kỹ thuật (chưa có kiểm tra độ dài tối thiểu trước khi fallback).
- Với dòng CSV **`6` (`C05`)**, bản `edited` dài `1` ký tự vẫn vượt qua đủ các điều kiện kỹ thuật nêu trên nên `edited_first` chọn bản `1` ký tự mà **không fallback** sang bản `original` (`29.205` ký tự). Tiếp theo, bộ lọc độ dài `1 < 50` loại cụm `C05` cùng với `8` cụm `INSUFFICIENT_INFORMATION`, tổng cộng `8 + 1 = 9` cụm bị loại → còn **`2.512` cụm**.
- Nếu áp dụng chính sách **D05** (`PROPOSED` — fallback sang `original` khi `edited` không đủ thông tin), cụm `C05` được phục hồi → **`2.513` cụm ứng viên**.

> **Giới hạn tuyên bố bắt buộc:** Topic Discovery **chưa** được chạy lại với `2.513` cụm; **`2.600` bản ghi ứng viên chưa đồng nghĩa đủ chất lượng để huấn luyện mô hình** (vẫn còn phải qua Step 10C.2–10C.5, xây dựng taxonomy Phase 04 và gán nhãn Gold/kiểm soát chất lượng Phase 05); chưa có quy tắc fallback nào được chỉnh vào mã nguồn pipeline.

### 12.3. Sơ đồ sàng lọc toàn kho dữ liệu

```mermaid
flowchart TD
    ROOT["Official Corpus (OBSERVED)\n2,611 records | 2,521 clusters"]
    ROOT --> A1["Nhánh A — Official EDA (OBSERVED)\nedited_first + min_char_length = 50"]
    A1 --> A2["2,599 records đủ điều kiện Step 04\n(9 clusters excluded: below_min_char_length)"]
    A2 --> A3["Official Topic Discovery (OBSERVED)\n2,512 clusters được sử dụng thực tế"]

    ROOT --> B1["Nhánh B — Projected Pool (DERIVED / PROPOSED)\nPhân tách theo phạm vi Human Review 10C.1"]
    B1 --> B2["2,598 records ngoài tập cảnh báo mục tiêu\n(vẫn có thể mang QualityFlag khác)"]
    B1 --> B3["13 reviewed records | 10 clusters\n(too_short U high_non_vn, 100% reviewed)"]
    B3 --> B4["11 INSUFFICIENT_INFORMATION | 8 clusters\n(giữ truy vết gốc; loại khỏi dự phóng)"]
    B3 --> B5["1 VALID | 1 cluster (CSV Row 4)\n1 USE_ORIGINAL | 1 cluster (CSV Row 6)"]
    B2 --> B6["Projected Candidate Pool (nếu áp dụng D05)\n2,600 records | 2,513 clusters"]
    B5 -->|"D05 fallback đề xuất"| B6
    B6 --> B7["Phân hoạch Audio (DERIVED)\n2,141 có Audio + 459 không Audio"]
```

---

## 13. Research Insights

Tám insight trọng tâm tương ứng với các quyết định **D01–D08**, được trình bày đủ 6 cấu phần bắt buộc:

### Insight 1 (D01) — Text-first Classification (`ACCEPTED`)

- **Evidence (`OBSERVED`):** `2.611/2.611` bản ghi (`100,00%`) có ít nhất một transcript khả dụng kỹ thuật (`2.563` đủ cặp = `98,16%`, `42` `original_only` = `1,61%`, `6` `edited_only` = `0,23%`), trong khi audio chỉ đạt `2.151/2.611` (`82,38%`).
- **Interpretation:** Văn bản là phương thức có độ phủ hoàn chỉnh và đồng nhất nhất trong kho dữ liệu VOV-TopicLens.
- **Research implication:** Thiết kế pipeline chính (TF-IDF + Linear SVM, PhoBERT-base-v2, BamiBERT, Teacher pseudo-labeling, Student distillation) nên đặt trên nền tảng văn bản để tối đa hóa quy mô mẫu và đơn giản hóa suy luận CPU.
- **Decision (`ACCEPTED`):** Tiếp tục sử dụng văn bản làm phương thức phân loại chính; audio giữ vai trò bổ sung cho đánh giá chất lượng và nghiên cứu đa phương thức.
- **Limitation:** Chưa kiểm tra chất lượng ngữ nghĩa của `2.598` bản ghi ngoài tập cảnh báo mục tiêu (`too_short_* ∪ high_non_vn_ratio_*`); transcript vẫn có thể chứa nhiễu ASR hoặc sai khác biên tập.
- **Follow-up:** Chuyển đánh giá chất lượng audio/tương quan âm thanh–văn bản sang **Step 10C.4** và giữ đánh giá độ bền ASR (`RQ5`) cho Phase 08.

### Insight 2 (D02) — Technical vs Semantic Usability (`ACCEPTED`)

- **Evidence (`OBSERVED` / `HUMAN-REVIEWED`):** Có `2.611/2.611` bản ghi đạt `usable` về kỹ thuật (`neither_usable = 0`), nhưng qua rà soát thủ công có `11` bản ghi không đủ thông tin chủ đề (`INSUFFICIENT_INFORMATION`) và `1` bản ghi có `edited` chỉ còn `1` ký tự (vẫn đạt `usable` kỹ thuật vì `.strip()` khác rỗng).
- **Interpretation:** "Tệp tồn tại + giải nén thành công + chuỗi không rỗng" không đồng nghĩa "đủ thông tin ngữ nghĩa để phân loại hoặc đủ chuẩn làm tham chiếu ASR".
- **Research implication:** Mọi bộ lọc và bảng thống kê từ Phase 04–08 phải khai báo rõ đang đo khả dụng kỹ thuật, khả dụng ngữ nghĩa hay điều kiện riêng cho từng tác vụ (topic classification vs paired ASR vs multimodal).
- **Decision (`ACCEPTED`):** Chính thức tách bạch ba khái niệm: khả dụng kỹ thuật, khả dụng ngữ nghĩa và điều kiện sử dụng theo tác vụ.
- **Limitation:** Bước này mới kiểm chứng sự lệch pha giữa kỹ thuật và ngữ nghĩa trên `13` bản ghi bị gắn cờ bất thường, chưa đánh giá các bản ghi dài bất thường hoặc sai lệch nội dung.
- **Follow-up:** Phản ánh sự phân biệt này vào hướng dẫn gán nhãn Phase 04 và bộ kiểm tra đầu vào dataset Phase 05.

### Insight 3 (D03) — Minimum Character Threshold (`PRELIMINARY`)

- **Evidence (`OBSERVED` / `HUMAN-REVIEWED`):** Nhóm có **cả hai phiên bản cùng quá ngắn** (`too_short_original` và `too_short_edited`, độ dài `10–44` ký tự) ghi nhận **`observed confirmation rate = 11/11 (100,00%)`** đều là `INSUFFICIENT_INFORMATION` (`11` bản ghi thuộc **`8` cụm duy nhất** theo snapshot Phase 02). Không có bản ghi nào `>= 50` ký tự ở cả hai phía xuất hiện trong danh sách `too_short_*`.
- **Interpretation:** Trên snapshot hiện tại và kích thước quan sát nhỏ (`11` bản ghi / `8` cụm), ngưỡng `50` ký tự cho tỷ lệ xác nhận cao khi cả hai phiên bản đều ngắn. *Ghi chú phương pháp:* con số `11/11` có thể xem là *empirical precision trên snapshot* chỉ khi bộ phát hiện được định nghĩa chặt là điều kiện cả hai phiên bản cùng quá ngắn và toàn bộ dự đoán dương tính của quy tắc đó đã được rà soát; báo cáo ưu tiên thuật ngữ **`observed confirmation rate`** để tránh nhầm lẫn với hiệu năng tổng quát hóa.
- **Research implication:** Hữu ích để ưu tiên rà soát thủ công, nhưng không được biến thành quy tắc loại bỏ cứng trên toàn kho khi chưa kiểm tra vùng sát ngưỡng (`50–150` ký tự) và chưa có định nghĩa chính thức lớp `INSUFFICIENT_INFORMATION`.
- **Decision (`PRELIMINARY`):** Giữ `min_char_length = 50` làm tiêu chí sàng lọc hiện tại; **chưa đóng băng** làm ngưỡng loại bỏ vĩnh viễn và **chưa chứng minh ngưỡng `50` tối ưu**.
- **Limitation:** Không được suy diễn **Recall hoặc F1** trên toàn corpus (`2.611` bản ghi) vì chưa ước lượng *false negatives* ngoài phạm vi rà soát; **không** áp dụng tỷ lệ `11/11` cho toàn bộ `12` bản ghi có ít nhất một cờ `too_short_*` (vì bản ghi giao dòng CSV `6` là `USE_ORIGINAL`, không phải `INSUFFICIENT_INFORMATION`).
- **Follow-up:** Chuyển định nghĩa chính thức của `INSUFFICIENT_INFORMATION` và kiểm tra ca biên vùng ngắn sang **Phase 04 (`vov_taxonomy`)**.

### Insight 4 (D04) — Multilingual Content Preservation (`ACCEPTED`)

- **Evidence (`OBSERVED` / `HUMAN-REVIEWED`):** Chỉ `2` bản ghi bị gắn cờ `high_non_vn_ratio_*`, trong đó `1` bản ghi (dòng CSV `4`, `4.576 / 4.576` ký tự) là nội dung đa ngôn ngữ Việt – Nga về chương trình nghệ thuật được xác nhận **`VALID`**; bản ghi còn lại (dòng CSV `6`) chỉ kích hoạt trên bản `edited` dài `1` ký tự.
- **Interpretation:** Tỷ lệ ký tự ngoài tiếng Việt cao không phải là bằng chứng của văn bản rác; nó có thể phản ánh đặc thù phát thanh đối ngoại, văn hóa – nghệ thuật quốc tế hoặc trích dẫn ngoại ngữ.
- **Research implication:** Lọc cứng theo `high_non_vn_ratio_*` **có nguy cơ gây selection bias** và có thể làm suy giảm tính đại diện của các nội dung đa ngôn ngữ, đối ngoại và giao lưu văn hóa.
- **Decision (`ACCEPTED`):** Giữ `high_non_vn_ratio_*` thuần túy làm **tín hiệu rà soát thủ công**, không tự động loại bỏ văn bản đa ngôn ngữ có giá trị ngữ nghĩa.
- **Limitation:** Hiện chỉ có `1` bản ghi đa ngôn ngữ được xác nhận hợp lệ trong nhóm `high_non_vn_ratio_*`; dự án **chưa định lượng mức độ thiên lệch thực tế** và chưa khảo sát các văn bản có chèn ít từ tiếng nước ngoài dưới ngưỡng gắn cờ.
- **Follow-up:** Đưa quy tắc xử lý nội dung đa ngôn ngữ/ngoại ngữ vào hướng dẫn gán nhãn Phase 04 (và lưu ý ở bước tokenization `pyvi` / BamiBERT nếu phát sinh).

### Insight 5 (D05) — Quality-aware Transcript Fallback (`PROPOSED`)

- **Evidence (`OBSERVED` / `DERIVED`):** Với dòng CSV `6` (`original = 29.205` ký tự, `edited = 1` ký tự), quy tắc `edited_first` hiện tại chỉ kiểm tra khả dụng kỹ thuật nên đã chọn bản `1` ký tự và khiến `topic_discovery` loại oan `1` cụm (`2.512` thay vì `2.513`).
- **Interpretation:** Việc ưu tiên `edited` mà không xét ngưỡng chất lượng ngữ nghĩa tối thiểu làm mất thông tin hữu ích khi `edited` bị rút gọn cực đoan hoặc không hoàn chỉnh.
- **Research implication:** Một quy tắc fallback có xét chất lượng giúp bảo toàn dữ liệu thật mà không phải dựa vào bản `edited` bất thường.
- **Decision (`PROPOSED` — chưa triển khai):** Đề xuất chính sách tương lai gồm 4 bước:
  1. `Edited` đủ thông tin → sử dụng `Edited`.
  2. `Edited` không đủ thông tin nhưng `Original` hợp lệ → sử dụng `Original`.
  3. Cả hai không đủ thông tin → đánh dấu `INSUFFICIENT_INFORMATION`.
  4. Trường hợp chưa rõ → chuyển `Human Review`.
- **Limitation:** Chính sách chưa được triển khai hay kiểm thử trên mã nguồn pipeline; chưa biết còn cặp nào khác trong `2.598` bản ghi ngoài tập cảnh báo mục tiêu bị lệch mạnh nhưng chưa chạm ngưỡng cờ hay không (cần xem **Step 10C.4**).
- **Follow-up:** Đánh giá tác động của chênh lệch `2.512` vs `2.513` cụm tại **Step 10C.5**, và thiết kế/kiểm thử quy tắc D05 khi xây dựng tập dữ liệu ở **Phase 05 (`vov_dataset`)**.

### Insight 6 (D06) — Record-level and Cluster-level Reporting (`ACCEPTED`)

- **Evidence (`OBSERVED` / `DERIVED`):** Trong `13` bản ghi rà soát có `3` cặp `exact` kích thước `2` (dòng `3–13`, `7–8`, `10–12`), làm `13` bản ghi thu gọn còn **`10` cụm duy nhất** và `11` bản ghi `INSUFFICIENT_INFORMATION` thu gọn còn **`8` cụm duy nhất** theo snapshot phân nhóm Phase 02 hiện tại. Trên toàn kho, `2.611` bản ghi tương ứng `2.521` cụm (`77` cụm nhiều thành viên).
- **Interpretation:** Báo cáo duy nhất số bản ghi dễ tạo hiểu nhầm về số cụm duy nhất thực sự bị ảnh hưởng bởi các cờ bất thường hoặc thiếu phương thức.
- **Research implication:** Là điều kiện nền để duy trì tính nghiêm ngặt chống rò rỉ dữ liệu (`anti-leakage`) khi chuyển sang chia tập nhóm theo `duplicate_cluster_id` ở Phase 05.
- **Decision (`ACCEPTED`):** Luôn báo cáo đồng thời số liệu ở cả hai cấp **record-level** và **cluster-level** trong các tài liệu nghiệm thu và bảng tổng hợp.
- **Limitation:** Phân nhóm cụm hiện tại phụ thuộc snapshot Phase 02 (`77` multi-clusters, `1` cụm nghi `chaining_suspected`, `4` cặp liên cụm nghi bỏ sót `>= 0,85`); **chưa chứng minh độc lập thống kê giữa các cụm**.
- **Follow-up:** Chuyển kiểm toán đầy đủ cụm trùng lặp và xem xét **Gate 2** sang **Step 10C.2** (không phê duyệt Gate 2 tại Step 10C.1).

### Insight 7 (D07) — Invalid ASR Reference Sensitivity (`FOLLOW-UP STEP 10C.4`)

- **Evidence (`OBSERVED` / `DERIVED`):** Từ `tables/asr_divergence_summary.csv` và `eda_summary.json` (`n = 2.563` cặp):

| Metric | `n` | `mean` (có max) | `median (P50)` | `max` | Tổng `mean × n` | `mean` bỏ riêng `max` (`DERIVED`) | Tỷ trọng `max` / tổng (`DERIVED`) | Mức giảm `mean` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `pair_cer_proxy` | `2.563` | `11,418918` | `0,0` | `29.205,0` | `29.266,6870` | **`0,024078`** | **`99,79%`** | ~`474,25×` |
| `pair_wer_proxy` | `2.563` | `2,663196` | `0,0` | `6.735,0` | `6.825,7722` | **`0,035430`** | **`98,67%`** | ~`75,17×` |
| `pair_length_ratio` | `2.563` | `12,405559` | `1,0` | `29.205,0` | `31.795,4471` | `1,011103` | `91,85%` | ~`12,27×` |

  *(Kiểm chứng công thức: $\text{CER}_{-\max} = (11{,}4189180471 \times 2563 - 29205) / 2562 \approx 0{,}0240776560$; $\text{WER}_{-\max} = (2{,}6631963265 \times 2563 - 6735) / 2562 \approx 0{,}0354302048$).*

- **Interpretation:** Giá trị trung bình cộng (`mean`) của `CER/WER proxy` bị thống trị gần như hoàn toàn bởi **một giá trị cực đại duy nhất** (`99,79%` tổng CER và `98,67%` tổng WER), hoàn toàn trái ngược với trung vị `P50 = 0,0`. Dòng CSV `6` (`original = 29.205` ký tự, `edited = 1` ký tự) tạo tỷ lệ độ dài `29.205` — trùng khớp với `max pair_length_ratio = 29.205` và `max pair_cer_proxy = 29.205`, là ứng viên cực mạnh gây méo thống kê.
- **Research implication:** Dùng `mean CER/WER proxy` thô để báo cáo chất lượng transcript hoặc mức độ nhiễu ASR sẽ gây sai lệch nghiêm trọng kết luận nghiên cứu `RQ5`.
- **Decision (`FOLLOW-UP STEP 10C.4`):** Không sử dụng `mean CER/WER proxy` thô làm chỉ số benchmark; giữ nguyên dữ liệu gốc và chuyển việc xác minh cấp bản ghi cùng chính sách xử lý tham chiếu bất hợp lệ sang **Step 10C.4**.
- **Limitation (7 lưu ý bắt buộc):**
  1. Đây là **phân tích độ nhạy khi bỏ riêng giá trị lớn nhất tương ứng của từng metric**, tính từ số liệu tổng hợp.
  2. **Chưa phải** kết quả chạy lại module `asr_analysis`.
  3. **Chưa xác nhận** hai giá trị cực đại (`CER = 29.205` và `WER = 6.735`) cùng thuộc một cặp bản ghi duy nhất khi chưa có kiểm chứng cấp bản ghi trong Step 10C.4.
  4. **Không** sử dụng kết quả này làm benchmark ASR chính thức.
  5. Bản `edited` **không** mặc định là ground truth tuyệt đối của lời nói phát thanh.
  6. `CER/WER proxy` **có thể lớn hơn `1,0`** theo định nghĩa hiện tại khi `original` dài hơn `edited`.
  7. **Không** cắt xén (`clip`) giá trị cực đoan hoặc chỉnh sửa số liệu gốc trong artifact EDA.
- **Follow-up:** Thực hiện kiểm chứng cấp bản ghi cho dòng `6` và các cặp trong nhóm `length_extreme` (`10` cặp) tại **Step 10C.4**.

### Insight 8 (D08) — Audio as Optional Modality (`ACCEPTED`)

- **Evidence (`OBSERVED` / `DERIVED`):** Độ phủ `has_audio = True` là `2.151/2.611` bản ghi (`82,38%`, `2.077/2.521` cụm = `82,39%`); trong khi `460` bản ghi (`17,62%`) không có audio hợp lệ (`439` `missing_audio` + `21` `error_audio`). Theo phân hoạch dự phóng sau Human Review (`DERIVED` từ `tables/quality_flags.csv`): có `1` bản ghi thuộc nhóm `460` đồng thời là `INSUFFICIENT_INFORMATION` → **`459` bản ghi ứng viên dự phóng không có audio** (và `2.141` có audio; tổng `2.600`). Ở cấp cụm (`DERIVED`), có **`447`** cụm chứa ít nhất một thành viên thiếu/lỗi audio (`428 + 19 - 0`), so với **`444`** cụm hoàn toàn không có audio candidate (`2.521 - 2.077`) → chênh lệch **`3` cụm nhiều thành viên có trạng thái audio hỗn hợp (*mixed-audio clusters*)**. Ngoài ra, `eda_summary.json` ghi nhận `88` lỗi probe metadata (`probed_success = 2.063/2.151`) và cảnh báo `ffprobe_not_available_on_path`.
- **Interpretation:** Kho dữ liệu tách thành 3 tập ứng viên theo yêu cầu phương thức:
  - Phân loại văn bản: **`2.611`** bản ghi / `2.521` cụm (dự phóng sau review: **`2.600`** bản ghi = `2.141` có audio + `459` không audio / `2.513` cụm).
  - Cặp ASR robustness (`paired_asr_robustness`): **`2.563`** bản ghi / `2.473` cụm (lưu ý `1` cặp cực đoan `edited = 1` đang chờ Step 10C.4).
  - Audio / multimodal (`audio_multimodal_candidates`): **`2.151`** bản ghi / `2.077` cụm (`2.063` đọc được thời lượng).
- **Research implication:** Bắt buộc phải có audio sẽ loại khỏi tập ứng viên kỹ thuật **`460` bản ghi (`17,62%`)** có ít nhất một transcript khả dụng (hoặc `459` bản ghi trong dự phóng candidate pool) và `444` cụm hoàn toàn không có audio candidate — làm giảm quy mô mẫu và có nguy cơ gây lệch phân phối nếu dữ liệu thiếu audio tập trung ở một dạng chương trình cụ thể.
- **Decision (`ACCEPTED`):** Audio là **phương thức tùy chọn** (optional modality), không bắt buộc cho bài toán phân loại văn bản.
- **Limitation:** Chất lượng ngữ nghĩa của toàn bộ nhóm `460` bản ghi (và `459` bản ghi dự phóng) **chưa được xác minh**; chưa phân tích thiên lệch phân phối chủ đề/độ dài giữa nhóm có audio (`2.151`) và không có audio (`460`).
- **Follow-up:** Phân tích sâu `88` lỗi probe audio, `3` cụm audio hỗn hợp (khi cần ở cấp cụm) và tương quan thời lượng–ký tự tại **Step 10C.4**.

---

## 14. Decision Log D01–D08

| ID | Tiêu đề quyết định | Trạng thái | Nội dung cốt lõi | Phạm vi / Phụ trách | Bước / Phase chịu tác động |
| :---: | --- | :---: | --- | --- | --- |
| **D01** | Text-first Classification | `ACCEPTED` | Văn bản là phương thức phân loại chính; audio bổ trợ đánh giá chất lượng và nghiên cứu đa phương thức. | Kiến trúc pipeline | Phase 06–09 |
| **D02** | Technical vs Semantic Usability | `ACCEPTED` | Phân biệt rõ khả dụng kỹ thuật (`usable`), khả dụng ngữ nghĩa và điều kiện theo từng tác vụ. | Tiêu chuẩn dữ liệu | Phase 04–08 |
| **D03** | Minimum Character Threshold | `PRELIMINARY` | Giữ `min_char_length = 50` làm tiêu chí sàng lọc hiện tại; chưa đóng băng ngưỡng loại bỏ, không suy diễn P/R/F1 toàn kho. | Sàng lọc chất lượng | Phase 04 (`vov_taxonomy`) |
| **D04** | Multilingual Content Preservation | `ACCEPTED` | Dùng `high_non_vn_ratio_*` làm tín hiệu rà soát; không tự loại văn bản đa ngôn ngữ có giá trị ngữ nghĩa để giảm nguy cơ selection bias. | Bảo toàn phân phối | Phase 04–05 |
| **D05** | Quality-aware Transcript Fallback | `PROPOSED` | Ưu tiên `Edited` đủ thông tin → fallback `Original` hợp lệ → `INSUFFICIENT_INFORMATION` → `Human Review` *(chưa triển khai)*. | Chính sách chọn transcript | Step 10C.5, Phase 05 |
| **D06** | Record-level and Cluster-level Reporting | `ACCEPTED` | Báo cáo đồng thời `record-level` và `cluster-level` (`11` rec = `8` cụm). Không phê duyệt Gate 2 tại đây. | Chuẩn báo cáo & anti-leakage | Step 10C.2, Phase 05 |
| **D07** | Invalid ASR Reference Sensitivity | `FOLLOW-UP STEP 10C.4` | Không dùng `mean CER/WER proxy` thô làm benchmark; `max` chiếm `99,79%` tổng CER (`98,67%` WER); cần xác minh cấp bản ghi, giữ nguyên số gốc. | Kiểm định `RQ5` | Step 10C.4, Phase 08 |
| **D08** | Audio as Optional Modality | `ACCEPTED` | Không bắt buộc audio cho phân loại văn bản; tách rõ 3 tập ứng viên (`2.611`, `2.563`, `2.151`). | Thiết kế dataset | Step 10C.4, Phase 05 |

---

## 15. Risks, Limitations & Threats to Validity

1. **Chưa kiểm chứng `2.598` bản ghi ngoài tập cảnh báo mục tiêu (Internal Validity):** Human Review `13/13` là kiểm tra toàn diện trên tập *cảnh báo mục tiêu* (`too_short_* ∪ high_non_vn_ratio_*`), không phải lấy mẫu ngẫu nhiên toàn kho. Nhóm `2.598` bản ghi còn lại vẫn có thể mang các `QualityFlag` khác (ví dụ `missing_audio`, `error_edited`...). Vì vậy chưa thể ước lượng số lượng *false negatives* (ví dụ bản ghi dài nhưng nội dung bị lỗi ASR nặng, hoặc cặp `edited` bị cắt còn `55` ký tự nên vượt qua ngưỡng `50`).
2. **Độ nhạy của ngưỡng `min_char_length = 50` (Construct Validity):** Mới được kiểm chứng ở nhóm `10–44` ký tự (`11/11` thiếu thông tin). Không thể khẳng định `50` là ranh giới tối ưu khi chưa rà soát nhóm cận trên (`50–150` ký tự) ở Phase 04.
3. **Phụ thuộc snapshot cụm Phase 02 (External / Split Validity):** Toàn bộ số liệu cấp cụm (`2.521`, `2.512`, `2.513`, `8`, `10`, `2.077`, `2.473`) phụ thuộc `duplicate_cluster_id` hiện tại. Step 10B đã phát hiện `1` cụm nghi `chaining_suspected` và `4` cặp liên cụm nghi bỏ sót `>= 0,85` — cần xác minh ở **Step 10C.2 (Gate 2)**.
4. **Rà soát bởi một người duyệt duy nhất (Measurement Reliability):** Kết quả `13/13` chưa qua đánh giá đồng thuận liên người gán nhãn (IAA / Cohen's κ). Đo lường IAA sẽ được thiết lập chính thức tại Phase 05 (`vov_dataset`).
5. **Chưa xác minh cấp bản ghi cho cực đại ASR proxy (D07):** Phép tính độ nhạy tại Insight 7 chứng minh tác động áp đảo của `max`, nhưng chưa xác minh hai giá trị `max CER = 29.205` và `max WER = 6.735` cùng thuộc dòng CSV `6` hay thuộc hai cặp khác nhau; ngoài ra còn `9` cặp khác trong `length_extreme` (`10` cặp tổng cộng) cần rà soát ở **Step 10C.4**.
6. **Bản `edited` không mặc định là ground truth tuyệt đối:** Sự khác biệt giữa `original` và `edited` pha trộn lỗi ASR với hoạt động biên tập/rút gọn. Không thể coi `1 - CER_proxy` là độ chính xác engine ASR.
7. **Lỗ hổng kỹ thuật probe audio:** `88/2.151` tệp audio không đọc được metadata bằng `mutagen` trong môi trường không có `ffprobe` (`ffprobe_not_available_on_path`), cần lưu ý nguy cơ thiên lệch định dạng khi phân tích audio ở Step 10C.4.

---

## 16. Follow-up Actions

| Bước / Phase đích | Hành động cụ thể cần thực hiện | Decision / Mã liên kết |
| --- | --- | :---: |
| **Step 10C.2** *(Deduplication Audit — Gate 2)* | Kiểm toán `77` multi-clusters (`14` bắt buộc, `1` nghi chaining), `4` cặp nghi bỏ sót `>= 0,85` và `11` cặp dải `[0,75, 0,85)`. Chốt giữ hay chạy lại Phase 02 `--from-interim`. | **D06**, Gate 2 |
| **Step 10C.3** *(Token & Chunking — Gate 3)* | Đánh giá độ dài/tràn token của `PhoBERT-base-v2` (`256`), `BamiBERT` (`2048`), `TF-IDF` và `Qwen3-8B` proxy; lưu ý các bản ghi cực ngắn và cực dài. | Gate 3 |
| **Step 10C.4** *(ASR & Audio Review)* | Xác minh cấp bản ghi cho dòng CSV `6` và `10` cặp `length_extreme`; kiểm tra `max CER = 29.205` và `max WER = 6.735` có cùng cặp hay không; chốt chính sách tham chiếu ASR hợp lệ; phân tích `88` lỗi probe audio và `460` bản ghi thiếu audio. | **D07**, **D08** |
| **Step 10C.5** *(Topic Discovery — Gate 4)* | Đọc kết quả `K = [6, 8, 10, 12, 14, 16]` trên `2.512` cụm; ghi nhận tác động của việc thiếu `1` cụm (`C05`, dự kiến `2.513` nếu áp dụng **D05**); không đóng băng taxonomy tại Phase 03. | **D05**, Gate 4 |
| **Phase 04** *(`vov_taxonomy`)* | Đặc tả chính thức lớp `INSUFFICIENT_INFORMATION` (kiểm tra thêm vùng sát ngưỡng `50` ký tự) và quy tắc giữ nội dung đa ngôn ngữ. | **D02**, **D03**, **D04** |
| **Phase 05** *(`vov_dataset`)* | Thiết kế và kiểm thử thực tế quy tắc fallback chất lượng 4 bước; áp dụng group-aware splitting theo `duplicate_cluster_id` đã chốt ở Gate 2; đo IAA đa người gán nhãn. | **D05**, **D06**, **D08** |

---

## 17. Step 10C.1 Acceptance Checklist

| Hạng mục nghiệm thu | Trạng thái | Ghi chú |
| --- | :---: | --- |
| **Step 10C.1 Human Review** | **`COMPLETED — 13/13`** | Hoàn tất 100% hợp duy nhất ngày `22/12/2026` |
| **Step 10C.1 Corpus Quality Assessment** | **`COMPLETED`** | Đối chiếu đầy đủ artifact, 2 hình và 2 cấp `record`/`cluster` |
| **Step 10C.1 Technical Documentation** | **`COMPLETED`** | Tài liệu `vov_data_analysis/reports/step_10c1_corpus_quality_review.md` |
| **Ready for Step 10C.2** | **`YES`** | Chờ người dùng nghiệm thu trước khi chuyển sang Step 10C.2 |
| **Gate 1** (`existing_category`) | **`N/A — excluded_by_project_scope`** | Không khảo sát, không sử dụng nhãn cũ |
| **Gate 2** (`dedup_audit`) | **`PENDING`** | Thuộc Step 10C.2 |
| **Gate 3** (`token_analysis`) | **`PENDING`** | Thuộc Step 10C.3 |
| **Gate 4** (`topic_discovery`) | **`PENDING`** | Thuộc Step 10C.5 |
| **Phase 03 Overall** | **`IN PROGRESS`** | Đang thực hiện chuỗi Step 10C |
| **Taxonomy Frozen** | **`FALSE`** | Chỉ xử lý ở Phase 04 |

> **Xác nhận bất biến artifact:** Giá trị `review_status` trong `artifacts/reports/eda_v1/eda_manifest.json`, `eda_summary.json` và `eda_report.md` vẫn giữ nguyên là **`pending_human_review`**. Trạng thái `COMPLETED` của Step 10C.1 chỉ được ghi nhận trong báo cáo này.

---

## 18. Kết luận

Bước **Phase 03 — Step 10C.1** xác nhận kho dữ liệu chính thức `run_20261219T232555Z_180e3037` có nền tảng toàn vẹn tệp ổn định (không ghi nhận `file_not_found_*`, `size_mismatch_*`, `sha256_mismatch_*` hay `corrupt_*_docx` trong các phép kiểm tra Phase 02 trên snapshot hiện tại) và độ phủ kỹ thuật văn bản cao (`2.611/2.611` bản ghi khả dụng kỹ thuật, `98,16%` có đủ cặp transcript, `82,38%` có audio hợp lệ; dự phóng `459` bản ghi ứng viên không có audio và ghi nhận `3` cụm audio hỗn hợp ở cấp cụm). Qua rà soát trực tiếp `13/13` bản ghi cảnh báo bất thường (`10` cụm duy nhất theo snapshot Phase 02), nhóm nghiên cứu đã xác định rõ `11` bản ghi (`8` cụm) `INSUFFICIENT_INFORMATION`, `1` bản ghi đa ngôn ngữ `VALID` (bảo toàn để giảm nguy cơ selection bias) và `1` bản ghi `USE_ORIGINAL` vừa giải thích chính xác chênh lệch `2.512` vs `2.513` cụm ở Topic Discovery, vừa làm lộ rõ độ nhạy cực lớn của `mean CER/WER proxy` (`99,79%` / `98,67%` tổng giá trị nằm ở cực đại riêng lẻ).

Tám quyết định **D01–D08** đã được ghi nhận rõ trạng thái (`ACCEPTED` / `PRELIMINARY` / `PROPOSED` / `FOLLOW-UP STEP 10C.4`) cùng đầy đủ giới hạn phương pháp luận và quy tắc bảo mật Git-safe. Step 10C.1 **đủ điều kiện nghiệm thu** để chuyển sang **Step 10C.2 — Deduplication Audit & Decision Gate 2** khi được chủ dự án phê duyệt.
