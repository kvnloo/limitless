"""The optional meal rule in limitless_propose: off unless config meal_engine is true, last in the table, held by
the priority bottleneck like every other rule, never in the wind-down window, and words only (no digits) in the
meal line. Synthetic fixtures only."""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from limitless import plugin, propose as p, tools  # noqa: E402
from limitless.state_reader import StateReader  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "state"
NOW = 1894708800.0
TODAY = date.fromtimestamp(NOW)
CLOCK = re.compile(r"(?i)\d|\b(o'clock|noon|midnight|a\.m\.|p\.m\.|hours?|minutes?)\b")


class Rule(unittest.TestCase):
    def test_meal_rule_is_last_and_only_fires_on_idea_ready(self):
        self.assertEqual(p.RULES[-1]["id"], "meal-idea")
        self.assertEqual(p.propose({"meal": "idea ready"})["rule_id"], "meal-idea")
        for v in ("off", None, "unknown", True):
            self.assertEqual(p.propose({"meal": v})["action"], p.NO_SUGGESTION, v)

    def test_every_hold_and_earlier_rule_beats_it(self):
        base = {"meal": "idea ready"}
        for hold, v in (("asleep", True), ("quiet", "off"), ("focus_block", "in a block"), ("mode", "focused")):
            self.assertEqual(p.propose(dict(base, **{hold: v}))["action"], p.NO_SUGGESTION, hold)
        self.assertEqual(p.propose(dict(base, habit_week="running", habit_today="unlogged"))["rule_id"],
                         "habit-checkin")

    def test_priority_bottleneck_holds_it_unless_nutrition_comes_first(self):
        held = {"bottleneck": {"id": "sleep"}, "order": ["sleep", "nutrition"], "line": "sleep comes first"}
        self.assertEqual(p.propose({"meal": "idea ready"}, held)["rule_id"], "priority-hold")
        free = {"bottleneck": {"id": "movement"}, "order": ["nutrition", "movement"], "line": "x"}
        self.assertEqual(p.propose({"meal": "idea ready"}, free)["rule_id"], "meal-idea")


class Tool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = Path(self.tmp.name) / "st"
        shutil.copytree(FIX, self.st)
        self.cfg_path = Path(self.tmp.name) / "config.json"
        self.env = {"LIMITLESS_STATE": str(self.st), "LIMITLESS_CONFIG": str(self.cfg_path)}

    def tearDown(self):
        self.tmp.cleanup()

    def state(self):
        return tools.propose_state(StateReader(self.st), NOW, TODAY, env=self.env)[0]

    def test_off_by_default(self):
        self.cfg_path.write_text("{}")
        self.assertIsNone(self.state()["meal"])

    def test_on_sets_a_label_and_no_meal_in_wind_down_or_asleep(self):
        self.cfg_path.write_text(json.dumps({"meal_engine": True}))
        self.assertIn(self.state()["meal"], ("idea ready", "off"))
        r = StateReader(self.st)
        for st in ({"window": "wind_down"}, {"asleep": True}):
            self.assertIsNone(tools.meal_idea(r, NOW, TODAY, st, env=self.env), st)
        self.assertIsNotNone(tools.meal_idea(r, NOW, TODAY, {"window": "anytime"}, env=self.env))

    def test_propose_tool_adds_a_words_only_meal_line_when_the_rule_wins(self):
        self.cfg_path.write_text(json.dumps({"meal_engine": True}))
        ready = {k: None for k in p.STATE_KEYS}
        ready.update(meal="idea ready", window="anytime")
        tiers = {k: "none" for k in p.STATE_KEYS}
        with mock.patch.object(tools, "propose_state", return_value=(ready, tiers)), \
                mock.patch.object(tools, "_priority_snapshot",
                                  return_value=({"bottleneck": None, "order": [], "line": ""}, None)):
            out = tools.propose(StateReader(self.st), NOW, TODAY, env=self.env)
        v = out["value"]
        self.assertEqual(v["rule_id"], "meal-idea")
        self.assertIn("meal", v)
        self.assertIsNone(CLOCK.search(repr(v)), v)
        self.assertEqual(out["label"]["label"], "one meal idea")

    def test_plugin_call_stays_digit_free_with_the_engine_on(self):
        self.cfg_path.write_text(json.dumps({"meal_engine": True}))
        with mock.patch.dict(os.environ, self.env), mock.patch("time.time", return_value=NOW):
            out = json.loads(plugin._handler(plugin.TOOLS["limitless_propose"][1], "limitless_propose")({}))
        self.assertIsNone(CLOCK.search(json.dumps(out.get("value", {}))), out)


if __name__ == "__main__":
    unittest.main()
