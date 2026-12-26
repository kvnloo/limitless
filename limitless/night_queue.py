"""The night queue: Kevin's ordered list of what to work on while he sleeps, and the one Night run card.

    load(state_dir)                          # {"items": [...], "night": {...}?}; empty when missing or unreadable
    active(data)                             # the items still in the queue (queued or dispatched), in order
    add / move / drop(state_dir, ..., now)   # one atomic write each (temp file, mode 0600, rename)
    dispatch(state_dir, start, now, env, run)# ONE `hermes kanban create` per night unless new work is queued
    night_counts(state_dir, now, env, home)  # the night card's children by status, for the wake brief

``night-queue.json`` in the state dir: ``{"items": [{id, text, added, by, status, card?}], "night": {key, card}}``.
``status`` is queued | dispatched | done | dropped; ``text`` is the person's words verbatim. The tool writes only
with the person's yes in this turn (plugin.py checks ``confirm``). An empty queue falls back to
limitless_priorities' first unmet outcome: the card says so and the worker asks that tool.

Dispatch (bin/limitless-sleep-ingest --write, Sleep on): one card ``Night run: work the queue`` for tek with the
queue snapshot in order, idempotency key ``night:<activation start iso>`` and goal mode. The key is recorded here
too, so a second on-row in the same activation creates nothing (the kanban key is the backstop). The env loses
HERMES_KANBAN_* and HERMES_DELEGATED_CHILD_CONTEXT first, so a card made from inside a worker or webhook run never
inherits that worker's board fence. Across activations in the same local overnight window, the first card
is reused if nothing new is queued. Sleep off creates nothing and stops nothing.
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Mapping, Optional

from .envelope import missing
from .state_reader import parse_ts

QUEUE_FILE = "night-queue.json"
QUEUED, DISPATCHED, DONE, DROPPED = "queued", "dispatched", "done", "dropped"
ACTIVE = (QUEUED, DISPATCHED)
ACTIONS = ("list", "add", "move", "drop")
TITLE = "Night run: work the queue"
ASSIGNEE = "tek"
KEY_PREFIX = "night:"
BIN_ENV, DB_ENV = "LIMITLESS_HERMES_BIN", "LIMITLESS_KANBAN_DB"
# Local overnight window: noon separates morning returns to sleep from afternoon naps.
NIGHT_START_H, NIGHT_END_H = 18, 12
CREATE_TIMEOUT_S = 20                  # under the webhook route script's thirty-second limit
FALLBACK = "The queue is empty: take limitless_priorities' first unmet outcome."
RULES = (
    "Kevin is asleep (phone Sleep mode on): you are autonomous until he wakes.",
    "Work the queue top-down. Route each item through policy/bot-routing.yaml and fan out within routing.json "
    "caps: one child card per item, never a burst.",
    "Decide reversible steps yourself and don't ask. Material gates stay gated (money, secrets, sudo, deletes "
    "outside sandboxes, pushing to main, posting as Kevin): park each once for the wake brief "
    "(kanban-park-not-loop), never approve it, and move to the next item.",
)
_CHILD_WORDS = {"done": "done", "blocked": "failed", "triage": "failed",
                "running": "running", "ready": "running", "todo": "running", "scheduled": "running"}


def iso(t: float) -> str:
    """UTC ISO time in whole seconds."""
    return datetime.fromtimestamp(int(float(t)), timezone.utc).isoformat(timespec="seconds")


def key(start: float) -> str:
    """The idempotency key of the Night run card for the activation that began at ``start``."""
    return KEY_PREFIX + iso(start)


def load(state_dir) -> dict:
    """night-queue.json as ``{"items": [...], ...}``; ``{"items": []}`` when missing, unreadable or malformed."""
    try:
        data = json.loads((Path(state_dir) / QUEUE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"items": []}
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return {"items": []}
    data["items"] = [i for i in data["items"] if isinstance(i, dict) and isinstance(i.get("text"), str)]
    return data


def save(state_dir, data: dict) -> None:
    """Write ``data`` atomically: a temp file in the state dir, mode 0600, fsync, then a rename (modes.py)."""
    d = Path(state_dir)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".night-queue-", suffix=".tmp", dir=str(d))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, d / QUEUE_FILE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def active(data: dict) -> list:
    """The items still in the queue (queued or dispatched), in queue order."""
    return [i for i in data.get("items", []) if i.get("status", QUEUED) in ACTIVE]


def _position(position, n: int) -> int:
    """A one-based position (top is one) as a list index in ``0..n``; None or out of range clamps to the end."""
    if isinstance(position, bool) or not isinstance(position, int):
        return n
    return max(0, min(n, position - 1))


def _reorder(data: dict, act: list) -> dict:
    """``data`` with its active items replaced by ``act`` (in that order), the rest kept after them."""
    rest = [i for i in data.get("items", []) if i.get("status", QUEUED) not in ACTIVE]
    return dict(data, items=act + rest)


def _find(act: list, item_id) -> Optional[int]:
    return next((n for n, i in enumerate(act) if i.get("id") == item_id), None)


def add(state_dir, text: str, now: float, position=None, by: str = "owner", write: bool = True) -> dict:
    """Add ``text`` (verbatim) at ``position`` (one-based; the end by default). Returns the new item."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text is required: the person's words for what to focus on")
    data = load(state_dir)
    act = active(data)
    item = {"id": "n" + secrets.token_hex(3), "text": text.strip(), "added": iso(now), "by": by, "status": QUEUED}
    act.insert(_position(position, len(act)), item)
    if write:
        save(state_dir, _reorder(data, act))
    return item


