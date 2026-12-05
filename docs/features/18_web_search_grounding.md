# Web-search grounding

## What it does

A notebook's **Ground with web search** setting adds web pages to the passages an answer is
written from. The pages are numbered and cited like the notebook's own sources. A web citation
is a link that opens the page in a new tab. A notebook with no sources of its own can answer
from the web alone.

Web search is a **tool the model decides to use**. The setting has three modes:

| Mode | Searches the web |
| --- | --- |
| **Off** | never |
| **Auto** | when the question needs it: the planner says so, or the notebook's sources found nothing |
| **Always** | for every question that is not small talk |

While it searches, the answer shows a pill: **🌐 Searching the web for "…"…**. When the search is
done, the pill changes to **Searched the web · 3 pages**, or to "Web search failed; answered
from your sources". A reloaded answer that cites web pages shows **Searched the web**. Typed and
spoken turns show the same pill.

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
- **The decision** (`QueryPlanner`, `ChatService._wants_web`).
  - The planner's JSON plan, the one call that already classifies the question and writes its
    search queries, also has two required fields:
    - `web`: true for recent events, news, today's prices, anything outside a person's own
      documents, or an explicit "search the web".
    - `web_query`: the query to send the search engine.
    Since this costs no extra model call, it works the same with every chat provider.
  - On **Auto**, the web is searched when `plan.web` is true, or when the notebook's retrieval
    returned nothing (so the web is the only place an answer can come from).
  - A plan that fails to parse falls back to `web: true`, so Auto then behaves like Always
    rather than silently not searching. With `AGENTIC_RAG_ENABLED=false` there is no planner,
    so Auto searches every question too.
  - A **voice turn** skips the planner to keep the first spoken sentence quick. On Auto, it
    searches only when the notebook found nothing.
  - On the complex path, Auto searches every part when `plan.web` is true. Otherwise it
    searches only the parts the notebook found nothing for.
- **The indicator** comes in two `step` events, both sent before `meta`:
  - `{"type":"step","phase":"web","status":"searching","queries":[…]}`
  - `{"type":"step","phase":"web","status":"done","pages":N,"failed":bool}`
  The UI renders them with `static/js/web_status.js`. Voice mode forwards them like the
  other `step` events.
- **In an answer** (`ChatService.answer_stream`).
  - Web hits are shaped like retrieval hits (`kind: "web"`, a `url`, no asset), so the prompt
    numbering, the complex path's global numbering and the citations need no special case.
  - On the simple path, the planner's `web_query` (or the standalone question) is searched
    once. The pages are appended **after** the notebook's own passages: the web adds to them
    and never pushes one out.
  - On the complex path, each part gets its own search, appended to its own passages. A page
    found by two parts is one citation.
  - Small talk searches nothing.
  - A search that fails, or a backend that is down, is logged and the answer goes on from the
    notebook alone.
- **The setting** is `chats.web_search`: `"off"`, `"auto"` or `"always"` (`WebSearchMode`).
  - It is saved by `PATCH /chat/chats/{id}/settings {"web_search": "auto"}`. Any other value
    gets a 422.
  - A bool from an older client still works: `true` is `always`, `false` is `off`. Mongo
    documents written before the modes are read the same way.
  - Postgres migration `0015_web_search_mode` turns the boolean column into text: `true`
    becomes `'always'` and `false` becomes `'off'`, so a notebook that had it on keeps
    searching every question.
  - `GET /chat/chats/{id}` also returns `web_search_available`, which tells the UI whether
    the server has a backend.
- **Citations** carry `kind: "web"` and `url`; the label is the page title and its site. The UI
  only links an `http(s)` URL, with `rel="noopener noreferrer"`.

## Choosing the engine: SearXNG or Tavily

Chat settings has a **Search engine** picker under "Ground with web search": SearXNG
(self-hosted, free) or Tavily (hosted API). Like the guardrails switch, it is one value for every
notebook and every user, stored in `app_settings` under `web_search_provider`.

- `WEB_SEARCH_PROVIDER` switches web search on and names the default engine. Until someone picks
  one, that is the engine in use.
- The picker offers the engines the server has set up: SearXNG when `SEARXNG_URL` is set (it is,
  in compose), Tavily once `TAVILY_API_KEY` is set. An engine that is not set up is listed but
  disabled, with what to configure. A stored choice whose engine was later removed falls back to
  the default.
