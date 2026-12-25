"""The one meal intake contract: every entry point writes the same draft; nothing here logs a meal."""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from limitless import meal_intake as mi  # noqa: E402

NOW = 1796500000.0
FIXTURE = Path(__file__).parent / "fixtures" / "meal" / "intake_keys.json"


class Run:
    def __init__(self, rc=0):
        self.rc, self.calls = rc, []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, self.rc, "", "")


class TestContract(unittest.TestCase):
    def test_draft_shape_and_v1_compat(self):
        d = mi.make_draft("two eggs and toast", "Lunch", "Hermes", NOW, rand="ab12")
        self.assertEqual((d["v"], d["status"], d["source"], d["meal"], d["kind"]), (2, "draft", "hermes", "lunch", "meal"))
        self.assertTrue(d["id"].endswith("-ab12") and mi.valid(d))
        v1 = {"v": 1, "id": "20261205T120000-ab12", "source": "z0live", "text": "two eggs", "created": "x", "status": "draft"}
        self.assertTrue(mi.valid(v1))

    def test_refusals(self):
        for bad in ("", "   ", "x" * 2001, "my api_key: abc", "sk-" + "a" * 20):
            with self.assertRaises(ValueError):
                mi.make_draft(bad)
        with self.assertRaises(ValueError):
            mi.make_draft("eggs", "brunch")
        with self.assertRaises(ValueError):
            mi.make_draft("eggs", kcal=(500, 100))
        with self.assertRaises(ValueError):
            mi.make_draft("eggs", url="file:///etc/passwd")
        self.assertFalse(mi.valid({"v": 3, "id": "a", "status": "draft", "text": "x"}))
        self.assertFalse(mi.valid({"v": 2, "id": "../x", "status": "draft", "text": "x"}))
        self.assertFalse(mi.valid({"v": 2, "id": "a", "status": "draft", "text": "x", "kcal_lo": 5}))

    def test_photo_kcal_url_carried(self):
        d = mi.make_draft("pasta", photo="photo/1.jpg", kcal=(400, 700), url="https://youtu.be/cgJqkRD_KgI", kind="recipe_link")
        self.assertEqual((d["kcal_lo"], d["kcal_hi"], d["kind"]), (400, 700, "recipe_link"))
        self.assertTrue(mi.valid(d))

    def test_shared_vectors_for_the_app_port(self):
        for group in json.loads(FIXTURE.read_text()):
            keys = {mi.norm_key(t) for t in group["texts"]}
            self.assertEqual(keys, {group["key"]}, group["texts"])


class TestTool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_no_phone_configured_stages_and_says_not_in_diary(self):
        r = mi.tool(self.state, {"text": "two eggs"}, NOW, {})
        self.assertEqual((r["value"]["drafted"], r["value"]["delivered"], r["value"]["status"]), (True, False, "draft"))
        self.assertIn("not in the diary", r["value"]["say"])
        self.assertEqual(len(mi.staged(self.state)), 1)
        files = list((self.state / mi.OUTBOX).glob("*.json"))
        self.assertEqual(oct(files[0].stat().st_mode & 0o777), "0o600")

    def test_same_meal_from_two_entry_points_is_one_draft(self):
        mi.tool(self.state, {"text": "Two eggs, toast with butter", "source": "app"}, NOW, {})
        r = mi.tool(self.state, {"text": "I had butter, toast and 2 eggs", "source": "hermes"}, NOW + 60, {})
        self.assertTrue(r["value"]["merged_with_existing"])
        (d,) = mi.staged(self.state)
        self.assertEqual(d["sources"], ["app", "hermes"])

    def test_old_duplicate_is_a_new_draft(self):
        mi.tool(self.state, {"text": "two eggs"}, NOW, {})
        mi.tool(self.state, {"text": "two eggs"}, NOW + mi.DEDUPE_S + 5, {})
        self.assertEqual(len(mi.staged(self.state)), 2)

    def test_delivery_uses_the_wrapper_and_only_the_inbox_path(self):
        run = Run()
        r = mi.tool(self.state, {"text": "two eggs"}, NOW, {"meal_phone_adb": "/x/phone-adb"}, run)
        self.assertTrue(r["value"]["delivered"])
        cmd = run.calls[0]
        self.assertEqual(cmd[2:4], ["exec", "push"])
        self.assertTrue(cmd[5].startswith(mi.INBOX + "/") and cmd[5].endswith(".json"))
        self.assertEqual(mi.staged(self.state), [])

    def test_failed_delivery_keeps_the_draft_and_flush_retries(self):
        mi.tool(self.state, {"text": "two eggs"}, NOW, {"meal_phone_adb": "/x/phone-adb"}, Run(1))
        self.assertEqual(len(mi.staged(self.state)), 1)
        self.assertEqual(mi.flush(self.state, {"meal_phone_adb": "/x/phone-adb"}, Run(0)), {"delivered": 1, "waiting": 0})

    def test_bad_input_is_a_null_with_a_reason(self):
        r = mi.tool(self.state, {"text": ""}, NOW, {})
        self.assertIsNone(r["value"])
        self.assertIn("nothing drafted", r["reason"])
        self.assertIsNone(mi.tool(self.state, {"action": "x"}, NOW, {})["value"])
        self.assertIsNone(mi.tool(self.state / "nope", {"text": "eggs"}, NOW, {})["value"])


if __name__ == "__main__":
    unittest.main()
