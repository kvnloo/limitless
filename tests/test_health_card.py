"""card.v0, kind health: the JSON a health recipe's result renders as (kvnloo/limitless#185).

JSON only: no renderer is vendored. A spec with markup, a URL, an unknown prop, or (in the model lane) a literal
number is refused; the text fallback fits three GSM-7 SMS segments and carries the truth label.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from limitless import health_card as hc  # noqa: E402

TRUTH = {"rung": "association", "words": "association: seen together, not shown to cause", "capped": True}


def built(**over):
    args = dict(package="sleep-regularity", title="Sleep regularity", result={"band": "steady", "label": "sleep times steady"},
                truth=TRUTH, source="NOOP sleep, last week", not_for=["medical decisions"])
    args.update(over)
    return hc.build(**args)


class Build(unittest.TestCase):
    def test_the_built_card_validates_in_the_model_lane(self):
        card = built()
        self.assertEqual(card["spec"]["v"], "card.v0")
        self.assertEqual(card["spec"]["kind"], "health")
        self.assertEqual(hc.validate(card["spec"], "model"), (card["spec"], []))

    def test_the_text_fallback_fits_three_sms_segments_and_names_the_truth_label(self):
        long = built(title="Sleep regularity " * 40, source="NOOP sleep " * 40)
        for card in (built(), long):
            self.assertLessEqual(len(card["text_fallback"]), hc.TEXT_FALLBACK_MAX)
            self.assertIn("association", card["text_fallback"])
        self.assertEqual(hc.TEXT_FALLBACK_MAX, 459)

    def test_the_hermes_card_is_what_post_card_admits(self):
        h = built()["hermes_card"]
        self.assertEqual(set(h), {"id", "text", "directive"})
        self.assertRegex(h["id"], r"^[A-Za-z0-9_-]{1,64}$")
        self.assertRegex(h["directive"]["name"], r"^[a-z][a-z0-9-]{0,63}$")
        self.assertTrue(all(isinstance(v, str) for v in h["directive"]["attrs"].values()))
        self.assertLessEqual(len(h["directive"]["attrs"]), 16)

    def test_an_unknown_band_builds_an_honest_unknown_card(self):
        card = built(result={"band": "unknown", "label": "unknown: too few nights with sleep times"})
        self.assertIn("unknown", card["text_fallback"])
        self.assertEqual(hc.validate(card["spec"], "model")[1], [])


class Refuse(unittest.TestCase):
    def setUp(self):
        self.spec = built()["spec"]

    def refused(self, spec, lane="model"):
        out, reasons = hc.validate(spec, lane)
        self.assertIsNone(out)
        self.assertTrue(reasons)
        return reasons

    def test_markup_is_refused(self):
        self.refused({**self.spec, "title": "Sleep <script>alert(1)</script>"})
        self.refused({**self.spec, "label": "<img src=x onerror=y>"})

    def test_urls_are_refused(self):
        self.refused({**self.spec, "source": "see https://example.org"})
        self.refused({**self.spec, "source": "see http://example.org"})

    def test_unknown_props_are_refused(self):
        self.refused({**self.spec, "onClick": "x"})
        self.refused({**self.spec, "truth": {**self.spec["truth"], "color": "red"}})

    def test_a_literal_number_is_refused_in_the_model_lane_only(self):
        spec = {**self.spec, "label": "sleep times steady within forty-two minutes, about 42"}
        self.refused(spec, "model")
        self.assertEqual(hc.validate(spec, "hub")[1], [])

    def test_a_truth_rung_above_association_is_refused(self):
        self.refused({**self.spec, "truth": {**self.spec["truth"], "rung": "replicated"}})

    def test_wrong_kind_version_lane_or_shape_is_refused(self):
        self.refused({**self.spec, "kind": "chart"})
        self.refused({**self.spec, "v": "card.v1"})
        self.refused(self.spec, "browser")
        self.refused([])
        self.refused(json.loads(json.dumps({k: v for k, v in self.spec.items() if k != "title"})))


if __name__ == "__main__":
    unittest.main()
