"""T1.66 step 3: the scripts that operate a Huxley take a person.
`huxley-users where` says where anyone's Huxley is (theirs or one
running elsewhere), `admin` and `health` ask it with its secrets, and
each person can have their own Spotify Soloist."""

from __future__ import annotations

import io
import json
import subprocess
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

import pytest
import yaml

from huxley_front import ops
from huxley_front.cli import main
from huxley_front.db import ELSEWHERE, Database
from huxley_front.people import person_dir, render_into, settings_path
from huxley_front.person_file import PersonFileError, PersonSettings, load_settings
from tests.conftest import add

if TYPE_CHECKING:
    from collections.abc import Iterator

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person

REPO = Path(__file__).resolve().parents[3]
TOKEN = "tok-admin-123"
SECRET = "wifi addhex 4d6952656421 70 61$ss'w\"rd later"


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


def _file(cfg: FrontConfig, person: Person, text: str) -> None:
    path = settings_path(cfg, person.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _stdin(text: str) -> io.TextIOWrapper:
    return io.TextIOWrapper(io.BytesIO(text.encode()), encoding="utf-8")


def _eval(shell: str, name: str) -> str:
    """What a script sees after `eval "$(huxley-users where ...)"`."""
    done = subprocess.run(
        ["/bin/sh", "-c", f'eval "$1"; printf %s "${name}"', "sh", shell],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


# -- where --------------------------------------------------------------------


def test_where_for_a_tester(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    here = ops.where(cfg, person, PersonSettings())
    root = person_dir(cfg, person.id)
    assert here.dir == root
    assert here.checkout == cfg.repo_root
    assert here.unit == f"huxley-person@{person.id}.service"
    assert here.env_files == (root / "huxley.env", root / "secrets.env")
    assert here.data == root / "personas" / cfg.default_persona / "data"
    assert here.soloist is None  # no persona of theirs has Spotify
    assert _eval(here.shell(), "SOLOIST_CONTAINER") == ""
    assert _eval(here.shell(), "UNIT") == here.unit
    assert _eval(here.shell(), "PYTHON") == str(cfg.repo_root / ".venv" / "bin" / "python")


def test_where_for_a_household_person_on_the_stable_ring(cfg: FrontConfig, db: Database) -> None:
    person = add(db)
    _file(cfg, person, "class: household\npersonas: [abuelos]\npersona: abuelos\n")
    here = ops.where(cfg, person, load_settings(settings_path(cfg, person.id)))
    assert here.checkout == cfg.stable_root
    assert here.persona == "abuelos"
    assert here.data == person_dir(cfg, person.id) / "personas" / "abuelos" / "data"


def test_where_for_someone_whose_huxley_runs_elsewhere(cfg: FrontConfig, db: Database) -> None:
    """Grandpa today: everything from his server's own directory, found
    through the logs link `adopt` made, and the unit systemd runs there."""
    checkout = cfg.people_root.parent / "their-checkout"
    (checkout / ".git").mkdir(parents=True)
    runtime = checkout / "server" / "runtime"
    (runtime / "logs").mkdir(parents=True)
    (runtime / "logs" / "huxley.log").write_text("")
    # Read as his server reads it (python-dotenv): quotes, `export`, comments.
    (runtime / ".env").write_text(
        "export HUXLEY_PERSONA='abuelos'  # his\nHUXLEY_ADMIN_TOKEN=x # set 2026-10-13\n"
    )
    persona = checkout / "server" / "personas" / "abuelos"
    persona.mkdir(parents=True)
    (persona / "persona.yaml").write_text("skills:\n  spotify:\n    market: CO\n  system: {}\n")
    config = _config(cfg, cfg.people_root.parent)
    db.close()
    assert (
        main(
            [
                "--config",
                config,
                "adopt",
                "grandpa",
                "--name",
                "Grandpa",
                "--logs",
                str(runtime / "logs"),
                "--port",
                "8765",
                "--timezone",
                "America/Bogota",
            ]
        )
        == 0
    )
    again = Database(cfg.db_path)
    person = again.person("grandpa")
    again.close()
    assert person is not None
    seen: list[Path] = []

    def unit_in(directory: Path) -> str | None:
        seen.append(directory)
        return "huxley.service"

    here = ops.where(cfg, person, PersonSettings(), find_unit=unit_in)
    assert here.dir == runtime.resolve()
    assert here.checkout == checkout.resolve()
    assert here.env_files == (runtime.resolve() / ".env",)
    assert here.persona == "abuelos"
    assert here.data == (checkout / "server" / "personas" / "abuelos" / "data").resolve()
    assert here.logs == (runtime / "logs").resolve()
    assert here.firmware == runtime.resolve() / "firmware"
    assert here.unit == "huxley.service" and seen == [runtime.resolve()]
    assert here.port == 8765 and here.timezone == "America/Bogota"
    # His Soloist as his persona has it: the skill's defaults, its first name.
    assert here.soloist == ops.Soloist("huxley-soloist", 9090, 4712, "abuelos")
    assert _eval(here.shell(), "SOLOIST_DATA") == str(here.data / "soloist")
    assert ops.their_env(cfg, person)["HUXLEY_ADMIN_TOKEN"] == "x"


def test_unit_in_reads_systemd(monkeypatch: pytest.MonkeyPatch) -> None:
    # As systemd prints it: WorkingDirectory first; `!` for a `-` path.
    out = (
        "WorkingDirectory=/home/m/huxley/server/runtime\nId=huxley.service\n\n"
        "WorkingDirectory=!/home/m/huxley-front\nId=huxley-front.service\n\n"
        "WorkingDirectory=\nId=other.service\n"
    )

    def run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    monkeypatch.setattr(ops.subprocess, "run", run)
    assert ops.unit_in(Path("/home/m/huxley/server/runtime")) == "huxley.service"
    assert ops.unit_in(Path("/nowhere")) is None
    twice = out + "\nWorkingDirectory=/home/m/huxley-front\nId=again.service\n"
    monkeypatch.setattr(
        ops.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=twice, stderr=""),
    )
    assert ops.unit_in(Path("/home/m/huxley-front")) is None  # two: not a guess


# -- one Soloist per person -----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("spotify: {ws: 9091}\n", "takes ws and pcm"),
        ("spotify: {ws: 9091, pcm: 9091}\n", "two different ports"),
        ("spotify: {ws: 80, pcm: 4713}\n", "two different ports"),
        ("spotify: {ws: '9091', pcm: 4713}\n", "two different ports"),
    ],
)
def test_spotify_ports_are_checked(tmp_path: Path, text: str, error: str) -> None:
    path = tmp_path / "person.yaml"
    path.write_text(text)
    with pytest.raises(PersonFileError, match=error):
        load_settings(path)


