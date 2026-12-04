"""v0 health recipes and the truth label (kvnloo/limitless#184, ADR section 6).

A recipe is data, not code: one input from a fixed list, one computation from a fixed list, one claim.

    {"v": 0, "title": str,
     "input": {"category": "sleep", "series": "sleep_times", "days": 7..14},
     "compute": "regularity",
     "claim": {"rung": <strength.LADDER>, "cite": str}}

``parse`` fails closed: an unknown key or value, or any string that names a host, a path or a capability
(``net.*``, ``fs.*``, ``tool.*``, ``://``, a slash) is refused, so a recipe cannot reach anything Limitless
did not hand it. ``run`` maps NOOP's nightly rows to a band word and never raises; it never returns a number.
``truth_label`` is the rung a card may show: the lower of the manifest's and the recipe's claim, capped at
association for every package nobody has reviewed (all of them, in v0).
"""
from __future__ import annotations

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
UNKNOWN = {"band": "unknown", "label": "unknown: too few nights with sleep times"}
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


def _clock(s: Any) -> Optional[dtime]:
    try:
        return datetime.strptime(s, "%H:%M").time() if isinstance(s, str) else None
    except ValueError:
        return None


def _span(row: Any) -> Optional[tuple]:
    """One NOOP nightly row {wakeDay, bed, wake} -> (wakeDay, (start_s, end_s)) on a UTC clock face."""
    if not isinstance(row, dict):
        return None
    wake_day = row.get("wakeDay")
    try:
        day = date.fromisoformat(wake_day) if isinstance(wake_day, str) else None
    except ValueError:
        return None
    bed, wake = _clock(row.get("bed")), _clock(row.get("wake"))
    if day is None or bed is None or wake is None:
        return None
    end = datetime.combine(day, wake, timezone.utc)
    start = datetime.combine(day if bed < wake else day - timedelta(days=1), bed, timezone.utc)
    return day.isoformat(), (start.timestamp(), end.timestamp())


def run(r: dict, sessions: Any) -> dict:
    """``{band, label}`` for NOOP's nightly sleep rows; ``unknown`` when there are too few to say. Never raises."""
    days = r["input"]["days"]
    spans = [s for s in map(_span, sessions if isinstance(sessions, list) else []) if s is not None][-days:]
    nights = [{"night": d, "wearable": list(span)} for d, span in spans]
    try:
        k = regularity.regularity(nights, tz=timezone.utc)["wearable"]
    except Exception:  # noqa: BLE001 - malformed rows are unknown, never a guess
        return dict(UNKNOWN)
    if not k.get("known") or k.get("pattern") not in BANDS:
        return dict(UNKNOWN)
    return {"band": k["pattern"], "label": BANDS[k["pattern"]]}


def truth_label(manifest: dict, claim: dict, review_state: str) -> dict:
    """The rung a card shows: the lower of what the manifest and the recipe claim, capped at association
    unless reviewed (no package is, in v0). ``{rung, words, capped}``, digit-free."""
    del review_state  # v0: no package is reviewed, so the cap always applies (ADR section 6, #187 adds review)
    claimed = [c for c in (manifest.get("claim_class"), (claim or {}).get("rung")) if c in LADDER]
    rung = min(claimed, key=LADDER.index) if claimed else "measured"
    capped = LADDER.index(rung) > LADDER.index(CAP)
    rung = CAP if capped else rung
    return {"rung": rung, "words": RUNG_WORDS[rung], "capped": capped}
