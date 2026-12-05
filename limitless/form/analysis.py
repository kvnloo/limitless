"""One set's analysis: PoseTrack + exercise Spec -> per-rep numbers, variant, checks, score and at most 3 cues.

Order is the gate order from the earlier squat work: coverage first (abstain below COVERAGE_MIN), then the
scale (no cm, m/s or W without one), then reps, then angles. Everything here is pure NumPy on the track.
Angles are image-plane angles: a side or three-quarter camera judges the sagittal ones, a front or back camera
judges left/right symmetry only (each check names its views). Output is RESEARCH, not medical advice.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from .ghost import ANGLE_DEFAULTS, limb_lengths
from .library import VIEWS, Check, Spec
from .pose import PoseTrack

COVERAGE_MIN = 0.8
VIS_MIN = 0.5
PLATE_CM = 45.0          # IWF bumper plate diameter
G = 9.81
ZONE = 0.25              # a rep must travel from the bottom quarter to the top quarter of the set's range
SETTLE = 0.05            # movement starts/ends within 5% of the range from a turnaround
RESEARCH = "RESEARCH: image-plane estimates from one camera; not medical advice"
SAGITTAL = ("knee", "hip", "trunk")
TRUST_MIN = 0.75         # a rep is scored only when the tracked implement landmark is seen on this share of its frames
UNIT_METRICS = ("rom_cm", "drift_cm", "mcv_ms", "velocity_loss_pct", "offset_cm")
_TRIPLES = {"knee": ("hip", "knee", "ankle"), "hip": ("shoulder", "hip", "knee"),
            "elbow": ("shoulder", "elbow", "wrist"), "shoulder": ("hip", "shoulder", "elbow")}
_VERTICALS = {"trunk": ("hip", "shoulder"), "shin": ("ankle", "knee"), "forearm": ("elbow", "wrist")}


@dataclass
class Rep:
    """One rep. The concentric (implement moving up, bottom -> top) is what makes it count; the eccentric is the
    adjacent way down (before it for a top-start lift, after it for a bottom-start one) and may be cut off by the
    clip. ``partial`` = only an eccentric was filmed. Phase tuples are (movement onset, arrival) frames."""
    index: int
    con: Optional[tuple[int, int]]
    ecc: Optional[tuple[int, int]]
    top: int
    bottom: int
    metrics: dict = field(default_factory=dict)
    checks: dict = field(default_factory=dict)   # check id -> status
    score: Optional[int] = None

    @property
    def partial(self) -> bool:
        return self.con is None

    @property
    def span(self) -> tuple[int, int]:
        fr = [f for ph in (self.con, self.ecc) if ph for f in ph]
        return min(fr), max(fr)


@dataclass
class SetResult:
    payload: dict                               # JSON-ready report (API, app, PDF)
    series: dict = field(default_factory=dict)  # per-frame arrays for the overlay render
    reps: list = field(default_factory=list)


# ---------- signal helpers ----------

def _fill(v: np.ndarray, ok: np.ndarray) -> np.ndarray:
    """Linear fill of frames where ``ok`` is False; fewer than 2 good frames -> all NaN."""
    out = v.astype(np.float64).copy()
    idx = np.arange(len(v))
    good = ok & np.isfinite(out)
    if good.sum() < 2:
        return np.full_like(out, np.nan)
    out[~good] = np.interp(idx[~good], idx[good], out[good])
    return out


def _smooth(v: np.ndarray, win: int) -> np.ndarray:
    if win <= 1 or np.isnan(v).all():
        return v
    pad = np.pad(v, (win // 2, win - 1 - win // 2), mode="edge")
    return np.convolve(pad, np.ones(win) / win, mode="valid")


def _angle3(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Interior angle at b (degrees) per frame."""
    u, v = a - b, c - b
    cos = (u * v).sum(1) / (np.linalg.norm(u, axis=1) * np.linalg.norm(v, axis=1) + 1e-9)
    return np.degrees(np.arccos(np.clip(cos, -1, 1)))


