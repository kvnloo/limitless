"""Meal engine v0 (limitless/meal.py): deterministic scoring, slider budgets, ranking, variety, the comfort mode,
the laziness default from limitless labels and the words-only line limitless_propose shows. Synthetic recipes
only, plus a shape check of the bundled corpus; nothing reads the network or real state."""
import hermetic_env  # noqa: F401  (isolates HOME first)


import re
import unittest

from limitless import meal

CLOCK = re.compile(r"(?i)\d|\b(o'clock|noon|midnight|a\.m\.|p\.m\.|hours?|minutes?)\b")


def r(slug, region="Okinawa", h=70, c=40, active=15, total=30, dishes=1, crowd=4.0, comfort_of=None, keys=()):
    return {"slug": slug, "name": slug.replace("-", " ").title(), "region": region, "source": "synthetic",
            "url": None, "crowd_rating": crowd, "comfort_of": comfort_of, "health_score": h, "comfort_score": c,
            "active_min": active, "effort_min": total, "dishes": dishes, "make_ahead": False,
            "health_why": [], "health_warn": [], "key_ingredients": list(keys)}


class Score(unittest.TestCase):
    def test_legumes_greens_and_olive_oil_score_above_seed_oil_sugar_and_cheese(self):
        good = meal.score_recipe("Bean and kale stew", ["black beans", "kale", "carrots", "onion", "olive oil",
                                                        "brown rice"], ["Simmer in a pot for 20 minutes."])
        bad = meal.score_recipe("Sweet fritters", ["white flour", "sugar", "canola oil", "cheese"],
                                ["Deep fry in a pan for 5 minutes."])
        self.assertGreater(good["health_score"], bad["health_score"] + 30)
        self.assertIn("legumes", good["health_why"])
        self.assertIn("seed oil (swap: olive oil)", bad["health_warn"])
        self.assertIn("added sugar", bad["health_warn"])

    def test_word_boundaries_do_not_misfire(self):
        s = meal.score_recipe("Plain", ["peanut butter", "pineapple"], ["Stir in a bowl."])
        self.assertNotIn("dairy fat", s["health_warn"])      # peanut butter is not dairy
        self.assertIn("dairy fat", meal.score_recipe("P", ["butter"], [])["health_warn"])
        s = meal.score_recipe("Plain", ["almonds"], ["Toss."])
        self.assertNotIn("pan-fried", s["health_warn"])

    def test_effort_counts_minutes_hours_dishes_and_overnight(self):
        s = meal.score_recipe("Oats", ["oats", "water"], ["Soak overnight in a bowl.", "Eat."])
        self.assertTrue(s["make_ahead"])
        self.assertGreater(s["effort_min"], 400)
        s = meal.score_recipe("Stew", ["beans"] * 3, ["Boil in a pot for 1 hour.", "Blend in a blender."])
        self.assertGreaterEqual(s["effort_min"], 60)
        self.assertEqual(s["dishes"], 2)

    def test_comfort_reads_the_dish_not_the_health(self):
        soup = meal.score_recipe("Creamy potato soup", ["potatoes", "leeks"], ["Simmer."])
        salad = meal.score_recipe("Green salad", ["arugula"], ["Toss."])
        self.assertGreater(soup["comfort_score"], salad["comfort_score"])


class Budget(unittest.TestCase):
    def test_lazier_means_a_tighter_budget_everywhere(self):
        steps = list(range(0, 101, 10))
        for lo, hi in zip(steps, steps[1:]):
            a, b = meal.budget(lo), meal.budget(hi)
            self.assertTrue(all(b[k] <= a[k] for k in a), (lo, hi))
        self.assertEqual(meal.budget(100)["dishes"], 1)
        self.assertEqual(meal.budget(-5), meal.budget(0))

    def test_over_budget_is_a_hard_filter_not_a_lower_rank(self):
        corpus = [r("easy", h=40, active=8, total=10), r("hard", h=99, active=50, total=90, dishes=3)]
        got = meal.pick(corpus, lazy=90, health=100, comfort=0)
        self.assertEqual([x["slug"] for x in got["top"]], ["easy"])
        self.assertEqual(got["dropped"]["over effort budget"], 1)
        got = meal.pick(corpus, lazy=0, health=100, comfort=0)
        self.assertEqual(got["top"][0]["slug"], "hard")

    def test_make_ahead_passes_the_total_budget_when_hands_on_fits(self):
        oats = dict(r("oats", active=5, total=500), make_ahead=True)
        self.assertEqual(meal.pick([oats], lazy=90, health=50, comfort=0)["top"][0]["slug"], "oats")


