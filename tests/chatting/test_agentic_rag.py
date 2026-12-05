"""The agentic answer path: plan, then chitchat / simple / complex."""

import json
import re

import pytest

from application.services.rag.ChatService import ChatService
from application.services.rag.QueryPlanner import (
    QueryPlanSchema,
    format_history,
    is_small_talk,
    normalise,
    plan_query,
    search_queries,
)
from tests.support.llm import FakeChatClient, FakeStreamingChatClient


def hit(hit_id, score=0.5, text=None, source="doc.pdf"):
    return {
        "id": hit_id,
        "score": score,
        "text": text or f"passage {hit_id}",
        "metadata": {"asset_id": "a1", "chunk_order": int(hit_id) if hit_id.isdigit() else 0, "source": source},
    }


class FakeNLP:
    def __init__(self, by_query, points=5):
        self.by_query = by_query
        self.points = points
        self.searched = []

    async def get_index_info(self, chat_id):
        return {"exists": True, "info": {"points_count": self.points}}

    async def search(self, chat_id, query, limit, asset_ids=None):
        self.searched.append(query)
        return self.by_query.get(query, [])[:limit]


class PlannerClient(FakeChatClient):
    """Answers the planner with *plan* and each sub-answer by echoing its part."""

    def __init__(self, plan, fail_parts=()):
        super().__init__()
        self.plan = plan
        self.fail_parts = set(fail_parts)
        self.prompts = []

    async def _generate_text(self, messages, max_tokens, temperature):
        prompt = messages[-1]["content"]
        self.prompts.append(prompt)
        part = re.search(r"Part: (.*)\n", prompt)
        if part:
            if part.group(1) in self.fail_parts:
                raise RuntimeError("model down")
            numbers = re.findall(r"## Document (\d+)", prompt)
            return f"finding for {part.group(1)} " + "".join(f"[{n}]" for n in numbers)
        return json.dumps(self.plan)


def plan(intent, standalone, *queries, web=False, web_query=""):
    return {
        "intent": intent,
        "standalone_query": standalone,
        "sub_queries": list(queries),
        "web": web,
        "web_query": web_query,
    }


def schema(intent, standalone, sub_queries, web=False, web_query=""):
    return QueryPlanSchema(
        intent=intent, standalone_query=standalone, sub_queries=sub_queries, web=web, web_query=web_query
    )


async def collect(service, question="the question", **kwargs):
    events = []
    async for event in service.answer_stream(chat_id="c", question=question, lang="en", **kwargs):
        events.append(event)
    return events


def make(nlp, planner, answer="final answer"):
    generator = FakeStreamingChatClient(reply=answer)
    return ChatService(generation_client=generator, nlp_controller=nlp, planner_client=planner), generator


# --- planner unit -----------------------------------------------------------------


def test_normalise_drops_duplicates_and_caps():
    raw = schema("complex", "  q  ", ["a", " A ", "b", "c", "d"])
    result = normalise(raw, "q", max_sub_queries=3)
    assert result.sub_queries == ["a", "b", "c"]
    assert result.standalone_query == "q"
    assert result.is_complex


def test_simple_with_several_distinct_parts_is_complex():
    """v2 asks for exactly one query when simple; two distinct ones are parts."""
    raw = schema("simple", "q", ["tower height", "library size"])
    assert normalise(raw, "q", 3).is_complex


@pytest.mark.parametrize(
    "message",
    [
        "Hi there, thanks for the help!",
        "thanks",
        "Thank you so much",
        "ok, got it",
        "Good morning",
        "شكرًا جزيلًا!",
        "السلام عليكم",
        "تمام",
    ],
)
def test_small_talk_skips_the_model(message):
    assert is_small_talk(message)


@pytest.mark.parametrize(
    "message",
    [
        "Thanks! When was the lighthouse built?",
        "hello, what is in chapter 2",
        "Summarise the report",
        "شكرًا، متى بُنيت المنارة؟",
        "",
        "thanks " * 20,
    ],
)
def test_real_questions_are_not_small_talk(message):
    assert not is_small_talk(message)


async def test_planner_answers_small_talk_without_a_model_call():
    client = PlannerClient(plan("complex", "x", "a", "b"))
    result = await plan_query(client, "Thank you so much!", "en")
    assert result.intent == "chitchat"
    assert client.prompts == []


def test_search_queries_add_the_question_only_when_the_planner_translated_it():
    arabic = "ما هو المرصد الفلكي وما فائدته؟"
    # Translated: the user's own words are searched too, after the plan's.
    assert search_queries(["What is an observatory?"], arabic) == ["What is an observatory?", arabic]
    # Same language: the plan's queries alone, as before.
    assert search_queries(["مرصد فلكي"], arabic) == ["مرصد فلكي"]
    assert search_queries(["tower height"], "How tall is the tower?") == ["tower height"]
    # One query left in the user's language is enough.
    assert search_queries(["observatory", "مرصد فلكي"], arabic) == ["observatory", "مرصد فلكي"]


