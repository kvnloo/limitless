"""Meal engine v0: pick a meal from a small recipe corpus with three sliders. Deterministic; no LLM.

    picks = pick(corpus, lazy=60, health=70, comfort=20, recent=[...])   # top N, each with reasons

Sliders (0-100 each):
  lazy     how little effort the person wants right now. It sets a hard budget: hands-on minutes, total minutes
           and dishes to wash. A recipe over any budget is dropped, never just ranked lower.
  health   the weight w on the health score: rank = health_score * w + taste * (1 - w).
  comfort  the comfort <-> goal slider. At 0 taste is the crowd rating alone (goal mode). Toward 100 the taste
           term leans on the comfort score. From COMFORT_MODE up the picks are healthier takes on comfort dishes
           (``comfort_of`` set), each saying which comfort dish it stands in for.

Variety: a recipe eaten in ``recent`` (newest first) loses points, and so does one from the same region or sharing
key ingredients with the last few meals, so the top picks rotate across Okinawa, Sardinia, Nicoya, Ikaria and Loma
Linda instead of repeating.

Scores come from fixed keyword rules over each recipe's ingredient lines (``score_recipe``), applied once when the
corpus is built; effort is estimated from the recipe text (proxy, not timed). Blueprint rules that apply to food
only: legumes and greens score up, seed oils score down and get an olive-oil swap note, nothing is suggested in
the wind-down window (the eating window). No supplements, no amounts to take, no clinical advice.

``lazy_default(labels)`` turns limitless labels (window, sleep debt, naps) into a laziness default: a trough, a lot
of sleep debt or a nap day mean lazier. Unknown labels change nothing.

``meal_line(pick)`` is the words-only line limitless_propose shows: no digits, labels not numbers.

Stdlib only. Nothing here writes, sends or logs intake.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence

CORPUS_PATH = Path(__file__).with_name("data") / "meal-corpus.json"
REGIONS = ("Okinawa", "Sardinia", "Nicoya", "Ikaria", "Loma Linda")
COMFORT_MODE = 60
TOP_N = 5

# ---- scoring rubric (used when the corpus is built; kept here so it is tested and readable) -------------------

_W = r"\b(?:{})\b"
LEGUMES = _W.format("beans?|lentils?|chick ?peas?|garbanzo|black-eyed|tofu|tempeh|edamame|split peas?|fava|"
                    "cannellini|pinto|borlotti|miso|natto|hummus")
GREENS = _W.format("kale|spinach|chard|collards?|broccoli|cauliflower|cabbage|bok choy|arugula|greens|"
                   "watercress|dandelion|brussels|cavolo|moringa|fennel")
VEG = _W.format("onions?|garlic|carrots?|celery|tomato(?:es)?|peppers?|zucchini|eggplant|squash|pumpkin|kabocha|"
                "sweet potato(?:es)?|potato(?:es)?|mushrooms?|shiitake|leeks?|beets?|corn|peas|asparagus|"
                "artichoke|cucumber|radish|avocado|okra|parsnip|turnip|bean sprouts|hearts of palm|yam|"
                "berries|blueberries|cherries|pomegranate|apple|pear|lemon|lime|orange|banana|pineapple")
WHOLE_GRAIN = _W.format("brown rice|farro|barley|oats?|oatmeal|quinoa|whole[- ]wheat|whole grain|buckwheat|soba|"
                        "wheat berr(?:y|ies)|millet|bulgur|freekeh|sorghum|wild rice|polenta|corn masa|nixtamal")
NUTS = _W.format("walnuts?|almonds?|cashews?|macadamias?|pecans?|pistachios?|hazelnuts?|flax(?:seed)?|chia|"
                 "hemp|pumpkin seeds|sesame|tahini|peanuts?")
OLIVE = r"olive oil"
SPICE = _W.format("turmeric|ginger|cumin|oregano|rosemary|thyme|basil|parsley|cilantro|mint|dill|sage|"
                  "paprika|cinnamon|chili|chile|jalape\\w*|black pepper")
DAIRY = _W.format("cheese|pecorino|parmesan|feta|butter|heavy cream|cream cheese|mozzarella|ricotta|ghee")
SUGAR = _W.format("sugar|maple|honey|syrup|agave|molasses")
SEED_OIL = _W.format("canola|vegetable oil|sunflower oil|corn oil|soybean oil|grapeseed|safflower|"
                     "cottonseed|rice bran oil")
REFINED = _W.format("white rice|white flour|all-purpose flour|pasta|noodles|linguin\\w*|spaghetti|bread|"
                    "tortillas?|phyllo|filo")
FRIED = _W.format("fried|fritters?|deep[- ]fry|pan[- ]fry")

COMFORT_WORDS = _W.format("pasta|noodles?|linguin\\w*|fritters?|cakes?|pancakes?|pie|bread|potato(?:es)?|gumbo|"
                          "casserole|cheese|pecorino|musubi|don|curry|chili|mac|pudding|shakshuka|risotto")
WARM_BOWL = _W.format("soup|stew|chili|curry|gumbo|minestrone|porridge|kitchari|dal|fagioli")
SWEET = _W.format("maple|banana|dates?|cocoa|cacao|chocolate|cinnamon|honey|vanilla")
COLD = _W.format("salad|ceviche|raw|tabouli|tabbouleh|slaw|smoothie")

COOKWARE = {
    "pot": r"\b(?:pot|saucepan|stockpot|dutch oven|soup pot)\b",
    "pan": r"\b(?:skillet|frying pan|saute pan|sauté pan|wok|pan)\b",
    "tray": r"\b(?:baking sheet|sheet pan|baking dish|casserole dish|loaf pan|roasting pan|pie dish|tray)\b",
    "blender": r"\b(?:blender|food processor|immersion)\b",
    "bowl": r"\b(?:bowl)\b",
    "steamer": r"\b(?:steamer|rice cooker)\b",
}


def _hits(pattern: str, text: str) -> int:
    return len(set(m.group(0).lower() for m in re.finditer(pattern, text, re.I)))


def score_recipe(title: str, ingredients: Sequence[str], steps: Sequence[str] = ()) -> dict:
    """Health score, comfort score, effort estimate and the matched words, from fixed keyword rules."""
    ing = " \n".join(ingredients).lower()
    t = (title or "").lower()
    why_h, warn = [], []
    h = 45
    if re.search(LEGUMES, ing):
        h += 14; why_h.append("legumes")
    g = _hits(GREENS, ing)
    if g:
        h += min(14, 7 * g); why_h.append("greens or crucifers")
    v = _hits(VEG, ing)
    h += min(15, 3 * v)
    if v >= 4:
        why_h.append("many vegetables")
    if re.search(WHOLE_GRAIN, ing):
        h += 6; why_h.append("whole grain")
    if re.search(NUTS, ing):
        h += 5; why_h.append("nuts or seeds")
    if re.search(OLIVE, ing):
        h += 4; why_h.append("olive oil")
    h += min(6, 2 * _hits(SPICE, ing))
    dairy = re.sub(r"\b(?:peanut|almond|nut|cashew|seed|sunflower seed|apple|cocoa) butter\b|\bcashew (?:cheese|cream)",
                   "", ing)
    if re.search(DAIRY, dairy):
        h -= 10; warn.append("dairy fat")
    if re.search(SUGAR, ing):
        h -= 8; warn.append("added sugar")
    if re.search(SEED_OIL, ing):
        h -= 10; warn.append("seed oil (swap: olive oil)")
    if re.search(REFINED, ing) and not re.search(r"whole[- ]wheat|whole grain|soba|corn tortilla", ing):
        h -= 5; warn.append("refined starch")
    if re.search(FRIED, " ".join(steps).lower() + " " + t) and "stir" not in t:
        h -= 6; warn.append("pan-fried")
    health = max(5, min(98, h))

    c = 25
    c += 25 if re.search(COMFORT_WORDS, t + " " + ing) else 0
    c += 15 if re.search(WARM_BOWL, t) else 0
    c += 8 if re.search(SWEET, t + " " + ing) else 0
    c += 8 if re.search(DAIRY, dairy) else 0
    c += 6 if re.search(r"\brice\b", ing) and re.search(LEGUMES, ing) else 0
    c -= 12 if re.search(COLD, t) else 0
    comfort = max(5, min(95, c))

    text = " ".join(steps).lower()
    mins = 0
    for m in re.finditer(r"(\d+)(?:\s*(?:-|to|–)\s*(\d+))?\s*(hours?|hrs?|minutes?|mins?)\b", text):
        n = int(m.group(2) or m.group(1))
        mins += n * 60 if m.group(3).startswith(("h",)) else n
    overnight = bool(re.search(r"overnight|soak", text))
    active = round(2 + 0.7 * len(ingredients) + 1.5 * len(steps))
    total = min(240, active + mins) + (480 if overnight else 0)
    dishes = max(1, sum(1 for pat in COOKWARE.values() if re.search(pat, text)))
    return {"health_score": health, "comfort_score": comfort, "active_min": active, "effort_min": total,
            "dishes": dishes, "make_ahead": overnight, "health_why": why_h, "health_warn": warn,
            "key_ingredients": _key_ingredients(ing)}


def _key_ingredients(ing: str) -> list:
    out = []
    for pat in (LEGUMES, GREENS, WHOLE_GRAIN, NUTS, VEG):
        for m in re.finditer(pat, ing, re.I):
            w = m.group(0).lower().rstrip("s") if not m.group(0).lower().endswith("ss") else m.group(0).lower()
            if w not in out and w not in ("onion", "garlic", "lemon", "lime"):
                out.append(w)
    return out[:8]


# ---- sliders -> budget -----------------------------------------------------------------------------------------

def budget(lazy: int) -> dict:
    """The effort budget the laziness slider allows (hard filter)."""
    L = max(0, min(100, int(lazy)))
    return {"active_min": round(60 - 0.5 * L),        # 0 -> an hour hands-on, 100 -> ten minutes
            "effort_min": round(150 - 1.15 * L),      # 0 -> two and a half hours, 100 -> half an hour
            "dishes": max(1, 5 - round(L / 25))}      # 0 -> five dishes, 100 -> one


def lazy_default(labels: Optional[Mapping] = None, base: int = 35) -> dict:
    """The laziness slider's default from limitless labels, and why. Unknown labels change nothing."""
    labels = labels or {}
    lazy, why = base, []
    win = labels.get("window")
    if win == "trough":
        lazy += 25; why.append("trough window")
    elif win == "wind_down":
        lazy += 20; why.append("wind-down window")
    elif win == "peak":
        lazy -= 10; why.append("peak window")
    debt = str(labels.get("sleep_debt") or "")
    if debt.startswith("a lot of sleep debt"):
        lazy += 25; why.append("a lot of sleep debt")
    elif debt.startswith("some sleep debt"):
        lazy += 10; why.append("some sleep debt")
    naps = str(labels.get("naps") or "")
    if naps and "none" not in naps and "unknown" not in naps:
        lazy += 15; why.append("a nap day")
    return {"lazy": max(0, min(100, lazy)), "because": why or ["no limitless label moved it"]}


