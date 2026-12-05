#!/usr/bin/env python3
"""Build the meal corpus from cached bluezones.com recipe pages plus Blueprint-rule dishes.

    python3 -I scripts/meal_corpus_build.py <pages_dir> <full_out.json>

<pages_dir> holds one saved HTML file per bluezones.com/recipe/<slug>/ page (fetched once, read-only).
Writes two files:
  limitless/data/meal-corpus.json   metadata only (name, url, region, source, scores, effort, key ingredients):
                                    what meal-pick and limitless_propose read. No recipe text is copied here.
  <full_out.json>                   ingredients and steps too, for seeding a local Mealie (personal use, stays local).

Regions come only from the page's own title or slug (Okinawa, Sardinia, Nicoya/Costa Rica, Ikaria, Loma Linda/
Adventist). A few region-less Blue Zones dishes are kept as "general" because they are healthier takes on comfort
food. Blueprint dishes follow Bryan Johnson's published food rules (legumes, greens, nuts, berries, extra-virgin
olive oil, no seed oils, eating window), written here in our own words; no supplements and no doses.
"""
import html as _html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from limitless.meal import score_recipe  # noqa: E402

REGION_SLUG = [("Okinawa", r"okinaw"), ("Sardinia", r"sardini"), ("Nicoya", r"nicoya|costa-ric|gallo-pinto"),
               ("Ikaria", r"ikaria"), ("Loma Linda", r"loma-linda|adventist")]

# Region named in the page body (checked by hand from the page intro) for slugs that do not name it.
REGION_BODY = {
    "cantonese-tofu-recipe-with-black-beans": "Okinawa", "cream-of-pumpkin-soup": "Okinawa",
    "kabocha-squash-soba-noodle-bowl": "Okinawa", "miso-soup-recipe-vegetables": "Okinawa",
    "simple-steamed-purple-sweet-potatoes": "Okinawa", "iced-banapple-turmeric-smoothie": "Okinawa",
    "minestrone-with-fennel-and-wild-garlic": "Sardinia", "sweet-pumpkin-fritters": "Sardinia",
    "walnut-pear-barley": "Sardinia", "5minute-tasty-squash-beans": "Nicoya", "blueberry-corn-cakes-recipe": "Nicoya",
    "creamy-squash-and-bean-soup": "Nicoya", "hearts-of-palm-ceviche": "Nicoya", "carrot-cake-overnight-oats": "Loma Linda",
    "lentil-soup-ikaria-sardinia": "Ikaria", "maple-roasted-pumpkin-with-farro": "Ikaria",
}
SKIP = {"ikarian-coffee", "ikarian-style-sourdough-bread", "nixtamal-nicoyan-corn-tortillas",
        "kale-artichoke-dip-with-greek-yogurt"}   # drinks, breads and dips are not meals
GENERAL = ["potato-leek-soup", "black-bean-soup", "kitchari-recipe", "teriyaki-tofu-don", "tofu-musubi",
           "coconut-curry-tofu", "greek-spinach-pie", "one-skillet-tuscan-beans", "chili-linguini-with-cavolo-nero",
           "tofu-shakshuka", "feel-better-noodle-soup", "broccoli-and-cashew-cream-soup"]

# Healthier take on which comfort dish (the comfort mode shows only these).
COMFORT_OF = {
    "sardinian-pasta-fagioli": "a big bowl of pasta", "adventist-gumbo": "gumbo",
    "sweet-pumpkin-fritters": "fried dough", "blueberry-corn-cakes-recipe": "pancakes",
    "okinawan-cream-of-mushroom-soup": "cream of mushroom soup", "panchitas-gallo-pinto": "rice and beans takeout",
    "potato-leek-soup": "loaded potato soup", "black-bean-soup": "chili", "kitchari-recipe": "mac and cheese night",
    "teriyaki-tofu-don": "a teriyaki bowl", "tofu-musubi": "spam musubi", "coconut-curry-tofu": "takeout curry",
    "greek-spinach-pie": "spanakopita", "chili-linguini-with-cavolo-nero": "spaghetti night",
    "tofu-shakshuka": "eggs in tomato sauce", "feel-better-noodle-soup": "chicken noodle soup",
    "carrot-cake-overnight-oats": "carrot cake", "costa-rican-casado-with-cashew-cheese": "a cheesy plate",
    "blue-zones-sardinian-spinach-with-pecorino-cheese": "creamed spinach",
    "one-skillet-tuscan-beans": "baked beans", "broccoli-and-cashew-cream-soup": "broccoli cheddar soup",
    "bp-nutty-pudding": "a dessert pudding", "bp-lentil-shepherds-pie": "shepherd's pie",
}

