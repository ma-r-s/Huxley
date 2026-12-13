#!/usr/bin/env bash
# His phone from anywhere, over Tailscale (README "Remote access").
#
#   ./remote.sh                  connect, and how the phone is right now
#   ./remote.sh screen           its screen in a window, to see and use (scrcpy)
#   ./remote.sh <command...>     any command against his phone, e.g.
#                                ./remote.sh ./handback.sh --check
#                                ./remote.sh adb install -r build/hotspot-keeper.apk
#                                ./remote.sh adb shell tail -50 /sdcard/Android/data/org.huxley.keeper/files/keeper.log
set -uo pipefail
cd "$(dirname "$0")"
NAME=redmi-14c
TS=tailscale
command -v tailscale >/dev/null || TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
ip=$("$TS" ip -4 "$NAME" 2>/dev/null) || ip=100.100.1.1
export ANDROID_SERIAL=$ip:5555

# Tailscale knows at once when the phone is off; adb takes minutes to give up.
state=$("$TS" status 2>/dev/null | grep -w "$NAME")
case "$state" in
  *offline*)
    echo "NO: his phone is off or has no signal (${state##*offline, })" >&2
    echo "  its last battery reports are in the server log (phone.status)" >&2
    exit 1
    ;;
esac

# Mobile data stalls for a few seconds now and then: 4 tries before "NO".
ok=0
for try in 1 2 3 4; do
  adb connect "$ANDROID_SERIAL" >/dev/null 2>&1
  if adb shell true >/dev/null 2>&1; then ok=1; break; fi
  [ "$try" -lt 4 ] && sleep 5
done
if [ "$ok" = 0 ]; then
  echo "NO: his phone doesn't answer at $ANDROID_SERIAL" >&2
  echo "  in Tailscale: $("$TS" status 2>/dev/null | grep -w "$NAME" || echo 'not listed')" >&2
  echo "  offline: no signal or flat battery; the server log shows its last report." >&2
  echo "  online but no answer: it restarted, and adb's network mode needs the cable" >&2
  echo "  once: plug it into a computer and run: adb tcpip 5555" >&2
  exit 1
fi

case "${1:-}" in
  "")
    adb shell '
      b=$(dumpsys battery)
      echo "battery: $(echo "$b" | grep -m1 " level:" | tr -dc 0-9)%, charger ac=$(echo "$b" | grep -m1 "AC powered" | grep -oE "true|false") usb=$(echo "$b" | grep -m1 "USB powered" | grep -oE "true|false")"
      echo "app: $(dumpsys package org.huxley.keeper 2>/dev/null | grep versionName | head -1 | tr -d " ")"
      echo "power button: $(cmd role get-role-holders android.app.role.ASSISTANT)"
      echo "network: $(getprop gsm.network.type), wifi $(cmd wifi status | head -1)"
      echo "--- the app, last lines:"
      tail -8 /sdcard/Android/data/org.huxley.keeper/files/keeper.log | cut -c12-160'
    ;;
  screen)
    exec scrcpy --no-audio --max-size 800 --video-bit-rate 2M
    ;;
  *)
    exec "$@"
    ;;
esac
