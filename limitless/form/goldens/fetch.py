"""Download the golden clips in MANIFEST.toml into a folder (default $LIMITLESS_FORM_GOLDEN_DIR), checking sha1.

    python -m limitless.form.goldens.fetch [folder]
"""
from __future__ import annotations

import hashlib
import os
import sys
import tomllib
import urllib.request
from pathlib import Path

MANIFEST = Path(__file__).with_name("MANIFEST.toml")
DIR_ENV = "LIMITLESS_FORM_GOLDEN_DIR"


def clips() -> dict:
    return tomllib.loads(MANIFEST.read_text())["clips"]


def sha1(p: Path) -> str:
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for c in clips().values():
        p = folder / c["file"]
        if not p.exists() or sha1(p) != c["sha1"]:
            req = urllib.request.Request(c["url"], headers={"User-Agent": "limitless-form-goldens/1"})
            with urllib.request.urlopen(req, timeout=120) as r, open(p, "wb") as f:
                f.write(r.read())
        if sha1(p) != c["sha1"]:
            raise SystemExit(f"{p.name}: sha1 mismatch")
        out.append(p)
    return out


if __name__ == "__main__":
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get(DIR_ENV, "goldens"))
    for p in fetch(folder):
        print(p)
