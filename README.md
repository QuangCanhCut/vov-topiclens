# VOV TopicLens — AI-Powered Vietnamese Broadcast Topic Classification

**VOV-TopicLens** is an applied AI research repository investigating **LLM-assisted data annotation, quality-controlled pseudo-labeling, and knowledge distillation** for resource-efficient Vietnamese broadcast topic classification.

> **Project Status:** Research Initialization & Phase 01 Data Collection (**In Progress**). All downstream modules (`Phase 02`–`Phase 09`) are **Planned** (or **Draft** for taxonomy). This repository is **not** an official production system and contains no fabricated benchmark metrics, finalized taxonomy labels, or internal organizational data.

---

## 1. Research Background and Motivation

Broadcast media archives accumulate thousands of spoken-audio recordings and automatic speech recognition (ASR) transcripts. In the target internal speech-to-text system (~2,620 broadcast recordings):

- Most records lack verified topic labels, and legacy category assignments may be incomplete or inaccurate.
- Each record may include up to three file modalities: an MP3/audio recording, an original ASR-generated DOCX transcript, and (when available) a human-edited DOCX transcript.
- Real broadcast audio frequently contains environmental noise, reverberation, overlapping speech, and ASR transcription errors (including named-entity distortion and missing punctuation).

Manual editorial labeling of the entire archive is expensive, while deploying large language models directly in production is often impractical on CPU-only organizational infrastructure.

## 2. Problem Statement

Given noisy, variable-length Vietnamese broadcast transcripts from a mostly unlabeled corpus (~2,620 recordings), how can we:

1. Construct a reliable topic taxonomy and leakage-free evaluation benchmark without leaking test samples or separating paired transcripts?
2. Leverage a high-capacity **Teacher LLM** to annotate an unlabeled training pool into a quality-controlled **Silver Dataset**?
3. Distill that capability into compact **Student Models** that remain accurate under noisy ASR transcripts while meeting lightweight **CPU inference** constraints?

## 3. Research Objectives

- Collect and inventory raw recordings and transcripts safely via authorized local collection ([`vov_data_collector/`](vov_data_collector/README.md)).
- Preprocess, normalize, align (`original` vs. `edited`), and deduplicate transcripts into versioned local datasets ([`vov_data_preprocessing/`](vov_data_preprocessing/README.md)).
- Conduct empirical exploratory data analysis (EDA) before designing any taxonomy ([`vov_data_analysis/`](vov_data_analysis/README.md)).
- Design a grounded Vietnamese broadcast topic taxonomy and annotation guideline ([`vov_taxonomy/`](vov_taxonomy/README.md)).
- Establish a human-verified **Gold Dataset** (Train, Validation, and strictly isolated Test) alongside a quality-controlled **Silver Train** dataset ([`vov_dataset/`](vov_dataset/README.md)).
- Benchmark Teacher LLM zero-shot/few-shot structured pseudo-labeling ([`vov_teacher/`](vov_teacher/README.md)).
- Train and compare traditional ML models, encoder language models, and small generative LLMs under Gold-only, Silver-only, and Gold+Silver distillation regimes ([`vov_student/`](vov_student/README.md)).
- Evaluate classification quality, Teacher–Student retention, CPU efficiency, and robustness under noisy ASR transcripts ([`vov_evaluation/`](vov_evaluation/README.md)).
- Prototype a lightweight CPU inference API and demonstration interface ([`vov_deployment/`](vov_deployment/README.md)).

## 4. Proposed Teacher–Student Approach

VOV-TopicLens separates **annotation capability** from **deployment efficiency**:

1. **Teacher Stage (Offline Annotation):** A large Teacher LLM (local runtime or organization-approved provider, not yet selected) labels the deduplicated **Unlabeled Training Pool** using versioned, structured-JSON prompts tuned exclusively on **Gold Validation**.
2. **Quality Control:** Raw pseudo-labels undergo schema validation, consistency/confidence filtering, and targeted human spot-checking to produce **Silver Train**.
3. **Student Stage (Distillation & Compact Training):** Lightweight Student models train on Gold-only, Silver-only, and Gold+Silver datasets via hard-label knowledge distillation (and optionally soft-label or rationale-based distillation where supported).
4. **Deployment Target:** The winning Student model targets low-latency CPU serving without external LLM API dependencies at inference time.

