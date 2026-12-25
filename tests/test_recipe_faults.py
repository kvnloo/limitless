"""What a health recipe does with broken input (kvnloo/limitless#184): recipe_faults.py breaks a clean synthetic
reply one way at a time and the recipe must raise, abstain (unavailable) or warn (a caveat in the label).

SILENT lists which of those faults still get through and why; a fault the harness does not have is not covered. It is
exact: a fault that becomes silent fails here, and so does one that stops being silent while it is still listed.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import recipe_faults as rf  # noqa: E402
from limitless import recipe  # noqa: E402

SEEDS = 10
NO_ZONE = "NOOP sends clock times without a UTC offset, so this reads as a real change of habit"
SILENT = {
    ("shuffled dates", "dates dealt wrong, then sorted"): "each night is still whole and in order; nothing says it moved",
    ("time zone shift", "every night by five hours"): "the band is the same wherever the clock starts; no time is told",
    ("time zone shift", "from mid-window, one hour"): NO_ZONE,
    ("time zone shift", "from mid-window, three hours"): NO_ZONE,
    ("time zone shift", "from mid-window, back eight hours"): NO_ZONE,
    ("time zone shift", "the last night only, five hours"): NO_ZONE,
    ("time zone shift", "a middle night only, five hours"): NO_ZONE,
    ("time zone shift", "every other night by five hours"): NO_ZONE,
}


class Faults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.counts = rf.table(SEEDS)

    def test_the_harness_covers_every_compute(self):
        # a new compute needs its own clean replies and faults before it may ship
        self.assertEqual({rf.spec(d)["compute"] for d in rf.WINDOWS}, set(recipe.COMPUTES))
        self.assertEqual(rf.WINDOWS, recipe.INPUTS["sleep", "sleep_times"])
        for days in rf.WINDOWS:
            self.assertEqual(recipe.parse(rf.spec(days))[1], [])

    def test_a_clean_reply_completes_with_the_band_that_was_built_in(self):
        for pattern in ("steady", "later", "earlier"):
            for days in rf.WINDOWS:
                for seed in range(SEEDS):
                    got = rf.run(rf.reply(pattern, days, seed), days)
                    self.assertEqual((got["status"], got["band"]), (recipe.COMPLETED, pattern), (days, seed))

    def test_only_the_listed_faults_are_ever_silent(self):
        silent = {k for k, c in self.counts.items() if c[rf.SAME] or c[rf.WRONG]}
        self.assertEqual(silent, set(SILENT))

    def test_a_broken_reply_is_never_an_unstated_failure(self):
        for (fault, variant) in self.counts:
            got = rf.run(rf.broken("steady", 7, 0, fault, variant), 7)
            with self.subTest(f"{fault}: {variant}"):
                if got["status"] != recipe.COMPLETED:
                    self.assertEqual(got["status"], recipe.UNAVAILABLE)
                    self.assertIn(got["reason"], recipe.REASONS)
                    self.assertNotEqual(got["reason"], recipe.UNREADABLE)   # that is the catch-all, not a check

    def test_each_check_answers_for_its_own_fault(self):
        # the table only asks for some warning; these pin which one, so no check can hide behind another
        def got(fault, variant, pattern="steady", days=7):
            return rf.run(rf.broken(pattern, days, 0, fault, variant), days)
        self.assertEqual(got("constant signal", "every night the same times"),
                         {"status": recipe.UNAVAILABLE, "reason": recipe.STUCK})
        self.assertIn(recipe.JUMP, got("time zone shift", "from mid-window, three hours")["label"])
        self.assertIn(recipe.ONE_NIGHT, got("time zone shift", "a middle night only, five hours")["label"])

    def test_a_constant_wake_time_is_a_caveat(self):
        rows = [rf._row(s, e.replace(hour=7, minute=0)) for s, e in map(rf._ends, rf.clean_rows("steady", 7, 0))]
        self.assertIn(recipe.REPEATS, rf.run(rf.as_reply(rows, 7), 7)["label"])


if __name__ == "__main__":
    unittest.main()
