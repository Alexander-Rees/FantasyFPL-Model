"""Bounded FPL squad solver. Python standard library plus the CBC executable.

One JSON request line on stdin, one JSON response on stdout, player IDs only.
The caller keeps stdin open. EOF means the caller died and SIGTERM means it
cancelled. Either way the solver kills CBC, reaps it and exits.

The rules follow flask-api/optimize_core.py, which stays the reference in tests.
Differences are deliberate and listed in backend/OPTIMIZATION_HANDOFF.md.
"""

import json
import math
import os
import select
import signal
import subprocess
import sys
import time

SQUAD = {"GK": 2, "DEF": 5, "MID": 5, "FWD": 3}
XI_LIMITS = {"GK": (1, 1), "DEF": (3, 5), "MID": (2, 5), "FWD": (1, 3)}
FORMATIONS = [f"{d}-{m}-{f}" for d in range(3, 6) for m in range(2, 6) for f in range(1, 4) if d + m + f == 10]
CLUB_LIMIT = 3
MODES = ("LINEUP", "TRANSFERS", "NEW_SQUAD")

# The starting XI and doubled captain decide the answer. The bench only separates
# near-equal squads, and a transfer must be worth more than noise.
BENCH_WEIGHT = 0.01
CAPTAIN_WEIGHT = 1
TRANSFER_COST = 0.05
CANCELLED = 3


class Rejected(Exception):
    """A safe, structured failure code."""


def number(value, integer=False):
    if isinstance(value, bool) or not isinstance(value, int if integer else (int, float)) or not math.isfinite(value):
        raise Rejected("INVALID_INPUT")
    return value


def read_request(data):
    if not isinstance(data, dict) or data.get("mode") not in MODES:
        raise Rejected("INVALID_INPUT")
    formation = data.get("formation", "AUTO")
    if formation != "AUTO" and formation not in FORMATIONS:
        raise Rejected("INVALID_INPUT")
    players = {}
    try:
        for row in data["players"]:
            player = {
                "id": number(row["id"], True), "position": row["position"], "club": row["club"],
                "price": number(row["price"], True), "points": number(row["points"]),
                "available": row.get("available", True),
            }
            if (player["position"] not in SQUAD or not isinstance(player["club"], str) or not player["club"]
                    or player["price"] < 0 or not isinstance(player["available"], bool) or player["id"] in players):
                raise Rejected("INVALID_INPUT")
            players[player["id"]] = player
        lists = {key: [number(i, True) for i in data.get(key) or []] for key in ("squad", "locked", "excluded")}
    except (KeyError, TypeError):
        raise Rejected("INVALID_INPUT") from None
    if any(len(set(ids)) != len(ids) or not set(ids) <= players.keys() for ids in lists.values()):
        raise Rejected("INVALID_INPUT")
    squad = lists["squad"]
    if data["mode"] != "NEW_SQUAD" or squad:
        if any(sum(players[i]["position"] == role for i in squad) != count for role, count in SQUAD.items()):
            raise Rejected("INVALID_INPUT")
    return {**lists, "mode": data["mode"], "formation": formation, "players": players,
            "budget": None if data["mode"] == "LINEUP" else number(data.get("budget"), True),
            "max_transfers": number(data.get("maxTransfers"), True) if data["mode"] == "TRANSFERS" else None,
            "time_limit": min(300, max(1, number(data.get("timeLimitSeconds", 100), True)))}


def ranked(players):
    """Best first. Equal predictions fall back to the lower ID so repeats agree."""
    return sorted(players, key=lambda p: (-p["points"], p["id"]))


def lineup(squad, formation="AUTO", benched=()):
    """The best legal XI, captain and bench for a fixed 15. Exact, no solver needed."""
    roles = {role: ranked(p for p in squad if p["position"] == role) for role in SQUAD}
    usable = {role: [p for p in roles[role] if p["available"] and p["id"] not in benched] for role in SQUAD}
    best = None
    for shape in FORMATIONS if formation == "AUTO" else [formation]:
        counts = dict(zip(("GK", "DEF", "MID", "FWD"), [1, *map(int, shape.split("-"))]))
        if any(len(usable[role]) < count for role, count in counts.items()):
            continue
        xi = [p for role, count in counts.items() for p in usable[role][:count]]
        points = sum(p["points"] for p in xi)
        if best is None or points > best[0] + 1e-9:
            best = (points, shape, xi)
    if best is None:
        return None
    _, shape, xi = best
    chosen = {p["id"] for p in xi}
    rest = [p for p in squad if p["id"] not in chosen]
    # FPL reserves the first bench slot for the spare goalkeeper.
    bench = [p for p in rest if p["position"] == "GK"] + ranked(p for p in rest if p["position"] != "GK")
    leaders = ranked(xi)
    return {"formation": shape, "xi": xi, "bench": bench, "captain": leaders[0], "vice": leaders[1]}


