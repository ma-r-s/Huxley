# Hotspot keeper ("Zona wifi siempre")

A tiny Android app for the phone whose Wi-Fi hotspot the walkie lives on
(triage T1.63, T1.65). Android forgets the hotspot on every restart and has
no setting to remember it, so after the phone dies and is charged again the
walkie stays offline until someone switches the hotspot on by hand. For a
blind user that means days.

It does three things:

1. **Keeps the hotspot on.** An accessibility service with no launcher icon
   checks the hotspot 45 s after the phone starts, 30 s after the hotspot
   goes off, and every 15 minutes. If it is off it switches it on through
   the screen: wakes it, dismisses the lock screen (the phone has no PIN),
   opens the hotspot settings page, clicks the hotspot row by its title (not
   by position) once its state has read the same for 0.9 s, goes home and
   turns the screen off again if it was off. Never during a call. After a
   failure it retries at 2, 5, 10, 30 min, 1 h, then every 2 h.
   Or **keeps it off**, while the phone itself is the device and no walkie
   needs it (the phone trial, T1.67): see "Hotspot off" below.
2. **Keeps itself on.** Android switches an accessibility service off for
   good when its app is force-stopped (Xiaomi's cleaner does that). A
   notification listener, which the system rebinds after a force-stop,
   brings the app back, and the app (granted `WRITE_SECURE_SETTINGS` over
   adb) switches its service back on. The boot receiver and the periodic
   alarm check the same. Measured on the phone: force-stop, back in 1 s;
   crash, back in 14 s; service switched off in Settings, back at the next
   listener connect or alarm (at most 15 min). To switch it off for real,
   uninstall the app (or `pm revoke org.huxley.keeper
android.permission.WRITE_SECURE_SETTINGS` first).
3. **Reports the phone to the Huxley server**: battery, charger, hotspot,
   as `GET /events/phone.status?data=<JSON>` with a bearer token, over
   mobile data (so it arrives while the hotspot is off too). On every
   check, at once on plugging or unplugging the charger, on a percentage
   change (at most once a minute), after each attempt to switch the hotspot
   on. The server's phone skill reminds him to charge it
   ([`docs/skills/phone.md`](../../docs/skills/phone.md)).

No app can start the hotspot directly on Android 16: the tethering service
answers error 14 (`TETHER_ERROR_NO_CHANGE_TETHERING_PERMISSION`) to anything
without `TETHER_PRIVILEGED`, even with "modify system settings" and the hidden
API reachable (measured on the Redmi 14C, HyperOS 3, 2026-12-09). Hence the
screen.

Its accessibility events are limited to the Settings app; its notification
listener is limited to ongoing notifications and reads none of them.

A fourth job is in testing: **assistant mode**, Huxley on the power button
(below).

## Build and install

```bash
clients/hotspot-keeper/build.sh      # aapt2 + javac + d8 + apksigner, no Gradle
clients/hotspot-keeper/install.sh    # adb install + every permission + Xiaomi app ops
```

Build needs `brew install openjdk`, `brew install --cask android-commandlinetools`,
then `sdkmanager "platforms;android-36" "build-tools;36.0.0"`. Kept outside the
repo:

- `~/.android/hotspot-keeper.jks`, the signing key: keep it, or an update
  can't install over the old app.
- `~/.android/hotspot-keeper.env` (mode 600), where the reports go:
  `KEEPER_REPORT_URL=https://<server>/events/phone.status` and
  `KEEPER_REPORT_TOKEN=<the server's HUXLEY_EVENT_TOKEN>`. Without it the app
  reports nothing. The token ends up inside the APK, so `build/` is never
  committed.

On a Xiaomi, `install.sh` needs Developer options > "Depuración USB (ajustes de
seguridad)" and "Instalar vía USB" (both need a Xiaomi account signed in), and
a tap on "Instalar" on the phone within ~8 s for a first install (updates
don't ask).

## Logs

```bash
adb shell cat /sdcard/Android/data/org.huxley.keeper/files/keeper.log
adb logcat -s HotspotKeeper
```

| Line                                                                                           | Means                      |
| ---------------------------------------------------------------------------------------------- | -------------------------- |
| `service.connected ap= src=tether[...]\|broadcast\|unknown version= pct= plugged= report=`     | the service (re)started    |
| `check reason= on= want=on\|off ap= src=`, `check.requested`, `check.changed want=`           | a check                    |
| `ui.start want=`, `ui.open_settings keyguard=`, `ui.click ok=`, `ui.already_on\|off`, `ui.timeout` | the screen path          |
| `enable.ok path=ui\|ui_already_on ms=`, `enable.failed failures= retry_s=`, `disable.ok\|failed` | its result               |
| `ap.state state= prev=`                                                                        | the hotspot changed        |
| `report reason= pct= plugged= hotspot= http= ms=`, `report.failed err=`                        | a report to the server     |
| `battery.plugged now= was=`                                                                    | the charger went in or out |
| `guard.reenabled why=`, `guard.no_permission`, `listener.connected`, `tick.no_service`, `boot` | the self-repair            |

The hotspot's state comes from the sticky `TETHER_STATE_CHANGED` (the
interfaces being shared; `ap0` is the hotspot) and from
`WIFI_AP_STATE_CHANGED` (not sticky). Android hides `ap0` from apps'
interface lists. Unknown means "look": the settings page shows the switch,
and finding it on counts as success. A `uiautomator dump` (test tooling)
unbinds every accessibility service for a moment: expect `service.unbound`
then `service.connected` around one.

