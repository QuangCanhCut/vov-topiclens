# Phương pháp luận Nghiên cứu & Phân tích Dữ liệu Giai đoạn 03 (`vov_data_analysis`) — VOV-TopicLens

- **Phiên bản tài liệu:** `1.0.0`
- **Trạng thái:** Approved Design Baseline (Đã phê duyệt phương pháp; Chưa chạy EDA thực tế; Gates 1–4 `pending`)
- **Tham chiếu liên kết:** [`architecture.md`](architecture.md) · [`implementation_plan.md`](implementation_plan.md) · [`research/research_questions.md`](../../research/research_questions.md)

---

## 1. Phân tầng Phương pháp Nghiên cứu & Quy tắc Ngưỡng

Để tránh nhầm lẫn giữa mô tả số liệu thô, khám phá giả thuyết và kết luận nghiên cứu chính thức, Phase 03 tách rạch ròi **7 tầng hoạt động**:

| Tầng | Bản chất khoa học | Đại diện trong Phase 03 | Giá trị chứng minh |
| --- | --- | --- | --- |
| **1. Descriptive Statistics** | Mô tả chính xác phân bố kho dữ liệu hiện có (tần suất, mean, std, percentiles) | `corpus_stats`, `transcript_stats`, `token_analysis`, `audio_stats` | Sự thật mô tả trên snapshot `2.611` bản ghi (không suy diễn vượt mẫu) |
| **2. Data Quality Audit** | Kiểm toán toàn vẹn, phát hiện bất thường và đo sai số hệ thống | `loader` (`verify_published_outputs`), `dedup_audit`, `category_audit` | Đủ sức buộc dừng hoặc yêu cầu chạy lại Phase 02 (**Gates 1 & 2**) |
| **3. Statistical Inference** | Kiểm định tương quan/khác biệt có ước lượng ý nghĩa thống kê | Tương quan `Pearson r` / `Spearman ρ` giữa audio & text (`audio_stats`) | Kiểm chứng giả thuyết tương quan âm thanh–văn bản |
| **4. Exploratory Analysis** | Phân tích thăm dò xu hướng nhiễu ASR, độ lệch biên tập, template | `asr_analysis` (phân tầng CER/WER proxy, tìm tiền tố/hậu tố lặp) | Sinh giả thuyết cho `RQ5` và lọc nhiễu tiền xử lý topic |
| **5. Unsupervised Topic Discovery** | Khám phá cấu trúc cụm ngữ nghĩa ẩn không nhãn | `topic_discovery` (TF-IDF + K-Means + NMF trên 2.521 cụm) | Gợi ý chủ đề ứng viên; **không** tự cấu thành nhãn đúng |
| **6. Human Review** | Con người đọc mẫu đối chiếu, phân xử ca biên, diễn giải từ khóa | Gói `manual_review/` + 4 Notebooks (`01..04`) | Bắt buộc để chốt 4 Decision Gates |
| **7. Research Conclusions** | Tổng hợp bằng chứng chuyển giao sang Phase 04–08 | `eda_report.md` + bản ghi `EXP-YYYY-NNN` mới trong `research/experiment_log.md` | Chỉ chốt sau khi kết hợp kết quả định lượng và Human Review |

> **Quy tắc về ngưỡng:** Mọi ngưỡng định lượng chưa được kiểm chứng trên kho dữ liệu VOV thật (ví dụ `multiplier = 1.5`, 5 dải `cer_severity_bins`, `min_valid_duration_sec = 1.0`, ngưỡng dải rà soát dưới `[0.75, tau_verify)`, `length_ratio_extreme_bounds = [0.5, 2.0]`, `k_values = [6..16]`) đều được gắn nhãn **`[PRELIMINARY / EXPERIMENTAL]`** và **không** được diễn giải thành tiêu chuẩn cố định của hệ thống. Ngoài ra, luôn tách biệt **`technical_status`** (chạy code/xuất artifact không lỗi) với **`review_status`** (duyệt nghiên cứu ở Decision Gate).

---

## 2. Phương pháp luận Chi tiết Từng Nhiệm vụ Phân tích (Tasks 01–08)

### 2.1. Task 01 — Xác thực Toàn vẹn Đầu vào (`loader.py`)
- **What:** Kiểm định SHA-256, byte size, số dòng và schema `ProcessedRecord` trên đầu ra Phase 02 trước khi bất kỳ phép phân tích nào chạy.
- **Why:** Ngăn phân tích nhầm dữ liệu chạy thử (`trial/`), tệp hỏng, hoặc kết quả bị lệch phiên bản giữa `records_interim.meta.json` và `records_v1.jsonl`.
- **How:** Gọi `verify_published_outputs()` từ `vov_data_preprocessing.exporter` (không truyền `preprocessing.example.yaml`), kiểm tra `not summary.is_trial_run`, xác minh đường dẫn `config.paths.processed_records_path` sau khi resolve phải **khớp chính xác** với artifact `processed_jsonl` đã được `verify_published_outputs()` kiểm chứng (từ chối tình huống *xác minh A nhưng đọc B*), và parse streaming từng dòng JSONL bằng `ProcessedRecord.model_validate_json()`.
- **Input:** `data/processed/preprocessing_summary.json`, `data/processed/records_v1.jsonl`, `data/interim/records_interim.meta.json`.
- **Formula:** Kiểm tra đẳng thức chính xác SHA-256 64-hex, số dòng `line_count == summary.total_records`, `record_id == f"rec_{local_key}"`, `dedup_source_variant in {"original", "edited", "none"}`, và duy nhất khóa `len(set(local_key)) == total_records`.
- **Assumptions:** `preprocessing_summary.json` và `records_v1.jsonl` được sinh nguyên tử từ Phase 02 (`EXP-2026-003`).
- **Limitations:** Chỉ kiểm định tính toàn vẹn đối với dữ liệu đã được Phase 02 đóng gói; không tự kiểm tra lại từng tệp DOCX trên đĩa (đã làm ở Phase 02).
- **Output:** `LoadedCorpus` + `InputFingerprints`.
- **Interpretation:** Nếu pass 100%, mọi phân tích phía sau được bảo chứng trên cùng một snapshot bất biến.
- **Decision:** Cho phép chạy tiếp Steps 02–09 hay dừng ngay (`fail-fast`).
- **Downstream impact:** Dấu vân tay `InputFingerprints` được truyền thẳng vào `run_metadata.json` để Phase 04–05 đối chiếu nguồn dữ liệu.

