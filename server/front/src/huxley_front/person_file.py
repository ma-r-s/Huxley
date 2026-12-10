"""A person's settings beyond their row: `~/huxley-people/<id>/person.yaml`.

T1.66 (docs/multi-user.md, "One kind of person"): what makes one person
different from another is a file the front renders from, never a code
path. The row keeps what the front reads every second (name, status,
timezone, port, allowance); this file keeps the rest. No file: a tester,
rendered exactly as before it existed.

    class: household            # or tester (the default)
    protected: true             # a change or restart waits for a yes; default: household yes
    personas: [abuelos]         # rendered for them; default: the front's offered ones
    persona: abuelos            # the one their Huxley starts with
    persona_at_boot: true       # skip the 'pick a persona' step on connect
    log_keep_days: 0            # 0 keeps every log; default: tester 30, household the runtime's
    connect_secret: false       # default: tester yes, household no (until the device door)
    lan: true                   # listen on every address, not only 127.0.0.1 (a walkie at home)
    ring: stable                # which checkout runs them: edge (~/huxley-front, deployed with
                                # the front) or stable (~/huxley); default: tester edge, household stable
    spotify: {ws: 9091, pcm: 4713}  # their own Soloist's ports (scripts/pi/soloist.sh); no block:
                                # the skill's defaults (9090, 4712), which only one person can have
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
EDGE = "edge"
STABLE = "stable"
RINGS = (EDGE, STABLE)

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
_SECRET_NAME = re.compile(r"(^|_)(TOKEN|SECRET|PASSWORD|PASS|KEY|HASH)(_|$)")
_PERSONA_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
FILE_KEYS = frozenset(
    {"class", "personas", "persona", "persona_at_boot", "log_keep_days", "connect_secret", "lan"}
    | {"ring", "spotify", "env", "overlay", "protected"}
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
    ring: str | None = None
    spotify: tuple[int, int] | None = None  # their Soloist's (ws, pcm) ports
    protect: bool | None = None  # `protected:` as written; None: by class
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
    def protected(self) -> bool:
        """A change or restart of theirs waits for a yes (`set --yes`)."""
        if self.protect is not None:
            return self.protect
        return not self.tester

    @property
    def ring_name(self) -> str:
        if self.ring is not None:
            return self.ring
        return EDGE if self.tester else STABLE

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
    unknown = sorted(set(raw) - FILE_KEYS)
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

    for key in ("persona_at_boot", "connect_secret", "lan", "protected"):
        if key in raw and not isinstance(raw[key], bool):
            raise _fail(path, f"{key} must be true or false")
    spotify: tuple[int, int] | None = None
    if raw.get("spotify") is not None:
        block = raw["spotify"]
        if not isinstance(block, dict) or set(block) != {"ws", "pcm"}:
            raise _fail(path, "spotify takes ws and pcm, the two ports of their Soloist")
        ports = (block["ws"], block["pcm"])
        if (
            not all(isinstance(n, int) and 1024 <= n <= 65535 for n in ports)
            or ports[0] == ports[1]
        ):
            raise _fail(path, "spotify's ws and pcm are two different ports, 1024 to 65535")
        spotify = (ports[0], ports[1])
    ring = raw.get("ring")
    if ring is not None and ring not in RINGS:
        raise _fail(path, f"ring must be one of {', '.join(RINGS)}, not {ring!r}")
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
        if _SECRET_NAME.search(key):
            # This file is shown (`show`, the page) and its changes recorded.
            raise _fail(path, f"env: {key} looks like a secret: it goes in {SECRETS_NAME}")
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

    settings = PersonSettings(
        klass=klass,
        personas=personas,
        persona=persona,
        persona_at_boot=bool(raw.get("persona_at_boot", False)),
        log_keep_days=keep,
        connect_secret=raw.get("connect_secret"),
        lan=bool(raw.get("lan", False)),
        ring=ring,
        spotify=spotify,
        protect=raw.get("protected"),
        env=env,
        overlay=overlay,
    )
    if settings.ring_name == STABLE and (personas is None or persona is None):
        # The front's offer and default are the edge ring's: a persona
        # added there may not exist in the stable checkout yet.
        raise _fail(path, "a person on the stable ring names their personas and persona")
    return settings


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
# OOMScoreAdjust is the user manager's own (200 on the Pi): an unprivileged
# unit can't go lower (systemd 255 logs it at debug level and runs at the
# inherited value anyway), so this says what they really get; testers
# get 500. UMask
# 0002 as the user manager's: Spotify's container shares their data folder.
# Output to the journal, as a server's should be.
HOUSEHOLD_UNIT = """\
[Unit]
StartLimitIntervalSec=0

[Service]
Slice=app.slice
MemoryMax=infinity
CPUWeight=100
Nice=0
OOMScoreAdjust=200
IOSchedulingClass=best-effort
UMask=0002
RestartSec=3
TimeoutStopSec=30
StandardOutput=journal
StandardError=inherit
"""

DROPIN_HEADER = (
    "# Written by huxley-front from their person.yaml (T1.66). Edits are overwritten.\n"
)


def unit_dropin(settings: PersonSettings, *, stable_root: Path) -> str | None:
    """The drop-in for this person's unit; None: the template as it is
    (a tester on the edge ring)."""
    parts: list[str] = []
    if not settings.tester:
        parts.append(HOUSEHOLD_UNIT)
    if settings.ring_name == STABLE:
        # The stable checkout's code, the way a server there always ran:
        # `uv run` syncs it first. Their own directory stays the working one.
        parts.append(
            "[Service]\n"
            "ExecStart=\n"
            f"ExecStart=%h/.local/bin/uv run --project {stable_root} --package huxley huxley\n"
        )
    if not parts:
        return None
    return DROPIN_HEADER + "\n".join(parts)
