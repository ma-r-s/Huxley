"""Where a person's Huxley is, for the scripts that operate it (T1.66 step 3).

`huxley-users where ID` answers what `scripts/pi/` used to assume about
grandpa (`~/huxley/server/runtime`, port 8765, `huxley.service`,
`abuelos/data`), for anyone. Two kinds of answer, one shape:

- a person the front runs: their directory under the people root, the
  checkout of their ring, their unit `huxley-person@<id>`;
- a person whose Huxley runs elsewhere (`huxley-users adopt`): the
  server directory their `logs` link points into, its `.env`, the
  checkout around it, and the unit systemd runs in that directory.

Secrets never leave this module: `admin` and `health` read the admin
token and the connect secret from the person's env files themselves (as
their Huxley reads them), so a script never holds either on a command
line. A person's Soloist is whatever the personas they run say: the
Spotify skill's `soloist_ws` and `pcm`, its defaults when unset.
"""

from __future__ import annotations

import http.client
import json
import shlex
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import yaml
from dotenv import dotenv_values

from huxley_front.db import ELSEWHERE
from huxley_front.parity import read_env
from huxley_front.people import person_dir
from huxley_front.person_file import SECRETS_NAME

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person
    from huxley_front.person_file import PersonSettings

# The Spotify skill's own defaults (huxley_skill_spotify DEFAULT_WS,
# DEFAULT_PCM): a persona that doesn't set them gets these, and the
# container keeps its first name; any other ports, a container of theirs.
SOLOIST_PORTS = (9090, 4712)
SOLOIST_CONTAINER = "huxley-soloist"
ADMIN_HEADER = "X-Huxley-Admin"
SECRET_HEADER = "X-Huxley-Connect-Secret"


class OpsError(Exception):
    """Something about a person a script can't work out: say what."""


@dataclass(frozen=True)
class Where:
    person: str
    status: str
    port: int
    timezone: str | None
    dir: Path  # their Huxley's working directory
    checkout: Path  # the code it runs (and its .venv)
    env_files: tuple[Path, ...]
    persona: str
    data: Path  # their persona's data directory
    logs: Path
    firmware: Path  # the images their devices pull
    unit: str | None
    soloist: Soloist | None  # None: no persona of theirs has the Spotify skill

    @property
    def soloist_data(self) -> Path | None:
        """The data folder of the persona their Soloist serves."""
        if self.soloist is None:
            return None
        return self.data.parent.parent / self.soloist.persona / "data"

    def shell(self) -> str:
        """KEY=VALUE lines a script can `eval` (values quoted)."""
        fields = {
            "PERSON": self.person,
            "STATUS": self.status,
            "PORT": str(self.port),
            "TIMEZONE": self.timezone or "",
            "DIR": str(self.dir),
            "CHECKOUT": str(self.checkout),
            "PYTHON": str(self.checkout / ".venv" / "bin" / "python"),
            "ENV_FILES": " ".join(str(p) for p in self.env_files),
            "PERSONA": self.persona,
            "DATA": str(self.data),
            "LOGS": str(self.logs),
            "FIRMWARE": str(self.firmware),
            "UNIT": self.unit or "",
            "SOLOIST_CONTAINER": self.soloist.container if self.soloist else "",
            "SOLOIST_WS_PORT": str(self.soloist.ws) if self.soloist else "",
            "SOLOIST_PCM_PORT": str(self.soloist.pcm) if self.soloist else "",
            # What dev/run.sh takes: the container's /data, and its key.
            "SOLOIST_DATA": str(self.soloist_data / "soloist") if self.soloist_data else "",
            "SOLOIST_SECRETS": (
                str(self.soloist_data / "secrets" / "spotify" / "values.json")
                if self.soloist_data
                else ""
            ),
        }
        for key, value in fields.items():
            if "\n" in value or "\r" in value:  # scripts read these one line each
                msg = f"{self.person}: {key} has a line break"
                raise OpsError(msg)
        return "".join(f"{key}={shlex.quote(value)}\n" for key, value in fields.items())


@dataclass(frozen=True)
class Soloist:
    container: str
    ws: int
    pcm: int
    persona: str  # the persona whose Spotify skill it serves (its data folder holds it)


