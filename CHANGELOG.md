# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] — 2026-07-03

### Added
- Pipeline watchdog: `/api/pipeline/status` now returns `pipeline_stale` (true when
  the last run is missing or older than `PIPELINE_STALE_HOURS`, default 26); the
  dashboard shows a red banner even on weekends when the import has stalled
- Crash handling in `pipeline.py`: an unhandled exception now records a `error`
  status row, sends an alert, and exits non-zero instead of dying silently
- Repair run now records an `incomplete` status and alerts (today only) when a
  day cannot be repaired

### Changed
- Nightly run records `not_workday` instead of `incomplete` for weekends/holidays
- `extract_metrics.open_db` enables WAL journal mode so pipeline writes no longer
  block dashboard reads
- Pipeline console logging is suppressed under cron (non-TTY) to avoid duplicate
  log lines when stdout is already redirected into `pipeline.log`

### Fixed
- EWS backup no longer advances `sync_state` when an item-level download fails,
  so failed emails are retried on the next incremental run instead of being
  skipped forever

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

[Unreleased]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/fidpa/excel-mail-kpi-dashboard/releases/tag/v0.1.0
