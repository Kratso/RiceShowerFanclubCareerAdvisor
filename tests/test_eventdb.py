"""data/events.sqlite (gm.eventdb): published odds, outcomes seen, which outcome happened."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from gm.eventdb import DB_PATH, PRIOR_WEIGHT, EventDB, connect, which_outcome
from gm.state import EventChoice, EventEffect, RunState
from gm.events import choices_from_rewards
from gm.runlog import Packet
from tools.build_event_db import ODDS, SOURCE, harvest_previews

BOTTOMLESS = 501006516
FIVE = ("speed", "stamina", "power", "guts", "wit")


def eff(kind, target, amount=1):
    return EventEffect(kind, str(target), amount)


CLEAN = [eff("energy", "energy", 30), eff("sp", "sp", 10)]
SLOW = CLEAN + [eff("stat", "speed", -5), eff("stat", "power", 5), eff("status", 4)]


def state(**kw) -> RunState:
    st = RunState(turn=30, stats=dict.fromkeys(FIVE, 400), energy=40)
    for k, v in kw.items():
        setattr(st, k, v)
    return st


class EmptyRewardTest(unittest.TestCase):
    """The game sent `[]` in place of a reward (2026-12-07): it stopped every rebuild after it."""
    ARR = [{"select_index": 1, "gain_param_array": [
                {"display_id": 1, "effect_value_0": 30, "effect_value_1": 11, "effect_value_2": 0}, []]},
           {"select_index": 2, "gain_param_array": []}]

    def test_rebuild_skips_it(self):
        event = {"event_id": 7, "story_id": 42, "event_contents_info": {"choice_array": [{}, {}]}}
        found = harvest_previews([
            Packet(1, "R", {"data": {"chara_info": {"x": 1}, "unchecked_event_array": [event]}}),
            Packet(2, "R", {"data": {"choice_reward_array": self.ARR}})])
        self.assertEqual(found[42]["choices"][0]["gain_param_array"], self.ARR[0]["gain_param_array"][:1])

    def test_live_choices_skip_it(self):
        self.assertEqual([len(o) for o in choices_from_rewards(self.ARR, 2)[0].outcomes], [1])


def db_with(observed=()) -> EventDB:
    """A fresh database holding the published odds and the given (story, choice, outcome) picks."""
    d = tempfile.mkdtemp()
    p = Path(d) / "events.sqlite"
    with closing(connect(p, write=True)) as db:
        db.executemany("insert into odds values (?, ?, ?, ?, ?, ?, ?)",
                       [(s, n, c, o, pct, json.dumps(e), SOURCE) for s, n, c, o, pct, e in ODDS])
        db.executemany("insert into observed values (?, ?, ?, ?, ?, 2)",
                       [("run", i, s, c, json.dumps(sorted(k))) for i, (s, c, k) in enumerate(observed)])
        db.commit()
    return EventDB(p)


class Odds(unittest.TestCase):
    def test_shipped_database_has_odds_and_events(self):
        with closing(sqlite3.connect(DB_PATH)) as db:
            self.assertEqual(db.execute("select count(*) from odds").fetchone()[0], len(ODDS))
            self.assertGreaterEqual(db.execute("select count(*) from events").fetchone()[0], 30)
            self.assertEqual(db.execute("select hand from events where story = 830137003").fetchone()[0], 1)

    def test_published_odds_follow_effects_not_order(self):
        t = db_with()
        self.assertEqual(t.weights(BOTTOMLESS, EventChoice(2, [CLEAN, SLOW]))[0], [0.9, 0.1])
        self.assertEqual(t.weights(BOTTOMLESS, EventChoice(2, [SLOW, CLEAN]))[0], [0.1, 0.9])
        self.assertTrue(t.weights(BOTTOMLESS, EventChoice(2, [CLEAN, SLOW]))[1].startswith("GameTora"))

    def test_shared_event_matches_every_character(self):
        good = [eff("stat", s, 20) for s in FIVE]
        bad = [eff("mood", "mood", -2)] + [eff("stat", s, -15) for s in FIVE] + [eff("status", 1)]
        t = db_with()
        for story in (501006720, 501057720):
            self.assertEqual(t.weights(story, EventChoice(1, [good, bad]))[0], [0.3, 0.7])

    def test_nothing_to_go_on_means_equal(self):
        t = db_with()
        self.assertIsNone(t.weights(501006524, EventChoice(1, [CLEAN, SLOW])))        # no odds, nothing seen
        self.assertIsNone(t.weights(BOTTOMLESS, EventChoice(2, [CLEAN, SLOW, SLOW])))  # 3 outcomes
        self.assertIsNone(t.weights(BOTTOMLESS, EventChoice(2, [CLEAN])))
        self.assertIsNone(EventDB(Path("nope.sqlite")).weights(BOTTOMLESS, EventChoice(2, [CLEAN, SLOW])))

    def test_outcomes_seen_move_the_odds(self):
        from gm.eventdb import outcome_key
        slow = outcome_key(SLOW)
        # no published odds: equal odds worth PRIOR_WEIGHT picks, then 5 Slow Metabolism picks
        t = db_with([(501006524, 1, slow)] * 5)
        w, src = t.weights(501006524, EventChoice(1, [CLEAN, SLOW]))
        self.assertAlmostEqual(w[1], (PRIOR_WEIGHT * 0.5 + 5) / (PRIOR_WEIGHT + 5))
        self.assertEqual(src, "5 seen")
        # published 10%, then 10 picks all Slow Metabolism
        t = db_with([(BOTTOMLESS, 2, slow)] * 10)
        w, src = t.weights(BOTTOMLESS, EventChoice(2, [CLEAN, SLOW]))
        self.assertAlmostEqual(w[1], (PRIOR_WEIGHT * 0.1 + 10) / (PRIOR_WEIGHT + 10))
        self.assertIn("10 seen", src)


class WhichOutcome(unittest.TestCase):
    ch = EventChoice(2, [CLEAN, SLOW])

    def test_tells_the_outcomes_apart(self):
        before = state()
        clean = state(energy=70, skill_pts=10)
        slow = state(energy=70, skill_pts=10, conditions=frozenset({4}),
                     stats={**before.stats, "speed": 395, "power": 405})
        self.assertEqual(which_outcome(self.ch, before, clean), 0)
        self.assertEqual(which_outcome(self.ch, before, slow), 1)

    def test_unclear_change_is_skipped(self):
        self.assertIsNone(which_outcome(self.ch, state(), state(energy=10, skill_pts=90)))   # fits neither
        same = EventChoice(1, [CLEAN, [*CLEAN, eff("hint", 200352)]])                       # hints aren't seen
        self.assertIsNone(which_outcome(same, state(), state(energy=70, skill_pts=10)))

    def test_energy_overflow_is_clamped(self):
        before = state(energy=90)
        self.assertEqual(which_outcome(self.ch, before, state(energy=100, skill_pts=10)), 0)


class WeightedScore(unittest.TestCase):
    def test_score_uses_odds(self):
        from gm.events import score_choice
        from gm.io import load_config
        from gm.master import no_master
        cfg, st = load_config(), state()
        ch = EventChoice(2, [CLEAN, SLOW], "preview")
        even = score_choice(ch, st, cfg, {}, no_master())
        odds = score_choice(ch, st, cfg, {}, no_master(), ([0.9, 0.1], "GameTora"))
        self.assertGreater(odds.score, even.score)          # Slow Metabolism is the unlikely outcome
        self.assertIn("2 possible outcomes, odds ~90% / ~10% (GameTora)", odds.reasons)
        self.assertIn("2 possible outcomes (averaged)", even.reasons)


if __name__ == "__main__":
    unittest.main()
