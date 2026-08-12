# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.2] — 2026-08-12

### Fixed
- `setup/setup.sh` is now committed with the executable bit set (`755`,
  previously `644`). Every documented invocation already prefixes it with
  `bash` (`sudo bash setup/setup.sh`), so installs following the README or the
  quickstart tutorial were never affected — but `docs/explanation/why-fastapi-sqlite.md`
  describes the deployment story as `git clone && setup.sh`, and a clone
  preserves git's tracked file mode, so that literal invocation failed with
  `Permission denied` until now

## [0.2.1] — 2026-08-08

### Fixed
- `PIPELINE_STALE_HOURS` (default 26) is documented. It shipped with v0.2.0 but
  appeared in neither `.env.example` nor `docs/reference/env-vars.md` nor the
  README table, so the only way to find the knob behind the dashboard's red
  "import has stalled" banner was to read `src/app.py`
- `docs/reference/api-endpoints.md` shows `pipeline_stale` in the documented
  response of `GET /api/pipeline/status` — the field v0.2.0 added for exactly
  this purpose was missing from the reference that monitoring is written
  against. The section now also states how it differs from `data_status`: a
  broken cron job on a weekend leaves `data_status` at the reassuring
  `not_workday` while `pipeline_stale` turns `true`
- `docs/reference/database-schema.md` no longer annotates
  `pipeline_status.status` as `'ok' | 'incomplete'`. v0.2.0 added `not_workday`
  and `error`; all four values are now tabled with their trigger conditions, and
  consumers are told to treat the set as open rather than exhaustive

### Changed
- The `lint` CI job passes for the first time. It had failed on every run since
  v0.1.0, which meant an actual lint regression would have been
  indistinguishable from the standing noise. The 16 findings cleared: unsorted
  imports, `raise ... from e` in the four `except` blocks of `src/app.py`,
  merged `with` statements in `tests/test_pipeline.py`, an explicit
  `strict=False` on the `zip()` over offset slices in `import_csv.py`, and
  `str | None` in place of `Optional[str]`
- `ruff format` applied across `src/`, `scripts/` and `tests/` (6 files). The
  tree now satisfies both the ruff 0.6.9 pinned in CI and current ruff 0.16, so
  a contributor with an up-to-date toolchain sees the same result as the gate
- `.ruff.toml` ignores `UP038`. Ruff has since withdrawn the rule itself —
  `isinstance(x, int | float)` is slower than the tuple form and wrongly
  suggests other typing syntax works in `isinstance` — but the pinned 0.6.9
  still reports it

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

[Unreleased]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.2.2...HEAD
[0.2.2]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/fidpa/excel-mail-kpi-dashboard/releases/tag/v0.1.0
