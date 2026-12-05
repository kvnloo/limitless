"""The ghost: a reference side-view skeleton posed from a variant's angle keyframes, built with the lifter's own
limb lengths (measured from their track), so it moves like them at their size.

Joint chain (side view, facing +x): ankle -> knee -> hip -> shoulder -> elbow -> wrist, plus the head above the
shoulder. Given trunk lean (from vertical), hip and knee interior angles, the shin and thigh tilts follow:
thigh = 180 - hip - trunk, shin = 180 - knee - thigh.
"""
from __future__ import annotations

import math

import numpy as np

ANGLE_DEFAULTS = {"knee": 176.0, "hip": 176.0, "trunk": 4.0, "shoulder": 30.0, "elbow": 160.0}
SEGMENTS = (("shin", "ankle", "knee"), ("thigh", "knee", "hip"), ("torso", "hip", "shoulder"),
            ("upper_arm", "shoulder", "elbow"), ("forearm", "elbow", "wrist"))
# typical proportions (fraction of standing height) when a segment was never seen
_FALLBACK = {"shin": 0.25, "thigh": 0.245, "torso": 0.30, "upper_arm": 0.19, "forearm": 0.16, "head": 0.13}


def limb_lengths(an, side: str) -> dict[str, float]:
    """Median px length of each segment over frames where both ends are visible (an: analysis.Analyzer)."""
    t = an.t
    out = {}
    for name, a, b in SEGMENTS:
        pa, pb = t.point(f"{side}_{a}"), t.point(f"{side}_{b}")
        ok = t.present & (t.visibility(f"{side}_{a}") >= 0.5) & (t.visibility(f"{side}_{b}") >= 0.5)
        d = np.linalg.norm(pa - pb, axis=1)[ok]
        out[name] = float(np.median(d)) if d.size >= 3 else float("nan")
    seen = {k: v for k, v in out.items() if math.isfinite(v)}
    if seen:
        tall = float(np.median([v / _FALLBACK[k] for k, v in seen.items()]))
    else:
        tall = 1.0
    for k in list(out):
        if not math.isfinite(out[k]):
            out[k] = _FALLBACK[k] * tall
    out["head"] = _FALLBACK["head"] * tall
    return out


def pose(angles: dict, lengths: dict, ankle=(0.0, 0.0), facing: int = 1) -> dict[str, tuple[float, float]]:
    """Joint positions (image coordinates, y down) for one set of angles."""
    g = {k: float(angles.get(k, ANGLE_DEFAULTS[k])) for k in ANGLE_DEFAULTS}
    thigh = 180.0 - g["hip"] - g["trunk"]
    shin = 180.0 - g["knee"] - thigh

    def step(p, length, deg_from_up):   # positive tilts toward the facing direction
        r = math.radians(deg_from_up)
        return p[0] + facing * length * math.sin(r), p[1] - length * math.cos(r)

    j = {"ankle": tuple(ankle)}
    j["knee"] = step(j["ankle"], lengths["shin"], shin)
    j["hip"] = step(j["knee"], lengths["thigh"], -thigh)
    j["shoulder"] = step(j["hip"], lengths["torso"], g["trunk"])
    up_torso = g["trunk"]
    upper = up_torso + 180.0 - g["shoulder"]          # arm rotated forward from hanging down the torso line
    j["elbow"] = step(j["shoulder"], lengths["upper_arm"], upper)
    j["wrist"] = step(j["elbow"], lengths["forearm"], upper - (180.0 - g["elbow"]))
    j["head"] = step(j["shoulder"], lengths["head"], g["trunk"] * 0.5)
    return j


def frame_angles(ghost_series: dict, f: int) -> dict:
    return {k: float(v[f]) for k, v in ghost_series.items()}
