"""UberWeb: Uber's own web page (m.uber.com) in a headless browser, with the
person's own session (docs/rides.md, "UberWeb").

It uses the page the way a person does and reads the data the page itself
fetches, its GraphQL answers (`Products` for prices, `GetStatus` for the
trip, `PudoLocationSearch` for places), not the Spanish text on screen.

No tricks: a plain browser, no stealth, no faked fingerprints. A sign-in page
or a check stops the flow with `signed_out` or `challenge`, and the skill
says so. Nothing here logs a URL or a coordinate (both carry where he is).

Learned so far (2026-12-19, quotes only): prices are `fareAmountE5 / 1e5` in
`currencyCode`; a signed-out page still lists rides and hides prices behind
an "Inicia sesión para ver" box. Not yet seen: the page after "Pedir" and a
trip's `GetStatus`. Until the first rides show them, `parse_status` reads the
fields Uber's own query asks for, and every `GetStatus` with a trip goes to
`<data_dir>/trace.jsonl` (coordinates, pictures and links removed) to check
it against.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
import urllib.parse
from typing import TYPE_CHECKING, Any, cast

from huxley_skill_rides.service import (
    BookingUnknownError,
    CancelResult,
    Car,
    ChoiceNeededError,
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
from huxley_skill_rides.yes import fold

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from huxley_sdk import SkillLogger

BASE = "https://m.uber.com"
SIGN_IN_FOR_PRICES = re.compile(r"(inicia sesi[oó]n|sign in|log in) (para ver|to see)", re.I)
CHALLENGE_WORDS = ("captcha", "robot", "verifica que eres", "verify you are")
REQUEST_BUTTON = r"^(Pedir|Solicitar|Request|Confirm(ar)?)\s+{ride}\s*$"
CONFIRM_PICKUP = re.compile(
    r"confirm(ar)?\b.*(recogida|pickup|punto|encuentro|ubicaci)", re.I | re.S
)
IDLE_CLOSE_S = 300.0  # the browser closes after this long unused (~400-560 MB on the Pi)
SAVE_EVERY_S = 120.0  # the session is written back at most this often (and after a booking)
TRACE_MAX_BYTES = 2_000_000
# A place farther than this from where he is is a name matched elsewhere in
# the world ("the airport" found a pub in Bristol), never his destination.
# Straight-line, so a ride to the next city still fits.
MAX_PLACE_M = 200_000
_ARTICLES = frozenset({"the", "a", "an", "el", "la", "los", "las", "un", "una"})
_TRACE_DROP = frozenset(
    {
        "coordinate",
        "latitude",
        "longitude",
        "polylines",
        "fixedMarkers",
        "pedestrianMarkers",
        "nearbyVehicles",
        "vehiclePositions",
        "pictureUrl",
        "mapImageUrl",
        "productImageUrl",
        "photoUrl",
        "iconImage",
        "mapImage",
        "url",
        "chat",
        "shareToken",
        "conciergeGuest",
        "safety",
        "polyline",
    }
)


# -- what the page fetches, read without a browser (tested on their own) ------


def parse_products(data: Any) -> tuple[RideOption, ...]:
    """Every ride with a price in a `Products` answer, in Uber's order."""
    products = _get(data, "data", "products") or {}
    out: list[RideOption] = []
    seen: set[str] = set()
    for tier in products.get("tiers") or []:
        for p in (tier or {}).get("products") or []:
            if not isinstance(p, dict) or p.get("isAvailable") is False:
                continue
            fares = p.get("fares") or []
            fare = fares[0] if fares and isinstance(fares[0], dict) else {}
            e5 = fare.get("fareAmountE5")
            name = str(p.get("displayName") or "").strip()
            if not isinstance(e5, int | float) or not name or name in seen:
                continue  # no price: signed out, or not offered now
            seen.add(name)
            trip_s = p.get("estimatedTripTime")
            out.append(
                RideOption(
                    name=name,
                    price=round(e5 / 100_000),
                    currency=str(p.get("currencyCode") or ""),
                    pickup_min=_int(p.get("etaInMin")),
                    trip_min=round(trip_s / 60) if isinstance(trip_s, int | float) else None,
                    seats=_int(fare.get("capacity")),
                )
            )
    return tuple(out)


