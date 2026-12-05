# Limitless keystone wiring (t_ba4f09dd, 2026-12-05)

Rule: ambient injection is 0 B on every machine-paced turn; everything richer is pulled (`limitless_*` tools) or pushed by `bin/kevin-push`.

- Background turns: `hook_scope.UNATTENDED_PLATFORMS` = cron, subagent, kanban, oneshot, tool, batch, api, api_server, webhook, curator (as `platform` kwarg, `HERMES_SESSION_SOURCE`, or launch-policy source). Interactive wellbeing turns (gui/tui/cli/telegram) still get the state card.
- Push path: `bin/kevin-push` -> `send_gate` -> `decision_window.decide` (peak/trough/wind_down/anytime) -> Sleep mode holds to `held.jsonl` -> one "Back from nap" digest (`held.rows()`). No ambient bytes involved.
- Feynman cues (#197) ride that same push path (wake brief, trough explain-back, wind-down).
- Meal (#193/#194/#195), Form (#196/#201), health shelf (#188) are tool/pull surfaces; none add per-turn bytes.
- E8 (home `experiments/prereg/E8-held-digest.json`, status planned): A/B of held-item digest (<= 1 per 90 min while Kevin is active) vs push-as-arrives. Limitless decision-window/sleep state is NOT wired into the E8 digest cadence on purpose: changing the cadence mid-prereg would confound the arm split. Revisit after E8 reads out; the pull hook is `decision_window.decide` / `held.rows()`.
- Open-card integration (not re-verified here, no new code): t_02b1df01 Feynman cues, t_b4f6c817 S25 sleep swipe, t_dfe3bbc3 health shelf, t_f5d32645 Flow Research Engine, t_5ccd47cb Form-coach all consume the pull/push paths above; Meal v0 (t_7fdd6e81) is done.
