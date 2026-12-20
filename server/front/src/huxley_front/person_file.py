"""A person's settings beyond their row: `~/huxley-people/<id>/person.yaml`.

T1.66 (docs/multi-user.md, "One kind of person"): what makes one person
different from another is a setting in this file, never a code path and
never a class. The row keeps what the front reads every second (name,
status, timezone, port, allowance, connect secret); this file keeps what
Mario sets. No file: a guest, every setting at its default.

    ring: stable                # which checkout runs them: edge (~/huxley-front, deployed
                                # with the front; the default) or stable (~/huxley)
    protected: true             # a change waits for a yes; never gives up restarting
                                # (3 s apart) and comes first for memory, CPU and disk
    introduce: false            # default true: the front adds their name to the prompt, a
                                # news place and the skills' timezones from their timezone, and
                                # the shared library; false: the persona as written (timezone only)
    record: true                # default false: the persona's `recording:` removed
    keep_logs: 0                # days of logs (default 30); 0 keeps every log, and the
                                # console output goes to the journal instead of console.log
    connect_secret: false       # default true: only the front (or the device door) reaches them
    persona_at_boot: true       # default false: their persona starts when their Huxley does,
                                # not at their first connect (reminders while nobody's there)
    personas: [abuelos]         # rendered for them; default: the front's offered ones
    persona: abuelos            # the one their Huxley starts with
    manage_skills: true         # default false: the app shows them Skills (turn one on or off,
                                # its settings and keys); what they change goes in `overlay`
    lan: true                   # listen on every address, not only 127.0.0.1 (a walkie at home)
    spotify: {ws: 9091, pcm: 4713}  # their own Soloist's ports; no block: the skill's
                                # defaults (9090, 4712), which only one person can have
    page: https://...           # a page about them, linked from their name on the People page
    env:                        # more runtime settings; secrets go in secrets.env
      HUXLEY_EVENT_NAMES: phone.status
    overlay:                    # merged onto a persona: maps merge, lists replace, null deletes
      abuelos:
        skills: {news: {location: Somewhere}}
    skills_off:                 # written by the front: what they had set in a skill they
      abuelos:                  # turned off in the app, given back when they turn it on
        stocks: {watchlist: [AAPL]}

A preset (`PRESETS`) only fills in a new file; nothing reads it later.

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
EDGE = "edge"
STABLE = "stable"
RINGS = (EDGE, STABLE)
GUEST = "guest"
HOUSEHOLD = "household"
HOME = "home"

# What a preset writes into a new file (a guest is every default).
PRESETS: dict[str, dict[str, Any]] = {
    GUEST: {},
    HOUSEHOLD: {
        "ring": STABLE,
        "protected": True,
        "introduce": False,
        "record": True,
        "keep_logs": 0,
        "connect_secret": False,
        "persona_at_boot": True,
    },
    # Someone on their own (or their family's) server (T1.69, install.sh).
    # Memory for a skill with a browser (rides, T1.77): nobody else's
    # Huxley shares the machine with strangers' here.
    HOME: {"persona_at_boot": True, "manage_skills": True, "memory_mb": 1024},
}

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
_BOOLS = (
    "protected",
    "introduce",
    "record",
    "connect_secret",
    "persona_at_boot",
    "manage_skills",
    "lan",
)
_FILE_ONLY = ("ring", "keep_logs", "memory_mb", "personas", "persona", "spotify", "page", "env")
FILE_KEYS = frozenset({*_FILE_ONLY, "overlay", "skills_off", *_BOOLS})


class PersonFileError(ValueError):
    """A person file that can't be used; the message says which line of it."""


@dataclass(frozen=True)
class PersonSettings:
    ring: str = EDGE
    protected: bool = False
    introduce: bool = True
    record: bool = False
    keep_logs: int = 30
    # Their Huxley's memory cap; None: the unit template's (400 MB), and
    # `protected` has none at all.
    memory_mb: int | None = None
    connect_secret: bool = True
    persona_at_boot: bool = False
    manage_skills: bool = False
    personas: tuple[str, ...] | None = None
    persona: str | None = None
    lan: bool = False
    spotify: tuple[int, int] | None = None  # their Soloist's (ws, pcm) ports
    page: str | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    overlay: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    skills_off: Mapping[str, Mapping[str, Mapping[str, Any]]] = field(default_factory=dict)

    @property
    def ring_name(self) -> str:
        return self.ring

    @property
    def wants_secret(self) -> bool:
        return self.connect_secret

    @property
    def keep_days(self) -> int | None:
        """HUXLEY_LOG_KEEP_DAYS, or None for every log (the runtime's 0)."""
        return self.keep_logs or None


