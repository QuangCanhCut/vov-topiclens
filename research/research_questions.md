# Research Questions — VOV-TopicLens

**Status:** Initialized (No experimental answers yet)

## Primary Research Questions

### RQ1: Taxonomy & Existing Label Reliability
**How reliable are existing system category assignments, and what topic taxonomy structure best captures the Vietnamese broadcast corpus under noisy ASR conditions?**
- *Sub-questions*:
  - What proportion of collected recordings lack labels or exhibit inconsistencies relative to human judgment?
  - How clearly can `primary_topic`, `secondary_topics`, `content_type`, `unknown`, and `insufficient_information` be separated with acceptable Inter-Annotator Agreement (IAA)?

### RQ2: Teacher LLM Pseudo-Labeling Quality
**To what extent can a Teacher LLM (local or organization-approved) generate accurate, schema-consistent Vietnamese broadcast topic pseudo-labels under zero-shot and few-shot prompting?**
- *Sub-questions*:
  - How much does few-shot prompting (using Gold Train exemplars) improve Teacher Macro F1 on Gold Validation compared to zero-shot prompting?
  - Which quality-filtering criteria (e.g., self-consistency, confidence proxies, prompt agreement) maximize Silver Train precision without severely shrinking coverage?

### RQ3: Effectiveness of Teacher–Student Distillation Across Data Regimes
**How do compact Student models trained on Gold-only, Silver-only, and Gold+Silver datasets compare against one another and against the Teacher LLM on the held-out Gold Test set?**
- *Sub-questions*:
  - Can a distilled Student trained on Gold+Silver outperform the same Student trained solely on limited Gold Train data?
  - Under what conditions does optional rationale-based distillation (Distilling Step-by-Step) or soft-label distillation outperform standard hard-label distillation?

### RQ4: Model Family Trade-offs (Accuracy vs. CPU Efficiency)
**Which Student model family (Traditional ML, Vietnamese/multilingual Encoders with chunking, or LoRA/QLoRA Small Generative LLMs) achieves the best trade-off between Macro F1 and CPU inference latency, memory, and model size?**
- *Sub-questions*:
  - How strong are TF-IDF + Linear SVM / Logistic Regression baselines on long Vietnamese broadcast transcripts relative to fine-tuned PhoBERT-family encoders?
  - What latency and memory savings are achieved by ONNX Runtime / quantization without degrading Macro F1?

### RQ5: Robustness to ASR Errors and Transcript Noise
**How severely do real-world ASR errors (noise, reverberation, overlapping speech, entity distortion) degrade topic classification performance, and how can Students be made more robust?**
- *Sub-questions*:
  - What is the performance gap when evaluating identical recordings using `original` (ASR) vs. `edited` transcripts?
  - Does training with `original` ASR variants, character n-grams, or Silver labels derived from noisy transcripts improve robustness on unedited ASR inputs?

---

[Back to VOV-TopicLens Root README](../README.md)
