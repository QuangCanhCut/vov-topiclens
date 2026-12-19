# VOV TopicLens — Phân loại Chủ đề Phát thanh Tiếng Việt bằng AI

**VOV-TopicLens** là kho lưu trữ (repository) nghiên cứu AI ứng dụng, tập trung vào **gán nhãn dữ liệu hỗ trợ bởi LLM, tạo nhãn giả (pseudo-labeling) có kiểm soát chất lượng, và chưng cất tri thức (knowledge distillation)** cho bài toán phân loại chủ đề phát thanh tiếng Việt tối ưu tài nguyên.

> **Trạng thái dự án:** Giai đoạn 01 (`2.611` bản ghi cục bộ) và Giai đoạn 02 (`vov_data_preprocessing`: `2.611` bản ghi chuẩn hóa + `2.521` cụm chống trùng lặp, tái lập từng byte `fresh` ↔ `--from-interim`) đã **Hoàn tất**. Giai đoạn 03 (`vov_data_analysis` & `notebooks`) đã triển khai xong **Steps 01–09 (Rev 01) và Step 10A** trên dữ liệu synthetic offline (**chưa chạy EDA chính thức trên dữ liệu VOV thật**; Gate 1 `N/A`, Gates 2–4 `pending`). Các module phía sau (`Phase 04`–`Phase 09`) đang ở trạng thái **Đã lên kế hoạch** (hoặc **Bản nháp** đối với taxonomy). Đây **không** phải hệ thống vận hành chính thức (production) và không chứa số liệu thực nghiệm bịa đặt, danh mục chủ đề chốt trước hay dữ liệu nội bộ của cơ quan.

---

## 1. Bối cảnh và Động lực Nghiên cứu

Hệ thống lưu trữ phát thanh và chuyển giọng nói thành văn bản (ASR) nội bộ hiện có khoảng **2.620 bản ghi âm thanh phát thanh** cùng văn bản transcript tương ứng:

- Phần lớn bản ghi chưa có nhãn chủ đề được kiểm chứng, và một số phân loại danh mục hiện có trên hệ thống có thể chưa chính xác hoặc không đồng nhất.
- Hệ thống cung cấp tối đa ba loại tệp cho mỗi bản ghi: tệp âm thanh MP3, tệp DOCX transcript gốc do ASR sinh ra (`original`), và tệp DOCX đã chỉnh sửa (`edited`) khi có sẵn.
- Bản ghi thực tế thường chứa tạp âm môi trường, tiếng vang (reverberation), giọng nói chồng lấn và lỗi nhận dạng ASR (sai tên riêng, thiếu dấu câu, nhiễu âm tiết).

Việc gán nhãn thủ công toàn bộ kho dữ liệu tốn nhiều công sức chuyên gia, trong khi triển khai trực tiếp các mô hình ngôn ngữ lớn (LLM) trên hạ tầng máy chủ chỉ có CPU lại không khả thi về chi phí và độ trễ.

## 2. Phát biểu Bài toán

Với kho dữ liệu transcript phát thanh tiếng Việt có độ dài biến thiên, chứa nhiễu ASR và phần lớn chưa được gán nhãn (~2.620 bản ghi), dự án đặt ra ba bài toán cốt lõi:

1. Làm thế nào xây dựng được bộ taxonomy chủ đề phù hợp và tập chuẩn đánh giá không rò rỉ dữ liệu (không tách rời cặp transcript gốc/đã sửa và không lộ mẫu kiểm thử)?
2. Làm thế nào tận dụng **Teacher LLM** để gán nhãn giả cho tập dữ liệu chưa có nhãn thành tập **Silver Dataset** có kiểm soát chất lượng?
3. Làm thế nào chưng cất năng lực đó sang các **Student Model** gọn nhẹ, giữ được độ bền vững trước lỗi ASR và đáp ứng yêu cầu suy luận nhanh trên **CPU**?

