# Phase 03 — Step 10C.2: Kiểm toán Khử trùng lặp & Nghiệm thu Decision Gate 2

*Deduplication Audit, 86-Pair Human Review & Anti-Leakage Split-Group Verification (Revision 01)*

| Thuộc tính | Giá trị |
| --- | --- |
| **Dự án** | `VOV-TopicLens` — Phase 03: Exploratory Data Analysis |
| **Tài liệu** | Step 10C.2 — Deduplication Audit & Decision Gate 2 Review *(Revision 01 — `22/12/2026`)* |
| **Ngày chạy EDA chính thức** | `20/12/2026` *(UTC: `2026-12-19T23:25:55Z` → `2026-12-19T23:45:36Z`)* |
| **Ngày chủ dự án duyệt 5 quyết định** | `22/12/2026` |
| **Ngày kiểm chứng độc lập & mô phỏng** | `22/12/2026` |
| **Run ID** | `run_20261219T232555Z_180e3037` |
| **Git Branch & Baseline Commit** | `feat/phase-03-data-analysis` @ `7da060e` |
| **Trạng thái kỹ thuật artifact EDA** | `complete` |
| **Trạng thái `review_status` trong manifest** | `pending_human_review` *(giữ nguyên bất biến)* |
| **Quyết định Decision Gate 2** | **`APPROVED với ràng buộc bắt buộc tại Phase 05`** |
| **Ready for Step 10C.3** | **`YES`** |
| **Gate 1 / Gate 3 / Gate 4** | `N/A (excluded_by_project_scope)` / `PENDING` / `PENDING` |
| **Trạng thái Phase 03 tổng thể** | `IN PROGRESS` |
| **Taxonomy Frozen** | `FALSE` |
| **Mức độ bảo mật tài liệu** | Git-safe (`public_aggregate` + mã `Nxx`/`Lxx` + fingerprint cấp tệp) |

> **Phân biệt bốn lớp trạng thái và bằng chứng:**
> - **Trạng thái chính sách (`APPROVED POLICY`):** Chủ dự án đã phê duyệt cả 5 quyết định kỹ thuật **D09–D13** ngày `22/12/2026`.
> - **Trạng thái kiểm chứng cục bộ (`OBSERVED` / `HUMAN-REVIEWED` / `DERIVED`):** Đã xác minh độc lập toàn bộ hash, 33/33 artifact, `verify_published_outputs()`, 86/86 cặp Human Review và 6/6 kiểm tra bất biến mô phỏng `split_group_id` trong RAM (`PASS`).
> - **Trạng thái triển khai Phase 05 (`NOT YET IMPLEMENTED`):** Quy tắc xây dựng `split_group_id` và đại diện ưu tiên `L04=B`, `L10=A` chưa được viết thành code chia tập; không chạy lại Phase 02 hay EDA.
> - **Trạng thái bất biến artifact:** `artifacts/reports/eda_v1/eda_manifest.json` giữ nguyên `review_status = pending_human_review`.

---

## 1. Tóm tắt Quyết định (Executive Summary)

**Kết luận Gate 2: `APPROVED với ràng buộc bắt buộc tại Phase 05` (`Ready for Step 10C.3 = YES`).**

- **Toàn vẹn nguồn dữ liệu (`OBSERVED`):** Toàn bộ 6 tệp đầu vào/đối chiếu (gồm `eda_manifest.json`, 2 CSV `manual_review/`, `records_v1.jsonl`, `preprocessing_summary.json`, và `VOV_10C2_quyet_dinh_rev01.json`) khớp tuyệt đối SHA-256 kỳ vọng; toàn bộ `33/33` artifact trong manifest hợp lệ (`0` trùng đường dẫn, `0` thoát thư mục). `verify_published_outputs()` của Phase 02 xác nhận `2.611` bản ghi và `2.521` cụm nguồn.
- **Kết quả kiểm toán 86/86 cặp (`HUMAN-REVIEWED`):**
  - `SHA-256` chuỗi quyết định chuẩn hóa (`pair|decision|reason\n`, UTF-8, LF): `44840296e89795d23e7cee86666575260e3d20333ade242a78629cdb717ee799` (khớp tuyệt đối).
  - **Nội cụm (`N01`–`N71`):** `71/71` **`SAME`** (`8` `SAME/EDIT`, `63` `SAME/IDENTICAL`), bao phủ `29/77` cụm nhiều thành viên (`14` cụm bắt buộc với `56` cặp + `15` cặp `exact` cỡ `2` bổ sung; còn `48` cụm ngoài mẫu thủ công).
  - **Liên cụm (`L01`–`L15`):** `14` **`SAME/EDIT`** (`4/4` ở dải `Indel >= 0,85` và `10/11` ở dải `[0,75, 0,85)`) + `1` **`PARTIAL/SEGMENT`** (`L10` ở dải `[0,75, 0,85)`).
  - Tổng hợp: **`85` `SAME` + `1` `PARTIAL` = `86`**. Không có `null`, `UNSURE`, mã trùng hay sai lệch JSONL.
- **Kết quả mô phỏng `split_group_id` trong RAM (`DERIVED`):**
  - Gốc (chỉ `duplicate_cluster_id`): **`2.521`** nhóm.
  - Chỉ nối `14` cặp `SAME` liên cụm (`28` cụm nguồn, `29` bản ghi): **`2.507`** nhóm (`L10` còn tách).
  - Nối `14` `SAME` + ràng buộc cùng tập `L10` (`30` cụm nguồn phân biệt, `31` bản ghi): **`2.506`** nhóm.
  - Cả `6/6` kiểm tra bất biến (bao gồm phép thử bất biến hoán vị và phép thử âm cố ý bỏ `L10` / tách `N50` trong `L07`) đều **`PASS`**.