def parse_status(data: Any) -> TripState:
    """The trip in a `GetStatus` answer. The field names are Uber's own query
    (`TripFragment`); which values mean what is a best reading until the
    first rides' traces confirm it."""
    status = _get(data, "data", "status") or {}
    trips = status.get("trips") or []
    trip = status.get("trip") or (trips[0] if trips and isinstance(trips[0], dict) else None)
    if not isinstance(trip, dict):
        last = status.get("lastRequest") or {}
        said = fold(f"{last.get('type') or ''} {last.get('message') or ''}")
        if (
            "no driver" in said
            or "nodriver" in said
            or ("conductor" in said and "disponible" in said)
        ):
            return TripState(Phase.NO_DRIVER)
        if "dispatch" in fold(str(status.get("clientStatus") or "")):
            return TripState(Phase.SEARCHING)
        return TripState(Phase.NONE)
    client = fold(str(trip.get("clientStatus") or status.get("clientStatus") or "")).replace(
        " ", ""
    )
    driver, vehicle = _dict(trip.get("driver")), _dict(trip.get("vehicle"))
    name = str(driver.get("name") or "").split()
    car = None
    if vehicle:
        car = Car(
            make=str(vehicle.get("make") or ""),
            model=str(vehicle.get("model") or ""),
            color=str(vehicle.get("colorTranslatedName") or ""),
            plate=str(vehicle.get("licensePlate") or ""),
        )
    driver_state = fold(str(driver.get("status") or ""))
    if "ontrip" in client:
        phase = Phase.ON_TRIP
    elif "dispatch" in client or (not name and car is None):
        phase = Phase.SEARCHING
    elif "arrived" in driver_state or "arrived" in client:
        phase = Phase.ARRIVED
    else:
        phase = Phase.MATCHED
    pin = _dict(trip.get("pinVerification"))
    return TripState(
        phase=phase,
        trip_id=str(trip.get("uuid")) if trip.get("uuid") else None,
        driver=name[0] if name else None,
        car=car,
        pickup_min=_minutes(trip.get("etaStringShort"), trip.get("eta")),
        arrive_min=_minutes(None, trip.get("etaToDestination")),
        fare=str(trip.get("fareString")) if trip.get("fareString") else None,
        pin=str(pin.get("pin")) if pin.get("pin") else None,
    )


def search_terms(query: str) -> str:
    """What to type in Uber's box: without a leading article, which Uber
    matches by name anywhere in the world ("the airport": "The Airport
    Tavern", Bristol; "airport": the one nearby)."""
    words = query.strip().split()
    if len(words) > 1 and words[0].casefold() in _ARTICLES:
        words = words[1:]
    return " ".join(words)


def nearby_first(places: list[dict[str, Any]], area: str) -> list[dict[str, Any]]:
    """Uber's results with those in the pickup's city first (the results
    carry no coordinates; `area` is the pickup's "City, Region")."""
    city = area.split(",")[0].strip().casefold()
    if not city:
        return places
    return sorted(places, key=lambda r: city not in str(r.get("addressLine2") or "").casefold())


# Categories every kind of place has: they say nothing about what it is.
_PLAIN = frozenset(
    {
        "areas_and_buildings", "landmark", "place", "address_point", "shops_and_services",
        "professional_place", "company", "route", "street", "segment", "multi_unit", "residence",
    }
)  # fmt: skip


def spoken_name(result: dict[str, Any]) -> str:
    """A result's name as said: "Cinemark | Centro Comercial X" -> "Cinemark, Centro Comercial X"."""
    parts = [p.strip() for p in str(result.get("addressLine1") or "").split("|")]
    return ", ".join(p for p in parts if p)


