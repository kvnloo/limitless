"""limitless_meal: the laziness and health sliders, the realistic floor and week line, taps and the Mealie pool.

The slider cases are the prototype's own runs (tests/fixtures/meal/picker-runs.txt, from recipes_seed.json with
its hand-set H/T/C/E): the port must rank and score them the same.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from limitless import meal, meal_pick, plugin  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "meal"
NOW = 1894708800.0
DAY = 86400.0


def seed():
    return json.loads((FIX / "recipes_seed.json").read_text())


def runs():
    """The prototype's slider blocks: [(lazy, health, [(score, name)])] and its week [(lazy, health, name)]."""
    blocks, week, cur = [], [], None
    for ln in (FIX / "picker-runs.txt").read_text().splitlines():
        m = re.match(r"lazy=([\d.]+) health=([\d.]+) effort", ln)
        if m:
            cur = (float(m.group(1)), float(m.group(2)), [])
            blocks.append(cur)
            continue
        m = re.match(r"\s+([\d.]+)\s+(.+?)\s+\[", ln)
        if m and cur:
            cur[2].append((float(m.group(1)), m.group(2)))
            continue
        m = re.match(r"day \d+ lazy=([\d.]+) health=([\d.]+) -> (.+) \(H=", ln)
        if m:
            week.append((float(m.group(1)), float(m.group(2)), m.group(3)))
    return blocks, week


class SliderCases(unittest.TestCase):
    """The prototype's runs, case by case."""

    def test_every_slider_case_matches_the_prototype(self):
        blocks, _ = runs()
        self.assertEqual(len(blocks), 5)
        recipes = seed()
        for lazy, health, expect in blocks:
            got = meal.pick(recipes, lazy, health, k=3)
            self.assertEqual([r["name"] for r in got], [n for _, n in expect], (lazy, health))
            for r, (s, _) in zip(got, expect):
                self.assertAlmostEqual(meal.score(r, lazy, health), s, places=3)

    def test_very_lazy_health_first_is_nutty_pudding(self):
        top = meal.pick(seed(), 0.9, 0.8, k=1)[0]
        self.assertEqual(top["name"], "Nutty Pudding (Blueprint)")

    def test_comfort_first_with_energy_is_a_comfort_swap_not_pizza(self):
        top = meal.pick(seed(), 0.2, 0.1, k=3)
        self.assertTrue(all("comfort swap" in r["name"] or r["region"] == "plant-chef" for r in top))
        self.assertNotIn("Takeout cheese pizza", [r["name"] for r in meal.pick(seed(), 1.0, 0.0, k=30)])

    def test_laziness_is_a_hard_effort_budget(self):
        for lazy in (0.0, 0.3, 0.6, 0.9, 1.0):
            for r in meal.pick(seed(), lazy, 0.5, k=30):
                self.assertLessEqual(r["E"], 1 - lazy + 0.05)

    def test_floor_holds_for_every_pick(self):
        for lazy in (0.0, 0.5, 1.0):
            for health in (0.0, 0.5, 1.0):
                self.assertTrue(all(r["H"] >= meal.FLOOR_H for r in meal.pick(seed(), lazy, health, k=30)))

    def test_the_week_matches_the_prototype_and_holds_the_line(self):
        _, expect = runs()
        plan, mean = meal.week(seed(), [(lz, h) for lz, h, _ in expect])
        self.assertEqual([p[2]["name"] for p in plan], [n for _, _, n in expect])
        self.assertGreaterEqual(mean, meal.WEEK_MEAN_H)
        self.assertEqual(len({p[2]["name"] for p in plan}), 7)

    def test_week_line_blocks_a_comfort_pick_once_the_week_is_spent(self):
        recipes = seed()
        low_week = [0.4, 0.4, 0.4]
        top = meal.pick(recipes, 0.2, 0.0, k=30, week_hs=low_week)
        self.assertTrue(top)
        self.assertTrue(all(r["H"] >= meal.WEEK_MEAN_H for r in top))


