"""verdict.json (limitless.verdict.v0): atomic write, fail-open read, hard bypass for authority/approval/secret."""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from limitless import doctor, modes, verdict  # noqa: E402

NOW = 1894708800.0


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.dir = Path(self._t.name)

    def write(self, **kw):
        kw.setdefault("now", NOW)
        return verdict.write_verdict(self.dir, **kw)


class WriteRead(Base):
    def test_round_trip_has_the_v0_shape(self):
        self.write(mode="focused", hold_active=True, hold_reason="deep work block", window_state="focus")
        got = verdict.read_verdict(self.dir, now=NOW + 5)
        self.assertEqual(set(got), {"schema_version", "generated_at", "ttl_seconds", "mode", "hold_active",
                                    "hold_reason", "window_state", "bypass_classes"})
        self.assertEqual(got["schema_version"], "limitless.verdict.v0")
        self.assertEqual((got["mode"], got["hold_active"], got["hold_reason"], got["window_state"]),
                         ("focused", True, "deep work block", "focus"))
        self.assertEqual(got["bypass_classes"], ["authority", "approval", "secret"])

    def test_write_is_atomic_private_and_leaves_no_temp_file(self):
        self.write()
        self.assertEqual([p.name for p in self.dir.iterdir()], ["verdict.json"])
        self.assertEqual(stat.S_IMODE(os.stat(self.dir / "verdict.json").st_mode), 0o600)
        self.write(mode="pm")
        self.assertEqual(json.loads((self.dir / "verdict.json").read_text())["mode"], "pm")
        self.assertEqual([p.name for p in self.dir.iterdir()], ["verdict.json"])

    def test_a_failed_write_keeps_the_old_file_and_no_temp(self):
        self.write(mode="pm")
        with self.assertRaises(TypeError):
            self.write(mode="focused", ttl_seconds=object())
        self.assertEqual(verdict.read_verdict(self.dir, now=NOW)["mode"], "pm")
        self.assertEqual([p.name for p in self.dir.iterdir()], ["verdict.json"])

    def test_unknown_mode_is_none_and_no_hold_drops_the_reason(self):
        got = self.write(mode="turbo", hold_active=False, hold_reason="stale words")
        self.assertEqual((got["mode"], got["hold_reason"]), (modes.NONE, ""))


class FailOpen(Base):
    def test_missing_corrupt_wrong_schema_stale_and_future_all_read_none(self):
        self.assertIsNone(verdict.read_verdict(self.dir, now=NOW))
        p = self.dir / "verdict.json"
        for body in ("{not json", "[]", json.dumps({"schema_version": "other"})):
            p.write_text(body)
            self.assertIsNone(verdict.read_verdict(self.dir, now=NOW), body)
        self.write(hold_active=True, hold_reason="x", ttl_seconds=60)
        self.assertIsNotNone(verdict.read_verdict(self.dir, now=NOW + 60))
        self.assertIsNone(verdict.read_verdict(self.dir, now=NOW + 61))
        self.assertIsNone(verdict.read_verdict(self.dir, now=NOW - 1))
        self.assertIsNone(verdict.read_verdict(self.dir, now=None))

    def test_stale_or_missing_means_no_hold(self):
        self.write(hold_active=True, hold_reason="x", ttl_seconds=60)
        stale = verdict.read_verdict(self.dir, now=NOW + 3600)
        for cls in ("nudge", "digest", "proactive"):
            self.assertTrue(verdict.evaluate_delivery(stale, message_class=cls).allow)
            self.assertTrue(verdict.evaluate_delivery(None, message_class=cls).allow)

    def test_bad_field_types_do_not_raise(self):
        (self.dir / "verdict.json").write_text(json.dumps(
            {"schema_version": "limitless.verdict.v0", "generated_at": NOW, "ttl_seconds": 60,
             "mode": 7, "hold_active": "yes", "hold_reason": [], "window_state": None}))
        got = verdict.read_verdict(self.dir, now=NOW)
        self.assertEqual((got["mode"], got["hold_active"], got["window_state"]), (modes.NONE, False, "unknown"))


class Delivery(Base):
    def test_bypass_classes_always_pass_under_every_mode_and_hold(self):
        for mode in (*modes.MODES, modes.NONE):
            for hold in (True, False):
                v = self.write(
                    mode=mode, hold_active=hold, hold_reason="rest", window_state="asleep")
                for cls in ("authority", "approval", "secret"):
                    d = verdict.evaluate_delivery(v, message_class=cls)
                    self.assertTrue(d.allow, (mode, hold, cls))
                    self.assertEqual(d.bypassed_hold, hold or mode == "focused", (mode, hold, cls))

    def test_other_classes_are_held_by_a_hold_or_focused_mode(self):
        for cls in verdict.HELD_CLASSES:
            for mode in modes.MODES:
                v = self.write(mode=mode, hold_active=True, hold_reason="rest")
                d = verdict.evaluate_delivery(v, message_class=cls)
                self.assertFalse(d.allow, (mode, cls))
                self.assertFalse(d.bypassed_hold)
            v = self.write(mode="focused")
            self.assertFalse(verdict.evaluate_delivery(v, message_class=cls).allow)
            v = self.write(mode="pm")
            self.assertTrue(verdict.evaluate_delivery(v, message_class=cls).allow)

    def test_unknown_class_is_not_a_bypass(self):
        v = self.write(hold_active=True, hold_reason="rest")
        self.assertFalse(verdict.evaluate_delivery(v, message_class="mystery").allow)
        self.assertFalse(verdict.evaluate_delivery(v, message_class="").allow)


class Header(Base):
    def test_zero_bytes_when_not_interactive(self):
        for v in (None, self.write(mode="focused", hold_active=True, hold_reason="rest")):
            self.assertEqual(verdict.format_session_start_header(v, interactive=False), "")

    def test_zero_bytes_when_nothing_to_announce(self):
        self.assertEqual(verdict.format_session_start_header(None, interactive=True), "")
        self.assertEqual(verdict.format_session_start_header(self.write(), interactive=True), "")

    def test_interactive_announces_mode_and_hold(self):
        h = verdict.format_session_start_header(
            self.write(mode="focused", hold_active=True, hold_reason="rest"), interactive=True)
        self.assertIn("focused mode", h)
        self.assertIn("holding non-urgent asks: rest", h)
        self.assertNotIn("\n", h)


class DoctorRow(Base):
    def row(self):
        return doctor.verdict_row({"state": str(self.dir)}, NOW, env={})

    def test_missing_then_fresh_then_stale_and_never_strict(self):
        r = self.row()
        self.assertEqual((r["name"], r["status"]), ("verdict", doctor.MISSING))
        self.write(ttl_seconds=60)
        self.assertEqual((self.row()["status"], self.row()["reason"]), (doctor.LIVE, "fresh"))
        os.utime(self.dir / "verdict.json")
        self.assertEqual(doctor.verdict_row({"state": str(self.dir)}, NOW + 600, env={})["status"], doctor.MISSING)
        self.assertNotIn("source", doctor.STRICT_KINDS)

    def test_the_report_has_the_row_last_and_reads_only(self):
        rows = doctor.report({"state": str(self.dir)}, NOW)
        self.assertEqual(rows[-1]["name"], doctor.VERDICT_ROW)
        self.assertFalse((self.dir / "verdict.json").exists())


if __name__ == "__main__":
    unittest.main()
