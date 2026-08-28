# Excel Mail KPI Dashboard

![License](https://img.shields.io/badge/License-MIT-green.svg)
![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009485.svg)
![Status](https://img.shields.io/badge/Status-Beta-orange.svg)

A daily KPI dashboard for organisations whose key numbers arrive every morning as Excel attachments in a shared mailbox. The pipeline syncs mail from Exchange / Microsoft 365 via EWS, parses the XLS attachments and the body text, stores the metrics in SQLite, and serves a horizontal day-over-day comparison view through FastAPI — including a built-in retry loop and a daytime repair run for the inevitable late or partial reports.

## The Problem

In many operations teams, the most important numbers of the day are not in a BI tool — they sit in an Excel attachment that lands in a shared inbox at 06:00 every morning. Someone opens it, eyeballs the trends, and maybe writes the headline number into a chat channel. The next morning, that comparison is gone. Trends die in the inbox.

Building this in Power BI or Grafana sounds easy until you try. Power BI needs a license per viewer and has no native "watch this mailbox" connector. Grafana wants a time-series database, not an XLS attachment. Building it yourself in Excel works for a week, until someone goes on holiday and forgets to update the workbook.

This project sits in the middle: a small FastAPI app backed by SQLite, with a nightly pipeline that hooks into Exchange via EWS, opens the XLS attachment with `xlrd`, pulls numbers out of fixed cells and the body text, and stores them under a date primary key. The dashboard reads the resulting table and renders one column per workday so you can scan trends across two weeks in a single glance.

## Features

- **EWS / Microsoft 365 mail ingest** — incremental fetch with O(1) Message-ID deduplication and parallel folder sync
- **XLS attachment parsing** — pulls fixed cells from named sheets, with body-text regex fallbacks
- **Self-healing pipeline** — built-in retry loop (3× with 30 min delay) plus a daytime repair run that re-fetches the last 3 workdays if rows are incomplete
- **Workday-aware** — uses the `holidays` library so weekends and public holidays do not trigger false-positive alarms
- **Horizontal comparison view** — colour-coded thresholds (green / blue / orange / red), per-cell tooltips, KW grouping, mobile swipe view
- **PWA** — installable on iOS / Android home screens, with offline cache for static assets
- **Authentication built in** — bcrypt password + HMAC-signed cookies + optional TOTP/2FA with a trusted-device window
- **Single-file deployment** — SQLite + uvicorn behind nginx; no Redis, no message queue, no migrations
- **Alert hook** — when the pipeline finishes incomplete after all retries, it pipes the message to a user-defined shell command (e.g. `mail`, `slack-cli`)

## Comparison

|                              | This project                         | Power BI / Tableau                  | Grafana                              | Excel + Outlook       |
|------------------------------|--------------------------------------|-------------------------------------|--------------------------------------|------------------------|
| Cost                         | Free (self-hosted)                   | Per-user license                    | Free, but needs a TSDB               | License you already own |
| Excel-attachment ingest      | First-class                          | Custom Power Automate flow          | Custom script                        | Manual                 |
| Day-over-day comparison view | Built in                             | Built in                            | Build it yourself                    | Pivot tables           |
| Retry / repair logic         | Built in                             | Build it yourself                   | Build it yourself                    | None                   |
| Deployment footprint         | ~150 MB RAM, single SQLite file      | SaaS / Windows servers              | Grafana + database                   | Just Excel             |
| Best fit                     | 5–25 KPIs, 1 team, daily cadence     | Org-wide reporting, many dashboards | Time-series, infrastructure metrics  | < 10 KPIs, ad hoc      |

## Quick Start

```bash
# 1. Clone
git clone https://github.com/<your-account>/excel-mail-kpi-dashboard
cd excel-mail-kpi-dashboard

# 2. Configure
cp .env.example .env
$EDITOR .env
# Generate AUTH credentials (the .env.example contains the exact commands):
#   python3 -c "import bcrypt; print(bcrypt.hashpw(b'YOUR_PASSWORD', bcrypt.gensalt(12)).decode())"
#   python3 -c "import secrets; print(secrets.token_hex(32))"

# 3. Install
sudo bash setup/setup.sh

# 4. Trigger the first import manually
sudo -u "$(id -un)" ./venv/bin/python -m scripts.pipeline

# 5. Open http://127.0.0.1:8003 → log in with the password you hashed in step 2.
```

For a production deployment with HTTPS, see [`docs/how-to/deploy-systemd.md`](docs/how-to/deploy-systemd.md).

## Requirements

| Component      | Minimum  | Notes                                                       |
|----------------|----------|-------------------------------------------------------------|
| Python         | 3.10     | `match`-statement support; modern type hints in places       |
| FastAPI        | 0.115    | Pinned in `requirements.txt`                                |
| SQLite         | 3.35     | WAL mode used by the mail-backup metadata DB                |
| nginx          | 1.18     | For HTTPS reverse proxy (install certbot separately)        |
| systemd        | any      | For service + timer management                              |
| Exchange / M365 | EWS API access | App-password recommended for M365 mailboxes              |

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│  Exchange / Microsoft 365 mailbox                                   │
│  (one folder per report stream — e.g. "Primary-Reports")            │
└─────────────────────────┬───────────────────────────────────────────┘
                          │ EWS  (exchangelib)
                          ▼
              ┌────────────────────────┐
              │ fetch_emails_ews.py   │  incremental, O(1) dedupe via SQLite
              │     → mails/*.eml       │  parallel folder sync (4 workers)
              └───────────┬────────────┘
                          ▼
              ┌────────────────────────┐
              │ extract_metrics.py     │  parses XLS attachments + body regex
              │     → daily_metrics    │  one row per workday (PK: report_date)
              └───────────┬────────────┘
                          ▼
              ┌────────────────────────┐
              │ pipeline.py            │  orchestrates the above, retries on
              │                        │  incompleteness, records pipeline_status
              └───────────┬────────────┘
                          │  schedules:
                          │    - nightly @ 02:00 (systemd timer)
                          │    - repair  via --repair flag (on-demand)
                          ▼
            ┌──────────────────────────┐
            │ dashboard.db (SQLite)    │
            └─────────────┬────────────┘
                          ▼
              ┌────────────────────────┐
              │ FastAPI (src/app.py)   │  read-only DB access
              │   /api/metrics         │  bcrypt + HMAC cookie + optional TOTP
              │   /api/pipeline/status │  security headers, in-memory rate limiting
              └───────────┬────────────┘
                          │ HTTPS
                          ▼
                  nginx reverse proxy
                          │
                          ▼
                       Browser
```

## Configuration

| Variable                    | Required | Description                                                       |
|-----------------------------|----------|-------------------------------------------------------------------|
| `EXCHANGE_EMAIL`            | yes      | Mailbox that receives the reports                                 |
| `EXCHANGE_PASSWORD`         | yes      | App password (recommended for M365)                               |
| `EXCHANGE_SERVER`           | no       | EWS endpoint (default: `outlook.office365.com`)                   |
| `DASHBOARD_PASSWORD_HASH`   | yes      | bcrypt hash of the dashboard login password                       |
| `DASHBOARD_SECRET`          | yes      | 32+ byte hex secret for HMAC cookie signing                       |
| `DASHBOARD_TOTP_SECRET`     | no       | Enables 2FA when set (base32 secret)                              |
| `DASHBOARD_INTERNAL_HOST`   | no       | Hostname allowed to skip 2FA (trusted-LAN exception)              |
| `MAIL_FOLDER_PRIMARY`       | no       | Exchange folder for the primary report (default: `Primary-Reports`) |
| `MAIL_FOLDER_SECONDARY`     | no       | Exchange folder for the secondary report (default: `Deadline-Reports`) |
| `HOLIDAY_COUNTRY`           | no       | ISO 3166-1 country code for the workday calendar (default: `DE`)  |
| `HOLIDAY_SUBDIV`            | no       | Subdivision (e.g. `NI` for Lower Saxony, `NY` for New York)       |
| `PIPELINE_ALERT_COMMAND`    | no       | Shell command piped the failure message on stdin                  |
| `PIPELINE_STALE_HOURS`      | no       | Age in hours after which the dashboard flags the last pipeline run as stale (default: `26`) |

The complete list is in [`.env.example`](.env.example).

## Customising for Your Reports

The KPI field names in this project (`metric_a1` … `metric_e3`) are deliberately abstract. To adapt them to your own reports — different sheet names, different cell positions, different body-text patterns — see:

- [`docs/how-to/customize-kpi-mapping.md`](docs/how-to/customize-kpi-mapping.md) — change the XLS cell coordinates and add new metrics
- [`docs/reference/xls-structure.md`](docs/reference/xls-structure.md) — what shape of XLS the parser expects
- [`docs/reference/env-vars.md`](docs/reference/env-vars.md) — all configuration knobs

If your reports are radically different (CSV instead of XLS, JSON-on-disk instead of mail, etc.), most users replace `scripts/fetch_emails_ews.py` and `scripts/extract_metrics.py` while keeping the rest of the stack — the DB schema and the FastAPI layer are independent of the ingest mechanism.

## Project Structure

```
excel-mail-kpi-dashboard/
├── src/
│   └── app.py                          # FastAPI app (~500 LOC, single file)
├── scripts/
│   ├── pipeline.py                     # Orchestrator (fetch + extract + retry + repair)
│   ├── fetch_emails_ews.py            # Exchange / M365 mail backup (EWS)
│   ├── extract_metrics.py              # XLS + body parsing → SQLite
│   └── import_csv.py                   # One-shot historical CSV importer
├── templates/                          # Jinja2 HTML (dashboard, login, TOTP)
├── static/                             # CSS-in-template + PWA manifest + icons
├── setup/
│   ├── setup.sh                        # one-shot installer
│   ├── systemd/                        # service + timer units (templated)
│   └── nginx/                          # nginx site (templated)
├── tests/                              # pytest test suite
├── docs/                               # DIATAXIS-organised documentation
│   ├── tutorial/                       # first-time setup walk-through
│   ├── how-to/                         # task-oriented recipes
│   ├── reference/                      # API, schema, env vars, XLS layout
│   └── explanation/                    # design rationale
└── .github/workflows/                  # CI: ruff + pytest
```

## Documentation

- **Tutorial**: [`docs/tutorial/01-quickstart.md`](docs/tutorial/01-quickstart.md) — install and see your first row
- **How-to guides**: [`docs/how-to/`](docs/how-to/) — deploy via systemd, configure EWS, customise the KPI mapping, add a new metric, import historical CSVs
- **Reference**: [`docs/reference/`](docs/reference/) — API endpoints, database schema, environment variables, XLS sheet layout, colour thresholds
- **Explanation**: [`docs/explanation/`](docs/explanation/) — why FastAPI + SQLite, pipeline design, auth design

## Known Limitations

- **Single-server.** SQLite + in-memory rate limiting means no horizontal scaling. For a single team's daily KPI view this is a feature, not a bug.
- **Single-tenant.** No org/role separation. One dashboard, one login, one set of reports.
- **EWS only.** No IMAP, no POP3, no Graph API. Adding another transport means a sibling to `fetch_emails_ews.py`.
- **`.xls` only.** The parser uses `xlrd`, which dropped `.xlsx` support in v2.0. To handle modern `.xlsx`, swap in `openpyxl` in `extract_metrics.py`.
- **Daily granularity.** The schema has one row per workday. Sub-day metrics (hourly, intraday) need a different model.

## Contributing

Issues and pull requests are welcome. Please read [`CONTRIBUTING.md`](CONTRIBUTING.md) before submitting, and report security issues privately per [`SECURITY.md`](SECURITY.md).

## See Also

Other repositories in the same series:

- [`psql-ai-assisted-development`](https://github.com/fidpa/psql-ai-assisted-development) — star-schema KPI views, incremental materialised views, working-day arithmetic; extracted from the same production migration that produced this dashboard
- [`device-inventory-fastapi`](https://github.com/fidpa/device-inventory-fastapi) — IT asset tracking with the same FastAPI + SQLite + nginx stack
- [`bash-production-toolkit`](https://github.com/fidpa/bash-production-toolkit) — production-grade Bash libraries for logging, alerting, and file operations
- [`ubuntu-server-security`](https://github.com/fidpa/ubuntu-server-security) — host hardening reference for the server this dashboard runs on

---

## License

MIT — see [`LICENSE`](LICENSE).
