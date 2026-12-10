"""What each person has spent, read from their Huxley's own log.

Every reply the runtime pays for is a `cost.response_done` line in
`logs/huxley.log` (JSON). The reader keeps, per person, the log's inode
and how far it has read, in the same transaction as the spend it adds:
a crash or a restart never counts a line twice or skips one.

The runtime renames `huxley.log` to `huxley_<ts>.log` at each start and
opens a new one. When the inode changes, the reader first finishes the
old file (found by its inode), then any rotated log newer than it
(several restarts between two passes), oldest first, then the current
one from the top. The first time it reads a person it starts at their
oldest rotated log: what they spent before the front read them counts.
The current file is opened once and its inode taken from the open file,
so a rotation between the two can't mix one file's bytes into another's.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import IO, TYPE_CHECKING

import structlog

from huxley_front.db import local_day, now_utc, parse_iso
from huxley_front.people import log_path

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

logger = structlog.get_logger()

# A runaway log can't make one pass read forever: 8 MB a file a pass,
# the rest next pass.
MAX_READ_BYTES = 8 * 1024 * 1024
# Lines worth parsing (most aren't): a cost, or an error.
_WANTED = ('"cost.response_done"', '"error"', '"critical"')


@dataclass
class _Tally:
    usd: dict[str, float] = field(default_factory=dict)
    replies: dict[str, int] = field(default_factory=dict)
    errors: dict[str, int] = field(default_factory=dict)
    last_reply: datetime | None = None

    def days(self) -> set[str]:
        return set(self.usd) | set(self.replies) | set(self.errors)


def _tally_lines(text: str, person: Person, tally: _Tally) -> None:
    for line in text.splitlines():
        if not line.startswith("{") or not any(w in line for w in _WANTED):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        event = entry.get("event")
        level = entry.get("level")
        if event != "cost.response_done" and level not in ("error", "critical"):
            continue
        stamp = entry.get("timestamp")
        try:
            moment = parse_iso(stamp) if isinstance(stamp, str) else now_utc()
        except ValueError:
            moment = now_utc()
        day = local_day(person.timezone, moment)
        if event == "cost.response_done":
            cost = entry.get("cost_usd")
            if isinstance(cost, int | float) and cost > 0:
                tally.usd[day] = tally.usd.get(day, 0.0) + float(cost)
                tally.replies[day] = tally.replies.get(day, 0) + 1
                if tally.last_reply is None or moment > tally.last_reply:
                    tally.last_reply = moment
        else:
            tally.errors[day] = tally.errors.get(day, 0) + 1


def _read(fh: IO[bytes], start: int, *, final: bool, limit: int) -> tuple[str, int]:
    """Complete lines from `start`, at most `limit` bytes; (text, new
    position). A file that will never grow again (`final`) gives its
    last line even unended, once its end is in reach."""
    if limit <= 0:
        return "", start
    fh.seek(start)
    chunk = fh.read(limit)
    if not chunk:
        return "", start
    end = chunk.rfind(b"\n")
    if end < 0:
        if not final or len(chunk) == limit:
            return "", start
        end = len(chunk) - 1
    used = chunk[: end + 1]
    return used.decode("utf-8", errors="replace"), start + len(used)


def _key(stat: os.stat_result, path: Path) -> tuple[int, str]:
    # When a log stopped being written, then its name: the runtime's
    # names changed format over time, so names alone don't sort runs.
    return (stat.st_mtime_ns, path.name)


def _archives(folder: Path, current_inode: int) -> list[tuple[tuple[int, str], int]]:
    """The rotated logs (`huxley_*.log`) oldest first, as (key, inode)."""
    found = []
    for candidate in folder.glob("huxley_*.log"):
        try:
            stat = candidate.stat()
        except OSError:
            continue
        if stat.st_ino != current_inode:
            found.append((_key(stat, candidate), stat.st_ino))
    return sorted(found)


def _find_by_inode(folder: Path, inode: int) -> tuple[Path, os.stat_result] | None:
    for candidate in folder.glob("huxley*.log"):
        try:
            stat = candidate.stat()
        except OSError:
            continue
        if stat.st_ino == inode:
            return candidate, stat
    return None


def read_person(db: Database, cfg: FrontConfig, person: Person) -> int:
    """Read what's new in one person's log. Returns the replies counted."""
    current = log_path(cfg, person.id)
    try:
        fh = current.open("rb")
    except FileNotFoundError:
        return 0
    with fh:
        return _read_person(db, person, current, fh)


def _read_person(db: Database, person: Person, current: Path, fh: IO[bytes]) -> int:
    """Read on from the stored position: through every rotated log newer
    than it, oldest first, then the current one; at most MAX_READ_BYTES a
    pass, the rest next pass. The first time a person is read, their
    rotated logs are history not yet counted: start at the oldest."""
    folder = current.parent
    stat = os.fstat(fh.fileno())
    stored = db.log_position(person.id)
    tally = _Tally()
    budget = MAX_READ_BYTES
    walked = 0
    if stored is None:
        older = _archives(folder, stat.st_ino)
        inode, pos = (older[0][1], 0) if older else (stat.st_ino, 0)
        if older:
            logger.info("front.spend.history", person=person.id, logs=len(older))
        moved = True
    else:
        (inode, pos), moved = stored, False
    while inode != stat.st_ino:
        moved = True
        old = _find_by_inode(folder, inode)
        if old is None:
            # Gone: nothing tells which logs came after it; the current
            # one from the top.
            inode, pos = stat.st_ino, 0
            break
        path, old_stat = old
        walked += 1
        with path.open("rb") as old_fh:
            text, new_pos = _read(old_fh, pos, final=True, limit=budget)
        _tally_lines(text, person, tally)
        budget -= new_pos - pos
        if new_pos < old_stat.st_size:
            # Out of budget inside it: on from here next pass.
            return _save(db, person, tally, inode, new_pos, walked)
        after = _key(old_stat, path)
        newer = [ino for key, ino in _archives(folder, stat.st_ino) if key > after]
        inode, pos = (newer[0], 0) if newer else (stat.st_ino, 0)
    if stat.st_size < pos:
        # Rotation failed and the runtime reopened the same file for
        # writing: it starts again from the top.
        pos, moved = 0, True
    text, new_pos = _read(fh, pos, final=False, limit=budget)
    _tally_lines(text, person, tally)
    if new_pos == pos and not moved:
        return 0
    return _save(db, person, tally, inode, new_pos, walked)


def _save(
    db: Database, person: Person, tally: _Tally, inode: int, new_pos: int, walked: int
) -> int:
    with db.tx() as conn:
        for day in tally.days():
            db.add_spend(
                conn,
                person.id,
                day,
                usd=tally.usd.get(day, 0.0),
                replies=tally.replies.get(day, 0),
                errors=tally.errors.get(day, 0),
            )
        db.set_log_position(conn, person.id, inode, new_pos)
        if tally.last_reply is not None:
            # A reply is a sign of life, also for a Huxley the front
            # doesn't carry calls for.
            db.saw(conn, person.id, tally.last_reply)
    replies = sum(tally.replies.values())
    if replies or tally.errors or walked:
        logger.info(
            "front.spend.read",
            person=person.id,
            replies=replies,
            usd=round(sum(tally.usd.values()), 4),
            errors=sum(tally.errors.values()),
            rotated_logs=walked,
        )
    return replies


def read_all(db: Database, cfg: FrontConfig) -> int:
    total = 0
    for person in db.people():
        try:
            total += read_person(db, cfg, person)
        except OSError as exc:
            logger.warning("front.spend.read_failed", person=person.id, error=str(exc)[:200])
    return total
