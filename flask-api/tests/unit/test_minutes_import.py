import json
import sqlite3
from datetime import timedelta
from io import StringIO

import pytest

from minutes_import import ingest, report, utc

NOW = utc("2026-12-31T12:00:00Z")
SEASON = "2026-27"
ROSTER = dict(season=SEASON, players=[dict(id=11, team=1), dict(id=12, team=2)])
CALENDAR = dict(season=SEASON, deadlines=[(NOW + timedelta(days=i-17)).isoformat() for i in range(38)],
                games=[dict(id=91, week=19, home=1, away=2), dict(id=92, week=19, home=3, away=1),
                       dict(id=93, week=20, home=2, away=1)])


@pytest.fixture
def db():
    conn = sqlite3.connect(':memory:')
    yield conn
    conn.close()


def load(db, rows, time=NOW, first=19, published=None):
    stream = StringIO("fpl_id,gameweek,fixture_id,minutes\n" + rows)
    return ingest(db, "sample", first, stream, ROSTER, CALENDAR, time, published)


def test_doubles_replay_and_unknowns(db):
    data = "11,19,91,67.5\n11,19,92,0\n12,19,,90\n99,19,,20\n11,20,,45"
    for _ in range(2):
        assert load(db, data) == [99]
    assert db.total_changes == 2
    rows = report(db, "sample", SEASON, 19, NOW)
    assert [(r["horizon"], r["players"]) for r in rows] == [(1, 2), (2, 1)]
    values = json.loads(db.execute("SELECT payload FROM minutes WHERE week=19").fetchone()[0])
    assert values == {"11": {"91": 67.5, "92": 0}, "12": {"week": 90}}
    assert all(r["stale"] for r in report(db, "sample", SEASON, 19, NOW + timedelta(days=2)))


def test_freeze_and_revision_order(db):
    load(db, "11,19,,135\n11,20,,45", published=NOW)
    load(db, "11,19,,25", NOW + timedelta(hours=1), published=NOW - timedelta(hours=1))
    after = NOW + timedelta(days=1)
    with pytest.raises(ValueError):
        load(db, "11,19,,20", after)
    load(db, "11,20,,36", after, first=20)
    rows = db.execute("SELECT payload FROM minutes ORDER BY first,week")
    assert [json.loads(row[0])["11"]["week"] for row in rows] == [135, 45, 36]


@pytest.mark.parametrize("bad", ["11,19,91,91", "12,19,,91", "11,19,,181", "11,19,,NaN", "11,19,93,15",
                                 "11,19,,30\n11,19,,50", "11,19,,45\n11,19,91,45", "11,25,,30", "11,19,,"])
def test_invalid_file_is_atomic(db, bad):
    load(db, "12,19,,30")
    with pytest.raises(ValueError):
        load(db, "12,19,,50\n" + bad)
    assert db.total_changes == 1
