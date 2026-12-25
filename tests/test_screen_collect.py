"""limitless-screen-collect: phone unlocks from a read-only adb dump into screen-events.jsonl.

Synthetic lines only. Only an unlock is a row; ts is epoch ms in the phone's zone; the file is append-only and
deduplicated on (ts, type); a phone that is not reachable is one skipped run with exactly one adb try; a dry run
writes nothing; the output is words with no digit, path or serial. The rows feed the phone proxy (limitless_sleep,
modality proxy) and never read as measured.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import io
import json
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from limitless import screen_collect as sc, sleep, tools, wake_proxy  # noqa: E402
from limitless.state_reader import StateReader  # noqa: E402

ZONE = "America/Chicago"
SERIAL = "synthetic-phone:5555"
DUMP = """\
  In-memory daily stats
    time="2030-01-27 22:59:40" type=KEYGUARD_SHOWN package=android flags=0x0
    time="2030-01-27 23:10:00" type=KEYGUARD_HIDDEN package=android flags=0x0
    time="2030-01-27 23:10:05" type=NOTIFICATION_INTERRUPTION package=com.synthetic.app flags=0x0
    time="2030-01-27 23:11:00" type=SCREEN_INTERACTIVE package=android flags=0x0
    time="2030-01-28 06:40:00" type=KEYGUARD_HIDDEN package=android flags=0x0
    time="not a time" type=KEYGUARD_HIDDEN package=android flags=0x0
    time="2030-01-28 06:40:00" type=KEYGUARD_HIDDEN package=android flags=0x0
