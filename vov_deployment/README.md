# VOV Lightweight Deployment (`vov_deployment`)

**Trạng thái:** Đã lên kế hoạch — Giai đoạn 09 của [VOV-TopicLens](../README.md)

## Tổng quan

`vov_deployment` sẽ đóng gói Student Model đạt kết quả tốt nhất sau đánh giá thành một API suy luận nhẹ chạy tốt trên CPU kèm giao diện minh họa nội bộ (tùy chọn).

> **Trạng thái hiện tại:** Chưa triển khai ứng dụng và chưa kết nối vào bất kỳ hệ thống vận hành chính thức nào của VOV.

## Kiến trúc Luồng Xử lý Mục tiêu

```text
Tải lên Âm thanh ─▶ Hệ thống ASR hiện có ─▶ Transcript ─▶ TopicLens Student Model ─▶ Gợi ý Chủ đề ─▶ Kiểm duyệt Thủ công (Tùy chọn)
```

## Các Thư mục Con

- `api/`: Dịch vụ REST API dự kiến nhận văn bản transcript đã chuẩn hóa và trả về chủ đề gợi ý kèm độ tin cậy.
- `demo/`: Giao diện tương tác gọn nhẹ phục vụ trình diễn nghiên cứu nội bộ và kiểm tra định tính.

## Công nghệ Ứng viên (Chưa Bắt buộc ở Giai đoạn Khởi tạo)

- **FastAPI** + **Pydantic** + **Uvicorn** cho REST API JSON gọn nhẹ.
- **ONNX Runtime** (và tùy chọn lượng tử hóa INT8) để suy luận CPU nhanh mà không cần cài đặt framework GPU cồng kềnh.
- **Streamlit** cho giao diện demo nghiên cứu nhanh.

Lựa chọn công nghệ cuối cùng sẽ dựa trên kết quả benchmark độ trễ và bộ nhớ CPU ở Giai đoạn 08.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
