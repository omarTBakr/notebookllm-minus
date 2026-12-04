from shared.exceptions import UnsupportedProviderError
from shared.utils import Settings

from .SearxngProvider import SearxngProvider
from .TavilyProvider import TavilyProvider
from .WebSearchInterface import WebSearchInterface


class WebSearchFactory:
    """Builds a web search backend: the one named, else WEB_SEARCH_PROVIDER, or None when off.

    WEB_SEARCH_PROVIDER switches web search on and names the default engine.
    Chat settings can pick another of the ``available()`` ones (an app-wide
    choice, stored in app_settings).
    """

    PROVIDERS = ("searxng", "tavily")

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def default(self) -> str:
        """The engine .env names, or "" when web search is off."""
        return (self.settings.WEB_SEARCH_PROVIDER or "").strip().lower()

    def available(self) -> list[str]:
        """The engines this server can use: none while web search is off, else each configured one."""
        if not self.default():
            return []
        found = []
        if (self.settings.SEARXNG_URL or "").strip():
            found.append("searxng")
        if (self.settings.TAVILY_API_KEY or "").strip():
            found.append("tavily")
        return found

    def create(self, provider: str | None = None) -> WebSearchInterface | None:
        if not self.default():
            return None
        provider = (provider or self.default()).strip().lower()
        timeout = self.settings.WEB_SEARCH_TIMEOUT_S

        if not provider:
            return None
        if provider == "searxng":
            return SearxngProvider(self.settings.SEARXNG_URL, timeout=timeout)
        if provider == "tavily":
            if not self.settings.TAVILY_API_KEY:
                raise UnsupportedProviderError("WEB_SEARCH_PROVIDER is tavily but TAVILY_API_KEY is not set")
            return TavilyProvider(self.settings.TAVILY_API_KEY, timeout=timeout)

        raise UnsupportedProviderError(f"Unknown web search provider {provider!r}. Supported: {list(self.PROVIDERS)}")
