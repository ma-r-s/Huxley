"""`huxley-users secret set|clear` (skill_secrets.py, T1.77): piped in,
written where their Huxley reads it, recorded without the value."""

from __future__ import annotations

import io
import json
import stat
from typing import TYPE_CHECKING, Any

import pytest
import yaml

from huxley_front import cli
from huxley_front.cli import main
from huxley_front.idle import Check
from huxley_front.people import person_dir, render_person
from huxley_front.skill_secrets import SecretError
from tests.conftest import add

if TYPE_CHECKING:
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

SESSION = '{"cookies": [{"name": "sid", "value": "synthetic"}]}'


def _config(cfg: FrontConfig, tmp_path: Path) -> str:
    path = tmp_path / "front.toml"
    path.write_text(
        f'db_path = "{cfg.db_path}"\npeople_root = "{cfg.people_root}"\n'
        f'repo_root = "{cfg.repo_root}"\nstable_root = "{cfg.stable_root}"\nsystemctl = false\n'
    )
    return str(path)


def _stdin(text: str) -> io.TextIOWrapper:
    return io.TextIOWrapper(io.BytesIO(text.encode()), encoding="utf-8")


def _turn_on(cfg: FrontConfig, person: Person, persona: str, skill: str = "rides") -> None:
    path = person_dir(cfg, person.id) / "personas" / persona / "persona.yaml"
    raw: dict[str, Any] = yaml.safe_load(path.read_text())
    raw.setdefault("skills", {})[skill] = {"provider": "fake"}
    path.write_text(yaml.safe_dump(raw))


def _values(cfg: FrontConfig, person: Person, persona: str = "chief") -> Path:
    return person_dir(cfg, person.id) / "personas" / persona / "data/secrets/rides/values.json"


@pytest.fixture
def person(cfg: FrontConfig, db: Database) -> Person:
    who = add(db)
    render_person(cfg, who)
    _turn_on(cfg, who, "chief")
    return who


def _run(
    cfg: FrontConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, *args: str
) -> int:
    monkeypatch.setattr("sys.stdin", _stdin(text))
    return main(["--config", _config(cfg, tmp_path), "secret", *args])


def test_set_writes_it_where_their_huxley_reads_it(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = _values(cfg, person)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"other": "kept"}))
    db.close()
    code = _run(
        cfg, tmp_path, monkeypatch, SESSION + "\n", "set", person.id, "rides", "uber_session"
    )
    assert code == 0
    assert json.loads(path.read_text()) == {"other": "kept", "uber_session": SESSION}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    out = capsys.readouterr().out
    assert "set rides.uber_session" in out and "synthetic" not in out
    # Recorded that it was set, never what.
    from huxley_front.db import Database as Db

    changes = Db(cfg.db_path).changes(person.id)
    assert changes[0].key == "secret rides.uber_session"
    assert "synthetic" not in json.dumps([c.new for c in changes])


def test_clear_removes_only_that_key(
    cfg: FrontConfig, db: Database, person: Person, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _values(cfg, person)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"other": "kept", "uber_session": SESSION}))
    db.close()
    assert _run(cfg, tmp_path, monkeypatch, "", "clear", person.id, "rides", "uber_session") == 0
    assert json.loads(path.read_text()) == {"other": "kept"}


@pytest.mark.parametrize(
    ("text", "args", "said"),
    [
        ("", ["set", "alex-kim", "rides", "uber_session"], "nothing on stdin"),
        (SESSION, ["set", "alex-kim", "nothing_here", "key"], "nothing_here is not on"),
        (SESSION, ["set", "alex-kim", "rides", "../x"], "lowercase letters"),
        (SESSION, ["set", "nobody", "rides", "uber_session"], "no one has the id 'nobody'"),
        (SESSION, ["set", "alex-kim", "../rides", "uber_session"], "lowercase letters"),
        # Their name is not their id: a name could match someone else.
        (SESSION, ["set", "Alex Kim", "rides", "uber_session"], "no one has the id"),
    ],
)
def test_refused_writes_nothing(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    text: str,
    args: list[str],
    said: str,
) -> None:
    db.close()
    assert _run(cfg, tmp_path, monkeypatch, text, *args) == 2
    assert said in capsys.readouterr().err
    assert not _values(cfg, person).exists()


