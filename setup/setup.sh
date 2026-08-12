#!/usr/bin/env bash
# excel-mail-kpi-dashboard — one-shot installer.
#
# Run this in the cloned repository root after filling in `.env`:
#
#   cp .env.example .env
#   $EDITOR .env
#   sudo bash setup/setup.sh
#
# Requirements (Debian / Ubuntu):
#   sudo apt install python3-venv nginx
#
# What this script does:
#   1. Builds a Python venv and installs the dependencies.
#   2. Initialises the empty SQLite database (created on first pipeline run).
#   3. Installs the systemd units for the dashboard and the nightly pipeline.
#   4. Installs the nginx site (HTTP only by default — see comments below for HTTPS).

set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SERVICE_USER="${SERVICE_USER:-$(id -un)}"
NGINX_HOST="${NGINX_HOST:-dashboard.example.com}"

echo "=== excel-mail-kpi-dashboard installer ==="
echo "Repository : $REPO_DIR"
echo "Service user: $SERVICE_USER"
echo "nginx host : $NGINX_HOST"
echo

# ──────────────────────────────────────────────────────────────────────────
# 1. Python virtualenv
# ──────────────────────────────────────────────────────────────────────────
echo "[1/4] Creating Python virtualenv…"
python3 -m venv "$REPO_DIR/venv"
"$REPO_DIR/venv/bin/pip" install --quiet --upgrade pip
"$REPO_DIR/venv/bin/pip" install --quiet -r "$REPO_DIR/requirements.txt"
echo "      OK"

# ──────────────────────────────────────────────────────────────────────────
# 2. Database / mail / log directories
# ──────────────────────────────────────────────────────────────────────────
echo "[2/4] Creating runtime directories…"
install -d -o "$SERVICE_USER" "$REPO_DIR/db" "$REPO_DIR/mails" "$REPO_DIR/logs"
echo "      OK"

# ──────────────────────────────────────────────────────────────────────────
# 3. systemd units
# ──────────────────────────────────────────────────────────────────────────
echo "[3/4] Installing systemd units…"
for unit in dashboard.service dashboard-pipeline.service dashboard-pipeline.timer; do
    sed \
        -e "s|@REPO_DIR@|$REPO_DIR|g" \
        -e "s|@SERVICE_USER@|$SERVICE_USER|g" \
        "$REPO_DIR/setup/systemd/$unit" \
        > "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --now dashboard.service
systemctl enable --now dashboard-pipeline.timer
echo "      OK"

# ──────────────────────────────────────────────────────────────────────────
# 4. nginx site
# ──────────────────────────────────────────────────────────────────────────
echo "[4/4] Installing nginx site for $NGINX_HOST…"
sed "s|@NGINX_HOST@|$NGINX_HOST|g" \
    "$REPO_DIR/setup/nginx/dashboard.example.com.conf" \
    > "/etc/nginx/sites-available/$NGINX_HOST"
ln -sf "/etc/nginx/sites-available/$NGINX_HOST" "/etc/nginx/sites-enabled/$NGINX_HOST"
nginx -t
systemctl reload nginx
echo "      OK"

echo
echo "=== Smoke test ==="
sleep 2
curl -sS "http://127.0.0.1:8003/api/pipeline/status" | python3 -m json.tool || true

echo
echo "Done."
echo "  - Dashboard is listening on 127.0.0.1:8003"
echo "  - nginx site is enabled for $NGINX_HOST (HTTP only)"
echo "  - Point your DNS at this server, then add HTTPS (e.g. with certbot)."
echo
echo "Next steps:"
echo "  1. systemctl status dashboard"
echo "  2. systemctl list-timers dashboard-pipeline.timer"
echo "  3. Trigger the first import manually:"
echo "       sudo -u $SERVICE_USER $REPO_DIR/venv/bin/python -m scripts.pipeline"
