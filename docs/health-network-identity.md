# Health network identity, per-profile encryption and the sandboxed `health` agent

Status: spec, nothing here is built yet. Each section names the ticket that builds it.

The goal is a health app where each person has their own profile, their data stays encrypted on their own phone,
it syncs to a self-hosted [Open Wearables](https://github.com/the-momentum/open-wearables) (OW) server and the
Limitless protocol, and the agent that reads it runs only on small local models. A cloud model is opt-in, one
request at a time, and sees only anonymized coarse labels.

Every claim below carries one truth label, the same five the Blueprint thesis uses:
**SHIPPED**, **WORKING-PRIVATE**, **PROTOTYPE**, **RESEARCH**, **VISION**.

## 0. Where this sits in the loop

The Blueprint loop is goal, observe, model, hypothesize, connect experts and agents, intervene, measure, verify,
learn. Sports are the first proving ground, and open REHIT is the first loop.

| Loop step | Component | Label today |
|---|---|---|
| goal | a profile's chosen habit or ride plan (`limitless_habit`, the REHIT protocol) | SHIPPED (plugin), PROTOTYPE (app) |
| observe | NOOP (strap or ring over BLE), Health Connect, smartscale, the bike (FTMS) | WORKING-PRIVATE |
| model | the per-rider REHIT algorithm; T1 labels from rules or a local model | RESEARCH (algorithm), SHIPPED (labels) |
| hypothesize | `limitless_experiment`: a locked prediction and its falsifier | SHIPPED |
| connect experts + agents | the sandboxed `health` agent; the opt-in cloud ask | VISION (this spec) |
| intervene | the ride, the habit, the wind-down line | PROTOTYPE |
| measure | OW events and series per profile; the limitless state files | PROTOTYPE (no OW server runs yet) |
| verify | N-of-1 receipts: experiment outcome, tier audit, sleep coverage | SHIPPED |
| learn | the rider's own outcomes update their dose | RESEARCH |

Nothing in the app or a README may claim a step at a higher label than this table.

## 1. What Open Wearables gives us, and what it does not

Read from upstream source at commit `43cb7cdec4618d6f6913f6940e25dccec9e3034c` (`docs/openapi.json`,
`.ai/specs/002-refresh-token.mdx`, `.ai/specs/003-invitation-code.md`):

- One deployment is one organization. `Developer` is the portal admin (email, bcrypt password, JWT session).
  `User` is the data owner: a UUID, name, email and `external_user_id`, **with no password and no login**.
- A phone gets a user-scoped SDK access token plus an opaque rotating refresh token (`rt-` and 32 hex characters),
  from `POST /api/v1/users/{user_id}/token` (app credentials or a developer bearer). `POST /api/v1/token/refresh`
  always returns a new refresh token and revokes the old one; several live refresh tokens per user are allowed
  (one per device).
- An 8-character invitation code (`POST /api/v1/users/{user_id}/invitation-code`, developer auth) is exchanged at
  the public `POST /api/v1/invitation-code/redeem` for `user_id`, the access token and the refresh token in one
  call. A new code revokes the user's older active codes.
- Phones write through `POST /api/v1/sdk/users/{user_id}/sync` (records, sleep, workouts; 403 when the token's
  user is not the path's user). Readers use `/api/v1/users/{user_id}/events/sleep`, `/events/workouts`,
  `/timeseries`, `/summaries/body` and the rest, with `X-Open-Wearables-API-Key`.
- `MASTER_KEY` encrypts config secrets only (provider OAuth app secrets). **Health rows are stored in plain
  Postgres.** Whoever runs the server, or holds a developer login, can read every user's rows.

So: many profiles, yes (one OW user each). Private encrypted logins, no: we add them in front (section 2) and keep
the raw data on the phone (section 3).

## 2. End-user login: Pocket ID plus a small broker

**Decision:** [Pocket ID](https://github.com/pocket-id/pocket-id) as the identity provider (BSD-2-Clause, an
OpenID Connect Certified provider that signs in with passkeys only, one container or binary), plus a small
`identity-broker` sidecar that turns a Pocket ID login into that person's OW invitation code.

Considered and not picked: Keycloak and Zitadel (far more than a household needs), Authelia (built for reverse-proxy
forward auth, not a phone's OIDC client), OW invitation codes alone (no login at all: whoever holds a code is the
user; kept as phase 0 for the first family testers only).

### The flow

1. The app opens Pocket ID with AppAuth-Android (authorization code + PKCE, a custom-scheme redirect). The person
   signs in with a passkey (Credential Manager on Android). No password exists anywhere.
2. The app sends the ID token to the broker, `POST /v1/session`.
3. The broker checks the token (issuer, audience, signature from Pocket ID's JWKS, expiry, nonce). It finds the OW
   user whose `external_user_id` is `pocketid:<sub>`, or creates it with `POST /api/v1/users`.
4. The broker asks OW for an invitation code for that user (developer auth) and returns only the code.
5. The app redeems the code at OW's public redeem endpoint and gets `user_id`, the SDK access token and the
   refresh token. From then on the app talks to OW directly and refreshes with rotation.

Why a code and not the tokens: the broker never holds a user's refresh token, and the phone uses OW's own,
upstream-supported onboarding call. The broker is the only process that holds the OW developer credential, and it
has three routes: `POST /v1/session`, `POST /v1/logout` (revokes the refresh token the app sends) and
`DELETE /v1/me` (deletes the OW user after a fresh passkey login).

Where it lives: a `sidecars/identity-broker/` directory in the OW fork (`kvnloo/open-wearables`), next to the
deployment it serves. Python FastAPI, like OW. No new repository.

### Several profiles on one device

- A profile is one Pocket ID account, one OW user and one encrypted database on the phone.
- The only thing kept outside a profile's encryption is the profile list: a random profile id, a display name and a
  colour, so the lock screen can show whose profile to open. No health value, no OW id, no token.
- Switching profiles closes the open database and drops its key from memory. Two profiles are never open at once.
- Adding a profile runs the login again with a different passkey. A child or a partner profile on a shared phone is
  just another passkey.
- Android user profiles and work profiles are not used: they cannot share one app session, and Play users do not
  expect them.

Label: VISION until the broker ticket lands; then PROTOTYPE on the tailnet.

## 3. Encryption

### On the phone (the default home of all raw data)

- Each profile's Room database is encrypted with SQLCipher for Android (`net.zetetic:sqlcipher-android`, the
  maintained replacement for the deprecated `android-database-sqlcipher`; Room 2 through its
  `SupportOpenHelperFactory`).
- The database key is 32 random bytes made once per profile. It is stored only wrapped: AES-256-GCM under an
  Android Keystore key with alias `profile.<profile-id>.db`, StrongBox-backed when the phone has StrongBox.
- **App lock = the Keystore key's own rule**, not a separate PIN screen: `setUserAuthenticationRequired(true)` with
  `setUserAuthenticationParameters(300, AUTH_BIOMETRIC_STRONG or AUTH_DEVICE_CREDENTIAL)`. The key cannot unwrap
  the database key until the person passes BiometricPrompt or the device credential, so a lock that is skipped in
  code still cannot open the data. The app also locks itself when it goes to the background for longer than the
  window.
- Health screens set `FLAG_SECURE` (no screenshots, no recents thumbnail).
- The databases are excluded from cloud backup and device transfer (`dataExtractionRules`). Keystore keys never
  leave the phone, so a backup would be ciphertext nobody can open. Recovery is the person's own OW copy (only what
  they chose to share) or an explicit export.
- Deleting a profile deletes its Keystore alias first (the data is then unreadable), then the file, then revokes
  the OW refresh token.
- Tokens: the OW refresh token and the Pocket ID session live inside the profile's encrypted database, not in
  SharedPreferences.
- NOOP today keeps its AI credentials in encrypted preferences under a Keystore AES-256-GCM master key
  (`AiKeyStore.kt`). Its health database is plain Room 2.6.1. The NOOP ticket migrates it once with
  `sqlcipher_export` and keeps the old file until the new one opens. The iOS app is out of scope here.

### On the server (the minimum, by choice)

- **Raw stays on the phone.** A profile shares nothing until the person ticks a category: sleep, workouts, body
  composition, heart rate. Only ticked categories go to OW through the SDK sync call.
- What is shared is readable by the OW operator. The app says so in plain words on the share screen.
- The OW host keeps Postgres on an encrypted disk, listens only on the tailnet, and keeps the developer credential
  only in the broker's environment and the vault.
- Per-user envelope encryption inside OW is **not** done: OW computes summaries, health scores and MCP answers on
  the server, and those need the plain rows. Encrypting rows per user would mean a deep fork of OW's storage and
  every query. Label: RESEARCH. Revisit only if a public multi-tenant host is approved (a paid hosting decision).

## 4. The sandboxed `health` Hermes profile

One Hermes profile per person, made from one recipe: `health` for the operator, `health-<name>` for anyone else.
Memory is per profile, so one agent shared by two people would mix what it remembers about them.

The profile is created blank (`hermes profile create health`, never `--clone` or `--clone-all`, which copy
memories, skills and `.env`). The creation is its own card for the profile owner, not this spec.

### Config keys (hermes-agent 0.23.2, `hermes_cli/config_defaults.py`, docs `user-guide/local-models.md`)

Set each one with `hermes -p health config set KEY VALUE`, never by hand-editing the file.

| Key | Value | Why |
|---|---|---|
| `model.provider` | `llamacpp` | the local llama.cpp provider (`local-models.md`, "Using your own llama-server") |
| `model.default` | the GGUF model's name | |
| `providers.llamacpp.base_url` | `http://127.0.0.1:<port>/v1` | an explicit entry wins over server detection |
| `local_runtime.enabled` | `false` | the operator runs `llama-server` on a fixed loopback port |
| `local_runtime.backend` | `cpu` | the limitless labeler's rule: never take a GPU another job owns |
| `fallback_providers` | `[]` | no cloud fallback, ever |
| `auxiliary.vision.provider`, `auxiliary.compression.provider`, `auxiliary.approval.provider`, `auxiliary.mcp.provider`, `auxiliary.review.provider` | `llamacpp` | `auto` inherits the main model, but a capacity error on an explicit aux provider falls back down a chain (`fallback-providers.md`, "Auxiliary Capacity-Error Fallback"); pin every task to the local server |
| `auxiliary.free_only` | `true` | the aux auto-chain never reaches a paid OpenRouter lane |
| `auxiliary.title_generation.enabled` | `false` | one less model call |
| `delegation.provider` | `llamacpp` | subagents inherit nothing else |
| `delegation.fallback_providers` | `[]` | |
| `web.keyless_fallback` | `false` | otherwise `web_search` works with no key through public free tiers |
| `agent.disabled_toolsets` | `[web, browser, x_search, image_gen, video_gen, tts, computer_use, delegation, cronjob, kanban, terminal, code_execution, session_search]` | health tools only; no shell, no outbound tools |
| `memory.provider` | `""` | built-in memory in this profile's own home only; no external memory service |
| `memory.write_approval` | `true` | every memory write is shown first |
| `skills.external_dirs` | `[]` | no other profile's or shared skills |
| `skills.project_discovery` | `false` | no repo-local skills |
| `curator.consolidate` | `false` | no aux-model consolidation pass |
| `plugins.enabled` | `[limitless]` | the Limitless plugin only |
| `plugins.isolation` | `host` | the plugin runs in its own host process |
| `privacy.redact_pii` | `true` | hash user ids, strip phone numbers from context |
| `security.redact_secrets` | `true` (default) | |
| `security.allow_lazy_installs` | `false` | nothing is fetched from PyPI at run time |
| `telemetry.shared_metrics.enabled` | `false` (default) | |
| `mcp_servers.noop` | the NOOP agent MCP server, by hand ([noop-mcp.md](noop-mcp.md)) | phone data through the result tier filter |

Limitless plugin config for this profile (its own `LIMITLESS_CONFIG` and `LIMITLESS_STATE`, one state dir per
person): `tool_only: true` (no `pre_llm_call` context injection; tools only), `t0_tools: ["mcp__noop__*"]`, `audit_path` set (the tier audit on), `t1_model_cmd` pointing at
`bin/limitless-t1-local` with `t1_bin`, `t1_model`, `t1_threads`, and `t1_check_file` with a passing
`bin/limitless-t1-check` on file ([privacy-tiers.md](privacy-tiers.md)).

### Config is policy; the sandbox is the guarantee

In profile mode Hermes reads the global root `auth.json` as a fallback for any provider the profile has no login
for (`hermes_cli/auth.py`, `_global_auth_file_path` and `read_credential_pool`). So a profile with no cloud key of its
own can still reach a cloud provider if anything selects one. The profile therefore also:

- has no cloud key in its own `.env`, and
- runs under a macOS Seatbelt profile that denies all network except loopback (the llama-server) and the one
  tailnet address of the NOOP agent MCP server, and denies reads outside its own Hermes home, its limitless state
  dir and the model file. The root `auth.json` and every other profile's home are unreadable to it.

The acceptance check proves both: a turn answers from local labels, and a forced cloud call fails at the network.

### The opt-in cloud ask (per request)

The `health` agent never calls a cloud model. The opt-in is a separate command the person runs:

    limitless-cloud-ask "question"

1. It builds the payload from the T1 state card and the question only. No tool result, no T0 value, no memory.
2. It scrubs the payload with Presidio (the same redactor the NOOP agent MCP server uses: PERSON, EMAIL, PHONE,
   LOCATION and others become `<ENTITY>` placeholders; a strict regex fallback runs when Presidio is missing).
3. A digit left anywhere blocks the send (the tier audit rule).
4. It prints the exact payload and sends only after `--yes` for that one request. There is no standing opt-in.
5. It sends through a separate cloud-capable Hermes profile that has no tools, no memory and no plugins.
6. It writes one tier audit line, hook `cloud_opt_in`: counts and a hash, never the text.

Label: VISION until the limitless ticket lands.

## 5. The data contract: one store per kind of data

| Data | System of record | Written by | Read by |
|---|---|---|---|
| raw strap, ring, bike, scale data | the profile's SQLCipher database on the phone | NOOP, rehit, smartscale | the same app; the NOOP agent MCP server (T1 out) |
| shared sleep | OW `events/sleep` for that profile's OW user | the app, SDK sync, only when the person shares sleep | limitless `bin/limitless-ow-export` into `sleep_file`; the dashboard |
| shared rides | OW `events/workouts`, workout type `indoor_cycling` (or `cycling`), with `power`, `heart_rate`, `cadence` series | rehit and carol-rehit (SDK sync); the CAROL FIT import | limitless OW export into `rides_file`; the dashboard |
| shared body composition | OW `timeseries` `weight`, `body_fat_percentage`, `lean_body_mass`, `skeletal_muscle_mass` | smartscale (SDK sync) | limitless OW export into `body_file`; the dashboard |
| shared heart rate | OW `timeseries` `heart_rate`, `resting_heart_rate`, `heart_rate_variability_rmssd` | NOOP (SDK sync) | limitless OW export into `presleep_hr_file`; the dashboard |
| labels, experiments, captures, audit | the limitless state dir of that person (`LIMITLESS_STATE`) | the limitless plugin | the `health` agent; the dashboard's words |

Rules:

- **No second store.** An app writes raw data to its own encrypted database and, when shared, to OW. Nothing else.
  The limitless state files (`sleep_file`, `rides_file`, `body_file`, `presleep_hr_file`) are derived views,
  written only by limitless exporters from OW or from the NOOP export, in the row shapes their docs already fix
  ([open-wearables.md](open-wearables.md), [rides.md](rides.md), [body-trend.md](body-trend.md),
  [noop-export.md](noop-export.md)). They can be deleted and rebuilt.
- **One OW user per profile**, found by `external_user_id` `pocketid:<sub>`. A writer that cannot name the profile's
  OW user writes nothing.
- **Every row names its source** (`source.device_type`, the provider field of the sync payload) so the readers'
  rules hold: wearable before phone proxy, NOOP's night wins, demo devices never count (mock guard).
- **The dashboard** (the health dashboard and the TV app) reads OW with the profile's own SDK token, never the
  developer key, plus the limitless words. It follows the honesty rules: unknown is never zero, proxy and measured
  are both visible, no scores, no streaks, no levels.
- **Units are OW's** (SI, as the API returns them). Conversions happen only on screen.

## 6. Tickets

| Repo | Ticket | Issue |
|---|---|---|
| kvnloo/open-wearables | identity broker sidecar (Pocket ID + invitation codes); deployment notes for disk encryption and tailnet-only | [open-wearables#1](https://github.com/kvnloo/open-wearables/issues/1) |
| kvnloo/noop | multiple profiles, SQLCipher with a Keystore key per profile, app lock, share-by-category OW sync | [noop#210](https://github.com/kvnloo/noop/issues/210) |
| kvnloo/limitless | OW export extended to rides, body and heart rate; per-person state dir; `limitless-cloud-ask` | [limitless#172](https://github.com/kvnloo/limitless/issues/172) |
| kvnloo/smartscale | write body composition through OW SDK sync per profile; encrypted local store | [smartscale#1](https://github.com/kvnloo/smartscale/issues/1) |
| kvnloo/carol-rehit | write rides through OW SDK sync per profile; encrypted local store; the public core gets the same (open REHIT) | [carol-rehit#15](https://github.com/kvnloo/carol-rehit/issues/15) |
| kvnloo/open-healthspan | reader of the contract for the network seed; truth labels on every claim | [open-healthspan#3](https://github.com/kvnloo/open-healthspan/issues/3) |
| kvnloo/hermes-agent | none needed: every key above exists in the installed release | |

The `health` profile creation, the Play fork and the dashboard data layer are Kanban cards of their own.

## 7. Gates that stay with the owner

- Anything paid: public hosting for OW, Pocket ID and the broker; the Play developer account.
- Making any repository public, including the open REHIT core.
- Publishing the app under the owner's name.
