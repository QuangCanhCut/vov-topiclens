# Phase 03 — Step 10C.3: Phân tích Độ dài, Token, Chiến lược Chunking & Nghiệm thu Decision Gate 3

*Transcript Length, Four-Method Tokenization Analysis, Chunking Strategy & Decision Gate 3 Review*

---

| Thuộc tính | Giá trị |
| --- | --- |
| **Dự án** | VOV-TopicLens |
| **Giai đoạn / Bước** | Phase 03 (`vov_data_analysis`) — Step 10C.3 (**Decision Gate 3**) |
| **Ngày chạy EDA chính thức** | `20/12/2026` *(giờ Việt Nam; UTC `2026-12-19T23:25:55.734017+00:00` → `2026-12-19T23:45:36.227293+00:00`)* |
| **Ngày chủ dự án xác nhận chiến lược & lập báo cáo** | `27/12/2026` *(kiểm chứng độc lập số liệu tổng hợp trong RAM cùng ngày)* |
| **Run ID** | `run_20261219T232555Z_180e3037` |
| **Schema / Pipeline / Seed** | `eda_schema_version = 1.1.0` · `eda_pipeline_version = 0.1.0` · `seed = 42` |
| **Git Baseline lúc chạy Official EDA (Step 10B — `20/12/2026`)** | `feat/phase-03-data-analysis` @ `dcf3f53` *(ghi nhận trong `run_metadata.json`; theo `research/experiment_log.md`, tại thời điểm chạy working tree còn có `Hotfix Revision 01` chưa commit trên `vov_data_analysis/report.py` và `tests/analysis/test_visualization_and_report.py`, do đó `dcf3f53` không tự nó đại diện đầy đủ cho toàn bộ trạng thái mã nguồn lượt chạy)* |
| **Git Baseline lúc lập báo cáo & rà soát (Step 10C.3 — `27/12/2026`)** | `feat/phase-03-data-analysis` @ `52f8a71915989c5df0da01b50c39d7fd51e592ad` |
| **Decision Gate 3** | **`APPROVED trong phạm vi chiến lược token và chunking`** *(còn 2 hạng mục `OPEN` của `D18b` theo dõi tại Phase 06)* |
| **Trạng thái Giai đoạn & Bước kế tiếp** | `Phase 03 = IN PROGRESS` · `Taxonomy Frozen = FALSE` · `Ready for Step 10C.4 = YES` |

> **Quy ước gắn nhãn bằng chứng trong báo cáo:**
> - `[OBSERVED]`: Số liệu đo trực tiếp từ gói artifact EDA chính thức `artifacts/reports/eda_v1/`.
> - `[DERIVED]`: Đại lượng suy ra bằng công thức xác định từ số liệu `[OBSERVED]` (đã kiểm tra độc lập trong RAM).
> - `[APPROVED POLICY]`: Quyết định thiết kế/giao thức đã được chủ dự án phê duyệt ngày `27/12/2026` trong phạm vi Gate 3.
> - `[EXPERIMENTAL PLAN]`: Cấu hình hoặc phép so sánh dự kiến thực hiện ở Phase 05–08 (chưa triển khai, chưa có benchmark).
> - `[PROPOSED]`: Phương án dự phòng mới dừng ở mức đề xuất, **chưa được phê duyệt**.
> - `[OPEN — PHASE 06]`: Vấn đề quản trị dữ liệu hoặc vận hành cần xác nhận riêng trước khi thực hiện tại Phase 06.

---

## 1. Tóm tắt Điều hành (Executive Summary)

Báo cáo này ghi nhận kết quả kiểm chứng độc lập các số liệu tổng hợp của nhánh độ dài văn bản (`transcript_stats`) và phân tích đầu vào 4 phương pháp (`token_analysis`), diễn giải Hình 03–04, cùng **Decision Log D14–D19** (tách riêng `D18a` và `D18b`) phục vụ nghiệm thu **Decision Gate 3** trong Phase 03 của dự án VOV-TopicLens.

- **Kết luận chính:** **`Decision Gate 3 = APPROVED trong phạm vi chiến lược token và chunking`**. Toàn bộ `33/33` artifact trong `artifacts/reports/eda_v1/` khớp SHA-256 và dung lượng byte với `eda_manifest.json` (`f7821279...41bfb0ab`); ba cờ sẵn sàng Gate 3 trong `eda_summary.json` đều bằng `True`; cả hai encoder ưu tiên (`PhoBERT-base-v2`, `BamiBERT`) và nhánh `Qwen3-8B` đều chạy `completed` với `is_exact = True` trên dữ liệu thật (`is_trial_input = false`).
- **Tóm tắt bằng chứng định lượng (`cluster_rep/preferred`, `N = 2.521` đại diện cụm, `0` văn bản zero-content):**
  - `[OBSERVED]` Phân bố độ dài văn bản lệch phải mạnh: `P50/P95/Max` theo ký tự là `2.059 / 25.311 / 90.362`, theo từ tách khoảng trắng là `469 / 5.838 / 20.670`, theo từ `PyVi` là `367 / 4.647 / 16.366`.
  - `[OBSERVED]` **PhoBERT-base-v2** (`M=256, S=2, B=254, O=64, stride=190, pyvi`): tổng `2.727.411` token nội dung (`C`), tràn `1.383/2.521` (`54,86%`), vừa một đoạn `1.138/2.521` (`45,14%`), tổng `15.120` đoạn chunk (`P95=26`, `Max=91`).
  - `[OBSERVED]` **BamiBERT** (`M=2048, S=2, B=2046, O=64, stride=1982, none`): tổng `3.452.445` token nội dung (`C`), tràn `566/2.521` (`22,45%`), vừa một đoạn `1.955/2.521` (`77,55%`), tổng `3.539` đoạn chunk (`P95=4`, `Max=11`).
  - `[DERIVED]` Độ phủ một đoạn tăng **`+32,41` điểm phần trăm** (`+32,4078 pp`); tổng số đoạn giảm **`-11.581` đoạn (`-76,59%`, ít hơn `4,27×`)**. Tuy nhiên, tổng token trước padding giữ toàn văn rất gần nhau (`3.563.987` PhoBERT vs `3.524.675` BamiBERT, lệch `1,10%`). **Không** suy diễn tốc độ CPU, RAM hay F1 từ các con số này.
  - `[OBSERVED]` **TF-IDF (`U+G`, trước khi học từ vựng):** `U = 3.302.749`, `G = 3.300.229`, `U+G = 6.602.978`, `1/2.521` văn bản (`0,04%`) không sinh đặc trưng n-gram (`vocab_or_idf_fitted = False`).
  - `[OBSERVED]` **Qwen3-8B (`H=32.768, A=64, enable_thinking=False`):** transcript thô tối đa `23.835` token; hai prompt proxy tối đa `23.888` (`zero_shot_proxy_v1`) và `23.945` (`few_shot_proxy_v1`), dư tối thiểu `8.816` và `8.759` token, tràn `0/2.521`.
