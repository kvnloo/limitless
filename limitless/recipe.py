"""v0 health recipes and the truth label (kvnloo/limitless#184, ADR section 6).

A recipe is data, not code: one input from a fixed list, one computation from a fixed list, one claim.

    {"v": 0, "title": str,
     "input": {"category": "sleep", "series": "sleep_times", "days": 7..14},
     "compute": "regularity",
     "claim": {"rung": <strength.LADDER>, "cite": str}}

``parse`` fails closed: an unknown key or value, or any string that names a host, a path or a capability
(``net.*``, ``fs.*``, ``tool.*``, ``://``, a slash) is refused, so a recipe cannot reach anything Limitless
did not hand it. ``run`` maps NOOP's sleep reply to a band word and never raises; it never returns a number.
Its ``status`` is one of three words: ``completed`` (a band and a label), ``unavailable`` (it is on, but this
input gives no answer) or ``disabled`` (the owner has it off; only the shelf says that). Anything but completed
carries a plain ``reason`` and no band, so there is no card and no truth label: a rung is for a claim, and
nothing was claimed. Input that contradicts itself is unavailable; whole but doubtful input is a caveat in the label.
``truth_label`` is the rung a card may show: the lower of the manifest's and the recipe's claim, capped at
association for every package nobody has reviewed (all of them, in v0).
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Optional

from . import regularity
from .strength import LADDER

V = 0
INPUTS = {("sleep", "sleep_times"): (7, 14)}  # (category, series) -> allowed days range
COMPUTES = ("regularity",)
CAP = "association"          # the highest rung an unreviewed package may show; v0 has no review, so every package
RUNG_WORDS = {"measured": "measured: read from a device", "derived": "derived: worked out from measurements",
              "association": "association: seen together, not shown to cause"}
BANDS = regularity.WORDS
STATUSES = COMPLETED, UNAVAILABLE, DISABLED = "completed", "unavailable", "disabled"
NO_NIGHTS = "NOOP sent no nightly sleep times"
NOT_NOW = "the sleep times are not from the days asked for"
UNUSABLE = "some nights have no usable sleep times"
BAD_DATES = "the nights repeat, overlap or are out of order"
BAD_LENGTH = "bed and wake times do not match the length of the night"
STUCK = "every night has the very same times, as a stuck reading would"
TOO_FEW = "too few nights with sleep times"
UNREADABLE = "the sleep times could not be read"
REASONS = (NO_NIGHTS, NOT_NOW, UNUSABLE, BAD_DATES, BAD_LENGTH, STUCK, TOO_FEW, UNREADABLE)
MISSING = "some nights missing"
SPLIT = "two sleeps on one day"
REPEATS = "some times repeat exactly"
JUMP = "one jump, as after travel or a clock change"
ONE_NIGHT = "one night decides it"
CAVEATS = (MISSING, SPLIT, REPEATS, JUMP, ONE_NIGHT)   # the last two never come together: a label fits the card
_FORBIDDEN = re.compile(r"^\s*(net|fs|tool|exec|env|http|https|file)\s*[.:]|://|[/\\]|\.\.", re.IGNORECASE)
_KEYS = {"v", "title", "input", "compute", "claim"}


def _text(v: Any, limit: int = 300) -> bool:
    return isinstance(v, str) and 0 < len(v.strip()) <= limit and not _FORBIDDEN.search(v)


def parse(r: Any) -> tuple[Optional[dict], list[str]]:
    """``(recipe, [])`` or ``(None, reasons)``."""
    if not isinstance(r, dict):
        return None, ["not_an_object"]
    why = [f"unknown_key: {k}" for k in sorted(set(r) - _KEYS, key=str)]
    why += [f"missing_key: {k}" for k in sorted(_KEYS - set(r))]
    if why:
        return None, why
    if r["v"] != V or isinstance(r["v"], bool):
        why.append("bad_v: zero")
    if not _text(r["title"], 80):
        why.append("bad_title: plain text, no paths or hosts")
    inp = r["input"]
    if not isinstance(inp, dict) or set(inp) != {"category", "series", "days"}:
        why.append("bad_input: {category, series, days}")
    else:
        rng = INPUTS.get((inp["category"], inp["series"])) if all(isinstance(inp[k], str)
                                                                    for k in ("category", "series")) else None
        if rng is None:
            why.append(f"bad_input: {inp['category']!r}/{inp['series']!r} is not an input a recipe may read")
        elif isinstance(inp["days"], bool) or not isinstance(inp["days"], int) or not rng[0] <= inp["days"] <= rng[1]:
            why.append("bad_input: days from seven to fourteen")
    if r["compute"] not in COMPUTES:
        why.append(f"bad_compute: {r['compute']!r} is not one of {', '.join(COMPUTES)}")
    claim = r["claim"]
    if not isinstance(claim, dict) or set(claim) != {"rung", "cite"}:
        why.append("bad_claim: {rung, cite}")
    else:
        if claim["rung"] not in LADDER:
            why.append(f"bad_claim: rung one of {', '.join(LADDER)}")
        if not _text(claim["cite"]):
            why.append("bad_claim: cite is plain text, no links or paths")
    return (None, why) if why else (r, [])


class _Unavailable(Exception):
    """The input gives no answer; the message is the reason."""


def _clock(s: Any) -> Optional[dtime]:
    try:
        return datetime.strptime(s, "%H:%M").time() if isinstance(s, str) else None
    except ValueError:
        return None


def _date(s: Any) -> Optional[date]:
    try:
        return date.fromisoformat(s) if isinstance(s, str) else None
    except ValueError:
        return None


def _night(row: Any) -> Optional[tuple]:
    """One NOOP nightly row {wakeDay, bed, wake, durationMin} -> (start, end, minutes by which the clock times and
    the length disagree) on a UTC clock face; None when any of the four is unusable."""
    if not isinstance(row, dict):
        return None
    day, bed, wake, length = _date(row.get("wakeDay")), _clock(row.get("bed")), _clock(row.get("wake")), \
        row.get("durationMin")
    if day is None or bed is None or wake is None or bed == wake:
        return None
    if isinstance(length, bool) or not isinstance(length, (int, float)) or not math.isfinite(length):
        return None
    end = datetime.combine(day, wake, timezone.utc)
    start = datetime.combine(day if bed < wake else day - timedelta(days=1), bed, timezone.utc)
    return start, end, abs((end - start).total_seconds() / 60 - length)


def _sse(ys: list) -> float:
    mean = sum(ys) / len(ys)
    return sum((y - mean) ** 2 for y in ys)


def _jumps(nights: list) -> bool:
    """Whether one step explains the midpoints better than a steady drift does. The step must be as large as a
    drift that counts and the nights as close to it as to a drift line (regularity's own two limits)."""
    mids = [(a + (b - a) / 2) for a, b, _ in nights]
    clock = [m.hour * 60 + m.minute + m.second / 60 for m in mids]
    mean, _ = regularity._circ(clock)
    ys = [regularity._signed(c, mean) for c in clock]
    xs = [float(b.toordinal()) for _, b, _ in nights]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    line = _sse(ys) - sum((x - mx) * (y - my) for x, y in zip(xs, ys)) ** 2 / _sse(xs)
    step, size = min((_sse(ys[:i]) + _sse(ys[i:]), abs(sum(ys[i:]) / len(ys[i:]) - sum(ys[:i]) / i))
                     for i in range(1, len(ys)))
    return step < line and size >= regularity.DRIFT_MIN and \
        math.sqrt(step / len(ys)) <= regularity.STEADY_SPREAD_MIN


def _pattern(nights: list, need: int = regularity.MIN_NIGHTS) -> Optional[str]:
    """regularity's band for the nights; None when it says unknown."""
    return regularity.regularity([{"night": b.date().isoformat(), "wearable": [a.timestamp(), b.timestamp()]}
                                  for a, b, _ in nights], need, timezone.utc)["wearable"]["pattern"]


def _one_a_date(sleeps: list) -> list:
    """One night a date. NOOP sends every sleep of three hours or more under the date it ended on. Two sleeps with less
    time between them than either lasted are one night with a wake in it; otherwise the longer one is the night. Raises
    _Unavailable when sleeps overlap or run backwards, or when every such pair lasts the same (nights sent twice)."""
    if any(b[0] < a[1] for a, b in zip(sleeps, sleeps[1:])):
        raise _Unavailable(BAD_DATES)
    nights, same = [], []
    for n in sleeps:
        p = nights[-1] if nights else None
        if p is None or n[1].date() != p[1].date():
            nights.append(n)
            continue
        was, now = p[1] - p[0], n[1] - n[0]
        same.append(was == now)
        if n[0] - p[1] < min(was, now):
            nights[-1] = (p[0], *n[1:])
        elif now > was:
            nights[-1] = n
    if same and all(same):
        raise _Unavailable(BAD_DATES)
    return nights


def _read(data: Any, days: int, today: date) -> tuple:
    """NOOP's sleep_summary reply -> (band, caveats). Raises _Unavailable unless the sleeps come oldest first, inside
    ``window``, each with a length that matches its clock times."""
    rows = data.get("sessions") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise _Unavailable(NO_NIGHTS)
    window = data.get("window")
    last = _date(window.get("to")) if isinstance(window, dict) else None
    if last is None or abs((last - today).days) > 1:      # the phone may be a time zone away from this host
        raise _Unavailable(NOT_NOW)
    sleeps = [n for n in map(_night, rows) if n is not None]
    if len(sleeps) < len(rows):
        raise _Unavailable(UNUSABLE)
    nights = _one_a_date(sleeps)
    dates = [end.date() for _, end, _ in nights]
    if dates and not last - timedelta(days=days) < dates[0] <= dates[-1] <= last:
        raise _Unavailable(NOT_NOW)
    # NOOP cuts clock times to the minute and rounds the length, so they agree to a minute. Daylight saving makes
    # one night in a window differ by an hour.
    off = [gap for _, _, gap in sleeps if gap > 1]
    clock_change = len(off) == 1 and abs(off[0] - 60) <= 1
    if off and not clock_change:
        raise _Unavailable(BAD_LENGTH)
    band = _pattern(nights)
    if band is None:
        raise _Unavailable(TOO_FEW)
    times = [(a.time(), b.time()) for a, b, _ in nights]
    beds, wakes = zip(*times)
    if len(set(times)) == 1:
        raise _Unavailable(STUCK)
    # the same times two nights running, or twice anywhere: one pair further apart can be chance
    repeats = len(set(beds)) == 1 or len(set(wakes)) == 1 or any(a == b for a, b in zip(times, times[1:])) or \
        len(times) - len(set(times)) > 1
    jump = clock_change or _jumps(nights)
    one_night = not jump and any(_pattern(nights[:i] + nights[i + 1:], len(nights) - 1) != band
                                 for i in range(len(nights)))
    found = {MISSING: len(nights) < days, SPLIT: len(nights) < len(sleeps), REPEATS: repeats, JUMP: jump,
             ONE_NIGHT: one_night}
    return band, [c for c in CAVEATS if found[c]]


def unavailable(reason: str) -> dict:
    return {"status": UNAVAILABLE, "reason": reason}


def run(r: dict, data: Any, today: date) -> dict:
    """``{status: completed, band, label}`` for NOOP's sleep_summary reply, else ``{status: unavailable, reason}``.
    The label is the band in words, then any caveats. ``today`` is this host's date. Never raises."""
    try:
        band, caveats = _read(data, r["input"]["days"], today)
        return {"status": COMPLETED, "band": band, "label": "; ".join([BANDS[band], *caveats])}
    except _Unavailable as exc:
        return unavailable(str(exc))
    except Exception:  # noqa: BLE001 - whatever else is wrong with the reply is no answer, never a guess
        return unavailable(UNREADABLE)


def truth_label(manifest: dict, claim: dict, review_state: str) -> dict:
    """The rung a card shows: the lower of what the manifest and the recipe claim, capped at association
    unless reviewed (no package is, in v0). ``{rung, words, capped}``, digit-free."""
    del review_state  # v0: no package is reviewed, so the cap always applies (ADR section 6, #187 adds review)
    claimed = [c for c in (manifest.get("claim_class"), (claim or {}).get("rung")) if c in LADDER]
    rung = min(claimed, key=LADDER.index) if claimed else "measured"
    capped = LADDER.index(rung) > LADDER.index(CAP)
    rung = CAP if capped else rung
    return {"rung": rung, "words": RUNG_WORDS[rung], "capped": capped}
