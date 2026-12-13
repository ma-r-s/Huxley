# Production on the Orange Pi

The production server for grandpa's walkie runs on the shared Orange Pi
(plan: [`docs/remote-operation.md`](../../docs/remote-operation.md), W1).

- Code: `~/huxley`, a clone of the private bare repo `~/huxley.git` on the
  Pi (push to it from the Mac: `git push ssh://mario@<pi>/home/mario/huxley.git main`).
- Runtime: `uv` in `~/.local/bin`, Python 3.13 fetched by uv, system
  `libopus0` and `ffmpeg`.
- Config: `~/huxley/server/runtime/.env` (mode 600) and the persona's
  `data/` (DB, secrets, Telegram session), copied from the Mac at the
  cutover. Never run the Mac and the Pi on the same Telegram session or
  Spotify account at once (decision 5). Production's `.env` also sets
  `HUXLEY_PERSONA=abuelos` and `HUXLEY_PERSONA_AT_BOOT=true`: the persona
  starts with the server, not when the walkie first connects, so reminders
  and Telegram work right after a power cut or a deploy. The unit reads no
  other environment file; the server loads this one from its working
  directory.
- Health: `curl -s localhost:8765/health` on the Pi (JSON; `ok` is true
  when the persona runs and its OpenAI session is up; `commit` is the
  running checkout). From the Mac over Tailscale only if
  `HUXLEY_SERVER_HOST` binds the Pi's Tailscale address (or `0.0.0.0`:
  with the device token set, LAN clients without it get 401 on the voice
  socket). Other sources and proxied requests get 404; the Cloudflare
  tunnel must not route `/health`.
