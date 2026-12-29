-- Private Flyway only. No login or membership is provisioned here.
CREATE ROLE fpl_prediction_writer NOLOGIN NOBYPASSRLS;
GRANT USAGE ON SCHEMA public, private TO fpl_prediction_writer;
GRANT SELECT (id, season, fpl_id, name, position, team, value, total_points, weekly_points,
              predicted_points, predicted_points_version),
      UPDATE (name, team, value, total_points, weekly_points, predicted_points, predicted_points_version)
ON public.player TO fpl_prediction_writer;
CREATE POLICY forecast_read ON public.player FOR SELECT TO fpl_prediction_writer USING (true);
CREATE POLICY forecast_update ON public.player FOR UPDATE TO fpl_prediction_writer
    USING (season = '2026-27') WITH CHECK (season = '2026-27');

-- One recovery image per season. Release rows retain small historical labels only.
CREATE TABLE private.prediction_state (
    season text PRIMARY KEY,
    metadata jsonb NOT NULL,
    roster_hash text NOT NULL,
    previous jsonb NOT NULL
);
ALTER TABLE private.prediction_state ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON private.prediction_state FROM PUBLIC, anon, authenticated, fpl_squad_reader;
GRANT SELECT, INSERT, UPDATE ON private.prediction_state, private.prediction_release TO fpl_prediction_writer;
CREATE POLICY forecast_state ON private.prediction_state TO fpl_prediction_writer
    USING (season = '2026-27') WITH CHECK (season = '2026-27');
CREATE POLICY forecast_release ON private.prediction_release TO fpl_prediction_writer
    USING (season = '2026-27') WITH CHECK (season = '2026-27');
GRANT EXECUTE ON FUNCTION private.prediction_fingerprint(text) TO fpl_prediction_writer;

-- Prevent concurrent roster changes, including inserts by out-of-band maintenance.
CREATE FUNCTION private.lock_prediction_roster() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    LOCK TABLE public.player IN SHARE ROW EXCLUSIVE MODE;
END
$$;

-- Check saved references without giving the publisher access to owner or job data.
CREATE FUNCTION private.publication_context(active text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
WITH refs AS (
    SELECT player_id AS id FROM public.team_players
    UNION SELECT unnest(previous_ids) FROM private.squad_history WHERE season = active
), snapshot AS (
    SELECT private.optimization_snapshot(user_id, active) AS data FROM private.hosted_owner
)
SELECT jsonb_build_object('version', data->'predictionVersion', 'week', data->'gameweek',
    'published', data->'publishedAt', 'excluded', data->'unusablePlayers',
    'missing', data->'squadMissingPredictions', 'prices', data->'squadMissingPrices',
    'valid', NOT EXISTS (
        SELECT FROM refs r LEFT JOIN public.player p ON p.id = r.id AND p.season = active
        WHERE p.id IS NULL
    ) AND NOT EXISTS (
        SELECT FROM private.squad_history h CROSS JOIN LATERAL jsonb_array_elements(h.lineup->'players') pick
        LEFT JOIN public.player p ON p.fpl_id = (pick->>'id')::bigint AND p.season = active
        WHERE h.season = active AND p.id IS NULL
    ))
FROM snapshot
$$;
REVOKE ALL ON FUNCTION private.publication_context(text), private.lock_prediction_roster()
    FROM PUBLIC, anon, authenticated, fpl_squad_reader;
GRANT EXECUTE ON FUNCTION private.publication_context(text), private.lock_prediction_roster()
    TO fpl_prediction_writer;
