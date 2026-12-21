#!/usr/bin/env bash
# Local, isolated bootstrap check. No Supabase credentials or host env files.
set -euo pipefail
cd "$(dirname "$0")/.."
network="fpl-check-$$"
image="fpl-hosted:check-$$"
tls=$(mktemp -d)
db=""
api=""
cleanup() {
  if [[ -n "$api" ]]; then docker rm -fv "$api" >/dev/null; fi
  if [[ -n "$db" ]]; then docker rm -fv "$db" >/dev/null; fi
  rm -f "$tls/db.crt"
  rmdir "$tls"
  docker network rm "$network" >/dev/null
  docker image rm "$image" >/dev/null
}
docker build -f backend/Dockerfile.hosted --progress=plain --build-arg SQUAD="${HOSTED_TEST_SQUAD:-false}" -t "$image" backend
docker network create --internal "$network" >/dev/null
trap cleanup EXIT
db=$(docker run -d --network "$network" --network-alias db -e POSTGRES_PASSWORD=fpl-ci-password postgres:17)
for i in {1..40}; do
  if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
  sleep 1
done
docker exec "$db" pg_isready -h 127.0.0.1 -U postgres
# Generate a one-use certificate inside Postgres. Only its public part leaves the container.
docker exec -u postgres "$db" sh -ec '
  cd "$PGDATA"
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=db -addext subjectAltName=DNS:db \
    -keyout server.key -out server.crt 2>/dev/null
  chmod 600 server.key
  echo "ssl=on" >> postgresql.conf
  pg_ctl reload
  cat server.crt > /tmp/db.crt'
docker cp "$db:/tmp/db.crt" "$tls/db.crt"
docker image inspect "$image" --format 'Image architecture {{.Architecture}}'
# Keep the quota ratio fixed when comparing scheduler periods.
period=${HOSTED_PERIOD_US:-100000}
quota=${HOSTED_QUOTA_US:-10000}
echo "CPU quota $quota us per $period us"
docker exec "$db" psql -U postgres -v ON_ERROR_STOP=1 -c "
  CREATE ROLE health_check LOGIN PASSWORD 'fpl-ci-password';
  REVOKE CREATE ON SCHEMA public FROM PUBLIC;
  ALTER ROLE health_check SET default_transaction_read_only = on;"
squad=${HOSTED_TEST_SQUAD:-false}
deadline=${HOSTED_TIMEOUT:-90}
start=$SECONDS
api=$(docker run -d --network "$network" --memory=512m --memory-swap=512m --cpu-period="$period" --cpu-quota="$quota" \
  -v "$tls/db.crt:/app/test-db.crt:ro" \
  -e HOSTED_SQUAD_ENABLED="$squad" -e HOSTED_FRONTEND_ORIGIN=https://ui.example \
  -e SUPABASE_ISSUER=https://project.example/auth/v1 \
  -e SPRING_PROFILES_ACTIVE=hosted -e PORT=10000 \
  -e 'SPRING_DATASOURCE_URL=jdbc:postgresql://db:5432/postgres?sslmode=verify-full&sslrootcert=/app/test-db.crt' \
  -e SPRING_DATASOURCE_USERNAME=health_check -e SPRING_DATASOURCE_PASSWORD=fpl-ci-password "$image")
probe() { docker exec "$api" wget -t 1 -T 6 -qO- "http://127.0.0.1:10000/actuator/health/$1"; }
until probe readiness 2>/dev/null | grep -q '"status":"UP"'; do
  if (( SECONDS - start >= deadline )) || [[ $(docker inspect -f '{{.State.Running}}' "$api") != true ]]; then
    docker inspect -f "{{.State.Status}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}}" "$api"
    docker logs --tail 100 "$api"
    exit 1
  fi
  sleep 3
done
elapsed=$((SECONDS-start))
echo "Ready after $elapsed seconds (squad=$squad)"
docker exec "$api" sh -ec 'if test -r /sys/fs/cgroup/cpu.stat; then cat /sys/fs/cgroup/cpu.stat; fi'
if (( elapsed >= deadline )); then
  echo "Readiness missed the ${deadline}s deadline" >&2
  exit 1
fi
probe liveness | grep -q '"status":"UP"'
for route in api/v1/me/squad api/v1/players api/v1/auth/login api/v1/team/players actuator/metrics actuator/health; do
  response=$(docker exec "$api" wget -T 10 -t 1 -S -O- "http://127.0.0.1:10000/$route" 2>&1) && exit 1
  expected=403
  if [[ "$squad" == true && "$route" == api/v1/me/squad ]]; then expected=401; fi
  grep -Eq "HTTP/1[.][01] $expected" <<<"$response" || { echo "$response"; exit 1; }
done
for i in {1..10}; do probe readiness | grep -q '"status":"UP"'; done
secure=$(docker exec "$db" psql -U postgres -Atc "select count(*) from pg_stat_ssl join pg_stat_activity using(pid) where usename='health_check' and ssl")
(( secure > 0 ))
tables=$(docker exec "$db" psql -U postgres -Atc "select count(*) from pg_tables where schemaname='public'")
[[ "$tables" == 0 ]]
docker stats --no-stream --format 'Final memory {{.MemUsage}}' "$api"
docker exec "$api" grep VmHWM /proc/1/status
docker exec "$api" sh -ec 'if test -r /sys/fs/cgroup/memory.peak; then cat /sys/fs/cgroup/memory.peak; fi'
docker stop -t 5 "$db" >/dev/null
response=$(docker exec "$api" wget -T 12 -t 1 -S -O- http://127.0.0.1:10000/actuator/health/readiness 2>&1) && exit 1
grep -Eq 'HTTP/1.[01] 503' <<<"$response" || { echo "$response"; exit 1; }
probe liveness | grep -q '"status":"UP"'
echo "Hosted smoke passed with no application tables created."
