"""Retrospective difficulty check. Use a saved official [bootstrap, fixtures] JSON pair."""
import argparse
import json
from statistics import correlation

from fixture_ratings import build, rate
from gameweek_decision import utc


def compare(data, matches, first, last):
    rows = []
    deadlines = {e["id"]: utc(e["deadline_time"]) for e in data["events"] if e["data_checked"]}
    for week in range(first, last + 1):
        cutoff = deadlines[week]
        prior = {w for w in deadlines if w < week}
        # Never fit on games still under way at the deadline.
        played = [g for g in matches if g["kickoff_time"] and
                  (cutoff - utc(g["kickoff_time"])).total_seconds() >= 3 * 3600]
        models = [build(played, prior, cutoff, blended=b) for b in (False, True)]
        for game in matches:
            if game["event"] != week or not game["finished"] or utc(game["kickoff_time"]) < cutoff:
                continue
            for home in (True, False):
                own, other = ("h", "a") if home else ("a", "h")
                fdr = game["team_" + own + "_difficulty"]
                ratings = [rate(model, game, home) for model in models]
                rows.append(dict(attack=-game["team_" + own + "_score"],
                                 clean=int(game["team_" + other + "_score"] > 0),
                                 official=dict(attack=fdr, clean=fdr), season=ratings[0], blend=ratings[1]))
    report = {"clubFixtures": len(rows), "first": first, "last": last}
    for model in ("official", "season", "blend"):
        report[model] = {}
        for target in ("attack", "clean"):
            values = [r[model][target] for r in rows]
            outcomes = [r[target] for r in rows]
            report[model][target] = round(correlation(values, outcomes), 4) if (
                len(set(values)) > 1 and len(set(outcomes)) > 1) else None
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording")
    parser.add_argument("--first", type=int, required=True)
    parser.add_argument("--last", type=int, required=True)
    args = parser.parse_args()
    with open(args.recording) as stream:
        print(json.dumps(compare(*json.load(stream), args.first, args.last)))
