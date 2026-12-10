"""A person's settings beyond their row: `~/huxley-people/<id>/person.yaml`.

T1.66 (docs/multi-user.md, "One kind of person"): what makes one person
different from another is a file the front renders from, never a code
path. The row keeps what the front reads every second (name, status,
timezone, port, allowance); this file keeps the rest. No file: a tester,
rendered exactly as before it existed.

    class: household            # or tester (the default)
    personas: [abuelos]         # rendered for them; default: the front's offered ones
    persona: abuelos            # the one their Huxley starts with
    persona_at_boot: true       # skip the 'pick a persona' step on connect
    log_keep_days: 0            # 0 keeps every log; default: tester 30, household the runtime's
    connect_secret: false       # default: tester yes, household no (until the device door)
    lan: true                   # listen on every address, not only 127.0.0.1 (a walkie at home)
    env:                        # more runtime settings; secrets go in secrets.env
      HUXLEY_EVENT_NAMES: phone.status
    overlay:                    # merged onto a persona: maps merge, lists replace, null deletes
      abuelos:
        skills: {news: {location: Somewhere}}

The class decides what the front changes in a persona. A tester's
persona gets their name in its prompt, a news place from their
timezone, the shared library, and no recording. A household person's
persona is passed through as written, with only their timezone set: it
was written for them.

YAML, not TOML (the front's own config), because an overlay needs
`null`; a file, not database columns, because a file needs no
migration and an older front still reads the database.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

FILE_NAME = "person.yaml"
SECRETS_NAME = "secrets.env"
TESTER = "tester"
HOUSEHOLD = "household"
CLASSES = (TESTER, HOUSEHOLD)

# Settings the front writes itself: a person file can't override them.
FRONT_KEYS = frozenset(
    {
        "HUXLEY_SERVER_HOST",
        "HUXLEY_SERVER_PORT",
        "HUXLEY_CONNECT_SECRET",
        "HUXLEY_PERSONA",
        "HUXLEY_PERSONA_AT_BOOT",
        "HUXLEY_LOG_FILE",
        "HUXLEY_LOG_KEEP_DAYS",
        "TZ",
    }
)
_ENV_NAME = re.compile(r"HUXLEY_[A-Z0-9_]+")
_PERSONA_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
_KEYS = frozenset(
    {"class", "personas", "persona", "persona_at_boot", "log_keep_days", "connect_secret", "lan"}
    | {"env", "overlay"}
)


class PersonFileError(ValueError):
    """A person file that can't be used; the message says which line of it."""


@dataclass(frozen=True)
class PersonSettings:
    klass: str = TESTER
    personas: tuple[str, ...] | None = None
    persona: str | None = None
    persona_at_boot: bool = False
    log_keep_days: int | None = None
    connect_secret: bool | None = None
    lan: bool = False
    env: Mapping[str, str] = field(default_factory=dict)
    overlay: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    @property
    def tester(self) -> bool:
        return self.klass == TESTER

    @property
    def keep_days(self) -> int | None:
        """HUXLEY_LOG_KEEP_DAYS, or None to leave the runtime's default."""
        if self.log_keep_days is not None:
            return self.log_keep_days
        return 30 if self.tester else None

    @property
    def wants_secret(self) -> bool:
        if self.connect_secret is not None:
            return self.connect_secret
        return self.tester


def _fail(path: Path, what: str) -> PersonFileError:
    return PersonFileError(f"{path}: {what}")


