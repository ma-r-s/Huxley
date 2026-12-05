"""What each person has spent, read from their Huxley's own log.

Every reply the runtime pays for is a `cost.response_done` line in
`logs/huxley.log` (JSON). The reader keeps, per person, the log's inode
and how far it has read, in the same transaction as the spend it adds:
a crash or a restart never counts a line twice or skips one.

The runtime renames `huxley.log` to `huxley_<ts>.log` at each start and
opens a new one. When the inode changes, the reader first finishes the
old file (found by its inode), then starts the new one from the top.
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
        else:
            tally.errors[day] = tally.errors.get(day, 0) + 1


def _read(fh: IO[bytes], start: int, *, final: bool) -> tuple[str, int]:
    """Complete lines from `start`; (text, new position). A file that
    will never grow again (`final`) gives its last line even unended."""
    fh.seek(start)
    chunk = fh.read(MAX_READ_BYTES)
    if not chunk:
        return "", start
    end = chunk.rfind(b"\n")
    if end < 0:
        if not final:
            return "", start
        end = len(chunk) - 1
    used = chunk[: end + 1]
    return used.decode("utf-8", errors="replace"), start + len(used)


def _find_by_inode(folder: Path, inode: int) -> Path | None:
    for candidate in folder.glob("huxley*.log"):
        try:
            if candidate.stat().st_ino == inode:
                return candidate
        except OSError:
            continue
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
    stat = os.fstat(fh.fileno())
    stored = db.log_position(person.id)
    tally = _Tally()
    rotated = False
    if stored is None:
        inode, pos = stat.st_ino, 0
    else:
        inode, pos = stored
        if inode != stat.st_ino:
            rotated = True
            old = _find_by_inode(current.parent, inode)
            if old is not None:
                with old.open("rb") as old_fh:
                    text, old_pos = _read(old_fh, pos, final=True)
                    old_size = os.fstat(old_fh.fileno()).st_size
                _tally_lines(text, person, tally)
                if old_pos < old_size:
                    # More than a pass of it left: this pass reads only it.
                    return _save(db, person, tally, inode, pos, old_pos, rotated=False)
            inode, pos = stat.st_ino, 0
        elif stat.st_size < pos:
            # Rotation failed and the runtime reopened the same file
            # for writing: it starts again from the top.
            pos = 0
    text, new_pos = _read(fh, pos, final=False)
    _tally_lines(text, person, tally)
    if new_pos == pos and not rotated and stored is not None:
        return 0
    return _save(db, person, tally, inode, pos, new_pos, rotated=rotated)


def _save(
    db: Database,
    person: Person,
    tally: _Tally,
    inode: int,
    pos: int,
    new_pos: int,
    *,
    rotated: bool,
) -> int:
    if new_pos == pos and not rotated and not tally.days():
        return 0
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
    replies = sum(tally.replies.values())
    if replies or tally.errors or rotated:
        logger.info(
            "front.spend.read",
            person=person.id,
            replies=replies,
            usd=round(sum(tally.usd.values()), 4),
            errors=sum(tally.errors.values()),
            rotated=rotated,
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
