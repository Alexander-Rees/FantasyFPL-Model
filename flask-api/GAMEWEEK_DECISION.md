# Read-only gameweek decision

From flask-api with requirements installed, replay the 29 December 2026 projection of
FPL bootstrap-static and fixtures. The gzip contains only the fields used here.
Use Python 3.11. No database or Redis is required.

```sh
python gameweek_decision.py --recording tests/fixtures/gw18.json.gz --now 2026-12-29T14:00:00Z
python -m pytest tests/unit/test_gameweek_decision.py
```

Expect GW18, checked GW17, 691 players and ten matches. A clean checkout defers
with model_missing. Use --live only for manual public-feed checks. Next check is
advisory and capped at the next deadline. No timers run. Invalid inputs exit 2.
Defer, skip and refresh exit 0. Refresh means a candidate needs work, never
authorization to write. Nothing loads pickles or changes database state.

The season guard pins the observed first and last deadlines and requires all
original IDs 1–691. Review any calendar change, missing ID or rollover manually.
This cannot detect missing additions beyond the baseline. Verify exact roster
coverage, identities and saved references again before publication.

History extraction emits one row per match. Training shifts prior rows by player
and targets the row's total_points. Serving uses cumulative bootstrap data.
Wait for finished and checked history through the prior round. Defer any
unallocated fixture, unknown target kickoff, blank or double. Multi-match
rounds need explicit aggregation and a new cutoff policy before support.
No raw history is read here. A versioned bundle needs metrics.json with season,
version and integer cutoff from verified training history. Current training
does not supply that cutoff. Establish history completeness, provenance and
artifact integrity before rollout. Never infer it from an old filename.

The proposed release key is a 64-character SHA-256 over source, season, target,
cutoff, model version, bundle digest and feature version. Bump FEATURE_VERSION
when serving semantics change. Ownership and transfers affect scoring and
therefore count as changes. Photos and ranks do not.

For a disposable V13 database only, pass the current verified release as follows.
Without a match, assume no verified publication. Never persist poll results as
successful releases. V13 covers scores and versions, so a separate roster check
and a writer lock are still needed before publication.

```sh
set -e
version=$(psql -XAtq -v ON_ERROR_STOP=1 -v season=2026-27 -f last-publication.sql)
python gameweek_decision.py --recording tests/fixtures/gw18.json.gz --now 2026-12-29T14:00:00Z --published "$version"
```

From repository root, exercise PostgreSQL 17 with synthetic players and V11–V13.

```sh
docker build -t fpl-optimization-test -f backend/solver/Dockerfile.test backend/solver
scripts/test-gameweek-decision.sh
```

## Existing write paths

- Data Ingestion (05:15 and 17:15 UTC) calls ingest_elo_and_fpl.py. Weekly
  Update (Wednesday 02:00 UTC) also extracts, trains and runs predict_current.py.
  Both support dispatch, use repository DB settings and request contents read
  and issues write. Treat both as production-capable until destinations and
  grants are independently verified. Keep both disabled during validation.
- make season-refresh, weekly_update.sh, weekly_retrain.sh, direct ingest,
  populate_database.py and predict_current.py can change whichever PostgreSQL
  database their environment selects. Roster and scores commit separately.
  The legacy MySQL column helper cannot update hosted PostgreSQL.
- gameweek_jobs poll-once (including the kind poller) queues Redis work.
  work-once and the local scheduler can write via the same database settings.
  Keep them isolated from hosted credentials. The optimizer consumes snapshots.
- The proposal record-predictions.sql writes release metadata. Do not use it
  for replay or as evidence that old scores have a known forecast week.
