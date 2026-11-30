# Send-only Telegram relay for kevin-push

`bin/kevin-push` normally delivers through a Hermes profile (`hermes -p <profile> send --to <target>`). On a host
where that profile cannot exist, or where the bot is already polled by another machine's gateway, the owner can
switch kevin-push to a fixed, send-only relay (`limitless/push_telegram_relay.py`). It is off unless configured.

## What it does and does not do

- One HTTPS `POST` to Telegram's `sendMessage` for a message the send gate already decided to send. No
  `getUpdates`, no webhook, no gateway profile, nothing that polls: it cannot take updates away from the
  gateway that owns the bot (no 409 conflict).
- No retry, no redirects, no proxy from the environment. A failed post logs `log (telegram rc=1)`, is not
  counted as a send and does not settle a `--once` key, the same as a failed `hermes send`.
- It sends only to the configured chat, and Telegram's reply must name that chat and a positive message id,
  or the send counts as failed. `KEVIN_PUSH_PROFILE`, `KEVIN_PUSH_TO`, `push_profile` and `push_to` are
  ignored while the relay is on.
- The send gate, dedupe, daily cap, `--once`, quiet mode and the Sleep-mode hold run unchanged before it.
  Reports (`CIRCADIAN_CLASS=report`) are still only logged.
- A successful send adds Telegram's `message_id` to its `log.jsonl` row (`"how": "telegram"`). The token is never
  logged or printed; exception text, which may carry the token-bearing URL, is dropped.

## Setup (per host, never in this repo)

1. Config (`~/.config/limitless/config.json`, or `$LIMITLESS_CONFIG`): add `"push_telegram_chat_id": <id>`, the
   owner's private chat id with the bot, as a JSON integer (a positive number below 2^52; a string, a bool or a
   group id reads missing). Real chat ids belong only in the host's config, never in source or tests.
2. Credential file: `~/.local/state/kevin-push/bot-token` holds the bot token (`<digits>:<letters>`) on one line.
   It must be a regular file (not a symlink: it is opened with `O_NOFOLLOW`), owned by the user kevin-push runs
   as, mode `0600`, at most 256 bytes. It lives outside the Hermes home on purpose, so no gateway profile reads it
   and a Hermes reinstall does not touch it.

   ```sh
   install -d -m 700 ~/.local/state/kevin-push
   ( umask 077; printf '%s\n' "$TOKEN" > ~/.local/state/kevin-push/bot-token )
   chmod 600 ~/.local/state/kevin-push/bot-token
   ```

3. Check it with the doctor (below). Removing the config key returns kevin-push to the profile sender; the token
   file can then be deleted.

## Doctor check

While `push_telegram_chat_id` is in the config, `bin/limitless-doctor`'s `push sender` row reports the relay
instead of the profile (`push_telegram_relay.readiness`). It is local only: the chat id's type and an `lstat` of
the token file (regular, `0600`, this user's, non-empty, at most 256 bytes). The token is never opened, Telegram is
never contacted, and neither the chat id nor the path is printed. The real output of
`limitless.doctor.push_sender_row` over a made-up `HOME` (synthetic chat id, made-up token):

```text
# push_telegram_chat_id set, no token file
push sender: missing: send-only Telegram relay needs an owner-only bot token file
# token file readable by others (0644)
push sender: missing: send-only Telegram relay needs an owner-only bot token file
# token file 0600, owned by this user
push sender: live: set: send-only Telegram relay
# chat id given as a string
push sender: missing: send-only Telegram relay needs a private numeric chat id
```

`set` means the files are in place, not that Telegram accepted the token; the first real push's log row
(`"how": "telegram"` with a `message_id`) is the proof.

## Tests

`tests/test_push_telegram_relay.py` runs the real `bin/kevin-push` entry point with a stub at the HTTP boundary
(`urllib.request.OpenerDirector.open`) and `subprocess.run` refused, so nothing reaches Telegram and hermes is never
started. It covers the single `sendMessage` POST and its receipt, ignored profile/target overrides, an HTTP error,
a reply for the wrong chat, a permissive or symlinked token, reports, `--once` dedupe, the unchanged profile route
without the key, and the doctor row never opening the token or showing the chat id.

```sh
python3 -I -m unittest discover -s tests -p test_push_telegram_relay.py -v
```