class HealthProxy(unittest.TestCase):
    def test_blueprint_and_blue_zones_beat_takeout(self):
        veg = meal.health_proxy(["black lentils", "broccoli", "cauliflower", "extra virgin olive oil", "hemp seeds"])
        pizza = meal.health_proxy(["white flour pizza dough", "mozzarella cheese", "pepperoni"], ["order-in"])
        self.assertGreater(veg["H"], 0.85)
        self.assertLess(pizza["H"], meal.FLOOR_H)
        self.assertEqual(set(veg["groups"]) >= {"beans", "greens", "nuts_seeds", "olive_oil"}, True)

    def test_whole_words_only(self):
        self.assertNotIn("whole_grain", meal.health_proxy(["goat cheese"])["groups"])
        self.assertNotIn("vegetables", meal.health_proxy(["black peppercorns"])["groups"])
        self.assertIn("nuts_seeds", meal.health_proxy(["ground flaxseed"])["groups"])
        self.assertIn("fruit", meal.health_proxy(["mixed berries"])["groups"])

    def test_named_berries_and_cherries_are_fruit(self):
        for ing in ("blueberries", "strawberries", "raspberries", "blackberries", "cranberries", "goji berries",
                    "1 cup frozen blueberry", "tart cherries", "cherry"):
            self.assertIn("fruit", meal.health_proxy([ing])["groups"], ing)

    def test_apple_cider_vinegar_is_not_fruit(self):
        self.assertEqual(meal.health_proxy(["apple cider vinegar"])["groups"], [])
        self.assertNotIn("fruit", meal.health_proxy(["broccoli", "apple cider vinegar"])["groups"])
        self.assertIn("fruit", meal.health_proxy(["apple cider vinegar", "1 apple"])["groups"])

    def test_plant_milks_are_plant(self):
        self.assertEqual(meal.health_proxy(["oat milk", "soy yogurt", "cashew cream"])["plant_share"], 1.0)
        self.assertLess(meal.health_proxy(["whole milk", "oats"])["plant_share"], 1.0)

    def test_added_sugar_over_the_daily_line_costs(self):
        base = ["rolled oats", "walnuts", "blueberries"]
        self.assertGreater(meal.health_proxy(base)["H"], meal.health_proxy(base, sugar_g=40)["H"])
        self.assertGreater(meal.health_proxy(base)["H"], meal.health_proxy(base + ["maple syrup"])["H"])
        self.assertEqual(meal.health_proxy(base + ["unsweetened cocoa"])["sugar"], "none added")

    def test_no_ingredients_is_unknown_not_zero(self):
        self.assertIsNone(meal.health_proxy([])["H"])
        self.assertIsNone(meal.normalize({"name": "Mystery", "recipeIngredient": []}))

    def test_built_in_pool_is_blueprint_and_every_blue_zone(self):
        self.assertFalse((ROOT / "limitless" / "meal_pool.py").exists())
        self.assertEqual(meal.POOL, meal_pick.load())
        self.assertEqual(len(meal.POOL), 25)
        rows = [meal.normalize(r, "built-in") for r in meal.POOL]
        self.assertTrue(all(rows))
        regions = {r["region"] for r in rows}
        self.assertTrue({"blueprint", "nicoya", "ikaria", "sardinia", "okinawa", "loma-linda"} <= regions)
        self.assertTrue(all(0 <= r[k] <= 1 for r in rows for k in "HCE"))
        make_ahead_ids = {r["slug"] for r in rows if r["make_ahead"]}
        self.assertEqual(make_ahead_ids, {"carrot-cake-oats"})
        for r in rows:
            if r["make_ahead"]:
                self.assertFalse(meal.fits(r, 0.0))
                self.assertTrue(meal.fits(r, 0.0, include_make_ahead=True))

    def test_no_supplement_in_the_pool(self):
        text = json.dumps(meal.POOL).lower()
        for word in ("supplement", "capsule", "pill", "mg ", "dose", "creatine", "nac ", "metformin"):
            self.assertNotIn(word, text)


