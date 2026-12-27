"""Milestone 6: race-entry ranking, race replay decoding and the continue rule."""
from __future__ import annotations

import base64
import copy
import gzip
import struct
import unittest
from pathlib import Path

from gm import racelist
from gm.io import load_config, load_state
from gm.racelist import RaceResult, continue_advice, finish_orders, race_result

ROOT = Path(__file__).resolve().parent.parent


def _has_master() -> bool:
    from gm.parse import default_master
    return default_master().available


def scenario(finish0: list[int], frames: int = 3) -> str:
    """A RaceSimulateData blob: header, `frames` frames, then one 31-byte result per runner
    starting with its 0-based finish order."""
    n = len(finish0)
    frame_size = 4 + n * 12
    raw = struct.pack("<i", 4) + struct.pack("<i", 100000002)
    raw += struct.pack("<fiiiiii", 30.0, n, 12, 31, 0, frames, frame_size)
    raw += b"\0" * (frames * frame_size)
    raw += struct.pack("<i", 0)
    for f in finish0:
        raw += struct.pack("<i", f) + b"\0" * 27
    return base64.b64encode(gzip.compress(raw)).decode()


class Decode(unittest.TestCase):
    def test_reconnect_uses_the_replays_own_start_list(self):
        from gm import runlog
        from tests.test_parse import load

        def start(program, frame):
            return dict(program_id=program, race_horse_data=[dict(frame_order=frame, single_mode_chara_id=4449)])

        nested = dict(race_scenario=scenario([1, 0]), race_start_info=start(2716, 2))
        body = dict(race_start_info=start(1027, 1), venus_data_set=nested)
        self.assertEqual(race_result(body), RaceResult(2716, 1, 2))
        packets = [runlog.Packet(1, "R", load("t19_mid_tree")), runlog.Packet(2, "R", {"data": body}),
                   runlog.Packet(3, "Q", {"current_turn": 19, "continue_type": 1})]
        cfg = load_config(ROOT / "config.yaml")

        def calls():
            return [x for x in runlog.race_decisions(packets, cfg) if isinstance(x, runlog.ContinueCall)]

        self.assertEqual(calls(), [])
        self.assertIsNone(race_result(dict(race_scenario=scenario([1, 0]),
                                           venus_data_set=dict(race_start_info=start(2716, 2)))))
        nested["race_scenario"] = scenario([0, 1])
        call, = calls()
        self.assertTrue(call.retry)
        nested["race_start_info"] = start(2716, 0)
        self.assertIsNone(race_result(body))
        del nested["race_start_info"]
        self.assertIsNone(race_result(body))

    def test_finish_orders(self):
        self.assertEqual(finish_orders(scenario([2, 0, 1])), [3, 1, 2])

    def test_trainee_is_the_career_runner(self):
        body = {"race_scenario": scenario([1, 0, 2]), "race_start_info": {"program_id": 81, "race_horse_data": [
            {"frame_order": 1, "single_mode_chara_id": 0, "trained_chara_id": 0},
            {"frame_order": 2, "single_mode_chara_id": 0, "trained_chara_id": 55},
            {"frame_order": 3, "single_mode_chara_id": 3944, "trained_chara_id": 0}]}}
        self.assertEqual(race_result(body), RaceResult(81, 3, 3))
        body["venus_data_set"] = {"race_scenario": body.pop("race_scenario"),
                                  "race_start_info": body.pop("race_start_info")}
        self.assertEqual(race_result(body).finish, 3)                   # year-end races: inside venus_data_set
        self.assertIsNone(race_result({"race_start_info": {}}))


