"""One-season chronological replay of the production forest on reconstructible data."""
import hashlib
import io
import json
import os
import sys
from pathlib import Path

import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.preprocessing import LabelEncoder

from history import source, normalize

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "flask-api"))
from features import (CUMSUM_COLS, FEATURE_COLUMNS, calculate_recency_weights,
                      encode_categoricals, prepare_training_features)


def rounds(raw):
    stats = CUMSUM_COLS + ["total_points"]
    frame = raw.dropna(subset=["team_h_score", "team_a_score"])
    frame = frame[frame.position != "AM"].drop_duplicates(["element", "fixture"])
    frame = frame.rename(columns={"element": "fpl_id", "GW": "gw"})
    frame["kick"] = pd.to_datetime(frame.kickoff_time, utc=True)
    windows = frame.groupby("gw").kick.agg(["min", "max"])
    if not (windows["max"].cummax().shift()[1:] + pd.Timedelta(hours=3) < windows["min"][1:]).all():
        raise ValueError("Overlapping round windows")
    if frame[stats].isna().any().any():
        raise ValueError("Incomplete statistics")
    data = frame.sort_values("kick").groupby(["fpl_id", "gw"], as_index=False).agg(
        {**dict.fromkeys(stats, "sum"), "team": "last", "position": "last", "value": "last"})
    # Never use a target row's market, team, news or ownership.
    keys = ["value", "team", "position"]
    data[keys] = data.groupby("fpl_id")[keys].shift()
    data.position = data.position.replace("GKP", "GK")
    data["mean"] = data.groupby("fpl_id").total_points.transform(lambda x: x.expanding(5).mean().shift())
    return data


def replay(data, first=31):
    prepared = prepare_training_features(data.copy()).merge(
        data[["fpl_id", "gw", "mean"]], on=["fpl_id", "gw"], validate="1:1")
    outputs = []
    for week in range(first, int(data.gw.max()) + 1):
        team, position = LabelEncoder(), LabelEncoder()
        train = encode_categoricals(prepared[prepared.gw < week].copy(), team, position, fit=True)
        test = encode_categoricals(prepared[(prepared.gw == week) & prepared["mean"].notna()].copy(),
                                   team, position)
        model = RandomForestRegressor(n_estimators=100, random_state=42, n_jobs=4)
        model.fit(train[FEATURE_COLUMNS], train.target_points, sample_weight=calculate_recency_weights(train))
        result = test[["gw", "fpl_id", "target_points", "form", "mean"]].copy()
        result["forest"] = model.predict(test[FEATURE_COLUMNS]).round(8)
        outputs.append(result)
    return pd.concat(outputs)


def metrics(errors):
    return dict(mae=round(float(errors.abs().mean()), 3),
                rmse=round(float((errors.pow(2).mean())**0.5), 3),
                bias=round(float(errors.mean()), 3))


if __name__ == "__main__":
    os.umask(0o077)
    root = Path.home() / "FPL-Research"
    out = root / "processed"
    audit = json.loads((out / "audit.json").read_text())
    for season in ["2024-25", "2025-26"]:
        raw = source(root, f"data/{season}/gws/merged_gw.csv", False)
        if hashlib.sha256(raw).hexdigest() != audit[season]["sha256"]:
            raise ValueError("Archive changed")
        normalize(season, raw)
        data = rounds(pd.read_csv(io.BytesIO(raw)))
        result = replay(data)
        result.to_csv(out / f"replay-{season}.csv", index=False)
        print(json.dumps(dict(season=season, sample=len(result), recorded=int((data.gw >= 31).sum()),
                              models={k: metrics(result[k] - result.target_points)
                                      for k in ("mean", "form", "forest")})), flush=True)