class Parsing(unittest.TestCase):
    def test_minutes(self):
        self.assertEqual(meal.minutes_of("PT1H20M"), 80)
        self.assertEqual(meal.minutes_of("1 hour 20 minutes"), 80)
        self.assertEqual(meal.minutes_of("25 min"), 25)
        self.assertEqual(meal.minutes_of(12), 12)
        self.assertIsNone(meal.minutes_of("soon"))
        self.assertIsNone(meal.minutes_of(None))

    def test_sugar_grams_with_or_without_a_space(self):
        for text, g in (("30g", 30.0), ("30 g", 30.0), (" 12.5 grams", 12.5), (7, 7.0)):
            self.assertEqual(meal.sugar_grams(text), g, text)
        for text in (None, "", "some", "n/a"):
            self.assertIsNone(meal.sugar_grams(text), text)
        base = {"name": "Oats", "recipeIngredient": ["rolled oats", "walnuts"]}
        for text in ("30g", "30 g"):
            r = meal.normalize(dict(base, nutrition={"sugarContent": text}))
            self.assertEqual(r["health"]["sugar"], "over the daily line", text)

    def test_effort_reads_total_time_else_prep_plus_cook(self):
        both = {"name": "Bake", "recipeIngredient": ["oats"], "totalTime": "100 minutes", "prepTime": "10 minutes",
                "performTime": "90 minutes"}
        self.assertEqual(meal.normalize(both)["minutes"], 100)
        parts = {k: v for k, v in both.items() if k != "totalTime"}
        self.assertEqual(meal.normalize(parts)["minutes"], 100)
        self.assertEqual(meal.normalize(dict(parts, performTime=None))["minutes"], 10)
        self.assertIn("total time", (ROOT / "docs" / "meal.md").read_text())
        self.assertNotIn("active time", (ROOT / "docs" / "meal.md").read_text())

    def test_effort_unknown_time_is_not_free(self):
        self.assertGreater(meal.effort_proxy(None), 0.2)
        self.assertLessEqual(meal.effort_proxy(60, 10, 15, no_cook=True), 0.12)
        self.assertLessEqual(meal.effort_proxy(5, 3, 9, no_cook=True), 1 - 1.0 + meal.EFFORT_SLACK)
        self.assertLess(meal.effort_proxy(5, 2, 4), meal.effort_proxy(60, 8, 12))

    def test_mealie_recipe_normalizes(self):
        raw = {"name": "Ikarian soup", "slug": "ikarian-soup", "totalTime": "40 minutes",
               "recipeIngredient": [{"food": {"name": "brown lentils"}, "note": ""}, {"display": "2 cups spinach"},
                                    {"originalText": "olive oil"}],
               "recipeInstructions": [{"text": "a"}, {"text": "b"}], "tags": [{"name": "ikaria"}],
               "extras": {"limitless_comfort": "0.7"}}
        r = meal.normalize(raw)
        self.assertEqual(r["slug"], "ikarian-soup")
        self.assertEqual(r["region"], "ikaria")
        self.assertEqual(r["C"], 0.7)
        self.assertEqual(r["minutes"], 40)
        self.assertIn("beans", r["health"]["groups"])


class FakeMealie:
    def __init__(self, recipes, fail=False):
        self.recipes, self.fail, self.urls = recipes, fail, []

    def __call__(self, req, timeout=None):
        self.urls.append(req.full_url)
        if self.fail:
            raise OSError("down")
        assert req.get_header("Authorization") == "Bearer tok"
        if "/api/recipes?" in req.full_url:
            body = {"items": [{"slug": r["slug"]} for r in self.recipes], "total_pages": 1}
        else:
            slug = req.full_url.rsplit("/", 1)[1]
            body = next(r for r in self.recipes if r["slug"] == slug)
        return io.BytesIO(json.dumps(body).encode())


MEALIE = [{"name": "Gallo pinto", "slug": "gallo-pinto", "totalTime": "25 minutes",
           "recipeIngredient": ["black beans", "brown rice", "onion", "corn tortillas"], "tags": [{"name": "nicoya"}]},
          {"name": "Nutty Pudding", "slug": "nutty-pudding", "totalTime": "5 minutes", "tags": [{"name": "no-cook"}],
           "recipeIngredient": ["macadamia milk", "walnuts", "flaxseed", "chia seeds", "berries"]}]