def unit_in(directory: Path) -> str | None:
    """The user service systemd runs in `directory`, if exactly one."""
    try:
        result = subprocess.run(
            ["systemctl", "--user", "show", "-p", "Id", "-p", "WorkingDirectory", "*.service"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    # One block per unit, blank-line separated, properties in systemd's
    # order (WorkingDirectory before Id), so decide at each block's end.
    found: list[str] = []
    block: dict[str, str] = {}
    for line in [*result.stdout.splitlines(), ""]:
        if line:
            key, _, value = line.partition("=")
            block[key] = value
            continue
        unit, workdir = block.get("Id"), block.get("WorkingDirectory", "").lstrip("!-")
        if unit and workdir and Path(workdir).resolve() == directory.resolve():
            found.append(unit)
        block = {}
    return found[0] if len(found) == 1 else None


def _up_to(start: Path, name: str) -> Path | None:
    for directory in (start, *start.parents):
        if (directory / name).is_dir():
            return directory
    return None


def _run_dir(cfg: FrontConfig, person: Person) -> Path:
    """Where a Huxley that runs elsewhere runs: the directory its logs
    are in, which `adopt` linked."""
    return (person_dir(cfg, person.id) / "logs").resolve().parent


def env_files(cfg: FrontConfig, person: Person) -> tuple[Path, ...]:
    if person.status == ELSEWHERE:
        return (_run_dir(cfg, person) / ".env",)
    root = person_dir(cfg, person.id)
    return (root / "huxley.env", root / SECRETS_NAME)


def their_env(cfg: FrontConfig, person: Person) -> dict[str, str]:
    """Their Huxley's settings, read as it reads them: a server run
    elsewhere loads its `.env` itself (python-dotenv, through
    pydantic-settings); the front's units hand theirs to systemd, in the
    plain KEY=VALUE lines the front writes."""
    out: dict[str, str] = {}
    for path in env_files(cfg, person):
        if not path.is_file():
            continue
        try:
            if person.status == ELSEWHERE:
                out.update({k: v for k, v in dotenv_values(path).items() if v is not None})
            else:
                out.update(read_env(path))
        except (OSError, UnicodeDecodeError) as exc:
            msg = f"{person.id}: {path} doesn't read: {exc}"
            raise OpsError(msg) from exc
    return out


def connect_secret(cfg: FrontConfig, person: Person) -> str | None:
    """The secret their Huxley asks every caller for; None when it asks
    none (and then ignores the header)."""
    return their_env(cfg, person).get("HUXLEY_CONNECT_SECRET") or None


def _port(value: object, default: int) -> int:
    """A port out of the skill's `ws://127.0.0.1:9091` or `127.0.0.1:4713`."""
    if value is None:
        return default
    text = str(value)
    try:
        port = urllib.parse.urlsplit(text if "//" in text else f"//{text}").port
    except ValueError:
        port = None
    if port is None:
        msg = f"no port in the Spotify skill's {text!r}"
        raise OpsError(msg)
    return port


def soloist_of(person_id: str, persona_files: Iterable[Path]) -> Soloist | None:
    """Their Soloist, as the first of their personas with the Spotify
    skill configures it (the front renders the same ports into all). A
    persona file that doesn't read is an error, never "no Soloist": that
    would hand their container's name to someone else."""
    for path in persona_files:
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            msg = f"{person_id}: persona file {path} doesn't read: {exc}"
            raise OpsError(msg) from exc
        skills = raw.get("skills") if isinstance(raw, dict) else None
        if not isinstance(skills, dict) or "spotify" not in skills:
            continue
        block = skills["spotify"] if isinstance(skills["spotify"], dict) else {}
        ws = _port(block.get("soloist_ws"), SOLOIST_PORTS[0])
        pcm = _port(block.get("pcm"), SOLOIST_PORTS[1])
        default = (ws, pcm) == SOLOIST_PORTS
        name = SOLOIST_CONTAINER if default else f"{SOLOIST_CONTAINER}-{person_id}"
        return Soloist(container=name, ws=ws, pcm=pcm, persona=path.parent.name)
    return None


def where(
    cfg: FrontConfig,
    person: Person,
    settings: PersonSettings,
    *,
    find_unit: Callable[[Path], str | None] = unit_in,
) -> Where:
    if person.status == ELSEWHERE:
        run_dir = _run_dir(cfg, person)
        persona = their_env(cfg, person).get("HUXLEY_PERSONA")
        if not persona:
            # Unset, their runtime picks one itself (the only one, else
            # the alphabetical first): never guessed here.
            msg = (
                f"{person.id}: no HUXLEY_PERSONA in {run_dir / '.env'}, "
                "so which persona runs can't be told"
            )
            raise OpsError(msg)
        server = _up_to(run_dir, "personas")  # as the runtime finds them: walking up
        if server is None:
            msg = f"{person.id}: no personas folder around {run_dir}"
            raise OpsError(msg)
        personas = server / "personas"
        return Where(
            person=person.id,
            status=person.status,
            port=person.port,
            timezone=person.timezone,
            dir=run_dir,
            checkout=server.parent,  # the checkout holds server/ (and .venv)
            env_files=env_files(cfg, person),
            persona=persona,
            data=personas / persona / "data",
            logs=(person_dir(cfg, person.id) / "logs").resolve(),
            firmware=run_dir / "firmware",
            unit=find_unit(run_dir),
            soloist=soloist_of(person.id, [personas / persona / "persona.yaml"]),
        )
    root = person_dir(cfg, person.id)
    persona = settings.persona or cfg.default_persona
    return Where(
        person=person.id,
        status=person.status,
        port=person.port,
        timezone=person.timezone,
        dir=root,
        checkout=cfg.ring_root(settings.ring_name),
        env_files=env_files(cfg, person),
        persona=persona,
        data=root / "personas" / persona / "data",
        logs=root / "logs",
        firmware=root / "firmware",
        unit=f"{cfg.unit_prefix}{person.id}.service",
        # What they run: the personas the front rendered for them.
        soloist=soloist_of(person.id, sorted(root.glob("personas/*/persona.yaml"))),
    )


def soloist_clash(here: Where, others: Iterable[Where]) -> str | None:
    """Another person's Soloist on the same container name or ports."""
    mine = here.soloist
    if mine is None:
        return None
    for other in others:
        theirs = other.soloist
        if other.person == here.person or theirs is None:
            continue
        if theirs.container == mine.container or {mine.ws, mine.pcm} & {theirs.ws, theirs.pcm}:
            return (
                f"{here.person}'s Soloist ({mine.container}, ports {mine.ws} and "
                f"{mine.pcm}) clashes with {other.person}'s: give one of them "
                "`spotify: {ws: ..., pcm: ...}` in their person.yaml"
            )
    return None


def _request(
    cfg: FrontConfig,
    person: Person,
    path: str,
    headers: Mapping[str, str] | None = None,
) -> urllib.request.Request:
    request = urllib.request.Request(f"http://127.0.0.1:{person.port}{path}")
    secret = connect_secret(cfg, person)
    if secret:
        request.add_header(SECRET_HEADER, secret)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    return request


def _send(request: urllib.request.Request, timeout: float) -> tuple[int, str]:
    port = urllib.parse.urlsplit(request.full_url).port
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        msg = f"no answer on port {port}: {reason}"
        raise OpsError(msg) from exc
    except http.client.HTTPException as exc:
        msg = f"a broken answer on port {port}: {type(exc).__name__}"
        raise OpsError(msg) from exc


def health(cfg: FrontConfig, person: Person) -> tuple[int, dict[str, object] | str]:
    """Their /health, asked the way their Huxley wants (its secret)."""
    status, body = _send(_request(cfg, person, "/health"), timeout=5)
    try:
        parsed = json.loads(body)
    except ValueError:
        return status, body
    return status, parsed if isinstance(parsed, dict) else body


def admin(
    cfg: FrontConfig,
    person: Person,
    route: str,
    params: list[tuple[str, str]],
    *,
    timeout: float = 70,
) -> tuple[int, str]:
    """GET /admin/<route> on their Huxley, with the admin token from their
    env files and their connect secret, both only in headers."""
    token = their_env(cfg, person).get("HUXLEY_ADMIN_TOKEN", "")
    if not token:
        files = ", ".join(str(p) for p in env_files(cfg, person))
        msg = f"{person.id}: no HUXLEY_ADMIN_TOKEN in {files}"
        raise OpsError(msg)
    query = urllib.parse.urlencode(params)
    path = f"/admin/{urllib.parse.quote(route)}" + (f"?{query}" if query else "")
    return _send(_request(cfg, person, path, {ADMIN_HEADER: token}), timeout=timeout)
