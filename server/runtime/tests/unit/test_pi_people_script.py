"""scripts/pi/people: every argument reaches `huxley-users` on the Pi
exactly as typed, and stdin goes along (T1.66 plan v3)."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "pi" / "people"


def _run(tmp_path: Path, args: list[str], stdin: str = "") -> tuple[int, dict[str, object]]:
    record = tmp_path / "ssh.json"
    shim = tmp_path / "ssh"
    shim.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"open({str(record)!r}, 'w').write(json.dumps({{'argv': sys.argv[1:], 'stdin': sys.stdin.read()}}))\n",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    done = subprocess.run(
        [str(SCRIPT), *args],
        input=stdin,
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        timeout=30,
        check=False,
    )
    return done.returncode, json.loads(record.read_text())


def test_arguments_arrive_as_typed(tmp_path: Path) -> None:
    tricky = ["wifi", "grandpa", "add", "Casa de Ana's 5G; rm -rf ~ $(x) `y`"]
    code, call = _run(tmp_path, tricky, stdin="secret line\n")
    assert code == 0
    argv = call["argv"]
    assert isinstance(argv, list)
    assert argv[0] == "mario@100.75.152.70" and "-t" not in argv  # no terminal: none asked for
    remote = shlex.split(argv[-1])
    assert remote[0].endswith("/huxley-front/.venv/bin/huxley-users")
    assert remote[1:] == tricky
    assert call["stdin"] == "secret line\n"


def test_no_arguments_is_help(tmp_path: Path) -> None:
    _code, call = _run(tmp_path, [])
    argv = call["argv"]
    assert isinstance(argv, list)
    assert shlex.split(argv[-1])[1:] == ["--help"]
