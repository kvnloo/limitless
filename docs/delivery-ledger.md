# Delivery ledger (design draft, for review)

Status: a schema and its core moves, for outside review before anything is built on it. Nothing is wired
yet: `bin/kevin-push` and `limitless/jobs_runner.py` still keep `sent.json` and `held.jsonl`, and nothing reads
or writes this ledger. Reference code: `limitless/delivery_ledger.py` (stdlib `sqlite3`, Python 3.9+), tests in
`tests/test_delivery_ledger.py` (synthetic targets only).

## Why

On main today, `kevin-push` reads `sent.json`, decides and reserves under one exclusive flock
(`sent.json.lock`), so two pushes cannot both take the last slot. A send writes its row marked pending first
(it counts for the cap and dedupe while the send runs); a delivery clears the mark and a failed send removes the
row. A row still pending after twice the sender's timeout is renamed unknown by the next push, inside the same
lock: it keeps its slot and dedupe key, and keeps its reservation token, so a push that was only slow still
settles its own row (a delivery clears the mark, a failed send removes the row).

What is left for the ledger to fix:

- the budget is a rolling 24 h count in `send_gate.decide`, not a budget day with a boundary;
- the state lives in two files, `sent.json` and `held.jsonl`, and a move between them can be split by a crash;
- there is no state column: pending, unknown and delivered are marks on a JSON row, and a held message is a line
  in another file.

The jobs runner already counts a send only after a real delivery; the ledger keeps that rule.

## Shape

- ONE table, one row per message to one target, a `state` column.
- Every move is one `UPDATE delivery SET state = ? ... WHERE id = ? AND state = ?`. An update that changes no
  row was not allowed from the row's state: the code raises `IllegalTransition`. There is no move between two
  tables for a crash to split.
- The budget check and the insert of the `queued` row run in ONE `BEGIN IMMEDIATE` transaction (the slot is
  reserved at check time). The move held -> queued does the same.
- No clock is read. The caller passes `now` and `day_start` (epoch seconds).

## Schema

```sql
CREATE TABLE IF NOT EXISTS delivery (
    id            INTEGER PRIMARY KEY,
    target        TEXT NOT NULL,   -- platform:chat_id:thread_id
    job_id        TEXT,
    dedup_key     TEXT,
    window_class  TEXT NOT NULL CHECK (window_class IN ('peak', 'anytime', 'trough', 'bypass')),
    state         TEXT NOT NULL CHECK (state IN ('held', 'folded', 'queued', 'sent', 'failed', 'unknown', 'expired')),
    reason        TEXT CHECK (reason IN ('cap', 'quiet', 'sleep', 'dedup', 'failed')),
    body          TEXT NOT NULL,
    created_at    REAL NOT NULL,
    release_after REAL,
    sent_at       REAL,
    reserved_at   REAL,            -- when the row took its budget slot; set exactly while it holds one
    carrier_id    INTEGER REFERENCES delivery (id),   -- the message a folded row rides in
    CHECK ((state IN ('queued', 'sent', 'unknown')) = (reserved_at IS NOT NULL)),
    CHECK ((state = 'folded') = (carrier_id IS NOT NULL)),
    CHECK (state <> 'held' OR reason IS NOT NULL),
    CHECK (state <> 'sent' OR sent_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS delivery_target_state_created ON delivery (target, state, created_at);
```

Three additions to the agreed column list:

- `reserved_at`: the time the row took its slot. The budget counts on it, not on `created_at`, so a row held
  yesterday and released today counts today, and a failed row (slot freed) stops counting at once.
