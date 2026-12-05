"""The Feynman push: one short intuition prompt at each cue the plugin already has. These cue lines have no push of
their own; the pushed coach (Kevin's override, 2026-12-05) is feynman_coach.py.

The moves come from Colin Galen's videos on intuition and learning (guess the idea before reading, ask how you
could have come up with it, treat it as a black box first, explain it simply and find the gap, change one part
and see if it still holds, re-solve from memory later). Each is answerable in under two minutes, by voice or text.

Cues (all event cues, never a clock time; the day is counted from the cue's own event):

- ``WAKE``: one line in the wake-up brief (bin/limitless-brief, brief_post.finalize ``feynman=``), a pretest
  before the day's first input. When a gap the person named is due, the line is the relearn prompt instead.
- ``TROUGH``: one line just before the explain-back offer on the state card (card.explain_offer), so it
  rides the one learning offer a trough gets and keeps every explain-back guard (trough only, after work landed,
  once per wake event; never in a peak, asleep, an unknown window, a focus block or focused mode).
- ``BEDTIME``: one line in the MIQ wind-down push (jobs_runner.body ``feynman_line=``), before its Reply line.

Topics are the person's own, from local config ``feynman_topics`` (a list of strings); none in code. A topic with
a digit is skipped (lines stay digit-free). Off until at least one topic is set, like palace_link; config
``feynman: false`` turns it off with topics kept.

Gaps: an answer saved with ``reply`` is a capture of ``kind: "feynman"`` (it reaches the idea ledger like every
capture); its "I could not explain X" phrases are its ``unknowns``. Those, and explain-back's, come back as the
wake prompt one, three and seven days after they were named (``due_gaps``), then close. Nothing is graded, no
follow-up is asked, a skipped prompt is not logged, and there is no score or streak. Only ``reply`` writes.
Stdlib only, Python 3.9+.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Iterable, Mapping, Optional

from . import capture
from .idea_ledger import _NUM
from .state_reader import parse_ts

WAKE, TROUGH, BEDTIME = "wake", "trough", "bedtime"
CUES = (WAKE, TROUGH, BEDTIME)
PREFIX = "Feynman: "
MOVES = {
    WAKE: (
        "before you read about {topic} today, guess the big idea in one line, then check it.",
        "how could you have come up with {topic} yourself? Say it in one line, then look.",
        "treat {topic} as a black box: what goes in, what comes out? Open it only after.",
    ),
    TROUGH: (
        "explain {topic} as if to a friend who has never heard of it. Where you stall is the gap.",
        "change one part of {topic}. Does it still hold? Say why in one breath.",
        "what earlier idea does {topic} remind you of, and does that idea work here too?",
    ),
    BEDTIME: (
        "re-solve one thing about {topic} from memory, no notes. A wrong guess is information.",
        "what did today teach you about {topic}, and how would you invent it next time?",
    ),
}
RELEARN = PREFIX + "relearn {gap}. Explain it simply now, as if to a friend."
DAY_S = 24 * 3600.0
SPACING_D = (1, 3, 7)           # a named gap comes back on these days after it was named
OPEN_D = 8                      # then it closes (after the last window)
KIND = "feynman"
SOURCE = "feynman"
GAP_KINDS = (KIND, "explain_back")
LATER = "Later: nothing recorded (a skipped Feynman prompt is not logged)"
_DIGIT = re.compile(r"\d")
_GAP = re.compile(r"(?i)\bI (?:could not|couldn['\u2019]t) explain\s+([^.!?\n]+)")


def on(cfg: Optional[Mapping]) -> bool:
    """On when config ``feynman_topics`` names at least one usable topic and ``feynman`` is not false."""
    return isinstance(cfg, Mapping) and bool(topics(cfg)) and cfg.get("feynman") is not False


def topics(cfg: Optional[Mapping]) -> list:
    """Config ``feynman_topics``: the non-empty, digit-free strings in it, in order; [] when unset or not a list."""
    raw = cfg.get("feynman_topics") if isinstance(cfg, Mapping) else None
    if not isinstance(raw, list):
        return []
    return [t.strip() for t in raw if isinstance(t, str) and t.strip() and not _DIGIT.search(t)]


def _day(at: float) -> int:
    return int(at // DAY_S)


def _gaps(captures: Optional[Iterable]) -> list:
    """(named at, gap phrase) for every digit-free "I could not explain X" in a feynman or explain-back capture."""
    out = []
    for c in captures or ():
        if not isinstance(c, dict) or c.get("kind") not in GAP_KINDS or not isinstance(c.get("unknowns"), list):
            continue
        at = parse_ts(c.get("at")) if isinstance(c.get("at"), str) else None
        if at is None:
            continue
        for u in c["unknowns"]:
            m = _GAP.search(u) if isinstance(u, str) else None
            if m and not _DIGIT.search(m.group(1)):
                out.append((at, m.group(1).strip()))
    return sorted(out, key=lambda x: x[0])


def due_gaps(captures: Optional[Iterable], at: float) -> list:
    """The gaps due for a relearn at event time ``at``: named about one, three or seven days before it (oldest
    first). Each window is a day wide and centred on its day, so an afternoon gap is due at the next morning's
    wake and one wake a day meets each window once."""
    return [g for t, g in _gaps(captures) if any(d - 0.5 <= (at - t) / DAY_S < d + 0.5 for d in SPACING_D)]


def open_gaps(captures: Optional[Iterable], now: float) -> list:
    """The gaps named in the last OPEN_D days, oldest first, each once."""
    out = []
    for t, g in _gaps(captures):
        if 0 <= now - t < OPEN_D * DAY_S and g not in out:
            out.append(g)
    return out


def _pick(seq, day: int, salt: str):
    return seq[int(hashlib.sha256(f"{salt}:{day}".encode()).hexdigest(), 16) % len(seq)]


def line(cue: str, at: Optional[float], tops: Iterable[str], captures: Optional[Iterable] = None) -> str:
    """This cue's one line for the event at ``at``: a due gap's relearn prompt (wake only), else a move and topic
    picked by the event's day. "" for an unknown cue or event, or no topics."""
    tops = list(tops)
    if cue not in MOVES or at is None or not tops:
        return ""
    if cue == WAKE:
        due = due_gaps(captures, at)
        if due:
            return RELEARN.format(gap=due[0])
    day = _day(at)
    return PREFIX + _pick(MOVES[cue], day, cue).format(topic=_pick(tops, day, "topic"))