- **Phân tách rõ 3 lớp trạng thái (không ghi đè lẫn nhau):**
  1. *Trạng thái bất biến của bộ artifact EDA gốc:* `technical_status = complete`, `review_status = pending_human_review` (giữ nguyên trong `eda_manifest.json`, `eda_summary.json`, `eda_report.md`).
  2. *Trạng thái quyết định Human Review:* `Gate 1 = N/A (excluded_by_project_scope)`, `Gate 2 = APPROVED với ràng buộc bắt buộc tại Phase 05`, **`Gate 3 = APPROVED trong phạm vi chiến lược token và chunking`** (kèm 2 mục `OPEN` của `D18b` theo dõi ở Phase 06), `Gate 4 = PENDING`, `Phase 03 = IN PROGRESS`, `Taxonomy Frozen = FALSE`, `Ready for Step 10C.4 = YES`.
  3. *Trạng thái triển khai mã nguồn các giai đoạn sau:* Phase 05–08 **chưa được triển khai**; chưa huấn luyện mô hình, chưa chạy inference, chưa cho phép truyền dữ liệu VOV ra ngoài môi trường nội bộ, và chưa phê duyệt Qwen3-8B làm Teacher.

---

## 2. Mục tiêu, Phạm vi & Nguyên tắc Bảo mật Nghiên cứu

### 2.1. Mục tiêu
- Đối soát độc lập tính toàn vẹn, cấu hình, phiên bản tokenizer và độ chính xác của 5 bảng CSV cùng 2 biểu đồ PNG thuộc `transcript_stats` và `token_analysis`.
- Diễn giải chính xác hai biểu đồ `03_transcript_length_distribution.png` và `04_token_overflow_comparison.png`, tách biệt phần quan sát trực quan với số chính xác trên CSV.
- Kiểm chứng các công thức trượt cửa sổ (sliding window), điều kiện biên và phép tính tổng token trước padding trong RAM.
- Lưu vết đầy đủ Decision Log **D14–D19** (tách `D18a`, `D18b`) và **2 hạng mục `OPEN` thuộc Phase 06** để bàn giao minh bạch sang Phase 05–08.

### 2.2. Phạm vi & Các hành động ngoài phạm vi
- **Trong phạm vi:** Đọc chỉ-đọc các tài liệu thiết kế Phase 03, mã nguồn liên quan (`transcript_stats.py`, `token_analysis.py`), báo cáo Step 10C.1–10C.2, và gói artifact `artifacts/reports/eda_v1/`; tính toán xác minh trong RAM bằng Python (`-B`).
- **Ngoài phạm vi (không thực hiện trong phiên này):** Không tải tokenizer hoặc trọng số mô hình; không đọc transcript VOV thô để đếm lại token; không gọi mạng, API hay GPU; không chạy lại Phase 02, EDA, notebook, benchmark hoặc chia tập; không huấn luyện hay suy luận mô hình; không chỉnh sửa mã nguồn, cấu hình, dữ liệu hay artifact `eda_v1/`; không đóng băng taxonomy và không thực thi Step 10C.4.

### 2.3. Bảo mật & Trung thực nghiên cứu
Báo cáo được biên soạn theo định hướng có thể quản lý phiên bản bằng Git: **không chứa** mã định danh bản ghi/cụm thực tế, khóa cục bộ, nội dung hay trích đoạn transcript, tên riêng từ dữ liệu nội bộ, bí mật xác thực hoặc đường dẫn tuyệt đối trên máy cá nhân. Mọi liên kết tệp đều sử dụng đường dẫn tương đối trong repository.

---

## 3. Nguồn Dữ liệu, Provenance & Kiểm chứng Toàn vẹn

### 3.1. Đối chiếu chéo 4 tệp điều khiển (`artifacts/reports/eda_v1/`)

| Kiểm tra | Kết quả thực tế `[OBSERVED]` | Ghi chú đối soát |
| --- | --- | --- |
| `eda_manifest.json` SHA-256 | `f7821279220ee745b38e5f55da14491622457db891cf57c4e006fdf441bfb0ab` | Khớp tuyệt đối mốc nghiệm thu Step 10B |
| Số lượng artifact & toàn vẹn | `33/33` tệp khớp bytes & SHA-256 | Đường dẫn tương đối an toàn, không trùng, không thoát thư mục |
| `run_id` | `run_20261219T232555Z_180e3037` | Khớp cả 4 tệp (`manifest`, `summary`, `run_metadata`, `eda_report`) |
| `technical_status` / `review_status` | `complete` / `pending_human_review` | Khớp `eda_manifest.json`, `eda_summary.json`, `eda_report.md`; `run_metadata.json` **không** có hai trường này ở cấp top-level |
| `is_trial_input` | `false` | Xác nhận dữ liệu thật trên `input_fingerprints` (3 JSON) và top-level `eda_summary.json` |
| `input_fingerprints` | Khớp cả 3 tệp JSON | `records_v1.jsonl` SHA-256 `17261c7e9a44295d209d997b5131bb5f7991b8966ec8f96a359740b46d88dce3` |
| `config_snapshot_sha256` | `e864fc50eab9131aa04ee2161840884e899bb7873c0c9b923c51a8b4a62d9560` | Khớp cấu hình chạy offline chính thức (`seed = 42`) |
| Cờ sẵn sàng Gate 3 (`eda_summary.json`) | `priority_models_exact_ready = True` · `encoder_comparison_aligned = True` · `gate3_ready_for_decision = True` | Đủ điều kiện kỹ thuật để xét duyệt Decision Gate 3 |

### 3.2. Provenance của các nhánh phân tích token