### 2.2. Task 02 — Thống kê Kho Dữ liệu, Thiếu Dữ liệu & Tính Đủ điều kiện (`corpus_stats.py`)
- **What:** Đo độ phủ từng phương thức (`original`, `edited`, `audio`), tổ hợp **sự hiện diện file** vs **transcript sử dụng được**, phân bố/đồng xuất hiện `QualityFlag`, bản ghi quá ngắn/bất thường ký tự và quy mô mẫu đủ điều kiện cho từng phase sau.
- **Why:** Biết chính xác có bao nhiêu bản ghi/cụm thực sự đọc được nội dung cho EDA, Topic Discovery, Gold/Silver Pool, đánh giá độ bền ASR (`RQ5`) và mở rộng đa phương thức Audio (vì `file_exists=True` không đồng nghĩa có transcript dùng được).
- **How:**
  - Tách bạch 2 lớp thống kê: (a) bảng 8 tổ hợp boolean sự hiện diện file `(has_original_docx, has_edited_docx, has_audio)`; và (b) ma trận 4 nhóm khả dụng văn bản `text_usability_group ∈ {both_usable, original_only, edited_only, neither_usable}` chéo với `has_audio ∈ {True, False}` (trong đó `usable` nghĩa là file tồn tại, vượt qua trích xuất và văn bản sau `.strip()` không rỗng).
  - Tuyệt đối **không ghép hai transcript từ hai bản ghi khác nhau** thành cặp ASR (`both_usable` luôn xét trên cùng một `record_id`).
  - Tổng hợp ma trận đồng xuất hiện `F^T F` trên ma trận nhị phân 28 cờ chất lượng, đếm riêng ở cấp bản ghi và cấp cụm duy nhất (`duplicate_cluster_id`).
  - Lập danh sách rà soát thủ công cho **toàn bộ hợp duy nhất (unique union)** các bản ghi mang cờ `too_short_*` (`too_short_original`, `too_short_edited`) và `high_non_vn_ratio_*` (`high_non_vn_ratio_original`, `high_non_vn_ratio_edited`), bảo đảm mỗi bản ghi chỉ xuất hiện đúng 1 lần trong danh sách.
- **Input:** `LoadedCorpus.df` (`total_records = 2.611`, `total_clusters = 2.521`).
- **Formula:**
  - Tỷ lệ bao phủ phương thức / nhóm khả dụng: $\text{Coverage}_m = \frac{N_m}{N_{\text{total}}}$ (trả `None` nếu $N_{\text{total}} = 0$).
  - Đồng xuất hiện cờ $(i, j)$: $C_{ij} = \sum_{r=1}^{N} \mathbbI(f_i \in \text{flags}_r \land f_j \in \text{flags}_r)$.
- **Assumptions:** Các cờ `too_short_*` và `empty_*` trong `records_v1.jsonl` phản ánh đúng ngưỡng `min_char_length` hiện hành của Phase 02.
- **Limitations:** Bản ghi `too_short` vẫn có thể là tin vắn hợp lệ hoặc ngược lại bản ghi đủ dài vẫn có thể vô nghĩa do ASR sai hoàn toàn — cần kết hợp Human Review toàn bộ danh sách cờ ngắn/lỗi ký tự.
- **Output:** `CorpusStatsResult` + `corpus_modality_matrix.csv`, `corpus_usability_matrix.csv`, `quality_flags.csv`, `eligibility.csv`, `manual_review/quality_anomaly_review.csv`.
- **Interpretation:** Tách rạch ròi số bản ghi (ví dụ `2.611`) và số cụm độc lập (`2.521`) để tránh ước lượng dư số lượng mẫu độc lập khi chia tập.
- **Decision:** Xác định quy mô mục tiêu khả dụng cho `Gold Train / Val / Test` và `Unlabeled Pool` (Phase 05), đồng thời lập danh sách ứng viên `INSUFFICIENT_INFORMATION` (Phase 04).
- **Downstream impact:** Ảnh hưởng trực tiếp **Phase 04** (`vov_taxonomy` đặc tả `INSUFFICIENT_INFORMATION`), **Phase 05** (`vov_dataset` kích thước phân vùng) và **Phase 08** (`vov_evaluation` số cặp đánh giá `RQ5`).

### 2.3. Task 03 — Phân tích Độ dài Văn bản & Độ dài Token Đa mô hình (`transcript_stats.py`, `token_analysis.py`)
- **What:** Đo phân bố độ dài ký tự, whitespace units, từ tiếng Việt (khi tách từ) và subword token cho nhiều kiến trúc mô hình (PhoBERT, BamiBERT, XLM-R, và Teacher/Encoder bổ sung nếu cấu hình), kèm ước lượng tràn ngữ cảnh và số chunk.
- **Why:** Các mô hình Encoder tiếng Việt có giới hạn ngữ cảnh và yêu cầu tiền xử lý rất khác nhau:
  - **PhoBERT** (`vinai/phobert-base-v2`, `transformers`): `checkpoint_max_length = 256` token, **bắt buộc** tách từ tiếng Việt ngoài trước khi tokenize (`word_segmentation = "pyvi"` hoặc tương đương).
  - **BamiBERT** (`Qualcomm-AI-Research/BamiBERT`, theo model card chính thức trên Hugging Face): `checkpoint_max_length = 2048` token, **đầu vào văn bản thô** (`word_segmentation = "none"`, không cần tách từ ngoài). Có thể cấu hình thêm mức thử nghiệm trên CPU như `deployment_eval_cap = 512` `[EXPERIMENTAL]`, nhưng phải tách bạch hoàn toàn với `checkpoint_max_length = 2048` của checkpoint.
  - **XLM-R** (`xlm-roberta-base`, đối chứng): `checkpoint_max_length = 512` token, đầu vào thô (`word_segmentation = "none"`).
  Nếu phần lớn bản tin vượt ngưỡng ngữ cảnh của mô hình được chọn, việc cắt cụt (truncation) sẽ làm mất thông tin quan trọng ở giữa/cuối bản tin khi huấn luyện Student ở Phase 07.
- **How:**
  - `transcript_stats.py`: Tính thống kê mô tả (`mean`, `std`, `min`, `p10`, `p25`, `p50`, `p75`, `p90`, `p95`, `p99`, `max`, `IQR`) cho `char_count_*` và `word_count_*` trên cả `original` và `edited`.
  - `token_analysis.py`: Chạy 2 chế độ tách biệt:
    1. `LightweightTokenEstimator` (ước lượng nhanh = `round(word_count * multiplier)` cộng `S` special tokens, đánh dấu `is_exact = False` — chỉ dùng cho chạy thử kỹ thuật hoặc so sánh thô, **không** đủ để chốt Gate 3).
    2. `HuggingFaceExactTokenCounter` nạp tokenizer cục bộ (`local_files_only = True`, **không truncation**, đọc cả `C` với `add_special_tokens=False` và `L_total = C + S` với `add_special_tokens=True` mà **không** cộng/trừ `S` hai lần, chạy `pyvi` chỉ khi `word_segmentation == "pyvi"`, đánh dấu `is_exact = True`). Nếu thiếu tokenizer cục bộ của một mô hình ưu tiên (PhoBERT hoặc BamiBERT), ghi rõ trạng thái mô hình đó là `skipped` kèm lý do và giữ **Gate 3 ở trạng thái `pending`**.
