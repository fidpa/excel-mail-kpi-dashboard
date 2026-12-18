# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.2] - 2026-12-19: Dependency security update with two known limitations

A vulnerability scan of `requirements.txt` found seven packages, direct and
transitive, with known advisories at CVSS 8.7 or higher. This release moves all
seven to newer versions, three of them as new pins for packages that were left to
the resolver. Two further `starlette` findings at CVSS 7.5 and one `Pillow`
finding on Python 3.10 stay open; they are listed under Known limitations. No
application code changed.

### Security

- **The web stack no longer ships with the vulnerable `starlette` 0.38.6.**
  `fastapi` goes from 0.115.0 to 0.120.1, which resolves to `starlette` 0.49.3
  (CVSS 8.7 for the 0.38.6 line). `jinja2` goes from 3.1.4 to 3.1.6 (CVSS 8.8)
  and `python-multipart` from 0.0.9 to 0.0.31 (CVSS 8.7).
- **Image handling for the TOTP QR code uses a patched `Pillow` where Python
  allows it.** `Pillow` 10.4.0 (CVSS 9.8) becomes 13.0.0 on Python 3.11 and
  newer. The requirement is split by environment marker because Pillow 13.0.0
  needs Python 3.11 or newer, and this project still supports 3.10. On Python
  3.10 the pin is 12.3.0.
- **Three transitive packages are pinned instead of left to the resolver.**
  `anyio` 4.14.2 (CVSS 9.3), `h11` 0.16.0 (CVSS 9.1) and `certifi` 2026.10.18
  (CVSS 9.1). Each carries a comment in `requirements.txt` saying why it is
  listed.

### Changed

- **The README names the FastAPI version the project now pins.** The badge and
  the Requirements table said 0.115; both say 0.120 and 0.120.1 now.

### Known limitations

- **`starlette` 0.49.3 still has two findings at CVSS 7.5.** The fixes are in
  `starlette` 1.1.0 and 1.3.1. `starlette` 1.x changes the `TemplateResponse`
  signature, and `src/app.py` calls it nine times, so the upgrade needs a code
  change and is left for a later release.
- **On Python 3.10, `Pillow` stays at 12.3.0, which has a finding the scan rates
  at CVSS 7.0 or higher.** The fix exists only in 13.0.0, which does not install
  on 3.10. Operators on 3.10 who want the fix need Python 3.11 or newer.

Checked before release: 61 tests pass on Python 3.10, 3.11 and 3.12, ruff reports
no findings, and a smoke run rendered a QR code, answered `GET /login` with 200
and answered `POST /login` with a wrong password with 401.

## [0.4.1] - 2026-08-29: The README measured against the code

Every claim in the README was looked up in the source instead of remembered. Six
of them had drifted: the file `src/app.py` was described as roughly 500 lines and
is 565, the Python floor was justified with a `match` statement that appears
nowhere in the repository, the SQLite floor of 3.35 was higher than anything the
code uses, the parallel mail sync was described as four workers when it takes the
smaller of four and the number of folders, WAL mode was credited to one of the two
databases that use it, and the comparison table carried a RAM figure that nothing
in the repository measures. None of these break an installation, but a README that
a reader can catch out once stops being evidence for the claims it still gets right.

### Changed

- **The Requirements table now says where each floor comes from.** Python 3.10
  because `pyproject.toml` declares `requires-python = ">=3.10"` and the code uses
  PEP 604 annotations (`src/app.py`) and `zip(..., strict=...)`
  (`scripts/import_csv.py`); SQLite 3.24 because that is where
  `INSERT ... ON CONFLICT` in `scripts/fetch_emails_ews.py` became available.
  nginx and systemd have no version floor and no longer claim one.
- **The Configuration section lists every variable `.env.example` carries.** It
  grew from 13 entries to all 35, grouped by mailbox, folders and patterns,
  storage and pipeline, and dashboard, each with the default the code falls back
  to. `PIPELINE_MAX_RETRIES` and `PIPELINE_RETRY_DELAY_MINUTES` were missing,
  which left the feature list reading as if three attempts and 30 minutes were
  fixed. `docs/reference/env-vars.md` already had all 35 and is unchanged.
