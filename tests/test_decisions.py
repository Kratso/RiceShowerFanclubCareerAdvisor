"""Career decisions on small synthetic boards. No recordings or installed game needed."""
from __future__ import annotations

import json
import unittest
from dataclasses import replace
from types import SimpleNamespace

from gm import decisions, evolution, serialize, skills, targets, viability
from gm.evaluate import Recommendation
from gm.master import Master
from gm.mechanics import Color, Crystal, Fragment, FragType
from gm.state import STATS, Command, FragmentIcon, PendingEvent, RunState

BLUE, RED, YELLOW = Color.BLUE, Color.RED, Color.YELLOW
WIT, SPEED = FragType.WIT, FragType.SPD


def board():
    return RunState(34, dict.fromkeys(STATS, 550), 45)


def training(name, colour, score, energy, n=1):
    cmd = Command(name, "train", {name: 30}, energy=energy,
                  fragment=FragmentIcon(colour, FragType(name), n))
    return Recommendation(cmd, score, energy=energy)


class Choices(unittest.TestCase):
    def setUp(self):
        self.state = board()
        self.a = training("wit", BLUE, 79.4, 10)
        self.b = training("guts", RED, 78.4, -18, 2)
        self.advice = SimpleNamespace(ranked=[self.a, self.b], event=None, race_result=None, races=[])

    def test_close_only_and_no_changes_to_scores_or_commands(self):
        p, actions = serialize._board(self.state, self.advice, {})
        self.assertEqual(p["comparison"], [{"name": "Wit", "edge": "28 more energy"},
                                          {"name": "Guts", "edge": "2 Red fragments"}])
        self.assertEqual([(a["id"], a["score"]) for a in actions], [("wit", 79.4), ("guts", 78.4)])
        self.assertEqual(self.state.tree, [])
        self.assertEqual(json.loads(json.dumps(actions)), actions)
        self.a.score = 93.4
        self.assertNotIn("comparison", serialize._board(self.state, self.advice, {})[0])
        self.advice.ranked = [self.a]
        self.assertNotIn("comparison", serialize._board(self.state, self.advice, {})[0])

    def test_race_runner_up_uses_its_own_grade_and_fit(self):
        self.state.race_bonus = 25
        race = Recommendation(Command("race", "race"), 78, energy=-15)
        self.advice.ranked = [self.a, race]
        self.advice.races = [SimpleNamespace(grade="G1", grade_id=100, fit=.5)]
        p, _ = serialize._board(self.state, self.advice, {})
        self.assertEqual(p["comparison"][1], {"name": "Race", "edge": "~28 SP (G1)"})
        self.advice.races = []
        p, _ = serialize._board(self.state, self.advice, {})
        self.assertNotIn("SP", p["comparison"][1]["edge"])

    def test_energy_cap_and_red_before_action(self):
        self.state.energy = 97
        comp = decisions.comparison(self.state, [self.a, self.b], {})
        self.assertEqual(comp[0]["edge"], "21 more energy")
        use = replace(self.b, absorb=RED)
        hold = replace(self.b, hold=True, wait=2)
        comp = decisions.comparison(replace(self.state, energy=60), [hold, use], {"absorb": {"red_energy": 30}})
        self.assertEqual(comp, [{"name": "Hold", "edge": "saves Wisdom for T36"},
                                {"name": "Absorb", "edge": "30 more energy"}])
        self.assertIsNone(decisions.preview(self.state, use, {}))
        self.assertIsNone(decisions.preview(self.state, hold, {}))

    def test_tree_preview_respects_slot_eight_and_keeps_real_crystals(self):
        self.state.tree = [Fragment(c, WIT) for c in (BLUE, YELLOW, BLUE, YELLOW, RED, BLUE, RED)]
        self.state.crystals = [Crystal(BLUE, SPEED, 3)]
        actual = self.state.tree.copy()
        p, (_, b) = serialize._board(self.state, self.advice, {})
        self.assertEqual(p["comparison"][1]["edge"], "1 Red fragment")
        self.assertEqual(b["fragment"]["count"], 1)
        self.assertFalse(b["fragment"]["x2"])
        self.assertEqual(self.b.command.fragment.count, 2)
        t = b["preview"]
        self.assertEqual(t["filled"], 8)
        self.assertEqual(t["wisdom"], {"ready": True, "probs": {"blue": .5, "red": .5, "yellow": 0}})
        self.assertEqual(t["crystals"][0]["type"], "speed")
        self.assertFalse(t["crystals"][0]["type_guess"])
        self.assertTrue(t["crystals"][3]["type_guess"])
        self.assertNotIn("flat_bonus", t)
        self.assertFalse(self.state.wisdom_ready)
        self.assertEqual(self.state.tree, actual)

    def test_objective_double_and_configured_future_colours(self):
        cmd = Command("race", "race", objective=True, fragment=FragmentIcon(BLUE, WIT))
        race = Recommendation(cmd, 45)
        for future, winner in [(BLUE, BLUE), (RED, RED), (BLUE, BLUE)]:
            after, odds = decisions.preview(self.state, race, {"fragments": {"future_mix": {future.value: 1}}})
            self.assertEqual(len(after.tree), 2)
            self.assertAlmostEqual(odds[winner], 1)
        self.assertEqual(cmd.fragment.count, 1)
        self.state.tree = [Fragment(BLUE, WIT)] * 4
        self.assertAlmostEqual(decisions.preview(self.state, race, {})[1][BLUE], 1)

    def test_hidden_for_ineligible_actions_and_other_screens(self):
        for state in (replace(self.state, absorbed_this_turn=True), replace(self.state, wisdom_ready=True),
                      replace(self.state, tree=[Fragment(BLUE, WIT)] * 8)):
            actions = serialize._board(state, self.advice, {})[1]
            self.assertTrue(all(not a["fragment"] and "preview" not in a for a in actions))
        for kw in (dict(enabled=False), dict(fragment=None), dict(fail_rate=1)):
            self.assertIsNone(decisions.preview(self.state, replace(self.a, command=replace(self.a.command, **kw)), {}))
        for attr in ("event", "race_result"):
            setattr(self.advice, attr, object())
            p, actions = serialize._board(self.state, self.advice, {})
            self.assertNotIn("comparison", p)
            self.assertNotIn("preview", actions[0])
            setattr(self.advice, attr, None)


