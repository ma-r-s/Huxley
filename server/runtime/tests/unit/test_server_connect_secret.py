"""`HUXLEY_CONNECT_SECRET`: a server only one trusted process may reach
(docs/protocol.md "Connect secret"; docs/multi-user.md).

Set, every request (the voice socket, `/health`, any path) needs the
secret in `X-Huxley-Connect-Secret`, or it gets 401 and is logged without
the value. Unset, nothing changes (the rest of the suite runs that way).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr
from structlog.testing import capture_logs
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from huxley.server.server import CONNECT_SECRET_HEADER, AudioServer
from tests.unit.http_probe import free_port, http_get, wait_for_http

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

SECRET = "connect-secret-test-0123456789abcdef"
GOOD = {CONNECT_SECRET_HEADER: SECRET}


@contextlib.asynccontextmanager
async def _serving(secret: str | None) -> AsyncIterator[int]:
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
        connect_secret=SecretStr(secret) if secret is not None else None,
    )
    task = asyncio.create_task(server.run())
    try:
        headers = GOOD if secret else None
        for _ in range(100):
            with contextlib.suppress(OSError):
                reply = await http_get(port, "/health", headers=headers)
                if reply.status in (200, 401):
                    break
            await asyncio.sleep(0.05)
        yield port
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _hello(port: int, headers: dict[str, str] | None) -> dict[str, Any]:
    async with connect(f"ws://127.0.0.1:{port}/", additional_headers=headers) as ws:
        while True:
            msg: dict[str, Any] = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            if msg.get("type") == "hello":
                return msg


async def _refused(port: int, headers: dict[str, str] | None) -> int:
    with pytest.raises(InvalidStatus) as exc:
        await connect(f"ws://127.0.0.1:{port}/", additional_headers=headers)
    return exc.value.response.status_code


@pytest.mark.asyncio
async def test_socket_needs_the_secret() -> None:
    async with _serving(SECRET) as port:
        assert await _refused(port, None) == 401
        assert (
            await _refused(port, {CONNECT_SECRET_HEADER: "wrong-secret-0123456789abcdef"}) == 401
        )
        hello = await _hello(port, GOOD)
        assert hello["type"] == "hello"


@pytest.mark.asyncio
async def test_health_needs_the_secret_too() -> None:
    async with _serving(SECRET) as port:
        assert (await http_get(port, "/health")).status == 401
        reply = await http_get(port, "/health", headers=GOOD)
        assert reply.status == 200
        assert json.loads(reply.body)["ok"] is True


@pytest.mark.asyncio
async def test_refusal_is_logged_without_the_value() -> None:
    async with _serving(SECRET) as port:
        with capture_logs() as logs:
            await _refused(port, {CONNECT_SECRET_HEADER: "a-wrong-value-that-must-not-be-logged"})
        refused = [e for e in logs if e["event"] == "server.auth.refused"]
        assert refused, logs
        assert refused[0]["reason"] == "connect_secret"
        assert refused[0]["presented"] is True
        assert "a-wrong-value" not in repr(logs)


@pytest.mark.asyncio
async def test_unset_changes_nothing() -> None:
    async with _serving(None) as port:
        await wait_for_http(port, "/health")
        hello = await _hello(port, None)
        assert hello["type"] == "hello"
