"""2023-24 dated development panel. Keep outcome joins downstream of prediction."""

import functools
import hashlib
import io
import json
import operator
import os
import resource
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import poisson
from sklearn.ensemble import HistGradientBoostingRegressor

from fetch_panel import FILES, HASHES, REVISIONS, ROOT
from replay import (
    FEATURE_COLUMNS,
    LabelEncoder,
    RandomForestRegressor,
    calculate_recency_weights,
    encode_categoricals,
    metrics,
    normalize,
    prepare_training_features,
    rounds,
    source,
)

SEASON = "2023-24"
GOALS = {"GK": 6, "DEF": 6, "MID": 5, "FWD": 4}
CLEAN = {"GK": 4, "DEF": 4, "MID": 1, "FWD": 0}
GROUPS = {
    "minutes": ["xm", "start", "sixty"],
    "fixture": ["attack", "against"],
    "form": ["form", "form_per_value"],
    "expected": [k for k in FEATURE_COLUMNS if k.startswith(("expected_", "xg", "xa"))],
    "availability": ["fitness"],
    "market": ["ownership", "activity"],
}
FEATURES = list(
    dict.fromkeys(
        FEATURE_COLUMNS
        + functools.reduce(operator.iadd, GROUPS.values(), [])
        + ["games", "home"]
    )
)


def schedule(f, week, mode):
    past = f[f.event < week]
    games = f[f.event == week]
    if games.empty or games.started.any() or not past.finished.all():
        raise ValueError("Invalid snapshot window")
    sides = []
    for a, b in [("h", "a"), ("a", "h")]:
        sides.append(
            pd.DataFrame(
                {
                    "club": past[f"team_{a}"],
                    "scored": past[f"team_{a}_score"],
                    "allowed": past[f"team_{b}_score"],
                }
            )
        )
    history = pd.concat(sides)
    rates = (history.groupby("club")[["scored", "allowed"]].sum() + 7.5).div(
        history.groupby("club").size() + 5, axis=0
    )
    rows = []
    for g in games.itertuples():
        for club, opp, home, fdr in [
            (g.team_h, g.team_a, 1, g.team_h_difficulty),
            (g.team_a, g.team_h, 0, g.team_a_difficulty),
        ]:
            venue = 1.1 if home else 0.9
            attack, against = venue, 1.5 / venue
            if mode == "dynamic":
                attack *= rates.loc[opp, "allowed"] / 1.5
                against *= rates.loc[opp, "scored"] * rates.loc[club, "allowed"] / 2.25
            elif mode == "fdr":
                attack *= 1 + 0.15 * (3 - fdr)
                against *= 1 + 0.15 * (fdr - 3)
            elif mode != "venue":
                raise ValueError(mode)
            rows.append(
                {
                    "club": club,
                    "fixture": g.id,
                    "home": home,
                    "attack": attack,
                    "against": against,
                }
            )
    return pd.DataFrame(rows)


def components(x, keeper_goals=6):
    # Per-fixture, conditional exposure approximated by mean minutes when playing.
    play = x.play * x.fitness
    sixty = x.sixty * x.fitness
    exposure = x.xm * x.fitness / 90
    conditional = x.xm / x.play.replace(0, 1) / 90
    factor = exposure / (x.minutes / 90 + 2)
    defensive = x.position.isin(["GK", "DEF"])
    lam = x.against * conditional
    # E[floor(N/2)] = (E[N] - P(N odd))/2
    conceded = (lam - (1 - np.exp(-2 * lam)) / 2) / 2
    saves = conditional * x.saves / (x.minutes / 90 + 2)
    return pd.DataFrame(
        {
            "appearance": play + sixty,
            "goals": x.position.map({**GOALS, "GK": keeper_goals})
            * factor
            * x.attack
            * (x.expected_goals + x.goals_scored)
            / 2,
            "assists": 3 * factor * x.attack * (x.expected_assists + x.assists) / 2,
            "clean": x.position.map(CLEAN) * sixty * np.exp(-x.against),
            "conceded": -defensive.astype(float) * play * conceded,
            "saves": play
            * (x.position == "GK")
            * sum(poisson.sf(k - 1, saves) for k in range(3, 61, 3)),
            "bonus": factor * x.bonus,
            "cards": -factor * (x.yellow_cards + 3 * x.red_cards),
            "penalties": factor * (5 * x.penalties_saved - 2 * x.penalties_missed),
            "own": -2 * factor * x.own_goals,
            "defensive_contributions": 0.0,  # No such points in 2023-24.
        }
    )


