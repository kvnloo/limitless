import hermetic_env  # noqa: F401
import json
import pathlib
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from limitless import tools
from limitless.state_reader import StateReader

TODAY = date(2026, 1, 12)
NOW = datetime(2026, 1, 12, 18, tzinfo=timezone.utc).timestamp()


def nutrition(env_dir, rows):
    p = pathlib.Path(env_dir)
    (p / 'config.json').write_text(json.dumps({'nutrition_file': 'nutrition.jsonl'}))
    (p / 'nutrition.jsonl').write_text('\n'.join(map(json.dumps, rows)))
    return {'LIMITLESS_CONFIG': str(p / 'config.json')}


def layer(tmp, rows=None):
    env = nutrition(tmp, rows) if rows is not None else {}
    out = tools.priorities(StateReader(pathlib.Path(tmp)), NOW, TODAY, env=env, home=pathlib.Path(tmp))['value']
    return out, next(v for v in out['verdicts'] if v['id'] == 'nutrition')


def days(grams, n=5):
    return [{'day': str(TODAY - timedelta(days=i)), 'produce_g': g, 'source': 'nutritrace'}
            for i, g in enumerate(grams[:n], 1)]


class ProduceFromNutritionCategory(unittest.TestCase):
    def test_no_file_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, v = layer(tmp)
        self.assertEqual(v['status'], 'unknown')
        self.assertNotIn('modality', v)

    def test_fixture_record_turns_unknown_into_labelled_imported(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, before = layer(tmp)
            _, after = layer(tmp, days([450, 500, 420, 480, 460]))
        self.assertEqual(before['status'], 'unknown')
        self.assertEqual((after['status'], after['evidence_tier'], after['modality']),
                         ('at-target', 'imported', 'imported'))

    def test_low_produce_is_below_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, v = layer(tmp, days([100, 150, 120, 90, 200]))
        self.assertEqual((v['status'], v['modality']), ('below-target', 'imported'))

    def test_too_few_days_stays_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, v = layer(tmp, days([450, 500, 420], 3))
        self.assertEqual(v['status'], 'unknown')
        self.assertNotIn('modality', v)

    def test_missing_or_bad_amount_is_unknown_never_zero(self):
        rows = days([450, 500, 420, 480, 460])
        for r in rows[:3]:
            r['produce_g'] = None          # food logged, produce unknown
        rows[3]['produce_g'] = True
        with tempfile.TemporaryDirectory() as tmp:
            _, v = layer(tmp, rows)
            got = StateReader(pathlib.Path(tmp)).nutrition_rows(
                {'LIMITLESS_CONFIG': str(pathlib.Path(tmp) / 'config.json')}, pathlib.Path(tmp), TODAY)
        self.assertEqual([r['day'] for r in got], [rows[4]['day']])
        self.assertEqual(v['status'], 'unknown')

    def test_explicit_zero_is_a_real_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, v = layer(tmp, days([0, 0, 0, 0, 0]))
        self.assertEqual((v['status'], v['modality']), ('below-target', 'imported'))

    def test_future_day_and_bad_rows_skipped(self):
        rows = [{'day': str(TODAY + timedelta(days=1)), 'produce_g': 500, 'source': 'x'},
                {'day': 'nope', 'produce_g': 500, 'source': 'x'},
                {'day': str(TODAY - timedelta(days=1)), 'produce_g': 500, 'source': ''}]
        with tempfile.TemporaryDirectory() as tmp:
            nutrition(tmp, rows)
            got = StateReader(pathlib.Path(tmp)).nutrition_rows(
                {'LIMITLESS_CONFIG': str(pathlib.Path(tmp) / 'config.json')}, pathlib.Path(tmp), TODAY)
        self.assertEqual(got, [])

    def test_measured_outranks_imported(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            env = nutrition(tmp, days([100] * 5))
            (p / 'priority-outcomes.jsonl').write_text('\n'.join(json.dumps(
                {'day': str(TODAY - timedelta(days=i)), 'metric': 'produce_g', 'value': 500,
                 'evidence_tier': 'measured'}) for i in range(1, 6)))
            out = tools.priorities(StateReader(p), NOW, TODAY, env=env, home=p)['value']
        v = next(x for x in out['verdicts'] if x['id'] == 'nutrition')
        self.assertEqual((v['status'], v['evidence_tier']), ('at-target', 'measured'))
        self.assertNotIn('modality', v)

    def test_raw_intake_never_leaves_the_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, _ = layer(tmp, days([437, 512, 463, 488, 471]))
        text = json.dumps(out)
        for g in ('437', '512', '463', '488', '471', 'nutritrace'):
            self.assertNotIn(g, text)


if __name__ == '__main__':
    unittest.main()
