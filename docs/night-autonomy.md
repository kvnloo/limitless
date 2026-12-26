# Night autonomy: Sleep mode on, agents work the night queue

When the owner turns on phone Sleep mode, every profile that loads limitless treats the owner as asleep:
agents decide reversible steps themselves, park material asks for the wake brief and work the night queue top
down. One "Night run" card for worker-a carries that queue. The owner steers it by telling worker-a what to focus on.

| Piece | What it does |
| --- | --- |
| `bin/limitless-sleep-ingest [--write]` | the phone's push: one JSON payload on stdin, at most one `sleepmode.jsonl` row, then the night card |
| `limitless/autonomy.py`, `limitless_autonomy` | autonomous / normal / unknown from `sleepmode.jsonl`; the card line; read-only |
| `limitless/night_queue.py`, `limitless_night_queue` | `night-queue.json` (atomic, 0600): the owner's ordered list, in their words |
| `limitless-doctor` row `Sleep mode source` | who wrote the last Sleep row: `push`, `poller` or `unknown` |
| wake brief `Overnight:` line | adds the Night run card's children since Sleep turned on, in count words |

## The push

The phone's door is a Hermes webhook route on the worker-a profile whose script pipes the POST body into
`bin/limitless-sleep-ingest --write`. Deploying that route is a separate host step; nothing here restarts a
gateway, installs a LaunchAgent or adds a Hermes shell hook.

```
echo '{"on": true, "rule": "<Sleep rule id>", "source": "phone"}' | bin/limitless-sleep-ingest --write
```

- A change against the last row appends one row, `{"at", "on", "rule"?, "source": "push"}`. A repeat of the
  same state appends nothing, so a phone automation that fires twice is one row.
- `--write` also writes `sleepmode-poll.json` (`ok: true`), so the poller's heartbeat reads fresh.
- Without `--write` it is a dry run: nothing is written and no card is created.
- stdout is exactly `[SILENT]`, so the webhook route never starts an agent run. What happened goes to stderr.
  The exit code is always zero; a bad payload is reported and ignored.

A pushed row has no poll heartbeat behind it. It counts as fresh (kevin-push holds pushes, the doctor says
held) until the next row or until `sleepmode.NIGHT_H`, whichever comes first. Poller rows keep the
`POLL_FRESH_S` rule unchanged.

## Autonomous

`limitless_autonomy` and the card line read the same file kevin-push's Sleep hold reads:

| Last Sleep row | State |
| --- | --- |
| on, and the activation began at most `NIGHT_H` ago | `autonomous` |
| off, a `left_on` close, or on for longer than a night | `normal` |
| no file, unreadable, no valid row, or a row in the future | `unknown` |

There is no state file of its own and no config, approval-mode or toolset change. While autonomous, every
interactive turn gets one line, in every domain (it is not domain-scoped like the state card, `hook_scope.py`),
labeled `[limitless]`. Background turns (cron, subagent, kanban, oneshot: `hook_scope.unattended`) get none:

> [limitless] Owner asleep: autonomous. Decide reversible steps yourself and don't ask; park material asks for
> the wake brief; work the night queue top-down.

Material gates stay gated: money, secrets, sudo, deletes outside sandboxes, pushing to main and posting as
the owner. They are parked once for the wake brief (kanban-park-not-loop) and never approved. A profile with
config `tool_only` gets no line, the same as every other `pre_llm_call` injection.

## The night queue

`limitless_night_queue`:

| Action | Args | Writes |
| --- | --- | --- |
| `list` (default) | none | never |
| `add` | `text` (the owner's words, verbatim), `position?` (one-based, end by default) | with `confirm: true` |
| `move` | `id`, `position` | with `confirm: true` |
| `drop` | `id` | with `confirm: true` |

The owner saying "focus on X tonight" is the yes; agents never add their own ideas. A write without
`confirm: true` changes nothing and says so. Items are `{id, text, added, by, status, card?}` with status
`queued`, `dispatched`, `done` or `dropped`. A dropped item stays in the file and leaves the queue. An empty
queue lists `limitless_priorities`' first unmet outcome as the fallback.

## The Night run card

On a Sleep on that leaves the owner autonomous, `--write` runs, with `HERMES_KANBAN_*` and
`HERMES_DELEGATED_CHILD_CONTEXT` removed from the environment (so a card made from inside a worker never
inherits its board fence):

```
hermes kanban create --assignee worker-a --body <rules + queue> --idempotency-key night:<activation start> \
  --goal --created-by limitless-sleep-ingest --json "Night run: work the queue"
```

- A repeat on in the same activation creates nothing; the recorded activation key and the kanban key
  prevent duplicates. A later activation reuses the same card unless new work was queued.
- Reuse is limited to the same local 18:00–noon window, so neither a chain of toggles nor an afternoon nap
  can carry the card into the next night. Afternoon activations can still create their own cards.
- A missing off does not start a new activation: another on is treated as a repeat until an off is recorded.
- The body lists the queue top first, or the priorities fallback. worker-a routes each item through
  `policy/bot-routing.yaml` within `routing.json` caps; the plugin does not route.
- A failed create is reported on stderr; the next on push retries under the same key.
- Sleep off creates nothing and stops nothing.
- `$LIMITLESS_HERMES_BIN` overrides the `hermes` binary (tests use a stand-in).

## The wake brief

`Overnight:` gains the Night run card's children created since its original activation began, even after
a same-night toggle. It reads from
`~/.hermes/kanban.db` (`$LIMITLESS_KANBAN_DB`), read-only: done, failed (blocked or triage) and still running,
in count words, after the work-queue counts when there are any. For example:
`Overnight: night run: a few done, one failed, one still running`. Never a card title or a name. No board, or no card for the latest activation, leaves the line
as it was.
