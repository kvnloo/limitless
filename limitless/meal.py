"""The meal picker: one meal that fits how lazy the person feels and how much health they want right now.

Every recipe carries four numbers in 0..1:
    H health   Blueprint + Blue Zones rules over the ingredients (health_proxy): always a proxy, never measured
    T taste    the person's own taps (Ate it / Swapped / Skipped); 0.5 before any tap
    C comfort  how much it feels like comfort food (warm, rich, carb or cheesy); a recipe's own value or keywords
    E effort   total time (Mealie has no active-time field), steps and ingredients; a recipe's own value or
               effort_proxy

    score = h*H + (1-h)*(0.5*T + 0.5*C) + 0.3*T - 0.9*L*E          (h the health slider, L the laziness slider)

Hard cuts: E <= 1 - L + EFFORT_SLACK (the laziness budget); H >= FLOOR_H for every pick (the realistic floor); and
the seven-day mean H of what was eaten, with this pick, stays >= WEEK_MEAN_H (the Blue Zones 95/5 line). When the
week is already below the line, only a pick at or above it fits: comfort is budgeted, not banned.

Recipe pool, first that works: Mealie (config meal_mealie_url and the token in $MEALIE_API_TOKEN or the file in
config meal_mealie_token_file; cached in the state dir as meal-recipes.json), else the cache, else config
meal_recipes_file (a JSON list), else the canonical 25-recipe corpus (limitless/meal_recipes.json, shared with
bin/meal-pick and OpenNutriTracker). Taps land in meal-taps.jsonl in the state dir, only with the person's yes
(confirm).

Food only: Blueprint's meals, never its supplement stack. No amounts to take, no clinical advice, no clock times;
the offer belongs to a meal event (wake, the end of a focus block), never a schedule.
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional

from . import meal_pick
from .envelope import envelope, missing

FLOOR_H = 0.35
WEEK_MEAN_H = 0.75
EFFORT_SLACK = 0.05
WEEK_DAYS = 7
RECENT_DAYS = 2             # a meal eaten this recently is skipped when anything else fits (variety)
DAY_S = 86400.0
TAPS_FILE = "meal-taps.jsonl"
CACHE_FILE = "meal-recipes.json"
BUILT_IN_POOL = meal_pick.load()
POOL = BUILT_IN_POOL  # canonical 25-recipe corpus (limitless/meal_recipes.json), single source of truth
ACTIONS = ("pick", "tap", "week")
TAPS = ("ate", "swapped", "skipped")
TAP_WEIGHT = {"ate": 1.0, "swapped": -0.5, "skipped": -0.2}
TOKEN_ENV = "MEALIE_API_TOKEN"
FETCH_TIMEOUT_S = 10
CACHE_TTL_H = 6.0           # a Mealie fetch is 1 + N requests: reuse meal-recipes.json while it is this fresh
REPLY = "Reply: Ate it / Swapped / Skipped"

# Blueprint + Blue Zones food groups (bluezones.com food guidelines; Blueprint Super Veggie and Nutty Pudding).
GROUPS = {
    "beans": ("bean", "lentil", "chickpea", "garbanzo", "fava", "edamame", "tofu", "tempeh", "miso", "split pea",
              "pea protein", "hummus", "dal"),
    "greens": ("kale", "spinach", "chard", "collard", "greens", "arugula", "broccoli", "bok choy", "cabbage",
               "lettuce", "watercress", "dandelion", "fennel", "seaweed", "nori", "wakame"),
    "nuts_seeds": ("walnut", "almond", "cashew", "pecan", "macadamia", "peanut", "pistachio", "hazelnut", "hemp",
                   "chia", "flax*", "sesame", "tahini", "pumpkin seed", "sunflower seed", "pine nut"),
    "whole_grain": ("oat", "barley", "brown rice", "quinoa", "sourdough", "whole wheat", "wholewheat",
                    "whole-wheat", "whole grain", "wholegrain", "buckwheat", "millet", "farro", "bulgur", "rye",
                    "corn tortilla", "wild rice"),
    "olive_oil": ("olive oil",),
    "fruit": ("*berr*", "*cherr*", "apple", "banana", "orange", "pomegranate", "fig", "grape",
              "mango", "peach", "pear", "plum", "date", "kiwi", "avocado", "cocoa", "cacao"),
    "tubers_squash": ("sweet potato", "purple potato", "yam", "squash", "pumpkin", "taro"),
    "vegetables": ("cauliflower", "mushroom", "tomato", "onion", "garlic", "carrot", "pepper", "zucchini",
                   "eggplant", "bitter melon", "celery", "ginger", "turmeric", "beet", "leek", "asparagus",
                   "cucumber", "radish", "artichoke", "okra", "corn", "vegetable"),
}
ANIMAL = ("beef", "pork", "bacon", "ham", "sausage", "chicken", "turkey", "lamb", "salami", "pepperoni", "cheese",
          "mozzarella", "parmesan", "pecorino", "feta", "cream", "butter", "egg", "milk", "yogurt", "yoghurt",
          "fish", "salmon", "tuna", "sardine", "anchov*", "shrimp", "prawn", "ghee", "lard", "gelatin")
PLANT_QUALIFIERS = ("soy", "oat", "almond", "macadamia", "pea protein", "pea milk", "coconut", "cashew", "rice milk",
                    "hemp", "vegan", "plant", "nutritional yeast", "peanut butter", "cocoa butter", "chickpea",
                    "eggplant")
PROCESSED = ("white bread", "white flour", "all-purpose flour", "pepperoni", "hot dog", "bacon", "sausage", "soda",
             "candy", "chips", "frozen pizza", "margarine", "refined", "takeout", "take-out", "order-in",
             "deep-fried", "deep fried", "instant noodle", "processed")
ADDED_SUGAR = ("sugar", "syrup", "honey", "agave", "chocolate chip", "candy", "molasses", "sweetened")
NOT_SUGAR = ("no sugar", "sugar-free", "unsweetened", "sugar snap")
NOT_FRUIT = ("vinegar", "cider")  # apple cider vinegar is a condiment, not fruit
COMFORT = ("pasta", "mac", "cheese", "chili", "stew", "soup", "curry", "pizza", "toast", "taco", "burrito",
           "quesadilla", "pie", "stroganoff", "bolognese", "lasagna", "risotto", "pancake", "noodle", "burger",
           "fries", "gratin", "casserole", "dumpling", "pudding", "comfort", "creamy", "baked", "roast")


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def _num(v) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


_RX: dict = {}


def _rx(w: str):
    """A whole word or phrase with an optional plural (bean, beans; tomato, tomatoes; berry, berries), or a stem
    when the entry ends in '*' (flax*: flaxseed). Never inside another word (oat is not goat, corn is not
    peppercorn), unless the entry also starts with '*': *berr* is any berry word (blueberries, strawberries)."""
    if w not in _RX:
        if w.startswith("*") and w.endswith("*"):
            _RX[w] = re.compile(re.escape(w[1:-1]))
        elif w.endswith("*"):
            _RX[w] = re.compile(r"(?<![a-z])" + re.escape(w[:-1]))
        else:
            stem = re.escape(w[:-1]) + r"(?:y|ies)" if w.endswith("y") else re.escape(w) + r"(?:s|es)?"
            _RX[w] = re.compile(r"(?<![a-z])" + stem + r"(?![a-z])")
    return _RX[w]


def _has(text: str, words: Iterable[str]) -> bool:
    return any(_rx(w).search(text) for w in words)


def _is_animal(ing: str) -> bool:
    return _has(ing, ANIMAL) and not _has(ing, PLANT_QUALIFIERS)


def _is_sugar(ing: str) -> bool:
    return _has(ing, ADDED_SUGAR) and not _has(ing, NOT_SUGAR)


def _in_group(ings: list, group: str, words) -> bool:
    """A food group is present when one ingredient names it; fruit never counts from a vinegar or cider."""
    return any(_has(i, words) and not (group == "fruit" and _has(i, NOT_FRUIT)) for i in ings)


def health_proxy(ingredients: Iterable[str], tags: Iterable[str] = (), sugar_g: Optional[float] = None) -> dict:
    """H from the Blueprint + Blue Zones rules: a base, plus each food group present (beans, greens, nuts and seeds,
    whole grain, olive oil, fruit, tubers and squash, other vegetables), plus the plant share, minus processing and
    added sugar (per serving over the Blue Zones daily 28 g line, or sugar ingredients when no nutrition is known).
    Returns {H, groups, plant_share, processed, sugar}; always a proxy: no food was weighed."""
    ings = [str(i).lower() for i in ingredients if str(i).strip()]
    tagtext = " ".join(str(t).lower() for t in tags)
    if not ings:
        return {"H": None, "groups": [], "plant_share": None, "processed": 0, "sugar": "unknown"}
    groups = [g for g, words in GROUPS.items() if _in_group(ings, g, words)]
    plant_share = 1.0 - sum(1 for i in ings if _is_animal(i)) / len(ings)
    processed = sum(1 for i in ings if _has(i, PROCESSED)) + (1 if _has(tagtext, PROCESSED) else 0)
    sugar_items = sum(1 for i in ings if _is_sugar(i))
    if sugar_g is not None:
        sugar_pen, sugar = (0.25, "over the daily line") if sugar_g > 28 else (
            (0.1, "near the daily line") if sugar_g > 14 else (0.0, "low"))
    else:
        sugar_pen, sugar = min(0.15, 0.05 * sugar_items), ("some added" if sugar_items else "none added")
    h = 0.25 + 0.1 * len(groups) + 0.2 * plant_share - 0.1 * processed - sugar_pen
    return {"H": round(_clamp(h), 3), "groups": groups, "plant_share": round(plant_share, 3),
            "processed": processed, "sugar": sugar}


def effort_proxy(minutes: Optional[float], steps: int = 0, n_ingredients: int = 0, no_cook: bool = False) -> float:
    """E from the recipe's total time (the main term; Mealie has no active-time field, so a long bake costs as
    much as long stirring unless the recipe sets limitless_effort), the number of steps and of ingredients. No
    time known reads as a middling twenty-five minutes, never as no effort."""
    m = 25.0 if minutes is None else max(0.0, minutes)
    e = 0.02 + 0.75 * min(m, 90.0) / 80.0 + 0.15 * min(steps, 15) / 15.0 + 0.1 * min(n_ingredients, 20) / 20.0
    if no_cook:  # assemble or reheat: active minutes only (five minutes fits even at full laziness)
        e = min(e, 0.12, 0.02 + 0.006 * m)
    return round(_clamp(e), 3)


def comfort_proxy(name: str, tags: Iterable[str] = ()) -> float:
    text = (name + " " + " ".join(tags)).lower()
    return round(_clamp(0.35 + 0.15 * sum(1 for w in COMFORT if _rx(w).search(text))), 3)


_LEAD_NUM = re.compile(r"^\s*(\d+(?:\.\d+)?)")


def sugar_grams(v) -> Optional[float]:
    """Grams of sugar from a number or Mealie's free text ("30 g", "30g", "12.5 grams"); else None (unknown)."""
    n = _num(v)
    if n is not None:
        return max(0.0, n)
    m = _LEAD_NUM.match(v) if isinstance(v, str) else None
    return float(m.group(1)) if m else None


