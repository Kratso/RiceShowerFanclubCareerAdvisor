import unittest

from gm.events import EventTracker
from gm.inspiration import inspiration_panel
from gm.master import no_master
from gm.parse import parse_response


class InspirationTests(unittest.TestCase):
    def setUp(self):
        self.tracker = EventTracker()
        self.factors = [{"factor_id": 103}]
        self.roster = [
            dict(trained_chara_id=i, factor_info_array=self.factors,
                 succession_chara_array=[dict(position_id=p, factor_info_array=self.factors)
                                         for p in (10, 20)])
            for i in (7, 8)]

    def feed(self, turn, run=1, **fields):
        state = parse_response(dict(chara_info=dict(turn=turn, single_mode_chara_id=run),
                                    home_info={}, **fields), no_master())
        self.tracker.state(state)
        return state

    def panel(self, state):
        return inspiration_panel(state, (1001, 7, 8), self.roster)

    def test_two_rolls_and_new_career(self):
        pending = self.panel(self.feed(31, unchecked_event_array=[dict(succession_event_info={"effect_type": 1})]))
        self.assertTrue(pending["active"])
        self.assertEqual([r["status"] for r in pending["rolls"]], ["pending", "upcoming"])
        for turn, pos in [(31, 11), (55, 22)]:
            result = self.feed(turn, event_effected_factor_array=[
                dict(position=pos, factor_info_array=self.factors)])
            self.assertTrue(result.inspiration_active)
            history = self.panel(self.feed(turn))
            self.assertFalse(history["active"])
            self.assertEqual(history["total"], 6)
            self.assertEqual(history["eligible"], 0)
        self.assertEqual([r["hits"] for r in history["rolls"]], [[(11, 103)], [(22, 103)]])
        self.assertFalse(self.feed(1, run=2).inspirations)

    def test_blue_hits_remain_visible_but_do_not_affect_rates(self):
        self.factors.append({"factor_id": 3302})
        panel = self.panel(self.feed(31, event_effected_factor_array=[
            dict(position=10, factor_info_array=self.factors),
            dict(position=11, factor_info_array=[{"factor_id": 103}])]))
        self.assertEqual((panel["total"], panel["eligible"]), (12, 6))
        self.assertEqual(len(panel["rolls"][0]["hits"]), 3)
        self.assertEqual(panel["rolls"][0]["counted"], 1)

    def test_missing_roster_and_first_roll(self):
        self.roster.pop()
        panel = self.panel(self.feed(55, event_effected_factor_array=[
            dict(position=20, factor_info_array=[{"factor_id": 202}])]))
        self.assertIsNone(panel["total"])
        self.assertEqual(panel["rolls"][0]["status"], "unrecorded")
        self.assertEqual(panel["rolls"][1]["hits"], [(20, 202)])
