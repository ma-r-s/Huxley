"""A call through the front to a fake person's Huxley, over real sockets."""

from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import aiohttp
import pytest
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from huxley_front.db import local_day
from huxley_front.proxy import Call
from huxley_front.state import STATE
from huxley_front.web import build_app
from tests.conftest import ORIGIN, FakeHuxley, add, sign_in

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

Client = TestClient  # type: ignore[type-arg]


@pytest.fixture
async def client(cfg: FrontConfig, db: Database) -> AsyncIterator[Any]:
    app = build_app(cfg, db=db, read_spend=False)
    async with TestClient(TestServer(app)) as c:
        yield c


@pytest.fixture
async def alex(db: Database) -> AsyncIterator[tuple[Person, FakeHuxley, str]]:
    person = add(db)
    fake = FakeHuxley(person.port, person.connect_secret)
    await fake.start()
    yield person, fake, sign_in(db, person)
    await fake.stop()


def _headers(session: str | None) -> dict[str, str]:
    headers = {"Origin": ORIGIN}
    if session:
        headers["Cookie"] = f"hx_session={session}"
    return headers


async def _open(
    client: Any, session: str | None, query: str = ""
) -> aiohttp.ClientWebSocketResponse:
    ws: aiohttp.ClientWebSocketResponse = await client.ws_connect(
        f"/ws{query}", headers=_headers(session)
    )
    return ws


async def _next(ws: aiohttp.ClientWebSocketResponse, wait_s: float = 5) -> dict[str, Any]:
    msg = await ws.receive(timeout=wait_s)
    assert msg.type == WSMsgType.TEXT, msg
    loaded: dict[str, Any] = json.loads(msg.data)
    return loaded


async def _until(
    ws: aiohttp.ClientWebSocketResponse, kind: str, wait_s: float = 5
) -> dict[str, Any]:
    while True:
        msg = await _next(ws, wait_s)
        if msg.get("type") == kind or msg.get("state") == kind:
            return msg


async def _closed(ws: aiohttp.ClientWebSocketResponse, wait_s: float = 5) -> int | None:
    while True:
        msg = await ws.receive(timeout=wait_s)
        if msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.CLOSING):
            return ws.close_code


async def _eventually(check: Any, wait_s: float = 3) -> None:
    deadline = asyncio.get_running_loop().time() + wait_s
    while not check():
        assert asyncio.get_running_loop().time() < deadline, "timed out"
        await asyncio.sleep(0.02)


async def test_a_call_forwards_only_what_a_person_needs(client: Any, alex: Any) -> None:
    person, fake, session = alex
    ws = await _open(client, session, "?persona=librarian&lang=en&audio=opus&evict=1")
    assert (await _until(ws, "hello"))["protocol"] == 2
    await ws.send_json({"type": "ptt_start"})
    await ws.send_json({"type": "install_skill", "package": "huxley-skill-evil"})
    await ws.send_json({"type": "set_skill_secret", "skill": "x", "key": "k", "value": "v"})
    await ws.send_bytes(b"\x00\x01")
    await ws.send_str("not json")
    await ws.send_json({"type": "ptt_stop"})
    await ws.send_json({"type": "list_sessions"})
    await _eventually(lambda: len(fake.received) >= 3)
    kinds = [json.loads(m)["type"] for m in fake.received]
    assert kinds == ["ptt_start", "ptt_stop", "list_sessions"]
    # Their persona (the default here), not the one the device asked for.
    assert fake.queries == [{"persona": "chief", "lang": "en"}]
    await ws.close()


async def test_their_persona_whatever_the_device_asks(
    client: Any, alex: Any, cfg: FrontConfig
) -> None:
    person, fake, session = alex
    path = cfg.people_root / person.id / "person.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("persona: librarian\n")
    for asked in ("?persona=buddy", ""):
        ws = await _open(client, session, asked)
        await _until(ws, "hello")
        await ws.close()
    assert fake.queries == [{"persona": "librarian"}, {"persona": "librarian"}]


async def test_unknown_persona_and_bad_lang_are_not_passed_on(client: Any, alex: Any) -> None:
    _, fake, session = alex
    ws = await _open(client, session, "?persona=abuelos&lang=%27%3Bdrop")
    await _until(ws, "hello")
    assert fake.queries == [{"persona": "chief"}]
    await ws.close()