_ISO = re.compile(r"^P(?:T)?(?:(\d+)H)?(?:(\d+)M)?$", re.I)
_HOURS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\b", re.I)
_MINS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:m|min|mins|minute|minutes)\b", re.I)


def minutes_of(v) -> Optional[float]:
    """Minutes from a number, an ISO duration (PT1H20M) or Mealie's free text (1 hour 20 minutes); else None."""
    n = _num(v)
    if n is not None:
        return max(0.0, n)
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip()
    m = _ISO.match(s)
    if m and (m.group(1) or m.group(2)):
        return float(m.group(1) or 0) * 60 + float(m.group(2) or 0)
    h, mi = _HOURS.search(s), _MINS.search(s)
    if h or mi:
        return (float(h.group(1)) * 60 if h else 0.0) + (float(mi.group(1)) if mi else 0.0)
    return None


def _names(items) -> list:
    out = []
    for t in items or []:
        if isinstance(t, dict):
            t = t.get("name")
        if isinstance(t, str) and t.strip():
            out.append(t.strip())
    return out


def _ingredient_text(i) -> str:
    if isinstance(i, str):
        return i
    if not isinstance(i, dict):
        return ""
    food = i.get("food") if isinstance(i.get("food"), dict) else {}
    parts = [food.get("name"), i.get("note"), i.get("display"), i.get("originalText"), i.get("title")]
    return " ".join(p for p in parts if isinstance(p, str) and p.strip())


