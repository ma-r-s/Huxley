#!/bin/sh
# Deploys huxley-front and the edge ring's Huxleys to the Pi (docs/multi-user.md).
# Run from a Mac checkout, on the commit to deploy (clean tree):
#   scripts/pi/deploy-front.sh [--force]
# First it waits (up to 10 min) until nobody on the edge ring is using their
# Huxley (`huxley-users busy --ring edge`: pressed or spoke in the last 3 min,
# a stream playing, something waiting to be heard), before touching
# anything; a person file that doesn't read stops it. Right before the
# front restarts it asks again (up to 10 min more, then goes ahead: the
# new code is already in place), and each edge Huxley restarts only once
# its person is idle (`render --restart --when-idle`; still busy after 10
# min: rendered, not restarted, and it says how to finish). --force skips
# both waits. The stable ring (~/huxley, grandpa's checkout) is never
# touched: the commit goes to its own ref (`front`), the front runs from
# ~/huxley-front. The unit template is shared by both rings (see
# docs/multi-user.md, cutover).
set -eu
pi="${HUXLEY_PI:-mario@100.75.152.70}"
force="${1:-}"
here="$(cd "$(dirname "$0")/../.." && pwd)"
if [ -n "$(git -C "$here" status --porcelain -- server scripts clients/pwa)" ]; then
  echo "uncommitted changes under server/, scripts/ or clients/pwa/: commit first"; exit 2
fi
commit="$(git -C "$here" rev-parse HEAD)"
echo "building the app"
(cd "$here/clients/pwa" && bun install --frozen-lockfile >/dev/null && bun run build >/dev/null)
if [ "$force" != "--force" ]; then
  ssh -o BatchMode=yes "$pi" sh -s <<'REMOTE'
users="$HOME/huxley-front/.venv/bin/huxley-users"
[ -x "$users" ] || exit 0
# Only a huxley-users from before `busy` (T1.66 step 2) means go ahead.
help=$("$users" busy --help 2>/dev/null) || { echo "no busy check on the Pi yet: going ahead"; exit 0; }
case "$help" in *--wait*) "$users" busy --ring edge --wait 10 ;; *) "$users" busy --ring edge ;; esac
code=$?
[ "$code" -eq 0 ] && exit 0
echo "not deploying (busy exit $code: 3 someone is using their Huxley, 4 a person file doesn't read); deploy later, or --force"
exit "$code"
REMOTE
fi
echo "pushing ${commit%"${commit#???????}"} to the Pi's front ref"
git -C "$here" push -q -f "ssh://$pi/home/mario/huxley.git" "$commit:refs/heads/front"
ssh -o BatchMode=yes "$pi" sh -s "$commit" <<'REMOTE'
set -eu
commit="$1"
uv="$HOME/.local/bin/uv"
[ -d "$HOME/huxley-front/.git" ] || git clone -q "$HOME/huxley.git" "$HOME/huxley-front"
cd "$HOME/huxley-front"
git fetch -q origin front
git checkout -q --detach "$commit"
"$uv" sync -q --all-packages --extra web --frozen
# The rides skill's browser (T1.71, docs/skills/rides.md): fetched once, a check after.
.venv/bin/playwright install chromium-headless-shell >/dev/null
mkdir -p "$HOME/.config/huxley-front" "$HOME/.config/systemd/user" "$HOME/huxley-people" "$HOME/.local/bin" "$HOME/.local/share/huxley-front"
chmod 700 "$HOME/.config/huxley-front" "$HOME/huxley-people" "$HOME/.local/share/huxley-front"
cp scripts/pi/huxley-front.service scripts/pi/huxley-person@.service scripts/pi/huxley-people.slice "$HOME/.config/systemd/user/"
[ -f "$HOME/.config/huxley-front/front.toml" ] || cp server/front/front.example.toml "$HOME/.config/huxley-front/front.toml"
if [ ! -f "$HOME/.config/huxley-front/openai.env" ]; then
  (umask 077; echo "# HUXLEY_OPENAI_API_KEY=... (the huxley-testers project's key)" > "$HOME/.config/huxley-front/openai.env")
fi
ln -sf "$HOME/huxley-front/.venv/bin/huxley-users" "$HOME/.local/bin/huxley-users"
REMOTE
echo "copying the app"
rsync -a --delete "$here/clients/pwa/dist/" "$pi:huxley-front/clients/pwa/dist/"
ssh -o BatchMode=yes "$pi" sh -s "$force" <<'REMOTE'
set -eu
force="${1:-}"
users="$HOME/huxley-front/.venv/bin/huxley-users"
systemctl --user daemon-reload
systemctl --user enable -q huxley-front
if [ "$force" != "--force" ]; then
  "$users" busy --ring edge --wait 10 || echo "restarting the front anyway: the new code is in place"
fi
systemctl --user restart huxley-front
idle="--when-idle"; [ "$force" = "--force" ] && idle=""
rendered=0
"$users" render --ring edge --restart $idle || rendered=$?
i=0
until curl -sf -o /dev/null --max-time 2 http://127.0.0.1:8790/api/health; do
  i=$((i+1)); [ $i -lt 20 ] || { echo "huxley-front didn't answer: journalctl --user -u huxley-front -o cat"; exit 5; }
  sleep 1
done
echo "huxley-front up at $(git -C "$HOME/huxley-front" rev-parse --short HEAD)"
[ "$rendered" -eq 0 ] || { echo "not everyone rendered and restarted (above)"; exit "$rendered"; }
REMOTE
