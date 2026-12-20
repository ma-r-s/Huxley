"""The rides skill on a fake Uber: the price, the yes, the trip, what he hears."""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING

from conftest import HERE, until

from huxley_sdk import AudioStream, ContentType
from huxley_skill_rides.tone import NOTE

if TYPE_CHECKING:
    from conftest import Rider


# -- the price -----------------------------------------------------------------


async def test_a_quote_uses_the_watchs_location_and_asks(rider: Rider) -> None:
    await rider.boot()
    out = await rider.call("ride_quote", destination="the airport")
    assert len(rider.watch.asked) == 1
    assert out["say"] == (
        "Economy from Calle 1 #2 to The Airport: 14,900 pesos, pickup in 4 minutes. Book it?"
    )
    assert out["on_yes"] == "ride_book"
    assert {o["ride"] for o in out["other_rides"]} == {"Prioridad", "Moto"}  # no packages
    assert rider.uber.booked == []


async def test_spanish_says_it_in_spanish(rider: Rider) -> None:
    rider.language = "es"
    await rider.boot()
    said = await rider.say("ride_quote", destination="el aeropuerto")
    assert said == (
        "Economy desde Calle 1 #2 hasta El Aeropuerto: 14.900 pesos, "
        "lo recogen en 4 minutos. ¿Lo pido?"
    )


async def test_no_location_from_a_client_that_cant_give_one(rider: Rider) -> None:
    await rider.boot(locates=False)
    said = await rider.say("ride_quote", destination="the airport")
    assert said == "I couldn't get your location. Where should it pick you up?"
    assert rider.watch.asked == []


async def test_a_denied_location_says_how_to_allow_it(rider: Rider) -> None:
    await rider.boot()
    rider.watch.answer = {"error": "denied"}
    said = await rider.say("ride_quote", destination="the airport")
    assert "Allow it for Huxley" in said


async def test_a_watch_that_never_answers_asks_where(rider: Rider) -> None:
    await rider.boot()
    rider.watch.answer = None
    said = await rider.say("ride_quote", destination="the airport")
    assert said.startswith("I couldn't get your location")


async def test_a_poor_fix_is_not_a_pickup(rider: Rider) -> None:
    await rider.boot()
    rider.watch.answer = dict(HERE, accuracy_m="900", age_ms="100")
    said = await rider.say("ride_quote", destination="the airport")
    assert said.startswith("I couldn't get your location")
    assert rider.events("rides.location_answered")[-1]["error"] == "poor_fix"


async def test_a_pickup_said_is_searched_near_the_last_fix(rider: Rider) -> None:
    await rider.boot()
    await rider.call("ride_quote", destination="the airport")  # a fix to search near
    rider.watch.answer = None
    out = await rider.call("ride_quote", destination="the airport", pickup="the bakery")
    assert out["ok"] and len(rider.watch.asked) == 1


async def test_the_last_fix_is_kept_across_a_restart(rider: Rider) -> None:
    # Nobody types their coordinates: a pickup said by name, with no fix
    # now, is searched near the last one, even after a restart.
    await rider.boot()
    await rider.call("ride_quote", destination="the airport")
    await rider.boot(locates=False)
    out = await rider.call("ride_quote", destination="the airport", pickup="the bakery")
    assert out["ok"]


async def test_no_fix_ever_and_no_area_asks_where(rider: Rider) -> None:
    await rider.boot(locates=False)
    said = await rider.say("ride_quote", destination="the airport", pickup="the bakery")
    assert said == "I couldn't get your location. Where should it pick you up?"


async def test_saved_places_by_name(rider: Rider) -> None:
    rider.config = {"places": {"Home": {"lat": 10.01, "lng": -70.02}}}
    await rider.boot()
    out = await rider.call("ride_quote", destination="my home")
    assert out["destination"] == "my home"
    assert rider.events("rides.quoted")[-1]["saved_place"] is True


async def test_the_ride_type_he_asks_for(rider: Rider) -> None:
    await rider.boot()
    out = await rider.call("ride_quote", destination="the airport", ride_type="moto")
    assert out["ride"] == "Moto"
    out = await rider.call("ride_quote", destination="the airport", ride_type="priority")
    assert out["ride"] == "Prioridad"  # the same first five letters


