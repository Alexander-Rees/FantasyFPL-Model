import json
from pathlib import Path

from predict_current import bootstrap_to_score_frame, predicted_points_updates

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bootstrap_static.json"


def test_score_frame_uses_fpl_id():
    with FIXTURE.open() as handle:
        bootstrap = json.load(handle)
    frame = bootstrap_to_score_frame(bootstrap, season="2026-27")
    assert list(frame["fpl_id"]) == [101, 201, 202]
    assert set(frame["season"]) == {"2026-27"}


def test_predicted_points_updates_keyed_by_fpl_id():
    with FIXTURE.open() as handle:
        frame = bootstrap_to_score_frame(json.load(handle), season="2026-27")
    frame["predicted_points"] = [9.5, 3.0, 11.0]
    updates = predicted_points_updates(frame, version="2026-27-v1")
    by_id = {fpl_id: pred for pred, _version, fpl_id in updates}
    assert set(by_id) == {101, 201, 202}
    assert all(version == "2026-27-v1" for _pred, version, _fpl_id in updates)
    # minutes >= 90 and chance 100 → predictions kept
    assert by_id[101] == 9.5
    assert by_id[202] == 11.0


def test_prediction_write_requires_credentials(monkeypatch):
    import pytest
    from predict_current import write_predictions

    monkeypatch.delenv("DB_PASSWORD", raising=False)
    with pytest.raises(ValueError, match="DB_PASSWORD"):
        write_predictions([(3.5, "test", 101)])


def test_prediction_write_rolls_back_incomplete_or_stale_roster(monkeypatch):
    from unittest.mock import MagicMock
    import pytest
    from predict_current import write_predictions
    from fpl_season import CURRENT_SEASON

    monkeypatch.setenv("DB_PASSWORD", "test-token")
    connect = MagicMock()
    monkeypatch.setattr("predict_current.psycopg2.connect", connect)
    conn = connect.return_value
    cursor = conn.cursor.return_value.__enter__.return_value
    for count, ids in [(0, []), (1, [(101,), (202,)])]:
        cursor.rowcount = count
        cursor.fetchall.return_value = ids
        with pytest.raises(RuntimeError, match="roster mismatch"):
            write_predictions([(3.5, "test", 101)])
        assert conn.__exit__.call_args.args[0] is RuntimeError
        assert cursor.executemany.call_args.args[1] == [(3.5, "test", 101, CURRENT_SEASON)]


def test_scoring_rejects_legacy_model(tmp_path):
    import pytest
    from predict_current import load_model_bundle

    (tmp_path / "enhanced_feature_columns.json").write_text("[]")
    with pytest.raises(ValueError, match="unversioned"):
        load_model_bundle(tmp_path)
