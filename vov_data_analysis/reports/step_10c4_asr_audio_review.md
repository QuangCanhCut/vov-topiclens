# Phase 03 — Step 10C.4: Rà soát Độ lệch ASR, Chất lượng Audio & Kết quả Human Review

*ASR Divergence Proxy Analysis, Audio Metadata Quality, 94-Sample Human Review (Rev01) & Local Full-Text Cross-Check*

---

| Thuộc tính | Giá trị |
| --- | --- |
| **Dự án** | VOV-TopicLens |
| **Giai đoạn / Bước** | Phase 03 (`vov_data_analysis`) — Step 10C.4 *(bước rà soát độc lập `RQ5` & chất lượng audio; **không** tạo Decision Gate mới)* |
| **Ngày chạy EDA chính thức (Step 10B)** | `20/12/2026` *(giờ Việt Nam; UTC `2026-12-19T23:25:55.734017+00:00` → `2026-12-19T23:45:36.227293+00:00`)* |
| **Ngày lập phiếu Rev01 & đối chiếu cục bộ** | `28/12/2026` *(Revision 01 hiệu chỉnh số học, phương pháp & Decision Log cùng ngày)* |
| **Run ID** | `run_20261219T232555Z_180e3037` |
| **Schema / Pipeline / Seed** | `eda_schema_version = 1.1.0` · `eda_pipeline_version = 0.1.0` · `seed = 42` |
| **Git Baseline lúc chạy Official EDA (`20/12/2026`)** | `feat/phase-03-data-analysis` @ `dcf3f53` *(theo `run_metadata.json`; theo `research/experiment_log.md`, tại thời điểm chạy working tree còn có `Hotfix Revision 01` chưa commit trên `vov_data_analysis/report.py` và `tests/analysis/test_visualization_and_report.py`, do đó `dcf3f53` không tự nó đại diện đầy đủ cho toàn bộ trạng thái mã nguồn lượt chạy)* |
| **Git Baseline lúc rà soát & lập báo cáo (`28/12/2026`)** | `feat/phase-03-data-analysis` @ `af4703ffafbf0b711644b718decfb2a1d0937085` |
| **Trạng thái Step 10C.4** | **`Hoàn tất rà soát & kiểm chứng — đủ điều kiện trình chủ dự án và Tech Lead nghiệm thu`** *(không tự phê duyệt thay chủ dự án)* |
| **Trạng thái Decision Gates & Phase 03** | `Gate 1 = N/A` · `Gate 2 = APPROVED (ràng buộc Phase 05)` · `Gate 3 = APPROVED (phạm vi token/chunking)` · `Gate 4 = PENDING` · `Phase 03 = IN PROGRESS` · `Taxonomy Frozen = FALSE` |

> **Quy ước gắn nhãn nguồn bằng chứng:**
> - `[OBSERVED — EDA]`: Số liệu đọc trực tiếp từ bộ artifact EDA chính thức `artifacts/reports/eda_v1/`.
> - `[DERIVED — LOCAL RAM]`: Phép tính số học và cấu trúc tất định thực hiện cục bộ trong RAM trên `data/processed/records_v1.jsonl` (tuyệt đối **không** đưa nội dung thô ra dịch vụ AI ngoài).
> - `[HUMAN REVIEW — ROUND 1]`: Số đếm vòng đầu được **tái dựng** bằng cách đảo ngược `12` mục trong `review_revision.changes` (tệp JSON vòng đầu gốc **không** được mở kiểm tra trực tiếp).
> - `[AI-ASSISTED REVIEW — REV01]`: `12` điều chỉnh vòng hai có hỗ trợ AI trong `VOV_10C4_review_rev01.json` (giữ nguyên toàn bộ `evidence` và `action` của người duyệt; **không** gán các điều chỉnh này cho người nghe).
> - `[USER CLARIFICATION / CONFIRMED]`: Bối cảnh nghe trực tiếp và quyết định chính sách do chủ dự án xác nhận ngày `28/12/2026`.
> - `[PROPOSED — PENDING APPROVAL]`: Đề xuất kỹ thuật/thí nghiệm cho các giai đoạn sau, **chưa** được phê duyệt chính thức.

---

## 1. Tóm tắt Điều hành (Executive Summary)

Báo cáo này tổng hợp kết quả kiểm chứng độc lập nhánh sai lệch transcript `original` ↔ `edited` (`asr_analysis`, phục vụ `RQ5`), chất lượng metadata/tương quan audio (`audio_stats`), kết quả rà soát `94` mẫu trong phiếu `VOV_10C4_review_rev01.json` (`80 S` + `14 A`), đối chiếu cấu trúc toàn văn cục bộ trong RAM và **Decision Log D20–D26**.

- **Kết luận trình nghiệm thu:** Toàn bộ fingerprint, ánh xạ mẫu `S01–S80` / `A01–A14`, số liệu tần số, phân tích độ nhạy `S17`, hai biểu đồ (Hình 05 & Hình 07) và đối chiếu cấu trúc toàn văn các ca trọng tâm đều khớp và minh bạch. **Step 10C.4 không tạo Decision Gate mới** và **đủ điều kiện trình chủ dự án cùng Tech Lead nghiệm thu**. Các ca `UNKNOWN` (`S09, S12, S39, S75`) được giữ nguyên làm giới hạn đã biết và tách khỏi các phép đánh giá đòi hỏi chủ đề tương đương theo cặp.
- **Các điểm phát hiện quan trọng nhất:**
  1. **Xác nhận duy nhất `S17` gây cực đại đồng thời:** `[DERIVED — LOCAL RAM]` `S17` trùng khớp duy nhất với trường hợp `C05` của Step 10C.1 (dòng CSV 6: `29.205` ký tự `Original` vs `1` ký tự `Edited`, `non_vn_E = 1,0`) và **đồng thời giữ giá trị cực đại** của `CER proxy = 29.205`, `WER proxy = 6.735` và `O/E = 29.205` — khép lại điểm chờ xác minh từ Step 10C.1. Khi tách riêng `S17` (`N = 2.562`), trung bình `CER proxy` giảm từ **`1.141,89%` xuống `2,41%`**, `WER proxy` từ **`266,32%` xuống `3,54%`**, và `O/E` từ **`12,4056` xuống `1,0111`**.
  2. **Tổng hợp 94 mẫu sau Rev01 (`[AI-ASSISTED REVIEW — REV01]` / `[USER CLARIFICATION / CONFIRMED]`):** `80 S` gồm `MIX 52, SAME 15, EDIT 11, LEX 1, BAD_REF 1`; tác động `LOW 75 (93,75%), HIGH 1 (S17), UNKNOWN 4 (S09, S12, S39, S75)`; bằng chứng `EXCERPT 51, FULL 22, SOUND_PART 4, SOUND_FULL 3`; hành động ưu tiên `ORIGINAL 78, EDITED 2 (S35, S55)`. Riêng `14 A` thống kê tách biệt: `14/14 CUT / SOUND_PART / LOW / ORIGINAL`.
  3. **Phát hiện cấu trúc toàn văn cục bộ (`[DERIVED — LOCAL RAM]`):**
     - `S74` giống hệt **`100%`** trên toàn bộ `26.741` ký tự (`CER = 0,0`, `WER = 0,0`).
     - `S54` (`28.034` vs `28.034` ký tự) có cùng số lần xuất hiện của từng ký tự (**`Counter(O) == Counter(E)`**, không tự nó chứng minh cơ chế biên tập hay tương đương ngữ nghĩa); bằng chứng vị trí từ `Indel.opcodes` ghi nhận `3` khối khớp lớn (`3.507w`, `1.518w`, `874w`) cùng dịch chuyển/đảo vị trí khối (`O[5176:5443]` `267w` xóa và `E[2:150]` `148w` + các đoạn giữa chèn) khiến trích đoạn `1,4%` đầu trông khác nhau.
     - `S12, S39, S75` (3 ca `UNKNOWN`) có `cont_short` cao (`99,20%–100,00%`) và mức giảm độ dài tương đối `(O - E)/O` lần lượt là `58,84%`, `62,67%`, `86,20%`: trong đó **`S12`** được chứng minh là **chuỗi con đuôi liên tiếp chính xác** (`o_raw.find(e_raw) = 2.943`), còn **`S39`** (`2` khối lớn, `O_span = [62,7%..100,0%]`) và **`S75`** (`4` khối lớn, `O_span = [69,6%..99,8%]`) **không** phải một substring liên tiếp duy nhất. Không đồng nhất mức giảm độ dài với tỷ lệ phần đầu bị cắt.
     - `S09` (ca `UNKNOWN` thứ tư) có **mức độ khác biệt cấu trúc lớn nhất trong nhóm `UNKNOWN`** (`0` khối khớp liên tiếp `>= 30` ký tự, `cont_short = 17,9%`, `max_blk = 25` ký tự), nên có **mức ưu tiên kiểm chứng ngữ nghĩa cao nhất**.
     - `S55` (`O/E = 0,4875`, `action = EDITED`) có **`44,6%`** (`322/722` ký tự) phần sau của `Edited` nằm ngoài trích đoạn `400` ký tự đã xem (`ex_cov_E = 55,4%`) — không được mặc định bản dài hơn tốt hơn.
  4. **Audio dài & thưa (`A01–A14`):** Cả `14/14` bản ghi có `original == edited` (`CER = 0,0`, `O/E = 1,0`) trong snapshot Phase 02. `A14` kích hoạt cờ qua ngưỡng `WPM` (`80,71 < 82,28`), không phải `CPS` (`5,76 > 5,71`). `A12` gắn cờ `high_non_vn_ratio` (`0,1556`, `4.576` ký tự). Chủ dự án xác nhận giữ ưu tiên `Original` cho cả `14` ca dựa trên quan sát nghe trực tiếp nhiều cuộc họp/hội nghị có tiếng ồn hoặc tiếng nước ngoài.
