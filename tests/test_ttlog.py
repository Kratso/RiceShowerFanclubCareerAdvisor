"""gm.ttlog: Team Trials sessions from captured packets (no opponent identities kept)."""
from __future__ import annotations

import json
import unittest

from gm import ttlog
from gm.runlog import Packet


def line(raw_id, num, base, opp_rate=1.8, sup_rate=0.28):
    return {"raw_score_id": raw_id, "num": num, "score": round(base * (1 + opp_rate + sup_rate)),
            "bonus_array": [{"score_bonus_id": 2, "bonus_score": round(base * opp_rate)},
                            {"score_bonus_id": 8, "bonus_score": round(base * sup_rate)}]}


def session_packets(self_eval=348000, opp_eval=352000, opp_rate=1.8):
    offered = {"opponent_info_array": [
        {"strength": 1, "evaluation_point": opp_eval, "opponent_viewer_id": 111, "user_info": {"name": "X"}},
        {"strength": 2, "evaluation_point": self_eval + 1000, "opponent_viewer_id": 222},
        {"strength": 3, "evaluation_point": self_eval - 4000, "opponent_viewer_id": 333}]}
    picked = {"opponent_info_copy": {"strength": 1, "evaluation_point": opp_eval, "user_info": {"name": "X"}}}
    horse = {"frame_order": 3, "team_id": 1, "card_id": 101001, "running_style": 2, "final_grade": 28,
             "speed": 1200, "stamina": 600, "pow": 1000, "guts": 600, "wiz": 900, "skill_array": []}
    result = {"race_start_params_array": [{"self_evaluate": self_eval, "opponent_evaluate": opp_eval,
                                           "race_horse_data_array": [horse, {"frame_order": 1, "team_id": 2}]}],
              "race_result_array": [{"distance_type": 2, "win_type": 1, "team_total_score": 200000,
                                     "chara_result_array": [
                                         {"frame_order": 3, "team_id": 1, "finish_order": 1,
                                          "score_array": [line(56, 4, 4800, opp_rate), line(57, 8, 4000, opp_rate),
                                                          line(60, 1, 10000, opp_rate)]},
                                         {"frame_order": 1, "team_id": 2, "finish_order": 2, "score_array": []}]}]}
    return [Packet(1, "R", {"data": offered}), Packet(2, "R", {"data": picked}), Packet(3, "R", {"data": result})]


class Sessions(unittest.TestCase):
    def test_one_session(self):
        (s,) = ttlog.sessions(session_packets())
        self.assertEqual((s.self_eval, s.opp_eval, s.opp_strength, s.wins), (348000, 352000, 1, 1))
        self.assertEqual(s.offered, [(1, 352000), (2, 349000), (3, 344000)])
        self.assertAlmostEqual(s.opp_bonus, 1.8, places=3)
        self.assertAlmostEqual(s.support_bonus, 0.28, places=3)
        (r,) = s.runners                                   # ours only
        self.assertEqual((r.distance, r.gold, r.white, r.finish), ("mile", 4, 8, 1))
        self.assertEqual((r.skill_base, r.base), (8800, 18800))
        self.assertIsNone(r.rating)                        # no master given

    def test_no_opponent_identity_kept(self):
        (s,) = ttlog.sessions(session_packets())
        text = json.dumps(s.to_json())
        self.assertNotIn("viewer", text)
        self.assertNotIn('"X"', text)

    def test_summary_fits_the_bonus(self):
        ss = ttlog.sessions(session_packets(opp_eval=352000, opp_rate=1.79)
                            + session_packets(opp_eval=355000, opp_rate=1.83))
        sm = ttlog.summary(ss)
        self.assertEqual(sm["sessions"], 2)
        self.assertAlmostEqual(sm["bonus_per_1000_opp_eval"], 0.04 / 3, places=3)
        self.assertEqual(sm["offered_gap"][2]["mean"], 1000)
        self.assertIsNone(sm["score_per_1000_self_eval"])  # one team evaluation only

    def test_fit_needs_two_points(self):
        self.assertIsNone(ttlog.fit([1, 1], [2, 3]))
        self.assertEqual(ttlog.fit([0, 1], [1, 3]), (1.0, 2.0))


if __name__ == "__main__":
    unittest.main()
