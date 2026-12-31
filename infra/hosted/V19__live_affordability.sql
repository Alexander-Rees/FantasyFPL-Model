-- Overlay listed prices on owner reads only. Never change optimization_snapshot or stored jobs.
CREATE OR REPLACE FUNCTION private.optimization_context(subject uuid, active_season text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    WITH owner AS MATERIALIZED (
        SELECT user_id, private.optimization_snapshot(user_id, active_season) AS data
        FROM private.hosted_owner WHERE auth_subject = subject
    )
    SELECT o.data - 'players' - 'squad' - 'currentLineup'
        || jsonb_build_object('forecastDeadline', s.metadata->>'deadline',
            'livePrices', (
                SELECT jsonb_build_object('checked', f.checked, 'byPlayer',
                    (SELECT jsonb_object_agg(p.id, item->'price')
                     FROM jsonb_array_elements(f.payload->'players') item
                     JOIN public.player p ON p.season = f.season AND p.fpl_id::text = item->>'id'))
                FROM private.live_feed f
                WHERE f.season = active_season AND f.kind = 'market'),
            'latestJob', (SELECT private.optimization_view(j) FROM private.optimization_job j
            WHERE j.user_id = o.user_id AND (j.finished_at IS NULL OR j.expires_at > clock_timestamp())
            ORDER BY j.seq DESC LIMIT 1))
    FROM owner o LEFT JOIN private.prediction_state s ON s.season = active_season
        AND s.metadata->>'release' = o.data->>'predictionVersion'
        AND s.metadata->'target' = o.data->'gameweek'
        AND (s.metadata->>'published')::timestamptz = (o.data->>'publishedAt')::timestamptz
$$;