| Nhánh / Mô hình | Checkpoint & Revision | Trạng thái & Tính chính xác | Tiền xử lý / Ngữ cảnh | Dấu vân tay tài nguyên (SHA-256) |
| --- | --- | --- | --- | --- |
| `phobert_base_v2` | `vinai/phobert-base-v2` · `5fa53c5412ff8eaa68ac485d9ed891a35441e83d` | `completed` · `is_exact = True` | `pyvi` · `M=256, S=2` · `deployment_eval_cap=None` | Core: `68486c91ad64764733767b61f3ca3ef1d7a100aa36d3e602e33a9234163b3104` |
| `bamibert` | `Qualcomm-AI-Research/BamiBERT` · `57bc1340debbe4e348ec549047a763caebe4a977` | `completed` · `is_exact = True` | `none` · `M=2048, S=2` · `deployment_eval_cap=None` | Core: `46f48962f88fd30a91c9dfe445f0adab95a5b461131ba06e22ad4c5321578241` |
| `qwen3_8b` | `Qwen/Qwen3-8B` · `b968826d9c46dd6066d109eabc6255188de91218` | `completed` · `is_exact = True` | `enable_thinking=False` · `native_context=32768`, `runtime_context=None`, `A=64` | FP: `d6b4d19af5ea5099ce7a91ef600fdbc107b343273958e52ece8da4b83b83749e` |
| `tfidf` | `vi_unigram_bigram_v1` (sklearn regex analyzer) | `completed` · `vocab_or_idf_fitted=False` | Chuẩn hóa `NFC`, `ngram_range=(1, 2)` | FP: `c570bf3c5d9bab75c9c0a383ba5d22ee0949765f78c4ba561f96f713683f7cc4` |
| `lightweight_whitespace_1_5x` | `None` (estimator ước lượng) | `skipped` (`disabled_in_config`) · `is_exact = False` | Không thay thế số đo thực (`total_content_tokens=0`) | — |

### 3.3. Danh mục tệp bằng chứng đã đối soát cho Step 10C.3

| Artifact (tương đối trong `artifacts/reports/eda_v1/`) | Số dòng dữ liệu | Bytes | SHA-256 |
| --- | ---: | ---: | --- |
| `eda_summary.json` | — | `31.880` | `a6395eac017e1ba214c5589c9d4308a563173e20b412586ddcc62a727f574f65` |
| `run_metadata.json` | — | `8.471` | `abc0a55fcbd3bd46933bbcaf21caec4eed54ca73b4f5c6ff8e2676e01b73f583` |
| `eda_report.md` | — | `21.725` | `e15cb611f4507b919dcd97d61ed6666ee6723ba6a5b67aa2e79353a5e3254132` |
| `tables/transcript_lengths.csv` | `15` | `2.953` | `ed40325222c193bec725758dc6f8263364f69f184edc983a246ea4fe555fbe2b` |
| `tables/token_lengths.csv` | `20` | `4.574` | `443e46ea75030c71da59b5749ddbdc6b3a266af162e3a66802224fb0e521cc9f` |
| `tables/token_overflow.csv` | `60` | `7.478` | `db022c387c16040b95027376db945b1dd646b35a98a2cd7d7ba7c06837ffc771` |
| `tables/tfidf_ngrams.csv` | `20` | `4.783` | `c50bef090645053138d201316f935d331f8f9b6ccc930bc1ee83bf5da04ffe39` |
| `tables/qwen_prompt_budget.csv` | `15` | `4.454` | `314e1204269dcccec3a04fd231b0bdc53260fba6139d090ff6ef7f9b6e385881` |
| `figures/03_transcript_length_distribution.png` | — | `497.394` | `458796d762ec6f617c5a2765e28dadacf73522184c34fde0bd1428b5f6530b68` |
| `figures/04_token_overflow_comparison.png` | — | `392.428` | `a3c28e04c618cfb9bf150180cc3037b864f8196b57084633a2042528ba027a6c` |

---

## 4. Phân tích Độ dài Văn bản & Diễn giải Hình 03 (`transcript_lengths.csv`)

### 4.1. Phân biệt rõ mẫu số `2.521` và con số `2.506` của Gate 2
- Trong toàn bộ phiên EDA chính thức này, mọi thống kê chính của độ dài token sử dụng lát cắt **`cluster_rep/preferred` với `N = 2.521` đại diện cụm** (chọn đại diện theo khóa nội bộ ổn định của Phase 02, ưu tiên `edited` khả dụng rồi mới đến `original` khả dụng). Không cộng chồng 5 lát cắt (`record/original`, `record/edited`, `cluster_rep/original`, `cluster_rep/edited`, `cluster_rep/preferred`).
- Con số **`2.506`** từ Step 10C.2 / Gate 2 là **số nhóm chia tập dự kiến `split_group_id` trước lọc chất lượng** cho Phase 05 (sau khi nối `14` cặp `SAME` liên cụm và ghép `L10`), **không phải mẫu số đếm token** của bộ artifact hiện tại.

### 4.2. Số liệu chính xác theo CSV `[OBSERVED]`

| Lát cắt (`scope/variant`) | Đơn vị (`metric`) | Khả dụng / Đầu vào | P50 | Mean | P95 | P99 | Max | Ngoại lệ cao |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `record/original` *(Hình 03)* | `char_count` | `2.605 / 2.611` | `2.145` | `5.827,40` | `25.677,2` | `41.362,2` | `90.362` | `225` |
| `record/original` *(Hình 03)* | `word_count_whitespace` | `2.605 / 2.611` | `494` | `1.335,46` | `5.933,4` | `9.571,8` | `20.670` | `225` |
| `record/original` | `word_count_pyvi` | `2.605 / 2.611` | `380` | `1.055,12` | `4.698,0` | `7.378,0` | `16.366` | `223` |
| `record/edited` *(Hình 03)* | `char_count` | `2.569 / 2.611` | `2.121` | `5.830,60` | `25.724,2` | `41.869,4` | `90.362` | `224` |
| `record/edited` *(Hình 03)* | `word_count_whitespace` | `2.569 / 2.611` | `488` | `1.335,95` | `5.938,6` | `9.589,2` | `20.670` | `224` |
| `record/edited` | `word_count_pyvi` | `2.569 / 2.611` | `379` | `1.056,02` | `4.714,2` | `7.452,1` | `16.366` | `222` |
| **`cluster_rep/preferred`** | **`char_count`** | **`2.521 / 2.521`** | **`2.059`** | **`5.716,96`** | **`25.311,0`** | **`42.600,4`** | **`90.362`** | **`215`** |
| **`cluster_rep/preferred`** | **`word_count_whitespace`** | **`2.521 / 2.521`** | **`469`** | **`1.309,79`** | **`5.838,0`** | **`9.607,4`** | **`20.670`** | **`215`** |
| **`cluster_rep/preferred`** | **`word_count_pyvi`** | **`2.521 / 2.521`** | **`367`** | **`1.035,47`** | **`4.647,0`** | **`7.555,8`** | **`16.366`** | **`210`** |

