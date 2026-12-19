import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from capture.source import CarrotBlenderUdp
from gm import connection, desktop


class ConnectionTests(unittest.TestCase):
    def test_running_game(self):
        source = CarrotBlenderUdp(port=17230)
        with (tempfile.TemporaryDirectory() as folder, patch.object(connection, "game_pid") as pid,
              patch.object(connection, "plugin") as plugin):
            game = Path(folder)
            monitor = connection.Connection(source)
            pid.return_value = None
            self.assertIn("Waiting", monitor.check()["title"])
            pid.return_value = 42
            self.assertEqual(monitor.check(), {})
            plugin.assert_not_called()
            monitor.since -= 12
            plugin.return_value = game, False
            self.assertIn("Install Hachimi", monitor.check()["detail"])
            cfg = game / "hachimi" / "config.json"
            cfg.parent.mkdir()
            cfg.write_text('{"load_libraries":[]}')
            self.assertIn("missing", monitor.check()["detail"])
            (game / "CarrotBlender.dll").touch()
            self.assertIn("isn't set to load", monitor.check()["detail"])
            cfg.write_text('{"load_libraries":["CarrotBlender.dll"]}')
            self.assertIn("configured", monitor.check()["detail"])
            plugin.return_value = game, True
            self.assertIn("17230", monitor.check()["detail"])
            plugin.side_effect = PermissionError()
            self.assertIn("verify", monitor.check()["title"])
            source.last_response = connection.time.monotonic()
            self.assertEqual(monitor.check(), {})
            pid.return_value = 43
            self.assertEqual(monitor.check(), {})
            monitor.since -= 12
            source.last_response = monitor.since - 1
            self.assertIn("verify", monitor.check()["title"])

    def test_busy_port(self):
        with (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as busy, tempfile.TemporaryDirectory() as folder,
              patch.object(desktop, "panel_at", return_value=False), patch.object(desktop, "default_home", return_value=None)):
            busy.bind(("127.0.0.1", 0))
            port = busy.getsockname()[1]
            with self.assertRaisesRegex(SystemExit, f"{port}.*UmaLauncher"):
                desktop.main(["--browser", "--captures", folder, "--relay-port", str(port)])
