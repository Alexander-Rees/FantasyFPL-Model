import gzip
import json
from pathlib import Path

import pandas as pd
import pytest

from gameweek_decision import bundle, utc
from ingest_core import map_bootstrap_players
from prediction_stage import stage, validate
from train_model import train_model, verified_history


@pytest.fixture(scope="module")
def prepared(tmp_path_factory):
    base = tmp_path_factory.mktemp("bundle")
    recording = gzip.decompress((Path(__file__).parents[1] / "fixtures/gw18.json.gz").read_bytes())
    data, _ = json.loads(recording)
    # Synthetic history for the recorded roster. Reconcile all minutes and points.
    rows = []
    for p, mapped in zip(data["elements"], map_bootstrap_players(data)):
        for gw in range(1, 18):
            row = {k: mapped[k] for k in ("season", "fpl_id", "team", "position", "value")}
            for field in ("minutes", "total_points"):
                n, remainder = divmod(p[field], 17)
                row[field] = n + int(gw <= remainder)
            rows.append(dict(row, gw=gw))
    df = pd.DataFrame(rows)
    facts = base / "history.csv"
    df.to_csv(facts, index=False)
    train_model(str(facts), str(base), n_estimators=3, bootstrap=data, cutoff=17)
    args = dict(observed=utc("2026-12-29T14:00:00Z"), base=str(base),
                expected_digest=bundle(str(base))["digest"], run_id="fixture", code_sha="a"*40)
    return recording, args, df


def test_reconciled_history(prepared):
    recording, _, df = prepared
    data, _ = json.loads(recording)
    for invalid in (df.iloc[1:], pd.concat([df, df]), df.assign(minutes=0)):
        with pytest.raises(ValueError):
            verified_history(invalid, data, 17)


def test_pinned_scoring(prepared):
    recording, args, _ = prepared
    with pytest.raises(ValueError, match="Unverified"):
        stage(recording, **dict(args, expected_digest="0"*64))
    first = stage(recording, **args)
    assert len(first.players) == 691
    assert {p.fpl_id for p in first.players} == set(range(1, 692))
    data = json.loads(recording)
    data[0]["elements"][0]["now_cost"] += 1
    second = stage(json.dumps(data).encode(), **args)
    assert json.loads(first.metadata)["release"] != json.loads(second.metadata)["release"]
    for field in [dict(points=float("nan")), dict(points=101), dict(value=0), dict(team="")]:
        with pytest.raises(ValueError):
            validate((first.players[0]._replace(**field), *first.players[1:]))
    with pytest.raises(ValueError):
        validate([p._replace(points=0) for p in first.players])
