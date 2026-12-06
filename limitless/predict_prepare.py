"""Speculative background prepare worker and live NOW packet builder (Phase 2).

Reads only local, read-only state (Limitless StateReader + propose_state, optional Kanban SQLite
in ``?mode=ro``, optional reconciled dropped-asks JSON) and pre-warms compact next-move artifacts
into ``<state_dir>/predict/prepare_cache.json`` so phone/Ripple 1-tap Commit runs at ~0 ms.

Every prepared artifact carries Synergy Gate C3 fields (``what_changed`` and ``not_checked``) plus
an equal-cost one-tap choices line (``Reply: Commit / Dismiss / Snooze`` via ``one_tap``).
Stdlib only, Python 3.9+; all files and SQLite handles explicitly closed.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from . import one_tap, propose as _propose, tools as _tools
from .predict_store import (
    NOW_SCHEMA,
    PREPARE_THRESHOLD,
    PredictStore,
    flow_protected,
    normalize_surface,
    predict_mode,
)
from .state_reader import StateReader, config, state_dir

PREPARE_CACHE_SCHEMA = "limitless.predict.prepare.v1"
PREPARE_TTL_S = 900.0
RECENT_DONE_WINDOW_S = 24 * 3600.0
KANBAN_DB_ENV = "LIMITLESS_KANBAN_DB"
ASKS_STATE_ENV = "LIMITLESS_ASKS_STATE"
ONE_TAP_CHOICES = ("Commit", "Dismiss", "Snooze")
SKIP_CARD_IDS = frozenset({"t_8e8c0396"})

_ASYNC_LOCK = threading.Lock()
_ASYNC_IN_FLIGHT = False


def _resolve_kanban_db(env: Mapping[str, str], home: Optional[Path] = None) -> Optional[Path]:
    raw = env.get(KANBAN_DB_ENV)
    if isinstance(raw, str):
        if not raw.strip():
            return None
        p = Path(raw).expanduser()
        return p if p.is_file() else None
    cfg = config(env)
    cfg_path = cfg.get("predict_kanban_db") if isinstance(cfg, Mapping) else None
    if isinstance(cfg_path, str) and cfg_path.strip():
        p = Path(cfg_path).expanduser()
        return p if p.is_file() else None
    h = home or Path(env.get("HOME") or Path.home())
    candidate = h / ".hermes" / "kanban.db"
    return candidate if candidate.is_file() else None


def read_kanban_snapshot(
    env: Mapping[str, str],
    now: float,
    *,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Read-only summary of Studio Kanban lanes (titles & counts only, never body text)."""
    empty = {
        "available": False,
        "running": 0,
        "ready": 0,
        "blocked": 0,
        "ready_review": 0,
        "recent_done": [],
        "blocked_items": [],
    }
    db_path = _resolve_kanban_db(env, home)
    if db_path is None:
        return empty
    try:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=1.5)
    except (OSError, sqlite3.Error):
        return empty
    try:
        running = ready = blocked = 0
        recent_done: List[Dict[str, Any]] = []
        blocked_items: List[Dict[str, Any]] = []
        cutoff = float(now) - RECENT_DONE_WINDOW_S
        rows = con.execute(
            "SELECT id, title, status, assignee, created_at, completed_at "
            "FROM tasks WHERE status != 'archived' ORDER BY COALESCE(completed_at, created_at, 0) DESC LIMIT 200"
        ).fetchall()
        for cid, title, status, assignee, created_at, completed_at in rows:
            if cid in SKIP_CARD_IDS:
                continue
            st = str(status or "").lower()
            if st == "running":
                running += 1
            elif st in ("ready", "todo"):
                ready += 1
            elif st == "blocked":
                blocked += 1
                if len(blocked_items) < 4:
                    blocked_items.append({
                        "id": str(cid),
                        "assignee": str(assignee or "unassigned"),
                        "title": str(title or "")[:90],
                    })
            elif st == "done" and completed_at and float(completed_at) >= cutoff:
                if len(recent_done) < 4:
                    recent_done.append({
                        "id": str(cid),
                        "assignee": str(assignee or "unassigned"),
                        "title": str(title or "")[:90],
                        "completed_at": float(completed_at),
                    })
        return {
            "available": True,
            "running": running,
            "ready": ready,
            "blocked": blocked,
            "ready_review": len(recent_done),
            "recent_done": recent_done,
            "blocked_items": blocked_items,
        }
    except sqlite3.Error:
        return empty
    finally:
        con.close()


