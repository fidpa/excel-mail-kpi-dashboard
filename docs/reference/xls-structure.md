# XLS structure expected by the extractor

`scripts/extract_metrics.py` reads two pieces of data from each primary-report email:

1. The **XLS attachment** — parsed with `xlrd` (legacy `.xls` format)
2. The **body text** — HTML preferred, plain-text fallback; regex-matched

This page documents the shape of XLS that the parser expects, and how to point it at a different shape.

## Sheets

The default extractor reads two sheets from the attachment:

| Sheet name (default)  | Override via env       | Purpose                                                    |
|-----------------------|------------------------|------------------------------------------------------------|
| `Summary`             | `XLS_SHEET_SUMMARY`    | Fixed-cell snapshot values (most KPIs)                     |
| `DailyLog`            | `XLS_SHEET_DAILY`      | Time series used to compute `metric_a1` / `metric_a2`      |

If your reports use different sheet names, set the env vars in `.env`. The sheet content and layout do still need to match.

## `Summary` sheet layout

The extractor uses fixed coordinates (0-indexed row, column 7) to pull the snapshot values:

| Row | Column | Field         | Type   | Purpose                                          |
|-----|--------|---------------|--------|--------------------------------------------------|
| 1   | 7      | _timestamp_   | string | `generated_at` — used for date-mismatch repair   |
| 3   | 7      | `metric_d1`   | float  | Gross monetary value                              |
| 4   | 7      | `metric_d2`   | float  | Net monetary value                                |
| 6   | 7      | `metric_c1`   | int    | "Due today"                                       |
| 9   | 7      | `metric_c2`   | int    | "Due in the next 3 workdays"                      |
| 10  | 7      | `metric_b1`   | int    | Backlog stage B, 3-workday window                 |
| 12  | 7      | `metric_c3`   | int    | "Due in the next 6 workdays"                      |
| 13  | 7      | `metric_b2`   | int    | Backlog stage B, 6-workday window                 |
| 32  | 7      | `metric_d3`   | int    | Count of pending billings                         |

These constants live in `parse_primary_email()` and `summary_cell_int` / `summary_cell_float`. To change a coordinate, edit the corresponding line.

## `DailyLog` sheet layout

The extractor walks all rows and picks values from columns 1 and 4:

| Column | Purpose                                                                  |
|--------|--------------------------------------------------------------------------|
| 1      | Date column. A row with an empty column 1 is treated as a totals row and skipped. |
| 4      | "Amount" column. Must be int or float for the row to be counted.         |

The extractor returns the list of column-4 values in sheet order. `metric_a1` takes the last value; `metric_a2` sums the last three.

## Body-text regexes

For values that aren't in the XLS — typically totals that the report renders as prose in the email body — the extractor uses regexes against the body text. Defaults:

| Field        | Pattern                                          |
|--------------|--------------------------------------------------|
| `metric_b3`  | `(\d[\d.,]*)\s+items?\s+in\s+stage\s+B`          |
| `metric_c4`  | `(\d[\d.,]*)\s+items?\s+in\s+stage\s+C`          |

The secondary report's three fields (`metric_e1`, `metric_e2`, `metric_e3`) are also body-regex based — see [`env-vars.md`](env-vars.md#body-regex-overrides).

## What if my XLS looks completely different?

You have three options, from simplest to most flexible:

1. **Same shape, different cells.** Edit the `summary_cell_int(..., row=N)` calls in `parse_primary_email()`. Done.
2. **Same shape, different sheets.** Set `XLS_SHEET_SUMMARY` / `XLS_SHEET_DAILY` in `.env`. Done.
3. **Different shape entirely.** Replace the body of `parse_primary_email()` with your own logic. The function only needs to return `(metrics_dict, errors_list)` where `metrics_dict` has the metric field names as keys. The DB schema and the FastAPI layer don't care how those values came to be there.

## Modern `.xlsx` files

`xlrd` ≥ 2.0 dropped support for `.xlsx` (it only reads legacy `.xls`). If your reports are `.xlsx`, replace `xlrd` with [`openpyxl`](https://openpyxl.readthedocs.io/):

```python
# scripts/extract_metrics.py
from openpyxl import load_workbook

def summary_cell_int(wb, row):
    try:
        ws = wb[XLS_SHEET_SUMMARY]
        # openpyxl is 1-indexed; the column letter for column 7 is "H"
        return safe_int(ws.cell(row=row + 1, column=8).value)
    except Exception:
        return None
```

The 0→1 indexing change is the main gotcha. Everything else stays the same.

## The `generated_at` timestamp and date-mismatch repair

The extractor reads `Summary` row 1, column 7 as a timestamp like `"11.05.2026, 00:10"`. If the date in this cell differs from the date in the email filename — which happens when reports are generated just after midnight — the extractor re-keys the pair onto the XLS date. See `find_all_pairs()` for the logic.

If your reports don't carry a `generated_at` timestamp, the parser falls back to the filename date and the mismatch repair is a no-op.
