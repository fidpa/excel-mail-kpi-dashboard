#!/usr/bin/env python3
"""
excel-mail-kpi-dashboard — historical CSV import.

Imports a historical KPI CSV file into ``dashboard.db``. Designed for the
common case where you have past metrics in a spreadsheet but no per-row date
column — the script reconstructs the dates by fingerprint-matching against
the existing DB and interpolating the gaps.

CSV format (semicolon-separated; one row per workday; no date column):
  metric_a1;metric_a2;metric_b1;metric_b2;metric_b3;metric_c1;metric_c2;metric_c3;metric_c4;metric_d1;metric_d2;metric_d3

Date assignment:
  1. Fingerprint matching: each row is identified in the existing DB by
     ``(metric_c4, metric_b3, metric_d1)``.
  2. Interpolation: unidentified rows receive the calendar date that sits
     between the surrounding known anchors.
  3. Post-anchor: rows after the last known date are filled in by walking
     forward one workday at a time.

Import behaviour:
  - Row already exists in the DB: only NULL fields are filled (no overwrite).
  - ``--force``: all fields are overwritten.
  - ``--dry-run``: no writes, just output.

Decimal format:
  The default parser accepts both ``1.234,56`` (European) and ``1234.56``
  (US/UK). Empty cells become ``NULL``.

Usage:
  python3 -m scripts.import_csv historical.csv
  python3 -m scripts.import_csv historical.csv --dry-run
  python3 -m scripts.import_csv historical.csv --force
"""

import argparse
import csv
import sqlite3
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent
DB_PATH = SCRIPT_DIR.parent / "db" / "dashboard.db"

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

# ─── CSV columns → DB fields ───────────────────────────────────────────────
CSV_COLUMNS = [
    "metric_a1", "metric_a2",
    "metric_b1", "metric_b2", "metric_b3",
    "metric_c1", "metric_c2", "metric_c3", "metric_c4",
    "metric_d1", "metric_d2", "metric_d3",
]

INT_FIELDS = {
    "metric_a1", "metric_a2",
    "metric_b1", "metric_b2", "metric_b3",
    "metric_c1", "metric_c2", "metric_c3", "metric_c4",
    "metric_d3",
}
FLOAT_FIELDS = {"metric_d1", "metric_d2"}


# ─── Helpers ───────────────────────────────────────────────────────────────
def parse_number(s: str) -> float | None:
    """Parse a decimal number. Accepts both ``1.234,56`` and ``1234.56``."""
    s = s.strip()
    if not s:
        return None
    # Heuristic: if a comma appears after the last dot, treat it as European
    # (1.234,56). Otherwise treat dots/commas as US thousand separators.
    if "," in s and (s.rfind(",") > s.rfind(".")):
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def coerce(field: str, value: str):
    """Convert a raw CSV cell into the appropriate Python type."""
    v = parse_number(value)
    if v is None:
        return None
    if field in INT_FIELDS:
        return int(v)
    return v


def next_working_day(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:  # Sat=5, Sun=6
        d += timedelta(days=1)
    return d


def calendar_days_between(d1: date, d2: date) -> list[date]:
    """Return all calendar days strictly between ``d1`` and ``d2``."""
    result = []
    current = d1 + timedelta(days=1)
    while current < d2:
        result.append(current)
        current += timedelta(days=1)
    return result


# ─── Date assignment ───────────────────────────────────────────────────────
def assign_dates(
    csv_rows: list[dict | None],
    conn: sqlite3.Connection,
) -> dict[int, str]:
    """Return ``{row_index: 'YYYY-MM-DD'}``."""
    # 1. Build a fingerprint lookup from the DB.
    fp_list: list[tuple[tuple, str]] = []
    for r in conn.execute(
        "SELECT report_date, metric_c4, metric_b3, metric_d1 "
        "FROM daily_metrics "
        "WHERE metric_c4 IS NOT NULL AND metric_b3 IS NOT NULL AND metric_d1 IS NOT NULL"
    ):
        key = (r[1], r[2], round(r[3], 2))
        fp_list.append((key, r[0]))

    fp_counts = Counter(k for k, _ in fp_list)
    unique_lookup: dict[tuple, str] = {
        k: v for k, v in fp_list if fp_counts[k] == 1
    }

    # 2. Direct matches.
    assignments: dict[int, str] = {}
    for i, row in enumerate(csv_rows):
        if row is None:
            continue
        c4 = row.get("metric_c4")
        b3 = row.get("metric_b3")
        d1 = row.get("metric_d1")
        if c4 is None or b3 is None or d1 is None:
            continue
        key = (c4, b3, round(d1, 2))
        if key in unique_lookup:
            assignments[i] = unique_lookup[key]

    # 3. Interpolate gaps between known anchors.
    sorted_assigned = sorted(assignments.items())
    for (i1, d1str), (i2, d2str) in zip(sorted_assigned, sorted_assigned[1:]):
        gap = i2 - i1 - 1
        if gap == 0:
            continue
        date_range = calendar_days_between(
            date.fromisoformat(d1str), date.fromisoformat(d2str)
        )
        unassigned_between = [
            i for i in range(i1 + 1, i2) if csv_rows[i] is not None
        ]
        if len(unassigned_between) <= len(date_range):
            for idx, assigned_idx in enumerate(unassigned_between):
                fill_date = date_range[idx]
                assignments[assigned_idx] = fill_date.isoformat()

    # 4. Post-anchor: rows after the last known anchor.
    if sorted_assigned:
        last_idx, last_date_str = sorted_assigned[-1]
        last_date = date.fromisoformat(last_date_str)
        current_date = last_date
        for i in range(last_idx + 1, len(csv_rows)):
            if csv_rows[i] is None:
                continue
            if i not in assignments:
                current_date = next_working_day(current_date)
                assignments[i] = current_date.isoformat()

    return assignments


# ─── CSV parsing ───────────────────────────────────────────────────────────
def parse_csv(path: Path) -> list[dict | None]:
    """Read the CSV and return a list of dicts (or ``None`` for empty rows)."""
    rows: list[dict | None] = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f, delimiter=";")
        next(reader, None)  # skip header
        for raw in reader:
            if not any(cell.strip() for cell in raw[: len(CSV_COLUMNS)]):
                rows.append(None)
                continue
            row: dict = {}
            for col_idx, field in enumerate(CSV_COLUMNS):
                if col_idx < len(raw):
                    row[field] = coerce(field, raw[col_idx])
                else:
                    row[field] = None
            rows.append(row)
    return rows


