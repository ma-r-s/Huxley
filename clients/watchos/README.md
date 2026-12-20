# Huxley for Apple Watch

A native watch client for the Huxley you talk to on your phone: raise the wrist, hold the
screen, speak, let go, hear the answer from the watch. Same server, same persona, same voice.
[DESIGN.md](DESIGN.md) has the why; this page is how to build and run it.

## What it does

- **Hold anywhere** on the screen to talk; let go to send. Holding while Huxley speaks talks
  over it.
- **Double Tap** (Series 9, Ultra 2 and later) starts a hands-free listen; another Double Tap
  or a tap on the screen sends. It sends by itself after 30 s.
- **Talk to Huxley** (a control for Control Center, the Smart Stack and the Ultra's Action
  button; also an App Shortcut for Siri and Shortcuts) opens the app already listening; run
  again, it sends.
- **Complications**: circular, corner and inline open the app; the rectangular one (Smart
  Stack, Modular faces) opens it listening. **Huxley Light** is the same without the coral
  behind the "h" (round and rectangular).
- **Digital Crown**: Huxley's volume.
- The corner button, once something has been said, shows what was said. No settings: the
  persona is yours, chosen on the phone, and the watch follows.
- Replies show as captions, two lines at most, in step with the voice.
- A question that doesn't go through buzzes and says so.
- Where you are, only when Huxley prices a ride: the server asks, the watch answers with
  one fix (when-in-use permission, asked the first time).

## Layout

```
project.yml              xcodegen spec (Huxley.xcodeproj is generated, not checked in)
Config/Base.xcconfig     server host; Config/Local.xcconfig (git-ignored) holds your invite
Packages/HuxleyKit/      protocol, talk state machine, captions, PCM, ring math (swift test)
Huxley/                  the app: SwiftUI, socket, audio, sign-in, glue (TalkModel)
Shared/                  brand colours and the Talk intent, used by the app and the widgets
HuxleyWidgets/           complications and the Talk control
scripts/run.sh           build, install, launch, screenshot (sim or your watch)
scripts/render_icon.py   the Liquid Glass app icon from the site's italic "h"
```

## Build and run

Needs Xcode 27 and `xcodegen` (`brew install xcodegen`).

```bash
cd Packages/HuxleyKit && swift test        # the logic, on the Mac
scripts/run.sh sim -demo speaking          # one state with sample content, screenshot in .screenshots/
scripts/run.sh shots                       # every state, Ultra 49 mm and SE 40 mm
scripts/run.sh sim -server dev:127.0.0.1:8766 -inject time -mute 1 -autopress 3
                                           # a real press against a local Huxley, silently
scripts/run.sh watch                       # build, install and open on your watch over Wi-Fi
```

Debug launch arguments: `-demo <state>` (connecting hint idle listening thinking speaking
ended playing live signedout quota mic), `-server dev:HOST:PORT` (a Huxley server directly,
no sign-in), `-inject time|joke|silence` (a spoken clip, or 1.5 s of nothing, instead of the mic), `-mute 1`,
`-autopress <seconds>`, `-handsfree <seconds>` (the Talk control twice: start, then send),
`-dim 1` (Always On look), `-sheet 1` (what was said), `-quiet 1` (a demo with nothing said yet), `-probe 1` (the connectivity probe
in `Huxley/Debug/Probe.swift`); `-demo widgets` shows the complication marks.

## Signing in

The watch signs in the way the phone app does: a one-time personal link spent once, then a
session cookie kept in the Keychain. Make a link on the Pi (`huxley-users link <person>`),
put only its token in `Config/Local.xcconfig`:

```
HUXLEY_INVITE = <token>
```

and build. The first launch spends it; later builds can leave it in (a spent token is
ignored once a session is stored). The repo is public: never commit `Local.xcconfig`.

If the person has no time zone yet, the watch sends its own once, after `/api/me`, as the
phone app does (`TimeZoneSync`; logged `front.timezone status=`); their Huxley restarts with
it. After that only `huxley-users set` changes it.

## Free signing

Mario's personal team signs it: profiles last 7 days (`scripts/run.sh watch` again renews),
and a watch holds at most 3 self-built apps at a time.

## Logs

`subsystem com.marioruiz.huxley`, categories `talk`, `audio`, `socket`, `front`. On the
simulator `scripts/run.sh` writes them to `.build/sim.log`; on the watch to `.build/watch.log`.
Every phase change is `talk.phase a -> b`; first reply audio is `talk.first_audio ms=`.
A location ask is `talk.location_wanted id=`, its answer `talk.location_answered id= accuracy_m=
age_ms= error=`; the coordinates themselves are never logged.
