"""Opt-in FPL poller. Run poll-once and work-once separately, from flask-api/."""

import argparse
import hashlib
import json
import logging
import time
import zlib
from base64 import b64decode, b64encode
from datetime import datetime, timedelta, timezone

from cache_utils import get_redis_client
from fpl_season import CURRENT_SEASON
from history_extract import fetch_bootstrap
from ingest_core import map_bootstrap_players

logger = logging.getLogger(__name__)
PREFIX = f"fpl:{CURRENT_SEASON}:"
DIGEST = PREFIX + "last_digest"
PENDING = PREFIX + "pending_refresh"


def state_digest(bootstrap):
    """Ignore response ordering and volatile ownership/transfer counters."""
    players = sorted(
        (p["id"], p["team"], p["now_cost"], p.get("status"), p.get("news"),
         p.get("chance_of_playing_next_round"), p["total_points"], p.get("event_points"),
         p.get("minutes"))
        for p in bootstrap["elements"]
    )
    events = sorted(
        (e["id"], e["deadline_time"], e.get("is_current"), e.get("is_next"),
         e.get("finished"), e.get("data_checked"))
        for e in bootstrap["events"]
    )
    if not players or not events or not bootstrap["teams"]:
        raise ValueError("Incomplete FPL bootstrap")
    return hashlib.sha256(json.dumps([CURRENT_SEASON, events, players]).encode()).hexdigest()


def poll_interval_minutes(bootstrap, now):
    for event in bootstrap["events"]:
        if event.get("is_next") or event.get("is_current"):
            deadline = datetime.fromisoformat(event["deadline_time"].replace("Z", "+00:00"))
            if timedelta() < deadline - now <= timedelta(hours=6):
                return 5
    return 30


def poll_tick(redis, fetch=fetch_bootstrap):
    # Serialize fetches too: a slower response must not overwrite a newer snapshot.
    with redis.lock(PREFIX + "poll_lock", timeout=90, blocking_timeout=1):
        snapshot = fetch()
        digest = state_digest(snapshot)
        old = redis.get(DIGEST)
        delay = poll_interval_minutes(snapshot, datetime.now(timezone.utc))
        logger.info("digest %s -> %s, suggested next poll in %s min", old, digest, delay)
        if old == digest:
            return False, delay
        # Only the newest snapshot matters. Coalesce ticks during worker downtime.
        payload = b64encode(zlib.compress(json.dumps(snapshot).encode())).decode()
        with redis.pipeline(transaction=True) as batch:
            batch.set(PENDING, payload)
            batch.set(DIGEST, digest)
            batch.execute()
        logger.info("ingest_jobs_enqueued=1 (ingest_players -> score_predictions)")
        return True, delay


def poll_once(redis, fetch=fetch_bootstrap):
    changed, _ = poll_tick(redis, fetch)
    return changed


def refresh(snapshot, digest):
    from scripts.ingest_elo_and_fpl import update_database
    from predict_current import predict

    update_database(map_bootstrap_players(snapshot))
    predict(bootstrap=snapshot, prediction_version=digest)


def work_once(redis, handler=refresh):
    # Read without removing. Failures leave the work available for the next run.
    with redis.lock(PREFIX + "worker_lock", timeout=900, blocking_timeout=1):
        payload = redis.get(PENDING)
        if not payload:
            return False
        snapshot = json.loads(zlib.decompress(b64decode(payload)))
        digest = state_digest(snapshot)
        handler(snapshot, digest)
        # A poll during scoring may already have published a newer refresh.
        with redis.lock(PREFIX + "poll_lock", timeout=90, blocking_timeout=60):
            if redis.get(DIGEST) == digest:
                redis.delete(PENDING)
        logger.info("Refresh completed for %s", digest)
        return True


def scheduled_tick(redis, fetch=fetch_bootstrap, handler=refresh):
    # Always drain pending work after an unchanged poll so failed writes can retry.
    _, delay = poll_tick(redis, fetch)
    work_once(redis, handler)
    return delay


def run_scheduler(redis):
    while True:
        try:
            minutes = scheduled_tick(redis)
        except Exception as error:
            # Keep retrying, but avoid logging DB credentials or full FPL responses.
            logger.error("Gameweek refresh failed (%s), retrying in 5 minutes", type(error).__name__)
            minutes = 5
        time.sleep(minutes * 60)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["poll-once", "work-once", "run-scheduler"])
    parser.add_argument("--fixture", help="Local bootstrap JSON for isolated poll-once tests")
    args = parser.parse_args()
    if args.fixture and args.command != "poll-once":
        parser.error("--fixture only supports poll-once")
    client = get_redis_client()
    if client is None:
        raise SystemExit("Redis unavailable")
    if args.command == "poll-once":
        if args.fixture:
            with open(args.fixture) as handle:
                fixture = json.load(handle)
            poll_once(client, lambda: fixture)
        else:
            poll_once(client)
    elif args.command == "work-once":
        work_once(client)
    else:
        run_scheduler(client)
