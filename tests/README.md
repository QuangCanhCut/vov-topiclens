# Test Suite (`tests`)

**Status:** Initialized — Ready for unit and integration tests as modules are implemented

## Testing & Privacy Rules

1. **Synthetic Fixtures Only**: All tests checked into Git must use small, explicitly reviewed synthetic fixtures (for example under `tests/fixtures/synthetic/`).
2. **No Real Data Access**: Automated tests must **never** read `vov_data_collector/data/`, `data/`, `selectors.json`, `state.sqlite3`, or `manifest.jsonl`.
3. **Collector Compatibility**: Any future tests covering `vov_data_collector` must run against synthetic HTML/mocked Playwright pages or temporary directories without altering the active crawler.
4. **Runner**: Use `pytest` (declared in [`../requirements-dev.txt`](../requirements-dev.txt)).

[Back to VOV-TopicLens Root README](../README.md)
