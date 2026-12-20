# Huxley on the Apple Watch: design

A watch client for the same Huxley Mario talks to on his phone (`try.ma-r-s.com`, his own
Huxley behind huxley-front). Raise the wrist, hold, speak, let go, hear the answer from the
watch speaker. Seconds, not minutes.

## Rules it follows

- **Walkie-talkie only.** You speak while you hold; Huxley answers after you let go. No open
  mic, no wake word, ever.
- **No text blocks.** Nothing on screen is longer than two lines. The ring and one word say
  what is happening; a two-line caption follows what Huxley says, and fades.
- **The phone app's look.** Coral radial field (lit centre `#EF6050`, the phone's; the
  site's `#E24A4E` through the middle; a dark rim into the bezel), cream type (`#FDF9F7`), the organic white ring that breathes, listens, thinks and speaks.
  Liquid Glass for the few controls there are.
- **Efficient.** The socket and the audio session live only while the app is in front (and
  until a reply finishes). The ring animates at full rate only while something happens; it
  is still in Always On.

## One screen

```
  (bubble)                corner glass button, once something has been said: what was said
                          (the persona is the person's, chosen on the phone; the watch has
                          no settings)
        ( ring )          the whole screen is the talk button
        Listening         one line: what is happening, only when it needs saying
   Because he was         or Huxley's words: two rolling lines in step with the voice,
   outstanding in his     then the closing sentence for 6 s
   field.
```

| State      | Ring                             | Words under it                       | Haptic          |
| ---------- | -------------------------------- | ------------------------------------ | --------------- |
| connecting | dim, slow                        | Connecting, only after 0.9 s         |                 |
| idle       | breathes                         | Hold to talk, until the first reply  |                 |
| listening  | follows the mic, a faint inner ring | Listening (hands-free: Tap to send; the ring is the timer) | start |
| thinking   | lobes turning, a pulsing core    | none                                 | stop (release)  |
| speaking   | follows Huxley's voice           | subtitles                            |                 |
| playing    | flattens into a line with bars   | stream label                         |                 |
| live       | follows the other voice (a call) | Call with <name>                     |                 |
| problem    | shivers once, a symbol inside    | Signed out, Out of time today, ...   | failure         |
| (lost)     | as idle                          | Didn't go through, 8 s or a touch    | failure         |

The ring is large at rest and small while you talk, it thinks or it speaks (and whenever
words are under it): one shrink at the press, one grow when it's over. The words' room
stays while it's small, so the ring never bobs. On a small watch (40 or 41 mm) the small ring
is smaller still, so two lines of words clear the rounded bottom corners (about 15 pt, as on
the Ultra; measured on screenshots). In Always On the field goes nearly black, the
ring freezes, Huxley's words hide (their room stays, so nothing jumps) and the
system dims the corner button.

**What was said.** The one place with more than two lines, because it is for reading what
you missed (noise, the volume down, a number or an address). The corner button appears,
fading in, with the first words of the app's session; its place in the toolbar is held from
the start (an empty, glassless placeholder), so the ring doesn't move when it does
(measured: the same centre within 1 px). It opens what was said since the app opened, in
memory only: their words small in a glass bubble on the right, Huxley's in the serif on the
left, opened on the last thing they asked; the Crown scrolls back. The person's words come
from transcription, often after the reply has begun, so they're placed before that press's
reply; whatever arrives while the next press is still held belongs to the press before it. Hidden in Always On and when the wrist is down (`privacySensitive`).

**Not here, on purpose.** Swiping to a second page: the whole screen is the talk button, so
every touch is a press. Crown paging: the Crown is the volume. Settings: the persona, the
name and everything else are the person's, set once on the phone; the watch follows (the
front picks their persona at connect; the watch asks for none).

Captions roll up like Live Captions: lines are wrapped with the real font's widths, the
newest two are shown, and when a third begins the top one slides away. No ellipsis, ever.
When Huxley finishes, the closing sentence stays (balanced over two lines, a little smaller
if that fits it whole, never under 15.5 pt; if the lines on screen already are it, nothing moves; otherwise one
crossfade). Status lines wrap balanced too, so none ends on a lone word.

A question that doesn't go through (the socket drops before the reply, the session ends, or
25 s pass with nothing back) buzzes and says "Didn't go through": with the wrist down, the
buzz is the only way to know.

## Ways to talk

