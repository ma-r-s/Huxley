"""Following a Huxley log across a restart (T1.66, after the critic): a
new run's first lines are never lost, nor the old run's last ones."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from huxley_front.logtail import follow, last_lines

if TYPE_CHECKING:
    from pathlib import Path


def test_a_new_run_is_read_from_its_start(tmp_path: Path) -> None:
    log = tmp_path / "huxley.log"
    log.write_text("old.1\n")
    f = log.open("rb")
    assert last_lines(f, 5) == ["old.1\n"]
    with log.open("a") as old:
        old.write("old.last\nold.cut")  # its very last words, no newline
    log.rename(tmp_path / "huxley.log.1")
    log.write_text("new.1\nnew.2\nnew.half")  # the half line isn't whole yet
    got = list(follow(log, f, time.monotonic() + 1.5))
    assert got == ["old.last\n", "old.cut", "new.1\n", "new.2\n"]
    assert f.closed


def test_last_lines_of_nothing_leaves_it_at_the_end(tmp_path: Path) -> None:
    log = tmp_path / "huxley.log"
    log.write_text("a\nb\n")
    with log.open("rb") as f:
        assert last_lines(f, 0) == []
        assert f.read() == b""
