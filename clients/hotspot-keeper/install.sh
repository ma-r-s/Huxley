#!/usr/bin/env bash
# Install the hotspot keeper on the phone plugged in over USB and give it
# everything it needs. On a Xiaomi this needs Developer options > "USB
# debugging (Security settings)" on (a Xiaomi account must be signed in).
# Every setting here survives restarts.
set -euo pipefail
cd "$(dirname "$0")"

P=org.huxley.keeper
SVC=$P/.KeeperService
APK=${1:-build/hotspot-keeper.apk}

sh() { adb shell "$@" | tr -d '\r'; }

adb install -r "$APK"

# Start the settings screen from the background, keep running, never dozed.
sh appops set $P SYSTEM_ALERT_WINDOW allow
sh appops set $P RUN_ANY_IN_BACKGROUND allow
sh dumpsys deviceidle whitelist +$P >/dev/null
# Xiaomi app ops (autostart, show on lock screen, start in background).
# Other phones answer "Bad operation": harmless.
for op in 10008 10020 10021; do sh appops set $P $op allow 2>/dev/null || true; done

# Updates itself from the server, with no tap (UpdateJob).
sh appops set $P REQUEST_INSTALL_PACKAGES allow

# The guard: may rewrite the accessibility list (to switch its service back
# on after a force-stop), and its notification listener, which the system
# rebinds after a force-stop, is what brings the app back.
sh pm grant $P android.permission.WRITE_SECURE_SETTINGS
sh cmd notification allow_listener $P/$P.GuardListener

# Turn the accessibility service on, keeping any others.
cur=$(sh settings get secure enabled_accessibility_services)
case ":$cur:" in
  *":$SVC:"*) ;;
  ":null:"|"::") sh settings put secure enabled_accessibility_services "$SVC" ;;
  *) sh settings put secure enabled_accessibility_services "$cur:$SVC" ;;
esac
sh settings put secure accessibility_enabled 1

echo "== installed"
sh dumpsys package $P | grep -m1 versionName
sh dumpsys accessibility | grep -o "$P[^}]*" | sort -u
sh cmd notification list_listeners 2>/dev/null | grep "$P" || echo "listener: not listed"
sh dumpsys package $P | grep -m1 "WRITE_SECURE_SETTINGS: granted=true" || echo "WRITE_SECURE_SETTINGS: not granted"
