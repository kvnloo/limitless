"""Video -> PoseTrack: MediaPipe Pose Landmarker Heavy plus its segmentation mask, one pass, cached.

The track is the only thing the analysis reads. It holds pixel coordinates, visibility and the silhouette's
top/bottom rows per frame; never the frames themselves. Tracks of a real person are private: the cache lives
in the 0700 data dir (store.data_dir), never in the repo.
"""
from __future__ import annotations

import hashlib
import os
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_heavy/float16/"
             "latest/pose_landmarker_heavy.task")
MODEL_ENV = "LIMITLESS_FORM_POSE_MODEL"
TRACK_VERSION = 3

# MediaPipe's 33 landmark indices by name; the spec files name landmarks, never numbers.
LANDMARKS = {
    "nose": 0, "l_shoulder": 11, "r_shoulder": 12, "l_elbow": 13, "r_elbow": 14, "l_wrist": 15, "r_wrist": 16,
    "l_hip": 23, "r_hip": 24, "l_knee": 25, "r_knee": 26, "l_ankle": 27, "r_ankle": 28, "l_heel": 29,
    "r_heel": 30, "l_foot": 31, "r_foot": 32,
}


@dataclass(frozen=True)
class PoseTrack:
    fps: float
    width: int
    height: int
    xy: np.ndarray          # float32 [N, 33, 2], pixels; NaN where no pose
    z: np.ndarray           # float32 [N, 33], MediaPipe relative depth in image-width units (hip midpoint = 0)
    vis: np.ndarray         # float32 [N, 33], 0..1; 0 where no pose
    mask_top: np.ndarray    # float32 [N], first silhouette row (px); NaN where no mask
    mask_bottom: np.ndarray  # float32 [N], last silhouette row (px); NaN where no mask

    @property
    def n(self) -> int:
        return int(self.xy.shape[0])

    @property
    def present(self) -> np.ndarray:
        return ~np.isnan(self.xy[:, 0, 0])

    def point(self, name: str) -> np.ndarray:
        """[N, 2] for one landmark name, or a midpoint name like ``wrist_mid`` (mean of l_/r_)."""
        if name.endswith("_mid"):
            base = name[:-4]
            return (self.point("l_" + base) + self.point("r_" + base)) / 2
        return self.xy[:, LANDMARKS[name]]

    def visibility(self, name: str) -> np.ndarray:
        if name.endswith("_mid"):
            base = name[:-4]
            return np.minimum(self.visibility("l_" + base), self.visibility("r_" + base))
        return self.vis[:, LANDMARKS[name]]

    def save(self, path: Path) -> None:
        np.savez_compressed(path, version=TRACK_VERSION, fps=self.fps, width=self.width, height=self.height,
                            xy=self.xy, z=self.z, vis=self.vis, mask_top=self.mask_top, mask_bottom=self.mask_bottom)

    @classmethod
    def load(cls, path: Path) -> Optional["PoseTrack"]:
        try:
            z = np.load(path)
            if int(z["version"]) != TRACK_VERSION:
                return None
            return cls(float(z["fps"]), int(z["width"]), int(z["height"]), z["xy"], z["z"], z["vis"], z["mask_top"],
                       z["mask_bottom"])
        except (OSError, KeyError, ValueError):
            return None


def model_path() -> Path:
    """The Heavy model: $LIMITLESS_FORM_POSE_MODEL, else downloaded once into ~/.cache/limitless-form."""
    env = os.environ.get(MODEL_ENV)
    if env:
        return Path(env)
    p = Path.home() / ".cache/limitless-form/pose_landmarker_heavy.task"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        urllib.request.urlretrieve(MODEL_URL, tmp)  # noqa: S310 - fixed https URL
        tmp.replace(p)
    return p


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_frames(video: Path):
    """Yield (index, BGR frame) and return fps via the first yield's caller; OpenCV decode."""
    import cv2
    cap = cv2.VideoCapture(str(video))
    try:
        i = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                return
            yield i, frame
            i += 1
    finally:
        cap.release()


def video_info(video: Path) -> tuple[float, int, int]:
    import cv2
    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        return float(fps), int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    finally:
        cap.release()


def extract(video: Path) -> PoseTrack:
    """Run Pose Landmarker Heavy (VIDEO mode, one person, segmentation on) over every frame."""
    import cv2
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions
    from mediapipe.tasks.python.vision import PoseLandmarker, PoseLandmarkerOptions, RunningMode

    fps, w, h = video_info(video)
    opts = PoseLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(model_path())),
                                 running_mode=RunningMode.VIDEO, num_poses=1, output_segmentation_masks=True,
                                 min_pose_detection_confidence=0.5, min_tracking_confidence=0.5)
    xy, zz, vis, top, bottom = [], [], [], [], []
    with PoseLandmarker.create_from_options(opts) as lm:
        for i, frame in read_frames(video):
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            res = lm.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), int(i * 1000 / fps))
            if not res.pose_landmarks:
                xy.append(np.full((33, 2), np.nan, np.float32))
                zz.append(np.full(33, np.nan, np.float32))
                vis.append(np.zeros(33, np.float32))
                top.append(np.nan)
                bottom.append(np.nan)
                continue
            pts = res.pose_landmarks[0]
            xy.append(np.array([[p.x * w, p.y * h] for p in pts], np.float32))
            zz.append(np.array([p.z * w for p in pts], np.float32))
            vis.append(np.array([p.visibility or 0.0 for p in pts], np.float32))
            t, b = np.nan, np.nan
            if res.segmentation_masks:
                rows = np.where((res.segmentation_masks[0].numpy_view() > 0.5).any(axis=1))[0]
                if rows.size:
                    t, b = float(rows[0]), float(rows[-1])
            top.append(t)
            bottom.append(b)
    return PoseTrack(fps, w, h, np.array(xy, np.float32), np.array(zz, np.float32), np.array(vis, np.float32), np.array(top, np.float32),
                     np.array(bottom, np.float32))


def track_for(video: Path, cache_dir: Path) -> PoseTrack:
    """The cached track for this exact file (by sha256), extracting it on a miss."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = cache_dir / f"track-{file_sha256(video)[:16]}.npz"
    hit = PoseTrack.load(p) if p.exists() else None
    if hit is not None:
        return hit
    t = extract(video)
    t.save(p)
    return t
