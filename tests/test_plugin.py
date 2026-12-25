"""The repo root is a Hermes directory plugin: plugin.yaml + __init__.py exposing register(ctx).

Loaded the way hermes_cli/plugins_loader.py loads one (spec_from_file_location with the plugin dir as
the package path, module name hermes_plugins.<slug>), against a fake ctx: Hermes is not needed.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import importlib.util
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "state"
CARD = ROOT / "tests" / "fixtures" / "scorecard" / "scorecard.md"
NOW = 1894708800.0  # fixture clock
TOOLS = ["limitless_anki", "limitless_app_candidates", "limitless_autonomy", "limitless_blocks", "limitless_body", "limitless_breathing", "limitless_capture", "limitless_card_view", "limitless_catchup", "limitless_delivery", "limitless_experiment", "limitless_explain_back", "limitless_feed_reflex", "limitless_feynman", "limitless_flow_ledger", "limitless_flow_metrics", "limitless_focus_safe",
         "limitless_habit", "limitless_habit_next", "limitless_ideas", "limitless_loop", "limitless_meal", "limitless_meal_draft", "limitless_missed_brief", "limitless_naps", "limitless_night_queue", "limitless_now", "limitless_outages", "limitless_overnight",
         "limitless_palace", "limitless_phase", "limitless_predict", "limitless_predict_feedback", "limitless_presleep_hr", "limitless_priorities", "limitless_propose", "limitless_quiet", "limitless_result_tier", "limitless_rides", "limitless_schedule", "limitless_scorecard", "limitless_skill_tree", "limitless_sleep", "limitless_sleep_coverage", "limitless_sleep_debt", "limitless_state",
         "limitless_status", "limitless_uptime", "limitless_window"]
FIELDS = {"value", "modality", "age_h", "evidence_tier"}


def body_config(st: Path) -> Path:
    """A config naming a synthetic body file in ``st`` with three visits in each window before NOW."""
    from datetime import date, timedelta
    today = date.fromtimestamp(NOW)
    rows = [{"day": (today - timedelta(days=d)).isoformat(), "bf_pct": 20.0, "method": "synthetic",
             "calibrated": True} for d in (1, 4, 7, 15, 18, 21)]
    (st / "body.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    cfg = st / "body-config.json"
    cfg.write_text(json.dumps({"body_file": "body.jsonl"}))
    return cfg


def overnight_config(st: Path) -> Path:
    """A config naming a synthetic work queue in ``st`` with one queued item."""
    (st / "lanes" / "queue").mkdir(parents=True, exist_ok=True)
    (st / "lanes" / "queue" / "synthetic-lane.md").write_text("synthetic\n")
    cfg = st / "overnight-config.json"
    cfg.write_text(json.dumps({"work_queue_dir": "lanes"}))
    return cfg


def sleep_config(st: Path) -> Path:
    """A config naming a synthetic wearable sleep file in ``st`` with the night before NOW."""
    from datetime import date, timedelta
    night = (date.fromtimestamp(NOW) - timedelta(days=1)).isoformat()
    (st / "sleep.jsonl").write_text(json.dumps({"night": night, "asleep_s": 25200, "source": "synthetic-ring"}) + "\n")
    cfg = st / "sleep-config.json"
    cfg.write_text(json.dumps({"sleep_file": "sleep.jsonl"}))
    return cfg


def sleep_coverage_config(st: Path) -> Path:
    """A config naming a synthetic wearable sleep file in ``st`` with the seven nights before NOW."""
    from datetime import date, timedelta
    today = date.fromtimestamp(NOW)
    (st / "sleep.jsonl").write_text("".join(json.dumps({"night": (today - timedelta(days=d)).isoformat(),
                                                        "asleep_s": 25200, "source": "synthetic-ring"}) + "\n"
                                            for d in range(1, 8)))
    cfg = st / "sleep-coverage-config.json"
    cfg.write_text(json.dumps({"sleep_file": "sleep.jsonl"}))
    return cfg


def sleep_debt_config(st: Path) -> Path:
    """A config naming a synthetic wearable sleep file in ``st`` with the seventeen nights before NOW."""
    from datetime import date, timedelta
    today = date.fromtimestamp(NOW)
    rows = [{"night": (today - timedelta(days=a)).isoformat(), "asleep_s": 25200, "source": "synthetic-ring"}
            for a in range(1, 18)]
    (st / "sleep.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    cfg = st / "sleep-config.json"
    cfg.write_text(json.dumps({"sleep_file": "sleep.jsonl"}))
    return cfg


def presleep_hr_config(st: Path) -> Path:
    """A config naming a synthetic pre-sleep heart-rate file in ``st``: fifteen wearable nights before NOW."""
    from datetime import date, timedelta
    today = date.fromtimestamp(NOW)
    rows = [{"night": (today - timedelta(days=b)).isoformat(), "bpm": 60.0, "modality": "measured"}
            for b in range(15, 0, -1)]
    (st / "presleep-hr.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    cfg = st / "presleep-config.json"
    cfg.write_text(json.dumps({"presleep_hr_file": "presleep-hr.jsonl"}))
    return cfg


def blocks_config(st: Path, at: float = NOW) -> Path:
    """A config naming a synthetic ActivityWatch DB in ``st`` with one long block of a made-up work app up to ``at``."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_flow_week import make_db
    make_db(st / "aw-blocks.db", spans=[(at - 6000, at - 60, "editor")])
    cfg = st / "blocks-config.json"
    cfg.write_text(json.dumps({"aw_db": "aw-blocks.db", "flow_work_apps": ["editor"]}))
    return cfg


