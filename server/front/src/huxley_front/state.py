"""What every request handler shares: config, database, units, the HTTP client."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import aiohttp
import structlog
from aiohttp import web

from huxley_front import skills
from huxley_front.db import Database

if TYPE_CHECKING:
    from collections.abc import Coroutine
    from pathlib import Path
    from typing import Any

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person
    from huxley_front.people import Units

logger = structlog.get_logger()

COOKIE = "hx_session"
# A person renaming themselves restarts their Huxley: not more often than this.
RENAME_GAP_SECONDS = 30.0
# How long their Huxley has to write a skill change from the app.
SKILL_WRITE_SECONDS = 20.0


def _stamp(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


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
    # When each person last renamed themselves (monotonic seconds).
    renamed_at: dict[str, float] = field(default_factory=dict)
    # The People page: one change at a time per person (plan, apply,
    # render), and at most two person pages built at once (each runs
    # systemctl, docker, /health and a log read in a thread).
    changing: dict[str, asyncio.Lock] = field(default_factory=dict)
    gathering: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    _keeping: set[asyncio.Task[None]] = field(default_factory=set, repr=False)

    def _unit_task(self, person_id: str, what: str, work: Coroutine[Any, Any, int]) -> None:
        task = asyncio.create_task(work)
        self.restarts[person_id] = task

        def done(task: asyncio.Task[int]) -> None:
            # A failed systemctl call is logged by Units (front.unit.failed);
            # this catches the task itself dying.
            if not task.cancelled() and task.exception() is not None:
                logger.error(
                    "front.unit.task_failed",
                    person=person_id,
                    what=what,
                    error=repr(task.exception())[:200],
                )

        task.add_done_callback(done)

    def start_now(self, person_id: str) -> None:
        """They just joined: enable their Huxley and queue its start."""
        self._unit_task(person_id, "enable_start", self.units.aenable_start(person_id))

    def change_lock(self, person_id: str) -> asyncio.Lock:
        return self.changing.setdefault(person_id, asyncio.Lock())

    def restarting(self, person_id: str) -> bool:
        task = self.restarts.get(person_id)
        return task is not None and not task.done()

    def restart_now(self, person_id: str) -> None:
        self._unit_task(person_id, "restart", self.units.arestart(person_id))

    def restart_soon(self, person_id: str) -> bool:
        """Restart their Huxley now, or after their open call ends. True: now."""
        if self.open_calls.get(person_id, 0) > 0:
            self.restart_after_call.add(person_id)
            return False
        self.restart_now(person_id)
        return True

    def keep_skills(self, person: Person, persona: str) -> None:
        """The app is about to change a skill of theirs: once their Huxley
        has written it, keep it through the next render (skills.py)."""
        path = skills.rendered_file(self.cfg, person.id, persona)
        # Before the message goes out: their Huxley may write at once.
        task = asyncio.create_task(self._keep_skills(person, persona, path, _stamp(path)))
        self._keeping.add(task)
        task.add_done_callback(self._keeping.discard)

    async def _keep_skills(self, person: Person, persona: str, path: Path, before: int) -> None:
        log = logger.bind(person=person.id, persona=persona)
        deadline = time.monotonic() + SKILL_WRITE_SECONDS
        while _stamp(path) == before:
            if time.monotonic() > deadline:
                log.warning("front.skills.not_written")
                return
            await asyncio.sleep(0.1)

        def work() -> list[str]:
            db = Database(self.cfg.db_path)
            try:
                # Read again: a rename may have landed since the call began.
                now = db.person(person.id) or person
                return skills.keep(self.cfg, db, now, persona)
            finally:
                db.close()

        try:
            async with self.change_lock(person.id):
                changed = await asyncio.to_thread(work)
        except Exception as exc:  # their Huxley has the change; the next render would drop it
            log.error("front.skills.keep_failed", error=f"{type(exc).__name__}: {exc}"[:200])
            return
        log.info("front.skills.kept", skills=changed)

    def rename_wait(self, person_id: str) -> float:
        """Seconds until they may rename themselves again (0: now)."""
        last = self.renamed_at.get(person_id)
        if last is None:
            return 0.0
        return max(0.0, RENAME_GAP_SECONDS - (time.monotonic() - last))

    def renamed(self, person_id: str) -> None:
        self.renamed_at[person_id] = time.monotonic()

    def call_started(self, person_id: str) -> None:
        self.open_calls[person_id] = self.open_calls.get(person_id, 0) + 1

    def call_ended(self, person_id: str) -> bool:
        """True when this was their last call and a restart was waiting on it."""
        left = self.open_calls.get(person_id, 1) - 1
        if left > 0:
            self.open_calls[person_id] = left
            return False
        self.open_calls.pop(person_id, None)
        if person_id not in self.restart_after_call:
            return False
        self.restart_after_call.discard(person_id)
        # Revoked or wiped meanwhile (from the CLI too): a restart would
        # start a unit that was just disabled.
        person = self.db.person(person_id)
        if person is None or person.status != "active":
            return False
        self.restart_now(person_id)
        return True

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
