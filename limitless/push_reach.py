"""Push reach: whether phone pushes can reach the person, in words, for the state card and limitless_status.

    r = reason(cfg, state_dir, today, env)   # SENDER_DELETED / SENDER_MISSING / SENDER_NO_BOT / RELAY_UNSET /
                                             # SEND_FAILING / None
    hint(cfg, state_dir, env)                # "Reply push via <name> to fix it." while a reply is due, or None
    line(r, h=None)                          # "Phone pushes are not reaching you: <reason>[. <hint>]", or None
    item(r)                                  # the envelope the card items, limitless_status and the packet carry
    key(cfg, state_dir, env)                 # the stat-only cache-key part (no file is opened)

When kevin-push's sender breaks every push fails and is only logged, so the one channel that would tell the
person is the broken one. The pre_llm_call state card reaches them in any Hermes chat instead. Two facts, both
already on main:

- push_sender.check: BROKEN (the sender profile does not exist) is SENDER_MISSING, or SENDER_DELETED when
  push_sender.tombstoned (Hermes deleted it: ``profiles/.deleted/<name>`` is there, so restoring it is the fix);
- push_recovery.stage over the same log: UNKNOWN_FAILED (the owner's reply set a profile push_sender.readiness
  could not vouch for, and its confirmation failed to send) is SENDER_NO_BOT, so the card asks for another
  profile instead of only saying the pushes fail;
- delivery_audit.audit over config ``push_log``: ``send_failures`` failing (the last transport attempts of the
  window failed, delivery_audit.SEND_FAIL_RUN in a row) is SEND_FAILING.

While the send-only Telegram relay is selected (config ``push_telegram_chat_id``, push_telegram_relay.selected)
kevin-push ignores the Hermes profile, so the three profile reasons are never said: push_telegram_relay.readiness
(the chat id's type and an lstat of the token file; the token is never opened) not SET is RELAY_UNSET instead, and
SEND_FAILING over the same log is kept. The reply ``hint`` is None then: no profile reply moves a relay outage on.

The order is REASONS: a deleted, then a missing sender wins, then SENDER_NO_BOT, then RELAY_UNSET, then
SEND_FAILING. Nothing is said when the sender is set and the last transport attempt was
delivered, nor when neither can be told (push_sender unknown, no push log set, unreadable, or no row): unknown
is silent, never alarming. The words never hold a digit, the profile name, the target or a path. It never runs
hermes or any process and never sends. Stdlib only, Python 3.9+.

The card's line (not the status or packet item) goes on with ``hint``: while push_recovery.stage over the same
log is missing with WAITING_REPLY, REFUSED or UNKNOWN_FAILED (the owner's reply is what moves the outage on),
the one reply that fixes it. REPLY_ONE names the single profile push_sender.candidates calls READY, REPLY_SOME
names several, and REPLY_ANY asks for a profile with a Telegram bot when none is ready (a maybe, readiness
``unknown: ...``, is never offered as sure). The sender that is failing is never offered, and neither is a name
with a digit (only owner-chosen profile names that Hermes resolves, PROFILE_ID: no path, no host). When the sender
was deleted (push_sender.tombstoned) the hint first asks to restore it: RESTORE_ONE with its name, RESTORE_ANY when
the name holds a digit, then OR_ONE / OR_SOME with any ready profile. Once the owner replied ``restore <name>`` and
the sender ingest recorded it (restore_reply: ``restore-request.json`` at or after the outage began, the sender still
tombstoned) the hint is RESTORE_ASKED alone: the restore is the operator's, the plugin never does it. When the
profile is live again the request is stale and every word is as before.
"""
from __future__ import annotations

from datetime import date, tzinfo
import re
from pathlib import Path
from typing import Mapping, Optional

from . import delivery_audit as _delivery, push_sender as _sender, push_telegram_relay as _relay
from .envelope import envelope

PREFIX = "Phone pushes are not reaching you: "
SENDER_MISSING = "the sender profile is missing"
SENDER_DELETED = "the sender profile was deleted"   # SENDER_MISSING with a tombstone (push_sender.tombstoned)
SENDER_NO_BOT = ("the profile you named was set but could not send, so it may have no Telegram bot; reply push "
                 "via another profile")    # push_recovery.UNKNOWN_FAILED without its "pushes are failing; "