## The phone says its battery is low

He can't see the battery, and the server's reminders are heard only at his
next press: on 2026-12-12 the phone went flat with nobody told. So the app
says it itself, from recorded phrases (`PhoneVoice`, no server or signal
needed), when `BatteryVoice` decides:

- 7:00 to 19:00 only (where he lives everyone sleeps by 20:00), never over
  a call or a conversation with Huxley;
- from 17:00 below 80 %, every 45 min ("ponme a cargar esta noche"): it
  loses 3-4 % an hour, so less doesn't last the next day;
- at 30 % every hour, at 10 % every 30 min;
- three times at each level, then it stops until the level has risen 5
  points or the next day: if he couldn't charge it by then, more is
  nagging, and someone else has to help (huxley-watch alerts Mario under
  40 %). A loose cable doesn't start the count over;
- during a book or the radio it is said in a pause of it;
- not for 2 min after it leaves the charger (a plug that slips);
- on the charger after a warning, once: "ya me estoy cargando" (not at night).
  Plugged in but not charging (a dead socket) counts as not charging.

It plays at 60 % volume at least and puts his volume back after. A press
silences it. Log: `battery.say what= pct=`, `voice.say clip=`,
`voice.failed`. The phrases are `server/personas/abuelos/sounds/phone_*.wav`
(`scripts/render_persona_clip.py abuelos phone_battery_low`), packed by
`build.sh`. Rules tested by `tests/BatteryVoiceTest.java`, that day included.

## Quiet nights

From 19:00 to 7:00 no message makes a sound: `GuardListener.hush` asks
Android not to sound or vibrate notifications (a WhatsApp rang at full
volume at any hour). They still arrive, calls still ring, and no volume or
"do not disturb" changes, so if the app stops, the sounds are simply back.
The check is timed to the minute after each edge. Log:
`night.notifications silent=`. On the phone: `adb shell dumpsys notification
| grep mListenerHints` (2 at night, 0 by day).

## WhatsApp stays linked

Huxley reads his messages as a linked device (docs/skills/whatsapp.md), and
WhatsApp unlinks those when its own app isn't used for about 14 days. So
every 4 days, between 10:00 and 17:00 with the screen off and nobody using
the phone, and some network, the app opens WhatsApp for 25 s (the screen
held on, dimmed: his goes off after 15 s), then goes home and turns the
screen off, or once he is done if he pressed meanwhile (`WhatsappKeep`, tested
on the Mac). One that didn't open is tried again 3 h later. Log:
`whatsapp.open`, `whatsapp.opened`, `whatsapp.not_opened front=`,
`whatsapp.closed`.

