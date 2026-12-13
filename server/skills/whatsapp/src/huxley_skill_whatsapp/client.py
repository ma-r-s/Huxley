"""Client for the local WhatsApp service: HTTP and its event stream.

The service owns the WhatsApp account; this module only speaks its contract
(docs/skills/whatsapp.md, "The service") and turns every way it can fail into
one `ServiceError` with a `kind` the skill has words for.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import aiohttp

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

# On this machine: a service that doesn't take the connection at once is down.
_CONNECT_S = 3.0
_READ_S = 10.0
# The service waits for WhatsApp to take the message, and answers 504 by itself.
_SEND_S = 30.0
_MAX_AUDIO_BYTES = 32 * 1024 * 1024
KINDS = ("text", "voice", "image", "video", "document", "sticker", "other")


class ServiceError(Exception):
    """A request the service didn't do. `kind`:

    - `unconfigured`: no token in the skill's secrets
    - `unauthorized`: it refuses the token
    - `down`: nothing answers at its address
    - `not_connected`: it runs, with no WhatsApp connection
    - `not_on_whatsapp`: that number has no WhatsApp
    - `timeout`: no answer in time; a message may or may not have gone out
    - `missing`: no such message
    - `failed`: anything else
    """

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True, slots=True)
class Health:
    paired: bool
    connected: bool
    calls: bool
    version: str


@dataclass(frozen=True, slots=True)
class Message:
    id: str
    phone: str
    kind: str
    text: str
    seconds: int | None
    sent_at: datetime
    from_me: bool
    read: bool

    @classmethod
    def parse(cls, raw: Any) -> Message | None:
        """None for one with no id, sender or time: it can't be told apart
        from others, named, or placed in time."""
        if not isinstance(raw, dict):
            return None
        try:
            sent_at = datetime.fromisoformat(str(raw["sent_at"]))
            msg_id, phone = str(raw["id"] or ""), str(raw["phone"] or "")
        except (KeyError, ValueError):
            return None
        if not msg_id or not phone:
            return None
        kind = str(raw.get("kind") or "other")
        seconds = raw.get("seconds")
        return cls(
            id=msg_id,
            phone=phone,
            kind=kind if kind in KINDS else "other",
            text=str(raw.get("text") or "").strip(),
            seconds=int(seconds) if isinstance(seconds, int | float) and seconds > 0 else None,
            sent_at=sent_at if sent_at.tzinfo else sent_at.replace(tzinfo=UTC),
            from_me=bool(raw.get("from_me")),
            read=bool(raw.get("read")),
        )


class WhatsAppClient:
    def __init__(self, url: str) -> None:
        self._url = url.rstrip("/")
        self._session: aiohttp.ClientSession | None = None
        self.token: str | None = None

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def health(self) -> Health:
        raw = await self._json("GET", "/health")
        return Health(
            paired=bool(raw.get("paired")),
            connected=bool(raw.get("connected")),
            calls=bool(raw.get("calls")),
            version=str(raw.get("version") or ""),
        )

    async def on_whatsapp(self, phone: str) -> bool:
        raw = await self._json("GET", "/resolve", params={"phone": phone})
        return bool(raw.get("on_whatsapp"))

    async def send(self, phone: str, text: str) -> str:
        """Sends it and returns when it went out (ISO-8601, UTC)."""
        raw = await self._json(
            "POST", "/messages", body={"to": phone, "text": text}, timeout_s=_SEND_S
        )
        return str(raw.get("sent_at") or "")

    async def messages(
        self, *, hours: int, limit: int, phone: str | None = None
    ) -> tuple[list[Message], bool]:
        """The messages, newest first, and whether the page was full: older
        ones inside the window may then be missing."""
        params = {"hours": str(hours), "limit": str(limit)}
        if phone is not None:
            params["phone"] = phone
        raw = (await self._json("GET", "/messages", params=params)).get("messages")
        rows = raw if isinstance(raw, list) else []
        found = [Message.parse(m) for m in rows]
        return [m for m in found if m is not None], len(rows) >= limit

    async def voice_note(self, message_id: str) -> bytes:
        """The note as the service has it (ogg/opus)."""
        path = f"/messages/{quote(message_id, safe='')}/audio"
        async with self._request("GET", path, timeout_s=_SEND_S) as resp:
            data = bytearray()
            async for chunk in resp.content.iter_chunked(65536):
                data += chunk
                if len(data) > _MAX_AUDIO_BYTES:
                    raise ServiceError("failed", "voice note too big")
            return bytes(data)

    @asynccontextmanager
    async def events(self) -> AsyncIterator[AsyncIterator[dict[str, Any]]]:
        """The event stream, open. It ends when the service closes it."""
        async with self._websocket("/events") as ws:
            yield _json_messages(ws)

    # --- plumbing ---

    def _headers(self) -> dict[str, str]:
        token = (self.token or "").strip()  # a hand-written file may hold a newline
        if not token:
            raise ServiceError("unconfigured")
        return {"Authorization": f"Bearer {token}"}

    def _open(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def _json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, str] | None = None,
        timeout_s: float = _READ_S,
    ) -> dict[str, Any]:
        async with self._request(
            method, path, params=params, body=body, timeout_s=timeout_s
        ) as resp:
            text = await resp.text()
        if not text.strip():
            return {}
        try:
            raw = json.loads(text)
        except ValueError:
            raise ServiceError("failed", "not JSON") from None
        return raw if isinstance(raw, dict) else {}

    @asynccontextmanager
    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, str] | None = None,
        timeout_s: float = _READ_S,
    ) -> AsyncIterator[aiohttp.ClientResponse]:
        headers = self._headers()
        timeout = aiohttp.ClientTimeout(total=timeout_s, connect=_CONNECT_S)
        try:
            async with self._open().request(
                method,
                self._url + path,
                params=params,
                json=body,
                headers=headers,
                timeout=timeout,
            ) as resp:
                if resp.status >= 400:
                    raise await _refusal(resp)
                yield resp
        except (aiohttp.ClientConnectorError, aiohttp.ConnectionTimeoutError) as exc:
            raise ServiceError("down", type(exc).__name__) from None
        except TimeoutError:
            raise ServiceError("timeout") from None
        except aiohttp.ClientError as exc:
            # Cut off after the request left: a GET simply failed, a POST
            # may have been done.
            kind = "down" if method == "GET" else "timeout"
            raise ServiceError(kind, type(exc).__name__) from None

    @asynccontextmanager
    async def _websocket(self, path: str) -> AsyncIterator[aiohttp.ClientWebSocketResponse]:
        headers = self._headers()
        try:
            # The whole handshake, headers included: `timeout` on ws_connect
            # covers only reads and the close.
            async with asyncio.timeout(_READ_S):
                ws = await self._open().ws_connect(self._url + path, headers=headers, heartbeat=20)
        except aiohttp.WSServerHandshakeError as exc:
            raise ServiceError(_STATUS_KINDS.get(exc.status, "failed"), str(exc.status)) from None
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise ServiceError("down", type(exc).__name__) from None
        try:
            yield ws
        finally:
            with contextlib.suppress(aiohttp.ClientError, TimeoutError):
                await ws.close()


_STATUS_KINDS = {
    401: "unauthorized",
    403: "unauthorized",
    404: "missing",
    503: "not_connected",
    504: "timeout",
}


async def _refusal(resp: aiohttp.ClientResponse) -> ServiceError:
    """The error behind a 4xx or 5xx. The service names it in `error`."""
    name = ""
    with contextlib.suppress(ValueError, aiohttp.ClientError):
        raw = json.loads(await resp.text())
        name = str(raw.get("error") or "") if isinstance(raw, dict) else ""
    if name in ("not_on_whatsapp", "not_connected"):
        return ServiceError(name, str(resp.status))
    return ServiceError(_STATUS_KINDS.get(resp.status, "failed"), f"{resp.status} {name[:60]}")


async def _json_messages(ws: aiohttp.ClientWebSocketResponse) -> AsyncIterator[dict[str, Any]]:
    async for msg in ws:
        if msg.type is not aiohttp.WSMsgType.TEXT:
            continue
        try:
            raw = json.loads(msg.data)
        except ValueError:
            continue
        if isinstance(raw, dict):
            yield raw
