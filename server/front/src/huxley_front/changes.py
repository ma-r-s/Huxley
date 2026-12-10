"""Changing a person (T1.66 plan v3, step 4): one path for every setting,
wherever it's stored, from the CLI and (step 6) the page.

A change is planned before anything is written: which settings go from
what to what, what renders differently for their Huxley (its env, its
personas, its unit), and whether it must restart to pick that up. Then
it's applied (the person file, the database, the render), recorded
(`changes`: who, when, old and new) and the plan names the command that
undoes it. Someone `protected` needs a yes first. For someone whose
Huxley runs elsewhere the person file is a draft: it's written and
recorded, and nothing of theirs changes.

Settings Mario sets live in person.yaml; the few the person or the
front write (name, email, timezone, allowance) in the database. `set`
takes both the same way: `key=value`, `env.HUXLEY_X=value`, `null` to
go back to the default.
"""

from __future__ import annotations

import copy
import json
import shlex
import tempfile
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from huxley_front.db import ELSEWHERE, clean_name
from huxley_front.people import render_into, settings_path
from huxley_front.person_file import (
    FILE_KEYS,
    LEGACY_KEYS,
    PersonFileError,
    PersonSettings,
    load_settings,
    unit_dropin,
)

if TYPE_CHECKING:
    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

# The database's settings, by the name `set` takes.
DB_KEYS = {
    "name": "name",
    "email": "email",
    "timezone": "timezone",
    "daily": "daily_usd",
    "total": "total_usd",
    "until": "expires_on",
}
# Edited as a whole (`edit`), never one value at a time.
WHOLE_ONLY = frozenset({"overlay"})
SECRET_ENV = frozenset({"HUXLEY_CONNECT_SECRET"})


class ChangeError(ValueError):
    pass


class NothingChangesError(ChangeError):
    """The setting already is that (a second Apply, say)."""


@dataclass(frozen=True)
class Change:
    key: str  # as `set` takes it: daily, persona_at_boot, env.HUXLEY_X
    old: Any  # None: unset (the default)
    new: Any


@dataclass
class Plan:
    person: Person
    changes: list[Change]
    db_fields: dict[str, Any]
    file_raw: dict[str, Any] | None  # the whole new person file; None: unchanged
    renders: list[str] = field(default_factory=list)  # what renders differently
    draft: bool = False  # runs elsewhere: the file is a draft
    protected: bool = False
    header: str | None = None  # the file's leading comments, when `edit` changed them

    @property
    def restart(self) -> bool:
        return bool(self.renders) and self.person.status == "active"

    def undo(self) -> str:
        """The `set` that puts it back."""
        words = [f"{c.key}={shown(c.key, c.old)}" for c in self.changes]
        return "huxley-users set " + " ".join(shlex.quote(w) for w in [self.person.id, *words])

    def text(self) -> str:
        lines = [f"{self.person.id}:"]
        lines += [
            f"  {c.key}: {shown(c.key, c.old)} -> {shown(c.key, c.new)}" for c in self.changes
        ]
        if self.draft:
            lines.append("  a draft: their Huxley runs elsewhere and nothing of theirs changes")
        elif self.person.status != "active":
            lines.append(f"  {self.person.status}: nothing runs, so nothing restarts")
        elif self.renders:
            lines += [f"  renders: {line}" for line in self.renders]
            lines.append("  their Huxley restarts to pick it up")
        else:
            lines.append("  renders the same: no restart")
        lines.append(f"  undo: {self.undo()}")
        return "\n".join(lines)


def shown(key: str, value: Any) -> str:
    """A setting's value as `set` takes it back: a database one as typed,
    a person file's in YAML flow; null for unset."""
    if key in DB_KEYS:
        return "null" if value is None else str(value)
    return flow(value)


def flow(value: Any) -> str:
    """A value as `set` takes it back (YAML flow; null for unset)."""
    if value is None:
        return "null"
    if isinstance(value, str) and yaml.safe_load(value) == value and "," not in value:
        return value
    return (
        str(yaml.safe_dump(value, default_flow_style=True, allow_unicode=True))
        .strip()
        .removesuffix("\n...")
        .removesuffix("...")
        .strip()
    )


