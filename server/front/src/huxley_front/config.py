"""huxley-front's settings: one TOML file, every key optional.

Default path `~/.config/huxley-front/front.toml`. Example in the package
README. Paths may start with `~`. Secrets are never in this file: the
OpenAI key (the org's one project, T1.66) is in `~/.config/huxley-front/openai.env`, read by
the person units, never by the front.
"""

from __future__ import annotations

import contextlib
import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from huxley_front.person_file import PRESETS

if TYPE_CHECKING:
    from collections.abc import Mapping

DEFAULT_CONFIG_PATH = Path("~/.config/huxley-front/front.toml")


@dataclass(frozen=True)
class PersonaOffer:
    """A persona the app offers: its directory name and what the picker shows."""

    name: str
    label: str
    blurb: str


DEFAULT_PERSONAS: tuple[PersonaOffer, ...] = (
    PersonaOffer(
        "chief",
        "Chief",
        "A fast, no-nonsense assistant: news, weather, web search, timers, reminders.",
    ),
    PersonaOffer(
        "librarian",
        "Librarian",
        "A quiet research librarian who can also read you a book.",
    ),
    PersonaOffer(
        "buddy",
        "Buddy",
        "A cheerful companion for kids: stories, fun facts, timers.",
    ),
)


_HOME = Path.home()


@dataclass(frozen=True)
class FrontConfig:
    # Where the app is served from, as the browser sees it. Cookies are
    # `Secure` when it is https; every POST and the socket must come from
    # this origin (or one of `extra_origins`, for local tests). The default
    # is this machine only: a phone needs an https address set here.
    public_origin: str = "http://127.0.0.1:8790"
    extra_origins: tuple[str, ...] = ()
    bind_host: str = "127.0.0.1"
    bind_port: int = 8790
    db_path: Path = _HOME / ".local/share/huxley-front/front.db"
    # One directory per person: personas/, logs/, huxley.env.
    people_root: Path = _HOME / "huxley-people"
    # The checkout the people run from: personas are rendered from
    # `<repo_root>/server/personas`, the app is served from `web_dist`.
    repo_root: Path = _HOME / "huxley-front"
    # The two rings a person file can name (T1.66): `edge` is repo_root
    # (deployed with the front), `stable` is this checkout (deployed on
    # its own, when everyone on it is idle).
    stable_root: Path = _HOME / "huxley"
    web_dist: Path = _HOME / "huxley-front/clients/pwa/dist"
    # The Librarian's books, shared read-only by everyone. None: the
    # persona's own data/audiobooks (empty).
    library: Path | None = None
    # Each person's Huxley listens on 127.0.0.1:<port_base + n>.
    port_base: int = 8801
    personas: tuple[PersonaOffer, ...] = DEFAULT_PERSONAS
    default_persona: str = "chief"
    # The preset (person_file.PRESETS) a new person's file starts with:
    # `guest` writes none; `home` is someone on their own server.
    new_people: str = "guest"
    # Allowances (US dollars of OpenAI spend). Per person, changeable
    # with `huxley-users set`; the monthly cap is for everyone together.
    daily_usd: float = 1.0
    total_usd: float = 5.0
    monthly_all_usd: float = 20.0
    # Transcription of what people say isn't in `cost.response_done`:
    # estimated from the seconds of speech the front forwards.
    transcribe_usd_per_min: float = 0.006
    invite_days: int = 14
    invite_uses: int = 3
    session_days: int = 180
    # How the front and `huxley-users` start and stop people's Huxleys.
    # False: they don't (tests, a Mac without systemd).
    systemctl: bool = True
    unit_prefix: str = "huxley-person@"
    # Where a person's unit drop-in goes (person_file.unit_dropin), as
    # `<unit_prefix><id>.service.d/person.conf`; only when `systemctl` is on.
    units_dir: Path = _HOME / ".config/systemd/user"
    # Who people are told to ask for a link or more time, and who the
    # privacy page says runs this server. Read mid-sentence.
    owner_name: str = "the owner"
    # How often each open call re-reads its person (revoked? allowance?).
    watch_seconds: float = 5.0
    # How often the spend reader reads every person's log.
    spend_seconds: float = 5.0
    # How long a call waits for a person's Huxley to come up.
    wake_timeout_seconds: float = 90.0
    # The owner's People page (admin.py): its own listener on the box's
    # Tailscale address, off unless set. Only `admin_peers` (the owner's
    # own devices' tailnet addresses) get an answer; `admin_hosts` adds
    # Host names besides `<admin_bind>:<admin_port>` (a MagicDNS name).
    admin_bind: str | None = None
    admin_port: int = 8791
    admin_peers: tuple[str, ...] = ()
    admin_hosts: tuple[str, ...] = ()
    # The zone of someone who has none of their own yet (their phone sends
    # theirs when they join): this server's, read from the system when the
    # front starts (`load_config`), unless set here. None (a server on UTC):
    # their persona's own.
    timezone: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def personas_dir(self) -> Path:
        return self.repo_root / "server" / "personas"

    def ring_root(self, ring: str) -> Path:
        return self.stable_root if ring == "stable" else self.repo_root

    @property
    def secure_cookies(self) -> bool:
        return self.public_origin.startswith("https://")

    @property
    def allowed_origins(self) -> frozenset[str]:
        return frozenset((self.public_origin.rstrip("/"), *self.extra_origins))

    def persona(self, name: str) -> PersonaOffer | None:
        for offer in self.personas:
            if offer.name == name:
                return offer
        return None


