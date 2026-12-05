#!/bin/sh
# Deploys huxley-front and the people's Huxleys to the Pi (docs/multi-user.md).
# Run from a Mac checkout, on the commit to deploy (clean tree):
#   scripts/pi/deploy-front.sh
# Grandpa is never touched: the commit goes to its own ref (`front`) in the
# Pi's repo, the front runs from its own checkout (~/huxley-front), and his
# server, checkout, units and tunnel are left alone. Restarts every
# person's Huxley (their open calls reconnect after "waking up").
set -eu
pi="${HUXLEY_PI:-mario@100.75.152.70}"
here="$(cd "$(dirname "$0")/../.." && pwd)"
if [ -n "$(git -C "$here" status --porcelain -- server scripts clients/pwa)" ]; then
  echo "uncommitted changes under server/, scripts/ or clients/pwa/: commit first"; exit 2
fi
commit="$(git -C "$here" rev-parse HEAD)"
echo "building the app"
(cd "$here/clients/pwa" && bun install --frozen-lockfile >/dev/null && bun run build >/dev/null)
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
"$HOME/huxley-front/.venv/bin/huxley-users" render --restart
i=0
until curl -sf -o /dev/null --max-time 2 http://127.0.0.1:8790/api/health; do
  i=$((i+1)); [ $i -lt 20 ] || { echo "huxley-front didn't answer: journalctl --user -u huxley-front -o cat"; exit 5; }
  sleep 1
done
echo "huxley-front up at $(git -C "$HOME/huxley-front" rev-parse --short HEAD)"
REMOTE
