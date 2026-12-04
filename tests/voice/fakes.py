"""Stand-ins for the speech service and the answer path, for voice-mode tests."""

import asyncio
from contextlib import asynccontextmanager

from application.providers.speech import (
    SpeechInterface,
    SpokenAudio,
    TranscriptStream,
    VoiceCatalog,
)


class FakeTranscript(TranscriptStream):
    """Events pushed by the test; audio and commands recorded."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()
        self.audio: list[bytes] = []
        self.langs: list = []
        self.ended = False

    async def push(self, *events: dict) -> None:
        for event in events:
            await self.queue.put(event)

    async def send_audio(self, pcm: bytes) -> None:
        self.audio.append(pcm)

    async def set_lang(self, lang) -> None:
        self.langs.append(lang)

    async def end(self) -> None:
        self.ended = True
        await self.queue.put(None)

    async def events(self):
        while (event := await self.queue.get()) is not None:
            yield event


class FakeSpeech(SpeechInterface):
    """Speaks each sentence as two PCM chunks, the first an odd number of bytes."""

    def __init__(self, gate: asyncio.Event | None = None, fail: bool = False) -> None:
        self.spoken: list[tuple[str, str | None, str | None]] = []
        self.transcript = FakeTranscript()
        self.gate = gate
        self.fail = fail

    async def health(self) -> dict:
        return {"status": "ready", "stt": {"model": "whisper", "device": "cpu"}, "tts": {"loaded": []}}

    async def voices(self) -> VoiceCatalog:
        return VoiceCatalog(voices=[], defaults={"ar": "piper-ar-kareem", "en": "piper-en-lessac"})

    @asynccontextmanager
    async def speak(self, text, voice=None, lang=None, speed=1.0):
        if self.fail:
            raise RuntimeError("speech service down")
        self.spoken.append((text, voice, lang))

        async def chunks():
            if self.gate is not None:
                await self.gate.wait()
            yield b"\x01\x02\x03"
            yield b"\x04\x05\x06"

        yield SpokenAudio(sample_rate=22050, voice=voice or "default", chunks=chunks())

    @asynccontextmanager
    async def transcribe(self, lang=None):
        if lang:
            self.transcript.langs.append(lang)
        yield self.transcript

    def transcript_url(self, lang=None) -> str:
        return "ws://speech/stt"


def scripted_answer(*deltas: str, stored: list | None = None, hold: asyncio.Event | None = None):
    """An ``answer`` callable streaming *deltas*; what it was asked and kept go in *stored*."""

    async def answer(question: str, lang: str):
        text = []
        try:
            yield {"type": "meta", "grounded": False, "citations": [], "memories": []}
            for delta in deltas:
                if hold is not None and delta == "|":
                    await hold.wait()
                    continue
                text.append(delta)
                yield {"type": "delta", "text": delta}
                await asyncio.sleep(0)
            yield {"type": "done"}
        finally:
            if stored is not None:
                stored.append((question, lang, "".join(text)))

    return answer
