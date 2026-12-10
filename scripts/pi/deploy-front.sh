#!/bin/sh
# Deploys huxley-front and the edge ring's Huxleys to the Pi (docs/multi-user.md).
# Run from a Mac checkout, on the commit to deploy (clean tree):
#   scripts/pi/deploy-front.sh [--force]
# First it waits (up to 10 min) until nobody on the edge ring is using their
# Huxley (`huxley-users busy --ring edge`: pressed or spoke in the last 3 min,
# a stream playing, something waiting to be heard), before touching
# anything; --force skips the wait. The stable ring (~/huxley, grandpa's
# checkout) is never touched: the commit goes to its own ref (`front`),
# the front runs from ~/huxley-front, and only edge people are re-rendered
# and restarted (their open calls reconnect after "waking up").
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
i=0
while :; do
  out=$("$users" busy --ring edge 2>&1) && exit 0
  code=$?
  # 2: a huxley-users from before `busy` existed (or a config error): say so, go on.
  [ "$code" -eq 3 ] || { echo "no busy check ($code): going ahead"; exit 0; }
  [ "$i" -eq 0 ] && printf 'waiting until nobody is using their Huxley:\n%s\n' "$out"
  i=$((i+1))
  [ "$i" -lt 40 ] || { printf 'still busy after 10 min:\n%s\ndeploy later, or --force\n' "$out"; exit 3; }
  sleep 15
done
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
"$uv" sync -q --all-packages --frozen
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
ssh -o BatchMode=yes "$pi" sh -s <<'REMOTE'
set -eu
systemctl --user daemon-reload
systemctl --user enable -q huxley-front
systemctl --user restart huxley-front
"$HOME/huxley-front/.venv/bin/huxley-users" render --ring edge --restart
i=0
until curl -sf -o /dev/null --max-time 2 http://127.0.0.1:8790/api/health; do
  i=$((i+1)); [ $i -lt 20 ] || { echo "huxley-front didn't answer: journalctl --user -u huxley-front -o cat"; exit 5; }
  sleep 1
done
echo "huxley-front up at $(git -C "$HOME/huxley-front" rev-parse --short HEAD)"
REMOTE
