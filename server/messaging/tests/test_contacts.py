"""The helpers the messaging skills share. How each is used is covered by the
skills' own tests; here, the rules that decide what gets saved and said."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import pytest

from huxley_messaging.contacts import (
    complete_number,
    contact_key,
    load_contacts,
    message_day,
    real_number,
    save_contacts,
)
from huxley_messaging.inbox import InboxBuffer

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("said", "code", "number"),
    [
        ("300 123 4567", "+57", "+573001234567"),
        ("573001234567", "+57", "+573001234567"),  # already carries the code
        ("+3001234567", "+57", "+573001234567"),  # a "+" with no code behind it
        ("+34612345678", "+57", "+34612345678"),  # another country, as given
        ("30012345678", "+57", "+5730012345678"),  # one digit too many stays local
        ("3001234567", None, "+3001234567"),
    ],
)
def test_complete_number(said: str, code: str | None, number: str) -> None:
    assert complete_number(said, code) == number


def test_a_number_with_a_digit_missing_or_extra_is_not_real() -> None:
    assert real_number("+573001234567")
    assert not real_number("+57300123456")
    assert not real_number("+5730012345678")
    assert not real_number("3001234567")


def test_contact_key_is_the_only_one_that_fits() -> None:
    contacts = {"juan miguel ruiz": "a", "adela ruiz": "b", "adela mora": "c"}
    assert contact_key("juan miguel", contacts) == "juan miguel ruiz"
    assert contact_key("adela mora", contacts) == "adela mora"
    assert contact_key("adela", contacts) is None  # two of them: ask which


def test_contacts_file_round_trip_and_damage(tmp_path: Path) -> None:
    assert load_contacts(tmp_path) == {}
    save_contacts(tmp_path / "data", {"ana": "+573001234567"})
    assert load_contacts(tmp_path / "data") == {"ana": "+573001234567"}
    (tmp_path / "contacts.json").write_text(json.dumps({" Ana ": "+57 300 123-4567", "x": 3}))
    assert load_contacts(tmp_path) == {"ana": "+573001234567"}
    (tmp_path / "contacts.json").write_text("{")
    assert load_contacts(tmp_path) == {}


def test_message_day_is_the_weekday_in_his_time() -> None:
    bogota = ZoneInfo("America/Bogota")
    ts = datetime(2026, 12, 14, 2, 5, tzinfo=ZoneInfo("UTC")).timestamp()  # Sunday there
    assert message_day(ts, bogota, "es") == "el domingo a las 21:05"


async def test_the_buffer_takes_any_key_and_message() -> None:
    bursts: list[tuple[str, str, list[dict[str, int]]]] = []

    async def flush(key: str, name: str, messages: list[dict[str, int]]) -> None:
        bursts.append((key, name, messages))

    buffer: InboxBuffer[str, dict[str, int]] = InboxBuffer(debounce_seconds=0.01, on_flush=flush)
    buffer.add("+573001234567", "Ana", {"n": 1})
    buffer.add("+573001234567", "Ana", {"n": 2})
    await asyncio.sleep(0.05)
    assert bursts == [("+573001234567", "Ana", [{"n": 1}, {"n": 2}])]
