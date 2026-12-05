"""The Form store and its Limitless export: a finished workout becomes one activity row Limitless reads.

Synthetic workouts only. The round trip is the product contract: log a workout in the store, finish it, export,
and StateReader.activity_rows (what Limitless reads) returns it; ride_rows does not (it is not a ride).
"""
import json
import stat
import tempfile
import unittest
from datetime import date
from pathlib import Path

from limitless.form import export, history
from limitless.form.store import Store
from limitless.state_reader import ACTIVITY_STRENGTH, RIDES_CONFIG, StateReader

TODAY = date(2030, 1, 15)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.st = self.root / "state"
        self.st.mkdir()
        self.cfg = self.root / "config.json"
        self.env = {"LIMITLESS_CONFIG": str(self.cfg), "LIMITLESS_STATE": str(self.st)}
        self.store = Store(self.root / "form")

    def configure(self, value="rides.jsonl"):
        self.cfg.write_text(json.dumps({RIDES_CONFIG: value}))

    def finished(self, start="2030-01-10T07:30:00-06:00", end="2030-01-10T08:25:30-06:00"):
        w = self.store.start_workout("Lower", start)
        self.store.add_set(w["id"], "back_squat", load_kg=100, reps=5, rpe=8)
        return self.store.finish_workout(w["id"], end)


class StoreShape(Base):
    def test_the_store_folder_and_db_are_private(self):
        self.assertEqual(stat.S_IMODE((self.root / "form").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.root / "form" / "form.db").stat().st_mode), 0o600)

    def test_workout_set_order_and_finish(self):
        w = self.store.start_workout("Push", "2030-01-10T07:30:00-06:00")
        a = self.store.add_set(w["id"], "overhead_press", load_kg=40, reps=5)
        b = self.store.add_set(w["id"], "bench_press", load_kg=60, reps=8, rpe=7.5, rest_s=120)
        got = self.store.workout(w["id"])
        self.assertEqual([s["id"] for s in got["sets"]], [a["id"], b["id"]])
        self.assertEqual([s["position"] for s in got["sets"]], [1, 2])
        self.assertIsNone(got["ended_at"])
        done = self.store.finish_workout(w["id"], "2030-01-10T08:00:00-06:00")
        self.assertEqual(done["ended_at"], "2030-01-10T08:00:00-06:00")
        again = self.store.finish_workout(w["id"], "2030-01-10T09:00:00-06:00")   # the first finish stands
        self.assertEqual(again["ended_at"], "2030-01-10T08:00:00-06:00")

    def test_a_set_needs_a_workout_and_unknown_fields_are_refused(self):
        with self.assertRaises(KeyError):
            self.store.add_set("nope", "back_squat")
        w = self.store.start_workout("x")
        s = self.store.add_set(w["id"], "back_squat")
        with self.assertRaises(ValueError):
            self.store.update_set(s["id"], analysis="{}")
        with self.assertRaises(ValueError):
            self.store.update_set(s["id"], status="great")

    def test_an_analysis_fills_reps_only_when_none_were_logged(self):
        w = self.store.start_workout("x")
        logged = self.store.add_set(w["id"], "back_squat", reps=5)
        blank = self.store.add_set(w["id"], "back_squat")
        payload = {"status": "ok", "set": {"rep_count": 4}}
        self.assertEqual(self.store.save_analysis(logged["id"], payload)["reps"], 5)
        got = self.store.save_analysis(blank["id"], payload)
        self.assertEqual((got["reps"], got["status"]), (4, "done"))
        self.assertEqual(self.store.save_analysis(blank["id"], {"status": "abstained"})["status"], "abstained")

    def test_deleting_a_workout_deletes_its_sets(self):
        w = self.finished()
        sid = w["sets"][0]["id"]
        self.assertTrue(self.store.delete_workout(w["id"]))
        self.assertIsNone(self.store.set(sid))

    def test_profile_keeps_only_known_keys(self):
        self.assertEqual(self.store.set_profile(height_cm=180), {"height_cm": 180.0, "bodyweight_kg": None})
        with self.assertRaises(ValueError):
            self.store.set_profile(age=40)