RELAY_UNSET = "the send-only relay is not set up"   # push_telegram_relay.readiness is not SET while selected
SEND_FAILING = _delivery.SEND_FAILING          # "the last pushes failed to send"
REASONS = (SENDER_DELETED, SENDER_MISSING, SENDER_NO_BOT, RELAY_UNSET, SEND_FAILING)   # the order is the precedence
MODALITY = _delivery.MODALITY                  # kevin-push's own log and the profile dir: measured
NONE_KNOWN = "no push outage is known"
REPLY_ONE = "Reply push via {} to fix it."
REPLY_SOME = "Reply push via one of: {}."
REPLY_ANY = "Reply with a profile that has a Telegram bot."
RESTORE_ONE = "Reply restore {} to bring it back."             # the deleted sender's name holds no digit
RESTORE_ANY = "Restore the deleted sender profile to bring it back."
OR_ONE, OR_SOME = " or reply push via {}.", " or reply push via one of: {}."   # a ready profile after restore
RESTORE_ASKED = "Restore asked; it will be done by the operator."   # the owner's restore reply is on file
# what push_recovery reads (restore-request.json: restore_reply.REQUEST_FILE)
_MARKS = (_sender.REPLY_FILE, "push-sender-ingest.json", "sender-confirm.json", "restore-request.json")


def _cfg(cfg) -> Mapping:
    return cfg if isinstance(cfg, Mapping) else {}


def _relay_on(cfg: Mapping) -> bool:
    """push_telegram_relay.selected: kevin-push sends through the relay and ignores the Hermes profile."""
    try:
        return _relay.selected(cfg)
    except Exception:  # noqa: BLE001
        return False


def _relay_words(cfg: Mapping, env) -> Optional[str]:
    """push_telegram_relay.readiness (stat only, the token is never opened), or None when it cannot be told."""
    try:
        return _relay.readiness(cfg, env)
    except Exception:  # noqa: BLE001
        return None


def reason(cfg: Optional[Mapping], state_dir, today: date, env: Optional[Mapping[str, str]] = None,
           tz: Optional[tzinfo] = None) -> Optional[str]:
    """SENDER_MISSING when push_sender.check is BROKEN (SENDER_DELETED when push_sender.tombstoned: Hermes moved
    it to ``profiles/.deleted/``); else SENDER_NO_BOT when push_recovery.stage over the push
    log is UNKNOWN_FAILED; else SEND_FAILING when the delivery audit of the push log over the seven local days to
    ``today`` has ``send_failures`` failing; else None. While the send-only relay is selected the profile is never
    asked (kevin-push ignores it): RELAY_UNSET when push_telegram_relay.readiness is not SET, else SEND_FAILING as
    above, else None. Read-only; never raises (a broken input is unknown, and unknown is None)."""
    cfg = _cfg(cfg)
    relay = _relay_on(cfg)
    if relay:
        words = _relay_words(cfg, env)
        if words is not None and words != _relay.SET:
            return RELAY_UNSET
    else:
        try:
            if _sender.check(cfg, env) == _sender.BROKEN:
                return SENDER_DELETED if _sender.tombstoned(cfg, env) else SENDER_MISSING
        except Exception:  # noqa: BLE001 - a broken input must not break the card
            pass
    try:
        path = _delivery.log_path(cfg, state_dir)
        got = _delivery.read_log(path) if path is not None else None
        if got and not relay and _no_bot(state_dir, got[0], cfg):
            return SENDER_NO_BOT
        if got and _delivery.audit(got[0], today=today, tz=tz)["send_failures"]["failing"]:
            return SEND_FAILING
    except Exception:  # noqa: BLE001
        pass
    return None


def _no_bot(state_dir, rows, cfg: Mapping) -> bool:
    """True when push_recovery.stage over these log rows is UNKNOWN_FAILED (an open outage only, so its clock
    argument is never read)."""
    from . import push_recovery     # late: push_recovery reads the sender and recap jobs' marks
    try:
        return push_recovery.stage(state_dir, rows, cfg, 0.0)[1] == push_recovery.UNKNOWN_FAILED
    except Exception:  # noqa: BLE001
        return False


def _reply_due(state_dir, rows, cfg: Mapping) -> bool:
    """True when push_recovery.stage over these log rows is missing with WAITING_REPLY, REFUSED or UNKNOWN_FAILED.
    Its env is empty on purpose: the stage's own profile list is skipped (``hint`` lists them once itself)."""
    from . import push_recovery     # late, as in _no_bot
    status, words = push_recovery.stage(state_dir, rows, cfg, 0.0, env={})
    return status == push_recovery.MISSING and (
        words == push_recovery.UNKNOWN_FAILED
        or words.startswith((push_recovery.WAITING_REPLY, push_recovery.REFUSED)))


def _restore_asked(state_dir, rows, cfg: Mapping, env, hermes_home) -> bool:
    """push_recovery.restore_asked over these log rows: the owner's restore reply for the deleted sender is on file."""
    from . import push_recovery     # late, as in _no_bot
    return push_recovery.restore_asked(state_dir, rows, cfg, env, hermes_home)