def import_rows(
    csv_rows: list[dict | None],
    date_map: dict[int, str],
    conn: sqlite3.Connection,
    dry_run: bool,
    force: bool,
) -> tuple[int, int, int]:
    """Import rows. Returns ``(imported, skipped, errors)``."""
    imported = skipped = errors = 0

    for i, row in enumerate(csv_rows):
        if row is None or i not in date_map:
            skipped += 1
            continue

        report_date = date_map[i]

        if dry_run:
            print(f"  [DRY-RUN] {report_date}: {row}")
            imported += 1
            continue

        existing = conn.execute(
            "SELECT * FROM daily_metrics WHERE report_date = ?", (report_date,)
        ).fetchone()

        if existing is None:
            fields = ["report_date"] + CSV_COLUMNS
            placeholders = ", ".join("?" for _ in fields)
            col_str = ", ".join(fields)
            values = [report_date] + [row.get(f) for f in CSV_COLUMNS]
            try:
                conn.execute(
                    f"INSERT INTO daily_metrics ({col_str}) VALUES ({placeholders})",
                    values,
                )
                conn.commit()
                print(f"{report_date} → inserted")
                imported += 1
            except sqlite3.Error as e:
                print(f"{report_date} → ERROR on INSERT: {e}", file=sys.stderr)
                errors += 1

        elif force:
            set_clause = ", ".join(f"{f} = ?" for f in CSV_COLUMNS)
            values = [row.get(f) for f in CSV_COLUMNS] + [report_date]
            try:
                conn.execute(
                    f"UPDATE daily_metrics SET {set_clause} WHERE report_date = ?",
                    values,
                )
                conn.commit()
                print(f"{report_date} → overwritten")
                imported += 1
            except sqlite3.Error as e:
                print(f"{report_date} → ERROR on UPDATE: {e}", file=sys.stderr)
                errors += 1

        else:
            null_updates = [
                (f, row.get(f))
                for f in CSV_COLUMNS
                if existing[f] is None and row.get(f) is not None
            ]
            if null_updates:
                set_clause = ", ".join(f"{f} = ?" for f, _ in null_updates)
                values = [v for _, v in null_updates] + [report_date]
                try:
                    conn.execute(
                        f"UPDATE daily_metrics SET {set_clause} WHERE report_date = ?",
                        values,
                    )
                    conn.commit()
                    fields_filled = ", ".join(f for f, _ in null_updates)
                    print(f"{report_date} → updated (NULL fields: {fields_filled})")
                    imported += 1
                except sqlite3.Error as e:
                    print(f"{report_date} → ERROR: {e}", file=sys.stderr)
                    errors += 1
            else:
                skipped += 1

    return imported, skipped, errors


# ─── Main ──────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="CSV import for excel-mail-kpi-dashboard"
    )
    parser.add_argument("csv_file", help="Path to the CSV file")
    parser.add_argument("--dry-run", action="store_true", help="Do not write to DB")
    parser.add_argument(
        "--force", action="store_true", help="Overwrite existing entries"
    )
    args = parser.parse_args()

    csv_path = Path(args.csv_file)
    if not csv_path.exists():
        print(f"ERROR: file not found: {csv_path}", file=sys.stderr)
        sys.exit(1)

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(SCHEMA)
    conn.commit()

    print(f"Reading {csv_path.name}…")
    csv_rows = parse_csv(csv_path)
    data_rows = sum(1 for r in csv_rows if r is not None)
    print(f"  {data_rows} data rows found")

    print("Assigning dates…")
    date_map = assign_dates(csv_rows, conn)
    print(f"  {len(date_map)} rows assigned a date")

    undated = [
        i for i, r in enumerate(csv_rows)
        if r is not None and i not in date_map
    ]
    if undated:
        print(f"  WARNING: {len(undated)} rows without a date (will be skipped)")

    db_max = conn.execute(
        "SELECT MAX(report_date) FROM daily_metrics"
    ).fetchone()[0] or "0000-00-00"

    new_rows = {i: d for i, d in date_map.items() if d > db_max}
    if new_rows:
        print(f"  {len(new_rows)} new rows after the latest DB entry ({db_max}):")
        for i in sorted(new_rows):
            print(f"     row {i + 2} → {new_rows[i]}: {csv_rows[i]}")

    if args.dry_run:
        print("\n[DRY-RUN] First 5 assignments:")
        for i, d in sorted(date_map.items())[:5]:
            print(f"  row {i + 2} → {d}")
        print("  …")
        print("No writes (--dry-run).")
        conn.close()
        return

    print("\nImporting…")
    imported, skipped, errors = import_rows(
        csv_rows, date_map, conn, dry_run=False, force=args.force
    )
    print(f"\nDone: {imported} imported/updated, {skipped} skipped, {errors} errors")

    conn.close()


if __name__ == "__main__":
    main()
