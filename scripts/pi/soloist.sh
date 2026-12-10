#!/bin/sh
# Starts (or restarts) a person's own Spotify Soloist on the Pi (T1.66
# step 3): its container and ports as their personas' Spotify skill has
# them, its data in their persona's data folder, the code from their
# ring's checkout, all from `huxley-users where`. Refuses when another
# person's Soloist has the same container name or a port (give one of
# them `spotify: {ws: ..., pcm: ...}` in their person.yaml, then
# `huxley-users render ID`), and while they're using their Huxley.
#   scripts/pi/soloist.sh grandpa --dry-run    # only say what it would run
#   scripts/pi/soloist.sh grandpa              # (re)start it: cuts what it plays
set -eu
usage() { sed -n '9,10p' "$0" | sed 's/^# *//'; exit 2; }
person="${1:-}"
mode="${2:-}"
case "$person" in ''|-*|*[!a-z0-9-]*) usage ;; esac
case "$mode" in ''|--dry-run) ;; *) usage ;; esac
users="${HUXLEY_USERS:-$HOME/huxley-front/.venv/bin/huxley-users}"
where=$("$users" where "$person" --soloist)
eval "$where"
secrets="$DATA/secrets/spotify/values.json"
[ -f "$secrets" ] || { echo "no Spotify secrets for $person ($secrets): pair first" >&2; exit 2; }
echo "$person: $SOLOIST_CONTAINER on 127.0.0.1:$SOLOIST_WS_PORT (control) and :$SOLOIST_PCM_PORT (audio), data $DATA/soloist"
if [ "$mode" = "--dry-run" ]; then echo "dry run: nothing started"; exit 0; fi
"$users" busy "$person" || { echo "not now: $person is using their Huxley (or it can't be told); nothing started" >&2; exit 3; }
SOLOIST_CONTAINER="$SOLOIST_CONTAINER" SOLOIST_WS_PORT="$SOLOIST_WS_PORT" \
  SOLOIST_PCM_PORT="$SOLOIST_PCM_PORT" SOLOIST_DATA="$DATA/soloist" SPOTIFY_SECRETS="$secrets" \
  exec sh "$CHECKOUT/server/skills/spotify/dev/run.sh"