*(Ghi chú kiểm tra độ chính xác: trong `transcript_lengths.csv`, `n_input = n_usable = n_measured = 2.521` trên `cluster_rep/preferred`; tỷ lệ `word_count_pyvi` thấp hơn `word_count_whitespace` vì `PyVi` ghép âm tiết thành từ ghép tiếng Việt.)*

### 4.3. Diễn giải trực quan Hình 03 — [03_transcript_length_distribution.png](../../artifacts/reports/eda_v1/figures/03_transcript_length_distribution.png)

- **Quan sát trực quan `[OBSERVED]`:** Hình gồm 2×2 ô (hàng trên: `char_count`; hàng dưới: `word_count_whitespace`; cột trái: histogram; cột phải: ECDF) vẽ trên lát cắt cấp bản ghi (`scope = record`, `original n = 2.605/2.611`, `edited n = 2.569/2.611`). Phân bố **lệch phải rất mạnh** (right-skewed), tập trung dày ở vùng văn bản ngắn–trung bình nhưng giữ nguyên đuôi dài tới `90.362` ký tự / `20.670` từ khoảng trắng (không cắt ngoại lệ). Đường chú giải trên biểu đồ hiển thị **P95 gộp** `25.706,2` ký tự và `5.938,3` từ khoảng trắng — khác nhẹ so với P95 từng nhánh riêng trong CSV (`25.677,2` / `25.724,2` ký tự).
- **Diễn giải & giới hạn bắt buộc:** Hai đường `original` và `edited` gần như chồng khít về mặt hình dáng phân bố độ dài; tuy nhiên, **độ dài tương tự hoàn toàn không chứng minh ASR chính xác**, vì lỗi thay từ, sai dấu, tên riêng hoặc biên tập rút gọn vẫn có thể xảy ra ở cùng mức độ dài (nội dung đánh giá sai lệch ASR sẽ thực hiện ở **Step 10C.4**).

---

## 5. Phân tích Token Encoder, Tỷ lệ Tràn & Diễn giải Hình 04

Các bảng dưới đây tách biệt chặt chẽ giữa: (a) `content_tokens` ($C$) và `total_tokens` ($L = C + S$, đã kiểm chứng $\sum L - \sum C = 2.521 \times 2 = 5.042$ cho cả hai encoder), và (b) kịch bản `scenario_kind = checkpoint` (có tính số đoạn chunk) với `scenario_kind = comparison` (so sánh tỷ lệ tràn tại các ngưỡng cố định). Riêng `scenario_kind = deployment_cap` có **`0` dòng** trong `token_overflow.csv` của lượt chạy này.

### 5.1. So sánh PhoBERT-base-v2 và BamiBERT tại `cluster_rep/preferred` (`N = 2.521`, `n_zero_content = 0`) `[OBSERVED]`

| Chỉ số | PhoBERT-base-v2 (`M=256, S=2, B=254, O=64, stride=190, pyvi`) | BamiBERT (`M=2048, S=2, B=2046, O=64, stride=1982, none`) | Chênh lệch `[DERIVED]` |
| --- | ---: | ---: | ---: |
| Tổng token nội dung $\sum C$ | `2.727.411` | `3.452.445` | `+725.034` (`+26,58%`) |
| Tổng token đầu vào $\sum L = \sum (C + 2)$ | `2.732.453` | `3.457.487` | `+725.034` (`+26,53%`) |
| `L` — P50 / Mean / P95 / Max | `385 / 1.083,88 / 4.868 / 17.240` | `496 / 1.371,47 / 6.065 / 21.646` | `C` kém `L` đúng `2` token ở mọi phân vị |
| Số văn bản tràn ($L > M$) | `1.383 / 2.521` (`54,8592%` ≈ **`54,86%`**) | `566 / 2.521` (`22,4514%` ≈ **`22,45%`**) | **`-817` văn bản** (`-32,41 pp`) |
| Số văn bản vừa 1 đoạn ($L \le M$) | `1.138 / 2.521` (`45,1408%` ≈ **`45,14%`**) | `1.955 / 2.521` (`77,5486%` ≈ **`77,55%`**) | **`+817` văn bản** (**`+32,41 pp`**) |
| Tổng số đoạn chunk $K$ (`O = 64`) | **`15.120`** | **`3.539`** | **`-11.581` đoạn** (**`-76,59%`**, ít hơn **`4,27×`**) |
| Chunk — Mean / P50 / P95 / Max | `5,9976 / 2 / 26 / 91` | `1,4038 / 1 / 4 / 11` | — |

> **Lưu ý diễn giải chênh lệch tổng token $C$:** Trên cùng tập `2.521` văn bản đại diện, pipeline tokenization của BamiBERT tạo ra nhiều hơn `26,58%` token nội dung so với pipeline PhoBERT-base-v2 kết hợp `PyVi` (`3.452.445` vs `2.727.411`). Sự khác biệt có thể liên quan đến chiến lược tách từ, từ vựng và cơ chế tokenization của từng mô hình. EDA hiện tại chưa cô lập được mức đóng góp riêng của từng yếu tố. Dù vậy, khi sử dụng đúng giới hạn checkpoint của từng encoder (`M = 2.048` vs `M = 256`), tỷ lệ văn bản vừa trong một đoạn của BamiBERT vẫn cao hơn `+32,41 pp` (`77,55%` vs `45,14%`) và tổng số đoạn giảm `4,27×` (`3.539` vs `15.120`).

### 5.2. Tỷ lệ tràn ở các ngưỡng so sánh (`comparison`) & Kiểm tra độ lệch làm tròn `[OBSERVED]` / `[DERIVED]`

