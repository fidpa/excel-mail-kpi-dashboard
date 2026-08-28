"""
excel-mail-kpi-dashboard — FastAPI server.

Reads db/dashboard.db (read-only) and serves a horizontal day-over-day
comparison view of KPIs that were extracted from Excel attachments earlier
by the nightly pipeline.

Run:
  uvicorn src.app:app --host 127.0.0.1 --port 8003 --no-access-log
"""

import base64
import hashlib
import hmac
import io
import logging
import os
import sqlite3
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import bcrypt
import holidays as _holidays_lib
import pyotp
import qrcode
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

load_dotenv()

log = logging.getLogger("app.auth")

APP_DIR = Path(__file__).resolve().parent.parent
DB_PATH = APP_DIR / "db" / "dashboard.db"

# ─── Auth configuration ────────────────────────────────────────────────────
AUTH_PASSWORD_HASH = os.getenv("DASHBOARD_PASSWORD_HASH", "")
AUTH_SECRET = os.getenv("DASHBOARD_SECRET", "")
TOTP_SECRET = os.getenv("DASHBOARD_TOTP_SECRET", "")
# Optional: hostname that skips 2FA (e.g. an internal-only domain on a trusted LAN).
INTERNAL_HOST = os.getenv("DASHBOARD_INTERNAL_HOST", "")
COOKIE_NAME = "app_auth"
TOTP_COOKIE_NAME = "app_totp"  # Trusted-device cookie (90 days)
TOTP_PENDING_NAME = "app_pending"  # Short-lived: password OK, TOTP outstanding
COOKIE_MAX_AGE = 90 * 24 * 3600  # 90 days
TOTP_PENDING_AGE = 10 * 60  # 10 minutes

# Startup checks
if not AUTH_SECRET or AUTH_SECRET == "changeme":
    raise SystemExit("ERROR: DASHBOARD_SECRET is unset or insecure.")
if not AUTH_PASSWORD_HASH:
    raise SystemExit(
        "ERROR: DASHBOARD_PASSWORD_HASH is unset. "
        "Generate one with: "
        "python -c \"import bcrypt; print(bcrypt.hashpw(b'YOUR_PASSWORD', bcrypt.gensalt()).decode())\""
    )
if TOTP_SECRET:
    try:
        pyotp.TOTP(TOTP_SECRET).now()
    except Exception as e:
        raise SystemExit("ERROR: DASHBOARD_TOTP_SECRET is not a valid base32 secret.") from e

# Paths reachable without authentication
AUTH_SKIP = {"/login", "/totp", "/favicon.ico", "/api/pipeline/status"}

# ─── In-memory rate limiting ──────────────────────────────────────────────
RATE_LIMIT_MAX = 5
RATE_LIMIT_WINDOW = 60
_login_attempts: dict[str, list[float]] = defaultdict(list)


def _is_rate_limited(ip: str) -> bool:
    now = time.time()
    _login_attempts[ip] = [t for t in _login_attempts[ip] if now - t < RATE_LIMIT_WINDOW]
    return len(_login_attempts[ip]) >= RATE_LIMIT_MAX


def _record_failed_attempt(ip: str) -> None:
    _login_attempts[ip].append(time.time())


def _clear_attempts(ip: str) -> None:
    _login_attempts.pop(ip, None)


# ─── TOTP replay protection ───────────────────────────────────────────────
_totp_used_lock = threading.Lock()
_totp_used_codes: dict[str, float] = {}  # code → timestamp


def _is_totp_replayed(code: str) -> bool:
    """Return True if this code has been used within the last 90 seconds."""
    now = time.time()
    with _totp_used_lock:
        expired = [c for c, ts in _totp_used_codes.items() if now - ts > 90]
        for c in expired:
            del _totp_used_codes[c]
        return code in _totp_used_codes


def _mark_totp_used(code: str) -> None:
    with _totp_used_lock:
        _totp_used_codes[code] = time.time()