## The power menu stays away

Held 3.5 s, the power button opens the menu that turns the phone off. Every
restart brings that back, so the app sets `power_button_very_long_press` to 0
when it starts and at every check (`power_menu.off was= now=`). A hold of
about 10 s still restarts the phone: that is in the hardware.

## Updates and logs with no cable

adb over Tailscale (below) is lost at every restart, and only a cable brings
it back. This survives restarts: about every 15 min `UpdateJob` asks the
server (`/companion`, docs/protocol.md) which build to run and installs it
with no tap, and hands in its log when asked and once a day.

```bash
VERSION_CODE=29 ./build.sh && ./ota.sh offer   # the phone installs it within about 30 min
./ota.sh log                                   # ask for its log; prints it when it arrives
./ota.sh status                                # what is offered, what it last sent
./ota.sh withdraw                              # offer nothing
```

- The file comes in 256 KB pieces and resumes where a weak link left it.
- Its own process: a build that crashes at start can still be replaced
  (tried on a simulated phone, 2026-12-13). A build that fails to install
  three times is left alone.
- Installed only with the screen off, and never during a call, a
  conversation, a book or the radio (`update.waits why=`).
- `offer` first asks the server with the build's own address and token: a
  build that couldn't be updated again is refused.
- Android only takes a build signed with the same key (`~/.android/hotspot-keeper.jks`:
  **back it up**, without it nothing can be updated) and with a higher
  `VERSION_CODE`. To go back, build the old code with a higher number.
- Log: `update.armed`, `update.install from= to=`, `update.installed`,
  `update.refused status=`, `update.needs_tap` (the phone wanted a tap: the
  dialog is never shown), `log.sent id=`.

## Sound he can't lose

- **Do not disturb** is switched off at every check (`ringer.dnd_off`).
- **Ringer:** every check (15 min at most) puts the ringer back to the
  maximum if the volume keys took it under 60 % or to silent
  (`ringer.restored`). Never while it rings or in a call.
- **After a restart** it says "ya estoy listo" (7:00 to 19:00, within
  10 min of the boot): he can't tell the phone is back (`voice.say clip=ready`).
- **A short buzz** with the listening tone: it is listening, felt in the hand.

## When a press fails, it says so

Beeps meant nothing to him. The phone's own recorded phrases:

| What happened | He hears | Then |
| --- | --- | --- |
| no signal | "No tengo señal. Espera un rato y prueba otra vez." | the button stays Huxley's: Google needs signal too |
| Huxley can't answer | "Ahora no puedo contestar. Te paso con Google. Cuando suene, dímelo otra vez." | Google opens once it has been said, or at once if he presses again |
| neither can | "Ahora no puedo contestar. Prueba más tarde." | |
| cut off midway | "Perdón, se me cortó. Aprieta el botón y dímelo otra vez." | |
| the call didn't start | "No pude hacer la llamada. Prueba otra vez." | |

If he hasn't heard our listening tone yet, Google opens with no words. A
call that comes in stops the phrase, and Google stays closed. The button
never moves while a press is going on. Log: `talk.fallback why= signal=
gemini=`, `talk.say clip=`.

## One visit with the cable

`VERSION_CODE=N ./build.sh && ./visit.sh` with his phone on USB: installs
the app and what it needs, stops a long hold from opening the power menu,
puts his sound and the button right (`handback.sh`), and turns on adb over
Tailscale until the next restart.

## Hotspot off

While the phone is the device (no walkie), the hotspot only costs battery.
Over the USB cable:

```bash
./hotspot.sh off      # off now, and kept off, restarts included
./hotspot.sh on       # on now, and kept on again, for the walkie
./hotspot.sh status   # what it is set to, and what it is now
```

