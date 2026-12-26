"""Pictures on the answering path: wire formats, retrieval, and the vision gate."""

import base64
from types import SimpleNamespace

import pymupdf
import pytest

import application.services.rag.images as rag_images
from application.providers.chatting.LLMChattingInterface import (
    LLMChattingInterface as I,
)
from application.services.rag.ChatService import ChatService
from application.services.rag.images import PagePicture
from shared.enums import AssetType
from tests.chatting.test_agentic_rag import FakeNLP, PlannerClient, collect, hit, plan
from tests.support.llm import FakeStreamingChatClient

PIC = (b"\x89PNG\r\n\x1a\nfake", "image/png")
B64 = base64.b64encode(PIC[0]).decode()


# --- neutral message and wire formats ----------------------------------------------


def test_construct_message_keeps_content_a_string_and_carries_pictures_beside_it():
    message = I.construct_message("user", "look", [PIC])

    assert message["content"] == "look"
    assert message["images"] == [{"mime": "image/png", "data": B64}]


def test_a_message_without_pictures_has_no_images_key():
    assert "images" not in I.construct_message("user", "plain")


def test_alternate_merges_pictures_of_two_consecutive_user_turns():
    merged = I._alternate([I.construct_message("user", "one", [PIC]), I.construct_message("user", "two", [PIC])])

    assert len(merged) == 1
    assert merged[0]["content"] == "one\n\ntwo"
    assert len(merged[0]["images"]) == 2


def test_ollama_shape_is_a_list_of_base64_strings():
    (out,) = I._ollama_messages([I.construct_message("user", "q", [PIC])])

    assert out["images"] == [B64] and out["content"] == "q"


def test_openai_shape_is_content_parts_with_a_data_url():
    (out,) = I._openai_messages([I.construct_message("user", "q", [PIC])])

    assert out["content"][0] == {"type": "text", "text": "q"}
    assert out["content"][1]["image_url"]["url"] == f"data:image/png;base64,{B64}"


def test_anthropic_shape_puts_the_image_block_before_the_text():
    (out,) = I._anthropic_messages([I.construct_message("user", "q", [PIC])])

    assert out["content"][0]["type"] == "image"
    assert out["content"][0]["source"] == {"type": "base64", "media_type": "image/png", "data": B64}
    assert out["content"][1] == {"type": "text", "text": "q"}


def test_plain_messages_pass_through_every_shape_unchanged():
    messages = [I.construct_message("system", "s"), I.construct_message("user", "q")]

    assert I._ollama_messages(messages) == messages
    assert I._openai_messages(messages) == messages
    assert I._anthropic_messages(messages) == messages


def test_trace_input_never_carries_the_base64():
    traced = I._for_trace([I.construct_message("user", "q", [PIC])])

    assert B64 not in str(traced)
    assert "image/png" in traced[0]["images"][0]


async def test_generate_text_hands_the_picture_to_the_provider():
    client = FakeStreamingChatClient()

    await client.generate_text("describe", images=[PIC])

    assert client.calls[-1]["messages"][-1]["images"][0]["data"] == B64


# --- retrieval and answering ----------------------------------------------------------


def image_hit(hit_id, score=0.6, caption="A bar chart of revenue"):
    found = hit(hit_id, score=score, text=caption)
    found["metadata"]["kind"] = "image"
    return found


class FakeImageIndex:
    def __init__(self, by_text=None, by_image=None, fail=False):
        self.by_text = by_text or {}
        self.by_image = by_image or []
        self.fail = fail
        self.calls = []

    async def search(self, chat_id, *, text=None, image=None, limit=None, asset_ids=None):
        self.calls.append({"text": text, "image": image})
        if self.fail:
            raise RuntimeError("embedder down")
        return list(self.by_image) if image is not None else list(self.by_text.get(text, []))


def service(nlp, images, vision=False, answer="final answer"):
    generator = FakeStreamingChatClient(reply=answer)
    planner = PlannerClient(plan("simple", "revenue chart", "revenue chart"))
    return (
        ChatService(
            generation_client=generator,
            nlp_controller=nlp,
            planner_client=planner,
            image_index=images,
            vision=vision,
        ),
        generator,
    )


