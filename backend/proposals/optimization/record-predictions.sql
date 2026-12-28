-- PROPOSAL ONLY. Run by the ingestion role right after a prediction refresh commits.
-- psql -v season=2026-27 -v gameweek=17 -f record-predictions.sql
INSERT INTO private.prediction_release(season, version, gameweek, fingerprint)
SELECT :'season', min(predicted_points_version), :gameweek, private.prediction_fingerprint(:'season')
FROM public.player WHERE season = :'season'
HAVING count(DISTINCT predicted_points_version) = 1
ON CONFLICT (season, version) DO UPDATE
SET gameweek = excluded.gameweek, published_at = clock_timestamp(), fingerprint = excluded.fingerprint;