The setting is the file `files/hotspot_off` (in the app's folder, so an
uninstall puts the hotspot back on); the app checks at once through
`CheckReceiver` (only the shell may poke it: `android.permission.DUMP`).
Switching off goes through the settings page like switching on, about 3 s
with the screen briefly awake; the script waits until it has read as asked
for 10 s. Changed while a switch runs, the app turns it the other way
right after (`check.changed`). While it is kept off, a hotspot switched on
by hand goes off again 30 s later, and the report says `hotspot=disabled`
(the server warns only on `off`). The hand-back's read-back says which way
it is kept. Going back to the walkie also needs the server's persona back
on the walkie (T1.67).

## Remote access (from Mario's Mac, anywhere)

So the app can be fixed and read while the phone stays with him (2026-12-11):

- **Tailscale** on the phone, signed in with Mario's account, so the phone
  has a fixed `100.x` address in his tailnet over mobile data. It is the
  phone's always-on VPN (`always_on_vpn_app`, the system starts it at boot
  and restarts it), without lockdown (`always_on_vpn_lockdown 0`: his
  internet never depends on it), and exempt from battery limits. Turn off
  "Use Tailscale DNS" in its settings: his lookups then never depend on it
  either.
- **`./remote.sh`** does it all: connects and shows the battery, the app's
  version, who has the power button, the network and the app's last log
  lines; `./remote.sh screen` opens the screen (scrcpy); `./remote.sh
  <command>` runs any command or script here against his phone (`./remote.sh
  ./handback.sh --check`, `./remote.sh adb install -r build/hotspot-keeper.apk`).
  When the phone doesn't answer it says which case it is.
- **adb over the network**: `adb tcpip 5555` once over USB, then from the
  Mac `adb connect <phone 100.x>:5555`. Measured over LTE alone (Wi-Fi off,
  -118 dBm, 2026-12-11): a direct path, 0.1 s a command, his 126 KB log
  pulled in 2 s. The Mac's key never expires
  (`adb_allowed_connection_time 0`). Every script here then works from afar
  with `ANDROID_SERIAL=<phone 100.x>:5555` (the cable and the network are
  two devices to adb). The screen: `scrcpy -s <phone 100.x>:5555`.
