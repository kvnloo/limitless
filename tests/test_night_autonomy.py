"""Night autonomy: the Sleep mode push ingest, autonomy state and card line, the night queue tool, the one Night
run card and the wake brief count. Synthetic fixtures only; no real board, gateway or phone."""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_plugin import FakeCtx, load_plugin  # noqa: E402

from limitless import autonomy, doctor, night_queue, overnight, plugin, sleep_ingest, sleepmode  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
INGEST = ROOT / "bin" / "limitless-sleep-ingest"
NOW = 2_000_000_000.0
H = 3600.0
ON, OFF = json.dumps({"on": True, "source": "phone"}), json.dumps({"on": False, "source": "phone"})


def rows(st: Path) -> list:
    p = st / sleepmode.FILE
    return [json.loads(ln) for ln in p.read_text().splitlines()] if p.exists() else []


def put(st: Path, *rs) -> None:
    with open(st / sleepmode.FILE, "w") as f:
        for r in rs:
            f.write(json.dumps(r) + "\n")


class FakeKanban:
    """`hermes kanban create` as a stand-in: one id per idempotency key, like the real board."""

    def __init__(self):
        self.calls, self.by_key = [], {}

    def __call__(self, cmd, env=None, **kw):
        self.calls.append((cmd, dict(env or {})))
        k = cmd[cmd.index("--idempotency-key") + 1]
        self.by_key.setdefault(k, f"t_{len(self.by_key) + 1:08x}")
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"id": self.by_key[k]}), "")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = Path(self.tmp.name)
        self.env = {"LIMITLESS_STATE": str(self.st)}

    def tearDown(self):
        self.tmp.cleanup()


class Ingest(Base):
    """(a) dedupe and [SILENT]; the push row contract."""

    def test_dry_run_writes_nothing(self):
        lines = sleep_ingest.ingest(self.st, ON, NOW, write=False, env=self.env, run=FakeKanban())
        self.assertEqual(rows(self.st), [])
        self.assertFalse((self.st / sleepmode.POLL_FILE).exists())
        self.assertFalse((self.st / night_queue.QUEUE_FILE).exists())
        self.assertIn("dry run", lines[-1])

    def test_write_appends_one_push_row_and_the_poll(self):
        sleep_ingest.ingest(self.st, json.dumps({"on": True, "rule": "r1", "source": "phone"}), NOW, write=True,
                            env=self.env, run=FakeKanban())
        self.assertEqual(rows(self.st), [{"at": night_queue.iso(NOW), "on": True, "source": "push", "rule": "r1"}])
        poll = json.loads((self.st / sleepmode.POLL_FILE).read_text())
        self.assertTrue(poll["ok"])

    def test_same_state_repeat_is_deduped(self):
        run = FakeKanban()
        for t in (NOW, NOW + 60, NOW + 120):
            sleep_ingest.ingest(self.st, ON, t, write=True, env=self.env, run=run)
        sleep_ingest.ingest(self.st, OFF, NOW + 7 * H, write=True, env=self.env, run=run)
        sleep_ingest.ingest(self.st, OFF, NOW + 8 * H, write=True, env=self.env, run=run)
        self.assertEqual([r["on"] for r in rows(self.st)], [True, False])

    def test_bad_payload_is_refused(self):
        for bad in ("", "nope", "[]", '{"on": "yes"}', '{"on": true, "rule": 3}'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sleep_ingest.payload(bad)

    def test_cli_prints_only_silent_and_dedupes(self):
        fake = self.st / "fake-hermes"
        fake.write_text("#!/bin/sh\necho '{\"id\": \"t_fake\"}'\n")
        fake.chmod(0o755)
        kw = {"LIMITLESS_STATE": str(self.st), "LIMITLESS_HERMES_BIN": str(fake)}
        outs = [subprocess.run([sys.executable, str(INGEST), "--write"], input=ON, env=hermetic_env.child_env(**kw),
                               capture_output=True, text=True, timeout=30) for _ in range(2)]
        for r in outs:
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, "[SILENT]\n")
        self.assertEqual(len(rows(self.st)), 1)
        self.assertIn("unchanged", outs[1].stderr)
        bad = subprocess.run([sys.executable, str(INGEST)], input="garbage", env=hermetic_env.child_env(**kw),
                             capture_output=True,
                             text=True, timeout=30)
        self.assertEqual((bad.returncode, bad.stdout), (0, "[SILENT]\n"))
        self.assertIn("ignored", bad.stderr)


