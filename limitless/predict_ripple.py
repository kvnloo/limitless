"""Ripple live dashboard bridge for Limitless's Hermes-backend predictive loop (Phase 2).

Publishes a compact, deduplicated ``limitless-now`` prepared card to Ripple's canvas store
(``$HERMES_HOME/ripple/agent.jsonl`` — the exact contract ``ripple/canvas_server.py`` serves over
``GET /api/agent?after=N`` to desktop panes, Studio browser tabs, and the S25 Dash stage) and
emits a plugin event when the host has ``hermes_cli.plugin_events`` already loaded.

Flow & synergy invariants:
  - Never steals focus and never publishes unsolicited cards while asleep, quiet, in a focus block,
    or in focused mode (``status: "held_for_flow"``).
  - Deduplicates by SHA-256 content digest so repeated hooks never flood the canvas.
  - Shows both ``What changed`` and ``Not checked`` beside the equal-cost one-tap choices line
    (``Reply: Commit / Dismiss / Snooze``).
  - Always fail-open and zero hard dependency on Ripple or ``hermes_cli``.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from . import one_tap
from .predict_store import (
    RIPPLE_CARD_FILE,
    PredictStore,
    _append_private_jsonl,
    _read_json,
    _write_private_json,
    flow_protected,
)
from .state_reader import config

RIPPLE_DIR_ENV = "LIMITLESS_RIPPLE_DIR"
CARD_SCHEMA = "limitless.ripple_now.v1"
MAX_TEXT = 8000
TURN_TAG = "limitless-now"


def resolve_ripple_dir(env: Mapping[str, str], home: Optional[Path] = None) -> Optional[Path]:
    """Locate Ripple's shared state dir (``$HERMES_HOME/ripple``) only when configured or active."""
    raw = env.get(RIPPLE_DIR_ENV)
    if isinstance(raw, str):
        if not raw.strip():
            return None
        return Path(raw).expanduser()
    cfg = config(env)
    cfg_dir = cfg.get("predict_ripple_dir") if isinstance(cfg, Mapping) else None
    if isinstance(cfg_dir, str) and cfg_dir.strip():
        return Path(cfg_dir).expanduser()
    hermes_home = env.get("HERMES_HOME")
    if hermes_home:
        candidate = Path(hermes_home).expanduser() / "ripple"
    else:
        h = home or Path(env.get("HOME") or Path.home())
        candidate = h / ".hermes" / "ripple"
    if (candidate / "launch.json").is_file() or (candidate / "agent.jsonl").is_file():
        return candidate
    return None


def render_card_text(
    now_packet: Mapping[str, Any],
    prediction: Mapping[str, Any],
    prepare_cache: Mapping[str, Any],
) -> str:
    """Render a compact, readable ``limitless-now`` card for Ripple (phone dock + Studio canvas)."""
    flow = now_packet.get("flow") if isinstance(now_packet.get("flow"), Mapping) else {}
    lanes = now_packet.get("lanes") if isinstance(now_packet.get("lanes"), Mapping) else {}
    items = prepare_cache.get("items") if isinstance(prepare_cache.get("items"), Mapping) else {}

    win = flow.get("window") or "unknown"
    fmode = flow.get("mode") or "none"
    block = flow.get("focus_block") or "unknown"
    lines: List[str] = [
        f"[Limitless NOW] window: {win} | focus: {block} | mode: {fmode}",
        (
            f"Studio lanes: running {int(lanes.get('running') or 0)} · "
            f"ready {int(lanes.get('ready') or 0)} · "
            f"blocked {int(lanes.get('blocked') or 0)} · "
            f"active asks {int(lanes.get('active_asks') or 0)}"
        ),
    ]

    shown = 0
    for cand in prediction.get("topk") or []:
        intent = cand.get("intent")
        if intent not in items:
            continue
        art = items[intent]
        shown += 1
        lines.append("")
        lines.append(f"{shown}. [prepared] {art.get('title') or intent}")
        if art.get("summary"):
            lines.append(f"   {art['summary']}")
        if art.get("what_changed"):
            lines.append(f"   What changed: {art['what_changed']}")
        if art.get("not_checked"):
            lines.append(f"   Not checked: {art['not_checked']}")
        if shown >= 3:
            break

    if shown == 0:
        lines.append("")
        lines.append("No prepared move crosses the threshold right now — staying quiet.")
    else:
        lines.append("")
        lines.append(one_tap.choices_line(("Commit", "Dismiss", "Snooze")))

    return "\n".join(lines)[:MAX_TEXT]


