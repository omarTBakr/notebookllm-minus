"""The app's client for the local speech service: voices, spoken replies, the transcript socket."""

import json

import httpx
import pytest

from application.providers.provider_cache import ProviderCache
from application.providers.speech import LocalSpeechProvider, SpeechFactory
from shared.exceptions import UnsupportedProviderError
from shared.utils import Settings


def speech_service(seen: dict) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.setdefault("paths", []).append(request.url.path)
        if request.url.path == "/voices":
            return httpx.Response(
                200,
                json={
                    "defaults": {"ar": "piper-ar-kareem", "en": "piper-en-lessac"},
                    "voices": [
                        {"id": "piper-ar-kareem", "lang": "ar", "label": "Kareem", "description": "fast"},
                        {"id": "kokoro-af_heart", "lang": "en", "label": "Heart", "slow_on_cpu": True},
                    ],
                },
            )
        if request.url.path == "/tts":
            seen["body"] = json.loads(request.content)
            if seen["body"]["voice"] == "nope":
                return httpx.Response(404, json={"detail": "No voice 'nope'."})
            headers = {"x-sample-rate": "22050", "x-voice": "piper-ar-kareem"}
            return httpx.Response(200, content=b"\x01\x00" * 100, headers=headers)
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ready", "stt": {"device": "cuda"}})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def provider(seen):
    return LocalSpeechProvider("http://speech:8000/", transport=speech_service(seen))


async def test_voices_come_with_each_languages_default():
    catalog = await provider({}).voices()
    assert catalog.defaults == {"ar": "piper-ar-kareem", "en": "piper-en-lessac"}
    assert [v.id for v in catalog.voices] == ["piper-ar-kareem", "kokoro-af_heart"]
    assert catalog.voices[1].slow_on_cpu and not catalog.voices[0].slow_on_cpu


async def test_speak_streams_pcm_with_its_rate_and_voice():
    seen = {}
    async with provider(seen).speak("مرحبا.", lang="ar") as audio:
        pcm = b"".join([chunk async for chunk in audio.chunks])
    assert audio.sample_rate == 22050 and audio.voice == "piper-ar-kareem"
    assert len(pcm) == 200
    assert seen["body"] == {"text": "مرحبا.", "voice": None, "lang": "ar", "speed": 1.0}


async def test_an_unknown_voice_is_an_http_error():
    with pytest.raises(httpx.HTTPStatusError):
        async with provider({}).speak("Hi.", voice="nope"):
            pass


async def test_health_is_passed_through():
    assert (await provider({}).health())["stt"]["device"] == "cuda"


def test_the_transcript_socket_url_follows_the_base_url():
    assert LocalSpeechProvider("http://speech:8000/").transcript_url() == "ws://speech:8000/stt?lang=auto"
    assert LocalSpeechProvider("https://s.example").transcript_url("ar") == "wss://s.example/stt?lang=ar"
    assert LocalSpeechProvider("http://h:8090").transcript_url("fr") == "ws://h:8090/stt?lang=auto"


def test_the_factory_is_off_by_default_and_refuses_what_it_cannot_build(monkeypatch):
    assert SpeechFactory(Settings()).create() is None

    monkeypatch.setenv("SPEECH_PROVIDER", "local")
    monkeypatch.setenv("SPEECH_URL", "http://host.docker.internal:8090")
    built = SpeechFactory(Settings()).create()
    assert isinstance(built, LocalSpeechProvider) and built.base_url == "http://host.docker.internal:8090"

    monkeypatch.setenv("SPEECH_PROVIDER", "cloud")
    with pytest.raises(UnsupportedProviderError):
        SpeechFactory(Settings()).create()


def test_the_provider_cache_builds_speech_once(monkeypatch):
    monkeypatch.setenv("SPEECH_PROVIDER", "local")
    cache = ProviderCache(Settings())
    assert cache.speech() is cache.speech()
    monkeypatch.setenv("SPEECH_PROVIDER", "")
    assert ProviderCache(Settings()).speech() is None
