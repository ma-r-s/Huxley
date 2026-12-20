#!/usr/bin/env bash
# Installs Huxley on a Raspberry Pi (or any Debian or Ubuntu computer that
# stays on), and updates it: the same command does both.
#
#   curl -fsSL https://raw.githubusercontent.com/ma-r-s/Huxley/main/install.sh | bash
#
# It installs everything first, then asks for four things: your OpenAI key,
# your Tailscale sign-in (a link to open), your name, and the most to spend
# a month. It ends with a QR code for your phone. Run it again at any point:
# it picks up where it stopped. docs/self-hosting.md says what it puts where.
#
# Settings for unusual setups (put them before `bash`):
#   HUXLEY_ADDRESS=https://huxley.example.com   you already have an https
#       address that reaches this computer's port 8790: no Tailscale
#   HUXLEY_DIR=~/somewhere                      default ~/huxley
#   HUXLEY_REPO, HUXLEY_BRANCH                  a fork or a branch
set -euo pipefail

DIR="${HUXLEY_DIR:-$HOME/huxley}"
REPO="${HUXLEY_REPO:-https://github.com/ma-r-s/Huxley.git}"
BRANCH="${HUXLEY_BRANCH:-main}"
CONFIG="$HOME/.config/huxley-front"
PORT=8790
LOG="$HOME/huxley-install.log"
PACKAGES="git curl unzip build-essential python3-dev ffmpeg libopus0 qrencode"

step() { printf '\n\033[1m%s\033[0m\n' "$*"; }
say() { printf '%s\n' "$*"; }
die() {
  printf '\n\033[31m%s\033[0m\n' "$*" >&2
  exit 1
}

# Run something long with its output in the log, not on the screen.
quiet() {
  local what="$1"
  shift
  printf '  %s...' "$what"
  printf '\n== %s\n' "$what" >>"$LOG"
  local started=$SECONDS
  if "$@" >>"$LOG" 2>&1 </dev/null; then
    printf ' done (%ss)\n' "$((SECONDS - started))"
  else
    printf ' failed\n\n'
    tail -n 15 "$LOG" >&2
    die "\"$what\" failed. The whole log is in $LOG. Running the same command again is safe."
  fi
}

# Like quiet, for a part only one skill needs: a failure is said, not fatal.
optional() {
  local what="$1"
  shift
  printf '  %s...' "$what"
  printf '\n== %s\n' "$what" >>"$LOG"
  local started=$SECONDS
  if "$@" >>"$LOG" 2>&1 </dev/null; then
    printf ' done (%ss)\n' "$((SECONDS - started))"
  else
    printf ' failed: only rides need it (the log: %s)\n' "$LOG"
  fi
}

# With `curl | bash`, the script itself is on stdin: ask the terminal.
ask() {
  local answer
  read -r -p "$1" answer </dev/tty
  printf '%s' "$answer"
}

check_computer() {
  [ "$(uname -s)" = Linux ] || die "This installs on a Raspberry Pi or another Linux computer, not here. (To try Huxley on a Mac, see docs/development.md.)"
  [ "$(id -u)" -ne 0 ] || die "Run this as your normal user, without sudo. It asks for your password when it needs it."
  command -v apt-get >/dev/null || die "This needs Debian, Raspberry Pi OS or Ubuntu (apt)."
  case "$(uname -m)" in
    aarch64 | x86_64) ;;
    *) die "This needs a 64-bit system, and this one is $(uname -m). On a Raspberry Pi 3 or newer, install \"Raspberry Pi OS (64-bit)\" with Raspberry Pi Imager." ;;
  esac
  [ -d /run/systemd/system ] || die "This needs systemd (inside a container there usually is none)."
  (: </dev/tty) 2>/dev/null || die "This asks you questions, so run it in a terminal."
  local free_gb ram_mb
  free_gb=$(($(df -Pk "$HOME" | awk 'NR==2 {print $4}') / 1048576))
  ram_mb=$(($(awk '/^MemTotal/ {print $2}' /proc/meminfo) / 1024))
  [ -d "$DIR/.git" ] || [ "$free_gb" -ge 4 ] || die "Huxley needs 4 GB of free space, and there are $free_gb GB here."
  [ "$ram_mb" -ge 1700 ] || say "This computer has $ram_mb MB of memory. Huxley is meant for 2 GB or more: it may be slow."
}

