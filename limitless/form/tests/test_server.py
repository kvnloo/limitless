"""The HTTP API the app and the flow card use, end to end: log a workout, upload a set video, read the analysis,
the overlay and the PDF, finish, and see the workout in what Limitless reads. FastAPI's TestClient, a temp store
and a temp Limitless state folder. Skipped without fastapi/httpx; the video leg also needs the vision stack."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HAVE_API = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "multipart"))
HAVE_VISION = all(importlib.util.find_spec(m) for m in ("mediapipe", "cv2", "numpy", "matplotlib"))
PRESS = Path(os.environ.get("LIMITLESS_FORM_GOLDEN_DIR", "/nonexistent")) / \
    "Shoulder_press_-_exercise_demonstration_video.webm"


@unittest.skipUnless(HAVE_API, "needs fastapi, httpx and python-multipart")
class Api(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from limitless.form.server import create_app
        from limitless.form.store import Store
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "state").mkdir()
        (root / "config.json").write_text(json.dumps({"rides_file": "rides.jsonl"}))
        env = mock.patch.dict(os.environ, {"LIMITLESS_CONFIG": str(root / "config.json"),
                                           "LIMITLESS_STATE": str(root / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.state = root / "state"
        self.c = TestClient(create_app(Store(root / "form"), token="t0k", analyse_inline=True),
                            headers={"Authorization": "Bearer t0k"})
        self.addCleanup(self.c.close)

    def test_every_route_needs_the_token(self):
        from fastapi.testclient import TestClient
        with TestClient(self.c.app) as anon:
            self.assertEqual(anon.get("/workouts").status_code, 401)
            self.assertEqual(anon.get("/health", headers={"Authorization": "Bearer nope"}).status_code, 401)
            # the query token opens only the two media files, never the API
            self.assertEqual(anon.get("/workouts", params={"token": "t0k"}).status_code, 401)
            self.assertEqual(anon.get("/sets/x/overlay.mp4", params={"token": "nope"}).status_code, 401)
            self.assertEqual(anon.get("/sets/x/overlay.mp4", params={"token": "t0k"}).status_code, 404)
        self.assertEqual(self.c.get("/health").status_code, 200)

    def test_the_library_lists_hand_and_draft_specs(self):
        ex = self.c.get("/exercises").json()
        by = {e["id"]: e for e in ex}
        self.assertEqual(by["back_squat"]["status"], "golden")
        self.assertEqual(by["goblet_squat"]["status"], "draft")
        self.assertGreaterEqual(len(ex), 30)
        self.assertEqual(self.c.get("/exercises/nope").status_code, 404)

    def test_a_logged_workout_lands_in_limitless_activity(self):
        w = self.c.post("/workouts", json={"title": "Upper", "started_at": "2026-01-10T07:30:00-06:00"}).json()
        s = self.c.post(f"/workouts/{w['id']}/sets", json={"exercise_id": "overhead_press", "load_kg": 40,
                                                          "reps": 5, "rpe": 8}).json()
        self.assertEqual(s["status"], "logged")
        self.assertEqual(self.c.get(f"/sets/{s['id']}/analysis").status_code, 404)
        self.assertEqual(self.c.get("/limitless/activity").json(), [])
        done = self.c.post(f"/workouts/{w['id']}/finish", json={"ended_at": "2026-01-10T08:10:00-06:00"}).json()
        self.assertTrue(done["limitless"]["written"], done)
        self.assertIsNotNone(done["workout"]["exported_at"])
        rows = self.c.get("/limitless/activity").json()
        self.assertEqual([(r["kind"], r["duration_s"], r["source"]) for r in rows],
                         [("strength_training", 2400, "limitless-form")])
        again = self.c.post(f"/workouts/{w['id']}/finish", json={}).json()
        self.assertFalse(again["limitless"]["written"])
        self.assertEqual(len((self.state / "rides.jsonl").read_text().splitlines()), 1)
        listed = self.c.get("/workouts").json()
        self.assertEqual([x["id"] for x in listed], [w["id"]])

    def test_bad_input_is_refused_at_the_edge(self):
        w = self.c.post("/workouts", json={"title": "x"}).json()
        self.assertEqual(self.c.post(f"/workouts/{w['id']}/sets", json={"exercise_id": "nope"}).status_code, 404)
        self.assertEqual(self.c.post(f"/workouts/{w['id']}/sets",
                                     json={"exercise_id": "back_squat", "view": "top"}).status_code, 422)
        self.assertEqual(self.c.post(f"/workouts/{w['id']}/sets",
                                     json={"exercise_id": "back_squat", "rpe": 11}).status_code, 422)
        s = self.c.post(f"/workouts/{w['id']}/sets", json={"exercise_id": "back_squat"}).json()
        self.assertEqual(self.c.post(f"/sets/{s['id']}/video",
                                     files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code, 415)
        self.assertEqual(self.c.post("/refs", json={"url": "https://evil.example/watch?v=dQw4w9WgXcQ",
                                                    "exercise_id": "back_squat"}).status_code, 422)
        self.assertEqual(self.c.put("/profile", json={"height_cm": 20}).status_code, 422)

    @unittest.skipUnless(HAVE_VISION and PRESS.exists(), "needs the vision stack and the golden press clip")
    def test_an_uploaded_set_is_analysed_with_overlay_and_report(self):
        w = self.c.post("/workouts", json={"title": "Press"}).json()
        s = self.c.post(f"/workouts/{w['id']}/sets", json={"exercise_id": "overhead_press", "load_kg": 40,
                                                          "view": "back"}).json()
        self.c.patch(f"/sets/{s['id']}", json={"plate_px": 200})
        with open(PRESS, "rb") as f:
            up = self.c.post(f"/sets/{s['id']}/video", files={"file": (PRESS.name, f, "video/webm")})
        self.assertEqual(up.status_code, 202)
        got = self.c.get(f"/sets/{s['id']}").json()
        self.assertEqual(got["status"], "done", got.get("error"))
        self.assertEqual(got["reps"], 2)              # filled from the analysis because none were logged
        a = self.c.get(f"/sets/{s['id']}/analysis").json()
        self.assertEqual(a["status"], "ok")
        self.assertLessEqual(len(a["cues"]), 3)
        self.assertIn("RESEARCH", a["research"])
        mp4 = self.c.get(f"/sets/{s['id']}/overlay.mp4")
        self.assertEqual((mp4.status_code, mp4.headers["content-type"]), (200, "video/mp4"))
        self.assertGreater(len(mp4.content), 10_000)
        pdf = self.c.get(f"/sets/{s['id']}/report.pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        h = self.c.get("/history", params={"exercise_id": "overhead_press"}).json()["overhead_press"]
        self.assertEqual(h["fastest"]["set_id"], s["id"])


if __name__ == "__main__":
    unittest.main()
