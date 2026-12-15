# VOV Data Collector (`vov_data_collector`)

**Status:** Active (In Progress) — Phase 01 of [VOV-TopicLens](../README.md)

## 1. Module Overview

`vov_data_collector` is a read-only, sequential Playwright UI downloader for collecting authorized Vietnamese broadcast audio recordings and transcripts (`original` ASR DOCX, `edited` DOCX, and audio files) on an authorized local machine.

By design, [`collector.py`](collector.py):

- Operates strictly through the authenticated browser UI rather than calling internal backend APIs.
- Never captures or persists cookies, session tokens, credentials, or authentication headers.
- Never modifies, re-categorizes, or writes back to records in the source system.
- Runs sequentially as a single browser session with an enforced inter-file pause (`--delay >= 1.0`).

## 2. Position in the VOV-TopicLens Architecture

This module implements **Phase 01: Data Collection**:

```text
Authorized Source UI ─▶ vov_data_collector (Phase 01) ─▶ vov_data_collector/data/ (Raw)
                                                               │
                                                               ▼ (Read-only input)
                                                   vov_data_preprocessing (Phase 02, Planned)
```

All files under `vov_data_collector/data/` remain strictly local and are excluded from Git tracking.

## 3. Implemented Features

Based on [`collector.py`](collector.py), the module implements:

- **Interactive Selector Calibration (`--setup`)**: Uses a lightweight, click-suppressing DOM picker (`PICK_JS`) to capture CSS selectors for table rows, detail buttons, popup close buttons, and optional Next-page controls into a local `selectors.json` file.
- **Deterministic Local Record Keys**: Generates a 24-character SHA-256 prefix (`local_key`) from configured table identity cells (`identity_cells`, `title_cell`) while ignoring serial numbers and mutable category lines.
- **Status Filtering**: Filters rows by a configurable status column (`status_cell`, default `4`) matching `required_status` (default `'HOÀN THÀNH'`).
- **Four Download Modes**: Supports downloading original ASR DOCX (`original`), edited DOCX (`edited`), both DOCX types (`docs`), audio (`audio`), or all three (`all`).
- **Atomic Writes & File Validation**:
  - Downloads into `<local_key>.part` before validating and atomically moving to the final path.
  - **DOCX validation**: Verifies non-empty ZIP structure, presence of `word/document.xml`, and archive integrity (`ZipFile.testzip()`).
  - **Audio validation**: Rejects HTML/XML/JSON error payloads and detects audio format magic bytes (`.mp3`, `.m4a`, `.wav`, `.ogg`, `.flac`, `.webm`, `.wma`, `.amr`, `.aiff`).
- **SQLite State & Resume**: Persists record metadata and per-file download status (`ok`, `unavailable`, `error`), byte size, and SHA-256 digest in `state.sqlite3`.
- **JSONL Manifest Export**: Atomically exports `manifest.jsonl` every 25 attempted records and upon run completion or interruption.
- **Safety Guards**: Stops cleanly on duplicate page fingerprints, repeated pagination pages, detected login/session expiration, stuck loading overlays, or `3` consecutive record/download errors.

## 4. Actual Dependencies

- **Python**: `3.10+`
- **Third-party package** (declared in [`requirements.txt`](requirements.txt)):
  - `playwright>=1.51,<2` (tested with `1.66.0`)
- **Browser binary**: Playwright Chromium
- **Standard library only** (no extra install needed): `argparse`, `hashlib`, `json`, `pathlib`, `sqlite3`, `sys`, `time`, `zipfile`.

## 5. Windows Installation & Environment Setup

Open PowerShell inside `vov_data_collector/`:

