"""Someone's own server: the home preset, places, and the key check (T1.69)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from huxley_front import openai_key
from huxley_front.cli import main
from huxley_front.config import config_from_dict
from huxley_front.people import ZONE_TAB, _zone_places, invite, place_for, settings_path
from huxley_front.person_file import PersonFileError, PersonSettings, load_settings, unit_dropin
from tests.conftest import REPO

if TYPE_CHECKING:
    from huxley_front.config import FrontConfig
    from huxley_front.db import Database


def test_a_new_person_starts_with_the_configured_preset(
    cfg: FrontConfig, db: Database, tmp_path: Path
) -> None:
    guest, _ = invite(cfg, db, name="Guest")
    assert not settings_path(cfg, guest.id).exists()
    home = config_from_dict(
        {
            "people_root": str(tmp_path / "people"),
            "repo_root": str(cfg.repo_root),
            "new_people": "home",
        }
    )
    owner, _ = invite(home, db, name="Sam")
    settings = load_settings(settings_path(home, owner.id))
    assert settings.manage_skills
    assert settings.persona_at_boot
    # A stranger's link opens no more than a guest's does.
    assert settings.connect_secret
    assert not settings.lan
    assert not settings.protected
    # Room for a skill with a browser (rides: 370 to 560 MB more, T1.77).
    assert settings.memory_mb == 1024
    dropin = unit_dropin(settings, stable_root=tmp_path)
    assert dropin is not None and "MemoryMax=1024M" in dropin


def test_memory_mb_is_checked_and_protected_has_no_cap(tmp_path: Path) -> None:
    path = tmp_path / "person.yaml"
    path.write_text("memory_mb: 100\n")
    with pytest.raises(PersonFileError, match="memory_mb"):
        load_settings(path)
    path.write_text("protected: true\nmemory_mb: 1024\n")
    dropin = unit_dropin(load_settings(path), stable_root=tmp_path)
    assert dropin is not None and "MemoryMax=infinity" in dropin and "1024M" not in dropin


def test_an_unknown_preset_is_refused() -> None:
    with pytest.raises(ValueError, match="new_people"):
        config_from_dict({"new_people": "nobody"})
    assert config_from_dict({}).new_people == "guest"


def test_guests_manage_nothing() -> None:
    assert PersonSettings().manage_skills is False


@pytest.mark.skipif(not ZONE_TAB.is_file(), reason="no timezone table here")
def test_every_timezone_has_a_city() -> None:
    chile = place_for("America/Santiago")
    assert chile is not None
    assert (chile.location, chile.country_code, chile.units) == ("Santiago", "CL", "metric")
    assert -34 < chile.latitude < -33
    assert -71 < chile.longitude < -70
    boise = place_for("America/Boise")
    assert boise is not None
    assert boise.units == "imperial"
    # The short list wins: the city people mean, not the table's.
    assert place_for("America/Los_Angeles").location == "San Francisco"  # type: ignore[union-attr]
    assert place_for("Nowhere/Land") is None


def test_no_timezone_table_is_not_an_error(tmp_path: Path) -> None:
    assert _zone_places(tmp_path / "none.tab") == {}


# -- the key -------------------------------------------------------------


async def _openai(reply: dict[str, Any] | int) -> TestServer:
    async def handle(request: web.Request) -> web.StreamResponse:
        assert request.headers["Authorization"] == "Bearer sk-test"
        if isinstance(reply, int):
            return web.Response(status=reply)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "session.created"})
        asked = json.loads((await ws.receive()).data)
        assert asked["type"] == "response.create"
        assert asked["response"]["output_modalities"] == ["text"]
        await ws.send_json(reply)
        return ws

    app = web.Application()
    app.router.add_get("/", handle)
    server = TestServer(app)
    await server.start_server()
    return server


def _failed(code: str) -> dict[str, Any]:
    return {
        "type": "response.done",
        "response": {"status": "failed", "status_details": {"error": {"code": code}}},
    }


@pytest.mark.parametrize(
    ("reply", "ok", "refused", "says"),
    [
        ({"type": "response.done", "response": {"status": "completed"}}, True, False, "works"),
        # Cut at 16 tokens: it answered.
        ({"type": "response.done", "response": {"status": "incomplete"}}, True, False, "works"),
        ({"type": "error", "error": {"code": "invalid_api_key"}}, False, True, "doesn't know"),
        (_failed("insufficient_quota"), False, True, "no credit"),
        (_failed("credit_balance_exhausted"), False, True, "no credit"),
        (_failed("project_spend_limit_exceeded"), False, True, "spending limit"),
        (_failed("something_new"), False, True, "something_new"),
        (401, False, True, "doesn't know"),
        (404, False, True, "voice model"),
        (500, False, False, "500"),
    ],
)
async def test_the_key_is_tried_with_an_answer(
    reply: dict[str, Any] | int, ok: bool, refused: bool, says: str
) -> None:
    server = await _openai(reply)
    try:
        verdict = await openai_key.check("sk-test", url=str(server.make_url("/")))
    finally:
        await server.close()
    assert (verdict.ok, verdict.refused) == (ok, refused)
    assert says in verdict.say


async def test_no_internet_is_not_a_bad_key() -> None:
    verdict = await openai_key.check("sk-test", url="http://127.0.0.1:1")
    assert (verdict.ok, verdict.refused) == (False, False)


def test_saving_the_key_keeps_the_rest(tmp_path: Path) -> None:
    path = tmp_path / "config" / "openai.env"
    assert not openai_key.present(path)
    openai_key.save(path, "sk-one")
    path.write_text("OTHER=1\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
    openai_key.save(path, "sk-two")
    assert path.read_text(encoding="utf-8") == "OTHER=1\nHUXLEY_OPENAI_API_KEY=sk-two\n"
    assert path.stat().st_mode & 0o777 == 0o600
    assert openai_key.present(path)


def test_the_key_is_tried_on_the_model_huxley_uses() -> None:
    config = (REPO / "server/runtime/src/huxley/config.py").read_text(encoding="utf-8")
    assert f'openai_model: str = "{openai_key.MODEL}"' in config


# -- from the terminal ---------------------------------------------------


@pytest.fixture
def config(cfg: FrontConfig, tmp_path: Path) -> str:
    path = tmp_path / "conf" / "front.toml"
    path.parent.mkdir()
    path.write_text(
        f'public_origin = "https://pi.example.ts.net"\ndb_path = "{cfg.db_path}"\n'
        f'people_root = "{cfg.people_root}"\nrepo_root = "{cfg.repo_root}"\n'
        'systemctl = false\nnew_people = "home"\n',
        encoding="utf-8",
    )
    return str(path)


def test_a_phone_in_the_room_gets_just_the_link(
    config: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--config", config, "add", "Sam", "--here"]) == 0
    out = capsys.readouterr().out
    assert "https://pi.example.ts.net/join/" in out
    assert "message to send" not in out
    assert main(["--config", config, "link", "Sam"]) == 0
    assert "message to send" in capsys.readouterr().out


def test_the_key_is_asked_until_one_works(
    config: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    typed = iter(["", "hello", "sk-wrong", " sk-right\n"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(typed))

    async def check(key: str) -> openai_key.Verdict:
        ok = key == "sk-right"
        return openai_key.Verdict(ok, "works" if ok else "no", refused=not ok)

    monkeypatch.setattr(openai_key, "check", check)
    assert main(["--config", config, "key"]) == 0
    path = Path(config).parent / "openai.env"
    assert path.read_text(encoding="utf-8") == "HUXLEY_OPENAI_API_KEY=sk-right\n"
    out = capsys.readouterr().out
    assert "sk-" in out  # says what a key looks like
    assert "sk-wrong" not in out
    assert "sk-right" not in out
    assert main(["--config", config, "key", "--check"]) == 0
