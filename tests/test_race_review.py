"""Race Watch diagnostics. Use an artificial Global replay, never a saved account."""
import base64
import gzip
import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gm.race_watch import career_review, decode, extract


def replay(events=None, spurt=700, *, bad_size=False):
    # Times are deliberately uneven. Gate 1's finish clips its last rush sample.
    frames = [(0, 0, 900, 0, -1), (2, 200, 800, 0, 1), (5, 500, 500, 0, 2),
              (7, 900, 300, 3, -1), (8, 1050, 0, 3, -1), (10, 1250, 0, 0, 1)]
    raw = struct.pack("<ifiiiiii", 0, 0, 3, 12, 31, 0, len(frames), 40)
    for t, metres, hp, rush, blocker in frames:
        raw += struct.pack("<ff2xHHbb", t, metres, 2000, hp, rush, blocker)
        raw += struct.pack("<f2xHHbb", metres + 1, 2000, 950, 0, -1) * 2
    raw += struct.pack("<i", 0)
    for rank, at, finish in [(0, spurt, 8.5), (2, -1, 9.5), (1, 0, 9.1)]:
        raw += struct.pack("<i14xf5xf", rank, at, finish)
    if events is None:
        events = [(3, 3, [0, 10, 0, 0, 1, 0]), (1, 3, [0, 10, 0, 0, 1, 0]),
                  (5, 3, [1, 20, 0, 0, 5, 0]), (6, 3, [1, 20, 0, 0, 2, 0]),
                  (2, 4, [0]), (6, 5, [2]), (7, 6, [1]), (0, 0, [0, 1])]
    raw += struct.pack("<ii", 0, len(events))
    for when, kind, params in events:
        n = len(params)
        raw += struct.pack(f"<hfbb{n}i", 6 + n * 4 - int(bad_size), when, kind, n, *params)
    return base64.b64encode(gzip.compress(raw)).decode()


def database():
    return SimpleNamespace(
        mob_names={}, chara_names={1: "A", 2: "B", 3: "C"},
        program_course_set={}, instance_course={}, course_sets={}, program_course={77: ("Test", 900, 1, 1)},
        skill_names={10: "Sprint", 11: "Sprint", 20: "Gaze"},
        skill_meta={20: SimpleNamespace(abilities=((9, 4),))})


def start():
    return dict(program_id=77, race_horse_data=[
        dict(frame_order=3, chara_id=3, skill_array=[]),
        dict(frame_order=1, chara_id=1, single_mode_chara_id=42, viewer_id=99887766,
             skill_array=[{"skill_id": k} for k in (10, 10, 11, 33)]),
        dict(frame_order=2, chara_id=2, team_id=1, skill_array=[{"skill_id": 20}])])


