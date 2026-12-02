import unittest

from gm.mechanics import (
    Color, Fragment, FragType, crystal_bonus, expected_crystal_bonus,
    fragments_awarded, wisdom_color_from_full, wisdom_color_probs,
)

B, R, Y = Color.BLUE, Color.RED, Color.YELLOW


class WisdomColour(unittest.TestCase):
    def test_slots_1_and_5_match_is_guaranteed(self):
        self.assertEqual(wisdom_color_from_full([B, R, R, R, B, R, R, R]), {B: 1.0})

    def test_majority_of_the_two_slot_colours(self):
        # slot1 blue, slot5 red; red 3 vs blue 2, yellow ignored
        self.assertEqual(wisdom_color_from_full([B, Y, Y, R, R, R, B, Y]), {R: 1.0})

    def test_tie_is_coin_flip(self):
        self.assertEqual(wisdom_color_from_full([B, Y, Y, R, R, Y, B, Y]), {B: 0.5, R: 0.5})

    def test_probs_sum_to_one(self):
        p = wisdom_color_probs([Y, B, Y])
        self.assertAlmostEqual(sum(p.values()), 1.0)

    def test_locked_when_slot1_and_5_match(self):
        p = wisdom_color_probs([Y, B, R, R, Y])
        self.assertAlmostEqual(p[Y], 1.0)

    def test_future_mix_shifts_probability(self):
        biased = wisdom_color_probs([Y], {B: 0, R: 1, Y: 0})
        self.assertAlmostEqual(biased[R], 1.0)


class Crystals(unittest.TestCase):
    def test_bonus(self):
        self.assertEqual(crystal_bonus(B, B), 2)
        self.assertEqual(crystal_bonus(B, R), 3)

    def test_expected_type_split(self):
        e = expected_crystal_bonus(Fragment(B, FragType.SPD), Fragment(R, FragType.POW))
        self.assertAlmostEqual(e[FragType.SPD], 2.4)
        self.assertAlmostEqual(e[FragType.POW], 0.6)

    def test_award_caps(self):
        self.assertEqual(fragments_awarded(6, 2), 2)
        self.assertEqual(fragments_awarded(7, 2), 1)
        self.assertEqual(fragments_awarded(8, 2), 0)


if __name__ == "__main__":
    unittest.main()
