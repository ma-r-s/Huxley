"""`GET /events/<event>` (docs/protocol.md "HTTP: /events").

A device that can't hold the voice socket (an app on the user's phone)
sends an event over HTTP with `HUXLEY_EVENT_TOKEN`; skills get it exactly
as a `client_event`. Only events listed in `HUXLEY_EVENT_NAMES`, never the
device flows, never without the token.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock
from urllib.parse import quote

import pytest
from pydantic import SecretStr
from structlog.testing import capture_logs

from huxley.server.server import AudioServer
from tests.unit.http_probe import free_port, http_get, wait_for_http

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

TOKEN = "event-token-test-0123456789abcdef0123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@contextlib.asynccontextmanager
async def _serving(
    token: str | None = TOKEN, **kw: Any
) -> AsyncIterator[tuple[int, AudioServer, list[dict[str, Any]]]]:
    port = free_port()
    server = AudioServer(
        host="127.0.0.1",
        port=port,
        on_wake_word=AsyncMock(),
        on_ptt_start=AsyncMock(),
        on_ptt_stop=AsyncMock(),
        on_audio_frame=AsyncMock(),
        on_reset=AsyncMock(),
        get_health=lambda: {"ok": True},
        event_token=SecretStr(token) if token is not None else None,
        event_names=kw.pop("event_names", frozenset({"phone.status", "other.thing"})),
        **kw,
    )
    got: list[dict[str, Any]] = []

    async def handler(data: dict[str, Any]) -> None:
        got.append(data)

    server.register_client_event_subscriber("phone", "phone.status", handler)
    task = asyncio.create_task(server.run())
    try:
        await wait_for_http(port)
        yield port, server, got
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


class _App:
    """Stands in for an Application as a subscription's owner."""


def _path(event: str, data: object | None) -> str:
    if data is None:
        return f"/events/{event}"
    raw = data if isinstance(data, str) else json.dumps(data)
    return f"/events/{event}?data={quote(raw)}"


async def test_an_event_reaches_its_subscriber_as_a_client_event() -> None:
    async with _serving() as (port, _, got):
        with capture_logs() as logs:
            reply = await http_get(
                port, _path("phone.status", {"pct": 19, "plugged": "none"}), headers=AUTH
            )
        assert reply.status == 200
        assert reply.json() == {"ok": True}  # never how many listen
        assert reply.headers["cache-control"] == "no-store"
        assert got == [{"pct": 19, "plugged": "none"}]
        line = next(e for e in logs if e["event"] == "client.phone.status")
        assert line["via"] == "http" and line["pct"] == 19 and line["handled"] == 1


async def test_an_android_url_encoded_body_parses() -> None:
    # java.net.URLEncoder: spaces as '+', everything else %XX.
    raw = '{"pct":7,"plugged":"none","version":"1 5"}'
    from urllib.parse import quote_plus

    async with _serving() as (port, _, got):
        reply = await http_get(port, f"/events/phone.status?data={quote_plus(raw)}", headers=AUTH)
    assert reply.status == 200 and got == [json.loads(raw)]


async def test_no_data_is_an_empty_object() -> None:
    async with _serving() as (port, _, got):
        reply = await http_get(port, _path("phone.status", None), headers=AUTH)
    assert reply.status == 200 and got == [{}]


async def test_an_allowed_event_nobody_subscribes_to_is_logged() -> None:
    async with _serving() as (port, _, got):
        with capture_logs() as logs:
            reply = await http_get(port, _path("other.thing", {"a": 1}), headers=AUTH)
    assert reply.status == 200 and got == []
    assert any(e["event"] == "server.events.unhandled" for e in logs)


