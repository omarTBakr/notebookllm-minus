"""The `speech` service (speech/ in this repository): Whisper, Piper and Kokoro, all local.

Nothing said or heard leaves the machine. The service answers HTTP for voices
and spoken replies, and a WebSocket for the live transcript.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from shared.exceptions import SpeechUnavailableError

from .SpeechInterface import (
    SpeechInterface,
    SpokenAudio,
    TranscriptStream,
    Voice,
    VoiceCatalog,
)


class _SocketTranscript(TranscriptStream):
    """The speech service's /stt WebSocket: binary PCM frames up, JSON events down."""

    def __init__(self, socket) -> None:
        self._socket = socket

    async def send_audio(self, pcm: bytes) -> None:
        await self._socket.send(pcm)

    async def set_lang(self, lang: str | None) -> None:
        await self._socket.send(json.dumps({"type": "lang", "lang": lang if lang in ("ar", "en") else "auto"}))

    async def end(self) -> None:
        await self._socket.send(json.dumps({"type": "end"}))

    async def events(self) -> AsyncIterator[dict]:
        from websockets.exceptions import ConnectionClosed

        try:
            async for message in self._socket:
                if isinstance(message, str):
                    yield json.loads(message)
        except ConnectionClosed:
            pass
        # 1013: the service accepted the socket but is still loading its
        # models. Said out loud, rather than a transcript that just stops.
        close = getattr(self._socket, "close_code", None)
        if close == 1013:
            yield {"type": "error", "detail": "The speech service is still loading."}


class LocalSpeechProvider(SpeechInterface):
    name = "local"

    def __init__(self, base_url: str, timeout: float = 30.0, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, transport=self._transport, timeout=self.timeout)

    async def health(self) -> dict:
        async with self._client() as client:
            response = await client.get("/health")
            response.raise_for_status()
            return response.json()

    async def voices(self) -> VoiceCatalog:
        async with self._client() as client:
            response = await client.get("/voices")
            response.raise_for_status()
            payload = response.json()
        voices = [
            Voice(
                id=item["id"],
                lang=item["lang"],
                label=item.get("label") or item["id"],
                description=item.get("description") or "",
                slow_on_cpu=bool(item.get("slow_on_cpu")),
            )
            for item in payload.get("voices") or []
        ]
        return VoiceCatalog(voices=voices, defaults=dict(payload.get("defaults") or {}))

    @asynccontextmanager
    async def speak(
        self, text: str, voice: str | None = None, lang: str | None = None, speed: float = 1.0
    ) -> AsyncIterator[SpokenAudio]:
        body = {"text": text, "voice": voice, "lang": lang, "speed": speed}
        async with self._client() as client:
            async with client.stream("POST", "/tts", json=body) as response:
                if response.is_error:
                    await response.aread()
                    response.raise_for_status()
                yield SpokenAudio(
                    sample_rate=int(response.headers["x-sample-rate"]),
                    voice=response.headers.get("x-voice", voice or ""),
                    chunks=response.aiter_bytes(),
                )

    @asynccontextmanager
    async def transcribe(self, lang: str | None = None) -> AsyncIterator[TranscriptStream]:
        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidHandshake

        try:
            socket = await connect(self.transcript_url(lang), open_timeout=self.timeout, max_size=2**20)
        except (OSError, TimeoutError, InvalidHandshake) as exc:
            # Down, or up but still loading its models (it refuses with 1013).
            raise SpeechUnavailableError(f"The speech service is not accepting transcripts: {exc}") from exc
        async with socket:
            yield _SocketTranscript(socket)

    def transcript_url(self, lang: str | None = None) -> str:
        ws = "wss" + self.base_url[5:] if self.base_url.startswith("https") else "ws" + self.base_url[4:]
        return f"{ws}/stt?lang={lang if lang in ('ar', 'en') else 'auto'}"
