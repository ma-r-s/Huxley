"""TurnCoordinator — the single authority for audio sequencing around tool calls.

See `docs/turns.md` for the full spec. In short:

- A Turn is one user-assistant exchange. It may span multiple OpenAI
  response cycles when info tools need narration follow-ups.
- The model's speech plays first, across all chained responses. Only
  after the terminal `response.done` does tool-produced audio ("factories")
  fire, in declaration order. The last factory wins when a turn accumulates
  multiple (earlier ones are superseded).
- Interrupts are atomic: a new `ptt_start` during a live turn runs the
  6-step `interrupt()` method (drop flag -> clear pending -> audio_clear ->
  cancel content stream -> cancel OpenAI response -> mark INTERRUPTED).
- The `response_cancelled` drop flag discards stale audio deltas that
  OpenAI emits in the race window between `response.cancel` sent and
  actually processed.

Content-channel audio (audiobook playback etc.) flows through a
`ContentStreamObserver` attached to an `Activity` on the CONTENT
channel of the app-owned `FocusManager`. `_start_content_stream`
calls `fm.acquire(activity)` + `fm.wait_drained()` to spawn the pump
task through the actor; `_stop_content_stream` calls
`fm.release(CONTENT, interface_name)` + `fm.wait_drained()` to tear
it down. `wait_drained()` is the synchronization primitive that keeps
`interrupt()`'s strict step order intact — by the time
`_stop_content_stream` returns, the pump is fully dead and
`force_release` can safely clear SpeakingState without a re-acquire
race (per the 1a fix).

The coordinator is transport-agnostic: all I/O happens through callbacks
passed at construction time, which makes it straightforward to unit-test
with a `StubVoiceProvider` and wire into a concrete
`VoiceProvider` at construction time.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any, ClassVar

import structlog

from huxley.focus.vocabulary import Activity, Channel
from huxley.loudness import LevelMemory, PeakLimiter, db_to_gain
from huxley.reconnect import no_signal_tone_pcm
from huxley_sdk import (
    DEFAULT_INJECT_EXPIRY,
    AudioStream,
    CancelMedia,
    ClaimBusyError,
    ClaimEndReason,
    ClaimHandle,
    ContentType,
    InjectOutcome,
    InjectPriority,
    InputClaim,
    PlaySound,
    SetVolume,
)

from .factory import TurnFactory
from .mic_router import MicRouter
from .observers import ClaimObserver, ContentStreamObserver, DialogObserver
from .press_level import SILENT_PEAK_DBFS
from .speaking_state import SpeakingOwner, SpeakingState
from .state import Turn, TurnSource, TurnState
from .wait_cue import WAIT_REPLY_S, WAIT_TOOL_S, WaitCue

# Reasons the coordinator holds (pauses) a content stream. See
# `ContentStreamObserver.hold` and docs/decisions.md 2026-10-12.
_HOLD_TURN = "turn"  # a user turn is in progress
_HOLD_NO_CLIENT = "no_client"  # no client has been connected for a while
_HOLD_DISPATCH = "dispatch"  # a turn's end is deciding what plays next
_HOLD_SESSION = "session"  # a press found no voice session (a reconnect)
# A proactive turn is still playing and another waits behind it (T1.44):
# what the first parked stays parked until the next fires.
_HOLD_INJECT_QUEUE = "inject_queue"

_SOURCE_TO_OWNER: dict[TurnSource, SpeakingOwner] = {
    TurnSource.USER: SpeakingOwner.USER,
    TurnSource.COMPLETION: SpeakingOwner.COMPLETION,
    TurnSource.INJECTED: SpeakingOwner.INJECTED,
}


@dataclass(eq=False, slots=True)
class _InjectedRequest:
    """One `inject_turn` request, from the call until its outcome
    (T1.44): waiting in the queue, being said, or said and awaiting the
    client's confirmation. Compared by identity.
    """

    prompt: str
    dedup_key: str | None
    priority: InjectPriority
    # Loop time after which it is no longer worth saying (None: never).
    # Only checked while it waits; a turn being said is never cut for it.
    expires_at: float | None = None
    queued_at: float = field(default_factory=time.monotonic)
    # Resolved once, with the turn's fate (`inject_turn_and_wait` awaits it).
    outcome: asyncio.Future[InjectOutcome] | None = None
    # Resolves EXPIRED at `expires_at` while the request waits.
    expiry: asyncio.TimerHandle | None = None
    # The listener epoch it was last said to: a different listener since
    # then means the client that heard it is gone (or replaced).
    epoch: int | None = None
    # Monotonic time at which the client starts playing its first audio
    # (its place behind what the client still had queued). A press before
    # then means it was never heard.
    plays_at: float | None = None
    # Its turn dispatched a tool (the "call X now, say nothing" pattern):
    # it did its job even with no audio, so a press doesn't say it again.
    ran_tool: bool = False
    # What its latest attempt sent: when the last audio went out and where
    # the client's playhead ended with it (everything sent so far, not only
    # this turn), and whether the turn ended normally (all of it sent).
    last_audio_at: float | None = None
    playhead_end: float | None = None
    sent_whole: bool = False
    # Put back after a link drop although the device may have played it all
    # from its ring while offline (the server sends far faster than real
    # time): the reconnect's `device.hello` decides before it is repeated.
    heard_check: bool = False
    attempts: int = 0


# The task in which `inject_turn_and_wait` must not wait: one running a
# tool handler of the turn in progress (the turn ends only after the
# handler returns) or a skill's setup / reconfigure. A task, not a flag:
# tasks a handler spawns copy the context but are free to wait.
_NO_WAIT_TASK: contextvars.ContextVar[asyncio.Task[Any] | None] = contextvars.ContextVar(
    "huxley_no_turn_wait_task", default=None
)


def _number(value: object) -> float | None:
    """A JSON number from a client (not a bool), else None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _consume_exception(task: asyncio.Task[None]) -> None:
    """Done callback for a shielded fire whose caller gave up: its error
    is logged by `_fire`; retrieve it so asyncio doesn't warn."""
    if not task.cancelled():
        task.exception()


@contextlib.contextmanager
def turn_waits_forbidden() -> Iterator[None]:
    """Mark the current task as one where `inject_turn_and_wait` must not
    wait (it queues and returns QUEUED instead). The Application wraps
    skills' setup and reconfigure in it: waiting there at boot would hold
    up the very connection the turn waits for."""
    token = _NO_WAIT_TASK.set(asyncio.current_task())
    try:
        yield
    finally:
        _NO_WAIT_TASK.reset(token)


if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from huxley.focus.manager import FocusManager
    from huxley.voice.provider import VoiceProvider
    from huxley_sdk import ToolResult

logger = structlog.get_logger()

__all__ = [
    "Turn",
    "TurnCoordinator",
    "TurnFactory",
    "TurnSource",
    "TurnState",
    "turn_waits_forbidden",
]