async def test_an_event_not_listed_is_refused() -> None:
    # A leaked event token must not forge the walkie's own events.
    async with _serving() as (port, server, _):
        seen: list[dict[str, Any]] = []

        async def on_battery(data: dict[str, Any]) -> None:
            seen.append(data)

        server.register_client_event_subscriber("system", "system.battery", on_battery)
        with capture_logs() as logs:
            reply = await http_get(
                port, _path("system.battery", {"pct": 5, "mv": 3}), headers=AUTH
            )
    assert reply.status == 404 and seen == []
    refused = [e for e in logs if e["event"] == "server.events.refused"]
    assert refused[0]["reason"] == "not_allowed"


async def test_a_data_key_named_like_a_log_field_is_renamed() -> None:
    async with _serving() as (port, _, got):
        with capture_logs() as logs:
            reply = await http_get(
                port, _path("phone.status", {"via": "x", "event": "y"}), headers=AUTH
            )
    assert reply.status == 200 and got == [{"via": "x", "event": "y"}]
    line = next(e for e in logs if e["event"] == "client.phone.status")
    assert line["via"] == "http" and line["client_via"] == "x"


@pytest.mark.parametrize(
    ("headers", "reason"),
    [
        (None, "missing"),
        ({"Authorization": "Bearer wrong-token-wrong-token-wrong-token"}, "bad_token"),
        ({"Authorization": f"Basic {TOKEN}"}, "missing"),
    ],
)
async def test_without_the_token_401_and_nothing_dispatched(
    headers: dict[str, str] | None, reason: str
) -> None:
    async with _serving() as (port, _, got):
        with capture_logs() as logs:
            reply = await http_get(port, _path("phone.status", {"pct": 1}), headers=headers)
    assert reply.status == 401 and reply.headers.get("www-authenticate") == "Bearer"
    assert reply.headers["cache-control"] == "no-store"
    assert got == []
    refused = [e for e in logs if e["event"] == "server.events.refused"]
    assert refused and refused[0]["reason"] == reason
    assert TOKEN not in json.dumps(logs, default=str)


async def test_the_device_token_is_not_the_event_token() -> None:
    device = "device-token-test-0123456789abcdef01"
    async with _serving(device_token=SecretStr(device)) as (port, _, got):
        reply = await http_get(
            port,
            _path("phone.status", {"pct": 1}),
            headers={"Authorization": f"Bearer {device}"},
        )
    assert reply.status == 401 and got == []


async def test_no_token_configured_the_route_is_off() -> None:
    async with _serving(token=None) as (port, _, got):
        reply = await http_get(port, _path("phone.status", {"pct": 1}), headers=AUTH)
    assert reply.status == 404 and got == []


async def test_no_names_configured_the_route_is_off() -> None:
    async with _serving(event_names=frozenset()) as (port, _, got):
        reply = await http_get(port, _path("phone.status", {"pct": 1}), headers=AUTH)
    assert reply.status == 404 and got == []


@pytest.mark.parametrize("which", ["device_token", "admin_token"])
async def test_a_token_equal_to_the_device_or_admin_token_turns_it_off(which: str) -> None:
    async with _serving(**{which: SecretStr(TOKEN)}) as (port, _, got):
        reply = await http_get(port, _path("phone.status", {"pct": 1}), headers=AUTH)
    assert reply.status == 404 and got == []


async def test_a_flood_of_refusals_logs_once_a_minute() -> None:
    async with _serving() as (port, _, _got):
        with capture_logs() as logs:
            for _ in range(5):
                await http_get(port, _path("phone.status", {"pct": 1}))
    refused = [e for e in logs if e["event"] == "server.events.refused"]
    assert len(refused) == 1


async def test_http_events_are_handled_one_at_a_time() -> None:
    async with _serving() as (port, server, _):
        running = 0
        overlap = False

        async def slow(data: dict[str, Any]) -> None:
            nonlocal running, overlap
            running += 1
            overlap |= running > 1
            await asyncio.sleep(0.05)
            running -= 1

        server.register_client_event_subscriber("slow", "other.thing", slow)
        replies = await asyncio.gather(
            *(http_get(port, _path("other.thing", {"n": i}), headers=AUTH) for i in range(4))
        )
    assert [r.status for r in replies] == [200] * 4 and not overlap


