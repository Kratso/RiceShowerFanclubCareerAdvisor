import base64
import gzip
import json
import struct
import unittest
import os
import tempfile
import msgpack
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from capture.source import CarrotBlenderUdp, JsonReplay, parse_packet
from gm.race_watch import course_markers, extract, match_clock, saved_replay
from gm.serve import resume_events
from web.app import create_app


def scenario():
    pack = struct.pack
    raw = pack("<ifiiiiii", 0, 0, 2, 12, 31, 0, 2, 28)
    for t in (0, 1):
        raw += pack("<f", t) + pack("<f2xHH2x", t * 20, 2000, 900 - t) * 2
    raw += pack("<i", 0) + pack("<i23xf", 1, 1) + pack("<i23xf", 0, .9)
    raw += pack("<ii", 0, 2)
    for t in (.25, .75):
        raw += pack("<hfbbii", 14, t, 3, 2, 1, 99999999)
    return base64.b64encode(gzip.compress(raw)).decode()


class RaceWatch(unittest.TestCase):
    def test_course_markers(self):
        markers = course_markers(2000, 10504)
        self.assertEqual([(m["label"], round(m["at"])) for m in markers],
                         [("Pace Down break", 833), ("C3", 1200), ("Late race", 1333),
                          ("C4", 1450), ("Last spurt", 1667)])
        self.assertEqual(markers[3]["end"], 1690)
        for cid in (None, 10301, 10504):
            self.assertEqual(len(course_markers(1000, cid)), 3)
        self.assertEqual(course_markers(None, None), [])

    def test_nested_course_with_outer_roster_and_runner_spurt(self):
        raw = bytearray(gzip.decompress(base64.b64decode(scenario())))
        struct.pack_into("<f", raw, 32+2*28+4+18, 1350.5)
        body = {"room_info": {"race_instance_id": 88,
                              "race_scenario": base64.b64encode(gzip.compress(raw))},
                "race_horse_data_array": [{"frame_order": 1, "trainer_name": "First"}]}
        with patch("gm.race_watch.default_master") as get:
            master = get.return_value
            master.program_course = master.program_course_set = {}
            master.instance_course = {88: 10504}
            master.course_sets = {10504: (10005, 2000, 1, 1)}
            race, = extract(body)
        self.assertEqual(len(race["markers"]), 5)
        self.assertEqual(race["runners"][0]["spurt"], 1350.5)
        self.assertEqual(race["runners"][0]["trainer"], "First")
        self.assertIsNone(race["runners"][1]["spurt"])

    def test_missed_packet_uses_matching_local_race(self):
        snapshot = {"race": {"time": .35, "finish": .9}}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, LOCALAPPDATA=tmp):
            folder = Path(tmp) / "Documents" / "Saved races" / "Champions meeting"
            folder.mkdir(parents=True)
            horses = [{"finishOrder": 0, "finishTimeRaw": .9,
                       "responseHorseData": {"frame_order": 2, "trainer_name": "Second"}}]
            record = {"raceHorse": horses, "raceType": "Champions", "simDataBase64": scenario(),
                      "private": "never export"}
            file = folder / "match.json"
            file.write_text(json.dumps(record))
            (folder / "partial.json").write_text("{")
            (folder / "wrong.json").write_text(json.dumps(dict(record, raceHorse=[])))
            app = create_app(CarrotBlenderUdp())
            client = TestClient(app)
            probe = Path(tmp) / "RiceSetupProbe"
            probe.mkdir(exist_ok=True)
            (probe / "live.json").write_text(json.dumps(snapshot))
            with patch.object(Path, "home", return_value=Path(tmp)):
                data = client.get("/api/races?follow=true").json()
                self.assertEqual(data["clock"], {"matched": True, "time": .35, "index": 0})
                self.assertEqual(data["races"][0]["runners"][1]["trainer"], "Second")
                self.assertNotIn("never export", json.dumps(data))
                self.assertTrue(data["revision"])
                self.assertFalse(client.get("/api/races", params={"revision": data["revision"]}).json()["races"])
                self.assertIsNone(saved_replay({"race": {"time": .35, "finish": .91}}))
                os.utime(file, (1, 1))
                self.assertIsNone(saved_replay(snapshot))

    def test_nested_replay_binds_outer_roster(self):
        body = {"single_mode_load_common": {"race_start_info": {"race_horse_data": [
            {"frame_order": 2, "trainer_name": "Second"}]},
            "venus_data_set": {"race_scenario": scenario()}}}
        race, = parse_packet({"data": body}, "test").races
        self.assertEqual(race["runners"][1]["trainer"], "Second")
        for key in ("daily_race", "legend_race", "champions_meeting", "practice_race"):
            result = {"race_scenario": scenario(), "race_horse_data_array": [{"frame_order": 1}]}
            self.assertEqual(len(extract({key: result})), 1)

    def test_room_restart_without_career(self):
        body = {"race_scenario": scenario(), "race_result": {"room_id": 88}, "race_horse_data_array": [
            {"frame_order": 2, "trainer_name": "Second", "viewer_id": 445566},
            {"frame_order": 1, "owner_trainer_name": "First"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "100R.msgpack"
            path.write_bytes(msgpack.packb({"data": body}))
            (Path(tmp) / "101R.msgpack").write_bytes(msgpack.packb({"data": {"race_scenario": "bad"}}))
            (Path(tmp) / "102R.msgpack").write_bytes(msgpack.packb({"data": {}}))
            event, = resume_events(tmp)
            self.assertEqual(event.kind, "skip")
            race, = event.races
            self.assertEqual(race["title"], "Room match")
            self.assertEqual([h["trainer"] for h in race["runners"]], ["First", "Second"])
            self.assertNotIn("445566", json.dumps(race))
            self.assertTrue(match_clock({"race": {"time": .7, "finish": .9}}, event.races)["matched"])
            os.utime(path, (1, 1))
            self.assertFalse(resume_events(tmp))

    def test_follow_game(self):
        races = extract({"race_scenario": scenario()})
        sample = {"race": {"time": .5, "finish": .9}}
        self.assertFalse(match_clock(sample, races * 2)["matched"])
        self.assertIsNone(match_clock({"race": {"time": -1, "finish": .9}}, races))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, LOCALAPPDATA=tmp):
            app = create_app(JsonReplay("examples"))
            app.state.hub.races = races
            client = TestClient(app)
            path = Path(tmp) / "RiceSetupProbe"
            url = "/api/races?follow=true"
            self.assertIsNone(client.get(url).json()["clock"])
            self.assertTrue((path / "race.active").exists())
            file = path / "live.json"
            for t in (0, .2, .2, .85, .3, 1.5):
                sample["race"]["time"] = t
                file.write_text(json.dumps(sample))
                self.assertEqual(client.get(url).json()["clock"],
                                 {"matched": True, "time": min(t, 1), "index": 0})
            self.assertIsNone(client.get("/api/races").json()["clock"])
            os.utime(file, (1, 1))
            self.assertIsNone(client.get(url).json()["clock"])

    def test_trial_batch(self):
        start = {"race_instance_id": 0, "race_horse_data_array": [
            {"frame_order": 2, "trainer_name": "Trainer", "viewer_id": 445566, "running_style": 3},
            {"frame_order": 1, "running_style": 1}]}
        result = {"race_scenario": scenario()}
        ev = parse_packet({"data": {"race_start_params_array": [start] * 3,
                                    "race_result_array": [result, {"race_scenario": "bad"}, result]}}, "test")
        self.assertEqual(len(ev.races), 2)
        race = ev.races[0]
        self.assertEqual(race["frames"][1][1], [20, 20, 899])
        self.assertEqual(race["runners"][1]["review"]["blocked"], 0)
        self.assertEqual(race["runners"][1]["style"], "Late")
        self.assertEqual(race["runners"][1]["rank"], 1)
        self.assertEqual([e[:2] for e in race["events"]], [[.25, 1], [.75, 1]])
        self.assertEqual(race["runners"][1]["trainer"], "Trainer")
        self.assertNotIn("445566", json.dumps(ev.races))

    def test_latest_replay(self):
        app = create_app(JsonReplay("examples"))
        client = TestClient(app)
        self.assertEqual(client.get("/races").status_code, 200)
        self.assertFalse(client.get("/api/races").json()["races"])
        body = {"venus_data_set": {"race_scenario": scenario(), "race_start_info": {
            "race_horse_data": [{"frame_order": 1, "single_mode_chara_id": 3}]}}}
        app.state.hub.handle(parse_packet({"data": body}, "test"))
        app.state.hub.handle(parse_packet({}, "other"))
        data = client.get("/api/races").json()
        self.assertTrue(data["races"][0]["runners"][0]["trainee"])
        self.assertFalse(client.get("/api/races", params={"revision": data["revision"]}).json()["races"])
        self.assertFalse(extract({"race_scenario": "broken"}))
