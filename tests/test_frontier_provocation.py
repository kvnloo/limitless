"""Tests for Track 3 bidirectional co-evolution: Sacred Flow Gate, Anti-Sycophancy Validator,
.out-of-scope taste ledger, pull-only HTML brief renderer, and CLI. Synthetic fixtures only."""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import itertools
import json
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from hermetic_env import child_env

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from limitless import decision_window, frontier_provocation as fp, out_of_scope  # noqa: E402

BANNED_GATE_WORDS = re.compile(r"(?i)\b(must|should|streak|missed|failed)\b")
CLOCK_GATE_WORDS = re.compile(r"(?i)\d|\b(o'clock|noon|midnight|a\.m\.|p\.m\.|hours?|minutes?)\b")


def valid_card(**overrides):
    card = {
        "topic_key": "prefix-cache-cross-repo-drift",
        "kind": "blind_spot",
        "title": "Shared prompt prefixes can mask stale cross-module assumptions",
        "thesis": (
            "Reusing cached system context across unrelated repositories can raise subtle API "
            "mismatch errors during multi-file refactors."
        ),
        "evidence_refs": [
            {
                "url": "https://arxiv.org/abs/2401.00001",
                "verified": True,
                "title": "Long-context attention drift benchmark",
            },
            {
                "domain": "eval-harness.example.org",
                "artifact_id": "refactor-suite-v2",
                "verified": True,
                "title": "Paired cold vs warm cache diff eval",
            },
        ],
        "counterargument": (
            "Resetting prefix caches between repositories increases token latency and cost by 35% "
            "on small read-only lookups where context drift is rare."
        ),
        "falsifiable_test": (
            "Run 20 paired multi-file refactors with cold vs warm prefix caches and compare "
            "first-pass unit test pass rate."
        ),
    }
    card.update(overrides)
    return card


def open_peak_state(**overrides):
    state = {
        "asleep": False,
        "quiet": "on",
        "focus_block": "between blocks",
        "mode": "none",
        "window": "peak",
    }
    state.update(overrides)
    return state


