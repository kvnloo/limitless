"""Feynman coach: a few short prompts a day to explain, predict and re-derive, pushed to the person's chat.

Kevin (2026-12-05): "pls make sure that the limitless plugin is constantly pushing me to be like Feynman / i want
to have intuitive command over facts that allow me to arrive magically at conclusions". This overrides
explain-back's "no push of its own" for this coach only; no score, streak or XP, and a skipped prompt is never
logged or counted against him. Spec: docs/feynman.md.

Four prompts, each one line plus ``Reply: Voice / Later``, at most DAY_CAP per wake day:

- ``pretest``: the first span after the wake (MORNING_S): guess how a seed topic works before looking it up.
- ``explain``: after a focus block ends or a capture lands, or after SPACING_S of awake time with no prompt while
  the person is chatting: explain what they just worked on to a twelve-year-old and say where they got stuck.
- ``reask``: a gap the person named ("I could not explain X", "stuck on X") again REASK_DAYS after they said it,
  re-derived without notes, with one change-a-part question.
- ``replay``: the night span (a wind-down event, or NIGHT_AFTER_S awake): one idea they could re-derive, one not.

Never while asleep, in a focus block or in focused mode. Days are keyed on the wake event (jobs.wake_times, or a
chat wake: the person's first message after CHAT_GAP_S of quiet, whichever is newer); nothing reads a clock time.
``due`` is pure; ``plan`` reads the state dir; bin/limitless-feynman writes only feynman.json (0600).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Iterable, Mapping, NamedTuple, Optional

from . import capture, one_tap
from .envelope import envelope, missing
from .idea_ledger import amount as _amount
from .state_reader import config, parse_ts

KIND = SOURCE = "feynman"
MARK_FILE = "feynman.json"
TOPICS_CONFIG = "feynman_topics"
# Fallback pretest seeds when config feynman_topics is unset: sensemaking, AI and human performance, sleep and
# health, memory, chess, music theory. The person's own seeds belong in their config, not here.
DEFAULT_TOPICS = ("the OODA loop", "attention in a transformer", "sleep pressure", "heart rate variability",
                  "chunking in memory", "the method of loci", "spaced repetition", "a chess opening principle",
                  "a chord progression resolving", "forming a good question")
CHOICES = ("Voice", "Later")
REPLY = one_tap.choices_line(CHOICES)

DAY_CAP = 4                    # prompts per wake day, all kinds together
MORNING_S = 3 * 3600           # the pretest belongs to the first span after the wake
NIGHT_AFTER_S = 14 * 3600      # awake this long with no wind-down event: the night span opens anyway
SPACING_S = 3 * 3600           # an explain-back with no block or capture behind it waits this long since the last
SETTLE_S = 45 * 60             # no two daytime prompts closer than this: a block end right after a prompt waits
PRESENT_S = 30 * 60            # the person wrote within this: they are at a screen
RETRY_S = 3600                 # a push the gate did not deliver is tried again after this
DAY_S = 86400.0
REASK_DAYS = (1, 3, 7)
DAY_MAX_S = 20 * 3600          # window.MAX_AWAKE_H: an older wake is missing data, not a long day
CHAT_GAP_S = 4 * 3600          # wake_proxy.MIN_GAP_S: a first message after this much quiet is a wake
GAP_MAX_CHARS = 120

PRETEST = "Before you look it up: how do you think {topic} works?"
EXPLAIN = "Explain what you just worked on like to a twelve-year-old. Where did you get stuck?"
REASK = "Re-derive this without notes: {gap} What breaks if one part of it changes?"
REPLAY = "Replay today: one idea you could re-derive from scratch, one you couldn't."
WHY = {"pretest": "you woke up: guess before you read", "explain": "you just finished a stretch of work",
       "reask": "a gap you named is due again", "replay": "your day is closing"}


class Prompt(NamedTuple):
    kind: str      # pretest | explain | reask | replay
    line: str      # the one question, digit-free
    why: str       # the plain "Why now" reason
    gap: Optional[str] = None   # reask: the gap id
    stage: Optional[int] = None  # reask: the day count it is asked at


# --- topics and gaps --------------------------------------------------------------------------------------------

def topics(cfg: Optional[Mapping] = None) -> list:
    """Config ``feynman_topics`` (a list of strings), else DEFAULT_TOPICS."""
    v = (cfg or {}).get(TOPICS_CONFIG)
    return [t.strip() for t in (v if isinstance(v, list) else DEFAULT_TOPICS) if isinstance(t, str) and t.strip()]


def topic_for(seeds: list, wake: float) -> Optional[str]:
    """One seed per wake day, rotating: the same wake always gets the same topic."""
    return seeds[int(wake // DAY_S) % len(seeds)] if seeds else None


_GAP = re.compile(r"(?i)\b(?:I (?:could not|couldn['\u2019]t|can['\u2019]t|cannot) (?:explain|re-?derive)|"
                  r"(?:I )?got stuck on|stuck on)\b[^.!?\n]*[.!?]?")


def gaps(text) -> list:
    """The person's own gap phrases in ``text``, verbatim to the end of the sentence: "I could not explain X",
    "I couldn't re-derive X", "stuck on X". Nothing is inferred; [] for anything else."""
    if not isinstance(text, str):
        return []
    return [m.group(0).strip() for m in _GAP.finditer(text)]


def gap_id(phrase: str) -> str:
    return hashlib.sha256(phrase.strip().lower().encode("utf-8")).hexdigest()[:12]


def queue(captures: Iterable) -> list:
    """Every named gap in the captures, oldest first, once each: ``[(at, id, phrase)]``. An explain-back answer's
    ``unknowns`` and a coach answer's gaps both count."""
    seen, out = set(), []
    for r in captures or ():
        if not isinstance(r, dict) or r.get("kind") not in (KIND, "explain_back"):
            continue
        t = parse_ts(r.get("at")) if isinstance(r.get("at"), str) else None
        if t is None:
            continue
        for p in list(r.get("unknowns") or ()) + gaps(r.get("text")):
            if isinstance(p, str) and p.strip() and gap_id(p) not in seen:
                seen.add(gap_id(p))
                out.append((t, gap_id(p), p.strip()))
    return sorted(out, key=lambda x: x[0])