## 5. System Architecture

```mermaid
flowchart TD
    A["Authorized VOV UI (Phase 01: In Progress)"] --> B["vov_data_collector (Playwright + SQLite)"]
    B --> C["Local Raw Store: audio + original/edited DOCX (Git-ignored)"]
    C --> D["Phase 02: vov_data_preprocessing (Planned)"]
    D --> E["Phase 03: vov_data_analysis & notebooks (Planned)"]
    E --> F["Phase 04: vov_taxonomy Draft -> v1.0 (Planned)"]
    D --> G["Phase 05: vov_dataset & Leakage-Free Splits (Planned)"]
    F --> G
    G --> H["Gold Train / Gold Val / Gold Test (Human Verified)"]
    G --> I["Unlabeled Training Pool"]
    I --> J["Phase 06: vov_teacher LLM Pseudo-Labeling (Planned)"]
    H -.->|"Prompt Tuning on Gold Val Only"| J
    J --> K["Quality-Filtered Silver Train"]
    H -->|"Gold Train"| L["Phase 07: vov_student & Distillation (Planned)"]
    K -->|"Silver Train"| L
    L --> M["Phase 08: vov_evaluation & ASR Robustness (Planned)"]
    H -->|"Locked Gold Test"| M
    M --> N["Phase 09: vov_deployment CPU API & Demo (Planned)"]
```

## 6. Project Structure

```text
VOV-TopicLens/
├── README.md                        # Root research documentation
├── AGENTS.md                        # Instructions for AI coding agents
├── .gitignore                       # Project-wide privacy & artifact exclusions
├── .gitattributes                   # Cross-platform line endings & binary rules
├── .env.example                     # Sanitized environment template
├── requirements.txt                 # Root modular dependency policy
├── requirements-dev.txt             # Dev tooling (pytest, ruff, pre-commit)
├── configs/                         # Sanitized configuration templates
├── vov_data_collector/              # Phase 01: Active Playwright collector (In Progress)
├── vov_data_preprocessing/          # Phase 02: DOCX extraction & deduplication (Planned)
├── vov_data_analysis/               # Phase 03: Corpus EDA & ASR quality analysis (Planned)
├── notebooks/                       # Exploratory Jupyter notebooks (Planned)
├── vov_taxonomy/                    # Phase 04: Draft taxonomy & annotation guidelines (Draft)
├── vov_dataset/                     # Phase 05: Gold/Silver splits & anti-leakage (Planned)
├── schemas/                         # Data contracts & JSON schemas (Planned)
├── vov_teacher/                     # Phase 06: Teacher LLM prompts & providers (Planned)
├── vov_student/                     # Phase 07: Baselines, encoders, SLMs, distillation (Planned)
├── vov_evaluation/                  # Phase 08: Metrics, ASR robustness, CPU benchmarks (Planned)
├── vov_deployment/                  # Phase 09: Lightweight CPU API & demo (Planned)
├── research/                        # Phase 10: Literature review, RQs, methodology, logs
├── scripts/                         # Planned CLI pipeline entrypoints
├── tests/                           # Synthetic-fixture unit/integration tests
├── data/                            # Local processed/gold/silver/splits (Git-ignored)
├── artifacts/                       # Local models/checkpoints/predictions/reports (Git-ignored)
└── logs/                            # Local execution logs (Git-ignored)
```

## 7. Dataset Construction Methodology

All future dataset splits in Phase 05 enforce strict anti-leakage invariants:

- **Partitions:** `Gold Train`, `Gold Validation`, `Gold Test` (human-verified), `Unlabeled Training Pool`, and `Silver Train` (Teacher pseudo-labeled).
- **Duplicate Clustering Before Splitting:** Exact and near-duplicate transcripts are grouped into `duplicate_cluster_id` clusters prior to splitting; entire clusters are assigned atomically to a single split.
- **Paired Transcript Co-Location:** Original ASR (`original`) and human-edited (`edited`) transcripts from the same recording must never be separated across training and test sets.
- **Strict Gold Test Isolation:** `Gold Test` is independently annotated by humans and excluded from Teacher prompt optimization, few-shot example selection, pseudo-label generation, Student training, and hyperparameter selection.

