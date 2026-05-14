# Migrate historical data from a CSV

If you have months or years of past KPIs in a spreadsheet, you can bulk-import them into `dashboard.db` with `scripts/import_csv.py`. The script handles a tricky case: spreadsheets that don't carry a per-row date column.

## Expected CSV format

- Semicolon-separated (`;`)
- One row per workday, in chronological order
- A single header row (skipped by the importer)
- 12 numeric columns, in this order:

```
metric_a1;metric_a2;metric_b1;metric_b2;metric_b3;metric_c1;metric_c2;metric_c3;metric_c4;metric_d1;metric_d2;metric_d3
```

- Decimal format: both `1.234,56` (European) and `1234.56` (US/UK) are accepted

If your spreadsheet has more or fewer columns, edit the `CSV_COLUMNS` list at the top of `scripts/import_csv.py`.

## How dates get assigned

There is no date column in the CSV. The importer reconstructs the dates in three passes:

1. **Fingerprint match.** For each CSV row, the importer builds a 3-tuple `(metric_c4, metric_b3, metric_d1)` and looks it up in the existing DB. If the fingerprint matches exactly one DB row, that row's date is assigned to the CSV row.
2. **Interpolation.** Once you have two anchor rows (CSV row 10 → 2026-01-15, CSV row 25 → 2026-02-04), the gap between them is filled with the calendar dates that fit, in order.
3. **Post-anchor.** Rows after the last known anchor are walked forward one workday at a time (Mon–Fri).

If your CSV pre-dates the existing DB entirely (i.e. there's nothing to fingerprint against), you'll need to seed it with at least one known date — easiest is to insert a single row by hand:

```bash
sqlite3 db/dashboard.db "
INSERT INTO daily_metrics (report_date, metric_b3, metric_c4, metric_d1)
VALUES ('2024-01-02', 1234, 5678, 9876.54);"
```

…and then run the import.

## Running it

```bash
# Dry run — shows what would be assigned without writing
./venv/bin/python -m scripts.import_csv historical.csv --dry-run

# Real run — fills only NULL fields on existing rows, never overwrites
./venv/bin/python -m scripts.import_csv historical.csv

# Force overwrite — replaces existing values
./venv/bin/python -m scripts.import_csv historical.csv --force
```

Output looks like:

```
Reading historical.csv…
  528 data rows found
Assigning dates…
  528 rows assigned a date
2024-01-02 → inserted
2024-01-03 → inserted
...
Done: 528 imported/updated, 0 skipped, 0 errors
```

## Limitations

- The fingerprint requires **3 non-null** values per row (`metric_c4`, `metric_b3`, `metric_d1` by default). If your CSV is missing one of those, edit `assign_dates()` to pick a different fingerprint tuple.
- The 3-tuple must be unique enough in the DB to identify a single date. If `(c4, b3, d1)` is identical on two different days, the importer will skip those rows. You can usually fix this by adding a fourth field to the fingerprint.
- Public holidays are not skipped during post-anchor extrapolation — only weekends. If your historical CSV has gaps for public holidays, the dates will drift. Fix this by adding a `holidays.country_holidays(...)` check in `next_working_day()`.

## Verification

```bash
# How many days are in the DB now?
sqlite3 db/dashboard.db "SELECT COUNT(*) FROM daily_metrics"

# Any rows with NULL fields that the CSV should have filled?
sqlite3 db/dashboard.db "SELECT report_date FROM daily_metrics
  WHERE metric_b3 IS NULL ORDER BY report_date LIMIT 10"
```
