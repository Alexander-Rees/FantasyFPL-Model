"""Private 2026-27 next-round forecasts. No database or publication credentials."""

import datetime as dt
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from sklearn.ensemble import HistGradientBoostingRegressor
from threadpoolctl import threadpool_limits

from panel import GOALS, components, schedule

SOLVER = Path(__file__).resolve().parents[1] / "backend/solver"
sys.path.insert(0, str(SOLVER))
import fpl_solver

MODELS = ("weighted", "stat", "calibrated", "histogram", "layers")
STATS = (
    "minutes",
    "total_points",
    "starts",
    "goals_scored",
    "assists",
    "expected_goals",
    "expected_assists",
    "saves",
    "bonus",
    "yellow_cards",
    "red_cards",
    "own_goals",
    "penalties_saved",
    "penalties_missed",
)
FEATURES = [
    "minutes",
    "starts",
    "total_points",
    "expected_goals",
    "expected_assists",
    "sixty",
    "play",
    "dc",
]


def now():
    return dt.datetime.now(dt.UTC)


def window(b):
    (event,) = [e for e in b["events"] if e["is_next"]]
    deadline = dt.datetime.fromisoformat(event["deadline_time"])
    if not (dt.date(2026, 8, 1) <= deadline.date() <= dt.date(2027, 6, 1)):
        raise ValueError("Unsupported season")
    checked = []
    for e in b["events"]:
        if e["id"] >= event["id"] or not (e["finished"] and e["data_checked"]):
            break
        checked.append(e["id"])
    if len(checked) < 6 or checked != list(range(1, len(checked) + 1)):
        raise ValueError("Incomplete history")
    return event["id"], deadline - dt.timedelta(minutes=5), checked


def fetch(folder):
    folder.mkdir(parents=True, exist_ok=False)
    with requests.Session() as session:

        def get(name, key):
            time.sleep(0.5)
            response = session.get(
                "https://fantasy.premierleague.com/api/" + key + "/", timeout=25
            )
            response.raise_for_status()
            data = response.json()
            (folder / name).write_text(json.dumps(data))
            return data

        b = get("bootstrap.json", "bootstrap-static")
        _, cutoff, checked = window(b)
        get("fixtures.json", "fixtures")
        for w in checked:
            get(f"{w}.json", f"event/{w}/live")
        if now() >= cutoff:
            raise ValueError("Too late")
        (folder / "captured").write_text(now().isoformat())


def history(folder, checked, fixtures):
    rows = []
    for w in checked:
        ids = set(fixtures.loc[fixtures.event == w, "id"])
        for player in json.loads((folder / f"{w}.json").read_text())["elements"]:
            # Live stats are round totals. Never duplicate a double across fixtures.
            (detail,) = player["explain"]
            if detail["fixture"] not in ids:
                raise ValueError("Unmatched fixture")
            row = {k: float(player["stats"][k]) for k in STATS}
            dc = sum(
                s["points"]
                for s in detail["stats"]
                if s["identifier"] == "defensive_contribution"
            )
            rows.append(
                dict(
                    row,
                    id=player["id"],
                    gw=w,
                    dc=dc,
                    play=float(row["minutes"] > 0),
                    sixty=float(row["minutes"] >= 60),
                )
            )
    h = pd.DataFrame(rows)
    if h.duplicated(["id", "gw"]).any() or not np.isfinite(h.values).all():
        raise ValueError("Invalid live history")
    return h


def rates(h):
    # All training inputs end one observation before the label.
    ordered = h.sort_values(["id", "gw"]).reset_index(drop=True)
    smoothed = ordered.groupby("id")[FEATURES].ewm(halflife=3).mean().droplevel(0)
    lag = smoothed.groupby(ordered.id).shift()
    eligible = ordered.groupby("id").cumcount() >= 5
    with threadpool_limits(limits=2):
        model = HistGradientBoostingRegressor(random_state=42, early_stopping=False)
        model.fit(lag[eligible], ordered.total_points[eligible])
        recent = smoothed.groupby(ordered.id).last()
        recent["histogram"] = model.predict(recent)
    return recent


def minutes(x, recent):
    x["start"] = recent.starts * x.fitness
    x["cameo"] = (recent.play - recent.starts).clip(lower=0) * x.fitness
    x["absent"] = 1 - x.start - x.cameo
    x["sixty"] = recent.sixty
    x["play"] = recent.play
    x["xm"] = recent.minutes
    x["expected_minutes"] = x.xm * x.fitness
    x["reach60"] = x.sixty * x.fitness
    if (x.absent < -1e-8).any() or (x.reach60 > 1 - x.absent + 1e-8).any():
        raise ValueError("Inconsistent minutes")


def layers(per):
    # Non-penalty and penalty attempts are combined in the official xG field.
    # Allocate each club's goal line across projected player exposure.
    parts = components(per, keeper_goals=10)
    parts["defensive_contributions"] = (
        per.dc / (per.minutes + 180) * per.expected_minutes
    )
    per["stat"] = parts.sum(axis=1)
    per["xp_clean"] = parts.clean
    per["adjusted_clean"] = parts.clean * np.divide(per.adjusted, per.raw)
    per["calibrated"] = per.stat - parts.clean + per.adjusted_clean
    group = [per.fixture, per.club]
    for key, share, price in [
        ("goals", 1.0, per.position.map(GOALS | {"GK": 10})),
        ("assists", 0.75, 3),
    ]:
        weight = parts[key] / price
        total = weight.groupby(group).transform("sum")
        parts[key] = price * share * per.team_goals * weight / total.replace(0, np.nan)
    parts["clean"] = per.adjusted_clean
    if not np.isfinite(parts.values).all():
        raise ValueError("Incomplete components")
    per["layers"] = parts.sum(axis=1)
    return per[["stat", "calibrated", "layers"]].join(parts.add_prefix("layer_"))