def choices(places: list[dict[str, Any]], terms: str, area: str) -> list[str]:
    """When his words name a kind of place ("hospital", "cine") and several
    in his city fit it, their names (up to 3), to ask which one: Uber's
    first is just one of them. Empty: the first is the one he means (one
    fits, an address, or he said its name, as after he picks)."""
    words = fold(terms).split()
    if not words or any(ch.isdigit() for ch in terms):
        return []
    city = area.split(",")[0].strip().casefold()
    local = [p for p in places if city in str(p.get("addressLine2") or "").casefold()]
    if not local or fold(spoken_name(local[0])) == fold(terms):
        return []
    # The first one's own kinds (theater, hospital...): a comic shop
    # called "Cinemania" is not a cinema.
    kinds = {str(c) for c in local[0].get("categories") or []} - _PLAIN
    found: list[str] = []
    for p in local:
        name = spoken_name(p)
        tokens = fold(name).split()
        if fold(name) in (fold(f) for f in found):
            continue
        if not all(any(t.startswith(w) for t in tokens) for w in words):
            continue
        if kinds and not kinds & {str(c) for c in p.get("categories") or []}:
            continue
        found.append(name)
    return found[:3] if len(found) > 1 else []


def option_place(text: str) -> dict[str, str]:
    """One option of the page's list ("Name\nCity, Region") as a search result."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return {
        "addressLine1": lines[0] if lines else "",
        "addressLine2": lines[1] if len(lines) > 1 else "",
    }


def matching(places: list[dict[str, str]], terms: str) -> list[dict[str, str]]:
    """The entries that have every word of `terms` (accents and case aside)."""
    words = fold(terms).split()
    return [
        p
        for p in places
        if words
        and all(w in fold(f"{p['addressLine1']} {p['addressLine2']}").split() for w in words)
    ]


async def _listed(page: Any) -> list[dict[str, str]]:
    """What the page's list shows now, without waiting."""
    try:
        texts = await page.locator('[role="listbox"] [role="option"]').all_inner_texts()
    except Exception:
        return []
    return [option_place(t) for t in texts]


def url_place(url: str, key: str) -> Place | None:
    """A place the page put in its own address (`pickup`, `drop[0]`)."""
    for name, value in urllib.parse.parse_qsl(urllib.parse.urlparse(url).query):
        if name != key:
            continue
        try:
            data = json.loads(value)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        lat, lng = data.get("latitude"), data.get("longitude")
        if not isinstance(lat, int | float) or not isinstance(lng, int | float):
            return None
        return Place(
            str(data.get("addressLine1") or ""),
            str(data.get("addressLine2") or ""),
            Point(float(lat), float(lng)),
        )
    return None


def redact(data: Any) -> Any:
    """A `GetStatus` answer without where anyone is, pictures or links."""
    if isinstance(data, dict):
        return {k: redact(v) for k, v in data.items() if k not in _TRACE_DROP}
    if isinstance(data, list):
        return [redact(v) for v in data]
    return data


