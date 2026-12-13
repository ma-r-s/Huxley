"""WhatsApp skill: messages both ways, and voice notes played aloud.

It talks to a local service that holds the WhatsApp account (client.py;
docs/skills/whatsapp.md has the contract and the user's side of all this).

- **Out**: `send_message`, `read_messages`, `play_voice_message` and the
  contact tools.
- **In**: a message from a saved contact is announced in one short line (who
  wrote, shall I read it) once someone can hear it; what came while nobody
  was listening is in that same line. What he heard is written down, so a
  restart never says it again, and what he did not hear is said after it.
- **The service down, unlinked or logged out** never disables the skill: the
  event loop keeps trying, and a tool answers with a line he can be told.

Config (persona.yaml `skills.whatsapp:`), all optional:

    whatsapp:
      url: http://127.0.0.1:8775
      timezone: America/Bogota       # when his messages came
      default_country_code: "+57"    # for numbers he gives without one
      debounce_seconds: 2.5          # a sender's burst is gathered this long
      backfill_hours: 168            # how far back unheard messages are said
      backfill_max: 50
      calls: false                   # not available yet
      incoming_calls: false          # not available yet

The token is the secret `token`; contacts are the persona's `contacts.json`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar
from zoneinfo import ZoneInfo

from huxley_messaging.contacts import (
    complete_number,
    contact_key,
    fold_name,
    lang_bucket,
    load_contacts,
    message_day,
    message_when,
    real_number,
    save_contacts,
    spoken_name,
    spoken_number,
)
from huxley_messaging.inbox import InboxBuffer
from huxley_sdk import (
    AudioStream,
    BackgroundTaskHandle,
    InjectOutcome,
    InjectPriority,
    SkillContext,
    SkillLogger,
    ToolDefinition,
    ToolResult,
)
from huxley_skill_whatsapp.client import Message, ServiceError, WhatsAppClient
from huxley_skill_whatsapp.texts import TOOLS, Sender, came_prompt, describe, say, text
from huxley_skill_whatsapp.voice import DecodeError, NotePlayer, decode

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Coroutine, Iterable
    from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8775"
_WEEK_HOURS = 168
_PAGE = 50
_MAX_CHARS = 4096
# Read aloud whole up to here: one message must not be minutes of reading.
_READ_CHARS = 1500

# A skill enabled in the same persona is imported before any is built
# (huxley.loader), so this says whether Telegram's tools are offered too.
_TELEGRAM = "huxley_skill_telegram"

_CONFIG_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["token"],
    "properties": {
        "token": {
            "type": "string",
            "format": "secret",
            "title": "Service token",
            "x-huxley:help": "The bearer token the local WhatsApp service was given.",
        },
        "url": {"type": "string", "default": DEFAULT_URL, "title": "Service address"},
        "timezone": {"type": "string", "default": "UTC", "title": "Time zone"},
        "default_country_code": {
            "type": "string",
            "pattern": r"^\+\d{1,4}$",
            "title": "Country code for numbers given without one",
        },
        "debounce_seconds": {"type": "number", "default": 2.5, "title": "Burst window"},
        "backfill_hours": {
            "type": "integer",
            "minimum": 0,
            "maximum": _WEEK_HOURS,
            "default": _WEEK_HOURS,
            "title": "How far back unheard messages are said",
        },
        "backfill_max": {"type": "integer", "minimum": 0, "default": 50, "title": "At most"},
        "calls": {"type": "boolean", "default": False, "title": "WhatsApp calls (not yet)"},
        "incoming_calls": {
            "type": "boolean",
            "default": False,
            "title": "Contacts' calls on this device (not yet)",
        },
    },
}


@dataclass(frozen=True, slots=True)
class _Draft:
    contact: str
    text: str
    at: float  # monotonic, when he was asked
    wait: float  # no answer before this many seconds can be his


# What he answered to "¿Lo mando?", as words without accents. A send can't be
# taken back, so it needs a yes and nothing else: a list of refusals always
# has gaps ("sí, cancélelo"), a list of what a yes is made of only asks again.
_YES = frozenset(
    """si sip claro dale dele listo bueno ok okey okay vale hagale hagalo hazlo correcto perfecto
    exacto aja uju eso asi bien acuerdo una seguro obvio mandalo mandala mandale mandaselo mandelo
    mandela mandele mandeselo manda mande envialo enviala enviale enviaselo envielo enviela
    enviele envieselo envia envie yes yeah sure send oui envoie accord""".split()  # noqa: SIM905
)
_WITH_A_YES = frozenset(
    """a al mi mis el la los las lo le se ya pues que por favor porfa gracias senor senora mija
    mijo mijito mijita hija hijo huxley esta es de ese este mensaje whatsapp it please him her
    them the message s il te vous plait""".split()  # noqa: SIM905
)
# These few say nothing alone: "eso", "bien", "una" need another yes word.
_WEAK = frozenset({"eso", "asi", "bien", "acuerdo", "una"})
_YES_PHRASES = ("de una", "de acuerdo", "esta bien", "eso es", "asi es", "d accord")
_NO = frozenset({"no", "nunca", "tampoco", "cancela", "cancelalo", "cancelelo", "non", "never"})


def _verdict(answer: str, contact: str = "") -> str | None:
    """None for a plain yes; otherwise why it isn't one."""
    said = " ".join(fold_name(answer.replace("'", " ")).split())
    # "Cómo no" is a yes, and "mándelo no más" too.
    said = (
        f" {said} ".replace(" como no ", " si ").replace(" no mas ", " ").replace(" nomas ", " ")
    )
    words = said.split()
    if _NO & set(words):
        return "said_no"
    rest = set(words) - _YES - _WITH_A_YES - set(fold_name(contact).split())
    strong = (_YES - _WEAK) & set(words) or any(f" {p} " in said for p in _YES_PHRASES)
    return None if strong and not rest and "?" not in answer else "unclear"