class TurnCoordinator:
    """Sequences model speech and tool audio within a single Turn.

    Transport-agnostic — I/O happens via callbacks passed at construction.
    See the module docstring and `docs/turns.md` for the full design.
    """

    # English fallbacks used when no persona ui_strings are provided (tests,
    # non-Spanish personas that omit the key).
    _DEFAULT_STATUS: ClassVar[dict[str, str]] = {
        "listening": "Listening... (release to send)",
        "too_short": "Too short — hold the button while speaking",
        "sent": "Sent — waiting for response...",
        "responding": "Responding...",
        "ready": "Ready — hold button to respond",
        # Not a status label: the note the model gets when a press pauses
        # what was playing (see `_tell_model_content_held`). Personas
        # translate it under `ui_strings` like the labels above.
        "content_held": (
            "[Context, not said by the user: what was playing{label} is paused "
            "only while the user talks and comes back on its own after your "
            "reply. If the user asks to stop or pause it, call the tool that "
            "does that; if they ask for something else to play, start it. If "
            "they ask to keep going, call no tool: it comes back on its own.]"
        ),
        # Not labels either: what the user says to stop what plays. When
        # the words of a press are only these (at least one stop word),
        # the content stays stopped even if the model never called the
        # stop tool (`_said_stop`). Space-separated, accents ignored.
        "content_stop_words": "stop pause quiet silence enough off mute",
        "content_filler_words": (
            "the it that this music radio book song please now ok okay turn just all"
        ),
        # Not a label: put before a proactive turn said again after a
        # disconnect cut it off (T1.44). The model has the first try and
        # its own cut-off answer in the conversation.
        "inject_repeat_note": (
            "[Context, not said by the user: the user did not hear this when "
            "you tried to say it before. Say it again in full, as if for the "
            "first time.]"
        ),
    }

    def __init__(
        self,
        *,
        send_audio: Callable[[bytes], Awaitable[None]],
        send_audio_clear: Callable[[], Awaitable[None]],
        send_status: Callable[[str], Awaitable[None]],
        send_model_speaking: Callable[[bool], Awaitable[None]],
        send_dev_event: Callable[[str, dict[str, Any]], Awaitable[None]],
        provider: VoiceProvider,
        dispatch_tool: Callable[[str, dict[str, Any]], Awaitable[ToolResult]],
        focus_manager: FocusManager,
        status_messages: dict[str, str] | None = None,
        send_set_volume: Callable[[int], Awaitable[None]] | None = None,
        send_input_mode: Callable[..., Awaitable[None]] | None = None,
        send_claim_started: Callable[[str, str, str | None], Awaitable[None]] | None = None,
        send_claim_ended: Callable[[str, str], Awaitable[None]] | None = None,
        send_stream_started: Callable[[str, str | None, int], Awaitable[None]] | None = None,
        send_stream_ended: Callable[[str, str], Awaitable[None]] | None = None,
        send_cue_audio: Callable[[bytes], Awaitable[None]] | None = None,
        listener_epoch: Callable[[], int | None] | None = None,
        confirm_client_received: Callable[[int, float], Awaitable[bool]] | None = None,
        client_present: bool = True,
        unavailable_sound: bytes | None = None,
        voice_gain_db: float = 0.0,
        level_memory: LevelMemory | None = None,
    ) -> None:
        # Client-facing outputs (to the WebSocket audio server).
        self._send_audio = send_audio
        self._send_audio_clear = send_audio_clear
        self._send_status = send_status
        self._send_model_speaking = send_model_speaking
        self._send_dev_event = send_dev_event
        # The waiting sound (T1.41): a soft blip while the user waits on a
        # reply or a tool and the client is quiet. Its audio skips the
        # playhead (it isn't the reply) and, through `send_cue_audio`, the
        # server's audio stats.
        self._wait_cue = WaitCue(
            send_cue_audio or send_audio, lambda: max(0.0, self._client_playhead_remaining_s())
        )
        # Loudness (T1.47). Model audio gets a fixed gain and a limiter
        # (0 dB: none, bit-exact); content streams that opt in
        # (`AudioStream.loudness_key`) a leveler, whose learned gains live
        # in `level_memory`.
        self._voice_gain = db_to_gain(voice_gain_db)
        self._voice_limiter = PeakLimiter() if voice_gain_db else None
        self._level_memory = level_memory if level_memory is not None else LevelMemory()

        async def _noop_volume(_level: int) -> None:
            pass

        async def _noop_input_mode(
            _mode: str,
            *,
            reason: str = "",
            claim_id: str | None = None,
        ) -> None:
            _ = (reason, claim_id)

        async def _noop_claim(_id: str, _arg: str) -> None:
            pass

        async def _noop_claim_started(_id: str, _skill: str, _title: str | None) -> None:
            pass

        self._send_set_volume: Callable[[int], Awaitable[None]] = (
            send_set_volume if send_set_volume is not None else _noop_volume
        )
        # Mic-policy + claim-lifecycle notifications to the client. Defaults
        # are no-ops so existing tests that construct `TurnCoordinator`
        # without a server wired in keep working — the claim still starts
        # correctly, the client just isn't told.
        self._send_input_mode: Callable[..., Awaitable[None]] = (
            send_input_mode if send_input_mode is not None else _noop_input_mode
        )
        self._send_claim_started: Callable[[str, str, str | None], Awaitable[None]] = (
            send_claim_started if send_claim_started is not None else _noop_claim_started
        )
        self._send_claim_ended: Callable[[str, str], Awaitable[None]] = (
            send_claim_ended if send_claim_ended is not None else _noop_claim
        )

        async def _noop_stream_started(_id: str, _label: str | None, _preroll_ms: int = 0) -> None:
            pass

        self._send_stream_started: Callable[[str, str | None, int], Awaitable[None]] = (
            send_stream_started if send_stream_started is not None else _noop_stream_started
        )
        self._end_notices: set[asyncio.Future[None]] = set()  # kept until sent
        self._send_stream_ended: Callable[[str, str], Awaitable[None]] = (
            send_stream_ended if send_stream_ended is not None else _noop_claim
        )
        self._speaking_state = SpeakingState(notify=send_model_speaking)
        self._status = {**self._DEFAULT_STATUS, **(status_messages or {})}
        # Baseline status messages retained so `set_ui_strings` can replay
        # the framework defaults underneath a new per-session override
        # without stacking stale persona strings across language changes.
        self._status_baseline: dict[str, str] = dict(self._DEFAULT_STATUS)
        # Provider — outgoing verbs (send_user_audio, send_tool_output,
        # commit_and_request_response, cancel_current_response,
        # request_response) are called directly. Incoming events arrive as
        # on_tool_call / on_audio_delta / on_response_done / on_audio_done
        # / on_commit_failed / on_session_end, wired via
        # VoiceProviderCallbacks at construction on the provider side.
        self._provider = provider
        self._dispatch_tool = dispatch_tool
        self._turn_factory = TurnFactory()
        self._mic_router = MicRouter(default_handler=provider.send_user_audio)
        # FocusManager (Application-owned, passed in). Required; drives
        # CONTENT-channel lifecycle as of 1c.2 (DIALOG arrives in 1c.3).
        self._focus_manager = focus_manager
        # Current content-stream observer (audiobook / radio / etc.). Exactly
        # one at a time — `_start_content_stream` always stops the previous.
        # A reference of None means idle. The observer owns the pump task;
        # access it via `current_media_task` for back-compat.
        self._content_obs: ContentStreamObserver | None = None
        # Current InputClaim observer (call / voice memo). Shares the
        # CONTENT channel with `_content_obs` — FocusManager enforces
        # single-occupant, and starting a claim first stops any running
        # content stream (and vice versa). A ref of None means no claim.
        # Single-slot policy (Stage 2b, 2026-04-23): a second claim gets
        # `ClaimBusyError`; the interface_name used on FM is the literal
        # `"claim:active"` so the single-slot semantics are reflected
        # in focus-manager state too.
        self._claim_obs: ClaimObserver | None = None
        # Wall clock when the current claim latched. Used by the PTT
        # debounce in `on_ptt_start` — a press within 300ms of a
        # claim-start is treated as a client-side bounce / race of the
        # same tap and ignored. None when no claim is active.
        self._claim_started_at: float | None = None
        # Current DIALOG-channel Activity's interface_name (if any). Set by
        # `inject_turn`; cleared by `_release_dialog` called from
        # `_apply_side_effects` (natural end) or `interrupt()` (preemption).
        # The interface_name is the framework-internal handle used to
        # release via `fm.release(Channel.DIALOG, ...)`.
        self._dialog_interface_name: str | None = None
        # FIFO queue of inject_turn requests waiting to be said: a turn in
        # progress, no voice session, no client, a live claim, or an
        # earlier injected turn still playing (T1.44). Drained at turn
        # end and whenever what blocked it clears (`_drain_waiting`).
        # Preserved across `interrupt()` and `on_session_disconnected` so
        # reminders aren't lost when the user PTTs mid-reminder.
        self._injected_queue: list[_InjectedRequest] = []
        # Dedup key of the currently-firing injected turn (if any). Used
        # to drop a re-enqueue with the same key while it's in-flight.
        # Cleared by `_release_dialog`.
        self._current_injected_dedup_key: str | None = None
        # Proactive turns wait for a listener (T1.44). `listener_epoch`
        # reads the server live: the current client's epoch once its hello
        # is out, else None. Live, not cached: an app being started (boot,
        # a swap, a reload) is not current and misses presence calls.
        # Without a server (tests), `on_client_presence` drives
        # `_client_present`, and `_presence_epoch` counts departures.
        # Either way, a turn said to an epoch that is no longer the
        # listener was not heard.
        self._listener_epoch = listener_epoch
        self._client_present = client_present
        self._presence_epoch = 0
        # The request of the injected turn being said, and the one said
        # but not yet confirmed (played by the client, then a ping
        # answered: `confirm_client_received(epoch)`, the server's ping).
        # At most one of each; the next waiting turn fires only once the
        # unconfirmed one is settled. After a failed confirmation nothing
        # fires into that listener again (`_failed_epoch`).
        self._inflight: _InjectedRequest | None = None
        self._unconfirmed: _InjectedRequest | None = None
        self._confirm_task: asyncio.Task[None] | None = None
        self._confirm_client_received = confirm_client_received
        self._failed_epoch: int | None = None
        # The latest `device.hello` (listener epoch, monotonic receipt, data)
        # and when each listener was first seen: a turn cut by a link drop
        # waits up to `_HELLO_WAIT_S` for the reconnect's hello (T1.44).
        self._device_hello: tuple[int | None, float, dict[str, Any]] | None = None
        self._listener_first_seen: tuple[int, float] | None = None
        self._hello_wakeup: asyncio.TimerHandle | None = None
        self._settled_heard_check = False
        # Drains scheduled from inside FocusManager callbacks (a claim's
        # end), kept referenced until done.
        self._drain_tasks: set[asyncio.Task[None]] = set()
        self._closed = False
        # Content holds (2026-10-12, see `docs/decisions.md`). A press
        # holds the content stream for the turn and the turn's end
        # releases it (resume), after the client has played the answer:
        # `_turn_hold_release_task` is that pending release. No client for
        # `_CLIENT_ABSENT_GRACE_S` holds it too (`_client_absent`), until
        # a client is back; `_absence_task` is the pending grace.
        self._turn_hold_release_task: asyncio.Task[None] | None = None
        self._absence_task: asyncio.Task[None] | None = None
        self._client_absent = False
        # Monotonic time at which the client will have played all the
        # model audio sent so far (0: nothing queued). Every delta pushes
        # it by its duration; a press resets it (the client flushes its
        # buffer). The held content resumes once it has passed.
        self._client_playhead = 0.0
        # What the user said in the press that holds the content (the
        # provider's transcript, which can land after the turn ends), and
        # the event the pending resume waits on for it.
        self._press_transcript: str | None = None
        self._press_transcript_event = asyncio.Event()
        # A user turn whose stream started before its transcript arrived:
        # (turn_id, deadline). If the transcript then turns out to be only
        # stop words, that stream is stopped (`_overrule_late`).
        self._overrule_watch: tuple[str | None, float] | None = None
        self._overrule_task: asyncio.Task[None] | None = None
        # The coordinator's own view of the voice session: monotonic time
        # it went down (`on_session_disconnected`), None once the app has
        # connected it (`on_session_connected`). Not `provider.is_connected`
        # alone: that stays true on a socket the server closed (expiry, a
        # network drop) and turns true before the session is configured.
        # Down from construction unless the provider is already up. A press
        # without a session pauses the content when the session dropped
        # moments ago (a planned refresh), stops it in a real outage
        # (`on_ptt_rejected`); injects wait for it.
        self._session_down_since: float | None = (
            None if provider.is_connected else time.monotonic()
        )
        # The persona's "unavailable" clip (PCM16 mono 24 kHz), played when
        # the provider refuses a turn (`on_response_refused`); None: the
        # reconnect loop's double beep instead (T1.43).
        self._unavailable_sound = unavailable_sound

        self._current_turn: Turn | None = None
        self.response_cancelled: bool = False
        # Bound logger — rebound with turn= in on_ptt_start, reset on turn end.
        self._log: structlog.stdlib.BoundLogger = logger

    @property
    def current_media_task(self) -> asyncio.Task[None] | None:
        """Back-compat accessor — points at the pump task owned by the
        current `ContentStreamObserver`, or `None` when idle.
        """
        return self._content_obs.task if self._content_obs is not None else None

    @property
    def current_turn(self) -> Turn | None:
        """The turn in progress, or None when idle."""
        return self._current_turn

    @current_turn.setter
    def current_turn(self, turn: Turn | None) -> None:
        # Every path that ends a user turn clears it here (natural end,
        # too-short press, commit failure, interrupt, session drop, and any
        # path added later): that is what arms the resume of the content
        # the press held. Structural on purpose, so a new turn-dropping
        # path can't leave the music paused forever.
        prev = self._current_turn
        self._current_turn = turn
        if turn is not prev:
            self._wait_cue.disarm("turn_end" if turn is None else "new_turn")
        if turn is None and prev is not None and prev.source is TurnSource.USER:
            # A press still LISTENING was never committed: no transcript.
            self._arm_turn_hold_release(expect_transcript=prev.state is not TurnState.LISTENING)

    @property
    def _session_up(self) -> bool:
        """A voice session is connected and configured: what the
        coordinator sends reaches the model."""
        return self._session_down_since is None and self._provider.is_connected

    @property
    def session_down_s(self) -> float | None:
        """Seconds the voice session has been down: since it dropped, or
        since construction if it never came up (failed connects don't
        reset it). None while it is up. The app reads it to tell a short
        reconnect from a real outage when a press finds no session."""
        since = self._session_down_since
        return None if since is None else time.monotonic() - since

    def _content_is_running(self) -> bool:
        """True iff a content stream is currently playing (pump task live)."""
        obs = self._content_obs
        return obs is not None and obs.task is not None and not obs.task.done()

    def set_ui_strings(self, ui_strings: dict[str, str] | None) -> None:
        """Swap the persona-provided status labels at session start.

        `set_ui_strings` overlays the given mapping on top of the framework's
        English defaults, so missing keys fall through safely. Passing
        `None` resets to defaults (used when a persona has no ui_strings).
        Called by the Application on every session connect after the
        persona is resolved for the client's selected language.
        """
        self._status = {**self._status_baseline, **(ui_strings or {})}

    def _tid(self) -> str | None:
        """Short turn ID for explicit passing (factory tasks, etc.)."""
        return str(self.current_turn.id)[:8] if self.current_turn else None

    def _bind_turn(self) -> None:
        """Bind the current turn's short ID to the logger."""
        if self.current_turn is not None:
            self._log = logger.bind(turn=str(self.current_turn.id)[:8])
        else:
            self._log = logger

    # --- PTT lifecycle (from client) ---

    async def on_ptt_start(self) -> None:
        """User pressed PTT. Start a new turn or interrupt + restart.

        An active `InputClaim` (a call / voice memo) also counts as
        "something to interrupt" — press during a call means "end the
        call, I want to talk to the assistant again." Without this
        branch, pressing PTT during a claim would start a new LISTENING
        turn while the mic stayed latched to the skill handler, with no
        way to actually send audio to the LLM.

        Claim-start debounce: a PTT press within 300 ms of a claim
        latching is treated as a client-side bounce / race of the same
        tap that dispatched the tool call (especially with the PWA's
        keyboard-repeat-defeating logic). Dropped silently so grandpa
        doesn't hang up on himself the moment the call connects.
        """
        # First, before any await: a blip after the client's audio_clear
        # would play into the open mic (the walkie only holds inbound audio
        # on a press while model_speaking is true).
        self._wait_cue.disarm("press")
        active_turn = self.current_turn is not None and self.current_turn.state != TurnState.IDLE
        active_media = self._content_is_running()
        active_claim = self._claim_obs is not None
        prev_state = self.current_turn.state.value if self.current_turn else None

        if (
            active_claim
            and self._claim_started_at is not None
            and time.monotonic() - self._claim_started_at < 0.3
        ):
            await self._log.ainfo(
                "coord.ptt_start_debounced",
                since_claim_start_ms=int((time.monotonic() - self._claim_started_at) * 1000),
            )
            return

        # An injected turn the client had started playing when the user
        # presses was heard: the user is there and chose to talk. One it
        # hadn't started goes back to the queue (T1.44).
        await self._settle_by_press()

        # Pause what is playing (or parked) for this turn; the turn's end
        # resumes it unless the turn stops or replaces it (2026-10-12).
        # Before `interrupt()`: its speaker-flag clear must not race a
        # live pump.
        content_held = await self._hold_content(_HOLD_TURN)
        self._press_transcript = None
        self._press_transcript_event.clear()
        self._overrule_watch = None
        # A press empties the client's buffer (the firmware clears its ring
        # on press; `interrupt` sends audio_clear): nothing queued anymore.
        self._client_playhead = 0.0

        if active_turn or active_media or active_claim:
            await self.interrupt()

        # PTT during an active call (claim) = hangup only. The user tapped
        # to end the call — they did NOT intend to immediately start talking
        # to the assistant. A second PTT opens a fresh conversation.
        # Contrast with PTT during media (audiobook/radio): that DOES start
        # a listening turn because interrupting content is the expected gesture
        # for "I want to say something now."
        if active_claim and not active_turn and not active_media:
            await self._log.ainfo(
                "coord.ptt_claim_hangup",
                had_turn=active_turn,
                had_media=active_media,
            )
            # No turn follows: content the call parked comes back now.
            await self._release_content_hold(_HOLD_TURN)
            return

        self.current_turn = self._turn_factory.create(
            source=TurnSource.USER, initial_state=TurnState.LISTENING
        )
        self._bind_turn()
        await self._send_status(self._status["listening"])
        await self._log.ainfo(
            "coord.ptt_start",
            had_turn=active_turn,
            prev_state=prev_state,
            had_media=active_media,
            had_claim=active_claim,
            will_interrupt=active_turn or active_media or active_claim,
            content_held=content_held,
        )

    async def on_ptt_stop(self) -> None:
        """User released PTT. Commit the audio unless the press was too short or silent."""
        if self.current_turn is None:
            return
        frames = self.current_turn.user_audio_frames
        # Measured in audio, not chunks: clients chunk differently (the web
        # worklet sends 5.3 ms frames, the iOS app 20-100 ms, the ESP32 its
        # own size), so a chunk count means a different duration on each.
        audio_ms = self.current_turn.user_audio_bytes * 1000 // self._CLIENT_AUDIO_BYTES_PER_SECOND
        level = self.current_turn.user_audio_level
        levels = level.as_log()
        # Silence is transcribed as a Whisper hallucination ("Subtitulos ...
        # Amara.org") that the model then answers, so a silent press is
        # dropped like a tap. Threshold and reference levels: `press_level`.
        silent = audio_ms >= self._MIN_COMMIT_AUDIO_MS and level.is_silent
        if audio_ms < self._MIN_COMMIT_AUDIO_MS or silent:
            if silent:
                await self._log.ainfo(
                    "coord.press_silent",
                    audio_ms=audio_ms,
                    measured_ms=level.measured_ms,
                    threshold_dbfs=SILENT_PEAK_DBFS,
                    why=level.silent_why,
                    **levels,
                )
            await self._log.ainfo(
                "coord.ptt_stop",
                frames=frames,
                audio_ms=audio_ms,
                committed=False,
                reason="silent" if silent else "too_short",
                **levels,
            )
            await self._send_status(self._status["too_short"])
            # audio_clear tells the client to cancel its silence timer — without
            # it the thinking tone fires 400ms after ptt_stop and loops forever
            # because no audio or model_speaking:true ever follows this path.
            await self._send_audio_clear()
            if self._provider.is_connected:
                await self._provider.cancel_current_response()
            self.current_turn = None
            self._bind_turn()
            # No turn follows a dropped press: a proactive turn it put back
            # (or one waiting behind it) is due now (T1.44).
            await self._drain_waiting("press_dropped")
            return
        self.current_turn.state = TurnState.COMMITTING
        self.response_cancelled = False
        if self.current_turn.source is TurnSource.USER:
            self._wait_cue.arm("reply", WAIT_REPLY_S, self._log)
        await self._log.ainfo(
            "coord.ptt_stop", frames=frames, audio_ms=audio_ms, committed=True, **levels
        )
        await self._send_status(self._status["sent"])
        await self._tell_model_content_held()
        await self._provider.commit_and_request_response()

    async def on_user_audio_frame(self, pcm: bytes) -> None:
        """Mic frame from client. Forward via MicRouter on one of two paths:

        1. Normal PTT flow — forward iff we're in `LISTENING` and the
           provider is connected. This is the "talking to the assistant"
           path; MicRouter.dispatch routes to the voice provider.

        2. Active `InputClaim` — forward unconditionally. The client is
           in `skill_continuous` input mode and streams mic frames
           continuously; MicRouter.dispatch routes to the claim's
           `on_mic_frame` handler (the provider is suspended). Frames
           arriving before the claim has fully latched or after it's
           released fall through to the default handler (provider),
           which drops them silently while suspended. That's the
           stage-2 invariant the MicRouter was built for.
        """
        if self._mic_router.is_claimed:
            await self._mic_router.dispatch(pcm)
            return
        if (
            self.current_turn is not None
            and self.current_turn.state == TurnState.LISTENING
            and self._provider.is_connected
        ):
            await self._mic_router.dispatch(pcm)
            self.current_turn.user_audio_frames += 1
            self.current_turn.user_audio_bytes += len(pcm)
            self.current_turn.user_audio_level.feed(pcm)
            await self._log.adebug("coord.mic_fwd", bytes=len(pcm))
        elif self.current_turn is not None:
            await self._log.adebug(
                "coord.mic_dropped",
                reason=self.current_turn.state.value,
            )

    async def on_commit_failed(self) -> None:
        """OpenAI rejected the input buffer commit (too little audio)."""
        if self.current_turn is None:
            return
        await self._log.ainfo("coord.commit_failed")
        await self._send_status(self._status["too_short"])
        await self._send_audio_clear()
        self.current_turn = None
        self._bind_turn()
        await self._drain_waiting("press_dropped")

    async def on_response_refused(self, code: str) -> None:
        """The provider refused to answer this turn for the account (no
        credit, a spend limit; `code` is the provider's), and every turn
        after it will be refused too until someone acts. Without this a
        user turn hung in silence after the user spoke (T1.43).

        End the turn like a cut-off. Any response of it still live is
        cancelled, so a late `response.done` can't end the next press's
        turn. No drain: a queued proactive turn fired now would be refused
        the same way.

        A user turn then gets the persona's "unavailable" clip, or the
        double beep without one: the user is waiting on an answer. A
        proactive or completion turn gets no sound (nobody asked; a timer
        refused at 3 a.m. must not wake the user to say so) and no
        `audio_clear` (the tail of an earlier answer may still be
        playing). A proactive turn goes back to the head of the queue with
        its attempt given back (nothing was said, so no "say it again"
        note and no step toward the attempt cap); the next drain retries
        it, and it is said once the provider answers again.

        No turn, or one still LISTENING (it asked for nothing yet: the
        refusal is a late one for the turn it replaced): nothing to end;
        the provider's `session.response_refused` is the record.

        A press can land at any await here. Before the turn is detached it
        interrupts the turn itself (then this stops: the user is talking);
        after, it starts its own turn, which nothing below may touch."""
        turn = self.current_turn
        if turn is None or turn.state is TurnState.LISTENING:
            return
        # First, before any await: no waiting blip after the clip, and no
        # late audio of the refused response.
        self._wait_cue.disarm("refused")
        self.response_cancelled = True
        user = turn.source is TurnSource.USER
        sound = self._unavailable_sound
        log = self._log
        # Sync: nothing may run between the check above and this line.
        log.info(
            "coord.response_refused",
            code=code,
            state=turn.state.value,
            source=turn.source.value,
            sound="none" if not user else "clip" if sound is not None else "beep",
        )
        turn.pending_audio_streams.clear()
        turn.pending_play_sound = None
        turn.pending_input_claim = None
        # Cancelled while the turn is still current: it clears the input
        # buffer, which after the detach could be a new press's.
        if self._provider.is_connected:
            await self._provider.cancel_current_response()
        if self.current_turn is not turn:
            # A press took over during the cancel; its interrupt ended this
            # turn (and put a proactive one back). No sound into the mic.
            log.info("coord.response_refused_superseded", code=code)
            return
        # Detach, with no await until done: what a press starts from here
        # on is its own turn. The playhead is pushed by the sound first, so
        # the resume of what the press held (armed by the clear) waits for
        # it to play out, like any answer.
        pcm: bytes | None = None
        if user:
            pcm = sound if sound is not None else no_signal_tone_pcm()
            self._client_playhead = 0.0
            self._note_client_audio(len(pcm))
        cut = self._inflight if turn.source is TurnSource.INJECTED else None
        if cut is not None:
            self._inflight = None
        dialog = self._dialog_interface_name
        self._dialog_interface_name = None
        turn.state = TurnState.INTERRUPTED
        self.current_turn = None
        self._current_injected_dedup_key = None
        self._bind_turn()
        if cut is not None:
            cut.attempts = max(0, cut.attempts - 1)
            requeued = self._requeue_head(cut, why="refused")
            log.info(
                "coord.inject_turn_cut_off",
                reason="refused",
                dedup_key=cut.dedup_key,
                requeued=requeued,
            )
        if pcm is not None:
            # The audio_clear also ends the client's own "thinking" state;
            # the speaker flag must be down before the sound, or the walkie
            # drops it.
            await self._send_audio_clear()
            await self._force_release_unless_content()
            if self.current_turn is None:
                await self._send_audio(pcm)
            else:
                log.info("coord.response_refused_sound_skipped", code=code, reason="press")
        else:
            await self._force_release_unless_content()
        await self._emit_turn_summary(
            reason="refused", spawned_audio_stream=False, turn=turn, log=log
        )
        # After the sound: content an injected turn parked comes back
        # behind it in the client's queue, not over it. Only this turn's
        # DIALOG: an inject fired meanwhile holds its own.
        if dialog is not None:
            await self._focus_manager.release(Channel.DIALOG, dialog)
            await self._focus_manager.wait_drained()
        if self.current_turn is None:
            await self._send_status(self._status["ready"])

    # --- Provider events (fired by the VoiceProvider's receive loop) ---

    async def on_audio_delta(self, pcm: bytes) -> None:
        """Model audio chunk — forward to client unless the response is cancelled."""
        if self.response_cancelled:
            await self._log.adebug("coord.audio_dropped")
            return
        self._wait_cue.disarm("speech")
        self._enter_in_response_if_idle_between_rounds()
        if not self._speaking_state.is_speaking:
            owner = (
                _SOURCE_TO_OWNER[self.current_turn.source]
                if self.current_turn is not None
                else SpeakingOwner.USER
            )
            await self._speaking_state.acquire(owner)
            await self._send_status(self._status["responding"])
            await self._log.ainfo(
                "coord.audio_start",
                state=self.current_turn.state.value if self.current_turn else None,
                owner=owner.value,
            )
            if self._voice_limiter is not None:
                # A response starts clean: no cut left over from a cut-off one.
                self._voice_limiter.reset()
                self._voice_limiter.take_stats()
        if self._voice_limiter is not None:
            pcm = self._voice_limiter.process(pcm, self._voice_gain)
        said = self._inflight
        if said is not None and said.plays_at is None:
            # Where this turn's first audio lands on the client: behind
            # whatever it still has queued (T1.44: a press before then
            # means the user never heard it).
            said.plays_at = max(time.monotonic(), self._client_playhead)
        self._note_client_audio(len(pcm))
        if said is not None:
            said.last_audio_at = time.monotonic()
            said.playhead_end = self._client_playhead
        await self._send_audio(pcm)
        await self._log.adebug("coord.audio_fwd", bytes=len(pcm))

    async def on_audio_done(self) -> None:
        """OpenAI finished emitting audio for the current response."""
        voice = self._voice_limiter_done()
        if self.response_cancelled or not self._speaking_state.is_speaking:
            return
        await self._speaking_state.force_release()
        await self._log.ainfo("coord.audio_done", **voice)

    def _voice_limiter_done(self) -> dict[str, float]:
        """A response's audio ended: its voice-limiter cuts for the log,
        and a clean limiter for the next one (whoever holds the speaker
        flag then: a completion turn keeps it through the hand-over)."""
        if self._voice_limiter is None:
            return {}
        limited_ms, cut_db = self._voice_limiter.take_stats()
        self._voice_limiter.reset()
        return {"voice_limited_ms": limited_ms, "voice_cut_db": cut_db}

    async def on_tool_call(self, call_id: str, name: str, args: dict[str, Any]) -> None:
        """Model called a tool — dispatch, send output back, latch the result.

        Skill exceptions are caught here and turned into a structured error
        `tool_output` so the OpenAI session survives. Without this envelope a
        skill bug propagates to the receive loop, kills the session, and the
        user hears silence — see docs/triage.md T1.6.
        """
        if self.response_cancelled or self.current_turn is None:
            return
        self._enter_in_response_if_idle_between_rounds()
        turn = self.current_turn
        if turn.source is TurnSource.USER and not self._wait_cue.armed:
            self._wait_cue.arm("tool", WAIT_TOOL_S, self._log)

        no_wait = _NO_WAIT_TASK.set(asyncio.current_task())
        try:
            result = await self._dispatch_tool(name, args)
        except Exception as exc:
            await self._handle_tool_error(call_id, name, args, exc)
            return
        finally:
            _NO_WAIT_TASK.reset(no_wait)
        if self.current_turn is not turn or self.response_cancelled:
            # A press during a slow tool started a new turn: this result
            # belongs to the old one (critic, 2026-10-12). Attaching it would
            # play the old request's stream on the new turn.
            await self._log.ainfo(
                "coord.tool_result_stale", name=name, cancelled=self.response_cancelled
            )
            return
        await self._provider.send_tool_output(call_id, result.output)

        audio_stream = result.side_effect if isinstance(result.side_effect, AudioStream) else None
        has_audio_stream = audio_stream is not None
        self.current_turn.tool_calls += 1
        if self._inflight is not None and self.current_turn.source is TurnSource.INJECTED:
            self._inflight.ran_tool = True
        await self._log.ainfo(
            "coord.tool_dispatch",
            state=self.current_turn.state.value,
            name=name,
            has_audio_stream=has_audio_stream,
        )

        await self._send_dev_event(
            "tool_call",
            {
                "name": name,
                "args": args,
                "output": result.output,
                "has_audio_stream": has_audio_stream,
            },
        )

        if audio_stream is not None:
            self.current_turn.pending_audio_streams.append(audio_stream)
        elif isinstance(result.side_effect, CancelMedia):
            # Cancel the running stream immediately so it stops before the
            # model's confirmation speech plays. needs_follow_up=True lets the
            # model narrate the result (e.g. "Listo, pausé el libro").
            await self._stop_content_stream()
            self.current_turn.needs_follow_up = True
        elif isinstance(result.side_effect, SetVolume):
            # Forward the volume command to the client immediately. The model
            # says the confirmation ("Listo, el volumen está al X%") via the
            # follow-up response.
            await self._send_set_volume(result.side_effect.level)
            self.current_turn.needs_follow_up = True
        elif isinstance(result.side_effect, PlaySound):
            # Latch the chime; sent to the audio channel right after
            # request_response() so it queues ahead of model audio (FIFO).
            # Latest tool wins — overwrites any earlier pending PlaySound.
            self.current_turn.pending_play_sound = result.side_effect
            self.current_turn.needs_follow_up = True
        elif isinstance(result.side_effect, InputClaim):
            # Latch the claim for the terminal barrier. The claim latches
            # the mic + suspends the LLM provider, so the model's speech
            # for THIS turn must finish first — that's why we dispatch at
            # the barrier, same timing as AudioStream. Latest-wins: a
            # chained tool returning a second claim replaces the first;
            # the dispatch path only ever starts one.
            self.current_turn.pending_input_claim = result.side_effect
        else:
            # Tool calls without a side-effect that is dispatched serially.
            # If a future persona needs parallel dispatch (multiple I/O-heavy
            # tools in one response), collect them and asyncio.gather before
            # sending outputs. See docs/triage.md C2.
            self.current_turn.needs_follow_up = True

    async def _handle_tool_error(
        self,
        call_id: str,
        name: str,
        args: dict[str, Any],
        exc: BaseException,
    ) -> None:
        """Skill raised in `handle()`. Don't kill the session.

        Sends a structured error tool_output back to OpenAI so the model can
        verbalize an apology naturally instead of going silent. Sets
        `needs_follow_up=True` to make the model produce that audible
        acknowledgement on the next response round. Logs the full traceback
        with tool/args context for diagnosis. The receive loop never sees the
        exception — see docs/triage.md T1.6.
        """
        await self._log.aexception(
            "coord.tool_error",
            tool=name,
            args=args,
            exception_class=type(exc).__name__,
            tid=self._tid(),
        )
        error_output = json.dumps(
            {
                "error": "tool_failed",
                "tool": name,
                "message": (
                    "esta acción falló inesperadamente; "
                    "discúlpate brevemente con el usuario y ofrece otra alternativa"
                ),
            }
        )
        await self._provider.send_tool_output(call_id, error_output)
        if self.current_turn is not None:
            self.current_turn.tool_calls += 1
            self.current_turn.needs_follow_up = True
        await self._send_dev_event(
            "tool_error",
            {
                "name": name,
                "args": args,
                "exception_class": type(exc).__name__,
                "message": str(exc),
            },
        )

    async def on_response_done(self) -> None:
        """OpenAI finished a response. Decide if we need more rounds or barrier."""
        if self.response_cancelled or self.current_turn is None:
            return

        follow_up = self.current_turn.needs_follow_up
        pending_streams = len(self.current_turn.pending_audio_streams)
        self.current_turn.response_done_count += 1
        await self._log.ainfo(
            "coord.response_done",
            state=self.current_turn.state.value,
            follow_up=follow_up,
            pending_audio_streams=pending_streams,
        )

        if follow_up:
            self.current_turn.needs_follow_up = False
            self.current_turn.state = TurnState.AWAITING_NEXT_RESPONSE
            if self._provider.is_connected:
                self.response_cancelled = False
                await self._provider.request_response()
                # Latched PlaySound (e.g. news intro chime): send right after
                # request_response so the chime hits the WebSocket ahead of the
                # model's audio deltas (FIFO). Skipped if PTT raced and set
                # response_cancelled while we were waiting.
                pending_sound = self.current_turn.pending_play_sound
                if pending_sound is not None and not self.response_cancelled:
                    self._wait_cue.disarm("sound")
                    self.current_turn.pending_play_sound = None
                    self._note_client_audio(len(pending_sound.pcm))
                    await self._send_audio(pending_sound.pcm)
                    await self._log.ainfo(
                        "coord.play_sound_dispatched", bytes=len(pending_sound.pcm)
                    )
        else:
            await self._apply_side_effects()

    async def on_session_disconnected(self) -> None:
        """OpenAI session dropped — abort any live turn without cancelling OpenAI.

        Content is NOT stopped (2026-10-12): the provider reconnects on its
        own (planned every N minutes, or after `session_expired`) and the
        music must not cut out for it. A stream held by the aborted turn
        resumes, like after any turn that didn't stop it.

        Ordering: the turn's audio is flushed and the speaker flag cleared
        BEFORE content may come back (DIALOG release, hold release), so
        neither the flush nor the clear lands on resumed content. A
        content pump that is playing right now keeps its FACTORY flag.
        """
        self._wait_cue.disarm("session_down")
        had_media = self._content_is_running()
        was_speaking = self._speaking_state.is_speaking
        tid = self._tid()
        self._session_down_since = time.monotonic()

        # End any active claim with ERROR: a session disconnect during a
        # call isn't a natural close.
        claim = self._claim_obs
        if claim is not None:
            claim.set_end_reason(ClaimEndReason.ERROR)
            await self._end_input_claim(claim)

        await logger.ainfo(
            "coord.session_disconnected",
            turn=tid,
            had_media=had_media,
            was_speaking=was_speaking,
        )

        # An injected turn the drop cut short wasn't heard whole: it goes
        # back to the head of the queue and is said again once the
        # session is back (T1.44; it was lost before).
        cut_off = self._inflight
        self._inflight = None
        if self.current_turn is not None:
            self.current_turn.pending_audio_streams.clear()
            self.current_turn.pending_input_claim = None
            self.current_turn.state = TurnState.INTERRUPTED
            # The audio_clear below drops the unplayed answer: nothing for
            # the resume armed by the next line to wait for.
            self._client_playhead = 0.0
            self.current_turn = None
            # Defensive invariant — see matching pattern in `interrupt()`.
            self._current_injected_dedup_key = None
            self._bind_turn()
            await self._send_audio_clear()
        if cut_off is not None:
            requeued = self._requeue_head(cut_off, why="session_down")
            await logger.ainfo(
                "coord.inject_turn_cut_off",
                reason="session_down",
                dedup_key=cut_off.dedup_key,
                requeued=requeued,
            )
        await self._force_release_unless_content()
        # Release DIALOG so FM's stacks don't carry orphan activities
        # across the disconnect (content an injected turn parked comes
        # back). A stream the aborted user turn held resumes through the
        # release armed when `current_turn` was cleared above.
        await self._release_dialog()

    # --- Interrupt: the atomic barrier ---

    async def interrupt(self) -> None:
        """Raise the interrupt barrier. Atomic 6-step sequence — see
        `docs/turns.md#3-interrupt`. Order matters.

        Ends the turn, not the content: a content stream is not stopped
        here (2026-10-12). A press holds it first (`on_ptt_start`), so
        its pump is already dead when step 4 clears the speaker flag.
        """
        self._wait_cue.disarm("interrupt")
        prev_state = self.current_turn.state.value if self.current_turn else None
        has_media = self._content_is_running()
        has_response = self.current_turn is not None and self.current_turn.state in (
            TurnState.COMMITTING,
            TurnState.IN_RESPONSE,
            TurnState.AWAITING_NEXT_RESPONSE,
        )
        will_cancel = has_response and self._provider.is_connected
        # A press never committed left its audio in the model's input
        # buffer; the next commit would carry it ahead of the new words.
        will_clear_input = (
            self.current_turn is not None
            and self.current_turn.state is TurnState.LISTENING
            and self._provider.is_connected
        )
        pending = len(self.current_turn.pending_audio_streams) if self.current_turn else 0

        await self._log.ainfo(
            "coord.interrupt",
            prev_state=prev_state,
            has_media=has_media,
            will_cancel=will_cancel,
            will_clear_input=will_clear_input,
            pending_audio_streams=pending,
        )

        # 1. Drop flag FIRST
        self.response_cancelled = True
        # 2. Drop pending audio streams + any latched PlaySound chime +
        #    any latched InputClaim (tool returned a claim but interrupt
        #    fires before the terminal barrier — claim never starts).
        #    Skill's on_claim_end doesn't fire here because from the
        #    skill's perspective the interrupt-at-tool-dispatch is the
        #    same as the tool never having succeeded.
        if self.current_turn is not None:
            self.current_turn.pending_audio_streams.clear()
            self.current_turn.pending_play_sound = None
            self.current_turn.pending_input_claim = None
        # 3. End what this turn owned: a claim, an injected turn's DIALOG
        #    Activity (so FM's stacks stay consistent with the
        #    coordinator's view). The content stream is NOT stopped: a
        #    press held it before calling us (its pump is dead, so step 4
        #    can't race `_factory_send_audio`), and other callers (reset,
        #    shutdown) leave it to the FocusManager. Content the claim or
        #    the DIALOG parked gets FOREGROUND back and stays held.
        # End any active InputClaim with USER_PTT reason (grandpa held
        # PTT during a call / voice memo — skill knows this wasn't a
        # natural close). The observer's cleanup calls `provider.resume()`
        # so the subsequent normal PTT flow works. Idempotent: no-op if
        # no claim is active.
        claim = self._claim_obs
        if claim is not None:
            claim.set_end_reason(ClaimEndReason.USER_PTT)
            await self._end_input_claim(claim)
        await self._release_dialog()
        # 4. Flush client-side audio queue + clear model-speaking state
        await self._send_audio_clear()
        self._client_playhead = 0.0
        await self._force_release_unless_content()
        # 5. Cancel the in-flight response (only if one could exist), or
        #    clear the audio of a press that was never committed (the same
        #    call: response.cancel + input_audio_buffer.clear).
        if will_cancel or will_clear_input:
            await self._provider.cancel_current_response()
        # 6. Mark current turn as interrupted, emit summary, clear ref
        if self.current_turn is not None:
            self.current_turn.state = TurnState.INTERRUPTED
            await self._emit_turn_summary(reason="interrupted", spawned_audio_stream=False)
        self.current_turn = None
        # Invariant with `_release_dialog` (called above) but clear defensively
        # in case a future code path interrupts without going through it.
        self._current_injected_dedup_key = None
        # An injected turn still attached here was cut short by something
        # other than a press or a disconnect (those settle it first: a
        # reset, a shutdown): not heard whole, so it goes back to the head
        # of the queue (T1.44).
        cut = self._inflight
        self._inflight = None
        self._bind_turn()
        if cut is not None:
            requeued = self._requeue_head(cut, why="interrupt")
            await logger.ainfo(
                "coord.inject_turn_cut_off",
                reason="interrupt",
                dedup_key=cut.dedup_key,
                requeued=requeued,
            )

    # --- Internal ---

    def _enter_in_response_if_idle_between_rounds(self) -> None:
        """Transition to IN_RESPONSE from the waiting states."""
        if self.current_turn is None:
            return
        if self.current_turn.state in (
            TurnState.COMMITTING,
            TurnState.AWAITING_NEXT_RESPONSE,
        ):
            self.current_turn.state = TurnState.IN_RESPONSE

    async def _apply_side_effects(self) -> None:
        """Invoke the pending side effects at the terminal barrier.

        Clears `current_turn` BEFORE spawning the content stream so the
        stream's natural-completion path (which may fire a synthetic-turn
        announcement) doesn't race with our own turn-cleanup awaits.

        Split into two phases: (1) tear down the ending turn; (2) dispatch
        the post-turn sequence (preempt / content / queue drain). The
        dispatch branch count grows with future stages (1d.2 adds a TTL
        expiry branch; Stage 2 adds `InputClaim` cleanup), so keeping the
        decision in its own method keeps this one focused on cleanup.
        """
        self._wait_cue.disarm("turn_end")
        if self.current_turn is None:
            return

        streams = self.current_turn.pending_audio_streams
        claim = self.current_turn.pending_input_claim
        turn_id = self._tid()
        said = self._inflight if self.current_turn.source is TurnSource.INJECTED else None
        self.current_turn.state = TurnState.APPLYING_FACTORIES

        # What the user said overrules the model's media call when it was
        # only stop words: 2026-10-12 08:09 and 08:11, "Pausa la música"
        # (transcribed right) made the model call music_control(resume);
        # the paused stream was stopped and the resume started it again.
        # Err toward silence, as for the paused stream itself (T1.30).
        if streams and self.current_turn.source is TurnSource.USER:
            heard = self._press_transcript
            if heard is not None and self._said_stop(heard):
                await self._log.ainfo(
                    "coord.streams_overruled",
                    reason="stop_words",
                    heard=heard,
                    dropped=len(streams),
                )
                streams = []
            elif heard is None:
                loop = asyncio.get_running_loop()
                self._overrule_watch = (turn_id, loop.time() + self._OVERRULE_WINDOW_S)

        if len(streams) > 1:
            await self._log.ainfo(
                "coord.audio_streams_superseded",
                dropped=len(streams) - 1,
            )

        # A content stream that isn't playing (held by the press, parked by
        # an injected turn's DIALOG) stays stopped until the dispatch below
        # has decided what plays next. Without this hold the DIALOG release
        # or the press's armed resume could start it for a tick before a
        # new stream replaces it (on Spotify, a real play command).
        held = self._content_obs
        if held is not None and (not held.is_live or held.is_playing):
            held = None
        if held is not None:
            await held.hold(_HOLD_DISPATCH)
        try:
            # Tear down the parent turn fully before spawning the content
            # stream. Otherwise the stream's natural-completion callback can
            # fire during one of these awaits and see `current_turn != None`,
            # falsely concluding a new turn started.
            await self._emit_turn_summary(
                reason="ended",
                spawned_audio_stream=bool(streams),
            )
            await self._log.ainfo("coord.turn_ended")
            # Release any DIALOG Activity this turn held (injected turn
            # finishing normally). Content Activities are released by
            # `_stop_content_stream` which the caller path reaches separately.
            await self._release_dialog()
            # Clearing a user turn arms the resume of what its press held
            # (see the `current_turn` setter); it fires once the client has
            # played the answer.
            self.current_turn = None
            # Clear the in-flight dedup key alongside `current_turn` (defensive
            # — `_release_dialog` also clears it, but coupling the clear to the
            # turn-clear makes the invariant robust against future code paths
            # that might end a turn without going through _release_dialog).
            self._current_injected_dedup_key = None
            # An injected turn that ended normally is said, not yet heard:
            # it is confirmed once the client has played it (T1.44). Set
            # before `_dispatch_post_turn`, which then leaves the queue to
            # the confirmation.
            if said is not None and self._inflight is said:
                self._inflight = None
                said.sent_whole = True
                self._begin_confirm(said)
            self._bind_turn()
            await self._send_status(self._status["ready"])

            if streams and self._content_obs is not None:
                # The user asked for something new: what played before
                # doesn't come back, whichever branch wins below (a PREEMPT
                # reminder may drop the new stream too).
                await self._stop_content_stream()
            await self._dispatch_post_turn(streams, claim, turn_id)
            if self._unconfirmed is not None and self._injected_queue:
                # The next proactive turn fires only once this one has
                # played: what this one parked must not play in between
                # (a stream restarted then paused again, its position skipped).
                # Released when the confirmation settles (T1.44).
                await self._hold_content(_HOLD_INJECT_QUEUE)
        finally:
            if held is not None:
                await held.release_hold(_HOLD_DISPATCH)

    async def _dispatch_post_turn(
        self,
        streams: list[AudioStream],
        claim: InputClaim | None,
        turn_id: str | None,
    ) -> None:
        """Decide what happens after a turn ends.

        Mutually-exclusive branches in priority order:

        1. **PREEMPT over content/claim** — if the queue has a PREEMPT
           entry and this turn spawned content OR latched a claim, fire
           the PREEMPT and drop both. PREEMPT callers accept the tradeoff
           of dropping user-requested work (audiobook, voice memo,
           incoming call) to surface a time-critical event (fire alarm
           or equivalent). NORMAL / BLOCK_BEHIND_COMMS entries ahead of
           it keep their place. A dropped claim fires its own
           `on_claim_end(PREEMPTED)` so skills see the same lifecycle
           they would on mid-flight preemption.
        2. **BLOCK_BEHIND_COMMS over content (only)** — if the queue has
           a BLOCK_BEHIND_COMMS entry and this turn spawned a content
           stream but did NOT latch a claim, fire the alert and drop the
           stream. If a claim is pending, BLOCK_BEHIND_COMMS waits —
           that's the whole point of the tier, respect live calls.
        3. **Claim wins over streams** — a tool that latched the mic
           takes priority over a tool that also requested audio playback
           (rare — typically one tool returns one side-effect). Latest
           tool wins anyway, but we'd rather start the claim than play
           audio into a mic the skill wanted captured.
        4. **Content wins** — no claim, no PREEMPT/BLOCK_BEHIND_COMMS
           drain: start the pending stream.
        5. **Quiet moment** — nothing pending: drain the head of the
           queue (FIFO, any priority).

        The queue drains here only if a turn could be heard now (T1.44:
        a client is present, the session is up, no injected turn still
        awaits its confirmation); otherwise branches 1, 2 and 5 leave it
        to `_drain_waiting`, run when that clears. Expired entries are
        resolved EXPIRED as they are reached.
        """
        can_drain = self._can_fire()
        has_streams = bool(streams)
        has_claim = claim is not None
        has_foreground_work = has_streams or has_claim
        request = (
            self._pop_first_live(InjectPriority.PREEMPT)
            if has_foreground_work and can_drain
            else None
        )
        if request is not None:
            await self._log.ainfo(
                "coord.inject_turn_preempted_content",
                remaining=len(self._injected_queue),
                dedup_key=request.dedup_key,
                dropped_streams=len(streams),
                dropped_claim=claim is not None,
            )
            # Fire the dropped claim's `on_claim_end(PREEMPTED)` so skills
            # see the lifecycle callback even when the claim never started.
            # Preserves the invariant "every InputClaim returned gets one
            # on_claim_end call." Skill callback raising is isolated.
            if claim is not None and claim.on_claim_end is not None:
                try:
                    await claim.on_claim_end(ClaimEndReason.PREEMPTED)
                except Exception:
                    await logger.aexception(
                        "coord.dropped_claim_on_end_raised",
                    )
            await self._fire(request)
            return
        # BLOCK_BEHIND_COMMS: preempts streams but respects claims. If
        # there's a pending claim, the alert stays queued — drains at
        # the claim's end (`_drain_waiting("claim_ended")`) or the next
        # quiet turn end.
        if has_streams and not has_claim and can_drain:
            request = self._pop_first_live(InjectPriority.BLOCK_BEHIND_COMMS)
            if request is not None:
                await self._log.ainfo(
                    "coord.inject_turn_preempted_content",
                    remaining=len(self._injected_queue),
                    dedup_key=request.dedup_key,
                    priority=request.priority.value,
                    dropped_streams=len(streams),
                    dropped_claim=False,
                )
                await self._fire(request)
                return
        if claim is not None:
            # Claim wins over streams: a mic latch is more authoritative
            # than audio playback in the same turn (rare — most skills
            # return one side-effect — but if a tool somehow returns
            # both, we start the claim and drop the stream silently).
            try:
                await self.start_input_claim(claim)
            except ClaimBusyError:
                # Defensive: a prior claim is still active when a new
                # tool tried to latch one. Skills should guard against
                # this themselves, but the coordinator cannot let this
                # propagate and crash the turn. Surface to the skill
                # via `on_claim_end(ERROR)` so its cleanup runs and the
                # user sees a coherent outcome.
                await logger.awarning(
                    "coord.claim_rejected_busy",
                    reason="existing_claim_active",
                )
                if claim.on_claim_end is not None:
                    try:
                        await claim.on_claim_end(ClaimEndReason.ERROR)
                    except Exception:
                        await logger.aexception(
                            "coord.claim_rejected_on_end_raised",
                        )
            return
        if streams:
            await self._start_content_stream(streams[-1], turn_id)
            return
        await self._drain_waiting("turn_end")

    def _pop_first_live(self, priority: InjectPriority) -> _InjectedRequest | None:
        """Pop the first queued request of `priority` that hasn't expired,
        resolving any expired one met on the way."""
        while (index := self._find_first_with_priority(priority)) is not None:
            request = self._injected_queue.pop(index)
            if not self._expire_if_due(request, where="dequeue"):
                return request
        return None

    def _find_first_with_priority(self, priority: InjectPriority) -> int | None:
        """Return the index of the first queue entry with the given
        priority, or None if none exist. Used by `_dispatch_post_turn`
        to decide whether to drain a priority-specific branch
        (PREEMPT-over-all-foreground, BLOCK_BEHIND_COMMS-over-content)."""
        for i, req in enumerate(self._injected_queue):
            if req.priority is priority:
                return i
        return None

    async def _emit_turn_summary(
        self,
        *,
        reason: str,
        spawned_audio_stream: bool,
        turn: Turn | None = None,
        log: structlog.stdlib.BoundLogger | None = None,
    ) -> None:
        """One-line summary at end-of-turn. Useful for grep + per-turn timing.
        `turn` and `log` (its bound logger) default to the current turn's;
        passed for a turn already detached."""
        turn = turn if turn is not None else self.current_turn
        if turn is None:
            return
        elapsed_ms = int((time.monotonic() - turn.started_at) * 1000)
        await (log if log is not None else self._log).ainfo(
            "coord.turn_summary",
            reason=reason,
            elapsed_ms=elapsed_ms,
            tool_calls=turn.tool_calls,
            response_done_count=turn.response_done_count,
            spawned_audio_stream=spawned_audio_stream,
            user_audio_frames=turn.user_audio_frames,
            user_audio_ms=turn.user_audio_bytes * 1000 // self._CLIENT_AUDIO_BYTES_PER_SECOND,
        )

    async def _start_content_stream(self, stream: AudioStream, turn_id: str | None) -> None:
        """Spawn a pump for `stream` via a fresh `ContentStreamObserver`.

        Any previously-running content stream is stopped first. Routes
        through `FocusManager`: constructs an Activity on the CONTENT
        channel and acquires; the actor delivers FOREGROUND to the
        observer, which spawns the pump task. `wait_drained()` blocks
        until FOREGROUND has been fully processed, so
        `current_media_task` is non-None immediately on return
        (synchronous-looking semantics preserved for callers).

        SpeakingState acquires FACTORY on the first chunk and releases
        it when the stream ends naturally, unless
        `_maybe_fire_completion_prompt` transfers ownership to
        COMPLETION (synthetic audiobook-end turn).
        """
        await self._stop_content_stream()
        interface_name = f"turn.content.{turn_id or 'unknown'}"
        # Boxed so the async closures below can mutate it (Python has no
        # plain `nonlocal` for coroutines closed-over by multiple callables).
        owns_speaking = [False]

        async def _factory_send_audio(chunk: bytes) -> None:
            # Acquire FACTORY speaker lazily on the first chunk, and again
            # on the first chunk after a resume (the press or hold that
            # paused the pump cleared the flag). If another owner already
            # holds the flag (unlikely but possible if the stream starts
            # while the model is still finishing its round), defer to
            # them: the chunk still forwards, we just don't take the flag.
            if not self._speaking_state.is_speaking:
                await self._speaking_state.acquire(SpeakingOwner.FACTORY)
                owns_speaking[0] = True
            await self._send_audio(chunk)

        async def _on_eof() -> None:
            # First, before any other await: what cancels this pump (see
            # `_announce_stream_ended`) can land on the log line too.
            await self._announce_stream_ended(obs, "natural")
            await logger.ainfo(
                "coord.audio_stream_ended",
                turn=turn_id,
                interface=interface_name,
                cancelled=False,
            )
            transferred = await self._maybe_fire_completion_prompt(stream, turn_id)
            if transferred:
                # Ownership moved FACTORY -> COMPLETION; don't release here.
                # The synthetic turn's `on_audio_done` clears COMPLETION.
                owns_speaking[0] = False
            elif owns_speaking[0]:
                await self._speaking_state.release(SpeakingOwner.FACTORY)
                owns_speaking[0] = False

        async def _on_resume() -> None:
            # A held or parked stream plays again (`factory()` called anew).
            await logger.ainfo(
                "coord.content_resumed",
                turn=turn_id,
                interface=interface_name,
            )
            await self._announce_stream_started(obs)

        async def _on_pause(stopped: bool) -> None:
            # An injected turn or a claim took the speaker from a playing
            # stream (focus, not a hold): paused if it may come back,
            # stopped if it was evicted. Clients see either as ended (and a
            # resumed one as started again), as for a press: without this
            # the walkie was still told the book played, and the recorder
            # filed the reminder's voice under the stream.
            await logger.ainfo(
                "coord.content_paused",
                turn=turn_id,
                interface=interface_name,
                reason="focus",
                stopped=stopped,
            )
            await self._announce_stream_ended(obs, "interrupted")

        obs = ContentStreamObserver(
            interface_name=interface_name,
            stream=stream,
            send_audio=_factory_send_audio,
            on_eof=_on_eof,
            on_resume=_on_resume,
            on_pause=_on_pause,
            level_memory=self._level_memory,
        )
        # Set the local cache BEFORE acquire — the actor may deliver
        # FOREGROUND before wait_drained returns if the mailbox is busy,
        # and downstream callbacks might query `current_media_task`.
        self._content_obs = obs
        if self._client_absent:
            # Nobody is listening (a stream started by an injected or
            # completion turn while the client is away): start held, so
            # FOREGROUND doesn't spawn the pump; a client coming back
            # releases it.
            await obs.hold(_HOLD_NO_CLIENT)
            await logger.ainfo(
                "coord.content_held",
                reason=_HOLD_NO_CLIENT,
                interface=interface_name,
                was_playing=False,
            )

        # `AudioStream.content_type` defaults to NONMIXABLE (right for
        # spoken content — audiobooks, radio, news). A skill shipping
        # MIXABLE content (background music, ambient) sets it on the
        # stream; the FocusManager then delivers BACKGROUND/MAY_DUCK on
        # preemption (not NONE/MUST_STOP) and the observer's gain
        # envelope ramps down instead of hard-pausing.
        #
        # Patience: skill override wins; otherwise derive from
        # content_type. MIXABLE defaults to 5 min so the duck envelope
        # has room to work; NONMIXABLE defaults to 0 (evict on
        # preempt). Skills that want pause/resume for their
        # NONMIXABLE stream (audiobooks: a call parks the book for
        # ~30 min, then resumes on hangup) set `stream.patience`
        # explicitly.
        if stream.patience is not None:
            patience = stream.patience
        elif stream.content_type is ContentType.MIXABLE:
            patience = timedelta(minutes=5)
        else:
            patience = timedelta(0)
        activity = Activity(
            channel=Channel.CONTENT,
            interface_name=interface_name,
            content_type=stream.content_type,
            observer=obs,
            patience=patience,
        )
        await logger.ainfo(
            "coord.audio_stream_started",
            turn=turn_id,
            interface=interface_name,
        )
        await self._focus_manager.acquire(activity)
        # Wait for the actor to process the Acquire event → deliver
        # FOREGROUND to the observer → spawn the pump task. After this,
        # `obs.task is not None` and the stream is actually running.
        await self._focus_manager.wait_drained()
        # One that failed at once is already over: a start after its end
        # would leave the client with a stream that never stops.
        if not obs.finished:
            await self._announce_stream_started(obs)

    async def _stop_content_stream(self) -> None:
        """Cancel any running content-stream observer. Idempotent.

        Routes through `FocusManager`: releases the CONTENT-channel
        Activity; the actor delivers NONE/MUST_STOP to the observer,
        which cancels the pump task and awaits its cleanup.
        `wait_drained()` blocks until that whole chain completes, so
        by the time we return the pump is fully dead — preserving
        `interrupt()`'s strict ordering guarantee (pump gone before
        `force_release` runs, per the 1a fix).
        """
        obs = self._content_obs
        if obs is None:
            return
        if not obs.finished:
            # Playing, held or parked: either way it ends here. (A stream
            # that finished on its own already logged its end.)
            await logger.ainfo(
                "coord.audio_stream_ended",
                interface=obs.interface_name,
                cancelled=True,
                was_playing=obs.is_playing,
                holds=sorted(obs.holds),
            )
        await self._announce_stream_ended(obs, "interrupted")
        self._content_obs = None
        await self._focus_manager.release(Channel.CONTENT, obs.interface_name)
        await self._focus_manager.wait_drained()

    # --- Content holds: pause and resume (2026-10-12) ---
    #
    # A press pauses the content stream for the turn and the turn's end
    # resumes it, unless the turn stopped it (CancelMedia) or replaced it
    # (a new AudioStream). No client for a few seconds pauses it until a
    # client is back. See `ContentStreamObserver.hold` and the
    # 2026-10-12 ADR in docs/decisions.md.

    async def _hold_content(self, reason: str) -> bool:
        """Hold the current content stream for `reason`. Returns True iff
        there is a live stream (playing, or parked to come back later),
        now held. A playing pump is cancelled before this returns, so a
        later `force_release` can't race its `_factory_send_audio`."""
        if reason == _HOLD_TURN:
            # A new press supersedes the previous turn's pending resume.
            self._cancel_turn_hold_release()
        obs = self._content_obs
        if obs is None or not obs.is_live:
            return False
        was_playing = await obs.hold(reason)
        # The speaker flag is left alone: a press clears it in `interrupt()`
        # AFTER audio_clear (the firmware drops in-flight audio until
        # model_speaking=false; clearing first let music play over the
        # user). The no-client path clears it itself.
        # Clients see a paused stream as ended ("interrupted", as a press
        # always sent) and a resumed one as started again, same stream_id.
        await self._announce_stream_ended(obs, "interrupted")
        await logger.ainfo(
            "coord.content_held",
            reason=reason,
            interface=obs.interface_name,
            was_playing=was_playing,
            holds=sorted(obs.holds),
        )
        return True

    async def _release_content_hold(self, reason: str) -> None:
        """Drop the `reason` hold now. The stream resumes (its factory is
        called again) when no other hold is left and focus allows it."""
        if reason == _HOLD_TURN:
            self._cancel_turn_hold_release()
        obs = self._content_obs
        if obs is None or reason not in obs.holds:
            return
        if obs.holds == {reason} and obs.held_for_s > self._PARKED_STOP_AFTER_S:
            # Parked too long (a walkie off overnight, a turn that never
            # ended): stop it rather than start it out of the blue.
            await logger.ainfo(
                "coord.content_stopped",
                reason="parked_too_long",
                hold=reason,
                interface=obs.interface_name,
                held_s=int(obs.held_for_s),
            )
            await self._stop_content_stream()
            return
        resumed = await obs.release_hold(reason)
        await logger.ainfo(
            "coord.content_released",
            reason=reason,
            interface=obs.interface_name,
            resumed=resumed,
            holds=sorted(obs.holds),
            live=obs.is_live,
        )

    # Longest wait for the client to finish the answer before resuming.
    # The estimate is ours, not the client's; a stuck estimate must not
    # keep the music paused.
    _RESUME_WAIT_CAP_S: ClassVar[float] = 15.0

    # How long the resume waits for the press's transcript once the
    # answer has played (it usually lands while the answer plays).
    _TRANSCRIPT_WAIT_S: ClassVar[float] = 1.5

    def _arm_turn_hold_release(self, *, expect_transcript: bool) -> None:
        """A user turn just ended: resume what its press held once the
        client has played the answer. Content started at once would queue
        behind the answer in the client's buffer; the next press flushes
        that buffer, and an audiobook counts flushed audio as heard.
        Waiting also spares a pause/play round trip when the user presses
        again during the answer (the press cancels this release)."""
        obs = self._content_obs
        if obs is None or _HOLD_TURN not in obs.holds:
            return
        self._cancel_turn_hold_release()
        self._turn_hold_release_task = asyncio.get_running_loop().create_task(
            self._release_turn_hold_when_played(expect_transcript=expect_transcript),
            name="coord.content_resume",
        )

    async def _release_turn_hold_when_played(self, *, expect_transcript: bool) -> None:
        delay = min(self._client_playhead_remaining_s(), self._RESUME_WAIT_CAP_S)
        if delay > 0:
            obs = self._content_obs
            await logger.ainfo(
                "coord.content_resume_scheduled",
                interface=obs.interface_name if obs is not None else None,
                delay_ms=int(delay * 1000),
            )
            await asyncio.sleep(delay)
        if expect_transcript and self._press_transcript is None:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(self._TRANSCRIPT_WAIT_S):
                    await self._press_transcript_event.wait()
        # Detach first: `_release_content_hold` cancels a pending release
        # task, and that must not be this one.
        if self._turn_hold_release_task is asyncio.current_task():
            self._turn_hold_release_task = None
        turn = self._current_turn
        if turn is not None and turn.source is TurnSource.USER:
            return  # a new press holds it for its own turn
        obs = self._content_obs
        if obs is None or _HOLD_TURN not in obs.holds:
            return  # stopped or replaced during the turn: nothing to resume
        heard = self._press_transcript
        if heard is not None and self._said_stop(heard):
            # The user asked to stop and the model didn't (or the stop tool
            # missed): err toward silence. A blind user can't see why
            # music came back against what they said.
            await logger.ainfo(
                "coord.content_stopped",
                reason="stop_words",
                interface=obs.interface_name,
                heard=heard,
            )
            await self._stop_content_stream()
            return
        await self._release_content_hold(_HOLD_TURN)

    def on_user_transcript(self, text: str) -> None:
        """The provider transcribed what the user said in a press. Kept
        for the pending resume of the content that press held, and checked
        against a stream the press's turn already started."""
        self._press_transcript = text
        self._press_transcript_event.set()
        watch, self._overrule_watch = self._overrule_watch, None
        if watch is not None and self._said_stop(text):
            loop = asyncio.get_running_loop()
            if loop.time() <= watch[1]:
                self._overrule_task = loop.create_task(
                    self._overrule_late(watch[0], text), name="coord.overrule"
                )

    # How long after a turn starts a stream its late transcript can still
    # stop it ("pausa" heard after the model already called resume).
    _OVERRULE_WINDOW_S: ClassVar[float] = 3.0

    async def _overrule_late(self, turn_id: str | None, heard: str) -> None:
        obs = self._content_obs
        if obs is None or obs.interface_name != f"turn.content.{turn_id or 'unknown'}":
            return  # that stream already ended or was replaced
        await logger.ainfo(
            "coord.streams_overruled",
            reason="stop_words",
            heard=heard,
            late=True,
            interface=obs.interface_name,
        )
        await self._stop_content_stream()

    @staticmethod
    def _words(text: str) -> list[str]:
        """Lowercase words with accents dropped ("Apágalo" -> "apagalo")."""
        decomposed = unicodedata.normalize("NFD", text.lower())
        plain = "".join(c for c in decomposed if not unicodedata.combining(c))
        return re.findall(r"[a-z0-9]+", plain)

    def _said_stop(self, text: str) -> bool:
        """True iff the words are only the persona's stop and filler words,
        with at least one stop word ("para", "ya basta", "apaga la música
        por favor"). Anything else ("sube el volumen", "para qué sirve")
        is left to the model."""
        words = self._words(text)
        stop = set(self._words(self._status["content_stop_words"]))
        filler = set(self._words(self._status["content_filler_words"]))
        return (
            bool(words)
            and all(w in stop or w in filler for w in words)
            and any(w in stop for w in words)
        )

    def _note_client_audio(self, nbytes: int) -> None:
        """Model audio going to the client: push the playhead."""
        now = time.monotonic()
        self._client_playhead = (
            max(self._client_playhead, now) + nbytes / self._CLIENT_AUDIO_BYTES_PER_SECOND
        )

    def _client_playhead_remaining_s(self) -> float:
        """Seconds until the client has played the model audio sent so far."""
        if self._client_playhead <= 0:
            return 0.0
        safety_s = self._PLAYBACK_DRAIN_SAFETY_MS / 1000
        return self._client_playhead + safety_s - time.monotonic()

    def _cancel_turn_hold_release(self) -> None:
        task = self._turn_hold_release_task
        self._turn_hold_release_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    async def _announce_stream_started(self, obs: ContentStreamObserver) -> None:
        if obs.announced:
            return
        obs.announced = True
        await self._send_stream_started(
            obs.interface_name, obs.stream.label, obs.stream.preroll_ms
        )

    async def _announce_stream_ended(self, obs: ContentStreamObserver, reason: str) -> None:
        if not obs.announced:
            return
        obs.announced = False
        # Sent even if this is cancelled: a stream that ends by narrating
        # ("no pude poner el libro") has its pump cancelled by that very
        # turn, in the middle of this. The client then believed the stream
        # played on, and his phone held back a call for it (2026-12-13).
        sent = asyncio.ensure_future(self._send_stream_ended(obs.interface_name, reason))
        self._end_notices.add(sent)
        sent.add_done_callback(self._end_notices.discard)
        await asyncio.shield(sent)

    async def _force_release_unless_content(self) -> None:
        """Clear the speaker flag, unless a content pump is playing and
        owns it (a turn being torn down must not mark playing music as
        silent)."""
        if self._speaking_state.owner is SpeakingOwner.FACTORY and self._content_is_running():
            return
        await self._speaking_state.force_release()

    async def _tell_model_content_held(self) -> None:
        """Tell the model, just ahead of the user's words (called right
        before the commit, so a dropped press leaves no stale note), that
        what was playing is paused for this turn and comes back after its
        reply. Without it the model says "now X is playing" over silence,
        or answers "it's already paused" to "pausa" without calling the
        stop tool, and the music comes back. Text is the persona's
        `content_held` string (English default), `{label}` the stream's
        label. No-op unless the press holds a live stream."""
        obs = self._content_obs
        if (
            obs is None
            or not obs.is_live
            or _HOLD_TURN not in obs.holds
            or not self._provider.is_connected
        ):
            return
        label = obs.stream.label
        text = self._status["content_held"].replace("{label}", f" ({label})" if label else "")
        await self._provider.send_conversation_message(text)
        await self._log.ainfo("coord.content_held_note", interface=obs.interface_name)

    # --- Client presence (2026-10-12) ---

    # How long without a client before content is paused. Long enough to
    # ride out an eviction by a reloading client or a quick Wi-Fi blip
    # without a stop/start (a radio restart, a Spotify round trip); short
    # next to the ~20 s it takes to notice a dead Wi-Fi link at all.
    _CLIENT_ABSENT_GRACE_S: ClassVar[float] = 5.0
    # Held this long (a walkie off overnight, a turn that never ended):
    # what was playing is stopped rather than resumed out of the blue.
    # 30 min, like the patience audiobooks and Spotify give a call.
    _PARKED_STOP_AFTER_S: ClassVar[float] = 30 * 60.0

    async def on_client_presence(self, present: bool) -> None:
        """A client became current (True) or the last one left (False).

        Nobody listening for `_CLIENT_ABSENT_GRACE_S`: hold the content
        stream (and any stream started meanwhile). A client back: release
        it, so the stream resumes where it paused. Before this, frames
        were dropped at the socket while the stream ran on: 17 minutes
        of music to nobody on 2026-10-12, and an audiobook skips what
        nobody heard.

        Injected turns wait for a client with no grace (T1.44): one
        leaving cuts off a turn it was hearing (said again later, whole),
        and one arriving gets what waited, before the content it held
        resumes (the narration's DIALOG parks it first)."""
        obs = self._content_obs
        await logger.ainfo(
            "coord.client_presence",
            present=present,
            content=obs.interface_name if obs is not None else None,
            was_absent=self._client_absent,
            queued_injects=len(self._injected_queue),
        )
        self._client_present = present
        if not present:
            await self._drop_abandoned_press()
            self._presence_epoch += 1
            # Audio sent to a client that left was never played: it must
            # not stretch the next confirmation's wait.
            self._client_playhead = 0.0
            await self._cut_off_undelivered("client_left")
        if present:
            task = self._absence_task
            self._absence_task = None
            if task is not None and not task.done():
                task.cancel()
            try:
                await self._drain_waiting("client_present")
            finally:
                # Whatever the drain did, the no-client hold must not
                # outlive the absence (the same rule as the session hold).
                if self._client_absent:
                    self._client_absent = False
                    await self._release_content_hold(_HOLD_NO_CLIENT)
                elif obs is not None and obs.announced:
                    # Back within the grace: the stream never paused, but
                    # this client has not been told it plays.
                    await self._send_stream_started(
                        obs.interface_name, obs.stream.label, obs.stream.preroll_ms
                    )
            return
        if self._client_absent or self._absence_task is not None:
            return
        self._absence_task = asyncio.create_task(
            self._pause_while_absent(), name="coord.client_absent"
        )

    async def _drop_abandoned_press(self) -> None:
        """The last client left in the middle of a press (no `ptt_stop`:
        Wi-Fi lost, a tab closed, the phone's app ending a press nobody
        spoke in). Dropped like a silent press: the model's input buffer
        is cleared and the turn ends, which arms the resume of what the
        press held. Left LISTENING, it made every proactive turn wait for
        the next press, kept held content paused, and sent its audio ahead
        of the next press's words (T1.67, 2026-12-09)."""
        turn = self.current_turn
        if turn is None or turn.source is not TurnSource.USER:
            return
        if turn.state is not TurnState.LISTENING:
            return
        audio_ms = turn.user_audio_bytes * 1000 // self._CLIENT_AUDIO_BYTES_PER_SECOND
        await self._log.ainfo(
            "coord.press_abandoned",
            frames=turn.user_audio_frames,
            audio_ms=audio_ms,
            provider_connected=self._provider.is_connected,
        )
        if self._provider.is_connected:
            await self._provider.cancel_current_response()
        turn.state = TurnState.INTERRUPTED
        await self._emit_turn_summary(reason="abandoned", spawned_audio_stream=False)
        self.current_turn = None
        self._bind_turn()

    async def _pause_while_absent(self) -> None:
        """No client: after the grace, hold the content until a client is
        back (cancelled then). A client back after `_PARKED_STOP_AFTER_S`
        gets it stopped instead of resumed (`_release_content_hold`)."""
        await asyncio.sleep(self._CLIENT_ABSENT_GRACE_S)
        self._absence_task = None
        self._client_absent = True
        if await self._hold_content(_HOLD_NO_CLIENT):
            # Nobody hears it; clear the flag so the resumed pump announces
            # model_speaking to whichever client comes back.
            await self._speaking_state.release(SpeakingOwner.FACTORY)

    async def close(self) -> None:
        """Stop the content stream and cancel pending timers (a scheduled
        resume, the no-client wait). First thing in `Application.shutdown`:
        the AudioServer is shared, so on a persona swap anything this app
        plays while its provider writes the summary (seconds) would reach
        the new persona's client. Injected turns not yet heard are dropped
        (memory only: skills that persist re-fire them at their next
        setup), and later ones are refused."""
        self._closed = True
        self._cancel_turn_hold_release()
        task = self._absence_task
        self._absence_task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self._drop_undelivered()
        await self._stop_content_stream()

    # A press this long into a session outage stops the content rather
    # than pausing it until the session is back. The planned refresh
    # reconnects in ~2-3 s (1 s backoff plus the connect), well inside.
    _OUTAGE_STOP_AFTER_S: ClassVar[float] = 5.0

    async def on_ptt_rejected(self) -> None:
        """A press arrived while there is no voice session. It can't start
        a turn, and content no longer stops when the session drops, so the
        press decides. Down for `_OUTAGE_STOP_AFTER_S` or less (the planned
        refresh, mid-book, every 50 min): pause it, and the session coming
        back resumes it (`on_session_connected`); stopping it there cut
        the book for good over a 2 s reconnect. Down longer (a real
        outage): stop it, so the user keeps a way to silence the device.
        The app plays the press's sound."""
        obs = self._content_obs
        if obs is None or not obs.is_live:
            return
        since = self._session_down_since
        if since is None:
            # The session came back while the app was rejecting the press:
            # nothing to wait for, so leave what plays alone.
            await logger.ainfo(
                "coord.ptt_rejected_session_back",
                interface=obs.interface_name,
            )
            return
        down_s = time.monotonic() - since
        if down_s <= self._OUTAGE_STOP_AFTER_S:
            await self._hold_content(_HOLD_SESSION)
        else:
            await logger.ainfo(
                "coord.content_stopped",
                reason="ptt_without_session",
                interface=obs.interface_name,
                down_s=round(down_s, 1),
            )
            await self._stop_content_stream()
        await self._send_audio_clear()
        await self._force_release_unless_content()

    async def on_session_connected(self) -> None:
        """The voice session is up (the first connect or a reconnect).
        Injects that arrived while it was down fire (the head of the
        queue; the rest drain at its end, as at any turn end), then
        content a press paused while it was down resumes. In that order:
        a reminder's DIALOG parks the content first, so it doesn't start
        for a tick before the narration."""
        obs = self._content_obs
        await logger.ainfo(
            "coord.session_connected",
            connected=self._provider.is_connected,
            queued_injects=len(self._injected_queue),
            content=obs.interface_name if obs is not None else None,
            holds=sorted(obs.holds) if obs is not None else [],
        )
        if not self._provider.is_connected:
            return  # dropped again before we got here: still down
        self._session_down_since = None
        try:
            await self._drain_waiting("session_connected")
        finally:
            # Whatever happened above, the session hold must not outlive
            # the outage: it would keep the music paused through later
            # presses (theirs release, this one stays).
            await self._release_content_hold(_HOLD_SESSION)

    # --- Input claim (T1.4 Stage 2 — mic-capture skills) ---

    async def start_input_claim(self, claim: InputClaim) -> ClaimHandle:
        """Latch the mic to `claim`'s handler via a COMMS-channel Activity.

        Direct-entry path — used by skills that start a claim from a
        `background_task` (incoming call, panic button). For claims
        triggered by a tool call, the side-effect path through
        `_apply_side_effects` (Stage 2 commit 3c) reaches this same
        internal machinery.

        Steps (order enforced by the observer's `_start`):

        1. `provider.suspend()` — stops OpenAI generating / processing.
        2. `mic_router.claim(handler)` — routes future mic frames to
           the skill.
        3. (If supplied) start speaker_source pump.

        Returns a `ClaimHandle` with `cancel()` (skill-initiated end
        with `NATURAL` reason) and `wait_end()` (resolves to the
        `ClaimEndReason` when the claim ends for any reason).

        Single-slot policy: raises `ClaimBusyError` if a claim is
        already active. Huxley does not stack claims today — the
        second call gets a clean rejection so the skill can notify
        its peer (e.g. Telegram sends DISCARDED_CALL). Interface_name
        is the literal `"claim:active"` so the one-slot semantics
        are reflected in focus-manager state too (same-interface
        replacement would be well-defined if ever reached, but the
        busy check above prevents that path).
        """
        if self._claim_obs is not None:
            raise ClaimBusyError(
                "a claim is already active on COMMS; reject or end the "
                "existing claim before starting a new one"
            )
        interface_name = "claim:active"
        end_event = asyncio.Event()
        final_reason: dict[str, ClaimEndReason] = {}

        async def _observer_on_end(reason: ClaimEndReason) -> None:
            # Coordinator-side cleanup after observer fires its skill
            # callback. Scrub local ref, send client notifications, then
            # resolve wait_end so callers see a consistent post-claim state.
            final_reason["reason"] = reason
            if self._claim_obs is observer:
                self._claim_obs = None
                self._claim_started_at = None
            # Tell the client the mic-policy is back to assistant_ptt
            # and fire the observability event so UIs can de-render
            # their "en llamada" indicator. Reason-mapped so a
            # preempted claim shows up distinctly in logs and UX.
            mode_reason = (
                "claim_preempted" if reason is ClaimEndReason.PREEMPTED else "claim_ended"
            )
            try:
                await self._send_claim_ended(interface_name, reason.value)
                await self._send_input_mode(
                    "assistant_ptt",
                    reason=mode_reason,
                    claim_id=None,
                )
            except Exception:
                # Never let a client-send error propagate out of the
                # observer's end callback — the claim must still
                # unwind cleanly server-side.
                await logger.aexception("coord.claim_end_notify_failed")
            # Signal after notifications are sent so wait_end() callers
            # observe a fully notified client state. (end_event.set is
            # synchronous — no yield — so moving it here is safe and
            # avoids a race where wait_end() returns before send_input_mode
            # fires.)
            end_event.set()
            # Turns that waited behind the call are due now (T1.44). On the
            # next tick: this runs inside the FocusManager, and firing a
            # turn acquires DIALOG through it.
            if self._injected_queue:
                self._drain_soon("claim_ended")

        # `release_self` bound to the observer's specific interface_name
        # so the observer can drive its own unwind on error (e.g., mic
        # router busy at FOREGROUND time) without holding a FocusManager
        # reference directly.
        async def _release_self() -> None:
            await self._focus_manager.release(Channel.COMMS, interface_name)

        observer = ClaimObserver(
            interface_name=interface_name,
            claim=claim,
            mic_router=self._mic_router,
            send_audio=self._send_audio,
            suspend_provider=self._provider.suspend,
            resume_provider=self._provider.resume,
            speaking_state=self._speaking_state,
            release_self=_release_self,
            on_end=_observer_on_end,
        )
        # Latch ref before acquire — the FM may deliver FOREGROUND
        # before `wait_drained` returns if the mailbox is busy.
        self._claim_obs = observer
        activity = Activity(
            channel=Channel.COMMS,
            interface_name=interface_name,
            content_type=ContentType.NONMIXABLE,
            observer=observer,
            patience=timedelta(0),
        )
        await self._log.ainfo("coord.claim_starting", interface=interface_name)
        # Flush any LLM audio still buffered at the client. The claim's speaker
        # source is about to become the only audio source; queued announcement
        # audio would play ahead of it, creating an audible delay (especially
        # on inbound calls where announce → claim start is back-to-back).
        await self._send_audio_clear()
        await self._focus_manager.acquire(activity)
        # Wait for FOREGROUND to be fully processed so suspend + mic
        # swap are done before the caller's next tick.
        await self._focus_manager.wait_drained()

        # Record the claim's start time for the debounce window — a PTT
        # press within 300ms of claim_started is ignored (same tap that
        # dispatched the tool-call would otherwise also end-claim).
        self._claim_started_at = time.monotonic()

        # Tell the client to switch to continuous mic streaming — only if
        # the claim is still active. A very fast speaker source (e.g. a
        # test fixture with a single-chunk iterator) can exhaust and
        # release the claim entirely within wait_drained() above.
        # _observer_on_end already sent "assistant_ptt" in that case;
        # sending "skill_continuous" after the fact would mis-sequence
        # the client's mode transitions.
        if self._claim_obs is observer:
            try:
                # Title is the human-readable label for UI clients
                # (e.g., contact name on a call). Falls back to the
                # interface name so observability consumers always
                # see something. Skill name isn't currently plumbed
                # into InputClaim — passing interface_name as `skill`
                # keeps wire-format stable while the UI uses `title`.
                await self._send_claim_started(
                    interface_name,
                    interface_name,
                    claim.title,
                )
                await self._send_input_mode(
                    "skill_continuous",
                    reason="claim_started",
                    claim_id=interface_name,
                )
            except Exception:
                await logger.aexception("coord.claim_start_notify_failed")

        coord = self
        # Holds a reference to the background cancel task so Python's GC
        # doesn't collect it mid-release. Cleared when the task completes.
        cancel_task_ref: dict[str, asyncio.Task[None]] = {}

        def _cancel_sync() -> None:
            """Synchronous cancel from ClaimHandle. Idempotent: if the
            observer has already ended we no-op (second cancel, or race
            with coordinator interrupt / inject PREEMPT that got there
            first). Fires the async release as a detached task — the
            handle's `wait_end()` is the caller-facing sync point."""
            if observer.is_ended:
                return
            observer.set_end_reason(ClaimEndReason.NATURAL)
            task = asyncio.create_task(
                coord._end_input_claim(observer),
                name=f"claim_cancel:{interface_name}",
            )
            cancel_task_ref["task"] = task
            task.add_done_callback(lambda _t: cancel_task_ref.pop("task", None))

        async def _wait() -> ClaimEndReason:
            await end_event.wait()
            return final_reason["reason"]

        return ClaimHandle(_cancel=_cancel_sync, _wait_end=_wait)

    async def _end_input_claim(self, observer: ClaimObserver) -> None:
        """Release the observer's Activity via FocusManager. Used by the
        skill-cancel path (async-triggered from sync `ClaimHandle.cancel`)
        and by the coordinator's user-PTT interrupt path. FM delivers
        NONE to the observer, which fires its cleanup chain."""
        if observer.is_ended:
            return
        await self._focus_manager.release(Channel.COMMS, observer.interface_name)
        await self._focus_manager.wait_drained()

    async def cancel_active_claim(
        self,
        *,
        reason: ClaimEndReason = ClaimEndReason.NATURAL,
    ) -> bool:
        """End any active InputClaim from outside the observer.

        Stage 2.1 — closes the gap where a side-effect-dispatched claim
        (the calls skill's path) has no `ClaimHandle` exposed to the
        skill. When the caller's WebSocket closes, the calls skill needs
        to end the claim so `on_claim_end` fires and "Mario colgó"
        narrates; without this method the skill would have to wait for
        grandpa to PTT or for a PREEMPT inject.

        Returns True if a claim was active and is being torn down,
        False if no claim was active (caller doesn't need to do anything).

        Idempotent: calling while a claim is already mid-end (observer
        marked `is_ended`) is a no-op that returns False.

        `reason` defaults to NATURAL (skill-initiated close). The calls
        skill could pass a custom reason in the future (e.g. a hypothetical
        `CALLER_HUNG_UP` if we ever differentiate from skill-cancel).
        For now NATURAL covers it.
        """
        observer = self._claim_obs
        if observer is None or observer.is_ended:
            return False
        observer.set_end_reason(reason)
        await self._end_input_claim(observer)
        return True

    # --- Proactive speech (T1.4 Stages 1c.3 + 1d; T1.44 waiting) ---
    #
    # An injected turn is spoken only when someone can hear it (T1.44,
    # docs/decisions.md "Proactive turns wait for a listener"). It waits
    # in `_injected_queue` while there is no listener (a client whose
    # hello is out), no voice session, a turn in progress, a live claim
    # (except PREEMPT) or an earlier injected turn still playing, and is
    # delivered in order once that clears, unless its `expires_after`
    # passes first. It counts as delivered once the client it was said
    # to has played it and answered a ping (or the user pressed into it
    # while it played); a turn cut off by a disconnect goes back to the
    # head of the queue and is said whole, with a note to the model.

    async def inject_turn(
        self,
        prompt: str,
        *,
        dedup_key: str | None = None,
        priority: InjectPriority = InjectPriority.NORMAL,
        expires_after: timedelta | None = DEFAULT_INJECT_EXPIRY,
    ) -> None:
        """Speak `prompt` proactively via a synthetic DIALOG turn.

        Behavior:

        - If idle (no current turn, a listener, the session up), fire
          immediately. Any playing content stream gets preempted via
          FocusManager (CONTENT -> BACKGROUND/MUST_PAUSE -> pump
          cancels). Priority doesn't matter from idle.
        - Otherwise **queue** it (see the section comment for what it
          waits for). A queued request drains when what blocked it
          clears; at a turn's end WHAT drains depends on `priority`:
            - `NORMAL` drains only when the turn ends without a pending
              content stream (content wins; it waits for the next quiet
              moment).
            - `BLOCK_BEHIND_COMMS` displaces a freshly-spawned content
              stream but waits behind a live claim.
            - `PREEMPT` drains unconditionally, even displacing a
              freshly-spawned content stream or claim.

        Priority never barges into a live user turn: the queue always
        waits for turn-end, regardless of tier.

        `dedup_key`: an opaque string identifying this logical request.
        A queued entry with the same key is REPLACED in its place (the
        replaced one resolves DROPPED). If a same-key turn is being said
        or awaits its confirmation, the new request is DROPPED: repeating
        it while the user hears it would only stack. `None` bypasses dedup.

        `expires_after`: how long it stays worth saying while it waits
        (default `DEFAULT_INJECT_EXPIRY`; `None`: until delivered).
        Counted from this call; a turn being said is never cut for it,
        and a turn cut off after its deadline is not said again.
        """
        await self._submit(self._new_request(prompt, dedup_key, priority, expires_after))

    async def inject_turn_and_wait(
        self,
        prompt: str,
        *,
        dedup_key: str | None = None,
        priority: InjectPriority = InjectPriority.NORMAL,
        expires_after: timedelta | None = DEFAULT_INJECT_EXPIRY,
    ) -> InjectOutcome:
        """Like `inject_turn`, but returns the turn's outcome once known.

        `DELIVERED` returns after the client has played the narration
        (the playhead passed, then a ping was answered), so a caller that
        chains `start_input_claim` doesn't flush the tail of the
        announcement with its `audio_clear` (the 2026-04-24 Telegram
        smoke test). `EXPIRED` once `expires_after` ran out while it
        waited; `DROPPED` if a same-key turn replaced it, this coordinator
        closed, or the caller cancelled the wait (which withdraws a turn
        still waiting). It waits through a turn in progress, a voice
        reconnect and an absent client alike.

        Awaited in the task running a tool handler of the current turn,
        or a skill's setup / reconfigure (`turn_waits_forbidden`), it
        cannot wait: the turn is queued and `QUEUED` returned at once.
        """
        request = self._new_request(prompt, dedup_key, priority, expires_after)
        if _NO_WAIT_TASK.get() is asyncio.current_task():
            await self._log.awarning(
                "coord.inject_and_wait_cannot_wait",
                dedup_key=dedup_key,
                note="awaited in a tool handler or skill setup: waiting would deadlock; "
                "queued, outcome not reported",
            )
            await self._submit(request)
            return InjectOutcome.QUEUED
        assert request.outcome is not None
        try:
            await self._submit(request)
            # Shielded: a caller giving up must not cancel the shared future.
            return await asyncio.shield(request.outcome)
        except asyncio.CancelledError:
            await self._withdraw(request)
            raise

    # Longest wait for the client to play an injected turn before the
    # confirming ping (our playhead estimate; a stuck one must not hold
    # the queue).
    _CONFIRM_PLAYBACK_CAP_S: ClassVar[float] = 120.0
    # How long the confirming ping may take, write included. The walkie
    # counts a link with no room for 5 s as dead (`WS_SEND_TIMEOUT_MS`) and
    # its pong can wait out a stalled send's tx lock; past this the server
    # aborts the connection and the turn is said again after the
    # reconnect.
    _CONFIRM_PING_TIMEOUT_S: ClassVar[float] = 15.0
    # Most times one request is fired. Re-deliveries after a disconnect
    # need a new connection each, so this bounds a flapping link's cost.
    _MAX_ATTEMPTS: ClassVar[int] = 5

    # Audio rate for the one audio channel shared with the client:
    # 24kHz sample rate * 2 bytes/sample (PCM16 mono).
    _CLIENT_AUDIO_BYTES_PER_SECOND: ClassVar[int] = 24_000 * 2

    # Shortest press that commits: just above the tap-noise floor
    # (accidental presses are < 100 ms) while still allowing a quick "Si".
    _MIN_COMMIT_AUDIO_MS: ClassVar[int] = 133

    # Extra headroom past the computed drain time — covers the client's
    # Web Audio scheduling floor (`max(now + 0.01, nextTime)`) plus a
    # small WebSocket / scheduling jitter margin. 80ms is short enough
    # not to feel laggy and generous enough to absorb real-world
    # network variance on localhost and typical LANs.
    _PLAYBACK_DRAIN_SAFETY_MS: ClassVar[int] = 80

    def waiting_summary(self) -> tuple[int, float | None]:
        """(turns waiting, seconds the oldest has waited) for `/health`."""
        queue = self._injected_queue
        if not queue:
            return 0, None
        oldest = min(r.queued_at for r in queue)
        return len(queue), round(time.monotonic() - oldest, 1)

    def _listener(self) -> int | None:
        """The epoch of the client that would hear a turn now, or None.
        Read live from the server when it is wired (a client counts once
        its hello is out); without one (tests), `on_client_presence`."""
        if self._listener_epoch is not None:
            return self._listener_epoch()
        return self._presence_epoch if self._client_present else None

    def _listener_ready(self) -> bool:
        """A listener is there, and it isn't the one a confirmation just
        failed on (nothing fires again into the same connection)."""
        listener = self._listener()
        return listener is not None and listener != self._failed_epoch

    def _new_request(
        self,
        prompt: str,
        dedup_key: str | None,
        priority: InjectPriority,
        expires_after: timedelta | None,
    ) -> _InjectedRequest:
        loop = asyncio.get_running_loop()
        expires_at = (
            None
            if expires_after is None
            else loop.time() + max(0.0, expires_after.total_seconds())
        )
        return _InjectedRequest(
            prompt=prompt,
            dedup_key=dedup_key,
            priority=priority,
            expires_at=expires_at,
            outcome=loop.create_future(),
        )

    async def _submit(self, request: _InjectedRequest) -> None:
        """Fire `request` now if it can be heard, else queue it."""
        if self._closed:
            self._resolve(request, InjectOutcome.DROPPED)
            await self._log.ainfo(
                "coord.inject_turn_dropped", reason="shutdown", dedup_key=request.dedup_key
            )
            return
        key = request.dedup_key
        if key is not None and key in self._keys_being_said():
            self._resolve(request, InjectOutcome.DROPPED)
            await self._log.ainfo(
                "coord.inject_turn_dropped", reason="dedup_in_flight", dedup_key=key
            )
            return
        reason = self._wait_reason(request.priority)
        if reason is not None:
            await self._enqueue_injected(request, reason=reason)
            return
        if self._injected_queue:
            # Idle, but older turns still wait (a live claim held them, and
            # this one may pass it): it joins the line, and the line moves.
            await self._enqueue_injected(request, reason="behind_queue")
            await self._drain_waiting("inject")
            return
        # In the caller's task: shielded, so a skill cancelling its wait
        # (an ack cancelling a delivery) can't leave a half-made turn
        # holding DIALOG; the turn goes on and its outcome is settled as
        # usual.
        fire = asyncio.get_running_loop().create_task(
            self._fire(request), name="coord.inject_fire"
        )
        fire.add_done_callback(_consume_exception)
        await asyncio.shield(fire)

    def _keys_being_said(self) -> set[str]:
        """Dedup keys of the injected turn being said and of the one said
        but not yet confirmed: a same-key newcomer would repeat it."""
        keys = {self._current_injected_dedup_key}
        if self._unconfirmed is not None:
            keys.add(self._unconfirmed.dedup_key)
        return {k for k in keys if k is not None}

    def _wait_reason(self, priority: InjectPriority) -> str | None:
        """Why a turn of `priority` can't be said right now, or None.
        Synchronous: `_fire` re-checks it with no await before the turn."""
        if self._closed:
            return "closed"
        if self.current_turn is not None:
            return "turn_in_progress"
        if not self._session_up:
            # The provider drops what it can't send: a turn fired now would
            # never end, holding DIALOG and every later inject.
            return "no_session"
        if not self._listener_ready():
            return "no_client"
        if self._unconfirmed is not None:
            return "awaiting_playback"
        # A **live** COMMS claim (live call, voice memo, etc.) counts as
        # "busy" for NORMAL and BLOCK_BEHIND_COMMS: respect the live
        # audio plane by queueing; the claim's end drains the queue. Only
        # PREEMPT barges through a claim; that's its whole contract.
        #
        # `is_ended` guard is load-bearing: during claim teardown, the
        # skill's `on_claim_end` callback fires BEFORE the coordinator
        # gets a chance to scrub `_claim_obs`. A skill that fires an
        # `inject_turn` from `on_claim_end` (e.g., telegram's "the call
        # ended" narration) would otherwise queue its own
        # announcement behind itself. Observer's `_ended` flag is set at
        # the top of `_end()` so by the time any skill callback runs,
        # `is_ended` is already True and we correctly fall through.
        claim_obs = self._claim_obs
        if (
            claim_obs is not None
            and not claim_obs.is_ended
            and priority is not InjectPriority.PREEMPT
        ):
            return "claim_live"
        return None

    def _can_fire(self) -> bool:
        """A waiting turn could be heard now (a live claim aside, which
        only PREEMPT may pass)."""
        return self._wait_reason(InjectPriority.PREEMPT) is None

    async def _drain_waiting(self, trigger: str) -> None:
        """Fire the next waiting turn if one can be heard now: the head of
        the queue, or with a live claim the first PREEMPT. Called at turn
        end and whenever a blocker clears (`trigger`: `turn_end`,
        `client_present`, `session_connected`, `playback_confirmed`,
        `claim_ended`, `cut_off`, `undelivered`, `press_dropped`, `inject`).
        One at a time: the next drains once this one is confirmed.

        Order: the most urgent tier first (PREEMPT, then
        BLOCK_BEHIND_COMMS, then NORMAL), first come first served within a
        tier, so an urgent turn with a short expiry isn't kept behind a
        long line of routine ones until it expires. With a
        live claim, only PREEMPT. No await between taking a request out of
        the queue and firing it: a request out of the queue and not yet
        fired would be invisible to `close()` and to dedup.

        A turn cut by a link drop first waits for the reconnect's
        `device.hello` (`_settle_heard_check`); meanwhile what it parked
        stays parked, so nothing plays for a moment before a repeat."""
        try:
            await self._drain_loop(trigger)
        finally:
            # A check settled this round: what waited on it may move now
            # (the repeat has taken DIALOG; or nothing is said again).
            settled_a_check = self._settled_heard_check
            self._settled_heard_check = False
            if settled_a_check:
                await self._release_content_hold(_HOLD_INJECT_QUEUE)

    async def _drain_loop(self, trigger: str) -> None:
        while self._injected_queue and self._can_fire():
            claim = self._claim_obs
            claim_live = claim is not None and not claim.is_ended
            tiers = (
                (InjectPriority.PREEMPT,)
                if claim_live
                else (
                    InjectPriority.PREEMPT,
                    InjectPriority.BLOCK_BEHIND_COMMS,
                    InjectPriority.NORMAL,
                )
            )
            index = next(
                (i for tier in tiers if (i := self._find_first_with_priority(tier)) is not None),
                None,
            )
            if index is None:
                return
            candidate = self._injected_queue[index]
            if candidate.heard_check:
                # Synchronous: nothing else runs between the index and
                # this verdict, which may remove the request (heard).
                if self._settle_heard_check(candidate) == "wait":
                    await self._hold_content(_HOLD_INJECT_QUEUE)
                    return
                self._settled_heard_check = True
                continue  # look again: the queue may have changed
            request = self._injected_queue.pop(index)
            if self._expire_if_due(request, where="dequeue"):
                continue
            # Sync log: see the docstring.
            logger.info(
                "coord.inject_turn_dequeued",
                trigger=trigger,
                remaining=len(self._injected_queue),
                dedup_key=request.dedup_key,
                priority=request.priority.value,
                waited_s=round(time.monotonic() - request.queued_at, 1),
                attempt=request.attempts + 1,
            )
            await self._fire(request)
            return

    # How long a turn cut by a link drop waits, once a listener is back,
    # for that connection's `device.hello` (the walkie sends it right after
    # the server's hello). Without one (an old build, the PWA) it is
    # repeated as before.
    _HELLO_WAIT_S: ClassVar[float] = 2.0
    # Slack on the comparison of what the device played after the drop with
    # our playhead estimate of what was still unplayed then (the estimate
    # ignores the device's own buffering and the hello's transit).
    _HEARD_TOLERANCE_MS: ClassVar[int] = 300

    async def on_device_hello(self, data: dict[str, Any]) -> None:
        """The current client's `device.hello`. A reconnect's carries what
        the device played out of its ring after the link dropped
        (`played_after_drop_ms`, `ring_left_ms`, `drop_uptime_ms`; with
        `time_to_hello_ms`, the time since that drop): a turn cut by the
        drop may have been heard whole (T1.44, docs/protocol.md "Device
        contract")."""
        self._device_hello = (self._listener(), time.monotonic(), data)
        if any(r.heard_check for r in self._injected_queue):
            await self._drain_waiting("device_hello")

    @staticmethod
    def _mark_heard_check(request: _InjectedRequest) -> None:
        """A turn the client may have finished playing from its ring after
        the link dropped: everything it said had been sent (its turn ended
        normally) and some of it was audio."""
        request.heard_check = (
            request.sent_whole
            and request.last_audio_at is not None
            and request.playhead_end is not None
        )

    def _arm_hello_wakeup(self, delay_s: float) -> None:
        if self._hello_wakeup is not None:
            return
        loop = asyncio.get_running_loop()

        def _due() -> None:
            self._hello_wakeup = None
            self._drain_soon("hello_timeout")

        self._hello_wakeup = loop.call_later(max(0.0, delay_s), _due)

    def _settle_heard_check(self, request: _InjectedRequest) -> str:
        """Did the device play `request` out of its ring after the link
        dropped? `heard`: resolved DELIVERED, out of the queue. `repeat`:
        said again (as before). `wait`: the reconnect's hello hasn't come
        yet (at most `_HELLO_WAIT_S` from the first attempt to say it after
        the reconnect). Synchronous, logs included: the drain loop holds a
        queue index across it.

        Heard when the whole turn had been sent before the drop, the device
        noticed the drop while some of it was still unplayed by our
        playhead (more than `_HEARD_TOLERANCE_MS`; noticed later, playing
        nothing after it proves nothing: a lost tail looks the same), the
        ring emptied (`ring_left_ms` 0: nothing thrown away at the
        reconnect) and the device played at least what our playhead says
        was still unplayed at the drop (everything sent, not only this
        turn), less `_HEARD_TOLERANCE_MS`."""
        listener = self._listener()
        now = time.monotonic()
        seen = self._listener_first_seen
        if listener is not None and (seen is None or seen[0] != listener):
            seen = self._listener_first_seen = (listener, now)
        hello = self._device_hello
        if hello is None or hello[0] != listener:
            deadline = (seen[1] if seen is not None else now) + self._HELLO_WAIT_S
            if now < deadline:
                self._arm_hello_wakeup(deadline - now)
                return "wait"
            return self._heard_verdict(request, heard=False, reason="hello_timeout")
        _epoch, received_at, data = hello
        played = _number(data.get("played_after_drop_ms"))
        left = _number(data.get("ring_left_ms"))
        since_drop = _number(data.get("time_to_hello_ms"))
        facts: dict[str, Any] = {
            "played_after_drop_ms": played,
            "ring_left_ms": left,
            "drop_uptime_ms": data.get("drop_uptime_ms"),
            "time_to_hello_ms": since_drop,
        }
        if played is None or left is None or since_drop is None:
            return self._heard_verdict(request, heard=False, reason="no_fields", **facts)
        drop_at = received_at - since_drop / 1000
        last_audio_at = request.last_audio_at
        playhead_end = request.playhead_end
        if last_audio_at is None or playhead_end is None:
            return self._heard_verdict(request, heard=False, reason="partial_send", **facts)
        facts["sent_before_drop_ms"] = round((drop_at - last_audio_at) * 1000)
        if last_audio_at > drop_at:
            return self._heard_verdict(request, heard=False, reason="partial_send", **facts)
        unplayed_ms = max(0, round((playhead_end - drop_at) * 1000))
        facts["unplayed_at_drop_ms"] = unplayed_ms
        if unplayed_ms <= self._HEARD_TOLERANCE_MS or played <= 0:
            return self._heard_verdict(request, heard=False, reason="drop_noticed_late", **facts)
        if left > 0:
            return self._heard_verdict(request, heard=False, reason="ring_left", **facts)
        if played < unplayed_ms - self._HEARD_TOLERANCE_MS:
            return self._heard_verdict(request, heard=False, reason="played_short", **facts)
        return self._heard_verdict(request, heard=True, reason="drained", **facts)

    def _heard_verdict(
        self, request: _InjectedRequest, *, heard: bool, reason: str, **facts: Any
    ) -> str:
        """Record the check's outcome (sync logs: see the caller)."""
        request.heard_check = False
        if not any(r.heard_check for r in self._injected_queue) and self._hello_wakeup:
            self._hello_wakeup.cancel()
            self._hello_wakeup = None
        logger.info(
            "coord.inject_heard_after_drop",
            heard=heard,
            reason=reason,
            dedup_key=request.dedup_key,
            **facts,
        )
        if not heard:
            return "repeat"
        if request in self._injected_queue:
            self._injected_queue.remove(request)
        self._resolve(request, InjectOutcome.DELIVERED)
        logger.info(
            "coord.inject_turn_delivered",
            by="ring_after_drop",
            dedup_key=request.dedup_key,
            waited_s=round(time.monotonic() - request.queued_at, 1),
            attempts=request.attempts,
        )
        return "heard"

    def _drain_soon(self, trigger: str) -> None:
        """`_drain_waiting` on the next loop tick: for callbacks that run
        inside the FocusManager (a claim's end), where acquiring DIALOG
        would deadlock."""
        task = asyncio.get_running_loop().create_task(
            self._drain_logged(trigger), name=f"coord.inject_drain.{trigger}"
        )
        self._drain_tasks.add(task)
        task.add_done_callback(self._drain_tasks.discard)

    async def _drain_logged(self, trigger: str) -> None:
        try:
            await self._drain_waiting(trigger)
        except Exception:
            await logger.aexception("coord.inject_drain_failed", trigger=trigger)

    async def _enqueue_injected(self, request: _InjectedRequest, *, reason: str) -> None:
        """Queue `request`, or put it in the place of a same-key one
        (which resolves DROPPED). `reason` (logged) is why it can't fire
        now: `turn_in_progress`, `no_session`, `no_client`,
        `awaiting_playback`, `claim_live`, `behind_queue`."""
        key = request.dedup_key
        replaced = None
        if key is not None:
            for i, other in enumerate(self._injected_queue):
                if other.dedup_key == key:
                    self._injected_queue[i] = request
                    replaced = other
                    break
        if replaced is None:
            self._injected_queue.append(request)
        else:
            self._resolve(replaced, InjectOutcome.DROPPED)
            await self._log.ainfo("coord.inject_turn_deduped", dedup_key=key, removed=1)
        self._arm_expiry(request)
        expires_in = (
            None
            if request.expires_at is None
            else round(request.expires_at - asyncio.get_running_loop().time(), 1)
        )
        await self._log.ainfo(
            "coord.inject_turn_queued",
            reason=reason,
            queue_depth=len(self._injected_queue),
            dedup_key=key,
            priority=request.priority.value,
            prev_state=self.current_turn.state.value if self.current_turn else None,
            expires_in_s=expires_in,
        )

    async def _withdraw(self, request: _InjectedRequest) -> None:
        """The caller of `inject_turn_and_wait` gave up: a turn still
        waiting leaves the queue (DROPPED). One being said finishes."""
        if request not in self._injected_queue:
            return
        self._injected_queue.remove(request)
        self._resolve(request, InjectOutcome.DROPPED)
        await logger.ainfo(
            "coord.inject_turn_withdrawn",
            dedup_key=request.dedup_key,
            waited_s=round(time.monotonic() - request.queued_at, 1),
        )

    def _arm_expiry(self, request: _InjectedRequest) -> None:
        if request.expires_at is None or request.expiry is not None:
            return
        request.expiry = asyncio.get_running_loop().call_at(
            request.expires_at, self._on_expiry_due, request
        )

    @staticmethod
    def _disarm_expiry(request: _InjectedRequest) -> None:
        if request.expiry is not None:
            request.expiry.cancel()
            request.expiry = None

    def _on_expiry_due(self, request: _InjectedRequest) -> None:
        """Expiry timer: a request still waiting gives up now, so a skill
        awaiting it learns at its deadline, not when a client returns."""
        request.expiry = None
        if request in self._injected_queue:
            self._injected_queue.remove(request)
            self._expire(request, where="queue")

    def _expire_if_due(self, request: _InjectedRequest, *, where: str) -> bool:
        """Resolve EXPIRED (and return True) if its deadline has passed."""
        if request.expires_at is None or asyncio.get_running_loop().time() < request.expires_at:
            return False
        self._expire(request, where=where)
        return True

    def _expire(self, request: _InjectedRequest, *, where: str) -> None:
        self._resolve(request, InjectOutcome.EXPIRED)
        # Sync log: called from a timer callback.
        logger.info(
            "coord.inject_turn_expired",
            where=where,
            dedup_key=request.dedup_key,
            priority=request.priority.value,
            waited_s=round(time.monotonic() - request.queued_at, 1),
            attempts=request.attempts,
            listener=self._listener(),
        )

    def _resolve(self, request: _InjectedRequest, outcome: InjectOutcome) -> None:
        self._disarm_expiry(request)
        future = request.outcome
        if future is not None and not future.done():
            future.set_result(outcome)

    def _requeue_head(self, request: _InjectedRequest, *, why: str) -> bool:
        """A turn that wasn't heard whole goes back to the head of the
        queue (it came first), unless it expired meanwhile. True if
        requeued."""
        if request.outcome is not None and request.outcome.done():
            return False
        if self._expire_if_due(request, where=why):
            return False
        request.plays_at = None
        request.ran_tool = False
        request.sent_whole = False
        self._injected_queue.insert(0, request)
        self._arm_expiry(request)
        return True

    async def _fire(self, request: _InjectedRequest) -> None:
        """Say `request` now, if it still can be: every condition is
        re-checked here, synchronously, right before the turn is created
        (an await since the caller's check, a log line, may have let a
        press in). If not, it goes back to the head of the queue."""
        reason = self._wait_reason(request.priority)
        if reason == "closed":
            self._resolve(request, InjectOutcome.DROPPED)
            await self._log.ainfo(
                "coord.inject_turn_dropped", reason="shutdown", dedup_key=request.dedup_key
            )
            return
        if reason is not None:
            self._injected_queue.insert(0, request)
            self._arm_expiry(request)
            await self._log.ainfo(
                "coord.inject_turn_fire_deferred", reason=reason, dedup_key=request.dedup_key
            )
            return
        if request.attempts >= self._MAX_ATTEMPTS:
            # Cut off, unconfirmed or silent this many times: a link that
            # keeps flapping, a provider that keeps failing. Every attempt
            # is a paid response; stop.
            self._resolve(request, InjectOutcome.DROPPED)
            await self._log.awarning(
                "coord.inject_turn_dropped",
                reason="too_many_attempts",
                dedup_key=request.dedup_key,
                attempts=request.attempts,
            )
            return
        self._disarm_expiry(request)
        request.epoch = self._listener()
        # This attempt's sending facts start empty: a tool-only repeat must
        # not inherit the previous attempt's audio (`_mark_heard_check`).
        request.last_audio_at = None
        request.playhead_end = None
        request.attempts += 1
        prompt = request.prompt
        if request.attempts > 1:
            # The model already has this prompt and its own cut-off answer
            # in the conversation; without a word it says "as I said".
            prompt = f"{self._status['inject_repeat_note']}\n{prompt}"
        self._inflight = request
        try:
            await self._fire_injected_turn(prompt, request.dedup_key)
        except Exception as exc:
            # The send failed (the session closed under us). Don't leave a
            # turn that will never end holding DIALOG: end it, and put the
            # request back; the session's return drains it.
            if self._inflight is request:
                self._inflight = None
            turn = self.current_turn
            if turn is not None and turn.source is TurnSource.INJECTED:
                with contextlib.suppress(Exception):
                    await self.interrupt()
                if self.current_turn is turn:
                    # interrupt() itself failed midway (the dead socket
                    # again): clear what it didn't.
                    self.current_turn = None
                    self._current_injected_dedup_key = None
                    self._bind_turn()
                    with contextlib.suppress(Exception):
                        await self._release_dialog()
            requeued = self._requeue_head(request, why="fire_failed")
            await logger.awarning(
                "coord.inject_turn_fire_failed",
                dedup_key=request.dedup_key,
                error=type(exc).__name__,
                requeued=requeued,
            )
            raise

    def _begin_confirm(self, request: _InjectedRequest) -> None:
        """The injected turn for `request` ended normally: confirm the
        client heard it before calling it delivered."""
        self._unconfirmed = request
        self._confirm_task = asyncio.get_running_loop().create_task(
            self._confirm_delivery(request), name="coord.inject_confirm"
        )

    async def _confirm_delivery(self, request: _InjectedRequest) -> None:
        """Wait until the client has played the turn (our playhead), then
        ask the server whether that client received it all (a ping). The
        model streams faster than real time, so when the turn ends on the
        server the walkie may still have seconds of it to play; and a
        Wi-Fi drop the server hasn't noticed yet swallows audio without an
        error. Delivered: resolve and drain the next. Not: back to the
        head of the queue, and nothing fires into the same connection
        again (`_failed_epoch`)."""
        wait_s = 0.0
        try:
            if request.plays_at is None and not request.ran_tool:
                # The response said nothing and did nothing (it failed, or
                # was empty): nothing was heard. Fired again, up to
                # `_MAX_ATTEMPTS`, into the same connection.
                heard, by = False, "silent"
            else:
                wait_s = min(
                    max(0.0, self._client_playhead_remaining_s()), self._CONFIRM_PLAYBACK_CAP_S
                )
                if wait_s > 0:
                    await asyncio.sleep(wait_s)
                heard, by = await self._client_heard(request)
        except Exception:
            await logger.aexception("coord.inject_confirm_failed", dedup_key=request.dedup_key)
            heard, by = False, "confirm_error"
        if self._unconfirmed is not request:
            return  # settled meanwhile: a press, the client leaving, close()
        self._unconfirmed = None
        self._confirm_task = None
        waited_s = round(time.monotonic() - request.queued_at, 1)
        try:
            if heard:
                self._resolve(request, InjectOutcome.DELIVERED)
                await logger.ainfo(
                    "coord.inject_turn_delivered",
                    by=by,
                    dedup_key=request.dedup_key,
                    waited_s=waited_s,
                    playback_ms=int(wait_s * 1000),
                    attempts=request.attempts,
                    epoch=request.epoch,
                )
                await self._drain_waiting("playback_confirmed")
                return
            if (
                by not in ("silent", "confirm_error")
                and request.epoch is not None
                and request.epoch == self._listener()
            ):
                self._failed_epoch = request.epoch
            if by in ("client_left", "no_pong"):
                self._mark_heard_check(request)
            requeued = self._requeue_head(request, why=by)
            await logger.ainfo(
                "coord.inject_turn_undelivered",
                reason=by,
                dedup_key=request.dedup_key,
                requeued=requeued,
                epoch=request.epoch,
                listener=self._listener(),
                heard_check=request.heard_check,
            )
            await self._drain_waiting("undelivered")
        finally:
            # What this turn parked waited for the next one (T1.44); the
            # next has fired (DIALOG parks it now) or isn't coming.
            await self._release_content_hold(_HOLD_INJECT_QUEUE)

    async def _client_heard(self, request: _InjectedRequest) -> tuple[bool, str]:
        """(heard, how): `pong`, or `presence` with no server to ping
        (tests); or why not: `client_left`, `no_pong`."""
        epoch = request.epoch
        if epoch is None or self._listener() != epoch:
            return False, "client_left"
        confirm = self._confirm_client_received
        if confirm is None:
            return True, "presence"
        try:
            # The server bounds its ping itself; this is the backstop.
            async with asyncio.timeout(self._CONFIRM_PING_TIMEOUT_S + 5.0):
                received = await confirm(epoch, self._CONFIRM_PING_TIMEOUT_S)
        except TimeoutError:
            await logger.awarning(
                "coord.inject_confirm_backstop_timeout",
                dedup_key=request.dedup_key,
                epoch=epoch,
            )
            received = False
        return (True, "pong") if received else (False, "no_pong")

    def _heard_at_press(self, request: _InjectedRequest, turn: Turn | None) -> bool:
        """At a press: had the client started playing this turn? Its first
        audio's place on the playhead says; a turn that only ran a tool
        did its job. A drained turn queues behind the previous answer, and
        the press empties the client's buffer, so it may never have
        started."""
        if request.ran_tool or (turn is not None and turn.tool_calls > 0):
            return True
        return request.plays_at is not None and time.monotonic() >= request.plays_at

    async def _settle_by_press(self) -> None:
        """A press: an injected turn the client had started playing was
        heard (the user is there and chose to talk); one it hadn't goes
        back to the head of the queue and follows the user's turn."""
        live = self._inflight
        turn = self.current_turn
        if live is not None and turn is not None and turn.source is TurnSource.INJECTED:
            self._inflight = None  # `interrupt()` would put it back
            await self._settle(live, heard=self._heard_at_press(live, turn), by="press")
        said = self._unconfirmed
        if said is not None:
            self._unconfirmed = None
            self._cancel_confirm_task()
            await self._settle(said, heard=self._heard_at_press(said, None), by="press")
            await self._release_content_hold(_HOLD_INJECT_QUEUE)

    async def _settle(self, request: _InjectedRequest, *, heard: bool, by: str) -> None:
        if heard:
            self._resolve(request, InjectOutcome.DELIVERED)
            await logger.ainfo(
                "coord.inject_turn_delivered",
                by=by,
                dedup_key=request.dedup_key,
                waited_s=round(time.monotonic() - request.queued_at, 1),
                attempts=request.attempts,
            )
            return
        requeued = self._requeue_head(request, why=f"{by}_before_audio")
        await logger.ainfo(
            "coord.inject_turn_undelivered",
            reason=f"{by}_before_audio",
            dedup_key=request.dedup_key,
            requeued=requeued,
        )

    def _cancel_confirm_task(self) -> None:
        task = self._confirm_task
        self._confirm_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    async def _cut_off_undelivered(self, reason: str) -> None:
        """The client left (or was replaced): an injected turn it was
        hearing, or hadn't finished playing, wasn't heard. Cut the live
        one (cancel the response, end the turn) and put both back at the
        head of the queue, the earlier first, to be said whole later."""
        live = self._inflight
        turn = self.current_turn
        if live is not None and turn is not None and turn.source is TurnSource.INJECTED:
            # Detached first, so `interrupt()` leaves it to us.
            self._inflight = None
            await self.interrupt()
            requeued = self._requeue_head(live, why=reason)
            await logger.ainfo(
                "coord.inject_turn_cut_off",
                reason=reason,
                dedup_key=live.dedup_key,
                requeued=requeued,
            )
        said = self._unconfirmed
        if said is not None:
            self._unconfirmed = None
            self._cancel_confirm_task()
            self._mark_heard_check(said)
            requeued = self._requeue_head(said, why=reason)
            await logger.ainfo(
                "coord.inject_turn_undelivered",
                reason=reason,
                dedup_key=said.dedup_key,
                requeued=requeued,
                heard_check=said.heard_check,
            )
        await self._release_content_hold(_HOLD_INJECT_QUEUE)
        # A newer client may already be there (an eviction).
        await self._drain_waiting("cut_off")

    async def _drop_undelivered(self) -> None:
        """`close()`: resolve every turn not yet heard as DROPPED. One the
        client finished playing (its confirmation pending) counts as
        heard: a reload must not repeat it."""
        said = self._unconfirmed
        self._unconfirmed = None
        self._cancel_confirm_task()
        if said is not None and self._client_playhead_remaining_s() <= 0:
            await self._settle(said, heard=True, by="close_played")
            said = None
        pending = [*self._injected_queue]
        self._injected_queue = []
        for request in (self._inflight, said):
            if request is not None:
                pending.append(request)
        self._inflight = None
        if self._hello_wakeup is not None:
            self._hello_wakeup.cancel()
            self._hello_wakeup = None
        for task in list(self._drain_tasks):
            task.cancel()
        for request in pending:
            self._resolve(request, InjectOutcome.DROPPED)
        if pending:
            await logger.ainfo(
                "coord.inject_turn_dropped",
                reason="shutdown",
                count=len(pending),
                dedup_keys=[r.dedup_key for r in pending],
            )

    async def _fire_injected_turn(self, prompt: str, dedup_key: str | None) -> None:
        """Actually create the INJECTED turn, acquire DIALOG, send prompt.
        Caller guarantees `self.current_turn is None` and a connected
        provider (without one the prompt goes nowhere and the turn never
        ends, holding DIALOG and every later inject)."""
        # Synthesize the Turn. Skills pass a plain string; the framework
        # wraps it in a TurnSource.INJECTED turn that the rest of the
        # coordinator treats like any other in-response turn — audio
        # deltas, audio_done, response_done all flow through the same
        # handlers and clean up at the terminal barrier.
        turn = self._turn_factory.create(
            source=TurnSource.INJECTED, initial_state=TurnState.IN_RESPONSE
        )
        self.current_turn = turn
        self._bind_turn()
        self.response_cancelled = False

        interface_name = f"turn.dialog.{self._tid() or 'unknown'}"
        self._dialog_interface_name = interface_name
        self._current_injected_dedup_key = dedup_key

        async def _on_stop() -> None:
            # Fired when FM delivers NONE/MUST_STOP to the observer —
            # i.e. when the coordinator releases the DIALOG activity.
            # The turn-end bookkeeping (current_turn clear, summary,
            # status) happens in `_apply_side_effects` or `interrupt`;
            # this callback is a no-op placeholder that keeps the
            # DialogObserver contract satisfied.
            pass

        activity = Activity(
            channel=Channel.DIALOG,
            interface_name=interface_name,
            content_type=ContentType.NONMIXABLE,
            observer=DialogObserver(interface_name=interface_name, on_stop=_on_stop),
        )

        # Was anything producing audio that this turn preempts? Only then
        # does the client's buffer hold audio that must not trail into the
        # narration. Otherwise the buffer holds the tail of the previous
        # turn's spoken answer (the model streams far faster than real
        # time), and clearing it guillotines that answer: a queued inject
        # drained at turn end used to cut "Es Northern Sky, de Nick
        # Drake" to "Es..." (2026-10-10). Without a clear, the narration
        # queues behind the answer on the client.
        content = self._content_obs
        preempts_audio = (
            content is not None and content.task is not None and not content.task.done()
        ) or self._claim_obs is not None
        await self._log.ainfo(
            "coord.inject_turn",
            prompt_len=len(prompt),
            interface=interface_name,
            dedup_key=dedup_key,
            preempts_audio=preempts_audio,
        )
        await self._focus_manager.acquire(activity)
        await self._focus_manager.wait_drained()
        if preempts_audio:
            # The content stream is now cancelled + pump dead. Flush the
            # chunks still in the client's audio queue so preempted book
            # audio doesn't trail into the injected narration.
            await self._send_audio_clear()
        # Clear any stale FACTORY owner on SpeakingState (Stage 1f fix).
        # The preempted pump raised CancelledError without releasing its
        # speaker-owner label, so without this the client sees one
        # unbroken `model_speaking=True` span from content → narration
        # with no transition cue, and the injected turn's audio_delta
        # skips the INJECTED acquire (because `is_speaking` is already
        # True). force_release is a no-op when owner is already None
        # (inject_turn from idle with no content playing).
        await self._speaking_state.force_release()

        if self.current_turn is not turn:
            # A press or a disconnect ended this turn while focus was being
            # taken (they settled its request: said later, or heard). A
            # prompt sent now would start a response nobody waits for:
            # paid, and played as the next press's answer.
            await logger.ainfo(
                "coord.inject_turn_superseded",
                dedup_key=dedup_key,
                interface=interface_name,
            )
            return

        # Send the prompt + ask the model to respond. The model narrates
        # in persona voice; subsequent `on_audio_delta` / `on_audio_done`
        # / `on_response_done` flow through the normal turn handlers.
        await self._provider.send_conversation_message(prompt)
        await self._provider.request_response()

    async def _release_dialog(self) -> None:
        """Release any held DIALOG Activity. Idempotent. Called from turn
        cleanup paths (`_apply_side_effects`, `interrupt`,
        `on_session_disconnected`).
        """
        iface = self._dialog_interface_name
        if iface is None:
            return
        self._dialog_interface_name = None
        # Clear the in-flight dedup key alongside the activity — a
        # re-enqueue with the same key is now allowed.
        self._current_injected_dedup_key = None
        await self._focus_manager.release(Channel.DIALOG, iface)
        await self._focus_manager.wait_drained()

    async def _maybe_fire_completion_prompt(
        self, stream: AudioStream, parent_turn_id: str | None
    ) -> bool:
        """After natural stream end, send on_complete_prompt under a synthetic turn.

        Returns True iff the prompt was actually fired (a synthetic turn was
        created and request_response sent). Caller uses the return value to
        decide whether `model_speaking` ownership transferred to the synthetic
        turn (True) or stayed with the caller's stream (False).

        Order matters for low dead-air latency:
        1. Send the prompt + request_response immediately so the LLM starts
           generating during the silence below (overlapping latency with audio).
        2. Send `completion_silence_ms` of silence — covers model first-token
           latency. Once silence ends, the model's audio deltas (queued by the
           provider receive loop) play seamlessly afterward via on_audio_delta.

        Returns False when:
        - The stream has no prompt (most streams).
        - `response_cancelled` flipped while the stream was finishing (user
          pressed PTT — let their new turn proceed).
        - A new turn is already in progress (race won by the user's PTT).
        """
        if not stream.on_complete_prompt:
            return False
        if self.response_cancelled:
            await logger.ainfo(
                "coord.completion_prompt_skipped",
                turn=parent_turn_id,
                reason="response_cancelled",
            )
            return False
        if self.current_turn is not None:
            await logger.ainfo(
                "coord.completion_prompt_skipped",
                turn=parent_turn_id,
                reason="turn_in_progress",
            )
            return False
        if not self._session_up:
            # The stream ended during a reconnect: the prompt would go
            # nowhere and the synthetic turn would never end, keeping
            # model_speaking on and every inject queued behind it.
            await logger.ainfo(
                "coord.completion_prompt_skipped",
                turn=parent_turn_id,
                reason="no_session",
            )
            return False

        self.current_turn = self._turn_factory.create(
            source=TurnSource.COMPLETION, initial_state=TurnState.IN_RESPONSE
        )
        self._bind_turn()
        self.response_cancelled = False
        await self._log.ainfo(
            "coord.completion_turn_started",
            parent_turn=parent_turn_id,
            prompt_len=len(stream.on_complete_prompt),
            silence_ms=stream.completion_silence_ms,
        )
        # Fire the request FIRST so the LLM begins generating concurrently
        # with the silence buffer below (covers first-token latency).
        await self._provider.send_conversation_message(stream.on_complete_prompt)
        await self._provider.request_response()
        if stream.completion_silence_ms > 0:
            sample_rate, channels, bytes_per_sample = 24000, 1, 2
            silence = b"\x00" * (
                sample_rate * channels * bytes_per_sample * stream.completion_silence_ms // 1000
            )
            await self._send_audio(silence)
        # Transfer speaker ownership FACTORY -> COMPLETION. No notify fires —
        # the client already sees model_speaking=true; the synthetic turn's
        # on_audio_done will clear it normally.
        self._speaking_state.transfer(SpeakingOwner.FACTORY, SpeakingOwner.COMPLETION)
        return True
