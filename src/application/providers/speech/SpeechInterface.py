"""What a speech backend offers voice mode: voices, spoken replies, and a live transcript."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass


@dataclass(frozen=True)
class Voice:
    id: str
    lang: str  # "ar" or "en"
    label: str
    description: str
    #: Takes about 2 s per sentence when the speech service runs on the CPU.
    slow_on_cpu: bool = False


@dataclass(frozen=True)
class VoiceCatalog:
    voices: list[Voice]
    #: The voice each language uses when the user has not picked one.
    defaults: dict[str, str]


@dataclass(frozen=True)
class SpokenAudio:
    """Mono 16-bit PCM, streamed a sentence at a time."""

    sample_rate: int
    voice: str
    chunks: AsyncIterator[bytes]


class SpeechInterface(ABC):
    name: str = "speech"

    @abstractmethod
    async def health(self) -> dict:
        """The backend's own status: "ready", "loading" or "error", and Whisper's device."""

    @abstractmethod
    async def voices(self) -> VoiceCatalog:
        """Every voice the user can pick, with each language's default."""

    @abstractmethod
    def speak(
        self, text: str, voice: str | None = None, lang: str | None = None, speed: float = 1.0
    ) -> AbstractAsyncContextManager[SpokenAudio]:
        """*text* spoken by *voice* (or *lang*'s default); the audio streams while the context is open."""

    @abstractmethod
    def transcript_url(self, lang: str | None = None) -> str:
        """The WebSocket that turns 16 kHz PCM into speech_start / partial / final events."""