| Mô hình | Ngưỡng `t` | Số tràn (`n_overflow`) | Tỷ lệ chính xác `n/2521` | Làm tròn 2 chữ số | Nhãn Hình 04 (1 chữ số) | Độ lệch làm tròn (Hình 04 − chính xác) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `phobert_base_v2` | `256` | `1.383` | `54,8592%` | `54,86%` | `54,9%` | `+0,0408 pp` |
| `phobert_base_v2` | `512` | `1.144` | `45,3788%` | `45,38%` | `45,4%` | `+0,0212 pp` |
| `phobert_base_v2` | `1.024` | `800` | `31,7334%` | `31,73%` | `31,7%` | `-0,0334 pp` |
| `phobert_base_v2` | `2.048` | `388` | `15,3907%` | `15,39%` | `15,4%` | `+0,0093 pp` |
| `phobert_base_v2` | `4.096` | `178` | `7,0607%` | `7,06%` | `7,1%` | `+0,0393 pp` |
| `bamibert` | `256` | `1.474` | `58,4689%` | `58,47%` | `58,5%` | `+0,0311 pp` |
| `bamibert` | `512` | **`1.251`** | `49,6232%` | `49,62%` | `49,6%` | `-0,0232 pp` |
| `bamibert` | `1.024` | **`929`** | `36,8505%` | `36,85%` | `36,9%` | `+0,0495 pp` |
| `bamibert` | `2.048` | `566` | `22,4514%` | `22,45%` | `22,5%` | `+0,0486 pp` |
| `bamibert` | `4.096` | `220` | `8,7267%` | `8,73%` | `8,7%` | `-0,0267 pp` |

**Cảnh báo diễn giải đối với các mốc `512`, `1.024` và `4.096` của BamiBERT:**
- Ở các dòng `comparison`, BamiBERT có **`929` văn bản vượt `1.024`** và **`1.251` văn bản vượt `512`**. Tuy nhiên, bộ EDA hiện tại **không** xuất `chunk_count_total` toàn kho cho hai mức cap này (các cột chunk để trống trong `comparison`, và `0` dòng `deployment_cap`). **Không được nội suy số đoạn** từ tỷ lệ tràn.
- Mốc **`4.096`** chỉ là ngưỡng so sánh chung trong bảng `comparison`, **không** phải giới hạn checkpoint của BamiBERT (`M = 2.048`) hay PhoBERT (`M = 256`).
- Tham số **`O = 64`** hiện là cấu hình cơ sở được chọn cho khảo sát và thử nghiệm, **chưa** được chứng minh là tối ưu.

### 5.3. Diễn giải trực quan Hình 04 — [04_token_overflow_comparison.png](../../artifacts/reports/eda_v1/figures/04_token_overflow_comparison.png)

- **Quan sát trực quan `[OBSERVED]`:** Hình gồm hai panel đặt cạnh nhau trên cùng tập đại diện `cluster_rep/preferred` (`N = 2.521`):
  - *Panel trái (Grouped bar chart):* Tỷ lệ tràn `L > t` tại `t ∈ {256, 512, 1024, 2048, 4096}`, nhãn cột làm tròn **1 chữ số thập phân** (khớp hoàn toàn bảng kiểm tra độ lệch làm tròn ở mục 5.2). Quan sát trên biểu đồ cho thấy tại cả 5 ngưỡng so sánh chung (`t ∈ {256, 512, 1024, 2048, 4096}`), tỷ lệ tràn của BamiBERT đều cao hơn PhoBERT-base-v2. *(Giả thuyết giải thích: sự chênh lệch này có thể liên quan đến khác biệt về chiến lược tách từ, từ vựng, quy tắc phân tách subword và chuẩn hóa đầu vào giữa hai pipeline tokenization; EDA hiện tại chưa cô lập được ảnh hưởng riêng của `PyVi` hay văn bản thô.)* Khi xét theo đúng giới hạn checkpoint của từng encoder (`M = 2.048` vs `M = 256`), BamiBERT vẫn giữ lợi thế độ phủ một đoạn (`77,55%` so với `45,14%`).
  - *Panel phải (ECDF trên trục hoành `log2`):* Đường tích lũy thực nghiệm của tổng token $L$, thỏa $1 - \mathrm{ECDF}(t) = \text{overflow\_rate}(t)$, kèm hai đường thẳng đứng tham chiếu tại đúng giới hạn checkpoint `M = 256` (PhoBERT) và `M = 2.048` (BamiBERT).
- **Phạm vi loại trừ trên hình:** Biểu đồ **không** bao gồm `TF-IDF`, `Qwen3-8B` và bộ ước lượng `lightweight_whitespace_1_5x` để tránh trộn đơn vị đo khác bản chất.

---

## 6. Công thức Chunking, Kiểm tra Biên & Tổng Token Trước Padding `[DERIVED]`

### 6.1. Công thức chuẩn (`vov_data_analysis/token_analysis.py`)

Gọi $C$ là số token nội dung, $S = 2$ là số special tokens (`[CLS]/[SEP]` hoặc tương đương), $M$ là giới hạn tổng token của checkpoint, $B = M - S$ là ngân sách token nội dung mỗi đoạn, $O = 64$ là số token chồng lấn (`0 \le O < B`), và $\text{stride} = B - O$:

$$L = C + S, \qquad \text{tràn khi } L > M$$

$$k(C) = \begin{cases} 0, & C = 0 \\ 1, & 0 < C \le B \\ 1 + \left\lceil \dfrac{C - B}{B - O} \right\rceil, & C > B \end{cases}$$

### 6.2. Kiểm tra điều kiện biên trực tiếp trong RAM (`estimate_chunk_count`)

Các ca dưới đây chỉ dùng để **kiểm chứng đúng logic toán học của hàm công thức**, không phải là số liệu đo lại trên transcript thật:

| Mô hình / Tham số | Ca biên $C$ | Giá trị kỳ vọng | Kết quả gọi hàm | Trạng thái |
| --- | ---: | ---: | ---: | --- |
| PhoBERT (`M=256, S=2, B=254, O=64, stride=190`) | `0` | `0` | `0` | PASS |
| PhoBERT | `254` | `1` | `1` | PASS |
| PhoBERT | `255` | `2` | `2` | PASS |
| PhoBERT | `444` (`254 + 190`) | `2` | `2` | PASS |
| PhoBERT | `445` (`254 + 191`) | `3` | `3` | PASS |
| PhoBERT (`max C` thực đo) | `17.238` | `91` | `91` | PASS |
| BamiBERT (`M=2048, S=2, B=2046, O=64, stride=1982`) | `0` | `0` | `0` | PASS |
| BamiBERT | `2.046` | `1` | `1` | PASS |
| BamiBERT | `2.047` | `2` | `2` | PASS |
| BamiBERT | `4.028` (`2046 + 1982`) | `2` | `2` | PASS |
| BamiBERT | `4.029` (`2046 + 1983`) | `3` | `3` | PASS |
| BamiBERT (`max C` thực đo) | `21.644` | `11` | `11` | PASS |

