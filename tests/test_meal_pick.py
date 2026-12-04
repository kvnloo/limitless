import hermetic_env  # noqa: F401
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from limitless import meal_pick

ROOT = Path(__file__).resolve().parents[1]


class Picker(unittest.TestCase):
    def test_corpus_has_recipes_for_every_region(self):
        rows = meal_pick.load()
        self.assertGreaterEqual(len(rows), 20)
        self.assertEqual(len({r['id'] for r in rows}), len(rows))
        self.assertEqual({r['region'] for r in rows}, {'Blueprint', 'Ikaria', 'Okinawa', 'Loma Linda', 'Sardinia', 'Nicoya'})
        for r in rows:
            self.assertTrue(r['source'].startswith('https://'))
            self.assertTrue(r['ingredients'] and r['steps'] and r['key_ingredients'])
            self.assertTrue(0 < r['active_min'] <= r['effort_min'] and r['dishes'] > 0)
            for key in ('health_score', 'comfort_score', 'taste_score'):
                self.assertTrue(0 <= r[key] <= 1)

    def test_fresh_sleep_and_window_labels_only_set_default(self):
        for window, sleep, expected in [('trough', 'ok', .85), ('peak', 'short', .85), ('peak', 'ok', .50),
                                       ('unknown', None, .50)]:
            self.assertEqual(meal_pick.lazy_default(window, sleep)[0], expected)
        with patch('limitless.card._metric_items', return_value=({'sleep': {'value': 'short',
                                                                           'evidence_tier': 'stale'}}, None)):
            self.assertIsNone(meal_pick.sleep_label(None, 0)['value'])

    def test_penalizes_recent_region_and_shared_ingredients(self):
        rows = meal_pick.load()
        baseline = meal_pick.rank(rows, lazy=0, health=.9, comfort=.1)
        first = baseline[0][0]
        recent = meal_pick.rank(rows, lazy=0, health=.9, comfort=.1, recent=[first])
        again = {r['id']: (score, why) for r, score, why in recent}
        self.assertLess(again[first['id']][0], baseline[0][1])
        self.assertIn('recent region and key ingredients', again[first['id']][1])
        other = next(r for r, _, _ in baseline if r['region'] != first['region'] and
                     set(r['key_ingredients']) & set(first['key_ingredients']))
        self.assertIn('recent key ingredients', again[other['id']][1])

    def test_make_ahead_is_explicit_and_comfort_keeps_the_budget(self):
        rows = meal_pick.load()
        settings = dict(lazy=1, health=.25, comfort=.95)
        now = meal_pick.rank(rows, **settings)
        self.assertTrue(now)
        self.assertTrue(all(r['comfort_swap'] and r['effort_min'] <= 8 for r, _, _ in now))
        later = meal_pick.rank(rows, **settings, include_make_ahead=True)
        self.assertNotIn('carrot-cake-oats', [r['id'] for r, _, _ in now])
        self.assertIn('carrot-cake-oats', [r['id'] for r, _, _ in later])

    def test_cli_selects_five_under_each_budget_with_reasons(self):
        seeds = [(".98", ".65", ".15", 9), (".15", ".95", ".05", 52), (".30", ".25", ".95", 44)]
        sets = []
        for lazy, health, comfort, budget in seeds:
            got = subprocess.run([sys.executable, str(ROOT / 'bin/meal-pick'), '--lazy', lazy, '--health', health,
                                  '--comfort', comfort], env=hermetic_env.child_env(), capture_output=True, text=True)
            self.assertEqual(got.returncode, 0, got.stderr)
            lines = got.stdout.splitlines()
            self.assertIn(f'budget {budget} min', lines[0])
            self.assertEqual(len(lines[1:]), 5, got.stdout)
            for row in lines[1:]:
                self.assertIn(' — ', row)
                effort = int(row.split('effort ', 1)[1].split(' min', 1)[0])
                self.assertLessEqual(effort, budget)
            sets.append(frozenset(row.split(' — ')[0] for row in lines[1:]))
        self.assertEqual(len(set(sets)), len(seeds))
