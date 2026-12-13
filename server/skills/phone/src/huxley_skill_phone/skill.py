"""Phone skill: the user's phone, as a small app on it reports it.

Some users reach the server through their phone (its Wi-Fi hotspot), so a
flat phone takes the voice device offline with it. A companion app on the
phone (clients/hotspot-keeper) reports the phone's battery and charger as
the event `phone.status`, over HTTP (docs/protocol.md "HTTP: /events"). This
skill keeps the last report, answers `get_phone_battery`, and reminds the
user to charge the phone (docs/skills/phone.md):

- once at each threshold (20, 10, 5 %) on the way down while it isn't
  charging, never in quiet hours (said at the first report after them);
- once in the evening when it is low and not charging, before the night,
  when phones mostly run flat;
- once more, briefly, when it goes on a charger after a reminder he heard
  (he may not be able to see the charging icon). A reminder still waiting
  to be said when he plugs it in is withdrawn.

"Charging" means plugged in and charging (or full) and not falling: a weak
charger or a loose cable that still drains gets reminders too, worded for it.

Calls by name (T1.67): `call_phone_contact(name)` sends `server_event
phone.call {id, name}` to the connected client. The phone's app, when it is
the client, matches the name against its own contacts (the contact list
never leaves the phone) and answers `client_event phone.call_result {id,
status, name?, candidates?}`, `status` one of `dialing`, `confirm` (one
contact, but only part of the name or a name that sounds like it: ask him
first), `ambiguous`, `not_found`, `no_permission`; it dials once the answer
has been spoken. Any
other client never answers, and the tool says no call can be made from here;
`server_event phone.call_cancel {id}` then tells a phone that answered too
late not to dial.

`phone.status` data (schema 1): `pct` (0-100, -1 unknown), `plugged`
(`none`, `ac`, `usb`, `wireless`, `dock`, `unknown`), `battery` (`charging`,
`discharging`, `full`, `not_charging`, `unknown`), `hotspot` (`on`, `off`,
`disabled` (kept off on purpose: no walkie), `unknown`), `failures`, `version`,
`uptime_s`, `reason`.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta
from datetime import time as dtime
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from huxley_sdk import (
    InjectOutcome,
    InjectPriority,
    SkillContext,
    SkillLogger,
    ToolDefinition,
    ToolResult,
)

EVENT = "phone.status"
CALL_EVENT = "phone.call"
CALL_RESULT_EVENT = "phone.call_result"
CALL_CANCEL_EVENT = "phone.call_cancel"
# The phone's app answers a call request at once (a contacts lookup); no
# answer by then means the connected client isn't the phone.
CALL_TIMEOUT_S = 5.0
MAX_CANDIDATES = 5
REMIND_AT_DEFAULT: tuple[int, ...] = (20, 10, 5)
# Charged back to this, the reminders apply again even if the unplug was
# never seen (a server restart while it charged).
REARM_PCT_DEFAULT = 30
EVENING_AT_DEFAULT = "20:00"
EVENING_BELOW_DEFAULT = 50
QUIET_HOURS_DEFAULT = "22:00-07:00"
TIMEZONE_DEFAULT = "America/Bogota"
SOURCES = frozenset({"ac", "usb", "wireless", "dock"})
KNOWN_PLUGGED = SOURCES | {"none", "unknown"}
# Plugged in yet this many points below its level since it last rose on
# the charger: the charger can't keep up (weak charger, loose cable), so it
# isn't charging. Not above DRAIN_BELOW: a full phone on its charger lets
# the level dip a few points before topping up.
DRAIN_POINTS = 3
DRAIN_BELOW = 90
# A reminder that can't be said within this long (the device is off) is
# dropped: the next threshold says it with a newer number.
REMIND_EXPIRY = timedelta(minutes=30)
CHARGING_EXPIRY = timedelta(minutes=5)
# The app reports at least every 15 min; older than this, the tool says how old.
STALE_S = 20 * 60
# storage: the lowest threshold already said (so a server restart in the
# middle of a discharge doesn't say it again) and the last evening nudged.
WARNED_KEY = "warned"
EVENING_KEY = "evening"

_TOOL_DESCRIPTIONS: dict[str, str] = {
    "es": (
        "Cuánta batería tiene el teléfono celular del usuario (no este aparato) "
        "y si está cargando. Úsala cuando pregunte por la batería o la carga "
        "del teléfono o del celular."
    ),
    "en": (
        "How much battery the user's mobile phone has (not this device) and "
        "whether it is charging. Use it when asked about the phone's battery "
        "or charge."
    ),
    "fr": (
        "Combien de batterie a le téléphone portable de l'utilisateur (pas cet "
        "appareil) et s'il est en charge. À utiliser quand on demande la "
        "batterie ou la charge du téléphone."
    ),
}

_CALL_DESCRIPTIONS: dict[str, str] = {
    "es": (
        "Hace una llamada telefónica normal desde el celular del usuario a uno "
        "de sus contactos, por el nombre. Úsala cuando el usuario pida llamar "
        "a alguien. Pasa el nombre tal como lo dijo."
    ),
    "en": (
        "Places an ordinary phone call from the user's mobile phone to one of "
        "their contacts, by name. Use it when the user asks to call someone. "
        "Pass the name as they said it."
    ),
    "fr": (
        "Passe un appel téléphonique normal depuis le portable de l'utilisateur "
        "à l'un de ses contacts, par son nom. À utiliser quand l'utilisateur "
        "demande d'appeler quelqu'un. Passe le nom tel qu'il l'a dit."
    ),
}

# inject_turn prompts are instructions to the model: say what to tell the
# user, or it treats them as a silent note.
_REMIND: dict[str, str] = {
    "es": (
        "El teléfono celular del usuario tiene {pct} por ciento de batería y no "
        "está cargando. Díselo al usuario con calma, en una frase, y pídele que "
        "lo conecte al cargador.{urgent}"
    ),
    "en": (
        "The user's mobile phone is at {pct} percent battery and not charging. "
        "Tell the user calmly, in one sentence, and ask them to plug it into "
        "its charger.{urgent}"
    ),
    "fr": (
        "Le téléphone portable de l'utilisateur est à {pct} pour cent de batterie "
        "et ne charge pas. Dis-le calmement à l'utilisateur, en une phrase, et "
        "demande-lui de le brancher sur son chargeur.{urgent}"
    ),
}
_REMIND_DRAINING: dict[str, str] = {
    "es": (
        "El teléfono celular del usuario está conectado pero no está cargando: "
        "tiene {pct} por ciento y sigue bajando. Díselo al usuario con calma, en "
        "una frase, y pídele que revise que el cargador esté bien conectado al "
        "teléfono y al enchufe.{urgent}"
    ),
    "en": (
        "The user's mobile phone is plugged in but not charging: it is at {pct} "
        "percent and still falling. Tell the user calmly, in one sentence, and "
        "ask them to check the charger is firmly in the phone and the socket.{urgent}"
    ),
    "fr": (
        "Le téléphone portable de l'utilisateur est branché mais ne charge pas : "
        "il est à {pct} pour cent et baisse encore. Dis-le calmement, en une "
        "phrase, et demande de vérifier que le chargeur est bien branché au "
        "téléphone et à la prise.{urgent}"
    ),
}
_URGENT: dict[str, str] = {
    "es": " Está a punto de apagarse.",
    "en": " It is about to switch off.",
    "fr": " Il est sur le point de s'éteindre.",
}
_EVENING: dict[str, str] = {
    "es": (
        "Ya es de noche y el teléfono celular del usuario tiene {pct} por ciento "
        "de batería y no está cargando. Pídele con calma, en una frase, que lo "
        "deje conectado al cargador esta noche."
    ),
    "en": (
        "It is evening and the user's mobile phone is at {pct} percent battery "
        "and not charging. Ask them calmly, in one sentence, to leave it on its "
        "charger tonight."
    ),
    "fr": (
        "C'est le soir et le téléphone portable de l'utilisateur est à {pct} pour "
        "cent de batterie et ne charge pas. Demande-lui calmement, en une phrase, "
        "de le laisser sur son chargeur cette nuit."
    ),
}
_CHARGING: dict[str, str] = {
    "es": (
        "El teléfono celular del usuario ya está cargando. Díselo al usuario en una frase corta."
    ),
    "en": "The user's mobile phone is charging now. Tell the user in one short sentence.",
    "fr": (
        "Le téléphone portable de l'utilisateur est en charge maintenant. Dis-le "
        "à l'utilisateur en une phrase courte."
    ),
}


def _bucket(language: str) -> str:
    """The translation to use for a language code ("es-CO" is "es"); English otherwise."""
    code = language.lower()
    for key in ("es", "en", "fr"):
        if code.startswith(key):
            return key
    return "en"


def _thresholds(raw: object) -> tuple[int, ...]:
    if raw == []:
        return ()  # off: the phone says it itself (hotspot-keeper's BatteryVoice)
    if isinstance(raw, list) and raw and all(isinstance(t, int) and 0 < t < 100 for t in raw):
        return tuple(sorted(set(raw), reverse=True))
    return REMIND_AT_DEFAULT


def _clock(raw: object, default: str) -> dtime:
    text = raw if isinstance(raw, str) else default
    try:
        hours, minutes = text.strip().split(":")
        return dtime(int(hours), int(minutes))
    except ValueError:
        hours, minutes = default.split(":")
        return dtime(int(hours), int(minutes))


def _span(raw: object, default: str) -> tuple[dtime, dtime] | None:
    """`"22:00-07:00"` as (start, end); `""` or `"off"`: no quiet hours."""
    if isinstance(raw, str) and raw.strip().lower() in ("", "off"):
        return None
    text = raw if isinstance(raw, str) else default
    try:
        start, end = text.split("-")
        return _clock(start, "22:00"), _clock(end, "07:00")
    except ValueError:
        return _span(default, default)


def _within(now: dtime, span: tuple[dtime, dtime]) -> bool:
    start, end = span
    if start <= end:
        return start <= now < end
    return now >= start or now < end  # across midnight


class PhoneSkill:
    """Keeps the phone's last report; reminds the user to charge it."""

    config_schema: ClassVar[dict[str, Any] | None] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "remind_at": {
                "type": "array",
                "items": {"type": "integer", "minimum": 1, "maximum": 99},
                "title": "Remind at (percent)",
                "default": list(REMIND_AT_DEFAULT),
                "x-huxley:help": (
                    "Battery levels at which the user is reminded to charge the "
                    "phone, once each on the way down, while it isn't charging."
                ),
            },
            "rearm_at": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "title": "Re-arm at (percent)",
                "default": REARM_PCT_DEFAULT,
                "x-huxley:help": "Charged back to this level, the reminders apply again.",
            },
            "evening_at": {
                "type": "string",
                "title": "Evening reminder (HH:MM)",
                "default": EVENING_AT_DEFAULT,
                "x-huxley:help": (
                    "From this time until quiet hours, one reminder a night to "
                    "leave the phone charging, if it is below `evening_below`."
                ),
            },
            "evening_below": {
                "type": "integer",
                "minimum": 0,
                "maximum": 100,
                "title": "Evening reminder below (percent)",
                "default": EVENING_BELOW_DEFAULT,
                "x-huxley:help": "0 turns the evening reminder off.",
            },
            "quiet_hours": {
                "type": "string",
                "title": "Quiet hours (HH:MM-HH:MM)",
                "default": QUIET_HOURS_DEFAULT,
                "x-huxley:help": (
                    "No reminders in this span (the first report after it says "
                    "one if still due). 'off' for none."
                ),
            },
            "calls": {
                "type": "boolean",
                "title": "Phone calls by name",
                "default": False,
                "x-huxley:help": (
                    "Offer `call_phone_contact`: only when the phone itself is "
                    "the device talking to Huxley (its assistant mode, T1.67). "
                    "Off for a walkie: the tool would only ever say no."
                ),
            },
            "timezone": {
                "type": "string",
                "title": "Time zone",
                "default": TIMEZONE_DEFAULT,
                "x-huxley:help": "IANA name the evening and quiet hours are read in.",
            },
        },
    }

    # storage: WARNED_KEY, EVENING_KEY.
    data_schema_version: ClassVar[int] = 1

    def __init__(self) -> None:
        self._logger: SkillLogger | None = None
        self._ctx: SkillContext | None = None
        self._language = "en"
        self._remind_at = REMIND_AT_DEFAULT
        self._rearm_at = REARM_PCT_DEFAULT
        self._evening_at = _clock(EVENING_AT_DEFAULT, EVENING_AT_DEFAULT)
        self._evening_below = EVENING_BELOW_DEFAULT
        self._quiet = _span(QUIET_HOURS_DEFAULT, QUIET_HOURS_DEFAULT)
        self._tz = ZoneInfo(TIMEZONE_DEFAULT)
        # The last report: (pct, plugged, time.monotonic()).
        self._last: tuple[int, str, float] | None = None
        self._charging = False
        # On a charger: the level when plugged in, or since it last rose
        # (the drain check). None off the charger.
        self._plugged_pct: int | None = None
        # The lowest threshold said since the phone was last charged.
        self._warned: int | None = None
        # The last evening (local date, ISO) the evening reminder went out.
        self._evening_done: str | None = None
        # A reminder was heard and the phone hasn't gone on a charger since.
        self._awaiting_charge = False
        # The reminder being said or waiting to be (withdrawn on a charger).
        self._pending: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        # Call requests waiting for the phone's answer, by request id.
        self._calls: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._calls_enabled = False
        self._call_seq = 0

    @property
    def name(self) -> str:
        return "phone"

    @property
    def tools(self) -> list[ToolDefinition]:
        battery = ToolDefinition(
            name="get_phone_battery",
            description=_TOOL_DESCRIPTIONS[_bucket(self._language)],
            parameters={"type": "object", "properties": {}},
        )
        if not self._calls_enabled:
            return [battery]
        return [
            battery,
            ToolDefinition(
                name="call_phone_contact",
                description=_CALL_DESCRIPTIONS[_bucket(self._language)],
                parameters={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "The contact's name."}
                    },
                    "required": ["name"],
                },
            ),
        ]

    def _now(self) -> datetime:
        return datetime.now(tz=self._tz)

    async def handle(self, tool_name: str, args: dict[str, Any]) -> ToolResult:
        if self._logger is None:
            raise RuntimeError("PhoneSkill: handle() called before setup()")
        if tool_name == "call_phone_contact":
            return await self._call(args)
        if tool_name != "get_phone_battery":
            await self._logger.awarning("phone.unknown_tool", tool=tool_name)
            return ToolResult(output=json.dumps({"error": f"unknown tool {tool_name}"}))
        if self._last is None or self._last[0] < 0:
            await self._logger.ainfo("phone.battery_query", known=False)
            return ToolResult(
                output=json.dumps(
                    {
                        "known": False,
                        "why": "the phone hasn't reported its battery yet",
                        "note": "Tell the user in one short sentence that you can't tell "
                        "right now. Never ask them to look at the screen or check it "
                        "themselves: they can't see it.",
                    }
                )
            )
        pct, plugged, at = self._last
        age_s = int(time.monotonic() - at)
        await self._logger.ainfo("phone.battery_query", known=True, pct=pct, age_s=age_s)
        out: dict[str, Any] = {"known": True, "percent": pct, "charging": self._charging}
        if plugged in SOURCES and not self._charging:
            out["plugged_in_but_not_charging"] = True
        if age_s > STALE_S:
            out["minutes_since_report"] = age_s // 60
        return ToolResult(output=json.dumps(out))

    async def _call(self, args: dict[str, Any]) -> ToolResult:
        """Ask the phone's app to call a contact by name; see the module docstring."""
        assert self._ctx is not None and self._logger is not None
        name = str(args.get("name") or "").strip()[:80]
        if not name:
            return ToolResult(output=json.dumps({"error": "no name given"}))
        self._call_seq += 1
        cid = str(self._call_seq)
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._calls[cid] = fut
        start = time.monotonic()
        try:
            await self._ctx.emit_server_event(CALL_EVENT, {"id": cid, "name": name})
            result = await asyncio.wait_for(fut, CALL_TIMEOUT_S)
        except TimeoutError:
            await self._logger.ainfo("phone.call", id=cid, status="no_phone")
            # The model is told no call: a phone that answers late must not dial.
            await self._ctx.emit_server_event(CALL_CANCEL_EVENT, {"id": cid})
            return ToolResult(
                output=json.dumps(
                    {
                        "ok": False,
                        "why": "the phone isn't the device connected right now, so "
                        "no phone call can be made from here",
                    }
                )
            )
        finally:
            self._calls.pop(cid, None)
        status = result.get("status")
        raw = result.get("candidates")
        candidates = [str(c)[:80] for c in raw][:MAX_CANDIDATES] if isinstance(raw, list) else []
        await self._logger.ainfo(
            "phone.call",
            id=cid,
            status=status,
            candidates=len(candidates),
            ms=int((time.monotonic() - start) * 1000),
        )
        if status == "dialing":
            out: dict[str, Any] = {
                "calling": str(result.get("name") or name)[:80],
                "note": "Tell the user in one short sentence that you are calling "
                "them now. The call starts as soon as you finish speaking.",
            }
        elif status == "confirm" and result.get("name"):
            out = {
                "confirm": str(result.get("name"))[:80],
                "note": "One contact is close to what you heard, but not exactly it. "
                "Ask the user in one short question whether to call that contact, "
                "by its name. If they say yes, call call_phone_contact again with "
                "exactly that name. Never call anyone else in its place.",
            }
        elif status == "ambiguous" and candidates:
            out = {
                "ambiguous": True,
                "candidates": candidates,
                "note": "Several contacts match. Ask the user which one, by name.",
            }
        elif status == "not_found":
            out = {
                "found": False,
                "note": "No contact on the phone has a name close to that. Tell the "
                "user in one short sentence, then ask them, as a question ending in "
                "a question mark, to say the person's name once more. Never ask how "
                "the contact is written or saved, never offer to read the contact "
                "list: the user can't see the phone.",
            }
        else:
            out = {"ok": False, "why": f"the phone could not place the call ({status})"}
        return ToolResult(output=json.dumps(out))

    async def _on_call_result(self, data: dict[str, Any]) -> None:
        """`phone.call_result` from the phone's app: wakes the waiting tool call."""
        fut = self._calls.get(str(data.get("id")))
        if fut is not None and not fut.done():
            fut.set_result(data)

    async def _on_status(self, data: dict[str, Any]) -> None:
        """`phone.status` from the phone's app (see the module docstring).

        Decides everything before the first await: the server hands HTTP
        events over one at a time, and this keeps a decision whole anyway.
        """
        assert self._logger is not None
        pct, plugged = data.get("pct"), data.get("plugged")
        if (
            not isinstance(pct, int)
            or isinstance(pct, bool)
            or not -1 <= pct <= 100
            or plugged not in KNOWN_PLUGGED
        ):
            await self._logger.awarning("phone.status_bad", data=data)
            return
        assert isinstance(plugged, str)
        battery = data.get("battery")
        last_pct = self._last[0] if self._last is not None else -1
        self._last = (pct, plugged, time.monotonic())
        warned_before, evening_before = self._warned, self._evening_done
        say: str | None = None

        if plugged == "unknown" or pct < 0:
            charging = self._charging  # nothing to go on: keep what we had
        elif plugged == "none":
            self._plugged_pct = None
            charging = False
        else:
            if self._plugged_pct is None or pct > last_pct:
                self._plugged_pct = pct  # plugged in, or rising: the charger works
            draining = pct < DRAIN_BELOW and pct <= self._plugged_pct - DRAIN_POINTS
            charging = battery in ("charging", "full", None) and not draining
        was_charging, self._charging = self._charging, charging

        if charging and not was_charging:
            self._withdraw_pending()
            if self._awaiting_charge:
                say = "charging"
            self._awaiting_charge = False
        if not charging and was_charging and pct >= 0:
            # Off the charger: the thresholds above this level apply again
            # (a cable flapping at 18 % re-arms nothing below 20).
            above = [t for t in self._remind_at if t > pct]
            self._warned = min(above) if above else None
        if pct >= self._rearm_at:
            self._warned = None
        now = self._now()
        quiet = self._quiet is not None and _within(now.time(), self._quiet)
        if not charging and pct >= 0 and plugged != "unknown" and not quiet and say is None:
            crossed = [t for t in self._remind_at if pct <= t]
            warn = min(crossed) if crossed else None
            if warn is not None and (self._warned is None or warn < self._warned):
                self._warned = warn
                say = "draining" if plugged in SOURCES else "remind"
            elif (
                pct < self._evening_below
                and now.time() >= self._evening_at
                and self._evening_done != now.date().isoformat()
            ):
                self._evening_done = now.date().isoformat()
                say = "evening"

        await self._logger.ainfo(
            "phone.status",
            pct=pct,
            plugged=plugged,
            battery=battery,
            charging=charging,
            hotspot=data.get("hotspot"),
            failures=data.get("failures"),
            version=data.get("version"),
            assistant=data.get("assistant"),
            reason=data.get("reason"),
            warned=self._warned,
            quiet=quiet,
            say=say,
        )
        if data.get("hotspot") == "off" or data.get("reason") == "enable_failed":
            await self._logger.awarning(
                "phone.hotspot_off",
                reason=data.get("reason"),
                failures=data.get("failures"),
                pct=pct,
            )
        if self._ctx is not None and self._warned != warned_before:
            warned = "" if self._warned is None else str(self._warned)
            await self._ctx.storage.set_setting(WARNED_KEY, warned)
        if self._ctx is not None and self._evening_done != evening_before:
            await self._ctx.storage.set_setting(EVENING_KEY, self._evening_done or "")

        lang = _bucket(self._language)
        urgent = _URGENT[lang] if pct <= min(self._remind_at, default=0) else ""
        if say == "remind":
            self._remind(_REMIND[lang].format(pct=pct, urgent=urgent))
        elif say == "draining":
            self._remind(_REMIND_DRAINING[lang].format(pct=pct, urgent=urgent))
        elif say == "evening":
            self._remind(_EVENING[lang].format(pct=pct))
        elif say == "charging":
            self._spawn(
                self._say(_CHARGING[lang], "phone.charging", CHARGING_EXPIRY, remind=False),
                "phone.charging",
            )

    def _remind(self, prompt: str) -> None:
        self._withdraw_pending()
        self._pending = self._spawn(
            self._say(prompt, "phone.battery_low", REMIND_EXPIRY, remind=True), "phone.remind"
        )

    def _withdraw_pending(self) -> None:
        """Cancel a reminder still waiting to be said (it resolves DROPPED);
        one already being said finishes."""
        if self._pending is not None and not self._pending.done():
            self._pending.cancel()
        self._pending = None

    async def _say(self, prompt: str, key: str, expires: timedelta, *, remind: bool) -> None:
        """One proactive turn, waited on so a reminder counts as heard only
        once DELIVERED (then a charger gets the confirmation)."""
        assert self._ctx is not None and self._logger is not None
        try:
            outcome = await self._ctx.inject_turn_and_wait(
                prompt, dedup_key=key, priority=InjectPriority.NORMAL, expires_after=expires
            )
        except asyncio.CancelledError:
            await self._logger.ainfo("phone.said", key=key, outcome="withdrawn")
            raise
        if remind and outcome is InjectOutcome.DELIVERED and not self._charging:
            self._awaiting_charge = True
        await self._logger.ainfo("phone.said", key=key, outcome=outcome.name.lower())

    def _spawn(self, coro: Any, name: str) -> asyncio.Task[None]:
        # Its own task: this handler runs inside the server's event
        # dispatch, which must not wait on a turn.
        task: asyncio.Task[None] = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def setup(self, ctx: SkillContext) -> None:
        self._logger = ctx.logger
        self._ctx = ctx
        self._language = ctx.language or "en"
        cfg = ctx.config
        self._remind_at = _thresholds(cfg.get("remind_at"))
        rearm = cfg.get("rearm_at")
        if isinstance(rearm, int) and 0 < rearm <= 100:
            self._rearm_at = rearm
        self._evening_at = _clock(cfg.get("evening_at"), EVENING_AT_DEFAULT)
        below = cfg.get("evening_below")
        if isinstance(below, int) and 0 <= below <= 100:
            self._evening_below = below
        self._quiet = _span(cfg.get("quiet_hours", QUIET_HOURS_DEFAULT), QUIET_HOURS_DEFAULT)
        self._calls_enabled = cfg.get("calls") is True
        tz = cfg.get("timezone")
        try:
            self._tz = ZoneInfo(tz if isinstance(tz, str) and tz else TIMEZONE_DEFAULT)
        except (KeyError, ValueError):
            self._tz = ZoneInfo(TIMEZONE_DEFAULT)
        stored = await ctx.storage.get_setting(WARNED_KEY)
        self._warned = int(stored) if stored and stored.isdigit() else None
        self._evening_done = await ctx.storage.get_setting(EVENING_KEY) or None
        ctx.subscribe_client_event(EVENT, self._on_status)
        ctx.subscribe_client_event(CALL_RESULT_EVENT, self._on_call_result)
        await ctx.logger.ainfo(
            "phone.setup",
            remind_at=list(self._remind_at),
            rearm_at=self._rearm_at,
            evening_at=self._evening_at.isoformat("minutes"),
            evening_below=self._evening_below,
            quiet_hours=None
            if self._quiet is None
            else [t.isoformat("minutes") for t in self._quiet],
            warned=self._warned,
            calls=self._calls_enabled,
        )

    async def reconfigure(self, ctx: SkillContext) -> None:
        self._language = ctx.language or self._language

    async def teardown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        for fut in self._calls.values():
            fut.cancel()
