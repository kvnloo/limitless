"""A finished workout -> one exercise-session row in Limitless's rides file, so Limitless reads it.

Row shape is the rides file's (state_reader docstring): {"start", "duration_s", "kind", "source"}, with kind
ACTIVITY_STRENGTH. StateReader.activity_rows reads it back (ride_rows does not: a lifting session is not a
ride). Only these four fields leave the Form store: no load, reps, video or analysis. Append-only and
idempotent: a workout whose start is already in the file from this source is not written twice.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Mapping, Optional

from .. import fit_ride, ranked_ledger
from ..state_reader import ACTIVITY_STRENGTH, StateReader, state_dir

SOURCE = "limitless-form"
NOT_FINISHED = "workout not finished"
NO_RIDES_FILE = "no rides file set in Limitless config (rides_file)"
NO_FOLDER = "the rides file's folder does not exist"
ALREADY = "already in Limitless"


def row(workout: dict) -> Optional[dict]:
    """The session row for a finished workout, or None when it has no end or a non-positive length."""
    start, end = workout.get("started_at"), workout.get("ended_at")
    if not start or not end:
        return None
    dur = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    if dur <= 0:
        return None
    return {"start": start, "duration_s": int(round(dur)), "kind": ACTIVITY_STRENGTH, "source": SOURCE}


def export(workout: dict, env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None) -> dict:
    """``{"written": bool, "why": str, "row": dict|None}``. Writes through the package's flocked 0600 append."""
    r = row(workout)
    if r is None:
        return {"written": False, "why": NOT_FINISHED, "row": None}
    path = StateReader(state_dir(env, home)).rides_file(env, home)
    if path is None:
        return {"written": False, "why": NO_RIDES_FILE, "row": r}
    if not path.parent.is_dir():
        return {"written": False, "why": NO_FOLDER, "row": r}
    if fit_ride._instant(r["start"]) in fit_ride.known_instants(path, SOURCE):
        return {"written": False, "why": ALREADY, "row": r}
    ranked_ledger.append(path, [r])
    return {"written": True, "why": "", "row": r}