install_packages() {
  step "1 of 4: Installing (about 10 minutes the first time)"
  local missing=""
  for package in $PACKAGES; do
    dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -q "ok installed" || missing="$missing $package"
  done
  if [ -n "$missing" ]; then
    say "  Your password may be asked for, to install system packages."
    sudo -v </dev/tty
    quiet "Finding system packages" sudo apt-get update
    # shellcheck disable=SC2086
    quiet "Installing system packages" sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends $missing
  fi
  export PATH="$HOME/.local/bin:$HOME/.bun/bin:$PATH"
  command -v uv >/dev/null || quiet "Installing uv (runs Python)" sh -c 'curl -fsSL https://astral.sh/uv/install.sh | sh'
  command -v bun >/dev/null || quiet "Installing bun (builds the app)" sh -c 'curl -fsSL https://bun.sh/install | bash'
}

get_code() {
  if [ ! -d "$DIR/.git" ]; then
    [ ! -e "$DIR" ] || die "$DIR already exists and isn't Huxley. Move it, or choose another place with HUXLEY_DIR=..."
    quiet "Downloading Huxley" git clone --depth 1 --branch "$BRANCH" "$REPO" "$DIR"
  else
    local changed
    changed="$(git -C "$DIR" status --porcelain --untracked-files=no)"
    if [ -n "$changed" ]; then
      printf '\n%s\n' "$changed" >&2
      die "You changed these files in $DIR, and updating would lose that. Keep a copy somewhere else, run: git -C $DIR checkout . and then this command again."
    fi
    quiet "Downloading the latest Huxley" git -C "$DIR" fetch --depth 1 "$REPO" "$BRANCH"
    git -C "$DIR" reset -q --hard FETCH_HEAD
  fi
  quiet "Installing its parts" uv sync --project "$DIR" --all-packages --extra web --no-dev --frozen
  # Rides (T1.71) work Uber's web page in a browser with no screen:
  # Playwright's headless Chromium and the system parts it lists as
  # missing (the password only when something is).
  local pw="$DIR/.venv/bin/playwright"
  if "$pw" install-deps --dry-run chromium-headless-shell 2>/dev/null | grep -q '^Missing system dependencies'; then
    sudo -v </dev/tty
    optional "Installing the browser's system parts" sudo "$pw" install-deps chromium-headless-shell
  fi
  optional "Getting the browser rides use" "$pw" install chromium-headless-shell
  # Skills that aren't Huxley's own, one package, git address or folder a line.
  if [ -s "$CONFIG/skills.txt" ]; then
    quiet "Installing your own skills" uv pip install --python "$DIR/.venv/bin/python" -r "$CONFIG/skills.txt"
  fi
  quiet "Getting what the app needs" bun install --cwd "$DIR/clients/pwa" --frozen-lockfile
  quiet "Building the app" bun run --cwd "$DIR/clients/pwa" build
  mkdir -p "$CONFIG" "$HOME/.config/systemd/user" "$HOME/huxley-people" "$HOME/huxley-books" "$HOME/.local/share/huxley-front"
  chmod 700 "$CONFIG" "$HOME/huxley-people" "$HOME/.local/share/huxley-front"
  # The services, pointed at this folder. The memory limits in them are for
  # a 16 GB computer shared with other things.
  local unit
  for unit in huxley-front.service huxley-person@.service huxley-people.slice; do
    sed -e "s#%h/huxley-front#$DIR#g" \
      -e 's/^MemoryHigh=3G/MemoryHigh=60%/' -e 's/^MemoryMax=4G/MemoryMax=75%/' \
      "$DIR/scripts/pi/$unit" >"$HOME/.config/systemd/user/$unit"
  done
  sudo ln -sf "$DIR/.venv/bin/huxley-users" /usr/local/bin/huxley-users
  # Keeps running after you log out, and starts when the computer does.
  sudo loginctl enable-linger "$(id -un)"
  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
  systemctl --user daemon-reload
}