- **Restarts are the weak spot**: Android forgets `adb tcpip` at every
  restart (a flat battery, an update). Wi-Fi is left off on his phone (his
  home has none), and Xiaomi's updater downloads only over Wi-Fi by default,
  so an update shouldn't come; the updater itself can't be disabled (a
  system package). Tailscale should come back at a restart as the always-on
  VPN (not yet seen: a restart test costs the remote access). Tailscale comes back by itself, adb does not: it
  needs the cable once more. Nothing in the app can turn it back on (no
  root; wireless debugging needs Wi-Fi, which his home doesn't have).

## The phone itself

Set up on 2026-12-09 for someone who is blind and has never used a
smartphone's screen. He answers calls with the usual swipe and holds the
power button for Google's assistant. Everything else was cleared away
without changing either of those habits.

- **Apps removed for user 0** (`pm uninstall --user 0`): the ones never
  opened, plus Xiaomi, Facebook and shopping preloads.
  - 26 are still on the system image. Bring one back with
    `adb shell cmd package install-existing <package>`.
  - 18 were installed as ordinary apps (Temu, Spotify, MacroDroid, Shizuku,
    Files, Find My Device, ...) and only come back from the Play Store.
  - Xiaomi refuses to remove five, so they are disabled instead: screen
    recorder, scanner, compass, notes and weather. `pm enable <package>`
    undoes it.
- **No icons anywhere.** Every launcher icon is on the launcher's hidden
  list, a JSON list in `settings get secure miui_home_hide_app_list`. Each
  entry's `mHashCode` is `Arrays.hashCode(new Object[]{package, activity, "0"})`.
  - Hidden apps still open by voice and from notifications.
  - Show them all again with
    `adb shell settings put secure miui_home_hide_app_list '[]'`.
  - The home layout is locked (launcher settings, "Fijar el diseño de la
    pantalla de inicio").
  - Dragging an icon to the trash target on this launcher uninstalls the
    app; it does not just remove the icon.
- **Settings changed:**
  - The screen turns off after 15 s instead of 60 s. He can't see it, and
    the battery also runs the hotspot.
  - Charging sound and vibration are on.
- **Already right and left alone:** the caller's name is announced on every
  call, the power button ends a call, and ring and call volume are at
  maximum.

## Assistant mode: Huxley on the power button (T1.67, testing)

He already calls people by holding the power button and talking to Gemini,
4-5 times a day. Assistant mode puts Huxley behind the same hold, with
nothing new to learn: hold the button, it sounds, talk, and it answers when
he stops talking.

- **The hold.** The app holds the phone's assistant role
  (`AssistService`), so the system opens `AssistSession` on every hold, from
  a locked dark screen too (measured: 0.1 s). The session shows nothing; it
  starts `TalkService` (a foreground service, microphone + media) and goes.
- **Listening.** The mic runs from the press. A rising two-note tone says
  "Huxley hears you"; it waits for the server's socket (at most 1.5 s), so
  in an outage he never hears it. The release of the button never reaches an
  app, so the phone decides when he has finished: an energy detector over a
  noise floor it remembers between presses, 2 s of quiet after speech ends
  the turn (quiet is near the floor, or 16 dB under his own voice, so a
  TV doesn't hold it open: `Quiet.java`), 15 s at most, a second press once
  he has spoken means "I'm done" (`why=press`), nothing heard in 7 s drops the press (falling
  tone). An all-zero mic (the system silencing us: a call, another app) is
  a spoken phrase, never a silent wait. The 2 s was checked against his own
  speech: run over his 716 walkie presses (Oct 1 to Dec 9), it would have
  cut 9 (1.3 %) while he was still talking, after pauses of 2.2 to 4.9 s
  anywhere in a sentence; 3 s would still cut 5 and slow every turn. The
  tones sit at about -18 LUFS, just over Huxley's voice (-20).
- **The answer** plays on the loudspeaker at the media volume (the volume
  keys change it while Huxley talks; "súbele el volumen" sets it through the
  server's `set_volume`, never below 20 %, so he can't turn Huxley into
  silence). When a press starts a session, and again before every
  listening tone, the volume is lifted to 60 % at least, unmuted first
  (v40): the volume keys sit just above the power
  button, his fingers took it to nothing several times a day, and the old
  20 % floor left the tone at -34 dB at the mic (-11 dB from 40 % up). He
  didn't hear it and waited in silence: 46 % of those presses were dropped,
  18 % over 80 % (his first five days). A level he asked for by voice holds
  for 12 h instead, quieter or louder. `talk.press` and `talk.end` log the
  volume (`vol=7/15`, `m` when muted), `talk.volume_key` every change of it
  during a session, with the ms since his press. The app reports its real level (`system.volume`) at each
  connect and after each change, so "louder" steps from what the phone is
  at, keys included, not from the last level the server sent. It listens only when he
  presses, after a question too: he presses and answers. (Until v37 a
  question opened the mic by itself; with people around, it heard the room
  instead of him, and Mario found it annoying: 2026-12-13.) A radio or a
  book keeps playing
  until it ends or the next hold. The session ends 3 s after the last sound
  (a reminder that fires at the turn's end gets heard), or at once when a
  call starts ringing.
- **Calls by name.** The server's phone skill (`call_phone_contact`, on when
  the persona sets `phone: {calls: true}`) asks the app; the app matches the
  name against the phone's own contacts (accents and case ignored; the
  contact's default number, else a mobile). It dials without asking only
  for the whole name, or when every word said is a word of one name. Part
  of a name, a name that only sounds like it (b/v, s/z, ll/y, g/j, silent h,
  one letter off: transcriptions spell names every way) or one word of two
  is `confirm`: the model asks "¿Llamo a ...?" and calls again with that
  exact name. Then `ambiguous` with the names, `not_found` or
  `no_permission`. The contact list never leaves the phone. It dials
  (`TelecomManager.placeCall`) once he has heard who: after the answer the
  model speaks since the phone said yes (or 8 s after the last sound if it
  says nothing), unless the server cancelled it (`phone.call_cancel`: the
  app answered after the server had given up waiting) or a new hold came
  first. A call not dialled in 20 s is dropped and he is told
  (`talk.call_expired`): one held back by a stream that never ended rang
  out by itself 5 min later (2026-12-13). One person saved under two names
  with the same number is one contact, and when a name is misheard the
  nearest one is offered ("¿Llamo a ...?") instead of a list.
- **No server: Gemini.** Only the system's own hold can open Gemini over the
  lock screen (an app starting it gets no window, or Google's "choose an
  assistant" page while it isn't the assistant: both measured). So the app
  keeps the button pointed at whichever works, by writing the active
  voice-interaction setting (the role stays ours; `WRITE_SECURE_SETTINGS`):
  every keeper check (15 min, every 2 min while on Gemini) sends a plain
  HTTP request to the talk URL, a 4xx means up (the server answers 426, or
  401 behind a connect secret; the tunnel with nothing behind it answers
  5xx; a 2xx or 3xx is something else answering, a captive portal). A press that finds no
  server anyway (an outage that just started) switches the button to Gemini
  and opens Gemini on the unlocked phone through `WakeActivity`, about 1 s
  after the press, with no Huxley sound first if he heard none. Measured end
  to end on the phone, locked and dark: no server, Gemini listening in 1 s;
  server back, the button is Huxley's again at the next check. The 2-minute
  recheck has its own alarm, so it never delays the hotspot's. HyperOS lines
  inexact alarms up on 5-minute steps, so in practice it comes 2-5 min after
  it was set (measured).
- **Failures only a press can see** also go to Gemini, and the button stays
  there for a while even though the server answers the check: the server
  refuses the phone (an HTTP 4xx upgrade: 30 min), no voice session within
  6 s of the press (10 min), a protocol mismatch (30 min), or the provider
  refusing the account (the server's spoken "can't right now", then 30 min).
  No answer at all (15 s after he stops, or the server's wait blips stopping
  for 5 s) holds it 5 min; so does nothing at all from the server 5 s after
  the end of his speech went out (it acknowledges within milliseconds: a
  silent server means the uplink died, which a stalled mobile link took
  40 s to show as a closed socket). A press that never speaks is ended by closing the
  socket without `ptt_stop`; the server drops a press its client left
  (`coord.press_abandoned`). Any failure inside the app's own code ends in
  Gemini (or the error sound), never in a dead app. A press the server dropped
  (too short, silent) is the falling tone. A connection that dies mid-answer
  is "se me cortó"; twice within 30 min, with no answer heard whole in
  between, means his signal can't carry Huxley right now (the check, a few bytes, still passes), so the button
  goes to Gemini for 10 min (`talk.lost_twice`).
- **A bad uplink never freezes it.** Everything runs on one thread that never
  blocks: the socket has its own writer thread, a write stuck for 3 s (or
  2 MB queued) closes the socket, and the reader gives up after 60 s of
  silence (the server pings every 20 s). A mic that stops delivering is a
  spoken phrase, not a silent wait.
- **Opus both ways** (the server's `?audio=opus`, docs/protocol.md), with
  Android's own codecs: asked for once they pass a self-test (encode 100 ms,
  decode it back; once per app start, on its own thread, and a press waits
  for it at most 0.3 s), used once the server's hello confirms it. Each 20 ms mic frame is one packet at 32 kbit/s; the answer
  comes as 60 ms packets, decoded at 48 kHz and halved to 24 kHz. The
  same question and answer on the phone: 7 KB up and 21 KB down as Opus,
  211 KB and 355 KB as PCM in JSON. An encoder that
  fails finishes the press as PCM (the server takes both). A decoder that
  can't be made, or fails 3 packets in a row, would leave every answer
  silent while the server hears him: Opus goes off until the app restarts
  and the press ends in a phrase and Gemini (`talk.opus_disabled`); the
  next press is PCM. Measured on the phone: the server transcribes its
  Opus, and its decoded answer (dumped by a test build) transcribes back
  correctly. What Opus can't fix, measured here on one bar of LTE (-123 dBm,
  SINR -3 dB): the uplink froze for ~10 s at a time and then delivered
  everything at once, 8 KB or 100 KB alike; the 5 s check above sends him to
  Gemini. His home has no Wi-Fi: there it runs on his mobile data, which
  carried the walkie's voice (through this phone's hotspot) for two months
  and carries his Gemini questions every day, but has never been measured
  with this app.

Build and switch:

```bash
KEEPER_TALK_URL=wss://<server> ./build.sh   # or put KEEPER_TALK_URL (and KEEPER_TALK_TOKEN) in the env file
./install.sh
./assistant.sh on        # Huxley on the hold (grants mic, contacts, calls)
./assistant.sh off       # Gemini on the hold, exactly as before
./assistant.sh status
```

**Testing against a server on the Mac**, over the USB cable:
`KEEPER_TALK_URL=ws://localhost:8766` and `adb reverse tcp:8766 tcp:8766`
(plain `ws://` is accepted for localhost only, by `build.sh` and by
`res/xml/network_security.xml`; anything else must be `wss://`).
Unplugged, the server is unreachable and the hold goes to Gemini.
`KEEPER_TALK_INJECT=1` builds a test app that plays
`/sdcard/Android/data/org.huxley.keeper/files/inject.wav` (PCM16 24 kHz mono,
44-byte header) instead of the mic when that file exists: speech made with
`say -o` and ffmpeg, so a test plays nothing on the Mac. Press with
`adb shell input keyevent --longpress KEYCODE_POWER`. A test build also
writes what played (the server's audio, not the tones) to `heard.pcm` in
the same folder, PCM16 24 kHz mono, one session's worth: `whisper-cli` on
the Mac checks it without a sound. An `opus_break` file there makes
every decode fail (the broken-decoder path).

`tests/run.sh` tests the Android-free parts on the Mac (contact matching,
the volume floor, when an answer asks him something; the WebSocket client
against a local server, including an uplink that stops taking data), no
phone needed.

**Giving the phone back to him** after work over USB: `./handback.sh`
(the button back on Gemini, the test files removed, ringer
NORMAL, every stream unmuted at its old level, then all of it read back),
or `./handback.sh --huxley <apk>` to keep Huxley, which refuses a build that
isn't `wss://` without injected speech. `./handback.sh --check` only reads
and reports. It exits non-zero until every line is right.

Logs (`adb logcat -s HotspotKeeper`, and the app's log file): `assist.show`,
`talk.press`, `talk.listen` (floor), `opus.selftest` (ok, packets,
samples, the decoder's out_hz; once per app start), `talk.connected`,
`talk.hello` (audio = opus, pcm, or pcm_server: asked, but the server has no
libopus), `talk.opus_encode_failed`, `talk.opus_decode_failed`,
`talk.opus_disabled`, `talk.state`,
`talk.speech_start`, `talk.end` (`why` = silence, no_speech, max_length,
mic_silenced, mic_failed; speech, floor and peak dB), `talk.volume` (level, index), `talk.lost_twice`, `talk.no_ack`,
`talk.call` (status, count and match score only, never names), `talk.call_cancelled`,
`talk.dial`, `talk.press_dropped`, `talk.refused`, `talk.no_answer`,
`talk.closed` (why), `talk.ws_open` (ms to the open socket, even when the
press had already given up on it), `talk.connect_failed` (HTTP code, ms), `talk.speaking_stuck`,
`talk.crash` (exception and where), `talk.fallback` (why, heard_tone,
hold_min), `talk.done` (why, up_kb and down_kb over the session's
sockets); `assist.check` (up, HTTP code,
held_s), `assist.mode` (to, why, ok), `assist.hold`, `assist.press_failed`.
Each report to the server carries `assistant` = `huxley`, `gemini` or `off`.

Left alone: the 3 s very long press still opens the power menu, as it did
with Gemini.

## Why not MacroDroid

Tried in October: its hotspot action needs Shizuku on Android 16 (dies on
every restart, and restarting it needs Wi-Fi the phone doesn't have) or an
experimental coordinate-tapping mode, and its free tier now stops every
3 days unless an ad is watched.
