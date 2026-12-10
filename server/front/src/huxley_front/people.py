"""Each person's Huxley: its directory, its persona files, its unit.

`~/huxley-people/<id>/` is the person's working directory:

    personas/<name>/persona.yaml   rendered from the repo's, with their timezone and name
    personas/<name>/data/          theirs: history, timers, reminders
    personas/_shared               -> the repo's shared sounds
    logs/huxley.log                their Huxley's log (the spend reader reads it)
    huxley.env                     port, connect secret, default persona (mode 600)

The runtime finds `./personas/` from its working directory, so nothing
in it changes. Rendering never touches `data/`: re-rendering after a
deploy or a timezone change keeps everything the person made.
"""

from __future__ import annotations

import asyncio
import re
import secrets
import shutil
import sqlite3
import subprocess
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import structlog
import yaml

if TYPE_CHECKING:
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

logger = structlog.get_logger()


@dataclass(frozen=True)
class Place:
    """Where the news skill's weather is for, from a person's timezone."""

    location: str
    latitude: float
    longitude: float
    country_code: str
    units: str


# The usual timezone for a place -> its main city. A timezone missing
# here keeps the persona's own place (New York) in metric.
PLACES: dict[str, Place] = {
    "America/Los_Angeles": Place("San Francisco", 37.77, -122.42, "US", "imperial"),
    "America/Denver": Place("Denver", 39.74, -104.99, "US", "imperial"),
    "America/Phoenix": Place("Phoenix", 33.45, -112.07, "US", "imperial"),
    "America/Chicago": Place("Chicago", 41.88, -87.63, "US", "imperial"),
    "America/New_York": Place("New York", 40.71, -74.0, "US", "imperial"),
    "America/Toronto": Place("Toronto", 43.65, -79.38, "CA", "metric"),
    "America/Vancouver": Place("Vancouver", 49.28, -123.12, "CA", "metric"),
    "America/Mexico_City": Place("Mexico City", 19.43, -99.13, "MX", "metric"),
    "America/Bogota": Place("Bogota", 4.71, -74.07, "CO", "metric"),
    "America/Sao_Paulo": Place("Sao Paulo", -23.55, -46.63, "BR", "metric"),
    "America/Argentina/Buenos_Aires": Place("Buenos Aires", -34.6, -58.38, "AR", "metric"),
    "Europe/London": Place("London", 51.51, -0.13, "GB", "metric"),
    "Europe/Madrid": Place("Madrid", 40.42, -3.7, "ES", "metric"),
    "Europe/Paris": Place("Paris", 48.86, 2.35, "FR", "metric"),
    "Europe/Berlin": Place("Berlin", 52.52, 13.4, "DE", "metric"),
    "Asia/Tokyo": Place("Tokyo", 35.68, 139.69, "JP", "metric"),
    "Asia/Singapore": Place("Singapore", 1.35, 103.82, "SG", "metric"),
    "Australia/Sydney": Place("Sydney", -33.87, 151.21, "AU", "metric"),
}


def slug(name: str) -> str:
    """`Alex Kim` -> `alex-kim`: the person's id, unit instance and directory."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return text[:32].strip("-") or "person"


def new_person_id(db: Database, name_hint: str | None) -> str:
    """A fresh id from the owner's name hint (`owen`, then `owen-2`), or
    `guest-<4 hex>` with none. Never from what the person types later:
    the id names their unit and directory and doesn't change on rename."""
    base = slug(name_hint) if name_hint else f"guest-{secrets.token_hex(2)}"
    candidate, n = base, 2
    while db.id_taken(candidate):
        candidate, n = f"{base}-{n}", n + 1
    return candidate


