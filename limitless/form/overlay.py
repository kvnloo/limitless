"""Overlay MP4: the lifter with green/yellow/red limb lines and the implement path, the ghost beside them, and a
live panel (rep, angle, m/s, W, velocity loss). Written as raw frames into FFmpeg -> H.264 yuv420p + faststart.

Line colour per segment follows the rep's check status for the angle that segment drives; between reps lines
are neutral. The ghost is drawn in its own panel at the lifter's scale (ghost.pose with their limb lengths).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from . import ghost as gh
from .analysis import RESEARCH, SetResult
from .pose import read_frames

COLORS = {"green": (80, 200, 60), "yellow": (0, 210, 240), "red": (40, 40, 230), None: (230, 230, 230)}
BONES = (("shoulder", "elbow"), ("elbow", "wrist"), ("shoulder", "hip"), ("hip", "knee"), ("knee", "ankle"))
# which angle a bone shows: its check status colours it
BONE_ANGLE = {("shoulder", "elbow"): "elbow", ("elbow", "wrist"): "elbow", ("shoulder", "hip"): "trunk",
              ("hip", "knee"): "hip", ("knee", "ankle"): "knee"}


def _status_by_angle(res: SetResult) -> dict[int, dict[str, str]]:
    """rep index -> {angle name: worst status of that rep's checks on that angle}."""
    order = {"green": 0, "yellow": 1, "red": 2}
    metric_of = {c["id"]: c["metric"] for c in res.payload["checks"]}
    out = {}
    for r in res.reps:
        if r.partial:
            continue
        d = {}
        for cid, st in r.checks.items():
            if st is None:
                continue
            ang = metric_of[cid].split(".")[-1]
            if order[st] > order.get(d.get(ang), -1):
                d[ang] = st
        out[r.index] = d
    return out


def render(video: Path, res: SetResult, out: Path, ffmpeg: str = "ffmpeg") -> Path:
    import cv2

    p, s = res.payload, res.series
    tr_w, tr_h, fps = None, None, p["fps"]
    rep_at = {}
    for r in res.reps:
        s0, s1 = r.span
        for f in range(s0, s1 + 1):
            rep_at[f] = r
    status = _status_by_angle(res)
    side = s["side"]
    lengths = s["lengths"]
    trail = []
    proc = None
    vl = p["set"].get("velocity_loss_pct")
    try:
        for i, frame in read_frames(video):
            h, w = frame.shape[:2]
            if proc is None:
                tr_w, tr_h = w, h
                panel = int(round(h * 0.62 / 2)) * 2
                ow = (w + panel) // 2 * 2
                proc = subprocess.Popen([ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
                                         "-s", f"{ow}x{h}", "-r", f"{fps}", "-i", "-", "-c:v", "libx264",
                                         "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                                         "-movflags", "+faststart", str(out)], stdin=subprocess.PIPE)
            r = rep_at.get(i)
            st = status.get(r.index, {}) if (r and not r.partial) else {}
            lw = max(2, h // 220)
            pts = {}
            for name in ("shoulder", "elbow", "wrist", "hip", "knee", "ankle"):
                arr = res.series.get(f"pt.{name}")
                if arr is None:
                    continue
                pts[name] = arr[i]
            for a, b in BONES:
                if a in pts and b in pts and np.isfinite(pts[a]).all() and np.isfinite(pts[b]).all():
                    cv2.line(frame, tuple(int(v) for v in pts[a]), tuple(int(v) for v in pts[b]),
                             COLORS[st.get(BONE_ANGLE[(a, b)], "green" if st else None)], lw, cv2.LINE_AA)
            for q in pts.values():
                if np.isfinite(q).all():
                    cv2.circle(frame, (int(q[0]), int(q[1])), lw + 2, (255, 255, 255), -1, cv2.LINE_AA)
            # implement path for the current rep
            if r is None or i == r.span[0]:
                trail = []
            trail.append((int(s["x"][i]), int(s["y"][i])))
            if len(trail) > 1:
                cv2.polylines(frame, [np.array(trail, np.int32)], False, (255, 200, 0), lw, cv2.LINE_AA)
            cv2.circle(frame, trail[-1], lw * 3, (255, 200, 0), -1, cv2.LINE_AA)

            # side panel: ghost + numbers
            pan = np.full((h, ow - w, 3), 24, np.uint8)
            pw = ow - w
            ang = gh.frame_angles(s["ghost"], i)
            j = gh.pose(ang, lengths, (0.0, 0.0), 1)
            xs = [v[0] for v in j.values()]
            ys = [v[1] for v in j.values()]
            tall = max(lengths["shin"] + lengths["thigh"] + lengths["torso"] + lengths["head"]
                       + lengths["upper_arm"] + lengths["forearm"], 1.0)
            k = (h * 0.5) / tall
            cx = pw / 2 - k * (min(xs) + max(xs)) / 2
            base_y = h * 0.62
            gp = {n: (int(cx + k * v[0]), int(base_y + k * v[1])) for n, v in j.items()}
            for a, b in BONES:   # arms drawn in a second tone so an overhead arm stays visible against the torso
                arm = a in ("elbow", "wrist") or b in ("elbow", "wrist")
                cv2.line(pan, gp[a], gp[b], (240, 190, 120) if arm else (200, 200, 200), lw + 1, cv2.LINE_AA)
            cv2.circle(pan, gp["head"], int(k * lengths["head"] * 0.45), (200, 200, 200), lw, cv2.LINE_AA)
            fs = h / 900
            th = max(1, int(round(fs * 2)))
            y0 = int(h * 0.05)
            lines = [(f"GHOST: {p['variant']['name']}", (200, 200, 200))]
            if r is not None and not r.partial:
                lines.append((f"REP {r.index}  score {r.score}", (255, 255, 255)))
            else:
                lines.append(("between reps", (160, 160, 160)))
            main_angle = "knee" if res.payload["exercise"]["family"] in ("squat", "lunge") else "elbow"
            lines.append((f"{main_angle} {s['angles'][main_angle][i]:.0f} deg", (255, 255, 255)))
            m = r.metrics if (r is not None and not r.partial) else {}
            if s["v"] is not None:
                lines.append((f"now {s['v'][i]:+.2f} m/s", (255, 255, 255)))
            if m.get("mcv_ms") is not None:
                lines.append((f"rep up {m['mcv_ms']:.2f} m/s", (255, 255, 255)))
            if m.get("mean_power_w") is not None:
                lines.append((f"rep power {m['mean_power_w']:.0f} W", (255, 255, 255)))
            if m.get("rom_cm") is not None:
                lines.append((f"bar travel {m['rom_cm']:.0f} cm", (255, 255, 255)))
            if vl is not None:
                lines.append((f"vel. loss {vl:.0f}%", (255, 255, 255)))
            for n, (txt, col) in enumerate(lines):
                cv2.putText(pan, txt, (int(pw * 0.06), y0 + int(n * 44 * fs)), cv2.FONT_HERSHEY_SIMPLEX, fs * 0.9,
                            col, th, cv2.LINE_AA)
            cv2.putText(pan, "RESEARCH - not medical advice", (int(pw * 0.06), int(h * 0.96)),
                        cv2.FONT_HERSHEY_SIMPLEX, fs * 0.6, (150, 150, 150), max(1, th - 1), cv2.LINE_AA)
            proc.stdin.write(np.hstack([frame, pan]).tobytes())
    finally:
        if proc is not None:
            proc.stdin.close()
            if proc.wait() != 0:
                raise RuntimeError(f"ffmpeg failed writing {out}")
    if proc is None:
        raise RuntimeError(f"no frames decoded from {video}")
    return out


def probe(path: Path, ffprobe: str = "ffprobe") -> dict:
    """Decode every frame (ffprobe -count_frames) and return codec, size, pix_fmt and the decoded frame count."""
    out = subprocess.run([ffprobe, "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                          "stream=codec_name,width,height,pix_fmt,nb_read_frames", "-of", "default=nw=1", str(path)],
                         capture_output=True, text=True, check=True).stdout
    d = dict(line.split("=", 1) for line in out.strip().splitlines() if "=" in line)
    return {"codec": d.get("codec_name"), "width": int(d.get("width", 0)), "height": int(d.get("height", 0)),
            "pix_fmt": d.get("pix_fmt"), "frames": int(d.get("nb_read_frames", 0))}


__all__ = ["render", "probe", "RESEARCH"]
