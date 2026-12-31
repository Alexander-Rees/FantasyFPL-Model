import gzip
import json
from pathlib import Path

import pytest

from live_market import changes, fixtures, market


def recording():
    return json.loads(gzip.decompress((Path(__file__).parents[1] / "fixtures/market19.json.gz").read_bytes()))


def test_recorded_market():
    data, _ = recording()
    first = market(data)
    assert len(first["players"]) == 695
    assert first["players"][0]["signal"] == -6.9
    row = data["elements"][0]
    del row["price_change_percent"]
    assert market(data)["players"][0]["signal"] is None
    assert changes(first, market(data)) == []
    row["now_cost"] += 1
    assert changes(first, market(data)) == [dict(id=1, before=[62], after=[63])]
    row["now_cost"] = 0
    with pytest.raises(ValueError):
        market(data)


def test_postponement_and_reassignment():
    data, games = recording()
    first = fixtures(data, games)
    row = next(g for g in games if g["event"] == 19)
    row.update(event=None, kickoff_time=None)
    postponed = fixtures(data, games)
    assert changes(first, postponed)[0]["after"] == [None, None]
    row["event"] = 20
    revised = fixtures(data, games)
    assert len(changes(postponed, revised)) == 1
    assert changes(revised, revised) == []
    with pytest.raises(ValueError):
        fixtures(data, games[:-1])
