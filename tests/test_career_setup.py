"""Run-scoped setup, restart and offer selection regressions."""
from pathlib import Path
import tempfile
import unittest

import msgpack

from capture.source import JsonReplay, SourceEvent, parse_packet
from gm.career import CareerSetup, planner_data
from gm.io import ROOT, state_from_dict
from gm.serve import resume_events
from gm.sparks import SparkStore
from gm.targets import TargetStore
from web.app import Hub
import json


class CareerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sparks = SparkStore(self.root, lambda: {})
        self.store = TargetStore(self.root / "targets.json")
        self.plan = CareerSetup(self.sparks)
        self.choice = dict(event="cm-24", style="oikomi", preset="CM24 End", link=True)
        self.hub = Hub(JsonReplay(self.root), None, self.store.path)
        self.hub.sparks = self.sparks
        self.hub.planner = self.plan
        self.hub._load_cfg()

    def test_pvp_examples(self):
        from gm.skills import pvp_guide
        from gm.targets import event_line, pvp_events
        snapshot = self.sparks.snapshot()
        presets = planner_data(self.sparks, [])["presets"]
        for event, prefix, pink, distance in (("loh-2", "LoH2", [31, 11], "short"),
                                              ("cm-26", "CM26", [32, 12], "mile")):
            for style, label in (("senko", "Pace"), ("oikomi", "End")):
                name = f"{prefix} {label}"
                self.assertEqual(self.plan.data["links"][f"{event}:{style}"], name)
                pending = self.plan.stage(dict(event=event, style=style, preset=name), self.hub.cfg)["pending"]
                self.assertEqual(pending["goal"]["distance"], distance)
                p = presets[name]
                self.assertEqual(snapshot["exampleColors"][name], dict(pink=pink, blue=[3, 4]))
                self.assertEqual((p["pink"], p["gpPink"], p["blue"], p["gpBlue"]), (pink, pink, [3, 4], [3, 4]))
                self.assertEqual((p["must"], p["nice"]), snapshot["examples"][name])
                self.assertFalse(set(p["must"]) & set(p["nice"]))
                self.assertIn(190 if style == "senko" else 202, p["must"])
        cm = pvp_events(self.hub.cfg)["cm-26"]
        self.assertEqual((cm["surface"], cm["length"]), ("dirt", 1600))
        self.assertEqual(event_line(cm, "oikomi")["stamina"], 700)
        self.assertEqual(event_line(cm, "nige", "Runaway")["stamina"], 1200)
        self.assertIn(["everyone", "acceleration", 0, 202671], pvp_guide("cm-26"))

    def test_new_links_preserve_custom_choices_and_unlinks(self):
        self.plan.path.write_text(json.dumps({"links": {"loh-2:senko": "Pace"}}))
        plan = CareerSetup(self.sparks)
        self.assertEqual(plan.data["links"]["loh-2:senko"], "Pace")
        self.assertNotIn("cm-24:senko", plan.data["links"])
        self.assertEqual(plan.data["links"]["cm-26:oikomi"], "CM26 End")
        plan.stage(dict(event="cm-26", style="oikomi", preset="End", link=False), self.hub.cfg)
        self.assertNotIn("cm-26:oikomi", CareerSetup(self.sparks).data["links"])

    def test_before_advice_then_new_run(self):
        row = dict(trained_chara_id=42, card_id=100101, rank_score=10000,
                   factor_info_array=[{"factor_id":103}], succession_chara_array=[], viewer_id=88)
        setup = parse_packet({"data":dict(friend_support_card_data={}, succession_trained_chara_data={
            "succession_trained_chara_array":[row,row]})}, "setup")
        self.hub.handle(setup)
        data = planner_data(self.sparks, self.plan.rentals)
        ids = {v["id"] for v in data["people"]}
        self.assertEqual(len(ids), 2)
        self.assertTrue(all(-2**53 < i < 0 for i in ids))
        setup.rentals = [dict(row, rank_score=9900), row]
        self.hub.handle(setup)
        self.assertIn(self.plan.rentals[1]["trained_chara_id"], ids)
        self.assertNotIn("viewer_id",json.dumps(data))
        self.plan.stage(self.choice,self.hub.cfg)
        state = state_from_dict(json.loads((ROOT/"examples/turn_classic_june.json").read_text()))
        state.run_id="123"
        self.store.set_run("123",{"stats":{"wit":1050}})
        self.hub.handle(SourceEvent("state","turn",state))
        advice=self.hub.latest["data"]
        goal=advice["targets"]["goal"]
        self.assertTrue(goal["picked"])
        self.assertEqual((goal["event"],goal["distance"],goal["style"]),("cm-24","long","oikomi"))
        self.assertEqual(advice["careerPlan"]["preset"],"CM24 End")
        self.assertEqual(self.store.run("123")["stats"],{"wit":1050})
        self.assertIsNone(self.plan.data["pending"])
        self.hub.save_targets({"stats":{"wit":1110}})
        self.assertEqual(self.store.run("123")["spark_preset"],"CM24 End")
        state.run_id="124"
        self.hub.handle(SourceEvent("state","next",state))
        self.assertFalse(self.hub.latest["data"]["targets"]["goal"]["picked"])
        self.assertEqual(self.hub.latest["data"]["careerPlan"],{})

    def test_spark_selection_and_rerolls(self):
        self.plan.stage(self.choice, {})
        state = state_from_dict(json.loads((ROOT/"examples/turn_classic_june.json").read_text()))
        state.run_id, state.turn, state.final_phase = "9", 78, True
        state.aptitudes = {"turf": 8, "long": 7, "mile": 7, "oikomi": 7}
        self.hub.handle(SourceEvent("state", "end", state))
        self.assertIsNone(self.hub.spark_pick("CM24 End"))              # off until Global has it
        self.hub.cfg["spark_selection"] = {"enabled": True, "rolls": 4}
        pick = self.hub.spark_pick("CM24 End")
        self.assertEqual((pick["rolls"], pick["preset"]), (4, "CM24 End"))
        self.assertGreater(pick["options"][0]["ok"], pick["base"]["ok"])
        block = {"lottery_remain_num": 3, "factor_select_info_array": [
            {"lottery_id": 1, "factor_info_array": [{"factor_id": 102}, {"factor_id": 3201}]}]}
        self.hub.handle(parse_packet({"data": {"single_mode_factor_select_common": block}}, "offers"))
        self.assertEqual((self.hub.rerolls, self.hub.trainee["aptitudes"]["long"]), (3, 7))
        self.hub.handle(SourceEvent("skip", "finish", phase="idle"))
        self.assertIsNone(self.hub.trainee)

    def test_independent_and_resume(self):
        self.plan.stage(self.choice,{})
        info=dict(single_mode_chara_id=77,card_id=100101,
                  succession_trained_chara_id_1=20,succession_trained_chara_id_2=30)
        start={"data":{"progress_info":dict(chara_info=info,start_time="2026-12-04 10:47:49",
                                             end_time="2026-12-04 11:37:49")}}
        self.hub.handle(parse_packet(start,"start"))
        self.assertEqual(self.hub.training["plan"]["preset"],"CM24 End")
        end={"data":{"single_mode_factor_select_common":{"factor_select_info_array":[
            {"lottery_id":1,"factor_info_array":[{"factor_id":102}]}]}}}
        for i,payload in enumerate([start,end]):
            (self.root/f"{i+1}R.msgpack").write_bytes(msgpack.packb(payload))
        event=resume_events(str(self.root))[0]
        self.assertEqual(event.career_id,"77")
        restored=CareerSetup(self.sparks)
        restored.observe(event,self.store)
        self.assertEqual(restored.context(self.store,{})["goal"]["event"],"cm-24")
        self.assertEqual(restored.context(self.store,{})["preset"],"CM24 End")

    def test_saved_variant_and_validation(self):
        self.plan.stage(dict(event="cm-23",variant="Guts Build",style="senko",preset="Pace",link=True),{})
        restored=CareerSetup(self.sparks)
        self.assertEqual(restored.data["links"]["cm-23:senko"],"Pace")
        for key in ("preset","style","variant","event"):
            with self.assertRaises(ValueError):
                restored.stage({**self.choice,key:"bogus"},{})
        restored.observe(SourceEvent("skip","start",career_id="12",phase="career"),self.store)
        self.assertEqual(self.store.run("12")["goal"]["variant"],"Guts Build")
        self.assertEqual(self.store.run("12")["spark_preset"],"Pace")
