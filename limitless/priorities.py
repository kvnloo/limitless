"""Compute the outcome gate once; share only the coarse verdict with callers."""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import median

from . import body, regularity, rides, sleep, sleep_coverage, wake_proxy
from .state_reader import config, parse_ts, valid_sleep_rows


@dataclass(frozen=True)
class Layer:
    id: str
    name: str
    metric: str
    floor: float | None
    margin: float
    prior: str | None
    measure: str


ICEBERG = (
    Layer('sleep', 'Sleep', 'asleep_s', 7 * 3600, 1800, 'AASM and SRS adult sleep duration', 'sleep duration and timing'),
    Layer('light', 'Light', 'daylight_melanopic_edi', 250, 25, 'Brown et al., indoor daytime light consensus', 'daytime light exposure'),
    Layer('movement', 'Movement', 'active_minutes', 150, 15, 'WHO adult aerobic activity', 'weekly activity across all modes'),
    Layer('nutrition', 'Nutrition and body composition', 'produce_g', 400, 40, 'WHO healthy diet', 'nutrition outcomes and the scale trend'),
    Layer('recovery', 'Recovery', 'hrv_ms', None, 5, None, 'your usual wearable recovery readings'),
    Layer('learning-flow', 'Learning and focus', 'focus_minutes', None, 10, None, 'your usual focus outcome'),
    Layer('enhancement', 'Enhancement', 'experiment_outcome', None, 0, None, 'a defined outcome for an optional experiment'),
)
GOALS = {
    'longevity': ('light', 'movement', 'nutrition', 'recovery'),
    'performance-fitness': ('movement', 'recovery'),
    'body-composition': ('nutrition', 'movement'),
    'focus-learning': ('learning-flow', 'recovery'),
}
EVIDENCE = ('measured', 'derived', 'proxy', 'self_report')
WEEK = 7
MIN_RECENT = 4
MIN_BASELINE = 10
BASELINE_DAYS = 28


def _date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e9:
        return float(value)
    return None


def _targets(layer, baseline):
    if len(baseline) < MIN_BASELINE:
        return layer.floor, False
    usual = median(baseline)
    personal = max(0, usual - layer.margin)
    if layer.floor is None:
        return personal, True
    weight = len(baseline) / (len(baseline) + MIN_BASELINE)
    return layer.floor + max(0, personal - layer.floor) * weight, True


def _verdict(layer, status, tier, why):
    return {'id': layer.id, 'name': layer.name, 'status': status, 'evidence_tier': tier, 'why': why,
            'prior': layer.prior}


def _unknown(layer, tier='none'):
    return _verdict(layer, 'unknown', tier, f'measure first: not enough comparable data for {layer.measure}')


def _settled(nights, now, today, tz):
    """``nights`` with last night's phone estimate withheld while that night may not be over: the gap still open
    is not in the data yet, so only an evening break shows."""
    out = list(nights)
    if (out and out[-1]['proxy'] is not None and out[-1]['proxy'] < wake_proxy.SHORT_NIGHT_MIN_S
            and datetime.fromtimestamp(now, tz).date() == today
            and datetime.fromtimestamp(now, tz).hour < sleep.LATE_BEDTIME_ENDS_BY_H):
        out[-1] = dict(out[-1], proxy=None)
    return out


def _sleep(reader, now, today, cfg, gaps, tz, env, home):
    layer = ICEBERG[0]
    real, _ = sleep_coverage.split_demo(reader.sleep_file_rows(env, home), cfg)
    wear = valid_sleep_rows(real, today)
    duration = _settled(sleep.nights(wear, gaps, today, WEEK + BASELINE_DAYS, tz), now, today, tz)
    timed = sleep.timed_nights(wear, gaps, today, tz=tz)
    timing = regularity.regularity(timed, regularity.min_nights(cfg), tz)
    for source, tier in (('wearable', 'measured'), ('proxy', 'proxy')):
        recent = [n[source] for n in duration[-WEEK:] if n[source] is not None]
        if len(recent) < MIN_RECENT:
            continue
        target, adapted = _targets(layer, [n[source] for n in duration[:-WEEK] if n[source] is not None])
        short = sum(v < target for v in recent)
        if short > len(recent) / 2:
            why = ('sleep was short most recorded nights this week' if median(recent) < layer.floor else
                   'sleep was shorter than your usual on most recorded nights this week')
            if source == 'proxy':
                why = 'the phone estimate suggests ' + why
            return _verdict(layer, 'below-target', tier, why), target, timed
        if not timing[source]['known'] or source == 'proxy':
            why = ('measure first: the phone estimate cannot confirm sleep duration and timing' if source == 'proxy'
                   else 'measure first: the wearable has too few nights with sleep and wake times')
            return _verdict(layer, 'unknown', tier, why), target, timed
        if timing[source]['pattern'] != 'steady':
            why = regularity.WORDS[timing[source]['pattern']]
            return _verdict(layer, 'below-target', 'derived', why), target, timed
        why = 'recorded sleep was long enough and sleep times were steady'
        if adapted:
            why = 'recorded sleep met your duration target and sleep times were steady'
        return _verdict(layer, 'at-target', 'derived', why), target, timed
    return _unknown(layer), layer.floor, timed


