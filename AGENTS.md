# kvnloo/limitless

A Hermes Agent plugin that reads the owner's wellbeing state and turns it into a short, kind, evidence-labelled
context for the agent. The repo root is the plugin package (`plugin.yaml`, `__init__.py`, `limitless/`).
Read this file and [README.md](README.md) before changing anything here.

This file mirrors the entry for `limitless` in `kvnloo/z0` `registry/components.yaml`. If the two disagree, fix
the registry in `kvnloo/z0` in the same change; do not let this file drift on its own.

## Owns

- Read-only wellbeing state tools (the `limitless_*` tools in `plugin.yaml`) and the evidence envelope they
  return (`limitless/envelope.py`: value, modality, `age_h`, evidence tier; unknown is never "No").
- The `pre_llm_call` state card and its gate, `hook_scope` (`limitless/hook_scope.py`): absent or `domain`,
  `always`, or `off`. Unattended platforms get zero bytes. Interactive sessions only.
- Its own contracts: `send_gate` (`limitless/send_gate.py`), `decision_window` (`limitless/decision_window.py`,
  `limitless/asks.py`), `window_provider.v0` (`limitless/window_provider.py`) and `cron_job_spec.v0`
  (`limitless/cron_spec.py`, pure: it describes jobs and creates none).
- Attention modes (`limitless/modes.py`, `docs/attention-modes.md`): `brainstorm`, `pm`, `copilot`, `focused`,
  or none, kept in `mode.json`. A mode changes one line of the card; it never changes what gets done. Only the
  owner's `/limitless mode` command sets it; no tool does. The chief-of-staff, Feynman and coach behaviours are
  skills and tools in this repo (`skills/`, `limitless/feynman*.py`); focus blocks come from
  `limitless/focus_safe.py` and `limitless/flow_ledger.py`; Sleep mode is read from the phone poller's
  `sleepmode.jsonl` (`limitless/sleepmode.py`, read-only).
- The `out_of_scope` schema (`limitless/out_of_scope.py`): an atomic, 0600 JSONL ledger of provocation concepts
  the owner rejected, so interruptions on them stay suppressed.
- FIT ride import (`limitless/fit_ride.py`, `bin/limitless-import-fit`).
- `limitless-doctor` (`limitless/doctor.py`): a read-only report of this plugin's own inputs and contracts.

### Verdict: intended contract, not shipped

The z0 charter calls for a thin, read-only `verdict.json`: wellbeing holds and the current mode, nothing else.
There is no `verdict.json` in this repo today (grep finds none). Do not describe it as existing, and do not add
it without a schema, a test and a registry update. When it lands, one rule is fixed: authority, approval and
secret blockers always bypass wellbeing holds. A wellbeing hold may delay a nudge. It may never delay or block
an approval, an authority check or a secret guard.

## Not here

These belong to other repos or are being moved out. Do not extend them here; send changes to their owner.

- Message transport: `limitless/push_telegram_relay.py`, `limitless/push_sender.py`, `bin/kevin-push` and the
  sender-reply/confirm jobs. They are migrating to a dedicated Telegram transport plugin. Bug fixes that keep
  production working are fine; new transport features are not.
- Wearable and desktop data collectors (`aw_*`, `open_wearables*`, `screen_collect`, `noop_*`): Limitless reads
  what they write. It does not own collection.
- `apps/form` and the recipes under `limitless/form`: a separate product surface.
- The host cron scheduler. `cron_job_spec.v0` only describes jobs; the host creates and runs them.
- Harness runtime (how Hermes loads plugins and runs hooks).
- The visual taste corpus: `kvnloo/taste-skill` and its data.
- The `attention.json` schema: owned by `kvnloo/glide`. Limitless reads it through `limitless/glide_provider.py`.
- Flow-PID math: owned by `flow-director`. Limitless shows flow evidence; it does not tune the controller.

Before building something new, check `kvnloo/z0` `registry/components.yaml` for who owns it.

## Rules that are tested

- Evidence first: every state answer carries modality and evidence tier. Missing data answers unknown, never No.
- Events, not clock times, in anything the owner reads. Kind by default. No clinical or drug advice. No scores
  or streaks.
- Local-only data. The repo is public: `tests/test_public_hygiene.py` fails on private paths, hostnames,
  tailnet addresses, tokens, chat ids and device serials in any tracked file, including this one.
- The tools are read-only and the coach skill never commits on its own: a write (for example a habit) needs an
  explicit `confirm: true` from the owner in the same turn (see `skills/coach/SKILL.md`).
- A new tool or hook needs an entry in `plugin.yaml`, a test, and a line in `README.md`.

## Develop and test

There is no `pyproject.toml`. The checks are:

- CI (`.github/workflows/tests.yml`, required check `unittest`, listed in `.github/required-checks.txt`):

  ```
  python3 -W error::ResourceWarning -m unittest discover -s tests
  ```

- The z0 registry verify command for this repo: `python3 -I -m unittest discover -s tests`.
- `pytest.ini` points pytest at `limitless/form/tests` only, with `--import-mode=importlib`.

Python 3.9 raises two `tomllib` import errors under `limitless/form/tests`, and six tweet tests skip unless
`FORMCOACH_PRIVATE` is set. Both are known noise, not regressions.

## Working rules

- Branch from `origin/main`, open a PR against `main`, and do not push to `main`. Read recent merged PRs first;
  small, single-purpose PRs with a test are the norm.
- Deployed copies of this plugin live under the Hermes home (`plugins/limitless` and per-profile
  `plugins/limitless`). Treat them as read-only from a checkout. Ship through a merged PR and the owner's
  deploy step, never by editing a deployed copy.
- Do not touch launchd or restart the live gateway from here.
