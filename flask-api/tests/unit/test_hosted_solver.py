"""Hosted solver checked against optimize_core, brute force and its process contract."""

import importlib.util
import itertools
import json
import os
import pathlib
import signal
import subprocess
import sys
import time

import pulp
import pytest

from optimize_core import FORMATION_MAP, SQUAD_LIMITS, optimize_squad

SOLVER = pathlib.Path(__file__).resolve().parents[3] / "backend" / "solver"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SOLVER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


solver, fixtures = load("fpl_solver"), load("fixtures")
CBC = os.environ.get("FPL_CBC") or pulp.PULP_CBC_CMD().path


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FPL_CBC", CBC)


def run(data):
    return solver.solve(solver.read_request(data))


def rejected(data):
    with pytest.raises(solver.Rejected) as failure:
        run(data)
    return str(failure.value)


def by_id(data):
    return {p["id"]: p for p in data["players"]}


def check(data, answer):
    """Rules rechecked from the raw request, independently of the solver's own code."""
    players = by_id(data)
    ids = answer["startingXi"] + answer["bench"]
    assert len(answer["startingXi"]) == 11 and len(set(ids)) == 15
    roles = [players[i]["position"] for i in ids]
    assert {role: roles.count(role) for role in SQUAD_LIMITS} == SQUAD_LIMITS
    xi = [players[i]["position"] for i in answer["startingXi"]]
    assert xi.count("GK") == 1
    assert answer["formation"] == "-".join(str(xi.count(role)) for role in ("DEF", "MID", "FWD"))
    assert 3 <= xi.count("DEF") <= 5 and 2 <= xi.count("MID") <= 5 and 1 <= xi.count("FWD") <= 3
    assert players[answer["bench"][0]]["position"] == "GK"
    points = [players[i]["points"] for i in answer["bench"][1:]]
    assert points == sorted(points, reverse=True)
    assert answer["captain"] != answer["viceCaptain"]
    top = sorted((players[i]["points"] for i in answer["startingXi"]), reverse=True)[:2]
    assert [players[answer["captain"]]["points"], players[answer["viceCaptain"]]["points"]] == top
    if data["mode"] != "LINEUP":
        assert sum(players[i]["price"] for i in ids) <= data["budget"]
        clubs = [players[i]["club"] for i in ids]
        assert max(clubs.count(club) for club in clubs) <= 3
    if data["mode"] == "TRANSFERS":
        assert len(answer["transfers"]) <= data["maxTransfers"]
        swapped = set(data["squad"]) - {t["out"] for t in answer["transfers"]} | {t["in"] for t in answer["transfers"]}
        assert swapped == set(ids)
        assert all(players[t["out"]]["position"] == players[t["in"]]["position"] for t in answer["transfers"])


def reference(data, formation):
    rows = [{**p, "team": p["club"], "value": p["price"] / 10, "predicted_points": p["points"]}
            for p in data["players"]]
    return optimize_squad(rows, budget=data["budget"] / 10, formation=formation,
                          locked_players=data["locked"], avoid_players=data["excluded"])


@pytest.mark.parametrize("seed", range(1, 6))
@pytest.mark.parametrize("formation", FORMATION_MAP)
def test_matches_reference_objective_and_never_scores_less(seed, formation, monkeypatch):
    data = fixtures.request("NEW_SQUAD", size=600 + 40 * seed, seed=seed, budget=800 + 50 * seed,
                            formation=formation, ties=seed == 3)
    old, players = reference(data, formation), by_id(data)
    assert old["status"] == "optimal"
    # The recommended objective counts the XI and captain, so it can only match or beat the reference.
    answer = run(data)
    check(data, answer)
    old_xi = [p["predicted_points"] for p in old["optimal_team"]]
    new_xi = [players[i]["points"] for i in answer["startingXi"]]
    bench_slack = solver.BENCH_WEIGHT * sum(p["predicted_points"] for p in old["bench"])
    assert sum(new_xi) + max(new_xi) >= sum(old_xi) + max(old_xi) - bench_slack - 1e-3
    # Under the reference objective, all 15 weighted equally, both reach the same optimum.
    monkeypatch.setattr(solver, "BENCH_WEIGHT", 1)
    monkeypatch.setattr(solver, "CAPTAIN_WEIGHT", 0)
    same = run(data)
    squad = same["startingXi"] + same["bench"]
    assert sum(players[i]["points"] for i in squad) == pytest.approx(
        sum(p["predicted_points"] for p in old["optimal_team"] + old["bench"]), abs=1e-3)


