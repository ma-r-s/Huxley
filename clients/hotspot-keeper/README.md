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
| `check reason= on= ap= src=`                                                                   | a check                    |
| `ui.start`, `ui.open_settings keyguard=`, `ui.click ok=`, `ui.already_on`, `ui.timeout`        | the screen path            |
| `enable.ok path=ui\|ui_already_on ms=`, `enable.failed failures= retry_s=`                     | its result                 |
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

## Why not MacroDroid

Tried in October: its hotspot action needs Shizuku on Android 16 (dies on
every restart, and restarting it needs Wi-Fi the phone doesn't have) or an
experimental coordinate-tapping mode, and its free tier now stops every
3 days unless an ad is watched.