def _from_vertical(lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """Angle (degrees) of the lo->hi segment from straight up, 0..180, either direction."""
    d = hi - lo
    return np.degrees(np.arctan2(np.abs(d[:, 0]), -d[:, 1]))


def segment_reps(height: np.ndarray, start: str, min_span: float) -> list[Rep]:
    """Reps from the implement's height (up positive). Hysteresis zones (bottom/top ZONE of the 5-95% range)
    turn the trace into alternating bottom/top visits; each bottom->top move is a concentric, each top->bottom an
    eccentric. A rep is a concentric plus its eccentric (the one before it when the lift starts at the top, the
    one after when it starts at the bottom); a leftover eccentric is a partial rep."""
    lo, hi = np.percentile(height, 5), np.percentile(height, 95)
    if hi - lo < min_span:
        return []
    n = (height - lo) / (hi - lo)
    runs: list[list] = []          # [zone, frames]
    for f, val in enumerate(n):
        z = "T" if val >= 1 - ZONE else "B" if val <= ZONE else None
        if z is None:
            continue
        if runs and runs[-1][0] == z:
            runs[-1][1].append(f)
        else:
            runs.append([z, [f]])
    ext = [(z, fr[int(np.argmax(n[fr]))] if z == "T" else fr[int(np.argmin(n[fr]))]) for z, fr in runs]
    moves = []                     # (kind, onset, arrival, from_ext, to_ext)
    for (z0, e0), (z1, e1) in zip(ext, ext[1:]):
        s = e0
        if z0 == "B":
            while s < e1 and n[s + 1] <= n[e0] + SETTLE:
                s += 1
        else:
            while s < e1 and n[s + 1] >= n[e0] - SETTLE:
                s += 1
        e = e1
        if z1 == "T":
            while e > s and n[e - 1] >= n[e1] - SETTLE:
                e -= 1
        else:
            while e > s and n[e - 1] <= n[e1] + SETTLE:
                e -= 1
        moves.append(("con" if z0 == "B" else "ecc", s, e, e0, e1))
    reps, used = [], set()
    for i, (kind, s, e, e0, e1) in enumerate(moves):
        if kind != "con":
            continue
        j = i - 1 if start == "top" else i + 1
        ecc = None
        if 0 <= j < len(moves) and moves[j][0] == "ecc":
            ecc = (moves[j][1], moves[j][2])
            used.add(j)
        reps.append(Rep(0, (s, e), ecc, top=e1, bottom=e0))
    for i, (kind, s, e, e0, e1) in enumerate(moves):
        if kind == "ecc" and i not in used:
            reps.append(Rep(0, None, (s, e), top=e0, bottom=e1))
    reps.sort(key=lambda r: r.span[0])
    k = 0
    for r in reps:
        if not r.partial:
            k += 1
            r.index = k
    return reps


# ---------- the analysis ----------

class Analyzer:
    def __init__(self, track: PoseTrack, spec: Spec):
        self.t, self.spec = track, spec
        self.win = max(3, int(round(track.fps / 8)) | 1)

    def coverage(self) -> float:
        """Share of frames where a pose was found and every landmark the spec needs is visible on at least one
        side. Reported before any angle; below COVERAGE_MIN the set is not analysed."""
        ok = self.t.present.copy()
        for name in self.spec.landmarks:
            v = self.t.visibility(name) if name == "nose" else np.maximum(self.t.visibility("l_" + name),
                                                                          self.t.visibility("r_" + name))
            ok &= v >= VIS_MIN
        return float(ok.mean()) if self.t.n else 0.0

    def best_side(self) -> str:
        score = {s: float(np.mean([self.t.visibility(f"{s}_{n}").mean() for n in self.spec.landmarks
                                   if n != "nose"])) for s in ("l", "r")}
        return max(score, key=lambda s: score[s])

    def pt(self, name: str, side: str) -> np.ndarray:
        full = name if name == "nose" else f"{side}_{name}"
        raw = self.t.point(full)
        ok = self.t.present & (self.t.visibility(full) >= VIS_MIN)
        if ok.sum() < 2:   # a landmark never seen well: keep MediaPipe's estimate rather than nothing
            ok = self.t.present
        return np.stack([_smooth(_fill(raw[:, k], ok), self.win) for k in (0, 1)], axis=1)

    def view(self) -> str:
        """Auto camera view when the person did not say: only a clearly side-on body is called; anything else is
        ``unknown`` and gets the view-free checks only. Shoulder-width ratio and MediaPipe depth both failed to
        separate a three-quarter front from a straight back view on the golden clips, so the app asks instead."""
        sw = np.abs(self.t.point("l_shoulder")[:, 0] - self.t.point("r_shoulder")[:, 0])
        torso = np.linalg.norm(self.t.point("shoulder_mid") - self.t.point("hip_mid"), axis=1)
        return "side" if float(np.nanmedian(sw / (torso + 1e-9))) < 0.25 else "unknown"

    def angles(self, side: str) -> dict[str, np.ndarray]:
        out = {}
        for name, (a, b, c) in _TRIPLES.items():
            out[name] = _angle3(self.pt(a, side), self.pt(b, side), self.pt(c, side))
        for name, (lo, hi) in _VERTICALS.items():
            out[name] = _from_vertical(self.pt(lo, side), self.pt(hi, side))
        return out

    def side_ok(self, side: str, angle: str) -> np.ndarray:
        ok = self.t.present.copy()
        for n in _TRIPLES.get(angle) or _VERTICALS[angle]:
            ok &= self.t.visibility(f"{side}_{n}") >= VIS_MIN
        return ok

    def scale(self, height_cm: Optional[float], plate_px: Optional[float]) -> dict:
        """px per cm: a tapped 45 cm plate wins; else the profile height over the standing silhouette when the
        whole body (head to feet) is in frame; else none, and nothing metric is reported."""
        if plate_px and plate_px > 0:
            return {"px_per_cm": plate_px / PLATE_CM, "source": "plate",
                    "detail": f"plate {plate_px:.0f} px = {PLATE_CM:.0f} cm"}
        if not height_cm or not self.spec.standing:
            return {"px_per_cm": None, "source": None, "detail": "no height or plate"}
        t = self.t
        feet = np.maximum(t.visibility("l_ankle"), t.visibility("r_ankle")) >= VIS_MIN
        head = t.visibility("nose") >= VIS_MIN
        hands_low = t.point("wrist_mid")[:, 1] > t.point("nose")[:, 1]
        uncut = (t.mask_top > 2) & (t.mask_bottom < t.height - 3)
        ok = t.present & feet & head & hands_low & uncut & np.isfinite(t.mask_top)
        if ok.sum() < 3:
            return {"px_per_cm": None, "source": None, "detail": "whole body not in frame while standing"}
        tall = float(np.percentile((t.mask_bottom - t.mask_top)[ok], 90))   # standing frames are the tallest
        return {"px_per_cm": tall / height_cm, "source": "height",
                "detail": f"standing silhouette {tall:.0f} px = {height_cm:.0f} cm"}

    def run(self, load_kg: Optional[float] = None, bodyweight_kg: Optional[float] = None,
            height_cm: Optional[float] = None, plate_px: Optional[float] = None,
            view: Optional[str] = None, coverage_min: float = COVERAGE_MIN) -> SetResult:
        """``coverage_min`` lowers the coverage floor for footage that is known to be degraded (a re-encoded clip with
        a skeleton burned in). It is echoed in the payload; the per-rep trust gate still applies."""
        spec, t = self.spec, self.t
        cov = self.coverage()
        base = {"research": RESEARCH, "exercise": spec.summary(), "coverage": round(cov, 3),
                "frames": t.n, "fps": round(t.fps, 3)}
        if coverage_min != COVERAGE_MIN:
            base["coverage_min"] = coverage_min
        if cov < coverage_min:
            base.update(status="abstained",
                        reason=f"the body was tracked in {cov:.0%} of frames; analysis needs {coverage_min:.0%}")
            return SetResult(base)
        side = self.best_side()
        view = view if view in VIEWS else self.view()
        sc = self.scale(height_cm, plate_px)
        ppc = sc["px_per_cm"]
        imp = self.pt(spec.track, side)
        x, y = imp[:, 0], imp[:, 1]
        ang = self.angles(side)
        other = "r" if side == "l" else "l"
        ang_o = self.angles(other)
        reps = segment_reps(-y, spec.start, 0.02 * t.height)
        full = [r for r in reps if not r.partial]
        if not full:
            base.update(status="abstained", reason="no complete rep found", view=view, side=side)
            return SetResult(base)

        # a rep whose tracked landmark was mostly a guess is not scored: it abstains and says why
        name = spec.track if spec.track == "nose" else f"{side}_{spec.track}"
        trusted = t.present & (t.visibility(name) >= VIS_MIN)
        weak = {id(r): float(trusted[r.span[0]:r.span[1] + 1].mean()) for r in full}
        abstained = [{"rep": r.index, "frames": [*r.span], "trusted_pct": round(weak[id(r)] * 100),
                      "reason": f"the tracked {spec.track} was trusted on {weak[id(r)]:.0%} of the rep's frames "
                                f"(needs {TRUST_MIN:.0%})"} for r in full if weak[id(r)] < TRUST_MIN]
        reps = [r for r in reps if id(r) not in weak or weak[id(r)] >= TRUST_MIN]
        full = [r for r in full if weak[id(r)] >= TRUST_MIN]
        base["abstained_reps"] = abstained
        if not full:
            base.update(status="abstained", reason="no rep with the tracked landmark visible", view=view, side=side)
            return SetResult(base)

        # velocity (m/s, up positive) and power from the implement height
        v = acc = None
        if ppc:
            v = _smooth(np.gradient(-y / ppc / 100.0) * t.fps, self.win)
            acc = np.gradient(v) * t.fps
        mass = spec.mass_load * (load_kg or 0.0) + spec.mass_body * (bodyweight_kg or 0.0)
        mass = mass if mass > 0 else None
        p = mass * (G + acc) * v if (mass and v is not None and acc is not None) else None

        def at(arr, f):
            return float(np.median(arr[max(0, f - 1):f + 2]))

        wrist, elbow = self.pt("wrist", side), self.pt("elbow", side)
        sign = 1.0 if side == "r" else -1.0       # best side is the one `ang` describes; the signed gap is right minus left
        for r in full:
            m = r.metrics
            s0, s1 = r.span
            c0, c1 = r.con
            for name, arr in ang.items():
                m[f"top.{name}"] = at(arr, r.top)
                m[f"bottom.{name}"] = at(arr, r.bottom)
                m[f"min.{name}"] = float(arr[s0:s1 + 1].min())
                m[f"max.{name}"] = float(arr[s0:s1 + 1].max())
                for ph, f in (("top", r.top), ("bottom", r.bottom)):
                    both = self.side_ok(side, name)[f] and self.side_ok(other, name)[f]
                    m[f"lr.{ph}.{name}"] = abs(at(arr, f) - at(ang_o[name], f)) if both else None
            m["con_s"] = (c1 - c0) / t.fps
            m["ecc_s"] = (r.ecc[1] - r.ecc[0]) / t.fps if r.ecc else None
            m["rom_px"] = float(y[r.bottom] - y[r.top])
            m["rom_cm"] = m["rom_px"] / ppc if ppc else None
            m["drift_cm"] = float(np.ptp(x[s0:s1 + 1])) / ppc if ppc else None
            m["offset_cm"] = abs(float(wrist[r.bottom, 0] - elbow[r.bottom, 0])) / ppc if ppc else None
            m["lockout_r_minus_l"] = float(sign * (at(ang["elbow"], r.top) - at(ang_o["elbow"], r.top)))
            m["mcv_ms"] = float(v[c0:c1 + 1].mean()) if v is not None else None
            m["peak_v_ms"] = float(v[c0:c1 + 1].max()) if v is not None else None
            m["mean_power_w"] = float(p[c0:c1 + 1].mean()) if p is not None else None
            m["peak_power_w"] = float(p[c0:c1 + 1].max()) if p is not None else None

        variant = min(spec.variants, key=lambda var: _variant_distance(var, full))

        # ghost: the variant's keyframes, interpolated by how far down the lifter is, compared on view-valid angles
        h = -y
        lo, hi = np.percentile(h, 5), np.percentile(h, 95)
        prog = np.clip((hi - h) / max(hi - lo, 1e-6), 0, 1)          # 0 at the top, 1 at the bottom
        kt, kb = variant.ghost["top"], variant.ghost["bottom"]
        ghost_ang = {k: kt.get(k, ANGLE_DEFAULTS[k]) + (kb.get(k, ANGLE_DEFAULTS[k]) - kt.get(k, ANGLE_DEFAULTS[k]))
                     * prog for k in ANGLE_DEFAULTS}
        compared = [k for k in ANGLE_DEFAULTS if (k in kt or k in kb)
                    and (view in ("side", "oblique") or k not in SAGITTAL)]
        for r in full:
            s0, s1 = r.span
            devs = [float(np.abs(ang[k][s0:s1 + 1] - ghost_ang[k][s0:s1 + 1]).mean()) for k in compared]
            r.metrics["ghost_dev"] = float(np.mean(devs)) if devs else None

        mcvs = [r.metrics["mcv_ms"] for r in full if r.metrics["mcv_ms"] is not None]
        vl = (max(mcvs) - mcvs[-1]) / max(mcvs) * 100 if len(mcvs) >= 2 and max(mcvs) > 0 else None
        set_metrics = {"velocity_loss_pct": vl}

        checks = [c for c in spec.checks if (view in c.views or set(c.views) == set(VIEWS))
                  and (not c.variants or variant.id in c.variants)]
        check_rows = [_judge(c, full, set_metrics) for c in checks]
        for r in full:
            pen = sum(_penalty(c.weight, r.checks.get(c.id)) for c in checks)
            r.score = int(max(0, round(100 - pen)))
        set_pen = sum(_penalty(row["weight"], row["status"]) for row in check_rows if row["level"] == "set")
        score = int(max(0, round(float(np.mean([r.score for r in full])) - set_pen)))

        ranked = sorted((row for row in check_rows if row["status"] in ("red", "yellow")),
                        key=lambda row: (row["status"] == "red", len(row["reps"]), row["weight"]), reverse=True)
        cues = [{"check": row["id"], "status": row["status"], "value": row["value"], "text": row["cue"],
                 "reps": [rp for rp, _, _ in row["reps"]]} for row in ranked[:3]]
        good = [row["good"] for row in check_rows if row["status"] == "green" and row["good"]][:3]

        rep_rows = []
        for r in reps:
            row = {"rep": r.index, "partial": r.partial, "concentric": list(r.con) if r.con else None,
                   "eccentric": list(r.ecc) if r.ecc else None, "top_frame": r.top, "bottom_frame": r.bottom}
            if not r.partial:
                row.update({k: _round(val) for k, val in r.metrics.items() if k.split(".")[0] not in ("min", "max")})
                row["checks"] = dict(r.checks)
                row["score"] = r.score
            rep_rows.append(row)
        powers = [r.metrics["mean_power_w"] for r in full if r.metrics["mean_power_w"] is not None]
        payload = dict(base, status="ok", view=view, side=side, scale=_round_dict(sc),
                       variant={"id": variant.id, "name": variant.name, "source": variant.source},
                       score=score, cues=cues, good=good, checks=check_rows, reps=rep_rows,
                       set={"rep_count": len(full), "partial_reps": len(reps) - len(full),
                            "best_mcv_ms": _round(max(mcvs)) if mcvs else None,
                            "velocity_loss_pct": _round(vl),
                            "mean_power_w": _round(float(np.mean(powers))) if powers else None,
                            "system_mass_kg": _round(mass),
                            "mean_rom_cm": _round(float(np.mean([r.metrics["rom_cm"] for r in full])))
                            if ppc else None},
                       limits=_limits(view, sc, mass))
        series = {"x": x, "y": y, "v": v, "p": p, "angles": ang, "ghost": ghost_ang,
                  "lengths": limb_lengths(self, side), "side": side}
        for name in ("shoulder", "elbow", "wrist", "hip", "knee", "ankle"):
            series[f"pt.{name}"] = self.pt(name, side)
        return SetResult(payload, series, reps)


def _variant_distance(var, full: list[Rep]) -> float:
    """0 when the median of the variant's detect metric over the reps is inside its range, else how far out."""
    vals = [r.metrics.get(var.metric) for r in full if r.metrics.get(var.metric) is not None]
    if not vals:
        return float("inf")
    val = float(np.median(vals))
    lo, hi = var.range
    return 0.0 if lo <= val <= hi else min(abs(val - lo), abs(val - hi))


def _penalty(weight: float, status: Optional[str]) -> float:
    return weight if status == "red" else weight / 2 if status == "yellow" else 0.0


def _judge(c: Check, full: list[Rep], set_metrics: dict) -> dict:
    """One check over the set: per-rep statuses (stored on each rep), the worst status, and the value the cue
    cites (the median of the failing reps, else of all reps)."""
    if c.metric in set_metrics:
        val = set_metrics[c.metric]
        why = "set" if val is not None else "no scale" if c.metric in UNIT_METRICS else "fewer than 2 reps"
        return _check_row(c, c.status(val), val, [], why)
    vals, bad = [], []
    for r in full:
        val = r.metrics.get(c.metric)
        st = c.status(val)
        r.checks[c.id] = st
        if st is not None:
            vals.append(val)
            if st != "green":
                bad.append((r.index, st, _round(val)))
    if not vals:
        why = "no scale" if c.metric in UNIT_METRICS else "not measurable in this view"
        return _check_row(c, None, None, [], why)
    worst = "red" if any(s == "red" for _, s, _ in bad) else "yellow" if bad else "green"
    shown = float(np.median([val for _, _, val in bad])) if bad else float(np.median(vals))
    return _check_row(c, worst, shown, bad, "rep")


def _round(v, nd=3):
    if v is None:
        return None
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    return round(float(v), nd)


def _round_dict(d: dict) -> dict:
    return {k: _round(v) if isinstance(v, float) else v for k, v in d.items()}


def _check_row(c: Check, status, value, bad, level) -> dict:
    return {"id": c.id, "metric": c.metric, "status": status, "value": _round(value), "weight": c.weight,
            "level": level, "reps": bad, "green": list(c.green), "yellow": list(c.yellow),
            "cue": c.cue.format(value=value) if value is not None else "",
            "good": c.good.format(value=value) if (value is not None and c.good) else ""}


def _limits(view: str, sc: dict, mass) -> list[str]:
    out = []
    if view == "unknown":
        out.append("camera angle not set: only checks that hold from any angle were run")
    if view in ("front", "back"):
        out.append("front/back camera: depth, lean and bar-path checks need a side view")
    if view == "oblique":
        out.append("three-quarter camera: angles are foreshortened; a side camera is more exact")
    if not sc["px_per_cm"]:
        out.append("no scale: cm, m/s and W are not reported (set your height in Settings and film head to feet)")
    if mass is None:
        out.append("no load entered: power (W) is not reported")
    return out


def analyze(track: PoseTrack, spec: Spec, **kw) -> SetResult:
    return Analyzer(track, spec).run(**kw)


def fuse(views: list[dict]) -> dict:
    """Two (or more) camera views of one set -> one score (coverage-weighted) and at most 3 cues (worst first,
    one per check). Abstained views are listed but carry no weight."""
    ok = [p for p in views if p.get("status") == "ok"]
    listed = [{"view": p.get("view"), "status": p.get("status"), "score": p.get("score"),
               "coverage": p.get("coverage")} for p in views]
    if not ok:
        return {"status": "abstained", "views": listed}
    w = np.array([p["coverage"] for p in ok])
    score = int(round(float((np.array([p["score"] for p in ok]) * w).sum() / w.sum())))
    seen, cues = set(), []
    for c in sorted((c for p in ok for c in p["cues"]), key=lambda c: (c["status"] == "red", len(c["reps"])),
                    reverse=True):
        if c["check"] not in seen:
            seen.add(c["check"])
            cues.append(c)
    return {"status": "ok", "score": score, "cues": cues[:3], "views": listed}