## 3. Mục tiêu Nghiên cứu

- Thu thập và lập danh mục an toàn các bản ghi âm thanh và transcript thông qua công cụ chạy cục bộ được cấp phép ([`vov_data_collector/`](vov_data_collector/README.md)).
- Tiền xử lý, chuẩn hóa tiếng Việt, căn chỉnh cặp (`original` vs. `edited`) và khử trùng lặp transcript thành các tập dữ liệu nội bộ có phiên bản ([`vov_data_preprocessing/`](vov_data_preprocessing/README.md)).
- Thực hiện phân tích dữ liệu khám phá (EDA) thực nghiệm trước khi thiết kế bộ taxonomy ([`vov_data_analysis/`](vov_data_analysis/README.md)).
- Thiết kế bộ taxonomy chủ đề phát thanh tiếng Việt và tài liệu hướng dẫn gán nhãn có căn cứ dữ liệu ([`vov_taxonomy/`](vov_taxonomy/README.md)).
- Xây dựng tập **Gold Dataset** do con người kiểm chứng (Train, Validation và Test cách ly tuyệt đối) cùng tập **Silver Train** đã lọc chất lượng ([`vov_dataset/`](vov_dataset/README.md)).
- Đánh giá chuẩn (benchmark) khả năng gán nhãn cấu trúc JSON dạng zero-shot / few-shot của Teacher LLM ([`vov_teacher/`](vov_teacher/README.md)).
- Huấn luyện và so sánh các mô hình Machine Learning truyền thống, mô hình Encoder và Small Language Model (SLM) dưới các chế độ Gold-only, Silver-only và Gold+Silver ([`vov_student/`](vov_student/README.md)).
- Đánh giá chất lượng phân loại, mức giữ hiệu năng Teacher–Student, hiệu suất CPU và độ bền vững trước nhiễu ASR ([`vov_evaluation/`](vov_evaluation/README.md)).
- Xây dựng nguyên mẫu API suy luận nhẹ trên CPU và giao diện minh họa nội bộ ([`vov_deployment/`](vov_deployment/README.md)).

## 4. Hướng tiếp cận Teacher–Student Đề xuất

VOV-TopicLens tách biệt **năng lực gán nhãn** (chạy offline) và **tính gọn nhẹ khi triển khai** (chạy CPU):

1. **Giai đoạn Teacher (Gán nhãn Offline):** Một Teacher LLM dung lượng lớn (chạy cục bộ hoặc qua nhà cung cấp được tổ chức phê duyệt — chưa chốt mô hình) gán nhãn cho **Unlabeled Training Pool** đã khử trùng lặp bằng prompt có phiên bản xuất JSON có cấu trúc, chỉ tinh chỉnh prompt trên **Gold Validation**.
2. **Kiểm soát Chất lượng:** Nhãn giả thô được kiểm tra tính hợp lệ schema, lọc theo độ tin cậy / tính nhất quán và kiểm tra mẫu thủ công để tạo **Silver Train**.
3. **Giai đoạn Student (Chưng cất & Huấn luyện Gọn nhẹ):** Các Student Model nhỏ gọn được huấn luyện trên Gold-only, Silver-only và Gold+Silver thông qua hard-label knowledge distillation (và tùy chọn soft-label hoặc rationale-based distillation nếu khả dụng).
4. **Mục tiêu Triển khai:** Student Model tốt nhất hướng tới suy luận CPU độ trễ thấp, không phụ thuộc API LLM bên ngoài khi vận hành.

## 5. Kiến trúc Hệ thống

