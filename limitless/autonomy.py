"""Owner asleep = autonomous night, read from phone Sleep mode (sleepmode.jsonl). Read-only.

    s = state(got, now)          # "autonomous" | "normal" | "unknown" from sleepmode.read() rows
    current(state_dir, now, env) # {state, source, since}: the same from the file kevin-push's hold reads
    make_pre_llm_call()          # the card line, on every turn while autonomous (not domain-scoped)

``autonomous`` while the last Sleep row is on and its activation began at most sleepmode.NIGHT_H ago (an older one
is a rule left on, not a night); ``normal`` for an off row, a ``left_on`` close or a stale activation; ``unknown``
with no file, an unreadable one, no readable row or a last row in the future. Sleep mode is the single source of
truth: there is no state file here, and nothing here changes config, approvals or toolsets. Material gates stay
gated while autonomous; the line tells the agent to park them for the wake brief, never to approve them.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Callable, Mapping, Optional

from . import sleepmode
from .envelope import envelope, missing
from .hook_scope import unattended
from .night_queue import iso as _iso
from .state_reader import state_dir as _state_dir

logger = logging.getLogger(__name__)

AUTONOMOUS, NORMAL, UNKNOWN = "autonomous", "normal", "unknown"
POLLER = "poller"
LINE = ("Owner asleep: autonomous. Decide reversible steps yourself and don't ask; park material asks for the "
        "wake brief; work the night queue top-down.")
CONTEXT = "[limitless] " + LINE   # the [name] header files the turn bytes under the limitless row (northstar)


def state(got: Optional[list], now: float) -> str:
    """autonomous / normal / unknown from sleepmode rows ``[(epoch, row)]`` (None: no file)."""
    if not got:
        return UNKNOWN
    at, last = got[-1]
    if at > now:
        return UNKNOWN
    if not last["on"]:
        return NORMAL
    start = sleepmode.since(got)
    return AUTONOMOUS if start is not None and now - start <= sleepmode.NIGHT_H * 3600 else NORMAL


def source(got: Optional[list]) -> str:
    """Who wrote the last row: "push" (the phone, bin/limitless-sleep-ingest), "poller" or "unknown"."""
    if not got:
        return UNKNOWN
    return sleepmode.PUSH if got[-1][1].get("source") == sleepmode.PUSH else POLLER


def current(state_dir, now: float, env: Optional[Mapping[str, str]] = None) -> dict:
    """``{state, source, since}`` from the Sleep mode file; ``since`` is the activation start (epoch) or None."""
    got = sleepmode.read(sleepmode.path(state_dir, env))
    s = state(got, now)
    return {"state": s, "source": source(got), "since": sleepmode.since(got or []) if s == AUTONOMOUS else None}


def tool(state_dir, now: float, env: Optional[Mapping[str, str]] = None) -> dict:
    """limitless_autonomy: ``{state, source, since (iso or None), line (or None)}`` with the last row's age.
    unknown is a missing envelope with the reason."""
    got = sleepmode.read(sleepmode.path(state_dir, env))
    cur = current(state_dir, now, env)
    if cur["state"] == UNKNOWN:
        return missing("unknown: no readable Sleep mode row (sleepmode.jsonl) in the state dir")
    since = cur["since"]
    value = {"state": cur["state"], "source": cur["source"],
             "since": None if since is None else _iso(since),
             "line": LINE if cur["state"] == AUTONOMOUS else None}
    return envelope(value, "self_report", max(0.0, (now - got[-1][0]) / 3600))


def make_pre_llm_call(env: Optional[Mapping[str, str]] = None,
                      clock: Callable[[], float] = time.time) -> Callable[..., Optional[dict]]:
    """A pre_llm_call hook: ``{"context": CONTEXT}`` (``[limitless] `` + LINE) on every interactive turn while
    autonomous, else None. It governs all of Kevin's work, so it is not domain-scoped (hook_scope.py), but it is
    for his sessions: background turns (cron / subagent / kanban / oneshot, ``hook_scope.unattended``) get None.
    Never raises: a broken file is no line."""

    def pre_llm_call(**kwargs) -> Optional[dict]:
        e = os.environ if env is None else env
        try:
            if unattended(kwargs.get("platform")):
                return None
            if current(_state_dir(e), clock(), e)["state"] == AUTONOMOUS:
                return {"context": CONTEXT}
        except Exception:  # noqa: BLE001 - a hook must never break the turn
            logger.debug("limitless: autonomy line skipped", exc_info=True)
        return None

    return pre_llm_call
