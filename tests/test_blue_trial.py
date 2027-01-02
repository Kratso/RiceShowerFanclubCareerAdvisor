import json
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from gm import blue, evaluate as ev
from gm.io import load_config
from gm.master import ANY_SKILL, no_master, SkillMeta
from gm.mechanics import Color, Fragment, FragType, tree_flat_bonus
from gm.parse import parse_response
from gm.state import Command, RunState, SupportOnFacility as Card
from tools.blue_replay import configs, replay
from gm.runlog import Decision
from gm.wisdom_trial import rerank


class BlueTrialTests(unittest.TestCase):
    def setUp(self):
        self.master = no_master()
        master = patch("gm.parse.default_master", return_value=self.master)
        master.start()
        self.addCleanup(master.stop)
        self.cfg = load_config()
        self.cfg["advisor"] = "experimental"
        self.cfg["hints"]["costs"] = {1: 200, 2: 200}
        self.s = RunState(turn=32, stats={}, energy=70, wisdom_color=Color.BLUE, wisdom_ready=True,
                          tree=[Fragment(Color.BLUE, FragType.SPD)] * 8, run_id="run")
        self.card = Card(1, card_type="speed", hint_levels=3, hint_pool=((1, ANY_SKILL),))
        self.anc = Card(30137, card_type="group", is_ancestors=True, bond=80)
        self.cmd = Command("speed", "train", supports=[self.card], gains={"speed": 10})
        self.s.commands = [self.cmd, Command("wit", "train", gains={"wit": 30})]

    def test_discount_and_first_access_separate(self):
        v, _ = blue.rewards(self.cmd, self.s, self.cfg)
        self.assertAlmostEqual(v["hints"], .7 * 60 * ev.sp_weight(self.s, self.cfg))
        self.assertEqual(v["blue_unlock"], 3)
        self.master.skill_meta[1] = SkillMeta(1, 123, 1, 1, frozenset(), 0, "", ())
        self.master.skill_cost[1] = 200
        self.master.card_skill_set[self.s.card_id] = [(1, 0)]
        offered, _ = blue.rewards(self.cmd, self.s, self.cfg)
        self.assertNotIn("blue_unlock", offered)
        self.assertEqual(v["hints"], offered["hints"])

    def test_only_extra_discount_is_scaled(self):
        self.cmd.supports = [self.card, replace(self.card, card_id=2, hint_pool=((2, ANY_SKILL),))]
        unit = 60 * ev.sp_weight(self.s, self.cfg)
        for count in (0, 1, 2):
            for i, card in enumerate(self.cmd.supports):
                card.has_hint = i < count
            v, _ = blue.rewards(self.cmd, self.s, self.cfg)
            self.assertAlmostEqual(v["hints"], unit * (1.7 if count else 1.4))
        self.s.skill_hints[1] = 5
        self.s.learned_skills = frozenset({2})
        self.assertEqual(blue.rewards(self.cmd, self.s, self.cfg)[0]["hints"], 0)

    def test_stat_reward_and_board_count_once(self):
        self.cmd.supports = [Card(i, card_type="speed", hint_stats={"speed": 6}) for i in (1, 2)]
        self.s.sp_bonus_on_board = 4
        v, _ = blue.rewards(self.cmd, self.s, self.cfg)
        expected = ev.gains_value({"speed": 30, "power": 4}, self.s, self.cfg)
        expected -= ev.gains_value(self.cmd.gains, self.s, self.cfg)
        self.assertAlmostEqual(v["active"], expected + 44 * ev.sp_weight(self.s, self.cfg))
        self.assertEqual(v["hints"], 0)
        self.cmd.fail_rate = .25
        risky, _ = blue.rewards(self.cmd, self.s, self.cfg)
        for k in v:
            self.assertAlmostEqual(risky[k], .75 * v[k])

    def test_progenitors_once_and_only_when_unlocked(self):
        self.cmd.supports = [self.anc]
        self.s.goddess_outings_done = 0
        self.s.goddess_outing_open = False
        for done, opened, passion in ((0, False, 0), (0, True, 14), (5, False, 14), (None, True, 14*.46)):
            self.s.goddess_outings_done, self.s.goddess_outing_open = done, opened
            v = ev.score_command(self.cmd, self.s, self.cfg, Color.BLUE, 1, absorb_blue=True).breakdown
            self.assertEqual(v["active"], 0)
            self.assertEqual(v["hints"], 0)
            self.assertGreater(v["blue_event"], 0)
            self.assertNotIn("ancestors", v)
            self.assertEqual(v.get("pure_passion", 0), round(passion, 1))
        self.s.conditions = frozenset({ev.PURE_PASSION})
        self.assertNotIn("pure_passion", blue.rewards(self.cmd, self.s, self.cfg)[0])
        self.s.conditions = frozenset()
        self.s.turn = 77
        self.assertNotIn("pure_passion", blue.rewards(self.cmd, self.s, self.cfg)[0])

    def test_refreshed_packet_keeps_bonus_but_spends_tree(self):
        path = Path(__file__).parent / "fixtures/t08_event_good_karma.json"
        packet = json.loads(path.read_text(encoding="utf-8"))
        before = parse_response(packet, self.master)
        venus = packet.get("data", packet)["venus_data_set"]
        venus["venus_spirit_active_effect_info_array"] = [{"begin_turn": 8, "chara_id": 9041}]
        post = parse_response(packet, self.master)
        self.assertTrue(post.absorbed_this_turn)
        self.assertFalse(post.tree or post.wisdom_ready or post.sp_bonus_on_board)
        self.assertEqual(post.blue_bonus, tree_flat_bonus(before.tree, before.crystals))
        self.assertTrue(sum(post.blue_bonus.values()))
        self.cmd.supports = [replace(self.card, has_hint=True)]
        v = ev.score_command(self.cmd, post, self.cfg, None, 1)
        self.assertGreater(v.breakdown["active"], 0)
        self.assertAlmostEqual(v.breakdown["hints"], round(.7 * 60 * ev.sp_weight(post, self.cfg), 1))
        self.assertEqual(v.breakdown["fragments"], 0)
        self.assertIsNone(v.absorb)

    def test_stable_and_ordinary_training_unchanged(self):
        modes = configs(self.cfg)
        stable = modes["stable"]
        old = modes["previous"]
        self.assertFalse(blue.enabled(stable))
        self.assertFalse(blue.enabled(old))
        self.assertEqual(ev.active_value(Color.BLUE, self.cmd, self.s, stable),
                         ev.active_value(Color.BLUE, self.cmd, self.s, old))
        for mode in modes.values():
            self.assertEqual(ev.score_command(self.cmd, self.s, mode, None, 1),
                             ev.score_command(self.cmd, self.s, stable, None, 1))
        self.assertEqual(ev.active_value(Color.BLUE, Command("rest", "rest"), self.s, self.cfg), (0., []))
        for color in (Color.RED, Color.YELLOW):
            self.assertEqual(ev.active_value(color, self.cmd, self.s, self.cfg),
                             ev.active_value(color, self.cmd, self.s, old))

    def test_ready_and_refreshed_replayed_separately(self):
        post = replace(self.s, activated_wisdom=Color.BLUE, wisdom_ready=False, wisdom_color=None,
                       absorbed_this_turn=True, tree=[], blue_bonus={"speed": 8})
        d = Decision(1, self.s.turn, self.s, "speed", Color.BLUE)
        rows, options = replay([(d, post)], self.cfg)
        self.assertEqual([r["player"] for r in rows], ["absorb blue + speed", "speed"])
        for stage, label in (("ready", d.label), ("refreshed", d.action)):
            current = next(r for r in options if r["stage"] == stage and r["label"] == label
                           and r["mode"] == "experimental")
            self.assertGreater(current["active"], 0)
        self.assertFalse(any(r["active"] for r in options if r["stage"] == "refreshed"
                             and r["mode"] in ("stable", "previous")))

    def test_wait_on_goal_uses_trial_rewards(self):
        race = Command("race", "race", objective=True)
        self.s.commands = [race]
        self.s.objective_turns = [self.s.turn]
        for cfg, base in ((configs(self.cfg)["observed_wait"], blue.race_wait_value(self.s, self.cfg)),
                          (self.cfg, 58.9),
                          (configs(self.cfg)["previous"], 58.9)):
            hold = ev.Recommendation(race, 10, {"wait": 0}, hold=True)
            rerank(self.s, [hold, ev.Recommendation(race, 30, absorb=Color.BLUE)], cfg)
            self.assertAlmostEqual(hold.score, 10 + .5 * .9 * base, places=5)

    def test_increment_matches_replacement(self):
        self.cmd.supports += [self.anc]
        self.s.goddess_outings_done = 2
        self.cmd.fail_rate = .1
        normal = ev.score_command(self.cmd, self.s, self.cfg, None, 1)
        activated = ev.score_command(self.cmd, self.s, self.cfg, None, 1, absorb_blue=True)
        increment, _ = ev.active_value(Color.BLUE, self.cmd, self.s, self.cfg)
        self.assertAlmostEqual(activated.score - normal.score, increment, delta=.11)
