"""Selection packets, preset inputs, source-specific inheritance and the opt-in timer."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import msgpack
from fastapi.testclient import TestClient

from capture.source import JsonReplay, SourceEvent, parse_packet
from gm.events import EventTracker
from gm.inspiration import inspiration_panel, trigger_rate
from gm.io import ROOT
from gm.parse import APTITUDE_FIELDS
from gm.races import RaceLog
from gm.reroll import blue_stars, forecast, white_stars
from gm.serve import resume_events
from gm.spark_rating import chance
from gm.state import APTITUDE_KEYS, STATS, RunState
from gm.training_alert import TrainingAlerts, _balloon
from web.app import create_app

CARD = 100101
LINEAGE = (CARD, 11, 12)


def factors(*ids):
    return [{"factor_id": i} for i in ids]


def parents():
    def side(n, i):
        return dict(card_id=CARD + n, trained_chara_id=i, rank_score=10000,
                    factor_info_array=factors(102, 3203 if i == 11 else 1102, 2004601),
                    win_saddle_id_array=[1, 2],
                    succession_chara_array=[
                        dict(card_id=CARD + n + 100, position_id=10, win_saddle_id_array=[1, 3],
                             factor_info_array=factors(203, 3201 if i == 11 else 3102, 2023701)),
                        dict(card_id=CARD + n + 200, position_id=20,
                             factor_info_array=factors(301, 2103, 2013202))])
    return [side(100, 11), side(400, 12)]


def trainee(turn=78):
    return RunState(turn, dict(zip(STATS, (599, 600, 1099, 1100, 1300))), 90, card_id=CARD,
                    run_id="17", learned_skills=frozenset([901, 201, 202, 301]),
                    aptitudes={**dict.fromkeys(APTITUDE_KEYS, 6), "mile": 7, "senko": 8, "turf": 7})


def master():
    return SimpleNamespace(
        skill_meta={i: SimpleNamespace(group=i//100, group_rate=i%100, rarity=2 if i == 102 else 1)
                    for i in [101, 102, 201, 202, 301]},
        skill_groups={1: [101, 102], 2: [201, 202], 3: [301]},
        skill_spark={1: 46, 2: 237, 3: 132}, spark_skills={46: 101, 237: 201, 132: 301},
        card_skill_set={CARD: [(102, 5)]}, upgrades={CARD: [(901, 5, [])]})


def select(remaining=1):
    return dict(single_mode_factor_select_common=dict(
        lottery_remain_num=remaining, rank_score=17500, factor_select_info_array=[
            dict(lottery_id=1, factor_info_array=factors(101, 3203, CARD*100+2, 2004601))]))


class RerollTests(unittest.TestCase):
    def setUp(self):
        self.parents = parents()
        self.state = trainee()
        self.offers = [{"own": {1: 1, 32: 3, CARD: 2, 20046: 1}}]

    def model(self):
        return forecast(self.state, 17500, LINEAGE, self.parents, self.offers, master())

    def test_stat_and_rank_star_bands(self):
        self.assertEqual([blue_stars(i)[2] for i in (599, 600, 1099, 1100)], [0, .05, .05, .10])
        self.assertEqual(white_stars(6499), (.45, .5, .05))
        self.assertIsNone(white_stars(None))
        self.assertEqual([white_stars(i)[2] for i in (6500, 17499, 17500, 28799, 28800)],
                         [.05, .05, .10, .10, .125])

    def test_gold_and_double_count_once_and_keep_parent_contributions(self):
        model = self.model()
        self.assertEqual(set(model["pink"]), {32, 22, 11})
        self.assertEqual(model["green"], CARD)
        self.assertEqual(model["blue"][1][2], 0)
        self.assertEqual(model["blue"][5][2], .1)
        self.assertEqual(model["stars"], (.2, .7, .1))
        self.assertEqual(set(model["white"]), {46, 237, 132})
        for key, base in ((46, .4), (237, .25), (132, .2)):
            self.assertAlmostEqual(model["white"][key]["chance"], base*1.1**2)
        for n in range(4):
            self.assertEqual(model["white"][46]["points"][n],
                             chance([{46: n} if n else {}, {46: 1}, {46: 1}], 46))
        del self.offers[0]["own"][CARD]
        del self.offers[0]["own"][20046]
        self.state.learned_skills = frozenset([301])
        self.assertIsNone(self.model()["green"])
        self.assertGreater(self.model()["white"][46]["points"][0], 0)
        self.assertEqual(self.model()["white"][46]["chance"], 0)

    def test_incomplete_or_conflicting_snapshot_has_no_estimate(self):
        for key, stars in [(20233, 1), (100201, 3), (1, 3), (34, 2)]:
            with self.subTest(key=key):
                original = self.offers[0]["own"].copy()
                self.offers[0]["own"][key] = stars
                self.assertIn("reason", self.model())
                self.offers[0]["own"] = original
        self.state.aptitudes.pop("dirt")
        self.assertIn("reason", self.model())
        self.state = trainee(30)
        self.assertIn("reason", self.model())
        self.state = trainee()
        self.parents[0]["succession_chara_array"].pop()
        self.assertIn("reason", self.model())

    def test_source_uses_server_count_and_rejects_malformed_values(self):
        for v in (None, -1, "1", True, 0, 1, 2):
            ev = parse_packet(select(v), "test")
            self.assertEqual(ev.lottery_remaining, v if type(v) is int and v >= 0 else None)
            self.assertEqual(ev.rank_score, 17500)


class InspirationPreview(unittest.TestCase):
    def setUp(self):
        self.parents = parents()
        self.state = trainee(25)
        self.tables = {"groups": {i: [9] for i in range(1001, 1008)}, "points": {9: 10}, "g1": [1]}

    def panel(self):
        return inspiration_panel(self.state, LINEAGE, parents=self.parents, tables=self.tables, distance="mile")

    def test_per_source_affinity_and_union_use_the_selected_distance(self):
        panel = self.panel()
        preview = panel["preview"]
        # Parent = 13 cross + 10 trainee + 13 first GP + 10 second GP.
        # Only saddle 1 is G1. GP has just her own branch's 13.
        p = .05 * 1.46
        q = .01 * 1.13
        self.assertAlmostEqual(next(s for s in panel["sparks"] if s["id"] == 3203)["chances"][10], p)
        self.assertAlmostEqual(preview["odds"][32], 1 - (1-p)*(1-q))
        self.assertEqual(preview["remaining"], 2)
        self.assertEqual(preview["distance"]["next"], preview["odds"][32])
        self.assertAlmostEqual(preview["distance"]["byEnd"], 1 - ((1-p)*(1-q))**2)
        self.tables = json.loads(json.dumps(self.tables))
        self.assertEqual(self.panel()["preview"], preview)

    def test_extensions_replace_stars_and_dont_duplicate_copies(self):
        self.parents[0]["factor_extend_array"] = [dict(position_id=10, factor_id=3202)]
        panel = self.panel()
        ids = {s["id"] for s in panel["sparks"]}
        self.assertNotIn(3201, ids)
        self.assertIn(3202, ids)
        self.assertEqual(panel["total"], 18)
        self.assertAlmostEqual(panel["preview"]["odds"][32], 1-(1-.05*1.46)*(1-.03*1.13))

    def test_pending_confirmed_and_mismatched_results(self):
        self.state.turn = 31
        self.state.inspiration_active = True
        self.state.inspirations[31] = None
        self.assertEqual(self.panel()["preview"]["remaining"], 2)
        self.state.inspirations[31] = {(10, 3203)}
        p = self.panel()
        self.assertEqual(p["preview"]["remaining"], 1)
        self.assertEqual(p["rolls"][0]["hits"], [(10, 3203)])
        self.assertEqual(p["preview"]["distance"]["next"], p["preview"]["distance"]["byEnd"])
        self.state.aptitudes["mile"] = 8
        self.assertEqual(self.panel()["preview"]["distance"], dict(name="Mile", grade="S", group=32))
        self.state.aptitudes["mile"] = 6
        self.assertNotIn("byEnd", self.panel()["preview"]["distance"])
        self.state.inspirations[31] = {(11, 3403)}
        self.assertNotIn("preview", self.panel())
        self.assertIsNone(self.panel()["eligible"])
        self.state.inspirations[31] = set()
        self.state.turn = 55
        self.state.inspirations[55] = set()
        self.assertNotIn("preview", self.panel())

    def test_known_zero_unknown_and_special_factors(self):
        self.state.aptitudes.update(long=7)
        p = inspiration_panel(self.state, LINEAGE, parents=self.parents, tables=self.tables, distance="long")
        self.assertEqual(p["preview"]["distance"]["byEnd"], 0)
        self.parents[1] = None
        self.assertNotIn("preview", self.panel())
        for group, value in [(32, .1), (20046, .18), (30001, .18), (10002, .06), (CARD, .30)]:
            self.assertAlmostEqual(trigger_rate(group, 3, 2), value)
        for group in (1, 40001):
            self.assertIsNone(trigger_rate(group, 1, 2))
        self.assertEqual(trigger_rate(CARD, 3, 10), 1)

    def test_partial_catalog_and_missing_pink_are_unknown(self):
        groups = self.tables["groups"]
        original = groups.pop(1007)
        self.assertNotIn("preview", self.panel())
        groups[1007] = original
        self.parents[1]["succession_chara_array"][1]["factor_info_array"] = factors(101)
        self.assertNotIn("preview", self.panel())

    def test_cached_labels_and_guest_resolve_without_matching_local_ids(self):
        self.parents[1]["trained_chara_id"] = -45
        def fallback(ids):
            return [dict(id=i, name=f"spark {i}", color="white", stars=i % 100) for i in ids]
        with patch("gm.inspiration._labels", side_effect=fallback):
            p = inspiration_panel(self.state, LINEAGE, parents=self.parents, tables=self.tables,
                                  names={"32": "Mile"}, distance="mile")
        self.assertTrue(p["preview"]["distance"]["byEnd"])
        pink = next(s for s in p["sparks"] if s["id"] == 3203)
        self.assertEqual((pink["color"], pink["name"]), ("pink", "Mile"))


class LiveInheritance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        cfg = self.root / "config.yaml"
        shutil.copyfile(ROOT / "config.yaml", cfg)
        app = create_app(JsonReplay(self.root), cfg, self.root / "targets.json")
        self.hub = app.state.hub
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.hub.sparks.catalog = {"names": {20046: "Ramp Up", 20237: "Unstoppable", 20132: "Corners"},
                                   "cards": {CARD: "Test"}}
        self.hub.sparks.ingest(parents())
        self.enterContext(patch("capture.source.EVENTS", EventTracker()))
        self.enterContext(patch("capture.source.RACES", RaceLog()))

    def test_active_history_and_exhausted_rolls(self):
        h = self.hub
        h.last_state = trainee()
        h.lineage = h.state_lineage = LINEAGE
        h.handle(parse_packet(select(), "test"))
        with patch("gm.reroll.default_master", return_value=master()):
            result = self.client.get("/api/sparks/offers").json()
        self.assertEqual(result["remaining"], 1)
        self.assertEqual(len(result["offers"]), 1)
        self.assertEqual(result["reroll"]["pink"], [32, 22, 11])
        self.assertIsNone(h.last_state)
        newer = select(0)["single_mode_factor_select_common"]
        newer.pop("rank_score")
        newer["factor_select_info_array"].append(dict(lottery_id=2, factor_info_array=factors(202, 2201)))
        h.handle(parse_packet(dict(single_mode_factor_lottery_common=newer), "test"))
        result = self.client.get("/api/sparks/offers").json()
        self.assertEqual(len(result["offers"]), 2)
        self.assertEqual(result["remaining"], 0)
        self.assertNotIn("reroll", result)
        h.handle(SourceEvent("skip", "end", phase="idle"))
        self.assertIsNone(h.reroll)
        self.assertEqual(self.client.get("/api/sparks/offers").json()["offers"], [])

    def test_resume_restores_only_same_runs_selection(self):
        info = dict(turn=78, single_mode_chara_id=17, card_id=CARD, succession_trained_chara_id_1=11,
                    succession_trained_chara_id_2=12, skill_array=[dict(skill_id=301, level=1)])
        info.update({name: 7 for name in APTITUDE_FIELDS.values()})
        for i, body in enumerate([dict(chara_info=info, home_info={}), select()]):
            (self.root / f"{i}R.msgpack").write_bytes(msgpack.packb({"data": body}))
        e, = resume_events(str(self.root))
        self.assertEqual(e.offer_state.run_id, "17")
        self.assertEqual(e.rank_score, 17500)
        self.hub.handle(e)
        self.assertEqual(self.hub.reroll["state"].card_id, CARD)
        (self.root / "2R.msgpack").write_bytes(msgpack.packb({"data": {"friend_support_card_data": {},
                                                                          "succession_trained_chara_data": {}}}))
        (self.root / "3R.msgpack").write_bytes(msgpack.packb({"data": select()}))
        self.assertIsNone(resume_events(str(self.root))[0].offer_state)

    def test_mismatched_career_cannot_reuse_an_old_build(self):
        h = self.hub
        h.last_state = trainee()
        h.lineage = h.state_lineage = LINEAGE
        ev = parse_packet(select(), "test")
        ev.career_id = "18"
        h.handle(ev)
        result = self.client.get("/api/sparks/offers").json()
        self.assertEqual(result["remaining"], 1)
        self.assertIn("reason", result["reroll"])
        self.assertEqual(result["offers"][0]["own"]["20046"], 1)

    def test_live_alert_toggle_is_run_checked(self):
        h = self.hub
        h.alerts.send = Mock()
        h.handle(SourceEvent("skip", "timer", training=dict(card=CARD, start=10, end=50)))
        url = "/api/training-alert"
        body = {"enabled": True, "start": 10}
        self.assertEqual(self.client.post(url, json=body).status_code, 400)  # JSON replay
        h.alerts.available = True
        self.assertEqual(self.client.post(url, json=dict(body, start=11)).status_code, 409)
        self.assertEqual(self.client.post(url, json=dict(body, enabled="true")).status_code, 400)
        with patch("web.app.time.time", return_value=40):
            self.assertEqual(self.client.post(url, json=body).json(), {"enabled": True})
        self.assertTrue(h.status["meta"]["training"]["notify"])
        h.alerts.check(h.training, 50)
        h.alerts.send.assert_called_once_with("Test")
        with patch("gm.training_alert.write_json", side_effect=OSError):
            self.assertEqual(self.client.post(url, json=dict(body, enabled=False)).status_code, 500)
        self.assertTrue(h.alerts.enabled)


class Notifications(unittest.TestCase):
    def test_opt_in_only_one_per_start_restart_cancellation_and_no_stale_alert(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "alerts.json"
            send = Mock()
            timer = dict(card=CARD, start=10, end=20, name="Test")
            alert = TrainingAlerts(path, "relay", send)
            alert.available = True
            alert.check(timer, 10)
            alert.check(timer, 20)
            self.assertFalse(path.exists())
            alert.configure(True)
            alert.check(timer, 20)
            send.assert_not_called()
            for now in (12, 19, 20, 20, 21):
                alert.check(timer, now)
            send.assert_called_once_with("Test")
            alert = TrainingAlerts(path, "relay", send)
            alert.available = True
            self.assertTrue(alert.enabled)
            alert.check(timer, 19)
            alert.check(timer, 20)
            timer.update(start=30, end=40)
            alert.check(timer, 34)
            alert.check(None, 36)
            alert.check(timer, 40)
            send.assert_called_once()
            alert.check(timer, 38)
            alert.configure(False)
            alert.check(timer, 41)
            send.assert_called_once()
            alert.configure(True)
            timer.update(start=50, end=60)
            alert.check(timer, 56)
            alert.check(timer, 60)
            self.assertEqual(send.call_count, 2)

    @unittest.skipUnless(sys.platform == "win32", "Shell notification API")
    def test_native_icon_always_removed_without_sending_a_real_notification(self):
        import win32gui as gui
        with (patch.object(gui, "CreateWindow", return_value=100), patch.object(gui, "DestroyWindow") as destroy,
              patch.object(gui, "LoadImage", return_value=42), patch.object(gui, "DestroyIcon"),
              patch.object(gui, "Shell_NotifyIcon") as shell, patch.object(gui, "PumpWaitingMessages", return_value=1)):
            _balloon("Example")
            self.assertEqual([c.args[0] for c in shell.call_args_list], [gui.NIM_ADD, gui.NIM_MODIFY, gui.NIM_DELETE])
            self.assertIn("Example", shell.call_args_list[1].args[1][6])
            destroy.assert_called_once_with(100)
            shell.side_effect = [None, RuntimeError("no shell"), None]
            with self.assertRaises(RuntimeError):
                _balloon("Example")
            self.assertEqual(shell.call_args.args[0], gui.NIM_DELETE)
            self.assertEqual(destroy.call_count, 2)
