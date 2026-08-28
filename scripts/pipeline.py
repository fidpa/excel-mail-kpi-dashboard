"""
excel-mail-kpi-dashboard — pipeline orchestrator.

Coordinates the nightly run (mail backup + metric extraction + retries) and
a daytime repair run that fixes incomplete rows for the last 3 workdays.

Usage:
  python -m scripts.pipeline                Nightly run (backup + extract + retry)
  python -m scripts.pipeline --repair       Repair run: check the last 3 workdays
  python -m scripts.pipeline --dry-run      Test run without DB writes
  python -m scripts.pipeline --no-retry     Run once, never retry
"""

import argparse
import fcntl
import logging
import os
import sqlite3
import subprocess
import sys
import time
from datetime import date as _date_cls
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import holidays as _holidays_lib

# ─── Paths ─────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PYTHON = BASE_DIR / "venv" / "bin" / "python3"
PIPELINE_PYTHON = Path(os.environ.get("PIPELINE_PYTHON", str(DEFAULT_PYTHON)))
if not PIPELINE_PYTHON.exists():
    PIPELINE_PYTHON = Path(sys.executable)
BACKUP_SCRIPT = BASE_DIR / "scripts" / "fetch_emails_ews.py"
EXTRACT_SCRIPT = BASE_DIR / "scripts" / "extract_metrics.py"
DB_PATH = BASE_DIR / "db" / "dashboard.db"
LOG_PATH = BASE_DIR / "logs" / "pipeline.log"
LOCK_FILE = Path("/tmp/excel-mail-kpi-dashboard.lock")

# ─── Mail-folder names (configurable) ──────────────────────────────────────
# These are the *Exchange folder names* that fetch_emails_ews.py is asked to sync.
PRIMARY_FOLDER = os.environ.get("MAIL_FOLDER_PRIMARY", "Primary-Reports")
SECONDARY_FOLDER = os.environ.get("MAIL_FOLDER_SECONDARY", "Deadline-Reports")
EXTRA_FOLDERS = [f.strip() for f in os.environ.get("MAIL_FOLDER_EXTRA", "").split(",") if f.strip()]

# ─── Completeness fields ───────────────────────────────────────────────────
PRIMARY_FIELDS = [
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
SECONDARY_FIELDS = ["metric_e1", "metric_e2", "metric_e3"]

# ─── Retry parameters ──────────────────────────────────────────────────────
MAX_RETRIES = int(os.environ.get("PIPELINE_MAX_RETRIES", "3"))
RETRY_DELAY_MINUTES = int(os.environ.get("PIPELINE_RETRY_DELAY_MINUTES", "30"))

# ─── Workday calendar ──────────────────────────────────────────────────────
HOLIDAY_COUNTRY = os.environ.get("HOLIDAY_COUNTRY", "DE")
HOLIDAY_SUBDIV = os.environ.get("HOLIDAY_SUBDIV", "")


def _holiday_set(year: int):
    kwargs = {"years": year}
    if HOLIDAY_SUBDIV:
        kwargs["subdiv"] = HOLIDAY_SUBDIV
    try:
        return _holidays_lib.country_holidays(HOLIDAY_COUNTRY, **kwargs)
    except Exception:
        return set()


def _is_workday(d: _date_cls) -> bool:
    return d.weekday() < 5 and d not in _holiday_set(d.year)


# ─── Logging ───────────────────────────────────────────────────────────────
def setup_logging() -> logging.Logger:
    logger = logging.getLogger("pipeline")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=3)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        # Console handler only for interactive (TTY) invocation: under cron,
        # ">> pipeline.log" already redirects stdout into the same file as the
        # RotatingFileHandler — otherwise every line would appear twice.
        if sys.stdout.isatty():
            console_handler = logging.StreamHandler(sys.stdout)
            console_handler.setFormatter(formatter)
            logger.addHandler(console_handler)
    return logger


logger = setup_logging()


