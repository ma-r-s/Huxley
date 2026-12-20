"""Tests for `OpenAIRealtimeProvider` — the thin-transport VoiceProvider.

Owns only the WebSocket transport + the initial session.update config.
Tool dispatch, audio sequencing, and interrupt logic live on
`TurnCoordinator` and are covered elsewhere. These tests exercise the
surviving transport surface: basic state, audio/tool-output sends, and
transcript persistence across disconnect.
"""

from __future__ import annotations

import asyncio
import base64
import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
import structlog
import websockets

from huxley.config import Settings
from huxley.storage.db import Storage
from huxley.voice.openai_protocol import ClientEventType, find_problem
from huxley.voice.openai_realtime import OpenAIRealtimeProvider
from huxley.voice.provider import VoiceProviderCallbacks
from huxley_sdk import SkillRegistry, ToolDefinition
from huxley_sdk.testing import FakeSkill

if TYPE_CHECKING:
    from pathlib import Path

    from huxley.persona import PersonaSpec


def _callbacks() -> VoiceProviderCallbacks:
    return VoiceProviderCallbacks(
        on_audio_delta=AsyncMock(),
        on_tool_call=AsyncMock(),
        on_response_done=AsyncMock(),
        on_audio_done=AsyncMock(),
        on_commit_failed=AsyncMock(),
        on_session_end=AsyncMock(),
    )


@pytest.fixture
def provider_deps(tmp_path: Path, persona: PersonaSpec) -> dict[str, Any]:
    return {
        "config": Settings(openai_api_key="test-key"),
        "persona": persona,
        "skill_registry": SkillRegistry(),
        "storage": Storage(tmp_path / "test.db"),
        "callbacks": _callbacks(),
    }


@pytest.fixture
def provider(provider_deps: dict[str, Any]) -> OpenAIRealtimeProvider:
    return OpenAIRealtimeProvider(**provider_deps)


class TestProviderState:
    def test_not_connected_initially(self, provider: OpenAIRealtimeProvider) -> None:
        assert not provider.is_connected


class TestSendUserAudio:
    async def test_base64_encodes(self, provider: OpenAIRealtimeProvider) -> None:
        sent: list[dict[str, Any]] = []

        async def capture(msg: str) -> None:
            sent.append(json.loads(msg))

        mock_ws = AsyncMock()
        mock_ws.send = capture
        provider._ws = mock_ws

        pcm = b"\x00\x01\x02\x03"
        await provider.send_user_audio(pcm)

        assert len(sent) == 1
        assert sent[0]["type"] == ClientEventType.INPUT_AUDIO_BUFFER_APPEND.value
        assert base64.b64decode(sent[0]["audio"]) == pcm

    async def test_noop_when_disconnected(self, provider: OpenAIRealtimeProvider) -> None:
        await provider.send_user_audio(b"\x00\x01")


class TestSendToolOutput:
    async def test_posts_conversation_item(self, provider: OpenAIRealtimeProvider) -> None:
        sent: list[dict[str, Any]] = []

        async def capture(msg: str) -> None:
            sent.append(json.loads(msg))

        mock_ws = AsyncMock()
        mock_ws.send = capture
        provider._ws = mock_ws

        await provider.send_tool_output("call_abc", '{"result": "ok"}')

        assert len(sent) == 1
        msg = sent[0]
        assert msg["type"] == ClientEventType.CONVERSATION_ITEM_CREATE.value
        assert msg["item"]["type"] == "function_call_output"
        assert msg["item"]["call_id"] == "call_abc"
        assert msg["item"]["output"] == '{"result": "ok"}'

    async def test_noop_when_disconnected(self, provider: OpenAIRealtimeProvider) -> None:
        await provider.send_tool_output("call_x", "{}")


class TestCommitAndRequestResponse:
    async def test_sends_commit_then_create(self, provider: OpenAIRealtimeProvider) -> None:
        sent: list[dict[str, Any]] = []

        async def capture(msg: str) -> None:
            sent.append(json.loads(msg))

        mock_ws = AsyncMock()
        mock_ws.send = capture
        provider._ws = mock_ws

        await provider.commit_and_request_response()

        types = [m["type"] for m in sent]
        assert types == [
            ClientEventType.INPUT_AUDIO_BUFFER_COMMIT.value,
            ClientEventType.RESPONSE_CREATE.value,
        ]