- **Input:** `original_text`, `edited_text` từ `LoadedCorpus`, danh sách `TokenizerSpecConfig` (kèm `checkpoint_id`, `tokenizer_revision`, `word_segmentation`, `checkpoint_max_length`, `special_tokens_per_sequence`, `comparison_thresholds`, `deployment_eval_cap`, `is_priority_model`).
- **Formula:**
  - Ký hiệu chuẩn hóa (tránh cộng/trừ `special tokens` hai lần):
    - $C$: số token **nội dung** (chưa cộng special tokens, $C \ge 0$).
    - $S$: số special tokens cố định cho một chuỗi ($S \ge 0$, ví dụ $S = 2$ với `<s> ... </s>`).
    - $M$: giới hạn tối đa của cả chuỗi (`max_total_length`, ví dụ `M = 256` hoặc `2048`), với $M > S$.
    - $B = M - S$: ngân sách token nội dung tối đa trong một chunk ($B > 0$).
    - $O$: số token nội dung chồng lấn giữa các chunk liên tiếp (`overlap_tokens`), thỏa $0 \le O < B$.
  - **Overflow:** Chuỗi bị tràn khi $C + S > M$ (tương đương $C > B$). Tỷ lệ tràn đối với ngưỡng so sánh $T \in \{256, 512, 1024, 2048, 4096\}$:
    $$\text{Overflow}(T) = \frac{|\{r : C_r + S > T\}|}{N_{\text{usable}}}$$
  - **Số chunk** cho văn bản hợp lệ ($C > 0$):
    $$N_{\text{chunks}}(C) = \begin{cases} 1 & \text{nếu } C \le B \\ 1 + \left\lceil \frac{C - B}{B - O} \right\rceil & \text{nếu } C > B \end{cases}$$
    *(Kiểm chứng biên: với $M = 256, S = 2 \Rightarrow B = 254, O = 64$: khi $C = 254$ cho `1` chunk; khi $C = 255$ cho `2` chunk; văn bản $C = 0$ trả `0` chunk và không tính vào mẫu số hợp lệ).*
- **Assumptions:** `LightweightTokenEstimator` chỉ mang tính tham khảo sơ bộ (`[PRELIMINARY]`); kết luận thiết kế kiến trúc Phase 07 bắt buộc dựa trên exact tokenizer cho PhoBERT (`256`) và BamiBERT (`2048`), kèm XLM-R (`512`) nếu có.
- **Limitations:** Tách từ tiếng Việt tự động (`pyvi`) dùng cho PhoBERT có thể tách sai trên văn bản ASR thiếu dấu câu hoặc sai chính tả, dẫn tới sai khác số token giữa `original_text` và `edited_text`. Khi chưa chốt Teacher LLM cho Phase 06, chỉ được nêu ước lượng giả định sơ bộ theo từng tokenizer tham chiếu — **không** quy đổi trực tiếp số token encoder thành chi phí API/Teacher.
- **Output:** `TranscriptStatsResult`, `TokenAnalysisResult`, `transcript_lengths.csv`, `token_lengths.csv`, `token_overflow.csv`.
- **Interpretation:** Phân biệt rõ (1) khả năng bao phủ ngữ cảnh theo `checkpoint_max_length` (PhoBERT `256` vs XLM-R `512` vs BamiBERT `2048`), (2) đường cong overflow theo `comparison_thresholds` `[256, 512, 1024, 2048, 4096]`, và (3) mức thử nghiệm CPU `deployment_eval_cap` (nếu cấu hình).
- **Decision (**Decision Gate 3**):** Chọn chiến lược chia đoạn (`chunking` + pooling/aggregation) cho PhoBERT (`256`), phương án long-context BamiBERT (`2048`) hay mức cắt thử CPU cho Phase 07.
- **Downstream impact:** **Phase 06** (`vov_teacher` tham khảo độ dài văn bản khi thiết kế prompt), **Phase 07** (`vov_student/encoder/` chunking & chọn backbone), **Phase 08** (`vov_evaluation` chi phí suy luận CPU tỷ lệ thuận với số chunk và độ dài context).

### 2.4. Task 04 — Phân tích Thời lượng Audio & Tương quan Âm thanh–Văn bản (`audio_stats.py`)
- **What:** Đo phân bố thời lượng (giây), tốc độ nói ước lượng và tương quan giữa thời lượng audio với độ dài transcript trên toàn bộ audio hợp lệ (`2.151` tệp theo baseline).
- **Why:** Phát hiện các ca transcript ASR bị mất chữ giữa chừng (audio dài nhưng text cực ngắn), phát hiện audio rỗng/hỏng header, và kiểm tra tính khả thi cho hướng nghiên cứu đa phương thức trong tương lai.
- **How:** Đọc tuần tự audio đã đạt `integrity_passed=True` bằng `mutagen` (ưu tiên), dùng `ffprobe` làm fallback nếu `mutagen` không đọc được và `ffprobe` có trên `PATH`; tính `words_per_minute`, `chars_per_second`, hệ số tương quan `Pearson r` và `Spearman ρ`, lọc outlier bằng `IQR`.
- **Input:** `audio_rel_path`, `char_count_original`, `word_count_original` của các bản ghi `has_audio=True` & `integrity_passed=True`.
- **Formula:**
  - $\text{WPM} = \frac{\text{word\_count\_original}}{d / 60}$ (chỉ tính khi $d \ge d_{\min}$ `[PRELIMINARY = 1.0s]` và `word_count_original > 0`).
  - Tương quan thứ hạng Spearman $\rho$ (ít nhạy với outlier lệch phải hơn Pearson $r$).
- **Assumptions:** Tốc độ nói trung bình phát thanh viên tiếng Việt dao động tương đối ổn định; sai lệch lớn bất thường thường phản ánh nhạc nền dài, khoảng lặng kéo dài hoặc lỗi ASR cắt đoạn.
- **Limitations:** Thiếu `ffprobe` trên môi trường chưa cài FFmpeg có thể khiến một tỷ lệ nhỏ định dạng ngoài MP3 tiêu chuẩn không probe được nếu `mutagen` không hỗ trợ.
- **Output:** `AudioStatsResult`, `audio_summary.csv`, `audio_correlations.csv`.
- **Interpretation:** Giá trị `ρ` cao (ví dụ $> 0.7$) chỉ là **tín hiệu rà soát** cho thấy độ dài transcript có xu hướng đồng biến với thời lượng file âm thanh — **không** đồng nghĩa mặc nhiên là audio khớp hoàn toàn nội dung với transcript khi chưa kiểm chứng trực tiếp (vì có thể chứa nhạc hiệu, khoảng lặng dài, quảng cáo hoặc nhiều mẩu tin ghép). Các điểm lệch xa đường hồi quy cần đưa vào rà soát lỗi cắt transcript hoặc thiếu âm thanh.
- **Decision:** Xác nhận chất lượng căn chỉnh âm thanh–văn bản và độ phủ thực tế của phương thức audio.
- **Downstream impact:** Cung cấp ứng viên `INSUFFICIENT_INFORMATION` cho **Phase 04** và số liệu nền cho hướng mở rộng đa phương thức.