- reason `failed`: the reason on a held row that came back from a failed send.
- state `folded` and `carrier_id` (design: murtazox04, [#171](https://github.com/kvnloo/limitless/issues/171)):
  a held row that rides in another message's digest. The carrier is already a real row, so there is no batches
  table. A folded row takes no slot, and its `reserved_at` stays NULL, so the reservation CHECK still holds. The
  second CHECK ties the state to the column in both directions.

A table made before `folded` and `carrier_id` has to be recreated: nothing writes it yet, so there is no
migration.

The target is `platform:chat_id:thread_id`; the thread may be empty (`telegram:example-chat:`), the platform and
chat may not.

## States and moves

Only these moves exist; anything else raises `IllegalTransition`.

```text
 reserve() --+--> queued --mark_sent()-----> sent      (keeps its slot)
             |      |  \---mark_unknown()--> unknown   (keeps its slot, never replayed)
             |      |                        +--mark_sent()----> sent  (confirmed late, same slot)
             |      |                        \--mark_failed()--\
             |      \---mark_failed()--------------------------+--> held (reason failed, slot freed)
             |                                                      |
             \--> held (cap|quiet|sleep|dedup) <--------------------/  (one held state, any reason)
                  +--release()------> queued   (budget checked again)
                  +--fold (in a carrier's reserve)--> folded --carrier mark_failed()--> held
                  \--expire_old()---> expired  (counted, never deleted)
```

A `folded` row is delivered exactly when its carrier is `sent` (one join), and stays `folded` while the carrier
is `queued` or `unknown`.

| from | to | call | slot |
| --- | --- | --- | --- |
| (new) | `queued` | `reserve` | taken |
| (new) | `held` | `reserve` (dedup, quiet, sleep, cap) | none |
| `queued` | `sent` | `mark_sent(id, now)` | kept |
| `queued` | `unknown` | `mark_unknown(id)` | kept |
| `queued` (reserved more than `after_s` ago) | `unknown` | `name_stale_unknown(now, after_s)` | kept |
| `queued` | `held` (reason `failed`) | `mark_failed(id, release_after)` | freed |
| `unknown` | `sent` | `mark_sent(id, now)` (a slow send confirmed delivery) | kept; `sent_at` set |
| `unknown` | `held` (reason `failed`) | `mark_failed(id, release_after)` (a slow send confirmed failure) | freed |
| `held` | `queued` | `release(id, day_start, now, cap)` | taken, or stays held with reason `cap` |
| `held` | `folded` | `reserve(..., fold=True)` on the carrier, same transaction; `flush_held` | none |
| `folded` | `held` | `mark_failed(carrier_id)`, same transaction; reason and `release_after` kept | none |
| `held` | `expired` | `expire_old(previous_day_start)` | none |

`mark_sent(carrier)` and `mark_unknown(carrier)` change no folded row: `unknown` stays unknown, so a folded row
is never released or expired while its carrier may have delivered. `due_held` and `expire_old` skip `folded`.

`sent` and `expired` are final. `unknown` leaves only on a confirmed answer from the send that left it, as a
pending row renamed unknown does on main: a delivery makes it `sent` (the same slot), a failure makes it `held`
with reason `failed` (the slot freed). Nothing else moves it: it is never released, retried or expired. `failed`
is a resting state only for a digest-only carrier (see Held rows) that the transport refused: it is not retried,
and its rows are `held` again for the next digest. A dedup hold never
comes due and can only expire.

A failed send names its retry time: the `release_after` the caller gives, else `FLUSH_RETRY_S` (300 s) after the
attempt took its slot. A dead transport is tried once per that delay, not once per tick.

## The budget

```sql
SELECT COUNT(*) FROM delivery
 WHERE target = ? AND state IN ('queued', 'sent', 'unknown')
   AND window_class <> 'bypass' AND reserved_at >= ?   -- ? = day_start
```

- The budget day refills on a day boundary the caller gives (`day_start`: a local midnight or the wake event),
  never a rolling 24 h.
- `reserve` decides in this order: a `dedup_key` already `queued`, `sent`, `unknown` or `folded` for the target
  since `day_start`, or still `held`, holds with reason `dedup` (a second copy of a held message is not listed
  twice in the digest); an event key (`once:...`, such as `once:wake_brief:<event time>`) is checked against all
  time, not the budget day; the caller's `hold` (`quiet` or `sleep`) holds with that reason; no slot
  holds with reason `cap`; else `queued`.
- `peak` gets one reserved last token: `anytime` and `trough` may fill only `cap - 1` slots, `peak` may fill all
  `cap`. A decision never borrows from tomorrow, so "shares an N-a-day budget" stays true. The default cap is
  `send_gate.DAILY_CAP` (six).
- `failed` frees its slot; `unknown` (the transport may have delivered) keeps it.
- `wind_down` (a window class in `docs/decision-window.md`) is stored as `anytime`.

## Held rows

Held rows leave by one of three ways, and never silently:

1. (a) as one digest riding the next allowed message, or sent alone at the window end (below);
2. (b) a periodic pass: `due_held(now)` lists held rows whose `release_after` has passed, oldest first, and
   `release` moves each to `queued` if the budget has a slot;
3. (c) after the max hold age, `expire_old(previous_day_start)` moves them to `expired` and returns the count
   for one count line ("N held messages expired"). No row is ever deleted.

### The digest (design: murtazox04, #171)

The rule that shapes it: a folded row is delivered only when its carrier is delivered, and the ledger can put it
back. The lesson is from Cue, where a closed batch became one new row, the batch's members kept only a batch id,
and a failed send of that row handed nothing out again: the held messages were lost without a trace.

- **Fold.** `reserve(..., fold=True)` makes a `queued` row a carrier. In the same `BEGIN IMMEDIATE`:
  `UPDATE delivery SET state = 'folded', carrier_id = ? WHERE id IN (...) AND state = 'held'`. The rows are the
  target's held rows that are due (`release_after` empty or passed), not dedup holds, oldest first. The
  `Reservation` carries the ids and the `text` to send (the body, then the digest lines).
- **Outcome.** The carrier's outcome is the folded rows' outcome. `mark_sent` and `mark_unknown` change nothing
  on them. `mark_failed(carrier)` returns them to `held` in its own transaction, `carrier_id` cleared, their
  original `reason` kept, so they are released the same way as before.
- **Size** is counted in lines (the push shape caps at six). The carrier keeps its own lines. The digest gets the
  lines that are left: one count line, then one line per held row (its title line, cut to 40 characters),
  oldest first. When more rows are held than fit, the last line is "+K more held" and exactly those K rows stay
  `held`, so the count always describes rows that still exist. They ride the next carrier or the window-end
  flush. With fewer than two free lines, nothing is folded.
- **No fold into `bypass`.** A failure alert with a recap of unrelated held messages under it is harder to read,
  and it is the message that has to be clear.
- **Window-end flush.** `flush_held(target, day_start, now)` is called by the core tick at the window end. When
  the target has due held rows and no message went out in the last five minutes, it sends one digest-only
  carrier that takes one slot like any message, in the window class of its most important row. With no slot,
  everything stays held. Without the flush, a quiet evening followed by a quiet morning holds everything
  until the max age, and the digest turns into an "N expired" line.
- **Max hold age** is one budget day: `expire_old(previous_day_start)` expires a row only if it was created
  before the previous `day_start`. A cap hold at 14:00 survives to the next `day_start` (up to 17 h later with a
  07:00 wake), so every held row gets at least one budget refill and one window-end flush first.
- A digest-only carrier that fails goes to `failed` and is not retried (a retried one would later be folded
  into another digest); its rows are `held` again for the next flush.

## Bypass

A `bypass` row is recorded like any other but never takes a budget slot and is never held for `cap`. It is for:

- failure alerts, which are already rate-limited where they are raised;
- schedule and change cards (the owner asked to see them);
- one-shot messages the user scheduled;
- replies to a message the user sent.

`dedup` and the caller's `quiet` or `sleep` hold still apply to a bypass row.

## Cutover

The ledger replaces `sent.json` and `held.jsonl` in one step; it is never a third store beside them. At cutover,
under the `sent.json.lock` flock, the rows still inside the budget day are imported: a delivered `sent.json` row
becomes `sent`, a pending or unknown one becomes `unknown` (it keeps its slot and dedupe key), and a
`held.jsonl` row (Sleep mode is its only writer) becomes `held` with reason `sleep`. From then on the two files
are no longer written, and nothing reads them. There is never a period where both are written: no dual write, no
shadow run, no fallback to the files. `kevin-push` and the jobs runner are unchanged until that one step.

The import itself is built: `import_legacy(conn, target, sent_rows, held_rows, day_start=, now=)` runs in one
`BEGIN IMMEDIATE`, only into an empty ledger (`LedgerNotEmpty` otherwise), and returns counts
`{sent, unknown, held, skipped}`. A quiet claim (`"quiet": true`, a dropped push that only claimed its event
key) never counted as a send and is skipped; held rows are imported whatever their age (body = title line, then
the body) so none is dropped silently; the dedup key is `once:<key>`, else `k:<send_gate key>` (held.py's form).
Nothing calls it yet.

kevin-push's send target is a `hermes send --to` value (`telegram:<contact alias>`, a bare `telegram` for the
home channel, or `telegram:<chat>:<topic>`), not always three parts. `ledger_target(send_target)` turns it into
the ledger key without resolving anything: platform lowercased, parts stripped, a missing thread empty, a bare
platform `HOME_CHAT` (`telegram:<home>:`). The key is the configured target itself, so changing `push_to` starts
a new budget; the same target always gives the same key. Nothing calls it yet.

A send killed before it settled (OOM kill, reboot) leaves its row `queued`. `name_stale_unknown(conn, now,
after_s)` is the ledger form of kevin-push's pending -> unknown rename: one `UPDATE` moves every `queued` row
reserved more than `after_s` ago (`send_gate.PENDING_UNKNOWN_S`) to `unknown`. It keeps its slot and dedupe key,
and a send that was only slow still settles its own row from `unknown`. Nothing calls it yet.

## Review decisions

Answered by murtazox04 (author of Cue, co-designer of this ledger) in
[#171](https://github.com/kvnloo/limitless/issues/171). The digest design above is his.

- Digest body cap: lines, not characters; the carrier keeps its own, the digest gets the rest minus one count
  line, one line per held row, "+K more held" on overflow (The digest).
- Max hold age default for `expire_old`: one budget day. A row expires only if it was created before the
  previous `day_start`.
- What a bypass counts against: nothing, as in the first draft. Its sources are already rate-limited, and a cap
  would hide the messages that matter. A bypass row carries no digest.
- A held row folded into a digest: its own state, `folded`, with `carrier_id`. Not `sent` with the carrier's
  `sent_at`: `sent` needs `reserved_at` under the reservation CHECK, and it would need a second write that a
  crash can skip. The truth lives in one row, the carrier.
- Dedup span: the budget day for ordinary keys, forever for event keys (`once:wake_brief:<event time>`: the
  event time already makes them unique). A second copy of a message that is already held is held as `dedup`.
  `folded` is in the dedup states, so a repeat of a folded message is not sent on its own.
- `wind_down`: mapped to `anytime`.
- Flush and max hold age: both. The next allowed send is the cheap path; the window-end tick is the backstop.

## Open questions for review

- `failed` as a resting state: a failed send still goes queued -> held (reason `failed`) in one move. The state
  is written only for a failed digest-only carrier. Keep it for a permanent failure (no sender), or drop it?
- `reserved_at`: is one more column acceptable, or should the budget count on `created_at` and a release
  insert a new row instead?
- Rows with no `release_after` (a `cap` hold the caller gave none): this draft treats them as due, so the next
  carrier and the flush take them. Is that the intended reading of "held rows with `release_after <= now`"?
