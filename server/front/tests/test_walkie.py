"""T1.66 plan v3, step 4: what reaches a walkie (`console`, `firmware`,
`wifi`) and a person's Spotify (`spotify`), as verbs of huxley-users.
These were shell scripts; their tests moved here with them."""

from __future__ import annotations

import io
import json
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

import pytest

from huxley_front import walkie
from huxley_front.cli import _follow_wifi, main
from huxley_front.people import person_dir
from tests.conftest import add

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Database, Person

TOKEN = "tok-admin-123"
PASSWORD = "p@ss 'w\"rd$1"
STATUS = {
    "offer": None,
    "manifest": None,
    "files": [{"name": "1.2.3.bin", "bytes": 9}, {"name": "1.2.3.elf", "bytes": 9}],
    "token_configured": True,
    "walkie": {
        "connected": True,
        "version": "1.2.3",
        "slot": "ota_0",
        "slot_state": "valid",
        "hello_at": "2026-12-09T22:00:00+00:00",
    },
    "pending": None,
}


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


def _stdin(data: bytes) -> io.TextIOWrapper:
    return io.TextIOWrapper(io.BytesIO(data), encoding="utf-8")


@pytest.fixture
def huxley(db: Database, cfg: FrontConfig) -> Iterator[tuple[Person, list[dict[str, Any]]]]:
    """A person, their env files, and their Huxley: a stub that records
    each admin ask and answers as the firmware routes do."""
    person = add(db)
    root = person_dir(cfg, person.id)
    root.mkdir(parents=True, exist_ok=True)
    (root / "huxley.env").write_text("HUXLEY_SERVER_PORT=1\n")
    (root / "secrets.env").write_text(
        f"HUXLEY_CONNECT_SECRET={person.connect_secret}\nHUXLEY_ADMIN_TOKEN={TOKEN}\n"
    )
    seen: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urlparse(self.path)
            query = parse_qs(url.query, keep_blank_values=True)
            seen.append(
                {
                    "path": url.path,
                    "query": query,
                    "token": self.headers.get("X-Huxley-Admin"),
                    "secret": self.headers.get("X-Huxley-Connect-Secret"),
                }
            )
            status, body = 200, {"ok": True, "answer": "queued"}
            if url.path == "/admin/firmware":
                body = STATUS
            elif url.path == "/admin/firmware-offer":
                if query.get("withdraw"):
                    body = {"offer": None, "withdrawn": {"version": "1.2.3"}}
                elif query.get("version") == ["9.9.9"]:
                    status, body = 404, {"error": "no image 9.9.9.bin"}
                else:
                    body = {"sent": False, "reason": "no_device_connected"}
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", person.port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield person, seen
    server.shutdown()
    server.server_close()


# -- console -------------------------------------------------------------------


def test_console_sends_a_line_and_a_secret_one_from_stdin(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "console", person.id, "wifi", "list"]) == 0
    assert seen[-1]["query"] == {"line": ["wifi list"]}
    assert seen[-1]["token"] == TOKEN and seen[-1]["secret"] == person.connect_secret
    monkeypatch.setattr("sys.stdin", _stdin(f"{PASSWORD}\n".encode()))
    assert main(["--config", config, "console", person.id, "-", "--timeout", "40"]) == 0
    assert seen[-1]["query"] == {"line": [PASSWORD], "timeout_s": ["40"]}
    out = capsys.readouterr().out
    assert "queued" in out and TOKEN not in out


# -- firmware ------------------------------------------------------------------


def _image(version: bytes = b"1.2.4") -> bytes:
    head = bytearray(0x100)
    head[0] = walkie.IMAGE_MAGIC
    head[0x30 : 0x30 + len(version)] = version
    return bytes(head)


def _tar(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def test_firmware_status_reads_like_a_sentence(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, _seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "firmware", person.id]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "walkie   connected · 1.2.3 (ota_0, valid) · last hello 2026-12-09T22:00:00+00:00",
        "offer    none",
        "builds   1.2.3",
    ]