class SacredFlowGateGrid(unittest.TestCase):
    def test_complete_state_grid_zero_interruptions(self):
        asleep_vals = (True, False, None, "unknown", 1, 0)
        quiet_vals = ("on", "off", "quiet tonight", "snoozed", None, "unknown")
        focus_vals = ("in a block", "between blocks", None, "unknown")
        mode_vals = ("none", "brainstorm", "pm", "copilot", "focused", "meditation", None, "unknown")
        window_vals = ("peak", "trough", "anytime", "wind_down", "asleep", None, "unknown")
        spent_vals = (False, True, None, 1)

        total = 0
        delivered = 0
        held = 0
        for asleep, quiet, focus_block, mode, window, spent in itertools.product(
            asleep_vals, quiet_vals, focus_vals, mode_vals, window_vals, spent_vals
        ):
            total += 1
            state = {
                "asleep": asleep,
                "quiet": quiet,
                "focus_block": focus_block,
                "mode": mode,
                "window": window,
            }
            dec = fp.can_surface_provocation(state, peak_brief_spent=spent)
            should_deliver = (
                type(asleep) is bool and asleep is False
                and quiet == "on"
                and focus_block == "between blocks"
                and mode in fp.ALLOWED_MODES
                and window == "peak"
                and type(spent) is bool and spent is False
            )
            if should_deliver:
                self.assertEqual(dec.action, fp.DELIVER, (state, spent, dec))
                delivered += 1
            else:
                self.assertEqual(dec.action, fp.HOLD, (state, spent, dec))
                held += 1
            self.assertTrue(dec.reason, (state, spent))
            self.assertIsNone(CLOCK_GATE_WORDS.search(dec.reason), dec.reason)
            self.assertIsNone(BANNED_GATE_WORDS.search(dec.reason), dec.reason)

        # Exactly 4 allowed modes x 1 open configuration = 4 deliver cells out of 32,256 total.
        self.assertEqual(total, 6 * 6 * 4 * 8 * 7 * 4)
        self.assertEqual(delivered, len(fp.ALLOWED_MODES))
        self.assertEqual(held, total - len(fp.ALLOWED_MODES))

    def test_exact_hold_reasons_by_priority(self):
        self.assertIn("asleep", fp.can_surface_provocation(open_peak_state(asleep=True)).reason)
        self.assertIn("quiet", fp.can_surface_provocation(open_peak_state(quiet="snoozed")).reason)
        self.assertIn("focus block", fp.can_surface_provocation(open_peak_state(focus_block="in a block")).reason)
        self.assertIn("focused mode", fp.can_surface_provocation(open_peak_state(mode="focused")).reason)
        self.assertIn("protected", fp.can_surface_provocation(open_peak_state(mode="meditation")).reason)
        self.assertIn("trough", fp.can_surface_provocation(open_peak_state(window="trough")).reason)
        self.assertIn("already spent", fp.can_surface_provocation(open_peak_state(), peak_brief_spent=True).reason)

    def test_window_state_direct_and_embedded(self):
        peak_ws = decision_window.WindowState(cls="peak", since="wake", source="events", confidence=0.95)
        self.assertEqual(fp.can_surface_provocation(peak_ws, peak_brief_spent=False).action, fp.DELIVER)
        self.assertEqual(fp.can_surface_provocation(peak_ws, peak_brief_spent=True).action, fp.HOLD)

        focus_ws = decision_window.WindowState(cls="peak", since="focus_start", hold_asks=True, confidence=1.0)
        self.assertEqual(fp.can_surface_provocation(focus_ws, peak_brief_spent=False).action, fp.HOLD)

        low_conf_ws = decision_window.WindowState(cls="peak", since="wake", confidence=0.2)
        self.assertEqual(fp.can_surface_provocation(low_conf_ws, peak_brief_spent=False).action, fp.HOLD)

        for cls in ("trough", "anytime", "wind_down", "asleep", "unknown"):
            ws = decision_window.WindowState(cls=cls, confidence=1.0)
            self.assertEqual(fp.can_surface_provocation(ws, peak_brief_spent=False).action, fp.HOLD, cls)

        # Embedded WindowState inside propose_state mapping
        self.assertEqual(fp.can_surface_provocation(open_peak_state(window=peak_ws)).action, fp.DELIVER)
        self.assertEqual(fp.can_surface_provocation(open_peak_state(window=focus_ws)).action, fp.HOLD)
        self.assertEqual(fp.can_surface_provocation(open_peak_state(window=low_conf_ws)).action, fp.HOLD)

    def test_pull_request_override_and_bad_inputs(self):
        # Explicit pull request delivers on demand; non-bool truthy lookalike does not.
        dec = fp.can_surface_provocation(open_peak_state(window="trough"), peak_brief_spent=True, pull_request=True)
        self.assertEqual(dec.action, fp.DELIVER)
        self.assertIn("pull request", dec.reason)
        self.assertEqual(
            fp.can_surface_provocation(open_peak_state(window="trough"), pull_request=1).action,  # type: ignore[arg-type]
            fp.HOLD,
        )
        for bad in (None, {}, [], "peak", 42):
            self.assertEqual(fp.can_surface_provocation(bad).action, fp.HOLD, bad)