async def test_a_ride_type_not_there_lists_whats_there(rider: Rider) -> None:
    await rider.boot()
    said = await rider.say("ride_quote", destination="the airport", ride_type="helicopter")
    assert said == "Uber has no helicopter there right now. It has Economy, Prioridad and Moto."


async def test_over_the_cap_it_only_says_the_price(rider: Rider) -> None:
    rider.config = {"max_fare": 10_000}
    await rider.boot()
    said = await rider.say("ride_quote", destination="the airport")
    assert "more than your 10,000 pesos limit" in said
    rider.clock.advance(10)
    said = await rider.say("ride_book", answer="yes")
    assert said.startswith("There's no price waiting")
    assert rider.uber.booked == []


async def test_a_place_uber_cant_find(rider: Rider) -> None:
    await rider.boot()
    said = await rider.say("ride_quote", destination="nowhere")
    assert said == "I couldn't find nowhere near you on Uber. Can you say it another way?"


async def test_signed_out_says_so(rider: Rider) -> None:
    await rider.boot()
    rider.uber.fault = "signed_out"
    said = await rider.say("ride_quote", destination="the airport")
    assert said.startswith("Uber signed me out")


async def test_a_slow_uber_is_cut_off(rider: Rider) -> None:
    await rider.boot()
    rider.uber.delay_s = 1.0
    type(rider.skill)._QUOTE_CAP_S = 0.2  # type: ignore[misc]
    try:
        said = await rider.say("ride_quote", destination="the airport")
    finally:
        del type(rider.skill)._QUOTE_CAP_S  # type: ignore[misc]
    assert said.startswith("Uber is taking too long")


# -- the yes -------------------------------------------------------------------


async def test_a_plain_yes_books_it_once(rider: Rider) -> None:
    await rider.boot()
    result = await rider.quote_and_book()
    assert rider.uber.booked == ["Economy"]
    assert isinstance(result.side_effect, AudioStream)
    assert result.side_effect.content_type is ContentType.MIXABLE
    out = await rider.call("ride_book", answer="yes")
    assert out["say"].startswith("You already have a ride.")
    assert rider.uber.booked == ["Economy"]


async def test_a_yes_too_soon_isnt_his(rider: Rider) -> None:
    """The model answering its own question: no time to say it and hear back."""
    await rider.boot()
    await rider.call("ride_quote", destination="the airport")
    rider.clock.advance(1)
    said = await rider.say("ride_book", answer="yes")
    assert said.startswith("Just to be sure: Economy to The Airport for 14,900 pesos.")
    assert rider.uber.booked == []
    rider.clock.advance(10)
    await rider.call("ride_book", answer="yes")
    assert rider.uber.booked == ["Economy"]


async def test_no_and_unclear_dont_book(rider: Rider) -> None:
    await rider.boot()
    await rider.call("ride_quote", destination="the airport")
    rider.clock.advance(10)
    assert (await rider.say("ride_book", answer="hmm, how far is it?")).startswith("Just to be")
    rider.clock.advance(10)
    assert await rider.say("ride_book", answer="no, wait") == "OK, I won't book it."
    rider.clock.advance(10)
    assert (await rider.say("ride_book", answer="yes")).startswith("There's no price waiting")
    assert rider.uber.booked == []


async def test_an_old_price_is_asked_again(rider: Rider) -> None:
    await rider.boot()
    await rider.call("ride_quote", destination="the airport")
    rider.clock.advance(50)
    assert await rider.say("ride_book", answer="yes") == (
        "That price is too old now. Shall I check it again?"
    )
    assert rider.uber.booked == []


async def test_a_new_price_is_said_before_booking(rider: Rider) -> None:
    await rider.boot()
    await rider.call("ride_quote", destination="the airport")
    rider.uber.price_factor = 1.3
    rider.clock.advance(10)
    said = await rider.say("ride_book", answer="yes")
    assert said == "The price changed: Economy to The Airport is now 19,370 pesos. Book it?"
    assert rider.uber.booked == []
    assert rider.trip() is None
    rider.clock.advance(10)
    await rider.call("ride_book", answer="go ahead")
    assert rider.uber.booked == ["Economy"]


