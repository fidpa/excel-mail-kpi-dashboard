# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] — 2026-05-11

### Added
- FastAPI dashboard (`src/app.py`) with horizontal day-over-day KPI comparison view
- Mail pipeline (`scripts/pipeline.py`) — backup + extract + retry + repair
- EWS mail backup (`scripts/fetch_emails_ews.py`) — incremental, parallel, deduplicated
- XLS attachment extractor (`scripts/extract_metrics.py`) — sheet cells + body regex
- Historical CSV importer (`scripts/import_csv.py`) with fingerprint-based date assignment
- bcrypt + HMAC cookie + optional TOTP authentication
- PWA manifest + service worker for offline-capable static assets
- Workday-aware completeness checks via the `holidays` library
- systemd service + timer templates (`setup/systemd/`)
- nginx reverse-proxy template (`setup/nginx/`)
- DIATAXIS-organised documentation (`docs/`)
- pytest test suite for the pipeline and the status API
- GitHub Actions CI: ruff + pytest on Python 3.10 / 3.11 / 3.12

[Unreleased]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/fidpa/excel-mail-kpi-dashboard/releases/tag/v0.1.0
