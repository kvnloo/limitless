"""Write the ``draft`` specs: every catalogued exercise without a hand-written spec, from its family's template.

A draft copies the template's tracking, variants, bands and cues, with its own id, name, equipment and implement
rule. It is marked ``draft`` until it has a golden clip, and the app says so. Exercises whose concentric moves
the implement *down* (lat pulldown, triceps pushdown, leg curl) are not catalogued: the rep model assumes the
lift goes up. Run: ``python -m limitless.form.gen_drafts`` (rewrites exercises/draft/).
"""
from __future__ import annotations

import tomllib
from pathlib import Path

from .library import ROOT, parse

IMPLEMENT = {
    "barbell": ("barbell", "wrist", "the bar is in the hands, so it rides at the wrist; tap a 45 cm plate for a scale"),
    "dumbbell": ("dumbbell", "wrist", "a dumbbell is in the hand, so it rides at the wrist"),
    "kettlebell": ("kettlebell", "wrist", "the kettlebell is in the hands, so it rides at the wrist"),
    "bodyweight": ("bodyweight", None, "the body is the implement"),
    "machine": ("machine", "wrist", "the handle is in the hands, so it rides at the wrist"),
}
# id, name, template, equipment, track override (None = the template's)
CATALOG = [
    ("front_squat", "Front squat", "back_squat", "barbell", "shoulder"),
    ("goblet_squat", "Goblet squat", "back_squat", "dumbbell", "shoulder"),
    ("box_squat", "Box squat", "back_squat", "barbell", "shoulder"),
    ("air_squat", "Air squat", "back_squat", "bodyweight", "hip"),
    ("sumo_deadlift", "Sumo deadlift", "deadlift", "barbell", None),
    ("trap_bar_deadlift", "Trap-bar deadlift", "deadlift", "barbell", None),
    ("dumbbell_rdl", "Dumbbell Romanian deadlift", "romanian_deadlift", "dumbbell", None),
    ("good_morning", "Good morning", "romanian_deadlift", "barbell", "shoulder"),
    ("kettlebell_deadlift", "Kettlebell deadlift", "deadlift", "kettlebell", None),
    ("push_press", "Push press", "overhead_press", "barbell", None),
    ("dumbbell_shoulder_press", "Dumbbell shoulder press", "overhead_press", "dumbbell", None),
    ("landmine_press", "Landmine press", "overhead_press", "barbell", None),
    ("incline_bench_press", "Incline bench press", "bench_press", "barbell", None),
    ("close_grip_bench_press", "Close-grip bench press", "bench_press", "barbell", None),
    ("dumbbell_bench_press", "Dumbbell bench press", "bench_press", "dumbbell", None),
    ("floor_press", "Floor press", "bench_press", "barbell", None),
    ("pendlay_row", "Pendlay row", "barbell_row", "barbell", None),
    ("dumbbell_row", "One-arm dumbbell row", "barbell_row", "dumbbell", None),
    ("chin_up", "Chin-up", "pull_up", "bodyweight", None),
    ("inverted_row", "Inverted row", "pull_up", "bodyweight", None),
    ("reverse_lunge", "Reverse lunge", "lunge", "bodyweight", None),
    ("walking_lunge", "Walking lunge", "lunge", "bodyweight", None),
    ("split_squat", "Bulgarian split squat", "lunge", "bodyweight", None),
    ("step_up", "Step-up", "lunge", "bodyweight", None),
    ("incline_push_up", "Incline push-up", "push_up", "bodyweight", None),
    ("dip", "Dip", "push_up", "bodyweight", None),
    ("hammer_curl", "Hammer curl", "biceps_curl", "dumbbell", None),
    ("barbell_curl", "Barbell curl", "biceps_curl", "barbell", None),
]


def _v(x) -> str:
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, (int, float)):
        return repr(x)
    if isinstance(x, str):
        return '"' + x.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(x, list):
        return "[" + ", ".join(_v(i) for i in x) + "]"
    if isinstance(x, dict):
        return "{ " + ", ".join(f"{k} = {_v(v)}" for k, v in x.items()) + " }"
    raise TypeError(type(x))


def dumps(raw: dict) -> str:
    """TOML for a spec document (the shapes the library uses only)."""
    out = []
    for k, v in raw.items():
        if k not in ("variants", "checks"):
            out.append(f"{k} = {_v(v)}")
    for vid, var in raw["variants"].items():
        out.append(f"\n[variants.{vid}]")
        for k, v in var.items():
            if k == "ghost":
                for ph, kf in v.items():
                    out.append(f"ghost.{ph} = {_v(kf)}")
            else:
                out.append(f"{k} = {_v(v)}")
    for c in raw.get("checks", []):
        out.append("\n[[checks]]")
        out.extend(f"{k} = {_v(v)}" for k, v in c.items())
    return "\n".join(out) + "\n"


def draft(eid: str, name: str, template: str, equipment: str, track, root: Path = ROOT) -> dict:
    raw = tomllib.loads((root / f"{template}.toml").read_text())
    kind, default_track, rule = IMPLEMENT[equipment]
    raw.update(id=eid, name=name, status="draft", equipment=equipment)
    tracked = track or raw["implement"]["track"]
    if equipment == "bodyweight" and track is None:
        rule = raw["implement"]["rule"]
    elif tracked != default_track:
        rule = f"the load moves with the {tracked}, so the {tracked} line is tracked"
    raw["implement"] = {"kind": kind, "track": tracked, "rule": rule}
    raw["sources"] = list(raw.get("sources", [])) + [f"draft from the {template} template; no golden clip yet"]
    return raw


def main(root: Path = ROOT) -> int:
    out = root / "draft"
    out.mkdir(exist_ok=True)
    for old in out.glob("*.toml"):
        old.unlink()
    for row in CATALOG:
        raw = draft(*row, root=root)
        text = f"# Generated by gen_drafts.py from {row[2]}.toml. Do not edit; write a hand spec instead.\n" + dumps(raw)
        parse(tomllib.loads(text), row[0])      # fail loudly on a bad draft
        (out / f"{row[0]}.toml").write_text(text)
    return len(CATALOG)


if __name__ == "__main__":
    print(main(), "drafts written")
