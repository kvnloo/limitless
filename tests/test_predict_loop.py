"""Tests for Limitless Phase 1+2 Hermes-backend predictive loop, speculative prepare, and Ripple bridge."""
import hermetic_env  # noqa: F401
import json
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from limitless import one_tap, predict_hooks, predict_prepare, predict_push, predict_ripple, predict_sanity, predict_store  # noqa: E402
from test_plugin import FakeCtx, load_plugin  # noqa: E402

NOW = 1894708800.0


def _make_kanban_db(path: Path, now: float = NOW) -> Path:
    con = sqlite3.connect(str(path))
    try:
        con.execute(
            "CREATE TABLE tasks (id TEXT, title TEXT, body TEXT, status TEXT, "
            "assignee TEXT, created_at REAL, completed_at REAL)"
        )
        con.execute(
            "INSERT INTO tasks VALUES ('t_dead0001', 'Ship dev-standards PR #621', 'secret body never read', "
            "'done', 'matt', ?, ?)",
            (now - 3600, now - 1200),
        )
        con.execute(
            "INSERT INTO tasks VALUES ('t_beef0002', 'Roll out dev-standards after merge', 'secret body', "
            "'blocked', 'pc', ?, NULL)",
            (now - 1800,),
        )
        con.execute(
            "INSERT INTO tasks VALUES ('t_cafe0003', 'Run ABAB holdout eval', 'body', 'running', 'poteto', ?, NULL)",
            (now - 600,),
        )
        con.commit()
    finally:
        con.close()
    return path


