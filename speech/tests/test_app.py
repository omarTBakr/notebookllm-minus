"""The API: voices, text to speech and the streaming transcript, on fake models."""

import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from speech_service.app import create_app
from speech_service.config import Settings
from speech_service.tts import Voices
from tests.fakes import FakeTranscriber, ScriptedVad, pcm


class FakeEngine:
    sample_rate = 22050

    def __init__(self):
        self.said = []

    def generate(self, text, sid=0, speed=1.0):
        self.said.append((text, sid))
        return SimpleNamespace(samples=np.full(2205, 0.5, np.float32), sample_rate=self.sample_rate)


class FakeVoices(Voices):
    def __init__(self):
        super().__init__(Path("/nonexistent"), 1, "piper-ar-kareem", "piper-en-lessac")
        self.engine = FakeEngine()
        self._lock = threading.Lock()

    def _engine_for(self, voice):
        self._engines.setdefault(voice.bundle.name, self.engine)
        return self.engine, self._lock


@pytest.fixture
def voices():
    return FakeVoices()


@pytest.fixture
def client(voices):
    app = create_app(
        Settings(device="cpu", partial_interval_s=99),
        transcriber=FakeTranscriber("مرحبا", lang="ar"),
        voices=voices,
        vad_factory=ScriptedVad,
    )
    with TestClient(app) as c:
        deadline = time.monotonic() + 5
        while c.get("/health").json()["status"] != "ready" and time.monotonic() < deadline:
            time.sleep(0.01)
        yield c


def test_health_reports_ready_and_the_device(client):
    body = client.get("/health").json()
    assert body["status"] == "ready"
    assert body["stt"]["device"] == "cpu"


def test_voices_lists_both_languages_with_defaults_marked(client):
    body = client.get("/voices").json()
    assert body["defaults"] == {"ar": "piper-ar-kareem", "en": "piper-en-lessac"}
    langs = {v["lang"] for v in body["voices"]}
    assert langs == {"ar", "en"}
    defaults = [v["id"] for v in body["voices"] if v["default"]]
    assert sorted(defaults) == ["piper-ar-kareem", "piper-en-lessac"]
    kokoro = [v for v in body["voices"] if v["id"].startswith("kokoro-")]
    assert kokoro and all(v["slow_on_cpu"] for v in kokoro)


def test_tts_streams_pcm_one_sentence_after_another(client, voices):
    response = client.post("/tts", json={"text": "First one. Second one.", "voice": "piper-en-lessac"})
    assert response.status_code == 200
    assert response.headers["x-sample-rate"] == "22050"
    assert response.headers["x-voice"] == "piper-en-lessac"
    assert len(response.content) == 2 * 2205 * 2  # two sentences of 16-bit samples
    assert [text for text, _ in voices.engine.said] == ["First one.", "Second one."]


def test_tts_without_a_voice_uses_the_languages_default(client):
    response = client.post("/tts", json={"text": "نعم.", "lang": "ar"})
    assert response.headers["x-voice"] == "piper-ar-kareem"


def test_a_voice_in_the_other_language_falls_back_to_the_default(client):
    response = client.post("/tts", json={"text": "نعم.", "voice": "piper-en-lessac", "lang": "ar"})
    assert response.headers["x-voice"] == "piper-ar-kareem"


def test_kokoro_speakers_pass_their_speaker_id(client, voices):
    client.post("/tts", json={"text": "Hi.", "voice": "kokoro-am_michael"})
    assert voices.engine.said[-1] == ("Hi.", 16)


def test_an_unknown_voice_is_a_404(client):
    assert client.post("/tts", json={"text": "Hi.", "voice": "nope"}).status_code == 404


def test_text_with_nothing_to_say_is_refused(client):
    assert client.post("/tts", json={"text": "[1]"}).status_code == 422


def test_stt_socket_sends_speech_start_and_a_final(client):
    with client.websocket_connect("/stt?lang=auto") as socket:
        socket.send_bytes(pcm(1.0, True))
        assert json.loads(socket.receive_text()) == {"type": "speech_start"}
        socket.send_bytes(pcm(0.3, False))
        final = json.loads(socket.receive_text())
        assert final["type"] == "final" and final["text"] == "مرحبا" and final["lang"] == "ar"
        socket.send_text(json.dumps({"type": "end"}))


def test_tts_before_the_models_are_loaded_is_refused(voices):
    app = create_app(Settings(device="cpu"), transcriber=FakeTranscriber(), voices=voices, vad_factory=ScriptedVad)
    with TestClient(app) as c:
        deadline = time.monotonic() + 5
        while not app.state.speech.ready and time.monotonic() < deadline:
            time.sleep(0.01)
        app.state.speech.ready = False  # loading has finished; now hold it in "loading"
        assert c.post("/tts", json={"text": "Hi."}).status_code == 503
        with c.websocket_connect("/stt") as socket:
            with pytest.raises(Exception):
                socket.receive_text()


# --- with the real models, when they are on disk -----------------------------------

MODELS = os.environ.get("SPEECH_TEST_MODELS_DIR")


@pytest.mark.skipif(not MODELS, reason="set SPEECH_TEST_MODELS_DIR to a folder with the downloaded models")
def test_real_voices_and_whisper_round_trip():
    """Kareem says an Arabic sentence, Whisper hears it back as Arabic."""
    from speech_service.catalog import VOICES
    from speech_service.device import DevicePolicy
    from speech_service.models import whisper_dir
    from speech_service.stt import WhisperTranscriber

    voices = Voices(Path(MODELS), 2, "piper-ar-kareem", "piper-en-lessac")
    chunks = list(voices.speak("لم أجد ذلك في دفترك.", VOICES["piper-ar-kareem"]))
    audio = np.frombuffer(b"".join(c.pcm for c in chunks), dtype="<i2").astype(np.float32) / 32768
    rate = chunks[0].sample_rate
    audio16k = np.interp(np.arange(0, len(audio), rate / 16000), np.arange(len(audio)), audio).astype(np.float32)
    whisper = WhisperTranscriber(whisper_dir(Path(MODELS)), DevicePolicy("cpu", 0), 4)
    whisper.refresh()
    result = whisper.transcribe(audio16k, None)
    assert result.lang == "ar"
    assert "دفتر" in result.text