def app_candidates_config(st: Path) -> Path:
    """A config naming a synthetic ActivityWatch DB in ``st``: a well-known code editor in the foreground for
    over an hour and a half before NOW."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_flow_week import make_db
    make_db(st / "aw-apps.db", spans=[(NOW - 6000, NOW - 60, "code")])
    cfg = st / "apps-config.json"
    cfg.write_text(json.dumps({"aw_db": "aw-apps.db"}))
    return cfg


def feed_reflex_config(st: Path) -> Path:
    """A config naming a synthetic phone ActivityWatch DB in ``st``: six unlocks before NOW, a made-up feed
    app first after four of them."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_aw_reader import make_db
    unlocks = [NOW - (i + 2) * 3600 for i in range(6)]
    make_db(st / "aw-reflex.db", unlocks=unlocks,
            spans=[(u + 2, u + 300, "feedapp" if i < 4 else "notes") for i, u in enumerate(unlocks)])
    cfg = st / "reflex-config.json"
    cfg.write_text(json.dumps({"aw_db": "aw-reflex.db", "feed_apps": ["feedapp"]}))
    return cfg


def anki_collection(st: Path) -> Path:
    """A synthetic Anki collection in ``st``: a bare revlog table with one review an hour before NOW."""
    path = st / "synthetic.anki2"
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE revlog (id integer primary key, ease integer not null)")
    con.execute("INSERT INTO revlog VALUES (?, 3)", (int((NOW - 3600) * 1000),))
    con.commit()
    con.close()
    return path


def rides_config(st: Path) -> Path:
    """A config naming a synthetic rides file in ``st`` with two rides in the week before NOW."""
    from datetime import date, timedelta
    today = date.fromtimestamp(NOW)
    rows = [{"start": f"{(today - timedelta(days=d)).isoformat()}T07:00:00+00:00", "duration_s": 600,
             "kind": "rehit", "source": "synthetic-bike-app"} for d in (1, 4)]
    (st / "rides.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    cfg = st / "rides-config.json"
    cfg.write_text(json.dumps({"rides_file": "rides.jsonl"}))
    return cfg


class FakeCtx:
    def __init__(self):
        self.tools, self.hooks = {}, {}

    def register_tool(self, name, toolset, schema, handler, check_fn=None, requires_env=None,
                      is_async=False, description="", emoji="", override=False):
        self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler,
                            "description": description}

    def register_hook(self, hook_name, callback, *, hold_stream=False):
        self.hooks.setdefault(hook_name, []).append(callback)