def hint(cfg: Optional[Mapping], state_dir, env: Optional[Mapping[str, str]] = None,
         hermes_home=None) -> Optional[str]:
    """The reply that fixes an open push outage while the owner's reply is due (``_reply_due``): REPLY_ONE with
    the one ready profile, REPLY_SOME with several, else REPLY_ANY; None when no reply is due or nothing can be
    told. When push_sender.tombstoned (Hermes deleted the sender) RESTORE_ONE with its name comes first (RESTORE_ANY
    for a name with a digit), and a ready profile is still offered after it (OR_ONE / OR_SOME); once the owner's
    ``restore <name>`` is on file for this outage (push_recovery.restore_asked) only RESTORE_ASKED. Ready is
    push_sender.candidates' READY over the Hermes home of ``env`` (or ``hermes_home``); the current
    sender and any name with a digit are left out. None while the send-only relay is selected (it ignores the
    profile, so no ``push via`` reply fixes it). Read-only; never raises."""
    cfg = _cfg(cfg)
    if _relay_on(cfg):
        return None
    try:
        path = _delivery.log_path(cfg, state_dir)
        got = _delivery.read_log(path) if path is not None else None
        if not got or not _reply_due(state_dir, got[0], cfg):
            return None
    except Exception:  # noqa: BLE001 - a broken input must not break the card
        return None
    current = None
    try:
        current = _sender.profile(cfg, env, state_dir).lower()
        cands = _sender.candidates(cfg, env, hermes_home) or ()
        ready = [n for n, w in cands if w == _sender.READY and n != current and not re.search(r"\d", n)]
    except Exception:  # noqa: BLE001
        ready = []
    if current is not None and _sender.tombstoned(cfg, env, hermes_home):
        if _restore_asked(state_dir, got[0], cfg, env, hermes_home):
            return RESTORE_ASKED
        restore = RESTORE_ANY if re.search(r"\d", current) else RESTORE_ONE.format(current)
        if not ready:
            return restore
        return restore[:-1] + (OR_ONE.format(ready[0]) if len(ready) == 1 else OR_SOME.format(", ".join(ready)))
    if len(ready) == 1:
        return REPLY_ONE.format(ready[0])
    return REPLY_SOME.format(", ".join(ready)) if ready else REPLY_ANY


def line(r: Optional[str], h: Optional[str] = None) -> Optional[str]:
    """The card line for a ``reason``, with the ``hint`` words after it when given; None for no reason (or
    anything that is not one of REASONS)."""
    if r not in REASONS:
        return None
    return PREFIX + r + (f". {h}" if isinstance(h, str) and h else "")


def item(r: Optional[str]) -> dict:
    """The envelope for a ``reason``: value the line's words, modality measured, age_h None (so evidence_tier
    is the envelope's ``stale``: no single row dates it); value None with NONE_KNOWN when there is no line."""
    words = line(r)
    return envelope(words, MODALITY, None, reason=None if words else NONE_KNOWN)


def _mtime(path) -> Optional[int]:
    try:
        return None if path is None else path.stat().st_mtime_ns
    except OSError:
        return None


def key(cfg: Optional[Mapping], state_dir, env: Optional[Mapping[str, str]] = None) -> tuple:
    """What ``reason`` depends on, from stats alone: push_sender.check's words (directory checks only), the
    push log's mtime and the mtimes of the reply and mark files push_recovery reads (push-sender.json, the sender
    ingest and sender confirm marks, restore-request.json), and the mtime of the Hermes home's ``profiles`` dir
    (a profile added or removed changes ``hint``) and of its ``profiles/.deleted`` dir (a tombstone added or
    restored changes ``reason`` and ``hint``). While the send-only relay is selected its readiness words
    (push_telegram_relay.readiness: the chat id's type and an lstat of the token file) stand in for the sender's,
    tagged so a mode switch changes the key. The card caches its line under this (and the day), so a turn opens
    no extra file."""
    cfg = _cfg(cfg)
    if _relay_on(cfg):
        words = ("relay", _relay_words(cfg, env))
    else:
        try:
            words = _sender.check(cfg, env)
        except Exception:  # noqa: BLE001
            words = None
    try:
        path = _delivery.log_path(cfg, state_dir)
    except Exception:  # noqa: BLE001
        path = None
    marks = tuple(_mtime(Path(state_dir) / n) for n in _MARKS) if state_dir is not None else ()
    try:
        root = _sender.hermes_root(env)
    except Exception:  # noqa: BLE001
        root = None
    profiles = None if root is None else root / "profiles"
    return (words, None if path is None else str(path), _mtime(path), marks, _mtime(profiles),
            _mtime(None if profiles is None else profiles / _sender.DELETED_DIR))