def _path(value: Any) -> Path:
    return Path(str(value)).expanduser()


def load_config(path: Path | None = None) -> FrontConfig:
    """Read the TOML file. A missing file gives the defaults; a missing
    `timezone`, this server's own."""
    target = (path or DEFAULT_CONFIG_PATH).expanduser()
    raw: dict[str, Any] = {}
    if target.is_file():
        with target.open("rb") as fh:
            raw = tomllib.load(fh)
    cfg = config_from_dict(raw)
    if "timezone" not in raw:
        cfg = replace(cfg, timezone=host_timezone())
    return cfg


# Zones that say nothing about where anyone is: a server on these keeps
# each persona's own until a person's phone says.
_NOWHERE = frozenset({"UTC", "GMT", "UCT", "Universal", "Zulu", "Greenwich"})


def host_timezone(etc: Path = Path("/etc"), env: Mapping[str, str] | None = None) -> str | None:
    """This machine's zone name: `TZ`, then `/etc/timezone` (Debian,
    Raspberry Pi OS), then where `/etc/localtime` points (macOS, most
    Linux). UTC and zones the system doesn't know count as none."""
    env = os.environ if env is None else env
    found = [env.get("TZ", "").lstrip(":")]
    with contextlib.suppress(OSError):
        found.append((etc / "timezone").read_text(encoding="utf-8").strip())
    try:
        target = str((etc / "localtime").readlink())
    except OSError:
        target = ""
    if "zoneinfo/" in target:
        found.append(target.split("zoneinfo/", 1)[1])
    for name in found:
        if not name or name in _NOWHERE or name.startswith("Etc/") or len(name) > 64:
            continue
        try:
            ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            continue
        return name
    return None


def config_from_dict(raw: dict[str, Any]) -> FrontConfig:
    known: dict[str, Any] = {}
    paths = {"db_path", "people_root", "repo_root", "stable_root", "web_dist", "units_dir"}
    for key, value in raw.items():
        if key in paths:
            known[key] = _path(value)
        elif key == "library":
            known[key] = _path(value) if value else None
        elif key == "extra_origins":
            known[key] = tuple(str(v).rstrip("/") for v in value)
        elif key in ("admin_peers", "admin_hosts"):
            known[key] = tuple(str(v) for v in value)
        elif key == "public_origin":
            known[key] = str(value).rstrip("/")
        elif key == "timezone":
            known[key] = str(value) or None
        elif key == "personas":
            known[key] = tuple(
                PersonaOffer(
                    str(p["name"]), str(p.get("label", p["name"])), str(p.get("blurb", ""))
                )
                for p in value
            )
        elif key in FrontConfig.__dataclass_fields__ and key != "extra":
            known[key] = value
        else:
            known.setdefault("extra", {})[key] = value
    if "web_dist" not in known and "repo_root" in known:
        known["web_dist"] = known["repo_root"] / "clients" / "pwa" / "dist"
    cfg = FrontConfig(**known)
    if cfg.new_people not in PRESETS:
        msg = f"new_people {cfg.new_people!r} is not one of {', '.join(PRESETS)}"
        raise ValueError(msg)
    if cfg.persona(cfg.default_persona) is None:
        msg = f"default_persona {cfg.default_persona!r} is not in personas"
        raise ValueError(msg)
    return cfg
