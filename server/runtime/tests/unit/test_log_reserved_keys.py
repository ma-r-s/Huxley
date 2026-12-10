"""No log call may pass a key the log pipeline writes itself.

`structlog.processors.add_log_level` sets `level` and `TimeStamper` sets
`timestamp` after the call's own keys are in, so a value passed under
either name is silently replaced: `system.volume_reported` logged
`"level": "info"` instead of the phone's volume for a week of tests.
This scans every package's source for such calls.
"""

from __future__ import annotations

import ast
from pathlib import Path

RESERVED = {"level", "timestamp"}
METHODS = {
    name
    for base in ("debug", "info", "warning", "warn", "error", "exception", "critical", "msg")
    for name in (base, f"a{base}")
}
SERVER = Path(__file__).resolve().parents[3]


def _sources() -> list[Path]:
    roots = [SERVER / "runtime" / "src", SERVER / "sdk" / "src", SERVER / "watch" / "src"]
    roots += [SERVER / "front" / "src"]
    roots += sorted((SERVER / "skills").glob("*/src"))
    return [p for root in roots if root.is_dir() for p in sorted(root.rglob("*.py"))]


def _offending_calls(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr not in METHODS:
            continue
        # A log call names its event first, as a string literal.
        if not (
            node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            continue
        for kw in node.keywords:
            if kw.arg in RESERVED:
                found.append(
                    f"{path.relative_to(SERVER)}:{node.lineno} {node.args[0].value} {kw.arg}="
                )
    return found


def test_sources_are_found() -> None:
    names = {p.name for p in _sources()}
    assert "server.py" in names
    assert "skill.py" in names


def test_no_log_call_passes_a_reserved_key() -> None:
    offending = [line for path in _sources() for line in _offending_calls(path)]
    assert offending == [], "keys the pipeline overwrites:\n" + "\n".join(offending)
