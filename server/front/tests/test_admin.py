"""The owner's People page: who gets an answer, and what it does."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from aiohttp.test_utils import TestClient, TestServer
from structlog.testing import capture_logs

from huxley_front import admin
from huxley_front.admin import build_admin_app
from huxley_front.people import Units, invite
from huxley_front.state import FrontState
from huxley_front.web import build_app
from tests.conftest import add, free_port

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database

HOST = "127.0.0.1"


@pytest.fixture
def admin_cfg(cfg: FrontConfig) -> FrontConfig:
    return replace(cfg, admin_bind=HOST, admin_port=free_port(), admin_peers=(HOST,))


@pytest.fixture
async def front(admin_cfg: FrontConfig, db: Database) -> AsyncIterator[FrontState]:
    state = FrontState(cfg=admin_cfg, db=db, units=Units(admin_cfg))
    yield state
    await state.close()


@pytest.fixture
async def page(front: FrontState) -> AsyncIterator[TestClient]:  # type: ignore[type-arg]
    server = TestServer(build_admin_app(front), host=HOST, port=front.cfg.admin_port)
    async with TestClient(server) as c:
        yield c


def _origin(front: FrontState) -> dict[str, str]:
    return {"Origin": f"http://{HOST}:{front.cfg.admin_port}"}


# -- who gets an answer -----------------------------------------------------


async def test_only_the_owners_devices(admin_cfg: FrontConfig, db: Database) -> None:
    # The box itself (and every container on it) is not the owner.
    cfg = replace(admin_cfg, admin_peers=("100.64.0.9",))
    state = FrontState(cfg=cfg, db=db, units=Units(cfg))
    server = TestServer(build_admin_app(state), host=HOST, port=cfg.admin_port)
    async with TestClient(server) as c:
        assert (await c.get("/")).status == 403
        assert (await c.get("/icon.png")).status == 403
    await state.close()


async def test_only_its_own_host(page: TestClient) -> None:  # type: ignore[type-arg]
    rebound = await page.get("/", headers={"Host": "attacker.example"})
    assert rebound.status == 403
    assert (await page.get("/")).status == 200


async def test_a_form_from_anywhere_else_is_refused(
    page: TestClient, front: FrontState, db: Database
) -> None:  # type: ignore[type-arg]
    for headers in ({}, {"Origin": "https://evil.example"}, {"Origin": "null"}):
        reply = await page.post("/invite", data={"name": "X"}, headers=headers)
        assert reply.status == 403
    assert db.people() == []


async def test_the_page_runs_no_script(page: TestClient, front: FrontState, db: Database) -> None:  # type: ignore[type-arg]
    add(db, "Owen <b>", person_id="owen")
    reply = await page.get("/")
    text = await reply.text()
    assert "<script" not in text
    assert "script-src" not in reply.headers["Content-Security-Policy"]  # default-src 'none'
    assert "default-src 'none'" in reply.headers["Content-Security-Policy"]
    assert "Owen &lt;b&gt;" in text and "Owen <b>" not in text
    assert reply.headers["Cache-Control"] == "no-store"


# -- what it does -----------------------------------------------------------


async def test_everyone_and_the_month(page: TestClient, front: FrontState, db: Database) -> None:  # type: ignore[type-arg]
    add(db, "Mario", person_id="mario")
    invite(front.cfg, db, name="Owen")
    text = await (await page.get("/")).text()
    assert "Mario" in text and "Owen" in text
    assert "invited, not joined yet" in text
    assert "This month, everyone" in text
    assert "Make an invite" in text


async def test_an_invite_from_the_phone(page: TestClient, front: FrontState, db: Database) -> None:  # type: ignore[type-arg]
    reply = await page.post(
        "/invite", data={"name": "Owen", "daily": "0.5", "total": "3"}, headers=_origin(front)
    )
    assert reply.status == 200
    text = await reply.text()
    link = re.search(r"/join/([A-Za-z0-9_-]+)", text)
    assert link is not None
    person = db.person("owen")
    assert person is not None
    assert (person.status, person.daily_usd, person.total_usd) == ("invited", 0.5, 3.0)
    assert db.check_invite(link.group(1))[1] == "ok"
    assert "sms:&amp;body=" in text and "https://wa.me/?text=" in text


@pytest.mark.parametrize("amount", ["-1", "abc", "nan", "inf", "1e9"])
async def test_allowances_stay_under_the_monthly_cap(
    page: TestClient, front: FrontState, db: Database, amount: str
) -> None:  # type: ignore[type-arg]
    reply = await page.post(
        "/invite", data={"name": "Owen", "daily": amount, "total": "1"}, headers=_origin(front)
    )
    assert reply.status == 400
    person = add(db, "Sam", person_id="sam")
    reply = await page.post(
        f"/p/{person.id}/limits", data={"daily": amount, "total": "1"}, headers=_origin(front)
    )
    assert reply.status == 400
    assert db.person("sam") == person


async def test_limits(page: TestClient, front: FrontState, db: Database) -> None:  # type: ignore[type-arg]
    person = add(db, "Sam", person_id="sam")
    reply = await page.post(
        f"/p/{person.id}/limits",
        data={"daily": "$2", "total": "7.5"},
        headers=_origin(front),
        allow_redirects=False,
    )
    assert reply.status == 303
    after = db.person("sam")
    assert after is not None and (after.daily_usd, after.total_usd) == (2.0, 7.5)
    # The same history `huxley-users set` writes (T1.66 plan v3).
    changes = [(c.by, c.key, c.old, c.new) for c in db.changes("sam")]
    assert changes == [
        ("page", "total", json.dumps(person.total_usd), "7.5"),
        ("page", "daily", json.dumps(person.daily_usd), "2.0"),
    ]


async def test_renaming_waits_for_their_call_to_end(
    page: TestClient, front: FrontState, db: Database
) -> None:  # type: ignore[type-arg]
    person = add(db, "Owen", person_id="owen")
    front.call_started(person.id)
    reply = await page.post(
        f"/p/{person.id}/name",
        data={"name": "Owen Lee"},
        headers=_origin(front),
        allow_redirects=False,
    )
    assert reply.status == 303
    after = db.person("owen")
    assert after is not None and after.name == "Owen Lee"
    assert [(c.by, c.key, c.new) for c in db.changes("owen")] == [("page", "name", '"Owen Lee"')]
    assert person.id not in front.restarts  # not mid-call
    assert person.id in front.restart_after_call
    assert front.call_ended(person.id) is True
    assert person.id in front.restarts
    await front.restarts[person.id]


async def test_renaming_when_idle_restarts_now(
    page: TestClient, front: FrontState, db: Database
) -> None:  # type: ignore[type-arg]
    person = add(db, "Owen", person_id="owen")
    await page.post(f"/p/{person.id}/name", data={"name": "O"}, headers=_origin(front))
    assert person.id in front.restarts
    # The same name again: nothing restarts (systemd's start limit).
    front.restarts.clear()
    await page.post(f"/p/{person.id}/name", data={"name": "O"}, headers=_origin(front))
    assert front.restarts == {}


async def test_revoke_asks_first(page: TestClient, front: FrontState, db: Database) -> None:  # type: ignore[type-arg]
    person = add(db, "Owen", person_id="owen")
    sure = await page.get(f"/p/{person.id}/revoke")
    assert "Revoke Owen?" in await sure.text()
    assert db.person("owen").status == "active"  # type: ignore[union-attr]
    reply = await page.post(
        f"/p/{person.id}/revoke", headers=_origin(front), allow_redirects=False
    )
    assert reply.status == 303
    assert db.person("owen").status == "revoked"  # type: ignore[union-attr]
    assert (await page.get("/p/nobody/revoke")).status == 404


async def test_home_screen_icon(page: TestClient) -> None:  # type: ignore[type-arg]
    icon = await page.get("/icon.png")
    assert icon.status == 200 and (await icon.read())[:8] == b"\x89PNG\r\n\x1a\n"
    manifest = await (await page.get("/manifest.json")).json()
    assert manifest["short_name"] == "People"


async def test_a_revoke_cancels_a_rename_waiting_on_their_call(
    page: TestClient,  # type: ignore[type-arg]
    front: FrontState,
    db: Database,
) -> None:
    person = add(db, "Owen", person_id="owen")
    front.call_started(person.id)
    await page.post(f"/p/{person.id}/name", data={"name": "Owen Lee"}, headers=_origin(front))
    assert person.id in front.restart_after_call
    await page.post(f"/p/{person.id}/revoke", headers=_origin(front))
    assert front.call_ended(person.id) is False
    assert front.restarts == {}  # their disabled Huxley stays stopped


async def test_a_revoke_from_the_cli_stops_it_too(front: FrontState, db: Database) -> None:
    person = add(db, "Owen", person_id="owen")
    front.call_started(person.id)
    assert front.restart_soon(person.id) is False
    db.revoke(person.id)  # another process: only the database knows
    assert front.call_ended(person.id) is False
    assert front.restarts == {}


async def test_a_failed_bind_never_takes_the_public_side_down(
    cfg: FrontConfig, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 192.0.2.1 is TEST-NET-1: not this machine's, so the bind fails, like a
    # tailnet address before tailscaled is up after a power cut.
    monkeypatch.setattr(admin, "RETRY_BIND_SECONDS", 0.05)
    broken = replace(cfg, admin_bind="192.0.2.1", admin_peers=(HOST,))
    app = build_app(broken, db=db, read_spend=False)
    with capture_logs() as logs:
        async with TestClient(TestServer(app)) as c:
            await asyncio.sleep(0.4)
            assert (await c.get("/api/health")).status == 200
    failed = [e for e in logs if e["event"] == "front.admin.bind_failed"]
    assert len(failed) >= 2  # still trying
    assert not [e for e in logs if e["event"] == "front.task.failed"]
