"""The confidence cue and the simple view's one-sentence reason (gm.plain)."""
import json
import unittest
from pathlib import Path

from gm import plain
from gm.evaluate import Recommendation, advise
from gm.io import load_config, load_state
from gm.mechanics import Color, FragType
from gm.serialize import advice_to_dict
from gm.state import Command, FragmentIcon

ROOT = Path(__file__).resolve().parent.parent
CFG = load_config(ROOT / "config.yaml")


def rec(cid, score, kind="train", bd=None, absorb=None, hold=False, **kw):
    return Recommendation(Command(cid, kind, **kw), score, bd or {"stats": score}, absorb=absorb, hold=hold)


class Confidence(unittest.TestCase):
    def test_levels_follow_the_lead(self):
        for lead, level in ((0, "close"), (14.9, "close"), (15, "good"), (29.9, "good"), (30, "clear"), (200, "clear")):
            c = plain.confidence([rec("speed", 100 + lead), rec("wit", 100)])
            self.assertEqual((c["level"], c["other"]), (level, "wit"), lead)

    def test_one_option_or_none(self):
        self.assertEqual(plain.confidence([rec("race", 5, "race")])["level"], "only")
        self.assertIsNone(plain.confidence([]))
        self.assertIsNone(plain.summary(load_state(ROOT / "examples" / "turn_classic_june.json"), []))


class Reason(unittest.TestCase):
    def setUp(self):
        self.state = load_state(ROOT / "examples" / "turn_classic_june.json")

    def why(self, *ranked):
        return plain.reason(self.state, list(ranked))

    def test_names_what_sets_the_pick_apart(self):
        shared = {"fragments": 60}                      # both options have it: not the reason
        top = rec("speed", 90, bd={**shared, "hints": 30})
        self.assertIn("skill hint", self.why(top, rec("wit", 60, bd=shared)))

    def test_shards_say_colour_and_count(self):
        icon = FragmentIcon(Color.RED, FragType.SPD, count=2)
        self.assertIn("two Red shards", self.why(rec("speed", 50, bd={"fragments": 50}, fragment=icon)))

    def test_rest_mentions_low_energy_only_when_it_is(self):
        self.state.energy = 20
        self.assertIn("energy is low", self.why(rec("rest", 5, "rest")))
        self.state.energy = 80
        self.assertNotIn("low", self.why(rec("rest", 5, "rest")))

    def test_races(self):
        self.assertIn("career goals", self.why(rec("race", 5, "race", objective=True)))
        self.assertIn("next career goal", self.why(rec("race", 5, "race", bd={"objective_goal": 3})))
        self.assertIn("beat training", self.why(rec("race", 5, "race", bd={"race": 3})))

    def test_wisdom_note(self):
        self.assertEqual(plain.wisdom_note(rec("race", 1, "race", absorb=Color.RED)), "Use the Red Wisdom first.")
        self.assertIn("Keep", plain.wisdom_note(rec("wit", 1, hold=True)))
        self.assertEqual(plain.wisdom_note(rec("wit", 1)), "")

    def test_reaches_the_panel_in_both_engines(self):
        for advisor in ("stable", "experimental"):
            cfg = {**CFG, "advisor": advisor}
            d = json.loads(json.dumps(advice_to_dict(self.state, advise(self.state, cfg), cfg)))
            self.assertTrue(d["plain"]["reason"].endswith("."))
            self.assertAlmostEqual(d["plain"]["confidence"]["lead"], d["actions"][0]["score"] - d["actions"][1]["score"], 0)


if __name__ == "__main__":
    unittest.main()
