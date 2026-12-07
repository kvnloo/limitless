# Meal intake: one path into one diary

Kevin's questions: if a YouTube video is sent to the meal app, does it land in the tracker? Can food be entered from the assistant or the app and still end up in the right place? Is the app integrated with Open Wearables, and what about the other apps in the Limitless plugin ecosystem?

## TLDR

- **The diary of record is the ONT app's own diary** (the OpenNutriTracker fork on the phone). Everything that is a meal ends up there, after one tap by Kevin. Nothing is ever logged without that tap.
- **Every entry point writes the same small draft file** into the app's inbox folder. Same file, same checks, same dedupe, so the same meal sent twice is one draft.
- **A shared YouTube link is not a meal.** It becomes a recipe card in the app's recipe library. It reaches the diary only through "I ate this", which makes a draft that Kevin confirms.
- **Open Wearables** gets confirmed meals through the app's SDK sync (the route Open Wearables already has for phone health data). Limitless only **reads** them back, behind the existing off-by-default setting. This is the path the rule asks for, with one honest gap: see "Store".

## The contract (draft v2)

One JSON file per draft, named `<id>.json`, at most 8 KiB, in `<phone files>/meal-inbox/`:

| field | meaning |
| --- | --- |
| `v` | `2`. Version 1 files (z0live's first release) still read: they just lack the optional fields. |
| `id` | `YYYYMMDDTHHMMSS-xxxx`, matches `^[A-Za-z0-9._-]{1,64}$`, equals the file name |
| `source` | who sent it first: `app`, `hermes`, `z0live`, `z0code`, `share` |
| `sources` | every source that sent this same meal (filled when drafts merge) |
| `kind` | `meal`, or `recipe_link` (a link an assistant wants the library to read; never a diary row) |
| `text` | the words, at most 2000 characters. The app parses them on the phone. |
| `meal` | optional: breakfast, lunch, dinner, snack |
| `key` | dedupe key: lower-cased words, stop words dropped, numbers as digits, plural `s` dropped, sorted. Python and Dart compute it the same way and are tested against the same vectors (`tests/fixtures/meal/intake_keys.json`). |
| `photo` | optional reference to a photo on the phone, never the picture itself |
| `kcal_lo`, `kcal_hi` | optional range, both or neither, low at most high. Assistants send none: the app estimates. |
| `url` | optional http(s) link (recipe_link and "I ate this") |
| `created`, `status` | ISO time; `draft`. A file with any other status is ignored, so a `confirmed` file can never show as pending. |

The `confirmed` state exists as a **location**: confirming moves the file to `done/` and writes the diary row in the same tap. It is never a status inside an inbox file.

## Entry points

| entry point | how it writes the draft |
| --- | --- |
| App, typed or spoken | the existing text log screen; typing a meal that matches a waiting draft retires that draft |
| App, "I ate this" on a recipe card | `DraftInbox.add`, source `share`, then the confirm screen |
| Android share sheet (YouTube) | a `text/plain` share opens the app; the link becomes a recipe card (not a draft) |
| Hermes | tool `limitless_meal_draft` (`text`, optional `meal`, `action`): stages a v2 draft, pushes it over the pinned `phone-adb` wrapper if one is configured, else leaves it staged |
| z0live voice | existing `z0live_meal` (v1 file; same inbox, same dedupe) |
| z0code | same two routes: call `limitless_meal_draft`, or write the file with `source: "z0code"` |

No new service and no listener anywhere. The phone's inbox is a folder, the transport is the adb access the Studio already has, and a draft staged while the phone is off waits in the outbox.

## Dedupe: the same meal from two places

"two eggs, toast with butter" said to Hermes and "toast with butter and two eggs" typed in the app have the same key. Inside 12 hours they are one draft showing both sources. If Kevin types it in the app and logs it, any waiting draft of that meal is retired (moved to `done/`) in the same tap, so there is never a second row to confirm. Different meals, or the same words a day apart, stay separate.

## YouTube links: recipe library first

1. Share sheet sends the link to the app. Anything that is not a single YouTube video link is refused with one line and nothing is added.
2. The app reads the public watch page (title, channel, description, captions when the page has them). It is one GET of the shared link; no account, no key, no yt-dlp.
3. A **local model** reads those words and returns ingredients, steps, effort and 0-to-1 health, taste and comfort judgements of the food. Default seat: the Gemma 4 E4B model on the Studio over MLX that already serves food photos, reached only through the existing local-address check (this device, LAN, tailnet). No hosted model, no Codex.
4. If the model is off or unreachable, the card still saves with the title and a line saying no ingredients were read. Ingredients are never filled from guesswork, and a reply with no ingredients gets no scores.
5. A scored card is ranked against the bundled picker corpus with Kevin's current sliders ("would rank 3 of 26"). That is the "score it with the meal picker" step.
6. The library keeps the cards in one JSON file. Counts of ingredients and channels over the cards (`TasteProfile`) are the taste input from videos. Feeding that into the picker's ranking is the next step and is not done here.
7. "I ate this" makes a draft from the title and ingredients (no kcal), opens the confirm screen, and only Kevin's tap logs it.

## Store: why the app's diary, and how Open Wearables sees it

Limitless's rule is "health data lives in Open Wearables, not in a second store". Checked against the Open Wearables API (its `openapi.json`):

- It has a `Meal` record (id, timestamp, source, meal type, name, calories, macros, nutrients) with **list and delete** routes. It has **no create-meal route**. Meals get in through provider imports and the mobile SDK sync (`POST /api/v1/sdk/users/{user_id}/sync`), which takes HealthKit and Health Connect style records including dietary energy and protein.
- Open Wearables is also not a place a phone app can draft into: a draft is not health data until Kevin confirms it.

So the decision is **app diary as the confirm point, Open Wearables as the shared record after confirm**:

1. Drafts live only in the phone's inbox. They are T0 raw intake and never leave the phone except the transport above.
2. Confirm writes the diary row on the phone.
3. Confirmed meals reach Open Wearables by the SDK sync route. **That sync is not built in this change.** It needs the app to hold an Open Wearables SDK token, which is Kevin's call (new credential, new outbound path), so it is listed as the next step, not wired.
4. Limitless reads meals back from Open Wearables (below). Until the sync exists the read returns nothing, and says so ("unknown", never zero).

This keeps one diary (the app's) and never a second health store of our own; the app diary is where the tap happens, and Open Wearables remains the one place other apps read.

## Open Wearables read (limitless)

`limitless/open_wearables_meals.py`, `fetch_meals(...)`: `GET /api/v1/users/{user_id}/events/meals` with the same key header, the same paging and the same off-by-default config as sleep (`open_wearables_export`: off, dry_run or write; `open_wearables_url`; `open_wearables_user`; key from the `LIMITLESS_OW_KEY` environment variable).

- Read-only. Returns per day: meal count, kcal if every meal had one, and `unknown_meals` for meals with no energy.
- A meal with no kcal is unknown, never zero. Meal names never leave the module. Demo-source meals are counted apart.
- It does not write anything to Open Wearables and does not touch the diary.

## Ecosystem inventory: what each should read from or write to the meal store

Only the first four rows are wired. The rest are notes for later; nothing else was changed.

| app or tool | meal-store role | status |
| --- | --- | --- |
| ONT meal app | owns the diary and the confirm tap; writes confirmed meals (sync to OW pending) | wired (inbox, recipe library) |
| `limitless_meal_draft` (plugin tool) | write drafts | wired |
| `limitless_meal` and `bin/meal-pick` | read the single canonical 25-recipe corpus (`limitless/meal_recipes.json`); the app's recipe library is where shared recipes land | wired |
| `open_wearables_meals` | read confirmed meals' energy per day | wired, off by default |
| `limitless_sleep`, `limitless_sleep_debt`, `limitless-sleep-ingest`, `limitless-ow-export` | sleep from OW today; energy-in would sit beside it in the same export | not wired |
| `limitless_state`, `limitless_phase`, `limitless_window`, brief, `limitless_catchup` | could add one plain line ("meals logged: unknown") from the daily summary | not wired |
| `limitless_scorecard`, `limitless_flow_*`, `limitless_blocks` | no meal input needed | none |
| `limitless_habit*`, `limitless_experiment`, `limitless_loop` | a meal habit (for example "eat protein at breakfast") would read confirmed meals as its outcome | not wired |
| `limitless_body`, `limitless_rides` | read-only context for energy balance; no meal writes | not wired |
| `limitless_capture`, `limitless_ideas` | an idea that is a recipe could be pointed at the library; no automatic route | not wired |
| `limitless_feynman`, `limitless_anki`, `skills/learn` | no meal role | none |
| `limitless_quiet`, delivery gate, `limitless_schedule` | any future meal nudge goes through the plugin's own send gate and event cues, never its own timer | rule |
| `skills/coach`, `skills/chief` | coach: offer `limitless_meal_draft` when Kevin says what he ate; chief: no change | coach wired |
| `apps/form` | no meal role | none |

## What is not claimed

- No photo of the phone screen was taken for the recipe card unless the pull request says so. The card is shown by widget tests and a build.
- The kcal range in a draft is optional and assistants send none. The app's own estimate sets the range Kevin sees at the confirm step.
- The SDK sync to Open Wearables is not built.