async def test_without_a_reranker_pictures_follow_the_passages():
    nlp = FakeNLP({"revenue chart": [hit("1", 0.9), hit("2", 0.8)]})
    images = FakeImageIndex(by_text={"revenue chart": [image_hit("7")]})
    chat, _ = service(nlp, images)

    events = await collect(chat, question="revenue chart", top_k=1)
    citations = next(e for e in events if e["type"] == "meta")["citations"]

    assert [c["chunk_order"] for c in citations] == [1, 7]
    assert citations[1]["kind"] == "image" and citations[0]["kind"] == "text"


async def test_image_hits_are_labelled_as_images_in_the_prompt():
    nlp = FakeNLP({"revenue chart": []})
    images = FakeImageIndex(by_text={"revenue chart": [image_hit("7")]})
    chat, generator = service(nlp, images)

    await collect(chat, question="revenue chart")

    prompt = generator.calls[-1]["messages"][-1]["content"]
    assert "[Image] A bar chart of revenue" in prompt


async def test_a_vision_model_gets_the_cited_pictures_and_which_document_each_is():
    nlp = FakeNLP({"revenue chart": [hit("1", 0.9)]})
    images = FakeImageIndex(by_text={"revenue chart": [image_hit("7")]})
    chat, generator = service(nlp, images, vision=True)

    async def lookup(hits):
        return {("a1", 7): PIC}

    await collect(chat, question="revenue chart", image_lookup=lookup)

    last = generator.calls[-1]["messages"][-1]
    assert len(last["images"]) == 1
    assert "The images attached to this message are, in order: [2]." in last["content"]


async def test_a_model_without_vision_gets_no_pictures():
    nlp = FakeNLP({"revenue chart": []})
    images = FakeImageIndex(by_text={"revenue chart": [image_hit("7")]})
    chat, generator = service(nlp, images, vision=False)

    async def lookup(hits):
        raise AssertionError("pictures must not be loaded for a model without vision")

    await collect(chat, question="revenue chart", image_lookup=lookup)

    assert "images" not in generator.calls[-1]["messages"][-1]


async def test_an_attached_picture_is_searched_and_its_caption_joins_the_query():
    nlp = FakeNLP({"revenue chart": []})
    images = FakeImageIndex(by_image=[image_hit("9", caption="the same chart")])
    chat, generator = service(nlp, images, vision=True)

    events = await collect(chat, question="where is this?", image=PIC, image_caption="A bar chart", image_lookup=None)

    assert any(call["image"] == PIC[0] for call in images.calls)
    # The planner saw the caption, so a question with only "where is this?"
    # still searches for what the picture shows.
    assert "A bar chart" in chat.planner_client.prompts[0]
    # The user's own picture reaches the vision model, last.
    last = generator.calls[-1]["messages"][-1]
    assert last["images"][-1]["data"] == B64
    assert next(e for e in events if e["type"] == "meta")["citations"][0]["kind"] == "image"


async def test_an_image_search_failure_costs_the_pictures_not_the_answer():
    nlp = FakeNLP({"revenue chart": [hit("1")]})
    chat, _ = service(nlp, FakeImageIndex(fail=True))

    events = await collect(chat, question="revenue chart")

    assert events[-1]["type"] == "done"
    assert [c["chunk_order"] for c in next(e for e in events if e["type"] == "meta")["citations"]] == [1]


async def test_with_the_image_index_off_nothing_changes():
    nlp = FakeNLP({"revenue chart": [hit("1")]})
    chat, generator = service(nlp, None)

    await collect(chat, question="revenue chart")

    assert "images" not in generator.calls[-1]["messages"][-1]


# --- whole PDF pages ---------------------------------------------------------------


def page_of(picture=PIC, label="14", keys=(("a1", 1),)):
    return PagePicture(picture, label, list(keys))