- **Two limits an operator meets on the first evening are documented.** All
  session cookies in `src/app.py` are set with `secure=True`, so a browser
  discards them on a plain-HTTP origin that is not localhost, and the installer
  ships an HTTP-only nginx site. All four templates load their font from
  `fonts.googleapis.com`, so an air-gapped host renders the fallback.
- **A Security section names the soft edges.** `DASHBOARD_INTERNAL_HOST` is
  compared against the client-supplied `Host` header and is a convenience, not an
  authorisation check; the login rate limit counts per client IP and depends on
  the proxy passing it through; `PIPELINE_ALERT_COMMAND` is run through `bash -c`.
- **A Commands table documents the four entry points.** `scripts/pipeline.py`,
  `scripts/fetch_emails_ews.py`, `scripts/extract_metrics.py` and
  `scripts/import_csv.py` each take flags that appeared nowhere in the README,
  `--repair` and `--full-sync` among them. The descriptions are the `argparse`
  help strings.
- **Typography and prose follow the release-message rules.** No em dashes, en
  dashes, multiplication signs or ellipses outside the two ASCII diagrams, and
  the clone command points at `github.com/fidpa/excel-mail-kpi-dashboard`
  instead of a `<your-account>` placeholder.

## [0.4.0] - 2026-08-28: Timestamps carry their timezone

The pipeline wrote its run timestamps with `datetime.utcnow()`, which Python 3.12
deprecates and which produces a string with no offset in it. A reader had to know
out of band that the value meant UTC, and the comment in `src/app.py` said so in
prose. Separately, `ruff format --check .` was the one gate that answered
differently depending on which ruff a contributor had installed.

### Changed

- **Breaking: `run_timestamp` carries a UTC offset.** `GET /api/pipeline/status`
  now returns `2026-05-11T00:34:12.882034+00:00` where it returned
  `2026-05-11T00:34:12.882034`. `scripts/pipeline.py` writes
  `datetime.now(timezone.utc)`, so the value says which zone it is in instead of
  relying on a convention. Anything parsing the field with
  `datetime.fromisoformat` is unaffected; anything slicing the string by position
  is not.
- **An existing database keeps working across the change.**
  `_is_pipeline_stale()` in `src/app.py` reads a timestamp without an offset as
  UTC, so rows written by earlier versions still compare correctly and the stale
  banner does not fire on the upgrade. Two tests cover that path.
- **`ruff format --check .` gives the same answer on ruff 0.6.9 and ruff 0.16.**
  `.ruff.toml` excludes `*.md` from the formatter. ruff 0.16 formats fenced code
  blocks in Markdown, and three files under `docs/` carry Python that is
  illustrative rather than runnable: the formatter read the `...` elision in
  `docs/how-to/add-new-metric.md` as real code and split the surrounding list.
  The CI-pinned 0.6.9 never touched Markdown, so the gate passed while a
  contributor with a current toolchain saw it fail.
- **The test suite no longer warns about its own code.** The six
  `datetime.utcnow()` calls in `scripts/pipeline.py`, `src/app.py` and
  `tests/test_app_pipeline_status.py` produced 12 of the 14 deprecation warnings
  in a run; the remaining two come from `holidays` and the starlette test client.

### Upgrade notes

Nothing to do for a deployment. The dashboard reads both timestamp forms, and the
first pipeline run after the upgrade writes the new one.

If you consume `GET /api/pipeline/status` from your own code, check how it parses
`run_timestamp`. `datetime.fromisoformat` handles both forms. A parser that
assumes a fixed length, or that appends its own `Z`, needs adjusting.

## [0.3.0] - 2026-08-28: The configuration reference names every variable

Three of the paths the extractor reads from the environment were documented in
`docs/reference/env-vars.md` and nowhere else, while `README.md` points at
`.env.example` as the complete list. The knob that drives the stale-run banner
was missing from the README table for the same reason. One default carried a
German file name into an otherwise English repository.

### Added