# ─── Signed-token helpers ─────────────────────────────────────────────────
def _make_signed_token(namespace: str) -> str:
    """Build an HMAC-signed token with a namespace suffix."""
    ts = str(int(time.time()))
    key = (AUTH_SECRET + namespace).encode()
    sig = hmac.new(key, ts.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{ts}.{sig}".encode()).decode()


def _verify_signed_token(token: str, namespace: str, max_age: int) -> bool:
    """Verify signature and age of a signed token."""
    try:
        raw = base64.urlsafe_b64decode(token.encode()).decode()
        ts_str, sig = raw.split(".", 1)
        if time.time() - int(ts_str) > max_age:
            return False
        key = (AUTH_SECRET + namespace).encode()
        expected = hmac.new(key, ts_str.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)
    except Exception:
        return False


def _make_token() -> str:
    return _make_signed_token("")


def _verify_token(token: str) -> bool:
    return _verify_signed_token(token, "", COOKIE_MAX_AGE)


def _make_totp_device_token() -> str:
    return _make_signed_token(":td")


def _verify_totp_device_token(token: str) -> bool:
    return _verify_signed_token(token, ":td", COOKIE_MAX_AGE)


def _make_pending_token() -> str:
    return _make_signed_token(":pd")


def _verify_pending_token(token: str) -> bool:
    return _verify_signed_token(token, ":pd", TOTP_PENDING_AGE)


def _make_qr_png_b64(data: str) -> str:
    """Render a QR code as a base64-encoded PNG."""
    img = qrcode.make(data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


# ─── Auth middleware ───────────────────────────────────────────────────────
class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path in AUTH_SKIP or path.startswith("/static/"):
            return await call_next(request)

        token = request.cookies.get(COOKIE_NAME)
        if token and _verify_token(token):
            return await call_next(request)

        if path.startswith("/api/"):
            return JSONResponse({"detail": "Not authenticated"}, status_code=401)
        return RedirectResponse(url="/login", status_code=302)


# ─── Security-headers middleware ───────────────────────────────────────────
class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com; "
            "img-src 'self' data:; "
            "script-src 'self' 'unsafe-inline'"
        )
        return response


# ─── App ───────────────────────────────────────────────────────────────────
app = FastAPI(title="excel-mail-kpi-dashboard", docs_url=None, redoc_url=None)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(AuthMiddleware)

app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))

# All metric columns served by the API. Names are deliberately abstract — see
# docs/how-to/customize-kpi-mapping.md for how to map them to your reports.
COLUMNS = [
    "report_date",
    # Group A — Input stage
    "metric_a1",
    "metric_a2",
    # Group B — Processing stage 1
    "metric_b1",
    "metric_b2",
    "metric_b3",
    # Group C — Processing stage 2
    "metric_c1",
    "metric_c2",
    "metric_c3",
    "metric_c4",
    # Group D — Output (monetary)
    "metric_d1",
    "metric_d2",
    "metric_d3",
    # Group E — Deadlines
    "metric_e1",
    "metric_e2",
    "metric_e3",
    "import_errors",
]


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def row_to_dict(row: sqlite3.Row) -> dict:
    keys = row.keys()
    return {c: row[c] for c in COLUMNS if c in keys}


# ─── Login ─────────────────────────────────────────────────────────────────
@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, error: str | None = None):
    return templates.TemplateResponse("login.html", {"request": request, "error": error})


@app.post("/login")
async def login_submit(request: Request):
    client_ip = request.client.host if request.client else "unknown"

    if _is_rate_limited(client_ip):
        log.warning("Rate limit hit for %s", client_ip)
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Too many attempts. Please wait a moment."},
            status_code=429,
        )

    form = await request.form()
    password = form.get("password", "")

    if password and bcrypt.checkpw(password.encode(), AUTH_PASSWORD_HASH.encode()):
        _clear_attempts(client_ip)

        # If 2FA is configured, require it unless the request comes from INTERNAL_HOST.
        request_host = request.headers.get("host", "").split(":")[0]
        totp_required = TOTP_SECRET and (not INTERNAL_HOST or request_host != INTERNAL_HOST)
        if totp_required:
            totp_cookie = request.cookies.get(TOTP_COOKIE_NAME)
            if not (totp_cookie and _verify_totp_device_token(totp_cookie)):
                response = RedirectResponse(url="/totp", status_code=302)
                response.set_cookie(
                    key=TOTP_PENDING_NAME,
                    value=_make_pending_token(),
                    max_age=TOTP_PENDING_AGE,
                    httponly=True,
                    samesite="lax",
                    secure=True,
                )
                return response

        log.info("Login succeeded from %s", client_ip)
        response = RedirectResponse(url="/", status_code=302)
        response.set_cookie(
            key=COOKIE_NAME,
            value=_make_token(),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=True,
        )
        return response

    _record_failed_attempt(client_ip)
    log.warning("Failed login attempt from %s", client_ip)
    return templates.TemplateResponse(
        "login.html",
        {"request": request, "error": "Wrong password."},
        status_code=401,
    )


