import json
from pathlib import Path

import pandas as pd
import pytest

from features import prepare_training_features
from fpl_season import CURRENT_SEASON
from history_extract import extract_facts

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _facts():
    with (FIXTURES / "bootstrap_static.json").open() as handle:
        bootstrap = json.load(handle)
    summaries = {}
    for fpl_id in (101, 201, 202):
        with (FIXTURES / f"element_summary_{fpl_id}.json").open() as handle:
            summaries[fpl_id] = json.load(handle)
    return extract_facts(bootstrap, summaries_by_id=summaries, season=CURRENT_SEASON)


def test_history_facts_keyed_by_fpl_id_and_gw():
    rows = _facts()
    assert {row["fpl_id"] for row in rows} == {101, 201, 202}
    assert all(row["season"] == CURRENT_SEASON for row in rows)
    assert {(row["fpl_id"], row["gw"]) for row in rows if row["fpl_id"] == 101} == {
        (101, 1),
        (101, 2),
        (101, 3),
    }


def test_features_group_by_fpl_id_not_name():
    """Two players named Smith must not leak stats into each other."""
    featured = prepare_training_features(pd.DataFrame(_facts()))
    smith_def = featured[featured["fpl_id"] == 201]
    smith_fwd = featured[featured["fpl_id"] == 202]
    assert not smith_def.empty and not smith_fwd.empty
    # After GW1, DEF Smith has 0 goals; FWD Smith has 1. Shifted cum goals at GW2/3 must stay separate.
    def_goals = set(smith_def["goals_scored"].tolist())
    fwd_goals = set(smith_fwd["goals_scored"].tolist())
    assert max(fwd_goals) > max(def_goals)


def test_prepare_features_requires_fpl_id():
    with pytest.raises(ValueError, match="fpl_id"):
        prepare_training_features(pd.DataFrame({"name": ["A"], "gw": [1], "total_points": [2]}))


def test_live_history_refresh_replaces_cached_summary(tmp_path):
    from unittest.mock import Mock
    from history_extract import fetch_element_summary, load_cached_summary, save_cached_summary

    save_cached_summary(tmp_path, 101, {"history": []})
    session = Mock()
    latest = {"history": [{"round": 1}]}
    session.get.return_value.json.return_value = latest
    assert fetch_element_summary(101, session, tmp_path, sleep_s=0) == latest
    assert load_cached_summary(tmp_path, 101) == latest
