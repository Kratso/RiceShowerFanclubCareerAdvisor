"""Milestone 3 (scorer v2): absorb composites, bugs, value terms, and the compare harness.

Real-packet fixtures (tests/fixtures/, formula fallback, no master.mdb needed) where the
rule shows up in the recorded run; hand-made states otherwise.
"""
from __future__ import annotations

import contextlib
import copy
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import msgpack

from gm import calendar as cal
from gm import evaluate as ev
from gm.evaluate import active_value, advise, blue_sp, wisdom_level_value
from gm.io import load_config, load_state
from gm.master import no_master
from gm.mechanics import Color, Fragment, FragType
from gm.pacing import pace
from gm.state import Command, FragmentIcon
from gm.state import SupportOnFacility as S
from tests.test_parse import load as load_fixture
from tests.test_parse import parse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import compare  # noqa: E402

B, R, Y = Color.BLUE, Color.RED, Color.YELLOW


def full_tree(c):
    return [Fragment(c, FragType.SPD)] * 8


def labels(adv):
    return [r.label for r in adv.ranked]


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(ROOT / "config.yaml")
        self.state = load_state(ROOT / "examples" / "turn_classic_june.json")

    def ready(self, colour, turn=None, energy=None):
        s = self.state
        s.tree, s.wisdom_ready, s.wisdom_color = full_tree(colour), True, colour
        if turn is not None:
            s.turn = turn
        if energy is not None:
            s.energy = energy
        return s


class Composites(Base):
    def test_every_enabled_action_gets_absorb_and_hold(self):
        s = self.ready(B)
        adv = advise(s, self.cfg)
        n = sum(1 for c in s.commands if c.enabled)
        self.assertEqual(len(adv.ranked), 2 * n)
        self.assertEqual(sum(1 for r in adv.ranked if r.hold), n)
        self.assertTrue(all(r.absorb == B for r in adv.ranked if not r.hold))

    def test_absorb_text_comes_from_the_top_composite(self):
        adv = advise(self.ready(R, turn=48, energy=40), self.cfg)
        top = adv.ranked[0]
        self.assertEqual(top.absorb, R)
        self.assertTrue(adv.absorb.startswith(f"Absorb RED now, then {top.command.id}"))

    def test_packet_colour_beats_prediction_on_a_tie(self):
        """Turn 27 of the run: B/R 2-2 tie, v1 said Blue, the game made Red (node 15)."""
        s = parse("t27_wisdom_ready_tie")
        self.assertEqual(s.wisdom_color, R)
        adv = advise(s, self.cfg)
        absorbs = {r.absorb for r in adv.ranked if r.absorb}
        self.assertEqual(absorbs, {R})
        self.assertIn("RED", adv.absorb)

    def test_tie_without_packet_colour_is_flagged(self):
        s = self.state
        s.tree = [Fragment(B, FragType.SPD)] * 2 + [Fragment(R, FragType.SPD)] * 2 + \
                 [Fragment(R, FragType.SPD)] + [Fragment(B, FragType.SPD)] * 2 + [Fragment(R, FragType.SPD)]
        s.wisdom_ready, s.wisdom_color = True, None
        adv = advise(s, self.cfg)
        r = next(r for r in adv.ranked if r.absorb)
        self.assertIn("colour 50% sure", r.reasons)


