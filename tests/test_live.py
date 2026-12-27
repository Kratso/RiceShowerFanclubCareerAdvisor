"""Milestone 1: serialization, state sources, and the live panel server."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from capture.source import DumpDirWatcher, JsonReplay, Relay
from gm.evaluate import advise
from gm.io import ROOT, load_config, load_state
from gm.serialize import advice_to_dict

EXAMPLES = ROOT / "examples"
EXAMPLE = EXAMPLES / "turn_classic_june.json"


class IndependentSkillsTest(unittest.TestCase):
    def test_resume_in_independent_skill_menu(self):
        import msgpack
        from unittest.mock import patch
        from gm.serve import resume_events
        from gm.races import RaceLog
        from gm.events import EventTracker
        trainee = dict(turn=78, scenario_id=5, skill_point=3252, single_mode_chara_id=123)
        packet = {"data": {"end_info": {"chara_info": trainee, "home_info": None}}}
        with tempfile.TemporaryDirectory() as folder, patch("capture.source.RACES", RaceLog()), \
                patch("capture.source.EVENTS", EventTracker()):
            (Path(folder) / "123R.msgpack").write_bytes(msgpack.packb(packet))
            event, = resume_events(folder)
            self.assertTrue(event.state.final_phase)
            self.assertEqual(event.state.skill_pts, 3252)

    def test_end_info_before_and_after_skill_purchase(self):
        from unittest.mock import patch
        from capture.source import parse_packet
        from gm.races import RaceLog
        from gm.events import EventTracker
        trainee = dict(turn=78, scenario_id=5, skill_point=3307)
        with patch("capture.source.RACES", RaceLog()), patch("capture.source.EVENTS", EventTracker()):
            event = parse_packet({"data": {"end_info": {"chara_info": trainee, "home_info": None}}}, "test")
            self.assertEqual(event.kind, "state", event.message)
            self.assertEqual(event.phase, "career")
            self.assertEqual(event.state.skill_pts, 3307)
            self.assertTrue(event.state.final_phase)
            self.assertEqual(event.state.ending_sp_left, 0)
            after = parse_packet({"data": {"chara_info": dict(trainee, skill_point=5), "home_info": {}}}, "test")
            self.assertTrue(after.state.final_phase)
            self.assertEqual(after.state.ending_sp_left, 0)

try:
    import fastapi  # noqa: F401
    import httpx    # noqa: F401  (TestClient needs it)
    HAVE_WEB = True
except ImportError:
    HAVE_WEB = False

try:
    import msgpack  # noqa: F401
    HAVE_MSGPACK = True
except ImportError:
    HAVE_MSGPACK = False
NEED_MSGPACK = unittest.skipUnless(HAVE_MSGPACK, "msgpack not installed (pip install -r requirements.txt)")


def _bump(path: Path, **changes) -> None:
    """Rewrite a state file with changes and make sure its mtime moves."""
    d = json.loads(path.read_text(encoding="utf-8"))
    d.update(changes)
    before = path.stat().st_mtime_ns
    path.write_text(json.dumps(d), encoding="utf-8")
    if path.stat().st_mtime_ns == before:
        os.utime(path, ns=(before + 1_000_000, before + 1_000_000))


class TestSerialize(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()

    def test_round_trip_classic_june(self):
        state = load_state(EXAMPLE)
        d = advice_to_dict(state, advise(state, self.cfg), self.cfg)
        back = json.loads(json.dumps(d))
        self.assertEqual(back, d)
        enabled = {c.id for c in state.commands if c.enabled}
        self.assertEqual({a["id"] for a in back["actions"]}, enabled)
        self.assertEqual([a["rank"] for a in back["actions"]], list(range(1, len(enabled) + 1)))
        scores = [a["score"] for a in back["actions"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(back["turn"], 34)
        self.assertEqual(len(back["tree"]["fragments"]), 8)
        self.assertEqual(len(back["tree"]["crystals"]), 4)
        self.assertEqual(len(back["tree"]["merged"]), 2)
        self.assertAlmostEqual(sum(back["wisdom_probs"].values()), 1.0, places=3)
        speed = next(a for a in back["actions"] if a["id"] == "speed")
        self.assertEqual(speed["fragment"], {"color": "red", "type": "speed", "count": 2, "x2": True})
        for key in ("breakdown", "reasons", "gains", "fail_rate", "score"):
            self.assertIn(key, speed)
        for key in ("slack", "deadline_reason", "min_doubles"):
            self.assertIn(key, back["pace"])
        self.assertEqual({g["color"] for g in back["goddess"]}, {"blue", "red", "yellow"})

    def test_all_examples_serialize(self):
        for path in sorted(EXAMPLES.glob("*.json")):
            with self.subTest(path.name):
                state = load_state(path)
                json.dumps(advice_to_dict(state, advise(state, self.cfg), self.cfg))

    def test_only_confirmed_training_results_are_reported(self):
        from gm.parse import parse_response
        from gm.master import no_master
        packet = json.loads((ROOT / "tests/fixtures/t19_mid_tree.json").read_text(encoding="utf-8"))
        for command, result, success, failure in (
            (101, 2, "speed", None), (605, 2, "wit", None), (101, 1, None, "speed"),
            (603, 1, None, "power"), (701, 2, None, None), (390, 1, None, None), (102, None, None, None)
        ):
            with self.subTest(command=command, result=result):
                packet["data"]["command_result"] = {"command_id": command, "result_state": result}
                state = parse_response(packet, no_master())
                data = advice_to_dict(state, advise(state, self.cfg), self.cfg)
                self.assertEqual(data["successful_training"], success)
                self.assertEqual(data["failed_training"], failure)

    def test_wisdom_reaction_only_for_current_turn_activation(self):
        from gm.parse import parse_response
        from gm.master import no_master
        packet = json.loads((ROOT / "tests/fixtures/t27_wisdom_ready_tie.json").read_text(encoding="utf-8"))
        venus = packet["data"]["venus_data_set"]
        for turn, goddess, expected in ((26, 9040, None), (27, 9040, "red"), (27, 9041, "blue"), (27, 9042, "yellow")):
            with self.subTest(turn=turn, goddess=goddess):
                venus["venus_spirit_active_effect_info_array"] = [{"begin_turn": turn, "chara_id": goddess}]
                state = parse_response(packet, no_master())
                data = advice_to_dict(state, advise(state, self.cfg), self.cfg)
                self.assertEqual(data["activated_wisdom"], expected)
                self.assertEqual(data["tree"]["wisdom"]["ready"], expected is None)

    def test_example_scenarios(self):
        red = load_state(EXAMPLES / "turn46_red_full.json")
        d = advice_to_dict(red, advise(red, self.cfg), self.cfg)
        self.assertTrue(d["tree"]["wisdom"]["ready"])
        self.assertEqual(d["wisdom_probs"]["red"], 1.0)
        self.assertIn("RED", d["absorb"])
        blue = load_state(EXAMPLES / "turn29_blue_ready.json")
        d = advice_to_dict(blue, advise(blue, self.cfg), self.cfg)
        self.assertIn("BLUE", d["absorb"])
        junior = load_state(EXAMPLES / "turn03_junior.json")
        d = advice_to_dict(junior, advise(junior, self.cfg), self.cfg)
        self.assertIsNone(d["absorb"])
        self.assertIn("rest", d["disabled"])
        self.assertNotIn("rest", {a["id"] for a in d["actions"]})


class TestSources(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_json_replay_emits_on_change(self):
        f = self.tmp / "state.json"
        shutil.copy(EXAMPLE, f)
        src = JsonReplay(f)
        first = src.poll()
        self.assertEqual([e.kind for e in first], ["state"])
        self.assertEqual(first[0].state.turn, 34)
        self.assertEqual(src.poll(), [])                 # unchanged -> nothing
        _bump(f, turn=35)
        ev = src.poll()
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0].state.turn, 35)

    def test_json_replay_bad_file_reports_once_then_recovers(self):
        f = self.tmp / "state.json"
        shutil.copy(EXAMPLE, f)
        src = JsonReplay(f)
        src.poll()
        f.write_text("{ not json", encoding="utf-8")
        os.utime(f, ns=(time.time_ns(), time.time_ns()))
        self.assertEqual([e.kind for e in src.poll()], ["error"])
        self.assertEqual(src.poll(), [])
        _bump_from = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        _bump_from["turn"] = 36
        f.write_text(json.dumps(_bump_from), encoding="utf-8")
        os.utime(f, ns=(time.time_ns() + 2_000_000, time.time_ns() + 2_000_000))
        ev = src.poll()
        self.assertEqual(ev[0].state.turn, 36)

    def test_json_replay_folder_follows_last_edited(self):
        for name in ("a.json", "b.json"):
            shutil.copy(EXAMPLE, self.tmp / name)
        src = JsonReplay(self.tmp)
        self.assertEqual(len(src.poll()), 1)             # only the newest on start
        _bump(self.tmp / "a.json", turn=40)
        ev = src.poll()
        self.assertEqual((ev[0].origin, ev[0].state.turn), ("a.json", 40))

    @NEED_MSGPACK
    def test_dump_watcher_skips_unparsed_packets(self):
        import msgpack
        src = DumpDirWatcher(self.tmp)
        self.assertEqual(src.poll(), [])
        (self.tmp / "1R.msgpack").write_bytes(msgpack.packb({"data": {"something": 1}}))
        (self.tmp / "2Q.msgpack").write_bytes(b"\0" * 170 + msgpack.packb({"x": 1}))   # requests ignored
        ev = src.poll()
        self.assertEqual([e.kind for e in ev], ["skip"])
        (self.tmp / "3R.msgpack").write_bytes(msgpack.packb(
            {"data": {"chara_info": {"turn": 12, "speed": 200, "vital": 70}}}))
        ev = src.poll()
        self.assertEqual(ev[0].kind, "state")
        self.assertEqual(ev[0].state.turn, 12)
        self.assertEqual(src.poll(), [])

    @NEED_MSGPACK
    def test_relay_parses_responses_and_saves(self):
        import msgpack
        relay = Relay(port=0, save=self.tmp, on_log=None)
        relay.handle_body("/notify/response", msgpack.packb({"data": {"chara_info": {"turn": 5}}}))
        relay.handle_body("/notify/request", b"\0" * 170)
        ev = relay.poll()
        self.assertEqual([e.kind for e in ev], ["state"])
        self.assertEqual(ev[0].state.turn, 5)
        self.assertEqual(len(list(self.tmp.glob("*R.msgpack"))), 1)
        self.assertEqual(len(list(self.tmp.glob("*Q.msgpack"))), 1)


@unittest.skipUnless(HAVE_WEB, "fastapi/httpx not installed (pip install -r requirements.txt)")
class TestServer(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.file = self.tmp / "state.json"
        shutil.copy(EXAMPLE, self.file)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_switch_advisor_rescores_and_persists(self):
        from fastapi.testclient import TestClient
        from web.app import create_app

        config = self.tmp / "config.yaml"
        shutil.copy(ROOT / "config.yaml", config)
        # Both modes share low-energy scoring. At 50 the extra recovery credit is Experimental.
        board = json.loads(self.file.read_text(encoding="utf-8"))
        board["energy"] = 50
        self.file.write_text(json.dumps(board), encoding="utf-8")
        app = create_app(JsonReplay(self.file), config)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            stable = ws.receive_json()["data"]["actions"]
            self.assertEqual(ws.receive_json()["meta"]["advisor"], "stable")
            self.assertEqual(client.post("/api/advisor", json={"advisor": "other"}).status_code, 400)
            self.assertEqual(client.post("/api/advisor", json={"advisor": "experimental"}).status_code, 200)
            actions = ws.receive_json()["data"]["actions"]
            self.assertTrue(any("recovery" in a["breakdown"] for a in actions))
            self.assertNotEqual(actions, stable)
            self.assertEqual(ws.receive_json()["meta"]["advisor"], "experimental")

        with TestClient(create_app(JsonReplay(self.file), config)) as client, client.websocket_connect("/ws") as ws:
            self.assertEqual(ws.receive_json()["data"]["actions"], actions)
            self.assertEqual(ws.receive_json()["meta"]["advisor"], "experimental")
            self.assertEqual(client.post("/api/advisor", json={"advisor": "stable"}).status_code, 200)
            self.assertEqual(ws.receive_json()["data"]["actions"], stable)

    def test_switch_while_waiting_and_failed_save(self):
        from fastapi.testclient import TestClient
        from web.app import create_app

        config = self.tmp / "config.yaml"
        shutil.copy(ROOT / "config.yaml", config)
        folder = self.tmp / "empty"
        folder.mkdir()
        app = create_app(JsonReplay(folder), config)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            self.assertEqual(ws.receive_json()["meta"]["advisor"], "stable")
            self.assertEqual(client.post("/api/advisor", json={"advisor": "experimental"}).status_code, 200)
            self.assertEqual(ws.receive_json()["meta"]["advisor"], "experimental")
            app.state.hub.advisor_path = self.file / "unwritable"
            self.assertEqual(client.post("/api/advisor", json={"advisor": "stable"}).status_code, 500)
            self.assertEqual(app.state.hub.advisor, "experimental")
            self.assertEqual(app.state.hub.cfg["advisor"], "experimental")

    def test_overlay_includes_rice_shower_and_reaction_preview(self):
        from fastapi.testclient import TestClient
        from web.app import create_app

        with TestClient(create_app(JsonReplay(self.file))) as client:
            overlay = client.get("/?overlay=1").text
            self.assertIn('id="ovchibi"', overlay)
            self.assertIn('id="chibi"', overlay)
            self.assertIn('initChibi(preview)', overlay)
            preview = client.get("/overlay-preview").text
            for reaction in ("win", "loss", "training", "failure", "worried",
                             "wisdom-red", "wisdom-blue", "wisdom-yellow"):
                self.assertIn(f'value="{reaction}"', preview)

    def test_snapshot_on_connect_and_push_on_change(self):
        from fastapi.testclient import TestClient
        from web.app import create_app

        app = create_app(JsonReplay(self.file))
        with TestClient(app) as client:
            self.assertTrue(client.get("/favicon.ico").content.startswith(b"\x00\x00\x01\x00"))
            self.assertIn("<title>Rice Shower Advisor</title>", client.get("/").text)
            with client.websocket_connect("/ws") as ws:
                msg = ws.receive_json()
                self.assertEqual(msg["type"], "advice")
                self.assertEqual(msg["data"]["turn"], 34)
                self.assertEqual(ws.receive_json()["type"], "status")
                _bump(self.file, turn=35, energy=20)
                while True:                              # pump polls every 0.25 s
                    msg = ws.receive_json()
                    if msg["type"] == "advice":
                        break
                self.assertEqual((msg["data"]["turn"], msg["data"]["energy"]), (35, 20))
            latest = client.get("/api/latest").json()
            self.assertEqual(latest["advice"]["data"]["turn"], 35)


if __name__ == "__main__":
    unittest.main()
