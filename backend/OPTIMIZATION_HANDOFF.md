# Hosted optimization handoff

Branch `feature/optimization-engine`, for the release lead to review and integrate. Nothing here is pushed,
deployed or applied to a real database. The feature is off unless four separate things are done: apply the SQL,
apply the security patch, ship the solver in the image, and set `HOSTED_OPTIMIZATION_ENABLED=true`.

**Recommendation:** run the Python and CBC solver as a short-lived child process of the existing API. It met the
time and memory targets below. No second service, Redis or new paid dependency is needed.

## Architecture

```
Browser ── POST /api/v1/me/optimizations ──> API ── optimization_submit() ──> Postgres (job + input snapshot)
   │                                          │ wake
   │                                     one worker thread ── claim (lease) ──> Postgres
   │                                          │ JSON over stdin
   │                                     python3 fpl_solver.py ──> cbc
   │                                          │ JSON over stdout, checked again in Java
   └── GET /{jobId} once a second <────── finish (needs the live lease and unchanged squad)
```

- Recommendations only. No code path here writes squads, history or players.
- The worker sleeps until a submission, a cancellation or a check on unfinished work wakes it. It does not poll the database while idle, so a free host can still sleep.
- One solve runs at a time. A unique index enforces this across overlapping deployments.
- The whole input is stored with the job. A retry after a crash solves the same data.

## What exists today, and what changes

| | Local stack (unchanged) | Hosted (new) |
|---|---|---|
| Entry | `POST /api/v1/team/optimize?userId=` | `POST /api/v1/me/optimizations`, owner from the token |
| Queue | Redis list, Lua scripts, 90 minute TTL | Postgres rows with leases, 90 minute retention |
| Worker | `OptimizationWorker` polling every 500 ms | `hostedOptimizationWorker`, woken by requests |
| Solver | Flask `/api/optimize`, PuLP and CBC | `solver/fpl_solver.py`, standard library and CBC |
| Result page | `TeamManagement.js` | `HostedOptimizer.jsx`, same results component and CSS |

All local classes are `@Profile("!hosted")`. Redis is still used by `JobService`, `CacheConfig`, the Flask cache and
gameweek jobs, the assistant service, Compose, the Kubernetes overlays and CI. None of that was touched.

The new solver follows `flask-api/optimize_core.py`, with these deliberate differences:

| Reference behaviour | Hosted behaviour |
|---|---|
| Ignores the saved squad. Transfers are paired up afterwards without rechecking budget or clubs | Solves transfers against the saved squad, bank, club limits and transfer limit |
| A missing prediction becomes the season total | The player is left out and counted. A missing prediction for an owned player blocks the run |
| Five formations. An unknown one silently becomes 3-4-3 | All eight legal formations. An unknown one is rejected |
| Maximises all 15 players equally | Maximises the XI plus the doubled captain. The bench only breaks near ties |
| Prices as floating point | Integer tenths of a million |

## Completed

- Best XI, bench order, captain and vice-captain for the saved squad.
- Transfer suggestions within a limit of 0 to 15 and a bank balance, and new squads within a budget.
- Fixed or automatic formation, locked and excluded players (API only), and clear infeasible results.
- Comparison with the current lineup when a synced lineup exists, and with the best lineup without transfers.
- Queue, leases, heartbeats, retries, cancellation, superseding, expiry, cleanup and crash recovery.
- The original "Optimized Predictions" tab, "Optimize Team" button, settings and results, on desktop and mobile.
- Resume after reload or on another device through `latestJob`. Nothing is kept in browser storage.

## API

Every route needs a Supabase bearer token. The owner is always the token subject.
With the flag off, or the solver missing from the image, all routes return 404 and the tab stays "Unavailable".
`GET /api/v1/me/squad` gains `"optimizationEnabled": true` only while the feature is available.

`GET /api/v1/me/optimizations` returns the values a request must echo, plus the latest job:

```json
{"season":"2026-27","squadRevision":3,"predictionVersion":"fixture-v1","gameweek":null,"publishedAt":null,
 "bankTenths":15,"squadSize":15,"squadShape":{"GK":2,"DEF":5,"MID":5,"FWD":3},"squadMissingPredictions":0,
 "squadMissingPrices":0,"unusablePlayers":0,"latestJob":null}
```

