"""Tavily: a hosted search API made for grounding a model. Needs TAVILY_API_KEY.

The question is sent to Tavily, a third party: say so wherever this is chosen.
"""

import httpx

from .WebSearchInterface import WebResult, WebSearchInterface, clean

TAVILY_URL = "https://api.tavily.com/search"


class TavilyProvider(WebSearchInterface):
    name = "tavily"

    def __init__(self, api_key: str, timeout: float = 15.0, transport: httpx.AsyncBaseTransport | None = None):
        self.api_key = api_key
        self.timeout = timeout
        self._transport = transport

    async def search(self, query: str, max_results: int, lang: str | None = None) -> list[WebResult]:
        body = {"query": query, "max_results": max_results, "search_depth": "basic", "include_answer": False}
        headers = {"Authorization": f"Bearer {self.api_key}"}
        async with httpx.AsyncClient(transport=self._transport, timeout=self.timeout) as client:
            response = await client.post(TAVILY_URL, json=body, headers=headers)
            response.raise_for_status()
            payload = response.json()

        results = [
            WebResult(title=item.get("title") or "", url=item.get("url") or "", content=item.get("content") or "")
            for item in payload.get("results") or []
        ]
        return clean(results, max_results)
