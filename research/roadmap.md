# Project Roadmap (Through March 2027) — VOV-TopicLens

**Target Completion:** ~March 2027 (Applied AI Internship Research Project)

> **Note:** Target windows below are planning milestones and may shift depending on Phase 01 collection completion and human annotation availability.

| Phase | Module / Area | Status | Target Window | Key Deliverables & Exit Criteria |
| --- | --- | --- | --- | --- |
| **Phase 01** | `vov_data_collector` | **In Progress** | Q4 2026 | Complete authorized local collection of ~2,620 records (`original`, `edited`, `audio`), verified `state.sqlite3` & `manifest.jsonl`. |
| **Phase 02** | `vov_data_preprocessing` | Planned | Q4 2026 – Q1 2027 | DOCX extraction, NFC/Vietnamese normalization, corruption flagging, duplicate clustering (`duplicate_cluster_id`), clean local JSONL output. |
| **Phase 03** | `vov_data_analysis` & `notebooks` | Planned | Q1 2027 | Corpus statistics, transcript length & audio duration analysis, existing category audit, topic discovery, ASR vs. edited quality study. |
| **Phase 04** | `vov_taxonomy` | **Draft / Planned** | Q1 2027 | EDA-grounded Taxonomy v1.0 (`taxonomy.yaml`), refined `annotation_guideline.md`, pilot Inter-Annotator Agreement (IAA) verification. |
| **Phase 05** | `vov_dataset` & `schemas` | Planned | Q1 2027 | Leakage-free Gold Train / Gold Val / Gold Test human annotation & Unlabeled Pool versioned manifests with automated anti-leakage checks. |
| **Phase 06** | `vov_teacher` | Planned | Q1 – Q2 2027 | Teacher LLM benchmark on Gold Val, versioned structured-JSON prompts, batch pseudo-labeling on Unlabeled Pool, quality-filtered Silver Train. |
| **Phase 07** | `vov_student` | Planned | Q2 2027 | Traditional ML baselines, PhoBERT/encoder chunking models, LoRA/QLoRA SLM experiments, Gold-only vs. Silver-only vs. Gold+Silver distillation. |
| **Phase 08** | `vov_evaluation` | Planned | Q2 – Q3 2027 (by Mar 2027) | Final held-out Gold Test evaluation, Teacher–Student comparisons, ASR-noise robustness curves, CPU latency/memory benchmarks, error analysis. |
| **Phase 09** | `vov_deployment` | Planned | By March 2027 | Lightweight CPU inference API prototype (`api/`) and internal research demo (`demo/`) with ONNX/runtime benchmarking. |
| **Phase 10** | `research` | **Initialized / Ongoing** | Continuous through Mar 2027 | Continuously updated literature synthesis, experiment logs, and final internship research report/thesis. |

## Key Dependencies & Risk Register

- **Data Collection Throughput (Phase 01 → Phase 02)**: Downstream EDA and taxonomy design depend on completing or stabilizing raw collection without overloading internal systems.
- **Taxonomy Ambiguity (Phase 04)**: Mitigated by deferring category finalization until Phase 03 EDA and measuring pilot IAA before full Gold annotation.
- **Teacher Privacy & Provider Governance (Phase 06)**: Mitigated by prioritizing local LLM inference and requiring explicit organizational approval before any external API use.
- **Long Broadcast Transcripts & ASR Noise (Phase 07–08)**: Mitigated by evaluating TF-IDF baselines alongside chunked encoders and testing paired `original` vs. `edited` transcripts.

---

[Back to VOV-TopicLens Root README](../README.md)
