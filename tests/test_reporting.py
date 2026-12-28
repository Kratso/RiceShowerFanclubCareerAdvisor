"""Automatic career reports of tester builds (gm/reporting.py, receiver/, tools/pull_reports.py)."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from gm import reporting
from gm.reporting import DAY, GAP, GRACE, PER_DAY, Refused, Reporter

ROOT = Path(__file__).resolve().parent.parent
T = 1_800_000_000.0


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "feedback").mkdir()
        (self.tmp / "report").mkdir()
        for name, sub in (("FEEDBACK", "feedback"), ("REPORTS", "report")):
            p = mock.patch(f"web.app.{name}", self.tmp / sub)
            p.start()
            self.addCleanup(p.stop)
        self.now, self.calls, self.server, self.fail = T, [], set(), None

    def career(self, run: int, age: float = 2 * DAY, final=True, turns=(1, 78), **extra):
        stem = f"career-{run % 100:02d}-{run}"
        log = {"run_id": str(run), "turns": list(turns), "screens": [{"kind": "turn", "turn": 1}],
               "final": {"grade": "UG"} if final else None, **extra}
        p = self.tmp / "feedback" / f"{stem}.json"
        p.write_text(json.dumps(log), encoding="utf-8")
        (self.tmp / "report" / f"{stem}.md").write_text(f"# Career {run}", encoding="utf-8")
        os.utime(p, (T - age, T - age))
        return p

    def fake(self, url, headers, body=None):
        self.calls.append((url.rsplit("/", 1)[1], headers.get("X-Run-Id"), body))
        if self.fail:
            raise self.fail
        if url.endswith("/sent"):
            return {"ok": True, "runs": sorted(self.server)}
        self.server.add(headers["X-Run-Id"])
        return {"ok": True}

    def reporter(self, seen=True, **kw):
        from web.app import feedback_pairs
        kw.setdefault("send", self.fake)
        r = Reporter(self.tmp / "runs" / "reporting.json", lambda: self.tmp / "feedback", feedback_pairs,
                     url=kw.pop("url", "http://receiver"), clock=lambda: self.now, **kw)
        if seen and not r.s["seen_at"]:
            r.configure(seen=True)
            r.s["seen_at"] = T - DAY
        return r

    def posted(self):
        return [run for kind, run, _ in self.calls if kind == "reports"]

    def drain(self, r, steps=50):
        for _ in range(steps):
            r.step()
            self.now += GAP


class Sending(Base):
    def test_only_confirmed_reports_are_offered_for_cleanup(self):
        self.career(1)
        cleanup = mock.Mock()
        r = self.reporter(cleanup=cleanup)
        self.fail = Refused(413)
        r.s["synced_at"] = self.now
        self.assertFalse(r.step())
        cleanup.assert_not_called()
        self.fail = None
        self.career(2)
        self.now += GAP
        self.assertTrue(r.step())
        cleanup.assert_called_once_with({"2"})
        cleanup.reset_mock()
        # A restart or a reached cap must not strand an already confirmed career.
        with mock.patch.object(reporting, "TOTAL", 1):
            self.assertFalse(self.reporter(cleanup=cleanup).step())
        cleanup.assert_called_once_with({"2"})
        r.configure(enabled=False)
        cleanup.reset_mock()
        r.step()
        cleanup.assert_not_called()

    def test_cleanup_reconciles_confirmations_and_retries_without_resending(self):
        self.career(7)
        self.server.add("7")
        cleanup = mock.Mock(side_effect=[OSError, None])
        r = self.reporter(cleanup=cleanup)
        self.assertFalse(r.step())
        self.assertFalse(r.step())
        self.assertEqual(self.posted(), [])
        self.assertEqual(cleanup.call_args_list, [mock.call({"7"}), mock.call({"7"})])

    def test_bad_acknowledgement_is_never_confirmation(self):
        self.career(8)
        for answer in (None, {}, {"ok": False}, {"ok": True, "runs": "8"}, {"ok": True, "runs": ["8", "bad"]}):
            cleanup = mock.Mock()
            r = self.reporter(cleanup=cleanup, send=mock.Mock(return_value=answer))
            r.s.update(next_at=0, synced_at=0)
            self.assertFalse(r.step())
            self.assertEqual(r.s["sent"], {})
            cleanup.assert_not_called()
        r.s.update(next_at=0, synced_at=self.now)
        r.send.return_value = {"ok": False}
        self.assertFalse(r.step())
        self.assertEqual(r.s["sent"], {})
        cleanup.assert_not_called()

    def test_finish_only_waits_for_real_turns(self):
        from web.app import feedback_pairs
        self.career(1, turns=(78, 78), screens=[{"kind": "evolution", "turn": 78}])
        self.career(2, screens=[{"kind": "final_buy", "turn": 78}])
        self.career(3, final=False, turns=(78, 78), screens=[{"kind": "turn", "turn": 78}])
        self.assertEqual(list(feedback_pairs()), [])
        reporter = self.reporter()
        self.drain(reporter, 2)
        self.assertEqual(self.posted(), [])
        self.career(1)
        self.drain(reporter, 2)
        self.assertEqual(self.posted(), ["1"])

    def test_old_reports_go_out_newest_first_and_once(self):
        for run, age in ((1, 9 * DAY), (2, 5 * DAY), (3, 60)):
            self.career(run, age)
        r = self.reporter()
        self.drain(r)
        self.assertEqual(self.posted(), ["3", "2", "1"])
        self.drain(self.reporter())                       # after a restart
        self.assertEqual(len(self.posted()), 3)

    def test_reports_the_receiver_has_are_not_sent_again(self):
        self.career(1)
        self.career(2)
        self.server = {"2"}
        self.drain(self.reporter())
        self.assertEqual(self.posted(), ["1"])

    def test_only_finished_careers(self):
        self.career(1, final=False, turns=(1, 40))        # still running or abandoned
        self.career(2, final=False, age=60)               # turn 78, the end screen may still come
        self.career(3, final=False)                       # an old log from before end screens were kept
        r = self.reporter()
        r.step()
        self.assertEqual(self.posted(), ["3"])
        self.career(1, age=0)                             # it ended: the log was rewritten
        self.now += GAP
        r.step()
        self.assertEqual(self.posted(), ["3", "1"])

    def test_rate_limit_and_caps(self):
        self.assertEqual(GAP, 60)
        for run in range(1, 31):
            self.career(run)
        r = self.reporter()
        self.assertTrue(r.step())
        self.now += GAP - 1
        self.assertFalse(r.step())
        self.now += 1
        self.drain(r, 100)
        self.assertEqual(len(self.posted()), PER_DAY)
        self.now = T + DAY + 1
        self.assertTrue(r.step())
        with mock.patch.object(reporting, "TOTAL", len(r.s["sent"])):
            self.now += DAY
            self.assertFalse(r.step())

    def test_nothing_before_the_notice_or_when_off(self):
        self.career(1)
        r = self.reporter(seen=False)
        r.step()
        r.configure(seen=True)
        self.now += GRACE - 1
        r.step()
        self.assertEqual(self.calls, [])
        r.configure(enabled=False)
        self.now += DAY
        r.step()
        self.assertFalse(self.reporter().snapshot()["enabled"])     # remembered
        self.assertEqual(self.calls, [])
        r.configure(enabled=True)
        self.assertTrue(r.step())

    def test_blocked_by_config_builder_or_build(self):
        self.career(1)
        for kw in ({"allowed": lambda: False}, {"busy": lambda: True}, {"url": ""}):
            self.assertFalse(self.reporter(**kw).step())
        self.assertEqual(self.calls, [])
        self.assertFalse(self.reporter(url="").snapshot()["available"])

    def test_a_checkout_or_a_public_build_has_no_endpoint(self):
        with mock.patch.dict(os.environ), mock.patch.object(reporting, "REPORT_URL", "https://r/"):
            os.environ.pop("GM_REPORT_URL", None)
            self.assertEqual(reporting.endpoint(), "")
            with mock.patch.object(reporting.sys, "frozen", True, create=True):
                self.assertEqual(reporting.endpoint(), "https://r")
                with mock.patch.object(reporting, "TESTER_BUILD", False):
                    self.assertEqual(reporting.endpoint(), "")

    def test_failures_back_off(self):
        self.career(1)
        r = self.reporter()
        self.fail = OSError("offline")
        waits = []
        for _ in range(10):
            r.step()
            waits.append(r.s["next_at"] - self.now)
            self.now = r.s["next_at"]
        self.assertEqual(waits[:3], [GAP, 2 * GAP, 4 * GAP])
        self.assertEqual(waits[-1], reporting.RETRY_MAX)
        self.fail = Refused(429, 50_000)
        r.step()
        self.assertEqual(r.s["next_at"] - self.now, 50_000)
        self.now = r.s["next_at"]
        self.fail = Refused(410)
        r.step()
        self.assertTrue(r.snapshot()["paused"])
        self.assertEqual(r.s["next_at"] - self.now, DAY)
        self.fail, self.now = None, r.s["next_at"]
        self.assertTrue(r.step())
        self.assertFalse(r.snapshot()["paused"])

    def test_one_refused_report_does_not_block_the_rest(self):
        self.career(1, age=60)
        self.career(2)
        r = self.reporter()
        r.s["synced_at"] = T
        self.fail = Refused(413)
        r.step()
        self.fail = None
        self.drain(r)
        self.assertEqual(self.posted(), ["1", "2"])

    def test_contents(self):
        self.career(1, game_database_problem="looked in C:\\Users\\Jane Doe\\AppData and C:/Users/Jane Doe/x")
        self.reporter().step()
        with zipfile.ZipFile(io.BytesIO(self.calls[-1][2])) as z:
            self.assertEqual(z.namelist(), ["feedback/career-01-1.json", "report/career-01-1.md"])
            log = json.loads(z.read("feedback/career-01-1.json"))
        self.assertEqual(log["game_database_problem"], "looked in C:\\Users\\user\\AppData and C:/Users/user/x")

    def test_damaged_state_file(self):
        (self.tmp / "runs").mkdir()
        for text in ("{", "[]", '{"install": "x", "sent": 3}', '{"sent": {"1": 10}}',
                     '{"install": "x", "sent": {"1": 10}}', '{"install": 1.2, "sent": 1.5}'):
            (self.tmp / "runs" / "reporting.json").write_text(text)
            s = self.reporter(seen=False).s
            self.assertRegex(s["install"], "^[0-9a-f]{32}$")
            self.assertEqual(s["sent"], {})


class Panel(Base):
    def test_switch(self):
        from fastapi.testclient import TestClient
        from capture.source import JsonReplay
        from web.app import create_app
        shutil.copy2(ROOT / "config.yaml", self.tmp / "config.yaml")
        with mock.patch.dict(os.environ, GM_REPORT_URL="http://127.0.0.1:9"):
            client = TestClient(create_app(JsonReplay(ROOT / "examples" / "turn_classic_june.json"), self.tmp / "config.yaml"))
        d = client.get("/api/reporting").json()
        self.assertEqual((d["available"], d["enabled"]), (True, True))
        d = client.post("/api/reporting", json={"enabled": False, "tester": " Tester\n"}).json()
        self.assertEqual((d["enabled"], d["tester"]), (False, "Tester"))
        self.assertEqual(client.get("/api/reporting").json(), d)


@unittest.skipUnless(shutil.which("node"), "needs Node 22.5+")
class WithReceiver(Base):
    """The real client and pull tool against the Worker's code (receiver/test/serve.js)."""

    def setUp(self):
        super().setUp()
        self.node = subprocess.Popen(["node", str(ROOT / "receiver" / "test" / "serve.js")],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (self.node.kill(), self.node.communicate()))
        port = self.node.stdout.readline().strip()
        if not port:
            self.skipTest("this Node has no node:sqlite")
        self.url = f"http://127.0.0.1:{port}"

    def test_send_reconcile_and_pull(self):
        from tools.pull_reports import pull
        self.career(7)
        r = self.reporter(url=self.url, send=reporting.request)
        r.configure(tester="Zoë ../x")
        self.assertTrue(r.step())

        self.career(8)
        r.s.update(sent={}, synced_at=0, next_at=0)       # forgot what it sent: the receiver knows
        r.next_report = mock.Mock(wraps=r.next_report)
        os.utime(self.tmp / "feedback" / "career-07-7.json", (T, T))
        self.assertFalse(r.step())
        self.assertEqual(list(r.s["sent"]), ["7"])
        self.assertFalse(r.step())                        # 8: real time, within the receiver's gap
        self.assertEqual(r.s["next_at"], self.now + GAP)

        out = self.tmp / "pulled"
        self.assertEqual(pull(self.url, "test", out), 1)
        folder = out / f"zo-x-{r.s['install'][:8]}"
        self.assertEqual((folder / "report" / "career-07-7.md").read_text(), "# Career 7")
        self.assertTrue((folder / "feedback" / "career-07-7.json").is_file())
        self.assertEqual(pull(self.url, "test", out), 0)

    def test_pull_ignores_unknown_paths(self):
        from tools.pull_reports import unpack
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for n in ("../evil.md", "report/../../evil.md", "report/x.exe", "report/career-01-1.md"):
                z.writestr(n, "x")
        self.assertEqual(unpack(buf.getvalue(), self.tmp / "o" / "t"), 1)
        self.assertEqual([p.name for p in self.tmp.rglob("*") if p.name in ("evil.md", "x.exe")], [])


if __name__ == "__main__":
    unittest.main()
