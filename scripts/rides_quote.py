"""Price a ride through the rides skill's own Uber connection (UberWeb), with
the session `scripts/uber_web_spike.py login` saved. Never books: this script
has no way to.

    uv run python scripts/rides_quote.py --to "Aeropuerto Vanguardia"
    uv run python scripts/rides_quote.py --to "Parque Los Fundadores" --from 4.15,-73.63
    uv run python scripts/rides_quote.py --status     # the trip Uber shows now, if any

Prints what the skill would read (rides, prices, minutes), never the
session. Screenshots of failures land in ~/.config/huxley-rides/runs/.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

from huxley_skill_rides.service import Point, RideError
from huxley_skill_rides.uber_web import UberWeb

HOME_DIR = Path.home() / ".config" / "huxley-rides"
SESSION = HOME_DIR / "session.json"
DEFAULT_FROM = Point(4.142, -73.626)  # Villavicencio centre, a public square


class _Log:
    async def ainfo(self, event: str, **fields: Any) -> None:
        print(f"  {event} {fields}", flush=True)

    adebug = awarning = aerror = aexception = ainfo


async def _load() -> str | None:
    return SESSION.read_text(encoding="utf-8") if SESSION.exists() else None


async def _save(value: str) -> None:
    fd = os.open(SESSION, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(value)


async def run(args: argparse.Namespace) -> int:
    uber = UberWeb(
        load_session=_load,
        save_session=_save,
        data_dir=HOME_DIR / "runs",
        logger=_Log(),  # type: ignore[arg-type]
        locale=args.locale,
        timezone="America/Bogota",
    )
    started = time.monotonic()
    try:
        if args.status:
            print(await uber.status())
            return 0
        here = DEFAULT_FROM
        if args.origin:
            lat, lng = (float(x) for x in args.origin.split(","))
            here = Point(lat, lng)
        place = await uber.search(args.to, here)
        print(f"to: {place.name} ({place.area}) after {time.monotonic() - started:.1f} s")
        quote = await uber.quote(here, place)
        print(
            f"from: {quote.pickup.name or '(no street)'} after {time.monotonic() - started:.1f} s"
        )
        for o in quote.options:
            print(
                f"  {o.name}: {o.price:,} {o.currency}, pickup {o.pickup_min} min,"
                f" trip {o.trip_min} min, seats {o.seats}"
            )
        return 0
    except RideError as exc:
        print(f"RideError {exc.kind}: {exc.detail}", file=sys.stderr)
        return 3
    finally:
        await uber.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--to", help="a place to search, as you'd say it")
    parser.add_argument("--from", dest="origin", help="pickup LAT,LNG (default: a public square)")
    parser.add_argument("--status", action="store_true", help="the trip Uber shows now")
    parser.add_argument("--locale", default="es-CO", help="the page's language (es-CO, en, es)")
    args = parser.parse_args()
    if not args.status and not args.to:
        parser.error("--to or --status")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