def load_plugin(name="hermes_plugins.limitless_test"):
    if "hermes_plugins" not in sys.modules:
        ns = types.ModuleType("hermes_plugins")
        ns.__path__ = []
        sys.modules["hermes_plugins"] = ns
    for m in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
        del sys.modules[m]
    spec = importlib.util.spec_from_file_location(name, ROOT / "__init__.py",
                                                  submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = name
    mod.__path__ = [str(ROOT)]
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def owner_db(path, at=NOW - 30 * 3600):
    """A synthetic Hermes session store whose only message from the person is at ``at``."""
    con = sqlite3.connect(str(path))
    con.executescript("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT);"
                      "CREATE TABLE messages (session_id TEXT, role TEXT, content TEXT, timestamp REAL NOT NULL);"
                      "CREATE INDEX idx_messages_session ON messages(session_id, timestamp);")
    con.execute("INSERT INTO sessions VALUES ('s', 'cli')")
    con.execute("INSERT INTO messages VALUES ('s', 'user', 'synthetic', ?)", (at,))
    con.commit()
    con.close()
    return path


# hooks plugin.py skips only on a loaded host that lacks the name (feature detection); a bare FakeCtx has no
# host module, so it gets every manifest hook (test_result_tier_register)
HOST_DETECTED_HOOKS = set()


def fake_ctx_hooks():
    """The manifest's hooks a bare FakeCtx gets: all but the host-detected ones (test_result_tier_register)."""
    return sorted(set(manifest_list("provides_hooks")) - HOST_DETECTED_HOOKS)


def manifest_list(key):
    """The YAML list under `key:` in plugin.yaml (stdlib only: simple '  - item' lines)."""
    lines = (ROOT / "plugin.yaml").read_text().splitlines()
    out, inside = [], False
    for ln in lines:
        if re.match(rf"^{key}:\s*$", ln):
            inside = True
        elif inside and re.match(r"^\s+-\s+", ln):
            out.append(re.sub(r"^\s+-\s+", "", ln).strip())
        elif inside and ln.strip():
            inside = False
    return out


class PluginSkeleton(unittest.TestCase):
    def test_manifest_names_the_plugin(self):
        text = (ROOT / "plugin.yaml").read_text()
        self.assertRegex(text, r"(?m)^name:\s*limitless\s*$")
        self.assertRegex(text, r"(?m)^version:\s*\S+")
        self.assertRegex(text, r"(?m)^description:\s*\S+")

    def test_register_runs_against_a_fake_ctx_without_hermes(self):
        mod = load_plugin()
        ctx = FakeCtx()
        mod.register(ctx)
        self.assertNotIn("hermes_cli", sys.modules)

    def test_registrations_match_the_manifest(self):
        ctx = FakeCtx()
        load_plugin().register(ctx)
        self.assertEqual(sorted(ctx.tools), sorted(manifest_list("provides_tools")))
        self.assertEqual(sorted(ctx.hooks), fake_ctx_hooks())
        for name, t in ctx.tools.items():
            self.assertEqual(t["schema"]["name"], name)
            self.assertEqual(t["toolset"], "limitless")
            self.assertTrue(t["schema"]["description"])

    def test_package_imports_on_its_own(self):
        sys.path.insert(0, str(ROOT))
        try:
            import limitless.plugin as p  # noqa: F401
        finally:
            sys.path.remove(str(ROOT))
        self.assertTrue(callable(p.register))


class Wiring(unittest.TestCase):
    def setUp(self):
        self.ctx = FakeCtx()
        load_plugin().register(self.ctx)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def call(self, name, args=None, env=None):
        env = env or {"LIMITLESS_STATE": str(FIX), "LIMITLESS_SCORECARD": str(CARD)}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(time, "time", return_value=NOW):
            out = self.ctx.tools[name]["handler"](args if args is not None else {}, task_id="t", session_id="s")
        self.assertIsInstance(out, str)
        return json.loads(out)

    def test_the_six_tools_and_the_hook(self):
        # limitless_health_run (health_shelf) answers with the shelf's words, not the data envelope: test_health_shelf
        self.assertEqual(sorted(self.ctx.tools), sorted(TOOLS + ["limitless_health_run"]))
        self.assertEqual(sorted(self.ctx.hooks), [
            "gateway_platform_event",
            "kanban_task_blocked",
            "kanban_task_completed",
            "on_session_end",
            "on_session_open",
            "on_session_prompt_settled",
            "post_approval_response",
            "post_gateway_admission",
            "post_llm_call",
            "pre_gateway_dispatch",
            "pre_llm_call",
            "pre_tool_call",
            "transform_tool_result",
        ])

    def test_every_tool_returns_an_envelope(self):
        st = Path(self.tmp.name)
        for name in TOOLS:
            args = {"text": "remember the shed"} if name == "limitless_capture" else {}
            env = {"LIMITLESS_STATE": str(st)} if name == "limitless_capture" else None
            if name == "limitless_catchup":
                env = {"LIMITLESS_STATE": str(FIX), "LIMITLESS_OWNER_DBS": str(owner_db(st / "owner.db"))}
            if name == "limitless_body":   # synthetic visits, three in each two-week window
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_CONFIG": str(body_config(st))}
            if name == "limitless_overnight":   # a synthetic work queue with one queued item
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_CONFIG": str(overnight_config(st))}
            if name == "limitless_rides":   # synthetic rides, two in the last seven days
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_CONFIG": str(rides_config(st))}
            if name == "limitless_anki":   # a synthetic collection with one review before NOW
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_ANKI": str(anki_collection(st))}
            if name == "limitless_sleep":   # one synthetic wearable night before NOW
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_CONFIG": str(sleep_config(st))}
            if name == "limitless_sleep_coverage":   # seven synthetic wearable nights before NOW
                (st / "coverage").mkdir()
                env = {"LIMITLESS_STATE": str(st / "coverage"), "LIMITLESS_CONFIG": str(sleep_coverage_config(st / "coverage"))}
            if name == "limitless_sleep_debt":   # seventeen synthetic wearable nights before NOW
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_CONFIG": str(sleep_debt_config(st))}
            if name == "limitless_presleep_hr":   # fifteen synthetic wearable nights before NOW
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_CONFIG": str(presleep_hr_config(st))}
            if name == "limitless_blocks":   # one synthetic long block up to NOW
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_CONFIG": str(blocks_config(st))}
            if name == "limitless_flow_metrics":   # the same synthetic block, in its own state dir
                (st / "flow").mkdir()
                env = {"LIMITLESS_STATE": str(st / "flow"), "LIMITLESS_CONFIG": str(blocks_config(st / "flow"))}
            if name == "limitless_flow_ledger":   # one synthetic long block on the day before NOW
                (st / "ledger").mkdir()
                env = {"LIMITLESS_STATE": str(st / "ledger"),
                       "LIMITLESS_CONFIG": str(blocks_config(st / "ledger", at=NOW - 86400))}
            if name == "limitless_feed_reflex":   # six synthetic unlocks before NOW, a made-up feed app first
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_CONFIG": str(feed_reflex_config(st))}
            if name == "limitless_app_candidates":   # a well-known code editor in the synthetic week
                (st / "apps").mkdir()
                env = {"LIMITLESS_STATE": str(st / "apps"), "LIMITLESS_CONFIG": str(app_candidates_config(st / "apps"))}
            if name == "limitless_ideas":   # a synthetic idea ledger with one idea before NOW
                ideas = st / "ideas.jsonl"
                ideas.write_text(json.dumps({"kind": "idea", "id": "idea_synthetic", "at": "2030-01-15T11:00:00+00:00",
                                             "text": "a synthetic idea", "source": "hermes", "status": "new"}) + "\n")
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_IDEA_LEDGER": str(ideas)}
            if name == "limitless_delivery":   # a synthetic push log with one delivery an hour before NOW
                (st / "push-log.jsonl").write_text(json.dumps(
                    {"at": int(NOW - 3600), "tag": "x", "cls": "decision", "title": "Pick one",
                     "body": "Keep it?\nReply: Yes / No\nWhy now: you woke up", "how": "telegram"}) + "\n")
                cfg = st / "delivery-config.json"
                cfg.write_text(json.dumps({"push_log": "push-log.jsonl"}))
                env = {"LIMITLESS_STATE": str(st), "LIMITLESS_CONFIG": str(cfg)}
            if name == "limitless_meal_draft":   # a drafted meal in a throwaway state dir
                (st / "meal").mkdir()
                args, env = {"text": "two eggs"}, {"LIMITLESS_STATE": str(st / "meal")}
            if name == "limitless_missed_brief":   # a synthetic wake two hours and a held brief one hour before NOW
                (st / "missed").mkdir()
                (st / "missed" / "events.jsonl").write_text(json.dumps(
                    {"event": "wake", "at": NOW - 7200}) + "\n")
                (st / "missed" / "push-log.jsonl").write_text(json.dumps(
                    {"at": int(NOW - 3600), "tag": "brief", "cls": "digest", "title": "Wake-up brief",
                     "body": "Good morning.\nReply: Yes / Later", "how": "held (sleep mode)"}) + "\n")
                cfg = st / "missed" / "config.json"
                cfg.write_text(json.dumps({"push_log": "push-log.jsonl"}))
                env = {"LIMITLESS_STATE": str(st / "missed"), "LIMITLESS_CONFIG": str(cfg)}
            if name == "limitless_uptime":   # a synthetic week of sync runs that name their stale inputs
                (st / "uptime").mkdir()
                (st / "uptime" / "runs.jsonl").write_text("".join(json.dumps(
                    {"at": NOW - 3600 - n * 86400, "job": "sync", "ok": True, "inputs": "stale"}) + "\n"
                    for n in range(7)))
                env = {"LIMITLESS_STATE": str(st / "uptime")}
            if name == "limitless_loop":   # one synthetic decided week
                from limitless import stop_rule
                (st / "loop").mkdir()
                stop_rule.record_loop(st / "loop", {"habit": "Synthetic habit", "week_of": "2030-01-08",
                                                    "checkins": {"2030-01-08": "Done"}, "stop_rule": "most_done"},
                                      "Keep", "2030-01-14T09:00:00+00:00", now=NOW)
                env = {"LIMITLESS_STATE": str(st / "loop")}
            res = self.call(name, args, env)
            self.assertTrue(FIELDS <= set(res), (name, res))
            self.assertIsNotNone(res["value"], (name, res))

    def test_fixture_values_through_the_handlers(self):
        self.assertEqual(self.call("limitless_window")["value"], "peak")
        self.assertEqual(self.call("limitless_status")["value"]["not_recording"], ["anki", "bike", "scale"])
        self.assertEqual(self.call("limitless_habit")["value"]["today"], "Done")
        self.assertEqual(self.call("limitless_state")["value"]["items"]["readiness"]["value"], "low")

    def test_scorecard_through_the_handler(self):
        res = self.call("limitless_scorecard")
        self.assertEqual(res["modality"], "self_report")
        self.assertEqual(res["value"][:2], ["6 green, 2 amber, 2 red of 10", "not all green yet"])
        self.assertEqual([m["n"] for m in res["measured"]], [1, 2, 3, 4, 5, 6, 7, 8, 10])
        self.assertEqual([m["label"]["tier"] for m in res["measured"]], ["T1"] * 9)
        self.assertNotIn("counts", res["measured"][0])
        res = self.call("limitless_scorecard", env={"LIMITLESS_SCORECARD": "/definitely/not/here.md"})
        self.assertIsNone(res["value"])
        self.assertTrue(res["reason"])

    def test_window_bands_come_from_config(self):
        cfg = Path(self.tmp.name) / "config.json"
        cfg.write_text(json.dumps({"state": str(FIX), "window_bands": {"peak": [6, 8], "trough": [1, 6]}}))
        self.assertEqual(self.call("limitless_window", env={"LIMITLESS_CONFIG": str(cfg)})["value"], "trough")

    def test_handlers_never_raise(self):
        res = self.call("limitless_capture", {"text": 42}, {"LIMITLESS_STATE": self.tmp.name})
        self.assertIsNone(res["value"])
        self.assertTrue(res["reason"])
        res = self.call("limitless_status", None, {"LIMITLESS_STATE": "/definitely/not/here"})
        self.assertIsNone(res["value"])

    def test_capture_schema_requires_text(self):
        params = self.ctx.tools["limitless_capture"]["schema"]["parameters"]
        self.assertEqual(params["required"], ["text"])

    def test_catchup_tool_through_the_handler(self):
        env = {"LIMITLESS_STATE": str(FIX), "LIMITLESS_OWNER_DBS": str(owner_db(Path(self.tmp.name) / "o.db"))}
        res = self.call("limitless_catchup", env=env)
        self.assertEqual(set(res), {"value", "modality", "age_h", "evidence_tier", "label"})
        self.assertEqual(res["label"], {"label": "stale", "tier": "T1", "modality": "messages"})  # last seen 30 h ago
        self.assertEqual(res["value"]["label"], {"label": "away", "tier": "T1", "modality": "messages"})
        self.assertEqual(res["modality"], "messages")
        self.assertTrue(res["value"]["lines"][0].startswith("[limitless] catch-up"))
        self.assertFalse(any(c.isdigit() for c in "".join(res["value"]["lines"])))

    def test_catchup_hook_injects_once_after_the_card(self):
        self.assertEqual(len(self.ctx.hooks["pre_llm_call"]), 3)   # card, catch-up, autonomy line
        hook = self.ctx.hooks["pre_llm_call"][1]
        env = {"LIMITLESS_STATE": str(FIX), "LIMITLESS_OWNER_DBS": str(owner_db(Path(self.tmp.name) / "o.db"))}
        kw = dict(session_id="s", user_message="how did I sleep", conversation_history=[], is_first_turn=True, model="m",
                  platform="cli", sender_id="u")
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(time, "time", return_value=NOW):
            first, second = hook(**kw), hook(**kw)
        self.assertTrue(first["context"].startswith("[limitless] catch-up"), first)
        self.assertIsNone(second)

    def test_hook_injects_the_card(self):
        hook = self.ctx.hooks["pre_llm_call"][0]
        with mock.patch.dict(os.environ, {"LIMITLESS_STATE": str(FIX)}, clear=True), \
                mock.patch.object(time, "time", return_value=NOW):
            out = hook(session_id="s", user_message="how did I sleep", conversation_history=[], is_first_turn=True,
                       model="m", platform="cli", sender_id="u")
        self.assertIn("readiness low (imported)", out["context"])

    def test_unrelated_turn_injects_zero_bytes(self):
        """Re-enable gate: a turn that is not about sleep/energy/focus/habits gets nothing from either hook."""
        env = {"LIMITLESS_STATE": str(FIX), "LIMITLESS_OWNER_DBS": str(owner_db(Path(self.tmp.name) / "o.db"))}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(time, "time", return_value=NOW):
            for hook in self.ctx.hooks["pre_llm_call"]:
                for msg in ("fix the failing CI job", "open the window", "what is the weather", "", None):
                    out = hook(session_id="s", user_message=msg, conversation_history=[], is_first_turn=True,
                               model="m", platform="cli", sender_id="u")
                    self.assertIsNone(out, msg)

    def _bytes(self, msg, platform="cli", extra_env=None):
        """Total bytes both registered hooks inject for one turn (the Phase 4 byte probe)."""
        self._n = getattr(self, "_n", 0) + 1  # a fresh owner db per probe: the catch-up fires once per session
        env = {"LIMITLESS_STATE": str(FIX), "LIMITLESS_OWNER_DBS": str(owner_db(Path(self.tmp.name) / f"p{self._n}.db")),
               **(extra_env or {})}
        n = 0
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(time, "time", return_value=NOW):
            for hook in self.ctx.hooks["pre_llm_call"]:
                out = hook(session_id="s-" + platform, user_message=msg, conversation_history=[], is_first_turn=True,
                           model="m", platform=platform, sender_id="u")
                n += len(out["context"].encode()) if out else 0
        return n

    def test_long_work_prompt_with_domain_words_injects_zero_bytes(self):
        """Replay of the tek cron leak (09:03:53, 225 B): a long skill/work prompt that says health, focus, energy,
        stress, habits, recovery, workout and even sleep is not Kevin asking about himself."""
        work = ('[IMPORTANT: The user has invoked the "upstream-contribution" skill, indicating they want you to '
                "follow its instructions.]\n" + "Check the health endpoint, focus on the failing job, keep energy on "
                "the recovery path, reduce stress on CI, good habits: run the workout fixture, time.sleep(1). " * 40)
        self.assertGreater(len(work), 2048)
        for platform in ("cron", "cli", "telegram", "subagent"):
            self.assertEqual(self._bytes(work, platform), 0, platform)

    def test_short_generic_work_turn_with_domain_word_injects_zero_bytes(self):
        """A short turn is still work unless it is about the user: no first-person reference, no card."""
        for msg in ("fix the health check", "focus on the failing test", "add a sleep between retries",
                    "check the recovery path", "reduce stress on the db", "the energy dashboard is broken"):
            self.assertEqual(self._bytes(msg), 0, msg)

    def test_scheduled_and_delegated_turns_inject_zero_bytes(self):
        for platform in ("cron", "subagent"):
            self.assertEqual(self._bytes("how did I sleep", platform), 0, platform)

    def _with_policy_source(self, source):
        """A stand-in ``hermes_cli.plugin_session`` whose ``session_source()`` is the gateway launch policy's label."""
        import types
        pkg, mod = types.ModuleType("hermes_cli"), types.ModuleType("hermes_cli.plugin_session")
        setattr(mod, "session_source", lambda: source)
        setattr(pkg, "plugin_session", mod)
        return mock.patch.dict(sys.modules, {"hermes_cli": pkg, "hermes_cli.plugin_session": mod})

    def test_kanban_and_oneshot_platforms_inject_zero_bytes(self):
        """northstar ROT_BACKGROUND = {kanban, cron, subagent, oneshot}: background turns get 0 B, even naming limitless."""
        for platform in ("kanban", "oneshot"):
            for msg in ("how did I sleep", "Use tool_search with the query 'limitless feynman'"):
                self.assertEqual(self._bytes(msg, platform), 0, (platform, msg))

    def test_every_machine_paced_source_injects_zero_bytes(self):
        """cron/subagent/kanban/oneshot/tool/batch/api/api_server/webhook/curator: 0 B as platform and as session source,
        while the same wellbeing question on an attended source still gets the card."""
        sources = ("cron", "subagent", "kanban", "oneshot", "tool", "batch", "api", "api_server", "webhook", "curator")
        for src in sources:
            for msg in ("how did I sleep", "limitless status"):
                self.assertEqual(self._bytes(msg, src), 0, ("platform", src, msg))
                self.assertEqual(self._bytes(msg, "cli", {"HERMES_SESSION_SOURCE": src}), 0, ("source", src, msg))
                with self._with_policy_source(src):
                    self.assertEqual(self._bytes(msg, "cli"), 0, ("policy", src, msg))
        self.assertGreater(self._bytes("how did I sleep", "cli", {"HERMES_SESSION_SOURCE": "gui"}), 0)

    def test_kanban_session_source_injects_zero_bytes(self):
        """A dispatched kanban worker runs with platform=cli and HERMES_SESSION_SOURCE=kanban (kanban_db_dispatch)."""
        for msg in ("limitless status", "Byte probe (limitless)", "how did I sleep"):
            self.assertEqual(self._bytes(msg, "cli", {"HERMES_SESSION_SOURCE": "kanban"}), 0, msg)

    def test_oneshot_session_source_injects_zero_bytes(self):
        """A gateway-hosted ``hermes -z`` turn: platform=cli, HERMES_SESSION_SOURCE bound "", launch policy source oneshot
        (the 12-05 tek probes at 11:12, 11:14, 11:19 got the 223 B card)."""
        msg = "Use tool_search with the query 'limitless feynman' and reply with only its raw JSON"
        with self._with_policy_source("oneshot"):
            self.assertEqual(self._bytes(msg, "cli"), 0)
            self.assertEqual(self._bytes("how did I sleep", "cli"), 0)
        self.assertEqual(self._bytes("how did I sleep", "cli", {"HERMES_SESSION_SOURCE": "oneshot"}), 0)

    def test_attended_session_sources_still_get_the_card(self):
        """Kevin's GUI / TUI / Telegram turns about himself keep the card."""
        for source in ("gui", "tui", "cli", ""):
            with self._with_policy_source(source):
                self.assertGreater(self._bytes("how did I sleep", "cli"), 0, source)
                self.assertGreater(self._bytes("limitless status", "cli", {"HERMES_SESSION_SOURCE": source}), 0, source)
        self.assertGreater(self._bytes("how did I sleep", "telegram", {"HERMES_SESSION_SOURCE": "telegram"}), 0)

    def test_unreadable_session_source_keeps_message_only_scoping(self):
        from limitless import hook_scope
        import types
        broken = types.ModuleType("hermes_cli.plugin_session")  # no session_source: ImportError on the from-import
        with mock.patch.dict(sys.modules, {"hermes_cli.plugin_session": broken}), \
                mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(hook_scope.session_sources(), ())
            self.assertTrue(hook_scope.in_domain("how did I sleep", "cli"))

    def test_own_wellbeing_questions_still_get_the_card(self):
        for msg in ("how did I sleep", "am I tired today?", "my focus is shot", "how's my energy",
                    "did I keep my habits", "should I work out, how is my recovery", "limitless status"):
            self.assertGreater(self._bytes(msg), 0, msg)
        self.assertGreater(self._bytes("how did I sleep", "telegram"), 0)

    def test_hook_scope_config_always_restores_every_turn_injection(self):
        from limitless import hook_scope
        calls = []
        hook = hook_scope.scoped(lambda **kw: calls.append(kw) or {"context": "x"}, {"hook_scope": "always"})
        self.assertEqual(hook(user_message="fix CI"), {"context": "x"})
        off = hook_scope.scoped(lambda **kw: {"context": "x"}, {"hook_scope": "off"})
        self.assertIsNone(off(user_message="how did I sleep"))


if __name__ == "__main__":
    unittest.main()
