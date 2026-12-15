# Literature Review — VOV-TopicLens

**Status:** Living Research Document (Initialization Baseline)

This review surveys the nine foundational research directions underpinning **VOV-TopicLens** and connects each area to open design questions for Vietnamese broadcast topic classification. Only verified bibliographic references are cited.

---

## 1. LLM-Based Text Annotation

Manually labeling thousands of long-form broadcast transcripts is slow and costly when specialized editorial staff have limited bandwidth. Recent studies demonstrate that instruction-tuned Large Language Models (LLMs) can generate zero-shot and few-shot annotations that rival or surpass crowd-workers at substantially lower unit cost, while still requiring careful prompt validation and human verification to prevent bias and hallucination.

- **Gilardi, F., Alizadeh, M., & Kubli, M. (2023).** *ChatGPT outperforms crowd workers for text-annotation tasks*. Proceedings of the National Academy of Sciences (PNAS).
- **Tan, Z., Li, D., Wang, S., Beigi, A., Jiang, B., Bhattacharjee, A., Karami, M., Li, J., Cheng, L., & Liu, H. (2024).** *Large Language Models for Data Annotation and Synthesis: A Survey*. Proceedings of EMNLP 2024 ([arXiv:2402.13446](https://arxiv.org/abs/2402.13446)).

**Relevance to VOV-TopicLens:** Guides zero-shot/few-shot prompt design, structured JSON output enforcement, and quality assessment protocols on Gold Validation before generating Silver Train pseudo-labels.

---

## 2. Weak Supervision and Pseudo-Labeling

When most records in a corpus are unlabeled (~2,620 broadcast items, with existing labels incomplete or noisy), weak supervision and pseudo-labeling bridge the gap between small human-verified sets and full-corpus training. Classical pseudo-labeling uses confident model predictions as hard targets alongside labeled samples, while programmatic weak supervision combines multiple noisy labeling signals.

- **Lee, D.-H. (2013).** *Pseudo-Label: The Simple and Efficient Semi-Supervised Learning Method for Deep Neural Networks*. ICML 2013 Workshop on Challenges in Representation Learning.
- **Ratner, A., Bach, S. H., Ehrenberg, H., Fries, J., Wu, S., & Ré, C. (2017).** *Snorkel: Rapid Training Data Creation with Weak Supervision*. Proceedings of the VLDB Endowment (PVLDB), 11(3), 269–282.

**Relevance to VOV-TopicLens:** Informs how Teacher LLM pseudo-labels—and potentially weak heuristics from existing system metadata—can be combined and filtered without assuming existing system labels are ground truth.

---

## 3. Teacher–Student Learning

In Teacher–Student paradigms, a high-capacity model (or ensemble) transfers predictive capability into a compact Student model suitable for production constraints. Adding controlled perturbation/noise to the Student (such as dropout or text perturbation) while keeping Teacher predictions clean can improve Student generalization and robustness.

- **Xie, Q., Luong, M.-T., Hovy, E., & Le, Q. V. (2020).** *Self-training with Noisy Student improves ImageNet classification*. CVPR 2020 ([arXiv:1911.04252](https://arxiv.org/abs/1911.04252)).
- **Sanh, V., Debut, L., Chaumond, J., & Wolf, T. (2019).** *DistilBERT, a distilled version of BERT: smaller, faster, cheaper and lighter*. ([arXiv:1910.01108](https://arxiv.org/abs/1910.01108)).

**Relevance to VOV-TopicLens:** Motivates separating Teacher selection (accuracy-oriented) from Student selection (CPU-efficiency-oriented) and comparing Gold-only vs. Silver-only vs. Gold+Silver regimes.

---

## 4. Knowledge Distillation

Classical Knowledge Distillation trains a Student model to match the Teacher's output distribution (soft targets via temperature-scaled softmax) or hard class assignments. When Teacher APIs only expose discrete text outputs, distillation relies on hard labels (and confidence/consistency proxies); when logits or class probabilities are accessible from local Teachers, soft-target distillation becomes feasible.

- **Hinton, G., Vinyals, O., & Dean, J. (2015).** *Distilling the Knowledge in a Neural Network*. ([arXiv:1503.02531](https://arxiv.org/abs/1503.02531)).

**Relevance to VOV-TopicLens:** Frames the experimental comparison between hard-label distillation (applicable to any Teacher) and optional soft-label distillation (if local Teacher probabilities are available).

---

## 5. Distilling Step-by-Step

Standard label-only distillation discards the reasoning chain behind a Teacher's classification. *Distilling Step-by-Step* trains compact models in a multi-task setup to predict both the target label and the Teacher's intermediate rationale, often improving data efficiency when labeled data is scarce.

- **Hsieh, C.-Y., Li, C.-L., Yeh, C.-K., Nakhost, H., Fujii, Y., Ratner, A., Krishna, R., Lee, C.-Y., & Pfister, T. (2023).** *Distilling Step-by-Step! Outperforming Larger Language Models with Less Training Data and Smaller Model Sizes*. Findings of ACL 2023 ([arXiv:2305.02301](https://arxiv.org/abs/2305.02301)).

**Relevance to VOV-TopicLens:** Motivates optional rationale-based distillation experiments in Phase 07 (`vov_student/distillation/`), evaluated against simpler hard-label distillation on accuracy and CPU inference cost.

---

## 6. Learning with Noisy Labels

Both legacy system categories and Teacher-generated pseudo-labels contain label noise. Confident Learning estimates the joint distribution of noisy vs. true labels to identify likely mislabeled examples and prune or re-weight corrupted training targets before final model fitting.

- **Northcutt, C. G., Jiang, L., & Chuang, I. L. (2021).** *Confident Learning: Estimating Uncertainty in Dataset Labels*. Journal of Artificial Intelligence Research (JAIR), 70, 1373–1411 (DOI: `10.1613/jair.1.12125`).

**Relevance to VOV-TopicLens:** Guides Silver Train quality filtering, audit of legacy VOV categories in Phase 03, and sample-selection strategies in Phase 06/07.

---

## 7. Long Document Classification and Vietnamese Encoders

Broadcast news and talkshow transcripts frequently exceed standard Transformer context windows (for example, 512 tokens or PhoBERT's 256-subword limit). Options include sparse long-context attention mechanisms and hierarchical chunking/pooling over monolingual Vietnamese encoders such as PhoBERT.

- **Nguyen, D. Q., & Nguyen, A. T. (2020).** *PhoBERT: Pre-trained language models for Vietnamese*. Findings of EMNLP 2020.
- **Beltagy, I., Peters, M. E., & Cohan, A. (2020).** *Longformer: The Long-Document Transformer*. ([arXiv:2004.05150](https://arxiv.org/abs/2004.05150)).

**Relevance to VOV-TopicLens:** Shapes Phase 03 length analysis and Phase 07 encoder architecture decisions (word segmentation vs. subword tokenization, chunking + aggregation vs. long-context encoders, and TF-IDF baselines on long transcripts).

---

## 8. Robustness to ASR Errors

Automatic Speech Recognition (ASR) outputs in real broadcast environments suffer from environmental noise, reverberation, overlapping speech, and out-of-vocabulary proper-noun errors. Spoken Language Understanding (SLU) models can degrade significantly when evaluated on noisy ASR transcripts compared to human-edited text.

- **Sundararaman, M. N., Kumar, A., & Vepa, J. (2021).** *PhonemeBERT: Joint Language Modelling of Phoneme Sequence and ASR Transcript*. Interspeech 2021.

**Relevance to VOV-TopicLens:** Supports paired evaluation on `original` (ASR) vs. `edited` transcripts in Phase 08 (`vov_evaluation/robustness/`) and motivates character n-gram / noise-augmented training comparisons. Speech enhancement and ASR pipeline upgrades are noted as complementary future work outside the current classification scope.

---

## 9. Resource-Efficient AI Deployment

For practical deployment on standard CPU servers without dedicated GPUs, Student models must meet strict latency, throughput, and memory budgets. During training, parameter-efficient fine-tuning methods such as LoRA and QLoRA reduce GPU VRAM requirements for small generative baselines, while compact encoders or linear/TF-IDF models—optionally exported to ONNX Runtime—target low-latency CPU serving.

- **Hu, E. J., Shen, Y., Wallis, P., Allen-Zhu, Z., Li, Y., Wang, S., Wang, L., & Chen, W. (2022).** *LoRA: Low-Rank Adaptation of Large Language Models*. ICLR 2022 ([arXiv:2106.09685](https://arxiv.org/abs/2106.09685)).
- **Dettmers, T., Pagnoni, A., Holtzman, A., & Zettlemoyer, L. (2023).** *QLoRA: Efficient Finetuning of Quantized LLMs*. NeurIPS 2023.

**Relevance to VOV-TopicLens:** Guides training-cost control for generative SLM students (Phase 07) and CPU latency/memory benchmarking against deployment candidates (Phases 08–09).

---

[Back to VOV-TopicLens Root README](../README.md)
