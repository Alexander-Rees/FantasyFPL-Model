#!/usr/bin/env bash
# PostgreSQL job, worker and API tests against disposable containers. Never touches a real database.
# The proposed security patch is applied to a copy, so the working tree keeps its production chains.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/optimization-db.sh
image=fpl-optimization-test
network="fpl-opt-$$"
db=""
cleanup() {
  if [[ -n "$db" ]]; then docker rm -fv "$db" >/dev/null; fi
  docker network rm "$network" >/dev/null
}
# SKIP_BUILD=1 reuses the image from an earlier run without contacting the registry.
[[ -n "${SKIP_BUILD:-}" ]] || docker build -q -t "$image" -f backend/solver/Dockerfile.test backend/solver
docker network create "$network" >/dev/null
trap cleanup EXIT
start_db "$network" "$image"
mkdir -p "$HOME/.m2"
docker run --rm --network "$network" -v "$PWD/backend:/backend:ro" -v "$HOME/.m2:/root/.m2" \
  -e TEST_DB_URL=jdbc:postgresql://db:5432/postgres \
  -e MAVEN_OFFLINE="${MAVEN_OFFLINE:-}" -e TESTS="${TESTS:-Optimization*IT,HostedSquadTest,HostedPreviewTest}" "$image" sh -ec '
    cp -R /backend/pom.xml /backend/src /backend/proposals /backend/solver .
    patch -s -p1 < proposals/optimization/security.patch
    mvn -B -q $MAVEN_OFFLINE test -Dtest="$TESTS" -Dspring.main.banner-mode=off
    grep -h "Tests run" target/surefire-reports/*.txt'
# The rollback removes everything the proposal added and nothing else.
before=$(sql -c "SELECT count(*) FROM player" -c "SELECT count(*) FROM private.squad_history" -c "SELECT count(*) FROM team_players")
sql -1 < backend/proposals/optimization/rollback.sql
[[ $(sql -c "SELECT count(*) FROM pg_proc WHERE proname LIKE 'optimization%' OR proname LIKE 'prediction%'") == 0 ]]
[[ $(sql -c "SELECT count(*) FROM player" -c "SELECT count(*) FROM private.squad_history" -c "SELECT count(*) FROM team_players") == "$before" ]]
sql -1 < backend/proposals/optimization/optimization_jobs.sql
echo 'Optimization jobs, worker, API and rollback verified.'