def test_same_squad_gives_the_reference_lineup():
    data = fixtures.request("LINEUP", seed=9)
    squad = [by_id(data)[i] for i in data["squad"]]
    for formation in FORMATION_MAP:
        rows = [{**p, "team": p["club"], "value": 0, "predicted_points": p["points"]} for p in squad]
        # A pool of exactly 15 forces the reference to pick this squad, leaving only its lineup rules.
        for index, row in enumerate(rows):
            row["team"] = f"Club {index}"
        old = optimize_squad(rows, formation=formation)
        answer = run({**data, "formation": formation})
        assert set(answer["startingXi"]) == {p["id"] for p in old["optimal_team"]}
        assert (answer["captain"], answer["viceCaptain"]) == (old["captain"]["id"], old["vice_captain"]["id"])


@pytest.mark.parametrize("seed", range(1, 7))
def test_single_transfer_matches_brute_force(seed):
    data = fixtures.request(size=700, seed=seed, transfers=1, bank=5 * seed, ties=seed == 4)
    players, owned = by_id(data), data["squad"]
    available = [{**p, "available": True} for p in data["players"]]
    index = {p["id"]: p for p in available}
    spent = sum(players[i]["price"] for i in owned)
    best = solver.value(solver.lineup([index[i] for i in owned]))
    for out in owned:
        rest = [i for i in owned if i != out]
        clubs = [players[i]["club"] for i in rest]
        for p in available:
            if (p["position"] == players[out]["position"] and p["id"] not in owned and clubs.count(p["club"]) < 3
                    and spent - players[out]["price"] + p["price"] <= data["budget"]):
                best = max(best, solver.value(solver.lineup([index[i] for i in rest] + [p])) - solver.TRANSFER_COST)
    answer = run(data)
    check(data, answer)
    assert answer["objective"] == pytest.approx(best, abs=1e-3)


def test_two_transfers_match_brute_force():
    data = fixtures.request(size=70, seed=2, transfers=2, bank=10)
    players = {p["id"]: {**p, "available": True} for p in data["players"]}
    owned, best = data["squad"], 0
    for count in range(3):
        for outs in itertools.combinations(owned, count):
            rest = [i for i in owned if i not in outs]
            need = sorted(players[i]["position"] for i in outs)
            for ins in itertools.combinations([i for i in players if i not in owned], count):
                squad = rest + list(ins)
                clubs = [players[i]["club"] for i in squad]
                if (sorted(players[i]["position"] for i in ins) == need and max(map(clubs.count, clubs)) <= 3
                        and sum(players[i]["price"] for i in squad) <= data["budget"]):
                    best = max(best, solver.value(solver.lineup([players[i] for i in squad]))
                               - count * solver.TRANSFER_COST)
    answer = run(data)
    check(data, answer)
    assert answer["objective"] == pytest.approx(best, abs=1e-3)


@pytest.mark.parametrize("seed", range(1, 9))
def test_candidate_pruning_never_changes_the_optimum(seed, monkeypatch):
    data = fixtures.request(["TRANSFERS", "NEW_SQUAD"][seed % 2], size=300, seed=seed, transfers=4,
                            budget=780 + 10 * seed, ties=seed > 5)
    pruned = run(data)
    monkeypatch.setattr(solver, "candidates", lambda r: (list(r["players"].values()), {
        club: [r["players"][i]["club"] for i in r["squad"]].count(club)
        for club in {r["players"][i]["club"] for i in r["squad"]}} if r["mode"] == "TRANSFERS" else {}))
    assert pruned["objective"] == pytest.approx(run(data)["objective"], abs=1e-3)


