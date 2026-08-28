# API endpoints

All endpoints are served by `src/app.py` on `127.0.0.1:8003`. The dashboard sits behind nginx in production.

## Authentication

| Endpoint            | Auth required |
|---------------------|---------------|
| `GET /login`        | no            |
| `POST /login`       | no            |
| `GET /totp`         | no (but requires the short-lived pending cookie) |
| `POST /totp`        | no (but requires the pending cookie) |
| `GET /totp/setup`   | yes (and `DASHBOARD_TOTP_SECRET` must be set) |
| `GET /logout`       | yes           |
| `GET /`             | yes           |
| `GET /api/metrics`  | yes           |
| `GET /api/metrics/{date}` | yes      |
| `GET /api/pipeline/status` | **no** — public for monitoring tooling |

Authenticated endpoints return `401` for `/api/*` and redirect to `/login` for everything else when the auth cookie is missing or invalid.

## `GET /api/metrics`

Returns the latest workdays, newest first. Saturdays and Sundays are filtered out at the SQL level.

### Query parameters

| Name    | Type | Default | Notes                                          |
|---------|------|---------|------------------------------------------------|
| `limit` | int  | `30`    | `1 ≤ limit ≤ 365`                              |
| `from`  | str  | unset   | ISO date `YYYY-MM-DD`; only rows on or after  |

### Response

```json
[
  {
    "report_date": "2026-05-11",
    "metric_a1": 1820,
    "metric_a2": 5612,
    "metric_b1": 78,
    "metric_b2": 1944,
    "metric_b3": 5980,
    "metric_c1": 14,
    "metric_c2": 1502,
    "metric_c3": 5611,
    "metric_c4": 10204,
    "metric_d1": 2103892.55,
    "metric_d2": 1623100.10,
    "metric_d3": 1842,
    "metric_e1": 12,
    "metric_e2": 320,
    "metric_e3": 18,
    "import_errors": null
  },
  ...
]
```

Any field can be `null` if the source data was missing for that day. `import_errors` is a semicolon-separated list of strings, or `null` if extraction succeeded.

### Errors

- `503 Service Unavailable` — DB file is missing or unreadable
- `401 Unauthorized` — missing or invalid auth cookie

## `GET /api/metrics/{date}`

Single-day variant. `date` must be `YYYY-MM-DD`.

```json
{
  "report_date": "2026-05-11",
  "metric_a1": 1820,
  ...
}
```

`404` when no row exists for that date.

## `GET /api/pipeline/status`

Health endpoint used by the dashboard banner and by external monitoring. Intentionally not behind auth.

### Response

```json
{
  "today": "2026-05-11",
  "is_workday": true,
  "data_status": "complete",
  "missing_fields": [],
  "last_pipeline_run": {
    "id": 217,
    "run_date": "2026-05-11",
    "run_timestamp": "2026-05-11T00:34:12.882034+00:00",
    "status": "ok",
    "primary_ok": 1,
    "secondary_ok": 1,
    "retries_used": 0,
    "missing_fields": null,
    "error_message": null
  },
  "pipeline_stale": false
}
```

`last_pipeline_run` is `null` until the pipeline has written its first row.

### `pipeline_stale`

`true` when the last pipeline run is missing, unparseable, or older than
`PIPELINE_STALE_HOURS` (default `26`). It answers a different question than
`data_status`: the latter describes today's *data*, this one describes the
*importer*. A broken cron job on a Saturday leaves `data_status` at the
reassuring `not_workday` while `pipeline_stale` turns `true` — which is why the
dashboard banner keys on this field and why monitoring should alert on it.

### `data_status` values

| Value          | Meaning                                                          |
|----------------|------------------------------------------------------------------|
| `complete`     | Today's row exists and every required metric is non-null         |
| `incomplete`   | Today's row exists but at least one required metric is null      |
| `missing`      | No row at all for today                                          |
| `not_workday`  | Today is a weekend or public holiday — no expectation of data    |

Required metrics: see `_REPORT_PRIMARY_FIELDS` + `_REPORT_SECONDARY_FIELDS` in `src/app.py`.

## Authentication endpoints

### `POST /login`

Form-encoded body: `password=...`

- On success: sets the `app_auth` cookie and redirects to `/`.
- On success with 2FA: sets the short-lived `app_pending` cookie and redirects to `/totp`.
- On failure: re-renders `login.html` with `401`.
- Rate-limited per source IP: 5 attempts per 60 seconds → `429`.

### `POST /totp`

Form-encoded body: `code=123456`

- On success: sets `app_auth` and the 90-day `app_totp` trusted-device cookie, redirects to `/`.
- Replay protection: each code is remembered for 90 seconds; re-use returns `401`.
- Same rate limit as `/login`.

### `GET /totp/setup`

Renders a QR code for the configured `DASHBOARD_TOTP_SECRET`. Returns `404` when 2FA is not configured.

### `GET /logout`

Clears the `app_auth` cookie. The `app_totp` trusted-device cookie is **intentionally kept** so the user does not have to re-enter the TOTP code after every logout.

## Security headers

Every response carries:

```
X-Frame-Options: DENY
X-Content-Type-Options: nosniff
Referrer-Policy: strict-origin-when-cross-origin
Content-Security-Policy: default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; ...
```

CSP is intentionally permissive for inline styles (the dashboard ships its CSS inside the HTML template). Tightening it requires extracting the CSS to a separate file and adding a nonce.
