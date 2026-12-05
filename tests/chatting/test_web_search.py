"""Web search grounding: backends, web passages, and how they join an answer."""

import json

import httpx
import pytest

from application.providers.websearch import (
    SearxngProvider,
    TavilyProvider,
    WebResult,
    WebSearchFactory,
)
from application.services.rag.ChatService import ChatService
from application.services.rag.web import WebSearchService
from shared.exceptions import UnsupportedProviderError
from shared.utils import Settings, get_settings
from tests.chatting.test_agentic_rag import FakeNLP, PlannerClient, collect, hit, plan
from tests.support.llm import FakeStreamingChatClient

# --- backends -------------------------------------------------------------------------


async def test_searxng_asks_for_json_and_cleans_the_results():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "A", "url": "https://a.example/1", "content": "alpha"},
                    {"title": "A again", "url": "https://a.example/1", "content": "dup"},
                    {"title": "Bad", "url": "javascript:x", "content": "no"},
                    {"title": "B", "url": "https://b.example/2", "content": "beta"},
                ]
            },
        )

    provider = SearxngProvider("http://searxng:8080/", transport=httpx.MockTransport(handler))
    results = await provider.search("rain in halden", 5, lang="en")

    assert seen["url"].path == "/search"
    assert seen["url"].params["format"] == "json" and seen["url"].params["q"] == "rain in halden"
    assert [r.url for r in results] == ["https://a.example/1", "https://b.example/2"]


async def test_tavily_sends_the_key_and_reads_the_results():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"results": [{"title": "T", "url": "https://t.example", "content": "c"}]})

    provider = TavilyProvider("tvly-key", transport=httpx.MockTransport(handler))
    results = await provider.search("q", 3)

    assert seen["auth"] == "Bearer tvly-key"
    assert seen["body"]["query"] == "q" and seen["body"]["max_results"] == 3
    assert results == [WebResult(title="T", url="https://t.example", content="c")]


def test_the_factory_is_off_by_default_and_refuses_what_it_cannot_build(monkeypatch):
    assert WebSearchFactory(Settings()).create() is None

    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "searxng")
    assert isinstance(WebSearchFactory(Settings()).create(), SearxngProvider)

    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "tavily")
    with pytest.raises(UnsupportedProviderError):
        WebSearchFactory(Settings()).create()  # no key

    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "bing")
    with pytest.raises(UnsupportedProviderError):
        WebSearchFactory(Settings()).create()


# --- web passages ---------------------------------------------------------------------


class FakeBackend:
    def __init__(self, results=None, error=None):
        self.results = results or []
        self.error = error
        self.queries = []

    async def search(self, query, max_results, lang=None):
        self.queries.append(query)
        if self.error:
            raise self.error
        return self.results[:max_results]


class FakeFetcher:
    """Serves an article for some URLs and fails for the rest."""

    def __init__(self, pages):
        self.pages = pages

    async def _download(self, url):
        if url not in self.pages:
            raise RuntimeError("unreachable")
        return url, "text/html", {}, self.pages[url].encode()

    @staticmethod
    def _extract_article(body, url):
        return "title", body.decode()


def results(*names):
    return [WebResult(title=f"Page {n}", url=f"https://{n}.example/", content=f"snippet {n}") for n in names]


async def test_the_best_pages_are_read_in_full_and_the_rest_keep_their_snippet(monkeypatch):
    monkeypatch.setenv("WEB_SEARCH_FETCH_PAGES", "2")
    fetcher = FakeFetcher({"https://a.example/": "full text of a"})  # b fails, c is not fetched
    service = WebSearchService(FakeBackend(results("a", "b", "c")), fetcher=fetcher, settings=get_settings())

    hits = await service.hits("q")

    assert [h["text"] for h in hits] == ["full text of a", "snippet b", "snippet c"]
    assert all(h["metadata"]["kind"] == "web" for h in hits)
    assert hits[0]["metadata"]["url"] == "https://a.example/"


async def test_a_page_is_cut_to_the_character_cap(monkeypatch):
    monkeypatch.setenv("WEB_SEARCH_MAX_CHARS", "10")
    fetcher = FakeFetcher({"https://a.example/": "x" * 100})
    service = WebSearchService(FakeBackend(results("a")), fetcher=fetcher, settings=get_settings())

    assert len((await service.hits("q"))[0]["text"]) == 10


