"""Settings that hold for the whole app, read through a short per-process cache.

The first one is the guardrails switch in chat settings: one value for every
notebook and every user. A key that was never set falls back to its .env
value (GUARDRAILS_ENABLED), so a fresh database behaves as before.

Every answer reads the switch, so the value is cached for CACHE_S. The cache
lives on the app (one per process), and other uvicorn workers see a change
within CACHE_S; the worker that made the change sees it at once.
"""

from time import monotonic
from typing import Any

from data.repositories.interfaces import AppSettingsRepository
from shared.utils import get_logger, get_settings

logger = get_logger(__name__)

GUARDRAILS_ENABLED = "guardrails_enabled"
WEB_SEARCH_PROVIDER = "web_search_provider"
CACHE_S = 5.0


class AppSettingsService:
    def __init__(self, repository: AppSettingsRepository, cache: dict | None = None, clock=monotonic) -> None:
        self.repository = repository
        # key -> (value, expires_at); shared across requests through the app.
        self.cache = cache if cache is not None else {}
        self.clock = clock

    async def _stored(self, key: str) -> Any | None:
        cached = self.cache.get(key)
        if cached is not None and cached[1] > self.clock():
            return cached[0]
        value = await self.repository.get(key)
        self.cache[key] = (value, self.clock() + CACHE_S)
        return value

    async def guardrails(self) -> dict:
        """``{"enabled": bool, "source": "db" | "env"}`` for the guardrails switch."""
        stored = await self._stored(GUARDRAILS_ENABLED)
        if stored is None:
            return {"enabled": bool(get_settings().GUARDRAILS_ENABLED), "source": "env"}
        return {"enabled": bool(stored), "source": "db"}

    async def guardrails_enabled(self) -> bool:
        return (await self.guardrails())["enabled"]

    async def set_guardrails(self, enabled: bool, user_id: str | None) -> dict:
        await self.repository.set(GUARDRAILS_ENABLED, bool(enabled), user_id)
        self.cache.pop(GUARDRAILS_ENABLED, None)
        logger.info("Guardrails switched %s for every notebook by user %s", "on" if enabled else "off", user_id)
        return await self.guardrails()

    async def web_search(self, available: list[str]) -> dict:
        """``{"provider", "providers", "source"}``: the engine answers search with, among *available*.

        The stored choice wins while that engine is still configured; otherwise
        WEB_SEARCH_PROVIDER. "" when web search is off.
        """
        stored = await self._stored(WEB_SEARCH_PROVIDER)
        if stored and stored in available:
            return {"provider": stored, "providers": available, "source": "db"}
        default = (get_settings().WEB_SEARCH_PROVIDER or "").strip().lower()
        return {"provider": default if available else "", "providers": available, "source": "env"}

    async def set_web_search(self, provider: str, available: list[str], user_id: str | None) -> dict:
        if provider not in available:
            raise ValueError(f"{provider!r} is not set up on this server (available: {available})")
        await self.repository.set(WEB_SEARCH_PROVIDER, provider, user_id)
        self.cache.pop(WEB_SEARCH_PROVIDER, None)
        logger.info("Web search engine set to %s for every notebook by user %s", provider, user_id)
        return await self.web_search(available)
