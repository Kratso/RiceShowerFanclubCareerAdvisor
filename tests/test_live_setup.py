import json
import os
from pathlib import Path
import tempfile
import unittest

import msgpack

from gm.career import CareerSetup
from gm.live_setup import LiveSetup, read_probe, restore_roster, start_request
from gm.skill_forecast import Model
from gm.sparks import SparkStore


class LiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = CareerSetup(SparkStore(self.root, lambda: {}))
        self.live = LiveSetup(self.plan, self.root)

    def test_calendar_clear_overlap_and_unmapped(self):
        self.live.programs = {1:(5,"Cup",100), 2:(5,"Cup",100), 3:(6,"Mile",100), 4:(None,"G2",200)}
        parents = [dict(win_saddle_id_array=w) for w in ([5,6],[5])]
        data = self.live.calendar(dict(races=[[1,1],[2,2],[2,4],[3,9]],count=5),parents)
        self.assertEqual(data["scores"], [[1,1],[1,2],[1,1]])
        self.assertEqual(data["unknown"],1)
        self.assertTrue(data["updating"])
        self.assertEqual(data["rows"][0], ["Mile",True,False,[]])
        self.assertEqual(self.live.calendar(dict(races=[]),parents)["scores"][0],[0,1])

    def test_guest_preview_cancel_stale_and_ambiguous(self):
        file = self.root/"live.json"
        self.plan.rentals = [dict(trained_chara_id=-1,card_id=55,rank_score=88)]
        self.plan.rental_ids = {-1:7}
        guest = dict(id=7, card=55, rank=88, rental=1)
        frame = dict(status="Live",step="Parents",trainee=21,preview=dict(slot=2,parent=guest))
        file.write_text(json.dumps(frame))
        self.assertEqual(read_probe(self.root,self.plan)["parents"],[None,-1])
        self.plan.rentals.append(dict(self.plan.rentals[0],trained_chara_id=-2))
        self.plan.rental_ids[-2] = 7
        self.assertEqual(read_probe(self.root,self.plan)["parents"],[None,None])
        frame["preview"] = None
        file.write_text(json.dumps(frame))
        self.assertFalse(read_probe(self.root,self.plan)["preview"])
        os.utime(file,(1,1))
        self.assertIsNone(read_probe(self.root,self.plan))

    def test_confirmed_start_and_roster(self):
        row = dict(trained_chara_id=42,card_id=7,rank_score=98,factor_info_array=[dict(factor_id=102)],
                   succession_chara_array=[],factor_extend_array=[dict(position_id=1,factor_id=2101502)])
        (self.root/"1000000000R.msgpack").write_bytes(msgpack.packb(dict(data=dict(trained_chara=[row]))))
        restore_roster(self.plan.sparks,self.root)
        self.assertEqual(self.plan.sparks.roster["rows"][0]["factor_extend_array"],row["factor_extend_array"])
        char = dict(card_id=7,scenario_id=5,support_card_ids=[1],friend_support_card_info=dict(support_card_id=3),
                    succession_trained_chara_id_1=42,succession_trained_chara_id_2=43)
        q = dict(single_mode_start_request_common=dict(start_chara=char),
                 start_info=dict(priority_skill_array=[dict(skill_id=99)],race_array=[]))
        f = self.root/"1Q.msgpack"
        f.write_bytes(msgpack.packb(q))
        self.assertEqual(start_request([(10,f)],11,7,[42,43])["priority"],[99])
        self.assertIsNone(start_request([(10,f)],11,7,[43,42]))
        self.assertIsNone(start_request([(10,f)],110,7))

    def test_skill_reacts_to_parent_and_deck(self):
        m = Model.__new__(Model)
        m.names, m.cards, m.keys = {}, {}, {12:(5,1)}
        m.hints, m.sparks = {3:{(5,1),(6,1)}}, {(5,1):{21009,21015}}
        run = dict(trainee=1,priority=[],family=[],deck=[])
        self.assertEqual(m.predict(run,12,[])["parts"],[0,.1,0])
        run.update(family=[(4,{21015:2},2)],deck=[3])
        pred = m.predict(run,12,[])
        self.assertAlmostEqual(pred["parts"][0],1-.88**2)
        self.assertAlmostEqual(pred["total"],1-.88**2*.9*.5)
