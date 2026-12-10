"""Following a person's Huxley log (`logs -f`, the Wi-Fi verb's wait for
the walkie's answer). A restart starts a new log file: the rest of the
old one is read first, then the new one from its start, so a new run's
first lines (the ones a crash loop shows) are never skipped. A line is
handed on only once its newline has arrived."""

from __future__ import annotations

import os
import time
from collections import deque
from typing import IO, TYPE_CHECKING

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