class Freshness(Base):
    """Push rows count fresh until the next row or NIGHT_H; poller rows keep POLL_FRESH_S."""

    def test_push_row_is_fresh_without_a_poll(self):
        put(self.st, {"at": night_queue.iso(NOW - 3 * H), "on": True, "source": "push"})
        p = self.st / sleepmode.FILE
        self.assertTrue(sleepmode.poll_fresh(p, NOW))
        self.assertFalse(sleepmode.poll_fresh(p, NOW - 3 * H + sleepmode.NIGHT_H * H + 60))

    def test_poller_row_still_needs_the_poll(self):
        put(self.st, {"at": night_queue.iso(NOW - 3 * H), "on": True})
        self.assertFalse(sleepmode.poll_fresh(self.st / sleepmode.FILE, NOW))
        (self.st / sleepmode.POLL_FILE).write_text(json.dumps({"at": night_queue.iso(NOW - 60), "ok": True}))
        self.assertTrue(sleepmode.poll_fresh(self.st / sleepmode.FILE, NOW))


class Autonomy(Base):
    """(b) on / off / left_on / NIGHT_H / unknown."""

    def state(self):
        return autonomy.current(self.st, NOW, self.env)["state"]

    def test_no_file_is_unknown(self):
        self.assertEqual(self.state(), "unknown")

    def test_on_is_autonomous(self):
        put(self.st, {"at": night_queue.iso(NOW - 2 * H), "on": True, "source": "push"})
        self.assertEqual(self.state(), "autonomous")

    def test_off_is_normal(self):
        put(self.st, {"at": night_queue.iso(NOW - 9 * H), "on": True}, {"at": night_queue.iso(NOW - H), "on": False})
        self.assertEqual(self.state(), "normal")

    def test_left_on_is_normal(self):
        put(self.st, {"at": night_queue.iso(NOW - 30 * H), "on": True},
            {"at": night_queue.iso(NOW - H), "on": False, "left_on": "seen up"})
        self.assertEqual(self.state(), "normal")

    def test_older_than_a_night_is_normal(self):
        put(self.st, {"at": night_queue.iso(NOW - sleepmode.NIGHT_H * H - 60), "on": True})
        self.assertEqual(self.state(), "normal")
        put(self.st, {"at": night_queue.iso(NOW - sleepmode.NIGHT_H * H + 60), "on": True})
        self.assertEqual(self.state(), "autonomous")

    def test_future_row_is_unknown(self):
        put(self.st, {"at": night_queue.iso(NOW + H), "on": True})
        self.assertEqual(self.state(), "unknown")

    def test_tool_through_the_plugin_handler(self):
        put(self.st, {"at": night_queue.iso(NOW - 2 * H), "on": True, "source": "push"})
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(time, "time", return_value=NOW):
            out = json.loads(plugin._handler(plugin.TOOLS["limitless_autonomy"][1], "limitless_autonomy")({}))
        self.assertEqual(out["value"]["state"], "autonomous")
        self.assertEqual(out["value"]["source"], "push")
        self.assertEqual(out["value"]["line"], autonomy.LINE)
        self.assertEqual(list(self.st.iterdir()), [self.st / sleepmode.FILE])   # read-only: nothing new

    def test_line_is_digit_free_and_exact(self):
        self.assertFalse(any(c.isdigit() for c in autonomy.LINE))
        self.assertEqual(autonomy.LINE, "Owner asleep: autonomous. Decide reversible steps yourself and don't ask; "
                                        "park material asks for the wake brief; work the night queue top-down.")


