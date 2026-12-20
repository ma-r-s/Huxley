"""The rides skill: price a ride from where you are, book it on a plain yes,
and hear what matters until you're there (T1.71, docs/rides.md).

It owns the conversation and the trip; a `RideService` does the pricing and
booking (`UberWeb`: Uber's web page; `FakeRides`: a script for tests).

Three rules carry the weight:

- Nothing is booked without a plain yes (`yes.verdict`), given after the
  question had time to be said, within `_QUOTE_S` of it.
- A booking can't happen twice: the trip is saved as `requesting` before
  anything is pressed; after the press, a problem means "don't know", never
  "try again", and the trip is read back from the provider.
- He hears a change when he's in the app, once: an announcement that wasn't
  heard is said again, built fresh, when the watch connects again.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar

from huxley_sdk import (
    AudioStream,
    BackgroundTaskHandle,
    ContentType,
    InjectOutcome,
    SkillContext,
    SkillLogger,
    ToolDefinition,
    ToolResult,
)
from huxley_skill_rides import texts
from huxley_skill_rides.fake import FakeRides
from huxley_skill_rides.service import (
    BookingUnknownError,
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
    RideService,
    TripState,
)
from huxley_skill_rides.tone import NOTE
from huxley_skill_rides.yes import fold, verdict

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Coroutine

# The skill's trip phases: the provider's, plus what only the skill knows.
REQUESTING = "requesting"  # being pressed, or pressed and not seen at the provider yet
SEARCHING = Phase.SEARCHING.value
MATCHED = Phase.MATCHED.value
ARRIVED = Phase.ARRIVED.value
ON_TRIP = Phase.ON_TRIP.value
FINISHED = "finished"
NO_DRIVER = Phase.NO_DRIVER.value
CANCELLED = "cancelled"  # by him, through `ride_cancel`
GONE = "gone"  # no longer at the provider, twice in a row, and not by him
FAILED = "failed"  # never seen at the provider after the press
UNKNOWN = "unknown"  # lost the provider's view mid-trip
OPEN = frozenset({REQUESTING, SEARCHING, MATCHED, ARRIVED, ON_TRIP})
ENDED = frozenset({FINISHED, NO_DRIVER, CANCELLED, GONE, FAILED, UNKNOWN})
# Ended, but Uber may still have a trip the skill lost: asked again on demand.
UNSURE = frozenset({GONE, FAILED, UNKNOWN})

_CANCEL_WORDS = frozenset({"cancel", "cancela", "cancelalo", "cancelelo", "cancelala", "cancelar"})

_CONFIG_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "provider": {"enum": ["uber_web", "fake"], "default": "uber_web", "title": "Provider"},
        "ride_type": {"type": "string", "default": "Economy", "title": "Usual ride"},
        "max_fare": {
            "type": "integer",
            "minimum": 0,
            "title": "Most it books (currency units); above it, it only says the price",
        },
        "max_accuracy_m": {
            "type": "number",
            "default": 150,
            "title": "A fix worse than this asks where to pick you up",
        },
        "places": {
            "type": "object",
            "title": "Saved places: name to {lat, lng}",
            "additionalProperties": {
                "type": "object",
                "properties": {"lat": {"type": "number"}, "lng": {"type": "number"}},
                "required": ["lat", "lng"],
            },
        },
        "area": {
            "type": "object",
            "title": "Where to search a pickup said by name when the watch has no fix",
            "properties": {"lat": {"type": "number"}, "lng": {"type": "number"}},
        },
        "uber": {"type": "object", "title": "UberWeb: locale, timezone"},
        "fake": {"type": "object", "title": "FakeRides timeline and fault (tests, smoke)"},
    },
}


@dataclass(slots=True)
class _Ask:
    """A price said to him, waiting for his yes."""

    quote: Quote
    option: RideOption
    said: str
    at: float  # monotonic, when it was said
    wait: float  # no answer sooner than this can be his


@dataclass(slots=True)
class _Trip:
    """The trip as the skill keeps it (storage key `trip`): enough to pick it
    back up after a restart and to say it as it is now. Times are wall clock."""

    phase: str
    ride: str
    price: int
    currency: str
    pickup: str
    destination: str
    booked_at: float
    phase_at: float
    trip_id: str | None = None
    driver: str | None = None
    car: dict[str, str] | None = None
    pickup_min: int | None = None
    arrive_min: int | None = None
    fare: str | None = None
    pin: str | None = None
    headline: str = ""  # what is worth telling now ("" while nothing is)
    heard: str = ""  # the headline he last heard
    tried: str = ""  # the headline last announced, heard or not
    lost_driver: bool = False  # a driver had it, and Uber is looking again

    @classmethod
    def load(cls, raw: str) -> _Trip | None:
        try:
            data = json.loads(raw)
            known = {f.name for f in fields(cls)}
            return cls(**{k: v for k, v in data.items() if k in known})
        except (ValueError, TypeError):
            return None

    def dump(self) -> str:
        return json.dumps(asdict(self))

    def car_obj(self) -> Car | None:
        return Car(**self.car) if self.car else None


@dataclass(slots=True)
class _Clocks:
    """Wall and monotonic time, replaceable in tests."""

    wall: Any = field(default=time.time)
    mono: Any = field(default=time.monotonic)


def _headline(trip: _Trip) -> str:
    """What is worth telling about this trip now; "" for nothing. A new
    driver (the first one cancelled) is a new headline, and so is the
    driver being about a minute away."""
    if trip.phase == SEARCHING and trip.lost_driver:
        return "searching_again"
    if trip.phase == MATCHED:
        plate = (trip.car or {}).get("plate", "")
        near = trip.pickup_min is not None and trip.pickup_min <= 1
        return f"{'near' if near else 'matched'}:{trip.driver or ''}:{plate}"
    if trip.phase == ARRIVED or trip.phase in ENDED:
        return trip.phase
    return ""


class RidesSkill:
    config_schema: ClassVar[dict[str, Any] | None] = _CONFIG_SCHEMA
    data_schema_version: ClassVar[int] = 1

    _QUOTE_S: ClassVar[float] = 45.0  # a price waits this long for his yes
    _ANSWER_S: ClassVar[float] = 3.0  # no yes sooner than this is his
    _SAID_PER_S: ClassVar[float] = 15.0  # characters a second, the question being said
    _LOCATE_S: ClassVar[float] = 10.0  # the watch gives up at 8 s
    _QUOTE_CAP_S: ClassVar[float] = 28.0  # the waiting cue stops at 30 s
    _BOOK_CAP_S: ClassVar[float] = 75.0
    _STATUS_CAP_S: ClassVar[float] = 45.0
    _POLL_S: ClassVar[dict[str, float]] = {
        REQUESTING: 10.0,
        SEARCHING: 10.0,
        MATCHED: 15.0,
        ARRIVED: 15.0,
        ON_TRIP: 60.0,
    }
    _REQUEST_GRACE_S: ClassVar[float] = 90.0  # pressed, and never seen at the provider
    _MISSES_UNKNOWN: ClassVar[int] = 6  # status failures in a row: lost track
    _TONE_EVERY_S: ClassVar[float] = 3.0
    _TONE_MAX_S: ClassVar[float] = 360.0
    _ANNOUNCE_EXPIRY: ClassVar[timedelta] = timedelta(seconds=90)
    _REMEMBER_ENDED_S: ClassVar[float] = 1800.0  # an ended trip is still told, and asked about

    def __init__(self, *, provider: RideService | None = None, clocks: _Clocks | None = None):
        self._given = provider
        self._provider: RideService | None = provider
        self._clock = clocks or _Clocks()
        self._ctx: SkillContext | None = None
        self._logger: SkillLogger | None = None
        self._language = "en"
        self._ride_type = "Economy"
        self._max_fare: int | None = None
        self._max_accuracy_m = 150.0
        self._places: dict[str, Point] = {}
        self._area: Point | None = None
        self._ask: _Ask | None = None
        self._cancel_at: float | None = None
        self._trip: _Trip | None = None
        self._locating: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._locates = False  # the connected client answers `location.wanted`
        self._last_fix: Point | None = None
        self._watch: BackgroundTaskHandle | None = None
        self._watching = False
        self._announcing = False  # an announcement task is running (one at a time)
        self._announce_task: asyncio.Task[None] | None = None
        self._announcing_headline = ""
        self._none_seen = 0  # status readings in a row with no trip, while one is open
        self._cancel_fee: str | None = None  # the fee he was told when asked to confirm
        self._tone_stop = asyncio.Event()
        self._tone_started = 0.0
        self._tasks: set[asyncio.Task[None]] = set()

    # -- lifecycle -----------------------------------------------------------

    @property
    def name(self) -> str:
        return "rides"

    @property
    def tools(self) -> list[ToolDefinition]:
        return texts.tools(self._language)

    async def setup(self, ctx: SkillContext) -> None:
        self._ctx = ctx
        self._logger = ctx.logger
        self._language = ctx.language
        self._read_config(ctx.config)
        if self._provider is None:
            self._provider = self._make_provider(ctx)
        ctx.subscribe_client_event("location", self._on_location)
        ctx.subscribe_client_event("device", self._on_device)
        raw = await ctx.storage.get_setting("trip")
        self._trip = _Trip.load(raw) if raw else None
        # Where a pickup said by name is searched when no fix comes now:
        # the last one kept, so nobody has to type their coordinates.
        kept = await ctx.storage.get_setting("last_fix")
        with contextlib.suppress(ValueError):
            self._last_fix = _point(json.loads(kept)) if kept else self._last_fix
        if self._trip is not None and self._trip.phase in OPEN:
            self._start_watch()
        await ctx.logger.ainfo(
            "rides.setup",
            provider=type(self._provider).__name__,
            trip=self._trip.phase if self._trip else None,
            places=len(self._places),
            max_fare=self._max_fare,
        )

    async def reconfigure(self, ctx: SkillContext) -> None:
        self._ctx = ctx
        self._language = ctx.language
        self._read_config(ctx.config)

    async def teardown(self) -> None:
        if self._watch is not None:
            self._watch.cancel()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.wait(self._tasks, timeout=2.0)
        self._tone_stop.set()
        if self._provider is not None:
            with contextlib.suppress(Exception):
                await self._provider.close()

    def prompt_context(self) -> str:
        trip = self._trip
        if trip is None or trip.phase not in OPEN:
            return ""
        line = self._status_line(trip)
        if texts.lang_of(self._language) == "es":
            return f"El usuario tiene un viaje de Uber en curso: {line}"
        return f"The user has an Uber ride under way: {line}"

    def _read_config(self, cfg: dict[str, Any]) -> None:
        ride = cfg.get("ride_type")
        self._ride_type = ride if isinstance(ride, str) and ride.strip() else "Economy"
        cap = cfg.get("max_fare")
        self._max_fare = cap if isinstance(cap, int) and cap > 0 else None
        acc = cfg.get("max_accuracy_m")
        self._max_accuracy_m = float(acc) if isinstance(acc, int | float) and acc > 0 else 150.0
        self._places = {}
        places = cfg.get("places")
        if isinstance(places, dict):
            for key, value in places.items():
                point = _point(value)
                if isinstance(key, str) and point is not None:
                    self._places[fold(key).strip()] = point
        self._area = _point(cfg.get("area"))

    def _make_provider(self, ctx: SkillContext) -> RideService:
        cfg = ctx.config
        if cfg.get("provider") == "fake":
            fake = cfg.get("fake")
            return FakeRides.from_config(fake if isinstance(fake, dict) else {})
        from huxley_skill_rides.uber_web import UberWeb  # the browser only when used

        uber = cfg.get("uber")
        opts = uber if isinstance(uber, dict) else {}
        return UberWeb(
            load_session=partial(ctx.secrets.get, "uber_session"),
            save_session=partial(ctx.secrets.set, "uber_session"),
            data_dir=ctx.persona_data_dir / "rides",
            logger=ctx.logger,
            # The page in the persona's language, on the person's clock (the
            # process TZ the front writes): nothing here is one person's.
            locale=str(opts.get("locale") or ctx.language or "en"),
            timezone=str(opts.get("timezone") or os.environ.get("TZ") or "") or None,
        )

    def _spawn(self, coro: Coroutine[Any, Any, None], name: str) -> asyncio.Task[None]:
        """A tracked task; a crash in it is logged, not lost."""

        async def run() -> None:
            try:
                await coro
            except Exception:
                if self._logger is not None:
                    await self._logger.aexception("rides.task_failed", task=name)

        task = asyncio.create_task(run(), name=f"rides-{name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # -- tools ---------------------------------------------------------------

    async def handle(self, tool_name: str, args: dict[str, Any]) -> ToolResult:
        def arg(key: str) -> str:
            value = args.get(key)
            return value.strip() if isinstance(value, str) else ""

        if tool_name == "ride_quote":
            return await self._quote(arg("destination"), arg("ride_type"), arg("pickup"))
        if tool_name == "ride_book":
            return await self._book(arg("answer"))
        if tool_name == "ride_status":
            return await self._status()
        if tool_name == "ride_cancel":
            return await self._cancel(arg("answer"))
        return _result({"ok": False, "error": f"unknown tool {tool_name}"})

    def _say(self, key: str, *, ok: bool = False, **fmt: Any) -> ToolResult:
        return _result({"ok": ok, "say": texts.say(key, self._language, **fmt)})

    async def _failure(self, exc: RideError, *, tool: str, query: str = "") -> ToolResult:
        assert self._logger is not None
        if isinstance(exc, ChoiceNeededError):
            # Not a failure: several places fit his words, so he picks.
            await self._logger.ainfo("rides.choices", tool=tool, count=len(exc.choices))
            line = texts.say(
                "choose", self._language, places=texts.listing(exc.choices, self._language)
            )
            return _result({"ok": True, "say": line, "choices": exc.choices})
        await self._logger.awarning(
            "rides.failed", tool=tool, kind=exc.kind, detail=exc.detail[:200] or None
        )
        if exc.kind == "no_place":
            return self._say("no_place", query=query or exc.detail)
        key = exc.kind if exc.kind in ("signed_out", "challenge", "no_browser") else "failed"
        return self._say(key)

    def _open_trip(self) -> _Trip | None:
        trip = self._trip
        return trip if trip is not None and trip.phase in OPEN else None

    # ride_quote

    async def _quote(self, destination: str, ride_type: str, pickup_said: str) -> ToolResult:
        assert self._provider is not None
        assert self._logger is not None
        if (trip := self._open_trip()) is not None:
            return self._say("trip_open", status=self._status_line(trip))
        if not destination:
            return self._say("nothing_to_book")
        self._ask = None
        provider = self._provider
        started = self._clock.mono()
        self._spawn(self._warm(), "warm")
        try:
            async with asyncio.timeout(self._QUOTE_CAP_S):
                pickup = await self._pickup(pickup_said)
                if isinstance(pickup, str):
                    return self._say(pickup)
                saved = self._saved(destination)
                to = (
                    Place(destination, "", saved)
                    if saved is not None
                    else await provider.search(destination, pickup)
                )
                quote = await provider.quote(pickup, to)
        except TimeoutError:
            await self._logger.awarning("rides.quote_slow", cap_s=self._QUOTE_CAP_S)
            return self._say("slow")
        except RideError as exc:
            return await self._failure(exc, tool="ride_quote", query=destination)
        seconds = round(self._clock.mono() - started, 1)
        rideable = [o for o in quote.options if o.seats != 0]
        await self._logger.ainfo(
            "rides.quoted",
            destination=quote.destination.name,
            options=len(rideable),
            seconds=seconds,
            saved_place=saved is not None,
        )
        if not rideable:
            return self._say("nothing_offered")
        option = _choose(rideable, ride_type or self._ride_type)
        if option is None and ride_type:
            return self._say(
                "not_offered",
                asked=ride_type,
                offered=texts.listing([o.name for o in rideable], self._language),
            )
        option = option or rideable[0]
        return await self._offer(quote, option, rideable, key="quote")

    async def _offer(
        self, quote: Quote, option: RideOption, rideable: list[RideOption], *, key: str
    ) -> ToolResult:
        assert self._logger is not None
        price = texts.money(option.price, option.currency, self._language)
        fmt: dict[str, Any] = {
            "ride": option.name,
            "pickup": quote.pickup.name or texts.say("here", self._language),
            "destination": quote.destination.name,
            "price": price,
            "wait": texts.minutes(option.pickup_min or 0, self._language),
        }
        if self._max_fare is not None and option.price > self._max_fare:
            cap = texts.money(self._max_fare, option.currency, self._language)
            await self._logger.ainfo("rides.over_cap", ride=option.name, price=option.price)
            return self._say("over_cap", cap=cap, **fmt)
        if key == "quote" and option.pickup_min is None:
            key = "quote_no_eta"
        line = texts.say(key, self._language, **fmt)
        wait = max(self._ANSWER_S, len(line) / self._SAID_PER_S)
        self._ask = _Ask(quote, option, line, self._clock.mono(), wait)
        await self._logger.ainfo(
            "rides.asked",
            ride=option.name,
            price=option.price,
            currency=option.currency,
            pickup_min=option.pickup_min,
            again=key != "quote" and key != "quote_no_eta",
        )
        return _result(
            {
                "ok": True,
                "say": line,
                "on_yes": "ride_book",
                "ride": option.name,
                "price": option.price,
                "currency": option.currency,
                "pickup_minutes": option.pickup_min,
                "trip_minutes": option.trip_min,
                "pickup": quote.pickup.name,
                "destination": quote.destination.name,
                "other_rides": [
                    {"ride": o.name, "price": o.price} for o in rideable if o is not option
                ],
            }
        )

    async def _warm(self) -> None:
        assert self._provider is not None
        try:
            await self._provider.warm()
        except RideError as exc:  # the quote meets it and says it
            assert self._logger is not None
            await self._logger.ainfo("rides.warm_failed", kind=exc.kind)

    def _saved(self, said: str) -> Point | None:
        words = fold(said).split()
        while words and words[0] in ("my", "mi", "a", "to", "la", "el", "the"):
            words = words[1:]
        return self._places.get(" ".join(words))

    async def _pickup(self, said: str) -> Point | str:
        """Where to pick him up: what he said (a saved place, or a place
        searched near his last fix or the configured area), else the watch's
        fix. A string is the line to say instead."""
        assert self._provider is not None
        if said:
            saved = self._saved(said)
            if saved is not None:
                return saved
            near = self._last_fix or self._area
            if near is None:
                return "no_location"
            return (await self._provider.search(said, near)).point
        return await self._locate()

    async def _locate(self) -> Point | str:
        assert self._ctx is not None
        assert self._logger is not None
        if not self._locates:
            await self._logger.ainfo("rides.location_unavailable", reason="client")
            return "no_location"
        ask_id = uuid.uuid4().hex[:10]
        answer: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._locating[ask_id] = answer
        started = self._clock.mono()
        try:
            await self._ctx.emit_server_event("location.wanted", {"id": ask_id})
            await self._logger.ainfo("rides.location_wanted", id=ask_id)
            data = await asyncio.wait_for(answer, self._LOCATE_S)
        except TimeoutError:
            await self._logger.ainfo("rides.location_answered", id=ask_id, error="timeout")
            return "no_location"
        finally:
            self._locating.pop(ask_id, None)
        waited_ms = round((self._clock.mono() - started) * 1000)
        error = data.get("error")
        if error:
            await self._logger.ainfo(
                "rides.location_answered", id=ask_id, error=str(error)[:40], waited_ms=waited_ms
            )
            return "location_denied" if error == "denied" else "no_location"
        lat, lng = _number(data.get("lat")), _number(data.get("lng"))
        accuracy, age_ms = _number(data.get("accuracy_m")), _number(data.get("age_ms"))
        problem = None
        if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            problem = "unreadable"
        elif accuracy is None or accuracy > self._max_accuracy_m:
            problem = "poor_fix"
        elif age_ms is not None and age_ms > 5 * 60_000:
            problem = "stale"
        await self._logger.ainfo(
            "rides.location_answered",
            id=ask_id,
            accuracy_m=accuracy,
            age_ms=age_ms,
            waited_ms=waited_ms,
            error=problem,
        )
        if problem is not None or lat is None or lng is None:
            return "no_location"
        self._last_fix = Point(lat, lng)
        if self._ctx is not None:
            await self._ctx.storage.set_setting("last_fix", json.dumps({"lat": lat, "lng": lng}))
        return self._last_fix

    async def _on_location(self, data: dict[str, Any]) -> None:
        answer = self._locating.get(str(data.get("id", "")))
        if answer is not None and not answer.done():
            answer.set_result(data)
        elif self._logger is not None:
            await self._logger.ainfo("rides.location_unasked", id=str(data.get("id", ""))[:20])

    async def _on_device(self, data: dict[str, Any]) -> None:
        """A device connected (the watch sends this after every hello). If a
        change he hasn't heard is waiting, say the trip as it is now."""
        self._locates = data.get("location") in ("1", 1, True)
        trip = self._trip
        unheard = trip is not None and trip.headline and trip.headline != trip.heard
        if self._logger is not None:
            await self._logger.ainfo(
                "rides.device",
                shell=str(data.get("shell", ""))[:40] or None,
                locates=self._locates,
                unheard=trip.headline if unheard and trip is not None else None,
            )
        if trip is not None and trip.phase in OPEN:
            self._start_watch()
        if unheard:
            self._announce_soon()

    # ride_book

    async def _book(self, answer: str) -> ToolResult:
        assert self._provider is not None
        assert self._logger is not None
        if (trip := self._open_trip()) is not None:
            return self._say("trip_open", status=self._status_line(trip))
        ask = self._ask
        if ask is None:
            await self._logger.ainfo("rides.book_held", why="nothing_asked")
            return self._say("nothing_to_book")
        age = self._clock.mono() - ask.at
        if age > self._QUOTE_S:
            self._ask = None
            await self._logger.ainfo("rides.book_held", why="stale", age_s=round(age, 1))
            return self._say("quote_stale")
        held = "not_answered" if age < ask.wait else verdict(answer)
        if held:
            await self._logger.ainfo("rides.book_held", why=held, age_s=round(age, 1))
            if held == "said_no":
                self._ask = None
                return self._say("not_booked", ok=True)
            rideable = [o for o in ask.quote.options if o.seats != 0]
            return await self._offer(ask.quote, ask.option, rideable, key="quote_again")
        # Uber may have a trip the skill doesn't know about (booked in the
        # app, or one it lost track of): never press while one is active.
        try:
            current = await asyncio.wait_for(self._provider.status(), self._STATUS_CAP_S)
        except TimeoutError:
            await self._logger.awarning("rides.book_held", why="status_slow")
            return self._say("slow")
        except RideError as exc:
            return await self._failure(exc, tool="ride_book")
        self._ask = None  # before the wait: a second yes books nothing
        if current.phase != Phase.NONE:
            await self._logger.ainfo("rides.book_held", why="trip_at_uber")
            adopted = await self._adopt(current)
            return self._say("trip_open", status=self._status_line(adopted))
        now = self._clock.wall()
        trip = _Trip(
            phase=REQUESTING,
            ride=ask.option.name,
            price=ask.option.price,
            currency=ask.option.currency,
            pickup=ask.quote.pickup.name,
            destination=ask.quote.destination.name,
            booked_at=now,
            phase_at=now,
        )
        self._trip = trip
        await self._save()  # before anything is pressed
        await self._logger.ainfo("rides.booking", ride=trip.ride, price=trip.price)
        try:
            ref = await asyncio.wait_for(
                self._provider.book(ask.quote, ask.option.name, max_price=self._max_fare),
                self._BOOK_CAP_S,
            )
        except asyncio.CancelledError:
            # The turn was cut off (a reconnect, a reset) mid-booking: it may
            # have been pressed. Follow it like a lost answer, then let go.
            trip.booked_at = self._clock.wall()
            await self._save()
            self._start_watch()
            raise
        except PriceChangedError as exc:
            await self._forget_trip()
            rideable = [o for o in exc.quote.options if o.seats != 0]
            option = _choose(rideable, ask.option.name)
            await self._logger.ainfo(
                "rides.price_changed",
                ride=ask.option.name,
                was=ask.option.price,
                now=option.price if option else None,
            )
            if option is None:
                return self._say(
                    "not_offered",
                    asked=ask.option.name,
                    offered=texts.listing([o.name for o in rideable], self._language),
                )
            return await self._offer(exc.quote, option, rideable, key="price_changed")
        except (BookingUnknownError, TimeoutError) as exc:
            detail = exc.detail if isinstance(exc, RideError) else "timeout"
            await self._logger.awarning("rides.book_unknown", detail=detail[:200])
            trip.booked_at = self._clock.wall()  # the grace runs from the press, at the latest
            await self._save()
            self._start_watch()
            return self._say("book_unknown")
        except RideError as exc:  # nothing was pressed
            await self._forget_trip()
            return await self._failure(exc, tool="ride_book")
        trip.trip_id = ref.id
        await self._save()
        await self._logger.ainfo("rides.booked", ride=trip.ride, price=trip.price)
        self._tone_stop.clear()
        self._tone_started = self._clock.mono()
        self._start_watch()
        label = (
            "Buscando conductor" if texts.lang_of(self._language) == "es" else "Finding a driver"
        )
        return ToolResult(
            output=json.dumps(
                {"ok": True, "say": texts.say("booking", self._language), "booked": True},
                ensure_ascii=False,
            ),
            side_effect=AudioStream(
                factory=self._tone, content_type=ContentType.MIXABLE, label=label
            ),
        )

    async def _tone(self) -> AsyncIterator[bytes]:
        """One soft note every few seconds while Uber looks for a driver. Ends
        itself (a mixable stream only ducks under an announcement): a driver,
        a failure, or `_TONE_MAX_S`. Called again on resume: reads live state."""
        while (
            self._trip is not None
            and self._trip.phase in (REQUESTING, SEARCHING)
            and not self._tone_stop.is_set()
            and self._clock.mono() - self._tone_started < self._TONE_MAX_S
        ):
            yield NOTE
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._tone_stop.wait(), self._TONE_EVERY_S)

    # ride_status

    async def _status(self) -> ToolResult:
        assert self._provider is not None
        assert self._logger is not None
        trip = self._trip
        if trip is not None and trip.phase in OPEN:
            self._start_watch()
            with contextlib.suppress(RideError, TimeoutError):
                await self._apply(
                    await asyncio.wait_for(self._provider.status(), self._STATUS_CAP_S),
                    announce=False,
                )
            return await self._told(trip)
        recent = trip is not None and self._clock.wall() - trip.phase_at < self._REMEMBER_ENDED_S
        if trip is not None and recent and trip.phase not in UNSURE:
            return await self._told(trip)
        # No trip, or one the skill may have lost: ask Uber.
        try:
            state = await asyncio.wait_for(self._provider.status(fresh=True), self._STATUS_CAP_S)
        except (RideError, TimeoutError) as exc:
            if trip is not None and recent:
                return await self._told(trip)
            if isinstance(exc, TimeoutError):
                return self._say("slow")
            return await self._failure(exc, tool="ride_status")
        if state.phase == Phase.NONE:
            if trip is not None and recent:
                return await self._told(trip)
            return self._say("no_trip", ok=True)
        return await self._told(await self._adopt(state))

    async def _adopt(self, state: TripState) -> _Trip:
        """Follows a trip Uber has that the skill doesn't (booked in the app,
        or lost track of) from now on."""
        assert self._logger is not None
        now = self._clock.wall()
        trip = _Trip(
            phase=REQUESTING, ride="", price=0, currency="", pickup="", destination="",
            booked_at=now, phase_at=now, trip_id=state.trip_id or "at-uber",
        )  # fmt: skip
        self._trip = trip
        self._none_seen = 0
        await self._apply(state, announce=False)
        trip.heard = trip.headline  # what's said next is the trip as it is now
        await self._save()
        await self._logger.ainfo("rides.adopted", phase=trip.phase)
        self._start_watch()
        return trip

    async def _told(self, trip: _Trip) -> ToolResult:
        """Says the trip as it is; he has heard its headline now."""
        line = self._status_line(trip)
        if trip.headline and trip.headline != trip.heard:
            trip.heard = trip.headline
            await self._save()
        task = self._announce_task
        if task is not None and not task.done() and self._announcing_headline == trip.headline:
            task.cancel()  # withdraws the same news, still waiting to be said
        return _result({"ok": True, "say": line, "phase": trip.phase})

    # ride_cancel

    async def _cancel(self, answer: str) -> ToolResult:
        assert self._provider is not None
        assert self._logger is not None
        trip = self._open_trip()
        if trip is None:
            self._cancel_at = None
            return self._say("no_trip_to_cancel")
        asked = self._cancel_at
        if asked is not None and self._clock.mono() - asked < self._QUOTE_S and answer:
            if self._clock.mono() - asked < self._ANSWER_S:
                held: str | None = "not_answered"
            else:
                held = verdict(answer, also_yes=_CANCEL_WORDS)
            if held is None:
                self._cancel_at = None
                try:
                    result = await asyncio.wait_for(
                        self._provider.cancel(confirm=True, fee=self._cancel_fee),
                        self._STATUS_CAP_S,
                    )
                except FeeChangedError as exc:
                    await self._logger.ainfo("rides.cancel_held", why="fee_changed")
                    self._cancel_at = self._clock.mono()
                    self._cancel_fee = exc.fee
                    if exc.fee:
                        return self._say("cancel_fee_now", ok=True, fee=exc.fee)
                    return self._say("cancel_ask_free", ok=True)
                except (RideError, TimeoutError) as exc:
                    kind = exc.kind if isinstance(exc, RideError) else "timeout"
                    await self._logger.awarning("rides.cancel_failed", kind=kind)
                    return self._say("cancel_not_here")
                if not result.cancelled:
                    return self._say("cancel_not_here")
                await self._set_phase(trip, CANCELLED, announce=False)
                trip.heard = trip.headline  # he hears it now
                await self._save()
                await self._logger.ainfo("rides.cancelled", fee=result.fee is not None)
                return self._say("cancelled", ok=True)
            await self._logger.ainfo("rides.cancel_held", why=held)
            if held == "said_no":
                self._cancel_at = None
                return self._say("not_cancelled", ok=True)
        try:
            result = await asyncio.wait_for(
                self._provider.cancel(confirm=False), self._STATUS_CAP_S
            )
        except (RideError, TimeoutError) as exc:
            kind = exc.kind if isinstance(exc, RideError) else "timeout"
            await self._logger.ainfo("rides.cancel_unavailable", kind=kind)
            return self._say("cancel_not_here")
        self._cancel_at = self._clock.mono()
        self._cancel_fee = result.fee
        if result.fee:
            return self._say("cancel_ask_fee", ok=True, fee=result.fee)
        return self._say("cancel_ask_free", ok=True)

    # -- the trip ------------------------------------------------------------

    def _start_watch(self) -> None:
        if self._watching or self._ctx is None:
            return
        self._watching = True
        self._watch = self._ctx.background_task(
            "rides.watch", self._watch_trip, restart_on_crash=False
        )

    async def _watch_trip(self) -> None:
        """Asks the provider how the trip goes until it ends: every 10 s
        while searching, 15 s once matched, 60 s on the way."""
        assert self._provider is not None
        assert self._logger is not None
        misses = 0
        try:
            while (trip := self._trip) is not None and trip.phase in OPEN:
                try:
                    # After a reading with no trip, the next one is from Uber afresh.
                    state = await asyncio.wait_for(
                        self._provider.status(fresh=self._none_seen > 0), self._STATUS_CAP_S
                    )
                    await self._apply(state)
                except Exception as exc:  # a bug in a reader is a miss, not the end
                    misses += 1
                    kind = exc.kind if isinstance(exc, RideError) else type(exc).__name__
                    await self._logger.awarning("rides.status_failed", kind=kind, misses=misses)
                    if misses >= self._MISSES_UNKNOWN:
                        await self._set_phase(trip, UNKNOWN)
                        break
                else:
                    misses = 0
                if self._trip is not None and self._trip.phase in OPEN:
                    await asyncio.sleep(self._POLL_S.get(self._trip.phase, 15.0))
        finally:
            self._watching = False
            self._tone_stop.set()

    async def _apply(self, state: TripState, *, announce: bool = True) -> None:
        trip = self._trip
        if trip is None:
            return
        if state.phase == Phase.NONE:
            if trip.phase not in OPEN:
                return
            pressed_only = trip.phase == REQUESTING and trip.trip_id is None
            if pressed_only and self._clock.wall() - trip.booked_at <= self._REQUEST_GRACE_S:
                self._none_seen = 0
                return  # not at Uber yet
            self._none_seen += 1
            if self._none_seen < 2:
                return  # one reading isn't the end: the next is from Uber afresh
            phase = FINISHED if trip.phase == ON_TRIP else FAILED if pressed_only else GONE
            await self._set_phase(trip, phase, announce=announce)
            return
        self._none_seen = 0
        phase = state.phase.value
        if phase == SEARCHING and trip.driver:
            # The driver cancelled and Uber is looking again.
            trip.lost_driver = True
            trip.driver = trip.car = trip.pin = None
        elif phase != SEARCHING:
            trip.lost_driver = False
        if state.trip_id:
            trip.trip_id = state.trip_id
        if state.driver:
            trip.driver = state.driver
        if state.car is not None:
            trip.car = asdict(state.car)
        trip.pickup_min = state.pickup_min
        trip.arrive_min = state.arrive_min
        if state.fare:
            trip.fare = state.fare
        if state.pin:
            trip.pin = state.pin
        await self._set_phase(trip, phase, announce=announce)

    async def _set_phase(self, trip: _Trip, phase: str, *, announce: bool = True) -> None:
        assert self._logger is not None
        if phase != trip.phase:
            await self._logger.ainfo("rides.trip", was=trip.phase, now=phase)
            trip.phase = phase
            trip.phase_at = self._clock.wall()
        if phase not in (REQUESTING, SEARCHING):
            self._tone_stop.set()
        trip.headline = _headline(trip)
        await self._save()
        # New news is announced once; unheard, it waits for `_on_device`.
        if announce and trip.headline and trip.headline not in (trip.heard, trip.tried):
            self._announce_soon()

    def _announce_soon(self) -> None:
        """One announcement task at a time; a running one says what's new
        after what it's saying."""
        if self._announcing:
            return
        self._announcing = True
        self._announce_task = self._spawn(self._announce(), "announce")

    async def _announce(self) -> None:
        """Tells him the trip as it is, once he can hear it. Not heard
        (expired, dropped): nothing more until the watch connects again,
        when `_on_device` builds the line afresh."""
        assert self._ctx is not None
        assert self._logger is not None
        try:
            while True:
                trip = self._trip
                if trip is None or not trip.headline or trip.headline == trip.heard:
                    return
                if (
                    trip.phase in ENDED
                    and self._clock.wall() - trip.phase_at > self._REMEMBER_ENDED_S
                ):
                    return
                headline = trip.headline
                trip.tried = headline
                self._announcing_headline = headline
                prompt = texts.say("announce", self._language, line=self._status_line(trip))
                outcome = await self._ctx.inject_turn_and_wait(
                    prompt, dedup_key="rides:trip", expires_after=self._ANNOUNCE_EXPIRY
                )
                await self._logger.ainfo(
                    "rides.announced", headline=headline.split(":")[0], outcome=outcome.value
                )
                if outcome is not InjectOutcome.DELIVERED:
                    return
                if self._trip is trip:
                    trip.heard = headline
                    await self._save()
        finally:
            self._announcing = False
            self._announcing_headline = ""

    def _status_line(self, trip: _Trip) -> str:
        lang = self._language
        es = texts.lang_of(lang) == "es"
        driver = trip.driver or ("Tu conductor" if es else "Your driver")
        car = texts.car_text(trip.car_obj(), lang)
        pin = texts.say("pin", lang, pin=trip.pin) if trip.pin else ""
        match trip.phase:
            case "requesting" | "searching":
                return texts.say("s_searching_again" if trip.lost_driver else "s_searching", lang)
            case "matched":
                if trip.pickup_min is None:
                    return texts.say("s_matched_no_eta", lang, driver=driver, car=car)
                if trip.pickup_min <= 1:
                    return texts.say("s_near", lang, driver=driver, car=car)
                wait = texts.minutes(trip.pickup_min, lang)
                return texts.say("s_matched", lang, driver=driver, car=car, wait=wait)
            case "arrived":
                ago = math.floor((self._clock.wall() - trip.phase_at) / 60)
                if ago >= 2:
                    return texts.say("s_arrived_ago", lang, ago=ago, car=car) + pin
                return texts.say("s_arrived", lang, car=car) + pin
            case "on_trip":
                if trip.arrive_min is None:
                    return texts.say("s_on_trip_no_eta", lang)
                return texts.say("s_on_trip", lang, wait=texts.minutes(trip.arrive_min, lang))
            case "finished":
                if trip.fare:
                    return texts.say("s_finished_fare", lang, fare=trip.fare)
                return texts.say("s_finished", lang)
            case _:
                return texts.say(f"s_{trip.phase}", lang)

    async def _save(self) -> None:
        assert self._ctx is not None
        if self._trip is None:
            await self._ctx.storage.delete_setting("trip")
        else:
            await self._ctx.storage.set_setting("trip", self._trip.dump())

    async def _forget_trip(self) -> None:
        self._trip = None
        await self._save()


def _choose(options: list[RideOption], asked: str) -> RideOption | None:
    """The option he asked for: the same name, one inside the other, or the
    same first five letters ("priority" for "Prioridad")."""
    want = fold(asked).strip()
    if not want:
        return None
    named = [(fold(o.name).strip(), o) for o in options]
    for name, option in named:
        if name == want:
            return option
    for name, option in named:
        if want in name or name in want:
            return option
    for name, option in named:
        if len(want) >= 5 and name[:5] == want[:5]:
            return option
    return None


def _point(value: Any) -> Point | None:
    if isinstance(value, dict):
        lat, lng = _number(value.get("lat")), _number(value.get("lng"))
    elif isinstance(value, list | tuple) and len(value) == 2:
        lat, lng = _number(value[0]), _number(value[1])
    else:
        return None
    if lat is None or lng is None:
        return None
    return Point(lat, lng)


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _result(payload: dict[str, Any]) -> ToolResult:
    return ToolResult(output=json.dumps(payload, ensure_ascii=False))
