# Dataset & Pipeline Schemas (`schemas`)

**Status:** Planned — Data Contracts for Phases 02, 05, 06, and 08

## Overview

`schemas/` will hold machine-readable JSON Schema definitions (and/or Pydantic schema specs) defining structural contracts across pipeline boundaries:

- **Preprocessed Record Schema**: Normalized transcript text, file availability flags, `local_key`, `duplicate_cluster_id`, and quality indicators.
- **Human Annotation Schema**: Annotator ID (anonymized), `primary_topic`, `secondary_topics`, `content_type`, uncertainty flag, and adjudication status.
- **Teacher Output Schema**: Structured JSON response with `primary_topic`, `secondary_topics`, confidence/rationale fields, model identifier, and `prompt_version`.
- **Dataset Split Manifest Schema**: Dataset version, split membership counts, class distribution, and leakage-check checksums.

Only synthetic examples may appear in schema documentation and test fixtures.

[Back to VOV-TopicLens Root README](../README.md)
