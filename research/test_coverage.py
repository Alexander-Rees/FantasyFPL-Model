import unittest

import pandas as pd

from sides import reconcile
from summarize import summary
from walk import CUMSUM_COLS, EXPECTED, historical


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.frame = pd.DataFrame([
            dict(dict.fromkeys(CUMSUM_COLS, 0), minutes=90 if i < 10 else 86,
                 expected_goals=0.1 if home else 0.2,
                 expected_goals_conceded=2.2 if home else 1.1,
                 fixture=1, was_home=home, starts=1, element=i+11*home+1,
                 opponent_team=2 if home else 1, total_points=2, team_h_score=2,
                 team_a_score=1, GW=1, kickoff_time="2021-08-01T10:00Z", value=50)
            for home in (False, True) for i in range(11)])

    def test_sides_reversed_and_missing(self):
        self.assertEqual(reconcile(self.frame).player_xg.round(2).tolist(), [2.2, 1.1])
        self.frame.loc[0, "expected_goals_conceded"] = 1.3
        self.assertEqual(reconcile(self.frame).status.tolist(), ["matched", "no_consensus"])
        self.frame.loc[0, "starts"] = 0
        self.assertTrue(reconcile(self.frame).player_xg.isna().all())

    def test_missing_and_discrepant(self):
        self.frame.loc[0, "expected_goals"] = None
        self.frame.loc[11, "expected_goals"] = 0.15
        self.assertEqual(reconcile(self.frame).status.tolist(), ["invalid_xg", "discrepancy"])

    def test_reconstruct_and_lag_early_clubs(self):
        second = self.frame.assign(GW=2, fixture=2, kickoff_time="2021-08-08T10:00Z")
        data = historical(pd.concat([self.frame, second], ignore_index=True), "2018-19")
        self.assertEqual(data.loc[data.gw == 2, "team"].tolist(), [2]*11 + [1]*11)
        self.assertTrue((data[EXPECTED] == 0).all().all())
        self.frame.loc[0, "opponent_team"] = 3
        with self.assertRaises(ValueError):
            historical(self.frame, "2018-19")

    def test_incomplete_report_rejected(self):
        with self.assertRaises(ValueError):
            list(summary(None, [], []))

    def test_rounding_limit_and_one_opponent(self):
        self.frame.loc[11, "expected_goals"] = 0.13
        self.assertEqual(reconcile(self.frame).status.tolist(), ["matched", "matched"])
        self.frame.loc[1:9, "minutes"] = 89
        self.assertEqual(reconcile(self.frame).status.tolist(), ["matched", "no_consensus"])

    def test_expected_stats_disabled_for_partial_season(self):
        frame = self.frame.assign(team="A", position="DEF")
        self.assertEqual(historical(frame, "2022-23").expected_goals.sum(), 0)
        self.assertGreater(historical(frame, "2023-24").expected_goals.sum(), 0)
