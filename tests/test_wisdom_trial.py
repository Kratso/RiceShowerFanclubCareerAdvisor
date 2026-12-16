import unittest
from types import SimpleNamespace as Obj

from gm.evaluate import Recommendation
from gm.mechanics import Color
from gm.wisdom_trial import rerank


class TrialTests(unittest.TestCase):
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
        choices[0].absorb = Color.YELLOW
        rerank(state, choices)
        self.assertEqual(choices[0].score, 51)
