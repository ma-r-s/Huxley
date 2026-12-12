"""Invite links, the app's API and the app itself, over real HTTP."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
import yaml
from aiohttp.test_utils import TestClient, TestServer

from huxley_front.web import build_app
from tests.conftest import ORIGIN, add, sign_in

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database

GOOD = {"Origin": ORIGIN}


@pytest.fixture
async def client(cfg: FrontConfig, db: Database) -> AsyncIterator[TestClient]:  # type: ignore[type-arg]
    app = build_app(cfg, db=db, read_spend=False)
    async with TestClient(TestServer(app)) as c:
        yield c


def _cookie(session: str) -> dict[str, str]:
    return {"Cookie": f"hx_session={session}"}


async def test_nobody_signed_in(client: TestClient) -> None:  # type: ignore[type-arg]
    reply = await client.get("/api/me")
    assert reply.status == 401
    assert reply.headers["Cache-Control"] == "no-store"


async def test_a_link_preview_spends_nothing(client: TestClient, db: Database) -> None:  # type: ignore[type-arg]
    person = add(db)
    token = db.create_invite(person.id, days=14, max_uses=1)
    page = await client.get(f"/join/{token}")
    assert page.status == 200
    text = await page.text()
    assert "<form method=post" in text and "Alex Kim" in text
    # A tap, not a script: mail scanners that run scripts can't spend it.
    # The page's script only fills in the timezone and greys the button.
    for submits in ("submit()", "requestSubmit", "fetch(", "XMLHttpRequest", "location"):
        assert submits not in text
    assert db.invite_uses(token) == 0


async def test_joining_signs_in(client: TestClient, db: Database) -> None:  # type: ignore[type-arg]
    person = add(db)
    token = db.create_invite(person.id, days=14, max_uses=3)
    reply = await client.post(f"/join/{token}", headers=GOOD, allow_redirects=False)
    assert reply.status == 303
    assert reply.headers["Location"] == "/"
    cookie = reply.headers["Set-Cookie"]
    assert "hx_session=" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert db.invite_uses(token) == 1
    session = reply.cookies["hx_session"].value
    me = await client.get("/api/me", headers=_cookie(session))
    assert me.status == 200
    body = await me.json()
    assert body["person"] == {"id": person.id, "name": "Alex Kim"}
    assert body["persona"] == body["default_persona"] == "chief"
    assert [p["name"] for p in body["personas"]] == ["chief", "librarian", "buddy"]
    assert body["timezone"] == "America/Los_Angeles"
    assert set(body["allowance"]) == {"today_usd", "daily_usd", "total_usd", "total_limit_usd"}
    assert body["privacy_url"] == "/privacy"


async def test_join_from_another_site_is_refused(client: TestClient, db: Database) -> None:  # type: ignore[type-arg]
    token = db.create_invite(add(db).id, days=14, max_uses=3)
    reply = await client.post(
        f"/join/{token}", headers={"Origin": "https://evil.test"}, allow_redirects=False
    )
    assert reply.status == 403
    assert db.invite_uses(token) == 0


async def test_a_browser_hiding_its_origin_still_joins(client: TestClient, db: Database) -> None:  # type: ignore[type-arg]
    token = db.create_invite(add(db).id, days=14, max_uses=3)
    hidden = {"Origin": "null", "Sec-Fetch-Site": "same-origin"}
    reply = await client.post(f"/join/{token}", headers=hidden, allow_redirects=False)
    assert reply.status == 303
    cross = {"Origin": "null", "Sec-Fetch-Site": "cross-site"}
    reply = await client.post(f"/join/{token}", headers=cross, allow_redirects=False)
    assert reply.status == 403
    assert (await client.post(f"/join/{token}", allow_redirects=False)).status == 403


async def test_bad_links(client: TestClient, db: Database) -> None:  # type: ignore[type-arg]
    assert (await client.get("/join/not-a-token")).status == 410
    person = add(db)
    token = db.create_invite(person.id, days=14, max_uses=1)
    assert (await client.post(f"/join/{token}", headers=GOOD, allow_redirects=False)).status == 303
    # Another phone (no sign-in cookie): the one use is gone.
    client.session.cookie_jar.clear()
    again = await client.post(f"/join/{token}", headers=GOOD, allow_redirects=False)
    assert again.status == 410
    assert "already been used" in await again.text()


async def test_their_persona_from_the_app(
    client: TestClient,  # type: ignore[type-arg]
    db: Database,
    cfg: FrontConfig,
) -> None:
    person = add(db)
    session = sign_in(db, person)
    headers = {**GOOD, **_cookie(session)}
    no_origin = await client.post(
        "/api/me/persona", json={"persona": "librarian"}, headers=_cookie(session)
    )
    assert no_origin.status == 403
    for bad in ({"persona": "abuelos"}, {"persona": 3}, {}):
        assert (await client.post("/api/me/persona", json=bad, headers=headers)).status == 400
    same = await client.post("/api/me/persona", json={"persona": "chief"}, headers=headers)
    assert await same.json() == {"persona": "chief", "changed": False}
    ok = await client.post("/api/me/persona", json={"persona": "librarian"}, headers=headers)
    assert ok.status == 200
    assert await ok.json() == {"persona": "librarian", "changed": True}
    written = yaml.safe_load((cfg.people_root / person.id / "person.yaml").read_text())
    assert written == {"persona": "librarian"}
    me = await (await client.get("/api/me", headers=_cookie(session))).json()
    assert me["persona"] == me["default_persona"] == "librarian"
    last = db.changes(person.id, 1)[0]
    assert (last.by, last.key, last.new) == ("them", "persona", '"librarian"')


async def test_a_persona_only_among_theirs_protected_or_not(
    client: TestClient,  # type: ignore[type-arg]
    db: Database,
    cfg: FrontConfig,
) -> None:
    person = add(db)
    session = sign_in(db, person)
    headers = {**GOOD, **_cookie(session)}
    path = cfg.people_root / person.id / "person.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("personas: [chief, buddy]\n")
    me = await (await client.get("/api/me", headers=_cookie(session))).json()
    assert [p["name"] for p in me["personas"]] == ["chief", "buddy"]
    refused = await client.post("/api/me/persona", json={"persona": "librarian"}, headers=headers)
    assert refused.status == 400
    # Theirs to choose even when protected: no restart, nothing of Mario's changes.
    path.write_text("protected: true\n")
    ok = await client.post("/api/me/persona", json={"persona": "buddy"}, headers=headers)
    assert ok.status == 200
    assert yaml.safe_load(path.read_text()) == {"protected": True, "persona": "buddy"}


async def test_revoked_is_signed_out(client: TestClient, db: Database) -> None:  # type: ignore[type-arg]
    person = add(db)
    session = sign_in(db, person)
    db.revoke(person.id)
    assert (await client.get("/api/me", headers=_cookie(session))).status == 401


async def test_timezone_once_from_the_phone(
    client: TestClient,  # type: ignore[type-arg]
    db: Database,
    cfg: FrontConfig,
) -> None:
    person = add(db, timezone=None)
    session = sign_in(db, person)
    headers = {**GOOD, **_cookie(session)}
    bad = await client.post("/api/me/timezone", json={"timezone": "Mars/Base"}, headers=headers)
    assert bad.status == 400
    no_origin = await client.post(
        "/api/me/timezone", json={"timezone": "Europe/Madrid"}, headers=_cookie(session)
    )
    assert no_origin.status == 403
    ok = await client.post("/api/me/timezone", json={"timezone": "Europe/Madrid"}, headers=headers)
    assert ok.status == 200
    stored = db.person(person.id)
    assert stored is not None and stored.timezone == "Europe/Madrid"
    rendered = yaml.safe_load(
        (cfg.people_root / person.id / "personas" / "chief" / "persona.yaml").read_text()
    )
    assert rendered["timezone"] == "Europe/Madrid"
    # Once: another timezone later would be a fresh "today" for the cap.
    again = await client.post(
        "/api/me/timezone", json={"timezone": "Pacific/Kiritimati"}, headers=headers
    )
    assert again.status == 200
    assert (await again.json())["timezone"] == "Europe/Madrid"
    stored = db.person(person.id)
    assert stored is not None and stored.timezone == "Europe/Madrid"


async def test_feedback(client: TestClient, db: Database) -> None:  # type: ignore[type-arg]
    person = add(db)
    headers = {**GOOD, **_cookie(sign_in(db, person))}
    reply = await client.post(
        "/api/feedback",
        json={"note": "It cut me off", "persona": "chief", "turn_id": "t-42"},
        headers=headers,
    )
    assert reply.status == 200
    [note] = db.feedback()
    assert (note["person_id"], note["note"], note["turn_id"]) == (
        person.id,
        "It cut me off",
        "t-42",
    )
    empty = await client.post("/api/feedback", json={"note": " "}, headers=headers)
    assert empty.status == 400


async def test_the_app_is_served(client: TestClient) -> None:  # type: ignore[type-arg]
    index = await client.get("/")
    page = await index.text()
    assert index.status == 200 and "<title>app</title>" in page
    assert '<meta name="huxley-front" content="1">' in page
    assert index.headers["X-Frame-Options"] == "DENY"
    assert index.headers["Referrer-Policy"] == "same-origin"
    route = await client.get("/some/app/route")
    assert route.status == 200 and "<title>app</title>" in await route.text()
    asset = await client.get("/assets/app.js")
    assert asset.status == 200 and "immutable" in asset.headers["Cache-Control"]
    assert (await client.get("/assets/missing.js")).status == 404
    assert (await client.get("/../front.db")).status in (403, 404)
    assert (await client.get("/privacy")).status == 200
    assert await (await client.get("/api/health")).json() == {"ok": True}


async def test_plain_http_at_the_edge_goes_to_https(
    db: Database,
    cfg: FrontConfig,
) -> None:
    secure = replace(cfg, public_origin="https://try.example")
    app = build_app(secure, db=db, read_spend=False)
    async with TestClient(TestServer(app)) as c:
        plain = await c.get(
            "/join/abc?x=1", headers={"X-Forwarded-Proto": "http"}, allow_redirects=False
        )
        assert plain.status == 308
        assert plain.headers["Location"] == "https://try.example/join/abc?x=1"
        tls = await c.get("/api/health", headers={"X-Forwarded-Proto": "https"})
        assert tls.status == 200
        assert tls.headers["Strict-Transport-Security"] == "max-age=31536000"
