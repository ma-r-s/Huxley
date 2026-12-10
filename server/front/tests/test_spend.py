"""Spend from each person's log: every reply counted once, rotations included."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from huxley_front import spend
from huxley_front.db import Database, local_day
from huxley_front.people import log_path, render_person
from huxley_front.spend import read_person
from tests.conftest import add

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from huxley_front.config import FrontConfig


def _cost(usd: float, when: str = "") -> str:
    stamp = when or datetime.now(UTC).isoformat()
    return json.dumps(
        {
            "event": "cost.response_done",
            "level": "info",
            "timestamp": stamp,
            "model": "gpt-realtime-2.1-mini",
            "cost_usd": usd,
            "day_total_usd": usd,
        }
    )


def _other() -> str:
    return json.dumps({"event": "turn.done", "level": "info", "timestamp": "2026-12-05T10:00:00Z"})


def _error() -> str:
    return json.dumps(
        {"event": "boom", "level": "error", "timestamp": datetime.now(UTC).isoformat()}
    )


def _append(path: Path, *lines: str, end: str = "\n") -> None:
    with path.open("a") as fh:
        fh.write("\n".join(lines) + end)


def _today_total(db: Database, person_id: str) -> tuple[float, int]:
    rows = [r for r in db.spend_rows() if r.person_id == person_id]
    return round(sum(r.usd for r in rows), 6), sum(r.replies for r in rows)


def test_counts_replies_once(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    _append(log, _cost(0.005), _other(), _cost(0.004))
    assert read_person(db, cfg, person) == 2
    assert read_person(db, cfg, person) == 0
    assert _today_total(db, person.id) == (0.009, 2)


def test_an_unfinished_line_waits(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    line = _cost(0.01)
    _append(log, line[:20], end="")
    assert read_person(db, cfg, person) == 0
    _append(log, line[20:])
    assert read_person(db, cfg, person) == 1
    assert _today_total(db, person.id) == (0.01, 1)


def test_rotation_finishes_the_old_file_first(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    _append(log, _cost(0.001))
    read_person(db, cfg, person)
    # Written after the last read, then the runtime restarted:
    _append(log, _cost(0.002))
    log.rename(log.with_name("huxley_2026-12-05_10-00-00.log"))
    _append(log, _cost(0.004))
    assert read_person(db, cfg, person) == 2
    assert _today_total(db, person.id) == (0.007, 3)
    assert read_person(db, cfg, person) == 0


def test_rotation_with_the_old_file_gone(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    _append(log, _cost(0.001))
    read_person(db, cfg, person)
    log.unlink()
    _append(log, _cost(0.004))
    assert read_person(db, cfg, person) == 1
    assert _today_total(db, person.id) == (0.005, 2)


def test_same_file_reopened_from_the_top(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    _append(log, _cost(0.001), _cost(0.001), _cost(0.001))
    read_person(db, cfg, person)
    log.write_text(_cost(0.01) + "\n")  # same inode, shorter
    assert read_person(db, cfg, person) == 1
    assert _today_total(db, person.id) == (0.013, 4)


def test_errors_and_days_in_their_timezone(cfg: FrontConfig, db: Database) -> None:
    person = add(db, timezone="America/Los_Angeles")
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    _append(log, _cost(0.003, "2026-12-05T03:00:00+00:00"), _error(), "not json", "")
    read_person(db, cfg, person)
    rows = {r.day: r for r in db.spend_rows() if r.person_id == person.id}
    assert rows["2026-12-04"].usd == 0.003  # 19:00 the day before in SF
    today = local_day(person.timezone, datetime.now(UTC))
    assert rows[today].errors == 1


def test_no_log_yet(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    assert read_person(db, cfg, person) == 0


def test_a_long_old_file_is_read_over_passes(
    cfg: FrontConfig, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add(db)
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    _append(log, _cost(0.001))
    read_person(db, cfg, person)
    line = _cost(0.001)
    monkeypatch.setattr(spend, "MAX_READ_BYTES", len(line) * 3 + 3)
    _append(log, *([line] * 10))
    log.rename(log.with_name("huxley_2026-12-05_10-00-00.log"))
    _append(log, _cost(0.004))
    passes = 0
    while read_person(db, cfg, person):
        passes += 1
    assert passes >= 4
    assert _today_total(db, person.id) == (0.015, 12)


def _archive(log: Path, name: str, mtime: int, *lines: str) -> None:
    path = log.with_name(name)
    _append(path, *lines)
    os.utime(path, (mtime, mtime))


def test_first_read_counts_the_rotated_logs_too(cfg: FrontConfig, db: Database) -> None:
    # Someone whose Huxley ran before the front read them: their history
    # counts, oldest first, whatever the names say (formats changed).
    person = add(db)
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    _archive(log, "huxley_20261201T100000.log", 1_000_200, _cost(0.004))
    _archive(log, "huxley_2026-11-30_10-00-00.log", 1_000_100, _cost(0.002), _cost(0.002))
    _append(log, _cost(0.001))
    assert read_person(db, cfg, person) == 4
    assert _today_total(db, person.id) == (0.009, 4)
    assert read_person(db, cfg, person) == 0
    _append(log, _cost(0.001))
    assert read_person(db, cfg, person) == 1
    assert _today_total(db, person.id) == (0.01, 5)


def test_two_restarts_between_passes(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    _append(log, _cost(0.001))
    read_person(db, cfg, person)
    _append(log, _cost(0.002))
    log.rename(log.with_name("huxley_a.log"))
    os.utime(log.with_name("huxley_a.log"), (2_000_000, 2_000_000))
    _append(log, _cost(0.004))
    log.rename(log.with_name("huxley_b.log"))
    os.utime(log.with_name("huxley_b.log"), (2_000_100, 2_000_100))
    _append(log, _cost(0.008))
    assert read_person(db, cfg, person) == 3
    assert _today_total(db, person.id) == (0.015, 4)
    assert read_person(db, cfg, person) == 0


def test_history_is_read_over_passes(
    cfg: FrontConfig, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = add(db)
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    line = _cost(0.001)
    for n in range(5):
        _archive(log, f"huxley_{n}.log", 3_000_000 + n, line, line, line)
    _append(log, line)
    monkeypatch.setattr(spend, "MAX_READ_BYTES", len(line) * 2 + 2)
    passes = 0
    while read_person(db, cfg, person):
        passes += 1
    assert passes >= 7
    assert _today_total(db, person.id) == (0.016, 16)
    assert read_person(db, cfg, person) == 0


def test_no_history_starts_at_the_top(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    render_person(cfg, person)
    log = log_path(cfg, person.id)
    _append(log, _cost(0.001), _cost(0.001))
    assert read_person(db, cfg, person) == 2
    assert db.log_position(person.id) == (log.stat().st_ino, log.stat().st_size)
