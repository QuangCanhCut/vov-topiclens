# VOV Data Preprocessing (`vov_data_preprocessing`)

**Status:** Planned — Phase 02 of [VOV-TopicLens](../README.md)

## Overview

`vov_data_preprocessing` will transform raw downloaded artifacts from `vov_data_collector/data/` (read-only) into validated, normalized, deduplicated, and schema-compliant JSONL records under `data/interim/` and `data/processed/`.

## Planned Responsibilities

1. **DOCX Text Extraction**: Extract paragraph and table text cleanly from `original` (ASR) and `edited` DOCX files without altering source files.
2. **Unicode Normalization**: Standardize text to Unicode NFC encoding to eliminate mixed composed/decomposed Vietnamese diacritic representations.
3. **Vietnamese Text Normalization**: Clean whitespace, control characters, punctuation spacing, and non-content boilerplate while preserving meaningful broadcast cues.
4. **Empty and Corrupted Document Detection**: Flag empty transcripts, unreadable XML/ZIP structures, encoding artifacts, or unusually short documents.
5. **Exact and Near-Duplicate Detection**: Compute content hashes (exact duplicates) and fuzzy/MinHash similarity clusters (near-duplicates) to assign `duplicate_cluster_id` before any dataset splitting.
6. **Original and Edited Transcript Alignment**: Pair `original` ASR transcripts with `edited` transcripts sharing the same recording `local_key` and compute text-edit divergence metrics.
7. **Transcript Quality Assessment**: Compute heuristic quality indicators (character length, token count, repetition ratio, non-Vietnamese token ratio, edit distance when edited version exists).
8. **Metadata Validation**: Validate manifest metadata fields, SHA-256 integrity, and paired file existence.
9. **JSONL Dataset Generation**: Emit versioned, privacy-safe local JSONL datasets into `data/interim/` and `data/processed/`.

## Synthetic Output Schema Preview (Illustrative Only)

```json
{
  "record_id": "rec_0001_synthetic",
  "local_key": "000000000000000000000000",
  "duplicate_cluster_id": "dup_0001",
  "has_original_docx": true,
  "has_edited_docx": true,
  "has_audio": true,
  "original_text": "Bản tin thời sự tổng hợp về tình hình sản xuất nông nghiệp tại đồng bằng sông Cửu Long.",
  "edited_text": "Bản tin thời sự tổng hợp về tình hình sản xuất nông nghiệp tại Đồng bằng sông Cửu Long.",
  "quality_flags": [],
  "char_count_original": 87
}
```

> **Note:** No preprocessing scripts have been implemented yet. All datasets produced by this phase must remain local and git-ignored.

---

[Back to VOV-TopicLens Root README](../README.md)
