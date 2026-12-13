"""The local WhatsApp service, faked: the same HTTP and WebSocket contract,
with every failure a test can switch on."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from typing import Any

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer

TOKEN = "test-token"
MARTA = "+573001234567"
PABLO = "+573000000078"
STRANGER = "+573000000099"


class FakeService:
    def __init__(self) -> None:
        self.paired = True
        self.connected = True
        self.fail: dict[str, int] = {}  # "POST /messages" -> status
        self.fail_body: dict[str, Any] = {}
        self.not_on_whatsapp: set[str] = set()
        self.rows: list[dict[str, Any]] = []
        self.notes: dict[str, bytes] = {}
        self.sent: list[dict[str, str]] = []
        self.asked: list[dict[str, str]] = []  # queries of GET /messages
        self.streams: list[web.WebSocketResponse] = []
        self.opened = 0
        self._server: TestServer | None = None
        self._port = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    async def start(self) -> None:
        app = web.Application(middlewares=[self._gate])
        app.router.add_get("/health", self._health)
        app.router.add_post("/messages", self._send)
        app.router.add_get("/messages", self._list)
        app.router.add_get("/messages/{id}/audio", self._audio)
        app.router.add_get("/events", self._events)
        # The same port after a stop: the skill must find it again.
        self._server = TestServer(app, host="127.0.0.1", port=self._port)
        await self._server.start_server()
        assert self._server.port is not None
        self._port = self._server.port

    async def stop(self) -> None:
        for ws in self.streams:
            await ws.close()
        self.streams = []
        if self._server is not None:
            await self._server.close()
            self._server = None

    # --- what a test makes happen ---

    def row(
        self,
        phone: str,
        text: str = "",
        *,
        id: str | None = None,
        kind: str = "text",
        ago: timedelta = timedelta(0),
        **extra: Any,
    ) -> dict[str, Any]:
        sent_at = (datetime.now(UTC) - ago).isoformat().replace("+00:00", "Z")
        return {
            "id": id or f"ID{len(self.rows)}",
            "phone": phone,
            "name": "what WhatsApp calls them",
            "kind": kind,
            "text": text,
            "seconds": None,
            "sent_at": sent_at,
            "from_me": False,
            "read": False,
            **extra,
        }

    def store(self, phone: str, text: str = "", **kw: Any) -> dict[str, Any]:
        row = self.row(phone, text, **kw)
        self.rows.append(row)
        return row

    async def arrive(self, phone: str, text: str = "", **kw: Any) -> dict[str, Any]:
        row = self.store(phone, text, **kw)
        await self.event({"type": "message", "message": row})
        return row

    async def event(self, event: dict[str, Any]) -> None:
        for ws in list(self.streams):
            with contextlib.suppress(ConnectionError):  # a client that just left
                await ws.send_json(event)

    # --- the contract ---

    @web.middleware
    async def _gate(self, request: web.Request, handler: Any) -> web.StreamResponse:
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return web.json_response({"error": "unauthorized"}, status=401)
        route = f"{request.method} /{request.path.split('/')[1]}"
        if request.path.endswith("/audio"):
            route += "/audio"
        status = self.fail.get(route)
        if status is not None:
            return web.json_response(self.fail_body.get(route, {}), status=status)
        response: web.StreamResponse = await handler(request)
        return response

    async def _health(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "paired": self.paired,
                "connected": self.connected,
                "me": None,
                "version": "fake",
                "calls": False,
            }
        )

    async def _send(self, request: web.Request) -> web.Response:
        body = await request.json()
        if not (self.paired and self.connected):
            return web.json_response({"error": "not_connected"}, status=503)
        if body["to"] in self.not_on_whatsapp:
            return web.json_response({"error": "not_on_whatsapp"}, status=404)
        self.sent.append(body)
        return web.json_response({"id": "OUT1", "sent_at": "2026-12-13T15:00:00Z"})

    async def _list(self, request: web.Request) -> web.Response:
        self.asked.append(dict(request.query))
        since = datetime.now(UTC) - timedelta(hours=int(request.query["hours"]))
        phone = request.query.get("phone")
        rows = [
            r
            for r in self.rows
            if (phone is None or r["phone"] == phone)
            and datetime.fromisoformat(r["sent_at"]) >= since
        ]
        rows.sort(key=lambda r: r["sent_at"], reverse=True)
        return web.json_response({"messages": rows[: int(request.query["limit"])]})

    async def _audio(self, request: web.Request) -> web.Response:
        note = self.notes.get(request.match_info["id"])
        if note is None:
            return web.json_response({"error": "not_found"}, status=404)
        return web.Response(body=note, content_type="audio/ogg")

    async def _events(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.streams.append(ws)
        self.opened += 1
        async for msg in ws:
            if msg.type is WSMsgType.ERROR:
                break
        if ws in self.streams:
            self.streams.remove(ws)
        return ws


async def until(condition: Any, what: str = "", timeout_s: float = 5.0) -> None:
    """Waits for something the skill does in the background."""
    try:
        async with asyncio.timeout(timeout_s):
            while not condition():  # noqa: ASYNC110
                await asyncio.sleep(0.005)
    except TimeoutError:
        raise AssertionError(f"never happened: {what or condition}") from None