def move(state_dir, item_id, position, write: bool = True) -> dict:
    """Move the item with ``item_id`` to ``position`` (one-based). Raises KeyError when it is not in the queue."""
    data = load(state_dir)
    act = active(data)
    at = _find(act, item_id)
    if at is None:
        raise KeyError(f"no queued item with id {item_id!r}")
    item = act.pop(at)
    act.insert(_position(position, len(act)), item)
    if write:
        save(state_dir, _reorder(data, act))
    return item


def drop(state_dir, item_id, write: bool = True) -> dict:
    """Mark the item with ``item_id`` dropped (kept in the file, gone from the queue)."""
    data = load(state_dir)
    act = active(data)
    at = _find(act, item_id)
    if at is None:
        raise KeyError(f"no queued item with id {item_id!r}")
    act[at] = dict(act[at], status=DROPPED)
    if write:
        save(state_dir, _reorder(data, act))
    return act[at]


def view(state_dir, fallback: Optional[Callable[[], str]] = None) -> dict:
    """The queue as the tool shows it: ``{items, fallback}``; fallback only when the queue is empty."""
    items = active(load(state_dir))
    fb = None
    if not items and fallback is not None:
        try:
            fb = fallback()
        except Exception:  # noqa: BLE001 - the fallback is a hint, never a failure of the list
            fb = None
    return {"items": items, "fallback": fb}


def tool(state_dir, args: Mapping, now: float, fallback: Optional[Callable[[], str]] = None) -> dict:
    """limitless_night_queue: list (default) | add {text, position?} | move {id, position} | drop {id}.
    A write without ``confirm: true`` changes nothing and says what it would do."""
    action = args.get("action") or "list"
    if action not in ACTIONS:
        return missing(f"unknown action {action!r}: one of {', '.join(ACTIONS)}")
    did = None
    if action != "list":
        write = args.get("confirm") is True
        try:
            if action == "add":
                item = add(state_dir, args.get("text"), now, args.get("position"), write=write)
            elif action == "move":
                item = move(state_dir, args.get("id"), args.get("position"), write=write)
            else:
                item = drop(state_dir, args.get("id"), write=write)
        except (KeyError, ValueError) as exc:
            return missing(str(exc).strip("'\""))
        did = {"action": action, "item": item, "written": write}
        if not write:
            did["needs"] = "confirm true: the owner's yes in this turn; nothing was written"
    out = view(state_dir, fallback)
    out["did"] = did
    return {"value": out, "modality": "self_report", "age_h": 0.0, "evidence_tier": "direct"}


def body(items: list) -> str:
    """The Night run card body: the rules, then the queue snapshot in order (or the priorities fallback)."""
    lines = list(RULES) + ["", "Night queue, top first (Kevin's words):"]
    lines += [f"{n}. {i['text']}" for n, i in enumerate(items, 1)] or [FALLBACK]
    return "\n".join(lines)


def clean_env(env: Mapping[str, str]) -> dict:
    """``env`` without HERMES_KANBAN_* and HERMES_DELEGATED_CHILD_CONTEXT (session-host-inherits-worker-fence)."""
    return {k: v for k, v in env.items()
            if not k.startswith("HERMES_KANBAN_") and k != "HERMES_DELEGATED_CHILD_CONTEXT"}


def command(env: Mapping[str, str], start: float, items: list) -> list:
    return [env.get(BIN_ENV) or "hermes", "kanban", "create", "--assignee", ASSIGNEE, "--body", body(items),
            "--idempotency-key", key(start), "--goal", "--created-by", "limitless-sleep-ingest", "--json", TITLE]


