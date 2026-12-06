"""One intake contract for meals: every entry point writes the same DRAFT, the diary confirms it.

    d = make_draft("two eggs, toast with butter", meal="lunch", source="hermes", now=1796500000.0)
    # {"v": 2, "id": "20261205T120000-ab12", "source": "hermes", "sources": ["hermes"], "kind": "meal",
    #  "text": "...", "key": "2 egg butter toast", "created": "2026-12-05T12:00:00-06:00", "status": "draft",
    #  "meal"?, "photo"?, "kcal_lo"?, "kcal_hi"?, "url"?}

The draft is raw intake (T0): the words, a source, optionally a photo reference and a kcal range. Nothing here
logs a meal. The person confirms in the one place that holds the diary (the OpenNutriTracker fork on the phone,
docs/meal-intake.md); until then the file is a draft and the diary has no row for it.

``key`` is the dedupe key. The same meal typed into the app and said to Hermes reduces to the same key
(``norm_key``; the app's Dart port uses the shared vectors in tests/fixtures/meal/intake_keys.json), so the app
shows one draft with both sources instead of two. v1 files (z0live: v, id, source, text, meal, created, status)
are valid v2 files without the new fields; a v2 reader accepts both.

Delivery to the phone is optional and off unless config ``meal_phone_adb`` names a pinned adb wrapper (z0live's
bin/phone-adb); a draft that cannot be delivered stays in the outbox and is retried by ``flush``. No listener, no
service, no network: this module writes a file and may run that one command.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping, Optional

from .envelope import envelope, missing

VERSION = 2
ACCEPTED_VERSIONS = (1, 2)
STATUSES = ("draft", "confirmed")
KINDS = ("meal", "recipe_link")
MEALS = ("breakfast", "lunch", "dinner", "snack")
SOURCES = ("app", "share", "hermes", "z0live", "z0code")   # the entry points; others are kept but unnamed here
ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAX_TEXT = 2000
MAX_KEY = 200
DEDUPE_S = 12 * 3600          # the same meal key inside this window is one draft
OUTBOX = "meal-outbox"
PACKAGE = "com.opennutritracker.ont.opennutritracker"
INBOX = f"/sdcard/Android/data/{PACKAGE}/files/meal-inbox"
PHONE_ADB_CONFIG = "meal_phone_adb"
SECRET_RE = re.compile(r"(?i)\b(api[_-]?key|secret|password|passwd|bearer|token)\b\s*[:=]|sk-[A-Za-z0-9]{16,}|"
                       r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
URL_RE = re.compile(r"^https?://[^\s]{1,500}$")

_NUMBER_WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
                 "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "dozen": "12"}
_STOP = frozenset("a an the and with of some i my for log add ate had have having eat eating plus then also "
                  "breakfast lunch dinner snack meal today just about".split())
Run = Callable[..., "subprocess.CompletedProcess"]


def norm_key(text: str) -> str:
    """The dedupe key: lower-case words, number words as digits, filler and meal names dropped, a trailing plural
    s taken off, sorted and de-duplicated. "Log lunch: two eggs, and toast with butter" and "I had butter, toast
    and 2 eggs" both give "2 butter egg toast"."""
    out = set()
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if w in _STOP:
            continue
        w = _NUMBER_WORDS.get(w, w)
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return " ".join(sorted(out))[:MAX_KEY]


def outbox_dir(state) -> Path:
    return Path(state) / OUTBOX


def _iso(now: float) -> str:
    return datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds")


def make_draft(text, meal: str = "", source: str = "hermes", now: Optional[float] = None, *, kind: str = "meal",
               photo: Optional[str] = None, kcal=None, url: Optional[str] = None,
               rand: Optional[str] = None) -> dict:
    """A v2 draft. Raises ValueError with one plain line for anything that must not become a draft."""
    text = (text or "").strip() if isinstance(text, str) else ""
    if not text:
        raise ValueError("say what was eaten")
    if len(text) > MAX_TEXT:
        raise ValueError(f"too long (max {MAX_TEXT} characters)")
    if SECRET_RE.search(text):
        raise ValueError("looks like a secret; not a meal")
    if kind not in KINDS:
        raise ValueError("kind is meal or recipe_link")
    meal = (meal or "").strip().lower()
    if meal and meal not in MEALS:
        raise ValueError("meal is breakfast, lunch, dinner or snack")
    src = re.sub(r"[^a-z0-9._-]", "", str(source or "").lower())[:32] or "hermes"
    when = datetime.now().timestamp() if now is None else now
    d = {"v": VERSION, "id": f"{datetime.fromtimestamp(when):%Y%m%dT%H%M%S}-{rand or secrets.token_hex(2)}",
         "source": src, "sources": [src], "kind": kind, "text": text, "key": norm_key(text),
         "created": _iso(when), "status": "draft"}
    if meal:
        d["meal"] = meal
    if photo is not None:
        if not isinstance(photo, str) or not photo.strip() or len(photo) > 300 or "\x00" in photo:
            raise ValueError("photo is a short reference, not the picture")
        d["photo"] = photo.strip()
    if kcal is not None:
        try:
            lo, hi = float(kcal[0]), float(kcal[1])
        except (TypeError, ValueError, IndexError):
            raise ValueError("kcal is a low and a high") from None
        if not (0 <= lo <= hi <= 20000):
            raise ValueError("kcal range is not possible")
        d["kcal_lo"], d["kcal_hi"] = round(lo), round(hi)
    if url is not None:
        if not isinstance(url, str) or not URL_RE.match(url.strip()):
            raise ValueError("url is an http(s) link")
        d["url"] = url.strip()
    return d