def test_firmware_receive_names_the_build_after_its_version_and_offers_it(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    build = {walkie.IMAGE: _image(), walkie.ELF: b"\x7fELF debug"}
    monkeypatch.setattr("sys.stdin", _stdin(_tar(build)))
    assert main(["--config", config, "firmware", person.id, "receive", "--offer"]) == 0
    folder = person_dir(cfg, person.id) / "firmware"
    assert (folder / "1.2.4.bin").read_bytes() == build[walkie.IMAGE]
    assert (folder / "1.2.4.elf").read_bytes() == build[walkie.ELF]
    assert sorted(p.name for p in folder.iterdir()) == ["1.2.4.bin", "1.2.4.elf"]  # no temp left
    assert seen[-1]["query"] == {"version": ["1.2.4"]}
    assert "offered 1.2.4: it gets it at its next hello" in capsys.readouterr().out


@pytest.mark.parametrize(
    "files",
    [
        {walkie.IMAGE: _image()},  # no ELF
        {walkie.IMAGE: _image(), walkie.ELF: b"x", "../evil": b"x"},  # anything else
        {walkie.IMAGE: b"not an image" * 30, walkie.ELF: b"x"},
        {walkie.IMAGE: _image(b"../1"), walkie.ELF: b"x"},  # a version that isn't a name
    ],
)
def test_firmware_receive_writes_nothing_from_a_bad_build(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, bytes],
) -> None:
    person, seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    monkeypatch.setattr("sys.stdin", _stdin(_tar(files)))
    assert main(["--config", config, "firmware", person.id, "receive", "--offer"]) == 2
    assert not (person_dir(cfg, person.id) / "firmware").exists()
    assert seen == []


def test_firmware_offer_and_withdraw(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "firmware", person.id, "offer", "1.2.3", "--force"]) == 0
    assert seen[-1]["query"] == {"version": ["1.2.3"], "force": ["1"]}
    assert main(["--config", config, "firmware", person.id, "offer", "9.9.9"]) == 2
    assert "said 404: no image 9.9.9.bin" in capsys.readouterr().err
    assert main(["--config", config, "firmware", person.id, "offer"]) == 2  # which version?
    assert main(["--config", config, "firmware", person.id, "withdraw"]) == 0
    assert seen[-1]["query"] == {"withdraw": ["1"]}
    assert "withdrew 1.2.3" in capsys.readouterr().out


# -- Wi-Fi -----------------------------------------------------------------------


def test_wifi_add_sends_the_password_only_inside_the_line(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    monkeypatch.setattr("sys.stdin", _stdin(f"{PASSWORD}\n".encode()))
    args = ["wifi", person.id, "add", "Casa Ñ", "--password-stdin", "--yes", "--follow", "0"]
    assert main(["--config", config, *args]) == 0
    line = f"wifi addhex {'Casa Ñ'.encode().hex()} {PASSWORD.encode().hex()}"
    assert seen == [
        {
            "path": "/admin/dev-cmd",
            "query": {"line": [line], "timeout_s": ["20"]},
            "token": TOKEN,
            "secret": person.connect_secret,
        }
    ]
    assert PASSWORD not in capsys.readouterr().out
    mark = json.loads((person_dir(cfg, person.id) / "logs" / "bench.jsonl").read_text())
    assert mark["what"].startswith(f"huxley-users wifi {person.id} add")


@pytest.mark.parametrize(
    ("name", "password", "why"),
    [
        ("Casa", "short", "8 to 64"),
        ("Casa", "", "only joins networks with a password"),
        ("ñ" * 17, PASSWORD, "1 to 32 bytes"),
    ],
)
def test_wifi_add_refuses_what_wifi_cannot_have(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    password: str,
    why: str,
) -> None:
    person, seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    monkeypatch.setattr("sys.stdin", _stdin(f"{password}\n".encode()))
    args = ["wifi", person.id, "add", name, "--password-stdin", "--yes"]
    assert main(["--config", config, *args]) == 2
    assert why in capsys.readouterr().err
    assert seen == []


def test_wifi_add_in_their_daytime_needs_a_yes(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    monkeypatch.setattr("huxley_front.cli.daytime", lambda _tz, _now: True)
    monkeypatch.setattr("sys.stdin", _stdin(f"{PASSWORD}\n".encode()))  # no terminal to ask on
    assert main(["--config", config, "wifi", person.id, "add", "Casa", "--password-stdin"]) == 2
    assert "daytime there" in capsys.readouterr().err
    assert seen == []


def test_wifi_forget_and_list(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
) -> None:
    person, seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "wifi", person.id, "forget", "Old one"]) == 0
    assert seen[-1]["query"] == {"line": [f"wifi forget {b'Old one'.hex()}"]}
    assert main(["--config", config, "wifi", person.id, "list"]) == 0
    assert seen[-1]["query"] == {"line": ["wifi list"]}
    assert main(["--config", config, "wifi", person.id, "forget"]) == 2  # which network?


