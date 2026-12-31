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
from live_market import CURRENT_SEASON, changes, fixtures, market


def publish(conn, observed, data, matches):
    feeds = {"market": market(data)}
    if matches is not None:
        feeds["fixtures"] = fixtures(data, matches)
    with conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = '10s'")
        cur.execute("SELECT pg_advisory_xact_lock(4182026)")
        for kind, payload in feeds.items():
            key = CURRENT_SEASON, kind
            cur.execute("SELECT checked,payload FROM private.live_feed WHERE season=%s AND kind=%s", key)
            old = cur.fetchone()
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
            events = changes(previous, payload)
            cur.executemany("INSERT INTO private.live_change VALUES (%s,%s,%s,%s,%s,%s,%s)",
                            [(*key, e["id"], checked, observed, Json(e["before"]), Json(e["after"]))
                             for e in events])
            cur.execute("UPDATE private.live_feed SET checked=%s,changed=%s,payload=%s WHERE season=%s AND kind=%s",
                        (observed, observed, Json(payload), *key))
            print(kind, len(events), "transitions")


def main(step):
    path = Path(os.environ["RUNNER_TEMP"]) / "poll.json"
    if step == "fetch":
        now = datetime.now(timezone.utc)
        data, matches = fetch(os.environ["FIXTURES"] == "true")
        path.write_text(json.dumps([now.isoformat(), data, matches]))
        return
    require(step == "publish")
    stamp, data, matches = json.loads(path.read_text())
    observed = utc(stamp)
    require(0 <= (datetime.now(timezone.utc) - observed).total_seconds() < 300)
    with TemporaryDirectory() as tmp:
        ca = Path(tmp) / "root.crt"
        ca.write_text(os.environ["INGEST_CA"])
        with closing(psycopg2.connect(host=os.environ["INGEST_HOST"], port=5432, dbname="postgres",
                                     user=os.environ["INGEST_USER"], password=os.environ["INGEST_PASSWORD"],
                                     sslmode="verify-full", sslrootcert=str(ca), connect_timeout=10)) as conn:
            publish(conn, observed, data, matches)
    print("Committed", stamp, "players", len(data["elements"]), "fixtures", len(matches or []))


if __name__ == "__main__":
    main(sys.argv[1])
