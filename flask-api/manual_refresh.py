"""Protected manual and weekly forecasts. Scoring never receives database settings."""
import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg2
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from features import CUMSUM_COLS
from fpl_season import CURRENT_SEASON
from gameweek_decision import bundle, decide, digest, fetch, utc
from history_extract import FPL_BASE, history_rows_from_summary, write_facts_csv
from prediction_publish import check, context, publish, review_roster, roster, scalar, verify
from prediction_stage import Candidate, Player, stage, validate
from train_model import train_model


def history(data, fixtures, cutoff, read):
    rounds = {f["id"]: f["event"] for f in fixtures}
    rows = []
    required = set(CUMSUM_COLS) | {"value", "total_points", "transfers_in", "transfers_out"}
    for player in data["elements"]:
        pid = player["id"]
        summary = read(pid)
        matches = summary["history"]
        check(isinstance(matches, list), "Incomplete history")
        for match in matches:
            check(match["element"] == pid and 1 <= match["round"] <= cutoff
                  and rounds[match["fixture"]] == match["round"]
                  and all(match.get(k) is not None for k in required), "Invalid fixture history")
        rows.extend(history_rows_from_summary(pid, CURRENT_SEASON, player, summary, data["teams"]))
    return rows


def train(recording, observed, directory):
    data, fixtures = json.loads(recording)
    decision = decide(data, fixtures, observed, CURRENT_SEASON)
    if decision["reason"] != "model_missing":
        return decision
    with requests.Session() as session:
        retry = Retry(total=2, backoff_factor=1, respect_retry_after_header=False,
                      status_forcelist=(500, 502, 503, 504))
        session.mount("https://", HTTPAdapter(max_retries=retry))

        def read(pid):
            time.sleep(0.25)
            response = session.get(f"{FPL_BASE}/element-summary/{pid}/", timeout=(4, 12),
                                   allow_redirects=False)
            check(response.status_code == 200, "History unavailable")
            return response.json()

        facts = history(data, fixtures, decision["cutoff"], read)
    path = write_facts_csv(facts, directory / "facts.csv")
    train_model(str(path), str(directory), bootstrap=data, cutoff=decision["cutoff"])
    return dict(decision, action="trained", reason="reconciled", model_hash=bundle(str(directory))["digest"])


def scheduled_due(report, previous):
    check(report["action"] != "invalid", "Invalid FPL input")
    if report["reason"] != "model_missing":
        return False
    target = report["target"]
    check(target == report["cutoff"] + 1 and previous <= target <= previous + 1,
          "Review skipped or regressed gameweek")
    return target > previous


def scheduled_baseline(conn):
    with conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cur.execute("SET LOCAL statement_timeout='10s'")
        cur.execute("SELECT metadata,roster_hash FROM private.prediction_state WHERE season=%s",
                    (CURRENT_SEASON,))
        state = cur.fetchone()
        check(state and state[0], "Manual first publication required")
        meta, baseline = state
        rows = roster(cur)
        check(digest(rows) == baseline and meta["season"] == CURRENT_SEASON
              and meta["target"] == meta["cutoff"] + 1, "Invalid scheduled baseline")
        verify(cur, rows, meta)
        return baseline, meta["target"]


def prepare(directory, previous=None):
    observed = datetime.now(timezone.utc)
    recording = json.dumps(fetch(), allow_nan=False).encode()
    if previous is not None:
        probe = decide(*json.loads(recording), observed, CURRENT_SEASON)
        if not scheduled_due(probe, previous):
            if probe["reason"] == "model_missing":
                probe.update(action="skip", reason="week_already_published")
            print(json.dumps(probe))
            return None
    report = train(recording, observed, directory)
    if report["action"] != "trained":
        print(json.dumps(report))
        return None
    candidate = stage(recording, observed=observed, base=str(directory), expected_digest=report["model_hash"],
                      run_id=os.environ["GITHUB_RUN_ID"], code_sha=os.environ["GITHUB_SHA"])
    print(json.dumps(json.loads(candidate.metadata)))
    return json.dumps([candidate.metadata, candidate.players, candidate.codes], allow_nan=False).encode()


def load_candidate(payload, expected, run_id, sha):
    check(hashlib.sha256(payload).hexdigest() == expected, "Candidate digest mismatch")
    metadata, rows, codes = json.loads(payload)
    meta = json.loads(metadata)
    check(meta["run_id"] == run_id and meta["code_sha"] == sha and meta["season"] == CURRENT_SEASON,
          "Foreign candidate")
    candidate = Candidate(metadata, tuple(Player(*row) for row in rows), tuple(map(tuple, codes)))
    validate(candidate.players)
    return candidate


