"""The Form app's own store: one SQLite file plus the set videos, in a 0700 folder on the person's machine.

Nothing here leaves that folder except the finished-workout row export.py appends to Limitless's rides file.
Shape: workout -> set (one exercise, load, reps, RPE, rest, optional video and its analysis) and YouTube
references (a coaching video's extracted ghost and cue words; the video itself is never kept or re-uploaded).
Stdlib only, so the store, the export and the read API run (and are tested) without the vision stack.
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Mapping, Optional

HOME_ENV = "LIMITLESS_FORM_HOME"
SET_STATUSES = ("logged", "queued", "analysing", "done", "abstained", "failed")
REF_STATUSES = ("queued", "fetching", "done", "failed")
SCHEMA = """
create table if not exists workouts (
  id text primary key, title text not null, started_at text not null, ended_at text,
  notes text not null default '', exported_at text);
create table if not exists sets (
  id text primary key, workout_id text not null references workouts(id) on delete cascade,
  exercise_id text not null, position integer not null, load_kg real, reps integer, rpe real, rest_s integer,
  view text, plate_px real, video text, status text not null default 'logged', analysis text, error text,
  created_at text not null);
create table if not exists refs (
  id text primary key, url text not null, exercise_id text, title text, status text not null default 'queued',
  result text, error text, created_at text not null);
