from __future__ import annotations

import asyncio
import dataclasses
import json
from typing import TYPE_CHECKING, Any

import pytest
from fake_service import MARTA, PABLO, STRANGER, TOKEN, FakeService, until

from huxley_sdk import BackgroundTaskHandle, InjectOutcome, SkillContext, ToolResult
from huxley_sdk.testing import make_test_context

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path
from huxley_skill_whatsapp.skill import WhatsAppSkill


class QuickSkill(WhatsAppSkill):
    """The skill with its waits cut to milliseconds."""

    _NEWS_EVERY_S = 0.0

    _BACKOFF_S = (0.01, 0.02)
    _AGAIN_S = 0.05


class Turns:
    """`inject_turn_and_wait` as the coordinator does it: a turn waits while
    nobody listens, a same-key newcomer replaces a waiting one, and one being
    said drops the newcomer (docs/skills/README.md "Proactive speech")."""

    def __init__(self) -> None:
        self.listening = asyncio.Event()
        self.listening.set()
        self.said: list[str] = []
        self.asked: list[dict[str, Any]] = []
        self.give_up = 0  # this many turns end DROPPED, unheard
        self.saying = asyncio.Event()  # cleared: a turn being said takes its time
        self.saying.set()
        self._waiting: dict[str, asyncio.Future[None]] = {}
        self._now: str | None = None

    async def __call__(self, prompt: str, /, **kw: Any) -> InjectOutcome:
        self.asked.append(kw)
        key = kw.get("dedup_key")
        if key is not None and key == self._now:
            return InjectOutcome.DROPPED
        replaced = asyncio.get_running_loop().create_future()
        old = self._waiting.get(key)
        if old is not None and not old.done():
            old.set_result(None)
        self._waiting[key] = replaced
        wait = asyncio.create_task(self.listening.wait())
        try:
            await asyncio.wait({wait, replaced}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            wait.cancel()
        if replaced.done():
            return InjectOutcome.DROPPED
        del self._waiting[key]
        if self.give_up:
            self.give_up -= 1
            return InjectOutcome.DROPPED
        self._now = key
        self.said.append(prompt)
        await self.saying.wait()
        self._now = None
        return InjectOutcome.DELIVERED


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


class House:
    """One persona's data, its service and whoever listens; `boot` starts the
    skill on it, and again is a restart."""

    def __init__(self, data_dir: Path) -> None:
        self.dir = data_dir
        self.service = FakeService()
        self.storage = Storage()
        self.turns = Turns()
        self.config: dict[str, Any] = {
            "debounce_seconds": 0.03,
            "default_country_code": "+57",
            "timezone": "America/Bogota",
        }
        self.language = "es"
        self.token: str | None = TOKEN
        self.skill: WhatsAppSkill | None = None
        self.ctx: SkillContext | None = None
        self.logs: list[tuple[str, dict[str, Any]]] = []
        self._handles: list[BackgroundTaskHandle] = []
        self.contacts({"marta ruiz": MARTA, "pablo": PABLO})

    def contacts(self, contacts: dict[str, str]) -> None:
        (self.dir / "contacts.json").write_text(json.dumps(contacts), encoding="utf-8")

    async def boot(self, *, wait: bool = True) -> WhatsAppSkill:
        """Starts the skill; `wait`: until its event stream is open and what
        came before has been looked at."""
        if self.skill is not None:
            await self.skill.teardown()
        ctx = make_test_context(
            config={"url": self.service.url, **self.config},
            persona_data_dir=self.dir,
            storage=self.storage,
            language=self.language,
        )
        if self.token is not None:
            await ctx.secrets.set("token", self.token)
        for level in ("ainfo", "adebug", "awarning", "aerror", "aexception"):
            getattr(ctx.logger, level).side_effect = self._log
        self.ctx = dataclasses.replace(ctx, inject_turn_and_wait=self.turns)
        self.skill = QuickSkill()
        seen = self.count("whatsapp.catch_up")
        await self.skill.setup(self.ctx)
        if wait:
            await until(lambda: self.count("whatsapp.catch_up") > seen, "the catch-up")
        return self.skill

    async def _log(self, event: str, **fields: Any) -> None:
        self.logs.append((event, fields))

    def count(self, event: str) -> int:
        return sum(name == event for name, _ in self.logs)

    def last(self, event: str) -> dict[str, Any]:
        return next(fields for name, fields in reversed(self.logs) if name == event)

    async def raw(self, tool: str, **args: Any) -> ToolResult:
        assert self.skill is not None
        return await self.skill.handle(tool, args)

    async def call(self, tool: str, **args: Any) -> dict[str, Any]:
        out: dict[str, Any] = json.loads((await self.raw(tool, **args)).output)
        return out

    async def quiet(self) -> None:
        """Long enough for anything that was going to be said."""
        await asyncio.sleep(0.15)


@pytest.fixture
async def house(tmp_path: Path) -> AsyncIterator[House]:
    h = House(tmp_path)
    await h.service.start()
    yield h
    if h.skill is not None:
        await h.skill.teardown()
    await h.service.stop()
    # Whatever a test did: no message text and no whole number in the log.
    logged = repr(h.logs)
    assert "SECRET" not in logged
    for phone in (MARTA, PABLO, STRANGER):
        assert phone not in logged and phone[3:] not in logged