class BlueYellowRed(Base):
    def test_blue_counts_cards_only(self):
        """NPC partners (101+) aren't in `supports` and add no SP: +20 per card, 25 for Wit."""
        cmd = Command("speed", "train", supports=[S(1, card_type="speed"), S(2, card_type="wit")])
        self.assertEqual(blue_sp(cmd.supports, 0), 45)
        self.assertEqual(blue_sp(cmd.supports, 3), 48)
        v, why = active_value(B, cmd, self.state, self.cfg)
        self.assertGreater(v, 45 * self.cfg["weights"]["skill_pts"] - 1e-9)
        self.assertIn("2 support(s)", why[0])
        self.assertIn("2 head(s)", active_value(B, cmd, self.state, dict(self.cfg, stable_wisdom=False))[1][0])

    def test_blue_and_yellow_do_nothing_off_training(self):
        rest = next(c for c in self.state.commands if c.id == "rest")
        self.assertEqual(active_value(B, rest, self.state, self.cfg)[0], 0)
        self.assertEqual(active_value(Y, rest, self.state, self.cfg)[0], 0)

    def test_yellow_scales_with_new_rainbows(self):
        speed = next(c for c in self.state.commands if c.id == "speed")
        speed = copy.deepcopy(speed)
        speed.supports = [S(1, card_type="power")]
        one = active_value(Y, speed, self.state, self.cfg)[0]
        speed.supports = [S(1, card_type="power"), S(2, card_type="guts"), S(3, card_type="wit")]
        three = active_value(Y, speed, self.state, self.cfg)[0]
        speed.supports.append(S(4, card_type="friend"))
        self.assertAlmostEqual(three, 3 * one)
        self.assertAlmostEqual(active_value(Y, speed, self.state, self.cfg)[0], three)

    def test_red_energy_mood_and_anchor_bonus(self):
        s = self.state
        s.energy, s.mood = 40, 4
        rest = next(c for c in s.commands if c.id == "rest")
        s.turn = 47
        off, why = active_value(R, rest, s, self.cfg)
        self.assertTrue(any("+50 energy" in w for w in why) and "max mood" in why)
        s.mood = 5                       # mood value follows the turn's trainings; keep it out
        off, _ = active_value(R, rest, s, self.cfg)
        s.turn = 48
        on, why = active_value(R, rest, s, self.cfg)
        self.assertAlmostEqual(on - off, self.cfg["absorb"]["red_race_bonus"], places=5)

    def test_red_anchor_bonus_applies_to_any_action(self):
        """The year-end races run on their own at the end of 24/48/72."""
        adv = advise(self.ready(R, turn=72, energy=90), self.cfg)
        for r in adv.ranked:
            if r.absorb:
                self.assertTrue(any("+35%" in x for x in r.reasons))

    def test_blue_one_head_can_pay_for_activation_after_promotion(self):
        s = self.ready(B, turn=30)
        for c in s.commands:
            c.supports = []
        wit = next(c for c in s.commands if c.id == "wit")

        def score(adv, label):
            return next(r.score for r in adv.ranked if r.label == label)
        wit.supports = [S(1, card_type="speed")]
        adv = advise(s, dict(self.cfg, stable_wisdom=False))
        self.assertGreater(score(adv, "hold + wit"), score(adv, "absorb blue + wit"))
        adv = advise(s, self.cfg)
        self.assertGreater(score(adv, "absorb blue + wit"), score(adv, "hold + wit"))
        wit.supports = [S(1, card_type="speed"), S(2, card_type="power"), S(3, card_type="wit")]
        adv = advise(s, self.cfg)
        self.assertGreater(score(adv, "absorb blue + wit"), score(adv, "hold + wit"))

    def test_no_slack_absorbs_even_a_weak_board(self):
        s = self.ready(Y, turn=42)           # latest pop before the turn-48 Red tree: slack 0
        s.goddess_levels = {B: 3, R: 2, Y: 2}
        adv = advise(s, self.cfg)
        self.assertEqual(adv.pace.slack, 0)
        top_hold = next(r for r in adv.ranked if r.hold)
        self.assertEqual(top_hold.breakdown["wait"], 0)
        self.assertIn("no slack", top_hold.reasons[0])
        self.assertIsNotNone(adv.ranked[0].absorb)


