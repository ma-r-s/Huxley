"""Telegram voice-call transport -- encapsulates py-tgcalls.

See `docs/research/telegram-voice.md` for the full rationale.

- Outbound: ExternalMedia.AUDIO + dedicated real-time OS thread.
  Python writes 24 kHz mono PCM16 to a thread-safe deque via send_pcm().
  A dedicated OS thread runs at a strict 10 ms/frame cadence and calls
  send_frame() via asyncio.run_coroutine_threadsafe. ntgcalls handles any
  internal rate conversion. No ffmpeg, no FIFO, no upsampling in Python.
- Inbound: py-tgcalls' record() + @stream_frame handler delivers 48 kHz
  stereo PCM16. The transport downsamples to 24 kHz mono via decimation +
  channel averaging before enqueuing.

The transport is split from the skill so skill logic can be unit-tested
against a stub without real py-tgcalls.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import re
import struct
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class InboundMessage:
    """One inbound text message from a private chat.

    Carried into the skill's `on_message` callback. `sender_display` is
    the best-effort name from Telegram's user record (first name + last
    name, falling back to username, then phone). The skill resolves it
    against the contacts whitelist to swap in the configured persona-side
    name (e.g. "hija") when known.
    """

    user_id: int
    sender_display: str
    text: str
    # Unix epoch seconds; used by the proactive-inbox backfill to apply
    # the time window cap and to dedupe against a "last seen" cursor if
    # the skill ever stores one (not in v1).
    timestamp: int


logger = structlog.get_logger()

# Huxley internal audio format -- PCM16 mono at 24 kHz.
HUXLEY_SAMPLE_RATE_HZ = 24_000
HUXLEY_CHANNELS = 1
BYTES_PER_SAMPLE = 2

# Outbound format sent via ExternalMedia. Matches Huxley's internal rate
# so no Python-side resampling is needed. ntgcalls handles any conversion
# before the Opus encoder.
OUTBOUND_SAMPLE_RATE_HZ = 24_000
OUTBOUND_CHANNELS = 1

# ExternalMedia frame: 24kHz * 2 bytes/sample * 1 ch / 100 frames/s = 480 bytes
_SEND_FRAME_BYTES = OUTBOUND_SAMPLE_RATE_HZ * BYTES_PER_SAMPLE * OUTBOUND_CHANNELS // 100
_SEND_INTERVAL_S = 0.010  # 10 ms between frames

# Outbound backlog cap: ~200 ms of 24 kHz mono PCM16 before dropping.
_OUTBOUND_MAX_BYTES = OUTBOUND_SAMPLE_RATE_HZ * BYTES_PER_SAMPLE * OUTBOUND_CHANNELS // 5

# What ntgcalls delivers on the inbound path. Requesting 24k mono here
# returns zero-filled frames (internal resampler bug on p2p). We ask
# for 48k stereo and downsample in Python.
PEER_SAMPLE_RATE_HZ = 48_000
PEER_CHANNELS = 2

# Session-file bookkeeping. A persona whose data dir is
# `personas/abuelos/data/` gets its userbot session persisted at
# `personas/abuelos/data/huxley_userbot.session` so the first-run
# SMS-code auth only happens once per deploy. The name matches
# `spikes/test_telegram_call.py`'s session name so Mario can copy
# the already-authenticated spike session file across instead of
# re-running the SMS flow.
_SESSION_NAME = "huxley_userbot"

# T1.17 — pyrogram session-DB lock retry. Cold PWA reload + the
# server's own `client_evicted` flow can spawn two near-simultaneous
# WS connects. The previous Application's pyrogram client is still
# tearing down its session SQLite while the new one tries to open
# it, hitting `OperationalError: database is locked` on the very
# first `UPDATE` in `Storage.update()`. Pre-T1.16 this surfaced as
# a silent dead-PTT; post-T1.16 it shows as a "Server not ready"
# the user has to manually reload past. This retry closes the loop
# — the previous teardown completes within hundreds of ms, so a
# single retry-with-backoff clears it on the next attempt for the
# vast majority of cases. Each retry builds a fresh client pair
# (see `TelegramTransport.connect`); with pyrogram's 1 s SQLite
# busy timeout per attempt the whole budget is about 6.5 s (measured
# 2026-10-12 against the real libraries with the session held locked).
_DB_LOCK_BACKOFFS_S: tuple[float, ...] = (0.2, 0.5, 1.0)
_DB_LOCK_NEEDLE = "database is locked"


def _rms_pcm16(data: bytes) -> float:
    """RMS of a PCM16 buffer. For diagnostic heartbeats -- silence is
    ~0, voice speech is tens to hundreds. Tolerant of odd lengths."""
    if len(data) < 2:
        return 0.0
    n = len(data) // 2
    samples = struct.unpack(f"<{n}h", data[: n * 2])
    sq = sum(s * s for s in samples)
    return float((sq / n) ** 0.5)


def downsample_48k_stereo_to_24k_mono(pcm_in: bytes) -> bytes:
    """Convert PCM16 48 kHz stereo -> 24 kHz mono.

    Decimation by 2 (keep every other sample) combined with channel
    averaging (L+R)/2. Quality is adequate for voice -- we're going
    into Whisper / GPT-4o realtime on the Huxley side, both of which
    happily accept 16 kHz-grade speech. Not a general-purpose
    high-fidelity resampler.

    Input layout:  L0 R0  L1 R1  L2 R2  L3 R3 ...  (4 bytes/frame)
    Output layout: M0     M2     M4     M6     ...  (2 bytes/frame)
    where Mn = (Ln + Rn) / 2 with n stepping by 2.
    """
    n_in_frames = len(pcm_in) // 4  # 4 bytes per stereo frame
    n_out_frames = n_in_frames // 2  # decimate by 2
    if n_out_frames == 0:
        return b""
    out = bytearray(n_out_frames * 2)
    samples = struct.unpack(f"<{n_in_frames * 2}h", pcm_in[: n_in_frames * 4])
    for i in range(n_out_frames):
        src = i * 4  # index of L sample at position 2*i in frame-space
        left = samples[src]
        right = samples[src + 1]
        mono = (left + right) // 2
        struct.pack_into("<h", out, i * 2, mono)
    return bytes(out)


class TransportError(Exception):
    """Raised on any transport-level failure (auth, dial, send)."""


class CallRefusedError(TransportError):
    """The contact's Telegram privacy settings refuse calls from this
    account (USER_PRIVACY_RESTRICTED): messages may still go through."""


class TransportRateLimitedError(TransportError):
    """Telegram asked us to wait (FLOOD_WAIT) before repeating a request."""

    def __init__(self, message: str, wait_s: int) -> None:
        super().__init__(message)
        self.wait_s = wait_s


def _log_connection_changes(call_py: Any) -> None:
    """Log every call connection state, then let pytgcalls handle it.

    pytgcalls handles connection changes privately (a failed or timed-out
    audio link discards the call) and logs nothing: on 2026-10-14 a call to
    Juan Miguel was answered, carried silence both ways, ended at 15.5 s,
    and nothing said whether the audio link ever came up. pytgcalls looks
    the handler up on the instance at each change, so wrapping it works."""
    original = call_py._handle_connection_changed

    async def logged(chat_id: int, net_state: Any) -> None:
        await logger.ainfo(
            "telegram.transport.connection_state",
            chat_id=chat_id,
            state=str(getattr(net_state, "state", net_state)),
            kind=str(getattr(net_state, "kind", "")),
        )
        await original(chat_id, net_state)

    call_py._handle_connection_changed = logged


class TelegramTransport:
    """Owns one userbot client + one active p2p call.

    Single-call invariant: the transport handles one call at a time.
    Attempting `place_call` or `accept_call` while a call is active raises.
    """

    def __init__(
        self,
        *,
        api_id: int,
        api_hash: str,
        session_dir: Path,
        userbot_phone: str | None = None,
        on_incoming_ring: Callable[[int], Awaitable[None]] | None = None,
        on_ring_cancelled: Callable[[int], Awaitable[None]] | None = None,
        on_message: Callable[[InboundMessage], Awaitable[None]] | None = None,
    ) -> None:
        """Create a transport. `userbot_phone` is only consulted on the
        first-ever auth for this session file -- stored in sqlite after,
        skipped on every subsequent startup.

        `on_incoming_ring` fires when a RINGING_CALL update arrives.
        `on_ring_cancelled` fires when DISCARDED_CALL arrives for a call
        that was never answered (ring expired or peer cancelled).
        `on_message` fires for each incoming text message from a private
        chat (not group, not channel, not the userbot's own outbound).
        """
        self._api_id = api_id
        self._api_hash = api_hash
        self._session_dir = session_dir
        self._userbot_phone = userbot_phone
        self._on_incoming_ring_cb = on_incoming_ring
        self._on_ring_cancelled_cb = on_ring_cancelled
        self._on_message_cb = on_message

        # Built lazily in `connect()` so construction is cheap and the
        # transport can be instantiated in tests without triggering
        # pyrogram / ntgcalls imports.
        self._app: object | None = None  # pyrogram.Client
        self._call_py: object | None = None  # PyTgCalls

        # Active-call state.
        self._active_user_id: int | None = None
        # Event loop reference captured in _start_call_bridge(); needed by the
        # send thread to submit coroutines via run_coroutine_threadsafe.
        self._loop: asyncio.AbstractEventLoop | None = None

        # Outbound send thread -- dedicated OS thread at 10 ms cadence.
        # Drains _send_deque and calls send_frame via run_coroutine_threadsafe
        # so asyncio jitter never reaches ntgcalls.
        self._send_thread: threading.Thread | None = None
        self._send_stop = threading.Event()
        self._send_deque: collections.deque[bytes] = collections.deque()
        self._send_lock = threading.Lock()
        self._outbound_dropped_bytes = 0
        self._sent_count = 0  # cumulative; used for first_send_pcm guard
        self._mic_chunks_window = 0  # per-heartbeat window chunk count
        # Silence frames sent because the deque was empty at tick time.
        # A non-zero rate means audio is arriving too slowly / too bursty.
        self._silence_frames = 0

        # Heartbeat counters -- inbound peer-frame arrival and outbound
        # mic-frame push. Logged every 2s during a call so we can see
        # if the pipe went silent mid-conversation. RMS accumulators
        # track audio energy so we can tell "frames arriving but empty"
        # (codec bug) from "frames carrying real speech" (working).
        self._peer_frames_received = 0
        self._peer_bytes_received = 0
        self._peer_rms_sum = 0.0
        self._peer_rms_count = 0
        self._mic_rms_sum = 0.0
        self._mic_rms_count = 0
        self._heartbeat_task: asyncio.Task[None] | None = None

        # Incoming audio: downsampled peer PCM enqueued by the
        # stream_frame handler; speaker_source drains it.
        self._inbound_queue: asyncio.Queue[bytes] | None = None

        self._ended = asyncio.Event()
        self.self_name: str | None = None  # the account's first name, after connect

    async def connect(self) -> None:
        """Start pyrogram + PyTgCalls. Idempotent.

        T1.17: wraps the start in a small retry loop on
        `OperationalError: database is locked`. The previous
        Application's pyrogram client may still be tearing down its
        session SQLite when the new one starts; a few hundred ms of
        backoff is enough for the lock to clear in practice. Other
        OperationalError variants raise immediately so genuinely
        broken sessions still fail loudly.

        Each attempt builds a fresh client pair (`_build_clients`).
        PyTgCalls marks itself running before pyrogram opens the
        session, so a PyTgCalls whose start failed can never start
        again: reusing it turned every retry into
        `PyTgCallsAlreadyRunning` (2026-10-12 restart incident).
        """
        if self._call_py is not None:
            return
        app, call_py = await self._start_with_db_lock_retry(self._build_clients)
        self._app = app
        self._call_py = call_py
        await logger.ainfo("telegram.transport.connected")
        await self._load_contacts()
        await self._load_me()

    async def _load_me(self) -> None:
        """The account's own first name (his name on Telegram), so the
        skill can tell "el número de Rafael" means his own. Best effort."""
        if self._app is None:
            return
        try:
            me = await self._app.get_me()  # type: ignore[attr-defined]
        except Exception as exc:
            await logger.awarning("telegram.transport.me_failed", error=str(exc)[:200])
            return
        first = str(getattr(me, "first_name", "") or "").strip()
        last = str(getattr(me, "last_name", "") or "").strip()
        self.self_name = " ".join(x for x in (first, last) if x) or None
        await logger.ainfo("telegram.transport.me", name=self.self_name)

    async def _load_contacts(self) -> None:
        """Read the account's contact list once, so a number in it resolves
        from pyrogram's peer cache (every invoke stores the users it gets)
        instead of `contacts.ResolvePhone`. ResolvePhone fails for people
        who only let their contacts find them by number, and Telegram
        rate-limits it: a few restarts on 2026-10-14 got FLOOD_WAIT 2696 s.
        The list is his phone's address book once the Telegram app on his
        phone has synced it. Best effort: nothing here may stop a connect."""
        if self._app is None:
            return
        try:
            users = await self._app.get_contacts()  # type: ignore[attr-defined]
        except Exception as exc:
            await logger.awarning("telegram.transport.contacts_failed", error=str(exc)[:200])
            return
        await logger.ainfo(
            "telegram.transport.contacts_loaded",
            count=len(users),
            with_phone=sum(1 for u in users if getattr(u, "phone_number", None)),
        )

    def _build_clients(self) -> tuple[object, object]:
        """Construct one unstarted (pyrogram Client, PyTgCalls) pair with
        every update handler wired. Called once per connect attempt."""
        from pyrogram import Client  # type: ignore[attr-defined]
        from pytgcalls import PyTgCalls

        app = Client(
            _SESSION_NAME,
            api_id=self._api_id,
            api_hash=self._api_hash,
            workdir=str(self._session_dir),
            phone_number=self._userbot_phone,
        )
        call_py = PyTgCalls(app)
        self._wire_handlers(call_py, app)
        _log_connection_changes(call_py)
        return app, call_py

    async def _start_with_db_lock_retry(
        self, build: Callable[[], tuple[object, object]]
    ) -> tuple[object, object]:
        """Build a client pair with `build()` and start it, retrying with
        a NEW pair on database-locked. Returns the pair that started.

        Retries only when the underlying `sqlite3.OperationalError`
        carries the "database is locked" message. Any other
        OperationalError (or any non-OperationalError exception) is
        re-raised immediately so the caller's normal failure path
        runs unchanged. Every pair whose start raised is discarded
        (`_discard_failed_clients`) before the next attempt or the
        re-raise, so a failed attempt never keeps the session file open.

        Backoff schedule lives at module level (`_DB_LOCK_BACKOFFS_S`).
        Final exhaustion re-raises the last captured exception so the
        runtime's skill-failure path shows a real error instead of
        swallowing it.
        """
        from sqlite3 import OperationalError

        last_exc: OperationalError | None = None
        # `attempts = len(backoffs) + 1`: backoffs is the wait BEFORE
        # each retry, so 3 backoffs = 1 initial attempt + 3 retries.
        for attempt in range(len(_DB_LOCK_BACKOFFS_S) + 1):
            if attempt > 0:
                backoff_s = _DB_LOCK_BACKOFFS_S[attempt - 1]
                await logger.awarning(
                    "telegram.session_db_lock.retry",
                    attempt=attempt,
                    backoff_s=backoff_s,
                    last_error=str(last_exc),
                )
                await asyncio.sleep(backoff_s)
            app, call_py = build()
            try:
                await call_py.start()  # type: ignore[attr-defined]
            except Exception as exc:
                await self._discard_failed_clients(app, call_py, attempt=attempt)
                if not isinstance(exc, OperationalError) or _DB_LOCK_NEEDLE not in str(exc):
                    raise
                last_exc = exc
                continue
            return app, call_py
        await logger.aerror(
            "telegram.session_db_lock.exhausted",
            attempts=len(_DB_LOCK_BACKOFFS_S) + 1,
            last_error=str(last_exc),
        )
        # By construction last_exc is set (we only fall out of the
        # loop after at least one OperationalError was caught).
        assert last_exc is not None
        raise last_exc

    async def _discard_failed_clients(self, app: object, call_py: object, *, attempt: int) -> None:
        """Release what a failed start left open, then drop the pair.

        Three states, by how far pyrogram got:
        - initialized (`Client.start()` finished, then a later PyTgCalls
          step such as `get_id` failed): a running client with its
          handlers wired; `stop()` it (`disconnect()` refuses an
          initialized client).
        - connected but not initialized: pyrogram normally disconnects
          itself here, but `disconnect()` if it didn't.
        - neither (the database-locked case: `load_session` failed after
          opening the session SQLite): close that handle.
        So the next attempt, or the old process still shutting down, is
        not fighting this one's handle. PyTgCalls' own pool is always
        shut down. Never raises: a cleanup error must not mask the start
        error.
        """
        try:
            if getattr(app, "is_initialized", False):
                await app.stop()  # type: ignore[attr-defined]
            elif getattr(app, "is_connected", False):
                await app.disconnect()  # type: ignore[attr-defined]
            else:
                storage = getattr(app, "storage", None)
                if getattr(storage, "conn", None) is not None:
                    await storage.close()  # type: ignore[union-attr]
        except Exception as exc:
            await logger.awarning(
                "telegram.transport.discard_failed",
                attempt=attempt,
                error=f"{type(exc).__name__}: {exc}",
            )
        else:
            await logger.ainfo("telegram.transport.discarded_failed_client", attempt=attempt)
        finally:
            executor = getattr(call_py, "executor", None)
            if executor is not None:
                with contextlib.suppress(Exception):
                    executor.shutdown(wait=False)

    def _wire_handlers(self, call_py: object, app: object) -> None:
        """Attach all update handlers: peer audio + ring/discard + messages.

        All registrations must happen BEFORE `call_py.start()` so updates
        arriving in the first seconds aren't missed -- the upstream
        pattern for both pyrogram and py-tgcalls.
        """
        from pyrogram import filters as pyro_filters
        from pyrogram.handlers import MessageHandler  # type: ignore[attr-defined]
        from pytgcalls import filters as fl
        from pytgcalls.types import ChatUpdate, Device, Direction

        # Log once per call so we know frames are flowing without
        # spamming the log with one event per 10ms frame.
        saw_first_frame = {"value": False}

        @call_py.on_update(  # type: ignore[attr-defined, untyped-decorator]
            fl.stream_frame(devices=Device.MICROPHONE | Device.SPEAKER),
        )
        async def on_peer_audio(_, update) -> None:  # type: ignore[no-untyped-def]
            if update.direction != Direction.INCOMING:
                return
            if self._inbound_queue is None:
                return  # no active call -- drop frames
            if not saw_first_frame["value"]:
                saw_first_frame["value"] = True
                await logger.ainfo(
                    "telegram.transport.first_peer_frame",
                    frame_count=len(update.frames),
                    first_frame_bytes=len(update.frames[0].frame) if update.frames else 0,
                )
            for frame in update.frames:
                self._peer_frames_received += 1
                self._peer_bytes_received += len(frame.frame)
                self._peer_rms_sum += _rms_pcm16(frame.frame)
                self._peer_rms_count += 1
                mono24k = downsample_48k_stereo_to_24k_mono(frame.frame)
                if mono24k:
                    with contextlib.suppress(asyncio.QueueFull):
                        self._inbound_queue.put_nowait(mono24k)

        @call_py.on_update(  # type: ignore[attr-defined, untyped-decorator]
            fl.chat_update(ChatUpdate.Status.INCOMING_CALL),
        )
        async def on_ringing(_, update) -> None:  # type: ignore[no-untyped-def]
            await logger.ainfo(
                "telegram.transport.incoming_ring",
                chat_id=update.chat_id,
            )
            if self._on_incoming_ring_cb is not None:
                await self._on_incoming_ring_cb(update.chat_id)

        @call_py.on_update(  # type: ignore[attr-defined, untyped-decorator]
            fl.chat_update(
                ChatUpdate.Status.DISCARDED_CALL | ChatUpdate.Status.BUSY_CALL,
            ),
        )
        async def on_chat_update(_, update) -> None:  # type: ignore[no-untyped-def]
            await logger.ainfo(
                "telegram.transport.chat_update",
                status=str(update.status),
                chat_id=update.chat_id,
            )
            if update.chat_id == self._active_user_id:
                # Active call ended -- peer hung up or errored.
                self._ended.set()
                saw_first_frame["value"] = False
            elif self._active_user_id is None and self._on_ring_cancelled_cb is not None:
                # Ring expired or peer cancelled before we answered.
                await self._on_ring_cancelled_cb(update.chat_id)

        # Inbound text messages. The `incoming` filter is critical -- without
        # it, every send_text() echoes back as an inbound message and triggers
        # an inject_turn loop. `private` excludes groups/channels (the
        # userbot is family-only by design). Only registered when a callback
        # was passed -- skill instances without inbound enabled don't pay
        # the per-message handler cost.
        if self._on_message_cb is None:
            return

        async def on_message(_, message) -> None:  # type: ignore[no-untyped-def]
            assert self._on_message_cb is not None
            text = message.text or message.caption
            if not text:
                # Sticker / photo / voice note / etc. -- v1 ignores non-text.
                # Voice notes will land in T1.11.b once the audio shape is decided.
                return
            from_user = message.from_user
            if from_user is None:
                return
            inbound = InboundMessage(
                user_id=int(from_user.id),
                sender_display=_pyro_user_display(from_user),
                text=str(text),
                timestamp=int(message.date.timestamp()) if message.date is not None else 0,
            )
            await logger.ainfo(
                "telegram.transport.inbound_message",
                user_id=inbound.user_id,
                sender_display=inbound.sender_display,
                text_chars=len(inbound.text),
            )
            await self._on_message_cb(inbound)

        app.add_handler(  # type: ignore[attr-defined]
            MessageHandler(on_message, pyro_filters.private & pyro_filters.incoming),
        )

    @property
    def is_in_call(self) -> bool:
        """True between a successful place_call/accept_call and the next
        end_call. Public surface so the skill doesn't need to reach into
        `_active_user_id` to gate concurrent-call rejection.
        """
        return self._active_user_id is not None

    async def resolve_cached(self, identifier: str) -> int | None:
        """The user_id for a phone number pyrogram's peer cache already
        holds, with no request to Telegram (allowed during a FLOOD_WAIT);
        None when the cache doesn't have it. Same normalising as pyrogram's
        resolve_peer."""
        if self._app is None:
            return None
        phone = re.sub(r"[+()\s-]", "", identifier)
        try:
            peer = await self._app.storage.get_peer_by_phone_number(phone)  # type: ignore[attr-defined]
        except KeyError:
            return None
        user_id = getattr(peer, "user_id", None)
        return int(user_id) if user_id is not None else None

    async def resolve_contact(self, identifier: str, name: str | None = None) -> int:
        """Return the Telegram `user_id` for a phone number OR @handle.

        A phone number comes from pyrogram's peer cache when it knows it;
        otherwise it is imported into the account's Telegram contacts
        (`contacts.importContacts`, saved under `name`), the way the
        Telegram app adds a contact. `get_users` would use
        `contacts.ResolvePhone`, which Telegram rate-limits hard: a few
        restarts on 2026-10-14 got FLOOD_WAIT 2696 s and grandpa couldn't
        call a contact whose exact number the walkie had. An import saves
        the person as his contact, so later starts find them in the cache.
        People who hide their number from strangers aren't returned either
        way; they appear once they write to him.
        """
        if self._app is None:
            msg = "resolve_contact() before connect()"
            raise TransportError(msg)
        from pyrogram.errors import FloodWait, RPCError  # type: ignore[attr-defined]

        phone = re.sub(r"[+()\s-]", "", identifier)
        if phone.isdigit():
            cached = await self.resolve_cached(identifier)
            if cached is not None:
                return cached
            return await self._import_contact(phone, name or phone)
        try:
            users = await self._app.get_users(identifier)  # type: ignore[attr-defined]
        except FloodWait as exc:
            wait_s = int(getattr(exc, "value", 0) or 0)
            msg = f"Telegram asked to wait {wait_s} s before looking up {identifier!r}"
            raise TransportRateLimitedError(msg, wait_s) from exc
        except RPCError as exc:
            msg = f"Telegram couldn't resolve {identifier!r}: {exc}"
            raise TransportError(msg) from exc
        user = users[0] if isinstance(users, list) else users
        return int(user.id)

    async def _import_contact(self, phone: str, name: str) -> int:
        """Save `phone` in the account's Telegram contacts; its user_id."""
        from pyrogram.errors import FloodWait, RPCError  # type: ignore[attr-defined]
        from pyrogram.types import InputPhoneContact

        if self._app is None:
            msg = "resolve_contact() before connect()"
            raise TransportError(msg)

        first = " ".join(w.capitalize() for w in name.split()) or phone
        try:
            result = await self._app.import_contacts(  # type: ignore[attr-defined]
                [InputPhoneContact(phone, first)]
            )
        except FloodWait as exc:
            wait_s = int(getattr(exc, "value", 0) or 0)
            msg = f"Telegram asked to wait {wait_s} s before adding contacts"
            raise TransportRateLimitedError(msg, wait_s) from exc
        except RPCError as exc:
            msg = f"Telegram couldn't add +{phone}: {exc}"
            raise TransportError(msg) from exc
        users = list(getattr(result, "users", None) or [])
        if not users:
            await logger.ainfo("telegram.transport.contact_not_found", name=first)
            msg = f"+{phone} isn't on Telegram, or only lets people it has saved find it"
            raise TransportError(msg)
        await logger.ainfo(
            "telegram.transport.contact_imported", name=first, user_id=int(users[0].id)
        )
        return int(users[0].id)

    async def place_call(self, user_id: int) -> None:
        """Dial the peer. Returns when the call is connected on the WebRTC layer."""
        if self._active_user_id is not None:
            msg = f"place_call: already in a call with user_id={self._active_user_id}"
            raise TransportError(msg)
        if self._call_py is None:
            msg = "place_call() before connect()"
            raise TransportError(msg)
        await self._drop_stale_outgoing_call(user_id, when="before_dial")
        try:
            await self._start_call_bridge(user_id)
        except TransportError:
            await self._drop_stale_outgoing_call(user_id, when="after_failure")
            raise
        except Exception as exc:
            await self._drop_stale_outgoing_call(user_id, when="after_failure")
            # Julián's privacy settings refused grandpa's call (2026-10-14):
            # the raw pyrogram error escaped and he heard only "salió un
            # error". The bridge is already torn down by now.
            if (
                "USER_PRIVACY_RESTRICTED" in str(exc)
                or type(exc).__name__ == "UserPrivacyRestricted"
            ):
                msg = "the contact's Telegram privacy settings refuse calls from this account"
                raise CallRefusedError(msg) from exc
            msg = f"place_call failed: {type(exc).__name__}: {str(exc)[:200]}"
            raise TransportError(msg) from exc
        await logger.ainfo(
            "telegram.transport.call_placed",
            user_id=user_id,
            transport="ExternalMedia",
            sample_rate=OUTBOUND_SAMPLE_RATE_HZ,
            channels=OUTBOUND_CHANNELS,
        )

    async def _drop_stale_outgoing_call(self, user_id: int, when: str) -> None:
        """Forget py-tgcalls' half-made outgoing call to `user_id`, if any.

        py-tgcalls (2.2.11) keeps the call's key-exchange state in
        `_p2p_configs` and drops it only once the peer answers: a dial that
        Telegram refuses (USER_PRIVACY_RESTRICTED) leaves it behind with
        the first attempt's key hash in it. The next dial to that person
        reuses it as if it were *their* key, and Telegram rejects the
        request with DH_G_A_HASH_INVALID, every time, until a restart or
        until they call in. 2026-12-08: a contact fixed his privacy
        settings, and grandpa's next two calls to him still failed so.
        An incoming call's state (outgoing False) is never touched.
        """
        configs = getattr(self._call_py, "_p2p_configs", None)
        if not isinstance(configs, dict):
            return
        state = configs.get(user_id)
        if state is None or not getattr(state, "outgoing", False):
            return
        configs.pop(user_id, None)
        await logger.ainfo(
            "telegram.transport.stale_call_state_cleared", user_id=user_id, when=when
        )

    async def accept_call(self, user_id: int) -> None:
        """Answer an incoming call. Mirror of place_call() — same bridge setup."""
        if self._active_user_id is not None:
            msg = f"accept_call: already in a call with user_id={self._active_user_id}"
            raise TransportError(msg)
        if self._call_py is None:
            msg = "accept_call() before connect()"
            raise TransportError(msg)
        await self._start_call_bridge(user_id)
        await logger.ainfo(
            "telegram.transport.call_accepted",
            user_id=user_id,
            transport="ExternalMedia",
            sample_rate=OUTBOUND_SAMPLE_RATE_HZ,
            channels=OUTBOUND_CHANNELS,
        )

    async def reject_call(self, user_id: int) -> None:
        """Decline an incoming call without answering."""
        if self._call_py is None:
            return
        from pytgcalls.exceptions import NotInCallError

        with contextlib.suppress(NotInCallError, TimeoutError, Exception):
            await asyncio.wait_for(
                self._call_py.leave_call(user_id),  # type: ignore[attr-defined]
                timeout=2.0,
            )
        await logger.ainfo("telegram.transport.call_rejected", user_id=user_id)

    async def _start_call_bridge(self, user_id: int) -> None:
        """Set up inbound queue, send thread, play+record, heartbeat.

        Shared by place_call() (outbound dial) and accept_call() (inbound
        answer). The send thread starts BEFORE play() so send_frame calls
        can land immediately after the call connects on the WebRTC layer.
        """
        from pytgcalls.types import ExternalMedia, MediaStream, RecordStream
        from pytgcalls.types.raw import AudioParameters

        # Spin up the inbound queue BEFORE recording starts so no frame
        # is dropped between `record()` and the first put_nowait.
        self._inbound_queue = asyncio.Queue(maxsize=500)  # ~5s at 10ms frames
        self._active_user_id = user_id
        self._loop = asyncio.get_running_loop()
        self._ended.clear()

        # Start the send thread BEFORE play() so send_frame calls can
        # land immediately after the call connects. Reset silence counter
        # here so the first heartbeat window doesn't include pre-call
        # silence from while the phone was ringing.
        self._send_stop.clear()
        self._silence_frames = 0
        send_thread = threading.Thread(
            target=self._send_loop_thread,
            daemon=True,
            name="telegram-send",
        )
        send_thread.start()
        self._send_thread = send_thread

        out_stream = MediaStream(
            ExternalMedia.AUDIO,
            AudioParameters(OUTBOUND_SAMPLE_RATE_HZ, OUTBOUND_CHANNELS),
        )

        try:
            await self._call_py.play(user_id, out_stream)  # type: ignore[union-attr]
            await self._call_py.record(  # type: ignore[union-attr]
                user_id,
                RecordStream(
                    audio=True,
                    audio_parameters=AudioParameters(PEER_SAMPLE_RATE_HZ, PEER_CHANNELS),
                ),
            )
        except Exception:
            await self._tear_down_call()
            raise

        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

    def _send_loop_thread(self) -> None:
        """Dedicated OS thread: sends audio to ntgcalls at strict 10 ms cadence.

        Drains _send_deque (24 kHz mono PCM16 enqueued by send_pcm()),
        assembles 10 ms frames (480 bytes), and submits send_frame() to the
        event loop via run_coroutine_threadsafe. Sends silence when the deque
        runs dry so ntgcalls stays fed between speech turns.

        Owning the clock in an OS thread (not asyncio) is the key: Python's
        event-loop scheduling jitter never reaches the WebRTC encoder, so
        frames arrive at exactly 10 ms intervals from ntgcalls' perspective.
        """
        from pytgcalls.types import Device, Frame

        accumulator = bytearray()
        next_tick = time.monotonic() + _SEND_INTERVAL_S

        while not self._send_stop.is_set():
            # Drain deque into accumulator.
            with self._send_lock:
                while self._send_deque:
                    accumulator.extend(self._send_deque.popleft())

            # Assemble one 10ms frame (480 bytes at 24kHz mono). Send silence
            # if the deque ran dry -- keeps ntgcalls' jitter buffer stable.
            if len(accumulator) >= _SEND_FRAME_BYTES:
                frame = bytes(accumulator[:_SEND_FRAME_BYTES])
                del accumulator[:_SEND_FRAME_BYTES]
            else:
                frame = b"\x00" * _SEND_FRAME_BYTES
                self._silence_frames += 1

            loop = self._loop
            call_py = self._call_py
            active_id = self._active_user_id
            if (
                call_py is not None
                and active_id is not None
                and loop is not None
                and not loop.is_closed()
            ):
                try:
                    # Wrap in a plain async def so run_coroutine_threadsafe
                    # gets a bare coroutine -- send_frame's decorators make
                    # it unrecognisable as a coroutine when called outside
                    # the event loop. All loop-local vars are captured as
                    # defaults to satisfy ruff B023.
                    _frame = frame
                    _ts = int(time.time() * 1000)
                    _cp = call_py
                    _uid = active_id

                    async def _send(
                        _f: bytes = _frame,
                        _t: int = _ts,
                        _c: object = _cp,
                        _u: int = _uid,
                    ) -> None:
                        await _c.send_frame(  # type: ignore[attr-defined]
                            _u,
                            Device.MICROPHONE,
                            _f,
                            Frame.Info(capture_time=_t),
                        )

                    asyncio.run_coroutine_threadsafe(_send(), loop)
                except RuntimeError:
                    break  # loop is closing

            # Sleep until the next 10 ms boundary.
            now = time.monotonic()
            sleep_s = next_tick - now
            next_tick += _SEND_INTERVAL_S
            if sleep_s > 0:
                time.sleep(sleep_s)
            else:
                # Behind schedule -- reset clock rather than spinning.
                next_tick = time.monotonic() + _SEND_INTERVAL_S

    async def _heartbeat_loop(self) -> None:
        while not self._ended.is_set():
            await asyncio.sleep(2.0)
            if self._ended.is_set():
                return
            peer_rms = self._peer_rms_sum / self._peer_rms_count if self._peer_rms_count else 0.0
            mic_rms = self._mic_rms_sum / self._mic_rms_count if self._mic_rms_count else 0.0
            with self._send_lock:
                backlog = sum(len(c) for c in self._send_deque)
                dropped = self._outbound_dropped_bytes
                self._outbound_dropped_bytes = 0
            silence = self._silence_frames
            self._silence_frames = 0
            # 2s heartbeat window = 200 send frames at 10ms cadence.
            # silence_pct = what fraction of frames had no audio in the deque.
            total_frames_in_window = 200
            silence_pct = round(100.0 * silence / total_frames_in_window, 1)
            await logger.ainfo(
                "telegram.transport.heartbeat",
                peer_frames=self._peer_frames_received,
                peer_bytes=self._peer_bytes_received,
                peer_mean_rms=round(peer_rms, 1),
                mic_chunks_window=self._mic_chunks_window,
                mic_mean_rms=round(mic_rms, 1),
                outbound_backlog_bytes=backlog,
                outbound_dropped_bytes=dropped,
                silence_frames=silence,
                silence_pct=silence_pct,
                inbound_queue_depth=(
                    self._inbound_queue.qsize() if self._inbound_queue is not None else 0
                ),
            )
            # Reset per-heartbeat accumulators so each window shows
            # "is audio flowing right now?" rather than smoothing across
            # the whole call.
            self._peer_rms_sum = 0.0
            self._peer_rms_count = 0
            self._mic_rms_sum = 0.0
            self._mic_rms_count = 0
            self._mic_chunks_window = 0

    async def send_pcm(self, pcm_24k_mono: bytes) -> None:
        """Queue a PCM chunk for the send thread.

        The send thread drains _send_deque and calls send_frame() at
        exactly 10 ms intervals. AudioParameters(24000, 1) is declared
        to ntgcalls -- no Python-side resampling. A ~200 ms backlog cap
        prevents unbounded growth if the thread falls behind.
        """
        if not pcm_24k_mono or self._active_user_id is None:
            return
        with self._send_lock:
            was_first = self._sent_count == 0
            self._sent_count += 1
            self._mic_chunks_window += 1
            self._mic_rms_sum += _rms_pcm16(pcm_24k_mono)
            self._mic_rms_count += 1
            self._send_deque.append(pcm_24k_mono)
            total = sum(len(c) for c in self._send_deque)
            dropped = 0
            while total > _OUTBOUND_MAX_BYTES and self._send_deque:
                removed = self._send_deque.popleft()
                total -= len(removed)
                dropped += len(removed)
            if dropped:
                self._outbound_dropped_bytes += dropped
        if was_first:
            await logger.ainfo(
                "telegram.transport.first_send_pcm",
                chunk_bytes=len(pcm_24k_mono),
            )

    async def peer_audio_chunks(self) -> AsyncIterator[bytes]:
        """Async iterator yielding 24 kHz mono PCM chunks from the peer.

        Used by the skill as `InputClaim.speaker_source`. Ends when
        the call ends (`end_call` sets `_ended`).

        Flushes any frames accumulated before this consumer started (e.g.,
        during the announce + settle window after accept_call). Playing them
        back sequentially would introduce a lag equal to the buffer depth --
        discarding them keeps playback real-time from the first word.
        """
        q = self._inbound_queue
        if q is None:
            await logger.awarning("telegram.transport.speaker_source_no_queue")
            return
        await logger.ainfo("telegram.transport.speaker_source_started")

        # Discard frames buffered before the bridge started.
        flushed = 0
        while not q.empty():
            try:
                q.get_nowait()
                flushed += 1
            except asyncio.QueueEmpty:
                break
        if flushed:
            await logger.ainfo("telegram.transport.speaker_source_flushed_stale", count=flushed)

        yielded = 0
        while not self._ended.is_set():
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=0.5)
            except TimeoutError:
                continue
            if chunk:
                yielded += 1
                if yielded == 1:
                    await logger.ainfo(
                        "telegram.transport.speaker_source_first_yield",
                        chunk_bytes=len(chunk),
                    )
                yield chunk
        await logger.ainfo(
            "telegram.transport.speaker_source_ended",
            yielded_total=yielded,
        )

    async def end_call(self) -> None:
        """Hang up and clean up the send thread.

        Bounded by hard timeouts so an ntgcalls-side hang (which we've
        observed -- `leave_call` can block indefinitely if the peer
        already hung up or the underlying WebRTC state is inconsistent)
        doesn't wedge the observer-unwind chain that has to fire
        `_observer_on_end` for the mic-mode protocol to flip back.
        """
        if self._active_user_id is None:
            return
        user_id = self._active_user_id
        await logger.ainfo("telegram.transport.ending_call", user_id=user_id)

        from pytgcalls.exceptions import NotInCallError

        if self._call_py is not None:
            try:
                await asyncio.wait_for(
                    self._call_py.leave_call(user_id),  # type: ignore[attr-defined]
                    timeout=2.0,
                )
            except (NotInCallError, TimeoutError, Exception) as exc:
                await logger.awarning(
                    "telegram.transport.leave_call_swallowed",
                    exc_type=type(exc).__name__,
                )

        await self._tear_down_call()
        await logger.ainfo("telegram.transport.ended_call", user_id=user_id)

    async def _tear_down_call(self) -> None:
        self._ended.set()
        self._send_stop.set()
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._heartbeat_task
            self._heartbeat_task = None
        if self._send_thread is not None:
            await asyncio.to_thread(self._send_thread.join, 2.0)
            self._send_thread = None
        self._loop = None
        self._active_user_id = None
        self._inbound_queue = None
        with self._send_lock:
            self._send_deque.clear()
            self._sent_count = 0
            self._mic_chunks_window = 0
            self._outbound_dropped_bytes = 0
        self._peer_frames_received = 0
        self._peer_bytes_received = 0
        self._peer_rms_sum = 0.0
        self._peer_rms_count = 0
        self._mic_rms_sum = 0.0
        self._mic_rms_count = 0

    # --- Messaging ---

    async def send_text(self, user_id: int, text: str) -> None:
        """Send a text message to a user via the userbot.

        Caller must have validated that `text` is non-empty and within
        Telegram's 4096-char per-message cap (see TelegramSkill._send_message
        for the user-facing validation). The transport trusts its only
        caller and routes any RPCError as TransportError.
        """
        if self._app is None:
            msg = "send_text() before connect()"
            raise TransportError(msg)
        from pyrogram.errors import RPCError  # type: ignore[attr-defined]

        try:
            await self._app.send_message(user_id, text)  # type: ignore[attr-defined]
        except RPCError as exc:
            msg = f"send_text failed for user_id={user_id}: {exc}"
            raise TransportError(msg) from exc
        await logger.ainfo(
            "telegram.transport.sent_text",
            user_id=user_id,
            chars=len(text),
        )

    async def fetch_unread(
        self,
        whitelist_user_ids: set[int],
        *,
        since_seconds: int,
        max_messages: int,
    ) -> list[InboundMessage]:
        """Return unread messages from whitelisted senders within the time window.

        Used by the proactive-inbox backfill on connect. Walks `get_dialogs()`
        looking for private chats with unread_messages_count > 0 whose
        peer is in the whitelist; for each, fetches up to `unread_messages_count`
        recent messages and filters to those newer than `since_seconds` ago,
        capping the total at `max_messages`.

        Soft-fails per dialog: any exception from a single get_chat_history
        call is logged and skipped so one bad chat doesn't kill the whole
        backfill. Cold start with no dialogs returns an empty list.
        """
        if self._app is None:
            msg = "fetch_unread() before connect()"
            raise TransportError(msg)
        cutoff_ts = int(time.time()) - since_seconds
        out: list[InboundMessage] = []

        async for dialog in self._app.get_dialogs():  # type: ignore[attr-defined]
            chat = getattr(dialog, "chat", None)
            if chat is None:
                continue
            chat_id = int(getattr(chat, "id", 0))
            unread = int(getattr(dialog, "unread_messages_count", 0) or 0)
            if unread <= 0 or chat_id not in whitelist_user_ids:
                continue
            try:
                async for message in self._app.get_chat_history(  # type: ignore[attr-defined]
                    chat_id, limit=min(unread, max_messages)
                ):
                    if getattr(message, "outgoing", False):
                        continue
                    text = getattr(message, "text", None) or getattr(message, "caption", None)
                    if not text:
                        continue
                    ts = (
                        int(message.date.timestamp())
                        if getattr(message, "date", None) is not None
                        else 0
                    )
                    if ts < cutoff_ts:
                        continue
                    from_user = getattr(message, "from_user", None)
                    if from_user is None:
                        continue
                    out.append(
                        InboundMessage(
                            user_id=int(from_user.id),
                            sender_display=_pyro_user_display(from_user),
                            text=str(text),
                            timestamp=ts,
                        )
                    )
                    if len(out) >= max_messages:
                        break
            except Exception:
                await logger.aexception(
                    "telegram.transport.fetch_unread_chat_failed",
                    chat_id=chat_id,
                )
            if len(out) >= max_messages:
                break

        # Oldest-first: backfill announcement reads chronologically per sender.
        out.sort(key=lambda m: m.timestamp)
        await logger.ainfo(
            "telegram.transport.fetch_unread_complete",
            messages=len(out),
            since_seconds=since_seconds,
            max_messages=max_messages,
        )
        return out

    async def recent_messages(
        self,
        whitelist_user_ids: set[int],
        *,
        since_seconds: int,
        per_chat: int,
        max_messages: int,
        max_dialogs: int = 40,
    ) -> list[InboundMessage]:
        """The latest incoming text messages from whitelisted senders, read
        or not, newest first: "¿qué mensajes tengo?" (2026-10-14; the
        backfill above only brings unread ones, once, at connect). Walks
        the most recent `max_dialogs` dialogs; soft-fails per chat."""
        if self._app is None:
            msg = "recent_messages() before connect()"
            raise TransportError(msg)
        cutoff_ts = int(time.time()) - since_seconds
        out: list[InboundMessage] = []
        seen = 0
        async for dialog in self._app.get_dialogs():  # type: ignore[attr-defined]
            seen += 1
            if seen > max_dialogs:
                break
            chat = getattr(dialog, "chat", None)
            chat_id = int(getattr(chat, "id", 0)) if chat is not None else 0
            if chat_id not in whitelist_user_ids:
                continue
            try:
                async for message in self._app.get_chat_history(  # type: ignore[attr-defined]
                    chat_id, limit=per_chat
                ):
                    if getattr(message, "outgoing", False):
                        continue
                    text = getattr(message, "text", None) or getattr(message, "caption", None)
                    date = getattr(message, "date", None)
                    from_user = getattr(message, "from_user", None)
                    if not text or date is None or from_user is None:
                        continue
                    ts = int(date.timestamp())
                    if ts < cutoff_ts:
                        continue
                    out.append(
                        InboundMessage(
                            user_id=int(from_user.id),
                            sender_display=_pyro_user_display(from_user),
                            text=str(text),
                            timestamp=ts,
                        )
                    )
            except Exception:
                await logger.aexception(
                    "telegram.transport.recent_messages_chat_failed", chat_id=chat_id
                )
        out.sort(key=lambda m: m.timestamp, reverse=True)
        out = out[:max_messages]
        await logger.ainfo(
            "telegram.transport.recent_messages", messages=len(out), dialogs_seen=seen
        )
        return out

    async def disconnect(self) -> None:
        """Stop pyrogram + PyTgCalls. Hangs up any active call first."""
        if self._active_user_id is not None:
            await self.end_call()
        if self._app is not None:
            with contextlib.suppress(Exception):
                await self._app.stop()  # type: ignore[attr-defined]
            self._app = None
        self._call_py = None
        await logger.ainfo("telegram.transport.disconnected")


def _pyro_user_display(user: object) -> str:
    """Best-effort display name for a pyrogram User. Used as a fallback
    when the contacts whitelist doesn't have a name for the sender.
    Order: 'first last' -> first -> @username -> '+phone' -> 'desconocido'.
    """
    first = getattr(user, "first_name", None) or ""
    last = getattr(user, "last_name", None) or ""
    full = f"{first} {last}".strip()
    if full:
        return full
    username = getattr(user, "username", None)
    if username:
        return f"@{username}"
    phone = getattr(user, "phone_number", None)
    if phone:
        return f"+{str(phone).lstrip('+')}"
    return "desconocido"


def normalize_phone(raw: str) -> str:
    """Strip whitespace + hyphens + parens from a phone number string.

    Persona YAML may have phones in various formats ("+57 300 000 0073",
    "+573000000073", "+57-300-000-0073"); normalize to the canonical
    "+NN...". pyrogram is forgiving but normalization helps matching.
    """
    return re.sub(r"[\s\-()]", "", raw.strip())
