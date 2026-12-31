"""Read-only preflight for a single-fixture, next-deadline forecast."""
import argparse
import gzip
import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from fpl_season import CURRENT_SEASON, DEFAULT_MODEL_VERSION, model_paths

FEATURE_VERSION = "fixture-v1"
FLAGS = ("is_current", "is_next", "finished", "data_checked")
TEXT = "first_name second_name web_name status news".split()
STATS = """form points_per_game selected_by_percent influence creativity threat ict_index
expected_goals expected_assists expected_goal_involvements expected_goals_conceded""".split()
INTS = """id team element_type now_cost total_points event_points transfers_in transfers_out
transfers_in_event transfers_out_event minutes goals_scored assists clean_sheets
goals_conceded saves bonus bps""".split()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def require(condition):
    if not condition:
        raise ValueError("invalid input")


def utc(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(stamp.utcoffset() == timedelta(0))
    return stamp


def ordered(rows):
    require(isinstance(rows, list) and rows)
    ids = [row["id"] for row in rows]
    require(all(type(i) is int and i > 0 for i in ids) and len(ids) == len(set(ids)))
    return sorted(rows, key=lambda row: row["id"])


def roster(data):
    teams = [(t["id"], t["name"]) for t in ordered(data["teams"])]
    ids = {i for i, _ in teams}
    require(ids == set(range(1, 21)) and len({name for _, name in teams}) == 20)
    require(all(isinstance(name, str) and name.strip() for _, name in teams))
    players = []
    for p in ordered(data["elements"]):
        require(all(type(p[k]) is int for k in INTS))
        require(all(isinstance(p[k], str) for k in TEXT))
        require(p["team"] in ids and p["element_type"] in range(1, 5) and p["now_cost"] > 0)
        require(p["status"] in {"a", "d", "i", "s", "u", "n"} and (p["web_name"] or p["second_name"]))
        chance = p["chance_of_playing_next_round"]
        require(chance is None or (type(chance) is int and 0 <= chance <= 100))
        stats = [float(p[k]) for k in STATS if type(p[k]) in (str, int, float)]
        require(len(stats) == len(STATS) and all(map(math.isfinite, stats)))
        require(0 <= float(p["selected_by_percent"]) <= 100 and p["minutes"] >= 0)
        players.append(([p[k] for k in INTS + TEXT], stats, chance, p.get("code")))
    require({p["team"] for p in data["elements"]} == ids)
    # This season's reviewed feed already contains 691 IDs. Fail closed on shrinkage.
    require(set(range(1, 692)).issubset(p["id"] for p in data["elements"]))
    return teams, players


def calendar(events, season):
    require(season == "2026-27" and [e["id"] for e in events] == list(range(1, 39)))
    dates = [utc(e["deadline_time"]) for e in events]
    require(dates[0] == utc("2026-08-21T17:30:00Z") and dates[-1] == utc("2027-05-30T13:30:00Z"))
    require(all(a < b for a, b in zip(dates, dates[1:])))
    require(all(type(e[k]) is bool for e in events for k in FLAGS))
    current = [e["id"] for e in events if e["is_current"]]
    upcoming = [e["id"] for e in events if e["is_next"]]
    require(len(current) <= 1 and len(upcoming) <= 1)
    finished = [e["id"] for e in events if e["finished"]]
    checked = [e["id"] for e in events if e["data_checked"]]
    require(finished == list(range(1, len(finished) + 1)) and checked == finished[:len(checked)])
    last = current[0] if current else len(finished)
    require(len(finished) <= last <= len(finished) + 1)
    require(not upcoming or upcoming == [last + 1])
    return dates, last, upcoming, len(checked)


def schedule(fixtures, target):
    matches = ordered(fixtures)
    require(len(matches) == 380)
    pairs = set()
    selected = []
    clubs = Counter()
    for f in matches:
        home, away, gw = f["team_h"], f["team_a"], f["event"]
        require(all(type(i) is int and 1 <= i <= 20 for i in (home, away)) and home != away)
        require(gw is None or (type(gw) is int and 1 <= gw <= 38))
        pairs.add((home, away))
        if gw == target and target:
            kickoff = f["kickoff_time"]
            selected.append((f["id"], home, away, utc(kickoff).isoformat() if kickoff else None))
            clubs.update((home, away))
    require(len(pairs) == 380)
    return selected, clubs, any(f["event"] is None for f in matches)


def decide(data, fixtures, now, season, model=None, published=None):
    """published is a verified V13 version, never a poll digest."""
    result = dict(season=season, target=None, cutoff=None, source_hash=None, release=None,
                  model=DEFAULT_MODEL_VERSION, model_hash=None, feature_version=FEATURE_VERSION,
                  next_check=None, players=None, teams=None, fixtures=None)

    def report(action, reason):
        return dict(result, action=action, reason=reason)

    try:
        require(now.utcoffset() == timedelta(0))
        teams, players = roster(data)
        events = ordered(data["events"])
        dates, last, upcoming, cutoff = calendar(events, season)
        target = upcoming[0] if upcoming else None
        matches, clubs, postponed = schedule(fixtures, target)
        flags = [[e[k] for k in FLAGS] for e in events]
        deadlines = [d.isoformat() for d in dates[:target]]
        source = digest([teams, players, deadlines, flags, matches, postponed])
        result.update(target=target, cutoff=cutoff, players=len(players), teams=len(teams),
                      fixtures=len(matches), source_hash=source)
        if last and dates[last - 1] > now:
            return report("invalid", "premature_current")
        if cutoff == 38:
            return report("defer", "season_complete")
        check = now + timedelta(minutes=30)
        if target and now < dates[target - 1]:
            check = min(check, dates[target - 1])
        result["next_check"] = check.isoformat()
        if not target or dates[target - 1] <= now:
            return report("defer", "deadline_flags_pending")
        if cutoff != last:
            return report("defer", "history_pending")
        if postponed or any(m[-1] is None for m in matches):
            return report("defer", "postponement")
        if max(clubs.values(), default=0) > 1:
            return report("defer", "double_gameweek")
        if len(clubs) != 20:
            return report("defer", "blank_gameweek")
        if any(utc(m[-1]) <= dates[target - 1] for m in matches):
            return report("invalid", "fixture_before_deadline")
        if model is None:
            return report("defer", "model_missing")
        require(model["season"] == season and model["version"] == DEFAULT_MODEL_VERSION)
        require(type(model["cutoff"]) is int and 0 <= model["cutoff"] <= cutoff)
        require(re.fullmatch("[0-9a-f]{64}", model["digest"]))
        result["model_hash"] = model["digest"]
        if model["cutoff"] != cutoff:
            return report("defer", "stale_history")
        release = digest([season, target, cutoff, source, model["version"], model["digest"], FEATURE_VERSION])
        result["release"] = release
        if release == published:
            return report("skip", "unchanged")
        return report("refresh", "changed" if published else "no_verified_release")
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return report("invalid", "inconsistent_input")


def bundle(base):
    paths = model_paths(base)
    if paths["dir"] == base:
        return None
    try:
        metrics = json.loads(Path(paths["metrics"]).read_bytes())
        hashes = {}
        for key in ("model", "team_encoder", "position_encoder", "feature_columns"):
            content = Path(paths[key]).read_bytes()
            require(content)
            hashes[key] = hashlib.sha256(content).hexdigest()
    except FileNotFoundError:
        return None
    return dict(season=metrics["season"], version=metrics["version"],
                cutoff=metrics["cutoff"], history_hash=metrics.get("history_hash"),
                digest=digest([metrics, hashes]))


def fetch(include_fixtures=True):
    with requests.Session() as session:
        retry = Retry(total=2, backoff_factor=0.5, respect_retry_after_header=False,
                      status_forcelist=(429, 500, 502, 503, 504))
        session.mount("https://", HTTPAdapter(max_retries=retry))

        def get(endpoint):
            response = session.get(f"https://fantasy.premierleague.com/api/{endpoint}/",
                                   timeout=(4, 12), allow_redirects=False)
            require(response.status_code == 200)
            return response.json()

        return get("bootstrap-static"), get("fixtures") if include_fixtures else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--live", action="store_true")
    source.add_argument("--recording", type=Path)
    parser.add_argument("--now", type=utc)
    parser.add_argument("--models", default="models")
    parser.add_argument("--published", help="verified version from last-publication.sql")
    args = parser.parse_args()
    try:
        if args.live:
            data, fixtures = fetch()
        else:
            with gzip.open(args.recording) as recording:
                data, fixtures = json.load(recording)
        model = bundle(args.models)
        result = decide(data, fixtures, args.now or datetime.now(timezone.utc),
                        CURRENT_SEASON, model, args.published)
    except (OSError, EOFError, ValueError, KeyError, TypeError, requests.RequestException):
        result = dict(action="invalid", reason="source_or_artifact_error")
    print(json.dumps(result, sort_keys=True))
    return 2 if result["action"] == "invalid" else 0


if __name__ == "__main__":
    raise SystemExit(main())
