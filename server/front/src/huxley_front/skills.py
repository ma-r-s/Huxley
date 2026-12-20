"""Skills a person turns on from the app, kept (T1.69).

With `manage_skills`, the app's Skills screen works through the front:
their Huxley writes the change into its rendered persona.yaml and
reloads, as it does without a front. That file is rewritten on every
render (a rename, an update), so what differs from a plain render goes
into their person file's overlay, which every render applies. A skill's
keys are not here: their Huxley stores them in the persona's data
folder, which no render touches.

Turned off in the app, a skill's settings leave the persona file with
it (keys stay). What they had set waits in their person file
(`skills_off`) and comes back when they turn it on again.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import structlog
import yaml

from huxley_front.changes import read_raw, validate, write_raw
from huxley_front.people import person_dir, render_persona, ring_personas, settings_path
from huxley_front.person_file import load_settings, merge

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

# What the app may send for someone who manages their skills. Not here:
# `install_skill` (runs a package from the internet) and `restart_server`.
READS = frozenset({"get_skills_state"})
WRITES = frozenset({"set_skill_enabled", "set_skill_config"})
SECRETS = frozenset({"set_skill_secret", "delete_skill_secret"})
ALLOWED = READS | WRITES | SECRETS

logger = structlog.get_logger()


def difference(base: Mapping[str, Any], wanted: Mapping[str, Any]) -> dict[str, Any]:
    """The overlay that turns `base` into `wanted` (person_file.merge):
    maps by key, `None` for a key to delete, anything else whole."""
    out: dict[str, Any] = {key: None for key in base if key not in wanted}
    for key, value in wanted.items():
        if key not in base:
            out[key] = value
        elif isinstance(value, dict) and isinstance(base[key], dict):
            inner = difference(base[key], value)
            if inner:
                out[key] = inner
        elif value != base[key]:
            out[key] = value
    return out


def rendered_file(cfg: FrontConfig, person_id: str, persona: str) -> Path:
    return person_dir(cfg, person_id) / "personas" / persona / "persona.yaml"


def _plain(
    cfg: FrontConfig, person: Person, persona: str, with_skills: Iterable[str]
) -> tuple[dict[str, Any], frozenset[str]]:
    """Their skills as a render would write them had they never changed
    one, plus `with_skills`; and the skills the persona itself comes with."""
    settings = load_settings(settings_path(cfg, person.id))
    source = ring_personas(cfg, settings) / persona / "persona.yaml"
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    own = frozenset(raw.get("skills") or {})
    overlay = dict(settings.overlay.get(persona) or {})
    overlay["skills"] = {name: {} for name in with_skills if name not in own}
    rendered = render_persona(
        raw,
        timezone=person.timezone,
        cfg=cfg,
        name=person.name,
        settings=settings,
        overlay=overlay,
    )
    return rendered.get("skills") or {}, own


def _running(cfg: FrontConfig, person: Person, persona: str) -> dict[str, Any]:
    text = rendered_file(cfg, person.id, persona).read_text(encoding="utf-8")
    skills: dict[str, Any] = yaml.safe_load(text).get("skills") or {}
    return skills


def starting_config(cfg: FrontConfig, person: Person, persona: str, skill: str) -> dict[str, Any]:
    """What `skill` starts with when they turn it on: the persona's own
    settings for it, their timezone, their city. Their Huxley alone would
    start it empty: turned off and on again, the news would have no place.
    Empty when there is nothing to add, or when it is on already."""
    if skill in _running(cfg, person, persona):
        return {}
    plain, _ = _plain(cfg, person, persona, [skill])
    start: dict[str, Any] = plain.get(skill) or {}
    settings = load_settings(settings_path(cfg, person.id))
    kept = (settings.skills_off.get(persona) or {}).get(skill)
    return merge(start, kept) if kept else start


def saved_config(
    cfg: FrontConfig, person: Person, persona: str, skill: str, sent: Mapping[str, Any]
) -> dict[str, Any]:
    """What a save from the app becomes: the fields it sent (`None`: the
    field was emptied) over what the skill has now, or gets back when
    turned on. Their Huxley replaces the whole block, which would drop
    what the form doesn't show (a timezone a render added) and, for a
    skill that's off, what was set aside."""
    running = _running(cfg, person, persona)
    base = running.get(skill) if skill in running else None
    if not isinstance(base, dict):
        base = starting_config(cfg, person, persona, skill) if skill not in running else {}
    return merge(base, sent)


def keep(cfg: FrontConfig, db: Database, person: Person, persona: str) -> list[str]:
    """Put the skills their Huxley runs now into their overlay. Returns
    the skills whose overlay changed (nothing written when none did).
    Blocking: run it in a thread, under the person's change lock."""
    path = settings_path(cfg, person.id)
    settings = load_settings(path)
    overlay = dict(settings.overlay.get(persona) or {})
    before = overlay.pop("skills", None) or {}
    running = _running(cfg, person, persona)
    plain, own = _plain(cfg, person, persona, running)
    after = difference(plain, running)
    for name in running:
        if name not in own:
            after.setdefault(name, {})  # theirs, with nothing of its own set
    changed = sorted(k for k in {*before, *after} if before.get(k, ...) != after.get(k, ...))
    if not changed:
        return []
    off_before = dict(settings.skills_off.get(persona) or {})
    off = {name: kept for name, kept in off_before.items() if name not in running}
    for name, was in before.items():
        if name not in running and isinstance(was, dict) and was:
            off[name] = was  # what they had set, until they turn it on
    header, file_raw = read_raw(path)
    old = file_raw.get("overlay")
    if after:
        overlay["skills"] = after
    overlays = {**(old or {}), persona: overlay}
    if not overlay:
        del overlays[persona]
    new_raw = {**file_raw, "overlay": overlays}
    if not overlays:
        del new_raw["overlay"]
    offs = {**(file_raw.get("skills_off") or {}), persona: off}
    if not off:
        del offs[persona]
    new_raw.pop("skills_off", None)
    if offs:
        new_raw["skills_off"] = offs
    validate(path, new_raw)
    write_raw(path, header, new_raw)
    db.record_change(
        person.id,
        "overlay",
        json.dumps(old, ensure_ascii=False) if old else None,
        json.dumps(overlays, ensure_ascii=False) if overlays else None,
        by="them",
    )
    if off != off_before:
        logger.info(
            "front.skills.set_aside",
            person=person.id,
            persona=persona,
            set_aside=sorted(set(off) - set(off_before)),
            given_back=sorted(set(off_before) - set(off)),
        )
    return changed
