"""The full pipeline on the two licence-clean golden clips against hand labels (goldens/MANIFEST.toml).

Needs the vision stack (mediapipe, opencv, numpy, ffmpeg) and the clips in $LIMITLESS_FORM_GOLDEN_DIR
(``python -m limitless.form.goldens.fetch``); skipped otherwise, so the stdlib CI stays light. Asserted:
coverage, rep count, where each rep bottoms out and turns (frames vs the hand labels), the variant, that the
metric numbers exist only with a scale and agree rep to rep, and that the overlay MP4 decodes every frame.
"""
import importlib.util
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from limitless.form.goldens.fetch import DIR_ENV, clips, sha1

HAVE_STACK = all(importlib.util.find_spec(m) for m in ("mediapipe", "cv2", "numpy")) and shutil.which("ffprobe")
GOLDEN = Path(os.environ.get(DIR_ENV, "/nonexistent"))
CLIPS = clips()
HAVE_CLIPS = all((GOLDEN / c["file"]).exists() for c in CLIPS.values())


@unittest.skipUnless(HAVE_STACK and HAVE_CLIPS, f"needs mediapipe/opencv/ffprobe and clips in ${DIR_ENV}")
class Golden(unittest.TestCase):
    _cache: dict = {}

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="form-golden-"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_clip(self, key, **override):
        from limitless.form import analysis, library, pose
        c = CLIPS[key]
        video = GOLDEN / c["file"]
        if key not in self._cache:
            self.assertEqual(sha1(video), c["sha1"])
            self._cache[key] = pose.track_for(video, Path(os.environ.get("LIMITLESS_FORM_CACHE", self.tmp)))
        kw = {k: c[k] for k in ("view", "plate_px", "load_kg", "bodyweight_kg") if k in c}
        kw.update(override)
        return self._cache[key], analysis.analyze(self._cache[key], library.get(c["exercise"]), **kw)

    def near(self, got, want, tol, what):
        self.assertEqual(len(got), len(want), f"{what}: {got} vs {want}")
        for g, w in zip(got, want):
            self.assertLessEqual(abs(g - w), tol, f"{what}: {got} vs hand {want} (±{tol})")

    def test_squat_reps_match_the_hand_labels(self):
        c = CLIPS["back_squat"]
        track, res = self.run_clip("back_squat")
        p = res.payload
        self.assertEqual(track.n, c["frames"])
        self.assertEqual(p["status"], "ok")
        self.assertGreaterEqual(p["coverage"], 0.95)
        reps = [r for r in p["reps"] if not r["partial"]]
        self.assertEqual((p["set"]["rep_count"], p["set"]["partial_reps"]), (4, 0))
        self.near([r["bottom_frame"] for r in reps], c["bottom_frames"], c["tolerance_frames"], "squat bottoms")
        self.near([r["eccentric"][0] for r in reps], c["descent_starts"], c["tolerance_frames"], "descents")
        # hand label: every rep at or below parallel -> knee well under 90°, and the deep variant
        self.assertTrue(all(r["bottom.knee"] < 90 for r in reps), [r["bottom.knee"] for r in reps])
        self.assertEqual(p["variant"]["id"], "deep")
        self.assertTrue(all(r["top.knee"] > 165 for r in reps))

    def test_squat_numbers_need_a_scale_and_agree_rep_to_rep(self):
        _, res = self.run_clip("back_squat")
        reps = [r for r in res.payload["reps"] if not r["partial"]]
        roms = [r["rom_cm"] for r in reps]
        self.assertLess(max(roms) - min(roms), 5, roms)            # same squat, same depth: same bar travel
        self.assertTrue(all(45 < x < 85 for x in roms), roms)       # a 1.7-1.9 m lifter squatting to depth
        self.assertTrue(all(0.3 < r["mcv_ms"] < 1.2 for r in reps))
        self.assertTrue(all(r["mean_power_w"] > 0 for r in reps))
        self.assertLessEqual(len(res.payload["cues"]), 3)
        # no plate and no height: no scale, so no cm, m/s or W at all (angles and reps still come through)
        _, bare = self.run_clip("back_squat", plate_px=None)
        self.assertIsNone(bare.payload["scale"]["source"])
        full = [r for r in bare.payload["reps"] if not r["partial"]]
        self.assertEqual(len(full), 4)
        for r in full:
            self.assertEqual((r["rom_cm"], r["mcv_ms"], r["mean_power_w"]), (None, None, None))
            self.assertIsNotNone(r["bottom.knee"])

    def test_press_reps_match_the_hand_labels(self):
        c = CLIPS["overhead_press"]
        track, res = self.run_clip("overhead_press")
        p = res.payload
        self.assertEqual(track.n, c["frames"])
        self.assertEqual(p["status"], "ok")
        self.assertGreaterEqual(p["coverage"], 0.95)
        self.assertEqual(p["set"]["rep_count"], 2)
        reps = [r for r in p["reps"] if not r["partial"]]
        self.near([r["bottom_frame"] for r in reps], c["bottom_frames"], c["tolerance_frames"], "press bottoms")
        self.near([r["concentric"][1] for r in reps], c["lockout_frames"], c["tolerance_frames"], "lockouts")
        self.assertTrue(all(r["bottom.elbow"] < 70 and r["top.elbow"] > 145 for r in reps))
        self.assertTrue(all(r["lr.top.elbow"] is not None for r in reps))    # back view: symmetry is judged
        # ...but not lockout: from behind, the 2D elbow angle is grip width (159° here at a visible lockout).
        self.assertNotIn("lockout", [q["check"] for q in p["cues"]])
        self.assertTrue(all(25 < r["rom_cm"] < 70 for r in reps), [r["rom_cm"] for r in reps])

    def test_no_people_abstains(self):
        from dataclasses import replace

        import numpy as np
        from limitless.form import analysis, library
        track, _ = self.run_clip("overhead_press")
        blank = replace(track, vis=np.zeros_like(track.vis), xy=np.full_like(track.xy, np.nan))
        p = analysis.analyze(blank, library.get("overhead_press")).payload
        self.assertEqual(p["status"], "abstained")
        self.assertTrue(p["reason"])
        self.assertIsNone(p.get("score"))
        self.assertFalse(p.get("cues"))

    def test_overlay_decodes_every_frame_as_h264(self):
        import subprocess
        from limitless.form import overlay
        for key in ("overhead_press", "back_squat"):
            track, res = self.run_clip(key)
            out = self.tmp / f"{key}.mp4"
            overlay.render(GOLDEN / CLIPS[key]["file"], res, out)
            got = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                                  "-show_entries", "stream=codec_name,pix_fmt,nb_read_frames", "-of", "csv=p=0",
                                  str(out)], capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(got, f"h264,yuv420p,{track.n}", key)


if __name__ == "__main__":
    unittest.main()