def test_every_legal_formation_and_only_those():
    assert solver.FORMATIONS == ["3-4-3", "3-5-2", "4-3-3", "4-4-2", "4-5-1", "5-2-3", "5-3-2", "5-4-1"]
    for mode in ("LINEUP", "TRANSFERS"):
        data = fixtures.request(mode, seed=3)
        scores = []
        for formation in solver.FORMATIONS:
            answer = run({**data, "formation": formation})
            assert answer["formation"] == formation
            check(data, answer)
            scores.append(answer["objective"])
        assert run(data)["objective"] == pytest.approx(max(scores), abs=1e-3)
    assert rejected({**data, "formation": "2-5-3"}) == "INVALID_INPUT"


def test_ties_are_repeatable():
    data = fixtures.request("NEW_SQUAD", seed=11, ties=True)
    assert run(data) == run(data)
    flat = fixtures.request("LINEUP", seed=11)
    for p in flat["players"]:
        p["points"] = 2
    answer = run(flat)
    check(flat, answer)
    assert (answer["captain"], answer["viceCaptain"]) == tuple(sorted(answer["startingXi"])[:2])


def test_no_pointless_transfer():
    data = fixtures.request(seed=1, transfers=3)
    for p in data["players"]:
        p["points"] = 3 if p["id"] in data["squad"] else 3.001
    answer = run(data)
    assert answer["transfers"] == []
    assert answer["baseline"]["startingXi"] == answer["startingXi"]
    assert run({**data, "maxTransfers": 0})["transfers"] == []


def test_infeasible_requests():
    assert rejected(fixtures.request("NEW_SQUAD", budget=300)) == "INFEASIBLE"
    data = fixtures.request(seed=2, bank=0)
    assert rejected({**data, "excluded": data["squad"][:2]}) == "INFEASIBLE"
    assert rejected({**data, "locked": [data["squad"][0]], "excluded": [data["squad"][0]]}) == "INFEASIBLE"
    few_goalkeepers = [p for p in data["players"] if p["position"] != "GK" or p["id"] in data["squad"][:1]]
    assert rejected({**data, "mode": "NEW_SQUAD", "squad": [], "players": few_goalkeepers}) == "INFEASIBLE"


def test_exclusions_locks_and_availability():
    data = fixtures.request(seed=4, transfers=2, bank=30)
    star = run(data)["transfers"][0]["in"]
    answer = run({**data, "excluded": [star]})
    check(data, answer)
    assert star not in answer["startingXi"] + answer["bench"]
    worst = min(data["squad"], key=lambda i: by_id(data)[i]["points"])
    assert worst in (lambda a: a["startingXi"] + a["bench"])(run({**data, "locked": [worst]}))
    # Unavailable players are never bought or started, but owning one is still legal.
    held = run(data)["captain"]
    players = [{**p, "available": p["id"] not in (star, held)} for p in data["players"]]
    answer = run({**data, "players": players, "locked": [held] if held in data["squad"] else []})
    assert star not in answer["startingXi"] + answer["bench"] and held not in answer["startingXi"]
    keeper = next(i for i in data["squad"] if by_id(data)[i]["position"] == "GK")
    lineup = run({**data, "mode": "LINEUP", "excluded": [keeper]})
    assert lineup["bench"][0] == keeper


def test_over_limit_club_can_be_kept_but_not_extended():
    data = fixtures.request(seed=5, transfers=1, bank=100)
    for i in data["squad"][:4]:
        by_id(data)[i]["club"] = "Merged"
    target = next(p for p in data["players"] if p["id"] not in data["squad"] and p["position"] == "MID")
    target.update(club="Merged", price=40, points=30)
    answer = run(data)
    assert target["id"] not in answer["startingXi"] + answer["bench"]