### 2.5. Task 05 — Kiểm toán Khử trùng lặp (`dedup_audit.py`)
- **What:** Kiểm toán toàn bộ `77` cụm nhiều thành viên (`119` cặp nội cụm theo baseline: `70×1 + 5×3 + 1×6 + 1×28`), phân biệt bản tin lặp thật với nối dây chuyền (chaining), và kiểm tra độc lập liên cụm nhằm phát hiện ứng viên nghi bỏ sót ngoài cụm Phase 02.
- **Why:** Đây là tuyến phòng thủ cốt lõi chống **data leakage** trước khi Phase 05 dùng `duplicate_cluster_id` để chia `Gold Train/Val/Test`.
- **How:**
  - **Phân biệt rành mạch 3 độ đo liên quan:**
    1. *MinHash / LSH (Phase 02)*: ước lượng gần đúng độ tương đồng Jaccard bằng chữ ký `num_perm = 128` trên tập Unicode character k-shingles (`k = 5`) của chuỗi `N = normalize_for_near_match(text, strip_punctuation=True)`.
    2. *Exact Shingle Jaccard (Phase 03 audit)*: tính chính xác $J(S_A, S_B) = \frac{|S_A \cap S_B|}{|S_A \cup S_B|}$ trên tập character k-shingles của `N` (tách bạch với giá trị ước lượng của MinHash/LSH và **không** áp dụng chặn độ dài chuỗi của Indel).
    3. *RapidFuzz verification ratio (`fuzz.ratio / 100.0`)*: được `rapidfuzz.fuzz.ratio` tính bằng **Normalized Indel Similarity** (`Indel.normalized_similarity`, khác với **Levenshtein** dùng cho CER/WER) trên chuỗi `E = normalize_for_exact_match(text)` (giữ dấu câu): $\text{Ratio}(E_A, E_B) = \frac{\text{fuzz.ratio}(E_A, E_B)}{100.0} \in [0, 1]$.
  - **Kiểm toán nội cụm (100% toàn bộ cụm `size >= 2`):** Tính toàn bộ `m(m-1)/2` cặp trong từng cụm (`119` cặp với baseline `77` cụm): `min_ratio`, `mean_ratio`, `direct_edge_density`. Nếu `min_ratio < tau_verify` (với $\tau_{\text{verify}}$ đọc từ `preprocessing_summary.json`, baseline là `0.85`), gắn cờ `chaining_suspected = True`.
  - **Kiểm toán liên cụm (Inter-cluster scan):**
    - Giữ **đủ mọi biến thể `exact_text_hash` khác nhau** bên trong các cụm `near` làm đại diện biến thể (không đồng nhất số `exact_text_hash` duy nhất với số `duplicate_cluster_id`), đồng thời ghi rõ số đại diện giữ lại và số cụm gốc.
    - Loại bỏ hoàn toàn bộ lọc cứng "lệch độ dài 25%" (vốn có thể bỏ sót cặp hợp lệ, ví dụ chuỗi dài `74` và `100` ký tự trong đó chuỗi ngắn là tiền tố của chuỗi dài có Indel similarity $= 2\times 74 / 174 \approx 0.8506 \ge 0.85$!).
    - Chỉ bỏ cặp khỏi nhánh `fuzz.ratio` khi sử dụng chặn trên toán học chính xác của Indel: với $m = |E_A|, n = |E_B|$, nếu $m = 0$ hoặc $n = 0$ thì xử lý riêng (trả `0.0` nếu một rỗng một khác rỗng, không so sánh gộp), còn khi $m, n > 0$ chỉ bỏ qua nếu $\frac{2\min(m, n)}{m + n} < \tau_{\min}$ (với $\tau_{\min} = 0.75$ `[PRELIMINARY]`). **Không** dùng chặn này cho nhánh Exact Shingle Jaccard.
    - Thống nhất phân tích 2 dải tách biệt đối với cặp khác `duplicate_cluster_id`:
      - Dải rà soát dưới ngưỡng **`[0.75, tau_verify)`** (hiện `[0.75, 0.85)`, `[PRELIMINARY]` cho cận dưới `0.75`): đánh giá vùng xám biên gần ngưỡng xác minh của Phase 02.
      - Dải trên ngưỡng **`>= tau_verify`** (hiện `>= 0.85`): liệt kê **ứng viên nghi bỏ sót (suspected missed candidates)**.
    - Luôn báo cáo rõ: mẫu số tổng cặp liên cụm lý thuyết, số cặp bị loại bởi chặn Indel toán học, số cặp thực tế được tính `fuzz.ratio`, và giới hạn độ phủ nếu người dùng chọn chế độ lấy mẫu hoặc quét nhanh.
- **Input:** `LoadedCorpus`, ngưỡng $\tau_{\text{verify}}$ và `near_dup_lsh_threshold` kế thừa từ `preprocessing_summary.json`.
- **Formula:**
  - Mật độ cạnh trực tiếp trong cụm kích thước $m$: $\text{Density} = \frac{|\{(i,j): \text{Ratio}(E_i, E_j) \ge \tau_{\text{verify}}\}|}{m(m-1)/2}$.
  - Chặn trên toán học Indel ($m, n > 0$): $\text{Ratio}(E_A, E_B) \le \frac{2\min(m, n)}{m + n}$.
- **Assumptions:** Nếu hai chuỗi $E_A, E_B$ có $\frac{2\min(m, n)}{m + n} < \tau_{\min}$ thì về mặt toán học Indel similarity **chắc chắn** nhỏ hơn $\tau_{\min}$ — không thể mất bất kỳ cặp nào thuộc `[tau_min, 1.0]` ở nhánh `fuzz.ratio`.
- **Limitations:** Cặp khác cụm đạt `fuzz.ratio >= tau_verify` chỉ là **ứng viên nghi bỏ sót** — không tự kết luận nguyên nhân do MinHash/LSH hay khẳng định hai bản tin giống nhau nếu chưa kiểm chứng shingle Jaccard/MinHash và đọc nội dung; **hai bản tin cùng chủ đề chưa đủ để chứng minh là cùng một bản tin trùng lặp**.
- **Output:** `DedupAuditResult`, `dedup_multi_clusters.csv`, `dedup_intercluster_summary.csv`, `manual_review/dedup_*.csv`.
- **Interpretation:** Kiểm tra nhóm rà soát thủ công bắt buộc nội cụm (= hợp duy nhất của `1` cụm size 8, `1` cụm size 4, `5` cụm size 3 và toàn bộ `10` cụm `near`, **không** áp trần lấy mẫu) cộng với các cặp ứng viên nghi bỏ sót $\ge \tau_{\text{verify}}$ và mẫu vùng `[0.75, tau_verify)`.
- **Decision (**Decision Gate 2**):** Giữ nguyên cụm Phase 02 hiện hành hay điều chỉnh `near_dup_lsh_threshold` / `near_dup_verify_ratio` và chạy lại Phase 02 bằng `--from-interim` (hợp lệ khi chỉ đổi tham số `deduplication.*`).
- **Downstream impact:** Quyết định trực tiếp tính hợp lệ chống rò rỉ dữ liệu của **Phase 05 (`vov_dataset`)**.

