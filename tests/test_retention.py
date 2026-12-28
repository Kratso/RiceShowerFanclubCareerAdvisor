"""Automatic cleanup is limited to confirmed, recoverably documented careers."""
import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import msgpack

from gm import report, reporting, results, retention, runlog
from tests.test_finish import finish_packet
from tests.test_parse import load
from tests.test_report import capture
from tools import report as cli
from web.app import ReportBuilder, feedback_archive, feedback_pairs


class Cleanup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.runs = self.home / "runs"
        self.out, self.logs = self.runs / "report", self.runs / "feedback"
        self.folder = self.home / "captures"
        self.folder.mkdir()
        capture(self.folder)
        fin = finish_packet()
        common = fin["data"]["single_mode_finish_common"]
        common["trained_chara"][1]["single_mode_chara_id"] = 3944
        common["chara_info"]["single_mode_chara_id"] = 3944
        self.put("1009R", fin)
        self.stem = "career-01-3944"
        self.log = self.logs / f"{self.stem}.json"
        self.md = self.out / f"{self.stem}.md"
        self.page = self.out / f"{self.stem}.html"
        self.enterContext(mock.patch("gm.paths.ROOT", self.home))
        self.enterContext(mock.patch("web.app.ROOT", self.home))
        self.hub = SimpleNamespace(config_path=self.home / "config.yaml", cfg={"reports": {}},
                                   finish=None, last_state=None, phase="idle", advisor="stable")
        self.builder = ReportBuilder(self.folder, self.out, self.hub)
        self.builder.feedback = self.logs
        self.builder.reporter = mock.Mock()
        self.builder.reporter.on.return_value = True

    def put(self, name, packet):
        (self.folder / f"{name}.msgpack").write_bytes(msgpack.packb(packet))

    def build(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main([str(self.folder), "--out", str(self.out), "--json", str(self.logs),
                                       *args]), 0)

    def prepare(self):
        self.build("--index-captures")
        # CI does not have the game's database. Simulate a fully scored saved log.
        data = json.loads(self.log.read_bytes())
        if not data["game_database"]:
            self.log.write_text(json.dumps({**data, "game_database": True}), encoding="utf-8")

    def snapshot(self):
        return {p.name: p.read_bytes() for d in (self.out, self.logs) for p in d.iterdir()}

    def test_sent_only_preserves_analytics_files_and_numbers_across_rebuilds(self):
        self.prepare()
        before = self.snapshot()
        names = {p.name for p in self.folder.iterdir()}
        self.assertEqual(retention.cleanup(self.home, {"3949"}), 0)  # unfinished
        self.assertEqual(retention.cleanup(self.home, {"3944"}), 5)
        self.assertEqual(names - {p.name for p in self.folder.iterdir()},
                         {"1000R.msgpack", "1001Q.msgpack", "1002R.msgpack", "1003Q.msgpack", "1004R.msgpack"})
        self.assertEqual(before, self.snapshot())
        self.assertEqual(retention.cleanup(self.home, {"3944"}), 0)
        self.build("--repair")
        self.build("--run-id", "3944")
        self.build("--index-captures")
        after = self.snapshot()
        for p in (self.md, self.page, self.log, self.out / "results.md", self.out / "results.html"):
            self.assertEqual(before[p.name], after[p.name], p.name)
        self.assertIn(self.stem, after["index.md"].decode())
        self.assertIn("career-02-3949.json", after)
        self.assertNotIn("career-01-3949.json", after)
        self.assertEqual(results.collect(cli.result_logs(self.logs, [], []))[0]["rating"], 22400)
        self.assertEqual(retention.load_index(self.home)["3944"]["state"], "cleaned")

    def test_archived_boundaries_isolate_resumed_run_and_preserve_last_report(self):
        self.put("999R", load("t20_event_change_of_pace"))
        self.put("1010R", load("t27_after_absorb"))
        self.stem = "career-02-3944"
        self.log = self.logs / f"{self.stem}.json"
        self.prepare()
        last = (self.out / "last.md").read_bytes()
        self.assertGreater(retention.cleanup(self.home, {"3944"}), 0)
        starts = {}
        files = runlog.CaptureFiles(self.folder)
        history = report.careers_in(files.responses(), starts=starts, archived=retention.load_index(self.home))
        self.assertEqual([(c.run_id, c.index) for c in history], [("3949", 1), ("3944", 2)])
        group = files.by_run(starts, {"3949"})["3949"]
        self.assertIn("999R.msgpack", group)
        self.assertIn("1008Q.msgpack", group)
        self.assertNotIn("1005Q.msgpack", group)
        self.build()
        self.assertEqual((self.out / "last.md").read_bytes(), last)

    def test_legacy_log_keeps_yearly_analytics_and_start_time_without_edits(self):
        # Older logs contain the decisions and rating, but lack the inputs
        # for calendar ordering and yearly totals in Past results.
        for path in list(self.folder.glob("*.msgpack")):
            path.rename(self.folder / ("170000000000000" + path.name))
        self.prepare()
        data = json.loads(self.log.read_bytes())
        self.assertIn("25", data.pop("milestones"))
        started = data.pop("started")
        self.log.write_text(json.dumps(data), encoding="utf-8")
        original = self.log.read_bytes()
        expected = (self.out / "results.md").read_bytes()
        self.assertGreater(retention.cleanup(self.home, {"3944"}), 0)
        self.build()
        self.assertEqual(self.log.read_bytes(), original)
        self.assertEqual((self.out / "results.md").read_bytes(), expected)
        index = retention.load_index(self.home)
        history = report.careers_in(runlog.CaptureFiles(self.folder).responses(), archived=index)
        row, = results.collect(cli.result_logs(self.logs, history, []))
        self.assertEqual(row["at"], started)
        self.assertIsNotNone(row["habits"]["stats25"])

    def test_confirmed_upload_cleans_automatically_and_remains_exportable(self):
        self.prepare()
        self.enterContext(mock.patch("web.app.REPORTS", self.out))
        self.enterContext(mock.patch("web.app.FEEDBACK", self.logs))
        receiver = mock.Mock(side_effect=[{"ok": True, "runs": []}, {"ok": True}])
        sender = reporting.Reporter(self.runs / "reporting.json", lambda: self.logs, feedback_pairs,
                                    url="https://receiver.invalid", send=receiver, cleanup=self.builder.cleanup)
        sender.s["seen_at"] = sender.clock() - reporting.GRACE - 1
        self.builder.reporter = sender
        before = self.snapshot()
        self.assertTrue(sender.step())
        self.assertEqual(set(json.loads(sender.path.read_bytes())["sent"]), {"3944"})
        self.assertEqual(retention.load_index(self.home)["3944"]["state"], "cleaned")
        self.assertEqual(before, self.snapshot())
        self.assertEqual(len(runlog.CaptureFiles(self.folder)), 5)
        with zipfile.ZipFile(io.BytesIO(feedback_archive("3944"))) as archive:
            for name in (f"feedback/{self.log.name}", f"report/{self.md.name}"):
                self.assertEqual(archive.read(name), before[Path(name).name])
            self.assertFalse(any(name.endswith(".msgpack") for name in archive.namelist()))
        with mock.patch.object(retention, "CaptureFiles", side_effect=AssertionError("repeated scan")):
            self.assertFalse(sender.step())
        self.assertEqual(receiver.call_count, 2)

    def test_missing_damaged_or_mismatched_copies_block_cleanup(self):
        self.prepare()
        for p in (self.log, self.md, self.page):
            raw = p.read_bytes()
            for damage in (b"", raw[:80], raw.replace(b"3944", b"7777")):
                p.write_bytes(damage)
                self.assertEqual(retention.cleanup(self.home, {"3944"}), 0)
            p.write_bytes(raw)
        log = json.loads(self.log.read_bytes())
        for patch in ({"turns": [19, 20]}, {"final": None}, {"game_database": False}, {"screens": []}):
            self.log.write_text(json.dumps({**log, **patch}), encoding="utf-8")
            self.assertEqual(retention.cleanup(self.home, {"3944"}), 0)
        self.assertEqual(len(runlog.CaptureFiles(self.folder)), 10)

    def test_locked_file_retries_without_replacing_saved_report(self):
        self.prepare()
        before = self.snapshot()
        real_unlink = Path.unlink

        def locked(path, *args, **kwargs):
            if path.name == "1002R.msgpack":
                raise PermissionError
            real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", locked):
            self.assertEqual(retention.cleanup(self.home, {"3944"}), 4)
        self.assertEqual(retention.load_index(self.home)["3944"]["state"], "cleaning")
        self.build("--repair")
        self.assertEqual(before, self.snapshot())
        self.assertEqual(retention.cleanup(self.home, {"3944"}), 1)
        self.assertEqual(retention.load_index(self.home)["3944"]["state"], "cleaned")

    def test_no_deletion_before_durable_boundary_or_on_damaged_history(self):
        self.prepare()
        with mock.patch.object(retention, "write_json", side_effect=OSError), self.assertRaises(OSError):
            retention.cleanup(self.home, {"3944"})
        for bad in ("{", "[]", '{"3944": {"starts": ["../other"]}}'):
            (self.runs / retention.INDEX).write_text(bad)
            with self.assertRaises(ValueError):
                retention.cleanup(self.home, {"3944"})
        self.assertEqual(len(runlog.CaptureFiles(self.folder)), 10)

    def test_shared_unknown_and_cross_career_packets_are_preserved(self):
        state = load("t19_mid_tree")["data"]

        def selected(*packets):
            names = []
            for i, (kind, data) in enumerate(packets, 2000):
                name = f"{i}{kind}"
                self.put(name, data)
                names.append(name + ".msgpack")
            return {p.name for p, _ in retention._owned(self.folder, names, "3944")}

        race = {**state, "race_start_info": {"program_id": 1}}
        self.assertEqual(selected(("R", race)), {"2000R.msgpack"})
        self.assertFalse(selected(("R", {**race, "race_scenario": b"replay"})))
        for extra in ({"race_scenario": b"replay"}, {"venus_data_set": {"race_scenario": "replay"}},
                      {"venus_data_set": {"race_result": {"race_scenario": "replay"}}},
                      {"race_result_array": [1], "race_start_params_array": [2]},
                      {"trained_chara": [1]}, {"progress_info": {"chara_info": state["chara_info"]}},
                      {"single_mode_finish_common": {"trained_chara": [1]}}, {"unrecognized": 1}):
            self.assertFalse(selected(("R", {**state, **extra})))
        for request in ({"current_turn": 18}, {"current_turn": 19, "single_mode_chara_id": 88},
                        {"current_turn": 19, "single_mode_start_request_common": {}},
                        {"current_turn": 19, "unrelated": True}, {"unknown": 1}):
            self.assertNotIn("2001Q.msgpack", selected(("R", state), ("Q", request), ("R", state)))
        self.assertNotIn("2001Q.msgpack", selected(("R", state), ("Q", {"current_turn": 19}),
                                                    ("R", load("t20_event_change_of_pace"))))
        self.assertNotIn("2001Q.msgpack", selected(("R", state), ("Q", {"current_turn": 19}),
                                                    ("R", None), ("R", state)))

    def test_locked_click_keeps_its_context_until_retry(self):
        self.prepare()
        with mock.patch.object(Path, "unlink", side_effect=PermissionError):
            self.assertEqual(retention.cleanup(self.home, {"3944"}), 0)
        self.assertEqual(retention.cleanup(self.home, {"3944"}), 5)

    def test_turn_78_without_a_finish_waits_for_a_later_career(self):
        shop = report.Career(1, "7", first_ns=100, last_ns=200, turns=(1, 78))
        starts = {100: "7"}
        retention.remember(self.home, {}, [shop], starts)
        self.assertEqual(retention.load_index(self.home), {})
        other = report.Career(2, "8", first_ns=300, last_ns=305, turns=(1, 4))
        retention.remember(self.home, {}, [shop, other], {**starts, 300: "8"})
        self.assertEqual(set(retention.load_index(self.home)), {"7"})

    def test_opt_out_during_a_scan_takes_effect_before_deletion(self):
        self.prepare()
        allowed = mock.Mock(side_effect=[True, False])
        self.assertEqual(retention.cleanup(self.home, {"3944"}, allowed=allowed), 0)
        self.assertEqual(retention.load_index(self.home)["3944"]["state"], "ready")

    def test_only_canonical_regular_unchanged_files_can_be_deleted(self):
        self.prepare()
        data = (self.folder / "1000R.msgpack").read_bytes()
        for name in ("001001R.msgpack", "1003R.msgpack.backup", "notes.txt"):
            (self.folder / name).write_bytes(data)
        write = retention.write_json

        def replace_file(path, index):
            write(path, index)
            (self.folder / "1002R.msgpack").write_bytes(b"replaced")

        with mock.patch.object(retention, "write_json", replace_file):
            retention.cleanup(self.home, {"3944"})
        self.assertEqual((self.folder / "1002R.msgpack").read_bytes(), b"replaced")
        for name in ("001001R.msgpack", "1003R.msgpack.backup", "notes.txt"):
            self.assertEqual((self.folder / name).read_bytes(), data)

    def test_disabled_active_custom_and_busy_are_protected(self):
        self.prepare()
        for target, changes in (
                (self.hub, {"finish": {"run_id": "3944"}}),
                (self.hub, {"last_state": SimpleNamespace(run_id="3944")}),
                (self.hub, {"cfg": {"reports": {"cleanup_sent": False}}}),
                (self.builder, {"captures": self.home / "imported"})):
            with mock.patch.multiple(target, **changes):
                self.builder.cleanup({"3944"})
        with self.builder.files_lock:
            self.builder.cleanup({"3944"})
        self.builder.reporter.on.return_value = False
        self.builder.cleanup({"3944"})
        self.assertEqual(len(runlog.CaptureFiles(self.folder)), 10)
        self.builder.reporter.on.return_value = True
        self.builder.cleanup({"3944"})
        self.assertEqual(len(runlog.CaptureFiles(self.folder)), 5)

    def test_initial_harvest_then_light_repair_and_no_index_after_failure(self):
        with mock.patch.object(self.builder, "_step", return_value=(True, "")) as step:
            self.builder._run(repair=True)
            self.assertEqual([c.args[0] for c in step.call_args_list], ["build_event_db.py", "report.py"])
            self.assertIn("--index-captures", step.call_args.args)
            self.prepare()
            step.reset_mock()
            self.builder._run(repair=True)
            step.assert_called_once()
            self.assertNotIn("--index-captures", step.call_args.args)
            step.side_effect = [(False, "database unavailable"), (True, "")]
            self.builder._run("3944", repair=True)
            self.assertNotIn("--index-captures", step.call_args.args)
