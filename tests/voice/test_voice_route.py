"""The voice WebSocket against the real app, with the speech service and the model faked.

Starlette's TestClient runs the app on its own event loop in a thread, so the
fake transcript is driven through the socket itself: a binary frame starting
with ``EV:`` is a transcript event to emit, not audio.
"""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from application.providers.speech import TranscriptStream
from tests.conftest import sign_in
from tests.support.llm import FakeStreamingChatClient

from .fakes import FakeSpeech

ANSWER = "Twelve hospitals took part in the study. Most of them were in Cairo."


class ScriptedTranscript(TranscriptStream):
    def __init__(self) -> None:
        self.queue = None
        self.audio: list[bytes] = []
        self.langs: list = []

    def _q(self) -> asyncio.Queue:
        if self.queue is None:
            self.queue = asyncio.Queue()
        return self.queue

    async def send_audio(self, pcm: bytes) -> None:
        if pcm.startswith(b"EV:"):
            await self._q().put(json.loads(pcm[3:]))
        else:
            self.audio.append(pcm)

    async def set_lang(self, lang) -> None:
        self.langs.append(lang)

    async def end(self) -> None:
        await self._q().put(None)

    async def events(self):
        while (event := await self._q().get()) is not None:
            yield event


class RouteSpeech(FakeSpeech):
    def __init__(self) -> None:
        super().__init__()
        self.transcript = ScriptedTranscript()
        self.opened_with: list = []

    @asynccontextmanager
    async def transcribe(self, lang=None):
        self.opened_with.append(lang)
        yield self.transcript


def _role(message) -> str:
    return getattr(message.role, "value", message.role)


def event(payload: dict) -> bytes:
    return b"EV:" + json.dumps(payload).encode()


@pytest.fixture
def speech(app):
    fake = RouteSpeech()
    app.providers._speech = fake
    app.providers._chatting = FakeStreamingChatClient(reply=ANSWER)
    return fake


@pytest.fixture
def ws_client(app, seed):
    with TestClient(app, base_url="http://testserver") as client:
        sign_in(app.db, client, "u1")
        yield client


def read_until(socket, kind: str, limit: int = 200) -> list:
    frames = []
    for _ in range(limit):
        message = socket.receive()
        if message.get("bytes") is not None:
            frames.append(message["bytes"])
            continue
        if message.get("text") is None:
            break
        frame = json.loads(message["text"])
        frames.append(frame)
        if frame["type"] == kind:
            return frames
    raise AssertionError(f"no {kind!r} frame in {frames}")


def kinds(frames) -> list:
    return ["<pcm>" if isinstance(f, bytes) else f["type"] for f in frames]


def test_an_utterance_is_stored_answered_and_spoken(app, speech, ws_client):
    with ws_client.websocket_connect("/chat/chats/c1/voice?lang=auto") as socket:
        assert json.loads(socket.receive_text()) == {"type": "ready", "device": "cpu"}
        socket.send_bytes(b"\x00\x00" * 160)
        socket.send_bytes(event({"type": "speech_start"}))
        socket.send_bytes(event({"type": "final", "text": "How many hospitals?", "lang": "en"}))
        frames = read_until(socket, "turn_end")
        socket.send_text(json.dumps({"type": "end"}))

    seen = kinds(frames)
    assert seen[:2] == ["speech_start", "user"]
    assert "meta" in seen and "delta" in seen and "<pcm>" in seen
    assert "thinking" in seen  # relayed as typed chat does; the UI folds it away
    assert seen.index("done") < seen.index("turn_end")
    assert [f["text"] for f in frames if isinstance(f, dict) and f["type"] == "audio"] == [
        "Twelve hospitals took part in the study.",
        "Most of them were in Cairo.",
    ]
    assert speech.transcript.audio == [b"\x00\x00" * 160]

    stored = [(_role(m), m.content) for m in app.db.messages().items if m.chat_id == "c1"]
    assert stored[0] == ("user", "How many hospitals?")
    assert stored[1][0] == "assistant" and stored[1][1].strip() == ANSWER