def invite(
    cfg: FrontConfig,
    db: Database,
    *,
    name: str | None = None,
    email: str | None = None,
    daily_usd: float | None = None,
    total_usd: float | None = None,
    expires_on: str | None = None,
    timezone: str | None = None,
) -> tuple[Person, str]:
    """A person who hasn't joined yet, and their link. Nothing starts
    until they tap Start and say what Huxley should call them (`name` is
    only the prefilled hint). Shared by `huxley-users add` and the People page."""
    tries = 5
    for attempt in range(tries):
        try:
            person = db.add_person(
                person_id=new_person_id(db, name),
                name=name or "",
                email=email,
                daily_usd=daily_usd if daily_usd is not None else cfg.daily_usd,
                total_usd=total_usd if total_usd is not None else cfg.total_usd,
                expires_on=expires_on,
                timezone=timezone,
                port_base=cfg.port_base,
                status="invited",
            )
        except sqlite3.IntegrityError:
            # The CLI and the People page took the same id (or port) at once.
            if attempt == tries - 1:
                raise
            continue
        token = db.create_invite(person.id, days=cfg.invite_days, max_uses=cfg.invite_uses)
        return person, token
    raise AssertionError  # pragma: no cover - the loop returns or raises


def invite_message(cfg: FrontConfig, person: Person, token: str) -> str:
    link = f"{cfg.public_origin}/join/{token}"
    hello = f"Hi {person.name.split()[0]}!" if person.name.strip() else "Hi!"
    return (
        f"{hello} Here's your personal link to try Huxley, a voice assistant "
        "you talk to like a walkie-talkie:\n\n"
        f"{link}\n\n"
        "Open it on your phone (Safari or Chrome). Hold the button, talk, let go. "
        'It runs in the browser; "Add to Home Screen" makes it full screen. '
        f"The link is just for you and works for {cfg.invite_days} days."
    )


def person_dir(cfg: FrontConfig, person_id: str) -> Path:
    return cfg.people_root / person_id


def log_path(cfg: FrontConfig, person_id: str) -> Path:
    return person_dir(cfg, person_id) / "logs" / "huxley.log"


def render_persona(
    raw: dict[str, Any], *, timezone: str | None, cfg: FrontConfig, name: str | None = None
) -> dict[str, Any]:
    """The repo's persona.yaml with this person's timezone, place and name."""
    data = dict(raw)
    data.pop("recording", None)  # never record testers
    skills: dict[str, Any] = {k: dict(v or {}) for k, v in (data.get("skills") or {}).items()}
    if timezone:
        data["timezone"] = timezone
        for skill in ("system", "reminders", "search"):
            if skill in skills:
                skills[skill]["timezone"] = timezone
        place = PLACES.get(timezone)
        if place is not None and "news" in skills:
            skills["news"].update(
                location=place.location,
                latitude=place.latitude,
                longitude=place.longitude,
                country_code=place.country_code,
                units=place.units,
            )
    if cfg.library is not None and "audiobooks" in skills:
        skills["audiobooks"]["library"] = str(cfg.library)
    data["skills"] = skills
    if name:
        # Their own name, as they typed it (db.clean_name: one line). An
        # i18n block's system_prompt replaces the top-level one, so each
        # gets the line.
        line = f"\n\nThe person you're talking with is called {name}."
        if isinstance(data.get("system_prompt"), str):
            data["system_prompt"] = data["system_prompt"].rstrip() + line
        i18n = data.get("i18n")
        if isinstance(i18n, dict):
            blocks: dict[str, Any] = {}
            for lang, block in i18n.items():
                if isinstance(block, dict) and isinstance(block.get("system_prompt"), str):
                    block = {**block, "system_prompt": block["system_prompt"].rstrip() + line}
                blocks[lang] = block
            data["i18n"] = blocks
    return data


def _write(path: Path, text: str, mode: int = 0o644) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(mode)
    tmp.replace(path)


def env_text(person: Person, cfg: FrontConfig) -> str:
    lines = [
        "# Written by huxley-front (docs/multi-user.md); re-rendered on every change.",
        "HUXLEY_SERVER_HOST=127.0.0.1",
        f"HUXLEY_SERVER_PORT={person.port}",
        f"HUXLEY_CONNECT_SECRET={person.connect_secret}",
        f"HUXLEY_PERSONA={cfg.default_persona}",
        "HUXLEY_LOG_FILE=logs/huxley.log",
        "HUXLEY_LOG_KEEP_DAYS=30",
        f"TZ={person.timezone or 'UTC'}",
    ]
    return "\n".join(lines) + "\n"


