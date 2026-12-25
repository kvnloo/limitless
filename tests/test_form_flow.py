"""Form wiring replay: a recorded day (a focus block, a logged Form workout) gives exactly one workout offer at
the focus end, and a form cue locks as an N-of-1 experiment that limitless_experiment reads back.

Synthetic data only: a made-up work app in a synthetic ActivityWatch DB, a fake Form backend, epoch times picked for
the test. Nothing reads the clock, no network, and push is a fake that records its calls.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from limitless import form_flow, jobs, jobs_runner, one_tap, prediction, tools  # noqa: E402
from limitless.state_reader import StateReader  # noqa: E402
from test_flow_week import make_db  # noqa: E402

UTC = timezone.utc
DAY = date(2033, 5, 18)
M, H = 60.0, 3600.0
T0 = datetime(2033, 5, 18, 0, 0, tzinfo=UTC).timestamp()
BLOCK = (T0 + 13 * H, T0 + 14.5 * H)           # the focus block of the recorded day
AFTER = T0 + 14.5 * H + 10 * M                  # the block has ended
DURING = T0 + 14.5 * H - 2 * M                  # the block is still going
TITLE = form_flow.TITLE


def analysis(check, text, status="red", vl=12.0):
    return {"status": "ok", "cues": [{"check": check, "status": status, "value": 1.0, "text": text, "reps": [1, 2]}],
            "set": {"rep_count": 5, "velocity_loss_pct": vl}}


def wset(i, ex, reps, a):
    return {"id": f"s{i}", "exercise_id": ex, "position": i, "reps": reps, "load_kg": 80.0, "status": "done",
            "analysis": a}


def workout(wid, day, sets):
    return {"id": wid, "title": "Legs", "started_at": f"2033-05-{day:02d}T08:00:00+00:00",
            "ended_at": f"2033-05-{day:02d}T09:00:00+00:00", "sets": sets}


# last week's session, newest first: front squat was trained longest ago and carries the cue; back squat is newer
FORM = [workout("w2", 16, [wset(1, "back_squat", 5, analysis("depth", "Sit deeper: hips 4 cm above parallel", "yellow"))] * 3),
        workout("w1", 11, [wset(2, "front_squat", 5, analysis("elbows", "Elbows up: they dropped to 40 degrees")),
                           wset(3, "front_squat", 5, analysis("elbows", "Elbows up: they dropped to 40 degrees")),
                           wset(4, "front_squat", 5, analysis("elbows", "Elbows up: they dropped to 40 degrees"))])]


class FakeForm:
    def __init__(self, ws=None):
        self.ws, self.reads = FORM if ws is None else ws, 0

    def workouts(self, limit=30):
        self.reads += 1
        return self.ws

    def analysis(self, set_id):
        return None


class FakePush:
    def __init__(self, result="telegram"):
        self.result, self.calls = result, []

    def __call__(self, title, body, once=None, why=None):
        self.calls.append({"title": title, "body": body, "once": once, "why": why})
        return self.result


class Pure(unittest.TestCase):
    def test_suggestion_is_one_line_with_the_top_cue_and_no_number(self):
        s = form_flow.suggest(FORM)
        self.assertEqual(s["exercise_id"], "front_squat")
        self.assertEqual(form_flow.line(s), "3x5 front squat \u2014 fix: elbows up")

    def test_a_cue_naming_a_drug_or_a_dose_is_dropped(self):
        self.assertIsNone(form_flow.cue_words("Take creatine: before you squat"))
        self.assertIsNone(form_flow.cue_words("Add 5 kg: more load"))
        self.assertEqual(form_flow.cue_words("Brace harder: ribs down"), "brace harder")

    def test_no_analysed_cue_means_no_suggestion(self):
        bare = [workout("w", 11, [dict(wset(1, "front_squat", 5, None), status="logged")])]
        self.assertIsNone(form_flow.suggest(bare))
        self.assertIsNone(form_flow.suggest([]))

    def test_body_is_one_tap_and_digit_free_but_for_the_scheme(self):
        b = form_flow.body(form_flow.suggest(FORM))
        self.assertTrue(one_tap.is_one_tap(b))
        self.assertEqual(b.splitlines()[-1], "Reply: Experiment / Later")
        self.assertNotRegex(b.splitlines()[1] + b.splitlines()[2], r"\d")
        self.assertNotRegex(b, r"(?i)\b(kg|mg|dose|supplement)\b")


class Replay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.st = self.root / "state"
        self.st.mkdir()
        self.db = self.root / "aw.db"
        self.cfg = self.root / "config.json"
        self.cfg.write_text(json.dumps({"flow_work_apps": ["editor"], "form_url": "http://127.0.0.1:1"}))
        self.env = {"LIMITLESS_CONFIG": str(self.cfg), "LIMITLESS_AW_DB": str(self.db)}
        make_db(self.db, spans=[(BLOCK[0], BLOCK[1], "editor")])
        self.form = FakeForm()

    def tearDown(self):
        self.tmp.cleanup()

    def run_job(self, now=AFTER, push=None, dry_run=False, form=None):
        return form_flow.run(self.st, now, push=push, dry_run=dry_run, env=self.env, home=self.root, tz=UTC,
                             source=form or self.form, today=datetime.fromtimestamp(now, UTC).date())

    def digest(self, readiness):
        at = datetime.fromtimestamp(T0 + 7 * H, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        row = {"date": "2033-05-18", "at": at,
               "metrics": {"sleep_h": {"value": 7.5, "modality": "proxy"},
                           "readiness": {"value": readiness, "modality": "imported"}}}
        (self.st / "digests.jsonl").write_text(json.dumps(row) + "\n")

    def test_replay_the_day_gives_exactly_one_suggestion_at_the_focus_end(self):
        push = FakePush()
        # while the block is going: held, nothing sent, Form not even read
        held = self.run_job(DURING, push)
        self.assertEqual(held["action"], jobs.HOLD)
        self.assertEqual(push.calls, [])
        # the block ended: one suggestion
        row = self.run_job(AFTER, push)
        self.assertEqual(row["action"], jobs.DELIVER, row)
        self.assertEqual(len(push.calls), 1)
        call = push.calls[0]
        self.assertEqual(call["title"], TITLE)
        self.assertEqual(call["body"].splitlines()[0], "3x5 front squat \u2014 fix: elbows up")
        self.assertIn("focus", call["why"])
        # later in the same day, even in a fresh pass: no second suggestion
        again = self.run_job(AFTER + 5 * M, push)
        self.assertNotEqual(again["action"], jobs.DELIVER)
        self.assertEqual(len(push.calls), 1)
        sent = [json.loads(ln) for ln in (self.st / jobs_runner.SENT_LOG).read_text().splitlines()]
        self.assertEqual([s["job"] for s in sent], ["form_workout"])

    def test_it_runs_inside_the_full_pass_once_and_nothing_before_the_block_ends(self):
        push = FakePush()
        with mock.patch.object(form_flow, "source_from_config", lambda env=None, home=None: self.form):
            rows = jobs_runner.run_once(self.st, AFTER, push=push, dry_run=False, env=self.env, home=self.root,
                                        tz=UTC, today=DAY)
        self.assertEqual([r["job"] for r in rows].count(TITLE), 1)
        self.assertEqual([c["title"] for c in push.calls].count(TITLE), 1)

    def test_dry_run_names_the_suggestion_and_sends_nothing(self):
        push = FakePush()
        row = self.run_job(AFTER, push, dry_run=True)
        self.assertEqual(row["action"], jobs.DELIVER)
        self.assertIn("3x5 front squat", row["reason"])
        self.assertEqual(push.calls, [])
        self.assertFalse((self.st / jobs_runner.SENT_LOG).exists())

    def test_poor_recovery_skips_the_suggestion(self):
        self.digest(27)
        push = FakePush()
        row = self.run_job(AFTER, push)
        self.assertEqual(row["action"], jobs.DROP)
        self.assertIn("poor recovery", row["reason"])
        self.assertEqual(push.calls, [])

    def test_good_recovery_allows_it_and_unknown_recovery_never_blocks(self):
        self.digest(80)
        self.assertEqual(self.run_job(AFTER, FakePush(), dry_run=True)["action"], jobs.DELIVER)
        (self.st / "digests.jsonl").unlink()
        row = self.run_job(AFTER, FakePush(), dry_run=True)
        self.assertEqual(row["action"], jobs.DELIVER)

    def test_a_workout_already_logged_today_is_not_followed_by_another_offer(self):
        today_w = workout("w3", 18, [wset(5, "front_squat", 5, analysis("elbows", "Elbows up: x"))])
        push = FakePush()
        row = self.run_job(AFTER, push, form=FakeForm([today_w] + FORM))
        self.assertEqual(row["action"], jobs.DROP)
        self.assertIn("already logged", row["reason"])
        self.assertEqual(push.calls, [])

    def test_form_unreachable_is_unknown_not_a_guess(self):
        class Down(FakeForm):
            def workouts(self, limit=30):
                return None
        push = FakePush()
        row = self.run_job(AFTER, push, form=Down())
        self.assertEqual(row["action"], jobs.DROP)
        self.assertIn("unknown", row["reason"])
        self.assertEqual(push.calls, [])

    def test_no_form_url_means_no_row(self):
        self.cfg.write_text(json.dumps({"flow_work_apps": ["editor"]}))
        self.assertIsNone(form_flow.run(self.st, AFTER, env=self.env, home=self.root, tz=UTC))

    def test_an_ended_block_from_yesterday_is_not_offered(self):
        self.assertNotEqual(self.run_job(AFTER + 3 * H, FakePush(), dry_run=True)["action"], jobs.DELIVER)

    def test_quiet_from_kevin_push_drops_it(self):
        push = FakePush("log (quiet: until morning)")
        row = self.run_job(AFTER, push)
        self.assertEqual(row["action"], jobs.DROP)
        self.assertFalse((self.st / jobs_runner.SENT_LOG).exists())


class Experiment(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def offer(self):
        form_flow.write_mark(self.st, form_flow.suggest(FORM), AFTER - 600, AFTER)

    def test_nothing_is_locked_without_a_yes(self):
        self.offer()
        r = form_flow.lock_offer(self.st, DAY, AFTER)
        self.assertEqual(r["action"], prediction.WOULD_LOCK, r)
        self.assertEqual(prediction.locked(self.st, DAY.isoformat()), None)

    def test_a_form_cue_locks_and_limitless_experiment_reads_it_back(self):
        self.offer()
        r = form_flow.lock_offer(self.st, DAY, AFTER, confirm=True)
        self.assertEqual(r["action"], prediction.LOCKED, r)
        got = prediction.locked(self.st, DAY.isoformat())
        self.assertIn("elbows up", got["text"])
        view = tools.experiment(self.st, AFTER, DAY, raw=True)
        self.assertIn("elbows up", json.dumps(view))
        # a second lock for the same week is refused: a prediction is never rewritten
        again = form_flow.lock_offer(self.st, DAY, AFTER, confirm=True)
        self.assertEqual(again["action"], prediction.REFUSED)

    def test_the_flow_bot_path_experiment_tool_shows_the_offer_and_habit_predict_locks_it(self):
        self.offer()
        view = tools.experiment(self.st, AFTER, DAY)
        fo = view["form_offer"]
        self.assertEqual((fo["exercise"], fo["cue"]), ("front squat", "elbows up"))
        self.assertNotIn("text", json.dumps(view["value"]))        # the value stays words; the offer rides beside it
        a = fo["predict"]
        r = tools.habit_predict(self.st, a["text"], a["metric"], a["direction"], DAY, AFTER, confirm=True,
                                falsifier=a["falsifier"])
        self.assertEqual(r["value"]["action"], prediction.LOCKED, r)
        after = tools.experiment(self.st, AFTER, DAY, raw=True)
        self.assertNotIn("form_offer", after)                       # locked: never rewritten, no second offer
        self.assertIn("elbows up", after["value"]["prediction"]["text"])

    def test_no_offer_no_experiment(self):
        r = form_flow.lock_offer(self.st, DAY, AFTER, confirm=True)
        self.assertEqual(r["action"], prediction.REFUSED)

    def test_the_prediction_is_a_habit_never_something_taken(self):
        self.offer()
        a = form_flow.experiment_args(form_flow.load_mark(self.st))
        self.assertFalse(prediction._NOT_A_HABIT.search(a["text"] + " " + a["falsifier"]))
        self.assertNotRegex(a["text"], r"\d")

    def test_cue_readout_says_lower_higher_or_unknown_in_words(self):
        def w(day, vl):
            return workout(f"w{day}", day, [wset(day, "front_squat", 5, analysis("elbows", "Elbows up: x", vl=vl))] * 2)
        ws = [w(11, 15.0), w(10, 14.0)]
        self.assertEqual(form_flow.cue_readout(ws, "front_squat", date(2033, 5, 18), UTC), "unknown")
        ws = [w(19, 6.0), w(18, 7.0), w(11, 15.0), w(10, 14.0)]
        self.assertEqual(form_flow.cue_readout(ws, "front_squat", date(2033, 5, 18), UTC), "lower")
        self.assertEqual(form_flow.cue_readout(ws, "back_squat", date(2033, 5, 18), UTC), "unknown")


if __name__ == "__main__":
    unittest.main()
