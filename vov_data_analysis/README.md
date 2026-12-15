# VOV Exploratory Data Analysis (`vov_data_analysis`)

**Trạng thái:** Đã lên kế hoạch — Giai đoạn 03 của [VOV-TopicLens](../README.md)

## Tổng quan

`vov_data_analysis` sẽ phân tích toàn bộ kho dữ liệu sau tiền xử lý (~2.620 bản ghi âm thanh và transcript sau khi hoàn tất thu thập và làm sạch) nhằm cung cấp bằng chứng thực nghiệm cho bước thiết kế taxonomy (Giai đoạn 04) và chia tập dữ liệu (Giai đoạn 05).

## Trách nhiệm Dự kiến

1. **Thống kê tổng quan tập dữ liệu**: Tổng số bản ghi, ma trận hiện diện giữa DOCX `original`, DOCX `edited` và tệp âm thanh, cùng thống kê các phương thức bị thiếu.
2. **Phân bố độ dài transcript**: Phân bố theo ký tự, từ và subword token (xác định tỷ lệ văn bản dài vượt giới hạn 512 token của các encoder phổ biến).
3. **Phân bố thời lượng âm thanh**: Biểu đồ phân bố thời lượng bản ghi và tương quan giữa thời lượng audio với độ dài transcript.
4. **Phân tích dữ liệu thiếu (Missing-data)**: Định lượng số bản ghi thiếu bản `edited`, tệp `unavailable`, hoặc DOCX rỗng/hỏng.
5. **Phân tích trùng lặp**: Phân bố kích thước cụm trùng lặp chính xác và gần đúng trên toàn bộ bản ghi.
6. **Phân bố danh mục hiện có**: Kiểm toán các nhãn danh mục sẵn có trên hệ thống, độ mất cân bằng lớp và ước lượng tỷ lệ gán nhãn sai.
7. **Khám phá chủ đề (Topic Discovery)**: Khám phá chủ đề không giám sát (ví dụ: TF-IDF + phân cụm / mô hình chủ đề) để gợi ý danh sách chủ đề ứng viên dựa trên dữ liệu thực, không dựa trên suy đoán.
8. **Phân tích lỗi ASR và chất lượng transcript**: So sánh định lượng theo cặp giữa transcript `original` (ASR) và `edited` (xấp xỉ CER/WER, lỗi tên riêng, hiện tượng lặp từ và chỉ dấu nhiễu).

## Phụ thuộc Hệ thống Bên ngoài (Tùy chọn)

- **FFmpeg / `ffprobe`**: Hiện tại chưa cần thiết. Chỉ bổ sung ở Giai đoạn 03 nếu thư viện Python đọc header âm thanh (như `mutagen`) không trích xuất được đầy đủ thời lượng của tất cả định dạng tệp.

## Lưu ý Bảo mật

Biểu đồ, bảng thống kê và báo cáo EDA tổng hợp có thể lưu cục bộ trong `artifacts/reports/`, tuyệt đối không đưa đoạn trích transcript thô lên Git.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
