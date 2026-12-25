"""The exercise library (one spec per exercise, hand-written or template drafts) and the YouTube link rules."""
import tomllib
import unittest

from limitless.form import gen_drafts, library, youtube

HAND = {"back_squat", "deadlift", "romanian_deadlift", "overhead_press", "bench_press", "barbell_row", "pull_up",
        "lunge", "push_up", "biceps_curl"}
METRIC_PREFIXES = ("top.", "bottom.", "min.", "max.", "lr.top.", "lr.bottom.")
SET_METRICS = {"velocity_loss_pct", "drift_cm", "ecc_s", "con_s", "rom_cm", "offset_cm"}


class Library(unittest.TestCase):
    def setUp(self):
        library.load_all.cache_clear() if hasattr(library.load_all, "cache_clear") else None
        self.specs = library.load_all()

    def test_every_family_has_a_hand_spec_and_the_goldens_are_marked(self):
        hand = {k for k, s in self.specs.items() if s.status in ("hand", "golden")}
        self.assertEqual(hand, HAND)
        self.assertEqual({k for k, s in self.specs.items() if s.status == "golden"}, {"back_squat", "overhead_press"})

    def test_every_catalogued_exercise_has_a_spec(self):
        self.assertEqual(set(self.specs) - HAND, {row[0] for row in gen_drafts.CATALOG})
        self.assertTrue(all(self.specs[r[0]].status == "draft" for r in gen_drafts.CATALOG))

    def test_the_drafts_on_disk_are_what_the_generator_writes(self):
        for eid, name, template, equipment, track in gen_drafts.CATALOG:
            on_disk = tomllib.loads((library.ROOT / "draft" / f"{eid}.toml").read_text())
            self.assertEqual(on_disk, gen_drafts.draft(eid, name, template, equipment, track), eid)

    def test_a_reading_outside_a_checks_valid_range_is_a_tracking_error_not_a_fault(self):
        c = next(c for c in self.specs["overhead_press"].checks if c.id == "forearms_vertical")
        self.assertEqual(c.valid, (0.0, 60.0))
        self.assertEqual(c.status(20.0), "yellow")
        self.assertIsNone(c.status(73.0))

    def test_every_check_reads_a_metric_the_analysis_computes(self):
        for s in self.specs.values():
            for c in s.checks:
                self.assertTrue(c.metric in SET_METRICS or c.metric.startswith(METRIC_PREFIXES), (s.id, c.metric))
                self.assertLessEqual(c.yellow[0], c.green[0], (s.id, c.id))
                self.assertGreaterEqual(c.yellow[1], c.green[1], (s.id, c.id))
                c.cue.format(value=1.0)
                c.good.format(value=1.0)

    def test_every_variant_has_a_two_keyframe_ghost(self):
        for s in self.specs.values():
            self.assertTrue(s.variants, s.id)
            for v in s.variants:
                self.assertEqual(set(v.ghost), {"top", "bottom"}, (s.id, v.id))

    def test_a_summary_is_json_shaped_for_the_app(self):
        sm = self.specs["back_squat"].summary()
        for k in ("id", "name", "family", "status", "equipment", "variants", "checks"):
            self.assertIn(k, sm)


class YouTubeLinks(unittest.TestCase):
    def test_only_youtube_video_links_have_an_id(self):
        ok = {"https://www.youtube.com/watch?v=dQw4w9WgXcQ": "dQw4w9WgXcQ",
              "https://youtu.be/dQw4w9WgXcQ?t=30": "dQw4w9WgXcQ",
              "https://m.youtube.com/watch?v=dQw4w9WgXcQ&list=x": "dQw4w9WgXcQ",
              "https://youtube.com/shorts/dQw4w9WgXcQ": "dQw4w9WgXcQ"}
        for url, vid in ok.items():
            self.assertEqual(youtube.video_id(url), vid, url)
        for bad in ("https://evil.example/watch?v=dQw4w9WgXcQ", "https://www.youtube.com/watch?v=short",
                    "file:///etc/passwd", "https://www.youtube.com/channel/UC123", "not a url",
                    "https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ"):
            self.assertIsNone(youtube.video_id(bad), bad)

    def test_rolling_captions_collapse_and_cue_lines_match_whole_words(self):
        vtt = ("WEBVTT\nKind: captions\n\n00:00:01.000 --> 00:00:02.000\nbrace your core\n\n"
               "00:00:02.000 --> 00:00:03.000\nbrace your core\n\n00:00:03.000 --> 00:00:04.000\n"
               "<c>knees</c> out over the toes\n\n00:00:04.000 --> 00:00:05.000\nacknowledge the depth\n")
        lines = youtube.caption_lines(vtt)
        self.assertEqual(lines, ["brace your core", "knees out over the toes", "acknowledge the depth"])
        got = youtube.cue_lines(lines, ("brace", "knees", "depth", "edge"))
        # A hit carries its neighbours; a hit already inside the previous passage joins it instead of repeating.
        self.assertEqual(got, [{"words": ["brace", "knees"], "line": "brace your core knees out over the toes"},
                               {"words": ["depth"], "line": "acknowledge the depth"}])
        self.assertEqual(youtube.cue_lines(["the ledge"], ("edge",)), [])
        chunks = ["so at the bottom", "drive your knees out", "and stand up tall", "next we talk about", "the hip hinge"]
        self.assertEqual(youtube.cue_lines(chunks, ("knees",)),
                         [{"words": ["knees"], "line": "so at the bottom drive your knees out and stand up tall"}])

    def test_a_reference_ghost_is_the_median_of_complete_reps(self):
        reps = [{"partial": False, "top.knee": 170, "bottom.knee": 60}, {"partial": False, "top.knee": 176,
                "bottom.knee": 70}, {"partial": False, "top.knee": 178, "bottom.knee": 80},
                {"partial": True, "top.knee": 10, "bottom.knee": 10}]
        g = youtube.reference_ghost({"status": "ok", "reps": reps})
        self.assertEqual((g["top"]["knee"], g["bottom"]["knee"]), (176, 70))
        self.assertIsNone(youtube.reference_ghost({"status": "abstained", "reps": reps}))


if __name__ == "__main__":
    unittest.main()