def test_complex_with_one_part_left_is_simple():
    raw = schema("complex", "q", ["a", "a"])
    assert normalise(raw, "q", 3).intent == "simple"


def test_chitchat_keeps_no_queries():
    raw = schema("chitchat", "hello", ["hello"])
    result = normalise(raw, "hello", 3)
    assert result.intent == "chitchat" and result.sub_queries == []


def test_the_web_decision_is_kept_and_a_blank_query_is_the_standalone_question():
    result = normalise(
        schema("simple", "Latest tram app?", ["tram app"], web=True, web_query="  tram   app 2026 "), "q", 3
    )
    assert result.web and result.web_query == "tram app 2026"

    blank = normalise(schema("simple", "Latest tram app?", ["tram app"], web=True, web_query="  "), "q", 3)
    assert blank.web_query == "Latest tram app?"


def test_chitchat_never_needs_the_web():
    result = normalise(schema("chitchat", "hello", ["hello"], web=True, web_query="hello"), "hello", 3)
    assert result.web is False


def test_the_plan_must_say_whether_it_needs_the_web():
    """Required, like every field: a schema echo must not parse as a clean "no"."""
    with pytest.raises(ValueError):
        QueryPlanSchema(intent="simple", standalone_query="q", sub_queries=["q"])


def test_history_is_trimmed_to_recent_turns():
    history = [{"role": "user", "content": f"q{i}"} for i in range(10)] + [{"role": "system", "content": "x"}]
    text = format_history(history)
    assert text.splitlines() == ["User: q6", "User: q7", "User: q8", "User: q9"]
    assert format_history([]) == "(none)"


async def test_planner_falls_back_on_unparseable_output():
    result = await plan_query(FakeChatClient(reply="not json at all"), "raw question", "en")
    assert result.fallback and result.intent == "simple"
    assert result.sub_queries == ["raw question"]
    # With no plan to say otherwise, "auto" web search searches, as the
    # setting did before it had modes.
    assert result.web and result.web_query == "raw question"


async def test_planner_sees_history_and_returns_the_plan():
    client = PlannerClient(plan("simple", "What is the capital of France?", "capital of France"))
    result = await plan_query(
        client, "and its capital?", "en", history=[{"role": "user", "content": "Tell me about France"}]
    )
    assert result.standalone_query == "What is the capital of France?"
    assert "User: Tell me about France" in client.prompts[0]
    assert "and its capital?" in client.prompts[0]


def test_global_numbering_dedupes_across_parts():
    union, numbers = ChatService.number_globally([[hit("1"), hit("2")], [hit("2"), hit("3")], []])
    assert [h["id"] for h in union] == ["1", "2", "3"]
    assert numbers == [[1, 2], [2, 3], []]


# --- answer_stream ----------------------------------------------------------------


async def test_chitchat_skips_retrieval():
    nlp = FakeNLP({})
    service, generator = make(nlp, PlannerClient(plan("chitchat", "hi there", "hi there")))

    events = await collect(service, question="hi there")

    assert nlp.searched == []
    meta = next(e for e in events if e["type"] == "meta")
    assert meta["grounded"] is False
    assert not any(e["type"] == "step" for e in events)
    # The plain chat prompt, not the rag one.
    assert "Document" not in generator.calls[-1]["messages"][-1]["content"]


async def test_simple_retrieves_on_the_planned_queries():
    nlp = FakeNLP({"rephrased query": [hit("1"), hit("2")]})
    service, generator = make(nlp, PlannerClient(plan("simple", "standalone q", "rephrased query")))

    events = await collect(service, question="original q")

    assert nlp.searched == ["rephrased query"]
    meta = next(e for e in events if e["type"] == "meta")
    assert meta["grounded"] and [c["num"] for c in meta["citations"]] == [1, 2]
    assert not any(e["type"] == "step" for e in events)
    # The user's own wording goes to the answer model.
    assert "original q" in generator.calls[-1]["messages"][-1]["content"]
    assert events[-1] == {"type": "done"}


