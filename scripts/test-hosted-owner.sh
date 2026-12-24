#!/usr/bin/env bash
# No network, host database, credentials or application data.
set -euo pipefail
cd "$(dirname "$0")/.."
db=$(docker run -d --network none -e POSTGRES_PASSWORD=fpl-ci-password postgres:17)
trap 'docker rm -fv "$db" >/dev/null' EXIT
for i in {1..40}; do
  if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
  sleep 1
done
sql() { docker exec -i "$db" psql -XAtq -v ON_ERROR_STOP=1 -U postgres "$@"; }
for version in 1 2 3 4 9 10; do
  sql < backend/src/main/resources/db/migration/V${version}__*.sql
done
sql <<'SQL'
CREATE ROLE anon;
CREATE ROLE authenticated;
CREATE SCHEMA auth;
CREATE TABLE auth.users(id uuid PRIMARY KEY,email_confirmed_at timestamptz,deleted_at timestamptz,
    is_anonymous boolean DEFAULT false,banned_until timestamptz);
INSERT INTO auth.users(id,email_confirmed_at) VALUES
 ('11111111-1111-4111-8111-111111111111',now()), ('22222222-2222-4222-8222-222222222222',null);
INSERT INTO public."user"(id) VALUES (1),(2);
INSERT INTO team(id,user_id) VALUES (10,1),(20,2);
INSERT INTO player(id) SELECT generate_series(1,16);
INSERT INTO team_players SELECT 10,generate_series(1,15);
INSERT INTO team_players VALUES (20,16);
ALTER TABLE team ENABLE ROW LEVEL SECURITY;
ALTER TABLE team_players ENABLE ROW LEVEL SECURITY;
ALTER TABLE player ENABLE ROW LEVEL SECURITY;
SQL
sql -1 < infra/hosted/V11__hosted_owner.sql
link_owner() { sql -v legacy_id="$1" -v subject="$2" < infra/hosted/link-owner.sql; }
owner=11111111-1111-4111-8111-111111111111
if link_owner 1 22222222-2222-4222-8222-222222222222 2>/dev/null; then exit 1; fi
if link_owner 2 "$owner" 2>/dev/null; then exit 1; fi
link_owner 1 "$owner"
if link_owner 1 "$owner" 2>/dev/null; then exit 1; fi
read_ids() { sql -c 'SET ROLE fpl_squad_reader; SELECT array_agg(id ORDER BY id) FROM player'; }
[[ $(read_ids) == '{1,2,3,4,5,6,7,8,9,10,11,12,13,14,15}' ]]
for role in anon authenticated; do
  if sql -c "SET ROLE $role; SELECT user_id FROM private.hosted_owner" 2>/dev/null; then exit 1; fi
done
if sql -c 'SET ROLE fpl_squad_reader; SELECT password FROM public."user"' 2>/dev/null; then exit 1; fi
if sql -c 'SET ROLE fpl_squad_reader; DELETE FROM team_players' 2>/dev/null; then exit 1; fi
sql -1 < infra/hosted/V12__owner_squad_sync.sql
sql <<'SQL'
UPDATE player SET fpl_id=id+100, position='MID';
DO $$
DECLARE
    snapshot jsonb;
    owner_id uuid := '11111111-1111-4111-8111-111111111111';
BEGIN
    SELECT jsonb_build_object('bank',1.5,'gameweek',16,'players',
        jsonb_agg(jsonb_build_object('id',id+100,'position','MID'))) INTO snapshot
        FROM generate_series(2,16) id;
    SET LOCAL ROLE fpl_squad_reader;
    IF private.sync_squad(gen_random_uuid(),0,'2026-27',snapshot)
       OR private.sync_squad(owner_id,0,'2025-26',snapshot)
       OR private.sync_squad(owner_id,0,'2026-27',snapshot #- '{players,1}') THEN
        RAISE EXCEPTION 'Invalid import accepted';
    END IF;
    IF NOT private.sync_squad(owner_id,0,'2026-27',snapshot)
       OR private.sync_squad(owner_id,0,'2026-27',snapshot) THEN
        RAISE EXCEPTION 'Expected one successful sync and a rejected replay';
    END IF;
    RESET ROLE;
    IF (SELECT count(*) FROM private.squad_history) <> 1
       OR (SELECT previous_ids FROM private.squad_history) <> ARRAY(SELECT generate_series(1,15)::bigint)
       OR (SELECT budget FROM team WHERE id=10) IS DISTINCT FROM 1.5
       OR (SELECT array_agg(player_id ORDER BY player_id) FROM team_players WHERE team_id=10)
           <> ARRAY(SELECT generate_series(2,16)::bigint) THEN RAISE EXCEPTION 'Incorrect sync or history'; END IF;
END $$;
SQL
if sql -c 'SET ROLE fpl_squad_reader; DELETE FROM team_players' 2>/dev/null; then exit 1; fi
if sql -c 'SET ROLE fpl_squad_reader; SELECT * FROM private.squad_history' 2>/dev/null; then exit 1; fi
sql -c 'DELETE FROM auth.users'
[[ -z $(read_ids) ]]
[[ $(sql -c 'SELECT count(*) FROM team_players') == 16 ]]
echo 'Verified owner mapping, restricted reads, denied writes and revocation.'