```mermaid
flowchart TD
    A["Giao diện VOV được cấp phép (Giai đoạn 01: Hoàn tất)"] --> B["vov_data_collector (Playwright + SQLite)"]
    B --> C["Kho dữ liệu thô cục bộ: audio + DOCX gốc/đã sửa (Git-ignored)"]
    C --> D["Giai đoạn 02: vov_data_preprocessing (Hoàn tất: 2.611 bản ghi, 2.521 cụm)"]
    D --> E["Giai đoạn 03: vov_data_analysis & notebooks (Đang triển khai: Step 01–10A synthetic)"]
    E --> F["Giai đoạn 04: vov_taxonomy Bản nháp -> v1.0 (Kế hoạch)"]
    D --> G["Giai đoạn 05: vov_dataset & Chia tập chống rò rỉ (Kế hoạch)"]
    F --> G
    G --> H["Gold Train / Gold Val / Gold Test (Con người kiểm chứng)"]
    G --> I["Unlabeled Training Pool"]
    I --> J["Giai đoạn 06: vov_teacher LLM Pseudo-Labeling (Kế hoạch)"]
    H -.->|"Chỉ tinh chỉnh prompt trên Gold Val"| J
    J --> K["Silver Train đã lọc chất lượng"]
    H -->|"Gold Train"| L["Giai đoạn 07: vov_student & Distillation (Kế hoạch)"]
    K -->|"Silver Train"| L
    L --> M["Giai đoạn 08: vov_evaluation & Độ bền ASR (Kế hoạch)"]
    H -->|"Gold Test khóa tuyệt đối"| M
    M --> N["Giai đoạn 09: vov_deployment CPU API & Demo (Kế hoạch)"]
```

## 6. Cấu trúc Dự án

```text
VOV-TopicLens/
├── README.md                        # Tài liệu tổng quan dự án (tiếng Việt)
├── AGENTS.md                        # Hướng dẫn kỹ thuật cho AI coding agents
├── .gitignore                       # Quy tắc loại trừ dữ liệu nội bộ & artifacts
├── .gitattributes                   # Chuẩn hóa encoding, line ending và tệp nhị phân
├── .env.example                     # Mẫu biến môi trường đã làm sạch
├── requirements.txt                 # Chính sách dependency theo từng module
├── requirements-dev.txt             # Công cụ phát triển (pytest, ruff, pre-commit)
├── configs/                         # Mẫu cấu hình tham chiếu sạch
├── vov_data_collector/              # Giai đoạn 01: Công cụ tải dữ liệu Playwright (Hoàn tất)
├── vov_data_preprocessing/          # Giai đoạn 02: Trích xuất DOCX/altChunk, chuẩn hóa NFC & dedup (Hoàn tất)
├── vov_data_analysis/               # Giai đoạn 03: EDA 7 module, visualization & report (Step 01–09 synthetic)
├── notebooks/                       # 4 Jupyter notebooks EDA sạch (Step 10A synthetic)
├── vov_taxonomy/                    # Giai đoạn 04: Taxonomy bản nháp & hướng dẫn gán nhãn (Bản nháp)
├── vov_dataset/                     # Giai đoạn 05: Chia tập Gold/Silver & chống rò rỉ (Kế hoạch)
├── schemas/                         # Hợp đồng dữ liệu & JSON schema ProcessedRecord v1.0.0
├── vov_teacher/                     # Giai đoạn 06: Prompt & provider cho Teacher LLM (Kế hoạch)
├── vov_student/                     # Giai đoạn 07: Baselines, encoder, SLM, distillation (Kế hoạch)
├── vov_evaluation/                  # Giai đoạn 08: Chỉ số đánh giá, độ bền ASR, benchmark CPU (Kế hoạch)
├── vov_deployment/                  # Giai đoạn 09: API suy luận CPU gọn nhẹ & demo (Kế hoạch)
├── research/                        # Giai đoạn 10: Tổng quan tài liệu, RQs, phương pháp, nhật ký
├── scripts/                         # Điểm vào CLI điều phối pipeline (run_preprocessing.py, run_eda.py)
├── tests/                           # Kiểm thử đơn vị/tích hợp dùng dữ liệu tổng hợp
├── data/                            # Dữ liệu processed/gold/silver/splits cục bộ (Git-ignored)
├── artifacts/                       # Trọng số, checkpoint, dự đoán, báo cáo cục bộ (Git-ignored)
└── logs/                            # Nhật ký chạy cục bộ (Git-ignored)
```