def due_gaps(q: list, asked: Mapping, now: float) -> list:
    """The gaps owed a re-ask now, oldest first: ``[(id, phrase, stage)]``. The stage is the largest of
    REASK_DAYS that has passed since the gap was named; a gap already asked at that stage is not owed. A missed
    stage is folded into the next one, never asked twice in a row."""
    out = []
    for t, gid, phrase in q:
        passed = [d for d in REASK_DAYS if now - t >= d * DAY_S]
        if passed and passed[-1] not in (asked.get(gid) or ()):
            out.append((gid, phrase, passed[-1]))
    return out


def _clip(phrase: str) -> str:
    s = re.sub(r"\d+", "#", " ".join(phrase.split()))
    s = s if len(s) <= GAP_MAX_CHARS else s[:GAP_MAX_CHARS - 1].rstrip() + "\u2026"
    return s if s[-1:] in ".!?\u2026" else s + "."


# --- the one decision ---------------------------------------------------------------------------------------------

def due(*, now: float, wake: Optional[float], sent: list, night: bool, held: bool, present: bool,
        worked_at: Optional[float], topic: Optional[str], owed: list) -> Optional[Prompt]:
    """The prompt to push now, or None. Pure.

    ``sent``: this wake day's ``[{"kind", "at"}]``. ``night``: the night span is open. ``held``: asleep, a
    focus block or focused mode. ``present``: the person wrote within PRESENT_S. ``worked_at``: when the newest
    focus block ended or capture landed. ``owed``: due_gaps. One replay slot is kept for the night.
    """
    if wake is None or held or now < wake or now - wake > DAY_MAX_S or len(sent) >= DAY_CAP:
        return None
    kinds = [s.get("kind") for s in sent]
    if night:
        return None if "replay" in kinds else Prompt("replay", REPLAY, WHY["replay"])
    if now - wake < MORNING_S and "pretest" not in kinds and topic:
        return Prompt("pretest", PRETEST.format(topic=topic), WHY["pretest"])
    if len(sent) >= DAY_CAP - 1:          # the last slot is the night replay's
        return None
    last = max((s.get("at") or 0.0 for s in sent), default=wake)
    if now - last < SETTLE_S:
        return None
    if owed and present:
        gid, phrase, stage = owed[0]
        return Prompt("reask", REASK.format(gap=_clip(phrase)), WHY["reask"], gid, stage)
    fresh = worked_at is not None and worked_at > last
    if fresh or (present and now - last >= SPACING_S):
        return Prompt("explain", EXPLAIN, WHY["explain"])
    return None


