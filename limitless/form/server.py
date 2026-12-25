"""The Form backend: FastAPI over the store, the exercise library and the analysis pipeline.

Run on the Studio, bound to its tailnet address only:
    LIMITLESS_FORM_TOKEN=... python -m limitless.form.server --host 100.x.y.z --port 8787
Every request needs ``Authorization: Bearer $LIMITLESS_FORM_TOKEN`` when the token is set. Videos, keypoints and
analyses stay in the store folder (0700). Analyses and YouTube imports run one at a time on a worker thread;
clients poll the set or ref. The flow card reads GET /workouts and GET /sets/{id}/analysis.
"""
from __future__ import annotations

import argparse
import os
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import export, history, library, youtube
from .store import Store, home

TOKEN_ENV = "LIMITLESS_FORM_TOKEN"
CORS_ENV = "LIMITLESS_FORM_CORS"          # comma-separated origins, for the web build only
MEDIA = ("/overlay.mp4", "/report.pdf")
MAX_UPLOAD = 500 * 1024 * 1024
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")


class ProfileIn(BaseModel):
    height_cm: Optional[float] = Field(None, gt=100, lt=250)
    bodyweight_kg: Optional[float] = Field(None, gt=25, lt=300)


class WorkoutIn(BaseModel):
    title: str = Field("Workout", max_length=80)
    started_at: Optional[str] = None


class FinishIn(BaseModel):
    ended_at: Optional[str] = None
    notes: Optional[str] = Field(None, max_length=2000)


class SetIn(BaseModel):
    exercise_id: str
    load_kg: Optional[float] = Field(None, ge=0, lt=600)
    reps: Optional[int] = Field(None, ge=0, lt=200)
    rpe: Optional[float] = Field(None, ge=1, le=10)
    rest_s: Optional[int] = Field(None, ge=0, lt=3600)
    view: Optional[str] = None


class SetPatch(BaseModel):
    load_kg: Optional[float] = Field(None, ge=0, lt=600)
    reps: Optional[int] = Field(None, ge=0, lt=200)
    rpe: Optional[float] = Field(None, ge=1, le=10)
    rest_s: Optional[int] = Field(None, ge=0, lt=3600)
    view: Optional[str] = None
    plate_px: Optional[float] = Field(None, gt=0, lt=4000)


class RefIn(BaseModel):
    url: str = Field(..., max_length=300)
    exercise_id: str


