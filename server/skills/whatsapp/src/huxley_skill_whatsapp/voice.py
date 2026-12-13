"""A voice note, from the service's ogg/opus to the speaker.

The whole note is decoded before anything plays: they are short, and a note
that can't be decoded is then an answer he hears, not a silence.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

BYTES_PER_SECOND = 24_000 * 2  # PCM16 mono, the framework's one format
_CHUNK = BYTES_PER_SECOND // 10
# A note longer than this is cut there: the decoded audio is held in memory.
MAX_SECONDS = 1800
_DECODE_TIMEOUT_S = 30.0
# Sent this far ahead of the clock, so a late wake-up is not a gap.
_LEAD_S = 0.4
# A resumed note backs up this much: what he lost under the interruption.
_REWIND_S = 2.0


class DecodeError(Exception):
    """ffmpeg is missing, failed, or got no audio out of the note."""


async def decode(note: bytes, ffmpeg: str = "ffmpeg") -> bytes:
    """Ogg/opus (or anything ffmpeg reads from a pipe) to PCM16 24 kHz mono."""
    try:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg,
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-t",
            str(MAX_SECONDS),
            "-ac",
            "1",
            "-ar",
            "24000",
            "-f",
            "s16le",
            "-",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as exc:
        raise DecodeError(f"ffmpeg did not start: {exc}") from exc
    try:
        async with asyncio.timeout(_DECODE_TIMEOUT_S):
            pcm, _ = await proc.communicate(note)
    except TimeoutError:
        raise DecodeError("ffmpeg took too long") from None
    finally:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    if proc.returncode != 0 or len(pcm) < BYTES_PER_SECOND // 20:
        raise DecodeError(f"ffmpeg exit {proc.returncode}, {len(pcm)} bytes")
    return pcm


class NotePlayer:
    """Plays decoded audio at its own pace. `stream` is an `AudioStream`
    factory: called again after a press or a reminder, it goes on from a
    little before where it was."""

    def __init__(self, pcm: bytes) -> None:
        self._pcm = pcm
        self._pos = 0

    @property
    def seconds(self) -> float:
        return len(self._pcm) / BYTES_PER_SECOND

    @property
    def position_s(self) -> float:
        return self._pos / BYTES_PER_SECOND

    async def stream(self) -> AsyncIterator[bytes]:
        loop = asyncio.get_running_loop()
        self._pos = max(0, self._pos - int(_REWIND_S * BYTES_PER_SECOND))
        started, first = loop.time(), self._pos
        while self._pos < len(self._pcm):
            ahead = (self._pos - first) / BYTES_PER_SECOND - (loop.time() - started)
            if ahead > _LEAD_S:
                await asyncio.sleep(ahead - _LEAD_S)
            chunk = self._pcm[self._pos : self._pos + _CHUNK]
            yield chunk
            self._pos += len(chunk)
