"""A person's directory: their timezone everywhere, their data never touched."""

from __future__ import annotations

import stat
from typing import TYPE_CHECKING

import pytest
import yaml

from huxley_front.config import FrontConfig, PersonaOffer
from huxley_front.people import render_person, slug
from tests.conftest import add

if TYPE_CHECKING:
    from huxley_front.db import Database


def test_slug() -> None:
    assert slug("Alex Kim") == "alex-kim"
    assert slug("  José Núñez! ") == "jose-nunez"
    assert slug("!!!") == "person"


def _persona(cfg: FrontConfig, person_id: str, name: str) -> dict[str, object]:
    path = cfg.people_root / person_id / "personas" / name / "persona.yaml"
    loaded = yaml.safe_load(path.read_text())
    assert isinstance(loaded, dict)
    return loaded


def test_their_timezone_and_place_reach_every_skill(cfg: FrontConfig, db: Database) -> None:
    person = add(db, timezone="America/Los_Angeles")
    render_person(cfg, person)
    chief = _persona(cfg, person.id, "chief")
    skills = chief["skills"]
    assert isinstance(skills, dict)
    assert chief["timezone"] == "America/Los_Angeles"
    assert skills["system"]["timezone"] == "America/Los_Angeles"
    assert skills["reminders"]["timezone"] == "America/Los_Angeles"
    assert skills["search"]["timezone"] == "America/Los_Angeles"
    assert skills["news"]["location"] == "San Francisco"
    assert skills["news"]["units"] == "imperial"
    assert "recording" not in chief


def test_no_timezone_keeps_the_persona(cfg: FrontConfig, db: Database) -> None:
    person = add(db, timezone=None)
    render_person(cfg, person)
    chief = _persona(cfg, person.id, "chief")
    assert chief["timezone"] == "America/New_York"


def test_files_and_modes(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    root = render_person(cfg, person)
    env = (root / "huxley.env").read_text()
    assert f"HUXLEY_SERVER_PORT={person.port}" in env
    assert f"HUXLEY_CONNECT_SECRET={person.connect_secret}" in env
    assert "HUXLEY_SERVER_HOST=127.0.0.1" in env
    assert "TZ=America/Los_Angeles" in env
    assert stat.S_IMODE((root / "huxley.env").stat().st_mode) == 0o600
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    shared = root / "personas" / "_shared"
    assert shared.is_symlink() and shared.resolve() == (cfg.personas_dir / "_shared").resolve()
    # sounds_path: ../../_shared/sounds from the librarian's data dir
    sounds = root / "personas" / "librarian" / "data" / "../../_shared/sounds"
    assert sounds.resolve().is_dir()


def test_rerender_keeps_their_data(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    root = render_person(cfg, person)
    kept = root / "personas" / "chief" / "data" / "chief.db"
    kept.write_text("their history")
    person = db.update_person(person.id, timezone="Europe/Madrid")
    render_person(cfg, person)
    assert kept.read_text() == "their history"
    assert _persona(cfg, person.id, "chief")["timezone"] == "Europe/Madrid"


def test_a_persona_no_longer_offered_is_hidden(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    root = render_person(cfg, person)
    fewer = FrontConfig(**{**cfg.__dict__, "personas": (PersonaOffer("chief", "Chief", ""),)})
    render_person(fewer, person)
    assert not (root / "personas" / "buddy" / "persona.yaml").exists()
    assert (root / "personas" / "buddy" / "data").is_dir()


def test_the_library_is_shared(cfg: FrontConfig, db: Database, tmp_path: object) -> None:
    library = cfg.repo_root / "library"
    with_library = FrontConfig(**{**cfg.__dict__, "library": library})
    person = add(db)
    render_person(with_library, person)
    skills = _persona(cfg, person.id, "librarian")["skills"]
    assert isinstance(skills, dict)
    assert skills["audiobooks"]["library"] == str(library)


def test_the_runtime_loads_what_is_rendered(
    cfg: FrontConfig, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    persona_mod = pytest.importorskip("huxley.persona")
    person = add(db)
    root = render_person(cfg, person)
    for name in ("chief", "librarian", "buddy"):
        spec = persona_mod.load_persona(root / "personas" / name)
        assert spec.timezone == "America/Los_Angeles"
