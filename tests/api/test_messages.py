"""The transcript, and the streamed answer."""

from data.models import Message
from shared.enums import ChatRole


async def test_history_is_empty_for_a_new_chat(client, seed):
    response = await client.get("/chat/chats/c1/messages")

    assert response.status_code == 200
    assert response.json()["messages"] == []


async def test_history_404s_for_an_unknown_chat(client, seed):
    assert (await client.get("/chat/chats/nope/messages")).status_code == 404


async def test_history_returns_stored_turns_in_order(client, seed, fake_db):
    for role, text in [(ChatRole.USER, "q"), (ChatRole.ASSISTANT, "a")]:
        await fake_db.messages().create_message(Message(message_id=f"m-{text}", chat_id="c1", role=role, content=text))

    body = (await client.get("/chat/chats/c1/messages")).json()

    assert [m["content"] for m in body["messages"]] == ["q", "a"]


async def test_citations_are_re_resolved_against_current_asset_names(client, seed, fake_db):
    """A citation is frozen into the message when the answer is written. If a
    source is renamed afterwards the transcript must follow, or it cites a name
    that no longer exists anywhere."""
    await fake_db.messages().create_message(
        Message(
            message_id="m1",
            chat_id="c1",
            role=ChatRole.ASSISTANT,
            content="a",
            citations=[{"num": 1, "asset_id": "a1", "source": "note1.txt", "chunk_order": 0, "score": 0.9}],
        )
    )
    fake_db.assets().items["a1"].name = "Groceries"

    body = (await client.get("/chat/chats/c1/messages")).json()

    assert body["messages"][0]["citations"][0]["source"] == "Groceries"


async def test_a_citation_for_a_deleted_asset_keeps_its_stored_name(client, seed, fake_db):
    await fake_db.messages().create_message(
        Message(
            message_id="m1",
            chat_id="c1",
            role=ChatRole.ASSISTANT,
            content="a",
            citations=[{"num": 1, "asset_id": "gone", "source": "deleted.txt", "chunk_order": 0, "score": 0.9}],
        )
    )

    body = (await client.get("/chat/chats/c1/messages")).json()

    assert body["messages"][0]["citations"][0]["source"] == "deleted.txt"


