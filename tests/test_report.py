"""Milestone 9: run log pairing (gm.runlog) and the run report's value-lost math (gm.report)."""
from __future__ import annotations

import contextlib
import io
import shutil
import sys
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest import mock

import msgpack

from gm import report, runlog
from gm.events import ChoiceAdvice
from gm.io import load_config
from gm.master import no_master
from gm.racelist import RaceOption
from gm.state import RunState
from tests.test_parse import load as load_fixture

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import report as report_cli  # noqa: E402  (tools/report.py)


def capture(tmp: Path) -> Path:
    """Two careers from the scrubbed fixtures: run 3944 (turns 19 and 27, with an absorb) and
    run 3949 (an event with a server preview on turn 20)."""
    seq = [
        ("R", load_fixture("t19_mid_tree")),
        ("Q", {"command_type": 1, "command_id": 102, "command_group_id": 0, "select_id": 0, "current_turn": 19}),
        ("R", load_fixture("t27_wisdom_ready_tie")),
        ("Q", {"current_turn": 27}),                                     # absorb
        ("R", load_fixture("t27_after_absorb")),
        ("Q", {"command_type": 1, "command_id": 101, "command_group_id": 0, "select_id": 0, "current_turn": 27}),
        ("R", load_fixture("t20_event_change_of_pace")),                 # a new career (run 3949)
        ("R", load_fixture("t20_event_change_of_pace_preview")),
        ("Q", {"event_id": 21074, "chara_id": 0, "choice_number": 1, "current_turn": 20}),
    ]
    for i, (kind, data) in enumerate(seq, 1000):
        (tmp / f"{i}{kind}.msgpack").write_bytes(msgpack.packb(data))
    return tmp