def test_their_ports_reach_the_spotify_skill(
    cfg: FrontConfig, db: Database, tmp_path: Path
) -> None:
    stable = cfg.stable_root / "server" / "personas"
    (stable / "abuelos").mkdir(parents=True)
    (stable / "_shared").mkdir()
    raw = yaml.safe_load((REPO / "server" / "personas" / "abuelos" / "persona.yaml").read_text())
    (stable / "abuelos" / "persona.yaml").write_text(yaml.safe_dump(raw))
    person = add(db)
    _file(
        cfg,
        person,
        "class: household\npersonas: [abuelos]\npersona: abuelos\nspotify: {ws: 9091, pcm: 4713}\n",
    )
    settings = load_settings(settings_path(cfg, person.id))
    root = render_into(cfg, person, settings, tmp_path / "out")
    spotify = yaml.safe_load((root / "personas" / "abuelos" / "persona.yaml").read_text())[
        "skills"
    ]["spotify"]
    assert spotify["soloist_ws"] == "ws://127.0.0.1:9091"
    assert spotify["pcm"] == "127.0.0.1:4713"
    assert spotify["market"] == raw["skills"]["spotify"]["market"]  # the rest as written
    soloist = ops.soloist_of(person.id, [root / "personas" / "abuelos" / "persona.yaml"])
    assert soloist == ops.Soloist(f"huxley-soloist-{person.id}", 9091, 4713, "abuelos")
    # A tester persona without the skill gets nothing from the block.
    tester = add(db, name="Owen")
    _file(cfg, tester, "spotify: {ws: 9093, pcm: 4715}\n")
    out = render_into(
        cfg, tester, load_settings(settings_path(cfg, tester.id)), tmp_path / "tester"
    )
    for persona in (out / "personas").glob("*/persona.yaml"):
        assert "spotify" not in (yaml.safe_load(persona.read_text()).get("skills") or {})


