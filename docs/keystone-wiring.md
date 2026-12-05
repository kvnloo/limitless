# Limitless keystone wiring (t_ba4f09dd, 2026-12-05)

Rule: ambient injection is 0 B on every machine-paced turn; everything richer is pulled (`limitless_*` tools) or pushed by `bin/kevin-push`.

- Background turns: `hook_scope.UNATTENDED_PLATFORMS` = cron, subagent, kanban, oneshot, tool, batch, api, api_server, webhook, curator (as `platform` kwarg, `HERMES_SESSION_SOURCE`, or launch-policy source). Interactive wellbeing turns (gui/tui/cli/telegram) still get the state card.
- Push path: `bin/kevin-push` -> `send_gate` -> `decision_window.decide` (peak/trough/wind_down/anytime) -> Sleep mode holds to `held.jsonl` -> one "Back from nap" digest (`held.rows()`). No ambient bytes involved.
- Feynman cues (#197) ride that same push path (wake brief, trough explain-back, wind-down).
- Meal (#193/#194/#195), Form (#196/#201), health shelf (#188) are tool/pull surfaces; none add per-turn bytes.
