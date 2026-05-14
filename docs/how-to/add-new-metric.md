# Add a new metric end-to-end

This guide walks through adding a brand-new metric, `metric_f1`, that lives in the XLS sheet `Summary` at row 40, column 7. We'll wire it through extraction, storage, and the dashboard.

## 1. Add the column to the DB schema

Open [`scripts/extract_metrics.py`](../../scripts/extract_metrics.py) and add to `SCHEMA`:

```python
SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_metrics (
    report_date     TEXT PRIMARY KEY,
    metric_a1       INTEGER,
    ...
    metric_e3       INTEGER,
    metric_f1       INTEGER,   -- NEW
    import_errors   TEXT
);
"""
```

…and to the `COLUMNS` list right below:

```python
COLUMNS = [
    "report_date",
    "metric_a1", "metric_a2",
    ...
    "metric_e1", "metric_e2", "metric_e3",
    "metric_f1",   # NEW
    "import_errors",
]
```

Apply the schema change to an existing DB:

```bash
sqlite3 db/dashboard.db "ALTER TABLE daily_metrics ADD COLUMN metric_f1 INTEGER;"
```

## 2. Wire the extraction

In the same file, find `parse_primary_email()` and add the new line:

```python
if wb:
    result["metric_c1"] = summary_cell_int(wb, row=6)
    ...
    result["metric_d3"] = summary_cell_int(wb, row=32)
    result["metric_f1"] = summary_cell_int(wb, row=40)   # NEW
```

If the value sits in the body text instead, follow the existing `REGEX_METRIC_B3` pattern:

```python
REGEX_METRIC_F1 = os.environ.get(
    "REGEX_METRIC_F1", r"new\s+metric:\s+(\d[\d.,]*)"
)
# ...
result["metric_f1"] = regex_int(body_text, REGEX_METRIC_F1)
```

## 3. Expose it in the API

Open [`src/app.py`](../../src/app.py) and add the new field to the `COLUMNS` list (the same one as in the extract script — these two lists must agree):

```python
COLUMNS = [
    "report_date",
    "metric_a1", ...,
    "metric_e3",
    "metric_f1",   # NEW
    "import_errors",
]
```

If you want the new metric to be part of the completeness check (so the pipeline retries when it's missing), add it to `_REPORT_PRIMARY_FIELDS` or `_REPORT_SECONDARY_FIELDS`.

Do the same in [`scripts/pipeline.py`](../../scripts/pipeline.py) (`PRIMARY_FIELDS` / `SECONDARY_FIELDS`).

## 4. Show it in the dashboard

Open [`templates/index.html`](../../templates/index.html) and add a row to one of the groups in `KPI_GROUPS`:

```javascript
{
  label: "Group F — Auxiliary",
  rows: [
    { key: "metric_f1",
      label: "F1 » Some new number",
      fmt: "int",
      colorFn: (d) => tc(d.metric_f1, 100, 200, 400) },
  ]
},
```

## 5. Verify

```bash
# Re-run extraction for today to populate metric_f1
./venv/bin/python -m scripts.extract_metrics --date "$(date +%Y-%m-%d)" --force

# Confirm the value is in the DB
sqlite3 db/dashboard.db "SELECT report_date, metric_f1 FROM daily_metrics ORDER BY report_date DESC LIMIT 3"

# Reload the dashboard service so the new COLUMNS list is picked up
sudo systemctl restart dashboard.service
```

Open the dashboard in your browser — the new row should appear in Group F with colour-coded cells.

## Removing a metric

The mirror of the above:

1. Drop the column from `KPI_GROUPS` in `templates/index.html`.
2. Remove it from `COLUMNS` in both `src/app.py` and `scripts/extract_metrics.py`.
3. Remove it from `_REPORT_PRIMARY_FIELDS` / `PRIMARY_FIELDS` if it was there.
4. Optionally `ALTER TABLE daily_metrics DROP COLUMN metric_x;` (SQLite ≥ 3.35).

The dashboard tolerates `NULL` values, so a removed metric simply won't render — you don't have to backfill anything.