# ---- ranking ---------------------------------------------------------------------------------------------------

def load_corpus(path: Optional[Path] = None) -> list:
    return json.loads(Path(path or CORPUS_PATH).read_text())


def _taste(r: Mapping, comfort: int) -> float:
    crowd = r.get("crowd_rating")
    # site star average 3..4.5 -> 0..100 (the site's averages sit in a narrow band); unknown is neutral
    crowd = 50.0 if crowd is None else max(0.0, min(100.0, (float(crowd) - 3) / 1.5 * 100))
    k = comfort / 100
    return k * r["comfort_score"] + (1 - k) * crowd


def _variety(r: Mapping, recent: Sequence[Mapping]) -> tuple:
    pen, why = 0.0, []
    if any(x.get("slug") == r["slug"] for x in recent[:7]):
        pen += 30; why.append("eaten this week")
    same = sum(1 for x in recent[:3] if x.get("region") == r["region"] and r["region"] not in ("general", "Blueprint"))
    if same:
        pen += 8 * same; why.append(f"{r['region']} was recent")
    shared = set(r.get("key_ingredients", ())) & {i for x in recent[:3] for i in x.get("key_ingredients", ())}
    if shared:
        pen += min(10, 2.5 * len(shared)); why.append("repeats " + ", ".join(sorted(shared)[:3]))
    return pen, why


