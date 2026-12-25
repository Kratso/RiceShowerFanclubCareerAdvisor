"""Milestone 10: the desktop app's per-user folder, GM_HOME, and the overlay's hotkey parsing."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from gm import desktop

ROOT = Path(__file__).resolve().parent.parent


class SeedTest(unittest.TestCase):
    def test_first_start_copies_data_and_config(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            desktop.seed(home)
            self.assertTrue((home / "config.yaml").is_file())
            shipped = sorted(p.name for p in (ROOT / "data").iterdir() if p.is_file())
            self.assertEqual(sorted(p.name for p in (home / "data").iterdir()), shipped)

    def test_update_keeps_config_and_event_database(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            desktop.seed(home)
            (home / "config.yaml").write_text("# mine\n", encoding="utf-8")
            db = home / "data" / "events.sqlite"
            db.write_bytes(b"learned")
            old = home / "data" / "characters.json"
            old.write_text("{}", encoding="utf-8")
            os.utime(old, (0, 0))                      # older than the shipped file: refreshed
            desktop.seed(home)
            self.assertEqual((home / "config.yaml").read_text(encoding="utf-8"), "# mine\n")
            self.assertEqual(db.read_bytes(), b"learned")
            self.assertNotEqual(old.read_text(encoding="utf-8"), "{}")

    def test_update_merges_shipped_tables_and_keeps_outcomes_seen(self):
        import shutil
        import sqlite3
        from contextlib import closing
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            desktop.seed(home)
            db = home / "data" / "events.sqlite"
            with closing(sqlite3.connect(db)) as c:
                c.execute("delete from secret_events")
                c.execute("insert into observed values ('mine', 1, 501006516, 2, '[]', 2)")
                c.commit()
            (home / "data" / "events.shipped").write_text("0")     # an older app's database
            desktop.seed(home)
            with closing(sqlite3.connect(db)) as c, closing(sqlite3.connect(ROOT / "data" / "events.sqlite")) as s:
                n = s.execute("select count(*) from secret_events").fetchone()[0]
                self.assertGreater(n, 100)
                self.assertEqual(c.execute("select count(*) from secret_events").fetchone()[0], n)
                self.assertEqual(c.execute("select count(*) from observed where run_id = 'mine'").fetchone()[0], 1)
            shutil.rmtree(home / "data")


class HomeTest(unittest.TestCase):
    def test_gm_home_moves_the_working_files(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, GM_HOME=d)
            out = subprocess.run([sys.executable, "-c", "from gm.paths import APP, ROOT; from gm.eventdb import DB_PATH;"
                                  "print(APP); print(ROOT); print(DB_PATH)"],
                                 cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout.split("\n")
            self.assertEqual(Path(out[0]), ROOT)
            self.assertEqual(Path(out[1]), Path(d).resolve())
            self.assertEqual(Path(out[2]), Path(d).resolve() / "data" / "events.sqlite")

    def test_checkout_default_is_the_repository(self):
        env = {k: v for k, v in os.environ.items() if k != "GM_HOME"}
        out = subprocess.run([sys.executable, "-c", "from gm.paths import ROOT; print(ROOT)"], cwd=ROOT, env=env,
                             capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(Path(out), ROOT)


@unittest.skipUnless(os.name == "nt", "the overlay is Windows only")
class ToolTest(unittest.TestCase):
    def test_a_failing_tool_reports_instead_of_raising(self):
        import contextlib
        import io
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "tools").mkdir()
            (Path(d) / "tools" / "bad.py").write_text("raise ValueError('boom')", encoding="utf-8")
            err = io.StringIO()
            with mock.patch.object(desktop, "APP", Path(d)), mock.patch.object(sys, "argv", []), \
                    contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
                desktop.run_tool("bad.py", [])
        self.assertEqual(stop.exception.code, 1)
        self.assertIn("ValueError: boom", err.getvalue())


class HotkeyTest(unittest.TestCase):
    def test_parse(self):
        from gm.overlay import parse_hotkey
        self.assertEqual(parse_hotkey("Ctrl+Shift+G"), (2 | 4, ord("G")))
        self.assertEqual(parse_hotkey("alt + f9"), (1, 0x78))
        self.assertEqual(parse_hotkey("Win+1"), (8, ord("1")))
        self.assertIsNone(parse_hotkey("Ctrl+Shift"))
        self.assertIsNone(parse_hotkey("Ctrl+Space"))

    def test_settings_defaults_and_saved_values(self):
        from gm.overlay import Overlay
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "overlay.json"
            self.assertEqual(Overlay(p).s["compact"], True)
            p.write_text('{"opacity": 0.5, "compact": false}', encoding="utf-8")
            ov = Overlay(p)
            self.assertEqual((ov.s["opacity"], ov.s["compact"], ov.s["hotkey"]), (0.5, False, "Ctrl+Shift+G"))

    def test_default_place_is_the_games_top_left(self):
        from gm.overlay import Overlay
        with tempfile.TemporaryDirectory() as d:
            ov = Overlay(Path(d) / "overlay.json")
            self.assertEqual(ov._target((100, 200, 730, 1120)), (110, 250, 480, 840))
            ov.s["rel"] = {"dx": -500, "dy": 0, "w": 400, "h": 600}
            ov.s["compact"], ov.content_h = True, 300
            self.assertEqual(ov._target((100, 200, 730, 1120)), (-400, 200, 400, 300))


@unittest.skipUnless(os.name == "nt", "the installer is Windows only")
class InstallTest(unittest.TestCase):
    def test_install_then_uninstall_in_a_scratch_folder(self):
        import zipfile
        from gm.install import EXE, install, uninstall
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / "app.zip"
            with zipfile.ZipFile(z, "w") as f:
                f.writestr(EXE, b"MZ")
                f.writestr("_internal/data/x.json", "{}")
            dest = Path(d) / "Programs" / "GM Advisor"
            dest.mkdir(parents=True)
            (dest / "old.txt").write_text("from the last version", encoding="utf-8")
            exe = install(z, "test", dest=dest, shortcuts=False, register=False, start=False)
            self.assertEqual(exe, dest / EXE)
            self.assertTrue((dest / "_internal" / "data" / "x.json").is_file())
            self.assertFalse((dest / "old.txt").exists())                # an update replaces the folder
            self.assertTrue(uninstall(dest, ask=False, shortcuts=False, register=False))
            self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main()
