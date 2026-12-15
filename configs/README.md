# Configuration Directory

This directory stores sanitized, version-controlled configuration templates for VOV-TopicLens.

## Conventions

- **Tracked templates**: Name shared templates `*.example.yaml` (for example, [`project.example.yaml`](project.example.yaml)).
- **Local overrides (ignored)**: Store machine-specific or sensitive overrides in `configs/local.yaml` or `configs/*.local.yaml`, or in a root `.env` file. All local overrides are ignored by [`.gitignore`](../.gitignore).
- **Security**: Never commit internal URLs, authentication tokens, API keys, local user paths, or raw dataset excerpts into configuration templates.

[Back to VOV-TopicLens Root README](../README.md)
