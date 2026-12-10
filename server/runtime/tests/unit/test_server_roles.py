"""The production role on the voice socket (docs/protocol.md
"Authentication and roles"; remote-operation.md decision 4, W2).

Production mode = a device token is configured. Then:

- an upgrade relayed by a proxy (the Cloudflare tunnel arrives from
  loopback with its headers) or from anywhere but loopback and Tailscale
  needs the token: 401 without it;
- the token makes the connection the `device`: the firmware's messages
  only, `?persona=` ignored;
- loopback and Tailscale without the token keep everything (`local`), but
  never evict the connected device unless they ask with `?evict=1`;
- `/health` and `/admin` refuse anything relayed, token or not.

Without a token nothing changes (`dev`); the rest of the suite runs that way.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
import structlog
from pydantic import SecretStr
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from huxley.server import server as server_mod
from huxley.server.server import ROLE_DEVICE, ROLE_LOCAL, AudioServer, _Access
from tests.unit.http_probe import free_port, http_get, until, wait_for_http

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

TOKEN = "roles-test-token-0123456789abcdefghij"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ADMIN_SECRET = "admin-roles-test-secret-0123456789ab"
ADMIN = {"X-Huxley-Admin": ADMIN_SECRET}
TUNNEL = {"Cf-Connecting-Ip": "203.0.113.9", "Cf-Ray": "8c1f-BOG"}


class Callbacks:
    def __init__(self) -> None:
        self.wake_word = AsyncMock()
        self.ptt_start = AsyncMock()
        self.ptt_stop = AsyncMock()
        self.audio_frame = AsyncMock()
        self.reset = AsyncMock()
        self.language = AsyncMock()
        self.list_sessions = AsyncMock()
        self.restart = AsyncMock()
        self.install = AsyncMock()
        self.persona = AsyncMock()


@contextlib.asynccontextmanager
async def _serving(
    token: str | None = TOKEN, fwdir: Path | None = None, admin_token: str | None = ADMIN_SECRET
) -> AsyncIterator[tuple[int, AudioServer, Callbacks]]:
    cb = Callbacks()
    port = free_port()
    server = AudioServer(
        host="127.0.0.1",
        port=port,
        on_wake_word=cb.wake_word,
        on_ptt_start=cb.ptt_start,
        on_ptt_stop=cb.ptt_stop,
        on_audio_frame=cb.audio_frame,
        on_reset=cb.reset,
        on_language_select=cb.language,
        on_list_sessions=cb.list_sessions,
        on_restart_server=cb.restart,
        on_install_skill=cb.install,
        on_persona_select=cb.persona,
        get_health=lambda: {"ok": True},
        firmware_dir=fwdir,
        device_token=SecretStr(token) if token is not None else None,
        admin_token=SecretStr(admin_token) if admin_token is not None else None,
    )
    task = asyncio.create_task(server.run())
    try:
        await wait_for_http(port, "/health")
        yield port, server, cb
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _open(
    port: int, path: str = "/", headers: dict[str, str] | None = None
) -> tuple[ClientConnection, dict[str, Any]]:
    ws = await connect(f"ws://127.0.0.1:{port}{path}", additional_headers=headers)
    while True:
        msg: dict[str, Any] = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
        if msg.get("type") == "hello":
            return ws, msg


async def _refused_status(
    port: int, path: str = "/", headers: dict[str, str] | None = None
) -> int:
    with pytest.raises(InvalidStatus) as exc:
        await connect(f"ws://127.0.0.1:{port}{path}", additional_headers=headers)
    return exc.value.response.status_code


async def _pong(ws: ClientConnection, ts: int) -> None:
    """A ping round trip: everything sent before it has been dispatched."""
    await ws.send(json.dumps({"type": "ping", "ts": ts}))
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
        if msg.get("type") == "pong" and msg.get("ts") == ts:
            return


@pytest.fixture
def not_local(monkeypatch: pytest.MonkeyPatch) -> None:
    """Loopback off the local list: the test's requests come from 'the LAN'."""
    monkeypatch.setattr(server_mod, "_HEALTH_NETWORKS", (ipaddress.ip_network("100.64.0.0/10"),))


