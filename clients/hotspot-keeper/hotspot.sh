#!/usr/bin/env bash
# The phone's hotspot switch, over the USB cable. The keeper app keeps the
# hotspot the way this last said, across restarts, until it is set again.
#
#   ./hotspot.sh off      off, and kept off (the phone is the device: no walkie)
#   ./hotspot.sh on       on, and kept on (the walkie needs it), as always before
#   ./hotspot.sh status   what it is set to, and what the hotspot is now
#
# The app switches it through the settings page, as it always has: the
# screen wakes for a few seconds, then goes home and off again.
set -uo pipefail
P=org.huxley.keeper
FILES=/sdcard/Android/data/$P/files
sh() { adb shell "$@" | tr -d '\r'; }

now_state() {
  # Read whole first: grep -q stopping early would fail the pipe (pipefail).
  local t
  t=$(sh dumpsys tethering)
  if grep -Eq '^ +(softap|ap|ap_br_ap)[0-9]+ - TetheredState' <<<"$t"; then echo on; else echo off; fi
}

cmd=${1:-status}
case "$cmd" in
  off) sh touch "$FILES/hotspot_off" || exit 1 ;;
  on) sh rm -f "$FILES/hotspot_off" || exit 1 ;;
  status) ;;
  *) echo "usage: $0 on|off|status" >&2; exit 2 ;;
esac

if [ "$cmd" != status ]; then
  sh am broadcast -n "$P/.CheckReceiver" >/dev/null
  echo "== switching it $cmd (the screen may wake for a few seconds)"
  # Done once it reads as asked for 10 s: a switch already running the other
  # way passes through it first (the app then turns it back, ~5 s later).
  steady=0
  for _ in $(seq 1 45); do
    sleep 2
    if [ "$(now_state)" = "$cmd" ]; then steady=$((steady + 1)); else steady=0; fi
    [ $steady -ge 5 ] && break
  done
fi

if [ -n "$(sh ls "$FILES/hotspot_off" 2>/dev/null)" ]; then set_to=off; else set_to=on; fi
state=$(now_state)
echo "== set to: $set_to (kept $set_to, restarts included)"
echo "== hotspot now: $state"
[ "$state" = "$set_to" ] || { echo "NOT YET: the app retries in 2 min; ./hotspot.sh status, and keeper.log" >&2; exit 1; }
