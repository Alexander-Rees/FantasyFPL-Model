import json
from pathlib import Path

from ingest_core import map_bootstrap_players, upsert_tuple

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bootstrap_static.json"


def _bootstrap():
    with FIXTURE.open() as handle:
        return json.load(handle)


def test_ingest_maps_id_to_fpl_id_and_stamps_season():
    rows = map_bootstrap_players(_bootstrap(), season="2026-27")
    assert {row["fpl_id"] for row in rows} == {101, 201, 202}
    assert all(row["season"] == "2026-27" for row in rows)
    saka = next(row for row in rows if row["fpl_id"] == 101)
    assert saka["name"] == "Saka"
    assert saka["position"] == "MID"
    assert saka["team"] == "Arsenal"
    assert saka["value"] == 10.0


def test_same_web_name_keeps_distinct_fpl_ids():
    rows = map_bootstrap_players(_bootstrap(), season="2026-27")
    smiths = [row for row in rows if row["name"] == "Smith"]
    assert {row["fpl_id"] for row in smiths} == {201, 202}
    assert {row["position"] for row in smiths} == {"DEF", "FWD"}


def test_upsert_tuple_order_includes_season():
    row = map_bootstrap_players(_bootstrap(), season="2026-27")[0]
    tup = upsert_tuple(row)
    assert tup[3] == row["fpl_id"]
    assert tup[7] == "2026-27"