class AntiSycophancyValidator(unittest.TestCase):
    def test_accepts_all_valid_kinds_and_reference_formats(self):
        for kind in fp.KINDS:
            verdict = fp.validate_provocation(valid_card(kind=kind))
            self.assertTrue(verdict["ok"], (kind, verdict))
            self.assertEqual(verdict["kind"], kind)
            self.assertEqual(verdict["evidence_count"], 2)
            self.assertFalse(verdict["out_of_scope"])

        # Plain verified primary URI strings across distinct namespaces also pass
        card = valid_card(
            evidence_refs=[
                "https://dl.acm.org/doi/10.1145/1234567",
                "doi:10.1038/s41586-024-00001-x",
            ]
        )
        verdict = fp.validate_provocation(card)
        self.assertTrue(verdict["ok"], verdict)
        self.assertEqual(len(verdict["evidence_domains"]), 2)

    def test_rejects_invalid_kind_and_missing_core_fields(self):
        self.assertFalse(fp.validate_provocation("not-a-dict")["ok"])
        for bad_kind in ("hot_take", "", None, 1):
            v = fp.validate_provocation(valid_card(kind=bad_kind))
            self.assertFalse(v["ok"], bad_kind)
            self.assertTrue(any("kind" in e for e in v["errors"]), v["errors"])

        self.assertFalse(fp.validate_provocation(valid_card(topic_key="   "))["ok"])
        self.assertFalse(fp.validate_provocation(valid_card(title=""))["ok"])
        self.assertFalse(fp.validate_provocation(valid_card(thesis="short"))["ok"])

    def test_rejects_single_source_and_duplicate_domains(self):
        # Single source
        single = fp.validate_provocation(valid_card(evidence_refs=["https://arxiv.org/abs/2401.00001"]))
        self.assertFalse(single["ok"])
        self.assertTrue(any("insufficient evidence" in e for e in single["errors"]), single["errors"])

        # Empty / missing refs
        self.assertFalse(fp.validate_provocation(valid_card(evidence_refs=[]))["ok"])
        self.assertFalse(fp.validate_provocation(valid_card(evidence_refs="https://arxiv.org/abs/1"))["ok"])

        # Duplicate exact domain
        dup_exact = fp.validate_provocation(
            valid_card(
                evidence_refs=[
                    "https://example.org/research/study-a",
                    "https://example.org/research/study-b",
                ]
            )
        )
        self.assertFalse(dup_exact["ok"])
        self.assertTrue(any("duplicate evidence domains" in e for e in dup_exact["errors"]), dup_exact["errors"])

        # Subdomain spoofing collapses to same base domain
        dup_sub = fp.validate_provocation(
            valid_card(
                evidence_refs=[
                    "https://www.example.org/paper-1",
                    "https://blog.example.org/paper-2",
                ]
            )
        )
        self.assertFalse(dup_sub["ok"])
        self.assertTrue(any("duplicate evidence domains" in e for e in dup_sub["errors"]), dup_sub["errors"])

        # arxiv: URN and https://arxiv.org/... collapse to same domain
        dup_alias = fp.validate_provocation(
            valid_card(
                evidence_refs=[
                    "https://arxiv.org/abs/2401.00001",
                    "arxiv:2401.00002",
                ]
            )
        )
        self.assertFalse(dup_alias["ok"])
        self.assertTrue(any("duplicate evidence domains" in e for e in dup_alias["errors"]), dup_alias["errors"])

        # Duplicate artifact_id across structured dicts
        dup_art = fp.validate_provocation(
            valid_card(
                evidence_refs=[
                    {"domain": "lab-a.example.org", "artifact_id": "same-run", "verified": True},
                    {"domain": "lab-b.example.net", "artifact_id": "same-run", "verified": True},
                ]
            )
        )
        self.assertFalse(dup_art["ok"])
        self.assertTrue(any("duplicate evidence artifacts" in e for e in dup_art["errors"]), dup_art["errors"])

    def test_rejects_unverified_non_primary_and_unsafe_refs(self):
        unverified = fp.validate_provocation(
            valid_card(
                evidence_refs=[
                    {"url": "https://arxiv.org/abs/2401.00001", "verified": False},
                    {"url": "https://dl.acm.org/doi/10.1145/1234", "verified": True},
                ]
            )
        )
        self.assertFalse(unverified["ok"])
        self.assertTrue(any("verified" in e for e in unverified["errors"]))

        non_primary = fp.validate_provocation(
            valid_card(
                evidence_refs=[
                    {"url": "https://arxiv.org/abs/2401.00001", "primary": False},
                    {"url": "https://dl.acm.org/doi/10.1145/1234", "verified": True},
                ]
            )
        )
        self.assertFalse(non_primary["ok"])
        self.assertTrue(any("primary" in e for e in non_primary["errors"]))

        social_hype = fp.validate_provocation(
            valid_card(
                evidence_refs=[
                    {"url": "https://example.org/thread/1", "source_type": "social"},
                    {"url": "https://dl.acm.org/doi/10.1145/1234", "verified": True},
                ]
            )
        )
        self.assertFalse(social_hype["ok"])

        bare_home = fp.validate_provocation(
            valid_card(evidence_refs=["https://arxiv.org/", "https://dl.acm.org/doi/10.1145/1234"])
        )
        self.assertFalse(bare_home["ok"])

        js_url = fp.validate_provocation(
            valid_card(
                evidence_refs=[
                    {"url": "javascript:alert(1)", "domain": "evil.example", "artifact_id": "a1"},
                    "https://dl.acm.org/doi/10.1145/1234",
                ]
            )
        )
        self.assertFalse(js_url["ok"])

    def test_rejects_missing_or_sycophantic_counterargument_and_falsifiable_test(self):
        for bad_ca in (None, "", "   ", "none", "No downside!", "pure upside", "too short"):
            v = fp.validate_provocation(valid_card(counterargument=bad_ca))
            self.assertFalse(v["ok"], bad_ca)
            self.assertTrue(any("counterargument" in e for e in v["errors"]), (bad_ca, v["errors"]))

        for bad_ft in (None, "", "   ", "TBD", "feels right", "trust me", "check later"):
            v = fp.validate_provocation(valid_card(falsifiable_test=bad_ft))
            self.assertFalse(v["ok"], bad_ft)
            self.assertTrue(any("falsifiable_test" in e for e in v["errors"]), (bad_ft, v["errors"]))

    def test_rejects_out_of_scope_topics(self):
        ledger = [
            out_of_scope.build_entry(
                "Prefix-Cache-Cross-Repo-Drift",
                "already evaluated last quarter",
                dismissed_at="2026-12-01T00:00:00Z",
            )
        ]
        v = fp.validate_provocation(valid_card(), ledger)
        self.assertFalse(v["ok"])
        self.assertTrue(v["out_of_scope"])
        self.assertTrue(any("out-of-scope" in e for e in v["errors"]))

    def test_enforces_limitless_hard_canon_boundaries(self):
        dosing_cases = [
            "Try 300mg magnesium before wind-down for deeper synthesis",
            "Add 3 mg melatonin to stabilize recovery cycles",
            "Adopt a nootropic supplement stack to extend focus blocks",
            "Prescribe modafinil during high-load sprint stretches",
        ]
        for text in dosing_cases:
            v = fp.validate_provocation(valid_card(thesis=text))
            self.assertFalse(v["ok"], text)
            self.assertTrue(any("dosing" in e for e in v["errors"]), (text, v["errors"]))

        clinical_cases = [
            "Clinically proven to cure insomnia after three weeks of practice",
            "This wearable metric diagnoses burnout accurately across subjects",
            "Structured walks treat depression without further intervention",
        ]
        for text in clinical_cases:
            v = fp.validate_provocation(valid_card(thesis=text))
            self.assertFalse(v["ok"], text)
            self.assertTrue(any("clinical" in e for e in v["errors"]), (text, v["errors"]))

        shaming_cases = [
            "You failed to preserve your coding streak across the last sprint",
            "You must stop being lazy when reviewing architectural diffs",
            "You missed two deep sessions and are falling behind peers",
        ]
        for text in shaming_cases:
            v = fp.validate_provocation(valid_card(thesis=text))
            self.assertFalse(v["ok"], text)
            self.assertTrue(any("shaming" in e for e in v["errors"]), (text, v["errors"]))

        clock_cases = [
            "Run the frontier audit every morning at 8:00 AM before opening mail",
            "Trigger the wind-down challenge at 10pm regardless of events",
            "Re-evaluate active bets at noon and close open loops",
            "Start synthesis reviews at 7 o'clock to stay ahead",
        ]
        for text in clock_cases:
            v = fp.validate_provocation(valid_card(falsifiable_test=text))
            self.assertFalse(v["ok"], text)
            self.assertTrue(any("clock-time" in e for e in v["errors"]), (text, v["errors"]))