- **Ràng buộc chuyển tiếp sang Phase 05:** Không được chia tập chỉ bằng `duplicate_cluster_id`. Phải tạo `split_group_id` theo đúng đặc tả JSON nhúng tại Mục 9 sau khi xác minh toàn vẹn `run_id` và toàn bộ SHA-256.

---

## 2. Nguồn bằng chứng & Khóa phiên dữ liệu

### 2.1. Đối chiếu SHA-256 các tệp khóa phiên (`OBSERVED`)

Mọi giá trị thực đo dưới đây được tính lại trực tiếp từ byte trên đĩa cục bộ (không sao chép mốc kỳ vọng).

| Nguồn bằng chứng | Giá trị kỳ vọng | Giá trị thực đo | Kích thước / Trạng thái |
| --- | --- | --- | :---: |
| `run_id` | `run_20261219T232555Z_180e3037` | `run_20261219T232555Z_180e3037` | `MATCH` |
| `artifacts/reports/eda_v1/eda_manifest.json` | `f7821279220ee745b38e5f55da14491622457db891cf57c4e006fdf441bfb0ab` | `f7821279220ee745b38e5f55da14491622457db891cf57c4e006fdf441bfb0ab` | `MATCH` |
| `manual_review/dedup_mandatory_clusters.csv` | `1bf8a93a038be10bc099839243ca4cc229951b09cf6623f3c079f94f6b6f1478` | `1bf8a93a038be10bc099839243ca4cc229951b09cf6623f3c079f94f6b6f1478` | `78.806` bytes · `MATCH` |
| `manual_review/dedup_intercluster_review.csv` | `ce4cebc4b4439b63e6d681824161c6bc22324a5ffcee2c714b0b03f938401547` | `ce4cebc4b4439b63e6d681824161c6bc22324a5ffcee2c714b0b03f938401547` | `21.011` bytes · `MATCH` |
| `data/processed/records_v1.jsonl` | `17261c7e9a44295d209d997b5131bb5f7991b8966ec8f96a359740b46d88dce3` | `17261c7e9a44295d209d997b5131bb5f7991b8966ec8f96a359740b46d88dce3` | `MATCH` |
| `data/processed/preprocessing_summary.json` | `410590c0d54ed840357abda281e9959093d506e5c7ec84c5bd17512e052b108b` | `410590c0d54ed840357abda281e9959093d506e5c7ec84c5bd17512e052b108b` | `MATCH` |
| `VOV_10C2_quyet_dinh_rev01.json` *(đọc tại chỗ, không chép vào repo)* | `195645bf7ca60a403642a32124c7fa221f759396475b957204d096a50688af2d` | `195645bf7ca60a403642a32124c7fa221f759396475b957204d096a50688af2d` | `7.539` bytes · `MATCH` |
| Chuỗi quyết định chuẩn hóa (`86` dòng: `pair`, `decision`, `reason` nối bằng dấu gạch đứng, kết thúc LF) | `44840296e89795d23e7cee86666575260e3d20333ade242a78629cdb717ee799` | `44840296e89795d23e7cee86666575260e3d20333ade242a78629cdb717ee799` | `MATCH` |

### 2.2. Xác minh tính nhất quán chéo (`OBSERVED`)

- **Manifest (`33` artifact, không đếm `eda_manifest.json`):** `33/33` khớp `bytes` và `sha256`; `0` đường dẫn trùng lặp; `0` đường dẫn thoát khỏi `artifacts/reports/eda_v1/`.
- **Đối chiếu 4 tệp kiểm soát (`eda_manifest.json`, `eda_summary.json`, `run_metadata.json`, `eda_report.md`):**
  - `run_id = run_20261219T232555Z_180e3037` khớp trên cả `4` tệp có chứa `run_id`.
  - `technical_status = complete` và `review_status = pending_human_review` khớp giữa `eda_manifest.json`, `eda_summary.json` và biểu diễn trong `eda_report.md` *(lưu ý: `run_metadata.json` **không** có hai trường `technical_status` và `review_status` ở cấp top-level)*.
  - `input_fingerprints` khớp tuyệt đối giữa cả `3` tệp JSON (`eda_manifest.json`, `eda_summary.json`, `run_metadata.json`) và các trường tương ứng trình bày trong `eda_report.md`.
  - `is_trial_input = false` khớp theo đúng vị trí thực tế của từng cấu trúc: nằm trong `input_fingerprints.is_trial_input` ở cả `3` tệp JSON, đồng thời có ở cấp top-level của `eda_summary.json`, và hiển thị trong bảng siêu dữ liệu của `eda_report.md`.
- **Xác thực Phase 02 (`verify_published_outputs`):** Gọi đúng chữ ký `verify_published_outputs(summary_path, interim_dir=..., repo_root=..., verify_jsonl_line_counts=True, allow_partial=False)` — xác minh thành công (trả về đối tượng `SummaryReport` hợp lệ, không phát sinh ngoại lệ `ExportError`); đường dẫn `records_v1.jsonl` sau `resolve()` và SHA-256 khớp manifest.
- **Đọc streaming `records_v1.jsonl`:** Đủ `2.611/2.611` bản ghi hợp lệ `ProcessedRecord`, `2.611` `local_key`/`record_id` duy nhất, `2.521` `duplicate_cluster_id` phân biệt. Phân bố `dedup_source_variant`: `original = 2.605`, `edited = 6`, `none = 0`. Không sử dụng trường `preferred` thay cho `dedup_source_variant` và không đọc nhãn chuyên mục cũ (`existing_category`).

---

## 3. Phân bố cụm Phase 02 & Cách đọc Hình 06

Tham chiếu biểu đồ cục bộ (không sao chép ảnh vào Git): [06_dedup_cluster_and_similarity.png](../../artifacts/reports/eda_v1/figures/06_dedup_cluster_and_similarity.png).

### 3.1. Số liệu rút từ bảng tổng hợp (`OBSERVED`)