# Said around a name without being part of it, and what he calls them.
_AROUND_A_NAME = frozenset(
    [
        "a",
        "al",
        "para",
        "por",
        "favor",
        "mi",
        "mis",
        "el",
        "la",
        "los",
        "don",
        "dona",
        "senor",
        "senora",
        "to",
        "my",
        "mr",
        "mrs",
        "ma",
        "mon",
    ]
)
_KIN = frozenset(
    """hija hijo hijita hijito nieta nieto tia tio prima primo hermana hermano sobrina sobrino
    esposa esposo mama papa cunada cunado suegra suegro comadre compadre amiga amigo vecina
    vecino ahijada ahijado madrina padrino""".split()  # noqa: SIM905
)


def _masked(phone: str) -> str:
    return f"...{phone[-4:]}"


class WhatsAppSkill:
    config_schema: ClassVar[dict[str, Any] | None] = _CONFIG_SCHEMA
    # The storage key `announced`: {"v": 1, "since": iso, "ids": {id: iso}}.
    data_schema_version: ClassVar[int] = 1

    # Waits between tries at the event stream; the last one repeats.
    _BACKOFF_S: ClassVar[tuple[float, ...]] = (1, 2, 5, 10, 30, 60)
    # A stream that held this long was working: the next try is soon again.
    _STEADY_S: ClassVar[float] = 30.0
    # On the first start there is no record of what he heard: only this much
    # of the past is new, not a week of an account's history.
    _FIRST_RUN_HOURS: ClassVar[int] = 6
    # A yes needs the question said and a press: sooner isn't his (a long
    # question takes longer to say). Later than _DRAFT_S, "sí" is about
    # something else.
    _ANSWER_S: ClassVar[float] = 3.0
    _SAID_PER_S: ClassVar[float] = 15.0  # characters
    _DRAFT_S: ClassVar[float] = 180.0
    # Two messages asked for in one breath: the second waits its turn.
    _BREATH_S: ClassVar[float] = 6.0
    # A chatty relative doesn't stop his music at every message.
    _NEWS_EVERY_S: ClassVar[float] = 300.0
    # An announcement the framework gave up on is said again after this.
    _AGAIN_S: ClassVar[float] = 600.0

    def __init__(
        self, *, client_factory: Callable[[str], WhatsAppClient] = WhatsAppClient
    ) -> None:
        self._client_factory = client_factory
        # Two skills can't offer one tool name. A persona runs Telegram or
        # WhatsApp, with the same names; one that runs both gets these with
        # a prefix.
        self._prefix = "whatsapp_" if _TELEGRAM in sys.modules else ""
        self._ctx: SkillContext | None = None
        self._logger: SkillLogger | None = None
        self._client: WhatsAppClient | None = None
        self._language = "en"
        self._tz = ZoneInfo("UTC")
        self._country_code: str | None = None
        self._data_dir: Path | None = None
        self._contacts: dict[str, str] = {}  # lowercase name -> E.164 phone
        self._backfill_hours = _WEEK_HOURS
        self._backfill_max = 50

        # up | down | not_connected | unlinked | unauthorized | unconfigured
        self._state = "starting"
        self._events_task: BackgroundTaskHandle | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._closing = False

        self._inbox: InboxBuffer[str, Message] | None = None
        self._since = datetime.now(UTC)  # nothing older was ever new
        self._announced: dict[str, datetime] = {}  # id -> when it was sent
        self._gathering: set[str] = set()  # ids in a burst that isn't over
        self._waiting: dict[str, Message] = {}  # he hasn't been told yet
        self._draft: _Draft | None = None  # read back to him, not sent
        self._settled = asyncio.Event()  # no draft waits for his answer
        self._sent: _Draft | None = None  # the last one that went out
        self._news: asyncio.Task[InjectOutcome] | None = None  # waiting to be said
        self._last_in: dict[str, float] = {}  # phone -> when they last wrote
        self._news_held = False  # an `_announce` waits for a quiet moment
        self._news_at: float | None = None  # when he was last told
        self._announcing = 0  # announcements whose fate isn't known
        self._catch_up_lock = asyncio.Lock()

    @property
    def name(self) -> str:
        return "whatsapp"

    @property
    def tools(self) -> list[ToolDefinition]:
        words = TOOLS[lang_bucket(self._language)]
        contacts = ", ".join(sorted(self._contacts)) or words["contacts_empty"]
        hint = (
            words["country_code_hint"].format(cc=self._country_code) if self._country_code else ""
        )

        def tool(name: str, required: list[str], params: dict[str, str]) -> ToolDefinition:
            description = words[name].format(contacts=contacts)
            return ToolDefinition(
                name=self._prefix + name,
                description=description + (hint if name == "add_contact" else ""),
                parameters={
                    "type": "object",
                    "properties": {
                        param: {"type": "string", "description": words[key]}
                        for param, key in params.items()
                    },
                    "required": required,
                },
            )

        return [
            tool("send_message", ["name", "text"], {"name": "send_name", "text": "send_text"}),
            tool(
                "confirm_send",
                ["name", "answer"],
                {"name": "confirm_name", "answer": "confirm_answer"},
            ),
            tool("read_messages", [], {"name": "read_name"}),
            tool("play_voice_message", [], {"name": "play_name"}),
            tool("add_contact", ["name", "phone"], {"name": "add_name", "phone": "add_phone"}),
            tool("remove_contact", ["name"], {"name": "remove_name"}),
            tool("list_contacts", [], {}),
        ]

    # --- lifecycle ---

    async def setup(self, ctx: SkillContext) -> None:
        self._ctx = ctx
        self._logger = ctx.logger
        self._language = ctx.language or "en"
        self._data_dir = ctx.persona_data_dir
        self._contacts = load_contacts(ctx.persona_data_dir)
        debounce = await self._read_config(ctx.config)
        await self._load_announced()
        self._inbox = InboxBuffer(debounce_seconds=debounce, on_flush=self._flush)
        url = ctx.config.get("url")
        self._client = self._client_factory(url if isinstance(url, str) and url else DEFAULT_URL)
        self._client.token = await ctx.secrets.get("token")
        await ctx.logger.ainfo(
            "whatsapp.setup_complete",
            contacts=len(self._contacts),
            token=self._client.token is not None,
            backfill_hours=self._backfill_hours,
            already_announced=len(self._announced),
            tool_prefix=self._prefix,
        )
        self._events_task = ctx.background_task("whatsapp-events", self._run_events)

    async def _read_config(self, cfg: dict[str, Any]) -> float:
        """Reads the block into fields; returns the burst window. A bad value
        is logged and its default used: never a reason not to start."""
        assert self._logger is not None
        bad: list[str] = []

        def number(key: str, default: float, low: float, high: float) -> float:
            value: object = cfg.get(key, default)
            if isinstance(value, bool) or not isinstance(value, int | float):
                bad.append(key)
                return default
            if not low <= value <= high:
                bad.append(key)
            return min(max(value, low), high)

        debounce = number("debounce_seconds", 2.5, 0.01, 60)
        self._backfill_hours = int(number("backfill_hours", _WEEK_HOURS, 0, _WEEK_HOURS))
        self._backfill_max = int(number("backfill_max", 50, 0, 500))
        for key in ("calls", "incoming_calls"):
            if cfg.get(key):
                await self._logger.awarning("whatsapp.calls_not_available", key=key)
        code = cfg.get("default_country_code")
        if isinstance(code, str) and re.fullmatch(r"\+\d{1,4}", code):
            self._country_code = code
        elif code is not None:
            bad.append("default_country_code")
        tz_name = cfg.get("timezone")
        if tz_name is not None:
            try:
                self._tz = ZoneInfo(str(tz_name))
            except (ValueError, OSError, KeyError):  # not found is a KeyError
                bad.append("timezone")
        if bad:
            await self._logger.awarning("whatsapp.config_invalid", keys=bad)
        return debounce

    async def reconfigure(self, ctx: SkillContext) -> None:
        self._language = ctx.language or self._language
        await ctx.logger.ainfo("whatsapp.reconfigure", language=self._language)

    async def teardown(self) -> None:
        """What wasn't heard is left unmarked: the next start says it."""
        self._closing = True
        if self._events_task is not None:
            self._events_task.cancel()
        if self._inbox is not None:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(2):
                    await self._inbox.flush_all()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._client is not None:
            await self._client.close()
        if self._logger is not None:
            await self._logger.ainfo("whatsapp.teardown_complete", unheard=len(self._waiting))

    def _spawn(self, coro: Coroutine[Any, Any, None], name: str) -> asyncio.Task[None]:
        """A tracked task; a crash in it is logged, not lost."""

        async def run() -> None:
            try:
                await coro
            except Exception:
                assert self._logger is not None
                await self._logger.aexception("whatsapp.task_failed", task=name)

        task = asyncio.create_task(run(), name=f"whatsapp-{name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _now(self) -> datetime:
        return datetime.now(UTC)

    def _who(self, phone: str) -> str | None:
        """The contact with this number, if he saved it."""
        return next((name for name, p in self._contacts.items() if p == phone), None)

    # --- the event stream ---

    async def _run_events(self) -> None:
        """Keeps the service's event stream open, for ever."""
        assert self._logger is not None
        tries = 0
        while True:
            started = time.monotonic()
            try:
                await self._listen()
                why = "closed"
            except ServiceError as exc:
                why = exc.kind
            except Exception:
                await self._logger.aexception("whatsapp.events_failed")
                why = "error"
            if time.monotonic() - started >= self._STEADY_S:
                tries = 0
            wait = self._BACKOFF_S[min(tries, len(self._BACKOFF_S) - 1)]
            tries += 1
            if why in ("unconfigured", "unauthorized"):
                await self._set_state(why)
            else:
                await self._set_state("down", why=why)
            await self._logger.adebug("whatsapp.events_retry", why=why, tries=tries, wait_s=wait)
            await asyncio.sleep(wait)

    async def _listen(self) -> None:
        assert self._client is not None
        assert self._ctx is not None
        # Read again each time, so a token put in place later is picked up.
        self._client.token = await self._ctx.secrets.get("token")
        # The stream first, then what came before it: a message in between
        # is in both, and said once.
        async with self._client.events() as events:
            health = await self._client.health()
            if not health.paired:
                await self._set_state("unlinked")
            elif not health.connected:
                await self._set_state("not_connected")
            else:
                await self._set_state("up", service=health.version)
            # Also while it isn't connected: what it has is worth saying.
            self._spawn(self._catch_up(), "catch-up")
            async for event in events:
                await self._on_event(event)

    async def _set_state(self, state: str, **fields: Any) -> None:
        assert self._logger is not None
        if state == self._state:
            return
        was, self._state = self._state, state
        log = self._logger.ainfo if state == "up" else self._logger.awarning
        await log("whatsapp.state", state=state, was=was, **fields)

    async def _on_event(self, event: dict[str, Any]) -> None:
        """One event. A bad one is logged; the stream goes on."""
        assert self._logger is not None
        kind = event.get("type")
        try:
            match kind:
                case "message":
                    message = Message.parse(event.get("message"))
                    if message is None:
                        await self._logger.awarning("whatsapp.event_unreadable", type=kind)
                    else:
                        await self._on_message(message)
                case "connection":
                    if event.get("connected"):
                        await self._set_state("up")
                        self._spawn(self._catch_up(), "catch-up")
                    else:
                        await self._set_state("not_connected")
                case "logged_out":
                    await self._set_state("unlinked", why="logged_out")
                case "call.incoming" | "call.state":
                    # His phone rings by itself; nothing to do here.
                    await self._logger.ainfo(
                        "whatsapp.call_event", type=kind, state=event.get("state"), ignored="off"
                    )
                case _:
                    await self._logger.ainfo("whatsapp.event_unknown", type=str(kind)[:40])
        except Exception:
            await self._logger.aexception("whatsapp.event_failed", type=str(kind)[:40])

    # --- incoming messages ---

    def _unheard(self, message: Message) -> str | None:
        """None if it should be said; otherwise why not."""
        if message.from_me:
            return "from_me"
        if self._who(message.phone) is None:
            return "unknown_sender"
        if message.id in self._announced:
            return "announced"
        if message.id in self._gathering or message.id in self._waiting:
            return "pending"
        if message.sent_at < self._horizon():
            return "old"
        return None

    def _horizon(self) -> datetime:
        return max(self._since, self._now() - timedelta(hours=_WEEK_HOURS))

    async def _on_message(self, message: Message) -> None:
        assert self._logger is not None
        assert self._inbox is not None
        skip = self._unheard(message)
        who = self._who(message.phone)
        await self._logger.ainfo(
            "whatsapp.message_in",
            message_id=message.id,
            phone=_masked(message.phone),
            contact=who,
            kind=message.kind,
            chars=len(message.text),
            seconds=message.seconds,
            ignored=skip,
        )
        if skip is not None or who is None:
            return
        self._last_in[message.phone] = time.monotonic()
        self._gathering.add(message.id)
        self._inbox.add(message.phone, spoken_name(who), message)

    async def _flush(self, phone: str, display: str, messages: list[Message]) -> None:
        """A sender went quiet: their burst joins what he is to be told."""
        self._gathering.difference_update(m.id for m in messages)
        self._waiting.update({m.id: m for m in messages})
        if not self._closing:
            self._spawn(self._announce(), "announce")

    async def _withdraw_news(self) -> None:
        """Takes back an announcement still waiting to be said. What it was
        about stays in `_waiting`."""
        news = self._news
        if news is not None and not news.done():
            news.cancel()
            await asyncio.wait({news}, timeout=1.0)

    async def _quiet_moment(self) -> None:
        """Until no message waits for his yes, and he wasn't told just now."""
        while True:
            if (draft := self._open_draft()) is not None:
                left = draft.at + self._DRAFT_S - time.monotonic()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._settled.wait(), max(left, 0.01))
            elif (
                self._news_at is not None
                and (left := self._news_at + self._NEWS_EVERY_S - time.monotonic()) > 0
            ):
                await asyncio.sleep(left)
            else:
                return

    async def _heard(self, messages: list[Message]) -> None:
        """He asked and was read these: they are no news any more."""
        fresh = [m for m in messages if self._unheard(m) in (None, "pending")]
        if not fresh:
            return
        for m in fresh:
            self._waiting.pop(m.id, None)
        await self._mark_announced(fresh)
        await self._withdraw_news()  # it may name them; `_announce` says the rest

    async def _announce(self) -> None:
        """Tells him who wrote, in one line for everything he hasn't been
        told about, once someone can hear it, however long that takes.

        A device that connects only while he talks to it hears this after
        the answer to his own question, possibly hours later. So there is
        one announcement, not one per burst: a newer one takes the waiting
        one's place (same dedup key) and covers its messages too, and no
        message leaves `_waiting` until he has heard of it.
        """
        assert self._logger is not None
        assert self._ctx is not None
        if self._news_held:
            return  # one waits already, and will tell of these too
        self._news_held = True
        try:
            await self._quiet_moment()
        finally:
            self._news_held = False
        batch = sorted(
            (
                m
                for m in self._waiting.values()
                if self._who(m.phone) and m.id not in self._announced
            ),
            key=lambda m: m.sent_at,
        )
        if not batch:
            return
        senders: dict[str, Sender] = {}
        for m in batch:
            key = self._who(m.phone) or ""
            sender = senders.setdefault(key, Sender(spoken_name(key), key, []))
            when = message_day(m.sent_at.timestamp(), self._tz, lang_bucket(self._language))
            sender.messages.append((m, when))
        fields = {"contacts": list(senders), "messages": len(batch)}
        self._announcing += 1  # no await since the quiet moment: nothing got in between
        news = asyncio.ensure_future(
            self._ctx.inject_turn_and_wait(
                came_prompt(list(senders.values()), self._language, self._prefix),
                dedup_key="whatsapp.messages",
                priority=InjectPriority.NORMAL,
                expires_after=None,
            )
        )
        self._news = news
        try:
            await self._logger.ainfo("whatsapp.announcing", **fields)
            await asyncio.wait({news})
        except asyncio.CancelledError:  # the skill is going away
            news.cancel()
            raise
        finally:
            self._announcing -= 1
        if news.cancelled():  # `_withdraw_news`
            await self._logger.ainfo("whatsapp.news_withdrawn", **fields)
            if self._waiting and not self._announcing and not self._closing:
                self._spawn(self._announce(), "announce")
            return
        outcome = news.result()
        heard = outcome is InjectOutcome.DELIVERED
        if heard:
            self._news_at = time.monotonic()
            for m in batch:
                self._waiting.pop(m.id, None)
            await self._mark_announced(batch)
        await self._logger.ainfo(
            "whatsapp.announced", outcome=outcome.value, left=len(self._waiting), **fields
        )
        if not heard and not self._announcing and not self._closing:
            # Not replaced by a newer one: the framework gave up on it.
            await asyncio.sleep(self._AGAIN_S)
        if self._waiting and not self._announcing and not self._closing:
            self._spawn(self._announce(), "announce")

    async def _catch_up(self) -> None:
        """What came while this wasn't listening (the server or the service
        was down), or was announced to nobody before a restart."""
        assert self._logger is not None
        if not self._backfill_hours or not self._backfill_max or not self._contacts:
            await self._logger.ainfo("whatsapp.catch_up_skipped", contacts=len(self._contacts))
            return
        async with self._catch_up_lock:
            for wait in (*self._BACKOFF_S[:4], None):
                try:
                    recent = await self._recent(None, hours=self._backfill_hours)
                    break
                except ServiceError as exc:
                    await self._logger.awarning(
                        "whatsapp.catch_up_failed", why=exc.kind, again=wait is not None
                    )
                    if wait is None:
                        return
                    await asyncio.sleep(wait)
            since = self._now() - timedelta(hours=self._backfill_hours)
            fresh = [
                m
                for m in reversed(recent)
                if not m.read and m.sent_at >= since and self._unheard(m) is None
            ][-self._backfill_max :]
            self._waiting.update({m.id: m for m in fresh})
        per_contact = Counter(self._who(m.phone) or "" for m in fresh)
        await self._logger.ainfo(
            "whatsapp.catch_up", seen=len(recent), fresh=len(fresh), per_contact=dict(per_contact)
        )
        if fresh:
            await self._announce()

    # --- what he has heard, across restarts ---

    async def _load_announced(self) -> None:
        assert self._ctx is not None
        assert self._logger is not None
        raw = await self._ctx.storage.get_setting("announced")
        if raw is not None:
            try:
                saved = json.loads(raw)
                self._since = datetime.fromisoformat(saved["since"])
                self._announced = {
                    str(k): datetime.fromisoformat(v) for k, v in saved["ids"].items()
                }
                return
            except (ValueError, KeyError, TypeError, AttributeError):
                await self._logger.awarning("whatsapp.announced_unreadable")
        self._since = self._now() - timedelta(hours=self._FIRST_RUN_HOURS)
        await self._save_announced()

    async def _mark_announced(self, messages: Iterable[Message]) -> None:
        self._announced.update({m.id: m.sent_at for m in messages})
        # A day past the oldest the service is ever asked for.
        oldest = self._now() - timedelta(hours=_WEEK_HOURS + 24)
        self._announced = {k: at for k, at in self._announced.items() if at >= oldest}
        await self._save_announced()

    async def _save_announced(self) -> None:
        assert self._ctx is not None
        ids = {k: at.isoformat() for k, at in self._announced.items()}
        await self._ctx.storage.set_setting(
            "announced", json.dumps({"v": 1, "since": self._since.isoformat(), "ids": ids})
        )

    # --- tools ---

    async def handle(self, tool_name: str, args: dict[str, Any]) -> ToolResult:
        assert self._logger is not None

        def arg(key: str) -> str:
            value = args.get(key)
            return value.strip() if isinstance(value, str) else ""

        name = arg("name")
        tool = tool_name.removeprefix("whatsapp_")
        if tool in ("send_message", "confirm_send", "add_contact", "remove_contact") and not name:
            return _error(f"{tool_name} requires a non-empty `name` argument")
        match tool:
            case "send_message":
                return await self._send_message(name.lower(), arg("text"))
            case "confirm_send":
                return await self._confirm_send(name.lower(), arg("answer"))
            case "read_messages":
                return await self._read_messages(name)
            case "play_voice_message":
                return await self._play_voice_message(name)
            case "add_contact":
                return await self._add_contact(name.lower(), arg("phone"))
            case "remove_contact":
                return await self._remove_contact(name.lower())
            case "list_contacts":
                await self._logger.ainfo("whatsapp.list_contacts", contacts=len(self._contacts))
                return _result({"ok": True, "contacts": sorted(self._contacts)})
        await self._logger.awarning("whatsapp.unknown_tool", tool=tool_name)
        return _error(f"Unknown tool: {tool_name}")

    def _say(self, key: str, *, reason: str | None = None, **fmt: object) -> ToolResult:
        """An answer that is one line, said word for word."""
        return _result(
            {
                "ok": False,
                "reason": reason or key,
                "then": say(key, self._language, **fmt),
            }
        )

    async def _missing_contact(self, asked: str, tool: str) -> ToolResult:
        assert self._logger is not None
        await self._logger.ainfo(
            "whatsapp.contact_not_found", tool=tool, asked=asked[:60], contacts=len(self._contacts)
        )
        known = ", ".join(sorted(self._contacts)) or text("contacts_none", self._language)
        return _error(text("contact_missing", self._language, name=asked, known=known))

    async def _problem(
        self, exc: ServiceError, *, tool: str, otherwise: str, unsure: str = "down", **fmt: object
    ) -> ToolResult:
        """What he is told when the service couldn't: which of its troubles it
        is, or `otherwise` for one that is only about this request."""
        assert self._logger is not None
        kind = exc.kind
        if kind == "not_connected" and not await self._linked():
            kind = "unlinked"
        line = {
            "down": "down",
            "timeout": unsure,
            "not_connected": "not_connected",
            "unlinked": "unlinked",
            "unauthorized": "unconfigured",
            "unconfigured": "unconfigured",
            "not_on_whatsapp": "not_on_whatsapp",
        }.get(kind, otherwise)
        if line == "not_on_whatsapp" and "name" not in fmt:
            line = otherwise
        await self._logger.awarning(
            "whatsapp.tool_failed", tool=tool, why=kind, detail=exc.detail, said=line
        )
        return self._say(line, reason=kind, **fmt)

    async def _linked(self) -> bool:
        assert self._client is not None
        try:
            return (await self._client.health()).paired
        except ServiceError:
            return True  # not known to be unlinked

    async def _trouble(self) -> ServiceError | None:
        """Why the service has nothing new, if something is wrong with it."""
        assert self._client is not None
        try:
            health = await self._client.health()
        except ServiceError as exc:
            return exc
        return None if health.paired and health.connected else ServiceError("not_connected")

    def _recipient(self, asked: str) -> str | None:
        """Who a message is for. Stricter than for reading: "la esposa de
        Mario" is not Mario."""
        words = fold_name(asked).split()
        # "mi hija Marta" is Marta; "la hija de Marta" isn't.
        around = _AROUND_A_NAME if {"de", "del"} & set(words) else _AROUND_A_NAME | _KIN
        named = [w for w in words if w not in around]
        key = contact_key(asked, self._contacts)
        if key is None and named:
            key = contact_key(" ".join(named), self._contacts)
        if key is None:
            return None
        return None if set(words) - set(fold_name(key).split()) - around else key

    def _names(self, asked: str, key: str) -> bool:
        """Whether `asked` can be `key`: also a part two contacts share, once
        he was asked about one of them."""
        words = set(fold_name(asked).split()) - _AROUND_A_NAME
        return self._recipient(asked) == key or (
            bool(words) and words <= set(fold_name(key).split())
        )

    def _set_draft(self, draft: _Draft | None) -> None:
        self._draft = draft
        if draft is None:
            self._settled.set()
        else:
            self._settled.clear()

    def _open_draft(self) -> _Draft | None:
        """The message waiting for his yes, if it still is."""
        draft = self._draft
        if draft is not None and time.monotonic() - draft.at > self._DRAFT_S:
            self._set_draft(None)
            return None
        return draft

    def _already_sent(self, key: str, body: str | None = None) -> bool:
        last = self._sent
        return (
            last is not None
            and last.contact == key
            and (body is None or last.text == body)
            and time.monotonic() - last.at < self._DRAFT_S
        )

    async def _send_message(self, asked: str, body: str) -> ToolResult:
        """Reads the message back and asks. Never sends: the instructions
        alone let one of three go out unasked (2026-12-13), and a message to
        his family can't be taken back."""
        assert self._logger is not None
        if not body:
            return _error(text("empty_message", self._language))
        key = self._recipient(asked)
        if key is None:
            return await self._missing_contact(asked, "send_message")
        if len(body) > _MAX_CHARS:
            await self._logger.ainfo("whatsapp.send_too_long", contact=key, chars=len(body))
            return _error(text("too_long", self._language, chars=len(body)))
        if self._already_sent(key, body) and not self._wrote_since(key):
            # His next press cut off "ya se lo mandé", so he asks again.
            await self._logger.ainfo("whatsapp.send_held", why="already_sent", contact=key)
            return self._say("sent_already", reason="already_sent", name=spoken_name(key))
        first = self._open_draft()
        if (
            first is not None
            and first.contact != key  # the same one is a correction
            and time.monotonic() - first.at < self._BREATH_S
        ):
            await self._logger.ainfo("whatsapp.send_held", why="one_at_a_time", contact=key)
            return _error(
                text(
                    "one_at_a_time",
                    self._language,
                    first=spoken_name(first.contact),
                    second=spoken_name(key),
                    p=self._prefix,
                )
            )
        return await self._ask_to_send(key, body)

    def _wrote_since(self, key: str) -> bool:
        """The contact answered after the last send: "sí" again is new."""
        last = self._sent
        wrote = self._last_in.get(self._contacts.get(key, ""))
        return last is not None and wrote is not None and wrote > last.at

    async def _ask_to_send(self, key: str, body: str, *, again: bool = False) -> ToolResult:
        assert self._logger is not None
        shown = body if body[-1] in ".!?…" else f"{body}."
        line = "send_ask_again" if again else "send_ask"
        ask = say(line, self._language, name=spoken_name(key), text=shown)
        # "Ya se lo mandé" is about the last question he was asked, or false.
        self._sent = None
        wait = max(self._ANSWER_S, len(shown) / self._SAID_PER_S) if self._ANSWER_S else 0.0
        self._set_draft(_Draft(contact=key, text=body, at=time.monotonic(), wait=wait))
        # Its "¿te leo el mensaje?" right after "¿Lo mando?" would leave one
        # "sí" for two questions. Said once this is settled.
        await self._withdraw_news()
        await self._logger.ainfo("whatsapp.send_asked", contact=key, chars=len(body))
        return _result(
            {
                "ok": False,
                "sent": False,
                "then": ask,
                "on_yes": f"{self._prefix}confirm_send",
                "name": key,
            }
        )

    async def _confirm_send(self, asked: str, answer: str) -> ToolResult:
        """Sends the message he was read, on his plain yes."""
        assert self._client is not None
        assert self._logger is not None
        draft = self._open_draft()
        if draft is None:
            key = self._recipient(asked)
            done = key is not None and self._already_sent(key)
            why = "already_sent" if done else "nothing_ready"
            await self._logger.ainfo("whatsapp.send_held", why=why)
            if done and key is not None:
                return self._say("sent_already", reason=why, name=spoken_name(key))
            return self._say("send_nothing", reason=why)
        key, body = draft.contact, draft.text
        age = time.monotonic() - draft.at
        if not self._names(asked, key):
            held = "other_contact"
        elif age < draft.wait:
            held = "not_answered"  # the model asked and answered by itself
        else:
            held = _verdict(answer, key) or ""
        if held:
            await self._logger.ainfo("whatsapp.send_held", why=held, age_s=round(age, 1))
            if held == "said_no":
                self._set_draft(None)
                return self._say("send_dropped", reason=held)
            return await self._ask_to_send(key, body, again=held == "unclear")
        if key not in self._contacts:  # removed meanwhile
            self._set_draft(None)
            return await self._missing_contact(key, "confirm_send")
        self._set_draft(None)  # before the wait: a second yes sends nothing
        try:
            sent_at = await self._client.send(self._contacts[key], body)
        except ServiceError as exc:
            if exc.kind in ("failed", "timeout"):
                # "¿Lo intento otra vez?": his yes is for this same message.
                # Anything else ends there, and holds no news back.
                self._set_draft(replace(draft, at=time.monotonic()))
                # His yes let the news out while this was being sent.
                await self._withdraw_news()
            return await self._problem(
                exc,
                tool="confirm_send",
                otherwise="send_failed",
                unsure="send_unsure",
                name=spoken_name(key),
            )
        self._sent = replace(draft, at=time.monotonic())
        await self._logger.ainfo("whatsapp.sent", contact=key, chars=len(body))
        return _result({"ok": True, "contact": key, "chars": len(body), "sent_at": sent_at})

    async def _recent(self, phone: str | None, *, hours: int = _WEEK_HOURS) -> list[Message]:
        """What his contacts sent (one, or all of them), newest first."""
        assert self._client is not None
        found, full = await self._client.messages(hours=hours, limit=_PAGE, phone=phone)
        if phone is None and full:
            # Strangers, groups and his own messages may have filled the
            # page: ask for each contact, so none of theirs is missed.
            found = []
            for number in sorted(set(self._contacts.values())):
                found += (await self._client.messages(hours=hours, limit=_PAGE, phone=number))[0]
        theirs = [m for m in found if not m.from_me and self._who(m.phone) is not None]
        return sorted(theirs, key=lambda m: m.sent_at, reverse=True)

    async def _asked_for(self, asked: str) -> tuple[str | None, str]:
        """The contact a read is about (None: all), and how to call them."""
        if not asked:
            return None, text("read_everyone", self._language)
        key = contact_key(asked.lower(), self._contacts)
        return key, spoken_name(key) if key is not None else asked

    async def _read_messages(self, asked: str) -> ToolResult:
        """His latest messages, read or not: six at most, three from one
        person unless he asked for that person."""
        assert self._logger is not None
        key, who = await self._asked_for(asked)
        if asked and key is None:
            return await self._missing_contact(asked, "read_messages")
        try:
            found = await self._recent(self._contacts[key] if key else None)
        except ServiceError as exc:
            return await self._problem(exc, tool="read_messages", otherwise="down")
        if not found and (trouble := await self._trouble()) is not None:
            # "No messages" would be a guess.
            return await self._problem(trouble, tool="read_messages", otherwise="down")
        shown: list[Message] = []
        for m in found:
            if key is None and sum(s.phone == m.phone for s in shown) >= 3:
                continue
            shown.append(m)
            if len(shown) == 6:
                break
        await self._logger.ainfo(
            "whatsapp.read_messages", asked=asked[:60], found=len(found), shown=len(shown)
        )
        await self._heard(shown)
        if not shown:
            return _result(
                {"ok": True, "messages": [], "then": say("read_none", self._language, who=who)}
            )
        messages = [
            {
                "from": spoken_name(self._who(m.phone) or ""),
                "when": self._when(m),
                "text": describe(m, self._language, quote=False, limit=_READ_CHARS),
            }
            for m in shown
        ]
        note = next((self._who(m.phone) for m in shown if m.kind == "voice"), None)
        if note is None:
            then = text("read_then", self._language)
        else:
            then = text(
                "read_then_voice",
                self._language,
                name=spoken_name(note),
                key=note,
                p=self._prefix,
            )
        return _result({"ok": True, "messages": messages, "then": then})

    def _when(self, message: Message) -> str:
        return message_when(
            message.sent_at.timestamp(),
            self._now().timestamp(),
            self._tz,
            lang_bucket(self._language),
        )

    async def _play_voice_message(self, asked: str) -> ToolResult:
        """The latest voice note. Fetched and decoded here, before the model
        speaks, so a note that can't be played is an answer."""
        assert self._client is not None
        assert self._logger is not None
        key, who = await self._asked_for(asked)
        if asked and key is None:
            return await self._missing_contact(asked, "play_voice_message")
        try:
            found = await self._recent(self._contacts[key] if key else None)
        except ServiceError as exc:
            return await self._problem(exc, tool="play_voice_message", otherwise="down")
        note = next((m for m in found if m.kind == "voice"), None)
        if note is None:
            if (trouble := await self._trouble()) is not None:
                return await self._problem(trouble, tool="play_voice_message", otherwise="down")
            await self._logger.ainfo("whatsapp.voice_none", asked=asked[:60])
            return self._say("voice_none", who=who)
        sender = self._who(note.phone) or ""
        display = spoken_name(sender)
        try:
            player = NotePlayer(await decode(await self._client.voice_note(note.id)))
        except ServiceError as exc:
            return await self._problem(
                exc,
                tool="play_voice_message",
                otherwise="voice_failed",
                unsure="voice_failed",
                name=display,
            )
        except DecodeError as exc:
            await self._logger.awarning(
                "whatsapp.voice_undecodable", message_id=note.id, error=str(exc)
            )
            return self._say("voice_failed", name=display)
        await self._heard([note])
        when = self._when(note)
        await self._logger.ainfo(
            "whatsapp.voice_ready",
            message_id=note.id,
            contact=sender,
            seconds=round(player.seconds, 1),
        )
        return ToolResult(
            output=json.dumps(
                {"ok": True, "from": display, "when": when, "seconds": round(player.seconds)},
                ensure_ascii=False,
            ),
            side_effect=AudioStream(
                factory=partial(self._note_stream, player, note.id),
                on_complete_prompt=say("voice_over", self._language, name=display, when=when),
                completion_silence_ms=500,
                label=display,
                loudness_key=f"whatsapp:{sender}",
                # A reminder in the middle of it: the note goes on after it.
                patience=timedelta(minutes=10),
            ),
        )

    async def _note_stream(self, player: NotePlayer, message_id: str) -> AsyncIterator[bytes]:
        assert self._logger is not None
        await self._logger.ainfo(
            "whatsapp.voice_started", message_id=message_id, at_s=round(player.position_s, 1)
        )
        try:
            async for chunk in player.stream():
                yield chunk
        finally:
            await self._logger.ainfo(
                "whatsapp.voice_stopped",
                message_id=message_id,
                at_s=round(player.position_s, 1),
                of_s=round(player.seconds, 1),
            )

    # --- contacts ---

    def _edit_contacts(self, edit: Callable[[dict[str, str]], object]) -> None:
        """Applies `edit` to the file as it is now, not as it was at startup:
        another skill of the persona may have written it since."""
        assert self._data_dir is not None
        contacts = load_contacts(self._data_dir) or dict(self._contacts)
        edit(contacts)
        save_contacts(self._data_dir, contacts)
        self._contacts = contacts

    async def _add_contact(self, name: str, phone_raw: str) -> ToolResult:
        assert self._logger is not None
        phone = complete_number(phone_raw, self._country_code)
        digits = spoken_number(phone, self._country_code, lang_bucket(self._language))
        fmt = {"name": spoken_name(name), "digits": digits, "p": self._prefix}
        if not real_number(phone):
            heard = sum(c.isdecimal() for c in phone_raw)
            await self._logger.ainfo("whatsapp.contact_unclear", name=name, digits=heard)
            key = "phone_unclear" if heard else "phone_unheard"
            return _result({"ok": False, "then": text(key, self._language, **fmt)})
        action = "updated" if name in self._contacts else "added"
        self._edit_contacts(lambda contacts: contacts.update({name: phone}))
        await self._logger.ainfo(
            "whatsapp.contact_saved", name=name, phone=_masked(phone), action=action
        )
        return _result(
            {
                "ok": True,
                "action": action,
                "name": name,
                "phone": phone,
                # The read-back is the saved digits, never the model's retelling.
                "then": text("contact_saved", self._language, **fmt),
            }
        )

    async def _remove_contact(self, name: str) -> ToolResult:
        assert self._logger is not None
        if name not in self._contacts:
            await self._logger.ainfo("whatsapp.contact_not_found", tool="remove_contact")
            return _error(text("contact_not_found_remove", self._language, name=name))
        self._edit_contacts(lambda contacts: contacts.pop(name, None))
        await self._logger.ainfo("whatsapp.contact_removed", name=name)
        return _result({"ok": True, "name": name})


def _result(payload: dict[str, Any]) -> ToolResult:
    return ToolResult(output=json.dumps(payload, ensure_ascii=False))


def _error(message: str) -> ToolResult:
    """What the model is told to pass on, in the persona's language."""
    return _result({"ok": False, "error": message})
