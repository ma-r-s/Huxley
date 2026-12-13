#!/usr/bin/env bash
# Everything his phone needs while it is on the cable, in one go (README
# "One visit with the cable"). Safe to run again. Makes no sound itself;
# the app may say its battery, as it would with him.
#   VERSION_CODE=N ./build.sh && ./visit.sh
# Takes the phone on USB only, never one over the network or a simulator.
set -uo pipefail
cd "$(dirname "$0")"
APK=build/hotspot-keeper.apk
P=org.huxley.keeper

usb=$(adb devices -l | awk '$2 == "device" && /usb:/ {print $1}')
[ "$(grep -c . <<<"$usb")" = 1 ] || { echo "plug in his phone, and only it (USB phones seen: ${usb:-none})" >&2; exit 2; }
export ANDROID_SERIAL=$usb
[ -f "$APK" ] || { echo "no $APK: VERSION_CODE=N ./build.sh" >&2; exit 2; }
cp "$APK" "${TMPDIR:-/tmp}/visit.apk" && APK=${TMPDIR:-/tmp}/visit.apk
sh() { adb shell "$@" | tr -d '\r'; }

echo "== the phone: $(sh getprop ro.product.model), $(sh dumpsys battery | awk '/level:/ {print $2}') %"
echo "== its last restarts (a forced one is a button held too long)"
sh getprop persist.sys.boot.reason.history | head -8

echo "== the app"
./install.sh "$APK" || { echo "the install failed: nothing else done" >&2; exit 1; }

echo "== holding the button long no longer opens the power menu"
for ns in global secure system; do
  was=$(sh settings get $ns power_button_very_long_press)
  [ "$was" = null ] && continue
  sh settings put $ns power_button_very_long_press 0
  echo "  $ns: was $was, now $(sh settings get $ns power_button_very_long_press)"
done
echo "== five quick presses (emergency SOS), only shown:"
for ns in global secure system; do sh settings list $ns | grep -iE "emergency_gesture|sos|quick_press" | sed "s/^/  $ns: /"; done

echo "== sound, the button on Huxley, and the read-back"
./handback.sh --huxley "$APK"
ok=$?

echo "== remote access until the next restart (adb over Tailscale)"
adb tcpip 5555
echo "== updates from afar"
sh cmd jobscheduler get-job-state $P 1 2>/dev/null | sed 's/^/  job: /'
echo "Next, off the cable: ./remote.sh, then ./ota.sh offer with a higher VERSION_CODE."
exit $ok
