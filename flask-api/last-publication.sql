-- psql -XAtq -v ON_ERROR_STOP=1 -v season=2026-27 -f last-publication.sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
WITH current_scores AS (
    SELECT min(predicted_points_version) AS version
    FROM public.player WHERE season = :'season'
    HAVING count(*) = count(predicted_points_version)
       AND count(*) = count(predicted_points)
       AND count(DISTINCT predicted_points_version) = 1
)
SELECT r.version FROM private.prediction_release r JOIN current_scores USING (version)
WHERE r.season = :'season' AND r.fingerprint = private.prediction_fingerprint(:'season');
ROLLBACK;
