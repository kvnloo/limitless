"""Form wiring: a logged workout is a flow event, offered once, never on a clock and never as a menu.

    run(state_dir, now, push=None, dry_run=True, env=None, home=None, tz=None) -> {job, action, reason} | None
    suggest(workouts, analysis_of=None, today=None, tz=None)  -> {exercise_id, exercise, scheme, cue, ...} | None
    line(sug)                                                  -> "3x5 front squat - fix: elbows up"
    lock_offer(state_dir, today, now, confirm=False)           -> prediction.lock's {action, reason, prediction}
    cue_readout(workouts, exercise_id, since)                  -> "lower" | "higher" | "unchanged" | "unknown"

The one event is the end of a focus block (blocks.read_for: a block whose last work row is at least the gap
before ``now``, or a ``focus_end`` row in events.jsonl). It goes through jobs.should_fire, so the same gates as
every push hold it: asleep, a running Glide focus block, the decision window, the send gate's dedupe and daily
cap, and kevin-push's quiet. A block that is still going holds it: it is never sent into a block. On top of
those, at most one offer a day, none after a workout logged today, and none after a poor-recovery night
(sleep debt "a lot of sleep debt", or readiness "low"). Unknown recovery never blocks and never counts as poor.

What is offered is read from the Form backend (config ``form_url`` and ``form_token``, or env
LIMITLESS_FORM_URL / LIMITLESS_FORM_TOKEN; ``GET /workouts`` and ``GET /sets/{id}/analysis``): the exercise whose
last analysed set has a cue and which has gone longest untrained, its last set x rep scheme, and that set's
top cue in the cue's own first words (the numbers after the colon are dropped). One line, no load, no menu. A
form cue can then be locked as a one-week N-of-1 experiment (prediction.lock, metric logged, the practice days);
the lock happens only when ``lock_offer`` is called with ``confirm=True`` after the person said yes in that
turn. Whether the cue moved velocity loss is read beside the receipt with ``cue_readout`` in words.

Nothing here gives dosing, supplement or drug advice: a cue that names one is dropped. The offer and the
experiment name a habit only. The mark ``form-offer.json`` holds words (exercise, cue, trigger), never a
number of load or a clip. Not in jobs.SPECS: like the voice MIQ it runs inside run_once's full pass. Stdlib
only, Python 3.9+; nothing here reads the clock (``now`` comes from the caller).
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Callable, Mapping, Optional

from . import blocks as _blocks
from . import jobs, jobs_runner, prediction as _prediction, send_gate
from .state_reader import StateReader, config

TITLE = "Workout"
JUST_ENDED_S = 3600                  # a block that ended longer ago than this is history: nothing is offered
MIN_BLOCK_S = 25 * 60                # a shorter run of work is not a focus block worth a break
JOB = jobs.JobSpec("form_workout", "focus_end", "anytime", TITLE, 1, "sleep_mode_on", stale_after_s=JUST_ENDED_S)
MARK = "form-offer.json"
URL_KEY, TOKEN_KEY, URL_ENV, TOKEN_ENV = "form_url", "form_token", "LIMITLESS_FORM_URL", "LIMITLESS_FORM_TOKEN"
REPLY = ("Experiment", "Later")
DEFAULT_SCHEME = (3, 5)
POOR_DEBT = "a lot of sleep debt"
_ADVICE = re.compile(r"(?i)\b(dos(e|es|ed|ing|age)|microdos\w*|supplement\w*|drugs?|medication\w*|medicine\w*|"
                     r"pills?|tablets?|capsules?|creatine|caffeine|protein powder|steroids?|milligrams?|mg)\b")


# --- the Form backend ------------------------------------------------------------------------------------

class HttpSource:
    """The Form backend over HTTP, read only: ``workouts()`` is GET /workouts, ``analysis(id)`` GET
    /sets/{id}/analysis. Any failure is None (unknown), never an empty answer."""

    def __init__(self, url: str, token: Optional[str] = None, timeout: float = 3.0):
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout

    def _get(self, path: str):
        req = urllib.request.Request(self.url + path)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:   # noqa: S310 - the person's own URL
                return json.loads(r.read().decode("utf-8")) if r.status == 200 else None
        except (urllib.error.URLError, OSError, ValueError):
            return None

    def workouts(self, limit: int = 30) -> Optional[list]:
        got = self._get(f"/workouts?limit={int(limit)}")
        return got if isinstance(got, list) else None

    def analysis(self, set_id: str) -> Optional[dict]:
        got = self._get(f"/sets/{set_id}/analysis")
        return got if isinstance(got, dict) else None


def source_from_config(env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None):
    """An HttpSource for config ``form_url`` (env LIMITLESS_FORM_URL first), else None: Form is not wired."""
    env = os.environ if env is None else env
    cfg = config(env, home)
    url = env.get(URL_ENV) or cfg.get(URL_KEY)
    if not isinstance(url, str) or not url.strip():
        return None
    token = env.get(TOKEN_ENV) or cfg.get(TOKEN_KEY)
    return HttpSource(url.strip(), token if isinstance(token, str) and token else None)


# --- what to offer ---------------------------------------------------------------------------------------

def _day(iso, tz: Optional[tzinfo]) -> Optional[date]:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d.astimezone(tz) if d.tzinfo is not None else d).date()


def cue_words(text) -> Optional[str]:
    """The cue's first words (before the colon), lower-cased, or None when it has a digit or names something
    taken (the cue text's numbers and any dosing word never reach a message)."""
    if not isinstance(text, str):
        return None
    head = text.split(":", 1)[0].strip().rstrip(".!")
    if not head or any(c.isdigit() for c in head) or _ADVICE.search(head):
        return None
    return head[0].lower() + head[1:]


def top_cue(analysis) -> Optional[dict]:
    """``{check, status, words}`` for an ok analysis's first cue (the analysis ranks them worst first)."""
    if not isinstance(analysis, dict) or analysis.get("status") != "ok":
        return None
    for c in analysis.get("cues") or ():
        words = cue_words(c.get("text")) if isinstance(c, dict) else None
        if words and isinstance(c.get("check"), str):
            return {"check": c["check"], "status": c.get("status"), "words": words}
    return None


def exercise_name(exercise_id: str) -> str:
    try:
        from .form import library
        spec = library.get(exercise_id)
        if spec is not None:
            return spec.name.lower()
    except Exception:  # noqa: BLE001 - the library is optional here: the id is a fine name
        pass
    return exercise_id.replace("_", " ")


def _scheme(sets: list) -> tuple:
    reps = [s["reps"] for s in sets if isinstance(s.get("reps"), int) and not isinstance(s.get("reps"), bool)
            and 1 <= s["reps"] <= 30]
    n = min(max(len(sets), 1), 5)
    return (n, Counter(reps).most_common(1)[0][0]) if reps and n >= 2 else DEFAULT_SCHEME


def logged_today(workouts, today: date, tz: Optional[tzinfo] = None) -> bool:
    return any(_day(w.get("started_at"), tz) == today for w in workouts or () if isinstance(w, dict))


def suggest(workouts, analysis_of: Optional[Callable[[str], Optional[dict]]] = None,
            tz: Optional[tzinfo] = None) -> Optional[dict]:
    """The one next exercise: among exercises whose newest analysed set has a cue, the one trained longest
    ago (a worse cue breaks a tie); an exercise done in the latest workout waits when another is available.
    None when no analysed set has a usable cue. ``workouts`` is GET /workouts (newest first)."""
    ws = [w for w in workouts or () if isinstance(w, dict) and isinstance(w.get("sets"), list)]
    ws.sort(key=lambda w: str(w.get("started_at")), reverse=True)
    last, cands = {}, {}
    for w in ws:
        by = {}
        for s in w["sets"]:
            if isinstance(s, dict) and isinstance(s.get("exercise_id"), str):
                by.setdefault(s["exercise_id"], []).append(s)
        for eid, sets in by.items():
            last.setdefault(eid, w.get("started_at"))
            if eid in cands:
                continue
            for s in sorted(sets, key=lambda s: s.get("position") or 0, reverse=True):
                a = s.get("analysis")
                if a is None and analysis_of is not None and s.get("status") in ("done", "abstained"):
                    a = analysis_of(s["id"])
                cue = top_cue(a)
                if cue:
                    cands[eid] = {"exercise_id": eid, "set_id": s.get("id"), "cue": cue, "scheme": _scheme(sets),
                                  "last_trained": w.get("started_at")}
                    break
    if not cands:
        return None
    newest_ids = {s["exercise_id"] for s in (ws[0]["sets"] if ws else ()) if isinstance(s, dict)}
    pool = [c for c in cands.values() if c["exercise_id"] not in newest_ids] or list(cands.values())
    pick = min(pool, key=lambda c: (str(c["last_trained"]), c["cue"]["status"] != "red", c["exercise_id"]))
    return dict(pick, exercise=exercise_name(pick["exercise_id"]))


def line(sug: dict) -> str:
    n, reps = sug["scheme"]
    return f"{n}x{reps} {sug['exercise']} \u2014 fix: {sug['cue']['words']}"


def body(sug: dict) -> str:
    """The push: the suggestion first, one question, one reply line; the Why-now line is added on send."""
    from . import one_tap
    return "\n".join((line(sug), "Lock a one-week experiment on this cue?", one_tap.choices_line(REPLY)))


# --- recovery gate ---------------------------------------------------------------------------------------

def recovery(reader: StateReader, now: float, today: date, env=None, home=None, tz=None) -> tuple:
    """``(state, words)``: state ``poor`` (sleep debt is a lot, or readiness is low), ``ok`` or ``unknown``.
    Words only: the measured label is quoted, never a number."""
    from . import labeler, tools
    poor, known = [], 0
    try:
        sd = tools.sleep_debt(reader, now, today, env=env, home=home, tz=tz)
        word = ((sd.get("label") or {}).get("label")) or ""
        if word:
            known += 1
            if word.startswith(POOR_DEBT):
                poor.append(word)
    except Exception:  # noqa: BLE001 - unreadable sleep is unknown, never poor
        pass
    d = reader.latest_digest() or {}
    cell = (d.get("metrics") or {}).get("readiness")
    at = _epoch(d.get("at"))
    if isinstance(cell, dict) and at is not None and 0 <= now - at <= 24 * 3600:
        word = labeler.rule_label("readiness", cell.get("value"))
        if word != labeler.UNKNOWN:
            known += 1
            if word == "low":
                poor.append(f"readiness low ({cell.get('modality') or 'imported'})")
    if poor:
        return "poor", "; ".join(poor)
    return ("ok", "recovery fine") if known else ("unknown", "recovery unknown")


def _epoch(v) -> Optional[float]:
    from .state_reader import parse_ts
    return parse_ts(v)


# --- the job ---------------------------------------------------------------------------------------------

def _row(action: str, reason: str) -> dict:
    return {"job": TITLE, "action": action, "reason": reason}


def trigger(p, now: float) -> tuple:
    """``(trigger_at, why)``: the latest focus end (a focus_end event, or an ended block of at least MIN_BLOCK_S)
    within JUST_ENDED_S; ``(None, why)`` when none, or when a block is going now (held)."""
    blk = p.blocks or {}
    bs, gap = blk.get("blocks"), blk.get("gap_s", _blocks.GAP_S)
    if bs and _blocks.current_block(bs, now, gap) is not None:
        return None, "a focus block is running: nothing is offered until it ends"
    ends = [e["at"] for e in p.evs if e.get("event") == "focus_end"]
    ends += [e for s, e in bs or () if e - s >= MIN_BLOCK_S and now - e >= gap]
    ends = [t for t in ends if t <= now]
    if not ends:
        return None, ("no focus block ended" if bs is not None
                      else f"focus blocks unknown: {blk.get('why') or 'no activity data'}")
    return max(ends), ""


def _offered_today(sent: list, today: date, tz) -> bool:
    return any(s.get("job") == JOB.name and isinstance(s.get("t"), (int, float))
               and datetime.fromtimestamp(s["t"], tz).date() == today for s in sent if isinstance(s, dict))


def write_mark(state_dir, sug: dict, trig: float, now: float) -> None:
    row = {"exercise_id": sug["exercise_id"], "exercise": sug["exercise"], "check": sug["cue"]["check"],
           "cue": sug["cue"]["words"], "scheme": list(sug["scheme"]), "trigger_at": trig, "offered_at": now}
    path = Path(state_dir) / MARK
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(row, f)


def load_mark(state_dir) -> Optional[dict]:
    try:
        m = json.loads((Path(state_dir) / MARK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return m if isinstance(m, dict) and isinstance(m.get("cue"), str) else None


def once_key(trig: float) -> str:
    return f"form_workout:{int(trig)}"


def run(state_dir, now: float, push: Optional[Callable] = None, dry_run: bool = True, env=None, home=None,
        tz: Optional[tzinfo] = None, source=None, today: Optional[date] = None) -> Optional[dict]:
    """The offer's ``{job, action, reason}`` row; None when Form is not wired (no ``form_url``). Never raises."""
    source = source_from_config(env, home) if source is None else source
    if source is None:
        return None
    try:
        return _run(Path(state_dir), now, push, dry_run, env, home, tz, source, today)
    except Exception as e:  # noqa: BLE001 - a broken Form or state is one row, never a traceback
        return _row(jobs.DROP, f"could not read Form ({type(e).__name__}): nothing offered")


def _run(state_dir: Path, now, push, dry_run, env, home, tz, source, today) -> dict:
    today = datetime.fromtimestamp(now, tz).date() if today is None else today
    p = jobs_runner._read_pass(state_dir, now, env=env, home=home)
    trig, why = trigger(p, now)
    if trig is None:
        return _row(jobs.HOLD if "running" in why else jobs.NOT_TRIGGERED, why)
    evs = p.evs + [{"event": "focus_end", "at": trig}]
    v = jobs.should_fire(JOB, evs, p.window, p.sent, now)
    if v.action != jobs.DELIVER:
        return _row(v.action, v.reason)
    if _offered_today(p.sent, today, tz):
        return _row(jobs.DROP, "already offered a workout today: one a day")
    reader = StateReader(state_dir)
    state, rwords = recovery(reader, now, today, env, home, tz)
    if state == "poor":
        return _row(jobs.DROP, f"skipped: poor recovery ({rwords}); no workout is offered today")
    workouts = source.workouts()
    if workouts is None:
        return _row(jobs.DROP, "Form is unreachable: unknown, nothing offered")
    if logged_today(workouts, today, tz):
        return _row(jobs.DROP, "a workout is already logged today: nothing offered")
    sug = suggest(workouts, getattr(source, "analysis", None), tz)
    if sug is None:
        return _row(jobs.DROP, "no analysed set has a form cue yet: nothing to offer")
    reason = f"{v.reason}; {rwords}"
    if dry_run or push is None:
        return _row(jobs.DELIVER, f"{reason}; would offer: {line(sug)} (dry run)")
    ok, how = jobs_runner._push(push, TITLE, body(sug), once_key(trig), why=v.reason)
    if ok:
        entry = jobs.sent_entry(JOB, trig, now)
        with open(state_dir / jobs_runner.SENT_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        write_mark(state_dir, sug, trig, now)
        return _row(jobs.DELIVER, f"{reason}; sent: {line(sug)}")
    if send_gate.ONCE_DROP in how:
        return _row(jobs.DROP, f"{reason}; not sent: {send_gate.ONCE_DROP} by another sender")
    if jobs_runner.QUIET_DROP in how:
        return _row(jobs.DROP, f"{reason}; not sent: quiet")
    return _row(jobs.HOLD, f"{reason}; not delivered: {how}; the next run tries again")


# --- the experiment --------------------------------------------------------------------------------------

def experiment_args(mark: dict) -> dict:
    """The prediction a cue offer locks: practise the cue on that exercise in the week's sessions; the
    outcome is the practice days (metric logged); velocity loss is read beside it (cue_readout). Words only."""
    cue, ex = mark["cue"], mark["exercise"]
    return {"text": f"Practising {cue} on every {ex} set this week lowers my velocity loss per set",
            "metric": _prediction.LOGGED, "direction": "at_least 3 of 7",
            "falsifier": f"velocity loss per {ex} set is no lower in the week I practise it, or I could not keep the cue"}


def offer_view(state_dir, today: date) -> Optional[dict]:
    """What limitless_experiment shows beside its envelope (key ``form_offer``) while a Form cue offer waits: the
    exercise and cue in words, and the ``predict`` arguments for limitless_habit predict, which the flow bot
    calls with ``confirm: true`` only after the person said yes (Experiment) in this turn. Read-only. None when
    no offer is on file, or when this week's prediction is already locked (never rewritten)."""
    mark = load_mark(state_dir)
    if mark is None:
        return None
    from . import tools
    week = tools._predict_week(state_dir, today)
    if _prediction.locked(state_dir, week.isoformat()) is not None:
        return None
    a = experiment_args(mark)
    return {"exercise": mark["exercise"], "cue": mark["cue"],
            "how": "limitless_habit predict with these arguments and confirm true, only after the person says yes",
            "predict": a}


def lock_offer(state_dir, today: date, now: float, confirm: bool = False) -> dict:
    """Lock the last offer's cue as this week's prediction (prediction.lock); writes only with ``confirm`` True,
    the person's yes in this turn. Refused in words with no offer on file."""
    mark = load_mark(state_dir)
    if mark is None:
        return {"action": _prediction.REFUSED, "reason": "no workout offer is waiting: nothing locked",
                "prediction": None}
    a = experiment_args(mark)
    from . import tools
    week = tools._predict_week(state_dir, today)
    return _prediction.lock(state_dir, week.isoformat(), a["text"], a["metric"], a["direction"],
                            write=confirm is True, today=today, now=now, falsifier=a["falsifier"])


def cue_readout(workouts, exercise_id: str, since: date, tz: Optional[tzinfo] = None) -> str:
    """Mean velocity loss per set of ``exercise_id`` from ``since`` on, against before it: ``lower``, ``higher``,
    ``unchanged``, or ``unknown`` (fewer than two analysed sets on either side). Words, never the numbers."""
    after, before = [], []
    for w in workouts or ():
        d = _day(w.get("started_at"), tz) if isinstance(w, dict) else None
        if d is None:
            continue
        for s in w.get("sets") or ():
            a = s.get("analysis") or {}
            vl = (a.get("set") or {}).get("velocity_loss_pct") if a.get("status") == "ok" else None
            if s.get("exercise_id") == exercise_id and isinstance(vl, (int, float)) and not isinstance(vl, bool):
                (after if d >= since else before).append(float(vl))
    if len(after) < 2 or len(before) < 2:
        return "unknown"
    a, b = sum(after) / len(after), sum(before) / len(before)
    return "lower" if a < b else "higher" if a > b else "unchanged"