# ─── TOTP verification ─────────────────────────────────────────────────────
@app.get("/totp", response_class=HTMLResponse)
async def totp_page(request: Request):
    pending = request.cookies.get(TOTP_PENDING_NAME)
    if not pending or not _verify_pending_token(pending):
        return RedirectResponse(url="/login?error=session_expired", status_code=302)
    return templates.TemplateResponse("totp.html", {"request": request, "error": None})


@app.post("/totp")
async def totp_submit(request: Request):
    client_ip = request.client.host if request.client else "unknown"

    pending = request.cookies.get(TOTP_PENDING_NAME)
    if not pending or not _verify_pending_token(pending):
        return RedirectResponse(url="/login?error=session_expired", status_code=302)

    if _is_rate_limited(client_ip):
        log.warning("TOTP rate limit hit for %s", client_ip)
        return templates.TemplateResponse(
            "totp.html",
            {"request": request, "error": "Too many attempts. Please wait a moment."},
            status_code=429,
        )

    form = await request.form()
    code = str(form.get("code", "")).strip()

    if _is_totp_replayed(code):
        log.warning("TOTP replay attempt from %s", client_ip)
        _record_failed_attempt(client_ip)
        return templates.TemplateResponse(
            "totp.html",
            {"request": request, "error": "Code already used. Please enter a fresh code."},
            status_code=401,
        )

    if pyotp.TOTP(TOTP_SECRET).verify(code, valid_window=1):
        _mark_totp_used(code)
        log.info("TOTP succeeded from %s", client_ip)
        response = RedirectResponse(url="/", status_code=302)
        response.delete_cookie(TOTP_PENDING_NAME)
        response.set_cookie(
            key=COOKIE_NAME,
            value=_make_token(),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=True,
        )
        response.set_cookie(
            key=TOTP_COOKIE_NAME,
            value=_make_totp_device_token(),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=True,
        )
        return response

    _record_failed_attempt(client_ip)
    log.warning("Wrong TOTP code from %s", client_ip)
    return templates.TemplateResponse(
        "totp.html",
        {"request": request, "error": "Wrong code. Please try again."},
        status_code=401,
    )


# ─── TOTP setup (one-time, reachable after login if TOTP is configured) ───
@app.get("/totp/setup", response_class=HTMLResponse)
async def totp_setup(request: Request):
    if not TOTP_SECRET:
        raise HTTPException(status_code=404, detail="2FA not configured")
    totp = pyotp.TOTP(TOTP_SECRET)
    uri = totp.provisioning_uri(name="excel-mail-kpi-dashboard", issuer_name="Dashboard")
    qr_b64 = _make_qr_png_b64(uri)
    return templates.TemplateResponse(
        "totp_setup.html",
        {"request": request, "qr_b64": qr_b64, "secret": TOTP_SECRET},
    )


# ─── Logout ────────────────────────────────────────────────────────────────
@app.get("/logout")
async def logout():
    response = RedirectResponse(url="/login", status_code=302)
    response.delete_cookie(COOKIE_NAME)
    # The trusted-device TOTP cookie is intentionally kept (valid for 90 days).
    return response


