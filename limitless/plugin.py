"""Plugin wiring: tool schemas -> handlers, hooks. Uses only the published ctx API (hermes_cli/plugins_context.py):
ctx.register_tool(name, toolset, schema, handler, check_fn=None, requires_env=None, is_async=False,
description="", emoji="", override=False), ctx.register_hook(hook_name, callback) and, when the host has it,
ctx.register_command(name, handler, description="", args_hint="") for the ``/limitless mode`` slash command
(attention modes, modes.py) and, when the host has it, ctx.register_schedule_card(card) for each job's schedule card
(schedule_cards.py; a proposed name, not in the published API yet) and, when the host has it,
ctx.register_skill(name, path, description="", frontmatter=None) for the coach and learn skills (coach_skill.py) and,
when the host has it, ctx.register_system_prompt_section(id, content, *, position, max_chars) for the static rules section
(prompt_rules.py; config prompt_rules false turns it off) and, when the host has it,
ctx.register_window_provider(provider) for Hermes' cron decision-window gate (window_provider.py; config
window_provider off turns it off). Hooks: pre_llm_call (the state card), post_gateway_admission (bedtime capture,
bedtime.py), pre_tool_call (focus_safe.py: advisory, off by default, never blocks or rewrites args) and, unless a
loaded host lacks the name, transform_tool_result (result_tier.py: a listed health tool's numbers become words; off by
default).
Handlers follow the documented contract: handler(args: dict, **kwargs) -> str (JSON), never raising.
Every result is an evidence envelope (envelope.py), with a T1 age label next to a non-null value; every labeled
result is recorded by tier_audit (content-free).
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import date
from typing import Callable

from . import (autonomy, bedtime, capture, card, card_view, catchup, coach_skill, explain_back, feynman, focus_safe, jobs,
               jobs_runner, meal, meal_intake, missed_brief,
               hook_scope, labeler, modes, night_queue, predict_hooks, predict_prepare, predict_push, predict_ripple,
               predict_sanity, predict_store,
               prompt_rules, result_tier, schedule_cards, scorecard, stop_rule, tier_audit, tool_only,
               tools, window_provider)
from .envelope import missing
from .prediction import LAG_DAYS as _PREDICTION_LAGS
from .state_reader import StateReader, config, state_dir

TOOLSET = "limitless"
logger = logging.getLogger(__name__)
_ENVELOPE = ("Returns an evidence envelope {value, modality (measured|imported|proxy|self_report|messages), age_h, "
             "evidence_tier}; value null means no data and comes with a reason. Never guess a missing value.")


def _bands():
    b = config().get("window_bands")
    return b if isinstance(b, dict) else None


def _reader() -> StateReader:
    return StateReader(state_dir())


def _status(args, now):
    return tools.status_with_delivery(_reader(), now, config(), os.environ)


def _state(args, now):
    return card.state(_reader(), now, date.fromtimestamp(now), raw=card.raw_in_prompt(os.environ), bands=_bands(),
                      labeler=labeler.from_config())


def _window(args, now):
    return tools.window(_reader(), now, _bands())


def _habit(args, now):
    today, confirm = date.fromtimestamp(now), args.get("confirm") is True
    if args.get("start") is not None:
        return tools.habit_start(state_dir(), args.get("start"), today, now, confirm=confirm,
                                 stop_rule=args.get("stop_rule"))
    if args.get("predict") is not None:
        return tools.habit_predict(state_dir(), args.get("predict"), args.get("metric", "logged"),
                                   args.get("direction"), today, now, confirm=confirm,
                                   falsifier=args.get("falsifier"), lag_days=args.get("lag_days", 0))
    if args.get("receipt") is True:
        return tools.habit_receipt(state_dir(), today, now, confirm=confirm)
    return tools.habit(_reader(), now, today)


def _scorecard(args, now):
    return tools.scorecard(scorecard.path(), now, state_dir(), config(), raw=card.raw_in_prompt(os.environ))


def _capture(args, now):
    if args.get("kind") == explain_back.KIND:
        return explain_back.reply(state_dir(), args.get("text"), now)
    if args.get("kind") == feynman.KIND:
        return feynman.reply(state_dir(), args.get("text"), now)
    return capture.capture(state_dir(), args.get("text"), now)


def _meal_draft(args, now):
    return meal_intake.tool(state_dir(), args, now, config())


def _catchup(args, now):
    return catchup.tool(_reader(), now)


def _body(args, now):
    return tools.body(_reader(), now, date.fromtimestamp(now), raw=card.raw_in_prompt(os.environ))


def _overnight(args, now):
    return tools.overnight(_reader(), now)


def _rides(args, now):
    return tools.rides(_reader(), now, date.fromtimestamp(now), raw=card.raw_in_prompt(os.environ))


def _anki(args, now):
    return tools.anki(_reader(), now, date.fromtimestamp(now), raw=card.raw_in_prompt(os.environ))


def _sleep(args, now):
    reader = _reader()
    out = tools.sleep(reader, now, date.fromtimestamp(now), raw=card.raw_in_prompt(os.environ))
    cfg = config()
    if "mova_sleep_summary_file" in cfg:
        from . import mova_sleep
        timing = mova_sleep.summary(reader.path, cfg, now)
        if out["value"] is None:
            return timing
        out["value"]["mova_regularity"] = tools.labeled(timing)
    return out


def _sleep_coverage(args, now):
    return tools.sleep_coverage(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _sleep_debt(args, now):
    return tools.sleep_debt(_reader(), now, date.fromtimestamp(now), raw=card.raw_in_prompt(os.environ))


def _outages(args, now):
    from . import outage   # outage -> doctor, which reads this module's TOOLS lazily
    return outage.tool(state_dir(), now, config())


def _naps(args, now):
    return tools.naps(_reader(), now, date.fromtimestamp(now), raw=card.raw_in_prompt(os.environ))


def _presleep_hr(args, now):
    return tools.presleep_hr(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _breathing(args, now):
    return tools.breathing(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _quiet(args, now):
    return tools.quiet(state_dir(), now)


def _autonomy(args, now):
    return autonomy.tool(state_dir(), now, os.environ)


def _night_queue(args, now):
    def fallback():
        return tools.priorities(_reader(), now, date.fromtimestamp(now))["value"]["line"]
    return night_queue.tool(state_dir(), args, now, fallback)


def _meal(args, now):
    return meal.tool(state_dir(), args, now, config(), os.environ, raw=card.raw_in_prompt(os.environ))


def _blocks(args, now):
    return tools.blocks(_reader(), now)


def _flow_metrics(args, now):
    return tools.flow_metrics(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _flow_ledger(args, now):
    return tools.flow_ledger(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _feed_reflex(args, now):
    return tools.feed_reflex(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _app_candidates(args, now):
    return tools.app_candidates(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _ideas(args, now):
    return tools.ideas(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _delivery(args, now):
    return tools.delivery(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _missed_brief(args, now):
    return missed_brief.tool(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _uptime(args, now):
    return tools.uptime(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _phase(args, now):
    return tools.phase(_reader(), now)


def _explain_back(args, now):
    return tools.explain_back(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _feynman(args, now):
    return tools.feynman(_reader(), now, raw=card.raw_in_prompt(os.environ))


def _palace(args, now):
    reader = _reader()
    win = tools.window(reader, now, _bands())
    anki = card.anki_offer(reader, now, win, os.environ)   # one learning offer per trough
    return tools.palace(card.palace_offer(reader, now, win, os.environ, anki))


def _propose(args, now):
    meal_requested = args.get('meal_requested') is True
    return tools.propose(_reader(), now, date.fromtimestamp(now), _bands(),
                         offer_compensation=not meal_requested and args.get('dry_run') is not True,
                         meal_requested=meal_requested)


def _priorities(args, now):
    return tools.priorities(_reader(), now, date.fromtimestamp(now))


def _schedule(args, now):
    return tools.schedule(_reader(), now)


def _habit_next(args, now):
    return tools.habit_next(state_dir(), now, date.fromtimestamp(now))


def _skill_tree(args, now):
    return tools.skill_tree(state_dir(), now, date.fromtimestamp(now))


def _loop(args, now):
    return tools.loop(state_dir(), now, date.fromtimestamp(now))


def _focus_safe(args, now):
    return focus_safe.tool(now)


def _experiment(args, now):
    return tools.experiment(state_dir(), now, date.fromtimestamp(now), raw=card.raw_in_prompt(os.environ))


def _result_tier(args, now):
    return result_tier.tool()


def _predict_label(text: str) -> dict:
    clean = " ".join(w for w in str(text or "ready").replace("_", " ").split() if not any(c.isdigit() for c in w))
    return {"label": clean or "ready", "tier": "T1", "modality": "derived"}


def _now(args, now):
    st = state_dir()
    store = predict_store.PredictStore(st, os.environ)
    refresh = bool(args.get("refresh"))
    surface = args.get("surface") or "phone"
    pkt = store.read_now() if not refresh else {}
    if not pkt:
        ctx, _kb, _asks, _prop = predict_prepare.build_context(
            st, now, event_kind="tool_now", surface=surface, at_boundary=True,
            recent_intents=store.recent_intents(k=2), env=os.environ, bands=_bands(),
        )
        pred = store.predict_topk(ctx, top_k=3)
        cache = store.read_prepare_cache()
        pkt = predict_prepare.build_now_packet(ctx, pred, cache, now=now, mode=predict_store.predict_mode(env=os.environ))
        if refresh:
            pkt = store.write_now(pkt)
    protected = bool(pkt.get("flow_protected"))
    lab = "flow protected stay quiet" if protected else f"limitless now {pkt.get('mode') or 'off'}"
    return {
        "value": pkt,
        "modality": "derived",
        "age_h": None,
        "evidence_tier": "indirect",
        "label": _predict_label(lab),
    }


def _predict(args, now):
    st = state_dir()
    store = predict_store.PredictStore(st, os.environ)
    surface = args.get("surface") or "phone"
    do_prepare = bool(args.get("prepare"))
    do_ripple = bool(args.get("publish_ripple"))
    do_train = bool(args.get("train"))
    do_sanity = bool(args.get("sanity_check"))
    preview_push = bool(args.get("preview_phone_push"))
    force_ripple = bool(args.get("force_ripple"))
    mode = predict_store.predict_mode(env=os.environ)

    trained = store.retrain(now=now) if do_train else None
    if do_prepare or do_ripple:
        res = predict_prepare.run_cycle(
            st,
            now=now,
            event_kind="tool_predict",
            surface=surface,
            at_boundary=True,
            do_prepare=True,
            publish_ripple_fn=(
                (lambda **kw: predict_ripple.publish_now_card(**dict(kw, force=force_ripple)))
                if do_ripple else None
            ),
            env=os.environ,
            bands=_bands(),
        )
        now_pkt = res["now"]
        pred = res["prediction"]
        cache = res["prepare_cache"]
        ripple_out = res["ripple"]
    else:
        ctx, _kb, _asks, _prop = predict_prepare.build_context(
            st, now, event_kind="tool_predict", surface=surface, at_boundary=True,
            recent_intents=store.recent_intents(k=2), env=os.environ, bands=_bands(),
        )
        pred = store.predict_topk(ctx, top_k=3)
        cache = store.read_prepare_cache()
        now_pkt = store.read_now() or predict_prepare.build_now_packet(ctx, pred, cache, now=now, mode=mode)
        ripple_out = None

    sanity = predict_sanity.run_sanity_check(st, now=now, env=os.environ) if do_sanity else None
    phone_push = None
    if preview_push:
        art = store.active_prepared(now=now)
        if art is None:
            items = cache.get("items") if isinstance(cache, dict) else {}
            top_i = pred.get("top_intent")
            if isinstance(items, dict) and top_i in items:
                art = dict(items[top_i], prediction_id=pred.get("prediction_id"))
        phone_push = predict_push.evaluate_phone_nudge(
            store=store,
            now_packet=now_pkt,
            prediction=pred,
            artifact=art,
            now=now,
            env=os.environ,
            dry_run=True,
        )

    top_intent = pred.get("top_intent") or "stay_silent"
    val = {
        "mode": mode,
        "commit_execute": predict_store.commit_execute_enabled(env=os.environ),
        "phone_push_enabled": predict_store.phone_push_enabled(env=os.environ),
        "prediction": {k: pred[k] for k in ("prediction_id", "source", "top_intent", "top_p",
                                            "surface_allowed", "surface_threshold", "silence_reason", "topk")},
        "prepared": cache.get("items") if isinstance(cache, dict) else {},
        "abab": store.abab_summary(),
        "trained": trained,
        "ripple": ripple_out,
        "phone_push": phone_push,
        "sanity": sanity,
    }
    label_word = (
        ("sanity check ok" if sanity["ok"] else "sanity check needs attention")
        if sanity is not None else top_intent
    )
    return {
        "value": val,
        "modality": "derived",
        "age_h": None,
        "evidence_tier": "indirect",
        "label": _predict_label(label_word),
    }


def _predict_feedback(args, now):
    st = state_dir()
    store = predict_store.PredictStore(st, os.environ)
    pred_id = args.get("prediction_id")
    outcome = args.get("outcome")
    latency_ms = args.get("latency_ms")
    if outcome is not None:
        if not isinstance(pred_id, str) or not pred_id.strip():
            now_pkt = store.read_now()
            active = now_pkt.get("active_prediction") if isinstance(now_pkt.get("active_prediction"), dict) else {}
            pred_id = active.get("prediction_id") or "unknown"
        fb = store.record_feedback(ts=now, prediction_id=str(pred_id), outcome=str(outcome), latency_ms=latency_ms)
        if args.get("retrain"):
            fb["retrained"] = store.retrain(now=now)
        fb["abab"] = store.abab_summary()
        return {
            "value": fb,
            "modality": "derived",
            "age_h": None,
            "evidence_tier": "direct",
            "label": _predict_label(f"feedback {outcome}"),
        }
    summary = store.abab_summary()
    cal_status = (summary.get("calibration") or {}).get("status") or "uncalibrated"
    return {
        "value": summary,
        "modality": "derived",
        "age_h": None,
        "evidence_tier": "indirect",
        "label": _predict_label(f"calibration {cal_status}"),
    }


def _card_view(args, now):
    kind = args.get("kind", "state")
    return card_view.view(state_dir(), now, date.fromtimestamp(now), kind if isinstance(kind, str) else "",
                          bands=_bands(), labeler=labeler.from_config())


def _handler(fn: Callable, name: str = "") -> Callable:
    def handler(args: dict, **kwargs) -> str:
        try:
            now = time.time()
            env = tools.labeled(fn(args if isinstance(args, dict) else {}, now))
            # every labeled result is audited; a digit-bearing label without the opt-in is dropped
            env = tier_audit.audit_result(f"tool:{name or handler.__name__}", env,
                                          card.raw_in_prompt(os.environ), now=now)
        except Exception as exc:  # the handler contract: report, never raise into the agent loop
            env = missing(f"{type(exc).__name__}: {exc}")
        return json.dumps(env, ensure_ascii=False)
    handler.__name__ = fn.__name__.lstrip("_")
    return handler


def _schema(name: str, description: str, properties=None, required=()) -> dict:
    params = {"type": "object", "properties": properties or {}}
    if required:
        params["required"] = list(required)
    return {"name": name, "description": f"{description} {_ENVELOPE}", "parameters": params}


TOOLS = {
    "limitless_status": (_schema(
        "limitless_status",
        "Freshness of each Limitless input (wearable, phone, scale, ...): its age in hours, which inputs "
        "are not recording (over a day old or down) and when the pipeline last ran. `delivery` says in words "
        "when phone pushes are not reaching the person (the push sender profile is missing, or the last pushes "
        "failed to send); its value is null when no push outage is known."), _status, "📡"),
    "limitless_state": (_schema(
        "limitless_state",
        "Today's state card: decision window, sleep and readiness as coarse labels with their modality, "
        "this week's habit, inputs that are not recording and whether the person wrote to an agent recently "
        "(from every configured session DB). Labels only, no advice."), _state, "🧭"),
    "limitless_window": (_schema(
        "limitless_window",
        "The current decision window: peak, trough, anytime, asleep or unknown, inferred from state "
        "events (phone Sleep mode, the wake event, the last unlock), never from the clock. Ask for "
        "decisions in peak, reviews in trough; capture works anytime. `asks` plans the queue of asks waiting on "
        "the person (LIMITLESS_ASKS or config asks_path): deliver, hold and fold counts and a plain label "
        "(one decision ready, decisions waiting, nothing waiting); at most one decision per peak window, a "
        "focus block holds all but urgent asks. It only reads the queue: nothing is sent. `post_wake_peak` says "
        "whether the stretch right after the detected wake event (config post_wake_peak_h, default two hours; "
        "wording, not a target) is open, in use (a focus block started inside it), closed or unknown (no wake "
        "seen), in T1 words; while it is open the person's pre-planned task fits now. Cued by the wake event, "
        "never a clock time."), _window, "🪟"),
    "limitless_habit": (_schema(
        "limitless_habit",
        "This week's one habit, its 2-minute start and the check-ins so far (Done, No, Skipped), plus "
        "\"N of M logged days\". A 1-tap answer beats the phone sync's met/missed; a day with neither is "
        "unlogged, never a No, and stays out of M. phone_hint (seen, not seen or unknown; a proxy) says whether "
        "the phone saw a feed app in the first hour after the latest wake: a hint, never the answer. "
        "`target` is the weekly target so far (Done days toward most days of the week; No, Skipped and "
        "unlogged days never reduce it and nothing resets), labelled not started, on the way or target "
        "reached this week. "
        "With `start` it starts this week's one habit instead: "
        "pass `confirm: true` only after the person said yes to that habit in this turn; without it nothing "
        "is written and the result says what would happen. A running week is never replaced. "
        "`stop_rule` (only with `start`) is the keep-or-drop rule the person picked for the week from the "
        "list; it only suggests at the week review, the person's Keep or Drop decides. "
        "`prediction` shows a prediction locked for the week and its receipt when present. With `predict` it "
        "locks one prediction for the week before its check-ins (`metric` logged with `direction` "
        "\"at_least k of m\", or sleep_h / readiness with up or down); with `receipt` it judges the locked "
        "prediction after day seven: supports, contradicts or inconclusive. Both write only with "
        "`confirm: true` after the person said yes in this turn; a locked prediction or receipt is never "
        "rewritten.",
        {"start": {"type": "string", "description": "The habit to start this week, in the person's words. "
                                                    "Only after the person asked to start a habit."},
         "stop_rule": {"type": "string", "enum": list(stop_rule.RULES),
                       "description": "With start: the stop rule the person picked, "
                                      + "; ".join(f"{k}: {v}" for k, v in stop_rule.RULES.items())
                                      + ". Leave it out when they picked none."},
         "predict": {"type": "string", "description": "The person's prediction for this habit week, in "
                                                      "their words. Only when they asked to lock one."},
         "metric": {"type": "string", "enum": ["logged", "sleep_h", "readiness"],
                    "description": "What the prediction is about: logged (N of M logged days, the default) "
                                   "or a named state metric."},
         "direction": {"type": "string", "description": "For logged: \"at_least k of m\"; for a state "
                                                        "metric: up or down against the week before."},
         "falsifier": {"type": "string", "description": "With predict, optional: the person's own words for \
what result would show the prediction is wrong. Leave it out when they stated none."},
         "lag_days": {"type": "integer", "enum": list(_PREDICTION_LAGS),
                      "description": "With predict and a state metric, optional: judge the outcome on the seven \
days that many days after the habit week's start (0, the default, is the habit week itself), for effects that \
show late; the receipt is pending until then."},
         "receipt": {"type": "boolean", "description": "true to judge the locked prediction after day seven."},
         "confirm": {"type": "boolean", "description": "true only when the person said yes to starting "
                                                      "this habit, locking this prediction or writing this "
                                                      "receipt in this turn; otherwise leave it out."}}),
        _habit, "🌱"),
    "limitless_habit_next": (_schema(
        "limitless_habit_next",
        "The next habit to offer from the short habit catalogue (docs/habit-catalogue.md: foundation first, \
easiest first, at most eight), for when a week ended with Drop or before the first week: the first habit not \
kept and not running; a dropped habit comes back only after every other one was tried; null with a plain reason \
when every habit is kept or running. The value is {id, name, cue (an event, never a clock time), start (a \
two-minute first step)}; modality derived, age_h null, evidence_tier that of the newest self-reported decision \
used (none before any week was decided); a digit-free T1 label. It only suggests: offer it once, and start it \
only after the person says start habit, through limitless_habit start with confirm. One habit a week; no \
streak, no score. Read-only; nothing is written, sent or started."), _habit_next, "🪜"),
    "limitless_loop": (_schema(
        "limitless_loop",
        "The closed loop of the last few habit weeks, newest first, one row per week written after the person \
replied Keep or Drop to the week review: the habit, whether a prediction was locked, the outcome (the receipt's \
verdict: supports, contradicts or inconclusive, with the receipt's own modality; missing when there was none), \
what the stop rule picked at the week's start said (keep it, drop it, your call; it only suggested) and the \
person's decision (kept or dropped, self-reported). `strength`, beside the envelope, is how strong the newest \
week's habit claim is on the evidence ladder in words (measured, derived, association, preregistered: one \
locked week supported it, repeated: separate locked weeks did; replicated only with an outside source). Words \
only: no score, no streak, no advice. Read-only; nothing is written or sent."), _loop, "🔁"),
    "limitless_experiment": (_schema(
        "limitless_experiment",
        "The N-of-1 habit experiments in the prediction ledger, in plain words. `current` is the newest locked \
prediction with no receipt yet: running (its habit week is on), waiting with its outcome pending (judged later, \
when a lag of a week or two weeks after the habit week was set) or ready to judge, whether the person stated a \
falsifier (what result would show it wrong) and the lagged span; else no experiment locked or no experiment \
running. `past` lists the other weeks newest first as {week_of, verdict (supports, contradicts, inconclusive; \
pending or not judged without a receipt), falsifier_stated}. Modality derived; a digit-free T1 label. The \
prediction and falsifier text are the person's own words and need the person's raw opt-in. It only suggests: \
lock a prediction only through limitless_habit predict and write a receipt only through limitless_habit \
receipt, each with the person's yes. `strength`, beside the envelope once anything is locked, is how strong \
the newest prediction's habit claim is on the evidence ladder in words (preregistered: one locked week supported \
it; repeated: separate locked weeks did; a contradicted or inconclusive week never climbs). Habits only; no \
score, no streak. Read-only; nothing is written or sent."), _experiment, "🧪"),
    "limitless_scorecard": (_schema(
        "limitless_scorecard",
        "The north-star scorecard block for the weekly review: at most 5 plain lines with the green, amber "
        "and red counts, whether every criterion has been green for 4 weeks, and the three criteria furthest "
        "from green. Counts only: it never says the north star is met. Read from the hand-kept scorecard "
        "table (self-reported). `measured` beside it says what code measured for row one (loop uptime, the "
        "uptime audit), row two (delivery, the delivery audit), row three (habit loop, the weekly Keep or Drop "
        "loop rows), row four (evidence loop, locked predictions with a judged receipt) and row seven (privacy, "
        "the tier audit log) in words with a goal of met, not met or unknown, and a `note` when the hand "
        "status is green but the measurement says not met. It never "
        "changes a status."), _scorecard, "🎯"),
    "limitless_capture": (_schema(
        "limitless_capture",
        "Record one thought, idea or to-do for later triage by appending it to the capture log. It only "
        "records: do not start, plan or delegate the captured item. With `kind: explain_back` it records the "
        "person's answer to the state card's explain-back offer, verbatim (Later or a bare Voice tap records "
        "nothing); never grade the answer and never ask a follow-up about it. With `kind: feynman` it records "
        "the answer to a Feynman prompt (a line starting \"Feynman:\") the same way; its \"I could not explain X\" "
        "phrases come back later as relearn prompts.",
        {"text": {"type": "string", "description": "The captured text, verbatim."},
         "kind": {"type": "string", "enum": [explain_back.KIND, feynman.KIND],
                  "description": "explain_back only for an answer to the explain-back offer, feynman only for an "
                                 "answer to a Feynman prompt; leave it out otherwise."}}, ["text"]),
        _capture, "📝"),
    "limitless_meal_draft": (_schema(
        "limitless_meal_draft",
        "Draft one meal the person says they ate, so they can confirm it with one tap in their meal app. It "
        "only drafts: it never logs a meal, never estimates calories (the app reads the words on the phone) and "
        "never says the meal is in the diary. Pass their words verbatim. The same meal typed into the app and "
        "said here becomes one draft. `action` list says how many drafts wait to go to the phone; flush retries "
        "delivery.",
        {"text": {"type": "string", "description": "What was eaten, in the person's words."},
         "meal": {"type": "string", "enum": list(meal_intake.MEALS), "description": "Only when they said which."},
         "action": {"type": "string", "enum": list(meal_intake.ACTIONS)}}),
        _meal_draft, "🍽️"),
    "limitless_catchup": (_schema(
        "limitless_catchup",
        "A short catch-up since the person last wrote to an agent: at most 5 plain lines, TLDR first with at \
most one next step, then inputs not recording, the habit week, messages sent and captures saved while away \
(none, one, a few, many; unknown when the source is missing) and asks waiting. The label says away (gap \
over catchup_after_h, default a day) or not away. Read-only; nothing is sent."), _catchup, "🧳"),
    "limitless_body": (_schema(
        "limitless_body",
        "The body fat trend from the body-composition file (config body_file): the median of the last two \
weeks against the two weeks before, in plain words: trending down, flat or up (calibrated or uncalibrated \
estimate, or calibrated against reference scans when the file holds them), or not enough measurements. Counts and the label only; raw numbers need the person's raw opt-in. \
A direction only: no score, no goal, no advice. Read-only; nothing is sent."), _body, "⚖️"),
    "limitless_overnight": (_schema(
        "limitless_overnight",
        "The overnight work queue (config work_queue_dir): how many tasks are running and queued, and how \
many finished (done or failed) since the latest wind-down, with a plain label (none, one, a few, many). \
Counts only: task names never appear. Read-only; nothing is sent."), _overnight, "🌙"),
    "limitless_rides": (_schema(
        "limitless_rides",
        "Bike rides from the exercise-session export (config rides_file; kinds in ride_kinds): rides in the \
last seven days against the seven before, in plain words: rides this week none, one, two or a few, and the \
same as, more than or fewer than last week. Counts and the label only; total minutes need the person's raw \
opt-in; heart rate and power are never read. A week with no ride is none, never missed: no target, no streak, \
no score, no advice. Read-only; nothing is sent."), _rides, "🚲"),
    "limitless_anki": (_schema(
        "limitless_anki",
        "Anki reviews this week, measured from Anki's own review log (config anki_collection or LIMITLESS_ANKI; \
none by default), in plain words: no reviews this week, some reviews this week or reviewed most days this week \
(days with a review out of the days so far; wording, not a target). This week is the running habit week, else \
the last seven days. The label only; the raw count needs the person's raw opt-in. Unknown (no collection set, \
locked or unreadable) is never zero. No streak, no target, no clock-time rule: reviews fit a trough window. \
Read-only: the collection is never written; nothing is sent."), _anki, "🗂️"),
    "limitless_sleep": (_schema(
        "limitless_sleep",
        "Sleep over the last seven nights from two sources kept apart: the wearable's nightly summary (config \
sleep_file) and a phone proxy (the longest screen-off gap that starts in the evening half of the day), each \
with its modality and age. Plain words: wearable on most, some or no nights, and whether the phone proxy says \
about the same, shorter or longer. Counts and the label only; per-night minutes need the person's raw opt-in. \
measured only when the wearable covers the newest night, else proxy; a night with neither is unknown, never \
zero. regularity says how regular sleep times have been over two weeks, the source named: sleep times steady, \
vary a lot, drifting later or drifting earlier, or unknown with too few nights; never a clock time. A quiet \
phone is not a sleep measure. Optional MOVA timing is imported separately. No target, no advice. Read-only; nothing is sent."), _sleep, "😴"),
    "limitless_sleep_coverage": (_schema(
        "limitless_sleep_coverage",
        "On how many of the last four weeks of nights (config sleep_coverage_days) the wearable recorded sleep \
(config sleep_file), beside the nights only the phone estimate covers (a quiet phone, never counted as wearable) \
and the nights with no sleep data at all, and whether the wearable goal (wearable sleep on the share of nights in \
config sleep_coverage_target, else four nights in five) was met, in plain words such as wearable sleep on few \
nights, phone estimate on most nights; wearable goal not met. Demo and sample rows never count. A night with no \
data is unknown, never zero, and never counts for the goal. The words only; the counts need the person's raw \
opt-in. No sleep file set or a missing one is no value with the reason. No target advice, no clock time. \
Read-only; nothing is written or sent."), _sleep_coverage, "🛏️"),
    "limitless_sleep_debt": (_schema(
        "limitless_sleep_debt",
        "Sleep debt in one word: the last three nights against the person's own usual night (the median of the \
fourteen nights before them), from the same two sources as limitless_sleep: the wearable night first, the phone \
proxy only for a date the wearable missed. Plain words: little sleep debt, some sleep debt or a lot of sleep debt, \
with (phone estimate) when any night used is a phone night; unknown: too few nights when there are not enough \
nights. A missing night is unknown, never zero. The thresholds are shares of the person's own usual night, not a \
norm. The label only; minutes and night counts need the person's raw opt-in. No target, no advice, no clock \
time. Read-only; nothing is written or sent."), _sleep_debt, "🛌"),
    "limitless_naps": (_schema(
        "limitless_naps",
        "Yesterday's naps from phone Sleep mode (on, then off): a Sleep-mode period shorter than config nap_max_h \
(default two hours) that is not the longest sleep of its day. Plain words: naps yesterday: none, one short nap or \
a few short naps, with close to the night when a nap ended within config nap_near_night_h (default four hours; \
wording only) of the night's start; unknown when Sleep mode did not change yesterday, never none. A proxy: Sleep \
mode is a phone switch, not a sleep sensor. The words only; start and end times need the person's raw opt-in. \
Observation only: no target, no streak, no advice on when or how long to nap. Read-only; nothing is written, \
sent or switched."), _naps, "💤"),
    "limitless_outages": (_schema(
        "limitless_outages",
        "Which inputs stopped recording, in plain words: not recording: <names> (since about <age in words>), \
or every input is recording; off when config input_outage is false. Not recording is limitless_status's rule \
(over a day old, or down); config outage_ignore names inputs never listed. Modality derived. The wake brief says \
each outage once, with the hint from config outage_hints; this tool lists every current outage. The plugin never \
restarts, kills or starts anything: suggest the hint and let the person decide. Read-only; nothing is written, \
marked or sent."), _outages, "🔌"),
    "limitless_presleep_hr": (_schema(
        "limitless_presleep_hr",
        "The heart rate before sleep on the newest wearable night (config presleep_hr_file: one row per night \
from the wearable's export), against the median of the fourteen wearable nights before it, in plain words: \
lower than usual, about usual or higher than usual (wearable). Wearable rows only: a phone row is never used \
and a missing night is never zero or filled in. Unknown with a plain reason when there is no wearable reading, \
fewer than five earlier wearable nights, or the newest is more than a day and a half old. The label only; the \
beats per minute need the person's raw opt-in. Observation only: no advice, no target, no score, no clock \
time. Read-only; nothing is written or sent."), _presleep_hr, "🫀"),
    "limitless_breathing": (_schema(
        "limitless_breathing",
        "Whether the wind-down line in the bedtime (MIQ) message offers slow breathing in the person's own app \
(config wind_down_breathing_link: a URL or app deep link, off by default; one more choice inside the same line, \
never a push of its own) and whether live heart data backs it: with live heart data only while the wearable \
input is recording (the limitless_status rule), else without heart data. The value is {link_set, heart_data, \
link}; link is the link itself only with the person's raw opt-in, otherwise a link is set. Modality derived, \
age_h the wearable input's age, a digit-free T1 label. It only suggests: never a breath count, pace, heart rate \
or heart rate variability, no clock time, no advice. Read-only; nothing is written, opened or sent."),
        _breathing, "🌬️"),
    "limitless_quiet": (_schema(
        "limitless_quiet",
        "Whether pushes to the person's phone are muted now: mode on, off (until they reply on), quiet \
tonight (until they wake up) or snoozed (until they write again), whether a push would be dropped and the \
plain reason, with a label. The person sets it with one whole-message reply (quiet, quiet tonight, snooze, \
on); there are no clock times or durations. Read-only; nothing is written or sent."), _quiet, "🔕"),
    "limitless_autonomy": (_schema(
        "limitless_autonomy",
        "Whether the owner is asleep and the agent is autonomous, from phone Sleep mode: state autonomous \
(Sleep mode on, not left on, began within one night), normal (off, left on or older than a night) or unknown (no \
Sleep mode file); source push (the phone pushed it) or poller; since, when the activation began; and line, the \
card line every turn carries while autonomous. Autonomous means: decide reversible steps without asking, park \
material asks (money, secrets, sudo, deletes outside sandboxes, pushing to main, posting as the owner) for the \
wake brief, never approve them. Read-only; nothing is written, and no config, approval or toolset changes."),
        _autonomy, "🌙"),
    "limitless_night_queue": (_schema(
        "limitless_night_queue",
        "The night queue: the owner's ordered list of what to work on while they sleep, in their own words. \
action list (default, read-only): the items top first, and when the queue is empty the fallback, \
limitless_priorities' first unmet outcome. add {text, position?}: add the owner's words verbatim (position is \
one-based, the end by default). move {id, position}: reorder. drop {id}: remove. Every write needs confirm true: \
the owner telling you what to focus on tonight is that yes; never add your own ideas. When Sleep mode turns on, \
one Night run card for tek carries the queue in this order.",
        {"action": {"type": "string", "enum": list(night_queue.ACTIONS)},
         "text": {"type": "string", "description": "add: the owner's words, verbatim"},
         "position": {"type": "integer", "description": "add/move: one-based place in the queue, top is one"},
         "id": {"type": "string", "description": "move/drop: the item id from list"},
         "confirm": {"type": "boolean", "description": "true only with the owner's yes in this turn"}}),
        _night_queue, "🗒️"),
    "limitless_meal": (_schema(
        "limitless_meal",
        "One meal that fits now, from the recipe pool (Mealie at config meal_mealie_url, else its cache, else \
config meal_recipes_file, else the canonical 25-recipe Blueprint + Blue Zones corpus), scored with two sliders: \
lazy (0 up for cooking .. 1 very lazy: the effort budget) and health (0 comfort first .. 1 health first). Every \
recipe has health (Blueprint + Blue Zones food rules over its ingredients: beans, greens, nuts, whole grain, olive \
oil, plant share, processing, added sugar; a proxy, never measured), taste (from the person's own taps only), \
comfort and effort. A pick always keeps the realistic floor and the week's Blue Zones line: comfort is budgeted, \
not banned. action pick (default): the one meal, two alternatives and the offer line with its reply (Ate it / \
Swapped / Skipped). action tap {recipe, tap ate|swapped|skipped, swapped_to?, confirm}: records the person's own \
tap, which updates taste; write only with confirm true from the person's tap in this turn. action week: one meal \
per day for seven days at these sliders and whether the week stays on the line. Offer it only at a meal event \
(waking, the end of a focus block), never on a clock and never inside a focus block. Food only: never a \
supplement, medicine or amount to take, never a diagnosis. Scores only under the raw opt-in.",
        {"action": {"type": "string", "enum": list(meal.ACTIONS)},
         "lazy": {"type": "number", "description": "0 up for cooking .. 1 very lazy (default 0.5)"},
         "health": {"type": "number", "description": "0 comfort first .. 1 health first (default 0.5)"},
         "recipe": {"type": "string", "description": "tap: the offered meal's name or slug"},
         "tap": {"type": "string", "enum": list(meal.TAPS)},
         "swapped_to": {"type": "string", "description": "tap swapped: what was eaten instead, when in the pool"},
         "confirm": {"type": "boolean", "description": "tap: true only with the person's own tap in this turn"}}),
        _meal, "🥗"),
    "limitless_blocks": (_schema(
        "limitless_blocks",
        "Deep-work focus blocks from app activity (the ActivityWatch DB; work apps in config flow_work_apps): \
whether the person is in a long block now (past break_after_min), between blocks, or unknown, with how many \
blocks and long blocks the last day had. A proxy: app activity, not attention. No work apps or no data is \
unknown, never zero. No score, no target; the only suggestion anywhere is a short break after a long block, \
sent by the break nudge job, never by this tool. Read-only; nothing is written or sent."), _blocks, "⏳"),
    "limitless_flow_metrics": (_schema(
        "limitless_flow_metrics",
        "How broken up the person's work was over the last seven days, from observed app activity (the \
ActivityWatch DB; work apps in config flow_work_apps): how often the foreground switched from a work app to \
another app per work hour, the share of work time in blocks of at least break_after_min, and how soon work \
resumed after such a switch, in plain words: work stayed in long blocks, work was broken up, mixed, or \
unknown with the reason. A proxy (evidence_tier observed-activity): app activity, not attention or output; no \
score, no target. Counts and the words only; the numbers need the person's raw opt-in. No work apps or no data \
is unknown, never zero. Read-only; nothing is written or sent."), _flow_metrics, "🧩"),
    "limitless_flow_ledger": (_schema(
        "limitless_flow_ledger",
        "Yesterday's deep-work ledger from observed app activity (the ActivityWatch DB; work apps in config \
flow_work_apps, feed apps in feed_apps): the long focus blocks (at least break_after_min), whether a feed app was \
in the foreground inside each (a feed leak), and how many work-queue items landed (done that day, config \
work_queue_dir), in plain words such as two long blocks, one with a feed leak; three items landed, or no long \
blocks. Unknown with the reason when no work apps are set, there is no app activity for the day, or the day is \
not over. Observed app activity (modality observed), not attention or output: no score, no productivity \
measure, no ranking, no target, no advice. The words only; block times and app names need the person's raw \
opt-in, and work-queue file names never appear. Read-only; nothing is written or sent."), _flow_ledger, "📒"),
    "limitless_feed_reflex": (_schema(
        "limitless_feed_reflex",
        "The unlock-to-feed reflex over the last seven days, from the phone's ActivityWatch DB (unlocks and \
app-in-foreground rows; feed apps in config feed_apps): how often a feed app was the first thing opened after \
unlocking the phone, within config feed_reflex_gap_s (a short gap, a duration, never a clock time). A non-feed \
app first, an app opened after the gap and desktop rows never count. Plain words: a feed was often, sometimes or \
rarely the first thing opened after unlocking; unknown with the reason when no feed apps are set, there is no \
DB or unlock, or there are too few unlocks to say (never zero). The thresholds (feed_reflex_often_share, \
feed_reflex_rarely_share, feed_reflex_min_unlocks) are shares of the person's own unlocks and change the \
wording only. A proxy: an app opened first is not a feed read. The words only; the counts need the person's \
raw opt-in. It never blocks, closes or delays an app: it only observes, and the person decides. No score, no \
streak, no target. Read-only; nothing is written or sent."), _feed_reflex, "🔓"),
    "limitless_app_candidates": (_schema(
        "limitless_app_candidates",
        "Proposes the person's work-app and feed-app lists (config flow_work_apps and feed_apps, which the \
focus blocks, flow metrics, flow week, break nudge and feed reflex need) from the last seven days of observed app \
time in the phone's and the desktop's ActivityWatch (either is enough): time per app, split by a small built-in \
map of well-known apps (feeds such as Instagram, TikTok, X, Reddit, YouTube; work such as code editors, \
terminals, GitHub; browsers are ambiguous and never work by default). Apps already in config are kept, never \
dropped; up to config app_candidates_max new apps per list. The value is {label, work, feed} in words such as \
work and feed app lists proposed, three apps, one kept; unknown with the reason when no source is set or \
readable, or there is too little app activity (never empty lists). App names are the person's own data: the \
ready-to-send reply (work apps: A, B and feed apps: C, D) and the lists need the raw opt-in; offer the reply \
for the person to send back. A proxy: an app in the foreground is not work. It only suggests: it never writes \
config or any file and never sends."), _app_candidates, "🗂️"),
    "limitless_ideas": (_schema(
        "limitless_ideas",
        "The idea ledger's last seven days (config idea_ledger: the one record every capture lands in, appended \
by limitless-ledger-append): how many ideas were recorded and whether the person has triaged them, in plain \
words such as a few new ideas this week, none triaged. Self-reported. The words only; the counts and the idea \
text need the person's raw opt-in. No ledger set is no value with the reason. It never triages, ranks or \
starts an idea: the person triages in a review. Read-only; nothing is written or sent."), _ideas, "💡"),
    "limitless_delivery": (_schema(
        "limitless_delivery",
        "Whether the pushes stayed useful over the last seven days, read from kevin-push's own log (config \
push_log): within the push limit every day or over it on some days (config push_cap, else the send gate's own \
cap), whether the wake brief reached the person on the wake days, and whether every delivered push had a reply \
line, in plain words. Only real Telegram deliveries count; held, folded, dropped and log-only rows never do, and \
a day with no log row is unknown, not zero. The words only; the counts need the person's raw opt-in. No push \
log set is no value with the reason. Read-only; nothing is written or sent."), _delivery, "📬"),
    "limitless_missed_brief": (_schema(
        "limitless_missed_brief",
        "Today's wake brief when it never reached the person's phone (the state card then says Today's wake \
brief did not reach your phone; ask me for it.): the brief text as kevin-push logged it (config push_log) and why \
it was not delivered in words (held while Sleep mode was on, refused by the send gate, not sent: the sender \
profile is missing, ...). Offered only when today is a wake day, no wake brief was delivered today (the delivery \
audit's rule) and the brief is no older than the wake job's stale_after_s; a brief from an earlier day is never \
offered. Every digit in the text is masked unless the person's raw opt-in is set. Value null with the reason in \
words when nothing is missed. Show it when the person asks for it. Read-only: the brief is never marked sent \
and nothing is sent."), _missed_brief, "📭"),
    "limitless_uptime": (_schema(
        "limitless_uptime",
        "Whether the inputs stayed fresh day by day over the last four weeks (config uptime_days), read from the \
sync's own run log: each input fresh every day, most days or stale all month, and whether the uptime goal \
(every input fresh on the share of days in config uptime_target, else nineteen days in twenty) was met, in \
plain words. A run that does not name its stale inputs is unknown, never fresh, and a day with no such run is \
unknown, not fresh and not stale; inputs in config outage_ignore are left out. The words only; the counts need the person's raw opt-in. No run log is no value with \
the reason. Read-only; nothing is written, restarted or sent."), _uptime, "🩺"),
    "limitless_phase": (_schema(
        "limitless_phase",
        "The part of the day the person is in, in plain words, from the wake event (phone Sleep mode going \
off), never a clock time: just woke (the first short span after the wake event, config phase_light_h: a good \
time for outdoor light), day, evening (once the wind-down event has happened), asleep (Sleep mode is on) or \
unknown (no wake event yet). A circadian posture file (config posture_file or LIMITLESS_POSTURE) is used only \
when it is fresher than the wake event and names one of these phases; otherwise it is ignored and \
posture_ignored says why. Modality derived (posture file) or proxy (wake event). No clock time, no target \
bedtime, no light dose or supplement advice. Read-only; nothing is written, sent or scheduled."), _phase, "🌅"),
    "limitless_explain_back": (_schema(
        "limitless_explain_back",
        "The one optional explain-back offer (the state card's \"Explain back: say what landed in one breath. \
Reply: Voice / Later\", only in a trough after work landed, at most once per wake event): whether it was offered \
for the latest wake and how many answers the last seven days hold, in plain words such as two this week. \
Self-reported. The words only; the answers' text needs the person's raw opt-in. It is a suggestion: never grade \
an answer, never ask a follow-up of your own, no score, no streak; a skipped offer is not logged. Read-only; \
nothing is written or sent."), _explain_back, "🗣️"),
    "limitless_feynman": (_schema(
        "limitless_feynman",
        "The Feynman push: one short intuition prompt (guess the idea before reading, how could you have come up \
with it, explain it simply and find the gap, change one part, re-solve from memory) that rides the wake brief, the \
explain-back offer and the bedtime question, on the person's own topics from local config. Returns this week's \
wake prompts and the open gaps (things the person said they could not explain, re-asked one, three and seven days \
later) in words, and coach_today: the pushed coach's prompts this wake day (pretest, explain-back, re-derive, \
night replay; at most four). A gap's words only with the raw opt-in. Never grade an answer or ask a follow-up; save an answer \
with limitless_capture kind feynman. No score, no streak. Read-only; nothing is written or sent."), _feynman, "🧠"),
    "limitless_palace": (_schema(
        "limitless_palace",
        "Whether the one optional memory palace offer fits now, in plain words: off (config palace_link is not \
set: no memory palace link set), fits now (a trough window, awake, no focus block or focused mode, pushes not \
muted, no Anki offer on the card in this trough and no palace offer yet since the wake; then line is the state \
card's offer, a short walk in the person's own memory-palace app with their link) or not now with the reason in \
words. Modality derived. The plugin only offers the link: it never runs the walk, counts walks or keeps a score \
or streak, and has no push or job of its own. Offer it only when it says fits now, at most once, and ask first. \
Read-only; nothing is written, marked or sent."), _palace, "🏛️"),
    "limitless_priorities": (_schema(
        "limitless_priorities",
        "The first outcome to work on, in words. Sleep always comes first when short or unmeasured. "
        "Returns the goals, ordered layers, verdicts with evidence, bottleneck and one line. "
        "Unknown means measure first. No raw data, dosing advice, writes or sends."), _priorities, "🧭"),
    "limitless_propose": (_schema(
        "limitless_propose",
        "The one small thing that fits now, from a short rule table the person can read (docs/propose.md), \
or NO_SUGGESTION when nothing clearly fits; doing nothing is the default. First match wins: asleep, quiet \
(off, quiet tonight, snoozed), a focus block or focused mode give NO_SUGGESTION; then an open post-wake peak \
with a peak ask waiting (decide the one waiting ask). Then the outcome priority gate holds higher-layer offers. \
Otherwise, a trough window with an Anki collection set (a short \
Anki review), a trough window with no Anki collection and a memory palace link set (a short memory palace walk), \
a running habit week with today unanswered (answer today's habit check-in). Unknown labels \
never trigger a rule; no rule uses a clock time. The value is {action, because, rule_id, evidence (the label \
names used), note}, digit-free; modality derived, evidence_tier the weakest of the labels used. It only \
suggests: the agent must ask the person before doing anything. A compensation note is offered once per \
priority per week; read that note once without adding amounts or inferring causation. Nothing is sent, \
scheduled or started. When the person explicitly asks for a meal, meal_requested can opt into one meal \
label between focus blocks after the priority gate. dry_run prevents recording a compensation note.",
        {"meal_requested": {"type": "boolean"}, "dry_run": {"type": "boolean"}}), _propose, "🪶"),
    "limitless_schedule": (_schema(
        "limitless_schedule",
        "Every recurring Limitless job (wake brief, back from nap, the bedtime question, the habit check-in, \
the week review, the break nudge) as one Hermes schedule card: the event that wakes it (never a clock time), \
the event that ends it, its decision window, how late its trigger may be (stale_after_s), its once-per-event \
key in words, the send gate's daily cap and whether limitless-jobs or another sender sends it; with an idea \
ledger set, one more card for its nightly append, which sends nothing. `lines` and the \
label are plain words; the raw fields are only in value. Read-only: nothing is written, sent, scheduled or \
registered."), _schedule, "🗓️"),
    "limitless_card_view": (_schema(
        "limitless_card_view",
        "Today's state card (kind state, the default), the week review (kind week) or the skill tree (kind \
skill_tree: one row per layer, Foundation, Learning, Flow, Enhancement, each habit with its state word, as \
limitless_skill_tree has them) as one small, glanceable HTML card for the person to look at instead of a block \
of text: the same plain-word lines the state card, the week review and the skill tree already carry, one row each with a known, unknown or held chip read from the line's words, at \
most eight rows. Built by code: never write or add rows yourself. A line holding a digit is dropped and \
counted, never shown, even under the raw opt-in; the week card leaves out the Keep / Drop ask. The value is \
{path, rows, dropped}: path is the card file under config card_dir (or LIMITLESS_CARD_DIR), named by its \
content hash, or null with a note when no card dir is set (rendered only, nothing written). Modality derived, \
age_h null; a digit-free T1 label such as a state card with three rows. No clock time, no score, no script; \
nothing is sent or scheduled.",
        {"kind": {"type": "string", "enum": ["state", "week", "skill_tree"],
                  "description": "state (today's state card, the default), week (the week review) or skill_tree "
                                 "(the skill tree's layers)."}}),
        _card_view, "🃏"),
    "limitless_skill_tree": (_schema(
        "limitless_skill_tree",
        "Where the person is in the Training Facility's skill tree, in plain words: four stacked layers in \
order, Foundation (sleep, energy, nutrition, recovery), Learning, Flow and Enhancement, each with its habits from \
the short habit catalogue and one state word per habit: kept or dropped (the person's latest Keep or Drop at a \
week review), trying (this week's habit) or not tried. A week with no Keep or Drop is unlogged, never a drop; \
anything unknown is not tried. A layer is open when it is Foundation or every earlier layer has a kept habit, \
else later. The value is {layers: [{name, open, habits: [{name, state}]}]}; modality derived, age_h null, \
evidence_tier that of the newest self-reported decision (none before any); a digit-free T1 label such as \
Foundation open, one habit kept. Never a score, level, percent, XP or streak. It only suggests: it never \
starts a habit. Read-only; nothing is written or sent."), _skill_tree, "🌳"),
    "limitless_focus_safe": (_schema(
        "limitless_focus_safe",
        "Whether the focus guard is on: when config focus_safe is warn, a shell command that drives the \
person's own phone (adb input or am start on a protected serial, config focus_safe_serials, without naming an \
agent display from focus_safe_agent_displays) or desktop (xdotool, wmctrl -a, osascript activate or keystroke, \
open -a, cliclick) is noted in the audit log; it never blocks or changes a call. The value is {mode (warn or \
off), protected_devices and last_warnings_this_week in words such as two devices and none this week; unknown \
when the audit log is off}; modality derived, age_h null, a digit-free T1 label. Never names a serial or a \
display. Test phone and desktop UI on an agent display, never on the person's screen. Read-only; nothing is \
written, sent or run on a device."), _focus_safe, "🖥️"),
    "limitless_result_tier": (_schema(
        "limitless_result_tier",
        "Whether the result tier filter is on: when config t0_tools lists health tools by name glob (an MCP \
tool is mcp__<server>__<tool>, so mcp__<server>__* covers one server), every number in such a tool's result \
(readings with or without a unit, timestamps, ids that are numbers) becomes the words a number before the result \
enters context, keys and words kept and JSON kept valid; off with no globs or with config raw_numbers_opt_in. \
Each replaced result leaves one content-free audit row (the glob and the count, never a value). The value is \
{filter (on or off), tool_globs and raw_numbers_opt_in in words, host_hook (known, or unknown when this host has \
no transform_tool_result hook)}; modality derived, age_h null, a digit-free T1 label. Never names a glob or a \
tool. Read-only; nothing is written or sent."), _result_tier, "🔢"),
    "limitless_now": (_schema(
        "limitless_now",
        "Live NOW state packet shared by phone sessions, Studio agents, and the Ripple dashboard: current Limitless "
        "flow protection state, Studio Kanban lane counts, active prediction, prepared next moves, and calibration. "
        "Read-only by default; pass refresh: true to persist an updated now.json.",
        properties={
            "refresh": {"type": "boolean", "description": "Persist an updated now.json snapshot (default false)."},
            "surface": {"type": "string", "description": "Active surface label (phone, ripple, desktop)."},
        }), _now, "🧭"),
    "limitless_predict": (_schema(
        "limitless_predict",
        "Hermes-backend next-intent predictor and speculative prepare cache for phone + Studio Ripple workflows. "
        "Respects Limitless sleep, quiet, focus-block, and focused-mode silence gates (stay_silent by default when "
        "protected). Pass prepare: true to pre-warm artifacts, publish_ripple: true to update the Ripple live card, "
        "or train: true to run chronological holdout evaluation for the online ranker.",
        properties={
            "prepare": {"type": "boolean", "description": "Run speculative prepare into prepare_cache.json."},
            "publish_ripple": {"type": "boolean", "description": "Publish deduplicated limitless-now card to Ripple."},
            "force_ripple": {"type": "boolean", "description": "Force Ripple card publish even if unchanged."},
            "train": {"type": "boolean", "description": "Retrain the holdout-gated online ranker on local episodes."},
            "sanity_check": {"type": "boolean", "description": "Run all seven read-only predictive-loop sanity invariants."},
            "preview_phone_push": {"type": "boolean", "description": "Dry-run the send_gate-backed 1-tap phone nudge."},
            "surface": {"type": "string", "description": "Active surface label (phone, ripple, desktop)."},
        }), _predict, "⚡"),
    "limitless_predict_feedback": (_schema(
        "limitless_predict_feedback",
        "Record a 1-tap human outcome (committed, edited, dismissed, undone, expired) for a Limitless prediction, "
        "updating online silence-threshold calibration and training episodes; omit outcome to read the ABAB holdout "
        "and calibration summary read-only.",
        properties={
            "prediction_id": {"type": "string", "description": "Prediction id to record feedback for."},
            "outcome": {"type": "string", "enum": ["committed", "edited", "dismissed", "undone", "expired"],
                        "description": "Human outcome for the prediction."},
            "latency_ms": {"type": "number", "description": "Optional decision latency in milliseconds."},
            "retrain": {"type": "boolean", "description": "Retrain the holdout-gated ranker after recording."},
        }), _predict_feedback, "🎯"),
}


def _mode_command(raw_args: str) -> str:
    """/limitless mode [...]: the host's slash-command handler contract, fn(raw_args) -> str; never raises."""
    try:
        return modes.command(raw_args, state_dir())
    except Exception:  # noqa: BLE001 - a slash command must never raise into the session
        return modes.NOT_SET


