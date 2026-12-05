"""The Feynman prompt at its live cues: the state card's trough line (with the explain-back offer, same guards),
the MIQ push from run_once, and the limitless_feynman tool. Synthetic state only; topics come from a test config.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from limitless import capture, card, explain_back, feynman, tools  # noqa: E402
from limitless.state_reader import StateReader  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "state"
NOW = 1894708800.0
H = 3600.0
TODAY = date(2030, 1, 15)
TROUGH_BANDS = {"peak": [6, 8], "trough": [1, 6]}


class Base(unittest.TestCase):
    cfg_body = {"work_queue_dir": "lanes", "feynman_topics": ["tides"]}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.st = self.dir / "st"
        shutil.copytree(FIX, self.st)
        self.cfg = self.dir / "config.json"
        self.cfg.write_text(json.dumps(self.cfg_body))
        self.env = {"LIMITLESS_STATE": str(self.st), "LIMITLESS_CONFIG": str(self.cfg),
                    "LIMITLESS_AUDIT": str(self.dir / "audit.jsonl")}
        p = self.st / "lanes" / "done" / "synthetic-lane.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("synthetic body that is never read\n")
        os.utime(p, (NOW - H, NOW - H))

    def hook(self, bands=TROUGH_BANDS):
        h = card.make_pre_llm_call(env=self.env, clock=lambda: NOW, today=lambda: TODAY, bands=bands)
        return (h(session_id="s", user_message="hi") or {}).get("context", "")


class OnTheCard(Base):
    def test_the_trough_offer_carries_the_feynman_line_right_before_explain_back(self):
        lines = self.hook().splitlines()
        self.assertEqual(lines[-1], explain_back.OFFER)
        self.assertTrue(lines[-2].startswith(feynman.PREFIX), lines[-2])
        self.assertIn("tides", lines[-2])
        self.assertTrue((self.st / explain_back.MARK_FILE).exists())   # the offer is still marked once

    def test_no_feynman_line_in_a_peak(self):
        self.assertNotIn(feynman.PREFIX, self.hook(bands=None))

    def test_config_off_keeps_the_explain_back_offer_alone(self):
        self.cfg.write_text(json.dumps(dict(self.cfg_body, feynman=False)))
        out = self.hook()
        self.assertIn(explain_back.OFFER, out)
        self.assertNotIn(feynman.PREFIX, out)


class Tool(Base):
    def test_the_tool_says_the_week_in_words_and_hides_gap_words_without_raw(self):
        capture.capture(self.st, "x", NOW - 2 * H, source="feynman", kind="feynman",
                        unknowns=["I could not explain why the tide turns."])
        reader = StateReader(self.st)
        out = tools.feynman(reader, NOW, env=self.env)
        self.assertEqual(out["value"]["open_gaps"], "one")
        self.assertNotIn("gaps", out["value"])
        self.assertNotIn("why the tide turns", json.dumps(out))
        self.assertTrue(out["label"]["label"].startswith("Feynman: "))
        self.assertIsNone(__import__("re").search(r"\d", out["label"]["label"]))
        raw = tools.feynman(reader, NOW, raw=True, env=self.env)
        self.assertEqual(raw["value"]["gaps"], ["why the tide turns"])


if __name__ == "__main__":
    unittest.main()
