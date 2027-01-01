import unittest

import pandas as pd

from replay import CUMSUM_COLS, rounds, replay
from score import score


class Validation(unittest.TestCase):
    def test_future_and_target_information(self):
        raw = pd.DataFrame([dict(dict.fromkeys(CUMSUM_COLS, 1), element=1, fixture=i,
                                 GW=i, team_h_score=1, team_a_score=0, position="DEF",
                                 team="A", kickoff_time=f"2025-01-{i:02}T12:00Z",
                                 value=50, total_points=i) for i in range(1, 9)])
        before = replay(rounds(raw), 7)
        raw.loc[raw.GW >= 7, ["value", "total_points", "minutes"]] = 80
        raw.loc[raw.GW >= 7, "team"] = "B"
        after = replay(rounds(raw), 7)
        self.assertEqual(before.iloc[0].forest, after.iloc[0].forest)
        self.assertEqual(after.iloc[0].form, 4)
        raw.loc[7, "kickoff_time"] = raw.loc[6, "kickoff_time"]
        with self.assertRaises(ValueError):
            rounds(raw)

    def test_checked_double_and_cutoff(self):
        due = "2027-01-01T18:30Z"
        start = "2027-01-01T17:00Z"
        snap = dict(season="2026-27", gameweek=19, observed=start, captured=start, deadline=due,
                    metadata=dict(target=19, published=start, release="test", deadline=due, scores=1),
                    predictions={"1": 6}, facts=dict(roster={"1": dict(ep=4, team=1, code=9)},
                    fixtures=[dict(id=i, home=1, away=i) for i in (2, 3)]))
        event = dict(id=19, deadline_time=due, finished=True, data_checked=True)
        args = [snap, dict(events=[event], elements=[dict(id=1, code=9)]),
                [dict(id=i, event=19, team_h=1, team_a=i, finished=True) for i in (2, 3)],
                dict(elements=[dict(id=1, stats=dict(total_points=5, minutes=180))])]
        result = score(*args)
        self.assertEqual(result["paired"], 1)
        self.assertEqual(result["models"]["fpl"]["bias"], -1)
        event["data_checked"] = False
        with self.assertRaisesRegex(ValueError, "Unchecked"):
            score(*args)
        event["data_checked"] = True
        snap["captured"] = "2027-01-01T18:25Z"
        with self.assertRaisesRegex(ValueError, "cutoff"):
            score(*args)
