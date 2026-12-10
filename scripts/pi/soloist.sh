#!/bin/sh
# Now `huxley-users spotify PERSON restart [--dry-run]` (T1.66 plan v3,
# one vocabulary; `status` too); this name is kept for old notes.
#   scripts/pi/soloist.sh grandpa --dry-run    # only say what it would run
#   scripts/pi/soloist.sh grandpa              # (re)start it: cuts what it plays
set -eu
usage() { echo "usage: soloist.sh PERSON [--dry-run]   (now: huxley-users spotify PERSON restart)" >&2; exit 2; }
person="${1:-}"
mode="${2:-}"
case "$person" in ''|-*|*[!a-z0-9-]*) usage ;; esac
case "$mode" in ''|--dry-run) ;; *) usage ;; esac
# shellcheck disable=SC2086  # $mode is empty or one word
exec "${HUXLEY_USERS:-$HOME/huxley-front/.venv/bin/huxley-users}" spotify "$person" restart $mode
