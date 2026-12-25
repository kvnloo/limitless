# limitless_meal: one meal that fits how lazy you feel and how healthy you want to eat

TLDR: one meal at a meal event (waking, the end of a focus block), picked from your recipe pool with two sliders.
Comfort is budgeted, not banned. Food only: never a supplement, medicine or amount to take.

## The four numbers (each 0..1, per recipe)

| | What | Source | Modality |
|---|---|---|---|
| H | health | Blueprint + Blue Zones food rules over the ingredients: beans, greens, nuts and seeds, whole grain, olive oil, fruit, tubers and squash, other vegetables, plant share, minus processing and added sugar (over the Blue Zones daily 28 g line when nutrition is known) | proxy, never measured |
| T | taste | your own taps only: Ate it, Swapped, Skipped (0.5 before any tap); a YouTube cooking taste profile comes later | self_report |
| C | comfort | the recipe's own value (Mealie extra `limitless_comfort`) or comfort words in its name and tags | proxy |
| E | effort | the recipe's own value (Mealie extra `limitless_effort`) or total time (`totalTime`, else prep + cook; Mealie has no active-time field, so set `limitless_effort` on a long hands-off bake), steps and ingredients | proxy |

## Sliders and rules

    score = h*H + (1-h)*(0.5*T + 0.5*C) + 0.3*T - 0.9*L*E

- `lazy` L: 0 up for cooking .. 1 very lazy. Recipes with E above `1 - L + 0.05` are out.
- `health` h: 0 comfort first .. 1 health first. Taste always counts.
- Realistic floor: every pick keeps H at or above 0.35, and the seven-day mean H of what you ate (with this pick)
  stays at or above 0.75, the Blue Zones 95/5 line. Below the line only healthier picks fit.
- Variety: a meal eaten in the last two days is skipped when anything else fits.

## Actions

- `pick` (default): the meal, two alternatives, the sliders in words, the week line and one offer line ending
  `Reply: Ate it / Swapped / Skipped`.
- `tap {recipe, tap: ate|swapped|skipped, swapped_to?, confirm: true}`: records your own tap to `meal-taps.jsonl`
  (state dir, 0600). Nothing is written without `confirm: true`.
- `week`: seven picks at these sliders, no repeats, and whether the week stays on the line.

## Recipe pool (first that works)

1. Mealie: config `meal_mealie_url`, token in `$MEALIE_API_TOKEN` or the file at `meal_mealie_token_file`.
   Each fetch refreshes `meal-recipes.json` in the state dir. While that cache is younger than
   `meal_cache_ttl_h` (default 6 hours) it is used with no request to Mealie; a fetch is one request per recipe.
2. That cache when stale and Mealie is down (age in `age_h`, a note says why).
3. Config `meal_recipes_file`: a JSON list of recipes.
4. The canonical 25-recipe corpus `limitless/meal_recipes.json` (shared with `bin/meal-pick` and OpenNutriTracker): Blueprint, Blue Zones by region, plant comfort swaps. Overnight `make_ahead` recipes stay tappable and are excluded from eat-now picks.

Scores and minutes appear only under the raw opt-in; otherwise words (very healthy, healthy, fair, comfort pick;
no cooking, quick, some cooking, a project).

## Not here

No clock reminders: the offer is the agent's, at a meal event, through the plugin's send gate. Food logs (what you
ate, grams of produce) belong to the `nutrition` category of the health store, not to this tool.
