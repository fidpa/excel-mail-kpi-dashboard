# Excel Mail KPI Dashboard

![License](https://img.shields.io/badge/License-MIT-green.svg)
![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009485.svg)
![Status](https://img.shields.io/badge/Status-Beta-orange.svg)

A daily KPI dashboard for organisations whose key numbers arrive every morning as Excel attachments in a shared mailbox. The pipeline syncs mail from Exchange or Microsoft 365 via EWS, parses the XLS attachments and the body text, stores the metrics in SQLite, and serves a horizontal day-over-day comparison view through FastAPI. A retry loop and an on-demand repair run cover the late and partial reports.

## Why This Exists

In many operations teams, the most important numbers of the day are not in a BI tool. They sit in an Excel attachment that lands in a shared inbox at 06:00 every morning. Someone opens it, eyeballs the trends, and maybe writes the headline number into a chat channel. The next morning, that comparison is gone. Trends die in the inbox.

Building this in Power BI or Grafana sounds easy until you try. Power BI needs a license per viewer and has no native "watch this mailbox" connector. Grafana wants a time-series database, not an XLS attachment. Building it yourself in Excel works for a week, until someone goes on holiday and forgets to update the workbook.

This project sits in the middle: a small FastAPI app backed by SQLite, with a nightly pipeline that hooks into Exchange via EWS, opens the XLS attachment with `xlrd`, pulls numbers out of fixed cells and the body text, and stores them under a date primary key. The dashboard reads the resulting table and renders one column per workday, so trends across two weeks fit on one screen.

## Features

- **EWS mail ingest for Exchange and Microsoft 365**: incremental fetch, duplicate detection against a `message_id TEXT PRIMARY KEY` table, up to four folders synced in parallel (`max_workers = min(4, len(folders_to_backup))` in `scripts/fetch_emails_ews.py`)
- **XLS attachment parsing**: fixed cells from two named sheets (`Summary`, `DailyLog` by default), with body-text regex fallbacks for five of the metrics
- **Retry and repair runs**: three attempts, 30 minutes apart (`PIPELINE_MAX_RETRIES`, `PIPELINE_RETRY_DELAY_MINUTES`), plus `--repair`, which re-fetches the last three workdays if their rows are incomplete
- **Workday calendar**: the `holidays` library decides what counts as a workday, so weekends and public holidays do not raise an incomplete-data alarm
- **Horizontal comparison view**: colour-coded cells in four steps (green, blue, orange, red), per-cell tooltips, calendar-week grouping, swipe view on narrow screens
- **PWA**: installable on iOS and Android home screens; the service worker caches the manifest, three icons and the logo, and always goes to the network for `/api/`
- **Authentication**: bcrypt password check, HMAC-signed session cookie, optional TOTP with a 90-day trusted-device cookie, five login attempts per 60 seconds per client IP
- **Deployment without moving parts**: one SQLite file, one uvicorn process behind nginx, no Redis, no message queue, no migration framework
- **Alert hook**: when the pipeline ends incomplete after the last retry, the message goes to `PIPELINE_ALERT_COMMAND` on stdin, run through `bash -c` with a 30-second timeout

## What This Does Not Do

- **One server, one process.** The rate limiter lives in the process memory of `src/app.py` and resets on restart; the database is a local SQLite file. Two app instances would each count logins separately and fight over the same file.
- **One tenant, one login.** There are no users, roles or org boundaries. Everyone who knows the password sees every metric.
- **EWS only.** No IMAP, no POP3, no Graph API. Another transport means a sibling to `scripts/fetch_emails_ews.py`.
- **`.xls` only.** `xlrd` 2.0 dropped `.xlsx` support. Modern workbooks need `openpyxl` in place of `xlrd` in `scripts/extract_metrics.py`.
- **One row per workday.** Hourly or intraday metrics do not fit the schema; the date is the primary key.
- **Not usable over plain HTTP outside localhost.** All session cookies are set with `secure=True` (`src/app.py`), so a browser drops them on an `http://` origin that is not `localhost` or `127.0.0.1`. The installer sets up an HTTP-only nginx site as a starting point; TLS is a follow-up step, not optional.
- **Not offline-capable in the browser.** All four templates load Inter from `fonts.googleapis.com`, and the CSP allows it. On an air-gapped host, the pages render in the fallback font.

Security boundaries and their limits are in [`SECURITY.md`](SECURITY.md) and in the [Security](#security) section below.

## Comparison

|                              | This project                         | Power BI / Tableau                  | Grafana                              | Excel + Outlook       |
|------------------------------|--------------------------------------|-------------------------------------|--------------------------------------|------------------------|
| Cost                         | Free (self-hosted)                   | Per-user license                    | Free, but needs a TSDB               | License you already own |
| Excel-attachment ingest      | First-class                          | Custom Power Automate flow          | Custom script                        | Manual                 |
| Day-over-day comparison view | Built in                             | Built in                            | Build it yourself                    | Pivot tables           |
| Retry / repair logic         | Built in                             | Build it yourself                   | Build it yourself                    | None                   |
| Deployment footprint         | One uvicorn process, one SQLite file | SaaS / Windows servers              | Grafana + database                   | Just Excel             |
| Multi-user / roles           | None (one shared login)              | Full RBAC                           | Full RBAC                            | Mailbox permissions    |
| Best fit                     | 5 to 25 KPIs, 1 team, daily cadence  | Org-wide reporting, many dashboards | Time-series, infrastructure metrics  | < 10 KPIs, ad hoc      |

## Quick Start

```bash
# 1. Clone
git clone https://github.com/fidpa/excel-mail-kpi-dashboard
cd excel-mail-kpi-dashboard

# 2. Configure
cp .env.example .env
$EDITOR .env
# Generate the AUTH credentials (.env.example carries the same two commands):
#   python3 -c "import bcrypt; print(bcrypt.hashpw(b'YOUR_PASSWORD', bcrypt.gensalt(12)).decode())"
#   python3 -c "import secrets; print(secrets.token_hex(32))"

# 3. Install: venv, dependencies, runtime directories, systemd units, nginx site
sudo bash setup/setup.sh

# 4. Trigger the first import manually
sudo -u "$(id -un)" ./venv/bin/python -m scripts.pipeline

# 5. Open http://127.0.0.1:8003 and log in with the password you hashed in step 2.
```

The installer needs `python3-venv` and `nginx` and enables `dashboard.service` plus the nightly `dashboard-pipeline.timer`. It installs an HTTP-only nginx site; for a deployment on a real hostname, add TLS as described in [`docs/how-to/deploy-systemd.md`](docs/how-to/deploy-systemd.md). Without it, the browser discards the session cookie and the login loops.

## Requirements

| Component        | Minimum    | Why this floor                                                                         |
|------------------|------------|----------------------------------------------------------------------------------------|
| Python           | 3.10       | `requires-python = ">=3.10"` in `pyproject.toml`; PEP 604 annotations (`str \| None`) and `zip(..., strict=...)` are used at runtime |
| FastAPI          | 0.115.0    | Pinned, like every other dependency, in `requirements.txt`                             |
| SQLite           | 3.24       | `INSERT ... ON CONFLICT` upsert in `scripts/fetch_emails_ews.py`; the version bundled with any Python 3.10 is newer |
| nginx            | any        | Reverse proxy only; the shipped site uses `proxy_pass` and four `proxy_set_header` lines |
| systemd          | any        | One service and one timer for the app and the nightly run                              |
| Exchange or M365 | EWS access | `exchangelib` speaks EWS; an app password is the recommended credential for M365       |

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│  Exchange / Microsoft 365 mailbox                                   │
│  (one folder per report stream, e.g. "Primary-Reports")             │
└─────────────────────────┬───────────────────────────────────────────┘
                          │ EWS  (exchangelib)
                          ▼
              ┌────────────────────────┐
              │ fetch_emails_ews.py    │  incremental, Message-ID primary key
              │   writes mails/*.eml   │  up to 4 folders in parallel
              └───────────┬────────────┘
                          ▼
              ┌────────────────────────┐
              │ extract_metrics.py     │  parses XLS attachments + body regex
              │   writes daily_metrics │  one row per workday (PK: report_date)
              └───────────┬────────────┘
                          ▼
              ┌────────────────────────┐
              │ pipeline.py            │  orchestrates the above, retries on
              │                        │  incompleteness, records pipeline_status
              └───────────┬────────────┘
                          │  schedules:
                          │    nightly 02:00 (dashboard-pipeline.timer)
                          │    repair  via --repair flag (on demand)
                          ▼
            ┌──────────────────────────┐
            │ dashboard.db (SQLite)    │  WAL mode, plus a second WAL database
            └─────────────┬────────────┘  for the mail-backup metadata
                          ▼
              ┌────────────────────────┐
              │ FastAPI (src/app.py)   │  runs SELECTs, no writes
              │   /api/metrics         │  bcrypt + HMAC cookie + optional TOTP
              │   /api/pipeline/status │  security headers, in-memory rate limit
              └───────────┬────────────┘
                          │ HTTPS
                          ▼
                  nginx reverse proxy
                          │
                          ▼
                       Browser
```

## Commands

Every entry point is an `argparse` CLI; the descriptions below are the help strings from the source.

| Command                            | Flags                                                    | Purpose                                              |
|------------------------------------|----------------------------------------------------------|------------------------------------------------------|
| `python -m scripts.pipeline`       | `--repair`, `--dry-run`, `--no-retry`                    | Orchestrator. `--repair`: "Repair run: check the last 3 workdays for incomplete rows". `--no-retry`: "Do not retry when data is incomplete" |
| `python -m scripts.fetch_emails_ews` | `--folder`, `--full-sync`, `--dry-run`, `--verbose`    | Mail backup. `--full-sync`: "Re-download all emails (default: incremental)" |
| `python -m scripts.extract_metrics`  | `--dry-run`, `--date`, `--force`                       | Parsing only. `--date`: "Import a single day (YYYY-MM-DD)" |
| `python -m scripts.import_csv`       | `csv_file`, `--dry-run`, `--force`                     | One-shot historical import. `--force`: "Overwrite existing entries" |

`--dry-run` means "Do not write to DB" in the two importers and "Test run without DB writes" in the pipeline; in `fetch_emails_ews.py` it tests the connection and lists folders instead.

## Configuration

Every variable below exists in `.env.example` with the same default. Only the four marked as required have to be filled in; the rest fall back to the values shown.

### Mailbox

| Variable                 | Required | Default                  | Description                                          |
|--------------------------|----------|--------------------------|------------------------------------------------------|
| `EXCHANGE_EMAIL`         | yes      | -                        | Mailbox that receives the reports                    |
| `EXCHANGE_PASSWORD`      | yes      | -                        | Mailbox password; app password for M365              |
| `EXCHANGE_USERNAME`      | no       | `EXCHANGE_EMAIL`         | Separate login name, e.g. for on-prem `DOMAIN\user`  |
| `EXCHANGE_SERVER`        | no       | `outlook.office365.com`  | EWS endpoint                                         |
| `EXCHANGE_DOMAIN`        | no       | empty                    | NTLM domain, on-prem Exchange only                   |
| `EWS_DISABLE_SSL_VERIFY` | no       | `false`                  | Turns off certificate verification for the EWS connection. It removes the protection against a man-in-the-middle on that link; a corporate CA in the trust store is the better fix |

### Folders, sheets and patterns

| Variable                 | Required | Default            | Description                                                |
|--------------------------|----------|--------------------|------------------------------------------------------------|
| `MAIL_FOLDER_PRIMARY`    | no       | `Primary-Reports`  | Exchange folder holding the primary report                 |
| `MAIL_FOLDER_SECONDARY`  | no       | `Deadline-Reports` | Exchange folder holding the secondary report               |
| `MAIL_FOLDER_EXTRA`      | no       | empty              | Comma-separated list of further folders to sync            |
| `MAIL_PATTERN_PRIMARY`   | no       | `Primary-Report`   | Substring that identifies a primary `.eml` file            |
| `MAIL_PATTERN_SECONDARY` | no       | `Deadline-Report`  | Substring that identifies a secondary `.eml` file          |
| `XLS_SHEET_SUMMARY`      | no       | `Summary`          | Sheet with the summary cells                               |
| `XLS_SHEET_DAILY`        | no       | `DailyLog`         | Sheet with the per-day cells                               |
| `REGEX_METRIC_B3`        | no       | see `.env.example` | Body-text fallback pattern, exactly one capture group      |
| `REGEX_METRIC_C4`        | no       | see `.env.example` | Body-text fallback pattern, exactly one capture group      |
| `REGEX_METRIC_E1`        | no       | see `.env.example` | Body-text fallback pattern, exactly one capture group      |
| `REGEX_METRIC_E2`        | no       | see `.env.example` | Body-text fallback pattern, exactly one capture group      |
| `REGEX_METRIC_E3`        | no       | see `.env.example` | Body-text fallback pattern, exactly one capture group      |

### Storage and pipeline

| Variable                       | Required | Default                | Description                                                     |
|--------------------------------|----------|------------------------|-----------------------------------------------------------------|
| `BACKUP_PATH`                  | no       | `./mails`              | Where `fetch_emails_ews.py` writes `.eml` files                 |
| `MAILS_DIR`                    | no       | `./mails`              | Where `extract_metrics.py` looks for them                       |
| `DB_PATH`                      | no       | `./db/dashboard.db`    | SQLite database                                                 |
| `CSV_PATH`                     | no       | `./db/metrics.csv`     | Optional CSV mirror; written only if the file already exists    |
| `MAX_SUBJECT_LENGTH`           | no       | `50`                   | Subject characters kept in a generated filename                 |
| `REPORT_TIMEZONE`              | no       | `Europe/Berlin`        | Zone for the date prefix of a filename                          |
| `PIPELINE_MAX_RETRIES`         | no       | `3`                    | Attempts before the run is declared incomplete                  |
| `PIPELINE_RETRY_DELAY_MINUTES` | no       | `30`                   | Pause between attempts                                          |
| `PIPELINE_PYTHON`              | no       | `./venv/bin/python3`   | Interpreter for the pipeline's subprocess calls                 |
| `PIPELINE_ALERT_COMMAND`       | no       | empty                  | Shell command that receives the failure message on stdin        |
| `HOLIDAY_COUNTRY`              | no       | `DE`                   | ISO 3166-1 alpha-2 code for the workday calendar                |
| `HOLIDAY_SUBDIV`               | no       | empty                  | Subdivision, e.g. `NI` for Lower Saxony, `NY` for New York      |

### Dashboard

| Variable                    | Required | Default | Description                                                                 |
|-----------------------------|----------|---------|-----------------------------------------------------------------------------|
| `DASHBOARD_PASSWORD_HASH`   | yes      | -       | bcrypt hash of the login password; the app refuses to start without it      |
| `DASHBOARD_SECRET`          | yes      | -       | Hex secret for HMAC cookie signing; the app refuses to start on `changeme`  |
| `DASHBOARD_TOTP_SECRET`     | no       | empty   | Base32 secret; setting it turns on 2FA                                      |
| `DASHBOARD_INTERNAL_HOST`   | no       | empty   | Hostname that may skip 2FA; see the caveat under Security                   |
| `PIPELINE_STALE_HOURS`      | no       | `26`    | Age of the last pipeline run after which the dashboard shows a stale banner |

Long-form notes with examples are in [`docs/reference/env-vars.md`](docs/reference/env-vars.md); the file that gets copied is [`.env.example`](.env.example). A new option belongs in the code, in `.env.example` and in this table, in the same commit.

## Security

The dashboard is meant to sit behind nginx with TLS, reachable by one team. What it does:

- bcrypt (`checkpw`) against `DASHBOARD_PASSWORD_HASH`, no password stored anywhere
- HMAC-signed, `HttpOnly`, `SameSite=Lax`, `Secure` cookies with a 90-day lifetime
- Optional TOTP with single-use code tracking and a 90-day trusted-device cookie
- Five login attempts per 60 seconds per client IP, held in process memory
- `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, and a CSP that allows `unsafe-inline` styles and scripts plus Google Fonts
- Startup refuses to run with a missing password hash or an unset or `changeme` secret

Where the boundaries are softer than they look:

- **`DASHBOARD_INTERNAL_HOST` compares the `Host` header**, which the client sends. Behind the shipped nginx site, nginx passes `$host` through, so the exception is only as strong as the proxy's own hostname handling. It is a convenience for a trusted LAN, not an authorisation check.
- **The rate limit counts per client IP as the app sees it.** The nginx template sets `X-Real-IP` and `X-Forwarded-For`, and uvicorn honours them from `127.0.0.1`. Drop the proxy or those headers and every request looks like one address.
- **`PIPELINE_ALERT_COMMAND` is executed via `bash -c`.** Whoever can write `.env` can run code as the service user. That is the same trust level as the credentials in the file, but it is worth stating.
- **The parsers accept whatever the mailbox delivers.** `xlrd` and `BeautifulSoup` run over attachments from a folder that anyone able to mail the box can fill.

Reporting instructions and operator practice are in [`SECURITY.md`](SECURITY.md).

## Customising for Your Reports

The KPI field names in this project (`metric_a1` to `metric_e3`) are deliberately abstract. To map them onto your own reports, with different sheet names, cell positions and body-text patterns:

- [`docs/how-to/customize-kpi-mapping.md`](docs/how-to/customize-kpi-mapping.md): change the XLS cell coordinates and add new metrics
- [`docs/reference/xls-structure.md`](docs/reference/xls-structure.md): what shape of XLS the parser expects
- [`docs/reference/env-vars.md`](docs/reference/env-vars.md): all configuration knobs

If your reports arrive as CSV instead of XLS, or land on disk instead of in a mailbox, the usual path is to replace `scripts/fetch_emails_ews.py` and `scripts/extract_metrics.py` and keep the rest. The schema and the FastAPI layer do not know where a row came from.

## Project Structure

```
excel-mail-kpi-dashboard/
├── src/
│   └── app.py                          # FastAPI app, single file
├── scripts/
│   ├── pipeline.py                     # Orchestrator (fetch + extract + retry + repair)
│   ├── fetch_emails_ews.py             # Exchange / M365 mail backup (EWS)
│   ├── extract_metrics.py              # XLS + body parsing into SQLite
│   └── import_csv.py                   # One-shot historical CSV importer
├── templates/                          # Jinja2 HTML (dashboard, login, TOTP)
├── static/                             # PWA manifest, service worker, icons
├── setup/
│   ├── setup.sh                        # one-shot installer
│   ├── systemd/                        # service + timer units (templated)
│   └── nginx/                          # nginx site (templated)
├── tests/                              # pytest test suite
├── docs/                               # Diataxis-organised documentation
│   ├── tutorial/                       # first-time setup walk-through
│   ├── how-to/                         # task-oriented recipes
│   ├── reference/                      # API, schema, env vars, XLS layout
│   └── explanation/                    # design rationale
└── .github/workflows/                  # CI: ruff + pytest
```

The page CSS lives inside the Jinja2 templates; `static/` holds only the PWA files and images.

## Documentation

- **Tutorial**: [`docs/tutorial/01-quickstart.md`](docs/tutorial/01-quickstart.md), install and see your first row
- **How-to guides**: [`docs/how-to/`](docs/how-to/), deploy via systemd, configure EWS, customise the KPI mapping, add a new metric, import historical CSVs
- **Reference**: [`docs/reference/`](docs/reference/), API endpoints, database schema, environment variables, XLS sheet layout, colour thresholds
- **Explanation**: [`docs/explanation/`](docs/explanation/), why FastAPI and SQLite, pipeline design, auth design
- **Changes**: [`CHANGELOG.md`](CHANGELOG.md)

## Contributing

Issues and pull requests are welcome. Please read [`CONTRIBUTING.md`](CONTRIBUTING.md) before submitting, and report security issues privately per [`SECURITY.md`](SECURITY.md).

## See Also

Other repositories in the same series:

- [`psql-ai-assisted-development`](https://github.com/fidpa/psql-ai-assisted-development): star-schema KPI views, incremental materialised views, working-day arithmetic; extracted from the same production migration that produced this dashboard
- [`device-inventory-fastapi`](https://github.com/fidpa/device-inventory-fastapi): IT asset tracking on the same FastAPI, SQLite and nginx stack
- [`bash-production-toolkit`](https://github.com/fidpa/bash-production-toolkit): Bash libraries for logging, alerting and file operations
- [`ubuntu-server-security`](https://github.com/fidpa/ubuntu-server-security): host hardening reference for the server this dashboard runs on

---

## License

MIT, see [`LICENSE`](LICENSE).