class Bugs(Base):
    def test_blue_ready_with_no_training_and_no_slack_does_not_crash(self):
        """v1: absorb_advice did best.id with best = None."""
        s = self.ready(B, turn=44)
        for c in s.commands:
            c.enabled = c.kind != "train"
        adv = advise(s, self.cfg)
        self.assertIsNotNone(adv.absorb)
        self.assertTrue(all(r.command.kind != "train" for r in adv.ranked))

    def test_blue_ready_on_objective_race_turn(self):
        s = parse("t25_objective_race")
        s.tree, s.wisdom_ready, s.wisdom_color = full_tree(B), True, B
        adv = advise(s, self.cfg)
        self.assertEqual({r.command.id for r in adv.ranked}, {"race"})
        self.assertIsNotNone(adv.absorb)

    def test_red_after_missed_anchor_is_an_energy_pop(self):
        """Run: Red tree filled on 48 after the action, popped on 49; v1 said hold for 12 turns."""
        adv = advise(self.ready(R, turn=49, energy=80), self.cfg)
        top = adv.ranked[0]
        self.assertEqual(top.absorb, R)
        hold = next(r for r in adv.ranked if r.hold)
        self.assertEqual(hold.breakdown["wait"], 0)
        self.assertIn("no anchor within reach", hold.reasons[0])
        self.assertNotIn("Hold", adv.absorb)

    def test_red_held_only_within_red_hold_max(self):
        self.assertTrue(advise(self.ready(R, turn=45, energy=80), self.cfg).ranked[0].hold)
        # Milestone 4 fix: t44 is 4 turns from 48 but a fresh tree from 45 can't be full by 47,
        # so it is held now (red_hold_far_max). At t42 a fresh tree (43-47) can fill: no hold.
        far = advise(self.ready(R, turn=42, energy=80), self.cfg)
        self.assertEqual(next(r for r in far.ranked if r.hold).breakdown["wait"], 0)

    def test_unreachable_anchor_is_skipped_by_pacing(self):
        """Turn 45 with an empty tree can take at most 6 shards before 48."""
        p = pace(45, 0, False, 7)
        self.assertFalse(p.red_tree)
        self.assertIn("48 out of reach", p.deadline_reason)
        self.assertTrue(pace(44, 0, False, 7).red_tree)

    def test_holding_is_free_when_no_later_tree_can_fill(self):
        """Turns 75-77 of the run: Red (already level 5) held for the GM race on 78."""
        s = self.ready(R, turn=75, energy=74)
        s.goddess_levels = {B: 3, R: 5, Y: 3}
        adv = advise(s, self.cfg)
        self.assertTrue(adv.ranked[0].hold)
        self.assertEqual(adv.ranked[0].breakdown["hold_cost"], 0)


class RaceBonus(Base):
    def test_card_race_bonus_from_tables(self):
        m = no_master()
        m.card_levels = {3: [(lv, lv * 100) for lv in range(1, 51)]}
        row = (-1, -1, -1, 1, -1, 1, 1, -1, -1, 5, -1)        # a real SSR row: 1% from lv15, 5% at lv45
        m.card_race_rows = {1: (3, row, None), 2: (3, row, (40, 1, 5, 15, 5)), 3: (3, None, None)}
        self.assertEqual(m.card_race_bonus(1, 5000, 4), 5)     # lv50
        self.assertEqual(m.card_race_bonus(1, 5000, 1), 2)     # capped at lv35: 1 + 4 x 5/15, floored
        self.assertEqual(m.card_race_bonus(1, 1000, 4), 0)     # lv10: before the first level
        self.assertEqual(m.card_race_bonus(2, 5000, 4), 10)    # + unique effect (type 15) from lv40
        deck = [{"support_card_id": c, "exp": 5000, "limit_break_count": 4} for c in (1, 2, 3)]
        self.assertEqual(m.race_bonus(deck), 15)
        self.assertIsNone(no_master().race_bonus(deck))

    def test_red_anchor_value_follows_race_bonus(self):
        s = self.state
        s.race_bonus = None
        flat = ev.red_race_bonus(self.cfg, s, 72)
        self.assertEqual(flat, self.cfg["absorb"]["red_race_bonus"])
        s.race_bonus = 0
        low = ev.red_race_bonus(self.cfg, s, 72)
        s.race_bonus = 40
        high = ev.red_race_bonus(self.cfg, s, 72)
        self.assertGreaterEqual(high, low * 1.4 - 1e-9)
        s.race_bonus = 25                     # reference deck: never below the flat value
        self.assertGreaterEqual(ev.red_race_bonus(self.cfg, s, 78), flat)

    def test_red_held_for_the_gm_race_on_low_energy(self):
        """Red ready on 77 with low energy: still hold it for the GM race's +35% on 78."""
        s = self.ready(R, turn=77, energy=25)
        s.race_bonus, s.goddess_levels = 25, {B: 5, R: 4, Y: 5}
        s.stats = {k: 1150 for k in s.stats}
        top = advise(s, self.cfg).ranked[0]
        self.assertTrue(top.hold, f"{top.command.id} absorb={top.absorb} {top.breakdown}")

    def test_race_value_scales(self):
        race = Command(id="race:1", kind="race")
        s = self.state
        s.race_bonus = 25
        base = ev.race_value(race, s, self.cfg)[0]["race"]
        s.race_bonus = 50
        self.assertAlmostEqual(ev.race_value(race, s, self.cfg)[0]["race"], base * 1.5 / 1.25)


