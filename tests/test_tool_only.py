"""Tool-only mode (config ``tool_only``): the plugin registers its tools and no ``pre_llm_call`` hook.

Why: home policy/RULES.md forbids ``pre_llm_call`` context injection; the sandboxed ``health`` profile
(docs/health-network-identity.md section 4) runs limitless with tools only. Off (the default) is today's
behaviour exactly.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_plugin import FakeCtx, fake_ctx_hooks, load_plugin, manifest_list  # noqa: E402

from limitless import tool_only  # noqa: E402


def registered(cfg):
    """Register the plugin against a FakeCtx with ``cfg`` as the host config file."""
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "config.json"
        path.write_text(json.dumps(cfg))
        with mock.patch.dict(os.environ, {"LIMITLESS_CONFIG": str(path)}, clear=True):
            ctx = FakeCtx()
            load_plugin().register(ctx)
    return ctx


class ToolOnlyOn(unittest.TestCase):
    def test_true_registers_no_pre_llm_call_hook(self):
        self.assertNotIn("pre_llm_call", registered({"tool_only": True}).hooks)

    def test_on_string_registers_no_pre_llm_call_hook(self):
        self.assertNotIn("pre_llm_call", registered({"tool_only": "on"}).hooks)

    def test_every_tool_stays(self):
        ctx = registered({"tool_only": True})
        self.assertEqual(sorted(ctx.tools), sorted(manifest_list("provides_tools")))

    def test_the_other_hooks_stay(self):
        ctx = registered({"tool_only": True})
        self.assertEqual(sorted(ctx.hooks), [h for h in fake_ctx_hooks() if h != "pre_llm_call"])

    def test_it_logs_one_content_free_line(self):
        with self.assertLogs(level="INFO") as logs:
            registered({"tool_only": True})
        self.assertIn(tool_only.ON, "\n".join(logs.output))


class ToolOnlyOff(unittest.TestCase):
    def test_absent_keeps_both_pre_llm_call_hooks(self):
        self.assertEqual(len(registered({}).hooks["pre_llm_call"]), 3)   # card, catch-up, autonomy line

    def test_false_and_off_keep_both_pre_llm_call_hooks(self):
        for v in (False, "off", "false", None, 0):
            with self.subTest(v=v):
                self.assertEqual(len(registered({"tool_only": v}).hooks["pre_llm_call"]), 3)

    def test_off_registers_exactly_todays_set(self):
        ctx = registered({})
        self.assertEqual(sorted(ctx.hooks), fake_ctx_hooks())
        self.assertEqual(sorted(ctx.tools), sorted(manifest_list("provides_tools")))


class Enabled(unittest.TestCase):
    def test_only_true_or_on_turns_it_on(self):
        for v, want in ((True, True), ("on", True), ("ON ", True), ("true", True), (False, False),
                        ("off", False), ("yes", False), (1, False), (None, False), ([], False)):
            with self.subTest(v=v):
                self.assertIs(tool_only.enabled({"tool_only": v}), want)

    def test_a_non_dict_config_is_off(self):
        self.assertFalse(tool_only.enabled(None))
        self.assertFalse(tool_only.enabled([]))


if __name__ == "__main__":
    unittest.main()
