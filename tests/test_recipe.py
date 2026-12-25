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

from limitless import health_card, recipe  # noqa: E402

PKG = Path(__file__).resolve().parent.parent / "examples" / "health" / "sleep-regularity"
OK = json.loads((PKG / "recipe.json").read_text())
MANIFEST = json.loads((PKG / "health.json").read_text())


def nights(bed_wake, end=date(2026, 11, 30)):
    """NOOP sleep_summary(granularity=daily) nights, newest last, in local clock time."""
    n = len(bed_wake)
    minutes = lambda t: int(t[:2]) * 60 + int(t[3:])  # noqa: E731
    return [{"wakeDay": (end - timedelta(days=n - 1 - i)).isoformat(), "bed": b, "wake": w,
             "durationMin": (minutes(w) - minutes(b)) % 1440} for i, (b, w) in enumerate(bed_wake)]


STEADY = nights([("23:10", "07:05"), ("23:20", "07:10"), ("23:05", "06:55"), ("23:15", "07:00"),
                 ("23:00", "07:05"), ("23:25", "07:15"), ("23:10", "07:00")])
SCATTERED = nights([("22:00", "06:00"), ("02:30", "10:30"), ("23:00", "07:00"), ("03:00", "11:30"),
                    ("21:30", "05:30"), ("01:30", "09:00"), ("22:30", "06:30")])


TODAY = date(2026, 11, 30)