class RaceStreak(Base):
    def test_third_race_in_a_row_is_penalised(self):
        s = self.state
        s.turn, s.objective_race_next_turn = 30, False
        race = Command(id="race:1", kind="race")
        s.race_turns = [28]
        self.assertNotIn("race_streak", ev.race_value(race, s, self.cfg)[0])      # 2nd in a row
        s.race_turns = [28, 29]
        bd, why = ev.race_value(race, s, self.cfg)
        self.assertLess(bd["race_streak"], 0)
        self.assertTrue(any("3rd race in a row" in w for w in why))
        third = bd["race_streak"]
        s.race_turns = [27, 28, 29]
        self.assertLess(ev.race_value(race, s, self.cfg)[0]["race_streak"], third)   # 4th: likelier

    def test_forced_race_next_turn_counts(self):
        s = self.state
        s.turn, s.race_turns, s.objective_race_next_turn = 47, [46], False      # 48 = WBC
        self.assertEqual(ev.race_streak(s), 1)
        pen, why = ev.consecutive_race_penalty(s, self.cfg)
        self.assertGreater(pen, 0)
        self.assertIn("3rd", why)
        s.turn, s.race_turns = 25, []                                           # 24 = GUR, raced
        self.assertEqual(ev.race_streak(s), 1)

    def test_race_log(self):
        from gm.races import RaceLog
        log = RaceLog()
        log.feed({"data": {"chara_info": {"turn": 20}, "race_start_info": {"x": 1}}})
        log.feed({"data": {"chara_info": {"turn": 21}, "race_history": [{"turn": 12}]}})
        st = log.apply(copy.deepcopy(self.state))
        self.assertEqual(st.race_turns, [12, 20])
        log.feed({"data": {"chara_info": {"turn": 1}}})                        # new run
        self.assertEqual(log.turns, set())


