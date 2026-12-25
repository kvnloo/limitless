# Health network identity, per-profile encryption and the sandboxed `health` agent

Status: spec, nothing here is built yet. Each section names the ticket that builds it.
Revised 11-30: the phone keeps no second health store; the OW server's database is encrypted, per user, with a
key only that user's passkey can open (section 3).

The goal is a health app where each person has their own profile, their data lives in the phone's own health
store (Health Connect or Apple Health) and in a self-hosted [Open Wearables](https://github.com/the-momentum/open-wearables)
(OW) server that holds it encrypted under that person's passkey, it feeds the Limitless protocol, and the agent
that reads it runs only on small local models. A cloud model is opt-in, one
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
- The OW MCP server (`mcp/`) and every reader get values from the same API, so they see whatever the database holds.

So: many profiles, yes (one OW user each). Private encrypted logins, no: we add the login in front (section 2) and
encrypt each user's rows in OW's database under a key that only their passkey can open (section 3).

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
6. On a profile's first sign-in the app enrolls its keys with the same passkey (section 3.3). Every later opening
   of health screens is one passkey prompt that unlocks a session; the Pocket ID login is not repeated.

The broker writes no name or email into OW's `user` row; those stay in Pocket ID.

Why a code and not the tokens: the broker never holds a user's refresh token, and the phone uses OW's own,
upstream-supported onboarding call. The broker is the only process that holds the OW developer credential, and it
has three routes: `POST /v1/session`, `POST /v1/logout` (revokes the refresh token the app sends) and
`DELETE /v1/me` (deletes the OW user after a fresh passkey login).

Where it lives: a `sidecars/identity-broker/` directory in the OW fork (`kvnloo/open-wearables`), next to the
deployment it serves. Python FastAPI, like OW. No new repository.

### Several profiles on one device

- A profile is one Pocket ID account, one OW user and one key set in OW (section 3.3). There is no per-profile
  database on the phone any more.
- The only thing the app keeps outside a profile's session is the profile list: a random profile id, a display
  name and a colour, so the lock screen can show whose profile to open. No health value, no OW id, no token.
- Switching profiles ends the open session grant (`DELETE /grants/{id}`) and drops the decrypted rows and keys from
  memory. Two profiles are never unlocked at once.
- Adding a profile runs the login and the enrollment again with a different passkey. A child or a partner profile
  on a shared phone is just another passkey.
- Health Connect and Apple Health are per device user, not per app profile. On a shared phone the app writes a
  profile's rows to the OS store only for the profile that owns the device user, and to OW for every profile.
- Android user profiles and work profiles are not used: they cannot share one app session, and Play users do not
  expect them.

Label: VISION until the broker ticket lands; then PROTOTYPE on the tailnet.

## 3. Encryption

Revised 11-30 (owner, verbatim): "we dont need to necessarily take up phone storage, google fit apple health is
fine, we should use encrypted store for the server right? doesnt openwearables store everything on disk in a db?
lets just encrypt the db using the passkey". The first version of this section kept raw data on the phone in a
per-profile SQLCipher database. That store is dropped. The server copy in OW is now the encrypted one, in two layers.

### 3.1 The phone holds no second health store

- The phone's health store is the OS store: **Health Connect** on Android and **Apple Health** on iOS. Google Fit's
  APIs are being retired in favour of Health Connect, so no app reads or writes Google Fit. Apps write what those
  stores can hold (heart rate, HRV, sleep sessions, exercise sessions, weight, body fat) there, and push the same
  rows to OW through `POST /api/v1/sdk/users/{user_id}/sync`.
- No app adds an app-owned database of health data. There is no SQLCipher, no per-profile Room file and no
  Keystore-wrapped database key.
- **Exception, bounded: NOOP's decode buffer.** NOOP reads a strap over BLE, and much of what it decodes (PPG
  waveform, RR intervals, gravity, its own score inputs) has no Health Connect type. Its existing Room database
  (`WhoopDatabase`) stays as a **working buffer, not a system of record**: rows are kept until OW acknowledges the
  sync, and then for the window NOOP's own scores need (default 14 days), and are then pruned. It is protected by
  Android file-based encryption (credential-encrypted storage, unreadable until the first unlock after boot). No
  SQLCipher migration.
