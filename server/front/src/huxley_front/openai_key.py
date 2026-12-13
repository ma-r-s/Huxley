"""Is this OpenAI key good for Huxley? Asked the way Huxley will (T1.69):
a voice session that answers one word in text. Listing models would pass
on an account with no credit, and the app then looks healthy and never
speaks. Costs well under a cent.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import aiohttp

if TYPE_CHECKING:
    from pathlib import Path

URL = "wss://api.openai.com/v1/realtime"
# The runtime's default (huxley/config.py); a test keeps them the same.
MODEL = "gpt-realtime-2.1-mini"
NAME = "HUXLEY_OPENAI_API_KEY"
TIMEOUT_S = 30.0

# OpenAI's code (or part of one) -> what to tell the person.
WHY = (
    (
        "invalid_api_key",
        "OpenAI doesn't know this key. Copy it again from platform.openai.com/api-keys.",
    ),
    (
        "quota",
        "The key is right but the account has no credit. Add some at "
        "platform.openai.com/settings/organization/billing, wait a minute, and try again.",
    ),
    ("credit", "The account has no credit left. Add some at platform.openai.com, then try again."),
    ("limit_exceeded", "The account reached its monthly spending limit at OpenAI."),
    ("hard_limit", "The account reached its monthly spending limit at OpenAI."),
    (
        "model_not_found",
        f"This key can't use the voice model ({MODEL}). If the key is restricted, allow "
        "Realtime, or make one with all permissions.",
    ),
    ("permission", "This key isn't allowed to use voice. Make one with all permissions."),
)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    say: str
    # The key itself is wrong or refused (ask again), not the connection.
    refused: bool = False


def explain(text: str) -> str:
    for code, say in WHY:
        if code in text:
            return say
    return f"OpenAI refused it: {text[:200]}"


async def check(key: str, *, url: str = URL) -> Verdict:
    timeout = aiohttp.ClientTimeout(total=TIMEOUT_S)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as http,
            http.ws_connect(
                f"{url}?model={MODEL}", headers={"Authorization": f"Bearer {key}"}
            ) as ws,
        ):
            await ws.send_json(
                {
                    "type": "response.create",
                    "response": {
                        "output_modalities": ["text"],
                        "instructions": "Say ok.",
                        "max_output_tokens": 16,
                    },
                }
            )
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                event: dict[str, Any] = json.loads(msg.data)
                if event.get("type") == "error":
                    return Verdict(False, explain(json.dumps(event.get("error"))), refused=True)
                if event.get("type") == "response.done":
                    response = event.get("response") or {}
                    if response.get("status") == "failed":
                        return Verdict(
                            False,
                            explain(json.dumps(response.get("status_details"))),
                            refused=True,
                        )
                    return Verdict(True, "The key works: OpenAI answered.")
            return Verdict(False, "OpenAI closed the connection without answering. Try again.")
    except aiohttp.WSServerHandshakeError as exc:
        if exc.status == 401:
            return Verdict(False, explain("invalid_api_key"), refused=True)
        if exc.status in (403, 404):
            return Verdict(False, explain("model_not_found"), refused=True)
        return Verdict(False, f"OpenAI answered with an error ({exc.status}). Try again.")
    except (aiohttp.ClientError, OSError, TimeoutError) as exc:
        return Verdict(
            False, f"Couldn't reach OpenAI ({type(exc).__name__}). Is the internet working?"
        )


def save(path: Path, key: str) -> None:
    """Into the env file every person's Huxley reads; other lines stay."""
    lines: list[str] = []
    if path.is_file():
        lines = [
            line
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.partition("=")[0].strip() != NAME
        ]
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write("\n".join([*lines, f"{NAME}={key}"]) + "\n")
    tmp.replace(path)


def present(path: Path) -> bool:
    if not path.is_file():
        return False
    return any(
        line.startswith(f"{NAME}=") and len(line) > len(NAME) + 1
        for line in path.read_text(encoding="utf-8").splitlines()
    )
