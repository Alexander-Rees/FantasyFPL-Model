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
version and integer cutoff from verified training history. Only the opt-in train_model call with bootstrap and cutoff records that
provenance. Verify the origin and completeness of the summaries before rollout. Never infer it from an old filename.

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

## Atomic publication rehearsal

The publication library has no scheduler, environment-based connection or
production entry point. Both legacy jobs are blocked and share the
fpl-prediction-writer concurrency group. Keep that group for any future manual
or scheduled writer. Do not enable either old command.

From repository root with the solver test image above and Flask dependencies
including pytest available to python, run the disposable rehearsal.

```sh
scripts/test-prediction-publication.sh
make test
```

The test exposes a temporary PostgreSQL 17 container on a random loopback port
and creates synthetic roles, owner, roster and history. It applies the private
V14–V17 migrations after V11–V13. No login is created by V14. Keep the writer group
separate from the API and never grant squad or migration access to the runner.

1. Capture the UTC observation time **before** fetching a single bootstrap and
   fixtures pair. Retain the immutable JSON bytes through scoring. Pass that
   bootstrap and checked cutoff to train_model when training. Duplicate
   player-round rows, missing rounds and mismatched totals stop training.
   Reconciliation cannot prove completeness of zero-minute records. Review
   extraction coverage separately. Training and HTTP must finish outside locks.
2. Pass the JSON pair to prediction_stage.stage with the run ID, full code SHA
   and independently trusted bundle digest. The digest covers metrics, training
   facts checksum, model, columns and encoders. Never trust a checksum supplied
   by the same untrusted download. Stage verifies a private copy before joblib
   loading. It rejects unseen categories, missing scores and invalid raw values.
   The existing minutes and availability rules still apply. The distribution
   guard requires three distinct results and at least 10% positive scores.
3. Review the initial digest of prediction_publish.roster from a read-only
   snapshot, including every unversioned row. Supply that separately approved
   digest only for the first publish. Do not calculate approval automatically.
   Preserve all existing IDs and positions. Missing players and position
   changes block publication. For additions, verify the official season, FPL ID,
   code, display name, position and club against the feed and check for conflicts
   with existing identities and saved references. Record approvals by private
   migration only. V16 approves Robinson (692). V17 approves Ezenwata (693), Kindon (694) and Scott (695). Neither migration inserts players.
   Review the additions in compare. Publication checks again under lock and
   inserts each approved, scored player with a fresh internal ID in the same
   transaction. Restore can remove only those new IDs while unreferenced.
   If a squad or history references one, stop and repair forward.
4. Pass the candidate and an idle, non-autocommit dedicated writer connection
   to prediction_publish.publish. The transaction locks writers, checks saved
   references, verifies prior state and rejects delayed candidates. Each new
   publication inserts one immutable V13 label. An exact replay returns the
   original timestamp without writes. An older historical version cannot
   replace the current one. The 64-character release hash fits both the column
   and the optimizer request. Observe publication logs for failed or skipped runs.
5. Keep one previous roster with scores and metadata in private.prediction_state.
   No model files or training facts are uploaded by this code. For a rehearsed
   rollback, stop writers and call prediction_publish.restore with an idle
   migration-owner connection and the exact bad version. It requires the current
   roster hash to match, restores prior values under the same lock, removes the
   bad label and verifies the previous context. Saved squad changes and queued
   jobs are independent. If drift is detected, stop and investigate from backup.

Before cutover, verify an encrypted restore, grants, TLS and trusted model provenance.
Apply private migrations through Flyway. Review a manual comparison before the first publication.

## Protected manual refresh

Use workflow_dispatch for comparison or reviewed manual publication. Keep the two legacy workflows disabled.
The manual job requires a public repository, protected main, a standard Linux
runner and the forecast-production environment restricted to the main branch.
No paid runner, persistent model storage or additional service is used.
The job stops after 25 minutes. A full attempt reads bootstrap, fixtures and
one summary per player with bounded retries. Run once in compare mode before
requesting publication. Each dispatch trains independently from checked data.
Never schedule the manual full training path for same-week polling.

Before dispatch, run the fixture rehearsal in a clean Python 3.11 environment
from flask-api. This requires neither credentials nor live data.

```sh
python -m pip install --only-binary=:all: -r requirements-refresh.txt
PYTHONPATH=. python tests/refresh_rehearsal.py
```