def _region_slug(v) -> Optional[str]:
    if not isinstance(v, str) or not v.strip():
        return None
    return re.sub(r"\s+", "-", v.strip().lower())


def normalize(raw: Mapping, source: str = "mealie") -> Optional[dict]:
    """One recipe as the picker's dict, from a Mealie recipe, a recipes-file row or the canonical 25-recipe corpus.
    H is always computed here (health_proxy); C and E come from the recipe's own value (Mealie extras
    limitless_comfort / limitless_effort, comfort / effort, or canonical comfort_score / effort_min) when set,
    else the proxies. None when the recipe has no name or no ingredients to judge."""
    if not isinstance(raw, Mapping):
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    ings = [s for s in (_ingredient_text(i) for i in raw.get("recipeIngredient") or raw.get("ingredients") or [])
            if s.strip()]
    tags = _names(raw.get("tags")) + _names(raw.get("recipeCategory"))
    region = _region_slug(raw.get("region")) or next((_region_slug(t) for t in tags if t.lower() in REGIONS), None)
    if not tags:
        # Canonical 25-recipe entries carry region, key_ingredients, comfort_swap and make_ahead instead of tags.
        extra_tags = ([region] if region else []) + [
            str(k).strip().lower() for k in raw.get("key_ingredients") or [] if isinstance(k, str) and k.strip()
        ]
        if raw.get("comfort_swap"):
            extra_tags.append("comfort-swap")
        if raw.get("make_ahead"):
            extra_tags.append("make-ahead")
        tags = extra_tags
    nutrition = raw.get("nutrition") if isinstance(raw.get("nutrition"), Mapping) else {}
    sugar_g = sugar_grams(nutrition.get("sugarContent"))
    hp = health_proxy(ings, tags, sugar_g)
    if hp["H"] is None:
        return None
    extras = raw.get("extras") if isinstance(raw.get("extras"), Mapping) else {}
    # Total time (Mealie has no active-time field): minutes, totalTime or effort_min, else prep + cook.
    minutes = next(
        (m for m in (minutes_of(raw.get(k)) for k in ("minutes", "totalTime", "effort_min")) if m is not None), None)
    if minutes is None:
        parts = [m for m in (minutes_of(raw.get(k)) for k in ("prepTime", "performTime")) if m is not None]
        minutes = sum(parts) if parts else None
    if isinstance(raw.get("recipeInstructions"), list):
        steps = len(raw["recipeInstructions"])
    elif isinstance(raw.get("steps"), list):
        steps = len(raw["steps"])
    else:
        steps = int(_num(raw.get("steps")) or 0)
    no_cook = any(t.lower() in ("no-cook", "no cook", "leftovers", "order-in") for t in tags)

    def own(*keys):
        for k in keys:
            for d in (extras, raw):
                try:
                    v = float(d.get(k)) if d.get(k) is not None else None
                except (TypeError, ValueError):
                    v = None
                if v is not None and 0 <= v <= 1:
                    return v
        return None

    e = own("limitless_effort", "effort")
    if e is None and _num(raw.get("effort_min")) is not None:
        # Align canonical effort_min (8..60 min) with meal_pick.effort_budget(lazy) = 8 + floor(52 * (1 - lazy)).
        e = round(_clamp((_num(raw.get("effort_min")) - 8.0) / 52.0), 3)
    c = own("limitless_comfort", "comfort", "comfort_score")
    slug = raw.get("slug") or raw.get("id") or _slug(name)
    return {"name": name.strip(), "slug": str(slug), "source": source,
            "region": region,
            "minutes": minutes, "tags": tags, "make_ahead": bool(raw.get("make_ahead")),
            "H": hp["H"], "C": c if c is not None else comfort_proxy(name, tags),
            "E": e if e is not None else effort_proxy(minutes, steps, len(ings), no_cook),
            "health": hp}


