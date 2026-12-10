"""scripts/pi/wifi.sh: now a name for `scripts/pi/people wifi` (T1.66
plan v3); what the verb does is tested in server/front/tests/test_walkie.py."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "pi" / "wifi.sh"


def test_wifi_script_is_the_people_verb(tmp_path: Path) -> None:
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
        [str(SCRIPT), "grandpa", "add", "Casa de Ana", "--password-stdin"],
        input="the password\n",
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    call = json.loads(record.read_text())
    assert shlex.split(call["argv"][-1])[1:] == [
        "wifi",
        "grandpa",
        "add",
        "Casa de Ana",
        "--password-stdin",
    ]
    assert call["stdin"] == "the password\n"