SPREAD = 6   # points a pick loses for each higher pick already from its region (keeps the top list varied)


def _spread(rows: list, n: int) -> list:
    """Greedy top ``n``: each step takes the best row after SPREAD per earlier pick from the same region."""
    left, out = list(rows), []
    while left and len(out) < n:
        def adj(r):
            return r["score"] - SPREAD * sum(1 for o in out if o["region"] == r["region"])
        best = max(left, key=lambda r: (adj(r), -rows.index(r)))
        same = sum(1 for o in out if o["region"] == best["region"])
        if same:
            best = dict(best, score=round(adj(best), 1),
                        reasons=best["reasons"] + [f"spread −{SPREAD * same}: {best['region']} already above"])
        out.append(best)
        left.remove(next(r for r in left if r["slug"] == best["slug"]))
    return out


def pick(corpus: Iterable[Mapping], lazy: int, health: int, comfort: int, recent: Sequence = (),
         n: int = TOP_N, window: Optional[str] = None) -> dict:
    """Top ``n`` recipes for the sliders, each with score parts and reasons; plus what was filtered and why."""
    corpus = list(corpus)
    by_slug = {r["slug"]: r for r in corpus}
    recent = [by_slug.get(x, {"slug": x}) if isinstance(x, str) else x for x in recent]
    b = budget(lazy)
    w = max(0, min(100, int(health))) / 100
    comfort = max(0, min(100, int(comfort)))
    comfort_mode = comfort >= COMFORT_MODE
    dropped = {"over effort budget": 0, "not a comfort swap": 0}
    rows = []
    for r in corpus:
        over = [k for k in ("active_min", "effort_min", "dishes")
                if r[k] > b[k] and not (k == "effort_min" and r.get("make_ahead") and r["active_min"] <= b["active_min"])]
        if over:
            dropped["over effort budget"] += 1
            continue
        if comfort_mode and not r.get("comfort_of"):
            dropped["not a comfort swap"] += 1
            continue
        taste = _taste(r, comfort)
        pen, vwhy = _variety(r, recent)
        score = r["health_score"] * w + taste * (1 - w) - pen
        reasons = [f"fits lazy {lazy}: ~{r['active_min']} min hands-on, {r['effort_min']} min total, "
                   f"{r['dishes']} dish{'es' if r['dishes'] != 1 else ''}" + (" (make ahead)" if r.get("make_ahead") and r['effort_min'] > b['effort_min'] else "")]
        reasons.append(f"health {r['health_score']}" + (f" ({', '.join(r['health_why'][:3])})" if r['health_why'] else ""))
        if r.get("health_warn"):
            reasons.append("watch: " + ", ".join(r["health_warn"]))
        if comfort_mode:
            reasons.append(f"healthier take on {r['comfort_of']}")
        reasons.append(f"taste {round(taste)} (comfort {r['comfort_score']}, crowd rating "
                       f"{r['crowd_rating'] if r.get('crowd_rating') is not None else 'unknown'})")
        reasons.append(f"{r['region']} · {r['source']}" + (f" · variety −{round(pen)}: {'; '.join(vwhy)}" if vwhy else ""))
        rows.append({"slug": r["slug"], "name": r["name"], "region": r["region"], "score": round(score, 1),
                     "health_score": r["health_score"], "comfort_score": r["comfort_score"],
                     "active_min": r["active_min"], "dishes": r["dishes"], "url": r.get("url"),
                     "comfort_of": r.get("comfort_of"), "reasons": reasons})
    rows.sort(key=lambda x: (-x["score"], x["slug"]))
    rows = _spread(rows, n)
    note = None
    if window == "wind_down":
        note = "wind-down window: Blueprint's eating window says the last meal comes earlier; nothing suggested"
        rows = []
    return {"sliders": {"lazy": lazy, "health": health, "comfort": comfort}, "budget": b, "weight_health": w,
            "comfort_mode": comfort_mode, "dropped": dropped, "considered": len(corpus), "top": rows[:n],
            "note": note}