async def test_a_vision_model_sees_the_pages_its_passages_came_from():
    nlp = FakeNLP({"revenue chart": [hit("1", 0.9), hit("2", 0.8)]})
    chat, generator = service(nlp, FakeImageIndex(), vision=True)

    async def pages(hits):
        return [page_of(keys=[("a1", 1), ("a1", 2)])]

    await collect(chat, question="revenue chart", page_image_lookup=pages)

    last = generator.calls[-1]["messages"][-1]
    assert len(last["images"]) == 1
    assert "page 14, where [1], [2] came from" in last["content"]


async def test_a_figure_on_a_page_that_is_shown_is_not_sent_twice():
    nlp = FakeNLP({"revenue chart": [hit("1", 0.9)]})
    images = FakeImageIndex(by_text={"revenue chart": [image_hit("7"), image_hit("8")]})
    chat, generator = service(nlp, images, vision=True)

    async def pages(hits):
        return [page_of(keys=[("a1", 1), ("a1", 7)])]

    async def lookup(hits):
        return {("a1", 7): PIC, ("a1", 8): PIC}

    await collect(chat, question="revenue chart", image_lookup=lookup, page_image_lookup=pages)

    last = generator.calls[-1]["messages"][-1]
    assert len(last["images"]) == 2
    assert "in order: [3]; page 14, where [1], [2] came from." in last["content"]


async def test_pages_that_cannot_be_loaded_cost_the_pages_not_the_answer():
    nlp = FakeNLP({"revenue chart": [hit("1", 0.9)]})
    chat, generator = service(nlp, None, vision=True)

    async def pages(hits):
        raise RuntimeError("database down")

    events = await collect(chat, question="revenue chart", page_image_lookup=pages)

    assert events[-1]["type"] == "done"
    assert "images" not in generator.calls[-1]["messages"][-1]


async def test_a_model_without_vision_is_never_shown_pages():
    nlp = FakeNLP({"revenue chart": [hit("1", 0.9)]})
    chat, _ = service(nlp, None, vision=False)

    async def pages(hits):
        raise AssertionError("pages must not be drawn for a model without vision")

    events = await collect(chat, question="revenue chart", page_image_lookup=pages)

    assert events[-1]["type"] == "done"


def _pdf(pages=3) -> bytes:
    with pymupdf.open() as doc:
        for number in range(pages):
            doc.new_page(width=300, height=600).insert_text((40, 40), f"page {number + 1}")
        return doc.tobytes()


@pytest.fixture
def stored(monkeypatch):
    """Sources and chunks as load_hit_pages reads them."""

    def asset(asset_id, kind, data):
        return SimpleNamespace(asset_id=asset_id, asset_type=kind, file_bytes=data, content_hash=f"pages-{asset_id}")

    assets = {
        "pdf": asset("pdf", AssetType.PDF, _pdf()),
        "note": asset("note", AssetType.TEXT, b"hello"),
        "broken": asset("broken", AssetType.PDF, b"not a pdf"),
    }
    chunks = {
        ("pdf", 0): {"page": 2},
        ("pdf", 1): {"page": 0},
        ("pdf", 2): {"page": 2},
        ("pdf", 3): {"page": 1},
        ("note", 0): {},
        ("note", 1): {"page": 0},
        ("broken", 0): {"page": 0},
    }

    async def chunks_for_keys(db, keys, what=""):
        return {key: SimpleNamespace(chunk_metadata=chunks[key]) for key in keys}

    class Assets:
        def __init__(self, db): ...

        async def get_asset(self, asset_id):
            return assets[asset_id]

    monkeypatch.setattr(rag_images, "chunks_for_keys", chunks_for_keys)
    monkeypatch.setattr(rag_images, "AssetModel", Assets)


def _hits(*keys):
    return [{"metadata": {"asset_id": asset_id, "chunk_order": order}} for asset_id, order in keys]


async def test_each_page_is_drawn_once_in_the_order_of_the_passages(stored):
    pages = await rag_images.load_hit_pages(None, _hits(("pdf", 0), ("pdf", 1), ("pdf", 2)), limit=5)

    assert [page.label for page in pages] == ["3", "1"]
    assert pages[0].keys == [("pdf", 0), ("pdf", 2)]
    # The whole page, scaled to the size every picture is sent at.
    data, _ = pages[0].picture
    pixmap = pymupdf.Pixmap(data)
    assert (pixmap.width, pixmap.height) == (512, 1024)


