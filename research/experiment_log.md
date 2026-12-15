# Nhật ký Thực nghiệm (Experiment Log) — VOV-TopicLens

**Trạng thái:** Đã khởi tạo — Chưa có thực nghiệm huấn luyện, suy luận Teacher hay đánh giá nào được chạy.

## Quy tắc Ghi chép

1. Mỗi thực nghiệm (phân cụm chủ đề EDA, benchmark prompt Teacher, huấn luyện Student, thử nghiệm distillation hoặc benchmark CPU) phải được cấp một mã `Experiment ID` duy nhất (ví dụ: `EXP-2027-001`).
2. Tuyệt đối không ghi các số liệu bịa đặt, ước lượng cảm tính hoặc chưa được kiểm chứng.
3. Ghi rõ thẻ phiên bản tập dữ liệu, tên phân vùng (ví dụ `gold_val` so với `gold_test`), random seed và mã commit Git tương ứng.
4. Không dán transcript VOV thật hoặc metadata nội bộ nhạy cảm vào mục `Quan sát`. Chỉ tóm tắt mẫu lỗi ở mức khái quát hoặc dùng ví dụ tổng hợp.

---

## Mẫu Ghi chép Thực nghiệm (Template)

Sao chép mẫu sau cho mỗi lần chạy thực nghiệm mới:

```markdown
## [EXP-YYYY-NNN] Tiêu đề ngắn mô tả thực nghiệm

- **Ngày thực hiện:** YYYY-MM-DD
- **Giai đoạn:** Giai đoạn 0X (Tên module)
- **Người thực hiện / Agent:** Tên
- **Git Commit:** `<commit-hash>`

### Giả thuyết (Hypothesis)
Nêu rõ giả thuyết có thể kiểm chứng trước khi chạy thực nghiệm.

### Phiên bản Tập dữ liệu & Phân vùng
- **Phiên bản Dataset:** `vX.Y.Z`
- **Tập Huấn luyện:** (ví dụ: `gold_train` / `silver_train` / `gold_train+silver_train`)
- **Tập Đánh giá:** (ví dụ: `gold_val` — giữ `gold_test` tuyệt đối cho kiểm chuẩn cuối)
- **Biến thể Transcript:** (ví dụ: `original` / `edited` / `mixed`)

### Cấu hình Mô hình & Huấn luyện
- **Họ mô hình / Tên mô hình:**
- **Tệp cấu hình:** `configs/...`
- **Phiên bản Prompt (nếu là Teacher):**
- **Random Seed:** `42`
- **Phần cứng:** (CPU / GPU, dung lượng RAM)

### Kết quả Chỉ số (Metrics)
| Chỉ số | Giá trị | Ghi chú |
| --- | --- | --- |
| Accuracy | Chưa có | |
| Macro F1 | Chưa có | |
| Weighted F1 | Chưa có | |
| Độ trễ CPU (P50 / P95 ms) | Chưa có | |
| RAM đỉnh (MB) | Chưa có | |

### Quan sát (Observations)
Nhận xét thực nghiệm súc tích (hành vi theo từng lớp, dạng lỗi điển hình, độ nhạy với nhiễu ASR).

### Giới hạn (Limitations)
Các ràng buộc đã biết, giới hạn kích thước mẫu hoặc yếu tố gây nhiễu.

### Kết luận (Conclusion)
Chấp nhận / Bác bỏ / Điều chỉnh giả thuyết và bước tiếp theo.
```

---

## Danh sách Thực nghiệm Đã Ghi nhận

*Chưa có thực nghiệm nào được thực hiện. Dự án hiện đang ở Giai đoạn 01 (Thu thập Dữ liệu).*

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