- **Outbox.** A writer that is offline queues the sync payload in app-private storage until OW returns 2xx, then
  deletes it. The outbox is encrypted with AES-256-GCM under an Android Keystore key that has no user-auth rule, so
  background sync still runs while the phone is locked.
- **Tokens.** The OW refresh token and the Pocket ID session are wrapped the same way (Keystore AES-256-GCM, the
  pattern NOOP already uses in `AiKeyStore.kt`), not stored in SharedPreferences.
- **App lock.** The separate Keystore user-auth lock is dropped, because there is no local health database left to
  lock. Health screens show decrypted data only inside an **unlocked session**, and opening one is a passkey
  ceremony (section 3.3), which is already a biometric or device-credential prompt. The app keeps decrypted rows in
  memory only, drops the session after 5 minutes in the background, and sets `FLAG_SECURE` on health screens. The
  outbox and NOOP's buffer are excluded from cloud backup and device transfer (`dataExtractionRules`).

Label: VISION until the app tickets land.

### 3.2 Layer 1: the whole OW data directory on an encrypted volume

Protects against: a lost or stolen disk, a disk sent for repair, a disk read on another machine.

- OW runs on the Studio with its data on `/Volumes/<drive>`, an external USB APFS volume with
  **no encryption** today (`diskutil info`: `Encrypted: No`, `FileVault: No`). The layout of that disk does not
  change. Inside it lives one encrypted APFS sparsebundle:

      hdiutil create -type SPARSEBUNDLE -fs APFS -encryption AES-256 -stdinpass \
        -size 64g -volname ow-data /Volumes/<drive>/open-wearables/ow-data.sparsebundle

  It mounts at `/Volumes/<ow-data>`. A sparsebundle grows on demand, so `-size` is a ceiling, not a reservation.
- Inside the container: the Postgres datadir, Redis's dump and AOF (Celery messages carry raw sync payloads),
  OW's upload and temp directories (Apple Health XML exports), OW's logs, the `pg_dump` backups, and the limitless
  state directories that the exporters write (`LIMITLESS_STATE`, which hold derived plaintext views of OW).
  The uv venv, bun `node_modules` and caches stay outside it; they hold no user data.
- The passphrase is 32 random bytes, base64. It lives in the vault and in the Studio login keychain as a
  generic password (service `ow-data`, account `kvn`). The process that starts OW mounts the container with
  `security find-generic-password -s ow-data -w | hdiutil attach -stdinpass <bundle>`, and Postgres starts only
  when `/Volumes/<ow-data>/PG_VERSION_MOUNTED` exists, so it can never init an empty datadir on the bare disk.
- Postgres on macOS must not lie about durability through the disk image: set `wal_sync_method = fsync_writethrough`
  (an `F_FULLFSYNC` on every WAL flush).
- What it does **not** protect: anyone who can log in to the Studio while the container is mounted (the server admin,
  any process running as `kvn`, a stolen Studio that is still logged in). The key sits on the same machine.

Owner: the OW deploy card t_d13b46de, which was told about this before it creates the datadir. Label: VISION.

### 3.3 Layer 2: per-user envelope encryption keyed by the passkey

Protects against: a leaked database or backup, and a server admin who reads the database, the disk or the backups.
It keeps protecting after Layer 1's container is mounted.

#### Keys