def for_event(cue: str, at: Optional[float], state_dir, env: Optional[Mapping[str, str]] = None,
              home: Optional[Path] = None) -> str:
    """``line`` with the local config and the state dir's captures; "" when off or unreadable. Read-only."""
    try:
        from .state_reader import StateReader, config
        cfg = config(env, home)
        if not on(cfg):
            return ""
        caps = StateReader(Path(state_dir)).captures() if cue == WAKE else None
        return line(cue, at, topics(cfg), caps)
    except Exception:  # noqa: BLE001 - a broken input is no line, never a broken cue
        return ""


def reply(state_dir, text, now: float) -> dict:
    """Save an answer as ``kind: "feynman"`` with its "I could not explain X" phrases as unknowns. Later or empty
    text records nothing. Never graded."""
    from .explain_back import unknowns
    from .envelope import missing
    if not isinstance(text, str) or not text.strip() or text.strip().lower() == "later":
        return missing(LATER)
    return capture.capture(Path(state_dir), text, now, source=SOURCE, kind=KIND, unknowns=unknowns(text))


WEEK_S = 7 * DAY_S
HIDDEN_GAP = PREFIX + "relearn an open gap (its words need the raw opt-in)."


def week(wakes: Iterable[float], cfg: Optional[Mapping], captures: Optional[Iterable], now: float,
         raw: bool = False) -> dict:
    """This week's wake prompts (one per wake event in the last seven days, rebuilt from the same inputs the
    brief used) and the open gaps. A relearn prompt and the gaps' words are the person's own text: only with
    ``raw``; otherwise the prompt is HIDDEN_GAP and the gaps are a count. Pure."""
    caps = list(captures or ())
    tops = topics(cfg)
    prompts = []
    if on(cfg):
        for w in sorted(w for w in wakes or () if 0 <= now - w < WEEK_S):
            p = line(WAKE, w, tops, caps)
            prompts.append(p if raw or not p.startswith(PREFIX + "relearn") else HIDDEN_GAP)
    gaps = open_gaps(caps, now)
    value = {"on": on(cfg), "topics": "set" if tops else "none set (off: add feynman_topics to the config)",
             "prompts_this_week": prompts, "open_gaps": _count(len(gaps))}
    if raw:
        value["gaps"] = gaps
    return {"value": value, "label": label(len(prompts), len(gaps))}


def _count(k: int) -> str:
    return _NUM[k] if 0 <= k < len(_NUM) else "several"


def label(prompts: int, gaps: int) -> str:
    def n(k, one, many):
        return f"{_count(k)} {one if k == 1 else many}"
    return f"Feynman: {n(prompts, 'prompt', 'prompts')} this week, {n(gaps, 'open gap', 'open gaps')}."