- **`MAILS_DIR`, `DB_PATH` and `CSV_PATH` can be set without reading
  `extract_metrics.py`.** All three are read through `os.environ.get` in
  `scripts/extract_metrics.py` and were absent from `.env.example`, which
  `README.md` calls the complete list. They now have a `Storage paths` block
  there, commented out with their in-repository defaults.
- **The stale-run threshold is in the README table.** `PIPELINE_STALE_HOURS`
  (default 26) drives the red "import has stalled" banner. v0.2.1 added it to
  `.env.example` and `docs/reference/env-vars.md` but left the README untouched.

### Changed

- **Breaking: the default CSV the extractor appends to is `db/metrics.csv`.**
  It was `db/datenbasis.csv`, the one German name left in the repository.
  `CSV_PATH` overrides it, and the extractor only appends when the file already
  exists, so a deployment that never created one is unaffected.

### Upgrade notes

If you rely on the default CSV path, do one of the following before the next
nightly run, otherwise the extractor stops appending to your file without
saying so:

```bash
# Either rename the file
mv db/datenbasis.csv db/metrics.csv
# or keep the old name and pin it in .env
echo 'CSV_PATH=db/datenbasis.csv' >> .env
```

Nothing else changes. `MAILS_DIR`, `DB_PATH` and `PIPELINE_STALE_HOURS` keep the
defaults they had; only their documentation is new.

## [0.2.3] - 2026-08-28: Release notes checked against the tags they describe

Every section below was read against the tag it belongs to and corrected where
the code contradicted it. The entries now lead with what changes for the
operator, and the section headings carry the headline that the release title is
built from, so title and body come from the same line. A `release.yml` reads
both from there when a version tag is pushed.

Documentation and CI only. No code, configuration or on-disk format changed.
Every measured value, path and symbol name in the older sections was kept unless
the tag it describes says otherwise.

### Added

- **Pushing a version tag publishes the release.**
  `.github/workflows/release.yml` cuts the changelog section for the tag, uses
  it as the release body, and takes the title from the headline in the same
  heading. It refuses to publish when the section is empty, warns in the
  workflow log when a heading carries no headline instead of quietly falling
  back to the bare tag name, and stops at the link-reference block so the oldest
  section does not paste those links into its body.
- **A tag whose number `pyproject.toml` does not carry fails the workflow.**
  `project.version` is the single source for the released version; the check
  runs before the release is cut, so a mismatch stops the publication instead of
  shipping a release that names a different version in its metadata.

### Changed

- **Each section heading carries the headline of its release.** The form is
  `## [X.Y.Z] - YYYY-MM-DD: <headline>`. Titles used to be typed by hand at
  `gh release create` and existed only on GitHub, so nothing in the repository
  recorded what a release was supposed to be called.
- **Every entry begins with the effect on a running installation**, with the
  cause and the file, function or configuration variable behind it in the
  paragraph.
- **The `[0.1.0]` heading carries the date of its tag.** It read `2026-05-11`;
  the commit `ff64ecf` and the release both date to 2026-05-14.
- **`PIPELINE_STALE_HOURS` is no longer described as undiscoverable in the
  `[0.2.1]` section.** The entry said the source was the only place to find it,
  while the `[0.2.0]` section and the v0.2.0 release body both named the
  variable and its default of 26 hours. The entry also listed the README table
  among the places that were brought up to date; the README was not touched by
  that release and still does not carry the variable. Its table is a selection
  and points at `.env.example` for the full set.
- **The `[0.2.0]` crash-handling entry no longer credits the exit code to that
  release.** An unhandled exception already left `scripts/pipeline.py` with a
  traceback and exit code 1. What v0.2.0 added is the `error` status row and the
  alert.
- **The `[0.2.1]` lint entry accounts for all 16 findings.** The list named 14
  of them: the f-string without placeholders in `scripts/pipeline.py` was
  missing, and `UP038` was counted as cleared although it was silenced in
  `.ruff.toml`. The same entry now also names the `[lint.per-file-ignores]` and
  `[format]` sections that release added.
- **The claim that the tree satisfies current ruff is bounded to the Python
  sources.** `ruff format --check .` is what CI runs, and under ruff 0.16 it
  reports three Markdown files under `docs/` whose fenced code blocks newer
  versions format as well.