def test_wifi_follows_only_the_walkies_wifi_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log = tmp_path / "huxley.log"
    before = json.dumps({"event": "device.log", "line": "wifi.old"}) + "\n"
    log.write_text(
        before
        + json.dumps({"event": "device.log", "line": "wifi.joined ssid=Casa"})
        + "\n"
        + json.dumps({"event": "device.log", "line": "audio.underrun"})
        + "\nnot json\n"
    )
    f = log.open("rb")
    f.seek(len(before.encode()))
    _follow_wifi(log, f, 0.6)
    assert capsys.readouterr().out == "  walkie: wifi.joined ssid=Casa\n"
    assert f.closed


# -- Spotify -------------------------------------------------------------------


def _spotify(cfg: FrontConfig, person: Person) -> Path:
    persona = person_dir(cfg, person.id) / "personas" / "abuelos"
    persona.mkdir(parents=True, exist_ok=True)
    (persona / "persona.yaml").write_text(
        "skills:\n  spotify:\n    soloist_ws: ws://127.0.0.1:9091\n    pcm: 127.0.0.1:4713\n"
    )
    secrets = persona / "data" / "secrets" / "spotify"
    secrets.mkdir(parents=True)
    (secrets / "values.json").write_text('{"soloist_api_key": "k-123"}')
    return persona / "data"


def test_spotify_restart_waits_for_them_and_runs_their_container(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    person = add(db)
    data = _spotify(cfg, person)
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "spotify", person.id, "restart", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert f"huxley-soloist-{person.id} on 127.0.0.1:9091 (control) and :4713 (audio)" in out
    assert "dry run" in out and "k-123" not in out

    monkeypatch.setattr("huxley_front.cli.check", lambda _c, _p: SimpleNamespace(busy="a book"))
    assert main(["--config", config, "spotify", person.id, "restart"]) == 3

    ran: list[tuple[str, list[str], dict[str, str]]] = []
    monkeypatch.setattr("huxley_front.cli.check", lambda _c, _p: SimpleNamespace(busy=None))
    monkeypatch.setattr("os.execve", lambda path, argv, env: ran.append((path, argv, env)))
    assert main(["--config", config, "spotify", person.id, "restart"]) == 0
    ((_path, argv, env),) = ran
    assert argv[1].endswith("server/skills/spotify/dev/run.sh")
    assert env["SOLOIST_CONTAINER"] == f"huxley-soloist-{person.id}"
    assert (env["SOLOIST_WS_PORT"], env["SOLOIST_PCM_PORT"]) == ("9091", "4713")
    assert env["SOLOIST_DATA"] == str(data / "soloist")
    assert env["SPOTIFY_SECRETS"] == str(data / "secrets" / "spotify" / "values.json")


def test_spotify_refuses_someone_without_it(
    cfg: FrontConfig, db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    person = add(db)
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "spotify", person.id, "status"]) == 2
    assert "no persona of theirs has the Spotify skill" in capsys.readouterr().err


# -- after the critic (2026-12-09) ---------------------------------------------