ask_key() {
  if grep -qs '^HUXLEY_OPENAI_API_KEY=.' "$CONFIG/openai.env"; then
    # Saved before (an update): still say when OpenAI refuses it now.
    local verdict
    if ! verdict="$(huxley-users key --check 2>&1)"; then
      say ""
      say "Your OpenAI key: ${verdict:-OpenAI refuses it.}"
      say "  To change it: huxley-users key"
    fi
    return
  fi
  step "2 of 4: Your OpenAI key"
  say "Huxley's voice is OpenAI's, paid by you as you use it: roughly half a cent an answer."
  say "  1. Make an account and add some credit (\$5 is plenty to start):"
  say "     https://platform.openai.com/settings/organization/billing"
  say "  2. Create a key and copy it: https://platform.openai.com/api-keys"
  say ""
  huxley-users key </dev/tty
}

get_address() {
  if [ -n "${HUXLEY_ADDRESS:-}" ]; then
    case "$HUXLEY_ADDRESS" in
      https://*) ;;
      *) die "HUXLEY_ADDRESS has to start with https:// (phones only allow the microphone there)." ;;
    esac
    ADDRESS="${HUXLEY_ADDRESS%/}"
    if ! grep -qs "^public_origin = \"$ADDRESS\"$" "$CONFIG/front.toml"; then
      step "3 of 4: An address for your phone"
      say "  $ADDRESS (from HUXLEY_ADDRESS). It has to reach this computer's port $PORT."
    fi
    return
  fi
  if [ -f "$CONFIG/front.toml" ]; then
    ADDRESS="$(sed -n 's/^public_origin = "\(.*\)"$/\1/p' "$CONFIG/front.toml")"
    case "$ADDRESS" in *.ts.net) ;; *) return ;; esac
  fi
  if ! command -v tailscale >/dev/null; then
    step "3 of 4: An address for your phone"
    say "Phones only allow the microphone on a secure (https) address. Tailscale gives this"
    say "computer one, free, that works at home and away. Your phone doesn't need Tailscale."
    say ""
    quiet "Installing Tailscale" sh -c 'curl -fsSL https://tailscale.com/install.sh | sh'
  fi
  if ! tailscale status >/dev/null 2>&1; then
    say ""
    say "Open the link below on any device and sign in (Google, Apple, GitHub or email)."
    say "This continues by itself once you have."
    sudo tailscale up </dev/tty || die "Tailscale didn't connect. Run the same command again to retry."
  fi
  if ! tailscale funnel status 2>/dev/null | grep -q "127.0.0.1:$PORT"; then
    say ""
    say "If another link appears below, open it and press Enable: it allows the address to be"
    say "reached from the internet. Only people you give a link to can use your Huxley."
    sudo tailscale funnel --bg "$PORT" </dev/tty || die "Tailscale didn't open the address. Run the same command again to retry."
  fi
  local name
  name="$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
  [ -n "$name" ] || die "Tailscale gave this computer no name. Turn on MagicDNS at https://login.tailscale.com/admin/dns and run this again."
  ADDRESS="https://$name"
}

