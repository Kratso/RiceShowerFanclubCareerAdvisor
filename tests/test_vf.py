"""Victoria Frontier's stream rules: no Junior holds, the end-of-Junior pace check, Ramonu's shop."""
from __future__ import annotations

import copy
import unittest
from pathlib import Path

from gm.evaluate import advise, junior_check, ramonu_reminder
from gm.io import load_config, load_state
from gm.master import RAMONU_WIT
from gm.mechanics import Color, Fragment, FragType
from gm.state import SupportOnFacility as S

ROOT = Path(__file__).resolve().parent.parent


def _has_master() -> bool:
    from gm.parse import default_master
    return default_master().available


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(load_config(ROOT / "config.yaml"))
        self.s = load_state(ROOT / "examples" / "turn_classic_june.json")


class JuniorHolds(Base):
    def test_no_blue_hold_in_junior(self):
        s = self.s
        s.turn, s.tree, s.wisdom_ready = 15, [Fragment(Color.BLUE, FragType.SPD)] * 8, True
        for c in s.commands:
            c.supports = c.supports[:1]                  # 1 head: Blue would normally wait
        self.assertIsNone(advise(s, self.cfg).ranked[0].hold or None)
        self.cfg["pacing"]["junior_holds"] = True
        s.turn = 15
        self.assertTrue(advise(s, dict(self.cfg, stable_wisdom=False)).ranked[0].hold)
        # Allowing waits gives them value, even when the new Blue rewards outweigh it.
        self.assertTrue(any(r.hold and r.breakdown["wait"] > 0 for r in advise(s, self.cfg).ranked))


class JuniorCheck(Base):
    def test_on_pace_and_behind(self):
        s = self.s
        s.turn, s.bursts_done = 24, 3
        s.tree = [Fragment(Color.RED, FragType.SPD)] * 4
        self.assertIn("on VF's pace", junior_check(s, self.cfg))
        s.tree = s.tree[:2]
        self.assertIn("restarts", junior_check(s, self.cfg))
        s.turn = 30
        self.assertIsNone(junior_check(s, self.cfg))


@unittest.skipUnless(_has_master(), "needs master.mdb (speed skills)")
class Ramonu(Base):
    def setUp(self):
        super().setUp()
        from gm.master import ANY_SKILL
        from gm.parse import default_master
        m = default_master()
        self.sid = next(sid for sid in sorted(m.velocity_skills)
                        if m.skill_tags.get(sid, ANY_SKILL) == ANY_SKILL and sid < 300000 and sid not in m.course_part_skills)
        s = self.s
        s.velocity_skills, s.speed_skill_hints = 1, {self.sid: 4}
        speed = next(c for c in s.commands if c.id == "speed")
        speed.supports = [S(RAMONU_WIT, card_type="wit"), S(2, card_type="speed"), S(3, card_type="speed"), S(4)]

    def test_reminds_on_four_heads(self):
        r = ramonu_reminder(self.s, self.cfg)
        self.assertIn("speed (4 heads", r)
        self.assertIn("1/5", r)

    def test_quiet_when_enough_skills_low_hints_or_few_heads(self):
        self.s.velocity_skills = 5
        self.assertIsNone(ramonu_reminder(self.s, self.cfg))
        self.s.velocity_skills, self.s.speed_skill_hints = 1, {self.sid: 3}
        self.assertIsNone(ramonu_reminder(self.s, self.cfg))
        self.s.speed_skill_hints = {self.sid: 5}
        next(c for c in self.s.commands if c.id == "speed").supports.pop()
        self.assertIsNone(ramonu_reminder(self.s, self.cfg))

    def test_rainbow_ramonu_on_three(self):
        speed = next(c for c in self.s.commands if c.id == "speed")
        speed.supports.pop()
        speed.supports[0].is_friendship = True
        self.assertIn("rainbow", ramonu_reminder(self.s, self.cfg))


if __name__ == "__main__":
    unittest.main()
