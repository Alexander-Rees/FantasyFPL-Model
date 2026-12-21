import json
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
from gameweek_jobs import DIGEST, PENDING, poll_interval_minutes, poll_once, state_digest, work_once


class MemoryStore(dict):
    def lock(self, *args, **kwargs):
        return nullcontext()

    def pipeline(self, **kwargs):
        return nullcontext(self)

    set = dict.__setitem__
    delete = dict.__delitem__

    def execute(self):
        pass


@pytest.fixture
def snapshot():
    data = json.loads((Path(__file__).parents[1] / "fixtures/bootstrap_static.json").read_text())
    data["events"] = [{"id": 7, "deadline_time": "2026-10-15T15:00:00Z", "is_next": True}]
    return data


def test_deadline_window(snapshot):
    assert poll_interval_minutes(snapshot, datetime(2026, 10, 15, 10, tzinfo=timezone.utc)) == 5
    assert poll_interval_minutes(snapshot, datetime(2026, 10, 15, 16, tzinfo=timezone.utc)) == 30


def test_duplicate_polls_and_retry(snapshot):
    redis = MemoryStore()
    assert poll_once(redis, lambda: snapshot)
    snapshot["elements"].reverse()
    assert not poll_once(redis, lambda: snapshot)
    with pytest.raises(RuntimeError):
        work_once(redis, Mock(side_effect=RuntimeError("offline")))
    assert PENDING in redis
    handler = Mock()
    assert work_once(redis, handler)
    assert handler.call_args.args[1] == state_digest(snapshot)
    assert not work_once(redis, handler)
    handler.assert_called_once()
    with pytest.raises(ValueError):
        poll_once(redis, lambda: {**snapshot, "elements": []})
    assert redis[DIGEST] == state_digest(snapshot)


def test_change_during_refresh_is_preserved(snapshot):
    redis = MemoryStore()
    assert poll_once(redis, lambda: snapshot)

    def tick(data, digest):
        snapshot["elements"][0]["now_cost"] += 1
        assert poll_once(redis, lambda: snapshot)

    assert work_once(redis, tick)
    handler = Mock()
    assert work_once(redis, handler)
    handler.assert_called_once_with(snapshot, state_digest(snapshot))


def test_ingest_before_score_with_fresh_version(snapshot, monkeypatch):
    import gameweek_jobs
    calls = Mock()
    monkeypatch.setattr("scripts.ingest_elo_and_fpl.update_database", calls.ingest)
    monkeypatch.setattr("predict_current.predict", calls.score)
    gameweek_jobs.refresh(snapshot, state_digest(snapshot))
    assert [c[0] for c in calls.mock_calls] == ["ingest", "score"]
    calls.score.assert_called_once_with(bootstrap=snapshot, prediction_version=state_digest(snapshot))


def test_scheduler_retries_unchanged_snapshot_and_skips_completed_work(snapshot):
    from gameweek_jobs import scheduled_tick

    redis = MemoryStore()
    handler = Mock(side_effect=[RuntimeError("unavailable"), None])
    with pytest.raises(RuntimeError):
        scheduled_tick(redis, lambda: snapshot, handler)
    assert scheduled_tick(redis, lambda: snapshot, handler) in (5, 30)
    scheduled_tick(redis, lambda: snapshot, handler)
    assert handler.call_count == 2
    assert PENDING not in redis


def test_scheduler_preserves_digest_on_fetch_failure(snapshot):
    from gameweek_jobs import scheduled_tick

    redis = MemoryStore()
    poll_once(redis, lambda: snapshot)
    before = redis.copy()
    with pytest.raises(TimeoutError):
        scheduled_tick(redis, Mock(side_effect=TimeoutError), Mock())
    assert redis == before
