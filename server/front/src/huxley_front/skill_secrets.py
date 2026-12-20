"""A skill's secret set from the machine's terminal (T1.77).

`huxley-users secret set WHO SKILL KEY` takes the value on stdin only
(never argv, so never in `ps` or shell history), writes it where their
Huxley keeps that skill's secrets (`<persona>/data/secrets/<skill>/
values.json`, 600, the runtime's own format), and records that it was
set, never what. Made for a value made on another computer and sent over
ssh: rides' Uber session (`scripts/rides_login.py`).

`set` goes to the one persona with that skill on; with two, it refuses:
two copies would rotate apart (Uber's cookies do) and one would revoke
the other. `clear` removes the key wherever it is, the skill on or off.

Everything is read and checked before anything stops: `planned` says
which files change and how, `write` only writes what it said.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import yaml

from huxley_front.people import person_dir

if TYPE_CHECKING:
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person

MAX_BYTES = 1_000_000
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


class SecretError(ValueError):
    """Said to whoever ran the command; nothing was written."""


@dataclass(frozen=True)
class Planned:
    persona: str
    path: Path
    data: dict[str, Any]  # the whole file as it will be


def check_name(what: str, name: str) -> str:
    if not _NAME.fullmatch(name):
        msg = f"{what} {name!r}: lowercase letters, digits, - and _ only"
        raise SecretError(msg)
    return name


def _personas(cfg: FrontConfig, person: Person) -> list[Path]:
    return sorted(p for p in (person_dir(cfg, person.id) / "personas").glob("*") if p.is_dir())


def persona_with(cfg: FrontConfig, person: Person, skill: str) -> str:
    """The one rendered persona of theirs with `skill` on."""
    found: list[str] = []
    for folder in _personas(cfg, person):
        try:
            raw = yaml.safe_load((folder / "persona.yaml").read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        skills = raw.get("skills") if isinstance(raw, dict) else None
        if isinstance(skills, dict) and skill in skills:
            found.append(folder.name)
    if not found:
        msg = f"{skill} is not on for {person.id} (turn it on first: the app's Skills screen)"
        raise SecretError(msg)
    if len(found) > 1:
        msg = (
            f"{skill} is on in {len(found)} of {person.id}'s personas ({', '.join(found)}): "
            "keep it in one, or each would hold its own copy"
        )
        raise SecretError(msg)
    return found[0]


def secrets_file(cfg: FrontConfig, person: Person, persona: str, skill: str) -> Path:
    root = person_dir(cfg, person.id) / "personas" / persona
    return root / "data" / "secrets" / skill / "values.json"


def read_value(text: str) -> str:
    """The value as piped: one trailing newline isn't part of it."""
    if len(text.encode()) > MAX_BYTES + 1:
        msg = f"the value is over {MAX_BYTES // 1000} KB"
        raise SecretError(msg)
    value = text[:-1] if text.endswith("\n") else text
    if not value.strip():
        msg = "nothing on stdin: pipe the value in (never on the command line)"
        raise SecretError(msg)
    return value


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        msg = f"{path} doesn't read ({exc}): fix or remove it first"
        raise SecretError(msg) from exc
    if not isinstance(loaded, dict):
        msg = f"{path} isn't a JSON object: fix or remove it first"
        raise SecretError(msg)
    return loaded


def planned(
    cfg: FrontConfig, person: Person, skill: str, key: str, value: str | None
) -> list[Planned]:
    """What `set` (a value) or `clear` (None) would write; empty when
    nothing would change."""
    if value is not None:
        persona = persona_with(cfg, person, skill)
        path = secrets_file(cfg, person, persona, skill)
        data = _load(path)
        if data.get(key) == value:
            return []
        return [Planned(persona, path, {**data, key: value})]
    out: list[Planned] = []
    for folder in _personas(cfg, person):
        path = secrets_file(cfg, person, folder.name, skill)
        data = _load(path)
        if key in data:
            out.append(Planned(folder.name, path, {k: v for k, v in data.items() if k != key}))
    return out


def write(plan: Planned) -> None:
    """The whole file, 600 from its first byte, renamed into place in a
    700 folder; a failed write leaves no partial copy."""
    try:
        plan.path.parent.mkdir(parents=True, exist_ok=True)
        plan.path.parent.chmod(0o700)
        tmp = plan.path.with_name(f".{plan.path.name}.tmp")
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(plan.data, indent=2, sort_keys=True))
            tmp.replace(plan.path)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise
    except OSError as exc:
        msg = f"couldn't write {plan.path} ({exc})"
        raise SecretError(msg) from exc