REGIONS = ("blueprint", "nicoya", "ikaria", "sardinia", "okinawa", "loma-linda", "loma linda", "bluezones-guide",
           "plant-chef", "comfort-swap", "comfort")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


# --- taste from taps --------------------------------------------------------------------------------------------


def load_taps(state_dir) -> list:
    rows = []
    try:
        text = (Path(state_dir) / TAPS_FILE).read_text(encoding="utf-8")
    except OSError:
        return rows
    for ln in text.splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("tap") in TAPS and isinstance(r.get("slug"), str) and _num(r.get("at")):
            rows.append(r)
    return rows


def taste_weights(taps: list) -> tuple:
    """(per recipe, per tag) weights from the taps: Ate it +1, Swapped -0.5 (and +1 for the meal swapped to),
    Skipped -0.2."""
    by_recipe, by_tag = {}, {}

    def add(slug, tags, w):
        by_recipe[slug] = by_recipe.get(slug, 0.0) + w
        for t in tags or []:
            by_tag[t.lower()] = by_tag.get(t.lower(), 0.0) + w

    for r in taps:
        add(r["slug"], r.get("tags"), TAP_WEIGHT[r["tap"]])
        if r["tap"] == "swapped" and isinstance(r.get("to_slug"), str):
            add(r["to_slug"], r.get("to_tags"), TAP_WEIGHT["ate"])
    return by_recipe, by_tag