def _register_cards(ctx) -> None:
    """Each job's schedule card to a host whose ctx has register_schedule_card (feature detection), one call
    per card. Without it nothing is registered and one content-free line is logged; a host that raises gets
    one content-free line too. Never raises: register goes on either way."""
    method = getattr(ctx, schedule_cards.HOST_METHOD, None) if hasattr(ctx, schedule_cards.HOST_METHOD) else None
    if not callable(method):
        logger.info(schedule_cards.NO_HOST)
        return
    try:
        ledger = _reader().idea_ledger_path() is not None
        noop = jobs.noop_mode(config()) != jobs.NOOP_OFF
        apps = jobs.apps_mode(config()) != jobs.APPS_OFF
        ranked = jobs.ranked_mode(config()) != jobs.RANKED_OFF
        recap = jobs.outage_recap_mode(config()) != jobs.OUTAGE_RECAP_OFF
        sender = jobs.sender_mode(config()) != jobs.SENDER_OFF
        fit = jobs.fit_mode(config()) != jobs.FIT_OFF
        for c in schedule_cards.cards(external=jobs_runner.external_jobs(), ledger=ledger, noop=noop, apps=apps,
                                      ranked=ranked, recap=recap, sender=sender, fit=fit):
            method(c)
    except Exception:  # noqa: BLE001 - a host's card API must never break plugin registration
        logger.warning(schedule_cards.HOST_FAILED)