class TestUpgrade:
    @pytest.mark.parametrize(
        ("headers", "reason"),
        [(TUNNEL, "missing"), ({**TUNNEL, "Authorization": "Bearer nope"}, "bad_token")],
    )
    async def test_external_without_the_token_is_401(
        self, headers: dict[str, str], reason: str
    ) -> None:
        async with _serving() as (port, server, _cb):
            with structlog.testing.capture_logs() as logs:
                status = await _refused_status(port, headers=headers)
            assert not server.has_client
        assert status == 401
        refused = [e for e in logs if e["event"] == "server.auth.refused"]
        assert refused[0]["reason"] == reason
        assert refused[0]["external"] is True
        assert refused[0]["forwarded_for"] == "203.0.113.9"
        assert TOKEN not in repr(logs)

    async def test_other_sources_without_the_token_are_401(self, not_local: None) -> None:
        async with _serving() as (port, _server, _cb):
            with structlog.testing.capture_logs() as logs:
                status = await _refused_status(port, path="/?evict=1")
        assert status == 401
        refused = [e for e in logs if e["event"] == "server.auth.refused"]
        assert (refused[0]["external"], refused[0]["source"]) == (False, "other")

    @pytest.mark.parametrize("headers", [{**TUNNEL, **AUTH}, AUTH])
    async def test_the_token_makes_the_device(
        self, headers: dict[str, str], not_local: None
    ) -> None:
        async with _serving() as (port, server, _cb):
            with structlog.testing.capture_logs() as logs:
                ws, _hello = await _open(port, headers=headers)
                await until(lambda: server._conn is not None)
                assert server._conn is not None and server._conn.role == ROLE_DEVICE
                await ws.close()
        accepted = [e for e in logs if e["event"] == "server.auth.accepted"]
        assert accepted[0]["role"] == "device"
        assert accepted[0]["token"] == "valid"
        assert TOKEN not in repr(logs)

    async def test_local_without_the_token_keeps_everything(self) -> None:
        async with _serving() as (port, server, cb):
            ws, _hello = await _open(port, path="/?persona=basic")
            await ws.send(json.dumps({"type": "list_sessions"}))
            await _pong(ws, 1)
            assert server._conn is not None and server._conn.role == ROLE_LOCAL
            await ws.close()
        cb.list_sessions.assert_awaited_once()
        assert cb.persona.await_args.args[0] == "basic"

    async def test_production_off_changes_nothing(self) -> None:
        """No token: a relayed upgrade is accepted with every message, as before."""
        async with _serving(token=None) as (port, server, cb):
            with structlog.testing.capture_logs() as logs:
                ws, _hello = await _open(port, headers=TUNNEL)
                await ws.send(json.dumps({"type": "list_sessions"}))
                await _pong(ws, 1)
                assert server._conn is not None and server._conn.role == "dev"
                await ws.close()
        cb.list_sessions.assert_awaited_once()
        assert not [e for e in logs if e["event"].startswith("server.auth.")]