- **The `[0.2.0]` logging entry describes the condition the code tests.** The
  console handler is attached only for a TTY; the shipped
  `setup/systemd/dashboard-pipeline.service` sends output to the journal rather
  than redirecting it into `pipeline.log`, which the entry named as the reason.
- **The `[0.2.2]` entry no longer names the error message of the failing
  invocation.** `git clone && setup.sh` is a deployment story, not a shell
  command that resolves; the executable bit is what `./setup.sh` needs.
- **The changelog is plain ASCII.** Em dashes stood in for a colon, a
  parenthesis and a causal clause, sometimes in the same paragraph.

### Upgrade notes

Nothing to do. This release changes changelog text and adds a workflow.

## [0.2.2] - 2026-08-12: The installer is executable in a fresh clone

### Fixed

- **A fresh clone can run `setup/setup.sh` without a shell in front of it.**
  The file was committed with mode `644` from v0.1.0 through v0.2.1, and a clone
  reproduces the tracked mode. Every invocation documented in `README.md`,
  `docs/tutorial/01-quickstart.md` and `docs/how-to/deploy-systemd.md` prefixes
  it with `bash` (`sudo bash setup/setup.sh`), so those paths worked;
  `docs/explanation/why-fastapi-sqlite.md` describes the deployment story as
  `git clone && setup.sh`, and that form needs the bit. The file now ships as
  `755`.

## [0.2.1] - 2026-08-08: The stale-run knob and the status values are documented

v0.2.0 added a watchdog, an environment variable to tune it and two further
values for `pipeline_status.status`. The reference documentation that monitoring
is written against did not follow, and the `lint` job of the CI had never
passed, so a real lint regression would have looked exactly like the standing
noise. This release closes both.

### Fixed

- **The threshold behind the red "import has stalled" banner can be set without
  reading the source.** `PIPELINE_STALE_HOURS` (default 26) shipped with v0.2.0
  and was named only in that release's changelog entry.
  `.env.example` and `docs/reference/env-vars.md` list it now.
- **Monitoring written against the API reference sees `pipeline_stale`.**
  `docs/reference/api-endpoints.md` shows the field in the documented response
  of `GET /api/pipeline/status`; v0.2.0 added it for exactly that purpose and
  left the reference behind. The section also states how it differs from
  `data_status`: a broken cron job on a weekend leaves `data_status` at the
  reassuring `not_workday` while `pipeline_stale` turns `true`.
- **An alert rule that checks `pipeline_status.status` against two values no
  longer misses half the set.** `docs/reference/database-schema.md` annotated
  the column as `'ok' | 'incomplete'`; v0.2.0 added `not_workday` and `error`.
  All four values are tabled with their trigger conditions, and consumers are
  told to treat the set as open rather than exhaustive.

### Changed

- **A lint regression is distinguishable from the standing noise again.** The
  `lint` job passes for the first time. It runs `ruff check .` and
  `ruff format --check .` with ruff 0.6.9, and both reject the two trees that
  preceded this release: 15 findings at `ff64ecf` (v0.1.0), 16 at `9ccc0c5`
  (v0.2.0), and six unformatted files in each. The 16 were five unsorted import
  blocks, four `raise ... from e` in the `except` clauses of `src/app.py`, two
  nested `with` statements in `tests/test_pipeline.py`, two `Optional[str]`
  annotations replaced by `str | None`, one `zip()` over offset slices in
  `import_csv.py` given an explicit `strict=False`, one f-string without
  placeholders in `pipeline.py`, and one `isinstance` tuple form that stays, see
  below.
- **A contributor with a current ruff sees the same Python findings as the
  gate.** `ruff format` applied across `src/`, `scripts/` and `tests/`
  (6 files). The Python sources satisfy both the ruff 0.6.9 pinned in CI and
  ruff 0.16. `ruff format --check .` covers the whole tree, and under 0.16 it
  still reports three Markdown files under `docs/`, whose fenced code blocks
  newer ruff versions format as well.
