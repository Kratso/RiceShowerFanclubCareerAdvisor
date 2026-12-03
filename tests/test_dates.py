"""Progenitors goddess dates: order (1-3 any order, then 4, then 5) and per-date values."""
from __future__ import annotations

import copy
import unittest
from pathlib import Path

from gm import dates
from gm.io import load_config, load_state
from gm.parse import goddess_dates

ROOT = Path(__file__).resolve().parent.parent


def chara(steps: dict[int, int], card_step: int = 0) -> dict:
    return {"evaluation_info_array": [{"training_partner_id": 3, "story_step": card_step,
                                       "group_outing_info_array": [{"chara_id": c, "story_step": s}
                                                                   for c, s in steps.items()]}]}


class Order(unittest.TestCase):
    def setUp(self):
        self.s = load_state(ROOT / "examples" / "turn_classic_june.json")

    def test_parse_done_set(self):
        self.assertEqual(goddess_dates(chara({9040: 1, 9041: 0, 9042: 1})), {"darley", "byerley"})
        self.assertEqual(goddess_dates(chara({9040: 1, 9041: 1, 9042: 1}, 2)),
                         {"darley", "godolphin", "byerley", "students", "you"})
        self.assertIsNone(goddess_dates({"evaluation_info_array": [{"training_partner_id": 1}]}))

    def test_goddesses_any_order_then_4_then_5(self):
        s = self.s
        s.goddess_dates_done = frozenset({"godolphin"})
        self.assertEqual(set(dates.on_offer(s)), {"darley", "byerley"})
        s.goddess_dates_done = frozenset(dates.GODDESSES)
        self.assertEqual(dates.on_offer(s), ["students"])
        s.goddess_dates_done = frozenset(dates.GODDESSES) | {"students"}
        self.assertEqual(dates.on_offer(s), ["you"])
        s.goddess_dates_done = frozenset(dates.CHAIN)
        self.assertEqual(dates.on_offer(s), [])
        s.goddess_dates_done = None
        self.assertEqual(dates.on_offer(s), [])


class Values(unittest.TestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(load_config(ROOT / "config.yaml"))
        self.s = load_state(ROOT / "examples" / "turn_classic_june.json")
        self.s.conditions = frozenset()

    def test_godolphin_heal_wins_with_a_bad_condition(self):
        s = self.s
        s.goddess_dates_done = frozenset({"darley", "byerley"})
        plain = dates.best_date(s, self.cfg)[1]
        s.conditions = frozenset({6})                      # Practice Poor
        self.assertGreater(dates.best_date(s, self.cfg)[1], plain + 30)

    def test_last_date_is_the_big_one(self):
        s = self.s
        s.goddess_dates_done = frozenset(dates.GODDESSES) | {"students"}
        last = dates.best_date(s, self.cfg)[1]
        s.goddess_dates_done = frozenset(dates.GODDESSES)
        self.assertGreater(last, dates.best_date(s, self.cfg)[1])


if __name__ == "__main__":
    unittest.main()