def taste(recipe: Mapping, weights: tuple) -> float:
    """T: 0.5 with no taps; the recipe's own taps move it most, taps on its tags a little."""
    by_recipe, by_tag = weights
    w = by_recipe.get(recipe["slug"], 0.0)
    tw = [by_tag[t.lower()] for t in recipe.get("tags") or [] if t.lower() in by_tag]
    t = 0.5 + 0.35 * math.tanh(0.5 * w) + 0.15 * (math.tanh(0.5 * sum(tw) / len(tw)) if tw else 0.0)
    return round(_clamp(t), 3)


def eaten(taps: list, now: float, days: float = WEEK_DAYS) -> list:
    """What was eaten in the last ``days``: (at, slug, H) for each Ate it, and the meal swapped to."""
    out = []
    for r in taps:
        if now - float(r["at"]) > days * DAY_S or float(r["at"]) > now:
            continue
        if r["tap"] == "ate" and _num(r.get("H")) is not None:
            out.append((float(r["at"]), r["slug"], float(r["H"])))
        elif r["tap"] == "swapped" and isinstance(r.get("to_slug"), str) and _num(r.get("to_H")) is not None:
            out.append((float(r["at"]), r["to_slug"], float(r["to_H"])))
    return out


# --- scoring and picking (the prototype's rules, unchanged) -----------------------------------------------------


def score(r: Mapping, lazy: float, health: float) -> float:
    lam = 0.9 * lazy  # not lazy: effort costs nothing; very lazy: effort costs a lot
    return health * r["H"] + (1 - health) * (0.5 * r["T"] + 0.5 * r["C"]) + 0.3 * r["T"] - lam * r["E"]