async def test_nobody_signed_in_gets_4401(client: Any) -> None:
    ws = await _open(client, None)
    msg = await _next(ws)
    assert (msg["type"], msg["state"]) == ("front", "no_session")
    assert await _closed(ws) == 4401


async def test_another_site_cannot_open_the_socket(client: Any, alex: Any) -> None:
    _, _, session = alex
    with pytest.raises(aiohttp.WSServerHandshakeError) as exc:
        await client.ws_connect(
            "/ws", headers={"Origin": "https://evil.test", "Cookie": f"hx_session={session}"}
        )
    assert exc.value.status == 403


async def test_over_the_daily_allowance_at_connect(client: Any, alex: Any, db: Database) -> None:
    person, fake, session = alex
    with db.tx() as c:
        db.add_spend(c, person.id, local_day(person.timezone, datetime.now(UTC)), usd=1.0)
    ws = await _open(client, session)
    msg = await _until(ws, "over_quota")
    assert "today" in msg["message"]
    assert msg["allowance"]["today_usd"] == 1.0
    assert await _closed(ws) == 4402
    assert fake.sockets == []


async def test_the_press_after_the_cap_is_refused(client: Any, alex: Any, db: Database) -> None:
    person, fake, session = alex
    ws = await _open(client, session)
    await _until(ws, "hello")
    with db.tx() as c:
        db.add_spend(c, person.id, "2020-01-01", usd=5.0)
    await ws.send_json({"type": "ptt_start"})
    msg = await _until(ws, "over_quota")
    assert "all the time on this invite" in msg["message"]
    assert await _closed(ws) == 4402
    assert fake.received == []


async def test_the_monthly_cap_for_everyone(
    client: Any, alex: Any, db: Database, cfg: FrontConfig
) -> None:
    other = add(db, "Sam")
    month = datetime.now(UTC).strftime("%Y-%m")
    with db.tx() as c:
        db.add_spend(c, other.id, f"{month}-01", usd=cfg.monthly_all_usd)
    _, _, session = alex
    ws = await _open(client, session)
    msg = await _until(ws, "over_quota")
    assert "this month" in msg["message"]
    assert await _closed(ws) == 4402


async def test_revoking_ends_an_open_call(client: Any, alex: Any, db: Database) -> None:
    person, _, session = alex
    ws = await _open(client, session)
    await _until(ws, "hello")
    db.revoke(person.id)
    msg = await _until(ws, "no_session", wait_s=3)
    assert msg["type"] == "front"
    assert await _closed(ws) == 4401


async def test_spend_during_a_call_updates_the_allowance(
    client: Any, alex: Any, db: Database
) -> None:
    person, _, session = alex
    ws = await _open(client, session)
    first = await _until(ws, "allowance")
    assert first["allowance"]["today_usd"] == 0
    with db.tx() as c:
        db.add_spend(c, person.id, local_day(person.timezone, datetime.now(UTC)), usd=0.5)
    msg = await _until(ws, "allowance", wait_s=3)
    assert msg["allowance"]["today_usd"] == 0.5
    await ws.close()


async def test_speech_seconds_are_counted(client: Any, alex: Any, db: Database) -> None:
    person, fake, session = alex
    ws = await _open(client, session)
    await _until(ws, "hello")
    second = base64.b64encode(b"\x00" * 48_000).decode()
    # Everything the model hears is transcribed: a press or an open session.
    await ws.send_json({"type": "audio", "data": second})
    await ws.send_json({"type": "ptt_start"})
    for _ in range(3):
        await ws.send_json({"type": "audio", "data": second})
    await ws.send_json({"type": "ptt_stop"})
    await _eventually(lambda: len(fake.received) >= 6)
    [row] = [r for r in db.spend_rows() if r.person_id == person.id]
    assert round(row.audio_seconds, 3) == 4.0
    assert round(row.usd, 6) == round(4 / 60 * 0.006, 6)
    await ws.close()


async def test_waking_until_their_huxley_is_up(client: Any, db: Database) -> None:
    person = add(db, "Late Riser")
    session = sign_in(db, person)
    fake = FakeHuxley(person.port, person.connect_secret)
    ws = await _open(client, session)
    msg = await _next(ws)
    assert (msg["type"], msg["state"]) == ("front", "waking")
    await asyncio.sleep(2.5)
    await fake.start()
    try:
        hello = await _until(ws, "hello", wait_s=5)
        assert hello["type"] == "hello"
        await ws.send_json({"type": "ptt_start"})
        await _eventually(lambda: fake.received == ['{"type": "ptt_start"}'])
    finally:
        await ws.close()
        await fake.stop()


