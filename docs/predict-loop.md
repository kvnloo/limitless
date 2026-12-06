# Limitless Predictive Loop (Hermes Backend + Ripple Live Card)

Encodes the **Predict → Speculatively Prepare → Flow-Gated Surface → Learn** loop directly inside
`kvnloo/limitless` on the Hermes gateway backend, designed for phone-first Hermes usage with Mac
Studio acting as the server and Ripple (`:43260`) as the live dashboard.

## Modes (`predict_loop` in config or `LIMITLESS_PREDICT_LOOP`)

| Mode | What runs |
| --- | --- |
| `off` (default) | Hooks are inert (`0` writes); pull tools (`limitless_now`, `limitless_predict`, `limitless_predict_feedback`) remain available on demand. |
| `shadow` (Phase 1) | Captures semantic episodes, updates live `NOW` packet (`now.json`), logs shadow predictions, and learns from 1-tap feedback / reactions without preparing or posting to Ripple. |
| `prepare` (Phase 2a) | Adds off-thread speculative prepare (`prepare_cache.json`) for top intents above `PREPARE_THRESHOLD` (`0.22`). |
| `ripple` (Phase 2b) | Also publishes deduplicated `limitless-now` cards to Ripple's `$HERMES_HOME/ripple/agent.jsonl` store when flow rules allow. |
| `active` (Phase 3) | Enables full closed loop: bare 1-tap `Commit` rewrites directly into the pre-warmed `commit_prompt` via `pre_gateway_dispatch` (one-shot consumed), bare `Dismiss`/`Snooze` settles in `post_gateway_admission` with zero LLM call, and opportunistic holdout retraining runs automatically when new episodes accumulate. |

Optional switches:
- `predict_commit_execute`: `"on"` enables 1-tap `Commit` execution + zero-token `Dismiss`/`Snooze` in `ripple` mode too (implicit in `active`).
- `predict_phone_push`: `"on"` opts in to flow-boundary 1-tap phone nudges gated through `limitless/send_gate.py` (`DAILY_CAP`, `12h` dedupe, `Why now:` line, sleep/quiet/focus-block holds).
- `limitless_predict(sanity_check=True)`: runs all 7 read-only runtime invariants (`private_permissions`, `no_corrupt_jsonl`, `no_raw_text_leak`, `prepare_contract`, `calibration_bounds`, `holdout_integrity`, `flow_gate_integrity`).

## Core Invariants

- **Zero prompt rot (`0 B`):** Registers **no** `pre_llm_call` hooks. All capture runs on off-token-path observer hooks (`post_gateway_admission`, `post_llm_call`, `on_session_open`, `on_session_end`, `post_approval_response`, `on_session_prompt_settled`, `kanban_task_completed`, `kanban_task_blocked`, `gateway_platform_event`) and feature-detects host support via `hermes_cli.plugins.VALID_HOOKS`.
- **Flow protection first:** Respects Limitless `asleep`, `quiet`, `in a block`, and `focused` mode (`flow_protected`). When protected, predicts `stay_silent`, skips speculative prepare, and holds Ripple cards (`status: "held_for_flow"`).
- **Synergy Gate C3 & equal-cost 1-tap:** Every prepared item carries `what_changed`, `not_checked`, and `Reply: Commit / Dismiss / Snooze` (`one_tap.choices_line`). High `dismiss + undone` share automatically raises `surface_threshold`.
- **Holdout-gated online ranker:** `train_ranker` fits a recency-weighted stdlib softmax model over semantic features and sets `active: true` **only** when chronological holdout `ranker_hit1 > baseline_hit1`.
- **Private storage:** All state lives under `<state_dir>/predict/` (`0700` dir / `0600` files); raw message text, secrets, and T0 health numbers are never stored in episode logs.
