# Tổng quan Tài liệu Nghiên cứu (Literature Review) — VOV-TopicLens

**Trạng thái:** Tài liệu Nghiên cứu Mở (Cơ sở Khởi tạo)

Tài liệu này tổng hợp 9 hướng nghiên cứu nền tảng làm cơ sở cho **VOV-TopicLens** và liên kết trực tiếp từng hướng với các quyết định thiết kế cho bài toán phân loại chủ đề phát thanh tiếng Việt. Chỉ trích dẫn các công trình đã được xác minh thông tin thư mục chính xác.

---

## 1. Gán nhãn Văn bản Dựa trên LLM (LLM-Based Text Annotation)

Việc gán nhãn thủ công hàng nghìn transcript phát thanh dài rất tốn kém về thời gian và nhân lực biên tập. Các nghiên cứu gần đây cho thấy mô hình ngôn ngữ lớn được tinh chỉnh theo chỉ dẫn (instruction-tuned LLM) có thể thực hiện gán nhãn zero-shot và few-shot với độ nhất quán ngang hoặc vượt crowd-worker ở chi phí đơn vị thấp hơn đáng kể, dù vẫn đòi hỏi kiểm định prompt cẩn thận và hậu kiểm của con người để tránh sai lệch và ảo giác.

- **Gilardi, F., Alizadeh, M., & Kubli, M. (2023).** *ChatGPT outperforms crowd workers for text-annotation tasks*. Proceedings of the National Academy of Sciences (PNAS).
- **Tan, Z., Li, D., Wang, S., Beigi, A., Jiang, B., Bhattacharjee, A., Karami, M., Li, J., Cheng, L., & Liu, H. (2024).** *Large Language Models for Data Annotation and Synthesis: A Survey*. Proceedings of EMNLP 2024 ([arXiv:2402.13446](https://arxiv.org/abs/2402.13446)).

**Liên hệ với VOV-TopicLens:** Định hướng thiết kế prompt zero-shot/few-shot, ép cấu trúc JSON đầu ra và quy trình kiểm định chất lượng trên Gold Validation trước khi sinh nhãn giả cho Silver Train.

---

## 2. Giám sát Yếu và Gán Nhãn Giả (Weak Supervision & Pseudo-Labeling)

Khi phần lớn dữ liệu trong kho chưa có nhãn (~2.620 bản ghi phát thanh, còn nhãn sẵn có bị thiếu hoặc nhiễu), giám sát yếu và tạo nhãn giả giúp bắc cầu từ tập dữ liệu nhỏ do người gán sang huấn luyện trên quy mô toàn bộ kho dữ liệu. Phương pháp pseudo-labeling cổ điển dùng dự đoán tự tin của mô hình làm nhãn mục tiêu cứng (hard target), còn weak supervision lập trình hóa kết hợp nhiều nguồn tín hiệu gán nhãn nhiễu khác nhau.

- **Lee, D.-H. (2013).** *Pseudo-Label: The Simple and Efficient Semi-Supervised Learning Method for Deep Neural Networks*. ICML 2013 Workshop on Challenges in Representation Learning.
- **Ratner, A., Bach, S. H., Ehrenberg, H., Fries, J., Wu, S., & Ré, C. (2017).** *Snorkel: Rapid Training Data Creation with Weak Supervision*. Proceedings of the VLDB Endowment (PVLDB), 11(3), 269–282.

**Liên hệ với VOV-TopicLens:** Gợi ý cách sàng lọc nhãn giả từ Teacher LLM ở Giai đoạn 06; theo quyết định phạm vi hiện tại, dự án **không** khảo sát hay sử dụng nhãn hệ thống cũ (`existing_category`, Gate 1: `N/A`).

---

## 3. Học Theo Mô hình Thầy–Trò (Teacher–Student Learning)

Trong mô hình Teacher–Student, một mô hình dung lượng lớn (hoặc tổ hợp mô hình) truyền năng lực dự đoán sang một mô hình Student gọn nhẹ đáp ứng ràng buộc vận hành thực tế. Việc chủ động thêm nhiễu có kiểm soát vào Student khi huấn luyện (như dropout hoặc nhiễu hóa dữ liệu) trong khi giữ dự đoán Teacher sạch giúp Student khái quát hóa tốt hơn và bền vững hơn.

- **Xie, Q., Luong, M.-T., Hovy, E., & Le, Q. V. (2020).** *Self-training with Noisy Student improves ImageNet classification*. CVPR 2020 ([arXiv:1911.04252](https://arxiv.org/abs/1911.04252)).
- **Sanh, V., Debut, L., Chaumond, J., & Wolf, T. (2019).** *DistilBERT, a distilled version of BERT: smaller, faster, cheaper and lighter*. ([arXiv:1910.01108](https://arxiv.org/abs/1910.01108)).

**Liên hệ với VOV-TopicLens:** Khẳng định chiến lược tách riêng việc chọn Teacher (ưu tiên độ chính xác) và chọn Student (ưu tiên hiệu suất CPU), đồng thời đối chiếu các chế độ Gold-only, Silver-only và Gold+Silver.

---

## 4. Chưng cất Tri thức (Knowledge Distillation)

Chưng cất tri thức cổ điển huấn luyện Student khớp phân phối xác suất đầu ra của Teacher (nhãn mềm qua hàm softmax có tham số nhiệt độ) hoặc nhãn phân loại cứng. Khi API của Teacher chỉ trả về nhãn văn bản rời rạc, việc chưng cất dựa vào nhãn cứng (cùng chỉ số độ tự tin/nhất quán); còn khi chạy Teacher cục bộ cho phép truy cập logits hoặc xác suất lớp, có thể thử nghiệm thêm soft-target distillation.

- **Hinton, G., Vinyals, O., & Dean, J. (2015).** *Distilling the Knowledge in a Neural Network*. ([arXiv:1503.02531](https://arxiv.org/abs/1503.02531)).

**Liên hệ với VOV-TopicLens:** Làm khung tham chiếu cho thử nghiệm so sánh hard-label distillation (áp dụng được cho mọi Teacher) với soft-label distillation (tùy chọn nếu trích xuất được phân phối xác suất).

---

## 5. Chưng cất Từng Bước (Distilling Step-by-Step)

Chưng cất chỉ dựa trên nhãn bỏ qua chuỗi lập luận đằng sau quyết định phân loại của Teacher. Hướng tiếp cận *Distilling Step-by-Step* huấn luyện mô hình nhỏ gọn theo cơ chế đa nhiệm: vừa dự đoán nhãn chủ đề, vừa sinh ra chuỗi giải thích (rationale) từ Teacher, qua đó thường cải thiện hiệu quả sử dụng dữ liệu khi dữ liệu gán nhãn thủ công còn ít.

- **Hsieh, C.-Y., Li, C.-L., Yeh, C.-K., Nakhost, H., Fujii, Y., Ratner, A., Krishna, R., Lee, C.-Y., & Pfister, T. (2023).** *Distilling Step-by-Step! Outperforming Larger Language Models with Less Training Data and Smaller Model Sizes*. Findings of ACL 2023 ([arXiv:2305.02301](https://arxiv.org/abs/2305.02301)).

**Liên hệ với VOV-TopicLens:** Là cơ sở cho nhánh thử nghiệm rationale-based distillation tùy chọn trong Giai đoạn 07 (`vov_student/distillation/`), đối chiếu trực tiếp với hard-label distillation về độ chính xác lẫn chi phí suy luận CPU.

---

## 6. Học Với Nhãn Nhiễu (Learning with Noisy Labels)

Cả nhãn danh mục cũ trên hệ thống lẫn nhãn giả sinh bởi Teacher LLM đều có thể chứa nhiễu. Confident Learning ước lượng phân phối đồng thời giữa nhãn nhiễu và nhãn đúng tiềm ẩn để phát hiện các mẫu có khả năng gán nhãn sai, giúp loại bỏ hoặc giảm trọng số các mẫu lỗi trước khi huấn luyện mô hình cuối cùng.

- **Northcutt, C. G., Jiang, L., & Chuang, I. L. (2021).** *Confident Learning: Estimating Uncertainty in Dataset Labels*. Journal of Artificial Intelligence Research (JAIR), 70, 1373–1411 (DOI: `10.1613/jair.1.12125`).

**Liên hệ với VOV-TopicLens:** Hỗ trợ quy trình lọc chất lượng Silver Train và chiến lược chọn lọc mẫu ở Giai đoạn 06–07 *(theo quyết định phạm vi, nhãn danh mục cũ trên hệ thống nguồn không được khảo sát hay kiểm toán — Gate 1: `N/A`)*.

---

## 7. Phân loại Văn bản Dài và Mô hình Encoder Tiếng Việt

Transcript tin tức và tọa đàm phát thanh thường dài vượt ngưỡng ngữ cảnh chuẩn của Transformer (ví dụ 512 token, hoặc giới hạn 256 subword của PhoBERT). Các giải pháp gồm cơ chế chú ý thưa cho ngữ cảnh dài và phương pháp chia đoạn phân cấp / gộp biểu diễn (chunking & pooling) trên các encoder đơn ngữ tiếng Việt như PhoBERT.

- **Nguyen, D. Q., & Nguyen, A. T. (2020).** *PhoBERT: Pre-trained language models for Vietnamese*. Findings of EMNLP 2020.
- **Beltagy, I., Peters, M. E., & Cohan, A. (2020).** *Longformer: The Long-Document Transformer*. ([arXiv:2004.05150](https://arxiv.org/abs/2004.05150)).

**Liên hệ với VOV-TopicLens:** Định hướng bước phân tích phân bố độ dài ở Giai đoạn 03 và thiết kế kiến trúc Encoder ở Giai đoạn 07 (tách từ tiếng Việt vs. subword, chunking + aggregation vs. long-context encoder, và đối chiếu với baseline TF-IDF trên văn bản dài).

---

## 8. Độ bền vững Trước Lỗi ASR (Robustness to ASR Errors)

Đầu ra ASR trong môi trường phát thanh thực tế chịu ảnh hưởng của tạp âm môi trường, tiếng vang, giọng nói chồng lấn và lỗi nhận dạng tên riêng. Các mô hình hiểu ngôn ngữ nói (SLU) thường suy giảm hiệu năng đáng kể khi chạy trên transcript ASR nhiễu so với văn bản đã được con người biên tập.

- **Sundararaman, M. N., Kumar, A., & Vepa, J. (2021).** *PhonemeBERT: Joint Language Modelling of Phoneme Sequence and ASR Transcript*. Interspeech 2021.

**Liên hệ với VOV-TopicLens:** Củng cố thiết kế đánh giá theo cặp giữa bản `original` (ASR) và `edited` trong Giai đoạn 08 (`vov_evaluation/robustness/`) cũng như các phép thử tăng cường độ bền bằng character n-gram hoặc dữ liệu có nhiễu ASR. Việc nâng cấp ASR và khử nhiễu giọng nói được ghi nhận là hướng mở rộng tương lai ngoài phạm vi hiện tại.

---

## 9. Triển khai AI Tối ưu Tài nguyên (Resource-Efficient AI Deployment)

Để vận hành khả thi trên máy chủ CPU phổ thông không có GPU chuyên dụng, Student Model cần đạt độ trễ thấp, RAM nhỏ và dung lượng gọn. Ở pha huấn luyện, các kỹ thuật tinh chỉnh hiệu quả tham số như LoRA và QLoRA giúp giảm đáng kể VRAM GPU cho các mô hình SLM, còn ở pha suy luận CPU, các encoder gọn nhẹ hoặc mô hình tuyến tính/TF-IDF—tùy chọn xuất sang ONNX Runtime—là ứng viên trọng tâm.

- **Hu, E. J., Shen, Y., Wallis, P., Allen-Zhu, Z., Li, Y., Wang, S., Wang, L., & Chen, W. (2022).** *LoRA: Low-Rank Adaptation of Large Language Models*. ICLR 2022 ([arXiv:2106.09685](https://arxiv.org/abs/2106.09685)).
- **Dettmers, T., Pagnoni, A., Holtzman, A., & Zettlemoyer, L. (2023).** *QLoRA: Efficient Finetuning of Quantized LLMs*. NeurIPS 2023.

**Liên hệ với VOV-TopicLens:** Dẫn đường cho thử nghiệm SLM với LoRA/QLoRA ở Giai đoạn 07 và đo chuẩn tốc độ/bộ nhớ CPU ở Giai đoạn 08–09.

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