def value(result):
    return (sum(p["points"] for p in result["xi"]) + CAPTAIN_WEIGHT * result["captain"]["points"]
            + BENCH_WEIGHT * sum(p["points"] for p in result["bench"]))


def candidates(request):
    """Drop players who cannot appear, or who some free equal-or-better player can always replace."""
    players, owned = request["players"], set(request["squad"]) if request["mode"] == "TRANSFERS" else set()
    excluded, locked = set(request["excluded"]), set(request["locked"])
    if excluded & locked:
        raise Rejected("INFEASIBLE")
    held = {}
    for i in owned:
        held[players[i]["club"]] = held.get(players[i]["club"], 0) + 1
    pool = []
    for p in players.values():
        if p["id"] in excluded:
            continue
        # FPL lets a manager keep an over-limit club but never add to it.
        if p["id"] not in owned and (not p["available"] or held.get(p["club"], 0) > CLUB_LIMIT):
            if p["id"] in locked:
                raise Rejected("INFEASIBLE")
            continue
        pool.append(p)
    kept = []
    for role, slots in SQUAD.items():
        group = sorted((p for p in pool if p["position"] == role), key=lambda p: (-p["points"], p["price"], p["id"]))
        for index, p in enumerate(group):
            if p["id"] not in owned and p["id"] not in locked:
                better = {}
                for q in group[:index]:
                    if q["price"] <= p["price"] and q["available"]:
                        better[q["club"]] = better.get(q["club"], 0) + 1
                # Fourteen other picks can fill at most four clubs and use slots-1 of this role.
                # Three betters from the same club also suffice, since only two can be picked with p.
                spare = sum(sorted(better.values(), reverse=True)[4:])
                if better.get(p["club"], 0) >= CLUB_LIMIT or spare >= slots:
                    continue
            kept.append(p)
    return kept, held


def terms(pairs):
    lines, line = [], ""
    for weight, name in pairs:
        term = f" {'-' if weight < 0 else '+'} {abs(weight):.10g} {name}"
        if len(line) + len(term) > 400:
            lines.append(line)
            line = ""
        line += term
    return "\n".join(lines + [line])


def model(request, pool, held):
    """Binary squad and XI choices. The captain can stay continuous because one always wins."""
    owned = held and set(request["squad"])
    out = ["Minimize", " obj:" + terms([w for p in pool for w in (
        (-BENCH_WEIGHT * p["points"] + (0 if not owned or p["id"] in owned else TRANSFER_COST), f"s{p['id']}"),
        (-(1 - BENCH_WEIGHT) * p["points"], f"x{p['id']}"), (-CAPTAIN_WEIGHT * p["points"], f"c{p['id']}"))]), "Subject To"]

    def add(pairs, sign, bound):
        pairs = list(pairs)
        if pairs:
            out.append(f" r{len(out)}:{terms(pairs)} {sign} {bound:.10g}")
        elif (sign == "=" and bound) or (sign == ">=" and bound > 0) or (sign == "<=" and bound < 0):
            raise Rejected("INFEASIBLE")

    shape = None if request["formation"] == "AUTO" else [1, *map(int, request["formation"].split("-"))]
    for index, (role, count) in enumerate(SQUAD.items()):
        ids = [p["id"] for p in pool if p["position"] == role]
        add(((1, f"s{i}") for i in ids), "=", count)
        low, high = (shape[index],) * 2 if shape else XI_LIMITS[role]
        add(((1, f"x{i}") for i in ids), ">=", low)
        add(((1, f"x{i}") for i in ids), "<=", high)
    add(((1, f"x{p['id']}") for p in pool), "=", 11)
    add(((1, f"c{p['id']}") for p in pool), "=", 1)
    add(((p["price"], f"s{p['id']}") for p in pool), "<=", request["budget"])
    for club in sorted({p["club"] for p in pool}):
        add(((1, f"s{p['id']}") for p in pool if p["club"] == club), "<=", max(CLUB_LIMIT, held.get(club, 0)))
    if owned:
        add(((1, f"s{p['id']}") for p in pool if p["id"] in owned), ">=", 15 - request["max_transfers"])
    for p in pool:
        i = p["id"]
        add([(1, f"x{i}"), (-1, f"s{i}")], "<=", 0)
        add([(1, f"c{i}"), (-1, f"x{i}")], "<=", 0)
        if i in request["locked"]:
            add([(1, f"s{i}")], "=", 1)
        if not p["available"]:
            add([(1, f"x{i}")], "=", 0)
    out.append("Bounds")
    out.extend(f" 0 <= c{p['id']} <= 1" for p in pool)
    out.append("Binaries")
    out.extend(f" s{p['id']} x{p['id']}" for p in pool)
    out.append("End\n")
    return "\n".join(out)


