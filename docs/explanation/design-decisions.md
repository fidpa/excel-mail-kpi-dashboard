# Design decisions

A small log of the choices that shaped this codebase, and the alternatives we considered.

## One row per workday, primary key = date

**Decision:** `daily_metrics.report_date` is `TEXT PRIMARY KEY`. ISO format `YYYY-MM-DD`.

**Alternatives:**

- A surrogate `id INTEGER PRIMARY KEY AUTOINCREMENT` with a unique index on `report_date`. Adds a column without buying anything.
- A composite key `(report_date, source)` to allow multiple sources per day. Worth it if you have multiple report streams that all roll up to the same date; otherwise YAGNI.
- A timestamp instead of a date, to support sub-day metrics. Different problem; needs a different schema.

**Why date wins:** The dashboard is fundamentally calendar-shaped. Joining and ordering by date is the entire query pattern. Using the natural key removes a layer.

## Abstract metric names

**Decision:** Fields are `metric_a1`, `metric_a2`, …, `metric_e3`.

**Alternatives:**

- Business-meaningful names (`revenue_yesterday`, `pending_invoices`, etc.). Easier to read in SQL, harder to repurpose. Renaming after deployment requires DB migration.
- Numbers only (`m1`, `m2`, …). Compact, but loses the grouping (`a/b/c/d/e` makes the "stages" structure visible).

**Why the abstract grouping wins:** This template is meant to be reused across organisations whose KPIs look nothing alike. Putting business meaning in the labels (`templates/index.html`) instead of the field names lets you change labels without touching SQL.

## XLS via `xlrd`, not `openpyxl`

**Decision:** `xlrd==2.0.1` for parsing the `.xls` attachments.

**Alternatives:**

- `openpyxl` handles modern `.xlsx`. We don't have any.
- `pandas.read_excel(...)` is one line, but pulls in pandas + numpy (~50 MB).

**Why xlrd wins:** The reports are legacy `.xls`. `xlrd` ≥ 2.0 dropped `.xlsx` support, which is exactly why it stays small. If your reports are `.xlsx`, swap to `openpyxl` — instructions in [`reference/xls-structure.md`](../reference/xls-structure.md).

## EWS, not Microsoft Graph

**Decision:** `exchangelib` over EWS.

**Alternatives:**

- Microsoft Graph API (REST + OAuth2). Modern, the official forward path.
- IMAP. Works against many providers, no EWS-specific gotchas.

**Why EWS wins (for now):** It works equally well against on-premise Exchange and Microsoft 365 with basic auth. App passwords + EWS will keep working for years. When Microsoft eventually pulls the plug, the switch to Graph is contained to `fetch_emails_ews.py`.

If your tenant has basic auth disabled, see the OAuth section in [`how-to/configure-ews-credentials.md`](../how-to/configure-ews-credentials.md).

## Inline CSS in the HTML template

**Decision:** `templates/index.html` ships ~600 lines of CSS in a `<style>` block.

**Alternatives:**

- Separate `static/dashboard.css` linked from the HTML. Cacheable. Cleaner.
- Tailwind / a CSS framework. Smaller HTML, larger dependency footprint.

**Why inline wins:** The dashboard is a single page. There is one HTML file in the entire project. Splitting CSS out would mean three files where one suffices. The "I need to change the colours" task is one Edit in one file.

The trade-off is a strict CSP: inline styles need `'unsafe-inline'`. For this threat model that's acceptable.

## Workday calendar via `holidays` library

**Decision:** Use the `holidays` Python package for public-holiday detection.

**Alternatives:**

- Hard-coded list of dates per year. Cheap, breaks in 12 months.
- Calling out to `ical` / Google Calendar. Network call on every check.
- Skipping holidays entirely — only filter Sat/Sun. Generates false-positive alerts every public holiday.

**Why `holidays` wins:** Tiny library, no dependencies, covers most of the world. New years and subdivisions auto-update with the package.

## File lock at `/tmp/excel-mail-kpi-dashboard.lock`

**Decision:** `fcntl.flock` on a fixed path in `/tmp`.

**Alternatives:**

- Lock file inside the repo (e.g. `db/pipeline.lock`). Survives reboots; you have to clean it up manually.
- Distributed lock in Redis / etcd. Wildly over-engineered for one process on one host.
- No lock; rely on systemd `Type=oneshot`. Fine for the timer, but `--repair` can be triggered manually while the nightly run is still going.

**Why `/tmp` + flock wins:** `/tmp` is cleared on reboot, so stale locks self-heal. `flock` releases automatically on process exit including SIGKILL. The lock is single-host by definition.

## In-memory rate limiting

**Decision:** `defaultdict[str, list[float]]` indexed by source IP.

**Alternatives:**

- Redis. One more service. Survives restart.
- nginx `limit_req_zone`. Solid, but moves auth-specific concerns out of the app.
- No rate limit. bcrypt + work factor 12 already makes brute force infeasible.

**Why in-memory wins:** Single-process, single-secret, single-host. The state is tiny (~5 entries per IP). Restart resets the counter — which would matter if someone could brute-force the password in seconds, but bcrypt(12) takes ~250 ms per attempt.

## No ORM

**Decision:** Raw `sqlite3` queries, hand-written SQL.

**Alternatives:**

- SQLAlchemy. The standard Python choice.
- Tortoise / SQLModel. Async-friendly, FastAPI-native.

**Why raw SQL wins:** Five queries total in the entire app. The ORM overhead in lines of code and learning curve exceeds the win. SQL is documentation: a new contributor can read `src/app.py` and immediately see what's happening.

If the project grew to dozens of queries with joins and aggregates, an ORM would pay for itself.

## One nightly timer + one daytime repair timer

**Decision:** Two systemd timers, neither of them at high frequency.

**Alternatives:**

- A single cron entry every 5 minutes. Hammers the mail server, blurs the "did the report arrive today" question.
- An external scheduler (Airflow, Prefect, Dagster). Massive overkill.
- A continuously running service polling the mailbox. Adds an always-on process; doesn't solve the "today is Sunday" question.

**Why two timers wins:** Each timer expresses one intent (`pull last night's data`, `recover anything that fell through`). The schedules are human-readable. systemd handles missed runs (`Persistent=true`).

## Why no Docker / containers

**Decision:** Ship as a git clone + venv + systemd. No `Dockerfile`.

**Alternatives:**

- Docker Compose. Reproducible. One artefact to ship.
- Pre-built image on a registry. Smallest deployment.

**Why bare metal wins (for this project):** The deployment is a single Python process plus a SQLite file plus an nginx site. Adding a container layer means one more thing to update when CVEs land in Python or Debian-base. The trade-off shifts when you have multiple services or want one-step rollback — at that point a Dockerfile is a one-evening project, but not the right starting point.
