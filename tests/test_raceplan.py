"""Fan gates on the race list, the main action and future career deadlines."""
import unittest
from unittest.mock import patch

from gm import evaluate, racelist
from gm.master import Master
from gm.state import Command, RunState


class FanPlanning(unittest.TestCase):
    def setUp(self):
        self.master = Master()
        patcher = patch("gm.parse.default_master", return_value=self.master)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = RunState(turn=19, stats={}, energy=70, fans=400,
                              commands=[Command(id="race", kind="race"), Command(id="rest", kind="rest")],
                              races_on_offer=frozenset({1, 2, 3}))
        self.program(1, 19, 400, 400, 600)
        self.program(2, 19, 300, 350, 599)
        self.program(3, 19, 100, 401, 9000)
        self.program(4, 20, 100, 1000, 5000)

    def program(self, pid, turn, grade, gate, payout):
        m = self.master
        m.program_info[pid] = (1, (turn + 1) // 2, 2 - turn % 2, grade)
        m.program_min_fans[pid] = gate
        m.program_course[pid] = (f"Race {pid}", 1600, 1, pid)
        m.fan_counts[pid] = {1: payout}

    def test_exact_gate_and_all_locked_in_both_engines(self):
        for advisor in ("stable", "experimental"):
            with self.subTest(advisor=advisor):
                self.state.fans = 349
                advice = evaluate.advise(self.state, {"advisor": advisor})
                self.assertEqual(advice.races, [])
                self.assertNotIn("race", [r.command.kind for r in advice.ranked])
                self.state.fans = 400
                advice = evaluate.advise(self.state, {"advisor": advisor})
                self.assertEqual({r.program for r in advice.races}, {1, 2})
                self.assertIn("race", [r.command.kind for r in advice.ranked])

    def test_only_the_setup_race_unlocks_both_kinds_of_goal(self):
        for goal in (dict(kind="results", grade=100, place=3, count=1), dict(kind="fans", fans=6000)):
            self.state.run_goals = [dict(goal, since=12, turn=20)]
            ranked = racelist.rank_races(self.state, {})
            self.assertEqual([r.program for r in ranked], [1, 2])
            self.assertNotIn("objective_goal", ranked[1].bonuses)
            score, reasons = evaluate.race_value(self.state.commands[0], self.state, {})
            self.assertGreater(score["objective_goal"], 400)
            self.assertEqual(score["objective_goal"], ranked[0].bonuses["objective_goal"])
            self.assertTrue(any("Race 1" in reason for reason in reasons))
            self.state.fans = 399
            self.assertEqual(evaluate.goal_objective_value(self.state, {})[0], 0)
            self.state.fans = 400

    def test_one_result_per_turn_and_no_retroactive_unlock(self):
        self.program(5, 20, 100, 1000, 6000)
        self.state.run_goals = [dict(kind="results", grade=100, place=3, count=2, since=12, turn=20)]
        self.assertEqual(evaluate.goal_objective_value(self.state, {})[0], 0)
        self.state.fans = 401
        self.assertEqual(set(evaluate.goal_objective_values(self.state, {})), {3})

    def test_low_payout_does_not_finish_fan_goal(self):
        self.state.run_goals = [dict(kind="fans", fans=1000, since=12, turn=19)]
        self.assertEqual(set(evaluate.goal_objective_values(self.state, {})), {1})

    def test_deck_bonus_changes_access_and_deadline_in_both_engines(self):
        self.master.program_min_fans[4] = 1300
        self.master.fan_counts[1].update({2: 240, 3: 150, 4: 90, 6: 54, 8: 42, 12: 18})
        cfg = {"goal": {"type": "tt"}, "races": {"fan_goal": {19: 5000}, "fan_value_per_1000": 10}}
        for advisor in ("stable", "experimental"):
            for goal in (dict(kind="results", grade=100, place=3, count=1), dict(kind="fans", fans=8800)):
                with self.subTest(advisor=advisor, goal=goal):
                    self.state.run_goals = [dict(goal, since=12, turn=20)]
                    self.state.fan_bonus = None
                    self.assertEqual(evaluate.goal_objective_values(self.state, cfg), {})
                    self.state.fan_bonus = 50  # 400 + 900 unlocks tomorrow's 7,500 fans
                    advice = evaluate.advise(self.state, {**cfg, "advisor": advisor})
                    self.assertEqual([r.program for r in advice.races], [1, 2])
                    self.assertNotIn("objective_goal", advice.races[1].bonuses)
                    race = next(r for r in advice.ranked if r.command.kind == "race")
                    self.assertGreater(race.breakdown["objective_goal"], 400)
                    loss = (5 * 360 + 4 * 225 + 2 * 135 + 81 + 63 + 2 * 27) / 15
                    expected = 1.07 * (.85 * 900 + .15 * loss)
                    self.assertAlmostEqual(advice.races[0].bonuses["fans"], expected / 100)
                    self.assertEqual(race.breakdown["fans"], round(expected / 100, 1))
                    self.assertTrue(any(f"{expected:.0f} fans expected" in r and "963 for 1st" in r
                                        and "+50% Fan Bonus" in r for r in race.reasons))
                    self.assertEqual(self.state.fans, 400)

    def test_scoring_uplift_cannot_unlock_a_race_or_complete_a_goal(self):
        self.state.races_on_offer = frozenset({1, 3})
        self.master.program_min_fans[4] = 1001
        cfg = {"goal": {"type": "tt"}, "races": {"entry": {"win_prob": 1}, "fan_goal": {19: 5000},
                                                  "fan_value_per_1000": 10}}
        for goal in (dict(kind="results", grade=100, place=3, count=1, turn=20),
                     dict(kind="fans", fans=1001, turn=19)):
            self.state.run_goals = [dict(goal, since=12)]
            ranked = racelist.rank_races(self.state, cfg)
            self.assertEqual([r.program for r in ranked], [1])
            self.assertAlmostEqual(ranked[0].bonuses["fans"], 6.42)
            self.assertNotIn("objective_goal", ranked[0].bonuses)

    def test_non_win_value_and_missing_finish_fallback(self):
        self.state.fan_bonus = 50
        payouts = {1: 1000, 2: 400, 3: 250, 4: 150, 6: 90, 8: 70, 12: 30}
        expected, win = racelist.expected_fans(self.state, payouts, 0, 0)
        self.assertAlmostEqual(expected, 352 * 1.07)
        self.assertAlmostEqual(win, 1500 * 1.07)
        cfg = {"goal": {"type": "tt"}, "races": {"entry": {"win_prob": 0}, "fan_goal": {19: 5000},
                         "fans_per_race": 1000, "fan_value_per_1000": 10}}
        self.state.races_on_offer = frozenset()
        score, _ = evaluate.race_value(self.state.commands[0], self.state, cfg)
        self.assertAlmostEqual(score["fans"], 15 * .2346 * 1.07)

    def test_non_tt_scores_deadline_without_generic_fan_bonus(self):
        self.state.run_goals = [dict(kind="fans", fans=1000, since=12, turn=19)]
        for mode in ("cm", "loh"):
            cfg = {"goal": {"type": mode}, "races": {"fan_goal": {19: 5000}, "fan_value_per_1000": 10}}
            advice = evaluate.advise(self.state, cfg)
            self.assertGreater(advice.races[0].bonuses["objective_goal"], 400)
            self.assertTrue(all("fans" not in o.bonuses for o in advice.races))
            self.assertFalse(any("unique skill pace" in r for o in advice.races for r in o.reasons))
            with patch.object(self.state, "races_on_offer", frozenset()):
                score, _ = evaluate.race_value(self.state.commands[0], self.state, cfg)
                self.assertNotIn("fans", score)

    def test_tt_stops_at_next_unique_threshold_and_respects_panel_override(self):
        from gm.targets import targets_from_entry
        cfg = {"goal": {"type": "cm"}, "races": {"fan_goal": {1: 150000}, "fan_value_per_1000": 2}}
        s = self.state
        for card, limits in [(100101, (60000, 70000, 120000)), (104601, (40000, 60000, 80000))]:
            s.card_id = card
            for turn, limit in zip((50, 54, 71), limits):
                s.turn, s.fans = turn, limit - 100
                targets = targets_from_entry(s, cfg, {"goal": {"type": "tt"}}, "override", "test", None)
                evaluate.advise(s, cfg, targets=targets)
                self.assertEqual(evaluate.fan_shortfall(s, cfg), 100)
                s.fans = limit
                self.assertEqual(evaluate.fan_shortfall(s, cfg), 0)
        s.turn, s.fans = 72, 0
        evaluate.advise(s, cfg, targets=targets)
        self.assertEqual(evaluate.fan_shortfall(s, cfg), 0)

    def test_automatic_race_uses_deck_bonus_once(self):
        self.state.turn = 24
        self.state.races_on_offer = frozenset({1})
        self.state.fan_bonus = 50
        self.program(2601, 24, 1000, 0, 700)
        goal = dict(kind="fans", fans=2350, since=12, turn=24)  # 400 + 900 + 1050
        self.state.run_goals = [goal]
        self.assertGreater(evaluate.goal_objective_value(self.state, {})[0], 400)
        goal["fans"] += 1
        self.assertEqual(evaluate.goal_objective_value(self.state, {})[0], 0)
