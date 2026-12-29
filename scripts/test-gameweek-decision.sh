#!/usr/bin/env bash
# Only synthetic data in disposable PostgreSQL. Reuse the solver test image.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/optimization-db.sh
network="fpl-decision-$$"
db=""
cleanup() {
  if [[ -n "$db" ]]; then docker rm -fv "$db" >/dev/null; fi
  docker network rm "$network" >/dev/null
}
docker network create --internal "$network" >/dev/null
trap cleanup EXIT
start_db "$network" fpl-optimization-test
publication() { sql -v season=2026-27 < flask-api/last-publication.sql; }
check() {
  local actual
  actual=$(publication)
  [[ "$actual" == "$1" ]]
}
check ""
sql -c "INSERT INTO private.prediction_release(season,version,gameweek,fingerprint)
 VALUES ('2026-27','fixture-v1',18,private.prediction_fingerprint('2026-27'))"
check fixture-v1
check fixture-v1
sql -c "UPDATE player SET predicted_points=1+predicted_points WHERE id=(SELECT min(id) FROM player)"
check ""
for version in NULL "'other'"; do
  sql -c "UPDATE player SET predicted_points_version=$version WHERE id=(SELECT min(id) FROM player);
          UPDATE private.prediction_release SET fingerprint=private.prediction_fingerprint('2026-27')"
  check ""
done
echo 'Verified V13 read-only publication lookup, replay, drift, null and mixed versions.'