`POST /api/v1/me/optimizations` needs an `Idempotency-Key` of 8 to 64 letters, digits, `_` or `-`:

```json
{"mode":"TRANSFERS","formation":"AUTO","maxTransfers":1,"bankTenths":15,"season":"2026-27","gameweek":null,
 "predictionVersion":"fixture-v1","squadRevision":3,"lockedPlayerIds":[],"excludedPlayerIds":[]}
```

| Field | Rule |
|---|---|
| `mode` | `LINEUP`, `TRANSFERS` (needs `maxTransfers`) or `NEW_SQUAD` (needs `budgetTenths`) |
| `formation` | `AUTO` or one of `3-4-3 3-5-2 4-3-3 4-4-2 4-5-1 5-2-3 5-3-2 5-4-1` |
| `bankTenths` | Optional once a confirmed sync has saved it. Otherwise required for `TRANSFERS` |
| Unknown fields, including `userId` | 400 |

It returns 202 with the job. `GET /{jobId}` returns the same shape. `POST /{jobId}/cancel` is safe to repeat.

```json
{"jobId":"0b9d1c52-5f0e-4a53-9d0c-1f5a3b8e7c11","status":"completed","request":{"mode":"TRANSFERS"},
 "season":"2026-27","gameweek":null,"predictionVersion":"fixture-v1","predictionsPublishedAt":null,"squadRevision":3,
 "attempts":1,"createdAt":"…","startedAt":"…","finishedAt":"…","expiresAt":"…","errorCode":null,
 "result":{"mode":"TRANSFERS","formation":"4-4-2","startingXi":["11 players"],"bench":["4 players, goalkeeper first"],
  "captainId":12,"viceCaptainId":7,"predictedPoints":44.77,
  "comparison":{"currentLineupPoints":null,"currentSquadBestPoints":38.49},
  "transfers":[{"out":{"id":4},"in":{"id":12},"costTenths":5}],
  "budget":{"limitTenths":1000,"squadValueTenths":990,"remainingTenths":10,"bankTenths":15,"bankSource":"REQUEST",
            "saleValues":"LISTED_PRICE_ESTIMATE"},
  "data":{"unusablePlayers":0,"availability":"NOT_RECORDED"}}}
```

Players are shortened above. Each has `id, name, position, team, priceTenths, totalPoints, predictedPoints`.

Errors are `{"code","message"}` and never contain exception text:

| Status | Codes |
|---|---|
| 400, 413 | `INVALID_REQUEST`, `IDEMPOTENCY_KEY_REQUIRED`. The body limit is 8 KiB |
| 401, 403 | Not signed in, or not linked to a squad |
| 404 | `JOB_NOT_FOUND`, identical for missing, malformed, expired and other owners' jobs |
| 409 | `SQUAD_CHANGED`, `SEASON_MISMATCH`, `PREDICTIONS_CHANGED`, `GAMEWEEK_CHANGED`, `PREDICTIONS_UNAVAILABLE`, `SQUAD_PREDICTIONS_MISSING`, `SQUAD_PRICES_MISSING`, `SQUAD_INCOMPLETE`, `IDEMPOTENCY_KEY_REUSED` |
| 422 | `BANK_REQUIRED`, `UNKNOWN_PLAYER` |
| 429, 503 | `TOO_MANY_JOBS` (20 kept per owner in 90 minutes), `QUEUE_UNAVAILABLE` |
| `errorCode` on a job | `INFEASIBLE`, `SOLVER_TIMEOUT`, `SOLVER_FAILED`, `WORKER_LOST`, `INVALID_INPUT`, `INTERNAL`, `EXPIRED`, `CANCELLED`, `SUPERSEDED`, `SQUAD_CHANGED` |

## Job states

