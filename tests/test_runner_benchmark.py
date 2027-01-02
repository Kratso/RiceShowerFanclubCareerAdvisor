import unittest

try:
    import numpy as np
except ModuleNotFoundError:
    raise unittest.SkipTest("The optional offline runner study needs NumPy")

from gm.state import STATS
from tools import runner_benchmark as rb


def board():
    return dict(stable="wit", experimental="speed", energy=77, bonds=300, tips=14,
                stats=dict.fromkeys(STATS, 200), sp=100, rating=1100, mood=4, levels=2,
                trains={k: dict(g={k: n}, sp=10, en=-12, fail=0, heads=2, group=False)
                        for k, n in (("wit", 12), ("speed", 30))})


def career():
    x = dict(board(), stable="absorb blue + speed", experimental="absorb blue + speed",
             player="absorb blue + wit", action="wit", pop="blue", post=board())
    return dict(turns={10: x, 11: dict(board(), pop=None, rating=1300), 78: dict(board(), pop=None)},
                targets=dict.fromkeys(STATS, 900),
                finish=dict(stats=dict.fromkeys(STATS, 800), rating=20000))


class BenchmarkTests(unittest.TestCase):
    def test_timing_is_decided_before_refresh(self):
        x = career()["turns"][10]
        self.assertEqual(rb.classify(x), "blue")
        self.assertEqual(rb.pick(x, "stable"), "absorb blue + wit")
        self.assertEqual(rb.classify(dict(x, experimental="hold + speed")), "timing")
        del x["post"]
        self.assertEqual(rb.classify(x), "unobserved refresh")

    def test_only_consecutive_turns_provide_labels(self):
        r = career()
        self.assertEqual(len(rb.samples({1: r})[0]), 1)
        r["turns"][12] = r["turns"].pop(11)
        labels, pairs = rb.samples({1: r}, 2)
        self.assertFalse(labels)
        self.assertEqual(len(pairs), 1)

    def test_controls_cannot_see_which_training_was_taken(self):
        a, b = [rb.blue_features(10, board(), k) for k in ("speed", "wit")]
        self.assertFalse(np.array_equal(a, b))
        np.testing.assert_equal(a[rb.ACTION_COLUMNS:], b[rb.ACTION_COLUMNS:])

    def test_holdout_finish_and_action_are_not_inputs(self):
        runs = {1: career(), 2: career(), 3: career()}
        runs[2]["turns"][10]["action"] = "speed"
        runs[2]["turns"][11]["rating"] += 50
        split = [({1, 2}, {3})]
        checks, _, pairs = rb.evaluate(runs, split)
        runs[3]["finish"]["rating"] += 5000
        runs[3]["turns"][11]["rating"] -= 300
        runs[3]["turns"][10]["action"] = "speed"
        changed, _, after = rb.evaluate(runs, split)
        self.assertEqual(checks[0]["predicted"], changed[0]["predicted"])
        self.assertNotEqual(checks[0]["actual"], changed[0]["actual"])
        self.assertEqual(pairs, after)
        self.assertGreater(pairs[0]["rating_proxy"], 0)

    def test_no_missing_finish_imputation_or_negative_deficits(self):
        r = career()
        del r["finish"]
        self.assertEqual(rb.continuations([r]), {})
        self.assertEqual(rb.deficit(dict.fromkeys(STATS, 1000), r["targets"]), 0)

    def test_every_career_held_out_once(self):
        batches = list(rb.folds(dict.fromkeys(range(21))))
        self.assertEqual(sum(map(len, batches)), 21)
        self.assertEqual(set.union(*batches), set(range(21)))
