"""Deterministic synthetic players for tests and benchmarks. No real FPL data."""

import json
import random
import sys

PRICES = {"GK": (40, 60), "DEF": (38, 75), "MID": (43, 140), "FWD": (43, 150)}
SHARE = {"GK": 0.11, "DEF": 0.33, "MID": 0.42, "FWD": 0.14}
SQUAD = {"GK": 2, "DEF": 5, "MID": 5, "FWD": 3}


def pool(size=700, seed=1, ties=False):
    """Prices skew cheap and predictions follow price with noise. Many fringe players score 0."""
    rng = random.Random(seed)
    roles = [role for role, share in SHARE.items() for _ in range(round(size * share))]
    roles = (roles + ["MID"] * size)[:size]
    players = []
    for index, role in enumerate(roles):
        low, high = PRICES[role]
        price = low + round((high - low) * rng.random() ** 3)
        points = 0 if rng.random() < 0.35 else max(0, rng.gauss(1.4 + 5 * (price - low) / (high - low), 1.1))
        players.append({"id": index + 1, "position": role, "club": f"Club {index % 20 + 1}", "price": price,
                        "points": round(points) if ties else round(points, 4)})
    return players


def squad(players, seed=1, budget=1000):
    """A legal, ordinary squad under budget: mid-priced picks, at most three per club."""
    rng = random.Random(seed * 7919)
    for _ in range(500):
        clubs, chosen = {}, []
        for role, count in SQUAD.items():
            options = [p for p in players if p["position"] == role]
            scoring = [p for p in options if p["points"] > 1.5]
            options = scoring if len(scoring) >= 3 * count else options
            rng.shuffle(options)
            for p in options:
                if count and clubs.get(p["club"], 0) < 3:
                    clubs[p["club"]] = clubs.get(p["club"], 0) + 1
                    chosen.append(p)
                    count -= 1
        if len(chosen) == 15 and sum(p["price"] for p in chosen) <= budget:
            return [p["id"] for p in chosen]
    raise ValueError("No legal squad in this pool")


def request(mode="TRANSFERS", size=700, seed=1, transfers=1, bank=15, budget=1000, ties=False, **extra):
    players = pool(size, seed, ties)
    owned = squad(players, seed)
    data = {"mode": mode, "formation": "AUTO", "players": players, "squad": owned, "locked": [], "excluded": []}
    if mode == "TRANSFERS":
        price = {p["id"]: p["price"] for p in players}
        data.update(maxTransfers=transfers, budget=bank + sum(price[i] for i in owned))
    if mode == "NEW_SQUAD":
        data.update(budget=budget)
    return {**data, **extra}


def sql(size=700, seed=1, version="fixture-v1", season="2026-27", team=10):
    """Rows for a disposable database. FPL IDs differ from local IDs, as they do in production."""
    players = pool(size, seed)
    rows = ",\n".join(
        f"({p['id']},'Player {p['id']}','{p['position']}','{p['club']}',{p['id'] + 5000},{p['price'] / 10},"
        f"{round(p['points'] * 12)},{round(p['points'])},{p['points']},'{season}','{version}')" for p in players)
    picks = ",".join(f"({team},{i})" for i in squad(players, seed))
    return f"""INSERT INTO player(id,name,position,team,fpl_id,value,total_points,weekly_points,predicted_points,season,
 predicted_points_version) VALUES
{rows};
INSERT INTO team_players(team_id,player_id) VALUES {picks};"""


if __name__ == "__main__":
    options = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    print(sql(**options) if sys.argv[1] == "sql" else json.dumps(request(**options)))