| From | To | When |
|---|---|---|
| (new) | `queued` | Accepted. An unfinished older job becomes `cancelled` with `SUPERSEDED` |
| `queued` | `running` | Claimed with a 90 second lease, renewed every 22 seconds |
| `running` | `completed` | The live lease and attempt match, and the squad revision is unchanged |
| `running` | `failed` | Infeasible, timed out after 110 seconds, the squad changed, or three attempts were used |
| `running` | `queued` | Solver crash (short backoff), clean shutdown (at once) or lapsed lease (after a hard kill) |
| `queued`, `running` | `cancelled` | The owner cancels. The solver is killed |
| `queued`, `running` | `expired` | Still unfinished 90 minutes after submission |
| any finished state | deleted | 90 minutes after finishing, during the next claim or submission |

A worker that lost its lease gets `stale` and cannot publish.

## Database proposal

| File in `backend/proposals/optimization/` | Purpose |
|---|---|
| `optimization_jobs.sql` | Two private tables, indexes, functions and grants. Needs V12 first. No version number assigned |
| `record-predictions.sql` | Labels a prediction refresh with its gameweek. Run by the ingestion role |
| `rollback.sql` | Removes everything above and nothing else |
| `security.patch` | Route, CORS and CSRF changes for `HostedSquadSecurity` |

- `private.optimization_job` holds the request, input snapshot, lease, result and a safe error code. The snapshot is deleted
  when the job finishes. No tokens, email addresses or exception text are stored.
- `private.prediction_release` maps a season and model version to a gameweek and time, with a fingerprint of the exact
  numbers. Refreshing the numbers without relabelling shows "not recorded" instead of an old date.
- Row level security is on, with no policies. `anon`, `authenticated` and `fpl_squad_reader` have no table access.

**Permissions.** `fpl_squad_reader` gets `EXECUTE` on seven functions: `optimization_context`, `_submit`, `_find`, `_cancel`,
`_claim`, `_heartbeat` and `_finish`. They are `SECURITY DEFINER` with a fixed `search_path`, like V12. The login keeps
`default_transaction_read_only = on`, and the app opens a read-write transaction only around these calls.
The ingestion role needs `INSERT, UPDATE, SELECT` on `private.prediction_release`, `EXECUTE` on
`private.prediction_fingerprint(text)` and `USAGE` on `private` to run `record-predictions.sql`. Those grants are not in the SQL.

## Settings

| Variable or property | Default | Meaning |
|---|---|---|
| `HOSTED_OPTIMIZATION_ENABLED` | `false` | Runtime switch. No rebuild needed |
| `HOSTED_SQUAD_ENABLED` | existing | Must be `true` at build time. The new beans depend on it |
| `FPL_SEASON` | `2026-27` | Existing. Must match `player.season` |
| `hosted.optimization.python`, `.script`, `.cbc` | `/usr/bin/python3`, `/app/solver/fpl_solver.py`, `/usr/bin/cbc` | Solver paths |
| `hosted.optimization.lease-seconds`, `.timeout-seconds` | `90`, `110` | Lease and hard solver limit |

There is no new frontend variable. The page follows `optimizationEnabled`.

## Packaging

`backend/Dockerfile.hosted` is unchanged. It needs two edits in the final stage, as `backend/solver/Dockerfile.bench` shows:

```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends wget ca-certificates zlib1g python3 coinor-cbc && rm -rf /var/lib/apt/lists/*
COPY solver/fpl_solver.py ./solver/
```

Apply the security patch from the repository root with
`git apply --directory=backend backend/proposals/optimization/security.patch`.
Install `python3`, not `python3-minimal`, which lacks the `json` module.

## Benchmark

Measured on 24 December 2026 with the native image and `backend/solver/Dockerfile.bench`: 512 MiB with no swap, 0.1 CPU
(`cpu.max 10000 100000`), Postgres 17 beside it, on an Apple Silicon Mac under Docker Desktop. Players are synthetic.
Each row is one run of 12 solves across `TRANSFERS` and `NEW_SQUAD`, plus one `LINEUP`. The page's one second polling is included.
Health, readiness and job requests ran once a second throughout. Several isolated stacks ran at the same time. With 12 samples, p95 equals the maximum.

**The Mac's own speed varied about four times.** Containers ran slower when the Mac was otherwise idle, probably because
macOS moves them to its slower cores. The calibration column is the typical CPU time for one fixed loop under the same
quota, so higher means a slower host. Rows marked "earlier build" predate the last worker fixes. They use the same
solver model and are kept because they are the worst results seen.

