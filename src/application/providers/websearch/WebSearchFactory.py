from shared.exceptions import UnsupportedProviderError
from shared.utils import Settings

from .SearxngProvider import SearxngProvider
from .TavilyProvider import TavilyProvider
from .WebSearchInterface import WebSearchInterface


class WebSearchFactory:
    """Builds the backend WEB_SEARCH_PROVIDER names, or None when web search is off."""

    PROVIDERS = ("searxng", "tavily")

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def create(self) -> WebSearchInterface | None:
        provider = (self.settings.WEB_SEARCH_PROVIDER or "").strip().lower()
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