- **Hold anywhere** on the screen (primary). A touch shorter than 0.22 s is not a press: no
  buzz (a sleeve brushing it shouldn't tick the wrist), "Hold to talk" for 4 s.
- **Double Tap** (Series 9, Ultra 2 and later): starts a hands-free listen; the next Double
  Tap or a tap on the screen sends. Still a deliberate start and a deliberate stop; it sends
  by itself after 30 s.
- **Talk to Huxley**: a Control (Control Center, Smart Stack, the Ultra's Action button) and
  an App Shortcut (Siri, Shortcuts) that open Huxley already listening; run again, it sends
  (press to start, press to send: the Action button as a walkie-talkie). watchOS lists it
  under no app's name: Settings, Action Button, Choose Action, **Control**; then back, the
  new Control row, **Talk to Huxley**.
- **Complications** (circular, corner, inline): open Huxley. The rectangular one (Smart
  Stack, Modular faces) opens it listening. Two to pick from, per face: **Huxley**, the "h" on
  a coral disc (and a coral card), and **Huxley Light**, the coral "h" with nothing behind it
  (and the Smart Stack's grey card), for a face the coral disc shouts on. Light is round and
  rectangular only: the corner and inline ones have no coral behind them anyway.
- **Digital Crown**: Huxley's volume, from the first moment (the screen takes the Crown's focus
  itself; without that nothing moved until a touch). While it turns, a slim level with a speaker
  shows beside the Crown, filling up as it gets louder, ending above the words. It is the only
  mark: watchOS's own green one is a scroll position, going down as the volume goes up, and
  `scrollIndicators(.hidden)` is what hides it (`digitalCrownAccessory(.hidden)` doesn't). It stops
  at 10 %: a brushed Crown must never leave every reply silent. The level goes to the server
  (`client_event system.volume`) after each hello and once the Crown settles, so "louder"
  steps from it, not from whatever another device left there.

## How it connects

- WebSocket to the front's `/ws` with the `hx_session` cookie and the front's `Origin`,
  exactly what the web app sends. watchOS allows a socket only inside an active audio
  session (TN3135): the app activates `.playAndRecord` asynchronously first (bounded at
  5 s), and renews it once 20 s old, as soon as nothing is being recorded or played, at
  the start of a press when older than 6 s, and right after each release (the ~36 s path
  revocation seen on watchOS 26). In Always On the app can't renew, so the socket dies
  silently; a wrist raise past 36 s at rest starts a fresh one at once (seen on the watch:
  otherwise ready for 0.7 s, then Connecting, then a 2 s wait).
- **Screen off.** watchOS suspends an app soon after the screen dims (no touch for a while,
  or the wrist down) unless it runs a background session, and the `audio` background mode
  doesn't keep a `.playAndRecord` reply going through the speaker. Seen 2026-12-20: a 27 s
  reply, all of it on the watch within 2 s, stopped when the screen dimmed. So while
  something is under way (a press that counts, a question waiting for its reply, a reply
  playing) the app holds a frontmost extended runtime session (`Awake`): mindfulness, for
  its hour (self care stops at 10 minutes), and the app stays in front, so a wrist raise
  comes back to it. It ends 10 s after the last busy moment, or when you leave the app.
  Logged `awake.*`, with every scene phase (`talk.scene_phase`) and anything that stops
  the speaker (`audio.session.interrupted`, `audio.engine.config_changed`).
- Replaced by another client (the phone app; close 1001), it does not reconnect on its own,
  or the two would evict each other forever: the next press or wrist raise does. Meanwhile
  the screen shows ready, not "Connecting".
- A socket that drops mid-press, or before the release has left the watch, resends the whole
  press once it's back (the server drops what the dead socket carried). Only a question
  that reached the server whole, then lost its socket, is "Didn't go through". Signed out, out of time or the wrong version mid-press
  drops it instead: nothing could send it.
- Audio: PCM16 24 kHz mono, base64 JSON, both ways (what the front forwards today). The
  front meters each socket's audio (2 s a second, 10 s at once) and drops the excess, so a
  backlog (a press made while the session wakes, or resent) is paced out under it, at 1.6 s
  a second so a network stall can't clump it over. The 25 s reply timer starts when the
  release is actually sent.
- `audio_clear` from the server is its "no answer is coming" (too short, silent, refused)
  and ends the wait, unless it can't be about the release: the finger is still down, the
  release hasn't left the watch, or it's the clear of the press's own interrupt (it comes
  before the server's "listening" status). Never counted: the server's turn can be over while
  its reply still plays here, and a press then interrupts nothing.
- A press during a call only hangs up (the server starts no turn): no wait after it.
- A problem buzzes once, when the front first says it (it says why before it closes), and
  not again on the recheck when you come back, until things work again.
- Location, only when asked: the server sends `server_event location.wanted {id}` while a
  ride is priced (docs/rides.md), and the watch answers `client_event location {id, lat, lng,
  accuracy_m, age_ms}` (strings; 6 decimals; an age, never a timestamp, so the clocks needn't
  agree) or `{id, error: denied | no_fix}`. One Core Location request, best accuracy, when-in-use
  (the prompt shows the first time); after 8 s the last known fix answers with its real age,
  else `no_fix`. An ask while one runs gets the same fix. The `device` event says
  `location: "1"`. Coordinates never reach the log.
- Sign-in: a personal link's token, spent once by a POST to `/join/{token}` with the front's
  `Origin`; the session cookie goes to the Keychain. Mario's own build carries the token in a
  git-ignored `Config/Local.xcconfig` (the repo is public).

## Code

- `Packages/HuxleyKit`: wire protocol, the talk state machine (a pure reducer), captions,
  audio framing, close-code reasons, backoff. Tested on the Mac with `swift test`.
- `Huxley/`: SwiftUI views, the socket (Network framework), audio (AVAudioEngine), haptics,
  the model that glues them.
- `Shared/`: brand colours and the Talk intent (app and widgets).
- `HuxleyWidgets/`: complications and the Talk control.
