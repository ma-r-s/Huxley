"""What the rides skill asks of a ride provider (docs/rides.md, "The provider").

The skill owns the conversation and the trip; a provider only prices, books
and reports. Shaped like Uber's own Rides MCP tools (estimate, book, cancel),
so the day Uber opens booking it is a new provider and a config line.
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Point:
    lat: float
    lng: float

    def metres_to(self, other: Point) -> float:
        """Straight-line distance, good enough for "is this the same place"."""
        k = math.cos(math.radians((self.lat + other.lat) / 2))
        dy = (self.lat - other.lat) * 111_320
        dx = (self.lng - other.lng) * 111_320 * k
        return math.hypot(dx, dy)


@dataclass(frozen=True, slots=True)
class Place:
    """A place as the provider names it ("Aeropuerto Vanguardia- Villavicencio",
    area "Villavicencio, Meta")."""

    name: str
    area: str
    point: Point


@dataclass(frozen=True, slots=True)
class RideOption:
    name: str  # the provider's own name: "Economy", "Prioridad", "Moto"
    price: int  # whole currency units
    currency: str  # ISO 4217: "COP"
    pickup_min: int | None  # minutes until a car could be there
    trip_min: int | None  # minutes of driving
    seats: int | None


@dataclass(frozen=True, slots=True)
class Quote:
    pickup: Place
    destination: Place
    options: tuple[RideOption, ...]


@dataclass(frozen=True, slots=True)
class TripRef:
    id: str


class Phase(enum.StrEnum):
    SEARCHING = "searching"  # booked, no driver yet
    MATCHED = "matched"  # a driver is on the way
    ARRIVED = "arrived"  # the driver is at the pickup
    ON_TRIP = "on_trip"
    NO_DRIVER = "no_driver"
    NONE = "none"  # no active trip at the provider


@dataclass(frozen=True, slots=True)
class Car:
    make: str
    model: str
    color: str
    plate: str


@dataclass(frozen=True, slots=True)
class TripState:
    phase: Phase
    trip_id: str | None = None
    driver: str | None = None  # first name, as the provider gives it
    car: Car | None = None
    pickup_min: int | None = None  # minutes until the driver is there
    arrive_min: int | None = None  # minutes to the destination
    fare: str | None = None  # the provider's own text ("$ 14.948")
    pin: str | None = None


@dataclass(frozen=True, slots=True)
class CancelResult:
    cancelled: bool
    fee: str | None  # the provider's own text for what cancelling costs; None: free


class RideError(Exception):
    """Something the skill says aloud instead of crashing.

    `kind`: `signed_out` (sign in again on the computer), `challenge` (a check
    only a person can pass), `no_place`, `not_offered`, `no_browser` (the
    browser isn't installed), `not_supported` (this provider can't do it
    yet), `failed` (anything else, logged with `detail`).
    """

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind
        self.detail = detail


class BookingUnknownError(RideError):
    """The request was pressed and then something went wrong: it may or may
    not have gone through. Never retried; the skill reads the active trip."""

    def __init__(self, detail: str = "") -> None:
        super().__init__("unknown", detail)


class ChoiceNeededError(RideError):
    """His words fit several places of one kind ("the hospital", "a
    cinema"): nothing is picked; `choices` are their names, to ask which."""

    def __init__(self, choices: list[str]) -> None:
        super().__init__("choose", ", ".join(choices))
        self.choices = choices


class PriceChangedError(RideError):
    """The price moved more than the allowed share since the quote: nothing
    was pressed, and `quote` is the new one to ask about."""

    def __init__(self, quote: Quote) -> None:
        super().__init__("price_changed")
        self.quote = quote


class FeeChangedError(RideError):
    """Cancelling now costs something other than what the user was told:
    nothing was cancelled, and `fee` is what it costs now (None: free)."""

    def __init__(self, fee: str | None) -> None:
        super().__init__("fee_changed")
        self.fee = fee


class RideService(Protocol):
    async def warm(self) -> None:
        """Get ready (start a browser) while the skill waits for the location."""

    async def search(self, query: str, near: Point) -> Place:
        """The best place for `query` near `near`, as the provider ranks it."""

    async def quote(self, pickup: Point, to: Place) -> Quote:
        """Every ride the provider offers between the two, with prices."""

    async def book(self, quote: Quote, ride: str, *, max_price: int | None = None) -> TripRef:
        """Requests `ride` from `quote`, after reading the price again for the
        same pickup and destination. Raises `PriceChangedError` before
        pressing anything (moved over 10%, or over `max_price`),
        `BookingUnknownError` after."""

    async def status(self, *, fresh: bool = False) -> TripState:
        """The active trip, whatever it is (`Phase.NONE` without one).
        `fresh`: read it from Uber now, never from a recent answer."""

    async def cancel(self, *, confirm: bool, fee: str | None = None) -> CancelResult:
        """`confirm=False` only reads what cancelling would cost. With
        `confirm`, `fee` is what the user was told: anything else raises
        `FeeChangedError` and cancels nothing."""

    async def close(self) -> None: ...