def _spotify_persona(cfg: FrontConfig, person: Person, ws: int, pcm: int) -> None:
    """A persona of theirs, as rendered, with the Spotify skill on these ports."""
    path = person_dir(cfg, person.id) / "personas" / "abuelos" / "persona.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"skills:\n  spotify:\n    soloist_ws: ws://127.0.0.1:{ws}\n    pcm: 127.0.0.1:{pcm}\n"
    )


def test_two_soloists_on_the_same_ports_are_refused(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    one = add(db, name="Ana")
    two = add(db, name="Bea")
    add(db, name="Cy")  # no Spotify: no Soloist, no clash
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "where", one.id, "--soloist"]) == 2
    assert "no persona of theirs has the Spotify skill" in capsys.readouterr().err
    _spotify_persona(cfg, one, 9090, 4712)
    assert main(["--config", config, "where", one.id, "--soloist"]) == 0
    out = capsys.readouterr().out
    assert "SOLOIST_CONTAINER=huxley-soloist\n" in out
    # Its data is its own persona's, whichever persona they start with.
    abuelos = person_dir(cfg, one.id) / "personas" / "abuelos" / "data"
    assert f"SOLOIST_DATA={abuelos / 'soloist'}\n" in out
    assert f"SOLOIST_SECRETS={abuelos / 'secrets' / 'spotify' / 'values.json'}\n" in out
    assert f"DATA={person_dir(cfg, one.id) / 'personas' / cfg.default_persona / 'data'}\n" in out
    _spotify_persona(cfg, two, 9091, 4712)  # pcm clashes
    assert main(["--config", config, "where", one.id, "--soloist"]) == 2
    assert "clashes with" in capsys.readouterr().err
    _spotify_persona(cfg, two, 9091, 4713)
    assert main(["--config", config, "where", two.id, "--soloist"]) == 0
    assert f"SOLOIST_CONTAINER=huxley-soloist-{two.id}\n" in capsys.readouterr().out


def test_where_never_guesses_their_persona(cfg: FrontConfig, db: Database) -> None:
    """Elsewhere without HUXLEY_PERSONA, their runtime picks one itself:
    `where` refuses rather than name a data folder (or a Soloist) that
    might not be theirs."""
    runtime = cfg.people_root.parent / "elsewhere" / "server" / "runtime"
    (runtime / "logs").mkdir(parents=True)
    (runtime.parent / "personas" / "abuelos").mkdir(parents=True)
    (runtime / ".env").write_text("HUXLEY_ADMIN_TOKEN=x\n")
    person = add(db)
    root = person_dir(cfg, person.id)
    root.mkdir(parents=True, exist_ok=True)
    (root / "logs").symlink_to(runtime / "logs")
    gone = replace(person, status=ELSEWHERE)
    with pytest.raises(ops.OpsError, match="no HUXLEY_PERSONA"):
        ops.where(cfg, gone, PersonSettings(), find_unit=lambda _d: None)


