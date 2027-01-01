"""One public Sideline Quant feed per fixture refresh. No points or personal data."""
import json
import math
from datetime import timedelta

import requests

from gameweek_decision import require, utc


def upcoming(data, now):
    return next((e for e in sorted(data["events"], key=lambda e: e["id"])
                 if utc(e["deadline_time"]) > now), None)


def download(data, now):
    event = upcoming(data, now)
    if not event:
        return None
    week = event["id"]
    require(type(week) is int and 1 <= week <= 38)
    try:
        with requests.get(f"https://sidelinequant.com/data/gw/{week}/projections.json",
                          stream=True, timeout=(4, 12), allow_redirects=False) as response:
            require(response.status_code == 200)
            body = bytearray()
            for chunk in response.iter_content(65536):
                body.extend(chunk)
                require(len(body) <= 8_000_000)
            return json.loads(body, parse_constant=reject_constant)
    except (requests.RequestException, ValueError, RecursionError):
        print("Minutes source unavailable")
        return None


def reject_constant(_):
    raise ValueError("Invalid number")


def normalize(feed, data, matches, now):
    event = upcoming(data, now)
    require(event and feed["produced_by"] == "Sideline Quant" and feed["schema_version"] == "1.0")
    require(feed["licence"]["name"] == "CC BY 4.0")
    week = event["id"]
    require(feed["gameweek"] == week and utc(feed["deadline"]) == utc(event["deadline_time"]))
    published = utc(feed["generated_at"])
    require(timedelta(0) <= now - published < timedelta(hours=24))
    teams = {p["id"]: p["team"] for p in data["elements"]}
    games = {m["id"]: m for m in matches if m["event"] == week}
    eligible = {(pid, fid) for pid, team in teams.items() for fid, match in games.items()
                if team in (match["team_h"], match["team_a"])}
    seen, values = set(), {}
    require(feed["n_rows"] == len(feed["rows"]))
    for row in feed["rows"]:
        pid, fid, minutes = row["player_id"], row["fixture_id"], row["e_mins"]
        require(type(pid) is int and type(fid) is int and (pid, fid) in eligible)
        require(type(row["was_home"]) is bool and row["gameweek"] == week)
        require(games[fid]["team_h" if row["was_home"] else "team_a"] == teams[pid])
        require((pid, fid) not in seen and type(minutes) in (float, int))
        require(math.isfinite(minutes) and 0 <= minutes <= 90)
        seen.add((pid, fid))
        values.setdefault(str(pid), {})[str(fid)] = round(minutes, 2)
    require(len(values) == feed["n_players"] and seen and len(seen) >= .9 * len(eligible))
    return dict(status="ok", source="Sideline Quant", week=week, deadline=event["deadline_time"],
                published=published.isoformat(), values=values, covered=len(seen), eligible=len(eligible))


def latest(feed, data, matches, now, prior):
    try:
        result = normalize(feed, data, matches, now)
        if prior and prior.get("published"):
            require(result["week"] >= prior["week"])
            if result["week"] == prior["week"]:
                require(utc(result["published"]) >= utc(prior["published"]))
                if result["published"] == prior["published"]:
                    require(result["values"] == prior["values"])
        return result
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        print("Minutes rejected or missing. Keeping the last successful observation.")
        return dict(prior or {}, status="stale")
