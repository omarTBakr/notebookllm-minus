# Web-search grounding

## What it does

A notebook's **Ground with web search** setting adds web pages to the passages an answer is
written from. The pages are numbered and cited like the notebook's own sources. A web citation
is a link that opens the page in a new tab. A notebook with no sources of its own can answer
from the web alone.

## How it works

- **Backends** (`src/application/providers/websearch/`). `WEB_SEARCH_PROVIDER` chooses one;
  `WebSearchFactory` builds it, and `ProviderCache.web_search()` keeps one per process.
  - `searxng`: a self-hosted metasearch engine, the `searxng` compose service, queried over its
    JSON API. Free and keyless.
  - `tavily`: Tavily's hosted search API. Needs `TAVILY_API_KEY`.
  - Empty: web search is off. The toggle is shown disabled, with a tooltip saying why.
- **Pages** (`src/application/services/rag/web.py`, `WebSearchService`).
  - The best `WEB_SEARCH_FETCH_PAGES` results are fetched and read as articles, through the same
    SSRF-safe fetcher a link source uses (`UrlSourceService`: public addresses only, redirects
    checked hop by hop, size capped, trafilatura extraction).
  - A page that cannot be fetched keeps the search engine's snippet, and the other results are
    used as snippets.
  - Each page is cut to `WEB_SEARCH_MAX_CHARS` characters.
- **In an answer** (`ChatService.answer_stream`).
  - Web hits are shaped like retrieval hits (`kind: "web"`, a `url`, no asset), so the prompt
    numbering, the complex path's global numbering and the citations need no special case.
  - On the simple path, the planner's standalone question is searched once, and the pages are
    appended **after** the notebook's own passages: the web adds to them and never pushes one
    out.
  - On the complex path, each part gets its own search, appended to its own passages. A page
    found by two parts is one citation.
  - Small talk searches nothing.
  - A search that fails, or a backend that is down, is logged and the answer goes on from the
    notebook alone.
- **The setting** is `chats.web_search`, saved by `PATCH /chat/chats/{id}/settings`.
  `GET /chat/chats/{id}` also returns `web_search_available`, which tells the UI whether the
  server has a backend.
- **Citations** carry `kind: "web"` and `url`; the label is the page title and its site. The UI
  only links an `http(s)` URL, with `rel="noopener noreferrer"`.

## Privacy

With `tavily`, the question (the planner's standalone version of it) is sent to Tavily. With
`searxng`, it stays on your infrastructure apart from the queries SearXNG itself sends to the
search engines it is configured to use. In both cases, the pages that are read are fetched from
the server, not from the reader's browser.

## Settings

| Setting | Does what |
| --- | --- |
| `WEB_SEARCH_PROVIDER` | `""` (off), `searxng` or `tavily` |
| `SEARXNG_URL` | where SearXNG listens; `http://searxng:8080` in compose |
| `TAVILY_API_KEY` | needed for `tavily` |
| `WEB_SEARCH_MAX_RESULTS` | pages per search |
| `WEB_SEARCH_FETCH_PAGES` | of those, how many are fetched and read in full |
| `WEB_SEARCH_MAX_CHARS` | one page's text in the prompt, at most |
| `WEB_SEARCH_TIMEOUT_S` | for the search, and again for each page |

SearXNG's own configuration is `Docker/services/searxng/settings.yml` (JSON output on, limiter
off, no host port).

## Tests

- `tests/chatting/test_web_search.py`:
  - both backends against `httpx.MockTransport`
  - page reading and the snippet fallback
  - numbering after the notebook's passages
  - a notebook with no sources
  - small talk
  - a failed search
  - the complex path
- `tests/api/test_messages.py`: the toggle round trip, availability, and an answer that cites a
  web page.
- `tests/frontend/citation_label.test.mjs`: the label, and that only http(s) becomes a link.

## Diagrams

[Agentic answer path](../../software_engineering/3_sequence_diagrams/chat_agentic_rag.png) ·
[services](../../software_engineering/4_class_diagrams/services.png) ·
[providers](../../software_engineering/4_class_diagrams/providers.png)

## Known limits

- Web pages are not reranked against the notebook's passages; they follow them in the
  engine's order.
- The Sources panel's "Search the web for new sources" box (adding a page as a source) is still
  *soon*.
- A page that needs JavaScript to show its text is used as its snippet.