@pytest.mark.parametrize("change", [
    {"mode": "OTHER"}, {"players": None}, {"players": []}, {"budget": 1000.5}, {"budget": None}, {"maxTransfers": True},
    {"locked": [999999]}, {"squad": [1, 1]}, {"squad": []}, {"formation": "9-9-9"},
])
def test_invalid_requests(change):
    assert rejected({**fixtures.request(size=100), **change}) == "INVALID_INPUT"


@pytest.mark.parametrize("field,value", [
    ("points", None), ("points", float("nan")), ("points", "4"), ("price", 4.5), ("price", -1),
    ("position", "GKP"), ("club", ""), ("id", "1"), ("id", 2),
])
def test_invalid_player_data(field, value):
    data = fixtures.request(size=100)
    data["players"][0][field] = value
    assert rejected(data) == "INVALID_INPUT"


def start(executable=CBC):
    return subprocess.Popen([sys.executable, "-I", str(SOLVER / "fpl_solver.py")], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={"FPL_CBC": str(executable)})


def test_process_contract():
    child = start()
    child.stdin.write(json.dumps(fixtures.request(seed=1)).encode() + b"\n")
    child.stdin.flush()
    assert json.loads(child.stdout.readline())["status"] == "optimal"
    assert child.wait(5) == 0 and child.stderr.read() == b""
    for text in (b"nonsense\n", b"[]\n", b'{"mode":"LINEUP"}\n', b"[" * 200000 + b"\n"):
        child = start()
        child.stdin.write(text)
        child.stdin.flush()
        assert json.loads(child.stdout.readline()) == {"status": "rejected", "code": "INVALID_INPUT"}
        assert child.wait(5) == 0


@pytest.mark.parametrize("stop", ["eof", "sigterm"])
def test_cancelling_stops_the_solver_and_its_child(tmp_path, stop):
    fake = tmp_path / "cbc"
    fake.write_text(f"#!/bin/sh\necho $$ > {tmp_path}/pid\nexec sleep 60\n")
    fake.chmod(0o755)
    child = start(fake)
    child.stdin.write(json.dumps(fixtures.request(seed=1)).encode() + b"\n")
    child.stdin.flush()
    deadline = time.time() + 10
    while not ((tmp_path / "pid").exists() and (tmp_path / "pid").read_text().strip()):
        assert time.time() < deadline
        time.sleep(0.02)
    pid = int((tmp_path / "pid").read_text())
    os.kill(pid, 0)
    child.stdin.close() if stop == "eof" else child.terminate()
    assert child.wait(5) == solver.CANCELLED
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert child.stdout.read() == b""


def test_cancelling_while_cbc_starts_does_not_leave_it_running(tmp_path, monkeypatch):
    fake = tmp_path / "cbc"
    fake.write_text("#!/bin/sh\nexec sleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("FPL_CBC", str(fake))
    monkeypatch.chdir(tmp_path)
    started, real = [], subprocess.Popen

    def popen(*args, **kwargs):
        started.append(real(*args, **kwargs))
        os.kill(os.getpid(), signal.SIGTERM)  # Before the solver has the child's handle.
        return started[0]

    monkeypatch.setattr(solver.subprocess, "Popen", popen)
    previous = signal.signal(signal.SIGTERM, solver.cancelled)
    try:
        with pytest.raises(SystemExit):
            solver.cbc("", 60, None)
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert started[0].returncode == -signal.SIGKILL


def test_solver_failure_is_not_a_result(tmp_path):
    fake = tmp_path / "cbc"
    for body, code in (("exit 1", "SOLVER_FAILED"), ("exit 0", "SOLVER_FAILED"),
                       ("echo 'Stopped on time - objective value -1' > model.sol", "SOLVER_TIMEOUT"),
                       ("echo 'Optimal - objective value -1' > model.sol", "SOLVER_FAILED"),
                       ("kill -%d $$" % signal.SIGKILL, "SOLVER_FAILED")):
        fake.write_text("#!/bin/sh\n" + body + "\n")
        fake.chmod(0o755)
        os.environ["FPL_CBC"] = str(fake)
        assert rejected(fixtures.request(seed=1)) == code
        pathlib.Path("model.sol").unlink(missing_ok=True)
