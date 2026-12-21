"""Offline test of the native reader, viewer and installer. Run after build.cmd."""
import json
from pathlib import Path
import tempfile
import subprocess
import unittest

from plugins.setup_probe import agenda, install, viewer

BUILD = Path(__file__).resolve().parents[2] / "build" / "setup_probe"


class SetupTest(unittest.TestCase):
    def test_native(self):
        if not (BUILD/"probe_test.exe").exists():
            self.skipTest("build.cmd required")
        records = subprocess.check_output([BUILD/"probe_test.exe"],text=True).splitlines()
        frames = [json.loads("{"+s+"}") for s in records]
        names = {(4,100501):"Fuji Kiseki",(75,30116):"Friend SSR"}
        idle, empty, preview, editing, saved, failed = [viewer.describe(f,names) for f in frames]
        self.assertTrue(all(v=="—" for v in idle.values()))
        self.assertEqual(empty["first"],"Empty")
        self.assertIn("Fuji Kiseki",empty["trainee"])
        self.assertEqual(preview["first"],"Empty")
        self.assertIn("8460",preview["preview"])
        self.assertIn("Owned",editing["first"])
        self.assertIn("Friend SSR",editing["friend"])
        self.assertIn("Editing",editing["deck"])
        self.assertIn("30032",editing[3])
        self.assertEqual(saved[3],"Empty")
        self.assertIn("Guest",saved["first"])
        self.assertIn("Saved",saved["deck"])
        self.assertIn("Read failed",failed["first"])
        self.assertEqual(saved[4],failed[4])

    def test_agenda(self):
        programs = {1:(10,"A",100), 2:(10,"A",100), 3:(11,"B",100),
                    4:(12,"C",100), 5:(None,"D",200)}
        pools = ({(1,100,123):{10,11,12,99}}, {(1,100,123):{10,11}})
        p = dict(id=1,card=100,rank=123,rental=0)
        data = dict(first=p,second=dict(p,rental=1),agenda=None)
        self.assertIsNone(agenda.overlap(data,programs,pools))
        data["agenda"] = dict(races=[[2,1],[3,2],[3,5]])
        title, races = agenda.overlap(data,programs,pools)
        self.assertIn("P1 1/3",title)
        self.assertIn("Both 1/2",title)
        self.assertEqual(races,[("B",True,True,False),("C",True,False,False),
                                ("A",True,True,True)])
        data["agenda"]["races"] = []
        self.assertIn("Both 0/2",agenda.overlap(data,programs,pools)[0])
        self.assertIn("unavailable",agenda.overlap(data,programs,({},{}))[0])

    def test_partial_deck(self):
        # The live game omits empty slots, even in the middle.
        deck = dict(id=9,source="Editing",cards=[30010,30100,30096,30101])
        frame = dict(status="Live",deck=deck)
        self.assertIn("list order only",viewer.describe(frame,{})["deck"])
        deck["cards"].insert(1,30016)
        restored = viewer.describe(frame,{})
        self.assertNotIn("list order only",restored["deck"])
        self.assertIn("30016",restored[1])
        deck["cards"].clear()
        self.assertIn("empty",viewer.describe(frame,{})["deck"])

    def test_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp)
            folder = game/"hachimi"
            folder.mkdir()
            cfg = folder/"config.json"
            initial = dict(load_libraries=["a.dll","b.dll"],other=[1,True])
            cfg.write_text(json.dumps(initial))
            dll = game/"dummy.dll"
            dll.write_bytes(b"test")
            install.change(game,dll)
            install.change(game,dll)
            current = json.loads(cfg.read_text())
            self.assertEqual(current["load_libraries"],["a.dll","b.dll",install.ENTRY])
            current["later"] = 1
            cfg.write_text(json.dumps(current))
            install.change(game,dll,True)
            self.assertFalse((folder/install.DLL).exists())
            self.assertEqual(json.loads(cfg.read_text()),dict(initial,later=1))
