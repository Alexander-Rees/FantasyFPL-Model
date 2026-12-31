"""Private, local xMinutes CSV intake. No provider or production credentials."""
import argparse
import csv
import io
import json
import math
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gameweek_decision import fetch, utc
from live_market import CURRENT_SEASON, fixtures, market

FIELDS = ["fpl_id", "gameweek", "fixture_id", "minutes"]


def check(condition, message):
    if not condition:
        raise ValueError(message)


def parse(stream, roster, calendar, first):
    """Normalize one source vintage. Never infer identity from names."""
    check(roster["season"] == calendar["season"] == CURRENT_SEASON, "Season mismatch")
    clubs = {p["id"]: p["team"] for p in roster["players"]}
    opponents = {}
    for g in calendar["games"]:
        for club in (g["home"], g["away"]):
            opponents.setdefault((club, g["week"]), set()).add(g["id"])
    reader = csv.DictReader(stream)
    check(reader.fieldnames == FIELDS, "Unexpected CSV header")
    seen, totals, unmapped = set(), {}, set()
    for row in reader:
        error = f"Invalid minutes row {reader.line_num}"
        check(None not in row and None not in row.values(), error)
        try:
            player, week = int(row["fpl_id"]), int(row["gameweek"])
            fixture = int(row["fixture_id"]) if row["fixture_id"] else None
            minutes = float(row["minutes"])
        except ValueError:
            raise ValueError(error) from None
        check(player > 0 and first <= week <= min(first + 5, 38), error)
        check(fixture is None or fixture > 0, error)
        check(math.isfinite(minutes) and 0 <= minutes <= (90 if fixture else 180), error)
        key = week, player, fixture
        check(key not in seen, f"Duplicate key on row {reader.line_num}")
        seen.add(key)
        if player not in clubs:
            unmapped.add(player)
            continue
        games = opponents.get((clubs[player], week), set())
        if fixture is not None:
            check(fixture in games, error)
        else:
            check(minutes <= len(games) * 90, error)
        group = totals.setdefault(week, {}).setdefault(str(player), {})
        check(not group or (fixture is not None and "week" not in group), error)
        group[str(fixture or "week")] = minutes
    check(totals or unmapped, "Empty CSV")
    return totals, sorted(unmapped)


def ingest(db, source, first, stream, roster, calendar, captured, published=None):
    check(re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", source), "Invalid source label")
    check(1 <= first <= 38, "Invalid horizon")
    check(published is None or published <= captured, "Future publication")
    totals, unmapped = parse(stream, roster, calendar, first)
    season = roster["season"]
    check(first == next((i for i, d in enumerate(calendar["deadlines"], 1) if utc(d) > captured), None),
          "Horizon must start at the next deadline")
    stamp = captured.astimezone(timezone.utc).isoformat(timespec="microseconds")
    publication = published.isoformat() if published else None
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS minutes (
            source TEXT, season TEXT, first INTEGER, week INTEGER, captured TEXT,
            published TEXT, payload TEXT NOT NULL, PRIMARY KEY(source, season, first, week))""")
        for week, players in totals.items():
            db.execute("""INSERT INTO minutes VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(source, season, first, week) DO UPDATE SET
                captured=excluded.captured, published=excluded.published, payload=excluded.payload
                WHERE excluded.captured >= minutes.captured
                AND (minutes.published IS NULL OR excluded.published >= minutes.published)
                AND (minutes.payload <> excluded.payload OR minutes.published IS NOT excluded.published)""",
                       (source, season, first, week, stamp, publication, json.dumps(players, sort_keys=True)))
    return unmapped


def report(db, source, season, first, now):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='minutes'").fetchone():
        return []
    rows = db.execute("""SELECT week,captured,published,payload FROM minutes
        WHERE source=? AND season=? AND first=? ORDER BY week""", (source, season, first))
    return [dict(source=source, season=season, first=first, week=week, horizon=week-first+1,
                 captured=stamp, published=published, players=len(json.loads(payload)),
                 stale=now-utc(published or stamp) >= timedelta(hours=24))
            for week, stamp, published, payload in rows]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("first", type=int)
    parser.add_argument("--published", type=utc)
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    directory = Path.home() / ".local/share/fpl-private"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "minutes.sqlite"
    if args.report and not path.exists():
        raise SystemExit("No imports available")
    with closing(sqlite3.connect(path)) as db:
        if not args.report:
            content = sys.stdin.read(2000001)
            check(len(content) <= 2000000, "CSV exceeds local limit")
            data, games = fetch()
            roster, calendar = market(data), fixtures(data, games)
            missing = ingest(db, args.source, args.first, io.StringIO(content), roster, calendar,
                             datetime.now(timezone.utc), args.published)
            print("Unmapped FPL IDs:", missing)
        print(json.dumps(report(db, args.source, CURRENT_SEASON, args.first, datetime.now(timezone.utc))))


if __name__ == "__main__":
    main()
