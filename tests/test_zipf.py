"""Zipf plan tests."""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from zipf import membership_plan, names_are_valid, subreddit_name, zipf_weights


class ZipfTests(unittest.TestCase):
    def test_catalog_and_weights(self):
        self.assertTrue(names_are_valid())
        weights = zipf_weights(10, 1.1)
        self.assertAlmostEqual(sum(weights), 1.0)
        self.assertGreater(weights[0], weights[1])
        self.assertGreater(weights[1], weights[-1])
        self.assertTrue(subreddit_name(0).isalpha() or "_" in subreddit_name(0) or subreddit_name(0).isalnum())

    def test_plan_shape_and_stability(self):
        plan = membership_plan(800, 20, 4, 1.1, 42)
        targets = plan["targets"]
        self.assertEqual(targets[0], max(targets))
        self.assertGreater(targets[0], targets[-1] * 3)
        self.assertTrue(all(1 <= count <= 800 for count in targets))
        self.assertTrue(all(subs for subs in plan["user_subs"].values()))
        self.assertEqual(len(plan["user_subs"]), 800)
        for subs in plan["user_subs"].values():
            self.assertEqual(len(subs), len(set(subs)))
        again = membership_plan(800, 20, 4, 1.1, 42)
        self.assertEqual(again["user_subs"], plan["user_subs"])
        different = membership_plan(800, 20, 4, 1.1, 7)
        self.assertNotEqual(different["user_subs"], plan["user_subs"])


if __name__ == "__main__":
    unittest.main()