async def test_a_lost_answer_never_books_twice(rider: Rider) -> None:
    await rider.boot()
    rider.uber.fault = "unknown"
    await rider.call("ride_quote", destination="the airport")
    rider.clock.advance(10)
    said = await rider.say("ride_book", answer="yes")
    assert said.startswith("I asked Uber for the ride but couldn't see what happened.")
    trip = rider.trip()
    assert trip is not None and trip["phase"] == "requesting"
    assert (await rider.say("ride_quote", destination="the airport")).startswith("You already")
    await until(lambda: (rider.trip() or {}).get("phase") == "searching", "the trip seen")
    assert rider.uber.booked == ["Economy"]


async def test_the_trip_is_saved_before_the_press(rider: Rider) -> None:
    await rider.boot()
    phases: list[str | None] = []
    book = rider.uber.book

    async def watching_book(quote, ride, **kw):  # type: ignore[no-untyped-def]
        phases.append((rider.trip() or {}).get("phase"))
        return await book(quote, ride, **kw)

    rider.uber.book = watching_book  # type: ignore[method-assign]
    await rider.quote_and_book()
    assert phases == ["requesting"]


# -- the trip and what he hears ------------------------------------------------


async def test_the_trip_is_told_as_it_goes(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    rider.clock.advance(25)  # a driver
    await until(lambda: len(rider.turns.said) == 1, "the driver")
    assert (
        "Juan is coming in a white Chevrolet Spark, plate ABC 123, 4 minutes away."
        in (rider.turns.said[0])
    )
    rider.clock.advance(240)  # at the pickup
    await until(lambda: len(rider.turns.said) == 2, "the arrival")
    assert (
        "Your driver is here: white Chevrolet Spark, plate ABC 123. Your PIN is 1234."
        in (rider.turns.said[1])
    )
    rider.clock.advance(60)  # on the way: nothing to say
    await until(lambda: (rider.trip() or {}).get("phase") == "on_trip", "the ride")
    rider.clock.advance(601)
    await until(lambda: len(rider.turns.said) == 3, "the end")
    assert "You've arrived." in rider.turns.said[2]
    assert (rider.trip() or {})["phase"] == "finished"


async def test_unheard_news_is_told_when_he_comes_back(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    rider.turns.unheard = 1
    rider.clock.advance(25)
    await until(lambda: rider.events("rides.announced"), "the try")
    assert rider.turns.said == []
    rider.clock.advance(120)  # still on the way, nearer
    await asyncio.sleep(0.05)
    assert rider.turns.said == []  # the same news isn't pushed again
    await rider.watch.send("device", {"shell": "watch", "location": "1"})
    await until(lambda: rider.turns.said, "the news on coming back")
    assert "2 minutes away" in rider.turns.said[0]  # as it is now, not as it was


async def test_ride_status_says_it_now(rider: Rider) -> None:
    await rider.boot()
    assert await rider.say("ride_status") == "You don't have a ride right now."
    await rider.quote_and_book()
    assert await rider.say("ride_status") == "Uber is still looking for a driver."


async def test_no_driver_is_told(rider: Rider) -> None:
    await rider.boot()
    rider.uber.fault = "no_driver"
    await rider.quote_and_book()
    rider.clock.advance(25)
    await until(lambda: rider.turns.said, "no driver")
    assert "Uber couldn't find a driver." in rider.turns.said[0]


async def test_a_restart_picks_the_trip_back_up(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    await rider.boot()  # a restart: the same storage, a new skill
    assert "Uber ride under way" in rider.skill.prompt_context()  # type: ignore[union-attr]
    rider.clock.advance(25)
    await until(lambda: rider.turns.said, "the driver after a restart")
    assert rider.uber.booked == ["Economy"]


async def test_the_searching_tone_stops_with_a_driver(rider: Rider) -> None:
    await rider.boot()
    result = await rider.quote_and_book()
    assert isinstance(result.side_effect, AudioStream)
    notes: list[bytes] = []

    async def listen() -> None:
        async for chunk in result.side_effect.factory():  # type: ignore[union-attr]
            notes.append(chunk)

    listening = asyncio.create_task(listen())
    await until(lambda: notes, "the first note")
    assert notes[0] == NOTE
    rider.clock.advance(25)
    await asyncio.wait_for(listening, 2.0)  # a driver ends it


async def test_cancel_asks_first(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    assert await rider.say("ride_cancel") == "Cancel your ride? It's free right now."
    rider.clock.advance(1)
    await rider.call("ride_cancel", answer="yes")  # too soon to be his
    assert rider.uber.cancelled == 0
    rider.clock.advance(5)
    assert await rider.say("ride_cancel", answer="yes, cancel it") == "Cancelled."
    assert rider.uber.cancelled == 1
    assert (rider.trip() or {})["phase"] == "cancelled"
    await asyncio.sleep(0.05)
    assert rider.turns.said == []  # he just heard it


async def test_cancel_no_keeps_the_ride(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    await rider.call("ride_cancel")
    rider.clock.advance(5)
    assert await rider.say("ride_cancel", answer="no") == "OK, the ride stays."
    assert rider.uber.cancelled == 0


# -- what the log keeps --------------------------------------------------------


async def test_the_log_never_holds_where_he_is(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    rider.clock.advance(25)
    await until(lambda: rider.turns.said, "the driver")
    logged = json.dumps([fields for _, fields in rider.logs], default=str)
    for value in (*HERE.values(), "10.0001", "-70.0002", "10.02", "-69.99"):
        assert value not in logged


# -- what the review found (2026-12-20) ----------------------------------------


async def test_a_trip_already_at_uber_is_never_booked_over(rider: Rider) -> None:
    from huxley_skill_rides.service import Car, Phase, TripState

    await rider.boot()
    await rider.call("ride_quote", destination="the airport")
    rider.uber.override = TripState(
        Phase.MATCHED, "app-1", "Ana", Car("Kia", "Picanto", "red", "XYZ987"), pickup_min=5
    )
    rider.clock.advance(10)
    said = await rider.say("ride_book", answer="yes")
    assert (
        said
        == "You already have a ride. Ana is coming in a red Kia Picanto, plate XYZ 987, 5 minutes away."
    )
    assert rider.uber.booked == []
    assert (rider.trip() or {})["phase"] == "matched"  # followed from now on


async def test_the_fare_cap_holds_at_booking(rider: Rider) -> None:
    rider.config = {"max_fare": 15_000}
    await rider.boot()
    await rider.call("ride_quote", destination="the airport")  # Economy 14,900
    rider.uber.price_factor = 1.05  # 15,645: inside 10%, over the cap
    rider.clock.advance(10)
    said = await rider.say("ride_book", answer="yes")
    assert "more than your 15,000 pesos limit" in said
    assert rider.uber.booked == []


async def test_one_reading_without_the_trip_doesnt_end_it(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    rider.clock.advance(25)
    await until(lambda: rider.turns.said, "the driver")
    rider.uber.gone = True
    await until(lambda: (rider.trip() or {}).get("phase") == "gone", "the trip gone")
    assert True in rider.uber.reads  # the second reading was from Uber afresh
    await until(lambda: len(rider.turns.said) == 2, "the news")
    assert "Uber doesn't show your ride anymore" in rider.turns.said[1]


async def test_a_single_missing_reading_is_ignored(rider: Rider) -> None:
    from huxley_skill_rides.service import Phase, TripState

    await rider.boot()
    await rider.quote_and_book()
    rider.clock.advance(25)
    await until(lambda: rider.turns.said, "the driver")
    skill = rider.skill
    assert skill is not None
    await skill._apply(TripState(Phase.NONE))
    assert (rider.trip() or {})["phase"] == "matched"


async def test_a_driver_cancelling_is_said_and_the_next_one_too(rider: Rider) -> None:
    from huxley_skill_rides.service import Phase, TripState

    await rider.boot()
    await rider.quote_and_book()
    rider.clock.advance(25)
    await until(lambda: len(rider.turns.said) == 1, "the first driver")
    rider.uber.override = TripState(Phase.SEARCHING, "trip-1")
    await until(lambda: len(rider.turns.said) == 2, "the cancel")
    assert "Your driver cancelled; Uber is looking for another one." in rider.turns.said[1]
    rider.uber.override = None
    await until(lambda: len(rider.turns.said) == 3, "the next driver")
    assert "Juan is coming" in rider.turns.said[2]


async def test_about_a_minute_away_is_said(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    rider.clock.advance(25)
    await until(lambda: len(rider.turns.said) == 1, "the driver")
    rider.clock.advance(185)  # 35 s to the pickup
    await until(lambda: len(rider.turns.said) == 2, "a minute away")
    assert (
        "Juan is about a minute away: white Chevrolet Spark, plate ABC 123."
        in (rider.turns.said[1])
    )


async def test_cancel_holds_when_the_fee_changed(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    rider.clock.advance(130)  # still free (until 140 s)
    assert await rider.say("ride_cancel") == "Cancel your ride? It's free right now."
    rider.clock.advance(15)  # now it costs
    said = await rider.say("ride_cancel", answer="yes")
    assert said == "Cancelling now costs $ 3.000. Cancel anyway?"
    assert rider.uber.cancelled == 0
    rider.clock.advance(5)
    assert await rider.say("ride_cancel", answer="yes") == "Cancelled."
    assert rider.uber.cancelled == 1


async def test_a_booking_cut_off_is_still_followed(rider: Rider) -> None:
    await rider.boot()
    await rider.call("ride_quote", destination="the airport")
    pressed = asyncio.Event()

    async def slow_book(*args, **kw):  # type: ignore[no-untyped-def]
        pressed.set()
        await asyncio.sleep(10)

    rider.uber.book = slow_book  # type: ignore[method-assign]
    rider.clock.advance(10)
    booking = asyncio.create_task(rider.call("ride_book", answer="yes"))
    await pressed.wait()
    booking.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await booking
    assert (rider.trip() or {})["phase"] == "requesting"
    assert rider.skill is not None and rider.skill._watching


async def test_a_pressed_ride_never_seen_is_failed_after_the_grace(rider: Rider) -> None:
    await rider.boot()
    rider.uber.fault = "unknown"
    rider.uber.gone = True  # Uber never shows it
    await rider.call("ride_quote", destination="the airport")
    rider.clock.advance(10)
    await rider.call("ride_book", answer="yes")
    await asyncio.sleep(0.05)
    assert (rider.trip() or {})["phase"] == "requesting"  # inside the grace
    rider.clock.advance(100)
    await until(lambda: (rider.trip() or {}).get("phase") == "failed", "failed")
    await until(lambda: rider.turns.said, "the news")
    assert "it may not have gone through" in rider.turns.said[0]


async def test_status_finds_a_trip_it_lost_track_of(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    rider.uber.fault = "signed_out"
    await until(lambda: (rider.trip() or {}).get("phase") == "unknown", "lost track")
    rider.uber.fault = None
    rider.clock.advance(25)
    assert (await rider.say("ride_status")).startswith("Juan is coming")
    assert (rider.trip() or {})["phase"] == "matched"
    assert rider.uber.booked == ["Economy"]


async def test_news_he_just_asked_for_isnt_said_again(rider: Rider) -> None:
    await rider.boot()
    await rider.quote_and_book()
    rider.turns.open.clear()  # he's mid-turn: the announcement waits
    rider.clock.advance(25)
    await until(lambda: rider.turns.waiting, "the announcement queued")
    assert (await rider.say("ride_status")).startswith("Juan is coming")
    await until(lambda: not rider.turns.waiting, "the queued one withdrawn")
    rider.turns.open.set()
    await asyncio.sleep(0.05)
    assert rider.turns.said == []


async def test_several_places_of_a_kind_are_asked_about_before_a_price(rider: Rider) -> None:
    rider.uber.several["the hospital"] = ["General Hospital", "North Clinic Hospital"]
    await rider.boot()
    result = await rider.call("ride_quote", destination="the hospital")
    assert result["say"] == "I found General Hospital and North Clinic Hospital. Which one?"
    assert result["choices"] == ["General Hospital", "North Clinic Hospital"]
    rider.clock.advance(10)
    assert (await rider.say("ride_book", answer="yes")).startswith("There's no price")
    said = await rider.say("ride_quote", destination="North Clinic Hospital")
    assert said.startswith("Economy from")
    assert "North Clinic Hospital" in said