- **Phân biệt rõ 3 lớp trạng thái (không ghi đè lẫn nhau):**
  1. *Trạng thái bất biến của bộ artifact EDA gốc:* `technical_status = complete`, `review_status = pending_human_review`.
  2. *Trạng thái nghiệm thu Decision Gates:* `Gate 1 = N/A (excluded_by_project_scope)` · `Gate 2 = APPROVED với ràng buộc bắt buộc tại Phase 05` · `Gate 3 = APPROVED trong phạm vi chiến lược token và chunking (2 mục OPEN của D18b theo dõi tại Phase 06)` · `Gate 4 = PENDING` · `Phase 03 = IN PROGRESS` · `Taxonomy Frozen = FALSE`.
  3. *Trạng thái triển khai mã nguồn các giai đoạn sau:* Phase 05–08 chưa được triển khai; chưa chạy `ffprobe`, chưa huấn luyện hay suy luận mô hình.
- **Giới hạn xác minh ngữ nghĩa bắt buộc nêu rõ:** Văn bản transcript VOV thô **không** được truyền vào ngữ cảnh dịch vụ AI ngoài môi trường nội bộ. Do đó, mọi kết quả đối chiếu toàn văn trong phiên này là **bằng chứng cấu trúc và định lượng cục bộ trong RAM** (tỷ lệ chứa nguyên văn, khối khớp liên tiếp, phân bố độ phủ theo tứ phân vị, tập ký tự và chỉ số `pair_*`), **không** phải lượt đọc hiểu ngữ nghĩa mới bởi con người hay LLM nội bộ, và AI **không** nghe trực tiếp tệp audio.

---

## 2. Nguồn Dữ liệu, Toàn vẹn Artifact & Quy ước Ghép Mẫu

### 2.1. Kiểm chứng toàn vẹn các tệp nguồn `[OBSERVED — EDA]`

| Nguồn / Artifact (tương đối trong repo hoặc phiếu đính kèm) | Số dòng / Kích thước | SHA-256 | Kết quả |
| --- | ---: | --- | --- |
| `artifacts/reports/eda_v1/eda_manifest.json` | `33/33` artifact | `f7821279220ee745b38e5f55da14491622457db891cf57c4e006fdf441bfb0ab` | **MATCH** (`run_id` khớp, đường dẫn an toàn, không trùng) |
| `data/processed/records_v1.jsonl` | `2.611` bản ghi | `17261c7e9a44295d209d997b5131bb5f7991b8966ec8f96a359740b46d88dce3` | **MATCH** |
| `artifacts/reports/eda_v1/manual_review/asr_divergence_samples.csv` | `80` mẫu (`76.098` bytes) | `ba8d53fa2110372e0017fb36e01f3a662e85f1f6b7cd655ae289f323a29dd6fa` | **MATCH** (`= rev01.sig`) |
| `VOV_10C4_review_rev01.json` *(phiếu đính kèm, **không** lưu Git)* | `94` mẫu (`17.647` bytes) | `df27f6197162724b09eaae0a62f36ae8f86c3c28b46ec46a5152491dc15808c7` | **MATCH** (`run = run_20261219T232555Z_180e3037`) |
| `artifacts/reports/eda_v1/tables/audio_summary.csv` | `2.611` dòng (`399.463` bytes) | `f27ae6f8678e6716c23984968556669b55a84c6548e5d066bd16ecaef4c97e15` | **MATCH** |
| `artifacts/reports/eda_v1/tables/audio_correlations.csv` | `4` dòng (`288` bytes) | `3dc0711cfca63208afe75565bf596d92c214fd96e5d6b3c86c08424eb5078d77` | **MATCH** |
| `artifacts/reports/eda_v1/tables/asr_divergence_summary.csv` | `18` dòng (`2.318` bytes) | `ffd875c5e2f3e842eeffadd57456d13b8e61d54cdb18ba59f9265a10f2b93111` | **MATCH** |
| `artifacts/reports/eda_v1/tables/asr_template_patterns.csv` | `0` dòng (`90` bytes) | `2b46289dc9615cb4bbc9087e9e7495d36e2c388145b895b2ea09c2ae2f44d562` | **MATCH** |
| `artifacts/reports/eda_v1/figures/05_audio_duration_and_correlation.png` | `401.051` bytes | `12b04861d0b299d1d23d00adb7b6c86e4c7b7448b1dc62909be8c0d472f8545c` | **MATCH** |
| `artifacts/reports/eda_v1/figures/07_asr_divergence_distribution.png` | `265.371` bytes | `ced403bf46f8cfab76bdbdd0f71beb592f130cfabe3b5011b37f794cb3498013` | **MATCH** |

*(Ghi chú: metadata `review_revision.source_json_sha256` trong phiếu Rev01 ghi `e0a5d826e7779b578ee7d954e121a61ef1b37f8c9b56ebb8260f04aba87a764f`; tệp phiếu vòng đầu gốc **không** được mở kiểm tra trực tiếp trong phiên này.)*

### 2.2. Quy ước ghép `row_no`, `S01–S80` và `A01–A14`
Đối chiếu trực tiếp mã nguồn `vov_data_analysis/asr_analysis.py` và `vov_data_analysis/audio_stats.py`:
- **`row_no` (`1..2611`):** Sắp toàn bộ `2.611` bản ghi trong `data/processed/records_v1.jsonl` theo khóa `record_id` tăng dần **trước khi lọc**, sau đó đánh số từ `1` (**không** sử dụng số dòng vật lý của tệp JSONL).
- **Nhóm transcript `S01–S80`:** Ghép theo `sample_no` (`1..80`) trong `manual_review/asr_divergence_samples.csv`, ánh xạ sang `row_no` → đúng `80` bản ghi duy nhất (`80` cụm duy nhất).
- **Nhóm audio dài & thưa `A01–A14`:** Lọc `tables/audio_summary.csv` với `long_sparse_review = True`, sắp theo `chars_per_second` số thực tăng dần → đúng `14` bản ghi duy nhất (`14` cụm duy nhất).
- **Kiểm tra tách rời:** `|S ∩ A| = 0` (hai tập hoàn toàn không giao nhau).

---

## 3. Thiết kế Lấy mẫu Phân tầng & So sánh Vòng 1 vs. Revision 01

### 3.1. Cơ chế rút mẫu (`random_seed = 42`, `per_stratum = 15`, `max_excerpt = 400` ký tự) `[OBSERVED — EDA]`
- Rút ngẫu nhiên không hoàn lại tối đa `15` cặp cho mỗi tầng trong `5` tầng `CER proxy` (`[0, 2%)`, `[2%, 10%)`, `[10%, 25%)`, `[25%, 50%)`, `>= 50%`) → `75` lượt rút.
- Bổ sung toàn bộ **`10` cặp tỷ số `O/E` cực đoan** (`< 0,5`: `1` cặp là `S55`; `> 2,0`: `9` cặp là `S02, S12, S17, S31, S39, S59, S66, S71, S75`).
- Phần giao giữa `75` lượt rút tầng CER và `10` ca cực đoan là **`5` cặp** → hợp duy nhất **`80` cặp (`S01–S80`)**: `[0, 2%): 15`, `[2%, 10%): 15`, `[10%, 25%): 15`, `[25%, 50%): 15`, `>= 50%: 20`.
- **Cảnh báo lấy mẫu phân tầng:** Nhóm `CER >= 50%` chiếm **`20/80` (`25,00%`) trong mẫu** nhưng chỉ chiếm **`26/2.563` (`1,01%`) trong toàn kho**. Do đó, tỷ lệ `75/80 = 93,75%` nhận định `LOW` sau Rev01 **chỉ phản ánh mẫu phân tầng**, tuyệt đối **không** được suy diễn thành tỷ lệ chính xác hay bảo toàn chủ đề của toàn bộ corpus, và **không** cộng `14` ca `A` vào mẫu số cặp transcript.

### 3.2. Bảng tần số Vòng 1 (tái dựng) so với Revision 01

*(Tất cả `94` mục đều hợp lệ về schema: `kind`, `evidence`, `impact`, `action`. Tần số vòng đầu được tái dựng bằng cách đảo ngược `12` mục trong `review_revision.changes`; không tuyên bố đã kiểm tra file vòng đầu gốc.)*