### 2.6. Task 06 — Kiểm toán Danh mục Hiện có (`category_audit.py`)
- **What:** Khảo sát xem cột `visible_cells` trong `manifest.jsonl` có chứa nhãn danh mục cũ khả dụng không (Tầng 1 Probe), và kiểm toán độ phủ, mất cân bằng, tính nhất quán nhãn cũ nếu tồn tại (Tầng 2 Audit).
- **Why:** Trả lời nửa đầu của **`RQ1`** (*"Các nhãn danh mục hiện có trên hệ thống đáng tin cậy đến mức nào?"*) và giải quyết **Decision Gate 1** xem có cần chạy lại Phase 02 `fresh` để trích xuất `existing_category` hay không.
- **How:**
  - Phân biệt rõ **6 trạng thái kiểm toán (`CategoryAuditStatus`)**:
    1. `not_probed`: Chưa thực hiện probe `manifest.jsonl` (ví dụ chạy chỉ riêng module khác).
    2. `manifest_missing`: Cấu hình yêu cầu probe nhưng không tìm thấy/thiếu `manifest.jsonl` cục bộ.
    3. `candidate_found`: Phát hiện cột trong `visible_cells` có khả năng chứa nhãn (theo thống kê cấu trúc/tín hiệu cột) nhưng chưa xác nhận được ý nghĩa thực tế hoặc chất lượng nhãn.
    4. `confirmed_unavailable_in_source`: Đã đọc read-only `manifest.jsonl` qua `load_manifest_records()` và xác nhận `visible_cells` không có trường danh mục phù hợp; tổng hợp cấu trúc ẩn danh theo `cell_index` (cardinality, tỷ lệ xuất hiện, tỷ lệ nhiều dòng, độ dài min/median/max — **tuyệt đối không** xuất chuỗi thô), đánh dấu audit nhãn cũ là **`N/A`**, và đề xuất thu hẹp `RQ1`.
    5. `available_low_quality`: Khi `existing_category_enabled=true`, đã trích xuất nhưng độ phủ thấp, mất cân bằng cực đoan hoặc nhiễu/mâu thuẫn nội cụm cao.
    6. `available_usable`: Khi `existing_category_enabled=true`, tính coverage, Gini / Max-Min imbalance ratio, số lớp đuôi dài, độ nhất quán nội cụm `duplicate_cluster_id`, và rút mẫu phân tầng vào `manual_review/` để đo tỷ lệ nhiễu nhãn (`RQ1`).
- **Input:** `LoadedCorpus`, read-only `manifest.jsonl` (nếu bật probe).
- **Formula:**
  - Đặt $C_{\text{labeled\_multi}} = \{c : |c| \ge 2 \land \forall r \in c,\ \text{category}_r \text{ hợp lệ khác null/rỗng}\}$ (tử số và mẫu số dùng **chính xác cùng một tập**).
  - Độ nhất quán nội cụm (trả `None` nếu $|C_{\text{labeled\_multi}}| = 0$):
    $$\text{ClusterConsistency} = \frac{|\{c \in C_{\text{labeled\_multi}} : |\text{distinct\_labels}(c)| = 1\}|}{|C_{\text{labeled\_multi}}|}$$
  - Imbalance ratio: $\frac{\max_k n_k}{\min_k n_k}$ trên các lớp có $n_k > 0$ (trả `None` nếu số lớp $n_k > 0$ bằng `0`).
- **Assumptions:** Thăm dò cấu trúc `visible_cells` chỉ ghi thống kê cấu trúc ẩn danh, không tiết lộ nội dung nhạy cảm ra ngoài máy cục bộ.
- **Limitations:** Nếu Decision Gate 1 quyết định kích hoạt `existing_category`, **không dùng được `--from-interim`** của Phase 02 (vì `compute_extraction_config_fingerprint()` và `compute_source_verification_fingerprint()` trong Phase 02 gắn chặt với cấu hình `existing_category`) mà **bắt buộc chạy lại Phase 02 ở chế độ `fresh`**.
- **Output:** `CategoryAuditResult`, `category_probe_structure.csv` (hoặc `category_distribution.csv`).
- **Interpretation:** Tách biệt rành mạch giữa *chưa probe* (`not_probed`), *thiếu manifest* (`manifest_missing`), *có cột ứng viên chưa xác nhận chất lượng* (`candidate_found`), *xác nhận nguồn không có nhãn* (`confirmed_unavailable_in_source`), *có nhãn nhưng chất lượng thấp* (`available_low_quality`) và *khả dụng* (`available_usable`).
- **Decision (**Decision Gate 1**):** Chạy lại Phase 02 `fresh` để lấy `existing_category` hay đánh dấu `N/A` và thu hẹp `RQ1` — **phải hoàn thành Gate 1 trước khi khóa snapshot cho Gate 2**.
- **Downstream impact:** **Phase 04** (`vov_taxonomy` có thể đối chiếu nhãn cũ hoặc thiết kế mới hoàn toàn) và tài liệu `research/research_questions.md`.