async def test_the_page_limit_holds_and_zero_means_none(stored):
    hits = _hits(("pdf", 0), ("pdf", 1), ("pdf", 3))

    assert [page.label for page in await rag_images.load_hit_pages(None, hits, limit=2)] == ["3", "1"]
    assert await rag_images.load_hit_pages(None, hits, limit=0) == []


async def test_sources_without_a_readable_page_are_passed_over(stored):
    hits = _hits(("note", 0), ("note", 1), ("broken", 0), ("pdf", 1)) + [{"metadata": {"kind": "web"}}]

    assert [page.label for page in await rag_images.load_hit_pages(None, hits, limit=1)] == ["1"]


async def test_the_model_is_told_which_page_a_passage_is_from():
    nlp = FakeNLP({"revenue chart": [hit("1", 0.9), hit("2", 0.8)]})
    chat, generator = service(nlp, None)

    async def page_lookup(hits):
        return {("a1", 1): {"page_number": 14, "page_label": "14"}}

    events = await collect(chat, question="revenue chart", page_lookup=page_lookup)

    prompt = generator.calls[-1]["messages"][-1]["content"]
    assert prompt.count(", page 14\n") == 1
    assert next(e for e in events if e["type"] == "meta")["citations"][0]["page_number"] == 14


@pytest.mark.parametrize("silent", [False, True])
async def test_a_provider_that_rejects_pictures_still_answers_from_the_text(silent):
    # Silent: Ollama, out of graphics memory, ends the stream with no error.
    nlp = FakeNLP({"revenue chart": [hit("1", 0.9)]})
    chat, generator = service(nlp, None, vision=True)
    stream, asked = generator.stream_text, []

    async def no_pictures(**kwargs):
        asked.append(("images" in kwargs, "images attached to this message" in kwargs["prompt"]))
        if "images" in kwargs:
            if silent:
                return
            raise RuntimeError("content safety screening is temporarily unavailable")
        async for piece in stream(**kwargs):
            yield piece

    generator.stream_text = no_pictures

    async def pages(hits):
        return [page_of()]

    events = await collect(chat, question="revenue chart", page_image_lookup=pages)

    # The second time the prompt no longer says that pictures are attached.
    assert asked == [(True, True), (False, False)]
    assert "".join(e["text"] for e in events if e["type"] == "delta").strip() == "final answer"


@pytest.mark.parametrize("silent", [False, True])
async def test_a_part_whose_pictures_are_rejected_is_asked_again_without_mentioning_them(silent):
    class NoPictures(PlannerClient):
        async def generate_text(self, *args, images=None, **kwargs):
            if images and silent:
                return ""
            if images:
                raise RuntimeError("content safety screening is temporarily unavailable")
            return await super().generate_text(*args, **kwargs)

    nlp = FakeNLP({"revenue": [hit("1", 0.9)], "costs": [hit("2", 0.9)]})
    planner = NoPictures(plan("complex", "revenue and costs", "revenue", "costs"))
    chat = ChatService(
        generation_client=FakeStreamingChatClient(reply="final answer"),
        nlp_controller=nlp,
        planner_client=planner,
        vision=True,
    )

    async def pages(hits):
        return [page_of(keys=[("a1", 1), ("a1", 2)])]

    await collect(chat, question="revenue and costs", page_image_lookup=pages)

    parts = [prompt for prompt in planner.prompts if "Part: " in prompt]
    assert len(parts) == 2
    assert not any("images attached to this message" in prompt for prompt in parts)


async def test_without_pictures_the_prompt_never_mentions_them():
    nlp = FakeNLP({"revenue chart": [hit("1", 0.9)]})
    chat, generator = service(nlp, None, vision=True)

    await collect(chat, question="revenue chart")

    assert "images attached" not in generator.calls[-1]["messages"][-1]["content"]
