-- Only a private migration may approve additions. No player or prediction changes at migration time.
CREATE TABLE private.player_admission (
    season text NOT NULL,
    fpl_id bigint NOT NULL CHECK (fpl_id > 0),
    player_code bigint NOT NULL CHECK (player_code > 0),
    name text NOT NULL CHECK (btrim(name) <> ''),
    position text NOT NULL CHECK (position IN ('GK','DEF','MID','FWD')),
    team text NOT NULL CHECK (btrim(team) <> ''),
    PRIMARY KEY (season, fpl_id),
    UNIQUE (season, player_code)
);
ALTER TABLE private.player_admission ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON private.player_admission FROM PUBLIC, anon, authenticated, fpl_squad_reader, fpl_prediction_writer;
GRANT SELECT ON private.player_admission TO fpl_prediction_writer;
CREATE POLICY admission_read ON private.player_admission FOR SELECT TO fpl_prediction_writer
    USING (season = '2026-27');

-- Official bootstrap identity reviewed 2026-12-30. Ben Robinson, Hull City.
INSERT INTO private.player_admission VALUES ('2026-27',692,669042,'Robinson','DEF','Hull City');

-- No direct INSERT or sequence grants to the writer. Reuse neither IDs nor existing rows.
CREATE FUNCTION private.admit_player(active text, player bigint, code bigint, price double precision,
    total integer, weekly integer, points double precision, version text) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    admitted bigint;
BEGIN
    IF active IS DISTINCT FROM '2026-27' OR NOT coalesce(price BETWEEN 0.1 AND 100
        AND points BETWEEN -100 AND 100 AND version ~ '^[0-9a-f]{64}$'
        AND total IS NOT NULL AND weekly IS NOT NULL, false) THEN
        RAISE EXCEPTION 'Invalid player admission';
    END IF;
    INSERT INTO public.player(season,fpl_id,name,position,team,value,total_points,weekly_points,
                              predicted_points,predicted_points_version)
    SELECT a.season,a.fpl_id,a.name,a.position,a.team,price,total,weekly,points,version
    FROM private.player_admission a
    WHERE a.season=active AND a.fpl_id=player AND a.player_code=code
    RETURNING id INTO STRICT admitted;
    RETURN admitted;
END
$$;
REVOKE ALL ON FUNCTION private.admit_player(text,bigint,bigint,double precision,integer,integer,double precision,text)
    FROM PUBLIC, anon, authenticated, fpl_squad_reader;
GRANT EXECUTE ON FUNCTION private.admit_player(text,bigint,bigint,double precision,integer,integer,double precision,text)
    TO fpl_prediction_writer;