### 2.7. Task 07 — Phân tích Chất lượng Transcript & Độ lệch ASR (`asr_analysis.py`)
- **What:** Phân tích thống kê các chỉ số cặp (`pair_char_similarity`, `pair_cer_proxy`, `pair_wer_proxy`, `pair_length_ratio`), lặp từ, ký tự bất thường và mẫu câu template phát thanh trên tập `has_paired_transcripts=True` (`2.563` cặp).
- **Why:** Định lượng mức nhiễu/sai lệch giữa bản ASR gốc và bản biên tập trong kho dữ liệu thực tế cho **`RQ5`** và lập mẫu cho con người phân biệt đâu là lỗi ASR thực sự, đâu là chỉnh sửa biên tập nội dung.
- **How:** Phân tầng cặp theo **5 mức `[PRELIMINARY]` của `pair_cer_proxy`**: `clean_or_near_exact` ($[0, 0.02)$), `minor_asr_or_edits` ($[0.02, 0.10)$), `moderate_divergence` ($[0.10, 0.25)$), `heavy_divergence` ($[0.25, 0.50)$), `extreme_or_rewrite` ($\ge 0.50$), đồng thời tách riêng nhóm có `pair_length_ratio` cực đoan (`< 0.5` hoặc `> 2.0` `[PRELIMINARY]`); so sánh ghép cặp `word_repetition_ratio_original` vs `edited` và `non_vietnamese_char_ratio_original` vs `edited`; trích xuất tiền tố/hậu tố lặp thường xuyên (`template_edge_chars = 160`) và rút mẫu phân tầng vào `manual_review/`.
- **Input:** `LoadedCorpus.df` lọc `has_paired_transcripts == True`.
- **Formula:** Kế thừa công thức từ `vov_data_preprocessing/quality.py`: $\text{CER}_{\text{proxy}} = \frac{d_{\text{char}}(E, O)}{|E|}$, $\text{WER}_{\text{proxy}} = \frac{d_{\text{word}}(E, O)}{|E_{\text{words}}|}$, với $E = \text{edited}$ làm reference.
- **Assumptions:** Sự khác biệt giữa `original` và `edited` là tổng hợp của lỗi ASR và biên tập văn phong/rút gọn.
- **Limitations (Cảnh báo bắt buộc):** **Không sử dụng `pair_cer_proxy` và `pair_wer_proxy` như chỉ số đánh giá độ chính xác tuyệt đối của hệ thống ASR**, và bản thân `CER/WER proxy` cũng chỉ là **tín hiệu rà soát** (screening signal), không được tự ý kết luận nguyên nhân sai lệch là do ASR hay do biên tập nếu chưa rà soát thủ công mẫu ở Step 07.
- **Output:** `AsrAnalysisResult`, `asr_divergence_summary.csv`, `asr_template_patterns.csv`, `manual_review/asr_divergence_samples.csv`.
- **Interpretation:** Khi `pair_length_ratio ≈ 1.0` nhưng `pair_cer_proxy` nhỏ/vừa, tín hiệu thường nghiêng về sai lệch dấu thanh/tên riêng/từ đồng âm ASR; khi `pair_length_ratio` rơi vào vùng cực đoan (`< 0.5` hoặc `> 2.0`), cần ưu tiên kiểm tra cắt/thêm đoạn biên tập.
- **Decision:** Xác nhận nhu cầu sử dụng character n-gram cho baseline TF-IDF và huấn luyện có nhiễu ASR ở Phase 07–08; quyết định danh sách template cần lọc khi chạy Topic Discovery (chỉ sử dụng thông tin template cục bộ đã rà soát sạch tên riêng/PII).
- **Downstream impact:** **Phase 06** (cảnh báo nhiễu prompt Teacher), **Phase 07** (`vov_student` robustness features), **Phase 08** (`vov_evaluation/robustness` phân tầng đánh giá `RQ5`).

### 2.8. Task 08 — Khám phá Chủ đề Không giám sát (`topic_discovery.py`)
- **What:** Chạy phân cụm chủ đề không giám sát (`TF-IDF` + `K-Means` + `NMF`) ở cấp đại diện cụm (`2.521` cụm đầu vào), khảo sát nhiều giá trị `K`, đo Silhouette Score, Reconstruction Error và Multi-seed Stability để đề xuất tập chủ đề ứng viên cho Phase 04.
- **Why:** Đảm bảo bộ nhãn chủ đề ở Phase 04 phản ánh đúng phân bố nội dung thực tế của VOV, đồng thời phát hiện sớm các dạng thể loại phát thanh (`content_type`) dễ bị trộn lẫn với chủ đề nội dung (`primary_topic`).
- **How:** Chọn 1 đại diện/cụm (`edited_first`, lọc theo `min_char_length`), thống kê đầy đủ **số cụm đầu vào (`total_clusters_input`), số cụm được sử dụng (`clusters_used`), số cụm bị loại (`clusters_excluded`) kèm từng lý do (`no_usable_text`, `below_min_char_length`, `empty_after_template_removal`)**; loại stopwords + broadcast templates cấu hình được; chạy `TfidfVectorizer(ngram_range=(1,2))`; chạy song song `KMeans` và `NMF` cho từng `K ∈ k_values`; xuất Top-K keywords và tài liệu đại diện gần tâm vào `manual_review/`.
- **Input:** `LoadedCorpus` (đại diện duy nhất theo `duplicate_cluster_id`), `TopicDiscoveryConfig`.
- **Formula:**
  - Silhouette trung bình: $s(i) = \frac{b(i) - a(i)}{\max(a(i), b(i))}$.
  - **Topic Stability qua đối sánh một-một (1-to-1 matching):** Chốt duy nhất thuật toán **Hungarian (`scipy.optimize.linear_sum_assignment`)** tìm song ánh $\pi \in S_K$ tối đa hóa tổng độ tương đồng Jaccard của tập Top-K từ khóa $W_c$ giữa hai seed $(s_1, s_2)$:
    $$\text{Stability}(K) = \max_{\pi \in S_K} \frac{1}{K} \sum_{c=1}^{K} \frac{|W_{c}^{(s_1)} \cap W_{\pi(c)}^{(s_2)}|}{|W_{c}^{(s_1)} \cup W_{\pi(c)}^{(s_2)}|}$$
- **Assumptions:** Cụm trùng lặp đã được kiểm toán ổn định ở Gate 2; bản `edited` (khi có) phản ánh sạch hơn từ khóa chủ đề nhưng không làm sai lệch chủ đề gốc của bản ghi.
- **Limitations:** Không giám sát trên TF-IDF thiên về nhóm từ khóa bề mặt (lexical overlap), có thể gom các bản tin khác chủ đề nhưng dùng chung văn phong phát thanh (ví dụ cùng là "tổng hợp tin tức" = `content_type` thay vì `primary_topic`). **Không chốt taxonomy tại Phase 03.** Top keywords và đại diện có thể chứa tên riêng/địa danh cục bộ — giữ bản đầy đủ trong `manual_review/` git-ignored và rà soát PII trước khi đưa bất kỳ ví dụ tổng hợp nào vào tài liệu Git.
- **Output:** `TopicDiscoveryResult`, `topic_model_selection.csv`, `topic_top_keywords.csv`, `manual_review/topic_representatives.csv`.
- **Interpretation:** Giá trị `K` có Silhouette/Stability cao chỉ là điểm tham chiếu gợi ý; ý nghĩa thực sự của chủ đề phải do con người đọc trực tiếp bảng CSV từ Step 08 (`topic_model_selection.csv`, `topic_top_keywords.csv`, `manual_review/topic_representatives.csv`) để chốt **Gate 4**, còn Notebook 04 ở Step 10 chỉ phục vụ trực quan hóa & diễn giải bổ sung.
- **Decision (**Decision Gate 4**):** Đề xuất danh sách chủ đề ứng viên ban đầu chuyển sang Phase 04 (`vov_taxonomy`) để thiết kế guideline và chạy đo IAA thí điểm.
- **Downstream impact:** Đầu vào trực tiếp của **Phase 04 (`vov_taxonomy/taxonomy.yaml`)**.

