"""Per-trainee tuning: secret events (race wins, Race Bonus, heals, unlocks, chains), default goal."""
from __future__ import annotations

import copy
import unittest
from pathlib import Path

from gm import characters as ch
from gm.io import load_config, load_state
from gm.master import SkillTags
from gm.state import Command
from gm.targets import Goal, run_goal

ROOT = Path(__file__).resolve().parent.parent
CB, TAISHIN, OGURI = 105701, 105002, 100602
RACE = Command(id="race", kind="race")
INFIRMARY = Command(id="infirmary", kind="infirmary")


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(load_config(ROOT / "config.yaml"))
        self.st = load_state(ROOT / "examples" / "turn_classic_june.json")
        self.st.race_results, self.st.races_on_offer, self.st.conditions = [], frozenset(), frozenset()
        self.st.race_bonus = 25

    def at(self, card, turn, **kw):
        self.st.card_id, self.st.turn = card, turn
        for k, v in kw.items():
            setattr(self.st, k, v)
        return self.st


class WinAll(Base):
    def test_japan_cup_needed_for_exceeding_expectations(self):
        v, why = ch.race_secret_value(RACE, self.at(CB, 46, races_on_offer=frozenset({78, 79})), self.cfg)
        self.assertGreater(v, 20)
        self.assertIn("Japan Cup", why[0])

    def test_not_on_offer_or_other_turn(self):
        self.assertEqual(ch.race_secret_value(RACE, self.at(CB, 46, races_on_offer=frozenset({78})), self.cfg)[0], 0)
        self.assertEqual(ch.race_secret_value(RACE, self.at(CB, 45), self.cfg)[0], 0)

    def test_missed_race_kills_the_event(self):
        self.assertEqual(ch.race_secret_value(RACE, self.at(CB, 48), self.cfg)[0], 0)   # 46 passed, no win

    def test_one_win_left_is_worth_more(self):
        first = ch.race_secret_value(RACE, self.at(CB, 46), self.cfg)[0]
        last = ch.race_secret_value(RACE, self.at(CB, 48, race_results=[(46, 79, 1)]), self.cfg)[0]
        self.assertGreater(last, first)

    def test_lost_race_kills_the_event(self):
        self.assertEqual(ch.race_secret_value(RACE, self.at(CB, 48, race_results=[(46, 79, 3)]), self.cfg)[0], 0)

    def test_scales_with_race_bonus(self):
        low = ch.race_secret_value(RACE, self.at(CB, 46, race_bonus=0), self.cfg)[0]
        high = ch.race_secret_value(RACE, self.at(CB, 46, race_bonus=60), self.cfg)[0]
        self.assertGreater(high, low)

    def test_oguri_needs_all_five(self):
        wins = [(44, 168, 1), (48, 81, 1), (54, 3, 1), (56, 4, 1)]
        self.assertGreater(ch.race_secret_value(RACE, self.at(OGURI, 72, race_results=wins), self.cfg)[0], 0)
        self.assertEqual(ch.race_secret_value(RACE, self.at(OGURI, 72, race_results=wins[1:]), self.cfg)[0], 0)


class WinCount(Base):
    def test_taishin_extra_win_steps_up_tiers(self):
        v, why = ch.race_secret_value(RACE, self.at(TAISHIN, 46), self.cfg)
        self.assertGreater(v, 0)
        self.assertIn("Forever Fervent", why[0])


class Heal(Base):
    def test_practice_poor_before_nikkei_sho(self):
        v, why = ch.infirmary_secret_value(INFIRMARY, self.at(TAISHIN, 50, conditions=frozenset({6})), self.cfg)
        self.assertGreater(v, 20)
        self.assertIn("Practice Poor", why[0])

    def test_no_condition_or_too_late(self):
        self.assertEqual(ch.infirmary_secret_value(INFIRMARY, self.at(TAISHIN, 50), self.cfg)[0], 0)
        self.assertEqual(ch.infirmary_secret_value(
            INFIRMARY, self.at(TAISHIN, 55, conditions=frozenset({6})), self.cfg)[0], 0)
        self.assertEqual(ch.infirmary_secret_value(INFIRMARY, self.at(CB, 50, conditions=frozenset({6})), self.cfg)[0], 0)


class Choices(Base):
    def test_unlock_choice(self):
        self.at(CB, 30)
        self.assertGreater(ch.choice_bonus("A Little Love Story", 2, 2, self.st, self.cfg)[0], 0)
        self.assertEqual(ch.choice_bonus("A Little Love Story", 1, 2, self.st, self.cfg)[0], 0)
        self.assertEqual(ch.choice_bonus("Dance Lesson", 2, 2, self.st, self.cfg)[0], 0)

    def test_chain_steps_get_a_nudge(self):
        self.at(TAISHIN, 8)
        a = ch.choice_bonus("Quest: Help Dismantle the Set!", 1, 2, self.st, self.cfg)[0]
        b = ch.choice_bonus("Quest: Help Dismantle the Set!", 2, 2, self.st, self.cfg)[0]
        self.assertNotEqual(a, b)

    def test_other_trainee_gets_nothing(self):
        self.at(OGURI, 30)
        self.assertEqual(ch.choice_bonus("A Little Love Story", 2, 2, self.st, self.cfg), (0.0, []))


class DefaultGoal(Base):
    def test_oguri_defaults_to_cm23_pace_c_oguri(self):
        g = run_goal(self.at(OGURI, 10), self.cfg)
        self.assertEqual((g.event, g.style, g.variant, g.track), ("cm-23", "senko", "C. Oguri", 10005))

    def test_pick_overrides_default(self):
        g = run_goal(self.at(OGURI, 10), self.cfg, {"type": "loh", "distance": "short", "style": "nige"})
        self.assertEqual((g.kind, g.style, g.variant), ("loh", "nige", ""))

    def test_track_skills_judged_by_event_track(self):
        g = Goal("cm", "middle", "senko", "turf", "", track=10005)
        self.assertEqual(g.hint_relevance(SkillTags(tracks=frozenset({10005})), 0.1), 1.0)
        self.assertEqual(g.hint_relevance(SkillTags(tracks=frozenset({10006})), 0.1), 0.1)


if __name__ == "__main__":
    unittest.main()
