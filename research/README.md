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

Use Python 3.11 with ../flask-api/requirements-refresh.txt. Run python replay.py after
the historical build. Compare CSV hashes and printed aggregates on two runs before
copying the two JSON objects into the replaySummary.json array. Keep 2025-26 out of
tuning. The last eight rounds of each season are expanding-window tests, so earlier
test outcomes enter later fits. We require three hours between rounds as a proxy
for completion. Official check times and historical revisions are unavailable.

This reuses production shifted features, encoders, recency weights and forest settings.
Fit all eligible earlier rows, with doubles summed, team, position and value lagged,
no current transfers or ownership and constant availability. Score observed players
with five prior rounds and prior minutes. No serving overrides or archived xP.
Run python sides.py for local fixture sides. Only retain summed player xG on rows
with complete fields and exactly 990 team minutes. This conservative screen drops
most matches including ordinary substitutions. Never use as an official team feed.

After the deadline, use a trusted read-only export of a single private.forecast_snapshot
row as JSON. Run python score.py /private/path/to/row.json locally after official checks.
Use encrypted storage for the input and results. The command keeps versioned JSON
inputs under ~/FPL-Research/results with local owner permissions. It checks release timing,
fixture sides and player codes, pairs numeric estimates and uses official round totals
once even in doubles. Missing results or rescheduled fixtures require manual review.