#### Đánh giá rủi ro Gold Test Leakage khi chạy Topic Discovery trên toàn bộ corpus & Cách kiểm soát
- **Rủi ro nghiên cứu & Giới hạn còn tồn tại:** Nếu chạy khám phá chủ đề trên toàn bộ `2.521` cụm (bao gồm cả những cụm sau này sẽ rơi vào tập `Gold Test`), việc con người đọc từ khóa và mẫu đại diện để thiết kế taxonomy tạo ra *conceptual/design leakage* (mức độ tổng quát hóa ngoài phân phối của `Gold Test` hơi bị lạc quan hóa nhẹ về mặt thiết kế bộ nhãn). Cần ghi nhận trung thực giới hạn phương pháp luận này trong luận văn/báo cáo thay vì tuyên bố `Gold Test` hoàn toàn chưa từng được nhìn thấy ở cấp khái niệm.
- **Biện pháp kiểm soát bắt buộc (tách biệt grouping vs stratification):**
  1. **Chỉ diễn giải ở mức khái niệm vĩ mô (macro-level):** Dùng Top keywords và tối đa `3–5` mẫu đại diện mỗi cụm chỉ để xác định tên lớp chủ đề (`primary_topic`) và thể loại (`content_type`), không tinh chỉnh quy tắc gán nhãn riêng cho từng bản tin cụ thể.
  2. **Cấm mang nhãn/từ khóa TF-IDF sang Phase 05–07:** Tuyệt đối không dùng nhãn cụm K-Means/NMF hay từ khóa TF-IDF của Phase 03 làm feature huấn luyện, pre-annotation hay tiêu chí lọc mẫu `Gold Test`.
  3. **Tách `duplicate_cluster_id` (grouping) khỏi biến phân tầng (stratification):** Ở Phase 05, `duplicate_cluster_id` chỉ đóng vai trò **biến nhóm (group key)** để bảo đảm mọi bản ghi cùng cụm luôn rơi về đúng một split (`Train`, `Val` hoặc `Test`). **Biến phân tầng (stratification variable)** để giữ cân bằng phân phối là biến thuộc tính độc lập (ví dụ nhãn Gold sơ bộ ở tập gán nhãn, hoặc độ dài/phương thức ở Unlabeled Pool) — không bao giờ dùng `duplicate_cluster_id` làm biến phân tầng.
  4. **Giới hạn truy cập `manual_review/topic_representatives.csv`:** Chỉ giữ cục bộ để đọc trong Gate 4, không lưu danh sách `local_key` này làm cấu hình cho bất kỳ phase sau nào, và sử dụng bảng mã hóa/ẩn danh cục bộ nếu chứa tên riêng.

---

## 3. Chiến lược Lấy mẫu & Quy trình Rà soát Thủ công (Human Review Protocol)

### 3.1. Chiến lược lấy mẫu tái lập (`seed = 42`)
- **Corpus Quality Anomaly (`corpus_stats`):** Rà soát **100%** danh sách hợp duy nhất (unique union) các bản ghi có cờ `too_short_*` và `high_non_vn_ratio_*` (không đếm trùng nếu bản ghi mang nhiều cờ).
- **Dedup Audit:**
  - Nội cụm: Tính **100%** tất cả `119` cặp thuộc `77` cụm nhiều thành viên; tập rà soát thủ công bắt buộc là **hợp duy nhất (union, không áp trần lấy mẫu)** của: cụm `size = 8` (`1`), cụm `size = 4` (`1`), toàn bộ `5` cụm `size = 3`, và toàn bộ `10` cụm `near`. Bổ sung mẫu phân tầng tối đa `15` cặp từ các cụm `size = 2` (`exact`).
  - Liên cụm: Rà soát **100%** ứng viên nghi bỏ sót (`>= tau_verify`) nếu số lượng khả thi (hoặc tối đa `30` ứng viên theo độ tương đồng giảm dần + phân tầng) và mẫu phân tầng tối đa `20` cặp trong dải dưới ngưỡng `[0.75, tau_verify)`.
- **ASR Analysis:** Lấy mẫu phân tầng theo **5 dải `pair_cer_proxy`** (`clean_or_near_exact`, `minor_asr_or_edits`, `moderate_divergence`, `heavy_divergence`, `extreme_or_rewrite`) cộng nhóm `pair_length_ratio` cực đoan (`< 0.5` hoặc `> 2.0`), tối đa `12–15` cặp mỗi nhóm (`[PRELIMINARY]`).
- **Category Audit (nếu kích hoạt):** Lấy mẫu phân tầng theo tần suất lớp cũ (ưu tiên cả lớp phổ biến lẫn lớp đuôi dài) để ước lượng tỷ lệ nhiễu nhãn với khoảng tin cậy rõ ràng.
- **Topic Discovery:** Rút `5` đại diện gần tâm nhất cho mỗi cụm ở các giá trị `K` ứng viên.

### 3.2. Quy trình Human Review chuẩn hóa, Bảo vệ PII & Làm mù (Blinding)
1. **Cô lập tuyệt đối & Chống lộ PII/Tên riêng:** Toàn bộ trích đoạn transcript, mẫu câu template và danh sách từ khóa thô có khả năng chứa tên riêng, địa danh cụ thể hoặc thông tin nội bộ VOV chỉ được lưu trong `artifacts/reports/eda_v1/manual_review/` (git-ignored). Không chép trực tiếp trích đoạn hay từ khóa chứa tên riêng vào các tài liệu Git (`research/`, `vov_data_analysis/docs/`); chỉ ghi thống kê tổng hợp đã rà soát sạch.
2. **Làm mù nguồn/giả thuyết khi cần:** Trong phiếu rà soát cặp dedup hoặc đánh giá nhiễu nhãn cũ, ẩn tên nhãn gợi ý hoặc trộn ngẫu nhiên các dải để người đọc không bị thiên lệch xác nhận (confirmation bias).
3. **Ghi nhận quyết định có cấu trúc:** Mọi kết luận Human Review ở 4 Decision Gates phải được ghi tóm tắt (không kèm transcript thật hoặc tên riêng nhạy cảm) vào `research/experiment_log.md` (với mã `EXP-YYYY-NNN` lấy theo ngày chạy thực tế) trước khi kích hoạt Phase 04 hoặc chạy lại Phase 02.

---

## 4. Kế hoạch Trực quan hóa (`visualization.py` & Notebooks)