def _make_asks_file(path: Path) -> Path:
    data = {
        "counts": {"ACTIVE_DROPPED": 48, "ALREADY_SHIPPED": 87, "IN_FLIGHT": 43, "SUPERSEDED_DECISION": 7},
        "active_by_lane": {"hermes_north_star": 42, "limitless_flow": 2, "os_prediction": 1, "other": 3},
        "top_active_north_star": [
            {
                "id": "z0live:A001",
                "repo": "z0live",
                "lane": "os_prediction",
                "theme": "low-latency prediction",
                "claim": "Pre-warm next intent before commit on phone and Ripple",
            }
        ],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class PredictStoreAndRankerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.st = Path(self.tmp.name) / "state"
        self.st.mkdir()
        self.store = predict_store.PredictStore(self.st)

    def test_private_perms_and_flow_protection_forces_silence(self):
        protected_ctx = {
            "surface": "phone",
            "event_kind": "kanban_completed",
            "at_boundary": True,
            "flow": {"asleep": False, "quiet": "on", "focus_block": "in a block", "mode": "none", "window": "peak"},
            "lanes": {"ready_review": 2, "blocked": 1, "active_asks": 5},
        }
        pred = self.store.predict_topk(protected_ctx)
        self.assertEqual(pred["top_intent"], "stay_silent")
        self.assertFalse(pred["surface_allowed"])
        self.assertEqual(pred["silence_reason"], "in_focus_block")

        self.store.write_now({"updated_at": NOW, "mode": "shadow"})
        self.store.record_episode(ts=NOW, ctx=protected_ctx, actual_intent="stay_silent", prediction=pred)
        self.assertEqual(self.store.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.store.now_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.store.episodes_path.stat().st_mode & 0o777, 0o600)

    def test_calibration_raises_threshold_on_high_dismiss_rate(self):
        for i in range(8):
            pid = f"pred_neg_{i}"
            self.store.record_shadow(
                ts=NOW + i, prediction_id=pid, intent="next_followup", p=0.7,
                source="rule_baseline", surface="phone", outcome="shown",
            )
            self.store.record_feedback(ts=NOW + i + 1, prediction_id=pid, outcome="dismissed")
        cal = self.store.calibration()
        self.assertEqual(cal["status"], "raised_for_silence")
        self.assertGreater(cal["surface_threshold"], predict_store.DEFAULT_SURFACE_THRESHOLD)

    def test_abab_holdout_ranker_promotes_only_when_beating_baseline(self):
        # 1. Insufficient episodes stays inactive
        m0 = self.store.retrain(now=NOW)
        self.assertFalse(m0["active"])
        self.assertEqual(m0["reason"], "insufficient_episodes")

        # 2. Seed synthetic phone/Ripple episodes where actual user behavior diverges from baseline:
        #    - On phone session_open in peak window with ready_review=1 & asks=5, user always picks next_north_star
        #    - On ripple kanban_blocked with ready_review=1, user always picks unblock_batch
        #    Baseline picks review_ready_work on the first and stays split on the second.
        for i in range(40):
            if i % 2 == 0:
                ctx = {
                    "surface": "phone",
                    "event_kind": "session_open",
                    "at_boundary": True,
                    "flow": {"asleep": False, "quiet": "on", "focus_block": "between blocks", "mode": "none", "window": "peak"},
                    "lanes": {"ready_review": 1, "blocked": 0, "active_asks": 10},
                }
                actual = "next_north_star"
            else:
                ctx = {
                    "surface": "ripple",
                    "event_kind": "kanban_blocked",
                    "at_boundary": True,
                    "flow": {"asleep": False, "quiet": "on", "focus_block": "between blocks", "mode": "none", "window": "trough"},
                    "lanes": {"ready_review": 1, "blocked": 2, "active_asks": 0},
                }
                actual = "unblock_batch"
            pred = self.store.predict_topk(ctx)
            self.store.record_episode(ts=NOW - (40 - i) * 600, ctx=ctx, actual_intent=actual, prediction=pred)

        trained = self.store.retrain(now=NOW)
        self.assertTrue(trained["active"], trained)
        self.assertEqual(trained["reason"], "promoted_on_holdout")
        self.assertGreater(trained["ranker_hit1"], trained["baseline_hit1"])

        # Subsequent prediction uses ranker_v1 and picks next_north_star
        probe_ctx = {
            "surface": "phone",
            "event_kind": "session_open",
            "at_boundary": True,
            "flow": {"asleep": False, "quiet": "on", "focus_block": "between blocks", "mode": "none", "window": "peak"},
            "lanes": {"ready_review": 1, "blocked": 0, "active_asks": 10},
        }
        after = self.store.predict_topk(probe_ctx)
        self.assertEqual(after["source"], "ranker_v1")
        self.assertEqual(after["top_intent"], "next_north_star")


class PredictPrepareAndRippleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.st = self.root / "state"
        self.st.mkdir()
        self.kb = _make_kanban_db(self.root / "kanban.db", now=NOW)
        self.asks = _make_asks_file(self.root / "dropped-asks-reconciled.json")
        self.ripple_dir = self.root / "ripple"
        self.ripple_dir.mkdir()
        (self.ripple_dir / "launch.json").write_text(json.dumps({"canvas": "http://127.0.0.1:43260"}))

    def test_speculative_prepare_and_ripple_publish_dedupe_and_flow_gate(self):
        env = {
            "LIMITLESS_STATE": str(self.st),
            "LIMITLESS_PREDICT_LOOP": "ripple",
            "LIMITLESS_KANBAN_DB": str(self.kb),
            "LIMITLESS_ASKS_STATE": str(self.asks),
            "LIMITLESS_RIPPLE_DIR": str(self.ripple_dir),
        }
        res = predict_prepare.run_cycle(
            self.st,
            now=NOW,
            event_kind="kanban_completed",
            surface="ripple",
            at_boundary=True,
            do_prepare=True,
            publish_ripple_fn=lambda **kw: predict_ripple.publish_now_card(**dict(kw, force=True)),
            env=env,
        )
        items = res["prepare_cache"]["items"]
        self.assertIn("review_ready_work", items)
        art = items["review_ready_work"]
        self.assertTrue(art["what_changed"])
        self.assertTrue(art["not_checked"])
        self.assertTrue(one_tap.is_one_tap(art["one_tap_line"]))
        self.assertEqual(art["one_tap_line"], "Reply: Commit / Dismiss / Snooze")

        # Ripple agent.jsonl got exactly one reply matching canvas_server.py schema
        self.assertTrue(res["ripple"]["published"])
        self.assertEqual(res["ripple"]["status"], "published_to_ripple")
        agent_lines = (self.ripple_dir / "agent.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(agent_lines), 1)
        row = json.loads(agent_lines[0])
        self.assertEqual(row["seq"], 0)
        self.assertEqual(row["turn"], "limitless-now")
        self.assertIn("What changed:", row["text"])
        self.assertIn("Not checked:", row["text"])
        self.assertIn("Reply: Commit / Dismiss / Snooze", row["text"])

        # Repeat without force deduplicates (unchanged)
        store = predict_store.PredictStore(self.st, env)
        pred_allowed = dict(res["prediction"], surface_allowed=True)
        dup = predict_ripple.publish_now_card(
            store=store,
            now_packet=res["now"],
            prediction=pred_allowed,
            prepare_cache=res["prepare_cache"],
            now=NOW + 5,
            env=env,
            force=False,
        )
        self.assertFalse(dup["published"])
        self.assertEqual(dup["status"], "unchanged")
        self.assertEqual(len((self.ripple_dir / "agent.jsonl").read_text(encoding="utf-8").splitlines()), 1)

        # Flow protection holds card cleanly
        asleep_now = dict(res["now"], flow={"asleep": True, "quiet": "on", "focus_block": "between blocks", "mode": "none"})
        held = predict_ripple.publish_now_card(
            store=store,
            now_packet=asleep_now,
            prediction=pred_allowed,
            prepare_cache=res["prepare_cache"],
            now=NOW + 10,
            env=env,
            force=False,
        )
        self.assertFalse(held["published"])
        self.assertEqual(held["status"], "held_for_flow")
        self.assertEqual(held["reason"], "asleep")


class PredictHooksAndToolsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.st = self.root / "state"
        self.st.mkdir()
        self.kb = _make_kanban_db(self.root / "kanban.db", now=NOW)
        self.asks = _make_asks_file(self.root / "dropped-asks-reconciled.json")

    def test_hooks_inert_when_off_and_capture_without_raw_text_when_enabled(self):
        env_off = {"LIMITLESS_STATE": str(self.st)}
        hooks_off = predict_hooks.make_hooks(env=env_off, clock=lambda: NOW, sync=True)
        self.assertIsNone(hooks_off["post_gateway_admission"](text="super-secret-phone-text", platform="telegram"))
        self.assertFalse((self.st / "predict").exists())

        env_on = {
            "LIMITLESS_STATE": str(self.st),
            "LIMITLESS_PREDICT_LOOP": "prepare",
            "LIMITLESS_KANBAN_DB": str(self.kb),
            "LIMITLESS_ASKS_STATE": str(self.asks),
        }
        hooks = predict_hooks.make_hooks(env=env_on, clock=lambda: NOW, sync=True)
        # Inbound phone turn passes through untouched (returns None) and never logs raw text
        self.assertIsNone(hooks["post_gateway_admission"](text="please review PR secret-token-xyz", platform="telegram"))
        hooks["post_llm_call"](platform="telegram")
        hooks["kanban_task_completed"](task_id="t_dead0001", assignee="matt")

        store = predict_store.PredictStore(self.st, env_on)
        now_pkt = store.read_now()
        self.assertEqual(now_pkt["schema"], predict_store.NOW_SCHEMA)
        self.assertEqual(now_pkt["lanes"]["blocked"], 1)
        self.assertIn("review_ready_work", store.read_prepare_cache()["items"])

        raw_eps = store.episodes_path.read_text(encoding="utf-8")
        self.assertNotIn("secret-token-xyz", raw_eps)

        # Bare 1-tap "Commit" reply on phone records committed feedback automatically
        self.assertIsNone(hooks["post_gateway_admission"](text="Commit!", platform="telegram"))
        # Negative reaction logs dismissed feedback automatically
        hooks["gateway_platform_event"](platform="telegram", event_type="reaction", payload={"emoji": "👎"})
        outcomes = [r["outcome"] for r in store.read_shadow()]
        self.assertIn("committed", outcomes)
        self.assertIn("dismissed", outcomes)

    def test_host_valid_hooks_feature_detection(self):
        fake_host = types.ModuleType("hermes_cli.plugins")
        fake_host.VALID_HOOKS = frozenset({"post_gateway_admission", "post_llm_call"})
        ctx = FakeCtx()
        with mock.patch.dict(sys.modules, {"hermes_cli.plugins": fake_host}):
            n = predict_hooks.register(ctx, clock=lambda: NOW)
        self.assertEqual(n, 2)
        self.assertEqual(sorted(ctx.hooks), ["post_gateway_admission", "post_llm_call"])

    def test_plugin_tools_now_predict_feedback_envelopes_and_zero_prompt_rot(self):
        ctx = FakeCtx()
        load_plugin().register(ctx)
        self.assertEqual(len(ctx.hooks["pre_llm_call"]), 3)  # unchanged: 0 new pre_llm_call hooks

        env = {
            "LIMITLESS_STATE": str(self.st),
            "LIMITLESS_PREDICT_LOOP": "prepare",
            "LIMITLESS_KANBAN_DB": str(self.kb),
            "LIMITLESS_ASKS_STATE": str(self.asks),
        }
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("time.time", return_value=NOW):
            now_res = json.loads(ctx.tools["limitless_now"]["handler"]({"refresh": True}))
            pred_res = json.loads(ctx.tools["limitless_predict"]["handler"]({"prepare": True}))
            pid = pred_res["value"]["prediction"]["prediction_id"]
            fb_res = json.loads(
                ctx.tools["limitless_predict_feedback"]["handler"]({"prediction_id": pid, "outcome": "committed"})
            )

        for res in (now_res, pred_res, fb_res):
            self.assertEqual(res["modality"], "derived")
            self.assertIsNotNone(res["value"])
            self.assertEqual(res["label"]["tier"], "T1")
            self.assertFalse(any(ch.isdigit() for ch in res["label"]["label"]), res["label"])

        self.assertIn("review_ready_work", pred_res["value"]["prepared"])
        self.assertEqual(fb_res["value"]["recorded"]["outcome"], "committed")


class Phase3CommitPushAndSanityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.st = self.root / "state"
        self.st.mkdir()
        self.kb = _make_kanban_db(self.root / "kanban.db", now=NOW)
        self.asks = _make_asks_file(self.root / "dropped-asks-reconciled.json")

    def _seed_prepared(self, env):
        return predict_prepare.run_cycle(
            self.st,
            now=NOW,
            event_kind="kanban_completed",
            surface="phone",
            at_boundary=True,
            do_prepare=True,
            env=env,
        )

    def test_bare_commit_rewrites_once_and_never_hijacks_normal_text_or_expired(self):
        env_off = {
            "LIMITLESS_STATE": str(self.st),
            "LIMITLESS_PREDICT_LOOP": "prepare",
            "LIMITLESS_KANBAN_DB": str(self.kb),
            "LIMITLESS_ASKS_STATE": str(self.asks),
        }
        self._seed_prepared(env_off)
        hooks_off = predict_hooks.make_hooks(env=env_off, clock=lambda: NOW + 5, sync=True)
        self.assertIsNone(hooks_off["pre_gateway_dispatch"](event=types.SimpleNamespace(text="Commit")))

        env_active = dict(env_off, LIMITLESS_PREDICT_LOOP="active")
        hooks = predict_hooks.make_hooks(env=env_active, clock=lambda: NOW + 5, sync=True)
        # Normal prose mentioning "commit" is never rewritten
        self.assertIsNone(hooks["pre_gateway_dispatch"](event=types.SimpleNamespace(text="commit this file please")))
        # Bare 1-tap "Commit!" rewrites to the pre-warmed commit_prompt
        rewritten = hooks["pre_gateway_dispatch"](event=types.SimpleNamespace(text="Commit!"))
        self.assertIsNotNone(rewritten)
        self.assertEqual(rewritten["action"], "rewrite")
        self.assertIn("[Limitless Commit:", rewritten["text"])
        self.assertIn("t_dead0001", rewritten["text"])
        # Second bare "Commit" cannot double-fire because prediction_id is consumed
        self.assertIsNone(hooks["pre_gateway_dispatch"](event=types.SimpleNamespace(text="Commit")))

        # Expired artifact is never executed
        self._seed_prepared(env_active)
        hooks_late = predict_hooks.make_hooks(env=env_active, clock=lambda: NOW + 3600, sync=True)
        self.assertIsNone(hooks_late["pre_gateway_dispatch"](event=types.SimpleNamespace(text="Commit")))

    def test_fast_zero_token_dismiss_and_snooze_in_active_mode(self):
        env = {
            "LIMITLESS_STATE": str(self.st),
            "LIMITLESS_PREDICT_LOOP": "active",
            "LIMITLESS_KANBAN_DB": str(self.kb),
            "LIMITLESS_ASKS_STATE": str(self.asks),
        }
        self._seed_prepared(env)
        hooks = predict_hooks.make_hooks(env=env, clock=lambda: NOW + 5, sync=True)
        out = hooks["post_gateway_admission"](text="Dismiss", platform="telegram")
        self.assertEqual(out, {"action": "handled", "reply": predict_hooks.DISMISS_REPLY})
        # Consumed: second Dismiss passes through as normal
        self.assertIsNone(hooks["post_gateway_admission"](text="Dismiss", platform="telegram"))

        self._seed_prepared(env)
        out_sn = hooks["post_gateway_admission"](text="snooze.", platform="telegram")
        self.assertEqual(out_sn, {"action": "handled", "reply": predict_hooks.SNOOZE_REPLY})

    def test_phone_push_honors_opt_in_flow_gate_one_tap_and_dedupe(self):
        env_off = {
            "LIMITLESS_STATE": str(self.st),
            "LIMITLESS_PREDICT_LOOP": "active",
            "LIMITLESS_KANBAN_DB": str(self.kb),
            "LIMITLESS_ASKS_STATE": str(self.asks),
        }
        res = self._seed_prepared(env_off)
        store = predict_store.PredictStore(self.st, env_off)
        art = store.active_prepared(now=NOW + 1)
        self.assertIsNotNone(art)
        pred_open = dict(res["prediction"], surface_allowed=True)

        # Off by default
        r_off = predict_push.evaluate_phone_nudge(
            store=store, now_packet=res["now"], prediction=pred_open, artifact=art, now=NOW + 1, env=env_off
        )
        self.assertEqual(r_off["verdict"], "off")
        self.assertFalse(r_off["sent"])

        # Held during focus block even when opted in
        env_on = dict(env_off, LIMITLESS_PREDICT_PHONE_PUSH="on")
        blocked_now = dict(res["now"], flow={"asleep": False, "quiet": "on", "focus_block": "in a block", "mode": "none", "window": "peak"})
        r_hold = predict_push.evaluate_phone_nudge(
            store=store, now_packet=blocked_now, prediction=pred_open, artifact=art, now=NOW + 1, env=env_on
        )
        self.assertEqual(r_hold["verdict"], "hold")
        self.assertFalse(r_hold["sent"])

        # Delivers cleanly once when open, scrubs card IDs, passes one_tap, and deduplicates second attempt
        delivered = []
        open_now = dict(res["now"], flow={"asleep": False, "quiet": "on", "focus_block": "between blocks", "mode": "none", "window": "peak"})
        r_send = predict_push.evaluate_phone_nudge(
            store=store,
            now_packet=open_now,
            prediction=pred_open,
            artifact=art,
            now=NOW + 2,
            env=env_on,
            sender=lambda t, b: delivered.append((t, b)) or True,
        )
        self.assertTrue(r_send["sent"], r_send)
        self.assertEqual(len(delivered), 1)
        self.assertTrue(one_tap.is_one_tap(delivered[0][1]))
        self.assertIn("Why now:", delivered[0][1])
        self.assertNotIn("t_dead0001", delivered[0][1])

        r_dup = predict_push.evaluate_phone_nudge(
            store=store,
            now_packet=open_now,
            prediction=pred_open,
            artifact=art,
            now=NOW + 10,
            env=env_on,
            sender=lambda t, b: delivered.append((t, b)) or True,
        )
        self.assertFalse(r_dup["sent"])
        self.assertEqual(len(delivered), 1)

    def test_sanity_checker_passes_clean_state_and_catches_leaks_and_perms(self):
        env = {
            "LIMITLESS_STATE": str(self.st),
            "LIMITLESS_PREDICT_LOOP": "active",
            "LIMITLESS_KANBAN_DB": str(self.kb),
            "LIMITLESS_ASKS_STATE": str(self.asks),
        }
        self._seed_prepared(env)
        ctx = FakeCtx()
        load_plugin().register(ctx)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("time.time", return_value=NOW + 1):
            res = json.loads(ctx.tools["limitless_predict"]["handler"]({"sanity_check": True, "preview_phone_push": True}))
        self.assertTrue(res["value"]["sanity"]["ok"], res["value"]["sanity"])
        self.assertEqual(res["value"]["sanity"]["passed_count"], 7)
        self.assertEqual(res["label"]["label"], "sanity check ok")

        # Inject a forbidden raw-command row and loosen file perms -> sanity checker must catch both
        store = predict_store.PredictStore(self.st, env)
        with open(store.episodes_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"schema": "x", "command": "secret-cmd"}) + "\n")
        os.chmod(store.episodes_path, 0o644)
        bad = predict_sanity.run_sanity_check(self.st, now=NOW + 2, env=env)
        self.assertFalse(bad["ok"])
        self.assertIn("no_raw_text_leak", bad["failed"])
        self.assertIn("private_permissions", bad["failed"])


if __name__ == "__main__":
    unittest.main()
