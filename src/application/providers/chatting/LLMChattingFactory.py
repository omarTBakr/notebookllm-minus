from shared.enums import (
    CHAT_PROVIDER_API_KEY_FIELDS,
    CHAT_PROVIDER_SETTING_KWARGS,
    LLMChattingProvider,
)
from shared.exceptions import UnsupportedProviderError
from shared.utils import Settings, get_logger

from ..setting_kwargs import setting_kwargs
from .AnthropicChatProvider import AnthropicChatProvider
from .CohereChatProvider import CohereChatProvider
from .GoogleChatProvider import GoogleChatProvider
from .LLMChattingInterface import LLMChattingInterface
from .NvidiaChatProvider import NvidiaChatProvider
from .OllamaChatProvider import OllamaChatProvider
from .OpenAIChatProvider import OpenAIChatProvider
from .OpenRouterChatProvider import OpenRouterChatProvider


def _thinking_flag(value: str) -> bool | str:
    """Turn the GENERATION_THINKING setting into what the SDK expects.

    "true"/"false" become booleans; "low"/"medium"/"high" pass through as the
    level string those models accept.
    """
    normalized = str(value).strip().lower()

    if normalized in ("true", "1", "yes", "on"):
        return True

    if normalized in ("false", "0", "no", "off", ""):
        return False

    return normalized


class LLMChattingFactory:
    """Builds the configured text-generation provider from ``Settings``.

    Holds the whole mapping from backend name to class and API key, so the rest
    of the application never names a vendor.
    """

    _PROVIDERS = {
        LLMChattingProvider.ANTHROPIC: AnthropicChatProvider,
        LLMChattingProvider.OPENAI: OpenAIChatProvider,
        LLMChattingProvider.GOOGLE: GoogleChatProvider,
        LLMChattingProvider.COHERE: CohereChatProvider,
        LLMChattingProvider.NVIDIA: NvidiaChatProvider,
        LLMChattingProvider.OPENROUTER: OpenRouterChatProvider,
        LLMChattingProvider.OLLAMA: OllamaChatProvider,
    }

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.logger = get_logger(type(self).__module__)

    def create(self, provider: LLMChattingProvider | str | None = None) -> LLMChattingInterface:
        """Build the provider named by *provider*, or by GENERATION_BACKEND."""
        name = provider or self.settings.GENERATION_BACKEND

        try:
            # getattr(..., "value") first: str(SomeEnum.MEMBER) is
            # "SomeEnum.MEMBER", not "member", so a passed-in enum would
            # otherwise look like an unknown provider.
            chosen = LLMChattingProvider(str(getattr(name, "value", name)).strip().lower())
        except ValueError as exc:
            raise UnsupportedProviderError(
                f"Unknown chatting provider {name!r}. Supported: " f"{[p.value for p in LLMChattingProvider]}"
            ) from exc

        kwargs = {
            "model_id": self.settings.GENERATION_MODEL_ID,
            "default_max_tokens": self.settings.GENERATION_DEFAULT_MAX_TOKENS,
            "default_temperature": self.settings.GENERATION_DEFAULT_TEMPERATURE,
        }

        if chosen is LLMChattingProvider.OLLAMA:
            # Local: a host to reach, no key to check.
            kwargs["base_url"] = self.settings.ollama_base_url
            # A caller's thinking=False (guards, planner, voice) wins over the
            # .env default, and Ollama is sent think=false for it.
            override = self.settings.CHAT_THINKING_OVERRIDE
            kwargs["thinking"] = override if override is not None else _thinking_flag(self.settings.GENERATION_THINKING)
            # None unless a caller asked for a window, in which case the
            # provider omits the option and Ollama keeps its own default.
            kwargs["num_ctx"] = self.settings.OLLAMA_NUM_CTX
        else:
            api_key = getattr(self.settings, CHAT_PROVIDER_API_KEY_FIELDS[chosen])
            if not api_key:
                # Fail here, at startup, rather than on the first user request.
                raise UnsupportedProviderError(
                    f"{CHAT_PROVIDER_API_KEY_FIELDS[chosen]} is not set, so the "
                    f"{chosen.value!r} chatting provider cannot be built"
                )
            kwargs["api_key"] = api_key

            # Only the OpenAI-compatible providers understand it; the others
            # take **kwargs and would swallow it silently, so it is passed
            # where it means something and nowhere else.
            if issubclass(self._PROVIDERS[chosen], OpenAIChatProvider):
                kwargs["thinking"] = self.settings.CHAT_THINKING_OVERRIDE

        # Whatever else this provider takes from .env — an endpoint, a limit —
        # named once in CHAT_PROVIDER_SETTING_KWARGS rather than as a branch
        # per vendor here. An unset or blank field is not passed at all, so
        # the provider's own signature default stands.
        kwargs.update(setting_kwargs(self.settings, CHAT_PROVIDER_SETTING_KWARGS.get(chosen, {})))

        self.logger.info(
            "Building chatting provider %r (model=%r)",
            chosen.value,
            self.settings.GENERATION_MODEL_ID,
        )
        return self._PROVIDERS[chosen](**kwargs)
