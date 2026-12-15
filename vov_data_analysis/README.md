# VOV Exploratory Data Analysis (`vov_data_analysis`)

**Status:** Planned — Phase 03 of [VOV-TopicLens](../README.md)

## Overview

`vov_data_analysis` will analyze the preprocessed corpus (~2,620 broadcast recordings and transcripts once collection and preprocessing complete) to provide empirical grounding for taxonomy design (Phase 04) and dataset splitting (Phase 05).

## Planned Responsibilities

1. **Dataset Statistics**: Total record counts, availability matrix across `original` DOCX, `edited` DOCX, and audio files, and missing-modality breakdown.
2. **Transcript Length Distribution**: Character, word, and subword token length distributions (identifying long documents exceeding standard 512-token encoder limits).
3. **Audio Duration Distribution**: Recording duration histograms and correlation between audio duration and transcript length.
4. **Missing-Data Analysis**: Quantification of missing `edited` transcripts, unavailable files, or empty/corrupted DOCX files.
5. **Duplicate Analysis**: Exact and near-duplicate cluster size distributions across recordings.
6. **Existing Category Distribution**: Audit of existing system category labels, imbalance ratios, and suspected mislabeling rates.
7. **Topic Discovery**: Unsupervised topic exploration (e.g., TF-IDF + clustering / BERTopic-style analysis) to inform candidate topic definitions without relying on prior assumptions.
8. **ASR Error and Transcript-Quality Analysis**: Quantitative comparison between paired `original` (ASR) and `edited` transcripts (CER/WER proxies, named entity corruption, repetition, and noise indicators).

## External System Dependencies (Optional)

- **FFmpeg / `ffprobe`**: Not required today. Only needed in Phase 03 if audio durations or stream metadata cannot be extracted cleanly via pure-Python audio header libraries (such as `mutagen`).

## Privacy Note

Generated EDA charts, tables, and summary reports containing aggregate statistics may be stored locally in `artifacts/reports/`, while raw transcript excerpts must never be committed to Git.

---

[Back to VOV-TopicLens Root README](../README.md)
