#!/usr/bin/env bash
# Benchmarks the packaged app with synthetic players under the hosted limits. Disposable containers only.
# SIZE=600..800 players  CPU_QUOTA=10000 means 0.1 CPU  PHASES="cold warm cancel recovery"
# PHASES=browser instead drives the real page in Chromium. Needs CHROME=/path/to/chromium and frontend/node_modules.
# SKIP_BUILD=1 reuses images. BASELINE_IMAGE adds an app without this change to the cold start phase.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/optimization-db.sh
export SIZE="${SIZE:-700}"
phases=" ${PHASES:-cold warm cancel recovery} "
tools=fpl-optimization-test
image=fpl-optimization-bench
network="fpl-bench-$$"
out=$(mktemp -d)
db="" probe="" app="" speed=""
cleanup() {
  for container in $app $speed $probe $db; do docker rm -fv "$container" >/dev/null; done
  docker network rm "$network" >/dev/null
  rm -r "$out"
}
if [[ -z "${SKIP_BUILD:-}" ]]; then
  docker build -q -t "$tools" -f backend/solver/Dockerfile.test backend/solver
  docker build -t "$image" -f backend/solver/Dockerfile.bench backend
fi
publish="" isolated=--internal
# The browser runs on this machine, so that phase publishes the app on loopback only.
if [[ "$phases" == *" browser "* ]]; then publish="-p 127.0.0.1::10000" isolated=""; fi
docker network create $isolated "$network" >/dev/null
trap cleanup EXIT
start_db "$network" "$tools" "{\"size\": $SIZE}"

# A throwaway key signs owner tokens and serves as the local HTTPS certificate.
docker run --rm --network none -v "$out:/out" "$tools" sh -ec '
  openssl ecparam -name prime256v1 -genkey -noout -out /out/key.pem
  openssl req -x509 -new -key /out/key.pem -days 2 -subj /CN=project.example -addext subjectAltName=DNS:project.example -out /out/cert.pem
  keytool -importcert -noprompt -alias bench -file /out/cert.pem -keystore /out/trust.p12 -storetype PKCS12 -storepass fpl-ci-password 2>/dev/null
  chmod 644 /out/trust.p12'
# Sees the app through the VM process table and a read-only cgroup mount, outside the app limits.
probe=$(docker run -d --network "$network" --network-alias project.example --pid host --cgroupns host \
  -e SIZE -e PYTHONDONTWRITEBYTECODE=1 -v /sys/fs/cgroup:/cgroup:ro -v "$PWD/backend/solver:/s:ro" -v "$out:/out" "$tools" python3 /s/bench.py serve)
# Repeats fixed work under the same quota, since the host may move throttled work to slower cores.
speed=$(docker run -d --network none --cpu-period 100000 --cpu-quota "${CPU_QUOTA:-10000}" -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$PWD/backend/solver:/s:ro" -v "$out:/out" "$tools" python3 /s/bench.py speed)
bench() { docker exec "$probe" python3 /s/bench.py "$@"; }
now() { docker exec "$probe" date +%s.%N; }

start_app() { # image, optimization flag
  app=$(docker run -d $publish --network "$network" --network-alias app --memory 512m --memory-swap 512m \
    --cpu-period 100000 --cpu-quota "${CPU_QUOTA:-10000}" -v "$out/trust.p12:/trust.p12:ro" \
    -e BENCH_ARGS="-Djavax.net.ssl.trustStore=/trust.p12 -Djavax.net.ssl.trustStorePassword=fpl-ci-password" \
    -e PORT=10000 -e HOSTED_SQUAD_ENABLED=true -e HOSTED_OPTIMIZATION_ENABLED="$2" \
    -e HOSTED_FRONTEND_ORIGIN=https://ui.example -e SUPABASE_ISSUER=https://project.example/auth/v1 \
    -e SPRING_DATASOURCE_URL=jdbc:postgresql://db:5432/postgres -e SPRING_DATASOURCE_USERNAME=fpl_api \
    -e SPRING_DATASOURCE_PASSWORD=fpl-ci-password "$1")
}
drop_app() { docker rm -fv "$app" >/dev/null; app=""; }
healthy() { [[ $(docker inspect -f '{{.State.OOMKilled}} {{.RestartCount}} {{.State.Running}}' "$app") == 'false 0 true' ]]; }
trap 'echo "Benchmark failed" >&2; [[ -z "$app" ]] || docker logs "$app" 2>&1 | tail -30 >&2' ERR

if [[ "$phases" == *" cold "* ]]; then
  for _ in 1 2 3; do
    # Each round compares the images back to back, so host speed drift affects them alike.
    for variant in ${BASELINE_IMAGE:+"$BASELINE_IMAGE false baseline"} "$image false flag-off" "$image true flag-on"; do
      read -r name flag label <<<"$variant"
      since=$(now)
      start_app "$name" "$flag"
      bench cold "$app" "$since" "$label"
      drop_app
    done
  done
fi
if [[ "$phases" != " cold " ]]; then
  since=$(now)
  start_app "$image" true
  bench cold "$app" "$since" main
fi
for phase in warm cancel; do
  if [[ "$phases" == *" $phase "* ]]; then
    bench "$phase" "$app"
    healthy
    # Synthetic rows only. Keeps later phases under the per-owner job limit.
    sql -c 'DELETE FROM private.optimization_job'
  fi
done
if [[ "$phases" == *" browser "* ]]; then
  export OWNER_TOKEN
  OWNER_TOKEN=$(bench token)
  port=$(docker port "$app" 10000 | sed 's/.*://')
  # First a squad saved without a lineup or bank, then the same squad after a confirmed sync.
  node scripts/browser-optimization.mjs "$port" "$out" "${SHOTS:-$out/shots}" mobile
  sql -c 'DELETE FROM private.optimization_job'
  sql <<SQL
DO \$\$
DECLARE snapshot jsonb;
BEGIN
  WITH picks AS (SELECT p.fpl_id, p.position, row_number() OVER (PARTITION BY p.position ORDER BY p.id) n
                 FROM team_players tp JOIN player p ON p.id = tp.player_id WHERE tp.team_id = 10),
  slots AS (SELECT *, row_number() OVER (ORDER BY CASE position WHEN 'GK' THEN n > 1 WHEN 'FWD' THEN n > 2 ELSE n > 4 END,
                array_position(ARRAY['GK','DEF','MID','FWD'], position::text), n) slot FROM picks)
  SELECT jsonb_build_object('gameweek', 16, 'bank', 1.5, 'players', jsonb_agg(jsonb_build_object('id', fpl_id,
      'position', position, 'slot', slot, 'captain', slot = 2, 'viceCaptain', slot = 3) ORDER BY slot)) INTO snapshot FROM slots;
  IF NOT private.sync_squad('$OWNER', 0, '2026-27', snapshot) THEN RAISE EXCEPTION 'Sync failed'; END IF;
END \$\$;
SQL
  node scripts/browser-optimization.mjs "$port" "$out" "${SHOTS:-$out/shots}" desktop synced
fi
if [[ "$phases" == *" recovery "* ]]; then
  for label in stop kill; do
    bench begin "$app"
    killed=$(now)
    docker "$label" "$app" >/dev/null
    since=$(now)
    docker start "$app" >/dev/null
    bench recover "$label" "$killed" "$since"
    healthy
  done
fi
[[ -z "$app" ]] || docker logs "$app" 2>&1 | awk '/Started DemoApplication|Optimization .* attempt/'
if [[ -n "${RESULTS:-}" ]]; then cp "$out/results.jsonl" "$RESULTS"; fi
