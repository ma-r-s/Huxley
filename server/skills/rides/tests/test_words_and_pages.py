"""The yes check, what's said, and reading Uber's page data (made-up samples
in the shapes captured on 2026-12-19; never real trips)."""

from __future__ import annotations

import json
import urllib.parse

import pytest

from huxley_skill_rides import texts
from huxley_skill_rides.service import Car, Phase, Point
from huxley_skill_rides.skill import _CANCEL_WORDS, _choose
from huxley_skill_rides.uber_web import (
    _minutes,
    choices,
    matching,
    nearby_first,
    option_place,
    parse_products,
    parse_status,
    redact,
    search_terms,
    url_place,
)
from huxley_skill_rides.yes import verdict

# -- yes -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    ["yes", "Yes please", "yeah, book it", "go ahead", "sure", "sí", "dale", "sí, pídelo",
     "de una", "ok, gracias", "pídalo no más", "cómo no"],
)  # fmt: skip
def test_a_plain_yes(answer: str) -> None:
    assert verdict(answer) is None


@pytest.mark.parametrize(
    "answer",
    ["no", "no thanks", "wait", "don't", "nope", "espera", "no, cancélalo", "not now"],
)
def test_a_no(answer: str) -> None:
    assert verdict(answer) == "said_no"


@pytest.mark.parametrize(
    "answer",
    ["", "go", "how much?", "yes?", "is it far", "yes but to the other airport", "maybe",
     "the cheaper one", "eso"],
)  # fmt: skip
def test_not_a_yes(answer: str) -> None:
    assert verdict(answer) == "unclear"


def test_cancelling_has_its_own_yes() -> None:
    assert verdict("yes, cancel it", also_yes=_CANCEL_WORDS) is None
    assert verdict("sí, cancélalo", also_yes=_CANCEL_WORDS) is None
    assert verdict("no", also_yes=_CANCEL_WORDS) == "said_no"
    assert verdict("cancélalo") == "said_no"  # to "book it?", it's a no


# -- what's said ---------------------------------------------------------------


def test_money_reads_as_spoken() -> None:
    assert texts.money(14_931, "COP", "en") == "14,931 pesos"
    assert texts.money(14_931, "COP", "es") == "14.931 pesos"
    assert texts.money(12, "USD", "es") == "12 dólares"
    assert texts.money(3, "XYZ", "en") == "3 XYZ"


def test_cars_and_plates() -> None:
    car = Car("Chevrolet", "Spark", "White", "ABC123")
    assert texts.car_text(car, "en") == "white Chevrolet Spark, plate ABC 123"
    assert texts.car_text(car, "es") == "Chevrolet Spark white, placa ABC 123"
    assert texts.car_text(Car("Kia", "", "", "xyz-12a"), "en") == "Kia, plate XYZ 12 A"
    assert texts.car_text(None, "es") == "carro"


def test_every_line_exists_in_both_languages() -> None:
    en, es = texts._LINES["en"], texts._LINES["es"]
    assert set(en) == set(es)
    for key in en:
        assert set(_fields(en[key])) == set(_fields(es[key])), key


def _fields(line: str) -> list[str]:
    import string

    return [f for _, f, _, _ in string.Formatter().parse(line) if f]


def test_choosing_a_ride_by_name() -> None:
    from huxley_skill_rides.service import RideOption

    options = [RideOption(n, 1, "COP", 1, 1, 4) for n in ("Economy", "Prioridad", "Moto")]
    assert _choose(options, "economy") is options[0]
    assert _choose(options, "priority") is options[1]
    assert _choose(options, "a moto please") is options[2]
    assert _choose(options, "helicopter") is None
    assert _choose(options, "") is None


# -- Uber's page data ------------------------------------------------------------


def _product(name: str, e5: int | None, *, eta: int = 3, seats: int = 4, available: bool = True):  # type: ignore[no-untyped-def]
    fares = [] if e5 is None else [{"fareAmountE5": e5, "fare": "$ x", "capacity": seats}]
    return {
        "displayName": name,
        "etaInMin": eta,
        "estimatedTripTime": 1260,
        "isAvailable": available,
        "currencyCode": "COP",
        "fares": fares,
    }


