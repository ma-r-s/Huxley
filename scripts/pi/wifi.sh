#!/usr/bin/env bash
# Now `scripts/pi/people wifi PERSON ...` (T1.66 plan v3, one vocabulary;
# on the Pi: `huxley-users wifi`); this name is kept for old notes.
#   scripts/pi/wifi.sh grandpa add "Home Wi-Fi"   # asks for the password, hidden
#   scripts/pi/wifi.sh grandpa forget "Old Wi-Fi" # any network but the one in use
#   scripts/pi/wifi.sh grandpa list               # what the walkie knows
exec "$(dirname "$0")/people" wifi "$@"