def _get(data: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _named(place: Place | None) -> bool:
    return place is not None and bool(place.name)


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _minutes(text: Any, number: Any) -> int | None:
    """ "4 min" from the page's short text, else a number: minutes when small,
    seconds when it can only be seconds."""
    if isinstance(text, str):
        found = re.search(r"(\d+)\s*min", text)
        if found:
            return int(found.group(1))
    if isinstance(number, int | float) and not isinstance(number, bool) and number >= 0:
        return round(number / 60) if number > 180 else round(number)
    return None


def _param(point: Point) -> str:
    raw = json.dumps({"latitude": point.lat, "longitude": point.lng}, separators=(",", ":"))
    return urllib.parse.quote(raw)


def _ends(variables: Any) -> tuple[Point | None, Point | None]:
    """The pickup and the first destination a `Products` request asked about."""
    if not isinstance(variables, dict):
        return None, None
    dests = variables.get("destinations")
    first = dests[0] if isinstance(dests, list) and dests else None
    return _latlng(variables.get("pickup")), _latlng(first)


def _latlng(value: Any) -> Point | None:
    if not isinstance(value, dict):
        return None
    lat, lng = value.get("latitude"), value.get("longitude")
    if not isinstance(lat, int | float) or not isinstance(lng, int | float):
        return None
    return Point(float(lat), float(lng))


# -- the browser --------------------------------------------------------------


class UberWeb:
    def __init__(
        self,
        *,
        load_session: Callable[[], Awaitable[str | None]],
        save_session: Callable[[str], Awaitable[None]],
        data_dir: Path,
        logger: SkillLogger,
        locale: str = "en",
        timezone: str | None = None,  # None: the machine's
    ) -> None:
        self._load_session = load_session
        self._save_session = save_session
        self._dir = data_dir
        self._log = logger
        self._locale = locale
        self._timezone = timezone
        self._lock = asyncio.Lock()
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._products: tuple[Any, Any, float] | None = None  # (variables, data, when)
        self._status: tuple[Any, float] | None = None  # (data, when)
        self._searches: dict[str, list[Any]] = {}
        self._pickup_area = ""  # the pickup's "City, Region", from the page's own search
        self._saved_at = 0.0
        self._idle: asyncio.Task[None] | None = None

    # The RideService methods

    async def warm(self) -> None:
        async with self._lock:
            await self._ensure()
            self._touch()

    async def search(self, query: str, near: Point) -> Place:
        async with self._lock:
            page = await self._ensure()
            self._touch()
            started = time.monotonic()
            try:
                await page.goto(
                    f"{BASE}/go/drop?pickup={_param(near)}",
                    wait_until="domcontentloaded",
                    timeout=20_000,
                )
                await self._check(page)
                terms = search_terms(query)
                self._searches.pop(terms, None)
                box = page.get_by_role("combobox").nth(1)
                await box.click(timeout=10_000)
                await box.fill(terms)
                # Text that matches one of the page's own suggestions (a
                # recent place) is filtered on the page with no search sent:
                # after a moment, entries the page lists with every word he
                # said count too. Never the list alone: it can still be an
                # older one (once, "the hospital" read the airport).
                started_typing = time.monotonic()
                source = "uber"
                results: list[Any] | None = None
                typed = 1
                while time.monotonic() - started_typing < 10.0:
                    results = self._searches.get(terms)
                    if results:
                        break
                    # The page can wipe the box while it loads its own
                    # suggestions, and then nothing is searched: type it again.
                    if typed < 3 and (await box.input_value()).strip() != terms:
                        typed += 1
                        await self._log.ainfo("rides.uber.retyped", typed=typed)
                        await box.click(timeout=5_000)
                        await box.fill(terms)
                    if time.monotonic() - started_typing > 2.5:
                        listed = matching(await _listed(page), terms)
                        if listed:
                            results, source = listed, "page"
                            break
                    await asyncio.sleep(0.25)
                places = nearby_first(
                    [r for r in results or [] if isinstance(r, dict) and r.get("addressLine1")],
                    self._pickup_area,
                )
                if not places:
                    raise RideError("no_place", query)
                several = choices(places, terms, self._pickup_area)
                if several:
                    await self._log.ainfo("rides.uber.choices", count=len(several))
                    raise ChoiceNeededError(several)
                first = str(places[0]["addressLine1"])
                self._products = None
                option = page.locator('[role="listbox"] [role="option"]').filter(has_text=first)
                await option.first.click(timeout=10_000)
                await page.wait_for_url(re.compile(r"drop(%5B|\[)0"), timeout=10_000)
                place = url_place(page.url, "drop[0]")
                if place is None:
                    raise RideError("failed", "the page kept no destination")
                km = round(place.point.metres_to(near) / 1000)
                if km * 1000 > MAX_PLACE_M:
                    await self._log.awarning("rides.uber.place_far", km=km, results=len(places))
                    raise RideError("no_place", query)
            except RideError:
                await self._shot("search")
                raise
            except Exception as exc:
                await self._shot("search")
                raise RideError("failed", f"search: {type(exc).__name__}") from exc
            await self._log.ainfo(
                "rides.uber.searched",
                results=len(places),
                source=source,
                seconds=round(time.monotonic() - started, 1),
            )
            return place

    async def quote(self, pickup: Point, to: Place) -> Quote:
        async with self._lock:
            page = await self._ensure()
            self._touch()
            started = time.monotonic()
            try:
                if not self._showing(pickup, to.point):
                    self._products = None
                    await page.goto(
                        f"{BASE}/go/product-selection?pickup={_param(pickup)}"
                        f"&drop%5B0%5D={_param(to.point)}",
                        wait_until="domcontentloaded",
                        timeout=20_000,
                    )
                    await self._check(page)
                elif "/product-selection" not in page.url:
                    # The search left the place chosen on /go/drop: on to the prices.
                    go = page.get_by_role("button", name=re.compile(r"^(Buscar|Search)$"))
                    if await go.count():
                        await go.first.click(timeout=10_000)
                data = await self._wait_products(page, pickup, to.point)
                options = parse_products(data)
                if not options:
                    raise RideError("failed", "prices came without a fare")
                # The page may fill in the pickup's street a moment later.
                await _until(lambda: _named(url_place(page.url, "pickup")), 3.0)
                here = url_place(page.url, "pickup")
                there = url_place(page.url, "drop[0]") or to
            except RideError:
                await self._shot("quote")
                raise
            except Exception as exc:
                await self._shot("quote")
                raise RideError("failed", f"quote: {type(exc).__name__}") from exc
            await self._save()
            await self._log.ainfo(
                "rides.uber.quoted",
                options=len(options),
                seconds=round(time.monotonic() - started, 1),
            )
            return Quote(
                Place(here.name if here else "", here.area if here else "", pickup),
                Place(there.name or to.name, there.area or to.area, to.point),
                options,
            )

    async def book(self, quote: Quote, ride: str, *, max_price: int | None = None) -> TripRef:
        async with self._lock:
            page = await self._ensure()
            self._touch()
            here, to = quote.pickup.point, quote.destination.point
            try:
                # Always the price as it is now, for exactly this pickup and
                # destination: never a cached answer, never the last quote's page.
                self._products = None
                await page.goto(
                    f"{BASE}/go/product-selection?pickup={_param(here)}&drop%5B0%5D={_param(to)}",
                    wait_until="domcontentloaded",
                    timeout=20_000,
                )
                await self._check(page)
                options = parse_products(await self._wait_products(page, here, to))
                now = next((o for o in options if o.name == ride), None)
                asked = next((o for o in quote.options if o.name == ride), None)
                if now is None or asked is None:
                    raise RideError("not_offered", ride)
                over = max_price is not None and now.price > max_price
                if over or abs(now.price - asked.price) > asked.price * 0.10:
                    raise PriceChangedError(Quote(quote.pickup, quote.destination, options))
                rows = page.locator('[role="option"]')
                texts = await rows.all_inner_texts()
                index = next(
                    (
                        i
                        for i, t in enumerate(texts)
                        if fold(
                            re.sub(r"\d+$", "", t.strip().splitlines()[0] if t.strip() else "")
                        ).strip()
                        == fold(ride).strip()
                    ),
                    None,
                )
                if index is None:
                    raise RideError("failed", "the ride isn't on the page")
                await rows.nth(index).click(timeout=10_000)
                pattern = REQUEST_BUTTON.format(ride=re.escape(ride))
                button = page.get_by_role("button", name=re.compile(pattern, re.I))
                await button.first.wait_for(timeout=8_000)
            except RideError:
                await self._shot("book")
                raise
            except Exception as exc:
                await self._shot("book")
                raise RideError("failed", f"before the press: {type(exc).__name__}") from exc
            # From here on it may have been requested: never press again.
            pressed_at = time.monotonic()
            self._status = None
            try:
                await button.first.click(timeout=5_000)
                await self._log.ainfo("rides.uber.pressed", ride=ride)
                return await self._after_press(page, pressed_at)
            except RideError as exc:
                raise BookingUnknownError(exc.detail or exc.kind) from exc
            except Exception as exc:
                raise BookingUnknownError(f"after the press: {type(exc).__name__}") from exc
            finally:
                await self._shot("after-press")
                await self._save(force=True)

    async def status(self, *, fresh: bool = False) -> TripState:
        async with self._lock:
            page = await self._ensure()
            self._touch()
            try:
                current = self._status
                if fresh or current is None or time.monotonic() - current[1] > 20:
                    # The page asks Uber every few seconds on its own; a page
                    # that stopped (or another view) is opened again.
                    mark = time.monotonic()
                    await page.goto(
                        f"{BASE}/go/home", wait_until="domcontentloaded", timeout=20_000
                    )
                    await self._check(page)
                    got = await _until(
                        lambda: self._status if self._status and self._status[1] >= mark else None,
                        15.0,
                    )
                    if got is None:
                        raise RideError("failed", "no status from the page")
                    current = got
            except RideError:
                raise
            except Exception as exc:
                raise RideError("failed", f"status: {type(exc).__name__}") from exc
            await self._save()
            return parse_status(current[0])

    async def cancel(self, *, confirm: bool, fee: str | None = None) -> CancelResult:
        # Uber's cancel screen hasn't been seen yet (docs/rides.md, unknowns).
        raise RideError("not_supported", "cancelling through the page isn't built yet")

    async def close(self) -> None:
        if self._idle is not None:
            self._idle.cancel()
        await self._shutdown()

    # The browser

    async def _ensure(self) -> Any:
        if self._page is not None and not self._page.is_closed():
            return self._page
        await self._shutdown()
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RideError("no_browser", "playwright isn't installed") from exc
        raw = await self._load_session()
        if not raw:
            raise RideError("signed_out", "no session saved")
        try:
            state = json.loads(raw)
        except ValueError as exc:
            raise RideError("signed_out", "the saved session isn't readable") from exc
        started = time.monotonic()
        try:
            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(headless=True)
        except Exception as exc:
            await self._shutdown()
            raise RideError("no_browser", f"{type(exc).__name__}: {str(exc)[:120]}") from exc
        self._context = await self._browser.new_context(
            storage_state=cast("Any", state), locale=self._locale, timezone_id=self._timezone
        )
        self._page = await self._context.new_page()
        self._page.on("response", self._on_response)
        await self._log.ainfo(
            "rides.uber.browser_started", seconds=round(time.monotonic() - started, 1)
        )
        return self._page

    async def _shutdown(self) -> None:
        for thing in (self._context, self._browser):
            if thing is not None:
                with contextlib.suppress(Exception):
                    await thing.close()
        if self._pw is not None:
            with contextlib.suppress(Exception):
                await self._pw.stop()
        was_open = self._page is not None
        self._pw = self._browser = self._context = self._page = None
        self._products = self._status = None
        if was_open:
            await self._log.ainfo("rides.uber.browser_closed")

    def _touch(self) -> None:
        """Closes the browser after `IDLE_CLOSE_S` unused (a trip in progress
        keeps using it: the watcher asks every 10-60 s)."""
        if self._idle is not None:
            self._idle.cancel()

        async def later() -> None:
            await asyncio.sleep(IDLE_CLOSE_S)
            async with self._lock:
                await self._save(force=True)
                await self._shutdown()

        self._idle = asyncio.create_task(later(), name="rides-uber-idle")

    async def _on_response(self, response: Any) -> None:
        if "/graphql" not in response.url:
            return
        try:
            body = json.loads(response.request.post_data or "{}")
        except (ValueError, TypeError):
            return
        op = body.get("operationName") if isinstance(body, dict) else None
        if op not in ("Products", "GetStatus", "PudoLocationSearch"):
            return
        try:
            data = await response.json()
        except Exception:
            return
        now = time.monotonic()
        variables = body.get("variables") or {}
        if op == "Products":
            self._products = (variables, data, now)
        elif op == "GetStatus":
            self._status = (data, now)
            if _get(data, "data", "status", "trip") or _get(data, "data", "status", "lastRequest"):
                await asyncio.to_thread(self._trace, data)
        else:
            results = _get(data, "data", "pudoLocationSearch")
            found = results if isinstance(results, list) else []
            if variables.get("type") == "PICKUP":
                first = found[0] if found and isinstance(found[0], dict) else {}
                self._pickup_area = str(first.get("addressLine2") or self._pickup_area)
            else:
                self._searches[str(variables.get("query", ""))] = found

    def _trace(self, data: Any) -> None:
        self._dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self._dir / "trace.jsonl"
        if path.exists() and path.stat().st_size > TRACE_MAX_BYTES:
            path.replace(path.with_suffix(".jsonl.1"))
        line = json.dumps({"at": time.time(), "status": redact(data)}, ensure_ascii=False)
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        path.chmod(0o600)

    def _showing(self, pickup: Point, to: Point) -> bool:
        """The page is set up for this pickup and destination already (a
        search just picked the place)."""
        if self._page is None:
            return False
        here = url_place(self._page.url, "pickup")
        there = url_place(self._page.url, "drop[0]")
        return (
            here is not None
            and there is not None
            and here.point.metres_to(pickup) < 30
            and there.point.metres_to(to) < 30
        )

    async def _wait_products(self, page: Any, pickup: Point, to: Point) -> Any:
        """The page's own `Products` answer for this pickup and destination,
        or Uber's sign-in box (signed out). The map polls forever: never wait
        for the network to go quiet."""
        deadline = time.monotonic() + 20.0
        next_box_check = 0.0
        while time.monotonic() < deadline:
            got = self._products
            if got is not None:
                here, there = _ends(got[0])
                if (here is None or here.metres_to(pickup) < 150) and (
                    there is None or there.metres_to(to) < 100
                ):
                    return got[1]
            if time.monotonic() >= next_box_check:
                next_box_check = time.monotonic() + 1.0
                if await page.get_by_text(SIGN_IN_FOR_PRICES).count():
                    raise RideError("signed_out", "prices hidden behind Uber's sign-in box")
            await asyncio.sleep(0.15)
        raise RideError("failed", "no prices from the page")

    async def _after_press(self, page: Any, pressed_at: float) -> TripRef:
        """Waits for Uber to show the trip, pressing a pickup confirmation if
        Uber asks for one; anything else stays "don't know"."""
        confirmed = False
        reloaded = False
        while time.monotonic() - pressed_at < 45:
            got = self._status
            if got is not None and got[1] > pressed_at:
                state = parse_status(got[0])
                if state.phase != Phase.NONE:
                    await self._log.ainfo("rides.uber.requested", phase=state.phase.value)
                    return TripRef(state.trip_id or "uber")
            host = urllib.parse.urlparse(page.url).hostname or ""
            if host.startswith("auth.") or "/login" in page.url:
                raise RideError("signed_out", "a sign-in page after the press")
            if not confirmed:
                confirm = page.get_by_role("button", name=CONFIRM_PICKUP)
                if await confirm.count():
                    await confirm.first.click(timeout=5_000)
                    confirmed = True
                    await self._log.ainfo("rides.uber.confirmed_pickup")
            if not reloaded and time.monotonic() - pressed_at > 20:
                reloaded = True  # the request is Uber's now; ask for the trip
                await page.goto(f"{BASE}/go/home", wait_until="domcontentloaded", timeout=20_000)
            await asyncio.sleep(0.5)
        raise RideError("failed", "no trip seen after the press")

    async def _check(self, page: Any) -> None:
        host = urllib.parse.urlparse(page.url).hostname or ""
        if host.startswith("auth.") or "/login" in page.url:
            raise RideError("signed_out", "Uber's sign-in page")
        body = (await page.inner_text("body", timeout=5_000)).lower()
        for word in CHALLENGE_WORDS:
            if word in body:
                raise RideError("challenge", word)

    async def _save(self, *, force: bool = False) -> None:
        """Uber rotates its cookies: the session is written back."""
        if self._context is None or (
            not force and time.monotonic() - self._saved_at < SAVE_EVERY_S
        ):
            return
        try:
            state = await self._context.storage_state()
            await self._save_session(json.dumps(state))
            self._saved_at = time.monotonic()
        except Exception as exc:
            await self._log.awarning("rides.uber.save_failed", error=type(exc).__name__)

    async def _shot(self, name: str) -> None:
        """What the page showed when something went wrong, kept on this machine."""
        if self._page is None:
            return
        with contextlib.suppress(Exception):
            self._dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            await self._page.screenshot(path=str(self._dir / f"{name}.png"))


async def _until(check: Callable[[], Any], within: float) -> Any:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        await asyncio.sleep(0.15)
    return None
