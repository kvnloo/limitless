"""v0 recipes and the truth label (kvnloo/limitless#184).

A recipe is data: a fixed input, a fixed computation, a claim. It cannot name a tool, a file or a host, and
whatever rung it claims, a third-party card says at most "association". Synthetic sleep times only.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from limitless import recipe  # noqa: E402

PKG = Path(__file__).resolve().parent.parent / "examples" / "health" / "sleep-regularity"
OK = json.loads((PKG / "recipe.json").read_text())
MANIFEST = json.loads((PKG / "health.json").read_text())


def nights(bed_wake, end=date(2026, 11, 30)):
    """NOOP sleep_summary(granularity=daily) nights, newest last: {wakeDay, bed, wake} in local clock time."""
    n = len(bed_wake)
    return [{"wakeDay": (end - timedelta(days=n - 1 - i)).isoformat(), "bed": b, "wake": w}
            for i, (b, w) in enumerate(bed_wake)]


STEADY = nights([("23:10", "07:05"), ("23:20", "07:10"), ("23:05", "06:55"), ("23:15", "07:00"),
                 ("23:00", "07:05"), ("23:25", "07:15"), ("23:10", "07:00")])
SCATTERED = nights([("22:00", "06:00"), ("02:30", "10:30"), ("23:00", "07:00"), ("03:00", "11:30"),
                    ("21:30", "05:30"), ("01:30", "09:00"), ("22:30", "06:30")])


class Parse(unittest.TestCase):
    def test_the_example_recipe_parses(self):
        r, reasons = recipe.parse(OK)
        self.assertEqual(reasons, [])
        self.assertEqual(r["compute"], "regularity")

    def test_a_recipe_cannot_reach_the_network_files_or_tools(self):
        for ref in ("net.fetch", "fs.read", "tool.terminal", "https://example.org/x", "/etc/passwd", "../up"):
            for where in ("compute", "series", "title", "cite"):
                with self.subTest(ref=ref, where=where):
                    r = json.loads(json.dumps(OK))
                    {"compute": r, "series": r["input"], "title": r, "cite": r["claim"]}[where][where] = ref
                    parsed, reasons = recipe.parse(r)
                    self.assertIsNone(parsed)
                    self.assertTrue(reasons)

    def test_unknown_keys_and_shapes_fail_closed(self):
        for change in ({"exec": "x"}, {"v": 1}, {"input": {"category": "heart", "series": "sleep_times", "days": 7}},
                       {"input": {"category": "sleep", "series": "sleep_times", "days": 99}},
                       {"claim": {"rung": "proven", "cite": "x"}}, {"title": ""}):
            with self.subTest(change):
                self.assertIsNone(recipe.parse({**OK, **change})[0])
        self.assertIsNone(recipe.parse("not a recipe")[0])


class Run(unittest.TestCase):
    def setUp(self):
        self.r = recipe.parse(OK)[0]

    def test_seven_steady_nights_read_steady(self):
        self.assertEqual(recipe.run(self.r, STEADY), {"band": "steady", "label": "sleep times steady"})

    def test_seven_scattered_nights_read_vary(self):
        self.assertEqual(recipe.run(self.r, SCATTERED)["band"], "varies")

    def test_too_few_or_malformed_nights_are_unknown_not_guessed(self):
        self.assertEqual(recipe.run(self.r, STEADY[:2])["band"], "unknown")
        self.assertEqual(recipe.run(self.r, [{"wakeDay": "x", "bed": "25:00", "wake": "?"}] * 7)["band"], "unknown")
        self.assertEqual(recipe.run(self.r, None)["band"], "unknown")

    def test_the_result_has_no_digits(self):
        for series in (STEADY, SCATTERED, []):
            self.assertRegex(json.dumps(recipe.run(self.r, series)), r"^[^0-9]*$")


class TruthLabel(unittest.TestCase):
    def test_a_third_party_claim_is_capped_at_association(self):
        for rung in ("replicated", "repeated", "preregistered"):
            with self.subTest(rung):
                t = recipe.truth_label({**MANIFEST, "claim_class": rung}, {"rung": rung, "cite": "a citation"}, "unreviewed")
                self.assertEqual(t["rung"], "association")
                self.assertTrue(t["capped"])

    def test_a_lower_claim_stays_where_it_is(self):
        t = recipe.truth_label({**MANIFEST, "claim_class": "measured"}, {"rung": "measured", "cite": "x"}, "unreviewed")
        self.assertEqual((t["rung"], t["capped"]), ("measured", False))

    def test_the_lower_of_manifest_and_recipe_wins(self):
        t = recipe.truth_label({**MANIFEST, "claim_class": "derived"}, {"rung": "association", "cite": "x"}, "unreviewed")
        self.assertEqual(t["rung"], "derived")

    def test_words_are_plain_and_digit_free(self):
        t = recipe.truth_label(MANIFEST, OK["claim"], "unreviewed")
        self.assertEqual(t["words"], "association: seen together, not shown to cause")
        self.assertRegex(json.dumps(t), r"^[^0-9]*$")


if __name__ == "__main__":
    unittest.main()
