"""Phone unlocks into screen-events.jsonl, collected read-only over adb from the host that runs limitless.

    rows = parse(text, tz)                       # dumpsys usagestats text -> [{"ts": epoch_ms, "type", "pkg"}]
    kept, new = merge(existing_rows, rows)       # what is already in the file stays; new rows are deduplicated
    line = collect(state_dir, text, tz, write)   # one run on text already read: T1 words, no number
    code = main(argv)                            # bin/limitless-screen-collect

The source is ``adb shell dumpsys usagestats`` on one phone: a read-only dump that never wakes, unlocks or drives
the screen. Its keyguard lines look like

    time="2030-01-27 23:10:00" type=KEYGUARD_HIDDEN package=android flags=0x0

with ``time`` in the phone's local time. Only the types in KEEP are kept (an unlock, the person's own action:
wake_proxy.PERSON); a notification, a screen-on or the lock itself is not a row. ``ts`` is epoch milliseconds, the
local time read in the phone's zone (``getprop persist.sys.timezone``, or --tz for a saved dump).

The file is append-only: a row already there is never rewritten or dropped, and a row with the same (ts, type) is
never added twice, so a rerun or an overlapping dump is safe. The phone keeps about one day of these events, so the
collector has to run at least twice a day; a day with no run loses that night for the phone proxy (docs/sleep.md).

A phone that is not reachable is one skipped run: no retry, no loop, exit 0. With --connect a network serial
(host:port) gets exactly one ``adb connect`` first. Nothing here sends, and the proxy stays a quiet phone: it is
never passed off as measured sleep. Output is words only: no path, device, time or count. Stdlib only, Python 3.9+.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time as _time
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Mapping, Optional

from . import state_reader

FILE = "screen-events.jsonl"
MARK = "screen-collect.json"            # the last run: {"at": epoch, "ok": bool, "result": <one of RESULTS>}
KEEP = ("KEYGUARD_HIDDEN",)             # an unlock; every other usagestats type is left on the phone
SERIAL_KEY, SERIAL_ENV = "screen_adb_serial", "LIMITLESS_SCREEN_SERIAL"
ADB_ENV = "LIMITLESS_ADB_BIN"
ADB_TIMEOUT_S = 60
ADDED, UNCHANGED, WOULD_ADD = "added", "unchanged", "would add (dry run)"
NO_EVENTS, SKIPPED, NO_SERIAL, BAD_ZONE = "no unlock in the dump", "skipped: phone not reachable", \
    "skipped: no phone serial set", "skipped: phone time zone unknown"
RESULTS = (ADDED, UNCHANGED, WOULD_ADD, NO_EVENTS, SKIPPED, NO_SERIAL, BAD_ZONE)
_LINE = re.compile(r'time="(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"\s+type=([A-Z_]+)\s+package=(\S+)')
_NET_SERIAL = re.compile(r"^[A-Za-z0-9_.\-\[\]:]+:\d{1,5}$")


def zone(name) -> Optional[tzinfo]:
    """The IANA zone ``name`` (e.g. the phone's persist.sys.timezone); None when it is not one."""
    if not isinstance(name, str) or not name.strip():
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name.strip())
    except Exception:  # noqa: BLE001 - an unknown zone is no zone, never a traceback
        return None


def parse(text, tz: Optional[tzinfo]) -> list:
    """``{"ts": epoch_ms, "type", "pkg"}`` for each KEEP line of dumpsys usagestats ``text``, oldest first, each
    (ts, type) once. ``tz`` is the phone's zone (None: this host's local zone). A line that does not parse is
    skipped; never raises."""
    seen, out = set(), []
    for m in _LINE.finditer(text if isinstance(text, str) else ""):
        if m.group(2) not in KEEP:
            continue
        try:
            dt = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
            ts = int((dt.replace(tzinfo=tz) if tz is not None else dt).timestamp() * 1000)
        except (ValueError, OverflowError, OSError):
            continue
        key = (ts, m.group(2))
        if key not in seen:
            seen.add(key)
            out.append({"ts": ts, "type": m.group(2), "pkg": m.group(3)})
    return sorted(out, key=lambda r: r["ts"])


def _key(row):
    if not isinstance(row, dict):
        return None
    ts = row.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    return int(ts), row.get("type")


def merge(existing, rows) -> tuple:
    """(``existing`` unchanged, the rows of ``rows`` not already in it by (ts, type), oldest first)."""
    existing = list(existing) if isinstance(existing, (list, tuple)) else []
    seen = {k for k in map(_key, existing) if k is not None}
    new = []
    for r in sorted((r for r in rows or () if _key(r) is not None), key=lambda r: r["ts"]):
        if _key(r) not in seen:
            seen.add(_key(r))
            new.append(r)
    return existing, new