class TestDeviceMessages:
    async def test_only_the_firmwares_messages(self) -> None:
        async with _serving() as (port, _server, cb):
            ws, _hello = await _open(port, headers=AUTH)
            with structlog.testing.capture_logs() as logs:
                for msg in (
                    {"type": "list_sessions"},
                    {"type": "list_sessions"},
                    {"type": "get_diag"},
                    {"type": "install_skill", "package": "huxley-skill-evil"},
                    {"type": "restart_server"},
                    {"type": "set_language", "language": "en"},
                    {"type": "reset"},
                    {"type": "set_skill_secret", "skill": "x", "key": "k", "value": "v"},
                ):
                    await ws.send(json.dumps(msg))
                # Allowed: what the firmware sends.
                await ws.send(json.dumps({"type": "ptt_start"}))
                await ws.send(json.dumps({"type": "audio", "data": "AAAA"}))
                await ws.send(json.dumps({"type": "ptt_stop"}))
                await ws.send(json.dumps({"type": "wake_word"}))
                await ws.send(
                    json.dumps({"type": "client_event", "event": "device.health", "data": {}})
                )
                await _pong(ws, 7)
            await ws.close()
        for refused in (cb.list_sessions, cb.install, cb.restart, cb.reset):
            refused.assert_not_awaited()
        # Once by the handshake itself, never by `set_language`.
        assert cb.language.await_args_list == [((None,),)]
        cb.ptt_start.assert_awaited_once()
        cb.ptt_stop.assert_awaited_once()
        cb.wake_word.assert_awaited_once()
        cb.audio_frame.assert_awaited_once()
        refused_lines = [e for e in logs if e["event"] == "server.rx.refused_for_role"]
        assert [e["msg_type"] for e in refused_lines] == [
            "list_sessions",  # once, though sent twice
            "get_diag",
            "install_skill",
            "restart_server",
            "set_language",
            "reset",
            "set_skill_secret",
        ]
        assert all(e["role"] == "device" for e in refused_lines)
        assert "client.device.health" in [e["event"] for e in logs]

    async def test_persona_is_ignored_for_the_device(self) -> None:
        async with _serving() as (port, _server, cb):
            with structlog.testing.capture_logs() as logs:
                ws, _hello = await _open(port, path="/?persona=basic&lang=es", headers=AUTH)
                await ws.close()
        assert cb.persona.await_args.args == (None, "es")
        accepted = [e for e in logs if e["event"] == "server.auth.accepted"]
        assert accepted[0]["ignored_persona"] == "basic"


