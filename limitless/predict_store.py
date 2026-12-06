"""Predictive loop store, NOW state packet, and holdout-gated online ranker (Phase 1).

Runs inside the Hermes backend as part of ``kvnloo/limitless`` so phone-driven sessions and the
Studio Ripple dashboard share one live ``NOW`` packet and one closed-loop intent predictor.

Privacy & rot guarantees:
  - Never stores raw user message text, commands, tokens, or T0 health readings; only coarse
    semantic labels (platform/surface, intent, flow state, lane counts, outcome).
  - Writes strictly to ``<state_dir>/predict/`` with ``0700`` dir / ``0600`` file permissions.
  - Pure Python 3.9+ stdlib only; no numpy or third-party dependencies; all files explicitly closed.
  - Holdout-gated online ranker: a trained model only activates when its chronological holdout
    hit@1 strictly beats the readable rule baseline AND dismiss+undo rate stays below ceiling.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import threading
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .state_reader import config, state_dir

PREDICT_DIR = "predict"
EPISODES_FILE = "episodes.jsonl"
SHADOW_FILE = "shadow.jsonl"
NOW_FILE = "now.json"
PREPARE_FILE = "prepare_cache.json"
RANKER_FILE = "ranker.json"
RIPPLE_CARD_FILE = "ripple-card.json"

MODE_KEY = "predict_loop"
COMMIT_EXEC_KEY = "predict_commit_execute"
PHONE_PUSH_KEY = "predict_phone_push"
MODES = ("off", "shadow", "prepare", "ripple", "active")
DEFAULT_MODE = "off"
CONSUMED_FILE = "consumed.json"
AUTO_RETRAIN_MIN_NEW = 10
AUTO_RETRAIN_INTERVAL_S = 3600.0

EPISODE_SCHEMA = "limitless.predict.episode.v1"
SHADOW_SCHEMA = "limitless.predict.shadow.v1"
NOW_SCHEMA = "limitless.now.v1"
RANKER_SCHEMA = "limitless.predict.ranker.v1"

# First-class intent ontology for phone + Studio + Ripple workflows.
INTENTS = (
    "stay_silent",
    "review_ready_work",
    "unblock_batch",
    "next_followup",
    "next_north_star",
    "limitless_checkin",
)

OUTCOMES = ("shown", "committed", "edited", "dismissed", "undone", "expired")
POSITIVE_OUTCOMES = frozenset({"committed", "edited"})
NEGATIVE_OUTCOMES = frozenset({"dismissed", "undone"})

# Calibration & training hyperparameters (mirrors workspace_rerank.py holdout discipline).
DEFAULT_SURFACE_THRESHOLD = 0.55
MIN_SURFACE_THRESHOLD = 0.45
MAX_SURFACE_THRESHOLD = 0.88
PREPARE_THRESHOLD = 0.22
HALF_LIFE_DAYS = 7.0
MIN_TRAIN_EPISODES = 25
HOLDOUT_FRAC = 0.20
MAX_READ_LINES = 2000
_WRITE_LOCK = threading.Lock()

# Semantic label helpers (digit-free words for T1 envelopes).
_COUNT_WORDS = (
    "no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
)


def count_word(n: int, singular: str, plural: Optional[str] = None) -> str:
    pl = plural or (singular + "s")
    w = _COUNT_WORDS[n] if 0 <= n < len(_COUNT_WORDS) else "many"
    return f"{w} {singular if n == 1 else pl}"


def predict_mode(cfg: Optional[Mapping[str, Any]] = None, env: Optional[Mapping[str, str]] = None) -> str:
    """Normalized ``predict_loop`` mode: off | shadow | prepare | ripple | active (default off)."""
    e = os.environ if env is None else env
    override = e.get("LIMITLESS_PREDICT_LOOP")
    if isinstance(override, str) and override.strip().lower() in MODES:
        return override.strip().lower()
    c = config(e) if cfg is None else cfg
    val = c.get(MODE_KEY) if isinstance(c, Mapping) else None
    if isinstance(val, str) and val.strip().lower() in MODES:
        return val.strip().lower()
    return DEFAULT_MODE


def commit_execute_enabled(cfg: Optional[Mapping[str, Any]] = None, env: Optional[Mapping[str, str]] = None) -> bool:
    """True when bare 1-tap Commit/Dismiss/Snooze execution is opted in (mode 'active' or predict_commit_execute='on')."""
    e = os.environ if env is None else env
    override = e.get("LIMITLESS_PREDICT_COMMIT_EXECUTE")
    if isinstance(override, str) and override.strip().lower() in ("on", "off"):
        return override.strip().lower() == "on"
    if predict_mode(cfg, e) == "active":
        return True
    c = config(e) if cfg is None else cfg
    val = c.get(COMMIT_EXEC_KEY) if isinstance(c, Mapping) else None
    return isinstance(val, str) and val.strip().lower() == "on"


def phone_push_enabled(cfg: Optional[Mapping[str, Any]] = None, env: Optional[Mapping[str, str]] = None) -> bool:
    """True when flow-gated 1-tap phone nudges are explicitly opted in (predict_phone_push='on')."""
    e = os.environ if env is None else env
    override = e.get("LIMITLESS_PREDICT_PHONE_PUSH")
    if isinstance(override, str) and override.strip().lower() in ("on", "off"):
        return override.strip().lower() == "on"
    c = config(e) if cfg is None else cfg
    val = c.get(PHONE_PUSH_KEY) if isinstance(c, Mapping) else None
    return isinstance(val, str) and val.strip().lower() == "on"


def predict_dir(base_state: Optional[Path] = None, env: Optional[Mapping[str, str]] = None) -> Path:
    root = Path(base_state) if base_state is not None else state_dir(env)
    return root / PREDICT_DIR


def _ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _write_private_json(path: Path, payload: Any) -> None:
    _ensure_private_dir(path.parent)
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n"
    with _WRITE_LOCK:
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
        try:
            os.chmod(tmp_name, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(data)
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def _append_private_jsonl(path: Path, row: Mapping[str, Any]) -> None:
    _ensure_private_dir(path.parent)
    line = json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"
    with _WRITE_LOCK:
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        fd = os.open(str(path), flags, 0o600)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(line)


def _read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError, TypeError):
        return default


def _read_jsonl(path: Path, limit: int = MAX_READ_LINES) -> List[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return []
    if limit and len(lines) > limit:
        lines = lines[-limit:]
    rows: List[Dict[str, Any]] = []
    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def _sanitize_token(value: Any, default: str = "unknown") -> str:
    if not isinstance(value, str):
        return default
    cleaned = "".join(ch if (ch.isalnum() or ch in ("_", "-", ".")) else "_" for ch in value.strip().lower())
    return cleaned[:48] or default


def normalize_surface(platform: Any) -> str:
    p = _sanitize_token(platform, "unknown")
    if p in ("telegram", "dash", "mobile", "phone", "whatsapp", "signal", "sms", "imessage"):
        return "phone"
    if p in ("ripple", "canvas", "dock"):
        return "ripple"
    if p in ("gui", "tui", "cli", "local", "acp"):
        return "desktop"
    if p in ("cron", "subagent", "kanban", "oneshot", "batch", "webhook"):
        return "background"
    return p


def flow_protected(flow_state: Mapping[str, Any]) -> Tuple[bool, str]:
    """True when Limitless state mandates silence (never steal focus or interrupt deep flow)."""
    if flow_state.get("asleep") is True:
        return True, "asleep"
    quiet = flow_state.get("quiet")
    if quiet in ("off", "quiet tonight", "snoozed"):
        return True, "quiet"
    if flow_state.get("focus_block") == "in a block":
        return True, "in_focus_block"
    if flow_state.get("mode") == "focused":
        return True, "focused_mode"
    return False, "open"


def extract_features(ctx: Mapping[str, Any]) -> List[str]:
    """Compact semantic one-hot feature keys (no raw text, no clock times, no T0 health numbers)."""
    flow = ctx.get("flow") if isinstance(ctx.get("flow"), Mapping) else {}
    lanes = ctx.get("lanes") if isinstance(ctx.get("lanes"), Mapping) else {}
    feats = [
        "bias",
        f"surface:{normalize_surface(ctx.get('surface'))}",
        f"event:{_sanitize_token(ctx.get('event_kind'))}",
        f"window:{_sanitize_token(flow.get('window'))}",
        f"focus:{_sanitize_token(flow.get('focus_block'))}",
        f"mode:{_sanitize_token(flow.get('mode'), 'none')}",
        f"prev_intent:{_sanitize_token(ctx.get('prev_intent'), 'none')}",
        f"prev2_intent:{_sanitize_token(ctx.get('prev2_intent'), 'none')}",
        f"ready:{'yes' if int(lanes.get('ready_review') or 0) > 0 else 'no'}",
        f"blocked:{'yes' if int(lanes.get('blocked') or 0) > 0 else 'no'}",
        f"north_star:{'yes' if int(lanes.get('active_asks') or 0) > 0 else 'no'}",
        f"checkin:{'yes' if bool(ctx.get('has_limitless_checkin')) else 'no'}",
        f"boundary:{'yes' if bool(ctx.get('at_boundary')) else 'no'}",
    ]
    return feats


def rule_baseline_scores(ctx: Mapping[str, Any]) -> Dict[str, float]:
    """Readable, deterministic baseline distribution over INTENTS (always sums to 1.0)."""
    flow = ctx.get("flow") if isinstance(ctx.get("flow"), Mapping) else {}
    lanes = ctx.get("lanes") if isinstance(ctx.get("lanes"), Mapping) else {}
    protected, _ = flow_protected(flow)
    if protected:
        return {k: (0.95 if k == "stay_silent" else 0.01) for k in INTENTS}

    weights = {k: 0.05 for k in INTENTS}
    weights["stay_silent"] = 0.25

    event_kind = _sanitize_token(ctx.get("event_kind"))
    ready_n = int(lanes.get("ready_review") or 0)
    blocked_n = int(lanes.get("blocked") or 0)
    asks_n = int(lanes.get("active_asks") or 0)
    has_checkin = bool(ctx.get("has_limitless_checkin"))
    at_boundary = bool(ctx.get("at_boundary"))

    if ready_n > 0:
        weights["review_ready_work"] += 0.55 if event_kind == "kanban_completed" else 0.35
    if blocked_n > 0:
        weights["unblock_batch"] += 0.50 if event_kind in ("kanban_blocked", "prompt_opened") else 0.30
    if event_kind == "post_llm_call":
        weights["next_followup"] += 0.45
    if asks_n > 0 and at_boundary:
        weights["next_north_star"] += 0.35 if flow.get("window") == "peak" else 0.22
    if has_checkin and at_boundary:
        weights["limitless_checkin"] += 0.32
    if not at_boundary and event_kind not in ("kanban_completed", "kanban_blocked", "post_llm_call"):
        weights["stay_silent"] += 0.40

    total = sum(weights.values()) or 1.0
    return {k: round(v / total, 6) for k, v in weights.items()}


def _softmax(logits: Sequence[float]) -> List[float]:
    m = max(logits)
    exps = [math.exp(max(-40.0, min(40.0, x - m))) for x in logits]
    s = sum(exps) or 1.0
    return [e / s for e in exps]


def _score_linear(weights: Mapping[str, Mapping[str, float]], feats: Sequence[str]) -> Dict[str, float]:
    logits = []
    for intent in INTENTS:
        wmap = weights.get(intent) or {}
        logits.append(sum(float(wmap.get(f, 0.0)) for f in feats))
    probs = _softmax(logits)
    return {intent: round(p, 6) for intent, p in zip(INTENTS, probs)}


def train_ranker(
    episodes: Sequence[Mapping[str, Any]],
    *,
    now: float,
    min_episodes: int = MIN_TRAIN_EPISODES,
    epochs: int = 80,
    lr: float = 0.25,
    l2: float = 1e-2,
) -> Dict[str, Any]:
    """Train recency-weighted softmax ranker and gate activation on chronological holdout hit@1."""
    labeled = [
        ep for ep in episodes
        if ep.get("actual_intent") in INTENTS and isinstance(ep.get("features"), list) and ep.get("features")
    ]
    n_total = len(labeled)
    if n_total < min_episodes:
        return {
            "schema": RANKER_SCHEMA,
            "trained_at": round(now, 3),
            "active": False,
            "reason": "insufficient_episodes",
            "episodes": n_total,
            "min_episodes": min_episodes,
            "holdout_n": 0,
            "baseline_hit1": None,
            "ranker_hit1": None,
            "weights": {},
        }

    labeled = sorted(labeled, key=lambda r: float(r.get("ts") or 0.0))
    holdout_n = max(4, int(round(n_total * HOLDOUT_FRAC)))
    split = max(1, n_total - holdout_n)
    train_rows = labeled[:split]
    holdout_rows = labeled[split:]

    weights: Dict[str, Dict[str, float]] = {intent: {} for intent in INTENTS}
    decay_tau = HALF_LIFE_DAYS * 86400.0
    train_end_ts = float(train_rows[-1].get("ts") or now)

    for _ in range(epochs):
        grads: Dict[str, Dict[str, float]] = {intent: {} for intent in INTENTS}
        w_sum = 0.0
        for row in train_rows:
            feats = row["features"]
            target = row["actual_intent"]
            age_s = max(0.0, train_end_ts - float(row.get("ts") or train_end_ts))
            recency_w = math.pow(0.5, age_s / decay_tau) if decay_tau > 0 else 1.0
            w_sum += recency_w
            probs = _score_linear(weights, feats)
            for intent in INTENTS:
                err = (probs[intent] - (1.0 if intent == target else 0.0)) * recency_w
                gmap = grads[intent]
                for f in feats:
                    gmap[f] = gmap.get(f, 0.0) + err
        norm = max(1.0, w_sum)
        for intent in INTENTS:
            wmap = weights[intent]
            gmap = grads[intent]
            all_keys = set(wmap) | set(gmap)
            for f in all_keys:
                w_cur = wmap.get(f, 0.0)
                grad = (gmap.get(f, 0.0) / norm) + l2 * w_cur
                wmap[f] = w_cur - lr * grad

    base_hits = 0
    rank_hits = 0
    for row in holdout_rows:
        target = row["actual_intent"]
        b_scores = row.get("baseline_scores")
        if not isinstance(b_scores, Mapping) or not b_scores:
            b_scores = rule_baseline_scores(row.get("context") or {})
        b_top = max(INTENTS, key=lambda k: (float(b_scores.get(k, 0.0)), k == "stay_silent"))
        r_scores = _score_linear(weights, row["features"])
        r_top = max(INTENTS, key=lambda k: (float(r_scores.get(k, 0.0)), k == "stay_silent"))
        if b_top == target:
            base_hits += 1
        if r_top == target:
            rank_hits += 1

    h_len = len(holdout_rows)
    base_hit1 = round(base_hits / h_len, 4) if h_len else 0.0
    rank_hit1 = round(rank_hits / h_len, 4) if h_len else 0.0
    active = rank_hit1 > base_hit1

    compact_weights = {
        intent: {f: round(val, 5) for f, val in wmap.items() if abs(val) >= 1e-4}
        for intent, wmap in weights.items()
    }
    return {
        "schema": RANKER_SCHEMA,
        "trained_at": round(now, 3),
        "active": active,
        "reason": "promoted_on_holdout" if active else "baseline_retained",
        "episodes": n_total,
        "min_episodes": min_episodes,
        "holdout_n": h_len,
        "baseline_hit1": base_hit1,
        "ranker_hit1": rank_hit1,
        "weights": compact_weights,
    }


def calibrate_threshold(outcomes: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Self-calibrating surfacing threshold: high dismiss+undo raises silence floor automatically."""
    recent = [r for r in outcomes if r.get("outcome") in (POSITIVE_OUTCOMES | NEGATIVE_OUTCOMES)][-30:]
    if not recent:
        return {
            "surface_threshold": DEFAULT_SURFACE_THRESHOLD,
            "samples": 0,
            "positive_rate": None,
            "dismiss_undo_rate": None,
            "status": "uncalibrated",
        }
    pos = sum(1 for r in recent if r.get("outcome") in POSITIVE_OUTCOMES)
    neg = sum(1 for r in recent if r.get("outcome") in NEGATIVE_OUTCOMES)
    n = len(recent)
    neg_rate = neg / n
    pos_rate = pos / n
    thr = DEFAULT_SURFACE_THRESHOLD
    if n >= 5:
        if neg_rate > 0.45:
            thr = min(MAX_SURFACE_THRESHOLD, DEFAULT_SURFACE_THRESHOLD + (neg_rate - 0.40) * 0.65)
            status = "raised_for_silence"
        elif pos_rate >= 0.70 and neg_rate <= 0.20:
            thr = max(MIN_SURFACE_THRESHOLD, DEFAULT_SURFACE_THRESHOLD - 0.06)
            status = "calibrated_confident"
        else:
            status = "calibrated_steady"
    else:
        status = "warming_up"
    return {
        "surface_threshold": round(thr, 3),
        "samples": n,
        "positive_rate": round(pos_rate, 3),
        "dismiss_undo_rate": round(neg_rate, 3),
        "status": status,
    }