class CardLine(Base):
    """(e) the line is on every turn while autonomous, even off-domain; nothing while awake."""

    def setUp(self):
        super().setUp()
        cfg = self.st / "config.json"
        cfg.write_text(json.dumps({"state": str(self.st)}))
        with mock.patch.dict(os.environ, {"LIMITLESS_CONFIG": str(cfg)}, clear=True):
            self.ctx = FakeCtx()
            load_plugin().register(self.ctx)
        self.env["LIMITLESS_CONFIG"] = str(cfg)

    def turn(self, msg):
        kw = dict(session_id="s", user_message=msg, conversation_history=[], is_first_turn=False, model="m",
                  platform="cli", sender_id="u")
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(time, "time", return_value=NOW):
            return [h(**kw) for h in self.ctx.hooks["pre_llm_call"]]

    def test_unrelated_domain_turn_carries_the_line_while_autonomous(self):
        put(self.st, {"at": night_queue.iso(NOW - 2 * H), "on": True, "source": "push"})
        got = self.turn("refactor the kanban dispatcher retry loop")
        self.assertIn({"context": "[limitless] " + autonomy.LINE}, got)
        self.assertEqual(got[:2], [None, None])   # the card and catch-up stay domain-scoped

    def test_awake_turn_has_no_line(self):
        put(self.st, {"at": night_queue.iso(NOW - H), "on": False, "source": "push"})
        self.assertNotIn({"context": autonomy.CONTEXT}, self.turn("refactor the kanban dispatcher"))

    def test_broken_file_is_no_line_never_an_error(self):
        (self.st / sleepmode.FILE).write_bytes(b"\xff\xfe not json")
        self.assertNotIn({"context": autonomy.CONTEXT}, self.turn("anything"))

    def test_background_turns_get_no_line(self):
        put(self.st, {"at": night_queue.iso(NOW - 2 * H), "on": True, "source": "push"})
        hook = self.ctx.hooks["pre_llm_call"][2]
        base = dict(session_id="s", user_message="work", conversation_history=[], is_first_turn=False, model="m",
                    sender_id="u")
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(time, "time", return_value=NOW):
            for plat in ("cron", "subagent", "kanban", "oneshot"):
                self.assertIsNone(hook(platform=plat, **base), plat)
            with mock.patch.dict(os.environ, {"HERMES_SESSION_SOURCE": "kanban"}):   # a worker hosted as cli
                self.assertIsNone(hook(platform="cli", **base))
            self.assertEqual(hook(platform="cli", **base), {"context": autonomy.CONTEXT})

    def test_context_is_labeled_limitless(self):
        self.assertTrue(autonomy.CONTEXT.startswith("[limitless] Owner asleep: autonomous."))
        self.assertEqual(len(autonomy.CONTEXT.encode()), len(autonomy.LINE.encode()) + len("[limitless] "))


class Queue(Base):
    """(c) add / move / drop, the confirm gate, atomic 0600, the priorities fallback."""

    def call(self, args, fallback=None):
        return night_queue.tool(self.st, args, NOW, fallback)

    def test_list_is_the_default_and_empty_falls_back(self):
        out = self.call({}, fallback=lambda: "sleep: not met")
        self.assertEqual(out["value"]["items"], [])
        self.assertEqual(out["value"]["fallback"], "sleep: not met")
        self.assertFalse((self.st / night_queue.QUEUE_FILE).exists())

    def test_write_without_confirm_changes_nothing(self):
        out = self.call({"action": "add", "text": "ship the voice fix"})
        self.assertFalse(out["value"]["did"]["written"])
        self.assertIn("confirm", out["value"]["did"]["needs"])
        self.assertFalse((self.st / night_queue.QUEUE_FILE).exists())
        self.call({"action": "add", "text": "x", "confirm": "yes"})   # only true counts
        self.assertFalse((self.st / night_queue.QUEUE_FILE).exists())

    def test_add_move_drop(self):
        a = self.call({"action": "add", "text": "  ship the voice fix ", "confirm": True})["value"]["did"]["item"]
        b = self.call({"action": "add", "text": "Review PR backlog", "confirm": True})["value"]["did"]["item"]
        c = self.call({"action": "add", "text": "memv3 lean tests", "position": 1, "confirm": True})
        c = c["value"]["did"]["item"]
        texts = lambda: [i["text"] for i in self.call({})["value"]["items"]]  # noqa: E731
        self.assertEqual(texts(), ["memv3 lean tests", "ship the voice fix", "Review PR backlog"])
        self.assertEqual(a["text"], "ship the voice fix")
        self.call({"action": "move", "id": b["id"], "position": 1, "confirm": True})
        self.assertEqual(texts(), ["Review PR backlog", "memv3 lean tests", "ship the voice fix"])
        self.call({"action": "drop", "id": c["id"], "confirm": True})
        self.assertEqual(texts(), ["Review PR backlog", "ship the voice fix"])
        dropped = [i for i in night_queue.load(self.st)["items"] if i["status"] == "dropped"]
        self.assertEqual([i["id"] for i in dropped], [c["id"]])
        mode = stat.S_IMODE((self.st / night_queue.QUEUE_FILE).stat().st_mode)
        self.assertEqual(mode, 0o600)
        self.assertEqual([p.name for p in self.st.iterdir()], [night_queue.QUEUE_FILE])   # no temp left

    def test_unknown_id_and_empty_text_are_reasons(self):
        self.assertIsNone(self.call({"action": "move", "id": "nope", "position": 1, "confirm": True})["value"])
        self.assertIsNone(self.call({"action": "add", "text": " ", "confirm": True})["value"])
        self.assertIsNone(self.call({"action": "purge"})["value"])

    def test_tool_through_the_plugin_handler(self):
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(time, "time", return_value=NOW):
            h = plugin._handler(plugin.TOOLS["limitless_night_queue"][1], "limitless_night_queue")
            out = json.loads(h({"action": "add", "text": "focus on the z0live latency", "confirm": True}))
            listed = json.loads(h({}))
        self.assertTrue(out["value"]["did"]["written"])
        self.assertEqual([i["text"] for i in listed["value"]["items"]], ["focus on the z0live latency"])


