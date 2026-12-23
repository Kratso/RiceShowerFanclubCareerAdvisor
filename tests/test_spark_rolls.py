"""Blue / pink roll odds, spark selection advice and rerolls (gm/spark_rolls.py)."""
import random
import unittest

from capture.source import parse_packet
from gm import spark_rolls as sr
from gm.career import preset
from gm.sparks import EXAMPLES

STATS = dict(speed=1300, stamina=700, power=1150, guts=400, wit=900)
APT = dict(turf=8, dirt=1, short=2, mile=7, middle=7, long=7, nige=4, senko=7, sashi=7, oikomi=6)
HER = dict(stats=STATS, aptitudes=APT)
CM24 = preset(EXAMPLES["CM24 Pace"], "CM24 Pace")          # requires Long / Turf and Stamina / Power


class RollOdds(unittest.TestCase):
    def test_tables_and_bands(self):
        for odds in (sr.PINK_STARS, *(o for _, o in sr.BLUE_STARS)):
            self.assertAlmostEqual(sum(odds), 1)
        self.assertEqual([sr.blue_stars(n)[2] for n in (599, 600, 1099, 1100)], [0, 0.058, 0.058, 0.106])

    def test_pinks_need_a(self):
        self.assertEqual(sr.pinks(HER), [11, 22, 23, 32, 33, 34])

    def test_one_roll(self):
        dist = sr.distribution(CM24, HER)
        self.assertAlmostEqual(sum(dist.values()), 1)
        self.assertAlmostEqual(1 - dist[None], 2 / 5 * 2 / 6)           # 2 of 5 stats, 2 of 6 aptitudes
        self.assertAlmostEqual(1 - sr.distribution(CM24, HER, (34,))[None], 2 / 5)

    def test_best_of_four(self):
        dist, rng = sr.distribution(CM24, HER), random.Random(1)
        got = sr.outlook(dist, 4)
        self.assertAlmostEqual(got["ok"], 1 - (1 - 2 / 15) ** 4)
        best = [max([s for s in rng.choices(list(dist), list(dist.values()), k=4) if s is not None], default=0)
                for _ in range(20000)]
        self.assertAlmostEqual(got["value"], sum(best) / len(best), delta=0.005)

    def test_recommend(self):
        r = sr.recommend(CM24, HER, 4)
        self.assertTrue(r["required"])
        # A pink is the harder half (2 of 6 against 2 of 5), so designating one helps more.
        self.assertIn(r["options"][0]["sparks"], ([11], [34]))
        self.assertAlmostEqual(r["options"][0]["ok"], 1 - 0.6 ** 4)
        self.assertGreater(r["options"][0]["ok"], r["base"]["ok"])
        both = sr.recommend(CM24, HER, 1, picks=2)["options"][0]
        self.assertEqual((both["sparks"][0], both["ok"]), (3, 1))       # Power 1150 has the better stars

    def test_nothing_helps(self):
        no_turf = dict(HER, aptitudes=dict(APT, turf=6, long=6))
        self.assertEqual(sr.recommend(CM24, no_turf, 4)["options"], [])
        self.assertIsNone(sr.recommend(preset(([46], [])), HER, 4))     # skills only
        self.assertIsNone(sr.recommend(None, HER, 4))
        self.assertIsNone(sr.recommend(CM24, dict(stats=STATS, aptitudes={}), 4))

    def test_reroll(self):
        def offer(*ids):
            return {"factor_info_array": [{"factor_id": i} for i in (*ids, 2004601, 10010103)]}
        miss, weak, top = offer(103, 1103), offer(301, 1101), offer(303, 1103)
        one = sr.reroll(CM24, HER, [miss], 1)
        self.assertFalse(one["qualified"])
        self.assertAlmostEqual(one["better"], 2 / 15)
        self.assertAlmostEqual(sr.reroll(CM24, HER, [miss], 3)["better"], 1 - (13 / 15) ** 3)
        self.assertLess(sr.reroll(CM24, HER, [miss, weak], 1)["better"], one["better"])
        self.assertAlmostEqual(sr.reroll(CM24, HER, [weak, top], 3)["better"], 0)
        self.assertIsNone(sr.reroll(CM24, HER, [miss], 0))
        self.assertIsNone(sr.reroll(CM24, None, [miss], 1))

    def test_packet_count(self):
        block = {"factor_select_info_array": [{"lottery_id": 1, "factor_info_array": [{"factor_id": 102}]}]}
        for left, want in ((3, 3), (0, 0), (None, None), ("1", None)):
            ev = parse_packet({"data": {"single_mode_factor_select_common": dict(block, lottery_remain_num=left)}}, "t")
            self.assertEqual(ev.rerolls, want)


if __name__ == "__main__":
    unittest.main()