| Players, CPU | Calibration | Solve median / max | End to end median / max | Correct |
|---|---|---|---|---|
| 600, 0.1 | 0.22 s | 1.4 / 2.7 s | 2.1 / 3.3 s | 13 of 13 |
| 700, 0.1 | 0.25 s | 1.6 / 2.5 s | 2.1 / 3.2 s | 13 of 13 |
| 800, 0.1 | 0.24 s | 1.7 / 3.4 s | 2.1 / 4.1 s | 13 of 13 |
| 800, 0.1, slow host, earlier build | 0.59 s | 5.1 / 9.4 s | 6.1 / 10.0 s | 13 of 13 |
| 800, **0.05** | 0.56 s | 14.3 / 26.6 s | 14.8 / 27.5 s | 13 of 13 |
| 800, **0.05**, slow host, earlier build | 0.89 s | 25.9 / 48.6 s | 27.2 / 49.1 s | 13 of 13 |

"Correct" means the answer obeyed every rule and matched an unthrottled solve of the same data. Separate tests compare the
solver with exhaustive search and with `optimize_core.py`.

| Same rows | Readiness during solves: median / p95 / max | Job polls: median / p95 / max | Failed |
|---|---|---|---|
| 600 | 0.002 / 0.09 / 0.18 s | 0.011 / 0.18 / 0.19 s | 0 |
| 700 | 0.002 / 0.09 / 0.10 s | 0.005 / 0.15 / 0.30 s | 0 |
| 800 | 0.002 / 0.10 / 0.17 s | 0.011 / 0.18 / 0.31 s | 0 |
| 800, slow host, earlier build | 0.15 / 0.52 / 0.86 s | 0.24 / 0.67 / 0.89 s | 0 |
| 800, 0.05 CPU | 0.39 / 1.30 / 3.70 s | 0.69 / 1.80 / 3.90 s | 0 |
| 800, 0.05 CPU, slow host, earlier build | 0.50 / 1.38 / 1.90 s | 0.89 / 1.99 / 2.89 s | 0 |

CPU used per solve was 0.07 to 0.36 s in the first three rows and up to 2.5 s in the slowest.

| Memory, highest across all rows | |
|---|---|
| Charged to the container, sampled every 20 ms | 112 MiB of 512 |
| All processes added up, counting shared pages twice | 224 MiB |
| API process | 196 MiB resident |
| Python / CBC | 12 MiB / 19 MiB |
| Out-of-memory events | 0 |

The charged figure can miss program files already cached by an earlier container. Use 224 MiB for planning.

| Start to ready, three rounds back to back | Round 1 | Round 2 | Round 3 |
|---|---|---|---|
| `main` without this change | 19.7 s | 24.3 s | 42.7 s |
| This branch, flag off | 16.2 s | 34.4 s | 37.5 s |
| This branch, flag on | 12.6 s | 31.0 s | 56.5 s |

Host speed drifted during this test, so these rounds are noisy and the order changes each time. They show no consistent
startup cost, but cannot rule out one of several seconds. An earlier build was just as mixed: `main` took 18.9, 51.0 and
55.5 s, and flag on took 15.6, 58.6 and 56.5 s. Measure this on the real host.

| Interruption, 800 players, 0.1 CPU | Result |
|---|---|
| Cancel during a solve | Answered and solver gone within 0.2 s (1.3 s on a slow host) |
| Solver killed | Retried and correct on the second attempt, no processes left over |
| `docker stop` during a solve, then start | Ready after 13 s. Same job correct 18 s after the stop (59 s on a slow host) |
| `docker kill` during a solve, then start | Ready after 17 s. Same job correct 95 s after the kill, mostly the 90 s lease |

**Limits of this evidence**

- It ran on ARM. The production host is probably x86 with shared cores, and was not measured. The 0.05 CPU rows show the
  margin: answers stay correct within the 110 second limit, but on a slow host some miss the 30 second goal.
- An earlier 0.05 CPU run showed some requests near 10 seconds. They came from name lookups in the probe container. After
  moving the lookup out of the timing, about 1,270 requests at 0.05 CPU had none over 3.9 seconds.
