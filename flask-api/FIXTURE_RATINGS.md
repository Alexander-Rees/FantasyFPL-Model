# Experimental opponent difficulty

Fixture checks compute six rounds of separate attacking and clean-sheet
difficulty. A blank has no rating. Doubles keep one pair per match. Official
FPL difficulty appears first. These indicators have no role in the optimizer.

The model uses checked scores, or team xG for and against when every training
match supplies xg_h and xg_a. The public fixtures currently supply goals.
Home and away league rates have ten prior matches at 1.4 goals. Divide scoring
and concessions by the relevant venue average, then adjust each observation
for the opponent's season strength bounded to 0.7–1.3. Add four neutral matches
to each window. Blend season, last five and last ten at 50%, 30% and 20%.
The windows intentionally overlap. Each additional rest day relative to the
opponent gives 2% up to 6%, with rest capped at seven days. Unknown rest is neutral.

For the next round only, a confirmed injured or suspended regular with 0%
availability and at least 60% starts after five matches reduces the opposing
team's relevant strength. Keeper and defender losses raise expected concessions.
Midfield and forward losses reduce attacking output. The available reserve
with the most starts below the regular threshold is a proxy for cover.
Scale by 8% of the start-share gap, capped at 8% per absence and 12% per side.
Never multiply by player minutes. No player forecasts change.

Attack difficulty uses the reciprocal of adjusted opponent concessions.
Clean-sheet difficulty uses adjusted opponent scoring. Both convert ratios
to bands 1–5 with thresholds 0.75, 0.92, 1.08 and 1.25. One is easiest.

## Retrospective comparison

From flask-api run
`python compare_difficulty.py /private/path/recording.json --first 13 --last 18`
with a local JSON pair of official bootstrap and fixture responses. Score each
week using only earlier rounds with kickoff at least three hours before its
deadline. The season-only comparison removes recent-window blending.
Compare Pearson correlation of difficulty with negative goals scored and
with conceding at least once. Positive is better. Historical availability is
omitted. A later recording can contain corrected scores and revised official
difficulty, so these are retrospective diagnostics, not frozen point-in-time
results. Do not select or promote a model solely on this short sample.