Từ `tables/dedup_multi_clusters.csv` và `tables/dedup_intercluster_summary.csv`:

- **Ngưỡng kế thừa từ Phase 02:** `lsh_threshold_from_phase02 = 0,75`, `tau_verify_from_phase02 = 0,85`, `shingle_size = 5`, `strip_punctuation_for_near_dedup = True`. Cận dưới Indel của cuộc kiểm toán (`review_lower_bound = 0,75`) là tham số **độc lập** với ngưỡng LSH (**D09**).
- **Cấu trúc `2.521` cụm nguồn:** `2.444` cụm đơn (`size = 1`, `96,95%`) + **`77` cụm nhiều thành viên** (`67` `exact` + `10` `near`, chứa `167` bản ghi = `6,40%`, tổng cộng **`119` cặp nội cụm**):
  - `size = 2`: `70` cụm (`70` cặp)
  - `size = 3`: `5` cụm (`15` cặp)
  - `size = 4`: `1` cụm (`6` cặp)
  - `size = 8`: `1` cụm (`28` cặp)
  - Kiểm tra tổng: `2.444 + 70 + 5 + 1 + 1 = 2.521` cụm; `2.444×1 + 70×2 + 5×3 + 1×4 + 1×8 = 2.611` bản ghi; `70×1 + 5×3 + 1×6 + 1×28 = 119` cặp.
- **Tóm tắt quét liên cụm (`exact_full`, độ phủ `100,00%` trên `2.532` biến thể / `2.521` cụm):**
  - Tổng cặp liên cụm lý thuyết: **`3.204.234`** (`unscanned = 0`).
  - Loại sớm bằng chặn trên độ dài Indel ($2\min(m,n)/(m+n) < 0{,}75$): **`2.556.553`**.
  - Thực tính chi tiết `fuzz.ratio`: **`647.681`** (`20,21%` số cặp lý thuyết).
  - Phát hiện: **`11` cặp** trong dải `[0,75, 0,85)` (`eligible = 11`, `selected = 11`, `outside_sample = 0`) và **`4` cặp** trong dải `>= 0,85` (`eligible = 4`, `selected = 4`, `outside_sample = 0`).
  - Lưu ý: `inter_coverage_ratio = 1,0` (`exact_full`) nghĩa là đã quét đủ mọi cặp biến thể theo nhánh Indel với cận dưới `0,75`, **không** đồng nghĩa recall phát hiện trùng lặp ngữ nghĩa toàn kho đạt `100%`.

### 3.2. Nhận xét trực quan từ Hình 06 (phân biệt với số liệu bảng)

- **Panel trái (thang log):** Phân bố kích thước cụm lệch phải rất mạnh; đa số là cụm đơn (`2.444`), sau đó giảm nhanh qua các cụm cỡ `2`, `3`, `4` và có một ngoại lệ đơn lẻ ở cỡ `8` (cụm `exact`).
- **Panel phải (boxplot `n = 119` cặp nội cụm):** Phần lớn cặp tập trung sát `1,0` (do `67` cụm `exact` chiếm đa số cặp, riêng cụm cỡ `8` đóng góp `28` cặp `1,0`). Phần đuôi phân tán xuống dưới `1,0` thuộc về các cụm `near`, trong đó nhánh **Normalized Indel Similarity** (trên chuỗi `E`) có đúng `1` điểm nằm dưới đường nét đứt `tau_verify = 0,85` (cặp `N64` của cụm nghi chaining). **Không** áp đường ngưỡng `0,85` của Indel sang nhánh **Exact Shingle Jaccard** (trên chuỗi `N`, `k = 5`).

---

## 4. Phạm vi & Kết quả Kiểm toán 86 cặp Human Review

### 4.1. Kiểm định cấu trúc phiếu `VOV_10C2_quyet_dinh_rev01.json` (`OBSERVED`)

- `version = 1`, `run = run_20261219T232555Z_180e3037`, `len(answers) = 86`, `0` khóa JSON lặp (`object_pairs_hook`), `0` mã `pair` trùng, `0` giá trị `null`/`UNSURE`/tổ hợp sai.
- Gán mã bằng `review_order` 2 chữ số của từng CSV (`N01`–`N71` cho nội cụm, `L01`–`L15` cho liên cụm); **không** dùng vị trí JSON hay số dòng vật lý.
- Join `1–1` giữa phiếu và 2 CSV đạt `True`. Đối chiếu từng cặp trong cả 86 cặp với bản ghi gốc `records_v1.jsonl` (cả hai đầu `A`/`B`, chiều, `dedup_source_variant`, `char_len_e`, `exact_text_hash`, `rapidfuzz_indel_ratio`, `exact_shingle_jaccard`, không tự nối, không lặp đảo chiều, `N` cùng cụm, `L` khác cụm): **`0` lỗi**.
- Khớp từng mã với bảng đối chiếu của chủ dự án (`mismatches = []`, `extra_codes = set()`):
  - `N01, N08, N13, N16, N39, N44, N55, N64` (`8` mã): `SAME/EDIT`.
  - `63` mã còn lại trong `N01`–`N71`: `SAME/IDENTICAL`.
  - `L01`–`L09`, `L11`–`L15` (`14` mã): `SAME/EDIT`.
  - `L10` (`1` mã): `PARTIAL/SEGMENT`.

### 4.2. Tổng hợp nội cụm (`N01`–`N71`) & liên cụm (`L01`–`L15`)

