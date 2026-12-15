# Broadcast Topic Annotation Guideline (Draft)

**Status:** Draft (`0.1.0-draft`) — Subject to revision after Phase 03 EDA and pilot annotation.

## 1. Purpose

This guideline establishes consistent decision rules for human annotators (and Teacher LLM prompts) assigning topic labels to Vietnamese broadcast transcripts in VOV-TopicLens.

> **Important:** Final topic definitions are intentionally deferred until Phase 03 Exploratory Data Analysis examines the actual distribution of recordings and existing system categories.

## 2. Label Dimensions

Every annotated record separates **what the broadcast is about** from **how it is presented** and **whether enough signal exists**:

| Dimension | Purpose | Required | Allowed Values |
| --- | --- | --- | --- |
| `primary_topic` | The single main subject driving the broadcast | Yes | One finalized topic ID, `UNKNOWN`, or `INSUFFICIENT_INFORMATION` |
| `secondary_topics` | Additional subjects meaningfully discussed (not passing mentions) | No | `0..N` finalized topic IDs (must exclude `primary_topic`) |
| `content_type` | Format/genre of the broadcast (orthogonal to topic) | Recommended | e.g., news bulletin, interview, feature reportage, commentary (draft) |

### 2.1 Primary Topic vs. Secondary Topic

- **Primary Topic**: The central theme accounting for the majority of broadcast time or the core news event/policy/issue.
- **Secondary Topic**: Assign only when a distinct second subject receives substantive discussion (for example, an agricultural policy broadcast that devotes substantial coverage to climate-change adaptation). Passing mentions (one phrase or background reference) should **not** be added as secondary topics.

### 2.2 Topic vs. Content Type

- **Topic** describes domain content (what the story covers).
- **Content Type** describes broadcast format (how the program is structured—such as a short news bulletin vs. a long-form interview).
- Never encode broadcast format as a topic label unless explicitly standardized in Taxonomy v1.0.

### 2.3 `UNKNOWN` vs. `INSUFFICIENT_INFORMATION`

| Case | Condition | Correct Label |
| --- | --- | --- |
| Intelligible broadcast outside taxonomy | Transcript is clear and topical, but no v1.0 topic fits | `UNKNOWN` |
| Unusable / noisy / fragmented text | Empty text, severe ASR garbling, overlapping speech artifacts, or too few coherent words to infer topic | `INSUFFICIENT_INFORMATION` |

Do **not** guess a topic from one or two isolated keywords when the surrounding transcript is unintelligible; assign `INSUFFICIENT_INFORMATION` and flag the record.

## 3. Handling ASR Errors and Paired Transcripts

- **Noisy ASR Transcripts (`original`)**: Expect phonetic substitutions, missing punctuation, merged/split syllables, and distorted named entities. Read the surrounding context rather than relying on single misspelled tokens.
- **Paired Transcripts (`original` and `edited`)**: Human Gold Test annotation should specify clearly which transcript version (`original` ASR vs. `edited`) is presented during blind evaluation, and both versions of a recording must remain in the same dataset split.

## 4. Synthetic Examples (Illustrative Only)

> All examples below are synthetic and do not come from actual VOV recordings.

- **Example A (Clear primary + secondary topic)**:
  - *Synthetic transcript*: `"Chương trình hôm nay phản ánh giải pháp tín dụng xanh hỗ trợ hợp tác xã trồng lúa giảm phát thải tại khu vực đồng bằng..."`
  - *Annotation pattern*: Primary topic = `[Agriculture / Rural Economy once finalized]`; Secondary topic = `[Environment / Finance if distinct & substantive]`; Content type = `feature_reportage` (draft).
- **Example B (`INSUFFICIENT_INFORMATION`)**:
  - *Synthetic transcript*: `"Alo... ừm... cắt đoạn này nhé... [nhiễu]... vâng xin cảm ơn..."`
  - *Annotation pattern*: `primary_topic = INSUFFICIENT_INFORMATION`; `secondary_topics = []`.

## 5. Quality Control and Adjudication (Planned)

- Gold Validation and Gold Test records require independent annotation by at least two annotators on a pilot subset to measure Inter-Annotator Agreement (IAA).
- Disagreements are resolved via documented adjudication notes, and recurring ambiguities trigger guideline refinements before locking Taxonomy v1.0.

---

[Back to VOV-TopicLens Root README](../README.md)
