"""Skills a person turns on from the app, kept (T1.69).

With `manage_skills`, the app's Skills screen works through the front:
their Huxley writes the change into its rendered persona.yaml and
reloads, as it does without a front. That file is rewritten on every
render (a rename, an update), so what differs from a plain render goes
into their person file's overlay, which every render applies. A skill's
keys are not here: their Huxley stores them in the persona's data
folder, which no render touches.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import yaml

from huxley_front.changes import read_raw, validate, write_raw
from huxley_front.people import person_dir, render_persona, ring_personas, settings_path
from huxley_front.person_file import load_settings

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

# What the app may send for someone who manages their skills. Not here:
# `install_skill` (runs a package from the internet) and `restart_server`.
READS = frozenset({"get_skills_state"})
WRITES = frozenset({"set_skill_enabled", "set_skill_config"})
SECRETS = frozenset({"set_skill_secret", "delete_skill_secret"})
ALLOWED = READS | WRITES | SECRETS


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


def keep(cfg: FrontConfig, db: Database, person: Person, persona: str) -> list[str]:
    """Put the skills their Huxley runs now into their overlay. Returns
    the skills whose overlay changed (nothing written when none did).
    Blocking: run it in a thread, under the person's change lock."""
    path = settings_path(cfg, person.id)
    settings = load_settings(path)
    overlay = dict(settings.overlay.get(persona) or {})
    before = overlay.pop("skills", None) or {}
    raw = yaml.safe_load(
        (ring_personas(cfg, settings) / persona / "persona.yaml").read_text("utf-8")
    )
    plain = render_persona(
        raw,
        timezone=person.timezone,
        cfg=cfg,
        name=person.name,
        settings=settings,
        overlay=overlay,
    )
    running = yaml.safe_load(rendered_file(cfg, person.id, persona).read_text("utf-8"))
    after = difference(plain.get("skills") or {}, running.get("skills") or {})
    changed = sorted(k for k in {*before, *after} if before.get(k, ...) != after.get(k, ...))
    if not changed:
        return []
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
    validate(path, new_raw)
    write_raw(path, header, new_raw)
    db.record_change(
        person.id,
        "overlay",
        json.dumps(old, ensure_ascii=False) if old else None,
        json.dumps(overlays, ensure_ascii=False) if overlays else None,
        by="them",
    )
    return changed
