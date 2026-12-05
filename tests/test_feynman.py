"""Feynman coach (docs/feynman.md): the three loops, the gap queue, the cap, the reply and the coach push lane."""
from hermetic_env import child_env  # first import: isolates HOME, see tests/hermetic_env.py
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from limitless import feynman as f
from limitless import send_gate as g

H = 3600.0
WAKE = 1_796_000_000.0
ROOT = Path(__file__).resolve().parents[1]


def due(now, sent=(), night=False, held=False, present=True, worked_at=None, topic="sleep pressure", owed=()):
    p = f.due(now=now, wake=WAKE, sent=list(sent), night=night, held=held, present=present,
              worked_at=worked_at, topic=topic, owed=list(owed))
    return p


def iso(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat()


def inputs(**kw):
    base = {"event_wake": WAKE, "winds": [], "newest": None, "held": False, "worked": [], "captures": [],
            "cfg": {"feynman_topics": ["the OODA loop"]}}
    return dict(base, **kw)


class Loops(unittest.TestCase):
    def test_morning_pretest_asks_to_guess_the_topic_before_looking_it_up(self):
        p = due(WAKE + 0.5 * H)
        self.assertEqual(p.kind, "pretest")
        self.assertEqual(p.line, "Before you look it up: how do you think sleep pressure works?")

    def test_pretest_only_in_the_first_span_after_the_wake(self):
        self.assertEqual(due(WAKE + 4 * H, worked_at=WAKE + 3.9 * H).kind, "explain")

    def test_explain_back_after_work_lands_then_one_per_block(self):
        sent = [{"kind": "pretest", "at": WAKE + 0.2 * H}]
        p = due(WAKE + 2 * H, sent, worked_at=WAKE + 1.9 * H)
        self.assertEqual(p.kind, "explain")
        self.assertIn("twelve-year-old", p.line)
        self.assertIn("stuck", p.line)
        sent.append({"kind": "explain", "at": WAKE + 2 * H})
        self.assertIsNone(due(WAKE + 3 * H, sent, worked_at=WAKE + 1.9 * H))           # same block: asked
        self.assertEqual(due(WAKE + 3.5 * H, sent, worked_at=WAKE + 3.4 * H).kind, "explain")   # a new block

    def test_explain_back_waits_a_settle_span_after_any_prompt(self):
        sent = [{"kind": "pretest", "at": WAKE + 2 * H}]
        self.assertIsNone(due(WAKE + 2.2 * H, sent, worked_at=WAKE + 2.1 * H))

    def test_explain_back_by_spacing_needs_the_person_at_a_screen(self):
        sent = [{"kind": "pretest", "at": WAKE + 0.2 * H}]
        self.assertIsNone(due(WAKE + 4 * H, sent, present=False))
        self.assertEqual(due(WAKE + 4 * H, sent, present=True).kind, "explain")

    def test_night_replay_once_and_nothing_else_at_night(self):
        p = due(WAKE + 15 * H, night=True, owed=[("g", "I could not explain X.", 1)])
        self.assertEqual(p.kind, "replay")
        self.assertEqual(p.line, "Replay today: one idea you could re-derive from scratch, one you couldn't.")
        self.assertIsNone(due(WAKE + 15.5 * H, [{"kind": "replay", "at": WAKE + 15 * H}], night=True))

    def test_reask_a_due_gap_with_a_change_a_part_question(self):
        sent = [{"kind": "pretest", "at": WAKE + 0.2 * H}]
        p = due(WAKE + 2 * H, sent, owed=[("abc", "I could not explain why HRV drops", 3)])
        self.assertEqual((p.kind, p.gap, p.stage), ("reask", "abc", 3))
        self.assertEqual(p.line, "Re-derive this without notes: I could not explain why HRV drops. "
                                 "What breaks if one part of it changes?")


class Cap(unittest.TestCase):
    def test_at_most_four_a_wake_day_and_the_last_slot_is_the_night_replay(self):
        sent = [{"kind": k, "at": WAKE + i * H} for i, k in enumerate(("pretest", "explain", "explain"))]
        self.assertIsNone(due(WAKE + 8 * H, sent, worked_at=WAKE + 7.9 * H))
        self.assertEqual(due(WAKE + 15 * H, sent, night=True).kind, "replay")
        self.assertIsNone(due(WAKE + 16 * H, sent + [{"kind": "replay", "at": WAKE + 15 * H}], night=True))

    def test_never_while_held_and_never_without_a_wake(self):
        self.assertIsNone(due(WAKE + 0.5 * H, held=True))
        self.assertIsNone(f.due(now=WAKE, wake=None, sent=[], night=False, held=False, present=True,
                                worked_at=None, topic="x", owed=[]))
        self.assertIsNone(due(WAKE + 21 * H, night=True))          # an old wake is missing data

    def test_every_prompt_is_one_digit_free_line(self):
        for p in (due(WAKE + 0.5 * H), due(WAKE + 15 * H, night=True),
                  due(WAKE + 2 * H, [{"kind": "pretest", "at": WAKE}], owed=[("g", "stuck on step 3 of 12", 1)]),
                  due(WAKE + 4 * H, [{"kind": "pretest", "at": WAKE}])):
            self.assertNotIn("\n", p.line)
            self.assertIsNone(re.search(r"\d", p.line + p.why))
        self.assertTrue(f.text(due(WAKE + 0.5 * H)).endswith("\nReply: Voice / Later"))


class GapQueue(unittest.TestCase):
    def test_gaps_are_the_persons_own_phrases_only(self):
        t = "Mostly fine. I couldn't explain why the loss spikes. Then I got stuck on the backward pass! Nice."
        self.assertEqual(f.gaps(t), ["I couldn't explain why the loss spikes.", "I got stuck on the backward pass!"])
        self.assertEqual(f.gaps("All clear today."), [])
        self.assertEqual(f.gaps(None), [])

    def test_queue_reads_explain_back_unknowns_and_coach_answers_once_each(self):
        rows = [{"at": iso(WAKE), "kind": "explain_back", "text": "x", "unknowns": ["I could not explain A."]},
                {"at": iso(WAKE + H), "kind": "feynman", "text": "I could not explain A. Stuck on B."},
                {"at": iso(WAKE + H), "text": "stuck on C (a plain capture is not a coach answer)"}]
        self.assertEqual([p for _, _, p in f.queue(rows)], ["I could not explain A.", "Stuck on B."])

    def test_reask_stages_one_three_seven_days_and_a_missed_stage_folds_forward(self):
        q, D = [(WAKE, "g", "I could not explain A.")], f.DAY_S
        self.assertEqual(f.due_gaps(q, {}, WAKE + 0.5 * D), [])
        self.assertEqual(f.due_gaps(q, {}, WAKE + 1.1 * D), [("g", "I could not explain A.", 1)])
        self.assertEqual(f.due_gaps(q, {"g": [1]}, WAKE + 2 * D), [])
        self.assertEqual(f.due_gaps(q, {"g": [1]}, WAKE + 3.1 * D)[0][2], 3)
        self.assertEqual(f.due_gaps(q, {}, WAKE + 8 * D)[0][2], 7)     # never asked: one re-ask, latest stage
        self.assertEqual(f.due_gaps(q, {"g": [1, 3, 7]}, WAKE + 30 * D), [])

    def test_record_keeps_only_delivered_prompts(self):
        m = f.load_mark("/nonexistent")
        p = f.Prompt("reask", "l", "w", "g", 3)
        held = f.record(m, p, WAKE, delivered=False)
        self.assertEqual((held["sent"], held["asked"], held["tried_at"]), ([], {}, WAKE))
        done = f.record(m, p, WAKE, delivered=True)
        self.assertEqual(done["sent"], [{"kind": "reask", "at": WAKE}])
        self.assertEqual(done["asked"], {"g": [3]})

    def test_chat_wake_is_the_first_message_after_a_quiet_gap(self):
        def before(times):
            return lambda t: max((x for x in times if x < t), default=None)
        msgs = [WAKE - 10 * H, WAKE - 9.5 * H, WAKE, WAKE + H, WAKE + 1.5 * H, WAKE + 5 * H]
        self.assertEqual(f.chat_wake(before(msgs), WAKE + 6 * H), WAKE)   # a gap under four hours is the same day
        self.assertEqual(f.chat_wake(before([WAKE]), WAKE + H), WAKE)      # the only message ever
        self.assertIsNone(f.chat_wake(before([]), WAKE))
        self.assertIsNone(f.chat_wake(before([WAKE - 21 * H]), WAKE))       # too old to be today's wake

    def test_topics_from_config_else_the_shipped_seeds(self):
        self.assertEqual(f.topics({"feynman_topics": ["chess endgames", 3, " "]}), ["chess endgames"])
        seeds = f.topics({})
        self.assertGreaterEqual(len(seeds), 6)
        self.assertEqual(f.topic_for(seeds, WAKE), f.topic_for(seeds, WAKE + 60))


class StateDir(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_plan_rolls_the_day_on_a_new_wake_and_waits_after_an_undelivered_try(self):
        f.save_mark(self.dir, {"wake_at": WAKE - f.DAY_S, "sent": [{"kind": "replay", "at": WAKE - 9 * H}],
                               "tried_at": None, "asked": {}, "chat": {}})
        p, mark, wake = f.plan(self.dir, WAKE + 0.3 * H, inputs=inputs())
        self.assertEqual((p.kind, mark["sent"], wake), ("pretest", [], WAKE))
        f.save_mark(self.dir, f.record(mark, p, WAKE + 0.3 * H, delivered=False))
        self.assertIsNone(f.plan(self.dir, WAKE + 0.5 * H, inputs=inputs())[0])
        self.assertEqual(f.plan(self.dir, WAKE + 1.4 * H, inputs=inputs())[0].kind, "pretest")
        self.assertEqual(stat.S_IMODE(os.stat(self.dir / f.MARK_FILE).st_mode), 0o600)

    def test_plan_reasks_a_gap_named_in_yesterdays_answer(self):
        caps = [{"at": iso(WAKE - 1.2 * f.DAY_S), "kind": "feynman", "text": "I could not explain the OODA loop."}]
        f.save_mark(self.dir, {"wake_at": WAKE, "sent": [{"kind": "pretest", "at": WAKE}], "asked": {}, "chat": {}})
        p = f.plan(self.dir, WAKE + 2 * H, inputs=inputs(captures=caps, newest=WAKE + 2 * H))[0]
        self.assertEqual(p.kind, "reask")
        self.assertIn("the OODA loop", p.line)

    def test_plan_opens_the_night_on_a_wind_down_event(self):
        self.assertEqual(f.plan(self.dir, WAKE + 10 * H, inputs=inputs(winds=[WAKE + 9.9 * H]))[0].kind, "replay")

    def test_reply_later_records_nothing_and_an_answer_keeps_its_gaps(self):
        self.assertIsNone(f.reply(self.dir, "Later", WAKE)["value"])
        self.assertIsNone(f.reply(self.dir, "Voice", WAKE)["value"])
        self.assertFalse((self.dir / "captures.jsonl").exists())
        f.reply(self.dir, "Sleep pressure is adenosine. I couldn't explain why caffeine wears off.", WAKE)
        row = json.loads((self.dir / "captures.jsonl").read_text().splitlines()[0])
        self.assertEqual(row["kind"], "feynman")
        self.assertEqual(row["unknowns"], ["I couldn't explain why caffeine wears off."])

    def test_tool_is_digit_free_words_and_phrases_need_raw(self):
        f.reply(self.dir, "I could not explain A. Stuck on B.", WAKE)
        f.save_mark(self.dir, {"wake_at": WAKE, "sent": [{"kind": "pretest", "at": WAKE}], "asked": {}, "chat": {}})
        out = f.tool(self.dir, WAKE + 2 * f.DAY_S)
        v = out["value"]
        self.assertEqual((v["today"], v["gaps"], v["owed_now"]),
                         ("pretest so far today", "two named gaps", "two due for a re-ask"))
        self.assertNotIn("gap_phrases", v)
        self.assertIsNone(re.search(r"\d", json.dumps(v)))
        self.assertEqual(f.tool(self.dir, WAKE, raw=True)["value"]["gap_phrases"],
                         ["I could not explain A.", "Stuck on B."])

    def test_bin_dry_run_writes_nothing(self):
        state = self.dir / "state"
        state.mkdir()
        cfg = self.dir / "config.json"
        cfg.write_text(json.dumps({"state": str(state)}))
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "limitless-feynman")],
                           env=child_env(LIMITLESS_CONFIG=str(cfg), LIMITLESS_STATE=str(state)),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("feynman: nothing due (no wake seen)"), r.stdout)
        self.assertEqual(list(state.iterdir()), [])