def test_prices_from_products() -> None:
    data = {
        "data": {
            "products": {
                "tiers": [
                    {
                        "products": [
                            _product("Economy", 1_494_800_000, eta=3),
                            _product("Envíos Moto", 794_200_000, seats=0),
                            _product("Gone", 100_000_000, available=False),
                            _product("Signed out", None),
                        ]
                    },
                    {"products": [_product("Moto", 790_100_000, eta=9, seats=1)]},
                ]
            }
        }
    }
    options = parse_products(data)
    assert [(o.name, o.price, o.pickup_min, o.trip_min, o.seats) for o in options] == [
        ("Economy", 14_948, 3, 21, 4),
        ("Envíos Moto", 7_942, 3, 21, 0),
        ("Moto", 7_901, 9, 21, 1),
    ]
    assert options[0].currency == "COP"
    assert parse_products({}) == ()
    assert parse_products({"data": {"products": None}}) == ()


def _status(trip: dict[str, object] | None, **extra: object) -> dict[str, object]:
    return {"data": {"status": {"clientStatus": "Looking", "trip": trip, **extra}}}


def test_no_trip() -> None:
    assert parse_status(_status(None)).phase is Phase.NONE
    assert parse_status({}).phase is Phase.NONE


def test_a_trip_still_looking_for_a_driver() -> None:
    state = parse_status(_status({"uuid": "t-1", "clientStatus": "Dispatching"}))
    assert state.phase is Phase.SEARCHING and state.trip_id == "t-1"


def test_a_driver_on_the_way() -> None:
    trip = {
        "uuid": "t-1",
        "clientStatus": "WaitingForPickup",
        "driver": {"name": "Ana María", "status": "Accepted"},
        "vehicle": {
            "make": "Renault",
            "model": "Logan",
            "colorTranslatedName": "Gris",
            "licensePlate": "QWE987",
        },
        "etaStringShort": "4 min",
        "pinVerification": {"pin": "5678"},
    }
    state = parse_status(_status(trip))
    assert state.phase is Phase.MATCHED
    assert state.driver == "Ana"
    assert state.car == Car("Renault", "Logan", "Gris", "QWE987")
    assert state.pickup_min == 4
    assert state.pin == "5678"


def test_the_driver_at_the_pickup_and_the_ride() -> None:
    trip = {"driver": {"name": "Ana", "status": "Arrived"}, "vehicle": {"make": "Kia"}}
    assert parse_status(_status(trip)).phase is Phase.ARRIVED
    trip = {**trip, "clientStatus": "OnTrip", "etaToDestination": 900}
    state = parse_status(_status(trip))
    assert state.phase is Phase.ON_TRIP and state.arrive_min == 15


def test_no_driver_found() -> None:
    data = _status(None, lastRequest={"type": "NoDriversAvailable", "message": "No drivers"})
    assert parse_status(data).phase is Phase.NO_DRIVER


def test_minutes() -> None:
    assert _minutes("6 min", None) == 6
    assert _minutes(None, 7) == 7
    assert _minutes(None, 600) == 10  # seconds
    assert _minutes(None, None) is None
    assert _minutes(None, True) is None


def test_places_the_page_put_in_its_address() -> None:
    drop = {
        "latitude": 10.5,
        "longitude": -70.25,
        "addressLine1": "A Park",
        "addressLine2": "Town",
    }
    url = "https://m.uber.com/go/product-selection?" + urllib.parse.urlencode(
        {"pickup": json.dumps({"latitude": 10.0, "longitude": -70.0}), "drop[0]": json.dumps(drop)}
    )
    place = url_place(url, "drop[0]")
    assert place is not None and place.name == "A Park" and place.area == "Town"
    assert place.point == Point(10.5, -70.25)
    pickup = url_place(url, "pickup")
    assert pickup is not None and pickup.name == ""
    assert url_place(url, "drop[1]") is None
    assert url_place("https://m.uber.com/go/home", "pickup") is None
    assert url_place("https://m.uber.com/go/drop?pickup=nope", "pickup") is None


def test_the_trace_drops_where_anyone_is() -> None:
    data = {
        "trip": {
            "driver": {"name": "Ana", "pictureUrl": "https://x"},
            "pickupLocation": {"latitude": 1.0, "longitude": 2.0, "title": "Corner"},
            "nearbyVehicles": [{"coordinate": [1, 2]}],
        }
    }
    kept = json.dumps(redact(data))
    assert "latitude" not in kept and "pictureUrl" not in kept and "nearbyVehicles" not in kept
    assert "Corner" in kept and "Ana" in kept


# -- place search (2026-12-20: "the airport" found a pub in Bristol) -------------