def _append_ripple_agent_reply(ripple_dir: Path, text: str, now: float) -> Dict[str, Any]:
    """Append a reply card to Ripple's ``agent.jsonl`` using its shared module lock when loaded."""
    loaded = sys.modules.get("ripple_canvas_server")
    if loaded is not None and hasattr(loaded, "Store"):
        try:
            row = loaded.Store(ripple_dir).add_reply(text, TURN_TAG)
            if isinstance(row, dict):
                return row
        except Exception:
            pass
    ripple_dir.mkdir(parents=True, exist_ok=True)
    agent_log = ripple_dir / "agent.jsonl"
    seq = 0
    if agent_log.is_file():
        try:
            with open(agent_log, "r", encoding="utf-8", errors="replace") as fh:
                seq = sum(1 for ln in fh if ln.strip())
        except OSError:
            seq = 0
    row = {"seq": seq, "text": text[:MAX_TEXT], "turn": TURN_TAG, "at": round(float(now), 3)}
    _append_private_jsonl(agent_log, row)
    return row


def _emit_host_event(payload: Mapping[str, Any]) -> bool:
    """Broadcast a plugin event ONLY if the host already loaded ``hermes_cli.plugin_events``."""
    mod = sys.modules.get("hermes_cli.plugin_events")
    fn = getattr(mod, "broadcast_plugin_event", None) if mod is not None else None
    if not callable(fn):
        return False
    try:
        fn("limitless", "predict_now", dict(payload))
        return True
    except Exception:
        return False


def publish_now_card(
    *,
    store: PredictStore,
    now_packet: Mapping[str, Any],
    prediction: Mapping[str, Any],
    prepare_cache: Mapping[str, Any],
    now: Optional[float] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Stage locally and (when flow allows + content changed + Ripple active) publish to Ripple."""
    e = os.environ if env is None else env
    ts = time.time() if now is None else float(now)
    flow = now_packet.get("flow") if isinstance(now_packet.get("flow"), Mapping) else {}
    protected, protect_reason = flow_protected(flow)
    if protected and not force:
        return {
            "schema": CARD_SCHEMA,
            "published": False,
            "status": "held_for_flow",
            "reason": protect_reason,
            "prediction_id": prediction.get("prediction_id"),
        }

    items = prepare_cache.get("items") if isinstance(prepare_cache.get("items"), Mapping) else {}
    if not force and not prediction.get("surface_allowed"):
        return {
            "schema": CARD_SCHEMA,
            "published": False,
            "status": "silent_below_threshold",
            "reason": prediction.get("silence_reason") or "below_threshold",
            "prediction_id": prediction.get("prediction_id"),
        }

    text = render_card_text(now_packet, prediction, prepare_cache)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    prev = _read_json(store.ripple_card_path, {})
    if not force and isinstance(prev, Mapping) and prev.get("digest") == digest:
        return {
            "schema": CARD_SCHEMA,
            "published": False,
            "status": "unchanged",
            "digest": digest,
            "prediction_id": prediction.get("prediction_id"),
        }

    card_doc = {
        "schema": CARD_SCHEMA,
        "updated_at": round(ts, 3),
        "digest": digest,
        "prediction_id": prediction.get("prediction_id"),
        "top_intent": prediction.get("top_intent"),
        "prepared_count": len(items),
        "text": text,
    }
    _write_private_json(store.ripple_card_path, card_doc)

    ripple_dir = resolve_ripple_dir(e, home=home)
    if ripple_dir is None:
        return {
            "schema": CARD_SCHEMA,
            "published": False,
            "status": "staged_local",
            "digest": digest,
            "card_path": str(store.ripple_card_path),
            "prediction_id": prediction.get("prediction_id"),
        }

    row = _append_ripple_agent_reply(ripple_dir, text, ts)
    event_sent = _emit_host_event({
        "prediction_id": prediction.get("prediction_id"),
        "top_intent": prediction.get("top_intent"),
        "digest": digest,
        "seq": row.get("seq"),
    })
    return {
        "schema": CARD_SCHEMA,
        "published": True,
        "status": "published_to_ripple",
        "digest": digest,
        "seq": row.get("seq"),
        "event_broadcast": event_sent,
        "prediction_id": prediction.get("prediction_id"),
    }