# --- answering with the web -----------------------------------------------------------


def make(nlp, planner, backend):
    generator = FakeStreamingChatClient(reply="answer [1]")
    web = WebSearchService(backend, fetcher=FakeFetcher({}), settings=get_settings())
    service = ChatService(generation_client=generator, nlp_controller=nlp, planner_client=planner, web_search=web)
    return service, generator


async def test_with_the_setting_off_the_web_is_never_asked():
    backend = FakeBackend(results("a"))
    service, _ = make(FakeNLP({"q": [hit("1")]}), PlannerClient(plan("simple", "q", "q")), backend)

    await collect(service, question="q")

    assert backend.queries == []


async def test_web_pages_are_numbered_after_the_notebooks_passages():
    backend = FakeBackend(results("a", "b"))
    nlp = FakeNLP({"rephrased": [hit("1"), hit("2")]})
    service, generator = make(nlp, PlannerClient(plan("simple", "standalone q", "rephrased")), backend)

    events = await collect(service, question="q", web_search=True)

    assert backend.queries == ["standalone q"]
    meta = next(e for e in events if e["type"] == "meta")
    assert [c["num"] for c in meta["citations"]] == [1, 2, 3, 4]
    web = meta["citations"][2]
    assert web["kind"] == "web" and web["url"] == "https://a.example/" and web["asset_id"] is None
    prompt = generator.calls[-1]["messages"][-1]["content"]
    assert "## Document 3" in prompt and "https://a.example/" in prompt and "snippet a" in prompt


async def test_a_notebook_with_no_sources_can_answer_from_the_web():
    backend = FakeBackend(results("a"))
    service, _ = make(FakeNLP({}, points=0), PlannerClient(plan("simple", "q", "q")), backend)

    events = await collect(service, question="q", web_search=True)

    meta = next(e for e in events if e["type"] == "meta")
    assert meta["grounded"] is True and meta["citations"][0]["kind"] == "web"


async def test_small_talk_does_not_search_the_web():
    backend = FakeBackend(results("a"))
    service, _ = make(FakeNLP({}, points=0), PlannerClient(plan("chitchat", "hello", "hello")), backend)

    await collect(service, question="hello", web_search=True)

    assert backend.queries == []


async def test_a_failed_search_answers_without_the_web():
    backend = FakeBackend(error=RuntimeError("searxng down"))
    service, _ = make(FakeNLP({"q": [hit("1")]}), PlannerClient(plan("simple", "q", "q")), backend)

    events = await collect(service, question="q", web_search=True)

    meta = next(e for e in events if e["type"] == "meta")
    assert [c.get("kind") for c in meta["citations"]] == ["text"]
    assert events[-1] == {"type": "done"}


async def test_each_part_of_a_complex_question_gets_its_own_web_pages():
    backend = FakeBackend(results("a"))
    nlp = FakeNLP({"part a": [hit("1")], "part b": [hit("2")]})
    planner = PlannerClient(plan("complex", "a and b?", "part a", "part b"))
    service, _ = make(nlp, planner, backend)

    events = await collect(service, question="a and b?", web_search=True)

    assert sorted(backend.queries) == ["part a", "part b"]
    meta = next(e for e in events if e["type"] == "meta")
    # The same page found by both parts is one citation.
    assert [c.get("kind") for c in meta["citations"]] == ["text", "web", "text"]
    sub_prompts = [p for p in planner.prompts if "Part:" in p]
    assert all("https://a.example/" in p for p in sub_prompts)


# --- the web search tool: off / auto / always -----------------------------------------


def web_steps(events):
    return [e for e in events if e["type"] == "step" and e["phase"] == "web"]


async def test_a_legacy_true_means_always_and_announces_the_search_before_meta():
    backend = FakeBackend(results("a", "b"))
    service, _ = make(FakeNLP({"q": [hit("1")]}), PlannerClient(plan("simple", "q", "q")), backend)

    events = await collect(service, question="q", web_search=True)

    steps = web_steps(events)
    assert steps == [
        {"type": "step", "phase": "web", "status": "searching", "queries": ["q"]},
        {"type": "step", "phase": "web", "status": "done", "pages": 2, "failed": False},
    ]
    kinds = [e["type"] for e in events]
    assert kinds.index("step") < kinds.index("meta")


