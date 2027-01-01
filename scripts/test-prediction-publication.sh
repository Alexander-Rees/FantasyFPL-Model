#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/optimization-db.sh
network="fpl-publish-$$"
db=""
cleanup() {
  if [[ -n "$db" ]]; then docker rm -fv "$db" >/dev/null; fi
  docker network rm "$network" >/dev/null
}
docker network create "$network" >/dev/null
trap cleanup EXIT
start_db "$network" fpl-optimization-test '{}' loopback
sql -1 < infra/hosted/V14__prediction_publication.sql
sql -1 < infra/hosted/V15__forecast_deadline.sql
sql -1 < infra/hosted/V16__reviewed_player_admission.sql
sql -1 < infra/hosted/V17__gw19_player_approvals.sql
sql -1 < infra/hosted/V18__live_market.sql
sql -1 < infra/hosted/V19__live_affordability.sql
sql -1 < infra/hosted/V20__fixture_minutes.sql
sql -1 < infra/hosted/V21__forecast_evidence.sql
sql <<'SQL'
CREATE ROLE fixture_writer LOGIN PASSWORD 'fpl-ci-password' IN ROLE fpl_prediction_writer;
CREATE ROLE market_test LOGIN PASSWORD 'fpl-ci-password' IN ROLE fpl_market_writer;
UPDATE player SET predicted_points_version=NULL WHERE id>695;
UPDATE private.hosted_owner SET squad_revision=1;
INSERT INTO private.squad_history(team_id,revision,previous_ids,lineup,season)
SELECT 10,1,array_agg(id),jsonb_build_object('bank',2,'players',jsonb_agg(jsonb_build_object('id',fpl_id))),
       '2026-27' FROM player JOIN team_players ON player_id=id WHERE team_id=10;
SQL
port=$(docker port "$db" 5432/tcp)
cd flask-api
PUBLICATION_TEST_PORT="${port##*:}" "${PYTHON:-python}" -m pytest -q tests/publication_postgres.py