## 7. Phương pháp Xây dựng Tập dữ liệu

Toàn bộ quy trình chia tập ở Giai đoạn 05 tuân thủ nghiêm ngặt các nguyên tắc chống rò rỉ dữ liệu:

- **Các phân vùng dữ liệu:** `Gold Train`, `Gold Validation`, `Gold Test` (do con người kiểm chứng), `Unlabeled Training Pool`, và `Silver Train` (nhãn giả từ Teacher).
- **Gom nhóm trùng lặp trước khi chia tập:** Mọi bản ghi trùng lặp chính xác và gần đúng được gom thành cụm `duplicate_cluster_id` trước khi chia; toàn bộ một cụm phải nằm gọn trong cùng một tập.
- **Giữ cặp transcript cùng một tập:** Bản transcript gốc ASR (`original`) và bản đã chỉnh sửa (`edited`) của cùng một bản ghi không bao giờ được tách sang hai phía Train và Test.
- **Cách ly tuyệt đối `Gold Test`:** Tập `Gold Test` được con người gán nhãn độc lập và loại trừ hoàn toàn khỏi tối ưu prompt Teacher, chọn mẫu few-shot, tạo nhãn giả, huấn luyện Student và tìm siêu tham số.

## 8. Câu hỏi Nghiên cứu

Dự án tập trung giải đáp 5 câu hỏi nghiên cứu chính được trình bày chi tiết tại [`research/research_questions.md`](research/research_questions.md):

- **RQ1:** Thiết kế taxonomy và mức độ tin cậy của nhãn hệ thống hiện có dưới điều kiện ASR nhiễu.
- **RQ2:** Chất lượng gán nhãn giả zero-shot so với few-shot của Teacher LLM và hiệu quả lọc chất lượng.
- **RQ3:** Hiệu quả của chưng cất Teacher–Student giữa các chế độ Gold-only, Silver-only và Gold+Silver (hard-label, tùy chọn soft-label và rationale-based).
- **RQ4:** Sự đánh đổi giữa độ chính xác và hiệu suất CPU giữa ML truyền thống, Encoder tiếng Việt và SLM tinh chỉnh.
- **RQ5:** Mức suy giảm hiệu năng trước lỗi ASR thực tế (`original` vs. `edited`) và biện pháp tăng cường độ bền vững.

## 9. Các Mô hình Ứng viên

> **Lưu ý:** Chưa chốt mô hình Teacher LLM cũng như kiến trúc Student cuối cùng.

- **Ứng viên Teacher LLM (Giai đoạn 06, Kế hoạch):** Các mô hình LLM mở chạy cục bộ (ưu tiên bảo mật tại chỗ) và/hoặc nhà cung cấp đám mây được tổ chức phê duyệt, đánh giá trên Gold Validation với đầu ra JSON có cấu trúc.
- **Ứng viên Student (Giai đoạn 07, Kế hoạch):**
  - *Machine Learning truyền thống:* TF-IDF (word/char n-gram) + Linear SVM / Logistic Regression.
  - *Mô hình Encoder:* PhoBERT và các encoder tiếng Việt hoặc đa ngôn ngữ khác kết hợp chia đoạn (chunking) và tổng hợp cho văn bản dài.
  - *Mô hình Sinh gọn nhẹ (SLM):* Small Language Models huấn luyện bằng SFT, LoRA hoặc QLoRA.
  - *Chế độ chưng cất:* Hard-label distillation, tùy chọn soft-label distillation (nếu truy xuất được xác suất) và tùy chọn rationale-based distillation.

## 10. Phương pháp Đánh giá