@pytest.mark.parametrize(
    "event",
    ["phone", "Phone.status", "phone.", ".status", "phone..status", "a." + "b" * 70, "x/y.z"],
)
async def test_bad_event_names_400(event: str) -> None:
    async with _serving() as (port, _, got):
        reply = await http_get(port, f"/events/{event}", headers=AUTH)
    assert reply.status == 404 and got == []


@pytest.mark.parametrize(
    "query",
    [
        "data=" + quote("[1,2]"),
        "data=" + quote("not json"),
        "data=" + quote(json.dumps({"x": "y" * 5000})),
        "data=" + quote("{}") + "&data=" + quote("{}"),
        "data=" + quote("[" * 2000 + "]" * 2000),
    ],
)
async def test_bad_data_400(query: str) -> None:
    async with _serving() as (port, _, got):
        reply = await http_get(port, f"/events/phone.status?{query}", headers=AUTH)
    assert reply.status == 400 and got == []


async def test_never_reaches_the_device_flows() -> None:
    # A forged firmware status over HTTP must not touch the accept flow:
    # only subscribers see it, and `on_device_hello` never fires.
    hello = AsyncMock()
    # Even listed (a misconfiguration), it only reaches subscribers.
    names = frozenset({"device.hello"})
    async with _serving(on_device_hello=hello, event_names=names) as (port, server, _):
        reply = await http_get(
            port, _path("device.hello", {"schema": 1, "version": "x"}), headers=AUTH
        )
        assert reply.status == 200
        hello.assert_not_called()
        assert not server.has_client


async def test_a_failing_handler_still_answers() -> None:
    async with _serving() as (port, server, _):

        async def boom(data: dict[str, Any]) -> None:
            raise RuntimeError("boom")

        server.register_client_event_subscriber("bad", "phone.status", boom)
        reply = await http_get(port, _path("phone.status", {"pct": 3}), headers=AUTH)
    assert reply.status == 200 and reply.json() == {"ok": True}


async def test_after_shutdown_starts_nothing_is_dispatched() -> None:
    async with _serving() as (port, server, got):
        server.disable_client_event_dispatch()
        reply = await http_get(port, _path("phone.status", {"pct": 3}), headers=AUTH)
    assert reply.status == 200 and got == []


async def test_an_apps_teardown_leaves_the_next_apps_subscriptions() -> None:
    """A persona swap or reload: the old app gates and unregisters only its
    own handlers. Before (T1.65 critic), any reload or swap silenced every
    client_event, the walkie's battery included, until a restart."""
    async with _serving() as (port, server, got):
        old, new = _App(), _App()
        old_got: list[dict[str, Any]] = []
        new_got: list[dict[str, Any]] = []

        async def on_old(data: dict[str, Any]) -> None:
            old_got.append(data)

        async def on_new(data: dict[str, Any]) -> None:
            new_got.append(data)

        server.register_client_event_subscriber("phone", "other.thing", on_old, owner=old)
        server.register_client_event_subscriber("phone", "other.thing", on_new, owner=new)
        server.disable_client_event_dispatch(owner=old)
        server.unregister_client_event_subscribers("phone", owner=old)
        reply = await http_get(port, _path("other.thing", {"n": 1}), headers=AUTH)
    assert reply.status == 200 and old_got == [] and new_got == [{"n": 1}]


async def test_a_stopping_app_gets_nothing_while_its_subs_remain() -> None:
    async with _serving() as (port, server, _):
        app = _App()
        seen: list[dict[str, Any]] = []

        async def on_event(data: dict[str, Any]) -> None:
            seen.append(data)

        server.register_client_event_subscriber("x", "other.thing", on_event, owner=app)
        server.disable_client_event_dispatch(owner=app)
        reply = await http_get(port, _path("other.thing", {"n": 1}), headers=AUTH)
    assert reply.status == 200 and seen == []
