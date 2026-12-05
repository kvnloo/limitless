# Form (mobile)

Expo Router app for Limitless Form: film or import a set, get the overlay, score, cues and per-rep report from the
Form server (`limitless/form/`), log workouts, keep coach videos, share your own clips. Finished workouts land in
Limitless as one `strength_training` activity row.

The app holds no health data. It stores two things: the server address and the token (SecureStore on the phone,
localStorage on web). Everything else is read from the server each time.

## Run

```bash
# the server (MediaPipe Heavy, FastAPI); token is optional on 127.0.0.1, required anywhere else
LIMITLESS_FORM_HOME=~/.limitless-form LIMITLESS_FORM_TOKEN=... python -m limitless.form.server --host <tailnet-ip> --port 8787

# the app, for Expo Go on a phone on the same tailnet
cd apps/form && npm install
REACT_NATIVE_PACKAGER_HOSTNAME=<tailnet-ip> EXPO_PUBLIC_FORM_SERVER=http://<tailnet-ip>:8787 npx expo start
```

Scan the QR with the camera (iOS) or Expo Go (Android), then put the token in Settings (gear on Today).
Filming needs a phone; on web, Record imports a file instead.

## Screens

| route | screen | one action |
|---|---|---|
| `/` | Today: open workout, last analysed set, week | Record next set / Start workout |
| `/record` | exercise, camera angle, load, film or import | Record |
| `/set/[id]` | overlay video, score, at most 3 cues, set numbers, per-rep table | Record next set |
| `/workout/[id]` | sets by exercise, quick hand-logged set | Finish workout (writes to Limitless) |
| `/history` | records per lift, fatigue, every workout | — |
| `/library`, `/exercise/[id]` | every spec on the server, what each one tracks and checks | Film a set |
| `/videos` | paste a YouTube link; coach passages and a reference shape | Import coach video |
| `/share/[id]` | overlay clip through the share sheet, text summary; YouTube upload is off | Share video |
| `/settings` | server, token, height, bodyweight | Save |

Rules the screens keep: a number appears only when the server measured it (no scale → "—", never a guess); the
overlay video comes first on the analysis; output is labelled research, not medical advice.

## Check

```bash
npx tsc --noEmit
npx expo export --platform web   # the build the screenshots in the PR come from
```
