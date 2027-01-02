import unittest
from dataclasses import replace

from gm import blue, evaluate, pacing, planner, results
from gm.events import EventTracker
from gm.io import load_config
from gm.mechanics import Color, FragType
from gm.state import Command, FragmentIcon, RunState, SupportOnFacility


R = Color.RED


def board(turn, red, activated=False):
    return RunState(turn, {}, 100, mood=5, scenario_id=5, run_id="a",
                    goddess_levels={R: red}, bursts_done=red,
                    activated_wisdom=R if activated else None, absorbed_this_turn=activated)


class HistoryTests(unittest.TestCase):
    def test_confirmed_activations_and_duplicate_refresh(self):
        tracker = EventTracker()
        for state in [board(23, 4), board(24, 4), board(24, 5, True), board(25, 5),
                      board(26, 5), board(26, 5, True), board(26, 5, True), board(27, 5)]:
            tracker.state(state)
            self.assertFalse(state.bursts_lower_bound)
            if state.turn >= 25:
                self.assertEqual(state.year_start_bursts, 5)
        self.assertEqual(state.total_bursts, 6)
        fresh = replace(board(27, 2), run_id="b")
        tracker.state(fresh)
        self.assertEqual(fresh.total_bursts, 2)
        self.assertIsNone(fresh.year_start_bursts)

    def test_missing_history_and_new_year_use(self):
        tracker = EventTracker()
        state = board(73, 5)
        tracker.state(state)
        self.assertTrue(state.bursts_lower_bound)
        self.assertIsNone(results.milestone(state)["wisdoms"])
        for t in (25, 49, 73):
            tracker.state(board(t-1, 3))
            state = board(t, 4, True)
            tracker.state(state)
            self.assertEqual(state.total_bursts, 4)
            self.assertEqual(results.milestone(state)["wisdoms"], 3)


class PacingTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.trial = dict(self.cfg, advisor="experimental")

    def test_promotion_and_rollback(self):
        for cfg in (self.cfg, dict(self.cfg, advisor="stable"), self.trial):
            self.assertTrue(blue.enabled(cfg))
            self.assertTrue(planner.scoring(cfg))
        old = dict(self.cfg, stable_wisdom=False)
        self.assertFalse(blue.enabled(old))
        self.assertFalse(planner.scoring(old))
        self.assertFalse(pacing.rae_enabled(self.cfg))
        self.assertTrue(pacing.rae_enabled(self.trial))
        self.assertFalse(pacing.rae_enabled(dict(self.trial, pacing={"rae": False})))

    def test_actual_year_starts_and_finals(self):
        for turn, n in ((24, 4), (48, 8), (72, 12), (78, 13)):
            self.assertEqual(pacing.pace(turn, 0, False, n, rae=True).burst_deficit, 0)
        self.assertGreater(pacing.pace(73, 0, False, 12, rae=True).burst_deficit, 0)
        for turn, n, deadline in ((32, 5, 37), (56, 9, 61)):
            actual = pacing.pace(turn, 0, False, n, rae=True, year_start=n-1)
            self.assertEqual(actual.deadline, deadline)
            self.assertGreater(pacing.pace(turn, 0, False, n).deadline, deadline)

    def test_flexible_junior_and_scenario_red(self):
        for n in range(3):
            p = pacing.pace(15, 8, True, n, rae=True)
            self.assertEqual(p.deadline, 18)
            self.assertFalse(p.red_tree)
        state = board(23, 2)
        p = pacing.pace(23, 8, True, 2, rae=True)
        self.assertEqual(evaluate.hold_value(R, state, self.trial, p, 1)[0], 0)
        state = board(23, 3)
        p = pacing.pace(23, 8, True, 3, rae=True)
        self.assertEqual(p.deadline, 24)
        self.assertGreater(evaluate.hold_value(R, state, self.trial, p, 1)[0], 0)
        state.turn = 24
        for cmd in (Command("wit", "train"), Command("race", "race", objective=True)):
            self.assertEqual(evaluate.active_value(R, cmd, state, self.trial)[0],
                             evaluate.red_race_bonus(self.trial, state))
            self.assertEqual(evaluate.active_value(R, cmd, state, self.cfg)[0], 0)
        state.turn = 25
        self.assertEqual(evaluate.active_value(R, cmd, state, self.trial)[0], 0)

    def test_guides_are_conditional_and_objectives_do_not_supply_extras(self):
        cmd = Command("speed", "train", supports=[SupportOnFacility(30137, is_ancestors=True)],
                      fragment=FragmentIcon(R, FragType.SPD, 2))
        s = board(69, 3)
        s.commands = [cmd]
        s.objective_turns = [70]
        for turn, filled, needed in ((69, 0, 2), (70, 3, 1), (71, 5, 1)):
            s.turn = turn
            cmd.enabled = turn != 70
            capacity = pacing.guides_capacity(s, 72)
            self.assertEqual(capacity, needed)
            p = pacing.pace(turn, filled, False, 11, rae=True, extra_capacity=capacity)
            self.assertEqual((p.deadline, p.extra_needed), (72, needed))
            self.assertNotEqual(pacing.pace(turn, filled, False, 11, rae=True).deadline, 72)
        cmd.fragment.count = 1
        self.assertEqual(pacing.guides_capacity(s, 72), 0)
        cmd.fragment.count, cmd.fail_rate = 2, 1
        self.assertEqual(pacing.guides_capacity(s, 72), 0)
        s.commands = []
        s.turn = 69
        self.assertEqual(pacing.guides_capacity(s, 72), 0)
