#!/usr/bin/env python3
"""
excel-mail-kpi-dashboard — extract metrics from email attachments.

Reads ``.eml`` files from the local backup directory (produced by
``fetch_emails_ews.py``), extracts KPI values from the XLS attachment of the
"primary" report and the body text of the "secondary" report, and writes the
results into ``db/dashboard.db`` (SQLite).

The KPI field names (``metric_a1`` … ``metric_e3``) are deliberately abstract
— see ``docs/how-to/customize-kpi-mapping.md`` for how to adapt the field
mapping, the XLS cell coordinates, and the body-text regexes to your own
reports.

Usage:
  python3 -m scripts.extract_metrics                      # import all new days
  python3 -m scripts.extract_metrics --dry-run            # show what would be imported
  python3 -m scripts.extract_metrics --date 2026-03-19    # import a single day
  python3 -m scripts.extract_metrics --force              # re-import existing days
"""

import argparse
import email
import email.message
import os
import re
import sqlite3
import sys
from datetime import date as _date_cls
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path

import xlrd

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

# ---------------------------------------------------------------------------
# Paths and configuration — all overridable via environment variables
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).parent
MAILS_DIR = Path(os.environ.get("MAILS_DIR", SCRIPT_DIR.parent / "mails"))
DB_PATH = Path(os.environ.get("DB_PATH", SCRIPT_DIR.parent / "db" / "dashboard.db"))
CSV_PATH = Path(os.environ.get("CSV_PATH", SCRIPT_DIR.parent / "db" / "datenbasis.csv"))

# Mail-filename patterns. Files are matched by substring (case-insensitive).
MAIL_PATTERN_PRIMARY = os.environ.get("MAIL_PATTERN_PRIMARY", "Primary-Report")
MAIL_PATTERN_SECONDARY = os.environ.get("MAIL_PATTERN_SECONDARY", "Deadline-Report")

# XLS sheet names used inside the primary-report attachment.
XLS_SHEET_SUMMARY = os.environ.get("XLS_SHEET_SUMMARY", "Summary")
XLS_SHEET_DAILY = os.environ.get("XLS_SHEET_DAILY", "DailyLog")