async def test_asking_a_question_streams_an_answer(client, seed):
    response = await client.post("/chat/chats/c1/message", json={"text": "hello?"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "data:" in response.text


async def test_the_answer_is_persisted(client, seed, fake_db):
    await client.post("/chat/chats/c1/message", json={"text": "hello?"})

    roles = [m.role for m in fake_db.messages().items]
    assert ChatRole.ASSISTANT in roles


async def test_asking_an_unknown_chat_404s(client, seed):
    response = await client.post("/chat/chats/nope/message", json={"text": "hi"})

    assert response.status_code == 404


async def test_an_empty_question_is_rejected(client, seed):
    assert (await client.post("/chat/chats/c1/message", json={"text": ""})).status_code == 422


# --- pages on replayed citations ----------------------------------------------


def _chunk(order, page, asset_id="a1"):
    from bson.objectid import ObjectId

    from data.models import DataChunk

    return DataChunk(
        project_id=ObjectId(),
        asset_id=asset_id,
        chunk_order=order,
        chunk_content="text",
        chunk_metadata={"page": page},
    )


async def _stored(fake_db, citation):
    await fake_db.messages().create_message(
        Message(
            message_id="m1",
            chat_id="c1",
            role=ChatRole.ASSISTANT,
            content="a",
            citations=[citation],
        )
    )


async def test_an_old_citation_gets_its_page_filled_in(client, seed, fake_db):
    """The whole promise of shipping this without a re-index.

    Answers written before citations carried a page have none stored; the
    chunk they name still knows which page it came from.
    """
    fake_db.chunks().items.append(_chunk(order=0, page=10))
    await _stored(fake_db, {"num": 1, "asset_id": "a1", "source": "note1.txt", "chunk_order": 0, "score": 0.9})

    body = (await client.get("/chat/chats/c1/messages")).json()

    assert body["messages"][0]["citations"][0]["page_number"] == 11


async def test_a_stored_page_is_never_overwritten(client, seed, fake_db):
    """Unlike a rename, a page is not retroactively true.

    Re-processing a document remaps chunk_order onto different pages. Filling
    in a citation that already has one would silently move it to a page the
    answer never read.
    """
    fake_db.chunks().items.append(_chunk(order=0, page=99))
    await _stored(
        fake_db,
        {
            "num": 1,
            "asset_id": "a1",
            "source": "note1.txt",
            "chunk_order": 0,
            "score": 0.9,
            "page_number": 7,
            "page_label": "7",
        },
    )

    body = (await client.get("/chat/chats/c1/messages")).json()

    assert body["messages"][0]["citations"][0]["page_number"] == 7


async def test_a_citation_with_no_matching_chunk_replays_without_a_page(client, seed, fake_db):
    await _stored(fake_db, {"num": 1, "asset_id": "gone", "source": "deleted.txt", "chunk_order": 3, "score": 0.9})

    body = (await client.get("/chat/chats/c1/messages")).json()

    assert body["messages"][0]["citations"][0].get("page_number") is None


async def test_answering_clients_get_a_window_that_holds_a_grounded_prompt(client, seed, fake_providers):
    """Ollama's default window (4096) was filled by an Arabic question's
    sub-answer prompt -- a dozen passages plus the instructions -- and the
    sub-answers came back empty, so the answer said the documents did not cover
    a question they answered. Every answering client is opened with
    CHAT_NUM_CTX instead of the default."""
    from shared.utils import get_settings

    fake_providers.asked_for.clear()

    await client.post("/chat/chats/c1/message", json={"text": "What does the document say?"})

    chat_requests = [r for r in fake_providers.asked_for if r[0] == "chatting"]
    assert chat_requests, "the route never asked for a chat client"
    assert all(num_ctx == get_settings().CHAT_NUM_CTX for _, _, num_ctx, _ in chat_requests)


# --- web search ------------------------------------------------------------------------


class _WebBackend:
    name = "fake"

    def __init__(self):
        self.queries = []

    async def search(self, query, max_results, lang=None):
        from application.providers.websearch import WebResult

        self.queries.append(query)
        return [WebResult(title="A page", url="https://a.example/", content="what the web says")]


def _sse(text):
    import json

    return [json.loads(line[5:]) for line in text.splitlines() if line.startswith("data:")]


async def test_the_web_toggle_is_off_and_unavailable_by_default(client, seed):
    body = (await client.get("/chat/chats/c1")).json()
    assert body["web_search"] == "off"
    assert body["web_search_available"] is False


async def test_the_web_toggle_round_trips(client, seed, monkeypatch):
    from shared.utils import get_settings

    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "searxng")
    get_settings.cache_clear()

    for mode in ("auto", "always", "off"):
        response = await client.patch("/chat/chats/c1/settings", json={"web_search": mode})
        assert response.status_code == 200 and response.json()["web_search"] == mode
        body = (await client.get("/chat/chats/c1")).json()
        assert body["web_search"] == mode and body["web_search_available"] is True


async def test_an_old_client_sending_a_bool_still_switches_the_web(client, seed):
    """Before the modes the setting was on/off; on searched every question."""
    on = await client.patch("/chat/chats/c1/settings", json={"web_search": True})
    assert on.status_code == 200 and on.json()["web_search"] == "always"
    off = await client.patch("/chat/chats/c1/settings", json={"web_search": False})
    assert off.status_code == 200 and off.json()["web_search"] == "off"


async def test_an_unknown_web_mode_is_refused(client, seed):
    response = await client.patch("/chat/chats/c1/settings", json={"web_search": "sometimes"})
    assert response.status_code == 422


async def test_a_notebook_with_the_web_on_cites_web_pages(client, seed, fake_providers):
    backend = _WebBackend()
    fake_providers._web_search = backend
    await client.patch("/chat/chats/c1/settings", json={"web_search": "always"})

    response = await client.post("/chat/chats/c1/message", json={"text": "what is new in halden?"})

    assert response.status_code == 200
    assert backend.queries, "the web was not searched"
    events = _sse(response.text)
    # The UI is told the web is being searched, and what came of it.
    steps = [e for e in events if e["type"] == "step" and e.get("phase") == "web"]
    assert [e["status"] for e in steps] == ["searching", "done"] and steps[-1]["pages"] == 1
    meta = next(e for e in events if e["type"] == "meta")
    web = [c for c in meta["citations"] if c.get("kind") == "web"]
    assert web and web[0]["url"] == "https://a.example/"


async def test_with_the_web_off_it_is_not_searched(client, seed, fake_providers):
    backend = _WebBackend()
    fake_providers._web_search = backend

    await client.post("/chat/chats/c1/message", json={"text": "what is new in halden?"})

    assert backend.queries == []


async def test_a_question_can_ignore_history_and_name_its_sources(client, seed, fake_db, monkeypatch):
    """What the evaluation asks with: hundreds of questions share a notebook,
    and none may be answered in the light of the one before it."""
    from application.services.rag.ChatService import ChatService

    asked = []

    async def answer_stream(self, **kwargs):
        asked.append(kwargs)
        yield {"type": "meta", "grounded": False, "citations": []}
        yield {"type": "delta", "text": "ok"}

    monkeypatch.setattr(ChatService, "answer_stream", answer_stream)
    await fake_db.messages().create_message(
        Message(message_id="m0", chat_id="c1", role=ChatRole.USER, content="an earlier question")
    )

    await client.post("/chat/chats/c1/message", json={"text": "one"})
    await client.post("/chat/chats/c1/message", json={"text": "two", "use_history": False, "asset_ids": ["a1"]})

    assert asked[0]["history"] and asked[0]["asset_ids"] is None
    assert asked[1]["history"] == [] and asked[1]["asset_ids"] == ["a1"]
