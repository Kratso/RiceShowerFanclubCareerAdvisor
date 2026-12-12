"""gm.rating live parts (tier replacement, rating steps, grade bands), the final phase after the
GM race (gm.races) and the panel's rating / final blocks (gm.serialize)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from gm import rating
from gm.master import SkillMeta, no_master
from gm.races import ENDING_SP_ALL, ENDING_SP_LEFT, RaceLog
from gm.state import RunState

WHITE, GOLD, CIRCLE, DOUBLE, PLAIN, UNIQUE = 200012, 200011, 200022, 200021, 200032, 100011


def fake_master():
    m = no_master()
    m.skill_grade = {WHITE: 174, GOLD: 435, CIRCLE: 129, DOUBLE: 174, PLAIN: 217, UNIQUE: 0}
    m.skill_group = {WHITE: (20001, 1), GOLD: (20001, 2), CIRCLE: (20002, 1), DOUBLE: (20002, 1),
                     PLAIN: (20003, 1), UNIQUE: (10001, 3)}
    meta = {WHITE: (20001, 1, 1), GOLD: (20001, 2, 2), CIRCLE: (20002, 1, 1), DOUBLE: (20002, 1, 2),
            PLAIN: (20003, 1, 1), UNIQUE: (10001, 3, 1)}
    m.skill_meta = {s: SkillMeta(s, g, r, rate, frozenset(), 1, "", ()) for s, (g, r, rate) in meta.items()}
    m.skill_groups = {}
    for s, (g, _r, _rate) in meta.items():
        m.skill_groups.setdefault(g, []).append(s)
    for ids in m.skill_groups.values():
        ids.sort(key=lambda s: m.skill_meta[s].group_rate)
    m.rank_bands = [(1, 0, 299), (2, 300, 599), (3, 600, 899), (4, 900, 1199)]
    return m


def state(skills=(), levels=None):
    st = RunState(turn=78, stats={"speed": 0, "stamina": 0, "power": 0, "guts": 0, "wit": 0}, energy=50)
    st.learned_skills = frozenset(skills)
    st.skill_levels = levels or {}
    return st


class Tiers(unittest.TestCase):
    def setUp(self):
        self.m = fake_master()

    def test_gold_and_double_replace_their_lower_tier(self):
        held = {WHITE: 1, CIRCLE: 1, UNIQUE: 3}
        after = rating.with_purchase(held, [GOLD, DOUBLE], self.m)
        self.assertEqual(after, {GOLD: 1, DOUBLE: 1, UNIQUE: 3})
        self.assertEqual(rating.with_purchase({}, [WHITE, GOLD], self.m), {GOLD: 1})   # bought together

    def test_purchase_gain_counts_only_the_step(self):
        st = state([WHITE])
        self.assertEqual(rating.purchase_gain([GOLD], st, self.m), 435 - 174)
        self.assertEqual(rating.purchase_gain([PLAIN], st, self.m), 217)

    def test_option_steps_telescope(self):
        st = state([CIRCLE])
        opts = [SimpleNamespace(id=s) for s in (WHITE, GOLD, DOUBLE, PLAIN)]
        v = rating.option_values(opts, st, self.m)
        self.assertEqual(v[WHITE], 174)
        self.assertEqual(v[GOLD], 435 - 174)                  # over the white bought with it
        self.assertEqual(v[DOUBLE], 174 - 129)                # over the held ○
        self.assertEqual(v[WHITE] + v[GOLD], rating.purchase_gain([WHITE, GOLD], st, self.m))

    def test_unique_level_counts(self):
        b = rating.breakdown(rating.chara_of(state([UNIQUE], {UNIQUE: 4})), self.m)
        self.assertEqual(b["parts"]["unique"], 4 * rating.UNIQUE_PER_LEVEL)

    def test_ending_stat_gains_halve_past_1200(self):
        self.assertEqual(rating.gain_to(1000, 69, 1600), 1069)
        self.assertEqual(rating.gain_to(1190, 70, 1600), 1200 + 30)          # 10 full, 60 at half
        self.assertEqual(rating.gain_to(1580, 69, 1600), 1600)               # the cap
        st = state()
        st.stats["speed"], st.ending_stats_left = 1300, 36
        self.assertEqual(rating.ending_stats(st)["speed"], 1318)

    def test_band(self):
        b = rating.band(650, self.m)
        self.assertEqual((b["rank"], b["grade"], b["lo"], b["next_grade"], b["to_next"]), (3, "F", 600, "F+", 250))
        self.assertIsNone(rating.band(1000, self.m)["next_grade"])
        self.assertEqual(rating.stat_slope(120), rating.SLOPES[2])


def packet(turn, sp=0, reward=False, event=0):
    d = {"chara_info": {"turn": turn, "skill_point": sp}}
    if reward:
        d["race_reward_info"] = {"result_rank": 1}
    if event:
        d["unchecked_event_array"] = [{"event_id": event}]
    return {"data": d}


class FinalPhase(unittest.TestCase):
    def feed(self, log, p, turn=78):
        log.feed(p)
        st = RunState(turn=turn, stats={}, energy=0)
        return log.apply(st)

    def test_starts_with_the_gm_race_result(self):
        log = RaceLog()
        self.assertFalse(self.feed(log, packet(78)).final_phase)                 # before the race
        st = self.feed(log, packet(78, reward=True))
        self.assertTrue(st.final_phase)
        self.assertEqual(st.ending_sp_left, ENDING_SP_ALL)                       # no ending event yet
        self.assertEqual(self.feed(log, packet(78, event=205025)).ending_sp_left, ENDING_SP_ALL)
        st = self.feed(log, packet(78, event=205026))
        self.assertEqual((st.ending_sp_left, st.ending_stats_left), (ENDING_SP_LEFT[205026], 36))
        self.assertEqual(self.feed(log, packet(78)).ending_sp_left, 0)           # every event done: the shop

    def test_year_end_race_and_new_run(self):
        log = RaceLog()
        self.assertFalse(self.feed(log, packet(72, reward=True), 72).final_phase)
        self.feed(log, packet(78, reward=True))
        self.assertFalse(self.feed(log, packet(1), 1).final_phase)              # the next career
        self.assertFalse(log.final)


class Serialize(unittest.TestCase):
    def test_final_block_lists(self):
        from unittest import mock
        from gm import serialize
        from gm.skills import SkillAdvice, SkillOption
        m = fake_master()
        st = state([WHITE])
        st.final_phase, st.skill_pts, st.ending_sp_left = True, 200, 100
        gold = SkillOption(GOLD, "Gold", 150, 0, 2.0, rating=261)
        plain = SkillOption(PLAIN, "Plain", 120, 0, 1.0, rating=217)
        k = SkillAdvice(200, 300, [gold], [], "", [], [gold, plain][:1], [gold, plain])
        adv = SimpleNamespace(skills=k, stats=None)
        with mock.patch.object(serialize, "_master", return_value=m):
            f = serialize.final_dict(st, adv)
            self.assertIsNone(serialize.final_dict(state(), adv))               # not in the final phase
        self.assertEqual((f["sp"], f["sp_coming"], f["sp_total"]), (200, 100, 300))
        self.assertEqual(f["now"]["score"], 174)
        self.assertEqual(f["activity"]["score"], 435)                          # the gold replaces the white
        self.assertEqual(f["activity"]["skills"][0]["rating"], 261)
        b = f["activity"]["boundary"]                                          # 435 -> 600 needs 165: Plain (+217)
        self.assertEqual((b["name"], b["grade"], b["fits"]), ("Plain", "F", True))


if __name__ == "__main__":
    unittest.main()
