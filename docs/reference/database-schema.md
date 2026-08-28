# Database schema

The dashboard uses two SQLite databases:

1. `db/dashboard.db` — KPI data and pipeline status
2. `mails/.metadata.db` — message-ID tracking for the EWS backup script (incremental sync)

This document covers the first one. See `scripts/fetch_emails_ews.py` for the `.metadata.db` schema (`emails` and `sync_state` tables).

## `daily_metrics`

One row per workday. Primary key is the report date.

```sql
CREATE TABLE daily_metrics (
    report_date     TEXT PRIMARY KEY,   -- ISO date YYYY-MM-DD
    metric_a1       INTEGER,            -- Group A — input stage
    metric_a2       INTEGER,
    metric_b1       INTEGER,            -- Group B — processing stage 1
    metric_b2       INTEGER,
    metric_b3       INTEGER,
    metric_c1       INTEGER,            -- Group C — processing stage 2
    metric_c2       INTEGER,
    metric_c3       INTEGER,
    metric_c4       INTEGER,
    metric_d1       REAL,               -- Group D — output (monetary)
    metric_d2       REAL,
    metric_d3       INTEGER,
    metric_e1       INTEGER,            -- Group E — deadlines
    metric_e2       INTEGER,
    metric_e3       INTEGER,
    import_errors   TEXT                -- semicolon-separated list, or NULL
);
```

### Field semantics

The field names are deliberately abstract — the labels in `templates/index.html` give them business meaning. The example mapping shipped with this project is:

| Field         | Type | Example label (from `KPI_GROUPS`)                 | Source                                    |
|---------------|------|---------------------------------------------------|-------------------------------------------|
| `metric_a1`   | INT  | "Items received on the last workday"              | XLS `DailyLog` sheet, last entry          |
| `metric_a2`   | INT  | "Items received in the last 3 workdays"           | XLS `DailyLog` sheet, last 3 entries sum  |
| `metric_b1`   | INT  | "Backlog for the next 3 workdays"                 | XLS `Summary` row 10 col 7                |
| `metric_b2`   | INT  | "Backlog for the next 6 workdays"                 | XLS `Summary` row 13 col 7                |
| `metric_b3`   | INT  | "Total backlog"                                   | Body regex `REGEX_METRIC_B3`              |
| `metric_c1`   | INT  | "Due today"                                       | XLS `Summary` row 6 col 7                 |
| `metric_c2`   | INT  | "Due in the next 3 workdays"                      | XLS `Summary` row 9 col 7                 |
| `metric_c3`   | INT  | "Due in the next 6 workdays"                      | XLS `Summary` row 12 col 7                |
| `metric_c4`   | INT  | "Total pending"                                   | Body regex `REGEX_METRIC_C4`              |
| `metric_d1`   | REAL | "Gross monetary value"                            | XLS `Summary` row 3 col 7                 |
| `metric_d2`   | REAL | "Net amount of pending billing"                   | XLS `Summary` row 4 col 7                 |
| `metric_d3`   | INT  | "Number of pending billings"                      | XLS `Summary` row 32 col 7                |
| `metric_e1`   | INT  | "Workdays until month-end deadline"               | Body regex `REGEX_METRIC_E1`              |
| `metric_e2`   | INT  | "Items expiring this month"                       | Body regex `REGEX_METRIC_E2`              |
| `metric_e3`   | INT  | "Items expiring with no billing yet"              | Body regex `REGEX_METRIC_E3`              |

See [`xls-structure.md`](xls-structure.md) for the XLS layout, and [`env-vars.md`](env-vars.md) for the regex overrides.

### Nullability

Every metric field is nullable. `NULL` means "extraction did not find this value on this day" — typically because the XLS sheet was missing, the email never arrived, or the regex didn't match. The dashboard renders `NULL` as `–` and skips colour-coding.

`import_errors` is `NULL` only when both the primary and secondary report parsed cleanly with zero errors. Any single missing field produces a non-null `import_errors` string.

### Indexes

The primary key on `report_date` is the only index. Range queries (`WHERE report_date >= ?`) and the weekday filter (`strftime('%w', report_date) NOT IN ('0', '6')`) both hit the PK index, so SQLite serves them as range scans without a sort step.

## `pipeline_status`

Append-only audit log of every pipeline run.

```sql
CREATE TABLE pipeline_status (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date        TEXT NOT NULL,        -- ISO date the run was *for*
    run_timestamp   TEXT NOT NULL,        -- ISO timestamp when row was written (UTC,
                                          -- with offset since 0.3.1; naive before)
    status          TEXT NOT NULL,        -- see table below
    primary_ok      INTEGER NOT NULL,     -- 0 / 1
    secondary_ok    INTEGER NOT NULL,     -- 0 / 1
    retries_used    INTEGER DEFAULT 0,
    missing_fields  TEXT,                 -- comma-separated, or NULL
    error_message   TEXT                  -- free-form, or NULL
);
CREATE INDEX idx_ps_date ON pipeline_status(run_date);
```

### `status` values

| Value          | Written when                                                                 |
|----------------|------------------------------------------------------------------------------|
| `ok`           | The run completed and today's data is complete                               |
| `incomplete`   | Data still missing after all retries, or a repair run could not fix the day  |
| `not_workday`  | Weekend or public holiday — the run exited early without expecting data      |
| `error`        | An unhandled exception aborted the run; `error_message` carries the reason   |

`not_workday` and `error` were added in v0.2.0. Anything reading this table
should treat the set as open and fall through on unknown values rather than
assuming the two original ones.

The `GET /api/pipeline/status` endpoint reads the latest row:

```sql
SELECT * FROM pipeline_status ORDER BY run_timestamp DESC LIMIT 1
```

There is no retention logic — rows accumulate forever. At one row per day this is ~365 KB/year, so it doesn't matter. If it does, add a periodic `DELETE FROM pipeline_status WHERE run_date < date('now','-1 year')`.

## Migrations

This project doesn't ship a migration framework. Schema changes are handled by:

1. `CREATE TABLE IF NOT EXISTS` for the initial creation (idempotent)
2. Manual `ALTER TABLE ... ADD COLUMN` for additions (also idempotent for the same column name)
3. Manual data backfill via SQL or `extract_metrics.py --force`

If you need actual migrations (DDL versioning, automatic rollouts), the natural choice is [Alembic](https://alembic.sqlalchemy.org/) — but it's overkill for a single-file SQLite DB with a few columns.

## Inspecting the DB

```bash
sqlite3 db/dashboard.db

sqlite> .schema
sqlite> .headers on
sqlite> .mode column
sqlite> SELECT * FROM daily_metrics ORDER BY report_date DESC LIMIT 5;
sqlite> SELECT run_date, status, retries_used, missing_fields
   ...> FROM pipeline_status
   ...> ORDER BY run_timestamp DESC LIMIT 10;
```