| Mã hình | Tên tệp dự kiến | Loại biểu đồ | Module nguồn | Trả lời câu hỏi / Quyết định |
| --- | --- | --- | --- | --- |
| `fig_01` | `01_modality_coverage.png` | Bar chart + Stacked counts | `corpus_stats` | Tình trạng sẵn có file vs khả dụng text (`both/orig/edited/neither`) × `audio` |
| `fig_02` | `02_quality_flags_and_cooccurrence.png` | Horizontal bar + Heatmap | `corpus_stats` | Phân bố & giao thoa 28 `QualityFlag` |
| `fig_03` | `03_transcript_length_distribution.png` | Histogram + ECDF (`original` vs `edited`) | `transcript_stats` | Độ dài ký tự, whitespace words, outliers |
| `fig_04` | `04_token_overflow_comparison.png` | Grouped bar + ECDF theo tokenizer (`256/512/1024/2048`) | `token_analysis` | **Decision Gate 3** (PhoBERT `256` vs XLM-R `512` vs BamiBERT `2048`) |
| `fig_05` | `05_audio_duration_and_correlation.png` | Histogram + Scatter (`duration` vs `char_count`) | `audio_stats` | Thời lượng audio, tốc độ nói, tín hiệu bất thường |
| `fig_06` | `06_dedup_cluster_and_similarity.png` | Log-scale bar + Boxplot `fuzz.ratio/100` vs `shingle_jaccard` | `dedup_audit` | **Decision Gate 2** (chaining nội cụm & dải `[0.75, tau_verify)`) |
| `fig_07` | `07_asr_divergence_distribution.png` | KDE/Histogram `pair_cer_proxy`, `pair_wer_proxy`, `length_ratio` | `asr_analysis` | Bằng chứng `RQ5` (5 dải CER proxy & `length_ratio`) |
| `fig_08` | `08_topic_k_selection_and_sizes.png` | Dual-line curve (Silhouette / Reconstruction / Stability Hungarian) + Bar size | `topic_discovery` | **Decision Gate 4** (chọn vùng `K` ứng viên) |

---

## 5. Ma trận Ánh xạ Bằng chứng (Evidence Mapping Matrix)

| Kết quả từ Phase 03 | Phase 04 (`vov_taxonomy`) | Phase 05 (`vov_dataset`) | Phase 06 (`vov_teacher`) | Phase 07 (`vov_student`) | Phase 08 (`vov_evaluation`) | RQs |
| --- | --- | --- | --- | --- | --- | --- |
| `corpus_stats` (eligibility & `too_short`) | Định nghĩa biên `INSUFFICIENT_INFORMATION` | Kích thước tối đa `Gold` & `Unlabeled Pool` | Quy mô `Unlabeled Pool` cần gắn nhãn giả | Cân đối dữ liệu huấn luyện | Tập con đánh giá cặp | `RQ1`, `RQ3` |
| `category_audit` (probe / noise rate) | Tham chiếu hoặc loại bỏ nhãn cũ | Chiến lược phân tầng ban đầu | Kiểm tra độ đồng thuận với nhãn cũ | So sánh với nhãn yếu | Baseline tham chiếu nhãn hệ thống | `RQ1` |
| `dedup_audit` (Gate 2) | — | **Bảo chứng khóa chia nhóm theo `duplicate_cluster_id`** | Tránh trùng mẫu few-shot ↔ val | Tránh rò rỉ Train ↔ Val/Test | Tính khách quan của `Gold Test` | `RQ1`–`RQ5` |
| `token_analysis` (Gate 3) | — | — | Tham khảo độ dài văn bản khi thiết kế prompt | Chọn chunking PhoBERT `256` (`stride`) vs BamiBERT `2048` / CPU cap | Benchmark latency CPU theo số chunk | `RQ2`, `RQ4` |
| `asr_analysis` (divergence & templates) | Ghi nhận lỗi ASR thường gặp trong guideline | — | Cảnh báo template trong prompt Teacher | Chọn char n-gram & ASR robustness strategy | Phân tầng độ bền theo 5 mức CER proxy | `RQ5` |
| `topic_discovery` (Gate 4) | **Ứng viên `primary_topic` & tách `content_type`** | — | — | — | — | `RQ1` |

---

## 6. Hạn chế & Các Mối đe dọa tới Tính hợp lệ (Threats to Validity)

1. **Internal Validity:**
   - Nếu chạy exact tokenizer của PhoBERT mà thiếu bộ tách từ tiếng Việt chuẩn (`pyvi`), độ dài subword sẽ bị đo sai. *Kiểm soát:* Bắt buộc khai báo `word_segmentation` theo từng tokenizer spec trong `analysis.example.yaml`; thiếu exact tokenizer của mô hình ưu tiên (PhoBERT, BamiBERT) thì đánh dấu `skipped` và giữ Gate 3 `pending`.
   - Nếu một phần tệp audio không đọc được bằng `mutagen` khi thiếu `ffprobe`, mẫu audio tính tương quan có thể bị thiên lệch chọn lọc (selection bias). *Kiểm soát:* Báo cáo tường minh tỷ lệ thành công theo từng định dạng tệp (`.mp3`, `.m4a`, `.wav`...).
2. **Construct Validity:**
   - `pair_cer_proxy` và `pair_wer_proxy` đo độ khác biệt với bản `edited` (vốn đã qua biên tập văn phong và cắt gọn) chứ không phải bản ghi âm chuẩn nguyên văn — chỉ là **tín hiệu rà soát**, không được xem là độ chính xác tuyệt đối của ASR engine.
   - Tương quan audio–text cao chỉ là tín hiệu rà soát tổng thể, không bảo đảm từng cặp khớp nội dung 1-1 nếu chưa nghe/đọc kiểm tra.
   - `Silhouette Score` và `Reconstruction Error` chỉ đo tính tách biệt hình học trong không gian TF-IDF, không bảo đảm tự động chất lượng ngữ nghĩa của chủ đề nếu thiếu Human Review.
   - Khám phá chủ đề trên toàn bộ corpus trước khi chia tập Phase 05 tạo ra rủi ro *conceptual leakage* nhẹ cho `Gold Test`; cần ghi nhận giới hạn này và tuân thủ tuyệt đối các biện pháp kiểm soát mục 2.8.
3. **External Validity:**
   - Kho dữ liệu `2.611` bản ghi phản ánh phân bố của một đợt thu thập nội bộ từ giao diện VOV được cấp phép; các ngưỡng định lượng phát hiện ở Phase 03 cần tiếp tục theo dõi nếu mở rộng sang kênh phát thanh khác hoặc giai đoạn thu thập mới.
4. **Conclusion Validity:**
   - Không biến các ngưỡng `[PRELIMINARY / EXPERIMENTAL]` thành quy luật cứng; phân biệt rõ `technical_status` (chạy test/code thành công) với `review_status` (duyệt nghiên cứu trên dữ liệu thật); chỉ đưa ra kết luận sau khi đối chiếu kết quả thống kê với mẫu kiểm tra thủ công và giữ nguyên khả năng lặp lại với `seed = 42`.
