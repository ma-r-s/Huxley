# Hotspot keeper ("Zona wifi siempre")

A tiny Android app for the phone whose Wi-Fi hotspot the walkie lives on
(triage T1.63). Android forgets the hotspot on every restart and has no
setting to remember it, so after the phone dies and is charged again the
walkie stays offline until someone switches the hotspot on by hand. For a
blind user that means days.

The app is an accessibility service with no launcher icon. It checks the
hotspot 45 s after the phone starts, whenever the hotspot reports itself
off, and every 15 minutes (retries after a failure at 2, 5, 10, then 30
minutes). If the hotspot is off it switches it on through the screen: wakes
it, dismisses the lock screen (the phone has no PIN), opens the hotspot
settings page, clicks the hotspot row by its title (not by position), goes
home and turns the screen off again if it was off. Skipped during a call.

No app can start the hotspot directly on Android 16: the tethering service
answers error 14 (`TETHER_ERROR_NO_CHANGE_TETHERING_PERMISSION`) to anything
without `TETHER_PRIVILEGED`, even with "modify system settings" and the hidden
API reachable (measured on the Redmi 14C, HyperOS 3, 2026-12-09). Hence the
screen.

Its accessibility events are limited to the Settings app.

## Build and install

```bash
clients/hotspot-keeper/build.sh      # aapt2 + javac + d8 + apksigner, no Gradle
clients/hotspot-keeper/install.sh    # adb install + every permission + Xiaomi app ops
```

Build needs `brew install openjdk`, `brew install --cask android-commandlinetools`,
then `sdkmanager "platforms;android-36" "build-tools;36.0.0"`. The signing key
is `~/.android/hotspot-keeper.jks` (not in the repo): keep it, or an update
can't install over the old app.

On a Xiaomi, `install.sh` needs Developer options > "Depuración USB (ajustes de
seguridad)" and "Instalar vía USB" (both need a Xiaomi account signed in), and
a tap on "Instalar" on the phone within ~8 s.

## Logs

```bash
adb shell cat /sdcard/Android/data/org.huxley.keeper/files/keeper.log
adb logcat -s HotspotKeeper
```

`service.connected ap= from=sticky|saved|unknown`, `check reason= on= ap=`,
`ui.start screen_was_off=`, `ui.open_settings keyguard=`, `ui.click ok=`,
`ui.already_on`, `enable.ok path=ui|ui_already_on ms=`, `enable.failed retry_s=`,
`ui.timeout`, `ap.state state= prev=`, `boot`, `service.unbound`.

The hotspot's state comes only from the `WIFI_AP_STATE_CHANGED` broadcast: it
isn't sticky, and Android hides the hotspot's interface (`ap0`) from apps. So
the last state is saved per boot (`Settings.Global.BOOT_COUNT`); after a phone
restart the hotspot is always off. Unknown means "look": the settings page
shows the switch, and finding it on counts as success. A `uiautomator dump`
(test tooling) unbinds every accessibility service for a moment: expect
`service.unbound` then `service.connected from=saved` around one.

## Why not MacroDroid

Tried in October: its hotspot action needs Shizuku on Android 16 (dies on
every restart, and restarting it needs Wi-Fi the phone doesn't have) or an
experimental coordinate-tapping mode, and its free tier now stops every
3 days unless an ad is watched.
