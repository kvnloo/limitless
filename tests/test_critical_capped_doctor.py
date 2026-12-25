"""limitless-doctor's "critical capped" row: red (missing) when kevin-push's log holds a critical push from the last
day that the daily cap dropped (how starts ``log (daily cap)``), else ``live: none``. Criticals are never capped
(send_gate.decide), so such a row means the exemption broke. Synthetic log rows under a temp HOME only.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from limitless import doctor  # noqa: E402

NOW = 1894708800.0
NONE = ("live", "none")
CAPPED = ("missing", "a critical push was dropped by the daily cap")


class CriticalCappedRow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        (self.home / "state").mkdir()
        self.push_dir = self.home / ".local/state/kevin-push"

    def write_log(self, rows):
        self.push_dir.mkdir(parents=True, exist_ok=True)
        (self.push_dir / "log.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n")

    def said(self):
        cfg = {"state": str(self.home / "state")}
        env = {k: v for k, v in os.environ.items() if not k.startswith("LIMITLESS_")}
        env.update(HOME=str(self.home))
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(Path, "home", classmethod(lambda cls: cls(self.home))):
            got = [r for r in doctor.report(cfg, NOW) if r["name"] == "critical capped"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["kind"], "source")
        return got[0]["status"], got[0]["reason"]

    def test_no_log_is_none(self):
        self.assertEqual(self.said(), NONE)

    def test_a_capped_decision_and_a_sent_critical_are_none(self):
        self.write_log([{"at": int(NOW) - 60, "cls": "decision", "how": "log (daily cap)"},
                        {"at": int(NOW) - 60, "cls": "critical", "how": "telegram"},
                        {"at": int(NOW) - 60, "cls": "critical", "how": "log (duplicate)"}])
        self.assertEqual(self.said(), NONE)

    def test_a_capped_critical_in_the_last_day_is_red(self):
        self.write_log([{"at": int(NOW) - 3600, "cls": "critical", "how": "log (daily cap)"}])
        self.assertEqual(self.said(), CAPPED)

    def test_a_capped_critical_older_than_a_day_is_none(self):
        self.write_log([{"at": int(NOW) - 2 * 86400, "cls": "critical", "how": "log (daily cap)"}])
        self.assertEqual(self.said(), NONE)


if __name__ == "__main__":
    unittest.main()
