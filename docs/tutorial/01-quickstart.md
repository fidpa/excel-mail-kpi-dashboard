# Tutorial — your first row in the dashboard

This walk-through gets you from a fresh clone to a dashboard showing your first KPI row in about 30 minutes. It assumes a Debian/Ubuntu host with sudo access and an Exchange or Microsoft 365 mailbox that already receives the report emails you want to dashboard.

By the end of this tutorial you will have:

1. A running FastAPI server on `127.0.0.1:8003`
2. A nightly systemd timer that pulls the report mailbox and extracts the metrics
3. A login screen behind which the dashboard renders one column per workday

If you only want production deployment instructions, see [`how-to/deploy-systemd.md`](../how-to/deploy-systemd.md) instead.

## 1. Prerequisites

```bash
sudo apt update
sudo apt install python3-venv python3-pip nginx git
```

You also need:

- An Exchange / Microsoft 365 mailbox + password (an **app password** for M365)
- A folder in that mailbox where the reports land (e.g. `Primary-Reports`)
- A second folder for the secondary "deadline" report, if you have one

## 2. Clone and configure

```bash
git clone https://github.com/<your-account>/excel-mail-kpi-dashboard
cd excel-mail-kpi-dashboard

cp .env.example .env
$EDITOR .env
```

The minimum you need to fill in:

```ini
EXCHANGE_EMAIL=kpi-bot@example.com
EXCHANGE_PASSWORD=<app-password>

MAIL_FOLDER_PRIMARY=Primary-Reports
MAIL_FOLDER_SECONDARY=Deadline-Reports

# Generate with:
#   python3 -c "import bcrypt; print(bcrypt.hashpw(b'YOUR_PASSWORD', bcrypt.gensalt(12)).decode())"
DASHBOARD_PASSWORD_HASH=$2b$12$...

# Generate with:
#   python3 -c "import secrets; print(secrets.token_hex(32))"
DASHBOARD_SECRET=<64 hex chars>
```

Leave `DASHBOARD_TOTP_SECRET` unset for now — you can add 2FA later.

## 3. Install

```bash
sudo bash setup/setup.sh
```

This script:

- Creates `./venv` and installs the dependencies
- Installs three systemd units: `dashboard.service`, `dashboard-pipeline.service`, `dashboard-pipeline.timer`
- Drops a templated nginx site into `/etc/nginx/sites-available/dashboard.example.com` (rename via `NGINX_HOST=…` env var when you run setup)
- Reloads nginx and starts the dashboard

After `setup.sh` finishes you should see:

```
=== Smoke test ===
{
    "today": "2026-05-11",
    "is_workday": true,
    "data_status": "missing",
    "missing_fields": [...],
    "last_pipeline_run": null
}
```

`data_status: "missing"` is expected — the pipeline has not run yet.

## 4. First pipeline run

```bash
./venv/bin/python -m scripts.pipeline
```

This will:

1. Download all `.eml` files from `MAIL_FOLDER_PRIMARY` and `MAIL_FOLDER_SECONDARY` into `./mails/`
2. Parse each pair (primary + secondary) and insert one row per workday into `./db/dashboard.db`
3. Check today's row for completeness; if incomplete and it's a workday, retry up to 3× with a 30 minute pause

The first run downloads everything from scratch and can take a few minutes for thousands of mails. Subsequent runs are incremental (~20 seconds).

## 5. See the dashboard

Open `http://127.0.0.1:8003` (or your nginx host) in a browser.

You should see a login form. Enter the password you hashed in step 2. The dashboard renders one column per workday with the most recent on the left, and colour-codes each cell based on the thresholds in `templates/index.html`.

If you see `Today's data is completely missing` — that's the pipeline-status banner saying it hasn't seen the report mails yet. Wait for the next nightly run (02:00 by default) or trigger one manually as in step 4.

## 6. What's next

- **Customise the KPIs to your actual reports**: the field names `metric_a1` … `metric_e3` are placeholders. See [`how-to/customize-kpi-mapping.md`](../how-to/customize-kpi-mapping.md).
- **Add HTTPS**: run `sudo certbot --nginx -d dashboard.example.com`.
- **Enable 2FA**: set `DASHBOARD_TOTP_SECRET` in `.env`, restart the dashboard, and visit `/totp/setup`.
- **Wire an alert**: set `PIPELINE_ALERT_COMMAND` so you find out when the pipeline finishes incomplete.
- **Import history**: if you have past metrics in a spreadsheet, see [`how-to/migrate-from-csv.md`](../how-to/migrate-from-csv.md).