class TestEviction:
    async def test_a_local_client_cannot_evict_the_device(self) -> None:
        async with _serving() as (port, server, _cb):
            device, hello = await _open(port, headers=AUTH)
            with structlog.testing.capture_logs() as logs:
                assert await _refused_status(port) == 409
            assert server.conn_id == hello["conn_id"]
            await _pong(device, 1)  # still connected, still served
            await device.close()
        assert "server.auth.evict_refused" in [e["event"] for e in logs]

    async def test_a_refused_local_client_leaves_presence_and_a_delivery_alone(self) -> None:
        """T1.44 x roles: an injected turn is being said to the walkie (its
        audio going out, then the ping that proves it arrived) when a local
        client tries to connect and gets 409. The walkie stays the listener
        (no presence change, same epoch) and the delivery is confirmed."""
        async with _serving() as (port, server, _cb):
            presence: list[bool] = []

            async def on_presence(present: bool) -> None:
                presence.append(present)

            server._on_client_presence = on_presence
            device, hello = await _open(port, headers=AUTH)
            await until(lambda: presence == [True])
            epoch = server.listener_epoch
            assert epoch is not None

            async def say_and_confirm() -> bool:
                for _ in range(10):
                    await server.send_audio(b"\x00\x01" * 2400)  # 50 ms each
                    await asyncio.sleep(0.01)
                return await server.client_received_all(epoch, timeout_s=2.0)

            delivery = asyncio.create_task(say_and_confirm())
            refused = await _refused_status(port)
            delivered = await delivery
            frames = 0
            with contextlib.suppress(TimeoutError):
                while frames < 10:
                    msg = json.loads(await asyncio.wait_for(device.recv(), timeout=1))
                    frames += msg.get("type") == "audio"
            assert refused == 409
            assert delivered is True
            assert frames == 10
            assert presence == [True]
            assert server.listener_epoch == epoch
            assert server.conn_id == hello["conn_id"]
            await device.close()

    async def test_evict_without_the_admin_token_is_refused(self) -> None:
        """Without it anything on the shared box or the tailnet could knock
        the walkie off, again and again (it stays off until its next press)."""
        async with _serving() as (port, server, _cb):
            device, hello = await _open(port, headers=AUTH)
            with structlog.testing.capture_logs() as logs:
                plain = await _refused_status(port, path="/?evict=1")
                wrong = await _refused_status(
                    port, path="/?evict=1", headers={"X-Huxley-Admin": "1"}
                )
            assert (plain, wrong) == (409, 409)
            assert server.conn_id == hello["conn_id"]
            await device.close()
        refused = [e for e in logs if e["event"] == "server.auth.evict_refused"]
        assert refused[0]["asked"] is True and refused[0]["admin_token_set"] is True
        assert ADMIN_SECRET not in repr(logs)

    async def test_production_without_an_admin_token_warns_at_startup(self) -> None:
        with structlog.testing.capture_logs() as logs:
            async with _serving(admin_token=None):
                pass
        warned = [e for e in logs if e["event"] == "server.auth.admin_token_unusable"]
        assert warned and warned[0]["problem"] == "missing"

    async def test_nobody_evicts_when_no_admin_token_is_configured(self) -> None:
        async with _serving(admin_token=None) as (port, _server, _cb):
            device, _hello = await _open(port, headers=AUTH)
            status = await _refused_status(port, path="/?evict=1", headers=ADMIN)
            assert status == 409
            await device.close()

    async def test_unless_it_asks_with_evict_and_the_admin_token(self) -> None:
        async with _serving() as (port, server, _cb):
            device, _hello = await _open(port, headers=AUTH)
            local, hello = await _open(port, path="/?evict=1", headers=ADMIN)
            await until(lambda: server.conn_id == hello["conn_id"])
            with contextlib.suppress(ConnectionClosed):
                await asyncio.wait_for(device.recv(), timeout=2)
            assert device.close_code == 1001
            await local.close()

    async def test_a_device_replaces_a_device(self) -> None:
        """The walkie reconnecting before its old socket timed out."""
        async with _serving() as (port, server, _cb):
            old, _ = await _open(port, headers=AUTH)
            new, hello = await _open(port, headers=AUTH)
            await until(lambda: server.conn_id == hello["conn_id"])
            with contextlib.suppress(ConnectionClosed):
                await asyncio.wait_for(old.recv(), timeout=2)
            assert old.close_code == 1001
            await new.close()

    async def test_a_late_arrival_is_still_refused(self) -> None:
        """The device connected while this upgrade's handshake finished."""
        async with _serving() as (port, server, _cb):
            device, _hello = await _open(port, headers=AUTH)

            class _LateWS:
                remote_address = ("127.0.0.1", 5555)
                request = None
                close = AsyncMock()

            late = _LateWS()
            admitted = await server._admit(
                late,  # type: ignore[arg-type]
                _Access(ROLE_LOCAL, "local", "missing"),
                "late0001",
            )
            assert admitted is False
            late.close.assert_awaited_once()
            assert late.close.await_args.args[0] == 1008
            await _pong(device, 2)
            await device.close()


class TestLocalOnlyRoutes:
    async def test_health_and_admin_refuse_relayed_requests_even_with_the_token(
        self, tmp_path: Path
    ) -> None:
        async with _serving(fwdir=tmp_path / "firmware") as (port, _server, _cb):
            health = await http_get(port, "/health", headers={**TUNNEL, **AUTH})
            admin = await http_get(
                port, "/admin/firmware", headers={**TUNNEL, **AUTH, "X-Huxley-Admin": "1"}
            )
            direct = await http_get(port, "/health")
        assert health.status == 404
        assert admin.status == 404
        assert direct.status == 200


