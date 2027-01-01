-- Existing owner endpoint reads the three latest feeds. Historical minutes stay private.
ALTER TABLE private.live_feed DROP CONSTRAINT live_feed_kind_check,
    ADD CONSTRAINT live_feed_kind_check CHECK (kind IN ('market','fixtures','minutes'));

CREATE TABLE private.deadline_minutes (
    season text NOT NULL CHECK (season = '2026-27'),
    gameweek integer NOT NULL CHECK (gameweek BETWEEN 1 AND 38),
    deadline timestamptz NOT NULL,
    captured timestamptz NOT NULL CHECK (captured < deadline),
    published timestamptz NOT NULL CHECK (published <= captured),
    payload jsonb NOT NULL,
    PRIMARY KEY (season, gameweek)
);
ALTER TABLE private.deadline_minutes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON private.deadline_minutes FROM PUBLIC, anon, authenticated, fpl_squad_reader, fpl_market_writer;

-- Archive only successful revisions. Never grant the runner direct history access.
CREATE FUNCTION private.capture_minutes() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.payload->>'status' = 'ok' AND (NEW.payload->>'deadline')::timestamptz > clock_timestamp() THEN
        INSERT INTO private.deadline_minutes AS prior
            VALUES (NEW.season, (NEW.payload->>'week')::int, (NEW.payload->>'deadline')::timestamptz,
                    NEW.checked, (NEW.payload->>'published')::timestamptz, NEW.payload)
        ON CONFLICT (season, gameweek) DO UPDATE SET
            captured = excluded.captured, published = excluded.published, payload = excluded.payload
        WHERE prior.deadline = excluded.deadline AND prior.deadline > clock_timestamp()
            AND prior.published < excluded.published;
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION private.capture_minutes() FROM PUBLIC, anon, authenticated;
CREATE TRIGGER capture_minutes AFTER INSERT OR UPDATE OF payload ON private.live_feed
    FOR EACH ROW WHEN (NEW.kind = 'minutes') EXECUTE FUNCTION private.capture_minutes();
