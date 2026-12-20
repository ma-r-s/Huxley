"""FakeRides: a scripted provider for tests and the browser smoke test.

A trip runs on its own clock: searching, a driver on the way, the driver at
the pickup, the ride, done. Faults on demand: `no_driver`, `unknown` (the
press goes through but its answer is lost), `signed_out`, `challenge`.
"""

from __future__ import annotations

import asyncio
import math
import time
from typing import TYPE_CHECKING, Any

from huxley_skill_rides.service import (
    BookingUnknownError,
    CancelResult,
    Car,
    ChoiceNeededError,
    FeeChangedError,
    Phase,
    Place,
    Point,
    PriceChangedError,
    Quote,
    RideError,
    RideOption,
    TripRef,
    TripState,
)

if TYPE_CHECKING:
    from collections.abc import Callable

_OPTIONS = (
    ("Economy", 14_900, 4, 4),
    ("Prioridad", 15_900, 2, 4),
    ("Moto", 7_900, 6, 1),
    ("Envios Moto", 7_950, 8, 0),  # packages: no seats, never offered as a ride
)


class FakeRides:
    def __init__(
        self,
        *,
        search_s: float = 20.0,
        to_pickup_s: float = 240.0,
        wait_s: float = 60.0,
        trip_s: float = 600.0,
        delay_s: float = 0.0,
        fault: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.search_s = search_s
        self.to_pickup_s = to_pickup_s
        self.wait_s = wait_s
        self.trip_s = trip_s
        self.delay_s = delay_s
        self.fault = fault
        self.clock = clock
        self.price_factor = 1.0  # > 1.1 makes `book` see a new price
        self.booked_at: float | None = None
        self.booked: list[str] = []  # every ride requested, in order
        self.cancelled = 0
        self.closed = False
        self.gone = False  # the trip vanishes from Uber (a driver's or Uber's cancel)
        # A kind of place with several near him: its query -> the names to ask from.
        self.several: dict[str, list[str]] = {}
        self.override: TripState | None = None  # what status says instead, while set
        self.reads: list[bool] = []  # `fresh` of every status read

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> FakeRides:
        def num(key: str, default: float) -> float:
            value = cfg.get(key, default)
            return float(value) if isinstance(value, int | float) else default

        fault = cfg.get("fault")
        return cls(
            search_s=num("search_s", 20.0),
            to_pickup_s=num("to_pickup_s", 240.0),
            wait_s=num("wait_s", 60.0),
            trip_s=num("trip_s", 600.0),
            delay_s=num("delay_s", 0.0),
            fault=fault if isinstance(fault, str) else None,
        )

    async def _work(self) -> None:
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if self.fault in ("signed_out", "challenge"):
            raise RideError(self.fault)

    async def warm(self) -> None:
        return None

    async def search(self, query: str, near: Point) -> Place:
        await self._work()
        if query.strip().lower() in ("nowhere", "ningun lado"):
            raise RideError("no_place", query)
        if query.strip().lower() in self.several:
            raise ChoiceNeededError(self.several[query.strip().lower()])
        return Place(query.strip().title(), "Faketown", Point(near.lat + 0.02, near.lng + 0.01))

    def _options(self) -> tuple[RideOption, ...]:
        return tuple(
            RideOption(name, round(price * self.price_factor), "COP", eta, 15, seats)
            for name, price, eta, seats in _OPTIONS
        )

    async def quote(self, pickup: Point, to: Place) -> Quote:
        await self._work()
        return Quote(Place("Calle 1 #2", "Faketown", pickup), to, self._options())

    async def book(self, quote: Quote, ride: str, *, max_price: int | None = None) -> TripRef:
        await self._work()
        asked = next((o for o in quote.options if o.name == ride), None)
        now = next((o for o in self._options() if o.name == ride), None)
        if asked is None or now is None:
            raise RideError("not_offered", ride)
        over = max_price is not None and now.price > max_price
        if over or abs(now.price - asked.price) > asked.price * 0.10:
            raise PriceChangedError(Quote(quote.pickup, quote.destination, self._options()))
        self.booked.append(ride)
        self.booked_at = self.clock()
        if self.fault == "unknown":
            raise BookingUnknownError("lost the answer")
        return TripRef(f"trip-{len(self.booked)}")

    async def status(self, *, fresh: bool = False) -> TripState:
        await self._work()
        self.reads.append(fresh)
        if self.override is not None:
            return self.override
        if self.gone:
            return TripState(Phase.NONE)
        if self.booked_at is None:
            return TripState(Phase.NONE)
        t = self.clock() - self.booked_at
        trip_id = f"trip-{len(self.booked)}"
        if t < self.search_s:
            return TripState(Phase.SEARCHING, trip_id)
        if self.fault == "no_driver":
            self.booked_at = None
            return TripState(Phase.NO_DRIVER, trip_id)
        t -= self.search_s
        car = Car("Chevrolet", "Spark", "white", "ABC123")
        if t < self.to_pickup_s:
            left = math.ceil((self.to_pickup_s - t) / 60)
            return TripState(Phase.MATCHED, trip_id, "Juan", car, pickup_min=left)
        t -= self.to_pickup_s
        if t < self.wait_s:
            return TripState(Phase.ARRIVED, trip_id, "Juan", car, pickup_min=0, pin="1234")
        t -= self.wait_s
        if t < self.trip_s:
            left = math.ceil((self.trip_s - t) / 60)
            return TripState(Phase.ON_TRIP, trip_id, "Juan", car, arrive_min=left)
        self.booked_at = None
        return TripState(Phase.NONE)

    async def cancel(self, *, confirm: bool, fee: str | None = None) -> CancelResult:
        await self._work()
        if self.booked_at is None:
            return CancelResult(False, None)
        late = self.clock() - self.booked_at > self.search_s + 120
        now = "$ 3.000" if late else None
        if confirm and now != fee:
            raise FeeChangedError(now)
        fee = now
        if confirm:
            self.booked_at = None
            self.cancelled += 1
        return CancelResult(confirm, fee)

    async def close(self) -> None:
        self.closed = True