class TestCrossSite:
    """A web page on another site, open in a browser on the box or on the
    tailnet, can open a WebSocket to localhost: its Origin gives it away."""

    @pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1.nip.io"])
    async def test_a_foreign_origin_gets_403(self, origin: str) -> None:
        async with _serving() as (port, server, cb):
            with structlog.testing.capture_logs() as logs:
                status = await _refused_status(port, headers={"Origin": origin})
            assert not server.has_client
        assert status == 403
        cb.list_sessions.assert_not_awaited()
        refused = [e for e in logs if e["event"] == "server.auth.refused"]
        assert refused[0]["reason"] == "origin"

    @pytest.mark.parametrize(
        "origin", ["http://localhost:5174", "http://100.75.152.70:5174", "http://orange:5174"]
    )
    async def test_the_local_pwa_still_connects(self, origin: str) -> None:
        async with _serving() as (port, server, _cb):
            ws, _hello = await _open(port, headers={"Origin": origin})
            assert server._conn is not None and server._conn.role == ROLE_LOCAL
            await ws.close()

    async def test_dev_mode_does_not_check_origin(self) -> None:
        async with _serving(token=None) as (port, _server, _cb):
            ws, _hello = await _open(port, headers={"Origin": "https://evil.example"})
            await ws.close()


class TestPlainGet:
    """A plain GET (no `Upgrade: websocket`) can never become a voice socket:
    a quiet 426 before the token check, not an auth warning or a traceback.
    The phone's up-check asks this every 15 minutes (T1.67)."""

    @pytest.mark.parametrize("headers", [{}, TUNNEL, AUTH])
    async def test_is_a_quiet_426_whatever_it_carries(
        self, headers: dict[str, str], caplog: pytest.LogCaptureFixture
    ) -> None:
        async with _serving() as (port, server, _cb):
            with structlog.testing.capture_logs() as logs:
                reply = await http_get(port, "/", headers=headers)
            assert not server.has_client
        assert reply.status == 426
        assert reply.headers.get("upgrade") == "websocket"
        assert not [e for e in logs if e["event"].startswith("server.auth")]
        seen = [e for e in logs if e["event"] == "server.http.not_upgrade"]
        assert seen[0]["path"] == "/"
        assert seen[0]["log_level"] == "info"
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    async def test_an_upgrade_without_the_token_is_still_refused(self) -> None:
        async with _serving() as (port, _server, _cb):
            status = await _refused_status(port, headers=TUNNEL)
        assert status == 401


class TestHeaderEdges:
    @pytest.mark.parametrize(
        "header",
        ["cf-connecting-ip", "cf-ray", "x-forwarded-for", "forwarded", "x-real-ip"],
    )
    async def test_any_proxy_header_in_any_case_even_empty_is_external(self, header: str) -> None:
        async with _serving() as (port, _server, _cb):
            with structlog.testing.capture_logs() as logs:
                status = await _refused_status(port, headers={header: ""})
        assert status == 401
        refused = [e for e in logs if e["event"] == "server.auth.refused"]
        assert refused[0]["external"] is True

    async def test_two_authorization_headers_are_a_bad_token(self) -> None:
        async with _serving() as (port, _server, _cb):
            with structlog.testing.capture_logs() as logs:
                with pytest.raises(InvalidStatus) as exc:
                    await connect(
                        f"ws://127.0.0.1:{port}/",
                        additional_headers=[
                            ("Authorization", f"Bearer {TOKEN}"),
                            ("Authorization", f"Bearer {TOKEN}"),
                            *TUNNEL.items(),
                        ],
                    )
        assert exc.value.response.status_code == 401
        refused = [e for e in logs if e["event"] == "server.auth.refused"]
        assert refused[0]["reason"] == "bad_token"

    async def test_a_non_string_type_from_the_device_is_just_refused(self) -> None:
        async with _serving() as (port, _server, _cb):
            ws, _hello = await _open(port, headers=AUTH)
            with structlog.testing.capture_logs() as logs:
                await ws.send(json.dumps({"type": []}))
                await ws.send(json.dumps({"type": {"x": 1}}))
                await ws.send(json.dumps({"no_type": True}))
                await _pong(ws, 3)  # the connection survived
            await ws.close()
        refused = [e["msg_type"] for e in logs if e["event"] == "server.rx.refused_for_role"]
        assert refused == ["[]", "{'x': 1}", "None"]