class Deadlines(unittest.TestCase):
    def setUp(self):
        self.s = board()
        self.m = m = Master()
        # Two G1s on a single date, a route copy and a classic-only leg.
        m.program_info = {1: (3, 11, 2, 100), 2: (3, 11, 2, 100), 3: (2, 5, 2, 100)}
        m.program_course = {1: ("Mile Championship", 1600, 1, 0), 2: ("Japan Cup", 2400, 1, 0),
                            3: ("Tokyo Yushun (Japanese Derby)", 2400, 1, 0)}
        m.program_base = {42: 1}
        self.race = skills.Condition(1, "Win the Mile Championship 2 years in a row", 0, 2)
        self.e = skills.Evolution(99, "Example", 3, [[self.race]], unlocked=True, base_owned=True)
        self.shop = skills.SkillAdvice(100, 100, [], [], "", [self.e])

    def check(self, turn):
        self.s.turn = turn
        return evolution.assess(self.s, self.shop, self.m)[0]

    def test_every_year_needed(self):
        self.assertEqual([self.check(t).status for t in (44, 45, 46, 47)], ["open", "next", "now", "closed"])
        self.race.current = 1
        self.assertEqual(self.check(47).status, "open")
        self.assertIn("Mile Championship", self.check(70).brief)
        self.assertEqual(self.check(71).status, "closed")

    def test_live_entries_fans_and_fixed_route_copies(self):
        self.s.races_on_offer = frozenset([2])
        self.assertEqual(self.check(46).status, "closed")
        self.s.races_on_offer = frozenset([1, 2])
        self.m.program_min_fans[1] = 100
        self.assertEqual(self.check(46).status, "closed")
        self.s.fans = 100
        self.assertEqual(self.check(46).status, "now")
        self.s.objective_programs = {70: 2}
        self.assertEqual(self.check(46).status, "closed")
        self.s.objective_programs = {70: 42}
        self.assertEqual(self.check(46).status, "now")

    def test_race_counts_use_distinct_dates_and_avoid_absolute_claims(self):
        self.race.text = "Win at least 2 G1 races"
        self.assertEqual(self.check(46).status, "now")
        self.assertEqual(self.check(70).status, "unknown")
        self.race.text = "Win at least 2 G1 mile races"
        self.assertEqual(self.check(46).status, "now")
        self.race.text = "Win at least 2 graded races in classic year"
        self.assertEqual(self.check(34).status, "now")

    def test_series_uses_history_and_unknowns_stay_unknown(self):
        self.race.text = "Win the Japanese Derby and Japan Cup"
        self.assertIn("Derby", self.check(34).brief)
        self.assertEqual(self.check(35).status, "closed")
        self.race.current = 1
        self.assertEqual(self.check(70).status, "unknown")
        self.s.race_results = [(34, 3, 1)]
        self.assertEqual(self.check(70).status, "now")
        self.race.text = "Win the Unmapped Race"
        self.race.total, self.race.current = 1, 0
        self.assertEqual(self.check(70).status, "unknown")
        self.race.total = 0
        self.assertEqual(self.check(70).status, "unknown")

    def test_alternatives_and_talent_rank(self):
        alt = skills.Condition(2, "Attain at least 800 Power", 600, 800)
        self.e.groups[0].append(alt)
        self.assertIn("several routes", self.check(46).note)
        self.assertEqual(self.check(47).status, "open")
        alt.current = 800
        self.assertEqual(self.check(46).status, "ready")
        self.e.unlocked = False
        self.assertEqual(self.check(46).status, "locked")
        self.e.unlocked = True
        self.e.groups.append([skills.Condition(3, "Rest at least 7 times", 6, 7)])
        self.assertEqual(self.check(77).status, "now")

    def test_ending_gains_and_last_available_training(self):
        self.race.text, self.race.total = "Attain at least 600 Stamina", 600
        self.race.current = self.s.stats["stamina"] = 500
        self.assertEqual(self.check(76).status, "next")
        self.assertEqual(self.check(77).brief, "Train Stamina")
        self.race.current = self.s.stats["stamina"] = 570
        self.assertEqual(self.check(77).status, "plan")
        self.s.final_phase = True
        self.s.ending_stats_left = 31
        self.assertEqual(self.check(78).status, "plan")
        self.s.ending_stats_left = 0
        self.assertEqual(self.check(78).status, "closed")

    def test_only_exact_trainee_event_choices_raise_story_alerts(self):
        self.race.text = 'Choose "Take it!" in the Career event "A Big Decision"'
        self.race.total = 1
        self.s.event = PendingEvent(1, 1, 2, name="Take it!")
        self.assertEqual(self.check(30).status, "unknown")
        self.s.event.name = "A Big Decision"
        self.assertEqual(self.check(30).status, "event")
        self.s.event.support_card_id = 123
        self.assertEqual(self.check(30).status, "unknown")
        self.s.event.support_card_id, self.s.event.n_choices = 0, 1
        self.assertEqual(self.check(30).status, "unknown")
        self.s.event.n_choices, self.race.current = 2, 1
        self.assertEqual(self.check(30).status, "ready")

    def test_summer_camp_only_and_rest_count(self):
        self.race.text = "Go for Rest & Recreation during summer camp at least 1 time"
        self.race.total = 1
        self.assertEqual(self.check(40).status, "open")
        self.assertEqual(self.check(64).status, "now")
        self.race.text = "Rest at least 7 times"
        self.race.current, self.race.total = 5, 7
        self.s.objective_turns = [77]
        self.assertEqual(self.check(75).status, "now")

    def test_shop_delta_does_not_double_count_tiers_or_unaffordable_lists(self):
        self.race.text, self.race.current = "Obtain at least 2 passive skills", 1
        self.s.final_phase, self.s.learned_skills = True, frozenset([11])
        self.m.skill_meta = {i: SimpleNamespace(group=g, group_rate=r, category=0, abilities=(), tags=())
                             for i, g, r in [(11, 1, 1), (12, 1, 2), (13, 2, 1)]}
        self.shop.end_plan = [skills.SkillOption(12, "Upgrade", 10, 0, 5)]
        self.assertEqual(self.check(78).status, "now")
        self.shop.end_plan.append(skills.SkillOption(13, "Other", 20, 0, 5))
        self.assertEqual(self.check(78).status, "plan")
        self.shop.reserved = 140
        self.assertEqual(self.check(78).status, "now")

    def test_unbought_base_changes_with_goal_list(self):
        self.race.current = 2
        self.e.base_owned, self.e.base, self.e.base_name = False, 8, "Gold skill"
        self.shop.options = [skills.SkillOption(8, "Gold skill", 80, 0, 1)]
        self.s.final_phase = True
        self.assertIn("Buy Gold skill", self.check(78).note)
        self.shop.rules = skills.SkillRules(excluded=frozenset([8]))
        self.assertIn("excluded", self.check(78).note)
        self.shop.rules, self.shop.end_plan = skills.SkillRules(), self.shop.options
        self.assertEqual(self.check(78).status, "plan")


