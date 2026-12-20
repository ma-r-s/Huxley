"""T1.66 plan v3, step 4: one person, all of it (`show`), and the verbs
that act on them (`restart`, `logs`)."""

from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

import pytest

from huxley_front.cli import main
from huxley_front.people import log_path, person_dir, settings_path
from tests.conftest import add

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person


def _config(cfg: FrontConfig, tmp_path: Path) -> str:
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
    return str(path)


def _secrets(cfg: FrontConfig, person: Person) -> None:
    root = person_dir(cfg, person.id)
    root.mkdir(parents=True, exist_ok=True)
    (root / "secrets.env").write_text(f"HUXLEY_CONNECT_SECRET={person.connect_secret}\n")


# More of their /health, for one test (reset by the `running` fixture).
EXTRA: dict[str, object] = {}


@pytest.fixture
def running(db: Database, cfg: FrontConfig) -> Iterator[Person]:
    """A tester whose Huxley answers /health, only with their secret."""
    person = add(db)
    _secrets(cfg, person)
    EXTRA.clear()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.headers.get("X-Huxley-Connect-Secret") != person.connect_secret:
                self.send_response(401)
                self.end_headers()
                return
            body = {"ok": True, "commit": "abc1234", "persona": "chief", "uptime_s": 4000, **EXTRA}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", person.port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield person
    server.shutdown()
    server.server_close()


def test_show_one_person_all_of_it(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    running: Person,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "show", running.id, "--json"]) == 0
    view = json.loads(capsys.readouterr().out)
    assert view["status"] == "active" and view["port"] == running.port
    assert view["health"] == {
        "status": 200,
        "commit": "abc1234",
        "persona": "chief",
        "uptime_s": 4000,
        "ok": True,
    }
    assert view["busy"] is None
    assert view["settings"]["ring"] == "edge" and view["settings"]["connect_secret"] is True
    assert view["unit"]["name"] == f"huxley-person@{running.id}.service"
    assert view["soloist"] is None and view["problems"] == []
    assert main(["--config", config, "show", running.id]) == 0
    text = capsys.readouterr().out
    assert "abc1234" in text and "up 1 h 6 min" in text and "persona chief" in text
    assert "now       idle" in text and "problems  none" in text
    assert running.connect_secret not in text  # never a secret


def test_show_says_what_is_wrong(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    person = add(db)  # nothing listens on their port
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "show", person.id, "--json"]) == 1
    view = json.loads(capsys.readouterr().out)
    assert any(p.startswith("/health: no answer") for p in view["problems"])
    settings_path(cfg, person.id).parent.mkdir(parents=True, exist_ok=True)
    settings_path(cfg, person.id).write_text("ring: sideways\n")
    assert main(["--config", config, "show", person.id, "--json"]) == 1
    view = json.loads(capsys.readouterr().out)
    assert view["problems"][0].startswith("person file doesn't read")
    assert "spend" in view  # what the database knows still shows


def test_show_spots_a_secret_changed_since_it_started(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    running: Person,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (person_dir(cfg, running.id) / "secrets.env").write_text("HUXLEY_CONNECT_SECRET=newer\n")
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "show", running.id, "--json"]) == 1
    assert "refused the connect secret" in " ".join(
        json.loads(capsys.readouterr().out)["problems"]
    )


def test_restart_waits_for_them_and_never_reaches_elsewhere(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    person = add(db)  # not running: idle, so it restarts at once
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "restart", person.id]) == 0
    assert f"rendered {person.id} and restarted" in capsys.readouterr().out


def test_logs_one_readable_line_per_event(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    person = db.update_person(add(db).id, timezone="America/Bogota")
    log = log_path(cfg, person.id)
    log.parent.mkdir(parents=True, exist_ok=True)
    events = [
        {"event": "coord.ptt_start", "level": "info", "timestamp": "2026-12-10T01:02:03Z"},
        {
            "event": "cost.response_done",
            "level": "info",
            "timestamp": "2026-12-10T01:02:09Z",
            "cost_usd": 0.01,
            "turn": None,
        },
    ]
    log.write_text("cut line\n" + "\n".join(json.dumps(e) for e in events) + "\n")
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "logs", person.id, "-n", "2"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "20:02:03 info    coord.ptt_start",  # their clock (Bogota, UTC-5)
        "20:02:09 info    cost.response_done cost_usd=0.01",
    ]
    assert main(["--config", config, "logs", person.id, "-n", "1", "--raw"]) == 0
    assert json.loads(capsys.readouterr().out)["event"] == "cost.response_done"


def test_show_says_openai_refuses_and_ignores_their_own_skill_saves(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    running: Person,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A newcomer's `show` said "problems none" while every press failed on
    a wrong key, and "pending" after skills they changed in the app, which
    were already live (T1.69)."""
    EXTRA["problem"] = "key"
    old = time.time() - 5000  # rendered before it started
    os.utime(person_dir(cfg, running.id) / "secrets.env", (old, old))
    persona = person_dir(cfg, running.id) / "personas" / "chief" / "persona.yaml"
    persona.parent.mkdir(parents=True)
    persona.write_text("skills: {radio: {}}\n")  # their Huxley wrote it just now
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "show", running.id, "--json"]) == 1
    view = json.loads(capsys.readouterr().out)
    assert view["problems"] == ["OpenAI refuses the key: huxley-users key"]
    assert view["pending"] is None


def test_show_says_openai_refuses_their_setup(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    running: Person,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T1.75: a setting, a tool or the model OpenAI refuses; their app
    says so, and so does `show`."""
    EXTRA["problem"] = "config"
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "show", running.id, "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["problems"] == [
        "OpenAI refuses the setup (a setting, a tool or the model): "
        "see session.config_rejected in their log"
    ]
