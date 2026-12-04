"""SearXNG: a self-hosted metasearch engine, queried over its JSON API.

Free and keyless, and the question only leaves the machine as the queries
SearXNG itself sends to the engines it is configured to use. The instance must
allow ``format=json`` (``search.formats`` in its settings.yml).
"""

import httpx

from .WebSearchInterface import WebResult, WebSearchInterface, clean


class SearxngProvider(WebSearchInterface):
    name = "searxng"

    def __init__(self, base_url: str, timeout: float = 15.0, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._transport = transport

    async def search(self, query: str, max_results: int, lang: str | None = None) -> list[WebResult]:
        params = {"q": query, "format": "json", "safesearch": 1}
        if lang:
            params["language"] = lang
        async with httpx.AsyncClient(transport=self._transport, timeout=self.timeout) as client:
            response = await client.get(f"{self.base_url}/search", params=params)
            response.raise_for_status()
            payload = response.json()

        results = [
            WebResult(title=item.get("title") or "", url=item.get("url") or "", content=item.get("content") or "")
            for item in payload.get("results") or []
        ]
        return clean(results, max_results)