async def test_always_searches_even_when_the_planner_says_no():
    backend = FakeBackend(results("a"))
    service, _ = make(FakeNLP({"q": [hit("1")]}), PlannerClient(plan("simple", "q", "q", web=False)), backend)

    await collect(service, question="q", web_search="always")

    assert backend.queries == ["q"]


async def test_auto_searches_the_planners_web_query_when_it_needs_the_web():
    backend = FakeBackend(results("a"))
    planner = PlannerClient(
        plan("simple", "What is new in the tram app?", "tram app", web=True, web_query="tram app news")
    )
    service, _ = make(FakeNLP({"tram app": [hit("1")]}), planner, backend)

    events = await collect(service, question="what's new in it?", web_search="auto")

    assert backend.queries == ["tram app news"]
    meta = next(e for e in events if e["type"] == "meta")
    assert [c.get("kind") for c in meta["citations"]] == ["text", "web"]


async def test_auto_leaves_the_web_alone_when_the_notebook_answers_it():
    backend = FakeBackend(results("a"))
    service, _ = make(FakeNLP({"q": [hit("1")]}), PlannerClient(plan("simple", "q", "q", web=False)), backend)

    events = await collect(service, question="q", web_search="auto")

    assert backend.queries == []
    assert web_steps(events) == []


async def test_auto_searches_when_the_notebook_finds_nothing():
    backend = FakeBackend(results("a"))
    service, _ = make(FakeNLP({}), PlannerClient(plan("simple", "q", "q", web=False)), backend)

    await collect(service, question="q", web_search="auto")

    assert backend.queries == ["q"]


async def test_off_never_searches():
    backend = FakeBackend(results("a"))
    service, _ = make(FakeNLP({}), PlannerClient(plan("simple", "q", "q", web=True)), backend)

    await collect(service, question="q", web_search="off")

    assert backend.queries == []


async def test_a_failed_search_is_announced_as_failed():
    backend = FakeBackend(error=RuntimeError("searxng down"))
    service, _ = make(FakeNLP({"q": [hit("1")]}), PlannerClient(plan("simple", "q", "q")), backend)

    events = await collect(service, question="q", web_search="always")

    assert web_steps(events)[-1] == {"type": "step", "phase": "web", "status": "done", "pages": 0, "failed": True}


async def test_a_spoken_turn_on_auto_searches_only_when_the_notebook_has_nothing():
    backend = FakeBackend(results("a"))
    service, _ = make(FakeNLP({"q": [hit("1")]}), PlannerClient(plan("simple", "q", "q", web=True)), backend)
    await collect(service, question="q", web_search="auto", spoken=True)
    assert backend.queries == []

    service, _ = make(FakeNLP({}, points=0), PlannerClient(plan("simple", "q", "q")), backend)
    await collect(service, question="q", web_search="auto", spoken=True)
    assert backend.queries == ["q"]


async def test_auto_on_a_complex_question_searches_only_the_parts_the_notebook_missed():
    backend = FakeBackend(results("a"))
    nlp = FakeNLP({"part a": [hit("1")]})  # nothing for part b
    planner = PlannerClient(plan("complex", "a and b?", "part a", "part b", web=False))
    service, _ = make(nlp, planner, backend)

    events = await collect(service, question="a and b?", web_search="auto")

    assert backend.queries == ["part b"]
    assert web_steps(events)[0]["queries"] == ["part b"]


@pytest.mark.parametrize(
    ("stored", "mode"),
    [(True, "always"), (False, "off"), (None, "off"), ("auto", "auto"), ("ALWAYS", "always")],
)
def test_a_notebook_saved_before_the_modes_reads_as_off_or_always(stored, mode):
    """Mongo documents and pre-0015 rows hold a bool; True searched every question."""
    from data.models import Chat

    chat = Chat(chat_id="c", session_id="s", user_id="u", web_search=stored)
    assert chat.web_search == mode


def test_an_unknown_mode_is_not_a_notebook_setting():
    from data.models import Chat

    with pytest.raises(ValueError):
        Chat(chat_id="c", session_id="s", user_id="u", web_search="sometimes")