class ValueTerms(Base):
    def test_mood_is_worth_its_training_boost(self):
        """Mood raises training gains ~10% a step, so an outing below Great carries that value."""
        s = self.state
        s.mood = 3
        step = ev.mood_step_value(s, self.cfg)
        self.assertGreater(step, 0)
        self.assertAlmostEqual(ev.mood_change_value(5, s, self.cfg), 2 * step)    # capped at Great
        self.assertAlmostEqual(ev.mood_change_value(-9, s, self.cfg), -2 * step)  # floored at Awful
        outing = Command(id="outing", kind="outing", energy=10)
        normal = ev.score_command(outing, s, self.cfg, None, 1.0)
        s.mood = 5
        great = ev.score_command(outing, s, self.cfg, None, 1.0)
        self.assertGreater(normal.breakdown.get("mood", 0), 0)
        self.assertNotIn("mood", great.breakdown)
        self.assertGreater(normal.score, great.score)
        s.turn = cal.LAST_TURN                                   # nothing left to train
        self.assertEqual(ev.mood_step_value(s, self.cfg), 0)

    def test_level_value_falls_with_turn_and_stops_at_five(self):
        s = self.state
        s.goddess_levels = {B: 1, R: 1, Y: 1}
        early = wisdom_level_value(s, B, self.cfg, 26)[0]
        late = wisdom_level_value(s, B, self.cfg, 60)[0]
        self.assertGreater(early, late)
        s.goddess_levels = {B: 1, R: 5, Y: 1}
        self.assertEqual(wisdom_level_value(s, R, self.cfg)[0], 0)

    def test_year_end_gate(self):
        s = self.state
        s.goddess_levels = {B: 1, R: 1, Y: 1}
        _, why = wisdom_level_value(s, B, self.cfg, 47)
        self.assertTrue(any("year-end race on 48" in w for w in why))
        _, why = wisdom_level_value(s, B, self.cfg, 49)
        self.assertFalse(any("on 48" in w for w in why))

    def test_end_thresholds(self):
        s = self.state
        th = self.cfg["wisdom"]["thresholds"]
        s.goddess_levels = {B: 3, R: 5, Y: 3}
        v12, why = wisdom_level_value(s, B, self.cfg, 70)
        self.assertIn("levels reach 12", why)
        s.goddess_levels = {B: 3, R: 4, Y: 2}
        _, why = wisdom_level_value(s, Y, self.cfg, 60)
        self.assertIn("all three at 3+", why)
        s.goddess_levels = {B: 3, R: 3, Y: 2}
        v4, why = wisdom_level_value(s, R, self.cfg, 60)
        self.assertIn("first goddess at 4", why)
        _, why = wisdom_level_value(s, R, self.cfg, 78)
        self.assertNotIn("first goddess at 4", why)
        self.assertGreaterEqual(v12, th["sum12"])

    def test_objective_race_and_fans(self):
        s = parse("t25_objective_race")
        race = next(c for c in s.commands if c.id == "race")
        bd, why = ev.race_value(race, s, self.cfg)
        from gm.targets import objective_grade
        want = ev.race_reward_value(s, self.cfg, grade=objective_grade(s.objective_programs.get(s.turn)))[0]
        self.assertAlmostEqual(bd["race"], want)
        self.assertGreater(bd["race"], 0)
        self.assertIn("SP with the events after it", why[0])
        free = Command("race", "race")
        s.turn, s.fans = 40, 1000
        self.assertNotIn("fans", ev.race_value(free, s, self.cfg)[0])
        tt = {**self.cfg, "goal": {"type": "tt"}}
        bd, _ = ev.race_value(free, s, tt)
        self.assertGreater(bd["fans"], 0)
        s.fans = 10 ** 7
        self.assertNotIn("fans", ev.race_value(free, s, tt)[0])

    def test_race_rewards_by_grade_and_race_bonus(self):
        from gm import targets as tg
        s = parse("t25_objective_race")
        s.race_bonus = 25
        g1 = tg.race_gains(s, self.cfg, grade=100)
        self.assertEqual(g1, (16, 56))
        self.assertGreater(ev.race_reward_value(s, self.cfg, grade=100)[0],
                           ev.race_reward_value(s, self.cfg, grade=400)[0])
        s.race_bonus = 50
        st, sp = tg.race_gains(s, self.cfg, grade=100)
        self.assertAlmostEqual(sp, 56 * 1.5 / 1.25)
        self.assertEqual(tg.race_gains(s, self.cfg, turn=48)[1], 225 * 1.5 / 1.25)

    def test_fixed_gains_still_to_come(self):
        from gm import targets as tg
        s = parse("t25_objective_race")
        s.race_bonus, s.race_turns = 25, []
        s.objective_turns, s.objective_programs = [], {}
        s.turn = 73                            # only the GM final is left
        self.assertAlmostEqual(tg.fixed_gains_left(s, self.cfg)[0], 125 / 5)
        s.turn = 49                            # 72 and 78
        self.assertAlmostEqual(tg.fixed_gains_left(s, self.cfg)[0], (205 + 125) / 5)
        s.objective_turns, s.objective_programs = [60], {}
        self.assertAlmostEqual(tg.fixed_gains_left(s, self.cfg)[0], (205 + 125 + 16) / 5)

    def test_sure_gains_lower_a_stat_near_its_cap(self):
        s = parse("t25_objective_race")
        s.stat_model = None
        cfg = copy.deepcopy(self.cfg)
        stat = "speed"
        s.stats[stat] = s.cap(stat) - 30
        cfg.setdefault("targets", {})["fixed_gains"] = False
        off = ev.stat_weight(stat, s, cfg)
        s.stat_model = None
        cfg["targets"]["fixed_gains"] = True
        on = ev.stat_weight(stat, s, cfg)
        self.assertLess(on, off)

    def test_no_shard_value_after_an_absorb(self):
        s = parse("t19_mid_tree")
        speed = next(c for c in s.commands if c.id == "speed" and c.fragment)
        self.assertGreater(ev.fragment_value(speed, s, self.cfg, None, 1.0)[0], 0)
        s.absorbed_this_turn = True
        self.assertEqual(ev.fragment_value(speed, s, self.cfg, None, 1.0)[0], 0)
        from gm import events
        self.assertEqual(events.shard_value(ev.Color.BLUE, s, self.cfg, {}), 0)

    def test_facility_progress(self):
        s = parse("t19_mid_tree")
        speed = next(c for c in s.commands if c.id == "speed")
        self.assertEqual(speed.level, 1)
        self.assertGreater(ev.facility_value(speed, s, self.cfg), 0)
        speed.level = 5
        self.assertEqual(ev.facility_value(speed, s, self.cfg), 0)
        speed.level = 3
        s.turn = 38                        # summer camp facilities are fixed at Lv5
        self.assertEqual(ev.facility_value(speed, s, self.cfg), 0)

    def test_nominal_energy_from_config(self):
        cfg = copy.deepcopy(self.cfg)
        rest = Command("rest", "rest", energy=50)
        self.assertEqual(ev.nominal_energy(rest, cfg), 50)
        cfg["nominal_energy"]["rest"] = 30
        self.assertEqual(ev.nominal_energy(rest, cfg), 30)
        self.assertEqual(ev.nominal_energy(Command("race", "race", objective=True), cfg), 0)
        self.assertEqual(ev.nominal_energy(Command("outing", "outing", note="summer outing (rest + mood)"), cfg),
                         cfg["nominal_energy"]["summer_outing"])
        train = Command("speed", "train", energy=-20)
        self.assertEqual(ev.nominal_energy(train, cfg), -20)

    def test_goddess_outing_expected_gains(self):
        s = parse("t17_x2_outing_rest")
        go = next(c for c in s.commands if c.id == "outing:goddess")
        r = ev.score_command(go, s, self.cfg, None, 1.0)
        self.assertGreater(r.breakdown["date"], 0)          # the best date on offer (gm.dates)
        self.assertTrue(any("date" in x for x in r.reasons))

    def test_progenitors_extra_shard_is_expected_value(self):
        s = self.state
        s.tree = [Fragment(B, FragType.SPD)] * 2
        cmd = Command("speed", "train", supports=[S(9, card_type="group", is_ancestors=True)],
                      fragment=FragmentIcon(B, FragType.SPD))
        cfg = copy.deepcopy(self.cfg)
        a = ev.score_command(cmd, s, cfg, B, 1.0).breakdown["ancestors"]
        cfg["fragments"]["ancestors_extra_prob"] = 0.25
        self.assertAlmostEqual(ev.score_command(cmd, s, cfg, B, 1.0).breakdown["ancestors"], a / 2, delta=0.11)

    def test_pure_passion_makes_the_extra_shard_sure(self):
        s = copy.deepcopy(self.state)
        s.tree = [Fragment(B, FragType.SPD)] * 2
        cmd = Command("speed", "train", supports=[S(9, card_type="group", is_ancestors=True)],
                      fragment=FragmentIcon(B, FragType.SPD))
        half = ev.score_command(cmd, s, self.cfg, B, 1.0)
        s.conditions = frozenset({ev.PURE_PASSION})
        sure = ev.score_command(cmd, s, self.cfg, B, 1.0)
        self.assertAlmostEqual(sure.breakdown["ancestors"], half.breakdown["ancestors"] * 2, delta=0.11)
        self.assertTrue(any("sure extra shard (Pure Passion)" in r for r in sure.reasons))

    def test_red_at_five_values_only_the_anchor_bonus(self):
        s = self.state
        s.turn, s.goddess_levels = 64, {B: 3, R: 5, Y: 2}
        p = pace(64, 3, False, 10)
        vals = ev.colour_values(s, self.cfg, R, p, 66)
        self.assertEqual(vals[R], self.cfg["absorb"]["red_race_bonus"])