## 8. Research Questions

The research investigates five core questions detailed in [`research/research_questions.md`](research/research_questions.md):

- **RQ1:** Taxonomy design and reliability of existing system labels under noisy ASR transcripts.
- **RQ2:** Zero-shot vs. few-shot Teacher LLM pseudo-labeling accuracy and quality-filtering trade-offs.
- **RQ3:** Effectiveness of Gold-only, Silver-only, and Gold+Silver distillation (hard-label, optional soft-label, optional rationale-based).
- **RQ4:** Accuracy-vs-CPU efficiency trade-offs across Traditional ML, Vietnamese Encoders, and fine-tuned SLMs.
- **RQ5:** Performance degradation under real-world ASR errors (`original` vs. `edited` transcripts) and mitigation strategies.

## 9. Candidate Models

> **Note:** Neither the Teacher LLM nor the final Student architecture has been selected yet.

- **Teacher LLM Candidates (Phase 06, Planned):** Local open-weights LLMs (for on-premise privacy) and/or organization-approved LLM providers evaluated on Gold Validation with structured JSON outputs.
- **Student Candidates (Phase 07, Planned):**
  - *Traditional ML:* TF-IDF (word/char n-grams) + Linear SVM / Logistic Regression.
  - *Encoder Models:* PhoBERT and alternative Vietnamese or multilingual encoders with long-document chunking and aggregation.
  - *Generative SLMs:* Small Language Models trained with SFT, LoRA, or QLoRA.
  - *Distillation Modes:* Hard-label distillation, optional soft-label distillation (when probabilities are accessible), and optional rationale-based distillation.

## 10. Evaluation Methodology

Planned evaluation in [`vov_evaluation/`](vov_evaluation/README.md) covers:

- **Classification Quality:** Accuracy, Macro F1, Weighted F1, Precision/Recall, per-class metrics, Confusion Matrix, and Teacher–Student comparison on held-out Gold Test.
- **CPU Efficiency:** Inference latency, throughput, peak RAM usage, and serialized model size.
- **ASR Noise Robustness:** Paired evaluation across `original` (ASR) and `edited` transcripts, plus error analysis and ablation studies.

## 11. Current Development Progress

| Phase | Module | Status | Notes |
| --- | --- | --- | --- |
| 01 | [`vov_data_collector`](vov_data_collector/README.md) | **In Progress** | Active Playwright UI collector preserving local raw downloads |
| 02 | [`vov_data_preprocessing`](vov_data_preprocessing/README.md) | Planned | Architecture and requirements template defined |
| 03 | [`vov_data_analysis`](vov_data_analysis/README.md) & [`notebooks`](notebooks/README.md) | Planned | Pending completion of Phases 01–02 |
| 04 | [`vov_taxonomy`](vov_taxonomy/README.md) | **Draft / Planned** | Placeholder schema only; finalized after EDA |
| 05 | [`vov_dataset`](vov_dataset/README.md) & [`schemas`](schemas/README.md) | Planned | Leakage-prevention invariants documented |
| 06 | [`vov_teacher`](vov_teacher/README.md) | Planned | No Teacher model selected; no external API calls made |
| 07 | [`vov_student`](vov_student/README.md) | Planned | Candidate tracks documented; no weights downloaded |
| 08 | [`vov_evaluation`](vov_evaluation/README.md) | Planned | Metrics & robustness protocols defined |
| 09 | [`vov_deployment`](vov_deployment/README.md) | Planned | Candidate stack only; not deployed |
| 10 | [`research`](research/literature_review.md) | **Initialized / Ongoing** | Literature review, RQs, methodology, experiment template, roadmap |

## 12. Installation and Quick Start (Existing Collector)

Dependencies are kept modular per phase so contributors do not need to install heavy ML frameworks to run the collector.

On Windows PowerShell inside [`vov_data_collector/`](vov_data_collector/README.md):

```powershell
cd vov_data_collector
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium

# One-time selector calibration (requires manual browser login)
.\.venv\Scripts\python.exe collector.py --setup

# Trial run on 3 incomplete records
.\.venv\Scripts\python.exe collector.py --mode docs --limit 3
```