def text(p: Prompt) -> str:
    return f"{p.line}\n{REPLY}"


def once_key(p: Prompt, wake: float, slot: int) -> str:
    """One key per prompt slot of a wake day: a retry of the same slot is one message, the next slot is new."""
    return f"feynman:{int(wake)}:{slot}:{p.kind}"


# --- the mark (feynman.json) --------------------------------------------------------------------------------------

def load_mark(state_dir) -> dict:
    """``{"wake_at", "sent": [{"kind", "at"}], "tried_at", "asked": {gap id: [stages]}}``; a missing or broken
    file is an empty mark."""
    try:
        d = json.loads((Path(state_dir) / MARK_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = None
    d = d if isinstance(d, dict) else {}
    return {"wake_at": d.get("wake_at"), "sent": [s for s in d.get("sent") or () if isinstance(s, dict)],
            "tried_at": d.get("tried_at"), "asked": d.get("asked") if isinstance(d.get("asked"), dict) else {}}


def save_mark(state_dir, mark: dict) -> bool:
    try:
        d = Path(state_dir)
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".feynman.", suffix=".tmp")
        try:
            os.write(fd, json.dumps(mark).encode("utf-8"))
        finally:
            os.close(fd)
        os.chmod(tmp, 0o600)
        os.replace(tmp, d / MARK_FILE)
        return True
    except Exception:  # noqa: BLE001 - a failed mark must not break the pass
        return False


CHAT_SCAN_MAX = 400            # messages walked back at most; past that the chat wake is unknown


def chat_wake(newest_before, now: float) -> Optional[float]:
    """The person's chat wake: their newest message that came after CHAT_GAP_S of quiet, within DAY_MAX_S.
    ``newest_before(t)`` is the time of their newest message strictly before ``t``, or None. None: unknown."""
    t = newest_before(now + 1)
    for _ in range(CHAT_SCAN_MAX):
        if t is None or now - t > DAY_MAX_S:
            return None
        prev = newest_before(t)
        if prev is None or t - prev >= CHAT_GAP_S:
            return t
        t = prev
    return None


# --- the pass (bin/limitless-feynman) ----------------------------------------------------------------------------

def _inputs(state_dir, now: float, env, home) -> dict:
    """Everything one pass reads. Imported here: jobs_runner imports most of the package."""
    from . import blocks, glide_provider, jobs, jobs_runner, modes, owner_messages
    from .state_reader import StateReader
    p = jobs_runner._read_pass(state_dir, now, env, home)
    reader = StateReader(Path(state_dir))
    dbs, beacons = reader.owner_db_paths(env, home), reader.owner_beacon_paths(env, home)

    def newest_before(t):
        r = owner_messages.newest_user_message(dbs, now, until=t - 0.001, beacons=beacons)
        return parse_ts(r["at"]) if r.get("at") else None

    newest_at = newest_before(now + 1)
    w = p.window
    asleep = isinstance(w, dict) and w.get("cls") == "asleep"
    hold = bool(getattr(w, "hold_asks", False)) or modes.load(reader.path) == "focused"
    blk = (p.blocks or {}).get("blocks") or []
    gap = (p.blocks or {}).get("gap_s") or blocks.GAP_S
    in_block = blocks.current_block(blk, now, gap) is not None
    wakes = jobs.wake_times(p.evs, now)
    winds = [e["at"] for e in p.evs if e["event"] == "wind_down" and e["at"] <= now]
    att = glide_provider.wind_down_event(glide_provider.attention(env, home), now)
    if att:
        winds.append(att["started"])
    ended = [e["at"] for e in p.evs if e["event"] in ("focus_end", "long_block") and e["at"] <= now]
    ended += [e for _, e in blk if now - e >= gap]      # a block counts once it is over
    caps = [parse_ts(r.get("at")) for r in reader.captures()
            if isinstance(r, dict) and r.get("kind") not in (KIND, "explain_back") and isinstance(r.get("at"), str)]
    return {"event_wake": wakes[-1] if wakes else None, "chat_wake": chat_wake(newest_before, now),
            "winds": winds, "newest": newest_at,
            "held": asleep or hold or in_block, "worked": [t for t in ended + caps if t is not None and t <= now],
            "captures": reader.captures(), "cfg": config(env, home)}


def plan(state_dir, now: float, env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None,
         inputs: Optional[dict] = None) -> tuple:
    """``(prompt or None, mark, wake)``: the mark already rolled to this wake day."""
    i = inputs if inputs is not None else _inputs(state_dir, now, env, home)
    mark = load_mark(state_dir)
    wake = max([w for w in (i["event_wake"], i.get("chat_wake")) if w is not None and w <= now], default=None)
    if wake is not None and mark["wake_at"] is not None and 0 < wake - mark["wake_at"] < CHAT_GAP_S:
        wake = mark["wake_at"]     # a second signal for the same wake (sleep mode off, then the first message)
    if wake is not None and mark["wake_at"] != wake:
        mark.update(wake_at=wake, sent=[], tried_at=None)
    if wake is None:
        return None, mark, None
    night = any(w >= wake for w in i["winds"]) or now - wake >= NIGHT_AFTER_S
    present = i["newest"] is not None and now - i["newest"] <= PRESENT_S
    worked = [t for t in i["worked"] if t >= wake]
    owed = due_gaps(queue(i["captures"]), mark["asked"], now)
    p = due(now=now, wake=wake, sent=mark["sent"], night=night, held=i["held"], present=present,
            worked_at=max(worked) if worked else None, topic=topic_for(topics(i["cfg"]), wake), owed=owed)
    if p is not None and mark["tried_at"] is not None and now - mark["tried_at"] < RETRY_S:
        return None, mark, wake          # the gate held or capped the last try: wait before asking it again
    return p, mark, wake


def record(mark: dict, p: Prompt, now: float, delivered: bool) -> dict:
    """The mark after one push. Only a delivered prompt is recorded; a skipped one is never logged as skipped."""
    if not delivered:
        return dict(mark, tried_at=now)
    asked = dict(mark["asked"])
    if p.gap and p.stage is not None:
        asked[p.gap] = sorted(set(asked.get(p.gap) or ()) | {int(p.stage)})
    return dict(mark, sent=mark["sent"] + [{"kind": p.kind, "at": now}], tried_at=None, asked=asked)


# --- the reply ---------------------------------------------------------------------------------------------------

LATER = "Later: nothing recorded (a skipped prompt is not logged)"
VOICE = "Voice: nothing recorded until the spoken answer arrives as text"


def reply(state_dir, text_, now: float) -> dict:
    """Save an answer to a coach prompt as capture kind ``feynman``, its gap phrases in ``unknowns`` (they are
    re-asked REASK_DAYS later). Later, or a bare Voice tap, records nothing. Never graded."""
    tap = one_tap.parse(text_, CHOICES)
    if tap == "Later":
        return missing(LATER)
    if tap == "Voice":
        return missing(VOICE)
    return capture.capture(state_dir, text_, now, source=SOURCE, kind=KIND, unknowns=gaps(text_))


# --- limitless_feynman: today in words ----------------------------------------------------------------------------

MODALITY = "self_report"
_NAMES = {"pretest": "pretest", "explain": "explain-back", "reask": "re-ask", "replay": "night replay"}


def words(kinds: list) -> str:
    """"pretest and explain-back so far today", "nothing yet today": what happened, never a score."""
    names = [_NAMES.get(str(k), str(k)) for k in kinds]
    if not names:
        return "nothing yet today"
    return (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]) + " so far today"


def tool(state_dir, now: float, raw: bool = False, env: Optional[Mapping[str, str]] = None,
         home: Optional[Path] = None) -> dict:
    """What the coach did today and what it owes, in digit-free words; the gap phrases only with ``raw``."""
    if not Path(state_dir).is_dir():
        return missing("the state dir does not exist")
    from .state_reader import StateReader
    mark = load_mark(state_dir)
    q = queue(StateReader(Path(state_dir)).captures())
    owed = due_gaps(q, mark["asked"], now)
    value = {"today": words([s.get("kind") for s in mark["sent"]]),
             "gaps": f"{'no' if not q else _amount(len(q))} named gap{'' if len(q) == 1 else 's'}",
             "owed_now": f"{'none' if not owed else _amount(len(owed))} due for a re-ask",
             "topics": topics(config(env, home))}
    if raw:
        value["gap_phrases"] = [p for _, _, p in q]
    times = [s["at"] for s in mark["sent"] if isinstance(s.get("at"), (int, float))]
    return envelope(value, MODALITY, (now - max(times)) / 3600 if times else None)