# ---------------------------------------------------------------------------
# Database schema
# ---------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_metrics (
    report_date     TEXT PRIMARY KEY,
    metric_a1       INTEGER,
    metric_a2       INTEGER,
    metric_b1       INTEGER,
    metric_b2       INTEGER,
    metric_b3       INTEGER,
    metric_c1       INTEGER,
    metric_c2       INTEGER,
    metric_c3       INTEGER,
    metric_c4       INTEGER,
    metric_d1       REAL,
    metric_d2       REAL,
    metric_d3       INTEGER,
    metric_e1       INTEGER,
    metric_e2       INTEGER,
    metric_e3       INTEGER,
    import_errors   TEXT
);
"""

COLUMNS = [
    "report_date",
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
    "metric_e1",
    "metric_e2",
    "metric_e3",
    "import_errors",
]


def open_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    # WAL: pipeline writes no longer block dashboard reads ("database is
    # locked"). The mode is persisted in the DB file once set.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(SCHEMA)
    conn.commit()
    return conn


def already_imported(conn: sqlite3.Connection, report_date: str) -> bool:
    cur = conn.execute("SELECT 1 FROM daily_metrics WHERE report_date = ?", (report_date,))
    return cur.fetchone() is not None


# ---------------------------------------------------------------------------
# Mail file discovery
# ---------------------------------------------------------------------------
def find_email_files(mails_dir: Path, pattern: str) -> dict[str, Path]:
    """
    Recursively find ``*.eml`` files whose name contains ``pattern`` (case-insensitive).

    Returns ``{YYYY-MM-DD: path}``. If multiple files exist for the same day,
    the canonical one wins (no ``_1``/``_2`` suffix), so re-runs of a full sync
    do not displace the originals.
    """
    date_re = re.compile(r"(\d{4}-\d{2}-\d{2})")
    suffix_re = re.compile(r"_(\d+)\.eml$", re.IGNORECASE)
    result: dict[str, Path] = {}
    for path in mails_dir.rglob("*.eml"):
        if pattern.lower() not in path.name.lower():
            continue
        m = date_re.search(path.name)
        if not m:
            continue
        d = m.group(1)
        if d not in result:
            result[d] = path
        else:
            existing_m = suffix_re.search(result[d].name)
            new_m = suffix_re.search(path.name)
            existing_num = int(existing_m.group(1)) if existing_m else 0
            new_num = int(new_m.group(1)) if new_m else 0
            if new_num < existing_num:
                result[d] = path
    return result


def extract_generated_at_date(path: Path) -> str | None:
    """
    Read the report date from the ``generated_at`` cell of the primary report's
    XLS attachment. Used to correct the date when a mail arrived after
    midnight and the filename reflects the previous day.
    """
    try:
        msg = parse_eml(path)
        xls_data = extract_xls_attachment(msg)
        if not xls_data:
            return None
        wb = xlrd.open_workbook(file_contents=xls_data)
        generated_at = extract_generated_at(wb)
        if not generated_at:
            return None
        # Example timestamp: "26.03.2026, 00:10" → "2026-03-26"
        m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})", generated_at)
        if m:
            return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
        return None
    except Exception:
        return None


def find_all_pairs(mails_dir: Path) -> dict[str, dict[str, Path | None]]:
    """
    Return ``{YYYY-MM-DD: {'primary': Path|None, 'secondary': Path|None}}``.

    Date-mismatch correction: if the primary-report email is generated after
    midnight (``generated_at`` = day D) but the filename carries day D-1, the
    whole pair is re-keyed onto day D.
    """
    primary_files = find_email_files(mails_dir, MAIL_PATTERN_PRIMARY)
    secondary_files = find_email_files(mails_dir, MAIL_PATTERN_SECONDARY)

    all_dates = sorted(set(primary_files) | set(secondary_files))
    pairs: dict[str, dict[str, Path | None]] = {
        d: {
            "primary": primary_files.get(d),
            "secondary": secondary_files.get(d),
        }
        for d in all_dates
    }

    # Mismatch check is expensive (opens each XLS) — limit to the last 3 days.
    recent_cutoff = (_date_cls.today() - timedelta(days=3)).isoformat()
    for filename_date in list(pairs.keys()):
        if filename_date < recent_cutoff:
            continue
        pair = pairs[filename_date]
        if not pair["primary"]:
            continue
        generated_date = extract_generated_at_date(pair["primary"])
        if not generated_date or generated_date == filename_date:
            continue
        if generated_date not in pairs:
            pairs[generated_date] = {"primary": None, "secondary": None}
        pairs[generated_date]["primary"] = pair["primary"]
        pair["primary"] = None
        if pair["secondary"] and not pairs[generated_date]["secondary"]:
            pairs[generated_date]["secondary"] = pair["secondary"]
            pair["secondary"] = None
        if not pair["primary"] and not pair["secondary"]:
            del pairs[filename_date]

    return pairs


# ---------------------------------------------------------------------------
# Email-parsing helpers
# ---------------------------------------------------------------------------
def parse_eml(path: Path) -> email.message.Message:
    with open(path, "rb") as f:
        return email.message_from_bytes(f.read())


def extract_body_text(msg: email.message.Message) -> str:
    """Extract readable text from the email body. Prefer HTML→text over text/plain."""
    html_body = None
    plain_body = None

    for part in msg.walk():
        ct = part.get_content_type()
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        text = payload.decode("utf-8", errors="replace")
        if ct == "text/html" and html_body is None:
            html_body = _html_to_text(text)
        elif ct == "text/plain" and plain_body is None:
            plain_body = text

    return html_body or plain_body or ""


def _html_to_text(html: str) -> str:
    class _TextExtractor(HTMLParser):
        def __init__(self):
            super().__init__()
            self._parts: list[str] = []

        def handle_data(self, data: str):
            stripped = data.strip()
            if stripped:
                self._parts.append(stripped)

        def get_text(self) -> str:
            return " ".join(self._parts)

    parser = _TextExtractor()
    parser.feed(html)
    return parser.get_text()


def extract_xls_attachment(msg: email.message.Message) -> bytes | None:
    for part in msg.walk():
        filename = part.get_filename() or ""
        if filename.lower().endswith(".xls") or filename.lower().endswith(".xlsx"):
            return part.get_payload(decode=True)
    return None


# ---------------------------------------------------------------------------
# Number parsing
# ---------------------------------------------------------------------------
def regex_int(text: str, pattern: str) -> int | None:
    """Extract an integer via regex. Tolerates thousands separators ``.`` and ``,``."""
    m = re.search(pattern, text, re.IGNORECASE)
    if not m:
        return None
    raw = m.group(1).replace(".", "").replace(",", "")
    try:
        return int(raw)
    except ValueError:
        return None


def safe_int(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (ValueError, TypeError):
        return None


def safe_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# XLS cell access — Summary sheet (column 7, fixed)
# ---------------------------------------------------------------------------
def summary_cell_int(wb: xlrd.Book, row: int) -> int | None:
    """Read ``Summary`` sheet, given 0-indexed row, column 7."""
    try:
        ws = wb.sheet_by_name(XLS_SHEET_SUMMARY)
        return safe_int(ws.cell_value(row, 7))
    except Exception:
        return None


def summary_cell_float(wb: xlrd.Book, row: int) -> float | None:
    try:
        ws = wb.sheet_by_name(XLS_SHEET_SUMMARY)
        return safe_float(ws.cell_value(row, 7))
    except Exception:
        return None


def daily_log_values(wb: xlrd.Book) -> list[int]:
    """
    Return all integer values from the "amount" column (index 4) of the
    ``DailyLog`` sheet, in chronological order. Rows without a date in
    column 1 (e.g. a totals row) are skipped.
    """
    try:
        ws = wb.sheet_by_name(XLS_SHEET_DAILY)
    except Exception:
        return []

    result = []
    for r in range(ws.nrows):
        val_col1 = ws.cell_value(r, 1)
        val_col4 = ws.cell_value(r, 4)
        if val_col1 and val_col4 != "" and isinstance(val_col4, (int, float)):
            v = safe_int(val_col4)
            if v is not None:
                result.append(v)
    return result


def extract_generated_at(wb: xlrd.Book) -> str | None:
    """Read the ``generated_at`` timestamp from ``Summary`` sheet, row 1, col 7."""
    try:
        ws = wb.sheet_by_name(XLS_SHEET_SUMMARY)
        val = ws.cell_value(1, 7)
        return str(val).strip() if val else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Primary report parsing
# ---------------------------------------------------------------------------
# Body-text regex patterns. The defaults are deliberately generic — adapt
# them in your own deployment via env vars (see env-vars.md) or by editing
# this file directly. Each pattern must contain exactly one capture group.
REGEX_METRIC_B3 = os.environ.get("REGEX_METRIC_B3", r"(\d[\d.,]*)\s+items?\s+in\s+stage\s+B")
REGEX_METRIC_C4 = os.environ.get("REGEX_METRIC_C4", r"(\d[\d.,]*)\s+items?\s+in\s+stage\s+C")
REGEX_METRIC_E1 = os.environ.get("REGEX_METRIC_E1", r"within\s+(\d+)\s+workdays?")
REGEX_METRIC_E2 = os.environ.get("REGEX_METRIC_E2", r"(\d+)\s+items?\s+expire")
REGEX_METRIC_E3 = os.environ.get("REGEX_METRIC_E3", r"(\d+)\s+items?\s+without\s+billing")


def parse_primary_email(path: Path) -> tuple[dict, list[str]]:
    """
    Parse the primary report. Returns ``(metrics_dict, errors_list)``.

    XLS cell mapping (Summary sheet, all column 7):
      row  3 → metric_d1 (float)
      row  4 → metric_d2 (float)
      row  6 → metric_c1
      row  9 → metric_c2
      row 10 → metric_b1
      row 12 → metric_c3
      row 13 → metric_b2
      row 32 → metric_d3

    Body fallback regexes are used when the XLS attachment is missing.
    """
    errors: list[str] = []
    result: dict = {}

    try:
        msg = parse_eml(path)
    except Exception as e:
        return {}, [f"EML parse error: {e}"]

    body_text = extract_body_text(msg)
    xls_data = extract_xls_attachment(msg)

    if not xls_data:
        errors.append("No XLS attachment found")
    else:
        try:
            wb = xlrd.open_workbook(file_contents=xls_data)
        except Exception as e:
            errors.append(f"XLS parse error: {e}")
            wb = None

        if wb:
            result["metric_c1"] = summary_cell_int(wb, row=6)
            result["metric_c2"] = summary_cell_int(wb, row=9)
            result["metric_c3"] = summary_cell_int(wb, row=12)
            result["metric_b1"] = summary_cell_int(wb, row=10)
            result["metric_b2"] = summary_cell_int(wb, row=13)
            result["metric_d1"] = summary_cell_float(wb, row=3)
            result["metric_d2"] = summary_cell_float(wb, row=4)
            result["metric_d3"] = summary_cell_int(wb, row=32)
            log_values = daily_log_values(wb)
            result["metric_a1"] = log_values[-1] if log_values else None
            result["metric_a2"] = sum(log_values[-3:]) if log_values else None
            result["_daily_log_len"] = len(log_values)

    # "Total" values always come from the body — more reliable than the XLS.
    result["metric_b3"] = regex_int(body_text, REGEX_METRIC_B3)
    result["metric_c4"] = regex_int(body_text, REGEX_METRIC_C4)

    return result, errors


# ---------------------------------------------------------------------------
# Secondary report parsing
# ---------------------------------------------------------------------------
def parse_secondary_email(path: Path) -> tuple[dict, list[str]]:
    errors: list[str] = []
    result: dict = {}

    try:
        msg = parse_eml(path)
    except Exception as e:
        return {}, [f"EML parse error: {e}"]

    body_text = extract_body_text(msg)

    result["metric_e1"] = regex_int(body_text, REGEX_METRIC_E1)
    result["metric_e2"] = regex_int(body_text, REGEX_METRIC_E2)
    result["metric_e3"] = regex_int(body_text, REGEX_METRIC_E3)

    if result["metric_e1"] is None:
        errors.append("metric_e1 not found in body")
    if result["metric_e2"] is None:
        errors.append("metric_e2 not found in body")
    if result["metric_e3"] is None:
        errors.append("metric_e3 not found in body")

    return result, errors


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------
CSV_FIELDS = [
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


def _format_csv_value(value, field: str) -> str:
    if value is None:
        return ""
    if field in ("metric_d1", "metric_d2"):
        return str(value)
    return str(int(value))


def append_to_csv(metrics: dict, csv_path: Path) -> None:
    values = [_format_csv_value(metrics.get(f), f) for f in CSV_FIELDS]
    line = ";".join(values)
    with open(csv_path, "a", encoding="utf-8") as f:
        f.write(f"\n{line}")


# ---------------------------------------------------------------------------
# Import logic
# ---------------------------------------------------------------------------
def import_day(
    report_date: str,
    primary_path: Path | None,
    secondary_path: Path | None,
    conn: sqlite3.Connection | None,
    dry_run: bool,
    force: bool,
) -> dict | None:
    """Import a single day. Returns the metrics dict on success."""
    all_errors: list[str] = []
    metrics: dict = {"report_date": report_date}

    if primary_path:
        p_metrics, p_errors = parse_primary_email(primary_path)
        metrics.update(p_metrics)
        all_errors.extend(p_errors)
    else:
        all_errors.append("Primary report email missing")

    if secondary_path:
        s_metrics, s_errors = parse_secondary_email(secondary_path)
        metrics.update(s_metrics)
        all_errors.extend(s_errors)
    else:
        all_errors.append("Secondary report email missing")

    # Month-boundary correction: if the current month's XLS contains fewer than
    # 3 daily entries (1st or 2nd workday of the month), top up metric_a2 by
    # adding the missing previous-month days from the DB.
    daily_log_len = metrics.pop("_daily_log_len", None)
    if daily_log_len is not None and daily_log_len < 3 and conn is not None:
        month_start = report_date[:7] + "-01"
        needed = 3 - daily_log_len
        prev_rows = conn.execute(
            "SELECT metric_a1 FROM daily_metrics "
            "WHERE report_date < ? ORDER BY report_date DESC LIMIT ?",
            (month_start, needed),
        ).fetchall()
        prev_sum = sum(row[0] for row in prev_rows if row[0] is not None)
        current_a2 = metrics.get("metric_a2") or 0
        metrics["metric_a2"] = current_a2 + prev_sum

    metrics["import_errors"] = "; ".join(all_errors) if all_errors else None

    if dry_run:
        print(f"  [DRY-RUN] {report_date}: {metrics}")
        return metrics

    placeholders = ", ".join("?" for _ in COLUMNS)
    col_str = ", ".join(COLUMNS)
    values = [metrics.get(col) for col in COLUMNS]

    verb = "INSERT OR REPLACE" if force else "INSERT"
    conn.execute(
        f"{verb} INTO daily_metrics ({col_str}) VALUES ({placeholders})",
        values,
    )
    conn.commit()
    return metrics


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="excel-mail-kpi-dashboard — metric extraction")
    parser.add_argument("--dry-run", action="store_true", help="Do not write to DB")
    parser.add_argument("--date", help="Import a single day (YYYY-MM-DD)")
    parser.add_argument("--force", action="store_true", help="Re-import days that already exist")
    args = parser.parse_args()

    if not MAILS_DIR.exists():
        print(f"ERROR: mails directory not found: {MAILS_DIR}", file=sys.stderr)
        sys.exit(1)

    conn = None if args.dry_run else open_db(DB_PATH)
    pairs = find_all_pairs(MAILS_DIR)

    if args.date:
        if args.date not in pairs:
            print(f"ERROR: No mail pair found for {args.date}.", file=sys.stderr)
            sys.exit(1)
        pairs = {args.date: pairs[args.date]}

    imported = 0
    skipped = 0
    errors = 0

    for d, paths in sorted(pairs.items()):
        is_new = args.dry_run or not already_imported(conn, d)
        if not is_new and not args.force:
            skipped += 1
            continue

        primary_path = paths.get("primary")
        secondary_path = paths.get("secondary")

        status_parts = [
            "P+" if primary_path else "P-",
            "S+" if secondary_path else "S-",
        ]
        print(f"{d} [{' '.join(status_parts)}]", end=" ")

        try:
            metrics = import_day(
                report_date=d,
                primary_path=primary_path,
                secondary_path=secondary_path,
                conn=conn,
                dry_run=args.dry_run,
                force=args.force,
            )
            if metrics:
                print("→ imported")
                imported += 1
                if is_new and not args.dry_run and CSV_PATH.exists():
                    append_to_csv(metrics, CSV_PATH)
        except Exception as e:
            print(f"→ ERROR: {e}", file=sys.stderr)
            errors += 1

    print(f"\nDone: {imported} imported, {skipped} skipped, {errors} errors")

    if conn:
        conn.close()


if __name__ == "__main__":
    main()
