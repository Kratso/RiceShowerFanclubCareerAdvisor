import unittest

try:
    import numpy as np
except ModuleNotFoundError:
    raise unittest.SkipTest("The optional offline runner study needs NumPy")

from gm.state import STATS
from tools import runner_quality as q
from tools.runner_targets import Saved, explicit, fingerprint


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.target = np.full(5, 1000.)

    def test_exact_and_overshoot(self):
        self.assertEqual(q.attainment(self.target, self.target), 100)
        self.assertAlmostEqual(q.attainment(self.target + 100, self.target), 102.5)
        self.assertAlmostEqual(q.attainment(self.target - 100, self.target), 90)

    def test_surplus_cannot_fully_hide_equal_deficit(self):
        stats = self.target + np.array([100, -100, 0, 0, 0])
        self.assertAlmostEqual(q.attainment(stats, self.target), 98.5)
        self.assertAlmostEqual(q.attainment(stats, self.target, 1), 100)

    def test_combination_has_fixed_scale(self):
        self.assertEqual(q.quality(23000, self.target, self.target)[2], 0)
        self.assertAlmostEqual(q.quality(24000, self.target, self.target)[2], 0.5)
        self.assertAlmostEqual(q.quality(24000, self.target - 30, self.target)[2], 0)

    def test_no_auto_target_for_missing_stat_or_goal_only(self):
        self.assertFalse(explicit(dict(goal={"type": "cm"})))
        self.assertFalse(explicit(dict(stats=dict(speed=1000))))
        self.assertTrue(explicit(dict(stats=dict.fromkeys(STATS, 1000))))
        with self.assertRaises(ValueError):
            q.attainment(self.target, np.zeros(5))

    def test_avoid_joining_different_careers_on_score(self):
        stats = dict.fromkeys(STATS, 1000)
        self.assertNotEqual(fingerprint(100, 20000, stats), fingerprint(100, 20000, dict(stats, wit=999)))
        with self.assertRaises(ValueError):
            Saved("1", {}).run("2")

    def test_order_omits_true_ties_and_splits_prediction_ties(self):
        truth = np.array([10, 10, 20])
        self.assertEqual(q.order(truth, np.array([8, 9, 9])), .75)
        self.assertEqual(q.order(truth, truth), 1)

    def test_forecast_does_not_read_held_out_finish(self):
        r = dict(targets=dict.fromkeys(STATS, 1000), caps=dict.fromkeys(STATS, 1050),
                 turns={49: dict(stats=dict.fromkeys(STATS, 900), rating=13000, sp=1000)})
        estimate = q.forecast(r, 49, np.array([0, 0, 8000] + [200] * 5))
        np.testing.assert_allclose(estimate, q.quality(23000, self.target + 50, self.target))
