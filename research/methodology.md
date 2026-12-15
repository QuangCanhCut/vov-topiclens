# Research Methodology — VOV-TopicLens

**Status:** Planned Methodology Blueprint (Phases 02–09 not yet executed)

## 1. End-to-End Experimental Pipeline

```text
Phase 01: Collection ──▶ Phase 02: Preprocessing & Deduplication ──▶ Phase 03: EDA
                                                                          │
                                                                          ▼
Phase 05: Leakage-Free Splits ◀── Phase 04: Taxonomy v1.0 & Guidelines ───┘
        │
        ├──▶ Gold Train / Gold Val / Gold Test (Human Verified; Gold Test Locked)
        │
        └──▶ Unlabeled Pool ──▶ Phase 06: Teacher LLM ──▶ Filtered Silver Train
                                                               │
                                                               ▼
Phase 09: CPU API Demo ◀── Phase 08: Evaluation & Robustness ◀── Phase 07: Student Training
```

## 2. Data Preparation & Deduplication (Phases 02–03)

1. Read raw DOCX/audio files and `manifest.jsonl` strictly read-only from `vov_data_collector/data/`.
2. Normalize DOCX text (Unicode NFC, whitespace cleanup, corruption detection) and pair `original` and `edited` transcripts per `local_key`.
3. Cluster exact and near-duplicate recordings (`duplicate_cluster_id`) prior to any sampling or splitting.
4. Perform Phase 03 EDA (length distributions, missing modalities, existing category audit, topic discovery, ASR vs. edited divergence) before drafting Taxonomy v1.0.

## 3. Taxonomy & Gold Standard Construction (Phases 04–05)

1. Refine `vov_taxonomy/taxonomy.yaml` and `annotation_guideline.md` from draft to v1.0 using empirical EDA findings and pilot IAA measurement.
2. Construct **Gold Train**, **Gold Validation**, and **Gold Test** via human annotation with stratified group splitting on `duplicate_cluster_id`.
3. Enforce strict anti-leakage guarantees:
   - Never split duplicate clusters across partitions.
   - Never separate paired `original` and `edited` transcripts of the same recording across train and test.
   - Never expose **Gold Test** to prompt engineering, few-shot exemplar retrieval, pseudo-labeling, Student training, or hyperparameter tuning.

## 4. Teacher Pseudo-Labeling & Quality Control (Phase 06)

1. Evaluate candidate Teacher LLMs (local runtimes first; cloud APIs only with explicit organizational approval) and versioned prompts on **Gold Validation**.
2. Enforce structured JSON outputs matching the finalized taxonomy schema.
3. Run batch inference on the **Unlabeled Training Pool** only.
4. Filter pseudo-labels into **Silver Train** using agreement/confidence heuristics and targeted human spot checks; record full provenance (`teacher_model`, `prompt_version`, `transcript_variant`).

## 5. Student Modeling & Distillation Comparisons (Phase 07)

Evaluate three candidate Student tracks under controlled training-data regimes (**Gold-only**, **Silver-only**, **Gold+Silver**) with fixed random seeds:

- **Traditional ML**: TF-IDF (word/char n-grams) + Linear SVM / Logistic Regression.
- **Encoder Language Models**: PhoBERT and alternative Vietnamese/multilingual encoders with chunking/pooling for long transcripts.
- **Generative SLMs**: Compact open-weights SLMs fine-tuned via SFT / LoRA / QLoRA.
- **Distillation Regimes**: Hard-label distillation (baseline), optional soft-label distillation (if logits are available), and optional rationale-based distillation.

## 6. Evaluation, ASR Robustness & Efficiency Benchmarking (Phase 08)

- **Quality Metrics**: Accuracy, Macro F1, Weighted F1, per-class Precision/Recall, Confusion Matrix, and Student-vs-Teacher gap on **Gold Test**.
- **ASR Noise Robustness**: Paired `original` vs. `edited` evaluation on recordings having both variants, plus error stratification by transcript quality indicators.
- **CPU Efficiency**: Single-record and batch latency (P50/P95), throughput, peak RSS RAM, and model artifact size on CPU hardware.

## 7. Reproducibility & Governance

- Log every experiment in [`experiment_log.md`](experiment_log.md) with dataset version, model configuration, random seed, and verified metrics.
- Keep all internal transcripts, audio, manifests, and private model outputs strictly local and out of Git.

---

[Back to VOV-TopicLens Root README](../README.md)
