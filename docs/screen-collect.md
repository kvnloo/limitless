# Screen collect: phone unlocks into `screen-events.jsonl` over read-only adb

The phone proxy ([sleep.md](sleep.md)) and the screen wakes read `screen-events.jsonl` in the state dir. Nothing
in this repo wrote that file. `bin/limitless-screen-collect` does, from the host that runs limitless, when that
host has adb to the phone (`limitless/screen_collect.py`).

- **Source**: `adb -s <serial> shell dumpsys usagestats`, plus `getprop persist.sys.timezone` for the phone's
  zone. Both are read-only. It never wakes, unlocks or drives the phone's screen, and it sends nothing.
- **Rows**: only an unlock is kept (`KEEP`: `KEYGUARD_HIDDEN`, one of `wake_proxy.PERSON`):
  `{"ts": epoch_ms, "type": "KEYGUARD_HIDDEN", "pkg": "android"}`. `ts` is the line's phone-local time read in
  the phone's zone. The lock itself, a notification or a screen-on is not a row.
- **Append-only**: bytes already in the file are kept as they are; a row whose `(ts, type)` is already there is
  never added again. A rerun or an overlapping dump is `unchanged`. The write is a temp file and a rename, 0600.
- **Dry run by default**: without `--write` nothing is written.
- **Phone**: `--serial`, else `$LIMITLESS_SCREEN_SERIAL`, else config.json `screen_adb_serial` (none by
  default). adb is `$LIMITLESS_ADB_BIN`, else `adb` on PATH. `--connect` tries one `adb connect` first when the
  serial is `host:port`.
- **Phone not reachable**: one skipped run, exit 0. No retry and no loop; the next scheduled run is the retry.
- **Backfill**: `--from-file <dump> --tz <IANA zone>` reads a saved dump instead of the phone.
- **Last run**: with `--write`, `screen-collect.json` in the state dir: `{"at", "ok", "result"}`, where `result`
  is one of the words below.
- **How often**: the phone keeps about one day of these events. Run it at least twice a day; a day with no run
  loses that night for the proxy. Scheduling is a host step: this repo installs no timer.
- **Output**: one line, words only, never a path, device, time or count: `screen events: ` then `added`,
  `unchanged`, `would add (dry run)`, `no unlock in the dump`, `skipped: phone not reachable`,
  `skipped: no phone serial set` or `skipped: phone time zone unknown`. Exit 0, 1 (the state dir could not be
  written) or 2 (usage).

What it changes downstream: the same rows feed `wake_proxy.events_from_screen`, so a host that also runs
`limitless-jobs --send` will start to see screen-event wakes (a wake brief and a habit check-in on a morning
Sleep mode did not cover). Check that before turning the collector on beside a sender.

The proxy stays a proxy: unlocks only say when the phone was picked up. A quiet phone is time away from the
phone, not sleep. No target, no advice.

Synthetic example (made-up lines, phone zone America/Chicago):

```text
$ limitless-screen-collect --from-file dump.txt --tz America/Chicago
screen events: would add (dry run)
$ limitless-screen-collect --from-file dump.txt --tz America/Chicago --write
screen events: added
$ limitless-screen-collect --from-file dump.txt --tz America/Chicago --write
screen events: unchanged
```
