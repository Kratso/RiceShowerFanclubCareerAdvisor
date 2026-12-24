"""Past results (gm.results): which finished careers count, and links compared within a trainee."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from gm import results
from tests.test_report import capture

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import report as report_cli  # noqa: E402


def log(i, chara, rating, races=5, turns=(1, 78), **kw):
    screens = [{"kind": "turn", "player": "race" if t < races else "speed", "status": "followed", "lost": 0,
                "state": {"energy": 50, "mood": 5}} for t in range(20)]
    return {"run_id": str(i), "career": i, "chara": chara, "turns": list(turns), "started": i, "screens": screens,
            "final": {"rank_score": rating, "grade": "UG", "name": chara}, "estimate": None, "milestones": {}, **kw}


class Records(unittest.TestCase):
    def test_only_finished_careers_played_turn_by_turn(self):
        logs = [log(1, "A", 20000), log(2, "A", 16000, turns=(78, 78)),                 # independent training
                log(3, "A", 0, final=None, estimate={"turn": 40, "rank_score": 9000}),     # still running
                log(4, "A", 0, final=None, estimate={"turn": 78, "rank_score": 21000, "grade": "UG3"})]
        rows = results.collect(logs)
        self.assertEqual([(r["career"], r["estimated"]) for r in rows], [(1, False), (4, True)])

    def test_same_run_counts_once(self):
        self.assertEqual(len(results.collect([log(1, "A", 1000), log(1, "A", 2000)])), 1)

    def test_habits(self):
        x = log(1, "A", 1, races=3, milestones={"25": {"stats": 1500, "wisdoms": 3}})
        x["screens"][5].update(status="miss", lost=20, player="absorb red + rest")
        h = results.habits(x)
        self.assertEqual((h["races"], h["rests"], h["followed"], h["lost"]), (3, 1, 95, 1))
        self.assertEqual((h["stats25"], h["wisdoms25"], h["stats49"]), (1500, 3, None))


class Links(unittest.TestCase):
    def test_real_habit_is_found(self):
        rows = results.collect([log(i, "AB"[i % 2], 20000 + 300 * (i // 2) + 5000 * (i % 2), races=2 + i // 2)
                                for i in range(12)])
        x = results.link(rows, "races")
        self.assertEqual((results.verdict(x["p"]), x["r"], x["n"]), ("clear link", 1.0, 12))
        self.assertGreater(x["better"], x["worse"])

    def test_a_strong_trainee_is_not_a_habit(self):
        """B always races more and always rates higher, but within each trainee nothing varies together."""
        rows = results.collect([log(i, "AB"[i % 2], 20000 + 5000 * (i % 2) + 100 * (i // 4 % 2),
                                    races=4 + 8 * (i % 2) + (i // 2) % 2) for i in range(16)])
        self.assertEqual(results.verdict(results.link(rows, "races")["p"]), "no clear link")

    def test_needs_enough_careers(self):
        rows = results.collect([log(i, "A", 20000 + i, races=i) for i in range(5)])
        self.assertIsNone(results.link(rows, "races"))
        self.assertIn("Not enough careers", results.render(rows))

    def test_page(self):
        rows = results.collect([log(i, "A <b>", 20000 + 500 * i, races=i) for i in range(10)])
        page = results.to_html(results.render(rows), rows)
        self.assertEqual(page.count("<circle"), 10)
        self.assertNotIn(results.CHART, page)
        self.assertNotIn("A <b>", page)
        self.assertIn("doesn't prove", page)
        self.assertIn("No finished careers", results.render([]))


class Written(unittest.TestCase):
    def test_report_tool_writes_it_and_keeps_older_logs(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        capture(tmp)
        fb = tmp / "fb"
        fb.mkdir()
        (fb / "career-09-77.json").write_text(json.dumps(log(77, "Old", 22222)), encoding="utf-8")
        (fb / "career-10-78.json").write_text("not json", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(report_cli.main([str(tmp), "--out", str(tmp / "o"), "--json", str(fb), "--run-id", "3944"]), 0)
        self.assertIn("22,222", (tmp / "o" / "results.html").read_text(encoding="utf-8"))
        self.assertIn("milestones", json.loads((fb / "career-01-3944.json").read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
