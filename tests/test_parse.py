"""Milestone 2: real Grand Masters responses -> RunState (golden fixtures).

The fixtures in tests/fixtures/ are scrubbed responses from a real Steam Global
career (tools/make_fixture.py). Golden values run on the formula fallback, so
they pass without master.mdb; the card-type checks need master.mdb and skip
when it isn't installed.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from gm.evaluate import advise
from gm.io import load_config
from gm.master import DEFAULT_PATH, Master, effect_formula, no_master, spirit_formula
from gm.mechanics import Color, FragType
from gm.parse import parse_response

FIXTURES = Path(__file__).resolve().parent / "fixtures"
LETTER = {Color.RED: "R", Color.BLUE: "B", Color.YELLOW: "Y"}
TYPE3 = {FragType.SPD: "spe", FragType.STA: "sta", FragType.POW: "pow",
         FragType.GUTS: "gut", FragType.WIT: "wit", FragType.SP: "sp"}


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def parse(name: str, master: Master | None = None):
    return parse_response(load(name), master or no_master())


def icons(state) -> dict[str, str]:
    return {c.id: LETTER[c.fragment.color] + TYPE3[c.fragment.type] + ("x2" if c.fragment.count > 1 else "")
            for c in state.commands if c.fragment and c.enabled}


# name: turn, levels (B, R, Y), tree colours, wisdom colour or None, absorbed, enabled / all commands, icons
GOLDEN = {
    "t16_event_pending": (16, (1, 0, 1), "", None, False, (9, 10), {
        "speed": "Bpow", "stamina": "Bsp", "power": "Rspx2", "guts": "Ysp", "wit": "Ysta",
        "outing": "Bpow", "outing:goddess": "Bpow", "race": "Yspx2", "rest": "Rsta"}),
    "t17_x2_outing_rest": (17, (1, 0, 1), "R", None, False, (9, 10), {
        "speed": "Ypow", "stamina": "Bwit", "power": "Bsp", "guts": "Rgut", "wit": "Rsp",
        "outing": "Rstax2", "outing:goddess": "Rstax2", "race": "Bpow", "rest": "Yspex2"}),
    "t19_mid_tree": (19, (1, 0, 1), "RRRR", None, False, (9, 10), {
        "speed": "Bsp", "stamina": "Bsta", "power": "Ywit", "guts": "Rsp", "wit": "Ysp",
        "outing": "Ysp", "outing:goddess": "Ysp", "race": "Bsp", "rest": "Rspe"}),
    "t23_x2_training": (23, (1, 1, 1), "", None, False, (9, 10), {
        "speed": "Yspx2", "stamina": "Rsp", "power": "Bsp", "guts": "Ysp", "wit": "Bspe",
        "outing": "Ywitx2", "outing:goddess": "Ywitx2", "race": "Bgutx2", "rest": "Rspex2"}),
    "t24_year_end": (24, (1, 1, 1), "BB", None, False, (9, 10), {
        "speed": "Rspe", "stamina": "Bsta", "power": "Bsta", "guts": "Ygut", "wit": "Ygut",
        "outing": "Rwit", "outing:goddess": "Rwit", "race": "Yspx2", "rest": "Bsp"}),
    "t25_objective_race": (25, (1, 1, 1), "BBYY", None, False, (1, 10), {"race": "Rpowx2"}),
    "t27_wisdom_ready_tie": (27, (1, 1, 1), "BBYYRRYY", Color.RED, False, (9, 10), {}),
    "t27_after_absorb": (27, (1, 2, 1), "", None, True, (9, 10), {}),
    "t39_summer_camp": (39, (2, 2, 2), "", None, False, (7, 9), {
        "speed": "Yspe", "stamina": "Bsp", "power": "Rsta", "guts": "Ysp", "wit": "Bwit",
        "outing": "Ypow", "race": "Rpow"}),
    # Milestone 5 event screens (second recorded career); the event itself is checked in test_events.
    "t08_event_good_karma": (8, (0, 0, 0), "BBBBBRRB", Color.BLUE, False, (7, 9), {}),
    "t20_event_change_of_pace": (20, (1, 1, 0), "YYRRB", None, False, (8, 9), {
        "speed": "Rpow", "stamina": "Rspe", "power": "Bpow", "guts": "Bspe", "wit": "Ypow",
        "outing": "Ysta", "race": "Rgut", "rest": "Bspe"}),
}


class GoldenFixtures(unittest.TestCase):
    def test_golden_values(self):
        for name, (turn, levels, tree, wisdom, absorbed, (n_on, n_all), icon_map) in GOLDEN.items():
            with self.subTest(fixture=name):
                s = parse(name)
                self.assertIsNotNone(s)
                self.assertEqual(s.turn, turn)
                self.assertEqual(s.scenario_id, 5)
                lv = s.goddess_levels
                self.assertEqual((lv[Color.BLUE], lv[Color.RED], lv[Color.YELLOW]), levels)
                self.assertEqual(s.total_bursts, sum(levels))
                self.assertEqual("".join(LETTER[f.color] for f in s.tree), tree)
                self.assertEqual(s.wisdom_ready, wisdom is not None)
                self.assertEqual(s.wisdom_color, wisdom)
                self.assertEqual(s.absorbed_this_turn, absorbed)
                self.assertEqual((sum(c.enabled for c in s.commands), len(s.commands)), (n_on, n_all))
                self.assertEqual(icons(s), icon_map)

    def test_all_fixtures_covered(self):
        names = {p.stem for p in FIXTURES.glob("*.json") if not p.stem.endswith("_preview")}   # previews: test_events
        self.assertEqual(names - set(GOLDEN), {"noncareer_race_continue"})

    def test_non_career_packets_return_none(self):
        self.assertIsNone(parse("noncareer_race_continue"))      # chara_info without home_info
        self.assertIsNone(parse_response({"data": {"choice_reward_array": []}}, no_master()))
        self.assertIsNone(parse_response({"data": {"race_start_info": {}, "race_scenario": "x"}}, no_master()))
        self.assertIsNone(parse_response({"response_code": 1, "data": None}, no_master()))

    def test_crystals_and_bonuses(self):
        s = parse("t27_wisdom_ready_tie")
        got = [(LETTER[c.color], TYPE3[c.type], c.bonus) for c in s.crystals]
        # nodes 9-12 crystals (same colour +2), 13-14 merged (mixed +3); colour = left child
        self.assertEqual(got, [("B", "gut", 2), ("Y", "sp", 2), ("R", "pow", 2), ("Y", "sta", 2),
                               ("B", "gut", 3), ("R", "pow", 3)])
        self.assertEqual(s.sp_bonus_on_board, 2 + 2)   # two Yellow SP fragments (slots 3-4) + their +2 crystal

    def test_gains_include_scenario_bonus(self):
        s = parse("t17_x2_outing_rest")
        speed = next(c for c in s.commands if c.id == "speed")
        # home_info 16 speed / 4 power / 8 SP / -19 energy, plus venus_data_set +1 speed / +1 SP
        self.assertEqual(speed.gains, {"speed": 17, "power": 4})
        self.assertEqual((speed.sp, speed.energy, speed.fail_rate), (9, -19, 0.10))

    def test_kinds_and_flags(self):
        s = parse("t17_x2_outing_rest")
        kinds = {c.id: c.kind for c in s.commands}
        self.assertEqual(kinds, {"speed": "train", "stamina": "train", "power": "train", "guts": "train",
                                 "wit": "train", "outing": "outing", "outing:goddess": "outing",
                                 "race": "race", "rest": "rest", "infirmary": "infirmary"})
        self.assertFalse(next(c for c in s.commands if c.id == "infirmary").enabled)
        race = next(c for c in parse("t25_objective_race").commands if c.kind == "race")
        self.assertTrue(race.objective and race.enabled)
        summer = {c.id for c in parse("t39_summer_camp").commands if c.enabled}
        self.assertNotIn("rest", summer)

    def test_goddess_outing_needs_unlock(self):
        data = load("t17_x2_outing_rest")
        unlocked = {c.id for c in parse_response(data, no_master()).commands}
        self.assertIn("outing:goddess", unlocked)
        for e in data["data"]["chara_info"]["evaluation_info_array"]:      # before the unlock
            e["is_outing"] = 0
            for g in e.get("group_outing_info_array") or ():
                g["is_outing"] = 0
        locked = [c.id for c in parse_response(data, no_master()).commands if c.kind == "outing"]
        self.assertEqual(locked, ["outing"])

    def test_goddess_outing_progress(self):
        data = load("t17_x2_outing_rest")
        s = parse_response(data, no_master())
        self.assertEqual((s.goddess_outings_done, s.goddess_outing_pick), (1, Color.RED))  # Yellow done, Red next
        for e in data["data"]["chara_info"]["evaluation_info_array"]:          # all five done
            if e.get("group_outing_info_array"):
                e["story_step"] = 2
                for g in e["group_outing_info_array"]:
                    g["story_step"] = 1
        s = parse_response(data, no_master())
        self.assertEqual(s.goddess_outings_done, 5)
        self.assertEqual([c.id for c in s.commands if c.kind == "outing"], ["outing"])

    def test_supports_without_master(self):
        s = parse("t16_event_pending")
        partners = [(c.id, [x.card_id for x in c.supports]) for c in s.commands if c.kind == "train"]
        self.assertTrue(all(len(p) <= 6 for _, p in partners))
        ids = {x.card_id for c in s.commands for x in c.supports}
        self.assertTrue(ids <= {30134, 30010, 30137, 30101, 30019, 30130}, ids)   # NPCs (101+) left out

    def test_advice_runs_on_every_fixture(self):
        cfg = load_config()
        for name in GOLDEN:
            with self.subTest(fixture=name):
                adv = advise(parse(name), cfg)
                self.assertTrue(adv.ranked)


@unittest.skipUnless(DEFAULT_PATH.is_file(), "master.mdb not installed")
class WithMasterMdb(unittest.TestCase):
    def setUp(self):
        self.m = Master(DEFAULT_PATH)
        self.assertTrue(self.m.available, self.m.error)

    def test_formulas_match_database(self):
        for sid, ct in self.m.spirits.items():
            self.assertEqual(spirit_formula(sid), ct, sid)
        for gid, eff in self.m.effects.items():
            self.assertEqual(effect_formula(gid), eff, gid)

    def test_card_types_friendship_and_ancestors(self):
        s = parse("t17_x2_outing_rest", self.m)
        by_card = {x.card_id: x for c in s.commands for x in c.supports}
        self.assertEqual(by_card[30137].card_type, "group")
        self.assertTrue(by_card[30137].is_ancestors and by_card[30137].is_friend)
        self.assertEqual(by_card[30134].card_type, "wit")
        self.assertFalse(any(x.is_friendship for x in by_card.values()))   # all bonds < 80 at turn 17

    def test_objective_next_turn(self):
        self.assertTrue(parse("t24_year_end", self.m).objective_race_next_turn)   # route race on turn 25
        self.assertFalse(parse("t19_mid_tree", self.m).objective_race_next_turn)
        race = next(c for c in parse("t25_objective_race", self.m).commands if c.kind == "race")
        self.assertIn("program 178", race.note)

    def test_fan_goal_is_not_an_objective_race(self):
        # Inari One's route: turn 24 is "3000 fans by this turn" (condition_type 3), not a race.
        inari = [705, 706, 707, 708, 709, 710, 711, 712, 713, 990000]
        turns = self.m.objective_turns(inari)
        self.assertNotIn(24, turns)
        self.assertEqual(sorted(turns), [12, 37, 48, 56, 60, 67, 68, 72, 78])


class Formulas(unittest.TestCase):
    def test_spirit_formula(self):
        self.assertEqual(spirit_formula(1), (Color.RED, FragType.SPD))
        self.assertEqual(spirit_formula(14), (Color.BLUE, FragType.SP))
        self.assertEqual(spirit_formula(19), (Color.YELLOW, FragType.POW))
        self.assertIsNone(spirit_formula(9041))
        self.assertIsNone(spirit_formula(7))

    def test_effect_formula(self):
        self.assertEqual(effect_formula(11), (FragType.SPD, 1))
        self.assertEqual(effect_formula(62), (FragType.SP, 2))
        self.assertEqual(effect_formula(45), (FragType.GUTS, 3))
        self.assertIsNone(effect_formula(0))

    def test_scrubber(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("make_fixture", Path(__file__).resolve().parent.parent / "tools" / "make_fixture.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        removed: set[str] = set()
        out = mod.scrub({"data_headers": {"viewer_id": 1, "sid": "x"},
                         "data": {"chara_info": {"turn": 3, "support_card_array": [{"owner_viewer_id": 9, "position": 6}]},
                                  "x": [{"trainer_name": "n", "device_name": "d", "steam_id": 1, "card_id": 2}]}},
                        removed)
        self.assertEqual(out, {"data": {"chara_info": {"turn": 3, "support_card_array": [{"position": 6}]},
                                        "x": [{"card_id": 2}]}})


if __name__ == "__main__":
    unittest.main()