def budget(lazy: float) -> float:
    return 1 - lazy + EFFORT_SLACK


def fits(r: Mapping, lazy: float, week_hs: Iterable[float] = (), *, include_make_ahead: bool = False) -> bool:
    """The hard cuts: the laziness budget, make-ahead gate, per-pick floor and the seven-day line."""
    if r.get("make_ahead") and not include_make_ahead:
        return False
    if r["E"] > budget(lazy) or r["H"] < FLOOR_H:
        return False
    hs = list(week_hs)
    if not hs:
        return True
    return (sum(hs) + r["H"]) / (len(hs) + 1) >= WEEK_MEAN_H or r["H"] >= WEEK_MEAN_H


def pick(recipes: list, lazy: float, health: float, k: int = 3, exclude: Iterable[str] = (),
         week_hs: Iterable[float] = ()) -> list:
    ex, hs = set(exclude), list(week_hs)
    ok = [r for r in recipes if fits(r, lazy, hs) and r["name"] not in ex and r.get("slug") not in ex]
    return sorted(ok, key=lambda r: score(r, lazy, health), reverse=True)[:k]


def week(recipes: list, days: list) -> tuple:
    """days: [(lazy, health)]. One pick per day, no repeats; returns (plan, mean H of the picks)."""
    used, plan = set(), []
    for lazy, health in days:
        top = pick(recipes, lazy, health, k=1, exclude=used)
        if not top:
            plan.append((lazy, health, None))
            continue
        used.add(top[0]["name"])
        plan.append((lazy, health, top[0]))
    hs = [p[2]["H"] for p in plan if p[2]]
    return plan, (sum(hs) / len(hs) if hs else 0.0)


# --- the recipe pool --------------------------------------------------------------------------------------------


def _get_json(url: str, token: str, opener: Callable) -> object:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    with opener(req, timeout=FETCH_TIMEOUT_S) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_mealie(base_url: str, token: str, opener: Callable = urllib.request.urlopen) -> list:
    """Every recipe in Mealie with its ingredients: the paged list, then each recipe by slug."""
    base = base_url.rstrip("/")
    out, page = [], 1
    while page <= 50:
        data = _get_json(f"{base}/api/recipes?{urllib.parse.urlencode({'page': page, 'perPage': 100})}", token,
                         opener)
        items = data.get("items", []) if isinstance(data, dict) else []
        for it in items:
            slug = it.get("slug") if isinstance(it, dict) else None
            if isinstance(slug, str) and slug:
                full = _get_json(f"{base}/api/recipes/{urllib.parse.quote(slug)}", token, opener)
                if isinstance(full, dict):
                    out.append(full)
        if not isinstance(data, dict) or page >= int(_num(data.get("total_pages")) or 1):
            break
        page += 1
    return out


def _save_json(state_dir, name: str, data) -> None:
    d = Path(state_dir)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{name}-", suffix=".tmp", dir=str(d))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, d / name)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _token(cfg: Mapping, env: Mapping) -> Optional[str]:
    if env.get(TOKEN_ENV):
        return env[TOKEN_ENV]
    p = cfg.get("meal_mealie_token_file")
    if isinstance(p, str) and p:
        try:
            return Path(os.path.expanduser(p)).read_text(encoding="utf-8").strip() or None
        except OSError:
            return None
    return None


def _resolve(state_dir, p: str) -> Path:
    q = Path(os.path.expanduser(p))
    return q if q.is_absolute() else Path(state_dir) / q


def _read_cache(cache: Path) -> Optional[tuple]:
    """(recipes, fetched at) from meal-recipes.json, or None when absent, unreadable or empty."""
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        rs = [r for r in (normalize(x, "mealie") for x in data.get("recipes", [])) if r]
        at = _num(data.get("at"))
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    return (rs, at) if rs and at is not None else None