| Key | What it is | Where it lives |
|---|---|---|
| **user root** `R` | 32 random bytes made on the phone at enrollment, once per OW user | never stored in clear; only as wraps below |
| **category key pair** `(sk_c, pk_c)` | X25519; `sk_c = HKDF-SHA256(R, salt = user_id, info = "ow/cat/v1/" + c)` for each category `c` in `sleep`, `workout`, `body`, `heart`, `activity`, `cycle`, `meal`, `profile`, `score` | `pk_c` in clear in OW (`user_key`); `sk_c` only in memory |
| **passkey wrap** | `R` sealed with XChaCha20-Poly1305 under `KEK_i = HKDF-SHA256(PRF(cred_i, salt_i), info = "ow/kek/v1")`, AAD = `user_id ‖ credential_id` | OW (`user_key_wrap`, one row per passkey) |
| **recovery wrap** | `R` sealed under `HKDF-SHA256(recovery code, info = "ow/rc/v1")` | OW (`user_key_wrap`, kind `recovery`) |
| **data key** (DEK) | 32 random bytes per (user, category, writer batch), capped at 10 000 rows or one day | sealed to `pk_c` with HPKE (RFC 9180, base mode, DHKEM-X25519, HKDF-SHA256, ChaCha20-Poly1305) in OW (`sealed_dek`) |
| **field ciphertext** | the row's sensitive fields as one CBOR map, sealed with XChaCha20-Poly1305 under the DEK, AAD = `table ‖ row id ‖ user_id ‖ schema version` | the row's new `enc` column |

`PRF` is the WebAuthn `prf` extension (CTAP `hmac-secret`): a 32-byte secret computed inside the authenticator from
the credential and a salt. The server stores the salt, never the output. A different salt per passkey wrap means
the outputs are unrelated.

Why one root and derived category keys: a passkey ceremony unwraps one value, and a delegated read can still be
narrowed to some categories with real cryptography (it carries only those `sk_c`), not just a policy check.

#### Which passkey

The PRF ceremony uses **the same passkey the person signs in to Pocket ID with**, at Pocket ID's RP ID. On Android
the app calls Credential Manager `getCredential` with a raw `GetPublicKeyCredentialOption` JSON that names the
person's credential ids and puts `extensions.prf.evalByCredential` = `{credential_id: salt_i}`. Pocket ID's host
serves `/.well-known/assetlinks.json` (and `apple-app-site-association` for iOS) naming the app, so the app may
assert for that RP ID. The server does not verify this assertion: the AEAD tag on the wrap is the proof. A wrong
passkey or a wrong salt cannot open `R`.

