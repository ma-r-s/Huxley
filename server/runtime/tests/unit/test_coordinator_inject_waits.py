"""Proactive turns wait for a listener (T1.44).

Regression tests for the 2026-10-12 finding (docs/triage.md T1.44): an
injected turn went ahead with no client connected, so it was spoken to
nobody (a reminder at boot with `HUXLEY_PERSONA_AT_BOOT`, or whenever the
walkie dropped off Wi-Fi). Now it waits, in order, until a client can hear
it, unless its expiry passes first; a turn cut off by a disconnect is said
again, whole.

Each test drives a real `TurnCoordinator` + `FocusManager` with a stub
provider and `_Server`, a stand-in for the AudioServer's side: the
listener epoch (a number per connection, None with no client) and the
confirming ping (the pong proves the client received everything sent
before it).
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from structlog.testing import capture_logs

from huxley.focus.manager import FocusManager
from huxley.turn.coordinator import (
    TurnCoordinator,
    TurnSource,
    TurnState,
    turn_waits_forbidden,
)
from huxley.voice.stub import StubVoiceProvider
from huxley_sdk import (
    DEFAULT_INJECT_EXPIRY,
    AudioStream,
    ClaimEndReason,
    InjectOutcome,
    InjectPriority,
    InputClaim,
    ToolResult,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable


async def _until(cond: Callable[[], bool], timeout_s: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while not cond():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.005)


def _said(provider: StubVoiceProvider) -> list[str]:
    """Every prompt the coordinator sent the model, in order."""
    return [s[1] for s in provider.sent if s[0] == "send_conversation_message"]


def _waiting(coordinator: TurnCoordinator) -> list[str]:
    return [r.prompt for r in coordinator._injected_queue]


async def _speak(coordinator: TurnCoordinator, nbytes: int = 480) -> None:
    """The model says something short (480 bytes = 10 ms) and ends its
    response: the injected turn in flight ends normally."""
    await coordinator.on_audio_delta(b"\x00" * nbytes)
    await coordinator.on_audio_done()
    await coordinator.on_response_done()


class _Server:
    """The AudioServer as the coordinator sees it: who is listening (an
    epoch per connection, once its hello is out) and the confirming ping."""

    def __init__(self) -> None:
        self.epoch: int | None = None
        self._next = 0
        self.pong = True
        self.pings: list[int] = []
        self.gate: asyncio.Event | None = None

    def listener(self) -> int | None:
        return self.epoch

    async def received(self, epoch: int, _timeout_s: float) -> bool:
        self.pings.append(epoch)
        if self.gate is not None:
            await self.gate.wait()
        return self.pong and epoch == self.epoch

    async def connect(self, coordinator: TurnCoordinator) -> None:
        self._next += 1
        self.epoch = self._next
        await coordinator.on_client_presence(True)

    async def leave(self, coordinator: TurnCoordinator) -> None:
        self.epoch = None
        await coordinator.on_client_presence(False)


@pytest.fixture
def provider() -> StubVoiceProvider:
    p = StubVoiceProvider()
    p._connected = True
    return p


@pytest.fixture
def server() -> _Server:
    return _Server()


@pytest.fixture
def mocks(provider: StubVoiceProvider, server: _Server) -> dict[str, Any]:
    return {
        "send_audio": AsyncMock(),
        "send_audio_clear": AsyncMock(),
        "send_status": AsyncMock(),
        "send_model_speaking": AsyncMock(),
        "send_dev_event": AsyncMock(),
        "provider": provider,
        "dispatch_tool": AsyncMock(return_value=ToolResult(output="{}")),
        "listener_epoch": server.listener,
        "confirm_client_received": server.received,
    }


@pytest.fixture
async def focus_manager() -> AsyncIterator[FocusManager]:
    fm = FocusManager.with_default_channels()
    fm.start()
    yield fm
    await fm.stop()


@pytest.fixture
async def coordinator(
    mocks: dict[str, Any], focus_manager: FocusManager
) -> AsyncIterator[TurnCoordinator]:
    """No client connected yet, as at boot with `HUXLEY_PERSONA_AT_BOOT`
    or while the walkie is off Wi-Fi."""
    coord = TurnCoordinator(**mocks, focus_manager=focus_manager)
    yield coord
    await coord.close()


async def _press(coordinator: TurnCoordinator) -> None:
    """A committed press, as the walkie sends it."""
    await coordinator.on_ptt_start()
    assert coordinator.current_turn is not None
    coordinator.current_turn.user_audio_bytes = 300 * 48
    await coordinator.on_ptt_stop()


class TestWaitsForAListener:
    async def test_not_spoken_without_a_client_then_spoken_when_one_connects(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """The T1.44 regression: before, this fired at once into no client."""
        await coordinator.inject_turn("Es hora de la pastilla.")

        assert coordinator.current_turn is None
        assert _said(provider) == []
        assert _waiting(coordinator) == ["Es hora de la pastilla."]

        await server.connect(coordinator)

        assert _said(provider) == ["Es hora de la pastilla."]
        assert coordinator.current_turn is not None
        assert coordinator.current_turn.source is TurnSource.INJECTED

    async def test_inject_and_wait_reports_delivered_after_playback_and_a_pong(
        self, coordinator: TurnCoordinator, server: _Server
    ) -> None:
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Llamada de Ana."))
        await asyncio.sleep(0.02)
        assert not task.done()

        await server.connect(coordinator)
        await _speak(coordinator)

        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DELIVERED
        assert server.pings == [1]

    async def test_presence_is_read_live_not_cached(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """An app being started isn't current and misses presence calls
        (critic B2): the gate reads the server, so a client that left
        without telling this coordinator gets nothing."""
        server.epoch = 1
        await coordinator.on_client_presence(True)
        server.epoch = None  # left; the call went to another app

        await coordinator.inject_turn("Aviso.")

        assert _said(provider) == []
        assert _waiting(coordinator) == ["Aviso."]

    async def test_a_client_leaving_holds_new_turns_at_once(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """No grace for turns (content gets 5 s): nothing is lost by waiting."""
        await server.connect(coordinator)
        await server.leave(coordinator)

        await coordinator.inject_turn("Aviso.")

        assert _said(provider) == []
        assert len(coordinator._injected_queue) == 1


class TestAbandonedPress:
    """A client that leaves mid-press (no ptt_stop) ends that press (T1.67).

    Before, the turn stayed LISTENING until the next press: every
    proactive turn waited behind it, and its audio stayed in the model's
    input buffer to go out with the next press."""

    async def test_a_press_the_client_left_is_dropped(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        await server.connect(coordinator)
        await coordinator.on_ptt_start()
        assert coordinator.current_turn is not None
        provider.sent.clear()

        with capture_logs() as logs:
            await server.leave(coordinator)

        assert coordinator.current_turn is None
        assert ("cancel_current_response",) in provider.sent  # input buffer cleared
        assert any(e["event"] == "coord.press_abandoned" for e in logs)

    async def test_a_proactive_turn_no_longer_waits_for_the_next_press(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        await server.connect(coordinator)
        await coordinator.on_ptt_start()
        await server.leave(coordinator)

        await coordinator.inject_turn("Es hora de la pastilla.")
        await server.connect(coordinator)

        assert _said(provider) == ["Es hora de la pastilla."]

    async def test_a_committed_press_is_left_to_its_answer(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """Only a press never committed is dropped: one already sent gets
        its answer (said again to the client that comes back, as before)."""
        await server.connect(coordinator)
        await _press(coordinator)
        provider.sent.clear()

        await server.leave(coordinator)

        assert coordinator.current_turn is not None
        assert ("cancel_current_response",) not in provider.sent

    async def test_a_new_press_clears_the_audio_of_one_never_committed(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        await server.connect(coordinator)
        await coordinator.on_ptt_start()
        provider.sent.clear()

        await coordinator.on_ptt_start()  # no ptt_stop in between

        assert ("cancel_current_response",) in provider.sent
        assert coordinator.current_turn is not None


class TestExpiry:
    async def test_expires_while_waiting_and_is_never_said(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        task = asyncio.create_task(
            coordinator.inject_turn_and_wait(
                "Es hora de la pastilla.", expires_after=timedelta(seconds=0.05)
            )
        )
        with capture_logs() as logs:
            assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.EXPIRED
        assert coordinator._injected_queue == []
        assert any(e["event"] == "coord.inject_turn_expired" for e in logs)

        await server.connect(coordinator)
        assert _said(provider) == []

    async def test_the_default_expiry_is_ten_minutes_and_none_never_expires(
        self, coordinator: TurnCoordinator
    ) -> None:
        loop = asyncio.get_running_loop()
        await coordinator.inject_turn("aviso")
        await coordinator.inject_turn("mensaje", expires_after=None)

        default, forever = coordinator._injected_queue
        assert timedelta(minutes=10) == DEFAULT_INJECT_EXPIRY
        assert default.expires_at is not None
        assert abs(default.expires_at - (loop.time() + 600)) < 1.0
        assert forever.expires_at is None
        assert forever.expiry is None

    async def test_a_live_turn_is_never_cut_for_its_expiry(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        await server.connect(coordinator)
        task = asyncio.create_task(
            coordinator.inject_turn_and_wait("Aviso.", expires_after=timedelta(seconds=0.02))
        )
        await _until(lambda: _said(provider) == ["Aviso."])
        await asyncio.sleep(0.05)  # past the deadline while being said
        await _speak(coordinator)

        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DELIVERED


class TestOrder:
    async def test_waiting_turns_are_said_in_order_one_at_a_time(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        for prompt in ("uno", "dos", "tres"):
            await coordinator.inject_turn(prompt)

        await server.connect(coordinator)
        assert _said(provider) == ["uno"]

        await _speak(coordinator)
        # "dos" waits until the client has played "uno" (and answered a ping).
        await _until(lambda: _said(provider) == ["uno", "dos"])
        await _speak(coordinator)
        await _until(lambda: _said(provider) == ["uno", "dos", "tres"])
        await _speak(coordinator)
        await _until(lambda: coordinator._unconfirmed is None)
        assert server.pings == [1, 1, 1]

    async def test_the_next_turn_waits_for_the_previous_to_be_heard(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        server.gate = asyncio.Event()
        await server.connect(coordinator)
        await coordinator.inject_turn("uno")
        await _speak(coordinator)

        await coordinator.inject_turn("dos")
        await asyncio.sleep(0.05)
        assert _said(provider) == ["uno"], "the ping for 'uno' is not answered yet"

        server.gate.set()
        await _until(lambda: _said(provider) == ["uno", "dos"])


class TestDedup:
    async def test_a_same_key_turn_replaces_the_waiting_one_in_place(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        first = asyncio.create_task(
            coordinator.inject_turn_and_wait("pastilla v1", dedup_key="r1")
        )
        await asyncio.sleep(0)
        await coordinator.inject_turn("mensaje de Ana")
        await coordinator.inject_turn("pastilla v2", dedup_key="r1")

        assert await asyncio.wait_for(first, timeout=1.0) is InjectOutcome.DROPPED
        assert _waiting(coordinator) == ["pastilla v2", "mensaje de Ana"]

        await server.connect(coordinator)
        assert _said(provider) == ["pastilla v2"]

    async def test_a_same_key_turn_while_one_is_being_heard_is_dropped(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        server.gate = asyncio.Event()
        await server.connect(coordinator)
        await coordinator.inject_turn("pastilla", dedup_key="r1")
        await _speak(coordinator)  # said, awaiting confirmation

        outcome = await coordinator.inject_turn_and_wait("pastilla otra vez", dedup_key="r1")

        assert outcome is InjectOutcome.DROPPED
        server.gate.set()
        await _until(lambda: coordinator._unconfirmed is None)
        assert _said(provider) == ["pastilla"]


class TestCutOff:
    @pytest.fixture(autouse=True)
    def _no_device_hello(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """These clients send no `device.hello` (an older build, the PWA):
        a turn cut after it was all sent is repeated once the short wait
        for that hello runs out (TestHeardAfterDrop has the hello)."""
        monkeypatch.setattr(TurnCoordinator, "_HELLO_WAIT_S", 0.01)

    async def test_a_client_leaving_mid_turn_cuts_it_and_it_is_said_whole_later(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        await server.connect(coordinator)
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Es hora de la pastilla."))
        await _until(lambda: coordinator.current_turn is not None)
        await coordinator.on_audio_delta(b"\x00" * 480)  # half said

        await server.leave(coordinator)

        assert coordinator.current_turn is None
        assert ("cancel_current_response",) in provider.sent
        assert _waiting(coordinator) == ["Es hora de la pastilla."]
        assert not task.done()

        await server.connect(coordinator)
        first, again = _said(provider)
        assert first == "Es hora de la pastilla."
        assert again.endswith("Es hora de la pastilla.")
        assert "did not hear" in again, "the model is told it wasn't heard"
        await _speak(coordinator)
        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DELIVERED

    async def test_a_client_leaving_before_playback_ends_means_not_delivered(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """The model streams faster than real time: the turn ends on the
        server while the walkie still has seconds of it to play."""
        await server.connect(coordinator)
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Aviso largo."))
        await _until(lambda: coordinator.current_turn is not None)
        await _speak(coordinator, nbytes=48_000)  # 1 s still to play

        await server.leave(coordinator)

        assert _waiting(coordinator) == ["Aviso largo."]
        await server.connect(coordinator)
        await _until(lambda: len(_said(provider)) == 2)  # after the hello wait
        await _speak(coordinator)
        assert await asyncio.wait_for(task, timeout=2.0) is InjectOutcome.DELIVERED

    async def test_evicted_after_the_turn_before_the_ping_is_not_delivered(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """The critic's test: the walkie reconnects (evicting its dead socket)
        after the turn ended and before the ping. A pong from the new
        connection proves nothing about audio sent to the old one: not
        delivered, said exactly once more, to the new connection."""
        await server.connect(coordinator)
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Aviso."))
        await _until(lambda: coordinator.current_turn is not None)
        await _speak(coordinator, nbytes=4_800)  # 100 ms still to play
        server.epoch = 2  # replaced, no presence call yet

        # The confirmation finds a different listener: not delivered, put
        # back, and (the new listener being ready) fired again at once;
        # the handshake's presence call below then finds nothing to do.
        await _until(lambda: _waiting(coordinator) == ["Aviso."] or len(_said(provider)) == 2)
        assert not task.done()
        server._next = 2
        await coordinator.on_client_presence(True)  # the new client's handshake

        await _until(lambda: len(_said(provider)) == 2)
        await _speak(coordinator)
        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DELIVERED
        assert len(_said(provider)) == 2
        assert server.pings[-1] == 2

    async def test_the_coordinator_itself_checks_who_it_said_it_to(
        self,
        coordinator: TurnCoordinator,
        provider: StubVoiceProvider,
        server: _Server,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Even a ping answered by whoever is current (the first draft's
        server) must not deliver a turn said to an earlier connection."""

        async def any_pong(epoch: int, _timeout_s: float) -> bool:
            server.pings.append(epoch)
            return True

        monkeypatch.setattr(coordinator, "_confirm_client_received", any_pong)
        await server.connect(coordinator)
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Aviso."))
        await _until(lambda: coordinator.current_turn is not None)
        await _speak(coordinator, nbytes=4_800)
        server.epoch = 2  # replaced before the confirmation

        await _until(lambda: len(_said(provider)) == 2)
        assert not task.done()
        assert server.pings == [], "no ping for a connection that is gone"

    async def test_an_unanswered_ping_is_not_delivered_and_waits_for_a_new_connection(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """A dead socket the server hasn't noticed: no pong (the server
        then aborts it). Nothing fires again into the same connection."""
        await server.connect(coordinator)
        server.pong = False
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Aviso."))
        await _until(lambda: coordinator.current_turn is not None)
        await _speak(coordinator)

        await _until(lambda: _waiting(coordinator) == ["Aviso."])
        await asyncio.sleep(0.05)
        assert len(_said(provider)) == 1, "no second try into the same socket"

        server.pong = True
        await server.leave(coordinator)  # the abort
        await server.connect(coordinator)  # the walkie is back
        await _until(lambda: len(_said(provider)) == 2)
        await _speak(coordinator)
        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DELIVERED

    async def test_a_ping_that_never_returns_is_not_delivered(
        self,
        coordinator: TurnCoordinator,
        server: _Server,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(TurnCoordinator, "_CONFIRM_PING_TIMEOUT_S", -4.95)  # backstop 50 ms
        server.gate = asyncio.Event()  # never set
        await server.connect(coordinator)
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Aviso."))
        await _until(lambda: coordinator.current_turn is not None)
        await _speak(coordinator)

        await _until(lambda: _waiting(coordinator) == ["Aviso."])
        assert not task.done()

    async def test_a_session_drop_mid_turn_says_it_again(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        await server.connect(coordinator)
        await coordinator.inject_turn("Aviso.")
        await coordinator.on_audio_delta(b"\x00" * 480)

        await coordinator.on_session_disconnected()
        assert _waiting(coordinator) == ["Aviso."]

        await coordinator.on_session_connected()
        assert len(_said(provider)) == 2

    async def test_a_press_into_a_playing_turn_counts_as_heard(
        self, coordinator: TurnCoordinator, server: _Server
    ) -> None:
        await server.connect(coordinator)
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Aviso."))
        await _until(lambda: coordinator.current_turn is not None)
        await coordinator.on_audio_delta(b"\x00" * 4_800)  # playing now

        await coordinator.on_ptt_start()

        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DELIVERED
        assert coordinator._injected_queue == []

    async def test_a_press_before_the_turn_started_playing_says_it_after(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """Critic B3: a drained turn queues behind the previous answer on the
        client; the press empties the buffer before a sample of it played.
        It follows the user's turn instead of counting as heard."""
        await server.connect(coordinator)
        await _press(coordinator)
        await coordinator.inject_turn("Aviso.")  # waits behind the answer
        await coordinator.on_audio_delta(b"\x00" * 96_000)  # a 2 s answer
        await coordinator.on_audio_done()
        await coordinator.on_response_done()  # turn ends: "Aviso." fires
        assert _said(provider) == ["Aviso."]
        await coordinator.on_audio_delta(b"\x00" * 480)  # queued behind the answer

        await coordinator.on_ptt_start()  # 2 s of answer still unplayed

        assert _waiting(coordinator) == ["Aviso."]
        assert coordinator.current_turn is not None
        coordinator.current_turn.user_audio_bytes = 300 * 48
        await coordinator.on_ptt_stop()
        await _speak(coordinator)  # the user's turn ends
        assert len(_said(provider)) == 2

    async def test_a_press_after_a_tool_only_turn_does_not_run_it_again(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """ "Call resume now, say nothing" after an answer: the turn only runs
        a tool, then awaits its confirmation behind the answer's tail. A
        press then must not put it back (it would resume the music again
        after the user's turn)."""
        await server.connect(coordinator)
        await _press(coordinator)
        await coordinator.inject_turn("Llama a resume, no digas nada.")
        await coordinator.on_audio_delta(b"\x00" * 96_000)  # a 2 s answer
        await coordinator.on_audio_done()
        await coordinator.on_response_done()  # the inject fires
        await coordinator.on_tool_call("c1", "music_control", {"action": "resume"})
        await coordinator.on_response_done()  # the tool's round
        await coordinator.on_response_done()  # the follow-up: says nothing
        assert coordinator._unconfirmed is not None

        await coordinator.on_ptt_start()  # during the answer's tail

        assert coordinator._unconfirmed is None
        assert coordinator._injected_queue == []
        assert _said(provider) == ["Llama a resume, no digas nada."]

    async def test_a_cut_off_turn_past_its_expiry_is_not_said_again(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        await server.connect(coordinator)
        task = asyncio.create_task(
            coordinator.inject_turn_and_wait("Aviso.", expires_after=timedelta(seconds=0.02))
        )
        await _until(lambda: coordinator.current_turn is not None)
        await asyncio.sleep(0.05)

        await server.leave(coordinator)

        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.EXPIRED
        await server.connect(coordinator)
        assert _said(provider) == ["Aviso."]


class TestRaces:
    async def test_a_press_while_focus_is_taken_sends_no_prompt(
        self,
        coordinator: TurnCoordinator,
        provider: StubVoiceProvider,
        server: _Server,
        focus_manager: FocusManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Second critic: a press while the injected turn takes DIALOG focus
        replaced the turn, yet the prompt and response.create still went
        out; the orphan response then played as the press's answer."""
        await coordinator.inject_turn("Aviso.")
        server.epoch = 1
        acquire = focus_manager.acquire
        pressed = False

        async def press_during_acquire(activity: Any) -> None:
            nonlocal pressed
            if not pressed:
                pressed = True
                await coordinator.on_ptt_start()
            await acquire(activity)

        monkeypatch.setattr(focus_manager, "acquire", press_during_acquire)
        await coordinator.on_client_presence(True)

        assert pressed
        assert coordinator.current_turn is not None
        assert coordinator.current_turn.source is TurnSource.USER
        assert _said(provider) == [], "no prompt for a turn the press replaced"
        assert ("request_response",) not in provider.sent
        assert _waiting(coordinator) == ["Aviso."], "said after the user's turn"

    async def test_a_quick_tap_after_a_press_put_a_turn_back_drains_it(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """Second critic: a press put a not-yet-playing turn back, then was
        too short to commit; nothing drained it while the user sat there."""
        await server.connect(coordinator)
        await coordinator.inject_turn("Aviso.")
        assert coordinator.current_turn is not None  # live, no audio yet

        await coordinator.on_ptt_start()
        assert _waiting(coordinator) == ["Aviso."]
        await coordinator.on_ptt_stop()  # a tap: too short, dropped

        assert len(_said(provider)) == 2, "said again right away"
        assert coordinator.current_turn is not None
        assert coordinator.current_turn.source is TurnSource.INJECTED

    async def test_a_silent_response_is_not_delivered_and_is_retried(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """Second critic: a response with no audio and no tool (a failed
        one) counted as heard; a one-shot reminder was acked unheard."""
        await server.connect(coordinator)
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Cita a las tres."))
        await _until(lambda: coordinator.current_turn is not None)
        await coordinator.on_response_done()  # nothing said

        await _until(lambda: len(_said(provider)) == 2)
        assert not task.done()
        await _speak(coordinator)
        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DELIVERED

    async def test_attempts_are_capped(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """Every attempt is a paid response: a provider that keeps failing,
        or a link that keeps flapping, gets five."""
        await server.connect(coordinator)
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Aviso."))
        for attempt in range(1, TurnCoordinator._MAX_ATTEMPTS + 1):
            await _until(lambda n=attempt: len(_said(provider)) == n)
            await coordinator.on_response_done()  # silent again

        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DROPPED
        assert len(_said(provider)) == TurnCoordinator._MAX_ATTEMPTS
        assert coordinator._injected_queue == []

    async def test_a_failed_send_ends_the_turn_and_puts_it_back(
        self,
        coordinator: TurnCoordinator,
        provider: StubVoiceProvider,
        server: _Server,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Second critic: the session closed between the check and the
        send; the injected turn stayed in progress holding DIALOG, and the
        request was dropped."""
        await server.connect(coordinator)
        monkeypatch.setattr(
            provider,
            "send_conversation_message",
            AsyncMock(side_effect=ConnectionError),
        )

        with pytest.raises(ConnectionError):
            await coordinator.inject_turn("Aviso.")

        assert coordinator.current_turn is None
        assert coordinator._dialog_interface_name is None
        assert _waiting(coordinator) == ["Aviso."]

    async def test_a_skill_cancelling_mid_fire_leaves_no_half_made_turn(
        self,
        coordinator: TurnCoordinator,
        provider: StubVoiceProvider,
        server: _Server,
        focus_manager: FocusManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An ack cancels the reminder's delivery task while its turn is
        being created: the turn goes on, whole."""
        await server.connect(coordinator)
        acquire = focus_manager.acquire
        entered = asyncio.Event()
        release = asyncio.Event()

        async def slow_acquire(activity: Any) -> None:
            entered.set()
            await release.wait()
            await acquire(activity)

        monkeypatch.setattr(focus_manager, "acquire", slow_acquire)
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Aviso."))
        await entered.wait()
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

        await _until(lambda: _said(provider) == ["Aviso."])
        assert coordinator.current_turn is not None
        assert coordinator.current_turn.source is TurnSource.INJECTED
        await _speak(coordinator)
        await _until(lambda: coordinator.current_turn is None)


class TestTiers:
    async def test_a_more_urgent_turn_goes_first_when_the_client_returns(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """Second critic: a 30-second call announcement queued behind
        message announcements expired while the user listened to them.
        The most urgent tier goes first; first come first served within."""
        await coordinator.inject_turn("mensaje 1", expires_after=None)
        await coordinator.inject_turn("mensaje 2", expires_after=None)
        await coordinator.inject_turn(
            "llamada de Ana",
            priority=InjectPriority.BLOCK_BEHIND_COMMS,
            expires_after=timedelta(seconds=30),
        )

        await server.connect(coordinator)
        assert _said(provider) == ["llamada de Ana"]
        await _speak(coordinator)
        await _until(lambda: _said(provider) == ["llamada de Ana", "mensaje 1"])


class TestContentBetweenTurns:
    async def test_the_book_stays_parked_between_two_waiting_turns(
        self,
        coordinator: TurnCoordinator,
        mocks: dict[str, Any],
        provider: StubVoiceProvider,
        server: _Server,
    ) -> None:
        """Second critic: the next turn fires only once the previous one has
        played, and the book (or a real Spotify play) came back in
        between. It now stays parked until the last narration ends."""
        runs = 0

        async def _book() -> AsyncIterator[bytes]:
            while True:
                yield b"\x00" * 480
                await asyncio.sleep(0.005)

        def factory() -> AsyncIterator[bytes]:
            nonlocal runs
            runs += 1
            return _book()

        await server.connect(coordinator)
        mocks["dispatch_tool"].return_value = ToolResult(
            output="{}",
            side_effect=AudioStream(factory=factory, patience=timedelta(minutes=30)),
        )
        await _press(coordinator)
        await coordinator.on_tool_call("c1", "play", {})
        await coordinator.on_response_done()
        await _until(lambda: runs == 1)

        await coordinator.inject_turn("uno")  # parks the book
        await coordinator.inject_turn("dos")  # waits behind "uno"
        await _speak(coordinator, nbytes=4_800)  # "uno" ends; 100 ms to play

        await _until(lambda: _said(provider) == ["uno", "dos"])
        assert runs == 1, "the book did not play between the two"
        await _speak(coordinator)
        await _until(lambda: runs == 2)


class TestWaitCue:
    async def test_injected_turns_never_arm_the_waiting_cue(
        self, coordinator: TurnCoordinator, server: _Server
    ) -> None:
        await coordinator.inject_turn("uno")
        await server.connect(coordinator)  # fired from the queue
        assert not coordinator._wait_cue.armed
        await coordinator.on_tool_call("c1", "some_tool", {})
        assert not coordinator._wait_cue.armed
        await server.leave(coordinator)  # cut off
        assert not coordinator._wait_cue.armed
        await server.connect(coordinator)  # said again
        assert not coordinator._wait_cue.armed


class TestClaims:
    async def _start_call(self, coordinator: TurnCoordinator) -> None:
        async def _peer() -> AsyncIterator[bytes]:
            while True:
                yield b"\x00" * 480
                await asyncio.sleep(0.01)

        await coordinator.start_input_claim(
            InputClaim(on_mic_frame=AsyncMock(), speaker_source=_peer())
        )

    async def test_a_call_live_when_the_client_returns_holds_normal_turns(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        await server.connect(coordinator)
        await self._start_call(coordinator)
        await server.leave(coordinator)
        await coordinator.inject_turn("pastilla", priority=InjectPriority.BLOCK_BEHIND_COMMS)

        await server.connect(coordinator)
        assert _said(provider) == [], "the call is still live"

        await coordinator.cancel_active_claim(reason=ClaimEndReason.NATURAL)
        await _until(lambda: _said(provider) == ["pastilla"])

    async def test_preempt_goes_through_a_live_call_when_the_client_returns(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        await server.connect(coordinator)
        await self._start_call(coordinator)
        await server.leave(coordinator)
        await coordinator.inject_turn("mensaje")
        await coordinator.inject_turn("alarma", priority=InjectPriority.PREEMPT)

        await server.connect(coordinator)

        assert _said(provider) == ["alarma"]
        assert _waiting(coordinator) == ["mensaje"]


class TestContent:
    async def test_a_held_stream_stays_parked_until_the_narration_ends(
        self,
        coordinator: TurnCoordinator,
        mocks: dict[str, Any],
        provider: StubVoiceProvider,
        server: _Server,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The client is back: the waiting turn's DIALOG parks the content
        first, so the book doesn't play for a tick before the narration."""
        monkeypatch.setattr(TurnCoordinator, "_CLIENT_ABSENT_GRACE_S", 0.01)
        runs = 0

        async def _book() -> AsyncIterator[bytes]:
            while True:
                yield b"\x00" * 480
                await asyncio.sleep(0.005)

        def factory() -> AsyncIterator[bytes]:
            nonlocal runs
            runs += 1
            return _book()

        await server.connect(coordinator)
        mocks["dispatch_tool"].return_value = ToolResult(
            output="{}",
            side_effect=AudioStream(factory=factory, patience=timedelta(minutes=30)),
        )
        await _press(coordinator)
        await coordinator.on_tool_call("c1", "play", {})
        await coordinator.on_response_done()
        await _until(lambda: runs == 1)

        await server.leave(coordinator)
        await _until(lambda: coordinator._client_absent)
        await coordinator.inject_turn("pastilla")

        await server.connect(coordinator)

        assert _said(provider) == ["pastilla"]
        await asyncio.sleep(0.05)
        assert runs == 1, "the book waits for the narration"
        await _speak(coordinator)
        await _until(lambda: runs == 2)

    async def test_the_no_client_hold_is_released_even_if_the_waiting_turn_fails(
        self,
        coordinator: TurnCoordinator,
        mocks: dict[str, Any],
        provider: StubVoiceProvider,
        server: _Server,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A hold left behind would keep the book paused through every
        later press."""
        monkeypatch.setattr(TurnCoordinator, "_CLIENT_ABSENT_GRACE_S", 0.01)

        async def _book() -> AsyncIterator[bytes]:
            while True:
                yield b"\x00" * 480
                await asyncio.sleep(0.005)

        await server.connect(coordinator)
        mocks["dispatch_tool"].return_value = ToolResult(
            output="{}", side_effect=AudioStream(factory=_book, patience=timedelta(minutes=30))
        )
        await _press(coordinator)
        await coordinator.on_tool_call("c1", "play", {})
        await coordinator.on_response_done()
        await server.leave(coordinator)
        await _until(lambda: coordinator._client_absent)
        await coordinator.inject_turn("pastilla")
        monkeypatch.setattr(
            provider, "send_conversation_message", AsyncMock(side_effect=ConnectionError)
        )

        with pytest.raises(ConnectionError):
            await server.connect(coordinator)

        obs = coordinator._content_obs
        assert obs is not None
        assert "no_client" not in obs.holds


class TestWithdrawAndShutdown:
    async def test_cancelling_the_wait_withdraws_a_waiting_turn(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """Telegram: the caller hung up while the announcement waited."""
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Te llama Ana."))
        await _until(lambda: _waiting(coordinator) == ["Te llama Ana."])

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert coordinator._injected_queue == []
        await server.connect(coordinator)
        assert _said(provider) == []

    async def test_close_drops_what_still_waits(self, coordinator: TurnCoordinator) -> None:
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Aviso."))
        await asyncio.sleep(0)

        await coordinator.close()

        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DROPPED
        assert await coordinator.inject_turn_and_wait("Tarde.") is InjectOutcome.DROPPED

    async def test_waiting_summary_for_health(self, coordinator: TurnCoordinator) -> None:
        assert coordinator.waiting_summary() == (0, None)
        await coordinator.inject_turn("uno")
        await coordinator.inject_turn("dos")
        count, oldest = coordinator.waiting_summary()
        assert count == 2
        assert oldest is not None
        assert oldest >= 0


class TestCannotWait:
    async def test_from_a_tool_handler_it_queues_instead_of_deadlocking(
        self,
        coordinator: TurnCoordinator,
        mocks: dict[str, Any],
        server: _Server,
    ) -> None:
        await server.connect(coordinator)
        outcomes: list[InjectOutcome] = []
        spawned: list[asyncio.Task[InjectOutcome]] = []

        async def _tool(_name: str, _args: dict[str, Any]) -> ToolResult:
            outcomes.append(await coordinator.inject_turn_and_wait("después"))
            # A task the handler spawns copies its context, yet may wait.
            spawned.append(asyncio.create_task(coordinator.inject_turn_and_wait("luego")))
            return ToolResult(output="{}")

        mocks["dispatch_tool"].side_effect = _tool
        await _press(coordinator)

        await asyncio.wait_for(coordinator.on_tool_call("c1", "t", {}), timeout=1.0)

        assert outcomes == [InjectOutcome.QUEUED]
        await asyncio.sleep(0.02)
        assert not spawned[0].done(), "the spawned task waits for its turn"
        assert _waiting(coordinator) == ["después", "luego"]
        assert coordinator.current_turn is not None
        assert coordinator.current_turn.state is not TurnState.IDLE

    async def test_from_skill_setup_it_queues_instead_of_deadlocking(
        self, coordinator: TurnCoordinator
    ) -> None:
        """At boot the turn would wait for the walkie, whose connection
        waits for the persona's start."""
        with turn_waits_forbidden():
            outcome = await asyncio.wait_for(coordinator.inject_turn_and_wait("hola"), timeout=1.0)
        assert outcome is InjectOutcome.QUEUED
        assert _waiting(coordinator) == ["hola"]


class TestWithoutAServer:
    async def test_presence_calls_drive_the_gate(
        self, mocks: dict[str, Any], focus_manager: FocusManager, provider: StubVoiceProvider
    ) -> None:
        """Tests and tools that build a coordinator without a server:
        `on_client_presence` alone says who listens. Written against the
        API the old coordinator had too: it fails there (the turn was
        spoken to nobody), checked 2026-10-12 against main's sources."""
        del mocks["listener_epoch"], mocks["confirm_client_received"]
        coord = TurnCoordinator(**mocks, focus_manager=focus_manager)
        try:
            await coord.on_client_presence(False)  # the walkie dropped off Wi-Fi
            await coord.inject_turn("Aviso.")
            assert _said(provider) == [], "spoken to nobody"
            await coord.on_client_presence(True)
            assert _said(provider) == ["Aviso."]
        finally:
            await coord.close()


class TestHeardAfterDrop:
    """The walkie smoke of 2026-10-12 (T1.44, R2): the server sends 5-6x
    real time, so a narration cut on the wire had already reached the
    walkie whole and played from its ring while offline; the server
    repeated it after the reconnect and it was heard twice. The
    reconnect's `device.hello` says what the walkie played after the drop
    (docs/protocol.md "Device contract"); the turn is repeated only when
    that doesn't cover it."""

    async def _cut_after_send(
        self, coordinator: TurnCoordinator, server: _Server
    ) -> tuple[asyncio.Task[InjectOutcome], float]:
        """A narration whose 1 s of audio was all sent, then the link drops
        right away (1 s still to play). Returns the waiting task and the
        drop time."""
        await server.connect(coordinator)
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Es hora de la pastilla."))
        await _until(lambda: coordinator.current_turn is not None)
        await _speak(coordinator, nbytes=48_000)
        dropped_at = time.monotonic()
        await server.leave(coordinator)
        assert _waiting(coordinator) == ["Es hora de la pastilla."]
        return task, dropped_at

    @staticmethod
    def _hello(dropped_at: float, *, played: int, left: int) -> dict[str, Any]:
        return {
            "schema": 1,
            "time_to_hello_ms": round((time.monotonic() - dropped_at) * 1000),
            "played_after_drop_ms": played,
            "ring_left_ms": left,
            "drop_uptime_ms": 123_456,
        }

    async def test_drained_after_the_drop_counts_as_heard(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        task, dropped_at = await self._cut_after_send(coordinator, server)
        await server.connect(coordinator)
        await asyncio.sleep(0.02)
        assert len(_said(provider)) == 1, "waits for the reconnect's hello"

        with capture_logs() as logs:
            await coordinator.on_device_hello(self._hello(dropped_at, played=1_000, left=0))

        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DELIVERED
        assert len(_said(provider)) == 1, "not said twice"
        assert coordinator._injected_queue == []
        verdict = next(e for e in logs if e["event"] == "coord.inject_heard_after_drop")
        assert verdict["heard"] is True
        assert verdict["reason"] == "drained"
        assert 600 < verdict["unplayed_at_drop_ms"] <= 1_100

    async def test_audio_left_in_the_ring_is_repeated(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        task, dropped_at = await self._cut_after_send(coordinator, server)
        await server.connect(coordinator)

        with capture_logs() as logs:
            # Enough played to cover the estimate, yet some left over: what
            # was left was thrown away at the reconnect, unheard.
            await coordinator.on_device_hello(self._hello(dropped_at, played=1_000, left=600))

        await _until(lambda: len(_said(provider)) == 2)
        verdict = next(e for e in logs if e["event"] == "coord.inject_heard_after_drop")
        assert verdict["reason"] == "ring_left"
        await _speak(coordinator)
        assert await asyncio.wait_for(task, timeout=2.0) is InjectOutcome.DELIVERED

    async def test_a_hello_without_the_fields_is_repeated(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """An older build (or the first hello of a reboot): no fields."""
        _task, _dropped_at = await self._cut_after_send(coordinator, server)
        await server.connect(coordinator)

        with capture_logs() as logs:
            await coordinator.on_device_hello({"schema": 1, "time_to_hello_ms": 5_000})

        await _until(lambda: len(_said(provider)) == 2)
        verdict = next(e for e in logs if e["event"] == "coord.inject_heard_after_drop")
        assert verdict["reason"] == "no_fields"

    async def test_no_hello_in_time_is_repeated(
        self,
        coordinator: TurnCoordinator,
        provider: StubVoiceProvider,
        server: _Server,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The PWA sends no `device.hello`: repeated after the wait."""
        monkeypatch.setattr(TurnCoordinator, "_HELLO_WAIT_S", 0.3)
        _task, _dropped_at = await self._cut_after_send(coordinator, server)

        with capture_logs() as logs:
            await server.connect(coordinator)
            await asyncio.sleep(0.05)
            assert len(_said(provider)) == 1
            await _until(lambda: len(_said(provider)) == 2)

        verdict = next(e for e in logs if e["event"] == "coord.inject_heard_after_drop")
        assert verdict["reason"] == "hello_timeout"

    async def test_a_drop_before_the_last_audio_was_sent_is_repeated(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """The walkie's drop came before the server sent the narration's end:
        what came after never reached it, whatever its ring did."""
        _task, dropped_at = await self._cut_after_send(coordinator, server)
        await server.connect(coordinator)

        with capture_logs() as logs:
            await coordinator.on_device_hello(
                self._hello(dropped_at - 5.0, played=10_000, left=0)  # dropped 5 s earlier
            )

        await _until(lambda: len(_said(provider)) == 2)
        verdict = next(e for e in logs if e["event"] == "coord.inject_heard_after_drop")
        assert verdict["reason"] == "partial_send"

    async def test_playing_less_than_was_unplayed_is_repeated(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """The ring emptied, but of less than was sent: the rest was lost in
        flight."""
        _task, dropped_at = await self._cut_after_send(coordinator, server)
        await server.connect(coordinator)

        with capture_logs() as logs:
            await coordinator.on_device_hello(self._hello(dropped_at, played=300, left=0))

        await _until(lambda: len(_said(provider)) == 2)
        verdict = next(e for e in logs if e["event"] == "coord.inject_heard_after_drop")
        assert verdict["reason"] == "played_short"

    async def test_a_turn_cut_while_still_being_sent_is_repeated_at_once(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """Cut mid-turn: not all of it was sent, so no hello to wait for."""
        await server.connect(coordinator)
        await coordinator.inject_turn("Aviso.")
        await coordinator.on_audio_delta(b"\x00" * 4_800)
        await server.leave(coordinator)
        assert not coordinator._injected_queue[0].heard_check

        await server.connect(coordinator)
        assert len(_said(provider)) == 2

    async def test_a_drop_noticed_after_playback_ended_proves_nothing(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """Critic: the link died mid-send and the walkie noticed seconds later,
        once our playhead said the turn had played. Playing nothing after
        that looks exactly like having played it all: repeated."""
        await server.connect(coordinator)
        await coordinator.inject_turn("Aviso.")
        await _speak(coordinator, nbytes=4_800)  # 100 ms: played by the drop
        await asyncio.sleep(0.15)
        dropped_at = time.monotonic()
        await server.leave(coordinator)
        await server.connect(coordinator)

        with capture_logs() as logs:
            await coordinator.on_device_hello(self._hello(dropped_at, played=0, left=0))

        await _until(lambda: len(_said(provider)) == 2)
        verdict = next(e for e in logs if e["event"] == "coord.inject_heard_after_drop")
        assert verdict["reason"] == "drop_noticed_late"

    async def test_the_no_pong_path_the_smoke_took_is_settled_by_the_hello(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """The walkie smoke: the server never saw the drop, the ping went
        unanswered (no_pong), the walkie came back later with a new
        connection and said it had played the rest."""
        await server.connect(coordinator)
        server.pong = False
        task = asyncio.create_task(coordinator.inject_turn_and_wait("Es hora de la pastilla."))
        await _until(lambda: coordinator.current_turn is not None)
        await _speak(coordinator, nbytes=48_000)  # 1 s to play
        dropped_at = time.monotonic()  # the walkie lost Wi-Fi right then
        await _until(lambda: _waiting(coordinator) == ["Es hora de la pastilla."], 3.0)
        assert coordinator._injected_queue[0].heard_check

        server.pong = True
        await server.leave(coordinator)  # the abort
        await server.connect(coordinator)  # back, a new connection
        await coordinator.on_device_hello(self._hello(dropped_at, played=1_000, left=0))

        assert await asyncio.wait_for(task, timeout=1.0) is InjectOutcome.DELIVERED
        assert len(_said(provider)) == 1

    @pytest.mark.parametrize(("left", "said"), [(0, 1), (600, 2)])
    async def test_a_hello_racing_another_drain_settles_once(
        self,
        coordinator: TurnCoordinator,
        provider: StubVoiceProvider,
        server: _Server,
        left: int,
        said: int,
    ) -> None:
        """Critic: the verdict awaited a log line while the drain held a queue
        index; a concurrent drain raised IndexError or said it twice."""
        _task, dropped_at = await self._cut_after_send(coordinator, server)
        await server.connect(coordinator)
        hello = self._hello(dropped_at, played=1_000, left=left)

        await asyncio.gather(
            coordinator.on_device_hello(hello),
            coordinator._drain_waiting("inject"),
            coordinator._drain_waiting("session_connected"),
        )

        await asyncio.sleep(0.02)
        assert len(_said(provider)) == said

    async def test_the_book_stays_parked_while_the_hello_is_awaited(
        self,
        coordinator: TurnCoordinator,
        mocks: dict[str, Any],
        provider: StubVoiceProvider,
        server: _Server,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Critic: the no-client hold lifted while the check waited, so the
        book (on Spotify, a real play) came back before the repeat."""
        monkeypatch.setattr(TurnCoordinator, "_CLIENT_ABSENT_GRACE_S", 0.01)
        runs = 0

        async def _book() -> AsyncIterator[bytes]:
            while True:
                yield b"\x00" * 480
                await asyncio.sleep(0.005)

        def factory() -> AsyncIterator[bytes]:
            nonlocal runs
            runs += 1
            return _book()

        await server.connect(coordinator)
        mocks["dispatch_tool"].return_value = ToolResult(
            output="{}",
            side_effect=AudioStream(factory=factory, patience=timedelta(minutes=30)),
        )
        await _press(coordinator)
        await coordinator.on_tool_call("c1", "play", {})
        await coordinator.on_response_done()
        await _until(lambda: runs == 1)
        await coordinator.inject_turn("Aviso.")  # parks the book
        await _speak(coordinator, nbytes=48_000)
        dropped_at = time.monotonic()
        await server.leave(coordinator)
        await _until(lambda: coordinator._client_absent)
        await _until(lambda: coordinator.current_media_task is None)  # held
        before = runs

        await server.connect(coordinator)  # the check waits for the hello
        await asyncio.sleep(0.05)
        assert runs == before, "the book waits for the check"

        await coordinator.on_device_hello(self._hello(dropped_at, played=500, left=500))
        await _until(lambda: len(_said(provider)) == 2)
        await asyncio.sleep(0.05)
        assert runs == before, "and for the repeat"
        await _speak(coordinator)
        await _until(lambda: runs == before + 1)

    async def test_a_tool_only_repeat_does_not_inherit_the_first_attempts_audio(
        self, coordinator: TurnCoordinator, provider: StubVoiceProvider, server: _Server
    ) -> None:
        """Critic: the snapshot of attempt 1 survived into attempt 2; a repeat
        with no audio could be counted heard for audio it never sent."""
        await server.connect(coordinator)
        await coordinator.inject_turn("Llama a resume.")
        await _speak(coordinator, nbytes=48_000)
        await server.leave(coordinator)
        await server.connect(coordinator)
        await coordinator.on_device_hello({"schema": 1})  # no fields: repeat
        await _until(lambda: len(_said(provider)) == 2)

        await coordinator.on_tool_call("c1", "music_control", {"action": "resume"})
        await coordinator.on_response_done()
        await coordinator.on_response_done()  # attempt 2: a tool, no audio
        await server.leave(coordinator)

        assert _waiting(coordinator) == ["Llama a resume."]
        assert not coordinator._injected_queue[0].heard_check
