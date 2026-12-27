"""The multi-turn plan (gm/planner.py) and its wiring into evaluate.advise."""
from __future__ import annotations

import copy
import json
import unittest
from collections import ChainMap
from pathlib import Path
from unittest import mock

from gm import lookahead as la
from gm import planner as pl
from gm.evaluate import Recommendation, advise
from gm.state import Command, FragmentIcon
from gm.io import load_config, load_state
from gm.mechanics import Color, Fragment, FragType, wisdom_color_from_full
from gm.serialize import advice_to_dict

ROOT = Path(__file__).resolve().parent.parent
CFG = load_config(ROOT / "config.yaml")
R, B, Y = Color.RED, Color.BLUE, Color.YELLOW


def config(**planner):
    cfg = copy.deepcopy(CFG)
    cfg["planner"] = planner
    return cfg


def plan(turn=43, end=48, **kw):
    model = la.Model(turn=turn, max_energy=100, v_train=60, fail_cost=35, forced=kw.pop("forced", frozenset()))
    kw = {"red_push": True, "v_target": 260, "v_other": 150, "v_shard": 19} | kw
    return pl.Plan(turn=turn, end=end, model=model, **kw)


def push_state(turn=44, colours=(R, R, B), energy=60):
    state = load_state(ROOT / "examples" / "turn_classic_june.json")
    state.turn, state.energy = turn, energy
    state.tree = [Fragment(c, FragType.SPD) for c in colours]
    state.crystals, state.wisdom_ready, state.objective_turns = [], False, []
    return state


class Trees(unittest.TestCase):
    def test_settled_trees_match_the_game_rule(self):
        for colours in ([R, B, Y, B, R, B, B, Y], [B, R, R, R, Y, R, R, R]):
            self.assertEqual(pl.target_odds(pl.tree_key(colours, R)), wisdom_color_from_full(colours).get(R, 0.0))

    def test_one_red_anchor_needs_the_majority(self):
        many, few = [R, R, R, R, B, R, B, B], [R, B, B, B, B, B, Y, B]
        self.assertEqual(pl.target_odds(pl.tree_key(many, R)), 1.0)
        self.assertLess(pl.target_odds(pl.tree_key(few, R)), 0.1)

    def test_a_tree_never_overfills(self):
        self.assertEqual(pl.add_shards((7, True, True, 0), (True, True))[0], 8)


class ForwardModel(unittest.TestCase):
    def test_shipped_boards_are_usable(self):
        table = json.loads(pl.BOARDS_PATH.read_text(encoding="utf-8"))["boards"]
        self.assertGreaterEqual(len(table), 200)
        for board in table:
            self.assertTrue({"train", "wit"} <= {o[0] for o in board})
            for kind, value, colour, count, anc in board:
                self.assertIn(kind, pl.ENERGY)
                self.assertTrue(0 <= value <= 2 and colour in "rby" and 0 <= count <= 2 and anc in (0, 1))

    def test_more_energy_is_never_worse(self):
        p = plan(with_tree=False, red_push=False)
        vals = [p.value(44, e) for e in range(0, 101, 5)]
        self.assertEqual(vals, sorted(vals))

    def test_a_fuller_red_tree_is_worth_more(self):
        p = plan()
        vals = [p.value(44, 60, pl.tree_key([R] * n, R)) for n in range(9)]
        self.assertEqual(vals, sorted(vals))

    def test_probabilities_add_up(self):
        steps, end = plan(forced=frozenset({45})).walk(60, pl.tree_key([R, B, R], R))
        self.assertAlmostEqual(sum(end.values()), 1.0)
        self.assertEqual([s["turn"] for s in steps], [44, 45, 46, 47])
        for s in steps:
            self.assertAlmostEqual(sum(s["share"].values()), 1.0)
        self.assertEqual(set(steps[1]["share"]), {"race"})

    def test_off_colour_tree_is_absorbed_and_refilled(self):
        steps, end = plan(turn=41).walk(100, (8, False, False, 0))
        self.assertAlmostEqual(steps[0]["pop"], 1.0)
        self.assertGreater(sum(p for (_, tr), p in end.items() if tr[0] == 8 and pl.target_odds(tr) >= .5), 0)

    def test_ready_red_is_kept(self):
        _, end = plan().walk(60, pl.FULL)
        self.assertEqual({tr for _, tr in end}, {pl.FULL})

    def test_energy_matters_most_when_the_push_is_on_the_edge(self):
        def rest_push(shards, energy=20):
            tree, tree_plan, plain = pl.tree_key([R] * shards, R), plan(turn=45), plan(turn=45, with_tree=False)
            return sum(sign * (tree_plan.value(46, e, tree) - plain.value(46, e))
                       for sign, e in ((1, energy + 50), (-1, energy)))
        self.assertGreater(rest_push(4), 10)             # needs a double on both turns left
        self.assertLess(rest_push(7, 60), 0)             # safe: Red's own +50 is coming

    def test_summer_has_no_races_or_outings(self):
        kinds = {key[0] for b in pl.boards(38, 40, True, True, True) for key, _ in b}
        self.assertEqual(kinds, {"train", "wit", "rest"})

    def test_missing_table_falls_back(self):
        pl.board_table.cache_clear()
        pl.boards.cache_clear()
        try:
            with mock.patch.object(pl, "BOARDS_PATH", ROOT / "data" / "no_such_file.json"):
                self.assertEqual(len(pl.board_table()), 1)
                self.assertGreater(plan().value(44, 60), 0)
        finally:
            pl.board_table.cache_clear()
            pl.boards.cache_clear()