- At 0.025 CPU the app did not become ready within 180 seconds, so that setting has no solver result.
- Synthetic players may be easier or harder to solve than real ones.

**Why Python and CBC:** they met the goals at 0.1 CPU, used about 31 MiB while solving, and return proven optimal answers.
The image grew from 278 MB to 332 MB. A Java solver or a separate service was therefore not built or measured.

## Reproduce

Needs Docker. Everything runs in throwaway containers with synthetic data.

```bash
./scripts/test-optimization.sh
```

```bash
./scripts/benchmark-optimization.sh
```

The first benchmark run builds the native image, which took several minutes here. Options are environment variables:

| Option | Meaning |
|---|---|
| `SIZE=800` | Number of players |
| `CPU_QUOTA=5000` | 0.05 CPU. The default 10000 is 0.1 |
| `PHASES="cold warm cancel recovery"` | Which parts to run |
| `BASELINE_IMAGE=name` | Adds another image to the cold start comparison |
| `SKIP_BUILD=1`, `RESULTS=file` | Reuse images, keep the raw JSON lines |

The browser journey signs in through a stand-in auth service and drives the unmodified hosted bundle against the real
native app, on desktop and phone sizes. It needs a Chromium binary and `npm ci` in `frontend`:

```bash
PHASES=browser CHROME=/path/to/chromium SHOTS=/tmp/shots ./scripts/benchmark-optimization.sh
```

## Test results

| Command | Result |
|---|---|
| `cd backend && ./mvnw -o test -q` | 135 passed |
| `cd frontend && CI=true npm test -- --watchAll=false` | 57 passed |
| `cd frontend && node check-hosted.mjs` | 3 passed |
| `python -m pytest` in a Linux container | 103 passed |
| `./scripts/test-optimization.sh` | 52 passed, then the rollback check |
| `./scripts/test-hosted-owner.sh` | Passed |
| Browser journey, desktop and phone | Passed |
| `make test` on this Mac | **Stops at pytest.** PuLP bundles an Intel-only CBC and this Mac has no Rosetta. The failing test and `optimize_core.py` are unchanged from `main`, where it fails here too. It should be run on Linux CI |

## Known gaps

- **Injuries and availability** are not in the database, so nothing about them is claimed. The page says so.
- **Selling prices** are not recorded. Sales use listed prices and are labelled as estimates.
- **Free transfers** are not recorded. The owner enters a limit. Points hits for extra transfers are not modelled.
- **Prediction gameweek** shows as "not recorded" until ingestion runs `record-predictions.sql`.
- **Current lineup points** need a squad synced after V12, because older saves have no lineup.
- Locked and excluded players work in the API and tests but have no control on the page.
- After a hard kill, a job waits for its lease to lapse before retrying. A clean stop hands it back at once.
- With overlapping deployments, a sleeping new instance picks up a handed-back job when a page next checks it. If no page
  is open, the job waits for the next visit or expires.

## Rollout and rollback

1. Review and apply `optimization_jobs.sql` as a private migration. Nothing uses it yet.
2. Apply `security.patch`, change the hosted Dockerfile, and deploy with the flag off. Check readiness and memory.
3. Deploy the frontend. The tab still shows "Unavailable".
4. Set `HOSTED_OPTIMIZATION_ENABLED=true`. Run each mode once as the owner, reload during a run, and cancel one.
5. Have ingestion label prediction refreshes.

To roll back, set the flag to `false` and restart. The tab closes and the rest of the app is unaffected. If the database
must be cut off at once, run the `REVOKE` from `rollback.sql`. Run the whole file only to remove the schema.

## Left for the release lead

- [ ] Review the SQL, assign its private version, back up and apply it.
- [ ] Review and apply `security.patch`, and confirm the CORS origin.
- [ ] Add the solver to `Dockerfile.hosted`, then measure on the real x86 host. See the limits above.
- [ ] Grant the ingestion role access to `prediction_release` and call `record-predictions.sql` after each refresh.
- [ ] Add a CI job that runs `./scripts/test-optimization.sh`. Workflows were not edited.
- [ ] Confirm that a request can wake the sleeping host and that no uptime ping is added.
- [ ] Decide whether 90 minute retention and 20 jobs per owner are acceptable.
