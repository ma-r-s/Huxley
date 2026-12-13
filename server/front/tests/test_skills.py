"""Skills a person turns on from the app: let through, and kept (T1.69)."""

from __future__ import annotations

import asyncio
import json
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
    await ws.close()
    await fake.stop()
    kinds = [json.loads(m)["type"] for m in fake.received]
    assert kinds == ["get_skills_state", "set_skill_enabled"]
