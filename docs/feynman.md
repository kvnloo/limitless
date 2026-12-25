# Feynman prompts: one intuition prompt at each cue

The ask: keep pushing toward Feynman-style command of what you learn, so conclusions come from understanding
rather than recall. The push is one short prompt, answerable in under two minutes by voice or text, that rides
three messages the plugin already sends. It is a suggestion: never a quiz, never a streak. The cue lines have no
push of their own. The pushed coach below does push, and only it does.

The moves come from Colin Galen's videos on intuition (youtube.com/@colingalen: "Unlocking Your Intuition",
"Focusing Your Unconscious Mind", "The Black Box Method") and the Feynman technique:

- guess the big idea before reading, then check it;
- ask how you could have come up with it yourself;
- explain it simply, find the gap, relearn the gap;
- change one part and check whether it still holds;
- re-solve it later from memory;
- reflect on what the day taught you and how you would invent it next time.

## The cues

`limitless/feynman.py`. `for_event(cue, event_at, state_dir, env)` is the one line for a cue, or "". The move
and the topic are picked by the event's day, so the same event always gets the same line.

| Cue | Rides | Moves | Guards |
| --- | --- | --- | --- |
| `WAKE` | the wake brief (`bin/limitless-brief`, `brief_post.finalize(feynman=)`) | guess before reading, how could you have come up with it; a due gap's relearn prompt wins | keyed on the wake event; the brief's own send gate |
| `TROUGH` | the state card's explain-back offer, on the line before it (`card.explain_offer`) | explain simply, change one part, what does it remind you of | the explain-back offer's: something landed, a trough job would deliver now (never a peak, asleep, an unknown window, a focus block or focused mode), once per wake day |
| `BEDTIME` | the MIQ wind-down push (`jobs_runner.body(feynman_line=)`) | re-solve from memory, reflect after | the MIQ's event and send gate; the line goes through `_gated("miq:feynman")` |

No cue has a clock time. A cue with no event (no wake seen, an unknown wind-down) gets no line.

## Topics

The topics are the person's own, from local config, never code:

    "feynman_topics": ["a topic", "another topic"]

A topic with a digit is skipped, so every line stays digit-free. With no topic set the feature is off and every
cue carries nothing, like `palace_link`. `"feynman": false` turns it off and keeps the topics.

## Answers and gaps

The agent saves an answer with `limitless_capture` and `kind: "feynman"` (`feynman.reply`), the same way as an
explain-back answer: `Later` or a bare `Voice` tap records nothing (skipped is unlogged); any other text is one
`captures.jsonl` row, verbatim, so it lands in the idea ledger when one is set (`docs/idea-ledger.md`). Its
"I could not explain X" phrases are kept as `unknowns`.

Those gaps, and explain-back's, come back as the wake cue's relearn prompt about one, three and seven days after
they were named (each window a day wide, centred on its day, so an afternoon gap is due at the next morning's
wake). After eight days a gap closes. The plugin never grades an answer and never asks a follow-up of its own.

## Reading it back

Tool `limitless_feynman`, read-only: `{value: {on, topics, prompts_this_week, open_gaps, coach_today}, modality:
"self_report", age_h, evidence_tier}`. `prompts_this_week` rebuilds the wake prompt for each wake event in the
last seven days; `open_gaps` is a word (none, one, two, a few, several). The T1 label is digit-free, for example
"Feynman: one prompt this week, one open gap." A relearn prompt and the gaps' words are the person's own text:
they appear only under the raw opt-in (`LIMITLESS_RAW_IN_PROMPT=1`).

## The pushed coach

Kevin overrode "no push of its own" on 2026-12-05:

> pls make sure that the limitless plugin is constantly pushing me to be like Feynman / i want to have intuitive
> command over facts that allow me to arrive magically at conclusions

`limitless/feynman_coach.py` + `bin/limitless-feynman [--send]`. Run it every few minutes from a cron job or
timer. Each pass pushes at most one prompt. Every prompt is one line plus `Reply: Voice / Later`, so one reply
answers it. There are at most four a wake day:

| Loop | When | Line |
| --- | --- | --- |
| pretest | the first span after the wake | Before you look it up: how do you think *topic* works? |
| explain-back | a focus block ended or a capture landed since the last prompt (one per block), or a long span with no prompt while the person is writing | Explain what you just worked on like to a twelve-year-old. Where did you get stuck? |
| re-derive | a gap the person named is due: one, three and seven days later, while they are writing | Re-derive this without notes: *gap* What breaks if one part of it changes? |
| night replay | a wind-down event (or Glide's), or a long day awake | Replay today: one idea you could re-derive from scratch, one you couldn't. |

- **Gaps.** A gap is the person's own phrase, verbatim to the end of the sentence: "I could not explain X", "I
  couldn't re-derive X", "stuck on X". It is read from Feynman and explain-back answers. Each gap is pushed once
  at the largest stage that has passed, and a missed stage folds forward.
- **Cap.** At most four a wake day across all loops. The last slot is kept for the night replay. In the send
  gate, class `coach` has its own lane (`send_gate.COACH_CAP`), so it never takes a decision ask's slot.
- **Gating.** Nothing goes out while asleep, in a focus block, in a Glide focus block or in focused mode.
  Daytime prompts are at least `SETTLE_S` apart. The send gate's quiet and Sleep mode holds apply on top.
- **Days.** A day keys on the wake event: `jobs.wake_times`, or the person's first message after a quiet gap.
  Nothing reads a clock time.
- **Topics.** The pretest uses one `feynman_topics` entry per wake day, in turn. The coach has the same on/off
  rule as the cue lines: it is off when no topic is set or when `"feynman": false`.
- **The mark.** `feynman-coach.json` (0600) records only delivered prompts. A held or capped try is retried
  later and never logged as skipped.
- **Read back.** `limitless_feynman` returns `coach_today` in words, for example "pretest and explain-back
  pushed today".

## Never

No scoring, streaks or XP; a skipped prompt is unlogged; no push from the cue lines (only the pushed coach, at
most four a wake day); no clock time; never grades an answer; no answer or gap text outside the raw opt-in.

## Example

`python3 -I scripts/feynman_example.py` (the repo's synthetic fixture state in a temporary dir, synthetic topics,
one synthetic work item, a fixed clock and trough bands). Its real output:

```text
# wake brief (bin/limitless-brief): its last lines
Good morning. (synthetic brief body)
Feynman: before you read about synthetic topic alpha today, guess the big idea in one line, then check it.
# state card, first trough turn after work landed: its last two lines
Feynman: what earlier idea does synthetic topic alpha remind you of, and does that idea work here too?
Explain back: say what landed in one breath. Reply: Voice / Later
# state card in a peak: no Feynman line
False
# MIQ push at the wind-down event (jobs_runner.body)
Your wind-down has started. Do you know the one thing that matters most tomorrow?
Feynman: re-solve one thing about synthetic topic beta from memory, no notes. A wrong guess is information.
Reply: Yes / No / Later
# an answer with a gap, through limitless_capture
$ limitless_capture {"text": "Alpha spreads out over time. I could not explain why it never runs backwards.", "kind": "feynman"}
{"age_h": 0.0, "evidence_tier": "direct", "label": {"label": "fresh", "modality": "self_report", "tier": "T1"}, "modality": "self_report", "value": {"captured": true, "line": 1}}
# the next wake: the gap comes back as the relearn prompt
Feynman: relearn why it never runs backwards. Explain it simply now, as if to a friend.
# read back, a day later
$ limitless_feynman {}
{"age_h": 29.0, "evidence_tier": "stale", "label": {"label": "Feynman: one prompt this week, one open gap.", "modality": "self_report", "tier": "T1"}, "modality": "self_report", "value": {"coach_today": "nothing pushed yet today", "on": true, "open_gaps": "one", "prompts_this_week": ["Feynman: before you read about synthetic topic alpha today, guess the big idea in one line, then check it."], "topics": "set"}}
$ limitless_feynman {} (LIMITLESS_RAW_IN_PROMPT=1)
{"age_h": 29.0, "evidence_tier": "stale", "label": {"label": "Feynman: one prompt this week, one open gap.", "modality": "self_report", "tier": "T1"}, "modality": "self_report", "value": {"coach_today": "nothing pushed yet today", "gaps": ["why it never runs backwards"], "on": true, "open_gaps": "one", "prompts_this_week": ["Feynman: before you read about synthetic topic alpha today, guess the big idea in one line, then check it."], "topics": "set"}}
```