| Nhóm kiểm toán | Phạm vi cụm / cặp | `eligible` / `selected` / ngoài mẫu | Kết quả Human Review (`HUMAN-REVIEWED`) |
| --- | --- | --- | --- |
| **Hợp bắt buộc nội cụm** | `1` cỡ 8 + `1` cỡ 4 + `5` cỡ 3 + `10` `near` → khử trùng cấp cụm còn **`14` cụm (`56` cặp)** | `56` / `56` / `0` *(100% cặp nội cụm bắt buộc)* | `56/56` `SAME` (`8` `EDIT`, `48` `IDENTICAL`) |
| **Bổ sung nội cụm (`exact` cỡ 2)** | `15` cặp từ `15` cụm `exact` khác | `15` cặp chọn phân tầng *(còn **`48`** cụm nhiều thành viên ngoài mẫu)* | `15/15` `SAME/IDENTICAL` |
| **Tổng nội cụm (`N01`–`N71`)** | **`29/77`** cụm nhiều thành viên (`56` cùng hash, `15` khác hash) | `71` cặp | **`71/71` `SAME`** (`8` `EDIT`, `63` `IDENTICAL`) |
| **Liên cụm dải `Indel >= 0,85`** | `L04, L05, L07, L13` | `4` / `4` / `0` | **`4/4` `SAME/EDIT`** |
| **Liên cụm dải `[0,75, 0,85)`** | `L01–L03, L06, L08–L12, L14–L15` | `11` / `11` / `0` | **`10` `SAME/EDIT` + `1` `PARTIAL/SEGMENT` (`L10`)** |
| **Tổng toàn bộ (`86` cặp)** | `71` N + `15` L | `86` cặp | **`85` `SAME` + `1` `PARTIAL`** |

### 4.3. Bảng chi tiết an toàn 15 cặp liên cụm (`L01`–`L15`)

Công thức `LCS/min` được tính từ `Indel` **chưa làm tròn** trên đúng chuỗi chuẩn hóa `E` được chấm điểm:

$$\text{UB}_{\text{Indel}}(m, n) = \frac{2\min(m, n)}{m + n}, \qquad \frac{\text{LCS}}{\min(m, n)} = \frac{r \cdot (m + n)}{2\min(m, n)}$$

*(Đây là tỷ lệ dãy con chung giữ thứ tự trên bản ngắn hơn, **không** phải phần trăm đồng nhất ngữ nghĩa; công thức này **không** áp dụng cho `Exact Shingle Jaccard`.)*

| Mã | `len_e_a` | `len_e_b` | `Indel` (`E`) | `Exact Jaccard` (`N`) | `UB_Indel` | `LCS/min` | Dải `Indel` | Quyết định | Xử lý theo D11–D13 |
| :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | --- |
| `L01` | `4.344` | `3.651` | `0,772233` | `0,465964` | `0,913321` | `0,845522` | `[0,75, 0,85)` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| **`L02`** | `1.111` | `729` | `0,792391` | `0,721717` | **`0,792391`** | `1,000000` | `[0,75, 0,85)` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| `L03` | `6.465` | `5.001` | `0,764521` | `0,464508` | `0,872318` | `0,876425` | `[0,75, 0,85)` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| **`L04`** | `6.683` | `7.871` | `0,860519` | `0,698604` | `0,918373` | `0,937004` | `>= 0,85` | `SAME/EDIT` | Nối `split_group_id` (**D11**); ưu tiên **`B`** (**D13**) |
| `L05` | `11.830` | `10.594` | `0,870585` | `0,653829` | `0,944880` | `0,921371` | `>= 0,85` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| `L06` | `762` | `585` | `0,837416` | `0,710824` | `0,868597` | `0,964103` | `[0,75, 0,85)` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| `L07` | `25.811` | `24.985` | `0,888535` | `0,628634` | `0,983739` | `0,903222` | `>= 0,85` | `SAME/EDIT` | Nối `split_group_id` (**D11**), gộp cùng cụm **`N50`** |
| **`L08`** | `103` | `165` | `0,768657` | `0,618750` | **`0,768657`** | `1,000000` | `[0,75, 0,85)` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| **`L09`** | `3.222` | `4.735` | `0,784969` | `0,665537` | **`0,809853`** | `0,969274` | `[0,75, 0,85)` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| **`L10`** | `12.415` | `8.106` | `0,777058` | `0,708943` | `0,790020` | `0,983592` | `[0,75, 0,85)` | **`PARTIAL/SEGMENT`** | **Cùng nhóm chia tập; ưu tiên `A`, giữ `B` truy vết (D12)** |
| `L11` | `1.345` | `1.725` | `0,847557` | `0,698767` | `0,876221` | `0,967286` | `[0,75, 0,85)` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| **`L12`** | `184` | `253` | `0,828375` | `0,762115` | **`0,842105`** | `0,983696` | `[0,75, 0,85)` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| `L13` | `4.373` | `3.396` | `0,863432` | `0,777131` | `0,874244` | `0,987633` | `>= 0,85` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| **`L14`** | `1.524` | `960` | `0,750403` | `0,620221` | **`0,772947`** | `0,970833` | `[0,75, 0,85)` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |
| `L15` | `10.440` | `12.972` | `0,796515` | `0,612652` | `0,891850` | `0,893103` | `[0,75, 0,85)` | `SAME/EDIT` | Nối `split_group_id` (**D11**) |

- **5 cặp `SAME` có chặn trên `UB_Indel < 0,85` (`OBSERVED` / `DERIVED`):** **`L02, L08, L09, L12, L14`** (trong đó `L02` và `L08` đạt `LCS/min = 1,000000`). Do chênh lệch độ dài toán học, ngay cả khi văn bản ngắn nằm trọn hoàn toàn trong văn bản dài, `Indel` vẫn không thể đạt `0,85` trên chính các chuỗi `E` được chấm — vì vậy việc **chỉ hạ ngưỡng sinh ứng viên LSH (khi vẫn giữ ngưỡng xác minh `Indel = 0,85`)** không giải quyết được giới hạn toán học đó (**D09**). Báo cáo không khẳng định mọi phương án hạ ngưỡng Indel đều không thể phát hiện các cặp này.

---

