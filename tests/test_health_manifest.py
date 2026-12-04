"""health.json, the manifest beside plugin.json in a health package (kvnloo/limitless#183).

Every fixture in tests/fixtures/health_manifest/bad/ is rejected with its named reason; every one in good/ passes.
Synthetic manifests only.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from limitless import health_manifest as hm  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "health_manifest"
BAD = {  # fixture -> the reason code it must be rejected with
    "unknown-key.json": "unknown_key",
    "workouts-category.json": "unmapped_category",
    "missing-claim-class.json": "missing_key",
    "dosing-word.json": "clinical_word",
    "egress-on-recipe.json": "egress_on_recipe",
    "tier-t2.json": "bad_tier_max",
}


def load(path: Path) -> dict:
    return json.loads(path.read_text())


class Corpus(unittest.TestCase):
    def test_every_bad_fixture_is_rejected_with_its_named_reason(self):
        self.assertEqual(sorted(p.name for p in (FIX / "bad").glob("*.json")), sorted(BAD))
        for name, code in BAD.items():
            with self.subTest(name):
                manifest, reasons = hm.validate(load(FIX / "bad" / name))
                self.assertIsNone(manifest)
                self.assertIn(code, [r.split(":")[0] for r in reasons])

    def test_every_good_fixture_passes(self):
        good = sorted((FIX / "good").glob("*.json"))
        self.assertTrue(good)
        for path in good:
            with self.subTest(path.name):
                manifest, reasons = hm.validate(load(path))
                self.assertEqual(reasons, [])
                self.assertEqual(manifest["id"], load(path)["id"])


class Rules(unittest.TestCase):
    def setUp(self):
        self.ok = load(FIX / "good" / "sleep-regularity.json")

    def check(self, code, **change):
        m = {**self.ok, **change}
        manifest, reasons = hm.validate({k: v for k, v in m.items() if v is not hm.validate})
        self.assertIsNone(manifest)
        self.assertIn(code, [r.split(":")[0] for r in reasons], reasons)

    def test_the_category_map_names_the_category_to_use(self):
        _, reasons = hm.validate({**self.ok, "categories": ["workouts"]})
        self.assertIn("unmapped_category: workouts is not a NOOP category; use activity", reasons)
        self.assertEqual(hm.category_for("hrv"), "heart")
        self.assertEqual(hm.category_for("sleep"), "sleep")
        self.assertIsNone(hm.category_for("net"))

    def test_fails_closed_on_shapes(self):
        self.assertEqual(hm.validate([])[1], ["not_an_object"])
        self.check("bad_window_min", window_min=30)
        self.check("bad_history_days", history_days=400)
        self.check("bad_history_days", history_days=True)
        self.check("bad_kind", kind="wasm")
        self.check("bad_categories", categories=[])
        self.check("bad_outputs", outputs=["openui-anything"])
        self.check("bad_background", background="no")
        self.check("bad_claim_class", claim_class="treatment")
        self.check("missing_key", recipe=hm.validate)  # a recipe package names its recipe file

    def test_clinical_vocabulary_anywhere_is_rejected(self):
        for word in ("dose", "Dosing", "mg", "prescription", "diagnose", "treats", "supplement", "cure"):
            with self.subTest(word):
                self.check("clinical_word", description=f"Shows sleep regularity and the {word} to take")

    def test_code_packages_need_a_code_sha_and_declare_egress(self):
        code = {**self.ok, "kind": "code", "code_sha": "b" * 40, "egress": "none"}
        del code["recipe"]
        self.assertEqual(hm.validate(code)[1], [])
        self.check("missing_key", kind="code", recipe=hm.validate, egress="none")  # no code_sha
        _, reasons = hm.validate({**code, "egress": ["http://example.org"]})
        self.assertIn("bad_egress", [r.split(":")[0] for r in reasons])

    def test_the_hash_is_of_the_exact_bytes(self):
        raw = (FIX / "good" / "sleep-regularity.json").read_bytes()
        self.assertEqual(hm.manifest_hash(raw), hm.manifest_hash(raw))
        self.assertNotEqual(hm.manifest_hash(raw), hm.manifest_hash(raw + b"\n"))
        self.assertRegex(hm.manifest_hash(raw), r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