def test_voice_turns_ask_for_the_voice_model_without_thinking(app, speech, ws_client, settings, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_CHAT_MODEL", "local/gemma3:4b")
    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        socket.receive_text()
        socket.send_text(json.dumps({"type": "ask", "text": "typed in voice mode"}))
        read_until(socket, "turn_end")
    assert any(a[0] == "chatting" and a[1] == "local/gemma3:4b" and a[3] is False for a in app.providers.asked_for)


def test_the_spoken_style_reaches_the_system_prompt(app, speech, ws_client):
    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        socket.receive_text()
        socket.send_text(json.dumps({"type": "ask", "text": "What is this about?"}))
        read_until(socket, "turn_end")
    system = app.providers._chatting.calls[-1]["messages"][0]["content"]
    assert "spoken aloud" in system


def test_a_typed_arabic_question_is_answered_in_arabic(app, speech, ws_client):
    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        socket.receive_text()
        socket.send_text(json.dumps({"type": "ask", "text": "ما موضوع هذا الدفتر؟"}))
        frames = read_until(socket, "turn_end")
    user = next(f for f in frames if isinstance(f, dict) and f["type"] == "user")
    assert user["lang"] == "ar"
    # The (English) scripted answer is spoken in the English voice: each
    # sentence's voice follows its own script, not the question's language.
    assert speech.spoken and all(lang == "en" for _, _, lang in speech.spoken)


def test_config_pins_the_language_and_picks_voices(app, speech, ws_client):
    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        socket.receive_text()
        socket.send_text(json.dumps({"type": "config", "lang": "en", "voices": {"en": "kokoro-af_heart"}}))
        socket.send_text(json.dumps({"type": "ask", "text": "ما هذا؟"}))
        read_until(socket, "turn_end")
    assert speech.transcript.langs == ["en"]
    assert speech.spoken and all(voice == "kokoro-af_heart" for _, voice, _ in speech.spoken)


def test_interrupt_stops_the_turn(app, speech, ws_client):
    speech.gate = asyncio.Event()  # never set: the first sentence never finishes speaking
    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        socket.receive_text()
        socket.send_text(json.dumps({"type": "ask", "text": "Tell me everything"}))
        read_until(socket, "audio")
        socket.send_text(json.dumps({"type": "interrupt"}))
        frames = read_until(socket, "interrupted")
    assert "turn_end" not in kinds(frames)
    stored = [m for m in app.db.messages().items if m.chat_id == "c1" and _role(m) == "assistant"]
    assert stored, "the interrupted answer is kept"


def test_voice_off_closes_with_its_own_code(app, ws_client, seed):
    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_text()
    assert closed.value.code == 4503


def test_signed_out_is_refused(app, speech, seed):
    with TestClient(app, base_url="http://testserver") as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/chat/chats/c1/voice") as socket:
                socket.receive_text()


def test_someone_elses_notebook_is_refused(app, speech, make_seed):
    make_seed()
    make_seed(user_id="u2", session_id="s2", chat_id="c2", asset_id="a2")
    with TestClient(app, base_url="http://testserver") as client:
        sign_in(app.db, client, "u2")
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/chat/chats/c1/voice") as socket:
                socket.receive_text()


def test_a_page_on_another_site_is_refused(app, speech, ws_client):
    with pytest.raises(WebSocketDisconnect) as closed:
        with ws_client.websocket_connect("/chat/chats/c1/voice", headers={"origin": "http://evil.example"}) as socket:
            socket.receive_text()
    assert closed.value.code == 4403


async def test_voices_lists_the_catalog(app, client, seed):
    app.providers._speech = FakeSpeech()
    response = await client.get("/chat/voices")
    assert response.status_code == 200
    assert response.json()["defaults"] == {"ar": "piper-ar-kareem", "en": "piper-en-lessac"}


async def test_voices_is_503_when_voice_mode_is_off(app, client, seed):
    response = await client.get("/chat/voices")
    assert response.status_code == 503


async def test_the_notebook_says_whether_voice_is_available(app, client, seed, settings, monkeypatch):
    assert (await client.get("/chat/chats/c1")).json()["voice_available"] is False
    monkeypatch.setattr(settings, "SPEECH_PROVIDER", "local")
    assert (await client.get("/chat/chats/c1")).json()["voice_available"] is True


# --- the cold path: a speech service still loading, models loaded ahead -------


class WarmingSpeech(RouteSpeech):
    """Reports "loading" for the first *loading* health checks, then "ready"."""

    def __init__(self, loading: int) -> None:
        super().__init__()
        self.loading = loading
        self.checks = 0

    async def health(self) -> dict:
        self.checks += 1
        if self.checks <= self.loading:
            return {"status": "loading", "stt": {"device": None}}
        return await super().health()


def test_a_loading_speech_service_is_waited_for_not_shown_as_ready(app, ws_client, monkeypatch):
    from presentation.routes.chat import voice

    monkeypatch.setattr(voice, "WARMUP_POLL_S", 0.01)
    speech = WarmingSpeech(loading=2)
    app.providers._speech = speech
    app.providers._chatting = FakeStreamingChatClient(reply=ANSWER)

    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        assert json.loads(socket.receive_text()) == {"type": "warming"}
        assert json.loads(socket.receive_text())["type"] == "ready"
        assert speech.opened_with, "the transcript opens once it is ready"
        socket.send_text(json.dumps({"type": "end"}))


def test_still_loading_after_the_limit_closes_as_unavailable(app, ws_client, settings, monkeypatch):
    from presentation.routes.chat import voice

    monkeypatch.setattr(voice, "WARMUP_POLL_S", 0.01)
    monkeypatch.setattr(settings, "SPEECH_WARMUP_WAIT_S", 0.05)
    speech = WarmingSpeech(loading=10_000)
    app.providers._speech = speech

    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        assert json.loads(socket.receive_text()) == {"type": "warming"}
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_text()
    assert closed.value.code == 4503
    assert not speech.opened_with


def test_opening_a_session_loads_the_answer_model_ahead(app, speech, ws_client):
    warmed = []

    async def warm():
        warmed.append(True)

    app.providers._chatting.warm = warm
    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        assert json.loads(socket.receive_text())["type"] == "ready"
        socket.send_text(json.dumps({"type": "end"}))
    assert warmed == [True]


# --- the voice model: the notebook's own, or one picked in the voice settings --


def _answered_with(app) -> list:
    """The models voice answers asked for (thinking off marks the answer client)."""
    return [a[1] for a in app.providers.asked_for if a[0] == "chatting" and a[3] is False]


def test_the_browser_can_pick_another_model_for_voice(app, speech, ws_client, settings, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_CHAT_MODEL", "local/gemma3:4b")
    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        socket.receive_text()
        socket.send_text(json.dumps({"type": "config", "model": "nvidia/meta/llama-3.1-8b-instruct"}))
        socket.send_text(json.dumps({"type": "ask", "text": "which model?"}))
        read_until(socket, "turn_end")
    assert "nvidia/meta/llama-3.1-8b-instruct" in _answered_with(app)


def test_same_as_the_notebook_uses_the_notebooks_model(app, speech, ws_client, settings, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_CHAT_MODEL", "local/gemma3:4b")
    app.providers.asked_for.clear()
    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        socket.receive_text()
        socket.send_text(json.dumps({"type": "config", "model": ""}))
        socket.send_text(json.dumps({"type": "ask", "text": "which model?"}))
        read_until(socket, "turn_end")
    chosen = _answered_with(app)
    assert chosen and "local/gemma3:4b" not in chosen[-1:], "the notebook's model, not VOICE_CHAT_MODEL"


def test_a_model_id_that_is_not_qualified_is_refused(app, speech, ws_client):
    with ws_client.websocket_connect("/chat/chats/c1/voice") as socket:
        socket.receive_text()
        socket.send_text(json.dumps({"type": "config", "model": "gemma3"}))
        frames = read_until(socket, "error")
        socket.send_text(json.dumps({"type": "end"}))
    assert frames[-1]["type"] == "error"