def render_person(cfg: FrontConfig, person: Person) -> Path:
    """Write (or rewrite) the person's directory. Their data is never touched."""
    root = person_dir(cfg, person.id)
    personas = root / "personas"
    personas.mkdir(parents=True, exist_ok=True)
    (root / "logs").mkdir(exist_ok=True)
    root.chmod(0o700)
    shared = personas / "_shared"
    target = cfg.personas_dir / "_shared"
    if shared.is_symlink() or shared.exists():
        if not shared.is_symlink() or shared.readlink() != target:
            if shared.is_dir() and not shared.is_symlink():
                shutil.rmtree(shared)
            else:
                shared.unlink()
            shared.symlink_to(target)
    else:
        shared.symlink_to(target)
    offered = {offer.name for offer in cfg.personas}
    for name in sorted(offered):
        src = cfg.personas_dir / name / "persona.yaml"
        raw = yaml.safe_load(src.read_text(encoding="utf-8"))
        rendered = render_persona(raw, timezone=person.timezone, cfg=cfg, name=person.name)
        out = personas / name
        (out / "data").mkdir(parents=True, exist_ok=True)
        _write(
            out / "persona.yaml",
            "# Rendered by huxley-front from server/personas/"
            f"{name}/persona.yaml. Edits here are overwritten.\n"
            + yaml.safe_dump(rendered, sort_keys=False, allow_unicode=True),
        )
    # A persona no longer offered: hide it (its data stays).
    for child in personas.iterdir():
        if child.name.startswith("_") or child.name in offered:
            continue
        yaml_file = child / "persona.yaml"
        if yaml_file.is_file():
            yaml_file.unlink()
    _write(root / "huxley.env", env_text(person, cfg), mode=0o600)
    return root


class Units:
    """Starts and stops `huxley-person@<id>` (systemd user units).

    With `systemctl = false` in the config every call only logs, for
    tests and machines without systemd.
    """

    def __init__(self, cfg: FrontConfig) -> None:
        self._cfg = cfg

    def unit(self, person_id: str) -> str:
        return f"{self._cfg.unit_prefix}{person_id}.service"

    def _argv(self, *args: str) -> list[str]:
        return ["systemctl", "--user", *args]

    def run(self, *args: str) -> int:
        if not self._cfg.systemctl:
            logger.info("front.unit.skipped", args=list(args))
            return 0
        result = subprocess.run(self._argv(*args), capture_output=True, text=True, check=False)
        if result.returncode != 0:
            logger.warning(
                "front.unit.failed",
                args=list(args),
                code=result.returncode,
                stderr=result.stderr.strip()[:300],
            )
        return result.returncode

    async def arun(self, *args: str) -> int:
        if not self._cfg.systemctl:
            logger.info("front.unit.skipped", args=list(args))
            return 0
        proc = await asyncio.create_subprocess_exec(
            *self._argv(*args),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err = await proc.communicate()
        code = proc.returncode or 0
        if code != 0:
            logger.warning(
                "front.unit.failed", args=list(args), code=code, stderr=err.decode()[:300]
            )
        return code

    def enable_now(self, person_id: str) -> int:
        return self.run("enable", "--now", self.unit(person_id))

    def restart(self, person_id: str) -> int:
        return self.run("restart", self.unit(person_id))

    def stop_disable(self, person_id: str) -> int:
        return self.run("disable", "--now", self.unit(person_id))

    async def arestart(self, person_id: str) -> int:
        return await self.arun("restart", self.unit(person_id))

    async def aenable_start(self, person_id: str) -> int:
        """Enabled (comes back after a reboot) and a start queued: for a
        person who just joined. Never waits for the start itself."""
        await self.arun("enable", self.unit(person_id))
        return await self.astart(person_id)

    async def astop_disable(self, person_id: str) -> int:
        """Stopped and disabled, without waiting for the stop (up to 20 s)."""
        return await self.arun("disable", "--now", "--no-block", self.unit(person_id))

    async def astart(self, person_id: str) -> int:
        """Queue a start and return: the unit's start can wait minutes
        (NTP, grandpa's server after a power cut) and a call is waiting."""
        await self.arun("reset-failed", self.unit(person_id))
        return await self.arun("start", "--no-block", self.unit(person_id))
