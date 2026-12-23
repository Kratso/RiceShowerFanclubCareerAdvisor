"""Milestone 7: skill prices, the end-of-run plan, evolutions and their conditions."""
from __future__ import annotations

import copy
import unittest
from pathlib import Path

from gm import skills
from gm.io import load_config, load_state

ROOT = Path(__file__).resolve().parent.parent


def _master():
    from gm.parse import default_master
    return default_master()


HAS = _master().available and bool(_master().skill_meta)


@unittest.skipUnless(HAS, "needs master.mdb (skill_data, skill upgrades)")
class Skills(unittest.TestCase):
    def setUp(self):
        self.m = _master()
        self.cfg = copy.deepcopy(load_config(ROOT / "config.yaml"))
        self.cfg["goal"] = {"type": "cm", "distance": "mile", "style": "senko"}
        s = load_state(ROOT / "examples" / "turn_classic_june.json")
        s.card_id, s.talent_level, s.learned_skills, s.conditions = 101001, 5, frozenset(), frozenset()
        s.skill_upgrades, s.velocity_skills, s.turn = (), None, 50
        self.s = s
        self.id = {v: k for k, v in self.m.skill_names.items()}

    def tip(self, name, level):
        meta = self.m.skill_meta[self.id[name]]
        self.s.skill_tips[(meta.group, meta.rarity)] = level

    def test_price_floors_per_skill(self):
        self.s.skill_tips = {}
        self.tip("Pace Chaser Corners ○", 4)                  # 130 x 0.65 = 84.5
        self.tip("On the Attack", 3)                          # 180 x 0.7 = 126
        self.assertEqual(skills.price(self.id["Pace Chaser Corners ○"], self.s), 84)
        self.assertEqual(skills.price(self.id["On the Attack"], self.s), 126)
        self.s.conditions = frozenset({skills.FAST_LEARNER})
        self.assertEqual(skills.price(self.id["On the Attack"], self.s), 108)

    def test_pvp_guide_tiers(self):
        from unittest import mock
        from gm.targets import Goal
        goal = Goal("cm", "middle", "senko", "turf", "test", event="cm-23")
        with mock.patch.object(skills, "_goal", return_value=goal):
            t0 = skills.pvp_fit(self.id["Triple 7s"], self.s, self.cfg)          # T0 for pace
            t1 = skills.pvp_fit(self.id["Nimble Navigator"], self.s, self.cfg)   # T1 for everyone
            uma = skills.pvp_fit(next(k for k, v in self.m.skill_names.items() if v == "U=ma2" and k >= 900000),
                                 self.s, self.cfg)                                # the inherited copy of a listed unique
            out = skills.pvp_fit(self.id["Pace Chaser Corners ○"], self.s, self.cfg)
        self.assertTrue(t0[2] and t1[2] and uma[2])
        self.assertGreater(t0[0], t1[0])
        self.assertFalse(out[2])
        self.assertLess(out[0], 1.0)
        with mock.patch.object(skills, "_goal", return_value=Goal("cm", "middle", "senko", "turf", "test")):
            self.assertIsNone(skills.pvp_fit(self.id["Triple 7s"], self.s, self.cfg))   # no event: no guide

    def test_ramonu_counts_every_speed_skill(self):
        vel = self.m.velocity_skills
        for n in ("Festive Miracle", "High Speed", "Divine Speed", "Medium Straightaways ○"):   # target or current speed
            self.assertIn(self.id[n], vel, n)
        for n in ("Intimidate", "Corner Adept ×"):            # debuffs on rivals, × skills
            self.assertNotIn(self.id[n], vel, n)

    def test_sp_spent_counts_toward_the_budget(self):
        from gm.targets import build_model
        self.s.skill_tips = {}
        self.tip("On the Attack", 3)                          # 126 SP
        unique = next(s for s, meta in self.m.skill_meta.items() if meta.rarity >= 3)
        self.s.learned_skills = frozenset({self.id["On the Attack"], unique})   # the unique came free
        self.assertEqual(skills.sp_spent(self.s), 126)
        mdl = build_model(self.s, self.cfg)
        self.assertEqual(mdl.sp_spent, 126)
        self.assertEqual(mdl.sp_target_left, mdl.targets.sp - 126)

    def test_gold_comes_with_its_white(self):
        self.s.skill_tips = {}
        self.tip("In Body and Mind", 1)                       # gold hinted, its white (Homestretch Haste) not
        opts = {o.name: o for o in skills.options(self.s, self.cfg)}
        self.assertIn("Homestretch Haste", opts)
        self.assertEqual(opts["In Body and Mind"].needs, [self.id["Homestretch Haste"]])
        plan = {o.name for o in skills.plan(self.s, self.cfg, 10_000)}
        self.assertTrue({"In Body and Mind", "Homestretch Haste"} <= plan)
        gold = opts["In Body and Mind"]
        self.assertEqual(gold.total, gold.price + opts["Homestretch Haste"].price)   # what it really costs
        cheap = {o.name for o in skills.plan(self.s, self.cfg, opts["Homestretch Haste"].price)}
        self.assertNotIn("In Body and Mind", cheap)           # the gold alone is never bought

    def test_buy_now_brings_the_white(self):
        self.s.skill_tips, self.s.skill_pts, self.s.turn, self.s.velocity_skills = {}, 2000, 70, 0
        now = [o.name for o in skills.advise(self.s, self.cfg).buy_now]
        self.assertIn("Mile Maven", now)                      # the trainee's own gold, with its white first
        self.assertLess(now.index("Productive Plan"), now.index("Mile Maven"))

    def test_lists_keep_the_game_order(self):
        from gm.serialize import skills_dict
        self.s.skill_tips, self.s.turn = {}, 78
        for n in ("Right-Handed ○", "Pace Chaser Corners ○", "On the Attack", "Corner Adept ○"):
            self.tip(n, 4)
        self.s.skill_pts = 2000
        adv = skills.advise(self.s, self.cfg)
        before = skills_dict(adv)
        for lst in (adv.end_plan, adv.rating_plan, adv.buy_now):
            lst.reverse()                                     # values changed: the shown order must not
        after = skills_dict(adv)
        for key in ("plan", "rating_plan", "now"):
            ids = [o["id"] for o in before[key]]
            self.assertGreater(len(ids), 2, key)
            self.assertEqual(ids, sorted(ids, key=lambda s: self.m.skill_meta[s].order), key)
            self.assertEqual(ids, [o["id"] for o in after[key]], key)

    def test_parent_list_buys_the_preset_sparks(self):
        self.s.skill_tips, self.s.turn = {}, 78
        names = ("Pace Chaser Corners ○", "On the Attack", "Corner Adept ○", "Right-Handed ○")
        for n in names:
            self.tip(n, 4)
        spark = {n: self.m.skill_spark[self.m.skill_meta[self.id[n]].group] for n in names}
        must, nice = "Right-Handed ○", "Corner Adept ○"
        carrier = {"factor_info_array": [{"factor_id": (20000 + spark[must]) * 100 + 2}],
                   "succession_chara_array": [{"position_id": p, "factor_info_array": []} for p in (10, 20)]}
        self.cfg["parent_goal"] = {"name": "P", "must": [spark[must]], "nice": [spark[nice]], "parents": [carrier, carrier]}
        self.s.skill_pts = skills.price(self.id[must], self.s)
        adv = skills.advise(self.s, self.cfg)
        self.assertEqual([o.name for o in adv.parent_plan], [must])           # weak on track, but the spark wanted
        got = adv.parent_plan[0]
        self.assertEqual((got.spark_target, round(got.spark, 3)), ("must", round(.2 * 1.1 ** 2, 3)))
        self.assertTrue(adv.parent["complete"])
        self.assertGreater(adv.parent["sparks"]["parent"]["must"], 0)
        self.s.skill_pts = 2000                                               # leftover SP still buys the rest
        self.assertLessEqual(set(names), {o.name for o in skills.advise(self.s, self.cfg).parent_plan})
        del self.cfg["parent_goal"]                                           # no preset: any white spark
        adv = skills.advise(self.s, self.cfg)
        self.assertIsNone(adv.parent["preset"])
        self.assertGreaterEqual(adv.parent["sparks"]["parent"]["all"], adv.parent["sparks"]["goal"]["all"])

    def test_plan_stays_in_budget(self):
        self.s.skill_tips = {}
        for n in ("Pace Chaser Corners ○", "On the Attack", "Mile Straightaways ○", "Shifting Gears"):
            self.tip(n, 2)
        for sp in (0, 100, 300, 700):
            self.assertLessEqual(sum(o.price for o in skills.plan(self.s, self.cfg, sp)), sp)

    def test_off_style_skills_wait(self):
        self.s.skill_tips = {}
        self.tip("Pace Chaser Corners ○", 3)
        self.tip("End Closer Corners ○", 3)
        v = {o.name: o.value for o in skills.options(self.s, self.cfg)}
        self.assertGreater(v["Pace Chaser Corners ○"], 5 * v["End Closer Corners ○"])

    def test_conditions_that_count(self):
        ct = skills.counts_toward
        self.assertTrue(ct("Obtain at least 2 Pace Chaser skills", self.id["Prepared to Pass"]))
        self.assertTrue(ct("Obtain at least 2 mile race skills", self.id["Mile Maven"]))
        self.assertTrue(ct("Obtain at least 2 skills that recover endurance", self.id["Triple 7s"]))
        self.assertFalse(ct("Obtain at least 2 skills that recover endurance", self.id["Mile Maven"]))
        self.assertIsNone(ct("Attain at least 800 Power", self.id["Mile Maven"]))

    def test_evolution_needs_its_base_skill(self):
        done = tuple((c, 9, 1) for c in (10100101, 10100102, 10100103, 10100104, 10100105))
        self.s.skill_upgrades = done
        evo = {e.name: e for e in skills.evolutions(self.s)}
        self.assertEqual(evo["Frontier Spirit"].base_name, "Mile Maven")
        self.assertFalse(evo["Frontier Spirit"].ready)
        self.s.learned_skills = frozenset({self.id["Mile Maven"], self.id["Mile Straightaways ○"]})
        self.assertTrue({e.name: e for e in skills.evolutions(self.s)}["Frontier Spirit"].ready)

    def test_base_skill_is_worth_its_evolution(self):
        self.s.skill_tips = {}
        self.s.skill_upgrades = tuple((c, 9, 1) for c in (10100101, 10100102, 10100103, 10100104, 10100105))
        opts = {o.name: o for o in skills.options(self.s, self.cfg)}
        self.assertTrue(any("evolves into Frontier Spirit" in w for w in opts["Mile Maven"].why))
        self.assertGreater(opts["Mile Maven"].value, opts["Changing Gears"].value - 0.01)


if __name__ == "__main__":
    unittest.main()
