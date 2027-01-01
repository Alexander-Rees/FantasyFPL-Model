import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from shadow import history, layers, minutes, window


class ShadowTests(unittest.TestCase):
    def test_checked_only(self):
        events = [
            {
                "id": i,
                "finished": i < 20,
                "data_checked": i < 19,
                "is_next": i == 20,
                "deadline_time": "2027-01-05T18:00:00Z",
            }
            for i in range(1, 21)
        ]
        w, cutoff, checked = window({"events": events})
        self.assertEqual((w, checked[-1], cutoff.minute), (20, 18, 55))
        events[-1]["deadline_time"] = "2026-01-05T18:00:00Z"
        with self.assertRaises(ValueError):
            window({"events": events})

    def test_reject_duplicate_fixture_exposure(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "1.json").write_text(
                json.dumps({"elements": [{"explain": [{}, {}]}]})
            )
            with self.assertRaises(ValueError):
                history(Path(d), [1], pd.DataFrame({"event": [1], "id": [1]}))

    def test_minutes_are_distinct(self):
        x = pd.DataFrame({"fitness": [1.0, 0.5, 0.0]})
        recent = pd.DataFrame(
            {
                "starts": [0.6, 1.0, 1.0],
                "play": [0.6, 1.0, 1.0],
                "minutes": [54, 54, 54],
                "sixty": [0.6, 0.0, 0.0],
            }
        )
        minutes(x, recent)
        np.testing.assert_allclose(x.start + x.cameo + x.absent, 1)
        self.assertEqual(x.expected_minutes.tolist(), [54, 27, 0])
        self.assertEqual(x.reach60.tolist(), [0.6, 0.0, 0.0])

    def test_goal_budget_and_components(self):
        x = pd.DataFrame(
            {
                "position": ["FWD", "MID"],
                "fixture": 1,
                "club": 2,
                "team_goals": 2,
                "fitness": 1,
                "play": 1,
                "sixty": 1,
                "xm": 90,
                "minutes": 180,
                "expected_minutes": 90,
                "attack": 1,
                "against": 1,
                "saves": 0,
                "expected_goals": 1,
                "goals_scored": 1,
                "assists": 1,
                "expected_assists": 1,
                "bonus": 0,
                "yellow_cards": 0,
                "red_cards": 0,
                "own_goals": 0,
                "penalties_saved": 0,
                "penalties_missed": 0,
                "dc": 2,
                "raw": 0.4,
                "adjusted": 0.3,
            }
        )
        out = layers(x)
        np.testing.assert_allclose(out.layers, out.filter(regex="^layer_").sum(axis=1))
        self.assertAlmostEqual((out.layer_goals / [4, 5]).sum(), 2)
        self.assertAlmostEqual(out.layer_assists.sum() / 3, 1.5)