def test_a_persona_file_that_doesnt_read_is_never_no_soloist(tmp_path: Path) -> None:
    bad = tmp_path / "abuelos" / "persona.yaml"
    bad.parent.mkdir()
    bad.write_bytes(b"skills: {spotify: \xff\xfe")
    with pytest.raises(ops.OpsError, match="doesn't read"):
        ops.soloist_of("ana", [bad])
    with pytest.raises(ops.OpsError, match="doesn't read"):
        ops.soloist_of("ana", [tmp_path / "missing" / "persona.yaml"])


def test_busy_stops_a_deploy_when_env_files_dont_read(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    person = add(db)
    root = person_dir(cfg, person.id)
    root.mkdir(parents=True, exist_ok=True)
    (root / "secrets.env").write_bytes(b"HUXLEY_CONNECT_SECRET=\xff\n")
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "busy", person.id]) == 4  # EXIT_UNREADABLE
    assert "env files don't read" in capsys.readouterr().out


# -- admin and health -----------------------------------------------------------


class _Stub(BaseHTTPRequestHandler):
    seen: list[dict[str, Any]]

    def do_GET(self) -> None:
        url = urlparse(self.path)
        type(self).seen.append(
            {
                "path": url.path,
                "query": parse_qs(url.query, keep_blank_values=True),
                "token": self.headers.get("X-Huxley-Admin"),
                "secret": self.headers.get("X-Huxley-Connect-Secret"),
            }
        )
        body = b'{"ok": true, "telegram": "ok"}'
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def huxley(db: Database) -> Iterator[tuple[Person, list[dict[str, Any]]]]:
    """A person and their Huxley: a stub on their port that records asks."""
    person = add(db)
    handler = type("Handler", (_Stub,), {"seen": []})
    server = ThreadingHTTPServer(("127.0.0.1", person.port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield person, handler.seen
    server.shutdown()
    server.server_close()


def _token(cfg: FrontConfig, person: Person, *, token: bool = True) -> None:
    """Their env files as the front renders them: the admin token and the
    connect secret their Huxley asks for."""
    root = person_dir(cfg, person.id)
    root.mkdir(parents=True, exist_ok=True)
    (root / "huxley.env").write_text("HUXLEY_SERVER_PORT=1\n")
    lines = [f"HUXLEY_CONNECT_SECRET={person.connect_secret}"]
    if token:
        lines.append(f"HUXLEY_ADMIN_TOKEN={TOKEN}")
    (root / "secrets.env").write_text("\n".join(lines) + "\n")


def test_admin_sends_the_token_and_secret_in_headers(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, seen = huxley
    _token(cfg, person)
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "admin", person.id, "dev-cmd", "line=info"]) == 0
    assert seen == [
        {
            "path": "/admin/dev-cmd",
            "query": {"line": ["info"]},
            "token": TOKEN,
            "secret": person.connect_secret,
        }
    ]
    assert TOKEN not in capsys.readouterr().out


def test_admin_takes_one_value_from_stdin(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person, seen = huxley
    _token(cfg, person)
    config = _config(cfg, tmp_path)
    db.close()
    monkeypatch.setattr("sys.stdin", _stdin(SECRET + "\n"))  # its newline isn't part of it
    code = main(["--config", config, "admin", person.id, "dev-cmd", "line@-", "timeout_s=40"])
    assert code == 0
    assert seen[0]["query"] == {"line": [SECRET], "timeout_s": ["40"]}


@pytest.mark.parametrize(
    "args",
    [
        ["dev-cmd", "line@-", "other@-"],  # two stdin values
        ["dev-cmd", "line@/etc/passwd"],  # a file, never
        ["dev-cmd", "../x@-"],  # not a plain key
        ["dev-cmd", "@-"],  # no key
        ["dev-cmd", "line"],  # not key=value
        ["../firmware"],  # not a route
    ],
)
def test_refused_arguments_send_nothing(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
) -> None:
    person, seen = huxley
    _token(cfg, person)
    config = _config(cfg, tmp_path)
    db.close()
    monkeypatch.setattr("sys.stdin", _stdin("x\n"))
    assert main(["--config", config, "admin", person.id, *args]) == 2
    assert seen == []


def test_admin_without_a_token_or_a_stdin_line_sends_nothing(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, seen = huxley
    _token(cfg, person, token=False)
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "admin", person.id, "firmware"]) == 2
    assert "no HUXLEY_ADMIN_TOKEN" in capsys.readouterr().err
    _token(cfg, person)
    monkeypatch.setattr("sys.stdin", _stdin(""))
    assert main(["--config", config, "admin", person.id, "dev-cmd", "line@-"]) == 2
    assert "nothing on stdin" in capsys.readouterr().err
    assert seen == []


def test_health_asks_with_their_secret(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, seen = huxley
    _token(cfg, person, token=False)
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "health", person.id]) == 0
    assert json.loads(capsys.readouterr().out)["telegram"] == "ok"
    assert seen[0]["path"] == "/health" and seen[0]["secret"] == person.connect_secret