class Rank(unittest.TestCase):
    def test_health_slider_moves_between_health_and_taste(self):
        corpus = [r("healthy", "Okinawa", h=95, c=10, crowd=3.0), r("tasty", "Sardinia", h=50, c=90, crowd=4.5)]
        self.assertEqual(meal.pick(corpus, 30, 100, 0)["top"][0]["slug"], "healthy")
        self.assertEqual(meal.pick(corpus, 30, 0, 50)["top"][0]["slug"], "tasty")

    def test_comfort_mode_shows_only_healthier_takes_on_comfort_dishes(self):
        corpus = [r("plain", h=90), r("swap", "Nicoya", h=70, comfort_of="pancakes")]
        got = meal.pick(corpus, 30, 50, meal.COMFORT_MODE)
        self.assertEqual([x["slug"] for x in got["top"]], ["swap"])
        self.assertTrue(any("healthier take on pancakes" in w for w in got["top"][0]["reasons"]))
        self.assertEqual(len(meal.pick(corpus, 30, 50, meal.COMFORT_MODE - 1)["top"]), 2)

    def test_variety_penalises_recent_recipe_region_and_ingredients(self):
        corpus = [r("a", "Okinawa", h=80, keys=("tofu",)), r("b", "Ikaria", h=78, keys=("lentil",))]
        self.assertEqual(meal.pick(corpus, 30, 100, 0)["top"][0]["slug"], "a")
        got = meal.pick(corpus, 30, 100, 0, recent=["a"])
        self.assertEqual(got["top"][0]["slug"], "b")
        self.assertTrue(any("eaten this week" in w for w in got["top"][1]["reasons"]))

    def test_top_list_spreads_across_regions(self):
        corpus = [r(f"ok{i}", "Okinawa", h=90 - i) for i in range(5)] + [r("sa", "Sardinia", h=85)]
        top = [x["region"] for x in meal.pick(corpus, 30, 100, 0, n=3)["top"]]
        self.assertIn("Sardinia", top)

    def test_wind_down_window_suggests_nothing(self):
        got = meal.pick([r("a")], 30, 50, 0, window="wind_down")
        self.assertEqual(got["top"], [])
        self.assertIn("eating window", got["note"])

    def test_deterministic(self):
        corpus = [r(f"x{i}", meal.REGIONS[i % 5], h=50 + i, c=30 + 2 * i) for i in range(20)]
        self.assertEqual(meal.pick(corpus, 40, 60, 30), meal.pick(list(corpus), 40, 60, 30))

    def test_every_pick_has_reasons(self):
        corpus = [r(f"x{i}", meal.REGIONS[i % 5], h=50 + i) for i in range(10)]
        for row in meal.pick(corpus, 40, 60, 30)["top"]:
            self.assertTrue(row["reasons"][0].startswith("fits lazy"))
            self.assertTrue(any(w.startswith("health ") for w in row["reasons"]))


class LazyDefault(unittest.TestCase):
    def test_trough_sleep_debt_and_naps_make_it_lazier(self):
        base = meal.lazy_default({})["lazy"]
        for labels in ({"window": "trough"}, {"sleep_debt": "a lot of sleep debt"},
                       {"sleep_debt": "some sleep debt (phone estimate)"}, {"naps": "naps yesterday: one short nap"}):
            self.assertGreater(meal.lazy_default(labels)["lazy"], base, labels)
        self.assertLess(meal.lazy_default({"window": "peak"})["lazy"], base)

    def test_unknown_changes_nothing(self):
        base = meal.lazy_default({})
        for labels in ({"window": None}, {"sleep_debt": None}, {"naps": "naps yesterday: unknown"},
                       {"naps": "naps yesterday: none"}, {"window": "asleep-ish"}):
            self.assertEqual(meal.lazy_default(labels)["lazy"], base["lazy"], labels)

    def test_clamped(self):
        worst = {"window": "trough", "sleep_debt": "a lot of sleep debt", "naps": "naps yesterday: a few short naps"}
        self.assertLessEqual(meal.lazy_default(worst, base=90)["lazy"], 100)


class Line(unittest.TestCase):
    def test_words_only_no_digits_or_clock_words(self):
        for name in ("5-Minute Tasty Squash & Beans", "Ten Minute Miso", "Soup 2", "Two hour stew"):
            row = dict(r("x", comfort_of="chili"), name=name)
            line = meal.meal_line(row)["line"]
            self.assertIsNone(CLOCK.search(line), line)
            self.assertIn("lighter take on chili", line)

    def test_none_is_none(self):
        self.assertIsNone(meal.meal_line(None))


class Corpus(unittest.TestCase):
    def test_bundled_corpus_shape(self):
        rows = meal.load_corpus()
        self.assertGreaterEqual(len(rows), 20)
        self.assertEqual(len({x["slug"] for x in rows}), len(rows))
        regions = {x["region"] for x in rows}
        self.assertTrue(set(meal.REGIONS) <= regions, regions)
        self.assertIn("Blueprint", regions)
        for x in rows:
            for k in ("health_score", "comfort_score", "active_min", "effort_min", "dishes"):
                self.assertIsInstance(x[k], int, (x["slug"], k))
            self.assertNotIn("ingredients", x)   # metadata only: recipe text stays in the local Mealie

    def test_three_slider_settings_give_three_different_top_fives(self):
        rows = meal.load_corpus()
        tops = [tuple(x["slug"] for x in meal.pick(rows, *s)["top"]) for s in ((20, 85, 10), (80, 50, 40), (50, 60, 85))]
        self.assertTrue(all(len(t) == 5 for t in tops), tops)
        self.assertEqual(len(set(tops)), 3)

    def test_blueprint_rows_carry_no_supplement_or_dose_words(self):
        for x in meal.load_corpus():
            if x["region"] == "Blueprint":
                self.assertIsNone(re.search(r"(?i)supplement|capsule|\bmg\b|dose|pill", repr(x)), x["slug"])


if __name__ == "__main__":
    unittest.main()
