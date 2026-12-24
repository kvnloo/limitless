import hermetic_env  # noqa: F401
import pathlib
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
import json

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from limitless import card, card_view, jobs_runner, plugin, propose, tools
from limitless.state_reader import StateReader

TODAY = date(2026, 1, 12)
NOW = datetime(2026, 1, 12, 18, tzinfo=timezone.utc).timestamp()


def write_rows(path, rows):
    path.write_text('\n'.join(map(json.dumps, rows)))


def nights(hours):
    for i, h in enumerate(hours, 1):
        night = TODAY - timedelta(days=i)
        wake = datetime.combine(night + timedelta(days=1), datetime.min.time(), timezone.utc).timestamp() + 8 * 3600
        yield {'night': str(night), 'asleep_s': int(h * 3600), 'start': wake - h * 3600,
               'end': wake, 'source': 'synthetic-ring'}


class Iceberg(unittest.TestCase):
    def test_unknown_is_a_measure_first_gate_before_learning(self):
        tool = plugin.TOOLS['limitless_priorities']
        self.assertTrue(tool)
        with tempfile.TemporaryDirectory() as tmp:
            p = tools.priorities(StateReader(pathlib.Path(tmp)), NOW, TODAY, env={}, home=pathlib.Path(tmp))['value']
        self.assertEqual(p['bottleneck']['id'], 'sleep')
        self.assertEqual(p['bottleneck']['status'], 'unknown')
        self.assertIn('measure first', p['line'])
        ans = propose.propose({'window': 'trough', 'anki': 'set', 'habit_week': 'running',
                               'habit_today': 'unlogged'}, p)
        self.assertEqual(ans['action'], 'NO_SUGGESTION')
        self.assertEqual(ans['because'], p['line'])
        self.assertEqual(propose.propose({'asleep': True, 'window': 'trough', 'anki': 'set'}, p)['rule_id'], 'asleep')

    def test_short_measured_sleep_ignores_goal_order_and_habit_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            (p / 'profile.json').write_text(json.dumps({'goals': ['focus-learning']}))
            cfg = p / 'config.json'
            cfg.write_text(json.dumps({'sleep_file': 'sleep.jsonl'}))
            (p / 'sleep.jsonl').write_text('\n'.join(json.dumps({'night': str(TODAY - timedelta(days=i)),
                'asleep_s': 21000, 'source': 'ring'}) for i in range(1, 8)))
            out = tools.priorities(StateReader(p), NOW, TODAY, env={'LIMITLESS_CONFIG': str(cfg)}, home=p)['value']
        self.assertEqual(out['order'][:2], ['sleep', 'learning-flow'])
        self.assertEqual(out['bottleneck']['id'], 'sleep')
        self.assertEqual(out['bottleneck']['evidence_tier'], 'measured')
        self.assertIn('short most recorded nights', out['line'])
        self.assertFalse(any(ch.isdigit() for ch in json.dumps(out)))

    def test_an_unfinished_night_is_not_a_short_night(self):
        def phone(ago, start_h, hours):
            day = datetime.combine(TODAY - timedelta(days=ago), datetime.min.time(), timezone.utc)
            s = day.timestamp() + start_h * 3600
            return [{'ts': int(t * 1000), 'type': 'KEYGUARD_HIDDEN'} for t in (s, s + hours * 3600)]

        # three finished nights (two short), and last evening's break with the night still open at 02:00
        rows = [r for a, h in ((4, 4), (3, 6), (2, 8)) for r in phone(a, 23, h)] + phone(1, 20, 1.5)
        at_two = datetime.combine(TODAY, datetime.min.time(), timezone.utc).timestamp() + 2 * 3600
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            write_rows(p / 'screen-events.jsonl', rows)
            out = tools.priorities(StateReader(p), at_two, TODAY, {}, p, timezone.utc)['value']
        self.assertEqual(out['bottleneck']['status'], 'unknown')

    def test_personal_sleep_baseline_can_raise_but_not_lower_the_floor(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            cfg = p / 'config.json'
            cfg.write_text(json.dumps({'sleep_file': 'sleep.jsonl'}))
            env = {'LIMITLESS_CONFIG': str(cfg)}
            reader = StateReader(p)
            write_rows(p / 'sleep.jsonl', nights([7.1] * 7 + [8.5] * 20))
            raised = tools.priorities(reader, NOW, TODAY, env, p, timezone.utc)['value']
            self.assertIn('shorter than your usual', raised['line'])
            write_rows(p / 'sleep.jsonl', nights([6.5] * 7 + [6] * 20))
            low = tools.priorities(reader, NOW, TODAY, env, p, timezone.utc)['value']
            self.assertIn('short most recorded', low['line'])

    def test_after_sleep_goals_change_the_root_and_measured_beats_self_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            cfg = p / 'config.json'
            cfg.write_text(json.dumps({'sleep_file': 'sleep.jsonl'}))
            env = {'LIMITLESS_CONFIG': str(cfg)}
            write_rows(p / 'sleep.jsonl', nights([8] * 14))
            write_rows(p / 'priority-outcomes.jsonl', [
                {'day': str(TODAY - timedelta(days=i)), 'metric': 'daylight_melanopic_edi',
                 'value': v, 'evidence_tier': tier}
                for i in range(1, 8) for tier, v in [('measured', 100), ('self_report', 500)]])
            reader = StateReader(p)
            p0 = tools.priorities(reader, NOW, TODAY, env, p, timezone.utc)['value']
            self.assertEqual((p0['bottleneck']['id'], p0['bottleneck']['evidence_tier']), ('light', 'measured'))
            (p / 'profile.json').write_text(json.dumps({'goals': ['focus-learning', 'focus-learning', 'invalid']}))
            p1 = tools.priorities(reader, NOW, TODAY, env, p, timezone.utc)['value']
            self.assertEqual(p1['goals'], ['focus-learning'])
            self.assertEqual(p1['bottleneck']['id'], 'learning-flow')
            self.assertEqual(p1['bottleneck']['status'], 'unknown')

    def test_note_uses_paired_own_logs_and_is_claimed_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            cfg = p / 'config.json'
            cfg.write_text(json.dumps({'sleep_file': 'sleep.jsonl'}))
            env = {'LIMITLESS_CONFIG': str(cfg)}
            observed = list(nights([6, 6, 8, 8, 6, 6, 6]))
            write_rows(p / 'sleep.jsonl', observed)
            write_rows(p / 'captures.jsonl', [{'at': n['end'] + 1800,
                        'text': 'I had coffee' if n['asleep_s'] < 7 * 3600 else 'no caffeine'}
                        for n in observed[:4]])
            reader = StateReader(p)
            result = tools.propose(reader, NOW, TODAY, env=env, home=p, offer_compensation=True)['value']
            self.assertEqual(result['rule_id'], 'priority-hold')
            self.assertIn('more often after short nights', result['compensation'])
            self.assertNotIn('compensation', tools.propose(reader, NOW, TODAY, env=env, home=p,
                                                          offer_compensation=True)['value'])

    def test_same_line_on_card_review_and_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            (p / 'profile.json').write_text('{}')
            reader = StateReader(p)
            line = tools.priorities(reader, NOW, TODAY, {}, p)['value']['line']
            self.assertEqual(card.build(reader, NOW, TODAY, env={})['lines'].count(line), 1)
            review = jobs_runner.week_review_body(p, None, env={}, home=p, today=TODAY, now=NOW)
            self.assertEqual(review.splitlines().count(line), 1)
            self.assertEqual(card_view.skill_tree_lines(p, NOW, TODAY, {}, p)[0].count(line), 1)


if __name__ == '__main__':
    unittest.main()
