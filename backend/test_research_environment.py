"""Run with python -m unittest test_research_environment from backend."""
import unittest

from research_frames import HOUR, align
from research_structures import environment_test


class EnvironmentTest(unittest.TestCase):
    def test_no_unclosed_four_hour_bar(self):
        rows = [dict(ts=i*HOUR, side=1) for i in (2, 3, 6, 7)]
        four = {4*HOUR: dict(side=1, state="run"), 8*HOUR: dict(side=-1, state="start")}
        align(rows, {}, four, {})
        self.assertEqual([r["mtf"]["swing"] for r in rows], [None, 1, 1, -1])

    def test_training_boundary_and_unfilled_orders(self):
        rows = [dict(ts=i*HOUR, flip=(-1)**i, mtf=dict(swing=1)) for i in range(20)]
        direct = {(i+1)*HOUR: .01 for i in range(19)}
        direct[8*HOUR] = -.9  # Exit in validation, must not affect selection.
        for i in range(9, 19, 2):
            direct[(i+1)*HOUR] = -.2
        result = environment_test(rows, direct, {})
        self.assertEqual(result["train"], 7)
        self.assertEqual(result["weight"], 1.)
        self.assertEqual([p["count"] for p in result["periods"]], [4, 4, 3])
        self.assertAlmostEqual(result["dynamic"], 100*(1.01**6-1))
        self.assertAlmostEqual(result["base"], 100*(1.01**6*.8**5-1))
        self.assertIsNone(result["interval"])
        self.assertIsNone(environment_test(rows[:2], direct, {}))

    def test_identical_policies_have_zero_interval(self):
        rows = [dict(ts=i*HOUR, flip=(-1)**i if i%673 == 0 else 0,
                     mtf=dict(swing=1)) for i in range(673*24)]
        direct = {r["ts"]+HOUR: .01 for r in rows if r["flip"]}
        self.assertEqual(environment_test(rows, direct, direct)["interval"], [0., 0.])
