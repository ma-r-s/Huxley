"""Client events keep reaching skills after a persona reload or swap.

Found by the T1.65 critic, 2026-12-09: the AudioServer outlives every app,
but an app's shutdown switched its one dispatch gate off for good and
unregistered subscriptions by skill name alone. After any reload (a skill
toggled or reconfigured from the PWA) or swap, every `client_event` (the
walkie's battery, the phone's reports) was dropped without a log line
until the process restarted. Now each app owns its subscriptions and its
gate.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, ClassVar

import pytest

from huxley.config import Settings
from huxley.runtime import Runtime
from huxley_sdk import SkillContext, ToolDefinition, ToolResult

if TYPE_CHECKING:
    from pathlib import Path


def _persona_yaml(name: str) -> str:
    return f"""\
version: 1
name: {name}
voice: coral
language_code: es
transcription_language: es
timezone: America/Bogota
system_prompt: |
  Test persona.
constraints: []
skills:
  listener: {{}}
"""


class _Listener:
    """Subscribes to `test.ping`; records which instance got each event."""

    name = "listener"
    data_schema_version = 1
    instances: ClassVar[list[_Listener]] = []

    def __init__(self) -> None:
        self.got: list[dict[str, Any]] = []
        type(self).instances.append(self)

    @property
    def tools(self) -> list[ToolDefinition]:
        return []

    async def setup(self, ctx: SkillContext) -> None:
        ctx.subscribe_client_event("test.ping", self._on_ping)

    async def _on_ping(self, data: dict[str, Any]) -> None:
        self.got.append(data)

    async def handle(self, tool_name: str, args: dict[str, Any]) -> ToolResult:
        return ToolResult(output="{}")

    async def teardown(self) -> None:
        return None


@pytest.fixture
def runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Runtime:
    for name in ("p", "q"):
        d = tmp_path / "personas" / name
        d.mkdir(parents=True)
        (d / "persona.yaml").write_text(_persona_yaml(name), encoding="utf-8")
        (d / "data").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("huxley.app.discover_skills", lambda _enabled: {"listener": _Listener})
    _Listener.instances = []
    return Runtime(Settings(openai_api_key="test-key"))


async def _shutdown(runtime: Runtime) -> None:
    await _settle(runtime)
    if runtime.current_app is not None:
        await runtime.current_app.shutdown()


async def _settle(runtime: Runtime) -> None:
    task = runtime._teardown_task
    if task is not None:
        await asyncio.wait_for(task, timeout=10)


async def test_events_reach_the_reloaded_skill(runtime: Runtime) -> None:
    try:
        async with asyncio.timeout(30):
            await runtime._switch_to_persona("p", auto_connect=False)
            await runtime.audio_server._dispatch_client_event("test.ping", {"n": 1})
            await runtime._reload_current_persona()
            await _settle(runtime)
            await runtime.audio_server._dispatch_client_event("test.ping", {"n": 2})
    finally:
        await _shutdown(runtime)

    first, second = _Listener.instances[0], _Listener.instances[-1]
    assert first is not second
    assert first.got == [{"n": 1}]
    assert second.got == [{"n": 2}]


async def test_events_reach_the_new_personas_skill_of_the_same_name(runtime: Runtime) -> None:
    try:
        async with asyncio.timeout(30):
            await runtime._switch_to_persona("p", auto_connect=False)
            await runtime._switch_to_persona("q", auto_connect=False)
            await _settle(runtime)  # the old app's teardown runs after the new start
            await runtime.audio_server._dispatch_client_event("test.ping", {"n": 3})
    finally:
        await _shutdown(runtime)

    assert _Listener.instances[0].got == []
    assert _Listener.instances[-1].got == [{"n": 3}]
