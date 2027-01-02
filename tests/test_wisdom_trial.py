import unittest
from pathlib import Path
from types import SimpleNamespace as Obj

from gm.evaluate import Recommendation, advise
from gm.io import load_config, load_state
from gm.mechanics import Color
from gm.state import Command
from gm.wisdom_trial import rerank


class TrialTests(unittest.TestCase):
    def test_promoted_recovery_and_completion_and_rollback(self):
        root = Path(__file__).resolve().parents[1]
        cfg = load_config(root / "config.yaml")
        state = load_state(root / "examples/turn_classic_june.json")
        state.commands = [Command("rest", "rest"), Command("outing", "outing"),
                          Command("outing:goddess", "outing"), Command("wit", "train", energy=5)]
        state.energy = state.max_energy - 6  # recovery is clipped to the available space
        for turn, done in ((36, 4), (77, 3), (77, 4)):
            state.turn, state.goddess_outings_done = turn, done
            original = advise(state, dict(cfg, advisor="stable", stable_wisdom=False)).ranked
            stable = advise(state, dict(cfg, advisor="stable")).ranked
            prior = dict(cfg, advisor="experimental", pacing=dict(cfg["pacing"], rae=False))
            self.assertEqual(stable, advise(state, prior).ranked)
            self.assertEqual(stable, advise(state, cfg).ranked)
            trial = {r.command.id: r for r in stable}
            for old in original:
                new = trial[old.command.id]
                if turn == 36 and old.command.kind in ("rest", "outing"):
                    delta = old.breakdown["energy"] / 2
                    self.assertGreater(delta, 0)
                    self.assertEqual(new.breakdown["recovery"], delta)
                    self.assertAlmostEqual(new.score, old.score + delta)
                elif turn == 77 and done == 4 and old.command.id == "outing:goddess":
                    self.assertEqual(old.breakdown["outings"], 150)
                    self.assertEqual(new.breakdown["outings"], 75)
                    self.assertAlmostEqual(new.score, old.score - 75)
                    self.assertNotIn("must go now", str(new.reasons))
                else:
                    self.assertEqual(new, old)

    def test_race_credit(self):
        cmd = Obj(enabled=True, objective=True, kind="race")
        state = Obj(turn=60, commands=[cmd], objective_turns=[60], wisdom_ready=True,
                    wisdom_color=Color.BLUE, energy=30)
        choices = [Recommendation(cmd, 92.5, absorb=Color.BLUE),
                   Recommendation(cmd, 68.8, {"hold_cost": -22.4, "wait": 0}, hold=True)]
        rerank(state, choices)
        self.assertTrue(choices[0].hold)
        self.assertAlmostEqual(choices[0].score, 95.305)

    def test_recovery_after_energy_rerank(self):
        cmd = Obj(enabled=True, objective=False, kind="rest")
        state = Obj(turn=33, commands=[cmd], objective_turns=[34], wisdom_ready=True,
                    wisdom_color=Color.YELLOW, energy=25)
        choices = [Recommendation(cmd, 51, absorb=Color.YELLOW),
                   Recommendation(cmd, 50, {"energy": 20, "wait": 15}, hold=True)]
        rerank(state, choices)
        self.assertTrue(choices[0].hold)
        self.assertEqual(choices[0].score, 55)

    def test_red_and_end(self):
        cmd = Obj(enabled=True, objective=False, kind="train")
        state = Obj(turn=59, commands=[cmd], objective_turns=[60], wisdom_ready=True,
                    wisdom_color=Color.RED, energy=25)
        choices = [Recommendation(cmd, 51, {"energy": 20}, absorb=Color.RED)]
        rerank(state, choices)
        self.assertEqual(choices[0].score, 51)
        state.turn = 77
        state.goddess_outings_done = None
        choices[0].absorb = Color.YELLOW
        rerank(state, choices)
        self.assertEqual(choices[0].score, 51)
