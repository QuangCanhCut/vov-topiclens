# VOV Teacher LLM (`vov_teacher`)

**Status:** Planned — Phase 06 of [VOV-TopicLens](../README.md)

## Overview

`vov_teacher` will manage Teacher LLM inference, prompt engineering, benchmarking, and quality-controlled pseudo-label generation over the Unlabeled Training Pool to construct the **Silver Train** dataset.

> **Current Status:** No Teacher LLM has been selected yet. Do **not** call external LLM APIs or process actual VOV transcripts during repository initialization.

## Directory Structure

- `prompts/`: Versioned prompt templates (`v1`, `v2`, ...) and structured JSON output schemas.
- `providers/`: Pluggable inference adapters for local runtimes and explicitly approved cloud LLM providers.

## Planned Capabilities

1. **Local LLM Inference**: Adapters for local serving backends (e.g., OpenAI-compatible local endpoints, Ollama, or vLLM) so sensitive transcripts can stay on-premise.
2. **Approved Cloud LLM Providers**: Strict opt-in adapters usable **only** after explicit organizational approval and data-governance clearance.
3. **Zero-Shot Classification**: Baseline prompting using finalized Taxonomy v1.0 definitions.
4. **Few-Shot Classification**: Prompting with carefully vetted exemplars drawn strictly from Gold Train (never Gold Test).
5. **Structured JSON Output**: Schema-constrained generation with automatic parsing and validation against `vov_taxonomy/taxonomy.yaml`.
6. **Prompt Versioning**: Immutable prompt identifiers logged alongside every generated prediction.
7. **Pseudo-Label Generation**: Batch inference over the Unlabeled Training Pool with retry, rate-limit, and resume support.
8. **Teacher Benchmarking**: Comparative evaluation of candidate Teacher models and prompts on **Gold Validation** (never Gold Test during prompt optimization).
9. **Label Agreement**: Consistency checks across repeated runs, prompt variants, or multiple Teacher models.
10. **Human Review**: Targeted sampling of low-confidence or high-disagreement pseudo-labels for manual verification.
11. **Annotation Provenance**: Full lineage tracking (`teacher_model`, `prompt_version`, `timestamp`, `input_transcript_variant`, `raw_response_status`).
12. **Pseudo-Label Quality Filtering**: Confidence, consistency, and schema-validity filtering before admitting records into Silver Train.

---

[Back to VOV-TopicLens Root README](../README.md)