```powershell
cd vov_data_collector
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

If `py` is unavailable on your machine, use `python` instead. Activating `.venv` is optional when invoking `.\.venv\Scripts\python.exe` directly.

### Playwright Chromium Installation

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

> **Note:** If a collection run is already active, do **not** modify, recreate, or upgrade packages inside `.venv/`.

## 6. Configuration and Selector Setup

Run one-time UI calibration (no files are downloaded during setup):

```powershell
.\.venv\Scripts\python.exe collector.py --setup
```

1. A maximized Chromium window opens. Navigate to the authorized system, log in manually, and open the **first page** of the authorized record list.
2. Return to the terminal and press `Enter`.
3. Click the detail/eye icon inside the **first data row** (not the table header).
4. Answer `Y` (or press `Enter`) if pagination has a Next-page button and click that button; otherwise enter `n` to use manual pagination later.
5. Wait for the first detail popup to load, then click the popup close (`X`) button (not the browser window close button).

`collector.py` writes `selectors.json` (git-ignored) with:

- `row_selector`, `open_selector`, `close_selector`, `next_selector`
- `identity_cells` (default `[1, 2, 3]`) and `title_cell` (default `1`)
- Optional overrides: `status_cell` (default `4`) and `required_status` (default `'HOÀN THÀNH'`)

Keep table sorting, filters, and window layout consistent across runs. If the UI changes, rerun `--setup`.

## 7. Command-Line Interface

All flags below are verified directly against `main()` in [`collector.py`](collector.py):

| Flag | Values / Type | Default | Description |
| --- | --- | --- | --- |
| `--setup` | flag | `False` | Interactive selector calibration mode; writes `selectors.json`. |
| `--mode` | `docs`, `original`, `audio`, `all` | `docs` | File types to collect (`docs` = `original` + `edited`). |
| `--limit` | integer (`>= 1`) | `3` | Maximum number of new/incomplete records to attempt per run (mutually exclusive with `--all`). |
| `--all` | flag | `False` | Process all accessible records sequentially without a count limit (mutually exclusive with `--limit`). |
| `--delay` | float (`>= 1.0`) | `1.5` | Delay in seconds after each file download attempt. |
| `--output` | path | `vov_data_collector/data` | Destination directory for downloaded files, `state.sqlite3`, and `manifest.jsonl`. |
| `--manual-pages` | flag | `False` | Prompt operator to advance pages manually (`Enter` for next page, `q` to quit). |
| `--skip-errors` | flag | `False` | Skip files previously recorded as `error` instead of retrying them. |
| `--url` | string | `None` | Optional authorized start URL passed locally at launch. |

> **Important:** `--all` removes the record count limit (`--limit`), whereas `--mode all` selects all three file types (`original`, `edited`, `audio`).

## 8. Usage Examples

### Small Trial Runs (Recommended Before Bulk Runs)

```powershell
# Download original and edited DOCX for up to 3 incomplete records
.\.venv\Scripts\python.exe collector.py --mode docs --limit 3

# Expand trial to 20 records with a 2-second delay
.\.venv\Scripts\python.exe collector.py --mode docs --limit 20 --delay 2
```

### Downloading Specific File Types

```powershell
# Original ASR DOCX only across all accessible pages
.\.venv\Scripts\python.exe collector.py --mode original --all --delay 2

# Edited DOCX + Original DOCX across all pages
.\.venv\Scripts\python.exe collector.py --mode docs --all --delay 3

# Audio recordings only
.\.venv\Scripts\python.exe collector.py --mode audio --all --delay 3

# All three file types (original DOCX, edited DOCX, audio)
.\.venv\Scripts\python.exe collector.py --mode all --all --delay 3
```

### Manual Pagination, Error Skipping, and Custom Output Path

```powershell
# Advance pages manually when auto-pagination is unavailable
.\.venv\Scripts\python.exe collector.py --mode docs --all --manual-pages

# Resume without retrying previously failed downloads
.\.venv\Scripts\python.exe collector.py --mode all --all --skip-errors