Quy trình đánh giá ở [`vov_evaluation/`](vov_evaluation/README.md) bao gồm:

- **Chất lượng phân loại:** Accuracy, Macro F1, Weighted F1, Precision/Recall, hiệu năng từng lớp, Ma trận nhầm lẫn và đối chiếu khoảng cách Teacher–Student trên Gold Test.
- **Hiệu suất trên CPU:** Độ trễ suy luận (latency), thông lượng (throughput), mức tiêu thụ RAM và dung lượng mô hình trên đĩa.
- **Độ bền trước nhiễu ASR:** Đánh giá theo cặp trên bản `original` (ASR) so với `edited`, kèm phân tích lỗi và nghiên cứu cắt bỏ thành phần (ablation studies).

## 11. Tiến độ Phát triển Hiện tại

| Giai đoạn | Module | Trạng thái | Ghi chú |
| --- | --- | --- | --- |
| 01 | [`vov_data_collector`](vov_data_collector/README.md) | **Hoàn tất** | 2.611 bản ghi cục bộ (2.605 `original`, 2.569 `edited`, 2.151 `audio`) |
| 02 | [`vov_data_preprocessing`](vov_data_preprocessing/README.md) | **Hoàn tất** | Đã nghiệm thu chính thức `2.611` bản ghi (`5.174/5.174` DOCX hợp lệ trích xuất thành công, `2.521` cụm, `0` bản ghi mất chữ, khớp từng byte `fresh`/`--from-interim`) |
| 03 | [`vov_data_analysis`](vov_data_analysis/README.md) & [`notebooks`](notebooks/README.md) | **Đang triển khai (Step 01–10A)** | Đã hoàn thiện 7/7 module, `visualization.py`, `report.py`, CLI `run_eda.py`, 4 notebooks sạch & kiểm thử synthetic offline. Chưa chạy EDA thật (Step 10B); Gate 1 `N/A`, Gates 2–4 `pending` |
| 04 | [`vov_taxonomy`](vov_taxonomy/README.md) | **Bản nháp / Kế hoạch** | Mới có schema giữ chỗ; chỉ chốt sau khi có kết quả EDA |
| 05 | [`vov_dataset`](vov_dataset/README.md) & [`schemas`](schemas/README.md) | Đã lên kế hoạch | Đã quy định các bất biến chống rò rỉ dữ liệu |
| 06 | [`vov_teacher`](vov_teacher/README.md) | Đã lên kế hoạch | Chưa chọn Teacher LLM; chưa gọi API bên ngoài |
| 07 | [`vov_student`](vov_student/README.md) | Đã lên kế hoạch | Đã liệt kê các nhánh ứng viên; chưa tải trọng số hay huấn luyện |
| 08 | [`vov_evaluation`](vov_evaluation/README.md) | Đã lên kế hoạch | Đã định nghĩa bộ chỉ số và quy trình đánh giá độ bền ASR |
| 09 | [`vov_deployment`](vov_deployment/README.md) | Đã lên kế hoạch | Mới nêu công nghệ ứng viên; chưa triển khai |
| 10 | [`research`](research/literature_review.md) | **Đã khởi tạo / Liên tục** | Tổng quan tài liệu, RQs, phương pháp luận, mẫu log và lộ trình |

## 12. Cài đặt và Khởi chạy Nhanh

Các gói phụ thuộc được tách riêng theo từng giai đoạn để người dùng không phải cài đặt nặng toàn bộ PyTorch, Transformers và FastAPI ngay từ đầu:

