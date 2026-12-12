# limitless-doctor: which inputs are live, and which tools would answer unknown

`bin/limitless-doctor` is the operator's one read-only check of the configured install before a briefing or a
"done": instead of hand-written probes per feature, one command says, in words, which inputs are live and which
plugin tools would answer unknown, and why.

```
bin/limitless-doctor            # one line per row: name: status: reason
bin/limitless-doctor --json     # the full rows: [{"name", "kind", "status", "reason"}, ...]
bin/limitless-doctor --strict   # the same report; exit 1 when the state dir, an input or the last sync run is not live
```

It reads the same config the plugin reads (`LIMITLESS_CONFIG`, else `~/.config/limitless/config.json`; the state
dir is `LIMITLESS_STATE`, else `"state"` there).

## Rows

| Row | kind | live | stale | missing | off |
|---|---|---|---|---|---|
| `state dir` | state | exists and is readable | | does not exist, or is not readable | |
| `input <name>`, one per name in `inputs.json` | input | recording: within `STALE_H` (the `limitless_status` rule: the snapshot's age plus the input's age) | over the threshold, or reported `down` | no age for it; no `inputs.json` at all is one `inputs` row | |
| `last sync run` | run | the last valid row of `runs.jsonl` is at most `STALE_H` old and did not fail | older, or it failed | no timestamped row | |
| `uptime`, right after the last sync run | source | every input was fresh on at least config `uptime_target` of the last `uptime_days` local days of `runs.jsonl` (the uptime goal met); the reason is `limitless_uptime`'s words, never a count, including when the loop itself stopped (config `loop_gap_limit_s`; these words never change the status, and they come before the unknown reason too) | the goal was not met, even counting every unknown day as fresh | no `runs.jsonl`, no run in the window, fewer than a week of runs that name their stale inputs, or too many unknown days to tell ([uptime-audit.md](uptime-audit.md)) | |
| `delivery`, right after the uptime row | source | north-star row two met as the scorecard measures it (`delivery_audit.goal` over config `push_log`, complaints from config `hermes_db` and `quiet.json`); the reason is `limitless_delivery`'s words, never a count or a reply | the goal was not met (over the push limit, a missed brief, a push with no reply line, a quiet or stop request, or "the last pushes failed to send") | the goal is unknown: an unreadable log, no row this week, unknown wake days, or complaints unknown (no Hermes DB set, or it cannot be read) ([delivery-audit.md](delivery-audit.md)) | no `push_log` set |
| `push sender`, right after the delivery row | source | `ready`: the Hermes profile `bin/kevin-push` sends through (`KEVIN_PUSH_PROFILE`, else the owner's `push via <name>` reply in `push-sender.json` ([push-sender-reply.md](push-sender-reply.md)), else config `push_profile`, else the default) exists (`default`, or its dir under the Hermes home's `profiles/` is live the way `hermes -p` decides it (hermes_constants.py `named_profile_is_live`: the dir exists, holds an identity marker per `named_profile_has_identity` / `_PROFILE_IDENTITY_MARKERS`, and has no tombstone per `named_profile_is_deleted`; `push_sender.is_live`, stats only), the home as `hermes -p` resolves it: `HERMES_HOME`, or its grandparent when it is a `<root>/profiles/<name>` profile home, else `~/.hermes`), has a non-empty `TELEGRAM_BOT_TOKEN`, and has a chat for the target (`KEVIN_PUSH_TO`, else config `push_to`, else the default) ([below](#push-sender-row)); files only, hermes is never run, nothing is sent and no secret value is read | | `the sender profile does not exist` (every send would fail and only be logged; the line reads `push sender: missing: the sender profile does not exist`, the word said once), `the sender profile was deleted; restoring it should bring pushes back` (the same, with a tombstone at `profiles/.deleted/<name>`, even with the dir still beside it), `no Telegram bot token in the sender profile`, `no Telegram chat set for the sender profile`, or `unknown:` no Hermes home is set, it does not exist or cannot be read, the target is not Telegram, or the token may sit in a secret source; never a value, the profile name, the target or a path | |
| `sender candidates`, right after the push sender row | source | `ready: a, b`: the profiles the owner could reply `push via <name>` with (`push_sender.candidates`: `default` and each dir under the Hermes home's `profiles/` that `hermes -p` would resolve: `push_sender.is_live`, so a dir with no identity marker or with a tombstone in `profiles/.deleted/` is skipped), each one `ready` by the `push sender` row's own check for kevin-push's target; then `maybe: c (keeps its token in a secret source)` for those it cannot tell, a maybe that already failed to send left out ([below](#sender-candidates-row)); a maybe the operator settled with `bin/limitless-sender-probe` reads `maybe: c (hermes send lists a Telegram target)` or `c: no Telegram target (checked)` ([below](#settling-an-unknown-sender)) | | only maybes, `maybe: none left (one already failed to send)` (the only maybe was applied and its confirmation failed), or `none can reach Telegram`: no profile is ready or a maybe; `unknown: the Hermes home cannot be read` | no Hermes home is set, or it does not exist |
| `push recovery`, right after the sender candidates row | source | no outage (`no outage: pushes are reaching you`: none open in kevin-push's log, config `push_log`, and none closed within the outage recap's stale window), or pushes are back and the recap was sent or settled (`pushes are back; recap sent`, `pushes are back; settled without a recap`, from `outage-recap.json`) ([below](#push-recovery-row)) | the owner's `push via <name>` reply set the sender (`push-sender.json`) but its confirmation has not been delivered yet (held while Sleep mode was on, failed to send, or not sent yet: kevin-push's log, else `sender-confirm.json`); or pushes are back and the recap waits for the next pass (or the recap is off, or in dry run mode) | `pushes are failing; waiting for a sender reply`, `pushes are failing; your last reply named a profile that cannot reach Telegram` (the newest reply after the outage began was not applied: the profile does not exist, or has no Telegram bot token or no chat), both followed by the profiles the owner can name (waiting for a reply puts `; the sender profile was deleted and can be restored` first when the sender has a tombstone in `profiles/.deleted/`, or ends `; a restore was asked` with no list once the owner's `restore <name>` for it was recorded; then `; ready profiles: a, b`, `; profiles that may reach Telegram: c`, `; no profile left that may reach Telegram (one already failed to send)` or `; no profile can reach Telegram`); `pushes are failing; the profile you named was set but could not send, so it may have no Telegram bot; reply push via another profile` (the reply was applied on an unknown readiness answer and its confirmation failed to send); or `unknown:` no `push_log` set or it cannot be read; never a digit or a path, and no profile name but the candidates' | |
| `push interrupted`, right after the push recovery row | source | `none`: no row of kevin-push's `sent.json` (`~/.local/state/kevin-push`) from the last day is marked `"unknown": true` (no `sent.json`, or one that cannot be read, is none too) | | `a push may have been cut off before it was confirmed`: kevin-push was killed between reserving a send and settling it (OOM kill, reboot), and the next push, under the `sent.json.lock` flock, swapped that row's `pending` mark for `"unknown": true` once it was older than `send_gate.PENDING_UNKNOWN_S` (twice the sender's timeout); the row keeps its cap slot and dedupe key, so the same message is deduped for the rest of the window; never a digit, a title, a body or a key | |
| `critical capped`, right after the push interrupted row | source | `none`: no `cls: critical` row of kevin-push's `log.jsonl` (`~/.local/state/kevin-push`) from the last day has a `how` starting `log (daily cap)` (no log, or lines that cannot be read, are none too) | | `a critical push was dropped by the daily cap`: `send_gate.decide` never caps a critical push (the cap counts only non-critical sends), so such a row means that exemption broke and a critical alert never reached the phone; never a digit, a title or a body | |
| `Sleep mode`, right after the critical capped row | source | the last row of `sleepmode.jsonl` (`LIMITLESS_SLEEPMODE`, else the state dir; the file kevin-push's Sleep hold reads) is `off`, or `on since <age in words>`; an on row adds "the Sleep mode poll is not fresh, so pushes are not held" while `sleepmode-poll.json` is not ok or older than kevin-push's limit (it fails open) | `left on, ignored since the owner was seen up`: the last row is the poller's inferred off row with `left_on`; or `stale: on far longer than a night; pushes are being held`: on longer than `sleepmode.NIGHT_H` with no such row ([below](#sleep-mode-row)) | `unknown:` no file, it cannot be read, no row with a time and an on or off, or the last row is in the future | |
| `glide source`, right after the Sleep mode row | source | `ok:` the attention file Glide writes (`LIMITLESS_GLIDE_ATTENTION`, else config `glide_attention`; env wins, as `GlideProvider.from_config`) is read the way `GlideProvider` reads it at `now`: `ok: focus block running` (a block is running; it wins), `ok: wind-down open` or `ok: wind-down ended` (Glide's `wind_down` event, open until `ended` or `WIND_DOWN_MAX_S` after `started`), or `ok: no wind-down yet` (no usable explicit `wind_down` event; this does not identify the Glide version) ([glide-wind-down-event.md](glide-wind-down-event.md)) | | `not configured: set glide_attention to Glide's <profile>/glide/attention.json` (neither is set, so every Glide window is unknown); `file missing`; `unreadable` (not JSON, not an object, or not a file); never the path or a time | |
| `rides source`, right after the glide source row | source | `last ride <age in words>; sources: <names>`: the one rides file (config `rides_file`, a relative path is in the state dir; exercise-session exports and `bin/limitless-import-fit`'s `carol-fit` rows both land there) holds a valid ride as `StateReader.ride_rows` reads it; the names are the rows' `source` strings, sorted, at most three then `and more`, a name with a digit or a slash shown as `a source` ([rides.md](rides.md)) | | `not configured: set rides_file to the rides export (a relative path is in the state dir)` (so `limitless_rides` and the week's rides line are unknown); `file missing`; `unreadable` (not a file, or it cannot be opened); or `no rides yet` (it reads, but no row is a valid ride); never the path, a time or a digit | |
| `owner beacon`, right after the rides source row, only when `LIMITLESS_OWNER_BEACONS` or config `owner_beacons` is set | source | `last seen <age in words>`: the beacon parses as `{"at": ISO with offset, "v": 1}` and its time is within config `catchup_after_h` (default a day, `catchup.DEFAULT_AFTER_H`) ([owner-beacon.md](owner-beacon.md)) | `last seen <age in words>, past the catch-up threshold (catchup_after_h)`: older than that; an old time only, it never means away by itself | `file missing`; `unreadable`; `not a beacon` (not that shape, no timezone, or too large); or `stamped in the future` (beyond `SKEW_S`). With several beacons the worst sets the status and each is said in order (`first: ...; second: ...`); never the path, a time or a digit | |
| `local labeler`, right after the rides source row (or the owner beacon row) | labeler | `set:` `LIMITLESS_T1_CMD` or config `t1_model_cmd` names a command whose program exists and, for the bundled runner `bin/limitless-t1-local`, its model binary and model file (`LIMITLESS_T1_BIN` / `LIMITLESS_T1_MODEL`, else config `t1_bin` / `t1_model`) exist too; only files are checked, the model is never run. The reason says whether a passing local model check (`bin/limitless-t1-check`) is on file: `set: checked, agrees on most checks` (config `t1_check_file`, at least `t1_min_agreement`), or `set: not checked yet` (no check file set, so none is required) | | `broken:` the command cannot be read, its program does not exist, or the runner's binary or model file is not set or does not exist; the rule labels are used | no local model command set (the default): the rule labels are used; or set with config `t1_check_file` but no passing check on file (`set: not checked yet, ...` or `set: checked, agrees on few checks, below the minimum, ...`): the rule labels are used until one is ([privacy-tiers.md](privacy-tiers.md#local-model-labeler), [the check](privacy-tiers.md#local-model-check)) |
| `tool <name>`, one per tool in `plugin.yaml`, in its order | tool | the tool answers with a value (its evidence tier in words) | it answers, but its evidence tier is stale | `value` is null, or the value is `unknown`: the envelope's own reason | the reason says its input is not set in config, or the feature is off by config (focus guard, breathing link, card dir) |
| `NOOP MCP`, right after the tools | mcp | | | config `noop_mcp` is set but malformed; `refused: t0_tools does not cover its tools`; or set and covered, to be added to the host's `mcp_servers` by hand (the host has no plugin API for it; the doctor cannot see `mcp_servers`) | `noop_mcp` is unset (the default) ([noop-mcp.md](noop-mcp.md)) |
| `cron window provider`, right after the NOOP MCP row | source | Hermes' cron gate gets the plugin's window ([decision-window.md](decision-window.md#hermes-cron-window-provider)): with config `hermes_agent_dir` (the Hermes source checkout) set and its `hermes_cli/plugins_context.py` defining `register_window_provider`, `the window now is <class>`: the host class `window_provider.TO_CRON` maps the plugin's window to (`peak`, `trough`, `anytime`, `wind_down`), or `none, so windowed jobs hold` (asleep, a focus block or unknown); with `hermes_agent_dir` unset, or the dir or that file unreadable, `host support not checked (set hermes_agent_dir); the window now is <class>`. That one file is searched as text: Hermes is never imported or run | | `this Hermes has no cron window provider hook`: that file has no `def register_window_provider`, so the plugin offers nothing and windowed jobs run on Hermes' own rules | config `window_provider` is `false` or `"off"`: `window_provider is off in config` |
| `host job scripts`, right after the cron window provider row | source | `every sending job has its current script`: config `host_scripts_dir` names the dir the operator ran `bin/limitless-cron-spec --scripts` into ([decision-window.md](decision-window.md#creating-the-jobs-on-a-patched-host)), and for every sending job (`cron_spec.scripts()`) its `limitless-<job>.sh` there is exactly `cron_spec.script_body`'s text for this plugin (no newline translation) with an owner-only executable mode (owner read and execute, nothing for group or others; the writer uses `0700`). Other files in the dir are ignored. Each script is read as text: it is never run, written, chmodded or deleted | `some scripts differ from this plugin's: back from nap and week review`: a script's text is not this plugin's (written by an older plugin, so it may run old flags; rerun `--scripts`), its mode is not owner-only executable (`0644`, `0755`, ...), or it is not a readable UTF-8 file | `the host scripts dir does not exist`; or `some scripts are not there: back from nap and week review` (each job by its `jobs.JOB_WORDS` name, in `all_specs` order; when some also differ, `; some scripts differ from this plugin's: ...` follows and the row stays missing); never a path or a digit | `host_scripts_dir` is unset (the default): `no host scripts dir set (config host_scripts_dir)` |
| `host job records`, right after the host job scripts row | source | `every sending job's host record matches`: config `host_jobs_file` names the host's cron jobs file (its `cron/jobs.json`), and `cron_spec.diff_records`, the comparer `bin/limitless-cron-spec --check` uses ([decision-window.md](decision-window.md#creating-the-jobs-on-a-patched-host)), says `ok` for every sending job; the row is live exactly when `--check` would exit 0. Other host jobs are left alone. The file is opened once as text: it is never written or locked, and Hermes is never imported or run | `some host jobs differ from this plugin's: back from nap and MIQ`: a sending job's record differs (window, expiry, interval, script, agent mode or delivery), is paused on the host, cannot be read, or more than one host job has its name; `a host job the plugin no longer has` (a `limitless-` host job no payload names); `a host job record with no name to read`. Run `--check` for each job's verdict; the fix stays with the operator | `the host jobs file is not there`; `the host jobs file cannot be read as a jobs file` (not JSON, not UTF-8, a dir, no permission, or not one of the shapes the host loads); or `some jobs are not on the host: back from nap and week review` (each job by its `jobs.JOB_WORDS` name, in `all_specs` order; when some also differ, `; some host jobs differ from this plugin's: ...` follows and the row stays missing); never a path, a digit or a host job's own name | `host_jobs_file` is unset (the default): `no host jobs file set (config host_jobs_file)` |
| `desktop AW`, after the host job records row | source | config `desktop_aw_url` (or `desktop_aw_export`) is set and shows active app time within `STALE_H`, its age in words | it answers with no active app time in that time | `unreachable:` it does not answer, or what it sends cannot be used (no window bucket, no afk bucket, not ActivityWatch data); the plain reason | neither is set (the default); nothing is called ([desktop-aw.md](desktop-aw.md)) |
| `feed reflex`, after the desktop AW row | source | config `feed_apps` and `aw_db` are set and the last week has enough unlocks to say (`feed_reflex_min_unlocks`); never the words it would say | | `unknown:` no readable DB, no unlock, or too few unlocks; the plain reason | `feed_apps` is not set (the default) ([feed-reflex.md](feed-reflex.md)) |
| `apps lists`, after the feed reflex row | source | the work-app or feed-app list is set; the reason says, per list, "set from the environment", "set from config" or "set from a reply" (`apps.json`), or "not set"; never an app name | | | neither list is set (the default) ([apps-ingest.md](apps-ingest.md)) |
| `apps ask`, after the apps lists row | source | config `apps_ask` is on (the default); the reason starts with "waiting" (the next wake brief proposes the lists), "told recently" (asked in a delivered brief less than a week ago, `apps-ask.json`) or "not needed" (a list is set); never an app name | | | `apps_ask` is `off` ([apps-ask.md](apps-ask.md)) |
| `job apps ingest`, after the apps ask row | job | config `apps_ingest` is `dry_run` or `write`, a Hermes DB is set (config `hermes_db`) and the job ran after the newest sync run; the reason says the mode, when it ran and what it did ("wrote the app lists", "would write the app lists", "no new apps reply"; `apps-ingest.json`), never an app name | | on, but no Hermes DB is set, no sync run yet, or a sync it has not run after yet (`limitless-jobs --ingest` or `--send` runs it) | `apps_ingest` is `off` (the default) ([apps-ingest.md](apps-ingest.md#as-an-event-job)) |
| `sleep coverage`, after the context packet's row and just before the two wearable export rows | source | the wearable recorded sleep (config `sleep_file`, demo rows dropped) on at least config `sleep_coverage_target` of the last `sleep_coverage_days` local nights (the wearable goal met); the reason is `limitless_sleep_coverage`'s words, never a count | the goal was not met, even counting every unknown night as wearable | the sleep file is missing or unreadable, no night has any data, fewer than a week of nights are known, or too many nights have no data to tell ([sleep-coverage.md](sleep-coverage.md)) | no `sleep_file` set |
| `ranked ledger`, after the apps ingest row | source | `$LIMITLESS_RANKED_LEDGER` or config `ranked_ledger` names a ledger with valid rows; the reason is "rows read: " and scorecard row ten's own words ("some of the ranked items verified or dropped by the owner"), plus "some lines could not be read and were skipped" when a line was torn or another shape; never an id, evidence text or a count | | `broken:` the ledger is missing or cannot be read, or has no valid rows ([ranked-ledger.md](ranked-ledger.md)) | no ranked ledger set (the default) |
| `job ranked ingest`, after the ranked ledger row | job | config `ranked_ingest` is `dry_run` or `write` and the job ran after the newest sync run; the reason says the mode, when it ran and its result in words ("appended owner drop rows", "would append owner drop rows", "no owner drop to append", "no new owner message"; `ranked-ingest.json`), never an id | on, but no sync run yet, or a sync it has not run after yet (`limitless-jobs --ingest` or `--send` runs it) | `broken:` on, but no ranked ledger or no Hermes DB is set, or the ledger is missing or cannot be read | `ranked_ingest` is `off` (the default) ([ranked-ledger.md](ranked-ledger.md#as-an-event-job)) |
| `job sender ingest`, after the ranked ingest row | job | config `sender_ingest` is `dry_run` or `write`, a Hermes DB is set (config `hermes_db`) and the job ran after the newest sync run; the reason says the mode, when it ran and what it did ("set the sender profile from your reply", "would set the sender profile from your reply", "that sender profile does not exist: nothing changed", "your reply named a profile with no Telegram bot, so it was not applied", "your reply named a profile with no Telegram chat to send to, so it was not applied", "no new sender reply"; `push-sender-ingest.json`), plus "KEVIN_PUSH_PROFILE is set and still wins" when it is, and "pushes are failing; your last reply named a profile that cannot reach Telegram" while the push outage is open and the owner's last reply was refused; never the profile name | on, but no Hermes DB is set, no sync run yet, or a sync it has not run after yet (`limitless-jobs --ingest` or `--send` runs it) | | `sender_ingest` is `off` (the default) ([push-sender-reply.md](push-sender-reply.md)) |
| `job FIT import`, after the sender ingest row | job | config `fit_ingest` is `dry_run` or `write`, config `fit_drop_dir` names a folder that exists and the job ran after the newest sync run; the reason starts with `dry run` or `write`, then when the last pass ran and what it did in words ("added two rides", "would add one ride", "nothing new", "skipped one file: not a bike ride", "more files wait for the next pass"; `fit-ingest.json`), never a path, a file name or a number from a ride | on, but no drop folder set, no sync run yet, or a sync it has not run after yet (`limitless-jobs --ingest` or `--send` runs it) | the drop folder is set but does not exist | `fit_ingest` is `off` (the default) ([carol-fit-import.md](carol-fit-import.md#drop-folder)) |
| `job sender confirmation`, after the FIT import row | job | config `sender_confirm` is `dry_run` or `write`; the confirmation's own delivery result in kevin-push's log (config `push_log`), else its mark `sender-confirm.json`: "the new sender reached you" (with when, in words), "waits" (Sleep mode held it), "waiting" (the next pass sends it: `limitless-jobs --ingest --confirm` or `--send` sends it), "not proven" (dropped) or "no sender change to confirm", then the mode; never the profile name | | the confirmation's send failed: "the new sender did not reach you" | `sender_confirm` is `off` (the default) ([sender-confirm.md](sender-confirm.md)) |
| `job voice MIQ`, after the sender confirmation row | job | config `voice_miq` is `dry_run` or `write` and config `voice_miq_sessions` names a dir that exists; the reason says the mode and when the last spoken MIQ answer was captured (`voice-miq.json`) | | on, but `voice_miq_sessions` is unset or the dir does not exist | `voice_miq` is `off` (the default) ([voice-miq.md](voice-miq.md)) |
| `job outage recap`, after the voice MIQ row | job | config `outage_recap` is `dry_run` or `write` and config `push_log` is set; the reason is "outage recap: waiting" (pushes are still failing, or they came back and the next pass sends the recap), "told" (with when, in words) or "nothing to recap", then the mode | | on, but `push_log` is unset | `outage_recap` is `off` (the default) ([outage-recap.md](outage-recap.md)) |
| `Sleep mode source`, after the outage recap row | source | the last `sleepmode.jsonl` row was written by the phone's push (`push`, `bin/limitless-sleep-ingest`) or by `limitless-sync` (`poller`) | | no readable Sleep mode row (`unknown`) | ([night-autonomy.md](night-autonomy.md)) |
| `export context packet`, after the Sleep mode source row | export | config `context_packet_path` is set and the packet there was written (`limitless-context-packet --write`) within `STALE_H` by its own `generated_at` | set but not written yet; older than `STALE_H`; or the file is not a `limitless.context/1` packet | | `context_packet_path` is unset (the default) ([context-packet.md](context-packet.md)) |
| `export Open Wearables`, before the NOOP job | export | config `open_wearables_export` is `dry_run` or `write` and the last `limitless-ow-export` run read the server within `STALE_H` (`open-wearables.json`) | on but it has not run yet; its last good run is older; or `failing:` its last run could not read the server or write the sleep file (the plain reason) | | `open_wearables_export` is `off` (the default) ([open-wearables.md](open-wearables.md)) |
| `job NOOP export`, last | job | config `noop_export` is `dry_run` or `write` and the export ran after the newest sync that copied the NOOP database, and exported (`noop-export.json`) | a sync copied the NOOP database and it has not run after it yet; no sync has copied it yet; or its last run found nothing to export (the plain reason) or could not write a file | | `noop_export` is `off` (the default) ([noop-export.md](noop-export.md)) |
| `verdict`, last | source | verdict.json (`limitless.verdict.v0`) in the state dir is present, valid and younger than its `ttl_seconds` (`fresh`) | missing, corrupt or stale: no fresh verdict; readers fail open to no hold | | never an error: not counted by `--strict` |

The thresholds are the plugin's own (`envelope.STALE_H`, the one `limitless_status` and the labeler use); the
doctor adds none. A tool row comes from calling that tool's plugin function with `{}` the way its handler does
(`tools.labeled`, then `tier_audit.audit_result`). A tool that needs arguments (`limitless_capture`) says so in
front of its reason. A tool that raises is `missing` with the exception's type only, never its message.

## Sleep mode row

kevin-push holds every non-critical push while the last row of `sleepmode.jsonl` says on and the poll
heartbeat next to it (`sleepmode-poll.json`) is ok and fresh; a stale poll fails open and nothing is held. The
poller that writes the file closes a phone Sleep rule left on far longer than a night once the owner is seen up,
with an inferred off row `{"on": false, "inferred": "Sleep left on, owner up", "left_on": "<rule id>"}`, and
ignores that rule after; newer on rows also carry `"rule"`. The `Sleep mode` row reads the same file
(`LIMITLESS_SLEEPMODE`, else the state dir) and says which case holds, in words only (no clock time, no digit,
never the rule id or a path):

- `off`: the last row is a plain off row (old rows without `rule` or `left_on` read the same).
- `on since <age in words>`: counted from the first on row of the current activation; plus "the Sleep mode poll
  is not fresh, so pushes are not held" when kevin-push would fail open.
- `left on, ignored since the owner was seen up` (stale): the last row is the poller's inferred off row with
  `left_on`. Pushes go out; the phone rule is still on and no longer means sleep.
- `stale: on far longer than a night; pushes are being held`: on for longer than `sleepmode.NIGHT_H` (sixteen
  hours, the longest one night keeps Sleep mode on) with no `left_on` row yet. With a poll that is not fresh it
  says pushes are not held instead.
- `unknown: <reason>` (missing): no file, it cannot be read, no row with a time and an on or off, or the last
  row is in the future.

The delivery audit uses the same `left_on` rows to tell a brief held by a night from one held while Sleep mode
was left on ([delivery-audit.md](delivery-audit.md#why-a-wake-brief-was-missed)).

The real output of `python3 -I scripts/sleep_mode_doctor_example.py` (made-up files, a fixed clock, UTC):

```text
# a night that ended (old rows: no rule, no left_on)
Sleep mode: live: off
# on since a nap began, poll fresh
Sleep mode: live: on since about three hours ago
# the same, but the poll stopped
Sleep mode: live: on since about three hours ago; the Sleep mode poll is not fresh, so pushes are not held
# a rule left on, not closed yet
Sleep mode: stale: stale: on far longer than a night; pushes are being held
# the poller closed it once the owner was seen up
Sleep mode: stale: left on, ignored since the owner was seen up
# no sleepmode.jsonl at all
Sleep mode: missing: unknown: no Sleep mode file in the state dir
```

## Push sender row

`bin/kevin-push` delivers with `hermes -p <profile> send --to <target>`. The `push sender` row says, from the
profile's files alone, whether that pick can work before the first real push (`push_sender.readiness`):

- `missing: the sender profile does not exist`: the profile is not `default` and is not live under `profiles/`.
  Live is Hermes' own rule, the one `hermes -p` asks (hermes_cli/profiles.py `resolve_profile_env` calls
  hermes_constants.py `named_profile_is_live`): `<Hermes home>/profiles/<name>` is a dir, it holds an identity
  marker (`named_profile_has_identity`: one of `_PROFILE_IDENTITY_MARKERS`, `config.yaml`, `.env`, `SOUL.md`,
  `profile.yaml`, `auth.json` or `state.db`, is a file or a symlink; an empty one counts), and it has no tombstone
  (`named_profile_is_deleted`). `push_sender.is_live` checks the same from stats alone: no file is opened, no
  secret is read, hermes is never run. A dir with no marker (what cron or log side effects leave behind) is
  missing, with these same words.
- `missing: the sender profile was deleted; restoring it should bring pushes back`: the same, and `hermes profile
  delete` left its tombstone at `profiles/.deleted/<name>` (the marker file `mark_named_profile_deleted` writes and
  `clear_named_profile_deleted` removes; `push_sender.tombstoned`: presence only, nothing in it is opened).
  Restoring that profile is the simplest fix. A dir still standing beside its tombstone is deleted too, not live:
  `hermes -p` refuses it.
- `no Telegram bot token in the sender profile`: no non-empty `TELEGRAM_BOT_TOKEN` in the profile's `.env`, in
  the environment, as a top-level key of its `config.yaml`, or as `platforms.telegram.token` there. Only
  whether the key is present and non-empty is read; the value never leaves the check.
- `no Telegram chat set for the sender profile`: a bare `telegram` target goes to the profile's home channel,
  and there is no non-empty `TELEGRAM_HOME_CHANNEL` (`.env`, environment or `config.yaml`) and no
  `platforms.telegram.home_channel.chat_id`; or the target names a chat (`telegram:<name>`) that neither the
  profile's `channel_directory.json` nor its `channel_aliases.json` has. A chat id or an `@username` target is
  its own chat. A person who never sent the bot `/start` shows up here.
- `unknown: ...`: what `push_sender.check` cannot tell (no Hermes home, or it does not exist or cannot be read),
  a target on another platform, a `config.yaml` with a `secrets:` source that may hold the token, or profile
  files that cannot be read.
- `ready`: none of the above.

This mirrors how `hermes send` reads a profile (NousResearch/hermes-agent: `hermes_cli/send_cmd.py`,
`gateway/outbound/send.py` and `targets.py`, `gateway/channel_directory.py`,
`plugins/platforms/telegram/gateway_env.py`). It is report-only: kevin-push's own preflight still asks
`push_sender.check` and skips a send only when the profile does not exist, so a wrong answer here can never
block a real send. The row is live only when `ready`; every other answer is missing.

With config `push_telegram_chat_id` set, kevin-push uses the send-only Telegram relay instead and this row
reports it: `live: set: send-only Telegram relay`, or `missing: send-only Telegram relay needs a private numeric
chat id` / `needs an owner-only bot token file` (`~/.local/state/kevin-push/bot-token`, regular, `0600`, this
user's; stats only, the token is never opened) ([push-telegram-relay.md](push-telegram-relay.md)).

The real output of `python3 -I scripts/push_sender_readiness_example.py` (a made-up Hermes home, made-up
profiles, a made-up token that is never printed):

```text
# a bot token and a home channel; push_to "telegram"
push sender: live: ready
# a profile with no .env at all
push sender: missing: no Telegram bot token in the sender profile
# a bot token, no home channel; push_to "telegram"
push sender: missing: no Telegram chat set for the sender profile
# a bot token; push_to names a chat its channel directory has
push sender: live: ready
# a bot token; push_to names a chat its channel directory lacks
push sender: missing: no Telegram chat set for the sender profile
# a profile that does not exist
push sender: missing: the sender profile does not exist
# a profile Hermes deleted (profiles/.deleted/sender-old)
push sender: missing: the sender profile was deleted; restoring it should bring pushes back
# a target on another platform
push sender: missing: unknown: the send target is not a Telegram chat
```

## Sender candidates row

While pushes fail because the sender profile is gone, the owner is asked to reply `push via <name>` with a profile
that has a Telegram bot. The `sender candidates` row names the ones that qualify (`push_sender.candidates`), from
files alone:

- Which profiles: `default` (the Hermes home itself) and each dir under `<Hermes home>/profiles/` whose name
  `hermes -p` resolves (lowercase letters, digits, `-` and `_`) and that is live by Hermes' rule
  (`push_sender.is_live`, hermes_constants.py `named_profile_is_live`). A dir with no identity marker
  (`named_profile_has_identity`) and a profile `hermes profile delete` left a tombstone for
  (`profiles/.deleted/<name>`, `named_profile_is_deleted`) are skipped, as `hermes -p` refuses both; so is one
  whose files cannot be stat'ed.
- Each one gets the `push sender` row's own answer (`push_sender.readiness`) as if it were the sender, for
  kevin-push's target: the same `.env`, `config.yaml` and channel directory reads, presence only.
- `ready: a, b` lists the ready ones (live). `maybe: c (why)` lists the ones it cannot tell, grouped by why:
  `keeps its token in a secret source`, `the send target is not a Telegram chat`, `its files cannot be read`. A
  `maybe` reply is still applied by the sender ingest; a profile with no token or no chat is not listed (the
  ingest would refuse it). `none can reach Telegram` (missing) when no profile is ready or a maybe; only maybes
  is missing too.
- A maybe that already failed to send is not offered again: when the reply in `push-sender.json` was applied on
  an `unknown:` answer (the sender ingest mark's `applied_unknown`) and its one confirmation then failed to send
  (kevin-push's log, else `sender-confirm.json`), that profile is left out of the maybes
  (`push_recovery.proven_failed`, the same condition as the push recovery row's "may have no Telegram bot"
  stage). When no maybe is left the row says `maybe: none left (one already failed to send)`; a ready profile is
  still listed before it. Nothing new is stored: the name is the one `push-sender.json` already holds, and the
  flag is the mark's. A later applied reply (a `ready` one drops the flag) brings it back.
- Off when no Hermes home is set or it does not exist; `unknown: the Hermes home cannot be read` is missing.

This is the one row that names profiles: they are the owner's own labels, not secrets. A name with a digit is
never printed, only counted (`one more whose name holds a digit`); never a value, a path, a host or the target.
It never runs hermes or any process and never reads a secret value. Report-only: nothing gates on it. Kind
`source`: `--strict` never counts it.

The same names close the `push recovery` row's words while the owner must reply (below): `; ready profiles: a,
b`, else `; profiles that may reach Telegram: c` (a maybe that already failed to send left out), else `; no
profile left that may reach Telegram (one already failed to send)` when that was the only one, else `; no profile
can reach Telegram`; nothing is added when no Hermes home is known. While waiting for a reply, `; the sender
profile was deleted and can be restored` comes before that list when the sender has a tombstone in
`profiles/.deleted/` (`push_sender.tombstoned`). Once the owner replied `restore <name>` for that sender and the
sender ingest recorded it (`restore-request.json`, at or after the outage's first failed row, the sender still
tombstoned), the waiting words end `pushes are failing; waiting for a sender reply; a restore was asked` instead of
that tail and the list ([push-sender-reply.md](push-sender-reply.md#a-restore-reply)); when the profile is live
again the request is stale and the words are as before. The `job sender ingest` row keeps only the bare refusal
words, and says `recorded your restore request; the operator restores the profile` on the pass that recorded one.

The real output of `python3 -I scripts/sender_candidates_example.py` (a made-up Hermes home, made-up profiles, a
made-up token that is never printed):

```text
# alpha and beta have a bot token and a home channel; gamma has no token; default has none
sender candidates: live: ready: alpha, beta
# delta keeps its token in a secret source
sender candidates: live: ready: alpha, beta; maybe: delta (keeps its token in a secret source)
# epsilon is ready but deleted (profiles/.deleted/epsilon): skipped
sender candidates: live: ready: alpha, beta; maybe: delta (keeps its token in a secret source)
# a Hermes home where no profile has a bot token
sender candidates: missing: none can reach Telegram
# HERMES_HOME names a dir that does not exist
sender candidates: off: the Hermes home does not exist
# two pushes failed in a row; no reply yet
push recovery: missing: pushes are failing; waiting for a sender reply; ready profiles: alpha, beta
# the same, on the Hermes home where no profile has a bot token
push recovery: missing: pushes are failing; waiting for a sender reply; no profile can reach Telegram
# the first Hermes home, where the sender profile was deleted (profiles/.deleted/gone)
push recovery: missing: pushes are failing; waiting for a sender reply; the sender profile was deleted and can be restored; ready profiles: alpha, beta
```

## Settling an unknown sender

A profile whose `config.yaml` has a `secrets:` source stays a maybe (`keeps its token in a secret source`): files
alone cannot tell whether it has a Telegram bot. The operator can ask Hermes itself, once, by hand:

```text
bin/limitless-sender-probe            # dry run: prints one verdict per unknown candidate, writes nothing
bin/limitless-sender-probe --write    # the same, and saves sender-probe.json in the state dir
```

For each candidate whose answer starts with `unknown:` (never a ready, botless, chatless or missing one) it runs
`hermes -p <name> send --list telegram` (config `hermes_bin`, default `hermes` on PATH; the current env; fifteen
seconds at most). That command only lists targets; nothing is sent. The verdict is words only: `no targets`
(Hermes' `no targets found for platform 'telegram'`, exit 1), `targets found` (a `telegram:` listing, exit 0), or
`unknown: the check failed` (a timeout, another exit, no binary). Hermes' output is never printed or stored.
`--write` keeps each verdict with the profile's `config.yaml` / `.env` mtimes (atomic, 0600); a failed check
leaves the old entry alone. No job or timer runs it.
A failed check prints its reason in words after the verdict: `hermes was not found (set hermes_bin in the config)`
(no binary or not executable, e.g. `hermes` off a non-login shell's PATH: set config `hermes_bin` to its full
path), `hermes took too long`, or `hermes exited with an unexpected answer`; the stored verdict stays the same.

While those files are unchanged, `push_sender.candidates` reads the record: `no targets` makes the profile `no
Telegram target: hermes send found none` (not a maybe, not ready), so this row names it last as `<name>: no
Telegram target (checked)` and the push recovery words stop offering it (`; no profile can reach Telegram` when it
was the only one); `targets found` keeps it a maybe as `hermes send lists a Telegram target` (the token can still
fail). Touch either file, or drop the record, and every word is as before. A run with a stand-in `hermes` that
prints Hermes' own lines (made-up home; `default` has no target, `delta` lists one):

```text
sender candidates: missing: maybe: default, delta (keep their tokens in a secret source)
$ limitless-sender-probe --write
default: no targets
delta: targets found
saved
sender candidates: missing: maybe: delta (hermes send lists a Telegram target); default: no Telegram target (checked)
```

## Push recovery row

During a push outage the recovery runs in stages across several `limitless-jobs --ingest --confirm` passes:
pushes fail and the owner is asked to reply `push via <name>`; the sender ingest applies the reply
(`push-sender.json`); the sender confirmation goes out once through the new sender (its row in kevin-push's
log, else `sender-confirm.json`); the outage recap goes out a pass later, or is settled without one
(`outage-recap.json`). The `push recovery` row reads those files and names the one stage that holds
(`push_recovery.stage`), so nobody has to read four files:

- `no outage: pushes are reaching you` (live): no outage is open (`outage_recap.outage`: two or more failed
  sends in a row with no delivery after), and none closed within the recap's stale window.
- `pushes are failing; waiting for a sender reply` (missing): an outage is open and no reply set the sender
  after it began. This and the refusal below go on with the profiles the owner can name
  ([sender candidates](#sender-candidates-row)): `; ready profiles: a, b`, else `; profiles that may reach
  Telegram: c`, else `; no profile left that may reach Telegram (one already failed to send)`, else `; no profile
  can reach Telegram`. A maybe already proven unable to send is not named again (below).
- `pushes are failing; waiting for a sender reply; a restore was asked` (missing): the same, while the sender
  Hermes deleted is still tombstoned and the owner's `restore <name>` for it, recorded by the sender ingest in
  `restore-request.json`, came at or after the outage began
  ([push-sender-reply.md](push-sender-reply.md#a-restore-reply)). The restore is the operator's; the plugin never
  does it. A live profile again makes the request stale and the words above come back unchanged.
- `pushes are failing; your last reply named a profile that cannot reach Telegram` (missing): an outage is open
  and the owner's newest `push via <name>` reply after it began was not applied, because the profile does not
  exist or has no Telegram bot token or no chat (the sender ingest mark's `refused_at`, newer than any applied
  reply). A good reply after it moves the stage on.
- `pushes are failing; the profile you named was set but could not send, so it may have no Telegram bot; reply
  push via another profile` (missing): an outage is open, the reply was applied although the sender ingest could
  not tell whether that profile has a bot (an `unknown:` readiness answer, e.g. a secret source; the ingest mark's
  `applied_unknown`), and the confirmation's own send failed. Held by Sleep mode or not sent yet keeps the stale
  words below; a reply applied on a `ready` answer that fails keeps them too. A later applied reply moves the
  stage on. The state card's outage line says the same (push_reach).
- `sender set from your reply; the confirmation has not been delivered yet (...)` (stale): `held while Sleep
  mode was on`, `failed to send`, `not sent yet`, or `the confirmation is off` (config `sender_confirm`).
- `pushes are back; the recap waits for the next pass` (stale), or `the recap is off` / `the recap is in dry
  run mode` from config `outage_recap`.
- `pushes are back; recap sent` or `pushes are back; settled without a recap` (live).
- `unknown: no push log set (config push_log)` or `unknown: the push log could not be read` (missing): never a
  guess.

It only reads: no file is written, nothing is sent and no process is started. Words only: never a digit, a
time stamp or a path, and no profile name but the candidates' named after the two reply stages. Kind `source`:
`--strict` never counts it.

The real output of `python3 -I scripts/push_recovery_example.py` (a made-up state dir, made-up log rows, a
made-up profile name that is never printed):

```text
# pushes reach the owner
push recovery: live: no outage: pushes are reaching you
# two pushes failed in a row; no reply yet
push recovery: missing: pushes are failing; waiting for a sender reply
# the reply named a profile with no Telegram bot, so the sender ingest did not apply it
push recovery: missing: pushes are failing; your last reply named a profile that cannot reach Telegram
# the reply set the sender; the next pass sends the confirmation
push recovery: stale: sender set from your reply; the confirmation has not been delivered yet (not sent yet)
# Sleep mode held the confirmation
push recovery: stale: sender set from your reply; the confirmation has not been delivered yet (held while Sleep mode was on)
# the confirmation failed to send
push recovery: stale: sender set from your reply; the confirmation has not been delivered yet (failed to send)
# the same, but the reply was applied on an unknown readiness answer (a secret source)
push recovery: missing: pushes are failing; the profile you named was set but could not send, so it may have no Telegram bot; reply push via another profile
# the confirmation was delivered; the recap waits a pass
push recovery: stale: pushes are back; the recap waits for the next pass
# the same, config outage_recap off
push recovery: stale: pushes are back; the recap is off
# the recap was sent
push recovery: live: pushes are back; recap sent
# no push_log set
push recovery: missing: unknown: no push log set (config push_log)
```

## What it never does

- It never writes: not a state file, not a capture, not a card file (`limitless_card_view` is called with
  `write=False`: rendered only) and not an audit line (the tool calls run inside `tier_audit.held`, which pauses
  the audit log; a digit is still blocked). A test runs the whole report on a synthetic state dir and checks
  every file's mtime and bytes.
- It never sends, never pushes and never starts a job. The `push sender` row never runs hermes: it only reads
  the profile's files for whether a key is there, never a secret value (a test fails if any process is
  started, and another if a token value appears in the report).
- It never runs the local T1 model: the `local labeler` row only checks that files exist and reads the saved
  check words, and the tool rows label with the rules only (`labeler.rules_only`), even when `t1_model_cmd` is
  set. The local model check runs only when `bin/limitless-t1-check` is called.
- A tool's value is never printed: only the status and a reason in words. Every number in a reason becomes
  "a number", so no line holds a digit, even under the person's raw opt-in (`LIMITLESS_RAW_IN_PROMPT=1`). A test
  plants obvious raw numbers in a synthetic state and checks that none of them appear, in text or `--json`.
- Exit 0 always: it is a report, not a gate. Only `--strict` exits 1, and only for a state dir, input or last
  sync run row that is not live; tool, job, export and MCP rows never fail it.

## Example (synthetic)

The real output of `python3 -I scripts/doctor_example.py`: the synthetic fixture state
(`tests/fixtures/state`: six inputs, one down, a sync run log) plus a made-up idea ledger and a made-up Hermes
home that holds the default sender profile with a made-up bot token and a made-up chat, at the fixture
clock. Last, the uptime row over a synthetic `runs.jsonl` where the loop stopped for two days this week while
only the newest runs name their inputs: the stop is said before the unknown reason, and the row stays missing.

```text
$ limitless-doctor
state dir: live: the state dir exists and is readable
input activitywatch: live: recording: updated within the last day
input anki: stale: not recording: no update for over a day
input bike: stale: not recording: the sync reports it down
input phone: live: recording: updated within the last day
input scale: stale: not recording: no update for over a day
input wearable: live: recording: updated within the last day
last sync run: live: the last sync run was about an hour ago and finished ok
uptime: missing: fewer than a week of sync runs name their stale inputs
delivery: off: no push log set (config push_log)
push sender: live: ready
sender candidates: live: ready: intake
push recovery: missing: unknown: no push log set (config push_log)
push interrupted: live: none
critical capped: live: none
Sleep mode: live: off
glide source: missing: not configured: set glide_attention to Glide's <profile>/glide/attention.json
rides source: missing: not configured: set rides_file to the rides export (a relative path is in the state dir)
local labeler: off: no local model command set, so the rule labels are used
tool limitless_status: live: answers from direct evidence
tool limitless_state: live: answers from a proxy
tool limitless_window: live: answers from a proxy
tool limitless_habit: live: answers from direct evidence
tool limitless_habit_next: live: answers, with nothing measured behind it yet
tool limitless_skill_tree: live: answers, with nothing measured behind it yet
tool limitless_scorecard: off: no scorecard path: set LIMITLESS_SCORECARD or "scorecard" in config.json
tool limitless_capture: missing: needs its arguments: empty capture: nothing recorded
tool limitless_meal_draft: missing: nothing drafted: say what was eaten
tool limitless_catchup: off: no owner session DBs or beacons: set LIMITLESS_OWNER_DBS or LIMITLESS_OWNER_BEACONS (config "owner_dbs" or "owner_beacons")
tool limitless_body: off: no body file: set "body_file" in config.json
tool limitless_overnight: off: no work queue: set "work_queue_dir" in config.json
tool limitless_rides: off: no rides file: set "rides_file" in config.json
tool limitless_anki: off: no Anki collection set
tool limitless_sleep: missing: no sleep data: no wearable file (set "sleep_file" in config.json) and no phone screen events
tool limitless_sleep_debt: missing: no sleep data: no wearable file (set "sleep_file" in config.json) and no phone screen events
tool limitless_sleep_coverage: off: no wearable sleep file: set "sleep_file" in config.json
tool limitless_loop: missing: no week decided yet: no loop row
tool limitless_experiment: live: answers, with nothing measured behind it yet
tool limitless_naps: live: answers from a proxy
tool limitless_outages: live: answers from direct evidence
tool limitless_presleep_hr: off: no pre-sleep heart-rate file: set "presleep_hr_file" in config.json
tool limitless_breathing: off: no breathing link set (config wind_down_breathing_link)
tool limitless_quiet: stale: answers, but its evidence is stale or of unknown age
tool limitless_autonomy: live: answers from direct evidence
tool limitless_night_queue: live: answers from direct evidence
tool limitless_meal: live: answers from a proxy
tool limitless_blocks: missing: focus blocks unknown: no readable ActivityWatch DB (aw_db)
tool limitless_flow_metrics: missing: flow metrics unknown: no readable ActivityWatch DB (aw_db)
tool limitless_flow_ledger: off: flow ledger unknown: no work apps set (flow_work_apps)
tool limitless_feed_reflex: off: feed reflex unknown: no feed apps set (config feed_apps)
tool limitless_app_candidates: off: app candidates unknown: no ActivityWatch source set (aw_db, desktop_aw_url or desktop_aw_export)
tool limitless_ideas: stale: answers, but its evidence is stale or of unknown age
tool limitless_health_run: off: no health package is installed and enabled
tool limitless_delivery: off: no push log set (config push_log)
tool limitless_missed_brief: off: no push log set (config push_log), so a missed brief cannot be told
tool limitless_uptime: missing: fewer than a week of sync runs name their stale inputs
tool limitless_phase: live: answers from a proxy
tool limitless_explain_back: stale: answers, but its evidence is stale or of unknown age
tool limitless_feynman: off: the Feynman prompts are off (config feynman_topics)
tool limitless_propose: live: answers, with nothing measured behind it yet
tool limitless_priorities: live: answers, with nothing measured behind it yet
tool limitless_palace: off: no memory palace link set (config palace_link)
tool limitless_schedule: live: answers from direct evidence
tool limitless_card_view: off: no card dir set (config card_dir): the card is rendered only
tool limitless_focus_safe: off: the focus guard is off (config focus_safe)
tool limitless_result_tier: off: no health tools listed (config t0_tools)
tool limitless_now: live: answers from a proxy
tool limitless_predict: live: answers from a proxy
tool limitless_predict_feedback: live: answers from a proxy
NOOP MCP: off: no noop_mcp set
cron window provider: live: host support not checked (set hermes_agent_dir); the window now is peak
host job scripts: off: no host scripts dir set (config host_scripts_dir)
host job records: off: no host jobs file set (config host_jobs_file)
desktop AW: off: desktop ActivityWatch is not set (desktop_aw_url or desktop_aw_export)
feed reflex: off: no feed apps set (config feed_apps)
apps lists: off: no work apps or feed apps set (config flow_work_apps, feed_apps, or a reply)
apps ask: live: waiting: the next wake brief proposes the app lists once app time names a work or feed app
job apps ingest: off: the apps ingest job is off (config apps_ingest)
ranked ledger: off: no ranked ledger set (LIMITLESS_RANKED_LEDGER or config "ranked_ledger")
job ranked ingest: off: the ranked ingest job is off (config ranked_ingest)
job sender ingest: off: the sender ingest job is off (config sender_ingest)
job FIT import: off: the FIT import is off (config fit_ingest)
job sender confirmation: off: sender confirmation: off (config sender_confirm)
job voice MIQ: off: the voice MIQ is off (config voice_miq)
job outage recap: off: outage recap: off (config outage_recap)
Sleep mode source: live: poller
export context packet: off: the context packet is not written (config context_packet_path)
sleep coverage: off: no wearable sleep file: set "sleep_file" in config.json
export Open Wearables: off: the Open Wearables export is off (config open_wearables_export)
job NOOP export: off: the NOOP export job is off (config noop_export)
verdict: missing: no fresh verdict: readers fail open to no hold
$ limitless-doctor --strict > /dev/null; echo $?
1
$ limitless-doctor | grep '^uptime'   # the loop stopped for two days; only the newest runs name inputs
uptime: missing: the loop stopped once this week for over a day; fewer than a week of sync runs name their stale inputs
```
