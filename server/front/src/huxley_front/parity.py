"""Compare a person's render with what they run today (T1.66).

`huxley-users parity` renders a person into a scratch directory from
their person file and compares it with a persona directory and an env
file they run now: every persona key, every file the persona ships
(sounds/, books/), every env setting. Only names are reported, never
values: env files hold secrets, personas can hold private details.
"""

from __future__ import annotations

import filecmp
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from huxley_front.people import render_into

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person
    from huxley_front.person_file import PersonSettings


def read_env(path: Path) -> dict[str, str]:
    """KEY=VALUE lines, as systemd and pydantic read them (comments,
    blank lines, `export ` and matching quotes allowed)."""
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        line = line.removeprefix("export ").strip()
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def yaml_diff(theirs: Any, ours: Any, where: str = "") -> list[str]:
    """Key paths where two loaded YAML documents differ."""
    if isinstance(theirs, dict) and isinstance(ours, dict):
        out: list[str] = []
        for key in theirs.keys() | ours.keys():
            path = f"{where}.{key}" if where else str(key)
            if key not in ours:
                out.append(f"only theirs: {path}")
            elif key not in theirs:
                out.append(f"only rendered: {path}")
            else:
                out += yaml_diff(theirs[key], ours[key], path)
        return sorted(out)
    if theirs != ours:
        return [f"differs: {where or '(whole file)'}"]
    return []


def _same(a: Path, b: Path) -> bool:
    if a.is_file() and b.is_file():
        return filecmp.cmp(a, b, shallow=False)
    if a.is_dir() and b.is_dir():
        cmp = filecmp.dircmp(a, b)
        if cmp.left_only or cmp.right_only or cmp.funny_files:
            return False
        if any(not filecmp.cmp(a / f, b / f, shallow=False) for f in cmp.common_files):
            return False
        return all(_same(a / d, b / d) for d in cmp.common_dirs)
    return False


def compare(
    cfg: FrontConfig,
    person: Person,
    settings: PersonSettings,
    *,
    persona_dir: Path,
    env_file: Path,
    also_env: Sequence[Path] = (),
    assume: Mapping[str, str] | None = None,
) -> list[str]:
    """Every difference between the render and what they run, by name.
    `assume`: what they run with but their env file doesn't say (the
    runtime's defaults, the box's timezone); their file wins."""
    out: list[str] = []
    names = settings.personas or tuple(offer.name for offer in cfg.personas)
    with tempfile.TemporaryDirectory(prefix="huxley-parity-") as tmp:
        root = render_into(cfg, person, settings, Path(tmp) / person.id)
        for name in names:
            theirs_dir = persona_dir / name
            ours_dir = root / "personas" / name
            if not (theirs_dir / "persona.yaml").is_file():
                out.append(f"persona {name}: none where they run")
                continue
            theirs = yaml.safe_load((theirs_dir / "persona.yaml").read_text(encoding="utf-8"))
            ours = yaml.safe_load((ours_dir / "persona.yaml").read_text(encoding="utf-8"))
            out += [f"persona {name}: {line}" for line in yaml_diff(theirs, ours)]
            for entry in sorted(theirs_dir.iterdir()):
                if entry.name in ("persona.yaml", "data") or entry.name.startswith("."):
                    continue
                mine = ours_dir / entry.name
                if not mine.exists():
                    out.append(f"persona {name}: {entry.name} missing")
                elif not _same(entry, mine):
                    out.append(f"persona {name}: {entry.name} differs")
        ours_env = read_env(root / "huxley.env")
        for extra in also_env:
            ours_env.update(read_env(extra))
    theirs_env = {**(assume or {}), **read_env(env_file)}
    out += [f"env: only theirs: {k}" for k in sorted(theirs_env.keys() - ours_env.keys())]
    out += [f"env: only rendered: {k}" for k in sorted(ours_env.keys() - theirs_env.keys())]
    out += [
        f"env: differs: {k}"
        for k in sorted(theirs_env.keys() & ours_env.keys())
        if theirs_env[k] != ours_env[k]
    ]
    return out