class CareerCheck(unittest.TestCase):
    def setUp(self):
        self.s = board()
        self.s.aptitudes = dict(mile=7, senko=7, turf=7)
        self.goal = targets.Goal("cm", "mile", "senko", "turf", "", event="cm-24")
        cfg = {"goal": {"tt": dict.fromkeys(STATS, 600)}, "stat_pressure": {"enabled": True}}
        self.model = SimpleNamespace(lines={s: SimpleNamespace(projected=800) for s in STATS},
                                     targets=targets.Targets(dict.fromkeys(STATS, 700), 0, "mile", "config", "",
                                                             goal=self.goal), cfg=cfg)

    def rows(self, shop=None):
        data = viability.assess(self.s, self.model, shop)
        return {r["label"]: r for r in data["rows"]}

    def test_pending_and_resolved_second_roll(self):
        self.s.turn, self.s.inspiration_active = 55, True
        self.assertIn("1 inspiration left", self.rows()["Mile S"]["text"])
        self.s.inspirations[55] = []
        self.assertIn("no inspirations left", self.rows()["Mile S"]["text"])
        self.s.aptitudes["mile"] = 8
        self.assertEqual(self.rows()["Mile S"]["level"], "met")
        self.goal.kind = "tt"
        self.assertNotIn("Mile S", self.rows())
        self.s.aptitudes.clear()
        self.goal.kind = "loh"
        self.assertNotIn("Mile S", self.rows())

    def test_projections_are_distinct_from_actual_and_ending_gains(self):
        self.assertEqual(self.rows()["Stats"]["level"], "estimate")
        self.model.lines["wit"].projected = 690
        self.assertIn("Wit −10", self.rows()["Stats"]["text"])
        self.s.final_phase, self.s.ending_stats_left = True, 160
        self.assertEqual(self.rows()["Stats"]["level"], "estimate")
        self.s.stats = dict.fromkeys(STATS, 701)
        self.assertEqual(self.rows()["Stats"]["level"], "met")
        self.s.race_result = object()
        self.assertIsNone(viability.assess(self.s, self.model, None))

    def test_team_trials_alternative_requires_stat_and_aptitude_fit(self):
        self.assertNotIn("Team Trials", self.rows())
        self.s.turn = 56
        self.s.stat_caps = dict.fromkeys(STATS, 1300)
        for line in self.model.lines.values():
            line.projected = 1300
        self.assertIn("Team Trials", self.rows())
        self.s.aptitudes["senko"] = 6
        self.assertNotIn("Team Trials", self.rows())
        self.s.aptitudes["senko"] = 7
        self.model.lines["speed"].projected = 300
        self.assertNotIn("Team Trials", self.rows())

    def test_target_priority_parent_and_veteran_baseline(self):
        rows = [dict(id=i, priority="must", status=status, name="Skill " + str(i))
                for i, status in enumerate(["learned", "hinted", "available", "missing"])]
        rows.append(dict(id=9, name="Bonus", priority="nice", status="missing"))
        shop = dict(targets=dict(rows=rows, unmapped=0), short=0, excluded=[2], options=[], evolutions=[],
                    plan=[dict(id=11, needs=[1])], parent=dict(preset="Pace", complete=True,
                    sparks=dict(parent=dict(must=.75, nice=.25, any_must=.5))))
        roster = [dict(factor_info_array=[{"factor_id": i} for i in [2000101, 2000203, 2000201]])]
        preset = self.model.cfg["parent_goal"] = dict(must=[1], nice=[2, 3])
        preset["roster_best"] = viability.roster_best(preset, roster)
        self.assertEqual(preset["roster_best"], 2)
        data = self.rows(shop)
        for text in ("1/4 learned", "1 missing", "1 excluded", "1 on goal list", "Skill 3"):
            self.assertIn(text, data["Priority skills"]["text"])
        self.assertIn("~1.00 target sparks", data["Pace"]["text"])
        shop["short"] = 23
        data = self.rows(shop)
        self.assertNotIn("Pace", data)
        self.assertIn("23", data["Skill budget"]["text"])
        self.assertNotIn("on goal list", data["Priority skills"]["text"])