def _resolve_asks_path(env: Mapping[str, str], home: Optional[Path] = None) -> Optional[Path]:
    raw = env.get(ASKS_STATE_ENV)
    if isinstance(raw, str):
        if not raw.strip():
            return None
        p = Path(raw).expanduser()
        return p if p.is_file() else None
    cfg = config(env)
    cfg_path = cfg.get("predict_asks_state") if isinstance(cfg, Mapping) else None
    if isinstance(cfg_path, str) and cfg_path.strip():
        p = Path(cfg_path).expanduser()
        return p if p.is_file() else None
    h = home or Path(env.get("HOME") or Path.home())
    for name in ("dropped-asks-reconciled.json", "flow-summary.json"):
        p = h / ".local" / "state" / "dev-standards" / name
        if p.is_file():
            return p
    return None


def read_asks_snapshot(env: Mapping[str, str], *, home: Optional[Path] = None) -> Dict[str, Any]:
    """Read-only summary of verified non-stale dropped asks from dev-standards."""
    empty = {"available": False, "active_asks": 0, "lane_counts": {}, "top_ask": None}
    path = _resolve_asks_path(env, home)
    if path is None:
        return empty
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError, TypeError):
        return empty
    if not isinstance(data, dict):
        return empty
    counts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
    lanes = data.get("active_by_lane") if isinstance(data.get("active_by_lane"), dict) else {}
    active_n = int(counts.get("ACTIVE_DROPPED") or 0)
    top_ask = None
    top_list = data.get("top_active_north_star")
    if isinstance(top_list, list) and top_list and isinstance(top_list[0], dict):
        t0 = top_list[0]
        top_ask = {
            "id": str(t0.get("id") or ""),
            "repo": str(t0.get("repo") or ""),
            "lane": str(t0.get("lane") or "hermes_north_star"),
            "theme": str(t0.get("theme") or "")[:60],
            "claim": str(t0.get("claim") or "")[:120],
        }
    return {
        "available": True,
        "active_asks": active_n,
        "lane_counts": {str(k): int(v) for k, v in lanes.items() if isinstance(v, (int, float))},
        "top_ask": top_ask,
    }