def _observations(rows, today):
    earliest = today - timedelta(days=WEEK + BASELINE_DAYS)
    out = {}
    for r in rows:
        day, tier, value = _date(r.get('day')), r.get('evidence_tier'), _number(r.get('value'))
        metric = r.get('metric')
        if not isinstance(metric, str) or day is None or not earliest <= day < today or tier not in EVIDENCE or value is None:
            continue
        out.setdefault(metric, {}).setdefault(tier, {})[day] = value
    return out


def _outcome(layer, observations, today, profile):
    by_tier = observations.get(layer.metric, {})
    targets = profile.get('priority_targets')
    explicit = _number(targets.get(layer.metric)) if layer.floor is None and isinstance(targets, dict) else None
    for tier in EVIDENCE:
        rows = by_tier.get(tier, {})
        recent = [v for day, v in rows.items() if (today - day).days <= WEEK]
        need = WEEK if layer.id == 'movement' else MIN_RECENT
        if len(recent) < need:
            continue
        baseline = [v for day, v in rows.items() if (today - day).days > WEEK]
        target, personal = _targets(layer, baseline)
        if explicit is not None:
            target = max(explicit, target) if target is not None else explicit
        if target is None:
            return _unknown(layer, tier)
        if layer.id == 'movement':
            # Compare weekly totals. Baseline stores per-day moderate-equivalent minutes.
            personal_floor = (median(baseline) * WEEK - layer.margin) if personal else 0
            weight = len(baseline) / (len(baseline) + MIN_BASELINE)
            target = layer.floor + max(0, personal_floor - layer.floor) * weight
        current = sum(recent) if layer.id == 'movement' else median(recent)
        status = 'below-target' if current < target else 'at-target'
        why = ('recent observations were below ' if current < target else 'recent observations met ') + (
            'your personal target' if explicit is not None else
            'your baseline-based target' if layer.floor is None else
            'the guideline and personal baseline target' if personal else 'the guideline target')
        return _verdict(layer, status, tier, why)
    return _unknown(layer)


def snapshot(reader, now, today, env=None, home=None, tz=None, screen_rows=()):
    """Return the T1 priority snapshot and internal context for explicit compensation requests."""
    cfg = config(env, home)
    profile = reader._json('profile.json') or {}
    raw = profile.get('goals')
    goals = [g for g in GOALS if isinstance(raw, list) and g in raw]
    base = {layer.id: i for i, layer in enumerate(ICEBERG)}
    weights = {layer.id: 0 for layer in ICEBERG}
    for goal in goals:
        for weight, focus in enumerate(reversed(GOALS[goal]), 1):
            weights[focus] += weight
    middle = sorted(ICEBERG[1:-1], key=lambda layer: (-weights[layer.id], base[layer.id]))
    ordered = [ICEBERG[0], *middle, ICEBERG[-1]]
    gaps = [g for g in sleep.screen_gaps(screen_rows) if g[1] <= now]
    sleep_v, sleep_target, timed = _sleep(reader, now, today, cfg, gaps, tz, env, home)
    rows = [r for r in reader._jsonl('priority-outcomes.jsonl') if not sleep_coverage.is_demo(r, cfg)]
    observations = _observations(rows, today)
    verdicts = [sleep_v] + [_outcome(layer, observations, today, profile) for layer in ordered[1:]]
    by_id = {v['id']: v for v in verdicts}
    rr = reader.ride_rows(today, env, home)
    if rr:
        summary = rides.week(rr, today)
        if summary['this_week']:
            by_id['movement']['context'] = 'bike rides were recorded; rides alone do not measure total activity'
    b = body.trend(reader.body_rows(env, home, today), today)
    if b['direction'] is not None:
        by_id['nutrition']['context'] = b['label']['label'] + '; scale readings do not measure diet'
    bottleneck = next((v for v in verdicts if v['status'] != 'at-target'), None)
    line = (f"{bottleneck['name']} comes first: {bottleneck['why']}." if bottleneck else
            'No priority gap showed up in the available outcomes.')
    return dict(goals=goals, order=[v['id'] for v in verdicts], verdicts=verdicts,
                bottleneck=bottleneck, line=line), (sleep_target, timed)