## 5. Phân tích các ngoại lệ & trường hợp trọng yếu

1. **7 cặp `SAME/IDENTICAL` nhưng khác chuỗi chuẩn hóa (`N03, N09, N15, N21, N22, N34, N59`):** Giữ nguyên phán quyết của người duyệt và gắn ghi chú chuẩn: *"cùng nội dung theo người duyệt, khác chuỗi chuẩn hóa"*. Báo cáo **không khẳng định** nguyên nhân khác biệt là do ASR hay biên tập khi chưa điều tra chi tiết.
2. **Cụm nối dây chuyền (`N01, N55, N64`):** Cả 3 mã tạo thành đúng **tam giác `3` bản ghi** trong cùng `1` cụm `near` cỡ `3` (`chaining_suspected = True`):
   - `N01` (`len_e = 28.205 / 27.046`): `Indel = 0,863514`, `Jaccard = 0,708853`, `direct_edge = True` → `SAME/EDIT`.
   - `N55` (`len_e = 27.046 / 28.239`): `Indel = 0,917862`, `Jaccard = 0,799830`, `direct_edge = True` → `SAME/EDIT`.
   - `N64` (`len_e = 28.205 / 28.239`): `Indel = 0,842109`, `Jaccard = 0,676023`, `direct_edge = False` → `SAME/EDIT`.
   - **Kết luận (`D10`):** Tuy cạnh `N64` dưới `0,85` (`0,842109`), cả `3/3` cặp đều là `SAME/EDIT` → không phải chaining sai (false-positive merge) → **giữ nguyên cụm**.
3. **Liên hệ `N58` với Step 10C.1 (`OBSERVED`):** Đối chiếu khóa bản ghi trong RAM xác nhận `N58` (`len_e = 28 / 28`, `SAME/IDENTICAL`) là cặp duy nhất trong toàn bộ `86` cặp giao với `quality_anomaly_review.csv` của Step 10C.1 — tương ứng đúng **dòng CSV `10` và `12`** (`INSUFFICIENT_INFORMATION`). Điều này nhấn mạnh lại nguyên tắc Step 10C.1: **trùng văn bản ≠ đủ thông tin để phân loại chủ đề**.
4. **`L04` (`6.683 / 7.871` ký tự, `SAME/EDIT`, ưu tiên `B`):** Quyết định trong `VOV_10C2_quyet_dinh_rev01.json` đã cập nhật `L04` thành `SAME/EDIT` (bỏ bản cũ `DIFFERENT/UPDATE`). Ưu tiên **`B`** khi cần một đại diện vì phần mở đầu đầy đủ hơn (**D13**); các khác biệt số liệu nếu dùng làm tham chiếu cần kiểm tra lại audio hoặc nguồn biên tập.
5. **`L10` (`12.415 / 8.106` ký tự, `PARTIAL/SEGMENT`, cùng nhóm chia tập, ưu tiên `A`):** Vẫn giữ nhãn **`PARTIAL/SEGMENT`** (không đổi thành `SAME`), bắt buộc hai bên cùng `split_group_id` (**D12**). Ưu tiên **`A`** khi cần một đại diện cho phần nội dung chung vì người duyệt đánh giá bao quát hơn và chất lượng ASR tốt hơn (**không** trình bày nhận xét này như `WER/CER` đã đo với bản chuẩn); giữ **`B`** để truy vết. Lưu ý hai lựa chọn ưu tiên `L04=B` và `L10=A` là quyết định bổ sung **ngoài schema JSON v1**.

---

## 6. Mô phỏng `split_group_id` trong RAM & 6 kiểm tra bất biến

Xây dựng đồ thị Union-Find trên toàn bộ **`2.521`** nút `duplicate_cluster_id` (gồm cả cụm đơn) trước khi lọc chất lượng hoặc chọn đại diện.

### 6.1. Kết quả thực đo 3 kịch bản (`DERIVED`)

| Kịch bản | Liên kết bổ sung | Cụm nguồn liên quan | Bản ghi liên quan | Số nhóm kỳ vọng | Số nhóm thực đo |
| --- | ---: | ---: | ---: | ---: | ---: |
| **1. Gốc** (`duplicate_cluster_id`) | `0` | `0` | `0` | `2.521` | **`2.521`** |
| **2. Chỉ nối `14` `SAME` liên cụm** | `14` | `28` | `29` | `2.507` | **`2.507`** |
| **3. Nối `14` `SAME` + ràng buộc `L10`** | `15` | `30` *(phân biệt)* | `31` | `2.506` | **`2.506`** |

*Giải thích phép trừ:* Đẳng thức `2.521 − 15 = 2.506` chỉ đúng **sau khi** xác minh bằng Union-Find rằng toàn bộ **`30` đầu mút cụm của `15` cạnh đều phân biệt** (`disjoint_30 = True`, không có cạnh nối tạo chu trình hay bắc cầu chồng lên nhau). Số nhóm trước lọc **không** phải số mẫu huấn luyện.

### 6.2. Kết quả 6 kiểm tra bất biến bắt buộc (`DERIVED`)

