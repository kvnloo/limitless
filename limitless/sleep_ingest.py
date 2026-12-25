"""The phone's Sleep mode push: one JSON payload in, at most one sleepmode.jsonl row out (bin/limitless-sleep-ingest).

    payload(text)                            # {"on": bool, "rule"?: str, "source"?: str} or a ValueError
    ingest(state_dir, text, now, write, env, run) -> [lines]

The payload is ``{"on": bool, "rule"?: str, "source": "phone"}``. A change against the last row appends one row
in the sleepmode.py contract plus ``"source": "push"``; a same-state repeat appends nothing (dedupe). With
``write`` the poll heartbeat ``sleepmode-poll.json`` is written too (atomic), and while the result is an
autonomous night (autonomy.state) the activation's one Night run card is created (night_queue.dispatch; a
second on in the same activation creates nothing). Without ``write`` it is a dry run: nothing is written or run.
Sleep off creates nothing and stops nothing. Poller rows and their POLL_FRESH_S rule are untouched.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Mapping, Optional

from . import autonomy, night_queue, sleepmode


def payload(text: str) -> dict:
    """The validated payload; ValueError when it is not a JSON object with a boolean ``on``."""
    try:
        p = json.loads(text or "")
    except ValueError:
        raise ValueError("the payload is not JSON") from None
    if not isinstance(p, dict) or not isinstance(p.get("on"), bool):
        raise ValueError("the payload needs a boolean \"on\"")
    if p.get("rule") is not None and not isinstance(p.get("rule"), str):
        raise ValueError("\"rule\" must be a string")
    return p


def row(p: dict, now: float) -> dict:
    r = {"at": night_queue.iso(now), "on": p["on"], "source": sleepmode.PUSH}
    if p["on"] and isinstance(p.get("rule"), str) and p["rule"].strip():
        r["rule"] = p["rule"].strip()
    return r


def _append(path: Path, r: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(r) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _write_poll(path: Path, now: float) -> None:
    d = path.parent
    fd, tmp = tempfile.mkstemp(prefix=".sleepmode-poll-", suffix=".tmp", dir=str(d))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"at": night_queue.iso(now), "ok": True, "source": sleepmode.PUSH}, f)
            f.write("\n")
        os.replace(tmp, path.with_name(sleepmode.POLL_FILE))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def ingest(state_dir, text: str, now: float, write: bool = False, env: Optional[Mapping[str, str]] = None,
           run: Callable = subprocess.run) -> list:
    """Plain lines saying what was (or, dry run, would be) done. Raises ValueError for a bad payload."""
    env = os.environ if env is None else env
    p = payload(text)
    path = sleepmode.path(state_dir, env)
    got = sleepmode.read(path) or []
    changed = not got or got[-1][1]["on"] != p["on"]
    word = "on" if p["on"] else "off"
    lines = [f"Sleep mode {word}: " + ("a new row" if changed else "unchanged, no row (same as the last row)")]
    if write:
        if changed:
            _append(path, row(p, now))
        _write_poll(path, now)
        got = sleepmode.read(path) or []
    elif changed:
        got = got + [(now, row(p, now))]
    if p["on"] and autonomy.state(got, now) == autonomy.AUTONOMOUS:
        start = sleepmode.since(got)
        if start is not None:
            lines.append(night_queue.dispatch(state_dir, start, now, env, run=run, write=write))
    if not write:
        lines.append("dry run: nothing written (--write appends the row and creates the night card)")
    return lines
