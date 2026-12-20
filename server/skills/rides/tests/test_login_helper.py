"""scripts/rides_login.py (T1.77): what leaves the computer is Uber's
session only, and only on ssh's stdin. Synthetic cookies."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from types import ModuleType

SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "rides_login.py"


def _helper() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rides_login", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _cookie(domain: str) -> dict[str, str]:
    return {"name": "sid", "value": "synthetic", "domain": domain}


def test_only_ubers_cookies_and_origins_leave() -> None:
    state = {
        "cookies": [
            _cookie(".uber.com"),
            _cookie("auth.uber.com"),
            _cookie(".google.com"),
            _cookie("appleid.apple.com"),
            _cookie("notuber.com"),
        ],
        "origins": [
            {"origin": "https://m.uber.com", "localStorage": []},
            {"origin": "https://accounts.google.com", "localStorage": []},
        ],
    }
    kept = _helper().only_uber(state)
    assert [c["domain"] for c in kept["cookies"]] == [".uber.com", "auth.uber.com"]
    assert [o["origin"] for o in kept["origins"]] == ["https://m.uber.com"]


def test_the_session_goes_on_stdin_never_in_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.update(argv=argv, input=kw.get("input"))
        return subprocess.CompletedProcess(argv, 0)

    helper = _helper()
    monkeypatch.setattr(helper.subprocess, "run", run)
    state = {"cookies": [_cookie(".uber.com")], "origins": []}
    assert helper.send("pi@huxley.local", "ana", state) == 0
    tool, host, command = seen["argv"]
    assert (tool, host) == ("ssh", "pi@huxley.local")
    assert command.endswith("huxley-users secret set ana rides uber_session")
    assert "synthetic" not in " ".join(seen["argv"])
    assert json.loads(seen["input"]) == state


def test_no_uber_cookie_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _helper()
    monkeypatch.setattr(helper, "sign_in", lambda: {"cookies": [], "origins": []})
    monkeypatch.setattr(helper, "send", lambda *_a: pytest.fail("sent"))
    assert helper.main(["pi@huxley.local", "ana"]) == 1