- **Giai đoạn 03 (`vov_data_analysis` & `notebooks`):** dùng chung `.venv/` tại gốc repository (`vov_data_analysis/requirements.txt`); xem hợp đồng CLI, mã thoát và cơ chế kiểm định tái sử dụng 4 lớp tại [`vov_data_analysis/README.md`](vov_data_analysis/README.md), hướng dẫn chạy 4 notebooks sạch tại [`notebooks/README.md`](notebooks/README.md).
- **Giai đoạn 02 (`vov_data_preprocessing`):** dùng môi trường `.venv/` độc lập ngay tại **thư mục gốc `VOV-TopicLens/`** (`vov_data_preprocessing/requirements.txt` cho luồng JSONL tối thiểu, `pyarrow>=16.0` tùy chọn cho Parquet, `requirements-dev.txt` cho `pytest`/`ruff`/`jsonschema`). Xem hướng dẫn chạy CLI, 7 cờ điều khiển, chính sách cache `--from-interim` và ma trận kiểm định chi tiết tại [`vov_data_preprocessing/README.md`](vov_data_preprocessing/README.md).
- **Giai đoạn 01 (`vov_data_collector`):** dùng môi trường `.venv/` riêng bên trong [`vov_data_collector/`](vov_data_collector/README.md) trên Windows PowerShell:

```powershell
cd vov_data_collector
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium

# Hiệu chỉnh selector một lần (cần đăng nhập thủ công trên trình duyệt)
.\.venv\Scripts\python.exe collector.py --setup

# Chạy thử 3 bản ghi chưa tải đủ
.\.venv\Scripts\python.exe collector.py --mode docs --limit 3
```

> **Lưu ý quan trọng:** Nếu trình thu thập đang chạy, tuyệt đối **không** ngắt tiến trình, chỉnh sửa `.venv/` hay tác động vào `vov_data_collector/data/`. Xem chi tiết cờ CLI, cơ chế tiếp tục (resume) và xử lý sự cố tại [`vov_data_collector/README.md`](vov_data_collector/README.md).

## 13. Danh mục Tài liệu Module và Nghiên cứu

- **Giai đoạn 01:** [`vov_data_collector/README.md`](vov_data_collector/README.md)
- **Giai đoạn 02:** [`vov_data_preprocessing/README.md`](vov_data_preprocessing/README.md)
- **Giai đoạn 03:** [`vov_data_analysis/README.md`](vov_data_analysis/README.md) · [`notebooks/README.md`](notebooks/README.md)
- **Giai đoạn 04:** [`vov_taxonomy/README.md`](vov_taxonomy/README.md) · [`vov_taxonomy/taxonomy.yaml`](vov_taxonomy/taxonomy.yaml) · [`vov_taxonomy/annotation_guideline.md`](vov_taxonomy/annotation_guideline.md)
- **Giai đoạn 05:** [`vov_dataset/README.md`](vov_dataset/README.md) · [`schemas/README.md`](schemas/README.md)
- **Giai đoạn 06:** [`vov_teacher/README.md`](vov_teacher/README.md)
- **Giai đoạn 07:** [`vov_student/README.md`](vov_student/README.md)
- **Giai đoạn 08:** [`vov_evaluation/README.md`](vov_evaluation/README.md)
- **Giai đoạn 09:** [`vov_deployment/README.md`](vov_deployment/README.md)
- **Giai đoạn 10 (Nghiên cứu):**
  - [`research/literature_review.md`](research/literature_review.md)
  - [`research/research_questions.md`](research/research_questions.md)
  - [`research/methodology.md`](research/methodology.md)
  - [`research/experiment_log.md`](research/experiment_log.md)
  - [`research/roadmap.md`](research/roadmap.md)
- **Thư mục hỗ trợ:** [`configs/README.md`](configs/README.md) · [`tests/README.md`](tests/README.md) · [`scripts/README.md`](scripts/README.md)

## 14. Lộ trình đến Tháng 03/2027

