-- Operator-only psql transaction. Independently verify BOTH identifiers first.
\set ON_ERROR_STOP on
BEGIN;
SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
-- A failed match produces NULL and aborts the transaction. Never replace a link.
INSERT INTO private.hosted_owner (auth_subject, user_id)
VALUES (
    (SELECT id FROM auth.users WHERE id = :'subject'::uuid
        AND email_confirmed_at IS NOT NULL AND deleted_at IS NULL
        AND NOT is_anonymous AND (banned_until IS NULL OR banned_until <= now())),
    (SELECT t.user_id FROM public.team t WHERE t.user_id = :'legacy_id'::bigint
        GROUP BY t.user_id HAVING count(*) = 1 AND
        (SELECT count(DISTINCT p.player_id) FROM public.team_players p
            WHERE p.team_id = min(t.id)) = 15)
);
COMMIT;