def _card_id(stdout: str) -> Optional[str]:
    try:
        out = json.loads(stdout)
    except (TypeError, ValueError):
        return None
    v = out.get("id") if isinstance(out, dict) else None
    return v if isinstance(v, str) else None


def _activation_start(card_key) -> Optional[float]:
    return parse_ts(card_key[len(KEY_PREFIX):]) if isinstance(card_key, str) and card_key.startswith(KEY_PREFIX) else None


def _overnight_date(start: float) -> Optional[date]:
    """The local evening date, or None for a daytime activation (noon to 18:00)."""
    local = datetime.fromtimestamp(start)
    if local.hour < NIGHT_END_H:
        return local.date() - timedelta(days=1)
    if local.hour >= NIGHT_START_H:
        return local.date()
    return None


def dispatch(state_dir, start: float, now: float, env: Optional[Mapping[str, str]] = None,
             run: Callable = subprocess.run, write: bool = True) -> str:
    """Create or reuse a Night run card. A failed create is retried on the next on-push under the same key."""
    env = os.environ if env is None else env
    data = load(state_dir)
    k = key(start)
    night = data.get("night") or {}
    if night.get("key") == k:
        return "night run: already created for this Sleep activation"
    card_key = night.get("card_key") or night.get("key")
    first = _activation_start(card_key)
    overnight_date = _overnight_date(start)
    if (night.get("card") and overnight_date is not None and first is not None
            and first <= start <= now and _overnight_date(first) == overnight_date
            and not any(i.get("status", QUEUED) == QUEUED for i in data.get("items", []))):
        if write:   # alias the activation, keeping the original card's start for reuse and the wake brief
            save(state_dir, dict(data, night=dict(night, key=k, card_key=card_key)))
        return f"night run: reusing card {night['card']} (same night, nothing new queued)"
    items = active(data)
    cmd = command(env, start, items)
    if not write:
        return f"night run: would create one card for tek ({len(items)} queued)"
    try:
        r = run(cmd, env=clean_env(env), capture_output=True, text=True, timeout=CREATE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"night run: not created ({type(exc).__name__})"
    if r.returncode != 0:
        return "night run: not created (hermes kanban create failed)"
    card = _card_id(r.stdout)
    data = load(state_dir)   # re-read: the create took a while
    marked = [dict(i, status=DISPATCHED, card=card) if i.get("status", QUEUED) == QUEUED else i
              for i in data.get("items", [])]
    save(state_dir, dict(data, items=marked, night={"key": k, "card": card, "at": iso(now)}))
    return f"night run: created card {card or 'unknown'} ({len(items)} queued)"


def db_path(env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None) -> Path:
    """$LIMITLESS_KANBAN_DB, else ~/.hermes/kanban.db (the shared board)."""
    env = os.environ if env is None else env
    return Path(env.get(DB_ENV) or (Path.home() if home is None else home) / ".hermes/kanban.db")


def child_counts(db: Path, card_key: str, since: float) -> Optional[dict]:
    """``{done, failed, running}`` for the children (created at or after ``since``) of the card with idempotency
    key ``card_key``; None when the board or the card is not there. Read-only (sqlite mode=ro)."""
    if not Path(db).is_file():
        return None
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
        row = con.execute("SELECT id FROM tasks WHERE idempotency_key = ? ORDER BY created_at DESC LIMIT 1",
                          (card_key,)).fetchone()
        if row is None:
            return None
        got = con.execute("SELECT t.status FROM task_links l JOIN tasks t ON t.id = l.child_id "
                          "WHERE l.parent_id = ? AND t.created_at >= ?", (row[0], int(since))).fetchall()
    out = {"done": 0, "failed": 0, "running": 0}
    for (status,) in got:
        word = _CHILD_WORDS.get(status)
        if word:
            out[word] += 1
    return out


def night_counts(state_dir, now: float, env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None,
                 max_age_h: float = 24.0) -> Optional[dict]:
    """child_counts for the latest Sleep activation's Night run card, when it began within ``max_age_h``."""
    from . import sleepmode
    got = sleepmode.read(sleepmode.path(state_dir, env))
    start = sleepmode.last_start(got)
    if start is None or not 0 <= now - start <= max_age_h * 3600:
        return None
    k = key(start)
    night = load(state_dir).get("night") or {}
    if night.get("key") == k and night.get("card_key"):     # a reused card: count from its own activation
        k = night["card_key"]
        start = _activation_start(k) or start
    return child_counts(db_path(env, home), k, start)