def _fail(path: Path, what: str) -> PersonFileError:
    return PersonFileError(f"{path}: {what}")


def load_settings(path: Path) -> PersonSettings:
    """The settings in `path`; no file is a guest."""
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

    for key in _BOOLS:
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
    ring = raw.get("ring", EDGE)
    if ring not in RINGS:
        raise _fail(path, f"ring must be one of {', '.join(RINGS)}, not {ring!r}")
    keep = raw.get("keep_logs", 30)
    if not isinstance(keep, int) or isinstance(keep, bool) or keep < 0:
        raise _fail(path, "keep_logs must be a whole number of days, 0 or more (0: every log)")
    memory = raw.get("memory_mb")
    if memory is not None and (
        not isinstance(memory, int) or isinstance(memory, bool) or not 256 <= memory <= 65536
    ):
        raise _fail(path, "memory_mb must be a whole number of megabytes, 256 to 65536")
    page = raw.get("page")
    if page is not None and (
        not isinstance(page, str)
        or not page.startswith(("https://", "http://", "/"))
        or "\n" in page
    ):
        raise _fail(path, "page must be a link (https://... or /...)")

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

    off_raw = raw.get("skills_off") or {}
    if not isinstance(off_raw, dict) or not all(
        isinstance(kept, dict) and all(isinstance(v, dict) for v in kept.values())
        for kept in off_raw.values()
    ):
        raise _fail(path, "skills_off must map a persona to skills to their settings")
    skills_off = {str(name): dict(kept) for name, kept in off_raw.items()}

    settings = PersonSettings(
        ring=ring,
        protected=raw.get("protected", False),
        introduce=raw.get("introduce", True),
        record=raw.get("record", False),
        keep_logs=keep,
        memory_mb=memory,
        connect_secret=raw.get("connect_secret", True),
        persona_at_boot=raw.get("persona_at_boot", False),
        manage_skills=raw.get("manage_skills", False),
        personas=personas,
        persona=persona,
        lan=raw.get("lan", False),
        spotify=spotify,
        page=page,
        env=env,
        overlay=overlay,
        skills_off=skills_off,
    )
    if settings.ring == STABLE and (personas is None or persona is None):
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


# What `protected` changes in the unit template
# (scripts/pi/huxley-person@.service, a guest's): never give up
# restarting, 3 s apart (walkie traffic never passes the front, so nothing
# else would start it again; no backoff, systemd 255's RestartSteps never
# resets while the unit runs), and first, not last, for memory, CPU and
# disk. OOMScoreAdjust is the user manager's own (200 on the Pi): an
# unprivileged unit can't go lower, so this says what they really get;
# guests get 500.
PROTECTED_UNIT = """\
[Unit]
StartLimitIntervalSec=0

[Service]
Slice=app.slice
MemoryMax=infinity
CPUWeight=100
Nice=0
OOMScoreAdjust=200
IOSchedulingClass=best-effort
RestartSec=3
"""

# keep_logs: 0 keeps every log, so the console output too: to the journal,
# as a server's, instead of this run's console.log only.
KEEP_CONSOLE_UNIT = """\
[Service]
StandardOutput=journal
StandardError=inherit
"""

DROPIN_HEADER = (
    "# Written by huxley-front from their person.yaml (T1.66). Edits are overwritten.\n"
)


def unit_dropin(settings: PersonSettings, *, stable_root: Path) -> str | None:
    """The drop-in for this person's unit, from their settings; None: the
    template as it is (a guest's)."""
    parts: list[str] = []
    if settings.protected:
        parts.append(PROTECTED_UNIT)
    elif settings.memory_mb is not None:
        parts.append(f"[Service]\nMemoryMax={settings.memory_mb}M\n")
    if settings.keep_logs == 0:
        parts.append(KEEP_CONSOLE_UNIT)
    if settings.ring == STABLE:
        # The stable checkout's code, never synced here: a restart must not
        # change the venv under another server running from it (its
        # deploy syncs it). Their own directory stays the working one.
        parts.append(
            "[Service]\n"
            "ExecStart=\n"
            f"ExecStart=%h/.local/bin/uv run --no-sync --project {stable_root}"
            " --package huxley huxley\n"
        )
    if not parts:
        return None
    return DROPIN_HEADER + "\n".join(parts)
