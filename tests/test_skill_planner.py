"""Interactive plans, live preset progress and pre-career coverage."""
from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml
from fastapi.testclient import TestClient

from capture.source import JsonReplay, SourceEvent
from gm import skills, skill_targets
from gm.io import ROOT, load_config, load_state
from gm.parse import default_master
from web.app import create_app


class ConstrainedPlan(unittest.TestCase):
    def setUp(self):
        self.master = SimpleNamespace(skill_meta={
            i: SimpleNamespace(group=g, group_rate=r) for i, g, r in [(1, 1, 1), (2, 1, 2), (3, 2, 1)]})
        self.options = [skills.SkillOption(1, "Base", 30, 0, -1),
                        skills.SkillOption(2, "Upgrade", 40, 0, 4, needs=[1]),
                        skills.SkillOption(3, "Alternative", 50, 0, 10)]

    def solve(self, budget, required=(), excluded=()):
        rules = skills.SkillRules(frozenset(required), frozenset(excluded))
        return {p.id for p in skills.plan(None, {}, budget, self.options, self.master, rules=rules)}

    def test_lower_tier_can_upgrade_and_shared_cost_is_reserved_once(self):
        self.assertEqual(self.solve(70), {3})
        self.assertEqual(self.solve(70, [1]), {1, 2})
        self.assertEqual(self.solve(70, [1, 2]), {1, 2})
        self.assertEqual(self.solve(69, [2]), set())
        self.assertEqual(self.solve(30, [1]), {1})
        self.assertEqual(self.solve(120, [1, 2]), {1, 2, 3})

    def test_exclusion_blocks_dependents_and_conflicts_are_explicit(self):
        self.assertEqual(self.solve(120, excluded=[1]), {3})
        self.assertEqual(self.solve(120, [1], [2]), {1, 3})
        with self.assertRaisesRegex(ValueError, "Base"):
            self.solve(120, [2], [1])
        with self.assertRaisesRegex(ValueError, "shop changed"):
            self.solve(120, [4])


DECK = [30028, 30140, 30139, 30137, 30138, 30134]
TRAINEE, GOLD, BASE = 101001, 200511, 200512


def family():
    return [dict(card_id=100101 + i*100, trained_chara_id=i, rank_score=25,
                 factor_info_array=[{"factor_id": 2015901}],
                 succession_chara_array=[dict(card_id=cid, position_id=pos, factor_info_array=[{"factor_id": 2004601}])
                                         for cid, pos in [(100301, 10), (101301, 20)]])
            for i in [1, 2]]