| Nhóm | Trường | Vòng 1 (tái dựng) `[HUMAN REVIEW — ROUND 1]` | Revision 01 `[AI-ASSISTED REVIEW — REV01]` / Ghi chú |
| --- | --- | --- | --- |
| **`S` (`n = 80`)** | `kind` | `MIX: 47`, `SAME: 18`, `EDIT: 11`, `LEX: 2`, `STYLE: 1`, `BAD_REF: 1` | **`MIX: 52`, `SAME: 15`, `EDIT: 11`, `LEX: 1`, `BAD_REF: 1`** |
| **`S` (`n = 80`)** | `impact` | `LOW: 80` | **`LOW: 75` (`93,75%`), `HIGH: 1` (`S17`), `UNKNOWN: 4` (`S09, S12, S39, S75`)** |
| **`S` (`n = 80`)** | `evidence` *(giữ nguyên)* | `EXCERPT: 51`, `FULL: 22`, `SOUND_PART: 4`, `SOUND_FULL: 3` | **`EXCERPT: 51`, `FULL: 22`, `SOUND_PART: 4`, `SOUND_FULL: 3`** *(không tự nâng mức)* |
| **`S` (`n = 80`)** | `action` *(giữ nguyên)* | `ORIGINAL: 78`, `EDITED: 2` (`S35, S55`) | **`ORIGINAL: 78`, `EDITED: 2` (`S35, S55`)** |
| **`A` (`n = 14`)** | `kind / evidence / impact / action` | `CUT: 14 / SOUND_PART: 14 / LOW: 14 / ORIGINAL: 14` | **`CUT: 14 / SOUND_PART: 14 / LOW: 14 / ORIGINAL: 14`** *(thống kê tách biệt)* |

- **Danh sách `12` thay đổi do AI hỗ trợ ở vòng hai (`review_revision.changes`):**
  - `kind` (`7` ca): `S11` (`STYLE → MIX`), `S32, S49, S58, S61` (`SAME → MIX`), `S54` (`LEX → MIX`), `S74` (`MIX → SAME`, trong phạm vi trích đoạn).
  - `impact` (`5` ca): `S17` (`LOW → HIGH`), `S09, S12, S39, S75` (`LOW → UNKNOWN`).
  - *`5` ca rà lại nhưng giữ nguyên (`rechecked_unchanged`):* `S31, S55, S59, S66, S71`.
  - *(Kiểm tra tổng: `7` ca đổi `kind` + `5` ca đổi `impact` = `12` ca; `12 + 5 = 17` ca rà lại vòng hai.)*
- **Diễn giải đúng mã `ORIGINAL`:** Theo xác nhận của chủ dự án, `ORIGINAL` là **ưu tiên đầu vào mô phỏng môi trường triển khai**, **không** suy ra toàn bộ bản `Edited` đều sai. Trạng thái hợp lệ của tham chiếu được quản lý riêng; hiện chỉ **`S17`** được xác nhận là **`BAD_REF`**.

---

## 4. Phân tích Toàn kho Cặp Transcript (`2.563` cặp) & Độ nhạy `S17`

### 4.1. Phân bố 5 tầng `CER proxy` (cấp bản ghi, kèm tham chiếu số cụm) `[OBSERVED — EDA]` / `[DERIVED — LOCAL RAM]`

Trong toàn kho có **`2.563` cặp `has_paired_transcripts = True`** (tương ứng `2.473` cụm duy nhất): **`2.153` cặp giống hệt nguyên văn (`84,00%`)**, **`410` cặp khác nhau** (`409` cụm), và còn **`409` cặp khác nhau khi tách `S17`** (`408` cụm). Số liệu bảng dưới tính theo **bản ghi** (chưa quy đổi thành số cụm độc lập).

