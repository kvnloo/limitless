# Optimization iceberg

`limitless_priorities` names the first outcome below target or missing comparable data. A kept habit does not clear a layer. The skill tree still shows habit history separately.

| Default order | Outcome | Starting comparison |
| --- | --- | --- |
| Sleep | Wearable duration, regularity, and drift | [AASM and SRS adult consensus](https://pubmed.ncbi.nlm.nih.gov/26039963): at least seven hours; use the existing Limitless regularity rule for timing, not an ideal bedtime |
| Light | Eye-level daytime melanopic EDI | [Brown et al.](https://doi.org/10.1371/journal.pbio.3001571): at least 250 melanopic lux for indoor daytime light |
| Movement | Weekly moderate-equivalent aerobic activity; REHIT ride context | [WHO physical activity guidance](https://www.who.int/news-room/fact-sheets/detail/physical-activity): at least 150 minutes moderate or 75 vigorous, or a combination |
| Nutrition and body composition | Produce intake and smartscale trend context | [WHO healthy diet guidance](https://www.who.int/news-room/fact-sheets/detail/healthy-diet): at least 400 grams of fruit and vegetables daily. Scale trends are not nutrition intake or a universal body-fat target. |
| Recovery | Same-protocol wearable HRV | No portable threshold across devices or people. Compare with the person's own baseline or a personal target. |
| Learning and focus | Focus minutes | Personal baseline or goal. No population cutoff. |
| Enhancement | A defined, higher-is-better outcome for an optional experiment | Personal baseline or goal. No population cutoff and no dosing advice. |

Use the latest seven completed days, compared with the previous four weeks. Most comparisons need four observations of one tier. Total activity needs seven complete days. A baseline needs ten observations of the same tier. The personal median, less a tolerance, can raise a population floor. The weight grows with the number of baseline observations and never lowers that floor. For sleep, most recorded nights below the duration target are enough to flag a gap. A phone estimate can flag a possible gap but cannot clear sleep. Timing uses the existing event history and is reported in words.

## Profile state and data contract

Each profile points `LIMITLESS_STATE` at its own state directory. In that directory, `profile.json` stores a `goals` array using `longevity`, `performance-fitness`, `body-composition`, or `focus-learning`. Multiple goals add weight, and ties retain the default order. Sleep always stays first. Enhancement stays last. Optional `priority_targets` accepts personal minima keyed by `hrv_ms`, `focus_minutes`, or `experiment_outcome`.

The normal sleep, ride, and body readers use their configured files. For the remaining comparisons, trusted local adapters supply `priority-outcomes.jsonl`, a derived view with one `day`, `metric`, `value`, and `evidence_tier` per observation. Supported metrics are `daylight_melanopic_edi`, `active_minutes` (daily moderate-equivalent minutes with explicit zero only when coverage is complete), `produce_g`, `hrv_ms` (same device and protocol), `focus_minutes`, and `experiment_outcome` (one defined metric with a stable scale). Produce can also come from the `nutrition` category: config `nutrition_file` (JSONL of `day`, `produce_g`, `source`, written from NutriTrace through Health Connect and Open Wearables, no second copy). Those rows count as tier `imported` (after measured, before derived) and the nutrition verdict carries `modality: imported`. A day with no `produce_g` is unknown, never zero; grams stay T0 and never reach a prompt. A reader does not generate these rows or classify an absent feed as healthy. Measured takes precedence over derived, proxy, and self-report when a tier has enough observations. With no comparable observations, the verdict is unknown.

The tool returns `.value.{goals,order,verdicts,bottleneck,line}`. `bottleneck` is either null or a verdict with `id`, `name`, `status`, `evidence_tier`, `why`, and `prior`. Status is `below-target`, `unknown`, or `at-target`. `prior` is a source name or null. `context` may describe recent rides or scale trend. No readings, dates, targets, capture texts, or timestamps are in the result. The state card, weekly review, and skill tree show the same `line` when there is a profile file, a configured sleep source, or a priority outcome view. The proposal gate and tool also work before any source is configured.

## Proposal and compensation

Asleep, quiet, and focus holds still win. An operational ask does not count as an optimization. After those checks, `limitless_propose` holds higher-layer offers and gives the bottleneck line. It does not start or schedule an action. A skipped day does not count against an outcome.

A proposal can include one `compensation` note per profile, bottleneck, and calendar week. The note uses explicit `caffeine`, `no_caffeine`, `supplement_idea`, and `wind_down` events, or unambiguous captures such as `I had coffee`, `no caffeine`, and `supplement idea: ...`. A comparison needs at least two observed short-night wake days and two observed other wake days, each with an explicit caffeine or no-caffeine observation. The tool never counts an unlogged day as caffeine-free. A single recent observation can produce a single-event note, never a pattern or a claim of cause. Wind-down uses a recorded event, not a clock-time cutoff. An empty local receipt prevents repeating the note. Priority reads, cards, and reviews do not claim receipts.
