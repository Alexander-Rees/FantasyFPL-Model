"""Fixed training window, weekly point-in-time features for 2024-25."""

import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.request import urlopen

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit, logit
from threadpoolctl import threadpool_limits

from panel import (
    CLEAN,
    FEATURES,
    FILES,
    ROOT,
    archive,
    build,
    fit,
    metrics,
    outcomes,
    report,
    squad,
)

CACHE = ROOT.parent / "panel24"
TRAIN = (*range(7, 15), *range(16, 23))
TEST = tuple(range(25, 31))
MANIFEST = Path(__file__).with_name("dated24.tsv")
PINS = {
    int(w): (date, rev, digest)
    for w, date, rev, digest in (
        line.split() for line in MANIFEST.read_text().splitlines()
    )
}


def fetch():
    for _, rev, _ in PINS.values():
        folder = CACHE / rev
        folder.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            if not (folder / name).exists():
                url = f"https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/{rev}/data/2024-25/{name}"
                with urlopen(url, timeout=30) as response:
                    data = response.read()
                (folder / name).write_bytes(data)


def week_data(raw, w):
    date, rev, digest = PINS[w]
    folder = CACHE / rev
    x, slate = build(raw, w, folder, hashes={w: digest}, keeper_goals=10)
    games = pd.read_csv(folder / "fixtures.csv")
    kickoff = pd.to_datetime(
        games.loc[games.event == w, "kickoff_time"], utc=True
    ).min()
    if pd.Timestamp(date) + pd.Timedelta(hours=3) >= kickoff:
        raise ValueError("Late snapshot")
    if not x.index.is_unique or x.position.isna().any():
        raise ValueError("Invalid roster")
    slate["gw"] = w
    slate["raw"] = np.exp(-slate.against)
    return x, slate


def label_sides(raw, slate):
    scores = raw.drop_duplicates(["GW", "fixture"]).set_index(["GW", "fixture"])
    g = slate.join(scores[["team_h_score", "team_a_score"]], on=["gw", "fixture"])
    if g[["team_h_score", "team_a_score"]].isna().any().any():
        raise ValueError("Missing scores")
    g["clean"] = (np.where(g.home, g.team_a_score, g.team_h_score) == 0).astype(int)
    return g


def calibrate(sides):
    if (
        not set(sides.gw).issubset(TRAIN)
        or sides.duplicated(["gw", "fixture", "home"]).any()
    ):
        raise ValueError("Invalid calibration rows")
    z = logit(sides.raw.to_numpy())
    y = sides.clean.to_numpy()

    def loss(theta):
        intercept, slope = theta
        eta = intercept + slope * z
        return np.sum(np.logaddexp(0, eta) - y * eta) + 5 * (
            intercept**2 + (slope - 1) ** 2
        )

    result = minimize(loss, [0.0, 1.0], bounds=[(None, None), (0, None)])
    if not result.success:
        raise ValueError(result.message)
    return result.x


def adjust(x, slate, theta):
    a, b = theta
    slate["adjusted"] = expit(a + b * logit(slate.raw))
    sums = slate.groupby("club").adjusted.sum()
    x["adjusted_clean"] = (
        x.position.map(CLEAN) * x.sixty * x.fitness * x.club.map(sums).fillna(0)
    )
    x["calibrated"] = x.stat - x.xp_clean + x.adjusted_clean


def inputs(raw):
    training = []
    sides = []
    for w in TRAIN:
        x, g = week_data(raw, w)
        training.append(outcomes(raw, x, g))
        sides.append(label_sides(raw, g))
    theta = calibrate(pd.concat(sides))
    tests = {}
    for w in TEST:
        x, g = week_data(raw, w)
        adjust(x, g, theta)
        tests[w] = (x, g)
    return pd.concat(training), theta, tests


def reliability(sides, key):
    p = sides[key]
    y = sides.clean
    return {
        "mean": p.mean(),
        "actual": y.mean(),
        "brier": ((p - y) ** 2).mean(),
        "log_loss": -np.mean(y * np.log(p) + (1 - y) * np.log1p(-p)),
        "bands": {
            str(i): {
                "n": len(g),
                "predicted": g[key].mean(),
                "observed": g.clean.mean(),
            }
            for i, g in sides.groupby(np.floor(p * 10))
        },
    }


def run(folder):
    folder.mkdir(parents=True, exist_ok=False)
    raw, digest = archive("2024-25")
    raw = raw[raw.position != "AM"]
    train, theta, tests = inputs(raw)
    predictions = pd.concat([x for x, _ in tests.values()])
    with threadpool_limits(limits=2):
        times = fit(train, predictions)
    models = ["weighted", "stat", "calibrated", *times]
    weekly = {}
    all_sides = []
    rows = []
    for w, (_, g) in tests.items():
        x = predictions[predictions.gw == w].copy()
        chosen = squad(x).index
        y = outcomes(raw, x, g)
        sides = label_sides(raw, g)
        all_sides.append(sides)
        rows.append(y)
        weekly[w] = {
            "n": len(y),
            "chance_missing": int(y.chance_missing.sum()),
            "models": {k: report(y, k, y.loc[chosen]) for k in models},
            "clean": {k: reliability(sides, k) for k in ["raw", "adjusted"]},
        }
    data = pd.concat(rows)
    sides = pd.concat(all_sides)
    single = data[data.games == 1]
    result = {
        "weekly": weekly,
        "training": train.groupby("gw").size().to_dict(),
        "features": FEATURES,
        "theta": theta.tolist(),
        "archive": digest,
        "pins": PINS,
        "timings": times,
        "seed": 42,
        "n": len(data),
        "side_n": len(sides),
        "games": data.games.value_counts().to_dict(),
        "minutes": metrics(data.minutes_prediction - data.actual_minutes),
        "start_brier": ((single.start_prediction - single.actual_starts) ** 2).mean(),
        "clean": {k: reliability(sides, k) for k in ["raw", "adjusted"]},
        "models": {k: metrics(data[k] - data.actual_total_points) for k in models},
        "hashes": {},
    }
    for name, frame in [("players", data), ("sides", sides)]:
        path = folder / f"{name}.csv"
        frame.to_csv(path)
        result["hashes"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
    for name in [
        "holdout.py",
        "dated24.tsv",
        "panel.py",
        "replay.py",
        "../flask-api/features.py",
    ]:
        result["hashes"][name] = hashlib.sha256(
            (MANIFEST.parent / name).read_bytes()
        ).hexdigest()
    (folder / "report.json").write_text(json.dumps(result, allow_nan=False, indent=2))
    print(result["hashes"])


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1] == "--fetch":
        fetch()
    else:
        run(Path(sys.argv[1]))