# Write outputs to an approved local storage volume
.\.venv\Scripts\python.exe collector.py --mode docs --all --output "D:\Authorized_VOV_Storage\data"
```

## 9. Download Limits and Rate Limiting

- Default runs enforce `--limit 3` to prevent accidental bulk runs before verification.
- `--delay` enforces a hard minimum of `1.0` second (`args.delay < 1` exits with an error). Increase `--delay` (for example `2.0`–`3.0` seconds) for bulk runs to minimize load on the internal server.
- Downloads execute strictly sequentially in one browser tab. Never launch multiple collector instances against the same `--output` directory.

## 10. Resume Functionality

- Press `Ctrl+C` at any time to stop safely; any finished files remain saved and recorded in `state.sqlite3`.
- To resume, rerun with the same `--output` directory and `selectors.json`, starting again from page 1 of the same sorted list.
- For each `(local_key, kind)`, `collector.py` skips downloading only when `status == 'ok'`, the target file exists on disk, and its byte size matches the recorded non-zero size.
- Entries marked `unavailable` or `error` are retried automatically on the next run unless `--skip-errors` is passed (which skips `error` entries).

## 11. SQLite State and Metadata Storage

`state.sqlite3` contains two tables:

- `records(key, title, cells)`: Stores each record's `local_key`, parsed title, and raw visible table cells as a JSON array.
- `downloads(key, kind, path, bytes, sha256, status, note)`: Tracks per-file relative path, byte length, SHA-256 digest, status (`ok`, `unavailable`, `error`), and diagnostic notes.

`manifest.jsonl` mirrors `records` joined with `downloads` (one JSON object per line with `local_key`, `title`, `visible_cells`, and `files`).

To inspect aggregate counts locally without modifying the database:

```powershell
.\.venv\Scripts\python.exe -c "import sqlite3; db=sqlite3.connect('data/state.sqlite3'); print(db.execute('SELECT kind, status, COUNT(*) FROM downloads GROUP BY kind, status').fetchall())"
```

## 12. Data Directory Structure

```text
data/
├── original/
│   └── <local_key>.docx
├── edited/
│   └── <local_key>.docx
├── audio/
│   └── <local_key>.<ext>        # e.g., .mp3, .m4a, .wav
├── state.sqlite3
└── manifest.jsonl
```

## 13. Troubleshooting

- **`Ambiguous ...` or `Cannot find ...`**: The UI layout changed or multiple matching elements are visible. Verify the target page is open and rerun `--setup`.
- **`Table columns differ from selectors.json`**: Update `identity_cells` and `title_cell` (zero-based column indices) in `selectors.json`.
- **`Duplicate record fingerprints on page`**: Current `identity_cells` do not uniquely distinguish rows on the page. Include additional distinguishing column indices in `selectors.json`.
- **`Session expired`**: Log in manually in a fresh run and resume from page 1; SQLite state preserves prior progress.
- **`Modal loading overlay stuck`** or **`Detail popup failed to load`**: Check network stability or server responsiveness, increase `--delay`, and resume.
- **`Next button not found` / `Next page disabled`**: May indicate the final page or a changed pagination selector. Verify the total record count; use `--manual-pages` if needed.
- **`consecutive=3/3` stop**: The collector halts automatically after 3 consecutive record/download errors to avoid hammering the UI. Inspect the printed error and `state.sqlite3` notes before resuming.

## 14. Security and Privacy Guidelines

- Run only on organization-authorized machines and store outputs on approved local disks (avoid automatic personal cloud-sync folders).
- **Never** commit `selectors.json`, `data/`, `state.sqlite3`, `manifest.jsonl`, `.venv/`, `.env`, internal URLs, credentials, or raw file samples to Git.
- Do not pass raw transcripts, metadata manifests, or internal URLs to external AI services without explicit organizational authorization.

## 15. Current Limitations

- `local_key` is derived from visible UI table cells rather than a stable backend database ID; reordered columns or edited cell values change the key unless `identity_cells` stay consistent.
- DOCX validation verifies archive structure (`word/document.xml`) and audio validation verifies header magic bytes, not full media decoding or transcript readability.
- Requires manual interactive login and consistent sorting/filtering across resumed sessions.
- Single-session sequential execution makes throughput dependent on UI responsiveness and server latency.
- Does not perform text extraction, deduplication, ASR quality scoring, or topic labeling (handled by downstream phases).

---

[Back to VOV-TopicLens Root README](../README.md)