| Tầng `CER proxy` (`cer_severity_bins = [0, 0.02, 0.1, 0.25, 0.5]`) | Toàn kho (`N = 2.563`) | Tỷ lệ / `2.563` | Nhóm khác nhau loại `S17` (`N = 409`) | Tỷ lệ / `409` | Giao cực đoan `O/E` | Số mẫu trong `80 S` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean_or_near_exact` `[0, 2%)` | `2.228` | `86,93%` | `75` | `18,34%` | `0` | `15` |
| `minor_asr_or_edits` `[2%, 10%)` | `211` | `8,23%` | `211` | `51,59%` | `0` | `15` |
| `moderate_divergence` `[10%, 25%)` | `78` | `3,04%` | `78` | `19,07%` | `0` | `15` |
| `heavy_divergence` `[25%, 50%)` | `20` | `0,78%` | `20` | `4,89%` | `0` | `15` |
| `extreme_or_rewrite` `>= 50%` | `26` | `1,01%` | `25` | `6,11%` | `10` | `20` |
| **Tổng** | **`2.563`** | **`100,00%`** | **`409`** | **`100,00%`** | **`10`** | **`80`** |

*(Ghi chú: Trong `409` cặp khác nhau loại `S17`, có **`123/409` (`30,07%`)** nằm ở mức `CER proxy >= 10%`.)*

### 4.2. Xác minh `S17 = C05` và Phân tích độ nhạy theo 3 mẫu số `[DERIVED — LOCAL RAM]`

Đối chiếu trực tiếp `data/processed/records_v1.jsonl` và `manual_review/quality_anomaly_review.csv` (dòng CSV 6 của Step 10C.1):
- Chỉ có **duy nhất `1` bản ghi** có độ dài `(29.205, 1)` ký tự, trùng chính xác với **`S17`** (và `C05` của Step 10C.1).
- Bản ghi `S17` **đồng thời đạt cực đại** trên cả 3 chỉ số (`checkInfo.same_maximum = true` đã xác minh độc lập): **`pair_cer_proxy = 29.205,0`**, **`pair_wer_proxy = 6.735,0`**, **`pair_length_ratio = 29.205,0`**, `non_vietnamese_char_ratio_edited = 1,0`, `word_repetition_ratio_edited = None`.

| Chỉ số (tỷ số gốc, **không** cắt về `1`) | `N = 2.563` (gốc toàn kho) | `N = 2.562` (tách `S17`) | `N = 409` (chỉ cặp khác, tách `S17`) | Khớp `checkInfo.without_S17` |
| --- | ---: | ---: | ---: | --- |
| **`pair_cer_proxy` (mean)** | `11,41891805` (**`1.141,89%`**) | `0,02407766` (**`2,41%`**) | `0,15082385` (**`15,08%`**) | `0.02407766` (**MATCH**) |
| **`pair_wer_proxy` (mean)** | `2,66319633` (**`266,32%`**) | `0,03543020` (**`3,54%`**) | `0,22193688` (**`22,19%`**) | `0.0354302` (**MATCH**) |
| **`pair_length_ratio` `O/E` (mean)** | `12,40555877` (**`12,4056`**) | `1,01110349` (**`1,0111`**) | `1,06955289` (**`1,0696`**) | `1.01110349` (**MATCH**) |

*(Lưu ý bắt buộc: đây là phân tích độ nhạy mô tả; không cắt giá trị proxy về `1`, không coi `Edited` là lời chuẩn ground truth, và không dùng `CER/WER proxy` để đánh giá độ chính xác của một engine ASR cụ thể.)*

### 4.3. Diễn giải Hình 07, chỉ số phụ & phát hiện template (`0` ứng viên)

Xem biểu đồ cục bộ: [07_asr_divergence_distribution.png](../../artifacts/reports/eda_v1/figures/07_asr_divergence_distribution.png)

- **Quan sát trực quan Hình 07 `[OBSERVED — EDA]`:** Ba histogram (`pair_cer_proxy`, `pair_wer_proxy`, `pair_length_ratio`) đều bị **nén toàn bộ `~2.562` cặp vào cột cực trái** vì giữ nguyên cực đại của `S17` (`29.205,00` / `6.735,00` / `29.205,00`). Tiêu đề biểu đồ xác nhận rõ số cặp **`> 1,0`**: `CER proxy` có **`10`** cặp, `WER proxy` có **`12`** cặp. Vì histogram tuyến tính bị nén, khi đọc phân bố phải dựa vào các phân vị trong `asr_divergence_summary.csv`: `P50 = 0,0` (do `84%` giống hệt), `P90/P95/P99` của `CER proxy` = `0,0382 / 0,0976 / 0,4903`; của `WER proxy` = `0,1039 / 0,1884 / 0,5835`; `O/E` có `P95 = 1,0094`, `P99 = 1,3191`, `min = 0,4875` (`S55`).
- **Tỷ lệ lặp từ & ký tự bất thường (`asr_divergence_summary.csv`):**
  - `word_repetition_ratio`: tính được trên `2.562/2.563` cặp (thiếu `1` do `S17` `Edited` có `0` từ); `median(original - edited) = 0,0` (`mean = +5,49e-5`).
  - `non_vietnamese_char_ratio`: tính trên `2.563/2.563` cặp; `median(original - edited) = 0,0`; `max_edited = 1,0` (đến từ `1` ký tự bất thường của `S17` `Edited`), `max_original = 0,1556` (khớp bản ghi đa ngôn ngữ `A12`).
- **Ứng viên template (`asr_template_patterns.csv`):** `0` ứng viên với cấu hình `template_edge_chars = 160`, `template_min_doc_freq_ratio = 0,03` (tương đương tối thiểu **`77` cặp**), `TEMPLATE_MIN_ALNUM_UNITS = 4`, chuẩn hóa `NFC + casefold` ở đúng biên `prefix`/`suffix`. **Giới hạn phát hiện:** bộ dò này **không** phát hiện được câu mẫu nằm giữa văn bản, mẫu mở đầu/kết thúc biến thể nhẹ không trùng khít từng từ, hoặc mẫu có tần suất `< 3%`.

---

## 5. Đối chiếu Toàn văn Định lượng Cục bộ trong RAM

> **Giới hạn phương pháp:** Các phép kiểm tra dưới đây đọc toàn văn cục bộ trong RAM tại máy nội bộ và chỉ xuất **chỉ số cấu trúc/số học**. Tuyệt đối **không** xuất văn bản thô và **không** suy đoán chủ đề ngữ nghĩa từ độ dài hay tỷ lệ ký tự đơn thuần.

### 5.1. Phương pháp tái lập các phép đối chiếu cấu trúc toàn văn cục bộ

Phân biệt rõ hai nhóm chỉ số:
- **Chỉ số EDA sẵn có** *(đã xuất trong `artifacts/reports/eda_v1/` và `data/processed/records_v1.jsonl`)*: `pair_char_similarity`, `pair_cer_proxy`, `pair_wer_proxy`, `pair_length_ratio` (từ Phase 02 `quality.py` / `asr_analysis.py`), `word_repetition_ratio_*`, `non_vietnamese_char_ratio_*`, và `duration_sec`, `words_per_minute`, `chars_per_second` (từ `audio_stats.py`).
- **Chỉ số kiểm tra bổ sung cục bộ phục vụ riêng Step 10C.4** *(tính read-only trong RAM bằng `Python -B`, không thêm code vào repository)*:

**Quy ước chuẩn hóa & thư viện thực tế đã sử dụng:**
- `o_raw`, `e_raw`: `original_text`, `edited_text` nguyên trạng trong `records_v1.jsonl` (đã xác minh `O = len(o_raw) == char_count_original`, `E = len(e_raw) == char_count_edited`).
- `clean_ws(s) = " ".join(unicodedata.normalize("NFC", s or "").split())` → cho `o_c`, `e_c` *(lưu ý: `S09` có `len(e_raw) = 5.380`, `len(e_c) = 5.377` do thu gọn khoảng trắng; các ca trọng tâm khác giữ nguyên độ dài)*.
- `strip_punct_lower(s)`: `NFC` → `.casefold()` → thay mọi ký tự không thỏa `isalnum() or isspace()` bằng `" "` → `.split()` → cho danh sách từ `wo`, `we`.
- **`difflib.SequenceMatcher(None, o_c, e_c, autojunk=False)`:** thứ tự tham số `a = o_c` (`Original`), `b = e_c` (`Edited`); tắt `autojunk` để tránh bỏ qua ký tự lặp trong văn bản dài; gọi `get_matching_blocks()` lọc `b.size > 0`. Tính trên **toàn văn** (tách biệt với trích đoạn `400` ký tự); ngưỡng khối khớp lớn **`>= 30` ký tự**.
- **`rapidfuzz.distance.Indel.opcodes(wo, we)`:** đầu vào là hai danh sách từ sau `strip_punct_lower`; số phần tử khớp là tổng `op.src_end - op.src_start` trên các opcode `op.tag == "equal"`; ngưỡng khối từ lớn ở Bảng 5.2 là **`>= 6` từ**.
- **Quy ước rỗng, vị trí & tứ phân vị:** Nếu mẫu số/chuỗi rỗng thì trả `0,0`, `(0,0%, 0,0%)` hoặc `[0, 0, 0, 0]`. `O_span = [first_major.a / len(o_c) × 100%, (last_major.a + last_major.size) / len(o_c) × 100%]` (tương tự `E_span` dùng `.b`). Bốn tứ phân vị `q ∈ {0, 1, 2, 3}` dùng lát cắt chỉ số nguyên `[n*q//4, n*(q+1)//4)`.

| Chỉ số bổ sung | Đơn vị / Đầu vào | Công thức (tử số / mẫu số) | Ngưỡng / Quy ước | Giới hạn diễn giải |
| --- | --- | --- | --- | --- |
| `full_eq` | Ký tự (`o_raw, e_raw`) | `o_raw == e_raw` | So khớp nhị phân nguyên văn | `False` không cho biết mức độ lệch |
| `Counter(O) == Counter(E)` | Ký tự (`o_raw, e_raw`) | `collections.Counter(o_raw) == Counter(e_raw)` | Chính xác từng ký tự & số lượng | Chỉ chứng minh **cùng tần suất ký tự**; không chứng minh cơ chế biên tập hay tương đương ngữ nghĩa |
| `exact substring` | Ký tự (`o_raw, e_raw` / `o_c, e_c`) | `o_raw.find(e_raw)` (`>= 0` nếu là chuỗi con liên tiếp) | Vị trí bắt đầu `0`-indexed (`-1` nếu không phải) | Không phát hiện nếu có dù chỉ `1` ký tự khác |
| `retained_length_ratio` | Ký tự (`O, E`) | `E / O` (tính từ số nguyên đầy đủ trước làm tròn) | `O > 0` | Chỉ đo độ dài, không đo vị trí nội dung |
| `relative_length_reduction` | Ký tự (`O, E`) | `(O - E) / O` | `O > 0` (âm khi `E > O`) | **Không** suy ra phần bị cắt nằm ở đầu hay cuối |
| `lcs_short` | Từ (`wo, we`) | `sum(equal_len) / min(len(wo), len(we))` | `Indel.opcodes(wo, we)` | Không tính từ bị đổi thứ tự hoặc thay từ gần nghĩa |
| `cont_short` / `cont_long` | Ký tự (`o_c, e_c`) | `sum(b.size) / min(len(o_c), len(e_c))` (hoặc `max`) | `SequenceMatcher(..., autojunk=False)` | Cao không đồng nghĩa là substring liên tiếp duy nhất |
| `bag_cont_short` | Multiset từ (`wo, we`) | `sum((Counter(wo) & Counter(we)).values()) / min(len(wo), len(we))` | Độc lập thứ tự từ | Nhạy với từ chức năng xuất hiện nhiều |
| `maj30` | Ký tự (`o_c, e_c`) | `sum(b.size for b.size >= 30) / min(len(o_c), len(e_c))` | Khối `>= 30` ký tự | Bỏ qua đoạn khớp ngắn hơn `30` ký tự |
| `max_blk` | Ký tự hoặc từ | `max(b.size)` | Ghi rõ `ch` hoặc `w` | Chỉ phản ánh đoạn dài nhất, không phản ánh phân mảnh |
| `jacc` | Tập từ (`wo, we`) | `len(set(wo) ∩ set(we)) / len(set(wo) ∪ set(we))` | Độc lập thứ tự & tần suất | Có thể thấp khi hai bản chênh lệch độ dài lớn |
| `O_span` / `E_span` | % vị trí (`o_c, e_c`) | `[first.start/n, last.end/n]` trên các khối lớn | Khối `>= 30ch` (`>= 6w` ở Bảng 5.2) | Chỉ chỉ phạm vi bao bọc đầu–cuối, có thể chứa khoảng trống ở giữa |
| `q_cov` | % theo `4` tứ phân vị | Tỷ lệ vị trí thuộc khối lớn trong `[n*q//4, n*(q+1)//4)` | `q = 0,1,2,3` (`>= 30ch` hoặc `>= 6w`) | Thô theo `4` phân đoạn, không thay thế đọc hiểu ngữ nghĩa |
| `excerpt coverage` | Ký tự | `len(excerpt_csv) / max(1, len(clean_ws))` | `excerpt_csv` tối đa `400` ký tự | Phản ánh độ phủ cửa sổ trích, không đo chất lượng trích |

### 5.2. Nhóm thay đổi ở Rev01 & kiểm tra ngoài trích đoạn (`S11, S32, S49, S54, S58, S61, S74, S17`)

| Mã | Rev01 (`kind/ev/imp/act`) | Độ dài `O / E` (ký tự) | `sim / CER / WER / O/E` | Phủ trích đoạn `O / E` | Khớp cấu trúc toàn văn | `q_cov` (`O` · `E`) | Ghi nhận `[DERIVED — LOCAL RAM]` |
| --- | --- | ---: | --- | ---: | --- | --- | --- |
| **`S74`** | `SAME / EXCERPT / LOW / ORIGINAL` | `26.741 / 26.741` | `1,0000 / 0,0000 / 0,0000 / 1,0000` | `1,5% / 1,5%` | `full_eq = True`, `lcs = 100,0%` | `[100,100,100,100]` · `[100,100,100,100]` | **Giống hệt 100% toàn văn** (xác nhận ngoài trích đoạn không khác biệt). |
| **`S54`** | `MIX / EXCERPT / LOW / ORIGINAL` | `28.034 / 28.034` | `0,9466 / 0,0967 / 0,1065 / 1,0000` | `1,4% / 1,4%` | `Counter(O)==Counter(E)`, `lcs = 93,6%`, `3` khối lớn (`3.507w`, `1.518w`, `874w`) | `[100,100,91,83]` · `[90,100,83,100]` | Cùng tần suất ký tự (`Counter`); bằng chứng vị trí `Indel.opcodes` (`O[2:3509]→E[150:3657]`, `O[3658:5176]→E[3925:5443]`, `O[5443:6317]→E[5443:6317]`, xóa `O[5176:5443]` `267w`, chèn `E[2:150]` `148w` + các đoạn giữa) cho thấy dịch chuyển/đảo khối. Không suy cơ chế biên tập hay tương đương ngữ nghĩa chỉ từ `Counter`. |
| **`S49`** | `MIX / EXCERPT / LOW / ORIGINAL` | `6.987 / 5.045` | `0,6509 / 0,6862 / 0,8468 / 1,3849` | `5,7% / 7,9%` | `lcs = 67,9%`, `bag = 88,5%`, `15` khối `>= 6w` | `[15,14,8,100]` · `[21,21,51,100]` | **`Q1–Q3` khác biệt mạnh** ngoài trích đoạn (`Q4` khớp `100%`); cần thận trọng trước khi dùng làm Gold theo cặp. |
| **`S11`** | `MIX / EXCERPT / LOW / ORIGINAL` | `535 / 536` | `0,9767 / 0,0317 / 0,1040 / 0,9981` | `74,8% / 74,6%` | `lcs = 98,4%`, `bag = 98,4%` | `[100,100,94,100]` · `[100,100,94,100]` | Khác biệt cục bộ nhỏ ở đoạn giữa (`Q3`). |
| **`S32`** | `MIX / EXCERPT / LOW / ORIGINAL` | `689 / 691` | `0,9812 / 0,0275 / 0,1000 / 0,9971` | `58,1% / 57,9%` | `lcs = 98,8%`, `bag = 98,8%` | `[92,100,100,85]` · `[95,100,100,85]` | Khác biệt cục bộ nhỏ ở đầu/cuối. |
| **`S58`** | `MIX / EXCERPT / LOW / ORIGINAL` | `319 / 325` | `0,9783 / 0,0369 / 0,1370 / 0,9815` | `100,0% / 100,0%` | `lcs = 97,2%`, `bag = 97,2%` | `[100,89,100,100]` · `[100,89,100,100]` | Trích đoạn phủ kín `100%` hai bản. |
| **`S61`** | `MIX / EXCERPT / LOW / ORIGINAL` | `547 / 468` | `0,9123 / 0,1859 / 0,2136 / 1,1688` | `73,1% / 85,5%` | `lcs = 98,1%`, `bag = 100,0%`, `O_span=[14,9%..100%]` | `[40,100,83,100]` · `[100,96,85,100]` | `E/O = 85,56%` (giảm `14,44%`); các khối khớp `>= 6w` bắt đầu từ `14,9%` của `Original`. |
| **`S17`** | `BAD_REF / FULL / HIGH / ORIGINAL` | `29.205 / 1` | `0,0000 / 29205 / 6735 / 29205` | `1,4% / 100,0%` | `0` khối khớp | `[0,0,0,0]` · `[0,0,0,0]` | **Tham chiếu hỏng** (`Edited` còn `1` ký tự bất thường). |

### 5.3. Ưu tiên đối chiếu 4 ca `UNKNOWN` (`S09, S12, S39, S75`)

| Mã | `ev` | `O / E` (ký tự) | `E/O` · Giảm `(O-E)/O` | `sim / CER / WER / O/E` | Phủ trích `O / E` | Substring gốc & Khớp cấu trúc (`>= 30ch`) | Vùng khớp (`O_span` · `E_span`) | Tình trạng audio |
| --- | --- | ---: | ---: | --- | ---: | --- | --- | --- |
| **`S09`** | `SOUND_PART` | `6.159 / 5.380` | `87,35%` · `12,65%` | `0,4316 / 0,8011 / 1,0858 / 1,1448` | `6,5% / 7,4%` | `sub=-1`, `cont_short=17,9%`, **`0` khối `>=30ch`**, `max_blk=25ch`, `jacc=32,1%` | `[0..0]` · `[0..0]` (`q_cov=0%`) | `.m4a` lỗi metadata `mutagen_missing_info` |
| **`S12`** | `EXCERPT` | `5.002 / 2.059` | **`41,16%`** · **`58,84%`** | `0,5832 / 1,4293 / 1,4008 / 2,4293` | `8,0% / 19,4%` | **`sub=2.943` (đuôi liên tiếp)**, `cont_short=100,00%`, `maj30=100,00%`, `n_maj=1` | `[58,8%..100,0%]` · `[0,0%..100,0%]` | `.mp3` `326,40s` |
| **`S39`** | `EXCERPT` | `13.500 / 5.040` | **`37,33%`** · **`62,67%`** | `0,5433 / 1,6802 / 1,6463 / 2,6786` | `3,0% / 7,9%` | `sub=-1` (không liên tiếp), `cont_short=99,92%`, `maj30=99,88%`, `n_maj=2` (`max=4.593ch`) | `[62,7%..100,0%]` · `[0,0%..100,0%]` | `.mp3` `1.005,30s` |
| **`S75`** | `EXCERPT` | `6.305 / 870` | **`13,80%`** · **`86,20%`** | `0,2406 / 6,2609 / 6,3941 / 7,2471` | `6,3% / 46,0%` | `sub=-1` (không liên tiếp), `cont_short=99,20%`, `maj30=96,09%`, `n_maj=4` (`max=459ch`) | `[69,6%..99,8%]` · `[0,1%..100,0%]` | `.mp3` `470,52s` |

- **Phân tích từng ca (tách bạch độ dài, containment và vị trí khối khớp):**
  - **`S12`:** `Edited` ngắn hơn `Original` **`58,84%`** (`E/O = 41,16%`) và được **chứng minh trực tiếp là chuỗi con đuôi liên tiếp chính xác** của `Original` (`o_raw.find(e_raw) == 2.943`, `2.943 + 2.059 = 5.002`, `cont_short = 100,00%`, `1` khối). Phần `[0..2.943)` (`~58,8%` đầu) vắng mặt trong `Edited`, chưa xác minh ngữ nghĩa → **giữ `UNKNOWN`**.
  - **`S39`:** `Edited` ngắn hơn `Original` **`62,67%`** (`E/O = 37,33%`), **`cont_short = 99,92%`**, nhưng **không** phải một substring liên tiếp chính xác (`o_raw.find(e_raw) = -1`, `2` khối lớn `>= 30ch`, `maj30 = 99,88%`). Các khối khớp lớn tập trung trong vùng `O_span = [62,7%..100,0%]`; vùng đầu `[0..62,7%]` không có khối khớp đạt ngưỡng `30` ký tự và chưa xác minh ý nghĩa phần thiếu/sai khác → **giữ `UNKNOWN`**.
  - **`S75`:** `Edited` ngắn hơn `Original` **`86,20%`** (`E/O = 13,80%`), **`cont_short = 99,20%`**, `maj30 = 96,09%`, nhưng **không** phải một substring liên tiếp chính xác (`o_raw.find(e_raw) = -1`, `4` khối lớn). Các khối khớp lớn tập trung trong vùng **`O_span = [69,6%..99,8%]`** (vùng đầu `[0..69,6%]` chưa có khối khớp `>= 30ch`, đồng thời còn các khoảng không khớp bên trong `[69,6%..99,8%]`). **Không** suy diễn rằng `86,3%` phần đầu `Original` bị cắt chỉ từ `E/O` hoặc `cont_short` → **giữ `UNKNOWN`**.
  - **`S09`:** `Edited` ngắn hơn `Original` `12,65%` (`E/O = 87,35%`), nhưng **không chia sẻ bất kỳ khối văn bản liên tiếp nào `>= 30` ký tự** (`q_cov = [0, 0, 0, 0]`). Đây là trường hợp có **mức độ khác biệt cấu trúc lớn nhất trong nhóm `UNKNOWN`** và do đó có **mức ưu tiên kiểm chứng ngữ nghĩa cao nhất** (không khẳng định chắc chắn bất đồng chủ đề khi chưa đọc hiểu ngữ nghĩa). Lỗi metadata `.m4a` (`mutagen_missing_info`) **không** phủ định việc người duyệt đã nghe một phần (`SOUND_PART`) → **giữ `UNKNOWN`**.
- **Quyết định xử lý:** Giữ nguyên cả 4 ca ở trạng thái `UNKNOWN` (không yêu cầu người dùng mở lại từng mẫu chỉ để xóa `UNKNOWN`), đưa vào danh sách tạm chưa dùng cho đánh giá Gold theo cặp. *Lưu ý:* **`75` ca `LOW`** còn lại trong mẫu `80 S` là kết quả rà soát trong mẫu phân tầng, **không** phải `75` cặp Gold đã được xác nhận.

### 5.4. Đủ 10 ca `O/E` cực đoan & `S35` (`action = EDITED`)

*(Tất cả tỷ lệ `E/O` và `(O - E)/O` đều được tính lại trực tiếp từ số nguyên đầy đủ trong `records_v1.jsonl` trước khi làm tròn.)*

| Mã | `kind / ev / imp / act` | `O / E` (ký tự) | `O/E` | `E/O` | Giảm `(O-E)/O` | Phủ trích `O / E` | `sub_raw` / `cont_short` / `maj30` | Vùng khớp `O_span` · `E_span` |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| **`S02`** | `MIX / SOUND_FULL / LOW / ORIGINAL` | `368 / 169` | `2,1775` | `45,92%` | `54,08%` | `100,0% / 100,0%` | `-1` / `94,67%` / `68,05%` | `[12,5%..44,6%]` · `[27,8%..100,0%]` |
| **`S12`** | `MIX / EXCERPT / UNKNOWN / ORIGINAL` | `5.002 / 2.059` | `2,4293` | `41,16%` | `58,84%` | `8,0% / 19,4%` | **`2.943`** / `100,00%` / `100,00%` | `[58,8%..100,0%]` · `[0,0%..100,0%]` |
| **`S17`** | `BAD_REF / FULL / HIGH / ORIGINAL` | `29.205 / 1` | `29.205,0` | `0,00%` | `100,00%` | `1,4% / 100,0%` | `-1` / `0,00%` / `0,00%` | `[0..0]` · `[0..0]` |
| **`S31`** | `MIX / EXCERPT / LOW / ORIGINAL` | `1.632 / 777` | `2,1004` | `47,61%` | `52,39%` | `24,5% / 51,5%` | `-1` / `97,30%` / `83,91%` | `[52,2%..100,0%]` · `[1,9%..100,0%]` |
| **`S39`** | `MIX / EXCERPT / UNKNOWN / ORIGINAL` | `13.500 / 5.040` | `2,6786` | `37,33%` | `62,67%` | `3,0% / 7,9%` | `-1` / `99,92%` / `99,88%` | `[62,7%..100,0%]` · `[0,0%..100,0%]` |
| **`S55`** | `MIX / EXCERPT / LOW / EDITED` | `352 / 722` | **`0,4875`** | `205,11%` | `-105,11%` | `100,0% / 55,4%` | `-1` / `87,2%` / `58,0%` | `[2,6%..92,9%]` · **`[1,1%..42,9%]`** |
| **`S59`** | `MIX / EXCERPT / LOW / ORIGINAL` | `798 / 378` | `2,1111` | `47,37%` | `52,63%` | `50,1% / 100,0%` | `-1` / `96,03%` / `65,87%` | `[3,3%..96,1%]` · `[7,1%..91,0%]` |
| **`S66`** | `MIX / EXCERPT / LOW / ORIGINAL` | `8.007 / 2.106` | `3,8020` | **`26,30%`** | **`73,70%`** | `5,0% / 19,0%` | `-1` / `90,79%` / `79,72%` | `[50,4%..97,2%]` · `[2,0%..97,3%]` |
| **`S71`** | `MIX / EXCERPT / LOW / ORIGINAL` | `9.695 / 2.241` | `4,3262` | **`23,12%`** | **`76,88%`** | `4,1% / 17,8%` | `-1` / `97,72%` / `92,24%` | `[74,1%..98,5%]` · `[0,0%..98,9%]` |
| **`S75`** | `MIX / EXCERPT / UNKNOWN / ORIGINAL` | `6.305 / 870` | `7,2471` | **`13,80%`** | **`86,20%`** | `6,3% / 46,0%` | `-1` / `99,20%` / `96,09%` | `[69,6%..99,8%]` · `[0,1%..100,0%]` |
| *`S35`* *(tham chiếu `EDITED`)* | `EDIT / SOUND_PART / LOW / EDITED` | `183 / 217` | `0,8433` | `118,58%` | `-18,58%` | `100,0% / 100,0%` | `lcs = 95,2%` | `[4,8%..100,0%]` · `[0,0%..81,6%]` |

- **Tổng hợp `8` ca hợp lệ `O/E > 2,0`:** Tỷ lệ độ dài giữ lại `E/O` nằm trong khoảng **`13,80%–47,61%`**, mức giảm độ dài tương đối `(O - E)/O` nằm trong khoảng **`52,39%–86,20%`**, và `cont_short` nằm trong khoảng **`90,79%–100,00%`**. Tuy nhiên, **chỉ duy nhất `S12`** được chứng minh là chuỗi con đuôi liên tiếp chính xác (`o_raw.find(e_raw) = 2.943`). Không suy diễn mọi ca có `cont_short` cao đều là substring liên tiếp hay chỉ bị cắt phần đầu.
- **Cảnh báo riêng với `S55` (`action = EDITED`):** `O` ngắn hơn `E` (`352` vs `722` ký tự) và khớp trong đoạn `[1,1%..42,9%]` của `E`; phần **`44,6%` (`322/722` ký tự) cuối của `Edited` nằm ngoài trích đoạn đã xem** (`q_cov E = [61, 52, 0, 0]`). Không mặc định bản dài hơn tốt hơn — giữ nguyên bằng chứng thực tế `EXCERPT` và lưu ý kiểm tra khi đưa vào Gold theo cặp.

### 5.5. Bảng kiến nghị riêng so với Revision 01 *(không thay đổi âm thầm số đếm bàn giao)*

| Mã mẫu | Nhận định Rev01 | Bằng chứng cục bộ mới `[DERIVED — LOCAL RAM]` | Kiến nghị | Độ chắc chắn |
| --- | --- | --- | --- | --- |
| **`S74`** | `SAME / EXCERPT / LOW` | `original_text == edited_text` trên toàn bộ `26.741` ký tự (`CER = 0,0`) | Ghi nhận `SAME` **toàn văn** trong báo cáo phụ lục; vẫn giữ `evidence = EXCERPT` trong phiếu Rev01 | **Cao (100% tất định)** |
| **`S54`** | `MIX / EXCERPT / LOW` | `Counter(O)==Counter(E)` (`28.034ch`) **kèm** bằng chứng vị trí `Indel.opcodes` (`3` khối khớp lớn + xóa `267w`/chèn `148w`+giữa) | Giữ `MIX`, mô tả là khác biệt có dấu hiệu dịch chuyển/đảo khối bảo toàn tần suất ký tự; không khẳng định cơ chế biên tập hay tương đương ngữ nghĩa chỉ từ `Counter` | **Cao (cấu trúc)** |
| **`S66`, `S71`** | `MIX / EXCERPT / LOW` | **`E/O = 23,12%–26,30%`** (mức giảm độ dài tương đối **`73,70%–76,88%`**; riêng `cont_long` là `22,59%–23,88%`); trích đoạn chỉ phủ `4,1%–5,0%` `Original` | Giữ nguyên số đếm Rev01; gắn cờ **thận trọng** nếu chọn vào tập đánh giá Gold theo cặp (chưa xác minh ngữ nghĩa phần nội dung bị thiếu/khác biệt) | **Trung bình (thiếu ngữ nghĩa)** |
| **`S49`** | `MIX / EXCERPT / LOW` | `Q1–Q3` lệch mạnh (`q_cov O = [15,14,8,100]`); trích đoạn phủ `5,7%` `Original` | Giữ nguyên Rev01; gắn cờ **thận trọng** trước khi đưa vào tập Gold theo cặp | **Trung bình (thiếu ngữ nghĩa)** |
| **`S55`** | `MIX / EXCERPT / LOW / EDITED` | **`44,6%`** (`322/722` ký tự) cuối của `Edited` nằm ngoài trích đoạn đã xem (`ex_cov_E = 55,4%`) | Giữ nguyên Rev01; lưu ý khi chọn làm nhãn Gold (không mặc định bản dài tốt hơn) | **Trung bình** |
| **`S09, S12, S39, S75`** | `MIX / * / UNKNOWN` | `S12` substring đuôi chính xác (`E/O=41,16%`); `S39/S75` không liên tiếp (`O_span` vùng cuối); `S09` khác biệt cấu trúc lớn nhất trong nhóm `UNKNOWN` | **Giữ nguyên `UNKNOWN`**, tách khỏi đánh giá Gold tương đương chủ đề theo cặp | **Cao (chính sách thận trọng)** |

---

## 6. Phân tích Chất lượng Audio, Hình 05 & 14 ca Long Sparse Audio (`A01–A14`)

### 6.1. Độ phủ, tương quan & ngoại lệ — [05_audio_duration_and_correlation.png](../../artifacts/reports/eda_v1/figures/05_audio_duration_and_correlation.png) `[OBSERVED — EDA]`

- **Độ phủ metadata:** `2.151` bản ghi có audio đủ điều kiện (`eligible`), **`2.063` (`95,91%`)** đọc metadata thành công bằng `mutagen`, **`2.057`** tính được `WPM`/`CPS` (`duration >= 1,0s` & `original_usable`), **`460`** không có audio/không đủ điều kiện, **`88` lỗi** (**`86 m4a`: `mutagen_missing_info`**, **`2 mp3`: `mutagen_corrupt_header`**; `ffprobe` chưa có trên `PATH` lúc chạy nên `fallback_ffprobe = 0`, `invalid_duration = 0`).
- **Tương quan độ dài (`n = 2.057`, khớp Hình 05 panel phải):** `char_count_original` Pearson `r = 0,9611` / Spearman `ρ = 0,9736`; `word_count_original` Pearson `r = 0,9618` / Spearman `ρ = 0,9741` (`p = 0,0`). **Cảnh báo:** tương quan độ dài cao chỉ cho thấy quy mô thời lượng và độ dài transcript đồng biến, **không** xác nhận độ chính xác của từ ngữ hay nội dung.
- **Phân bố & ngoại lệ Tukey (`k = 1,5`):**
  - Thời lượng (`n = 2.063`): `P50 = 197,56s`, `Q1 = 37,61s`, `Q3 = 597,85s`, `ngưỡng trên = 1.438,21s`, `max = 7.051,91s`.
  - `WPM` (`n = 2.057`): `P50 = 196,97`, `Q1 = 165,74`, `Q3 = 221,37`, **`ngưỡng dưới = 82,28`**.
  - `CPS` (`n = 2.057`): `P50 = 14,35`, `Q1 = 12,01`, `Q3 = 16,21`, **`ngưỡng dưới = 5,71`**.
  - Tổng hợp ngoại lệ: **`250` bản ghi `any_outlier`**, trong đó **`189` chỉ ngoại lệ độ dài** và **`14` bản ghi `long_sparse_review`** (`duration > Q3` VÀ (`WPM < 82,28` HOẶC `CPS < 5,71`)).

### 6.2. Bảng chi tiết 14 ca `Long Sparse Audio` (`A01–A14`, sắp theo `CPS` tăng dần) `[OBSERVED — EDA]` / `[DERIVED — LOCAL RAM]`

| Mã | Định dạng | Thời lượng (s) | Ký tự / Từ (`O`) | `WPM` | `CPS` | Cờ Tukey (`dur / wpm / cps`) | `CER / O/E` | `non_vn_O` |
| --- | :---: | ---: | ---: | ---: | ---: | :---: | :---: | ---: |
| `A01` | `m4a` | `1.062,70` | `781 / 167` | `9,43` | `0,73` | `F / T / T` | `0,0 / 1,0` | `0,0000` |
| `A02` | `m4a` | `1.129,37` | `2.245 / 505` | `26,83` | `1,99` | `F / T / T` | `0,0 / 1,0` | `0,0000` |
| `A03` | `m4a` | `1.042,75` | `3.058 / 695` | `39,99` | `2,93` | `F / T / T` | `0,0 / 1,0` | `0,0000` |
| `A04` | `m4a` | `1.541,18` | `4.909 / 1.146` | `44,62` | `3,19` | `T / T / T` | `0,0 / 1,0` | `0,0000` |
| `A05` | `m4a` | `1.139,01` | `4.351 / 994` | `52,36` | `3,82` | `F / T / T` | `0,0 / 1,0` | `0,0000` |
| `A06` | `mp3` | `983,98` | `3.783 / 877` | `53,48` | `3,84` | `F / T / T` | `0,0 / 1,0` | `0,0000` |
| `A07` | `wav` | `1.390,14` | `5.749 / 1.319` | `56,93` | `4,14` | `F / T / T` | `0,0 / 1,0` | `0,0000` |
| `A08` | `m4a` | `784,70` | `3.340 / 791` | `60,48` | `4,26` | `F / T / T` | `0,0 / 1,0` | `0,0000` |
| `A09` | `m4a` | `1.080,30` | `4.721 / 1.064` | `59,09` | `4,37` | `F / T / T` | `0,0 / 1,0` | `0,0000` |
| `A10` | `m4a` | `1.904,87` | `10.081 / 2.267` | `71,41` | `5,29` | `T / T / T` | `0,0 / 1,0` | `0,0000` |
| `A11` | `mp3` | `742,22` | `4.098 / 949` | `76,72` | `5,52` | `F / T / T` | `0,0 / 1,0` | `0,0000` |
| **`A12`** | `mp3` | `822,18` | `4.576 / 945` | `68,96` | `5,57` | `F / T / T` | `0,0 / 1,0` | **`0,1556`** |
| `A13` | `mp3` | `612,34` | `3.453 / 812` | `79,56` | `5,64` | `F / T / T` | `0,0 / 1,0` | `0,0000` |
| **`A14`** | `mp3` | `631,12` | `3.637 / 849` | **`80,71`** | **`5,76`** | `F / T / F` | `0,0 / 1,0` | `0,0000` |

- **Tổng hợp:** Phân bố định dạng gồm **`8 m4a, 5 mp3, 1 wav`**. Trung vị nhóm `14` ca so với toàn bộ tập có tỷ lệ: **`WPM` `58,01` vs `196,97`**, **`CPS` `4,20` vs `14,35`**, **thời lượng `1.052,73s` vs `197,56s`**.
- **Lưu ý đặc biệt:**
  - **`A14`** đạt điều kiện `long_sparse_review` thông qua **`WPM = 80,71 < 82,28`** (`cps_outlier = False` do `5,76 > 5,71`).
  - **`A12`** gắn cờ `['high_non_vn_ratio_original', 'high_non_vn_ratio_edited']` (`4.576` ký tự, `non_vn = 0,1556`), liên thông với bản ghi đa ngôn ngữ `VALID` đã xác nhận ở Step 10C.1.
  - **`14/14`** bản ghi đều có `original_text == edited_text` (`CER = 0,0`, `O/E = 1,0`) trong snapshot Phase 02.
  - **Không** quy nguyên nhân thiếu lời hay lỗi metadata từ định dạng tệp (`.m4a`/`.mp3`/`.wav`) và **không** ngoại suy tỷ lệ lỗi ra toàn kho.

### 6.3. Quan sát của người đánh giá & phân biệt 3 khái niệm `[USER CLARIFICATION / CONFIRMED]`
- **Ghi nhận trực tiếp từ chủ dự án (người đã nghe một phần cả 14 tệp audio):**
  - Nhiều bản ghi thuộc các cuộc họp, hội nghị có tiếng ồn nền hoặc có người nước ngoài phát biểu.
  - Người đánh giá cũng nêu nhận xét chung rằng bản `Edited` đôi khi bổ sung hoặc rút gọn nội dung *(lưu ý đối chiếu dữ liệu: riêng trên `14` bản ghi `A01–A14` đã lưu trong Phase 02, cả `14/14` đều có `original == edited`)*.
  - Theo đánh giá của người nghe, phần tiếng Việt còn lại vẫn có thể giúp nhận diện đại ý / chủ đề chính của chương trình.
- **Giữ nguyên phân loại Rev01:** `14 CUT / SOUND_PART / LOW / ORIGINAL`. Trong đó, `CUT` biểu thị **người nghe nhận thấy có lời nói chưa được chép** (không khẳng định engine ASR bị ngắt hay toàn bộ phần thiếu đều là tiếng nước ngoài); `LOW` áp dụng cho khả năng nhận diện chủ đề qua **phần đã nghe**.
- **Phân biệt bắt buộc 3 khái niệm (không đánh đồng):**
  1. **Khả năng nhận diện chủ đề (*topic preservation*):** Văn bản còn lại có đủ gợi ý chủ đề chính hay không.
  2. **Tính đầy đủ của transcript (*completeness*):** Có bao nhiêu phần lời nói trong chương trình xuất hiện trong văn bản.
  3. **Độ trung thực với âm thanh (*audio fidelity*):** Văn bản chép đúng chính xác từng từ, tên riêng, thuật ngữ trong audio đến đâu.
- **Ràng buộc:** Không tự động cắt bỏ tiếng nước ngoài; không tự động loại `14` ca `long_sparse_review` hay `250` ngoại lệ; không coi cả `14` ca đã đủ điều kiện làm `Gold` toàn chương trình; và AI **không** tự nhận đã nghe audio.

---

## 7. Decision Log D20–D26

> **Quy ước phân biệt 5 lớp trạng thái phê duyệt:**
> - **`VERIFIED OBSERVATION`**: Kết quả quan sát thực nghiệm đã kiểm chứng.
> - **`INHERITED — APPROVED`**: Quyết định kế thừa từ các Gate đã được nghiệm thu trước đó (không đưa ngược về `pending`).
> - **`USER-CONFIRMED`**: Nội dung hoặc lựa chọn đã được chủ dự án trực tiếp xác nhận.
> - **`SUBMITTED FOR SIGN-OFF`**: Kiến nghị kỹ thuật của Step 10C.4 đang trình chủ dự án và Tech Lead nghiệm thu.
> - **`PROPOSED — PENDING APPROVAL`**: Đề xuất thí nghiệm/chính sách tương lai chưa được phê duyệt.

| ID | Trạng thái | Quyết định / Đề xuất | Bằng chứng | Phạm vi & Người duyệt |
| --- | --- | --- | --- | --- |
| **D20** | `USER-CONFIRMED` + `SUBMITTED FOR SIGN-OFF` | Giữ nguyên thống kê EDA gốc trong `eda_v1`; ghi nhận `S17` là `BAD_REF` và **tách `S17` khỏi phép đánh giá cần tham chiếu hợp lệ đủ hai bản**. | `S17 = C05` (`29.205` vs `1` ký tự), cực đại đồng thời `CER/WER/O/E` (`1.141,89% → 2,41%`). | Phân tích ASR & Phase 05–08 · Trình nghiệm thu |
| **D21** | `USER-CONFIRMED` + `SUBMITTED FOR SIGN-OFF` | Giữ cả hai phiên bản (`Original` và `Edited`). Ghi nhận ưu tiên **`Original`** cho mô phỏng đầu vào triển khai và **`14` ca `Long Sparse Audio`**. **Không** tự thay đổi chính sách chọn transcript của pipeline và **chưa** triển khai `D05`. | `78/80` `S` và `14/14` `A` giữ `ORIGINAL`; xác nhận trực tiếp ngày `28/12/2026`. | Hướng dataset & triển khai · Chủ dự án xác nhận |
| **D22** | `PROPOSED — PENDING APPROVAL` | Đề xuất giao thức đánh giá độ bền (`RQ5`) tại Phase 08 bằng `ΔMacro-F1 (pp)` và `Flip Rate` (xem chi tiết mẫu số và công thức tại **Mục 7.1**). **Không** chạy thí nghiệm trong Revision 01. | `123/409` (`30,07%`) cặp khác nhau có `CER >= 10%`; còn `4` `UNKNOWN` cần tách. | Phase 08 Robustness · **Chờ chủ dự án duyệt** |
| **D23** | **`INHERITED — APPROVED`** (`D18a`) + `PROPOSED — PENDING APPROVAL` (`Char N-gram`) | **`TF-IDF` word unigram + bigram + `Linear SVM`** giữ trạng thái **`APPROVED`** *(kế thừa từ `D18a` / Gate 3)*. Chỉ **`Character N-gram`** là thí nghiệm bổ sung trên `Train` và `Gold Val` *(chỉ fit trên `Train`, giữ kín `Gold Test`)* đang **chờ duyệt**. | Kế thừa `D18a` (Step 10C.3); biến thiên chính tả/tách từ ở `MIX`/`LEX`. | Phase 07 Baseline · `D18a` đã duyệt; `Char N-gram` chờ duyệt |
| **D24** | `USER-CONFIRMED` (14 ca `A`) + `PROPOSED — PENDING APPROVAL` (QC Phase 05) | Giữ nguyên kết quả Human Review của `14` audio (`CUT / SOUND_PART / LOW / ORIGINAL`) đã được người dùng xác nhận. Tách bạch với **chính sách Gold & Dataset QC đang đề xuất cho Phase 05**: giữ cờ thiếu lời, chưa dùng ca chưa đủ bằng chứng cho Gold toàn chương trình, không tự động loại nhóm `14` hoặc `250` ngoại lệ. | Quan sát nghe trực tiếp `A01–A14`; tách biệt độ đầy đủ và khả năng nhận diện chủ đề. | Phase 05 Dataset QC · Review đã xác nhận; QC chờ duyệt |
| **D25** | `PROPOSED — OPTIONAL / PENDING APPROVAL` | Kiểm tra bổ sung bằng **`ffprobe`** trên **`88` tệp lỗi metadata** (`86 m4a`, `2 mp3`) là **đề xuất tùy chọn sau này** (lưu riêng, không ghi đè `eda_v1`). **Không** coi là điều kiện bắt buộc để hoàn thành Step 10C.4 và **không** khẳng định `ffprobe` chắc chắn xác định được nguyên nhân của mọi lỗi metadata. | `ffprobe` chưa có trên `PATH` lúc chạy Step 10B (`fallback_ffprobe = 0`). | Kiểm toán audio tùy chọn · **Chờ duyệt nếu thực hiện** |
| **D26** | `VERIFIED OBSERVATION` + `PROPOSED — DEFERRED` | Ghi nhận chưa có ứng viên template đạt điều kiện phát hiện hiện tại (`0` ứng viên ở ngưỡng `3%` / `160` ký tự biên). Đề xuất xem xét lại ảnh hưởng của template tại **Step 10C.5**. Chưa tuyên bố phê duyệt chính sách lọc mới. | `asr_template_patterns.csv`: `0` dòng. | Step 10C.5 (`topic_discovery`) · **Chờ xem xét ở 10C.5** |

### 7.1. Định nghĩa đề xuất cho `RQ5` & Phân tách mẫu số `D22` `[PROPOSED — PENDING APPROVAL]`

**Phân tách rõ các tầng mẫu số (không đồng nhất tập ứng viên với tập Gold):**
- `2.563` cặp transcript khả dụng (`has_paired_transcripts = True`)
- `− 2.153` cặp giống hệt nhau → `410` cặp khác nhau
- `− 1` cặp tham chiếu hỏng `S17` (`BAD_REF`) → **`409`** cặp khác nhau hợp lệ về cấu trúc
- `− 4` cặp `UNKNOWN` (`S09, S12, S39, S75`; **đã xác minh cả `4/4` đều thuộc nhóm `409`**) → **`405`** ứng viên khác nhau sau tách `S17` và `UNKNOWN`
- **Số cặp đủ điều kiện `Gold` thực tế:** *chưa xác định* (phụ thuộc nhãn Phase 04–05)
- **Số cặp thuộc `Gold Test` đủ điều kiện:** *chưa xác định*

> **Cảnh báo bắt buộc:** Không gọi `409` hay `405` là kích thước tập đánh giá Gold, và không gọi `75` trường hợp `LOW` trong mẫu Human Review `80 S` là `75` cặp Gold đã được xác nhận.

**Công thức chỉ số đề xuất (với $\text{Macro-F1} \in [0, 1]$):**

$$\Delta\text{Macro-F1 (điểm phần trăm)} = 100 \times \left(\text{Macro-F1}_{\text{Edited}} - \text{Macro-F1}_{\text{Original}}\right)$$

$$\text{Flip Rate} = \frac{\text{Số tài liệu có dự đoán khác nhau giữa Original và Edited}}{\text{Số tài liệu đủ điều kiện được đánh giá theo cặp}}$$

**Điều kiện giao thức đề xuất cho Phase 08:**
- Cùng checkpoint và chính sách suy luận; cùng tập tài liệu; cùng nhãn ground truth phù hợp cho cả hai phiên bản; cùng quy tắc aggregation cấp tài liệu.
- Chia theo `split_group_id` **trước khi** tạo dẫn xuất; chỉ `fit` trên `Train`; `Gold Validation` dùng để lựa chọn cấu hình; `Gold Test` giữ kín đến đánh giá cuối cùng.
- Báo cáo riêng trên toàn tập đủ điều kiện và trên nhóm có thay đổi giữa `Original` và `Edited`.
- Nếu Phase 04 lựa chọn taxonomy **đa nhãn**, cần định nghĩa lại `Flip Rate` theo tập nhãn và quy tắc ngưỡng đã cố định trước khi đánh giá.

---

## 8. Rủi ro, Giới hạn Bằng chứng & Trạng thái Nghiệm thu

### 8.1. Giới hạn chính cần theo dõi
1. **Giới hạn ngữ nghĩa khi không truyền dữ liệu thô:** Đối chiếu toàn văn trong RAM chỉ cung cấp bằng chứng cấu trúc/số học, không thay thế việc đọc hiểu ngữ nghĩa trên `S09, S12, S39, S75, S49, S55, S66, S71`.
2. **Độ phủ bằng chứng của mẫu `80 S`:** Có `51/80` mẫu chỉ xem `EXCERPT` (một số bài dài trích đoạn chỉ phủ `1,4%–8,0%`). Không nâng `EXCERPT` thành `FULL` hoặc `SOUND_PART` thành `SOUND_FULL`.
3. **Lấy mẫu phân tầng & cấp bản ghi:** `CER >= 50%` được lấy mẫu dư (`25%` mẫu vs `1,01%` kho); số liệu bảng 4.1 tính theo bản ghi (`2.563`), không đồng nhất với số cụm độc lập (`2.473`).
4. **Còn `4` ca `UNKNOWN` và `88` tệp lỗi metadata audio:** Đã tách `4` ca `UNKNOWN` khỏi đánh giá Gold theo cặp; `88` tệp lỗi metadata cần `ffprobe` nếu muốn phân định file hỏng hay thiếu header cho `mutagen` (`D25`).
5. **Chưa nghe audio bằng AI & chưa kiểm chứng nguyên nhân từng file:** Không khẳng định nguyên nhân kỹ thuật (`engine ngắt`, `biên tập rút gọn`, hay `tiếng nước ngoài`) cho từng bản ghi đơn lẻ khi chưa có bằng chứng đối soát âm thanh toàn phần.

### 8.2. Checklist & Trạng thái trình nghiệm thu Step 10C.4

| Hạng mục | Trạng thái |
| --- | --- |
| Xác minh `eda_manifest.json` (`33/33`), `records_v1.jsonl`, `asr_divergence_samples.csv`, `VOV_10C4_review_rev01.json` | **PASS** |
| Ghép đúng `row_no` (`record_id` tăng dần) & `S ∩ A = ∅` (`80` + `14` = `94` mẫu) | **PASS** |
| Xác minh `S17 = C05` cực đại đồng thời & phân tích độ nhạy `N = 2.563 / 2.562 / 409` | **PASS** |
| Đối chiếu cấu trúc toàn văn cục bộ (`S09, S12, S39, S75`, `10` ca `O/E` cực đoan, `S11/S32/S49/S54/S58/S61/S74`, `S35`) | **PASS** *(kèm giới hạn ngữ nghĩa đã nêu)* |
| Đọc trực tiếp Hình 05, Hình 07 và ghi nhận đủ `A01–A14` cùng quan sát người nghe | **PASS** |
| Ghi nhận Decision Log `D20–D26` (tách rõ phần đã xác nhận vs. đề xuất chờ duyệt) | **PASS** |
| **Step 10C.4** | **`Đủ điều kiện trình chủ dự án & Tech Lead nghiệm thu`** *(không tạo Gate mới)* |
| **Decision Gates hiện hành** | `Gate 1 = N/A` · `Gate 2 = APPROVED (Phase 05)` · `Gate 3 = APPROVED (token/chunking)` · `Gate 4 = PENDING` |
| **Phase 03 / Taxonomy / Artifact gốc** | `Phase 03 = IN PROGRESS` · `Taxonomy Frozen = FALSE` · `manifest.review_status = pending_human_review` |

*Dừng lại sau Step 10C.4 để chủ dự án cùng Tech Lead nghiệm thu. Không tự động chuyển sang Step 10C.5.*