class Harness(unittest.TestCase):
    """tools/compare.py on a tiny capture built from the real fixtures."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        seq = [
            ("R", load_fixture("t19_mid_tree")),
            ("Q", {"command_type": 1, "command_id": 102, "command_group_id": 0, "select_id": 0, "current_turn": 19}),
            ("R", load_fixture("t27_wisdom_ready_tie")),
            ("Q", {"current_turn": 27}),                                     # absorb
            ("R", load_fixture("t27_after_absorb")),
            ("Q", {"command_type": 1, "command_id": 101, "command_group_id": 0, "select_id": 0, "current_turn": 27}),
            ("R", load_fixture("t27_after_absorb")),
            ("Q", {"event_id": 1, "chara_id": 0, "choice_number": 0, "current_turn": 27}),
        ]
        for i, (kind, data) in enumerate(seq, 1000):
            (self.tmp / f"{i}{kind}.msgpack").write_bytes(msgpack.packb(data))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_pairs_requests_with_states(self):
        ds, n = compare.load(self.tmp, no_master())
        self.assertEqual(n, 8)
        self.assertEqual([(d.turn, d.label) for d in ds], [(19, "power"), (27, "absorb red + speed")])
        self.assertTrue(ds[1].state.wisdom_ready)

    def test_until_freezes_the_capture(self):
        ds, n = compare.load(self.tmp, no_master(), until=1001)
        self.assertEqual((n, [d.label for d in ds]), (2, ["power"]))

    def test_rows_and_summary(self):
        ds, _ = compare.load(self.tmp, no_master())
        rows = compare.evaluate(ds, load_config(ROOT / "config.yaml"))
        self.assertTrue(all(r.player_rank is not None for r in rows))
        s = compare.summary(rows)
        self.assertEqual(s["choices"], 2)
        self.assertEqual(s["absorb_turns"][1], 1)
        text = "\n".join(compare.render(rows, s, brief=False))
        self.assertIn("Top-1 agreement", text)

    def test_main_writes_report(self):
        out = self.tmp / "report.md"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(compare.main([str(self.tmp), "--no-master", "--brief", "--out", str(out)]), 0)
        self.assertIn("Top-3 agreement", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()


class GoddessOutingChain(unittest.TestCase):
    """Finish the five Progenitors outings by the end of the run."""

    def value(self, turn, done):
        from gm.evaluate import outing_chain_value
        from gm.io import load_config
        from gm.state import Command, RunState
        st = RunState(turn=turn, stats={}, energy=50)
        st.goddess_outings_done = done
        cmd = Command(id="outing:goddess", kind="outing")
        return outing_chain_value(cmd, st, load_config())[0]

    def test_rises_as_turns_run_out(self):
        early, late = self.value(20, 2), self.value(70, 2)
        self.assertLess(early, 20)
        self.assertGreater(late, early * 3)
        self.assertEqual(self.value(76, 3), 150)          # 2 usable turns (76, 77), 2 left: must go
        self.assertEqual(self.value(50, 5), 0)            # chain finished


class CardHints(Base):
    """A hint's value depends on the card: its skill pool, Hint Lv Up and stat hint."""

    def setUp(self):
        super().setUp()
        from gm.master import ANY_SKILL
        self.any = ANY_SKILL
        self.cfg = copy.deepcopy(self.cfg)
        self.cfg.setdefault("hints", {})["costs"] = {1: 200, 2: 200}
        self.state.skill_hints, self.state.learned_skills = {}, frozenset()

    def card(self, levels=1, pool=(1,), stats=None):
        return S(card_id=1, has_hint=True, hint_pool=tuple((s, self.any) for s in pool),
                 hint_levels=levels, hint_stats=stats or {})

    def test_discount_table(self):
        self.assertEqual(ev.HINT_DISCOUNT, (0.0, 0.10, 0.20, 0.30, 0.35, 0.40))

    def test_more_hint_levels_worth_more(self):
        one = ev.hint_value(self.card(levels=1), self.state, self.cfg)[0]
        five = ev.hint_value(self.card(levels=5), self.state, self.cfg)[0]
        self.assertGreater(five, one * 2)

    def test_capped_at_level_five(self):
        self.state.skill_hints = {1: 4}
        v = ev.skill_hint_value(1, self.any, 5, self.state, self.cfg)   # 4 -> 5 only: 5% of 200
        self.assertAlmostEqual(v, 200 * 0.05 * ev.sp_weight(self.state, self.cfg))

    def test_maxed_or_learned_skill_leaves_the_stat_hint(self):
        stats = {"wit": 6, "sp": 5}
        self.state.skill_hints = {1: 5}
        self.state.learned_skills = frozenset({2})
        v = ev.hint_value(self.card(pool=(1, 2), stats=stats), self.state, self.cfg)[0]
        want = ev.gains_value({"wit": 6}, self.state, self.cfg) + 5 * ev.sp_weight(self.state, self.cfg)
        self.assertAlmostEqual(v, want)

    def test_stat_only_card(self):
        v = ev.hint_value(self.card(pool=(), stats={"guts": 6}), self.state, self.cfg)[0]
        self.assertAlmostEqual(v, ev.gains_value({"guts": 6}, self.state, self.cfg))

    def test_one_random_hint_per_click(self):
        a = self.card(levels=1, pool=(1,))
        b = self.card(levels=5, pool=(2,))
        va, vb = (ev.hint_value(x, self.state, self.cfg)[0] for x in (a, b))
        self.assertAlmostEqual(ev.click_hint_value([a, b], self.state, self.cfg), (va + vb) / 2)
        quiet = S(card_id=1, has_hint=False, hint_pool=((3, self.any),), hint_levels=1)
        self.assertAlmostEqual(ev.click_hint_value([a, quiet], self.state, self.cfg), va)
        self.assertEqual(ev.click_hint_value([quiet], self.state, self.cfg), 0.0)

    def test_original_blue_adds_the_hints_the_click_would_not_give(self):
        from gm.state import Command
        a = self.card(levels=1, pool=(1,))
        b = self.card(levels=5, pool=(2,))
        va, vb = (ev.hint_value(x, self.state, self.cfg)[0] for x in (a, b))
        cmd = Command("speed", "train", supports=[a, b])
        v, why = ev.active_value(ev.Color.BLUE, cmd, self.state, dict(self.cfg, stable_wisdom=False))
        sp = ev.blue_sp(cmd.supports, self.state.sp_bonus_on_board) * ev.sp_weight(self.state, self.cfg)
        extra = va + vb - (va + vb) / 2
        bond = ev.supports_bond_value(cmd.supports, self.state, self.cfg, blue=True) \
            - ev.supports_bond_value(cmd.supports, self.state, self.cfg)
        self.assertGreater(bond, 0)
        self.assertAlmostEqual(v, sp + extra * self.cfg["absorb"]["blue_hint_value"] + bond)
        self.assertIn("1 new hint", why[0])

    def test_bond_brings_the_rainbow_forward(self):
        s = self.state
        s.turn = 10
        far = ev.bond_value(10, 7, s, self.cfg, "speed")
        near = ev.bond_value(73, 7, s, self.cfg, "speed")
        self.assertAlmostEqual(far, near)                        # same turns gained while the end is far
        self.assertAlmostEqual(ev.bond_value(78, 7, s, self.cfg, "speed"), near * 2 / 7)   # only 2 points count
        self.assertEqual(ev.bond_value(85, 7, s, self.cfg, "speed"), 0)
        s.turn = 70                                              # 8 turns left: bond 10 can't reach 80 in time
        self.assertEqual(ev.bond_value(10, 7, s, self.cfg, "speed"), 0)
        self.assertGreater(ev.bond_value(75, 5, s, self.cfg, "speed"), 0)
        s.turn = 50                                              # Progenitors keeps the flat value, faded out by 40
        self.assertEqual(ev.bond_value(40, 7, s, self.cfg, "group", ancestors=True), 0)

    def test_hint_bond_goes_to_one_card_unless_blue(self):
        a, b, c = (S(card_id=i, has_hint=h, bond=20) for i, h in ((1, True), (2, True), (3, False)))
        cards = [a, b, c]
        self.assertEqual(ev.click_bond(a, cards, self.cfg), 7 + 5 / 2)
        self.assertEqual(ev.click_bond(c, cards, self.cfg), 7)
        self.assertEqual(ev.click_bond(c, cards, self.cfg, blue=True), 12)

    def test_unknown_card_falls_back_to_flat_weight(self):
        v, share = ev.hint_value(S(card_id=1, has_hint=True), self.state, self.cfg)
        self.assertEqual(share, 1.0)
        self.assertEqual(v, ev._sec(self.cfg, "weights")["hint"])
