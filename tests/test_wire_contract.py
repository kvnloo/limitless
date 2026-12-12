"""Wire contract parity: this repo's vendored urn:z0:research-wires:v1 agrees with the shared golden vectors.

The vendored files are byte copies of z0/contracts/research-wires/v1 (z0 test_research_wires checks the
hashes). limitless owns limitless.labels.v1 (restricted state labels; null is never usual) and may use band_adapter.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import sys
import unittest

V1 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "contracts", "research-wires", "v1")
sys.path.insert(0, V1)
import wire_check  # noqa: E402

VECTORS = json.load(open(os.path.join(V1, "vectors.json")))["vectors"]
OWNS = ['limitless.labels.v1']


class WireContract(unittest.TestCase):
    def test_every_golden_vector_agrees(self):
        for v in VECTORS:
            with self.subTest(v["name"]):
                errs = wire_check.errors(v["message"])
                if v["contract"]:
                    errs += wire_check.contract_errors(v["message"], v["contract"])
                self.assertEqual(not errs, v["valid"], errs)

    def test_the_contracts_this_repo_owns_are_covered(self):
        for c in OWNS:
            self.assertTrue(any(v["contract"] == c and v["valid"] for v in VECTORS), c)
            self.assertTrue(any(v["contract"] == c and not v["valid"] for v in VECTORS), c)

    def test_a_foreign_contract_tag_is_rejected_by_contract_errors(self):
        msg = next(v["message"] for v in VECTORS if v["contract"] == OWNS[0] and v["valid"])
        other = next(c for c in wire_check.CONTRACTS if c != OWNS[0])
        self.assertTrue(wire_check.contract_errors(msg, other))


class NullIsNotUsual(unittest.TestCase):
    def test_a_missing_label_must_say_why_and_never_reads_as_usual(self):
        base = next(v["message"] for v in VECTORS if v["name"] == "labels ok")
        bare = {**base, "readiness": {**base["readiness"], "value": None}}
        self.assertTrue(wire_check.errors(bare))
        as_usual = {**base, "sleep_context": {**base["sleep_context"], "value": "usual"}}
        self.assertTrue(wire_check.errors(as_usual))


class BandAdapterVendored(unittest.TestCase):
    def test_band_adapter_emits_only_coarse_fields(self):
        import band_adapter
        self.assertEqual(band_adapter.plan_completion_band(3, 1), {"goals_planned": 1, "progress_band": 75})
        self.assertIsNone(band_adapter.plan_completion_band(3, 1, pending=1))


if __name__ == "__main__":
    unittest.main()