def create_app(store: Optional[Store] = None, token: Optional[str] = None, analyse_inline: bool = False) -> FastAPI:
    st = store or Store(home())
    token = token if token is not None else os.environ.get(TOKEN_ENV)
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="form-job")
    lock = threading.Lock()

    def auth(request: Request, authorization: Optional[str] = Header(None)):
        if not token:
            return
        if authorization and secrets.compare_digest(authorization, f"Bearer {token}"):
            return
        # A <video> or PDF viewer cannot send a header, so the two media files also take ?token=.
        q = request.query_params.get("token")
        if q and request.method == "GET" and request.url.path.endswith(MEDIA) \
                and secrets.compare_digest(q, token):
            return
        raise HTTPException(401, "bad or missing token")

    app = FastAPI(title="Limitless Form", version="0.1.0", dependencies=[Depends(auth)])
    origins = [o for o in os.environ.get(CORS_ENV, "").split(",") if o.strip()]
    if origins:   # only the web build needs this; the phone app is not a browser
        app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in origins],
                           allow_methods=["*"], allow_headers=["Authorization", "Content-Type"])

    def submit(fn, *a):
        if analyse_inline:
            fn(*a)
        else:
            pool.submit(fn, *a)

    def spec_or_404(eid: str):
        s = library.get(eid)
        if s is None:
            raise HTTPException(404, f"no exercise {eid}")
        return s

    def set_or_404(sid: str) -> dict:
        s = st.set(sid)
        if s is None:
            raise HTTPException(404, "no such set")
        return s

    def run_analysis(sid: str):
        from . import analysis, overlay, pose, report
        with lock:
            s = st.set(sid)
            video = st.set_video(sid)
            if s is None or video is None:
                return
            st.update_set(sid, status="analysing")
            try:
                spec = library.get(s["exercise_id"])
                prof = st.profile()
                track = pose.track_for(video, st.root / "cache")
                res = analysis.analyze(track, spec, load_kg=s["load_kg"], bodyweight_kg=prof["bodyweight_kg"],
                                       height_cm=prof["height_cm"], plate_px=s["plate_px"], view=s["view"])
                if res.payload.get("status") == "ok":
                    overlay.render(video, res, st.overlay_path(sid))
                report.write(res.payload, st.report_path(sid), spec.name)
                st.save_analysis(sid, res.payload)
            except Exception as e:  # the job must record its failure, not die silently on the worker
                st.update_set(sid, status="failed", error=f"{type(e).__name__}: {e}"[:300])

    def run_ref(rid: str):
        r = st.ref(rid)
        spec = library.get(r["exercise_id"])
        st.update_ref(rid, "fetching")
        try:
            with lock:
                res = youtube.import_reference(r["url"], spec, st.root / "refs" / rid)
            st.update_ref(rid, "done", result=res, title=res.get("title"))
        except Exception as e:
            st.update_ref(rid, "failed", error=f"{type(e).__name__}: {e}"[:300])

    @app.get("/health")
    def health():
        return {"ok": True, "exercises": len(library.load_all())}

    @app.get("/exercises")
    def exercises():
        return [s.summary() for s in library.load_all().values()]

    @app.get("/exercises/{eid}")
    def exercise(eid: str):
        return spec_or_404(eid).summary()

    @app.get("/profile")
    def get_profile():
        return st.profile()

    @app.put("/profile")
    def put_profile(p: ProfileIn):
        return st.set_profile(**p.model_dump())

    @app.get("/workouts")
    def workouts(limit: int = 50):
        return st.workouts(min(max(limit, 1), 500))

    @app.post("/workouts", status_code=201)
    def new_workout(w: WorkoutIn):
        return st.start_workout(w.title, w.started_at)

    @app.get("/workouts/{wid}")
    def workout(wid: str):
        w = st.workout(wid)
        if w is None:
            raise HTTPException(404, "no such workout")
        return w

    @app.post("/workouts/{wid}/finish")
    def finish(wid: str, f: FinishIn):
        try:
            w = st.finish_workout(wid, f.ended_at, f.notes)
        except KeyError:
            raise HTTPException(404, "no such workout")
        out = export.export(w)
        if out["written"] or out["why"] == export.ALREADY:
            st.mark_exported(wid)
        return {"workout": st.workout(wid), "limitless": out}

    @app.delete("/workouts/{wid}", status_code=204)
    def delete_workout(wid: str):
        if not st.delete_workout(wid):
            raise HTTPException(404, "no such workout")

    @app.post("/workouts/{wid}/sets", status_code=201)
    def add_set(wid: str, s: SetIn):
        spec_or_404(s.exercise_id)
        if s.view is not None and s.view not in library.VIEWS:
            raise HTTPException(422, f"view must be one of {library.VIEWS}")
        try:
            return st.add_set(wid, s.exercise_id, s.load_kg, s.reps, s.rpe, s.rest_s, s.view)
        except KeyError:
            raise HTTPException(404, "no such workout")

    @app.patch("/sets/{sid}")
    def patch_set(sid: str, p: SetPatch):
        set_or_404(sid)
        kw = p.model_dump(exclude_unset=True)
        if kw.get("view") is not None and kw["view"] not in library.VIEWS:
            raise HTTPException(422, f"view must be one of {library.VIEWS}")
        return st.update_set(sid, **kw)

    @app.get("/sets/{sid}")
    def get_set(sid: str):
        return set_or_404(sid)

    @app.post("/sets/{sid}/video", status_code=202)
    def upload(sid: str, file: UploadFile = File(...)):
        set_or_404(sid)
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in VIDEO_SUFFIXES:
            raise HTTPException(415, f"video must be one of {VIDEO_SUFFIXES}")
        dest = st.video_path(sid, suffix)
        size = 0
        with open(dest, "wb") as f:
            os.fchmod(f.fileno(), 0o600)
            while chunk := file.file.read(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    f.close()
                    dest.unlink(missing_ok=True)
                    raise HTTPException(413, "video over 500 MB")
                f.write(chunk)
        st.attach_video(sid, dest)
        submit(run_analysis, sid)
        return st.set(sid)

    @app.post("/sets/{sid}/analyze", status_code=202)
    def reanalyse(sid: str):
        set_or_404(sid)
        if st.set_video(sid) is None:
            raise HTTPException(409, "the set has no video")
        st.update_set(sid, status="queued")
        submit(run_analysis, sid)
        return st.set(sid)

    @app.get("/sets/{sid}/analysis")
    def get_analysis(sid: str):
        s = set_or_404(sid)
        if s["analysis"] is not None:
            return s["analysis"]
        if s["status"] in ("logged", "failed"):
            raise HTTPException(404, s["error"] or "no video analysed")
        return JSONResponse({"status": s["status"]}, status_code=202)

    @app.get("/sets/{sid}/overlay.mp4")
    def get_overlay(sid: str):
        set_or_404(sid)
        p = st.overlay_path(sid)
        if not p.exists():
            raise HTTPException(404, "no overlay")
        return FileResponse(p, media_type="video/mp4", filename=f"form-{sid}.mp4")

    @app.get("/sets/{sid}/report.pdf")
    def get_report(sid: str):
        set_or_404(sid)
        p = st.report_path(sid)
        if not p.exists():
            raise HTTPException(404, "no report")
        return FileResponse(p, media_type="application/pdf", filename=f"form-{sid}.pdf")

    @app.get("/history")
    def get_history(exercise_id: Optional[str] = None):
        return history.summary(st.all_sets(exercise_id))

    @app.get("/refs")
    def refs():
        return st.refs()

    @app.post("/refs", status_code=202)
    def add_ref(r: RefIn):
        spec_or_404(r.exercise_id)
        if youtube.video_id(r.url) is None:
            raise HTTPException(422, "not a YouTube video link")
        ref = st.add_ref(r.url, r.exercise_id)
        submit(run_ref, ref["id"])
        return st.ref(ref["id"])

    @app.get("/refs/{rid}")
    def ref(rid: str):
        r = st.ref(rid)
        if r is None:
            raise HTTPException(404, "no such reference")
        return r

    @app.get("/limitless/activity")
    def limitless_activity():
        """What Limitless itself reads back: StateReader.activity_rows over its configured rides file."""
        from ..state_reader import StateReader, state_dir
        return StateReader(state_dir()).activity_rows()

    return app


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8787)
    a = ap.parse_args(argv)
    import uvicorn
    uvicorn.run(create_app(), host=a.host, port=a.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
