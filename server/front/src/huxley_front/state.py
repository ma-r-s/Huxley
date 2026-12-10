"""What every request handler shares: config, database, units, the HTTP client."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import aiohttp
from aiohttp import web

if TYPE_CHECKING:
    from huxley_front.config import FrontConfig
    from huxley_front.db import Database
    from huxley_front.people import Units

COOKIE = "hx_session"


@dataclass
class FrontState:
    cfg: FrontConfig
    db: Database
    units: Units
    _http: aiohttp.ClientSession | None = field(default=None, repr=False)
    # A person's Huxley restarting (a new timezone or name, or starting
    # for the first time after they joined): a call waits for it rather
    # than reaching the old process on its way out.
    restarts: dict[str, asyncio.Task[int]] = field(default_factory=dict)
    # Open calls per person, and the people whose Huxley should restart
    # once their last call ends (the owner renamed them mid-call).
    open_calls: dict[str, int] = field(default_factory=dict)
    restart_after_call: set[str] = field(default_factory=set)

    def restart_soon(self, person_id: str) -> bool:
        """Restart their Huxley now, or after their open call ends. True: now."""
        if self.open_calls.get(person_id, 0) > 0:
            self.restart_after_call.add(person_id)
            return False
        self.restarts[person_id] = asyncio.create_task(self.units.arestart(person_id))
        return True

    def call_started(self, person_id: str) -> None:
        self.open_calls[person_id] = self.open_calls.get(person_id, 0) + 1

    def call_ended(self, person_id: str) -> bool:
        """True when this was their last call and a restart was waiting on it."""
        left = self.open_calls.get(person_id, 1) - 1
        if left > 0:
            self.open_calls[person_id] = left
            return False
        self.open_calls.pop(person_id, None)
        if person_id in self.restart_after_call:
            self.restart_after_call.discard(person_id)
            self.restarts[person_id] = asyncio.create_task(self.units.arestart(person_id))
            return True
        return False

    def http(self) -> aiohttp.ClientSession:
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession()
        return self._http

    async def close(self) -> None:
        if self._http is not None and not self._http.closed:
            await self._http.close()

    @staticmethod
    def session_token(request: web.Request) -> str:
        return request.cookies.get(COOKIE, "")


STATE: web.AppKey[FrontState] = web.AppKey("front", FrontState)


def origin_ok(request: web.Request, cfg: FrontConfig) -> bool:
    """The request comes from the app's own page (CSRF and socket hijacking).

    A browser that hides the origin sends `Origin: null`; then its
    `Sec-Fetch-Site` (which no page can set) must say same-origin.
    """
    origin = request.headers.get("Origin")
    if origin and origin != "null":
        return origin.rstrip("/") in cfg.allowed_origins
    return request.headers.get("Sec-Fetch-Site") == "same-origin"


def origin_seen(request: web.Request) -> str:
    """What to log about a refused origin (never a cookie or a token)."""
    origin = request.headers.get("Origin") or "-"
    site = request.headers.get("Sec-Fetch-Site") or "-"
    return f"{origin[:80]} site={site[:20]}"
