# huxley-skill-system

System utilities for [Huxley](https://github.com/ma-r-s/Huxley): the time, the volume, the device's battery. **A small first-party skill**, a clean template for a utility.

> **Status**: bundled with the Huxley repo as a workspace member.

## What it does

- **`get_time`** — "what time is it" — formats the current time + date in the configured timezone, in the persona's UI language.
- **`set_volume`**: "louder", "lower the volume", "set volume to 70". Sends a `SetVolume` side effect to the device. "Louder" steps from the device's real level when it reports one (`client_event system.volume {level}`), else from the last level set, kept in storage.
- **`get_battery`**: "how much battery?". Answers from the device's last `client_event system.battery {mv, pct}`, and speaks once at 20 % and once at 10 %. Hidden with `battery: false`, for a device that reports no battery of its own.

## Configure

```yaml
skills:
  system:
    timezone: "America/Bogota" # IANA TZ Database name
    battery: false             # no get_battery: the device reports no battery (default true)
```

This skill declares the simplest possible `config_schema` — exactly one user-tunable field. v2's PWA renders it as a plain text input with the IANA-zone help text:

```python
config_schema = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "timezone": {
            "type": "string",
            "title": "Time zone",
            "default": "America/Bogota",
            "x-huxley:help": "IANA Time Zone Database name (e.g. America/Bogota, Europe/Madrid)...",
        }
    },
}
```

If you're writing your first Huxley skill and want a minimum-viable template, `huxley-skill-system` is the smallest example to copy.

## Development

```bash
uv run --package huxley-skill-system pytest server/skills/system/tests
uv run ruff check server/skills/system
uv run mypy server/skills/system/src
```

## License

MIT — see [`LICENSE`](LICENSE).
