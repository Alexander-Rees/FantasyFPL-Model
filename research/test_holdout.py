import unittest

import numpy as np
import pandas as pd

from holdout import PINS, TEST, TRAIN, adjust, calibrate, label_sides, reliability


class LockedTests(unittest.TestCase):
    def test_pins(self):
        self.assertEqual(tuple(PINS), TRAIN + TEST)
        self.assertLess(max(TRAIN), min(TEST))
        self.assertEqual(TEST, tuple(range(25, 31)))
        dates = [row[0] for row in PINS.values()]
        self.assertEqual(dates, sorted(set(dates)))

    def test_no_future_or_repeated_fixture_sides(self):
        g = pd.DataFrame(
            {
                "fixture": range(20),
                "home": 1,
                "gw": 7,
                "raw": 0.4,
                "clean": [1] * 2 + [0] * 18,
            }
        )
        a, b = calibrate(g)
        self.assertLess(a + b * np.log(0.4 / 0.6), np.log(0.4 / 0.6))
        self.assertGreaterEqual(b, 0)
        for bad in [pd.concat([g, g]), g.assign(gw=25)]:
            with self.assertRaises(ValueError):
                calibrate(bad)

    def test_identity_double_and_blank(self):
        slate = pd.DataFrame({"club": [1, 1], "raw": [0.2, 0.3]})
        x = pd.DataFrame(
            {
                "club": [1, 2],
                "position": "DEF",
                "sixty": 0.5,
                "fitness": 0.75,
                "stat": [4.0, 0.0],
                "xp_clean": [0.75, 0.0],
            }
        )
        adjust(x, slate, (0, 1))
        np.testing.assert_allclose(x.calibrated, x.stat)
        adjust(x, slate, (-0.5, 1))
        self.assertLess(x.calibrated.iloc[0], 4)
        self.assertEqual(x.calibrated.iloc[1], 0)

    def test_one_outcome_per_side(self):
        g = pd.DataFrame({"gw": 7, "fixture": 1, "home": [1, 0], "raw": 0.5})
        raw = pd.DataFrame(
            {"GW": [7, 7], "fixture": 1, "team_h_score": 1, "team_a_score": 0}
        )
        result = label_sides(raw, g)
        self.assertEqual(result.clean.tolist(), [1, 0])
        self.assertEqual(reliability(result, "raw")["brier"], 0.25)
        with self.assertRaises(ValueError):
            label_sides(raw, g.assign(gw=8))