"""
LATER = DUMP + '    time="2030-01-28 12:30:00" type=KEYGUARD_HIDDEN package=android flags=0x0\n'


def ms(y, mo, d, h, mi, offset_h=-6):
    return int(datetime(y, mo, d, h, mi, tzinfo=timezone(timedelta(hours=offset_h))).timestamp() * 1000)


class FakeAdb:
    """Stands in for subprocess.run: records every call; answers from a table, else fails."""

    def __init__(self, dump=DUMP, zone=ZONE, up=True):
        self.dump, self.zone, self.up, self.calls = dump, zone, up, []

    def __call__(self, argv, **kw):
        self.calls.append(argv[1:])
        if not self.up:
            return subprocess.CompletedProcess(argv, 1, "", "synthetic: device offline")
        out = self.zone + "\n" if "getprop" in argv else self.dump if "dumpsys" in argv else ""
        return subprocess.CompletedProcess(argv, 0, out, "")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.st = self.root / "state"
        self.st.mkdir()
        self.env = {"LIMITLESS_STATE": str(self.st), "LIMITLESS_CONFIG": str(self.root / "config.json"),
                    "LIMITLESS_ADB_BIN": "adb-synthetic", "LIMITLESS_SCREEN_SERIAL": SERIAL}
        self.file = self.st / sc.FILE

    def run_cli(self, *argv, adb=None, env=None):
        adb = FakeAdb() if adb is None else adb
        out = io.StringIO()
        code = sc.main(list(argv), env=self.env if env is None else env, home=self.root, run=adb, out=out,
                       now=1.0)
        return code, out.getvalue(), adb

    def rows(self):
        return [json.loads(ln) for ln in self.file.read_text().splitlines()]


class Parse(unittest.TestCase):
    def test_only_unlocks_in_phone_local_time_as_epoch_ms(self):
        got = sc.parse(DUMP, sc.zone(ZONE))
        self.assertEqual(got, [{"ts": ms(2030, 1, 27, 23, 10), "type": "KEYGUARD_HIDDEN", "pkg": "android"},
                               {"ts": ms(2030, 1, 28, 6, 40), "type": "KEYGUARD_HIDDEN", "pkg": "android"}])

    def test_the_zone_decides_the_instant(self):
        a, b = sc.parse(DUMP, sc.zone("America/Chicago")), sc.parse(DUMP, sc.zone("UTC"))
        self.assertEqual(a[0]["ts"] - b[0]["ts"], 6 * 3600 * 1000)

    def test_summer_time_uses_the_zone_rule_not_a_fixed_offset(self):
        got = sc.parse('time="2030-07-01 08:00:00" type=KEYGUARD_HIDDEN package=android', sc.zone(ZONE))
        self.assertEqual(got[0]["ts"], ms(2030, 7, 1, 8, 0, offset_h=-5))

    def test_rows_are_what_the_wake_proxy_counts(self):
        got = sc.parse(DUMP, sc.zone(ZONE))
        self.assertTrue(all(r["type"] in wake_proxy.PERSON for r in got))
        self.assertEqual(len(wake_proxy.person_times(got)), 2)

    def test_garbage_is_no_rows_never_a_raise(self):
        for bad in (None, "", 7, "time= type=KEYGUARD_HIDDEN", b"bytes"):
            self.assertEqual(sc.parse(bad, None), [])
        self.assertIsNone(sc.zone("Not/AZone"))
        self.assertIsNone(sc.zone(None))


class Merge(unittest.TestCase):
    def test_dedup_is_on_ts_and_type(self):
        old = [{"ts": 1000, "type": "KEYGUARD_HIDDEN", "pkg": "android"}]
        new = [{"ts": 1000, "type": "KEYGUARD_HIDDEN", "pkg": "other"},
               {"ts": 1000, "type": "USER_INTERACTION", "pkg": "android"},
               {"ts": 2000, "type": "KEYGUARD_HIDDEN", "pkg": "android"}, "junk", {"ts": True}]
        kept, add = sc.merge(old, new)
        self.assertEqual(kept, old)
        self.assertEqual([(r["ts"], r["type"]) for r in add], [(1000, "USER_INTERACTION"), (2000, "KEYGUARD_HIDDEN")])


class Cli(Base):
    def test_dry_run_is_the_default_and_writes_nothing(self):
        code, out, adb = self.run_cli()
        self.assertEqual((code, out), (0, "screen events: would add (dry run)\n"))
        self.assertEqual(list(self.st.iterdir()), [])

    def test_write_appends_then_a_rerun_is_unchanged(self):
        self.assertEqual(self.run_cli("--write")[:2], (0, "screen events: added\n"))
        first = self.file.read_bytes()
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertEqual(self.run_cli("--write")[:2], (0, "screen events: unchanged\n"))
        self.assertEqual(self.file.read_bytes(), first)

    def test_an_overlapping_dump_adds_only_the_new_row_and_keeps_old_bytes(self):
        self.file.write_text('{"ts": 5, "type": "USER_INTERACTION", "pkg": "synthetic"}\nnot json\n')
        self.run_cli("--write")
        before = self.file.read_bytes()
        self.run_cli("--write", adb=FakeAdb(dump=LATER))
        after = self.file.read_bytes()
        self.assertTrue(after.startswith(before))
        self.assertTrue(before.startswith(b'{"ts": 5, "type": "USER_INTERACTION", "pkg": "synthetic"}\nnot json\n'))
        self.assertEqual(after[len(before):].count(b"\n"), 1)
        self.assertEqual(json.loads(after.splitlines()[-1])["ts"], ms(2030, 1, 28, 12, 30))

    def test_only_read_only_adb_calls_and_no_connect_by_default(self):
        _, _, adb = self.run_cli("--write")
        self.assertEqual(adb.calls, [["-s", SERIAL, "shell", "getprop", "persist.sys.timezone"],
                                     ["-s", SERIAL, "shell", "dumpsys", "usagestats"]])
        _, _, adb = self.run_cli("--write", "--connect")
        self.assertEqual(adb.calls[0], ["connect", SERIAL])
        self.assertEqual(len(adb.calls), 3)
        flat = " ".join(a for c in adb.calls for a in c)
        for word in ("input", "keyevent", "wakeup", "am ", "svc", "wm "):
            self.assertNotIn(word, flat)

    def test_connect_is_never_tried_for_a_usb_serial(self):
        _, _, adb = self.run_cli("--serial", "SYNTHETICUSB", "--connect")
        self.assertNotIn(["connect", "SYNTHETICUSB"], adb.calls)

    def test_a_phone_that_is_down_is_one_quiet_skip_logged_in_the_mark(self):
        code, out, adb = self.run_cli("--write", adb=FakeAdb(up=False))
        self.assertEqual((code, out), (0, "screen events: skipped: phone not reachable\n"))
        self.assertEqual(len(adb.calls), 1)                      # one try, no retry, no loop
        self.assertFalse(self.file.exists())
        self.assertEqual(json.loads((self.st / sc.MARK).read_text()),
                         {"at": 1, "ok": False, "result": sc.SKIPPED})

    def test_a_good_run_marks_ok(self):
        self.run_cli("--write")
        self.assertEqual(json.loads((self.st / sc.MARK).read_text()), {"at": 1, "ok": True, "result": sc.ADDED})

    def test_no_serial_and_an_unknown_zone_skip(self):
        env = {k: v for k, v in self.env.items() if k != "LIMITLESS_SCREEN_SERIAL"}
        code, out, adb = self.run_cli(env=env)
        self.assertEqual((code, out, adb.calls), (0, "screen events: skipped: no phone serial set\n", []))
        code, out, _ = self.run_cli(adb=FakeAdb(zone="Not/AZone"))
        self.assertEqual((code, out), (0, "screen events: skipped: phone time zone unknown\n"))

    def test_the_serial_can_come_from_config(self):
        env = {k: v for k, v in self.env.items() if k != "LIMITLESS_SCREEN_SERIAL"}
        Path(env["LIMITLESS_CONFIG"]).write_text(json.dumps({sc.SERIAL_KEY: "from-config:5555"}))
        _, _, adb = self.run_cli(env=env)
        self.assertEqual(adb.calls[0][:2], ["-s", "from-config:5555"])

    def test_backfill_from_a_saved_dump_never_calls_adb(self):
        dump = self.root / "dump.txt"
        dump.write_text(DUMP)
        code, out, adb = self.run_cli("--from-file", str(dump), "--tz", ZONE, "--write")
        self.assertEqual((code, out, adb.calls), (0, "screen events: added\n", []))
        self.assertEqual([r["ts"] for r in self.rows()], [ms(2030, 1, 27, 23, 10), ms(2030, 1, 28, 6, 40)])
        self.assertEqual(self.run_cli("--write")[1], "screen events: unchanged\n")   # the phone says the same

    def test_usage_errors(self):
        self.assertEqual(self.run_cli("--tz", ZONE)[0], 2)
        self.assertEqual(self.run_cli("--from-file", str(self.root / "missing.txt"))[0], 2)
        self.assertEqual(self.run_cli("--from-file", str(self.root), "--tz", "Not/AZone")[0], 2)

    def test_output_is_words_with_no_digit_path_or_serial(self):
        for adb in (FakeAdb(), FakeAdb(up=False), FakeAdb(dump="nothing here")):
            for argv in ((), ("--write",)):
                out = self.run_cli(*argv, adb=adb)[1]
                self.assertIn(out, [f"screen events: {r}\n" for r in sc.RESULTS])
                self.assertIsNone(re.search(r"\d", out))
                self.assertNotIn(str(self.root), out)
                self.assertNotIn("synthetic-phone", out)

    def test_the_bin_runs_as_a_dry_run_with_no_phone(self):
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "limitless-screen-collect")],
                           env=hermetic_env.child_env(LIMITLESS_STATE=str(self.st), LIMITLESS_SCREEN_SERIAL=SERIAL,
                                                      LIMITLESS_ADB_BIN=str(self.root / "no-adb")),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "screen events: skipped: phone not reachable\n", ""))
        self.assertEqual(list(self.st.iterdir()), [])


class FeedsTheProxy(Base):
    """What the collector writes is what limitless_sleep reads: a proxy night, never measured."""

    def test_collected_unlocks_give_limitless_sleep_a_proxy_night(self):
        self.run_cli("--write")
        today = date(2030, 1, 29)
        now = datetime.combine(today, time(9)).timestamp()
        tz = sc.zone(ZONE)
        gaps = sleep.screen_gaps(StateReader(self.st).screen_events())
        ns = sleep.nights([], gaps, today, tz=tz)
        self.assertEqual([n["night"] for n in ns if n["proxy"] is not None], ["2030-01-27"])
        self.assertEqual(ns[-2]["proxy"], int(7.5 * 3600))
        self.assertTrue(all(n["wearable"] is None for n in ns))
        out = tools.sleep(StateReader(self.st), now, today, env=self.env, home=self.root, tz=tz)
        self.assertEqual((out["modality"], out["label"]["modality"]), ("proxy", "proxy"))
        self.assertEqual({k: out["value"][k] for k in ("wearable_nights", "proxy_only_nights", "unknown_nights")},
                         {"wearable_nights": 0, "proxy_only_nights": 1, "unknown_nights": 6})
        self.assertEqual(out["value"]["label"], "sleep: wearable on no nights; phone proxy has no night to compare")


if __name__ == "__main__":
    unittest.main()