ask_rest() {
  if [ -f "$CONFIG/front.toml" ]; then
    # Only the address is ours to change later; the rest is yours.
    sed -i "s#^public_origin = .*#public_origin = \"$ADDRESS\"#" "$CONFIG/front.toml"
    return
  fi
  step "4 of 4: You"
  local name="" limit=""
  while [ -z "$name" ]; do
    name="$(ask 'What should Huxley call you? ')"
    name="$(printf '%s' "$name" | tr -d '"\\' | cut -c1-40)"
  done
  while :; do
    limit="$(ask 'The most to spend at OpenAI in a month, in dollars [10]: ')"
    limit="${limit#\$}"
    limit="${limit:-10}"
    if [[ "$limit" =~ ^[0-9]{1,3}$ ]] && [ "$limit" -gt 0 ]; then break; fi
    say "A whole number from 1 to 999."
  done
  cat >"$CONFIG/front.toml" <<EOF
# Huxley's settings. After a change: systemctl --user restart huxley-front
# Every setting there is: $DIR/server/front/front.example.toml

# The address your phone opens.
public_origin = "$ADDRESS"
# Who people are told to ask.
owner_name = "$name"

# The most everyone together may spend at OpenAI in a calendar month, in
# dollars. Huxley stops answering there until the month turns.
monthly_all_usd = $limit.0
# What one new person may use a day, and in all their time (1000: no
# limit of its own, the monthly one above comes first). To change someone:
#   huxley-users set NAME --daily 1
daily_usd = $limit.0
total_usd = 1000.0

# New people can turn skills on and off in the app.
new_people = "home"

# Audiobooks go here (the Audiobooks skill, turned on in the app).
library = "$HOME/huxley-books"

repo_root = "$DIR"
stable_root = "$DIR"
EOF
  chmod 600 "$CONFIG/front.toml"
  OWNER="$name"
}

start() {
  step "Starting Huxley"
  systemctl --user enable -q huxley-front
  systemctl --user restart huxley-front
  local i
  for i in $(seq 1 30); do
    curl -sf -o /dev/null --max-time 2 "http://127.0.0.1:$PORT/api/health" && break
    [ "$i" -lt 30 ] || die "Huxley didn't start. What it says: journalctl --user -u huxley-front -n 30 -o cat"
    sleep 1
  done
  say "  It's running, and starts by itself with this computer."
  # People already here get the new code once they're not mid-conversation.
  huxley-users render --restart --when-idle --wait 5 || true
  # The first https request makes the certificate, which takes a moment.
  printf '  Trying %s from here' "$ADDRESS"
  for i in $(seq 1 12); do
    if curl -sf -o /dev/null --max-time 10 "$ADDRESS/api/health"; then
      printf ': it answers.\n'
      return
    fi
    printf '.'
    sleep 5
  done
  printf ': no answer yet.\n'
  if [ -n "${HUXLEY_ADDRESS:-}" ]; then
    say "  Point $ADDRESS at http://127.0.0.1:$PORT on this computer, WebSockets included."
    say "  docs/self-hosting.md, \"Your own https address\", says how."
  else
    say "  A new address can take up to 10 minutes. If your phone can't open it, wait and try again."
  fi
}

finish() {
  # Nobody yet: the first time, or a first time that stopped before this.
  if huxley-users list | grep -q '^nobody yet'; then
    OWNER="${OWNER:-$(sed -n 's/^owner_name = "\(.*\)"$/\1/p' "$CONFIG/front.toml")}"
    step "Your phone"
    huxley-users add "$OWNER" --here
    say ""
    say "Then hold the circle, talk, and let go. Skills, at the top of the app, is where you"
    say "turn on radio, reminders and the rest."
  else
    step "Huxley is up to date."
  fi
  cat <<EOF

Later:
  huxley-users add NAME           someone else (prints a link to send them)
  huxley-users link NAME --here   another phone of someone already here
  huxley-users list               who uses it, and what it cost
  huxley-users key                a new OpenAI key
To update Huxley, run the install command again.
The guide: https://github.com/ma-r-s/Huxley/blob/main/docs/self-hosting.md
EOF
}

main() {
  ADDRESS=""
  OWNER=""
  : >"$LOG"
  check_computer
  install_packages
  get_code
  ask_key
  get_address
  ask_rest
  start
  finish
}

# On the last line, so a download cut short runs nothing.
main "$@"
