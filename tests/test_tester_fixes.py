"""Fixes from tester reports: missing master.mdb, shared events, and what the feedback log records."""
from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gm import master as ms
from gm import parse, report, runlog, serialize
from gm.evaluate import advise
from gm.events import EventTable
from gm.io import load_config, load_state
from gm.serialize import advice_to_dict
from gm.state import PendingEvent
from tests.test_report import capture

ROOT = Path(__file__).resolve().parent.parent
CFG = load_config(ROOT / "config.yaml")


class MissingDatabase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_says_where_it_looked_and_what_to_do(self):
        text = ms.Master(self.tmp / "nope.mdb").problem()
        self.assertIn("nope.mdb", text)
        self.assertIn("master_mdb", text)

    def test_unreadable_file_is_not_called_missing(self):
        bad = self.tmp / "master.mdb"
        bad.write_bytes(b"not a database, just some text that is long enough")
        text = ms.Master(bad).problem()
        self.assertIn("couldn't be read", text)
        self.assertNotIn("wasn't found", text)

    def test_silent_when_unused_or_loaded(self):
        self.assertEqual(ms.no_master().problem(), "")
        ok = ms.no_master()
        ok.path, ok.available = self.tmp / "x.mdb", True
        self.assertEqual(ok.problem(), "")

    def test_the_users_name_stays_out(self):
        text = ms.Master(Path.home() / "no" / "master.mdb").problem()
        self.assertIn("%USERPROFILE%", text)
        self.assertNotIn(str(Path.home()), text)

    def test_reaches_the_panel_and_the_report(self):
        missing = ms.Master(self.tmp / "nope.mdb")
        state = load_state(ROOT / "examples" / "turn_classic_june.json")
        advice = advise(state, CFG)
        with mock.patch.object(serialize, "_master", return_value=missing):
            self.assertIn("wasn't found", advice_to_dict(state, advice, CFG)["database_problem"])
        packets = runlog.read_packets(capture(self.tmp))[0]
        c = report.build(packets, CFG, master=missing).careers[0]
        self.assertIn("**Warning:** The game database", report.render_career(c))
        self.assertFalse(report.career_json(c)["game_database"])

    def test_a_database_that_appears_later_is_used(self):
        missing = ms.Master(self.tmp / "late.mdb")
        late = ms.no_master()
        late.path, late.available = self.tmp / "late.mdb", True
        with mock.patch.dict(ms._cache), mock.patch.object(parse, "_default_master", missing):
            self.assertIs(parse.default_master(), missing)
            ms.publish_master(late)
            self.assertIs(parse.default_master(), late)


class SharedEvents(unittest.TestCase):
    def choices(self, story, event_id, n, table=None):
        table = table or EventTable(ROOT / "data" / "events.sqlite")
        return table.choices(PendingEvent(event_id=event_id, story_id=story, n_choices=n))

    def test_new_character_gets_the_common_outcomes(self):
        for suffix, event_id in ((104, 3004), (715, 7017)):      # At Summer Camp (Year 2), Extra Training
            mine = self.choices(501999000 + suffix, event_id, 2)
            known = self.choices(501034000 + suffix, event_id, 2)
            self.assertTrue(mine and all(c.outcomes for c in mine))
            self.assertEqual(mine, known)

    def test_events_that_differ_per_character_stay_unknown(self):
        self.assertEqual(self.choices(501999506, 10000, 2), [])      # Dance Lesson: 5 versions
        self.assertEqual(self.choices(501999101, 3001, 3), [])       # New Year's Resolutions: 3 versions

    def test_needs_two_copies_the_same_event_and_the_same_options(self):
        self.assertEqual(self.choices(501999710, 7007, 2), [])       # Defeat: one copy known
        self.assertEqual(self.choices(501999104, 9999, 2), [])       # another event under the same number
        self.assertEqual(self.choices(501999104, 3004, 3), [])
        self.assertEqual(self.choices(830999104, 3004, 2), [])       # not a character story

    def test_one_disagreeing_copy_is_enough_to_stop(self):
        table = copy.deepcopy(EventTable(ROOT / "data" / "events.sqlite"))
        table.events[501034104]["choices"] = []
        self.assertEqual(self.choices(501999104, 3004, 2, table), [])


class DecisionState(unittest.TestCase):
    def test_every_screen_has_energy_mood_and_fail(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        packets = runlog.read_packets(capture(tmp))[0]
        careers = report.build(packets, CFG, master=ms.no_master()).careers
        first = runlog.turn_decisions(packets, ms.no_master())[0].state
        logs = [json.loads(json.dumps(report.career_json(c))) for c in careers]
        for log in logs:
            for s in log["screens"]:
                self.assertEqual(set(s["state"]), {"energy", "max_energy", "mood", "fail"})
        got = next(s for s in logs[0]["screens"] if s["turn"] == first.turn)["state"]
        self.assertEqual((got["energy"], got["mood"]), (first.energy, first.mood))
        self.assertEqual(set(got["fail"]), {"speed", "stamina", "power", "guts", "wit"})
        self.assertIn("event", {s["kind"] for s in logs[1]["screens"]})


if __name__ == "__main__":
    unittest.main()
