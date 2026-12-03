import unittest
from pathlib import Path

from gm.evaluate import advise, ancestors_pick, blue_sp, new_rainbows
from gm.io import load_config, load_state
from gm.mechanics import Color, Fragment, FragType
from gm.state import SupportOnFacility as S

ROOT = Path(__file__).resolve().parent.parent
B, R, Y = Color.BLUE, Color.RED, Color.YELLOW


def full_tree(c):
    return [Fragment(c, FragType.SPD)] * 8


class Evaluate(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(ROOT / "config.yaml")
        self.state = load_state(ROOT / "examples" / "turn_classic_june.json")

    def test_ranks_all_enabled(self):
        adv = advise(self.state, self.cfg)
        self.assertEqual(len(adv.ranked), len(self.state.commands))

    def test_stacked_friendship_beats_empty_facility(self):
        order = [r.command.id for r in advise(self.state, self.cfg).ranked]
        self.assertLess(order.index("speed"), order.index("stamina"))

    def test_no_fragment_value_while_wisdom_pending(self):
        s = self.state
        s.tree, s.wisdom_ready = full_tree(R), True
        adv = advise(s, self.cfg)
        self.assertTrue(all(r.breakdown.get("fragments", 0) == 0 for r in adv.ranked))

    def test_yellow_needs_two_new_rainbows(self):
        """VF: Yellow is worth it at 2 new rainbows (absorb.yellow_min_new_rainbows)."""
        s = self.state
        s.tree, s.wisdom_ready = full_tree(Y), True
        for c in s.commands:
            if new_rainbows(c.supports):
                c.supports = []
        adv = advise(s, self.cfg)
        self.assertTrue(adv.ranked[0].hold)
        self.assertIn("Hold YELLOW", adv.absorb)
        power = next(c for c in s.commands if c.id == "power")
        power.supports = [S(10, card_type="speed"), S(11, card_type="wit")]
        speed = next(c for c in s.commands if c.id == "speed")
        power.gains, power.energy, power.fail_rate = dict(speed.gains), speed.energy, speed.fail_rate
        adv = advise(s, self.cfg)
        self.assertEqual(adv.ranked[0].label, "absorb yellow + power")
        self.assertIn("Absorb YELLOW now", adv.absorb)

    def test_red_popped_on_anchor_turn(self):
        s = self.state
        s.turn, s.tree, s.wisdom_ready, s.energy = 48, full_tree(R), True, 90
        adv = advise(s, self.cfg)
        self.assertEqual(adv.ranked[0].absorb, R)
        self.assertIn("RED now", adv.absorb)

    def test_red_held_for_close_anchor(self):
        s = self.state
        s.turn, s.tree, s.wisdom_ready, s.energy = 46, full_tree(R), True, 90
        adv = advise(s, self.cfg)
        self.assertTrue(adv.ranked[0].hold)
        self.assertIn("Hold RED", adv.absorb)
        self.assertIn("turn 48", adv.absorb)

    def test_dont_carry_full_tree_into_objective_race(self):
        s = self.state
        s.tree, s.wisdom_ready, s.objective_race_next_turn = full_tree(B), True, True
        adv = advise(s, self.cfg)
        self.assertIsNotNone(adv.ranked[0].absorb)
        self.assertIn("objective race", adv.absorb)

    def test_red_target_on_october_tree(self):
        s = self.state
        s.turn, s.tree = 43, []
        adv = advise(s, self.cfg)
        self.assertEqual(adv.target_color, R)
        self.assertTrue(adv.pace.red_tree)

    def test_blue_sp(self):
        heads = [S(1, card_type="speed")] * 4 + [S(2, card_type="wit")]
        self.assertEqual(blue_sp(heads, 20), 125)

    def test_new_rainbows_skips_existing_and_friend(self):
        sup = [S(1, is_friendship=True), S(2, card_type="friend"), S(3, card_type="guts")]
        self.assertEqual(new_rainbows(sup), 1)

    def test_ancestors_pick_anchor_slot(self):
        s = self.state
        s.tree = [Fragment(Y, FragType.SPD)] * 4
        c, _ = ancestors_pick(s, 4, R)
        self.assertEqual(c, R)

    def test_ancestors_pick_mixes_colour_when_locked(self):
        s = self.state
        s.tree = [Fragment(B, FragType.SPD)] * 7
        c, why = ancestors_pick(s, 7, B)
        self.assertNotEqual(c, B)
        self.assertIn("+3", why)


if __name__ == "__main__":
    unittest.main()