class Dispatch(Base):
    """(d) one card per night unless new work is queued; off creates nothing."""

    def setUp(self):
        super().setUp()
        self.addCleanup(time.tzset)
        tz = mock.patch.dict(os.environ, TZ="UTC0")
        tz.start()
        self.addCleanup(tz.stop)
        time.tzset()
        self.run_card = FakeKanban()

    def push(self, payload, at):
        return sleep_ingest.ingest(self.st, payload, datetime.fromisoformat(at).timestamp(),
                                   write=True, env=self.env, run=self.run_card)

    def test_overnight_wakeup_reuses_original_card(self):
        start = "2033-05-17T23:00"
        self.push(ON, start)
        self.push(OFF, "2033-05-18T02:00")
        out = self.push(ON, "2033-05-18T04:00")
        self.assertEqual(len(self.run_card.calls), 1)
        self.assertTrue(any("reusing card" in line for line in out))

        # Even a longer wake-up and a second reactivation use the first key and count from its start.
        self.push(OFF, "2033-05-18T04:30")
        self.push(ON, "2033-05-18T09:00")
        self.assertEqual(len(self.run_card.calls), 1)
        first = datetime.fromisoformat(start).timestamp()
        with mock.patch.object(night_queue, "child_counts", return_value={}) as counts:
            night_queue.night_counts(self.st, datetime(2033, 5, 18, 10).timestamp(), self.env)
        self.assertEqual(counts.call_args[0][1:], (night_queue.key(first), first))

    def test_next_night_gets_its_own_card_after_a_chain_of_toggles(self):
        for payload, at in ((ON, "2033-05-17T23:00"), (OFF, "2033-05-18T02:00"),
                            (ON, "2033-05-18T04:00"), (OFF, "2033-05-18T05:00"),
                            (ON, "2033-05-18T09:00"), (OFF, "2033-05-18T22:59")):
            self.push(payload, at)
        self.assertEqual(len(self.run_card.calls), 1)
        self.push(ON, "2033-05-18T23:00")
        self.assertEqual(len(self.run_card.calls), 2)

    def test_afternoon_nap_is_separate_from_both_nights(self):
        for payload, at in ((ON, "2033-05-18T11:00"), (OFF, "2033-05-18T11:59"),
                            (ON, "2033-05-18T12:01"), (OFF, "2033-05-18T12:30"),
                            (ON, "2033-05-18T17:55"), (OFF, "2033-05-18T17:59"),
                            (ON, "2033-05-18T18:00")):
            self.push(payload, at)
        self.assertEqual(len(self.run_card.calls), 4)

    def test_fall_back_night_uses_local_dates_not_utc_or_elapsed_hours(self):
        with mock.patch.dict(os.environ, TZ="America/Chicago"):
            time.tzset()
            self.push(ON, "2033-11-05T23:00-05:00")
            self.push(OFF, "2033-11-06T01:30-05:00")
            self.push(ON, "2033-11-06T04:00-06:00")
            self.assertEqual(len(self.run_card.calls), 1)
            self.push(OFF, "2033-11-06T06:00-06:00")
            self.push(ON, "2033-11-06T23:00-06:00")
            self.assertEqual(len(self.run_card.calls), 2)

    def test_missing_off_does_not_create_a_duplicate_or_a_fresh_activation(self):
        self.push(ON, "2033-05-17T23:00")
        self.push(ON, "2033-05-18T04:00")
        self.push(ON, "2033-05-18T23:00")  # stale activation; ingest cannot infer an off
        self.assertEqual(len(self.run_card.calls), 1)
        self.push(OFF, "2033-05-18T23:01")
        self.push(ON, "2033-05-18T23:02")
        self.assertEqual(len(self.run_card.calls), 2)

    def test_legacy_state_without_creation_time_or_alias_reuses_activation_key(self):
        first = datetime(2033, 5, 17, 23).timestamp()
        put(self.st, {"at": first, "on": True})
        night_queue.save(self.st, {"items": [], "night": {"key": night_queue.key(first), "card": "t_old"}})
        self.push(OFF, "2033-05-18T02:00")
        self.push(ON, "2033-05-18T04:00")
        self.assertEqual(len(self.run_card.calls), 0)
        self.assertEqual(night_queue.load(self.st)["night"]["card"], "t_old")

    def test_two_on_rows_in_one_activation_make_one_card(self):
        night_queue.add(self.st, "first thing", NOW - H)
        night_queue.add(self.st, "second thing", NOW - H)
        run = FakeKanban()
        env = dict(self.env, HERMES_KANBAN_TASK="t_parent", HERMES_KANBAN_WORKSPACE="/w",
                   HERMES_DELEGATED_CHILD_CONTEXT="1", PATH="/usr/bin")
        sleep_ingest.ingest(self.st, ON, NOW, write=True, env=env, run=run)
        # a poller on-row lands in the same activation, then the phone pushes on again
        with open(self.st / sleepmode.FILE, "a") as f:
            f.write(json.dumps({"at": night_queue.iso(NOW + 60), "on": True}) + "\n")
        sleep_ingest.ingest(self.st, ON, NOW + 120, write=True, env=env, run=run)
        self.assertEqual(len(run.calls), 1)
        cmd, child_env = run.calls[0]
        self.assertEqual(cmd[-1], night_queue.TITLE)
        self.assertEqual(cmd[cmd.index("--assignee") + 1], "tek")
        self.assertEqual(cmd[cmd.index("--idempotency-key") + 1], "night:" + night_queue.iso(NOW))
        self.assertIn("--goal", cmd)
        b = cmd[cmd.index("--body") + 1]
        self.assertLess(b.index("1. first thing"), b.index("2. second thing"))
        self.assertFalse([k for k in child_env if k.startswith("HERMES_KANBAN_")])
        self.assertNotIn("HERMES_DELEGATED_CHILD_CONTEXT", child_env)
        self.assertEqual(child_env["PATH"], "/usr/bin")
        data = night_queue.load(self.st)
        self.assertEqual(data["night"]["card"], "t_00000001")
        self.assertEqual({i["status"] for i in data["items"]}, {"dispatched"})

    def test_off_creates_nothing_and_a_new_night_makes_a_new_card(self):
        run = FakeKanban()
        sleep_ingest.ingest(self.st, OFF, NOW, write=True, env=self.env, run=run)
        self.assertEqual(run.calls, [])
        sleep_ingest.ingest(self.st, ON, NOW + H, write=True, env=self.env, run=run)
        sleep_ingest.ingest(self.st, OFF, NOW + 8 * H, write=True, env=self.env, run=run)
        sleep_ingest.ingest(self.st, ON, NOW + 24 * H, write=True, env=self.env, run=run)
        self.assertEqual(len(run.calls), 2)
        self.assertIn(night_queue.FALLBACK, run.calls[0][0][run.calls[0][0].index("--body") + 1])

    def test_a_quick_off_and_on_reuses_the_card(self):
        run = FakeKanban()
        for payload, at in ((ON, NOW), (OFF, NOW + 70), (ON, NOW + 2040)):
            out = sleep_ingest.ingest(self.st, payload, at, write=True, env=self.env, run=run)
        self.assertEqual(len(run.calls), 1)
        self.assertTrue(any("reusing card" in line for line in out))
        night = night_queue.load(self.st)["night"]
        self.assertEqual(night["key"], night_queue.key(NOW + 2040))
        self.assertEqual(night["card_key"], night_queue.key(NOW))   # the wake brief counts the first card
        with mock.patch.object(night_queue, "child_counts", return_value={}) as counts:
            night_queue.night_counts(self.st, NOW + 3000, self.env)
        self.assertEqual(counts.call_args[0][1:], (night_queue.key(NOW), NOW))

    def test_newly_queued_work_still_gets_its_own_card(self):
        run = FakeKanban()
        sleep_ingest.ingest(self.st, ON, NOW, write=True, env=self.env, run=run)
        sleep_ingest.ingest(self.st, OFF, NOW + 70, write=True, env=self.env, run=run)
        night_queue.add(self.st, "one more thing", NOW + 100)
        sleep_ingest.ingest(self.st, ON, NOW + 2040, write=True, env=self.env, run=run)
        self.assertEqual(len(run.calls), 2)

    def test_failed_create_is_retried_under_the_same_key(self):
        def broken(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, "", "boom")
        lines = sleep_ingest.ingest(self.st, ON, NOW, write=True, env=self.env, run=broken)
        self.assertIn("not created", lines[-1])
        run = FakeKanban()
        night_queue.dispatch(self.st, NOW, NOW + 60, self.env, run=run)
        self.assertEqual(run.calls[0][0][run.calls[0][0].index("--idempotency-key") + 1],
                         "night:" + night_queue.iso(NOW))

    def test_dry_run_creates_nothing(self):
        run = FakeKanban()
        sleep_ingest.ingest(self.st, ON, NOW, write=False, env=self.env, run=run)
        self.assertEqual(run.calls, [])

    def test_cli_strips_the_worker_fence(self):
        dump = self.st / "env.json"
        fake = self.st / "fake-hermes"
        fake.write_text("#!/bin/sh\nenv > '%s'\necho '{\"id\": \"t_fake\"}'\n" % dump)
        fake.chmod(0o755)
        r = subprocess.run([sys.executable, str(INGEST), "--write"], input=ON, capture_output=True, text=True,
                           timeout=30, env=hermetic_env.child_env(
                               LIMITLESS_STATE=str(self.st), LIMITLESS_HERMES_BIN=str(fake),
                               HERMES_KANBAN_TASK="t_x", HERMES_KANBAN_BOARD="b", HERMES_DELEGATED_CHILD_CONTEXT="1"))
        self.assertEqual(r.stdout, "[SILENT]\n", r.stderr)
        seen = dump.read_text()
        self.assertNotIn("HERMES_KANBAN_", seen)
        self.assertNotIn("HERMES_DELEGATED_CHILD_CONTEXT", seen)
        self.assertIn("created card t_fake", r.stderr)