| # | Kiểm tra | Kỳ vọng | Thực đo | Trạng thái | Ghi chú |
| :-: | --- | --- | --- | :---: | --- |
| **1** | Bao phủ & toàn vẹn cụm nguồn / nội cụm | `2.611` rec đúng 1 lần; `0` cụm tách; `71/71` `N` cùng nhóm | `covered=2.611`, `split_src=0`, `n71_same=True` | **`PASS`** | — |
| **2** | Ràng buộc `14` `SAME` và `L10` | Kịch bản 2: `14` nối, `L10` tách; Kịch bản 3: `15/15` cùng nhóm | `s14_14same=True`, `s14_l10_sep=True`, `s15_15all=True` | **`PASS`** | — |
| **3** | `L07` ↔ cụm `N50` & cô lập ngoài `30` đầu mút | `L07` nối cụm cỡ `2` (`N50`) với `1` cụm đơn thành `3` rec; cụm ngoài giữ nguyên | `l07_sizes=(2, 1)`, `links_n50=True`, `merged_3=True`, `outside_unchanged=True` | **`PASS`** | Xác nhận bắc cầu đúng qua `N50` |
| **4** | Phân bố kích thước nhóm trước lọc | Gốc khớp `{1:2444,2:70,3:5,4:1,8:1}`; cuối khớp `{1:2415,2:83,3:6,4:1,8:1}` | Khớp tuyệt đối cả 2; tổng nhóm `2.506`, tổng có trọng số `2.611` | **`PASS`** | Chi tiết ở Mục 6.3 |
| **5** | Tính bất biến Union-Find (bản sao RAM) | Đảo rec, đảo cạnh, đổi chiều `A/B`, thêm cạnh trùng đều cùng phân hoạch | `rev_rec=True`, `rev_edge=True`, `flip=True`, `dup=True` | **`PASS`** | So bằng tập thành viên, không đổi ưu tiên `A/B` |
| **6** | **Kiểm tra âm cố ý** *(chỉ trong RAM)* | Bộ kiểm tra bắt đúng lỗi bỏ `L10` và lỗi tách thành viên `N50` trong nhóm `L07/N50` | Bỏ `L10` → `['inter_split:L10']`; tách `N50` → `['source_cluster_split', 'intra_split:N50', 'inter_split:L07']` | **`PASS`** | Thử lỗi có chủ đích, không sửa dữ liệu thật |

### 6.3. Phân bố kích thước nhóm trước và sau khi nối (`DERIVED`)

| Kích thước nhóm (số bản ghi/nhóm) | Gốc (`2.521` cụm) | Chỉ `14` `SAME` (`2.507` nhóm) | Cuối: `14` `SAME` + `L10` (`2.506` nhóm) | Chênh lệch (Cuối − Gốc) |
| :---: | ---: | ---: | ---: | ---: |
| `1` | `2.444` | `2.417` | **`2.415`** | `−29` |
| `2` | `70` | `82` | **`83`** | `+13` |
| `3` | `5` | `6` | **`6`** | `+1` *(nhóm `L07 + N50`)* |
| `4` | `1` | `1` | **`1`** | `0` |
| `8` | `1` | `1` | **`1`** | `0` |
| **Tổng nhóm** | **`2.521`** | **`2.507`** | **`2.506`** | **`−15`** |
| **Tổng bản ghi (có trọng số)** | **`2.611`** | **`2.611`** | **`2.611`** | **`0`** |

---

## 7. Đối chiếu các con số cấp cụm & Ý nghĩa cho Step 10C.3 / Phase 05

Bốn con số dưới đây thuộc **bốn phép tính khác nhau** — tuyệt đối không trộn lẫn:

| Con số | Đơn vị / Phép tính | Vai trò |
| ---: | --- | --- |
| **`2.521`** | Cụm nguồn `duplicate_cluster_id` (`OBSERVED`, Phase 02) | Đơn vị diễn giải chính của toàn bộ EDA chính thức (`eda_v1/`) |
| **`2.513`** | Cụm ứng viên dự phóng sau Step 10C.1 (`DERIVED`, `2.521 − 8`) | Dự phóng nếu loại `8` cụm `INSUFFICIENT_INFORMATION` và áp dụng fallback **D05** |
| **`2.512`** | Cụm đã dùng thực tế cho Topic Discovery (`OBSERVED`, Step 10B) | Chạy với `edited_first` + `min_char_length = 50` (`9` cụm bị loại) |
| **`2.506`** | Nhóm `split_group_id` dự kiến trước lọc (`DERIVED`, Step 10C.2) | Dùng chống rò rỉ khi chia tập tại Phase 05 (`14` `SAME` + `L10`) |

- **Liên hệ Step 10C.3:** Step 10C.3 đọc thống kê token trên tập đại diện thực tế của lần chạy EDA hiện tại (`2.521` cụm nguồn). Nếu ở các phase sau thay đổi tập đại diện, phải tính lại số liệu token tương ứng trước khi áp dụng cho tập mới.
- **Bảo toàn trạng thái D05:** Step 10C.2 **không** tự nâng trạng thái chính sách chọn `original`/`edited` (**D05**: `PROPOSED`) của Step 10C.1 và **không** tự thay đại diện của EDA.

---

## 8. Decision Log D09–D13

*(Ánh xạ 5 quyết định kỹ thuật đã được chủ dự án phê duyệt ngày `22/12/2026`, tiếp nối **D01–D08** của Step 10C.1. **D11–D12** là bổ sung được phê duyệt cho hướng chia tập ban đầu của Phase 05; không chỉnh hồi tố các tài liệu thiết kế cũ.)*