def _write_private(path: Path, text: str) -> None:
    """Temp file in the same folder, mode 0600, then rename: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def collect(state_dir, text, tz: Optional[tzinfo], write: bool = False) -> str:
    """Merge the unlocks in ``text`` into ``state_dir``/screen-events.jsonl; returns one of RESULTS.

    The file's own bytes are kept as they are (a line this module cannot read is not dropped); new rows go after
    them. A dry run (``write`` false) reads only."""
    rows = parse(text, tz)
    if not rows:
        return NO_EVENTS
    path = Path(state_dir) / FILE
    try:
        old = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        old = ""
    existing = []
    for ln in old.splitlines():
        try:
            existing.append(json.loads(ln))
        except ValueError:
            continue
    _, new = merge(existing, rows)
    if not new:
        return UNCHANGED
    if not write:
        return WOULD_ADD
    body = old if not old or old.endswith("\n") else old + "\n"
    _write_private(path, body + "".join(json.dumps(r, separators=(", ", ": ")) + "\n" for r in new))
    return ADDED


def mark(state_dir, result: str, now: float) -> None:
    """Record the last run for whoever checks the collector is alive; a failed mark never stops the run."""
    try:
        _write_private(Path(state_dir) / MARK, json.dumps(
            {"at": int(now), "ok": result in (ADDED, UNCHANGED, NO_EVENTS), "result": result}) + "\n")
    except OSError:
        pass


def _adb(adb: str, args: list, run=subprocess.run) -> Optional[str]:
    """stdout of one adb call; None when it did not run, failed or timed out. One try, never a retry."""
    try:
        r = run([adb] + args, capture_output=True, text=True, timeout=ADB_TIMEOUT_S, errors="replace")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return r.stdout if r.returncode == 0 else None


def serial(env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None) -> Optional[str]:
    """The phone's adb serial: $LIMITLESS_SCREEN_SERIAL, else config ``screen_adb_serial``; None when unset."""
    env = os.environ if env is None else env
    v = env.get(SERIAL_ENV) or state_reader.config(env, home).get(SERIAL_KEY)
    return v.strip() if isinstance(v, str) and v.strip() else None


def from_phone(ser: str, adb: str, connect: bool = False, run=subprocess.run) -> tuple:
    """(dump text, zone) read from the phone, or (None, <why in RESULTS>). Read-only shell calls only."""
    if connect and _NET_SERIAL.match(ser):
        _adb(adb, ["connect", ser], run)                       # one attempt; the dump below says if it worked
    name = _adb(adb, ["-s", ser, "shell", "getprop", "persist.sys.timezone"], run)
    if name is None:
        return None, SKIPPED
    tz = zone(name)
    if tz is None:
        return None, BAD_ZONE
    text = _adb(adb, ["-s", ser, "shell", "dumpsys", "usagestats"], run)
    return (None, SKIPPED) if text is None else (text, tz)


def main(argv=None, env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None,
         run=subprocess.run, out=None, now: Optional[float] = None) -> int:
    """bin/limitless-screen-collect. Exit 0 for every run that ended in one of RESULTS (a phone that is not
    reachable is a skipped run, not an error), 1 when the state dir could not be written, 2 for a usage error."""
    env = os.environ if env is None else env
    out = sys.stdout if out is None else out
    ap = argparse.ArgumentParser(prog="limitless-screen-collect", description="Phone unlocks into "
                                 "screen-events.jsonl over read-only adb. Dry run unless --write.")
    ap.add_argument("--write", action="store_true", help="append the new rows (default: dry run, nothing written)")
    ap.add_argument("--serial", help=f"adb serial of the phone (default: ${SERIAL_ENV}, else config {SERIAL_KEY})")
    ap.add_argument("--connect", action="store_true", help="one `adb connect` first when the serial is host:port")
    ap.add_argument("--from-file", help="read a saved dumpsys usagestats dump instead of the phone")
    ap.add_argument("--tz", help="IANA zone of the times in --from-file (default: this host's local zone)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if args.tz and not args.from_file:
        print("limitless-screen-collect: --tz needs --from-file", file=sys.stderr)
        return 2
    state = state_reader.state_dir(env, home)
    text, tz, result = None, None, None
    if args.from_file:
        tz = zone(args.tz) if args.tz else None
        if args.tz and tz is None:
            print("limitless-screen-collect: --tz is not a known zone", file=sys.stderr)
            return 2
        try:
            text = Path(args.from_file).read_text(encoding="utf-8", errors="replace")
        except OSError:
            print("limitless-screen-collect: the dump file could not be read", file=sys.stderr)
            return 2
    else:
        ser = args.serial or serial(env, home)
        adb = env.get(ADB_ENV) or shutil.which("adb")
        if not ser:
            result = NO_SERIAL
        elif not adb:
            result = SKIPPED
        else:
            text, got = from_phone(ser, adb, args.connect, run)
            if text is None:
                result = got
            else:
                tz = got
    if result is None:
        try:
            result = collect(state, text, tz, write=args.write)
        except OSError:
            print("screen events: not written (the state dir could not be written)", file=out)
            return 1
    if args.write:
        mark(state, result, _time.time() if now is None else now)
    print(f"screen events: {result}", file=out)
    return 0
