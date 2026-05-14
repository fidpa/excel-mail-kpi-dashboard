# Why FastAPI + SQLite, not Power BI / Grafana

This dashboard could be built in many stacks. Here's the reasoning for the choices made.

## The unit of value

The thing this project produces is one HTML table per workday — perhaps 15 cells wide and 14 rows tall — that someone in operations looks at once a day and compares to yesterday. That's it.

Once you state it that small, most of the off-the-shelf options become wildly disproportionate.

## Why not Power BI / Tableau

- **Licensing.** Power BI Pro is ~$10/user/month for a viewer. Tableau Cloud is ~$15. For a team of 20, that's $2,400–$3,600 a year, paid forever, to render a 15×14 grid that hasn't changed in 18 months.
- **Excel-attachment ingest.** Neither has a native "watch this mailbox" data source. You end up writing a Power Automate flow that drops the attachment in SharePoint, then a Power BI dataflow that picks it up, then refreshing on a schedule. Three moving parts, all in someone else's cloud, for what `xlrd.open_workbook(file_contents=bytes)` does in two lines.
- **Iteration cost.** Adding a new KPI in Power BI means opening Power BI Desktop, navigating menus, republishing, refreshing. In this codebase it's three small edits to `extract_metrics.py`, `app.py`, and `index.html`.

The tradeoff: Power BI is much better when you have *many* dashboards, *many* viewers, drill-down paths, and self-service ad-hoc reporting. This project doesn't aspire to any of those.

## Why not Grafana

Grafana is excellent — for time-series infrastructure metrics. KPI numbers that arrive once a day, as integers, with a hand-curated colour-coding scheme, are not what Grafana is shaped for.

- **No native Excel-attachment ingest.** Same problem as Power BI — you need a separate ETL.
- **No native horizontal day-over-day comparison view.** Grafana wants to plot time series; the dashboard this project produces is closer to a small pivot table.
- **Operational overhead.** Grafana + Loki / Mimir / Prometheus + an alerting layer is several services to keep running, for one table.

If you want time-series exploration with annotations and dashboards-as-code, Grafana wins. If you want one column per workday with red/green cells, this project wins on lines of code by an order of magnitude.

## Why not Excel + Outlook

Many teams start here. The pattern is:

- Someone copy-pastes yesterday's numbers into a master workbook each morning
- The workbook lives on a shared drive
- When that someone goes on holiday, history breaks

This works fine for 1–5 KPIs and 1–2 weeks of comparison. Past that, you start losing data, fighting concurrent-edit conflicts, and writing increasingly elaborate VBA macros.

## Why FastAPI specifically

The web framework choice doesn't matter much for an app this small (~500 LOC). FastAPI is here because:

- Modern Python type hints make the small JSON-shaped endpoints self-documenting
- Built-in dependency injection and request models keep the auth middleware tidy
- `uvicorn` is a single binary; no need for gunicorn + nginx + multiple workers
- The team that built this knows it well

Flask, Bottle, Starlette directly — any would work. Even raw `http.server` would do for this load.

## Why SQLite

- **Single file.** Backups are `sqlite3 source.db ".backup '/dst/backup.db'"`. Restores are `cp`.
- **Process-local.** No daemon to keep alive. No network port to firewall. No password to rotate.
- **Fast enough.** A daily KPI dashboard with 5 years of history has ~1300 rows. SQLite serves these queries in microseconds.
- **`PRAGMA journal_mode=WAL`** makes concurrent readers + a single writer safe — which is exactly what we have: the dashboard reads, the pipeline writes once per night.

The natural alternative is PostgreSQL. The honest argument: PostgreSQL would also work fine here, but you'd have one more service to operate, and you'd gain nothing for this load profile.

## Why the database lives next to the app

Both `db/dashboard.db` and `mails/*.eml` are kept inside the project directory. This makes the deployment story trivially simple (`git clone && setup.sh`) at the cost of mixing data with code.

Some teams prefer `/var/lib/excel-mail-kpi-dashboard/` for runtime data. That's a one-line change to `DB_PATH` / `BACKUP_PATH` in `.env` and to `ReadWritePaths=` in `dashboard.service`. We left the defaults inside the repo because it makes the "show me your dashboard" demo a single git clone.

## Where this stack stops scaling

| Constraint                                          | What breaks                                                                  |
|------------------------------------------------------|------------------------------------------------------------------------------|
| Multiple writers to the DB                           | SQLite has one writer at a time; multiple pipelines would serialise           |
| Horizontal scaling of the FastAPI process            | Rate limiting is in-memory; cookies are HMAC-signed with a single secret      |
| > 100 concurrent users on the dashboard              | A single uvicorn worker handles maybe ~50 req/s on cheap hardware             |
| Sub-day metric granularity                           | The schema is `report_date PRIMARY KEY` — one row per day                     |

At any of these, the right move is to swap a component (SQLite → PostgreSQL, in-memory cookies → Redis-backed sessions) rather than rewrite the whole thing. The DB schema is the stable interface; the rest can change.
