"""Current-season public facts. No access to published optimizer inputs."""
import math

from fpl_season import CURRENT_SEASON
from gameweek_decision import calendar, ordered, require, roster, schedule, utc


def indicator(value):
    if value is None:
        return None
    require(type(value) in (str, float, int) and math.isfinite(float(value)))
    return float(value)


def player(row):
    projections = row.get("price_change_projections")
    if projections is not None:
        require(isinstance(projections, list))
        offsets = [p["offset"] for p in projections]
        require(all(type(i) is int and i >= 0 for i in offsets))
        require(len(offsets) == len(set(offsets)))
        projections = [dict(offset=p["offset"], percent=indicator(p.get("projected_percent")),
                            likelihood=indicator(p.get("likelihood"))) for p in projections]
    lock = row.get("price_change_locked_until")
    if lock is not None:
        utc(lock)
    calibrating = row.get("price_change_calibrating")
    require(calibrating is None or type(calibrating) is bool)
    require(type(row["code"]) is int and row["code"] > 0)
    require(type(row["cost_change_event"]) is int and type(row["cost_change_start"]) is int)
    require(min(row[k] for k in ("transfers_in", "transfers_out", "transfers_in_event",
                                 "transfers_out_event")) >= 0)
    return dict(id=row["id"], code=row["code"], name=row["web_name"] or row["second_name"],
                team=row["team"], price=row["now_cost"], change=row["cost_change_event"],
                seasonChange=row["cost_change_start"], ownership=float(row["selected_by_percent"]),
                transfersIn=row["transfers_in"], transfersOut=row["transfers_out"],
                weekIn=row["transfers_in_event"], weekOut=row["transfers_out_event"],
                status=row["status"], news=row["news"], chance=row["chance_of_playing_next_round"],
                signal=indicator(row.get("price_change_percent")),
                rate=indicator(row.get("price_change_hourly_rate")), projections=projections,
                lockedUntil=lock, calibrating=calibrating)


def market(data):
    roster(data)
    calendar(ordered(data["events"]), CURRENT_SEASON)
    players = [player(p) for p in ordered(data["elements"])]
    require(len({p["code"] for p in players}) == len(players))
    require(set(range(1, 696)) <= {p["id"] for p in players})
    return dict(season=CURRENT_SEASON, players=players,
                teams={str(t["id"]): t["short_name"] for t in ordered(data["teams"])})


def fixtures(data, matches):
    dates, *_ = calendar(ordered(data["events"]), CURRENT_SEASON)
    schedule(matches, None)
    games = []
    for m in ordered(matches):
        kickoff = m["kickoff_time"]
        if kickoff is not None:
            utc(kickoff)
        require(type(m["finished"]) is bool and type(m["started"]) in (bool, type(None)))
        games.append(dict(id=m["id"], home=m["team_h"], away=m["team_a"], week=m["event"],
                          kickoff=kickoff, finished=m["finished"], started=m["started"]))
    return dict(season=CURRENT_SEASON, deadlines=[d.isoformat() for d in dates], games=games)


def changes(previous, current):
    """Emit only price or assignment transitions between consecutive good polls."""
    require(previous["season"] == current["season"] == CURRENT_SEASON)
    prices = "players" in current
    key = "players" if prices else "games"
    identity = ("code",) if prices else ("home", "away")
    fields = ("price",) if prices else ("week", "kickoff")
    old = {p["id"]: p for p in previous[key]}
    result = []
    for row in current[key]:
        prior = old.pop(row["id"], None)
        if prior is None:
            require(prices)
            continue
        require(all(prior[k] == row[k] for k in identity))
        before, after = ([item[k] for k in fields] for item in (prior, row))
        if before != after:
            result.append(dict(id=row["id"], before=before, after=after))
    require(not old)
    return result
