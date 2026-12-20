"""Skills a person turns on from the app: let through, and kept (T1.69)."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from huxley_front import skills
from huxley_front.people import render_person, settings_path
from huxley_front.person_file import PRESETS, load_settings, merge
from huxley_front.web import build_app
from tests.conftest import ORIGIN, FakeHuxley, add, sign_in

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person


def _write_settings(cfg: FrontConfig, person: Person, raw: dict[str, Any]) -> None:
    path = settings_path(cfg, person.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# theirs\n" + yaml.safe_dump(raw), encoding="utf-8")


def _change(cfg: FrontConfig, person: Person, edit: Callable[[dict[str, Any]], None]) -> None:
    """What their Huxley does with a message from the Skills screen."""
    path = skills.rendered_file(cfg, person.id, "chief")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(raw["skills"])
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")


def _running(cfg: FrontConfig, person: Person) -> dict[str, Any]:
    path = skills.rendered_file(cfg, person.id, "chief")
    loaded: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))["skills"]
    return loaded


@pytest.mark.parametrize(
    ("base", "wanted"),
    [
        ({"a": {"x": 1}}, {"a": {"x": 2}}),
        ({"a": {"x": 1, "y": 2}}, {"a": {"y": 2}}),
        ({"a": {}, "b": {}}, {"b": {}}),
        ({"a": {}}, {"a": {}, "radio": {"stations": [1, 2]}}),
        ({"a": {"l": [1, 2]}}, {"a": {"l": [1]}}),
        ({}, {}),
    ],
)
def test_the_difference_merges_back(base: dict[str, Any], wanted: dict[str, Any]) -> None:
    assert merge(base, skills.difference(base, wanted)) == wanted


def test_what_they_change_survives_the_next_render(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    _write_settings(cfg, person, {"manage_skills": True, "overlay": {"chief": {"voice": "ash"}}})
    render_person(cfg, person)
    gone = next(iter(_running(cfg, person)))

    def edit(block: dict[str, Any]) -> None:
        del block[gone]
        block["radio"] = {"default": "rne"}

    _change(cfg, person, edit)
    assert skills.keep(cfg, db, person, "chief") == sorted([gone, "radio"])
    render_person(cfg, person)
    after = _running(cfg, person)
    assert gone not in after
    assert after["radio"] == {"default": "rne"}
    # The rest of their file is as it was, comment included.
    text = settings_path(cfg, person.id).read_text(encoding="utf-8")
    assert text.startswith("# theirs\n")
    assert load_settings(settings_path(cfg, person.id)).overlay["chief"]["voice"] == "ash"
    # Nothing new to keep: nothing written.
    assert skills.keep(cfg, db, person, "chief") == []


def test_putting_it_back_empties_the_overlay(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    _write_settings(cfg, person, {"manage_skills": True})
    render_person(cfg, person)
    plain = _running(cfg, person)
    _change(cfg, person, lambda block: block.update(radio={}))
    assert skills.keep(cfg, db, person, "chief") == ["radio"]
    _change(cfg, person, lambda block: block.pop("radio"))
    assert skills.keep(cfg, db, person, "chief") == ["radio"]
    assert load_settings(settings_path(cfg, person.id)).overlay == {}
    render_person(cfg, person)
    assert _running(cfg, person) == plain


def test_a_rename_after_a_change_keeps_it_out_of_the_overlay(
    cfg: FrontConfig, db: Database
) -> None:
    """Only their own change is kept, not what a render fills in (their
    timezone in a skill's settings): else a move would never reach it."""
    person = add(db)
    _write_settings(cfg, person, {"manage_skills": True})
    render_person(cfg, person)
    _change(cfg, person, lambda block: block.update(radio={}))
    skills.keep(cfg, db, person, "chief")
    assert load_settings(settings_path(cfg, person.id)).overlay == {
        "chief": {"skills": {"radio": {}}}
    }


def test_turned_off_and_on_again_it_is_as_it_was(cfg: FrontConfig, db: Database) -> None:
    person = add(db)  # America/Los_Angeles
    _write_settings(cfg, person, {"manage_skills": True})
    render_person(cfg, person)
    news = _running(cfg, person)["news"]
    assert news["location"] == "San Francisco"
    assert skills.starting_config(cfg, person, "chief", "news") == {}  # on already
    _change(cfg, person, lambda block: block.pop("news"))
    skills.keep(cfg, db, person, "chief")
    back = skills.starting_config(cfg, person, "chief", "news")
    assert back == news
    _change(cfg, person, lambda block: block.update(news=back))
    assert skills.keep(cfg, db, person, "chief") == ["news"]
    assert load_settings(settings_path(cfg, person.id)).overlay == {}


def test_what_they_set_comes_back_when_they_turn_it_on_again(
    cfg: FrontConfig, db: Database
) -> None:
    """Their Huxley drops a skill's settings when it's turned off; a
    newcomer's watchlist was gone after off and on (T1.69)."""
    person = add(db)
    _write_settings(cfg, person, {"manage_skills": True})
    render_person(cfg, person)
    _change(cfg, person, lambda block: block.update(stocks={"watchlist": ["AAPL", "MSFT"]}))
    skills.keep(cfg, db, person, "chief")
    _change(cfg, person, lambda block: block.pop("stocks"))
    assert skills.keep(cfg, db, person, "chief") == ["stocks"]
    assert load_settings(settings_path(cfg, person.id)).skills_off == {
        "chief": {"stocks": {"watchlist": ["AAPL", "MSFT"]}}
    }
    render_person(cfg, person)
    assert "stocks" not in _running(cfg, person)  # off stays off
    back = skills.starting_config(cfg, person, "chief", "stocks")
    assert back == {"watchlist": ["AAPL", "MSFT"]}
    _change(cfg, person, lambda block: block.update(stocks=back))
    skills.keep(cfg, db, person, "chief")
    assert load_settings(settings_path(cfg, person.id)).skills_off == {}
    # A skill the persona comes with: their change to it comes back too.
    _change(cfg, person, lambda block: block["news"].update(location="Lisbon"))
    skills.keep(cfg, db, person, "chief")
    _change(cfg, person, lambda block: block.pop("news"))
    skills.keep(cfg, db, person, "chief")
    assert skills.starting_config(cfg, person, "chief", "news")["location"] == "Lisbon"


def test_a_save_keeps_what_the_form_doesnt_show(cfg: FrontConfig, db: Database) -> None:
    """Their Huxley replaces a skill's whole block on a save (review of
    T1.69: a save while off lost what was set aside; a save while on lost
    keys a render added)."""
    person = add(db)
    _write_settings(cfg, person, {"manage_skills": True})
    render_person(cfg, person)
    news = _running(cfg, person)["news"]
    saved = skills.saved_config(cfg, person, "chief", "news", {"location": "Lisbon"})
    assert saved == {**news, "location": "Lisbon"}
    emptied = skills.saved_config(cfg, person, "chief", "news", {"location": None})
    assert "location" not in emptied and set(emptied) == set(news) - {"location"}
    # Off, with a watchlist set aside: a save of the currency keeps it.
    _change(cfg, person, lambda block: block.update(stocks={"watchlist": ["AAPL"]}))
    skills.keep(cfg, db, person, "chief")
    _change(cfg, person, lambda block: block.pop("stocks"))
    skills.keep(cfg, db, person, "chief")
    assert skills.saved_config(cfg, person, "chief", "stocks", {"currency": "EUR"}) == {
        "watchlist": ["AAPL"],
        "currency": "EUR",
    }


def test_a_skill_the_persona_lacks_follows_them_when_they_move(
    cfg: FrontConfig, db: Database
) -> None:
    person = add(db)
    _write_settings(cfg, person, {"manage_skills": True, "persona": "buddy"})
    render_person(cfg, person)
    path = skills.rendered_file(cfg, person.id, "buddy")

    def running() -> dict[str, Any]:
        loaded: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
        return loaded

    raw = running()
    assert "reminders" not in raw["skills"]
    config = skills.starting_config(cfg, person, "buddy", "reminders")
    assert config == {"timezone": "America/Los_Angeles"}
    raw["skills"]["reminders"] = config
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    assert skills.keep(cfg, db, person, "buddy") == ["reminders"]
    # Kept as "on", without pinning today's timezone.
    assert load_settings(settings_path(cfg, person.id)).overlay == {
        "buddy": {"skills": {"reminders": {}}}
    }
    render_person(cfg, replace(person, timezone="Europe/Madrid"))
    assert running()["skills"]["reminders"] == {"timezone": "Europe/Madrid"}


@pytest.fixture
async def client(cfg: FrontConfig, db: Database) -> AsyncIterator[Any]:
    async with TestClient(TestServer(build_app(cfg, db=db, read_spend=False))) as c:
        yield c


async def _eventually(check: Callable[[], bool]) -> None:
    for _ in range(250):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("never happened")


async def _call(client: Any, session: str) -> Any:
    ws = await client.ws_connect(
        "/ws", headers={"Origin": ORIGIN, "Cookie": f"hx_session={session}"}
    )
    while True:
        msg = await ws.receive(timeout=5)
        assert msg.type == WSMsgType.TEXT, msg
        if json.loads(msg.data)["type"] == "hello":
            return ws


async def test_the_screen_works_only_for_who_manages_them(
    client: Any, cfg: FrontConfig, db: Database
) -> None:
    person = add(db)
    _write_settings(cfg, person, dict(PRESETS["home"]))
    render_person(cfg, person)
    fake = FakeHuxley(person.port, person.connect_secret)
    await fake.start()
    session = sign_in(db, person)
    me = await client.get("/api/me", headers={"Cookie": f"hx_session={session}"})
    assert (await me.json())["manage_skills"] is True
    ws = await _call(client, session)
    for kind in ("get_skills_state", "install_skill", "restart_server", "get_marketplace"):
        await ws.send_json({"type": kind})
    await ws.send_json({"type": "set_skill_enabled", "skill": "radio", "enabled": True})
    await _eventually(lambda: len(fake.received) >= 2)
    _change(cfg, person, lambda block: block.update(radio={}))
    path = settings_path(cfg, person.id)
    await _eventually(lambda: "radio" in path.read_text(encoding="utf-8"))
    await ws.send_json({"type": "set_skill_enabled", "skill": "news", "enabled": False})
    _change(cfg, person, lambda block: block.pop("news"))
    await ws.send_json({"type": "set_skill_enabled", "skill": "news", "enabled": True})
    await _eventually(lambda: len(fake.received) >= 4)
    # A save sends the form's fields; the rest of the block goes along.
    await ws.send_json({"type": "set_skill_config", "skill": "news", "config": {"location": "X"}})
    await _eventually(lambda: len(fake.received) >= 5)
    await ws.close()
    await fake.stop()
    # News goes back on with its place, not empty.
    back = json.loads(fake.received[3])
    assert back["type"] == "set_skill_config"
    assert back["config"]["location"] == "San Francisco"
    saved = json.loads(fake.received[4])
    assert saved["config"] == {**back["config"], "location": "X"}
    kinds = [json.loads(m)["type"] for m in fake.received[:2]]
    assert kinds == ["get_skills_state", "set_skill_enabled"]
