# VOV Taxonomy Design (`vov_taxonomy`)

**Status:** Draft (Pending Phase 03 Exploratory Data Analysis) — Phase 04 of [VOV-TopicLens](../README.md)

## Overview

`vov_taxonomy` defines the topic schema and human annotation guidelines for Vietnamese broadcast topic classification.

**Critical Policy:** The topic taxonomy in [`taxonomy.yaml`](taxonomy.yaml) is intentionally kept as an unfinalized **draft**. Final topic labels, boundaries, and granularity will **not** be guessed from assumptions; they will be derived after Phase 03 EDA completes on the collected corpus.

## Key Artifacts

- [`taxonomy.yaml`](taxonomy.yaml): Machine-readable draft schema distinguishing `primary_topic`, `secondary_topics`, `content_type`, `unknown`, and `insufficient_information`.
- [`annotation_guideline.md`](annotation_guideline.md): Draft instructions for human annotators and Teacher LLM prompting, including boundary rules, noise handling, and synthetic examples.

## Planned Finalization Workflow

1. Complete Phase 03 EDA (existing category audit + unsupervised topic discovery).
2. Propose candidate v1.0 topic set and operational definitions.
3. Run a pilot annotation round on a small sample with two or more annotators to measure Inter-Annotator Agreement (IAA, e.g., Cohen's kappa / Krippendorff's alpha).
4. Adjudicate disagreements, refine edge-case rules in [`annotation_guideline.md`](annotation_guideline.md), and freeze Taxonomy v1.0 before Gold Test annotation.

---

[Back to VOV-TopicLens Root README](../README.md)
