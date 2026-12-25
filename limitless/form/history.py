"""History over logged sets: per-exercise bests (PRs) and the fatigue trend. Stdlib only.

A PR is the heaviest load lifted for at least one rep, and the fastest analysed rep (best mean concentric
velocity) at any load. The fatigue trend is each analysed set's velocity loss, oldest first. These are the
person's own numbers, shown back to them; nothing here estimates a 1RM or prescribes a load.
"""
from __future__ import annotations

from typing import Optional


def _analysis_num(s: dict, key: str) -> Optional[float]:
    a = s.get("analysis") or {}
    v = (a.get("set") or {}).get(key) if a.get("status") == "ok" else None
    return float(v) if isinstance(v, (int, float)) else None


def exercise_history(sets: list[dict]) -> dict:
    """``{"sets": n, "heaviest": {...}|None, "fastest": {...}|None, "fatigue": [{"day", "set_id", "pct"}],
    "volume_kg": float}`` for one exercise's sets (store.all_sets rows, oldest first)."""
    heaviest = fastest = None
    fatigue, volume = [], 0.0
    for s in sets:
        day = (s.get("started_at") or "")[:10]
        load, reps = s.get("load_kg"), s.get("reps")
        if load is not None and reps:
            volume += float(load) * int(reps)
            if heaviest is None or load > heaviest["load_kg"]:
                heaviest = {"load_kg": load, "reps": reps, "day": day, "set_id": s["id"]}
        mcv = _analysis_num(s, "best_mcv_ms")
        if mcv is not None and (fastest is None or mcv > fastest["mcv_ms"]):
            fastest = {"mcv_ms": mcv, "load_kg": load, "day": day, "set_id": s["id"]}
        vl = _analysis_num(s, "velocity_loss_pct")
        if vl is not None:
            fatigue.append({"day": day, "set_id": s["id"], "pct": round(vl, 1)})
    return {"sets": len(sets), "heaviest": heaviest, "fastest": fastest, "fatigue": fatigue,
            "volume_kg": round(volume, 1)}


def summary(sets: list[dict]) -> dict:
    """Per-exercise history for every exercise that has a set, keyed by exercise id."""
    by: dict[str, list] = {}
    for s in sets:
        by.setdefault(s["exercise_id"], []).append(s)
    return {eid: exercise_history(rows) for eid, rows in by.items()}
