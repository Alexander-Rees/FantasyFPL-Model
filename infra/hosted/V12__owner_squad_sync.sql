-- Only the private migration job owns this function. The API has no table DML.
ALTER TABLE private.hosted_owner ADD COLUMN squad_revision bigint NOT NULL DEFAULT 0;
GRANT SELECT (squad_revision) ON private.hosted_owner TO fpl_squad_reader;

CREATE TABLE private.squad_history (
    team_id bigint NOT NULL,
    revision bigint NOT NULL,
    synced_at timestamptz NOT NULL DEFAULT current_timestamp,
    previous_ids bigint[] NOT NULL,
    previous_budget double precision,
    lineup jsonb NOT NULL,
    season text NOT NULL,
    PRIMARY KEY (team_id, revision)
);
ALTER TABLE private.squad_history ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON private.squad_history FROM PUBLIC, anon, authenticated, fpl_squad_reader;

CREATE FUNCTION private.sync_squad(subject uuid, expected bigint, active_season text, snapshot jsonb)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    target bigint;
    old_budget double precision;
    ids bigint[];
    prior bigint[];
BEGIN
    SELECT t.id, t.budget INTO STRICT target, old_budget
      FROM private.hosted_owner o JOIN public.team t ON t.user_id = o.user_id
      WHERE o.auth_subject = subject AND o.squad_revision = expected FOR UPDATE OF o,t;
    IF jsonb_array_length(snapshot->'players') IS DISTINCT FROM 15
       OR (snapshot->>'gameweek')::int NOT BETWEEN 1 AND 38
       OR (snapshot->>'bank')::numeric NOT BETWEEN 0 AND 200
       OR snapshot->>'gameweek' IS NULL OR snapshot->>'bank' IS NULL THEN
        RETURN false;
    END IF;
    -- The API supplies its server-held validated snapshot. Only map same-season IDs.
    SELECT array_agg(DISTINCT p.id ORDER BY p.id) INTO ids
      FROM jsonb_array_elements(snapshot->'players') pick
      JOIN public.player p ON p.fpl_id = (pick->>'id')::bigint
       AND p.season = active_season AND p.position = pick->>'position';
    IF cardinality(ids) IS DISTINCT FROM 15 THEN RETURN false; END IF;
    SELECT ARRAY(SELECT player_id FROM public.team_players WHERE team_id = target ORDER BY player_id) INTO prior;
    INSERT INTO private.squad_history(team_id,revision,previous_ids,previous_budget,lineup,season)
      VALUES (target,expected+1,prior,old_budget,snapshot,active_season);
    DELETE FROM public.team_players WHERE team_id = target;
    INSERT INTO public.team_players(team_id,player_id) SELECT target, unnest(ids);
    UPDATE public.team SET budget = (snapshot->>'bank')::numeric WHERE id = target;
    UPDATE private.hosted_owner SET squad_revision = expected+1 WHERE auth_subject = subject;
    RETURN true;
EXCEPTION WHEN no_data_found OR too_many_rows THEN RETURN false;
END
$$;
REVOKE ALL ON FUNCTION private.sync_squad(uuid,bigint,text,jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION private.sync_squad(uuid,bigint,text,jsonb) TO fpl_squad_reader;
