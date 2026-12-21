import unittest
from app.core.advice import captain_advice, captain_request, similarity


class AdviceTests(unittest.TestCase):
    def test_request(self):
        self.assertTrue(captain_request("Who should I captain this week?"))
        self.assertFalse(captain_request("Should I use my triple captain chip?"))

    def test_model_scores(self):
        result = captain_advice([{"name": "A", "totalPoints": 200, "predictedPoints": 3},
                                 {"name": "B", "predictedPoints": 6.25},
                                 {"name": "C", "predictedPoints": None}])
        self.assertIn("Captain pick: B (6.25", result)
        self.assertIn("Vice-captain: A", result)
        self.assertNotIn("Captain pick:", captain_advice([{"name": "A"}]))
        self.assertIn("Import", captain_advice([]))

    def test_squared_distance(self):
        self.assertEqual(similarity(0), 1)
        self.assertGreater(similarity(1.35), similarity(1.42))
        self.assertGreater(similarity(1.42), 0)
