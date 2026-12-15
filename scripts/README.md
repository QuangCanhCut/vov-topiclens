# Pipeline Scripts (`scripts`)

**Status:** Planned — Orchestration Entrypoints for Upcoming Phases

## Conventions

- Place thin CLI entrypoints and reproducible pipeline runners here (for example: preprocessing batch runner, dataset split builder, evaluation benchmark script).
- Keep business logic inside the corresponding `vov_*` modules (`vov_data_preprocessing`, `vov_dataset`, `vov_teacher`, `vov_student`, `vov_evaluation`), not inside `scripts/`.
- Never hardcode internal URLs, credentials, or local machine paths inside scripts; load paths from CLI flags, environment variables, or local config files.

[Back to VOV-TopicLens Root README](../README.md)