class TestRequestResponse:
    async def test_sends_response_create_only(self, provider: OpenAIRealtimeProvider) -> None:
        sent: list[dict[str, Any]] = []

        async def capture(msg: str) -> None:
            sent.append(json.loads(msg))

        mock_ws = AsyncMock()
        mock_ws.send = capture
        provider._ws = mock_ws

        await provider.request_response()

        assert len(sent) == 1
        assert sent[0]["type"] == ClientEventType.RESPONSE_CREATE.value


class TestCancelCurrentResponse:
    async def test_sends_cancel_and_buffer_clear(self, provider: OpenAIRealtimeProvider) -> None:
        sent: list[dict[str, Any]] = []

        async def capture(msg: str) -> None:
            sent.append(json.loads(msg))

        mock_ws = AsyncMock()
        mock_ws.send = capture
        provider._ws = mock_ws

        await provider.cancel_current_response()

        types = [m["type"] for m in sent]
        assert types == [
            ClientEventType.RESPONSE_CANCEL.value,
            ClientEventType.INPUT_AUDIO_BUFFER_CLEAR.value,
        ]


class TestSessionEndSummary:
    """T1.12: the provider stashes the LLM-generated summary on
    `_pending_summary` BEFORE cancelling the receive task; the receive
    loop's `finally` reads it and passes it to `on_session_end(summary)`.
    Storage is no longer written by the provider — the framework's
    `_on_session_end` calls `Storage.end_session(id, summary)` against
    the active session id captured in `_on_transcript`.

    These tests narrow on the disconnect-side contract (compute + stash);
    the receive-loop firing path is exercised by the integration tests
    (e.g. `test_session_replay`) where a real receive task runs."""

    async def test_disconnect_with_save_stashes_summary(
        self, provider_deps: dict[str, Any]
    ) -> None:
        storage = provider_deps["storage"]
        await storage.init()

        provider = OpenAIRealtimeProvider(**provider_deps)
        provider._transcript_lines = [
            "Hola",
            "Quiero leer un libro",
            "El de García Márquez",
        ]

        await provider.disconnect(save_summary=True)

        # When the LLM summarization call fails (test-key is bogus), the
        # provider falls back to the raw transcript tail — which still
        # contains the named-entity content the caller cares about.
        assert provider._pending_summary is not None
        assert "García Márquez" in provider._pending_summary

        # Storage is NOT written by the provider any more — that's the
        # framework's job in `_on_session_end`. The receive loop's
        # finally fires on_session_end which the framework wires to
        # `Storage.end_session(active_id, summary)`.
        assert await storage.get_latest_summary() is None
        await storage.close()

    async def test_disconnect_without_save_leaves_pending_summary_none(
        self, provider_deps: dict[str, Any]
    ) -> None:
        storage = provider_deps["storage"]
        await storage.init()

        provider = OpenAIRealtimeProvider(**provider_deps)
        provider._transcript_lines = ["Some transcript"]

        await provider.disconnect(save_summary=False)

        assert provider._pending_summary is None
        assert await storage.get_latest_summary() is None
        await storage.close()


_CREATED = {"type": "session.created", "session": {"id": "sess_1"}}
_UPDATED = {"type": "session.updated", "session": {"tools": [{"name": "get_time"}]}}


