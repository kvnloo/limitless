"""Critical pushes are never capped. A critical alert dropped as 'log (daily cap)' never reached the phone (log.jsonl,
2026-12-04 11:30). The daily cap now counts and limits only non-critical sends; dedupe and the once key still
apply to criticals, so a storm of one alert still sends once. Synthetic fixtures only (no Kevin data).
"""
from hermetic_env import child_env  # first import: isolates HOME, see tests/hermetic_env.py
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from limitless import send_gate as g  # noqa: E402

NOW = 2_000_000_000.0
CLI = ROOT / "bin" / "kevin-push"


def full_day(cls=None):
    """DAILY_CAP distinct sends in the last day, each row marked with ``cls`` when given."""
    return [dict({"t": NOW - 60 - i, "k": f"synthetic{i:02d}"}, **({"cls": cls} if cls else {}))
            for i in range(g.DAILY_CAP)]


def decide(cls, sent, title="T", body="b", once_key=None):
    return g.decide("x", title, body, cls, NOW, list(sent), False, once_key=once_key)


class CriticalSkipsTheCap(unittest.TestCase):
    def test_seventh_critical_in_a_day_is_sent(self):
        self.assertEqual(decide("critical", full_day("critical")), "send")

    def test_critical_is_sent_when_decisions_filled_the_cap(self):
        self.assertEqual(decide("critical", full_day()), "send")

    def test_seventh_decision_in_a_day_is_still_capped(self):
        self.assertEqual(decide("decision", full_day()), "cap")

    def test_critical_sends_do_not_use_a_decision_slot(self):
        sent = full_day()[:g.DAILY_CAP - 1] + [{"t": NOW - 30 - i, "k": f"crit{i}", "cls": "critical"}
                                                for i in range(3)]
        self.assertEqual(decide("decision", sent), "send")

    def test_duplicate_critical_is_still_a_duplicate(self):
        sent = full_day() + [{"t": NOW - 600, "k": g.key("T", "b"), "cls": "critical"}]
        self.assertEqual(decide("critical", sent), "duplicate")

    def test_critical_with_a_claimed_once_key_is_still_dropped(self):
        sent = full_day() + [{"t": NOW - 600, "k": "other", "once": "alert:one", "cls": "critical"}]
        self.assertEqual(decide("critical", sent, once_key="alert:one"), "drop")


class KevinPushMarksCriticalRows(unittest.TestCase):
    """End to end through bin/kevin-push with a fake `hermes`: a critical goes out over a full day of decisions,
    and its sent.json row says it was critical, so it never takes a decision's slot."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        fakebin = self.home / "fakebin"
        fakebin.mkdir()
        hermes = fakebin / "hermes"
        hermes.write_text("#!/bin/sh\nexit 0\n")
        hermes.chmod(hermes.stat().st_mode | stat.S_IEXEC)
        (self.home / "state").mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("KEVIN_PUSH_")}
        self.env.update(HOME=str(self.home), PATH=f"{fakebin}:{os.environ['PATH']}",
                        LIMITLESS_STATE=str(self.home / "state"), LIMITLESS_SLEEPMODE=str(self.home / "none.jsonl"))
        self.st = self.home / ".local/state/kevin-push"
        self.st.mkdir(parents=True)
        now = time.time()
        (self.st / "sent.json").write_text(json.dumps(
            [{"t": now - 600 - i, "k": f"synthetic{i:02d}"} for i in range(g.DAILY_CAP)]))

    def push(self, cls, title):
        p = subprocess.run([sys.executable, "-I", str(CLI), "x", title, "Synthetic body"],
                           env=child_env(self.env, CIRCADIAN_CLASS=cls), capture_output=True, text=True, timeout=60)
        return p.stdout.strip()

    def test_critical_over_a_full_day_reaches_telegram_and_is_marked(self):
        self.assertEqual(self.push("critical", "Synthetic alert"), "kevin-push: telegram")
        rows = json.loads((self.st / "sent.json").read_text())
        self.assertEqual([r.get("cls") for r in rows if r["k"] == g.key("Synthetic alert", "Synthetic body")],
                         ["critical"])

    def test_decision_over_a_full_day_is_still_capped(self):
        self.assertEqual(self.push("decision", "Synthetic choice"), "kevin-push: log (daily cap)")


if __name__ == "__main__":
    unittest.main()
