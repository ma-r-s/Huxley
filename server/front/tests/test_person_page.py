"""T1.66 step 6: one person on the People page, all of it, as tiles."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from aiohttp.test_utils import TestClient, TestServer

from huxley_front.admin import build_admin_app
from huxley_front.people import Units, render_person, settings_path
from huxley_front.person_page import firmware_status, latest_errors, pack
from huxley_front.state import FrontState
from tests.conftest import add, free_port

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database

HOST = "127.0.0.1"
NOW = datetime(2026, 12, 9, 22, 0, tzinfo=UTC)


@pytest.fixture
async def front(cfg: FrontConfig, db: Database) -> AsyncIterator[FrontState]:
    admin_cfg = replace(cfg, admin_bind=HOST, admin_port=free_port(), admin_peers=(HOST,))
    state = FrontState(cfg=admin_cfg, db=db, units=Units(admin_cfg))
    yield state
    await state.close()


@pytest.fixture
async def page(front: FrontState) -> AsyncIterator[TestClient]:  # type: ignore[type-arg]
    server = TestServer(build_admin_app(front), host=HOST, port=front.cfg.admin_port)
    async with TestClient(server) as c:
        yield c


def _tiles(html: str) -> list[tuple[str, int]]:
    """(label, width) per card, in order."""
    import re

    return [
        (label, int(width or 1))
        for width, label in re.findall(
            r"<section class='card(?: w(\d))?'><span class=eyebrow>([^<]+)</span>", html
        )
    ]


def test_rows_never_have_a_hole() -> None:
    def widths(cards: list[int]) -> list[int]:
        html = pack([((f"c{i}", ""), w) for i, w in enumerate(cards)])
        return [w for _, w in _tiles(html)]

    # His: Huxley, walkie, Spotify | settings, errors | changes.
    assert widths([1, 1, 1, 2, 1, 2]) == [1, 1, 1, 2, 1, 3]
    # A guest's: Huxley, settings | errors, changes.
    assert widths([1, 2, 1, 2]) == [1, 2, 1, 2]
    # With Spotify only: Huxley, Spotify stretched | settings, errors | changes.
    assert widths([1, 1, 2, 1, 2]) == [1, 2, 2, 1, 3]
    for cards in ([1, 1, 1, 2, 1, 2], [1, 2, 1, 2], [1, 1, 2, 1, 2], [2, 2, 2], [1]):
        assert sum(widths(cards)) % 3 == 0


def test_latest_errors_are_the_last_day_newest_first(tmp_path: Path) -> None:
    log = tmp_path / "huxley.log"

    def event(level: str, ago_h: float, name: str) -> str:
        at = (NOW - timedelta(hours=ago_h)).isoformat()
        return json.dumps({"timestamp": at, "level": level, "event": name})

    log.write_text(
        "\n".join(
            [
                event("error", 30, "too.old"),
                event("error", 5, "first"),
                "not json",
                event("info", 1, "fine"),
                event("error", 2, "second"),
            ]
        )
        + "\n"
    )
    count, lines = latest_errors(log, None, now=NOW)
    assert count == 2
    assert [line.split()[2] for line in lines] == ["second", "first"]
    assert latest_errors(tmp_path / "missing.log", None, now=NOW) == (0, [])


def test_the_errors_card_says_what_it_read() -> None:
    from huxley_front.person_page import errors_card

    young = {"health": {"uptime_s": 17 * 60}, "errors": (0, [])}
    assert "None since it started, 17 min ago." in errors_card(young)[1]
    old = {"health": {"uptime_s": 3 * 86400}, "errors": (0, [])}
    assert "None in the last day." in errors_card(old)[1]
    stopped = {"health": None, "errors": (7, ["a", "b"])}
    assert "7 in the last day" in errors_card(stopped)[1]


def test_no_admin_token_means_no_walkie(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    db.update_person(person.id, status="active")
    render_person(cfg, db.person(person.id) or person)
    assert firmware_status(cfg, db.person(person.id) or person) is None


async def test_a_guest_page(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
) -> None:
    person = add(db, name="Ann <b>", person_id="ann")
    db.update_person(person.id, status="active")
    render_person(front.cfg, db.person(person.id) or person)
    db.record_change(person.id, "total", "5.0", "10.0", by="page")
    response = await page.get(f"/p/{person.id}")
    assert response.status == 200
    html = await response.text()
    assert "Ann &lt;b&gt;" in html and "Ann <b>" not in html
    assert "not answering" in html  # nothing on their port in a test
    # Their Huxley, settings | errors, changes: no walkie, no Spotify.
    assert [label for label, _ in _tiles(html)] == [
        "Their Huxley",
        "Settings",
        "Latest errors",
        "Changes",
    ]
    # Every setting a chip to its form; a guest's defaults aren't filled.
    assert f'href="/p/{person.id}/set?key=keep_logs"' in html
    assert '<a class="chip set" href="/p/' in html
    assert 'class="chip set on"' not in html
    assert "total 5.0 &rarr; 10.0" in html
    # Restart and revoke for someone active.
    assert f'action="/p/{person.id}/restart"' in html


async def test_what_makes_them_different_is_filled(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
) -> None:
    person = add(db)
    path = settings_path(front.cfg, person.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("keep_logs: 0\nlan: true\nenv: {HUXLEY_EVENT_NAMES: phone.status}\n")
    html = await (await page.get(f"/p/{person.id}")).text()
    filled = html.count('class="chip set on"')
    assert filled == 3  # logs forever, on the LAN, the env setting
    assert "<span>logs</span> forever" in html


async def test_nobody_by_that_id(page: TestClient) -> None:  # type: ignore[type-arg]
    assert (await page.get("/p/nobody")).status == 404


# -- the actions -------------------------------------------------------------


def _origin(front: FrontState) -> dict[str, str]:
    return {"Origin": f"http://{HOST}:{front.cfg.admin_port}"}


def _hidden(html: str) -> dict[str, str]:
    import re

    return dict(re.findall(r'<input type=hidden name="?(\w+)"? value="([^"]*)">', html))


def _file(front: FrontState, person_id: str, text: str) -> None:
    path = settings_path(front.cfg, person_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


async def _plan(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    person_id: str,
    key: str,
    value: str,
) -> str:
    reply = await page.post(
        f"/p/{person_id}/plan", data={"key": key, "value": value}, headers=_origin(front)
    )
    return await reply.text()


async def _apply(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    person_id: str,
    shown: str,
) -> tuple[int, str, str]:
    """(status, where it sent us, the page) for the Apply on a plan page."""
    from html import unescape

    fields = {k: unescape(v) for k, v in _hidden(shown).items()}
    reply = await page.post(
        f"/p/{person_id}/set", data=fields, headers=_origin(front), allow_redirects=False
    )
    return reply.status, reply.headers.get("Location", ""), await reply.text()


async def test_a_setting_shows_its_plan_then_applies_and_restarts(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
) -> None:
    person = add(db, "Ann", person_id="ann")
    render_person(front.cfg, person)
    form = await (await page.get("/p/ann/set?key=keep_logs")).text()
    assert 'action="/p/ann/plan"' in form and 'value="30"' in form
    shown = await _plan(page, front, "ann", "keep_logs", "0")
    assert "keep_logs: null -&gt; 0" in shown  # unset (a guest's 30) to 0
    assert "their Huxley restarts to pick it up" in shown
    assert ">Apply</button>" in shown
    assert settings_path(front.cfg, "ann").is_file() is False  # a plan writes nothing
    status, where, _ = await _apply(page, front, "ann", shown)
    assert (status, where) == (303, "/p/ann?done=restarting")
    assert "keep_logs: 0" in settings_path(front.cfg, "ann").read_text()
    assert [(c.by, c.key, c.new) for c in db.changes("ann")] == [("page", "keep_logs", "0")]
    assert "ann" in front.restarts  # nothing answers on their port: idle
    await front.restarts["ann"]
    # The same Apply again (a reload, a second tab): nothing more happens.
    front.restarts.clear()
    status, where, _ = await _apply(page, front, "ann", shown)
    assert (status, where) == (303, "/p/ann?done=same")
    assert front.restarts == {}
    assert len(db.changes("ann")) == 1


async def test_an_apply_after_something_changed_shows_the_new_plan(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
) -> None:
    add(db, "Ann", person_id="ann")
    shown = await _plan(page, front, "ann", "lan", "true")
    # Meanwhile they became protected (the terminal, another tab).
    _file(front, "ann", "protected: true\n")
    status, _, again = await _apply(page, front, "ann", shown)
    assert status == 200
    assert "Something changed since you looked" in again
    assert "Ann is protected: apply" in again
    assert "lan: true" not in settings_path(front.cfg, "ann").read_text()
    status, where, _ = await _apply(page, front, "ann", again)
    assert where == "/p/ann?done=restarting"


async def test_a_bad_value_comes_back_on_its_form(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
) -> None:
    add(db, "Ann", person_id="ann")
    html = await _plan(page, front, "ann", "keep_logs", "<b>soon</b>")
    assert "role=alert" in html and "<b>soon</b>" not in html
    assert 'action="/p/ann/plan"' in html
    assert (await page.get("/p/ann/set?key=overlay")).status == 400
    assert (await page.get("/p/ann/set?key=<b>")).status == 400


async def test_mid_call_it_restarts_when_the_call_ends(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
) -> None:
    add(db, "Ann", person_id="ann")
    front.call_started("ann")
    status, where, _ = await _apply(
        page, front, "ann", await _plan(page, front, "ann", "lan", "true")
    )
    assert where == "/p/ann?done=after_call"
    assert "ann" not in front.restarts and "ann" in front.restart_after_call


async def test_busy_asks_before_cutting_them_off(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from huxley_front import admin

    add(db, "Ann", person_id="ann")
    monkeypatch.setattr(admin, "_busy", lambda cfg, person: "a stream is playing")
    status, _, html = await _apply(
        page, front, "ann", await _plan(page, front, "ann", "lan", "true")
    )
    assert status == 200 and "a stream is playing" in html
    assert "Applied and rendered" in html and "Restart anyway" in html
    assert front.restarts == {}
    reply = await page.post(
        "/p/ann/restart", data=_hidden(html), headers=_origin(front), allow_redirects=False
    )
    assert reply.headers["Location"] == "/p/ann?done=restart"
    assert "ann" in front.restarts
    # Without "anyway", the Restart button asks again.
    front.restarts.clear()
    html = await (await page.post("/p/ann/restart", headers=_origin(front))).text()
    assert "Restart anyway" in html and front.restarts == {}


async def test_someone_elsewhere_gets_a_draft_and_nothing_restarts(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
) -> None:
    add(db, "Ann", person_id="ann", status="elsewhere")
    refused = await _plan(page, front, "ann", "daily", "3")
    assert "an allowance holds only app calls" in refused
    shown = await _plan(page, front, "ann", "keep_logs", "0")
    assert "Save the draft" in shown
    status, where, _ = await _apply(page, front, "ann", shown)
    assert where == "/p/ann?done=draft"
    assert "keep_logs: 0" in settings_path(front.cfg, "ann").read_text()
    assert front.restarts == {}
    reply = await page.post("/p/ann/restart", headers=_origin(front))
    assert reply.status == 400 and "runs on its own server" in await reply.text()
    assert front.restarts == {}
    assert (await page.post("/p/ann/restore", headers=_origin(front))).status == 400


async def test_restore_and_a_new_link(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
) -> None:
    add(db, "Ann", person_id="ann", status="revoked")
    db.touch_person("ann")  # they had joined
    add(db, "Bo", person_id="bo", status="revoked")  # never joined
    html = await (await page.post("/p/ann/restore", headers=_origin(front))).text()
    assert "/join/" in html and "Invite ready" in html
    assert db.person("ann").status == "active"  # type: ignore[union-attr]
    assert "ann" in front.restarts  # enabled and started
    await page.post("/p/bo/restore", headers=_origin(front))
    assert db.person("bo").status == "invited"  # type: ignore[union-attr]
    assert "bo" not in front.restarts
    html = await (await page.post("/p/bo/link", headers=_origin(front))).text()
    assert "/join/" in html
    reply = await page.post("/p/ann/restore", headers=_origin(front))
    assert reply.status == 400  # not revoked any more


async def test_firmware_offers_only_a_build_the_pi_has_after_a_confirm(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from huxley_front import admin

    add(db, "Ann", person_id="ann")
    status = {
        "walkie": {"connected": True, "version": "aaa", "rollback": {"from_version": "bad"}},
        "files": [{"name": "bbb.bin"}, {"name": "bad.bin"}, {"name": "bbb.elf"}],
    }
    calls: list[tuple[str, list[tuple[str, str]]]] = []

    def fake_call(
        cfg: object, person: object, route: str, params: list[tuple[str, str]], **kw: object
    ) -> object:
        calls.append((route, params))
        return {"sent": True} if params[0][0] == "version" else {"withdrawn": {"version": "bbb"}}

    monkeypatch.setattr(admin, "firmware_status", lambda cfg, person: status)
    monkeypatch.setattr(admin, "call", fake_call)

    async def post(data: dict[str, str]) -> tuple[int, str, str]:
        reply = await page.post(
            "/p/ann/firmware", data=data, headers=_origin(front), allow_redirects=False
        )
        return reply.status, reply.headers.get("Location", ""), await reply.text()

    assert (await post({"offer": "zzz"}))[0] == 400  # not on the Pi
    code, _, html = await post({"offer": "bad"})
    assert code == 400 and "rolled back from bad" in html
    code, _, html = await post({"offer": "bbb"})
    assert code == 200 and "It runs aaa, and is connected now." in html
    assert calls == []  # asked first
    code, where, _ = await post(_hidden(html))
    assert where == "/p/ann?done=offered"
    assert calls == [("firmware-offer", [("version", "bbb")])]  # never forced
    code, where, _ = await post({"withdraw": "1"})
    assert where == "/p/ann?done=withdrawn"


async def test_the_wifi_list_is_the_only_console_line(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from huxley_front import admin

    add(db, "Ann", person_id="ann")
    lines: list[str] = []

    def fake_console(cfg: object, person: object, line: str) -> str:
        lines.append(line)
        return "1. <Home> (saved)"

    monkeypatch.setattr(admin, "console", fake_console)
    html = await (
        await page.post("/p/ann/wifi", data={"line": "server wss://x"}, headers=_origin(front))
    ).text()
    assert lines == ["wifi list"]
    assert "&lt;Home&gt;" in html and "<Home>" not in html


async def test_what_happened_is_a_fixed_text(
    page: TestClient,  # type: ignore[type-arg]
    db: Database,
) -> None:
    add(db, "Ann", person_id="ann")
    html = await (await page.get("/p/ann?done=restarting")).text()
    assert "their Huxley is restarting" in html
    html = await (await page.get("/p/ann?done=<script>")).text()
    assert "<script>" not in html


async def test_another_sites_fetch_gets_no_person_page(
    page: TestClient,  # type: ignore[type-arg]
    db: Database,
) -> None:
    add(db, "Ann", person_id="ann")
    img = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"}
    assert (await page.get("/p/ann", headers=img)).status == 403
    click = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}
    assert (await page.get("/p/ann", headers=click)).status == 200


async def test_the_lists_rename_is_a_set_and_asks_when_theyre_busy(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from huxley_front import admin

    add(db, "Ann", person_id="ann")
    monkeypatch.setattr(admin, "_busy", lambda cfg, person: "pressed or spoke 4 s ago")
    reply = await page.post("/p/ann/name", data={"name": "Ann Lee"}, headers=_origin(front))
    html = await reply.text()
    assert "pressed or spoke 4 s ago" in html and "Restart anyway" in html
    assert db.person("ann").name == "Ann Lee"  # type: ignore[union-attr]
    assert [(c.by, c.key) for c in db.changes("ann")] == [("page", "name")]
    assert front.restarts == {}