| ID | Nội dung quyết định | Chính sách | Kiểm chứng cục bộ | Triển khai Phase 05 |
| :---: | --- | :---: | :---: | :---: |
| **D09** | Giữ ngưỡng LSH `0,75` và ngưỡng xác minh Normalized Indel `0,85` cho phiên bản hiện tại. Cận dưới Indel `0,75` của cuộc kiểm toán là tham số khác với ngưỡng LSH. | `APPROVED` | `VERIFIED` | N/A *(giữ Phase 02)* |
| **D10** | Giữ nguyên kết quả Phase 02 và EDA chính thức. Không chạy lại preprocessing hoặc EDA. Giữ nguyên cụm nối dây chuyền đã duyệt (`N01, N55, N64`). | `APPROVED` | `VERIFIED` | N/A *(giữ bất biến)* |
| **D11** | Phase 05 sử dụng `duplicate_cluster_id` làm nhóm nguồn, bổ sung `split_group_id` bằng cách nối toàn bộ cụm nguồn của `14` cặp `SAME` liên cụm. Không chia tập chỉ bằng `duplicate_cluster_id`. | `APPROVED` | `VERIFIED` *(RAM)* | `PENDING PHASE 05` |
| **D12** | `L10` vẫn là `PARTIAL/SEGMENT`. Bắt buộc hai bên cùng nhóm chia tập. Ưu tiên `A` khi cần một đại diện cho nội dung chung, giữ `B` để truy vết. Không đổi `L10` thành `SAME`. | `APPROVED` | `VERIFIED` *(RAM)* | `PENDING PHASE 05` |
| **D13** | Khi cần một đại diện, xét lần lượt: (1) điều kiện sử dụng theo tác vụ, (2) độ đầy đủ nội dung cốt lõi, (3) độ tin cậy thông tin và ASR, (4) ít nhiễu/lặp/nội dung thừa, (5) độ dài nếu chất lượng tương đương; dùng quy tắc cố định phá hòa. `L04` là `SAME/EDIT`, ưu tiên `B`; giữ cả hai nguồn. | `APPROVED` | `VERIFIED` *(đối chiếu `L04=B`, `L10=A`)* | `PENDING PHASE 05` |

> **Làm rõ phạm vi `VERIFIED` của D13 & quy tắc nhóm chia tập:**
> - Trạng thái `VERIFIED` ở **D13** chỉ xác nhận việc đối chiếu hai lựa chọn đại diện bổ sung của chủ dự án (`L04=B` và `L10=A`, là xác nhận bổ sung nằm ngoài schema JSON Human Review v1) với dữ liệu cục bộ — **không** diễn giải rằng chính sách chọn đại diện tự động 5 bước đã được triển khai hoặc kiểm thử trên toàn bộ corpus.
> - Một `split_group_id` có thể chứa nhiều mẫu có giá trị riêng. Quy tắc *cùng tập* **không** đồng nghĩa xóa bản ghi, gán chung nhãn chủ đề hay bắt buộc chọn một mẫu duy nhất.

---

## 9. Đặc tả bàn giao sang Phase 05

### 9.1. Khối đặc tả JSON hợp lệ (chỉ dùng mã & fingerprint công khai an toàn)

```json
{
  "spec_version": "1.0.0",
  "run_id": "run_20261219T232555Z_180e3037",
  "eda_manifest_sha256": "f7821279220ee745b38e5f55da14491622457db891cf57c4e006fdf441bfb0ab",
  "processed_records_sha256": "17261c7e9a44295d209d997b5131bb5f7991b8966ec8f96a359740b46d88dce3",
  "intercluster_review_csv_sha256": "ce4cebc4b4439b63e6d681824161c6bc22324a5ffcee2c714b0b03f938401547",
  "review_decisions_json_sha256": "195645bf7ca60a403642a32124c7fa221f759396475b957204d096a50688af2d",
  "canonical_decisions_sha256": "44840296e89795d23e7cee86666575260e3d20333ade242a78629cdb717ee799",
  "intercluster_same_pairs": [
    "L01",
    "L02",
    "L03",
    "L04",
    "L05",
    "L06",
    "L07",
    "L08",
    "L09",
    "L11",
    "L12",
    "L13",
    "L14",
    "L15"
  ],
  "intercluster_partial_co_split_pairs": [
    "L10"
  ],
  "preferred_representatives": {
    "L04": "B",
    "L10": "A"
  },
  "expected_pre_filter_counts": {
    "total_records": 2611,
    "source_clusters": 2521,
    "same_only_groups": 2507,
    "split_groups": 2506
  }
}
```

### 9.2. Tiêu chí kiểm chứng & Giao thức chống rò rỉ dữ liệu (`PROPOSED` / Ràng buộc tương lai Phase 05–08)

#### 9.2.1. Tiêu chí kiểm chứng khóa phiên & ràng buộc nhóm khi triển khai Phase 05

1. Đối chiếu đúng `run_id` và toàn bộ `5` SHA-256 trước khi ánh xạ mã `Lxx` với `review_order` của `manual_review/dedup_intercluster_review.csv`. Nếu đổi phiên dữ liệu hoặc snapshot CSV, **không** áp mã `L` theo vị trí — phải đối chiếu lại.
2. Thực hiện kiểm tra thỏa đủ cả `15/15` ràng buộc liên cụm (`14` `SAME` + `L10`) và toàn bộ `71/71` cặp nội cụm.
3. Kiểm tra giao tập `split_group_id` giữa từng cặp `(Train, Val)`, `(Train, Test)` và `(Val, Test)` bằng rỗng (`∅`).

#### 9.2.2. Giao thức sử dụng phân vùng & Group-aware Leakage Prevention *(đối chiếu `research/roadmap.md` Phase 05–08)*

- **`Gold Train`:**
  - Được sử dụng để huấn luyện mô hình.
  - Được sử dụng để xây dựng ví dụ few-shot.
  - Được sử dụng để phát triển prompt và phương pháp.
- **`Gold Validation`:**
  - Được sử dụng để benchmark Teacher LLM trong giai đoạn phát triển (Phase 06).
  - Được sử dụng để đánh giá, so sánh và lựa chọn prompt.
  - Được sử dụng để lựa chọn hyperparameter, checkpoint và chiến lược chunking.
  - Được sử dụng để thực hiện model selection.
  - **Không** sử dụng bản ghi Validation làm ví dụ few-shot trong chính quá trình đánh giá Validation.
  - **Không** sử dụng làm dữ liệu huấn luyện hoặc `Silver Train` trong giao thức đánh giá hiện tại.
  - **Không** báo cáo kết quả sau nhiều vòng lựa chọn trên Validation như đánh giá cuối cùng độc lập.