def read_flow_snapshot(
    reader: StateReader,
    now: float,
    today: date,
    *,
    bands: Optional[Mapping[str, Any]] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Read Limitless's own coarse flow/bio state + propose result without duplicating rules."""
    e = os.environ if env is None else env
    try:
        p_state, _tiers = _tools.propose_state(reader, now, today, bands, e, home)
        prop = _tools.propose(reader, now, today, bands, e, home, offer_compensation=False)
    except Exception:
        p_state = {}
        prop = {"value": {"action": _propose.NO_SUGGESTION, "rule_id": _propose.DEFAULT_ID}}
    flow = {
        "asleep": p_state.get("asleep"),
        "quiet": p_state.get("quiet"),
        "focus_block": p_state.get("focus_block"),
        "mode": p_state.get("mode") or "none",
        "window": p_state.get("window") or "unknown",
        "post_wake_peak": p_state.get("post_wake_peak"),
        "habit_today": p_state.get("habit_today"),
    }
    return flow, prop


def build_context(
    base_state: Path,
    now: float,
    *,
    event_kind: str = "poll",
    surface: str = "phone",
    at_boundary: bool = True,
    recent_intents: Optional[List[str]] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
    bands: Optional[Mapping[str, Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """Assemble semantic prediction context + read-only snapshots (Kanban, asks, propose)."""
    e = os.environ if env is None else env
    reader = StateReader(Path(base_state))
    today = date.fromtimestamp(now)
    flow, prop = read_flow_snapshot(reader, now, today, bands=bands, env=e, home=home)
    kanban_snap = read_kanban_snapshot(e, now, home=home)
    asks_snap = read_asks_snapshot(e, home=home)
    prop_val = prop.get("value") if isinstance(prop.get("value"), Mapping) else {}
    has_checkin = bool(prop_val.get("action") and prop_val.get("action") != _propose.NO_SUGGESTION)
    rec = list(recent_intents or [])
    ctx = {
        "surface": normalize_surface(surface),
        "event_kind": event_kind,
        "at_boundary": bool(at_boundary),
        "flow": flow,
        "lanes": {
            "running": kanban_snap["running"],
            "ready": kanban_snap["ready"],
            "blocked": kanban_snap["blocked"],
            "ready_review": kanban_snap["ready_review"],
            "active_asks": asks_snap["active_asks"],
        },
        "has_limitless_checkin": has_checkin,
        "prev_intent": rec[-1] if rec else "none",
        "prev2_intent": rec[-2] if len(rec) >= 2 else "none",
    }
    return ctx, kanban_snap, asks_snap, prop


def _prepare_one(
    intent: str,
    p: float,
    *,
    now: float,
    kanban_snap: Mapping[str, Any],
    asks_snap: Mapping[str, Any],
    prop: Mapping[str, Any],
    last_event: str,
) -> Optional[Dict[str, Any]]:
    t0 = time.perf_counter()
    choices_str = one_tap.choices_line(ONE_TAP_CHOICES)
    title = ""
    summary = ""
    what_changed = ""
    not_checked = "owner taste, live deploy timing, and side effects outside local state were not checked"
    commit_prompt = ""

    if intent == "review_ready_work":
        done = kanban_snap.get("recent_done") or []
        if done:
            first = done[0]
            title = f"Review completed work: {first['title']}"
            summary = f"{len(done)} completed card(s) in the last day; newest by {first['assignee']} ({first['id']})."
            what_changed = f"Card {first['id']} moved to done: {first['title']}"
            not_checked = "visual polish, merge priority, and live host rollout were not checked"
            commit_prompt = f"Show compact diff, verification status, and merge readiness for {first['id']}."
        else:
            title = "Review ready Studio work"
            summary = "No newly finished cards in local snapshot; ready to inspect open PRs."
            what_changed = f"Triggered after {last_event}"
            commit_prompt = "Check open PRs and surface the top one ready for my review."

    elif intent == "unblock_batch":
        blk = kanban_snap.get("blocked_items") or []
        if blk:
            titles = "; ".join(f"{b['id']} ({b['assignee']}): {b['title']}" for b in blk[:3])
            title = f"Unblock batch ({len(blk)} waiting)"
            summary = titles
            what_changed = f"{len(blk)} blocked Studio card(s) waiting on a gate or owner decision"
            not_checked = "whether upstream PRs or disk-relief prerequisites already cleared was not re-checked live"
            commit_prompt = f"Walk me through the waiting decisions in one batch: {', '.join(b['id'] for b in blk[:3])}."
        else:
            return None

    elif intent == "next_north_star":
        top = asks_snap.get("top_ask")
        if top:
            title = f"Next North Star ask: {top['theme'] or top['id']}"
            summary = f"[{top['repo']}] {top['claim']}"
            what_changed = f"Verified active against policy, passport, and Kanban ({asks_snap.get('active_asks', 0)} active total)"
            not_checked = "whether your priority shifted since the last ask_staleness pass was not checked"
            commit_prompt = f"Let's pick up verified active ask {top['id']} ({top['repo']}): {top['claim']}"
        else:
            return None

    elif intent == "limitless_checkin":
        pv = prop.get("value") if isinstance(prop.get("value"), Mapping) else {}
        act = pv.get("action")
        if not act or act == _propose.NO_SUGGESTION:
            return None
        title = f"Limitless check-in: {act}"
        summary = str(pv.get("because") or "Fits your current Limitless window.")
        what_changed = f"Limitless rule '{pv.get('rule_id', 'propose')}' matched your current labels"
        not_checked = "calendar meetings and immediate interruptions were not checked"
        commit_prompt = f"Start Limitless action: {act}."

    elif intent == "next_followup":
        title = "Stage next follow-up"
        summary = "Pre-warmed continuation slot for your active phone/Ripple session."
        what_changed = f"Previous reply completed on {last_event}"
        not_checked = "whether you are switching topics was not checked"
        commit_prompt = "Continue from the previous turn with the highest-leverage next step and verify it."

    else:
        return None

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "intent": intent,
        "p": round(float(p), 4),
        "title": title[:140],
        "summary": summary[:280],
        "what_changed": what_changed[:220],
        "not_checked": not_checked[:220],
        "commit_prompt": commit_prompt[:280],
        "one_tap_line": choices_str,
        "prepared_at": round(float(now), 3),
        "prepare_ms": elapsed_ms,
        "expires_at": round(float(now) + PREPARE_TTL_S, 3),
    }


def prepare_candidates(
    store: PredictStore,
    prediction: Mapping[str, Any],
    *,
    now: float,
    kanban_snap: Mapping[str, Any],
    asks_snap: Mapping[str, Any],
    prop: Mapping[str, Any],
    last_event: str,
) -> Dict[str, Any]:
    """Build and persist pre-warmed artifacts for top intents above PREPARE_THRESHOLD."""
    items: Dict[str, Any] = {}
    for cand in prediction.get("topk") or []:
        intent = cand.get("intent")
        p = float(cand.get("p") or 0.0)
        if not intent or intent == "stay_silent" or p < PREPARE_THRESHOLD:
            continue
        art = _prepare_one(
            intent,
            p,
            now=now,
            kanban_snap=kanban_snap,
            asks_snap=asks_snap,
            prop=prop,
            last_event=last_event,
        )
        if art is not None:
            items[intent] = art
    cache = {
        "schema": PREPARE_CACHE_SCHEMA,
        "updated_at": round(float(now), 3),
        "prediction_id": prediction.get("prediction_id"),
        "items": items,
    }
    return store.write_prepare_cache(cache)


def build_now_packet(
    ctx: Mapping[str, Any],
    prediction: Mapping[str, Any],
    cache: Mapping[str, Any],
    *,
    now: float,
    mode: str,
) -> Dict[str, Any]:
    """Assemble the compact (<2 KB) live NOW packet shared by phone, agents, and Ripple."""
    flow = ctx.get("flow") if isinstance(ctx.get("flow"), Mapping) else {}
    protected, protect_reason = flow_protected(flow)
    prepared_items = cache.get("items") if isinstance(cache.get("items"), Mapping) else {}
    prepared_top = []
    for cand in prediction.get("topk") or []:
        intent = cand.get("intent")
        if intent in prepared_items:
            art = prepared_items[intent]
            prepared_top.append({
                "intent": intent,
                "p": cand.get("p"),
                "title": art.get("title"),
                "one_tap_line": art.get("one_tap_line"),
                "prepared": True,
            })
    return {
        "schema": NOW_SCHEMA,
        "updated_at": round(float(now), 3),
        "mode": mode,
        "surface": ctx.get("surface"),
        "last_event": ctx.get("event_kind"),
        "flow": dict(flow),
        "flow_protected": protected,
        "flow_reason": protect_reason,
        "lanes": dict(ctx.get("lanes") or {}),
        "active_prediction": {
            "prediction_id": prediction.get("prediction_id"),
            "source": prediction.get("source"),
            "top_intent": prediction.get("top_intent"),
            "top_p": prediction.get("top_p"),
            "surface_allowed": bool(prediction.get("surface_allowed")),
            "silence_reason": prediction.get("silence_reason"),
            "topk": list(prediction.get("topk") or []),
        },
        "prepared_top3": prepared_top[:3],
        "calibration": dict(prediction.get("calibration") or {}),
        "last_context": {
            "surface": ctx.get("surface"),
            "event_kind": ctx.get("event_kind"),
            "at_boundary": bool(ctx.get("at_boundary")),
            "flow": dict(flow),
            "lanes": dict(ctx.get("lanes") or {}),
            "has_limitless_checkin": bool(ctx.get("has_limitless_checkin")),
        },
    }


def run_cycle(
    base_state: Optional[Path] = None,
    *,
    now: Optional[float] = None,
    event_kind: str = "poll",
    surface: str = "phone",
    at_boundary: bool = True,
    actual_intent: Optional[str] = None,
    do_prepare: Optional[bool] = None,
    publish_ripple_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
    bands: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Run one predict -> (optional) speculative prepare -> NOW packet -> (optional) Ripple cycle."""
    e = os.environ if env is None else env
    ts = time.time() if now is None else float(now)
    st = Path(base_state) if base_state is not None else state_dir(e)
    mode = predict_mode(env=e)
    store = PredictStore(st, e)
    recent = store.recent_intents(k=2)
    ctx, kanban_snap, asks_snap, prop = build_context(
        st,
        ts,
        event_kind=event_kind,
        surface=surface,
        at_boundary=at_boundary,
        recent_intents=recent,
        env=e,
        home=home,
        bands=bands,
    )
    prediction = store.predict_topk(ctx, top_k=3)
    if actual_intent is not None:
        store.record_episode(ts=ts, ctx=ctx, actual_intent=actual_intent, prediction=prediction)

    should_prepare = (mode in ("prepare", "ripple", "active")) if do_prepare is None else bool(do_prepare)
    if should_prepare and not flow_protected(ctx["flow"])[0]:
        cache = prepare_candidates(
            store,
            prediction,
            now=ts,
            kanban_snap=kanban_snap,
            asks_snap=asks_snap,
            prop=prop,
            last_event=event_kind,
        )
    else:
        cache = store.read_prepare_cache() or {"schema": PREPARE_CACHE_SCHEMA, "updated_at": round(ts, 3), "items": {}}

    now_pkt = store.write_now(build_now_packet(ctx, prediction, cache, now=ts, mode=mode))
    ripple_out = None
    if publish_ripple_fn is not None and (mode in ("ripple", "active") or do_prepare):
        ripple_out = publish_ripple_fn(
            store=store,
            now_packet=now_pkt,
            prediction=prediction,
            prepare_cache=cache,
            now=ts,
            env=e,
            home=home,
            force=False,
        )
        if ripple_out and ripple_out.get("published"):
            store.record_shadow(
                ts=ts,
                prediction_id=prediction["prediction_id"],
                intent=prediction["top_intent"],
                p=prediction["top_p"],
                source=prediction["source"],
                surface="ripple",
                outcome="shown",
            )
    auto_trained = None
    if event_kind in ("session_end", "post_llm_call"):
        auto_trained = store.maybe_auto_retrain(now=ts)
    return {
        "now": now_pkt,
        "prediction": prediction,
        "prepare_cache": cache,
        "ripple": ripple_out,
        "auto_trained": auto_trained,
    }


def schedule_async(
    base_state: Path,
    *,
    now: float,
    event_kind: str,
    surface: str,
    at_boundary: bool = True,
    actual_intent: Optional[str] = None,
    publish_ripple_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> bool:
    """Run one cycle on a deduplicated background daemon thread so hooks never block a turn."""
    global _ASYNC_IN_FLIGHT
    with _ASYNC_LOCK:
        if _ASYNC_IN_FLIGHT:
            return False
        _ASYNC_IN_FLIGHT = True
    env_copy = dict(os.environ if env is None else env)

    def _worker() -> None:
        global _ASYNC_IN_FLIGHT
        try:
            run_cycle(
                base_state,
                now=now,
                event_kind=event_kind,
                surface=surface,
                at_boundary=at_boundary,
                actual_intent=actual_intent,
                publish_ripple_fn=publish_ripple_fn,
                env=env_copy,
                home=home,
            )
        except Exception:
            pass
        finally:
            with _ASYNC_LOCK:
                _ASYNC_IN_FLIGHT = False

    t = threading.Thread(target=_worker, name="limitless-predict-prepare", daemon=True)
    t.start()
    return True