async def test_complex_answers_each_part_then_synthesises():
    nlp = FakeNLP({"part a": [hit("1"), hit("2")], "part b": [hit("2"), hit("3")]})
    planner = PlannerClient(plan("complex", "a and b?", "part a", "part b"))
    service, generator = make(nlp, planner, answer="combined [1] [3]")

    events = await collect(service, question="a and b?")
    kinds = [e["type"] for e in events]

    # plan step, then meta with every passage numbered once, then part steps,
    # then synthesis, then the streamed answer.
    assert kinds[0] == "step" and events[0]["phase"] == "plan"
    meta = events[kinds.index("meta")]
    assert [c["num"] for c in meta["citations"]] == [1, 2, 3]
    done_parts = sorted(e["index"] for e in events if e.get("phase") == "part" and e["status"] == "done")
    assert done_parts == [0, 1]
    assert kinds.index("meta") < kinds.index("delta")

    # Each sub-answer saw only its own passages, under their global numbers.
    sub_prompts = [p for p in planner.prompts if "Part:" in p]
    part_b = next(p for p in sub_prompts if "Part: part b" in p)
    assert "## Document 2" in part_b and "## Document 3" in part_b and "## Document 1" not in part_b

    # The synthesis prompt carries both findings and the original question,
    # never the raw passages.
    synthesis = generator.calls[-1]["messages"][-1]["content"]
    assert "finding for part a [1][2]" in synthesis
    assert "finding for part b [2][3]" in synthesis
    assert "a and b?" in synthesis
    assert "passage 1" not in synthesis

    answer = "".join(e["text"] for e in events if e["type"] == "delta")
    assert answer.strip() == "combined [1] [3]"


async def test_a_translated_part_still_finds_passages_in_the_users_language():
    # Seen live: an Arabic question planned into English parts, and an English
    # embedder that ranks the Arabic article last for them. Only the question
    # itself finds it.
    question = "ما هو المرصد الفلكي وما فائدته؟"
    nlp = FakeNLP({question: [hit("7", 0.78, text="المرصد الفلكي مكان لرصد الأجرام السماوية")]})
    planner = PlannerClient(plan("complex", "observatory and use?", "What is an observatory?", "What is it for?"))
    service, _ = make(nlp, planner)

    events = await collect(service, question=question)

    assert sorted(nlp.searched) == sorted(["What is an observatory?", question, "What is it for?", question])
    meta = next(e for e in events if e["type"] == "meta")
    assert [c["chunk_order"] for c in meta["citations"]] == [7]
    sub_prompts = [p for p in planner.prompts if "Part:" in p]
    assert len(sub_prompts) == 2 and all("المرصد الفلكي مكان" in p for p in sub_prompts)


async def test_a_failed_or_empty_part_is_reported_not_fatal():
    nlp = FakeNLP({"part a": [hit("1")], "part b": [hit("2")], "part c": []})
    planner = PlannerClient(plan("complex", "q", "part a", "part b", "part c"), fail_parts={"part b"})
    service, generator = make(nlp, planner)

    events = await collect(service)

    synthesis = generator.calls[-1]["messages"][-1]["content"]
    assert "finding for part a" in synthesis
    assert synthesis.count("The documents do not cover this part.") == 2
    assert events[-1] == {"type": "done"}


async def test_complex_with_nothing_found_answers_ungrounded():
    nlp = FakeNLP({})
    service, generator = make(nlp, PlannerClient(plan("complex", "q", "x", "y")))

    events = await collect(service)

    meta = next(e for e in events if e["type"] == "meta")
    assert meta["grounded"] is False
    assert not any(e.get("phase") == "synthesis" for e in events)
    assert events[-1] == {"type": "done"}


async def test_agentic_off_makes_no_planning_call(monkeypatch):
    monkeypatch.setenv("AGENTIC_RAG_ENABLED", "false")
    nlp = FakeNLP({"raw q": [hit("1")]})
    planner = PlannerClient(plan("complex", "x", "a", "b"))
    service, _ = make(nlp, planner)

    await collect(service, question="raw q")

    assert planner.prompts == []
    assert nlp.searched == ["raw q"]


async def test_ungrounded_chat_is_never_planned():
    nlp = FakeNLP({}, points=0)
    planner = PlannerClient(plan("complex", "x", "a", "b"))
    service, _ = make(nlp, planner)

    await collect(service)

    assert planner.prompts == []


# --- spoken (voice) turns ----------------------------------------------------------


async def test_a_spoken_turn_skips_the_planner_and_asks_for_spoken_prose(settings, monkeypatch):
    """A voice turn waits on its first sentence: no planning call, no complex path."""
    monkeypatch.setattr(settings, "AGENTIC_RAG_ENABLED", True)
    nlp = FakeNLP({"compare a and b": [hit("1")]})
    planner = PlannerClient(plan("complex", "compare a and b", "a", "b"))
    service, generator = make(nlp, planner)

    events = await collect(service, question="compare a and b", spoken=True)

    assert planner.prompts == []
    assert not [e for e in events if e["type"] == "step"]
    assert nlp.searched == ["compare a and b"]
    system = generator.calls[-1]["messages"][0]["content"]
    assert "spoken aloud" in system
    assert "".join(e["text"] for e in events if e["type"] == "delta").strip() == "final answer"


async def test_a_typed_turn_is_not_told_it_is_spoken(settings, monkeypatch):
    monkeypatch.setattr(settings, "AGENTIC_RAG_ENABLED", False)
    service, generator = make(FakeNLP({"q": [hit("1")]}), PlannerClient(plan("simple", "q", "q")))
    await collect(service, question="q")
    assert "spoken aloud" not in generator.calls[-1]["messages"][0]["content"]
