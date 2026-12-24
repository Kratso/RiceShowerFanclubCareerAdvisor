"""The Power-behind-Guts limit: strict through Classic, a mild pressure from turn 49."""
import unittest
from pathlib import Path

from gm.evaluate import Recommendation, apply_power_limit
from gm.io import load_config, load_state
from gm.state import Command

ROOT = Path(__file__).resolve().parent.parent


class PowerLimit(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(ROOT / "config.yaml")
        self.state = load_state(ROOT / "examples" / "turn_classic_june.json")

    def rank(self, turn, power, guts_score, power_score=0, fail=0.0):
        self.state.turn = turn
        self.state.stats.update(guts=700, power=power)
        self.state.stat_caps = dict.fromkeys(self.state.stats, 1500)
        recs = [Recommendation(Command("guts", "train", {"guts": 20}, fail_rate=fail), guts_score),
                Recommendation(Command("power", "train", {"power": 20}), power_score),
                Recommendation(Command("rest", "rest"), -50)]
        recs.sort(key=lambda r: -r.score)
        apply_power_limit(self.state, self.cfg, recs)
        return recs

    def test_strict_through_classic(self):
        self.assertNotEqual(self.rank(48, 640, 100)[0].command.id, "guts")

    def test_only_a_pressure_afterwards(self):
        for mode in ("stable", "experimental"):
            self.cfg["advisor"] = mode
            ranked = self.rank(49, 500, 100)
            self.assertEqual(ranked[0].command.id, "guts")
            self.assertEqual(ranked[0].breakdown["power_gap"], -10)
            self.assertEqual(next(r for r in ranked if r.command.id == "power").breakdown["power_gap"], 10)
            self.assertEqual(self.rank(49, 500, 15)[0].command.id, "power")     # a close call goes to Power

    def test_only_the_part_past_the_limit_counts(self):
        self.assertEqual(self.rank(60, 660, 100)[0].breakdown["power_gap"], -5)        # 40 -> 60
        self.assertEqual(self.rank(60, 500, 100, fail=0.5)[0].breakdown["power_gap"], -5)
        self.assertTrue(all("power_gap" not in r.breakdown for r in self.rank(60, 700, 100)))

    def test_can_be_strict_all_run(self):
        self.cfg["pacing"]["late_power_weight"] = None
        self.assertNotEqual(self.rank(60, 640, 100)[0].command.id, "guts")


if __name__ == "__main__":
    unittest.main()
