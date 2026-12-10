"""What reaches a person's walkie, through their Huxley's admin routes
(T1.66 plan v3, step 4): console lines, firmware updates and Wi-Fi.

Each was a shell script that took a person (`admin.sh`, `wifi.sh`, the
firmware recipe in scripts/pi/README.md); here they're verbs of
`huxley-users`, run on the Pi, so a secret (the admin token, a Wi-Fi
password) never sits on a command line, in shell history or in a log.
"""

from __future__ import annotations

import json
import re
import tarfile
from datetime import UTC, datetime, timedelta
from typing import IO, TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from huxley_front.ops import OpsError, admin

if TYPE_CHECKING:
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person

# The firmware's own rules (server/runtime/src/huxley/server/firmware.py):
# a version names the files, the image carries it at 0x30.
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
IMAGE_MAGIC = 0xE9
VERSION_SPAN = slice(0x30, 0x50)
IMAGE = "huxley-firmware.bin"
ELF = "huxley-firmware.elf"
MAX_BYTES = {IMAGE: 8 * 1024 * 1024, ELF: 128 * 1024 * 1024}

DAY_STARTS, NIGHT_STARTS = 7, 22  # their clock: a Wi-Fi try at night only, unless asked
WIFI_TRY_S = 300  # a bench window around a try: alerts stay quiet


class WalkieError(Exception):
    pass


def call(
    cfg: FrontConfig,
    person: Person,
    route: str,
    params: list[tuple[str, str]],
    *,
    timeout: float = 70,
) -> Any:
    """An admin route's answer, parsed; a refusal or no answer is an error."""
    try:
        status, body = admin(cfg, person, route, params, timeout=timeout)
    except OpsError as exc:
        raise WalkieError(str(exc)) from exc
    try:
        parsed: Any = json.loads(body)
    except ValueError:
        parsed = body
    if not 200 <= status < 300:
        why = parsed.get("error") if isinstance(parsed, dict) else None
        msg = f"{person.id}'s Huxley said {status}: {why or body.strip()[:200]}"
        raise WalkieError(msg)
    return parsed


def console(cfg: FrontConfig, person: Person, line: str, timeout_s: float | None = None) -> Any:
    params = [("line", line)]
    if timeout_s is not None:
        params.append(("timeout_s", f"{timeout_s:g}"))
    return call(cfg, person, "dev-cmd", params)


# -- firmware ------------------------------------------------------------


def image_version(image: bytes) -> str:
    """The version an ESP-IDF image carries (what the walkie will report)."""
    if len(image) < VERSION_SPAN.stop or image[0] != IMAGE_MAGIC:
        msg = "not an ESP32 app image"
        raise WalkieError(msg)
    version = image[VERSION_SPAN].split(b"\0", 1)[0].decode("ascii", "replace")
    if not VERSION_RE.fullmatch(version) or ".." in version:
        msg = f"the image's version isn't a usable name: {version!r}"
        raise WalkieError(msg)
    return version


def receive(stream: IO[bytes], firmware: Path, *, replace: bool = False) -> str:
    """Put a build (a tar of the image and its ELF, from the Mac) in their
    firmware folder, named after the version the image carries. Returns
    that version. Nothing else from the tar is ever written; a different
    build already under that name (maybe the one offered, or the one to
    roll back to) is kept unless `replace`."""
    got: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            for member in tar:
                name = member.name.removeprefix("./")
                if name not in MAX_BYTES or not member.isfile() or name in got:
                    msg = f"only {IMAGE} and {ELF}, once each: not {member.name!r}"
                    raise WalkieError(msg)
                if member.size > MAX_BYTES[name]:
                    msg = f"{name} is {member.size} bytes, more than a walkie build can be"
                    raise WalkieError(msg)
                f = tar.extractfile(member)
                if f is None:
                    msg = f"{name}: can't be read"
                    raise WalkieError(msg)
                got[name] = f.read()
    except tarfile.TarError as exc:
        msg = f"not a tar of the build: {exc}"
        raise WalkieError(msg) from exc
    if set(got) != set(MAX_BYTES):
        msg = f"a build is {IMAGE} and {ELF}; got {', '.join(sorted(got)) or 'nothing'}"
        raise WalkieError(msg)
    version = image_version(got[IMAGE])
    files = [(firmware / f"{version}.elf", got[ELF]), (firmware / f"{version}.bin", got[IMAGE])]
    for final, data in files:
        if not replace and final.is_file() and final.read_bytes() != data:
            msg = f"a different build is already called {version}: --replace puts this one there"
            raise WalkieError(msg)
    firmware.mkdir(parents=True, exist_ok=True)
    temps = []
    for final, data in files:
        tmp = final.with_name(f".{final.name}.tmp")
        tmp.write_bytes(data)
        temps.append((tmp, final))
    for tmp, final in temps:  # both written first; the image last, it's what's offered
        tmp.replace(final)
    return version


