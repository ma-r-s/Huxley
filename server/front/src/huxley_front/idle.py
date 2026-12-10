"""Is someone using their Huxley right now? A deploy waits until no.

The same three questions grandpa's deploy has asked since 2026-10
(`scripts/pi/deploy-remote.sh` busy()), now for any person (T1.66):

- did they press, or did their Huxley speak or start a stream, in the
  last 3 minutes (their log);
- is a stream still playing (the last stream event in this run's log is
  a start: the log is one file per run);
- is something already said waiting to be heard (`injects_waiting` on
  their `/health`, asked with their connect secret when they have one).
  2026-10-14 a fired timer was lost to a restart this way.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from huxley_front.people import log_path

if TYPE_CHECKING:
    from pathlib import Path

    from huxley_front.config import FrontConfig
    from huxley_front.db import Person
    from huxley_front.person_file import PersonSettings

ACTIVITY = ("coord.ptt_start", "server.tx.model_speaking", "server.tx.stream_started")
STREAM_END = "server.tx.stream_ended"
RECENT_SECONDS = 180
# The log is one file per run, read line by line from this far before its
# end: grandpa's deploy reads it whole, and his largest run log so far is
# 6 MB (2026-10-12); a stream that started earlier than the window would
# be missed.
TAIL_BYTES = 64 * 1024 * 1024
SECRET_HEADER = "X-Huxley-Connect-Secret"


def _events(path: Path, names: tuple[str, ...]) -> list[tuple[str, datetime]]:
    """(event, moment) for `names` in this run's log, in order."""
    out: list[tuple[str, datetime]] = []
    wanted = [name.encode() for name in names]
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - TAIL_BYTES))
            for raw in fh:
                if not any(name in raw for name in wanted):
                    continue
                try:
                    entry = json.loads(raw)
                    event = entry["event"]
                    moment = datetime.fromisoformat(entry["timestamp"])
                except (ValueError, KeyError, TypeError):
                    continue  # a line cut by the window, or not JSON
                if event in names:
                    out.append((event, moment if moment.tzinfo else moment.replace(tzinfo=UTC)))
    except FileNotFoundError:
        return []
    return out


def injects_waiting(person: Person, settings: PersonSettings) -> int:
    """`injects_waiting` from their `/health`; 0 when it doesn't answer
    (a Huxley that's down has nothing to lose to a restart)."""
    request = urllib.request.Request(f"http://127.0.0.1:{person.port}/health")
    if settings.wants_secret:
        request.add_header(SECRET_HEADER, person.connect_secret)
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            body = json.loads(response.read())
    except (OSError, ValueError, urllib.error.URLError):
        return 0
    waiting = body.get("injects_waiting") if isinstance(body, dict) else None
    return waiting if isinstance(waiting, int) else 0


def busy_reason(
    cfg: FrontConfig,
    person: Person,
    settings: PersonSettings,
    *,
    now: datetime | None = None,
) -> str | None:
    """Why a restart now would cut something, or None when it wouldn't."""
    now = now or datetime.now(UTC)
    events = _events(log_path(cfg, person.id), (*ACTIVITY, STREAM_END))
    activity = [moment for event, moment in events if event in ACTIVITY]
    if activity:
        age = (now - max(activity)).total_seconds()
        if age < RECENT_SECONDS:
            return f"pressed or spoke {max(0, int(age))} s ago"
    streams = [event for event, _ in events if event in ("server.tx.stream_started", STREAM_END)]
    if streams and streams[-1] == "server.tx.stream_started":
        return "a stream is playing"
    waiting = injects_waiting(person, settings)
    if waiting > 0:
        return f"{waiting} announcement(s) waiting to be heard"
    return None
