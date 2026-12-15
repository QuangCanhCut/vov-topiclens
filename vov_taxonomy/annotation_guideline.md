# Hướng dẫn Gán nhãn Chủ đề Phát thanh (Bản nháp)

**Trạng thái:** Bản nháp (`0.1.0-draft`) — Sẽ được cập nhật sau khi hoàn thành EDA Giai đoạn 03 và gán nhãn thí điểm.

## 1. Mục đích

Tài liệu này quy định các nguyên tắc thống nhất cho người gán nhãn (và cho prompt của Teacher LLM) khi phân loại chủ đề transcript phát thanh tiếng Việt trong VOV-TopicLens.

> **Lưu ý quan trọng:** Định nghĩa chi tiết từng nhãn chủ đề được giữ mở có chủ đích cho đến khi hoàn thành Phân tích Dữ liệu Khám phá (Giai đoạn 03) trên tập bản ghi thực tế.

## 2. Các Chiều Nhãn (Label Dimensions)

Mỗi bản ghi cần tách biệt **nội dung chủ đề bản tin** với **hình thức thể hiện** và **mức độ đủ thông tin**:

| Chiều nhãn | Mục đích | Bắt buộc | Giá trị hợp lệ |
| --- | --- | --- | --- |
| `primary_topic` | Một chủ đề chính chi phối toàn bộ bản ghi | Có | Một mã chủ đề chính thức, `UNKNOWN`, hoặc `INSUFFICIENT_INFORMATION` |
| `secondary_topics` | Các chủ đề phụ được bàn luận thực chất (không phải nhắc lướt qua) | Không | `0..N` mã chủ đề chính thức (khác `primary_topic`) |
| `content_type` | Định dạng/thể loại phát sóng (trực giao với chủ đề) | Khuyến nghị | Ví dụ: bản tin, phỏng vấn/tọa đàm, phóng sự, bình luận (bản nháp) |

### 2.1 Chủ đề Chính (`primary_topic`) và Chủ đề Phụ (`secondary_topics`)

- **Chủ đề chính**: Nội dung trung tâm chiếm phần lớn thời lượng phát sóng hoặc là sự kiện/vấn đề cốt lõi của bản tin.
- **Chủ đề phụ**: Chỉ gắn khi có chủ đề thứ hai được khai thác rõ nét (ví dụ: bản tin chính sách nông nghiệp nhưng dành thời lượng đáng kể phân tích giải pháp thích ứng biến đổi khí hậu). Không gắn nhãn phụ cho các cụm từ nhắc thoáng qua hoặc bối cảnh phụ.

### 2.2 Chủ đề (Topic) và Thể loại Nội dung (`content_type`)

- **Topic** phản ánh lĩnh vực nội dung (bản tin nói về vấn đề gì).
- **Content Type** phản ánh hình thức chương trình (cấu trúc phát sóng như bản tin ngắn hay cuộc phỏng vấn dài).
- Không trộn lẫn hình thức thể hiện thành nhãn chủ đề trừ khi được quy định tường minh trong Taxonomy v1.0.

### 2.3 Phân biệt `UNKNOWN` và `INSUFFICIENT_INFORMATION`

| Trường hợp | Điều kiện nhận diện | Nhãn đúng |
| --- | --- | --- |
| Nội dung rõ ràng nhưng ngoài danh mục | Transcript đọc hiểu mạch lạc, có chủ đề cụ thể nhưng không khớp bất kỳ chủ đề nào trong Taxonomy v1.0 | `UNKNOWN` |
| Dữ liệu không đủ thông tin / quá nhiễu | Transcript rỗng, sai hỏng nặng do lỗi ASR, tiếng nói chồng lấn không rõ nghĩa hoặc quá ngắn để suy luận chủ đề | `INSUFFICIENT_INFORMATION` |

Tuyệt đối **không** đoán mò chủ đề chỉ từ một vài từ khóa rời rạc khi phần ngữ cảnh xung quanh bị hỏng; trường hợp đó phải gán `INSUFFICIENT_INFORMATION` và đánh dấu rà soát.

## 3. Xử lý Lỗi ASR và Cặp Transcript (`original` / `edited`)

- **Transcript ASR nhiễu (`original`)**: Thường gặp lỗi thay thế âm vị gần giống, thiếu dấu câu, dính/tách âm tiết và sai lệch tên riêng. Cần đọc ngữ cảnh toàn đoạn thay vì dựa vào từng từ đơn lẻ bị lỗi chính tả.
- **Cặp transcript (`original` và `edited`)**: Quy trình đánh giá Gold Test phải ghi rõ phiên bản transcript được dùng khi đánh giá mù, và cả hai phiên bản của cùng một bản ghi bắt buộc phải nằm chung một tập chia.

## 4. Ví dụ Minh họa Tổng hợp (Synthetic Examples)

> Mọi ví dụ dưới đây được tạo tổng hợp để minh họa quy tắc, không phải dữ liệu thật của VOV.

- **Ví dụ A (Có chủ đề chính + chủ đề phụ):**
  - *Transcript tổng hợp*: `"Chương trình hôm nay phản ánh giải pháp tín dụng xanh hỗ trợ hợp tác xã trồng lúa giảm phát thải tại khu vực đồng bằng..."`
  - *Mẫu gán nhãn*: `primary_topic` = `[Nông nghiệp / Kinh tế nông thôn sau khi chốt v1.0]`; `secondary_topics` = `[Môi trường / Tài chính nếu được phân tích đủ sâu]`; `content_type` = `feature_reportage` (nháp).
- **Ví dụ B (`INSUFFICIENT_INFORMATION`):**
  - *Transcript tổng hợp*: `"Alo... ừm... cắt đoạn này nhé... [nhiễu]... vâng xin cảm ơn..."`
  - *Mẫu gán nhãn*: `primary_topic = INSUFFICIENT_INFORMATION`; `secondary_topics = []`.

## 5. Kiểm soát Chất lượng và Phân xử (Kế hoạch)

- Các bản ghi Gold Validation và Gold Test cần gán nhãn độc lập bởi ít nhất hai người trên tập thí điểm để tính độ đồng thuận (IAA).
- Các trường hợp bất đồng phải được ghi biên bản phân xử (adjudication) và cập nhật thành quy tắc bổ sung trước khi đóng băng Taxonomy v1.0.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