def firmware_text(status: dict[str, Any]) -> str:
    """`firmware ID status` for a terminal."""
    lines: list[str] = []
    walkie = status.get("walkie")
    if walkie:
        state = "connected" if walkie.get("connected") else "not connected"
        slot = ", ".join(str(walkie[k]) for k in ("slot", "slot_state") if walkie.get(k))
        lines.append(
            f"walkie   {state} · {walkie.get('version') or '?'}"
            + (f" ({slot})" if slot else "")
            + f" · last hello {walkie.get('hello_at') or '?'}"
        )
    else:
        lines.append("walkie   no hello since their Huxley started")
    offer = status.get("offer")
    if offer:
        lines.append(
            f"offer    {offer['version']}"
            + (" (forced)" if offer.get("force") else "")
            + (f", after {offer['previous']}" if offer.get("previous") else "")
        )
    else:
        lines.append("offer    none")
    pending = status.get("pending")
    if pending:
        lines.append(
            f"pending  {pending.get('version')}: waiting for {pending.get('waiting_for')}"
        )
    files = sorted(
        {
            f["name"].rsplit(".", 1)[0]
            for f in status.get("files") or []
            if f["name"].endswith(".bin")
        }
    )
    lines.append("builds   " + (", ".join(files) if files else "none on the Pi"))
    if not status.get("token_configured"):
        lines.append("note     no device token: the walkie can't download a build")
    return "\n".join(lines)


# -- Wi-Fi -----------------------------------------------------------------


def _hex(text: str) -> str:
    return text.encode("utf-8").hex()


def check_ssid(ssid: str) -> None:
    n = len(ssid.encode("utf-8"))
    if not 1 <= n <= 32:
        msg = f"a network name is 1 to 32 bytes (this one: {n})"
        raise WalkieError(msg)


def check_password(password: str) -> None:
    n = len(password.encode("utf-8"))
    if n == 0:
        # The walkie joins WPA2 or better only (F-0036): no open networks.
        msg = "the walkie only joins networks with a password (WPA2 or better)"
        raise WalkieError(msg)
    if not 8 <= n <= 64:
        msg = f"a Wi-Fi password is 8 to 64 characters (this one: {n})"
        raise WalkieError(msg)


def wifi_add_line(ssid: str, password: str) -> str:
    return f"wifi addhex {_hex(ssid)} {_hex(password)}"


def wifi_forget_line(ssid: str) -> str:
    return f"wifi forget {_hex(ssid)}"


def daytime(timezone: str | None, now: datetime) -> bool:
    """Daytime on their clock (UTC when it isn't known)."""
    try:
        zone = ZoneInfo(timezone or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    return DAY_STARTS <= now.astimezone(zone).hour < NIGHT_STARTS


def bench_mark(logs: Path, what: str, now: datetime) -> None:
    """A bench window in their logs: the caregiver's page keeps phone
    alerts quiet through it (scripts/pi/README.md, bench.jsonl)."""
    stamp = "%Y-%m-%dT%H:%M:%SZ"
    entry = {
        "start": now.astimezone(UTC).strftime(stamp),
        "end": (now + timedelta(seconds=WIFI_TRY_S)).astimezone(UTC).strftime(stamp),
        "what": what,
    }
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / "bench.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def walkie_wifi_line(raw: str) -> str | None:
    """The walkie's own `wifi.*` line, from one of their Huxley's log lines."""
    try:
        entry = json.loads(raw)
    except ValueError:
        return None
    line = entry.get("line") if isinstance(entry, dict) else None
    return line if isinstance(line, str) and line.startswith("wifi.") else None
