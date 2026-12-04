# Meal picker v0

From the checkout, with Python 3.9+ and no extra packages:

```sh
PATH="$PWD/bin:$PATH"
meal-pick --lazy .98 --health .65 --comfort .15
meal-pick --lazy .15 --health .95 --comfort .05 --recent super-veggie
meal-pick --lazy .30 --health .25 --comfort .95
meal-pick --show white-bean-cashew-pasta
```

The local recipe JSON contains Blueprint and Blue Zones-inspired adaptations with a public inspiration link on each entry. Region tags are inspiration, not claims of authenticity. The dishes are plant-based, use extra-virgin olive oil where cooking oil is needed, and contain no supplements. Check labels for packaged ingredients with added oil. Prep estimates assume cooked or canned ingredients where specified and do not measure your cooking time. `--make-ahead` explicitly admits overnight recipes; these do not appear in suggestions for eating now.

- **Lazy** sets a hard elapsed effort budget (from 60 minutes at zero to 8 at one). Omit it to use the Limitless decision-window and sleep labels: trough or short sleep selects `.85`; otherwise `.50`. Stale signals are unknown, never evidence of short sleep. An explicit slider overrides the state default.
- **Health** weights the hand-scored food pattern (legumes, produce, nuts and whole grains) against expected taste. This is a recipe heuristic, not a nutrition measurement, health outcome, or score about the person.
- **Comfort** blends expected taste with comfort (warmth, texture, familiarity); at `.70` or above it admits only recipes with an explicit comfort swap and a food-pattern score of at least `.65`.

The ranking is `health × health_score + (1 − health) × ((1 − comfort) × taste_score + comfort × comfort_score) − recurrence_penalty`. A supplied recent recipe penalizes its region by `.035` and each shared key ingredient by `.018`, capped separately at `.12` and `.14`. Ties favor lower effort, then lexical recipe ID. If fewer than five eligible meals fit, the budget is not relaxed. Taste scores are seeded estimates, not YouTube-derived. Repeat `--recent RECIPE_ID` to supply recent meals without logging anything. The JSON can be used as input to a future [Mealie](https://mealie.io/documentation/getting-started/features/) import; it is not a Mealie-native export and this release makes no Mealie API calls.

## Limitless opt-in

A caller may use `limitless_propose` with `{"meal_requested": true, "dry_run": true}` after the person asks for a meal. Only a known awake decision window between focus blocks (not wind-down), no quiet hold, and the existing focus, waiting-ask and priority gates can admit it. The rule returns one `value.meal` line and an explanation from labels, without exposing the recipe's scores, sleep values, or any timestamps. No push, meal plan, intake log, or health-data write occurs. Existing callers get the old behavior. Run the actual tool handler on hermetic test inputs with:

```sh
PYTHONPATH=tests MEAL_DRY_PROOF=1 python3 -B -m unittest test_propose_tool.Meal -v
```
