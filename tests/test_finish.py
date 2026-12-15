"""The end-of-career screen (gm.finish, /api/finish) and the feedback log (/feedback.zip)."""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from capture.source import parse_packet
from gm.finish import grade, parse_finish
from gm.master import no_master

ROOT = Path(__file__).resolve().parent.parent


def finish_packet(tid: int = 7) -> dict:
    tc = {"trained_chara_id": 7, "card_id": 100601, "single_mode_chara_id": 4242,
          "speed": 1395, "stamina": 738, "power": 1022, "guts": 1017, "wiz": 976,
          "rank": 25, "rank_score": 22400, "fans": 332203, "wins": 16,
          "race_result_list": [{"turn": 12, "program_id": 1001, "result_rank": 1}],
          "skill_array": [{"skill_id": 200012, "level": 1}],
          "factor_info_array": [{"factor_id": 2004301}, {"factor_id": 101}]}
    other = dict(tc, trained_chara_id=3, card_id=100101)
    return {"data": {"single_mode_finish_common": {
        "trained_chara_id": tid, "trained_chara": [other, tc],
        "chara_info": {"single_mode_chara_id": 4242, "max_speed": 1554, "max_stamina": 1427,
                       "max_power": 1500, "max_guts": 1300, "max_wiz": 1313}}}}


class Grade(unittest.TestCase):
    def test_labels(self):
        self.assertEqual([grade(r) for r in (1, 15, 18, 19, 20, 25, 28, 29, 30)],
                         ["G", "S", "SS+", "UG", "UG1", "UG6", "UG9", "UF", "UF1"])
        self.assertEqual(grade(0), "?")


class Parse(unittest.TestCase):
    def test_picks_this_careers_trainee(self):
        f = parse_finish(finish_packet(), no_master())
        self.assertEqual((f["card_id"], f["run_id"], f["grade"]), (100601, "4242", "UG6"))
        self.assertEqual(f["stats"]["wit"], 976)
        self.assertEqual(f["caps"]["speed"], 1554)
        self.assertEqual(f["races"], [{"turn": 12, "program": 1001, "name": "race 1001", "rank": 1}])
        self.assertEqual([s["stars"] for s in f["sparks"]], [1, 1])
        self.assertNotIn("viewer_id", json.dumps(f))

    def test_deleted_career_or_other_packet(self):
        self.assertIsNone(parse_finish(finish_packet(tid=0), no_master()))
        self.assertIsNone(parse_finish({"data": {"chara_info": {}}}, no_master()))

    def test_packet_becomes_a_finish_event(self):
        with mock.patch("gm.parse.default_master", no_master):
            ev = parse_packet(finish_packet(), "test")
        self.assertEqual(ev.kind, "finish")
        self.assertEqual(ev.finish["grade"], "UG6")


try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    HAVE_WEB = True
except ImportError:
    HAVE_WEB = False


class Page(unittest.TestCase):
    def test_rank_icons_cover_all_grades(self):
        icons = ROOT / "web" / "img" / "rank"
        images = set()
        for rank in range(1, 89):  # G through UA9
            path = icons / (grade(rank).replace("+", "p") + ".png")
            image = path.read_bytes()
            self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"), path)
            self.assertNotIn(image, images, path)
            images.add(image)

    def test_hidden_end_screen_is_not_drawn(self):
        # `#finish { display: grid }` beat the hidden attribute: the end screen stayed above the
        # next career's live view. A global [hidden] rule must win over every display rule.
        css = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("[hidden] { display: none !important; }", css)


