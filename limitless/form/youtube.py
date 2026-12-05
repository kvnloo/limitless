"""A coaching video from YouTube -> a reference ghost and the coach's cue words, kept privately.

The video is fetched with yt-dlp into the store's 0700 folder, analysed, and deleted; only the extracted numbers
(the coach's top/bottom angles per rep and the caption lines that use the exercise's cue words) are kept.
Nothing is re-uploaded. A YouTube *upload* of the person's own overlay is not here at all: that is an unlisted
draft the person makes themselves, only with Kevin's yes.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

MAX_S = 180           # analyse at most the first three minutes
GHOST_ANGLES = ("knee", "hip", "trunk", "shoulder", "elbow")
_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def video_id(url: str) -> Optional[str]:
    """The 11-character id of a youtube.com / youtu.be / shorts link, else None (nothing else is fetched)."""
    try:
        u = urlparse(url.strip())
    except ValueError:
        return None
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    vid = None
    if host == "youtu.be":
        vid = u.path.lstrip("/").split("/")[0]
    elif host in ("youtube.com", "music.youtube.com"):
        if u.path == "/watch":
            vid = (parse_qs(u.query).get("v") or [None])[0]
        elif u.path.startswith(("/shorts/", "/embed/", "/live/")):
            vid = u.path.split("/")[2]
    return vid if vid and _ID.match(vid) else None


def fetch(vid: str, folder: Path, ytdlp: str = "yt-dlp") -> tuple[Path, Optional[Path], str]:
    """Download (video <=720p, first MAX_S seconds, English auto captions) into ``folder``; returns
    (video, captions or None, title)."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    out = folder / "ref.%(ext)s"
    cmd = [ytdlp, "--no-playlist", "--no-progress", "-f", "bv*[height<=720][ext=mp4]+ba/b[height<=720]/b",
           "--download-sections", f"*0-{MAX_S}", "--write-auto-subs", "--write-subs", "--sub-langs", "en.*,en",
           "--sub-format", "vtt", "--merge-output-format", "mp4", "--print", "after_move:title", "-o", str(out),
           f"https://www.youtube.com/watch?v={vid}"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip().splitlines()[-1] if (p.stderr or p.stdout) else "yt-dlp")
    videos = sorted(folder.glob("ref*.mp4")) or sorted(f for f in folder.glob("ref.*") if f.suffix != ".vtt")
    subs = sorted(folder.glob("ref*.vtt"))
    if not videos:
        raise RuntimeError("yt-dlp wrote no video")
    return videos[0], (subs[0] if subs else None), p.stdout.strip().splitlines()[-1] if p.stdout.strip() else vid


def caption_lines(vtt: str) -> list[str]:
    """Plain caption lines from a WebVTT file, in order, consecutive repeats (rolling auto captions) dropped."""
    out = []
    for ln in vtt.splitlines():
        ln = re.sub(r"<[^>]+>", "", ln).strip()
        if not ln or "-->" in ln or ln.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")) or ln.isdigit():
            continue
        if not out or out[-1] != ln:
            out.append(ln)
    return out


def cue_lines(lines: list[str], words: tuple[str, ...], limit: int = 8, context: int = 1) -> list[dict]:
    """Passages around caption lines that use one of the exercise's cue words, at most ``limit``.

    Auto captions cut speech into five-to-eight-word chunks, so a lone chunk ("elbows and shove your knees") is not a
    quote. Each hit takes ``context`` lines either side; a hit already inside the previous passage joins it.
    """
    def hits(text: str) -> list[str]:
        return [w for w in words if re.search(rf"\b{re.escape(w.lower())}\b", text.lower())]

    out, seen, end = [], set(), 0
    for i, ln in enumerate(lines):
        if i < end or not hits(ln):
            continue
        lo, end = max(i - context, end), min(i + context + 1, len(lines))
        text = " ".join(lines[lo:end])
        if text.lower() not in seen:
            seen.add(text.lower())
            out.append({"words": hits(text), "line": text})
            if len(out) >= limit:
                break
    return out


def reference_ghost(payload: dict) -> Optional[dict]:
    """The coach's own top/bottom angles (median over complete reps) as ghost keyframes; None without reps."""
    reps = [r for r in payload.get("reps", []) if not r.get("partial")]
    if payload.get("status") != "ok" or not reps:
        return None
    ghost = {}
    for phase in ("top", "bottom"):
        kf = {}
        for a in GHOST_ANGLES:
            vals = sorted(r[f"{phase}.{a}"] for r in reps if r.get(f"{phase}.{a}") is not None)
            if vals:
                kf[a] = round(vals[len(vals) // 2], 1)
        ghost[phase] = kf
    return ghost


def import_reference(url: str, spec, folder: Path) -> dict:
    """Fetch, analyse and delete. Returns the stored result (no video, no frames, no keypoints)."""
    from . import analysis, pose
    vid = video_id(url)
    if vid is None:
        raise ValueError("not a YouTube video link")
    try:
        video, subs, title = fetch(vid, folder)
        track = pose.track_for(video, folder / "cache")   # inside the folder, so the keypoints go with it
        payload = analysis.analyze(track, spec).payload
        lines = caption_lines(subs.read_text(errors="replace")) if subs else []
        return {"video_id": vid, "title": title, "exercise_id": spec.id, "status": payload.get("status"),
                "reason": payload.get("reason"), "coverage": payload.get("coverage"),
                "rep_count": (payload.get("set") or {}).get("rep_count"),
                "variant": (payload.get("variant") or {}).get("id"), "ghost": reference_ghost(payload),
                "cues": cue_lines(lines, spec.cue_words), "captions": bool(lines)}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
