"""The two clips from the @bynia_m overhead-press post (front and side, standing dumbbell press) as a regression test.

The clips are someone else's footage with the post's own overlays burned in, so they stay private: nothing here
ships them. The test reads the pose tracks that Form Coach v0 cached for them ($FORMCOACH_PRIVATE/golden/job.json
plus $FORMCOACH_PRIVATE/cache/{front,side}.npz) and skips when that folder is absent. The burned-in skeleton lowers
pose coverage to 63-73%, so the set is analysed with a 50% floor, which the payload records.

Targets are the post's own numbers (forearm drift about 25 deg, dumbbell about 9 cm outside the elbow, left elbow
short of lockout, lowering about 1 s) with the tolerances Form Coach's golden test used.
"""
import importlib.util
import json
import os
import unittest
from pathlib import Path

PRIV = Path(os.environ.get("FORMCOACH_PRIVATE", "/nonexistent"))
HAVE = importlib.util.find_spec("numpy") and (PRIV / "golden" / "job.json").exists()


def load_track(path: Path):
    """A PoseTrack from a Form Coach v0 pose cache (pixel landmarks, visibility, a 1/4-resolution person mask)."""
    import numpy as np
    from limitless.form.pose import PoseTrack
    z = np.load(path, allow_pickle=False)
    meta = json.loads(str(z["meta"]))
    px, vis, present = z["px"].astype(np.float32), z["vis"], z["present"]
    px[~present] = np.nan
    rows = z["mask"].any(axis=2)
    seen = rows.any(1)
    y0 = meta["roi_xy"][1]
    top = np.where(seen, rows.argmax(1) * 4 + y0, np.nan).astype(np.float32)
    bottom = np.where(seen, (rows.shape[1] - 1 - rows[:, ::-1].argmax(1)) * 4 + y0, np.nan).astype(np.float32)
    return PoseTrack(meta["fps"], meta["w"], meta["h"], px, np.zeros(px.shape[:2], np.float32),
                     vis * present[:, None], top, bottom)


@unittest.skipUnless(HAVE, "needs numpy and the private tweet clips' pose cache in $FORMCOACH_PRIVATE")
class TweetOverheadPress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from limitless.form import analysis, library
        job = json.loads((PRIV / "golden" / "job.json").read_text())
        user = job["user"]
        cls.res = {}
        for view in ("front", "side"):
            run = analysis.analyze(load_track(PRIV / "cache" / f"{view}.npz"), library.get("overhead_press"), view=view,
                                   height_cm=user["height_cm"], bodyweight_kg=user["weight_kg"],
                                   load_kg=sum(user["load_kg"]), coverage_min=0.5)
            cls.res[view] = run.payload

    def check(self, view, cid):
        return next(c for c in self.res[view]["checks"] if c["id"] == cid)

    def test_both_views_are_analysed_with_a_scale_and_a_variant(self):
        for view, p in self.res.items():
            self.assertEqual(p["status"], "ok", (view, p.get("reason")))
            self.assertEqual(p["scale"]["source"], "height")
            self.assertIn(p["variant"]["id"], ("full_rom", "shoulder_height"))
            self.assertEqual(p["coverage_min"], 0.5)

    def test_forearm_drift_about_25_degrees(self):
        self.assertAlmostEqual(self.check("front", "forearms_vertical")["value"], 25, delta=8)

    def test_dumbbell_about_9_cm_outside_the_elbow(self):
        self.assertAlmostEqual(self.check("side", "implement_over_elbow")["value"], 9, delta=4)

    def test_left_elbow_locks_out_worse_than_the_right(self):
        gaps = [r["lockout_r_minus_l"] for r in self.res["front"]["reps"] if not r["partial"]]
        self.assertTrue(gaps and all(g > 0 for g in gaps), gaps)

    def test_lowering_takes_about_a_second(self):
        for view, p in self.res.items():
            ecc = [r["ecc_s"] for r in p["reps"] if r.get("ecc_s")]
            self.assertTrue(ecc, view)
            for e in ecc:
                self.assertAlmostEqual(e, 1.0, delta=0.5, msg=view)

    def test_a_forearm_reading_from_a_lost_wrist_is_dropped_not_scored(self):
        side = self.check("side", "forearms_vertical")
        self.assertLess(side["value"], 60)
        self.assertNotIn(2, [r for r, _, _ in side["reps"]])


if __name__ == "__main__":
    unittest.main()
