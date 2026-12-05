"""The exercise library: one TOML spec per exercise, parsed and validated at load.

A spec says what to track and how to judge it; the analysis has no per-lift code. Shape (see squat.toml):

    id, name, family, status ("hand" | "golden" | "draft"), equipment, standing
    landmarks   required landmark names (coverage is counted on these)
    implement   {kind, track, rule}; track is a landmark or side-free name ("shoulder", "wrist", "hip")
    motion      {start: "top" | "bottom"}: where a rep starts; the concentric always moves the implement up
    mass        {load, body}: system mass = load * load_kg + body * bodyweight_kg (power)
    variants    {id: {name, detect: {metric, range}, ghost: {top: {angle: deg}, bottom: {...}}, source}}
    checks      [{id, metric, green: [lo, hi], yellow: [lo, hi], weight, views?, variants?, cue, good}]
    cue_words   words a coaching video's captions use for this lift (YouTube import)
    sources     coaching references the bands come from

A ``draft`` spec is generated from a family template (gen_drafts.py) and has no golden clip yet.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent / "exercises"
STATUSES = ("golden", "hand", "draft")
STARTS = ("top", "bottom")
VIEWS = ("front", "back", "side", "oblique")
ANGLES = ("knee", "hip", "elbow", "shoulder", "trunk", "shin", "forearm")
TRACKS = ("shoulder", "wrist", "hip", "elbow", "knee", "ankle", "nose")
SET_METRICS = ("velocity_loss_pct",)
REP_METRICS = ("ecc_s", "con_s", "rom_cm", "drift_cm", "mcv_ms", "ghost_dev", "offset_cm", "lockout_r_minus_l")


class SpecError(ValueError):
    pass


@dataclass(frozen=True)
class Check:
    id: str
    metric: str
    green: tuple[float, float]
    yellow: tuple[float, float]
    weight: float
    cue: str
    good: str
    views: tuple[str, ...] = VIEWS
    variants: tuple[str, ...] = ()
    valid: Optional[tuple[float, float]] = None   # physically possible readings; outside it is a tracking error, never scored

    def status(self, value: Optional[float]) -> Optional[str]:
        if value is None or (self.valid and not self.valid[0] <= value <= self.valid[1]):
            return None
        if self.green[0] <= value <= self.green[1]:
            return "green"
        return "yellow" if self.yellow[0] <= value <= self.yellow[1] else "red"


@dataclass(frozen=True)
class Variant:
    id: str
    name: str
    metric: str
    range: tuple[float, float]
    ghost: dict            # {"top": {angle: deg}, "bottom": {angle: deg}}
    source: str = ""


@dataclass(frozen=True)
class Spec:
    id: str
    name: str
    family: str
    status: str
    equipment: str
    standing: bool
    landmarks: tuple[str, ...]
    implement_kind: str
    track: str
    implement_rule: str
    start: str
    mass_load: float
    mass_body: float
    variants: tuple[Variant, ...]
    checks: tuple[Check, ...]
    cue_words: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    path: str = field(default="", compare=False)

    def variant(self, vid: str) -> Optional[Variant]:
        return next((v for v in self.variants if v.id == vid), None)

    def summary(self) -> dict:
        return {"id": self.id, "name": self.name, "family": self.family, "status": self.status,
                "equipment": self.equipment, "implement": {"kind": self.implement_kind, "track": self.track,
                                                           "rule": self.implement_rule},
                "start": self.start, "variants": [{"id": v.id, "name": v.name} for v in self.variants],
                "checks": [{"id": c.id, "metric": c.metric, "views": list(c.views)} for c in self.checks],
                "sources": list(self.sources)}


def _metric_ok(m: str) -> bool:
    if m in REP_METRICS or m in SET_METRICS:
        return True
    parts = m.split(".")
    if len(parts) == 2 and parts[0] in ("top", "bottom", "min", "max") and parts[1] in ANGLES:
        return True
    return len(parts) == 3 and parts[0] == "lr" and parts[1] in ("top", "bottom") and parts[2] in ANGLES


def _pair(v, where: str) -> tuple[float, float]:
    if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) for x in v) and v[0] <= v[1]):
        raise SpecError(f"{where}: want [lo, hi], got {v!r}")
    return float(v[0]), float(v[1])


def parse(raw: dict, path: str = "") -> Spec:
    """A validated Spec from one TOML document; raises SpecError naming the bad field."""
    def need(key, typ):
        v = raw.get(key)
        if not isinstance(v, typ):
            raise SpecError(f"{path}: {key} missing or not {typ}")
        return v

    sid = need("id", str)
    status = need("status", str)
    if status not in STATUSES:
        raise SpecError(f"{sid}: status {status!r}")
    imp = need("implement", dict)
    track = imp.get("track")
    if track not in TRACKS:
        raise SpecError(f"{sid}: implement.track {track!r}")
    start = need("motion", dict).get("start")
    if start not in STARTS:
        raise SpecError(f"{sid}: motion.start {start!r}")
    mass = need("mass", dict)
    variants = []
    for vid, v in need("variants", dict).items():
        det = v.get("detect", {})
        if not _metric_ok(det.get("metric", "")):
            raise SpecError(f"{sid}.{vid}: detect.metric {det.get('metric')!r}")
        ghost = v.get("ghost", {})
        for phase in ("top", "bottom"):
            kf = ghost.get(phase)
            if not isinstance(kf, dict) or not kf or any(a not in ANGLES for a in kf):
                raise SpecError(f"{sid}.{vid}: ghost.{phase} needs angle keyframes")
        variants.append(Variant(vid, v.get("name", vid), det["metric"], _pair(det.get("range"), f"{sid}.{vid}"),
                                ghost, v.get("source", "")))
    if not variants:
        raise SpecError(f"{sid}: no variants")
    checks = []
    for c in raw.get("checks", []):
        cid = c.get("id", "?")
        if not _metric_ok(c.get("metric", "")):
            raise SpecError(f"{sid}.{cid}: metric {c.get('metric')!r}")
        green, yellow = _pair(c.get("green"), f"{sid}.{cid}.green"), _pair(c.get("yellow"), f"{sid}.{cid}.yellow")
        if not (yellow[0] <= green[0] and green[1] <= yellow[1]):
            raise SpecError(f"{sid}.{cid}: yellow must contain green")
        views = tuple(c.get("views", VIEWS))
        if any(x not in VIEWS for x in views):
            raise SpecError(f"{sid}.{cid}: views {views}")
        cvars = tuple(c.get("variants", ()))
        if any(x not in {v.id for v in variants} for x in cvars):
            raise SpecError(f"{sid}.{cid}: unknown variant in {cvars}")
        if "{value" not in c.get("cue", ""):
            raise SpecError(f"{sid}.{cid}: a cue must cite its number ({{value}})")
        valid = _pair(c["valid"], f"{sid}.{cid}.valid") if "valid" in c else None
        checks.append(Check(cid, c["metric"], green, yellow, float(c.get("weight", 10)), c["cue"],
                            c.get("good", ""), views, cvars, valid))
    return Spec(sid, need("name", str), need("family", str), status, need("equipment", str),
                bool(raw.get("standing", True)), tuple(need("landmarks", list)), imp.get("kind", "bodyweight"),
                track, imp.get("rule", ""), start, float(mass.get("load", 1.0)), float(mass.get("body", 0.0)),
                tuple(variants), tuple(checks), tuple(raw.get("cue_words", ())), tuple(raw.get("sources", ())),
                path)


@lru_cache(maxsize=1)
def load_all(root: Path = ROOT) -> dict[str, Spec]:
    """Every spec under ``root`` (hand-written first, then drafts), keyed by id; ids are unique."""
    out: dict[str, Spec] = {}
    for p in sorted(root.glob("*.toml")) + sorted((root / "draft").glob("*.toml")):
        s = parse(tomllib.loads(p.read_text()), str(p.relative_to(root)))
        if s.id in out:
            raise SpecError(f"duplicate id {s.id}: {p}")
        out[s.id] = s
    return out


def get(sid: str) -> Optional[Spec]:
    return load_all().get(sid)
