from __future__ import annotations

import asyncio
import dataclasses
import json
from typing import TYPE_CHECKING, Any

import pytest

from huxley_sdk import InjectOutcome, SkillContext, ToolResult
from huxley_sdk.testing import make_test_context
from huxley_skill_rides.fake import FakeRides
from huxley_skill_rides.skill import RidesSkill, _Clocks

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

HERE = {"lat": "10.000100", "lng": "-70.000200"}  # synthetic, nowhere in particular


class QuickRides(RidesSkill):
    """The skill with its polling cut to milliseconds (the trip itself runs on
    the fake clock)."""

    _POLL_S = dict.fromkeys(("requesting", "searching", "matched", "arrived", "on_trip"), 0.005)
    _LOCATE_S = 0.5


class Clock:
    """Wall and monotonic time that move only when a test says so."""

    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Turns:
    """`inject_turn_and_wait`: says the turn (DELIVERED) unless told to let
    the next ones go unheard."""

    def __init__(self) -> None:
        self.said: list[str] = []
        self.unheard = 0  # this many turns end EXPIRED
        self.open = asyncio.Event()  # cleared: turns wait (someone is mid-turn)
        self.open.set()
        self.waiting = 0

    async def __call__(self, prompt: str, /, **kw: Any) -> InjectOutcome:
        self.waiting += 1
        try:
            await self.open.wait()  # cancelled while waiting: withdrawn, never said
        finally:
            self.waiting -= 1
        if self.unheard:
            self.unheard -= 1
            return InjectOutcome.EXPIRED
        self.said.append(prompt)
        return InjectOutcome.DELIVERED


class Watch:
    """The watch app: answers `location.wanted` as told."""

    def __init__(self) -> None:
        self.answer: dict[str, str] | None = dict(HERE, accuracy_m="12", age_ms="900")
        self.asked: list[str] = []
        self.handlers: dict[str, Callable[[dict[str, Any]], Awaitable[None]]] = {}

    def subscribe(self, key: str, handler: Callable[[dict[str, Any]], Awaitable[None]], /) -> None:
        self.handlers[key] = handler

    async def emit(self, event: str, data: dict[str, Any] | None = None) -> None:
        assert event == "location.wanted"
        ask_id = str((data or {})["id"])
        self.asked.append(ask_id)
        if self.answer is not None:
            reply = {"id": ask_id, **self.answer}
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(self.handlers["location"](reply))
            )

    async def send(self, key: str, data: dict[str, Any]) -> None:
        await self.handlers[key](data)


class Storage:
    """Outlives a skill, as the database does."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get_setting(self, key: str, default: str | None = None) -> str | None:
        return self.values.get(key, default)

    async def set_setting(self, key: str, value: str) -> None:
        self.values[key] = value

    async def list_settings(self, prefix: str = "") -> list[tuple[str, str]]:
        return []

    async def delete_setting(self, key: str) -> None:
        self.values.pop(key, None)


class Rider:
    """One person's Huxley with the rides skill on a fake Uber; `boot` again
    is a restart."""

    def __init__(self) -> None:
        self.clock = Clock()
        self.uber = FakeRides(clock=self.clock)
        self.storage = Storage()
        self.turns = Turns()
        self.watch = Watch()
        self.config: dict[str, Any] = {}
        self.language = "en"
        self.skill: RidesSkill | None = None
        self.ctx: SkillContext | None = None
        self.logs: list[tuple[str, dict[str, Any]]] = []
        self.last: ToolResult | None = None

    async def boot(self, *, locates: bool = True) -> RidesSkill:
        if self.skill is not None:
            await self.skill.teardown()
        ctx = make_test_context(config=self.config, storage=self.storage, language=self.language)
        for level in ("ainfo", "adebug", "awarning", "aerror", "aexception"):
            getattr(ctx.logger, level).side_effect = self._log
        self.ctx = dataclasses.replace(
            ctx,
            inject_turn_and_wait=self.turns,
            subscribe_client_event=self.watch.subscribe,
            emit_server_event=self.watch.emit,
        )
        self.skill = QuickRides(provider=self.uber, clocks=_Clocks(self.clock, self.clock))
        await self.skill.setup(self.ctx)
        if locates:
            await self.watch.send("device", {"shell": "watch", "location": "1"})
        return self.skill

    async def _log(self, event: str, **fields: Any) -> None:
        self.logs.append((event, fields))

    def events(self, name: str) -> list[dict[str, Any]]:
        return [f for e, f in self.logs if e == name]

    async def call(self, tool: str, **args: Any) -> dict[str, Any]:
        assert self.skill is not None
        result = await self.skill.handle(tool, args)
        self.last = result
        out: dict[str, Any] = json.loads(result.output)
        return out

    async def say(self, tool: str, **args: Any) -> str:
        return str((await self.call(tool, **args))["say"])

    async def quote_and_book(self, destination: str = "the airport") -> ToolResult:
        await self.call("ride_quote", destination=destination)
        self.clock.advance(10)
        out = await self.call("ride_book", answer="yes")
        assert out.get("booked"), out
        assert self.last is not None
        return self.last

    def trip(self) -> dict[str, Any] | None:
        raw = self.storage.values.get("trip")
        return json.loads(raw) if raw else None


async def until(check: Callable[[], Any], what: str, within: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + within
    while not check():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.005)


@pytest.fixture
async def rider() -> AsyncIterator[Rider]:
    home = Rider()
    yield home
    if home.skill is not None:
        await home.skill.teardown()