- Validate the restore-tested private migration sequence through V17. V15
  exposes the forecast deadline only for the matching prediction release.
  Recheck squad IDs, release state and API permissions before continuing.
- Provision a separate non-owner login in fpl_prediction_writer only. Require
  certificate verification with the provider CA. Configure INGEST_HOST,
  INGEST_PORT, INGEST_USER, INGEST_PASSWORD and INGEST_CA as environment
  secrets. Never reuse repository DB settings or API credentials.
- Dispatch compare from protected main. Unchecked history or ambiguous fixtures
  stop before training. Training reconciles history, writes a temporary model,
  pins its digest and verifies it on reload. Only the candidate JSON crosses
  steps, with a run ID, commit and SHA-256 check. Only the database step gets
  credentials. The comparison transaction is read-only. Review baseline, prior
  exclusions, price, club and name changes, score counts and target week.
- After review, set the environment variable FORECAST_PUBLICATION_SHA to the
  full approved main SHA. Dispatch publish with the compared baseline and
  target. This approves the baseline and week, not a byte-identical model from
  the earlier run. Live changes can produce a different candidate. The job
  rechecks the baseline under lock and replays the exact committed candidate.
  Clear the variable after the attempt. A failure after commit requires a
  context check before retry or rollback.
- Check authenticated owner context, an actual recommendation and retained
  results. The dashboard warns at the deadline or after 24 hours, whichever
  comes first. Missing metadata stays unknown. Review usage and recovery
  evidence before adding any automatic writer. A scheduled transition has
  not been validated by a manual dispatch.

## Bounded weekly publication

The repository variable FORECAST_SCHEDULE_ENABLED must equal true. Leave it unset
until a manual release, replay, recovery drill, live recommendation and free
allowance review have passed. Only scheduled events on protected public main
can use this path. Manual publication still requires its separate SHA approval.

At 05:23 and 17:23 UTC the same workflow verifies the current metadata,
fingerprint and roster in a read-only transaction. Scoring receives no database
credentials. It reads one bootstrap and fixture pair. A published week or
incomplete history stops before player summaries. Only the immediately following
week with newly checked history trains. It uses the original pair throughout.
Same-week price and injury changes require a manual review and dispatch.
There is no persistent model cache. This policy limits automatic updates to
one per new week and can leave the 24-hour stale warning visible between rounds.

Before writing, verify the same prior version and week again. Publication
rechecks the baseline under lock and replays the candidate. Missing releases,
drift, skipped weeks and unapproved additions require intervention. Never
bootstrap a first publication automatically. A failed run leaves the last
committed snapshot available. Check release state before retrying.

At most 62 scheduled attempts in a 31-day month, each capped at 25 minutes.
Two public requests on a normal skip, two plus one per player on a full run,
before bounded retries. No artifact uploads, paid runner or API wake-up.
Check the Actions run history for failures or missed dispatches and review
database usage and transfer each billing period. Cron times are approximate.
To stop, delete the repository variable and cancel any active scheduled job.
Confirm the current fingerprint and publication timestamp before recovery.
Keep the legacy workflows disabled. A successful scheduled skip verifies
dispatch only. Record the first real transition separately.

## Live market

Use the separate Live market workflow on protected public main. Apply private
Flyway V18 after an encrypted restore drill. Configure market-production for
main only with a dedicated login in fpl_market_writer only, session port 5432,
and INGEST_HOST, INGEST_USER, INGEST_PASSWORD and INGEST_CA environment secrets.
Dispatch twice and inspect private.live_feed and private.live_change. Verify
the publication fingerprint and saved picks before and after. The recorded
market19.json.gz contains projected public fields from 31 December 2026.

After reviewing free usage, set MARKET_SCHEDULE_ENABLED to true for hourly
bootstrap checks at minute 41 UTC and fixtures every fourth hour. Delivery
may lag. At most 744 scheduled polls per 31 days, five minutes each, no
artifacts or API wake-ups. Disable by removing the variable and cancelling
active polls. A failed transaction preserves both feeds. Do not copy market
prices into player or rescore from a poll. Owner reads are on demand under
My Team. Market and fixture warnings start after two and six hours respectively.
The change log keeps the last successful observation time and first sighting
of each changed price or week/kickoff pair. No exact change time is inferred.