def test_a_secret_line_typed_at_a_terminal_is_not_echoed(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person, seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    typed: list[str] = []
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("getpass.getpass", lambda prompt: typed.append(prompt) or PASSWORD)
    assert main(["--config", config, "console", person.id, "-"]) == 0
    assert typed == ["The console line: "]
    assert seen[-1]["query"] == {"line": [PASSWORD]}


def test_receive_keeps_a_different_build_of_the_same_name(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    huxley: tuple[Person, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, seen = huxley
    config = _config(cfg, tmp_path)
    db.close()
    folder = person_dir(cfg, person.id) / "firmware"
    first = {walkie.IMAGE: _image(), walkie.ELF: b"\x7fELF one"}
    other = {walkie.IMAGE: _image() + b"x", walkie.ELF: b"\x7fELF two"}
    for build, args, code in (
        (first, [], 0),
        (first, [], 0),  # the same bytes again: fine
        (other, [], 2),  # maybe the one offered, or the rollback: kept
        (other, ["--force"], 2),  # --force is for an offer
        (other, ["--replace"], 0),
    ):
        monkeypatch.setattr("sys.stdin", _stdin(_tar(build)))
        assert main(["--config", config, "firmware", person.id, "receive", *args]) == code
    assert (folder / "1.2.4.elf").read_bytes() == other[walkie.ELF]
    assert "already called 1.2.4" in capsys.readouterr().err
    assert seen == []
    with pytest.raises(walkie.WalkieError):
        walkie.image_version(_image(b"1..2"))  # the runtime refuses it too


def _adopted(cfg: FrontConfig, tmp_path: Path) -> str:
    """Grandpa as today: his Huxley runs from its own checkout, Spotify
    on the skill's defaults, paired."""
    checkout = cfg.people_root.parent / "their-checkout"
    (checkout / ".git").mkdir(parents=True)
    runtime = checkout / "server" / "runtime"
    (runtime / "logs").mkdir(parents=True)
    (runtime / "logs" / "huxley.log").write_text("")
    (runtime / ".env").write_text("HUXLEY_PERSONA=abuelos\n")
    persona = checkout / "server" / "personas" / "abuelos"
    (persona / "data" / "secrets" / "spotify").mkdir(parents=True)
    (persona / "data" / "secrets" / "spotify" / "values.json").write_text("{}")
    (persona / "persona.yaml").write_text("skills:\n  spotify:\n    market: CO\n")
    config = _config(cfg, tmp_path)
    args = ["adopt", "grandpa", "--name", "Grandpa", "--logs", str(runtime / "logs")]
    assert main(["--config", config, *args, "--port", "8765", "--timezone", "UTC"]) == 0
    return config


def test_spotify_never_restarts_someone_whose_huxley_runs_elsewhere(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db.close()
    config = _adopted(cfg, tmp_path)
    monkeypatch.setattr("os.execve", lambda *a: pytest.fail("ran their Soloist"))
    assert main(["--config", config, "spotify", "grandpa", "status"]) == 0
    assert main(["--config", config, "spotify", "grandpa", "restart", "--dry-run"]) == 0
    assert main(["--config", config, "spotify", "grandpa", "restart"]) == 2
    assert "its own server" in capsys.readouterr().err


def test_spotify_status_reports_and_never_waits_on_others(
    cfg: FrontConfig,
    db: Database,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    person = add(db)
    persona = person_dir(cfg, person.id) / "personas" / "abuelos"
    persona.mkdir(parents=True)
    (persona / "persona.yaml").write_text("skills:\n  spotify: {}\n")
    other = add(db, "Bo", person_id="bo")
    (person_dir(cfg, other.id)).mkdir(parents=True)
    (person_dir(cfg, other.id) / "person.yaml").write_text("ring: sideways\n")
    config = _config(cfg, tmp_path)
    db.close()
    assert main(["--config", config, "spotify", person.id, "status"]) == 1  # not paired: a state
    assert "not paired" in capsys.readouterr().out
    assert main(["--config", config, "spotify", person.id, "restart"]) == 2  # Bo's file: unknown