def predict(b, f, h, w, checked):
    slate = schedule(f[f.event.isin([*checked, w])], w, "dynamic")
    slate["team_goals"] = (
        slate.groupby("fixture").against.transform("sum") - slate.against
    )
    slate["raw"] = np.exp(-slate.against)
    slate["adjusted"] = 1 / (
        1 + np.exp(0.14397704) * ((1 - slate.raw) / slate.raw) ** 0.91136638
    )
    p = pd.DataFrame(b["elements"]).set_index("id")
    x = p[
        ["code", "web_name", "team", "can_select", "now_cost", "ep_next", "status"]
    ].rename(columns={"team": "club"})
    x["team_name"] = x.club.map({t["id"]: t["short_name"] for t in b["teams"]})
    if not x.index.is_unique or x.team_name.isna().any():
        raise ValueError("Invalid roster")
    x["position"] = p.element_type.map(dict(enumerate(GOALS, 1)))
    x["fitness"] = (
        p.chance_of_playing_next_round.fillna(100).where(p.can_select, 0) / 100
    )
    x = x.join(h.groupby("id")[[*STATS, "dc"]].sum())
    x["observations"] = h.groupby("id").size()
    x["games"] = x.club.map(slate.club.value_counts()).fillna(0)
    eligible = x.observations.ge(5) & x.minutes.gt(0)
    y = x.loc[eligible].copy()
    recent = rates(h).loc[y.index]
    minutes(y, recent)
    y["weighted"] = (
        (recent.total_points + 0.25)
        / (recent.minutes + 9)
        * y.expected_minutes
        * y.games
    )
    y["histogram"] = recent.histogram * y.games * y.fitness
    per = y.reset_index().merge(slate, on="club").set_index("id")
    scores = layers(per).groupby(level=0).sum()
    y = y.join(scores.reindex(y.index, fill_value=0))
    if not np.isfinite(y[list(MODELS)].values).all():
        raise ValueError("Incomplete forecast")
    return x.join(y.drop(columns=x.columns)), slate


def optimal(x, key):
    players = [
        {
            "id": int(i),
            "position": r.position,
            "club": str(r.club),
            "price": int(r.now_cost),
            "points": float(r[key]),
        }
        for i, r in x[x.can_select & x[key].notna()].iterrows()
    ]
    request = fpl_solver.read_request(
        {"mode": "NEW_SQUAD", "players": players, "budget": 1000}
    )
    cwd = Path.cwd()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.chdir(tmp)
            team = fpl_solver.solve(request)
        finally:
            os.chdir(cwd)
    team["points"] = float(
        x.loc[team["startingXi"], key].sum() + x.loc[team["captain"], key]
    )
    team["cost"] = int(x.loc[team["startingXi"] + team["bench"], "now_cost"].sum())
    return team


def run(folder, out):
    b = json.loads((folder / "bootstrap.json").read_text())
    w, cutoff, checked = window(b)
    captured = dt.datetime.fromisoformat((folder / "captured").read_text())
    if not captured <= now() < cutoff:
        raise ValueError("Outside forecast window")
    f = pd.DataFrame(json.loads((folder / "fixtures.json").read_text()))
    h = history(folder, checked, f)
    x, slate = predict(b, f, h, w, checked)
    if not x.ep_next.notna().all():
        print("Official coverage incomplete")
    teams = {k: optimal(x, k) for k in MODELS}
    out.mkdir(parents=True, exist_ok=False)
    x.to_csv(out / "players.csv")
    slate.to_csv(out / "fixtures.csv", index=False)
    (out / "teams.json").write_text(json.dumps(teams, indent=2))
    files = [
        *folder.iterdir(),
        *out.iterdir(),
        Path(__file__),
        SOLVER / "fpl_solver.py",
        Path(__file__).with_name("panel.py"),
    ]
    hashes = {
        str(p.relative_to(p.parent.parent))
        if p.parent != out
        else p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in files
    }
    finished = now()
    if finished >= cutoff:
        raise ValueError("Missed cutoff")
    report = {
        "season": "2026-27",
        "gw": w,
        "checked": checked[-1],
        "provisional": checked[-1] != w - 1,
        "captured": captured.isoformat(),
        "generated": finished.isoformat(),
        "cutoff": cutoff.isoformat(),
        "roster": len(x),
        "official": int(pd.to_numeric(x.ep_next, errors="coerce").count()),
        "models": list(MODELS),
        "seed": 42,
        "min_observations": 5,
        "covered": int(x.layers.count()),
        "hashes": hashes,
    }
    (out / "manifest.json").write_text(json.dumps(report, indent=2))
    print(w, len(x), x.layers.count(), finished)


if __name__ == "__main__":
    os.umask(0o077)
    source = Path(sys.argv[1])
    if not source.exists():
        fetch(source)
    run(source, Path(sys.argv[2]))
