"""T1.66 step 2: a deploy waits until nobody is using their Huxley, for
anyone, with grandpa's three questions (deploy-remote.sh busy())."""

from __future__ import annotations

import json
import shutil
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

import pytest

from huxley_front.cli import main
from huxley_front.idle import busy_reason
from huxley_front.people import log_path, render_person, settings_path
from huxley_front.person_file import PersonSettings
from tests.conftest import add

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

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


def test_idle_when_nothing_happened(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    _log(cfg, person, _line("coord.ptt_start", 600), _line("server.tx.stream_ended", 500))
    assert busy_reason(cfg, person, PersonSettings(), now=NOW) is None


@pytest.mark.parametrize(
    "event", ["coord.ptt_start", "server.tx.model_speaking", "server.tx.stream_started"]
)
def test_busy_after_recent_activity(cfg: FrontConfig, db: Database, event: str) -> None:
    person = add(db)
    _log(cfg, person, _line(event, 42))
    assert busy_reason(cfg, person, PersonSettings(), now=NOW) == "pressed or spoke 42 s ago"


def test_busy_while_a_stream_plays(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    _log(cfg, person, _line("server.tx.stream_started", 3600))
    assert busy_reason(cfg, person, PersonSettings(), now=NOW) == "a stream is playing"
    _log(
        cfg,
        person,
        _line("server.tx.stream_started", 3600),
        _line("server.tx.stream_ended", 1200),
    )
    assert busy_reason(cfg, person, PersonSettings(), now=NOW) is None


def test_a_stream_started_long_ago_in_a_big_log_still_plays(
    cfg: FrontConfig, db: Database
) -> None:
    """Grandpa's deploy reads the whole run log; his largest was 6 MB."""
    person = add(db)
    filler = json.dumps(
        {"event": "server.rx.audio", "timestamp": NOW.isoformat(), "pad": "x" * 200}
    )
    _log(cfg, person, _line("server.tx.stream_started", 7200), *([filler] * 40_000))
    assert log_path(cfg, person.id).stat().st_size > 8 * 1024 * 1024
    assert busy_reason(cfg, person, PersonSettings(), now=NOW) == "a stream is playing"


def test_busy_while_something_waits_to_be_heard(
    cfg: FrontConfig, db: Database, health: list[_Health]
) -> None:
    person = add(db)
    # A tester's Huxley wants the connect secret on /health too.
    h = _Health(person.port, waiting=2, secret=person.connect_secret)
    health.append(h)
    reason = busy_reason(cfg, person, PersonSettings(), now=NOW)
    assert reason == "2 announcement(s) waiting to be heard"
    assert h.calls == [person.connect_secret]
    # A household person without a secret: no header sent.
    busy_reason(cfg, person, PersonSettings(klass="household"), now=NOW)
    assert h.calls[-1] is None


def test_a_huxley_that_doesnt_answer_is_idle(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    assert busy_reason(cfg, person, PersonSettings(), now=NOW) is None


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


def test_cli_busy_by_ring(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tester = add(db, name="Owen")
    home = add(db, name="Ana")
    settings_path(cfg, home.id).parent.mkdir(parents=True, exist_ok=True)
    settings_path(cfg, home.id).write_text("ring: stable\n")
    now = datetime.now(UTC)
    for person in (tester, home):
        path = log_path(cfg, person.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        moment = (now - timedelta(seconds=20)).isoformat()
        path.write_text(json.dumps({"event": "coord.ptt_start", "timestamp": moment}) + "\n")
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


def test_render_by_ring(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tester = add(db, name="Owen")
    other = add(db, name="Bea")
    render_person(cfg, other)
    # Bea moves to the stable ring (the same personas there, for the test).
    stable = cfg.stable_root / "server" / "personas"
    stable.parent.mkdir(parents=True)
    shutil.copytree(cfg.personas_dir, stable)
    settings_path(cfg, other.id).write_text("ring: stable\n")
    config = str(_config(cfg, tmp_path))
    db.close()
    assert main(["--config", config, "render", "--ring", "edge"]) == 0
    out = capsys.readouterr().out
    assert f"rendered {tester.id}" in out
    assert other.id not in out
