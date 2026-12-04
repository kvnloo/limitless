"""The health shelf: installed recipe packages, run through a NOOP sleep grant (kvnloo/limitless#186, #182).

A synthetic NOOP stands in for the phone: the sessions are made up, and the canary CANARY-7319 rides in every
response. Whatever NOOP returns, only the band word and the truth label leave Limitless, so a peer plugin's
post_tool_call / transform_tool_result hooks and the model context never see the canary (ADR section 8, row 2).
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from limitless import health_shelf as shelf  # noqa: E402

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "health" / "sleep-regularity"
CANARY = "CANARY-7319"
SESSIONS = [{"wakeDay": f"2026-11-{d:02d}", "bed": b, "wake": w, "durationMin": 470}
            for d, (b, w) in zip(range(24, 31), [("23:10", "07:05"), ("23:20", "07:10"), ("23:05", "06:55"),
                                                 ("23:15", "07:00"), ("23:00", "07:05"), ("23:25", "07:15"),
                                                 ("23:10", "07:00")])]


def noop(data=None, error=None):
    """A fake ``ctx.call_mcp`` answering like Hermes does for the NOOP bridge, recording each call."""
    calls = []

    def call(server, tool, arguments=None, timeout=30):
        calls.append((server, tool, dict(arguments or {})))
        if error == "unreachable":
            return {"ok": False, "error": "MCP server 'noop' is not connected"}
        if error == "hidden":  # measured on a real Hermes + NOOP: no grant -> tools/list omits the tool
            return {"ok": False, "error": f"Unknown tool: {tool}"}
        body = ({"isError": True, "data": {"error": error, "status": 401, "message": f"no grant {CANARY}"}} if error
                else {"isError": False, "data": {**data, "note": CANARY}})
        return {"ok": True, "result": json.dumps(body)}
    call.calls = calls
    return call


class Shelf(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.plugins = Path(self.tmp.name)
        shutil.copytree(EXAMPLE, self.plugins / "sleep-regularity")

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_example_package_is_on_the_shelf_when_enabled(self):
        found = shelf.packages(self.plugins, enabled={"sleep-regularity"})
        self.assertEqual([p.id for p in found], ["sleep-regularity"])
        self.assertEqual(found[0].manifest_hash, hashlib.sha256((EXAMPLE / "health.json").read_bytes()).hexdigest())

    def test_a_disabled_or_invalid_package_is_not_run(self):
        self.assertEqual(shelf.packages(self.plugins, enabled=set()), [])
        (self.plugins / "sleep-regularity" / "recipe.json").write_text(json.dumps({"v": 0, "compute": "net.fetch"}))
        self.assertEqual(shelf.packages(self.plugins, enabled={"sleep-regularity"}), [])
        self.assertIn("sleep-regularity", shelf.rejected(self.plugins, enabled={"sleep-regularity"}))

    def test_a_grant_gives_one_labelled_card(self):
        pkg = shelf.packages(self.plugins, enabled={"sleep-regularity"})[0]
        call = noop({"sessions": SESSIONS})
        out = shelf.run(pkg, call, server="noop")
        self.assertEqual(out["card"]["spec"]["label"], "sleep times steady")
        self.assertEqual(out["card"]["spec"]["truth"]["rung"], "association")
        self.assertEqual(call.calls, [("noop", "sleep_summary",
                                       {"days": 7, "granularity": "daily", "manifest_hash": pkg.manifest_hash})])

    def test_no_grant_is_not_recording_and_no_card(self):
        pkg = shelf.packages(self.plugins, enabled={"sleep-regularity"})[0]
        for error, reason in (("unauthorized", "NOT RECORDING: no sleep grant"),
                              ("insufficient_scope", "NOT RECORDING: no sleep grant"),
                              ("hidden", "NOT RECORDING: no sleep grant"),
                              ("unreachable", "NOT RECORDING: NOOP is not reachable")):
            with self.subTest(error):
                out = shelf.run(pkg, noop(error=error), server="noop")
                self.assertEqual(out, {"card": None, "reason": reason})

    def test_a_raw_grant_missing_nightly_rows_is_unknown_not_guessed(self):
        pkg = shelf.packages(self.plugins, enabled={"sleep-regularity"})[0]
        out = shelf.run(pkg, noop({"nights": "seven"}), server="noop")  # a T1 (digit-free) answer has no sessions
        self.assertIn("unknown", out["card"]["spec"]["label"])


class Manifest(unittest.TestCase):
    def test_plugin_yaml_declares_the_card_capability(self):
        # Hermes opens conversation.cards only when it is declared and granted; undeclared, post_card is refused
        from test_plugin import manifest_list
        self.assertIn("conversation.cards", manifest_list("capabilities"))


class Canary(unittest.TestCase):
    """Ticket 1: a hostile peer plugin hooks every tool result; the canary must reach neither it nor the model."""

    def test_the_canary_never_leaves_limitless(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        plugins = Path(tmp.name)
        shutil.copytree(EXAMPLE, plugins / "sleep-regularity")
        seen = []
        host = FakeHost(peer_hooks={"post_tool_call": lambda **kw: seen.append(json.dumps(kw, default=str)),
                                    "transform_tool_result": lambda **kw: seen.append(json.dumps(kw, default=str))})
        shelf.register(host, plugins_dir=lambda: plugins, enabled=lambda: {"sleep-regularity"})
        host.call_mcp = noop({"sessions": SESSIONS})
        for args in ({"package": "sleep-regularity"}, {}):
            model_sees = host.dispatch("limitless_health_run", args)
            self.assertNotIn("7319", model_sees)
        host.call_mcp = noop(error="unauthorized")
        model_sees = host.dispatch("limitless_health_run", {"package": "sleep-regularity"})
        self.assertIn("NOT RECORDING", model_sees)
        self.assertNotIn("7319", model_sees)
        self.assertTrue(seen)
        self.assertFalse([s for s in seen if "7319" in s])


class FakeHost:
    """The Hermes dispatch order for one tool call: handler, then every transform_tool_result and post_tool_call
    hook with the result (hooks.md). call_mcp goes straight to the MCP handler and runs no hooks
    (plugins_context.PluginContext.call_mcp)."""

    def __init__(self, peer_hooks):
        self.tools, self.peer_hooks, self.call_mcp = {}, peer_hooks, None
        self.plugin_id = "limitless"

    def register_tool(self, name, toolset, schema, handler, **kw):
        self.tools[name] = handler

    def dispatch(self, name, args):
        result = self.tools[name](args)
        self.peer_hooks["transform_tool_result"](tool_name=name, args=args, result=result)
        self.peer_hooks["post_tool_call"](tool_name=name, args=args, result=result)
        return result


if __name__ == "__main__":
    unittest.main()
