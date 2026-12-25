# The evidence ladder: how strong a claim is, in one word

The person's rule for how much to trust a claim ("this habit helps my sleep") is an order of evidential
strength, weakest first:

measured > derived > association > preregistered > repeated > replicated

The evidence envelope (`limitless/envelope.py`) already says how a VALUE was obtained (its modality, its age
and an evidence tier of direct, indirect, stale or none). It says nothing about how strong a CLAIM is. The
ladder (`limitless/strength.py`) is that second word. It wraps what the experiment pieces already record
(`limitless/prediction.py` locks and receipts, the stop rule's loop rows, all in `predictions.jsonl`) and
rebuilds none of it. The envelope's four fields never change: the ladder is an extra key beside them.

## The rungs

`strength.LADDER = ("measured", "derived", "association", "preregistered", "repeated", "replicated")`.
`strength.strength_of(claim)` returns `{rung, words, why}` for a small claim dict, with `words` starting
with the rung name (for example "preregistered: one locked week supported it").

| Rung | When | Claim key |
|---|---|---|
| measured | a reading as it was taken | `readings` (a whole number, one or more) |
| derived | a value worked out from readings (an average, a receipt's outcome) | `readings` and `computed: true` |
| association | the habit and the outcome were seen together on three or more logged days, with no locked prediction that held | `days` |
| preregistered | a prediction locked before the habit week, and its outcome receipt supports it | `weeks` |
| repeated | the same habit's locked prediction was supported in two or more separate weeks (distinct `week_of`) | `weeks` |
| replicated | an outside source is cited for the claim | `citation` (non-empty text) |

`weeks` is a list of `{week_of, locked, verdict, logged_days}`. The highest rung the claim reaches wins.

## What never climbs

- A receipt that contradicts or is inconclusive never climbs, and neither does a pending one (no receipt
  yet) or an unlocked week. The words still say it: "preregistered: one locked week supported it, one locked
  week did not"; with no supported week at all, "no rung yet: two locked weeks did not bear it out".
- Fewer than three logged days never climb: not to association, and not as a supported week (the same floor
  as the receipts' own `prediction.MIN_DAYS`).
- Replicated comes only from the `citation` key, an outside source. It is never from the person's own data:
  twelve supported weeks are still "repeated". The prediction ledger never carries a citation, so a rung read
  from it never reaches replicated. A `rung` key in the claim is ignored.
- No score and no number: `words` and `why` have no digit (counts are spelled, "more than ten" above ten).
  No clock time, and habits only (the ledger already refuses anything taken).

## Read from the ledger

`strength.habit_claim(state_dir, habit)` builds the claim for one habit from `predictions.jsonl`,
read-only, and `strength.habit_strength(state_dir, habit)` is its rung:

- every first prediction row of a week is a locked week; its receipt (`prediction.receipt_for`) gives the
  verdict, `pending` when there is none yet;
- a week belongs to the habit that `habit-<week_of>.json` or `habit.json` (`prediction.week_habit`) or that
  week's loop row names, compared without case or outer spaces; with no habit name, only the given week counts;
- a logged-days receipt's outcome ("N of M logged days") gives its logged days; a state-metric receipt was
  only judged with three logged days, so its verdict stands for them.

## On the tools

`limitless_experiment` (once anything is locked) and `limitless_loop` (once a week is decided) gain one
optional key, `strength`, beside the envelope, for the newest prediction's or the newest week's habit. The
envelope's four fields never change, `value` is as it was, and nothing is written or sent. The week review
message is unchanged for now.

## On health recipes: a status, then a rung

`limitless_health_run` (`limitless/health_shelf.py`, `limitless/recipe.py`) answers with one `status`, and the
truth label (a rung in words, capped at association for a package nobody has reviewed) comes only with an answer:

| `status` | When | Beside it |
|---|---|---|
| completed | the recipe read the nights and has a band | `result` (the band, then any caveat), `truth`, the card |
| unavailable | the package is on, but there is no answer: no grant, NOOP out of reach, an invalid package, or sleep times it cannot answer from | `reason` |
| disabled | the owner has not installed and enabled the package | `reason` |

The status says whether the recipe ran to an answer; the rung says how strong that answer is. They never overlap:
a rung is for a claim, so without an answer there is no rung and no card. This is the envelope's own rule (no value,
then a `reason`) with a word in front. A missing grant is unavailable, not disabled, because NOOP answers the same
way whether it was never given, revoked or expired.

Sleep times that contradict themselves (overlapping or disordered nights, a length that does not match the clock
times, unusable rows, the wrong days, every night identical) are unavailable. Sleep times that are whole but doubtful
are completed with a caveat: "some nights missing", "two sleeps on one day", "some times repeat exactly", "one jump, as
after travel or a clock change", "one night decides it". NOOP sends every sleep of three hours or more; two on one date
count as one night when the time between them is shorter than both, else the longer one is the night.

`python3 -I tests/recipe_faults.py` breaks synthetic nights one way at a time and prints what the recipe did. NOOP sends
clock times without a UTC offset, so some time zone shifts cannot be told from a change of habit;
`tests/test_recipe_faults.py` lists which of its faults can still pass without a word. Bed and wake times that are
wrong but plausible (a wake the strap missed, another person's nights) cannot be told either.

## Example

Real output of `python3 -I scripts/evidence_ladder_example.py` (synthetic claims and a temporary synthetic
state dir; nothing real is read, nothing is sent):

```text
strength_of, one synthetic claim per rung:
  one reading                    -> measured: read directly
  a weekly average               -> derived: computed from readings
  seen together on logged days   -> association: seen together across days, no locked prediction yet
  one locked week supported      -> preregistered: one locked week supported it
  two locked weeks supported     -> repeated: two locked weeks supported it
  contradicted twice             -> no rung yet: two locked weeks did not bear it out
  an outside source              -> replicated: an outside source is cited for it

the ledger, one habit, a locked prediction per week:
  week 1: receipt supports     -> preregistered: one locked week supported it
  week 2: receipt contradicts  -> preregistered: one locked week supported it, one locked week did not
  week 3: receipt supports     -> repeated: two locked weeks supported it, one locked week did not

limitless_experiment strength: {"rung": "repeated", "words": "repeated: two locked weeks supported it, one locked week did not", "why": "the same habit's locked prediction was supported in separate weeks"}
limitless_loop strength:       {"rung": "repeated", "words": "repeated: two locked weeks supported it, one locked week did not", "why": "the same habit's locked prediction was supported in separate weeks"}
limitless_loop envelope keys:  ['age_h', 'evidence_tier', 'modality', 'value']
```
