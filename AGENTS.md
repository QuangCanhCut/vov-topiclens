# AGENTS.md — Guidance for AI Coding Agents in VOV-TopicLens

This file governs all AI coding agents working in the **VOV-TopicLens** repository. Read this file and the target module's `README.md` before planning or making any edits.

---

## 1. Project Context & Research Objectives

- **Project:** VOV-TopicLens — AI-Powered Vietnamese Broadcast Topic Classification (applied AI internship research targeting completion around March 2027).
- **Core Pipeline:** Raw data collection (~2,620 broadcast audio recordings + original ASR DOCX + optional edited DOCX) -> preprocessing & deduplication -> EDA -> grounded taxonomy design -> human-verified Gold & quality-controlled Silver datasets -> Teacher LLM pseudo-labeling -> Student distillation -> CPU efficiency & ASR-noise robustness evaluation -> lightweight CPU inference prototype.
- **Current Development Progress:**
  - `vov_data_collector/` (Phase 01): **Completed** (2,611 local records collected: 2,605 `original` DOCX, 2,569 `edited` DOCX, 2,151 `audio`; preserve collector & local data strictly).
  - `vov_data_preprocessing/`, `vov_data_analysis/`, `vov_dataset/`, `vov_teacher/`, `vov_student/`, `vov_evaluation/`, `vov_deployment/` (Phases 02, 03, 05–09): **Planned** (not yet implemented).
  - `vov_taxonomy/` (Phase 04): **Draft** (pending Phase 03 EDA).
  - `research/` (Phase 10): **Initialized / Living Docs**.

---

## 2. Non-Negotiable Safety & Preservation Rules

1. **Preserve Active Collector & Data:**
   - **Never** interrupt, kill, or restart a running `vov_data_collector` process.
   - **Never** delete, move, rename, overwrite, or edit `vov_data_collector/data/`, `vov_data_collector/selectors.json`, `vov_data_collector/.venv/`, `state.sqlite3`, or `manifest.jsonl`.
   - **Never** modify `vov_data_collector/collector.py` or its CLI behavior unless explicitly requested by the user for a specific Phase 01 task.
   - **Never** install, upgrade, or uninstall packages inside `vov_data_collector/.venv/` without explicit user instruction.
2. **Strict Data Security & Privacy:**
   - **Never** read, index, summarize, log, commit, or transmit actual internal audio recordings, DOCX transcripts, `manifest.jsonl`, `state.sqlite3`, `selectors.json`, cookies, tokens, credentials, or internal URLs to external AI services without explicit organizational authorization.
   - Use **synthetic examples only** in documentation, prompt examples, schemas, and tests.
   - Never hardcode local absolute paths, usernames, internal hostnames, or API keys in source files or configs.
3. **No Fabrication or Premature Finalization:**
   - **Never** invent datasets, metrics, benchmark numbers, model accuracies, or completed experiments.
   - **Never** finalize `vov_taxonomy/taxonomy.yaml` based on guesswork; taxonomy changes require empirical Phase 03 EDA evidence.
   - **Never** cite unverified academic papers; verify bibliographic details before adding citations.
   - **Never** add an open-source `LICENSE` file without explicit user approval.

---

## 3. Architecture & Module Responsibilities

Always inspect the relevant module's `README.md` before writing code:

- `vov_data_collector/` — Phase 01: Read-only Playwright UI downloader (preserve CLI & SQLite schema).
- `vov_data_preprocessing/` — Phase 02: DOCX extraction, NFC & Vietnamese normalization, corruption checks, exact/near-duplicate clustering, `original`/`edited` alignment, JSONL export to `data/interim/` and `data/processed/`.
- `vov_data_analysis/` & `notebooks/` — Phase 03: Corpus statistics, length/duration analysis, missingness, duplicates, existing category audit, topic discovery, ASR error analysis.
- `vov_taxonomy/` — Phase 04: Draft -> v1.0 topic taxonomy (`primary_topic`, `secondary_topics`, `content_type`, `UNKNOWN`, `INSUFFICIENT_INFORMATION`) and annotation guidelines.
- `vov_dataset/` & `schemas/` — Phase 05: Gold Train/Val/Test, Unlabeled Pool, Silver Train, IAA QC, dataset versioning, group-aware splitting, anti-leakage checks.
- `vov_teacher/` — Phase 06: Versioned prompts (`prompts/`), local/approved providers (`providers/`), structured JSON parsing, Teacher benchmarking, provenance, pseudo-label filtering.
- `vov_student/` — Phase 07: `baselines/` (TF-IDF, Linear SVM, Logistic Regression), `encoder/` (PhoBERT/encoders + chunking), `generative/` (SLM SFT/LoRA/QLoRA), `distillation/` (hard-label, optional soft-label, optional rationale-based; Gold-only vs. Silver-only vs. Gold+Silver).
- `vov_evaluation/` — Phase 08: `metrics/`, `robustness/` (ASR noise vs. edited transcripts), `benchmarks/` (CPU latency, throughput, memory, model size).
- `vov_deployment/` — Phase 09: `api/` and `demo/` lightweight CPU serving prototype.
- `research/` — Phase 10: Literature review, RQs, methodology, experiment log, roadmap.

---

## 4. Coding Conventions & Dependency Management

- **Inspect First:** Read target files and module READMEs before editing.
- **No Empty Stubs:** Do not create empty placeholder `.py` modules pretending to implement future phases. Add code only when implementing a scheduled phase task.
- **Modular Dependencies:** Keep module `requirements.txt` files isolated by phase. Never force users to install Playwright, PyTorch, Transformers, and FastAPI in one monolithic root environment unless explicitly justified. Keep dev tools (`pytest`, `ruff`, `pre-commit`) in `requirements-dev.txt`.
- **Code Quality:** Write small, single-purpose, type-annotated Python functions (`Python 3.10+`), clear docstrings, explicit error handling, and clean Ruff formatting/linting.
- **Configs:** Track sanitized `configs/*.example.yaml` and `.env.example`; store local overrides in git-ignored `configs/*.local.yaml` or `.env`.

---

## 5. Testing, Reproducibility & Anti-Leakage Standards

- **Testing (`tests/`):** Write `pytest` unit tests using explicitly reviewed synthetic fixtures (`tests/fixtures/synthetic/`). Tests must never depend on `vov_data_collector/data/` or `data/`.
- **Reproducibility:** Set explicit random seeds (`seed=42` by default), pin dataset versions, log Teacher `prompt_version` and `model_name`, and log every experiment in `research/experiment_log.md`.
- **Dataset Versioning & Anti-Leakage (Mandatory):**
  1. Cluster exact and near-duplicates (`duplicate_cluster_id`) **before** splitting; never let a cluster span splits.
  2. Never separate paired `original` and `edited` transcripts of the same recording across train and test sets.
  3. Keep `Gold Test` strictly locked away from Teacher prompt tuning, few-shot selection, pseudo-labeling, Student training, and hyperparameter search.

---

## 6. Git Workflow & Documentation Sync

- **Work from Root:** Always execute Git commands from the repository root (`VOV-TopicLens/`), never inside a nested module directory.
- **Explicit Staging Only:** Never run `git add .`, `git add -A`, or `git add -f` on data/artifact paths. Stage explicit reviewed file paths only.
- **Pre-Commit Checks:** Run `git status --short`, `git diff --cached --name-only`, `git diff --cached --check`, and `git check-ignore -v` on data/secret paths before committing. Scan staged diffs for accidental secrets, tokens, private paths, or internal URLs.
- **No Destructive Git Commands:** Never use `git push --force`, `git reset --hard`, or `git clean`.
- **Update Docs After Each Phase:** Whenever a phase milestone is implemented or updated, update the module's `README.md`, `requirements.txt`, root `README.md` progress table, and `research/experiment_log.md` / `research/roadmap.md` to reflect actual verified state.