class _GatedWS:
    """Fake connection with its own upgrade request, whose close() waits
    for `release` (a backgrounded tab answering the close frame late)."""

    def __init__(self, name: str, path: str = "/", headers: dict[str, str] | None = None) -> None:
        self.remote_address = ("127.0.0.1", hash(name) % 50000 + 1000)
        self.sent: list[dict[str, Any]] = []
        self.closed_with: int | None = None
        self.release = asyncio.Event()
        self._inbound: asyncio.Queue[str | None] = asyncio.Queue()
        values = {k.lower(): [v] for k, v in (headers or {}).items()}

        class _Request:
            def __init__(self) -> None:
                self.path = path
                self.headers = type(
                    "H", (), {"get_all": staticmethod(lambda k: list(values.get(k.lower(), [])))}
                )()

        self.request = _Request()

    async def send(self, msg: str) -> None:
        self.sent.append(json.loads(msg))

    async def close(self, code: int = 1000, reason: str = "") -> None:
        del reason
        self.closed_with = code
        await self.release.wait()
        self._inbound.put_nowait(None)

    def __aiter__(self) -> _GatedWS:
        return self

    async def __anext__(self) -> str:
        item = await self._inbound.get()
        if item is None:
            raise ConnectionClosed(None, None)
        return item


def _bare_server(cb: Callbacks) -> AudioServer:
    return AudioServer(
        host="127.0.0.1",
        port=0,
        on_wake_word=cb.wake_word,
        on_ptt_start=cb.ptt_start,
        on_ptt_stop=cb.ptt_stop,
        on_audio_frame=cb.audio_frame,
        on_reset=cb.reset,
        on_language_select=cb.language,
        device_token=SecretStr(TOKEN),
    )


class TestHandshakeRaces:
    async def test_the_device_arriving_during_an_eviction_is_not_displaced(self) -> None:
        """A local client evicting another local client waits for the old
        socket's close; the walkie connects meanwhile. The local client must
        then be refused, not take over silently."""
        cb = Callbacks()
        server = _bare_server(cb)
        old = _GatedWS("old-local")
        tasks = [asyncio.create_task(server._handle_connection(old))]  # type: ignore[arg-type]
        await until(lambda: server._conn is not None and server._conn.ws is old)
        newer = _GatedWS("new-local")
        newer.release.set()
        tasks.append(asyncio.create_task(server._handle_connection(newer)))  # type: ignore[arg-type]
        await until(lambda: old.closed_with == 1001)  # its close is pending now
        device = _GatedWS("walkie", headers=AUTH)
        device.release.set()
        tasks.append(asyncio.create_task(server._handle_connection(device)))  # type: ignore[arg-type]
        await until(lambda: server._conn is not None and server._conn.ws is device)
        old.release.set()
        await until(lambda: newer.closed_with == 1008)
        assert server._conn is not None and server._conn.ws is device
        assert server._conn.role == ROLE_DEVICE
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def test_query_params_come_from_the_connections_own_request(self) -> None:
        """The parked fields are shared by every handshake; a connection
        reads its own URL."""
        cb = Callbacks()
        server = _bare_server(cb)
        server._pending_language = "fr"  # another handshake's, parked
        server._pending_audio = "pcm"
        ws = _GatedWS("walkie", path="/?lang=es&persona=basic", headers=AUTH)
        task = asyncio.create_task(server._handle_connection(ws))  # type: ignore[arg-type]
        await until(lambda: cb.language.await_count == 1)
        assert cb.language.await_args.args == ("es",)
        assert server._conn is not None and server._conn.requested_persona is None  # pinned
        assert server._pending_language is None
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
