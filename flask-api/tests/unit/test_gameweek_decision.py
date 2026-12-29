import gzip
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import gameweek_decision as gw

RECORDING = Path(__file__).parents[1] / "fixtures/gw18.json.gz"
NOW = gw.utc("2026-12-29T14:00:00Z")
MODEL = dict(season="2026-27", version=gw.DEFAULT_MODEL_VERSION, cutoff=17, digest="a" * 64)


@pytest.fixture
def feed():
    with gzip.open(RECORDING) as recording:
        return json.load(recording)


def run(feed, model=MODEL, now=NOW, published=None):
    return gw.decide(*feed, now, "2026-27", model, published)


def test_recorded_release(feed, monkeypatch):
    first = run(feed)
    assert (first["action"], first["target"], first["cutoff"]) == ("refresh", 18, 17)
    assert first["players"] == 691 and first["fixtures"] == 10
    for rows in [*feed[0].values(), feed[1]]:
        rows.reverse()
    feed[0]["elements"][0]["photo"] = "ignore"
    assert run(feed, published=first["release"])["action"] == "skip"
    assert run(feed, published=first["source_hash"])["action"] == "refresh"
    changed = run(feed, dict(MODEL, digest="b" * 64))
    assert changed["source_hash"] == first["source_hash"]
    assert changed["release"] != first["release"]
    monkeypatch.setattr(gw, "FEATURE_VERSION", "new")
    assert run(feed)["release"] != first["release"]


@pytest.mark.parametrize("key", ["now_cost", "minutes", "event_points", "transfers_in_event",
                                 "expected_goals", "chance_of_playing_next_round"])
def test_scoring_changes(feed, key):
    before = run(feed)
    p = feed[0]["elements"][0]
    p[key] = 50 if p[key] != 50 else 25
    after = run(feed, published=before["release"])
    assert after["action"] == "refresh" and after["source_hash"] != before["source_hash"]


@pytest.mark.parametrize("section,key,value", [
    ("elements", "id", 2), ("elements", "team", 99), ("elements", "form", "nan"),
    ("teams", "name", ""), ("events", "finished", False), ("events", "is_next", True),
    ("events", "is_current", 0), ("events", "deadline_time", "2027-08-21T17:30:00Z"),
])
def test_bad_input(feed, section, key, value):
    feed[0][section].sort(key=lambda row: row["id"])
    feed[0][section][0][key] = value
    assert run(feed)["action"] == "invalid"


def test_rollover_and_missing_player(feed):
    assert gw.decide(*feed, NOW, "2027-28", MODEL)["action"] == "invalid"
    feed[0]["elements"].pop()
    assert run(feed)["action"] == "invalid"


def test_transition(feed):
    events = feed[0]["events"]
    before = run(feed, now=gw.utc("2026-12-29T17:59:59Z"))
    assert before["next_check"] == "2026-12-29T18:00:00+00:00"
    deadline = gw.utc(events[17]["deadline_time"])
    assert run(feed, now=deadline)["reason"] == "deadline_flags_pending"
    events[16]["is_current"] = False
    events[17].update(is_current=True, is_next=False)
    events[18]["is_next"] = True
    assert run(feed, now=deadline)["reason"] == "history_pending"
    events[17].update(finished=True, data_checked=True)
    assert run(feed, now=deadline)["reason"] == "stale_history"
    for event in events:
        event.update(is_current=False, is_next=False, finished=True, data_checked=True)
    assert run(feed, now=gw.utc("2027-06-01T00:00:00Z"))["reason"] == "season_complete"


@pytest.mark.parametrize("event,reason", [(None, "postponement"), (19, "blank_gameweek"),
                                          (18, "double_gameweek")])
def test_irregular_round(feed, event, reason):
    next(f for f in feed[1] if f["event"] == (19 if event == 18 else 18))["event"] = event
    assert run(feed)["reason"] == reason


def test_artifacts(feed, tmp_path):
    base = str(tmp_path)
    assert run(feed, gw.bundle(base))["reason"] == "model_missing"
    paths = gw.model_paths(base)
    Path(paths["dir"]).mkdir()
    Path(paths["metrics"]).write_text(json.dumps(MODEL))
    for key in ("model", "team_encoder", "position_encoder", "feature_columns"):
        Path(paths[key]).write_bytes(b"fixture")
    before = run(feed, gw.bundle(base))
    Path(paths["team_encoder"]).write_bytes(b"changed")
    assert run(feed, gw.bundle(base))["release"] != before["release"]
    assert run(feed, dict(MODEL, season="2025-26"))["action"] == "invalid"


def test_fetch_once(monkeypatch, feed):
    get = Mock()
    get.side_effect = [Mock(status_code=200, json=Mock(return_value=value)) for value in feed]
    monkeypatch.setattr(gw.requests.Session, "get", get)
    assert list(gw.fetch()) == feed
    assert get.call_count == 2
    assert all(call.kwargs["timeout"] == (4, 12) for call in get.call_args_list)


def test_fixture_and_team_identity(feed):
    before = run(feed)
    match = next(f for f in feed[1] if f["event"] == 18)
    match["kickoff_time"] = "2026-12-30T21:00:00Z"
    assert run(feed)["source_hash"] != before["source_hash"]
    feed[0]["teams"][0]["name"] = "Changed"
    assert run(feed)["release"] != before["release"]


def test_cli_redacts_source_error(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["gameweek_decision.py", "--live"])
    monkeypatch.setattr(gw, "fetch", Mock(side_effect=gw.requests.Timeout("private detail")))
    assert gw.main() == 2
    output = capsys.readouterr()
    assert "private detail" not in output.out + output.err
    assert json.loads(output.out)["action"] == "invalid"