class Tool(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def run_tool(self, args, cfg=None, env=None, raw=False, opener=None):
        return meal.tool(self.d, args, NOW, cfg or {}, env or {}, raw=raw,
                         opener=opener or FakeMealie([], fail=True))

    def test_pick_is_one_meal_in_words_with_one_reply(self):
        out = self.run_tool({"lazy": 0.9, "health": 0.8})
        v = out["value"]
        self.assertEqual(out["modality"], "proxy")
        self.assertEqual(v["pool"], "built-in pool")
        self.assertIn("Ate it / Swapped / Skipped", v["offer"])
        self.assertLessEqual(len(v["alternatives"]), 2)
        self.assertNotIn("H", v["pick"])
        self.assertFalse(re.search(r"\d", json.dumps({k: v[k] for k in ("sliders", "week_line")})))

    def test_raw_opt_in_shows_the_scores(self):
        v = self.run_tool({"lazy": 0.2, "health": 0.5}, raw=True)["value"]
        for k in ("H", "T", "C", "E", "score"):
            self.assertIn(k, v["pick"])

    def test_tap_needs_confirm_and_moves_taste(self):
        target = next(r for r in meal.POOL if r["id"] == "black-bean-tacos")
        out = self.run_tool({"action": "tap", "recipe": target["name"], "tap": "ate"})
        self.assertIsNone(out["value"])
        self.assertFalse((Path(self.d) / meal.TAPS_FILE).exists())
        before = meal.taste(meal.normalize(target, "built-in"), ({}, {}))
        out = self.run_tool({"action": "tap", "recipe": target["name"], "tap": "ate", "confirm": True})
        self.assertEqual(out["modality"], "self_report")
        self.assertEqual(oct((Path(self.d) / meal.TAPS_FILE).stat().st_mode & 0o777), "0o600")
        w = meal.taste_weights(meal.load_taps(self.d))
        r = meal.normalize(target, "built-in")
        self.assertGreater(meal.taste(r, w), before)

    def test_skipped_lowers_taste_and_swapped_credits_the_other_meal(self):
        self.run_tool({"action": "tap", "recipe": "Nutty berry pudding", "tap": "skipped", "confirm": True})
        self.run_tool({"action": "tap", "recipe": "Super Veggie", "tap": "swapped", "swapped_to": "black-bean-tacos",
                       "confirm": True})
        rs = {r["slug"]: r for r in (meal.normalize(x, "b") for x in meal.POOL)}
        w = meal.taste_weights(meal.load_taps(self.d))
        pud = rs["nutty-berry-pudding"]
        tacos = rs["black-bean-tacos"]
        self.assertLess(meal.taste(pud, w), 0.5)
        self.assertGreater(meal.taste(tacos, w), 0.5)

    def test_make_ahead_excluded_from_pick_but_tappable(self):
        recipes = [dict(meal.normalize(x, "built-in"), T=0.5) for x in meal.POOL]
        picks = meal.pick(recipes, 0.0, 0.5, k=30)
        self.assertNotIn("carrot-cake-oats", [r["slug"] for r in picks])
        out = self.run_tool({"action": "tap", "recipe": "carrot-cake-oats", "tap": "ate", "confirm": True})
        self.assertEqual(out["value"]["recorded"], "ate it")

    def test_eaten_meal_is_not_offered_again_right_away(self):
        first = self.run_tool({"lazy": 0.9, "health": 0.8})["value"]["pick"]["name"]
        self.run_tool({"action": "tap", "recipe": first, "tap": "ate", "confirm": True})
        again = self.run_tool({"lazy": 0.9, "health": 0.8})["value"]["pick"]["name"]
        self.assertNotEqual(first, again)

    def test_comfort_budget_spent_shows_in_words(self):
        rows = [{"at": NOW - i * DAY / 2, "tap": "ate", "slug": f"x{i}", "H": 0.4} for i in range(1, 6)]
        (Path(self.d) / meal.TAPS_FILE).write_text("".join(json.dumps(r) + "\n" for r in rows))
        v = self.run_tool({"lazy": 0.3, "health": 0.0})["value"]
        self.assertIn("comfort budget used", v["week_line"])

    def test_week_action(self):
        v = self.run_tool({"action": "week", "lazy": 0.5, "health": 0.6})["value"]
        self.assertEqual(len(v["days"]), 7)
        self.assertIn("Blue Zones line", v["week_line"])

    def test_nothing_fits_is_a_reason_not_a_guess(self):
        self.assertIsNotNone(self.run_tool({"lazy": 1.0})["value"])  # the built-in pool has no-cook meals
        bad = Path(self.d) / "only-pizza.json"
        bad.write_text(json.dumps([{"name": "Pizza", "ingredients": ["white flour", "mozzarella cheese"],
                                    "tags": ["order-in"], "minutes": 2}]))
        out = meal.tool(self.d, {"lazy": 1.0}, NOW, {"meal_recipes_file": str(bad)}, {})
        self.assertIsNone(out["value"])
        self.assertIn("floor", out["reason"])

    def test_unknown_action(self):
        self.assertIsNone(self.run_tool({"action": "order"})["value"])

    def test_mealie_first_then_cache_then_built_in(self):
        cfg = {"meal_mealie_url": "http://mealie.test:9925"}
        fake = FakeMealie(MEALIE)
        out = self.run_tool({"lazy": 0.9, "health": 0.8}, cfg, {"MEALIE_API_TOKEN": "tok"}, opener=fake)
        self.assertEqual(out["value"]["pool"], "Mealie")
        self.assertEqual(out["value"]["pick"]["name"], "Nutty Pudding")
        self.assertTrue((Path(self.d) / meal.CACHE_FILE).exists())
        stale = dict(cfg, meal_cache_ttl_h=0)
        out = self.run_tool({"lazy": 0.9}, stale, {"MEALIE_API_TOKEN": "tok"}, opener=FakeMealie([], fail=True))
        self.assertEqual(out["value"]["pool"], "Mealie (cached)")
        self.assertIn("not reachable", out["note"])
        os.unlink(Path(self.d) / meal.CACHE_FILE)
        out = self.run_tool({"lazy": 0.9}, cfg, {}, opener=fake)
        self.assertEqual(out["value"]["pool"], "built-in pool")
        self.assertEqual(out["note"], "Mealie token not set")

    def test_fresh_cache_makes_no_request_then_refetches_when_stale(self):
        cfg = {"meal_mealie_url": "http://mealie.test:9925"}
        env = {"MEALIE_API_TOKEN": "tok"}
        fake = FakeMealie(MEALIE)
        meal.tool(self.d, {"lazy": 0.9, "health": 0.8}, NOW, cfg, env, opener=fake)
        self.assertEqual(len(fake.urls), 1 + len(MEALIE))
        again = FakeMealie(MEALIE)
        out = meal.tool(self.d, {"lazy": 0.9, "health": 0.8}, NOW + 3600, cfg, env, opener=again)
        self.assertEqual(out["value"]["pool"], "Mealie (cached)")
        self.assertNotIn("note", out)
        for args in ({"action": "week"}, {"action": "tap", "recipe": "Gallo pinto", "tap": "ate", "confirm": True}):
            out = meal.tool(self.d, args, NOW + 3600, cfg, env, opener=again)
            self.assertIsNotNone(out["value"], args)
        self.assertEqual(again.urls, [])
        meal.tool(self.d, {"lazy": 0.9}, NOW + (meal.CACHE_TTL_H + 1) * 3600, cfg, env, opener=again)
        self.assertEqual(len(again.urls), 1 + len(MEALIE))
        short = FakeMealie(MEALIE)
        meal.tool(self.d, {"lazy": 0.9}, NOW + (meal.CACHE_TTL_H + 2) * 3600, dict(cfg, meal_cache_ttl_h=0.5), env,
                  opener=short)
        self.assertEqual(len(short.urls), 1 + len(MEALIE))

    def test_token_file(self):
        p = Path(self.d) / "tok"
        p.write_text("tok\n")
        cfg = {"meal_mealie_url": "http://m", "meal_mealie_token_file": str(p)}
        self.assertEqual(self.run_tool({}, cfg, {}, opener=FakeMealie(MEALIE))["value"]["pool"], "Mealie")


class PluginWiring(unittest.TestCase):
    def test_registered_with_food_only_rules(self):
        self.assertIn("limitless_meal", plugin.TOOLS)
        desc = plugin.TOOLS["limitless_meal"][0]["description"]
        for phrase in ("never a supplement", "meal event", "never on a clock", "proxy, never measured", "confirm"):
            self.assertIn(phrase, desc)
        self.assertIn("limitless_meal", (ROOT / "plugin.yaml").read_text())

    def test_handler_runs_hermetic(self):
        d = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"LIMITLESS_STATE_DIR": d}, clear=False):
            os.environ.pop("MEALIE_API_TOKEN", None)
            out = json.loads(plugin._handler(plugin.TOOLS["limitless_meal"][1], "limitless_meal")(
                {"lazy": 0.9, "health": 0.8}))
        self.assertIsNotNone(out["value"])
        self.assertEqual(out["modality"], "proxy")


if __name__ == "__main__":
    unittest.main()