def load_settings(path: Path) -> PersonSettings:
    """The settings in `path`; no file is a tester."""
    if not path.is_file():
        return PersonSettings()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise _fail(path, f"not YAML ({exc})") from exc
    if raw is None:
        return PersonSettings()
    if not isinstance(raw, dict):
        raise _fail(path, "must be a mapping")
    unknown = sorted(set(raw) - _KEYS)
    if unknown:
        raise _fail(path, f"unknown setting(s): {', '.join(unknown)}")

    klass = raw.get("class", TESTER)
    if klass not in CLASSES:
        raise _fail(path, f"class must be one of {', '.join(CLASSES)}, not {klass!r}")

    personas: tuple[str, ...] | None = None
    if raw.get("personas") is not None:
        listed = raw["personas"]
        if not isinstance(listed, list) or not listed:
            raise _fail(path, "personas must be a non-empty list")
        for name in listed:
            if not isinstance(name, str) or not _PERSONA_NAME.fullmatch(name):
                raise _fail(path, f"not a persona name: {name!r}")
        personas = tuple(dict.fromkeys(listed))

    persona = raw.get("persona")
    if persona is not None:
        if not isinstance(persona, str) or not _PERSONA_NAME.fullmatch(persona):
            raise _fail(path, f"not a persona name: {persona!r}")
        if personas is not None and persona not in personas:
            raise _fail(path, f"persona {persona!r} is not in personas")

    for key in ("persona_at_boot", "connect_secret", "lan"):
        if key in raw and not isinstance(raw[key], bool):
            raise _fail(path, f"{key} must be true or false")
    keep = raw.get("log_keep_days")
    if keep is not None and (not isinstance(keep, int) or isinstance(keep, bool) or keep < 0):
        raise _fail(path, "log_keep_days must be a whole number, 0 or more")

    env_raw = raw.get("env") or {}
    if not isinstance(env_raw, dict):
        raise _fail(path, "env must be a mapping")
    env: dict[str, str] = {}
    for key, value in env_raw.items():
        if not isinstance(key, str) or not _ENV_NAME.fullmatch(key):
            raise _fail(path, f"env: {key!r} is not a HUXLEY_ setting")
        if key in FRONT_KEYS:
            raise _fail(path, f"env: {key} is set by the front (use the matching setting)")
        if isinstance(value, dict | list) or value is None:
            raise _fail(path, f"env: {key} must be a single value")
        text = str(value).lower() if isinstance(value, bool) else str(value)
        if "\n" in text:
            raise _fail(path, f"env: {key} must be one line")
        env[key] = text

    overlay_raw = raw.get("overlay") or {}
    if not isinstance(overlay_raw, dict):
        raise _fail(path, "overlay must be a mapping of persona name to changes")
    overlay: dict[str, dict[str, Any]] = {}
    for name, changes in overlay_raw.items():
        if not isinstance(changes, dict):
            raise _fail(path, f"overlay: {name} must be a mapping")
        overlay[str(name)] = changes

    return PersonSettings(
        klass=klass,
        personas=personas,
        persona=persona,
        persona_at_boot=bool(raw.get("persona_at_boot", False)),
        log_keep_days=keep,
        connect_secret=raw.get("connect_secret"),
        lan=bool(raw.get("lan", False)),
        env=env,
        overlay=overlay,
    )


def merge(base: dict[str, Any], changes: Mapping[str, Any]) -> dict[str, Any]:
    """`changes` onto a copy of `base`: maps merge, anything else (lists
    included) replaces, `None` deletes the key."""
    out = copy.deepcopy(base)
    for key, value in changes.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


# What a household person's unit changes in the template
# (scripts/pi/huxley-person@.service, which is tester policy): never give
# up restarting (walkie traffic never passes the front, so nothing else
# would start it again), and first, not last, for memory, CPU and disk.
HOUSEHOLD_UNIT = """\
# Written by huxley-front for a household person (T1.66). Edits are overwritten.
[Unit]
StartLimitIntervalSec=0

[Service]
Slice=app.slice
MemoryMax=infinity
CPUWeight=100
Nice=0
OOMScoreAdjust=0
IOSchedulingClass=best-effort
RestartSec=3
TimeoutStopSec=30
"""


def unit_dropin(settings: PersonSettings) -> str | None:
    """The drop-in for this person's unit; None: the template as it is."""
    return None if settings.tester else HOUSEHOLD_UNIT