class LimitlessExport(Base):
    def test_a_finished_workout_is_read_by_limitless_as_activity(self):
        self.configure()
        out = export.export(self.finished(), self.env, self.root)
        self.assertTrue(out["written"], out)
        rows = StateReader(self.st).activity_rows(TODAY, self.env, self.root)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["kind"], r["source"], r["duration_s"]), (ACTIVITY_STRENGTH, "limitless-form", 3330))

    def test_only_the_four_session_fields_leave_the_store(self):
        self.configure()
        export.export(self.finished(), self.env, self.root)
        line = json.loads((self.st / "rides.jsonl").read_text().strip())
        self.assertEqual(set(line), {"start", "duration_s", "kind", "source"})

    def test_a_workout_is_not_a_ride(self):
        self.configure()
        export.export(self.finished(), self.env, self.root)
        self.assertEqual(StateReader(self.st).ride_rows(TODAY, self.env, self.root), [])

    def test_exporting_twice_writes_once(self):
        self.configure()
        w = self.finished()
        self.assertTrue(export.export(w, self.env, self.root)["written"])
        again = export.export(w, self.env, self.root)
        self.assertEqual((again["written"], again["why"]), (False, export.ALREADY))
        self.assertEqual(len((self.st / "rides.jsonl").read_text().splitlines()), 1)

    def test_an_unfinished_workout_or_no_rides_file_writes_nothing_and_says_why(self):
        w = self.store.start_workout("x", "2030-01-10T07:30:00-06:00")
        self.configure()
        self.assertEqual(export.export(w, self.env, self.root)["why"], export.NOT_FINISHED)
        self.cfg.write_text("{}")
        self.assertEqual(export.export(self.finished(), self.env, self.root)["why"], export.NO_RIDES_FILE)
        self.configure("/no/such/folder/rides.jsonl")
        self.assertEqual(export.export(self.finished(), self.env, self.root)["why"], export.NO_FOLDER)

    def test_rides_and_workouts_share_the_file(self):
        self.configure()
        (self.st / "rides.jsonl").write_text(json.dumps(
            {"start": "2030-01-09T07:00:00-06:00", "duration_s": 600, "kind": "rehit", "source": "bike"}) + "\n")
        export.export(self.finished(), self.env, self.root)
        reader = StateReader(self.st)
        self.assertEqual(len(reader.ride_rows(TODAY, self.env, self.root)), 1)
        self.assertEqual(sorted(r["kind"] for r in reader.activity_rows(TODAY, self.env, self.root)),
                         ["rehit", ACTIVITY_STRENGTH])


class History(unittest.TestCase):
    def test_bests_and_fatigue_come_from_the_persons_own_sets(self):
        def s(i, day, load, reps, mcv=None, vl=None, ok=True):
            a = {"status": "ok" if ok else "abstained", "set": {"best_mcv_ms": mcv, "velocity_loss_pct": vl}}
            return {"id": i, "exercise_id": "back_squat", "started_at": day, "load_kg": load, "reps": reps,
                    "analysis": a if mcv is not None else None}
        sets = [s("a", "2030-01-01T07:00", 100, 5, 0.6, 12.0), s("b", "2030-01-03T07:00", 110, 3, 0.5, 25.0),
                s("c", "2030-01-05T07:00", 90, 8), s("d", "2030-01-06T07:00", 80, 5, 0.9, 5.0, ok=False)]
        h = history.summary(sets)["back_squat"]
        self.assertEqual(h["heaviest"]["set_id"], "b")
        self.assertEqual(h["fastest"]["set_id"], "a")          # the abstained set's number is not used
        self.assertEqual([f["pct"] for f in h["fatigue"]], [12.0, 25.0])
        self.assertEqual(h["volume_kg"], 100 * 5 + 110 * 3 + 90 * 8 + 80 * 5)


if __name__ == "__main__":
    unittest.main()
