"""Milestone 5: event screens -> ranked choices.

Fixtures are scrubbed responses from the recorded Steam Global careers
(tools/make_fixture.py): an event state and, for two of them, the server's choice
preview that followed it (`*_preview.json`, `choice_reward_array` only).
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from capture.source import parse_packet
from gm.evaluate import advise
from gm.events import (
    TABLE_PATH, EventTable, EventTracker, choices_from_rewards, decode_gain, fill_choices, score_choice, shard_value,
)
from gm.io import load_config
from gm.master import no_master, skill_tags_of
from gm.state import EventChoice, EventEffect, RunState
from gm.targets import build_model, targets_from_entry
from gm.mechanics import Color
from gm.parse import parse_response
from gm.serialize import advice_to_dict

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CFG = load_config()


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def parse(name: str):
    return parse_response(load(name), no_master())


def with_preview(name: str):
    t = EventTracker()
    t.state(parse(name))
    return t.preview(load(f"{name}_preview")["data"])


class GoalHints(unittest.TestCase):
    def setUp(self):
        self.master = no_master()
        self.master.skill_tags = {
            201072: skill_tags_of("distance_type==2"),
            202092: skill_tags_of("distance_type==3"),
            201322: skill_tags_of("running_style==2"),
        }

    def score(self, choice, distance, style="oikomi", cfg=CFG):
        state = RunState(turn=20, stats={}, energy=50)
        entry = {"goal": {"type": "cm", "distance": distance, "style": style}}
        targets = targets_from_entry(state, cfg, entry, "override", "test", None)
        state.stat_model = build_model(state, cfg, targets)
        return score_choice(choice, state, cfg, {}, self.master)

    def test_ramonu_middle_choice_keeps_sp_and_only_matching_hints(self):
        row = EventTable().lookup(830134001)
        middle = choices_from_rewards(row["choices"], 3, "table")[1]
        for distance, matches in (("long", 0), ("short", 0), ("mile", 1), ("middle", 1)):
            with self.subTest(distance=distance):
                result = self.score(middle, distance)
                self.assertEqual(result.breakdown["hints"], 15 * matches)
                self.assertGreater(result.breakdown["skill_pts"], 0)
                self.assertEqual(sum("off-goal" in label for label in result.effects), 2 - matches)

    def test_pace_chaser_hint_cannot_beat_sp_for_end_closer(self):
        hint = EventChoice(1, [[EventEffect("hint", "201322", 3)]])
        sp = EventChoice(2, [[EventEffect("sp", "sp", 5)]])
        self.assertLess(self.score(hint, "long").score, self.score(sp, "long").score)
        self.assertEqual(self.score(hint, "long", "senko").score, 45)
        self.assertEqual(self.score(hint, "long", cfg={}).score, 0)


class GoldenParse(unittest.TestCase):
    # name: event_id, story_id, choices, support_card_id, chara_id, turn
    GOLDEN = {
        "t20_event_change_of_pace": (21074, 830137003, 3, 30137, 0, 20),
        "t08_event_good_karma": (10000, 501034524, 3, 0, 1034, 8),
        "t16_event_pending": (21081, 800001001, 1, 0, 0, 16),
    }

    def test_events(self):
        for name, (eid, sid, n, card, chara, turn) in self.GOLDEN.items():
            with self.subTest(name):
                s = parse(name)
                self.assertEqual(s.turn, turn)
                ev = s.event
                self.assertIsNotNone(ev)
                self.assertEqual((ev.event_id, ev.story_id, ev.n_choices, ev.support_card_id, ev.chara_id),
                                 (eid, sid, n, card, chara))
                self.assertEqual(ev.is_choice, n >= 2)

    def test_no_event(self):
        self.assertIsNone(parse("t23_x2_training").event)

    def test_single_choice_event_has_no_advice(self):
        self.assertIsNone(advise(parse("t16_event_pending"), CFG).event)

    def test_preview_decodes(self):
        ch = choices_from_rewards(load("t08_event_good_karma_preview")["data"]["choice_reward_array"], 3)
        self.assertEqual([c.number for c in ch], [1, 2, 3])
        self.assertEqual([len(c.outcomes) for c in ch], [2, 1, 1])      # choice 1: two possible outcomes
        third = [(e.kind, e.target, e.amount) for e in ch[2].outcomes[0]]
        self.assertEqual(third, [("energy", "energy", -10), ("stat", "guts", 20), ("hint", "201611", 2)])
        bad = ch[0].outcomes[1]
        self.assertIn(("status", "4"), [(e.kind, e.target) for e in bad])      # Slow Metabolism
        self.assertIn(("stat", "speed", -5), [(e.kind, e.target, e.amount) for e in bad])

    def test_decode_kinds(self):
        g = lambda d, a, b=0: decode_gain({"display_id": d, "effect_value_0": a, "effect_value_1": b})  # noqa: E731
        self.assertEqual(g(1, 30, 17).kind, "sp")
        self.assertEqual(g(1, 20, 1).kind, "mood")
        self.assertEqual(g(1, 11, 4).kind, "max_energy")
        self.assertEqual((g(2, 1, 5).kind, g(2, 1, 5).amount), ("stat", -5))
        self.assertEqual(g(4, 30137, 5).kind, "bond")
        self.assertEqual(g(5, 1033, 5).kind, "bond")
        self.assertEqual(g(6, 200342, 1).kind, "hint")
        self.assertEqual(g(9, 102).kind, "status")
        self.assertEqual((g(24, 9041).kind, g(24, 9041).target), ("shard", "blue"))
        self.assertEqual((g(13, 9).kind, g(13, 9).amount), ("all_stats", 9))

    def test_all_stats_matches_five_explicit_gains(self):
        state = RunState(turn=25, energy=50, stats={"speed": 1200, "power": 800})
        for amount in (3, 7, 8, 9, 10):
            for source in ("table", "preview"):
                choice, = choices_from_rewards([
                    dict(select_index=1, gain_param_array=[[], dict(display_id=13, effect_value_0=amount),
                                                          dict(display_id=4, effect_value_0=30078, effect_value_1=7)]),
                    dict(select_index=1, gain_param_array=[dict(display_id=12)])], 1, source)
                expected = [EventEffect("stat", s, amount) for s in ("speed", "stamina", "power", "guts", "wit")]
                self.assertEqual([(e.target, e.amount) for e in choice.outcomes[0][:-1]],
                                 [(e.target, e.amount) for e in expected])
                self.assertEqual(choice.outcomes[0][-1].kind, "bond")
                self.assertEqual(choice.outcomes[1][0].kind, "drop")
                score = score_choice(choice, state, CFG, {}, None)
                self.assertIn(f"All stats +{amount}", score.effects[0])
                full = score_choice(EventChoice(1, [expected]), state, CFG, {}, None)
                self.assertAlmostEqual(score.breakdown["stats"], full.score / 2, delta=.1)


class Tracker(unittest.TestCase):
    def test_preview_attaches_to_last_event(self):
        s = with_preview("t20_event_change_of_pace")
        self.assertIsNotNone(s)
        self.assertEqual({c.source for c in s.event.choices}, {"preview"})
        shards = [next(e.target for e in c.outcomes[0] if e.kind == "shard") for c in s.event.choices]
        self.assertEqual(shards, ["red", "blue", "yellow"])

    def test_preview_without_event_is_ignored(self):
        t = EventTracker()
        prev = load("t20_event_change_of_pace_preview")["data"]
        self.assertIsNone(t.preview(prev))
        t.state(parse("t23_x2_training"))
        self.assertIsNone(t.preview(prev))

    def test_parse_packet_reemits_state(self):
        t = EventTracker()
        first = parse_packet(load("t08_event_good_karma"), "a", t)
        self.assertEqual(first.kind, "state")
        ev = parse_packet(load("t08_event_good_karma_preview"), "b", t)
        self.assertEqual(ev.kind, "state")
        self.assertEqual(ev.state.turn, 8)
        self.assertEqual(ev.state.event.choices[2].source, "preview")
        self.assertEqual(parse_packet(load("t20_event_change_of_pace_preview"), "c", EventTracker()).kind, "skip")


class Scoring(unittest.TestCase):
    def test_full_energy_great_mood_prefers_stats_and_hint(self):
        # Turn 8, energy 100, mood great: +30 / +10 energy is wasted; choice 3 (Guts +20,
        # a level-2 hint, -10 energy) is the clear pick, and choice 1 risks Slow Metabolism.
        s = with_preview("t08_event_good_karma")
        a = advise(s, CFG).event
        self.assertEqual([r.number for r in a.ranked], [3, 2, 1])
        self.assertIn("energy would overflow", a.ranked[1].reasons)
        self.assertIn("2 possible outcomes (averaged)", a.ranked[2].reasons)
        self.assertIn(": pick choice 3 (bottom)", a.summary)     # name needs master.mdb

    def test_change_of_pace_follows_shard_value(self):
        s = with_preview("t20_event_change_of_pace")
        adv = advise(s, CFG)
        self.assertIsNone(adv.ancestors_pick)            # the event card replaces the reminder line
        ranked = adv.event.ranked
        colour = {1: Color.RED, 2: Color.BLUE, 3: Color.YELLOW}
        ctx = {"target": adv.target_color, "press": 1.0}
        self.assertGreater(ranked[0].breakdown["fragments"], ranked[-1].breakdown["fragments"])
        self.assertGreater(shard_value(colour[ranked[0].number], s, CFG, ctx),
                           shard_value(colour[ranked[-1].number], s, CFG, ctx))
        self.assertEqual(ranked[0].number, 2)            # 1/1/0 B/R/Y, tree Y Y R R B: Blue toward 2/1/0, not Yellow for 1/1/1

    def test_table_matches_preview_for_change_of_pace(self):
        s = parse("t20_event_change_of_pace")
        fill_choices(s.event, None, EventTable())
        self.assertEqual({c.source for c in s.event.choices}, {"table"})
        self.assertEqual(advise(s, CFG).event.ranked[0].number, 2)

    def test_full_tree_makes_shard_worthless(self):
        s = with_preview("t20_event_change_of_pace")
        s.wisdom_ready = True
        for r in advise(s, CFG).event.ranked:
            self.assertEqual(r.breakdown.get("fragments", 0), 0)

    def test_unknown_event(self):
        s = parse("t08_event_good_karma")
        fill_choices(s.event, None, EventTable(None))
        a = advise(s, CFG).event
        self.assertTrue(all(r.score is None for r in a.ranked))
        self.assertIn("no outcome data", a.summary)

    def test_serialized_for_panel(self):
        s = with_preview("t08_event_good_karma")
        d = advice_to_dict(s, advise(s, CFG), CFG)
        e = d["event"]
        self.assertEqual(e["choices"][0]["number"], 3)
        self.assertEqual(e["choices"][0]["position"], "bottom")
        self.assertTrue(e["known"])
        self.assertIsNone(advice_to_dict(parse("t23_x2_training"), advise(parse("t23_x2_training"), CFG), CFG)["event"])


class Table(unittest.TestCase):
    def test_every_entry_decodes(self):
        t = EventTable(TABLE_PATH)
        self.assertGreaterEqual(len(t.events), 30)
        for sid, e in t.events.items():
            with self.subTest(sid):
                ch = choices_from_rewards(e["choices"], e["n_choices"])
                self.assertEqual(len(ch), e["n_choices"])
                self.assertTrue(all(c.outcomes for c in ch))
                self.assertTrue(e.get("name"))

    def test_change_of_pace_is_hand_entry(self):
        e = EventTable(TABLE_PATH).lookup(830137003)
        self.assertTrue(e["hand"])


if __name__ == "__main__":
    unittest.main()


class PracticePerfect(unittest.TestCase):
    """Practice Perfect is only -2% failure, unless it heals Practice Poor."""

    def test_worth_more_when_it_heals_practice_poor(self):
        from gm.events import _ev_cfg, status_value
        from gm.io import load_state
        ec, s = _ev_cfg(CFG), load_state(Path(__file__).resolve().parent.parent / "examples" / "turn_classic_june.json")
        s.conditions = frozenset()
        plain = status_value(10, s, ec)
        self.assertLess(plain, 10)
        s.conditions = frozenset({6})                        # Practice Poor
        self.assertAlmostEqual(status_value(10, s, ec), plain - ec["status_bad"])
        s.conditions = frozenset({10})                       # already has it
        self.assertEqual(status_value(10, s, ec), 0.0)
        self.assertLess(status_value(6, s, ec), 0)           # a bad one stays bad


class PurePassion(unittest.TestCase):
    """Training with the Progenitors card can start Pure Passion (bond 80+: about half the time)."""

    def test_chance_by_bond_and_value_by_turns_left(self):
        from gm.evaluate import pure_passion_chance, pure_passion_value
        from gm.io import load_state
        self.assertEqual(pure_passion_chance(40, CFG), 0.0)
        self.assertGreater(pure_passion_chance(85, CFG), pure_passion_chance(65, CFG))
        s = load_state(Path(__file__).resolve().parent.parent / "examples" / "turn_classic_june.json")
        s.turn = 30
        early = pure_passion_value(s, CFG)
        s.turn = 77
        self.assertLess(pure_passion_value(s, CFG), early)


class DeckBond(unittest.TestCase):
    """Bond only counts for the deck's cards (and scenario characters such as the goddesses)."""

    def test_bond_outside_the_deck_is_worthless(self):
        from gm.events import _ev_cfg, bond_useless, effect_value
        from gm.state import EventEffect
        s = parse("t23_x2_training")
        s.deck_cards = {30134: 40, 30010: 90}
        s.deck_charas = {1086: 40, 1022: 90}
        self.assertFalse(bond_useless(s, 30134))     # deck card
        self.assertFalse(bond_useless(s, 1086))      # its character
        self.assertTrue(bond_useless(s, 30028))      # another card
        self.assertTrue(bond_useless(s, 1068))       # another character
        self.assertFalse(bond_useless(s, 9040))      # goddess
        ec = _ev_cfg(CFG)
        self.assertGreater(effect_value(EventEffect("bond", "1086", 5), s, CFG, {}, ec)[1], 0)
        self.assertEqual(effect_value(EventEffect("bond", "1068", 5), s, CFG, {}, ec)[1], 0.0)
        self.assertEqual(effect_value(EventEffect("bond", "1022", 5), s, CFG, {}, ec)[1], 0.0)   # already 80+

    def test_unknown_deck_keeps_the_value(self):
        from gm.events import bond_useless
        s = parse("t23_x2_training")
        s.deck_cards, s.deck_charas = {}, None
        self.assertFalse(bond_useless(s, 1068))
        s.deck_cards = {30134: 40}                  # cards known, characters not (no master.mdb)
        self.assertFalse(bond_useless(s, 1068))
        self.assertTrue(bond_useless(s, 30028))
