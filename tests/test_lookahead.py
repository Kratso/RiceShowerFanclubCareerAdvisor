"""Milestone 8: the lookahead (gm/lookahead.py) and its wiring into evaluate.advise."""
from __future__ import annotations

import copy
import time
import unittest
from pathlib import Path

from gm import calendar as cal
from gm import lookahead as la
from gm.evaluate import advise
from gm.io import load_config, load_state
from gm.mechanics import Color, Fragment, FragType

ROOT = Path(__file__).resolve().parent.parent


def model(turn=30, **kw):
    return la.Model(turn=turn, max_energy=100, v_train=60, fail_cost=35, **kw)


class ForwardModel(unittest.TestCase):
    def test_fail_curve_fitted_on_the_captures(self):
        m = model()
        self.assertEqual(m.fail(50), 0.0)
        self.assertAlmostEqual(m.fail(45), 0.11)          # captures, energy 40-49: 0.11
        self.assertAlmostEqual(m.fail(25), 0.55)          # 20-29: 0.52
        self.assertEqual(m.fail(30, wit=True), 0.066)     # Wit fails only below ~33
        self.assertEqual(m.fail(-100), 1.0)

    def test_more_energy_is_never_worse(self):
        m = model()
        vals = [m.value(e) for e in range(0, 101, 5)]
        self.assertEqual(vals, sorted(vals))

    def test_low_energy_plan_recovers_first(self):
        self.assertEqual(model().plan(10)[0], "rest")
        self.assertEqual(model().plan(100)[0], "train")

    def test_energy_after_the_last_training_turn_is_worthless(self):
        self.assertEqual(model(turn=77).value(100), 0.0)
        m = model(turn=76)                    # only turn 77 is left
        self.assertAlmostEqual(m.value(100), m.value(60))

    def test_forced_turns_take_no_action(self):
        m = model(turn=30, forced=frozenset({31, 32}))
        self.assertEqual(m.plan(80), ["race", "race", "train"])
        self.assertAlmostEqual(m.value(80) / m.discount ** 2, model(turn=32, depth=1).value(80), places=6)

    def test_later_energy_arrives_on_its_turn(self):
        m = model(turn=45)
        self.assertGreater(m.value(10, {46: 50}), m.value(10))
        self.assertAlmostEqual(m.value(10, {46: 50}), m.value(10, {46: 50}))   # memo keyed by events

    def test_flat_copy_ignores_the_calendar(self):
        m = model(turn=35, forced=frozenset({36}))
        f = m.flat_copy()
        self.assertTrue(f.flat)
        self.assertNotAlmostEqual(m.value(40), f.value(40))
        self.assertAlmostEqual(f.value(40), model(turn=10).flat_copy().value(40))

    def test_push_turns(self):
        cfg = load_config(ROOT / "config.yaml")
        p = la.push_turns(cfg)
        self.assertEqual(p, frozenset(range(43, 48)) | frozenset(range(67, 72)) | frozenset(range(73, 78)))
        self.assertNotIn(24, p)              # pacing.junior_red is off

    def test_push_flex_makes_resting_inside_the_push_costly(self):
        push = frozenset(range(43, 48))
        off = model(turn=42, push=push)
        on = model(turn=42, push=push, push_flex=30)
        # with the push priced, arriving with energy is worth more than without
        self.assertGreater(on.value(90) - on.value(25), off.value(90) - off.value(25))


class Wiring(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(ROOT / "config.yaml")
        self.cfg["lookahead"]["enabled"] = True
        self.state = load_state(ROOT / "examples" / "turn_classic_june.json")

    def off(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["lookahead"]["enabled"] = False
        return cfg

    def scores(self, adv):
        return {r.label: r.score for r in adv.ranked}

    def test_off_leaves_no_trace(self):
        adv = advise(self.state, self.off())
        self.assertTrue(all("lookahead" not in r.breakdown for r in adv.ranked))

    def test_ordinary_stretch_changes_nothing(self):
        """Correction mode: no forced turn, summer, push or end within reach = the one-turn ranking."""
        s = self.state
        s.turn, s.objective_turns = 20, []
        on, off = advise(copy.deepcopy(s), self.cfg), advise(copy.deepcopy(s), self.off())
        self.assertEqual(self.scores(on), self.scores(off))
        self.assertTrue(all(r.breakdown["lookahead"] == 0 for r in on.ranked))

    def test_summer_camp_ahead_makes_energy_worth_more(self):
        s = self.state                         # turn 36: summer camp starts next turn
        s.turn, s.energy, s.objective_turns = 36, 40, []
        adv = advise(s, self.cfg)
        bd = {r.command.id: r.breakdown["lookahead"] for r in adv.ranked}
        self.assertLess(bd["speed"], -5)       # spending energy the day before camp costs extra
        self.assertGreater(bd["rest"], bd["speed"] + 5)

    def test_end_of_run_energy_is_worthless(self):
        s = self.state
        s.turn, s.energy, s.objective_turns = 77, 40, []
        adv = advise(s, self.cfg)
        rest = next(r for r in adv.ranked if r.command.id == "rest")
        self.assertLess(rest.breakdown["lookahead"], 0)      # takes back most of the linear price of +50
        self.assertIn("no training turns left", " ".join(rest.reasons))
        self.assertLess(rest.breakdown["lookahead"] + rest.breakdown["energy"], 0.3 * rest.breakdown["energy"])

    def test_red_held_for_its_anchor_brings_energy_then(self):
        s = self.state
        s.turn, s.energy, s.objective_turns = 46, 30, []
        s.tree, s.wisdom_ready, s.wisdom_color = [Fragment(Color.RED, FragType.SPD)] * 8, True, Color.RED
        adv = advise(s, self.cfg)
        hold = next(r for r in adv.ranked if r.hold and r.command.id == "speed")
        self.assertEqual(hold.wait, 2)
        self.assertEqual(la.later_energy(hold, s, self.cfg), {48: 50})
        absorb = next(r for r in adv.ranked if r.absorb == Color.RED and r.command.id == "speed")
        self.assertEqual(la.later_energy(absorb, s, self.cfg), {})
        self.assertIn("red_energy", absorb.breakdown)

    def test_red_energy_is_its_own_term_with_the_same_total(self):
        s = self.state
        s.turn, s.energy = 50, 30
        s.tree, s.wisdom_ready, s.wisdom_color = [Fragment(Color.RED, FragType.SPD)] * 8, True, Color.RED
        adv = advise(s, self.off())
        r = next(r for r in adv.ranked if r.absorb == Color.RED)
        self.assertGreater(r.breakdown["red_energy"], 0)
        self.assertAlmostEqual(r.score, sum(r.breakdown.values()), places=0)

    def test_full_mode_replaces_the_linear_energy(self):
        self.cfg["lookahead"]["mode"] = "full"
        adv = advise(self.state, self.cfg)
        self.assertTrue(all("energy" not in r.breakdown and "lookahead" in r.breakdown for r in adv.ranked))

    def test_fast_enough_for_the_live_panel(self):
        s = self.state
        s.tree, s.wisdom_ready, s.wisdom_color = [Fragment(Color.RED, FragType.SPD)] * 8, True, Color.RED
        adv = advise(copy.deepcopy(s), self.cfg)
        t = time.perf_counter()
        for _ in range(20):
            la.apply(s, self.cfg, copy.deepcopy(adv.ranked))
        self.assertLess((time.perf_counter() - t) / 20, 0.05)

    def test_gm_race_turn_is_forced(self):
        m = la.build(self.state, self.cfg, [])
        self.assertIn(cal.GM_TURN, m.forced)


if __name__ == "__main__":
    unittest.main()