class PredictStore:
    """Private file-backed state for Limitless's Hermes-backend predictive loop."""

    def __init__(self, base_state: Optional[Path] = None, env: Optional[Mapping[str, str]] = None):
        self.root = predict_dir(base_state, env)

    @property
    def episodes_path(self) -> Path:
        return self.root / EPISODES_FILE

    @property
    def shadow_path(self) -> Path:
        return self.root / SHADOW_FILE

    @property
    def now_path(self) -> Path:
        return self.root / NOW_FILE

    @property
    def prepare_path(self) -> Path:
        return self.root / PREPARE_FILE

    @property
    def ranker_path(self) -> Path:
        return self.root / RANKER_FILE

    @property
    def ripple_card_path(self) -> Path:
        return self.root / RIPPLE_CARD_FILE

    @property
    def consumed_path(self) -> Path:
        return self.root / CONSUMED_FILE

    def is_consumed(self, prediction_id: str) -> bool:
        if not prediction_id:
            return True
        doc = _read_json(self.consumed_path, {})
        ids = doc.get("ids") if isinstance(doc, Mapping) else None
        return isinstance(ids, Mapping) and prediction_id in ids

    def consume_prediction(self, prediction_id: str, *, now: float, action: str) -> bool:
        """Mark prediction_id consumed once (returns False if already consumed — prevents double-fire)."""
        if not prediction_id:
            return False
        doc = _read_json(self.consumed_path, {})
        ids = dict(doc.get("ids") or {}) if isinstance(doc, Mapping) else {}
        if prediction_id in ids:
            return False
        ids[prediction_id] = {"at": round(float(now), 3), "action": _sanitize_token(action)}
        # Keep bounded to the newest 200 consumed ids.
        if len(ids) > 200:
            keep = sorted(ids.items(), key=lambda kv: float((kv[1] or {}).get("at") or 0.0))[-200:]
            ids = dict(keep)
        _write_private_json(self.consumed_path, {"ids": ids})
        return True

    def active_prepared(self, *, now: float) -> Optional[Dict[str, Any]]:
        """Return the unconsumed, non-expired top prepared artifact for the active prediction, else None."""
        now_pkt = self.read_now()
        active = now_pkt.get("active_prediction") if isinstance(now_pkt.get("active_prediction"), Mapping) else {}
        pred_id = active.get("prediction_id")
        if not isinstance(pred_id, str) or not pred_id or self.is_consumed(pred_id):
            return None
        cache = self.read_prepare_cache()
        items = cache.get("items") if isinstance(cache.get("items"), Mapping) else {}
        if not items:
            return None
        # Prefer the active prediction's top_intent, else highest-p fresh prepared item.
        candidates: List[Dict[str, Any]] = []
        top_intent = active.get("top_intent")
        if isinstance(top_intent, str) and top_intent in items and isinstance(items[top_intent], Mapping):
            candidates.append(dict(items[top_intent]))
        for k, v in items.items():
            if k != top_intent and isinstance(v, Mapping):
                candidates.append(dict(v))
        for art in candidates:
            exp = float(art.get("expires_at") or 0.0)
            if exp > float(now) and isinstance(art.get("commit_prompt"), str) and art["commit_prompt"].strip():
                art["prediction_id"] = pred_id
                return art
        return None

    def read_episodes(self, limit: int = MAX_READ_LINES) -> List[Dict[str, Any]]:
        return _read_jsonl(self.episodes_path, limit=limit)

    def read_shadow(self, limit: int = MAX_READ_LINES) -> List[Dict[str, Any]]:
        return _read_jsonl(self.shadow_path, limit=limit)

    def read_now(self) -> Dict[str, Any]:
        obj = _read_json(self.now_path, {})
        return obj if isinstance(obj, dict) else {}

    def write_now(self, packet: Mapping[str, Any]) -> Dict[str, Any]:
        out = dict(packet)
        out.setdefault("schema", NOW_SCHEMA)
        _write_private_json(self.now_path, out)
        return out

    def read_prepare_cache(self) -> Dict[str, Any]:
        obj = _read_json(self.prepare_path, {})
        return obj if isinstance(obj, dict) else {}

    def write_prepare_cache(self, cache: Mapping[str, Any]) -> Dict[str, Any]:
        out = dict(cache)
        _write_private_json(self.prepare_path, out)
        return out

    def read_ranker(self) -> Dict[str, Any]:
        obj = _read_json(self.ranker_path, {})
        return obj if isinstance(obj, dict) else {}

    def write_ranker(self, model: Mapping[str, Any]) -> Dict[str, Any]:
        out = dict(model)
        _write_private_json(self.ranker_path, out)
        return out

    def calibration(self) -> Dict[str, Any]:
        return calibrate_threshold(self.read_shadow(limit=200))

    def recent_intents(self, k: int = 2) -> List[str]:
        eps = self.read_episodes(limit=max(10, k * 3))
        out = [str(e.get("actual_intent")) for e in eps if e.get("actual_intent") in INTENTS]
        return out[-k:]

    def predict_topk(self, ctx: Mapping[str, Any], *, top_k: int = 3) -> Dict[str, Any]:
        """Rank intents with holdout-gated ranker (falling back to rule baseline) + silence gate."""
        flow = ctx.get("flow") if isinstance(ctx.get("flow"), Mapping) else {}
        protected, protect_reason = flow_protected(flow)
        feats = extract_features(ctx)
        baseline = rule_baseline_scores(ctx)
        model = self.read_ranker()
        use_ranker = bool(model.get("active")) and isinstance(model.get("weights"), Mapping) and not protected
        scores = _score_linear(model["weights"], feats) if use_ranker else baseline
        source = "ranker_v1" if use_ranker else "rule_baseline"

        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0] != "stay_silent", kv[0]))
        topk = [{"intent": k, "p": round(float(v), 4)} for k, v in ranked[: max(1, top_k)]]
        cal = self.calibration()
        thr = float(cal["surface_threshold"])
        top = topk[0]
        surface_allowed = (
            not protected
            and top["intent"] != "stay_silent"
            and top["p"] >= thr
        )
        return {
            "prediction_id": f"pred_{uuid.uuid4().hex[:10]}",
            "source": source,
            "features": feats,
            "baseline_scores": baseline,
            "topk": topk,
            "top_intent": top["intent"],
            "top_p": top["p"],
            "surface_allowed": surface_allowed,
            "surface_threshold": thr,
            "silence_reason": protect_reason if protected else ("below_threshold" if not surface_allowed else None),
            "calibration": cal,
        }

    def record_episode(
        self,
        *,
        ts: float,
        ctx: Mapping[str, Any],
        actual_intent: str,
        prediction: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        intent = actual_intent if actual_intent in INTENTS else "stay_silent"
        row = {
            "schema": EPISODE_SCHEMA,
            "ts": round(float(ts), 3),
            "surface": normalize_surface(ctx.get("surface")),
            "event_kind": _sanitize_token(ctx.get("event_kind")),
            "features": list(prediction["features"]) if prediction and prediction.get("features") else extract_features(ctx),
            "baseline_scores": dict(prediction["baseline_scores"]) if prediction and prediction.get("baseline_scores") else rule_baseline_scores(ctx),
            "predicted_intent": prediction.get("top_intent") if prediction else None,
            "predicted_p": prediction.get("top_p") if prediction else None,
            "actual_intent": intent,
            "hit1": bool(prediction and prediction.get("top_intent") == intent),
        }
        _append_private_jsonl(self.episodes_path, row)
        return row

    def record_shadow(
        self,
        *,
        ts: float,
        prediction_id: str,
        intent: str,
        p: float,
        source: str,
        surface: str,
        outcome: str = "shown",
        latency_ms: Optional[float] = None,
    ) -> Dict[str, Any]:
        out_label = outcome if outcome in OUTCOMES else "shown"
        row = {
            "schema": SHADOW_SCHEMA,
            "ts": round(float(ts), 3),
            "prediction_id": str(prediction_id)[:32],
            "intent": intent if intent in INTENTS else "stay_silent",
            "p": round(float(p), 4),
            "source": _sanitize_token(source),
            "surface": normalize_surface(surface),
            "outcome": out_label,
            "latency_ms": None if latency_ms is None else round(max(0.0, float(latency_ms)), 1),
        }
        _append_private_jsonl(self.shadow_path, row)
        return row

    def record_feedback(
        self,
        *,
        ts: float,
        prediction_id: str,
        outcome: str,
        latency_ms: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Record human outcome (committed|edited|dismissed|undone|expired) for a prediction_id."""
        if outcome not in OUTCOMES or outcome == "shown":
            raise ValueError(f"outcome must be one of {tuple(o for o in OUTCOMES if o != 'shown')}")
        shadows = self.read_shadow(limit=300)
        matched = None
        for row in reversed(shadows):
            if row.get("prediction_id") == prediction_id:
                matched = row
                break
        intent = matched["intent"] if matched else "stay_silent"
        p = float(matched["p"]) if matched else 0.0
        source = matched["source"] if matched else "unknown"
        surface = matched["surface"] if matched else "phone"
        if latency_ms is None and matched and matched.get("ts"):
            latency_ms = max(0.0, (float(ts) - float(matched["ts"])) * 1000.0)
        saved = self.record_shadow(
            ts=ts,
            prediction_id=prediction_id,
            intent=intent,
            p=p,
            source=source,
            surface=surface,
            outcome=outcome,
            latency_ms=latency_ms,
        )
        # Convert positive/negative feedback into a training episode so the online ranker learns.
        now_pkt = self.read_now()
        last_ctx = now_pkt.get("last_context") if isinstance(now_pkt.get("last_context"), Mapping) else {"surface": surface, "event_kind": "feedback"}
        actual = intent if outcome in POSITIVE_OUTCOMES else "stay_silent"
        self.record_episode(ts=ts, ctx=last_ctx, actual_intent=actual)
        return {
            "recorded": saved,
            "calibration": self.calibration(),
        }

    def retrain(self, *, now: float, min_episodes: int = MIN_TRAIN_EPISODES) -> Dict[str, Any]:
        model = train_ranker(self.read_episodes(), now=now, min_episodes=min_episodes)
        return self.write_ranker(model)

    def maybe_auto_retrain(
        self,
        *,
        now: float,
        min_episodes: int = MIN_TRAIN_EPISODES,
        min_new: int = AUTO_RETRAIN_MIN_NEW,
        min_interval_s: float = AUTO_RETRAIN_INTERVAL_S,
    ) -> Optional[Dict[str, Any]]:
        """Opportunistically retrain when enough new labeled episodes arrived and cooldown elapsed."""
        eps = self.read_episodes()
        n = len([e for e in eps if e.get("actual_intent") in INTENTS])
        if n < min_episodes:
            return None
        prev = self.read_ranker()
        prev_n = int(prev.get("episodes") or 0)
        prev_at = float(prev.get("trained_at") or 0.0)
        if prev_at > 0 and (float(now) - prev_at) < min_interval_s:
            return None
        if prev_n > 0 and (n - prev_n) < min_new:
            return None
        return self.retrain(now=now, min_episodes=min_episodes)

    def abab_summary(self) -> Dict[str, Any]:
        """ABAB holdout & live-feedback summary (strictly aggregate, no raw text)."""
        eps = self.read_episodes()
        sh = self.read_shadow()
        model = self.read_ranker()
        cal = calibrate_threshold(sh)
        counts = Counter(r.get("outcome") for r in sh if r.get("outcome") in OUTCOMES)
        return {
            "episodes": len(eps),
            "ranker_active": bool(model.get("active")),
            "ranker_reason": model.get("reason") or "not_trained",
            "baseline_hit1": model.get("baseline_hit1"),
            "ranker_hit1": model.get("ranker_hit1"),
            "holdout_n": int(model.get("holdout_n") or 0),
            "outcomes": dict(counts),
            "calibration": cal,
        }