class OutOfScopeLedger(unittest.TestCase):
    def test_atomic_0600_persistence_and_deduplication(self):
        with tempfile.TemporaryDirectory() as td:
            st_dir = Path(td) / "state"
            path = out_of_scope.ledger_path(st_dir)
            self.assertEqual(path, st_dir / "out-of-scope.jsonl")

            # Dry run writes nothing
            dry = out_of_scope.record_dismissal(
                path, "Crypto-Alerts", "not relevant", dismissed_at=1_700_000_000.0, write=False
            )
            self.assertEqual(dry["action"], "would_write")
            self.assertFalse(dry["written"])
            self.assertFalse(path.exists())

            # Real write persists atomically with mode 0600 and no leftover tmp files
            res1 = out_of_scope.record_dismissal(
                path, "Crypto-Alerts", "not relevant", dismissed_at=1_700_000_000.0, write=True
            )
            self.assertEqual(res1["action"], "written")
            self.assertTrue(res1["written"])
            self.assertFalse(res1["deduplicated"])
            self.assertTrue(path.is_file())
            mode = stat.S_IMODE(path.stat().st_mode)
            self.assertEqual(mode, 0o600)
            self.assertEqual([p.name for p in st_dir.iterdir()], ["out-of-scope.jsonl"])

            # Deduplication across casing & whitespace
            res2 = out_of_scope.record_dismissal(
                path, "  crypto-alerts  ", "still not relevant", dismissed_at=1_700_000_100.0, write=True
            )
            self.assertEqual(res2["action"], "deduplicated")
            self.assertFalse(res2["written"])
            self.assertTrue(res2["deduplicated"])
            rows = out_of_scope.load_ledger(path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(set(rows[0]), {"concept_hash", "topic_key", "reason", "dismissed_at"})

            # Pure matching check
            self.assertTrue(out_of_scope.is_out_of_scope("CRYPTO-ALERTS", rows))
            self.assertTrue(out_of_scope.is_out_of_scope("crypto-alerts", rows))
            self.assertFalse(out_of_scope.is_out_of_scope("other-topic", rows))

            # Second distinct concept appends cleanly without touching the first
            res3 = out_of_scope.record_dismissal(
                path, "social-feed-digest", "low signal", dismissed_at=1_700_000_200.0, ttl_days=14, write=True
            )
            self.assertTrue(res3["written"])
            rows = out_of_scope.load_ledger(path)
            self.assertEqual([r["topic_key"] for r in rows], ["crypto-alerts", "social-feed-digest"])
            self.assertEqual(rows[1]["ttl_days"], 14)

    def test_ttl_expiry_fail_closed_and_upgrade_to_permanent(self):
        t0 = 1_700_000_000.0
        entry = out_of_scope.build_entry("temp-topic", "not this sprint", dismissed_at=t0, ttl_days=7)
        ledger = [entry]

        # Pure call without `now` stays fail-closed (never reads wall clock, never resurfaces)
        self.assertTrue(out_of_scope.is_out_of_scope("temp-topic", ledger))
        # Before expiry
        self.assertTrue(out_of_scope.is_out_of_scope("temp-topic", ledger, now=t0 + 6 * 86400))
        # At / after expiry
        self.assertFalse(out_of_scope.is_out_of_scope("temp-topic", ledger, now=t0 + 7 * 86400))

        # Upgrading a temporary TTL entry to permanent updates atomically without duplicating rows
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out-of-scope.jsonl"
            out_of_scope.record_dismissal(path, "temp-topic", "later", dismissed_at=t0, ttl_days=7, write=True)
            up = out_of_scope.record_dismissal(
                path, "temp-topic", "permanently out", dismissed_at=t0 + 86400, ttl_days=None, write=True
            )
            self.assertTrue(up["written"])
            rows = out_of_scope.load_ledger(path)
            self.assertEqual(len(rows), 1)
            self.assertNotIn("ttl_days", rows[0])
            self.assertTrue(out_of_scope.is_out_of_scope("temp-topic", rows, now=t0 + 365 * 86400))

    def test_corrupt_lines_ignored_and_validation_errors(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out-of-scope.jsonl"
            valid_row = out_of_scope.build_entry("good-topic", "nope", dismissed_at="2026-12-01T00:00:00Z")
            path.write_text("\nnot-json\n[]\n{\"empty\": 1}\n" + json.dumps(valid_row) + "\n", encoding="utf-8")
            rows = out_of_scope.load_ledger(path)
            self.assertEqual(len(rows), 1)
            self.assertTrue(out_of_scope.is_out_of_scope("good-topic", rows))

        with self.assertRaises(ValueError):
            out_of_scope.build_entry("   ", "reason", dismissed_at=1_700_000_000.0)
        with self.assertRaises(ValueError):
            out_of_scope.build_entry("topic", "reason", dismissed_at=1_700_000_000.0, ttl_days=-3)
        with self.assertRaises(ValueError):
            out_of_scope.build_entry("topic", "reason", dismissed_at=1_700_000_000.0, ttl_days=True)


class HtmlBriefRenderer(unittest.TestCase):
    def test_valid_output_and_html_escaping(self):
        xss = '<script>alert("xss")</script> & "quotes" \'single\''
        card = valid_card(
            topic_key="xss-test-topic",
            title=f"Blind spot {xss}",
            thesis=f"Architectural divergence {xss} across two codebases.",
            counterargument=f"Counterargument {xss} warns about latency regression.",
            falsifiable_test=f"Measure delta {xss} on twenty paired benchmark fixtures.",
            evidence_refs=[
                {"url": "https://arxiv.org/abs/2401.00001", "verified": True, "title": f"Paper {xss}"},
                {"domain": "eval.example.org", "artifact_id": "bench-1", "verified": True, "title": "Eval B"},
            ],
        )
        bad_card = valid_card(topic_key="single-source", evidence_refs=["https://arxiv.org/abs/2401.00001"])

        html_doc = fp.render_frontier_brief_html([card, bad_card], open_peak_state())
        self.assertTrue(html_doc.startswith("<!doctype html>"))
        self.assertIn("Frontier Provocation Brief", html_doc)
        self.assertIn("Steelman Counterargument", html_doc)
        self.assertIn("Falsifiable Test", html_doc)
        self.assertIn("Reply: Expand / Test / Dismiss", html_doc)
        self.assertIn("prefers-color-scheme: dark", html_doc)
        self.assertIn("var(--background", html_doc)
        self.assertIn("Proactive gate: deliver", html_doc)
        self.assertIn("Filtered out 1 card", html_doc)

        # Strict XSS verification: raw <script>alert must NEVER appear anywhere in HTML
        self.assertNotIn('<script>alert("xss")</script>', html_doc)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", html_doc)
        self.assertIn("https://arxiv.org/abs/2401.00001", html_doc)

    def test_empty_state_and_atomic_write(self):
        html_doc = fp.render_frontier_brief_html([], open_peak_state(mode="focused"))
        self.assertIn("No verified frontier provocations ready", html_doc)
        self.assertIn("Proactive gate: hold", html_doc)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "briefs"
            out_dir.mkdir()
            written = Path(fp.write_brief_html(out_dir, html_doc))
            self.assertTrue(written.is_file())
            self.assertEqual(stat.S_IMODE(written.stat().st_mode), 0o600)
            self.assertEqual(written.read_text(encoding="utf-8"), html_doc)


class CliIntegration(unittest.TestCase):
    CLI = str(ROOT / "bin" / "limitless-frontier-board")

    def _run(self, *args, state_dir: Path):
        return subprocess.run(
            [sys.executable, self.CLI, *args],
            env=child_env(LIMITLESS_STATE=str(state_dir)),
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_cli_check_window_validate_render_and_dismiss(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st_dir = root / "state"
            st_dir.mkdir()
            state_file = root / "state.json"
            state_file.write_text(json.dumps(open_peak_state()), encoding="utf-8")
            cards_file = root / "cards.json"
            cards_file.write_text(json.dumps([valid_card()]), encoding="utf-8")

            # 1. --check-window
            r = self._run("--check-window", "--state-file", str(state_file), "--json", state_dir=st_dir)
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout)
            self.assertEqual(data["action"], "deliver")
            self.assertTrue(data["allowed"])

            r_spent = self._run(
                "--check-window", "--state-file", str(state_file), "--peak-brief-spent", "--json", state_dir=st_dir
            )
            self.assertEqual(r_spent.returncode, 0, r_spent.stderr)
            self.assertEqual(json.loads(r_spent.stdout)["action"], "hold")

            # 2. --validate passes before dismissal
            r_val = self._run("--validate", str(cards_file), "--json", state_dir=st_dir)
            self.assertEqual(r_val.returncode, 0, r_val.stderr)
            self.assertTrue(json.loads(r_val.stdout)["ok"])

            # 3. --render read-only default (no file written without --write)
            out_html = root / "board.html"
            r_dry_render = self._run(
                "--render", str(cards_file), "--state-file", str(state_file), "--out", str(out_html), state_dir=st_dir
            )
            self.assertEqual(r_dry_render.returncode, 0, r_dry_render.stderr)
            self.assertFalse(out_html.exists())
            self.assertIn("<!doctype html>", r_dry_render.stdout)

            r_write_render = self._run(
                "--render", str(cards_file), "--state-file", str(state_file),
                "--out", str(out_html), "--write", state_dir=st_dir,
            )
            self.assertEqual(r_write_render.returncode, 0, r_write_render.stderr)
            self.assertTrue(out_html.is_file())
            self.assertEqual(stat.S_IMODE(out_html.stat().st_mode), 0o600)

            # 4. --dismiss dry run writes nothing
            ledger_file = st_dir / "out-of-scope.jsonl"
            r_dry_dis = self._run(
                "--dismiss", "prefix-cache-cross-repo-drift", "--reason", "not needed", "--json", state_dir=st_dir
            )
            self.assertEqual(r_dry_dis.returncode, 0, r_dry_dis.stderr)
            self.assertEqual(json.loads(r_dry_dis.stdout)["action"], "would_write")
            self.assertFalse(ledger_file.exists())

            # 5. --dismiss --write persists 0600 ledger and causes --validate to reject the topic!
            r_dis = self._run(
                "--dismiss", "prefix-cache-cross-repo-drift", "--reason", "not needed",
                "--write", "--json", state_dir=st_dir,
            )
            self.assertEqual(r_dis.returncode, 0, r_dis.stderr)
            self.assertTrue(json.loads(r_dis.stdout)["written"])
            self.assertEqual(stat.S_IMODE(ledger_file.stat().st_mode), 0o600)

            r_val_after = self._run("--validate", str(cards_file), "--json", state_dir=st_dir)
            self.assertEqual(r_val_after.returncode, 1)
            after_data = json.loads(r_val_after.stdout)
            self.assertFalse(after_data["ok"])
            self.assertTrue(after_data["results"][0]["out_of_scope"])


class DocsContract(unittest.TestCase):
    def test_doc_and_readme_links(self):
        doc = (ROOT / "docs" / "frontier-provocation.md").read_text(encoding="utf-8")
        for token in (
            "can_surface_provocation",
            "validate_provocation",
            "render_frontier_brief_html",
            "out-of-scope.jsonl",
            "is_out_of_scope",
            "bin/limitless-frontier-board",
            "blind_spot",
            "stepping_stone",
            "steelman_challenge",
        ):
            self.assertIn(token, doc)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("(docs/frontier-provocation.md)", readme)
        self.assertIn("limitless/out_of_scope.py", readme)
        self.assertIn("limitless/frontier_provocation.py", readme)


if __name__ == "__main__":
    unittest.main()