def test_on_in_two_personas_is_refused(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _turn_on(cfg, person, "librarian")
    db.close()
    assert (
        _run(cfg, tmp_path, monkeypatch, SESSION, "set", person.id, "rides", "uber_session") == 2
    )
    assert "2 of alex-kim's personas" in capsys.readouterr().err


def test_a_running_huxley_is_stopped_around_the_write(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Rides' open browser saves Uber's cookies as they rotate: written while
    # it runs, the old session could land over the new one.
    db.update_person(person.id, status="active")
    db.close()
    calls: list[tuple[str, ...]] = []
    path = _values(cfg, person)

    def run(_units: object, *args: str) -> int:
        calls.append((*args, "written" if path.exists() else "not yet"))
        return 0

    monkeypatch.setattr(cli, "check", lambda _cfg, _p: Check(None))
    monkeypatch.setattr(cli.Units, "run", run)
    assert (
        _run(cfg, tmp_path, monkeypatch, SESSION, "set", person.id, "rides", "uber_session") == 0
    )
    unit = cli.Units(cfg).unit(person.id)
    assert calls == [("stop", unit, "not yet"), ("start", unit, "written")]


def test_a_busy_huxley_gets_nothing_written(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db.update_person(person.id, status="active")
    db.close()
    monkeypatch.setattr(cli, "check", lambda _cfg, _p: Check("talking"))
    monkeypatch.setattr(cli, "POLL_SECONDS", 0.0)
    code = _run(
        cfg,
        tmp_path,
        monkeypatch,
        SESSION,
        "set",
        person.id,
        "rides",
        "uber_session",
        "--wait",
        "0",
    )
    assert code == cli.EXIT_BUSY
    assert not _values(cfg, person).exists()


def _running(
    cfg: FrontConfig, db: Database, person: Person, monkeypatch: pytest.MonkeyPatch, **codes: int
) -> list[tuple[str, ...]]:
    """Their Huxley up and idle; systemctl answers `codes` (stop=, start=)."""
    db.update_person(person.id, status="active")
    db.close()
    calls: list[tuple[str, ...]] = []

    def run(_units: object, *args: str) -> int:
        calls.append(args[:1])
        return codes.get(args[0], 0)

    monkeypatch.setattr(cli, "check", lambda _cfg, _p: Check(None))
    monkeypatch.setattr(cli.Units, "run", run)
    return calls


def test_a_failed_stop_writes_nothing_and_starts_them_again(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = _running(cfg, db, person, monkeypatch, stop=1)
    assert (
        _run(cfg, tmp_path, monkeypatch, SESSION, "set", person.id, "rides", "uber_session") == 2
    )
    assert "couldn't stop" in capsys.readouterr().err
    assert calls == [("stop",), ("start",)]
    assert not _values(cfg, person).exists()


def test_a_failed_write_still_starts_them_again(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _running(cfg, db, person, monkeypatch)

    def broken(_plan: object) -> None:
        raise SecretError("disk full")

    monkeypatch.setattr(cli, "write_secret", broken)
    assert (
        _run(cfg, tmp_path, monkeypatch, SESSION, "set", person.id, "rides", "uber_session") == 2
    )
    assert calls == [("stop",), ("start",)]


def test_a_failed_start_is_said_and_not_a_success(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _running(cfg, db, person, monkeypatch, start=5)
    assert (
        _run(cfg, tmp_path, monkeypatch, SESSION, "set", person.id, "rides", "uber_session") == 1
    )
    assert "didn't start again" in capsys.readouterr().err
    assert _values(cfg, person).exists()


def test_a_file_that_doesnt_read_is_refused_before_anything_stops(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _values(cfg, person)
    path.parent.mkdir(parents=True)
    path.write_text("[1, 2]")
    calls = _running(cfg, db, person, monkeypatch)
    assert (
        _run(cfg, tmp_path, monkeypatch, SESSION, "set", person.id, "rides", "uber_session") == 2
    )
    assert calls == []
    assert path.read_text() == "[1, 2]"


def test_nothing_to_change_stops_nothing(
    cfg: FrontConfig,
    db: Database,
    person: Person,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _running(cfg, db, person, monkeypatch)
    args = ("clear", person.id, "rides", "uber_session")
    assert _run(cfg, tmp_path, monkeypatch, "", *args) == 0
    assert calls == []


def test_clear_finds_it_with_the_skill_off(
    cfg: FrontConfig, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Turned off in the app, a skill's secrets stay: clearing must still reach them.
    who = add(db, "Sam Lee")
    render_person(cfg, who)
    path = _values(cfg, who, "librarian")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"uber_session": SESSION}))
    db.close()
    assert _run(cfg, tmp_path, monkeypatch, "", "clear", who.id, "rides", "uber_session") == 0
    assert json.loads(path.read_text()) == {}