- **Quý 4/2026:** Hoàn tất thu thập dữ liệu thô Giai đoạn 01 và bắt đầu tiền xử lý/khử trùng lặp Giai đoạn 02.
- **Quý 1/2027:** Hoàn thành EDA Giai đoạn 03, chốt Taxonomy v1.0 ở Giai đoạn 04 thông qua IAA thí điểm và xây dựng tập Gold/Unlabeled chống rò rỉ ở Giai đoạn 05.
- **Quý 1–Quý 2/2027:** Đánh giá chuẩn Teacher LLM Giai đoạn 06 và tạo tập Silver Train đã lọc chất lượng.
- **Quý 2–Quý 3/2027 (Mục tiêu hoàn thành ~03/2027):** Hoàn tất huấn luyện & so sánh distillation Student (Giai đoạn 07), đánh giá Gold Test + độ bền ASR + benchmark CPU (Giai đoạn 08) và nguyên mẫu API gọn nhẹ (Giai đoạn 09).

Xem chi tiết các cột mốc và phương án kiểm soát rủi ro tại [`research/roadmap.md`](research/roadmap.md).

## 15. Chính sách Bảo mật và An toàn Dữ liệu

- Toàn bộ tệp âm thanh (`audio/`), transcript (`original/`, `edited/`), trạng thái SQLite (`state.sqlite3`), danh mục tệp (`manifest.jsonl`), cấu hình selector (`selectors.json`), thông tin xác thực, tệp `.env`, tập dữ liệu xử lý và checkpoint mô hình phải lưu giữ hoàn toàn cục bộ và nằm trong danh sách loại trừ Git.
- Tuyệt đối không đọc, lập chỉ mục, tóm tắt hay gửi bản ghi âm thanh, transcript, manifest hoặc URL nội bộ lên dịch vụ AI bên ngoài khi chưa được tổ chức phê duyệt rõ ràng.
- Tài liệu, mẫu cấu hình và kiểm thử tự động chỉ được phép sử dụng dữ liệu ví dụ tổng hợp (synthetic).

## 16. Giới hạn Hiện tại

- Thu thập dữ liệu thô Giai đoạn 01 (`2.611` bản ghi) và tiền xử lý/khử trùng lặp Giai đoạn 02 (`2.611` bản ghi, `2.521` cụm, tái lập từng byte `fresh` ↔ `--from-interim`) đã **Hoàn tất** cục bộ. Ở Giai đoạn 03 (`vov_data_analysis` & `notebooks`), mã nguồn **Steps 01–09 (Rev 01)** và **Step 10A** (4 notebooks sạch + `test_notebook_hygiene.py`) đã được triển khai và kiểm thử trên dữ liệu synthetic offline; tuy nhiên, **chưa chạy EDA chính thức trên kho dữ liệu VOV thật (Step 10B)** và **Gates 2–4 vẫn đang chờ bằng chứng / duyệt thủ công (`pending`)**.
- Bộ taxonomy chủ đề mới ở dạng giữ chỗ bản nháp, chưa thể chốt trước khi hoàn thành Giai đoạn 03 EDA trên dữ liệu thật.
- Chưa có Teacher LLM, mô hình Student hay hệ thống triển khai nào được huấn luyện, đo chuẩn hoặc lựa chọn chính thức.
- Các module phía sau (`Giai đoạn 04`–`Giai đoạn 09`) hiện mới dừng ở khung thư mục, tài liệu thiết kế và template dependency.

## 17. Định hướng Nghiên cứu Mở rộng Trong Tương lai

- **Khử nhiễu Giọng nói & Cải thiện ASR:** Tiền xử lý âm thanh hoặc tinh chỉnh mô hình ASR tiếng Việt theo miền phát thanh (được ghi nhận là hướng mở rộng tương lai, nằm ngoài phạm vi phân loại văn bản hiện tại).
- **Phân loại Đa phương thức Âm thanh – Văn bản:** Kết hợp đặc trưng âm học/ngữ điệu cùng transcript ASR nhiễu.
- **Hiệu chuẩn Độ tin cậy & Học chủ động có Con người tham gia:** Ưu tiên các bản ghi có độ tin cậy thấp để biên tập viên rà soát.
