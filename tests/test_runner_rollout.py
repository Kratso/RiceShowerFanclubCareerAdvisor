import random
import unittest
from unittest.mock import patch

try:
    import numpy as np
except ModuleNotFoundError:
    raise unittest.SkipTest("The optional offline runner study needs NumPy")

from gm.io import load_config
from gm.mechanics import Color, Fragment, FragType
from gm.state import STATS, Command, FragmentIcon, RunState
from tools import runner_rollout as sim
from tools import rollout_report as report
from tools import promotion_benchmark as promotion


def state():
    return RunState(turn=10, stats=dict.fromkeys(STATS, 300), energy=80,
                    commands=[Command("speed", "train", {"speed": 20}, sp=10, energy=-20,
                                      fragment=FragmentIcon(Color.RED, FragType.SPD, 2))])


class RolloutTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(sim, "CONFIG", load_config())
        p.start()
        self.addCleanup(p.stop)

    def test_promotion_checks_distinguish_uses_and_partial_trees(self):
        stats = dict(speed=900, power=600, wit=600, stamina=500, guts=499)
        checks = {24: (3, 4, {}), 48: (7, 8, stats), 72: (12, 0, {}), 78: (13, 0, {})}
        self.assertEqual(promotion.milestones(checks),
                         dict(vf=1, charles=1, charles_all=0, pace24=0, pace48=0, pace72=1, pace78=1))
        checks[24] = (3, 3, {})
        stats["guts"] = 500
        self.assertEqual(promotion.milestones(checks)["vf"], 0)
        self.assertEqual(promotion.milestones(checks)["charles_all"], 1)

    def test_first_live_change_uses_refresh_and_skips_unseen_board(self):
        ready = dict(stable="absorb blue + speed", experimental="absorb blue + wit", pop="blue")
        same = dict(ready, post=dict(stable="speed", experimental="speed"))
        blue = dict(ready, post=dict(stable="speed", experimental="wit"))
        self.assertEqual(sim.split(dict(turns={6: blue, 5: same, 2: ready, 8: blue})), 6)
        self.assertIsNone(sim.split(dict(turns={5: same, 6: ready})))

    def test_tree_merge_then_spend_does_not_award_fragments(self):
        s = state()
        for _ in range(9):
            sim.add_shard(s, Fragment(Color.RED, FragType.SPD), random.Random(5))
        self.assertEqual((len(s.tree), len(s.crystals), s.wisdom_color), (8, 6, Color.RED))
        original = sim.copy(s)
        s = sim.activate(s, original, None, 78, False)
        self.assertEqual(s.goddess_levels[Color.RED], 1)
        self.assertEqual(s.energy, 100)
        self.assertEqual(len(original.tree), 8)
        sim.advance(s, s.commands[0], None, {}, 78, 0)
        self.assertEqual(s.tree, [])
        self.assertFalse(s.wisdom_ready)
        self.assertEqual(s.total_bursts, 1)

    def test_no_mutating_the_source_board_or_cross_branch_leakage(self):
        orig = state()
        s = sim.copy(orig)
        sim.advance(s, s.commands[0], None, {}, 80, 0)
        self.assertEqual((len(s.tree), s.stats["speed"], s.energy), (2, 320, 60))
        self.assertEqual((len(orig.tree), orig.stats["speed"], orig.energy), (0, 300, 80))
        other = sim.copy(orig)
        other.energy = 20
        sim.new_board(other, orig, 80)
        self.assertGreater(other.commands[0].fail_rate, orig.commands[0].fail_rate)
        self.assertEqual(orig.commands[0].fail_rate, 0)

    def test_failure_drops_no_fragments(self):
        s = state()
        s.commands[0].fail_rate = 1
        _, success = sim.advance(s, s.commands[0], None, {}, 77, 0)
        self.assertFalse(success)
        self.assertEqual((s.tree, s.skill_pts), ([], 0))

    def test_environment_omits_own_career_and_red_bonus_once(self):
        pool = {(k, 10): [(1, (100,) * 7), (2, (2,) * 7)] for k in ("background", "race", "optional")}
        env = sim.environment(pool, 1)
        self.assertEqual(env["race", 10]["speed"], 2)
        self.assertEqual(sim.event(env, 48, "race", True)["sp"], 62)
        self.assertEqual(sim.event(env, 48, "race", False)["sp"], 2)

    def test_shocks_keyed_to_turn_and_channel(self):
        value = sim.random_stream(42, 17, "fail").random()
        sim.random_stream(42, 17, "tree").random()
        self.assertEqual(value, sim.random_stream(42, 17, "fail").random())
        self.assertNotEqual(value, sim.random_stream(42, 18, "fail").random())

    def test_same_policy_has_zero_paired_gap(self):
        same = {"results": [{}, {"rank_score": 22000}, {"rank_score": 22000}]}
        np.testing.assert_array_equal(report.uncertainty([[same, same], [same, same]], "rank_score"), [0, 0])
