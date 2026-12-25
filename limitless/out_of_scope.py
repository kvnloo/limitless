"""Out-of-scope taste ledger: rejected provocation concepts never resurface.

    path = ledger_path(state_dir)                          # LIMITLESS_STATE/out-of-scope.jsonl
    rows = load_ledger(path)                               # read-only, skips torn/malformed lines
    is_out_of_scope("topic-key", rows)                     # pure matching check (no I/O, no clock)
    record_dismissal(path, "topic-key", "not useful")      # atomic 0600 JSONL write + dedupe

Each row in ``out-of-scope.jsonl`` is one JSON object:

    {"concept_hash": "oos_<16 hex>", "topic_key": "<normalised>", "reason": "<words>",
     "dismissed_at": "<ISO-8601 UTC>"[, "ttl_days": <positive number>]}

When ``ttl_days`` is omitted (or null) the rejection is permanent. When ``ttl_days`` is a positive
number and an explicit ``now`` epoch is supplied, the rejection stays active until
``dismissed_at + ttl_days * 86400``; when ``now`` is omitted, pure checks stay fail-closed (never
reading the wall clock and never resurfacing a rejected concept).

Writes use a temp file in the ledger's directory, ``os.fchmod(fd, 0o600)``, ``fsync`` and
``os.replace`` so a crash never leaves a torn line or wider permissions. Stdlib only, Python 3.9+.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Union

from .state_reader import parse_ts, state_dir as _default_state_dir

LEDGER_FILE = "out-of-scope.jsonl"
HASH_PREFIX = "oos_"
HASH_HEX = 16
DEFAULT_REASON = "dismissed by person"
SECONDS_PER_DAY = 86400.0
_WS = re.compile(r"\s+")
_WRITE_LOCK = threading.Lock()


def ledger_path(
    base_state: Optional[Union[str, Path]] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> Path:
    """Resolve ``LIMITLESS_STATE/out-of-scope.jsonl`` (or ``<base_state>/out-of-scope.jsonl``)."""
    root = Path(base_state) if base_state is not None else _default_state_dir(env, home)
    return root / LEDGER_FILE


def normalise_topic(topic_key: Any) -> str:
    """Canonical topic key: NFKC normalised, case-folded, whitespace collapsed and trimmed."""
    if not isinstance(topic_key, str):
        return ""
    return _WS.sub(" ", unicodedata.normalize("NFKC", topic_key).casefold()).strip()


def concept_hash(topic_key: str) -> str:
    """Stable hash ``oos_<16 hex>`` of the normalised topic key."""
    norm = normalise_topic(topic_key)
    if not norm:
        raise ValueError("topic_key must be a non-empty string")
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:HASH_HEX]
    return f"{HASH_PREFIX}{digest}"


def _valid_ttl(ttl_days: Any) -> Optional[Union[int, float]]:
    if ttl_days is None:
        return None
    if isinstance(ttl_days, bool) or not isinstance(ttl_days, (int, float)):
        raise ValueError("ttl_days must be a positive finite number or None")
    if not math.isfinite(ttl_days) or ttl_days <= 0:
        raise ValueError("ttl_days must be a positive finite number or None")
    return ttl_days if isinstance(ttl_days, int) else float(ttl_days)


def _format_dismissed_at(dismissed_at: Any) -> str:
    if isinstance(dismissed_at, bool) or dismissed_at is None:
        raise ValueError("dismissed_at must be an ISO-8601 timestamp or finite epoch number")
    if isinstance(dismissed_at, (int, float)):
        if not math.isfinite(dismissed_at):
            raise ValueError("dismissed_at must be finite")
        return datetime.fromtimestamp(float(dismissed_at), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(dismissed_at, str):
        text = dismissed_at.strip()
        if not text or parse_ts(text) is None:
            raise ValueError(f"dismissed_at is not a valid ISO-8601 timestamp: {dismissed_at!r}")
        return text
    raise ValueError("dismissed_at must be an ISO-8601 timestamp or finite epoch number")


def build_entry(
    topic_key: str,
    reason: Optional[str] = None,
    *,
    dismissed_at: Any,
    ttl_days: Optional[Union[int, float]] = None,
) -> Dict[str, Any]:
    """Build one validated out-of-scope ledger entry (pure)."""
    norm = normalise_topic(topic_key)
    if not norm:
        raise ValueError("topic_key must be a non-empty string")
    if reason is None:
        clean_reason = DEFAULT_REASON
    elif isinstance(reason, str):
        clean_reason = _WS.sub(" ", reason).strip() or DEFAULT_REASON
    else:
        raise ValueError("reason must be a string or None")
    ttl = _valid_ttl(ttl_days)
    row: Dict[str, Any] = {
        "concept_hash": concept_hash(norm),
        "topic_key": norm,
        "reason": clean_reason,
        "dismissed_at": _format_dismissed_at(dismissed_at),
    }
    if ttl is not None:
        row["ttl_days"] = ttl
    return row


def is_entry_active(entry: Mapping[str, Any], *, now: Optional[float] = None) -> bool:
    """True when an out-of-scope entry still blocks resurfacing.

    Permanent entries (no ``ttl_days`` or ``ttl_days`` is None) are always active.
    Entries with a finite positive ``ttl_days`` expire once ``now >= dismissed_ts + ttl_days * 86400``;
    when ``now`` is None or ``dismissed_at`` is unparseable, stay fail-closed (active).
    """
    if not isinstance(entry, Mapping):
        return False
    ttl = entry.get("ttl_days")
    if ttl is None:
        return True
    if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or not math.isfinite(ttl) or ttl <= 0:
        return True
    if now is None or isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now):
        return True
    dismissed_ts = parse_ts(entry.get("dismissed_at"))
    if dismissed_ts is None or not math.isfinite(dismissed_ts):
        return True
    return float(now) < dismissed_ts + float(ttl) * SECONDS_PER_DAY


def _entry_hash(entry: Any) -> Optional[str]:
    if isinstance(entry, str):
        s = entry.strip()
        if not s:
            return None
        if s.lower().startswith(HASH_PREFIX) and len(s) == len(HASH_PREFIX) + HASH_HEX:
            return s.lower()
        return concept_hash(s)
    if isinstance(entry, Mapping):
        raw_hash = entry.get("concept_hash")
        if isinstance(raw_hash, str) and raw_hash.strip():
            return raw_hash.strip().lower()
        raw_topic = entry.get("topic_key")
        if isinstance(raw_topic, str) and normalise_topic(raw_topic):
            return concept_hash(raw_topic)
    return None


def matching_entry(
    topic_key: Any,
    ledger: Optional[Iterable[Any]],
    *,
    now: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Return the active out-of-scope entry matching ``topic_key``, or None (pure, no I/O)."""
    norm = normalise_topic(topic_key)
    if not norm or ledger is None or isinstance(ledger, (str, bytes)):
        return None
    target_hash = concept_hash(norm)
    latest: Optional[Dict[str, Any]] = None
    for item in ledger:
        if isinstance(item, str):
            stripped = item.strip()
            if not stripped:
                continue
            if stripped.lower() == target_hash or normalise_topic(stripped) == norm:
                latest = {
                    "concept_hash": target_hash,
                    "topic_key": norm,
                    "reason": DEFAULT_REASON,
                }
        elif isinstance(item, Mapping):
            item_hash = item.get("concept_hash")
            item_topic = item.get("topic_key")
            hash_hit = isinstance(item_hash, str) and item_hash.strip().lower() == target_hash
            topic_hit = isinstance(item_topic, str) and normalise_topic(item_topic) == norm
            if hash_hit or topic_hit:
                latest = dict(item)
    if latest is None:
        return None
    return latest if is_entry_active(latest, now=now) else None


