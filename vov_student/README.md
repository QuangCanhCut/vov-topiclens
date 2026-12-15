# VOV Student Models & Knowledge Distillation (`vov_student`)

**Status:** Planned — Phase 07 of [VOV-TopicLens](../README.md)

## Overview

`vov_student` will train, distill, and compare resource-efficient Student classifiers designed to match high Teacher accuracy while remaining fast and lightweight enough for CPU-based deployment.

> **Current Status:** No pretrained weights have been downloaded and no model training has been started.

## Subdirectories & Candidate Research Approaches

### 1. `baselines/` — Traditional Machine Learning

- **TF-IDF** vectorization (word and character n-grams for robustness to ASR typos).
- **Linear SVM** (`LinearSVC` / calibrated linear classifiers).
- **Logistic Regression** with class-weighting options.

### 2. `encoder/` — Pretrained Encoder Language Models

- **PhoBERT** (monolingual Vietnamese RoBERTa-based encoder).
- **Alternative Vietnamese or Multilingual Encoders** (e.g., ViDeBERTa, XLM-RoBERTa — to be benchmarked in Phase 07).
- **Long-Document Chunking and Aggregation**: Sliding-window/hierarchical pooling strategies for broadcast transcripts exceeding standard 512-token (or PhoBERT 256-token) sequence limits.

### 3. `generative/` — Small Generative Language Models

- **Small Language Models (SLMs)** suitable for lightweight fine-tuning.
- **Supervised Fine-Tuning (SFT)** formatted for deterministic label output.
- **Parameter-Efficient Fine-Tuning**: **LoRA** and **QLoRA** configurations.

### 4. `distillation/` — Knowledge Distillation & Training Regimes

- **Hard-Label Distillation**: Training Student models on Teacher-generated categorical pseudo-labels (Silver Train).
- **Optional Soft-Label Distillation**: KL-divergence / temperature-scaled distillation if Teacher class probabilities or log-probabilities are accessible.
- **Optional Rationale-Based Distillation**: Multi-task supervision (inspired by Distilling Step-by-Step) when Teacher rationales are available and demonstrably improve data efficiency.
- **Controlled Data Regime Comparisons**:
  - **Gold-only** supervised training.
  - **Silver-only** distilled training.
  - **Gold + Silver** combined training (and optional noise-aware weighting/filtering).

---

[Back to VOV-TopicLens Root README](../README.md)
