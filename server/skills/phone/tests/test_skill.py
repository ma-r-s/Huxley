"""Tests for PhoneSkill: the phone's reports, the tool, the charge reminders."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from huxley_skill_phone import skill as skill_mod
from huxley_skill_phone.skill import PhoneSkill

from huxley_sdk import InjectOutcome
from huxley_sdk.testing import make_test_context

TZ = ZoneInfo("America/Bogota")


class _Storage:
    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = dict(values or {})

    async def get_setting(self, key: str, default: str | None = None) -> str | None:
        return self.values.get(key, default)

    async def set_setting(self, key: str, value: str) -> None:
        self.values[key] = value


class Harness:
    """A PhoneSkill with a fake clock (10:00 by default) and a fake
    `inject_turn_and_wait` whose outcome and timing the test sets."""

    def __init__(
        self, config: dict[str, Any] | None = None, stored: dict[str, str] | None = None
    ) -> None:
        self.said: list[str] = []
        self.keys: list[str] = []
        self.withdrawn: list[str] = []
        self.outcome = InjectOutcome.DELIVERED
        self.hold: asyncio.Event | None = None  # set: turns wait until it fires
        self.subs: list[str] = []
        # server_events sent; `reply` (if set) answers each phone.call like the app.
        self.emitted: list[tuple[str, dict[str, Any]]] = []
        self.reply: dict[str, Any] | None = None
        self.storage = _Storage(stored)
        self.config = config or {}
        self.now = datetime(2026, 12, 9, 10, 0, tzinfo=TZ)
        self.skill = PhoneSkill()

    async def setup(self) -> Harness:
        async def wait(prompt: str, /, **kw: Any) -> InjectOutcome:
            try:
                if self.hold is not None:
                    await self.hold.wait()
            except asyncio.CancelledError:
                self.withdrawn.append(prompt)
                raise
            self.said.append(prompt)
            self.keys.append(kw["dedup_key"])
            return self.outcome

        def subscribe(key: str, handler: object, /) -> None:
            self.subs.append(key)

        async def emit(event: str, data: dict[str, Any] | None = None, /) -> None:
            self.emitted.append((event, dict(data or {})))
            if self.reply is not None and data is not None:
                reply = {"id": data["id"], **self.reply}
                asyncio.get_running_loop().call_soon(
                    lambda: asyncio.ensure_future(self.skill._on_call_result(reply))
                )

        ctx = dataclasses.replace(
            make_test_context(config=self.config, language="es"),
            inject_turn_and_wait=wait,
            subscribe_client_event=subscribe,
            emit_server_event=emit,
            storage=self.storage,
        )
        await self.skill.setup(ctx)
        self.skill._now = lambda: self.now  # type: ignore[method-assign]
        return self

    async def report(
        self, pct: int, plugged: str = "none", battery: str | None = None, **extra: Any
    ) -> None:
        if battery is None:
            battery = "discharging" if plugged == "none" else "charging"
        await self.skill._on_status({"pct": pct, "plugged": plugged, "battery": battery, **extra})
        for _ in range(5):  # spoken lines run as their own tasks
            await asyncio.sleep(0)

    def at(self, hour: int, minute: int = 0, day: int = 9) -> None:
        self.now = datetime(2026, 12, day, hour, minute, tzinfo=TZ)

    async def tool(self) -> dict[str, Any]:
        out: dict[str, Any] = json.loads((await self.skill.handle("get_phone_battery", {})).output)
        return out


async def _h(**kw: Any) -> Harness:
    return await Harness(**kw).setup()


async def test_subscribes_to_the_phone_event() -> None:
    h = await _h()
    assert h.subs == ["phone.status", "phone.call_result"]


async def test_tool_before_any_report() -> None:
    h = await _h()
    unknown = await h.tool()
    assert unknown["known"] is False
    assert "can't see" in unknown["note"]  # never "look at the screen"


async def test_tool_reports_the_last_level_and_charger() -> None:
    h = await _h()
    await h.report(63, "ac")
    assert await h.tool() == {"known": True, "percent": 63, "charging": True}


async def test_tool_says_how_old_a_stale_report_is(monkeypatch: pytest.MonkeyPatch) -> None:
    import huxley_skill_phone.skill as mod

    h = await _h()
    await h.report(50)
    real = mod.time.monotonic
    monkeypatch.setattr(mod.time, "monotonic", lambda: real() + 45 * 60)
    data = await h.tool()
    assert data["minutes_since_report"] == 45 and data["charging"] is False


async def test_reminds_once_at_each_threshold_on_the_way_down() -> None:
    h = await _h()
    for pct in (40, 25, 21, 20, 19, 21, 20, 15, 10, 9, 6, 5, 4, 1):
        await h.report(pct)
    assert len(h.said) == 3
    assert "20 por ciento" in h.said[0] and "Díselo al usuario" in h.said[0]
    assert "10 por ciento" in h.said[1]
    assert "5 por ciento" in h.said[2] and "a punto de apagarse" in h.said[2]
    assert "a punto de apagarse" not in h.said[0]
    assert h.keys == ["phone.battery_low"] * 3


async def test_a_jump_past_two_thresholds_says_it_once() -> None:
    h = await _h()
    await h.report(30)
    await h.report(8)
    assert len(h.said) == 1 and "8 por ciento" in h.said[0]


async def test_no_reminder_while_charging() -> None:
    h = await _h()
    for pct in (12, 13, 15, 19, 25):
        await h.report(pct, "usb")
    assert h.said == []


async def test_plugged_in_but_draining_gets_a_reminder_about_the_charger() -> None:
    h = await _h()
    await h.report(24, "usb")
    for pct in (23, 22, 21, 20):  # the charger can't keep up
        await h.report(pct, "usb")
    assert len(h.said) == 1 and "conectado pero no está cargando" in h.said[0]
    assert (await h.tool())["plugged_in_but_not_charging"] is True


async def test_a_reseated_cable_that_charges_again_is_confirmed() -> None:
    h = await _h()
    await h.report(24, "usb")
    await h.report(20, "usb")  # draining: reminded
    await h.report(21, "usb")  # rising again: charging
    assert len(h.said) == 2 and "ya está cargando" in h.said[1]


async def test_a_full_phone_dipping_on_its_charger_is_still_charging() -> None:
    h = await _h()
    for pct in (100, 98, 96, 95):
        await h.report(pct, "ac", "full")
    assert (await h.tool())["charging"] is True


async def test_going_on_a_charger_after_a_heard_reminder_is_confirmed_once() -> None:
    h = await _h()
    await h.report(19)
    await h.report(18, "ac")
    await h.report(18, "none")  # flapping cable
    await h.report(18, "ac")
    assert len(h.said) == 2 and "ya está cargando" in h.said[1]
    assert h.keys[1] == "phone.charging"


async def test_no_confirmation_for_a_reminder_he_never_heard() -> None:
    h = await _h()
    h.outcome = InjectOutcome.EXPIRED  # the walkie was off
    await h.report(19)
    h.outcome = InjectOutcome.DELIVERED
    await h.report(18, "ac")
    assert len(h.said) == 1  # the reminder's own (expired) attempt only


async def test_plugging_in_withdraws_a_reminder_still_waiting() -> None:
    h = await _h()
    h.hold = asyncio.Event()  # nobody can hear yet
    await h.report(19)
    await h.report(19, "ac")
    h.hold.set()
    for _ in range(5):
        await asyncio.sleep(0)
    assert h.said == [] and len(h.withdrawn) == 1


async def test_unplugged_well_above_rearms_every_threshold() -> None:
    h = await _h()
    for pct in (20, 10, 5):
        await h.report(pct)
    await h.report(6, "ac")
    await h.report(25, "ac")
    await h.report(25)  # off the charger at 25: all three again
    await h.report(20)
    assert len(h.said) == 5 and "20 por ciento" in h.said[4]


async def test_a_cable_flapping_low_repeats_nothing() -> None:
    h = await _h()
    await h.report(19)
    await h.report(19, "ac")
    await h.report(18)
    await h.report(18, "ac")
    await h.report(18)
    assert [s for s in h.said if "por ciento" in s] == [h.said[0]]


async def test_a_restart_mid_discharge_doesnt_repeat_a_threshold() -> None:
    first = await _h()
    await first.report(19)
    second = await _h(stored=first.storage.values)
    await second.report(18)
    await second.report(9)
    assert len(second.said) == 1 and "9 por ciento" in second.said[0]


async def test_quiet_hours_hold_a_reminder_until_morning() -> None:
    h = await _h()
    h.at(23, 30)
    await h.report(30)
    await h.report(19)
    h.at(3)
    await h.report(16)
    assert h.said == []
    h.at(7, 5, day=10)
    await h.report(15)
    assert len(h.said) == 1 and "15 por ciento" in h.said[0]


async def test_quiet_hours_off() -> None:
    h = await _h(config={"quiet_hours": "off"})
    h.at(3)
    await h.report(19)
    assert len(h.said) == 1


async def test_one_evening_reminder_a_night_when_low() -> None:
    h = await _h()
    h.at(19, 50)
    await h.report(45)
    assert h.said == []
    h.at(20, 10)
    await h.report(44)
    h.at(21, 0)
    await h.report(43)
    assert len(h.said) == 1 and "esta noche" in h.said[0] and "44 por ciento" in h.said[0]
    h.at(20, 30, day=10)
    await h.report(40)
    assert len(h.said) == 2


async def test_no_evening_reminder_when_charging_or_charged_enough() -> None:
    h = await _h()
    h.at(20, 30)
    await h.report(45, "ac")
    await h.report(60)
    assert h.said == []


async def test_the_evening_reminder_survives_a_restart_once() -> None:
    h = await _h()
    h.at(20, 30)
    await h.report(45)
    again = await _h(stored=h.storage.values)
    again.at(21, 0)
    await again.report(44)
    assert again.said == []


async def test_the_evening_reminder_can_be_turned_off() -> None:
    h = await _h(config={"evening_below": 0})
    h.at(20, 30)
    await h.report(30)
    assert h.said == []


async def test_a_phone_that_speaks_for_itself_gets_no_second_voice() -> None:
    h = await _h(config={"remind_at": [], "evening_below": 0})
    h.at(20, 30)
    for pct in (30, 19, 9, 4, 1):
        await h.report(pct)
    await h.report(2, "ac")
    assert h.said == []


async def test_a_threshold_beats_the_evening_reminder() -> None:
    h = await _h()
    h.at(20, 30)
    await h.report(19)
    assert len(h.said) == 1 and "esta noche" not in h.said[0]


async def test_unknown_level_or_charger_never_reminds() -> None:
    h = await _h()
    await h.report(-1)
    await h.report(10, "unknown")
    assert h.said == []


async def test_a_hotspot_kept_off_on_purpose_warns_nobody() -> None:
    """`disabled`: off because the phone itself is the device (hotspot.sh off)."""
    h = await _h()
    await h.report(80, hotspot="disabled", reason="disable_ok")
    await h.report(80, hotspot="off", reason="tick")
    warn = h.skill._logger.awarning  # type: ignore[union-attr]
    warned = [c.kwargs["reason"] for c in warn.call_args_list if c.args == ("phone.hotspot_off",)]
    assert warned == ["tick"]


@pytest.mark.parametrize(
    "data",
    [
        {"pct": "lots", "plugged": "none"},
        {"pct": 150, "plugged": "none"},
        {"pct": True, "plugged": "none"},
        {"pct": 10, "plugged": "solar"},
        {"pct": 10},
        {},
    ],
)
async def test_bad_reports_are_ignored(data: dict[str, Any]) -> None:
    h = await _h()
    await h.skill._on_status(data)
    assert (await h.tool())["known"] is False and h.said == []


async def test_thresholds_from_config() -> None:
    h = await _h(config={"remind_at": [50, 15], "rearm_at": 60})
    for pct in (55, 50, 20, 15, 5):
        await h.report(pct)
    assert len(h.said) == 2 and "50 por ciento" in h.said[0] and "15 por ciento" in h.said[1]
    assert "a punto de apagarse" in h.said[1]


async def test_bad_config_falls_back_to_defaults() -> None:
    h = await _h(
        config={"remind_at": ["x"], "rearm_at": 0, "quiet_hours": "nope", "timezone": "Mars/Base"}
    )
    await h.report(20)
    assert len(h.said) == 1


async def test_handle_before_setup_raises() -> None:
    with pytest.raises(RuntimeError, match="setup"):
        await PhoneSkill().handle("get_phone_battery", {})


# --- calls by name (T1.67) ---


async def _h_calls() -> Harness:
    return await Harness(config={"calls": True}).setup()


async def _call(h: Harness, name: str = "maria") -> dict[str, Any]:
    out: dict[str, Any] = json.loads(
        (await h.skill.handle("call_phone_contact", {"name": name})).output
    )
    return out


async def test_call_tool_is_offered_only_when_enabled() -> None:
    assert [t.name for t in (await Harness().setup()).skill.tools] == ["get_phone_battery"]
    h = await _h_calls()
    assert [t.name for t in h.skill.tools] == ["get_phone_battery", "call_phone_contact"]
    assert "phone.call_result" in h.subs


async def test_call_dialing_sends_only_the_asked_name() -> None:
    h = await _h_calls()
    h.reply = {"status": "dialing", "name": "María Pérez"}
    out = await _call(h, "maría")
    assert h.emitted == [("phone.call", {"id": "1", "name": "maría"})]
    assert out["calling"] == "María Pérez"
    assert "finish speaking" in out["note"]


async def test_call_ambiguous_returns_candidates() -> None:
    h = await _h_calls()
    h.reply = {"status": "ambiguous", "candidates": [f"Ana {i}" for i in range(8)]}
    out = await _call(h, "ana")
    assert out["ambiguous"] is True
    assert out["candidates"] == [f"Ana {i}" for i in range(5)]


async def test_call_not_found() -> None:
    h = await _h_calls()
    h.reply = {"status": "not_found"}
    out = await _call(h)
    assert out["found"] is False
    # He is blind: never "how is it saved", never "shall I read the list".
    assert "Never ask how the contact is written or saved" in out["note"]


async def test_call_confirm_asks_before_calling() -> None:
    h = await _h_calls()
    h.reply = {"status": "confirm", "name": "Víctor Pérez"}
    out = await _call(h, "bictor peres")
    assert out["confirm"] == "Víctor Pérez"
    assert "calling" not in out
    assert "exactly that name" in out["note"]


async def test_call_confirm_without_a_name_is_a_failure() -> None:
    h = await _h_calls()
    h.reply = {"status": "confirm"}
    assert (await _call(h))["ok"] is False


async def test_call_other_status_is_a_failure() -> None:
    h = await _h_calls()
    h.reply = {"status": "no_permission"}
    out = await _call(h)
    assert out["ok"] is False and "no_permission" in out["why"]


async def test_call_without_the_phone_connected_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(skill_mod, "CALL_TIMEOUT_S", 0.05)
    h = await _h_calls()
    out = await _call(h)
    assert out["ok"] is False and "isn't the device connected" in out["why"]
    assert h.skill._calls == {}
    # A phone that answers after this must not dial.
    assert h.emitted[-1] == ("phone.call_cancel", {"id": "1"})


async def test_call_needs_a_name_and_ignores_unknown_ids() -> None:
    h = await _h_calls()
    assert "error" in await _call(h, "  ")
    assert h.emitted == []
    await h.skill._on_call_result({"id": "99", "status": "dialing"})  # nobody waits: no error
