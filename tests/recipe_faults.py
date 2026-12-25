"""Fault injection for health recipes: a clean synthetic NOOP reply, one thing broken at a time.

    reply(pattern, days, seed)   a clean sleep_summary(granularity=daily) reply whose nights hold steady, drift later,
                                 drift earlier or vary, shaped as NOOP sends it (AgentHealthReader.sleepSummary)
    FAULTS                       {fault: {variant: break_it(rows, rng) -> rows}}
    outcome_of(clean, broken)    what the recipe did with the broken reply, next to its answer for the clean one:
                                 raised | abstained | warned | warned before the fault too | silent, same answer |
                                 silent, WRONG answer

``python3 -I tests/recipe_faults.py`` prints the whole table. Everything here is synthetic.
"""
from __future__ import annotations

import collections
import json
import os
import random
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from limitless import recipe  # noqa: E402

PATTERNS = ("steady", "later", "earlier", "varies")
WINDOWS = (7, 14)
LAST = datetime(2026, 11, 30)
RAISED, ABSTAINED, WARNED = "raised", "abstained", "warned"
ALREADY, SAME, WRONG = "warned before the fault too", "silent, same answer", "silent, WRONG answer"
OUTCOMES = (RAISED, ABSTAINED, WARNED, ALREADY, SAME, WRONG)
NAN = float("nan")


def spec(days: int) -> dict:
    return {"v": 0, "title": "Sleep regularity", "compute": "regularity",
            "input": {"category": "sleep", "series": "sleep_times", "days": days},
            "claim": {"rung": "association", "cite": "synthetic"}}


def _row(start: datetime, end: datetime) -> dict:
    return {"wakeDay": end.date().isoformat(), "bed": start.strftime("%H:%M"), "wake": end.strftime("%H:%M"),
            "durationMin": float(round((end - start).total_seconds() / 60)), "efficiency": 91.0}


def _ends(row: dict) -> tuple:
    end = datetime.fromisoformat(f"{row['wakeDay']}T{row['wake']}")
    return end - timedelta(minutes=row["durationMin"]), end


def clean_rows(pattern: str, days: int, seed: int, jitter: float = 12.0) -> list:
    """``days`` nights ending on LAST, oldest first; ``jitter`` is the night-to-night spread in minutes."""
    rng = random.Random(f"{pattern}/{days}/{seed}")
    per_night = {"later": 170.0, "earlier": -170.0}.get(pattern, 0.0) / (days - 1)
    rows = []
    for i in range(days):
        off = rng.uniform(-200, 200) if pattern == "varies" else rng.gauss(0, jitter) + per_night * (i - (days - 1) / 2)
        start = LAST - timedelta(days=days - i) + timedelta(hours=23, minutes=15 + round(off))
        rows.append(_row(start, start + timedelta(minutes=465 + round(rng.gauss(0, jitter)))))
    return rows


def as_reply(rows, days: int) -> dict:
    return {"window": {"from": (LAST - timedelta(days=days - 1)).date().isoformat(), "to": LAST.date().isoformat(),
                       "days": days}, "granularity": "nightly", "nights": len(rows or ()), "sessions": rows}


def reply(pattern: str, days: int, seed: int) -> dict:
    return as_reply(clean_rows(pattern, days, seed), days)


# --- the faults: each takes the clean rows and returns broken ones ------------------------------------------------

def _some(rows: list, rng: random.Random, n: int) -> set:
    """``n`` consecutive nights, not always the same ones."""
    at = rng.randrange(0, len(rows) - n + 1)
    return set(range(at, at + n))


def _edit(rows, which, **change) -> list:
    return [{**r, **{k: f(r) for k, f in change.items()}} if i in which else r for i, r in enumerate(rows)]


