# Colour thresholds

The dashboard colour-codes each cell into one of four bands. The classification function is `tc(value, gMax, bMax, oMax)` in `templates/index.html`:

```javascript
function tc(v, gMax, bMax, oMax) {
  if (v === null || v === undefined) return "cell-null";
  if (v <= gMax) return "cell-green";   // good
  if (v <= bMax) return "cell-blue";    // OK / neutral
  if (v <= oMax) return "cell-orange";  // warning
  return "cell-red";                    // bad
}
```

The four colours map to CSS classes that style the cell background. The full palette is defined in the `<style>` block of `index.html`.

| Class          | Background colour                          | Meaning                          |
|----------------|--------------------------------------------|----------------------------------|
| `cell-green`   | `#d1fae5` (light green)                    | Within target                    |
| `cell-blue`    | `#dbeafe` (light blue)                     | Neutral / normal                 |
| `cell-orange`  | `#fed7aa` (light orange)                   | Warning                          |
| `cell-red`     | `#fecaca` (light red)                      | Out of bounds                    |
| `cell-null`    | _(no background)_                          | No data                          |
| `cell-error`   | `#fef9c3` (light yellow)                   | `import_errors` field            |

## Special case: `metric_e3` (multi-variable threshold)

Most metrics use the simple `tc()` function. `metric_e3` is an exception — it combines two values (`metric_e3` and `metric_e1`) into a single colour:

```javascript
colorFn: (day) => {
  const e3 = day.metric_e3;
  const e1 = day.metric_e1;
  if (e3 === null || e3 === undefined || e1 === null || e1 === undefined) return "cell-null";
  if (e3 >= 1 && e1 <= 4) return "cell-red";
  if (e3 >= 1 && e1 <= 6) return "cell-orange";
  if (e3 >= 1 && e1 <= 8) return "cell-blue";
  return "cell-green";
}
```

In plain English: as the deadline approaches (`metric_e1` workdays remaining decreases) the same number of unbilled items (`metric_e3`) becomes progressively more alarming. The threshold isn't a single number — it's a 2D ramp.

This pattern (combining two fields into one colour decision) is the canonical way to express *time-pressure* metrics where "is this OK?" depends on both the number and how much runway is left.

## Picking thresholds for your data

The thresholds shipped with this project (e.g. `tc(d.metric_a1, 1725, 1980, 2561)`) are placeholders. To pick numbers that mean something for your dataset:

```bash
# 25th, 50th, 75th percentiles for metric_a1
sqlite3 db/dashboard.db <<'SQL'
SELECT
  (SELECT metric_a1 FROM daily_metrics WHERE metric_a1 IS NOT NULL
   ORDER BY metric_a1 LIMIT 1 OFFSET (SELECT COUNT(*)*25/100 FROM daily_metrics WHERE metric_a1 IS NOT NULL)) AS p25,
  (SELECT metric_a1 FROM daily_metrics WHERE metric_a1 IS NOT NULL
   ORDER BY metric_a1 LIMIT 1 OFFSET (SELECT COUNT(*)*50/100 FROM daily_metrics WHERE metric_a1 IS NOT NULL)) AS p50,
  (SELECT metric_a1 FROM daily_metrics WHERE metric_a1 IS NOT NULL
   ORDER BY metric_a1 LIMIT 1 OFFSET (SELECT COUNT(*)*75/100 FROM daily_metrics WHERE metric_a1 IS NOT NULL)) AS p75;
SQL
```

Then plug `p25`, `p50`, `p75` into the `tc()` call. Most teams iterate this once a quarter as the underlying volumes drift.

If you need different thresholds depending on the day of the week, weekday-aware colouring is easy to add — `colorFn(day)` receives the full row, so you can inspect `day.report_date`:

```javascript
colorFn: (d) => {
  const isMonday = new Date(d.report_date + "T12:00").getDay() === 1;
  return isMonday
    ? tc(d.metric_a1, 2500, 2900, 3500)   // Mondays are always bigger
    : tc(d.metric_a1, 1725, 1980, 2561);
}
```
