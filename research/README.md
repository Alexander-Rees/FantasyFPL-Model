# Historical baselines

Run locally from this directory with Python 3.11. The first build downloads missing inputs.
Subsequent builds can omit --fetch and run offline.

    uv run --no-project --python 3.11 --with duckdb==2.0.1 --with-requirements ../flask-api/requirements-refresh.txt python -m unittest -q
    uv run --no-project --python 3.11 --with duckdb==2.0.1 python history.py --fetch

The pinned [Vaastav FPL archive](https://github.com/vaastav/Fantasy-Premier-League/tree/7ca01d3821a68ced454cd1f2195be40ed697629b)
includes the MIT licence and source notes. Keep those, raw CSVs, SHA-256 audit, normalized
data, DuckDB and Parquet under ~/FPL-Research. Compare two builds and review counts
before copying only processed/summary.json to frontend/src/components/hosted/historySummary.json.

Players are season-local. Exclude unscored postponements and managers, collapse identical
duplicates and reject conflicting ones. Combine doubles before computing both averages.
Require five observed prior player rounds and a three-hour gap after the player's latest
prior kickoff before the round's first kickoff. This chronological proxy cannot prove
deadline availability. Archived xP may be post-match and is never used. Missing rows and
blanks are omitted. Recorded zero minutes count. The observed cohort can include inactive
players, so low error need not mean good selections. Study seasons separately because
rules and coverage change. Keep 2025-26 out of tuning.

The production fixture poll separately attempts a snapshot after committing market data.
A matching release and deadline, valid publication, complete roster mapping and recent
poll are required. The last accepted observation before deadline minus five minutes UTC
wins. Delays can leave gaps. Sideline Quant minutes retain their separate publication
timestamps and must be checked against the same cutoff before comparison. Never grade
against unchecked results. Only counts, dates and a release prefix reach the owner UI.

## Local evaluation

Use Python 3.11 with ../flask-api/requirements-refresh.txt. Run from research after the historical build with the same dependencies as the tests.

    python sides.py
    python walk.py > ~/FPL-Research/run1.jsonl
    python walk.py > ~/FPL-Research/run2.jsonl
    python summarize.py ~/FPL-Research/run{1,2}.jsonl > ~/FPL-Research/replaySummary.json

Review the aggregate before copying replaySummary.json to frontend/src/components/hosted.
The report requires identical hashes and results for all seasons. replay.py retains the
original two-season run. Keep 2025-26 out of tuning. Score the last eight observed rounds
(GW40–47 in 2019-20). Each refit uses only earlier rounds including previous test results.
Three hours between rounds is a completion proxy. Historical correction and official check
times are unknown. This is a retrospective observed-player cohort, not a deadline roster.

Use production shifted features, encoders, recency weights and forest settings on eligible
earlier rows. Sum doubles and lag club, position and value. No current transfers or ownership,
serving overrides or archived xP. Availability is constant. Score players with five prior
rounds and prior minutes. Before 2020-21 use a constant unknown position and reconstruct
season-local clubs from opponents before lagging. Freeze expected-stat columns at zero
through 2022-23 because they are absent or partially populated. Compare methods within a
season. Feature coverage and scoring rules vary across seasons.

For 2022-23 onward audit each team separately. Sum player xG, exclude managers and require
11 starts. Compare with at least two unanimous full-match opponents’ xGC. Allow 0.005 per
positive player value plus 0.005 for the opposing total, capped at 0.03. Exclude missing,
disputed or discrepant values. Exact 990 minutes is unreliable with substitutions.
Early 2022-23 has 272 sides with zero starts and zero xG. The two statistics share a source,
so agreement checks internal consistency only. Keep team totals out of training.

After the deadline, use a trusted read-only export of a single private.forecast_snapshot
row as JSON. Run python score.py /private/path/to/row.json locally after official checks.
Use encrypted storage for the input and results. The command keeps versioned JSON
inputs under ~/FPL-Research/results with local owner permissions. It checks release timing,
fixture sides and player codes, pairs numeric estimates and uses official round totals
once even in doubles. Missing results or rescheduled fixtures require manual review.

## Dated 2023–24 development pilot

Use a separate Python 3.11 environment with requirements-panel.txt. Build the archive above first. From research run

    python fetch_panel.py
    python -m unittest -q
    python panel.py ~/FPL-Research/pilot-a
    python panel.py ~/FPL-Research/pilot-b
    for w in 28 29 30; do cmp ~/FPL-Research/pilot-{a,b}/$w.csv || exit 1; done

Only the pinned Vaastav revisions dated February 14 and 22 and March 7, 15
and 20 UTC are used for roster, availability, markets and fixtures. These
precede GW25, 26, 28, 29 and 30 respectively. They can be stale. Missing
next-round chance defaults to 100%. Never use ep_this, ep_next or xP.
Prior completed player stats are from the audited season archive and may
include later corrections. A revision date does not prove original provider
publication time. This is retrospective development evidence only.

Require five observed prior rounds and some minutes, include subsequent zeros
and infer blanks from dated slates. Refuse mismatched fixture sets. Train on
25 and 26, then add each scored week before the next refit. GW27 contributes
past stats only. No random split, tuning or promotion. Keep 2024–25 for a
locked comparison and 2025–26 outside development. Phase 5A already examined
late-season aggregates, so reserve genuinely unseen future rounds separately.

* Weighted uses a three-fixture half-life, nine prior minutes worth 0.25
  points and projected exposure. Minutes, start and 60-minute frequencies
  are separate shared estimates. Report weekly minutes and single-fixture
  start Brier score. No historical external minutes are assumed.
* Statistical sums per-fixture contributions under 2023–24 scoring only.
  Two matches of shrinkage for event rates, equal actual and expected attack
  weights, five matches of shrinkage towards 1.5 goals for club rates.
  Compare venue alone, a linear FDR adjustment and past goals with venue.
  Team xG is excluded. Poisson clean sheets assume full exposure for 60+
  players. Concessions and saves approximate exposure conditional on playing.
  Check mean squared Pearson residual against one and clean frequency against
  observations. Small samples and correlated sides limit interpretation.
* Core uses the production forest settings and shifted feature list on this
  short panel. Forest and histogram share additional dated features. Production
  training defaults availability and market fields, while serving can use
  live values and overrides. Keep dated inputs separate and omit overrides.
  Remove each named group from histogram boosting independently. Minutes removal
  retains cumulative history, fixture removal retains venue and match count.
  Timings give fit seconds, predict seconds and cumulative process peak RSS
  (bytes on macOS, KiB on Linux), not isolated model allocations.

Each week maximize prior points per game for a shared £100m squad of 15
with position quotas and three per club. Enumerate legal formations by
forecast, grade raw XI and captain separately and measure bench loss against
the best legal XI in that squad. No autosubs, transfers or chips. Top ten
is unrestricted. Price groups are £2 bins indexed from zero, prediction
bands are floored points. Bias is predicted minus actual. Keep CSVs and
JSON reports private. Never publish row-level data or promote a pilot winner.

The initial local LightGBM experiment is suspended under
[GHSA-fhjh-xqqj-cjf5](https://github.com/advisories/GHSA-fhjh-xqqj-cjf5).
The runnable comparator is scikit-learn HistGradientBoostingRegressor with
early stopping disabled. Keep its reports distinct from LightGBM. Revisit
LightGBM only after a patched release passes dependency review.

## Locked 2024–25 evaluation

Use the panel environment and audited archive above, then run

    python holdout.py --fetch
    python holdout.py ~/FPL-Research/locked-a
    python holdout.py ~/FPL-Research/locked-b
    for f in players sides; do cmp ~/FPL-Research/locked-{a,b}/$f.csv || exit 1; done

Freeze all estimators after GW7–14 and 16–22. Exclude GW15 because a dated
fixture was postponed, GW23 because no suitable snapshot was found and GW24
because a club change broke player-fixture agreement. Score GW25–30 together.
Previous weeks update rolling features only, never the fitted parameters.
Exclude managers. Goalkeepers receive ten points per goal under this season's
rules. Keep 2025–26 untouched. Do not select settings on the six test rounds.

Use one training observation per club-fixture. Fit an intercept and nonnegative
slope on logit Poisson clean probability by summed binary log loss plus
5 times squared distance from (0,1). Only change the clean-sheet component,
summing probabilities over scheduled fixtures before applying player-specific
60-minute probability, availability and position points. Compare paired Brier
score (primary), log loss, decile reliability and downstream points MAE against
the unmodified model. Use the same squad, decisions and exclusions throughout.
This retrospective test uses final corrected prior stats. Small weekly samples
and dependence within matches limit inference. Keep reports private.

## GW20 private shadow capture

Use the panel environment, an absolute FPL_CBC path to a working CBC binary
and two fresh directories outside git. From research run

    python shadow.py ~/FPL-Research/shadow/input-a ~/FPL-Research/shadow/results-a
    python shadow.py ~/FPL-Research/shadow/input-a ~/FPL-Research/shadow/repeat-a

An absent input directory fetches official bootstrap, fixtures and checked
event summaries. Never overwrite an earlier observation. Compare players.csv,
fixtures.csv and teams.json byte for byte. Only use complete outputs with a
manifest generated before the deadline minus five minutes. Confirm gw=20,
checked=19 and provisional=false before treating a run as the final GW20
candidate. The tool has no production writes. Keep raw and derived rows private.

These are prospective experimental variants. One fixture per player in checked
history is required because the live endpoint reports combined round totals.
Require five observed rounds and prior minutes. Unknown projections stay blank.
Use roster eligibility and next-round chance, never official ep_next as an input.
Provisional runs may include current news and prices but exclude unfinished
round statistics. Mean minutes and start, cameo, absence and 60-minute chances
are recency estimates with availability adjustment. They are individual
marginals, without joint team rotation or automatic substitutions.

The statistical model includes historical defensive contribution awards and
ten-point goalkeeper goals. The clean-sheet variant uses the frozen 2024–25
logit coefficients. The layered model allocates the opponent-adjusted goal
line across covered players by exposure and attacking rates, assuming 75% of
goals assisted. Penalty duties are implicit in xG. The histogram experiment
uses only shifted current-season event statistics, so differs from the dated
panel. All five teams use the hosted solver with a £100m limit, automatic
formation and the same eligible pool. Reported points exclude bench weight.