def valid(d) -> bool:
    """The reader's rule (the app applies the same one): a known version, status draft or confirmed, a safe id,
    words, and a kcal range that is a range. A confirmed file is a record, never offered as a draft."""
    if not isinstance(d, dict) or d.get("v") not in ACCEPTED_VERSIONS or d.get("status") not in STATUSES:
        return False
    if not isinstance(d.get("id"), str) or not ID_RE.match(d["id"]):
        return False
    t = d.get("text")
    if not isinstance(t, str) or not t.strip() or len(t) > MAX_TEXT:
        return False
    if ("kcal_lo" in d) != ("kcal_hi" in d):
        return False
    if "kcal_lo" in d and not (isinstance(d["kcal_lo"], (int, float)) and isinstance(d["kcal_hi"], (int, float))
                               and 0 <= d["kcal_lo"] <= d["kcal_hi"]):
        return False
    return True


def _write(path: Path, d: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".new", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def staged(state) -> list:
    """The valid drafts waiting in the outbox, oldest first (id order is time order)."""
    out = []
    box = outbox_dir(state)
    for p in sorted(box.glob("*.json")) if box.is_dir() else []:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if valid(d) and d["status"] == "draft" and p.stem == d["id"]:
            out.append(d)
    return out


def stage(state, d: dict, now: float) -> tuple:
    """(the draft now in the outbox, merged): write ``d``, unless a staged draft with the same key is under
    DEDUPE_S old, in which case that one gains ``d``'s source and nothing new is written."""
    for old in reversed(staged(state)):
        when = _parse(old.get("created"))
        if old.get("key") == d["key"] and when is not None and 0 <= now - when <= DEDUPE_S:
            srcs = list(old.get("sources") or [old.get("source", "unknown")])
            if d["source"] not in srcs:
                srcs.append(d["source"])
                old["sources"] = srcs
                _write(outbox_dir(state) / f"{old['id']}.json", old)
            return old, True
    _write(outbox_dir(state) / f"{d['id']}.json", d)
    return d, False


def _parse(v) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(v)).timestamp()
    except ValueError:
        return None


def deliver(state, d: dict, cfg: Mapping, run: Run = subprocess.run) -> bool:
    """Push one staged draft into the phone's inbox over the pinned adb wrapper, then drop it from the outbox.
    False when no wrapper is configured or the phone did not take it; the draft stays staged."""
    adb = cfg.get(PHONE_ADB_CONFIG) if isinstance(cfg, Mapping) else None
    if not isinstance(adb, str) or not adb.strip() or not ID_RE.match(d["id"]):
        return False
    path = outbox_dir(state) / f"{d['id']}.json"
    try:
        proc = run([sys.executable, str(Path(adb).expanduser()), "exec", "push", str(path),
                    f"{INBOX}/{d['id']}.json"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    if proc.returncode != 0:
        return False
    try:
        path.unlink()
    except OSError:
        pass
    return True


def flush(state, cfg: Mapping, run: Run = subprocess.run) -> dict:
    sent = sum(1 for d in staged(state) if deliver(state, d, cfg, run))
    return {"delivered": sent, "waiting": len(staged(state))}


ACTIONS = ("draft", "list", "flush")


def tool(state, args: Mapping, now: float, cfg: Mapping, run: Run = subprocess.run) -> dict:
    """limitless_meal_draft. ``draft`` stages one draft (and delivers it when a phone wrapper is configured);
    ``list`` says how many drafts wait; ``flush`` retries delivery. It never logs a meal and never estimates kcal:
    the words go to the app, which reads them on the phone."""
    action = args.get("action", "draft")
    if action not in ACTIONS:
        return missing(f"unknown action (use {', '.join(ACTIONS)})")
    if not Path(state).is_dir():
        return missing("the state dir does not exist: nothing drafted")
    if action == "list":
        n = len(staged(state))
        return envelope({"waiting_to_deliver": n, "say": f"{n} draft{'s' if n != 1 else ''} not yet on the phone"
                         if n else "no drafts waiting to go to the phone"}, "self_report", 0.0)
    if action == "flush":
        got = flush(state, cfg, run)
        return envelope(dict(got, say="Delivered what the phone would take; the rest waits." if got["waiting"]
                             else "Nothing waiting."), "self_report", 0.0)
    try:
        d = make_draft(args.get("text"), args.get("meal", ""), args.get("source") or "hermes", now,
                       photo=args.get("photo"), kcal=args.get("kcal"), url=args.get("url"),
                       kind=args.get("kind") or "meal")
    except ValueError as e:
        return missing(f"nothing drafted: {e}")
    d, merged = stage(state, d, now)
    sent = deliver(state, d, cfg, run)
    say = ("Drafted. It is not in the diary: open the meal app and tap to confirm." if sent else
           "Drafted, but the phone is not set up or not reachable. It waits here and goes over on flush; "
           "it is not in the diary.")
    if merged:
        say = "Same meal already drafted; one draft with both sources. " + say
    return envelope({"drafted": True, "id": d["id"], "merged_with_existing": merged, "delivered": sent,
                     "status": "draft", "say": say}, "self_report", 0.0)
