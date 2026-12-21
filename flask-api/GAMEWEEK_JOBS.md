# Gameweek refresh

This is an opt-in alternative to fixed ingestion. No scheduler is enabled.
Run from `flask-api/` in the Python environment with dependencies installed.
Set `FPL_SEASON`, `REDIS_HOST`, `REDIS_PORT` and optionally `REDIS_PASSWORD`.
Use an isolated Redis for development. Redis and the worker must be trusted.

1. Run `python -m gameweek_jobs poll-once` to fetch public FPL data. This only writes Redis.
2. Inspect the worker's DB settings before enabling it. It needs the migrated
   PostgreSQL database, `DB_*` environment variables, a writable working directory
   and the versioned model for `MODEL_VERSION`.
3. Run `python -m gameweek_jobs work-once` to **write players and predictions**
   to that database. Run periodically even if the latest poll found no change.

Each season has one pending refresh in Redis. New updates replace older pending
snapshots. Ingest and scoring use the same snapshot, in order, with independent
database commits. The digest is the prediction version. A failure leaves work
pending for retry. Alerts should monitor command exit codes. Allow only a single
active worker per season and keep runtime below the 15-minute lock lease.
A successful poll logs the suggested interval (30 minutes normally, five minutes
near deadline). Polling does not fetch histories, scrape or retrain. Keep the
weekly workflow until scheduling, model distribution and recovery are verified.

Run the offline checks with `python -m pytest tests/unit/test_gameweek_jobs.py`.

## Optional scheduler

After checking the model, database target and a one-shot refresh, run
`python -m gameweek_jobs run-scheduler` in a dedicated foreground process.
This **writes to PostgreSQL**. It polls immediately and then waits 30 minutes
between ticks, or five minutes within six hours of a deadline. Failures retry
after five minutes. An unchanged poll still retries unfinished scoring. Stop
with Ctrl+C. Run one scheduler per season and avoid overlapping scheduled
writes from other workflows. No scheduler is started by Compose.
