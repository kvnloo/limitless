"""Flow-boundary 1-tap phone nudge gated through Limitless send_gate (Phase 3).

Never sends directly to a network endpoint on import or without an explicit opt-in
(``predict_phone_push: "on"``) and an explicit sender callback. Formats every prepared move as a
short, card-id-free, one-tap phone message (``Reply: Commit / Dismiss / Snooze`` + ``Why now: ...``)
and passes it through ``send_gate.decide`` so sleep, quiet, daily push caps, and 12 h event dedupe
are strictly honored.

Stdlib only, Python 3.9+; all state files ``0600`` under ``<state_dir>/predict/``.
"""
from __future__ import annotations

import os
import time
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from . import decision_window, one_tap, send_gate
from .predict_store import (
    PredictStore,
    _append_private_jsonl,
    _read_jsonl,
    flow_protected,
    phone_push_enabled,
)

PUSH_SENT_FILE = "push-sent.jsonl"
PUSH_TAG = "limitless-predict"
PUSH_TITLE = "Limitless Next"
PUSH_CHOICES = ("Commit", "Dismiss", "Snooze")
_WINDOW_TO_EVENT = {
    "between blocks": "your focus block ended",
    "peak": "your peak window is open",
    "trough": "a lighter window is open",
    "anytime": "you are between tasks",
}


def format_phone_nudge(
    artifact: Mapping[str, Any],
    *,
    why_reason: str = "your focus block ended",
) -> Tuple[str, str]:
    """Build ``(title, body)`` complying with ``one_tap`` and ``send_gate`` (card-id-free)."""
    raw_title = send_gate.scrub(str(artifact.get("title") or "Prepared next move")).strip()
    raw_changed = send_gate.scrub(str(artifact.get("what_changed") or "")).strip()
    raw_unchecked = send_gate.scrub(str(artifact.get("not_checked") or "")).strip()
    lines = [raw_title]
    if raw_changed:
        lines.append(f"What changed: {raw_changed}")
    if raw_unchecked:
        lines.append(f"Not checked: {raw_unchecked}")
    lines.append(one_tap.choices_line(PUSH_CHOICES))
    base_body = "\n".join(lines)
    why = send_gate.why_line(why_reason)
    return PUSH_TITLE, send_gate.outgoing(base_body, why)


def _window_for(flow: Mapping[str, Any]) -> decision_window.JobWindow:
    win = str(flow.get("window") or "anytime")
    if win not in ("peak", "trough", "anytime", "wind_down"):
        win = "anytime"
    return decision_window.JobWindow(
        job_class="anytime",
        state=decision_window.WindowState(cls=win, source="limitless"),
        budget_left=1,
    )


def evaluate_phone_nudge(
    *,
    store: PredictStore,
    now_packet: Mapping[str, Any],
    prediction: Mapping[str, Any],
    artifact: Optional[Mapping[str, Any]],
    now: Optional[float] = None,
    env: Optional[Mapping[str, str]] = None,
    sender: Optional[Callable[[str, str], bool]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Evaluate (and optionally deliver via ``sender``) one flow-gated 1-tap phone nudge."""
    e = os.environ if env is None else env
    ts = time.time() if now is None else float(now)

    if not dry_run and not phone_push_enabled(env=e):
        return {"verdict": "off", "sent": False, "reason": "predict_phone_push is off"}

    if artifact is None or not isinstance(artifact, Mapping):
        return {"verdict": "skip", "sent": False, "reason": "no fresh prepared artifact"}

    flow = now_packet.get("flow") if isinstance(now_packet.get("flow"), Mapping) else {}
    protected, protect_reason = flow_protected(flow)
    if protected:
        return {"verdict": "hold", "sent": False, "reason": f"flow protected ({protect_reason})"}

    if not prediction.get("surface_allowed"):
        return {
            "verdict": "hold",
            "sent": False,
            "reason": prediction.get("silence_reason") or "below_threshold",
        }

    pred_id = str(artifact.get("prediction_id") or prediction.get("prediction_id") or "")
    if not pred_id or store.is_consumed(pred_id):
        return {"verdict": "skip", "sent": False, "reason": "prediction already consumed"}

    why_hint = (
        _WINDOW_TO_EVENT.get(str(flow.get("focus_block") or ""))
        or _WINDOW_TO_EVENT.get(str(flow.get("window") or ""))
        or "you are between tasks"
    )
    title, body = format_phone_nudge(artifact, why_reason=why_hint)
    if not one_tap.is_one_tap(body):
        return {"verdict": "drop", "sent": False, "reason": "body failed one_tap check"}

    sent_path = store.root / PUSH_SENT_FILE
    sent_rows = _read_jsonl(sent_path, limit=200)
    asleep = flow.get("asleep") is True
    quiet_val = flow.get("quiet")
    quiet_tuple = (True, str(quiet_val)) if quiet_val in ("off", "quiet tonight", "snoozed") else None
    once_key = f"predict:{pred_id}"

    verdict = send_gate.decide(
        tag=PUSH_TAG,
        title=title,
        body=body,
        cls="decision",
        now=ts,
        sent=sent_rows,
        asleep=asleep,
        window=_window_for(flow),
        once_key=once_key,
        quiet=quiet_tuple,
    )
    out: Dict[str, Any] = {
        "verdict": verdict,
        "sent": False,
        "prediction_id": pred_id,
        "title": title,
        "body": body,
        "once_key": once_key,
    }
    if verdict != "send":
        return out
    if dry_run or sender is None:
        out["reason"] = "dry_run" if dry_run else "no_sender_configured"
        return out

    delivered = bool(sender(title, body))
    if delivered:
        _append_private_jsonl(
            sent_path,
            {
                "t": round(ts, 3),
                "tag": PUSH_TAG,
                "cls": "decision",
                "k": send_gate.key(title, body),
                "once": once_key,
            },
        )
        store.record_shadow(
            ts=ts,
            prediction_id=pred_id,
            intent=str(artifact.get("intent") or prediction.get("top_intent") or "stay_silent"),
            p=float(artifact.get("p") or prediction.get("top_p") or 0.0),
            source=str(prediction.get("source") or "rule_baseline"),
            surface="phone",
            outcome="shown",
        )
        out["sent"] = True
    else:
        out["reason"] = "sender_failed"
    return out