class Review(unittest.TestCase):
    def setUp(self):
        self.race = decode(replay(), start(), database())
        self.first, self.second, self.third = [r["review"] for r in self.race["runners"]]

    def test_comparison_uses_gate_and_distinct_ids_not_names_or_proc_count(self):
        self.assertEqual(self.first["equipped"], 3)
        self.assertEqual(self.first["activated"], 1)
        self.assertEqual(self.first["inactive"], ["Sprint", "Skill 33"])
        self.assertEqual(self.third["equipped"], 0)
        self.assertEqual(self.second["inactive"], [])
        self.assertEqual(self.race["events"][:2], [[1, 0, "Sprint"], [3, 0, "Sprint"]])
        self.assertNotIn("99887766", json.dumps(self.race))

    def test_missing_and_contradictory_skill_lists_do_not_invent_inactivity(self):
        for skills in (None, [], [{"skill_id": 33}], [{}]):
            packet = start()
            packet["race_horse_data"][1]["skill_array"] = skills
            review = decode(replay(), packet, database())["runners"][0]["review"]
            self.assertIsNone(review["equipped"])
            self.assertIsNone(review["inactive"])
            self.assertEqual(review["activated"], 1)

    def test_only_flag_fixed_passive_conditions_when_certain(self):
        master = database()
        master.program_course_set = {77: 101}
        master.course_sets = {101: (10001, 900, 1, 2)}
        master.skill_trigger = {11: ("", "rotation==1", False), 33: ("", "weather==2", False)}
        master.skill_meta[11] = SimpleNamespace(category=0, condition="rotation==1")
        master.skill_meta[33] = SimpleNamespace(category=0, condition="weather==2")

        def result(**fields):
            race = decode(replay(), dict(start(), **fields), master)
            return race["runners"][0]["review"].get("mismatches", {})

        self.assertEqual(result(), {"0": "direction"})
        self.assertEqual(result(weather=0), {"0": "direction"})
        self.assertEqual(result(weather=1), {"0": "direction", "1": "weather"})
        master.skill_meta[11].condition = "rotation==1 rotation==2"
        master.skill_meta[33].category = 1
        self.assertEqual(result(weather=1), {})
        master.skill_meta[11].condition = "rotation==1@rotation==2"
        master.skill_trigger[11] = ("", "rotation==1@rotation==2", False)
        self.assertEqual(result(), {})

    def test_actual_spurt_is_interpolated_at_distance_and_compared_with_late_race(self):
        self.assertEqual(self.first["spurt"], dict(at=6, hp=400, percent=44, earliest=600, delay=100))
        self.assertIsNone(self.second["spurt"])
        self.assertIsNone(self.third["spurt"])
        self.assertEqual([m["at"] for m in self.first["moments"] if m["kind"] == "spurt"], [6])
        for metres in (-1, 0, 1300):
            self.assertIsNone(decode(replay(spurt=metres), start(), database())["runners"][0]["review"]["spurt"])
        unknown = decode(replay(), {}, database())["runners"][0]["review"]
        self.assertNotIn("delay", unknown["spurt"])
        self.assertEqual(unknown["spurt"]["hp"], 400)

    def test_estimates_use_elapsed_time_and_clip_finish(self):
        self.assertEqual(self.first["blocked"], 5)
        self.assertEqual(self.first["rushed"], 2.5)
        blocks = [m for m in self.first["moments"] if m["kind"] == "blocked"]
        self.assertEqual([(m["source"], m["at"], m["seconds"]) for m in blocks], [(1, 2, 2.5), (2, 5, 2.5)])
        rush, = [m for m in self.first["moments"] if m["kind"] == "rushed"]
        self.assertEqual((rush["mode"], rush["at"], rush["until"]), ("Front", 7, 8.5))
        self.assertEqual([m["at"] for m in self.first["moments"] if m["kind"] == "empty"], [8])
        self.assertEqual(self.second["blocked"], 0)

    def test_targets_and_competitions_are_different_shapes(self):
        self.assertEqual([r["debuffs"] for r in (self.first, self.second, self.third)], [1, 0, 1])
        for review, kind in [(self.first, "spot"), (self.second, "charged"), (self.third, "duel")]:
            moments = review["moments"]
            self.assertEqual([m["at"] for m in moments], sorted(m["at"] for m in moments))
            self.assertIn(kind, [m["kind"] for m in moments])
        hit, = [m for m in self.third["moments"] if m["kind"] == "debuff"]
        self.assertEqual(hit, dict(at=5, source=1, name="Gaze", kind="debuff"))

    def test_legacy_masks_bad_targets_and_unclassified_hits(self):
        events = [(1, 3, [0, 42, 0, 0, 2]), (2, 3, [1, 20, 0, 0, -1]),
                  (3, 3, [1, 20, 0, 0, 9]), (4, 4, [5]), (5, 5, [2])]
        r = [h["review"] for h in decode(replay(events), start(), database())["runners"]]
        self.assertEqual([v["debuffs"] for v in r], [0, 0, 0])
        self.assertEqual([v["targets"] for v in r], [0, 1, 0])
        self.assertEqual([any(m["kind"] == "spot" for m in v["moments"]) for v in r], [True, False, True])
        old = decode(replay([(0, 3, [1, 20])]), start(), database())
        self.assertIsNone(old["runners"][0]["review"]["debuffs"])

    def test_invalid_record_does_not_consume_the_next_replay(self):
        body = dict(race_start_params_array=[start(), start()],
                    race_result_array=[dict(race_scenario=replay(bad_size=True)), dict(race_scenario=replay())])
        with patch("gm.race_watch.default_master", return_value=database()):
            race, = extract(body)
        self.assertTrue(race["runners"][1]["mine"])
        self.assertFalse(self.race["runners"][1]["mine"])

    def test_result_link_needs_unambiguous_match(self):
        result = dict(program=77, finish=1, runners=3)
        self.assertEqual(career_review(result, [self.race], "42"),
                         dict(index=0, revision="42", activated=1, equipped=3))
        self.assertIsNone(career_review(result, [self.race, self.race], "42"))
        for mismatch in (dict(program=11), dict(finish=2), dict(runners=2)):
            self.assertIsNone(career_review(dict(result, **mismatch), [self.race], "42"))

    def test_skipped_result_from_capture_to_career_panel(self):
        from capture.source import JsonReplay, parse_packet
        from gm.events import EventTracker
        from gm.io import ROOT, load_state
        from web.app import create_app

        tracker = EventTracker()
        tracker.state(load_state(ROOT / "examples" / "turn_classic_june.json"))
        body = dict(race_scenario=replay(), race_start_info=start())
        nested = dict(race_start_info=dict(start(), program_id=80), venus_data_set=body)
        with tempfile.TemporaryDirectory() as tmp:
            hub = create_app(JsonReplay("examples"), store_path=Path(tmp) / "targets.json").state.hub
            for data in (body, nested):
                event = parse_packet({"data": data}, "local", tracker)
                self.assertEqual((event.kind, event.message), ("state", "race result"))
                hub.handle(event)
                result = hub.latest["data"]["race_result"]
                self.assertEqual((result["program"], result["finish"]), (77, 1))
                self.assertEqual(result["review"], dict(revision=hub.race_revision, index=0, activated=1, equipped=3))
                self.assertNotIn("99887766", json.dumps(result))
