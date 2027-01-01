"""Score a local V21 row against official checked gameweek totals."""
import hashlib
import json
import math
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.request import urlopen


def stamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("Missing UTC offset")
    return dt


def require(ok, message):
    if not ok:
        raise ValueError(message)


def score(snapshot, bootstrap, fixtures, live):
    week = snapshot["gameweek"]
    event, = [e for e in bootstrap["events"] if e["id"] == week]
    due = stamp(event["deadline_time"])
    meta = snapshot["metadata"]
    require(snapshot["season"] == "2026-27" and due.year in (2026, 2027)
            and meta["target"] == week and meta["release"]
            and due == stamp(snapshot["deadline"]) == stamp(meta["deadline"])
            and stamp(meta["published"]) <= stamp(snapshot["observed"]) <= stamp(snapshot["captured"])
            < due - timedelta(minutes=5), "Invalid release or cutoff")
    require(event["finished"] is True and event["data_checked"] is True, "Unchecked round")
    games = [g for g in fixtures if g["event"] == week]
    saved = snapshot["facts"]["fixtures"]
    require(games and all(g["finished"] is True for g in games)
            and sorted((g["id"], g["team_h"], g["team_a"]) for g in games)
            == sorted((g["id"], g["home"], g["away"]) for g in saved), "Fixture mismatch")
    actual = {str(p["id"]): p["stats"] for p in live["elements"]}
    codes = {str(p["id"]): p["code"] for p in bootstrap["elements"]}
    predictions = snapshot["predictions"]
    require(len(actual) == len(live["elements"]) and len(predictions) == meta["scores"],
            "Duplicate results or incomplete predictions")
    errors = {"model": [], "fpl": []}
    blanks = absent = missing = 0
    for pid, prediction in predictions.items():
        player = snapshot["facts"]["roster"][pid]
        require(pid in actual and codes.get(pid) == player["code"], "Missing or changed player")
        stats = actual[pid]
        points = stats["total_points"]
        require(type(points) is int and type(stats["minutes"]) is int, "Invalid actual")
        if not any(player["team"] in (g["home"], g["away"]) for g in saved):
            require(not points and not stats["minutes"], "Unexpected blank result")
            blanks += 1
            continue
        absent += stats["minutes"] == 0
        if player["ep"] is None:
            missing += 1
            continue
        for key, value in (("model", prediction), ("fpl", player["ep"])):
            require(type(value) in (float, int) and math.isfinite(value), "Invalid prediction")
            errors[key].append(value - points)
    n = len(errors["model"])
    require(n, "Empty comparison")
    return dict(week=week, release=meta["release"], paired=n, blanks=blanks,
                zeroMinutes=absent, missingFpl=missing,
                models={k: dict(mae=sum(map(abs, v))/n, bias=sum(v)/n,
                                rmse=math.sqrt(sum(x*x for x in v)/n)) for k, v in errors.items()})


def collect(snapshot):
    def get(path):
        with urlopen("https://fantasy.premierleague.com/api/" + path + "/", timeout=30) as response:
            return json.load(response)

    week = snapshot["gameweek"]
    bootstrap = get("bootstrap-static")
    event, = [e for e in bootstrap["events"] if e["id"] == week]
    require(event["finished"] and event["data_checked"], "Unchecked round")
    inputs = [snapshot, bootstrap, get("fixtures"), get(f"event/{week}/live")]
    report = score(*inputs)
    raw = json.dumps(inputs, sort_keys=True).encode()
    digest = hashlib.sha256(raw).hexdigest()
    directory = Path.home() / "FPL-Research" / "results"
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / f"GW{week}-{digest}.json"
    if not file.exists():
        with file.open("xb") as stream:
            stream.write(raw)
    require(file.read_bytes() == raw, "Archive mismatch")
    print(json.dumps(dict(report, inputs=digest), indent=2))


if __name__ == "__main__":
    os.umask(0o077)
    collect(json.loads(Path(sys.argv[1]).read_text()))
