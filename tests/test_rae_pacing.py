import unittest
from unittest.mock import patch

from gm import pacing
from gm.mechanics import Color, wisdom_color_probs
from gm.runlog import Decision
from gm.state import RunState
from tools.rae_pacing import BASE_PACE, cached_probs, compare, observe, rank, study_pace, valid_prefix


class RaePacing(unittest.TestCase):
    def test_exact_probability_cache_includes_future_mix(self):
        for mix in ({Color.BLUE: 1}, {Color.RED: 2, Color.YELLOW: 3, Color.BLUE: 4}):
            tree = [Color.RED, Color.YELLOW]
            expected = wisdom_color_probs(tree, mix)
            cached_probs(tree, mix).clear()
            self.assertEqual(cached_probs(tree, mix), expected)

    def test_schedule_does_not_spend_third_tree_on_december(self):
        for uses, deadline in enumerate((8, 13, 18, 24)):
            p = study_pace(21, 8, True, uses, True, starts={1: 0}, rae=True)
            self.assertEqual(p.deadline, deadline)
            self.assertEqual(p.red_tree, uses == 3)
        p = study_pace(9, 8, True, 1, starts={1: 0}, rae=True, flexible=True)
        self.assertEqual(p.deadline, 18)

    def test_comparison_separates_timing_and_action(self):
        r = dict(career=1, ready=True, player="absorb red + wit",
                 a_pick="absorb red + speed", b_pick="absorb red + wit",
                 a_slots=0, b_slots=0, a_risk=0, b_risk=0, a_deadline=24, b_deadline=24)
        row = compare([r, dict(r, player="hold + wit", b_pick="hold + rest")], "a", "b")
        self.assertEqual((row["gains"], row["losses"], row["changed"]), (1, 0, 2))
        self.assertEqual((row["reference_timing"], row["variant_timing"]), (1, 2))
        self.assertEqual(row["careers_changed"], 1)

    def test_history_only_changes_the_year_clock(self):
        for t, start, deadline in ((35, 4, 37), (58, 8, 61)):
            actual = study_pace(t, 8, True, start+1, starts={1+(t-1)//24: start}, rae=False)
            current = pacing.pace(t, 8, True, start+1)
            self.assertEqual(actual.deadline, deadline)
            self.assertEqual(current.deadline, deadline+5)
            self.assertEqual(actual.burst_deficit, current.burst_deficit)

    def test_next_tree_across_boundary(self):
        # A T48 pop is still in Classic. A T49 pop belongs to Senior.
        for t, count in ((49, 8), (50, 9)):
            p = study_pace(t, 0, False, count, starts={2: 4}, rae=True)
            self.assertEqual(p.deadline, 61)

    def test_final_stretch_does_not_restart_senior(self):
        for rae, target in ((True, 13), (False, 12.5)):
            deficits = [study_pace(t, 0, False, 11, starts={}, rae=rae).burst_deficit
                        for t in range(72, 79)]
            self.assertEqual(deficits, sorted(deficits))
            self.assertEqual(deficits[-1], target-11)

    def test_raw_effect_repeats_and_cap(self):
        run, raw = {}, {}
        for t in range(1, 8):
            s = RunState(t, {}, 80)
            s.goddess_levels[Color.RED] = min(5, t-1)
            run[t] = Decision(1, t, s, "wit", Color.RED)
            packet = dict(chara_info=dict(single_mode_chara_id=1, turn=t),
                          venus_data_set=dict(venus_chara_info_array=[dict(chara_id=9040, venus_level=5)],
                                              venus_spirit_active_effect_info_array=[
                                                  dict(chara_id=9040, begin_turn=t),
                                                  dict(chara_id=9041, begin_turn=t-1)]))
            observe(packet, raw)
            observe(packet, raw)
        self.assertEqual(len(raw["1"]["active"]), 7)
        self.assertEqual(valid_prefix(run, raw["1"]), (7, "gap"))
        raw["1"]["active"][6] = "blue"
        self.assertEqual(valid_prefix(run, raw["1"]), (5, "activation"))
        del run[4]
        self.assertEqual(valid_prefix(run, raw["1"]), (3, "gap"))

    def test_experiment_is_scoped(self):
        d = Decision(1, 24, RunState(24, {}, 80), "wit")
        with patch("tools.rae_pacing.evaluate.advise", side_effect=ValueError):
            with self.assertRaises(ValueError):
                rank(d, {"pacing": {}}, "rae", 3, {})
        self.assertIs(pacing.pace, BASE_PACE)
