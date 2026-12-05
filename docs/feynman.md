# Feynman coach: explain, predict and re-derive, several times a day

The ask (Kevin, 2026-12-05):

> pls make sure that the limitless plugin is constantly pushing me to be like Feynman / i want to have intuitive
> command over facts that allow me to arrive magically at conclusions

This overrides explain-back's old "no push of its own" (`docs/explain-back.md`). The coach pushes. Each prompt is
one plain line plus `Reply: Voice / Later`, so the person can answer in one reply.

## The prompts

`limitless/feynman.py`. The wording follows Colin Galen's methods: invent it before you read it, explain it
simply, change a part and see what breaks, then re-solve it later without notes.

| kind | when | line |
|---|---|---|
| pretest | the first span after the wake (`MORNING_S`) | Before you look it up: how do you think *topic* works? |
| explain | a focus block ended or a capture landed since the last prompt; or `SPACING_S` since the last prompt while the person is writing | Explain what you just worked on like to a twelve-year-old. Where did you get stuck? |
| reask | a gap the person named is due (one, three and seven days after) and they are writing | Re-derive this without notes: *gap* What breaks if one part of it changes? |
| replay | the night span: a wind-down event (or Glide's), or `NIGHT_AFTER_S` awake | Replay today: one idea you could re-derive from scratch, one you couldn't. |

The rules, all in `feynman.due` (pure):

- **At most four a wake day** (`DAY_CAP`), all kinds together. The last slot is kept for the night replay.
  The send gate has a matching lane, `send_gate.COACH_CAP`, for class `coach`. Coach pushes never take an
  ask's daily slot, and asks never starve the coach.
- **Never while held.** No prompt while asleep, in a focus block (`blocks.current_block`), in a Glide focus
  block (`hold_asks`) or in focused mode. The send gate's quiet, sleep and window checks apply on top.
- **One per block.** An explain-back needs new work after the last prompt, and two daytime prompts are at least
  `SETTLE_S` apart.
- **Days key on the wake event.** The wake is the newer of `jobs.wake_times` (sleep mode, screen wake) and a chat
  wake: the person's first message after `CHAT_GAP_S` of quiet. No wake, or one older than `DAY_MAX_S`, means
  no prompt. Nothing reads a clock time.
- **Digit-free.** A gap phrase has its digits masked and is clipped to `GAP_MAX_CHARS`.

## Topic seeds

The pretest topic rotates one seed per wake day. Seeds come from config `feynman_topics` (a list of strings),
else from `limitless/feynman_topics.json`. The shipped defaults cover sensemaking, AI and human performance,
sleep and health, memory, chess and music theory. Edit the config to change them, not the code.

## The gap queue

Gaps are the person's own phrases, verbatim to the end of the sentence: "I could not explain X", "I couldn't
re-derive X", "stuck on X" (`feynman.gaps`). Nothing is inferred. They are read from explain-back answers
(`unknowns`) and coach answers in `captures.jsonl`. Each gap is re-asked at the largest of one, three or seven
days that has passed. A missed stage folds into the next one, so the same gap is never asked twice in a row.
`feynman.json` records which stages were asked.

## Sending

`bin/limitless-feynman --send` runs one pass and pushes at most one prompt. It calls `kevin-push limitless
<line> "Reply: Voice / Later"` with `CIRCADIAN_CLASS=coach`, `--once feynman:<wake>:<slot>:<kind>` and `--why`
(a plain reason). Run it every few minutes from a cron job or timer. Without `--send` it is a dry run that
prints what it would push.

`feynman.json` (state dir, mode 0600) holds `{wake_at, sent: [{kind, at}], tried_at, asked, chat}`. Only a
delivered prompt goes into `sent`. A held or capped try sets `tried_at`, and the next try waits `RETRY_S`. A
skipped prompt is never logged.

## The reply

The agent saves an answer with `limitless_capture` and `kind: "feynman"` (`feynman.reply`). `Later` or a bare
`Voice` tap records nothing. Any other text is one capture row with `kind: "feynman"` and its gaps in
`unknowns`. The answer is never graded.

## Reading it back

Tool `limitless_feynman`, read-only. It returns `{today, gaps, owed_now, topics}` in words, for example
"pretest and explain-back so far today", "two named gaps" or "one due for a re-ask". The gap phrases appear only
under the raw opt-in (`LIMITLESS_RAW_IN_PROMPT=1`).

## Never

No scoring, streaks or XP; no grading; a skipped prompt is unlogged and never counted; no clock time; no prompt
during focus, flow or sleep; never more than four a wake day.