def pool(state_dir, cfg: Mapping, env: Mapping, now: float, opener: Callable = urllib.request.urlopen) -> tuple:
    """(recipes, source words, age_h, note). A fresh cache (younger than config meal_cache_ttl_h, default
    CACHE_TTL_H) first, with no request; else Mealie (and refresh the cache), else the stale cache, else the
    recipes file, else the built-in pool."""
    url, note = cfg.get("meal_mealie_url"), None
    cache = Path(state_dir) / CACHE_FILE
    ttl = _num(cfg.get("meal_cache_ttl_h"))
    ttl = CACHE_TTL_H if ttl is None or ttl < 0 else ttl
    if isinstance(url, str) and url:
        cached = _read_cache(cache)
        if cached and 0 <= now - cached[1] < ttl * 3600.0:
            return cached[0], "Mealie (cached)", (now - cached[1]) / 3600.0, None
        tok = _token(cfg, env)
        if tok:
            try:
                raw = fetch_mealie(url, tok, opener)
                rs = [r for r in (normalize(x, "mealie") for x in raw) if r]
                if rs:
                    _save_json(state_dir, CACHE_FILE, {"at": now, "recipes": raw})
                    return rs, "Mealie", 0.0, None
                note = "Mealie has no recipe with ingredients yet"
            except Exception as exc:  # noqa: BLE001 - a Mealie outage falls back, never breaks the tool
                note = f"Mealie not reachable ({type(exc).__name__})"
        else:
            note = "Mealie token not set"
        if cached:
            return cached[0], "Mealie (cached)", max(0.0, (now - cached[1]) / 3600.0), note
    f = cfg.get("meal_recipes_file")
    if isinstance(f, str) and f:
        p = _resolve(state_dir, f)
        try:
            rs = [r for r in (normalize(x, "file") for x in json.loads(p.read_text(encoding="utf-8"))) if r]
            if rs:
                return rs, "recipes file", max(0.0, (now - p.stat().st_mtime) / 3600.0), note
        except (OSError, ValueError, TypeError):
            note = (note + "; " if note else "") + "recipes file not readable"
    rs = [r for r in (normalize(x, "built-in") for x in POOL) if r]
    return rs, "built-in pool", 0.0, note


# --- words ------------------------------------------------------------------------------------------------------


def health_words(h: float) -> str:
    return "very healthy" if h >= 0.85 else "healthy" if h >= WEEK_MEAN_H else "fair" if h >= 0.55 else \
        "comfort pick" if h >= FLOOR_H else "below the floor"


def effort_words(e: float) -> str:
    return "no cooking" if e <= 0.15 else "quick" if e <= 0.3 else "some cooking" if e <= 0.55 else "a project"


def slider_words(lazy: float, health: float) -> str:
    lz = "very lazy" if lazy >= 0.8 else "a bit lazy" if lazy >= 0.5 else "up for cooking"
    hz = "health first" if health >= 0.7 else "balanced" if health >= 0.4 else "comfort first"
    return f"{lz}, {hz}"


def _slider(args: Mapping, key: str, default: float) -> float:
    v = _num(args.get(key))
    return default if v is None else _clamp(v)


def _public(r: Mapping, raw: bool, lazy: float, health: float) -> dict:
    out = {"name": r["name"], "region": r.get("region"), "source": r["source"],
           "health": health_words(r["H"]), "effort": effort_words(r["E"]),
           "food_groups": list(r["health"]["groups"])}
    if raw:
        out.update({"H": r["H"], "T": r["T"], "C": r["C"], "E": r["E"], "minutes": r.get("minutes"),
                    "score": round(score(r, lazy, health), 3)})
    return out


def _find(recipes: list, ref) -> Optional[dict]:
    if not isinstance(ref, str) or not ref.strip():
        return None
    s = ref.strip().lower()
    return next((r for r in recipes if r["slug"].lower() == s or r["name"].lower() == s), None) or next(
        (r for r in recipes if s in r["name"].lower()), None)


