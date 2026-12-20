# huxley-front

The front door for people trying Huxley from their phones (T1.60): invites people use to sign themselves up, one always-on Huxley per person, allowances, the app, and the owner's People page. The design, the security model and how to run it are in [`docs/multi-user.md`](../../docs/multi-user.md); the log events in [`docs/observability.md`](../../docs/observability.md#the-front-door-huxley-front).

```
huxley-front [--config ~/.config/huxley-front/front.toml]   # serve (127.0.0.1:8790; the People page on admin_bind:8791 if set)
huxley-users --help                                          # people: add, link, list, show, logs, set, revoke, wipe (--help-all: walkies, Spotify, servers elsewhere)
```

| Module      | What it does                                                                                                |
| ----------- | ----------------------------------------------------------------------------------------------------------- |
| `config.py` | `front.toml` (every key optional; example: `front.example.toml`)                                            |
| `db.py`     | SQLite: people, invite and sign-in digests, spend per person per day, log positions, notes                  |
| `people.py` | Invites; a person's directory (personas rendered as their settings say, `huxley.env`, their unit's drop-in) and their systemd unit |
| `person_file.py` | `person.yaml`: a person's settings (`ring`, `protected`, `introduce`, `record`, `keep_logs`, ...), personas and persona overlay; no file is a guest; presets only fill a new file (T1.66) |
| `parity.py` | `huxley-users parity`: a render (persona, env, unit) compared with what someone runs now; env by name only |
| `view.py` | `huxley-users show`: one person, all of it (database, settings, unit, `/health`, busy, commit against its ring, Spotify, money, problems); `--json` for the page and the watch |
| `changes.py` | `huxley-users set`, `edit`, `history`: every setting changed one way, wherever it's stored; the plan (old and new, what renders differently, restart or not), the undo command, a yes for someone protected, the `changes` table |
| `logtail.py` | following a person's log across a restart (`logs -f`, the Wi-Fi verb): the old run's last lines, then the new one's from its start |
| `walkie.py` | `huxley-users console`, `firmware`, `wifi`: a person's walkie through their Huxley's admin routes (a build from the Mac received as a tar, named by the version its image carries; a Wi-Fi password asked on the Pi's side, never an argument) |
| `ops.py` | `huxley-users where`, `admin`, `health`: where anyone's Huxley is for the scripts in `scripts/pi/` (theirs, or one running elsewhere), its admin routes and `/health` asked with its secrets |
| `idle.py` | `huxley-users busy`: is someone using their Huxley (pressed or spoke in 3 min, a stream, something waiting to be heard); deploys wait |
| `proxy.py`  | One call: the app's socket to the person's Huxley; whitelist, allowances, revocation, "waking"              |
| `spend.py`  | Reads each person's `cost.response_done` lines, once each, across log rotations, history first; in a worker thread |
| `web.py`    | Invite links (and joining, with a name), `/api/me`, timezone, name, persona, feedback, the app, the privacy page |
| `admin.py`  | The owner's People page: its own listener on the tailnet, only the owner's devices, no script             |
| `person_page.py` | One person on the People page (`/p/ID`): `show` as tiles, a setting's form, its plan and Apply, the confirm pages (T1.66 step 6) |
| `design.py` | The house style every page shares (the app's and the site's): coral, Instrument Serif, pill buttons      |
| `cli.py`    | `huxley-users`                                                                                              |

Tests use a fake per-person Huxley on a real socket:

```bash
uv run --package huxley-front pytest server/front/tests
```

Running it locally against a real Huxley (no systemd): set `systemctl = false` and `public_origin = "http://127.0.0.1:8790"` in a scratch `front.toml`, `huxley-users add NAME`, open its link in a browser and join (with `systemctl = false` nothing starts), then start that person's Huxley yourself from `~/huxley-people/<id>/` with its `huxley.env` and an OpenAI key in the environment.
