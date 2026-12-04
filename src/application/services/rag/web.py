"""Web pages as passages: search, read the best few, and shape them like hits.

A web hit is a dict with the same keys a vector hit has (``id``, ``text``,
``metadata``), so the prompt numbering, the complex path's global numbering
and the citations treat it like any other passage. What marks it is
``metadata.kind == "web"`` and a ``url``: no asset, no chunk, nothing to open
in the viewer, a link instead.

The search backend's snippet is a sentence or two. The best
WEB_SEARCH_FETCH_PAGES results are fetched and read as articles, through the
same SSRF-safe fetcher a link source uses (UrlSourceService), and their text
replaces the snippet. A page that cannot be fetched keeps its snippet. A
search that fails costs the web passages, never the answer.
"""

import asyncio

from application.providers.websearch import WebResult, WebSearchInterface
from shared.utils import get_logger, get_settings

logger = get_logger(__name__)


class WebSearchService:
    def __init__(self, backend: WebSearchInterface, fetcher=None, settings=None) -> None:
        self.backend = backend
        self.settings = settings or get_settings()
        # UrlSourceService, or a stand-in in tests. Built lazily: it imports
        # the ingest package, which a chat-only test does not need.
        self._fetcher = fetcher

    @property
    def fetcher(self):
        if self._fetcher is None:
            from application.services.ingest.UrlSourceService import UrlSourceService

            self._fetcher = UrlSourceService()
        return self._fetcher

    async def hits(self, query: str, lang: str | None = None) -> list[dict]:
        """Web passages for *query*, best first. Raises when the search itself fails."""
        results = await self.backend.search(query, self.settings.WEB_SEARCH_MAX_RESULTS, lang)
        if not results:
            return []

        fetch_count = min(self.settings.WEB_SEARCH_FETCH_PAGES, len(results))
        texts = await asyncio.gather(*(self._read(result) for result in results[:fetch_count]))
        texts = list(texts) + [None] * (len(results) - fetch_count)

        cap = self.settings.WEB_SEARCH_MAX_CHARS
        hits = []
        for result, text in zip(results, texts):
            content = (text or result.content or "").strip()
            if not content:
                continue
            hits.append(web_hit(result, content[:cap]))
        return hits

    async def _read(self, result: WebResult) -> str | None:
        """The page's article text, or None to fall back to the snippet."""
        try:
            async with asyncio.timeout(self.settings.WEB_SEARCH_TIMEOUT_S):
                _, content_type, _, body = await self.fetcher._download(result.url)
            if "html" not in content_type and not body.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
                return None
            _, text = await asyncio.to_thread(self.fetcher._extract_article, body, result.url)
            return text or None
        except Exception as exc:  # noqa: BLE001 - any failure falls back to the snippet
            logger.debug("Could not read %s; using its snippet: %s", result.url, exc)
            return None


def web_hit(result: WebResult, content: str) -> dict:
    """A search result shaped like a retrieval hit."""
    return {
        "id": f"web:{result.url}",
        "text": content,
        "score": None,
        "metadata": {
            "kind": "web",
            "source": f"{result.title} ({result.url})",
            "title": result.title,
            "url": result.url,
        },
    }


def is_web(hit: dict) -> bool:
    return (hit.get("metadata") or {}).get("kind") == "web"