class Pairing(unittest.TestCase):
    def setUp(self):
        self.tmp = capture(Path(tempfile.mkdtemp()))
        self.packets, self.n = runlog.read_packets(self.tmp)
        self.cfg = load_config(ROOT / "config.yaml")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_packets_in_order(self):
        self.assertEqual((self.n, len(self.packets)), (9, 9))
        self.assertEqual([p.kind for p in self.packets[:3]], ["R", "Q", "R"])
        self.assertEqual(runlog.read_packets(self.tmp, until=1001)[1], 2)

    def test_snapshot_orders_requests_and_skips_bad_or_missing_packets(self):
        (self.tmp / "9Q.msgpack").write_bytes(msgpack.packb({"early": True}))
        (self.tmp / "1000Q.msgpack").write_bytes(msgpack.packb({}))
        (self.tmp / "20R.msgpack").write_bytes(b"\xc1")
        (self.tmp / "21R.msgpack").write_bytes(msgpack.packb([]))
        files = runlog.CaptureFiles(self.tmp, until=1001)
        (self.tmp / "1001Q.msgpack").unlink()
        (self.tmp / "42R.msgpack").write_bytes(msgpack.packb({}))
        self.assertEqual(len(files), 6)
        self.assertEqual([(p.ns, p.kind) for p in runlog.iter_packets(files)],
                         [(9, "Q"), (1000, "Q"), (1000, "R")])
        self.assertEqual([p.ns for p in files.responses()], [1000])

    def test_replay_budget_does_not_limit_the_decisions(self):
        replay = runlog.Replay(runlog.capture_files(self.tmp), budget=128)
        self.assertEqual(list(replay), self.packets)
        self.assertEqual(list(replay), self.packets)
        self.assertLessEqual(sum(map(len, replay.cache.values())), 128)

    def test_read_ahead_is_bounded_and_preserves_packet_order(self):
        requested = []

        def paths():
            for path in runlog.CaptureFiles(self.tmp):
                requested.append(path)
                yield path

        stream = runlog.iter_packets(paths(), prefetch=True)
        first = next(stream)
        self.assertLessEqual(len(requested), 4)
        self.assertEqual([first, *stream], self.packets)

    def test_archive_matches_whole_capture_including_skipped_final_buys(self):
        from gm.parse import default_master
        last = load_fixture("t19_mid_tree")
        last["data"]["chara_info"].update(single_mode_chara_id=4242, turn=78)
        (self.tmp / "1010R.msgpack").write_bytes(msgpack.packb(last))
        (self.tmp / "1011Q.msgpack").write_bytes(msgpack.packb({"gain_skill_info_array": [{"skill_id": 1}]}))
        packets, _ = runlog.read_packets(self.tmp)
        before = report.build(packets, self.cfg, {"3944", "3949"})
        files = runlog.CaptureFiles(self.tmp)
        starts = {}
        careers = report.careers_in(files.responses(), starts=starts)
        after = report.build_archive(files, self.cfg, careers, starts)
        self.assertEqual(report.check(after), report.check(before))
        self.assertEqual(report.render_index(after), report.render_index(before))
        self.assertEqual(after.skills_unfollowed, int(bool(default_master().skill_meta)))
        self.assertEqual(after.careers, before.careers)
        self.assertFalse(after.turn_rows or after.event_rows or after.race_records or after.skill_records)

    def test_selected_replay_keeps_previews_and_only_reads_that_runs_requests(self):
        files = runlog.CaptureFiles(self.tmp)
        starts = {}
        careers = report.careers_in(files.responses(), starts=starts)
        with mock.patch.object(runlog, "Replay", wraps=runlog.Replay) as replay:
            result = report.build_archive(files, self.cfg, careers, starts, {"3949"})
        self.assertEqual([p.stem for p in replay.call_args.args[0]], ["1006R", "1007R", "1008Q"])
        self.assertEqual(result.careers[0].index, 2)
        self.assertIn("preview", result.careers[0].screens[0].note)

    def test_resumed_run_keeps_both_segments_and_late_requests(self):
        for i, pk in enumerate(self.packets[:2], 1010):
            (self.tmp / f"{i}{pk.kind}.msgpack").write_bytes(msgpack.packb(pk.data))
        files = runlog.CaptureFiles(self.tmp)
        starts = {}
        careers = report.careers_in(files.responses(), starts=starts)
        groups = files.by_run(starts, {"3944"})
        self.assertEqual(groups["3944"], files.names[:6] + files.names[-2:])
        self.assertEqual([c.run_id for c in careers], ["3944", "3949"])
        self.assertEqual(careers[0].last_ns, 1010)

    def test_background_jobs_release_decoded_packets(self):
        from tools import build_event_db
        for i in range(50):
            (self.tmp / f"{2000+i}R.msgpack").write_bytes(msgpack.packb({"extra": b"x" * 8192}))
        original = runlog.Packet
        live = weakref.WeakValueDictionary()
        peak = 0

        def watch(*args):
            nonlocal peak
            packet = original(*args)
            live[id(packet)] = packet
            peak = max(peak, len(live))
            return packet

        with mock.patch.object(runlog, "Packet", watch), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(report_cli.main([str(self.tmp), "--out", str(self.tmp / "reports")]), 0)
            self.assertEqual(build_event_db.main([str(self.tmp), "--db", str(self.tmp / "test.sqlite")]), 0)
        self.assertGreater(peak, 0)
        self.assertLessEqual(peak, 4)
        story = self.packets[6].data["data"]["unchecked_event_array"][0]["story_id"]
        self.assertIn(story, build_event_db.EventTable(self.tmp / "test.sqlite").events)

    def test_turns_pair_with_the_state_before(self):
        ds = runlog.turn_decisions(self.packets, no_master())
        self.assertEqual([(d.run_id, d.turn, d.label, d.ns) for d in ds],
                         [("3944", 19, "power", 1001), ("3944", 27, "absorb red + speed", 1005)])
        self.assertTrue(ds[1].state.wisdom_ready)     # the pre-absorb state, not the one after

    def test_event_pairs_with_its_preview(self):
        rows = runlog.event_decisions(self.packets, self.cfg, None, no_master())
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r.run_id, r.turn, r.player, r.n, r.source, r.ns), ("3949", 20, 1, 3, "preview", 1008))
        self.assertEqual(len(r.ranked), 3)

    def test_goddess_reports_use_the_actual_screen_order(self):
        for ids, raw, expected in [((1, 5, 4), 5, 2), ((1, 3, 5), 5, 3),
                                   ((3, 2, 6), 3, 1), ((1, 3, 6), 5, None)]:
            with self.subTest(ids=ids, raw=raw):
                packet = load_fixture("t20_event_change_of_pace")
                ev = packet["data"]["unchecked_event_array"][0]
                ev.update(event_id=205023, story_id=400005430)
                ev["event_contents_info"]["choice_array"] = [dict(gain_select_id_index=i) for i in ids]
                packets = [runlog.Packet(1000, "R", packet),
                           runlog.Packet(1001, "Q", dict(event_id=205023, choice_number=raw))]
                bundle = report.build(packets, self.cfg, master=no_master())
                career = bundle.careers[0]
                screen = report.career_json(career)["screens"][0]
                self.assertEqual(bundle.event_rows[0].player, expected)
                self.assertNotIn("#5", report.render_career(career))
                if expected is None:
                    self.assertEqual(screen["status"], "unscored")
                    self.assertEqual(screen["player"], "Unknown choice")
                else:
                    self.assertTrue(screen["player"].startswith(f"#{expected} "))
                    self.assertEqual(screen["player_option"]["label"], screen["player"])
                    self.assertIsNotNone(screen["lost"])
                    if raw == 5:
                        choice = bundle.event_rows[0].state.event.choices[expected - 1]
                        self.assertTrue(any(e.target in ("210281", "210282") for e in choice.outcomes[0]))

    def test_careers_split_by_run_id(self):
        cs = report.careers_in(self.packets)
        self.assertEqual([(c.index, c.run_id, c.turns) for c in cs], [(1, "3944", (19, 27)), (2, "3949", (20, 20))])
        b = report.build(self.packets, self.cfg, master=no_master())
        self.assertEqual([[(s.kind, s.turn) for s in c.screens] for c in b.careers],
                         [[("turn", 19), ("turn", 27)], [("event", 20)]])
        only = report.build(self.packets, self.cfg, only={"3949"}, master=no_master())
        self.assertEqual([c.run_id for c in only.careers], ["3949"])
        self.assertEqual(only.turn_rows, [])

    def test_report_numbers_match_the_compare_harness(self):
        b = report.build(self.packets, self.cfg, master=no_master())
        rows = runlog.evaluate(runlog.turn_decisions(self.packets, no_master()), self.cfg)
        s = runlog.turn_summary(rows)
        chk = report.check(b)
        self.assertEqual(chk["turn top-1"], s["top1"])
        self.assertEqual(chk["turn top-3"], s["top3"])
        ev = runlog.event_decisions(self.packets, self.cfg, None, no_master())
        self.assertEqual(chk["event advisor = player"],
                         (sum(r.advisor == r.player for r in ev if r.advisor), sum(1 for r in ev if r.advisor)))
        for c in b.careers:
            for sc in c.screens:
                if sc.player_option is not None and sc.top is not None and sc.status != "followed":
                    self.assertAlmostEqual(sc.lost, round(sc.top.score - sc.player_option.score, 1))

    def test_cli_writes_reports_and_index(self):
        out = self.tmp / "out"
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(report_cli.main([str(self.tmp), "--out", str(out), "--check"]), 0)
        names = sorted(p.name for p in out.iterdir())
        self.assertIn("career-01-3944.md", names)
        self.assertIn("career-02-3949.html", names)
        self.assertIn("index.md", names)
        self.assertIn("last.html", names)
        self.assertIn("# Career 2", (out / "last.md").read_text(encoding="utf-8"))
        idx = (out / "index.md").read_text(encoding="utf-8")
        self.assertIn("score components", idx)
        self.assertNotIn("viewer_id", idx)
        self.assertIn("turn top-1", buf.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(report_cli.main([str(self.tmp), "--out", str(out), "--career", "3"]), 1)

    def test_missing_finish_run_is_a_failed_build(self):
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            result = report_cli.main([str(self.tmp), "--out", str(self.tmp / "out"), "--run-id", "9999"])
        self.assertEqual(result, 1)
        self.assertIn("No decision screens found for career 9999", buf.getvalue())

    def test_cli_writes_the_decision_log(self):
        import json
        fb = self.tmp / "feedback"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(report_cli.main([str(self.tmp), "--out", str(self.tmp / "out"), "--json", str(fb)]), 0)
        d = json.loads((fb / "career-01-3944.json").read_text(encoding="utf-8"))
        from gm.version import VERSION
        self.assertEqual((d["app_version"], d["run_id"]), (VERSION, "3944"))
        self.assertTrue(d["screens"])
        self.assertTrue(all(x["status"] in ("miss", "near_tie") for x in d["differences"]))
        lost = [x["lost"] or 0 for x in d["differences"] if x["status"] == "miss"]
        self.assertEqual(lost, sorted(lost, reverse=True))
        self.assertNotIn("viewer_id", json.dumps(d))


class FinalUma(unittest.TestCase):
    """The career's end screen (single_mode_finish_common) becomes the report's Final uma."""
    def setUp(self):
        from tests.test_finish import finish_packet
        self.tmp = capture(Path(tempfile.mkdtemp()))
        fin = finish_packet()
        common = fin["data"]["single_mode_finish_common"]
        for tc in common["trained_chara"]:
            tc["single_mode_chara_id"] = 3944
        common["chara_info"]["single_mode_chara_id"] = 3944
        (self.tmp / "1009R.msgpack").write_bytes(msgpack.packb(fin))
        self.packets = runlog.read_packets(self.tmp)[0]
        self.cfg = load_config(ROOT / "config.yaml")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_final_attached_to_its_career(self):
        cs = report.careers_in(self.packets)
        self.assertEqual([c.run_id for c in cs], ["3944", "3949"])    # the end screen adds no career
        self.assertEqual((cs[0].final["grade"], cs[0].final["rank_score"]), ("UG6", 22400))
        self.assertIsNone(cs[1].final)

    def test_repair_waits_for_packets_before_the_final_turn(self):
        c = report.Career(1, "4402", turns=(78, 78), final={"grade": "UG"})
        self.assertIsNone(report_cli.repair_kind(c, self.tmp, self.tmp))
        c.turns = (1, 78)
        self.assertEqual(report_cli.repair_kind(c, self.tmp, self.tmp), "rebuild")

    def test_past_results_keep_archived_actions_until_the_career_is_rebuilt(self):
        import json
        career = report.careers_in(self.packets)[0]
        log = self.tmp / f"{career.slug}.json"
        saved = [{"kind": "turn", "player": "rest", "status": "followed"}]
        log.write_text(json.dumps({"run_id": career.run_id, "screens": saved}), encoding="utf-8")
        merged, = report_cli.result_logs(self.tmp, [career], [])
        self.assertEqual(merged["screens"], saved)
        self.assertEqual(merged["final"]["rank_score"], 22400)
        log.write_text(json.dumps({"run_id": career.run_id, "screens": [None]}), encoding="utf-8")
        fallback, = report_cli.result_logs(self.tmp, [career], [])
        self.assertEqual(fallback["screens"], [])
        log.write_text(json.dumps({"run_id": career.run_id, "screens": saved}), encoding="utf-8")
        fresh = report.build(self.packets, self.cfg, {career.run_id}).careers[0]
        updated, = report_cli.result_logs(self.tmp, [fresh], [fresh])
        self.assertEqual(updated["screens"], report.career_json(fresh)["screens"])

    def test_selective_repair(self):
        out, logs = self.tmp / "reports", self.tmp / "logs"
        args = [str(self.tmp), "--out", str(out), "--json", str(logs)]
        log = logs / "career-01-3944.json"
        md = out / "career-01-3944.md"
        page = md.with_suffix(".html")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(report_cli.main(args + ["--repair", "--exclude-run", "3944"]), 0)
            self.assertFalse(log.exists())
            self.assertEqual(report_cli.main(args + ["--repair"]), 0)
            self.assertTrue(log.exists())
            self.assertFalse((logs / "career-02-3949.json").exists())
            self.assertEqual(report_cli.main(args), 0)
            latest = (out / "last.md").read_bytes()
            with mock.patch.object(report, "build", side_effect=AssertionError("healthy reports")):
                self.assertEqual(report_cli.main(args + ["--repair"]), 0)
            for path in (log, page, md):
                path.write_bytes(path.read_bytes()[:200])
                with mock.patch.object(report, "build", wraps=report.build) as build:
                    self.assertEqual(report_cli.main(args + ["--repair"]), 0)
                    if path == page:
                        build.assert_not_called()
                    else:
                        self.assertEqual(build.call_args.args[2], {"3944"})
                self.assertEqual((out / "last.md").read_bytes(), latest)
                self.assertIsNone(report_cli.repair_kind(report.careers_in(self.packets)[0], out, logs))

    def test_rendered_in_report_index_and_json(self):
        import json
        b = report.build(self.packets, self.cfg, master=no_master())
        md = report.render_career(b.careers[0])
        self.assertIn("## Final uma", md)
        self.assertIn("**UG6**, rating **22,400**", md)
        self.assertIn("1395 / 1554", md)
        self.assertLess(md.index("## Final uma"), md.index("## Summary"))
        self.assertIn("not captured", report.render_career(b.careers[1]).lower())   # estimated with master.mdb
        idx = report.render_index(b)
        self.assertIn("| UG6 22,400 |", idx)
        d = report.career_json(b.careers[0])
        self.assertEqual((d["final"]["grade"], d["final"]["stats"]["speed"]), ("UG6", 1395))
        self.assertIsNone(report.career_json(b.careers[1])["final"])
        self.assertNotIn("viewer_id", json.dumps(d))


class Rating(unittest.TestCase):
    """gm.rating: the rating from stats, skills and aptitudes, for careers without an end screen."""
    def master(self):
        from gm.master import SkillTags
        m = no_master()
        m.skill_grade = {110061: 0, 200582: 174, 201112: 129}
        m.skill_group = {110061: (11006, 3), 200582: (20058, 2), 201112: (20111, 1)}
        m.skill_tags = {201112: SkillTags(distances=frozenset({"mile", "long"}))}
        m.rank_bands = [(1, 0, 299), (2, 300, 599), (3, 600, 899)]
        return m

    def test_stat_points(self):
        from gm import rating
        self.assertEqual(rating.stat_points(100), 0.5 * 50 + 0.8 * 50)
        pts = [rating.stat_points(v) for v in range(0, 2001, 25)]
        self.assertEqual(pts, sorted(pts))
        self.assertAlmostEqual(rating.stat_points(1850) - rating.stat_points(1800), 50 * rating.SLOPES[-1])

    def test_skills_unique_and_aptitude(self):
        from gm import rating
        chara = {"speed": 0, "stamina": 0, "power": 0, "guts": 0, "wiz": 0,
                 "proper_distance_mile": 8, "proper_distance_long": 2,      # S mile, F long: the best counts
                 "skill_array": [{"skill_id": 110061, "level": 4}, {"skill_id": 200582, "level": 1},
                                 {"skill_id": 201112, "level": 1}]}
        m = self.master()
        self.assertEqual(rating.estimate(chara, m), round(170 * 4 + 174 + 129 * 1.1))
        self.assertEqual(rating.rank_of(650, m), 3)
        self.assertIsNone(rating.estimate(chara, no_master()))

    def test_report_shows_the_estimate(self):
        chara = {"turn": 60, "speed": 900, "stamina": 600, "power": 700, "guts": 500, "wiz": 600,
                 "skill_array": [{"skill_id": 200582, "level": 1}]}
        est = report.estimate_final(chara, self.master())
        self.assertEqual((est["turn"], est["stats"]["wit"]), (60, 600))
        md = "\n".join(report.render_final(None, est))
        self.assertIn("**Estimated** from turn 60", md)
        self.assertIn(f"≈{est['rank_score']:,}", md)
        self.assertEqual(report.final_label(None, est), f"≈{est['grade']} {est['rank_score']:,} (t60)")
        self.assertIsNone(report.estimate_final(chara, no_master()))


def _row(rank, ranked, run="1", turn=10, choices=None):
    st = RunState(turn=turn, stats={}, energy=50)
    st.run_id = run
    d = runlog.Decision(0, turn, st, ranked[rank][0] if rank is not None else "outing", ns=turn)
    return runlog.Row(d, ranked, rank, ranked[rank][1] if rank is not None else None,
                      len(ranked) if choices is None else choices, None, [["why"]] * len(ranked))


RANKED = [("speed", 100.0, {"stats": 60, "fragments": 40}),
          ("wit", 97.0, {"stats": 50, "fragments": 47}),
          ("rest", 50.0, {"energy": 50})]


class ValueLost(unittest.TestCase):
    def test_buy_now_is_distinct_from_the_end_plan(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        st = RunState(turn=16, stats={}, energy=50, run_id="917")
        names = {1: "Latch On", 2: "Hot Pursuit", 3: "Feature Act", 4: "Other"}
        def purchase(ids, now):
            adv = SimpleNamespace(buy_now=[SimpleNamespace(name=names[i]) for i in sorted(now)], now_why="")
            return runlog.MidBuy(st, ids, {1, 2, 3}, now, adv)

        records = [purchase({3}, {1, 2}), purchase({1}, {1, 2}), purchase({1, 3, 4}, {1, 2}),
                   purchase({3}, set()), runlog.MidBuy(st, {1}, set(), set())]
        with patch("gm.skills._m", return_value=SimpleNamespace(skill_names=names)):
            screens = report.skill_screens(records, {})
        self.assertEqual([s.status for s in screens], ["miss", "followed", "miss", "miss", "unscored"])
        self.assertEqual(screens[0].top.label, "Latch On, Hot Pursuit")
        self.assertEqual(screens[3].top.label, "nothing now")
        self.assertIsNone(screens[4].top)
        c = report.Career(1, "917", screens=screens)
        data = report.career_json(c)
        self.assertEqual(data["screens"][0]["purchases"], [
            {"id": 3, "name": "Feature Act", "buy_now": False, "in_plan": True}])
        self.assertEqual(data["agreement"]["buy"]["judged"], 4)
        check = report.check(report.Build([c], skill_records=records))
        self.assertEqual(check["mid-run buys recommended now"], (2, 6))
        self.assertEqual(check["mid-run buys in plan"], (5, 6))
        md = report.render_career(c)
        self.assertIn("Feature Act (planned for later)", md)
        self.assertIn("1/3 recommended now, 2/3 in the end plan", md)
        self.assertIn("1/1 recommended now, 1/1 in the end plan", md)

    def test_turn_statuses(self):
        sc = report.turn_screens([_row(0, RANKED), _row(1, RANKED), _row(2, RANKED), _row(None, RANKED),
                                  _row(0, RANKED[:1])])
        self.assertEqual([(s.status, s.lost) for s in sc],
                         [("followed", 0.0), ("near_tie", 3.0), ("miss", 50.0), ("unscored", None), ("no_choice", None)])
        self.assertEqual(sc[1].drivers, {"stats": 10, "fragments": -7})
        self.assertEqual(sc[2].drivers, {"stats": 60, "energy": -50, "fragments": 40})
        self.assertEqual((sc[1].top.label, sc[1].runner.label, sc[1].player), ("speed", "wit", "wit"))

    def test_event_statuses(self):
        ranked = [ChoiceAdvice(2, 30.0, ["Speed +10"], breakdown={"stats": 30}),
                  ChoiceAdvice(1, 12.0, ["SP +20"], breakdown={"skill_pts": 12}),
                  ChoiceAdvice(3, None)]
        rows = [runlog.EventRow(5, "E", 1, 3, "preview", 2, p, g, {}, 0, "1", 5, ranked)
                for p, g in ((2, 0.0), (1, 18.0), (3, None))]
        rows.append(runlog.EventRow(6, "F", 1, 2, "none", None, 1, None, {}, 0, "1", 6, []))
        sc = report.event_screens(rows)
        self.assertEqual([(s.status, s.lost) for s in sc],
                         [("followed", 0.0), ("miss", 18.0), ("miss", None), ("unscored", None)])
        self.assertEqual(sc[1].drivers, {"stats": 30, "skill_pts": -12})

    def test_race_values(self):
        opts = [RaceOption(1, "A", "G1", 2000, "turf", 1, 40.0), RaceOption(2, "B", "G2", 1600, "turf", 1, 37.5),
                RaceOption(3, "C", "G3", 1200, "turf", 1, 10.0)]
        recs = [runlog.RaceEntry(30, "1", 1, p, "choice", opts) for p in (1, 2, 3)]
        recs.append(runlog.RaceEntry(31, "1", 2, 9, "objective"))
        recs.append(runlog.ContinueCall(30, "1", 3, False, (True, "why")))
        sc = report.race_screens(recs)
        self.assertEqual([(s.kind, s.status, s.lost) for s in sc],
                         [("race", "followed", 0.0), ("race", "near_tie", 2.5), ("race", "miss", 30.0),
                          ("race", "no_choice", None), ("continue", "miss", None)])

    def test_agreement_and_rollups(self):
        a = report.Career(1, "1", screens=report.turn_screens([_row(0, RANKED), _row(2, RANKED, "1", 11),
                                                                _row(1, RANKED, "1", 12)]))
        b = report.Career(2, "2", screens=report.turn_screens([_row(2, RANKED, "2", 40)]))
        ag = report.agreement(a.screens)
        self.assertEqual((ag["judged"], ag["followed"], ag["near_tie"], ag["miss"], ag["lost"], ag["max_lost"]),
                         (3, 1, 1, 1, 53.0, 50.0))
        comp = {k: (dm, dt, pro, con) for k, dm, dt, pro, con in report.component_rollup([a, b])}
        self.assertEqual(comp["stats"], (2, 1, 130, 0))       # drives both misses and the near-tie
        self.assertEqual(comp["energy"], (0, 0, 0, 100))
        q = report.questionable([a, b])
        self.assertEqual([(g["pattern"], g["n"], g["careers"], g["lost"]) for g in q], [("speed → rest", 2, 2, 100.0)])
        self.assertEqual(report.questionable([a]), [])          # one career is not a pattern
        md = report.render_career(a)
        self.assertIn("**53**", md)
        self.assertIn("| 11 | Main turn | ✗ |", md)
        html = report.md_to_html(md)
        self.assertIn("<table>", html)
        self.assertIn("<h1>Career 1", html)



try:
    import fastapi  # noqa: F401
    import httpx    # noqa: F401
    HAVE_WEB = True
except ImportError:
    HAVE_WEB = False


@unittest.skipUnless(HAVE_WEB, "fastapi/httpx not installed")
class PanelLink(unittest.TestCase):
    def test_startup_and_leaving_career_schedule_repair(self):
        import asyncio
        from fastapi.testclient import TestClient
        from capture.source import StateSource, SourceEvent
        from web.app import create_app
        source = StateSource()
        source.poll = lambda: []
        app = create_app(source)
        hub = app.state.hub
        with mock.patch.object(app.state.builder, "repair") as repair, TestClient(app):
            repair.assert_called_once_with()
            hub.phase = "career"
            idle = SourceEvent("skip", "test", phase="idle")
            asyncio.run(hub.process([idle]))
            asyncio.run(hub.process([idle]))
            self.assertEqual(repair.call_count, 2)

    def test_report_route(self):
        from fastapi.testclient import TestClient

        from capture.source import JsonReplay
        from web.app import create_app
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "last.html").write_text("<h1>Career 7</h1>", encoding="utf-8")
            (tmp / "index.html").write_text("<h1>index</h1>", encoding="utf-8")
            app = create_app(JsonReplay(ROOT / "examples" / "turn_classic_june.json"))
            app.state.reports = tmp
            with TestClient(app) as client:
                self.assertIn('href="/reports"', client.get("/").text)
                self.assertIn("Career 7", client.get("/report/last.html").text)
                self.assertIn("index", client.get("/report/").text)
                self.assertEqual(client.get("/report/nope.html").status_code, 404)
                self.assertEqual(client.get("/report/..%2Fconfig.yaml").status_code, 404)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_reports_page_lists_careers(self):
        from fastapi.testclient import TestClient

        from capture.source import JsonReplay
        from web.app import create_app
        tmp = Path(tempfile.mkdtemp())
        try:
            for n, run, turns in ((1, 3944, "15–78"), (2, 3945, "1–40")):
                (tmp / f"career-0{n}-{run}.md").write_text(
                    f"# Career {n}: Taiki Shuttle (run {run})\n\nTurns {turns} captured; 9 decision screens.\n",
                    encoding="utf-8")
                (tmp / f"career-0{n}-{run}.html").write_text("<h1>x</h1>", encoding="utf-8")
            (tmp / "index.html").write_text("<h1>index</h1>", encoding="utf-8")
            app = create_app(JsonReplay(ROOT / "examples" / "turn_classic_june.json"))
            app.state.reports = tmp
            with TestClient(app) as client:
                self.assertIn("Run reports", client.get("/reports").text)
                d = client.get("/api/reports").json()
                self.assertEqual([c["career"] for c in d["careers"]], [2, 1])         # newest first
                self.assertEqual(d["careers"][0]["file"], "career-02-3945.html")
                self.assertEqual(d["careers"][0]["turns"], "Turns 1–40 captured")
                self.assertTrue(d["has_index"])
                self.assertFalse(d["can_build"])                                       # no capture folder given
                self.assertEqual(client.post("/api/reports/build").status_code, 409)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_rebuild_refreshes_the_event_database_first(self):
        import gm.events as events
        from web.app import ReportBuilder
        calls = []

        def fake(cmd, **kw):
            calls.append(Path(cmd[1]).name)
            out = "wrote data/events.sqlite" if calls[-1] == "build_event_db.py" else "32 careers"
            return mock.Mock(returncode=0, stdout=out, stderr="")
        events._table = object()
        b = ReportBuilder("captures", Path("runs/report"))
        with mock.patch("web.app.subprocess.run", fake):
            b._run()
        self.assertEqual(calls, ["build_event_db.py", "report.py"])
        self.assertIsNone(events._table)                       # reloaded on the next event screen
        self.assertTrue(b.last["ok"])
        self.assertEqual(b.last["message"], "32 careers; event database rebuilt")

        def broken(cmd, **kw):
            return mock.Mock(returncode=1, stdout="", stderr="Traceback\nboom")
        with mock.patch("web.app.subprocess.run", broken):
            b._run()
        self.assertFalse(b.last["ok"])
        self.assertEqual(b.last["message"], "event database: boom")


if __name__ == "__main__":
    unittest.main()