# ---- words-only line for limitless_propose ---------------------------------------------------------------------

def _band(v: int, words=("low", "medium", "high")) -> str:
    return words[0] if v < 45 else words[1] if v < 70 else words[2]


def _effort_word(active: int) -> str:
    return "very low effort" if active <= 15 else "low effort" if active <= 25 else \
        "medium effort" if active <= 40 else "high effort"


def meal_line(row: Optional[Mapping]) -> Optional[dict]:
    """The one meal idea in words (no digits): name, effort, health and comfort as labels, and the region."""
    if not row:
        return None
    name = re.sub(r"(?i)\d+\s*[-‑ ]?\s*(?:minutes?|mins?|hours?)\b|\b(?:minutes?|hours?)\b", "quick", row["name"])
    name = re.sub(r"\s+", " ", re.sub(r"\d+", "", name)).strip(" -–")
    labels = {"meal": name, "effort": _effort_word(row["active_min"]),
              "health": _band(row["health_score"]), "comfort": _band(row["comfort_score"]),
              "region": row["region"]}
    swap = f", a lighter take on {row['comfort_of']}" if row.get("comfort_of") else ""
    labels["line"] = (f"{name}: {labels['effort']}, health {labels['health']}, comfort {labels['comfort']}"
                      f"{swap} ({labels['region']})")
    return labels
