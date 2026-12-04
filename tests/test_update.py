"""Update notice and one-click update (gm/update.py, web/app.py Updater)."""
from __future__ import annotations

import hashlib
import shutil
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from gm import update

ROOT = Path(__file__).resolve().parent.parent


def release(tag="v9.0.0", digest="sha256:" + "0" * 64, **kw):
    r = {"tag_name": tag, "name": f"GM Advisor {tag}", "html_url": f"https://github.com/{update.REPO}/releases/tag/{tag}",
         "body": "notes", "draft": False, "prerelease": False,
         "assets": [{"name": "CarrotBlender.dll", "browser_download_url": "x", "size": 1},
                    {"name": update.ASSET, "browser_download_url": "http://h/setup.exe", "size": 3, "digest": digest}]}
    r.update(kw)
    return r


class Versions(unittest.TestCase):
    def test_newer(self):
        self.assertTrue(update.newer("v0.12.0", "0.11.1"))
        self.assertTrue(update.newer("v0.11.10", "0.11.9"))
        self.assertTrue(update.newer("v1", "0.11.1"))
        self.assertFalse(update.newer("v0.11.1", "0.11.1"))
        self.assertFalse(update.newer("v0.11.1", "0.11.1.0"))
        self.assertFalse(update.newer("v0.10.9", "0.11.1"))
        self.assertFalse(update.newer("nightly", "0.11.1"))

    def test_release_info(self):
        i = update.release_info(release())
        self.assertEqual((i["version"], i["asset_url"], i["size"], i["sha256"]), ("9.0.0", "http://h/setup.exe", 3, "0" * 64))
        self.assertIsNone(update.release_info(release(prerelease=True)))
        self.assertIsNone(update.release_info(release(tag="latest")))
        self.assertIsNone(update.release_info(release(digest=""))["sha256"])

    def test_check_only_returns_newer(self):
        with mock.patch.object(update, "fetch_latest", return_value=update.release_info(release())):
            self.assertEqual(update.check()["version"], "9.0.0")
        with mock.patch.object(update, "fetch_latest", return_value=update.release_info(release(tag="v0.0.1"))):
            self.assertIsNone(update.check())


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Download(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "srv").mkdir()
        (self.tmp / "srv" / "setup.exe").write_bytes(b"abc")
        handler = partial(Quiet, directory=str(self.tmp / "srv"))
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/setup.exe"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def info(self, digest):
        i = update.release_info(release(digest="sha256:" + digest))
        i["asset_url"] = self.url
        return i

    def test_verified_download(self):
        good = hashlib.sha256(b"abc").hexdigest()
        out = update.download(self.info(good), self.tmp / "a")
        self.assertEqual(out.read_bytes(), b"abc")

    def test_checksum_mismatch_is_refused_and_removed(self):
        (self.tmp / "b").mkdir()
        with self.assertRaises(ValueError):
            update.download(self.info("f" * 64), self.tmp / "b")
        self.assertFalse((self.tmp / "b" / update.ASSET).exists())

    def test_no_checksum_no_download(self):
        i = self.info("x")
        i["sha256"] = None
        with self.assertRaises(ValueError):
            update.download(i, self.tmp / "c")


try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    HAVE_WEB = True
except ImportError:
    HAVE_WEB = False


@unittest.skipUnless(HAVE_WEB, "fastapi/httpx not installed")
class Routes(unittest.TestCase):
    def app(self, available, frozen=True):
        from capture.source import JsonReplay
        from web.app import Updater, create_app
        app = create_app(JsonReplay(ROOT / "examples" / "turn_classic_june.json"))
        u = Updater(app.state.hub, check=lambda: available, can_install=lambda: frozen)
        u.start = lambda delay=5: None                        # no GitHub request in tests
        app.state.updater = u
        return app, u

    def test_notice_and_mid_career_refusal(self):
        from fastapi.testclient import TestClient
        info = update.release_info(release())
        app, u = self.app(info)
        with TestClient(app) as client:
            u.check_now()
            d = client.get("/api/update").json()
            self.assertEqual(d["available"]["version"], "9.0.0")
            self.assertFalse(d["between_careers"])             # the example state is mid-career
            r = client.post("/api/update/install")
            self.assertEqual(r.status_code, 409)
            self.assertIn("career is in progress", r.json()["error"])

    def test_install_between_careers(self):
        from fastapi.testclient import TestClient
        app, u = self.app(update.release_info(release()))
        with TestClient(app) as client:
            u.check_now()
            app.state.hub.finish = {"run_id": "1"}             # end-of-career screen
            with mock.patch.object(update, "download", return_value=Path("setup.exe")) as dl, \
                    mock.patch.object(update, "run_setup") as run:
                self.assertEqual(client.post("/api/update/install").status_code, 200)
                for _ in range(50):
                    if run.called:
                        break
                    threading.Event().wait(0.02)
            dl.assert_called_once()
            run.assert_called_once_with(Path("setup.exe"))

    def test_checkout_and_opt_out(self):
        from fastapi.testclient import TestClient
        app, u = self.app(update.release_info(release()), frozen=False)
        with TestClient(app) as client:
            u.check_now()
            app.state.hub.finish = {"run_id": "1"}
            r = client.post("/api/update/install")
            self.assertEqual(r.status_code, 409)
            self.assertIn("installed app", r.json()["error"])
            app.state.hub.cfg = {**app.state.hub.cfg, "updates": {"check": False}}
            u.available = None
            u.check_now()
            self.assertIsNone(client.get("/api/update").json()["available"])


if __name__ == "__main__":
    unittest.main()
