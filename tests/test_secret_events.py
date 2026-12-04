"""Every character's secret events from GameTora (tools/build_secret_events.py -> data/events.sqlite)."""
from __future__ import annotations

import unittest
from pathlib import Path

from gm import characters as ch
from gm.eventdb import EventDB
from gm.io import load_config, load_state

ROOT = Path(__file__).resolve().parent.parent
CFG = load_config()


class Table(unittest.TestCase):
    db = EventDB()

    def test_every_character_with_one_is_in(self):
        self.assertGreaterEqual(len(self.db.secret), 100)
        oguri = {se["name"]: se for se in self.db.secret[1006]}["Together Forever"]
        self.assertEqual(oguri["rewards"], {"speed": 10, "stamina": 10, "sp": 30, "hints": [[201352, 1]]})
        self.assertEqual([r["turn"] for r in oguri["win_all"]], [44, 48, 54, 56, 72])
        self.assertTrue(oguri["win_all"][-1]["objective"])

    def test_unlock_by_event_choice(self):
        cb = {se["name"]: se for se in self.db.secret[1057]}["Wherever I Go"]
        self.assertEqual(cb["unlock"]["story"], 501057524)
        self.assertEqual(cb["unlock"]["choice"], 2)


class Entry(unittest.TestCase):
    def setUp(self):
        self.st = load_state(ROOT / "examples" / "turn_classic_june.json")

    def test_any_character_gets_its_events(self):
        self.st.card_id = 101001          # no hand-made entry
        e = ch.entry(self.st, CFG)
        self.assertTrue(e and e["secret_events"])
        self.assertTrue(all("unvalued" not in se for se in e["secret_events"]))

    def test_hand_entry_wins_by_name(self):
        self.st.card_id = 105701          # Mr. C.B. [Clear Bliss]: hand-made
        names = [se["name"] for se in ch.entry(self.st, CFG)["secret_events"]]
        self.assertEqual(names.count("Exceeding Expectations"), 1)

    def test_either_race_counts(self):
        a = {"race": "A", "program": 79, "turn": 46}
        b = {"race": "B", "program": 79, "turn": 70}
        req = {"race": "A or B", "any": [a, b], "turn": 70}
        self.st.turn = 50
        self.st.race_results = [(46, 79, 2)]
        self.assertIsNone(ch._won(self.st, req))          # lost A, B still to come
        self.st.race_results = [(46, 79, 2), (70, 79, 1)]
        self.st.turn = 71
        self.assertTrue(ch._won(self.st, req))
        self.st.race_results = [(46, 79, 2), (70, 79, 3)]
        self.assertFalse(ch._won(self.st, req))

    def test_choice_unlocks_by_story_id(self):
        self.st.card_id = 108601          # chara 1086: a choice in story 501086120 picks the secret event
        e = ch.entry(self.st, CFG)
        se = next(x for x in e["secret_events"] if x.get("unlock"))
        v, why = ch.choice_bonus("", se["unlock"]["choice"], 2, self.st, CFG, se["unlock"]["story"])
        self.assertGreater(v, 0)
        self.assertTrue(why)


if __name__ == "__main__":
    unittest.main()