### 6.3. Tổng token trước padding theo kịch bản giữ toàn bộ đoạn `[DERIVED]`

Với tổng số đoạn $K$ và số văn bản hợp lệ $N = 2.521$ (tất cả đều có $C > 0$):

$$T_{\text{overlap}} = (K - N) \times O, \qquad T_{\text{special}} = K \times S, \qquad T_{\text{pre-pad}} = \sum C + T_{\text{overlap}} + T_{\text{special}}$$

| Mô hình | $\sum C$ | $K - N$ | $T_{\text{overlap}}$ (`O=64`) | $T_{\text{special}}$ (`S=2`) | **$T_{\text{pre-pad}}$** | Chi phí cộng thêm so với $\sum L$ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `phobert_base_v2` | `2.727.411` | `12.599` | `806.336` | `30.240` | **`3.563.987`** | `+831.534` (`+30,43%`) |
| `bamibert` | `3.452.445` | `1.018` | `65.152` | `7.078` | **`3.524.675`** | `+67.188` (`+1,94%`) |

- **Diễn giải kỹ thuật:** Dù tổng số đoạn của PhoBERT lớn hơn BamiBERT `4,27×`, tổng token trước padding của hai phương án chỉ chênh `39.312` token (`1,10%`). Phép tính này chỉ mô tả mô hình cửa sổ cố định giữ toàn bộ đoạn, **chưa** tính padding theo batch, độ phức tạp bậc hai $O(l^2)$ của self-attention, overhead kernel, chi phí tách từ `PyVi` hay cache bộ nhớ.
- **Giới hạn bắt buộc:** Tuyệt đối **không** suy ra tốc độ CPU, lượng RAM hay điểm F1 từ số token hoặc số đoạn; **không** kết luận BamiBERT nhanh hơn hay chính xác hơn PhoBERT; và **không** khẳng định đã chạy bất kỳ phép inference nào.

---

## 7. Nhánh TF-IDF + Linear SVM & Ngân sách Prompt Qwen3-8B

### 7.1. Đặc trưng n-gram TF-IDF trước khi học từ vựng (`tfidf_ngrams.csv`) `[OBSERVED]`

Tại lát cắt `cluster_rep/preferred` (`N = 2.521`, chuẩn hóa `NFC`, `analyzer = sklearn_word_regex_unigram_bigram`, **`vocab_or_idf_fitted = False`**):

| Chỉ số | Tổng cộng | P50 | Mean | P95 | Max | Văn bản 0 đặc trưng |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `unigram_count` ($U$) | **`3.302.749`** | `469` | `1.310,09` | `5.840` | `20.659` | `1 / 2.521` (`0,04%`) |
| `bigram_count` ($G$) | **`3.300.229`** | `468` | `1.309,10` | `5.839` | `20.658` | `1 / 2.521` (`0,04%`) |
| `total_ngram_count` ($U + G$) | **`6.602.978`** | `937` | `2.619,19` | `11.679` | `41.317` | `1 / 2.521` (`0,04%`) |
| `distinct_ngram_count` ($D$) | `3.005.360` | `590` | `1.192,13` | `4.414` | `12.715` | `1 / 2.521` (`0,04%`) |

- **Lưu ý kiểm chứng:** Có `1` văn bản (`0,0397%`) không sinh được unigram/bigram trước khi fit từ vựng. Báo cáo **không** tự quy trường hợp này về một bản ghi cụ thể (như bản ghi `Edited` `1` ký tự ở Step 10C.1) khi chưa có phép đối chiếu riêng. Khi huấn luyện thật trên Train, cần kiểm tra lại cả ca không có n-gram lẫn các **vector rỗng sau fit** (ví dụ do `min_df`/`max_df` cắt bỏ từ hiếm).

### 7.2. Ngân sách prompt Qwen3-8B (`qwen_prompt_budget.csv`) `[OBSERVED]`

Tại lát cắt `cluster_rep/preferred` (`N = 2.521`, `n_zero_raw = 0`, `enable_thinking = False`, `H = 32.768` (`native_context`), `runtime_context = None`, ngân sách đầu ra dự trù `A = 64`):

| Profile | `is_proxy` | Overhead P50 / Max | P50 | P95 | Max ($R$ hoặc $P$) | Yêu cầu tối đa ($P+A$) | Dư tối thiểu ($H - (P+A)$) | Tràn (`n_overflow`) |
| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `raw` | `False` | — | `552` | `6.671` | **`23.835`** | — | — | — |
| `zero_shot_proxy_v1` | `True` | `53 / 53` | `605` | `6.724` | **`23.888`** | `23.952` | **`8.816`** | **`0 / 2.521`** (`0,00%`) |
| `few_shot_proxy_v1` | `True` | `110 / 110` | `662` | `6.781` | **`23.945`** | `24.009` | **`8.759`** | **`0 / 2.521`** (`0,00%`) |

*(Tổng số token thô `R` trên `2.521` đại diện: `3.828.900`, mean `1.518,80`.)*

- **Giới hạn bắt buộc:** Overhead thực tế của `codebook` đầy đủ, định nghĩa nhãn chi tiết và nhiều ví dụ few-shot có thể lớn hơn nhiều so với `53`/`110` token của hai proxy mô phỏng. Kết quả `0/2.521` tràn **không** được dùng để khẳng định prompt thật chắc chắn vừa ngữ cảnh, **không** so trực tiếp với tỷ lệ tràn của encoder, và **không** mang nghĩa đã duyệt `Qwen3-8B` làm Teacher hay cho phép gửi dữ liệu VOV ra ngoài.

---

## 8. Decision Log Chính thức (D14–D19)

Các quyết định dưới đây được chủ dự án xác nhận ngày **`27/12/2026`** trong phạm vi nghiệm thu Gate 3.

