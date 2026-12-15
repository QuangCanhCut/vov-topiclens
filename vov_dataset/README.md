# VOV Dataset Construction (`vov_dataset`)

**Trạng thái:** Đã lên kế hoạch — Giai đoạn 05 của [VOV-TopicLens](../README.md)

## Tổng quan

`vov_dataset` chịu trách nhiệm xây dựng các tập dữ liệu huấn luyện, kiểm định, kiểm thử và tập nhãn giả có phiên bản, có thể tái lập và chống rò rỉ dữ liệu, lưu cục bộ trong `data/gold/`, `data/silver/` và `data/splits/`.

## Các Phân vùng Dữ liệu Dự kiến

1. **Gold Train**: Tập được con người kiểm chứng dùng cho huấn luyện có giám sát, chọn mẫu few-shot hoặc huấn luyện kết hợp Gold+Silver.
2. **Gold Validation**: Tập được con người kiểm chứng, chỉ dùng để tinh chỉnh prompt Teacher, chọn ngưỡng lọc và điều chỉnh siêu tham số Student.
3. **Gold Test**: Tập kiểm chuẩn giữ kín tuyệt đối do con người gán nhãn, chỉ dùng cho bước đánh giá cuối cùng.
4. **Unlabeled Training Pool**: Tập các bản ghi đã khử trùng lặp còn lại dùng để Teacher LLM sinh nhãn giả.
5. **Silver Train**: Tập con đã lọc chất lượng từ đầu ra pseudo-label của Teacher LLM trên Unlabeled Training Pool.

## Năng lực Dự kiến

- **Quy trình gán nhãn thủ công**: Xuất/nhập gói dữ liệu gán nhãn cho Gold Train, Gold Validation và Gold Test.
- **Kiểm soát chất lượng gán nhãn**: Báo cáo độ đồng thuận (IAA), theo dõi phân xử bất đồng và kiểm tra tính nhất quán.
- **Quản lý phiên bản tập dữ liệu**: Gắn thẻ phiên bản bất biến (ví dụ `v1.0.0`), mã băm manifest tất định và metadata chia tập.
- **Chia tập theo nhóm (Group-aware Splitting)**: Chia phân tầng theo cụm `duplicate_cluster_id` và định danh bản ghi.
- **Ngăn chặn rò rỉ dữ liệu (Data Leakage Prevention)**: Kiểm tra tự động đảm bảo giao tập bằng 0 giữa các phân vùng trước khi huấn luyện hoặc đánh giá.

## Quy tắc Chống Rò rỉ Dữ liệu Bắt buộc

Ba nguyên tắc bất biến sau là bắt buộc đối với mọi mã nguồn triển khai trong tương lai:

1. **Gom nhóm trùng lặp trước khi chia tập**: Mọi bản ghi trùng lặp chính xác và gần đúng phải được phân cụm thành `duplicate_cluster_id` **trước** khi chia tập; toàn bộ một cụm phải thuộc về duy nhất một tập, không được tách qua Train/Validation/Test.
2. **Cách ly tuyệt đối `Gold Test`**: Tập **Gold Test** phải được con người gán nhãn độc lập và bị loại trừ tuyệt đối khỏi:
   - Tối ưu hóa prompt Teacher và chọn ví dụ few-shot,
   - Quá trình tạo nhãn giả và xây dựng Silver Train,
   - Huấn luyện Student (Gold-only, Silver-only hoặc Gold+Silver),
   - Tìm siêu tham số và chọn checkpoint mô hình.
3. **Giữ cặp transcript cùng một tập**: Transcript gốc ASR (`original`) và transcript đã chỉnh sửa (`edited`) của cùng một bản ghi phát thanh **không bao giờ** được phép tách sang hai phía tập huấn luyện và tập kiểm thử.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
