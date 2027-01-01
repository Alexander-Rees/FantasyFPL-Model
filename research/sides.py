"""Audit historical fixture sides and sum recorded player xG locally."""
import hashlib
import io
import json
import os
from pathlib import Path

import pandas as pd

from history import SEASONS, normalize, source


def sides(raw):
    played = raw.dropna(subset=["team_h_score", "team_a_score"])
    players = played[played.position != "AM"].drop_duplicates(["element", "fixture"])
    groups = players.groupby(["fixture", "was_home"])
    if (groups[["team", "GW", "kickoff_time", "team_h_score", "team_a_score"]].nunique() != 1).any().any():
        raise ValueError("Conflicting fixture facts")
    result = groups.agg(team=("team", "first"), gw=("GW", "first"), kickoff=("kickoff_time", "first"),
                        goals_h=("team_h_score", "first"), goals_a=("team_a_score", "first"),
                        minutes=("minutes", "sum"), player_xg=("expected_goals", "sum"))
    if len(result) != 760 or (result.groupby(level=0).team.nunique() != 2).any():
        raise ValueError("Incomplete fixture sides")
    result.loc[(result.minutes != 990) | (groups.expected_goals.count() != groups.size()), "player_xg"] = None
    return result


if __name__ == "__main__":
    os.umask(0o077)
    root = Path.home() / "FPL-Research"
    out = root / "processed"
    audit = json.loads((out / "audit.json").read_text())
    for season in SEASONS[-4:]:
        data = source(root, f"data/{season}/gws/merged_gw.csv", False)
        if hashlib.sha256(data).hexdigest() != audit[season]["sha256"]:
            raise ValueError("Archive changed")
        normalize(season, data)
        result = sides(pd.read_csv(io.BytesIO(data)))
        print(season, len(result), result.player_xg.count())
        result.to_csv(out / f"sides-{season}.csv")
