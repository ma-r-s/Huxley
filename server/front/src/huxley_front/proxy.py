"""One call: a person's app <-> the front <-> that person's Huxley.

The front forwards only what a person needs to talk (the `ALLOWED`
types); everything else is dropped and logged once per type. It holds
the allowance: the next press after the cap is refused with a reason
the app shows. It re-reads the person every few seconds: a revoked
person's open call ends within that.

While the person's Huxley is starting (after a reboot, a deploy, a
timezone change) the app gets `{"type": "front", "state": "waking"}`
every 2 s; its hello watchdog waits on them.

Close codes the front sends: 4401 signed out or revoked (the app stops
retrying), 4402 out of allowance (stops), 4500 their Huxley didn't come
up (retries). Anything the person's Huxley closes with is passed on.

The allowance is checked at every press and every few seconds during a
call: replies nobody pressed for (a reminder firing) count too. Each call
is rate-limited (`Bucket`), and its inbox is capped in bytes, so one
phone can neither flood its Huxley's log nor the front's memory.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import sqlite3
from typing import TYPE_CHECKING, Any

import aiohttp
import structlog
import yaml
from aiohttp import WSMsgType, web
from yarl import URL

from huxley_front import skills
from huxley_front.people import settings_path, their_personas
from huxley_front.person_file import PersonFileError, PersonSettings, load_settings
from huxley_front.state import STATE, origin_ok, origin_seen

if TYPE_CHECKING:
    from huxley_front.db import Allowance, Person
    from huxley_front.state import FrontState

logger = structlog.get_logger()

CONNECT_SECRET_HEADER = "X-Huxley-Connect-Secret"

ALLOWED = frozenset(
    {
        "audio",
        "ptt_start",
        "ptt_stop",
        "wake_word",
        "reset",
        "ping",
        "client_event",
        "list_sessions",
        "get_session",
        "delete_session",
    }
)
# A press that would start the model talking: refused past the allowance.
GATED = frozenset({"ptt_start", "wake_word"})
# The app's own telemetry (clients/pwa), `system.volume`: a watch's
# Crown level, so "louder" steps from it (it only records the level), and
# `location`: the watch's answer to `location.wanted` (T1.71, rides).
# Other skill events (`system.battery` makes the model speak) and the
# hardware contract (`device.hello`) are not the app's to send.
CLIENT_EVENT_RE = re.compile(
    r"^(front\.[a-z_.]{1,40}|mic_[a-z_]{1,40}|playback_[a-z_]{1,40}|device|system\.volume|location"
    r"|foreground_reconnect|ptt_press|ptt_released_during_mic_open"
    r"|ptt_hangup_no_silence_timer|silence_timer_cancelled|call_mic_recovered"
    r"|native_play_failed)$"
)
MAX_TEXT = 128 * 1024
MAX_CLIENT_EVENT = 4096
MAX_INBOX_BYTES = 2 * 1024 * 1024
HANDSHAKE_S = 10.0
# PCM16, 24 kHz, mono (docs/protocol.md "Transport").
PCM_BYTES_PER_SECOND = 24_000 * 2
LANG_RE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
WAKING_EVERY_S = 2.0


class Bucket:
    """A token bucket: `rate` per second, up to `burst` at once."""

    def __init__(self, rate: float, burst: float) -> None:
        self.rate = rate
        self.burst = burst
        self.tokens = burst
        self.at = 0.0

    def take(self, now: float, cost: float = 1.0) -> bool:
        if self.at:
            self.tokens = min(self.burst, self.tokens + (now - self.at) * self.rate)
        self.at = now
        if self.tokens < cost:
            return False
        self.tokens -= cost
        return True


def call_buckets() -> dict[str, Bucket]:
    """Per call. Audio in seconds of speech: up to twice real time.
    `reset` opens a new model session (org-wide rate limits)."""
    return {
        "audio": Bucket(2.0, 10.0),
        "client_event": Bucket(2.0, 30.0),
        "reset": Bucket(0.2, 2.0),
        "other": Bucket(20.0, 60.0),
    }


QUOTA_MESSAGES = {
    "daily": "That's today's time with Huxley. It resets at midnight.",
    "total": "You've used all the time on this invite. Ask {owner} if you'd like more.",
    "all": "Huxley reached its spending limit for this month. {owner} can raise it.",
}
ACCESS_MESSAGES = {
    "no_cookie": "Huxley is invite-only. Open the personal link you were sent.",
    "unknown": "Huxley is invite-only. Open the personal link you were sent.",
    "expired": "Your sign-in has expired. Open your personal link again.",
    "revoked": "Your access to Huxley has ended.",
    "ended": "This invite has ended. Thanks for trying Huxley!",
}


async def send_front(
    ws: web.WebSocketResponse,
    state: str,
    message: str | None = None,
    allowance: Allowance | None = None,
) -> bool:
    payload: dict[str, Any] = {"type": "front", "state": state}
    if message is not None:
        payload["message"] = message
    if allowance is not None:
        payload["allowance"] = allowance.as_json()
    try:
        await ws.send_str(json.dumps(payload))
    except (ConnectionError, RuntimeError):
        return False
    return True


def _client_code(code: int | None) -> int:
    """A close code the app can be sent for one its Huxley closed with."""
    if code is None or code in (1005, 1006, 1015):
        return 1012  # service restart: the app reconnects
    return code


class Call:
    def __init__(
        self,
        front: FrontState,
        ws: web.WebSocketResponse,
        person: Person,
        session: str,
        persona: str,
        lang: str | None,
        *,
        manage_skills: bool = False,
    ) -> None:
        self.front = front
        self.ws = ws
        self.person = person
        self.session = session
        self.persona = persona
        self.lang = lang
        self.allowed = ALLOWED | skills.ALLOWED if manage_skills else ALLOWED
        self.up: aiohttp.ClientWebSocketResponse | None = None
        self.inbox: asyncio.Queue[str | None] = asyncio.Queue()
        self.inbox_bytes = 0
        self.buckets = call_buckets()
        self.client_gone = asyncio.Event()
        self.first_frame = asyncio.Event()
        self.close_code: int | None = None
        self.ended_by = ""
        self.up_code: int | None = None
        self.frames_in = 0
        self.frames_out = 0
        self.dropped: dict[str, int] = {}
        self.audio_pending = 0.0
        self.audio_seconds = 0.0
        self.waited_ms = 0
        # T1.72: payloads of their Huxley's pings sent on to the app, waiting
        # for the app's pong. Their Huxley counts a turn as heard when its
        # ping is answered, so only the app's own pong may answer it.
        self.pings: list[bytes] = []

    # -- helpers ----------------------------------------------------------

    def _log(self) -> Any:
        return logger.bind(person=self.person.id, persona=self.persona)

    def drop(self, kind: str) -> None:
        first = kind not in self.dropped
        self.dropped[kind] = self.dropped.get(kind, 0) + 1
        if first:
            self._log().info("front.rx.dropped", type=kind)

    def over_reason(self) -> str | None:
        db = self.front.db
        allowance = db.allowance(self.person)
        if allowance.total_usd >= allowance.total_limit_usd:
            return "total"
        # Before the day's: at home both are one number, and it isn't back at midnight.
        if db.month_usd() >= self.front.cfg.monthly_all_usd:
            return "all"
        if allowance.today_usd >= allowance.daily_usd:
            return "daily"
        return None

    async def end_over_quota(self, reason: str) -> None:
        allowance = self.front.db.allowance(self.person)
        self._log().info(
            "front.cap.refused",
            reason=reason,
            today_usd=round(allowance.today_usd, 4),
            total_usd=round(allowance.total_usd, 4),
            month_all_usd=round(self.front.db.month_usd(), 4),
        )
        message = QUOTA_MESSAGES[reason].format(owner=self.front.cfg.owner_name)
        await send_front(self.ws, "over_quota", message, allowance)
        self.close_code = 4402
        self.ended_by = "front"

    def flush_audio(self) -> None:
        """Speech forwarded so far into the day's spend (transcription is
        billed on what the model hears, a press or an open session)."""
        seconds = self.audio_pending
        self.audio_pending = 0.0
        if seconds > 0:
            self.audio_seconds += seconds
            self.front.db.add_audio(self.person, seconds, self.front.cfg.transcribe_usd_per_min)

    # -- the call ---------------------------------------------------------

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        opened = loop.time()
        self._log().info("front.ws.open", lang=self.lang)
        self.front.call_started(self.person.id)
        reader = asyncio.create_task(self.read_client())
        tasks: list[asyncio.Task[None]] = []
        waker: asyncio.Task[None] | None = None
        try:
            reason = self.over_reason()
            if reason is not None:
                await self.end_over_quota(reason)
                return
            self.up = await self.connect_upstream()
            if self.up is None:
                if not self.client_gone.is_set():
                    await send_front(
                        self.ws, "error", "Your Huxley didn't start. Trying again shortly."
                    )
                    self.close_code = 4500
                    self.ended_by = "front"
                else:
                    self.ended_by = "client"
                return
            await send_front(self.ws, "allowance", allowance=self.front.db.allowance(self.person))
            waker = asyncio.create_task(self.keep_waking())
            tasks = [
                asyncio.create_task(self.client_to_up(), name="client_to_up"),
                asyncio.create_task(self.up_to_client(), name="up_to_client"),
                asyncio.create_task(self.watch(), name="watch"),
            ]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                exc = task.exception()
                if exc is not None:
                    self.ended_by = self.ended_by or "front_error"
                    self._log().error(
                        "front.ws.task_failed",
                        task=task.get_name(),
                        error=f"{type(exc).__name__}: {exc}"[:200],
                    )
        finally:
            try:
                for task in [*tasks, reader, *([waker] if waker else [])]:
                    task.cancel()
                await asyncio.gather(
                    *tasks, reader, *([waker] if waker else []), return_exceptions=True
                )
                try:
                    self.flush_audio()
                except Exception as exc:  # the sockets below must still close
                    self._log().error("front.ws.flush_failed", error=repr(exc)[:200])
                if self.up is not None and not self.up.closed:
                    await self.up.close()
                code = self.close_code
                if code is None:
                    code = _client_code(self.up_code) if self.ended_by == "upstream" else 1000
                if not self.ws.closed:
                    with contextlib.suppress(ConnectionError, RuntimeError):
                        await self.ws.close(code=code)
                self._log().info(
                    "front.ws.closed",
                    by=self.ended_by or "client",
                    code=code,
                    upstream_code=self.up_code,
                    seconds=round(loop.time() - opened, 1),
                    waited_ms=self.waited_ms,
                    frames_in=self.frames_in,
                    frames_out=self.frames_out,
                    audio_s=round(self.audio_seconds, 1),
                    dropped=self.dropped or None,
                )
            finally:
                # Always, or a person stays "in a call" for good and the
                # owner's renames of them wait forever (flush_audio writes).
                if self.front.call_ended(self.person.id):
                    self._log().info("front.name.restart_after_call")

    async def read_client(self) -> None:
        """Reads the app from the start, waking included, so its pongs
        and its close are seen; queues what it sends."""
        try:
            async for msg in self.ws:
                if msg.type == WSMsgType.TEXT:
                    size = len(msg.data)
                    if self.inbox_bytes + size > MAX_INBOX_BYTES:
                        self.drop("inbox_full")
                        continue
                    self.inbox_bytes += size
                    self.inbox.put_nowait(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    self.drop("binary")
                elif msg.type == WSMsgType.PING:
                    await self.ws.pong(msg.data)
                elif msg.type == WSMsgType.PONG:
                    await self.pass_pong(msg.data)
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            self.client_gone.set()
            self.inbox.put_nowait(None)

    async def pass_pong(self, payload: bytes) -> None:
        """The app answered a ping: their Huxley's (passed on), or the
        front's own heartbeat (no payload), which stays here."""
        if payload not in self.pings:
            return
        self.pings.remove(payload)
        if self.up is not None and not self.up.closed:
            with contextlib.suppress(ConnectionError, RuntimeError):
                await self.up.pong(payload)

    async def connect_upstream(self) -> aiohttp.ClientWebSocketResponse | None:
        person = self.person
        query = {"persona": self.persona}
        if self.lang:
            query["lang"] = self.lang
        url = URL.build(scheme="ws", host="127.0.0.1", port=person.port, path="/", query=query)
        headers = {CONNECT_SECRET_HEADER: person.connect_secret}
        loop = asyncio.get_running_loop()
        start = loop.time()
        deadline = start + self.front.cfg.wake_timeout_seconds
        last_waking = -WAKING_EVERY_S
        nudged = False
        attempts = 0
        session = self.front.http()
        restart = self.front.restarts.get(person.id)
        while restart is not None and not restart.done() and not self.client_gone.is_set():
            if loop.time() >= deadline:
                break
            if loop.time() - last_waking >= WAKING_EVERY_S:
                if not await send_front(self.ws, "waking", "Waking up your Huxley..."):
                    return None
                last_waking = loop.time()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(restart), timeout=0.5)
        while not self.client_gone.is_set():
            try:
                up = await asyncio.wait_for(
                    session.ws_connect(
                        url,
                        headers=headers,
                        max_msg_size=8 * 1024 * 1024,
                        # T1.72: their Huxley's pings go to the app (up_to_client)
                        # and only the app's pong answers them.
                        autoping=False,
                        timeout=aiohttp.ClientWSTimeout(ws_close=5.0),
                    ),
                    timeout=HANDSHAKE_S,
                )
            except aiohttp.WSServerHandshakeError as exc:
                if exc.status in (401, 403):
                    self._log().error("front.ws.upstream_refused", status=exc.status)
                    return None
                error = f"handshake_{exc.status}"
            except (aiohttp.ClientError, OSError, TimeoutError) as exc:
                error = type(exc).__name__
            else:
                self.waited_ms = round((loop.time() - start) * 1000)
                if attempts:
                    self._log().info(
                        "front.ws.upstream_up", waited_ms=self.waited_ms, attempts=attempts
                    )
                return up
            attempts += 1
            now = loop.time()
            if attempts == 1:
                self._log().info("front.ws.waking", error=error, port=person.port)
            if now >= deadline:
                self._log().error(
                    "front.ws.wake_timeout", attempts=attempts, error=error, port=person.port
                )
                return None
            if now - last_waking >= WAKING_EVERY_S:
                if not await send_front(self.ws, "waking", "Waking up your Huxley..."):
                    return None
                last_waking = now
            if not nudged and now - start >= 3.0:
                nudged = True
                await self.front.units.astart(person.id)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.client_gone.wait(), timeout=0.5)
        return None

    async def keep_waking(self) -> None:
        """Connected, but their Huxley may still be loading the persona
        before its hello: the app's watchdog keeps hearing from us."""
        while not self.first_frame.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.first_frame.wait(), timeout=WAKING_EVERY_S)
                return
            if not await send_front(self.ws, "waking", "Waking up your Huxley..."):
                return

    async def client_to_up(self) -> None:
        while True:
            data = await self.inbox.get()
            if data is None:
                self.ended_by = self.ended_by or "client"
                return
            self.inbox_bytes -= len(data)
            try:
                if not await self.forward(data):
                    return
            except (ConnectionError, RuntimeError, aiohttp.ClientError) as exc:
                # Their Huxley went away mid-send; up_to_client says how.
                self._log().info("front.ws.forward_failed", error=type(exc).__name__)
                self.ended_by = self.ended_by or "upstream"
                return

    async def forward(self, data: str) -> bool:
        """False: the call ends (the front refused a press)."""
        if len(data) > MAX_TEXT:
            self.drop("oversize")
            return True
        try:
            obj = json.loads(data)
        except ValueError:
            self.drop("not_json")
            return True
        kind = obj.get("type") if isinstance(obj, dict) else None
        if not isinstance(kind, str) or kind not in self.allowed:
            self.drop(str(kind)[:40] if kind is not None else "no_type")
            return True
        if kind == "client_event":
            event = obj.get("event")
            if len(data) > MAX_CLIENT_EVENT:
                self.drop("client_event_oversize")
                return True
            if not isinstance(event, str) or not CLIENT_EVENT_RE.match(event):
                self.drop(f"client_event:{str(event)[:40]}")
                return True
        now = asyncio.get_running_loop().time()
        seconds = 0.0
        if kind == "audio":
            b64 = obj.get("data")
            seconds = len(b64) * 3 / 4 / PCM_BYTES_PER_SECOND if isinstance(b64, str) else 0.0
            allowed = self.buckets["audio"].take(now, seconds)
        else:
            allowed = self.buckets.get(kind, self.buckets["other"]).take(now)
        if not allowed:
            self.drop(f"rate:{kind}")
            return True
        if kind in GATED:
            reason = self.over_reason()
            if reason is not None:
                await self.end_over_quota(reason)
                return False
            self.front.db.touch_person(self.person.id)
        if kind == "audio":
            self.audio_pending += seconds
        elif kind == "ptt_stop":
            self.flush_audio()
        assert self.up is not None
        if kind in skills.WRITES:
            data = await self.with_settings(kind, obj, data)
            self.front.keep_skills(self.person, self.persona)
        await self.up.send_str(data)
        self.frames_in += 1
        return True

    async def with_settings(self, kind: str, obj: dict[str, Any], data: str) -> str:
        """Turning a skill on sends its usual settings along (skills.starting_config);
        a save keeps what the form doesn't show (skills.saved_config)."""
        name = obj.get("skill")
        sent = obj.get("config")
        if kind == "set_skill_config" and isinstance(name, str) and isinstance(sent, dict):
            try:
                config = await asyncio.to_thread(
                    skills.saved_config, self.front.cfg, self.person, self.persona, name, sent
                )
            except (OSError, ValueError, yaml.YAMLError) as exc:
                logger.warning(
                    "front.skills.no_settings",
                    person=self.person.id,
                    skill=name[:40],
                    error=f"{type(exc).__name__}: {exc}"[:200],
                )
                return data
            kept = sorted(set(config) - set(sent))
            if kept:
                logger.info(
                    "front.skills.save_kept", person=self.person.id, skill=name[:40], kept=kept
                )
            return json.dumps({"type": "set_skill_config", "skill": name, "config": config})
        if (
            kind != "set_skill_enabled"
            or obj.get("enabled") is not True
            or not isinstance(name, str)
        ):
            return data
        try:
            config = await asyncio.to_thread(
                skills.starting_config, self.front.cfg, self.person, self.persona, name
            )
        except (OSError, ValueError, yaml.YAMLError) as exc:
            logger.warning(
                "front.skills.no_settings",
                person=self.person.id,
                skill=name[:40],
                error=f"{type(exc).__name__}: {exc}"[:200],
            )
            return data
        if not config:
            return data
        return json.dumps({"type": "set_skill_config", "skill": name, "config": config})

    async def up_to_client(self) -> None:
        assert self.up is not None
        try:
            async for msg in self.up:
                self.first_frame.set()
                if msg.type == WSMsgType.TEXT:
                    await self.ws.send_str(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await self.ws.send_bytes(msg.data)
                elif msg.type == WSMsgType.PING:
                    # Kept until the app's pong; a few at most (websockets
                    # pings every 20 s and gives up after 20 s).
                    self.pings = [*self.pings[-7:], msg.data]
                    await self.ws.ping(msg.data)
                    continue
                elif msg.type == WSMsgType.PONG:
                    continue
                elif msg.type == WSMsgType.ERROR:
                    break
                self.frames_out += 1
        except (ConnectionError, RuntimeError):
            self.ended_by = self.ended_by or "client"
            return
        self.up_code = self.up.close_code
        self.ended_by = self.ended_by or "upstream"

    async def watch(self) -> None:
        """Every few seconds: still signed in? over the allowance (a reply
        nobody pressed for counts too)? allowance changed?"""
        db = self.front.db
        last = db.allowance(self.person)
        while True:
            await asyncio.sleep(self.front.cfg.watch_seconds)
            try:
                if await self.check():
                    return
            except sqlite3.Error as exc:
                # Locked for a moment (the CLI writing): next tick.
                self._log().warning("front.ws.watch_failed", error=str(exc)[:120])
                continue
            allowance = db.allowance(self.person)
            if allowance != last:
                last = allowance
                await send_front(self.ws, "allowance", allowance=allowance)

    async def check(self) -> bool:
        """True: the call ends (signed out, or over the allowance)."""
        db = self.front.db
        self.flush_audio()
        person, reason = db.session_person(self.session)
        if person is None or reason != "ok":
            self._log().info("front.ws.signed_out", reason=reason)
            state = "revoked" if reason in ("revoked", "ended") else "no_session"
            await send_front(self.ws, state, ACCESS_MESSAGES.get(reason))
            self.close_code = 4401
            self.ended_by = "front"
            return True
        self.person = person
        over = self.over_reason()
        if over is not None:
            await self.end_over_quota(over)
            return True
        return False


async def handle_ws(request: web.Request) -> web.StreamResponse:
    front = request.app[STATE]
    cfg = front.cfg
    if not origin_ok(request, cfg):
        logger.warning(
            "front.auth.refused",
            path="/ws",
            reason="origin",
            origin=origin_seen(request),
        )
        return web.Response(status=403, text="forbidden\n")
    # autoping off: the app's pongs are read (Call.read_client) so their
    # Huxley's pings are answered by the app, not by the front (T1.72).
    ws = web.WebSocketResponse(max_msg_size=MAX_TEXT, heartbeat=25.0, autoping=False)
    await ws.prepare(request)
    session = front.session_token(request)
    person, reason = front.db.session_person(session)
    if person is None or reason != "ok":
        logger.info(
            "front.auth.refused",
            path="/ws",
            reason=reason,
            person=person.id if person is not None else None,
        )
        state = "revoked" if reason in ("revoked", "ended") else "no_session"
        await send_front(ws, state, ACCESS_MESSAGES.get(reason))
        await ws.close(code=4401)
        return ws
    # Their persona, whatever the device asks for: one person, one Huxley,
    # one persona (the app changes it with POST /api/me/persona).
    try:
        settings = await asyncio.to_thread(load_settings, settings_path(cfg, person.id))
    except PersonFileError as exc:
        logger.warning("front.persona.unread", person=person.id, error=str(exc)[:200])
        settings = PersonSettings()
    _names, persona = their_personas(cfg, settings)
    asked = request.query.get("persona")
    if asked and asked != persona:
        logger.info(
            "front.persona.asked_other", person=person.id, asked=asked[:32], persona=persona
        )
    lang = request.query.get("lang")
    if lang is not None and not LANG_RE.match(lang):
        lang = None
    await Call(
        front, ws, person, session, persona, lang, manage_skills=settings.manage_skills
    ).run()
    return ws
