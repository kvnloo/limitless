"""Local, deterministic meal ranking. Recipe scores describe food, never a person."""
from __future__ import annotations

import argparse
import json
import math
import time
from collections import Counter
from pathlib import Path

CORPUS = Path(__file__).with_name('meal_recipes.json')
DEFAULT_HEALTH = .70
DEFAULT_COMFORT = .35
COMFORT_MODE = .70


def load():
    return json.loads(CORPUS.read_text(encoding='utf-8'))


def effort_budget(lazy):
    return 8 + math.floor(52 * (1 - lazy))


def lazy_default(window=None, sleep=None):
    if window == 'trough':
        return .85, 'trough window'
    if sleep == 'short':
        return .85, 'short sleep label'
    return .50, ('state unknown; neutral default' if window in (None, 'unknown') or sleep in (None, 'unknown')
                 else 'neutral default')


def sleep_label(reader, now):
    from . import card, labeler

    items, _ = card._metric_items(reader, now, False, labeler.label)
    sleep = items['sleep']
    return sleep if sleep['evidence_tier'] in ('direct', 'indirect') else dict(sleep, value=None)


def state_defaults():
    # Only decision-window and coarse sleep labels; never render the full state card.
    from .state_reader import StateReader, config, state_dir
    from .window import window as read_window

    reader = StateReader(state_dir())
    now = time.time()
    bands = config().get('window_bands')
    window = read_window(reader, now, bands if isinstance(bands, dict) else None)
    return lazy_default(window.get('value') if window.get('evidence_tier') in ('direct', 'indirect') else None,
                        sleep_label(reader, now)['value'])


def rank(recipes, *, lazy, health, comfort, recent=(), include_make_ahead=False):
    """`recent` is a caller-supplied sequence of recipe dicts; never written to disk."""
    regions = Counter(r['region'] for r in recent)
    ingredients = Counter(i for r in recent for i in set(r['key_ingredients']))
    ranked = []
    for r in recipes:
        if r['effort_min'] > effort_budget(lazy) or (r.get('make_ahead') and not include_make_ahead):
            continue
        if comfort >= COMFORT_MODE and (not r['comfort_swap'] or r['health_score'] < .65):
            continue
        taste = (1 - comfort) * r['taste_score'] + comfort * r['comfort_score']
        region_hits = regions[r['region']]
        ingredient_hits = sum(ingredients[i] for i in r['key_ingredients'])
        penalty = min(.12, .035 * region_hits) + min(.14, .018 * ingredient_hits)
        score = health * r['health_score'] + (1 - health) * taste - penalty
        dishes = 'dish' if r['dishes'] == 1 else 'dishes'
        reason = f"effort {r['effort_min']} min ({r['active_min']} active, {r['dishes']} {dishes}); {r['reason']}"
        if comfort >= COMFORT_MODE:
            reason += f"; comfort swap: {r['comfort_swap']}"
        if penalty:
            details = [name for hit, name in ((region_hits, 'region'), (ingredient_hits, 'key ingredients')) if hit]
            reason += '; downranked for recent ' + ' and '.join(details)
        ranked.append((r, score, reason))
    return sorted(ranked, key=lambda row: (-round(row[1], 10), row[0]['effort_min'], row[0]['id']))


def slider(value):
    try:
        n = float(value)
    except ValueError:
        n = math.nan
    if not 0 <= n <= 1:
        raise argparse.ArgumentTypeError('enter a number between 0 and 1')
    return n


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lazy', type=slider, help='0 = up for cooking, 1 = least effort; defaults from Limitless labels')
    parser.add_argument('--health', type=slider, default=DEFAULT_HEALTH, help='weight of the food-pattern score')
    parser.add_argument('--comfort', type=slider, default=DEFAULT_COMFORT, help='comfort weight in the taste term')
    parser.add_argument('--recent', action='append', default=[], metavar='RECIPE_ID', help='recent recipe ID; repeatable; not recorded')
    parser.add_argument('--make-ahead', action='store_true', help='also consider recipes that need an overnight rest')
    parser.add_argument('--show', metavar='RECIPE_ID', help='show ingredients, method and source instead of ranking')
    args = parser.parse_args(argv)
    recipes = load()
    by_id = {r['id']: r for r in recipes}
    for recipe_id in args.recent + ([args.show] if args.show else []):
        if recipe_id not in by_id:
            parser.error(f'unknown recipe ID: {recipe_id}')
    if args.show:
        r = by_id[args.show]
        print(r['name'], '|', r['region'], '|', r['yield'])
        print('Ingredients:', *r['ingredients'], sep='\n- ')
        for i, step in enumerate(r['steps'], 1):
            print(f'{i}. {step}')
        print('Inspired by:', r['source'])
        if r['prep_note']:
            print('Prep:', r['prep_note'])
        return 0
    lazy, why = (args.lazy, 'explicit slider') if args.lazy is not None else state_defaults()
    print(f'budget {effort_budget(lazy)} min | lazy: {why} | health {args.health:g} | comfort {args.comfort:g}')
    ranked = rank(recipes, lazy=lazy, health=args.health, comfort=args.comfort,
                  recent=[by_id[i] for i in args.recent], include_make_ahead=args.make_ahead)
    if not ranked:
        print('No meals fit this effort budget and comfort preference. Nothing was substituted.')
    for r, _score, reason in ranked[:5]:
        print(f"{r['name']} — {r['region']}; {reason}; id: {r['id']}")
    return 0
