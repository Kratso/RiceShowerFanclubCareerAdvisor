"""Milestone 10: the desktop app's per-user folder, GM_HOME, and the overlay's hotkey parsing."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
    def test_startup_is_default_once_and_tray_opt_out_survives_updates(self):
        import winreg
        from gm import install, tray

        # Model only our two registry values. Never touch the real sign-in list.
        values = {}

        def read(key, name):
            if name not in values:
                raise FileNotFoundError
            return values[name]

        def write(key, name, reserved, kind, value):
            values[name] = (value, kind)

        with mock.patch.object(winreg, "OpenKey"), mock.patch.object(winreg, "CreateKey"), \
                mock.patch.object(winreg, "QueryValueEx", read), mock.patch.object(winreg, "SetValueEx", write), \
                mock.patch.object(winreg, "DeleteValue", lambda key, name: values.pop(name)):
            exe = install.DEST / install.EXE
            install.configure_startup("uninstall", exe)
            self.assertEqual(values[install.NAME], (f'"{exe}" --tray', winreg.REG_SZ))
            icon = tray.Tray(mock.Mock())
            icon.installed = True
            icon._command(None, None, tray.STARTUP, 0)
            install.configure_startup("uninstall", exe)
            self.assertFalse(install.startup_enabled())
            icon._command(None, None, tray.STARTUP, 0)
            self.assertTrue(install.startup_enabled())
            with tempfile.TemporaryDirectory() as d, mock.patch.object(winreg, "DeleteKey"):
                install.uninstall(Path(d), ask=False, shortcuts=False)
            self.assertFalse(install.startup_enabled())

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


@unittest.skipUnless(os.name == "nt", "the tray is Windows only")
class TrayTest(unittest.TestCase):
    def test_wait_for_game_or_manual_open_and_quit_while_waiting(self):
        from gm import overlay
        with mock.patch.object(overlay.threading, "Thread"), mock.patch.object(overlay, "find_game") as find:
            ov = overlay.Overlay(Path("unused"), tray=True)
            find.return_value = None
            with mock.patch.object(ov.stop, "wait", side_effect=lambda delay: ov.toggle()):
                self.assertTrue(ov.wait_for_game())
            self.assertTrue(ov.free_visible)
            ov.toggle(show=False)
            find.return_value = 42
            self.assertTrue(ov.wait_for_game())
            self.assertEqual(ov.game, 42)
            ov.quit()
            self.assertFalse(ov.wait_for_game())

    def test_game_exit_hides_and_next_session_can_show_again(self):
        from gm import overlay
        ov = overlay.Overlay(Path("unused"), tray=True)
        ov.hwnd = 1
        with mock.patch.object(overlay, "u32") as win, mock.patch.object(overlay, "rect", return_value=None), \
                mock.patch.object(overlay, "find_game", side_effect=[None, 42, None, 43]):
            win.GetForegroundWindow.return_value = None
            win.IsIconic.return_value = False
            ov._tick(1, 0)
            self.assertFalse(ov.shown)
            ov._tick(1, 0)
            self.assertTrue(ov.shown)
            ov.toggle(show=False)
            win.IsWindow.return_value = False
            ov._tick(1, 0)
            self.assertFalse(ov.shown)
            self.assertFalse(ov.user_hidden)
            ov._tick(1, 0)
            self.assertTrue(ov.shown)

    def test_quit_from_tray_before_game_skips_server_and_window(self):
        from gm import overlay, tray
        with mock.patch.object(overlay, "already_running", return_value=False) as running, \
                mock.patch.object(tray.Tray, "start", lambda icon: icon.overlay.quit()), \
                mock.patch.object(overlay.threading, "Thread"), mock.patch.object(desktop, "run_panel") as panel:
            desktop.main(["--tray"])
            running.assert_called_once_with(show=False)
            panel.assert_not_called()


if __name__ == "__main__":
    unittest.main()