_CAPTURE = re.compile(r"(?i)^(?:(?:i )?(?:had|drank|logged) (?:a |some )?(?:coffee|caffeine|espresso|an energy drink)|(?:coffee|caffeine|espresso)|no caffeine|supplement idea(?:: .+)?)\s*[.!]?$")
_EVENT_KINDS = ('caffeine', 'no_caffeine', 'supplement_idea')


def _events(reader, now, oldest):
    rows = []
    for row in reader.events() + reader.captures():
        at = parse_ts(row.get('at'))
        if at is None or not oldest <= at <= now or not math.isfinite(at):
            continue
        kind = row.get('event')
        text = row.get('text')
        if kind not in (*_EVENT_KINDS, 'wind_down') and isinstance(text, str):
            text = text.strip()
            if _CAPTURE.fullmatch(text):
                kind = ('no_caffeine' if text.lower().startswith('no caffeine') else
                        'supplement_idea' if text.lower().startswith('supplement idea') else 'caffeine')
        if kind in (*_EVENT_KINDS, 'wind_down'):
            rows.append((at, kind))
    return sorted(set(rows))


def compensation(reader, report, sleep_context, now, today, env=None, home=None):
    """One observation per weekly pattern; unlogged caffeine is not a negative control."""
    root = report['bottleneck']
    if not root or root['id'] == 'enhancement':
        return None
    target, timed = sleep_context
    oldest = now - WEEK * 86400
    events = _events(reader, now, oldest)
    caffeine = [at for at, k in events if k == 'caffeine']
    latest_wind = [at for at, k in events if k == 'wind_down']
    if root['id'] == 'sleep' and root['status'] == 'below-target':
        cfg = config(env, home)
        real, _ = sleep_coverage.split_demo(reader.sleep_file_rows(env, home), cfg)
        source = 'proxy' if root['evidence_tier'] == 'proxy' else 'wearable'
        wear = valid_sleep_rows(real, today)
        values = {n['night']: n['wearable'] for n in sleep.nights(wear, (), today)}
        pairs = {True: [], False: []}
        wake_spans = [(n['night'], n[source]) for n in timed if n[source]]
        short_with_caffeine = False
        for i, (night, (start, wake)) in enumerate(wake_spans):
            if wake < oldest or wake > now:
                continue
            end = min(wake + 86400, wake_spans[i+1][1][0]) if i + 1 < len(wake_spans) else wake + 86400
            length = wake - start if source == 'proxy' else values.get(night)
            if length is None:
                continue
            positive = any(wake <= at < end for at in caffeine)
            negative = any(wake <= at < end and k == 'no_caffeine' for at, k in events)
            is_short = length < target
            short_with_caffeine |= is_short and positive and not negative
            if positive != negative:
                pairs[is_short].append(positive)
        short, other = pairs[True], pairs[False]
        if len(short) >= 2 and len(other) >= 2 and sum(short) * len(other) > sum(other) * len(short):
            return 'pattern', 'You logged caffeine more often after short nights than after your other logged nights. That does not tell us why. Start with sleep.'
        if 'short' in root['why'] and any(k == 'supplement_idea' for _, k in events):
            return 'idea', 'A supplement idea came up during a stretch of short sleep. It can wait while sleep comes first.'
        if short_with_caffeine:
            return 'after-wake', 'You logged caffeine after a short night. That does not tell us why. Start with sleep.'
    if any(0 <= at - wind < 4 * 3600 and not any(wind < n[source][1] <= at for n in timed
               for source in ('wearable', 'proxy') if n[source]) for wind in latest_wind for at in caffeine):
        return 'wind-down', f"You logged caffeine after wind-down. {root['name']} is the first thing to work on."
    return None


def mark_once(reader, today, root):
    # One note per profile, bottleneck and ISO week. A failed claim never repeats the note.
    year, week, _ = today.isocalendar()
    path = reader.path / f'.priority-note-{year}-{week}-{root}'
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except OSError:
        return False
    os.close(fd)
    return True
