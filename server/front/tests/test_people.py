"""A person's directory: their timezone everywhere, their data never touched."""

from __future__ import annotations

import stat
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
import yaml

from huxley_front.config import FrontConfig, PersonaOffer, host_timezone
from huxley_front.people import render_person, slug
from tests.conftest import add

if TYPE_CHECKING:
    from pathlib import Path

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


def test_no_timezone_takes_the_servers(cfg: FrontConfig, db: Database) -> None:
    # Mario's Huxley ran in New York (Chief's own) from Colombia: added
    # before the apps sent a zone, and he only uses the watch (2026-12-20).
    cfg = replace(cfg, timezone="Europe/Madrid")
    person = add(db, timezone=None)
    root = render_person(cfg, person)
    chief = _persona(cfg, person.id, "chief")
    skills = chief["skills"]
    assert isinstance(skills, dict)
    assert chief["timezone"] == "Europe/Madrid"
    assert skills["reminders"]["timezone"] == "Europe/Madrid"
    assert skills["news"]["location"] == "Madrid"
    assert "TZ=Europe/Madrid" in (root / "huxley.env").read_text()


def test_their_own_timezone_wins_over_the_servers(cfg: FrontConfig, db: Database) -> None:
    cfg = replace(cfg, timezone="Europe/Madrid")
    person = add(db, timezone="America/Los_Angeles")
    root = render_person(cfg, person)
    assert _persona(cfg, person.id, "chief")["timezone"] == "America/Los_Angeles"
    assert "TZ=America/Los_Angeles" in (root / "huxley.env").read_text()


def _etc(tmp_path: Path, *, timezone: str | None = None, localtime: str | None = None) -> Path:
    etc = tmp_path / "etc"
    etc.mkdir(parents=True)
    if timezone is not None:
        (etc / "timezone").write_text(timezone + "\n")
    if localtime is not None:
        (etc / "localtime").symlink_to(localtime)
    return etc


def test_the_servers_zone_from_the_system(tmp_path: Path) -> None:
    pi = _etc(tmp_path, timezone="America/Bogota")
    assert host_timezone(pi, env={}) == "America/Bogota"
    assert host_timezone(pi, env={"TZ": ":Europe/Madrid"}) == "Europe/Madrid"


def test_the_servers_zone_from_where_localtime_points(tmp_path: Path) -> None:
    mac = _etc(tmp_path, localtime="/var/db/timezone/zoneinfo/America/Bogota")
    assert host_timezone(mac, env={}) == "America/Bogota"


def test_a_server_on_utc_has_no_zone(tmp_path: Path) -> None:
    cloud = _etc(tmp_path, timezone="Etc/UTC", localtime="/usr/share/zoneinfo/UTC")
    assert host_timezone(cloud, env={"TZ": "UTC"}) is None
    assert host_timezone(_etc(tmp_path / "x", timezone="Not/AZone"), env={}) is None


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