def read_raw(path: Path) -> tuple[str, dict[str, Any]]:
    """A person file's leading comments and its settings, as written."""
    if not path.is_file():
        return "", {}
    text = path.read_text(encoding="utf-8")
    header = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        header.append(line)
    try:
        raw = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        msg = f"{path}: not YAML ({exc})"
        raise ChangeError(msg) from exc
    if not isinstance(raw, dict):
        msg = f"{path}: must be a mapping"
        raise ChangeError(msg)
    return "\n".join(header) + ("\n" if header else ""), raw


def write_raw(path: Path, header: str, raw: dict[str, Any]) -> None:
    body = yaml.safe_dump(raw, sort_keys=False, allow_unicode=True) if raw else ""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(header + body, encoding="utf-8")
    tmp.replace(path)


def validate(path: Path, raw: dict[str, Any]) -> PersonSettings:
    """`raw` as a person file, checked the way the front reads one; the
    error names `path`, not the scratch copy."""
    with tempfile.TemporaryDirectory() as scratch:
        probe = Path(scratch) / path.name
        probe.write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
        try:
            return load_settings(probe)
        except PersonFileError as exc:
            raise ChangeError(str(exc).replace(str(probe), str(path))) from exc


def _db_value(key: str, text: str) -> Any:
    if text in ("null", "none", ""):
        if key in ("until", "email"):
            return None
        msg = f"{key} can't be unset"
        raise ChangeError(msg)
    if key == "name":
        name = clean_name(text)
        if name is None:
            msg = f"not a usable name: {text!r} (one line, up to 40 characters)"
            raise ChangeError(msg)
        return name
    if key == "timezone":
        try:
            ZoneInfo(text)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            msg = f"not a timezone: {text!r} (e.g. America/Bogota)"
            raise ChangeError(msg) from exc
        return text
    if key in ("daily", "total"):
        try:
            usd = float(text)
        except ValueError as exc:
            msg = f"{key} is dollars: {text!r}"
            raise ChangeError(msg) from exc
        if not 0 <= usd < 1000:
            msg = f"{key} is 0 to 1000 dollars"
            raise ChangeError(msg)
        return usd
    if key == "until":
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError as exc:
            msg = f"until is a date (2027-01-31) or null: {text!r}"
            raise ChangeError(msg) from exc
    return text


def _file_value(key: str, text: str) -> Any:
    try:
        value = yaml.safe_load(text) if text else None
    except yaml.YAMLError as exc:
        msg = f"{key}: not a value ({exc})"
        raise ChangeError(msg) from exc
    if key == "personas" and isinstance(value, str):
        value = [v.strip() for v in value.split(",") if v.strip()]
    return value