Google Password Manager and iCloud Keychain passkeys answer PRF on `get` even when the credential was created
without asking for it, and Samsung Pass answers on `get` only (Corbado's
[PRF support tables](https://www.corbado.com/blog/passkeys-prf-webauthn), measured August 2026; the
[W3C PRF extension](https://www.w3.org/TR/webauthn/#prf-extension)). Pocket ID does not request PRF at creation
(pocket-id#1850), so this matters. Some other managers do not answer at all: at enrollment the app checks that the PRF result is present
and 32 bytes, and otherwise tells the person that this passkey can sign in but cannot unlock, and to use a Google,
Apple or Samsung passkey or a FIDO2 security key. Label: **RESEARCH** until the spike on Kevin's S22 (section 6,
first ticket) proves an assertion with PRF at Pocket ID's RP ID from the app.

#### Enrollment (first sign-in of a profile)

1. Sign in (section 2) and redeem the OW code. The app now has an SDK token.
2. The app makes `R`, derives every `pk_c`, runs the PRF ceremony once and seals `R` under `KEK_1`.
3. It shows a **recovery code** once: 26 base32 characters (130 bits) in dash-separated groups, to be written down. It
   seals `R` under the code's key.
4. `POST /api/v1/users/{user_id}/keys` with the public keys, the passkey wrap (credential id, salt, ciphertext) and
   the recovery wrap. OW stores them and from then on refuses to store that user's sensitive fields in clear.
5. OW encrypts the rows that already exist for that user (it needs only the public keys), sets their plain columns
   to NULL, and runs `VACUUM FULL` on the touched tables so the clear values leave the heap. Old values may remain
   in WAL segments and in older backups; Layer 1 covers those, and backups taken before enrollment are deleted.

#### Writes need no one; reads need the person

- **Every writer** (phone SDK sync, Oura and Garmin pulls in Celery, webhooks, XML imports) seals with `pk_c` only. It
  never holds a private key. Background provider sync keeps working while the person is away.
- **A reader** needs `sk_c`, and only the person can produce it, by a passkey ceremony or the recovery code.

#### Where the private keys go when a read is allowed: one model, the keyring grant

**Decision:** a small `ow-keyring` sidecar holds unlocked category keys **in memory only**, as **grants**. A grant is
`{grant_id, user_id, principal, categories, expires_at}` plus those categories' `sk_c`. Nothing else in OW holds a
private key: the API and the Celery workers ask the keyring over a Unix socket to open a `sealed_dek` and receive
that DEK only.

A grant is made by the person's phone:

1. A passkey ceremony gives `R` on the phone (in memory).
2. The phone derives the `sk_c` for the categories in scope and seals them with HPKE to the keyring's public key. The
   keyring makes a fresh key pair at each start and never writes it to disk.
3. `POST /api/v1/users/{user_id}/grants` with `{principal, categories, ttl}` and the sealed keys. The phone then
   drops `R`.

Two kinds of grant, one mechanism:

| Grant | Principal | Default scope and length | Made when |
|---|---|---|---|
| **session** | the app session itself (bound to its SDK token) | all categories; 15 minutes idle, 12 hours at most | every time the app opens health screens |
| **delegated** | one named reader: the `health` agent's MCP API key, the dashboard, the limitless exporter, a server job | the categories the person ticks; 24 hours by default, 7 days at most | the person taps "let <reader> read <categories> until <time>" |

Rules: a grant dies at `expires_at`, on `DELETE /grants/{id}`, and when the keyring restarts (the person makes a
new one). The phone shows the live grants and can revoke each. Every DEK the keyring opens writes one audit line
(grant id, principal, category, count; never a value). There is no standing key.

**Why this model.** The two other choices fail one of the asks:

- *Client-side decryption only* (OW returns ciphertext, every reader decrypts): the most private, but every OW
  route, the summaries and scores, the MCP server and the dashboard would have to move off the server. That is a
  rewrite of OW, not a fork patch, and the `health` agent could never read while the phone is away.
- *A server-held escrow key* (the keyring keeps `R` or the private keys on disk so jobs can always read): the server
  admin can then read everything. That is Layer 1 again, with more code.

A grant keeps the server's code as it is for reads, bounds a delegated reader by time and by category, and leaves
the database ciphertext-only. Its cost is stated in the threat table: while a grant lives, root on the Studio can
read the keyring's memory.

#### What breaks, and what each thing does instead

| OW part | Without a grant | With a grant |
|---|---|---|
| list routes (`/events/sleep`, `/events/workouts`, `/timeseries`) | ids, times, category, source and coverage; values come back as `null` with `"locked": true` (HTTP 200, so paging still works) | full rows, decrypted per request |
| summaries (`summaries_service`) and `/summaries/*` | `423 Locked` | computed in the request from decrypted rows |
| health scores (`health_score_service`, the fill-missing-sleep and resilience score jobs) | the job records "pending for user X" and stops | the pending jobs run when a grant that covers their categories appears, under that grant |
| stored aggregates (`series_aggregate`, `event_record_aggregate`, the archival roll-up into `data_point_series_archive`) | the writer computes a **partial** for its own batch while the plaintext is in memory and seals it; nothing is merged | readers merge partials for a period (sum, count, min, max; `avg = sum / count`; `last` by time) |
| nap classification, stale-sleep finalize, condensed-series repair, priority and dedupe on values | deferred to the next grant, like the scores | run |
| upserts and dedupe on `(data_source_id, series type, recorded_at)` and the other unique keys | unchanged: the keys stay plain | unchanged |
| outgoing webhooks (Svix) | carry ids and the event kind only, never values | same; the receiver reads through its own grant |
| the developer portal | user list, sources, coverage, sync runs; no values | the portal is never a grant principal |
| the OW MCP server (`mcp/`) and the `health` agent | each tool answers "locked: ask <name> to unlock <categories>" | the MCP server sends its grant id in `X-OW-Grant`; answers as today |
| `limitless-ow-export` and the dashboards | export nothing new; old derived files stay (inside the Layer 1 volume) | export runs under the exporter's delegated grant |

#### Recovery

- **Several passkeys per person.** Adding one needs an unlocked phone: it runs the PRF ceremony with the new
  credential and posts one more wrap. Recommended: the synced passkey (it survives losing one phone through Google
  or Apple sync) plus a second one on another device or a FIDO2 security key. Removing a passkey deletes its wrap.
- **The recovery code** unlocks once. The app then makes the person enroll a new passkey and shows a new recovery
  code; the old recovery wrap is deleted. `R` does not change, so no data is re-encrypted.
- **A suspected leak of `R`** (a lost recovery code, a stolen unlocked phone): rotate. Make `R'`, post new public
  keys and wraps, and the keyring re-seals each `sealed_dek` from the old `pk_c` to the new one during one grant.
  Rows are not rewritten, because only the DEKs are re-sealed.
- **Every passkey and the recovery code lost**: the encrypted copy is gone by design, and no admin can recover it.
  The person makes a new key set (`POST /keys` with `reset: true`); OW deletes the old sealed DEKs and encrypted
  rows. The sources still hold most of the data: Oura and Garmin are re-pulled with OW's provider backfill, and the
  phone re-syncs from Health Connect (history beyond 30 days needs the `READ_HEALTH_DATA_HISTORY` permission) or
  Apple Health. NOOP data older than its buffer is lost.

#### What stays plain, and what this leaks

The database keeps in clear what paging, joins, unique keys and background jobs need: ids, foreign keys, user ids,
the category and type of each event, its start and end time, sample timestamps, the series type, the source device
and provider. A leaked database therefore shows **that** a person slept from 23:40 to 07:10, rode for 22 minutes, or
has heart-rate samples every minute, and which devices they own. It does not show any value: no heart rate, no
stage minutes, no weight, no score, no cycle day, no meal. The app says this in plain words on the share screen.

#### Field-level plan per OW table (fork at upstream `43cb7cde`)

| Table | Encrypted into `enc` (category) | Stays plain | Note |
|---|---|---|---|
| `series_sample` | `value` (by series type: `heart`, `body`, `activity`) | `id`, `external_id`, `data_source_id`, `series_type_definition_id`, `recorded_at`, `zone_offset`, `window_seconds`, `is_daily_total` | the unique key stays plain |
| `series_sample_backup`, `data_point_series_archive` | `value` | `sample_count`, the keys and times | |
| `series_aggregate`, `event_record_aggregate` | `sum`, `avg`, `min`, `max`, `last` as one partial | keys, period, `computed_by`, `count` | one row per writer batch; readers merge |
| `event_record` | nothing | all | the time and type are the paging keys; `duration_seconds` follows from them |
| `sleep_details` | every metric, `sleep_stages`, `is_nap` (`sleep`) | `record_id`, `provider_state` | `provider_state` drives finalize; drop the GIN index on `sleep_stages` |
| `workout_details` | every metric, `segments`, `hr_zones`, `power_zones`, `label`, `intensity` (`workout`) | `record_id`, `entry_source` | drop the three GIN indexes |
| `menstrual_cycle_details` | every column but the key (`cycle`) | `record_id` | |
| `meal_details` | `title`, `meal_type`, `nutrients` (`meal`) | `record_id` | |
| `health_score` | `value`, `qualifier`, `components` (`score`) | `user_id`, `provider`, `category`, `recorded_at`, `data_source_id`, `event_record_id` | |
| `personal_record` | `birth_date`, `sex`, `gender` (`profile`) | `id`, `user_id` | |
| `user` | — | `id`, `external_user_id` (`pocketid:<sub>`) | the broker writes **no** name or email to OW; they live in Pocket ID |
| `user_connection` | `access_token`, `refresh_token`, `provider_username` under **MASTER_KEY** (server-held), not the passkey | the rest | background pulls need the tokens; upstream keeps them in clear today |
| `data_source`, `data_type_coverage`, `sync_run*`, `provider_*`, `device_type_priority`, `series_type_definition`, `archival_setting`, `telemetry_state`, `data_migration` | — | all | device metadata, coverage and run bookkeeping; no values |
| `developer`, `application`, `api_key`, `refresh_token`, `invitation`, `user_invitation_code` | — | all | auth tables, already hashed where it matters |
| new `user_key` | — | `user_id`, `category`, `public_key`, `key_version`, `created_at` | |
| new `user_key_wrap` | the wrap is itself ciphertext | `id`, `user_id`, `kind`, `credential_id`, `prf_salt`, `label`, `created_at`, `last_used_at` | |
| new `sealed_dek` | the HPKE output | `id`, `user_id`, `category`, `key_version`, `created_at`, `writer` | |

Every encrypted row keeps its old plain columns as NULLable during the migration; a later migration drops them.
Users without a key set (phase 0 testers) keep plain rows until they enroll; `ENCRYPTION_REQUIRED=true` turns that
fallback off.

Label: VISION. The PRF spike moves the passkey part to RESEARCH-proven or kills it.

### 3.4 Threat table

| Threat | Layer 1 only (encrypted volume) | Layers 1 + 2 (passkey) | Still exposed with both |
|---|---|---|---|
| **Lost or stolen disk** (`/Volumes/<drive>` unplugged and read elsewhere) | protected: AES-256 container, key not on the disk | protected | the disk's size and the sparsebundle's band count |
| **Stolen Studio, logged in** | not protected: the container is mounted | values protected; metadata readable | values under a live grant, from the keyring's memory, until it expires or the keyring restarts |
| **Server admin, passive** (reads the database, files, backups, `pg_dump`) | not protected: mounted means readable | values protected: ciphertext and sealed DEKs only | metadata (who, when, which types, which devices); provider OAuth tokens if MASTER_KEY is read too |
| **Server admin, active** (root; changes OW's code, reads process memory) | not protected | not protected for new writes (provider pulls and phone syncs arrive in clear over TLS and can be logged) or for any read under a live grant. Rows written before the change, with no grant alive, stay sealed | this is a self-hosted server, so this admin is the owner. Closing it needs client-side sealing before upload (out of scope, section 3.5) |
| **Leaked database or backup** (a dump, a copied datadir, a backup copied off the volume) | not protected once it is off the volume | values protected | metadata, as above |
| **Stolen phone, locked** | — | no health data on the phone but the outbox and NOOP's buffer, both under Android file-based encryption and a Keystore key; no grant can be made without the passkey prompt | a thief with the unlocked SDK refresh token could push fake rows until the token is revoked (`POST /v1/logout` from another device or the broker) |
| **Stolen phone, unlocked and the thief passes the device credential** | — | can open a session grant and read that profile | revoke the passkey in Google or Apple account settings, revoke the refresh token, and rotate `R` from another passkey or the recovery code |

### 3.5 Not done, and why

- **Client-side sealing before upload** (the phone seals with `pk_c`, OW never sees the plaintext): OW's ingest
  normalizes, deduplicates and maps payloads on the server, so this would move ingest to the phone. Provider pulls
  (Oura, Garmin) have no phone in the loop at all. Label: RESEARCH.
- **Encrypted search or order-preserving encryption** on values: none of the readers needs a value filter on the
  server, and order-preserving schemes leak the values they protect.
- **Postgres TDE** (`pg_tde`) or per-column `pgcrypto`: either puts the key in the server's config, which is
  Layer 1 again.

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

### What the agent can read from OW

The agent reads OW values only through a **delegated grant** its person made from the phone (section 3.3): named
categories, 24 hours by default, 7 days at most, revocable, gone when the keyring restarts. Without one, every OW
tool answers "locked: ask <name> to unlock <categories>", and the agent says so instead of guessing. The grant's
principal is the agent's own OW MCP API key, so no other reader can use it. The limitless state files it already
reads were written by an exporter under its own grant.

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
| phone-side health data (HR, HRV, sleep, exercise sessions, weight, body fat) | Health Connect (Android) or Apple Health (iOS) | NOOP, rehit, carol-rehit, smartscale | the same apps; OW through SDK sync |
| strap data with no OS type (PPG, RR, gravity, NOOP's score inputs) | OW, sealed (section 3.3); NOOP's decode buffer holds it only until acknowledged plus 14 days | NOOP (SDK sync) | NOOP; the NOOP agent MCP server (T1 out) |
| shared sleep | OW `events/sleep` for that profile's OW user, values sealed | the app, SDK sync, only when the person shares sleep; Oura and Garmin pulls | limitless `bin/limitless-ow-export` into `sleep_file`, under its grant; the dashboard |
| shared rides | OW `events/workouts`, workout type `indoor_cycling` (or `cycling`), with `power`, `heart_rate`, `cadence` series, values sealed | rehit and carol-rehit (SDK sync); the CAROL FIT import | limitless OW export into `rides_file`, under its grant; the dashboard |
| shared body composition | OW `timeseries` `weight`, `body_fat_percentage`, `lean_body_mass`, `skeletal_muscle_mass`, values sealed | smartscale (SDK sync) | limitless OW export into `body_file`, under its grant; the dashboard |
| shared heart rate | OW `timeseries` `heart_rate`, `resting_heart_rate`, `heart_rate_variability_rmssd`, values sealed | NOOP (SDK sync) | limitless OW export into `presleep_hr_file`, under its grant; the dashboard |
| labels, experiments, captures, audit | the limitless state dir of that person (`LIMITLESS_STATE`), inside the Layer 1 volume | the limitless plugin | the `health` agent; the dashboard's words |

Rules:

- **No second store.** An app writes to the OS health store and, when the person shares a category, to OW.
  Nothing else; the only app-owned rows are the outbox and NOOP's bounded decode buffer (section 3.1).
  The limitless state files (`sleep_file`, `rides_file`, `body_file`, `presleep_hr_file`) are derived views,
  written only by limitless exporters from OW or from the NOOP export, in the row shapes their docs already fix
  ([open-wearables.md](open-wearables.md), [rides.md](rides.md), [body-trend.md](body-trend.md),
  [noop-export.md](noop-export.md)). They can be deleted and rebuilt, and they live inside the Layer 1 volume
  because they are plaintext.
- **One OW user per profile**, found by `external_user_id` `pocketid:<sub>`. A writer that cannot name the profile's
  OW user writes nothing.
- **Writers never need the person; readers always do.** A writer seals with the user's public keys. A reader works
  only inside a session grant or a delegated grant (section 3.3) and treats `"locked": true` as unknown, never zero.
- **Every row names its source** (`source.device_type`, the provider field of the sync payload) so the readers'
  rules hold: wearable before phone proxy, NOOP's night wins, demo devices never count (mock guard).
- **The dashboard** (the health dashboard and the TV app) reads OW with the profile's own SDK token and a grant,
  never the developer key, plus the limitless words. It follows the honesty rules: unknown is never zero, proxy and
  measured are both visible, no scores, no streaks, no levels. A locked profile shows "locked", not empty charts.
- **Units are OW's** (SI, as the API returns them). Conversions happen only on screen.

## 6. Tickets

| Repo | Ticket | Issue |
|---|---|---|
| kvnloo/open-wearables | **first:** PRF spike: an assertion with `prf` at Pocket ID's RP ID from the Android app on the S22 returns 32 bytes, the same for the same salt, different for another salt | [open-wearables#2](https://github.com/kvnloo/open-wearables/issues/2) |
| kvnloo/open-wearables | Layer 2: key tables, sealed writes, `ow-keyring` grants, locked reads, deferred jobs, MCP grant header, backfill encryption (the patch plan below) | [open-wearables#3](https://github.com/kvnloo/open-wearables/issues/3) |
| kvnloo/open-wearables | identity broker sidecar (Pocket ID + invitation codes), now writing no name or email and serving the key enrollment hand-off; deployment notes for Layer 1 and tailnet-only | [open-wearables#1](https://github.com/kvnloo/open-wearables/issues/1) |
| Kanban t_d13b46de | Layer 1: the encrypted sparsebundle on `/Volumes/<drive>` before the Postgres datadir exists | poteto's OW deploy card |
| kvnloo/noop | multiple profiles; no SQLCipher; the existing Room store becomes a bounded decode buffer; outbox and tokens under a Keystore key; enrollment, unlock and grants with the passkey; share-by-category OW sync | [noop#210](https://github.com/kvnloo/noop/issues/210) |
| kvnloo/limitless | OW export extended to rides, body and heart rate, run under a delegated grant; per-person state dir inside the Layer 1 volume; `limitless-cloud-ask` | [limitless#172](https://github.com/kvnloo/limitless/issues/172) |
| kvnloo/smartscale | write body composition to Health Connect and OW SDK sync per profile; no encrypted local store, outbox only | [smartscale#1](https://github.com/kvnloo/smartscale/issues/1) |
| kvnloo/carol-rehit | write rides to Health Connect and OW SDK sync per profile; no encrypted local store, outbox only; the public core gets the same (open REHIT) | [carol-rehit#15](https://github.com/kvnloo/carol-rehit/issues/15) |
| kvnloo/open-healthspan | reader of the contract for the network seed; truth labels on every claim | [open-healthspan#3](https://github.com/kvnloo/open-healthspan/issues/3) |
| kvnloo/hermes-agent | none needed: every key above exists in the installed release | |

The `health` profile creation, the Play fork and the dashboard data layer are Kanban cards of their own.

### Patch plan for the fork (`kvnloo/open-wearables`, from `main` = upstream `43cb7cde`)

One PR per step, each behind `USER_ENCRYPTION_ENABLED` (default off) so the fork can keep syncing upstream and a
step can be offered upstream on its own. Steps 2 to 7 wait for the spike.

1. **Spike** (no OW code): a debug screen in the NOOP app, Pocket ID on the tailnet with `assetlinks.json`.
2. **`app/crypto`, one deep module.** Its whole interface is `seal(user_id, category, fields, aad) -> bytes` for
   writers and `open(grant, bytes) -> fields` for readers, with HPKE, XChaCha20-Poly1305 and DEK batching
   inside. New tables `user_key`, `user_key_wrap`, `sealed_dek` and one Alembic migration. Routes
   `POST/GET/DELETE /api/v1/users/{user_id}/keys` (SDK token of that user only; another user's token gets 403).
3. **`sidecars/keyring/`**: the grant store, the Unix socket, the audit log, and routes
   `POST/GET/DELETE /api/v1/users/{user_id}/grants`. Restart forgets every grant.
4. **Write path**: the repositories for every table in the plan of section 3.3 call `seal` when the user has a key
   set; new nullable `enc` columns; the GIN indexes on `sleep_stages`, `segments`, `hr_zones` and `power_zones`
   dropped; partial aggregates per batch; `user_connection` tokens under MASTER_KEY.
5. **Read path**: services call `open`; the `"locked": true` shape on list routes; `423` on summaries and scores.
6. **Deferred jobs**: the Celery tasks that need values (scores, nap classify, stale-sleep finalize, archival,
   condensed-series repair, aggregate backfill) record "pending for user" and run when a covering grant appears.
   Webhooks carry ids only.
7. **MCP and backfill**: the `mcp/` client sends `X-OW-Grant`; locked answers name what to unlock. A one-shot task
   encrypts a user's existing rows at enrollment, NULLs the plain columns and runs `VACUUM FULL`.

Tests, at the highest seam, the HTTP API with a real Postgres:

- a row written by a provider pull with no grant reads back `"locked": true`, and reads back its value under a grant;
- `psql` on the table shows no clear value for an enrolled user (grep the dump for a planted value);
- a grant for `sleep` cannot open a `workout` DEK; an expired, revoked or pre-restart grant opens nothing;
- the recovery code unlocks once and is then replaced; a removed passkey's wrap is gone;
- summaries return `423` without a grant and the same numbers as upstream with one (same fixture, both builds).

Hotspot: steps 4 and 5 touch most of OW's repositories and services, which is where upstream changes most. Rebase
each step on a fresh upstream sync before it merges.

## 7. Gates that stay with the owner

- Anything paid: public hosting for OW, Pocket ID and the broker; the Play developer account.
- Making any repository public, including the open REHIT core.
- Publishing the app under the owner's name.
