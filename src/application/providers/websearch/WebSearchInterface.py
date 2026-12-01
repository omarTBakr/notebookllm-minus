"""What a web search backend answers: a ranked list of pages, each with some text."""

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class WebResult:
    title: str
    url: str
    #: The backend's own text for the page: a snippet (SearXNG) or an extract
    #: (Tavily). Replaced by the page's article text when it can be fetched.
    content: str


class WebSearchInterface(ABC):
    name: str = "web"

    @abstractmethod
    async def search(self, query: str, max_results: int, lang: str | None = None) -> list[WebResult]:
        """The best pages for *query*, best first, at most *max_results*."""


def clean(results: list[WebResult], max_results: int) -> list[WebResult]:
    """Drop results without an http(s) URL and repeats of a URL, keep the order."""
    seen: set[str] = set()
    kept = []
    for result in results:
        url = (result.url or "").strip()
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        seen.add(url)
        kept.append(WebResult(title=(result.title or url).strip(), url=url, content=(result.content or "").strip()))
        if len(kept) >= max_results:
            break
    return kept
