import gzip
import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import manual_refresh as manual
from features import CUMSUM_COLS
from gameweek_decision import utc


def test_history_requires_matching_checked_fixtures():
    game = {key: 0 for key in CUMSUM_COLS}
    game.update(element=1, fixture=10, round=1, transfers_in=0, transfers_out=0, value=45, total_points=0)
    data = {"elements": [{"id": 1, "element_type": 1, "team": 1}], "teams": [{"id": 1, "name": "City"}]}

    def extract(row):
        return manual.history(data, [{"id": 10, "event": 1}], 1, lambda _: {"history": [row]})

    assert extract(game)[0]["gw"] == 1
    for changes in ({"round": 2}, {"element": 2}, {"minutes": None}):
        with pytest.raises(ValueError):
            extract(dict(game, **changes))


def test_unchecked_history_stops_before_training(tmp_path, monkeypatch):
    with gzip.open(Path(__file__).parents[1] / "fixtures/gw18.json.gz") as recording:
        data, fixtures = json.load(recording)
    data["events"][16]["data_checked"] = False
    read = Mock(side_effect=AssertionError)
    monkeypatch.setattr(manual.requests, "Session", read)
    result = manual.train(json.dumps([data, fixtures]).encode(), utc("2026-12-29T14:00:00Z"), tmp_path)
    assert result["reason"] == "history_pending"
    read.assert_not_called()


def test_candidate_bound_to_run_and_commit():
    payload = json.dumps([json.dumps(dict(run_id="1", code_sha="abc", season="2026-27")), [], []]).encode()
    sha = hashlib.sha256(payload).hexdigest()
    with pytest.raises(ValueError, match="digest"):
        manual.load_candidate(payload + b" ", sha, "1", "abc")
    with pytest.raises(ValueError, match="Foreign"):
        manual.load_candidate(payload, sha, "2", "abc")


def test_dispatch_requires_protected_main_and_explicit_publication_sha(monkeypatch, tmp_path):
    monkeypatch.setattr("sys.argv", ["manual_refresh.py", "database"])
    for k, v in dict(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REF="refs/heads/main",
                     GITHUB_REF_PROTECTED="false", GITHUB_SHA="abc", RUNNER_TEMP=str(tmp_path),
                     MODE="publish").items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ValueError, match="Protected"):
        manual.main()
    monkeypatch.setenv("GITHUB_REF_PROTECTED", "true")
    monkeypatch.delenv("APPROVED_SHA", raising=False)
    with pytest.raises(ValueError, match="approval"):
        manual.main()