# ─── Dashboard ─────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/api/metrics")
async def get_metrics(
    limit: int = Query(default=30, ge=1, le=365),
    from_date: str | None = Query(default=None, alias="from"),
):
    """Return all days, newest first."""
    conn = get_db()
    try:
        if from_date:
            rows = conn.execute(
                "SELECT * FROM daily_metrics "
                "WHERE report_date >= ? "
                "AND strftime('%w', report_date) NOT IN ('0', '6') "
                "ORDER BY report_date DESC LIMIT ?",
                (from_date, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM daily_metrics "
                "WHERE strftime('%w', report_date) NOT IN ('0', '6') "
                "ORDER BY report_date DESC LIMIT ?",
                (limit,),
            ).fetchall()
    except sqlite3.OperationalError as e:
        raise HTTPException(status_code=503, detail=f"DB unavailable: {e}") from e
    finally:
        conn.close()

    return [row_to_dict(r) for r in rows]


@app.get("/api/metrics/{date}")
async def get_metric_day(date: str):
    """Return a single day."""
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM daily_metrics WHERE report_date = ?", (date,)).fetchone()
    except sqlite3.OperationalError as e:
        raise HTTPException(status_code=503, detail=f"DB unavailable: {e}") from e
    finally:
        conn.close()

    if not row:
        raise HTTPException(status_code=404, detail=f"No entry for {date}")
    return row_to_dict(row)


# ─── Pipeline status ───────────────────────────────────────────────────────
# Fields expected from the "primary" report (Report A — see docs/reference/xls-structure.md)
_REPORT_PRIMARY_FIELDS = [
    "metric_a1",
    "metric_a2",
    "metric_b1",
    "metric_b2",
    "metric_b3",
    "metric_c1",
    "metric_c2",
    "metric_c3",
    "metric_c4",
    "metric_d1",
    "metric_d2",
    "metric_d3",
]
# Fields expected from the "secondary" report (Report B — deadlines).
_REPORT_SECONDARY_FIELDS = ["metric_e1", "metric_e2", "metric_e3"]

# Workdays follow the German public-holiday calendar by default. Override via env.
HOLIDAY_COUNTRY = os.getenv("HOLIDAY_COUNTRY", "DE")
HOLIDAY_SUBDIV = os.getenv("HOLIDAY_SUBDIV", "")


def _is_workday(d: date) -> bool:
    if d.weekday() >= 5:
        return False
    try:
        kwargs = {"years": d.year}
        if HOLIDAY_SUBDIV:
            kwargs["subdiv"] = HOLIDAY_SUBDIV
        cal = _holidays_lib.country_holidays(HOLIDAY_COUNTRY, **kwargs)
        return d not in cal
    except Exception:
        return True


# The nightly run fires daily; older than this many hours means at least one
# full run was skipped (broken cron, venv, or server).
PIPELINE_STALE_HOURS = int(os.getenv("PIPELINE_STALE_HOURS", "26"))


def _is_pipeline_stale(last_run: dict | None) -> bool:
    """True if the last pipeline run is missing or older than PIPELINE_STALE_HOURS."""
    if not last_run or not last_run.get("run_timestamp"):
        return True
    try:
        last_ts = datetime.fromisoformat(last_run["run_timestamp"])
    except ValueError:
        return True
    if last_ts.tzinfo is None:
        # Rows written before 0.3.1 carry naive UTC; the pipeline now writes an
        # offset. Reading both is what keeps an existing database working.
        last_ts = last_ts.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - last_ts > timedelta(hours=PIPELINE_STALE_HOURS)


@app.get("/api/pipeline/status")
async def get_pipeline_status():
    """Pipeline status: data completeness for today + last pipeline run."""
    today = date.today()
    is_workday = _is_workday(today)
    today_str = today.isoformat()
    conn = get_db()
    try:
        metrics = conn.execute(
            "SELECT * FROM daily_metrics WHERE report_date = ?", (today_str,)
        ).fetchone()

        if not is_workday:
            data_status = "not_workday"
            missing: list[str] = []
        elif metrics:
            missing = [
                f for f in _REPORT_PRIMARY_FIELDS + _REPORT_SECONDARY_FIELDS if metrics[f] is None
            ]
            data_status = "complete" if not missing else "incomplete"
        else:
            missing = _REPORT_PRIMARY_FIELDS + _REPORT_SECONDARY_FIELDS
            data_status = "missing"

        last_run = None
        try:
            row = conn.execute(
                "SELECT * FROM pipeline_status ORDER BY run_timestamp DESC LIMIT 1"
            ).fetchone()
            if row:
                last_run = dict(row)
        except sqlite3.OperationalError:
            pass  # pipeline_status table does not exist yet

    except sqlite3.OperationalError as e:
        raise HTTPException(status_code=503, detail=f"DB unavailable: {e}") from e
    finally:
        conn.close()

    return {
        "today": today_str,
        "is_workday": is_workday,
        "data_status": data_status,
        "missing_fields": missing,
        "last_pipeline_run": last_run,
        "pipeline_stale": _is_pipeline_stale(last_run),
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("src.app:app", host="127.0.0.1", port=8003, reload=False)