def test_health_of_a_huxley_that_isnt_running(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    person = add(db)
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "health", person.id]) == 2
    assert f"no answer on port {person.port}" in capsys.readouterr().err


def _soloist_script(
    tmp_path: Path, *args: str, busy: bool = False
) -> subprocess.CompletedProcess[str]:
    """scripts/pi/soloist.sh with a stand-in huxley-users (and no docker:
    the real run's last step needs a checkout this one lacks)."""
    data = tmp_path / "personas" / "abuelos" / "data"
    (data / "secrets" / "spotify").mkdir(parents=True, exist_ok=True)
    (data / "secrets" / "spotify" / "values.json").write_text('{"soloist_api_key": "k-123"}')
    here = ops.Where(
        person="ana",
        status="active",
        port=1,
        timezone=None,
        dir=tmp_path,
        checkout=tmp_path / "no-checkout",
        env_files=(),
        persona="abuelos",
        data=data,
        logs=tmp_path,
        firmware=tmp_path,
        unit=None,
        soloist=ops.Soloist("huxley-soloist-ana", 9091, 4713, "abuelos"),
    )
    shim = tmp_path / "huxley-users"
    shim.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {tmp_path / "calls"}\n'
        f"case $1 in where) cat <<'EOF'\n{here.shell()}EOF\n;;\n"
        f"busy) {'echo ana: busy; exit 3' if busy else 'exit 0'} ;;\nesac\n"
    )
    shim.chmod(0o755)
    return subprocess.run(
        ["/bin/sh", str(REPO / "scripts" / "pi" / "soloist.sh"), *args],
        capture_output=True,
        text=True,
        env={"HUXLEY_USERS": str(shim), "PATH": "/usr/bin:/bin"},
        check=False,
    )


def test_soloist_script_names_their_container_and_never_the_key(tmp_path: Path) -> None:
    done = _soloist_script(tmp_path, "ana", "--dry-run")
    assert done.returncode == 0, done.stderr
    assert "huxley-soloist-ana on 127.0.0.1:9091 (control) and :4713 (audio)" in done.stdout
    assert "k-123" not in done.stdout + done.stderr
    assert (tmp_path / "calls").read_text() == "where ana --soloist\n"


def test_soloist_script_waits_for_them_and_takes_no_typo(tmp_path: Path) -> None:
    done = _soloist_script(tmp_path, "ana", busy=True)
    assert done.returncode == 3
    assert "not now" in done.stderr
    assert (tmp_path / "calls").read_text().splitlines() == ["where ana --soloist", "busy ana"]
    assert _soloist_script(tmp_path, "ana", "--dryrun").returncode == 2  # never a real restart
    assert _soloist_script(tmp_path, "Ana;x").returncode == 2
