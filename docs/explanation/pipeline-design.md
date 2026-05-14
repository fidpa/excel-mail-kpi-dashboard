# Pipeline design

`scripts/pipeline.py` is the orchestrator that the systemd timer fires once per night. It is small (~400 LOC) but carries the most "I learned this the hard way" wisdom in the project. This page captures the design choices.

## Why an orchestrator at all

A naive design would be a single shell script:

```bash
python fetch_emails_ews.py && python extract_metrics.py
```

This works on the happy path. It fails on every interesting one:

- A report email arrives 15 minutes after the cron fires → no retry, missing data for the whole day
- The XLS sheet name changed → silent failure, missing fields, nobody notices
- Two cron invocations overlap because the previous one is still running → race condition, partial writes
- Mailbox connection times out → script exits, no record of the attempt

The orchestrator solves these one at a time.

## Retry loop

After `backup + extract`, the pipeline calls `check_completeness()` on today's row. If any required field is `NULL` **and** today is a workday, it enters a retry loop:

```
attempt 1 → wait 30 min → backup again → extract again → check
attempt 2 → wait 30 min → backup again → extract again → check
attempt 3 → wait 30 min → backup again → extract again → check
→ still incomplete → emit alert + write pipeline_status row
```

The 30-minute pause is the most important parameter. Reports that miss the 02:00 deadline almost always arrive within 30 minutes; with a 60-minute pause the pipeline doesn't catch them in 3 attempts before working hours. With a 5-minute pause, you hammer the mail server and gain nothing.

**Why does the retry re-backup, not just re-extract?** Because the most common cause of an incomplete row is "the mail hasn't arrived yet." Re-extracting the existing `mails/` directory wouldn't find anything new. The backup is the cheap part once Message-ID dedup is in place.

## Repair run

The retry loop only runs once per night. If the 02:00 run failed entirely (network outage, mailbox auth expired, etc.), tomorrow's row will be missing and nobody knows about it until they see the red banner on the dashboard.

The repair run (`pipeline.py --repair`) closes this gap. It walks the last 3 workdays, checks each for completeness, and re-fetches anything missing. It's safe to run multiple times — `extract_metrics.py --force` is idempotent.

The recommended schedule is 08:00 Mon–Fri (after people arrive but before the operations meeting):

```ini
[Timer]
OnCalendar=Mon..Fri *-*-* 08:00:00
```

So the worst case becomes: a report arrived at 03:00 (after the 02:00 retry window closed), the repair run at 08:00 picks it up, the dashboard is green by 08:01.

## File lock

```python
class PipelineLock:
    def __enter__(self):
        self._fp = open(LOCK_FILE, "w")
        fcntl.flock(self._fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
```

A second invocation of `pipeline.py` while the first is still running aborts immediately with exit code 1. The retry loop pauses for 30 minutes — long enough that an over-eager cron / timer could fire twice and run two backups in parallel against the same `.metadata.db`, which then races. The file lock prevents that.

We use `fcntl.flock` (not `fcntl.lockf`, not a sentinel file) because:

- It releases automatically when the process exits, even on SIGKILL
- It works across NFS in modern kernels
- The "is it stale?" question doesn't exist

## Completeness fields

`PRIMARY_FIELDS` and `SECONDARY_FIELDS` enumerate which DB columns must be non-null for today's row to count as "complete." This is the single source of truth for the retry decision.

When you add a new metric (see [`how-to/add-new-metric.md`](../how-to/add-new-metric.md)), decide whether the pipeline should retry when it's missing:

- **Add to `PRIMARY_FIELDS`** if the metric is critical and worth retrying for
- **Don't add** if the metric is nice-to-have — the row goes into the DB as "complete" without it

## Workday check

The pipeline knows about weekends and public holidays via the `holidays` library. Saturday morning's run reports `not_workday` in the status, doesn't enter the retry loop, and doesn't emit an alert — because the report mailbox itself is silent on Saturdays.

This eliminates the most common false-positive alert ("the pipeline broke!" — no, it's Sunday).

## Notifications

When the pipeline finishes incomplete after all retries, it calls `send_notification(message)`. The default is to just `logger.warning(...)` so the message appears in `journalctl -u dashboard-pipeline.service`.

If `PIPELINE_ALERT_COMMAND` is set, the message is piped to that command on stdin:

```ini
PIPELINE_ALERT_COMMAND=mail -s "Pipeline incomplete" ops@example.com
```

This intentionally avoids hard-coding a transport. The pipeline doesn't know whether you want email, Slack, PagerDuty, or a webhook to a custom incident tool — that's the operator's choice.

## What's intentionally not here

- **Distributed locking.** SQLite + file lock is enough for one host. If you split the pipeline across hosts, you've grown beyond what this project targets.
- **A retry queue.** Failed retries don't get queued for later; the nightly run + 08:00 repair run is the entire schedule.
- **Granular monitoring.** No Prometheus metrics, no OpenTelemetry traces. The `pipeline_status` table is the audit log. If you need more, exporting `pipeline_status` rows to your monitoring stack is one small script.
- **Reaction to specific error types.** All non-200 EWS responses are treated the same: log, retry. Distinguishing "throttled" from "auth failed" would let us back off differently, but the additional complexity hasn't paid off in practice.

The pipeline doubles as a worked example of the [stability patterns](https://www.oreilly.com/library/view/release-it-2nd/9781680502091/) (Timeouts, Bulkhead, Circuit Breaker) at the smallest possible scale — read it as a tutorial on those.