def reply(sessions, to=TODAY):
    return {"window": {"from": (to - timedelta(days=6)).isoformat(), "to": to.isoformat(), "days": 7},
            "sessions": sessions}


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
        self.assertEqual(recipe.run(self.r, reply(STEADY), TODAY),
                         {"status": "completed", "band": "steady", "label": "sleep times steady"})

    def test_seven_scattered_nights_read_vary(self):
        self.assertEqual(recipe.run(self.r, reply(SCATTERED), TODAY)["band"], "varies")

    def test_too_few_or_malformed_nights_are_unavailable_not_guessed(self):
        bad = [{"wakeDay": "x", "bed": "25:00", "wake": "?", "durationMin": 1}] * 7
        for data, why in ((reply(STEADY[-2:]), recipe.TOO_FEW), (reply([]), recipe.TOO_FEW), (reply(bad), recipe.UNUSABLE),
                          (reply(None), recipe.NO_NIGHTS), (None, recipe.NO_NIGHTS), ({"sessions": STEADY}, recipe.NOT_NOW)):
            with self.subTest(why):
                self.assertEqual(recipe.run(self.r, data, TODAY), {"status": "unavailable", "reason": why})

    def test_a_result_is_an_answer_or_a_reason_never_both(self):
        for data in (reply(STEADY), reply(SCATTERED), reply(STEADY[2:]), reply([]), {}, 7):
            got = recipe.run(self.r, data, TODAY)
            self.assertIn(got["status"], recipe.STATUSES)
            self.assertEqual(set(got), {"status", "band", "label"} if got["status"] == "completed" else
                             {"status", "reason"})

    def test_a_phone_one_time_zone_away_is_still_today(self):
        for days, status in ((-2, "unavailable"), (-1, "completed"), (1, "completed"), (2, "unavailable")):
            with self.subTest(days):
                got = recipe.run(self.r, reply(STEADY), TODAY + timedelta(days=days))
                self.assertEqual(got["status"], status)

    def test_a_daylight_saving_night_is_answered_with_a_caveat(self):
        for minutes, status in ((60, "completed"), (-60, "completed"), (30, "unavailable"), (120, "unavailable")):
            with self.subTest(minutes):
                rows = [dict(r) for r in STEADY]
                rows[3]["durationMin"] += minutes
                got = recipe.run(self.r, reply(rows), TODAY)
                self.assertEqual(got["status"], status)
                if status == "completed":
                    self.assertEqual(got["label"], f"sleep times steady; {recipe.JUMP}")
        rows[3]["durationMin"], rows[4]["durationMin"] = STEADY[3]["durationMin"] + 60, STEADY[4]["durationMin"] + 60
        self.assertEqual(recipe.run(self.r, reply(rows), TODAY)["reason"], recipe.BAD_LENGTH)

    def on_one_date(self, *blocks):
        rows = [{**STEADY[3], "bed": b, "wake": w, "durationMin": m} for b, w, m in blocks]
        return recipe.run(self.r, reply(STEADY[:3] + rows + STEADY[4:]), TODAY)

    def test_two_sleeps_on_one_date_are_one_night_with_a_caveat(self):
        # NOOP lists every block of three hours or more, so both carry the same wakeDay
        for name, blocks in (("awake in the middle", [("23:00", "02:30", 210), ("03:20", "07:10", 230)]),
                             ("a long nap after the night", [("23:15", "07:00", 465), ("13:00", "16:20", 200)])):
            with self.subTest(name):
                self.assertEqual(self.on_one_date(*blocks), {"status": "completed", "band": "steady",
                                                             "label": f"sleep times steady; {recipe.SPLIT}"})

    def test_one_night_sent_twice_is_no_answer(self):
        for name, blocks in (("the same row", [("23:15", "07:00", 465)] * 2),
                             ("overlapping", [("23:15", "07:00", 465), ("02:00", "08:00", 360)]),
                             ("moved nine hours", [("23:15", "07:00", 465), ("08:15", "16:00", 465)])):
            with self.subTest(name):
                self.assertEqual(self.on_one_date(*blocks), {"status": "unavailable", "reason": recipe.BAD_DATES})

    def test_a_wrong_length_counts_on_either_block(self):
        for blocks in ([("23:00", "02:30", 290), ("03:20", "07:10", 230)],
                       [("23:15", "07:00", 465), ("13:00", "16:20", 290)]):
            self.assertEqual(self.on_one_date(*blocks), {"status": "unavailable", "reason": recipe.BAD_LENGTH})

    def test_two_halves_of_one_length_can_be_chance(self):
        # one night in equal halves is refused as a copy; beside a night in unequal halves it is a habit, not a copy
        def halves(row, *blocks):
            return [{**row, "bed": b, "wake": w, "durationMin": m} for b, w, m in blocks]
        equal = halves(STEADY[1], ("23:00", "02:30", 210), ("03:20", "06:50", 210))
        unequal = halves(STEADY[4], ("23:00", "02:30", 210), ("03:20", "07:10", 230))
        got = recipe.run(self.r, reply([STEADY[0], *equal, *STEADY[2:4], *unequal, *STEADY[5:]]), TODAY)
        self.assertEqual((got["status"], got.get("band")), ("completed", "steady"))

    def test_times_that_repeat_on_nights_apart_are_a_caveat(self):
        def label(order):
            rows = [{**STEADY[j], "wakeDay": STEADY[i]["wakeDay"]} for i, j in enumerate(order)]
            return recipe.run(self.r, reply(rows), TODAY)["label"]
        self.assertIn(recipe.REPEATS, label([0, 1, 2, 3, 0, 1, 2]))      # a gap filled with earlier nights
        self.assertIn(recipe.REPEATS, label([0, 1, 0, 1, 0, 1, 0]))      # a schedule, not nights
        self.assertNotIn(recipe.REPEATS, label([0, 1, 2, 3, 0, 5, 6]))   # one pair can be chance
        self.assertIn(recipe.REPEATS, label([0, 1, 2, 2, 4, 5, 6]))      # unless it is two nights running

    def test_one_wake_time_all_week_is_a_caveat(self):
        beds = ["23:10", "23:05", "23:20", "23:00", "23:15", "22:55", "23:25"]   # all different: no pair repeats
        rows = [{**r, "bed": b, "wake": "07:00", "durationMin": 480 - (int(b[:2]) * 60 + int(b[3:]) - 1380)}
                for r, b in zip(STEADY, beds)]
        self.assertEqual(recipe.run(self.r, reply(rows), TODAY)["label"], f"sleep times steady; {recipe.REPEATS}")

    def test_seconds_cut_from_the_clock_times_do_not_count_as_a_mismatch(self):
        for off, status in ((1, "completed"), (-1, "completed"), (2, "unavailable")):
            rows = [{**r, "durationMin": r["durationMin"] + off} for r in STEADY]
            self.assertEqual(recipe.run(self.r, reply(rows), TODAY)["status"], status)

    def test_the_words_have_no_digits_and_every_label_fits_the_card(self):
        for data in (reply(STEADY), reply(SCATTERED), reply([])):
            self.assertRegex(json.dumps(recipe.run(self.r, data, TODAY)), r"^[^0-9]*$")
        for words in recipe.REASONS + recipe.CAVEATS:
            self.assertRegex(words, r"^[^0-9;]*$")
        for last in (recipe.JUMP, recipe.ONE_NIGHT):
            label = "; ".join([max(recipe.BANDS.values(), key=len), recipe.MISSING, recipe.SPLIT, recipe.REPEATS, last])
            self.assertLessEqual(len(label), health_card._LIMIT["label"])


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