BLUEPRINT = [
    {"slug": "bp-super-veggie", "name": "Super Veggie bowl (Blueprint-style)",
     "ingredients": ["black lentils, cooked", "broccoli florets", "cauliflower florets", "shiitake mushrooms",
                     "garlic", "fresh ginger", "cumin", "lime", "hemp seeds", "extra-virgin olive oil"],
     "steps": ["Steam the broccoli, cauliflower and mushrooms in a steamer over a pot until just tender, "
               "about 8 minutes.", "Warm the cooked lentils with the garlic, ginger and cumin in the same pot.",
               "Combine in a bowl; finish with lime, hemp seeds and a pour of olive oil."]},
    {"slug": "bp-nutty-pudding", "name": "Nutty Pudding (Blueprint-style)",
     "ingredients": ["unsweetened macadamia or walnut milk", "ground macadamia nuts", "walnuts", "ground flaxseed",
                     "chia seeds", "blueberries", "cherries", "pomegranate seeds", "cocoa powder", "cinnamon"],
     "steps": ["Blend the nut milk, macadamias, flax, chia, cocoa and cinnamon in a blender until smooth.",
               "Pour into a bowl and top with the berries, cherries, pomegranate and walnuts."]},
    {"slug": "bp-lentil-shepherds-pie", "name": "Lentil shepherd's pie with sweet potato (Blueprint-style)",
     "ingredients": ["brown or black lentils, cooked", "carrots", "celery", "onion", "garlic", "mushrooms",
                     "tomato paste", "thyme", "sweet potatoes", "extra-virgin olive oil"],
     "steps": ["Boil the sweet potatoes in a pot until soft, about 20 minutes; mash with olive oil.",
               "Soften the onion, carrot, celery, garlic and mushrooms in a skillet with olive oil, about 10 minutes.",
               "Stir in lentils, tomato paste and thyme; spread in a baking dish and top with the mash.",
               "Bake until the top browns, about 25 minutes."]},
    {"slug": "bp-chickpea-greens-traybake", "name": "Chickpea, kale and squash tray bake (Blueprint-style)",
     "ingredients": ["chickpeas, rinsed", "kale", "butternut squash", "red onion", "garlic", "smoked paprika",
                     "extra-virgin olive oil", "lemon", "walnuts"],
     "steps": ["Toss chickpeas, squash, onion and garlic with olive oil and paprika on a sheet pan.",
               "Roast about 25 minutes, add the kale for the last 5 minutes.",
               "Finish with lemon and walnuts."]},
    {"slug": "bp-black-bean-cauli-rice", "name": "Black beans on cauliflower rice with avocado (Blueprint-style)",
     "ingredients": ["black beans, rinsed", "cauliflower rice", "avocado", "tomatoes", "red onion", "cilantro",
                     "lime", "cumin", "extra-virgin olive oil"],
     "steps": ["Warm the beans with cumin and the cauliflower rice in a pan, about 5 minutes.",
               "Top with avocado, tomato, onion, cilantro, lime and olive oil."]},
    {"slug": "bp-berry-walnut-greens", "name": "Greens, berries and walnut salad with lentils (Blueprint-style)",
     "ingredients": ["arugula", "spinach", "cooked lentils", "blueberries", "walnuts", "pumpkin seeds",
                     "extra-virgin olive oil", "lemon"],
     "steps": ["Toss everything in a bowl with olive oil and lemon."]},
]


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse(page: str) -> dict:
    h1 = re.search(r'<h1 class="recipe-title[^"]*">(.*?)</h1>', page, re.S)
    title = _text(h1.group(1)) if h1 else ""
    ing_block = re.search(r'recipe-col-ingredients">(.*?)</div></div>', page, re.S)
    dir_block = re.search(r'recipe-col-directions">(.*?)</div></div>', page, re.S)
    ings = [_text(x) for x in re.findall(r"<p[^>]*>(.*?)</p>", ing_block.group(1) if ing_block else "", re.S)]
    ings += [_text(x) for x in re.findall(r"<li[^>]*>(.*?)</li>", ing_block.group(1) if ing_block else "", re.S)]
    steps = [_text(x) for x in re.findall(r"<li[^>]*>(.*?)</li>", dir_block.group(1) if dir_block else "", re.S)]
    if not steps and dir_block:
        steps = [_text(x) for x in re.findall(r"<p[^>]*>(.*?)</p>", dir_block.group(1), re.S)]
    rating = re.search(r"average: <strong>([\d.]+)</strong>", page)
    votes = re.search(r"\(<strong>(\d+)</strong> votes", page)
    img = re.search(r'recipe-hero-image">\s*<img[^>]+src="([^"]+)"', page)
    return {"name": title, "ingredients": [i for i in ings if i and i.lower() != "ingredients"],
            "steps": [s for s in steps if s], "crowd_rating": float(rating.group(1)) if rating and votes and
            int(votes.group(1)) >= 5 else None, "image": img.group(1) if img else None}


def main(pages: Path, full_out: Path) -> None:
    rows, full = [], []
    for f in sorted(pages.glob("*.html")):
        slug = f.stem
        if slug in SKIP:
            continue
        region = next((r for r, pat in REGION_SLUG if re.search(pat, slug)), None) or REGION_BODY.get(slug)
        if region is None and slug in GENERAL:
            region = "general"
        if region is None:
            continue
        p = parse(f.read_text(errors="ignore"))
        if len(p["ingredients"]) < 2 or not p["steps"]:
            print("skip (unparsed):", slug, file=sys.stderr)
            continue
        full.append(dict(p, slug=slug, region=region, source="bluezones.com",
                         url=f"https://www.bluezones.com/recipe/{slug}/"))
    for b in BLUEPRINT:
        full.append(dict(b, region="Blueprint", source="blueprint-rules", url="https://blueprint.bryanjohnson.com/",
                         crowd_rating=None, image=None))
    for r in full:
        s = score_recipe(r["name"], r["ingredients"], r["steps"])
        r.update(s, comfort_of=COMFORT_OF.get(r["slug"]))
        rows.append({k: r[k] for k in ("slug", "name", "region", "source", "url", "crowd_rating", "comfort_of",
                                       "health_score", "comfort_score", "active_min", "effort_min", "dishes",
                                       "make_ahead", "health_why", "health_warn", "key_ingredients")})
    out = Path(__file__).resolve().parents[1] / "limitless" / "data" / "meal-corpus.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    full_out.write_text(json.dumps(full, indent=1, ensure_ascii=False))
    by = {}
    for r in rows:
        by[r["region"]] = by.get(r["region"], 0) + 1
    print(len(rows), "recipes;", by)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
