"""scripts/pi/admin.sh: a person first, then everything goes to
`huxley-users admin` untouched, stdin included (T1.66 step 3). What that
command does with the token and a `key@-` value is tested with the front
(server/front/tests/test_ops.py).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "pi" / "admin.sh"
SECRET = "wifi addhex 4d6952656421 70 61$ss'w\"rd later"


def _run(
    tmp_path: Path, args: list[str], stdin: str = ""
) -> tuple[subprocess.CompletedProcess[str], list[dict[str, object]]]:
    record = tmp_path / "calls.jsonl"
    shim = tmp_path / "huxley-users"
    shim.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"with open({str(record)!r}, 'a') as f:\n"
        "    f.write(json.dumps({'argv': sys.argv[1:], 'stdin': sys.stdin.read()}) + '\\n')\n",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    done = subprocess.run(
        ["/bin/sh", str(SCRIPT), *args],
        input=stdin,
        capture_output=True,
        text=True,
        env={**os.environ, "HUXLEY_USERS": str(shim)},
        timeout=30,
        check=False,
    )
    calls = [json.loads(x) for x in record.read_text().splitlines()] if record.exists() else []
    return done, calls


def test_hands_everything_to_huxley_users_admin(tmp_path: Path) -> None:
    done, calls = _run(tmp_path, ["grandpa", "dev-cmd", "line@-", "timeout_s=20"], stdin=SECRET)
    assert done.returncode == 0, done.stderr
    assert calls == [
        {"argv": ["admin", "grandpa", "dev-cmd", "line@-", "timeout_s=20"], "stdin": SECRET}
    ]


@pytest.mark.parametrize("args", [[], ["firmware"]])
def test_a_person_and_a_route_or_usage(tmp_path: Path, args: list[str]) -> None:
    done, calls = _run(tmp_path, args)
    assert done.returncode == 2
    assert "grandpa firmware" in done.stdout
    assert calls == []
