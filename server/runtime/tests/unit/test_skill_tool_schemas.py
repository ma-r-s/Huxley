"""Every installed skill's tools pass OpenAI's own checks (T1.75).

One tool OpenAI refuses voids the whole session config: the session then
runs as OpenAI's stock assistant (probe 2026-12-20). The registry now
turns a skill with a refused tool off at setup and the session carries
on without it, but a broken schema should never reach a deploy: this
catches it in the test run instead.

The rules are only the ones OpenAI's errors named in that probe (see
`tool_definition_problems`); what it accepted passes. A skill that can't
list its tools before `setup()` reads its config (the phone skill's
calls, T1.67) is checked only for the tools it lists unconfigured.
"""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Any

import pytest

from huxley.voice.openai_protocol import tool_definition_problems


def _skills_tools() -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {}
    for ep in entry_points(group="huxley.skills"):
        try:
            tools = ep.load()().tools
        except Exception:  # a skill that can't be built unconfigured is not checked
            continue
        found[ep.name] = [tool.to_api_format() for tool in tools]
    return found


def test_the_check_is_live() -> None:
    tools = _skills_tools()
    # Not vacuous: the workspace's first-party skills are installed.
    assert "audiobooks" in tools
    assert sum(len(t) for t in tools.values()) >= 20


@pytest.mark.parametrize("skill", sorted(_skills_tools()))
def test_every_tool_passes_openais_checks(skill: str) -> None:
    for definition in _skills_tools()[skill]:
        assert tool_definition_problems(definition) == [], (skill, definition.get("name"))


class TestToolDefinitionProblems:
    """The checker itself, on the shapes OpenAI refused in the probe."""

    OK: dict[str, Any] = {  # noqa: RUF012
        "type": "function",
        "name": "get_time",
        "description": "Time.",
        "parameters": {"type": "object", "properties": {}},
    }

    def test_a_valid_tool(self) -> None:
        assert tool_definition_problems(self.OK) == []

    @pytest.mark.parametrize("name", ["bad name!", "", "tilde~", "año", 7])
    def test_names_outside_the_pattern(self, name: object) -> None:
        assert tool_definition_problems({**self.OK, "name": name})

    def test_a_missing_name(self) -> None:
        definition = {k: v for k, v in self.OK.items() if k != "name"}
        assert tool_definition_problems(definition)

    def test_parameters_not_an_object(self) -> None:
        assert tool_definition_problems({**self.OK, "parameters": {"type": "string"}})

    def test_what_openai_accepts_passes(self) -> None:
        # Probe 2026-12-20: a 65-character name, no `parameters` and a None
        # description were all applied. Only what OpenAI refuses fails here.
        assert tool_definition_problems({**self.OK, "name": "a" * 65}) == []
        no_parameters = {k: v for k, v in self.OK.items() if k != "parameters"}
        assert tool_definition_problems(no_parameters) == []
        assert tool_definition_problems({**self.OK, "description": None}) == []
