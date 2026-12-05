# Meal engine v0: three sliders over a Blueprint + Blue Zones corpus

One question: *what should I eat now, given how lazy I feel, how much health matters right now, and whether I
want comfort food?* The answer is a ranked list with reasons. It's deterministic: there's no LLM, and nothing is logged or sent.

```
bin/meal-pick --lazy L --health H --comfort C [--recent slug,slug] [--from-limitless] [--mealie URL] [--json]
```

| slider | 0 | 100 | what it does |
|---|---|---|---|
| `--lazy` | an hour hands-on, five dishes | ten minutes hands-on, one dish | **hard filter**: a recipe over the hands-on, total-time or dishes budget is dropped. A make-ahead (overnight) recipe passes the total budget when its hands-on time fits |
| `--health` | taste only | health only | rank = health_score × w + taste × (1 − w), w = health / 100 |
| `--comfort` | goal mode: taste is the site's crowd rating | taste is the comfort score | from 60 up (**comfort mode**) only healthier takes on comfort dishes are shown, each naming the dish it stands in for |

Variety: a recipe eaten in `--recent` loses points, and so do the same region or shared key ingredients from
the last three meals. The top five are then spread across regions, so you see more than one region instead of five
from the same place. With `--from-limitless` and no `--lazy`, the laziness default comes from limitless labels:
a trough window, some or a lot of sleep debt, or a nap day push it lazier, while a peak window pushes it the other way. An unknown label changes nothing. In the wind-down window nothing is suggested (Blueprint's eating window).

## Corpus

`limitless/data/meal-corpus.json` contains **metadata only**: name, URL, region, source, scores, effort and key
ingredients. Recipe text stays in the local Mealie.

| source | how | count |
|---|---|---|
| bluezones.com | every `/recipe/<slug>/` from the site's recipe sitemap, cached once. The region comes only from the page's own slug, title or intro (Okinawa, Sardinia, Nicoya, Ikaria, Loma Linda). Some region-less dishes are kept as `general` because they are healthier takes on comfort food | 45 |
| blueprint-rules | six dishes written in our own words from Bryan Johnson's published **food** rules: legumes, crucifers, nuts and berries, extra-virgin olive oil, no seed oils. Includes Super Veggie and Nutty Pudding. **No supplements, no doses** | 6 |

Rebuild: `python3 -I scripts/meal_corpus_build.py <pages_dir> <full.json>`.
Seed Mealie: `MEALIE_TOKEN=… python3 -I scripts/meal_mealie_seed.py http://127.0.0.1:9925 <full.json>`. The seed is idempotent and matches recipes by name. Each recipe gets the tags `region:`, `source:`, `effort_min:`, `active_min:`, `dishes:`,
`health_score:`, `comfort_score:`, plus `comfort_swap` when it's a lighter take on a comfort dish. It also gets the same
values in `extras`, with `extras.meal_engine` holding the corpus row that `meal-pick --mealie` reads back.

## Scores (fixed rules in `meal.score_recipe`; proxy, not lab values)

- **Health** starts at 45. Points are added for legumes, greens and crucifers, the count of vegetables and fruit, whole grain, nuts and seeds, olive oil, and herbs and spices. Points are taken off for dairy fat, added sugar, seed oil (with a note to swap in olive oil), refined starch, and frying.
- **Comfort** goes up for pasta, noodles, fritters, cakes, potatoes, gumbo, pie and curry, for a warm bowl (soup or stew), for sweet flavours, for cheese, and for rice and beans together. It goes down for a cold salad or smoothie.
- **Effort** is estimated from the recipe text. Hands-on time comes from the number of ingredients and steps. Total time adds the minutes and hours written in the steps, and an overnight soak counts as make-ahead. The dishes count is the cookware the steps name. These are estimates, labelled "(estimated)" in Mealie.

## In limitless_propose

The engine is off by default. When config `meal_engine: true` is set, `propose_state` adds the `meal` label and the rule table
gains a last rule, `meal-idea`. That rule only fires when nothing above it fits, and the priority bottleneck holds it like any
other rule (it maps to the `nutrition` layer). The tool adds a words-only line, such as
`Panchita's Gallo Pinto: very low effort, health high, comfort low, a lighter take on rice and beans takeout (Nicoya)`,
with no digits and no clock words. Raw intake is never read, so nothing reaches a prompt.

## Not here

Some things are left out on purpose:
- Logging what was eaten.
- A tracker: SparkyFitness waits for Kevin, because its licence is non-commercial.
- YouTube taste profiles: these are a separate card.
- Supplement or dose advice: never.
