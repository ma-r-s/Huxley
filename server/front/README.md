# huxley-front

The front door for people trying Huxley from their phones (T1.60): personal invite links, one always-on Huxley per person, allowances, the app. The design, the security model and how to run it are in [`docs/multi-user.md`](../../docs/multi-user.md); the log events in [`docs/observability.md`](../../docs/observability.md#the-front-door-huxley-front).

```
huxley-front [--config ~/.config/huxley-front/front.toml]   # serve (127.0.0.1:8790)
huxley-users --help                                          # people: add, link, list, set, revoke, wipe, spend, feedback
```

| Module      | What it does                                                                                                |
| ----------- | ----------------------------------------------------------------------------------------------------------- |
| `config.py` | `front.toml` (every key optional; example: `front.example.toml`)                                            |
| `db.py`     | SQLite: people, invite and sign-in digests, spend per person per day, log positions, notes                  |
| `people.py` | A person's directory (personas rendered with their timezone and place, `huxley.env`) and their systemd unit |
| `proxy.py`  | One call: the app's socket to the person's Huxley; whitelist, allowances, revocation, "waking"              |
| `spend.py`  | Reads each person's `cost.response_done` lines, once each, across log rotations                             |
| `web.py`    | Invite links, `/api/me`, timezone, feedback, the app, the privacy page                                      |
| `cli.py`    | `huxley-users`                                                                                              |

Tests use a fake per-person Huxley on a real socket:

```bash
uv run --package huxley-front pytest server/front/tests
```

Running it locally against a real Huxley (no systemd): set `systemctl = false` and `public_origin = "http://127.0.0.1:8790"` in a scratch `front.toml`, `huxley-users add NAME --no-start`, then start that person's Huxley yourself from `~/huxley-people/<id>/` with its `huxley.env` and an OpenAI key in the environment.