class CoachLane(unittest.TestCase):
    def test_coach_has_its_own_cap_and_never_takes_a_decision_slot(self):
        full = [{"t": WAKE - i, "k": f"d{i}"} for i in range(g.DAILY_CAP)]
        self.assertEqual(g.decide("limitless", "q", "b", g.COACH, WAKE, full, False, once_key="a"), "send")
        coach = [{"t": WAKE - i, "k": "same", "cls": g.COACH} for i in range(g.COACH_CAP)]
        self.assertEqual(g.decide("limitless", "q", "b", g.COACH, WAKE, coach, False, once_key="z"), "cap")
        self.assertEqual(g.decide("x", "t", "b", "decision", WAKE, coach, False), "send")

    def test_coach_repeats_its_words_under_a_new_once_key_but_not_the_same_key(self):
        sent = [{"t": WAKE - 60, "k": g.key("q", "b"), "cls": g.COACH, "once": "feynman:x:1:explain"}]
        self.assertEqual(g.decide("limitless", "q", "b", g.COACH, WAKE, sent, False,
                                  once_key="feynman:x:2:explain"), "send")
        self.assertNotEqual(g.decide("limitless", "q", "b", g.COACH, WAKE, sent, False,
                                     once_key="feynman:x:1:explain"), "send")


if __name__ == "__main__":
    unittest.main()
