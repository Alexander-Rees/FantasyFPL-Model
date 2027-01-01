ALTER TABLE private.live_feed DROP CONSTRAINT live_feed_kind_check,
    ADD CONSTRAINT live_feed_kind_check CHECK (kind IN ('market','fixtures','minutes','performance'));
ALTER POLICY feed_write ON private.live_feed USING (kind <> 'performance') WITH CHECK (kind <> 'performance');

CREATE TABLE private.forecast_snapshot (
    season text NOT NULL CHECK (season='2026-27'),
    gameweek int NOT NULL CHECK (gameweek BETWEEN 1 AND 38),
    deadline timestamptz NOT NULL,
    observed timestamptz NOT NULL,
    captured timestamptz NOT NULL CHECK (observed <= captured AND captured < deadline - interval '5 minutes'),
    metadata jsonb NOT NULL,
    predictions jsonb NOT NULL,
    facts jsonb NOT NULL,
    PRIMARY KEY (season,gameweek)
);
ALTER TABLE private.forecast_snapshot ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON private.forecast_snapshot FROM PUBLIC, anon, authenticated, fpl_squad_reader, fpl_market_writer;

-- One current version per round. Require both the source poll and database clock before cutoff.
CREATE FUNCTION private.capture_forecast(stamp timestamptz, gw int, due timestamptz, facts jsonb)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    s constant text := '2026-27';
    meta jsonb;
    scores jsonb;
    n int;
    official int;
    ts timestamptz;
BEGIN
    PERFORM pg_advisory_xact_lock(4182026);
    SELECT metadata INTO meta FROM private.prediction_state WHERE season=s FOR SHARE;
    IF meta IS NULL OR (meta->>'target')::int IS DISTINCT FROM gw
       OR (meta->>'deadline')::timestamptz IS DISTINCT FROM due
       OR (meta->>'published')::timestamptz > stamp
       OR due <= clock_timestamp() + interval '5 minutes'
       OR NOT EXISTS (SELECT FROM private.live_feed WHERE season=s AND kind='fixtures' AND checked=stamp
                       AND (payload->'deadlines'->>(gw-1))::timestamptz=due)
       OR (private.publication_context(s)->>'valid') IS DISTINCT FROM 'true'
       THEN RETURN false; END IF;
    SELECT jsonb_object_agg(fpl_id,predicted_points), count(*),
           count(*) FILTER (WHERE jsonb_typeof(facts->'roster'->(fpl_id::text)->'ep')='number')
      INTO scores,n,official FROM public.player
      WHERE season=s AND predicted_points_version=meta->>'release' AND predicted_points IS NOT NULL;
    IF n=0 OR n IS DISTINCT FROM (meta->>'scores')::int OR official=0
       OR NOT (facts->'roster' ?& ARRAY(SELECT jsonb_object_keys(scores))) THEN RETURN false; END IF;
    ts := clock_timestamp();
    IF stamp > ts OR stamp < ts - interval '5 minutes' OR ts >= due - interval '5 minutes'
       THEN RETURN false; END IF;
    INSERT INTO private.forecast_snapshot AS prior VALUES (s,gw,due,stamp,ts,meta,scores,facts)
    ON CONFLICT (season,gameweek) DO UPDATE SET observed=stamp,captured=ts,metadata=meta,
        predictions=scores,facts=excluded.facts
    WHERE prior.deadline=due AND prior.observed < stamp AND clock_timestamp() < due - interval '5 minutes';
    IF NOT FOUND THEN RETURN false; END IF;
    INSERT INTO private.live_feed VALUES (s,'performance',ts,ts,jsonb_build_object(
        'week',gw,'deadline',due,'forecastCount',n,'officialCount',official,
        'release',left(meta->>'release',12),'published',meta->'published'))
    ON CONFLICT (season,kind) DO UPDATE SET checked=ts,changed=ts,payload=excluded.payload;
    RETURN true;
END $$;
REVOKE ALL ON FUNCTION private.capture_forecast(timestamptz,int,timestamptz,jsonb)
    FROM PUBLIC, anon, authenticated, fpl_squad_reader;
GRANT EXECUTE ON FUNCTION private.capture_forecast(timestamptz,int,timestamptz,jsonb) TO fpl_market_writer;
