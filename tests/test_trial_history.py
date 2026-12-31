"""Local-only Team Trials history and form comparisons."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import msgpack
from fastapi.testclient import TestClient

from capture.source import JsonReplay, parse_packet
from gm import trial_history
from gm.trial_history import TrialHistory, WINDOW, extract_history, extract_trials
from tests.test_ttlog import line
from web.app import create_app


def match(seed, totals=(10000, 17000, 16000), *, slot=2, build=1, style=1, first_bonus=1.8):
    horses = [dict(frame_order=i, team_id=1, card_id=100001 + 100*i, final_grade=22,
                   running_style=style if i == 1 else 2, trained_chara_id=99220000+(build if i == 1 else 10*i),
                   viewer_id=88009911, trainer_name="My account") for i in range(1, 4)]
    results = [dict(frame_order=i, team_id=1, trained_chara_id=horses[i-1]["trained_chara_id"],
                    finish_order=4-i, score_array=[line(56, 1, 1200, 1.8), line(57, 2, 1000, 1.8),
                                                 line(60, 1, base-2200, first_bonus if i == 1 else 1.8)])
               for i, base in enumerate(totals, 1)]
    horses.append(dict(frame_order=4, team_id=2, card_id=999999, viewer_id=111222333,
                       trained_chara_id=224466, trainer_name="Opponent private"))
    results.append(dict(frame_order=4, team_id=2, finish_order=1, score_array=[line(60, 1, 90000)]))
    return dict(race_start_params_array=[dict(round=1, random_seed=seed, race_horse_data_array=horses[::-1])],
                race_result_array=[dict(round=1, distance_type=slot, chara_result_array=results)])


def standing(term=20261130, score=None, at=1796300435):
    body = dict(team_stadium_user=dict(team_class=5, best_point=1500000, viewer_id=88009911),
                ranking=dict(team_class=0, term_id=term, best_point=1083145, rank=13201, viewer_id=88009911),
                border_line=dict(promotion_point=1100000, keep_point=1027939, demotion_point=1027938,
                                 promotion_rank=10000, keep_rank=26224, demotion_rank=26225))
    if score is not None:
        body["total_score_info"] = dict(final_total_score=score, all_race_result_score_bonus=28051)
    return dict(data_headers=dict(servertime=at), data=body)


class TrialTracker(unittest.TestCase):
    def test_standings_and_finals_are_separate_and_private(self):
        app = create_app(JsonReplay("examples"))
        client = TestClient(app)
        hub = app.state.hub
        hub.handle(parse_packet(standing(), "live"))
        revision = client.get("/api/races").json()["trial_revision"]
        hub.handle(parse_packet(standing(score=1029058, at=1796300440), "live"))
        self.assertGreater(client.get("/api/races").json()["trial_revision"], revision)
        result = client.get("/api/races/trials").json()
        self.assertFalse(result["groups"])
        week, = result["weeks"]
        self.assertEqual(week["week"], "2026-11-30")
        first, final = week["history"]
        self.assertEqual(first, dict(at=1796300435, team_class=5, best=1083145, rank=13201, score=None,
                                     promotion=1100000, keep=1027939, demotion=1027938,
                                     promotion_rank=10000, keep_rank=26224, demotion_rank=26225))
        self.assertEqual(final["score"], 1029058)
        for private in ("viewer", "88009911", "1500000", "28051"):
            self.assertNotIn(private, json.dumps(result))

    def test_reset_and_bad_packets(self):
        packet = standing(term=20261207)
        packet["data"]["border_line"] = []
        packet["data"]["ranking"].update(rank=0, best_point=0)
        row, = extract_history(packet)
        self.assertEqual(row.week, "2026-12-07")
        self.assertIsNone(row.rank)
        self.assertIsNone(row.best)
        self.assertIsNone(row.keep)
        packet["data"]["border_line"] = dict(promotion_point=0, demotion_point=True, keep_point=-1)
        self.assertEqual(extract_history(packet), [row])
        for bad in (None, {}, standing(20261399), standing("x"), {"ranking": [], "border_line": {}},
                    {"team_stadium_user": {"best_point": 900000}}):
            self.assertEqual(extract_history(bad), [])

    def test_game_week_boundary_and_unlimited_build_totals(self):
        reset = int(datetime(2026, 12, 7, 15, tzinfo=timezone.utc).timestamp()) * 10**9
        h = TrialHistory()
        h.observe(extract_trials(match(1)), reset - 1)
        for i in range(WINDOW + 2):
            h.observe(extract_trials(match(i + 2, build=2)), reset + i)
        h.observe(extract_trials(match(1)), reset + 100)
        data = h.snapshot()
        new, old = data["weeks"]
        self.assertEqual([new["week"], old["week"]], ["2026-12-07", "2026-11-30"])
        self.assertEqual(data["groups"][0]["races"], WINDOW)
        self.assertTrue(all(r["current"] and r["starts"] == 1 for r in old["runners"]))
        self.assertTrue(all(r["starts"] == WINDOW + 2 for r in new["runners"]))
        self.assertEqual(sorted(r["starts"] for r in data["runners"]), [1, WINDOW+2, WINDOW+3, WINDOW+3])
        earlier, = [r for r in data["runners"] if not r["current"]]
        self.assertEqual((earlier["base"], earlier["score"]), (10000, 30800))

    def test_recorded_and_live_finals_count_once_even_with_equal_scores(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            packet = standing(score=1029058)
            for i in (1, 2):
                (folder / f"{i}R.msgpack").write_bytes(msgpack.packb(packet))
            h = TrialHistory()
            h.observe(extract_history(packet), 3)
            h.observe(extract_history(standing(score=1029058, at=1796300555)), 4)
            week, = h.snapshot(folder)["weeks"]
            self.assertEqual([p["score"] for p in week["history"]], [1029058, 1029058])


class PersonalTrials(unittest.TestCase):
    def records(self, *bodies):
        history = TrialHistory()
        for i, body in enumerate(bodies):
            history.observe(extract_trials(body), i+1)
        return history.snapshot()["groups"]

    def test_only_own_runners_base_before_bonuses_and_same_slot(self):
        groups = self.records(*(match(i, first_bonus=7.0) for i in range(4)), match(4, slot=4))
        self.assertEqual([(g["slot"], g["races"]) for g in groups], [("mile", 4), ("long", 1)])
        self.assertEqual(len(groups[0]["runners"]), 3)
        r = groups[0]["runners"][0]
        self.assertTrue(r["flag"])
        self.assertEqual((r["starts"], r["base"], r["gap"], r["lowest"]), (4, 10000, -6500, 4))
        self.assertEqual(r["differences"], {"placement": -6500, "skills": 0, "other": 0})
        self.assertEqual((r["top3"], r["wins"], r["skill_points"], r["skills"]), (4, 0, 2200, 3))
        self.assertGreater(r["score"], groups[0]["runners"][1]["score"])
        self.assertFalse(any(row["flag"] for row in groups[1]["runners"]))
        for text in ("88009911", "99220001", "My account", "Opponent private", "111222333", "224466", "999999",
                     "viewer_id", "trained_chara", "race_scenario", "random_seed"):
            self.assertNotIn(text, json.dumps(groups))

    def test_evidence_threshold_ties_and_outliers(self):
        a, b = match(1), match(2)
        def flags(*bodies):
            group, = self.records(*bodies)
            return [r for r in group["runners"] if r["flag"]]
        self.assertFalse(flags(a, b, match(3, totals=(100, 200))))
        self.assertTrue(flags(a, b, match(3, totals=(16000, 16000, 18000))))
        self.assertFalse(flags(a, match(2, totals=(10000, 10000, 16000)), match(3, totals=(16000, 16000, 18000))))
        self.assertFalse(flags(a, b, match(3, totals=(35000, 16000, 18000))))

    def test_changed_build_style_and_limited_history(self):
        group, = self.records(*(match(i) for i in range(1, WINDOW + 2)),
                              match(101, build=2), match(102, build=2, style=3))
        self.assertEqual(group["races"], WINDOW)
        current = [r for r in group["runners"] if r["current"]]
        previous = [r for r in group["runners"] if not r["current"]]
        self.assertEqual(len(current), 3)
        self.assertEqual(sorted(r["starts"] for r in previous), [1, WINDOW-2])
        self.assertEqual(max(len(r["recent"]) for r in current), 5)
        self.assertFalse(any(r["flag"] for r in group["runners"]))

    def test_duplicate_replay_without_seed(self):
        a, b = match(1), match(2)
        a["race_result_array"][0]["race_scenario"] = "repeated"
        b["race_result_array"][0]["race_scenario"] = b"repeated"
        group, = self.records(a, b)
        self.assertEqual(group["races"], 1)

    def test_only_loaded_replays_link_to_the_correct_gate(self):
        from tests.test_race_review import replay
        body = match(1)
        body["race_result_array"][0]["race_scenario"] = replay()
        app = create_app(JsonReplay("examples"))
        client = TestClient(app)
        app.state.hub.handle(parse_packet({"data": body}, "live"))
        race, = client.get("/api/races").json()["races"]
        rows = client.get("/api/races/trials").json()["groups"][0]["runners"]
        self.assertEqual(sorted(r["replay"]["gate"] for r in rows), [1, 2, 3])
        self.assertTrue(all(r["replay"]["trial"] == race["trial"] for r in rows))
        app.state.hub.handle(parse_packet({"race_scenario": replay()}, "different"))
        rows = client.get("/api/races/trials").json()["groups"][0]["runners"]
        self.assertTrue(all(r["replay"] is None for r in rows))

    def test_reordered_rounds_and_malformed_inputs(self):
        a, b = match(1), match(2, slot=4, style=4)
        a["race_start_params_array"].append(dict(b["race_start_params_array"][0], round=2))
        a["race_result_array"].insert(0, dict(b["race_result_array"][0], round=2))
        a["race_result_array"].extend([None, {}, {"round": 3, "distance_type": 1}])
        groups = self.records(a)
        self.assertEqual([sorted(r["style"] for r in g["runners"]) for g in groups],
                         [["Front", "Pace", "Pace"], ["End", "Pace", "Pace"]])
        a["race_start_params_array"][0]["race_horse_data_array"][3]["trained_chara_id"] = 15
        groups = self.records(a)
        self.assertEqual(len(groups[0]["runners"]), 2)
        self.assertFalse(extract_trials(None))
        self.assertFalse(extract_trials({"race_start_params_array": [{}], "race_result_array": "invalid"}))

    def test_lazy_scan_and_live_reconnect_share_one_record(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            packet = {"data": match(1)}
            raw = msgpack.packb(packet)
            for filename in ("1R.msgpack", "2R.msgpack", "5Q.msgpack", "otherR.msgpack"):
                (folder / filename).write_bytes(raw)
            (folder / "3R.msgpack").write_bytes(b"corrupt race_start_params_array race_result_array")
            app = create_app(JsonReplay("examples"), captures=folder)
            client = TestClient(app)
            client.get("/api/races")
            self.assertFalse(app.state.hub.trials._cache)
            app.state.hub.handle(parse_packet(packet, "test"))
            def races():
                return client.get("/api/races/trials").json()["groups"][0]["races"]
            self.assertEqual(races(), 1)
            with patch("gm.trial_history._read", wraps=trial_history._read) as read:
                self.assertEqual(races(), 1)
                self.assertNotIn("1R.msgpack", [call.args[0].name for call in read.call_args_list])
            (folder / "3R.msgpack").write_bytes(msgpack.packb(match(2)))
            self.assertEqual(races(), 2)
            app.state.hub.handle(parse_packet({"data": match(3)}, "live"))
            self.assertEqual(races(), 3)
            self.assertFalse(client.get("/api/races").json()["races"])

    def test_live_feed_without_recordings_and_no_results(self):
        app = create_app(JsonReplay("examples"))
        client = TestClient(app)
        self.assertFalse(client.get("/api/races/trials").json()["groups"])
        app.state.hub.handle(parse_packet({"data": match(1)}, "live"))
        group, = client.get("/api/races/trials").json()["groups"]
        self.assertEqual(group["races"], 1)
