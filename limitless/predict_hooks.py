"""Hermes backend hooks for Limitless's phone-first + Ripple predictive loop (Phase 1+2).

Registers strictly off-token-path / lifecycle observer hooks (ZERO ``pre_llm_call`` hooks, so
``0 B`` added to any turn's prompt context):
  - ``post_gateway_admission`` (observes inbound phone/Ripple/Telegram turns + 1-tap feedback;
    always returns ``None`` so message delivery and bedtime capture are untouched)
  - ``post_llm_call`` (updates NOW and schedules background speculative prepare while you read)
  - ``on_session_open`` & ``on_session_end`` (captures natural session boundaries)
  - ``post_approval_response`` & ``on_session_prompt_settled`` (captures decision outcomes)
  - ``kanban_task_completed`` & ``kanban_task_blocked`` (captures Studio worker finishes/blocks)
  - ``gateway_platform_event`` (captures phone reactions as zero-typing feedback)

Opt-in via config ``predict_loop``: ``"off"`` (default) | ``"shadow"`` | ``"prepare"`` | ``"ripple"``
(or env ``LIMITLESS_PREDICT_LOOP``). Every hook is fail-open and never imports ``hermes_cli``.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from . import one_tap, predict_prepare, predict_ripple
from .predict_store import PredictStore, commit_execute_enabled, normalize_surface, predict_mode
from .state_reader import state_dir

logger = logging.getLogger(__name__)

HOST_MODULE = "hermes_cli.plugins"
PREDICT_HOOKS: Tuple[str, ...] = (
    "pre_gateway_dispatch",
    "post_gateway_admission",
    "post_llm_call",
    "on_session_open",
    "on_session_end",
    "post_approval_response",
    "on_session_prompt_settled",
    "kanban_task_completed",
    "kanban_task_blocked",
    "gateway_platform_event",
)

DISMISS_REPLY = "Dismissed — raising silence bar."
SNOOZE_REPLY = "Snoozed for later."

_POSITIVE_REACTIONS = frozenset({"+1", "thumbsup", "👍", "🔥", "❤️", "✅", "check", "white_check_mark"})
_NEGATIVE_REACTIONS = frozenset({"-1", "thumbsdown", "👎", "❌", "x", "🔕", "🔇"})


def _host_valid_hooks() -> Optional[set]:
    """Read VALID_HOOKS only if the host already loaded ``hermes_cli.plugins`` (never import it)."""
    mod = sys.modules.get(HOST_MODULE)
    if mod is None:
        return None
    valid = getattr(mod, "VALID_HOOKS", None)
    try:
        return set(valid) if valid is not None else None
    except TypeError:
        return None


def _active(env: Optional[Mapping[str, str]]) -> Tuple[bool, str, Mapping[str, str]]:
    e = os.environ if env is None else env
    mode = predict_mode(env=e)
    return (mode != "off"), mode, e


def _maybe_record_one_tap_reply(store: PredictStore, text: Any, now: float) -> Optional[str]:
    """If an inbound phone/Ripple message is a bare 1-tap Commit/Dismiss/Snooze, log feedback."""
    if not isinstance(text, str) or not text.strip():
        return None
    choice = one_tap.parse(text, predict_prepare.ONE_TAP_CHOICES)
    if choice is None:
        return None
    now_pkt = store.read_now()
    active = now_pkt.get("active_prediction") if isinstance(now_pkt.get("active_prediction"), Mapping) else {}
    pred_id = active.get("prediction_id")
    if not isinstance(pred_id, str) or not pred_id:
        return None
    outcome_map = {"Commit": "committed", "Dismiss": "dismissed", "Snooze": "expired"}
    outcome = outcome_map.get(choice)
    if outcome is None:
        return None
    store.record_feedback(ts=now, prediction_id=pred_id, outcome=outcome)
    return outcome


def make_hooks(
    *,
    env: Optional[Mapping[str, str]] = None,
    clock: Callable[[], float] = time.time,
    sync: bool = False,
) -> Dict[str, Callable[..., Any]]:
    """Build all Limitless predictive backend hooks (``sync=True`` runs inline for deterministic tests)."""

    def _run(
        e: Mapping[str, str],
        now: float,
        *,
        event_kind: str,
        surface: str,
        at_boundary: bool,
        actual_intent: Optional[str] = None,
    ) -> None:
        st = state_dir(e)
        if sync:
            predict_prepare.run_cycle(
                st,
                now=now,
                event_kind=event_kind,
                surface=surface,
                at_boundary=at_boundary,
                actual_intent=actual_intent,
                publish_ripple_fn=predict_ripple.publish_now_card,
                env=e,
            )
        else:
            predict_prepare.schedule_async(
                st,
                now=now,
                event_kind=event_kind,
                surface=surface,
                at_boundary=at_boundary,
                actual_intent=actual_intent,
                publish_ripple_fn=predict_ripple.publish_now_card,
                env=e,
            )

    def pre_gateway_dispatch(event=None, text=None, **kwargs) -> Optional[dict]:
        """Rewrite a bare 1-tap 'Commit' into the fresh pre-warmed commit_prompt when opted in."""
        try:
            ok, _mode, e = _active(env)
            if not ok or not commit_execute_enabled(env=e):
                return None
            raw_text = text if isinstance(text, str) else getattr(event, "text", None)
            if not isinstance(raw_text, str) or one_tap.parse(raw_text, ("Commit",)) != "Commit":
                return None
            now = clock()
            st = state_dir(e)
            store = PredictStore(st, e)
            now_pkt = store.read_now()
            flow = now_pkt.get("flow") if isinstance(now_pkt.get("flow"), Mapping) else {}
            if flow.get("asleep") is True or flow.get("window") == "wind_down":
                return None
            art = store.active_prepared(now=now)
            if art is None:
                return None
            pred_id = str(art.get("prediction_id") or "")
            if not store.consume_prediction(pred_id, now=now, action="commit"):
                return None
            store.record_feedback(ts=now, prediction_id=pred_id, outcome="committed")
            rewritten = f"[Limitless Commit:{art['intent']}] {art['commit_prompt']}"
            return {"action": "rewrite", "text": rewritten}
        except Exception:
            logger.debug("limitless.predict pre_gateway_dispatch skipped", exc_info=True)
            return None

    def post_gateway_admission(text=None, platform=None, source=None, **kwargs) -> Optional[dict]:
        try:
            ok, _mode, e = _active(env)
            if not ok:
                return None
            now = clock()
            st = state_dir(e)
            store = PredictStore(st, e)
            surf = normalize_surface(platform or source or "phone")

            # Fast zero-LLM-token Dismiss / Snooze when commit execution is opted in and a fresh move is active.
            if commit_execute_enabled(env=e) and isinstance(text, str):
                fast_choice = one_tap.parse(text, ("Dismiss", "Snooze"))
                if fast_choice in ("Dismiss", "Snooze"):
                    art = store.active_prepared(now=now)
                    if art is not None:
                        pred_id = str(art.get("prediction_id") or "")
                        if store.consume_prediction(pred_id, now=now, action=fast_choice.lower()):
                            outcome = "dismissed" if fast_choice == "Dismiss" else "expired"
                            store.record_feedback(ts=now, prediction_id=pred_id, outcome=outcome)
                            return {
                                "action": "handled",
                                "reply": DISMISS_REPLY if fast_choice == "Dismiss" else SNOOZE_REPLY,
                            }

            fb = _maybe_record_one_tap_reply(store, text, now)
            actual = None
            if fb is None and isinstance(text, str) and text.strip():
                low = text.strip().lower()
                if any(w in low for w in ("pr ", "merge", "diff", "review")):
                    actual = "review_ready_work"
                elif any(w in low for w in ("approve", "unblock", "blocked")):
                    actual = "unblock_batch"
                else:
                    actual = "next_followup"
            _run(e, now, event_kind="gateway_admission", surface=surf, at_boundary=False, actual_intent=actual)
        except Exception:
            logger.debug("limitless.predict post_gateway_admission skipped", exc_info=True)
        return None

    def post_llm_call(platform=None, session_id=None, **kwargs) -> None:
        try:
            ok, _mode, e = _active(env)
            if not ok:
                return None
            surf = normalize_surface(platform or "phone")
            if surf == "background":
                return None
            _run(e, clock(), event_kind="post_llm_call", surface=surf, at_boundary=True)
        except Exception:
            logger.debug("limitless.predict post_llm_call skipped", exc_info=True)
        return None

    def on_session_open(platform=None, session_id=None, **kwargs) -> None:
        try:
            ok, _mode, e = _active(env)
            if not ok:
                return None
            surf = normalize_surface(platform or "phone")
            if surf == "background":
                return None
            _run(e, clock(), event_kind="session_open", surface=surf, at_boundary=True)
        except Exception:
            logger.debug("limitless.predict on_session_open skipped", exc_info=True)
        return None

    def on_session_end(platform=None, session_id=None, **kwargs) -> None:
        try:
            ok, _mode, e = _active(env)
            if not ok:
                return None
            surf = normalize_surface(platform or "phone")
            if surf == "background":
                return None
            _run(e, clock(), event_kind="session_end", surface=surf, at_boundary=True)
        except Exception:
            logger.debug("limitless.predict on_session_end skipped", exc_info=True)
        return None

    def post_approval_response(choice=None, surface=None, **kwargs) -> None:
        try:
            ok, _mode, e = _active(env)
            if not ok:
                return None
            surf = normalize_surface(surface or "phone")
            _run(
                e,
                clock(),
                event_kind="approval_response",
                surface=surf,
                at_boundary=True,
                actual_intent="unblock_batch",
            )
        except Exception:
            logger.debug("limitless.predict post_approval_response skipped", exc_info=True)
        return None

    def on_session_prompt_settled(kind=None, reason=None, **kwargs) -> None:
        try:
            ok, _mode, e = _active(env)
            if not ok:
                return None
            _run(
                e,
                clock(),
                event_kind="prompt_settled",
                surface="phone",
                at_boundary=True,
                actual_intent="unblock_batch",
            )
        except Exception:
            logger.debug("limitless.predict on_session_prompt_settled skipped", exc_info=True)
        return None

    def kanban_task_completed(task_id=None, assignee=None, **kwargs) -> None:
        try:
            ok, _mode, e = _active(env)
            if not ok:
                return None
            _run(e, clock(), event_kind="kanban_completed", surface="ripple", at_boundary=True)
        except Exception:
            logger.debug("limitless.predict kanban_task_completed skipped", exc_info=True)
        return None

    def kanban_task_blocked(task_id=None, assignee=None, **kwargs) -> None:
        try:
            ok, _mode, e = _active(env)
            if not ok:
                return None
            _run(e, clock(), event_kind="kanban_blocked", surface="ripple", at_boundary=True)
        except Exception:
            logger.debug("limitless.predict kanban_task_blocked skipped", exc_info=True)
        return None

    def gateway_platform_event(platform=None, event_type=None, payload=None, **kwargs) -> None:
        try:
            ok, _mode, e = _active(env)
            if not ok:
                return None
            if event_type != "reaction" or not isinstance(payload, Mapping):
                return None
            emoji = str(payload.get("emoji") or payload.get("reaction") or "").strip().lower()
            outcome = None
            if emoji in _POSITIVE_REACTIONS:
                outcome = "committed"
            elif emoji in _NEGATIVE_REACTIONS:
                outcome = "dismissed"
            if outcome is None:
                return None
            now = clock()
            store = PredictStore(state_dir(e), e)
            now_pkt = store.read_now()
            active = now_pkt.get("active_prediction") if isinstance(now_pkt.get("active_prediction"), Mapping) else {}
            pred_id = active.get("prediction_id")
            if isinstance(pred_id, str) and pred_id:
                store.record_feedback(ts=now, prediction_id=pred_id, outcome=outcome)
        except Exception:
            logger.debug("limitless.predict gateway_platform_event skipped", exc_info=True)
        return None

    return {
        "pre_gateway_dispatch": pre_gateway_dispatch,
        "post_gateway_admission": post_gateway_admission,
        "post_llm_call": post_llm_call,
        "on_session_open": on_session_open,
        "on_session_end": on_session_end,
        "post_approval_response": post_approval_response,
        "on_session_prompt_settled": on_session_prompt_settled,
        "kanban_task_completed": kanban_task_completed,
        "kanban_task_blocked": kanban_task_blocked,
        "gateway_platform_event": gateway_platform_event,
    }


def register(
    ctx: Any,
    *,
    env: Optional[Mapping[str, str]] = None,
    clock: Callable[[], float] = time.time,
    sync: bool = False,
    skip_hooks: Tuple[str, ...] = (),
) -> int:
    """Register every predictive observer hook supported by the host; never raises."""
    valid = _host_valid_hooks()
    hooks = make_hooks(env=env, clock=clock, sync=sync)
    skip = set(skip_hooks)
    registered = 0
    for name, fn in hooks.items():
        if name in skip:
            continue
        if valid is not None and name not in valid:
            logger.debug("limitless.predict: host lacks hook %s; skipped", name)
            continue
        try:
            ctx.register_hook(name, fn)
            registered += 1
        except Exception:
            logger.warning("limitless.predict: host refused hook %s", name)
    return registered