def register(ctx) -> None:
    for name, (schema, fn, emoji) in TOOLS.items():
        ctx.register_tool(name=name, toolset=TOOLSET, schema=schema, handler=_handler(fn, name),
                          description=schema["description"], emoji=emoji)
    # /limitless mode brainstorm|pm|copilot|focused|off (attention modes: presentation only, modes.py);
    # a host without the slash-command API gets everything else
    if callable(getattr(ctx, "register_command", None)):
        ctx.register_command("limitless", _mode_command, description=modes.DESCRIPTION, args_hint=modes.ARGS_HINT)
    # config tool_only (off by default) skips both pre_llm_call hooks: no context injection, tools only
    # (tool_only.py; the sandboxed health profile, docs/health-network-identity.md section 4)
    if not tool_only.active():
        # both hooks are domain-scoped (hook_scope.py): a turn that is not about sleep / energy / focus / habits gets
        # 0 bytes; the limitless_* tools are the pull path. Config hook_scope "always" restores every-turn injection.
        ctx.register_hook("pre_llm_call", hook_scope.scoped(card.make_pre_llm_call(
            clock=lambda: time.time(), today=lambda: date.fromtimestamp(time.time()), bands=_bands())))
        # after an absence over catchup_after_h, the next domain turn also gets a short catch-up (once per absence)
        ctx.register_hook("pre_llm_call", hook_scope.scoped(catchup.make_pre_llm_call(clock=lambda: time.time())))
        # while phone Sleep mode says the owner is asleep, every turn (any domain: not scoped) gets the one
        # autonomy line (autonomy.py, docs/night-autonomy.md); otherwise this hook adds nothing
        ctx.register_hook("pre_llm_call", autonomy.make_pre_llm_call(clock=lambda: time.time()))
    # bedtime capture (off unless config bedtime_capture is "on") + predictive admission observer composed into
    # one post_gateway_admission hook so bedtime capture's return contract stays primary and single-hooked
    _bedtime_hook = bedtime.make_post_gateway_admission(clock=lambda: time.time())
    _predict_admit = predict_hooks.make_hooks(clock=lambda: time.time())["post_gateway_admission"]

    def _post_gateway_admission(**kwargs):
        out = _bedtime_hook(**kwargs)
        if out is not None:
            return out
        return _predict_admit(**kwargs)

    ctx.register_hook("post_gateway_admission", _post_gateway_admission)
    # focus safe (off unless config focus_safe is "warn"): a shell command that drives the person's phone or
    # desktop instead of an agent display gets one content-free audit line; it never blocks or rewrites args
    ctx.register_hook("pre_tool_call", focus_safe.make_pre_tool_call(clock=lambda: time.time()))
    # every recurring job as a Hermes schedule card, when the host can take them (schedule_cards.py)
    _register_cards(ctx)
    # the plugin's own skills, limitless:coach and limitless:learn (skills/<name>/SKILL.md), when the host has
    # register_skill; read-only text, one failing skill never stops the next, never raises (coach_skill.py)
    coach_skill.register(ctx)
    # the plugin's standing rules as one static, digit-free system prompt section, limitless.rules, when the
    # host has register_system_prompt_section and config prompt_rules is not false; never raises (prompt_rules.py)
    prompt_rules.register(ctx)
    # result tier (off until config t0_tools lists a health tool): every number in a listed tool's result
    # becomes "a number" before it enters context, unless a loaded host lacks transform_tool_result (result_tier.py)
    result_tier.register(ctx, clock=lambda: time.time())
    # the plugin's decision window as Hermes' cron window provider, when the host has register_window_provider
    # and config window_provider is not off; held jobs wait for their window; never raises (window_provider.py)
    window_provider.register(ctx)
    # phone-first + Studio Ripple predictive loop hooks (off unless config predict_loop is shadow|prepare|ripple;
    # zero pre_llm_call hooks -> 0 B prompt rot; fail-open; feature-detected against host VALID_HOOKS)
    predict_hooks.register(ctx, clock=lambda: time.time(), skip_hooks=("post_gateway_admission",))
