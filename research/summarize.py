"""Publish aggregate JSON to stdout only after matching two local replay runs."""
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

from history import SEASONS
from replay import metrics


def summary(root, first, second):
    if first != second or [r["season"] for r in first] != SEASONS:
        raise ValueError("Missing or divergent seasons")
    for item in first:
        season = item["season"]
        path = root / f"walk-{season}.csv"
        if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("Replay has changed")
        rows = pd.read_csv(path)
        if (len(rows) != item["sample"] or rows.gw.nunique() != 8
                or rows.isna().any().any() or rows.duplicated(["gw", "fpl_id"]).any()):
            raise ValueError("Invalid sample")
        for model in ("mean", "form", "forest"):
            if metrics(rows[model] - rows.target_points) != item["models"][model]:
                raise ValueError("Metrics do not reconcile")
        public = {k: v for k, v in item.items() if k != "sha256"}
        if season >= "2022-23":
            sides = pd.read_csv(root / f"checked-sides-{season}.csv")
            if (len(sides) != 760 or sides.fixture.nunique() != 380
                    or sides.duplicated(["fixture", "was_home"]).any()
                    or not sides.player_xg.notna().equals(sides.status.eq("matched"))):
                raise ValueError("Invalid xG coverage")
            public["matched"] = int(sides.player_xg.count())
            public["paired"] = int(sides.groupby("fixture").player_xg.count().eq(2).sum())
        yield public


if __name__ == "__main__":
    reports = [[json.loads(line) for line in Path(p).read_text().splitlines()] for p in sys.argv[1:]]
    print(json.dumps(list(summary(Path.home() / "FPL-Research" / "processed", *reports)), indent=2))
