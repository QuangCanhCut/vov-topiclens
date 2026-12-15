# Experiment Log — VOV-TopicLens

**Status:** Initialized — No model training, Teacher inference, or evaluation experiments have been run yet.

## Logging Rules

1. Every experiment (EDA topic clustering, Teacher prompt benchmark, Student training, distillation ablation, or CPU benchmark) must receive a unique `Experiment ID` (e.g., `EXP-2027-001`).
2. Never record fabricated, estimated, or unverified metrics.
3. Record exact dataset version tags, split names (e.g., `gold_val` vs. `gold_test`), random seeds, and commit hashes.
4. Do not paste raw VOV transcripts or sensitive internal metadata into `Observations`. Summarize error patterns abstractly or using synthetic examples.

---

## Experiment Entry Template

Copy this template for each new experiment:

```markdown
## [EXP-YYYY-NNN] Short Descriptive Title

- **Date:** YYYY-MM-DD
- **Phase:** Phase 0X (Module Name)
- **Author / Agent:** Name
- **Git Commit:** `<commit-hash>`

### Hypothesis
State the testable hypothesis clearly before running the experiment.

### Dataset Version & Splits
- **Dataset Version:** `vX.Y.Z`
- **Train Split:** (e.g., `gold_train` / `silver_train` / `gold_train+silver_train`)
- **Evaluation Split:** (e.g., `gold_val` — reserve `gold_test` strictly for final held-out checks)
- **Transcript Variant:** (e.g., `original` / `edited` / `mixed`)

### Model & Training Configuration
- **Model Family / Name:**
- **Config File:** `configs/...`
- **Prompt Version (if Teacher):**
- **Random Seed:** `42`
- **Hardware:** (CPU / GPU model, RAM)

### Metrics
| Metric | Value | Notes |
| --- | --- | --- |
| Accuracy | TBD | |
| Macro F1 | TBD | |
| Weighted F1 | TBD | |
| CPU Latency (P50 / P95 ms) | TBD | |
| Peak RAM (MB) | TBD | |

### Observations
Concise empirical observations (class-level behavior, failure modes, ASR-noise sensitivity).

### Limitations
Known constraints, sample size caveats, or confounders.

### Conclusion
Accept / Reject / Revise hypothesis and next action.
```

---

## Recorded Experiments

*No experiments executed yet. Repository is currently at Phase 01 (Data Collection).*

---

[Back to VOV-TopicLens Root README](../README.md)