class _FakeRealtimeWS:
    """Captures sends; `recv()` gives the scripted replies OpenAI sends after
    `session.update` (by default `session.created`, then `session.updated`;
    an exception in the list is raised instead) and then waits forever;
    iterating yields nothing, so the receive loop exits."""

    def __init__(self, replies: list[dict[str, Any] | BaseException] | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.replies = list(replies if replies is not None else [_CREATED, _UPDATED])
        self.closed = False

    async def send(self, msg: str) -> None:
        self.sent.append(json.loads(msg))

    async def recv(self) -> str:
        if self.replies:
            reply = self.replies.pop(0)
            if isinstance(reply, BaseException):
                raise reply
            return json.dumps(reply)
        await asyncio.Event().wait()
        raise AssertionError  # unreachable

    async def close(self) -> None:
        self.closed = True

    def __aiter__(self) -> _FakeRealtimeWS:
        return self

    async def __anext__(self) -> str:
        raise StopAsyncIteration


class TestConnectGAInterface:
    """T1.25: OpenAI shut down the beta interface on 2026-05-12. Nothing
    pinned the connect headers or the session.update shape, so the suite
    stayed green while every real connect failed. These tests pin the GA
    contract."""

    async def _connect(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> tuple[dict[str, Any], _FakeRealtimeWS]:
        storage = provider_deps["storage"]
        await storage.init()
        captured: dict[str, Any] = {}
        fake_ws = _FakeRealtimeWS()

        async def fake_connect(url: str, **kwargs: Any) -> _FakeRealtimeWS:
            captured["url"] = url
            captured["headers"] = kwargs.get("additional_headers", {})
            return fake_ws

        monkeypatch.setattr("huxley.voice.openai_realtime.websockets.connect", fake_connect)
        provider = OpenAIRealtimeProvider(**provider_deps)
        await provider.connect()
        await provider.disconnect(save_summary=False)
        await storage.close()
        return captured, fake_ws

    async def test_no_beta_header_and_model_in_url(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured, _ = await self._connect(provider_deps, monkeypatch)
        assert "OpenAI-Beta" not in captured["headers"]
        assert captured["headers"]["Authorization"] == "Bearer test-key"
        assert captured["url"].endswith("?model=gpt-realtime-2.1-mini")

    async def test_receive_loop_does_not_inherit_client_conn_id(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The receive loop outlives the client connection that opened the
        # session; a stale conn_id on its log lines misdirected a field
        # diagnosis. Callbacks fire inside the receive task, so capture
        # the contextvars there.
        seen: dict[str, Any] = {}

        async def on_session_end(_summary: str | None) -> None:
            seen.update(structlog.contextvars.get_contextvars())
            seen["fired"] = True

        provider_deps["callbacks"] = VoiceProviderCallbacks(
            on_audio_delta=AsyncMock(),
            on_tool_call=AsyncMock(),
            on_response_done=AsyncMock(),
            on_audio_done=AsyncMock(),
            on_commit_failed=AsyncMock(),
            on_session_end=on_session_end,
        )
        structlog.contextvars.bind_contextvars(conn_id="client-a")
        try:
            await self._connect(provider_deps, monkeypatch)
        finally:
            structlog.contextvars.unbind_contextvars("conn_id")
        assert seen.get("fired")
        assert "conn_id" not in seen

    async def test_session_update_uses_ga_shape(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, fake_ws = await self._connect(provider_deps, monkeypatch)
        update = fake_ws.sent[0]
        assert update["type"] == ClientEventType.SESSION_UPDATE.value
        session = update["session"]
        assert session["type"] == "realtime"
        assert session["output_modalities"] == ["audio"]
        pcm_24k = {"type": "audio/pcm", "rate": 24000}
        assert session["audio"]["input"]["format"] == pcm_24k
        assert session["audio"]["output"]["format"] == pcm_24k
        assert session["audio"]["output"]["voice"] == "coral"
        assert session["audio"]["input"]["transcription"] == {
            "model": "whisper-1",
            "language": "es",
        }
        # PTT: server VAD stays off; the coordinator commits on release.
        assert session["audio"]["input"]["turn_detection"] is None
        # Beta-only top-level keys are rejected by the GA interface.
        for beta_key in (
            "voice",
            "input_audio_format",
            "output_audio_format",
            "input_audio_transcription",
            "turn_detection",
        ):
            assert beta_key not in session


class TestConnectRefused:
    """T1.43: a refused handshake's exception says only "HTTP 429"; the
    reason is in the body. A refusal (no credit, a spend limit) is named in
    the error, so the app and `connection_failed` can tell it from a blip."""

    @staticmethod
    def _rejecting(status: int, body: bytes) -> Any:
        from websockets.datastructures import Headers
        from websockets.exceptions import InvalidStatus
        from websockets.http11 import Response

        async def fake_connect(_url: str, **_kwargs: Any) -> Any:
            raise InvalidStatus(Response(status, "Too Many Requests", Headers(), body))

        return fake_connect

    async def test_a_refusal_body_names_the_code(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        body = json.dumps(
            {"error": {"message": "You exceeded your current quota", "code": "insufficient_quota"}}
        ).encode()
        monkeypatch.setattr(
            "huxley.voice.openai_realtime.websockets.connect", self._rejecting(429, body)
        )
        provider = OpenAIRealtimeProvider(**provider_deps)

        with pytest.raises(RuntimeError, match=r"insufficient_quota \(HTTP 429\)"):
            await provider.connect()
        assert not provider.is_connected

    async def test_a_rate_limit_stays_as_it_was(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import websockets

        body = b'{"error": {"code": "rate_limit_exceeded"}}'
        monkeypatch.setattr(
            "huxley.voice.openai_realtime.websockets.connect", self._rejecting(429, body)
        )
        provider = OpenAIRealtimeProvider(**provider_deps)

        with pytest.raises(websockets.InvalidStatus):
            await provider.connect()


class TestSuspendResume:
    """Provider-side half of T1.4 Stage 2 `InputClaim`.

    Contract in docs/research/realtime-suspend.md — summary:
    - suspend: cancels in-flight response, clears input buffer, sets flag
    - resume: clears flag, zero wire traffic
    - Both idempotent
    - While suspended: send_user_audio drops, receive-loop drops content
      events (audio/tool_call/transcript) but lifecycle events pass
    """

    async def test_suspend_sends_cancel_and_clear(self, provider: OpenAIRealtimeProvider) -> None:
        sent: list[dict[str, Any]] = []

        async def capture(msg: str) -> None:
            sent.append(json.loads(msg))

        mock_ws = AsyncMock()
        mock_ws.send = capture
        provider._ws = mock_ws

        await provider.suspend()
        types = [m["type"] for m in sent]
        # Cancel first (stop server-side generation), then clear input
        # buffer (don't let uncommitted audio leak into resume). Order is
        # asserted because the spike showed the reverse order left a small
        # race where a commit event could land between the two.
        assert types == [
            ClientEventType.RESPONSE_CANCEL.value,
            ClientEventType.INPUT_AUDIO_BUFFER_CLEAR.value,
        ]
        assert provider._suspended is True

    async def test_suspend_is_idempotent(self, provider: OpenAIRealtimeProvider) -> None:
        sent: list[dict[str, Any]] = []

        async def capture(msg: str) -> None:
            sent.append(json.loads(msg))

        mock_ws = AsyncMock()
        mock_ws.send = capture
        provider._ws = mock_ws

        await provider.suspend()
        await provider.suspend()
        # Second suspend emitted nothing extra.
        assert len(sent) == 2  # from the first suspend only

    async def test_suspend_noop_when_disconnected(self, provider: OpenAIRealtimeProvider) -> None:
        # No WebSocket — should not raise, should not flip flag (no-op).
        await provider.suspend()
        assert provider._suspended is False

    async def test_resume_clears_flag_and_sends_nothing(
        self, provider: OpenAIRealtimeProvider
    ) -> None:
        sent: list[dict[str, Any]] = []

        async def capture(msg: str) -> None:
            sent.append(json.loads(msg))

        mock_ws = AsyncMock()
        mock_ws.send = capture
        provider._ws = mock_ws

        await provider.suspend()
        sent.clear()
        await provider.resume()
        assert provider._suspended is False
        # Resume is silent — no session.update, no wake-up ping, nothing.
        assert sent == []

    async def test_resume_is_idempotent(self, provider: OpenAIRealtimeProvider) -> None:
        # Resume-without-suspend is a no-op, not an error.
        await provider.resume()
        await provider.resume()
        assert provider._suspended is False

    async def test_send_user_audio_drops_while_suspended(
        self, provider: OpenAIRealtimeProvider
    ) -> None:
        sent: list[dict[str, Any]] = []

        async def capture(msg: str) -> None:
            sent.append(json.loads(msg))

        mock_ws = AsyncMock()
        mock_ws.send = capture
        provider._ws = mock_ws

        await provider.suspend()
        sent.clear()  # drop the suspend's own wire traffic

        await provider.send_user_audio(b"\x01\x02\x03\x04")
        # Nothing made it to the wire.
        assert sent == []

        # After resume, audio flows again.
        await provider.resume()
        await provider.send_user_audio(b"\x05\x06\x07\x08")
        assert len(sent) == 1
        assert sent[0]["type"] == ClientEventType.INPUT_AUDIO_BUFFER_APPEND.value

    async def test_audio_delta_dropped_while_suspended(
        self, provider_deps: dict[str, Any]
    ) -> None:
        """A response.output_audio.delta arriving after our cancel (network race)
        must not reach the coordinator — its audio would play stale on
        resume. This is the worst bug from the spike if not guarded."""
        callbacks = _callbacks()
        provider_deps["callbacks"] = callbacks
        provider = OpenAIRealtimeProvider(**provider_deps)
        provider._ws = AsyncMock()  # needed for suspend to run
        await provider.suspend()

        # Simulate a delta arriving from the wire after suspend.
        pcm = b"\xaa\xbb" * 10
        event = {
            "type": "response.output_audio.delta",
            "delta": base64.b64encode(pcm).decode("ascii"),
        }
        await provider._handle_server_event(event)

        callbacks.on_audio_delta.assert_not_awaited()  # type: ignore[attr-defined]

    async def test_audio_delta_flows_after_resume(self, provider_deps: dict[str, Any]) -> None:
        callbacks = _callbacks()
        provider_deps["callbacks"] = callbacks
        provider = OpenAIRealtimeProvider(**provider_deps)
        provider._ws = AsyncMock()
        await provider.suspend()
        await provider.resume()

        pcm = b"\xaa\xbb" * 10
        event = {
            "type": "response.output_audio.delta",
            "delta": base64.b64encode(pcm).decode("ascii"),
        }
        await provider._handle_server_event(event)

        callbacks.on_audio_delta.assert_awaited_once_with(pcm)  # type: ignore[attr-defined]

    async def test_tool_call_dropped_while_suspended(self, provider_deps: dict[str, Any]) -> None:
        """Tool calls from a cancelled response shouldn't dispatch. The
        coordinator's tool-dispatch machinery assumes a live turn context
        that doesn't exist during a claim."""
        callbacks = _callbacks()
        provider_deps["callbacks"] = callbacks
        provider = OpenAIRealtimeProvider(**provider_deps)
        provider._ws = AsyncMock()
        await provider.suspend()

        event = {
            "type": "response.function_call_arguments.done",
            "call_id": "call_xyz",
            "name": "play_audiobook",
            "arguments": '{"title":"ghost"}',
        }
        await provider._handle_server_event(event)

        callbacks.on_tool_call.assert_not_awaited()  # type: ignore[attr-defined]

    async def test_response_done_still_fires_while_suspended(
        self, provider_deps: dict[str, Any]
    ) -> None:
        """Lifecycle events MUST pass through so the coordinator can close
        out a cancelled turn's state. Only content is dropped."""
        callbacks = _callbacks()
        provider_deps["callbacks"] = callbacks
        provider = OpenAIRealtimeProvider(**provider_deps)
        provider._ws = AsyncMock()
        await provider.suspend()

        await provider._handle_server_event({"type": "response.done"})
        callbacks.on_response_done.assert_awaited_once()  # type: ignore[attr-defined]

    async def test_audio_done_still_fires_while_suspended(
        self, provider_deps: dict[str, Any]
    ) -> None:
        callbacks = _callbacks()
        provider_deps["callbacks"] = callbacks
        provider = OpenAIRealtimeProvider(**provider_deps)
        provider._ws = AsyncMock()
        await provider.suspend()

        await provider._handle_server_event({"type": "response.output_audio.done"})
        callbacks.on_audio_done.assert_awaited_once()  # type: ignore[attr-defined]


def _error(
    param: str | None,
    *,
    code: str = "invalid_value",
    error_type: str = "invalid_request_error",
    message: str = "Invalid value.",
    event_id: str | None = "huxley_session_update_full",
) -> dict[str, Any]:
    error: dict[str, Any] = {"type": error_type, "code": code, "param": param, "message": message}
    if event_id is not None:
        error["event_id"] = event_id
    return {"type": "error", "error": error}


class TestSessionConfigConfirmed:
    """T1.75: one bad field makes OpenAI drop the whole `session.update`, and
    the session runs as its stock assistant (no persona, no tools, its own
    speech detection; probe 2026-12-20). connect() must not report a session
    it never got. A refused voice is dropped (OpenAI's default speaks);
    anything else OpenAI refuses is the owner's `config` problem."""

    async def _connect(
        self,
        provider_deps: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
        fake_ws: _FakeRealtimeWS,
    ) -> OpenAIRealtimeProvider:
        await provider_deps["storage"].init()

        async def fake_connect(_url: str, **_kwargs: Any) -> _FakeRealtimeWS:
            return fake_ws

        monkeypatch.setattr("huxley.voice.openai_realtime.websockets.connect", fake_connect)
        return OpenAIRealtimeProvider(**provider_deps)

    @staticmethod
    def _updates(fake_ws: _FakeRealtimeWS) -> list[dict[str, Any]]:
        return [m for m in fake_ws.sent if m["type"] == "session.update"]

    @staticmethod
    def _closed_and_clear(provider: OpenAIRealtimeProvider, fake_ws: _FakeRealtimeWS) -> None:
        assert not provider.is_connected
        assert fake_ws.closed
        assert provider._ws is None
        assert provider._receive_task is None

    async def test_applied_config_connects(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        registry: SkillRegistry = provider_deps["skill_registry"]
        registry.register(FakeSkill(tools=[ToolDefinition(name="get_time", description="T")]))
        fake_ws = _FakeRealtimeWS()  # OpenAI applies get_time
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        with structlog.testing.capture_logs() as logs:
            await provider.connect()
        assert provider.is_connected
        (update,) = self._updates(fake_ws)
        assert update["event_id"] == "huxley_session_update_full"
        assert update["session"]["audio"]["output"]["voice"] == provider._resolved.voice
        (configured,) = [e for e in logs if e["event"] == "session.configured"]
        assert (configured["sent_tools"], configured["tools"]) == (1, 1)
        assert configured["voice_refused"] is None
        assert not any(e["event"] == "session.config_tools_mismatch" for e in logs)
        await provider.disconnect(save_summary=False)
        await provider_deps["storage"].close()

    @pytest.mark.parametrize(
        "param",
        [
            "session.instructions",
            "session.audio.input.turn_detection",
            "session.audio.input.transcription.model",
            None,  # a retired model or transcription model: no param
        ],
    )
    async def test_what_must_not_degrade_fails_the_connect(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch, param: str | None
    ) -> None:
        """The persona's instructions and push-to-talk are never given up."""
        fake_ws = _FakeRealtimeWS([_CREATED, _error(param, event_id="huxley_session_update_full")])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        with (
            structlog.testing.capture_logs() as logs,
            pytest.raises(RuntimeError) as raised,
        ):
            await provider.connect()
        assert str(raised.value) == (
            f"session_config_rejected: invalid_request_error/invalid_value at {param}: "
            "Invalid value."
        )
        assert find_problem(str(raised.value)) == "config"
        self._closed_and_clear(provider, fake_ws)
        assert len(self._updates(fake_ws)) == 1
        assert [e["event"] for e in logs if e["log_level"] == "error"] == [
            "session.config_rejected"
        ]
        assert not any(e["event"] == "session_connected" for e in logs)
        await provider_deps["storage"].close()

    async def test_a_retired_model_is_a_config_problem(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """T1.25's shape: the socket opens, then `model_not_found`, naming
        no client event."""
        retired = _error(
            None, code="model_not_found", error_type="invalid_request_error", event_id=None
        )
        fake_ws = _FakeRealtimeWS([retired])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        with pytest.raises(RuntimeError, match="model_not_found") as raised:
            await provider.connect()
        assert find_problem(str(raised.value)) == "config"
        await provider_deps["storage"].close()

    async def test_a_refused_voice_falls_back_to_openais_default(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        voice_refused = _error(
            "session.audio.output.voice", message="Invalid value: 'no_such_voice'."
        )
        fake_ws = _FakeRealtimeWS([_CREATED, voice_refused, _UPDATED])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        persona_voice = provider._persona.resolve(None).voice
        with structlog.testing.capture_logs() as logs:
            await provider.connect()
        assert provider.is_connected
        first, second = self._updates(fake_ws)
        assert "voice" not in second["session"]["audio"]["output"]
        assert second["event_id"] == "huxley_session_update_no_voice"
        # Only the voice changes: the persona and push-to-talk stay.
        assert second["session"]["instructions"] == first["session"]["instructions"]
        assert second["session"]["audio"]["input"]["turn_detection"] is None
        (degraded,) = [e for e in logs if e["event"] == "session.config_degraded"]
        assert degraded["dropped"] == "voice"
        assert degraded["voice"] == persona_voice
        (configured,) = [e for e in logs if e["event"] == "session.configured"]
        assert configured["voice"] == "default"
        assert configured["voice_refused"] == persona_voice
        await provider.disconnect(save_summary=False)
        await provider_deps["storage"].close()

    async def test_a_second_refusal_after_the_voice_fails_and_names_the_tool(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """OpenAI reports one field at a time; a tool the registry's check
        let through (a rule it doesn't know) is not healed."""
        registry: SkillRegistry = provider_deps["skill_registry"]
        registry.register(FakeSkill(tools=[ToolDefinition(name="get_time", description="T")]))
        fake_ws = _FakeRealtimeWS(
            [
                _CREATED,
                _error("session.audio.output.voice"),
                _error(
                    "session.tools[0].description",
                    message="Too long.",
                    event_id="huxley_session_update_no_voice",
                ),
            ]
        )
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        with (
            structlog.testing.capture_logs() as logs,
            pytest.raises(RuntimeError, match=r"at session\.tools\[0\]\.description"),
        ):
            await provider.connect()
        self._closed_and_clear(provider, fake_ws)
        (rejected,) = [e for e in logs if e["event"] == "session.config_rejected"]
        assert rejected["tool"] == "get_time"
        await provider_deps["storage"].close()

    async def test_a_voice_refusal_carrying_an_account_refusal_is_not_healed(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A refusal inside a rejection: what the owner must fix first is
        the account, and the text keeps the code for `find_problem`."""
        refused = _error(
            "session.audio.output.voice", code="insufficient_quota", message="No credit."
        )
        fake_ws = _FakeRealtimeWS([_CREATED, refused])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        with pytest.raises(RuntimeError) as raised:
            await provider.connect()
        assert len(self._updates(fake_ws)) == 1
        assert find_problem(str(raised.value)) == "credit"
        await provider_deps["storage"].close()

    async def test_an_account_refusal_carried_only_in_the_type_is_found(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refused = _error(None, code="", error_type="insufficient_quota", message="Quota.")
        fake_ws = _FakeRealtimeWS([_CREATED, refused])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        with pytest.raises(RuntimeError, match="session_config_unconfirmed") as raised:
            await provider.connect()
        assert find_problem(str(raised.value)) == "credit"
        self._closed_and_clear(provider, fake_ws)
        await provider_deps["storage"].close()

    async def test_openais_own_trouble_is_not_a_config_problem(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A `server_error` during an OpenAI incident is retried like a
        network failure: it must not tell the owner to fix the setup."""
        trouble = _error(None, code="server_error", error_type="server_error")
        fake_ws = _FakeRealtimeWS([_CREATED, trouble])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        with pytest.raises(RuntimeError, match="session_config_unconfirmed") as raised:
            await provider.connect()
        assert find_problem(str(raised.value)) is None
        self._closed_and_clear(provider, fake_ws)
        await provider_deps["storage"].close()

    async def test_an_error_about_another_event_is_skipped(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        other = _error("session.instructions", event_id="someone_else")
        fake_ws = _FakeRealtimeWS([_CREATED, other, _UPDATED])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        await provider.connect()
        assert provider.is_connected
        await provider.disconnect(save_summary=False)
        await provider_deps["storage"].close()

    async def test_a_refusal_naming_no_event_is_not_an_answer(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """OpenAI names the update it refuses; a refusal naming none is
        about something else and must not tell the owner to fix the setup."""
        stray = _error("session.instructions", event_id=None)
        fake_ws = _FakeRealtimeWS([_CREATED, stray, _UPDATED])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        await provider.connect()
        assert provider.is_connected
        await provider.disconnect(save_summary=False)
        await provider_deps["storage"].close()

    async def test_a_tool_count_mismatch_is_logged(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_ws = _FakeRealtimeWS()  # none sent, OpenAI reports get_time
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        with structlog.testing.capture_logs() as logs:
            await provider.connect()
        (mismatch,) = [e for e in logs if e["event"] == "session.config_tools_mismatch"]
        assert (mismatch["sent"], mismatch["applied"]) == (0, 1)
        await provider.disconnect(save_summary=False)
        await provider_deps["storage"].close()

    async def test_unconfirmed_config_fails_the_connect(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("huxley.voice.openai_realtime._SESSION_APPLY_TIMEOUT_S", 0.05)
        fake_ws = _FakeRealtimeWS([_CREATED])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        with pytest.raises(RuntimeError, match="session_config_unconfirmed") as raised:
            await provider.connect()
        assert find_problem(str(raised.value)) is None
        self._closed_and_clear(provider, fake_ws)
        await provider_deps["storage"].close()

    async def test_a_socket_closed_mid_wait_keeps_openais_reason(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """OpenAI closes the socket for a key it doesn't know; the reason
        must reach the app so the owner is told `key`."""
        closed = websockets.ConnectionClosedError(
            websockets.frames.Close(3000, "invalid_request_error.invalid_api_key"), None
        )
        fake_ws = _FakeRealtimeWS([_CREATED, closed])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        with pytest.raises(websockets.ConnectionClosed) as raised:
            await provider.connect()
        assert find_problem(str(raised.value)) == "key"
        self._closed_and_clear(provider, fake_ws)
        await provider_deps["storage"].close()

    async def test_a_cancel_mid_wait_closes_the_socket(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_ws = _FakeRealtimeWS([_CREATED])  # then no answer
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        task = asyncio.create_task(provider.connect())
        for _ in range(20):
            await asyncio.sleep(0)
        assert self._updates(fake_ws)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        self._closed_and_clear(provider, fake_ws)
        await provider_deps["storage"].close()

    async def test_a_failure_before_the_config_closes_the_socket(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_ws = _FakeRealtimeWS()
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        monkeypatch.setattr(
            provider_deps["storage"],
            "get_latest_summary",
            AsyncMock(side_effect=RuntimeError("database is locked")),
        )
        with pytest.raises(RuntimeError, match="database is locked"):
            await provider.connect()
        self._closed_and_clear(provider, fake_ws)
        assert self._updates(fake_ws) == []
        await provider_deps["storage"].close()

    async def test_a_disconnect_during_the_connect_fails_it(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A disconnect() (language switch, reset) clears the socket before
        the wait: the connect fails instead of waiting on nothing."""
        fake_ws = _FakeRealtimeWS()
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        real_send = provider._send

        async def send_then_drop(event_type: ClientEventType, payload: dict[str, Any]) -> None:
            await real_send(event_type, payload)
            provider._ws = None

        monkeypatch.setattr(provider, "_send", send_then_drop)
        with pytest.raises(RuntimeError, match="closed while being configured"):
            await provider.connect()
        assert provider._ws is None
        await provider_deps["storage"].close()

    async def test_a_disconnect_while_waiting_fails_the_connect(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A disconnect() during the wait (a language change, a reset, the
        cost kill switch) takes the socket, yet OpenAI's `session.updated`
        was already queued on it: the connect fails instead of starting a
        receive loop with no socket."""
        fake_ws = _FakeRealtimeWS([_CREATED, _UPDATED])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        real_recv = fake_ws.recv

        async def recv_after_a_disconnect() -> str:
            if fake_ws.replies == [_UPDATED]:
                await provider.disconnect(save_summary=False)
            return await real_recv()

        monkeypatch.setattr(fake_ws, "recv", recv_after_a_disconnect)
        with pytest.raises(RuntimeError, match="closed while being configured"):
            await provider.connect()
        self._closed_and_clear(provider, fake_ws)
        assert provider._refresh_task is None
        await provider_deps["storage"].close()

    async def test_a_failed_connect_leaves_a_newer_socket_alone(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A connect that raced in after the disconnect owns `_ws` now:
        the failing one closes only its own socket."""
        fake_ws = _FakeRealtimeWS([_CREATED, _UPDATED])
        newer = _FakeRealtimeWS()
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        real_recv = fake_ws.recv

        async def recv_after_a_new_connect() -> str:
            if fake_ws.replies == [_UPDATED]:
                await provider.disconnect(save_summary=False)
                provider._ws = newer  # type: ignore[assignment]
            return await real_recv()

        monkeypatch.setattr(fake_ws, "recv", recv_after_a_new_connect)
        with pytest.raises(RuntimeError, match="closed while being configured"):
            await provider.connect()
        assert fake_ws.closed
        assert provider._ws is newer
        assert not newer.closed
        provider._ws = None
        await provider_deps["storage"].close()

    async def test_events_before_the_answer_are_skipped(
        self, provider_deps: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rate_limits = {"type": "rate_limits.updated", "rate_limits": []}
        fake_ws = _FakeRealtimeWS([_CREATED, rate_limits, _UPDATED])
        provider = await self._connect(provider_deps, monkeypatch, fake_ws)
        await provider.connect()
        assert provider.is_connected
        await provider.disconnect(save_summary=False)
        await provider_deps["storage"].close()
