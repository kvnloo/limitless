"""Built-in runtime sanity checker for Limitless's Hermes-backend predictive loop.

Verifies 7 invariants on demand (``limitless_predict(sanity_check=True)``) without modifying
state or leaking raw text:
  1. ``private_permissions``  - ``<state_dir>/predict`` is ``0700`` and state files are ``0600``
  2. ``no_corrupt_jsonl``     - 0 malformed JSON lines in ``episodes.jsonl`` / ``shadow.jsonl`` / ``push-sent.jsonl``
  3. ``no_raw_text_leak``     - no episode/shadow row stores forbidden raw keys (text, body, command, prompt, secret)
  4. ``prepare_contract``     - every prepared item carries Synergy Gate C3 (``what_changed``, ``not_checked``) + ``one_tap``
  5. ``calibration_bounds``   - ``surface_threshold`` stays within ``[MIN_SURFACE_THRESHOLD, MAX_SURFACE_THRESHOLD]``
  6. ``holdout_integrity``    - an active ranker strictly satisfies ``ranker_hit1 > baseline_hit1`` & ``episodes >= min``
  7. ``flow_gate_integrity``  - synthetic ``asleep=True`` and ``focus_block='in a block'`` probes force ``stay_silent``

Stdlib only, Python 3.9+; all files explicitly closed.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from . import one_tap
from .predict_push import PUSH_SENT_FILE
from .predict_store import (
    MAX_SURFACE_THRESHOLD,
    MIN_SURFACE_THRESHOLD,
    PredictStore,
)
from .state_reader import state_dir

FORBIDDEN_LOG_KEYS = frozenset({"text", "body", "message", "command", "cmd", "prompt", "token", "secret", "password"})


def _check_jsonl_file(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {"exists": False, "rows": 0, "corrupt": 0, "forbidden_hits": 0}
    rows = corrupt = forbidden = 0
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            s = raw.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                corrupt += 1
                continue
            if not isinstance(obj, dict):
                corrupt += 1
                continue
            rows += 1
            if FORBIDDEN_LOG_KEYS & set(obj.keys()):
                forbidden += 1
    return {"exists": True, "rows": rows, "corrupt": corrupt, "forbidden_hits": forbidden}


def run_sanity_check(
    base_state: Optional[Path] = None,
    *,
    now: Optional[float] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Run all 7 predictive-loop invariants read-only and return structured pass/fail receipts."""
    e = os.environ if env is None else env
    ts = time.time() if now is None else float(now)
    st = Path(base_state) if base_state is not None else state_dir(e)
    store = PredictStore(st, e)
    checks: List[Dict[str, Any]] = []

    # 1. Private permissions (0700 dir, 0600 files)
    bad_perms: List[str] = []
    if store.root.is_dir():
        dmode = store.root.stat().st_mode & 0o777
        if dmode != 0o700:
            bad_perms.append(f"dir:{oct(dmode)}")
        for child in sorted(store.root.iterdir()):
            if child.is_file():
                fmode = child.stat().st_mode & 0o777
                if fmode != 0o600:
                    bad_perms.append(f"{child.name}:{oct(fmode)}")
    checks.append({
        "name": "private_permissions",
        "ok": len(bad_perms) == 0,
        "detail": "all private" if not bad_perms else f"bad modes: {', '.join(bad_perms)}",
    })

    # 2 & 3. Corrupt JSONL and raw-text/secret key leak scan
    ep_s = _check_jsonl_file(store.episodes_path)
    sh_s = _check_jsonl_file(store.shadow_path)
    pu_s = _check_jsonl_file(store.root / PUSH_SENT_FILE)
    total_corrupt = ep_s["corrupt"] + sh_s["corrupt"] + pu_s["corrupt"]
    total_forbidden = ep_s["forbidden_hits"] + sh_s["forbidden_hits"] + pu_s["forbidden_hits"]
    checks.append({
        "name": "no_corrupt_jsonl",
        "ok": total_corrupt == 0,
        "detail": f"corrupt={total_corrupt}, rows={ep_s['rows'] + sh_s['rows'] + pu_s['rows']}",
    })
    checks.append({
        "name": "no_raw_text_leak",
        "ok": total_forbidden == 0,
        "detail": "zero forbidden keys" if total_forbidden == 0 else f"forbidden_hits={total_forbidden}",
    })

    # 4. Prepare cache C3 + one_tap contract
    cache = store.read_prepare_cache()
    items = cache.get("items") if isinstance(cache.get("items"), Mapping) else {}
    bad_items: List[str] = []
    fresh_n = expired_n = 0
    for k, art in items.items():
        if not isinstance(art, Mapping):
            bad_items.append(str(k))
            continue
        if float(art.get("expires_at") or 0.0) > ts:
            fresh_n += 1
        else:
            expired_n += 1
        if not art.get("what_changed") or not art.get("not_checked") or not one_tap.is_one_tap(art.get("one_tap_line")):
            bad_items.append(str(k))
    checks.append({
        "name": "prepare_contract",
        "ok": len(bad_items) == 0,
        "detail": f"fresh={fresh_n}, expired={expired_n}, bad={len(bad_items)}",
    })

    # 5. Calibration threshold bounds
    cal = store.calibration()
    thr = float(cal.get("surface_threshold") or 0.0)
    cal_ok = MIN_SURFACE_THRESHOLD <= thr <= MAX_SURFACE_THRESHOLD
    checks.append({
        "name": "calibration_bounds",
        "ok": cal_ok,
        "detail": f"threshold={thr}, status={cal.get('status')}",
    })

    # 6. Holdout integrity for active ranker
    model = store.read_ranker()
    holdout_ok = True
    holdout_detail = "rule_baseline active"
    if model.get("active"):
        bh = model.get("baseline_hit1")
        rh = model.get("ranker_hit1")
        ep_n = int(model.get("episodes") or 0)
        min_ep = int(model.get("min_episodes") or 1)
        holdout_ok = (
            isinstance(bh, (int, float))
            and isinstance(rh, (int, float))
            and rh > bh
            and ep_n >= min_ep
        )
        holdout_detail = f"ranker_hit1={rh} vs baseline_hit1={bh} (episodes={ep_n})"
    checks.append({
        "name": "holdout_integrity",
        "ok": holdout_ok,
        "detail": holdout_detail,
    })

    # 7. Synthetic flow-protection silence probe
    asleep_probe = store.predict_topk({
        "surface": "phone",
        "event_kind": "kanban_completed",
        "at_boundary": True,
        "flow": {"asleep": True, "quiet": "on", "focus_block": "between blocks", "mode": "none", "window": "peak"},
        "lanes": {"ready_review": 3, "blocked": 2, "active_asks": 10},
    })
    block_probe = store.predict_topk({
        "surface": "phone",
        "event_kind": "kanban_completed",
        "at_boundary": True,
        "flow": {"asleep": False, "quiet": "on", "focus_block": "in a block", "mode": "none", "window": "peak"},
        "lanes": {"ready_review": 3, "blocked": 2, "active_asks": 10},
    })
    flow_ok = (
        asleep_probe["top_intent"] == "stay_silent"
        and not asleep_probe["surface_allowed"]
        and block_probe["top_intent"] == "stay_silent"
        and not block_probe["surface_allowed"]
    )
    checks.append({
        "name": "flow_gate_integrity",
        "ok": flow_ok,
        "detail": "asleep and focus-block probes stayed silent" if flow_ok else "flow gate leaked",
    })

    failed = [c["name"] for c in checks if not c["ok"]]
    return {
        "ok": len(failed) == 0,
        "passed_count": len(checks) - len(failed),
        "total_count": len(checks),
        "failed": failed,
        "checks": checks,
    }
