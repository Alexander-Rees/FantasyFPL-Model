import unittest

import pandas as pd

from panel import FEATURES, GROUPS, components, lineup, outcomes, schedule


class PanelTests(unittest.TestCase):
    def test_schedule_uses_only_prior_scores(self):
        games = pd.DataFrame(
            {
                "event": [1, 2],
                "finished": [True, False],
                "started": [True, False],
                "id": [10, 20],
                "team_h": [1, 2],
                "team_a": [2, 1],
                "team_h_score": [2, 0],
                "team_a_score": [1, 0],
                "team_h_difficulty": [3, 4],
                "team_a_difficulty": [3, 2],
            }
        )
        before = schedule(games, 2, "dynamic")
        games.loc[1, "team_h_score"] = 99
        pd.testing.assert_frame_equal(before, schedule(games, 2, "dynamic"))
        games.loc[1, "started"] = True
        with self.assertRaises(ValueError):
            schedule(games, 2, "dynamic")

    def test_no_outcome_features(self):
        self.assertFalse(
            set(FEATURES)
            & {
                "target_points",
                "actual_minutes",
                "actual_total_points",
                "actual_starts",
                "xP",
            }
        )
        for cols in GROUPS.values():
            self.assertTrue(set(cols) <= set(FEATURES))

    def test_components(self):
        x = pd.DataFrame(
            {
                "position": ["GK", "DEF", "MID", "FWD"],
                "minutes": 90,
                "xm": 90,
                "fitness": 1,
                "play": 1,
                "sixty": 1,
                "against": 0,
                "attack": 1,
                "saves": 0,
                "goals_scored": 3,
                "expected_goals": 3,
                "expected_assists": 0,
                "assists": 0,
                "bonus": 0,
                "red_cards": 0,
                "yellow_cards": 0,
                "penalties_saved": 0,
                "penalties_missed": 0,
                "own_goals": 0,
            }
        )
        self.assertEqual(components(x).sum(axis=1).tolist(), [12, 12, 8, 6])
        self.assertEqual(
            components(x, keeper_goals=10).sum(axis=1).tolist(), [16, 12, 8, 6]
        )
        x["fitness"] = 0
        self.assertEqual(components(x).abs().sum().sum(), 0)

    def test_double_blank_and_missing(self):
        x = pd.DataFrame(
            {"club": [1, 2], "gw": 28}, index=pd.Index([7, 8], name="fpl_id")
        )
        slate = pd.DataFrame({"club": [1, 1], "fixture": [10, 20]})
        raw = pd.DataFrame(
            {
                "GW": 28,
                "element": 7,
                "fixture": [10, 20],
                "minutes": [90, 15],
                "starts": [1, 0],
                "total_points": [6, 1],
            }
        )
        self.assertEqual(outcomes(raw, x, slate).actual_total_points.tolist(), [7, 0])
        with self.assertRaises(ValueError):
            outcomes(raw.iloc[:1], x, slate)

    def test_legal_xi(self):
        squad = pd.DataFrame(
            {
                "position": ["GK"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3,
                "points": range(15),
            }
        )
        self.assertEqual(
            lineup(squad, "points").position.value_counts().to_dict(),
            {"GK": 1, "DEF": 3, "MID": 4, "FWD": 3},
        )