async def test_what_they_send_while_waking_is_kept(client: Any, db: Database) -> None:
    person = add(db, "Early Bird")
    session = sign_in(db, person)
    fake = FakeHuxley(person.port, person.connect_secret)
    ws = await _open(client, session)
    await _until(ws, "waking")
    await ws.send_json({"type": "list_sessions"})
    await fake.start()
    try:
        await _until(ws, "hello")
        await _eventually(lambda: fake.received == ['{"type": "list_sessions"}'])
    finally:
        await ws.close()
        await fake.stop()


async def test_their_huxley_never_comes_up(client: Any, db: Database, cfg: FrontConfig) -> None:
    person = add(db, "Never")
    session = sign_in(db, person)
    ws = await _open(client, session)
    msg = await _until(ws, "error", wait_s=cfg.wake_timeout_seconds + 3)
    assert msg["type"] == "front"
    assert await _closed(ws) == 4500


async def test_a_wrong_secret_is_an_error_not_a_wait(client: Any, db: Database) -> None:
    person = add(db, "Mismatch")
    session = sign_in(db, person)
    fake = FakeHuxley(person.port, "some-other-secret")
    await fake.start()
    try:
        ws = await _open(client, session)
        await _until(ws, "error", wait_s=3)
        assert await _closed(ws) == 4500
    finally:
        await fake.stop()


async def test_their_huxley_closing_is_passed_on(client: Any, alex: Any) -> None:
    _, fake, session = alex
    ws = await _open(client, session)
    await _until(ws, "hello")
    await fake.sockets[0].close(code=1001, message=b"Replaced by new client")
    assert await _closed(ws) == 1001


async def test_their_huxley_dying_tells_the_app_to_reconnect(client: Any, alex: Any) -> None:
    _, fake, session = alex
    ws = await _open(client, session)
    await _until(ws, "hello")
    fake.kill()
    assert await _closed(ws) == 1012


async def test_only_the_apps_own_events_are_passed_on(client: Any, alex: Any) -> None:
    _, fake, session = alex
    ws = await _open(client, session)
    await _until(ws, "hello")
    for event in ("system.battery", "device.hello", "ui.reload_skills", "mic_acquired"):
        await ws.send_json({"type": "client_event", "event": event, "data": {"pct": 5}})
    await ws.send_json({"type": "client_event", "event": "front.wake_lock", "data": {}})
    # A watch's Crown level: "louder" steps from it.
    await ws.send_json({"type": "client_event", "event": "system.volume", "data": {"level": 40}})
    # The watch's answer to `location.wanted` (rides, T1.71).
    await ws.send_json({"type": "client_event", "event": "location", "data": {"id": "a"}})
    await ws.send_json({"type": "client_event", "event": "location.x", "data": {}})
    await _eventually(lambda: len(fake.received) >= 4)
    await asyncio.sleep(0.2)
    events = [json.loads(m)["event"] for m in fake.received]
    assert events == ["mic_acquired", "front.wake_lock", "system.volume", "location"]
    await ws.close()


async def test_their_huxleys_ping_is_answered_by_the_app(client: Any, alex: Any) -> None:
    """T1.72: their Huxley counts a turn as heard when its ping is answered,
    so the app's pong answers it, not the front's."""
    _, fake, session = alex
    ws = await _open(client, session)  # answers pings, as every app does
    await _until(ws, "hello")
    reading = asyncio.create_task(ws.receive(timeout=5))  # aiohttp answers while it reads
    await fake.sockets[0].ping(b"turn-1")
    await _eventually(lambda: fake.pongs == [b"turn-1"])
    reading.cancel()
    await ws.close()


async def test_an_app_that_stopped_answering_leaves_the_ping_unanswered(
    client: Any, alex: Any
) -> None:
    """A watch whose network died: the ping reaches nobody who answers, and
    their Huxley is not told the turn was heard."""
    _, fake, session = alex
    ws: aiohttp.ClientWebSocketResponse = await client.ws_connect(
        "/ws", headers=_headers(session), autoping=False
    )
    await _until(ws, "hello")
    await fake.sockets[0].ping(b"turn-1")
    msg = await ws.receive(timeout=5)
    assert (msg.type, msg.data) == (WSMsgType.PING, b"turn-1")  # it got there...
    await asyncio.sleep(0.5)
    assert fake.pongs == []  # ...and nobody answered for the app
    await ws.pong(b"other")  # a pong for no ping of theirs isn't passed on
    await ws.pong(b"turn-1")  # late, but the app's own
    await _eventually(lambda: fake.pongs == [b"turn-1"])
    await ws.close()


