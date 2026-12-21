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


def _has_master() -> bool:
    from gm.parse import default_master
    return default_master().available


@unittest.skipUnless(_has_master(), "needs master.mdb (race grades and calendar)")
class GoalObjectives(Base):
    """Fan-count and race-result objectives (Oguri: top 3 in 2 G1s, turns 49-60)."""
    OGURI_G1 = {"kind": "results", "turn": 60, "grade": 100, "place": 3, "count": 2, "since": 48}

    def setUp(self):
        super().setUp()
        self.st.fans = 50000

    def value(self, turn, results=(), offer=(3,), goals=None):
        from gm.evaluate import goal_objective_value
        st = self.at(OGURI, turn, race_results=list(results), races_on_offer=frozenset(offer),
                     run_goals=[dict(g) for g in (goals or [self.OGURI_G1])])
        return goal_objective_value(st, self.cfg)

    def test_g1_counts_toward_it(self):
        v, why = self.value(54)
        self.assertGreater(v, 0)
        self.assertIn("G1", why[0])

    def test_urgency_rises_as_turns_run_out(self):
        self.assertGreater(self.value(59, offer=(74,))[0], self.value(54)[0])

    def test_done_or_past_or_not_g1(self):
        wins = [(54, 3, 1), (56, 4, 2)]
        self.assertEqual(self.value(57, results=wins, offer=(74,))[0], 0)       # 2/2 done
        self.assertEqual(self.value(61, offer=(74,))[0], 0)                     # deadline passed
        self.assertEqual(self.value(54, offer=(13,))[0], 0)                     # Nikkei Sho is G2

    def test_results_before_the_window_dont_count(self):
        early = [(44, 168, 1), (48, 81, 1)]                                     # Classic G1 wins
        self.assertGreater(self.value(54, results=early)[0], 0)

    def test_fans_short(self):
        goal = {"kind": "fans", "turn": 24, "fans": 3000, "since": 12}
        self.st.fans = 1000
        self.assertGreater(self.value(24, offer=(), goals=[goal])[0], 30)     # last turn (+ the year-end race)
        self.assertLess(self.value(20, offer=(), goals=[goal])[0], 1)         # 5 turns for 1 race
        self.st.fans = 5000
        self.assertEqual(self.value(24, offer=(), goals=[goal])[0], 0)


class Helios(Base):
    """Daitaku Helios: Classic Yasuda Kinen + three objective wins; Runaway for a TT front runner."""
    HELIOS = 106501

    def test_classic_yasuda_kinen_counts(self):
        v, why = ch.race_secret_value(RACE, self.at(self.HELIOS, 35, races_on_offer=frozenset({73})), self.cfg)
        self.assertGreater(v, 30)
        self.assertIn("Yasuda Kinen", why[0])

    @unittest.skipUnless(_has_master(), "needs master.mdb (skill conditions)")
    def test_runaway_counts_only_for_a_front_runner(self):
        st = self.at(self.HELIOS, 35)
        front = ch.reward_value({"skill_value": [[202051, 150]]}, st, self.cfg)
        st.card_id = OGURI                       # Oguri's default goal: Pace
        pace = ch.reward_value({"skill_value": [[202051, 150]]}, st, self.cfg)
        self.assertGreater(front, pace)

    def test_default_goal_tt_mile_front(self):
        g = run_goal(self.at(self.HELIOS, 10), self.cfg)
        self.assertEqual((g.kind, g.distance, g.style), ("tt", "mile", "nige"))


class HeliosRunaway(Base):
    """Runaway: the Senior Arima event after the mile sweep, or for winning the Arima without it."""
    HELIOS = 106501
    SWEEP = [(35, 73, 1), (46, 78, 1), (59, 73, 1), (70, 78, 1)]

    def names(self, turn, results):
        return [w for w in ch.race_secret_value(RACE, self.at(self.HELIOS, turn, race_results=results), self.cfg)[1]]

    def test_sweep_race_counts_for_both(self):
        why = self.names(35, [])
        self.assertTrue(any("Party-Loving" in w for w in why) and any("mile sweep" in w for w in why))
        self.assertFalse(any("Arima win" in w for w in why))

    def test_arima_win_only_after_sweep_lost(self):
        self.assertFalse(any("Arima win" in w for w in self.names(72, self.SWEEP)))
        lost = [(35, 73, 2)] + self.SWEEP[1:]
        self.assertTrue(any("Arima win" in w for w in self.names(72, lost)))