class WakeBrief(Base):
    """6. the Overnight line counts the night card's children since activation start, in words."""

    def board(self, children):
        home = self.st / "home"
        (home / ".hermes").mkdir(parents=True)
        db = home / ".hermes" / "kanban.db"
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("CREATE TABLE tasks (id TEXT, status TEXT, idempotency_key TEXT, created_at INTEGER)")
            con.execute("CREATE TABLE task_links (parent_id TEXT, child_id TEXT)")
            con.execute("INSERT INTO tasks VALUES ('t_n', 'running', ?, ?)",
                        (night_queue.key(NOW - 8 * H), int(NOW - 8 * H)))
            for n, (status, at) in enumerate(children):
                con.execute("INSERT INTO tasks VALUES (?, ?, NULL, ?)", (f"c{n}", status, int(at)))
                con.execute("INSERT INTO task_links VALUES ('t_n', ?)", (f"c{n}",))
        return home

    def test_counts_children_since_activation_in_words(self):
        put(self.st, {"at": night_queue.iso(NOW - 8 * H), "on": True, "source": "push"},
            {"at": night_queue.iso(NOW - H), "on": False, "source": "push"})
        home = self.board([("done", NOW - 7 * H), ("done", NOW - 6 * H), ("done", NOW - 5 * H),
                           ("blocked", NOW - 4 * H), ("running", NOW - 3 * H), ("done", NOW - 30 * H)])
        line = overnight.landed_for(self.st, NOW, {}, home)
        self.assertEqual(line, "Overnight: night run: a few done, one failed, one still running")
        self.assertFalse(any(c.isdigit() for c in line))

    def test_no_board_keeps_the_old_line(self):
        put(self.st, {"at": night_queue.iso(NOW - 8 * H), "on": True})
        self.assertEqual(overnight.landed_for(self.st, NOW, {}, self.st / "nohome"), "")


class DoctorRow(Base):
    def row(self):
        return doctor.sleep_source_row({"state": str(self.st)}, env={})

    def test_push_poller_unknown(self):
        self.assertEqual((self.row()["status"], self.row()["reason"]), (doctor.MISSING, "unknown: no readable Sleep mode row"))
        put(self.st, {"at": night_queue.iso(NOW), "on": True})
        self.assertEqual(self.row()["reason"], "poller")
        put(self.st, {"at": night_queue.iso(NOW), "on": True, "source": "push"})
        self.assertEqual(self.row()["reason"], "push")
        self.assertEqual(self.row()["name"], "Sleep mode source")


if __name__ == "__main__":
    unittest.main()