class Wiring(unittest.TestCase):
    def test_current_training_failure_leaves_tree_unchanged(self):
        state = push_state(turn=47, colours=(R,) * 6)
        cmd = Command("speed", "train", fail_rate=.52, fragment=FragmentIcon(R, FragType.SPD, 2))
        rec = Recommendation(cmd, 0)
        p = plan(turn=47)
        self.assertEqual(pl.outline(state, CFG, rec, p)["ready"], .48)
        cmd.fail_rate = 1
        self.assertEqual(pl.tree_outcomes(rec, state, True), {pl.tree_key([R] * 6, R): 1.0})
        self.assertEqual(pl.outline(state, CFG, rec, p)["ready"], 0)
        rec.absorb = R
        self.assertEqual(pl.tree_outcomes(rec, state, True), {pl.EMPTY: 1.0})

    def test_push_term_only_in_a_red_push(self):
        on, off = config(score=True), config(score=False)
        ordinary = load_state(ROOT / "examples" / "turn_classic_june.json")
        self.assertEqual([(r.label, r.score) for r in advise(ordinary, on).ranked],
                         [(r.label, r.score) for r in advise(ordinary, off).ranked])
        self.assertTrue(any("push" in r.breakdown for r in advise(push_state(), on).ranked))
        self.assertFalse(any("push" in r.breakdown for r in advise(push_state(), off).ranked))

    def test_the_term_is_part_of_the_score(self):
        for r in advise(push_state(energy=30), config(score=True)).ranked:
            self.assertAlmostEqual(r.score, sum(r.breakdown.values()), delta=0.5)

    def test_experimental_setting_follows_the_advisor(self):
        cfg = config(score="experimental")
        self.assertFalse(pl.scoring(cfg))
        self.assertTrue(pl.scoring(cfg | {"advisor": "experimental"}))
        self.assertTrue(pl.scoring(config(score=True)))
        self.assertFalse(pl.scoring({}))

    def test_plan_reaches_the_anchor_and_the_panel(self):
        state, cfg = push_state(), config(enabled=True)
        d = json.loads(json.dumps(advice_to_dict(state, advise(state, cfg), cfg)))["plan"]
        self.assertEqual([s["turn"] for s in d["steps"]], [45, 46, 47])
        self.assertEqual(d["anchor"], 48)
        self.assertTrue(0 < d["ready"] <= 1)

    def test_held_red_is_ready(self):
        state = load_state(ROOT / "examples" / "turn46_red_full.json")
        d = advise(state, config(enabled=True)).plan
        self.assertEqual((d["anchor"], d["ready"], d["held"]), (48, 1.0, True))
        self.assertTrue(all(s["shards"] == 8 for s in d["steps"]))

    def test_no_plan_when_off_or_at_the_end(self):
        self.assertIsNone(advise(push_state(), config(enabled=False)).plan)
        self.assertIsNone(advise(push_state(turn=77), config(enabled=True)).plan)

    def test_same_state_same_plan(self):
        cfg = config(enabled=True, score=True)
        self.assertEqual(advise(push_state(), cfg).plan, advise(push_state(), cfg).plan)

    def test_partial_config(self):
        self.assertIsInstance(pl.settings({"planner": {"enabled": True}}), ChainMap)
        self.assertEqual(pl.settings({"planner": None})["boards"], 16)


if __name__ == "__main__":
    unittest.main()