def build(raw, week, folder, mode="dynamic", *, hashes=HASHES, keeper_goals=6):
    if (
        hashlib.sha256(b"".join((folder / n).read_bytes() for n in FILES)).hexdigest()
        != hashes[week]
    ):
        raise ValueError("Snapshot changed")
    players = pd.read_csv(folder / "players_raw.csv").set_index("id")
    fixtures = pd.read_csv(folder / "fixtures.csv")
    slate = schedule(fixtures, week, mode)
    prior = raw[raw.GW < week].sort_values("kickoff_time").copy()
    if set(prior.fixture) != set(fixtures.loc[fixtures.event < week, "id"]):
        raise ValueError("History differs from snapshot")
    grouped = prior.groupby("element")
    base = players.loc[
        players.index.isin(grouped.GW.nunique().loc[lambda s: s >= 5].index)
    ].copy()
    base = base[grouped.minutes.sum().reindex(base.index) > 0]
    # Synthetic target row makes the production shifts include the last completed GW.
    data = rounds(prior)
    stub = pd.DataFrame(0, index=base.index, columns=data.columns)
    stub["gw"], stub["fpl_id"] = week, base.index
    stub["value"] = base.now_cost
    stub["team"] = base.team.map(pd.read_csv(folder / "teams.csv").set_index("id").name)
    stub["position"] = base.element_type.map(dict(enumerate(GOALS, 1)))
    prepared = prepare_training_features(pd.concat([data, stub], ignore_index=True))
    x = prepared[prepared.gw == week].set_index("fpl_id").drop(columns="target_points")
    x["club"] = base.team
    x["chance_missing"] = base.chance_of_playing_next_round.isna()
    x["fitness"] = base.chance_of_playing_next_round.fillna(100) / 100
    x["ownership"] = base.selected_by_percent
    x["activity"] = base.transfers_in_event - base.transfers_out_event
    for key in [
        "yellow_cards",
        "red_cards",
        "own_goals",
        "penalties_saved",
        "penalties_missed",
    ]:
        x[key] = grouped[key].sum()
    prior["sixty"] = (prior.minutes >= 60).astype(float)
    prior["play"] = (prior.minutes > 0).astype(float)
    weighted = (
        prior.groupby("element")[["minutes", "starts", "sixty", "play", "total_points"]]
        .ewm(halflife=3)
        .mean()
        .groupby(level=0)
        .last()
    )
    x[["xm", "start", "sixty", "play"]] = weighted[
        ["minutes", "starts", "sixty", "play"]
    ]
    x["weighted"] = (
        (weighted.total_points + 0.25) / (weighted.minutes + 9) * x.xm * x.fitness
    )
    per = x.reset_index().merge(slate, on="club").set_index("fpl_id")
    parts = components(per, keeper_goals).add_prefix("xp_").groupby(level=0).sum()
    x = x.join(parts).fillna(dict.fromkeys(parts.columns, 0))
    x["stat"] = x[parts.columns].sum(axis=1)
    x["games"] = x.club.map(slate.club.value_counts()).fillna(0)
    for k in ["home", "attack", "against"]:
        x[k] = per.groupby(level=0)[k].sum().reindex(x.index, fill_value=0)
    x["weighted"] *= x.games
    x["minutes_prediction"] = x.xm * x.games * x.fitness
    x["start_prediction"] = x.start * x.fitness
    return x, slate


def archive(season=SEASON):
    root = ROOT.parent
    raw = source(root, f"data/{season}/gws/merged_gw.csv", False)
    digest = hashlib.sha256(raw).hexdigest()
    if (
        digest
        != json.loads((root / "processed/audit.json").read_text())[season]["sha256"]
    ):
        raise ValueError("Archive changed")
    normalize(season, raw)
    return pd.read_csv(io.BytesIO(raw)).drop_duplicates(["fixture", "element"]), digest


def outcomes(raw, x, slate):
    target = raw[raw.GW == x.gw.iloc[0]]
    expected = x.reset_index().merge(slate, on="club")[["fpl_id", "fixture"]]
    observed = target[target.element.isin(x.index)]
    if set(map(tuple, expected.values)) != set(
        map(tuple, observed[["element", "fixture"]].values)
    ):
        raise ValueError("Unmatched fixtures")
    labels = observed.groupby("element")[["minutes", "starts", "total_points"]].sum()
    return x.join(labels.add_prefix("actual_").reindex(x.index, fill_value=0))


def fit(train, test):
    enc = LabelEncoder(), LabelEncoder()
    a = encode_categoricals(train.copy(), *enc, fit=True)
    b = encode_categoricals(test.copy(), *enc)
    if (
        a.gw.max() >= b.gw.min()
        or not np.isfinite(pd.concat([a, b])[FEATURES]).all().all()
    ):
        raise ValueError("Invalid training panel")
    timings = {}
    for key in ["forest", "core", "histogram", *GROUPS]:
        model = (
            RandomForestRegressor(n_estimators=100, random_state=42, n_jobs=4)
            if key in ("forest", "core")
            else HistGradientBoostingRegressor(
                max_iter=100, random_state=42, early_stopping=False
            )
        )
        cols = (
            FEATURE_COLUMNS
            if key == "core"
            else [c for c in FEATURES if c not in GROUPS.get(key, [])]
        )
        start = time.perf_counter()
        model.fit(
            a[cols], a.actual_total_points, sample_weight=calculate_recency_weights(a)
        )
        fitted = time.perf_counter()
        name = "without_" + key if key in GROUPS else key
        test[name] = np.where(test.games == 0, 0, model.predict(b[cols]).round(8))
        timings[name] = [
            fitted - start,
            time.perf_counter() - fitted,
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        ]
    return timings


