"""Integration tests for preset storage, navigation and database replacement."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from capture.source import parse_packet, SourceEvent, JsonReplay
from gm import master
from gm.sparks import SparkStore


class Presets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "master.mdb"
        self.store = SparkStore(self.root, lambda: {})
        override = patch.object(master, "resolve_path", return_value=self.path)
        override.start()
        self.addCleanup(override.stop)
        self.addCleanup(master._cache.pop, str(self.path.resolve()), None)

    def test_persistence(self):
        preset = dict(must=[46], nice=[166], watch=[], green=[], greenWeight=5)
        for group in ("pink", "blue", "gpPink", "gpBlue"):
            preset[group] = []
            preset[group + "Mode"] = "Prefer"
            preset[group + "Min"] = 2
            preset[group + "Weight"] = 20
        self.store.save({"name": "Custom", "preset": preset})
        with self.assertRaises(ValueError):
            self.store.save({"name": "Custom", "preset": preset})
        with self.assertRaises(ValueError):
            self.store.save({"name": "Bad", "preset": dict(preset, gpPinkMin=4)})
        with self.assertRaises(ValueError):
            self.store.import_presets({"New": preset, "Bad": dict(preset, pinkWeight=-1)})
        self.assertNotIn("New", self.store.saved)
        with self.assertRaises(ValueError):
            self.store.import_presets({"Custom": preset})
        restored = SparkStore(self.root, lambda: {})
        self.assertEqual(restored.saved, {"Custom": preset})

    def test_roster(self):
        record = dict(card_id=100101, trained_chara_id=123, rank_score=10000,
                      factor_info_array=[{"factor_id": 103}], succession_chara_array=[], viewer_id=999)
        self.store.ingest([record], 20)
        self.store.ingest([dict(record, rank_score=2)], 10)
        with self.assertRaises(ValueError):
            self.store.ingest([record, record])
        snapshot = json.loads((self.root / "roster.json").read_text())
        self.assertNotIn("viewer_id", snapshot["rows"][0])
        self.assertEqual(snapshot["rows"][0]["rank_score"], 10000)

    @unittest.skipUnless(master.DEFAULT_PATH.is_file(), "Local master unavailable")
    def test_replace_recover(self):
        shutil.copyfile(master.DEFAULT_PATH, self.path)
        self.store.refresh()
        old = master.get_master(self.path)
        self.assertTrue(old.available)
        self.assertTrue(self.store.catalog["skills"])
        previous = self.store.catalog["fingerprint"]
        self.path.write_bytes(b"partial download")
        with self.assertLogs("gm.sparks", level="WARNING"):
            self.store.refresh()
        self.assertTrue(self.store.warning)
        self.assertIs(old, master.get_master(self.path))
        self.assertEqual(SparkStore(self.root, lambda: {}).catalog["fingerprint"], previous)
        shutil.copyfile(master.DEFAULT_PATH, self.path)
        self.store.refresh()
        self.assertFalse(self.store.warning)
        self.assertIsNot(old, master.get_master(self.path))

    def test_auto_and_selection(self):
        from web.app import Hub
        hub = Hub(JsonReplay(self.root), None)
        hub.sparks = self.store
        info = dict(card_id=100101, succession_trained_chara_id_1=12,
                    succession_trained_chara_id_2=34)
        for key, field in (("progress_info", "chara_info"), ("idle_single_mode_load_info", "single_mode_chara_light")):
            event = parse_packet({"data": {key: {field: info, "start_time": "2026-12-04 10:47:49",
                                                   "end_time": "2026-12-04 11:37:49"}}}, "test")
            hub.handle(event)
            self.assertEqual(hub.phase, "training")
            self.assertEqual(hub.training["start"], 1796381269)
            self.assertEqual(hub.training["end"] - hub.training["start"], 3000)
            self.assertEqual(hub.lineage, (100101, 12, 34))
        rows = [dict(trained_chara_id=i, card_id=100001+i, rank_score=10000,
                     factor_info_array=[{"factor_id": 2004602}], succession_chara_array=[]) for i in [12,34]]
        self.store.ingest(rows)
        self.store.catalog = {"names": {20046:"Ramp Up"}, "cards":{100101:"Test"}}
        rolls = []
        for n, key in enumerate(("single_mode_factor_select_common", "single_mode_factor_lottery_common"), 1):
            rolls.insert(0, {"lottery_id":n,"factor_info_array":[{"factor_id":2004600+n}]})
            hub.handle(parse_packet({"data": {key: {"factor_select_info_array": rolls}}}, "test"))
            hub.handle(SourceEvent("skip", "test"))
            self.assertEqual(hub.phase, "selection")
            self.assertIsNone(hub.training)
            self.assertEqual(hub.offer_seq, n)
            result = self.store.offer_data(*hub.offers)
            self.assertTrue(result["complete"])
            self.assertEqual(len(result["offers"]), n)
        self.assertGreater(result["offers"][0]["points"][46], result["offers"][1]["points"][46])
        partial = self.store.offer_data(None, rolls)
        self.assertFalse(partial["complete"])
        self.assertTrue(partial["catalogReady"])
        self.assertGreater(partial["offers"][0]["points"][46], partial["offers"][1]["points"][46])
        hub.handle(SourceEvent("skip", "finish", phase="idle"))
        self.assertIsNone(hub.offers)

    def test_selection_retains_lineage_from_light_packet(self):
        from web.app import Hub
        hub = Hub(JsonReplay(self.root), None)
        hub.sparks = self.store
        info = dict(card_id=100101, succession_trained_chara_id_1=12,
                    succession_trained_chara_id_2=34)
        hub.handle(parse_packet({"data": {"single_mode_chara_light": info}}, "test"))
        hub.handle(parse_packet({"data": {"progress_info": {
            "chara_info": {"card_id": 100101}, "start_time": "2026-12-04 10:47:49",
            "end_time": "2026-12-04 11:37:49"}}}, "test"))
        hub.handle(parse_packet({"data": {"single_mode_factor_select_common": {
            "factor_select_info_array": [{"lottery_id": 1, "factor_info_array": [{"factor_id": 102}]}]}}}, "test"))
        self.assertEqual(hub.offers[0], (100101, 12, 34))

    def test_new_veteran_available_for_live_and_resumed_rolls(self):
        import asyncio
        import msgpack
        from gm.serve import resume_events
        from web.app import Hub

        parent = dict(trained_chara_id=12, card_id=100101, rank_score=10000,
                      factor_info_array=[{"factor_id": 2004602}], succession_chara_array=[])
        training = dict(progress_info=dict(chara_info=dict(card_id=100101,
                        succession_trained_chara_id_1=12, succession_trained_chara_id_2=34),
                        start_time="2026-12-04 10:47:49", end_time="2026-12-04 11:37:49"),
                        add_trained_chara_array=[dict(parent, trained_chara_id=34)])
        selection = dict(single_mode_factor_lottery_common=dict(factor_select_info_array=[
            dict(lottery_id=i, factor_info_array=[{"factor_id": 2004600 + i}]) for i in (1, 2)]))
        packets = [{"data": body} for body in (training, selection)]
        for i, packet in enumerate(packets):
            (self.root / f"{i}R.msgpack").write_bytes(msgpack.packb(packet))
        for events in ([parse_packet(p, "test") for p in packets], resume_events(str(self.root))):
            store = SparkStore(self.root / str(len(events)), lambda: {})
            store.catalog = {"names": {20046: "Ramp Up"}, "cards": {}}
            store.ingest([parent], 1)
            hub = Hub(JsonReplay(self.root), None)
            hub.sparks = store
            asyncio.run(hub.process(events))
            result = store.offer_data(*hub.offers)
            self.assertTrue(result["complete"])
            self.assertEqual(len(result["offers"]), 2)
            self.assertEqual(len(store.people), 2)

    def test_resume_training_and_rolls(self):
        from gm.serve import resume_events
        import msgpack
        data = {"progress_info":{"chara_info":{"card_id":100101, "succession_trained_chara_id_1":12,
                                               "succession_trained_chara_id_2":34},
                                 "start_time":"2026-12-04 10:47:49","end_time":"2026-12-04 11:37:49"}}
        (self.root/"101R.msgpack").write_bytes(msgpack.packb({"data":data}))
        self.assertEqual(resume_events(str(self.root))[0].phase,"training")
        data = {"single_mode_factor_select_common":{"factor_select_info_array":[
            {"lottery_id":1,"factor_info_array":[{"factor_id":102}]}]}}
        (self.root/"102R.msgpack").write_bytes(msgpack.packb({"data": {}}))
        (self.root/"103R.msgpack").write_bytes(msgpack.packb({"data":data}))
        event = resume_events(str(self.root), last=2)[0]
        self.assertEqual(event.lineage,(100101,12,34))
        self.assertEqual(event.phase,"selection")

    def test_phase(self):
        from web.app import Hub
        hub = Hub(JsonReplay(self.root), None)
        self.assertEqual(hub.phase, "idle")
        for body, expected in [
            (dict(friend_support_card_data={}, succession_trained_chara_data={}), "setup"),
            (dict(single_mode_start_common={}), "career"),
            (dict(single_mode_finish_common={"trained_chara": [], "trained_chara_id": 0}), "idle")
        ]:
            hub.handle(parse_packet({"data": body}, "test"))
            hub.handle(SourceEvent("skip", "irrelevant"))
            self.assertEqual(hub.snapshot()[-1]["meta"]["phase"], expected)
