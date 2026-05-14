# Documentation

This directory follows the [DIATAXIS](https://diataxis.fr/) framework:

- **[tutorial/](tutorial/)** — learning-oriented, hand-holding walk-throughs
- **[how-to/](how-to/)** — task-oriented recipes ("how do I do X?")
- **[reference/](reference/)** — information-oriented dry facts (API, schema, env vars)
- **[explanation/](explanation/)** — understanding-oriented design rationale

## Tutorial

- [01-quickstart.md](tutorial/01-quickstart.md) — install the dashboard and see your first row

## How-to guides

- [deploy-systemd.md](how-to/deploy-systemd.md) — production deployment with systemd + nginx + Let's Encrypt
- [configure-ews-credentials.md](how-to/configure-ews-credentials.md) — set up Exchange / Microsoft 365 access
- [customize-kpi-mapping.md](how-to/customize-kpi-mapping.md) — map the abstract `metric_*` fields to your reports
- [add-new-metric.md](how-to/add-new-metric.md) — wire a brand-new metric end-to-end
- [migrate-from-csv.md](how-to/migrate-from-csv.md) — bulk-import historical metrics from a spreadsheet

## Reference

- [api-endpoints.md](reference/api-endpoints.md) — every HTTP endpoint, parameters, responses
- [database-schema.md](reference/database-schema.md) — `daily_metrics` and `pipeline_status` tables
- [env-vars.md](reference/env-vars.md) — every environment variable
- [xls-structure.md](reference/xls-structure.md) — what shape of XLS the parser expects
- [color-thresholds.md](reference/color-thresholds.md) — green/blue/orange/red cell colouring rules

## Explanation

- [why-fastapi-sqlite.md](explanation/why-fastapi-sqlite.md) — why this stack, not Power BI / Grafana
- [pipeline-design.md](explanation/pipeline-design.md) — why retries, why a repair run, why a file lock
- [auth-design.md](explanation/auth-design.md) — bcrypt + HMAC cookie + TOTP, no session store
- [design-decisions.md](explanation/design-decisions.md) — log of choices and trade-offs
