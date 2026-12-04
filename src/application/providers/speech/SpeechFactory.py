from shared.exceptions import UnsupportedProviderError
from shared.utils import Settings

from .LocalSpeechProvider import LocalSpeechProvider
from .SpeechInterface import SpeechInterface


class SpeechFactory:
    """Builds the backend SPEECH_PROVIDER names, or None when voice mode is off."""

    PROVIDERS = ("local",)

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def create(self) -> SpeechInterface | None:
        provider = (self.settings.SPEECH_PROVIDER or "").strip().lower()
        if not provider:
            return None
        if provider == "local":
            return LocalSpeechProvider(self.settings.SPEECH_URL, timeout=self.settings.SPEECH_TIMEOUT_S)
        raise UnsupportedProviderError(f"Unknown speech provider {provider!r}. Supported: {list(self.PROVIDERS)}")
