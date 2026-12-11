#!/usr/bin/env bash
# Gives the phone back to him after work over USB: the state he expects,
# read back so nothing is half done. A silent ringer or an earpiece at 1 of
# 11 means he misses or can't hear his calls, and he can't see to fix it.
#
#   ./handback.sh --check                  read only: what would be wrong
#   ./handback.sh                          the button back on Gemini, sound back
#   ./handback.sh --huxley build/x.apk     the button stays on Huxley: only for
#                                          a production build (wss://, no
#                                          injected speech), already installed
#
# Sound back means ringer NORMAL and every stream unmuted at the level it
# had before the tests (2026-12-09: call 11 of 11, the rest 15 of 15).
# Override with LEVEL_CALL=.. LEVEL_OTHER=.. if he had other levels.
# No `set -e`: a step that fails is reported and the rest still run, so the
# phone is never left half restored, and the read-back always runs.
set -uo pipefail
cd "$(dirname "$0")"
P=org.huxley.keeper
SDK=${ANDROID_SDK_ROOT:-/opt/homebrew/share/android-commandlinetools}
AAPT2=$SDK/build-tools/36.0.0/aapt2
LEVEL_CALL=${LEVEL_CALL:-11}
LEVEL_OTHER=${LEVEL_OTHER:-15}
# stream type: 0 call, 1 system, 2 ring, 3 music (Huxley's voice too),
# 4 alarm, 5 notification, 11 assistant (Gemini's voice)
STREAMS=(0 1 2 3 4 5 11)
NAMES=(call system ring music alarm notification assistant)

sh() { adb shell "$@" | tr -d '\r'; }
mode=${1:-gemini}
apk=${2:-}
bad=0
note() { echo "  $1"; }
fail() { echo "  WRONG: $1"; bad=1; }

[ "$(adb get-state 2>/dev/null)" = device ] || { echo "no phone on USB" >&2; exit 2; }

level_for() { [ "$1" = 0 ] && echo "$LEVEL_CALL" || echo "$LEVEL_OTHER"; }

if [ "$mode" = --huxley ]; then
  [ -f "$apk" ] || { echo "usage: $0 --huxley path/to/the-installed.apk" >&2; exit 2; }
  url=$("$AAPT2" dump resources "$apk" | grep -A1 'string/talk_url' | sed -n 's/.*"\(.*\)".*/\1/p' | tail -1)
  inject=$("$AAPT2" dump resources "$apk" | grep -A1 'string/talk_inject' | sed -n 's/.*"\(.*\)".*/\1/p' | tail -1)
  want=$("$AAPT2" dump badging "$apk" | sed -n "s/.*versionCode='\([0-9]*\)'.*/\1/p")
  have=$(sh dumpsys package $P | awk '!d && /versionCode=/ {sub(/.*versionCode=/, ""); sub(/ .*/, ""); print; d=1}')
  case "$url" in wss://*) ;; *) echo "refused: the APK talks to '$url', not a wss:// server" >&2; exit 3;; esac
  case "$inject" in false|0) ;; *) echo "refused: the APK plays injected speech (talk_inject=$inject)" >&2; exit 3;; esac
  [ "$want" = "$have" ] || { echo "refused: installed versionCode $have, the APK is $want" >&2; exit 3; }
fi

if [ "$mode" != --check ]; then
  # Sound first: it is what he can't do without (his calls).
  sh cmd audio set-ringer-mode NORMAL >/dev/null || fail "setting the ringer to NORMAL"
  for s in "${STREAMS[@]}"; do
    sh cmd audio adj-unmute "$s" >/dev/null || fail "unmuting stream $s"
    sh cmd audio set-volume "$s" "$(level_for "$s")" >/dev/null || fail "setting stream $s"
  done
  # Test files: speech played instead of the mic, the broken-decoder switch, what played.
  sh rm -f /sdcard/Android/data/$P/files/inject.wav /sdcard/Android/data/$P/files/opus_break \
    /sdcard/Android/data/$P/files/heard.pcm || fail "removing the test files"
  if [ "$mode" = --huxley ]; then
    ./assistant.sh on >/dev/null || fail "giving the button to Huxley"
  else
    ./assistant.sh off >/dev/null || fail "giving the button back to Gemini"
  fi
fi

echo "== the phone as he will find it"
[ -z "$(sh ls /sdcard/Android/data/$P/files/inject.wav 2>/dev/null)" ] \
  && note "no injected speech file" || fail "inject.wav is still there: his presses would play it"
[ -z "$(sh ls /sdcard/Android/data/$P/files/opus_break 2>/dev/null)" ] \
  && note "no broken-decoder switch" || fail "opus_break is still there (a test build would fail every answer)"
[ -n "$(sh ls /sdcard/Android/data/$P/files/hotspot_off 2>/dev/null)" ] \
  && note "hotspot: kept off (./hotspot.sh on, for the walkie)" || note "hotspot: kept on (for the walkie)"
holder=$(sh cmd role get-role-holders android.app.role.ASSISTANT)
case "$mode" in
  --huxley) [ "$holder" = $P ] && note "power-button hold: Huxley" || fail "power-button hold is '$holder', not Huxley" ;;
  --check) note "power-button hold: $holder" ;;
  *) [ "$holder" = com.google.android.googlequicksearchbox ] && note "power-button hold: Gemini, as before" \
       || fail "power-button hold is '$holder', not Gemini" ;;
esac
audio=$(sh dumpsys audio)
# awk reads everything (no early exit): a pipe closed early on a large
# dumpsys is SIGPIPE, which pipefail turns into a failure.
ringer=$(awk '!d && /- mode \(external\) = / {print $NF; d=1}' <<<"$audio")
[ "$ringer" = NORMAL ] && note "ringer: NORMAL" || fail "ringer: ${ringer:-unknown} (he misses calls)"
for i in "${!STREAMS[@]}"; do
  s=${STREAMS[$i]}
  name=${NAMES[$i]}
  got=$(sh cmd audio get-stream-volume "$s" | grep -oE '[0-9]+' | tail -1)
  max=$(sh cmd audio get-max-volume "$s" | grep -oE '[0-9]+' | tail -1)
  want=$(level_for "$s")
  # "- STREAM_SYSTEM (aliased to: STREAM_RING):" or "- STREAM_MUSIC:"
  sname=$(echo "$name" | tr a-z A-Z)
  [ "$name" = call ] && sname=VOICE_CALL
  muted=$(awk -v n="STREAM_$sname" '$1 == "-" && ($2 == n":" || $2 == n) {f=1; next} f && !d && /Muted:/ {print $2; d=1}' <<<"$audio")
  if [ "$got" = "$want" ] && [ "$muted" != true ]; then
    note "$name: $got of $max"
  else
    fail "$name: $got of $max, muted=${muted:-?} (want $want, unmuted)"
  fi
done
if [ "$bad" = 0 ]; then echo "OK: ready for him"; else echo "NOT ready: fix the WRONG lines"; exit 1; fi
