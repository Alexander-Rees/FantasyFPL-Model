#!/usr/bin/env bash
# Sourced by the optimization test and benchmark scripts, from the repository root.
# Starts a disposable Postgres on an existing isolated network with the hosted schema, the
# proposed job schema, synthetic players and one linked owner. No host data or credentials.
OWNER=11111111-1111-4111-8111-111111111111
STRANGER=33333333-3333-4333-8333-333333333333

start_db() { # network, image providing python3, optional fixture options
  local fixture=${3:-"{}"}
  local port_args=(--network "$1" --network-alias db)
  if [[ ${4:-} == loopback ]]; then port_args+=(-p 127.0.0.1::5432); fi
  db=$(docker run -d "${port_args[@]}" -e POSTGRES_PASSWORD=fpl-ci-password postgres:17)
  for _ in {1..80}; do
    if docker exec "$db" pg_isready -q -h 127.0.0.1 -U postgres; then break; fi
    sleep 0.5
  done
  for version in 1 2 3 4 9 10; do sql -1 < backend/src/main/resources/db/migration/V${version}__*.sql; done
  sql <<SQL
CREATE ROLE anon;
CREATE ROLE authenticated;
CREATE SCHEMA auth;
CREATE TABLE auth.users(id uuid PRIMARY KEY,email_confirmed_at timestamptz,deleted_at timestamptz,
    is_anonymous boolean DEFAULT false,banned_until timestamptz);
INSERT INTO auth.users(id,email_confirmed_at) VALUES ('$OWNER',now()),('$STRANGER',now());
INSERT INTO public."user"(id) VALUES (1),(2);
INSERT INTO team(id,user_id) VALUES (10,1),(20,2);
ALTER TABLE team ENABLE ROW LEVEL SECURITY;
ALTER TABLE team_players ENABLE ROW LEVEL SECURITY;
ALTER TABLE player ENABLE ROW LEVEL SECURITY;
SQL
  docker run --rm --network none -v "$PWD/backend/solver:/s:ro" "$2" python3 /s/fixtures.py sql "$fixture" | sql -1
  sql -1 < infra/hosted/V11__hosted_owner.sql
  sql -v legacy_id=1 -v subject="$OWNER" < infra/hosted/link-owner.sql
  sql -1 < infra/hosted/V12__owner_squad_sync.sql
  sql -1 < infra/hosted/V13__optimization_jobs.sql
  sql <<'SQL'
CREATE ROLE fpl_api LOGIN PASSWORD 'fpl-ci-password' IN ROLE fpl_squad_reader;
ALTER ROLE fpl_api SET default_transaction_read_only = on;
SQL
}

sql() { docker exec -i "$db" psql -XAtq -v ON_ERROR_STOP=1 -U postgres "$@"; }
