import json
from pathlib import Path

import pandas as pd
import pytest

from fpl_season import CURRENT_SEASON
from history_extract import extract_facts
from train_model import load_history, train_model

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _facts_csv(tmp_path):
    with (FIXTURES / "bootstrap_static.json").open() as handle:
        bootstrap = json.load(handle)
    summaries = {}
    for fpl_id in (101, 201, 202):
        with (FIXTURES / f"element_summary_{fpl_id}.json").open() as handle:
            summaries[fpl_id] = json.load(handle)
    rows = extract_facts(bootstrap, summaries_by_id=summaries, season=CURRENT_SEASON)
    path = tmp_path / "player_gw_facts.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def test_load_history_rejects_name_keyed_frame(tmp_path):
    path = tmp_path / "bad.csv"
    pd.DataFrame({"name": ["A"], "gw": [1], "total_points": [2]}).to_csv(path, index=False)
    with pytest.raises(ValueError, match="fpl_id"):
        load_history(str(path))


def test_train_writes_versioned_metrics(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_VERSION", "test-v1")
    facts = _facts_csv(tmp_path)
    metrics = train_model(history_path=str(facts), output_base=str(tmp_path / "models"), n_estimators=8)
    assert metrics["identity"] == "season+fpl_id"
    assert metrics["rows"] > 0
    version_dir = tmp_path / "models" / "test-v1"
    assert (version_dir / "metrics.json").is_file()
    assert (version_dir / "enhanced_feature_columns.json").is_file()
    assert (version_dir / "enhanced_random_forest_model.joblib").is_file()


def test_training_rejects_mixed_seasons(tmp_path):
    path = tmp_path / "mixed.csv"
    pd.DataFrame({"fpl_id": [1, 1], "season": ["2025-26", "2026-27"]}).to_csv(path, index=False)
    with pytest.raises(ValueError, match="season"):
        load_history(path)