- **`Gold Test`:**
  - Giữ kín dành cho đánh giá cuối cùng (Phase 08).
  - **Không** dùng để lựa chọn model, prompt, checkpoint, hyperparameter hoặc chiến lược chunking.
  - **Không** dùng để huấn luyện, pseudo-label tạo `Silver Train` hoặc xây dựng ví dụ few-shot.
  - Chỉ đánh giá sau khi đã cố định quy trình và cấu hình thí nghiệm tương ứng.
- **Group-aware leakage prevention:**
  - Các bản ghi có cùng `split_group_id` phải nằm cùng tập.
  - Mọi chunk và mẫu dẫn xuất phải kế thừa `split_group_id` của nguồn (chia theo nhóm **trước** khi sinh mẫu dẫn xuất hoặc tách chunk).
  - **Không** được phép để thành viên cùng nhóm xuất hiện đồng thời trong `Train` và `Validation`/`Test`.
  - Mẫu lấy từ `Unlabeled Pool` để tạo `Silver Train` phải được kiểm tra không giao nhóm với `Gold Val` và `Gold Test`.
  - **Không** dùng nội dung thuộc cùng nhóm với mẫu đánh giá làm ví dụ few-shot.
  - Kiểm tra giao nhóm giữa các tập phải bằng rỗng (`∅`).

*Lưu ý phạm vi:* Mục này chỉ làm rõ giao thức nghiên cứu cho các Phase 05–08; không triển khai mã nguồn và không tự quyết định thêm mô hình, tỷ lệ chia tập hay hyperparameter.

---

## 10. Giới hạn, Rủi ro còn tồn tại & Vệ sinh Notebook

- **Không tuyên bố quá mức:**
  - Không kết luận precision `100%` toàn kho hay suy ra recall từ `14/15` cặp liên cụm.
  - Chưa đủ bằng chứng quy nguyên nhân bỏ sót của `4` cặp `>= 0,85` cho MinHash/LSH.
  - Không khẳng định **chỉ hạ ngưỡng LSH** sẽ khắc phục toàn bộ cặp trùng khi vẫn giữ ngưỡng xác minh `Indel = 0,85` (bằng chứng: `5` cặp `SAME` `L02, L08, L09, L12, L14` có `UB_Indel < 0,85`). Đồng thời không khẳng định mọi phương án hạ ngưỡng Indel đều không thể phát hiện các cặp này; tuy nhiên phiên bản hiện tại giữ `Indel = 0,85` theo quyết định **D09**.
  - Không tuyên bố toàn bộ corpus đã hết hoàn toàn rò rỉ dữ liệu.
- **Rủi ro còn lại cần theo dõi:**
  - `48/77` cụm nhiều thành viên (`exact` cỡ `2`) nằm ngoài mẫu thủ công `N`.
  - Các cặp tương đồng có `Indel < 0,75` nằm ngoài phạm vi kiểm toán liên cụm hiện tại.
  - Nội dung ngắn lặp mẫu theo khuôn thức phát thanh (ví dụ tương tự `N58`).
  - Khi bổ sung dữ liệu mới trong tương lai phải chạy lại kiểm tra khử trùng lặp và cập nhật `split_group_id`.
- **Kiểm tra tĩnh vệ sinh notebook (không thực thi lại notebook):**
  - `pytest tests/analysis/test_notebook_hygiene.py -k "not execute" -q -rs`: **`35 passed, 1 deselected`**.
  - Đọc JSON trực tiếp trong RAM cả 4 notebook (`01`–`04`): `outputs` trống (`0` non-empty), `execution_count = null` (`0` non-null), `attachments = 0`. *(Ghi chú: quét regex `[A-Za-z]:[\\/]` thô trên JSON thô trả `True` do biểu thức mẫu/kiểm tra chuỗi đường dẫn hợp pháp trong cell mã kiểm soát, không phải đường dẫn máy cá nhân — đã xác minh qua `test_notebook_hygiene.py` pass `35/35`).*

---

## 11. Checklist Nghiệm thu Gate 2 & Hành động tiếp theo

| Hạng mục | Trạng thái | Ghi chú |
| --- | :---: | --- |
| **Nguồn & 33 artifact SHA-256** | `PASS` | Khớp 100% với `eda_manifest.json` |
| **Kiểm toán 86/86 cặp Human Review** | `PASS` | `CANON_DECISIONS_SHA256` khớp; `0` lỗi đối chiếu JSONL |
| **Mô phỏng `split_group_id` & 6 bất biến** | `PASS` | `2.521 → 2.507 → 2.506`; cả 2 phép thử âm phát hiện đúng lỗi |
| **Vệ sinh tĩnh 4 notebook** | `PASS` | `35 passed, 1 deselected`; không thực thi lại notebook |
| **Decision Gate 2** | **`APPROVED với ràng buộc bắt buộc tại Phase 05`** | Phê duyệt chủ dự án `22/12/2026` |
| **Step 10C.2** | **`COMPLETED`** | Chờ người dùng & Tech Lead nghiệm thu file bàn giao |
| **Ready for Step 10C.3** | **`YES`** | Không tự chuyển bước trong phiên này |
| **Gate 1** | `N/A — excluded_by_project_scope` | Không khảo sát nhãn cũ |
| **Gate 3 / Gate 4** | `PENDING` / `PENDING` | Chờ Step 10C.3 và Step 10C.5 |
| **Phase 03 Overall / Taxonomy Frozen** | `IN PROGRESS` / `FALSE` | — |
| **`manifest.review_status`** | `pending_human_review` | Không thay đổi artifact gốc |

**Hành động tiếp theo:** Dừng chờ chủ dự án và Tech Lead nghiệm thu tài liệu này (`step_10c2_deduplication_review.md`) cùng cập nhật `EXP-2026-004` trong `research/experiment_log.md`. Khi được phê duyệt, chuyển sang **Step 10C.3 — Token Analysis & Chunking (Decision Gate 3)**.
