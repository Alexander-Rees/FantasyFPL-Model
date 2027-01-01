"""One bounded public fetch followed by a separate private transaction."""
import json
import os
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg2
from psycopg2.extras import Json

from gameweek_decision import fetch, require, utc
from fixture_minutes import download, latest
from fixture_ratings import ticker
from live_market import indicator, CURRENT_SEASON, changes, fixtures, market


def publish(conn, observed, data, matches, projections=None):
    feeds = {"market": market(data)}
    if matches is not None:
        feeds["fixtures"] = fixtures(data, matches)
        feeds["fixtures"]["difficulty"] = ticker(data, matches, observed)
        feeds["minutes"] = None
    with conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = '10s'")
        cur.execute("SELECT pg_advisory_xact_lock(4182026)")
        for kind, payload in feeds.items():
            key = CURRENT_SEASON, kind
            cur.execute("SELECT checked,payload FROM private.live_feed WHERE season=%s AND kind=%s", key)
            old = cur.fetchone()
            if kind == "minutes":
                payload = latest(projections, data, matches, observed, old[1] if old else None)
                if payload["status"] == "stale" and old and old[1].get("published"):
                    payload["lastGood"] = old[1].get("lastGood", old[0].isoformat())
                print("Minutes", payload["status"], payload.get("covered", 0), "fixture rows")
            if not old:
                cur.execute("INSERT INTO private.live_feed VALUES (%s,%s,%s,%s,%s)",
                            (*key, observed, observed, Json(payload)))
                continue
            checked, previous = old
            require(observed >= checked and (observed > checked or payload == previous))
            if previous == payload:
                if observed > checked:
                    cur.execute("UPDATE private.live_feed SET checked=%s WHERE season=%s AND kind=%s",
                                (observed, *key))
                continue
            events = [] if kind == "minutes" else changes(previous, payload)
            cur.executemany("INSERT INTO private.live_change VALUES (%s,%s,%s,%s,%s,%s,%s)",
                            [(*key, e["id"], checked, observed, Json(e["before"]), Json(e["after"]))
                             for e in events])
            cur.execute("UPDATE private.live_feed SET checked=%s,changed=%s,payload=%s WHERE season=%s AND kind=%s",
                        (observed, observed, Json(payload), *key))
            print(kind, len(events), "transitions")


def capture(conn, observed, data, matches):
    upcoming = [e for e in data["events"] if e["is_next"]]
    if len(upcoming) != 1:
        return False
    event = upcoming[0]
    week = event["id"]
    facts = dict(roster={str(p["id"]): dict(ep=indicator(p.get("ep_next")), team=p["team"],
                  position=p["element_type"], code=p["code"], price=p["now_cost"], status=p["status"],
                  chance=p["chance_of_playing_next_round"], ownership=p["selected_by_percent"],
                  news=p["news"]) for p in data["elements"]},
                 fixtures=[g for g in fixtures(data, matches)["games"] if g["week"] == week])
    with conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = '10s'")
        cur.execute("SELECT private.capture_forecast(%s,%s,%s,%s)",
                    (observed, week, utc(event["deadline_time"]), Json(facts)))
        return cur.fetchone()[0]


def main(step):
    path = Path(os.environ["RUNNER_TEMP"]) / "poll.json"
    if step == "fetch":
        now = datetime.now(timezone.utc)
        data, matches = fetch(os.environ["FIXTURES"] == "true")
        projections = download(data, now) if matches is not None else None
        path.write_text(json.dumps([now.isoformat(), data, matches, projections]))
        return
    require(step == "publish")
    stamp, data, matches, projections = json.loads(path.read_text())
    observed = utc(stamp)
    require(0 <= (datetime.now(timezone.utc) - observed).total_seconds() < 300)
    with TemporaryDirectory() as tmp:
        ca = Path(tmp) / "root.crt"
        ca.write_text(os.environ["INGEST_CA"])
        with closing(psycopg2.connect(host=os.environ["INGEST_HOST"], port=5432, dbname="postgres",
                                     user=os.environ["INGEST_USER"], password=os.environ["INGEST_PASSWORD"],
                                     sslmode="verify-full", sslrootcert=str(ca), connect_timeout=10)) as conn:
            publish(conn, observed, data, matches, projections)
            if matches is not None:
                print("Forecast snapshot", "saved" if capture(conn, observed, data, matches) else "ineligible")
    print("Committed", stamp, "players", len(data["elements"]), "fixtures", len(matches or []))


if __name__ == "__main__":
    main(sys.argv[1])
