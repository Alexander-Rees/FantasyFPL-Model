from datetime import timedelta

import pytest

from fixture_minutes import latest, normalize
from fixture_ratings import build, difficulty, rate, strength, ticker
from gameweek_decision import utc

NOW = utc("2027-01-01T10:00:00Z")
EVENT = dict(id=19, deadline_time="2027-01-01T18:30:00Z", data_checked=False)
DATA = dict(events=[EVENT], elements=[dict(id=10, team=1, element_type=1)])
GAME = dict(id=90, event=19, team_h=1, team_a=2, kickoff_time="2027-01-02T15:00:00Z", finished=False)
FEED = dict(produced_by="Sideline Quant", schema_version="1.0", licence={"name": "CC BY 4.0"},
            generated_at="2027-01-01T09:00:00Z", deadline=EVENT["deadline_time"],
            n_rows=1, n_players=1, gameweek=19,
            rows=[dict(player_id=10, was_home=True, gameweek=19, fixture_id=90, e_mins=0)])


def test_separate_double_and_outage():
    games = [GAME, dict(GAME, id=91)]
    feed = dict(FEED, n_rows=2, rows=FEED["rows"] + [dict(FEED["rows"][0], fixture_id=91, e_mins=87)])
    good = normalize(feed, DATA, games, NOW)
    assert good["values"] == {"10": {"90": 0, "91": 87}}
    for bad in (None, FEED, dict(feed, generated_at="2027-01-01T08:00:00Z"),
                dict(feed, rows=FEED["rows"] * 2), dict(feed, licence={})):
        assert latest(bad, DATA, games, NOW, good) == dict(good, status="stale")
    assert latest(feed, DATA, games, NOW + timedelta(days=1), good)["status"] == "stale"
    assert len(ticker(DATA, games, NOW)["ratings"]) == 2


@pytest.mark.parametrize("change", [dict(e_mins=-1), dict(e_mins=91), dict(e_mins=float("nan")),
                                    dict(player_id=1), dict(was_home=False), dict(fixture_id=2)])
def test_bad_minutes(change):
    with pytest.raises(ValueError):
        normalize(dict(FEED, rows=[dict(FEED["rows"][0], **change)]), DATA, [GAME], NOW)


def history():
    return [dict(GAME, id=i, event=i, kickoff_time=(NOW-timedelta(days=18-i)).isoformat(),
                 finished=True, team_h_score=i % 3 + 1, team_a_score=i % 2) for i in range(1, 13)]


def test_baseline_form_coverage_and_no_future_leakage():
    games = history()
    model = build(games, range(1, 19), NOW)
    later = dict(GAME, finished=True, team_h_score=9, team_a_score=8, event=13)
    assert model == build(games + [later], range(1, 20), NOW)
    assert strength([], True) == 1
    form = [0] * 5 + [2] * 5
    assert strength(form, True) > strength(form, False) > strength(form[::-1], True)
    assert model["basis"] == "goals"
    enriched = [dict(g, xg_h=1.5, xg_a=.9) for g in games]
    assert build(enriched, range(1, 19), NOW)["basis"] == "xG"
    assert build(enriched + games[:1], range(1, 19), NOW)["basis"] == "goals"


def test_venue_rest_opponent_and_absent_keeper():
    model = build(history(), range(1, 19), NOW)
    home = rate(model, GAME, True)
    away = rate(model, dict(GAME, team_h=2, team_a=1), False)
    assert home["scoring"] > away["scoring"]
    assert rate(model, dict(GAME, team_a=3), True)["scoring"] != home["scoring"]
    rested = rate(model, GAME, True, prior={1: NOW-timedelta(days=9), 2: NOW})
    assert rested["rest"] == .06 and rested["scoring"] > home["scoring"]
    keeper = dict(team=2, starts=12, element_type=1, status="i", chance_of_playing_next_round=0, web_name="GK")
    reserve = dict(keeper, starts=2, status="a", web_name="Reserve")
    depleted = build(history(), range(1, 19), NOW, [keeper, reserve])
    changed = rate(depleted, GAME, True)
    assert changed["missing"][0]["cover"] == "Reserve"
    assert home["scoring"] < changed["scoring"] <= home["scoring"] * 1.12
    assert changed["clean"] == home["clean"]
    assert rate(depleted, GAME, True, False) == home
    assert [difficulty(v) for v in (.6, .8, 1, 1.2, 1.4)] == list(range(1, 6))