- **`UP038` is silenced rather than obeyed.** `.ruff.toml` ignores it: ruff has
  since withdrawn the rule, because `isinstance(x, int | float)` is slower than
  the tuple form and wrongly suggests other typing syntax works in `isinstance`.
  The pinned 0.6.9 still reports it. The same file gained
  `[lint.per-file-ignores]` (`B011` under `tests/`, `UP007` under `scripts/`)
  and a `[format]` section pinning double quotes and space indentation.

## [0.2.0] - 2026-07-03: A pipeline that stops running now says so

The failure this release is about produces no error value. A nightly run that
does not happen writes nothing, and a dashboard without a watchdog keeps showing
the last good day. At a weekend the completeness check made it worse: with no
run to judge, `data_status` reported `not_workday` and looked reassuring.

### Added

- **A stalled import is visible on the dashboard, weekends included.**
  `GET /api/pipeline/status` returns `pipeline_stale`, true when the last run is
  missing or older than `PIPELINE_STALE_HOURS` (default 26, read in
  `src/app.py`). The dashboard renders a red banner from it.
- **A crashing pipeline leaves a record and an alert, not just a traceback.** An
  unhandled exception in `scripts/pipeline.py` is caught around the whole run,
  writes a `pipeline_status` row with status `error` and the exception type,
  sends an alert through `send_notification()` and exits 1. Before, the
  exception propagated with the same exit code but without the row and the
  alert.
- **A repair run that cannot close a gap says so.** `run_repair()` records an
  `incomplete` status for the day and alerts, for the current day only.

### Changed

- **A weekend no longer looks like a failed import.** The nightly run records
  `not_workday` instead of `incomplete` when `_is_workday()` is false.
- **Dashboard reads no longer wait behind pipeline writes.**
  `extract_metrics.open_db` sets `PRAGMA journal_mode=WAL`.
- **The pipeline log carries one line per event when nobody is watching.** The
  console handler in `setup_logging()` is attached only when
  `sys.stdout.isatty()`; a non-interactive invocation, whether from the shipped
  systemd timer or from cron, writes through the `RotatingFileHandler` alone.

### Fixed

- **A mail whose download fails is retried instead of skipped for good.** The
  EWS backup no longer advances `sync_state` when an item-level download fails,
  so the affected items are picked up by the next incremental run.

## [0.1.0] - 2026-05-14: First public release of the mail-to-KPI pipeline

### Added

- **KPI figures from three daily report mails, compared day over day in the
  browser.** FastAPI dashboard in `src/app.py` with a horizontal comparison
  view.
- **One nightly command runs the whole path.** `scripts/pipeline.py` chains
  backup, extraction, retry and repair.
- **The mailbox stays the source of truth.** `scripts/fetch_emails_ews.py`
  backs up over EWS, incrementally, in parallel and deduplicated.
- **Figures come from the spreadsheet or, failing that, from the mail body.**
  `scripts/extract_metrics.py` reads fixed sheet cells and falls back to regular
  expressions over the body.
- **Existing history can be loaded without the mails.**
  `scripts/import_csv.py` assigns dates by fingerprint.
- **The dashboard is password-protected without a user database.** bcrypt hash,
  HMAC-signed cookie and optional TOTP.
- **The dashboard installs on a phone and survives a lost connection.** PWA
  manifest and service worker for the static assets.
- **Weekends and public holidays do not count as missing data.** Completeness
  checks use the `holidays` library.
- **Deployment is a service and a timer, not a shell session.** systemd
  templates under `setup/systemd/`.
- **The dashboard is reachable over TLS through a reverse proxy.** nginx
  template under `setup/nginx/`.
- **Documentation is sorted by what the reader wants to do.** DIATAXIS layout
  under `docs/`.
- **A change to the pipeline or the status API breaks a test, not production.**
  pytest suite under `tests/`.
- **A push to `main` and a pull request against it are checked before they are
  merged.** GitHub Actions runs ruff and pytest on Python 3.10, 3.11 and 3.12.

[Unreleased]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.4.2...HEAD
[0.4.2]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.2.3...v0.3.0
[0.2.3]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.2.2...v0.2.3
[0.2.2]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/fidpa/excel-mail-kpi-dashboard/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/fidpa/excel-mail-kpi-dashboard/releases/tag/v0.1.0
