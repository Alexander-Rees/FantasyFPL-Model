-- No access to squads, forecasts or optimizer jobs for the polling role.
CREATE ROLE fpl_market_writer NOLOGIN NOBYPASSRLS;
GRANT USAGE ON SCHEMA private TO fpl_market_writer;
CREATE TABLE private.live_feed (
    season text NOT NULL CHECK (season = '2026-27'),
    kind text NOT NULL CHECK (kind IN ('market','fixtures')),
    checked timestamptz NOT NULL,
    changed timestamptz NOT NULL CHECK (changed <= checked),
    payload jsonb NOT NULL,
    PRIMARY KEY (season, kind)
);
CREATE TABLE private.live_change (
    season text NOT NULL,
    kind text NOT NULL,
    source_id integer NOT NULL,
    since timestamptz NOT NULL,
    observed timestamptz NOT NULL CHECK (observed > since),
    prior jsonb NOT NULL,
    revised jsonb NOT NULL CHECK (prior <> revised),
    PRIMARY KEY (season, kind, source_id, observed),
    FOREIGN KEY (season, kind) REFERENCES private.live_feed
);
ALTER TABLE private.live_feed ENABLE ROW LEVEL SECURITY;
ALTER TABLE private.live_change ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON private.live_feed, private.live_change FROM PUBLIC, anon, authenticated, fpl_squad_reader;
GRANT SELECT, INSERT, UPDATE ON private.live_feed TO fpl_market_writer;
GRANT INSERT ON private.live_change TO fpl_market_writer;
CREATE POLICY feed_write ON private.live_feed TO fpl_market_writer USING (true) WITH CHECK (true);
CREATE POLICY log_change ON private.live_change FOR INSERT TO fpl_market_writer WITH CHECK (true);
-- Only public FPL data, never the history or writer privileges.
GRANT SELECT ON private.live_feed TO fpl_squad_reader;
CREATE POLICY feed_read ON private.live_feed FOR SELECT TO fpl_squad_reader USING (true);
