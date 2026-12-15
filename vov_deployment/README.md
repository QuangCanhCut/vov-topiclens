# VOV Lightweight Deployment (`vov_deployment`)

**Status:** Planned — Phase 09 of [VOV-TopicLens](../README.md)

## Overview

`vov_deployment` will package the selected, evaluated Student model into a lightweight CPU-friendly inference API and an optional internal demonstration interface.

> **Current Status:** Not deployed and not connected to any production VOV system.

## Planned Target Workflow

```text
Audio Upload ─▶ Existing ASR System ─▶ Transcript ─▶ TopicLens Student Model ─▶ Category Recommendation ─▶ Optional Human Verification
```

## Subdirectories

- `api/`: Planned REST inference service accepting normalized transcript payloads and returning top topic recommendations with confidence scores.
- `demo/`: Planned lightweight interactive UI for internal research demonstration and qualitative inspection.

## Candidate Technologies (Not Mandatory at Initialization)

- **FastAPI** + **Pydantic** + **Uvicorn** for a lightweight HTTP JSON API.
- **ONNX Runtime** (and optional INT8 quantization) for fast CPU inference without heavy GPU frameworks.
- **Streamlit** for a rapid internal research demo.

Final technology choices will follow Phase 08 CPU latency and memory benchmarks.

---

[Back to VOV-TopicLens Root README](../README.md)