def tool(state_dir, args: Mapping, now: float, cfg: Mapping, env: Mapping, raw: bool = False,
         opener: Callable = urllib.request.urlopen) -> dict:
    """limitless_meal: action pick (default), tap or week. Modality proxy: H is the rules' estimate of a recipe."""
    action = args.get("action") or "pick"
    if action not in ACTIONS:
        return missing(f"unknown action; use one of {', '.join(ACTIONS)}")
    recipes, source, age_h, note = pool(state_dir, cfg, env, now, opener)
    taps = load_taps(state_dir)
    weights = taste_weights(taps)
    for r in recipes:
        r["T"] = taste(r, weights)
    lazy, health = _slider(args, "lazy", 0.5), _slider(args, "health", 0.5)

    if action == "tap":
        return _tap(state_dir, args, now, recipes, taps)

    if action == "week":
        plan, mean = week(recipes, [(lazy, health)] * WEEK_DAYS)
        days = [{"day": i + 1, "meal": r["name"] if r else None} for i, (_, _, r) in enumerate(plan)]
        ok = mean >= WEEK_MEAN_H
        val = {"sliders": slider_words(lazy, health), "days": days,
               "week_line": "the week stays on the Blue Zones line" if ok else
               "the week falls below the Blue Zones line: swap a comfort day",
               "pool": source}
        if raw:
            val["mean_H"] = round(mean, 3)
        env_ = envelope(val, "proxy", age_h)
        return dict(env_, note=note) if note else env_

    week_rows = eaten(taps, now)
    week_hs = [h for _, _, h in week_rows]
    recent = {slug for at, slug, _ in week_rows if now - at <= RECENT_DAYS * DAY_S}
    top = pick(recipes, lazy, health, k=3, exclude=recent, week_hs=week_hs) or pick(
        recipes, lazy, health, k=3, week_hs=week_hs)
    if not top:
        why = "nothing in the pool fits this effort budget at the health floor" if not week_hs else \
            "nothing fits this effort budget and the week's health line; try a little less lazy"
        return missing(why)
    best = top[0]
    below = bool(week_hs) and sum(week_hs) / len(week_hs) < WEEK_MEAN_H
    val = {"pick": _public(best, raw, lazy, health),
           "alternatives": [r["name"] for r in top[1:]],
           "sliders": slider_words(lazy, health),
           "week_line": ("comfort budget used this week: healthier picks only" if below else
                         "within the Blue Zones line this week" if week_hs else "no meals tapped this week yet"),
           "offer": f"Meal: {best['name']} ({effort_words(best['E'])}, {health_words(best['H'])}). {REPLY}",
           "pool": source}
    env_ = envelope(val, "proxy", age_h)
    return dict(env_, note=note) if note else env_


def _tap(state_dir, args: Mapping, now: float, recipes: list, taps: list) -> dict:
    tap = args.get("tap")
    if tap not in TAPS:
        return missing("tap must be ate, swapped or skipped")
    r = _find(recipes, args.get("recipe"))
    if r is None:
        return missing("recipe not in the pool; name the offered meal")
    if args.get("confirm") is not True:
        return missing("not recorded: a tap needs confirm true, the person's own Ate it / Swapped / Skipped")
    row = {"at": now, "tap": tap, "slug": r["slug"], "name": r["name"], "tags": r.get("tags") or [], "H": r["H"]}
    if tap == "swapped":
        to = _find(recipes, args.get("swapped_to"))
        if to is not None:
            row.update({"to_slug": to["slug"], "to_name": to["name"], "to_tags": to.get("tags") or [],
                        "to_H": to["H"]})
    d = Path(state_dir)
    d.mkdir(parents=True, exist_ok=True)
    p = d / TAPS_FILE
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    words = {"ate": "ate it", "swapped": "swapped", "skipped": "skipped"}[tap]
    val = {"recorded": words, "meal": r["name"], "swapped_to": row.get("to_name"),
           "taste": "taste weights updated from this tap"}
    return envelope(val, "self_report", 0.0)
