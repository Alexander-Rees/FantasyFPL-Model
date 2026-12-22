-- Separate Flyway location for the protected hosted migration job only.
-- Fail closed on a different baseline instead of silently granting wider reads.
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_class WHERE oid IN
            ('public.team'::regclass, 'public.team_players'::regclass, 'public.player'::regclass)
            AND NOT relrowsecurity) THEN
        RAISE EXCEPTION 'Expected RLS on existing squad tables';
    END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS private;
CREATE TABLE private.hosted_owner (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    user_id bigint NOT NULL UNIQUE REFERENCES public."user"(id),
    auth_subject uuid NOT NULL UNIQUE REFERENCES auth.users(id) ON DELETE CASCADE,
    linked_at timestamptz NOT NULL DEFAULT current_timestamp,
    linked_by name NOT NULL DEFAULT session_user
);
ALTER TABLE private.hosted_owner ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON private.hosted_owner FROM PUBLIC, anon, authenticated;

-- Grant this group to a dedicated non-owner login only after the health trial.
CREATE ROLE fpl_squad_reader NOLOGIN NOBYPASSRLS;
GRANT USAGE ON SCHEMA public, private TO fpl_squad_reader;
GRANT SELECT (user_id, auth_subject) ON private.hosted_owner TO fpl_squad_reader;
GRANT SELECT (id, user_id) ON public.team TO fpl_squad_reader;
GRANT SELECT (team_id, player_id) ON public.team_players TO fpl_squad_reader;
GRANT SELECT (id, name, position, team) ON public.player TO fpl_squad_reader;

CREATE POLICY hosted_mapping ON private.hosted_owner FOR SELECT TO fpl_squad_reader USING (true);
CREATE POLICY hosted_team ON public.team FOR SELECT TO fpl_squad_reader
    USING (user_id IN (SELECT user_id FROM private.hosted_owner));
CREATE POLICY hosted_picks ON public.team_players FOR SELECT TO fpl_squad_reader
    USING (team_id IN (SELECT id FROM public.team));
CREATE POLICY hosted_players ON public.player FOR SELECT TO fpl_squad_reader
    USING (id IN (SELECT player_id FROM public.team_players));
