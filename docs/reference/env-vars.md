# Environment variables

All configuration lives in `.env` (copied from `.env.example`). The dashboard and the pipeline both read it via `python-dotenv`.

Variables are grouped by what they configure.

## Mailbox (EWS)

| Variable                  | Default                  | Description                                                  |
|---------------------------|--------------------------|--------------------------------------------------------------|
| `EXCHANGE_EMAIL`          | _(required)_             | Mailbox address                                              |
| `EXCHANGE_USERNAME`       | `EXCHANGE_EMAIL`         | Login username — falls back to email if unset                |
| `EXCHANGE_SERVER`         | `outlook.office365.com`  | EWS endpoint hostname                                        |
| `EXCHANGE_PASSWORD`       | _(required)_             | Mailbox password (use an app password for M365)              |
| `EXCHANGE_DOMAIN`         | _(empty)_                | NTLM domain (on-prem Exchange only)                          |
| `EWS_DISABLE_SSL_VERIFY`  | `false`                  | Set `true` only for self-signed corporate CAs                |
| `REPORT_TIMEZONE`         | `Europe/Berlin`          | Timezone used to derive the filename date prefix             |

## Mail folders

| Variable                  | Default            | Description                                                  |
|---------------------------|--------------------|--------------------------------------------------------------|
| `MAIL_FOLDER_PRIMARY`     | `Primary-Reports`  | Exchange folder for the primary KPI report                   |
| `MAIL_FOLDER_SECONDARY`   | `Deadline-Reports` | Exchange folder for the secondary report                     |
| `MAIL_FOLDER_EXTRA`       | _(empty)_          | Comma-separated extras synced alongside (not parsed for KPIs)|
| `MAIL_PATTERN_PRIMARY`    | `Primary-Report`   | Substring matched in `.eml` filenames during extraction      |
| `MAIL_PATTERN_SECONDARY`  | `Deadline-Report`  | Same for the secondary report                                |

## Backup / storage

| Variable               | Default                       | Description                                            |
|------------------------|-------------------------------|--------------------------------------------------------|
| `BACKUP_PATH`          | `./mails`                     | Where to keep downloaded `.eml` files                  |
| `MAILS_DIR`            | `./mails`                     | Where the extractor looks for `.eml` files             |
| `DB_PATH`              | `./db/dashboard.db`           | SQLite database path                                   |
| `CSV_PATH`             | `./db/datenbasis.csv`         | Optional CSV the extractor appends new rows to         |
| `MAX_SUBJECT_LENGTH`   | `50`                          | Max chars from the email subject used in the filename  |

## XLS layout

| Variable               | Default      | Description                                       |
|------------------------|--------------|---------------------------------------------------|
| `XLS_SHEET_SUMMARY`    | `Summary`    | Sheet name with the fixed-cell KPI values         |
| `XLS_SHEET_DAILY`      | `DailyLog`   | Sheet name with the per-day log used by `metric_a1` / `metric_a2` |

## Body regex overrides

Each pattern must contain exactly one capture group.

| Variable             | Default                                       |
|----------------------|-----------------------------------------------|
| `REGEX_METRIC_B3`    | `(\d[\d.,]*)\s+items?\s+in\s+stage\s+B`       |
| `REGEX_METRIC_C4`    | `(\d[\d.,]*)\s+items?\s+in\s+stage\s+C`       |
| `REGEX_METRIC_E1`    | `within\s+(\d+)\s+workdays?`                  |
| `REGEX_METRIC_E2`    | `(\d+)\s+items?\s+expire`                     |
| `REGEX_METRIC_E3`    | `(\d+)\s+items?\s+without\s+billing`          |

## Pipeline behaviour

| Variable                       | Default | Description                                           |
|--------------------------------|---------|-------------------------------------------------------|
| `PIPELINE_MAX_RETRIES`         | `3`     | How many times to retry an incomplete day             |
| `PIPELINE_RETRY_DELAY_MINUTES` | `30`    | Pause between retries                                 |
| `PIPELINE_PYTHON`              | `./venv/bin/python3` | Interpreter for subprocess calls; falls back to current interpreter if missing |
| `PIPELINE_ALERT_COMMAND`       | _(empty)_ | Shell command fed the failure message on stdin       |
| `PIPELINE_STALE_HOURS`         | `26`    | Age after which the last pipeline run counts as stale |

`PIPELINE_STALE_HOURS` is read by the dashboard, not by the pipeline. It drives
the `pipeline_stale` flag in `GET /api/pipeline/status` and the red banner the
dashboard shows when the import has stopped running — including on weekends,
when `data_status` alone would report the harmless `not_workday`. The default of
26 hours is the nightly interval plus two hours of slack, so a single skipped
run trips it while a late one does not.

## Workday calendar

The dashboard and the pipeline both honour public holidays. Configuration uses the [`holidays`](https://github.com/vacanza/python-holidays) library.

| Variable          | Default | Description                                                  |
|-------------------|---------|--------------------------------------------------------------|
| `HOLIDAY_COUNTRY` | `DE`    | ISO 3166-1 alpha-2 country code                              |
| `HOLIDAY_SUBDIV`  | _(empty)_ | Optional subdivision (`NI` for Lower Saxony, `NY` for New York) |

Setting `HOLIDAY_COUNTRY=` (empty) effectively disables holiday handling — only weekends are excluded.

## Dashboard authentication

| Variable                  | Default | Description                                              |
|---------------------------|---------|----------------------------------------------------------|
| `DASHBOARD_PASSWORD_HASH` | _(required)_ | bcrypt hash of the login password                   |
| `DASHBOARD_SECRET`        | _(required)_ | 32+ byte hex secret for HMAC-signed cookies         |
| `DASHBOARD_TOTP_SECRET`   | _(empty)_    | Base32 secret to enable 2FA                         |
| `DASHBOARD_INTERNAL_HOST` | _(empty)_    | Hostname allowed to skip 2FA (trusted-LAN exception)|

Generate the required values:

```bash
python3 -c "import bcrypt; print(bcrypt.hashpw(b'YOUR_PASSWORD', bcrypt.gensalt(12)).decode())"
python3 -c "import secrets; print(secrets.token_hex(32))"
python3 -c "import pyotp;   print(pyotp.random_base32())"
```

## Where each variable is read

| Component            | Variables it cares about                                                       |
|----------------------|--------------------------------------------------------------------------------|
| `src/app.py`         | `DASHBOARD_*`, `HOLIDAY_*`, `PIPELINE_STALE_HOURS`                             |
| `scripts/fetch_emails_ews.py` | `EXCHANGE_*`, `BACKUP_PATH`, `MAX_SUBJECT_LENGTH`, `REPORT_TIMEZONE`, `EWS_DISABLE_SSL_VERIFY` |
| `scripts/extract_metrics.py`   | `MAILS_DIR`, `DB_PATH`, `CSV_PATH`, `MAIL_PATTERN_*`, `XLS_SHEET_*`, `REGEX_*` |
| `scripts/pipeline.py`          | `MAIL_FOLDER_*`, `PIPELINE_*` (except `PIPELINE_STALE_HOURS`), `HOLIDAY_*`      |
