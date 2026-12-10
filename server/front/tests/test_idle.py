"""T1.66 step 2: a deploy waits until nobody is using their Huxley, for
anyone, with grandpa's three questions (deploy-remote.sh busy()). A
Huxley that isn't running is idle, so each test that asks the log runs a
real /health on the person's port."""

from __future__ import annotations

import json
import shutil
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

import pytest

from huxley_front import cli
from huxley_front.cli import main
from huxley_front.db import Database
from huxley_front.idle import NOT_RUNNING, busy_reason, check
from huxley_front.people import log_path, person_dir, render_person, settings_path
from huxley_front.person_file import PersonFileError
from tests.conftest import add

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def _line(event: str, ago_s: float) -> str:
    moment = (NOW - timedelta(seconds=ago_s)).isoformat().replace("+00:00", "Z")
    return json.dumps({"event": event, "timestamp": moment, "level": "info"})


def _log(cfg: FrontConfig, person: Person, *lines: str) -> None:
    path = log_path(cfg, person.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("garbage first line, cut by the tail\n" + "\n".join(lines) + "\n")


class _Health:
    """A Huxley's /health on a real port; with a secret, like the runtime."""

    def __init__(self, port: int, *, waiting: int, secret: str | None) -> None:
        self.calls: list[str | None] = []
        health = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                given = self.headers.get("X-Huxley-Connect-Secret")
                health.calls.append(given)
                if secret is not None and given != secret:
                    self.send_response(401)
                    self.end_headers()
                    return
                body = json.dumps({"ok": True, "injects_waiting": waiting}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def health() -> Iterator[list[_Health]]:
    started: list[_Health] = []
    yield started
    for h in started:
        h.close()


def _secret_file(cfg: FrontConfig, person: Person, secret: str | None) -> None:
    """Their rendered secrets.env: the connect secret their Huxley asks for."""
    path = person_dir(cfg, person.id) / "secrets.env"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"HUXLEY_CONNECT_SECRET={secret}\n" if secret else "")


@pytest.fixture
def up(cfg: FrontConfig, health: list[_Health]) -> Callable[..., _Health]:
    """Their Huxley running: /health on their port, their secret (in
    their secrets.env, as the front renders it)."""

    def start(person: Person, *, waiting: int = 0, secret: str | None = "theirs") -> _Health:
        given = person.connect_secret if secret == "theirs" else secret
        _secret_file(cfg, person, given)
        h = _Health(person.port, waiting=waiting, secret=given)
        health.append(h)
        return h

    return start


def test_idle_when_nothing_happened(
    cfg: FrontConfig, db: Database, up: Callable[..., _Health]
) -> None:
    person = add(db)
    up(person)
    _log(cfg, person, _line("coord.ptt_start", 600), _line("server.tx.stream_ended", 500))
    assert busy_reason(cfg, person, now=NOW) is None


@pytest.mark.parametrize(
    "event", ["coord.ptt_start", "server.tx.model_speaking", "server.tx.stream_started"]
)
def test_busy_after_recent_activity(
    cfg: FrontConfig, db: Database, up: Callable[..., _Health], event: str
) -> None:
    person = add(db)
    up(person)
    _log(cfg, person, _line(event, 42))
    assert busy_reason(cfg, person, now=NOW) == "pressed or spoke 42 s ago"


def test_busy_while_a_stream_plays(
    cfg: FrontConfig, db: Database, up: Callable[..., _Health]
) -> None:
    person = add(db)
    up(person)
    _log(cfg, person, _line("server.tx.stream_started", 3600))
    assert busy_reason(cfg, person, now=NOW) == "a stream is playing"
    _log(
        cfg,
        person,
        _line("server.tx.stream_started", 3600),
        _line("server.tx.stream_ended", 1200),
    )
    assert busy_reason(cfg, person, now=NOW) is None


def test_a_stream_started_long_ago_in_a_big_log_still_plays(
    cfg: FrontConfig, db: Database, up: Callable[..., _Health]
) -> None:
    """Grandpa's deploy reads the whole run log; his largest was 6 MB."""
    person = add(db)
    up(person)
    filler = json.dumps(
        {"event": "server.rx.audio", "timestamp": NOW.isoformat(), "pad": "x" * 200}
    )
    _log(cfg, person, _line("server.tx.stream_started", 7200), *([filler] * 40_000))
    assert log_path(cfg, person.id).stat().st_size > 8 * 1024 * 1024
    assert busy_reason(cfg, person, now=NOW) == "a stream is playing"


def test_busy_while_something_waits_to_be_heard(
    cfg: FrontConfig, db: Database, up: Callable[..., _Health]
) -> None:
    person = add(db)
    # A tester's Huxley wants the connect secret on /health too.
    h = up(person, waiting=2)
    reason = busy_reason(cfg, person, now=NOW)
    assert reason == "2 announcement(s) waiting to be heard"
    assert h.calls == [person.connect_secret]
    # A Huxley that asks no secret (none in its env files): no header sent.
    _secret_file(cfg, person, None)
    busy_reason(cfg, person, now=NOW)
    assert h.calls[-1] is None


def test_a_huxley_that_isnt_running_is_idle(cfg: FrontConfig, db: Database) -> None:
    """Nothing to cut; and a run that died mid-stream isn't playing forever."""
    person = add(db)
    _log(cfg, person, _line("coord.ptt_start", 5), _line("server.tx.stream_started", 4))
    result = check(cfg, person, now=NOW)
    assert result.busy is None
    assert result.note == NOT_RUNNING


def test_a_refused_health_still_asks_the_log_and_says_so(
    cfg: FrontConfig, db: Database, up: Callable[..., _Health]
) -> None:
    """A 401 (their secret changed since it started): waiting unknown."""
    person = add(db)
    up(person, waiting=5, secret="another")
    _secret_file(cfg, person, person.connect_secret)  # rendered since it started
    _log(cfg, person, _line("coord.ptt_start", 600))
    result = check(cfg, person, now=NOW)
    assert result.busy is None
    assert result.note == "/health answered 401"
    _log(cfg, person, _line("coord.ptt_start", 10))
    assert check(cfg, person, now=NOW).busy == "pressed or spoke 10 s ago"


def _config(cfg: FrontConfig, tmp_path: Path) -> Path:
    path = tmp_path / "front.toml"
    path.write_text(
        "\n".join(
            [
                f'db_path = "{cfg.db_path}"',
                f'people_root = "{cfg.people_root}"',
                f'repo_root = "{cfg.repo_root}"',
                f'stable_root = "{cfg.stable_root}"',
                "systemctl = false",
            ]
        )
    )
    return path


def _pressed(cfg: FrontConfig, person: Person, ago_s: float = 20) -> None:
    path = log_path(cfg, person.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    moment = (datetime.now(UTC) - timedelta(seconds=ago_s)).isoformat()
    path.write_text(json.dumps({"event": "coord.ptt_start", "timestamp": moment}) + "\n")


def _stable(cfg: FrontConfig, person: Person) -> None:
    """On the stable ring, with the personas it needs named; the stable
    checkout holds the same personas as the front's, for the test."""
    stable = cfg.stable_root / "server" / "personas"
    if not stable.exists():
        shutil.copytree(cfg.personas_dir, stable)
    settings_path(cfg, person.id).parent.mkdir(parents=True, exist_ok=True)
    settings_path(cfg, person.id).write_text("ring: stable\npersonas: [chief]\npersona: chief\n")


def test_cli_busy_by_ring(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    up: Callable[..., _Health],
    capsys: pytest.CaptureFixture[str],
) -> None:
    tester = add(db, name="Owen")
    home = add(db, name="Ana")
    _stable(cfg, home)
    for person in (tester, home):
        up(person)
        _pressed(cfg, person)
    config = str(_config(cfg, tmp_path))
    db.close()
    assert main(["--config", config, "busy", "--ring", "edge"]) == 3
    out = capsys.readouterr().out
    assert f"{tester.id}: busy, pressed or spoke" in out
    assert home.id not in out
    log_path(cfg, tester.id).write_text("")
    assert main(["--config", config, "busy", "--ring", "edge", "-v"]) == 0
    assert f"{tester.id}: idle" in capsys.readouterr().out
    assert main(["--config", config, "busy", "--ring", "stable"]) == 3


def test_one_bad_person_file_stops_the_wait_not_the_others(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    up: Callable[..., _Health],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The critic's case: alex pressed just now, a revoked person's file
    doesn't read. Before: exit 2, and the deploy went ahead."""
    alex = add(db, name="Alex")
    up(alex)
    _pressed(cfg, alex, 0)
    gone = add(db, name="Bo")
    settings_path(cfg, gone.id).parent.mkdir(parents=True, exist_ok=True)
    settings_path(cfg, gone.id).write_text("ring: canary\n")
    config = str(_config(cfg, tmp_path))
    db.close()
    # Bo active: can't tell their ring, so the deploy stops (exit 4),
    # still naming Alex as busy.
    assert main(["--config", config, "busy", "--ring", "edge"]) == 4
    out = capsys.readouterr().out
    assert "person file doesn't read" in out and "ring must be" in out
    assert "alex: busy" in out
    # Bo revoked: their file is never read; Alex is busy, the deploy waits.
    again = Database(cfg.db_path)
    again.revoke(gone.id)
    again.close()
    assert main(["--config", config, "busy", "--ring", "edge"]) == 3
    assert "doesn't read" not in capsys.readouterr().out


def test_render_skips_a_bad_person_file_and_says_so(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good = add(db, name="Owen")
    bad = add(db, name="Bea")
    settings_path(cfg, bad.id).parent.mkdir(parents=True, exist_ok=True)
    settings_path(cfg, bad.id).write_text("class: grandpa\n")
    config = str(_config(cfg, tmp_path))
    db.close()
    assert main(["--config", config, "render", "--ring", "edge"]) == 4
    captured = capsys.readouterr()
    assert f"rendered {good.id}" in captured.out
    assert "not rendered" in captured.err and "class must be" in captured.err


def test_a_stable_person_names_their_personas(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    settings_path(cfg, person.id).parent.mkdir(parents=True, exist_ok=True)
    settings_path(cfg, person.id).write_text("ring: stable\n")
    with pytest.raises(PersonFileError, match="names their personas"):
        render_person(cfg, person)


def test_render_by_ring(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tester = add(db, name="Owen")
    other = add(db, name="Bea")
    render_person(cfg, other)
    _stable(cfg, other)
    config = str(_config(cfg, tmp_path))
    db.close()
    assert main(["--config", config, "render", "--ring", "edge"]) == 0
    out = capsys.readouterr().out
    assert f"rendered {tester.id}" in out
    assert other.id not in out


def test_restart_when_idle_waits_for_each(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    up: Callable[..., _Health],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The idle one restarts at once; the busy one once their call ends."""
    idle_one = add(db, name="Owen")
    busy_one = add(db, name="Bea")
    for person in (idle_one, busy_one):
        up(person)
    _pressed(cfg, busy_one, 5)
    restarted: list[str] = []
    monkeypatch.setattr(cli.Units, "restart", lambda self, pid: restarted.append(pid) or 0)
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        log_path(cfg, busy_one.id).write_text("")  # their call ended meanwhile

    monkeypatch.setattr(cli.time, "sleep", sleep)
    config = str(_config(cfg, tmp_path))
    db.close()
    assert main(["--config", config, "render", "--restart", "--when-idle", "--wait", "1"]) == 0
    assert restarted == [idle_one.id, busy_one.id]
    assert len(sleeps) == 1
    out = capsys.readouterr().out
    assert f"{busy_one.id}: waiting, pressed or spoke" in out


def test_restart_when_idle_gives_up_and_says_how_to_finish(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    up: Callable[..., _Health],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person = add(db, name="Bea")
    up(person)
    _pressed(cfg, person, 5)
    restarted: list[str] = []
    monkeypatch.setattr(cli.Units, "restart", lambda self, pid: restarted.append(pid) or 0)
    config = str(_config(cfg, tmp_path))
    db.close()
    assert main(["--config", config, "render", "--restart", "--when-idle", "--wait", "0"]) == 3
    assert restarted == []
    assert "rendered, not restarted" in capsys.readouterr().out


def test_busy_wait_asks_again_until_nobody_is(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    up: Callable[..., _Health],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person = add(db, name="Bea")
    up(person)
    _pressed(cfg, person, 5)
    monkeypatch.setattr(cli.time, "sleep", lambda s: log_path(cfg, person.id).write_text(""))
    config = str(_config(cfg, tmp_path))
    db.close()
    assert main(["--config", config, "busy", "--wait", "1"]) == 0
    out = capsys.readouterr().out
    assert "waiting until nobody is using their Huxley" in out and "nobody busy now" in out
