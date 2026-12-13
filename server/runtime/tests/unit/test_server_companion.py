"""`/companion/*` (docs/protocol.md "HTTP: /companion"): the app on the
user's phone updates itself and hands in its log through the server."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import gzip
import hashlib
import json
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from huxley.server import companion
from huxley.server.server import AudioServer
from tests.unit.http_probe import free_port, http_get, wait_for_http

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

TOKEN = "device-token-test-0123456789abcdef01"
EVENT_TOKEN = "event-token-test-0123456789abcdef0123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@contextlib.asynccontextmanager
async def _serving(directory: Path, token: str | None = TOKEN) -> AsyncIterator[int]:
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
        companion_dir=directory,
        device_token=SecretStr(token) if token is not None else None,
        event_token=SecretStr(EVENT_TOKEN),
        event_names=frozenset({"phone.status"}),
    )
    task = asyncio.create_task(server.run())
    try:
        await wait_for_http(port)
        yield port
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def _offer(directory: Path, code: int, body: bytes = b"PK the app") -> None:
    directory.mkdir(exist_ok=True)
    (directory / f"{code}.apk").write_bytes(body)
    (directory / "offer.json").write_text(json.dumps({"version_code": code}))


def _log_path(log_id: str, part: int, parts: int, data: bytes) -> str:
    encoded = base64.urlsafe_b64encode(data).decode()
    return f"/companion/log?id={log_id}&part={part}&parts={parts}&data={encoded}"


async def test_the_app_finds_its_update_and_downloads_it(tmp_path: Path) -> None:
    body = bytes(range(256)) * 4000
    _offer(tmp_path, 24, body)
    async with _serving(tmp_path) as port:
        manifest = (await http_get(port, "/companion/manifest.json", headers=AUTH)).json()
        assert manifest == {
            "app": {
                "version_code": 24,
                "url": "/companion/24.apk",
                "size": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
            },
            "log": None,
        }
        got = b""
        while len(got) < manifest["app"]["size"]:
            url = f"{manifest['app']['url']}?from={len(got)}"
            piece = await http_get(port, url, headers=AUTH, timeout_s=10)
            assert piece.status == 200 and 0 < len(piece.body) <= companion.CHUNK_BYTES
            got += piece.body
        assert got == body
        for bad in (len(body), -1, "x"):
            reply = await http_get(port, f"/companion/24.apk?from={bad}", headers=AUTH)
            assert reply.status == 400, bad


async def test_a_log_sent_again_replaces_the_half_sent_one(tmp_path: Path) -> None:
    async with _serving(tmp_path) as port:
        for part in (0, 1):  # of 3: the link dropped
            await http_get(port, _log_path("ask-1", part, 3, b"old"), headers=AUTH)
        for part, data in enumerate((b"new-a", b"new-b")):
            await http_get(port, _log_path("ask-1", part, 2, data), headers=AUTH)
    joined = b"".join(f.read_bytes() for f in sorted((tmp_path / "logs").glob("ask-1.*")))
    assert joined == b"new-anew-b"


async def test_nothing_offered_and_no_directory_is_an_empty_manifest(tmp_path: Path) -> None:
    async with _serving(tmp_path / "never-made") as port:
        reply = await http_get(port, "/companion/manifest.json", headers=AUTH)
    assert reply.status == 200 and reply.json() == {"app": None, "log": None}


@pytest.mark.parametrize(
    "offer", ["", "nope", "[]", '{"version_code": "24"}', '{"version_code": true}', "{}"]
)
async def test_an_unreadable_offer_offers_nothing(tmp_path: Path, offer: str) -> None:
    _offer(tmp_path, 24)
    (tmp_path / "offer.json").write_text(offer)
    async with _serving(tmp_path) as port:
        reply = await http_get(port, "/companion/manifest.json", headers=AUTH)
    assert reply.json()["app"] is None


async def test_only_the_offered_build_is_served(tmp_path: Path) -> None:
    _offer(tmp_path, 24)
    (tmp_path / "23.apk").write_bytes(b"old")
    async with _serving(tmp_path) as port:
        for path in ("23.apk", "25.apk", "offer.json", "..%2F.env", "0.apk", "24.apk/x", ""):
            reply = await http_get(port, f"/companion/{path}", headers=AUTH)
            assert reply.status == 404, path


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong"},
        # The event token is in more hands' reach than the device's: not enough.
        {"Authorization": f"Bearer {EVENT_TOKEN}"},
    ],
)
async def test_without_the_device_token_nothing_is_answered(
    tmp_path: Path, headers: dict[str, str]
) -> None:
    _offer(tmp_path, 24)
    async with _serving(tmp_path) as port:
        for path in ("manifest.json", "24.apk", "log?id=a&part=0&parts=1&data=YQ=="):
            reply = await http_get(port, f"/companion/{path}", headers=headers)
            assert reply.status == 401, path
    assert not (tmp_path / "logs").exists()


async def test_with_no_device_token_configured_it_is_closed(tmp_path: Path) -> None:
    _offer(tmp_path, 24)
    async with _serving(tmp_path, token=None) as port:
        assert (await http_get(port, "/companion/24.apk", headers=AUTH)).status == 401


async def test_a_wanted_log_comes_back_in_slices_and_is_asked_once(tmp_path: Path) -> None:
    text = "".join(f"2026-12-13 I line {i * 7919 % 1000}\n" for i in range(4000)).encode()
    packed = gzip.compress(text)
    size = 500
    slices = [packed[i : i + size] for i in range(0, len(packed), size)]
    assert len(slices) > 1
    (tmp_path / "want-log").write_text("ask-1\n")
    async with _serving(tmp_path) as port:
        assert (await http_get(port, "/companion/manifest.json", headers=AUTH)).json()[
            "log"
        ] == "ask-1"
        for i, piece in enumerate(slices):
            reply = await http_get(port, _log_path("ask-1", i, len(slices), piece), headers=AUTH)
            assert reply.status == 200
        manifest = (await http_get(port, "/companion/manifest.json", headers=AUTH)).json()
    assert manifest["log"] is None
    joined = b"".join(f.read_bytes() for f in sorted((tmp_path / "logs").glob("ask-1.*")))
    assert gzip.decompress(joined) == text


@pytest.mark.parametrize(
    "query",
    [
        "",
        "id=a&part=0&parts=1",
        "id=../../x&part=0&parts=1&data=YQ==",
        "id=a.b&part=0&parts=1&data=YQ==",
        "id=a&part=1&parts=1&data=YQ==",
        "id=a&part=-1&parts=1&data=YQ==",
        "id=a&part=0&parts=65&data=YQ==",
        "id=a&part=x&parts=1&data=YQ==",
        "id=a&part=0&parts=1&data=%25%25",
        "id=a&part=0&parts=1&data=" + "YWFh" * 4097,
    ],
)
async def test_a_bad_log_slice_is_refused(tmp_path: Path, query: str) -> None:
    async with _serving(tmp_path) as port:
        reply = await http_get(port, f"/companion/log?{query}", headers=AUTH)
    assert reply.status == 400
    assert not (tmp_path / "logs").exists()


async def test_old_logs_make_room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(companion, "MAX_LOG_FILES", 3)
    async with _serving(tmp_path) as port:
        for i in range(6):
            await http_get(port, _log_path(f"day-{i}", 0, 1, b"x"), headers=AUTH)
            await asyncio.sleep(0.02)
    kept = sorted(f.name for f in (tmp_path / "logs").iterdir())
    assert kept == ["day-3.00-01", "day-4.00-01", "day-5.00-01"]