> **Important:** If an active collector session is already running, do **not** interrupt it, modify `.venv/`, or alter `vov_data_collector/data/`. See [`vov_data_collector/README.md`](vov_data_collector/README.md) for full CLI flags, resume instructions, and troubleshooting.

## 13. Module & Research Documentation Index

- **Phase 01:** [`vov_data_collector/README.md`](vov_data_collector/README.md)
- **Phase 02:** [`vov_data_preprocessing/README.md`](vov_data_preprocessing/README.md)
- **Phase 03:** [`vov_data_analysis/README.md`](vov_data_analysis/README.md) · [`notebooks/README.md`](notebooks/README.md)
- **Phase 04:** [`vov_taxonomy/README.md`](vov_taxonomy/README.md) · [`vov_taxonomy/taxonomy.yaml`](vov_taxonomy/taxonomy.yaml) · [`vov_taxonomy/annotation_guideline.md`](vov_taxonomy/annotation_guideline.md)
- **Phase 05:** [`vov_dataset/README.md`](vov_dataset/README.md) · [`schemas/README.md`](schemas/README.md)
- **Phase 06:** [`vov_teacher/README.md`](vov_teacher/README.md)
- **Phase 07:** [`vov_student/README.md`](vov_student/README.md)
- **Phase 08:** [`vov_evaluation/README.md`](vov_evaluation/README.md)
- **Phase 09:** [`vov_deployment/README.md`](vov_deployment/README.md)
- **Phase 10 (Research):**
  - [`research/literature_review.md`](research/literature_review.md)
  - [`research/research_questions.md`](research/research_questions.md)
  - [`research/methodology.md`](research/methodology.md)
  - [`research/experiment_log.md`](research/experiment_log.md)
  - [`research/roadmap.md`](research/roadmap.md)
- **Supporting:** [`configs/README.md`](configs/README.md) · [`tests/README.md`](tests/README.md) · [`scripts/README.md`](scripts/README.md)

## 14. Roadmap Through March 2027

- **Q4 2026:** Complete Phase 01 raw data collection and begin Phase 02 preprocessing/deduplication.
- **Q1 2027:** Finish Phase 03 EDA, finalize Phase 04 Taxonomy v1.0 via pilot IAA, and build Phase 05 leakage-free Gold/Unlabeled splits.
- **Q1–Q2 2027:** Benchmark Phase 06 Teacher LLM prompting and generate quality-filtered Silver Train.
- **Q2–Q3 2027 (Target Completion ~March 2027):** Complete Phase 07 Student training & distillation comparisons, Phase 08 Gold Test + ASR-noise + CPU benchmarks, and Phase 09 lightweight API prototype.

See [`research/roadmap.md`](research/roadmap.md) for detailed milestones and risk mitigations.

## 15. Data Privacy and Security Policy

- All internal recordings (`audio/`), transcripts (`original/`, `edited/`), SQLite state (`state.sqlite3`), download manifests (`manifest.jsonl`), browser selectors (`selectors.json`), credentials, `.env` files, and trained checkpoints/datasets must remain strictly local and git-ignored.
- Never read, index, summarize, or transmit actual internal recordings, transcripts, manifests, or authentication data to unapproved external AI services.
- Documentation, configuration templates, and automated tests must use synthetic examples only.

## 16. Current Limitations

- Raw data collection is still in progress; corpus-wide distributions and actual ASR error rates are not yet quantified.
- The topic taxonomy is currently a draft placeholder and cannot be finalized until Phase 03 EDA completes.
- No Teacher LLM, Student architecture, or deployment runtime has been trained, benchmarked, or selected yet.
- Downstream processing modules (`Phase 02`–`Phase 09`) are scaffolded with documentation and dependency templates only.

## 17. Future Research Directions

- **Speech Enhancement & ASR Improvement:** Upstream acoustic denoising or domain-adapted Vietnamese ASR fine-tuning (documented as future research extensions beyond the current transcript-classification scope).
- **Audio-Text Multimodal Classification:** Incorporating acoustic/prosodic embeddings alongside noisy ASR transcripts.
- **Confidence Calibration & Human-in-the-Loop Active Learning:** Prioritizing low-confidence broadcast items for editorial review.
