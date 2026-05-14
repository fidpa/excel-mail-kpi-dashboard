# Customise the KPI mapping

This project ships with abstract metric names (`metric_a1`, `metric_a2`, …, `metric_e3`). They are placeholders. This guide shows you how to remap them to **your** report cells, body-text patterns, and dashboard labels.

There are three layers you may want to change:

1. **Extraction** (`scripts/extract_metrics.py`) — which XLS cell or regex feeds each field
2. **Storage** (`scripts/extract_metrics.py` schema + `src/app.py` `COLUMNS`) — the SQLite columns themselves
3. **Display** (`templates/index.html` `KPI_GROUPS`) — the human-readable labels, grouping, and colour thresholds

You can usually leave the storage layer alone and only change extraction + display.

## Layer 1: Extraction

Open [`scripts/extract_metrics.py`](../../scripts/extract_metrics.py) and look at `parse_primary_email()`:

```python
result["metric_c1"] = summary_cell_int(wb, row=6)    # ← change row index
result["metric_c2"] = summary_cell_int(wb, row=9)
result["metric_c3"] = summary_cell_int(wb, row=12)
...
result["metric_d1"] = summary_cell_float(wb, row=3)  # ← float column for monetary value
```

Each line says: "take the integer (or float) at column 7, row N of the sheet named in `XLS_SHEET_SUMMARY`, and store it under field X."

To change the cell mapping, edit the row index. To change the sheet name, set `XLS_SHEET_SUMMARY=YourSheetName` in `.env`. To change the column index (default: 7), you need to edit `summary_cell_int` / `summary_cell_float`.

For values that live in the **body text** of the email rather than the XLS, the regex patterns are overridable via env:

```ini
REGEX_METRIC_B3=(\d[\d.,]*)\s+items?\s+in\s+stage\s+B
REGEX_METRIC_C4=(\d[\d.,]*)\s+items?\s+in\s+stage\s+C
REGEX_METRIC_E1=within\s+(\d+)\s+workdays?
REGEX_METRIC_E2=(\d+)\s+items?\s+expire
REGEX_METRIC_E3=(\d+)\s+items?\s+without\s+billing
```

Each pattern **must** contain exactly one capture group. The number is parsed as an integer with `.`/`,` thousand-separators stripped.

## Layer 2: Storage (only when adding/removing metrics)

If you want to **rename** `metric_a1` to something meaningful like `inbound_yesterday`, you need to change three places:

1. The `SCHEMA` constant in `scripts/extract_metrics.py`
2. The `COLUMNS` list in `src/app.py` and `scripts/extract_metrics.py`
3. The `KPI_GROUPS` definition in `templates/index.html`

A simpler alternative: just rename the **label** in `KPI_GROUPS` and keep the field name as `metric_a1`. Field names don't have to be human-readable.

To **add** a new metric, see [`add-new-metric.md`](add-new-metric.md).

## Layer 3: Display

Open [`templates/index.html`](../../templates/index.html) and find the `KPI_GROUPS` array (around line 700). Each group looks like this:

```javascript
{
  label: "Group A — Input",
  rows: [
    { key: "metric_a1", label: "A1 » Items received on the last workday",
      fmt: "int",
      colorFn: (d) => tc(d.metric_a1, 1725, 1980, 2561) },
    ...
  ]
},
```

The four arguments of `tc(value, gMax, bMax, oMax)` are the thresholds for green / blue / orange / red. Anything above `oMax` is red. See [`reference/color-thresholds.md`](../reference/color-thresholds.md) for the full rules.

To change the **threshold numbers** to fit your data, you can either:

- **Eyeball them** from your last 90 days of data: take the 25th, 50th, and 75th percentile.
- **Run a one-off SQL query** against `db/dashboard.db`:

```bash
sqlite3 db/dashboard.db "SELECT
  CAST(metric_a1 AS INTEGER) FROM daily_metrics
  WHERE metric_a1 IS NOT NULL
  ORDER BY metric_a1 LIMIT 1 OFFSET (SELECT COUNT(*)*25/100 FROM daily_metrics WHERE metric_a1 IS NOT NULL);"
```

To **hide** a metric from the table, remove its `{ ... }` block from `KPI_GROUPS`. To **add an info-only row** (italic, no colour), set `info: true`:

```javascript
{ key: "metric_e1", label: "Workdays until deadline", fmt: "int", info: true },
```

## Worked example: replacing one group

Suppose you only care about a single revenue number per day. Replace the entire `KPI_GROUPS` array with:

```javascript
const KPI_GROUPS = [
  {
    label: "Revenue",
    rows: [
      { key: "metric_d1",
        label: "Revenue (gross)",
        fmt: "eur",
        colorFn: (d) => tc(d.metric_d1, 50000, 75000, 100000) },
      { key: "metric_d3",
        label: "Number of invoices",
        fmt: "int",
        colorFn: (d) => tc(d.metric_d3, 50, 100, 200) },
    ]
  }
];
```

Restart the dashboard (`sudo systemctl restart dashboard.service`) — no DB migration needed.

## A note on i18n

The dashboard uses two top-of-file constants for locale and currency:

```javascript
const LOCALE   = "en-US";
const CURRENCY = "EUR";
```

Change them to `"de-DE"` / `"EUR"`, `"en-GB"` / `"GBP"`, or whatever you need. Setting them at template-render time (so they come from `.env`) is a small change in `src/app.py:dashboard()` — left as an exercise.