| ID | Trạng thái | Quyết định hiện tại | Bằng chứng | Chưa triển khai / Theo dõi sau |
| --- | --- | --- | --- | --- |
| **D14** | `APPROVED POLICY` | Dùng `2.521` đại diện `cluster_rep/preferred` cho EDA hiện tại; đo lại nếu thay cách chọn đại diện, tiền xử lý hoặc tokenizer. Giữ nguyên `D09–D13`. Khi làm dataset, áp dụng `split_group_id` trước khi tạo chunk/mẫu dẫn xuất; mọi dẫn xuất kế thừa nhóm nguồn; không dùng riêng `duplicate_cluster_id` để chia tập; kiểm tra không giao nhóm với Val/Test (gồm Silver Train và ví dụ few-shot). | `eda_summary.json`, `token_lengths.csv` (`N=2.521`); Gate 2 (`2.506` là số nhóm `split_group_id` dự kiến trước lọc). | Triển khai `split_group_id` và kiểm tra giao nhóm trong code Phase 05. |
| **D15** | `APPROVED POLICY` | **PhoBERT-base-v2** + `PyVi` + Sliding Window `M=256, S=2, B=254, O=64, stride=190`, giữ mọi đoạn. Head Truncation làm đối chứng baseline. `O=0` và `O=32` chỉ đánh giá ablation tùy chọn trên `Gold Val` (sau khi huấn luyện trên `Train`) nếu đủ tài nguyên. | `token_lengths.csv`, `token_overflow.csv` (`1.383` tràn / `54,86%`, `K=15.120`, $T_{\text{pre-pad}}=3.563.987$); 6 kiểm tra biên công thức PASS. | Huấn luyện từng cấu hình trên tập Train. Thực hiện đánh giá ablation và lựa chọn cấu hình trên Gold Validation tại Phase 07–08. Không sử dụng Gold Validation để cập nhật trọng số mô hình. Giữ kín Gold Test đến khi cố định giao thức thực nghiệm. |
| **D16** | `EXPERIMENTAL PLAN` | **BamiBERT** văn bản thô (`none`) + Sliding Window `M=2.048, S=2, B=2.046, O=64, stride=1.982` (`77,55%` vừa 1 đoạn), Dynamic Padding + gom batch theo độ dài. So sánh thêm cap `1.024` trên CPU; chỉ cân nhắc `512` nếu benchmark cho thấy cần. **Chưa chọn cấu hình production.** | `token_overflow.csv` (`566` tràn / `22,45%`, `K=3.539`, `-76,59%` đoạn, $T_{\text{pre-pad}}=3.524.675$); comparison `>1.024: 929`, `>512: 1.251`. | Đếm chunk thật cho cap `1.024`/`512` (nếu thử) và benchmark CPU ở Phase 07–08. |
| **D17** | `APPROVED POLICY` | Một quyết định mỗi tài liệu. Nếu **đơn nhãn**: trung bình logits rồi softmax; đối chứng trung bình logits có trọng số theo **số token nội dung mới** của từng đoạn (không cộng lại special tokens, padding và phần chồng lấn; tổng trọng số thô bằng $C$ khi giữ toàn văn) rồi softmax. Ưu tiên loss cấp tài liệu nếu RAM cho phép; nếu train theo đoạn thì chuẩn hóa đóng góp mỗi tài liệu. Xem lại hàm đầu ra & ngưỡng nếu taxonomy đa nhãn. | Ràng buộc bảo toàn thông tin toàn văn và thiết kế tổng hợp chunk nhất quán giữa `PhoBERT` và `BamiBERT`. | Chốt đơn nhãn vs đa nhãn ở Phase 04; triển khai aggregator và loss ở Phase 07. |
| **D18a** | `APPROVED POLICY` | **TF-IDF + Linear SVM** dùng toàn văn với unigram và bigram. Chỉ fit vocabulary và IDF trên `Train`. Rà soát `n_zero_feature_docs=1` trước khi train (không tự quy về một bản ghi cụ thể). Kiểm tra vector rỗng sau fit riêng. | `tfidf_ngrams.csv` (`U=3.302.749`, `G=3.300.229`, `U+G=6.602.978`, `n_zero_feature_docs=1`, `vocab_or_idf_fitted=False`). | Cài đặt baseline Phase 07 và kiểm tra vector rỗng sau `fit` trên `Train`. |
| **D18b** | `DIRECTION + 2 OPEN` | Hướng đối chứng **Qwen3-8B trên GPU riêng**, **không** triển khai trên CPU VOV; ưu tiên toàn văn, `enable_thinking=False`. Đã đo tokenizer thực với 2 prompt proxy. **Không** coi là phê duyệt Teacher, **không** cho phép truyền dữ liệu, **không** duyệt vô điều kiện `D18`. | `qwen_prompt_budget.csv` (`raw max=23.835`, `proxy max=23.888 / 23.945`, tràn `0/2.521`, dư tối thiểu `8.816 / 8.759`). | **2 mục `OPEN` tại Phase 06** (xem Mục 9). |
| **D19** | `APPROVED POLICY` | Tập `Train` dùng để fit mô hình và cập nhật trọng số; `Gold Val` chỉ dùng để đánh giá, lựa chọn cấu hình và thực hiện ablation (không cập nhật trọng số); giữ `Gold Test` kín đến khi cố định giao thức và cấu hình thực nghiệm. Đánh giá Macro-F1, Weighted-F1, Macro-F1 theo nhóm độ dài văn bản, tác động overlap và aggregation trên cùng tài liệu & cùng phân nhóm độ dài giữa các model. Đo CPU P50/P95 trọn văn bản, throughput, peak RAM, số đoạn TB (nếu áp dụng) cho TF-IDF, PhoBERT, BamiBERT. Ghi riêng phần cứng & runtime cho Qwen GPU; **không** xếp hạng tốc độ CPU với GPU như cùng điều kiện. | Khoảng trống thực nghiệm hiện tại: token count không thay thế F1 hay latency CPU. | Triển khai harness đánh giá và benchmark ở Phase 07–08. |

---

## 9. Hai Hạng mục `OPEN` thuộc Phase 06 (Gắn với `D18b`)