async def test_the_apps_own_pings_are_answered_by_the_front(client: Any, alex: Any) -> None:
    _, fake, session = alex
    ws: aiohttp.ClientWebSocketResponse = await client.ws_connect(
        "/ws", headers=_headers(session), autoping=False
    )
    await _until(ws, "hello")
    await ws.ping(b"app")
    msg = await ws.receive(timeout=5)
    assert (msg.type, msg.data) == (WSMsgType.PONG, b"app")
    assert fake.pongs == []
    await ws.close()


async def test_a_flood_is_throttled(client: Any, alex: Any) -> None:
    _, fake, session = alex
    ws = await _open(client, session)
    await _until(ws, "hello")
    for _ in range(200):
        await ws.send_json({"type": "client_event", "event": "ptt_press", "data": {}})
    for _ in range(5):
        await ws.send_json({"type": "reset"})
    await ws.send_json({"type": "ptt_start"})
    await _eventually(lambda: any('"ptt_start"' in m for m in fake.received))
    kinds = [json.loads(m)["type"] for m in fake.received]
    assert 30 <= kinds.count("client_event") <= 35
    assert kinds.count("reset") == 2
    await ws.close()


async def test_a_message_too_big_closes_the_socket(client: Any, alex: Any) -> None:
    _, fake, session = alex
    ws = await _open(client, session)
    await _until(ws, "hello")
    await ws.send_str(json.dumps({"type": "ping", "pad": "x" * 200_000}))
    assert await _closed(ws) == 1009
    assert fake.received == []


async def test_a_reply_nobody_pressed_for_still_hits_the_cap(
    client: Any, alex: Any, db: Database
) -> None:
    # A reminder firing as they open the app: spend with no press.
    person, _, session = alex
    ws = await _open(client, session)
    await _until(ws, "hello")
    with db.tx() as c:
        db.add_spend(c, person.id, local_day(person.timezone, datetime.now(UTC)), usd=1.2)
    msg = await _until(ws, "over_quota", wait_s=3)
    assert "today" in msg["message"]
    assert await _closed(ws) == 4402


async def test_waking_lasts_until_the_hello(client: Any, db: Database) -> None:
    person = add(db, "Slow Loader")
    session = sign_in(db, person)
    fake = FakeHuxley(person.port, person.connect_secret, hello_delay=4.5)
    await fake.start()
    try:
        ws = await _open(client, session)
        seen = []
        while True:
            msg = await _next(ws, wait_s=6)
            seen.append(msg.get("state") or msg["type"])
            if msg["type"] == "hello":
                break
        assert seen.count("waking") >= 2
        await ws.close()
    finally:
        await fake.stop()


async def test_a_call_waits_for_a_restart(client: Any, alex: Any) -> None:
    # The timezone changed: their Huxley restarts; the old one must not answer.
    person, fake, session = alex
    loop = asyncio.get_running_loop()
    done_at: list[float] = []

    async def restart() -> int:
        await asyncio.sleep(2.5)
        done_at.append(loop.time())
        return 0

    client.server.app[STATE].restarts[person.id] = asyncio.create_task(restart())
    ws = await _open(client, session)
    first = await _next(ws)
    assert first["state"] == "waking"
    await _until(ws, "hello", wait_s=6)
    assert done_at and fake.connected_at[0] >= done_at[0]
    await ws.close()


async def test_a_call_stops_counting_even_when_closing_it_fails(
    client: Any, alex: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    person, fake, session = alex
    front = client.app[STATE]
    ws = await _open(client, session)
    await _until(ws, "hello")
    assert front.open_calls == {person.id: 1}
    front.restart_after_call.add(person.id)  # the owner renamed them mid-call

    def locked(self: Call) -> None:
        raise sqlite3.OperationalError("database is locked")

    # Saving the call's speech seconds fails as it closes: the call must
    # still stop counting, or the owner's renames of them wait forever.
    monkeypatch.setattr(Call, "flush_audio", locked)
    await ws.close()
    await _eventually(lambda: person.id not in front.open_calls)
    assert person.id in front.restarts
    await _eventually(lambda: all(s.closed for s in fake.sockets))  # theirs closed too
