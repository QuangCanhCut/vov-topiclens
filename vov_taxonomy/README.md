# VOV Taxonomy Design (`vov_taxonomy`)

**Trạng thái:** Bản nháp (Chờ kết quả EDA Giai đoạn 03) — Giai đoạn 04 của [VOV-TopicLens](../README.md)

## Tổng quan

`vov_taxonomy` định nghĩa cấu trúc hệ thống phân loại chủ đề và tài liệu hướng dẫn gán nhãn cho transcript phát thanh tiếng Việt trong dự án VOV-TopicLens.

**Nguyên tắc bắt buộc:** Bộ taxonomy trong [`taxonomy.yaml`](taxonomy.yaml) hiện được giữ ở trạng thái **bản nháp (draft)** chưa chốt. Danh sách nhãn chủ đề chính thức, ranh giới giữa các lớp và mức độ chi tiết **không** được đặt ra theo cảm tính; chúng chỉ được xác định sau khi hoàn thành phân tích EDA ở Giai đoạn 03 trên dữ liệu thực tế.

## Các Tệp Trong Module

- [`taxonomy.yaml`](taxonomy.yaml): Schema bản nháp có cấu trúc máy đọc được, phân tách rõ `primary_topic`, `secondary_topics`, `content_type`, `unknown` và `insufficient_information`.
- [`annotation_guideline.md`](annotation_guideline.md): Tài liệu hướng dẫn bản nháp cho người gán nhãn và thiết kế prompt cho Teacher LLM, bao gồm quy tắc xử lý ca biên, nhiễu ASR và ví dụ tổng hợp.

## Quy trình Chốt Taxonomy v1.0 Dự kiến

1. Hoàn tất EDA Giai đoạn 03 (kiểm toán danh mục cũ + khám phá chủ đề).
2. Đề xuất tập chủ đề ứng viên v1.0 kèm định nghĩa thao tác rõ ràng.
3. Chạy vòng gán nhãn thí điểm (pilot) trên một mẫu nhỏ với từ hai người gán nhãn trở lên để đo độ đồng thuận giữa người gán nhãn (IAA — ví dụ Cohen's kappa / Krippendorff's alpha).
4. Phân xử các ca bất đồng, tinh chỉnh quy tắc ca biên trong [`annotation_guideline.md`](annotation_guideline.md) và đóng băng Taxonomy v1.0 trước khi gán nhãn tập Gold Test.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