class Continues(unittest.TestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(load_config(ROOT / "config.yaml"))
        self.s = load_state(ROOT / "examples" / "turn_classic_june.json")
        self.s.continues_left, self.s.objective_places = 3, {}

    def advice(self, turn, program, finish=2, **kw):
        self.s.turn, self.s.continues_left = turn, 3
        for k, v in kw.items():
            setattr(self.s, k, v)
        return continue_advice(self.s, RaceResult(program, finish, 18), self.cfg)

    def test_won_needs_nothing(self):
        self.assertIsNone(self.advice(30, 23, finish=1))

    def test_no_continues_left(self):
        self.assertFalse(self.advice(78, 2855, continues_left=0)[0])

    @unittest.skipUnless(_has_master(), "needs master.mdb (scenario vs career races)")
    def test_scenario_races(self):
        self.assertTrue(self.advice(78, 2855, continues_left=1)[0])           # the final: always
        self.assertTrue(self.advice(48, 2715)[0])                             # year-end: clock to spare
        self.assertFalse(self.advice(48, 2715, continues_left=1)[0])          # keep the last for the final

    @unittest.skipUnless(_has_master(), "needs master.mdb (scenario vs career races)")
    def test_ordinary_race_keeps_the_clock(self):
        r = self.advice(51, 23)
        self.assertFalse(r[0])
        self.assertIn("Tokyo Shimbun Hai", r[1])
        self.assertFalse(self.advice(24, 1107)[0])                            # a career G1 on the year-end turn

    def test_objective_place(self):
        self.s.objective_turns = [56]
        self.assertTrue(self.advice(56, 4, finish=4, objective_places={56: (4, 3)})[0])
        self.assertFalse(self.advice(56, 4, finish=3, objective_places={56: (4, 3)})[0])


@unittest.skipUnless(_has_master(), "needs master.mdb (race list)")
class Entry(unittest.TestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(load_config(ROOT / "config.yaml"))
        self.s = load_state(ROOT / "examples" / "turn_classic_june.json")
        self.s.turn, self.s.objective_turns, self.s.card_id = 57, [], 0
        self.s.fans = 50000
        self.s.aptitudes = {"short": 7, "mile": 7, "middle": 7, "long": 7, "turf": 7, "dirt": 7}

    def test_g1_beats_g3(self):
        self.s.races_on_offer = frozenset({73, 23})                         # Yasuda Kinen G1, Tokyo Shimbun Hai G3
        self.assertEqual([r.program for r in racelist.rank_races(self.s, self.cfg)], [73, 23])

    def test_junior_fans_unlock_december_g1(self):
        from gm.evaluate import goal_objective_value
        self.s.turn, self.s.fans = 22, 700
        self.s.run_goals = [dict(kind="results", grade=100, place=5, count=1, since=12, turn=23)]
        self.s.races_on_offer = frozenset({635})  # Tokyo Sports Hai, 350 required
        self.assertGreater(goal_objective_value(self.s, self.cfg)[0], 400)
        self.s.turn = 23
        self.s.races_on_offer = frozenset({623})  # Hanshin Juvenile Fillies, 1,000 required
        self.assertEqual(racelist.rank_races(self.s, self.cfg), [])
        self.s.fans = 1000
        self.assertEqual(racelist.rank_races(self.s, self.cfg)[0].program, 623)

    def test_packet_deck_fan_bonus_is_separate_from_race_bonus(self):
        import json
        from gm.parse import default_master, parse_response
        raw = json.loads((ROOT / "tests/fixtures/t19_mid_tree.json").read_text(encoding="utf-8"))
        state = parse_response(raw, default_master())
        self.assertEqual(state.race_bonus, 30)
        self.assertEqual(state.fan_bonus, 55)  # 10 + 20 + 0 + 0 + 10 + 15
        self.assertEqual(state.projected_fans(2900), 4495)

    def test_bad_aptitude_sinks_a_race(self):
        self.s.races_on_offer = frozenset({73, 23})
        self.s.aptitudes = {**self.s.aptitudes, "mile": 4}                  # D at the mile
        ranked = racelist.rank_races(self.s, self.cfg)
        self.assertLess(ranked[0].fit, 0.5)
        self.s.aptitudes["mile"] = 7
        self.assertGreater(racelist.rank_races(self.s, self.cfg)[0].value, ranked[0].value)

    def test_nothing_on_objective_turns(self):
        self.s.races_on_offer, self.s.objective_turns = frozenset({73}), [57]
        self.assertEqual(racelist.rank_races(self.s, self.cfg), [])


@unittest.skipUnless(_has_master(), "needs master.mdb (race grades)")
class Maiden(unittest.TestCase):
    """The race list keeps maiden races after the debut is won; only a trainee with no win can
    enter them (captures: debut won on 12, six maiden races still listed on 20)."""

    def offer(self, rank):
        import json
        from gm.parse import default_master, parse_response
        raw = json.loads((ROOT / "tests" / "fixtures" / "t19_mid_tree.json").read_text(encoding="utf-8"))
        raw["data"]["race_condition_array"] = [{"program_id": p} for p in (330, 331, 633, 649)]   # 2 maiden, G3, OP
        raw["data"]["race_history"] = [{"turn": 12, "program_id": 846, "result_rank": rank}]      # the debut
        return parse_response(raw, default_master()).races_on_offer

    def test_no_maiden_races_after_a_win(self):
        self.assertEqual(self.offer(1), {633, 649})

    def test_maiden_races_after_a_lost_debut(self):
        self.assertEqual(self.offer(3), {330, 331, 633, 649})

    def test_race_log_remembers_the_win(self):
        """Most turn packets carry no race_history: the live race log keeps the win."""
        import json
        from gm.parse import default_master, parse_response
        from gm.races import RaceLog
        raw = json.loads((ROOT / "tests" / "fixtures" / "t19_mid_tree.json").read_text(encoding="utf-8"))
        raw["data"]["race_condition_array"] = [{"program_id": p} for p in (330, 331, 633, 649)]
        raw["data"].pop("race_history", None)
        log = RaceLog()
        log.feed({"data": {"chara_info": {"turn": 12}, "race_reward_info": {"result_rank": 1}}})   # the debut's end
        log.feed(raw)
        state = log.apply(parse_response(raw, default_master()))
        self.assertEqual(state.races_on_offer, {633, 649})
        fresh = RaceLog()
        fresh.feed({"data": {"chara_info": {"turn": 12}, "race_reward_info": {"result_rank": 4}}})  # lost
        self.assertEqual(fresh.apply(parse_response(raw, default_master())).races_on_offer, {330, 331, 633, 649})
        log.feed({"data": {"chara_info": {"turn": 1}}})                                           # a new run
        self.assertFalse(log.won)


if __name__ == "__main__":
    unittest.main()