@unittest.skipUnless(HAVE_WEB, "fastapi/httpx not installed")
class Routes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "feedback").mkdir()
        (self.tmp / "report").mkdir()
        log = {"run_id": "4242", "screens": [{"turn": 20}], "agreement": {"turn": {"n": 3}}, "differences": [
            {"kind": "turn", "turn": 20, "title": "T20", "lost": 12.5, "status": "miss",
             "advisor": {"label": "Rest"}, "player": "Speed"},
            {"kind": "turn", "turn": 21, "title": "T21", "lost": 1, "status": "near_tie",
             "advisor": {"label": "Wit"}, "player": "Guts"}]}
        (self.tmp / "feedback" / "career-01-4242.json").write_text(json.dumps(log), encoding="utf-8")
        (self.tmp / "report" / "career-01-4242.md").write_text("# Career 1", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_grandmasters_icons(self):
        from fastapi.testclient import TestClient

        from capture.source import JsonReplay
        from gm.mechanics import Color, FragType
        from web.app import create_app

        client = TestClient(create_app(JsonReplay(ROOT / "examples" / "turn_classic_june.json")))
        images = set()
        for color in Color:
            names = [f"goddess-{color.value}"] + [f"fragment-{color.value}-{t.value}" for t in FragType]
            for name in names:
                with self.subTest(name=name):
                    response = client.get(f"/img/grandmasters/{name}.webp")
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.headers["content-type"], "image/webp")
                    self.assertEqual(response.content[8:12], b"WEBP")
                    self.assertNotIn(response.content, images)
                    images.add(response.content)
        self.assertEqual(client.get("/img/grandmasters/goddess-unknown.webp").status_code, 404)

    def test_tree_sprites(self):
        from fastapi.testclient import TestClient

        from capture.source import JsonReplay
        from web.app import create_app

        client = TestClient(create_app(JsonReplay(ROOT / "examples" / "turn_classic_june.json")))
        sources = {"red": ("speed", "power", "wit", "skill_pts"),
                   "blue": ("guts", "wit"),
                   "yellow": ("speed", "stamina", "guts", "skill_pts")}
        for color, stats in sources.items():
            for name in [f"wisdom-{color}", *(f"crystal-{color}-{stat}" for stat in stats)]:
                with self.subTest(name=name):
                    response = client.get(f"/img/grandmasters/{name}.png")
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.headers["content-type"], "image/png")
                    self.assertTrue(response.content.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(client.get("/img/grandmasters/wisdom-purple.png").status_code, 404)

    def test_mood_icons(self):
        from fastapi.testclient import TestClient

        from capture.source import JsonReplay
        from gm.serialize import MOOD_LABELS
        from web.app import create_app

        client = TestClient(create_app(JsonReplay(ROOT / "examples" / "turn_classic_june.json")))
        for mood in range(1, 6):
            response = client.get(f"/img/mood/{MOOD_LABELS[mood]}.png")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "image/png")
            self.assertTrue(response.content.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(client.get("/img/mood/unknown.png").status_code, 404)

    def test_feedback_requires_finished_career_even_with_older_reports(self):
        from fastapi.testclient import TestClient
        from capture.source import JsonReplay
        from web.app import create_app

        with mock.patch("web.app.FEEDBACK", self.tmp / "feedback"), mock.patch("web.app.REPORTS", self.tmp / "report"):
            app = create_app(JsonReplay(ROOT / "examples" / "turn_classic_june.json"))
            client = TestClient(app)
            app.state.hub.finish = {"run_id": "9999"}
            log = self.tmp / "feedback" / "career-02-9999.json"
            report = self.tmp / "report" / "career-02-9999.md"

            def blocked():
                self.assertIsNone(client.get("/api/finish").json()["advisor"])
                response = client.get("/feedback.zip")
                self.assertEqual(response.status_code, 409)
                self.assertNotIn("content-disposition", response.headers)

            blocked()
            report.write_text("# Career 2")
            for content in ('{', '{"run_id":"9999","screens":[]}', '{"run_id":"4242","screens":[{}]}'):
                log.write_text(content)
                blocked()
            log.write_text('{"run_id":"9999","screens":[{"turn":1}]}')
            report.write_text("")
            blocked()
            report.write_text("# Career 2")
            app.state.builder.running = True
            blocked()
            app.state.builder.running = False
            self.assertIsNotNone(client.get("/api/finish").json()["advisor"])
            self.assertEqual(client.get("/feedback.zip?run_id=3333").status_code, 409)
            with zipfile.ZipFile(io.BytesIO(client.get("/feedback.zip?run_id=9999").content)) as z:
                self.assertEqual(z.read("feedback/" + log.name), log.read_bytes())
                self.assertEqual(z.read("report/" + report.name), report.read_bytes())
                self.assertIn("feedback/career-01-4242.json", z.namelist())

    def test_first_export_without_reports_is_not_a_zip(self):
        from fastapi.testclient import TestClient
        from capture.source import JsonReplay
        from web.app import create_app

        with mock.patch("web.app.FEEDBACK", self.tmp / "empty"), mock.patch("web.app.REPORTS", self.tmp / "empty"):
            client = TestClient(create_app(JsonReplay(ROOT / "examples" / "turn_classic_june.json")))
            response = client.get("/feedback.zip")
            self.assertEqual(response.status_code, 409)
            self.assertFalse(zipfile.is_zipfile(io.BytesIO(response.content)))

    def test_finish_and_feedback_zip(self):
        from fastapi.testclient import TestClient

        from capture.source import JsonReplay, SourceEvent
        from web.app import create_app
        with mock.patch("web.app.FEEDBACK", self.tmp / "feedback"), mock.patch("web.app.REPORTS", self.tmp / "report"):
            app = create_app(JsonReplay(ROOT / "examples" / "turn_classic_june.json"))
            started = []
            app.state.hub.on_finish = started.append
            with TestClient(app) as client:
                self.assertIsNone(client.get("/api/finish").json()["finish"])
                fin = parse_finish(finish_packet(), no_master())
                app.state.hub.handle(SourceEvent("finish", "test", finish=fin))
                app.state.hub.handle(SourceEvent("finish", "test", finish=fin))
                self.assertEqual(started, ["4242"])                      # the report is built once
                d = client.get("/api/finish").json()
                self.assertEqual(d["finish"]["grade"], "UG6")
                self.assertEqual([x["title"] for x in d["advisor"]["differences"]], ["T20"])
                z = zipfile.ZipFile(io.BytesIO(client.get("/feedback.zip").content))
                self.assertEqual(sorted(z.namelist()), ["README.txt", "config.yaml", "feedback/career-01-4242.json",
                                                        "report/career-01-4242.md"])


if __name__ == "__main__":
    unittest.main()
