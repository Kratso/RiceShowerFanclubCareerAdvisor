"""gm.activation: the TT activation model, and the replay skill-event decoder."""
from __future__ import annotations

import base64
import gzip
import struct
import unittest

from gm import activation as A
from gm.master import no_master
from gm.racelist import skill_events


def fake_master():
    m = no_master()
    m.skill_trigger = {
        1: ("", "distance_type==2&running_style==2", False),        # passive: Mile + Pace Chaser
        2: ("", "phase_random==2&order_rate<=50", True),             # positional, Wit roll
        3: ("", "track_id==10005@track_id==10008", True),            # two racecourses
        4: ("", "is_overtake==1", True),                             # strict trigger
    }
    m.skill_group = {1: (10, 1), 2: (11, 2), 3: (12, 1), 4: (13, 1)}
    return m


def replay(events):
    """A minimal race_scenario: header, no frames, no horse results, then the events."""
    body = struct.pack("<i", 0)                                  # header size 0
    body += struct.pack("<fiiiiii", 0.0, 0, 0, 0, 0, 0, 0)       # dmax, horses, hf, hr, pad1, frames, frame size
    body += struct.pack("<i", 0) + struct.pack("<i", 0)          # pad2, pad3
    body += struct.pack("<i", len(events))
    for typ, params in events:
        ev = struct.pack("<fbb", 1.5, typ, len(params)) + struct.pack(f"<{len(params)}i", *params)
        body += struct.pack("<h", len(ev)) + ev
    return base64.b64encode(gzip.compress(body)).decode()


class TestActivation(unittest.TestCase):
    def setUp(self):
        self.m = fake_master()

    def test_skill_events(self):
        raw = replay([(0, [1, 56, 1200]), (3, [0, 200012]), (3, [4, 201352]), (5, [2])])
        self.assertEqual(skill_events(raw), {(0, 200012), (4, 201352)})

    def test_parse_and_fixed(self):
        self.assertEqual(A.parse("a==1&b>=2@c==3"), ((("a", "==", 1), ("b", ">=", 2)), (("c", "==", 3),)))
        mile_pace = {"distance_type": 2, "running_style": 2, "track_id": 10005}
        self.assertTrue(A.eligible(1, mile_pace, self.m))
        self.assertFalse(A.eligible(1, {**mile_pace, "running_style": 3}, self.m))
        self.assertTrue(A.eligible(3, mile_pace, self.m))
        self.assertFalse(A.eligible(3, {**mile_pace, "track_id": 10001}, self.m))

    def test_wit_roll(self):
        self.assertAlmostEqual(A.wit_roll(900), 0.9)
        self.assertEqual(A.wit_roll(50), 0.2)
        self.assertEqual(A.wit_roll(0), 0.2)

    def test_prior_orders_triggers(self):
        self.assertGreater(A.prior(1, self.m), A.prior(2, self.m))
        self.assertGreater(A.prior(2, self.m), A.prior(4, self.m))

    def test_course_share_and_points(self):
        pool = [{"distance_type": 2, "ground_type": 1, "track_id": t} for t in (10005, 10008, 10001, 10002)]
        mod = A.Model({"pool": {"mile": pool}, "skills": {}}, self.m)
        self.assertEqual(mod.course_share(3, "mile", "senko"), 0.5)
        self.assertEqual(mod.course_share(1, "mile", "senko"), 1.0)
        self.assertEqual(mod.course_share(1, "mile", "sashi"), 0.0)
        # passive: no Wit roll; gold earns 1,200 a time
        self.assertAlmostEqual(mod.rate(1, "mile", "senko", 100), A.ALWAYS)
        self.assertAlmostEqual(mod.expected_points(2, "mile", "senko", 900), mod.trigger_rate(2) * 0.9 * 1200)

    def test_observations_pull_the_rate(self):
        pool = {"mile": [{"distance_type": 2, "ground_type": 1, "track_id": 10005}]}
        never = A.Model({"pool": pool, "skills": {"2": [0, 40.0, 40]}}, self.m)
        always = A.Model({"pool": pool, "skills": {"2": [40, 40.0, 40]}}, self.m)
        self.assertLess(never.trigger_rate(2), 0.1)
        self.assertGreater(always.trigger_rate(2), 0.9)

    def test_rates_override(self):
        r = A.rates({"skills": {"tt": {"opp_bonus": 1.0, "support_bonus": 0.0, "points_per_rating": 2}}})
        self.assertEqual(r["per_base_point"], 2.0)
        self.assertEqual(r["points_per_rating"], 2.0)
        self.assertEqual(r["source"], "config")


if __name__ == "__main__":
    unittest.main()