def cbc(text, limit, watch):
    """Run CBC in the working directory supplied by the caller."""
    executable = os.environ.get("FPL_CBC", "/usr/bin/cbc")
    with open("model.lp", "w") as handle:
        handle.write(text)
    deadline = time.monotonic() + limit
    child = None
    # Hold SIGTERM until the child is known, or a badly timed cancellation would leave CBC running.
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    try:
        child = subprocess.Popen(
            [executable, "model.lp", "-ratioGap", "0", "-allowableGap", "0", "-sec", str(limit), "-timeMode", "elapsed",
             "-solve", "-solution", "model.sol"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
        while child.poll() is None:
            if watch is None:
                time.sleep(0.02)
            elif select.select([watch], [], [], 0.05)[0] and not os.read(watch, 4096):
                cancelled()
            if time.monotonic() > deadline + 5:
                raise Rejected("SOLVER_TIMEOUT")
    finally:
        if child:
            if child.poll() is None:
                child.kill()
            child.wait()
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
    if child.returncode != 0 or not os.path.exists("model.sol"):
        raise Rejected("SOLVER_FAILED")
    with open("model.sol") as handle:
        status, *rows = handle.read().splitlines()
    if status.startswith("Optimal"):
        return {int(name[1:]) for _, name, amount, *_ in (row.replace("**", " ").split() for row in rows)
                if name[0] == "s" and float(amount) > 0.5}
    if "nfeasible" in status:
        raise Rejected("INFEASIBLE")
    # Never pass off an incumbent as the best answer.
    raise Rejected("SOLVER_TIMEOUT" if status.startswith("Stopped") else "SOLVER_FAILED")


def solve(request, watch=None):
    players = request["players"]
    owned = [players[i] for i in request["squad"]]
    # What the saved squad could score with no transfers and any formation.
    baseline = lineup(owned) if owned else None
    transfers = []
    if request["mode"] == "LINEUP":
        best = lineup(owned, request["formation"], set(request["excluded"]))
        if best is None:
            raise Rejected("INFEASIBLE")
    else:
        pool, held = candidates(request)
        chosen = cbc(model(request, pool, held), request["time_limit"], watch)
        if len(chosen) != 15:
            raise Rejected("SOLVER_FAILED")
        best = lineup([players[i] for i in sorted(chosen)], request["formation"])
        if best is None:
            raise Rejected("SOLVER_FAILED")
        if request["mode"] == "TRANSFERS":
            for role in SQUAD:
                out = reversed(ranked(p for p in owned if p["position"] == role and p["id"] not in chosen))
                into = ranked(players[i] for i in chosen - set(request["squad"]) if players[i]["position"] == role)
                transfers += [{"out": a["id"], "in": b["id"]} for a, b in zip(out, into)]
    return {"status": "optimal", "formation": best["formation"],
            "startingXi": [p["id"] for p in best["xi"]], "bench": [p["id"] for p in best["bench"]],
            "captain": best["captain"]["id"], "viceCaptain": best["vice"]["id"], "transfers": transfers,
            "objective": round(value(best) - TRANSFER_COST * len(transfers), 6),
            "baseline": baseline and {"startingXi": [p["id"] for p in baseline["xi"]],
                                      "captain": baseline["captain"]["id"]}}


def cancelled(*_):
    raise SystemExit(CANCELLED)


def main():
    signal.signal(signal.SIGTERM, cancelled)
    try:
        os.nice(19)  # Health checks and polling share the CPU quota and should win.
    except OSError:
        pass
    fd = sys.stdin.fileno()
    data = b""
    while not data.endswith(b"\n"):
        chunk = os.read(fd, 65536)
        if not chunk:
            return CANCELLED
        data += chunk
    try:
        try:
            request = read_request(json.loads(data))
        except (ValueError, RecursionError):
            raise Rejected("INVALID_INPUT") from None
        answer = solve(request, fd)
    except Rejected as failure:
        answer = {"status": "rejected", "code": str(failure)}
    except OSError:
        answer = {"status": "rejected", "code": "SOLVER_FAILED"}
    print(json.dumps(answer, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