- `GET /chat/app-settings` returns `web_search_provider` and `web_search_providers`;
  `PUT /chat/app-settings {"web_search_provider": "tavily"}` changes it (422 for an engine the
  server has not set up). The notebook (`GET /chat/chats/{id}`) carries both too.
- The app keeps one client per engine (`ProviderCache.web_search(provider)`), and every answer,
  typed or spoken, reads the choice through `deps.web_search_provider`.

### Adding a Tavily key

1. Get a key at https://app.tavily.com (it starts with `tvly-`).
2. Paste it into **`Docker/env/.env.app`**, on the existing line: `TAVILY_API_KEY=tvly-…`. For a
   run outside Docker, the same line goes in `src/.env`.
3. `make up-app` to recreate the app with it.
4. Chat settings > Search engine > Tavily.

### After upgrading: seed the planner prompt

The planner prompt is now `rag.plan_prompt` v4 (en and ar). Langfuse serves the version under
its label, so push the new one:

    cd src && uv run python ../scripts/langfuse_seed_prompts.py --dry-run   # then without --dry-run

Until you do, Langfuse keeps serving v3. That version never asks for `web`, so every plan fails
validation and falls back to a single pass, and Auto searches every question.

## Privacy

With `tavily`, the question (the planner's standalone version of it) is sent to Tavily. With
`searxng`, it stays on your infrastructure apart from the queries SearXNG itself sends to the
search engines it is configured to use. In both cases, the pages that are read are fetched from
the server, not from the reader's browser.

## Settings

| Setting | Does what |
| --- | --- |
| `WEB_SEARCH_PROVIDER` | `""` (off), `searxng` or `tavily`: the default engine; chat settings can pick the other one when it is set up |
| `SEARXNG_URL` | where SearXNG listens; `http://searxng:8080` in compose |
| `TAVILY_API_KEY` | needed for `tavily`; set, Tavily becomes a choice in chat settings |
| `WEB_SEARCH_MAX_RESULTS` | pages per search |
| `WEB_SEARCH_FETCH_PAGES` | of those, how many are fetched and read in full |
| `WEB_SEARCH_MAX_CHARS` | one page's text in the prompt, at most |
| `WEB_SEARCH_TIMEOUT_S` | for the search, and again for each page |

SearXNG's own configuration is `Docker/services/searxng/settings.yml` (JSON output on, limiter
off, no host port).

## Tests

- `tests/chatting/test_web_search.py`:
  - Off, Auto and Always:
    - the planner's `web_query` is searched
    - Auto leaves the web alone when the notebook answers the question, and searches when
      the notebook finds nothing
    - a voice turn on Auto
    - the complex path on Auto searches only the parts the notebook missed
  - the `step` events (before `meta`, the page count, a failed search)
  - legacy bools on the model
  - both backends against `httpx.MockTransport`
  - page reading and the snippet fallback
  - numbering after the notebook's passages
  - a notebook with no sources
  - small talk
  - a failed search
  - the complex path
- `tests/chatting/test_agentic_rag.py`:
  - the planner keeps `web` / `web_query`
  - a blank query becomes the standalone question
  - small talk never needs the web
  - both fields are required
  - the fallback plan searches
- `tests/api/test_messages.py`:
  - the three modes round trip
  - an old client's bool is accepted
  - an unknown mode is a 422
  - availability
  - an answer that sends the `step` events and cites a web page
- `tests/frontend/web_status.test.mjs`: the pill's wording.
- `tests/frontend/citation_label.test.mjs`: the label, and that only http(s) becomes a link.
- `tests/api/test_app_settings.py`: which engines are on offer, choosing Tavily (stored, and the
  answer asks for it), refusing one that is not set up, and falling back when a stored one is
  removed.

## Diagrams

[Agentic answer path](../../software_engineering/3_sequence_diagrams/chat_agentic_rag.png) ·
[services](../../software_engineering/4_class_diagrams/services.png) ·
[providers](../../software_engineering/4_class_diagrams/providers.png)

## Known limits

- Web pages are not reranked against the notebook's passages; they follow them in the
  engine's order.
- The planner can't see the notebook's contents. On Auto, a question the sources would answer
  but that sounds topical ("the latest figures") may still be searched. The added pages come
  after the notebook's passages, so the answer only gains context.
- A small local planner may miss a question that needs the web. Auto still searches whenever
  the notebook finds nothing. Choose Always for a notebook that should search every time.
- The Sources panel's "Search the web for new sources" box (adding a page as a source) is still
  *soon*.
- A page that needs JavaScript to show its text is used as its snippet.
