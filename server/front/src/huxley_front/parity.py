"""Compare a person's render with what they run today (T1.66).

`huxley-users parity` renders a person into a scratch directory from
their person file and compares it with a persona directory and an env
file they run now: every persona key, every file the persona ships
(sounds/, books/), every env setting. Only names are reported, never
values: env files hold secrets, personas can hold private details.

With `--unit`, also their systemd unit (and its drop-ins) against the
template plus the drop-in their person file gives them: what runs,
where, how it restarts, its priorities, where its output goes. Unit
settings are printed with their values (paths and numbers, no secrets);
environment lines in units are left to the env comparison.
"""

from __future__ import annotations

import filecmp
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from huxley_front.people import render_into
from huxley_front.person_file import unit_dropin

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


# What a user unit runs with when it doesn't say (systemd 255). Values a
# unit inherits from the user manager (OOMScoreAdjust, UMask) depend on
# the box: `--assume` states them.
UNIT_DEFAULTS: dict[str, str] = {
    "Type": "simple",
    "ExecStartPre": "",
    "ExecStart": "",
    "WorkingDirectory": "",
    "Restart": "no",
    "RestartSec": "100ms",
    "StartLimit": "5 in 10s",
    "TimeoutStartSec": "90s",
    "TimeoutStopSec": "90s",
    "KillSignal": "SIGTERM",
    "Slice": "app.slice",
    "MemoryMax": "infinity",
    "CPUWeight": "100",
    "Nice": "0",
    "OOMScoreAdjust": "inherited",
    "IOSchedulingClass": "best-effort",
    "UMask": "inherited",
    "StandardOutput": "journal",
    "StandardError": "inherit",
}
_MULTI = frozenset({"ExecStartPre"})
_SECONDS = frozenset({"RestartSec", "TimeoutStartSec", "TimeoutStopSec", "StartLimitIntervalSec"})


def read_unit(texts: Sequence[str], *, home: str, instance: str) -> dict[str, str]:
    """A unit file and its drop-ins, in order, as systemd reads them: a
    later value replaces, an empty one resets, ExecStartPre adds up."""
    raw: dict[str, list[str]] = {}
    for text in texts:
        for line in text.splitlines():
            line = line.strip()
            if not line or line[0] in "#;[" or "=" not in line:
                continue
            key, value = (part.strip() for part in line.split("=", 1))
            value = value.replace("%h", home).replace("%i", instance)
            if not value:
                raw[key] = []
            elif key in _MULTI:
                raw.setdefault(key, []).append(value)
            else:
                raw[key] = [value]
    out = {key: " ; ".join(values) for key, values in raw.items()}
    for key in _SECONDS:
        if key in out and out[key].isdigit():
            out[key] = f"{out[key]}s"
    interval = out.pop("StartLimitIntervalSec", None)
    burst = out.pop("StartLimitBurst", None)
    if interval is not None or burst is not None:
        interval = interval or "10s"
        out["StartLimit"] = "none" if interval in ("0", "0s") else f"{burst or 5} in {interval}"
    return out


def unit_diff(
    theirs: dict[str, str], ours: dict[str, str], assume: Mapping[str, str]
) -> list[str]:
    defaults = {**UNIT_DEFAULTS, **{k: v for k, v in assume.items() if k in UNIT_DEFAULTS}}
    out = []
    for key, default in defaults.items():
        a, b = theirs.get(key, default), ours.get(key, default)
        if a != b:
            out.append(f"unit: differs: {key} (theirs {a or '-'}; rendered {b or '-'})")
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
    unit_file: Path | None = None,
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
    env_assumed = {k: v for k, v in (assume or {}).items() if k not in UNIT_DEFAULTS}
    theirs_env = {**env_assumed, **read_env(env_file)}
    out += [f"env: only theirs: {k}" for k in sorted(theirs_env.keys() - ours_env.keys())]
    out += [f"env: only rendered: {k}" for k in sorted(ours_env.keys() - theirs_env.keys())]
    out += [
        f"env: differs: {k}"
        for k in sorted(theirs_env.keys() & ours_env.keys())
        if theirs_env[k] != ours_env[k]
    ]
    if unit_file is not None:
        home, instance = str(Path.home()), person.id
        dropins = sorted(Path(f"{unit_file}.d").glob("*.conf"))
        theirs_unit = read_unit(
            [unit_file.read_text(encoding="utf-8")]
            + [d.read_text(encoding="utf-8") for d in dropins],
            home=home,
            instance=instance,
        )
        template = cfg.units_dir / f"{cfg.unit_prefix}.service"
        ours_texts = [template.read_text(encoding="utf-8")]
        dropin = unit_dropin(settings, stable_root=cfg.stable_root)
        if dropin is not None:
            ours_texts.append(dropin)
        ours_unit = read_unit(ours_texts, home=home, instance=instance)
        out += unit_diff(theirs_unit, ours_unit, assume or {})
    return out
