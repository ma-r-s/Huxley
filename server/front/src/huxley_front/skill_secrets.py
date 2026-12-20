"""A skill's secret set from the machine's terminal (T1.77).

`huxley-users secret set WHO SKILL KEY` takes the value on stdin only
(never argv, so never in `ps` or shell history), writes it where their
Huxley keeps that skill's secrets (`<persona>/data/secrets/<skill>/
values.json`, 600, the runtime's own format), and records that it was
set, never what. Made for a value made on another computer and sent over
ssh: rides' Uber session (`scripts/rides_login.py`).

The persona is the one with that skill on; with two, it refuses: two
copies would rotate apart (Uber's cookies do) and one would revoke the
other.
"""

from __future__ import annotations

import json
import re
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


def check_name(what: str, name: str) -> str:
    if not _NAME.fullmatch(name):
        msg = f"{what} {name!r}: lowercase letters, digits, - and _ only"
        raise SecretError(msg)
    return name


def persona_with(cfg: FrontConfig, person: Person, skill: str) -> str:
    """The one rendered persona of theirs with `skill` on."""
    root = person_dir(cfg, person.id) / "personas"
    found: list[str] = []
    for path in sorted(root.glob("*/persona.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        skills = raw.get("skills") if isinstance(raw, dict) else None
        if isinstance(skills, dict) and skill in skills:
            found.append(path.parent.name)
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
    return (
        person_dir(cfg, person.id)
        / "personas"
        / persona
        / "data"
        / "secrets"
        / skill
        / "values.json"
    )


def read_value(text: str) -> str:
    """The value as piped: one trailing newline isn't part of it."""
    value = text[:-1] if text.endswith("\n") else text
    if not value.strip():
        msg = "nothing on stdin: pipe the value in (never on the command line)"
        raise SecretError(msg)
    if len(value.encode()) > MAX_BYTES:
        msg = f"the value is over {MAX_BYTES // 1000} KB"
        raise SecretError(msg)
    return value


def write(path: Path, key: str, value: str | None) -> bool:
    """Set (or with None, remove) one key, keeping the others; True if the
    file changed. Written whole and renamed into place, 600 in a 700 folder."""
    data: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            msg = f"{path} doesn't read as JSON: fix or remove it first"
            raise SecretError(msg) from exc
        if isinstance(loaded, dict):
            data = loaded
    if value is None:
        if key not in data:
            return False
        del data[key]
    else:
        data[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(path)
    return True
