# Deploy with systemd + nginx + Let's Encrypt

This guide walks you through a production deployment on a single Linux host.

## What you'll end up with

- `dashboard.service` — long-running uvicorn process listening on `127.0.0.1:8003`
- `dashboard-pipeline.timer` — nightly run @ 02:00 + automatic catch-up
- `dashboard-pipeline.service` — the `python -m scripts.pipeline` invocation
- nginx reverse proxy on ports 80 / 443
- Let's Encrypt certificate auto-renewed by `certbot`

## 1. Service user (optional but recommended)

For production, give the dashboard its own non-login user instead of running under your personal account:

```bash
sudo useradd --system --create-home --shell /bin/bash --home /opt/kpi-dashboard kpi
sudo -u kpi git clone https://github.com/<your-account>/excel-mail-kpi-dashboard /opt/kpi-dashboard
cd /opt/kpi-dashboard
sudo -u kpi cp .env.example .env
sudo -u kpi $EDITOR .env
```

Then run setup with `SERVICE_USER=kpi`:

```bash
sudo SERVICE_USER=kpi NGINX_HOST=dashboard.example.com bash setup/setup.sh
```

## 2. HTTPS

Once your DNS points at the server and port 80 is open:

```bash
sudo apt install certbot python3-certbot-nginx
sudo certbot --nginx -d dashboard.example.com
```

certbot rewrites `/etc/nginx/sites-enabled/dashboard.example.com` to redirect port 80 → 443 and adds the certificate.

Auto-renewal is wired up by the certbot package (a systemd timer named `certbot.timer`).

## 3. Verify

```bash
sudo systemctl status dashboard.service
sudo systemctl list-timers dashboard-pipeline.timer
sudo journalctl -u dashboard.service -n 50 --no-pager
sudo journalctl -u dashboard-pipeline.service -n 50 --no-pager
```

The dashboard logs look like this when healthy:

```
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8003
```

The pipeline log shows one nightly run with the completeness summary:

```
=== Pipeline nightly run 2026-05-11 ===
Backup starting: Primary-Reports
Backup OK: Primary-Reports
...
Completeness: OK (P=+ S=+)
Pipeline finished: OK
```

## 4. Daytime repair timer (optional)

If you have an SLA where data should be complete by 09:00 even when the 02:00 run failed, add a second timer that runs `--repair`:

```ini
# /etc/systemd/system/dashboard-pipeline-repair.service
[Unit]
Description=excel-mail-kpi-dashboard — daytime repair run
After=network-online.target

[Service]
Type=oneshot
User=kpi
WorkingDirectory=/opt/kpi-dashboard
EnvironmentFile=/opt/kpi-dashboard/.env
ExecStart=/opt/kpi-dashboard/venv/bin/python -m scripts.pipeline --repair
TimeoutStartSec=30min
```

```ini
# /etc/systemd/system/dashboard-pipeline-repair.timer
[Unit]
Description=excel-mail-kpi-dashboard — daytime repair timer

[Timer]
OnCalendar=Mon..Fri *-*-* 08:00:00
Persistent=true
RandomizedDelaySec=2min

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now dashboard-pipeline-repair.timer
```

## 5. Alerting

When the pipeline finishes incomplete after all retries, it pipes the message into the command set by `PIPELINE_ALERT_COMMAND`:

```ini
# .env
PIPELINE_ALERT_COMMAND=mail -s "KPI pipeline incomplete" ops@example.com
```

Other examples:

```ini
# Slack via incoming webhook
PIPELINE_ALERT_COMMAND=jq -Rs '{text: .}' | curl -X POST -H 'Content-Type: application/json' -d @- https://hooks.slack.com/services/...

# Pagerduty events API v2
PIPELINE_ALERT_COMMAND=python3 /opt/kpi-dashboard/scripts/pagerduty-trigger.py
```

## 6. Backups

The only stateful data is in `db/dashboard.db`. Back it up with:

```bash
sqlite3 /opt/kpi-dashboard/db/dashboard.db ".backup '/var/backups/kpi/$(date +%Y%m%d).db'"
```

A daily cron / systemd timer that runs the above and keeps the last 30 backups is usually enough — the mailbox itself is the source of truth, so the DB can always be rebuilt by running `pipeline.py --force` against the existing `.eml` archive in `mails/`.