| Mã | Trạng thái | Nội dung bắt buộc xác nhận tại Phase 06 |
| --- | --- | --- |
| **`OPEN-01`** | `[OPEN — PHASE 06]` | **Hạ tầng GPU & quản trị dữ liệu:** Chủ dự án và đơn vị quản lý dữ liệu phải xác nhận rõ hạ tầng GPU được phép sử dụng và phạm vi dữ liệu được phép xử lý **trước khi** đưa bất kỳ dữ liệu VOV nào ra ngoài môi trường nội bộ. Khi chưa có xác nhận: **tuyệt đối không chuyển dữ liệu thật**; chỉ cân nhắc dữ liệu tổng hợp để thử nghiệm kỹ thuật hoặc tạm hoãn phép đối chứng. Không xem kết quả trên dữ liệu tổng hợp là kết quả `Gold`. |
| **`OPEN-02`** | `[OPEN — PHASE 06]` | **Đếm lại prompt thật & phương án dự phòng tràn:** Khi có `codebook`, ví dụ và prompt thật, phải đếm lại token bằng đúng `chat_template`, dùng giới hạn $H$ hiệu lực theo runtime/checkpoint và ngân sách đầu ra $A$ phù hợp định dạng kết quả ($P + A \le H$ thì vừa). **Chính sách dự phòng đề xuất `[PROPOSED]` (chưa được phê duyệt):** giảm số ví dụ theo cấu hình định trước rồi đo lại; nếu vẫn vượt, ghi nhận `overflow` (không âm thầm cắt bỏ hay loại khỏi mẫu số), so sánh các phương án xử lý trên `Gold Val` trước khi chốt; đồng thời báo cáo độ bao phủ (`coverage`) và mẫu số so sánh nếu có ca không dự đoán được. |

---

## 10. Rủi ro, Giới hạn Nghiên cứu & Các Kết luận Cần Tránh

1. **Giới hạn của dữ liệu tổng hợp hiện tại:** Kết quả EDA phản ánh snapshot `2.521` đại diện cụm (`cluster_rep/preferred`) theo quy tắc chọn đại diện hiện tại của Phase 02; nếu thay quy tắc đại diện (ví dụ `D13`), tiền xử lý hoặc tokenizer, phải đo lại.
2. **Chưa có benchmark huấn luyện/suy luận:** Chưa thể kết luận `BamiBERT` có độ chính xác cao hơn hay inference CPU nhanh hơn `PhoBERT-base-v2`, cũng không thể kết luận `TF-IDF + Linear SVM` kém hơn encoder trên dữ liệu VOV.
3. **Không có chunk count toàn kho cho BamiBERT cap `512`/`1.024`:** Do `deployment_eval_cap = None`, chỉ có tỷ lệ tràn `comparison` (`1.251` và `929` văn bản). Phải đo trực tiếp thay vì nội suy khi thử nghiệm trên CPU.
4. **Tính chưa tối ưu của `O = 64` và tính proxy của Qwen:** `O = 64` chỉ là mốc cơ sở; hai profile `zero_shot_proxy_v1`/`few_shot_proxy_v1` chưa đại diện cho codebook đầy đủ ở Phase 06.
5. **Tách biệt phạm vi với Step 10C.4:** Hình 03 chỉ kiểm tra phân bố độ dài; đánh giá sai lệch ASR (`CER/WER proxy`), audio (`ffprobe` còn thiếu trên `PATH`) và các trường hợp ngoại lai thuộc Step 10C.4.

---

## 11. Checklist Nghiệm thu Step 10C.3 & Trạng thái Decision Gates

### 11.1. Checklist kỹ thuật

| Hạng mục | Trạng thái | Ghi chú kiểm chứng |
| --- | --- | --- |
| Baseline Git & bảo toàn thay đổi có sẵn | `PASS` | `feat/phase-03-data-analysis` @ `52f8a719...` *(mốc rà soát Step 10C.3, tách bạch với mốc chạy EDA `dcf3f53` kèm `Hotfix Revision 01` chưa commit)* |
| Toàn vẹn `eda_manifest.json` & `33/33` artifact | `PASS` | `f7821279...41bfb0ab`, `is_trial_input=false`, `technical_status=complete` |
| Đối chiếu chéo 4 tệp điều khiển & 3 cờ Gate 3 | `PASS` | `run_metadata.json` không có top-level `technical_status`/`review_status`; 3 cờ `True` |
| Đọc & đối soát đủ 5 CSV + 2 PNG (Hình 03–04) | `PASS` | Phân biệt quan sát trực quan vs CSV; kiểm tra độ lệch làm tròn `1` chữ số thập phân |
| Kiểm chứng công thức, 12 biên & tổng trước padding | `PASS` | `3.563.987` PhoBERT, `3.524.675` BamiBERT; 12/12 `estimate_chunk_count` PASS |
| Decision Log `D14–D19` (`D18a`, `D18b`) + `2 OPEN` Phase 06 | `PASS` | Đầy đủ ràng buộc, không tự duyệt truyền dữ liệu hay Teacher |
| Bảo mật & vệ sinh định dạng báo cáo | `PASS` | Không ID thật/transcript/đường dẫn máy; UTF-8 không BOM, LF |

### 11.2. Trạng thái Decision Gates sau Step 10C.3

| Decision Gate | Trạng thái hiện hành | Ghi chú |
| --- | --- | --- |
| **Gate 1** (`existing_category`) | `N/A — excluded_by_project_scope` | Không sử dụng nhãn chuyên mục cũ |
| **Gate 2** (`dedup_audit`) | **`APPROVED với ràng buộc bắt buộc tại Phase 05`** | Nghiệm thu tại Step 10C.2 (`22/12/2026`) |
| **Gate 3** (`token_analysis`) | **`APPROVED trong phạm vi chiến lược token và chunking`** | Nghiệm thu tại Step 10C.3 (`27/12/2026`); 2 mục `OPEN` của `D18b` theo dõi ở Phase 06 |
| **Gate 4** (`topic_discovery`) | `PENDING` | Chờ Step 10C.5 |

---

## 12. Kết luận

Với toàn bộ số liệu, biểu đồ, công thức biên và dấu vân tay tài nguyên đã được kiểm chứng độc lập trên gói artifact chính thức `run_20261219T232555Z_180e3037`, **Step 10C.3 hoàn tất** và **Decision Gate 3 được ghi nhận `APPROVED` trong phạm vi chiến lược token và chunking** theo phê duyệt ngày `27/12/2026` của chủ dự án.

- Trạng thái `review_status = pending_human_review` trong bộ artifact gốc `artifacts/reports/eda_v1/` vẫn được **giữ nguyên bất biến**.
- Hai hạng mục **`OPEN-01`** (hạ tầng GPU và quản trị dữ liệu) và **`OPEN-02`** (đếm lại prompt thật và dự phòng tràn) của **`D18b`** được chuyển giao nguyên trạng để xác nhận tại **Phase 06**.
- **Phase 03** tiếp tục ở trạng thái **`IN PROGRESS`** (`Taxonomy Frozen = FALSE`) và dự án **`Ready for Step 10C.4 = YES`** sau khi chủ dự án và Tech Lead rà soát báo cáo này.
