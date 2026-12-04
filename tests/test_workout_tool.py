"""limitless_workout: the last analysed Form Coach set in words, read-only, labels only.

A synthetic formcoach.db with the Form Coach sessions table. The line names the exercise and its fault labels with
every digit dropped; a generic exercise never names a fault; readiness only offers a lighter load or keeps the plan.
Unset config is off; an unreadable database is value None with a path-free reason.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from limitless import plugin, workout  # noqa: E402


def make_db(path: Path, rows):
    with sqlite3.connect(path) as c:
        c.execute("create table sessions (id text primary key, created_utc text, status text, exercise text, "
                  "spec_id text, summary_json text)")
        c.executemany("insert into sessions values (?,?,?,?,?,?)",
                      [(f"s{i}", r[0], r[1], r[2], "x", json.dumps(r[3])) for i, r in enumerate(rows)])
    return path


NOW = 1796515200.0  # 2026-12-06T00:00:00Z

PRESS = {"generic": False, "exercise_name": "Overhead press (standing dumbbell)",
         "fault_labels": ["left elbow does not lock out (median 158 deg)", "lowering too fast - slow the descent",
                          "forearms drift out 25 deg at the bottom"]}
PUSHDOWN = {"generic": True, "exercise_name": "Triceps Pushdown", "fault_labels": []}


class WorkoutTool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = make_db(self.dir / "formcoach.db", [
            ("2026-12-05T18:00:00Z", "done", "Shoulder Press, Dumbbells", PRESS),
            ("2026-12-04T18:00:00Z", "done", "Triceps Pushdown", PUSHDOWN),
            ("2026-12-06T18:00:00Z", "error", "Squats", {}),
        ])

    def tearDown(self):
        self.tmp.cleanup()

    def test_line_names_the_family_and_faults_without_any_digit(self):
        got = workout.tool({"formcoach_db": str(self.db)}, None, now=NOW)
        line = got["value"]["line"]
        self.assertEqual(line, "Last overhead press session: left elbow does not lock out, lowering too fast, "
                               "forearms drift out at the bottom")
        self.assertFalse(any(c.isdigit() for c in json.dumps(got["value"])))
        self.assertIsNone(got["value"]["load"], "unknown readiness says nothing about load")
        self.assertEqual(got["label"], {"label": "set", "tier": "T1", "modality": "measured"})
        self.assertEqual(got["age_h"], 6.0, "the newest done set's age; the later errored run is skipped")

    def test_readiness_offers_lighter_or_keeps_the_plan(self):
        low = workout.tool({"formcoach_db": str(self.db)}, "low")["value"]
        self.assertEqual(low["load"], workout.LIGHTER)
        self.assertIn("low readiness", low["because"])
        self.assertEqual(workout.tool({"formcoach_db": str(self.db)}, "high")["value"]["load"], workout.KEEP)

    def test_generic_exercise_never_names_a_fault(self):
        rows = workout.read_rows(self.db)
        got = workout.last_line(rows[1:], None)
        self.assertEqual(got["line"], "Last triceps pushdown session: reps and tempo only (no form rules for this "
                                      "exercise)")

    def test_off_unreadable_and_empty(self):
        off = workout.tool({}, None)
        self.assertIsNone(off["value"])
        self.assertEqual(off["reason"], workout.NO_DB)
        bad = workout.tool({"formcoach_db": str(self.dir / "gone.db")}, None)
        self.assertIsNone(bad["value"])
        self.assertNotIn(str(self.dir), bad["reason"])
        empty = make_db(self.dir / "empty.db", [])
        self.assertEqual(workout.tool({"formcoach_db": str(empty)}, None)["value"]["label"], workout.NO_SESSION)

    def test_the_database_is_opened_read_only(self):
        before = self.db.stat().st_mtime_ns
        workout.tool({"formcoach_db": str(self.db)}, "low")
        self.assertEqual(self.db.stat().st_mtime_ns, before)
        with self.assertRaises(sqlite3.OperationalError):
            with sqlite3.connect(f"file:{self.db}?mode=ro", uri=True) as c:
                c.execute("delete from sessions")

    def test_through_the_plugin_handler(self):
        cfg = self.dir / "config.json"
        cfg.write_text(json.dumps({"formcoach_db": str(self.db)}))
        st = self.dir / "state"
        st.mkdir()
        env = {"LIMITLESS_CONFIG": str(cfg), "LIMITLESS_STATE": str(st), "LIMITLESS_AUDIT": str(self.dir / "a.jsonl")}
        with mock.patch.dict(os.environ, env, clear=True):
            res = json.loads(plugin._handler(plugin.TOOLS["limitless_workout"][1], "limitless_workout")({}))
        self.assertTrue(res["value"]["line"].startswith("Last overhead press session: "))
        desc = plugin.TOOLS["limitless_workout"][0]["description"].lower()
        for phrase in ("read-only", "no number", "no medical", "ask first"):
            self.assertIn(phrase, desc)


if __name__ == "__main__":
    unittest.main()
