# Frontier Provocation Brief: bidirectional co-evolution without breaking flow

`limitless/propose.py` defaults to `NO_SUGGESTION`, and `docs/night-autonomy.md` keeps the agent
quietly working the owner's own queue. That protects attention, but leaves a passivity gap: a purely
reactive assistant never surfaces a genuine blind spot, an overlooked stepping stone, or a
steelmanned challenge to an active assumption.

The **Frontier Provocation Brief** closes that gap without breaking conscious flow. It surfaces
**at most one** verified provocation brief per open `peak` window — or pull-only on explicit user
request — and pairs every provocation with an `.out-of-scope` taste ledger so any concept the
person rejects never resurfaces.

| Piece | What it does |
| --- | --- |
| `limitless/out_of_scope.py` | Atomic `0600` JSONL ledger at `LIMITLESS_STATE/out-of-scope.jsonl` plus pure `is_out_of_scope(topic_key, ledger)` |
| `limitless/frontier_provocation.py` | Sacred Flow Gate (`can_surface_provocation`), Anti-Sycophancy Validator (`validate_provocation`), and pull-only HTML brief renderer (`render_frontier_brief_html`) |
| `bin/limitless-frontier-board` | Read-only-by-default CLI (`--check-window`, `--validate`, `--render`, `--dismiss`, `--json`) |

## Sacred Flow Gate

`can_surface_provocation(state, *, peak_brief_spent=False, pull_request=False)` is pure and never
reads a clock. It accepts either a `decision_window.WindowState` or a `tools.propose_state` label
dict and returns `Decision(action="deliver" | "hold", reason="<one line>")`.

Rules, in order:

| # | Condition | Action | Reason |
| --- | --- | --- | --- |
| 0 | `pull_request` is `True` | `deliver` | explicit pull request: delivered on demand |
| 1 | `asleep` is `True` or unknown | `hold` | asleep or awake state not confirmed |
| 2 | `quiet != "on"` | `hold` | quiet mode active or unknown |
| 3 | `focus_block == "in a block"` or unknown (or `WindowState.hold_asks`) | `hold` | focus block running or unknown |
| 4 | `mode == "focused"` or unknown/protected (e.g. meditation) | `hold` | attention mode focused, protected, or unknown |
| 5 | `window != "peak"` (or confidence `< 0.5`) | `hold` | non-peak or unknown window |
| 6 | `peak_brief_spent` is `True` or unknown | `hold` | peak brief already spent in this peak window |
| 7 | All labels confirmed open and budget unspent | `deliver` | peak window open: one frontier brief fits now |

Every unknown label, missing key, or wrong-type lookalike (`1` for `True`, `0` for `False`) holds.
All reasons are digit-free, event-based, and free of judging words.

## Anti-Sycophancy & Grounded Proof Validator

`validate_provocation(card, out_of_scope_ledger=None)` is pure and rejects any provocation card
unless every condition holds:

| Field | Requirement |
| --- | --- |
| `topic_key` | Non-empty canonical slug; must **not** match `out_of_scope_ledger` |
| `kind` | Strictly one of `blind_spot`, `stepping_stone`, `steelman_challenge` |
| `title`, `thesis` | Clear, non-empty claim stating what is being surfaced |
| `evidence_refs` | At least **two independent verified primary references** across distinct domains or artifact namespaces (never single-source hype, same-domain links, `verified: false`, or `primary: false`) |
| `counterargument` | Substantive steelmanned downside / falsifier (rejects empty or sycophantic placeholders like `"no downside"`) |
| `falsifiable_test` | Concrete next check or measured delta that can confirm or refute the thesis |
| Canon boundaries | No drug or supplement dosing advice, no clinical claims or diagnoses, no shaming or streak nags, no fixed clock-time schedules |

## Rejection / Taste Memory Ledger (`.out-of-scope`)

Dismissed concepts are stored at `LIMITLESS_STATE/out-of-scope.jsonl` (one JSON object per line):

```json
{"concept_hash": "oos_8b4d7c1e9f02a314", "dismissed_at": "2026-12-07T00:00:00Z", "reason": "not relevant to current architecture", "topic_key": "crypto-price-alerts"}
```

- `ttl_days` is optional. Omitted (or `null`), the rejection is permanent. When set to a positive
  number and an explicit `now` timestamp is passed, the entry expires after `ttl_days` days; without
  `now`, pure checks remain fail-closed so a rejected concept never silently resurfaces.
- Writes are atomic (`tempfile.mkstemp` in the target directory, `os.fchmod(fd, 0o600)`, `fsync`,
  `os.replace`) and deduplicated on `concept_hash` (normalised via NFKC, case-fold, and whitespace
  collapse).

## Pull-Only HTML Visual Brief & CLI

`render_frontier_brief_html(cards, state, *, out_of_scope_ledger=None, peak_brief_spent=False)`
builds a self-contained HTML board (inline CSS with light/dark CSS variables, zero external fetches,
phone and desktop responsive). Only cards that pass `validate_provocation` are rendered. Each card
shows the blind spot or thesis, the independent primary evidence strip, the steelman counterargument
side-by-side with the falsifiable test, and 1-tap Expand / Test / Dismiss controls. All dynamic
strings are HTML-escaped and only `http://` / `https://` links become clickable anchors.

`bin/limitless-frontier-board` is read-only safe by default (writes require `--write`):

```bash
# Check the Sacred Flow Gate against current LIMITLESS_STATE (or --state-file)
bin/limitless-frontier-board --check-window --json

# Validate candidate cards against proof, canon, and out-of-scope.jsonl
bin/limitless-frontier-board --validate candidates.json --json

# Render a pull-only HTML brief to stdout (or --out brief.html --write for atomic 0600 write)
bin/limitless-frontier-board --render candidates.json

# Record a rejected topic in LIMITLESS_STATE/out-of-scope.jsonl (dry run without --write)
bin/limitless-frontier-board --dismiss prefix-cache-drift --reason "already covered by eval suite" --write
```

## Synthetic example

```json
{
  "topic_key": "prefix-cache-cross-repo-drift",
  "kind": "blind_spot",
  "title": "Shared prompt prefixes can mask stale cross-module assumptions",
  "thesis": "Reusing cached system context across unrelated repos can raise subtle API mismatch errors during multi-file refactors.",
  "evidence_refs": [
    {"url": "https://arxiv.org/abs/2401.00001", "verified": true, "title": "Long-context attention drift benchmark"},
    {"domain": "eval-harness.example.org", "artifact_id": "refactor-suite-v2", "verified": true, "title": "Paired cold vs warm cache diff eval"}
  ],
  "counterargument": "Resetting prefix caches between repositories increases token latency and cost on small read-only lookups where context drift is rare.",
  "falsifiable_test": "Run twenty paired multi-file refactors with cold vs warm prefix caches and measure first-pass unit test pass rate."
}
```

Not here, on purpose: no proactive pushes during focus, meditation, quiet, sleep, or troughs; no
single-source hype; no drug or supplement dosing; no clinical claims; no shaming or clock-time
schedules; no capability score.
