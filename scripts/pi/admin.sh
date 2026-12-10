#!/bin/sh
# Calls a person's Huxley admin routes, on the Pi (T1.43 hardening; any
# person since T1.66 step 3). `huxley-users admin` reads the admin token
# from that person's env files and sends it, with their connect secret,
# only in headers: never on a command line, in a log or in shell history.
# After the route, key=value query parameters; one `key@-` instead takes
# that value from stdin (one line), for a secret (a Wi-Fi password).
#   scripts/pi/admin.sh grandpa firmware                       # status
#   scripts/pi/admin.sh grandpa firmware-offer version=<v> [force=1]
#   scripts/pi/admin.sh grandpa firmware-offer withdraw=1
#   scripts/pi/admin.sh grandpa dev-cmd 'line=battery cutoff off' [timeout_s=10]
#   printf %s 'wifi addhex ...' | scripts/pi/admin.sh grandpa dev-cmd line@-
# From the Mac: ssh mario@100.75.152.70 "~/huxley-front/scripts/pi/admin.sh grandpa firmware"
set -eu
[ $# -ge 2 ] || { sed -n '8,12p' "$0" | sed 's/^# *//'; exit 2; }
exec "${HUXLEY_USERS:-$HOME/huxley-front/.venv/bin/huxley-users}" admin "$@"
