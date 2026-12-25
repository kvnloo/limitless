"""The Feynman push: one short intuition prompt at each existing cue (wake brief, explain-back trough, MIQ
wind-down), from a public catalogue of moves and the person's own topics in local config. A gap the person
names ("I could not explain X") comes back as a relearn prompt one, three and seven days later.

Synthetic state only. Days are counted from the cue's own event time, never a clock time.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from limitless import brief_post, capture, feynman, jobs, jobs_runner, one_tap  # noqa: E402

DAY = 86400.0
T0 = 1894708800.0
DIGIT = re.compile(r"\d")


def cap(text, at, unknowns=None, kind=feynman.KIND):
    from datetime import datetime, timezone
    row = {"at": datetime.fromtimestamp(at, tz=timezone.utc).isoformat(), "text": text, "source": "feynman",
           "kind": kind}
    if unknowns:
        row["unknowns"] = unknowns
    return row


class Catalogue(unittest.TestCase):
    def test_every_cue_has_moves_and_every_move_is_digit_free_with_a_topic_slot(self):
        for cue in feynman.CUES:
            self.assertTrue(feynman.MOVES[cue], cue)
            for move in feynman.MOVES[cue]:
                self.assertIn("{topic}", move)
                self.assertIsNone(DIGIT.search(move), move)

    def test_the_wake_cue_asks_before_reading_and_the_night_cue_reflects(self):
        wake = " ".join(feynman.MOVES[feynman.WAKE]).lower()
        night = " ".join(feynman.MOVES[feynman.BEDTIME]).lower()
        self.assertIn("guess", wake)
        self.assertIn("come up with", wake)
        self.assertIn("from memory", night)
        self.assertIn("change one part", " ".join(feynman.MOVES[feynman.TROUGH]).lower())


class Topics(unittest.TestCase):
    def test_topics_come_from_config_only_and_digits_are_skipped(self):
        self.assertEqual(feynman.topics({"feynman_topics": ["tides", "tide tables", "gear 3 ratios", " ", 7]}),
                         ["tides", "tide tables"])
        self.assertEqual(feynman.topics({}), [])
        self.assertEqual(feynman.topics({"feynman_topics": "tides"}), [])

    def test_on_only_with_a_topic_and_not_switched_off(self):
        self.assertTrue(feynman.on({"feynman_topics": ["tides"]}))
        self.assertFalse(feynman.on({}))
        self.assertFalse(feynman.on(None))
        self.assertFalse(feynman.on({"feynman_topics": ["tides"], "feynman": False}))


class Line(unittest.TestCase):
    def test_a_line_names_a_config_topic_and_is_digit_free(self):
        out = feynman.line(feynman.WAKE, T0, ["tides"])
        self.assertTrue(out.startswith(feynman.PREFIX), out)
        self.assertIn("tides", out)
        self.assertIsNone(DIGIT.search(out))

    def test_no_topics_no_line(self):
        self.assertEqual(feynman.line(feynman.BEDTIME, T0, []), "")

    def test_the_move_and_topic_rotate_by_the_event_day(self):
        got = {feynman.line(feynman.WAKE, T0 + i * DAY, ["a", "b"]) for i in range(7)}
        self.assertGreaterEqual(len(got), 4)
        self.assertEqual(feynman.line(feynman.WAKE, T0, ["a"]), feynman.line(feynman.WAKE, T0 + 60, ["a"]))

    def test_unknown_event_or_cue_is_no_line(self):
        self.assertEqual(feynman.line(feynman.WAKE, None, ["a"]), "")
        self.assertEqual(feynman.line("noon", T0, ["a"]), "")


class Gaps(unittest.TestCase):
    rows = [cap("synthetic answer", T0, ["I could not explain why the tide turns."])]

    def test_a_named_gap_is_due_one_three_and_seven_days_later_only(self):
        due = [d for d in (0.3, 1.2, 2.2, 3.4, 5, 7.1, 8.5, 14) if feynman.due_gaps(self.rows, T0 + d * DAY)]
        self.assertEqual(due, [1.2, 3.4, 7.1])

    def test_a_gap_named_in_the_afternoon_is_due_at_the_next_morning_wake(self):
        self.assertTrue(feynman.due_gaps(self.rows, T0 + 16 * 3600))

    def test_the_wake_line_on_a_due_day_is_the_relearn_prompt(self):
        out = feynman.line(feynman.WAKE, T0 + 1.2 * DAY, ["tides"], self.rows)
        self.assertTrue(out.startswith(feynman.PREFIX + "relearn"), out)
        self.assertIn("why the tide turns", out)
        self.assertNotIn("I could not explain", out)

    def test_explain_back_gaps_count_too_and_digit_gaps_are_skipped(self):
        rows = [cap("x", T0, ["I could not explain the loop."], kind="explain_back"),
                cap("y", T0, ["I could not explain step 2."])]
        self.assertEqual(feynman.due_gaps(rows, T0 + 1.2 * DAY), ["the loop"])

    def test_open_gaps_are_the_last_week_of_named_gaps(self):
        self.assertEqual(feynman.open_gaps(self.rows, T0 + 6 * DAY), ["why the tide turns"])
        self.assertEqual(feynman.open_gaps(self.rows, T0 + 9 * DAY), [])


class Reply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.st = Path(self.tmp.name)

    def test_an_answer_is_captured_as_kind_feynman_with_its_gaps(self):
        out = feynman.reply(self.st, "Heat spreads out. I could not explain why it never goes back.", T0)
        self.assertTrue(out["value"]["captured"])
        row = json.loads((self.st / capture.FILE).read_text().splitlines()[-1])
        self.assertEqual((row["kind"], row["source"]), ("feynman", "feynman"))
        self.assertEqual(row["unknowns"], ["I could not explain why it never goes back."])

    def test_later_records_nothing(self):
        feynman.reply(self.st, "Later", T0)
        self.assertFalse((self.st / capture.FILE).exists())


class Cues(unittest.TestCase):
    def test_the_miq_push_carries_the_night_line_before_its_one_tap_choices(self):
        night = feynman.line(feynman.BEDTIME, T0, ["tides"])
        text = jobs_runner.body(jobs.MIQ, feynman_line=night)
        lines = text.splitlines()
        self.assertEqual(lines[-2], night)
        self.assertEqual(lines[-1], one_tap.choices_line(jobs_runner.MIQ_ANSWERS))

    def test_the_wake_brief_carries_the_wake_line(self):
        out = brief_post.finalize("Brief", None, T0, feynman="Feynman: x")
        self.assertIn("Feynman: x", out.splitlines())


class Week(unittest.TestCase):
    def test_label_is_digit_free_counts(self):
        self.assertEqual(feynman.label(3, 1), "Feynman: three prompts this week, one open gap.")
        self.assertEqual(feynman.label(0, 0), "Feynman: no prompts this week, no open gaps.")


if __name__ == "__main__":
    unittest.main()
