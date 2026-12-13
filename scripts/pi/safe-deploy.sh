#!/bin/bash
# Runs ON the Pi, detached. Deploys <commit> once he is idle, then checks the
# server did not get worse; if it did, puts the previous commit back.
#   safe-deploy.sh <commit> [skill that must be ok, ...]
set -u
want=$1; shift
out=/tmp/huxley-safe-deploy.result
say() { echo "$(date -u +%H:%M:%SZ) $*" | tee -a "$out"; }
: > "$out"
cd "$HOME/huxley" || exit 1
prev=$(git rev-parse --short=7 HEAD)
health() { curl -s -m 5 http://127.0.0.1:8765/health; }
ok_skills() { health | python3 -c 'import json,sys
try: print(" ".join(sorted(k for k,v in json.load(sys.stdin)["skills"].items() if v=="ok")))
except Exception: pass'; }
before=$(ok_skills)
say "from $prev to $want; working before: $before"
/tmp/huxley-deploy-remote.sh "$want" --when-idle > /tmp/huxley-safe-deploy.log 2>&1
say "deploy: $(cat /tmp/huxley-deploy.result 2>/dev/null)"
[ "$(git rev-parse --short=7 HEAD)" = "$prev" ] && { say "NOTHING CHANGED, still $prev"; exit 1; }
sleep 45
bad=""
[ "$(health | sed -n 's/.*"commit": "\([0-9a-f]*\)".*/\1/p')" = "$want" ] || bad="health doesn't answer as $want"
after=$(ok_skills)
for s in $before "$@"; do case " $after " in *" $s "*) ;; *) bad="$bad; $s is not ok";; esac; done
[ "$(systemctl --user show -p NRestarts --value huxley)" = 0 ] || bad="$bad; it restarted by itself"
code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' https://walkie.ma-r-s.com/)
[ "$code" = 426 ] || [ "$code" = 401 ] || bad="$bad; the phone's address answers $code"
if [ -z "$bad" ]; then say "GOOD: $want, working: $after"; exit 0; fi
say "BAD:$bad. Going back to $prev"
git reset -q --hard "$prev" && "$HOME/.local/bin/uv" sync -q && systemctl --user restart huxley
for i in $(seq 1 40); do health | grep -q "\"commit\": \"$prev\"" && { say "BACK on $prev, working: $(ok_skills)"; exit 2; }; sleep 2; done
say "THE WAY BACK FAILED TOO: his button opens Google until this is fixed"; exit 3
