"""Following a person's Huxley log (`logs -f`, the Wi-Fi verb's wait for
the walkie's answer). A restart starts a new log file: the rest of the
old one is read first, then the new one from its start, so a new run's
first lines (the ones a crash loop shows) are never skipped. A line is
handed on only once its newline has arrived."""

from __future__ import annotations

import json
import os
import time
from collections import deque
from datetime import datetime
from typing import IO, TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

POLL_S = 0.5


def last_lines(f: IO[bytes], n: int) -> list[str]:
    """The last `n` whole lines from `f`'s position, leaving it at the end."""
    return [raw.decode("utf-8", "replace") for raw in deque(f, maxlen=n)] if n > 0 else _skip(f)


def _skip(f: IO[bytes]) -> list[str]:
    f.seek(0, os.SEEK_END)
    return []


def follow(log: Path, f: IO[bytes], deadline: float | None = None) -> Iterator[str]:
    """Whole lines written to `log` from `f`'s position on, across new
    runs' logs, until `deadline` (time.monotonic) or for ever. Closes `f`."""
    inode = os.fstat(f.fileno()).st_ino
    partial = b""
    try:
        while deadline is None or time.monotonic() < deadline:
            chunk = f.readline()
            if chunk:
                partial += chunk
                if partial.endswith(b"\n"):
                    yield partial.decode("utf-8", "replace")
                    partial = b""
                continue
            time.sleep(POLL_S)
            try:
                if log.stat().st_ino == inode:
                    continue
                fresh = log.open("rb")
            except FileNotFoundError:
                continue
            # A new run: the old file's last words (it won't grow any more),
            # then the new one from its start.
            rest = partial + f.read()
            for line in rest.splitlines(keepends=True):
                yield line.decode("utf-8", "replace")
            f.close()
            f, partial = fresh, b""
            inode = os.fstat(f.fileno()).st_ino
    finally:
        f.close()


# -- reading a line --------------------------------------------------------


def zone_of(timezone: str | None) -> ZoneInfo | None:
    try:
        return ZoneInfo(timezone) if timezone else None
    except (ZoneInfoNotFoundError, ValueError):
        return None


def clock(stamp: object, zone: ZoneInfo | None) -> str:
    """HH:MM:SS on their clock (as written when it isn't known)."""
    text = str(stamp or "")
    if zone is None:
        return text[11:19]
    try:
        return datetime.fromisoformat(text).astimezone(zone).strftime("%H:%M:%S")
    except ValueError:
        return text[11:19]


def event_line(raw: str, zone: ZoneInfo | None = None) -> str:
    """One event as `HH:MM:SS level event key=value ...` (their clock),
    cut to a line."""
    try:
        entry = json.loads(raw)
    except ValueError:
        return raw.rstrip("\n")
    if not isinstance(entry, dict):
        return raw.rstrip("\n")
    when = clock(entry.pop("timestamp", ""), zone)
    level = str(entry.pop("level", ""))
    event = str(entry.pop("event", ""))
    rest = " ".join(f"{k}={v}" for k, v in entry.items() if v not in (None, ""))
    line = f"{when} {level:<7} {event} {rest}".rstrip()
    return line if len(line) <= 200 else line[:199] + "\u2026"


def tail(path: Path, max_bytes: int = 2_000_000) -> list[str]:
    """The whole lines in the last `max_bytes` of `path` (a long run's log
    is never read whole); none when there's no file."""
    try:
        with path.open("rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - max_bytes))
            data = f.read()
            if size > max_bytes:
                data = data.split(b"\n", 1)[1] if b"\n" in data else b""
    except FileNotFoundError:
        return []
    return [line.decode("utf-8", "replace") for line in data.split(b"\n") if line]