@pytest.mark.parametrize(
    ("said", "typed"),
    [
        ("the airport", "airport"),
        ("The Airport", "Airport"),
        ("el aeropuerto", "aeropuerto"),
        ("la clínica", "clínica"),
        ("airport", "airport"),
        ("The", "The"),  # nothing left without it: kept
        ("Calle 25 # 24-39", "Calle 25 # 24-39"),
        ("Theatre district", "Theatre district"),  # a word, not the article
    ],
)
def test_search_drops_a_leading_article(said: str, typed: str) -> None:
    assert search_terms(said) == typed


def test_places_in_the_pickups_city_come_first() -> None:
    results = [
        {"addressLine1": "Airport Nurnberg", "addressLine2": "Nuremberg, Germany"},
        {"addressLine1": "Town Airport", "addressLine2": "Springfield, Region, Country"},
        {"addressLine1": "Airport Road", "addressLine2": "Elsewhere, Region"},
        {"addressLine1": "Old Airport", "addressLine2": "springfield, Region"},
    ]
    ranked = [r["addressLine1"] for r in nearby_first(results, "Springfield, Region")]
    assert ranked == ["Town Airport", "Old Airport", "Airport Nurnberg", "Airport Road"]


def test_places_keep_uber_order_without_a_pickup_city() -> None:
    results = [{"addressLine1": "B"}, {"addressLine1": "A"}]
    assert nearby_first(results, "") == results


def test_an_option_on_the_page_reads_as_a_result() -> None:
    assert option_place("Town Airport\nSpringfield, Region\n") == {
        "addressLine1": "Town Airport",
        "addressLine2": "Springfield, Region",
    }
    assert option_place("  Only a name ") == {"addressLine1": "Only a name", "addressLine2": ""}


def test_the_pages_own_list_counts_only_with_every_word_said() -> None:
    listed = [
        {"addressLine1": "Aeropuerto Vanguardia- Town", "addressLine2": "Town, Region"},
        {"addressLine1": "Calle 5 # 1-2", "addressLine2": "Town, Region"},
    ]
    assert [p["addressLine1"] for p in matching(listed, "aeropuerto")] == [
        "Aeropuerto Vanguardia- Town"
    ]
    assert matching(listed, "hospital") == []  # an older list: never the airport
    assert matching(listed, "Aeropuerto vanguardia") == listed[:1]
    assert matching(listed, "") == []


# -- which one (2026-12-20: "the hospital" fits three near him) -----------------


def _r(name: str, area: str, *kinds: str) -> dict[str, object]:
    return {"addressLine1": name, "addressLine2": area, "categories": ["landmark", *kinds]}


TOWN = "Springfield, Region"
HOSPITALS = [
    _r("Springfield General Hospital", "Main St, Springfield, Region"),
    _r("Hospital of the People North", "Oak Ave, Springfield, Region", "hospital"),
    _r("Hospital of the People South", "Elm St, Springfield, Region", "hospital"),
    _r("Hospital Plaza", "Capital, Other Region", "hospital"),  # another city
    _r("Springfield General Hospital", "2nd St, Springfield, Region"),  # same name twice
]
CINEMAS = [
    _r("Cinemark | Mall One", "1st St, Springfield, Region", "theater", "entertainment"),
    _r("Cinemas Plaza", "2nd St, Springfield, Region", "theater", "entertainment"),
    _r("CINEMANIA COMICS", "3rd St, Springfield, Region", "shops_and_services"),
    _r("Cinema Four", "4th St, Springfield, Region", "theater"),
    _r("Cinema Five", "5th St, Springfield, Region", "theater"),
]


def test_several_of_a_kind_near_him_are_asked_about() -> None:
    assert choices(HOSPITALS, "hospital", TOWN) == [
        "Springfield General Hospital",
        "Hospital of the People North",
        "Hospital of the People South",
    ]


def test_only_places_of_the_first_ones_kind_and_three_at_most() -> None:
    assert choices(CINEMAS, "cinema", TOWN) == [
        "Cinemark, Mall One",
        "Cinemas Plaza",
        "Cinema Four",
    ]


def test_one_that_fits_is_not_asked_about() -> None:
    airports = [
        _r("Aeropuerto Town", "Springfield, Region", "airport"),
        _r("Air Base Airport", "Springfield, Region"),
        _r("Airport Far Away", "Capital, Other Region", "airport"),
    ]
    assert choices(airports, "airport", TOWN) == []
    assert choices(airports, "aeropuerto", TOWN) == []


def test_the_name_he_picked_and_addresses_are_not_asked_about() -> None:
    assert choices(HOSPITALS, "Springfield General Hospital", TOWN) == []
    assert choices(CINEMAS, "Cinemark, Mall One", TOWN) == []
    assert choices(HOSPITALS, "Calle 25 # 24-39 hospital", TOWN) == []