# ─── Database helpers ──────────────────────────────────────────────────────
def _ensure_pipeline_status_table() -> None:
    """Create the pipeline_status table in dashboard.db if missing."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS pipeline_status (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                run_date        TEXT NOT NULL,
                run_timestamp   TEXT NOT NULL,
                status          TEXT NOT NULL,
                primary_ok      INTEGER NOT NULL,
                secondary_ok    INTEGER NOT NULL,
                retries_used    INTEGER DEFAULT 0,
                missing_fields  TEXT,
                error_message   TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_ps_date ON pipeline_status(run_date);
        """)
        conn.commit()
    finally:
        conn.close()


def check_completeness(date_str: str) -> dict:
    """Check a DB row for completeness. Returns ``{complete, primary_ok, secondary_ok, missing}``."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT * FROM daily_metrics WHERE report_date = ?", (date_str,)
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return {
            "complete": False,
            "primary_ok": False,
            "secondary_ok": False,
            "missing": ["no row"],
        }

    missing = [f for f in PRIMARY_FIELDS + SECONDARY_FIELDS if row[f] is None]
    return {
        "complete": len(missing) == 0,
        "primary_ok": all(row[f] is not None for f in PRIMARY_FIELDS),
        "secondary_ok": all(row[f] is not None for f in SECONDARY_FIELDS),
        "missing": missing,
    }


def update_pipeline_status(
    run_date: str,
    status: str,
    primary_ok: bool,
    secondary_ok: bool,
    retries_used: int = 0,
    missing_fields: list | None = None,
    error_message: str | None = None,
) -> None:
    """Persist a pipeline-run result into the pipeline_status table."""
    _ensure_pipeline_status_table()
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(
            """INSERT INTO pipeline_status
               (run_date, run_timestamp, status, primary_ok, secondary_ok,
                retries_used, missing_fields, error_message)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_date,
                datetime.now(timezone.utc).isoformat(),
                status,
                int(primary_ok),
                int(secondary_ok),
                retries_used,
                ",".join(missing_fields) if missing_fields else None,
                error_message,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def send_notification(message: str) -> None:
    """
    Emit a pipeline notification.

    If ``PIPELINE_ALERT_COMMAND`` is set, the message is passed to that shell
    command on stdin (e.g. ``mail -s "Pipeline incomplete" admin@example.com``).
    Otherwise, the message is only logged.
    """
    logger.warning("Pipeline notification: %s", message)

    cmd = os.environ.get("PIPELINE_ALERT_COMMAND", "").strip()
    if not cmd:
        return

    try:
        result = subprocess.run(
            ["bash", "-c", cmd],
            input=message,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            logger.info("Alert command executed successfully")
        else:
            logger.warning(
                "Alert command failed (code %d): %s",
                result.returncode,
                result.stderr.strip(),
            )
    except subprocess.TimeoutExpired:
        logger.warning("Alert command timed out")
    except Exception as e:
        logger.warning("Alert command error: %s", e)


# ─── Script invocations ────────────────────────────────────────────────────
def run_backup(folder: str, dry_run: bool = False) -> bool:
    """Run fetch_emails_ews.py for a single folder. Returns True on exit code 0."""
    cmd = [str(PIPELINE_PYTHON), str(BACKUP_SCRIPT), "--folder", folder]
    if dry_run:
        cmd.append("--dry-run")
    logger.info("Backup starting: %s", folder)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if result.returncode == 0:
            logger.info("Backup OK: %s", folder)
            return True
        logger.warning("Backup failed (%s): %s", folder, result.stderr.strip())
        return False
    except subprocess.TimeoutExpired:
        logger.error("Backup timeout: %s", folder)
        return False
    except Exception as e:
        logger.error("Backup error (%s): %s", folder, e)
        return False


def run_extract(date_str: str | None = None, force: bool = False, dry_run: bool = False) -> bool:
    """Run extract_metrics.py. Returns True if it exited cleanly."""
    cmd = [str(PIPELINE_PYTHON), str(EXTRACT_SCRIPT)]
    if date_str:
        cmd.extend(["--date", date_str])
    if force:
        cmd.append("--force")
    if dry_run:
        cmd.append("--dry-run")
    label = " (--force)" if force else ""
    if date_str:
        label += f" for {date_str}"
    logger.info("Extract starting%s", label)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        output = result.stdout.strip()
        if output:
            for line in output.splitlines():
                logger.info("  extract: %s", line)
        if result.returncode != 0:
            logger.warning("Extract exited with code %d", result.returncode)
            return False
        return True
    except subprocess.TimeoutExpired:
        logger.error("Extract timeout")
        return False
    except Exception as e:
        logger.error("Extract error: %s", e)
        return False


# ─── Core logic ────────────────────────────────────────────────────────────
def retry_loop(date_str: str, dry_run: bool = False) -> tuple[bool, int]:
    """Retry up to MAX_RETRIES times, pausing RETRY_DELAY_MINUTES between attempts."""
    status = {"missing": []}
    for attempt in range(1, MAX_RETRIES + 1):
        logger.info(
            "Retry %d/%d — waiting %d minutes...",
            attempt,
            MAX_RETRIES,
            RETRY_DELAY_MINUTES,
        )
        if not dry_run:
            time.sleep(RETRY_DELAY_MINUTES * 60)

        status = check_completeness(date_str)
        if not status["primary_ok"]:
            run_backup(PRIMARY_FOLDER, dry_run=dry_run)
        if not status["secondary_ok"]:
            run_backup(SECONDARY_FOLDER, dry_run=dry_run)

        run_extract(date_str=date_str, force=True, dry_run=dry_run)

        status = check_completeness(date_str)
        if status["complete"]:
            logger.info("Data complete after retry %d", attempt)
            return True, attempt

    logger.warning("Data still incomplete after %d retries: %s", MAX_RETRIES, status["missing"])
    return False, MAX_RETRIES


def run_nightly(dry_run: bool = False, no_retry: bool = False) -> None:
    """Normal nightly run: backup all folders + extract + retry if needed."""
    today = _date_cls.today().isoformat()
    logger.info("=== Pipeline nightly run %s ===", today)

    is_workday = _is_workday(_date_cls.today())

    run_backup(PRIMARY_FOLDER, dry_run=dry_run)
    run_backup(SECONDARY_FOLDER, dry_run=dry_run)
    for extra in EXTRA_FOLDERS:
        run_backup(extra, dry_run=dry_run)

    run_extract(dry_run=dry_run)

    status = check_completeness(today)
    logger.info(
        "Completeness: %s (P=%s S=%s)",
        "OK" if status["complete"] else "INCOMPLETE",
        "+" if status["primary_ok"] else "-",
        "+" if status["secondary_ok"] else "-",
    )

    retries_used = 0

    if not status["complete"] and is_workday and not no_retry:
        logger.info("Starting retry loop...")
        complete, retries_used = retry_loop(today, dry_run=dry_run)
        status = check_completeness(today)

        if not complete:
            msg = (
                f"Pipeline {today}: data still incomplete after {MAX_RETRIES} retries. "
                f"Missing fields: {', '.join(status['missing'])}"
            )
            if not dry_run:
                send_notification(msg)
            update_pipeline_status(
                run_date=today,
                status="incomplete",
                primary_ok=status["primary_ok"],
                secondary_ok=status["secondary_ok"],
                retries_used=retries_used,
                missing_fields=status["missing"],
            )
            logger.warning("Pipeline finished with incomplete data.")
            return

    if not dry_run:
        if status["complete"]:
            final_status = "ok"
        elif is_workday:
            final_status = "incomplete"
        else:
            # Weekend/holiday: missing mails are expected, not a failure state
            final_status = "not_workday"
        update_pipeline_status(
            run_date=today,
            status=final_status,
            primary_ok=status["primary_ok"],
            secondary_ok=status["secondary_ok"],
            retries_used=retries_used,
            missing_fields=status["missing"] if not status["complete"] else None,
        )

    logger.info("Pipeline finished: %s", "OK" if status["complete"] else "INCOMPLETE")


def _get_last_workdays(n: int) -> list[str]:
    """Return the last ``n`` workdays (Mon–Fri minus public holidays) as ISO strings."""
    result: list[str] = []
    d = _date_cls.today()
    while len(result) < n:
        d -= timedelta(days=1)
        if _is_workday(d):
            result.append(d.isoformat())
    return result


def run_repair(dry_run: bool = False) -> None:
    """Repair run: check the last 3 workdays for incomplete rows and re-fetch them."""
    logger.info("=== Pipeline repair run ===")
    workdays = _get_last_workdays(3)

    for day in workdays:
        status = check_completeness(day)
        if status["complete"]:
            logger.info("%s: complete — skipped", day)
            continue

        logger.info("%s: incomplete (%s) — repairing...", day, status["missing"])

        if not status["primary_ok"]:
            run_backup(PRIMARY_FOLDER, dry_run=dry_run)
        if not status["secondary_ok"]:
            run_backup(SECONDARY_FOLDER, dry_run=dry_run)

        run_extract(date_str=day, force=True, dry_run=dry_run)

        status_after = check_completeness(day)
        if status_after["complete"]:
            logger.info("%s: repaired", day)
            if not dry_run:
                update_pipeline_status(
                    run_date=day,
                    status="ok",
                    primary_ok=True,
                    secondary_ok=True,
                    retries_used=0,
                )
        else:
            logger.warning(
                "%s: repair failed, still missing: %s",
                day,
                status_after["missing"],
            )
            if not dry_run:
                update_pipeline_status(
                    run_date=day,
                    status="incomplete",
                    primary_ok=status_after["primary_ok"],
                    secondary_ok=status_after["secondary_ok"],
                    missing_fields=status_after["missing"],
                )
                # Only alert for today: the repair run is the last chance before
                # the workday starts; older days were already reported by their
                # own nightly run.
                if day == _date_cls.today().isoformat():
                    send_notification(
                        f"Repair run {day}: data still incomplete. "
                        f"Missing fields: {', '.join(status_after['missing'])}"
                    )

    logger.info("Repair run finished.")


# ─── File lock ─────────────────────────────────────────────────────────────
class PipelineLock:
    """Prevent parallel pipeline runs via an exclusive file lock."""

    def __init__(self) -> None:
        self._fp = None

    def __enter__(self):
        self._fp = open(LOCK_FILE, "w")
        try:
            fcntl.flock(self._fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._fp.close()
            logger.error("Pipeline is already running (lock: %s) — aborting.", LOCK_FILE)
            sys.exit(1)
        return self

    def __exit__(self, *_):
        if self._fp:
            fcntl.flock(self._fp, fcntl.LOCK_UN)
            self._fp.close()


# ─── Entry point ───────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(description="excel-mail-kpi-dashboard — pipeline orchestrator")
    parser.add_argument(
        "--repair",
        action="store_true",
        help="Repair run: check the last 3 workdays for incomplete rows",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Test run without DB writes",
    )
    parser.add_argument(
        "--no-retry",
        action="store_true",
        help="Do not retry when data is incomplete",
    )
    args = parser.parse_args()

    if args.dry_run:
        logger.info("*** DRY-RUN mode — no DB writes ***")

    with PipelineLock():
        try:
            _ensure_pipeline_status_table()
            if args.repair:
                run_repair(dry_run=args.dry_run)
            else:
                run_nightly(dry_run=args.dry_run, no_retry=args.no_retry)
        except Exception as e:
            # Last line of defence: make a crash visible (status + alert)
            # instead of dying silently in the cron log.
            logger.exception("Pipeline crash: %s", e)
            if not args.dry_run:
                try:
                    update_pipeline_status(
                        run_date=_date_cls.today().isoformat(),
                        status="error",
                        primary_ok=False,
                        secondary_ok=False,
                        error_message=f"{type(e).__name__}: {e}",
                    )
                except Exception:
                    logger.exception("Failed to write pipeline_status after crash")
                send_notification(
                    f"Pipeline crash {_date_cls.today().isoformat()}: {type(e).__name__}: {e}"
                )
            sys.exit(1)


if __name__ == "__main__":
    main()