@unittest.skipUnless(default_master().spark_skills, "needs master.mdb with skills and factors")
class SkillPlanner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        cfg = load_config()
        cfg.update(updates={"check": False}, reports={"auto_send": False})
        self.config = self.folder / "config.yaml"
        self.config.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        self.master = m = default_master()
        self.s = s = load_state(ROOT / "examples" / "turn_classic_june.json")
        s.card_id, s.talent_level, s.run_id, s.start_time = TRAINEE, 5, "123", "2026-03-20 02:00:00"
        s.learned_skills, s.skill_pts = frozenset(), 380
        s.deck_cards = dict.fromkeys(DECK, 75)
        s.skill_tips = {m.skill_group[i]: 3 for i in (*m.card_hint_skills[30139], GOLD)}
        self.event = SourceEvent("state", "test", state=s, lineage=(TRAINEE, 1, 2))
        self.connect()
        self.hub.store().set_run(s.run_id, {"goal": {"type": "tt", "style": "senko", "distance": "mile"},
                                             "spark_preset": "CM24 Pace"})

    def connect(self):
        app = create_app(JsonReplay(self.folder / "empty"), self.config, store_path=self.folder / "targets.json")
        self.hub, self.live = app.state.hub, app.state.live_setup
        self.hub.sparks.roster = {"rows": family()}
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def state(self, final=True):
        if final:
            self.s.turn, self.s.final_phase = 78, True
        events = self.hub.handle(self.event)
        self.assertEqual(events[0]["type"], "advice", events[-1])
        return events[0]["data"]["skills"]

    def edit(self, required=(), excluded=(), **override):
        body = dict(required=required, excluded=excluded, seq=self.hub.count, run=self.s.run_id)
        return self.client.post("/api/skills", json={**body, **override})

    def test_all_objectives_share_rules_broadcast_and_reset(self):
        self.s.aptitudes = dict(senko=6, mile=7, short=7, middle=5, long=3)
        self.s.learned_skills = frozenset([201032, 201051])  # fractional rating from aptitudes
        automatic = self.state()
        saved = self.hub.store().path.read_bytes()
        with self.client.websocket_connect("/ws") as ws:
            original = ws.receive_json()["data"]
            self.assertEqual(ws.receive_json()["type"], "status")
            self.assertEqual(self.edit([GOLD, BASE], [200682]).status_code, 200)
            update = ws.receive_json()["data"]
        shop = update["skills"]
        self.assertEqual(shop["targets"], automatic["targets"])
        self.assertEqual(shop["reserved"], next(o["total"] for o in shop["options"] if o["id"] == GOLD))
        for key, tab, name in [("plan", "goal", "activity"), ("rating_plan", "rating", "rating"),
                               ("parent_plan", "parent", "parent")]:
            ids = {x["id"] for x in shop[key]}
            self.assertTrue({GOLD, BASE} <= ids)
            self.assertFalse({200681, 200682} & ids)
            self.assertEqual(update["final"][name]["skills"], shop[key])
            self.assertLessEqual(shop[key+"_cost"], shop["sp_end"])
            diff = shop["changes"][tab]
            self.assertEqual(set(diff), {"rating", "tt", "sparks"})
            self.assertEqual(diff["rating"], update["final"][name]["score"] - original["final"][name]["score"])
            self.assertEqual(diff["tt"], update["final"][name]["tt"] - original["final"][name]["tt"])
        self.assertEqual(self.edit().status_code, 200)
        self.assertEqual(self.hub.latest["data"], original)
        self.assertEqual(self.hub.store().path.read_bytes(), saved)

    def test_career_check_tracks_edits_without_changing_the_board(self):
        self.s.skill_pts = 3200
        self.s.skill_upgrades = tuple((cid, 1, 1) for _, _, conds in self.master.upgrades[TRAINEE]
                                      for _, _, cid in conds)
        shop = self.state()
        evo = next(e for e in self.hub.automatic.skills.evolutions if e.unlocked and e.base)
        self.assertIn(evo.base, {o["id"] for o in shop["options"]})
        original = self.hub.latest["data"]
        for required, excluded, expected in [([evo.base], [], "plan"), ([], [evo.base], "now")]:
            self.assertEqual(self.edit(required, excluded).status_code, 200)
            data = self.hub.latest["data"]
            check = next(e["check"] for e in data["skills"]["evolutions"] if e["name"] == evo.name)
            self.assertEqual(check["status"], expected)
            row = next(r for r in data["career_check"]["rows"] if r["label"] == evo.name)
            self.assertEqual(row["text"], check["note"])
            self.assertEqual(data["actions"], original["actions"])
            self.assertEqual(data["tree"], original["tree"])
        self.assertEqual(self.edit().status_code, 200)
        self.assertEqual(self.hub.latest["data"], original)

    def test_infeasible_and_invalid_edits_keep_a_recoverable_plan(self):
        self.state()
        self.assertEqual(self.edit([GOLD, 200681]).status_code, 200)
        old = self.hub.latest
        k = old["data"]["skills"]
        self.assertGreater(k["short"], 0)
        self.assertTrue(any(r["label"] == "Skill budget" and str(k["short"]) in r["text"]
                            for r in old["data"]["career_check"]["rows"]))
        self.assertEqual(k["short"], k["reserved"] - k["sp_end"])
        self.assertFalse(k["plan"] or k["now"] or k["rating_plan"] or k["parent_plan"] or k["changes"])
        self.assertEqual(self.edit([GOLD], [BASE]).status_code, 400)
        self.assertEqual(self.edit([GOLD], [GOLD]).status_code, 400)
        self.assertEqual(self.edit([], [99999999]).status_code, 400)
        self.assertEqual(self.edit([True]).status_code, 400)
        self.assertEqual(self.edit([], seq=1).status_code, 409)
        self.assertEqual(self.edit([], run="different").status_code, 409)
        with patch("web.app.write_json", side_effect=OSError()):
            self.assertEqual(self.edit().status_code, 500)
        self.assertIs(self.hub.latest, old)
        self.assertEqual(self.edit([GOLD]).status_code, 200)
        self.assertTrue(self.hub.latest["data"]["skills"]["now"])

    def test_reconnect_price_change_purchase_and_new_career(self):
        self.state(final=False)
        self.assertEqual(self.edit([GOLD, BASE], [200682]).status_code, 200)
        self.connect()
        restored = self.state(False)
        self.assertEqual(restored["required"], sorted([GOLD, BASE]))
        self.s.skill_tips[self.master.skill_group[GOLD]] = 5
        self.assertLess(self.state(False)["reserved"], restored["reserved"])
        self.s.learned_skills = frozenset([BASE])
        k = self.state(False)
        self.assertEqual(k["required"], [GOLD])
        self.assertEqual(k["reserved"], skills.price(GOLD, self.s))
        self.s.learned_skills = frozenset([GOLD])
        k = self.state()
        self.assertFalse(k["required"] or k["reserved"])
        self.assertFalse({BASE, GOLD} & {o["id"] for o in k["options"]})
        self.assertEqual(k["excluded"], [200682])
        self.s = replace(self.s, start_time="2026-03-20 03:00:00")
        self.event = replace(self.event, state=self.s, lineage=None)
        self.assertFalse(self.state()["excluded"])
        self.assertIsNone(self.hub.lineage)

    def test_saving_switching_and_clearing_preset_while_a_plan_is_active(self):
        from gm.career import preset
        self.state(False)
        self.edit([GOLD])
        custom = dict(preset(([49], [118])), watch=[BASE], pinkMin=1, blueMin=1,
                      gpPinkMode="Prefer", gpBlueMode="Prefer")
        self.assertEqual(self.client.post("/api/sparks/presets", json=dict(name="Custom", preset=custom)).status_code, 200)

        def select(name):
            body = dict(scope="run", goal={"type": "cm", "style": "senko", "distance": "mile"}, spark_preset=name)
            self.assertEqual(self.client.post("/api/targets", json=body).status_code, 200)
            return self.hub.latest["data"]["skills"]

        k = select("Custom")
        self.assertEqual(k["required"], [GOLD])
        self.assertEqual(k["objective"], "activity")
        self.assertEqual([r["id"] for r in k["targets"]["rows"]], [200492, 201182, BASE])
        body = dict(name="Custom", previous=custom, preset=dict(custom, must=[46]))
        self.assertEqual(self.client.post("/api/sparks/presets", json=body).status_code, 200)
        self.assertEqual(self.hub.latest["data"]["skills"]["targets"]["rows"][0]["id"], 200462)
        k = select("")
        self.assertIsNone(k["targets"])
        self.assertEqual(k["required"], [GOLD])

    def test_tracking_follows_hint_levels_upgrades_chains_and_inspirations(self):
        self.s.deck_cards[30010] = 60
        del self.s.deck_cards[30134]
        goal = dict(must=[46, 49, 58, 118], nice=[118, 1009, 1015], watch=[BASE, 200682], parents=family())

        def targets():
            opts = skills.options(self.s, self.hub.cfg, self.master)
            t = skill_targets.track(self.s, self.master, goal, opts)
            self.assertEqual(len(t["rows"]), 7)
            return {r["id"]: r for r in t["rows"]}

        r = targets()
        self.assertEqual(r[200462]["inspirations"], 1)
        self.assertTrue(r[200492]["cards"])
        self.assertIn(30010, {c["id"] for c in r[200582]["chains"]})
        self.assertEqual((r[201182]["status"], r[201182]["hint"], r[201182]["priority"]), ("hinted", 3, "must"))
        self.assertEqual(r[BASE]["status"], "available")
        self.s.learned_skills = frozenset([GOLD, 201181])
        self.s.chains = [dict(card=30010, status="complete", step=3)]
        self.s.turn = 55
        r = targets()
        self.assertEqual(r[201182]["status"], "learned")
        self.assertEqual(r[BASE]["status"], "learned")
        self.assertFalse(r[200462]["inspirations"] or r[200582]["chains"])
        self.s.final_phase = True
        self.assertFalse(targets()[200492]["cards"])
        self.assertIsNone(skill_targets.track(self.s, self.master, {}, []))

    def test_removing_a_penalty_costs_sp_and_restores_its_rating(self):
        from gm import rating
        # A purchase of the same id as the held penalty removes it, even without a hint.
        bad, course, upgrade = 200103, 200102, 200101
        self.s.learned_skills = frozenset([bad])
        k = self.state()
        remove = next(o for o in k["options"] if o["id"] == bad)
        self.assertTrue(remove["name"].startswith("Remove "))
        self.assertEqual((remove["price"], remove["rating"], remove["tt"], remove["spark"]), (40, 129, 0, 0))
        self.assertFalse(skills.sp_spent(self.s))
        self.assertEqual(self.edit([bad]).status_code, 200)
        self.assertEqual(self.hub.latest["data"]["skills"]["reserved"], 40)
        self.s.skill_tips[self.master.skill_group[course]] = 0
        k = self.state()
        full = next(o for o in k["options"] if o["id"] == upgrade)
        self.assertEqual(set(full["needs"]), {bad, course})
        self.assertEqual(full["rating"], rating.purchase_gain([bad, course, upgrade], self.s, self.master))
        self.assertEqual(self.edit([upgrade], [bad]).status_code, 400)
        self.s.learned_skills = frozenset()
        k = self.state()
        self.assertEqual(k["reserved"], 0)
        self.assertNotIn(bad, {o["id"] for o in k["options"]})

    def test_evolution_satisfies_the_base_and_white_targets(self):
        self.s.learned_skills = frozenset([101001211])  # Frontier Spirit replaces Mile Maven
        k = self.state()
        self.assertFalse({200681, 200682} & {o["id"] for o in k["options"]})
        rows = skill_targets.track(self.s, self.master, dict(watch=[200681, 200682]), [])["rows"]
        self.assertEqual([r["status"] for r in rows], ["learned", "learned"])

    def test_coverage_needs_a_full_deck_and_family_and_counts_chain_sources(self):
        body = dict(trainee=TRAINEE, parents=[1, 2], deck=DECK[:5], friend=DECK[-1], preset="CM24 Pace")

        def report(**overrides):
            return self.live.report({**body, **overrides}, None, None)

        d = report()
        self.assertIn(200582, d["gaps"])
        self.assertFalse({200462, 201182, 200492} & set(d["gaps"]))
        self.assertNotIn(200582, report(friend=30010)["gaps"])
        self.assertIsNone(report(friend=None)["gaps"])
        self.assertIsNone(report(friend=DECK[0])["gaps"])
        self.assertIsNone(report(parents=[None, 2])["gaps"])
        self.assertIsNone(report(trainee=0)["gaps"])
        self.assertFalse(report(preset="")["gaps"])
        self.hub.sparks.saved["Enhanced"] = {"must": [1009, 1015], "nice": []}
        self.assertEqual(len(report(preset="Enhanced")["must"]), 1)
        self.hub.sparks.roster["rows"][0]["succession_chara_array"].pop()
        self.assertIsNone(report()["gaps"])
