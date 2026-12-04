"""The last analysed workout set, in words, from Form Coach (a separate local app), read-only.

    got = last_line(rows, readiness)   # rows: Form Coach session rows, newest first; readiness: low|moderate|high|None
    # {"line": "Last overhead press session: elbow does not lock out at the top, lowering too fast",
    #  "load": "keep the planned load" | "consider a lighter load today" | None, "because": ..., "word": ...}
    read_rows(db_path, limit)          # the done sessions from Form Coach's formcoach.db, newest first (read-only URI)

The line names the exercise and its fault labels (the analysis's own words), or "no faults flagged". A generic
(no-spec) exercise never names a fault: the line says so. Every digit is dropped from the line, so a fault text that
carries a number (a "median 12 deg") never reaches the prompt; numbers stay in the Form Coach app.

``load`` is an offer, never a plan: a low readiness label offers a lighter load, moderate or high keeps the planned
load, unknown readiness says nothing about load. No amount, no percentage, no medical, supplement or dose advice.
Nothing is written, scheduled or sent. Config ``formcoach_db`` points at formcoach.db; unset is off. Stdlib only.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable, Mapping, Optional

from . import envelope

MODALITY = "measured"  # Form Coach measured the set from video
NO_DB = "no Form Coach database set (formcoach_db)"
NO_SESSION = "no analysed workout set yet"
LIGHTER = "consider a lighter load today"
KEEP = "keep the planned load"
_UNIT = r"(?:\s+(?:deg|degrees?|cm|mm|m/s|s|sec|seconds?|ms|w|watts?|kg|lb|reps?|%|°)\b)?"
_DIGITS = re.compile(r"\s*\([^)]*\d[^)]*\)|\s*-\s+.*$|[^\s,;:()]*\d[^\s,;:()]*" + _UNIT, re.I)


def words(text: str) -> str:
    """Text with any parenthetical or token carrying a digit (and its unit) removed, and the cue after ' - ' cut."""
    out = _DIGITS.sub("", text or "")
    out = re.sub(r"\s{2,}", " ", out).strip(" ,;:")
    return "" if any(c.isdigit() for c in out) else out


def _fault_words(summary: Mapping) -> list:
    seen, out = set(), []
    for t in summary.get("fault_labels") or ():
        w = words(str(t)).lower()
        if w and w not in seen:
            seen.add(w)
            out.append(w)
    return out


def last_line(rows: Iterable[Mapping], readiness: Optional[str] = None) -> dict:
    row = next(iter(rows or ()), None)
    if not row:
        return {"word": NO_SESSION, "line": None, "load": None, "because": NO_SESSION}
    s = row.get("summary") or {}
    # a family spec's name ("Hip hinge (Romanian ...)") reads better than the logged name; generic has no family
    raw = row.get("exercise") if s.get("generic") else (s.get("exercise_name") or row.get("exercise"))
    name = words(str(raw or "workout")).split(" (")[0].lower() or "workout"
    if s.get("generic"):
        body = "reps and tempo only (no form rules for this exercise)"
    else:
        faults = _fault_words(s)
        body = ", ".join(faults[:3]) if faults else "no faults flagged"
    line = f"Last {name} session: {body}"
    load = {"low": LIGHTER, "moderate": KEEP, "high": KEEP}.get(readiness or "")
    because = "the last analysed set" + (f", and a {readiness} readiness label" if load else "")
    if any(c.isdigit() for c in line + because):
        return {"word": NO_SESSION, "line": None, "load": None, "because": "the last set could not be put in words"}
    return {"word": "set", "line": line, "load": load, "because": because}


def read_rows(db_path: Path, limit: int = 5) -> list:
    uri = f"file:{Path(db_path).resolve()}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=2) as c:
        c.row_factory = sqlite3.Row
        rows = c.execute("select exercise, created_utc, summary_json from sessions where status='done' "
                         "order by created_utc desc limit ?", (limit,)).fetchall()
    return [{"exercise": r["exercise"], "created_utc": r["created_utc"],
             "summary": json.loads(r["summary_json"] or "{}")} for r in rows]


def count_between(db_path: Path, lo_s: float, hi_s: float) -> Optional[int]:
    """Analysed (done) Form Coach sessions created in [lo_s, hi_s) epoch seconds, for the flow ledger; None when the
    database cannot be read. Only a count leaves this function: no exercise, no fault, no number."""
    try:
        with sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True, timeout=2) as c:
            stamps = [r[0] for r in c.execute("select created_utc from sessions where status='done'")]
    except (sqlite3.Error, OSError):
        return None
    n = 0
    for s in stamps:
        try:
            t = datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        n += lo_s <= t < hi_s
    return n


def _age_h(created_utc: Optional[str], now: float) -> Optional[float]:
    try:
        t = datetime.fromisoformat(str(created_utc).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
    return max(0.0, (now - t) / 3600)


def tool(cfg: Mapping, readiness: Optional[str], now: Optional[float] = None) -> dict:
    """limitless_workout: the envelope. Off without config; an unreadable database is a null value with a reason.
    The age is the newest analysed set's, so an old set reads as stale evidence."""
    path = cfg.get("formcoach_db") if isinstance(cfg, Mapping) else None
    if not isinstance(path, str) or not path:
        return envelope.envelope(None, MODALITY, None, reason=NO_DB)
    try:
        rows = read_rows(Path(path).expanduser())
    except (sqlite3.Error, OSError, ValueError):
        return envelope.envelope(None, MODALITY, None, reason="the Form Coach database could not be read")
    got = last_line(rows, readiness)
    age = _age_h(rows[0]["created_utc"], time.time() if now is None else now) if rows else None
    value = {"label": got["word"], "line": got["line"], "load": got["load"], "because": got["because"]}
    return envelope.with_label(envelope.envelope(value, MODALITY, age),
                               {"label": got["word"], "tier": "T1", "modality": MODALITY})
