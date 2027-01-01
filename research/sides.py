"""Audit historical fixture sides and sum recorded player xG locally."""
import hashlib
import io
import json
import os
from pathlib import Path

import pandas as pd

from history import SEASONS, normalize, source


def reconcile(players):
    """Match attacking sums to the other side's full-match xGC consensus."""
    keys = ["fixture", "was_home"]
    groups = players.groupby(keys)
    checks = players[players.minutes == 90].groupby(keys).expected_goals_conceded
    opposing = checks.agg(["size", "count", "min", "max"]).rename(index=lambda h: not h, level=1)
    report = groups.agg(starters=("starts", "sum"), player_sum=("expected_goals", "sum"))
    report["opponent_xgc"] = opposing["min"]
    report["gap"] = (report.player_sum - report.opponent_xgc).abs().round(6)
    # A two-decimal figure can be off by half a hundredth per player and
    # once more for the team figure. Cap the allowance at three hundredths.
    positive = players.expected_goals.gt(0).groupby([players[k] for k in keys]).sum()
    tolerance = ((positive + 1) * 0.005).clip(upper=0.03)
    consensus = (opposing["count"].ge(2) & opposing["count"].eq(opposing["size"])
                 & opposing["min"].eq(opposing["max"]) & opposing["min"].ge(0))
    report["status"] = "matched"
    report.loc[report.gap > tolerance, "status"] = "discrepancy"
    report.loc[~consensus.reindex(report.index, fill_value=False), "status"] = "no_consensus"
    report.loc[(groups.expected_goals.count() != groups.size()) |
               (groups.expected_goals.min() < 0), "status"] = "invalid_xg"
    report.loc[(report.starters != 11) | (groups.starts.count() != groups.size()),
               "status"] = "missing_starters"
    report["player_xg"] = report.player_sum.where(report.status == "matched")
    return report


def sides(raw):
    played = raw.dropna(subset=["team_h_score", "team_a_score"])
    players = played[played.position != "AM"].drop_duplicates(["element", "fixture"])
    groups = players.groupby(["fixture", "was_home"])
    if (groups[["team", "GW", "kickoff_time", "team_h_score", "team_a_score"]].nunique() != 1).any().any():
        raise ValueError("Conflicting fixture facts")
    result = groups.agg(team=("team", "first"), gw=("GW", "first"), kickoff=("kickoff_time", "first"),
                        goals_h=("team_h_score", "first"), goals_a=("team_a_score", "first"),
                        minutes=("minutes", "sum"))
    if len(result) != 760 or (result.groupby(level=0).team.nunique() != 2).any():
        raise ValueError("Incomplete fixture sides")
    for field in ("gw", "kickoff", "goals_h", "goals_a"):
        if (result.groupby(level=0)[field].nunique() != 1).any():
            raise ValueError("Sides disagree on fixture")
    return result.join(reconcile(players), validate="1:1")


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
        print(season, result.status.value_counts().to_dict(),
              "paired fixtures", int((result.groupby(level=0).player_xg.count() == 2).sum()))
        result.to_csv(out / f"checked-sides-{season}.csv")
