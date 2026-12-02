import unittest

from gm import calendar as cal
from gm.pacing import latest_pop_before, pace, pressure, required_doubles


class Pacing(unittest.TestCase):
    def test_required_doubles_table(self):
        # From the strategy synthesis: turns left incl. activation, filled -> min doubles
        self.assertEqual(required_doubles(5, 2), 2)
        self.assertEqual(required_doubles(4, 2), 3)
        self.assertIsNone(required_doubles(3, 2))
        self.assertEqual(required_doubles(5, 4), 0)

    def test_latest_pop_matches_vf_late_september(self):
        self.assertEqual(latest_pop_before(cal.WBC_TURN), 42)   # Classic Late Sep
        self.assertEqual(cal.label(42), "Classic Late Sep")
        self.assertEqual(cal.label(43), "Classic Early Oct")

    def test_gm_turn_is_separate_race_turn(self):
        self.assertEqual(cal.GM_TURN, 78)

    def test_zero_slack_raises_pressure(self):
        p = pace(turn=44, filled=0, wisdom_ready=False, total_levels=7)
        self.assertTrue(p.red_tree)
        self.assertEqual(p.slack, 0)
        self.assertGreater(pressure(p), 2)

    def test_relaxed_early_classic(self):
        p = pace(turn=26, filled=4, wisdom_ready=False, total_levels=4)
        self.assertFalse(p.red_tree)
        self.assertGreater(p.slack, 2)


if __name__ == "__main__":
    unittest.main()
