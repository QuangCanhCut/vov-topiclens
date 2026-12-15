# VOV Dataset Construction (`vov_dataset`)

**Status:** Planned — Phase 05 of [VOV-TopicLens](../README.md)

## Overview

`vov_dataset` will build reproducible, leakage-free, versioned training, validation, test, and pseudo-labeled datasets stored locally under `data/gold/`, `data/silver/`, and `data/splits/`.

## Planned Dataset Partitions

1. **Gold Train**: Human-verified labeled subset used for supervised training, few-shot exemplar selection, or Gold+Silver student training.
2. **Gold Validation**: Human-verified subset used exclusively for Teacher prompt tuning, threshold selection, and Student hyperparameter selection.
3. **Gold Test**: Strictly held-out human-verified benchmark set used solely for final evaluation.
4. **Unlabeled Training Pool**: Remaining deduplicated records available for Teacher LLM pseudo-labeling.
5. **Silver Train**: Quality-filtered subset of Teacher LLM pseudo-labeled records derived solely from the Unlabeled Training Pool.

## Planned Capabilities

- **Human Annotation Workflows**: Export/import packages for human labeling of Gold Train, Gold Validation, and Gold Test splits.
- **Annotation Quality Control**: Inter-Annotator Agreement (IAA) reporting, adjudication tracking, and confidence/consistency checks.
- **Dataset Versioning**: Immutable version tags (e.g., `v1.0.0`), deterministic manifest hashes, and split metadata records.
- **Group-Aware Splitting**: Stratified group splitting keyed on `duplicate_cluster_id` and recording identity.
- **Data Leakage Prevention**: Automated validation checks verifying zero overlap across splits prior to any training or evaluation run.

## Mandatory Data Leakage Prevention Rules

The following invariants are non-negotiable for all future implementations:

1. **Duplicate Grouping Before Splitting**: All exact and near-duplicate records must be grouped into `duplicate_cluster_id` clusters **before** splitting; an entire cluster must be assigned to a single split and never span across Train/Validation/Test.
2. **Strict Gold Test Isolation**: **Gold Test** must be independently annotated by humans and strictly excluded from:
   - Teacher prompt optimization and few-shot example selection,
   - Pseudo-label generation and Silver dataset construction,
   - Student training (Gold-only, Silver-only, or Gold+Silver),
   - Hyperparameter tuning and checkpoint selection.
3. **Paired Transcript Co-Location**: Original ASR transcripts (`original`) and edited transcripts (`edited`) belonging to the same broadcast recording must **never** be separated across training and test sets.

---

[Back to VOV-TopicLens Root README](../README.md)