def _half(rows) -> range:
    return range(len(rows) // 2, len(rows))


def _shift(rows, which, hours: float) -> list:
    return [_row(*(t + timedelta(hours=hours) for t in _ends(r))) if i in which else r for i, r in enumerate(rows)]


def _minutes(clock: str) -> int:
    return int(clock[:2]) * 60 + int(clock[3:])


def _twelve(clock: str) -> str:
    return f"{(int(clock[:2]) - 1) % 12 + 1:02d}{clock[2:]}"


def _redate(rows, order) -> list:
    return [{**r, "wakeDay": rows[j]["wakeDay"]} for r, j in zip(rows, order)]


def _shuffled(n: int, rng: random.Random) -> list:
    order = list(range(n))
    while order == list(range(n)):
        rng.shuffle(order)
    return order


def _last_month(rows: list) -> dict:
    old = as_reply(_shift(rows, range(99), -30 * 24), len(rows))
    back = {k: (datetime.fromisoformat(old["window"][k]) - timedelta(days=30)).date().isoformat() for k in ("from", "to")}
    return {**old, "window": {**old["window"], **back}}


_SWAP = {"bed": lambda r: r["wake"], "wake": lambda r: r["bed"]}
_NAN = {"bed": lambda r: NAN, "wake": lambda r: NAN, "durationMin": lambda r: NAN}

FAULTS = {
    "missing days": {
        "one night gone": lambda rows, g: [r for k in (_some(rows, g, 1),) for i, r in enumerate(rows)
                                           if i not in k],
        "three nights in a row gone": lambda rows, g: [r for k in (_some(rows, g, 3),) for i, r in enumerate(rows)
                                                       if i not in k],
        "the last two nights gone": lambda rows, g: rows[:-2],
        "an old week in place of this one": lambda rows, g: [
            _row(*(t - timedelta(days=30) for t in _ends(r))) for r in rows],
        "last month's whole reply": lambda rows, g: _last_month(rows),
    },
    "duplicated days": {
        "one night listed twice": lambda rows, g: [r for k in (_some(rows, g, 1),) for i, r in enumerate(rows)
                                                   for _ in range(2 if i in k else 1)],
        "every night listed twice": lambda rows, g: [r for r in rows for _ in range(2)],
        "three nights listed three times": lambda rows, g: [r for r in rows[-3:] for _ in range(3)],
        "two different nights on one date": lambda rows, g: _redate(rows, [0, 0] + list(range(2, len(rows)))),
    },
    "wrong units": {
        "duration in hours": lambda rows, g: _edit(rows, range(99), durationMin=lambda r: r["durationMin"] / 60),
        "duration in seconds": lambda rows, g: _edit(rows, range(99), durationMin=lambda r: r["durationMin"] * 60),
        "duration in hours, three nights": lambda rows, g: _edit(rows, _some(rows, g, 3),
                                                                 durationMin=lambda r: r["durationMin"] / 60),
        "clock times as minutes of the day": lambda rows, g: _edit(
            rows, range(99), bed=lambda r: _minutes(r["bed"]), wake=lambda r: _minutes(r["wake"])),
        "twelve-hour clock without am or pm": lambda rows, g: _edit(
            rows, range(99), bed=lambda r: _twelve(r["bed"]), wake=lambda r: _twelve(r["wake"])),
    },
    "constant signal": {
        "every night the same times": lambda rows, g: [{**rows[0], "wakeDay": r["wakeDay"]} for r in rows],
        "every bedtime the same": lambda rows, g: [_row(e.replace(hour=0, minute=0) - timedelta(minutes=50), e)
                                                   for _, e in map(_ends, rows)],
        "two nights taking turns": lambda rows, g: [{**rows[i % 2], "wakeDay": r["wakeDay"]}
                                                    for i, r in enumerate(rows)],
        "the last three nights filled with the first three": lambda rows, g: rows[:-3] + [
            {**a, "wakeDay": b["wakeDay"]} for a, b in zip(rows[:3], rows[-3:])],
        "stuck for the last three nights": lambda rows, g: rows[:-3] + [
            {**rows[-3], "wakeDay": r["wakeDay"]} for r in rows[-3:]],
    },
    "shuffled dates": {
        "rows out of order": lambda rows, g: [rows[j] for j in _shuffled(len(rows), g)],
        "dates dealt to the wrong nights": lambda rows, g: _redate(rows, _shuffled(len(rows), g)),
        "dates dealt wrong, then sorted": lambda rows, g: sorted(_redate(rows, _shuffled(len(rows), g)),
                                                                 key=lambda r: r["wakeDay"]),
    },
    "time zone shift": {
        "every night by five hours": lambda rows, g: _shift(rows, range(99), 5),
        "from mid-window, one hour": lambda rows, g: _shift(rows, _half(rows), 1),
        "from mid-window, three hours": lambda rows, g: _shift(rows, _half(rows), 3),
        "from mid-window, back eight hours": lambda rows, g: _shift(rows, _half(rows), -8),
        "bedtimes only, by five hours": lambda rows, g: _edit(rows, range(99), bed=lambda r: _row(
            _ends(r)[0] + timedelta(hours=5), _ends(r)[1])["bed"]),
        "the last night only, five hours": lambda rows, g: _shift(rows, {len(rows) - 1}, 5),
        "a middle night only, five hours": lambda rows, g: _shift(rows, {len(rows) // 2}, 5),
        "one bedtime only, one hour": lambda rows, g: _edit(rows, {len(rows) // 2}, bed=lambda r: _row(
            _ends(r)[0] + timedelta(hours=1), _ends(r)[1])["bed"]),
        "every other night by five hours": lambda rows, g: _shift(rows, range(0, 99, 2), 5),
    },
    "NaN runs": {
        "three nights in a row": lambda rows, g: _edit(rows, _some(rows, g, 3), **_NAN),
        "every night": lambda rows, g: _edit(rows, range(99), **_NAN),
        "duration only, three nights": lambda rows, g: _edit(rows, _some(rows, g, 3), durationMin=lambda r: NAN),
        "null rows": lambda rows, g: [None if i in k else r for k in (_some(rows, g, 3),) for i, r in enumerate(rows)],
    },
    "too few samples": {
        "three nights": lambda rows, g: rows[-3:],
        "no nights": lambda rows, g: [],
        "no nightly rows in the reply": lambda rows, g: None,
    },
    "swapped labels": {
        "bed and wake, every night": lambda rows, g: _edit(rows, range(99), **_SWAP),
        "bed and wake, three nights": lambda rows, g: _edit(rows, _some(rows, g, 3), **_SWAP),
        "duration and efficiency": lambda rows, g: _edit(
            rows, range(99), durationMin=lambda r: r["efficiency"], efficiency=lambda r: r["durationMin"]),
    },
}


def broken(pattern: str, days: int, seed: int, fault: str, variant: str) -> dict:
    """The clean reply with one fault in it, through JSON as it would arrive."""
    rng = random.Random(f"{fault}/{variant}/{pattern}/{days}/{seed}")
    out = FAULTS[fault][variant](clean_rows(pattern, days, seed), rng)
    return json.loads(json.dumps(out if isinstance(out, dict) else as_reply(out, days)))


def run(data: dict, days: int) -> dict:
    return recipe.run(spec(days), data, LAST.date())


def _caveats(got: dict) -> set:
    return set(got["label"].split("; ")[1:]) if "label" in got else set()


def outcome_of(clean: dict, run_broken) -> str:
    """How the recipe took the broken reply; ``clean`` is its answer for the unbroken one. A caveat the clean
    reply also gets is on the card, but it is not a warning about the fault, so it is counted apart."""
    try:
        got = run_broken()
    except Exception:  # noqa: BLE001 - raising is one of the accepted answers
        return RAISED
    if got["status"] != recipe.COMPLETED:
        return ABSTAINED
    if _caveats(got) - _caveats(clean):
        return WARNED
    if _caveats(got):
        return ALREADY
    return SAME if got["band"] == clean["band"] else WRONG


def table(seeds: int = 50, run=run, windows=WINDOWS) -> dict:
    """{(fault, variant): Counter of outcomes} over every pattern, window and seed."""
    out = {}
    for fault, variants in FAULTS.items():
        for variant in variants:
            c = out[fault, variant] = collections.Counter()
            for pattern in PATTERNS:
                for days in windows:
                    for seed in range(seeds):
                        clean = run(reply(pattern, days, seed), days)
                        c[outcome_of(clean, lambda: run(broken(pattern, days, seed, fault, variant), days))] += 1
    return out


def render(counts: dict) -> str:
    rows = ["| Fault | How it was broken | " + " | ".join(OUTCOMES) + " |", "|---|---|" + "---:|" * len(OUTCOMES)]
    rows += [f"| {f} | {v} | " + " | ".join(str(c[o]) if c[o] else "" for o in OUTCOMES) + " |"
             for (f, v), c in counts.items()]
    return "\n".join(rows)


def false_alarms(seeds: int = 50, windows=WINDOWS) -> dict:
    """{pattern: Counter of the caveats, or of the reason, clean replies get}: what the checks cost."""
    return {p: collections.Counter(c for d in windows for s in range(seeds) for got in (run(reply(p, d, s), d),)
                                   for c in (_caveats(got) or [got.get("reason", "no caveat")])) for p in PATTERNS}


if __name__ == "__main__":
    for w in WINDOWS:
        print(f"\n{w}-day recipe, {len(PATTERNS)} patterns x 50 seeds per row\n")
        print(render(table(windows=(w,))))
        print("\nclean replies:", {p: dict(c) for p, c in false_alarms(windows=(w,)).items()})
