# VOV Evaluation & Benchmarking (`vov_evaluation`)

**Status:** Planned — Phase 08 of [VOV-TopicLens](../README.md)

## Overview

`vov_evaluation` will provide standardized, reproducible evaluation across classification quality, Teacher–Student retention, ASR-noise robustness, and CPU deployment efficiency.

> **Current Status:** No evaluation runs have been executed. This repository contains no fabricated results or benchmark numbers.

## Subdirectories

- `metrics/`: Classification metrics, per-class breakdowns, confusion matrices, and Teacher–Student comparison reports.
- `robustness/`: Evaluation under noisy `original` ASR transcripts vs. clean `edited` transcripts, synthetic ASR perturbation tests, error analysis, and ablation studies.
- `benchmarks/`: CPU inference latency (P50/P95), throughput (records/sec), peak RAM usage, and serialized model disk footprint.

## Planned Evaluation Dimensions

1. **Classification Quality**: Accuracy, Macro F1 (primary metric under class imbalance), Weighted F1, Precision, Recall, Per-class performance, and Confusion Matrix.
2. **Teacher–Student Gap**: Direct comparison of Student models against Teacher LLM baselines on the held-out **Gold Test** split.
3. **CPU Inference Efficiency**: Single-sample and batch CPU latency, throughput, peak RSS memory usage, and quantized/ONNX vs. PyTorch model size.
4. **Robustness to Noisy ASR Transcripts**: Paired evaluation comparing predictions on `original` (ASR) vs. `edited` transcripts, degradation curves by estimated ASR error severity, and resilience to overlapping-speech/noise artifacts.
5. **Error Analysis and Ablation Studies**: Systematic inspection of misclassifications, Gold-only vs. Silver-only vs. Gold+Silver ablations, and filtering-threshold sensitivity.

## Potential Future Extensions (Out of Current Scope)

- **Speech Enhancement** and **ASR Pipeline Improvement** (audio denoising, acoustic preprocessing, or ASR fine-tuning) are recognized as valuable complementary directions but are **not** implemented as part of the current topic-classification scope.

---

[Back to VOV-TopicLens Root README](../README.md)