def parse(assignments: list[str]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for arg in assignments:
        key, sep, value = arg.partition("=")
        if not sep or not key:
            msg = f"not key=value: {arg!r}"
            raise ChangeError(msg)
        top = key.split(".", 1)[0]
        if (
            key in DB_KEYS
            or (top == "env" and "." in key)
            or (top in FILE_KEYS and "." not in key)
            # From before step 5: `class=null` drops it (and its undo puts it back).
            or key in LEGACY_KEYS
        ):
            if top in WHOLE_ONLY:
                msg = f"{key}: change it with `huxley-users edit`"
                raise ChangeError(msg)
            out.append((key, value))
            continue
        known = ", ".join(sorted({*DB_KEYS, *FILE_KEYS} - WHOLE_ONLY))
        msg = f"no setting {key!r} (settings: {known}; env.HUXLEY_...)"
        raise ChangeError(msg)
    return out


def plan(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    assignments: list[tuple[str, str]] | None = None,
    *,
    new_file: dict[str, Any] | None = None,
) -> Plan:
    """What `assignments` (or a whole new person file, from `edit`) would
    change. Nothing is written."""
    path = settings_path(cfg, person.id)
    _header, old_raw = read_raw(path)
    raw = copy.deepcopy(new_file) if new_file is not None else copy.deepcopy(old_raw)
    db_fields: dict[str, Any] = {}
    changes: list[Change] = []
    for key, text in assignments or []:
        if key in DB_KEYS:
            column = DB_KEYS[key]
            new = _db_value(key, text)
            old = getattr(person, column)
            if new != old:
                db_fields[column] = new
                changes.append(Change(key, old, new))
            continue
        value = _file_value(key, text)
        if key.startswith("env."):
            env = dict(raw.get("env") or {})
            name = key.removeprefix("env.")
            if value is None:
                env.pop(name, None)
            else:
                env[name] = value
            if env:
                raw["env"] = env
            else:
                raw.pop("env", None)
        elif value is None:
            raw.pop(key, None)
        else:
            raw[key] = value
    if new_file is not None or raw != old_raw:
        changes += _file_changes(old_raw, raw)
    if not changes:
        msg = "nothing changes"
        raise NothingChangesError(msg)
    if person.status == ELSEWHERE and {"daily_usd", "total_usd", "expires_on"} & set(db_fields):
        msg = (
            f"{person.id}'s Huxley runs on its own server: an allowance holds only app calls "
            "through the front, and theirs never pass it"
        )
        raise ChangeError(msg)
    old_settings = validate(path, old_raw)
    new_settings = validate(path, raw)
    after = replace(person, **db_fields)
    result = Plan(
        person=person,
        changes=changes,
        db_fields=db_fields,
        file_raw=raw if raw != old_raw else None,
        draft=person.status == ELSEWHERE,
        protected=old_settings.protected or new_settings.protected,
    )
    if person.status == "active":
        result.renders = rendered_differences(cfg, person, old_settings, after, new_settings)
    return result


def _file_changes(old: dict[str, Any], new: dict[str, Any]) -> list[Change]:
    out: list[Change] = []
    for key in [*old, *(k for k in new if k not in old)]:
        if key == "env":
            before, after = old.get("env") or {}, new.get("env") or {}
            for name in [*before, *(n for n in after if n not in before)]:
                if before.get(name) != after.get(name):
                    out.append(Change(f"env.{name}", before.get(name), after.get(name)))
        elif old.get(key) != new.get(key):
            out.append(Change(key, old.get(key), new.get(key)))
    return out


def _tree(root: Path) -> dict[str, str]:
    """What their Huxley reads from a render: env lines and persona files."""
    out: dict[str, str] = {}
    for line in (root / "huxley.env").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            out[f"env {key}"] = "(secret)" if key in SECRET_ENV else value
    for persona in sorted((root / "personas").glob("*/persona.yaml")):
        out[f"persona {persona.parent.name}"] = persona.read_text(encoding="utf-8")
    return out


def rendered_differences(
    cfg: FrontConfig,
    before: Person,
    old: PersonSettings,
    after: Person,
    new: PersonSettings,
) -> list[str]:
    """What renders differently for their Huxley, one line each."""
    with tempfile.TemporaryDirectory() as scratch:
        try:
            a = _tree(render_into(cfg, before, old, Path(scratch) / "before"))
            b = _tree(render_into(cfg, after, new, Path(scratch) / "after"))
        except PersonFileError as exc:
            raise ChangeError(str(exc)) from exc
    lines: list[str] = []
    for key in sorted({*a, *b}):
        if a.get(key) == b.get(key):
            continue
        kind, _, name = key.partition(" ")
        if kind == "env":
            lines.append(f"{name} {a.get(key, 'unset')} -> {b.get(key, 'unset')}")
        elif key not in a:
            lines.append(f"persona {name} added")
        elif key not in b:
            lines.append(f"persona {name} removed")
        else:
            lines.append(f"persona {name} changes")
    if unit_dropin(old, stable_root=cfg.stable_root) != unit_dropin(
        new, stable_root=cfg.stable_root
    ):
        lines.append("their unit changes")
    return lines


def apply(db: Database, cfg: FrontConfig, change: Plan, *, by: str) -> Person:
    """Write the plan: the person file, the database, the history. The
    render and the restart are the caller's (they may wait)."""
    if change.file_raw is not None:
        path = settings_path(cfg, change.person.id)
        header, _old = read_raw(path)
        write_raw(path, header if change.header is None else change.header, change.file_raw)
    person = (
        db.update_person(change.person.id, **change.db_fields)
        if change.db_fields
        else change.person
    )
    for c in change.changes:
        db.record_change(person.id, c.key, _json(c.old), _json(c.new), by=by)
    return person


def _json(value: Any) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False)