def compare(conn, candidate):
    meta = json.loads(candidate.metadata)
    with conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cur.execute("SET LOCAL statement_timeout='10s'")
        before = roster(cur)
        current = context(cur)
        existing = {row[1]: row for row in before}
        players = {p.fpl_id: p for p in candidate.players}
        additions = review_roster(cur, before, candidate)
        matched = [(players[i], row) for i, row in existing.items()]
        check(scalar(cur, "SELECT clock_timestamp()") < utc(meta["deadline"]), "Expired candidate")
        scores = [p.points for p in players.values()]
        return dict(min_score=min(scores), median_score=statistics.median(scores),
                    mean_score=statistics.mean(scores), max_score=max(scores),
                    baseline=digest(before), players=len(players), additions=additions, target=meta["target"],
                    prior_week=current["week"], prior_excluded=current["excluded"],
                    unversioned=sum(row[-1] is None for row in before),
                    price_changes=sum(p.value != row[5] for p, row in matched),
                    name_changes=sum(p.name != row[2] for p, row in matched),
                    club_changes=sum(p.team != row[4] for p, row in matched),
                    zero_scores=meta["zero_scores"])


def run(conn, candidate, mode, approval="", target=""):
    report = compare(conn, candidate)
    print(json.dumps(report), flush=True)
    if mode == "compare":
        return
    check(mode == "publish" and target == str(report["target"]) and approval == report["baseline"],
          "Review required")
    result = publish(conn, candidate, approved_baseline=approval, expected_baseline=approval)
    print(json.dumps(result), flush=True)
    replay = publish(conn, candidate)
    check(replay["outcome"] == "unchanged" and result["published"] == replay["published"],
          "Replay failed")
    with conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        verify(cur, roster(cur), result)
    print(json.dumps(dict(outcome="verified", published=result["published"], replay=replay["outcome"])))


def connect(ca):
    return psycopg2.connect(host=os.environ["INGEST_HOST"], port=int(os.environ["INGEST_PORT"]),
                            dbname="postgres", user=os.environ["INGEST_USER"],
                            password=os.environ["INGEST_PASSWORD"], sslmode="verify-full",
                            sslrootcert=str(ca), connect_timeout=10)


def database_step(env, callback):
    check(all(env.get("INGEST_" + k) for k in ("CA", "HOST", "PORT", "USER", "PASSWORD")),
          "Missing dedicated credentials")
    with TemporaryDirectory() as tmp:
        ca = Path(tmp) / "root.crt"
        ca.write_text(env["INGEST_CA"])
        with closing(connect(ca)) as conn:
            return callback(conn)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("baseline", "prepare", "database"))
    args = parser.parse_args()
    env = os.environ
    scheduled = env["GITHUB_EVENT_NAME"] == "schedule"
    check((scheduled or env["GITHUB_EVENT_NAME"] == "workflow_dispatch") and env["GITHUB_REF"] == "refs/heads/main"
          and env["GITHUB_REF_PROTECTED"] == "true", "Protected main required")
    path = Path(env["RUNNER_TEMP"]) / "forecast.json"
    if scheduled:
        check(env.get("SCHEDULE_ENABLED") == "true", "Schedule disabled")
    if args.step == "baseline":
        check(scheduled, "Schedule only")
        baseline, previous = database_step(env, scheduled_baseline)
        with open(env["GITHUB_OUTPUT"], "a") as out:
            print(f"baseline={baseline}\nprevious={previous}", file=out)
    elif args.step == "prepare":
        with TemporaryDirectory() as tmp:
            payload = prepare(Path(tmp), int(env["PREVIOUS"]) if scheduled else None)
        if payload is None:
            return 0 if scheduled else 2
        path.write_bytes(payload)
        with open(env["GITHUB_OUTPUT"], "a") as out:
            print("digest=" + hashlib.sha256(payload).hexdigest(), file=out)
    else:
        if not scheduled:
            check(env["MODE"] == "compare" or (env["MODE"] == "publish"
                  and env.get("APPROVED_SHA") == env["GITHUB_SHA"]), "Release approval required")
        candidate = load_candidate(path.read_bytes(), env["CANDIDATE_HASH"], env["GITHUB_RUN_ID"], env["GITHUB_SHA"])

        def submit(conn):
            if scheduled:
                baseline, previous = scheduled_baseline(conn)
                check(baseline == env["SCHEDULE_BASELINE"] and str(previous) == env["PREVIOUS"],
                      "Scheduled baseline changed")
                return run(conn, candidate, "publish", baseline, str(previous + 1))
            return run(conn, candidate, env["MODE"], env.get("BASELINE", ""), env.get("TARGET", ""))

        database_step(env, submit)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"Manual refresh stopped ({type(error).__name__}). Check release state before retrying.", file=sys.stderr)
        sys.exit(2)
