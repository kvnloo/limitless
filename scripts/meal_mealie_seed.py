#!/usr/bin/env python3
"""Seed a Mealie server with the meal corpus (idempotent: an existing slug is updated, not duplicated).

    MEALIE_TOKEN=... python3 -I scripts/meal_mealie_seed.py <mealie_url> <full.json>

<full.json> is meal_corpus_build.py's second output (ingredients and steps). Each recipe gets:
  tags     region:<r>, source:<s>, effort_min:<n>, active_min:<n>, dishes:<n>, health_score:<n>, comfort_score:<n>
           (plus comfort_swap when it is a healthier take on a comfort dish)
  extras   the same numbers, and meal_engine = the corpus row as JSON (what `meal-pick --mealie` reads back)
  orgURL   the source page
Local Mealie only; personal use. Prints counts, never the token.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ROW_KEYS = ("slug", "name", "region", "source", "url", "crowd_rating", "comfort_of", "health_score", "comfort_score",
            "active_min", "effort_min", "dishes", "make_ahead", "health_why", "health_warn", "key_ingredients")
NUMS = ("effort_min", "active_min", "dishes", "health_score", "comfort_score")


class Api:
    def __init__(self, url, token):
        self.url, self.h = url.rstrip("/"), {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def __call__(self, method, path, body=None):
        req = urllib.request.Request(self.url + path, method=method, headers=self.h,
                                     data=None if body is None else json.dumps(body).encode())
        try:
            raw = urllib.request.urlopen(req, timeout=30).read()
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path} -> {e.code} {e.read()[:300]!r}")
        return json.loads(raw) if raw else None


def main(url, full_path):
    api = Api(url, os.environ["MEALIE_TOKEN"])
    tags = {t["name"]: t for t in api("GET", "/api/organizers/tags?perPage=-1")["items"]}

    def tag(name):
        if name not in tags:
            tags[name] = api("POST", "/api/organizers/tags", {"name": name})
        t = tags[name]
        return {"id": t["id"], "name": t["name"], "slug": t["slug"], "groupId": t.get("groupId")}

    # Mealie derives its own slug from the name; ours (the source slug) rides in extras.meal_engine.
    existing = {r["name"]: r["slug"] for r in api("GET", "/api/recipes?perPage=-1")["items"]}
    made = updated = 0
    for r in json.loads(Path(full_path).read_text()):
        slug = existing.get(r["name"])
        if slug is None:
            slug = api("POST", "/api/recipes", {"name": r["name"]})
            made += 1
        else:
            updated += 1
        cur = api("GET", f"/api/recipes/{slug}")
        names = [f"region:{r['region']}", f"source:{r['source']}"] + [f"{k}:{r[k]}" for k in NUMS]
        if r.get("comfort_of"):
            names.append("comfort_swap")
        row = {k: r.get(k) for k in ROW_KEYS}
        cur.update({
            "name": r["name"], "orgURL": r["url"],
            "description": f"{r['region']} · {r['source']}" + (f" · lighter take on {r['comfort_of']}" if r.get("comfort_of") else ""),
            "recipeIngredient": [{"note": i, "display": i, "disableAmount": True, "quantity": 0} for i in r["ingredients"]],
            "recipeInstructions": [{"text": s, "title": "", "ingredientReferences": []} for s in r["steps"]],
            "tags": [tag(n) for n in names],
            "extras": dict({k: str(r[k]) for k in NUMS}, region=r["region"], source=r["source"],
                           meal_engine=json.dumps(row, ensure_ascii=False)),
            "totalTime": f"{r['effort_min']} minutes (estimated)", "prepTime": f"{r['active_min']} minutes hands-on (estimated)",
        })
        api("PUT", f"/api/recipes/{slug}", cur)
    print(f"created {made}, updated {updated}, tags {len(tags)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