def squad(x):
    from scipy.optimize import Bounds, LinearConstraint, milp

    pos = pd.get_dummies(x.position)[list(GOALS)].T
    clubs = pd.get_dummies(x.club).T
    result = milp(
        -x.points_per_game.to_numpy(),
        integrality=1,
        bounds=Bounds(0, 1),
        constraints=[
            LinearConstraint(pos, [2, 5, 5, 3], [2, 5, 5, 3]),
            LinearConstraint(clubs, 0, 3),
            LinearConstraint(x.value, 0, 1000),
        ],
        options={"mip_rel_gap": 0},
    )
    if not result.success:
        raise ValueError(result.message)
    return x[result.x > 0.5]


def lineup(s, key):
    ranked = s.sort_values(key, ascending=False, kind="stable")

    def options():
        for d in range(3, 6):
            for m in range(2, 6):
                if 1 <= 10 - d - m <= 3:
                    yield pd.concat(
                        [
                            ranked[ranked.position == pos].head(n)
                            for pos, n in zip(GOALS, [1, d, m, 10 - d - m])
                        ]
                    )

    return max(options(), key=lambda z: z[key].sum())


def report(x, key, s):
    y = "actual_total_points"
    xi = lineup(s, key)
    best = lineup(s, y)
    top = x.nlargest(10, key)
    out = dict(
        **metrics(x[key] - x[y]),
        rank=x[key].corr(x[y], method="spearman"),
        top10=int(top[y].sum()),
        captain=int(xi.loc[xi[key].idxmax(), y]),
        xi=int(xi[y].sum()),
        bench_loss=int(best[y].sum() - xi[y].sum()),
    )
    for name, group in {
        "position": x.position,
        "price": x.value // 20,
        "games": x.games,
        "band": np.floor(x[key]),
        "inactive": x.actual_minutes == 0,
    }.items():
        out[name] = {
            str(i): dict(
                n=len(g),
                prediction=g[key].mean(),
                actual=g[y].mean(),
                **metrics(g[key] - g[y]),
            )
            for i, g in x.groupby(group)
        }
    return out


def poisson_check(raw, slate):
    scores = raw.drop_duplicates("fixture").set_index("fixture")
    games = slate.join(scores[["team_h_score", "team_a_score"]], on="fixture")
    actual = np.where(games.home, games.team_a_score, games.team_h_score)
    lam = games.against
    return {
        "n": len(games),
        "pearson_mean": (((actual - lam) ** 2) / lam).mean(),
        "predicted_clean": np.exp(-lam).mean(),
        "actual_clean": (actual == 0).mean(),
    }


def run(folder):
    folder.mkdir(parents=True, exist_ok=False)
    raw, digest = archive()
    history = []
    for week, rev in REVISIONS.items():
        start = time.perf_counter()
        x, slate = build(raw, week, ROOT / rev)
        info = {
            "week": week,
            "revision": rev,
            "archive": digest,
            "n": len(x),
            "features": FEATURES,
            "removed": GROUPS,
            "seed": 42,
            "trees": 100,
            "defaulted_chance": int(x.chance_missing.sum()),
            "missing": int(x.isna().sum().sum()),
            "build_seconds": time.perf_counter() - start,
        }
        if week >= 28:
            for mode in ["venue", "fdr"]:
                x[mode] = build(raw, week, ROOT / rev, mode)[0].stat
            train = pd.concat(history)
            info["train"] = len(train)
            info["timings"] = fit(train, x)
            chosen = squad(x).index
        x = outcomes(raw, x, slate)
        history.append(x)
        if week < 28:
            continue
        singles = x[x.games == 1]
        info["poisson"] = poisson_check(raw, slate)
        info["code"] = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [
                Path(__file__),
                Path(__file__).with_name("replay.py"),
                Path(__file__).resolve().parents[1] / "flask-api/features.py",
            ]
        }
        info["snapshots"] = {str(w): r for w, r in REVISIONS.items() if w <= week}
        info["zero_minutes"] = int((x.actual_minutes == 0).sum())
        info.update(
            minutes=metrics(x.minutes_prediction - x.actual_minutes),
            start_brier=(
                (singles.start_prediction - singles.actual_starts) ** 2
            ).mean(),
            single_n=len(singles),
        )
        info["models"] = {
            key: report(x, key, x.loc[chosen])
            for key in ["weighted", "stat", "venue", "fdr", *info["timings"]]
        }
        path = folder / f"{week}.csv"
        x.to_csv(path)
        info["hash"] = hashlib.sha256(path.read_bytes()).hexdigest()
        (folder / f"{week}.json").write_text(
            json.dumps(info, allow_nan=False, indent=2)
        )
        print(week, len(x), info["hash"], flush=True)


if __name__ == "__main__":
    import sys

    os.umask(0o077)
    run(Path(sys.argv[1]))
