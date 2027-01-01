"""Experimental, goal-based opponent ratings. Independent of published player points."""
from collections import defaultdict
from datetime import timedelta
from statistics import mean

from gameweek_decision import utc


def clamp(value, lower, upper):
    return min(upper, max(lower, value))


def difficulty(ratio):
    # Higher ratios mean more difficult opponents on both scales.
    return 1 + sum(ratio >= threshold for threshold in (.75, .92, 1.08, 1.25))


def strength(samples, blended):
    def shrunk(window):
        return (sum(window) + 4) / (len(window) + 4)
    if not blended:
        return shrunk(samples)
    return .5 * shrunk(samples) + .3 * shrunk(samples[-5:]) + .2 * shrunk(samples[-10:])


def availability(players, played):
    """Only confirmed absences among regular starters. Reserve starts proxy replacement depth."""
    effects = defaultdict(list)
    for player in players:
        team = player["team"]
        starts, role = player.get("starts", 0), player["element_type"]
        if (played[team] < 5 or starts < .6 * played[team] or player["status"] not in ("s", "i")
                or player["chance_of_playing_next_round"] != 0):
            continue
        reserves = [p for p in players if p["team"] == team and p["element_type"] == role
                    and p["status"] == "a" and p.get("starts", 0) < .6 * played[team]]
        cover = max(reserves, key=lambda p: p.get("starts", 0), default=None)
        gap = (starts - (cover or {}).get("starts", 0)) / played[team]
        side = "defence" if role <= 2 else "attack"
        effects[team].append(dict(side=side, name=player["web_name"],
                                  cover=cover["web_name"] if cover else None,
                                  impact=round(min(.08, .08 * gap), 3)))
    return effects


def build(matches, checked, cutoff, players=(), blended=True):
    history = sorted((m for m in matches if m["event"] in checked and m["finished"]
                      and m["kickoff_time"] and utc(m["kickoff_time"]) < cutoff
                      and all(type(m.get(k)) is int and m[k] >= 0 for k in ("team_h_score", "team_a_score"))),
                     key=lambda m: m["kickoff_time"])
    # Use xG only with complete team-level coverage over the training window.
    xg = bool(history) and all(all(type(m.get(k)) in (int, float) and 0 <= m[k] <= 20
                                for k in ("xg_h", "xg_a")) for m in history)
    def score(game, side):
        return game["xg_" + side] if xg else game["team_" + side + "_score"]

    rates = {s: (sum(score(m, s) for m in history) + 14) / (len(history) + 10) for s in "ha"}
    league = mean(rates.values())
    samples = defaultdict(list)
    last = {}
    for m in history:
        for side, other in (("h", "a"), ("a", "h")):
            team = m["team_" + side]
            samples[team].append((m["team_" + other], score(m, side) / rates[side],
                                  score(m, other) / rates[other]))
            last[team] = utc(m["kickoff_time"])
    raw = {team: [strength([r[i] for r in rows], False) for i in (1, 2)] for team, rows in samples.items()}
    strengths = {}
    for team, rows in samples.items():
        strengths[team] = [strength([row[i] / clamp(raw[row[0]][2-i], .7, 1.3) for row in rows], blended)
                           for i in (1, 2)]
    effects = availability(players, {team: len(samples[team]) for team in {p["team"] for p in players}})
    return dict(strengths=strengths, last=last, effects=effects, venue=rates["h"] / league,
                basis="xG" if xg else "goals", matches=len(history), league=league)


def rate(model, game, home, absences=True, prior=None):
    """Return the two difficulties from one club's perspective."""
    team, opponent = (game["team_h"], game["team_a"]) if home else (game["team_a"], game["team_h"])
    attack, conceded = model["strengths"].get(opponent, (1., 1.))
    venue = model["venue"] if home else 2 - model["venue"]
    rest = 0
    last = model["last"] if prior is None else prior
    if game["kickoff_time"] and team in last and opponent in last:
        kick = utc(game["kickoff_time"])
        def days(club):
            return clamp((kick - last[club]) / timedelta(days=1), 0, 7)
        rest = clamp(.02 * (days(team) - days(opponent)), -.06, .06)
    missing = model["effects"].get(opponent, []) if absences else []
    def penalty(side):
        return min(.12, sum(p["impact"] for p in missing if p["side"] == side))
    scoring = conceded * venue * (1 + rest) * (1 + penalty("defence"))
    against = attack * (2 - venue) * (1 - rest) * (1 - penalty("attack"))
    return dict(official=game.get("team_h_difficulty" if home else "team_a_difficulty"),
                attack=difficulty(1 / scoring), clean=difficulty(against),
                opponentAttack=round(attack, 2), opponentConcessions=round(conceded, 2),
                venue=round(venue, 3), rest=round(rest, 3), missing=missing,
                scoring=round(scoring, 3), against=round(against, 3))


def ticker(data, matches, now):
    events = data["events"]
    checked = {e["id"] for e in events if e["data_checked"] and utc(e["deadline_time"]) <= now}
    future = sorted(e["id"] for e in events if utc(e["deadline_time"]) > now)[:6]
    model = build(matches, checked, now, data["elements"])
    previous = model["last"].copy()
    ratings = {}
    for game in sorted(matches, key=lambda g: g["kickoff_time"] or "Z"):
        if game["event"] in future:
            ratings[str(game["id"])] = [rate(model, game, home, game["event"] == future[0], previous)
                                   for home in (True, False)]
        if game["kickoff_time"]:
            for key in ("team_h", "team_a"):
                previous[game[key]] = utc(game["kickoff_time"])
    return dict(matches=model["matches"], basis=model["basis"], ratings=ratings)