create table if not exists profile (key text primary key, value text not null);
"""
PROFILE_KEYS = ("height_cm", "bodyweight_kg")


def home(env: Optional[Mapping[str, str]] = None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get(HOME_ENV) or Path.home() / ".local/share/limitless-form")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        (self.root / "videos").mkdir(mode=0o700, exist_ok=True)
        (self.root / "out").mkdir(mode=0o700, exist_ok=True)
        self.db = self.root / "form.db"
        with self._c() as c:
            c.executescript(SCHEMA)
        os.chmod(self.db, 0o600)

    @contextmanager
    def _c(self) -> Iterator[sqlite3.Connection]:
        """One connection per call: committed on success, rolled back on error, always closed."""
        c = sqlite3.connect(self.db, timeout=10)
        try:
            c.row_factory = sqlite3.Row
            c.execute("pragma foreign_keys = on")
            with c:
                yield c
        finally:
            c.close()

    def _one(self, sql: str, args=()) -> Optional[dict]:
        with self._c() as c:
            r = c.execute(sql, args).fetchone()
            return dict(r) if r else None

    def _all(self, sql: str, args=()) -> list[dict]:
        with self._c() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def _run(self, sql: str, args=()) -> int:
        with self._c() as c:
            return c.execute(sql, args).rowcount

    # ---- profile ----
    def profile(self) -> dict:
        rows = {r["key"]: r["value"] for r in self._all("select key, value from profile")}
        return {k: (float(rows[k]) if k in rows else None) for k in PROFILE_KEYS}

    def set_profile(self, **kw) -> dict:
        for k, v in kw.items():
            if k not in PROFILE_KEYS:
                raise ValueError(f"unknown profile key {k}")
            if v is None:
                self._run("delete from profile where key = ?", (k,))
            else:
                self._run("insert into profile (key, value) values (?, ?) on conflict(key) do update set "
                          "value = excluded.value", (k, str(float(v))))
        return self.profile()

    # ---- workouts ----
    def start_workout(self, title: str, started_at: Optional[str] = None) -> dict:
        wid = _new_id()
        self._run("insert into workouts (id, title, started_at) values (?, ?, ?)",
                  (wid, title.strip() or "Workout", started_at or now_iso()))
        return self.workout(wid)

    def workout(self, wid: str) -> Optional[dict]:
        w = self._one("select * from workouts where id = ?", (wid,))
        if w:
            w["sets"] = [self._set_row(s) for s in
                         self._all("select * from sets where workout_id = ? order by position", (wid,))]
        return w

    def workouts(self, limit: int = 50) -> list[dict]:
        rows = self._all("select * from workouts order by started_at desc limit ?", (limit,))
        return [self.workout(r["id"]) for r in rows]

    def finish_workout(self, wid: str, ended_at: Optional[str] = None, notes: Optional[str] = None) -> dict:
        w = self.workout(wid)
        if w is None:
            raise KeyError(wid)
        if not w["ended_at"]:
            self._run("update workouts set ended_at = ? where id = ?", (ended_at or now_iso(), wid))
        if notes is not None:
            self._run("update workouts set notes = ? where id = ?", (notes, wid))
        return self.workout(wid)

    def mark_exported(self, wid: str) -> None:
        self._run("update workouts set exported_at = ? where id = ?", (now_iso(), wid))

    def delete_workout(self, wid: str) -> bool:
        return self._run("delete from workouts where id = ?", (wid,)) > 0

    # ---- sets ----
    def add_set(self, wid: str, exercise_id: str, load_kg=None, reps=None, rpe=None, rest_s=None,
                view=None) -> dict:
        if self._one("select id from workouts where id = ?", (wid,)) is None:
            raise KeyError(wid)
        pos = (self._one("select max(position) m from sets where workout_id = ?", (wid,))["m"] or 0) + 1
        sid = _new_id()
        self._run("insert into sets (id, workout_id, exercise_id, position, load_kg, reps, rpe, rest_s, view, "
                  "created_at) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                  (sid, wid, exercise_id, pos, load_kg, reps, rpe, rest_s, view, now_iso()))
        return self.set(sid)

    def set(self, sid: str) -> Optional[dict]:
        r = self._one("select * from sets where id = ?", (sid,))
        return self._set_row(r) if r else None

    def _set_row(self, r: dict) -> dict:
        r = dict(r)
        r["analysis"] = json.loads(r["analysis"]) if r.get("analysis") else None
        r["has_video"] = bool(r.pop("video", None))
        return r

    def video_path(self, sid: str, suffix: str = ".mp4") -> Path:
        return self.root / "videos" / f"{sid}{suffix}"

    def attach_video(self, sid: str, path: Path) -> dict:
        self._run("update sets set video = ?, status = 'queued', analysis = null, error = null where id = ?",
                  (str(path), sid))
        return self.set(sid)

    def set_video(self, sid: str) -> Optional[Path]:
        r = self._one("select video from sets where id = ?", (sid,))
        return Path(r["video"]) if r and r["video"] else None

    def overlay_path(self, sid: str) -> Path:
        return self.root / "out" / f"{sid}.mp4"

    def report_path(self, sid: str) -> Path:
        return self.root / "out" / f"{sid}.pdf"

    def update_set(self, sid: str, **kw) -> dict:
        allowed = {"load_kg", "reps", "rpe", "rest_s", "view", "plate_px", "status", "error", "exercise_id"}
        for k, v in kw.items():
            if k not in allowed:
                raise ValueError(f"cannot set {k}")
            if k == "status" and v not in SET_STATUSES:
                raise ValueError(f"status {v}")
            self._run(f"update sets set {k} = ? where id = ?", (v, sid))
        return self.set(sid)

    def save_analysis(self, sid: str, payload: dict) -> dict:
        status = "done" if payload.get("status") == "ok" else "abstained"
        reps = (payload.get("set") or {}).get("rep_count")
        self._run("update sets set analysis = ?, status = ?, error = null, reps = coalesce(reps, ?) where id = ?",
                  (json.dumps(payload), status, reps, sid))
        return self.set(sid)

    def all_sets(self, exercise_id: Optional[str] = None) -> list[dict]:
        q = ("select s.*, w.started_at from sets s join workouts w on w.id = s.workout_id"
             + (" where s.exercise_id = ?" if exercise_id else "") + " order by w.started_at, s.position")
        return [dict(self._set_row(r), started_at=r["started_at"])
                for r in self._all(q, (exercise_id,) if exercise_id else ())]

    # ---- YouTube references ----
    def add_ref(self, url: str, exercise_id: Optional[str]) -> dict:
        rid = _new_id()
        self._run("insert into refs (id, url, exercise_id, created_at) values (?, ?, ?, ?)",
                  (rid, url, exercise_id, now_iso()))
        return self.ref(rid)

    def ref(self, rid: str) -> Optional[dict]:
        r = self._one("select * from refs where id = ?", (rid,))
        if r:
            r["result"] = json.loads(r["result"]) if r["result"] else None
        return r

    def refs(self) -> list[dict]:
        return [self.ref(r["id"]) for r in self._all("select id from refs order by created_at desc")]

    def update_ref(self, rid: str, status: str, result: Optional[dict] = None, error: Optional[str] = None,
                   title: Optional[str] = None) -> dict:
        if status not in REF_STATUSES:
            raise ValueError(status)
        self._run("update refs set status = ?, result = coalesce(?, result), error = ?, "
                  "title = coalesce(?, title) where id = ?",
                  (status, json.dumps(result) if result is not None else None, error, title, rid))
        return self.ref(rid)
