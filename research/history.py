"""Reproducible, local-only FPL research. Requires DuckDB 2.0.1 and Python 3.11."""
import argparse
import csv
import hashlib
import io
import json
import os
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

REVISION = "7ca01d3821a68ced454cd1f2195be40ed697629b"
BASE = "https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/" + REVISION + "/"
SEASONS = [f"{year}-{str(year+1)[-2:]}" for year in range(2016, 2026)]
FIELDS = "season player fixture gw kickoff points minutes opponent home position price name".split()


def source(root, name, fetch):
    path = root / "raw" / REVISION / name
    if not path.exists() and fetch:
        path.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(BASE + name, timeout=60) as response:
            data = response.read()
        if len(data) < 500:
            raise ValueError("Incomplete download")
        path.write_bytes(data)
    return path.read_bytes()


def normalize(season, data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    rows = {}
    audit = dict(raw=0, duplicates=0, unplayed=0, managers=0)
    for r in csv.DictReader(io.StringIO(text)):
        audit["raw"] += 1
        if not r["team_h_score"] or not r["team_a_score"]:
            audit["unplayed"] += 1
            continue
        if r.get("position") == "AM":
            audit["managers"] += 1
            continue
        player, fixture, week = (int(r[k]) for k in ("element", "fixture", "GW"))
        if min(player, fixture, week) <= 0 or int(r["round"]) != week or not 0 <= int(r["minutes"]) <= 90:
            raise ValueError("Invalid player fixture")
        key = player, fixture
        if key in rows:
            if rows[key] != r:
                raise ValueError(f"Conflicting rows for {season} {key}")
            audit["duplicates"] += 1
            continue
        rows[key] = r
    return [(season, pid, fid, int(r["GW"]), datetime.fromisoformat(r["kickoff_time"]).isoformat(),
             int(r["total_points"]), int(r["minutes"]), int(r["opponent_team"]), r["was_home"],
             r.get("position", "").replace("GKP", "GK"), int(r["value"]), r["name"])
            for (pid, fid), r in rows.items()], audit


def evaluate(db):
    # This is a retrospective player-round cohort, including zero-minute records.
    # A target's eventual minutes, opponent and fixture count are never inputs.
    db.execute("""
        create or replace table rounds as
        select season, player, gw, sum(points)::int actual, sum(minutes)::int as minutes,
               count(*) fixtures, min(kickoff) first_kick, max(kickoff) last_kick
        from matches group by season, player, gw;
        create or replace table estimates as
        with windows as (
            select *, avg(actual) over cumulative season_mean, avg(actual) over recent last_five,
                   count(*) over cumulative prior_rounds, max(last_kick) over cumulative latest,
                   min(first_kick) over (partition by season,gw) round_start
            from rounds
            window cumulative as (partition by season,player order by gw
                                    rows between unbounded preceding and 1 preceding),
                   recent as (partition by season,player order by gw
                                    rows between 5 preceding and 1 preceding)
        ) select * from windows where prior_rounds >= 5
            and latest + interval '3 hours' < round_start
    """)
    report = []
    for season, games, rows, weeks in db.execute("""
        select season,count(distinct fixture),count(*),count(distinct gw)
        from matches group by season order by season""").fetchall():
        models = {}
        for name in ("season_mean", "last_five"):
            n, mae, rmse, bias = db.execute(f"""
                select count(*), avg(abs({name}-actual)), sqrt(avg(({name}-actual)^2)),
                       avg({name}-actual) from estimates where season=?""", [season]).fetchall()[0]
            if not n:
                raise ValueError("No eligible observations")
            models[name] = dict(mae=round(mae, 3), rmse=round(rmse, 3), bias=round(bias, 3))
        report.append(dict(season=season, fixtures=games, rows=rows, weeks=weeks,
                           sample=n, models=models))
    return report


def build(root, fetch=False):
    import duckdb
    for name in ("LICENSE", "README.md"):
        source(root, name, fetch)
    output = root / "processed"
    output.mkdir(parents=True, exist_ok=True)
    audit = {}
    with (output / "normalized.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(FIELDS)
        for season in SEASONS:
            data = source(root, f"data/{season}/gws/merged_gw.csv", fetch)
            rows, counts = normalize(season, data)
            if len({r[2] for r in rows}) != 380:
                raise ValueError(f"Incomplete season {season}")
            writer.writerows(rows)
            audit[season] = dict(**counts, sha256=hashlib.sha256(data).hexdigest())
    with duckdb.connect(str(root / "research.duckdb")) as db:
        db.execute("SET threads=1")
        db.execute("SET TimeZone='UTC'")
        db.execute("""create or replace table matches as select * from read_csv(?, header=true,
                    types={'season':'VARCHAR','kickoff':'TIMESTAMPTZ','name':'VARCHAR'})""",
                   [str(output / "normalized.csv")])
        report = evaluate(db)
        for table in ("matches", "rounds", "estimates"):
            db.table(table).to_parquet(str(output / (table + ".parquet")), compression="zstd")
    summary = dict(revision=REVISION, method="round-means-v1", seasons=report)
    for name, result in (("audit", audit), ("summary", summary)):
        (output / (name + ".json")).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(len(report), "seasons,", sum(r["rows"] for r in report), "player fixtures,",
          sum(r["sample"] for r in report), "paired player rounds")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Download missing pinned inputs")
    args = parser.parse_args()
    os.umask(0o077)
    build(Path.home() / "FPL-Research", args.fetch)