- Production role: production's `.env` sets `HUXLEY_DEVICE_TOKEN` (32+
  random characters; the walkie carries the same token). With it set the
  voice socket wants the token from anything relayed by a proxy or from
  outside loopback and Tailscale (401), the walkie's connection may send
  only what the firmware sends, and the PWA works from the Pi itself or
  over Tailscale only (served from a local address: a page on another
  site gets 403). A PWA never knocks the walkie off: its connect gets
  409 while the walkie is connected. Only a tool can replace it, with
  `?evict=1` and `X-Huxley-Admin: <HUXLEY_ADMIN_TOKEN>` (browsers can't
  send that header on a WebSocket).
  Details: [`docs/protocol.md`](../../docs/protocol.md#authentication-and-roles).
  Fields in [`docs/protocol.md`](../../docs/protocol.md#http-health).
- Phone reports (T1.65): production's `.env` sets `HUXLEY_EVENT_TOKEN`
  (32+ random characters), the same token the phone app was built with
  (`~/.android/hotspot-keeper.env` on the Mac, see
  [`clients/hotspot-keeper`](../../clients/hotspot-keeper/README.md)), and
  `HUXLEY_EVENT_NAMES=phone.status`. Either unset (or the token equal to the
  device or admin token), `/events/*` answers 404 and the phone skill never
  hears from the phone.
  Route in [`docs/protocol.md`](../../docs/protocol.md#http-events).
- Firmware updates (T1.43 W4; routes in
  [`docs/protocol.md`](../../docs/protocol.md#http-firmware-and-admin)): the
  walkie pulls images from its person's `firmware/` folder (`FIRMWARE`
  in `huxley-users where <person>`; grandpa's: `~/huxley/server/runtime/firmware/`)
  with the device token, `HUXLEY_DEVICE_TOKEN` in their env (unset, the
  image routes answer 503). To offer a build, from the Mac (the image and
  its ELF go to their firmware folder, named after the version the image
  carries; the offer refuses a misnamed image or a mismatched ELF):

  ```bash
  scripts/pi/people firmware grandpa push --offer   # clients/firmware/build, or give a folder
  # A different build under a name already there (maybe the offered one) is kept unless --replace.
  scripts/pi/people firmware grandpa                # what it runs, what's offered, the builds there
  # After a test, offer nothing again (an old offer is re-sent to any walkie on another version):
  scripts/pi/people firmware grandpa withdraw
  ```

  The offer says whether the walkie got `firmware.update` now or gets it
  at its next hello. `offer VERSION --force` sends an uncommitted build
  carrying the running version. Follow it with `firmware grandpa` (`--json`
  for the accept flow) and the `firmware.*` log lines (`people logs
  grandpa -f`). A console line: `people console grandpa info`; a line
  carrying a secret goes on stdin instead (`people console grandpa -`), so
  it never sits in a command line or shell history (the server logs only a
  line's first word either way). `admin.sh PERSON ROUTE key=value` (on the
  Pi, `huxley-users admin`) still reaches any admin route directly. The admin routes answer only loopback and Tailscale, never
  through a proxy, and need `X-Huxley-Admin: <HUXLEY_ADMIN_TOKEN>` (in the
  person's env files, mode 600): `huxley-users admin` reads it there and
  sends it, with the connect secret their Huxley asks for, only in
  headers, so neither lands in a command line or a log. Both come from
  their env files, read as their Huxley reads them (a server run
  elsewhere: its `.env`, with python-dotenv). `huxley-users health <person>` reads their
  `/health` the same way. Without the
  token anything else on this shared box (Home Assistant and two other
  containers share the host's network) or on the tailnet could drive the
  walkie's console. The Cloudflare tunnel routes `/firmware/*` and
  the voice socket, never `/admin` or `/health`.
- Before relying on reminders right after a restart: T1.44 in
  [`docs/triage.md`](../../docs/triage.md).
- Service: `huxley.service` (system unit, `User=mario`), installed by
  `sudo ~/huxley/scripts/pi/install.sh`: restarts on crash, waits for
  real time after boot, and outranks the Pi's containers for CPU, disk
  and memory.
- Spotify: the Soloist container from `server/skills/spotify/dev/`
  (`run.sh`), with Watchtower kept away from it.

Status 2026-10-12 21:03Z: **production runs here.** The walkie dials
ws://192.168.68.75:8765/ (saved in its NVS; the firmware's compiled
baseline follows in its next build). User units, no sudo (lingering on):
`huxley.service` (the server, commit at /health) and `huxley-watch.service`
(the caregiver page, http://100.75.152.70:8780 on the tailnet). Soloist is
the `huxley-soloist` container (run.sh), logged in from the copied
pairing. Persona data was copied from the Mac with its server stopped;
the local audiobook library (4.8 GB, skill off) stayed on the Mac. The
Mac's server and its Soloist container are stopped (restart=no): never
run grandpa's persona, Telegram session or Spotify account there again.
Open: reserve 192.168.68.75 in the router (DHCP) until the tunnel
hostname replaces the IP; the system unit's priority settings need sudo
once (`install.sh`), optional.

Commands on the Pi:

```bash
systemctl --user status huxley huxley-watch
systemctl --user restart huxley          # at night or when idle: the walkie reconnects in ~3 s
curl -s http://127.0.0.1:8765/health     # ok, persona, recording, walkie_last_seen, commit
tail -f ~/huxley/server/runtime/logs/huxley.log
docker logs -f huxley-soloist
```

Deploy the server from the Mac: `scripts/pi/deploy.sh --when-idle` (or no
flag: now if the walkie is idle; `--force`: now regardless). It pushes main
to the Pi, which installs exactly that commit once the walkie is idle and
checks `/health`; a newer deploy replaces a waiting one; the result is in
`/tmp/huxley-deploy.result` on the Pi. See the script headers.

The page runs from its own checkout, `~/huxley-watch`: after the push,
`cd ~/huxley-watch && git pull --ff-only && uv sync --package huxley-watch &&
systemctl --user restart huxley-watch` (its unit file says why it doesn't
start through `uv run`).

## On the internet: walkie.ma-r-s.com (W2)

Created 2026-10-12 with the `cf` CLI (Mario's logged-in Cloudflare account):
tunnel `huxley-walkie` (9c9efdac-b9d2-40b3-8e36-b832a9191414, remotely
managed), routing `walkie.ma-r-s.com` -> `http://localhost:8765` with
`/admin` and `/health` answered 404 at Cloudflare, and a proxied CNAME
`walkie.ma-r-s.com` -> `<tunnel id>.cfargotunnel.com`. The connector's
token is in `~/.config/huxley-tunnel/env` on the Pi (mode 600).
`scripts/pi/tunnel.sh` starts the connector (pinned cloudflared, out of
Watchtower). **Live since 2026-10-12 22:07Z** (production role deployed at 22:06, ad6f87d).
Proven from outside: /health and /admin 404 at the edge; /firmware/* 401
without or with a wrong token, 404 (nothing offered) with the walkie's token,
so Authorization reaches the origin; a WSS upgrade without a token gets 401.

Inspect or change the routing from the Mac:

```bash
cf zero-trust tunnels cloudflared configurations get 9c9efdac-b9d2-40b3-8e36-b832a9191414
cf zero-trust tunnels cloudflared get 9c9efdac-b9d2-40b3-8e36-b832a9191414
cf dns records list -z ma-r-s.com
```


## Telegram on another number

A person's calls and messages go through one Telegram account (a
userbot session in their persona's `data/huxley_userbot.session`). To
move it to another number (grandpa's own, at the handover), from the
Mac, in your own terminal, with that phone at hand:

```bash
scripts/pi/people telegram grandpa login +573001234567   # or scripts/pi/telegram-login.sh, the same
```

Their data folder, Python and unit come from `huxley-users where`. It
stops their Huxley, keeps the current login and Telegram secrets in
`data/backup/telegram-<time>/`, signs in with the new number (type the code
Telegram sends to that phone, and its two-step password if it has one),
writes the number into the secrets and starts the server again; a failed
sign-in puts the old login back. `--dry-run` only shows what it would do.
Then end the walkie's session on the old account (Telegram > Settings >
Devices), and have each contact send the new number one message: Telegram
only lets the walkie recognise a caller who has written to it once.

## The walkie's Wi-Fi from afar (T1.52)

From the Mac, in your own terminal, while the walkie is online:

```bash
scripts/pi/people wifi grandpa add "Network name"    # asks for the password twice, hidden
scripts/pi/people wifi grandpa forget "Old network"  # any network but the one in use
scripts/pi/people wifi grandpa list                  # what the walkie knows
```

(`scripts/pi/wifi.sh` is the same thing under its old name.) The person
names whose walkie it is: their log, bench marks and clock. On the Pi,
`huxley-users wifi` does it; `--password-stdin` reads the password from
stdin instead of asking, and `--yes` skips the daytime question.

`add` saves the network on the walkie and tries it only if the walkie hears
it now; one not on the air yet (a new router the home announced) waits
until it is heard, so add it ahead of the change. If a try fails the walkie
goes back to the network it was on and keeps the entry; a name it already
knows takes the password as its second one. The walkie refuses while he is
using it or while an update installs. Prefer the night: a try can take it
off the air for up to two minutes (it asks first in their daytime, and
writes a bench window so the page doesn't alert). The answer is only
`queued`; the result comes in the walkie's `wifi.*` log lines, which it
follows for two and a half minutes. The password is typed on the Pi's
side of the ssh terminal (or comes on stdin) and goes only into the
console line, in a header-authenticated request to their Huxley: never a
command line, shell history or log. Needs firmware with F-0036; older firmware answers
`console.wifi_addhex refused: USB console only`, and an offline walkie
needs `clients/firmware/tools/wifi.py` over USB, on site.

## A person's Spotify Soloist (T1.66 step 3)

Each person whose personas have the Spotify skill has their own Soloist
container, on the ports their persona gives the skill (`soloist_ws`,
`pcm`). For a person the front runs, those come from their person file
(`spotify: {ws: 9091, pcm: 4713}`, rendered into their personas by
`huxley-users render <id> --restart --when-idle`, since their Huxley
reads the ports when it starts; the container is then
`huxley-soloist-<id>`); without that block, the
skill's defaults (9090, 4712) and the container `huxley-soloist`, which
only one person can have. On the Pi:

```bash
scripts/pi/people spotify grandpa status               # container, ports, data folder, running or not
scripts/pi/people spotify grandpa restart --dry-run    # what it would run
scripts/pi/people spotify <person> restart             # (re)start it once they're idle: cuts what it plays
```

(On the Pi, `huxley-users spotify`; `scripts/pi/soloist.sh <person>` is
the old name for `restart`.)

It refuses when two people's containers or ports would clash (and when
someone else's person file doesn't read, since `run.sh` replaces a
container by name), while they're using their Huxley, and without the
person's `data/secrets/spotify/values.json` (pair first, see
docs/skills/spotify.md).

## Outside check: removed (2026-10-14)

A Cloudflare Worker, `huxley-walkie-deadman`, asked
`https://walkie.ma-r-s.com/` every 5 minutes from outside and was to push
"Walkie: needs you" to ntfy when the Pi stopped answering (T1.43). Its
pushes never got through (ntfy.sh refuses anonymous pushes from
Cloudflare's shared addresses), the walkie's own alert replaced it (F-0032:
the walkie tells Mario's phone itself when it can't reach the server), and
its unauthenticated probes filled `server.auth.refused` (about 290 a day),
a warning meant for real intruders. Deleted with its KV namespace at
Mario's OK, 2026-10-14. The source is in git history (41b7fb96).

## Everyone, from the Mac: `scripts/pi/people` (T1.66 plan v3)

One vocabulary for every person, grandpa included, each verb with the
person first. From the Mac, `scripts/pi/people VERB PERSON ...` runs
`huxley-users` on the Pi (arguments quoted for its shell, stdin passed
on, a terminal when there is one); on the Pi, `huxley-users` itself.

```bash
scripts/pi/people list                 # everyone: last seen, replies, spend
scripts/pi/people show grandpa         # one person, all of it; exit 1 when something's wrong
scripts/pi/people show grandpa --json  # the same, for the page and the watch
scripts/pi/people logs grandpa -f      # their log, one readable line per event, across restarts
scripts/pi/people restart alex-kim     # once they aren't using it (--now: at once)
```

`show` puts together what used to take five commands: the unit and its
state, `/health` (asked with their connect secret), whether they're using
it now, the commit it runs against the one its ring has (a restart picks
that up), their settings (for someone whose Huxley still runs elsewhere,
the draft it moves with), their Spotify container, their money and
folders, and a `problems` line. `restart` refuses someone whose Huxley
runs elsewhere: grandpa restarts with his own deploy until the cutover.
The walkie and its Spotify have verbs too (each detailed below):

```bash
scripts/pi/people firmware grandpa                     # what it runs, what's offered
scripts/pi/people firmware grandpa push --offer        # the build in clients/firmware/build, offered
scripts/pi/people console grandpa info                 # a console line (-: from stdin, for a secret)
scripts/pi/people wifi grandpa list                    # add NAME asks for the password, hidden
scripts/pi/people spotify grandpa status               # restart: once they're idle
scripts/pi/people telegram grandpa login +57...        # in your own terminal, with that phone at hand
scripts/pi/people deploy edge                          # deploy-front.sh; stable is deploy.sh (his server)
```

Changing anyone's settings, wherever each is stored (their person file
or the database), is one verb:

```bash
scripts/pi/people set alex-kim daily=2 until=2027-01-31     # an allowance: no restart
scripts/pi/people set alex-kim persona_at_boot=true         # a file setting: renders, restarts when idle
scripts/pi/people set alex-kim env.HUXLEY_OPENAI_MODEL=null # null: back to the default
scripts/pi/people set ana persona_at_boot=true --dry-run    # only the plan
scripts/pi/people edit alex-kim                             # the whole file in $EDITOR, then the same
scripts/pi/people history alex-kim                          # what changed, when, by whom
```

Each prints its plan first (every setting's old and new value, what
renders differently for their Huxley, whether it restarts) and the
command that undoes it, then applies it, records it, renders and
restarts once they're idle (`--now`, `--no-restart`, `--wait MIN`).
Someone with `protected: true` in their file needs `--yes`. For grandpa, still `elsewhere`, his person file is
the draft he moves with: `set` writes and records it, and nothing of his
running server changes; an allowance is refused (his calls never pass
the front). Changes made on the People page and in the app (a name, a
timezone, limits) go into the same history. A person file never holds a
secret: an `env` name that looks like one (`..._TOKEN`, `..._KEY`,
`..._SECRET`, `..._PASSWORD`) is refused; those go in `secrets.env`.

## Testers: huxley-front on try.ma-r-s.com (T1.60)

Other people use Huxley from their phones through the front
([docs/multi-user.md](../../docs/multi-user.md)), which never touches
grandpa: its own checkout (`~/huxley-front`, from the `front` ref of
`~/huxley.git`, never `main`), its own units (`huxley-front.service`,
`huxley-person@<id>.service`, one always-on Huxley per person on
127.0.0.1:8801 and up), its own tunnel (`huxley-try`, `try-tunnel.sh`) and
its own key file (`~/.config/huxley-front/openai.env`, since 2026-12-09 the
same Default-project key as grandpa's). A tester's Huxley runs behind
everyone for memory, CPU and disk, in `huxley-people.slice` (4 GB at most,
together); `protected: true` in their `person.yaml` (T1.66) renders a
drop-in that never gives up restarting and puts them first. Nobody waits
for anybody's `/health` at boot any more: the priorities do that job.

Deploy from the Mac, on a clean tree: `scripts/pi/deploy-front.sh` (builds
the app, waits up to 10 minutes until nobody on the edge ring is using
their Huxley, then pushes the commit, syncs, installs the units, asks
again, restarts the front, and restarts each edge Huxley once its person
is idle; `--force` skips the waits; a person file that doesn't read stops
it). Who is busy and why: `huxley-users busy -v` on the Pi.

```bash
huxley-users add "Alex"                        # an invite (they type their own name); prints the message
huxley-users list                              # who, last seen, replies, spend
# The same from Mario's phone: the People page, http://100.75.152.70:8791/ over Tailscale
# (admin_* in ~/.config/huxley-front/front.toml; docs/multi-user.md)
systemctl --user status huxley-front 'huxley-person@*'
systemctl --user status huxley-people.slice        # their memory, together
journalctl --user -u huxley-front -o cat       # JSON; events in docs/observability.md
tail -f ~/huxley-people/<id>/logs/huxley.log   # one person's Huxley
curl -s http://127.0.0.1:8790/api/health
```

## A deploy that undoes itself

`safe-deploy.sh <commit> [skill ...]` runs on the Pi, detached, around
`deploy-remote.sh --when-idle`: 45 s after the restart it checks `/health`
(commit, every skill that worked before, the ones named), that the server
didn't restart by itself and that the phone's address answers; if not, it
puts the previous commit back. For when nobody can look after it. Push
`main` to the Pi and copy both scripts there first, as `deploy.sh` does;
the result is in `/tmp/huxley-safe-deploy.result`.
