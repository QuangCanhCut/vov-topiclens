# VOV Student Models & Knowledge Distillation (`vov_student`)

**Trạng thái:** Đã lên kế hoạch — Giai đoạn 07 của [VOV-TopicLens](../README.md)

## Tổng quan

`vov_student` sẽ huấn luyện, chưng cất tri thức và so sánh các mô hình Student gọn nhẹ nhằm tiệm cận độ chính xác của Teacher trong khi vẫn đảm bảo tốc độ và mức tài nguyên phù hợp triển khai trên CPU.

> **Trạng thái hiện tại:** Chưa tải bất kỳ trọng số mô hình nào và chưa bắt đầu huấn luyện.

## Các Thư mục Con & Hướng Tiếp cận Nghiên cứu Ứng viên

### 1. `baselines/` — Machine Learning Truyền thống

- Vector hóa **TF-IDF** (word n-gram và character n-gram để tăng độ bền trước lỗi chính tả ASR).
- **Linear SVM** (`LinearSVC` / bộ phân loại tuyến tính hiệu chuẩn xác suất).
- **Logistic Regression** với tùy chọn cân bằng trọng số lớp.

### 2. `encoder/` — Mô hình Ngôn ngữ Encoder Tiền huấn luyện

- **PhoBERT** (encoder đơn ngữ tiếng Việt kiến trúc RoBERTa).
- **Các Encoder Tiếng Việt hoặc Đa ngôn ngữ Thay thế** (ví dụ ViDeBERTa, XLM-RoBERTa — sẽ được benchmark ở Giai đoạn 07).
- **Chia đoạn và Tổng hợp Văn bản Dài (Chunking & Aggregation)**: Chiến lược cửa sổ trượt hoặc pooling phân cấp cho transcript phát thanh vượt quá giới hạn 512 token (hoặc 256 subword của PhoBERT).

### 3. `generative/` — Mô hình Ngôn ngữ Sinh Gọn nhẹ (SLMs)

- **Small Language Models (SLMs)** phù hợp để tinh chỉnh nhẹ.
- **Supervised Fine-Tuning (SFT)** định dạng đầu ra nhãn tất định.
- **Tinh chỉnh Hiệu quả Tham số**: Cấu hình **LoRA** và **QLoRA**.

### 4. `distillation/` — Chưng cất Tri thức & Các Chế độ Dữ liệu

- **Hard-Label Distillation**: Huấn luyện Student theo nhãn phân loại rời rạc do Teacher sinh ra (Silver Train).
- **Soft-Label Distillation (Tùy chọn)**: Chưng cất theo phân phối xác suất / KL-divergence với tham số nhiệt độ nếu truy cập được xác suất đầu ra của Teacher.
- **Rationale-Based Distillation (Tùy chọn)**: Học đa nhiệm dự đoán cả nhãn và chuỗi lập luận giải thích từ Teacher (tham khảo hướng *Distilling Step-by-Step*).
- **So sánh Có Kiểm soát giữa Các Chế độ Dữ liệu**:
  - Huấn luyện chỉ với **Gold-only**.
  - Huấn luyện chỉ với **Silver-only**.
  - Huấn luyện kết hợp **Gold + Silver** (kèm tùy chọn gán trọng số hoặc lọc nhiễu nhãn).

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
