"""Replay the last eight observed rounds per season with audited feature availability."""
import hashlib
import io
import json
import os
from pathlib import Path

import pandas as pd

from history import SEASONS, normalize, source
from replay import CUMSUM_COLS, metrics, replay, rounds

EXPECTED = [k for k in CUMSUM_COLS if k.startswith("expected_")]


def historical(frame, season):
    frame = frame.dropna(subset=["team_h_score", "team_a_score"]).copy()
    if season < "2020-21":
        # Recover club from the opposing roster, never a season-end roster.
        clubs = frame.groupby(["fixture", "was_home"]).opponent_team
        if not (clubs.nunique() == 1).all():
            raise ValueError("Ambiguous opponents")
        lookup = clubs.first().rename(index=lambda h: not h, level=1)
        frame["team"] = lookup.reindex(pd.MultiIndex.from_frame(frame[["fixture", "was_home"]])).to_numpy()
        if frame.team.isna().any() or (frame.team == frame.opponent_team).any():
            raise ValueError("Missing or identical opponent")
        frame["position"] = "UNK"
    # Early 2022-23 rounds contain team-wide placeholder zeros. Drop the
    # whole feature family rather than learning the reporting transition.
    if season <= "2022-23":
        frame[EXPECTED] = 0
    return rounds(frame)


def evaluate(root, season):
    out = root / "processed"
    audit = json.loads((out / "audit.json").read_text())
    raw = source(root, f"data/{season}/gws/merged_gw.csv", False)
    if hashlib.sha256(raw).hexdigest() != audit[season]["sha256"]:
        raise ValueError("Archive changed")
    normalize(season, raw)
    data = historical(pd.read_csv(io.BytesIO(raw), encoding="latin1" if season < "2020-21" else "utf8"), season)
    first = int(sorted(data.gw.unique())[-8])
    result = replay(data, first)
    if result.gw.nunique() != 8 or result.duplicated(["gw", "fpl_id"]).any():
        raise ValueError("Incomplete evaluation")
    path = out / f"walk-{season}.csv"
    result.to_csv(path, index=False)
    return dict(season=season, first=first, last=int(data.gw.max()), sample=len(result),
                recorded=int((data.gw >= first).sum()), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                position=season >= "2020-21", expected=season >= "2023-24",
                models={k: metrics(result[k] - result.target_points) for k in ("mean", "form", "forest")})


if __name__ == "__main__":
    os.umask(0o077)
    root = Path.home() / "FPL-Research"
    for season in SEASONS:
        print(json.dumps(evaluate(root, season)), flush=True)