def is_out_of_scope(
    topic_key: Any,
    ledger: Optional[Iterable[Any]],
    *,
    now: Optional[float] = None,
) -> bool:
    """Pure matching check: True iff ``topic_key`` is actively rejected in ``ledger``."""
    return matching_entry(topic_key, ledger, now=now) is not None


def active_entries(
    ledger: Optional[Iterable[Any]],
    *,
    now: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Deduplicated active entries from ``ledger`` (newest row per concept wins, preserving order)."""
    if ledger is None or isinstance(ledger, (str, bytes)):
        return []
    by_hash: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for item in ledger:
        if not isinstance(item, Mapping):
            continue
        key = _entry_hash(item)
        if not key:
            continue
        if key not in by_hash:
            order.append(key)
        by_hash[key] = dict(item)
    return [by_hash[k] for k in order if is_entry_active(by_hash[k], now=now)]


def load_ledger(path: Union[str, Path]) -> List[Dict[str, Any]]:
    """Read valid JSONL rows from ``path``; missing or unreadable files return [] (never raises)."""
    p = Path(path)
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    rows: List[Dict[str, Any]] = []
    for line in text.splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if _entry_hash(obj) is None:
            continue
        rows.append(obj)
    return rows


def _atomic_write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    """Atomically write ``rows`` as JSONL with strict 0600 permissions and fsync."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    payload = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    closed = False
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            closed = True
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        if not closed:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def record_dismissal(
    path: Union[str, Path],
    topic_key: str,
    reason: Optional[str] = None,
    *,
    dismissed_at: Any = None,
    ttl_days: Optional[Union[int, float]] = None,
    write: bool = True,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Record a dismissed provocation concept in ``path`` with atomic 0600 persistence and dedupe.

    If an active entry for the same ``concept_hash`` already exists (and is not being upgraded from
    a temporary TTL to permanent), the ledger is left untouched and ``deduplicated`` is True.
    With ``write=False``, performs a dry run and writes nothing.
    """
    target = Path(path)
    ts_input = dismissed_at if dismissed_at is not None else (now if now is not None else time.time())
    entry = build_entry(topic_key, reason, dismissed_at=ts_input, ttl_days=ttl_days)
    check_now = float(now) if now is not None else parse_ts(entry["dismissed_at"])

    with _WRITE_LOCK:
        existing = load_ledger(target)
        active_hit = matching_entry(entry["topic_key"], existing, now=check_now)
        upgrading_to_permanent = (
            active_hit is not None
            and active_hit.get("ttl_days") is not None
            and entry.get("ttl_days") is None
        )
        if active_hit is not None and not upgrading_to_permanent:
            return {
                "action": "deduplicated",
                "written": False,
                "deduplicated": True,
                "entry": active_hit,
                "path": str(target),
            }
        if not write:
            return {
                "action": "would_write",
                "written": False,
                "deduplicated": False,
                "entry": entry,
                "path": str(target),
            }
        kept = [r for r in existing if _entry_hash(r) != entry["concept_hash"]]
        kept.append(entry)
        _atomic_write_jsonl(target, kept)
        return {
            "action": "written",
            "written": True,
            "deduplicated": False,
            "entry": entry,
            "path": str(target),
        }
