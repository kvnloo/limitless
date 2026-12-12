"""verdict.json (``limitless.verdict.v0``): a slim, read-only summary of wellbeing holds and the active mode.

    write_verdict(state_dir, mode=..., hold_active=..., hold_reason=..., window_state=..., now=...)
    v = read_verdict(state_dir, now=...)          # None when missing, corrupt or stale: fail open, no hold
    evaluate_delivery(v, message_class="nudge")   # Delivery(allow, bypassed_hold, reason)
    format_session_start_header(v, interactive=False)   # "" always: 0 bytes for unattended sessions

The file holds wellbeing state and nothing else: ``mode``, ``hold_active``, ``hold_reason`` (words),
``window_state`` (a decision-window class word), ``generated_at``, ``ttl_seconds`` and the fixed
``bypass_classes``. Hard invariant: authority, approval and secret blockers ALWAYS bypass a wellbeing hold,
whatever the mode, the hold or the window. A hold may delay a nudge; it never delays or blocks an approval,
an authority check or a secret guard.

Readers fail open: a missing, unreadable, malformed, wrong-schema or stale (older than ``ttl_seconds``)
file means no hold. This module never reads the clock; callers pass ``now``. Stdlib only, Python 3.9+.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import modes

SCHEMA = "limitless.verdict.v0"
VERDICT_FILE = "verdict.json"
DEFAULT_TTL_S = 900
BYPASS_CLASSES = ("authority", "approval", "secret")
HELD_CLASSES = ("nudge", "digest", "proactive")


@dataclass(frozen=True)
class Delivery:
    allow: bool
    bypassed_hold: bool
    reason: str


def path(state_dir) -> Path:
    return Path(state_dir) / VERDICT_FILE


def _finite(v) -> Optional[float]:
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    return float(v) if ok else None


def _word(v) -> str:
    return " ".join(v.split()) if isinstance(v, str) else ""


def build(*, mode: str = modes.NONE, hold_active: bool = False, hold_reason: str = "", window_state: str = "unknown",
          now: float, ttl_seconds: float = DEFAULT_TTL_S) -> dict:
    """The verdict dict. An unknown mode is ``none``; a hold without a reason says so in words."""
    m = modes._word(mode)
    return {
        "schema_version": SCHEMA,
        "generated_at": float(now),
        "ttl_seconds": float(ttl_seconds),
        "mode": m if m in modes.MODES else modes.NONE,
        "hold_active": bool(hold_active),
        "hold_reason": _word(hold_reason) if hold_active else "",
        "window_state": _word(window_state) or "unknown",
        "bypass_classes": list(BYPASS_CLASSES),
    }


def write_verdict(state_dir, **kw) -> dict:
    """Write verdict.json atomically (temp file in the state dir, mode 0600, then a rename); return it."""
    data = build(**kw)
    d = Path(state_dir)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(d), prefix=".verdict-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path(state_dir))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return data


def read_verdict(state_dir, *, now: Optional[float] = None) -> Optional[dict]:
    """The verdict, or None (fail open: no hold) when the file is missing, unreadable, malformed, not
    ``limitless.verdict.v0``, or older than its ``ttl_seconds`` at ``now``. Without a finite ``now`` the
    verdict is never trusted as fresh, so it reads as None. Read-only."""
    now = _finite(now)
    try:
        data = json.loads(path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if now is None or not isinstance(data, dict) or data.get("schema_version") != SCHEMA:
        return None
    at, ttl = _finite(data.get("generated_at")), _finite(data.get("ttl_seconds"))
    if at is None or ttl is None or ttl <= 0 or at > now or now - at > ttl:
        return None
    m = modes._word(data.get("mode"))
    return {
        "schema_version": SCHEMA, "generated_at": at, "ttl_seconds": ttl,
        "mode": m if m in modes.MODES else modes.NONE,
        "hold_active": data.get("hold_active") is True,
        "hold_reason": _word(data.get("hold_reason")),
        "window_state": _word(data.get("window_state")) or "unknown",
        "bypass_classes": list(BYPASS_CLASSES),
    }


def evaluate_delivery(verdict: Optional[dict], *, message_class: str) -> Delivery:
    """Whether a message of ``message_class`` may be delivered now. authority, approval and secret ALWAYS
    pass, with ``bypassed_hold`` set when a hold (or focused mode) was in force; the verdict, its mode and
    the window cannot change that. Other classes are held only by an active hold or ``focused`` mode;
    no (or a stale) verdict holds nothing."""
    cls = modes._word(message_class) or ""
    holding = isinstance(verdict, dict) and (verdict.get("hold_active") is True
                                             or verdict.get("mode") == modes.FOCUSED)
    if cls in BYPASS_CLASSES:
        return Delivery(True, bool(holding), f"{cls} is never held by a wellbeing hold")
    if holding:
        why = _word(verdict.get("hold_reason")) or "focused mode"
        return Delivery(False, False, f"held: {why}")
    return Delivery(True, False, "no hold")


def format_session_start_header(verdict: Optional[dict], *, interactive: bool) -> str:
    """One short line for an interactive session start, or "" (0 bytes): always "" when not interactive,
    and when there is no verdict, no active mode and no hold to announce. Digit-free; mode text from modes."""
    if not interactive or not isinstance(verdict, dict):
        return ""
    parts = []
    mode_line = modes.line(verdict.get("mode"))
    if mode_line:
        parts.append(mode_line)
    if verdict.get("hold_active") is True:
        reason = _word(verdict.get("hold_reason"))
        parts.append(f"holding non-urgent asks: {reason}" if reason else "holding non-urgent asks")
    return "; ".join(parts)
