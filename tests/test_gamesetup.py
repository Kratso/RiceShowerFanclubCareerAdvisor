"""CarrotBlender setup in the game's Hachimi folder (gm/gamesetup.py), on fake Steam / game folders."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gm import gamesetup as gs


class Fake(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.steam = self.tmp / "Steam"
        lib = self.tmp / "Lib"
        (self.steam / "steamapps").mkdir(parents=True)
        (self.steam / "steamapps" / "libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n "0" { "path" "%s" }\n "1" { "path" "%s" }\n}\n'
            % (str(self.steam).replace("\\", "\\\\"), str(lib).replace("\\", "\\\\")), encoding="utf-8")
        self.game = lib / "steamapps" / "common" / "UmamusumePrettyDerby"
        (self.game / "hachimi").mkdir(parents=True)
        (self.game / gs.GAME_EXE).write_bytes(b"")
        (lib / "steamapps" / f"appmanifest_{gs.APP_ID}.acf").write_text(
            '"AppState"\n{\n "appid" "3224770"\n "installdir" "UmamusumePrettyDerby"\n}\n', encoding="utf-8")
        self.cfg = self.game / "hachimi" / "config.json"
        self.write_cfg(["horseACT.dll", "uma_it_plugin.dll"])
        self.src = self.tmp / "thirdparty"
        self.src.mkdir()
        (self.src / gs.DLL).write_bytes(b"carrot")
        (self.src / gs.LICENSE).write_text("MIT", encoding="utf-8")
        self.sha = mock.patch.object(gs, "CB_SHA256", gs.hashlib.sha256(b"carrot").hexdigest())
        self.sha.start()

    def tearDown(self):
        self.sha.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_cfg(self, libs):
        self.cfg.write_text(json.dumps({"debug_mode": False, "target_fps": 60, "ui_scale": 1.1,
                                        "load_libraries": libs, "language": "en"}, indent=2), encoding="utf-8")

    def test_finds_the_game_in_a_second_library(self):
        with mock.patch.object(gs, "steam_roots", return_value=[self.steam]):
            self.assertEqual(gs.find_game(), self.game)

    def test_adds_carrotblender_and_keeps_other_plugins(self):
        st = gs.status(self.game)
        self.assertEqual((st.hachimi, st.dll, st.listed, st.ready), (True, "missing", False, False))
        self.assertEqual(len(st.changes()), 2)
        self.assertIn("horseACT.dll", st.changes()[1])
        done = gs.apply(self.game, self.src)
        self.assertEqual(len(done), 2)
        cfg = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(cfg["load_libraries"], ["horseACT.dll", "uma_it_plugin.dll", "CarrotBlender.dll"])
        self.assertEqual((cfg["target_fps"], cfg["ui_scale"], cfg["language"]), (60, 1.1, "en"))   # rest untouched
        self.assertEqual(list(cfg), ["debug_mode", "target_fps", "ui_scale", "load_libraries", "language"])
        bak = json.loads((self.game / "hachimi" / "config.json.gm-advisor.bak").read_text(encoding="utf-8"))
        self.assertNotIn("CarrotBlender.dll", bak["load_libraries"])
        self.assertTrue((self.game / gs.DLL).is_file() and (self.game / gs.LICENSE).is_file())
        self.assertTrue(gs.status(self.game).ready)
        self.assertEqual(gs.apply(self.game, self.src), [])                  # nothing left to do

    def test_keeps_an_existing_dll_and_entry(self):
        (self.game / gs.DLL).write_bytes(b"someone else's build")
        self.write_cfg(["horseACT.dll", "hachimi\\CarrotBlender.dll"])
        st = gs.status(self.game)
        self.assertEqual((st.dll, st.listed, st.ready), ("other", True, True))
        self.assertEqual(gs.apply(self.game, self.src), [])
        self.assertEqual((self.game / gs.DLL).read_bytes(), b"someone else's build")

    def test_no_hachimi_no_changes(self):
        shutil.rmtree(self.game / "hachimi")
        self.assertFalse(gs.status(self.game).hachimi)
        with self.assertRaises(RuntimeError):
            gs.apply(self.game, self.src)
        self.assertFalse((self.game / gs.DLL).exists())

    def test_damaged_bundle_is_refused(self):
        (self.src / gs.DLL).write_bytes(b"tampered")
        with self.assertRaises(RuntimeError):
            gs.apply(self.game, self.src)
        self.assertFalse((self.game / gs.DLL).exists())
        self.assertNotIn("CarrotBlender.dll", self.cfg.read_text(encoding="utf-8"))

    def test_dialog_asks_and_respects_no(self):
        asked = []

        def no(text, flags):
            asked.append(flags)
            return 7                                          # No
        with mock.patch.object(gs, "find_game", return_value=self.game):
            line = gs.interactive(no, self.src)
        self.assertEqual(asked, [0x24])
        self.assertIn("not set up", line)
        self.assertFalse((self.game / gs.DLL).exists())

    def test_dialog_waits_for_the_game_to_close(self):
        answers = iter([6, 4])                                # Yes, then Retry once
        running = iter([True, False])
        with mock.patch.object(gs, "find_game", return_value=self.game), \
                mock.patch.object(gs, "game_running", lambda: next(running)):
            line = gs.interactive(lambda t, f: next(answers), self.src)
        self.assertIn("set up (", line)
        self.assertTrue(gs.status(self.game).ready)


    def probe(self, answers, running=False):
        calls = []
        def message(text, flags):
            calls.append(flags)
            return answers.pop(0)
        with mock.patch.object(gs, "find_game", return_value=self.game), \
                mock.patch.object(gs, "game_running", return_value=running):
            gs.setup_probe(message, self.src)
        return calls

    def test_probe_independent_consent_and_upgrade(self):
        gs.apply(self.game, self.src)
        before = self.cfg.read_bytes()
        source = self.src / "RiceSetupProbe.dll"
        dest = self.cfg.parent / source.name
        source.write_bytes(b"first")
        self.assertEqual(self.probe([7]), [0x134])
        self.assertEqual(self.probe([6,2], True), [0x134,0x35])
        self.assertFalse(dest.exists())
        self.assertEqual(self.cfg.read_bytes(), before)
        self.assertEqual(self.probe([6]), [0x134])
        self.assertEqual(dest.read_bytes(), b"first")
        self.assertEqual(self.probe([]), [])
        backup, = self.cfg.parent.glob("config.json.before-setup-probe*.bak")
        self.assertEqual(backup.read_bytes(), before)
        loaded = json.loads(self.cfg.read_bytes())
        self.assertEqual(loaded["load_libraries"], json.loads(before)["load_libraries"]+[r"hachimi\RiceSetupProbe.dll"])
        source.write_bytes(b"second")
        self.probe([7])
        self.assertEqual(dest.read_bytes(), b"first")
        self.probe([6])
        self.assertEqual(dest.read_bytes(), b"second")
        backup, = self.cfg.parent.glob("RiceSetupProbe.dll.*.bak")
        self.assertEqual(backup.read_bytes(), b"first")
        self.assertEqual(json.loads(self.cfg.read_bytes()), loaded)

    def test_probe_keeps_custom_registration(self):
        self.write_cfg(["custom/RiceSetupProbe.dll"])
        before = self.cfg.read_bytes()
        self.assertEqual(self.probe([1]), [0x10])
        self.assertEqual(before, self.cfg.read_bytes())
        self.assertFalse((self.cfg.parent / "RiceSetupProbe.dll").exists())


if __name__ == "__main__":
    unittest.main()
